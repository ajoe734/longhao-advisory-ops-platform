"""UC-18-B comparison of published content with its approval, and the resulting stop-use cases."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Mapping, Protocol
from uuid import UUID, uuid5

from longhao_platform.types import PendingEvent, PlatformError, utc_now

TAKEDOWN = "request_compliance_usage_takedown"
RECHECK = "recheck_compliance_usage_takedown"
CLOSE = "close_compliance_usage_deviation"
VERIFY = "verify_compliance_usage_takedown"
ESCALATE = "escalate_compliance_usage_case"
FILE = "record_compliance_usage_filing"
CHECK = "recheck_compliance_material_use"
CONFIRM = "confirm_compliance_material_use"

MATCHED = "matched"
DEVIATED = "deviated"
UNVERIFIED = "content_unverified"
PENDING, STOPPED, UNKNOWN = "pending", "stopped", "unknown"

# Kept in the material aggregate, outside the published ComplianceMaterial shape.
MATCHES = "usage_matches"
DEVIATIONS = "usage_deviations"
FILINGS = "usage_filings"
CHECKS = "usage_checks"
CONFIRMATIONS = "usage_confirmations"
STATE_FIELDS = frozenset({MATCHES, DEVIATIONS, FILINGS, CHECKS, CONFIRMATIONS})
# A case is opened by a detected deviation or by withdrawing an approval that is still in use.
DEVIATION, WITHDRAWAL = "deviation", "withdrawal"
UNDETERMINED, NOT_REQUIRED, RECEIPT_MISSING, FILED = "undetermined", "not_required", "receipt_missing", "filed"
RESOLVED_FILINGS = frozenset({NOT_REQUIRED, FILED})
EVENT = "compliance.usage_review_changed"
SCOPE_FIELDS = ("purpose", "audience", "channel")
# No approved company rule exists for these yet. They are reported, never inferred.
POLICY_STATUS = {"filing_type": "TBD", "retention_period": "TBD", "validity_period": "TBD"}


def published_state(state: Mapping) -> dict:
    """The revision fields shared by the material API and its persisted receipt."""
    return {key: value for key, value in state.items() if key not in STATE_FIELDS}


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


def instant(value: str) -> datetime:
    """A contract timestamp, compared as a time and never as text."""
    return datetime.fromisoformat(value)


def _past(value: Any) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None and value <= utc_now()


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _sha256(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def declared_period(row: Mapping) -> bool:
    return row.get("valid_from") is not None and row.get("valid_until") is not None


def approval_period(row: Mapping, at: datetime) -> str:
    """Only the period approved with this revision counts. No default period is assumed."""
    if not declared_period(row):
        return "undeclared"
    if at > instant(row["valid_until"]):
        return "expired"
    if at < instant(row["valid_from"]):
        return "not_started"
    return "in_period"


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
            *(["period"] if approval_period(row, item.observed_at) != "in_period" else []),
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
    """Every retained use fact once, including those excluded from the qualified list."""
    kept = {use["id"] for use in state["uses"]}
    return [*state["uses"], *(use for use in _case_uses(state) if use["id"] not in kept)]


def _case_uses(state: Mapping) -> list[dict]:
    return [case["use"] for case in state.get(DEVIATIONS, ()) if case["use"] is not None]


def qualified_uses(state: Mapping) -> list[dict]:
    """Uses not found to deviate, at recording or at any later check."""
    deviated = {use["id"] for use in _case_uses(state)}
    return [use for use in state["uses"] if use["id"] not in deviated]


def blocked(state: Mapping) -> bool:
    return any(case["state"] == "open" for case in state.get(DEVIATIONS, ()))


def record_match(state: dict, use: Mapping, comparison: Comparison) -> None:
    state.setdefault(MATCHES, []).append({
        "use_id": use["id"], "readback_reference": comparison.reference,
        "observations": list(comparison.observations),
    })


def _approval(row: Mapping) -> dict:
    return {
        **{key: row[key] for key in ("revision", "revision_sha256", *SCOPE_FIELDS, "effective_at")},
        **{key: row[key] for key in ("valid_from", "valid_until") if key in row},
        "content_sha256": row["content_evidence"]["sha256"], "decision": row["decisions"][0],
    }


def open_case(state: dict, row: Mapping, use: dict, comparison: Comparison, at: str) -> dict:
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
                field for field in ("content", *SCOPE_FIELDS, "period")
                if field in target["differences"] or field in item["differences"]
            ]
            target["last_observed_at"] = max(
                target["last_observed_at"], item["observed_at"], key=datetime.fromisoformat)
    case = {
        "id": str(case_id), "kind": DEVIATION, "state": "open", "opened_at": at, "use": use,
        "approval": _approval(row),
        "readback_reference": comparison.reference, "observations": list(comparison.observations),
        "targets": list(targets.values()), "closure": None,
    }
    state.setdefault(DEVIATIONS, []).append(case)
    return case


def _live_places(state: Mapping) -> dict[tuple[str, str], dict]:
    """Every placement last known to be live. Only a confirmed stop after that sighting removes one."""
    seen: dict[tuple[str, str], dict] = {}

    def sighting(channel, placement, at, use):
        place = seen.setdefault((channel, placement), {"last": at, "use_ids": [], "revisions": []})
        place["last"] = max(place["last"], at, key=instant)
        for key, value in (("use_ids", use["id"]), ("revisions", use["revision"])):
            if value not in place[key]:
                place[key].append(value)

    uses = {use["id"]: use for use in recorded_uses(state)}
    for use in uses.values():
        sighting(use["channel"], use["placement_ref"], use["used_at"], use)
    for match in state.get(MATCHES, ()):
        for item in match["observations"]:
            sighting(item["channel"], item["placement_ref"], item["observed_at"], uses[match["use_id"]])
    for case in state.get(DEVIATIONS, ()):
        for item in case["observations"]:
            sighting(item["channel"], item["placement_ref"], item["observed_at"], case["use"])
    for case in state.get(DEVIATIONS, ()):
        for target in case["targets"]:
            key = target["channel"], target["placement_ref"]
            stopped = target["takedown"] and target["takedown"]["receipt"]
            # An open case already tracks its own placements and their single request.
            if key in seen and (case["state"] == "open" or (
                    stopped and instant(stopped["stopped_at"]) >= instant(seen[key]["last"]))):
                del seen[key]
    return seen


def open_withdrawal(state: dict, row: Mapping, at: str) -> dict | None:
    """List every placement left without an approval. Withdrawing never stops a channel by itself."""
    places = _live_places(state)
    if not places:
        return None
    case_id = uuid5(UUID(state["id"]), f"usage-withdrawal:{row['revision']}")
    case = {
        "id": str(case_id), "kind": WITHDRAWAL, "state": "open", "opened_at": at, "use": None,
        "approval": _approval(row), "withdrawal": row["decisions"][-1],
        "readback_reference": None, "observations": [], "closure": None,
        "targets": [{
            "id": str(uuid5(case_id, "\n".join(place))), "channel": place[0], "placement_ref": place[1],
            "differences": ["approval_withdrawn"], "last_observed_at": found["last"],
            "use_ids": found["use_ids"], "revisions": found["revisions"], "takedown": None,
        } for place, found in places.items()],
    }
    state.setdefault(DEVIATIONS, []).append(case)
    return case


def changed_event(
    state: Mapping, action: str, *, case: Mapping | None = None, target: Mapping | None = None,
    use_id: str | None = None,
) -> PendingEvent:
    """Identifiers only. Content, reasons and attachments stay in the case."""
    takedown = target["takedown"] if target else None
    return PendingEvent(EVENT, {
        "compliance_material_id": state["id"], "case_id": case["id"] if case else None, "use_id": use_id,
        "target_id": target["id"] if target else None,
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


def find_use(state: Mapping, payload: Mapping) -> dict:
    use_id = str(UUID(payload["use_id"]))
    use = next((item for item in recorded_uses(state) if item["id"] == use_id), None)
    if use is None:
        raise PlatformError(404, "COMPLIANCE_USE_NOT_FOUND")
    if any(item["id"] == use_id for item in _case_uses(state)):
        raise PlatformError(409, "COMPLIANCE_USAGE_DEVIATION_RECORDED")
    return use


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


def verify_manually(
    target: dict, *, actor_id: str, at: str, stopped_at: str, reason: str, evidence: Mapping,
) -> None:
    """A person's checked evidence replaces a missing receipt. The look-ups that found none are kept."""
    lookup_request(target)
    takedown = target["takedown"]
    if not takedown["lookups"]:
        raise PlatformError(409, "COMPLIANCE_TAKEDOWN_LOOKUP_REQUIRED")
    stopped = instant(stopped_at)
    if not _past(stopped) or stopped < instant(target["last_observed_at"]):
        raise PlatformError(422, "COMPLIANCE_TAKEDOWN_TIME_INVALID")
    takedown["receipt"] = {
        "reference": f"manual:{evidence['asset_id']}", "stopped_at": _stamp(stopped), "executed_by": None,
        "confirmed_at": at, "verified_by": actor_id, "reason": reason, "evidence": dict(evidence),
    }


def _case_people(state: Mapping, case: Mapping) -> set[str | None]:
    """The maker, everyone who recorded a use in the case and everyone who asked for a stop."""
    ids = {use_id for target in case["targets"] for use_id in target.get("use_ids", ())}
    uses = [use for use in recorded_uses(state) if use["id"] in ids]
    if case["use"] is not None:
        uses.append(case["use"])
    return {state["created_by"], *(use["actor_id"] for use in uses),
            *(target["takedown"]["requested_by"] for target in case["targets"] if target["takedown"] is not None)}


def _independent(actor_id: str, involved: set[str | None]) -> None:
    if actor_id in involved:
        raise PlatformError(403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED")


def require_independent_verifier(state: Mapping, case: Mapping, actor_id: str) -> None:
    _independent(actor_id, _case_people(state, case))


def require_independent_reviewer(state: Mapping, case: Mapping, actor_id: str) -> None:
    receipts = [target["takedown"]["receipt"] for target in case["targets"]
                if target["takedown"] is not None and target["takedown"]["receipt"] is not None]
    _independent(actor_id, _case_people(state, case) | {
        receipt.get(key) for receipt in receipts for key in ("executed_by", "verified_by")})


def require_independent_of_use(state: Mapping, use: Mapping, actor_id: str) -> None:
    _independent(actor_id, {state["created_by"], use["actor_id"]})


def require_all_stopped(case: Mapping) -> None:
    if any(target_status(target) != STOPPED for target in case["targets"]):
        raise PlatformError(409, "COMPLIANCE_TAKEDOWN_INCOMPLETE")


def _reviewed_evidence(state: Mapping) -> set[str]:
    """Digests of every attachment already standing for something else on this material."""
    used = {row["content_evidence"]["sha256"] for row in state["versions"]}
    used |= {item["evidence"]["sha256"] for row in state["versions"] for item in row["decisions"]}
    used |= {use["evidence"]["sha256"] for use in recorded_uses(state)}
    used |= {use["consent_evidence"]["sha256"] for use in recorded_uses(state) if use.get("consent_evidence")}
    used |= {item["evidence"]["sha256"] for item in state.get(CONFIRMATIONS, ())}
    used |= {item["receipt"]["sha256"] for item in state.get(FILINGS, ()) if item["receipt"]}
    for case in state.get(DEVIATIONS, ()):
        if case["closure"]:
            used.add(case["closure"]["evidence"]["sha256"])
        for target in case["targets"]:
            receipt = target["takedown"] and target["takedown"]["receipt"]
            if receipt and receipt.get("evidence"):
                used.add(receipt["evidence"]["sha256"])
    return used


def require_new_evidence(state: Mapping, evidence: Mapping) -> None:
    if evidence["sha256"] in _reviewed_evidence(state):
        raise PlatformError(409, "COMPLIANCE_REVIEW_EVIDENCE_REUSED")


def filing_status(state: Mapping, subject_id: str) -> dict:
    """The recorded judgement for one use or case. Without one it stays undetermined, never exempt."""
    entries = [item for item in state.get(FILINGS, ()) if item["subject_id"] == subject_id]
    if entries:
        latest = entries[-1]
        status = (NOT_REQUIRED if latest["requirement"] == "not_required"
                  else FILED if latest["receipt"] is not None else RECEIPT_MISSING)
        return {"status": status, "history": entries}
    use = next((item for item in recorded_uses(state) if item["id"] == subject_id), None)
    ruling = state["versions"][use["revision"] - 1]["decisions"][0].get("filing") if use else None
    status = UNDETERMINED if ruling is None else (
        NOT_REQUIRED if ruling["requirement"] == "not_required" else RECEIPT_MISSING)
    return {"status": status, "history": []}


def require_filing(state: Mapping, subject_id: str) -> None:
    if filing_status(state, subject_id)["status"] not in RESOLVED_FILINGS:
        raise PlatformError(409, "COMPLIANCE_FILING_INCOMPLETE")


def record_filing(state: dict, body: Mapping, *, actor_id: str, at: str, receipt: Mapping | None) -> dict:
    """Append one judgement on one use or case. An earlier judgement or receipt is never replaced."""
    subject_id = str(UUID(body["subject_id"]))
    case = next((item for item in state.get(DEVIATIONS, ()) if item["id"] == subject_id), None)
    if case is not None:
        if case["state"] != "open":
            raise PlatformError(409, "COMPLIANCE_DEVIATION_CLOSED")
        _independent(actor_id, _case_people(state, case))
    else:
        use = find_use(state, {"use_id": subject_id})
        require_independent_of_use(state, use, actor_id)
        if any(item["use_id"] == subject_id for item in state.get(CONFIRMATIONS, ())):
            raise PlatformError(409, "COMPLIANCE_USE_ALREADY_CONFIRMED")
    if body["requirement"] == "not_required" and receipt is not None:
        raise PlatformError(422, "COMPLIANCE_FILING_RECEIPT_NOT_EXPECTED")
    if receipt is not None:
        require_new_evidence(state, receipt)
    state.setdefault(FILINGS, []).append({
        "subject_id": subject_id, "requirement": body["requirement"], "basis": body["basis"],
        "receipt": dict(receipt) if receipt is not None else None, "actor_id": actor_id, "at": at,
    })
    return {"case": case} if case is not None else {"use_id": subject_id}


def record_check(state: dict, use: Mapping, comparison: Comparison, *, actor_id: str, at: str) -> None:
    state.setdefault(CHECKS, []).append({
        "use_id": use["id"], "status": comparison.status, "readback_reference": comparison.reference,
        "actor_id": actor_id, "at": at,
    })


def content_status(state: Mapping, use_id: str) -> str:
    if any(use["id"] == use_id for use in _case_uses(state)):
        return DEVIATED
    # Preserve past captures for audit, but require the latest check to support confirmation.
    latest = next((item for item in reversed(state.get(CHECKS, ())) if item["use_id"] == use_id), None)
    if latest and latest["status"] != MATCHED:
        return UNVERIFIED
    return MATCHED if any(item["use_id"] == use_id for item in state.get(MATCHES, ())) else UNVERIFIED


def activity_complete(use: Mapping) -> bool:
    """A page has no speakers. Something held on site cannot be confirmed without them."""
    return use["channel"] != "event" or use.get("activity") is not None


def confirm_use(state: dict, use: Mapping, *, actor_id: str, at: str, reason: str, evidence: Mapping) -> None:
    if any(item["use_id"] == use["id"] for item in state.get(CONFIRMATIONS, ())):
        raise PlatformError(409, "COMPLIANCE_USE_ALREADY_CONFIRMED")
    if content_status(state, use["id"]) != MATCHED:
        raise PlatformError(409, "COMPLIANCE_USAGE_CONTENT_UNVERIFIED")
    if not declared_period(state["versions"][use["revision"] - 1]):
        raise PlatformError(409, "COMPLIANCE_APPROVAL_UNDECLARED")
    if not activity_complete(use):
        raise PlatformError(409, "COMPLIANCE_ACTIVITY_EVIDENCE_MISSING")
    require_filing(state, use["id"])
    require_new_evidence(state, evidence)
    state.setdefault(CONFIRMATIONS, []).append({
        "use_id": use["id"], "actor_id": actor_id, "at": at, "reason": reason, "evidence": dict(evidence),
    })


def escalate_case(state: Mapping, case: dict, *, actor_id: str, at: str, reason: str) -> None:
    """Hand an unresolved case to UC-21. It stays open here until reliable evidence closes it."""
    if case.get("escalation") is not None:
        raise PlatformError(409, "COMPLIANCE_CASE_ALREADY_ESCALATED")
    unknown = any(target_status(target) == UNKNOWN and target["takedown"]["lookups"] for target in case["targets"])
    if not unknown and filing_status(state, case["id"])["status"] != RECEIPT_MISSING:
        raise PlatformError(409, "COMPLIANCE_ESCALATION_NOT_NEEDED")
    case["escalation"] = {
        "id": str(uuid5(UUID(case["id"]), "incident")), "actor_id": actor_id, "at": at, "reason": reason,
        "incident_ref": None,
    }


def close_case(state: Mapping, case: dict, *, actor_id: str, at: str, reason: str, evidence: Mapping) -> None:
    require_new_evidence(state, evidence)
    case.update(state="closed", closure={
        "actor_id": actor_id, "at": at, "reason": reason, "evidence": dict(evidence),
    })


def matched_uses(state: Mapping) -> list[dict]:
    return [use for use in state["uses"] if content_status(state, use["id"]) == MATCHED]


def recorded_facts(name: str, payload: Mapping, review: Mapping) -> list[dict]:
    """What one kind of command has left in a review, oldest first, for the original receipt."""
    if name in (FILE, CHECK, CONFIRM):
        subject = str(UUID(payload["subject_id" if name == FILE else "use_id"]))
        if name == FILE:
            subjects = [*review["uses"], *review["deviations"]]
            return next((item["filing"]["history"] for item in subjects if item["id"] == subject), [])
        use = next((item for item in review["uses"] if item["id"] == subject), None)
        if use is None:
            return []
        return use["checks"] if name == CHECK else [use["confirmation"]] if use["confirmation"] else []
    case = next((item for item in review["deviations"] if item["id"] == str(UUID(payload["case_id"]))), None)
    if case is None:
        return []
    if name in (CLOSE, ESCALATE):
        fact = case["closure" if name == CLOSE else "escalation"]
        return [fact] if fact else []
    target = next((item for item in case["targets"] if item["id"] == str(UUID(payload["target_id"]))), None)
    takedown = target and target["takedown"]
    if not takedown:
        return []
    if name == RECHECK:
        return takedown["lookups"]
    if name == VERIFY:
        return [takedown["receipt"]] if takedown["receipt"] else []
    return [{key: takedown[key] for key in ("request_id", "requested_by", "requested_at", "reason")}]


def _actions(state: Mapping, uses: list[dict], cases: list[dict], actor_id: str, may) -> list[dict]:
    """The same rules the commands enforce, evaluated for the current reader."""
    found = []

    def offer(name, subject_id, target_id=None):
        found.append({"action": name, "subject_id": subject_id, "target_id": target_id})

    def permitted(check, *args) -> bool:
        try:
            check(*args)
        except PlatformError:
            return False
        return True

    effective = state["effective_revision"]
    for use in uses:
        if use["content_status"] == DEVIATED:
            continue
        if may(CHECK) and use["revision"] == effective and not blocked(state):
            offer(CHECK, use["id"])
        if use["confirmation"] is None and permitted(require_independent_of_use, state, use, actor_id):
            if may(FILE):
                offer(FILE, use["id"])
            if (may(CONFIRM) and use["content_status"] == MATCHED and activity_complete(use)
                    and declared_period(state["versions"][use["revision"] - 1])
                    and use["filing"]["status"] in RESOLVED_FILINGS):
                offer(CONFIRM, use["id"])
    for case in cases:
        if case["state"] != "open":
            continue
        unknown = False
        for target in case["targets"]:
            if target["status"] == PENDING and may(TAKEDOWN):
                offer(TAKEDOWN, case["id"], target["id"])
            if target["status"] == UNKNOWN:
                if may(RECHECK):
                    offer(RECHECK, case["id"], target["id"])
                if target["takedown"]["lookups"]:
                    unknown = True
                    if may(VERIFY) and permitted(require_independent_verifier, state, case, actor_id):
                        offer(VERIFY, case["id"], target["id"])
        if may(FILE) and permitted(require_independent_verifier, state, case, actor_id):
            offer(FILE, case["id"])
        filing = case["filing"]["status"]
        if may(ESCALATE) and case["escalation"] is None and (unknown or filing == RECEIPT_MISSING):
            offer(ESCALATE, case["id"])
        if (may(CLOSE) and filing in RESOLVED_FILINGS and permitted(require_all_stopped, case)
                and permitted(require_independent_reviewer, state, case, actor_id)):
            offer(CLOSE, case["id"])
    return found


def view(state: Mapping, actor_id: str = "", may=lambda _name: False) -> dict:
    """Uses without a retained read-back are unverified, including all earlier records."""
    matches = {item["use_id"]: item for item in state.get(MATCHES, ())}
    confirmations = {item["use_id"]: item for item in state.get(CONFIRMATIONS, ())}
    cases = state.get(DEVIATIONS, ())
    deviated = {case["use"]["id"]: case["id"] for case in cases if case["use"] is not None}
    uses = sorted(({
        **use, "deviation_id": deviated.get(use["id"]), "match": matches.get(use["id"]),
        "content_status": content_status(state, use["id"]), "filing": filing_status(state, use["id"]),
        "checks": [item for item in state.get(CHECKS, ()) if item["use_id"] == use["id"]],
        "confirmation": confirmations.get(use["id"]),
    } for use in recorded_uses(state)), key=lambda use: instant(use["used_at"]))
    deviations = []
    for case in cases:
        targets = [{**target, "status": target_status(target)} for target in case["targets"]]
        deviations.append({
            "kind": DEVIATION, "withdrawal": None, "escalation": None, **case, "targets": targets,
            "filing": filing_status(state, case["id"]), "takedown_summary": {
                status: [target["id"] for target in targets if target["status"] == status]
                for status in (PENDING, STOPPED, UNKNOWN)
            }})
    return {
        "material_id": state["id"], "version": state["version"], "new_use_blocked": blocked(state),
        "uses": uses, "deviations": deviations, "policy_status": dict(POLICY_STATUS),
        "allowed_actions": _actions(state, uses, deviations, actor_id, may),
    }
