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


def _conflict_view(row: dict[str, Any]) -> dict[str, Any]:
    # The stored row also carries the full conflicting event payload for
    # query_conflict_source/diffing; that is never part of the wire contract.
    return {
        "payload_sha256": row["payload_sha256"], "event_version": row["event_version"],
        "received_at": row["received_at"], "resolved_at": row["resolved_at"],
        "resolution_reason": row.get("resolution_reason"),
        "query_state": row.get("query_state"), "source_time": row.get("source_time"),
        "queried_at": row.get("queried_at"),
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

    @property
    def conflict_pending(self) -> bool:
        return any(row["resolved_at"] is None for row in self.conflicts.values())

    def summary(self) -> dict[str, Any]:
        return {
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
            if case is not None and case.event["payload_sha256"] == digest:
                # An authenticated replay returns the original receipt even
                # after the member's live entitlement or authorization ends.
                source = case.source
                if actor != source.integration_actor_id:
                    raise PlatformError(403, "DECISION_SOURCE_SCOPE", "整合身分與原始事件來源不符。")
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
                except SourceAuthorityUnknown as exc:
                    if case is None:
                        # No established case exists yet; nothing to block, let the
                        # whole transaction roll back so a retry is a plain fresh ingest.
                        raise
                    # An existing case must keep its original receipt untouched and
                    # stay blocked -- query time, version and reason persist -- until
                    # this exact resent version is itself re-verified; the authority
                    # merely answering again later must not silently clear the block.
                    entry = case.conflicts.get(digest)
                    if entry is None:
                        case.conflicts[digest] = {
                            "payload_sha256": digest, "event_version": event["event_version"],
                            "received_at": wire_time(now), "resolved_at": None, "resolution_reason": None,
                            "query_state": None, "source_time": None, "queried_at": wire_time(now),
                            "event": deepcopy(event),
                        }
                        case.version += 1
                        case.updated_at = now
                        self._record_change(store, case, "quarantine", actor, "pantheon_adapter", "research_supervisor", exc.code, now, correlation_id)
                    else:
                        # A second (or later) query attempt against the same isolated
                        # version is itself a state change worth its own time -- and,
                        # if it reverses a prior confirmation, its own version/audit.
                        entry["queried_at"] = wire_time(now)
                        if entry.get("query_state") is not None:
                            entry["query_state"] = None
                            case.version += 1
                            case.updated_at = now
                            self._record_change(store, case, "quarantine", actor, "pantheon_adapter", "research_supervisor", exc.code, now, correlation_id)
                    store.ingest_keys.setdefault(request_key, (event_id, digest))
                    return None, False, (exc.status, exc.code, exc.detail, exc.retryable)
                if case is not None and digest in case.conflicts and case.conflicts[digest]["resolved_at"] is None:
                    # The same previously-unknown version has now been positively
                    # re-verified; record that it is no longer unknown, but a human
                    # decision (retain_original) still has to resolve it.
                    entry = case.conflicts[digest]
                    entry["queried_at"] = wire_time(now)
                    if entry.get("query_state") != "confirmed":
                        entry["query_state"] = "confirmed"
                        case.version += 1
                        case.updated_at = now
                        self._record_change(store, case, "quarantine", actor, "pantheon_adapter", "research_supervisor", digest, now, correlation_id)
            if case is not None and case.event["payload_sha256"] != digest:
                entry = case.conflicts.get(digest)
                if entry is None:
                    case.conflicts[digest] = {
                        "payload_sha256": digest, "event_version": event["event_version"],
                        "received_at": wire_time(now), "resolved_at": None, "resolution_reason": None,
                        "query_state": None, "source_time": None, "queried_at": None, "event": deepcopy(event),
                    }
                    case.version += 1
                    case.updated_at = now
                    self._record_change(store, case, "quarantine", actor, "pantheon_adapter", "research_supervisor", digest, now, correlation_id)
                elif entry.get("event") is None and entry["resolved_at"] is None:
                    # A legacy (pre-upgrade) isolated row recorded only the base
                    # columns; the same digest resent now restores the content a
                    # retain_original re-verification needs, instead of staying
                    # permanently stuck on a missing payload.
                    entry["event"] = deepcopy(event)
                    case.version += 1
                    case.updated_at = now
                    self._record_change(store, case, "quarantine", actor, "pantheon_adapter", "research_supervisor", "content_restored", now, correlation_id)
                store.ingest_keys.setdefault(request_key, (event_id, digest))
                return None, False, (409, "DECISION_HASH_CONFLICT", "同一事件的不同雜湊已隔離，保留原始事件。", False)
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
                row for (tenant, event_id, _), row in reversed(store.source_quarantine.items())
                if tenant == str(principal.tenant_id) and "research_supervisor" in principal.roles
                and kind != "model" and review_id is None and search.casefold() in event_id
            ]
            counts = {
                "pending": sum(case.state in {"received", "opened"} and not case.conflict_pending for case in matches),
                "needs_evidence": sum(case.state == "needs_evidence" and not case.conflict_pending for case in matches),
                "returned": sum(case.state == "returned" and not case.conflict_pending for case in matches),
                "quarantined": sum(case.conflict_pending for case in matches)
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
            if action not in self._actions(case, principal):
                raise PlatformError(409, "DECISION_ACTION_UNAVAILABLE", "案件目前狀態無法執行此操作。")

            now = self._clock()
            checked = action in {"take", "reopen", "retain_original", "assign_research", *HANDOFF_ACTIONS}
            if checked:
                # A live re-check against the source authority, not just the hash
                # recorded at intake; a binding that has since expired, been
                # deactivated, had its consent withdrawn, or a model/pool
                # withdrawn from the registry must be a distinct, persisted
                # terminal condition instead of only an ephemeral error that
                # leaves the case looking untouched on the next read.
                quarantine = self.intake.check_current_source(case.source, case.event, now)
                if quarantine is not None:
                    if (
                        case.source_block is None or case.source_block["resolved_at"] is not None
                        or case.source_block["reason_code"] != quarantine.code
                    ):
                        # Refresh to the latest confirmed reason even when a block
                        # is already in place -- the condition can itself change
                        # (e.g. expired, then separately deactivated) and the
                        # persisted state must reflect what was most recently
                        # confirmed, not freeze at the first-ever reason.
                        case.source_block = {
                            "reason_code": quarantine.code,
                            "source_time": wire_time(quarantine.source_time) if quarantine.source_time else None,
                            "blocked_at": wire_time(now), "resolved_at": None,
                        }
                        case.version += 1
                        case.updated_at = now
                        self._record_change(store, case, "quarantine", actor, "pantheon_adapter", "research_supervisor", quarantine.code, now, correlation_id)
                    return None, False, (409, quarantine.code, quarantine.detail, False)
                self.intake.verify_evidence(case.source, case.event)
            research = self._find_research(case, now) if action == "link_research" else None
            if research is not None:
                match = next((row for row in research if row["report_version_id"] == report_version_id), None)
                if match is None:
                    raise PlatformError(409, "DECISION_RESEARCH_UNAVAILABLE", "指定研究已失效、未正式發布或標的不符。")
            else:
                match = None
            if action in HANDOFF_ACTIONS:
                case.candidate_id, case.review_case_id = self._handoff(case, correlation_id)
                case.linked_research = match
            if action in {"take", "reopen"}:
                case.owner_actor_id = actor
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
                if row.get("event") is None:
                    # A legacy (pre-upgrade) isolated row recorded only the base
                    # columns and carries no content to re-verify; this is a
                    # recoverable pending state (resend the same digest, or wait
                    # for the authority), never a guessed verification.
                    row["queried_at"] = wire_time(now)
                    return None, False, (503, "DECISION_CONFLICT_CONTENT_MISSING", "原始事件內容缺失，請待來源重送或重新查核後再處置。", True)
                # A typed reason is never a substitute for an actual source-authority
                # check: only an isolated version that this explicit re-verification
                # can conclusively place (confirmed or not found) may be resolved;
                # an authority that still cannot answer keeps the block in place.
                known_versions = [(case.event["event_version"], case.event["payload_sha256"])] + [
                    (other["event_version"], other_digest) for other_digest, other in case.conflicts.items()
                    if other_digest != target and other["resolved_at"] is not None and other.get("query_state") == "confirmed"
                ]
                query_state, source_time = self.intake.query_conflict_source(case.source, row["event"], now, known_versions)
                row["queried_at"] = wire_time(now)
                if query_state == "unknown":
                    if row.get("query_state") is not None:
                        row["query_state"] = None
                        case.version += 1
                        case.updated_at = now
                        self._record_change(store, case, "quarantine", actor, role, "research_supervisor", "DECISION_SOURCE_QUERY_UNKNOWN", now, correlation_id)
                    return None, False, (503, "DECISION_SOURCE_QUERY_UNKNOWN", "會員來源目前無法查核，請稍後重試。", True)
                row["resolved_at"] = wire_time(now)
                row["resolution_reason"] = reason
                row["query_state"] = query_state
                row["source_time"] = wire_time(source_time) if source_time else None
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
            self._record_change(store, case, action, actor, role, next_role, reason, now, correlation_id)
            # Read dependencies before the handoff or on the next GET, so a read failure
            # cannot turn a committed staff action into an ambiguous HTTP response.
            value = self._view(case, principal, research=research if research is not None else [])
            store.receipts[receipt_key] = (fingerprint, value)
            return value, False, None

        value, replayed, error = self.repository.atomic(transaction)
        if error is not None:
            status, code, detail, retryable = error
            raise PlatformError(status, code, detail, retryable=retryable)
        assert value is not None
        return value, replayed

    @staticmethod
    def _backfill_legacy_view(value: dict[str, Any]) -> dict[str, Any]:
        # A replayed action receipt persisted before `source_block`/`queried_at`
        # existed would otherwise violate the current closed response contract
        # on an idempotent resend; backfill rather than guess their content.
        value.setdefault("source_block", None)
        for row in value.get("conflicts", []):
            row.setdefault("queried_at", None)
        return value

    def _stored_case(self, store: DecisionStore, principal: Principal, case_id: str) -> DecisionCase:
        case = store.cases.get(case_id)
        if case is None or not case.source.visible_to(principal):
            raise PlatformError(404, "DECISION_CASE_NOT_FOUND", "找不到決策案件。")
        return case

    def _record_change(
        self, store: DecisionStore, case: DecisionCase, action: str, actor: str, role: str, next_role: str | None,
        reason: str | None, when: datetime, correlation_id: str,
    ) -> None:
        case.record(action, actor, role, next_role, reason, when, correlation_id)
        audit_id, outbox_id = str(uuid4()), str(uuid4())
        recorded_at = wire_time(when)
        store.audit_events.append({
            "id": audit_id, "tenant_id": case.source.tenant_id, "decision_case_id": case.id, "event_id": case.event["event_id"],
            "action": action, "actor_id": actor, "actor_role": role, "correlation_id": correlation_id,
            "recorded_at": recorded_at,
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
            research = self._find_research(case, self._clock()) if case.state == "opened" and not case.conflict_pending else []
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
            "formal_research": research, "conflicts": [_conflict_view(row) for row in case.conflicts.values()],
            "conflict_pending": case.conflict_pending, "timeline": case.timeline,
            "member_binding": case.source.member_binding.versions() if case.source.member_binding else None,
            "source_block": case.source_block,
        })

    @staticmethod
    def _require_role(principal: Principal, roles: frozenset[str]) -> None:
        if not principal.enabled or principal.actor_type != "human" or principal.roles.isdisjoint(roles):
            raise PlatformError(403, "DECISION_ACCESS_DENIED", "需要有效研究職務及其授權範圍。")

    @staticmethod
    def _actions(case: DecisionCase, principal: Principal) -> list[str]:
        supervisor = "research_supervisor" in principal.roles
        if principal.roles.isdisjoint(WRITE_ROLES):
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
