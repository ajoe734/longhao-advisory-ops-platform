"""Read the local UC-15 and UC-21 projections. Never submit an expense or create an incident."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from longhao_platform.types import PlatformError, utc_now


@dataclass(frozen=True, slots=True)
class IncidentAcceptance:
    tenant_id: UUID
    material_id: UUID
    escalation_id: UUID
    incident_id: UUID
    accepted_at: datetime


@dataclass(frozen=True, slots=True)
class ActivityExpense:
    """A confirmed allocation to this one use, in TWD cents, not the whole voucher."""
    tenant_id: UUID
    material_id: UUID
    use_id: UUID
    source_ref: str
    voucher_id: UUID
    allocation_version: int
    amount_twd_cents: int


class HandoffPort(Protocol):
    def accepted_incident(self, tenant_id: UUID, material_id: UUID, escalation_id: UUID) -> IncidentAcceptance | None: ...
    def activity_expense(self, tenant_id: UUID, material_id: UUID, use_id: UUID) -> ActivityExpense | None: ...


def enrich_review(source: HandoffPort, tenant_id: UUID, review: dict) -> None:
    """Only enrich the fresh GET. Historical command results must remain reproducible."""
    material_id = UUID(review["material_id"])
    try:
        for case in review["deviations"]:
            transfer = case["escalation"]
            if transfer is None:
                continue
            key = tenant_id, material_id, UUID(transfer["id"])
            accepted = source.accepted_incident(*key)
            if accepted is None:
                continue
            if (not isinstance(accepted, IncidentAcceptance)
                    or (accepted.tenant_id, accepted.material_id, accepted.escalation_id) != key
                    or not isinstance(accepted.incident_id, UUID) or not accepted.incident_id.int
                    or not isinstance(accepted.accepted_at, datetime) or accepted.accepted_at.tzinfo is None
                    or not datetime.fromisoformat(transfer["at"]) <= accepted.accepted_at <= utc_now()):
                raise ValueError("invalid incident acceptance")
            # The nested escalation in usage_review.view is shared with the frozen state.
            case["escalation"] = {**transfer, "incident_ref": str(accepted.incident_id)}
        for use in review["uses"]:
            if not use.get("activity"):
                continue
            key = tenant_id, material_id, UUID(use["id"])
            expense = source.activity_expense(*key)
            if expense is None:
                continue
            if (not isinstance(expense, ActivityExpense)
                    or (expense.tenant_id, expense.material_id, expense.use_id) != key
                    or expense.source_ref != use["source_ref"]
                    or not isinstance(expense.voucher_id, UUID) or not expense.voucher_id.int
                    or type(expense.allocation_version) is not int or not 0 < expense.allocation_version <= 2**53 - 1
                    or type(expense.amount_twd_cents) is not int or not 0 <= expense.amount_twd_cents <= 2**53 - 1):
                raise ValueError("invalid activity expense")
            use["expense"] = {
                "voucher_id": str(expense.voucher_id), "allocation_version": expense.allocation_version,
                "amount_twd_cents": expense.amount_twd_cents,
            }
    except (ValueError, TypeError, OSError):
        # A broken or misrouted projection cannot be interpreted as no spending or no incident.
        raise PlatformError(503, "COMPLIANCE_HANDOFF_UNAVAILABLE", retryable=True) from None
