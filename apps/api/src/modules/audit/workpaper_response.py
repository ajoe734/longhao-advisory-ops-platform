"""UC-20-B Step 3 (G5a) responsible-unit explanations attached to workpapers.

Management explanations are strictly supplemental and never rewrite original
evidence timestamps, snapshots, workpaper conclusions, or finding states.
"""
from __future__ import annotations

from uuid import UUID

from jsonschema import Draft202012Validator

from longhao_platform.types import PlatformError

from .evidence import wire_time
from .population import digest

RESPOND_WORKPAPER = "respond_audit_workpaper"
# Exact change name for core.audit_event; the published plan_changed event enum stays coarser.
WORKPAPER_RESPONDED = "workpaper_response"
EVIDENCE_STATUSES = ("supplemental_explanation", "original_not_found")
_WORKPAPER_FIELDS = ("id", "title", "procedure", "conclusion", "sample_ids", "created_by", "created_at")

_REQUEST = Draft202012Validator({
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "workpaper_id": {"type": "string"},
        "explanation": {"type": "string", "minLength": 1, "maxLength": 2000},
        "evidence_status": {"type": "string", "enum": list(EVIDENCE_STATUSES)},
    },
    "required": ["workpaper_id", "explanation"],
})


def request_body(payload) -> dict:
    # Commands can also run directly on the bus without the HTTP parser.
    body = dict(payload)
    try:
        if not _REQUEST.is_valid(body):
            raise ValueError
        explanation = body["explanation"].strip()
        if not explanation:
            raise ValueError
        body["workpaper_id"] = str(UUID(body["workpaper_id"]))
        body["explanation"] = explanation
        body["evidence_status"] = body.get("evidence_status", "supplemental_explanation")
    except (TypeError, ValueError, KeyError):
        raise PlatformError(422, "AUDIT_INVALID_REQUEST") from None
    return body


def add(workpaper: dict, body: dict, *, identifier: str, actor_id: str, responsible_unit: str) -> None:
    row = {
        "id": identifier,
        "actor_id": actor_id,
        "responsible_unit": responsible_unit,
        "at": wire_time(),
        "explanation": body["explanation"],
        "evidence_status": body["evidence_status"],
        "workpaper_sha256": digest({key: workpaper[key] for key in _WORKPAPER_FIELDS}),
    }
    workpaper.setdefault("responses", []).append({**row, "sha256": digest(row)})


def view(plan: dict, workpaper: dict, *, actor_id: str | None = None) -> dict:
    rows = workpaper.get("responses", [])
    visible = [row for row in rows if row["actor_id"] == actor_id] if actor_id is not None else rows
    return {
        "plan_id": plan["id"],
        "version": plan["version"],
        "workpaper_id": workpaper["id"],
        "plan_state": plan["state"],
        "responses": visible,
    }
