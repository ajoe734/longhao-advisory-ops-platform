"""UC-20-B E02 (G7) in-plan limited-purpose restricted evidence access requests.

An uncleared plan lead may request limited-purpose access to restricted AML
evidence during fieldwork or after sample sealing. Only a human with compliance_supervisor who
is neither the applicant nor a plan beneficiary may approve or reject it.
Pending or rejected requests never disclose restricted evidence.
"""
from __future__ import annotations

from uuid import UUID

from jsonschema import Draft202012Validator

from longhao_platform.types import PlatformError, Principal

from .evidence import wire_time
from .population import digest

REQUEST_ACCESS = "request_audit_access"
DECIDE_ACCESS = "decide_audit_access"
# Exact change names for core.audit_event; published plan_changed event enum stays coarser.
ACCESS_REQUESTED = "access_request"
ACCESS_DECIDED = "access_decision"
APPROVER = frozenset({"compliance_supervisor"})

_TEXT = {"type": "string", "minLength": 1, "maxLength": 2000}

_REQUEST = Draft202012Validator({
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "purpose": {"type": "string", "enum": ["internal_audit"]},
        "scope": {"type": "string", "enum": ["restricted_aml"]},
        "reason": _TEXT,
    },
    "required": ["purpose", "scope", "reason"],
})

_DECISION = Draft202012Validator({
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "request_id": {"type": "string"},
        "decision": {"type": "string", "enum": ["approve", "reject"]},
        "note": _TEXT,
    },
    "required": ["request_id", "decision", "note"],
})


def request_body(payload) -> dict:
    body = dict(payload)
    try:
        if not _REQUEST.is_valid(body):
            raise ValueError
        reason = body["reason"].strip()
        if not reason:
            raise ValueError
        body["reason"] = reason
    except (TypeError, ValueError, KeyError):
        raise PlatformError(422, "AUDIT_INVALID_REQUEST") from None
    return body


def decision_body(payload) -> dict:
    body = dict(payload)
    try:
        if not _DECISION.is_valid(body):
            raise ValueError
        note = body["note"].strip()
        if not note:
            raise ValueError
        body["request_id"] = str(UUID(body["request_id"]))
        body["note"] = note
    except (TypeError, ValueError, KeyError):
        raise PlatformError(422, "AUDIT_INVALID_REQUEST") from None
    return body


def add(plan: dict, body: dict, *, identifier: str, applicant_id: str) -> dict:
    if any(
        row["scope"] == body["scope"] and row["state"] == "pending"
        for row in plan.get("access_requests", ())
    ):
        raise PlatformError(409, "AUDIT_ACCESS_REQUEST_PENDING")
    row = {
        "id": identifier,
        "applicant_id": applicant_id,
        "at": wire_time(),
        "purpose": body["purpose"],
        "scope": body["scope"],
        "reason": body["reason"],
        "state": "pending",
    }
    entry = {**row, "sha256": digest(row), "decision": None}
    plan.setdefault("access_requests", []).append(entry)
    return entry


def decide(plan: dict, body: dict, *, actor: Principal) -> dict:
    row = next(
        (item for item in plan.get("access_requests", ()) if item["id"] == body["request_id"]),
        None,
    )
    if row is None:
        raise PlatformError(404, "AUDIT_ACCESS_REQUEST_NOT_FOUND")
    if (
        not actor.enabled
        or actor.actor_type != "human"
        or not (APPROVER <= actor.roles)
        or str(actor.tenant_id) != plan["tenant_id"]
        or str(actor.actor_id) == row["applicant_id"]
        or str(actor.actor_id) in (plan["lead_id"], plan["reviewer_id"])
    ):
        raise PlatformError(403, "AUDIT_ACCESS_APPROVER_REQUIRED")
    if plan["state"] not in {"fieldwork", "evidence_ready"}:
        raise PlatformError(409, "AUDIT_STATE_CONFLICT")
    if row["state"] != "pending" or row["decision"] is not None:
        raise PlatformError(409, "AUDIT_ACCESS_REQUEST_DECIDED")
    row["state"] = body["decision"]
    row["decision"] = {
        "decision": body["decision"],
        "note": body["note"],
        "actor_id": str(actor.actor_id),
        "at": wire_time(),
        "request_sha256": row["sha256"],
    }
    return row


def view(plan: dict) -> dict:
    return {
        "plan_id": plan["id"],
        "version": plan["version"],
        "access_requests": plan.get("access_requests", []),
    }


def restricted_granted(plan: dict, actor: Principal) -> bool:
    """Return True only when an approved limited-purpose AML grant exists for this plan reader."""
    if not (
        actor.enabled
        and actor.actor_type == "human"
        and str(actor.tenant_id) == plan.get("tenant_id")
        and str(actor.actor_id) in (plan.get("lead_id"), plan.get("reviewer_id"))
    ):
        return False
    return any(
        row.get("scope") == "restricted_aml"
        and row.get("purpose") == "internal_audit"
        and row.get("state") == "approve"
        for row in plan.get("access_requests", ())
    )
