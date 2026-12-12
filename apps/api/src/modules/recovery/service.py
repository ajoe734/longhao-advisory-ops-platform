"""Investigation history without authority to execute the underlying transactions."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from threading import RLock
from typing import Any, Callable
from uuid import uuid4

from longhao_platform.types import PlatformError, Principal, utc_now
from modules.report_signature.domain import wire_time

from .sources import HANDOFF_ROLES, READ_ROLES, WRITE_ROLES, Observation, Original, RecoverySources


@dataclass
class Investigation:
    timeline: list[dict[str, Any]] = field(default_factory=list)
    last_lookup: dict[str, Any] | None = None
    handed_off: bool = False
    observed_ambiguity: bool = False


class RecoveryWorkbench:
    def __init__(self, sources: RecoverySources, *, clock: Callable[[], datetime] = utc_now) -> None:
        self.sources = sources
        self._clock = clock
        self._lock = RLock()
        self._investigations: dict[tuple[str, str, str], Investigation] = {}
        self._replays: dict[tuple[str, str, str, str], tuple[tuple[str, str, str | None], dict[str, Any]]] = {}

    @staticmethod
    def _authorize(principal: Principal, kind: str | None = None) -> None:
        roles = READ_ROLES[kind] if kind else frozenset().union(*READ_ROLES.values())
        if not principal.enabled or principal.actor_type != "human" or principal.roles.isdisjoint(roles):
            raise PlatformError(403, "RECOVERY_ACCESS_DENIED", "請使用有該業務範圍的工作身分。")

    def _original(self, principal: Principal, kind: str, original_id: str, now: datetime) -> Original:
        self._authorize(principal, kind)
        rows = self.sources.read(principal, kind, now, original_id)
        if not rows:
            raise PlatformError(404, "RECOVERY_ORIGINAL_NOT_FOUND", "找不到可查詢的原業務物件。")
        return rows[0]

    def _key(self, principal: Principal, original: Original) -> tuple[str, str, str]:
        return str(principal.tenant_id), original.kind, original.id

    def list(
        self, principal: Principal, kind: str | None, status: str | None, q: str, after: str | None, limit: int,
    ) -> dict[str, Any]:
        self._authorize(principal, kind)
        with self._lock:
            now = self._clock()
            rows = []
            for source_kind in (kind,) if kind else READ_ROLES:
                for source in self.sources.read(principal, source_kind, now):
                    info = self._investigations.get(self._key(principal, source), Investigation())
                    if source.state in {"succeeded", "closed"} and not source.prior_anomaly and not info.timeline:
                        continue
                    summary = self._view(source, info, principal, now, detail=False)
                    if (status and status != summary["state"]) or q and not any(
                        q in (value or "").casefold()
                        for value in (source.id, source.related_id, source.correlation_id, source.reference, source.provider)
                    ):
                        continue
                    rows.append(summary)
            rows.sort(key=lambda item: (item["started_at"], item["kind"], item["id"]), reverse=True)
            counts = {
                state: sum(row["state"] == state for row in rows)
                for state in ("waiting", "unknown", "failed", "succeeded", "closed")
            }
            if after:
                index = next((i for i, row in enumerate(rows) if f"{row['kind']}:{row['id']}" == after), None)
                if index is None:
                    raise PlatformError(422, "RECOVERY_CURSOR_INVALID", "請以相同篩選重新載入佇列。")
                rows = rows[index + 1:]
            page = rows[:limit]
            next_after = f"{page[-1]['kind']}:{page[-1]['id']}" if len(rows) > limit else None
            return {"items": page, "counts": counts, "next_after": next_after}

    def get(self, principal: Principal, kind: str, original_id: str) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            original = self._original(principal, kind, original_id, now)
            return self._view(original, self._investigations.get(self._key(principal, original), Investigation()), principal, now)

    def act(
        self, principal: Principal, kind: str, original_id: str, action: str, reason: str | None,
        expected_version: int, request_key: str, correlation_id: str,
    ) -> tuple[dict[str, Any], bool]:
        self._authorize(principal, kind)
        with self._lock:
            now = self._clock()
            original = self._original(principal, kind, original_id, now)
            role = self._action_role(original, principal)
            if role is None:
                raise PlatformError(403, "RECOVERY_ACTION_DENIED", "此身分只可讀取原業務結果。")
            case_key = self._key(principal, original)
            actor_id = str(principal.actor_id)
            replay_key = (case_key[0], kind, actor_id, request_key)
            fingerprint = (original_id, action, reason)
            cached = self._replays.get(replay_key)
            if cached:
                if cached[0] != fingerprint:
                    raise PlatformError(409, "RECOVERY_KEY_CONFLICT", "此冪等鍵已用於不同操作。")
                return deepcopy(cached[1]), True
            investigation = deepcopy(self._investigations.get(case_key, Investigation()))
            if original.version + len(investigation.timeline) != expected_version:
                raise PlatformError(412, "RECOVERY_VERSION_STALE", "案件或原業務物件已有更新，請重新載入。")
            if action not in self._actions(original, investigation, role):
                raise PlatformError(409, "RECOVERY_ACTION_UNAVAILABLE", "請先查詢原筆，或重新載入已完成案件。")

            if action == "query_original":
                digest = sha256(f"{case_key[0]}:{kind}:{actor_id}:{request_key}".encode()).hexdigest()
                result = self.sources.lookup(principal, original, f"ux4-recovery:{digest}", correlation_id)
                investigation.last_lookup = self._observation(result, self._clock(), correlation_id)
                investigation.observed_ambiguity |= result.state != "waiting"
                original = self._original(principal, kind, original_id, self._clock())
            else:
                investigation.handed_off = True

            investigation.timeline.append({
                "id": str(uuid4()), "action": action, "actor_id": actor_id, "actor_role": role,
                "assigned_role": HANDOFF_ROLES[kind] if action == "handoff" else None,
                "reason": reason, "at": wire_time(now), "correlation_id": correlation_id,
                "observation": investigation.last_lookup["state"] if action == "query_original" else None,
            })
            self._investigations[case_key] = investigation
            value = self._view(original, investigation, principal, self._clock())
            self._replays[replay_key] = (fingerprint, deepcopy(value))
            return value, False

    @staticmethod
    def _observation(result: Observation, now: datetime, correlation_id: str) -> dict[str, Any]:
        return {
            "state": result.state, "provider_ref": result.provider_ref, "unavailable": result.unavailable,
            "at": wire_time(now), "correlation_id": correlation_id,
        }

    @staticmethod
    def _action_role(original: Original, principal: Principal) -> str | None:
        return next((
            role for role in WRITE_ROLES[original.kind] if role in principal.roles
            and (role != "analyst_signer" or original.owner_actor_id == str(principal.actor_id))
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
        self, original: Original, info: Investigation, principal: Principal, now: datetime, *, detail: bool = True,
    ) -> dict[str, Any]:
        role = self._action_role(original, principal)
        state = original.state
        if state == "waiting" and info.observed_ambiguity:
            state = "unknown"
        terminal = state in {"succeeded", "failed", "closed"}
        stop = original.updated_at if terminal else now
        value = {
            "id": original.id, "kind": original.kind, "related_id": original.related_id, "state": state,
            "domain_state": original.domain_state, "version": original.version + len(info.timeline),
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
