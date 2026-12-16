"""UC-21-E request decisions and original receipts. No live provider or HTTP binding."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from longhao_platform.bus import CommandBus, HandlerSpec
from longhao_platform.types import Command, CommandResult, HandlerResult, PendingEvent, PlatformError, Principal, utc_now

from .privacy_ports import Original, PrivacyAccess, PrivacyOriginals, PrivacyReceipts, ScopeItem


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
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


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
    return {
        "origin": _origin(original), "identity_evidence": str(original.identity_evidence),
        "scope_evidence": str(original.scope_evidence), "channel_id": str(original.channel_id),
        "reply_sha256": original.reply_sha256,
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


def _assess(state: dict, original: Original, actor_id: str) -> None:
    if state["status"] not in ("ready", "review", "approved", "reply_ready", "returned"):
        raise PlatformError(409, "PRIVACY_ASSESSMENT_UNAVAILABLE")
    material = _material(original)
    if state["processed_revision"] is not None:
        # A returned package may be amended. Never repeat or silently replace processed work.
        executed = state["plans"][state["processed_revision"] - 1]["material"]
        if any(executed[key] != material[key] for key in ("origin", "scope_evidence", "items")):
            raise PlatformError(409, "PRIVACY_PROCESSED_SCOPE_CHANGED")
    revision = len(state["plans"]) + 1
    state["plans"].append({
        "revision": revision, "digest": _digest({"revision": revision, **material}),
        "material": material, "maker": actor_id, "approval": None,
    })
    state["status"] = "review"


def _approve(state: dict, original: Original, actor_id: str, fields: dict, now: str) -> None:
    plan = _current_plan(state, original)
    if state["status"] != "review" or fields != _target(plan):
        raise PlatformError(409, "PRIVACY_TARGET_MISMATCH")
    if actor_id == plan["maker"]:
        raise PlatformError(403, "PRIVACY_INDEPENDENT_APPROVAL_REQUIRED")
    plan["approval"] = {**fields, "actor_id": actor_id, "at": now}
    state["status"] = "approved" if state["processed_revision"] is None else "reply_ready"


def _operation(plan: dict, kind: str, *, item: dict | None = None, copy_id: str | None = None) -> dict:
    return {
        "operation_id": str(uuid4()), "target": _target(plan), "kind": kind, "status": "pending",
        "category": item["category"] if item else None, "version_id": item["version_id"] if item else None,
        "copy_id": copy_id, "observations": [],
    }


def _dispatch(state: dict, original: Original, action: str) -> None:
    """Commit work identifiers only. Consumers must read the exact approved target."""
    plan = _current_plan(state, original)
    approval = plan["approval"]
    if not approval or any(approval[key] != value for key, value in _target(plan).items()):
        raise PlatformError(409, "PRIVACY_APPROVAL_REQUIRED")
    operations = state["operations"]
    if action == "reply":
        if state["status"] != "reply_ready":
            raise PlatformError(409, "PRIVACY_WORK_PENDING")
        operations.append(_operation(plan, "secure_reply"))
        state["status"] = "reply_pending"
        return
    if state["status"] != "approved" or state["processed_revision"] is not None:
        raise PlatformError(409, "PRIVACY_ALREADY_PROCESSED")
    state["processed_revision"] = plan["revision"]
    for item in plan["material"]["items"]:
        if item["action"] == "retain":
            continue
        operations.append(_operation(plan, item["action"], item=item))
        if item["action"] == "stop_use":
            operations.append(_operation(plan, "reassess_services", item=item))
        for copy_id in item["copy_ids"]:
            operations.append(_operation(plan, "check_copy", item=item, copy_id=copy_id))
    state["status"] = "processing" if operations else "reply_ready"
