"""The synthetic publishing channel. A host with a real read-back supplies its own UsageSourcePort."""
from __future__ import annotations

from datetime import datetime, timezone
from threading import Lock
from typing import Any, Mapping
from uuid import UUID, uuid4

from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform.types import PlatformError

from .handoffs import ActivityExpense, IncidentAcceptance
from .usage_review import Publication, TakedownReceipt, UsageReadback

_TEXT = {"type": "string", "minLength": 1, "maxLength": 160}
_ID = {"type": "string", "format": "uuid", "not": {"const": str(UUID(int=0))}}
_FACT = Draft202012Validator({"oneOf": [{
    "type": "object", "additionalProperties": False,
    "required": ["kind", "material_id", "channel", "placement_ref", "audience", "purpose", "content"],
    "properties": {"kind": {"const": "publication"}, "material_id": _TEXT, "channel": _TEXT, "placement_ref": _TEXT,
                   "audience": _TEXT, "purpose": _TEXT, "content": {"type": "string", "minLength": 1, "maxLength": 12000}},
}, {
    "type": "object", "additionalProperties": False, "required": ["kind", "channel", "placement_ref", "outcome"],
    "properties": {"kind": {"const": "takedown"}, "channel": _TEXT, "placement_ref": _TEXT,
                   "outcome": {"enum": ["stopped", "unknown"]}},
}, {
    "type": "object", "additionalProperties": False,
    "required": ["kind", "material_id", "escalation_id", "incident_id"],
    "properties": {"kind": {"const": "incident_accepted"}, "material_id": _ID,
                   "escalation_id": _ID, "incident_id": _ID},
}, {
    "type": "object", "additionalProperties": False,
    "required": ["kind", "material_id", "use_id", "source_ref", "voucher_id", "allocation_version", "amount_twd_cents"],
    "properties": {"kind": {"const": "activity_expense"}, "material_id": _ID, "use_id": _ID, "source_ref": _TEXT,
                   "voucher_id": _ID, "allocation_version": {"type": "integer", "minimum": 1, "maximum": 2**53 - 1},
                   "amount_twd_cents": {"type": "integer", "minimum": 0, "maximum": 2**53 - 1}},
}]}, format_checker=FormatChecker())


class SyntheticChannel:
    """What test operators declared to be live. Nothing declared means no read-back, not zero use."""

    def __init__(self, tenant_id: UUID):
        self.tenant_id = tenant_id
        self._lock = Lock()
        self._pages: dict[tuple[str, str], dict[str, Publication]] = {}
        self._stops: dict[tuple[str, str], tuple[str, datetime]] = {}
        self._incidents: dict[tuple[UUID, UUID], IncidentAcceptance] = {}
        self._expenses: dict[tuple[UUID, UUID], ActivityExpense] = {}

    def accepted_incident(self, tenant_id: UUID, material_id: UUID, escalation_id: UUID) -> IncidentAcceptance | None:
        with self._lock:
            return self._incidents.get((material_id, escalation_id)) if tenant_id == self.tenant_id else None

    def activity_expense(self, tenant_id: UUID, material_id: UUID, use_id: UUID) -> ActivityExpense | None:
        with self._lock:
            return self._expenses.get((material_id, use_id)) if tenant_id == self.tenant_id else None

    def declare(self, tenant_id: UUID, fact: Any) -> dict[str, str]:
        if tenant_id != self.tenant_id:
            raise PlatformError(403, "AUTHORIZATION_DENIED")
        if next(_FACT.iter_errors(fact), None) is not None:
            raise PlatformError(422, "SYNTHETIC_CHANNEL_FACT_INVALID")
        now = datetime.now(timezone.utc)
        with self._lock:
            if fact["kind"] == "takedown":
                self._stops[fact["channel"], fact["placement_ref"]] = fact["outcome"], now
            elif fact["kind"] == "incident_accepted":
                key = UUID(fact["material_id"]), UUID(fact["escalation_id"])
                accepted = IncidentAcceptance(tenant_id, *key, UUID(fact["incident_id"]), now)
                if self._incidents.setdefault(key, accepted).incident_id != accepted.incident_id:
                    raise PlatformError(409, "SYNTHETIC_INCIDENT_CONFLICT")
            elif fact["kind"] == "activity_expense":
                key = UUID(fact["material_id"]), UUID(fact["use_id"])
                expense = ActivityExpense(tenant_id, *key, fact["source_ref"], UUID(fact["voucher_id"]),
                                          int(fact["allocation_version"]), int(fact["amount_twd_cents"]))
                previous = self._expenses.get(key)
                if previous and previous != expense and (
                        previous.voucher_id != expense.voucher_id or previous.allocation_version >= expense.allocation_version):
                    raise PlatformError(409, "SYNTHETIC_ALLOCATION_CONFLICT")
                self._expenses[key] = expense
            else:
                page = Publication(observed_at=now, **{
                    key: fact[key] for key in ("channel", "placement_ref", "audience", "purpose", "content")})
                self._pages.setdefault((fact["material_id"], fact["placement_ref"]), {})[fact["channel"]] = page
        return {"kind": fact["kind"], "at": now.isoformat().replace("+00:00", "Z")}

    def read_usage(
        self, tenant_id: UUID, material_id: UUID, placement_ref: str, evidence: Mapping[str, Any],
    ) -> UsageReadback | None:
        with self._lock:
            pages = tuple(self._pages.get((str(material_id), placement_ref), {}).values())
        if tenant_id != self.tenant_id or not pages:
            return None
        return UsageReadback(tenant_id, material_id, f"synthetic-channel:{uuid4()}", pages)

    def takedown_result(self, tenant_id: UUID, request: Mapping[str, Any]) -> TakedownReceipt | None:
        with self._lock:
            found = self._stops.get((request["channel"], request["placement_ref"]))
        if tenant_id != self.tenant_id or found is None:
            return None
        outcome, at = found
        return TakedownReceipt(
            tenant_id, UUID(request["request_id"]), request["channel"], request["placement_ref"],
            f"synthetic-channel:{uuid4()}", outcome, at if outcome == "stopped" else None)
