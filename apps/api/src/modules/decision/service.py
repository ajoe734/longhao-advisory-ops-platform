"""Decision Inbox state, immutable source receipts and controlled research handoff."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable
from uuid import uuid4

from longhao_platform.types import PlatformError, Principal, utc_now
from modules.pantheon_intake.domain import canonical_hash, wire_time

from .intake import DecisionIntake, MemberSourceQuarantined, PortfolioSource, SourceAuthorityUnknown
from .repository import DecisionStore, InMemoryDecisionRepository

READ_ROLES = frozenset({"analyst", "analyst_reviewer", "research_supervisor"})
WRITE_ROLES = frozenset({"analyst", "research_supervisor"})
STAGES = {
    "take": "opened", "request_evidence": "needs_evidence", "return_to_source": "returned",
    "reopen": "opened", "link_research": "handed_off", "supplement": "handed_off", "decline": "declined",
}
HANDOFF_ACTIONS = frozenset({"link_research", "supplement"})
SOURCE_CHECKS = frozenset({"take", "reopen", "retain_original", "assign_research", *HANDOFF_ACTIONS})
SUPERVISOR_ACTIONS = frozenset({"retain_original", "adopt_version", "assign_research", "set_deadline"})
CONFLICT_ACTIONS = frozenset({"retain_original", "adopt_version"})
# Each action accepts only its own fields. The first set is mandatory.
ACTION_FIELDS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "link_research": (frozenset({"report_version_id"}), frozenset()),
    "assign_research": (frozenset({"analyst_id"}), frozenset()),
    "set_deadline": (frozenset({"due_at"}), frozenset()),
    "request_evidence": (frozenset(), frozenset({"items", "due_at"})),
    "classify_anomaly": (frozenset({"anomaly_class"}), frozenset()),
}
# The class a recorded refusal belongs to. An expiry, a withdrawal or an unanswered query has none.
REASON_CLASSES = {
    "DECISION_EVIDENCE_INVALID": "missing_field", "DECISION_RATIONALE_REQUIRED": "missing_field",
    "DECISION_SCHEMA_INVALID": "missing_field", "DECISION_TIME_ORDER": "time_reversed",
    "DECISION_SOURCE_SCOPE": "entity_mismatch", "DECISION_MEMBER_BINDING_MISMATCH": "entity_mismatch",
}
# A first receipt refused for its own content is kept, with the fields the source has to send again.
CONTENT_REFUSALS = {
    "DECISION_RATIONALE_REQUIRED": ("rationale",), "DECISION_EVIDENCE_INVALID": ("evidence",),
    "DECISION_TIME_ORDER": ("data_at", "decided_at", "executed_at", "research_at"),
    "DECISION_DIRECTION_MISMATCH": ("decision_type", "before", "after"), "DECISION_HOLDINGS_INVALID": ("before", "after"),
}
TERMINAL_STATES = {
    "DECISION_SOURCE_EXPIRED": "source_expired", "DECISION_MEMBER_BINDING_EXPIRED": "source_expired",
    "DECISION_SOURCE_WITHDRAWN": "source_withdrawn", "DECISION_MEMBER_BINDING_INACTIVE": "source_withdrawn",
}
CLOSED_STATES = frozenset({*TERMINAL_STATES.values(), "declined"})
_UNSET: Any = object()
_LINKED_RESEARCH_FIELDS = (
    "report_id", "report_version_id", "publication_id", "title",
    "version_number", "report_content_sha256", "signed_at", "published_at",
)


def _block_view(block: dict[str, Any] | None) -> dict[str, Any] | None:
    if block is None:
        return None
    return {key: block.get(key) for key in (
        "reason_code", "source_time", "source_version", "event_version", "blocked_at", "resolved_at",
    )}


def _conflict_view(row: dict[str, Any], original: dict[str, Any]) -> dict[str, Any]:
    # Do not expose another portfolio's content, even when its event ID collides.
    event = row.get("event")
    fields = row.get("changed_fields")
    rationale = row.get("conflicting_rationale")
    if event:
        fields = sorted(key for key in event if key != "payload_sha256" and event[key] != original.get(key))
        if event["portfolio"] == original["portfolio"] and "rationale" in fields:
            rationale = event["rationale"]
    return {
        # Decisions recorded before a choice existed could only keep the original.
        "resolution": row.get("resolution") or ("retained" if row.get("resolved_at") else None),
        **{key: row.get(key) for key in (
            "payload_sha256", "event_version", "received_at", "resolved_at", "resolution_reason",
            "resolved_by", "query_state", "query_reason", "source_time", "queried_at", "authority_sha256",
        )},
        "changed_fields": fields, "conflicting_rationale": rationale,
    }


@dataclass
class DecisionCase:
    id: str
    source: PortfolioSource
    event: dict[str, Any]
    changes: list[dict[str, Any]]
    received_at: datetime
    updated_at: datetime
    state: str = "received"
    version: int = 1
    owner_actor_id: str | None = None
    candidate_id: str | None = None
    review_case_id: str | None = None
    assigned_analyst_id: str | None = None
    linked_research: dict[str, Any] | None = None
    conflicts: dict[str, dict[str, Any]] = field(default_factory=dict)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    # Set when a case already received and opened later fails a live
    # source-authority re-check (e.g. a member binding that has since expired
    # or been deactivated); distinct from `conflicts`, which only covers a
    # differently-hashed resend of the same event_id.
    source_block: dict[str, Any] | None = None
    source_history: list[dict[str, Any]] = field(default_factory=list)
    # What was asked of the source, and the versions an authorised person replaced.
    evidence_requests: list[dict[str, Any]] = field(default_factory=list)
    superseded_versions: list[dict[str, Any]] = field(default_factory=list)
    # When the platform first received the content now in ``event``. None: ``received_at``.
    event_received_at: datetime | None = None
    # BIZ-RES-01 is pending, so no limit is derived. Only a supervisor sets one, per case.
    deadline: dict[str, Any] | None = None
    # Classes a person added. The system's own classes are derived and never stored over.
    anomaly_notes: list[dict[str, Any]] = field(default_factory=list)

    @property
    def source_anomaly(self) -> bool:
        """Something is wrong with the case itself, as opposed to one resent content."""
        return not self.terminal and (self.source_blocked or self.state in {"needs_evidence", "returned"})

    @property
    def source_blocked(self) -> bool:
        return self.source_block is not None and self.source_block.get("resolved_at") is None

    @property
    def terminal(self) -> bool:
        return self.state in CLOSED_STATES

    def __post_init__(self) -> None:
        # Older cases retained their dispatch stage even after a confirmed loss.
        if self.source_blocked:
            self.state = TERMINAL_STATES.get(self.source_block["reason_code"], self.state)

    @property
    def conflict_pending(self) -> bool:
        return any(row["resolved_at"] is None for row in self.conflicts.values())

    def next_step_for(self, assigned_analyst_id: str | None) -> str:
        """The one thing that moves this case on, for whoever reads the queue."""
        if self.terminal:
            return "closed"
        pending = [row for row in self.conflicts.values() if row["resolved_at"] is None]
        if self.source_blocked or any(row.get("query_state") is None for row in pending):
            return "query_source"
        if pending:
            return "resolve_conflict"
        if self.state == "handed_off":
            return "continue_research" if assigned_analyst_id else "assign_research"
        return {"received": "take", "opened": "select_research"}.get(self.state, "await_source")

    @property
    def next_step(self) -> str:
        return self.next_step_for(self.assigned_analyst_id)

    def superseded(self, digest: str) -> dict[str, Any] | None:
        return next((row for row in self.superseded_versions if row["event"]["payload_sha256"] == digest), None)

    def summary(self, *, assigned_analyst_id: str | None = _UNSET) -> dict[str, Any]:
        assignee = self.assigned_analyst_id if assigned_analyst_id is _UNSET else assigned_analyst_id
        return {
            "event_version": self.event["event_version"], "data_at": self.event["data_at"],
            "owner_actor_id": self.owner_actor_id, "assigned_analyst_id": assignee,
            "due_at": self.deadline["due_at"] if self.deadline else None, "next_step": self.next_step_for(assignee),
            "source_block": _block_view(self.source_block),
            "id": self.id, "event_id": self.event["event_id"], "portfolio": self.source.reference(),
            "instrument": self.event["instrument"], "state": self.state,
            "decided_at": self.event["decided_at"], "received_at": wire_time(self.received_at),
            "review_case_id": self.review_case_id, "conflict_pending": self.conflict_pending,
            "decision_type": self.event["decision_type"],
            "primary_change": next(row for row in self.changes if row["instrument"] == self.event["instrument"]),
            "linked_report_version_id": self.linked_research["report_version_id"] if self.linked_research else None,
        }

    def record(
        self, action: str, actor: str, role: str, next_role: str | None,
        reason: str | None, when: datetime, correlation_id: str,
    ) -> None:
        self.timeline.append({
            "action": action, "actor_id": actor, "actor_role": role, "next_role": next_role,
            "reason": reason, "recorded_at": wire_time(when), "correlation_id": correlation_id,
        })


class DecisionInbox:
    def __init__(
        self, intake: DecisionIntake,
        find_research: Callable[[DecisionCase, datetime], list[dict[str, Any]]],
        handoff: Callable[[DecisionCase, str], tuple[str, str]],
        eligible_analysts: Callable[[DecisionCase], list[dict[str, str]]],
        assign: Callable[[DecisionCase, Principal, str, str, str], None],
        *, clock: Callable[[], datetime] = utc_now, repository: Any | None = None,
        explain_exclusions: Callable[[DecisionCase, datetime], list[dict[str, Any]]] | None = None,
        find_impact: Callable[[DecisionCase], dict[str, Any]] | None = None,
        current_assignee: Callable[[DecisionCase], str | None] | None = None,
        decline_blocker: Callable[[DecisionCase], str | None] | None = None,
    ) -> None:
        self.intake = intake
        self._find_research = find_research
        self._handoff = handoff
        self._eligible_analysts = eligible_analysts
        self._assign = assign
        self._clock = clock
        self._explain_exclusions = explain_exclusions
        self._find_impact = find_impact
        self._current_assignee_lookup = current_assignee
        self._decline_blocker_lookup = decline_blocker
        self.repository = repository or InMemoryDecisionRepository()

    def bind_current_assignee(self, lookup: Callable[[DecisionCase], str | None] | None) -> None:
        """Bind a read-only lookup for the linked review case's current assignee."""
        self._current_assignee_lookup = lookup

    def bind_decline_blocker(self, lookup: Callable[[DecisionCase], str | None] | None) -> None:
        """Bind a read-only lookup reporting signature_pending/signed research state that blocks decline."""
        self._decline_blocker_lookup = lookup

    def _current_assignee(self, case: DecisionCase) -> str | None:
        if not case.review_case_id or self._current_assignee_lookup is None:
            return case.assigned_analyst_id
        return self._current_assignee_lookup(case)

    def _decline_block(self, case: DecisionCase) -> str | None:
        if case.state != "handed_off" or not case.review_case_id or self._decline_blocker_lookup is None:
            return None
        return self._decline_blocker_lookup(case)

    def ingest(
        self, tenant: str, actor: str, event: dict[str, Any], key: str, correlation_id: str,
    ) -> tuple[dict[str, Any], bool]:
        event_id, digest = event["event_id"], event["payload_sha256"]
        request_key = (tenant, actor, key)
        def transaction(store: DecisionStore) -> tuple[dict[str, Any] | None, bool, tuple[int, str, str, bool] | None]:
            previous = store.ingest_keys.get(request_key)
            if previous and previous[0] != event_id:
                raise PlatformError(409, "DECISION_IDEMPOTENCY_CONFLICT", "此冪等鍵已用於其他事件。")
            now = self._clock()
            self.intake.verify_payload_hash(event)
            case = store.events.get((tenant, event_id))
            replaced = case.superseded(digest) if case is not None else None
            if case is not None:
                source = case.source
                if actor != source.integration_actor_id:
                    raise PlatformError(403, "DECISION_SOURCE_SCOPE", "整合身分與原始事件來源不符。")
                if case.event["payload_sha256"] != digest and replaced is None:
                    entry = case.conflicts.get(digest)
                    store.ingest_keys.setdefault(request_key, (event_id, digest, wire_time(now)))
                    if entry is None or entry["resolved_at"] is None:
                        # Replays of decided variants cannot revise the historical decision.
                        if entry is None:
                            entry = case.conflicts[digest] = {
                                "payload_sha256": digest, "event_version": event["event_version"],
                                "received_at": wire_time(now), "resolved_at": None,
                            }
                        if not entry.get("event"):
                            entry["event"] = deepcopy(event)
                        error = self._query(case, entry, now)
                        self._record_query(store, case, entry, actor, "pantheon_adapter", now, correlation_id)
                        if error:
                            return None, False, (error.status, error.code, error.detail, error.retryable)
                    return None, False, (409, "DECISION_HASH_CONFLICT", "同一事件的不同雜湊已隔離，保留原始事件。", False)
            else:
                try:
                    source = self.intake.verify_source(tenant, actor, event, now)
                except PlatformError as exc:
                    # Any other refusal says nothing about who has to correct the source.
                    if not isinstance(exc, MemberSourceQuarantined) and exc.code != "DECISION_SOURCE_SCOPE":
                        raise
                    self._quarantine(store, tenant, event, actor, exc, [], now, correlation_id)
                    store.ingest_keys.setdefault(request_key, (event_id, digest, wire_time(now)))
                    return None, False, (exc.status, exc.code, exc.detail, exc.retryable)
            if previous and previous[1] != digest:
                raise PlatformError(409, "DECISION_IDEMPOTENCY_CONFLICT", "此冪等鍵已用於其他內容。")
            duplicate = case is not None
            if case is None:
                try:
                    changes = self.intake.validate_new(source, event, now)
                except PlatformError as exc:
                    if exc.code not in CONTENT_REFUSALS:
                        raise
                    fields = [name for name in CONTENT_REFUSALS[exc.code] if event[name] is not None]
                    self._quarantine(store, tenant, event, actor, exc, fields, now, correlation_id)
                    # The key stays free, so the source may correct the content under it.
                    return None, False, (exc.status, exc.code, exc.detail, exc.retryable)
                case = DecisionCase(str(uuid4()), source, deepcopy(event), changes, now, now)
                self._record_change(store, case, "receive", actor, "pantheon_adapter", "analyst", None, now, correlation_id)
                store.cases[case.id] = store.events[(tenant, event_id)] = case
            store.ingest_keys.setdefault(request_key, (event_id, digest, wire_time(now)))
            # Corrected content has another digest, so every receipt of this event ends here.
            for (row_tenant, row_event, _), row in store.source_quarantine.items():
                if (row_tenant, row_event) == (tenant, event_id) and row["resolved_at"] is None:
                    row["resolved_at"] = wire_time(now)
            return {
                "decision_case_id": case.id, "event_id": event_id, "payload_sha256": digest,
                "status": "duplicate" if duplicate else "accepted",
                "received_at": replaced["received_at"] if replaced else wire_time(case.event_received_at or case.received_at),
            }, duplicate, None

        value, duplicate, error = self.repository.atomic(transaction)
        if error is not None:
            status, code, detail, retryable = error
            raise PlatformError(status, code, detail, retryable=retryable)
        assert value is not None
        return value, duplicate

    def keep_incomplete(
        self, tenant: str, actor: str, event: dict[str, Any], fields: list[str], refusal: PlatformError, correlation_id: str,
    ) -> None:
        """Keep a first receipt the schema refused, when only its values are absent and it can still be identified."""
        def transaction(store: DecisionStore) -> None:
            if (tenant, event["event_id"]) not in store.events:
                self._quarantine(store, tenant, event, actor, refusal, fields, self._clock(), correlation_id)

        self.repository.atomic(transaction)

    def _quarantine(
        self, store: DecisionStore, tenant: str, event: dict[str, Any], actor: str, refusal: PlatformError,
        fields: list[str], now: datetime, correlation_id: str,
    ) -> None:
        """One row per content. The same refusal adds nothing, another one replaces the reason and is audited."""
        key = (tenant, event["event_id"], event["payload_sha256"])
        row = store.source_quarantine.get(key)
        if row is not None and row["reason_code"] == refusal.code:
            return
        source_time = getattr(refusal, "source_time", None)
        store.source_quarantine[key] = {
            "event_id": event["event_id"], "payload_sha256": event["payload_sha256"],
            "received_at": wire_time(now), "resolved_at": None, "correlation_id": correlation_id,
            "portfolio_kind": event["portfolio"]["kind"], "event_version": event["event_version"],
            **(row or {}), "reason_code": refusal.code, "correction_fields": fields,
            # The authority's own timestamp for the condition (e.g. an
            # EXPIRED binding's effective_until), distinct from received_at.
            "source_time": wire_time(source_time) if source_time else None,
        }
        self._record_quarantine(store, tenant, event["event_id"], actor, refusal.code, now, correlation_id)

    def _query(
        self, case: DecisionCase, row: dict[str, Any], now: datetime,
    ) -> SourceAuthorityUnknown | None:
        try:
            if not row.get("event"):
                raise SourceAuthorityUnknown("DECISION_CONFLICT_CONTENT_MISSING", "原始事件內容缺失，請待來源重送。")
            result = self.intake.query_conflict_source(case.source, row["event"], now)
        except SourceAuthorityUnknown as exc:
            self._pending_query(row, now, exc.code)
            return exc
        record = result.authority
        row.update(queried_at=wire_time(now), query_state=result.state, query_reason=result.reason,
                   source_time=wire_time(record.source_time) if record else None,
                   authority_sha256=record.payload_sha256 if record else None)
        return None

    @staticmethod
    def _pending_query(row: dict[str, Any], now: datetime, code: str) -> None:
        row.update(queried_at=wire_time(now), query_state=None, query_reason=code,
                   source_time=None, authority_sha256=None)

    def _record_query(
        self, store: DecisionStore, case: DecisionCase, row: dict[str, Any], actor: str, role: str,
        now: datetime, correlation_id: str,
    ) -> None:
        case.version += 1
        case.updated_at = now
        self._record_change(store, case, "quarantine", actor, role, "research_supervisor",
                            row["query_reason"], now, correlation_id, conflict=row)

    def list_cases(
        self, principal: Principal, kind: str | None, search: str, review_id: str | None, after: str | None, limit: int,
    ) -> dict[str, Any]:
        self._require_role(principal, READ_ROLES)
        def read(store: DecisionStore) -> dict[str, Any]:
            matches = [
                case for case in reversed(store.cases.values())
                if case.source.visible_to(principal) and (kind is None or case.source.kind == kind)
                and (review_id is None or case.review_case_id == review_id)
                and self._matches_search(case, search.casefold())
            ]
            # Work that is stopped comes first, then what a person can act on, newest decision first.
            assignees = {case.id: self._current_assignee(case) for case in matches}
            matches.sort(key=lambda case: datetime.fromisoformat(case.event["decided_at"]), reverse=True)
            matches.sort(key=lambda case: 3 if case.terminal else 0 if case.conflict_pending or case.source_blocked
                         else 2 if case.next_step_for(assignees[case.id]) == "continue_research" else 1)
            source_quarantine = [
                # Rows kept before the kind was recorded could only be member sources.
                {**row, "source_time": row.get("source_time"), "event_version": row.get("event_version"),
                 "portfolio_kind": row.get("portfolio_kind", "member"), "correction_fields": row.get("correction_fields", []),
                 "system_classes": [REASON_CLASSES[row["reason_code"]]] if row["reason_code"] in REASON_CLASSES else []}
                for (tenant, event_id, _), row in reversed(store.source_quarantine.items())
                if tenant == str(principal.tenant_id) and "research_supervisor" in principal.roles
                and kind in (None, row.get("portfolio_kind", "member")) and review_id is None and search.casefold() in event_id
            ]
            counts = {
                "pending": sum(case.state in {"received", "opened"} and not case.conflict_pending and not case.source_blocked for case in matches),
                "needs_evidence": sum(case.state == "needs_evidence" and not case.conflict_pending and not case.source_blocked for case in matches),
                "returned": sum(case.state == "returned" and not case.conflict_pending and not case.source_blocked for case in matches),
                "quarantined": sum((case.conflict_pending or case.source_blocked) and not case.terminal for case in matches)
                + sum(row["resolved_at"] is None for row in source_quarantine),
            }
            if after is not None:
                index = next((index for index, case in enumerate(matches) if case.id == after), None)
                if index is None:
                    raise PlatformError(422, "DECISION_CURSOR_INVALID", "請以相同篩選條件重新讀取清單。")
                matches = matches[index + 1:]
            return {
                "items": [case.summary(assigned_analyst_id=assignees[case.id]) for case in matches[:limit]],
                "next_after_id": matches[limit - 1].id if len(matches) > limit else None,
                "counts": counts, "source_quarantine": source_quarantine[:50],
            }

        return self.repository.read(read)

    @staticmethod
    def _matches_search(case: DecisionCase, search: str) -> bool:
        return any(search in value.casefold() for value in (
            case.event["event_id"], case.source.portfolio_ref, case.source.agent_ref,
            case.event["instrument"]["instrument_code"], case.event["instrument"]["market"],
        ))

    def get_case(self, principal: Principal, case_id: str) -> dict[str, Any]:
        self._require_role(principal, READ_ROLES)
        return self.repository.read(lambda store: self._view(self._stored_case(store, principal, case_id), principal))

    def act(
        self, principal: Principal, case_id: str, body: dict[str, Any], expected_version: int,
        key: str, correlation_id: str,
    ) -> tuple[dict[str, Any], bool]:
        self._require_role(principal, WRITE_ROLES)
        actor = str(principal.actor_id)
        role = "research_supervisor" if "research_supervisor" in principal.roles else "analyst"
        receipt_key = (str(principal.tenant_id), actor, key)
        fingerprint = canonical_hash({"case_id": case_id, "body": body})
        action, reason = body["action"], body["reason"].strip()
        report_version_id = body.get("report_version_id")
        analyst_id = body.get("analyst_id")
        target_payload_sha256 = body.get("target_payload_sha256")
        needed, optional = ACTION_FIELDS.get(action, (frozenset(), frozenset()))
        given = {name for name in ("report_version_id", "analyst_id", "items", "due_at", "anomaly_class") if body.get(name) is not None}
        if not reason or not needed <= given <= needed | optional:
            raise PlatformError(422, "DECISION_ACTION_INVALID", "請填寫操作原因及該操作要求的研究版本、分析師、補充項目、期限或異常分類。")

        def transaction(store: DecisionStore) -> tuple[dict[str, Any] | None, bool, tuple[int, str, str, bool] | None]:
            case = self._stored_case(store, principal, case_id)
            prior = store.receipts.get(receipt_key)
            if prior:
                if prior[0] != fingerprint:
                    raise PlatformError(409, "DECISION_IDEMPOTENCY_CONFLICT", "此冪等鍵已用於其他操作。")
                return self._backfill_legacy_view(deepcopy(prior[1])), True, None
            if case.version != expected_version:
                raise PlatformError(412, "DECISION_VERSION_STALE", "案件已更新，請重新載入。")
            if action in SUPERVISOR_ACTIONS and role != "research_supervisor":
                raise PlatformError(403, "DECISION_SUPERVISOR_REQUIRED", "需由研究主管處理隔離、核定時限或指派研究。")
            current_assignee = self._current_assignee(case)
            assigned_research = case.state == "handed_off" and current_assignee == actor
            if case.owner_actor_id not in (None, actor) and role != "research_supervisor" and not (
                action == "decline" and assigned_research
            ):
                raise PlatformError(403, "DECISION_CASE_OWNER_REQUIRED", "請由案件負責人或研究主管接續。")
            now = self._clock()
            # A later notice can supersede the reason for closure. A new registration
            # or a successful lookup never reopens a terminal event.
            if case.terminal:
                if action in SOURCE_CHECKS:
                    condition = self.intake.check_current_source(case.source, case.event, now)
                    if condition and condition.code in TERMINAL_STATES:
                        self._block_source(store, case, condition, actor, role, now, correlation_id)
                        return None, False, (409, condition.code, condition.detail, False)
                raise PlatformError(409, "DECISION_SOURCE_CLOSED", "原事件已失效或不採用，請由來源建立新事件。")
            due_at = datetime.fromisoformat(body["due_at"]) if body.get("due_at") else None
            if due_at is not None and due_at <= now:
                raise PlatformError(422, "DECISION_DUE_AT_INVALID", "期限必須晚於目前時間。")
            decline_block = self._decline_block(case)
            if action not in self._actions(case, principal, assigned_analyst_id=current_assignee,
                                           decline_blocked=decline_block is not None):
                if action == "decline" and decline_block == "signature_pending":
                    raise PlatformError(409, "DECISION_ACTION_UNAVAILABLE", "研究簽署結果待查，請先查詢原簽署並等待回呼。")
                if action == "decline" and decline_block == "signed":
                    raise PlatformError(409, "DECISION_ACTION_UNAVAILABLE", "研究已簽署，請依正式撤回或更正程序處理。")
                raise PlatformError(409, "DECISION_ACTION_UNAVAILABLE", "案件目前狀態無法執行此操作。")

            row = None
            if action in CONFLICT_ACTIONS:
                pending = [sha for sha, row in case.conflicts.items() if row["resolved_at"] is None]
                if not pending:
                    raise PlatformError(409, "DECISION_ACTION_UNAVAILABLE", "案件目前狀態無法執行此操作。")
                if target_payload_sha256 is None:
                    if len(pending) != 1:
                        return None, False, (422, "DECISION_CONFLICT_TARGET_REQUIRED", "待處置的衝突版本不只一筆，請指定 target_payload_sha256。", False)
                    target = pending[0]
                elif target_payload_sha256 in pending:
                    target = target_payload_sha256
                else:
                    return None, False, (409, "DECISION_CONFLICT_TARGET_UNAVAILABLE", "指定的衝突版本不存在或已處理。", False)
                row = case.conflicts[target]
            if action == "query_source":
                return self._query_original(store, case, principal, reason, role, now, correlation_id, receipt_key, fingerprint)
            if action == "adopt_version":
                refusal = self._adopt(case, row, reason, actor, now)
                if refusal is not None:
                    if row["queried_at"] == wire_time(now):
                        self._record_query(store, case, row, actor, role, now, correlation_id)
                    return None, False, refusal
            if action == "classify_anomaly":
                row = case.conflicts.get(target_payload_sha256)
                self._classify(case, target_payload_sha256, body["anomaly_class"], reason, actor, now)
            checked = action in SOURCE_CHECKS
            if checked:
                try:
                    quarantine = self.intake.check_current_source(case.source, case.event, now)
                    if quarantine is None:
                        self.intake.verify_evidence(case.source, case.event, decision_case_id=case.id)
                except SourceAuthorityUnknown as exc:
                    if row is not None:
                        self._pending_query(row, now, exc.code)
                        self._record_query(store, case, row, actor, role, now, correlation_id)
                    else:
                        self._block_source(store, case, exc, actor, role, now, correlation_id)
                    return None, False, (exc.status, exc.code, exc.detail, exc.retryable)
                if quarantine is not None:
                    self._block_source(store, case, quarantine, actor, role, now, correlation_id)
                    return None, False, (409, quarantine.code, quarantine.detail, False)
            # Never use the list from an earlier GET as authority for a new handoff.
            research = []
            match = None
            if action == "link_research":
                research = self._find_research(case, now) or []
                match = next((row for row in research if row.get("report_version_id") == report_version_id), None)
                if match is None or any(match.get(field) in (None, "") for field in _LINKED_RESEARCH_FIELDS):
                    why = next((row["reasons"] for row in (self._explain_exclusions(case, now) if self._explain_exclusions else [])
                                if row["report_version_id"] == report_version_id), [])
                    raise PlatformError(
                        409, "DECISION_RESEARCH_UNAVAILABLE",
                        "指定研究已失效、撤回、未正式發布或不符本次決策支持範圍。請重新核對或建立補研工作。"
                        + (f"原因：{'、'.join(why)}。" if why else ""),
                    )
                match = {field: match[field] for field in (*_LINKED_RESEARCH_FIELDS, "support") if field in match}
            if action in HANDOFF_ACTIONS:
                case.candidate_id, case.review_case_id = self._handoff(case, correlation_id)
                case.linked_research = match
            if action in {"take", "reopen"}:
                case.owner_actor_id = actor
            if action == "retain_original":
                error = self._query(case, row, now)
                if error:
                    self._record_query(store, case, row, actor, role, now, correlation_id)
                    return None, False, (error.status, error.code, error.detail, error.retryable)
                self._settle(row, "retained", reason, actor, now)
            elif action == "assign_research":
                self._assign(case, principal, analyst_id, key, correlation_id)
                case.assigned_analyst_id = analyst_id
            elif action == "set_deadline":
                case.deadline = {"due_at": wire_time(due_at), "approved_by": actor,
                                 "approved_at": wire_time(now), "reason": reason}
            elif action in STAGES:
                if action == "decline" and case.state == "handed_off" and current_assignee is not None:
                    case.assigned_analyst_id = current_assignee
                case.state = STAGES[action]
            if action == "request_evidence":
                case.evidence_requests.append({
                    "items": [{name: item.get(name) for name in ("field", "data_period", "reference", "note")}
                              for item in body.get("items") or []],
                    "due_at": wire_time(due_at) if due_at else None, "reason": reason,
                    "requested_at": wire_time(now), "requested_by": actor, "resolved_at": None,
                })
            elif action in {"reopen", "adopt_version", "decline"}:
                for request in case.evidence_requests:
                    request["resolved_at"] = request["resolved_at"] or wire_time(now)
            if action == "decline":
                for entry in case.conflicts.values():
                    if entry["resolved_at"] is None:
                        self._settle(entry, "declined", reason, actor, now)
            if checked and case.source_block is not None and case.source_block["resolved_at"] is None:
                # Only clear the block once the requested action has itself fully
                # validated and is about to succeed -- a failed instruction (e.g.
                # an ambiguous retain_original target) must never incidentally
                # resolve it as a side effect of merely checking.
                case.source_block["resolved_at"] = wire_time(now)
            case.version += 1
            case.updated_at = now
            # Naming what is wrong leaves the work with whoever already had it.
            next_role = case.timeline[-1]["next_role"] if action == "classify_anomaly" else None if case.terminal else (
                "pantheon_adapter" if action in {"request_evidence", "return_to_source"} else "analyst")
            self._record_change(store, case, action, actor, role, next_role, reason, now, correlation_id, conflict=row)
            # Read dependencies before the handoff or on the next GET, so a read failure
            # cannot turn a committed staff action into an ambiguous HTTP response.
            value = self._view(case, principal, research=research)
            store.receipts[receipt_key] = (fingerprint, value)
            return value, False, None

        value, replayed, error = self.repository.atomic(transaction)
        if error is not None:
            status, code, detail, retryable = error
            raise PlatformError(status, code, detail, retryable=retryable)
        assert value is not None
        return value, replayed

    @staticmethod
    def _settle(row: dict[str, Any], resolution: str, reason: str, actor: str, now: datetime) -> None:
        row.update(resolved_at=wire_time(now), resolution=resolution, resolution_reason=reason, resolved_by=actor)

    def _anomalies(self, case: DecisionCase) -> list[dict[str, Any]]:
        """One entry per resent content, and one for the case itself (no target) when its source is in question."""
        def entry(target: str | None, is_open: bool, found: set[str | None]) -> dict[str, Any]:
            return {
                "target_payload_sha256": target, "open": is_open, "system_classes": sorted(found - {None}),
                "added": [{name: value for name, value in note.items() if name != "target_payload_sha256"}
                          for note in case.anomaly_notes if note["target_payload_sha256"] == target],
            }

        rows = []
        for digest, row in case.conflicts.items():
            found = {"content_conflict", REASON_CLASSES.get(row.get("query_reason"))}
            if row.get("event"):
                found |= self.intake.content_anomalies(case.source, row["event"], datetime.fromisoformat(row["received_at"]))
            rows.append(entry(digest, row["resolved_at"] is None and not case.terminal, found))
        own = entry(None, case.source_anomaly, {
            "missing_field" if case.state == "needs_evidence" else None,
            REASON_CLASSES.get(case.source_block["reason_code"]) if case.source_blocked else None,
        })
        return [*rows, own] if own["open"] or own["added"] else rows

    def _classify(
        self, case: DecisionCase, target: str | None, anomaly_class: str, reason: str, actor: str, now: datetime,
    ) -> None:
        """Add a class to one open anomaly. It settles nothing and changes no original content."""
        found = next((row for row in self._anomalies(case) if row["open"] and row["target_payload_sha256"] == target), None)
        if found is None:
            raise PlatformError(409, "DECISION_ANOMALY_TARGET_UNAVAILABLE", "指定的異常不存在或已處理，請重新載入並指定對象。")
        if anomaly_class in {*found["system_classes"], *(note["anomaly_class"] for note in found["added"])}:
            raise PlatformError(409, "DECISION_ANOMALY_RECORDED", "此異常已列有相同分類。")
        case.anomaly_notes.append({
            "target_payload_sha256": target, "anomaly_class": anomaly_class, "reason": reason,
            "recorded_by": actor, "recorded_at": wire_time(now),
        })

    def _query_original(
        self, store: DecisionStore, case: DecisionCase, principal: Principal, reason: str, role: str, now: datetime,
        correlation_id: str, receipt_key: tuple[str, str, str], fingerprint: str,
    ) -> tuple[dict[str, Any], bool, None]:
        """Ask the source about this same event. The answer is recorded, nothing is decided.

        "Still unknown" is an answer of this command too. It stays on the case as pending."""
        pending = [row for row in case.conflicts.values() if row["resolved_at"] is None]
        for row in pending:
            self._query(case, row, now)
        try:
            condition = self.intake.check_current_source(case.source, case.event, now)
        except SourceAuthorityUnknown as exc:
            condition = exc
        if condition is not None:
            self._set_block(case, condition, now)
        elif case.source_blocked:
            case.source_block["resolved_at"] = wire_time(now)
        case.version += 1
        case.updated_at = now
        actor = str(principal.actor_id)
        self._record_change(store, case, "query_source", actor, role, None if case.terminal else role, reason, now,
                            correlation_id, conflict=pending[0] if len(pending) == 1 else None)
        value = self._view(case, principal)
        store.receipts[receipt_key] = (fingerprint, value)
        return value, False, None

    def _adopt(
        self, case: DecisionCase, row: dict[str, Any], reason: str, actor: str, now: datetime,
    ) -> tuple[int, str, str, bool] | None:
        """Continue the same case on a version the source confirms. The replaced one is kept whole."""
        event = row.get("event")
        if event and event["event_version"] < case.event["event_version"]:
            return 409, "DECISION_VERSION_OLDER", "此版本早於目前採用的來源版本，不能取代。", False
        if case.source.kind == "member" and case.candidate_id:
            # The member research package is bound to the digest that was handed over.
            return 409, "DECISION_MEMBER_VERSION_HANDED_OFF", "會員案件已交研究，不能換版。請不採用本案，並由來源建立新事件。", False
        error = self._query(case, row, now)
        if error:
            return error.status, error.code, error.detail, error.retryable
        if row["query_state"] != "confirmed":
            return 409, "DECISION_VERSION_UNVERIFIED", "來源權威未確認此版本，請續查原事件或維持原版。", False
        source = self.intake.verify_source(case.source.tenant_id, case.source.integration_actor_id, event, now)
        condition = self.intake.check_current_source(source, event, now)
        if condition is not None:
            return 409, condition.code, condition.detail, False
        changes = self.intake.validate_new(source, event, now)
        case.superseded_versions.append({
            "event": case.event, "changes": case.changes,
            "received_at": wire_time(case.event_received_at or case.received_at),
            "replaced_at": wire_time(now), "replaced_by": actor, "reason": reason,
            "linked_research": case.linked_research,
        })
        case.source, case.event, case.changes = source, deepcopy(event), changes
        case.event_received_at = datetime.fromisoformat(row["received_at"])
        self._settle(row, "adopted", reason, actor, now)
        if case.source_blocked:
            case.source_block["resolved_at"] = wire_time(now)
        if case.linked_research and not any(
            found["report_version_id"] == case.linked_research["report_version_id"]
            for found in self._find_research(case, now) or []
        ):
            # The quoted report supported the replaced version only.
            case.linked_research = None
        if case.state != "handed_off":
            case.state = "opened" if case.owner_actor_id else "received"
        return None

    def apply_source_notices(self) -> int:
        """Record dated expiry or withdrawal notices on open cases, so no one has to open them first.

        Only an explicit notice closes a case here. A missing registration or a failed lookup
        stays with the command that needs the source."""
        now = self._clock()
        found = []
        for case in self.repository.read(lambda store: [row for row in store.cases.values() if not row.terminal]):
            try:
                condition = self.intake.source_notice(case.source, case.event, now)
            except SourceAuthorityUnknown:
                continue
            if condition is not None:
                found.append((case.id, case.event["payload_sha256"], condition))

        def close(store: DecisionStore) -> int:
            closed = 0
            for case_id, digest, condition in found:
                case = store.cases[case_id]
                if case.terminal or case.event["payload_sha256"] != digest:
                    continue
                self._block_source(store, case, condition, case.source.integration_actor_id, "pantheon_adapter",
                                   now, str(uuid4()))
                closed += 1
            return closed

        return self.repository.atomic(close) if found else 0

    def source_status(self, principal: Principal, case_id: str) -> dict[str, Any]:
        """What the source, evidence, reports and publications say now. Reading records nothing."""
        self._require_role(principal, READ_ROLES)

        def read(store: DecisionStore) -> tuple[DecisionCase, list[tuple[str, str]]]:
            case = self._stored_case(store, principal, case_id)
            return case, sorted(
                (row[2], row[1]) for (tenant, _, _), row in store.ingest_keys.items()
                if tenant == case.source.tenant_id and row[0] == case.event["event_id"]
            )

        case, received = self.repository.read(read)
        now = self._clock()
        state, reason, source_time, source_version = "current", None, None, None
        try:
            condition = self.intake.check_current_source(case.source, case.event, now)
        except SourceAuthorityUnknown as exc:
            state, reason = "unknown", exc.code
        else:
            if condition is not None:
                state = {"source_expired": "expired", "source_withdrawn": "withdrawn"}.get(
                    TERMINAL_STATES.get(condition.code, ""), "changed")
                reason, source_version = condition.code, condition.source_version
                source_time = wire_time(condition.source_time) if condition.source_time else None
        excluded: list[dict[str, Any]] = []
        if self._explain_exclusions and case.state == "opened" and not case.conflict_pending:
            excluded = self._explain_exclusions(case, now)
        impact = {"state": "unknown", "unsigned_reports": None, "signed_reports": None, "publications": []}
        if self._find_impact:
            try:
                impact = self._find_impact(case)
            except PlatformError:
                pass  # Shown as not yet checked. It is never read as "no customer received it".
        seen: set[str] = set()
        receipts = []
        for received_at, digest in received:
            conflict = case.conflicts.get(digest)
            settled = conflict and conflict.get("resolution") == "adopted" and received_at > conflict["resolved_at"]
            kind = "duplicate" if digest in seen and not conflict or settled else "conflict" if conflict else "original"
            seen.add(digest)
            receipts.append({"received_at": received_at, "payload_sha256": digest, "kind": kind})
        return {
            "decision_case_id": case.id, "case_version": case.version, "checked_at": wire_time(now),
            "source": {"state": state, "reason_code": reason, "source_time": source_time, "source_version": source_version},
            "evidence": self.intake.evidence_states(case.source, case.event),
            "receipt_count": len(receipts), "receipts": receipts[-50:],
            "impact": impact, "excluded_research": excluded,
        }

    def _block_source(
        self, store: DecisionStore, case: DecisionCase, error: MemberSourceQuarantined | SourceAuthorityUnknown,
        actor: str, role: str, now: datetime, correlation_id: str,
    ) -> None:
        if not self._set_block(case, error, now):
            return
        case.version += 1
        case.updated_at = now
        self._record_change(store, case, "quarantine", actor, role, None if case.terminal else "research_supervisor",
                            error.code, now, correlation_id)

    @staticmethod
    def _set_block(
        case: DecisionCase, error: MemberSourceQuarantined | SourceAuthorityUnknown, now: datetime,
    ) -> bool:
        condition = error if isinstance(error, MemberSourceQuarantined) else None
        block = {
            "reason_code": error.code, "event_version": case.event["event_version"],
            "source_time": wire_time(condition.source_time) if condition and condition.source_time else None,
            "source_version": condition.source_version if condition else None,
            "blocked_at": wire_time(now), "resolved_at": None,
        }
        if case.source_block:
            if case.terminal and case.source_block["reason_code"] == error.code:
                # Preserve the authority timestamp even if a later registry read
                # only reports absence, with no dated notice.
                if not block["source_time"] or case.source_block.get("source_time") == block["source_time"]:
                    return False
            case.source_history.append(case.source_block)
        case.source_block = block
        case.state = TERMINAL_STATES.get(error.code, case.state)
        return True

    @staticmethod
    def _backfill_legacy_view(value: dict[str, Any]) -> dict[str, Any]:
        # A replayed action receipt persisted before `source_block`/`queried_at`
        # existed would otherwise violate the current closed response contract
        # on an idempotent resend; backfill rather than guess their content.
        value["source_block"] = _block_view(value.get("source_block"))
        value["source_history"] = [_block_view(entry) for entry in value.get("source_history", [])]
        value["conflicts"] = [_conflict_view(row, value["event"]) for row in value.get("conflicts", [])]
        for name, default in (("next_step", None), ("deadline", None), ("evidence_requests", []),
                              ("superseded_versions", []), ("anomalies", []),
                              ("event_received_at", value["received_at"])):
            value.setdefault(name, default)
        return value

    def _stored_case(self, store: DecisionStore, principal: Principal, case_id: str) -> DecisionCase:
        case = store.cases.get(case_id)
        if case is None or not case.source.visible_to(principal):
            raise PlatformError(404, "DECISION_CASE_NOT_FOUND", "找不到決策案件。")
        return case

    def _record_change(
        self, store: DecisionStore, case: DecisionCase, action: str, actor: str, role: str, next_role: str | None,
        reason: str | None, when: datetime, correlation_id: str, *, conflict: dict[str, Any] | None = None,
    ) -> None:
        case.record(action, actor, role, next_role, reason, when, correlation_id)
        audit_id, outbox_id = str(uuid4()), str(uuid4())
        recorded_at = wire_time(when)
        linked = case.linked_research if action == "link_research" else None
        store.audit_events.append({
            "id": audit_id, "tenant_id": case.source.tenant_id, "decision_case_id": case.id, "event_id": case.event["event_id"],
            "action": action, "actor_id": actor, "actor_role": role, "correlation_id": correlation_id,
            "recorded_at": recorded_at, "version": case.version,
            "reason_code": conflict["query_reason"] if conflict else reason if action == "quarantine" else None,
            "target_payload_sha256": conflict["payload_sha256"] if conflict else None,
            **({"anomaly_class": case.anomaly_notes[-1]["anomaly_class"]} if action == "classify_anomaly" else {}),
            **({
                "linked_report_version_id": linked["report_version_id"],
                "linked_publication_id": linked["publication_id"],
                "linked_report_content_sha256": linked["report_content_sha256"],
            } if linked else {}),
        })
        payload = {
            "decision_case_id": case.id, "action": action, "state": case.state, "actor_role": role,
            "conflict_pending": case.conflict_pending,
        }
        store.outbox[outbox_id] = {
            "event_id": outbox_id, "event_type": "decision.case_changed", "schema_version": "1.0.0",
            "tenant_id": case.source.tenant_id, "producer": "M05", "aggregate_type": "decision_case",
            "aggregate_id": case.id, "aggregate_version": case.version, "sequence_no": len(case.timeline),
            "occurred_at": recorded_at, "emitted_at": recorded_at, "correlation_id": correlation_id,
            "causation_id": None, "idempotency_key": f"decision:{case.id}:{case.version}:{action}",
            "classification": "research_confidential", "payload_sha256": canonical_hash(payload), "payload": payload,
        }

    @staticmethod
    def _record_quarantine(
        store: DecisionStore, tenant_id: str, event_id: str, actor: str, reason_code: str, when: datetime,
        correlation_id: str,
    ) -> None:
        store.audit_events.append({
            "id": str(uuid4()), "tenant_id": tenant_id, "decision_case_id": None, "event_id": event_id,
            "action": "source_quarantine", "actor_id": actor, "actor_role": "pantheon_adapter",
            "reason_code": reason_code, "correlation_id": correlation_id, "recorded_at": wire_time(when),
        })

    def _view(
        self, case: DecisionCase, principal: Principal, *, research: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if research is None:
            research = self._find_research(case, self._clock()) if case.state == "opened" and not case.conflict_pending and not case.source_blocked else []
        current_assignee = self._current_assignee(case)
        decline_block = self._decline_block(case)
        actions = self._actions(case, principal, assigned_analyst_id=current_assignee,
                                decline_blocked=decline_block is not None)
        return deepcopy({
            "id": case.id, "tenant_id": case.source.tenant_id, "version": case.version,
            "created_at": wire_time(case.received_at), "updated_at": wire_time(case.updated_at),
            "allowed_actions": actions, "state": case.state,
            "event": case.event, "changes": case.changes, "received_at": wire_time(case.received_at),
            "owner_actor_id": case.owner_actor_id, "candidate_id": case.candidate_id,
            "review_case_id": case.review_case_id, "linked_research": case.linked_research,
            "assigned_analyst_id": current_assignee,
            "eligible_analysts": self._eligible_analysts(case) if "assign_research" in actions else [],
            "formal_research": research, "conflicts": [_conflict_view(row, case.event) for row in case.conflicts.values()],
            "conflict_pending": case.conflict_pending, "timeline": case.timeline,
            "member_binding": case.source.member_binding.versions() if case.source.member_binding else None,
            "source_block": _block_view(case.source_block),
            "source_history": [_block_view(entry) for entry in case.source_history],
            "next_step": case.next_step_for(current_assignee), "deadline": case.deadline, "evidence_requests": case.evidence_requests,
            "superseded_versions": case.superseded_versions, "anomalies": self._anomalies(case),
            "event_received_at": wire_time(case.event_received_at or case.received_at),
        })

    @staticmethod
    def _require_role(principal: Principal, roles: frozenset[str]) -> None:
        if not principal.enabled or principal.actor_type != "human" or principal.roles.isdisjoint(roles):
            raise PlatformError(403, "DECISION_ACCESS_DENIED", "需要有效研究職務及其授權範圍。")

    @staticmethod
    def _actions(
        case: DecisionCase, principal: Principal, *, assigned_analyst_id: str | None = _UNSET,
        decline_blocked: bool = False,
    ) -> list[str]:
        supervisor = "research_supervisor" in principal.roles
        if case.terminal or principal.roles.isdisjoint(WRITE_ROLES):
            return []
        if case.conflict_pending:
            if not supervisor:
                return []
            adoptable = any(
                row["resolved_at"] is None and row.get("query_state") == "confirmed"
                and row["event_version"] >= case.event["event_version"] for row in case.conflicts.values()
            ) and not (case.source.kind == "member" and case.candidate_id)
            return ["query_source", "retain_original", *(["adopt_version"] if adoptable else []),
                    *(("decline",) if not decline_blocked else ()),
                    "set_deadline", "classify_anomaly"]
        actor = str(principal.actor_id)
        assignee = case.assigned_analyst_id if assigned_analyst_id is _UNSET else assigned_analyst_id
        assigned_research = case.state == "handed_off" and assignee == actor
        if case.owner_actor_id not in (None, actor) and not supervisor:
            return ["decline"] if assigned_research and not decline_blocked else []
        actions = {
            "received": ("take",),
            "opened": ("link_research", "supplement", "request_evidence", "return_to_source"),
            "needs_evidence": ("reopen", "return_to_source"),
            "returned": ("reopen",),
            "handed_off": ("assign_research",) if supervisor and assignee is None else (),
        }[case.state]
        return [
            *actions,
            *(("query_source",) if case.source_blocked or case.state in {"needs_evidence", "returned", "handed_off"} else ()),
            # Whoever answers for the case may end it. Nobody ends a case they have not taken.
            *(("decline",) if not decline_blocked and (
                supervisor or (case.owner_actor_id and case.state != "handed_off") or assigned_research
            ) else ()),
            *(("set_deadline",) if supervisor else ()),
            *(("classify_anomaly",) if case.source_anomaly and (supervisor or case.owner_actor_id) else ()),
        ]
