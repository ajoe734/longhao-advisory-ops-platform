"""What research, signing and publication may rely on from a Decision case.

The original event stays with M05. Research reads it here together with the source's current
answer, and M07 asks again before it writes, freezes or signs a report for the decision.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from functools import partial
from typing import Any, Callable

from longhao_platform.types import PlatformError
from modules.pantheon_intake.domain import wire_time
from modules.report_signature.domain import ConflictError, DependencyUnavailableError

from .intake import SourceAuthorityUnknown
from .research import MEMBER_REVIEW_SCOPE, MODEL_REVIEW_SCOPE
from .service import DecisionCase, DecisionInbox, ResearchState

GUARDED_OPERATIONS = frozenset({"create_report_version", "record_report_review", "freeze_report_version", "request_analyst_signature"})


def hold_research(world: Any, command: Callable[[], Any]) -> Any:
    """Run a command that needs M06, M07 and the decision to stand still together.

    One order for everyone: event relay, M13, M08, M07, M06, then M05. The relay delivers into every module,
    M13 asks M08 what was published, M08 checks a package in M07 before it publishes, and M07 asks M06 and
    M05 before it signs. A command that held M05 first and then asked M07 would wait for a signer that waits
    for it. A module's own read keeps its writers out until it returns, and what the command commits inside
    it stays committed."""
    for module in ("M06", "M07", "M08", "M13"):
        if (bound := world.modules.get(module)) is not None:
            command = partial(bound.repository.read, lambda _state, inner=command: inner())
    with world._lock:
        return command()


class WorldResearchState(ResearchState):
    """The review case in M06 and the report versions in M07 behind a decision."""

    def __init__(self, world: Any) -> None:
        self._world = world

    def _read(self, module: str, reader: Callable[[Any], Any], missing: Any) -> Any:
        bound = self._world.modules.get(module)
        return missing if bound is None else bound.repository.read(reader)

    def hold(self, command: Callable[[], Any]) -> Any:
        return hold_research(self._world, command)

    def assignees(self, cases: list[DecisionCase]) -> dict[str, str | None]:
        def read(state) -> dict[str, str | None]:
            found = {case.id: state.cases.get((case.source.tenant_id, case.review_case_id)) for case in cases if case.review_case_id}
            return {key: row.assignee_id for key, row in found.items() if row is not None}

        return {**super().assignees(cases), **(self._read("M06", read, {}) if any(case.review_case_id for case in cases) else {})}

    def decline_block(self, case: DecisionCase) -> str | None:
        if case.state != "handed_off" or not case.review_case_id:
            return None
        tenant = case.source.tenant_id

        def read(state) -> str | None:
            reports = {row.id for row in state.reports.values() if row.tenant_id == tenant and row.review_case_id == case.review_case_id}
            versions = [row for row in state.versions.values() if row.tenant_id == tenant and (
                row.report_id in reports or case.candidate_id is not None and row.source_candidate_id == case.candidate_id)]
            if any(row.status == "signature_pending" for row in versions):
                return "signature_pending"
            return "signed" if any(row.status == "signed" or row.signature_id is not None for row in versions) else None

        return self._read("M07", read, None)


class DecisionResearchPort:
    """Read-only. A stop is recorded by the case commands and the source notice worker."""

    is_fake = False

    def __init__(self, inbox: DecisionInbox) -> None:
        self._inbox = inbox

    def _case(self, tenant_id: str, review_case_id: str) -> DecisionCase | None:
        return self._inbox.repository.read(lambda store: next((
            row for row in store.cases.values()
            if row.source.tenant_id == tenant_id and row.review_case_id == review_case_id and row.candidate_id is not None
        ), None))

    def stop(self, case: DecisionCase, now: datetime) -> tuple[str, str, bool] | None:
        """Why nothing may be signed or sent for this decision right now, and whether to retry."""
        if case.terminal:
            code = "DECISION_DECLINED" if case.state == "declined" else case.source_block["reason_code"]
            return code, "決策來源已失效或本案不採用。", False
        if case.conflict_pending:
            return "DECISION_CONFLICT_PENDING", "決策來源有未處置的版本衝突。", False
        intake = self._inbox.intake
        try:
            condition = intake.check_current_source(case.source, case.event, now)
            if condition is None:
                intake.verify_evidence(case.source, case.event, decision_case_id=case.id)
        except SourceAuthorityUnknown as exc:
            return exc.code, exc.detail, True
        except PlatformError as exc:
            return exc.code, exc.detail, False
        return (condition.code, condition.detail, False) if condition else None

    def get_case_for_review(self, tenant_id: str, review_case_id: str, *, member_access=None) -> dict | None:
        case = self._case(tenant_id, review_case_id)
        if case is None or case.state != "handed_off":
            return None  # Closed work leaves research. Its history stays on the decision case.
        now = self._inbox._clock()
        if case.source.kind == "member":
            if not member_access:
                raise PlatformError(404, "RESEARCH_SOURCE_NOT_FOUND", "會員研究需要專屬授權。")
            actor, assignee = member_access
            if case.conflict_pending or not assignee or case.assigned_analyst_id != assignee:
                return None
            self._inbox.intake.authorize_research(case.source, case.event, now, actor, assignee, decision_case_id=case.id)
        elif member_access:
            return None
        stopped = self.stop(case, now)
        if stopped and case.source.kind == "member":
            return None
        return deepcopy({
            "id": case.id, "tenant_id": case.source.tenant_id, "review_case_id": case.review_case_id,
            "candidate_id": case.candidate_id, "state": case.state,
            # The research contract has one flag for "check the source before you continue".
            "conflict_pending": stopped is not None,
            "linked_research": case.linked_research, "event": case.event,
            "source": self.source_package(case, stopped, now),
        })

    def source_package(self, case: DecisionCase, stopped: tuple[str, str, bool] | None, now: datetime) -> dict[str, Any]:
        """Source, legal owner, attachments, version, clocks and authorisation of the version in use."""
        event, binding = case.event, case.source.member_binding
        return {
            "event_id": event["event_id"], "event_version": event["event_version"], "payload_sha256": event["payload_sha256"],
            **case.source.reference(),
            "legal_owner_ref": case.source.owner_ref if case.source.kind == "model" else None,
            "data_at": event["data_at"], "decided_at": event["decided_at"], "executed_at": event["executed_at"],
            "research_at": event["research_at"], "received_at": wire_time(case.event_received_at or case.received_at),
            "attachments": self._inbox.intake.evidence_states(case.source, event),
            "authorization": {"license_scope_ref": MEMBER_REVIEW_SCOPE if binding else MODEL_REVIEW_SCOPE,
                              "member_binding": binding.versions() if binding else None},
            "replaced_versions": [
                {"event_version": row["event"]["event_version"], "payload_sha256": row["event"]["payload_sha256"],
                 "received_at": row["received_at"], "replaced_at": row["replaced_at"]}
                for row in case.superseded_versions
            ],
            "usable": stopped is None, "stop_reason": stopped[0] if stopped else None, "checked_at": wire_time(now),
        }

    def lost(self, case_id: str) -> bool:
        """The source has said this decision no longer stands. "Cannot tell" is left to the delivery gate."""
        case = self._inbox.repository.read(lambda store: store.cases.get(case_id))
        stopped = self.stop(case, self._inbox._clock()) if case else None
        return stopped is not None and not stopped[2]

    def guard(self, access: Callable[..., None]) -> Callable[..., None]:
        """Keep M07's own access check, then require that the decision still stands."""

        def check(context, operation, case_id, report, versions, request, signer, store) -> None:
            access(context, operation, case_id, report, versions, request, signer, store)
            if operation not in GUARDED_OPERATIONS or request.get("research_intake_only"):
                return
            case = self._case(context.tenant_id, case_id)
            if case is None:
                return
            stopped = self.stop(case, self._inbox._clock())
            if stopped:
                code, detail, retryable = stopped
                raise (DependencyUnavailableError if retryable else ConflictError)(detail, code=code.lower())
            if operation == "create_report_version":
                based_on = next((row for row in versions if row.id == request.get("supersedes_version_id")), None)
                current = not case.superseded_versions or based_on is None or (
                    wire_time(based_on.created_at) > case.superseded_versions[-1]["replaced_at"])
            else:
                version = next((row for row in versions if row.id == request.get("report_version_id")), None)
                scope = version.decision_scope if version else None
                current = not scope or scope["event_sha256"] == case.event["payload_sha256"]
            if not current:
                raise ConflictError("決策來源已採用新版，請以新版重新覆核。", code="decision_version_changed")

        return check
