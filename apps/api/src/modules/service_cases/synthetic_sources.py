"""Read the original records behind a case from their owning modules in the synthetic world."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from .ports import FakeRefundOutcomes, OwnedFact, PublicationFact, RefundOutcome


class _WorldReader:
    is_fake = True

    def __init__(self, world):
        self._world = world

    def _read(self, tenant_id, module_id, reader):
        if tenant_id != self._world.tenant_id:
            return None
        binding = self._world.modules.get(module_id)
        if binding is None:
            raise OSError(f"{module_id} is unavailable")
        return binding.repository.read(reader)


class SyntheticCaseSources(_WorldReader):
    def publication(self, tenant_id, publication_id, at):
        row = self._read(tenant_id, "M08", lambda state: state.publications.get((tenant_id, publication_id)))
        if row is None:
            return None
        state = {"corrected": "replaced"}.get(row.state, row.state)
        if state == "published" and at >= row.valid_until:
            state = "expired"

        def research(reports):
            version = reports.versions.get((tenant_id, row.report_version_id))
            return version and reports.reports.get((tenant_id, version.report_id))

        report = self._read(tenant_id, "M07", research)
        return PublicationFact(
            row.id, row.report_version_id, state, row.valid_until, row.published_at, report.title if report else None,
            row.withdrawal_reason_code, row.correction_publication_id, report.review_case_id if report else None,
        )

    def contract(self, tenant_id, contract_id):
        row = self._read(tenant_id, "M02", lambda state: state.contracts.get((tenant_id, contract_id)))
        return row and OwnedFact(row.id, row.customer_id, row.status, row.terminated_at)

    def payment(self, tenant_id, payment_id):
        row = self._read(tenant_id, "M14", lambda state: state.payments.get((tenant_id, payment_id)))
        return row and OwnedFact(row.id, row.customer_id, row.status)

    def case_refund(self, tenant_id, case_id):
        def newest(state):
            rows = [row for (tenant, _), row in state.refunds.items() if tenant == tenant_id and row.case_id == case_id]
            return max(rows, key=lambda row: row.created_at, default=None)

        row = self._read(tenant_id, "M14", newest)
        return row and OwnedFact(row.id, row.customer_id, row.status)

    def delivery(self, tenant_id, customer_id, *, delivery_id=None, publication_id=None):
        def newest(state):
            rows = [
                row for (tenant, _), row in state.deliveries.items()
                if tenant == tenant_id and row.customer_id == customer_id
                and (row.id == delivery_id if delivery_id else row.publication_id == publication_id)
            ]
            return max(rows, key=lambda row: row.created_at, default=None)

        row = self._read(tenant_id, "M09", newest)
        return row and OwnedFact(row.id, row.customer_id, row.status)


class SyntheticRefundOutcomes(_WorldReader, FakeRefundOutcomes):
    """M14's own refund record, unless a test has stated another outcome for that refund."""

    def __init__(self, world):
        _WorldReader.__init__(self, world)
        FakeRefundOutcomes.__init__(self)

    def lookup(self, tenant_id, refund_id):
        key = tenant_id, refund_id
        if key in self._statuses or key in self._owners:
            return super().lookup(tenant_id, refund_id)
        row = self._read(tenant_id, "M14", lambda state: state.refunds.get(key))
        return row and RefundOutcome(row.status, (row.case_id, row.customer_id, row.contract_id, row.original_payment_id))


class SyntheticReviewAvailability:
    """Fixture calendar: two synthetic slots each weekday. The real hours and lengths are not set (TBD)."""
    is_fake = True
    TIMES = (time(2), time(6))  # 10:00 and 14:00 in Taipei

    def available(self, tenant_id, case_id, assignee_id, at):
        at = at.astimezone(timezone.utc)
        return at.weekday() < 5 and at.timetz().replace(tzinfo=None) in self.TIMES

    def open_slots(self, tenant_id, case_id, assignee_id, start, until):
        first = start.astimezone(timezone.utc).date()
        slots = (datetime.combine(first + timedelta(days=day), at, timezone.utc) for day in range(15) for at in self.TIMES)
        return tuple(at for at in slots if start < at < until and self.available(tenant_id, case_id, assignee_id, at))
