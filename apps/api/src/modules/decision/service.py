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
    "reopen": "opened", "link_research": "handed_off", "supplement": "handed_off",
}
HANDOFF_ACTIONS = frozenset({"link_research", "supplement"})
SOURCE_CHECKS = frozenset({"take", "reopen", "retain_original", "assign_research", *HANDOFF_ACTIONS})
TERMINAL_STATES = {
    "DECISION_SOURCE_EXPIRED": "source_expired", "DECISION_MEMBER_BINDING_EXPIRED": "source_expired",
    "DECISION_SOURCE_WITHDRAWN": "source_withdrawn", "DECISION_MEMBER_BINDING_INACTIVE": "source_withdrawn",
}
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

    @property
    def source_blocked(self) -> bool:
        return self.source_block is not None and self.source_block.get("resolved_at") is None

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL_STATES.values()

    def __post_init__(self) -> None:
        # Older cases retained their dispatch stage even after a confirmed loss.
        if self.source_blocked:
            self.state = TERMINAL_STATES.get(self.source_block["reason_code"], self.state)

    @property
    def conflict_pending(self) -> bool:
        return any(row["resolved_at"] is None for row in self.conflicts.values())

    def summary(self) -> dict[str, Any]:
        return {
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
    ) -> None:
        self.intake = intake
        self._find_research = find_research
        self._handoff = handoff
        self._eligible_analysts = eligible_analysts
        self._assign = assign
        self._clock = clock
        self.repository = repository or InMemoryDecisionRepository()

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
            quarantine_key = (tenant, event_id, digest)
            self.intake.verify_payload_hash(event)
            case = store.events.get((tenant, event_id))
            if case is not None:
                source = case.source
                if actor != source.integration_actor_id:
                    raise PlatformError(403, "DECISION_SOURCE_SCOPE", "整合身分與原始事件來源不符。")
                if case.event["payload_sha256"] != digest:
                    entry = case.conflicts.get(digest)
                    store.ingest_keys.setdefault(request_key, (event_id, digest))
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
                except MemberSourceQuarantined as exc:
                    if quarantine_key not in store.source_quarantine:
                        store.source_quarantine[quarantine_key] = {
                            "event_id": event_id, "payload_sha256": digest, "reason_code": exc.code,
                            "received_at": wire_time(now), "resolved_at": None, "correlation_id": correlation_id,
                            # The authority's own timestamp for the condition (e.g. an
                            # EXPIRED binding's effective_until), distinct from received_at.
                            "source_time": wire_time(exc.source_time) if exc.source_time else None,
                        }
                        self._record_quarantine(store, tenant, event_id, actor, exc.code, now, correlation_id)
                    store.ingest_keys.setdefault(request_key, (event_id, digest))
                    return None, False, (exc.status, exc.code, exc.detail, exc.retryable)
            if previous and previous[1] != digest:
                raise PlatformError(409, "DECISION_IDEMPOTENCY_CONFLICT", "此冪等鍵已用於其他內容。")
            duplicate = case is not None
            if case is None:
                changes = self.intake.validate_new(source, event, now)
                case = DecisionCase(str(uuid4()), source, deepcopy(event), changes, now, now)
                self._record_change(store, case, "receive", actor, "pantheon_adapter", "analyst", None, now, correlation_id)
                store.cases[case.id] = store.events[(tenant, event_id)] = case
            store.ingest_keys[request_key] = (event_id, digest)
            quarantine_row = store.source_quarantine.get(quarantine_key)
            if quarantine_row is not None and quarantine_row["resolved_at"] is None:
                store.source_quarantine[quarantine_key]["resolved_at"] = wire_time(now)
            return {
                "decision_case_id": case.id, "event_id": event_id, "payload_sha256": digest,
                "status": "duplicate" if duplicate else "accepted", "received_at": wire_time(case.received_at),
            }, duplicate, None

        value, duplicate, error = self.repository.atomic(transaction)
        if error is not None:
            status, code, detail, retryable = error
            raise PlatformError(status, code, detail, retryable=retryable)
        assert value is not None
        return value, duplicate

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
            source_quarantine = [
                {**row, "source_time": row.get("source_time")}
                for (tenant, event_id, _), row in reversed(store.source_quarantine.items())
                if tenant == str(principal.tenant_id) and "research_supervisor" in principal.roles
                and kind != "model" and review_id is None and search.casefold() in event_id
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
                "items": [case.summary() for case in matches[:limit]],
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
        if (
            not reason or (action == "link_research") != (report_version_id is not None)
            or (action == "assign_research") != (analyst_id is not None)
        ):
            raise PlatformError(422, "DECISION_ACTION_INVALID", "請填寫操作原因及該操作要求的研究版本或分析師。")

        def transaction(store: DecisionStore) -> tuple[dict[str, Any] | None, bool, tuple[int, str, str, bool] | None]:
            case = self._stored_case(store, principal, case_id)
            prior = store.receipts.get(receipt_key)
            if prior:
                if prior[0] != fingerprint:
                    raise PlatformError(409, "DECISION_IDEMPOTENCY_CONFLICT", "此冪等鍵已用於其他操作。")
                return self._backfill_legacy_view(deepcopy(prior[1])), True, None
            if case.version != expected_version:
                raise PlatformError(412, "DECISION_VERSION_STALE", "案件已更新，請重新載入。")
            if action in {"retain_original", "assign_research"} and role != "research_supervisor":
                raise PlatformError(403, "DECISION_SUPERVISOR_REQUIRED", "需由研究主管處理隔離或指派研究。")
            if case.owner_actor_id not in (None, actor) and role != "research_supervisor":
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
                raise PlatformError(409, "DECISION_SOURCE_CLOSED", "原事件已失效，請由來源建立新事件。")
            if action not in self._actions(case, principal):
                raise PlatformError(409, "DECISION_ACTION_UNAVAILABLE", "案件目前狀態無法執行此操作。")

            row = None
            if action == "retain_original":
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
                    raise PlatformError(
                        409, "DECISION_RESEARCH_UNAVAILABLE",
                        "指定研究已失效、撤回、未正式發布或不符本次決策支持範圍。請重新核對或建立補研工作。",
                    )
                match = {field: match[field] for field in _LINKED_RESEARCH_FIELDS}
            if action in HANDOFF_ACTIONS:
                case.candidate_id, case.review_case_id = self._handoff(case, correlation_id)
                case.linked_research = match
            if action in {"take", "reopen"}:
                case.owner_actor_id = actor
            if row is not None:
                error = self._query(case, row, now)
                if error:
                    self._record_query(store, case, row, actor, role, now, correlation_id)
                    return None, False, (error.status, error.code, error.detail, error.retryable)
                row.update(resolved_at=wire_time(now), resolution_reason=reason, resolved_by=actor)
            elif action == "assign_research":
                self._assign(case, principal, analyst_id, key, correlation_id)
                case.assigned_analyst_id = analyst_id
            else:
                case.state = STAGES[action]
            if checked and case.source_block is not None and case.source_block["resolved_at"] is None:
                # Only clear the block once the requested action has itself fully
                # validated and is about to succeed -- a failed instruction (e.g.
                # an ambiguous retain_original target) must never incidentally
                # resolve it as a side effect of merely checking.
                case.source_block["resolved_at"] = wire_time(now)
            case.version += 1
            case.updated_at = now
            next_role = "pantheon_adapter" if action in {"request_evidence", "return_to_source"} else "analyst"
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

    def _block_source(
        self, store: DecisionStore, case: DecisionCase, error: MemberSourceQuarantined | SourceAuthorityUnknown,
        actor: str, role: str, now: datetime, correlation_id: str,
    ) -> None:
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
                    return
            case.source_history.append(case.source_block)
        case.source_block = block
        case.state = TERMINAL_STATES.get(error.code, case.state)
        case.version += 1
        case.updated_at = now
        self._record_change(store, case, "quarantine", actor, role, None if case.terminal else "research_supervisor",
                            error.code, now, correlation_id)

    @staticmethod
    def _backfill_legacy_view(value: dict[str, Any]) -> dict[str, Any]:
        # A replayed action receipt persisted before `source_block`/`queried_at`
        # existed would otherwise violate the current closed response contract
        # on an idempotent resend; backfill rather than guess their content.
        value["source_block"] = _block_view(value.get("source_block"))
        value["source_history"] = [_block_view(entry) for entry in value.get("source_history", [])]
        value["conflicts"] = [_conflict_view(row, value["event"]) for row in value.get("conflicts", [])]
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
        actions = self._actions(case, principal)
        return deepcopy({
            "id": case.id, "tenant_id": case.source.tenant_id, "version": case.version,
            "created_at": wire_time(case.received_at), "updated_at": wire_time(case.updated_at),
            "allowed_actions": actions, "state": case.state,
            "event": case.event, "changes": case.changes, "received_at": wire_time(case.received_at),
            "owner_actor_id": case.owner_actor_id, "candidate_id": case.candidate_id,
            "review_case_id": case.review_case_id, "linked_research": case.linked_research,
            "assigned_analyst_id": case.assigned_analyst_id,
            "eligible_analysts": self._eligible_analysts(case) if "assign_research" in actions else [],
            "formal_research": research, "conflicts": [_conflict_view(row, case.event) for row in case.conflicts.values()],
            "conflict_pending": case.conflict_pending, "timeline": case.timeline,
            "member_binding": case.source.member_binding.versions() if case.source.member_binding else None,
            "source_block": _block_view(case.source_block),
            "source_history": [_block_view(entry) for entry in case.source_history],
        })

    @staticmethod
    def _require_role(principal: Principal, roles: frozenset[str]) -> None:
        if not principal.enabled or principal.actor_type != "human" or principal.roles.isdisjoint(roles):
            raise PlatformError(403, "DECISION_ACCESS_DENIED", "需要有效研究職務及其授權範圍。")

    @staticmethod
    def _actions(case: DecisionCase, principal: Principal) -> list[str]:
        supervisor = "research_supervisor" in principal.roles
        if case.terminal or principal.roles.isdisjoint(WRITE_ROLES):
            return []
        if case.conflict_pending:
            return ["retain_original"] if supervisor else []
        if case.owner_actor_id not in (None, str(principal.actor_id)) and not supervisor:
            return []
        return list({
            "received": ("take",),
            "opened": ("link_research", "supplement", "request_evidence", "return_to_source"),
            "needs_evidence": ("reopen", "return_to_source"),
            "returned": ("reopen",),
            "handed_off": ("assign_research",) if supervisor and case.assigned_analyst_id is None else (),
        }[case.state])
