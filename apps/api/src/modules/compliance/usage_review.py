"""UC-18-B comparison of published content with its approval, and the resulting deviation cases."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Mapping, Protocol
from uuid import UUID, uuid5

from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform.types import PendingEvent, PlatformError, utc_now

TAKEDOWN = "request_compliance_usage_takedown"
RECHECK = "recheck_compliance_usage_takedown"
CLOSE = "close_compliance_usage_deviation"

MATCHED = "matched"
DEVIATED = "deviated"
UNVERIFIED = "content_unverified"
PENDING, STOPPED, UNKNOWN = "pending", "stopped", "unknown"

# Kept in the material aggregate, outside the published ComplianceMaterial shape.
MATCHES = "usage_matches"
DEVIATIONS = "usage_deviations"
STATE_FIELDS = frozenset({MATCHES, DEVIATIONS})
# Proposed in persistence-contract.md. Emitted only where the event registry publishes it.
EVENT = "compliance.usage_review_changed"
SCOPE_FIELDS = ("purpose", "audience", "channel")
# No approved company rule exists for these yet. They are reported, never inferred.
POLICY_STATUS = {"filing_type": "TBD", "retention_period": "TBD", "validity_period": "TBD"}

_ID = {"type": "string", "format": "uuid"}
_REASON = {"type": "string", "minLength": 1, "maxLength": 2000}


def _validator(**fields) -> Draft202012Validator:
    return Draft202012Validator(
        {"type": "object", "additionalProperties": False, "properties": fields, "required": list(fields)},
        format_checker=FormatChecker(),
    )


VALIDATORS = {
    TAKEDOWN: _validator(case_id=_ID, target_id=_ID, reason=_REASON),
    RECHECK: _validator(case_id=_ID, target_id=_ID),
    CLOSE: _validator(case_id=_ID, reason=_REASON, evidence_asset_id=_ID),
}


@dataclass(frozen=True, slots=True)
class Publication:
    """What the source itself found live at one placement."""

    channel: str
    placement_ref: str
    audience: str
    purpose: str
    content: str
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class UsageReadback:
    """No publications means the source holds only an activity receipt."""

    tenant_id: UUID
    material_id: UUID
    reference: str
    publications: tuple[Publication, ...]


@dataclass(frozen=True, slots=True)
class TakedownReceipt:
    tenant_id: UUID
    request_id: UUID
    channel: str
    placement_ref: str
    reference: str
    outcome: Literal["stopped", "unknown"]
    stopped_at: datetime | None = None
    executed_by: UUID | None = None


class UsageSourcePort(Protocol):
    """Injected by the host, never selected by a request. Both operations only read."""

    def read_usage(
        self, tenant_id: UUID, material_id: UUID, placement_ref: str, evidence: Mapping[str, Any],
    ) -> UsageReadback | None: ...

    def takedown_result(self, tenant_id: UUID, request: Mapping[str, Any]) -> TakedownReceipt | None: ...


@dataclass(frozen=True, slots=True)
class Comparison:
    status: str
    reference: str | None = None
    observations: tuple[dict, ...] = ()


def _invalid() -> PlatformError:
    return PlatformError(503, "COMPLIANCE_USAGE_SOURCE_INVALID", retryable=True)


def _text(*values: Any) -> bool:
    return all(isinstance(value, str) and value.strip() for value in values)


def _past(value: Any) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None and value <= utc_now()


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _sha256(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _checked_readback(value: Any, tenant_id: UUID, material_id: UUID) -> UsageReadback:
    if (
        not isinstance(value, UsageReadback) or value.tenant_id != tenant_id or value.material_id != material_id
        or not _text(value.reference) or not isinstance(value.publications, tuple)
        or not all(
            isinstance(item, Publication) and _past(item.observed_at)
            and _text(item.channel, item.placement_ref, item.audience, item.purpose, item.content)
            for item in value.publications
        )
    ):
        raise _invalid()
    return value


def compare(row: Mapping, use: Mapping, value: Any, tenant_id: UUID, material_id: UUID) -> Comparison:
    """Compare the source's own content with the approved revision, not with any supplied digest."""
    if value is None:
        return Comparison(UNVERIFIED)
    readback = _checked_readback(value, tenant_id, material_id)
    # A capture older than the approval may show an earlier approved revision.
    # It proves neither a match nor a deviation of this one.
    effective = datetime.fromisoformat(row["effective_at"])
    current = [item for item in readback.publications if item.observed_at >= effective]
    if not current:
        return Comparison(UNVERIFIED, readback.reference)
    approved_sha256 = _sha256(row["content"])
    if approved_sha256 != row["content_evidence"]["sha256"]:
        raise PlatformError(409, "COMPLIANCE_APPROVED_CONTENT_INTEGRITY")
    observations = []
    for item in current:
        observed = {
            "channel": item.channel, "placement_ref": item.placement_ref, "audience": item.audience,
            "purpose": item.purpose, "content": item.content, "content_sha256": _sha256(item.content),
            "observed_at": _stamp(item.observed_at),
        }
        observed["differences"] = [
            *(["content"] if observed["content_sha256"] != approved_sha256 else []),
            *(field for field in SCOPE_FIELDS if observed[field] != row[field]),
        ]
        observations.append(observed)
    if any(item["differences"] for item in observations):
        status = DEVIATED
    elif len(current) == len(readback.publications) and any(
        (item.channel, item.placement_ref) == (use["channel"], use["placement_ref"]) for item in current
    ):
        status = MATCHED
    else:
        status = UNVERIFIED
    return Comparison(status, readback.reference, tuple(observations))


def recorded_uses(state: Mapping) -> list[dict]:
    """Every retained use fact, including those excluded from the qualified list."""
    return [*state["uses"], *(case["use"] for case in state.get(DEVIATIONS, ()))]


def blocked(state: Mapping) -> bool:
    return any(case["state"] == "open" for case in state.get(DEVIATIONS, ()))


def record_match(state: dict, use: Mapping, comparison: Comparison) -> None:
    state.setdefault(MATCHES, []).append({
        "use_id": use["id"], "readback_reference": comparison.reference,
        "observations": list(comparison.observations),
    })


def open_case(state: dict, row: Mapping, use: dict, comparison: Comparison) -> dict:
    """Freeze the use, the approval it claimed and the read-back. Later commands only add outcomes."""
    case_id = uuid5(UUID(state["id"]), f"usage-deviation:{use['id']}")
    targets: dict[tuple[str, str], dict] = {}
    for item in comparison.observations:
        if item["differences"]:
            place = (item["channel"], item["placement_ref"])
            target = targets.setdefault(place, {
                "id": str(uuid5(case_id, "\n".join(place))), "channel": place[0], "placement_ref": place[1],
                "differences": [], "last_observed_at": item["observed_at"], "takedown": None,
            })
            target["differences"] = [
                field for field in ("content", *SCOPE_FIELDS)
                if field in target["differences"] or field in item["differences"]
            ]
            target["last_observed_at"] = max(
                target["last_observed_at"], item["observed_at"], key=datetime.fromisoformat)
    case = {
        "id": str(case_id), "state": "open", "opened_at": use["used_at"], "use": use,
        "approval": {
            **{key: row[key] for key in ("revision", "revision_sha256", *SCOPE_FIELDS, "effective_at")},
            "content_sha256": row["content_evidence"]["sha256"], "decision": row["decisions"][-1],
        },
        "readback_reference": comparison.reference, "observations": list(comparison.observations),
        "targets": list(targets.values()), "closure": None,
    }
    state.setdefault(DEVIATIONS, []).append(case)
    return case


def changed_event(state: Mapping, case: Mapping, action: str, target: Mapping | None = None) -> PendingEvent:
    """Identifiers only. Content, reasons and attachments stay in the case."""
    takedown = target["takedown"] if target else None
    return PendingEvent(EVENT, {
        "compliance_material_id": state["id"], "case_id": case["id"], "target_id": target["id"] if target else None,
        "request_id": takedown["request_id"] if takedown else None, "action": action,
    })


def find_case(state: Mapping, payload: Mapping) -> dict:
    case_id = str(UUID(payload["case_id"]))
    case = next((item for item in state.get(DEVIATIONS, ()) if item["id"] == case_id), None)
    if case is None:
        raise PlatformError(404, "COMPLIANCE_DEVIATION_NOT_FOUND")
    if case["state"] != "open":
        raise PlatformError(409, "COMPLIANCE_DEVIATION_CLOSED")
    return case


def find_target(case: Mapping, payload: Mapping) -> dict:
    target_id = str(UUID(payload["target_id"]))
    target = next((item for item in case["targets"] if item["id"] == target_id), None)
    if target is None:
        raise PlatformError(404, "COMPLIANCE_TAKEDOWN_TARGET_NOT_FOUND")
    return target


def target_status(target: Mapping) -> str:
    takedown = target["takedown"]
    if takedown is None:
        return PENDING
    return STOPPED if takedown["receipt"] is not None else UNKNOWN


def request_takedown(target: dict, *, actor_id: str, at: str, reason: str) -> None:
    """One request per placement for the life of the case. Nothing is sent from here."""
    if target["takedown"] is not None:
        raise PlatformError(409, "COMPLIANCE_TAKEDOWN_ALREADY_REQUESTED")
    target["takedown"] = {
        "request_id": str(uuid5(UUID(target["id"]), "takedown")), "requested_by": actor_id, "requested_at": at,
        "reason": reason, "lookups": [], "receipt": None,
    }


def lookup_request(target: Mapping) -> dict:
    """The original request to look up. A lookup never creates or replaces it."""
    takedown = target["takedown"]
    if takedown is None:
        raise PlatformError(409, "COMPLIANCE_TAKEDOWN_NOT_REQUESTED")
    if takedown["receipt"] is not None:
        raise PlatformError(409, "COMPLIANCE_TAKEDOWN_ALREADY_CONFIRMED")
    return {
        "request_id": takedown["request_id"], "requested_at": takedown["requested_at"],
        "channel": target["channel"], "placement_ref": target["placement_ref"],
    }


def record_lookup(target: dict, value: Any, *, tenant_id: UUID, actor_id: str, at: str) -> None:
    takedown = target["takedown"]
    if value is not None:
        if (
            not isinstance(value, TakedownReceipt) or value.tenant_id != tenant_id
            or not isinstance(value.request_id, UUID) or str(value.request_id) != takedown["request_id"]
            or (value.channel, value.placement_ref) != (target["channel"], target["placement_ref"])
            or not _text(value.reference) or value.outcome not in (STOPPED, UNKNOWN)
            or not (value.executed_by is None or isinstance(value.executed_by, UUID))
        ):
            raise _invalid()
        if value.outcome == STOPPED:
            # A stop before the last sighting cannot account for that sighting.
            if not _past(value.stopped_at) or value.stopped_at < datetime.fromisoformat(target["last_observed_at"]):
                raise _invalid()
            takedown["receipt"] = {
                "reference": value.reference, "stopped_at": _stamp(value.stopped_at),
                "executed_by": str(value.executed_by) if value.executed_by else None, "confirmed_at": at,
            }
    takedown["lookups"].append({
        "at": at, "actor_id": actor_id, "outcome": value.outcome if value is not None else UNKNOWN,
        "reference": value.reference if value is not None else None,
    })


def require_independent_reviewer(state: Mapping, case: Mapping, actor_id: str) -> None:
    takedowns = [target["takedown"] for target in case["targets"] if target["takedown"] is not None]
    involved = {
        state["created_by"], case["use"]["actor_id"],
        *(item["requested_by"] for item in takedowns),
        *(item["receipt"]["executed_by"] for item in takedowns if item["receipt"] is not None),
    }
    if actor_id in involved:
        raise PlatformError(403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED")


def require_all_stopped(case: Mapping) -> None:
    if any(target_status(target) != STOPPED for target in case["targets"]):
        raise PlatformError(409, "COMPLIANCE_TAKEDOWN_INCOMPLETE")


def close_case(case: dict, *, actor_id: str, at: str, reason: str, evidence: Mapping) -> None:
    used = {case["approval"]["content_sha256"], case["approval"]["decision"]["evidence"]["sha256"],
            case["use"]["evidence"]["sha256"]}
    if evidence["sha256"] in used:
        raise PlatformError(409, "COMPLIANCE_REVIEW_EVIDENCE_REUSED")
    case.update(state="closed", closure={
        "actor_id": actor_id, "at": at, "reason": reason, "evidence": dict(evidence),
    })


def matched_uses(state: Mapping) -> list[dict]:
    matched = {item["use_id"] for item in state.get(MATCHES, ())}
    return [use for use in state["uses"] if use["id"] in matched]


def view(state: Mapping) -> dict:
    """Uses without a retained read-back are unverified, including all earlier records."""
    matches = {item["use_id"]: item for item in state.get(MATCHES, ())}
    cases = state.get(DEVIATIONS, ())
    deviated = {case["use"]["id"]: case["id"] for case in cases}
    uses = [{
        **use, "deviation_id": deviated.get(use["id"]), "match": matches.get(use["id"]),
        "content_status": DEVIATED if use["id"] in deviated else MATCHED if use["id"] in matches else UNVERIFIED,
    } for use in recorded_uses(state)]
    deviations = []
    for case in cases:
        targets = [{**target, "status": target_status(target)} for target in case["targets"]]
        deviations.append({**case, "targets": targets, "takedown_summary": {
            status: [target["id"] for target in targets if target["status"] == status]
            for status in (PENDING, STOPPED, UNKNOWN)
        }})
    return {
        "material_id": state["id"], "version": state["version"], "new_use_blocked": blocked(state),
        "uses": sorted(uses, key=lambda use: datetime.fromisoformat(use["used_at"])),
        "deviations": deviations, "policy_status": dict(POLICY_STATUS),
    }
