"""UC-21-F synthetic vendor governance. No account, payment or notification operations."""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID, uuid4

from longhao_platform.bus import CommandBus, HandlerSpec
from longhao_platform.types import Command, CommandResult, HandlerResult, PendingEvent, PlatformError, Principal, utc_now

from .vendor_ports import Terms, VendorAccess, VendorAssessments, VendorReceipts, VendorScope, VendorScopes, digest


AGGREGATE = "vendor_engagement"
COMMAND = "m14.vendor_governance"
EVENT = "operations.vendor_governance_changed"  # Proposal only.
_FIELDS = {
    "submit": {"action", "scope_digest"}, "approve": {"action", "revision", "digest"},
    "begin_exit": {"action"}, "check_exit": {"action"},
}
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
            or not isinstance(scope.currency, str) or not re.fullmatch("[A-Z]{3}", scope.currency)
            or not isinstance(scope.cost, str) or not re.fullmatch(r"(0|[1-9][0-9]*)(\.[0-9]+)?", scope.cost)):
        raise PlatformError(409, "VENDOR_SCOPE_INVALID")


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


def _submit(state: dict, scope: VendorScope, assessment: dict | None, actor_id: str) -> None:
    revisions = state["revisions"]
    material = scope.material()
    if revisions:
        prior = revisions[-1]
        previous = prior["scope"]
        if scope.version < previous["version"] or (scope.version == previous["version"] and material != previous):
            raise PlatformError(412, "VENDOR_SCOPE_VERSION_CONFLICT")
        if material == previous and assessment == prior["assessment"]:
            raise PlatformError(409, "VENDOR_ALREADY_SUBMITTED")
        if assessment and any(r["assessment"] and r["assessment"]["assessment_id"] == assessment["assessment_id"]
                              for r in revisions):
            raise PlatformError(409, "VENDOR_ASSESSMENT_REUSED")
    revision = len(revisions) + 1
    proposal = {"revision": revision, "scope": material, "assessment": assessment, "maker": actor_id}
    missing = [key for key in _CONTROLS if not assessment or assessment[key] is not True]
    target = {"revision": revision, "digest": digest(proposal)}
    revisions.append({**proposal, "target": target, "missing": missing, "approval": None})
    state["status"] = "pending" if missing else "review"


def _approve(state: dict, command: Command, actor_id: str, now: str) -> None:
    proposal = state["revisions"][-1]
    if proposal["missing"]:
        raise PlatformError(409, "VENDOR_TERMS_INSUFFICIENT")
    if state["status"] != "review" or command.payload != {"action": "approve", **proposal["target"]}:
        raise PlatformError(409, "VENDOR_TARGET_MISMATCH")
    if len({actor_id, proposal["maker"], proposal["assessment"]["assessor_id"]}) != 3:
        raise PlatformError(403, "VENDOR_INDEPENDENT_APPROVAL_REQUIRED")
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


def _check_exit(state: dict, scope: VendorScope, receipts: VendorReceipts) -> None:
    if state["status"] != "exiting":
        raise PlatformError(409, "VENDOR_EXIT_NOT_PENDING")
    used = {item["evidence_id"] for item in state["obligations"] if item["evidence_id"]}
    for item in state["obligations"]:
        if item["evidence_id"]:
            continue
        key = (scope.tenant_id, scope.engagement_id, UUID(item["operation_id"]))
        try:
            receipt = receipts.lookup(*key)
        except TimeoutError:
            receipt = None
        now = utc_now()
        observation = {"checked_at": now.isoformat(), "outcome": "unknown"}
        history = item["observations"]
        if receipt is not None:
            if ((receipt.tenant_id, receipt.engagement_id, receipt.operation_id) != key
                    or (receipt.digest, receipt.kind, receipt.item) != (item["digest"], item["kind"], item["item"])):
                raise PlatformError(409, "VENDOR_RECEIPT_MISMATCH")
            at = receipt.observed_at
            last = next((o["observed_at"] for o in reversed(history) if "observed_at" in o), state["exit_started_at"])
            if (not isinstance(at, datetime) or at.utcoffset() is None
                    or not datetime.fromisoformat(last) <= at <= now):
                raise PlatformError(409, "VENDOR_RECEIPT_TIME_INVALID")
            if receipt.outcome in _PROOF[item["kind"]]:
                if not isinstance(receipt.evidence_id, UUID) or str(receipt.evidence_id) in used:
                    raise PlatformError(409, "VENDOR_EVIDENCE_INVALID")
                item["evidence_id"] = str(receipt.evidence_id)
                used.add(item["evidence_id"])
            elif receipt.outcome not in ("unknown", "pending", "failed", "payment_stopped"):
                raise PlatformError(409, "VENDOR_RECEIPT_INVALID")
            observation.update(outcome=receipt.outcome, observed_at=at.astimezone(timezone.utc).isoformat(),
                               evidence_id=item["evidence_id"])
        history.append(observation)
    if all(item["evidence_id"] for item in state["obligations"]):
        state["status"] = "exited"
