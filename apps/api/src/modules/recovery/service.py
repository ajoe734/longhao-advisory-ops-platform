"""Investigation history without authority to execute the underlying transactions."""
from __future__ import annotations

from bisect import bisect_right
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from hashlib import sha256
from typing import Any, Callable, Mapping
from uuid import UUID, uuid4

from longhao_platform.bus import HandlerSpec
from longhao_platform.types import Command, HandlerResult, PendingEvent, PlatformError, Principal, utc_now
from modules.people.policy import RecoveryAccess, SIGNING_ROLE
from modules.report_signature.domain import wire_time

from .sources import (
    HANDOFF_ROLES, LOOKUP_ONLY, ORIGINAL_SIGNER, READ_ROLES, REVIEW_ROLES, WRITE_ROLES, Observation, Original, RecoverySources,
)


RECOVERY_AGGREGATE = "provider_recovery"
RECOVERY_COMMAND = "m14.act_on_provider_recovery_case"
RECOVERY_WRITERS = frozenset().union(*WRITE_ROLES.values(), *REVIEW_ROLES.values(), {ORIGINAL_SIGNER})
HANDOFF_REASONS = ("callback_evidence_required", "provider_confirmation_required", "domain_follow_up")
PLANS = ("attach_receipt", "replay_event", "repair_data", "manual_resolution")
ROOT_CAUSES = ("provider_timeout", "callback_lost", "data_mismatch", "operator_error", "undetermined")
FOLLOW_UPS = ("none", "provider_improvement", "control_fix", "data_repair", "investigation")
# The fields each command requires, and their permitted values.
ACTIONS: dict[str, dict[str, tuple[str, ...]]] = {
    "query_original": {}, "handoff": {"reason": HANDOFF_REASONS}, "propose_plan": {"plan": PLANS},
    "approve_plan": {}, "close": {"root_cause": ROOT_CAUSES, "follow_up": FOLLOW_UPS},
}
RECORDED = ("plan", "root_cause", "follow_up")
RESOLUTIONS = ("propose_plan", "approve_plan", "close")


@dataclass
class Investigation:
    timeline: list[dict[str, Any]] = field(default_factory=list)
    last_lookup: dict[str, Any] | None = None
    handed_off: bool = False
    observed_ambiguity: bool = False
    # The case version after each command, and the original's revision at the last one.
    versions: list[int] = field(default_factory=list)
    source_revision: int = 0
    lookup_revision: int | None = None
    lookup_actor: str | None = None
    plan: dict[str, Any] | None = None
    closure: dict[str, Any] | None = None

    def version(self, original: Original) -> int:
        """Each command and each other revision of the original makes a held version stale."""
        return (self.versions[-1] if self.versions else 0) + original.revision - self.source_revision


class RecoveryWorkbench:
    """Persist only operator observations; never recreate the original transaction."""

    def __init__(self, runtime: Any, sources: RecoverySources, *, clock: Callable[[], datetime] = utc_now) -> None:
        self.runtime = runtime
        self.sources = sources
        self._clock = clock
        runtime.commands.register(HandlerSpec(
            RECOVERY_COMMAND, RECOVERY_AGGREGATE, "M14", RECOVERY_WRITERS, self._handle_command,
        ))

    def _authorize(
        self, principal: Principal, kind: str | None, *, previous: RecoveryAccess | None = None,
    ) -> RecoveryAccess:
        people = self.runtime.people
        access = people.recovery_access(principal) if people is not None else RecoveryAccess.from_roles(principal.roles)
        roles = READ_ROLES[kind] if kind else frozenset().union(*READ_ROLES.values())
        if not principal.enabled or principal.actor_type != "human" or access.roles.isdisjoint(roles):
            raise PlatformError(403, "RECOVERY_ACCESS_DENIED", "請使用有該業務範圍的工作身分。")
        if previous is not None and access != previous:
            raise PlatformError(403, "RECOVERY_ACCESS_DENIED", "查詢期間職權已變更，請重新載入。")
        return access

    @staticmethod
    def _history_only(original: Original) -> bool:
        return original.kind in LOOKUP_ONLY and not original.prior_anomaly

    def _original(
        self, principal: Principal, kind: str, original_id: str, now: datetime,
    ) -> tuple[Original, str | None]:
        access = self._authorize(principal, kind)
        rows = self.sources.read(principal, kind, now, original_id, access=access)
        # The domain read itself can span revocation. A replay skips the handler.
        self._authorize(principal, kind, previous=access)
        if not rows or (self._history_only(rows[0]) and not self._investigation(principal, rows[0]).timeline):
            raise PlatformError(404, "RECOVERY_ORIGINAL_NOT_FOUND", "找不到可查詢的原業務物件。")
        return rows[0], self._action_role(rows[0], principal, access)

    def _action_target(
        self, principal: Principal, kind: str, original_id: str, now: datetime,
    ) -> tuple[Original, str]:
        original, role = self._original(principal, kind, original_id, now)
        if role is None:
            raise PlatformError(403, "RECOVERY_ACTION_DENIED", "此身分只可讀取原業務結果。")
        return original, role

    def _reviewer(self, principal: Principal, original: Original) -> str | None:
        access = self._authorize(principal, original.kind)
        return self._action_role(original, principal, access, REVIEW_ROLES)

    def _command_target(
        self, principal: Principal, kind: str, original_id: str, now: datetime, action: str,
    ) -> tuple[Original, str]:
        if action not in RESOLUTIONS:
            return self._action_target(principal, kind, original_id, now)
        original, role = self._original(principal, kind, original_id, now)
        role = self._reviewer(principal, original) if action != "propose_plan" else role
        if role is None:
            raise PlatformError(403, "RECOVERY_ACTION_DENIED", "此身分只可讀取原業務結果。")
        return original, role

    def _investigation(self, principal: Principal, original: Original) -> Investigation:
        row = self.runtime.store.aggregate(principal.tenant_id, RECOVERY_AGGREGATE, UUID(original.id))
        return self._restore(row.state if row is not None else None, original)

    @staticmethod
    def _restore(state: Mapping[str, Any] | None, original: Original) -> Investigation:
        if state is None:
            return Investigation()
        if state["kind"] != original.kind:
            raise PlatformError(409, "RECOVERY_ORIGINAL_KIND_CONFLICT", "原物件已被不同業務類型使用。")
        return Investigation(**{key: value for key, value in state.items() if key != "kind"})

    def list(
        self, principal: Principal, kind: str | None, status: str | None, q: str, after: str | None, limit: int,
    ) -> dict[str, Any]:
        access = self._authorize(principal, kind)
        now = self._clock()
        rows = []
        for source_kind in (kind,) if kind else READ_ROLES:
            for source in self.sources.read(principal, source_kind, now, access=access):
                info = self._investigation(principal, source)
                if not info.timeline and (self._history_only(source) or (
                        source.state in {"succeeded", "closed"} and not source.prior_anomaly)):
                    continue
                role = self._action_role(source, principal, access)
                reviewer = self._action_role(source, principal, access, REVIEW_ROLES)
                summary = self._view(principal, source, info, role, reviewer, now, detail=False)
                if (status and status != summary["state"]) or q and not any(
                    q in (value or "").casefold()
                    for value in (source.id, source.related_id, source.correlation_id, source.reference, source.provider)
                ):
                    continue
                rows.append(summary)
        self._authorize(principal, kind, previous=access)
        rows.sort(key=lambda item: (item["started_at"], item["kind"], item["id"]), reverse=True)
        counts = {state: sum(row["state"] == state for row in rows)
                  for state in ("waiting", "unknown", "failed", "succeeded", "closed")}
        if after:
            index = next((i for i, row in enumerate(rows) if f"{row['kind']}:{row['id']}" == after), None)
            if index is None:
                raise PlatformError(422, "RECOVERY_CURSOR_INVALID", "請以相同篩選重新載入佇列。")
            rows = rows[index + 1:]
        page = rows[:limit]
        next_after = f"{page[-1]['kind']}:{page[-1]['id']}" if len(rows) > limit else None
        return {"items": page, "counts": counts, "next_after": next_after}

    def get(self, principal: Principal, kind: str, original_id: str) -> dict[str, Any]:
        now = self._clock()
        original, role = self._original(principal, kind, original_id, now)
        info = self._investigation(principal, original)
        return self._view(principal, original, info, role, self._reviewer(principal, original), now)

    def act(
        self, principal: Principal, kind: str, original_id: str, action: str, reason: str | None,
        expected_version: int, request_key: str, correlation_id: str,
        *, plan: str | None = None, root_cause: str | None = None, follow_up: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        if action not in ACTIONS:
            raise PlatformError(422, "RECOVERY_ACTION_INVALID", "不支援的恢復動作。")
        required = ACTIONS[action]
        values = {"reason": reason, "plan": plan, "root_cause": root_cause, "follow_up": follow_up}
        if any(values[name] not in choices for name, choices in required.items()):
            raise PlatformError(422, "RECOVERY_REASON_INVALID", "請選擇交接原因、恢復方案，或根因與後續工作。")
        if any(value is not None for name, value in values.items() if name not in required):
            raise PlatformError(422, "RECOVERY_REASON_INVALID", "此操作不可帶其他欄位。")
        if root_cause == "undetermined" and follow_up == "none":
            raise PlatformError(422, "RECOVERY_FOLLOW_UP_REQUIRED", "根因未明時須選擇後續工作。")
        if expected_version < 1:
            raise PlatformError(422, "RECOVERY_PRECONDITION_INVALID", "操作版號不正確。")
        command = Command(
            RECOVERY_COMMAND, RECOVERY_AGGREGATE, UUID(original_id), 0, request_key,
            {"kind": kind, "action": action, "reason": reason, "version": expected_version,
             **{name: values[name] for name in RECORDED if values[name] is not None}}, UUID(correlation_id),
        )
        try:
            # The store can return a receipt or version conflict before invoking
            # the handler. Recheck the actor's current scope even on those paths.
            original, role = self._command_target(principal, kind, original_id, self._clock(), action)
            # The number of commands the caller had seen. Later ones cannot change
            # it, so a retry still matches its receipt.
            seen = bisect_right(self._investigation(principal, original).versions, expected_version)
            command = replace(command, expected_version=seen)
            command_actor = principal
            if role == SIGNING_ROLE and role not in principal.roles:
                command_actor = replace(principal, roles=frozenset({ORIGINAL_SIGNER}))
            inbox = getattr(self.runtime, "decision_inbox", None)
            if kind == "signature" and inbox is not None:
                # Synthetic member checks read the platform store under M07,
                # M06 and the decision inbox. Take those locks before execute
                # enters the store, including on handoff and receipt replay.
                def execute_locked():
                    return inbox.repository.read(
                        lambda _: self.runtime.commands.execute(command, command_actor)
                    )

                result = self.sources.hold_signature(execute_locked)
            else:
                result = self.runtime.commands.execute(command, command_actor)
            if result.replayed:
                # The store may have waited for a writer before reading the receipt.
                _, current_role = self._command_target(principal, kind, original_id, self._clock(), action)
                if current_role != role:
                    raise PlatformError(403, "RECOVERY_ACTION_DENIED", "目前職務已無權執行此操作。")
        except PlatformError as exc:
            # CommandBus already audits its own broad-role denials. The detailed
            # original-object boundary below is ours, so record only that denial.
            if exc.status == 403 and exc.code not in {"AUTHORIZATION_DENIED", "ACTOR_DISABLED"}:
                self.runtime.store.record_denial(command, principal, exc.code)
            raise
        return dict(result.response), result.replayed

    def _handle_command(self, state: dict[str, Any] | None, command: Command, principal: Principal) -> HandlerResult:
        kind, action, reason = command.payload["kind"], command.payload["action"], command.payload.get("reason")
        now = self._clock()
        original, role = self._command_target(principal, kind, str(command.aggregate_id), now, action)
        investigation = self._restore(state, original)
        if action in RESOLUTIONS:
            available = self._resolutions(principal, original, investigation,
                                          role if action == "propose_plan" else None, role)
        else:
            available = self._actions(original, investigation, role)
        if action not in available:
            raise PlatformError(409, "RECOVERY_ACTION_UNAVAILABLE", "請先查詢原筆，或重新載入已完成案件。")
        if command.payload["version"] != investigation.version(original):
            raise PlatformError(412, "RECOVERY_SOURCE_CHANGED", "原業務物件已有更新，請重新載入。")

        correlation_id = str(command.correlation_id)
        if action == "query_original":
            digest = sha256(f"{principal.tenant_id}:{kind}:{principal.actor_id}:{command.idempotency_key}".encode()).hexdigest()

            def recheck() -> Original:
                # Re-read HR and the owning domain after provider I/O. A remaining
                # read role cannot substitute for the role that started the lookup.
                current, current_role = self._action_target(principal, kind, str(command.aggregate_id), self._clock())
                if current_role != role:
                    raise PlatformError(403, "RECOVERY_ACTION_DENIED", "目前職務已無權執行此操作。")
                return current

            result = self.sources.lookup(principal, original, f"ux4-recovery:{digest}", correlation_id, recheck)
            current = recheck()
            if kind in LOOKUP_ONLY and current != original:
                raise PlatformError(412, "RECOVERY_SOURCE_CHANGED", "原業務物件已有更新，請重新載入。")
            if kind == "signature" and (current.related_id != original.related_id
                                        or current.owner_actor_id != original.owner_actor_id
                                        or current.key_fingerprint != original.key_fingerprint):
                raise PlatformError(412, "RECOVERY_SOURCE_CHANGED", "原業務物件已有更新，請重新載入。")
            original = current
            investigation.last_lookup = self._observation(result, self._clock(), correlation_id)
            investigation.observed_ambiguity |= result.state != "waiting"
            investigation.lookup_revision, investigation.lookup_actor = original.revision, str(principal.actor_id)
        elif action == "handoff":
            investigation.handed_off = True
        else:
            self._resolve(principal, original, investigation, role, command.payload, wire_time(now))

        investigation.timeline.append({
            "id": str(uuid4()), "action": action, "actor_id": str(principal.actor_id), "actor_role": role,
            "assigned_role": HANDOFF_ROLES[kind] if action == "handoff" else None,
            "reason": reason, "at": wire_time(now), "correlation_id": correlation_id,
            "observation": investigation.last_lookup["state"] if action == "query_original" else None,
            **{name: command.payload[name] for name in RECORDED if name in command.payload},
        })
        # The response shows what this lookup changed or found on the original.
        investigation.versions.append(command.payload["version"] + 1)
        investigation.source_revision = original.revision
        response = self._view(principal, original, investigation, role, self._reviewer(principal, original), self._clock())
        event = PendingEvent("operations.recovery_recorded", {
            "original_id": original.id, "kind": original.kind, "action": action, "state": response["state"],
            "responsible_role": response["responsible_role"], "observed_at": wire_time(now),
        })
        return HandlerResult(
            state={"kind": original.kind, **asdict(investigation)}, events=(event,), response=response,
            classification="internal",
            changed_fields=({"query_original": "last_lookup", "handoff": "responsible_role", "close": "closure"}
                            .get(action, "plan"),),
        )

    @staticmethod
    def _observation(result: Observation, now: datetime, correlation_id: str) -> dict[str, Any]:
        return {
            "state": result.state, "provider_ref": result.provider_ref, "unavailable": result.unavailable,
            "at": wire_time(now), "correlation_id": correlation_id,
        }

    @staticmethod
    def _action_role(original: Original, principal: Principal, access: RecoveryAccess,
                     duties: Mapping[str, tuple[str, ...]] = WRITE_ROLES) -> str | None:
        return next((
            role for role in duties[original.kind] if role in access.roles
            and (role != SIGNING_ROLE or original.owner_actor_id == str(principal.actor_id))
        ), None)

    @staticmethod
    def _actions(original: Original, info: Investigation, role: str | None) -> list[str]:
        if role is None or original.state in {"succeeded", "closed"}:
            return []
        actions = ["query_original"]
        if info.last_lookup is not None and not info.handed_off:
            actions.append("handoff")
        return actions

    @staticmethod
    def _plans(original: Original, info: Investigation) -> list[str]:
        """Plans whose prerequisite is met by the latest look at this exact original."""
        if original.kind in LOOKUP_ONLY:
            return []
        found, plans = info.last_lookup, []
        if (found and not found["unavailable"] and found["state"] in ("succeeded", "failed")
                and info.lookup_revision == original.revision):
            plans += ["attach_receipt", "repair_data"]
            if found["state"] == "failed":
                # Repeat only what the provider confirms never took effect.
                plans.append("replay_event")
        if info.handed_off:
            plans.append("manual_resolution")
        return plans

    @staticmethod
    def _live_plan(original: Original, info: Investigation) -> dict[str, Any] | None:
        """A plan stops applying as soon as the original has another result."""
        return info.plan if info.plan and info.plan["source_revision"] == original.revision else None

    @staticmethod
    def _closed(original: Original, info: Investigation) -> bool:
        """A closure outlives later progress of the same result. Another result reopens the case."""
        return info.closure is not None and info.closure["result_revision"] == original.result_revision

    def _resolutions(self, principal: Principal, original: Original, info: Investigation,
                     role: str | None, reviewer: str | None) -> list[str]:
        if self._closed(original, info):
            return []
        actor, plan, actions = str(principal.actor_id), self._live_plan(original, info), []
        finished = original.state in {"succeeded", "closed"}
        if role and not finished and plan is None and self._plans(original, info):
            actions.append("propose_plan")
        if reviewer and not finished and plan and plan["approval"] is None and actor != plan["proposed_by"]:
            actions.append("approve_plan")
        # The owning domain must show the result. Neither a lookup nor an approval finishes a case.
        confirmed = finished or (original.state == "failed" and plan is not None and plan["approval"] is not None)
        involved = {info.lookup_actor, (info.plan or {}).get("proposed_by")}
        if original.kind in LOOKUP_ONLY:
            involved.update(entry["actor_id"] for entry in info.timeline if entry["action"] in {"query_original", "handoff"})
        if reviewer and confirmed and info.timeline and actor not in involved:
            actions.append("close")
        return actions

    def _resolve(self, principal: Principal, original: Original, info: Investigation, role: str,
                 payload: Mapping[str, Any], at: str) -> None:
        actor = str(principal.actor_id)
        if payload["action"] == "propose_plan":
            if payload["plan"] not in self._plans(original, info):
                raise PlatformError(409, "RECOVERY_PLAN_UNAVAILABLE", "此方案的前置證據不足，請先查詢原筆或交接。")
            info.plan = {"plan": payload["plan"], "proposed_by": actor, "proposed_role": role, "proposed_at": at,
                         "evidence": info.last_lookup, "source_revision": original.revision, "approval": None}
        elif payload["action"] == "approve_plan":
            info.plan = {**info.plan, "approval": {"actor_id": actor, "actor_role": role, "at": at}}
        else:
            effects = self.sources.effects(principal, original)
            if effects > 1:
                raise PlatformError(409, "RECOVERY_DUPLICATE_EFFECT", "原業務有重複結果，影響解除前不可結案。")
            if original.state == "succeeded" and effects != 1:
                raise PlatformError(409, "RECOVERY_EFFECT_UNCONFIRMED", "查無原業務成立紀錄，核對前不可結案。")
            info.closure = {"root_cause": payload["root_cause"], "follow_up": payload["follow_up"],
                            "actor_id": actor, "actor_role": role, "at": at, "effects": effects, "domain_state": original.domain_state,
                            "result_revision": original.result_revision}

    def _resolution(self, principal: Principal, original: Original, info: Investigation, role: str | None,
                    reviewer: str | None) -> dict[str, Any]:
        plan, closure = info.plan, info.closure
        return {
            "plans": self._plans(original, info),
            "plan": {**{key: item for key, item in plan.items() if key != "source_revision"},
                     "current": self._live_plan(original, info) is not None} if plan else None,
            "closure": {**{key: item for key, item in closure.items() if key != "result_revision"},
                        "current": self._closed(original, info)} if closure else None,
            "allowed_actions": self._resolutions(principal, original, info, role, reviewer),
        }

    def _view(
        self, principal: Principal, original: Original, info: Investigation, role: str | None, reviewer: str | None,
        now: datetime, *, detail: bool = True,
    ) -> dict[str, Any]:
        state = original.state
        if state == "waiting" and info.observed_ambiguity:
            state = "unknown"
        terminal = state in {"succeeded", "failed", "closed"}
        stop = original.updated_at if terminal else now
        value = {
            "id": original.id, "kind": original.kind, "related_id": original.related_id, "state": state,
            "domain_state": original.domain_state, "version": info.version(original),
            "provider": original.provider, "provider_ref": original.reference,
            "lookup_key_sha256": original.key_fingerprint, "correlation_id": original.correlation_id,
            "started_at": wire_time(original.started_at), "wait_seconds": max(0, int((stop - original.started_at).total_seconds())),
            "last_receipt": original.last_receipt, "last_lookup": info.last_lookup,
            "responsible_role": HANDOFF_ROLES[original.kind] if info.handed_off else None,
            "allowed_actions": self._actions(original, info, role),
        }
        if info.timeline:
            # Nothing can be planned or closed before the original has been investigated.
            value["resolution"] = self._resolution(principal, original, info, role, reviewer)
        if detail:
            value["timeline"] = info.timeline
        return deepcopy(value)
