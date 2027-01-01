"""Read models and validation for tracing original amounts in UC-15/16."""
from __future__ import annotations

from decimal import Decimal

from .domain import ConflictError, Invoice, NotFoundError, Payment, RefundAllocation, ValidationError, money_to_api, wire_date, wire_time
from .ports import SettlementLine
from .repository import StoreState

ZERO = Decimal("0")


def confirmed_refunds(state: StoreState, tenant_id: str):
    return (row for (tenant, _), row in state.refunds.items()
            if tenant == tenant_id and row.confirmed_at is not None)


def refunded_on_payment(state: StoreState, payment: Payment) -> Decimal:
    return sum((row.approved_amount or row.requested_amount
                for row in confirmed_refunds(state, payment.tenant_id) if row.original_payment_id == payment.id), ZERO)


def recognition_rows(state: StoreState, tenant_id: str, invoice_id: str):
    for (tenant, _), row in state.revenue_recognitions.items():
        if tenant != tenant_id:
            continue
        schedule = state.service_schedules.get((tenant_id, row.schedule_id))
        if schedule is not None and schedule.invoice_id == invoice_id:
            yield row, schedule


def has_retained_payment(
    state: StoreState, invoice: Invoice, original: Payment, amount: Decimal, allocations: list[RefundAllocation],
    *, confirmed: bool = False,
) -> bool:
    """A full duplicate capture has its own liability, separate from the billed service."""
    tenant = invoice.tenant_id
    if (original.tenant_id != tenant or original.invoice_id != invoice.id or original.customer_id != invoice.customer_id
            or original.currency != invoice.currency or not original.application_id or not original.provider_transaction_id
            or original.paid_at is None or original.amount != invoice.total_amount or amount != original.amount
            or invoice.status != "paid" or invoice.paid_amount < 2 * amount):
        return False

    # The entire duplicate, with the exact net and tax for each billed line, must go
    # back as unearned money. A duplicate must never reverse earned revenue.
    balances = {line.id: (line.untaxed_amount, line.tax_amount) for line in invoice.lines}
    for row in allocations:
        if row.invoice_line_ref not in balances or row.currency != invoice.currency or row.earned_reversal_amount:
            return False
        net, tax = balances[row.invoice_line_ref]
        balances[row.invoice_line_ref] = net - row.unearned_amount, tax - row.tax_adjustment_amount
    if any(net or tax for net, tax in balances.values()):
        return False

    # A later ordinary refund or dispute on the retained payment is accounted for on its
    # own. It must not retroactively turn a settled duplicate into another reversal.
    reserved = {r.original_payment_id for (owner, _), r in state.refunds.items()
                if owner == tenant and r.status != "rejected"} if not confirmed else set()
    return any(
        owner == other.tenant_id == tenant and key == other.id and key != original.id and key not in reserved
        and other.invoice_id == invoice.id and other.customer_id == original.customer_id
        and other.application_id == original.application_id and other.currency == invoice.currency
        and other.amount == amount and (confirmed or other.status == "paid") and other.paid_at is not None
        and other.provider_transaction_id and other.provider_transaction_id != original.provider_transaction_id
        for (owner, key), other in state.payments.items()
    )


def invoice_refunds(state: StoreState, invoice: Invoice):
    """Only refunds consuming the billed service, for both allocations and prepayment holds."""
    for (tenant, _), refund in state.refunds.items():
        if tenant != invoice.tenant_id or refund.status == "rejected":
            continue
        payment = state.payments.get((tenant, refund.original_payment_id))
        if payment is None or payment.invoice_id != invoice.id:
            continue
        if refund.reason_code == "duplicate_charge" and has_retained_payment(
                state, invoice, payment, refund.requested_amount, refund.allocations,
                confirmed=refund.confirmed_at is not None):
            continue
        yield refund


def invoice_allocations(state: StoreState, invoice: Invoice, *, confirmed_only: bool = False):
    for refund in invoice_refunds(state, invoice):
        if not confirmed_only or refund.confirmed_at is not None:
            yield from refund.allocations


def prepaid_remaining(state: StoreState, invoice: Invoice) -> Decimal:
    # Amounts are untaxed for recognition. Apply only unearned reversals to the
    # prepayment bucket; a reversal of earned revenue does not replenish it.
    paid_untaxed = min(invoice.untaxed_amount, max(invoice.paid_amount - invoice.tax_amount, ZERO))
    recognized = sum((row.untaxed_amount for row, _ in recognition_rows(state, invoice.tenant_id, invoice.id)), ZERO)
    unearned = sum((row.unearned_amount for row in invoice_allocations(state, invoice, confirmed_only=True)), ZERO)
    return max(paid_untaxed - recognized - unearned, ZERO)


def prepaid_after_refund_hold(state: StoreState, invoice: Invoice) -> Decimal | None:
    expected = [item.unearned_amount for refund in invoice_refunds(state, invoice)
                if refund.confirmed_at is not None or refund.preview_sha256 is not None
                for item in refund.allocations if item.unearned_amount > 0]
    if not expected:
        return None
    confirmed = sum((row.unearned_amount for row in invoice_allocations(state, invoice, confirmed_only=True)), ZERO)
    return max(prepaid_remaining(state, invoice) + confirmed - sum(expected, ZERO), ZERO)


def validate_refund_allocations(
    state: StoreState, invoice: Invoice, allocations: list[RefundAllocation], *, check_prepaid_split: bool,
) -> None:
    prior = list(invoice_allocations(state, invoice))
    billed_lines = {line.id: line for line in invoice.lines}
    recognized = {row.id: (row, schedule) for row, schedule in recognition_rows(state, invoice.tenant_id, invoice.id)}
    for item in allocations:
        line = billed_lines.get(item.invoice_line_ref)
        if line is None:
            raise ValidationError("invoice_line_ref must reference a line on the original payment invoice",
                                  code="invoice_line_not_on_original_payment", field_name="invoice_line_ref")
        if item.recognition_id is not None:
            source = recognized.get(item.recognition_id)
            if not (source and source[0].commission_eligible and source[0].contract_id == invoice.contract_id
                    and source[1].contract_service_id == line.contract_service_id
                    and source[1].invoice_line_id in {None, line.id} and source[0].currency == item.currency):
                raise ValidationError("recognition_id does not belong to the original invoice line",
                                      code="recognition_not_on_original_payment", field_name="recognition_id")
    combined = [*prior, *allocations]
    for item in allocations:
        line = billed_lines[item.invoice_line_ref]
        related = [row for row in combined if row.invoice_line_ref == line.id]
        unearned = sum((row.unearned_amount for row in related), ZERO)
        tax = sum((row.tax_adjustment_amount for row in related), ZERO)
        if check_prepaid_split:
            earned_for_line = sum((row.untaxed_amount for row, schedule in recognized.values()
                                  if schedule.contract_service_id == line.contract_service_id
                                  and schedule.invoice_line_id in {None, line.id}), ZERO)
            if ((item.unearned_amount > 0 and unearned > max(line.untaxed_amount - earned_for_line, ZERO))
                    or (item.tax_adjustment_amount > 0 and tax > line.tax_amount)):
                raise ConflictError("refund exceeds original invoice line balances", code="refund_allocation_exceeds_source")
        if item.recognition_id is not None:
            reversal = sum((row.earned_reversal_amount for row in combined if row.recognition_id == item.recognition_id), ZERO)
            corrected = sum((row.untaxed_amount for row, _ in recognized.values() if row.reverses_id == item.recognition_id), ZERO)
            if reversal > recognized[item.recognition_id][0].untaxed_amount + corrected:
                raise ConflictError("refund exceeds original recognition balance", code="refund_allocation_exceeds_source")


def settlement_source(record, line: SettlementLine) -> dict:
    return {
        "import_id": record.id, "provider": record.provider, "batch_ref": record.batch_ref,
        "settlement_date": wire_date(record.settlement_date), "statement_asset_id": record.statement_asset_id,
        "statement_sha256": record.statement_sha256, "provider_transaction_ref": line.provider_transaction_ref,
        "bank_line_ref": line.bank_line_ref, "gross": money_to_api(line.gross_amount, line.currency),
        "fee": money_to_api(line.fee_amount, line.currency), "net": money_to_api(line.net_amount, line.currency),
    }


def journal_view(row) -> dict:
    return {
        "id": row.id, "source_id": row.source_id, "source_type": row.source_type,
        "accounting_date": wire_date(row.accounting_date),
        "lines": [{"account_code": line.account_code, "debit": money_to_api(line.debit, row.currency),
                   "credit": money_to_api(line.credit, row.currency)} for line in row.lines],
    }


def payment_trace(state: StoreState, tenant_id: str, payment_id: str) -> dict:
    payment = state.payments.get((tenant_id, payment_id))
    if payment is None:
        raise NotFoundError("original payment was not found")
    invoice = state.invoices.get((tenant_id, payment.invoice_id))
    recognized = list(recognition_rows(state, tenant_id, invoice.id)) if invoice else []
    allocations = [allocation for refund in confirmed_refunds(state, tenant_id)
                   if refund.original_payment_id == payment.id for allocation in refund.allocations]
    return {
        "payment_id": payment.id, "application_id": payment.application_id, "payment_state": payment.status,
        "provider": payment.provider, "provider_transaction_ref": payment.provider_transaction_id,
        "paid_at": wire_time(payment.paid_at) if payment.paid_at else None,
        "payment_evidence_asset_id": payment.capture_evidence_asset_id,
        "original_payment": money_to_api(payment.amount, payment.currency),
        "refunded": money_to_api(refunded_on_payment(state, payment), payment.currency),
        "invoice": invoice.to_api([]) if invoice else None,
        "invoice_number": invoice.invoice_number if invoice else None,
        "settlements": [
            {"id": row.id, "provider_settlement_ref": row.provider_settlement_id,
             "bank_line_ref": row.bank_line_ref, "statement_line": row.source_line,
             "gross": money_to_api(row.gross_amount, row.currency), "fee": money_to_api(row.fee_amount, row.currency),
             "net": money_to_api(row.net_amount, row.currency)}
            for (tenant, _), row in state.settlements.items() if tenant == tenant_id and row.payment_id == payment.id
        ],
        "recognitions": [
            {"recognition_id": row.id, "run_id": row.run_id, "contract_service_id": schedule.contract_service_id,
             "invoice_line_id": schedule.invoice_line_id, "period_start": wire_date(row.period_start or schedule.period_start),
             "period_end": wire_date(row.period_end or schedule.period_end),
             "original_untaxed": money_to_api(row.untaxed_amount, row.currency)}
            for row, schedule in recognized
        ],
        "prepayment_remaining": money_to_api(prepaid_remaining(state, invoice), invoice.currency) if invoice else None,
        "earned_reversed": money_to_api(sum((row.earned_reversal_amount for row in allocations), ZERO), payment.currency),
    }
