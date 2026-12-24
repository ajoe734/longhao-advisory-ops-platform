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

from .sources import HANDOFF_ROLES, ORIGINAL_SIGNER, READ_ROLES, WRITE_ROLES, Observation, Original, RecoverySources


RECOVERY_AGGREGATE = "provider_recovery"
RECOVERY_COMMAND = "m14.act_on_provider_recovery_case"
RECOVERY_WRITERS = frozenset().union(*WRITE_ROLES.values(), {ORIGINAL_SIGNER})


@dataclass
class Investigation:
    timeline: list[dict[str, Any]] = field(default_factory=list)
    last_lookup: dict[str, Any] | None = None
    handed_off: bool = False
    observed_ambiguity: bool = False
    # The case version after each command, and the original's revision at the last one.
    versions: list[int] = field(default_factory=list)
    source_revision: int = 0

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

    def _original(
        self, principal: Principal, kind: str, original_id: str, now: datetime,
    ) -> tuple[Original, str | None]:
        access = self._authorize(principal, kind)
        rows = self.sources.read(principal, kind, now, original_id, access=access)
        # The domain read itself can span revocation. A replay skips the handler.
        self._authorize(principal, kind, previous=access)
        if not rows:
            raise PlatformError(404, "RECOVERY_ORIGINAL_NOT_FOUND", "找不到可查詢的原業務物件。")
        return rows[0], self._action_role(rows[0], principal, access)

    def _action_target(
        self, principal: Principal, kind: str, original_id: str, now: datetime,
    ) -> tuple[Original, str]:
        original, role = self._original(principal, kind, original_id, now)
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
                if source.state in {"succeeded", "closed"} and not source.prior_anomaly and not info.timeline:
                    continue
                role = self._action_role(source, principal, access)
                summary = self._view(source, info, role, now, detail=False)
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
        return self._view(original, self._investigation(principal, original), role, now)

    def act(
        self, principal: Principal, kind: str, original_id: str, action: str, reason: str | None,
        expected_version: int, request_key: str, correlation_id: str,
    ) -> tuple[dict[str, Any], bool]:
        if action not in {"query_original", "handoff"}:
            raise PlatformError(422, "RECOVERY_ACTION_INVALID", "不支援的恢復動作。")
        if action == "handoff" and reason not in {"callback_evidence_required", "provider_confirmation_required", "domain_follow_up"}:
            raise PlatformError(422, "RECOVERY_REASON_INVALID", "請選擇交接原因。")
        if action == "query_original" and reason is not None:
            raise PlatformError(422, "RECOVERY_REASON_INVALID", "查詢原筆不可帶交接原因。")
        if expected_version < 1:
            raise PlatformError(422, "RECOVERY_PRECONDITION_INVALID", "操作版號不正確。")
        command = Command(
            RECOVERY_COMMAND, RECOVERY_AGGREGATE, UUID(original_id), 0, request_key,
            {"kind": kind, "action": action, "reason": reason, "version": expected_version}, UUID(correlation_id),
        )
        try:
            # The store can return a receipt or version conflict before invoking
            # the handler. Recheck the actor's current scope even on those paths.
            original, role = self._action_target(principal, kind, original_id, self._clock())
            # The number of commands the caller had seen. Later ones cannot change
            # it, so a retry still matches its receipt.
            seen = bisect_right(self._investigation(principal, original).versions, expected_version)
            command = replace(command, expected_version=seen)
            command_actor = principal
            if role == SIGNING_ROLE and role not in principal.roles:
                command_actor = replace(principal, roles=frozenset({ORIGINAL_SIGNER}))
            result = self.runtime.commands.execute(command, command_actor)
            if result.replayed:
                # The store may have waited for a writer before reading the receipt.
                _, current_role = self._action_target(principal, kind, original_id, self._clock())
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
        original, role = self._action_target(principal, kind, str(command.aggregate_id), now)
        investigation = self._restore(state, original)
        if action not in self._actions(original, investigation, role):
            raise PlatformError(409, "RECOVERY_ACTION_UNAVAILABLE", "請先查詢原筆，或重新載入已完成案件。")
        if command.payload["version"] != investigation.version(original):
            raise PlatformError(412, "RECOVERY_SOURCE_CHANGED", "原業務物件已有更新，請重新載入。")

        correlation_id = str(command.correlation_id)
        if action == "query_original":
            digest = sha256(f"{principal.tenant_id}:{kind}:{principal.actor_id}:{command.idempotency_key}".encode()).hexdigest()
            result = self.sources.lookup(principal, original, f"ux4-recovery:{digest}", correlation_id)
            # Re-read HR and the owning domain after provider I/O. A remaining
            # read role cannot substitute for the role that started the lookup.
            current, current_role = self._action_target(principal, kind, str(command.aggregate_id), self._clock())
            if current_role != role:
                raise PlatformError(403, "RECOVERY_ACTION_DENIED", "目前職務已無權執行此操作。")
            if kind == "signature" and (current.related_id != original.related_id
                                        or current.owner_actor_id != original.owner_actor_id
                                        or current.key_fingerprint != original.key_fingerprint):
                raise PlatformError(412, "RECOVERY_SOURCE_CHANGED", "原業務物件已有更新，請重新載入。")
            original = current
            investigation.last_lookup = self._observation(result, self._clock(), correlation_id)
            investigation.observed_ambiguity |= result.state != "waiting"
        else:
            investigation.handed_off = True

        investigation.timeline.append({
            "id": str(uuid4()), "action": action, "actor_id": str(principal.actor_id), "actor_role": role,
            "assigned_role": HANDOFF_ROLES[kind] if action == "handoff" else None,
            "reason": reason, "at": wire_time(now), "correlation_id": correlation_id,
            "observation": investigation.last_lookup["state"] if action == "query_original" else None,
        })
        # The response shows what this lookup changed or found on the original.
        investigation.versions.append(command.payload["version"] + 1)
        investigation.source_revision = original.revision
        response = self._view(original, investigation, role, self._clock())
        event = PendingEvent("operations.recovery_recorded", {
            "original_id": original.id, "kind": original.kind, "action": action, "state": response["state"],
            "responsible_role": response["responsible_role"], "observed_at": wire_time(now),
        })
        return HandlerResult(
            state={"kind": original.kind, **asdict(investigation)}, events=(event,), response=response,
            classification="internal",
            changed_fields=("last_lookup" if action == "query_original" else "responsible_role",),
        )

    @staticmethod
    def _observation(result: Observation, now: datetime, correlation_id: str) -> dict[str, Any]:
        return {
            "state": result.state, "provider_ref": result.provider_ref, "unavailable": result.unavailable,
            "at": wire_time(now), "correlation_id": correlation_id,
        }

    @staticmethod
    def _action_role(original: Original, principal: Principal, access: RecoveryAccess) -> str | None:
        return next((
            role for role in WRITE_ROLES[original.kind] if role in access.roles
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

    def _view(
        self, original: Original, info: Investigation, role: str | None, now: datetime, *, detail: bool = True,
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
        if detail:
            value["timeline"] = info.timeline
        return deepcopy(value)
