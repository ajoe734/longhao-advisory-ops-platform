"""Straight-line recognition by service day for UC-15-B.

The cumulative amount earned up to a day is truncated to the unit its currency is booked in,
and a period's share is the difference between two such amounts. Shares therefore add up to
the billed amount exactly, whatever the order or length of the periods. The unit is a
provisional choice: the accounting rounding rule (BIZ-FIN-01) is not decided.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_DOWN, Decimal
from typing import Any

from .domain import ServiceSchedule, canonical_hash, wire_date
from .repository import StoreState
from .traceability import prepaid_after_refund_hold, prepaid_remaining

ZERO = Decimal("0")
_UNITS = {"TWD": Decimal("1")}  # New Taiwan dollars are booked in whole dollars, other currencies in hundredths.
STRAIGHT_LINE = "service_period_straight_line_v1"

BASIS_MISSING = "contract_basis_missing"
SERVICE_ENDED = "contract_service_ended"
REFUND_HELD = "refund_balance_held"


def earned_until(schedule: ServiceSchedule, day: date) -> Decimal:
    total = (schedule.period_end - schedule.period_start).days
    served = min(max((day - schedule.period_start).days, 0), total)
    if served == total:
        return schedule.untaxed_amount
    return (schedule.untaxed_amount * served / total).quantize(_UNITS.get(schedule.currency, Decimal("0.01")), rounding=ROUND_DOWN)


def recognized_windows(state: StoreState, tenant_id: str) -> dict[str, list[tuple[date, date]]]:
    """Service days already posted per schedule. A row without its own period covers the whole schedule."""
    covered: dict[str, list[tuple[date, date]]] = {}
    for (tenant, _), row in state.revenue_recognitions.items():
        if tenant != tenant_id or row.reverses_id is not None:
            continue
        schedule = state.service_schedules.get((tenant_id, row.schedule_id))
        if schedule is not None:
            covered.setdefault(row.schedule_id, []).append(
                (row.period_start or schedule.period_start, row.period_end or schedule.period_end))
    return covered


def open_windows(start: date, end: date, covered: list[tuple[date, date]]) -> list[tuple[date, date]]:
    remaining: list[tuple[date, date]] = []
    for low, high in sorted(covered):
        if low > start:
            remaining.append((start, min(low, end)))
        start = max(start, high)
        if start >= end:
            break
    if start < end:
        remaining.append((start, end))
    return [(low, high) for low, high in remaining if low < high]


def service_end(state: StoreState, schedule: ServiceSchedule) -> date:
    """The first day without service. A termination counts from its effective date, never from the refund."""
    ended = service_ended_on(state, schedule)
    return min(schedule.period_end, ended) if ended else schedule.period_end


def service_ended_on(state: StoreState, schedule: ServiceSchedule) -> date | None:
    """The confirmed termination of the contract or of this one service, whichever came first."""
    invoice = state.invoices.get((schedule.tenant_id, schedule.invoice_id))
    snapshot = invoice and state.contracts.get((schedule.tenant_id, invoice.contract_id))
    if not snapshot:
        return None
    return min((at.date() for at in (snapshot.terminated_at, snapshot.ended_services.get(schedule.contract_service_id)) if at),
               default=None)


@dataclass(frozen=True)
class Entry:
    schedule_id: str
    period_start: date
    period_end: date
    amount: Decimal

    @property
    def key(self) -> str:
        return f"{self.schedule_id}:{wire_date(self.period_start)}:{wire_date(self.period_end)}"

    def stored(self) -> dict[str, str]:
        return {"schedule_id": self.schedule_id, "period_start": wire_date(self.period_start),
                "period_end": wire_date(self.period_end), "amount": format(self.amount, "f")}

    @classmethod
    def load(cls, row: dict[str, str]) -> Entry:
        return cls(row["schedule_id"], date.fromisoformat(row["period_start"]), date.fromisoformat(row["period_end"]),
                   Decimal(row["amount"]))


@dataclass
class Selection:
    entries: list[Entry] = field(default_factory=list)
    exceptions: list[tuple[str, str]] = field(default_factory=list)  # schedule ID, reason
    deferred: Decimal = ZERO

    @property
    def included(self) -> list[str]:
        return list(dict.fromkeys(entry.schedule_id for entry in self.entries))

    @property
    def total(self) -> Decimal:
        return sum((entry.amount for entry in self.entries), ZERO)

    def manifest(self, run_key: str) -> str:
        return canonical_hash({
            "entries": sorted(entry.key + ":" + str(entry.amount.normalize()) for entry in self.entries),
            "excluded": sorted(self.exceptions), "total": str(self.total.normalize()), "run_key": run_key,
        })


def select(state: StoreState, tenant_id: str, *, period_start: date, period_end: date, policy_version: str,
           cutoff_at: datetime) -> Selection:
    """What one batch may recognize, and what it has to leave out with the reason."""
    result = Selection()
    covered = recognized_windows(state, tenant_id)
    available: dict[str, Decimal | None] = {}
    taken: dict[str, Decimal] = {}
    for (tenant, schedule_id), schedule in state.service_schedules.items():
        if (tenant != tenant_id or schedule.recognition_policy_version != policy_version
                or schedule.period_start >= period_end or schedule.period_end <= period_start
                or schedule.period_start > cutoff_at.date()):
            continue
        invoice = state.invoices.get((tenant_id, schedule.invoice_id))
        if invoice is None or invoice.paid_amount <= 0:
            continue
        low, high = max(schedule.period_start, period_start), min(schedule.period_end, period_end)
        if not open_windows(low, high, covered.get(schedule_id, [])):
            continue
        served = open_windows(low, min(high, service_end(state, schedule)), covered.get(schedule_id, []))
        if not served:
            result.exceptions.append((schedule_id, SERVICE_ENDED))
            continue
        snapshot = state.contracts.get((tenant_id, invoice.contract_id))
        if not (
            snapshot
            and snapshot.accepted
            and snapshot.effective_at
            and snapshot.effective_at <= cutoff_at
            and snapshot.service_starts_at
            and snapshot.service_starts_at.date() <= schedule.period_start
        ):
            # The contract was never confirmed accepted and effective for this service period.
            # Recognizing revenue here would run ahead of the deal itself.
            result.exceptions.append((schedule_id, BASIS_MISSING))
            continue
        entries = [Entry(schedule_id, start, end, earned_until(schedule, end) - earned_until(schedule, start))
                   for start, end in served]
        amount = sum((entry.amount for entry in entries), ZERO)
        if invoice.id not in available:
            available[invoice.id] = prepaid_after_refund_hold(state, invoice)
        balance = available[invoice.id]
        if balance is not None:
            if amount > balance:
                result.exceptions.append((schedule_id, REFUND_HELD))
                continue
            available[invoice.id] = balance - amount
        result.entries += entries
        taken[invoice.id] = taken.get(invoice.id, ZERO) + amount
    for invoice_id, amount in taken.items():
        limited = available[invoice_id]
        result.deferred += limited if limited is not None else max(
            prepaid_remaining(state, state.invoices[(tenant_id, invoice_id)]) - amount, ZERO)
    return result


def exception_rows(state: StoreState, tenant_id: str, exceptions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for item in exceptions:
        schedule = state.service_schedules[(tenant_id, item["schedule_id"])]
        invoice = state.invoices[(tenant_id, schedule.invoice_id)]
        ended = service_ended_on(state, schedule)
        rows.append({**item, "contract_id": invoice.contract_id, "contract_service_id": schedule.contract_service_id,
                     "service_ended_on": wire_date(ended) if ended else None})
    return rows
