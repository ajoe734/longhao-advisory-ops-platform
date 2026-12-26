"""UC-20-C E02 deadline extensions. The original due_on is never written here.

The maximum number and length of extensions and any higher approval level are
TBD. No limit is assumed until an approved policy exists.
"""
from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from jsonschema import Draft202012Validator

from longhao_platform.types import PlatformError, utc_now

from .evidence import wire_time
from .population import digest

REQUEST_EXTENSION = "request_audit_finding_extension"
DECIDE_EXTENSION = "decide_audit_finding_extension"
# Exact changes for the audit log. The published event enum has no such values.
REQUESTED = "extension_request"
DECIDED = "extension_decision"

_ID = {"type": "string"}
_TEXT = {"type": "string", "minLength": 1, "maxLength": 2000}


def _schema(**properties) -> Draft202012Validator:
    return Draft202012Validator({
        "type": "object", "additionalProperties": False, "properties": properties, "required": list(properties),
    })


_REQUEST = _schema(finding_id=_ID, reason=_TEXT, interim_controls=_TEXT, residual_risk=_TEXT,
                   requested_due_on={"type": "string"})
_DECISION = _schema(finding_id=_ID, extension_id=_ID, decision={"enum": ["approve", "reject"]}, note=_TEXT)


def _body(payload, schema: Draft202012Validator) -> dict:
    # Until OpenAPI has these requests, the command is the only input boundary.
    body = dict(payload)
    try:
        if not schema.is_valid(body) or not all(value.strip() for value in body.values()):
            raise ValueError
        for key in ("finding_id", "extension_id"):
            if key in body:
                body[key] = str(UUID(body[key]))
        due_on = body.get("requested_due_on")
        if due_on is not None and date.fromisoformat(due_on).isoformat() != due_on:
            raise ValueError
    except ValueError:
        raise PlatformError(422, "AUDIT_INVALID_REQUEST") from None
    return body


def request_body(payload) -> dict:
    return _body(payload, _REQUEST)


def decision_body(payload) -> dict:
    return _body(payload, _DECISION)


def _deadlines(finding: dict, on: str) -> dict:
    approved = [row["requested_due_on"] for row in finding.get("extensions", ())
                if row["decision"] and row["decision"]["decision"] == "approve"]
    current = approved[-1] if approved else finding["due_on"]
    ever_overdue = any(
        row.get("original_overdue") or (row.get("decision") and row["decision"].get("original_overdue"))
        for row in finding.get("extensions", ())
    )
    return {
        "due_on": finding["due_on"], "effective_due_on": current,
        "original_overdue": ever_overdue or on > finding["due_on"], "effective_overdue": on > current,
    }


def _later(due_on: str, finding: dict, today: str) -> None:
    # New findings already refuse a past due date. Extensions follow that rule.
    if due_on <= _deadlines(finding, today)["effective_due_on"] or due_on < today:
        raise PlatformError(422, "AUDIT_EXTENSION_DUE_DATE_INVALID")


def request(finding: dict, body: dict, *, identifier: str, actor_id: str) -> None:
    if finding["state"] not in {"open", "returned"}:
        raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")
    if any(row["decision"] is None for row in finding.get("extensions", ())):
        raise PlatformError(409, "AUDIT_EXTENSION_PENDING")
    now = utc_now()
    today = now.date().isoformat()
    _later(body["requested_due_on"], finding, today)
    row = {
        "id": identifier, "actor_id": actor_id, "at": wire_time(now), **_deadlines(finding, today),
        **{key: value for key, value in body.items() if key != "finding_id"},
    }
    finding.setdefault("extensions", []).append({**row, "sha256": digest(row), "decision": None})


def decide(finding: dict, body: dict, *, actor_id: str) -> None:
    row = next((row for row in finding.get("extensions", ()) if row["id"] == body["extension_id"]), None)
    if row is None:
        raise PlatformError(404, "AUDIT_EXTENSION_NOT_FOUND")
    if row["decision"] is not None:
        raise PlatformError(409, "AUDIT_EXTENSION_DECIDED")
    if finding["state"] == "closed":
        raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")
    now = utc_now()
    today = now.date().isoformat()
    if body["decision"] == "approve":
        _later(row["requested_due_on"], finding, today)
    # Facts at decision time, before this decision replaces the deadline.
    row["decision"] = {
        "decision": body["decision"], "note": body["note"], "actor_id": actor_id, "at": wire_time(now),
        "request_sha256": row["sha256"], **_deadlines(finding, today),
    }


def summary(finding: dict) -> dict:
    """Return deadline, overdue and extension facts without mutating the finding."""
    closed = finding["state"] == "closed"
    at = datetime.fromisoformat(finding["reviews"][-1]["at"]) if closed else utc_now()
    rows = finding.get("extensions", [])
    result = {**_deadlines(finding, at.date().isoformat())}
    if rows:
        result["extensions"] = rows
    return result


def view(plan: dict, finding: dict) -> dict:
    """A closed finding is measured at its closing review, not at the time of reading."""
    closed = finding["state"] == "closed"
    at = datetime.fromisoformat(finding["reviews"][-1]["at"]) if closed else utc_now()
    rows = finding.get("extensions", [])
    return {
        "plan_id": plan["id"], "version": plan["version"], "finding_id": finding["id"], "state": finding["state"],
        **_deadlines(finding, at.date().isoformat()),
        "pending_id": None if closed else next((row["id"] for row in rows if row["decision"] is None), None),
        "extensions": rows, "policy_status": "TBD",
    }
