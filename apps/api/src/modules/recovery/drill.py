"""UC-21-G isolated restore drills. Named duties, original reports and no external actions."""
from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import datetime
from uuid import UUID, uuid4

from longhao_platform.bus import CommandBus, HandlerSpec
from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import Command, CommandResult, HandlerResult, PendingEvent, PlatformError, Principal, utc_now

from .cases import recorded, wire
from .drill_ports import (
    EXPECTED_CHECK_CODES,
    SIDE_EFFECT_AXES,
    Check,
    DrillAccess,
    DrillSource,
    RecoveryPoint,
    Report,
    Targets,
)


AGGREGATE = "recovery_drill"
COMMAND = "m14.recovery_drill"
EVENT = "operations.recovery_drill_changed"
RETURN_REASONS = ("scope_unclear", "isolation_unconfirmed", "point_unsuitable", "plan_changed")
_FIELDS = {
    "request": {"action", "point_id"}, "approve": {"action", "attempt", "digest"},
    "return": {"action", "attempt", "digest", "reason"}, "run": {"action"}, "verify": {"action", "accepted"},
}
# The statuses that accept each command. A failed attempt stays and a new one is requested.
_FROM = {
    "request": ("new", "returned", "failed"), "approve": ("review",), "return": ("review",),
    "run": ("approved",), "verify": ("verifying",),
}
# An approved drill cannot run once its batch or targets change. It goes back or is requested again.
_REVISE = ("request", "return")


def _hash(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _aware(value: object) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


def _uuid(value: object) -> UUID | None:
    try:
        uid = UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return uid if uid and str(uid) == value else None


def _action(command: Command) -> str:
    fields = command.payload
    action = fields.get("action")
    if (command.name != COMMAND or command.aggregate_type != AGGREGATE
            or not isinstance(command.aggregate_id, UUID) or type(command.expected_version) is not int
            or not isinstance(command.idempotency_key, str)
            or not isinstance(action, str) or action not in _FIELDS or fields.keys() != _FIELDS[action]
            or ("point_id" in fields and _uuid(fields["point_id"]) is None)
            or ("attempt" in fields and type(fields["attempt"]) is not int)
            or ("digest" in fields and not _hash(fields["digest"]))
            or ("reason" in fields and fields["reason"] not in RETURN_REASONS)
            or ("accepted" in fields and type(fields["accepted"]) is not bool)):
        raise PlatformError(422, "DRILL_INPUT_INVALID")
    return action


def _point(point: RecoveryPoint) -> dict:
    if (type(point) is not RecoveryPoint or point.synthetic is not True or not _hash(point.batch_sha256)
            or not _aware(point.taken_at) or point.taken_at > utc_now() or not point.datasets
            or not isinstance(point.point_id, UUID)):
        raise PlatformError(409, "DRILL_POINT_INVALID")
    return {"point_id": str(point.point_id), "label": point.label, "datasets": list(point.datasets),
            "batch_sha256": point.batch_sha256, "taken_at": wire(point.taken_at)}


def _digest(attempt: int, point: dict, targets: dict | None) -> str:
    material = {"attempt": attempt, "point": point, "targets": targets}
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


def _report(report: Report | None, tenant: UUID, uid: UUID, attempt: dict) -> dict:
    """Bind the original result to the approved attempt. A mismatch is never a failed drill."""
    point = attempt["point"]
    if report is None:
        raise PlatformError(409, "DRILL_REPORT_MISSING")
    if (type(report) is not Report or report.synthetic is not True
            or (report.tenant_id, report.drill_id, report.attempt) != (tenant, uid, attempt["attempt"])
            or str(report.point_id) != point["point_id"] or not _hash(report.batch_sha256)
            or not _aware(report.started_at) or not _aware(report.finished_at)
            or not datetime.fromisoformat(attempt["approval"]["at"]) <= report.started_at
            <= report.finished_at <= utc_now()
            or not report.checks or any(type(item) is not Check or type(item.passed) is not bool
                                        for item in report.checks)
            or any(type(count) is not int or count < 0 for count in (report.blocked_actions, report.external_effects))):
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    codes = [item.code for item in report.checks]
    if len(codes) != len(set(codes)):
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    by_code = {item.code: item for item in report.checks}
    required_axes = {f"side_effects_{axis}" for axis in SIDE_EFFECT_AXES}
    if "batch_integrity" not in by_code or not required_axes <= by_code.keys():
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    if by_code["batch_integrity"].passed is True and not set(EXPECTED_CHECK_CODES) <= by_code.keys():
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    checks = [asdict(item) for item in report.checks]
    # A drill that reached a provider, or restored another batch, failed whatever its own list says.
    checks += [
        {"code": "approved_batch", "passed": report.batch_sha256 == point["batch_sha256"],
         "expected": point["batch_sha256"], "actual": report.batch_sha256},
        {"code": "no_external_effect", "passed": report.external_effects == 0,
         "expected": "0", "actual": str(report.external_effects)},
    ]
    return {
        "started_at": wire(report.started_at), "finished_at": wire(report.finished_at),
        "recovery_ms": round((report.finished_at - report.started_at).total_seconds() * 1000),
        "loss_window_seconds": round((report.started_at - datetime.fromisoformat(point["taken_at"])).total_seconds()),
        "batch_sha256": report.batch_sha256, "checks": checks, "blocked_actions": report.blocked_actions,
        "external_effects": report.external_effects, "passed": all(item["passed"] for item in checks),
    }


def _target_result(attempt: dict) -> str:
    """Unapproved targets are never reported as met."""
    targets, report = attempt["targets"], attempt["report"]
    if targets is None:
        return "target_not_approved"
    if report is None or not report["passed"]:
        return "not_measured"
    met = (report["recovery_ms"] <= targets["recovery_time_seconds"] * 1000
           and report["loss_window_seconds"] <= targets["recovery_point_seconds"])
    return "met" if met else "missed"


class RecoveryDrills:
    """One authorized entry point for requests, approvals, isolated runs and verification."""

    def __init__(self, bus: CommandBus, source: DrillSource, access: DrillAccess):
        self.bus = bus
        self.source = source
        self.access = access
        # The bus can replay before the handler. Only this instance enters it, after preflight.
        self._dispatch = str(uuid4())
        bus.register(HandlerSpec(COMMAND, AGGREGATE, "M14", frozenset({self._dispatch}), self._handle))

    def _authorize(self, actor: Principal, uid: UUID, action: str) -> None:
        if (actor.enabled is not True or actor.actor_type != "human" or not actor.roles
                or self.access.allowed(actor, uid, action) is not True):
            raise PlatformError(403, "DRILL_ACCESS_DENIED")

    def _targets(self, tenant: UUID) -> dict | None:
        targets = self.source.targets(tenant)
        if targets is None:
            return None
        if (type(targets) is not Targets or not targets.policy_version
                or any(type(value) is not int or value < 1
                       for value in (targets.recovery_time_seconds, targets.recovery_point_seconds))):
            raise PlatformError(409, "DRILL_TARGET_INVALID")
        return asdict(targets)

    def _find(self, tenant: UUID, point_id: str) -> RecoveryPoint:
        point = next((row for row in self.source.points(tenant) if str(row.point_id) == point_id), None)
        if point is None or point.tenant_id != tenant:
            raise PlatformError(404, "DRILL_POINT_NOT_FOUND")
        return point

    def _current(self, tenant: UUID, attempt: dict) -> RecoveryPoint:
        """The approved batch and targets must still be the ones in the inventory."""
        point = self._find(tenant, attempt["point"]["point_id"])
        if attempt["digest"] != _digest(attempt["attempt"], _point(point), self._targets(tenant)):
            raise PlatformError(412, "DRILL_PLAN_CHANGED")
        return point

    def _change(self, tenant: UUID, state: dict | None) -> str | None:
        """The part of a plan still to run that no longer matches the inventory."""
        if state is None or state["status"] not in ("review", "approved"):
            return None
        attempt = state["attempts"][-1]
        readers = {"point": lambda: _point(self._find(tenant, attempt["point"]["point_id"])),
                   "targets": lambda: self._targets(tenant)}
        for part, read in readers.items():
            try:
                if read() != attempt[part]:
                    return part
            except PlatformError as exc:
                if exc.status not in (404, 409):
                    raise
                return part  # Withdrawn or no longer valid.
        return None

    @staticmethod
    def _accepts(action: str, status: str, change: str | None) -> bool:
        return status in _FROM[action] or (status == "approved" and change is not None and action in _REVISE)

    @staticmethod
    def _separate(attempt: dict, actor_id: str, action: str) -> None:
        if action in ("approve", "return") and actor_id == attempt["requested_by"]:
            raise PlatformError(403, "DRILL_INDEPENDENT_APPROVAL_REQUIRED")
        if action == "verify" and actor_id in (
                attempt["requested_by"], attempt["approval"]["actor_id"], attempt["run_by"]):
            raise PlatformError(403, "DRILL_INDEPENDENT_VERIFICATION_REQUIRED")

    @contextmanager
    def _scope(self, actor: Principal, command: Command | None = None):
        scoper = getattr(self.bus.store, "scope", None)
        if scoper is None:
            yield
        else:
            with scoper(actor, command):
                yield

    def _has_prior_receipt(self, command: Command, actor: Principal) -> bool:
        checker = getattr(self.bus.store, "has_receipt", None)
        if checker is not None:
            return checker(command, actor) is True
        receipts = getattr(self.bus.store, "_receipts", None)
        if receipts is None:
            return False
        key = (actor.tenant_id, actor.actor_id, command.name, command.idempotency_key)
        return key in receipts

    def execute(self, command: Command, actor: Principal) -> CommandResult:
        command = replace(command, payload=dict(command.payload))
        action, uid = _action(command), command.aggregate_id
        try:
            with self._scope(actor, command):
                self._authorize(actor, uid, action)
                row = self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid)
                if (action == "run" and command.expected_version >= 0
                        and IDEMPOTENCY_PATTERN.fullmatch(command.idempotency_key)
                        and not self._has_prior_receipt(command, actor)
                        and row and row.version == command.expected_version
                        and row.state["status"] == "approved"):
                    # Restore outside the store's transaction. The handler reads the original report.
                    attempt = row.state["attempts"][-1]
                    self.source.run(actor.tenant_id, uid, attempt["attempt"], self._current(actor.tenant_id, attempt))
                result = self.bus.execute(command, replace(actor, roles=actor.roles | {self._dispatch}))
                if result.replayed:
                    self._authorize(actor, uid, action)
                return result
        except PlatformError as exc:
            if exc.status == 403:
                self.bus.store.record_denial(command, actor, exc.code)
            raise

    def _handle(self, state: dict | None, command: Command, scoped: Principal) -> HandlerResult:
        actor = replace(scoped, roles=scoped.roles - {self._dispatch})
        action, uid, tenant = _action(command), command.aggregate_id, actor.tenant_id
        fields, actor_id, now = command.payload, str(actor.actor_id), wire(utc_now())
        if state is None:
            if action != "request":
                raise PlatformError(404, "DRILL_NOT_FOUND")
            state = {"status": "new", "attempts": [], "history": []}
        change = self._change(tenant, state)
        if not self._accepts(action, state["status"], change):
            raise PlatformError(409, "DRILL_ACTION_UNAVAILABLE")

        if action == "request":
            number, targets = len(state["attempts"]) + 1, self._targets(tenant)
            point = _point(self._find(tenant, fields["point_id"]))
            state["attempts"].append({
                "attempt": number, "point": point, "targets": targets, "digest": _digest(number, point, targets),
                "requested_by": actor_id, "requested_at": now, "returned": None, "approval": None,
                "run_by": None, "report": None, "verification": None,
            })
            state["status"] = "review"
        else:
            attempt = state["attempts"][-1]
            self._separate(attempt, actor_id, action)
            if action in ("approve", "return") and (
                    fields["attempt"], fields["digest"]) != (attempt["attempt"], attempt["digest"]):
                raise PlatformError(409, "DRILL_TARGET_MISMATCH")
            if action == "return":
                if fields["reason"] == "plan_changed" and change is None:
                    raise PlatformError(409, "DRILL_PLAN_UNCHANGED")
                attempt["returned"] = {"actor_id": actor_id, "at": now, "reason": fields["reason"]}
                state["status"] = "returned"
            elif action == "approve":
                self._current(tenant, attempt)
                attempt["approval"] = {"actor_id": actor_id, "at": now}
                state["status"] = "approved"
            elif action == "run":
                self._current(tenant, attempt)
                attempt["report"] = _report(self.source.report(tenant, uid, attempt["attempt"]), tenant, uid, attempt)
                attempt["run_by"] = actor_id
                state["status"] = "verifying" if attempt["report"]["passed"] else "failed"
            else:
                attempt["verification"] = {"actor_id": actor_id, "at": now, "accepted": fields["accepted"],
                                           "target_result": _target_result(attempt)}
                state["status"] = "verified" if fields["accepted"] else "failed"
        self._authorize(actor, uid, action)
        summary = {"action": action, "status": state["status"]}
        state["history"].append({**summary, "actor_id": actor_id, "at": now, "version": command.expected_version + 1,
                                 "correlation_id": str(command.correlation_id)})
        return HandlerResult(state, (PendingEvent(EVENT, summary),), summary, changed_fields=(action, "status"))

    def _allowed_actions(self, actor: Principal, uid: UUID, state: dict | None, change: str | None = None) -> list[str]:
        status = state["status"] if state else "new"
        allowed = []
        for action in _FROM:
            if not self._accepts(action, status, change):
                continue
            try:
                self._authorize(actor, uid, action)
                if action != "request":
                    self._separate(state["attempts"][-1], str(actor.actor_id), action)
                if action in ("approve", "run"):
                    self._current(actor.tenant_id, state["attempts"][-1])
            except PlatformError as exc:
                if exc.status not in (403, 404, 409, 412):
                    raise
                continue
            allowed.append(action)
        return allowed

    def _view(self, actor: Principal, uid: UUID, version: int, state: dict) -> dict:
        change = self._change(actor.tenant_id, state)
        attempts = [{**row, "target_result": _target_result(row)} for row in state["attempts"]]
        return {"drill_id": str(uid), "version": version, "status": state["status"], "attempts": attempts,
                "plan_change": change, "allowed_actions": self._allowed_actions(actor, uid, state, change)}

    def view(self, actor: Principal, uid: UUID) -> dict:
        with self._scope(actor):
            self._authorize(actor, uid, "view")
            row = self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid)
            if row is None:
                raise PlatformError(404, "DRILL_NOT_FOUND")
            value = self._view(actor, uid, row.version, row.state)
            self._authorize(actor, uid, "view")
            return value

    def list(self, actor: Principal, new_id: UUID) -> dict:
        """The approved inventory and every drill this person may read. new_id scopes a first request."""
        with self._scope(actor):
            self._authorize(actor, new_id, "view")
            points = [_point(row) for row in self.source.points(actor.tenant_id) if row.tenant_id == actor.tenant_id]
            items = []
            for uid in recorded(self.bus.store, actor.tenant_id, AGGREGATE):
                if self.access.allowed(actor, uid, "view") is not True:
                    continue
                row = self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid)
                items.append(self._view(actor, uid, row.version, row.state))
            items.sort(key=lambda item: item["attempts"][-1]["requested_at"], reverse=True)
            self._authorize(actor, new_id, "view")
            return {"items": items, "points": points, "targets": self._targets(actor.tenant_id),
                    "allowed_actions": self._allowed_actions(actor, new_id, None)}
