"""UC-15-F month close: what is still open in a period, and which versions are locked.

A period is closed only when a checker approved its control totals and the accounting system
accepted every journal dated in it. Nothing here changes a stored record.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Iterable

from .domain import (
    AccountingExport, ConflictError, Journal, PeriodClose, ReconciliationItem, Refund, RevenueRun, canonical_hash, money_to_api, wire_date,
)
from .repository import StoreState

STATES = {
    "blocked", "revenue_pending", "open_items", "ready_for_export", "export_pending", "approval_pending", "closed",
}
_OPEN_REFUNDS = {"requested", "calculated", "approval_pending", "approved", "submitted", "reconciliation_required", "failed"}


@dataclass(frozen=True)
class OpenLedger:
    """One sub-ledger M14 does not own, reported by its owner. ``None`` items mean the source did not answer."""

    ledger: str
    item_ids: tuple[str, ...] | None


@dataclass
class CloseView:
    period_start: date
    period_end: date
    runs: list[RevenueRun]
    exports: list[AccountingExport]
    journals: list[Journal]
    differences: list[ReconciliationItem]
    ledgers: list[dict[str, Any]]
    blockers: list[str]
    receipts: list[tuple[Journal, str]] = field(default_factory=list)
    state: str = "revenue_pending"
    adjustment_runs: list[RevenueRun] = field(default_factory=list)
    versions: list[PeriodClose] = field(default_factory=list)

    @property
    def key(self) -> str:
        return close_key(self.period_start, self.period_end)

    @property
    def preparers(self) -> set[str]:
        return {row.prepared_by for row in (*self.runs, *self.exports, *self.journals)}

    @property
    def open_ledgers(self) -> list[str]:
        return [row["ledger"] for row in self.ledgers if row["status"] != "clear"]

    @property
    def current(self) -> PeriodClose | None:
        return self.versions[-1] if self.versions else None

    def control(self) -> dict[str, Any]:
        """The figures a checker approves. Exports are left out because they may follow the approval."""
        totals: dict[str, list[Decimal]] = {}
        for journal in self.journals:
            pair = totals.setdefault(journal.currency, [Decimal("0"), Decimal("0")])
            pair[0] += journal.debit_total
            pair[1] += journal.credit_total
        return {
            "period_start": wire_date(self.period_start), "period_end": wire_date(self.period_end),
            "revenue_runs": [{"id": run.id, "state": run.status, "manifest": run.calculation_manifest_sha256}
                             for run in sorted(self.runs, key=lambda run: run.id)],
            "journal_ids": sorted(journal.id for journal in self.journals),
            "totals": [{"currency": currency, "debit": money_to_api(debit, currency), "credit": money_to_api(credit, currency)}
                       for currency, (debit, credit) in sorted(totals.items())],
            "ledgers": self.ledgers,
        }

    @property
    def control_sha256(self) -> str:
        return canonical_hash(self.control())


def close_key(start: date, end: date) -> str:
    return f"{wire_date(start)}:{wire_date(end)}"


def overlaps(start: date, end: date, other_start: date, other_end: date) -> bool:
    return start < other_end and other_start < end


def locked_period(state: StoreState, tenant_id: str, start: date, end: date) -> PeriodClose | None:
    return max((row for (tenant, _), row in state.period_closes.items()
                if tenant == tenant_id and overlaps(start, end, row.period_start, row.period_end)),
               key=lambda row: (row.period_end, row.close_version), default=None)


def open_accounting_date(state: StoreState, tenant_id: str, day: date) -> date:
    """A later event never reaches back into a locked period. It lands on the first open day after it."""
    while (lock := locked_period(state, tenant_id, day, day + timedelta(days=1))) is not None:
        day = lock.period_end
    return day


def superseded(state: StoreState, run: RevenueRun) -> bool:
    """A newer batch for the same period and policy includes everything this unposted one could recognize."""
    return run.status != "posted" and any(
        tenant == run.tenant_id and other.id != run.id and not other.dry_run and other.created_at > run.created_at
        and (other.period_start, other.period_end, other.recognition_policy_version, other.adjusts_close_id)
        == (run.period_start, run.period_end, run.recognition_policy_version, run.adjusts_close_id)
        for (tenant, _), other in state.revenue_runs.items())


def journal_receipt(state: StoreState, journal: Journal) -> str:
    """unexported, pending, accepted or rejected, from the one export that holds this journal."""
    export = state.accounting_exports.get((journal.tenant_id, state.exported_journal_index.get((journal.tenant_id, journal.id), "")))
    if export is None:
        return "unexported"
    if journal.id in export.accepted_journal_ids or export.status == "acknowledged":
        return "accepted"
    if export.status == "failed" or journal.id in export.rejected_journal_ids:
        return "rejected"
    return "pending"


def difference_date(item: ReconciliationItem) -> date:
    return item.business_date or item.created_at.date()


def _ledger(name: str, ids: Iterable[str], owner: str) -> dict[str, Any]:
    found = sorted(ids)
    return {"ledger": name, "status": "open" if found else "clear", "owner_role": owner, "item_ids": found}


def _touches(state: StoreState, refund: Refund, start: date, end: date) -> bool:
    """Requested in this period, or taking back revenue that was recognized in it."""
    if start <= refund.created_at.date() < end:
        return True
    rows = (state.revenue_recognitions.get((refund.tenant_id, item.recognition_id or "")) for item in refund.allocations)
    runs = (state.revenue_runs.get((row.tenant_id, row.run_id)) for row in rows if row)
    return any(run is not None and overlaps(start, end, run.period_start, run.period_end) for run in runs)


def _runs(state: StoreState, tenant_id: str, start: date, end: date) -> list[RevenueRun]:
    return [run for (tenant, _), run in state.revenue_runs.items()
            if tenant == tenant_id and (run.period_start, run.period_end) == (start, end)]


def evaluate(state: StoreState, tenant_id: str, start: date, end: date, *, others: Iterable[OpenLedger] = ()) -> CloseView:
    def dated(day: date | None) -> bool:
        return day is not None and start <= day < end

    # Adjustments are visible for review but never enter the original close controls.
    batches = _runs(state, tenant_id, start, end)
    runs = [run for run in batches if run.adjusts_close_id is None]
    adjustments = [run for run in batches if run.adjusts_close_id is not None]
    exports = [row for (tenant, _), row in state.accounting_exports.items()
               if tenant == tenant_id and (row.period_start, row.period_end) == (start, end)]
    journals = [row for (tenant, _), row in state.journals.items() if tenant == tenant_id and dated(row.accounting_date)]
    differences = [row for (tenant, _), row in state.reconciliation_items.items()
                   if tenant == tenant_id and row.status != "resolved" and dated(difference_date(row))]
    settled = {row.payment_id for (tenant, _), row in state.settlements.items() if tenant == tenant_id}
    live = [run for run in runs if not run.dry_run and not superseded(state, run)]
    missing = {item["schedule_id"] for run in live for item in run.exceptions if item["reason_code"] == "contract_basis_missing"}
    recognized = {row.schedule_id for (tenant, _), row in state.revenue_recognitions.items() if tenant == tenant_id}
    ledgers = [
        _ledger("reconciliation", (row.id for row in differences), "finance_checker"),
        _ledger("unsettled_receipts", (row.id for (tenant, _), row in state.payments.items()
                                       if tenant == tenant_id and row.paid_at and dated(row.paid_at.date()) and row.id not in settled),
                "finance_operator"),
        _ledger("revenue_basis", missing - recognized, "finance_operator"),
        _ledger("refunds", (row.id for (tenant, _), row in state.refunds.items()
                            if tenant == tenant_id and row.status in _OPEN_REFUNDS and _touches(state, row, start, end)), "finance_checker"),
        *({"ledger": row.ledger, "status": "unavailable" if row.item_ids is None else "open" if row.item_ids else "clear",
           "owner_role": "finance_operator", "item_ids": sorted(row.item_ids or ())} for row in others),
    ]

    receipts = [journal_receipt(state, row) for row in journals]
    outcomes = list(zip(journals, receipts))
    unacknowledged = any(
        row.status not in {"acknowledged", "failed"}
        and (not row.journal_ids or any(state.exported_journal_index.get((tenant_id, uid)) == row.id
                                        and uid not in row.accepted_journal_ids | row.rejected_journal_ids for uid in row.journal_ids))
        for row in exports)
    blockers = []
    if differences:
        blockers.append("reconciliation_open")
    if any(row.debit_total != row.credit_total for row in journals):
        blockers.append("journal_unbalanced")
    if any(run.status == "failed" for run in live):
        blockers.append("revenue_run_returned")
    if "rejected" in receipts:
        blockers.append("export_rejected")
    view = CloseView(start, end, runs, exports, journals, differences, ledgers, blockers, outcomes, adjustment_runs=adjustments, versions=sorted(
        (row for (tenant, _), row in state.period_closes.items()
         if tenant == tenant_id and (row.period_start, row.period_end) == (start, end)), key=lambda row: row.close_version))

    if blockers:
        view.state = "blocked"
    elif not live and not exports or any(run.status != "posted" for run in live):
        view.state = "revenue_pending"
    elif unacknowledged or "pending" in receipts:
        view.state = "export_pending"
    elif "unexported" in receipts:
        view.state = "open_items" if view.open_ledgers and view.current is None else "ready_for_export"
    elif view.current is None:
        view.state = "approval_pending"
    else:
        view.state = "closed"
    return view


def periods(state: StoreState, tenant_id: str) -> list[tuple[date, date]]:
    return sorted(
        {(run.period_start, run.period_end) for (tenant, _), run in state.revenue_runs.items() if tenant == tenant_id}
        | {(row.period_start, row.period_end) for (tenant, _), row in state.accounting_exports.items() if tenant == tenant_id})


def require_export_allowed(state: StoreState, tenant_id: str, start: date, end: date) -> None:
    # A rejected export is itself a blocker, and sending it again is how it is cleared.
    blockers = [code for code in evaluate(state, tenant_id, start, end).blockers if code != "export_rejected"]
    if blockers:
        raise ConflictError("this period has unresolved differences: " + ", ".join(blockers), code="period_close_blocked")
