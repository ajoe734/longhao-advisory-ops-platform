"""UC-21-F synthetic vendor governance. No account, payment or notification operations."""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID, uuid4, uuid5

from longhao_platform.bus import CommandBus, HandlerSpec
from longhao_platform.types import Command, CommandResult, HandlerResult, PendingEvent, PlatformError, Principal, utc_now

from .cases import inventory, recorded, visible
from .vendor_ports import (
    ExitReceipt, Terms, VendorAccess, VendorAssessments, VendorReceipts, VendorScope, VendorScopes, digest,
)


AGGREGATE = "vendor_engagement"
COMMAND = "m14.vendor_governance"
EVENT = "operations.vendor_governance_changed"  # Proposal only.
_FIELDS = {
    "submit": {"action", "scope_digest"}, "approve": {"action", "revision", "digest"},
    "begin_exit": {"action"}, "check_exit": {"action"}, "escalate": {"action"},
}
# Derives one stable incident number from an engagement. It is an identifier, never a grant.
_INCIDENTS = UUID("5a0f0b0e-6f0b-5a52-9d0e-2f6d3f6f7a21")
_CONTROLS = ("responsibility", "service_level", "data_use", "exit", "incident")
_PROOF = {"data": ("returned", "deleted"), "access": ("revoked",)}


def _action(command: Command) -> str:
    fields = command.payload
    action = fields.get("action")
    if (command.name != COMMAND or command.aggregate_type != AGGREGATE
            or not isinstance(command.aggregate_id, UUID) or type(command.expected_version) is not int
            or not isinstance(command.idempotency_key, str)
            or not isinstance(action, str) or action not in _FIELDS or fields.keys() != _FIELDS[action]
            or (action == "approve" and type(fields["revision"]) is not int)
            or any(not isinstance(fields[key], str) or not re.fullmatch("[0-9a-f]{64}", fields[key])
                   for key in ("digest", "scope_digest") if key in fields)):
        raise PlatformError(422, "VENDOR_INPUT_INVALID")
    return action


def _inventory(items: tuple[str, ...]) -> bool:
    return (isinstance(items, tuple) and bool(items)
            and all(isinstance(item, str) and item and item.strip() == item for item in items)
            and len(set(items)) == len(items))


def _validate_scope(scope: VendorScope) -> None:
    if (type(scope.version) is not int or scope.version < 1
            or not all(isinstance(uid, UUID) for uid in (scope.vendor_id, scope.service_id, scope.contract_version_id))
            or not isinstance(scope.purpose, str) or not scope.purpose.strip()
            or not _inventory(scope.data_classes) or not _inventory(scope.access_scope)
            or (scope.valid_until is not None
                and (not isinstance(scope.valid_until, datetime) or scope.valid_until.utcoffset() is None))
            or not isinstance(scope.currency, str) or not re.fullmatch("[A-Z]{3}", scope.currency)
            or not isinstance(scope.cost, str) or not re.fullmatch(r"(0|[1-9][0-9]*)(\.[0-9]+)?", scope.cost)):
        raise PlatformError(409, "VENDOR_SCOPE_INVALID")


def _expired(scope: VendorScope) -> bool:
    return scope.valid_until is not None and scope.valid_until <= utc_now()


def _assessment(scope: VendorScope, terms: Terms | None) -> dict | None:
    if terms is None:
        return None
    if (terms.tenant_id, terms.engagement_id, terms.scope_digest) != (
            scope.tenant_id, scope.engagement_id, scope.digest):
        raise PlatformError(409, "VENDOR_ASSESSMENT_MISMATCH")
    controls = {key: getattr(terms, key) for key in _CONTROLS}
    if (not isinstance(terms.assessment_id, UUID) or not isinstance(terms.assessor_id, UUID)
            or any(value is not None and type(value) is not bool for value in controls.values())):
        raise PlatformError(409, "VENDOR_ASSESSMENT_INVALID")
    return {"assessment_id": str(terms.assessment_id), "assessor_id": str(terms.assessor_id), **controls}


def _validate_submission(revisions: list, material: dict, assessment: dict | None) -> None:
    if revisions:
        prior = revisions[-1]
        previous = prior["scope"]
        version = material["version"]
        if version < previous["version"] or (version == previous["version"] and material != previous):
            raise PlatformError(412, "VENDOR_SCOPE_VERSION_CONFLICT")
        if material == previous and assessment == prior["assessment"]:
            raise PlatformError(409, "VENDOR_ALREADY_SUBMITTED")
        if assessment and any(r["assessment"] and r["assessment"]["assessment_id"] == assessment["assessment_id"]
                              for r in revisions):
            raise PlatformError(409, "VENDOR_ASSESSMENT_REUSED")


def _submit(state: dict, scope: VendorScope, assessment: dict | None, actor_id: str) -> None:
    revisions = state["revisions"]
    material = scope.material()
    _validate_submission(revisions, material, assessment)
    revision = len(revisions) + 1
    proposal = {"revision": revision, "scope": material, "assessment": assessment, "maker": actor_id}
    missing = [key for key in _CONTROLS if not assessment or assessment[key] is not True]
    target = {"revision": revision, "digest": digest(proposal)}
    revisions.append({**proposal, "target": target, "missing": missing, "approval": None})
    state["status"] = "pending" if missing else "review"


def _validate_approval(state: dict, actor_id: str, payload: dict) -> None:
    proposal = state["revisions"][-1]
    if proposal["missing"]:
        raise PlatformError(409, "VENDOR_TERMS_INSUFFICIENT")
    if state["status"] != "review" or payload != {"action": "approve", **proposal["target"]}:
        raise PlatformError(409, "VENDOR_TARGET_MISMATCH")
    if len({actor_id, proposal["maker"], proposal["assessment"]["assessor_id"]}) != 3:
        raise PlatformError(403, "VENDOR_INDEPENDENT_APPROVAL_REQUIRED")


def _approve(state: dict, command: Command, actor_id: str, now: str) -> None:
    _validate_approval(state, actor_id, command.payload)
    proposal = state["revisions"][-1]
    proposal["approval"] = {**proposal["target"], "actor_id": actor_id, "at": now}
    state["status"] = "approved"


def _begin_exit(state: dict, now: str) -> None:
    # A narrower renewal or a pending amendment must not erase an older exposure.
    obligations = [
        {**proposal["target"], "kind": kind, "item": item, "operation_id": str(uuid4()),
         "evidence_id": None, "observations": []}
        for proposal in state["revisions"] if proposal["approval"]
        for kind, field in (("data", "data_classes"), ("access", "access_scope"))
        for item in proposal["scope"][field]
    ]
    if not obligations:
        raise PlatformError(409, "VENDOR_NO_APPROVED_SCOPE")
    state.update(status="exiting", exit_started_at=now, obligations=obligations)


def _observe(item: dict, receipt: ExitReceipt | None, scope: VendorScope, started: str, used: set[str]) -> None:
    now = utc_now()
    history = item["observations"]
    if receipt is None:
        history.append({"checked_at": now.isoformat(), "outcome": "unknown"})
        return
    if ((receipt.tenant_id, receipt.engagement_id) != (scope.tenant_id, scope.engagement_id)
            or receipt.operation_id != UUID(item["operation_id"])
            or (receipt.digest, receipt.kind, receipt.item) != (item["digest"], item["kind"], item["item"])):
        raise PlatformError(409, "VENDOR_RECEIPT_MISMATCH")
    at = receipt.observed_at
    last = next((o["observed_at"] for o in reversed(history) if "observed_at" in o), started)
    if not isinstance(at, datetime) or at.utcoffset() is None or not datetime.fromisoformat(last) <= at <= now:
        raise PlatformError(409, "VENDOR_RECEIPT_TIME_INVALID")
    if receipt.outcome in _PROOF[item["kind"]]:
        if not isinstance(receipt.evidence_id, UUID) or str(receipt.evidence_id) in used:
            raise PlatformError(409, "VENDOR_EVIDENCE_INVALID")
        item["evidence_id"] = str(receipt.evidence_id)
        used.add(item["evidence_id"])
    elif receipt.outcome not in ("unknown", "pending", "failed", "payment_stopped"):
        raise PlatformError(409, "VENDOR_RECEIPT_INVALID")
    history.append({
        "checked_at": now.isoformat(), "outcome": receipt.outcome,
        "observed_at": at.astimezone(timezone.utc).isoformat(), "evidence_id": item["evidence_id"],
    })


class VendorGovernance:
    """One authorized entry point. No native vendor grant exists by default."""

    def __init__(self, bus: CommandBus, scopes: VendorScopes, assessments: VendorAssessments,
                 receipts: VendorReceipts, *, access: VendorAccess | None = None):
        self.bus = bus
        self.scopes = scopes
        self.assessments = assessments
        self.receipts = receipts
        self.access = access
        # The store can return a receipt before the handler. Only this instance
        # can enter the bus after preflight. This value is never a login role.
        self._dispatch = str(uuid4())
        bus.register(HandlerSpec(COMMAND, AGGREGATE, "M14", frozenset({self._dispatch}), self._handle))

    def _authorize(self, actor: Principal, uid: UUID, action: str) -> None:
        if (actor.enabled is not True or actor.actor_type != "human" or not actor.roles
                or not isinstance(actor.actor_id, UUID) or not isinstance(actor.tenant_id, UUID)
                or self.access is None or self.access.allowed(actor, uid, action) is not True):
            raise PlatformError(403, "VENDOR_ACCESS_DENIED")

    def _scope(self, actor: Principal, uid: UUID, action: str) -> VendorScope:
        self._authorize(actor, uid, action)
        scope = self.scopes.scope(actor.tenant_id, uid)
        self._authorize(actor, uid, action)
        if scope is None or (scope.tenant_id, scope.engagement_id) != (actor.tenant_id, uid):
            raise PlatformError(404, "VENDOR_NOT_FOUND")
        if scope.synthetic is not True:
            raise PlatformError(403, "VENDOR_SYNTHETIC_ONLY")
        return scope

    @staticmethod
    def _identity(scope: VendorScope, state: dict) -> None:
        original = state["revisions"][0]["scope"]
        if (str(scope.vendor_id), str(scope.service_id)) != (original["vendor_id"], original["service_id"]):
            raise PlatformError(404, "VENDOR_NOT_FOUND")

    def _engaged(self, scope: VendorScope) -> UUID | None:
        """Another open case for this vendor and service. A command reads this under the store's lock."""
        store = self.bus.store
        for uid in recorded(store, scope.tenant_id, AGGREGATE) - {scope.engagement_id}:
            state = store.aggregate(scope.tenant_id, AGGREGATE, uid).state
            original = state["revisions"][0]["scope"]
            if state["status"] != "exited" and (original["vendor_id"], original["service_id"]) == (
                    str(scope.vendor_id), str(scope.service_id)):
                return uid
        return None

    def _require_single_case(self, actor: Principal, scope: VendorScope) -> None:
        # Vendor and service never change within a case, so only its first submission needs this.
        uid = self._engaged(scope)
        if uid is None:
            return
        detail = "同一供應商與服務已有未退出的案件，請在原案續約、變更範圍或退出。"
        if self.access.allowed(actor, uid, "view") is True:
            detail += f"原案號 {uid}"
        raise PlatformError(409, "VENDOR_SERVICE_ALREADY_ENGAGED", detail)

    def _terms(self, scope: VendorScope) -> dict | None:
        terms = self.assessments.assessment(scope.tenant_id, scope.engagement_id, scope.digest)
        return _assessment(scope, terms)

    def _current(self, proposal: dict, scope: VendorScope) -> bool:
        _validate_scope(scope)
        return proposal["scope"] == scope.material() and self._terms(scope) == proposal["assessment"]

    @staticmethod
    def _escalate(state: dict, scope: VendorScope, actor_id: str, now: str) -> None:
        """Hand unproven obligations to incident handling. The exit itself stays open."""
        remaining = [item for item in state["obligations"] if not item["evidence_id"]]
        if state["status"] != "exiting" or not remaining or any(not item["observations"] for item in remaining):
            raise PlatformError(409, "VENDOR_EXIT_NOT_CHECKED")
        if state.get("escalation"):
            raise PlatformError(409, "VENDOR_ALREADY_ESCALATED")
        state["escalation"] = {
            "incident_id": str(uuid5(_INCIDENTS, f"{scope.tenant_id}:{scope.engagement_id}")),
            "actor_id": actor_id, "at": now, "operation_ids": [item["operation_id"] for item in remaining],
        }

    def _check_exit(self, state: dict, scope: VendorScope, actor: Principal) -> None:
        if state["status"] != "exiting":
            raise PlatformError(409, "VENDOR_EXIT_NOT_PENDING")
        used = {item["evidence_id"] for item in state["obligations"] if item["evidence_id"]}
        for item in state["obligations"]:
            if item["evidence_id"]:
                continue
            try:
                receipt = self.receipts.lookup(scope.tenant_id, scope.engagement_id, UUID(item["operation_id"]))
            except TimeoutError:
                receipt = None
            self._authorize(actor, scope.engagement_id, "check_exit")
            _observe(item, receipt, scope, state["exit_started_at"], used)
        if all(item["evidence_id"] for item in state["obligations"]):
            state["status"] = "exited"

    def _preflight(self, actor: Principal, uid: UUID, action: str) -> None:
        scope = self._scope(actor, uid, action)
        row = self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid)
        self._authorize(actor, uid, action)
        if row:
            self._identity(scope, row.state)

    def execute(self, command: Command, actor: Principal) -> CommandResult:
        command = replace(command, payload=dict(command.payload))
        action = _action(command)
        uid = command.aggregate_id
        try:
            self._preflight(actor, uid, action)
            result = self.bus.execute(command, replace(actor, roles=actor.roles | {self._dispatch}))
            if result.replayed:
                # A receipt only describes the historical command. It cannot grant access.
                self._preflight(actor, uid, action)
            return result
        except PlatformError as exc:
            if exc.status == 403:
                self.bus.store.record_denial(command, actor, exc.code)
            raise

    def _handle(self, state: dict | None, command: Command, scoped: Principal) -> HandlerResult:
        actor = replace(scoped, roles=scoped.roles - {self._dispatch})
        actor_id = str(actor.actor_id)
        action = _action(command)
        scope = self._scope(actor, command.aggregate_id, action)
        now = utc_now().isoformat()
        if state is None:
            if action != "submit":
                raise PlatformError(404, "VENDOR_NOT_FOUND")
            state = {"revisions": [], "history": [], "obligations": []}
        else:
            self._identity(scope, state)
            if state["status"] == "exited" or (
                    state["status"] == "exiting" and action not in ("check_exit", "escalate")):
                raise PlatformError(409, "VENDOR_EXIT_LOCKED")

        if action == "submit":
            _validate_scope(scope)
            if command.payload["scope_digest"] != scope.digest:
                raise PlatformError(412, "VENDOR_SCOPE_CHANGED")
            if not state["revisions"]:
                self._require_single_case(actor, scope)
            if _expired(scope):
                raise PlatformError(409, "VENDOR_TERM_EXPIRED")
            _submit(state, scope, self._terms(scope), actor_id)
        elif action == "approve":
            if not self._current(state["revisions"][-1], scope) or _expired(scope):
                raise PlatformError(412, "VENDOR_REVIEW_REQUIRED")
            _approve(state, command, actor_id, now)
        elif action == "begin_exit":
            _begin_exit(state, now)
        elif action == "escalate":
            self._escalate(state, scope, actor_id, now)
        else:
            self._check_exit(state, scope, actor)

        if self._scope(actor, command.aggregate_id, action) != scope:
            raise PlatformError(412, "VENDOR_SCOPE_CHANGED")
        # Resolve the assessment again after checking the source for drift.
        if action in ("submit", "approve"):
            if state["revisions"][-1]["assessment"] != self._terms(scope):
                raise PlatformError(412, "VENDOR_REVIEW_REQUIRED")
            self._authorize(actor, command.aggregate_id, action)
        summary = {"action": action, "status": state["status"]}
        state["history"].append({**summary, "actor_id": actor_id, "at": now,
                                 "version": command.expected_version + 1,
                                 "correlation_id": str(command.correlation_id)})
        return HandlerResult(state, (PendingEvent(EVENT, summary),), summary, changed_fields=(action, "status"))

    def _allowed_actions(self, actor: Principal, scope: VendorScope, state: dict | None, status: str) -> list[str]:
        # Only the next workbench commands for this current proposal. Historical
        # approvals still contribute obligations when execute starts an exit.
        actions = {"new": ("submit",), "review_required": ("submit", "begin_exit"), "review": ("approve",),
                   "approved": ("begin_exit",), "exiting": ("check_exit", "escalate")}.get(status, ())
        return [action for action in actions if self._offered(actor, scope, state, status, action)]

    def _offered(self, actor: Principal, scope: VendorScope, state: dict | None, status: str, action: str) -> bool:
        try:
            if action == "submit":
                # Do not fetch a new assessment on behalf of a read-only actor.
                self._authorize(actor, scope.engagement_id, action)
                if not state:
                    self._require_single_case(actor, scope)
                if _expired(scope):
                    return False
                _validate_submission(state["revisions"] if state else [], scope.material(), self._terms(scope))
            elif action == "approve":
                target = state["revisions"][-1]["target"]
                _validate_approval(state, str(actor.actor_id), {"action": action, **target})
            elif action == "begin_exit":
                # A changed scope or an ended term must still be able to exit what was approved before.
                approved = state["revisions"] if status == "review_required" else state["revisions"][-1:]
                if not any(proposal["approval"] for proposal in approved):
                    return False
            elif action == "escalate":
                remaining = [item for item in state["obligations"] if not item["evidence_id"]]
                if state.get("escalation") or not remaining or any(not item["observations"] for item in remaining):
                    return False
            elif all(item["evidence_id"] for item in state["obligations"]):
                return False
            self._authorize(actor, scope.engagement_id, action)
        except PlatformError as exc:
            if exc.status not in (403, 409, 412):
                raise
            return False
        return True

    def _read(self, actor: Principal, uid: UUID, action: str) -> tuple[VendorScope, dict | None, int, str, list[str]]:
        scope = self._scope(actor, uid, action)
        row = self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid)
        state, version, status = None, 0, "new"
        if row:
            state, version, status = row.state, row.version, row.state["status"]
            self._identity(scope, state)
        if not state:
            _validate_scope(scope)
        elif status not in ("exiting", "exited") and (
                not self._current(state["revisions"][-1], scope) or _expired(scope)):
            status = "review_required"
        # Keep the access port calls inside the source and version checks. GET
        # eligible has its own authority and never probes command grants.
        actions = self._allowed_actions(actor, scope, state, status) if action == "view" else []
        if self._scope(actor, uid, action) != scope:
            raise PlatformError(412, "VENDOR_SCOPE_CHANGED")
        if status in ("pending", "review", "approved") and self._terms(scope) != state["revisions"][-1]["assessment"]:
            status = "review_required"
            actions = []
        # An unchanged version does not cover grant withdrawal or reassessment.
        # Recheck only the previously offered command, after the projection reads.
        if actions:
            actions = self._allowed_actions(actor, scope, state, status)
        self._authorize(actor, uid, action)
        latest = self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid)
        if (latest.version if latest else 0) != version:
            raise PlatformError(412, "STALE_AGGREGATE_VERSION")
        return scope, state, version, status, actions

    def view(self, actor: Principal, uid: UUID) -> dict:
        return self._view(actor, uid)

    def _view(self, actor: Principal, uid: UUID) -> dict:
        scope, state, version, status, actions = self._read(actor, uid, "view")
        proposal = state["revisions"][-1] if status in ("pending", "review", "approved") else None
        obligations = state["obligations"] if state else []
        return {
            "version": version, "status": status, "allowed_actions": actions,
            "scope": scope.material(), "scope_digest": scope.digest,
            "target": proposal["target"] if proposal else None,
            "assessment": proposal["assessment"] if proposal else None,
            "missing": proposal["missing"] if status == "pending" else [],
            "obligations": obligations, "remaining": [item for item in obligations if not item["evidence_id"]],
            "expired": _expired(scope), "escalation": (state or {}).get("escalation"),
            # Each submitted version with the assessment it was decided on, including returned ones.
            "proposals": [{
                "target": item["target"], "scope_version": item["scope"]["version"],
                "contract_version_id": item["scope"]["contract_version_id"], "assessment": item["assessment"],
                "missing": item["missing"], "approval": item["approval"],
            } for item in (state["revisions"] if state else [])],
        }

    def list(self, actor: Principal) -> dict:
        def row(uid: UUID) -> dict:
            view = self._view(actor, uid)
            scope = view["scope"]
            return {
                **{key: scope[key] for key in ("engagement_id", "vendor_id", "service_id", "purpose", "valid_until")},
                **{key: view[key] for key in ("version", "status", "expired", "allowed_actions")},
                "remaining": len(view["remaining"]),
            }

        result = visible(inventory(self.scopes, "engagements", actor.tenant_id), row, "VENDOR_ACCESS_DENIED")
        result["items"].sort(key=lambda item: (item["status"] == "exited", item["purpose"], item["engagement_id"]))
        return result

    def eligible(self, actor: Principal, uid: UUID, *, revision: int, digest: str) -> bool:
        """Point-in-time test decision for this exact revision, never a reusable permission."""
        _, state, _, status, _ = self._read(actor, uid, "eligible")
        if status != "approved" or type(revision) is not int:
            return False
        proposal = state["revisions"][-1]
        target = {"revision": revision, "digest": digest}
        return proposal["target"] == target and all(proposal["approval"][k] == v for k, v in target.items())
