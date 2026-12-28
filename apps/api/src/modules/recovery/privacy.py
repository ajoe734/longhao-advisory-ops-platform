"""UC-21-E request decisions and original receipts. No live provider or HTTP binding."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from longhao_platform.bus import CommandBus, HandlerSpec
from longhao_platform.types import Command, CommandResult, HandlerResult, PendingEvent, PlatformError, Principal, utc_now

from .cases import inventory, visible, wire
from .privacy_ports import Original, PrivacyAccess, PrivacyOriginals, PrivacyReceipts, ScopeItem, SyntheticExpiredContract


AGGREGATE = "privacy_request"
COMMAND = "m14.privacy_request"
EVENT = "operations.privacy_request_changed"  # Proposal only, requires a steward-approved schema.
# Internal bus capability, never a login role. The store can replay before calling a handler.
_SCOPED = "privacy_request_scoped"
_OWNER = frozenset({"cms_operator"})
_MAKER = frozenset({"compliance_reviewer"})
_CHECKER = frozenset({"compliance_supervisor"})
_ROLES = {
    "receive": _OWNER, "refresh": _OWNER, "assess": _MAKER, "approve": _CHECKER,
    "process": _OWNER, "reply": _OWNER, "lookup": _OWNER,
    "view": _OWNER | _MAKER | _CHECKER, "case_view": frozenset({"service_agent", "service_supervisor"}),
}
_ACTIONS = {"access": "prepare_access", "correct": "append_version", "stop_use": "stop_use",
            "delete": "deletion_preview"}
_CATEGORIES = {"contact", "profile", "consent", "contract", "advice", "financial", "restricted"}


def _time(value: datetime) -> str:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise PlatformError(409, "PRIVACY_TIME_INVALID")
    return wire(value)


def _digest(value: dict) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _origin(original: Original) -> dict:
    if (original.kind not in _ACTIONS or original.origin not in ("service_case", "legendflow")
            or not isinstance(original.subject_id, UUID)):
        raise PlatformError(409, "PRIVACY_SOURCE_INVALID")
    return {
        "request_id": str(original.request_id), "tenant_id": str(original.tenant_id),
        "subject_id": str(original.subject_id), "origin": original.origin,
        "received_at": _time(original.received_at), "kind": original.kind,
    }


def _missing(original: Original) -> list[str]:
    missing = []
    if original.verified_subject_id != original.subject_id or not isinstance(original.identity_evidence, UUID):
        missing.append("identity")
    if (not isinstance(original.scope_evidence, UUID) or not original.scope
            or len({item.category for item in original.scope}) != len(original.scope)
            or any(item.category not in _CATEGORIES or item.purpose not in ("service", "marketing", "evidence")
                   or not isinstance(item.version_id, UUID) for item in original.scope)):
        missing.append("scope")
    if not isinstance(original.channel_id, UUID):
        missing.append("secure_channel")
    return missing


def _decision(kind: str, item: ScopeItem) -> dict:
    if (type(item.allowed) is not bool or item.retention not in ("clear", "retain", "hold")
            or not isinstance(item.basis_id, UUID) or not isinstance(item.policy_version, str)
            or not item.policy_version.strip()):
        raise PlatformError(409, "PRIVACY_POLICY_UNKNOWN")
    if (item.copy_ids is None or any(not isinstance(uid, UUID) for uid in item.copy_ids)
            or len(set(item.copy_ids)) != len(item.copy_ids)):
        raise PlatformError(409, "PRIVACY_COPY_SCOPE_UNKNOWN")

    # Retention protects originals. Permitted corrections append a new version.
    protected = item.category in ("advice", "contract", "financial") or item.purpose == "evidence"
    if item.category == "restricted" or item.retention == "hold" or not item.allowed:
        action, reason = "retain", "limited"
    elif (kind == "delete" and type(item) is SyntheticExpiredContract and item.category == "contract"
          and item.purpose == "service" and item.retention == "clear" and item.expires_at.tzinfo
          and item.expires_at <= utc_now()):
        action, reason = "deletion_preview", "schedule_pending"
    elif (kind == "delete" and item.retention == "retain") or (protected and kind in ("correct", "delete")):
        action, reason = "retain", "preservation_required"
    elif kind == "delete":
        # OPS-02 is pending. Even a clear decision permits a preview only.
        action, reason = "deletion_preview", "schedule_pending"
    else:
        action, reason = _ACTIONS[kind], "permitted"
    return {
        "category": item.category, "purpose": item.purpose, "version_id": str(item.version_id),
        "allowed": item.allowed, "retention": item.retention, "policy_version": item.policy_version,
        "basis_id": str(item.basis_id), "copy_ids": sorted(map(str, item.copy_ids)),
        "action": action, "reason": reason,
    }


def _material(original: Original) -> dict:
    if _missing(original):
        raise PlatformError(409, "PRIVACY_SUPPLEMENT_REQUIRED")
    if not isinstance(original.reply_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", original.reply_sha256):
        raise PlatformError(409, "PRIVACY_REPLY_INCOMPLETE")
    if original.kind == "correct" and (not isinstance(original.correction_sha256, str)
                                       or not re.fullmatch(r"[0-9a-f]{64}", original.correction_sha256)):
        raise PlatformError(409, "PRIVACY_CORRECTION_INCOMPLETE")
    return {
        "origin": _origin(original), "identity_evidence": str(original.identity_evidence),
        "scope_evidence": str(original.scope_evidence), "channel_id": str(original.channel_id),
        "reply_sha256": original.reply_sha256,
        "correction_sha256": original.correction_sha256 if original.kind == "correct" else None,
        "items": [_decision(original.kind, item) for item in sorted(original.scope, key=lambda i: i.category)],
    }


def _target(plan: dict) -> dict:
    return {"revision": plan["revision"], "digest": plan["digest"]}


def _current_plan(state: dict, original: Original) -> dict:
    if _missing(original):
        raise PlatformError(409, "PRIVACY_SUPPLEMENT_REQUIRED")
    if state["status"] not in ("review", "approved", "reply_ready"):
        raise PlatformError(409, "PRIVACY_APPROVAL_REQUIRED")
    plan = state["plans"][-1]
    material = _material(original)
    if plan["material"] != material or plan["digest"] != _digest({"revision": plan["revision"], **material}):
        raise PlatformError(412, "PRIVACY_SOURCE_CHANGED")
    return plan


def _require_unprocessed(state: dict) -> None:
    if state["processed_revision"] is not None:
        raise PlatformError(409, "PRIVACY_ALREADY_PROCESSED")


def _assessment_material(state: dict, original: Original) -> dict:
    if state["status"] not in ("ready", "review", "approved", "reply_ready", "returned"):
        raise PlatformError(409, "PRIVACY_ASSESSMENT_UNAVAILABLE")
    material = _material(original)
    if state["processed_revision"] is not None:
        # A returned package may be amended. Never repeat or silently replace processed work.
        executed = state["plans"][state["processed_revision"] - 1]["material"]
        if any(executed[key] != material[key] for key in ("origin", "scope_evidence", "items", "correction_sha256")):
            raise PlatformError(409, "PRIVACY_PROCESSED_SCOPE_CHANGED")
        for operation in state["operations"]:
            if operation["status"] == "returned":
                prior = state["plans"][operation["target"]["revision"] - 1]["material"]
                if all(prior[key] == material[key] for key in ("channel_id", "reply_sha256")):
                    raise PlatformError(409, "PRIVACY_REPLY_UNCHANGED")
    return material


def _assess(state: dict, original: Original, actor_id: str) -> None:
    material = _assessment_material(state, original)
    revision = len(state["plans"]) + 1
    state["plans"].append({
        "revision": revision, "digest": _digest({"revision": revision, **material}),
        "material": material, "maker": actor_id, "approval": None,
    })
    state["status"] = "review"


def _approval_plan(state: dict, original: Original, actor_id: str, target: dict | None) -> dict:
    plan = _current_plan(state, original)
    if state["status"] != "review" or target != _target(plan):
        raise PlatformError(409, "PRIVACY_TARGET_MISMATCH")
    if actor_id == plan["maker"]:
        raise PlatformError(403, "PRIVACY_INDEPENDENT_APPROVAL_REQUIRED")
    return plan


def _approve(state: dict, original: Original, actor_id: str, fields: dict, now: str) -> None:
    plan = _approval_plan(state, original, actor_id, fields)
    plan["approval"] = {**fields, "actor_id": actor_id, "at": now}
    state["status"] = "approved" if state["processed_revision"] is None else "reply_ready"


def _operation(plan: dict, kind: str, *, item: dict | None = None, copy_id: str | None = None) -> dict:
    return {
        "operation_id": str(uuid4()), "target": _target(plan), "kind": kind, "status": "pending",
        "category": item["category"] if item else None, "version_id": item["version_id"] if item else None,
        "copy_id": copy_id, "observations": [],
    }


def _dispatch_plan(state: dict, original: Original, action: str) -> dict:
    if action == "process":
        _require_unprocessed(state)
    if state["status"] == "processing":
        raise PlatformError(409, "PRIVACY_WORK_PENDING")
    if state["status"] == "reply_pending":
        raise PlatformError(409, "PRIVACY_RECEIPT_PENDING")
    plan = _current_plan(state, original)
    approval = plan["approval"]
    if not approval or any(approval.get(key) != value for key, value in _target(plan).items()):
        raise PlatformError(409, "PRIVACY_APPROVAL_REQUIRED")
    if action == "reply" and state["status"] != "reply_ready":
        raise PlatformError(409, "PRIVACY_WORK_PENDING")
    return plan


def _dispatch(state: dict, original: Original, action: str) -> None:
    """Commit work identifiers only. Consumers must read the exact approved target."""
    plan = _dispatch_plan(state, original, action)
    operations = state["operations"]
    if action == "reply":
        operations.append(_operation(plan, "secure_reply"))
        state["status"] = "reply_pending"
        return
    state["processed_revision"] = plan["revision"]
    for item in plan["material"]["items"]:
        if item["action"] != "retain":
            operations.append(_operation(plan, item["action"], item=item))
        if item["action"] == "stop_use":
            operations.append(_operation(plan, "reassess_services", item=item))
        for copy_id in item["copy_ids"]:
            operations.append(_operation(plan, "check_copy", item=item, copy_id=copy_id))
    state["status"] = "processing" if operations else "reply_ready"


def _observe(operation: dict, original: Original, receipts: PrivacyReceipts, now: str) -> None:
    key = (original.tenant_id, original.request_id, UUID(operation["operation_id"]))
    try:
        receipt = receipts.lookup(*key)
    except TimeoutError:
        receipt = None
    status = "unknown"
    observation = {"checked_at": now}
    if receipt is not None:
        if (receipt.tenant_id, receipt.request_id, receipt.operation_id) != key:
            raise PlatformError(409, "PRIVACY_RECEIPT_MISMATCH")
        status = receipt.status
        evidenced = ("sent", "delivered", "returned") if operation["kind"] == "secure_reply" else ("confirmed", "failed")
        if status not in ("pending", "unknown", *evidenced) or (
                status in evidenced and not isinstance(receipt.evidence_id, UUID)):
            raise PlatformError(409, "PRIVACY_RECEIPT_INVALID")
        observed_at = _time(receipt.observed_at)
        previous = next((o for o in reversed(operation["observations"]) if "observed_at" in o), None)
        if previous and receipt.observed_at < datetime.fromisoformat(previous["observed_at"]):
            raise PlatformError(409, "PRIVACY_RECEIPT_STALE")
        observation.update(observed_at=observed_at,
                           evidence_id=str(receipt.evidence_id) if receipt.evidence_id else None)
        if status == "confirmed" and operation["kind"] == "append_version":
            if not isinstance(receipt.new_version_id, UUID) or str(receipt.new_version_id) == operation["version_id"]:
                raise PlatformError(409, "PRIVACY_NEW_VERSION_REQUIRED")
            observation["new_version_id"] = str(receipt.new_version_id)
    operation["observations"].append({**observation, "status": status})
    operation["status"] = status


def _pending_operation(state: dict, fields: dict | None = None) -> dict:
    """A view needs any pending operation. A command must name the exact one."""
    for op in state["operations"]:
        if fields is not None and op["operation_id"] != fields["operation_id"]:
            continue
        if op["kind"] == "secure_reply":
            if state["status"] == "reply_pending" and op["status"] in ("pending", "unknown", "sent"):
                return op
        elif state["status"] == "processing" and op["status"] in ("pending", "unknown", "failed"):
            return op
    raise PlatformError(409, "PRIVACY_LOOKUP_UNAVAILABLE")


def _lookup(state: dict, original: Original, receipts: PrivacyReceipts, fields: dict, now: str) -> None:
    operation = _pending_operation(state, fields)
    _observe(operation, original, receipts, now)
    if operation["kind"] == "secure_reply":
        state["status"] = {"delivered": "responded", "returned": "returned"}.get(operation["status"], "reply_pending")
    elif all(op["status"] == "confirmed" for op in state["operations"]):
        state["status"] = "reply_ready"


def _transition(state: dict | None, original: Original, command: Command, actor: Principal,
                receipts: PrivacyReceipts) -> dict:
    now = _time(utc_now())
    actor_id = str(actor.actor_id)
    fields = dict(command.payload)
    action = fields.pop("action")
    expected = {"approve": {"revision", "digest"}, "lookup": {"operation_id"}}.get(action, set())
    if fields.keys() != expected or (action == "approve" and type(fields["revision"]) is not int):
        raise PlatformError(422, "PRIVACY_INPUT_INVALID")
    origin = _origin(original)
    if state is None:
        if action != "receive":
            raise PlatformError(404, "PRIVACY_REQUEST_NOT_FOUND")
        state = {"origin": origin, "plans": [], "operations": [], "processed_revision": None, "history": []}
    elif state["origin"] != origin:
        raise PlatformError(412, "PRIVACY_ORIGIN_CHANGED")
    elif action == "receive":
        raise PlatformError(409, "PRIVACY_ALREADY_RECEIVED")

    entry = {"action": action, "actor_id": actor_id, "at": now, "correlation_id": str(command.correlation_id)}
    if action in ("receive", "refresh"):
        _require_unprocessed(state)
        state["missing"] = _missing(original)
        state["status"] = "needs_supplement" if state["missing"] else "ready"
        entry.update(
            missing=state["missing"],
            identity_evidence=str(original.identity_evidence) if "identity" not in state["missing"] else None,
            scope_evidence=str(original.scope_evidence) if "scope" not in state["missing"] else None,
        )
    elif action == "assess":
        _assess(state, original, actor_id)
    elif action == "approve":
        _approve(state, original, actor_id, fields, now)
    elif action in ("process", "reply"):
        _dispatch(state, original, action)
    elif action == "lookup":
        _lookup(state, original, receipts, fields, now)
        entry["operation_id"] = fields["operation_id"]
    else:
        raise PlatformError(422, "PRIVACY_ACTION_INVALID")
    state["history"].append({**entry, "status": state["status"], "version": command.expected_version + 1})
    return state


def _customer_result(state: dict) -> dict:
    """Closed vocabulary only. No raw source values, links, holds or receipt text."""
    items = [item for item in state["plans"][-1]["material"]["items"] if item["category"] != "restricted"]
    limited = not items or any(i["action"] in ("retain", "deletion_preview") for i in items)
    return {
        "outcome": "limited" if limited else "processed",
        "items": [{"category": i["category"], "action": i["action"], "reason": i["reason"]} for i in items],
    }


class PrivacyRequests:
    """The authorized entry point, including reads and same-key receipt recovery."""

    def __init__(self, bus: CommandBus, access: PrivacyAccess, originals: PrivacyOriginals, receipts: PrivacyReceipts):
        self.bus = bus
        self.access = access
        self.originals = originals
        self.receipts = receipts
        bus.register(HandlerSpec(COMMAND, AGGREGATE, "M14", frozenset({_SCOPED}), self._handle))

    def _authorize(self, actor: Principal, uid: UUID, action: str) -> None:
        if (not actor.enabled or actor.actor_type != "human" or actor.roles.isdisjoint(_ROLES[action])
                or self.access.allowed(actor, uid, action) is not True):
            raise PlatformError(403, "PRIVACY_ACCESS_DENIED")

    def _original(self, actor: Principal, uid: UUID, action: str) -> Original:
        self._authorize(actor, uid, action)
        original = self.originals.read(actor.tenant_id, uid)
        self._authorize(actor, uid, action)
        if original is None or (original.tenant_id, original.request_id) != (actor.tenant_id, uid):
            raise PlatformError(404, "PRIVACY_REQUEST_NOT_FOUND")
        return original

    @staticmethod
    def _action(command: Command) -> str:
        action = command.payload.get("action")
        if (not isinstance(action, str) or action not in _ROLES or action in ("view", "case_view")
                or command.name != COMMAND or command.aggregate_type != AGGREGATE
                or type(command.expected_version) is not int):
            raise PlatformError(422, "PRIVACY_ACTION_INVALID")
        return action

    def execute(self, command: Command, actor: Principal) -> CommandResult:
        action = self._action(command)
        try:
            # Replays and CAS failures bypass the handler. Only grant the internal
            # capability after resolving the current human and original scope.
            self._original(actor, command.aggregate_id, action)
            scoped = replace(actor, roles=actor.roles | {_SCOPED})
            result = self.bus.execute(command, scoped)
            if result.replayed:
                self._read(actor, command.aggregate_id, action)
            return result
        except PlatformError as exc:
            if exc.status == 403 and exc.code in ("PRIVACY_ACCESS_DENIED", "PRIVACY_INDEPENDENT_APPROVAL_REQUIRED"):
                self.bus.store.record_denial(command, actor, exc.code)
            raise

    def _handle(self, state: dict | None, command: Command, scoped: Principal) -> HandlerResult:
        actor = replace(scoped, roles=scoped.roles - {_SCOPED})
        action = self._action(command)
        original = self._original(actor, command.aggregate_id, action)
        state = _transition(state, original, command, actor, self.receipts)
        self._authorize(actor, command.aggregate_id, action)
        summary = {"action": action, "status": state["status"]}
        return HandlerResult(state, (PendingEvent(EVENT, summary),), summary,
                             classification="personal", changed_fields=(action, "status"))

    def _read(self, actor: Principal, uid: UUID, action: str) -> tuple[dict, int, Original]:
        original = self._original(actor, uid, action)
        row = self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid)
        self._authorize(actor, uid, action)
        if row is None or row.state["origin"] != _origin(original):
            raise PlatformError(404, "PRIVACY_REQUEST_NOT_FOUND")
        return row.state, row.version, original

    def _allowed_actions(self, actor: Principal, state: dict, original: Original, target: dict | None) -> list[str]:
        # Only pure command prerequisites, against the same authorized source as the view.
        checks = {
            "refresh": lambda: _require_unprocessed(state),
            "assess": lambda: _assessment_material(state, original),
            "approve": lambda: _approval_plan(state, original, str(actor.actor_id), target),
            "process": lambda: _dispatch_plan(state, original, "process"),
            "reply": lambda: _dispatch_plan(state, original, "reply"),
            "lookup": lambda: _pending_operation(state),
        }
        allowed = []
        for action, check in checks.items():
            try:
                self._authorize(actor, original.request_id, action)
                check()
            except PlatformError as exc:
                if exc.status not in (403, 409, 412):
                    raise
                continue
            allowed.append(action)
        self._authorize(actor, original.request_id, "view")
        return allowed

    def view(self, actor: Principal, uid: UUID) -> dict[str, Any]:
        return self._view(actor, uid)

    def _view(self, actor: Principal, uid: UUID) -> dict[str, Any]:
        state, version, original = self._read(actor, uid, "view")
        plan = state["plans"][-1] if state["plans"] and state["status"] not in ("needs_supplement", "ready") else None
        target = _target(plan) if plan else None
        evidence = ("identity_evidence", "scope_evidence", "channel_id", "reply_sha256", "correction_sha256")
        decision = ("category", "purpose", "action", "reason", "retention", "basis_id", "version_id", "copy_ids")
        return {
            "request_id": str(uid), "version": version, "status": state["status"], "missing": state["missing"],
            "received_at": state["origin"]["received_at"], "kind": state["origin"]["kind"],
            "target": target, "allowed_actions": self._allowed_actions(actor, state, original, target),
            "evidence": {key: plan["material"][key] for key in evidence} if plan else None,
            "approval": plan["approval"] if plan else None,
            "decisions": [{field: item[field] for field in decision}
                          for item in plan["material"]["items"]] if plan else [],
            "operations": state["operations"],
        }

    def list(self, actor: Principal) -> dict[str, Any]:
        def row(uid: UUID) -> dict:
            original = self._original(actor, uid, "view")
            origin = _origin(original)
            summary = {"request_id": str(uid), "kind": origin["kind"], "origin": origin["origin"],
                       "received_at": origin["received_at"]}
            if self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid) is not None:
                view = self._view(actor, uid)
                return {**summary, **{key: view[key] for key in ("version", "status", "missing", "allowed_actions")}}
            try:
                self._authorize(actor, uid, "receive")
                actions = ["receive"]
            except PlatformError:
                actions = []
            return {**summary, "version": 0, "status": "new", "missing": _missing(original), "allowed_actions": actions}

        if actor.roles.isdisjoint(_ROLES["view"]):
            raise PlatformError(403, "PRIVACY_ACCESS_DENIED")
        result = visible(inventory(self.originals, "requests", actor.tenant_id), row, "PRIVACY_ACCESS_DENIED")
        result["items"].sort(key=lambda item: item["received_at"])
        return result

    def case_view(self, actor: Principal, uid: UUID) -> dict[str, Any]:
        state, _, _ = self._read(actor, uid, "case_view")
        return {
            "status": state["status"], "received_at": state["origin"]["received_at"],
            # Codes only. Service staff can tell the requester what to supply, without any evidence.
            "missing": state["missing"] if state["status"] == "needs_supplement" else [],
            "customer_result": _customer_result(state) if state["status"] == "responded" else None,
        }
