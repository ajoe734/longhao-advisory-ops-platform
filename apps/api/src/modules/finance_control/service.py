from __future__ import annotations

from longhao_platform.event_ordering import is_sequence_gap

from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import cache
import json
from typing import Any, Callable
import re

from longhao_platform.contracts import ROOT, EventCatalog
from longhao_platform.types import PlatformError
from .repository import RenewalInstructionNotice

from .domain import (
    AccountingExport,
    ActorContext,
    ACCOUNTING_ADAPTER,
    COMPLIANCE_REVIEWER,
    COMPLIANCE_SUPERVISOR,
    CONTROL_REMEDIATION_OWNER,
    ConflictError,
    ControlException,
    DependencyUnavailableError,
    DomainError,
    EvidenceExport,
    EvidenceExportManifestEntry,
    FINANCE_CHECKER,
    FINANCE_OPERATOR,
    ForbiddenError,
    IdempotencyReceipt,
    InboxReceipt,
    INTERNAL_AUDITOR,
    Invoice,
    InvoiceLine,
    Journal,
    JournalLine,
    LegalHold,
    ModuleAuditEvent,
    NotFoundError,
    OutboxEvent,
    PAYMENT_ADAPTER,
    Payment,
    PeriodClose,
    PeriodCorrection,
    PreconditionRequiredError,
    ReconciliationItem,
    REFUND_SERVICE,
    Refund,
    RefundAllocation,
    RefundIntent,
    RevenueRecognition,
    RevenueRun,
    SERVICE_AGENT,
    ServiceSchedule,
    Settlement,
    SettlementImport,
    StaleVersionError,
    UnauthorizedError,
    ValidationError,
    canonical_hash,
    money_to_api,
    new_id,
    parse_date,
    parse_money,
    parse_time,
    require_uuid,
    utc_now,
    wire_date,
    wire_time,
)
from . import closing, recognition as recognizing
from .ports import (
    EvidenceAssetPort, ExportFilePort, FakeRecognitionPolicies, LedgerSourcePort, PayerCheckPort, RecognitionPolicyPort,
    RefundDispatchJournal, RefundDispatchRecord, RefundEligibility, RefundEligibilityPort, RefundProviderPort, RefundProviderResult,
    RefundTerms, SettlementStatementPort, TaxMappingPort,
)
from .repository import ContractSnapshot, Repository, StoreState
from .traceability import (
    has_retained_payment, journal_view, payment_trace, prepaid_after_refund_hold, prepaid_remaining, refunded_on_payment, settlement_source,
    validate_refund_allocations,
)


_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_SHA_RE = re.compile(r"^[a-f0-9]{64}$")
_RECOGNITION_POLICY_VERSION = recognizing.STRAIGHT_LINE
_EXPORT_DESTINATION = "generic_erp_v1"
_INVOICE_TYPES = {"service", "prepayment", "adjustment"}
_PAYMENT_METHODS = {"card", "bank_transfer", "approved_wallet"}
_RETURN_ROUTES = {"application_progress", "member_billing"}
_PAYMENT_CALLBACK_STATUS = {"authorized", "paid", "failed", "disputed"}
_PAYMENT_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"pending", "authorized", "paid", "failed"},
    "authorized": {"authorized", "paid", "failed"},
    "paid": {"paid", "disputed"},
    "failed": {"failed"},
    "disputed": {"disputed"},
}
_REFUND_CALLBACK_STATUS = {"confirmed", "failed", "pending"}
_REFUND_EXECUTABLE_CALLBACK_STATUSES = {"submitted", "reconciliation_required"}
# The store knows of no open attempt here. After a restore only the refund journal can confirm that.
_REFUND_UNSENT_STATUSES = {"requested", "calculated", "approval_pending", "approved", "rejected"}
_REFUND_STATES = {"requested", "calculated", "approval_pending", "approved", "submitted", "confirmed", "failed", "reconciliation_required", "accounting_adjusted", "closed", "rejected"}
_RECON_DECISIONS = {"match", "correct_mapping", "accept_timing", "reject", "escalate"}
_RECON_STATES = {"open", "investigating", "resolved", "escalated"}
_EXPORT_ACK_STATUS = {"accepted", "partial", "rejected"}
_EXPORT_STATES = {"prepared", "approved", "exported", "partially_acknowledged", "acknowledged", "failed"}
_REVENUE_RUN_STATES = {"queued", "calculated", "review_pending", "approved", "posted", "failed"}
_CORRECTION_STATES = {"review_pending", "posted", "rejected"}
# Sub-ledgers that belong in a close but have no source connected to this service.
_CLOSE_LEDGERS = ("payables", "commission_payouts", "accruals")
_CONTROL_ACTIONS = {"add_remediation_evidence", "request_closure", "approve_closure", "reject_closure", "reopen"}


_RENEWAL_EVENT = "contract.renewal_instruction_recorded"


@cache
def _event_catalog() -> EventCatalog:
    return EventCatalog.load(ROOT / "events/registry.json")


@dataclass(frozen=True)
class ServiceResponse:
    data: dict[str, Any]
    status: int = 200
    etag: str | None = None
    idempotency_replayed: bool = False


@dataclass
class _Outcome:
    value: dict[str, Any]
    status: int
    aggregate_type: str
    aggregate_id: str | None
    aggregate_version: int | None
    classification: str = "internal"
    error: DomainError | None = None


class _ApprovalSuperseded(Exception):
    """The original payment has a newer decision. Reopen the same refund for review."""


class FinanceControlService:
    """M14 command/query application service for billing, reconciliation,
    revenue recognition, refunds, accounting export and control evidence.

    Every state-changing operation runs inside one repository callback so
    domain state, the module audit trail, outbox events and the idempotency
    receipt commit atomically. External calls (refund provider, settlement
    statement parsing) happen before or outside that transaction boundary so
    no open transaction waits on the network.
    """

    def __init__(
        self,
        repository: Repository,
        refund_provider: RefundProviderPort,
        settlement_statements: SettlementStatementPort,
        evidence: EvidenceAssetPort,
        tax_mappings: TaxMappingPort,
        *,
        export_files: ExportFilePort | None = None,
        recognition_policies: RecognitionPolicyPort | None = None,
        refund_eligibility: RefundEligibilityPort | None = None,
        refund_journal: RefundDispatchJournal | None = None,
        payer_checks: PayerCheckPort | None = None,
        ledger_sources: LedgerSourcePort | None = None,
        clock: Callable[[], datetime] = utc_now,
        environment: str = "test",
    ) -> None:
        if refund_journal is not None:
            resolved_refund_journal = refund_journal
        elif repository.is_fake:
            resolved_refund_journal = getattr(repository, "refund_journal", None) or RefundDispatchJournal(synthetic=True)
        else:
            resolved_refund_journal = RefundDispatchJournal(synthetic=False)
        if environment == "production" and any(
            getattr(adapter, "is_fake", False)
            for adapter in (repository, refund_provider, settlement_statements, evidence, tax_mappings, export_files,
                            recognition_policies, payer_checks, ledger_sources, refund_eligibility, resolved_refund_journal)
        ):
            raise RuntimeError("fake M14 adapters are forbidden in production")
        self.repository = repository
        self.refund_provider = refund_provider
        self.refund_eligibility = refund_eligibility
        self.refund_journal = resolved_refund_journal
        self.settlement_statements = settlement_statements
        self.evidence = evidence
        self.tax_mappings = tax_mappings
        self.export_files = export_files
        # Without a policy source nothing is approved. Only the synthetic composition assumes its own policy is.
        self.recognition_policies = recognition_policies or FakeRecognitionPolicies(
            *([_RECOGNITION_POLICY_VERSION] if repository.is_fake else []))
        self.payer_checks = payer_checks
        self.ledger_sources = ledger_sources
        self._clock = clock

    # ======================================================================
    # UC-M14-A: billing, payments and reconciliation
    # ======================================================================

    def create_invoice(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR})
        self._body(body, {"customer_id", "contract_id", "invoice_date", "due_date", "lines", "invoice_type"}, {"customer_id", "contract_id", "invoice_date", "due_date", "lines", "invoice_type"})
        customer_id = require_uuid(body["customer_id"], "customer_id")
        contract_id = require_uuid(body["contract_id"], "contract_id")
        invoice_date = parse_date(body["invoice_date"], "invoice_date")
        due_date = parse_date(body["due_date"], "due_date")
        if due_date < invoice_date:
            raise ValidationError("due_date must not precede invoice_date", field_name="due_date")
        if body["invoice_type"] not in _INVOICE_TYPES:
            raise ValidationError("invoice_type is not supported", field_name="invoice_type")
        raw_lines = body["lines"]
        if not isinstance(raw_lines, list) or not 1 <= len(raw_lines) <= 100:
            raise ValidationError("lines must contain 1 to 100 items", field_name="lines")
        lines: list[InvoiceLine] = []
        currency: str | None = None
        for index, raw in enumerate(raw_lines):
            field_prefix = f"lines.{index}"
            self._body(
                raw,
                {"contract_service_id", "service_code", "service_period_start", "service_period_end", "quantity", "untaxed_service_amount", "tax_amount", "tax_code", "tax_mapping_version"},
                {"contract_service_id", "service_code", "service_period_start", "service_period_end", "quantity", "untaxed_service_amount", "tax_amount", "tax_code", "tax_mapping_version"},
            )
            contract_service_id = require_uuid(raw["contract_service_id"], f"{field_prefix}.contract_service_id")
            period_start = parse_date(raw["service_period_start"], f"{field_prefix}.service_period_start")
            period_end = parse_date(raw["service_period_end"], f"{field_prefix}.service_period_end")
            if period_end <= period_start:
                raise ValidationError("service_period_end must be after service_period_start", field_name=f"{field_prefix}.service_period_end")
            quantity = raw["quantity"]
            if not isinstance(quantity, int) or quantity < 1:
                raise ValidationError("quantity must be a positive integer", field_name=f"{field_prefix}.quantity")
            untaxed_amount, line_currency = parse_money(raw["untaxed_service_amount"], f"{field_prefix}.untaxed_service_amount")
            tax_amount, tax_currency = parse_money(raw["tax_amount"], f"{field_prefix}.tax_amount")
            if line_currency != tax_currency:
                raise ValidationError("untaxed_service_amount and tax_amount must share a currency", field_name=f"{field_prefix}.tax_amount")
            if currency is None:
                currency = line_currency
            elif currency != line_currency:
                raise ValidationError("all invoice lines must share one currency", field_name=f"{field_prefix}.untaxed_service_amount")
            if untaxed_amount < 0 or tax_amount < 0:
                raise ValidationError("line amounts must not be negative", field_name=field_prefix)
            tax_code = raw["tax_code"]
            tax_mapping_version = raw["tax_mapping_version"]
            if not self.tax_mappings.approved(context.tenant_id, tax_code, tax_mapping_version):
                raise ConflictError(
                    "tax mapping version is not an approved finance configuration; approve it before billing",
                    code="tax_mapping_not_approved",
                )
            lines.append(
                InvoiceLine(
                    id=new_id(),
                    line_no=index + 1,
                    contract_service_id=contract_service_id,
                    service_code=str(raw["service_code"])[:80],
                    service_period_start=period_start,
                    service_period_end=period_end,
                    quantity=quantity,
                    untaxed_amount=untaxed_amount,
                    tax_amount=tax_amount,
                    tax_code=tax_code,
                    tax_mapping_version=tax_mapping_version,
                )
            )
        assert currency is not None
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            snapshot = state.contracts.get((context.tenant_id, contract_id))
            if snapshot and snapshot.terminated_at and now > snapshot.terminated_at:
                raise ConflictError("contract is terminated and cannot be billed further", code="contract_terminated")
            invoice_id = new_id()
            invoice_number = f"INV-{invoice_id[:8].upper()}"
            invoice = Invoice(
                id=invoice_id,
                tenant_id=context.tenant_id,
                customer_id=customer_id,
                contract_id=contract_id,
                invoice_number=invoice_number,
                invoice_date=invoice_date,
                due_date=due_date,
                invoice_type=body["invoice_type"],
                currency=currency,
                lines=lines,
                created_at=now,
                updated_at=now,
            )
            state.invoices[(context.tenant_id, invoice_id)] = invoice
            state.invoice_number_index[(context.tenant_id, invoice_number)] = invoice_id
            for line in lines:
                # The same service and start date can be billed again, e.g. by an adjustment invoice.
                earlier = [
                    row.schedule_version for (tenant, _), row in state.service_schedules.items()
                    if tenant == context.tenant_id and row.contract_service_id == line.contract_service_id
                    and row.period_start == line.service_period_start
                ]
                schedule_id = new_id()
                state.service_schedules[(context.tenant_id, schedule_id)] = ServiceSchedule(
                    id=schedule_id,
                    tenant_id=context.tenant_id,
                    contract_service_id=line.contract_service_id,
                    invoice_id=invoice_id,
                    invoice_line_id=line.id,
                    schedule_version=1 + max(earlier, default=0),
                    period_start=line.service_period_start,
                    period_end=line.service_period_end,
                    untaxed_amount=line.untaxed_amount,
                    currency=currency,
                    recognition_policy_version=_RECOGNITION_POLICY_VERSION,
                    approved_by=context.actor_id,
                    created_at=now,
                )
            return self._invoice_outcome(invoice, context, 201)

        return self._run_command(context, "create_invoice", idempotency_key, body, correlation_id, mutate)

    def create_payment_intent(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR})
        self._body(body, {"application_id", "invoice_id", "amount", "method", "return_route"}, {"application_id", "amount", "method", "return_route"})
        application_id = require_uuid(body["application_id"], "application_id")
        invoice_id = require_uuid(body["invoice_id"], "invoice_id") if body.get("invoice_id") else None
        amount, currency = parse_money(body["amount"], "amount")
        if amount <= 0:
            raise ValidationError("amount must be positive", field_name="amount")
        if body["method"] not in _PAYMENT_METHODS:
            raise ValidationError("method is not supported", field_name="method")
        if body["return_route"] not in _RETURN_ROUTES:
            raise ValidationError("return_route is not supported", field_name="return_route")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        applicant = None if invoice_id else self.repository.for_tenant(context.tenant_id).application_customer(application_id)

        def mutate(state: StoreState) -> _Outcome:
            customer_id: str
            if invoice_id:
                invoice = state.invoices.get((context.tenant_id, invoice_id))
                if invoice is None:
                    raise NotFoundError("invoice was not found")
                # A checkout can expire while the provider still owes us a result.
                for (tenant, _), existing in state.payments.items():
                    if (tenant == context.tenant_id and existing.invoice_id == invoice_id
                            and existing.status in {"pending", "authorized"}):
                        raise ConflictError(f"check unresolved payment {existing.id} before collecting again",
                                            code="invoice_payment_unresolved")
                if invoice.currency != currency:
                    raise ValidationError("amount currency must match the invoice currency", field_name="amount")
                if invoice.status != "issued":
                    raise ConflictError("invoice is not payable", code="invoice_not_payable")
                if amount > invoice.total_amount - invoice.paid_amount:
                    raise ConflictError("amount exceeds the remaining invoice balance",
                                        code="payment_exceeds_invoice_balance", field_name="amount")
                customer_id = invoice.customer_id
            else:
                customer_id = applicant or self._placeholder_customer_id(context.tenant_id, application_id)
            payment_id = new_id()
            provider_ref = new_id()
            payment = Payment(
                id=payment_id,
                tenant_id=context.tenant_id,
                customer_id=customer_id,
                application_id=application_id,
                invoice_id=invoice_id,
                amount=amount,
                currency=currency,
                method=body["method"],
                return_route=body["return_route"],
                provider="synthetic_payment_provider",
                provider_transaction_id=provider_ref,
                checkout_url=f"https://payments.example.invalid/checkout/{provider_ref}",
                expires_at=now.replace(microsecond=0) + timedelta(minutes=30),
                created_at=now,
                updated_at=now,
            )
            state.payments[(context.tenant_id, payment_id)] = payment
            state.payment_provider_index[(context.tenant_id, payment.provider, payment.provider_transaction_id)] = payment_id
            return _Outcome(payment.to_intent_api([]), 201, "payment", payment_id, payment.version)

        return self._run_command(context, "create_payment_intent", idempotency_key, body, correlation_id, mutate)

    def receive_payment_webhook(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {PAYMENT_ADAPTER}, require_service=True)
        self._body(body, {"event_id", "provider_transaction_ref", "payment_intent_id", "status", "amount", "provider_occurred_at", "evidence_asset_id", "payer_ref"}, {"event_id", "provider_transaction_ref", "payment_intent_id", "status", "amount", "provider_occurred_at", "evidence_asset_id"})
        # Sent only when the provider sees that somebody other than the contracting customer paid.
        payer_ref = body.get("payer_ref")
        if payer_ref is not None and (not isinstance(payer_ref, str) or not 1 <= len(payer_ref) <= 160):
            raise ValidationError("payer_ref must be an opaque provider reference", field_name="payer_ref")
        event_id = require_uuid(body["event_id"], "event_id")
        payment_intent_id = require_uuid(body["payment_intent_id"], "payment_intent_id")
        evidence_asset_id = require_uuid(body["evidence_asset_id"], "evidence_asset_id")
        if body["status"] not in _PAYMENT_CALLBACK_STATUS:
            raise ValidationError("status is not supported", field_name="status")
        amount, currency = parse_money(body["amount"], "amount")
        provider_occurred_at = parse_time(body["provider_occurred_at"], "provider_occurred_at")
        if not self.evidence.exists(context.tenant_id, evidence_asset_id):
            raise ValidationError("evidence_asset_id does not exist", code="evidence_not_found", field_name="evidence_asset_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        fingerprint = canonical_hash(body)

        def mutate(state: StoreState) -> _Outcome:
            receipt_key = (context.tenant_id, f"payment:{event_id}")
            previous = state.webhook_receipts.get(receipt_key)
            if previous is not None:
                if previous["payload_sha256"] != fingerprint:
                    receipt = {"receipt_id": new_id(), "event_id": event_id, "status": "quarantined", "received_at": now, "correlation_id": correlation_id}
                    return _Outcome(self._callback_receipt_api(receipt), 202, "payment", previous.get("payment_id"), None)
                receipt = {"receipt_id": new_id(), "event_id": event_id, "status": "duplicate", "received_at": now, "correlation_id": correlation_id}
                return _Outcome(self._callback_receipt_api(receipt), 202, "payment", previous.get("payment_id"), None)

            payment = state.payments.get((context.tenant_id, payment_intent_id))
            if payment is None:
                raise NotFoundError("payment intent was not found")

            incoming_status = body["status"]

            def quarantine() -> _Outcome:
                state.webhook_receipts[receipt_key] = {"payload_sha256": fingerprint, "status": "quarantined", "payment_id": payment.id}
                receipt = {"receipt_id": new_id(), "event_id": event_id, "status": "quarantined", "received_at": now, "correlation_id": correlation_id}
                return _Outcome(self._callback_receipt_api(receipt), 202, "payment", payment.id, payment.version, classification="customer_confidential")

            if incoming_status not in _PAYMENT_ALLOWED_TRANSITIONS.get(payment.status, set()):
                # out-of-order or stale redelivery attempting an invalid/backward status transition
                return quarantine()

            if incoming_status == "paid":
                if payment.amount != amount or payment.currency != currency:
                    item_id = new_id()
                    state.reconciliation_items[(context.tenant_id, item_id)] = ReconciliationItem(
                        id=item_id,
                        tenant_id=context.tenant_id,
                        settlement_id=new_id(),
                        payment_id=payment.id,
                        difference_type="amount_mismatch",
                        expected_amount=payment.amount,
                        actual_amount=amount,
                        currency=currency,
                        business_date=provider_occurred_at.date(),
                        created_at=now,
                        updated_at=now,
                    )
                    return quarantine()
                if payment.status == "paid":
                    # the same business fact redelivered under a new event_id; already applied, not a new credit
                    state.webhook_receipts[receipt_key] = {"payload_sha256": fingerprint, "status": "accepted", "payment_id": payment.id}
                    receipt = {"receipt_id": new_id(), "event_id": event_id, "status": "duplicate", "received_at": now, "correlation_id": correlation_id}
                    return _Outcome(self._callback_receipt_api(receipt), 202, "payment", payment.id, payment.version, classification="customer_confidential")
                held = {"provider_transaction_ref": body["provider_transaction_ref"], "evidence_asset_id": evidence_asset_id,
                        "provider_occurred_at": wire_time(provider_occurred_at), "payer_ref": payer_ref}
                if payer_ref is not None:
                    item_id = new_id()
                    state.reconciliation_items[(context.tenant_id, item_id)] = ReconciliationItem(
                        id=item_id, tenant_id=context.tenant_id, settlement_id=new_id(), payment_id=payment.id,
                        difference_type="third_party_payer", expected_amount=payment.amount, actual_amount=amount, currency=currency,
                        business_date=provider_occurred_at.date(), held_receipt=held, created_at=now, updated_at=now,
                    )
                    return quarantine()
                self._confirm_payment(state, payment, held, context.actor_id, correlation_id, idempotency_key, now)
            elif incoming_status == "failed":
                if payment.status == "failed":
                    # the same business fact redelivered under a new event_id; already
                    # applied, must not bump the version or re-emit finance.payment_failed
                    state.webhook_receipts[receipt_key] = {"payload_sha256": fingerprint, "status": "accepted", "payment_id": payment.id}
                    receipt = {"receipt_id": new_id(), "event_id": event_id, "status": "duplicate", "received_at": now, "correlation_id": correlation_id}
                    return _Outcome(self._callback_receipt_api(receipt), 202, "payment", payment.id, payment.version, classification="customer_confidential")
                payment.version += 1
                payment.updated_at = now
                payment.status = "failed"
                self._emit(
                    state,
                    event_type="finance.payment_failed",
                    tenant_id=context.tenant_id,
                    aggregate_type="payment",
                    aggregate_id=payment.id,
                    aggregate_version=payment.version,
                    correlation_id=correlation_id,
                    idempotency_key=f"{idempotency_key}:payment-failed",
                    classification="customer_confidential",
                    payload={
                        "payment_id": payment.id,
                        "application_id": payment.application_id or self._placeholder_application_id(payment.id),
                        "customer_id": payment.customer_id,
                        "retry_allowed": False,  # No automatic retry policy has been approved.
                        "customer_safe_reason_code": "payment_not_authorized",
                    },
                    now=now,
                )
            else:  # authorized / disputed: idempotent status sync, no dedicated side effects yet
                if payment.status == incoming_status:
                    # the same business fact redelivered under a new event_id; no-op
                    state.webhook_receipts[receipt_key] = {"payload_sha256": fingerprint, "status": "accepted", "payment_id": payment.id}
                    receipt = {"receipt_id": new_id(), "event_id": event_id, "status": "duplicate", "received_at": now, "correlation_id": correlation_id}
                    return _Outcome(self._callback_receipt_api(receipt), 202, "payment", payment.id, payment.version, classification="customer_confidential")
                payment.version += 1
                payment.updated_at = now
                payment.status = incoming_status
            state.webhook_receipts[receipt_key] = {"payload_sha256": fingerprint, "status": "accepted", "payment_id": payment.id}
            receipt = {"receipt_id": new_id(), "event_id": event_id, "status": "accepted", "received_at": now, "correlation_id": correlation_id}
            return _Outcome(self._callback_receipt_api(receipt), 202, "payment", payment.id, payment.version, classification="customer_confidential")

        return self._run_command(context, "receive_payment_webhook", idempotency_key, body, correlation_id, mutate)

    def _confirm_payment(self, state: StoreState, payment: Payment, receipt: dict[str, Any], recorded_by: str, correlation_id: str,
                         idempotency_key: str, now: datetime) -> None:
        paid_at = parse_time(receipt["provider_occurred_at"], "provider_occurred_at")
        payment.version += 1
        payment.updated_at = now
        payment.status = "paid"
        payment.paid_at = paid_at
        payment.capture_evidence_asset_id = receipt["evidence_asset_id"]
        if payment.provider_transaction_id != receipt["provider_transaction_ref"]:
            payment.provider_transaction_id = receipt["provider_transaction_ref"]
            state.payment_provider_index[(payment.tenant_id, payment.provider, payment.provider_transaction_id)] = payment.id
        if payment.invoice_id:
            invoice = state.invoices.get((payment.tenant_id, payment.invoice_id))
            if invoice:
                # A second intent from before the guard may still settle. Keep the
                # entire capture and flag only this payment's excess, once.
                remaining = max(invoice.total_amount - invoice.paid_amount, Decimal("0"))
                if payment.amount > remaining:
                    # create_invoice records the billing operator on each schedule.
                    owner = next((row.approved_by for (tenant, _), row in state.service_schedules.items()
                                  if tenant == payment.tenant_id and row.invoice_id == invoice.id), recorded_by)
                    item_id = new_id()
                    state.reconciliation_items[payment.tenant_id, item_id] = ReconciliationItem(
                        id=item_id, tenant_id=payment.tenant_id, settlement_id=new_id(), payment_id=payment.id,
                        difference_type="duplicate" if remaining == 0 else "amount_mismatch",
                        expected_amount=remaining, actual_amount=payment.amount, currency=payment.currency,
                        business_date=paid_at.date(), owner_id=owner, created_by=recorded_by,
                        created_at=now, updated_at=now,
                    )
                invoice.paid_amount += payment.amount
                invoice.updated_at = now
                if invoice.status == "issued" and invoice.paid_amount >= invoice.total_amount:
                    invoice.status = "paid"
        self._emit(
            state,
            event_type="finance.payment_confirmed",
            tenant_id=payment.tenant_id,
            aggregate_type="payment",
            aggregate_id=payment.id,
            aggregate_version=payment.version,
            correlation_id=correlation_id,
            idempotency_key=f"{idempotency_key}:payment-confirmed",
            classification="customer_confidential",
            payload={
                "payment_id": payment.id,
                "application_id": payment.application_id or self._placeholder_application_id(payment.id),
                "invoice_id": payment.invoice_id,
                "confirmed_at": wire_time(paid_at),
                "evidence_snapshot_id": receipt["evidence_asset_id"],
            },
            now=now,
        )

    def import_settlement(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR})
        self._body(
            body,
            {"provider", "batch_ref", "settlement_date", "statement_asset_id", "statement_sha256", "declared_gross", "declared_fee", "declared_net", "declared_count", "format_version"},
            {"provider", "batch_ref", "settlement_date", "statement_asset_id", "statement_sha256", "declared_gross", "declared_fee", "declared_net", "declared_count", "format_version"},
        )
        provider = str(body["provider"])[:80]
        batch_ref = str(body["batch_ref"])[:160]
        settlement_date = parse_date(body["settlement_date"], "settlement_date")
        statement_asset_id = require_uuid(body["statement_asset_id"], "statement_asset_id")
        statement_sha256 = str(body["statement_sha256"])
        if not _SHA_RE.fullmatch(statement_sha256):
            raise ValidationError("statement_sha256 must be a sha256 hex digest", field_name="statement_sha256")
        declared_gross, currency = parse_money(body["declared_gross"], "declared_gross")
        declared_fee, fee_currency = parse_money(body["declared_fee"], "declared_fee")
        declared_net, net_currency = parse_money(body["declared_net"], "declared_net")
        if currency != fee_currency or currency != net_currency:
            raise ValidationError("settlement control totals must have one currency", field_name="declared_fee")
        declared_count = body["declared_count"]
        if not isinstance(declared_count, int) or declared_count < 0:
            raise ValidationError("declared_count must be a non-negative integer", field_name="declared_count")
        if not self.evidence.exists(context.tenant_id, statement_asset_id):
            raise ValidationError("statement_asset_id does not exist", code="evidence_not_found", field_name="statement_asset_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        lines = self.settlement_statements.parse(context.tenant_id, statement_asset_id, statement_sha256)

        def mutate(state: StoreState) -> _Outcome:
            for (tenant, _), prior in state.settlement_imports.items():
                if (tenant == context.tenant_id and prior.status != "rejected"
                        and (prior.provider, prior.batch_ref, prior.statement_sha256) == (provider, batch_ref, statement_sha256)):
                    # The same file again is the same import, not a set of duplicate receipts.
                    if (prior.declared_gross, prior.declared_fee, prior.declared_net, prior.declared_count, prior.currency) != (
                            declared_gross, declared_fee, declared_net, declared_count, currency):
                        raise ConflictError("this file was already imported with other control totals", code="settlement_import_conflict")
                    return _Outcome(prior.to_api([]), 202, "settlement_import", prior.id, prior.version)
            import_id = new_id()
            record = SettlementImport(
                id=import_id,
                tenant_id=context.tenant_id,
                provider=provider,
                batch_ref=batch_ref,
                settlement_date=settlement_date,
                statement_asset_id=statement_asset_id,
                statement_sha256=statement_sha256,
                declared_gross=declared_gross,
                declared_fee=declared_fee,
                declared_net=declared_net,
                declared_count=declared_count,
                format_version=str(body["format_version"])[:80],
                currency=currency,
                created_at=now,
                updated_at=now,
            )
            raw_total_gross = sum((line.gross_amount for line in lines), Decimal("0"))
            if (
                declared_count != len(lines) or declared_gross != raw_total_gross
                or declared_fee != sum((line.fee_amount for line in lines), Decimal("0"))
                or declared_net != sum((line.net_amount for line in lines), Decimal("0"))
                or any(line.currency != currency or line.gross_amount < 0 or line.fee_amount < 0
                       or line.net_amount < 0 or line.gross_amount != line.fee_amount + line.net_amount for line in lines)
            ):
                record.status = "rejected"
                state.settlement_imports[(context.tenant_id, import_id)] = record
                return _Outcome(record.to_api([]), 202, "settlement_import", import_id, record.version)

            matched = 0
            exceptions = 0
            gross_total = fee_total = net_total = Decimal("0")
            for line in lines:
                source_line = settlement_source(record, line)
                payment_id = state.payment_provider_index.get((context.tenant_id, provider, line.provider_transaction_ref))
                settlement_ref = f"{batch_ref}:{line.provider_transaction_ref}"
                if payment_id is None:
                    exceptions += 1
                    item_id = new_id()
                    state.reconciliation_items[(context.tenant_id, item_id)] = ReconciliationItem(
                        id=item_id,
                        tenant_id=context.tenant_id,
                        settlement_id=new_id(),
                        difference_type="unmatched_settlement",
                        expected_amount=Decimal("0"),
                        actual_amount=line.gross_amount,
                        currency=line.currency,
                        source_line=source_line,
                        business_date=settlement_date,
                        owner_id=context.actor_id,
                        created_by=context.actor_id,
                        created_at=now,
                        updated_at=now,
                    )
                    continue
                if (context.tenant_id, line.provider_transaction_ref) in state.settlement_provider_index:
                    exceptions += 1
                    item_id = new_id()
                    state.reconciliation_items[(context.tenant_id, item_id)] = ReconciliationItem(
                        id=item_id,
                        tenant_id=context.tenant_id,
                        settlement_id=new_id(),
                        payment_id=payment_id,
                        difference_type="duplicate",
                        expected_amount=line.gross_amount,
                        actual_amount=line.gross_amount,
                        currency=line.currency,
                        source_line=source_line,
                        business_date=settlement_date,
                        owner_id=context.actor_id,
                        created_by=context.actor_id,
                        created_at=now,
                        updated_at=now,
                    )
                    continue
                settlement_id = new_id()
                settlement = Settlement(
                    id=settlement_id,
                    tenant_id=context.tenant_id,
                    payment_id=payment_id,
                    provider_settlement_id=settlement_ref,
                    gross_amount=line.gross_amount,
                    fee_amount=line.fee_amount,
                    net_amount=line.net_amount,
                    currency=line.currency,
                    settled_at=now,
                    bank_line_ref=line.bank_line_ref,
                    source_line=source_line,
                    created_at=now,
                    updated_at=now,
                )
                state.settlements[(context.tenant_id, settlement_id)] = settlement
                state.settlement_provider_index[(context.tenant_id, line.provider_transaction_ref)] = settlement_id
                gross_total += line.gross_amount
                fee_total += line.fee_amount
                net_total += line.net_amount
                payment = state.payments[(context.tenant_id, payment_id)]
                if payment.amount != line.gross_amount or payment.currency != line.currency:
                    exceptions += 1
                    item_id = new_id()
                    state.reconciliation_items[(context.tenant_id, item_id)] = ReconciliationItem(
                        id=item_id,
                        tenant_id=context.tenant_id,
                        settlement_id=settlement_id,
                        payment_id=payment_id,
                        difference_type="amount_mismatch",
                        expected_amount=payment.amount,
                        actual_amount=line.gross_amount,
                        currency=line.currency,
                        source_line=source_line,
                        business_date=settlement_date,
                        owner_id=context.actor_id,
                        created_by=context.actor_id,
                        created_at=now,
                        updated_at=now,
                    )
                else:
                    matched += 1

            record.matched_count = matched
            record.exception_count = exceptions
            record.gross, record.fee, record.net = gross_total, fee_total, net_total
            record.status = "exceptions" if exceptions else "matched"
            state.settlement_imports[(context.tenant_id, import_id)] = record
            return _Outcome(record.to_api([]), 202, "settlement_import", import_id, record.version)

        return self._run_command(context, "import_settlement", idempotency_key, body, correlation_id, mutate)

    def list_reconciliation_items(self, context: ActorContext, *, state_filter: str | None = None, cursor: str | None = None, limit: int = 50, as_of: datetime | None = None, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        if state_filter and state_filter not in _RECON_STATES:
            raise ValidationError("state filter is not supported", field_name="state")
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()

        def query(state: StoreState) -> ServiceResponse:
            rows = sorted(
                (
                    item for (tenant, _), item in state.reconciliation_items.items()
                    if tenant == context.tenant_id
                    and item.created_at <= snapshot_at
                    and (not state_filter or item.status == state_filter)
                    and (not cursor or item.id > cursor)
                ),
                key=lambda item: item.id,
            )
            page = rows[: limit]
            self._audit(state, context, "list_reconciliation_items", "reconciliation_item", None, correlation_id, "success", "internal")
            return ServiceResponse(
                {
                    "items": [item.to_api(self._reconciliation_actions(item, context)) for item in page],
                    "next_cursor": page[-1].id if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def get_payment_trace(self, context: ActorContext, payment_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        payment_id = require_uuid(payment_id, "payment_id")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            value = payment_trace(state, context.tenant_id, payment_id)
            self._audit(state, context, "get_payment_trace", "payment", payment_id, correlation_id, "success", "customer_confidential")
            return ServiceResponse(value)

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def get_reconciliation_source(self, context: ActorContext, item_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        item_id = require_uuid(item_id, "item_id")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            item = self._stored_reconciliation(state, context.tenant_id, item_id)
            trace = payment_trace(state, context.tenant_id, item.payment_id) if (context.tenant_id, item.payment_id) in state.payments else None
            self._audit(state, context, "get_reconciliation_source", "reconciliation_item", item_id, correlation_id, "success", "customer_confidential")
            return ServiceResponse({"item": item.to_api(self._reconciliation_actions(item, context)),
                                    "statement_line": item.source_line, "original_payment": trace,
                                    "resolution_evidence_asset_id": item.resolution_evidence_asset_id}, etag=self._etag(item.version))

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def resolve_reconciliation_item(self, context: ActorContext, item_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        item_id = require_uuid(item_id, "item_id")
        self._authorize(context, {FINANCE_CHECKER})
        self._body(body, {"decision", "payment_id", "reason_code", "evidence_asset_id"}, {"decision", "reason_code", "evidence_asset_id"})
        if body["decision"] not in _RECON_DECISIONS:
            raise ValidationError("decision is not supported", field_name="decision")
        evidence_asset_id = require_uuid(body["evidence_asset_id"], "evidence_asset_id")
        payment_id = require_uuid(body["payment_id"], "payment_id") if body.get("payment_id") else None
        if not self.evidence.exists(context.tenant_id, evidence_asset_id):
            raise ValidationError("evidence_asset_id does not exist", code="evidence_not_found", field_name="evidence_asset_id")
        if body["decision"] == "match" and payment_id is None:
            raise ValidationError("match requires payment_id", field_name="payment_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            item = self._stored_reconciliation(state, context.tenant_id, item_id)
            self._cas(item.version, expected_version)
            if item.created_by == context.actor_id:
                raise ForbiddenError("the reviewer must differ from the person who imported the statement",
                                     code="maker_checker_violation")
            if item.status == "resolved":
                raise ConflictError("this difference was already decided; its evidence is kept", code="reconciliation_item_resolved")
            decision = body["decision"]
            if item.difference_type == "third_party_payer":
                self._decide_third_party(state, item, decision, payment_id, context.actor_id, correlation_id, idempotency_key, now)
            elif decision == "match":
                payment = state.payments.get((context.tenant_id, payment_id))
                if payment is None:
                    raise NotFoundError("original payment was not found")
                if payment.paid_at is None or payment.currency != item.currency or payment.amount != item.actual_amount:
                    raise ConflictError("the selected payment does not match the settlement amount and currency",
                                        code="reconciliation_payment_mismatch")
                self._link_reconciled_settlement(state, item, payment, now)
            item.resolution_evidence_asset_id = evidence_asset_id
            item.reason_code = body["reason_code"]
            item.version += 1
            item.updated_at = now
            if decision == "match":
                item.payment_id = payment_id
                item.status = "resolved"
                item.resolved_by = context.actor_id
            elif decision in {"correct_mapping", "accept_timing"}:
                item.status = "resolved"
                item.resolved_by = context.actor_id
            elif decision == "reject":
                item.status = "investigating"
            else:
                item.status = "escalated"
            return _Outcome(item.to_api(self._reconciliation_actions(item, context)), 200, "reconciliation_item", item.id, item.version)

        return self._run_command(context, "resolve_reconciliation_item", idempotency_key, {"item_id": item_id, **body}, correlation_id, mutate)

    def _decide_third_party(self, state: StoreState, item: ReconciliationItem, decision: str, payment_id: str | None,
                            recorded_by: str, correlation_id: str, idempotency_key: str, now: datetime) -> None:
        """The held receipt is booked only after the restricted check cleared the payer. The answer stays neutral."""
        if decision in {"reject", "escalate"}:
            return
        if decision != "match" or payment_id != item.payment_id or item.held_receipt is None:
            raise ConflictError("a third-party receipt can only be matched to its own payment", code="reconciliation_payment_mismatch")
        if self.payer_checks is None:
            raise DependencyUnavailableError("the payer check is not available", code="payer_check_unavailable")
        if not self.payer_checks.cleared(item.tenant_id, item.payment_id):
            raise ConflictError("the payer check has not been completed", code="payer_check_pending")
        payment = state.payments[(item.tenant_id, item.payment_id)]
        if payment.status not in {"pending", "authorized"}:
            raise ConflictError("the payment already has another result", code="reconciliation_payment_mismatch")
        self._confirm_payment(state, payment, item.held_receipt, recorded_by, correlation_id, idempotency_key, now)

    @staticmethod
    def _link_reconciled_settlement(state: StoreState, item: ReconciliationItem, payment: Payment, now: datetime) -> None:
        source = item.source_line
        if source is None:
            # A callback's payment is the source evidence. An equal amount on
            # another payment does not make it the receipt under review.
            if item.payment_id is not None and item.payment_id != payment.id:
                raise ConflictError("a payment difference must stay with its original payment",
                                    code="reconciliation_payment_mismatch")
            return
        tenant = item.tenant_id
        if source["provider"] != payment.provider:
            raise ConflictError("the payment belongs to a different PSP", code="reconciliation_payment_mismatch")
        provider_key = (tenant, source["provider_transaction_ref"])
        existing_id = state.settlement_provider_index.get(provider_key)
        if existing_id is not None:
            settlement = state.settlements[(tenant, existing_id)]
            if settlement.id != item.settlement_id or settlement.payment_id != payment.id:
                raise ConflictError("the PSP transaction already links to a settlement",
                                    code="reconciliation_settlement_already_linked")
            return
        if any(row.payment_id == payment.id for (owner, _), row in state.settlements.items() if owner == tenant):
            raise ConflictError("the payment already links to a settlement", code="reconciliation_payment_already_linked")
        state.settlements[(tenant, item.settlement_id)] = Settlement(
            id=item.settlement_id, tenant_id=tenant, payment_id=payment.id,
            provider_settlement_id=f"{source['batch_ref']}:{source['provider_transaction_ref']}",
            gross_amount=item.actual_amount, fee_amount=Decimal(source["fee"]["amount"]),
            net_amount=Decimal(source["net"]["amount"]), currency=item.currency, settled_at=now,
            bank_line_ref=source["bank_line_ref"], source_line=source, created_at=now, updated_at=now,
        )
        state.settlement_provider_index[provider_key] = item.settlement_id

    # ======================================================================
    # UC-M14-B: revenue recognition
    # ======================================================================

    @staticmethod
    def _revenue_currency(
        state: StoreState, tenant_id: str, schedule_ids: list[str], *, expected: str | None = None,
    ) -> str:
        currencies = {state.service_schedules[(tenant_id, sid)].currency for sid in schedule_ids}
        if expected is not None:
            currencies.add(expected)
        if len(currencies) > 1:
            raise ConflictError(
                "A revenue run requires one currency. Check the service periods and submit separate batches.",
                code="revenue_run_mixed_currency",
            )
        # Preserve the existing denomination for an empty selection.
        return next(iter(currencies), "TWD")

    def run_revenue_recognition(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR})
        self._body(body, {"period_start", "period_end", "recognition_policy_version", "cutoff_at", "dry_run", "adjustment"}, {"period_start", "period_end", "recognition_policy_version", "cutoff_at", "dry_run"})
        period_start = parse_date(body["period_start"], "period_start")
        period_end = parse_date(body["period_end"], "period_end")
        if period_end <= period_start:
            raise ValidationError("period_end must be after period_start", field_name="period_end")
        cutoff_at = parse_time(body["cutoff_at"], "cutoff_at")
        dry_run = body["dry_run"]
        if not isinstance(dry_run, bool):
            raise ValidationError("dry_run must be a boolean", field_name="dry_run")
        policy_version = str(body["recognition_policy_version"])[:80]
        if policy_version != _RECOGNITION_POLICY_VERSION or not (dry_run or self.recognition_policies.approved(
                context.tenant_id, policy_version)):
            # A trial of the known method may be kept, but nothing is prepared for posting without an approved policy.
            raise ConflictError("this recognition policy has no approved version; ask the accounting owner to approve it first",
                                code="recognition_policy_not_approved")
        adjustment = body.get("adjustment")
        if adjustment is not None:
            self._body(adjustment, {"reason_code", "evidence_asset_id"}, {"reason_code", "evidence_asset_id"})
            evidence_id = require_uuid(adjustment["evidence_asset_id"], "adjustment.evidence_asset_id")
            if not self.evidence.exists(context.tenant_id, evidence_id):
                raise ValidationError("evidence_asset_id does not exist", code="evidence_not_found", field_name="adjustment.evidence_asset_id")
            adjustment = {"reason_code": str(adjustment["reason_code"])[:80], "evidence_asset_id": evidence_id}
        base_key = {"period_start": wire_date(period_start), "period_end": wire_date(period_end), "policy": policy_version, "cutoff_at": wire_time(cutoff_at), "dry_run": dry_run,
                    **({"adjustment": adjustment} if adjustment else {})}
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            lock = closing.locked_period(state, context.tenant_id, period_start, period_end)
            if lock is not None and adjustment is None and not dry_run:
                raise ConflictError("this period is closed; raise a correction of the original period instead", code="period_closed")
            if adjustment is not None and lock is None:
                raise ConflictError("this period is still open; recognize it without a correction", code="period_not_closed")

            def calculate() -> recognizing.Selection:
                return recognizing.select(state, context.tenant_id, period_start=period_start, period_end=period_end,
                                          policy_version=policy_version, cutoff_at=cutoff_at)

            run_key, attempt, prior = canonical_hash(base_key), 0, None
            while (existing_id := state.revenue_run_key_index.get((context.tenant_id, run_key))) is not None:
                prior, attempt = state.revenue_runs[(context.tenant_id, existing_id)], attempt + 1
                run_key = canonical_hash({**base_key, "attempt": attempt})
            selection = None
            if prior is not None:
                if prior.status not in {"failed", "posted"} and prior.exceptions:
                    # New evidence for something this batch left out means the batch is calculated again.
                    selection = calculate()
                    freed = {item["schedule_id"] for item in prior.exceptions} & set(selection.included)
                    selection = selection if freed else None
                if prior.status != "failed" and selection is None:
                    self._revenue_currency(state, context.tenant_id, prior.included_schedule_ids, expected=prior.currency)
                    return _Outcome(prior.to_api(self._revenue_run_actions(prior, context)), 202, "revenue_run", prior.id, prior.version)

            selection = selection or calculate()
            currency = self._revenue_currency(state, context.tenant_id, selection.included)
            run_id = new_id()
            run = RevenueRun(
                id=run_id,
                tenant_id=context.tenant_id,
                run_key=run_key,
                period_start=period_start,
                period_end=period_end,
                recognition_policy_version=policy_version,
                cutoff_at=cutoff_at,
                dry_run=dry_run,
                prepared_by=context.actor_id,
                currency=currency,
                status="calculated" if dry_run or not (selection.entries or selection.exceptions) else "review_pending",
                recognized_untaxed_total=selection.total,
                deferred_remaining=selection.deferred,
                entry_count=len(selection.included),
                exception_count=len(selection.exceptions),
                calculation_manifest_sha256=selection.manifest(run_key),
                included_schedule_ids=selection.included,
                exception_schedule_ids=[schedule_id for schedule_id, _ in selection.exceptions],
                entries=[entry.stored() for entry in selection.entries],
                exceptions=[{"schedule_id": schedule_id, "reason_code": reason} for schedule_id, reason in selection.exceptions],
                adjusts_close_id=lock.id if lock and adjustment else None,
                adjustment_reason_code=adjustment and adjustment["reason_code"],
                adjustment_evidence_id=adjustment and adjustment["evidence_asset_id"],
                created_at=now,
                updated_at=now,
            )
            state.revenue_runs[(context.tenant_id, run_id)] = run
            state.revenue_run_key_index[(context.tenant_id, run_key)] = run_id
            return _Outcome(run.to_api(self._revenue_run_actions(run, context)), 202, "revenue_run", run_id, run.version)

        return self._run_command(context, "run_revenue_recognition", idempotency_key, body, correlation_id, mutate)

    def list_revenue_runs(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        period_start: date | None = None,
        period_end: date | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        self._validate_finance_list_filters(state_filter, _REVENUE_RUN_STATES, period_start, period_end, limit)
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()

        def query(state: StoreState) -> ServiceResponse:
            rows = sorted(
                (
                    run for (tenant, _), run in state.revenue_runs.items()
                    if tenant == context.tenant_id
                    and run.created_at <= snapshot_at
                    and (state_filter is None or run.status == state_filter)
                    and self._period_overlaps(run.period_start, run.period_end, period_start, period_end)
                    and (cursor is None or run.id > cursor)
                ),
                key=lambda run: run.id,
            )
            page = rows[:limit]
            self._audit(state, context, "list_revenue_runs", "revenue_run", None, correlation_id, "success", "internal")
            return ServiceResponse(
                {
                    "items": [run.to_api(self._revenue_run_actions(run, context)) for run in page],
                    "next_cursor": page[-1].id if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def _run_detail(self, state: StoreState, run: RevenueRun, context: ActorContext) -> dict[str, Any]:
        """One batch with the original receipt, period and amount behind every line it recognizes."""
        lines = []
        for entry in run.entries:
            schedule = state.service_schedules[(run.tenant_id, entry["schedule_id"])]
            invoice = state.invoices[(run.tenant_id, schedule.invoice_id)]
            ended = recognizing.service_ended_on(state, schedule)
            lines.append({
                "schedule_id": schedule.id, "contract_id": invoice.contract_id, "contract_service_id": schedule.contract_service_id,
                "invoice_id": invoice.id, "service_period_start": wire_date(schedule.period_start),
                "service_period_end": wire_date(schedule.period_end), "service_ended_on": wire_date(ended) if ended else None,
                "recognized_from": entry["period_start"], "recognized_to": entry["period_end"],
                "billed_untaxed": money_to_api(schedule.untaxed_amount, schedule.currency),
                "amount": money_to_api(Decimal(entry["amount"]), schedule.currency),
                "collected": money_to_api(invoice.paid_amount, invoice.currency),
                "prepayment_remaining": money_to_api(prepaid_remaining(state, invoice), invoice.currency),
            })
        return {**run.to_api(self._revenue_run_actions(run, context)), "entries": lines,
                "exceptions": recognizing.exception_rows(state, run.tenant_id, run.exceptions),
                "superseded": closing.superseded(state, run)}

    def get_revenue_run(self, context: ActorContext, run_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        run_id = require_uuid(run_id, "run_id")
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            run = self._stored_revenue_run(state, context.tenant_id, run_id)
            self._audit(state, context, "get_revenue_run", "revenue_run", run.id, correlation_id, "success", "internal")
            return ServiceResponse(self._run_detail(state, run, context), etag=self._etag(run.version))

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def approve_revenue_run(self, context: ActorContext, run_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        run_id = require_uuid(run_id, "run_id")
        self._authorize(context, {FINANCE_CHECKER})
        self._body(body, {"decision", "calculation_manifest_sha256", "reason_code", "review_evidence_id", "accounting_date"}, {"decision", "calculation_manifest_sha256", "reason_code", "review_evidence_id"})
        if body["decision"] not in {"approve", "reject"}:
            raise ValidationError("decision is not supported", field_name="decision")
        review_evidence_id = require_uuid(body["review_evidence_id"], "review_evidence_id")
        accounting_date = parse_date(body["accounting_date"], "accounting_date") if body.get("accounting_date") else None
        if not self.evidence.exists(context.tenant_id, review_evidence_id):
            raise ValidationError("review_evidence_id does not exist", code="evidence_not_found", field_name="review_evidence_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            run = self._stored_revenue_run(state, context.tenant_id, run_id)
            self._cas(run.version, expected_version)
            if run.prepared_by == context.actor_id:
                raise ForbiddenError("the approver must differ from the preparer", code="maker_checker_violation")
            if run.dry_run:
                raise ConflictError("a dry-run revenue run cannot be approved", code="dry_run_cannot_be_approved")
            if run.status not in {"calculated", "review_pending"}:
                raise ConflictError("revenue run is not awaiting approval", code="revenue_run_not_pending")
            run.version += 1
            run.updated_at = now
            if body["decision"] == "reject":
                run.status = "failed"
                return _Outcome(run.to_api(self._revenue_run_actions(run, context)), 200, "revenue_run", run.id, run.version)
            if body["calculation_manifest_sha256"] != run.calculation_manifest_sha256:
                raise ConflictError("calculation manifest no longer matches the run", code="calculation_manifest_mismatch")
            if run.exceptions and not run.entries:
                raise ConflictError("revenue run has unresolved exceptions", code="run_has_unresolved_exceptions")
            if closing.superseded(state, run):
                raise ConflictError("a newer calculation replaced this batch", code="revenue_run_superseded")
            if not self.recognition_policies.approved(context.tenant_id, run.recognition_policy_version):
                raise ConflictError("this recognition policy has no approved version", code="recognition_policy_not_approved")
            run.accounting_date = self._run_accounting_date(state, run, accounting_date)
            self._revenue_currency(state, context.tenant_id, run.included_schedule_ids, expected=run.currency)
            lines: list[JournalLine] = []
            recognitions: list[RevenueRecognition] = []
            fresh_prepayment: dict[str, Decimal | None] = {}
            covered = recognizing.recognized_windows(state, context.tenant_id)
            for entry in map(recognizing.Entry.load, run.entries):
                schedule_id = entry.schedule_id
                window = [(entry.period_start, entry.period_end)]
                if recognizing.open_windows(entry.period_start, entry.period_end, covered.get(schedule_id, [])) != window:
                    raise ConflictError("a schedule was already recognized by another run", code="schedule_already_recognized")
                schedule = state.service_schedules[(context.tenant_id, schedule_id)]
                if entry.period_end > recognizing.service_end(state, schedule):
                    raise ConflictError("the service ended before this batch was approved; calculate it again", code="revenue_run_basis_changed")
                invoice = state.invoices[(context.tenant_id, schedule.invoice_id)]
                if invoice.id not in fresh_prepayment:
                    fresh_prepayment[invoice.id] = prepaid_after_refund_hold(state, invoice)
                current_balance = fresh_prepayment[invoice.id]
                if current_balance is not None:
                    if entry.amount > current_balance:
                        raise ConflictError("refund changed the available deferred balance", code="revenue_refund_balance_stale")
                    fresh_prepayment[invoice.id] = current_balance - entry.amount
                recognition_id = new_id()
                recognitions.append(
                    RevenueRecognition(
                        id=recognition_id,
                        tenant_id=context.tenant_id,
                        run_id=run.id,
                        schedule_id=schedule_id,
                        recognition_key=entry.key,
                        recognized_at=now,
                        untaxed_amount=entry.amount,
                        currency=schedule.currency,
                        confirmed_by=context.actor_id,
                        policy_version=run.recognition_policy_version,
                        contract_id=invoice.contract_id,
                        contract_service_id=schedule.contract_service_id,
                        period_start=entry.period_start,
                        period_end=entry.period_end,
                    )
                )
            if run.recognized_untaxed_total > 0:
                lines.append(JournalLine(1, "deferred_revenue_liability", run.recognized_untaxed_total, Decimal("0")))
                lines.append(JournalLine(2, "service_revenue", Decimal("0"), run.recognized_untaxed_total))
            journal_ids: list[str] = []
            if lines:
                journal = self._post_journal(
                    state,
                    source_type="revenue",
                    source_id=run.id,
                    lines=lines,
                    prepared_by=run.prepared_by,
                    approved_by=context.actor_id,
                    accounting_date=run.accounting_date,
                    currency=run.currency,
                    now=now,
                )
                journal_ids.append(journal.id)
            for recognition in recognitions:
                state.revenue_recognitions[(context.tenant_id, recognition.id)] = recognition
                state.recognition_key_index[(context.tenant_id, recognition.recognition_key)] = recognition.id
                self._emit(
                    state,
                    event_type="finance.revenue_recognized",
                    tenant_id=context.tenant_id,
                    aggregate_type="revenue_recognition",
                    aggregate_id=recognition.id,
                    aggregate_version=1,
                    correlation_id=correlation_id,
                    idempotency_key=f"{idempotency_key}:{recognition.id}",
                    classification="internal",
                    payload={
                        "recognition_id": recognition.id,
                        "contract_id": recognition.contract_id,
                        "contract_service_id": recognition.contract_service_id,
                        "policy_version": recognition.policy_version,
                        "service_period_start": wire_date(recognition.period_start),
                        "service_period_end": wire_date(recognition.period_end),
                        "posted_journal_id": journal_ids[0] if journal_ids else recognition.id,
                    },
                    now=now,
                )
            run.status = "posted"
            run.approved_by = context.actor_id
            run.approved_at = now
            run.posted_at = now
            run.journal_ids = journal_ids
            if run.adjusts_close_id:
                self._append_close_version(state, context, state.period_closes[(context.tenant_id, run.adjusts_close_id)], {
                    "type": "revenue_run", "id": run.id, "journal_id": journal_ids[0] if journal_ids else None,
                    "accounting_date": wire_date(run.accounting_date), "amount": money_to_api(run.recognized_untaxed_total, run.currency),
                }, str(body["reason_code"])[:80], review_evidence_id, now)
            return _Outcome(run.to_api(self._revenue_run_actions(run, context)), 200, "revenue_run", run.id, run.version, classification="internal")

        return self._run_command(context, "approve_revenue_run", idempotency_key, {"run_id": run_id, **body}, correlation_id, mutate)

    @staticmethod
    def _run_accounting_date(state: StoreState, run: RevenueRun, chosen: date | None) -> date:
        if run.adjusts_close_id is None:
            if closing.locked_period(state, run.tenant_id, run.period_start, run.period_end):
                raise ConflictError("this period is closed; raise a correction of the original period instead", code="period_closed")
            if chosen is not None:
                raise ValidationError("accounting_date is only for a correction of a closed period", field_name="accounting_date")
            return run.period_end - timedelta(days=1)
        return FinanceControlService._adjustment_date(state, run.tenant_id, chosen, run.period_end)

    @staticmethod
    def _adjustment_date(state: StoreState, tenant_id: str, chosen: date | None, after: date) -> date:
        """The reviewer picks the open period that carries a correction. The closed period is never reopened."""
        if chosen is None:
            raise ValidationError("choose the accounting date that carries this correction", field_name="accounting_date")
        if chosen < after:
            raise ValidationError("a correction is dated after the period it corrects", field_name="accounting_date")
        if closing.locked_period(state, tenant_id, chosen, chosen + timedelta(days=1)):
            raise ConflictError("the chosen accounting period is closed", code="period_closed")
        return chosen

    # ======================================================================
    # UC-M14-C: refunds and accounting integration
    # ======================================================================

    def request_refund(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str,
                       correlation_id: str | None = None, intent_digest: str | None = None,
                       wire_body: bytes | None = None) -> ServiceResponse:
        return self._refund_request(context, body, idempotency_key=idempotency_key, correlation_id=correlation_id,
                                    preview=False, intent_digest=intent_digest, wire_body=wire_body)

    def preview_refund(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str,
                       correlation_id: str | None = None, intent_key: str | None = None) -> ServiceResponse:
        return self._refund_request(context, body, idempotency_key=idempotency_key, correlation_id=correlation_id,
                                    preview=True, intent_key=intent_key)

    def _intent_maker(self, context: ActorContext) -> None:
        self._authorize(context, {FINANCE_OPERATOR})
        if context.principal_type != "staff":
            raise ForbiddenError("a refund maker is required")

    @staticmethod
    def _original_intent(state: StoreState, context: ActorContext, payment_id: str, key: str, digest: str) -> RefundIntent:
        intent = state.refund_intents.get((context.tenant_id, key))
        if (not intent or intent.tenant_id != context.tenant_id or intent.actor_id != context.actor_id
                or intent.payment_id != payment_id or intent.key != key or intent.digest != digest
                or (context.tenant_id, payment_id) not in state.payments):
            raise NotFoundError("refund intent unavailable")
        return intent

    @staticmethod
    def _matches_refund(intent: RefundIntent, command: dict[str, Any], refund: Refund, receipt: IdempotencyReceipt) -> bool:
        # Approval changes the version, status and permitted actions. Compare
        # only the original maker's immutable terms against the 201 snapshot.
        original = receipt.response_value
        current = refund.to_api([])
        fields = ("id", "tenant_id", "prepared_by", "original_payment_id", "customer_id",
                  "contract_id", "requested_amount", "allocations")
        return (
            isinstance(original, dict) and all(original.get(field) == current[field] for field in fields)
            and refund.tenant_id == intent.tenant_id and refund.prepared_by == intent.actor_id
            and refund.idempotency_key == intent.key and refund.original_payment_id == intent.payment_id
            and refund.preview_sha256 == command["preview_sha256"]
            and (refund.requested_amount, refund.currency) == parse_money(command["requested_amount"], "requested_amount")
            and refund.customer_id == require_uuid(command["customer_id"], "customer_id")
            and refund.contract_id == require_uuid(command["contract_id"], "contract_id")
            and refund.customer_request_evidence_id == require_uuid(command["customer_request_evidence_id"], "customer_request_evidence_id")
            and refund.reason_code == command["reason_code"]
            and refund.calculation_policy_version == command["calculation_policy_version"]
        )

    def get_refund_intent(self, context: ActorContext, payment_id: str, *, key: str, digest: str,
                          correlation_id: str | None = None) -> ServiceResponse:
        """Check the maker's reservation and command receipt, never a provider receipt."""
        correlation_id = self._correlation(correlation_id)
        tenant = context.tenant_id

        def query(state: StoreState) -> ServiceResponse:
            self._intent_maker(context)
            if not _KEY_RE.fullmatch(key) or not _SHA_RE.fullmatch(digest):
                raise ValidationError("refund intent key and SHA-256 required")
            intent = self._original_intent(state, context, require_uuid(payment_id, "payment_id"), key, digest)
            command = json.loads(intent.body)
            receipt = state.idempotency.get((tenant, context.actor_id, "request_refund", key))
            refund_id = state.refund_idempotency_index.get((tenant, key))
            result = {
                "scope": RefundIntent.scope(context, intent.payment_id), "key": key, "sha256": digest,
                "original_payment_id": intent.payment_id, "preview_sha256": command["preview_sha256"],
                "requested_amount": command["requested_amount"], "status": "unknown",
            }
            # A missing receipt alone can never grant a retry. Only an unconsumed
            # reservation, checked under the command lock, permits its exact bytes.
            if intent.status == "prepared" and receipt is None and refund_id is None:
                result.update(status="retry_allowed", body=intent.body)
            elif (receipt and receipt.tenant_id == tenant and receipt.actor_id == context.actor_id
                  and receipt.operation == "request_refund" and receipt.key == key
                  and receipt.request_sha256 == canonical_hash(command)):
                if intent.status == "returned" and receipt.error and refund_id is None:
                    result.update(status="returned", code=receipt.error.code)
                elif intent.status == "accepted" and refund_id and receipt.response_status == 201 and not receipt.error:
                    refund = state.refunds.get((tenant, refund_id))
                    if refund and refund.id == refund_id and self._matches_refund(intent, command, refund, receipt):
                        result.update(status="accepted", refund=refund.to_api(self._refund_actions(refund, context)))
            self._audit(state, context, "get_refund_intent", "payment", intent.payment_id, correlation_id,
                        "success", "customer_confidential")
            return ServiceResponse(result)

        try:
            return self.repository.for_tenant(context.tenant_id).atomic(query)
        except DomainError as exc:
            self._audit_failure(context, "get_refund_intent", correlation_id, exc.code)
            raise

    def _refund_request(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str,
                        correlation_id: str | None, preview: bool, intent_key: str | None = None,
                        intent_digest: str | None = None, wire_body: bytes | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR, SERVICE_AGENT})
        if intent_key is not None or intent_digest is not None:
            self._intent_maker(context)
        self._body(
            body,
            {"customer_id", "contract_id", "original_payment_id", "case_id", "reason_code", "requested_amount", "allocations", "calculation_policy_version", "customer_request_evidence_id", "preview_sha256"},
            {"customer_id", "contract_id", "original_payment_id", "reason_code", "requested_amount", "allocations", "calculation_policy_version", "customer_request_evidence_id"},
        )
        if intent_key is not None:
            if not _KEY_RE.fullmatch(intent_key) or "preview_sha256" in body:
                raise ValidationError("a new refund intent requires a valid key and draft")
            for field in ("reason_code", "calculation_policy_version"):
                if not isinstance(body[field], str) or not 1 <= len(body[field]) <= 80:
                    raise ValidationError("a refund intent requires the complete value", field_name=field)
        customer_id = require_uuid(body["customer_id"], "customer_id")
        contract_id = require_uuid(body["contract_id"], "contract_id")
        original_payment_id = require_uuid(body["original_payment_id"], "original_payment_id")
        case_id = require_uuid(body["case_id"], "case_id") if body.get("case_id") else None
        requested_amount, currency = parse_money(body["requested_amount"], "requested_amount")
        if requested_amount <= 0:
            raise ValidationError("requested_amount must be positive", field_name="requested_amount")
        customer_request_evidence_id = require_uuid(body["customer_request_evidence_id"], "customer_request_evidence_id")
        if not self.evidence.exists(context.tenant_id, customer_request_evidence_id):
            raise ValidationError("customer_request_evidence_id does not exist", code="evidence_not_found", field_name="customer_request_evidence_id")
        raw_allocations = body["allocations"]
        if not isinstance(raw_allocations, list) or not 1 <= len(raw_allocations) <= 100:
            raise ValidationError("allocations must contain 1 to 100 items", field_name="allocations")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            payment = state.payments.get((context.tenant_id, original_payment_id))
            if payment is None:
                raise NotFoundError("original payment was not found")
            if payment.status not in {"paid", "refund_pending"}:
                raise ConflictError("payment is not eligible for refund", code="payment_not_refundable")
            if payment.customer_id != customer_id:
                raise ValidationError("customer_id does not match the original payment", field_name="customer_id")
            if currency != payment.currency:
                raise ValidationError("requested_amount currency must match the original payment", field_name="requested_amount")
            if payment.invoice_id is None:
                raise ConflictError("original payment is not associated with an invoice", code="payment_invoice_not_found")
            invoice = state.invoices.get((context.tenant_id, payment.invoice_id))
            if invoice is None:
                raise ConflictError("original payment invoice was not found", code="payment_invoice_not_found")
            if invoice.contract_id != contract_id or invoice.customer_id != customer_id:
                raise ValidationError("contract or customer does not match the original invoice",
                                      code="refund_contract_mismatch", field_name="contract_id")
            noted = self.refund_journal.of_payment(context.tenant_id, original_payment_id)
            already_requested = self._check_remaining(state, payment, noted, requested_amount)
            self._check_same_amount(state, context.tenant_id, noted, RefundTerms(original_payment_id, requested_amount, currency))
            allocations: list[RefundAllocation] = []
            total = Decimal("0")
            for index, raw in enumerate(raw_allocations):
                prefix = f"allocations.{index}"
                self._body(raw, {"invoice_line_ref", "recognition_id", "unearned_amount", "earned_reversal_amount", "tax_adjustment_amount"}, {"invoice_line_ref", "recognition_id", "unearned_amount", "earned_reversal_amount", "tax_adjustment_amount"})
                invoice_line_ref = require_uuid(raw["invoice_line_ref"], f"{prefix}.invoice_line_ref")
                recognition_id = require_uuid(raw["recognition_id"], f"{prefix}.recognition_id") if raw.get("recognition_id") else None
                unearned, c1 = parse_money(raw["unearned_amount"], f"{prefix}.unearned_amount")
                earned, c2 = parse_money(raw["earned_reversal_amount"], f"{prefix}.earned_reversal_amount")
                tax_adj, c3 = parse_money(raw["tax_adjustment_amount"], f"{prefix}.tax_adjustment_amount")
                if not (c1 == c2 == c3 == currency):
                    raise ValidationError("allocation amounts must share the refund currency", field_name=prefix)
                if unearned < 0 or earned < 0 or tax_adj < 0:
                    raise ValidationError("allocation amounts must not be negative", field_name=prefix)
                if earned > 0:
                    if recognition_id is None:
                        raise ValidationError("earned_reversal_amount requires recognition_id", field_name=f"{prefix}.recognition_id")
                elif recognition_id is not None:
                    raise ValidationError("recognition_id must be omitted when earned_reversal_amount is zero", field_name=f"{prefix}.recognition_id")
                allocations.append(RefundAllocation(invoice_line_ref, unearned, earned, tax_adj, currency, recognition_id))
                total += unearned + earned + tax_adj
            if total != requested_amount:
                raise ValidationError("allocation amounts must sum to requested_amount", field_name="allocations")

            duplicate = body["reason_code"] == "duplicate_charge"
            retained = duplicate and self._has_retained_payment(state, invoice, payment, requested_amount, allocations)
            if duplicate and not retained and (not preview or intent_key is not None):
                raise ConflictError("no matching retained payment", code="duplicate_payment_unverified")
            validate_refund_allocations(state, invoice, allocations,
                                        check_prepaid_split=not retained and (preview or "preview_sha256" in body))
            remaining = money_to_api(payment.amount - already_requested, currency)
            source = {
                "customer_id": customer_id, "contract_id": contract_id, "original_payment_id": payment.id,
                "invoice_id": invoice.id, "invoice_number": invoice.invoice_number,
                "requested_amount": money_to_api(requested_amount, currency), "available_payment_amount": remaining,
                "allocations": [row.to_api() for row in allocations],
                "calculation_policy_version": str(body["calculation_policy_version"])[:80],
                "policy_status": "TBD",
            }
            preview_sha256 = canonical_hash(source)
            if preview:
                if intent_key is not None:
                    slot = (context.tenant_id, intent_key)
                    if slot in state.refund_intents or slot in state.refund_idempotency_index:
                        raise ConflictError("refund intent key unavailable", code="idempotency_conflict")
                    state.refund_intents[slot] = RefundIntent(
                        context.tenant_id, context.actor_id, payment.id, intent_key,
                        RefundIntent.serialize(body, preview_sha256),
                    )
                return _Outcome({**source, "preview_sha256": preview_sha256}, 200, "payment", payment.id, None,
                                classification="customer_confidential")
            if "preview_sha256" in body and body["preview_sha256"] != preview_sha256:
                raise ConflictError("refund source balance changed; recalculate the preview", code="refund_preview_stale")
            refund_id = new_id()
            refund = Refund(
                id=refund_id,
                tenant_id=context.tenant_id,
                customer_id=customer_id,
                contract_id=contract_id,
                original_payment_id=original_payment_id,
                reason_code=str(body["reason_code"])[:80],
                requested_amount=requested_amount,
                currency=currency,
                allocations=allocations,
                calculation_policy_version=str(body["calculation_policy_version"])[:80],
                customer_request_evidence_id=customer_request_evidence_id,
                idempotency_key=idempotency_key,
                prepared_by=context.actor_id,
                case_id=case_id,
                preview_sha256=body.get("preview_sha256"),
                created_at=now,
                updated_at=now,
            )
            # Before the commit, like the approval below: a later restore can tell a noted refund from an unproven one.
            self.refund_journal.note(context.tenant_id, refund_id, self._refund_terms(refund))
            state.refunds[(context.tenant_id, refund_id)] = refund
            state.refund_idempotency_index[(context.tenant_id, idempotency_key)] = refund_id
            return _Outcome(refund.to_api(self._refund_actions(refund, context)), 201, "refund", refund_id, refund.version, classification="customer_confidential")

        if preview:
            # An opt-in preview must replay the same serialization. A different
            # property order would otherwise produce a digest for different bytes.
            request = body if intent_key is None else {"intent_key": intent_key, "draft": json.dumps(body)}
            return self._run_command(context, "preview_refund", idempotency_key, request, correlation_id, mutate)

        slot = (context.tenant_id, idempotency_key)

        def check_original(state: StoreState) -> None:
            if intent_digest is None and slot not in state.refund_intents:
                return
            self._intent_maker(context)
            intent = self._original_intent(state, context, original_payment_id, idempotency_key, intent_digest or "")
            if wire_body != intent.body.encode("utf-8") or body != json.loads(intent.body):
                raise ConflictError("refund intent payload changed", code="idempotency_conflict")

        def submit(state: StoreState) -> _Outcome:
            # finance.refund is unique on tenant + key, even across different makers
            # or after an HTTP receipt expires. Never replace its original index.
            intent = state.refund_intents.get(slot)
            if slot in state.refund_idempotency_index or (intent and intent.status != "prepared"):
                raise ConflictError("refund intent key unavailable", code="idempotency_conflict")
            if not intent:
                return mutate(state)
            try:
                outcome = mutate(state)
            except (ConflictError, ValidationError) as exc:
                # All source checks precede insertion. Remember definitive refusals
                # so even a lost conflict response can be read back by this maker.
                intent.status = "returned"
                return _Outcome({}, exc.status, "payment", original_payment_id, None, error=exc)
            intent.status = "accepted"
            return outcome

        return self._run_command(context, "request_refund", idempotency_key, body, correlation_id, submit,
                                 before_replay=check_original)

    def list_refunds(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        period_start: date | None = None,
        period_end: date | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        self._validate_finance_list_filters(state_filter, _REFUND_STATES, period_start, period_end, limit)
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()

        def query(state: StoreState) -> ServiceResponse:
            rows = sorted(
                (
                    refund for (tenant, _), refund in state.refunds.items()
                    if tenant == context.tenant_id
                    and refund.created_at <= snapshot_at
                    and (state_filter is None or refund.status == state_filter)
                    and self._period_overlaps(refund.created_at.date(), refund.created_at.date() + timedelta(days=1), period_start, period_end)
                    and (cursor is None or refund.id > cursor)
                ),
                key=lambda refund: refund.id,
            )
            page = rows[:limit]
            self._audit(state, context, "list_refunds", "refund", None, correlation_id, "success", "customer_confidential")
            return ServiceResponse(
                {
                    "items": [refund.to_api(self._refund_actions(refund, context)) for refund in page],
                    "next_cursor": page[-1].id if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def get_refund(self, context: ActorContext, refund_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        refund_id = require_uuid(refund_id, "refund_id")
        self._authorize(context, {FINANCE_OPERATOR, SERVICE_AGENT, FINANCE_CHECKER, REFUND_SERVICE})
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            refund = self._stored_refund(state, context.tenant_id, refund_id)
            self._audit(state, context, "get_refund", "refund", refund.id, correlation_id, "success", "customer_confidential")
            return ServiceResponse(refund.to_api(self._refund_actions(refund, context)), etag=self._etag(refund.version))

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def get_refund_impact(self, context: ActorContext, refund_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        refund_id = require_uuid(refund_id, "refund_id")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            tenant_id = context.tenant_id
            refund = self._stored_refund(state, tenant_id, refund_id)
            journal_id = state.journal_source_index.get((tenant_id, "refund", refund_id))
            journal = state.journals.get((tenant_id, journal_id))
            payment = payment_trace(state, tenant_id, refund.original_payment_id)
            self._audit(state, context, "get_refund_impact", "refund", refund_id, correlation_id, "success", "customer_confidential")
            return ServiceResponse({
                "refund": refund.to_api(self._refund_actions(refund, context)), "source": payment,
                "allocation_snapshot_id": refund.allocation_snapshot_id,
                "refund_policy_version": refund.calculation_policy_version, "policy_status": "TBD",
                "customer_request_evidence_id": refund.customer_request_evidence_id,
                "approval_evidence_asset_ids": refund.approval_evidence_asset_ids,
                "provider_receipt_asset_id": refund.provider_receipt_asset_id,
                "journal": journal_view(journal) if journal else None,
            }, etag=self._etag(refund.version))

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def _payment_eligibility(self, context: ActorContext, payment_id: str) -> RefundEligibility | None:
        # M04 can itself read M14. No tenant transaction may be held here.
        if self.refund_eligibility is None:
            return None
        try:
            result = self.refund_eligibility.refund_payment_eligibility(context, payment_id)
            if (result.tenant_id != context.tenant_id or result.original_payment_id != payment_id
                    or any(t is not None and t.utcoffset() is None for t in (result.decided_at, result.expires_at))):
                return None
            return result
        except Exception:
            # Source exceptions may contain restricted data. Never propagate them to finance.
            return None

    def _require_eligibility(self, result: RefundEligibility | None) -> RefundEligibility:
        if result is None:
            raise DependencyUnavailableError("payment eligibility unavailable", code="refund_eligibility_unavailable")
        now = self._clock()
        if (result.eligible is not True or (result.decided_at is None) != (result.expires_at is None)
                or (result.decided_at is not None and result.decided_at > now)
                or (result.expires_at is not None and now >= result.expires_at)):
            raise ConflictError("payment is not eligible for refund", code="payment_not_refundable")
        return result

    def _has_retained_payment(self, state: StoreState, invoice: Invoice, payment: Payment, amount: Decimal,
                              allocations: list[RefundAllocation]) -> bool:
        """A duplicate goes back only while another payment stays, also counting payouts a restore took out of the store."""
        kept = {key: row for key, row in state.payments.items()
                if row.id == payment.id or row.invoice_id != invoice.id or not any(
                    self._lost_payout(state, entry)
                    for entry in self.refund_journal.of_payment(row.tenant_id, row.id).values())}
        return has_retained_payment(replace(state, payments=kept), invoice, payment, amount, allocations)

    def _check_refund_payment(self, state: StoreState, refund: Refund) -> None:
        payment = state.payments.get((refund.tenant_id, refund.original_payment_id))
        if payment is None or payment.status not in {"paid", "refund_pending"}:
            raise ConflictError("payment is not eligible for refund", code="payment_not_refundable")

        if refund.reason_code == "duplicate_charge":
            invoice = state.invoices.get((refund.tenant_id, payment.invoice_id))
            if invoice is None or not self._has_retained_payment(state, invoice, payment, refund.requested_amount, refund.allocations):
                raise ConflictError("no matching retained payment", code="duplicate_payment_unverified")

    @staticmethod
    def _refund_terms(refund: Refund) -> RefundTerms:
        return RefundTerms(refund.original_payment_id, refund.approved_amount or refund.requested_amount, refund.currency)

    @staticmethod
    def _provider_reference(refund: Refund) -> str:
        return f"{refund.original_payment_id}/{refund.id}"

    @staticmethod
    def _lost_payout(state: StoreState, entry: RefundDispatchRecord) -> bool:
        """Whether the journal knows of a payout, or cannot rule one out, that the store has no open or settled refund for."""
        refund = state.refunds.get((entry.tenant_id, entry.refund_id))
        return entry.sent and (refund is None or refund.status == "rejected") or entry.held and refund is None

    @classmethod
    def _check_remaining(cls, state: StoreState, payment: Payment, noted: dict[str, RefundDispatchRecord], amount: Decimal, *,
                         own_id: str | None = None) -> Decimal:
        """What other refunds already take of this payment. ``amount`` has to fit into the rest.

        A refund in the store counts from there. The journal adds what a restore took away: a refund the store
        no longer has, or one it only knows as rejected, that was or may have been sent.
        """
        tenant_id, taken = payment.tenant_id, {}
        for (tenant, uid), refund in state.refunds.items():
            if tenant == tenant_id and refund.original_payment_id == payment.id and refund.status != "rejected":
                taken[uid] = refund.requested_amount
        for uid, entry in noted.items():
            if cls._lost_payout(state, entry):
                taken[uid] = entry.terms.amount
        taken.pop(own_id, None)
        total = sum(taken.values(), Decimal("0"))
        if total + amount > payment.amount:
            cases = ", ".join(taken)
            detail = "requested_amount exceeds the original payment amount"
            raise ConflictError(f"{detail} (refunds: {cases})" if cases else detail, code="refund_amount_exceeds_payment")
        return total

    @staticmethod
    def _check_same_amount(state: StoreState, tenant_id: str, noted: dict[str, RefundDispatchRecord], terms: RefundTerms, *,
                           own_id: str | None = None) -> None:
        """The same amount of a payment waits while another refund of it may still have been paid.

        A restore can take the attempt out of the store, even the whole refund, so the journal is asked as well.
        A rejection is final and needed proof that nothing was sent, so only a payout the journal knows of counts.
        """
        noted = {uid: entry for uid, entry in noted.items() if entry.terms == terms}
        pending = {uid for uid, entry in noted.items() if (entry.sent or entry.held) and (tenant_id, uid) not in state.refunds}
        for (tenant, uid), prior in state.refunds.items():
            if tenant != tenant_id or prior.original_payment_id != terms.payment_id or prior.requested_amount != terms.amount:
                continue
            entry = noted.get(uid)
            if (prior.status in _REFUND_EXECUTABLE_CALLBACK_STATUSES
                    or prior.status in _REFUND_UNSENT_STATUSES and (
                        entry is not None and entry.sent
                        or prior.status != "rejected" and (entry is None or entry.held))):
                pending.add(uid)
        if pending - {own_id}:
            raise ConflictError(f"refund {min(pending - {own_id})} is awaiting a provider result", code="refund_result_pending")

    @classmethod
    def _fits_terms(cls, refund: Refund, result: RefundProviderResult) -> bool:
        """Whether whatever the provider states about the transfer agrees with the approved terms."""
        terms = cls._refund_terms(refund)
        own = (terms.amount, terms.currency, cls._provider_reference(refund))
        return all(said in (None, held) for said, held in zip((result.amount, result.currency, result.reference), own, strict=True))

    @classmethod
    def _names_refund(cls, refund: Refund, result: RefundProviderResult) -> bool:
        """Whether the provider's own answer can only mean this refund, when nobody remembers its key."""
        return None not in (result.amount, result.currency, result.reference) and cls._fits_terms(refund, result)

    @staticmethod
    def _fits_receipt(entry: RefundDispatchRecord | None, result: RefundProviderResult) -> bool:
        """Whether the result agrees with the payout already known for this refund, which a restored store may have lost.

        The provider may have confirmed it without a receipt. Then any receipt fits, but no failure does.
        """
        if entry is None or not (entry.sent and entry.held):
            return True
        return result.status != "failed" and (
            result.status != "confirmed" or entry.provider_refund_ref is None
            or result.provider_refund_ref in (None, entry.provider_refund_ref))

    @staticmethod
    def _receipt_is_free(state: StoreState, refund: Refund, result: RefundProviderResult, of_others: set[str]) -> bool:
        """One receipt stands for one payout. ``of_others`` are those the journal knows, which a restore took from the store."""
        ref = result.provider_refund_ref
        return ref is None or ref not in of_others and not any(
            row.tenant_id == refund.tenant_id and row.id != refund.id and row.provider_refund_ref == ref
            for row in state.refunds.values())

    def _note_refund_result(self, tenant_id: str, refund_id: str) -> None:
        """Bring the journal up to the store. A replay does it again, in case the journal was unavailable."""
        refund = self.repository.for_tenant(tenant_id).read(lambda state: state.refunds.get((tenant_id, refund_id)))
        if (refund is not None and refund.provider_idempotency_key is not None
                and refund.status not in _REFUND_UNSENT_STATUSES | {"submitted"}):
            self.refund_journal.record_known(tenant_id, refund_id, self._refund_terms(refund),
                                             refund.provider_idempotency_key, paid=refund.confirmed_at is not None,
                                             provider_refund_ref=refund.provider_refund_ref)

    @staticmethod
    def _approval_time(state: StoreState, refund: Refund) -> datetime | None:
        # PostgreSQL touches updated_at on every write, including a submission attempt.
        # The approval response preserves the service timestamp across those writes.
        approvals = (receipt.response_value for (tenant, actor, operation, _), receipt in state.idempotency.items()
                     if tenant == refund.tenant_id and actor == refund.approved_by and operation == "approve_refund"
                     and receipt.response_value.get("id") == refund.id and receipt.response_value.get("state") == "approved")
        latest = max(approvals, key=lambda value: value["version"], default=None)
        if latest is not None:
            return parse_time(latest["updated_at"], "updated_at")
        return refund.updated_at if refund.status == "approved" else None

    def approve_refund(self, context: ActorContext, refund_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        refund_id = require_uuid(refund_id, "refund_id")
        self._authorize(context, {FINANCE_CHECKER})
        self._body(body, {"decision", "reason_code", "note", "evidence_asset_ids"}, {"decision", "reason_code"})
        if body["decision"] not in {"approve", "reject", "request_changes"}:
            raise ValidationError("decision is not supported", field_name="decision")
        for asset_id in body.get("evidence_asset_ids", []):
            if not self.evidence.exists(context.tenant_id, require_uuid(asset_id, "evidence_asset_ids")):
                raise ValidationError("evidence_asset_ids contains an unknown asset", code="evidence_not_found", field_name="evidence_asset_ids")
        correlation_id = self._correlation(correlation_id)
        eligibility = None
        if body["decision"] == "approve":
            current = self.repository.for_tenant(context.tenant_id).read(
                lambda state: state.refunds.get((context.tenant_id, refund_id)))
            if (current and current.status == "approval_pending" and current.version == expected_version
                    and current.prepared_by != context.actor_id):
                eligibility = self._payment_eligibility(context, current.original_payment_id)

        def mutate(state: StoreState) -> _Outcome:
            refund = self._stored_refund(state, context.tenant_id, refund_id)
            self._cas(refund.version, expected_version)
            if refund.prepared_by == context.actor_id:
                raise ForbiddenError("the approver must differ from the preparer", code="maker_checker_violation")
            if refund.status != "approval_pending":
                raise ConflictError("refund is not awaiting approval", code="refund_not_pending")
            entry = self.refund_journal.inspect(context.tenant_id, refund_id)
            may_have_been_sent = entry is None or entry.sent or entry.held
            if body["decision"] == "approve":
                approved_amount = refund.requested_amount
                try:
                    self._check_refund_payment(state, refund)
                    self._require_eligibility(eligibility)
                except ConflictError:
                    if not may_have_been_sent:
                        raise
                    # A transfer that may exist has to be looked up. No amount is approved, so nothing new can be sent.
                    approved_amount = None
                refund.status = "approved"
                refund.approved_by = context.actor_id
                refund.approved_amount = approved_amount
                refund.approval_evidence_asset_ids = list(body.get("evidence_asset_ids", []))
                # Before the commit: a crash leaves an unused note, never an approval without one.
                self.refund_journal.reserve(context.tenant_id, refund_id, self._refund_terms(refund),
                                            refund.provider_idempotency_key)
            else:
                # A rejection frees the amount and ends the lookup, so it needs proof that nothing was sent.
                if may_have_been_sent:
                    raise ConflictError("the refund may have been sent; approve it and query the original provider key",
                                        code="refund_result_pending", current_version=refund.version)
                refund.status = "rejected"
            refund.version += 1
            refund.updated_at = self._clock()
            return _Outcome(refund.to_api(self._refund_actions(refund, context)), 200, "refund", refund.id, refund.version, classification="customer_confidential")

        return self._run_command(context, "approve_refund", idempotency_key, {"refund_id": refund_id, **body}, correlation_id, mutate)

    def execute_refund(self, context: ActorContext, refund_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        refund_id = require_uuid(refund_id, "refund_id")
        self._authorize(context, {REFUND_SERVICE}, require_service=True)
        self._body(body, {"approval_record_id", "original_payment_id", "provider_idempotency_key", "last_provider_status"}, {"approval_record_id", "original_payment_id", "provider_idempotency_key", "last_provider_status"})
        payment_id = require_uuid(body["original_payment_id"], "original_payment_id")
        correlation_id = self._correlation(correlation_id)
        receipt_key = (context.tenant_id, context.actor_id, "execute_refund", idempotency_key)
        finished = self.repository.for_tenant(context.tenant_id).read(lambda state: receipt_key in state.idempotency)
        with ExitStack() as turn:
            if not finished:
                # One process at a time looks up, claims and sends. Otherwise "not submitted" may only mean "not yet".
                try:
                    turn.enter_context(self.refund_journal.sending(context.tenant_id, payment_id))
                except DomainError as exc:
                    self._audit_failure(context, "execute_refund", correlation_id, exc.code)
                    raise
            return self._execute_refund(context, refund_id, body, expected_version=expected_version,
                                        idempotency_key=idempotency_key, correlation_id=correlation_id)

    def _execute_refund(self, context: ActorContext, refund_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str) -> ServiceResponse:
        approval_record_id = require_uuid(body["approval_record_id"], "approval_record_id")
        original_payment_id = require_uuid(body["original_payment_id"], "original_payment_id")
        provider_key = str(body["provider_idempotency_key"])
        if not _KEY_RE.fullmatch(provider_key) or len(provider_key) > 128:
            raise ValidationError("provider_idempotency_key must match the published contract", field_name="provider_idempotency_key")
        if body["last_provider_status"] not in {"not_submitted", "confirmed_absent"}:
            raise ValidationError("last_provider_status is not supported", field_name="last_provider_status")
        request = {"refund_id": refund_id, **body}
        if not _KEY_RE.fullmatch(idempotency_key):
            raise ValidationError("Idempotency-Key must match the published contract", field_name="Idempotency-Key")
        fingerprint = canonical_hash(request)
        receipt_key = (context.tenant_id, context.actor_id, "execute_refund", idempotency_key)
        command = (context.tenant_id, context.actor_id, idempotency_key, fingerprint)
        store = self.repository.for_tenant(context.tenant_id)

        def load(state: StoreState) -> tuple[Refund, datetime | None] | IdempotencyReceipt:
            receipt = state.idempotency.get(receipt_key)
            if receipt is not None:
                if receipt.request_sha256 != fingerprint:
                    raise ConflictError("Idempotency-Key was already used with a different payload", code="idempotency_conflict")
                return receipt
            refund = self._stored_refund(state, context.tenant_id, refund_id)
            self._cas(refund.version, expected_version)
            if refund.approved_by == context.actor_id:
                raise ForbiddenError("the executing identity must differ from the approver", code="maker_checker_violation")
            if approval_record_id != refund.id:
                raise ValidationError("approval_record_id does not match this refund", field_name="approval_record_id")
            if original_payment_id != refund.original_payment_id:
                raise ValidationError("original_payment_id does not match this refund", field_name="original_payment_id")
            if refund.status not in {"approved", "submitted", "reconciliation_required"}:
                raise ConflictError("refund is not in an executable state", code="refund_not_executable")
            if refund.provider_idempotency_key != provider_key and (
                    refund.provider_idempotency_key is not None or refund.status != "approved"):
                raise ConflictError("provider_idempotency_key must stay constant across retries", code="provider_idempotency_key_mismatch")
            return refund, self._approval_time(state, refund)

        def return_for_review(state: StoreState) -> _Outcome:
            refund = self._stored_refund(state, context.tenant_id, refund_id)
            # A lookup has claimed the version before. Whatever arrived since then comes first.
            self._cas(refund.version, prepared.version if query_only else expected_version)
            self.refund_journal.claim_command(*command)
            if durable_key is not None:
                # Only an attested key gets here, so the reviewer may also reject the refund.
                self.refund_journal.withdraw(context.tenant_id, refund_id, terms, durable_key)
            refund.status = "approval_pending"
            refund.approved_by = None
            refund.approved_amount = None
            refund.approval_evidence_asset_ids = []
            refund.updated_at = self._clock()
            refund.version += 1
            error = ConflictError("refund requires a new approval", code="refund_reapproval_required",
                                  current_version=refund.version)
            return _Outcome({}, error.status, "refund", refund.id, refund.version, "customer_confidential", error)

        def check_release(eligibility: RefundEligibility | None) -> RefundEligibility:
            if eligibility and eligibility.decided_at and (approved_at is None or eligibility.decided_at > approved_at):
                if prior_attempt:
                    # An existing transfer can only be reconciled, never approved for another payout.
                    raise ConflictError("refund requires reconciliation", code="refund_result_pending")
                raise _ApprovalSuperseded
            return self._require_eligibility(eligibility)

        def check_key(state: StoreState) -> None:
            if any(tenant == context.tenant_id and row.id != refund_id and row.provider_idempotency_key == provider_key
                   for (tenant, _), row in state.refunds.items()):
                raise ConflictError("provider key already in use", code="provider_idempotency_key_mismatch")

        def check_source(state: StoreState) -> None:
            refund = self._stored_refund(state, context.tenant_id, refund_id)
            self._cas(refund.version, expected_version)
            self._check_refund_payment(state, refund)
            noted = self.refund_journal.of_payment(context.tenant_id, refund.original_payment_id)
            self._check_remaining(state, state.payments[context.tenant_id, refund.original_payment_id], noted,
                                  refund.requested_amount, own_id=refund_id)
            self._check_same_amount(state, context.tenant_id, noted, self._refund_terms(refund), own_id=refund_id)
            check_key(state)

        def prepare(state: StoreState, release: RefundEligibility | None = None) -> Refund:
            refund = self._stored_refund(state, context.tenant_id, refund_id)
            self._cas(refund.version, expected_version)
            if release is not None:
                self._require_eligibility(release)
                check_source(state)
                refund.provider_idempotency_key = provider_key
                refund.status = "submitted"
            refund.version += 1
            refund.updated_at = self._clock()
            return refund

        try:
            loaded = store.read(load)
            if isinstance(loaded, IdempotencyReceipt):
                self._note_refund_result(context.tenant_id, refund_id)
                if loaded.error:
                    raise loaded.error
                return ServiceResponse(loaded.response_value, loaded.response_status, None, True)
            original, approved_at = loaded
            self.refund_journal.check_command(*command)
            terms = self._refund_terms(original)
            journal_record = self.refund_journal.inspect(context.tenant_id, refund_id)
            journal_key_owner = self.refund_journal.owner_of_key(context.tenant_id, provider_key)
            if journal_key_owner is not None and journal_key_owner != refund_id:
                raise ConflictError("provider key already in use", code="provider_idempotency_key_mismatch")
            durable_key = original.provider_idempotency_key or (journal_record.provider_key if journal_record else None)
            if durable_key is not None and durable_key != provider_key:
                raise ConflictError("provider_idempotency_key must stay constant across retries", code="provider_idempotency_key_mismatch")

            # Read before the provider call. What others record meanwhile is in the store by the final transaction.
            receipts_of_others = self.refund_journal.receipts_of_others(context.tenant_id, refund_id)

            # A first submission needs a journal entry that was never used. A retry needs the
            # original key, from the store or the journal, and the provider's attestation about
            # that key. A missing lookup never proves non-submission.
            approved = original.status == "approved"
            may_pay = original.approved_amount is not None
            can_start_first_attempt = (
                approved
                and may_pay
                and durable_key is None
                and not self.refund_journal.lookup_only
                and journal_record is not None
                and not journal_record.sent
                and not journal_record.held
                and journal_record.terms == terms
            )
            if can_start_first_attempt:
                # There is no earlier transfer to look for, so a payment in dispute ends it here.
                store.read(lambda state: self._check_refund_payment(state, original))

            # A reconciliation can only query. Claim its version before lookup so a
            # callback received during that lookup is part of the recovery history.
            query_only = original.status == "reconciliation_required"
            if query_only:
                self.refund_journal.claim_command(*command)
                prepared = store.atomic(prepare)
            known = self.refund_provider.query(provider_key)
            absent = known is not None and known.status == "not_submitted"
            names_this_refund = known is not None and known.reference == self._provider_reference(original)
            if known is not None and not absent and not (
                    self._fits_terms(original, known) and self._fits_receipt(journal_record, known)):
                self._audit_failure(context, "execute_refund", correlation_id, "refund_evidence_conflict")
                known = RefundProviderResult("unknown", None, None)
            never_arrived = (
                absent
                and durable_key == provider_key
                and (journal_record is None
                     or not (journal_record.held and journal_record.sent) and journal_record.terms == terms)
            )
            lookup_only = self.refund_journal.lookup_only
            if never_arrived and not may_pay and not lookup_only:
                # The approval was for a lookup, and there is nothing to find. Paying needs a new one.
                raise _ApprovalSuperseded
            can_retry_absent = never_arrived and not query_only and not lookup_only
            # Only the mode holds this payout back, not an unknown result. What is left of the approval is the lookup,
            # so the same proof sends the refund back to its reviewer once the mode has ended.
            held_by_mode = never_arrived and not query_only and lookup_only
            # Without a remembered key, only the provider's own reference can tie the transfer to this refund.
            recovered = approved and known is not None and not absent and (
                durable_key == provider_key or self._names_refund(original, known))
            dispatch = (can_start_first_attempt and (known is None or absent)) or can_retry_absent
            prior_attempt = approved and (recovered or durable_key == provider_key) and not dispatch
            unproven = approved and durable_key is None and not recovered and not dispatch
            if unproven:
                # A journal that proves nothing was sent still does, when the key merely belongs to another transfer.
                if not can_start_first_attempt or names_this_refund:
                    self.refund_journal.hold_unproven(context.tenant_id, refund_id, terms)
                raise ConflictError(
                    "refund execution history is unproven; query the original provider key for reconciliation",
                    code="refund_reconciliation_required",
                    current_version=original.version,
                )
            eligibility = None
            if approved or dispatch:
                eligibility = self._payment_eligibility(context, original_payment_id)
                if not prior_attempt:
                    check_release(eligibility)
                    store.read(check_source)
            if dispatch:
                eligibility = check_release(self._payment_eligibility(context, original_payment_id))

            # From here on this command changes something, so its key can no longer stand for another request.
            # The receipt in the store comes only after the provider call, too late for a second command.
            self.refund_journal.claim_command(*command)

            # A possible submission still requires a fresh CAS and a durable key
            # after the external lookups and before the provider call.
            if not query_only and not prior_attempt:
                prepared = store.atomic(lambda state: prepare(state, eligibility))
            if dispatch:
                self.refund_journal.claim_for_submit(
                    context.tenant_id, refund_id, terms, provider_key, allow_retry_same_key=can_retry_absent
                )
                result = self.refund_provider.submit(provider_key, prepared.approved_amount or prepared.requested_amount,
                                                     prepared.currency, self._provider_reference(prepared))
                if not self._fits_terms(prepared, result):
                    self._audit_failure(context, "execute_refund", correlation_id, "refund_evidence_conflict")
                    result = RefundProviderResult("unknown", None, None)
            else:
                result = RefundProviderResult("unknown", None, None) if known is None or absent else known
        except _ApprovalSuperseded:
            return self._run_command(context, "execute_refund", idempotency_key, request, correlation_id, return_for_review)
        except (TimeoutError, ConnectionError):
            self._audit_failure(context, "execute_refund", correlation_id, "refund_provider_unavailable")
            raise DependencyUnavailableError("refund provider unavailable", code="refund_provider_unavailable") from None
        except DomainError as exc:
            self._audit_failure(context, "execute_refund", correlation_id, exc.code)
            raise

        now = self._clock()

        def finalize(state: StoreState) -> _Outcome:
            refund = self._stored_refund(state, context.tenant_id, refund_id)
            # Nobody else books between this check and the commit.
            answer = result
            if not self._receipt_is_free(state, refund, result, receipts_of_others):
                self._audit(state, context, "execute_refund", "security", None, correlation_id, "denied", "internal",
                            "refund_evidence_conflict")
                answer = RefundProviderResult("unknown", None, None)
            if held_by_mode and refund.status in {"approved", "submitted"}:
                refund.approved_amount = None
            if prior_attempt:
                # The provider or durable journal remembers an attempt missing from the restored approval.
                # Record its key even on denial, atomically with the audit and command receipt.
                self._cas(refund.version, expected_version)
                check_key(state)
                refund.provider_idempotency_key = provider_key
                refund.status = "reconciliation_required"
                refund.version += 1
                refund.updated_at = now
                # A dispute or a new decision forbids a payout. It cannot undo the one the provider answers for.
                if answer.status == "unknown":
                    try:
                        self._check_refund_payment(state, refund)
                        check_release(eligibility)
                    except (ConflictError, DependencyUnavailableError) as error:
                        return _Outcome({}, error.status, "refund", refund.id, refund.version, "customer_confidential", error)
            # A failed callback during a still-unresolved lookup remains visible
            # as a receipt. Keep investigating the key without reopening a success.
            unresolved = (query_only and refund.version == prepared.version + 1
                          and refund.status == "failed" and answer.status == "unknown"
                          and refund.provider_idempotency_key == provider_key)
            if refund.status in _REFUND_EXECUTABLE_CALLBACK_STATUSES or unresolved:
                refund.version += 1
                refund.updated_at = now
                if answer.status == "confirmed":
                    ref = answer.provider_refund_ref or (journal_record.provider_refund_ref if journal_record else None)
                    self._finalize_refund_confirmed(state, refund, ref, answer.occurred_at or now, correlation_id, idempotency_key, now)
                elif answer.status == "failed":
                    refund.status = "failed"
                else:
                    refund.status = "reconciliation_required"
            return _Outcome(refund.to_api(self._refund_actions(refund, context)), 202, "refund", refund.id,
                            refund.version, classification="customer_confidential")

        try:
            return self._run_command(context, "execute_refund", idempotency_key, request, correlation_id, finalize)
        finally:
            self._note_refund_result(context.tenant_id, refund_id)

    def receive_refund_webhook(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {PAYMENT_ADAPTER}, require_service=True)
        self._body(body, {"event_id", "refund_id", "provider_refund_ref", "status", "amount", "provider_occurred_at", "evidence_asset_id"}, {"event_id", "refund_id", "provider_refund_ref", "status", "amount", "provider_occurred_at", "evidence_asset_id"})
        event_id = require_uuid(body["event_id"], "event_id")
        refund_id = require_uuid(body["refund_id"], "refund_id")
        evidence_asset_id = require_uuid(body["evidence_asset_id"], "evidence_asset_id")
        if body["status"] not in _REFUND_CALLBACK_STATUS:
            raise ValidationError("status is not supported", field_name="status")
        amount, currency = parse_money(body["amount"], "amount")
        provider_occurred_at = parse_time(body["provider_occurred_at"], "provider_occurred_at")
        if not self.evidence.exists(context.tenant_id, evidence_asset_id):
            raise ValidationError("evidence_asset_id does not exist", code="evidence_not_found", field_name="evidence_asset_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        fingerprint = canonical_hash(body)

        def mutate(state: StoreState) -> _Outcome:
            receipt_key = (context.tenant_id, f"refund:{event_id}")
            previous = state.webhook_receipts.get(receipt_key)
            if previous is not None:
                status = "duplicate" if previous["payload_sha256"] == fingerprint else "quarantined"
                receipt = {"receipt_id": new_id(), "event_id": event_id, "status": status, "received_at": now, "correlation_id": correlation_id}
                return _Outcome(self._callback_receipt_api(receipt), 202, "refund", previous.get("refund_id"), None)

            refund = state.refunds.get((context.tenant_id, refund_id))
            if refund is None:
                raise NotFoundError("refund was not found")
            entry = (self.refund_journal.inspect(context.tenant_id, refund_id)
                     if refund.status in _REFUND_EXECUTABLE_CALLBACK_STATUSES | {"approved"} else None)
            # A restore brought back the approval, while the journal still knows the payout.
            forgotten = (refund.status == "approved" and entry is not None and entry.sent
                         and entry.terms == self._refund_terms(refund))
            if refund.status not in _REFUND_EXECUTABLE_CALLBACK_STATUSES and not forgotten:
                # terminal (confirmed/accounting_adjusted/closed/rejected) or never executed
                # (requested/approval_pending/approved without an execute_refund call yet)
                state.webhook_receipts[receipt_key] = {"payload_sha256": fingerprint, "status": "quarantined", "refund_id": refund.id}
                receipt = {"receipt_id": new_id(), "event_id": event_id, "status": "quarantined", "received_at": now, "correlation_id": correlation_id}
                return _Outcome(self._callback_receipt_api(receipt), 202, "refund", refund.id, refund.version)

            confirmed = body["status"] == "confirmed"
            # A failure frees the amount, so it has to name the right transfer just like a confirmation.
            result = RefundProviderResult(body["status"], body["provider_refund_ref"], provider_occurred_at, amount, currency)
            others = self.refund_journal.receipts_of_others(context.tenant_id, refund_id)
            if not (self._fits_terms(refund, result) and self._fits_receipt(entry, result)
                    and self._receipt_is_free(state, refund, result, others)):
                state.webhook_receipts[receipt_key] = {"payload_sha256": fingerprint, "status": "quarantined", "refund_id": refund.id}
                receipt = {"receipt_id": new_id(), "event_id": event_id, "status": "quarantined", "received_at": now, "correlation_id": correlation_id}
                return _Outcome(self._callback_receipt_api(receipt), 202, "refund", refund.id, refund.version)
            if forgotten:
                refund.version += 1
                refund.updated_at = now
                refund.provider_idempotency_key = entry.provider_key
                refund.status = "reconciliation_required"
            if confirmed:
                refund.provider_receipt_asset_id = evidence_asset_id
                self._finalize_refund_confirmed(state, refund, body["provider_refund_ref"], provider_occurred_at, correlation_id, idempotency_key, now)
            elif body["status"] == "failed":
                refund.version += 1
                refund.updated_at = now
                refund.status = "failed"

            state.webhook_receipts[receipt_key] = {"payload_sha256": fingerprint, "status": "accepted", "refund_id": refund.id}
            receipt = {"receipt_id": new_id(), "event_id": event_id, "status": "accepted", "received_at": now, "correlation_id": correlation_id}
            return _Outcome(self._callback_receipt_api(receipt), 202, "refund", refund.id, refund.version, classification="customer_confidential")

        response = self._run_command(context, "receive_refund_webhook", idempotency_key, body, correlation_id, mutate)
        self._note_refund_result(context.tenant_id, refund_id)
        return response

    def _finalize_refund_confirmed(self, state: StoreState, refund: Refund, provider_refund_ref: str | None, confirmed_at: datetime, correlation_id: str, idempotency_key: str, now: datetime) -> None:
        refund.version += 1
        refund.updated_at = now
        refund.status = "confirmed"
        refund.provider_refund_ref = provider_refund_ref
        refund.confirmed_at = confirmed_at
        # An approval for a lookup names no amount. The provider has now confirmed the one that was asked for.
        refund.approved_amount = refund.approved_amount or refund.requested_amount

        lines: list[JournalLine] = []
        line_no = 1
        unearned_total = sum((a.unearned_amount for a in refund.allocations), Decimal("0"))
        earned_total = sum((a.earned_reversal_amount for a in refund.allocations), Decimal("0"))
        tax_total = sum((a.tax_adjustment_amount for a in refund.allocations), Decimal("0"))
        if unearned_total > 0:
            lines.append(JournalLine(line_no, "unearned_prepayment_liability", unearned_total, Decimal("0")))
            line_no += 1
        if earned_total > 0:
            lines.append(JournalLine(line_no, "service_revenue", earned_total, Decimal("0")))
            line_no += 1
        if tax_total > 0:
            lines.append(JournalLine(line_no, "tax_payable", tax_total, Decimal("0")))
            line_no += 1
        refunded_total = unearned_total + earned_total + tax_total
        if refunded_total > 0:
            lines.append(JournalLine(line_no, "cash_refunded", Decimal("0"), refunded_total))

        if lines:
            self._post_journal(
                state,
                source_type="refund",
                source_id=refund.id,
                lines=lines,
                prepared_by=refund.prepared_by,
                approved_by=refund.approved_by or refund.prepared_by,
                accounting_date=closing.open_accounting_date(state, refund.tenant_id, now.date()),
                currency=refund.currency,
                now=now,
            )
        refund.status = "accounting_adjusted"
        refund.allocation_snapshot_id = new_id()

        payment = state.payments.get((refund.tenant_id, refund.original_payment_id))
        if payment is not None:
            payment.version += 1
            payment.updated_at = now
            if payment.status != "disputed":
                payment.status = "refunded" if refunded_on_payment(state, payment) >= payment.amount else "paid"

        self._emit(
            state,
            event_type="finance.refund_confirmed",
            tenant_id=refund.tenant_id,
            aggregate_type="refund",
            aggregate_id=refund.id,
            aggregate_version=refund.version,
            correlation_id=correlation_id,
            idempotency_key=f"{idempotency_key}:refund-confirmed",
            classification="customer_confidential",
            payload={
                "refund_id": refund.id,
                "contract_id": refund.contract_id,
                "original_payment_id": refund.original_payment_id,
                "allocation_snapshot_id": refund.allocation_snapshot_id,
                "confirmed_at": wire_time(confirmed_at),
            },
            now=now,
        )

    # ---- accounting export -------------------------------------------------

    def create_accounting_export(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR})
        self._body(body, {"period_start", "period_end", "journal_ids", "account_mapping_version", "tax_mapping_version", "export_format"}, {"period_start", "period_end", "journal_ids", "account_mapping_version", "tax_mapping_version", "export_format"})
        period_start = parse_date(body["period_start"], "period_start")
        period_end = parse_date(body["period_end"], "period_end")
        if period_end <= period_start:
            raise ValidationError("period_end must be after period_start", field_name="period_end")
        raw_ids = body["journal_ids"]
        if not isinstance(raw_ids, list) or not 1 <= len(raw_ids) <= 10000:
            raise ValidationError("journal_ids must contain 1 to 10000 items", field_name="journal_ids")
        journal_ids = [require_uuid(item, "journal_ids") for item in raw_ids]
        if len(set(journal_ids)) != len(journal_ids):
            raise ValidationError("journal_ids must be unique", field_name="journal_ids")
        if body["export_format"] not in {"csv_v1", "json_v1"}:
            raise ValidationError("export_format is not supported", field_name="export_format")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def select(state: StoreState) -> tuple[list[Journal], str, AccountingExport | None]:
            journals: list[Journal] = []
            returned: AccountingExport | None = None
            for journal_id in journal_ids:
                journal = state.journals.get((context.tenant_id, journal_id))
                if journal is None:
                    raise NotFoundError("a journal referenced by this export was not found")
                if not period_start <= journal.accounting_date < period_end:
                    raise ValidationError("journal accounting date is outside the export period", field_name="journal_ids")
                if journal.status != "posted":
                    raise ConflictError("only posted journals can be exported", code="journal_not_posted")
                if journal.debit_total != journal.credit_total:
                    raise ConflictError("a journal in this export is not balanced", code="journal_unbalanced")
                existing_export = state.exported_journal_index.get((context.tenant_id, journal_id))
                if existing_export is not None:
                    prior = state.accounting_exports.get((context.tenant_id, existing_export))
                    if prior is not None and closing.journal_receipt(state, journal) != "rejected":
                        raise ConflictError("journal was already included in another export", code="journal_already_exported")
                    returned = prior or returned
                journals.append(journal)
            currency = journals[0].currency
            if any(journal.currency != currency for journal in journals):
                raise ValidationError("all exported journals must share one currency", field_name="journal_ids")
            closing.require_export_allowed(state, context.tenant_id, period_start, period_end)
            content = {"journals": [{"id": j.id, "lines": [(l.account_code, str(l.debit), str(l.credit)) for l in j.lines]} for j in sorted(journals, key=lambda j: j.id)]}
            if returned is not None:
                # The accounting system said no, so this is a new batch that names the one it replaces.
                content["replaces"] = returned.id
            return journals, canonical_hash(content), returned

        export_asset_id = self._store_export_file(context, idempotency_key, body["export_format"], select)

        def mutate(state: StoreState) -> _Outcome:
            journals, manifest, returned = select(state)
            if export_asset_id is None:
                raise DependencyUnavailableError("the accounting file is not stored yet", code="export_file_unavailable")

            export_id = new_id()
            export = AccountingExport(
                id=export_id,
                tenant_id=context.tenant_id,
                destination=_EXPORT_DESTINATION,
                period_start=period_start,
                period_end=period_end,
                journal_ids=journal_ids,
                account_mapping_version=str(body["account_mapping_version"])[:80],
                tax_mapping_version=str(body["tax_mapping_version"])[:80],
                export_format=body["export_format"],
                prepared_by=context.actor_id,
                currency=journals[0].currency,
                debit_total=sum((j.debit_total for j in journals), Decimal("0")),
                credit_total=sum((j.credit_total for j in journals), Decimal("0")),
                entry_count=sum(len(j.lines) for j in journals),
                export_asset_id=export_asset_id,
                export_sha256=manifest,
                replaces_export_id=returned.id if returned else None,
                created_at=now,
                updated_at=now,
            )
            state.accounting_exports[(context.tenant_id, export_id)] = export
            state.export_hash_index[(context.tenant_id, _EXPORT_DESTINATION, manifest)] = export_id
            for journal_id in journal_ids:
                state.exported_journal_index[(context.tenant_id, journal_id)] = export_id
            return _Outcome(export.to_api(self._export_actions(export, context)), 202, "accounting_export", export_id, export.version)

        return self._run_command(context, "create_accounting_export", idempotency_key, body, correlation_id, mutate)

    def _store_export_file(self, context: ActorContext, key: str, export_format: str,
                           select: Callable[[StoreState], tuple[list[Journal], str, AccountingExport | None]]) -> str | None:
        """Write the file before the command, because no transaction may wait for storage.

        Posted journals never change, so the file still matches when the command selects them
        again. None means there is nothing to write or the command will refuse the request.
        """
        if self.export_files is None:
            return new_id() if self.repository.is_fake else None

        def pending(state: StoreState) -> tuple[str, list[dict[str, Any]]] | None:
            if (context.tenant_id, context.actor_id, "create_accounting_export", key) in state.idempotency:
                return None
            try:
                journals, manifest, _ = select(state)
            except DomainError:
                return None  # The command repeats this check and records the refusal.
            return (manifest, [{**journal_view(row), "currency": row.currency} for row in journals])

        found = self.repository.for_tenant(context.tenant_id).read(pending)
        return self.export_files.store(context.tenant_id, found[0], export_format, found[1]) if found else None

    def list_accounting_exports(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        period_start: date | None = None,
        period_end: date | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        self._validate_finance_list_filters(state_filter, _EXPORT_STATES, period_start, period_end, limit)
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()

        def query(state: StoreState) -> ServiceResponse:
            rows = sorted(
                (
                    export for (tenant, _), export in state.accounting_exports.items()
                    if tenant == context.tenant_id
                    and export.created_at <= snapshot_at
                    and (state_filter is None or export.status == state_filter)
                    and self._period_overlaps(export.period_start, export.period_end, period_start, period_end)
                    and (cursor is None or export.id > cursor)
                ),
                key=lambda export: export.id,
            )
            page = rows[:limit]
            self._audit(state, context, "list_accounting_exports", "accounting_export", None, correlation_id, "success", "internal")
            return ServiceResponse(
                {
                    "items": [export.to_api(self._export_actions(export, context)) for export in page],
                    "next_cursor": page[-1].id if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def list_period_closes(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        period_start: date | None = None,
        period_end: date | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Return the close state of every period that has a revenue batch or an export."""
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        self._validate_finance_list_filters(state_filter, closing.STATES, period_start, period_end, limit)
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()

        # Read other modules outside the finance transaction, as for the detail view.
        repository = self.repository.for_tenant(context.tenant_id)
        periods = repository.read(lambda state: closing.periods(state, context.tenant_id))
        ledgers = {
            (start, end): self._other_ledgers(context.tenant_id, start, end)
            for start, end in periods
            if self._period_overlaps(start, end, period_start, period_end)
            and (cursor is None or closing.close_key(start, end) > cursor)
        }

        def query(state: StoreState) -> ServiceResponse:
            rows: list[dict[str, Any]] = []
            for (start, end), others in ledgers.items():
                view = closing.evaluate(state, context.tenant_id, start, end, others=others)
                if state_filter is None or view.state == state_filter:
                    rows.append(self._close_summary(view))
            page = rows[:limit]
            self._audit(state, context, "list_period_closes", "period_close", None, correlation_id, "success", "internal")
            return ServiceResponse(
                {
                    "items": page,
                    "next_cursor": page[-1]["close_key"] if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return repository.atomic(query)

    @staticmethod
    def _close_summary(view: closing.CloseView) -> dict[str, Any]:
        return {
            "close_key": view.key,
            "period_start": wire_date(view.period_start),
            "period_end": wire_date(view.period_end),
            "state": view.state,
            "revenue_run_ids": sorted(run.id for run in (*view.runs, *view.adjustment_runs)),
            "accounting_export_ids": sorted(export.id for export in view.exports),
            "unresolved_reconciliation_count": len(view.differences),
            "locked": view.current is not None,
            "close_version": view.current.close_version if view.current else 0,
            "restated": view.current is not None and view.current.kind == "correction",
        }

    def _close_view(self, state: StoreState, tenant_id: str, start: date, end: date,
                    others: list[closing.OpenLedger]) -> closing.CloseView:
        if (start, end) not in closing.periods(state, tenant_id):
            raise NotFoundError("no revenue batch or export exists for this period")
        return closing.evaluate(state, tenant_id, start, end, others=others)

    def _other_ledgers(self, tenant_id: str, start: date, end: date) -> list[closing.OpenLedger]:
        """Read before the transaction. A source that fails is shown as unavailable, never as clear."""
        if self.ledger_sources is None:
            return []
        try:
            return self.ledger_sources.open_items(tenant_id, start, end)
        except (DependencyUnavailableError, OSError):
            return [closing.OpenLedger(name, None) for name in _CLOSE_LEDGERS]

    @staticmethod
    def _close_period(value: str) -> tuple[date, date]:
        start, separator, end = str(value).partition(":")
        if not separator:
            raise ValidationError("close_key must be period_start:period_end", field_name="close_key")
        period = parse_date(start, "close_key"), parse_date(end, "close_key")
        if period[1] <= period[0]:
            raise ValidationError("close_key must be period_start:period_end", field_name="close_key")
        return period

    def _close_detail(self, view: closing.CloseView, context: ActorContext) -> dict[str, Any]:
        reported = {row["ledger"] for row in view.ledgers}
        return {
            **self._close_summary(view),
            "blockers": view.blockers,
            "ledgers": view.ledgers,
            "ledgers_not_connected": [name for name in _CLOSE_LEDGERS if name not in reported],
            "totals": view.control()["totals"],
            "journals": [{"id": row.id, "source_type": row.source_type, "source_id": row.source_id,
                          "accounting_date": wire_date(row.accounting_date), "receipt": receipt}
                         for row, receipt in view.receipts],
            "control_sha256": view.control_sha256,
            "versions": [row.to_api() for row in view.versions],
            "allowed_actions": self._close_actions(view, context),
        }

    @staticmethod
    def _close_actions(view: closing.CloseView, context: ActorContext) -> list[str]:
        ready = view.state in {"open_items", "ready_for_export", "export_pending", "approval_pending"} and view.current is None
        return ["approve_period_close"] if ready and FINANCE_CHECKER in context.roles and context.actor_id not in view.preparers else []

    def get_period_close(self, context: ActorContext, key: str, *, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        start, end = self._close_period(key)
        correlation_id = self._correlation(correlation_id)
        others = self._other_ledgers(context.tenant_id, start, end)

        def query(state: StoreState) -> ServiceResponse:
            view = self._close_view(state, context.tenant_id, start, end, others)
            self._audit(state, context, "get_period_close", "period_close", view.current.id if view.current else None,
                        correlation_id, "success", "internal")
            return ServiceResponse(self._close_detail(view, context))

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def approve_period_close(self, context: ActorContext, key: str, body: dict[str, Any], *, idempotency_key: str,
                             correlation_id: str | None = None) -> ServiceResponse:
        """Lock one version of the period. Open items stay open; the checker has to say why each one may wait."""
        self._authorize(context, {FINANCE_CHECKER})
        self._body(body, {"control_sha256", "disclosures", "reason_code", "review_evidence_id"},
                   {"control_sha256", "disclosures", "reason_code", "review_evidence_id"})
        start, end = self._close_period(key)
        review_evidence_id = require_uuid(body["review_evidence_id"], "review_evidence_id")
        if not self.evidence.exists(context.tenant_id, review_evidence_id):
            raise ValidationError("review_evidence_id does not exist", code="evidence_not_found", field_name="review_evidence_id")
        if not isinstance(body["disclosures"], list) or len(body["disclosures"]) > 20:
            raise ValidationError("disclosures must be a list", field_name="disclosures")
        disclosures: dict[str, dict[str, Any]] = {}
        for index, row in enumerate(body["disclosures"]):
            self._body(row, {"ledger", "treatment", "reason_code"}, {"ledger", "treatment", "reason_code"})
            if row["treatment"] not in {"disclosed_open", "accrual_required"} or row["ledger"] in disclosures:
                raise ValidationError("one treatment per open ledger is required", field_name=f"disclosures.{index}")
            disclosures[str(row["ledger"])] = {name: str(row[name])[:80] for name in ("ledger", "treatment", "reason_code")}
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        others = self._other_ledgers(context.tenant_id, start, end)

        def mutate(state: StoreState) -> _Outcome:
            view = self._close_view(state, context.tenant_id, start, end, others)
            if context.actor_id in view.preparers:
                raise ForbiddenError("the approver must differ from the people who prepared this period", code="maker_checker_violation")
            if closing.locked_period(state, context.tenant_id, start, end):
                raise ConflictError("this period already has an approved close", code="period_closed")
            if view.blockers:
                raise ConflictError("this period has unresolved differences: " + ", ".join(view.blockers), code="period_close_blocked")
            if view.state == "revenue_pending":
                raise ConflictError("revenue for this period is not posted yet", code="period_revenue_pending")
            if view.control_sha256 != body["control_sha256"]:
                raise ConflictError("the figures changed; review the period again", code="period_close_stale")
            if set(disclosures) != set(view.open_ledgers):
                raise ConflictError("every open ledger needs a decision: " + ", ".join(view.open_ledgers), code="period_close_disclosure_required")
            self._add_close(state, PeriodClose(
                id=new_id(), tenant_id=context.tenant_id, period_start=start, period_end=end, close_version=1, kind="close",
                control=view.control(), control_sha256=view.control_sha256, disclosures=list(disclosures.values()), adjustments=[],
                reason_code=str(body["reason_code"])[:80], review_evidence_id=review_evidence_id, approved_by=context.actor_id,
                created_at=now,
            ))
            view = closing.evaluate(state, context.tenant_id, start, end, others=others)
            return _Outcome(self._close_detail(view, context), 200, "period_close", view.current.id, None)

        return self._run_command(context, "approve_period_close", idempotency_key, {"close_key": key, **body}, correlation_id, mutate)

    @staticmethod
    def _add_close(state: StoreState, row: PeriodClose) -> None:
        state.period_closes[(row.tenant_id, row.id)] = row

    def _append_close_version(self, state: StoreState, context: ActorContext, close: PeriodClose, adjustment: dict[str, Any],
                              reason_code: str, evidence_id: str, now: datetime) -> None:
        """The locked figures stay as approved. The new version adds what was corrected later and where it was booked."""
        latest = max((row for (tenant, _), row in state.period_closes.items() if tenant == context.tenant_id
                      and (row.period_start, row.period_end) == (close.period_start, close.period_end)), key=lambda row: row.close_version)
        self._add_close(state, replace(
            latest, id=new_id(), close_version=latest.close_version + 1, kind="correction", previous_id=latest.id,
            adjustments=[*latest.adjustments, adjustment], reason_code=reason_code, review_evidence_id=evidence_id,
            approved_by=context.actor_id, created_at=now,
        ))

    # ---- corrections of a closed period --------------------------------------

    def list_period_corrections(self, context: ActorContext, *, state_filter: str | None = None, cursor: str | None = None,
                                limit: int = 50, as_of: datetime | None = None, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        self._validate_finance_list_filters(state_filter, _CORRECTION_STATES, None, None, limit)
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()

        def query(state: StoreState) -> ServiceResponse:
            rows = sorted((row for (tenant, _), row in state.period_corrections.items()
                           if tenant == context.tenant_id and row.created_at <= snapshot_at
                           and (state_filter is None or row.status == state_filter)
                           and (cursor is None or row.id > cursor)), key=lambda row: row.id)
            page = rows[:limit]
            self._audit(state, context, "list_period_corrections", "period_correction", None, correlation_id, "success", "internal")
            return ServiceResponse({
                "items": [row.to_api(self._correction_actions(row, context)) for row in page],
                "next_cursor": page[-1].id if len(rows) > limit else None,
                "as_of": wire_time(snapshot_at),
                "total_estimate": len(rows),
            })

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def request_period_correction(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str,
                                  correlation_id: str | None = None) -> ServiceResponse:
        """Take back revenue that a closed period recognized by mistake, citing the original entry and new evidence."""
        self._authorize(context, {FINANCE_OPERATOR})
        fields = {"recognition_id", "amount", "reason_code", "evidence_asset_id"}
        self._body(body, fields, fields)
        recognition_id = require_uuid(body["recognition_id"], "recognition_id")
        evidence_id = require_uuid(body["evidence_asset_id"], "evidence_asset_id")
        amount, currency = parse_money(body["amount"], "amount")
        if amount <= 0:
            raise ValidationError("amount must be positive", field_name="amount")
        if not self.evidence.exists(context.tenant_id, evidence_id):
            raise ValidationError("evidence_asset_id does not exist", code="evidence_not_found", field_name="evidence_asset_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            original = state.revenue_recognitions.get((context.tenant_id, recognition_id))
            if original is None or original.reverses_id is not None:
                raise NotFoundError("original recognition was not found")
            if original.currency != currency:
                raise ValidationError("amount currency must match the original entry", field_name="amount")
            if amount > self._correctable(state, original):
                raise ConflictError("the correction exceeds what is left of the original entry", code="correction_exceeds_original")
            journal = state.journals[(context.tenant_id, state.journal_source_index[(context.tenant_id, "revenue", original.run_id)])]
            lock = closing.locked_period(state, context.tenant_id, journal.accounting_date, journal.accounting_date + timedelta(days=1))
            if lock is None:
                raise ConflictError("the original period is still open", code="period_not_closed")
            row = PeriodCorrection(
                id=new_id(), tenant_id=context.tenant_id, recognition_id=recognition_id, original_journal_id=journal.id, close_id=lock.id,
                amount=amount, currency=currency, reason_code=str(body["reason_code"])[:80], evidence_asset_id=evidence_id,
                prepared_by=context.actor_id, created_at=now, updated_at=now,
            )
            state.period_corrections[(context.tenant_id, row.id)] = row
            return _Outcome(row.to_api(self._correction_actions(row, context)), 201, "period_correction", row.id, row.version)

        return self._run_command(context, "request_period_correction", idempotency_key, body, correlation_id, mutate)

    def approve_period_correction(self, context: ActorContext, correction_id: str, body: dict[str, Any], *, expected_version: int | None,
                                  idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        correction_id = require_uuid(correction_id, "correction_id")
        self._authorize(context, {FINANCE_CHECKER})
        self._body(body, {"decision", "reason_code", "review_evidence_id", "accounting_date"}, {"decision", "reason_code", "review_evidence_id"})
        if body["decision"] not in {"approve", "reject"}:
            raise ValidationError("decision is not supported", field_name="decision")
        evidence_id = require_uuid(body["review_evidence_id"], "review_evidence_id")
        if not self.evidence.exists(context.tenant_id, evidence_id):
            raise ValidationError("review_evidence_id does not exist", code="evidence_not_found", field_name="review_evidence_id")
        chosen = parse_date(body["accounting_date"], "accounting_date") if body.get("accounting_date") else None
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            row = state.period_corrections.get((context.tenant_id, correction_id))
            if row is None:
                raise NotFoundError("period correction was not found")
            self._cas(row.version, expected_version)
            if row.prepared_by == context.actor_id:
                raise ForbiddenError("the approver must differ from the preparer", code="maker_checker_violation")
            if row.status != "review_pending":
                raise ConflictError("this correction was already decided", code="correction_not_pending")
            row.version += 1
            row.updated_at = now
            row.approved_by = context.actor_id
            if body["decision"] == "reject":
                row.status = "rejected"
                return _Outcome(row.to_api([]), 200, "period_correction", row.id, row.version)
            original = state.revenue_recognitions[(context.tenant_id, row.recognition_id)]
            if row.amount > self._correctable(state, original, ignoring=row.id):
                raise ConflictError("the correction exceeds what is left of the original entry", code="correction_exceeds_original")
            close = state.period_closes[(context.tenant_id, row.close_id)]
            row.accounting_date = self._adjustment_date(state, context.tenant_id, chosen, close.period_end)
            journal = self._post_journal(
                state, source_type="correction", source_id=row.id, prepared_by=row.prepared_by, approved_by=context.actor_id,
                lines=[JournalLine(1, "service_revenue", row.amount, Decimal("0")),
                       JournalLine(2, "deferred_revenue_liability", Decimal("0"), row.amount)],
                accounting_date=row.accounting_date, currency=row.currency, now=now, reverses_id=row.original_journal_id,
            )
            reversal = replace(
                original, id=new_id(), recognition_key=f"correction:{row.id}", recognized_at=now, untaxed_amount=-row.amount,
                confirmed_by=context.actor_id, commission_eligible=False, reverses_id=original.id,
            )
            state.revenue_recognitions[(context.tenant_id, reversal.id)] = reversal
            state.recognition_key_index[(context.tenant_id, reversal.recognition_key)] = reversal.id
            row.journal_id = journal.id
            row.status = "posted"
            self._append_close_version(state, context, close, {
                "type": "period_correction", "id": row.id, "journal_id": journal.id, "accounting_date": wire_date(row.accounting_date),
                "amount": money_to_api(-row.amount, row.currency),
            }, str(body["reason_code"])[:80], evidence_id, now)
            return _Outcome(row.to_api([]), 200, "period_correction", row.id, row.version)

        return self._run_command(context, "approve_period_correction", idempotency_key, {"correction_id": correction_id, **body}, correlation_id, mutate)

    @staticmethod
    def _correctable(state: StoreState, original: RevenueRecognition, *, ignoring: str | None = None) -> Decimal:
        """What neither a refund nor another correction has taken back yet."""
        tenant = original.tenant_id
        taken = -sum((row.untaxed_amount for (owner, _), row in state.revenue_recognitions.items()
                      if owner == tenant and row.reverses_id == original.id), Decimal("0"))
        pending = sum((row.amount for (owner, _), row in state.period_corrections.items()
                       if owner == tenant and row.recognition_id == original.id and row.status == "review_pending" and row.id != ignoring),
                      Decimal("0"))
        refunded = sum((item.earned_reversal_amount for (owner, _), refund in state.refunds.items()
                        if owner == tenant and refund.status != "rejected" for item in refund.allocations
                        if item.recognition_id == original.id), Decimal("0"))
        return original.untaxed_amount - taken - pending - refunded

    @staticmethod
    def _correction_actions(row: PeriodCorrection, context: ActorContext) -> list[str]:
        if row.status == "review_pending" and FINANCE_CHECKER in context.roles and context.actor_id != row.prepared_by:
            return ["approve_period_correction"]
        return []

    def get_accounting_export(self, context: ActorContext, export_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        export_id = require_uuid(export_id, "export_id")
        self._authorize(context, {FINANCE_OPERATOR, FINANCE_CHECKER})
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            export = self._stored_export(state, context.tenant_id, export_id)
            self._audit(state, context, "get_accounting_export", "accounting_export", export.id, correlation_id, "success", "internal")
            return ServiceResponse(export.to_api(self._export_actions(export, context)), etag=self._etag(export.version))

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def acknowledge_accounting_export(self, context: ActorContext, export_id: str, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        export_id = require_uuid(export_id, "export_id")
        self._authorize(context, {ACCOUNTING_ADAPTER}, require_service=True)
        self._body(body, {"event_id", "external_batch_ref", "export_sha256", "status", "accepted_journal_ids", "rejected_journal_ids", "rejection_evidence_asset_id"}, {"event_id", "external_batch_ref", "export_sha256", "status", "accepted_journal_ids", "rejected_journal_ids", "rejection_evidence_asset_id"})
        event_id = require_uuid(body["event_id"], "event_id")
        export_sha256 = str(body["export_sha256"])
        if body["status"] not in _EXPORT_ACK_STATUS:
            raise ValidationError("status is not supported", field_name="status")
        accepted_ids = [require_uuid(item, "accepted_journal_ids") for item in body["accepted_journal_ids"]]
        rejected_ids = [require_uuid(item, "rejected_journal_ids") for item in body["rejected_journal_ids"]]
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            export = self._stored_export(state, context.tenant_id, export_id)
            if export.export_sha256 != export_sha256:
                raise ConflictError("export_sha256 does not match the prepared export", code="export_hash_mismatch")
            if event_id in export.applied_ack_event_ids:
                return _Outcome(export.to_api(self._export_actions(export, context)), 202, "accounting_export", export.id, export.version)
            export.version += 1
            export.updated_at = now
            export.applied_ack_event_ids.add(event_id)
            export.accepted_journal_ids |= set(accepted_ids)
            export.rejected_journal_ids |= set(rejected_ids)
            export.acknowledgement_ref = str(body["external_batch_ref"])[:160]
            if body["status"] == "rejected":
                export.status = "failed"
            elif set(export.journal_ids) <= export.accepted_journal_ids and not export.rejected_journal_ids:
                export.status = "acknowledged"
            else:
                export.status = "partially_acknowledged"
            self._emit(
                state,
                event_type="finance.accounting_export_acknowledged",
                tenant_id=context.tenant_id,
                aggregate_type="accounting_export",
                aggregate_id=export.id,
                aggregate_version=export.version,
                correlation_id=correlation_id,
                idempotency_key=f"{idempotency_key}:export-ack",
                classification="internal",
                payload={"export_id": export.id, "status": body["status"], "acknowledgement_id": new_id(), "export_sha256": export.export_sha256},
                now=now,
            )
            return _Outcome(export.to_api(self._export_actions(export, context)), 202, "accounting_export", export.id, export.version)

        return self._run_command(context, "acknowledge_accounting_export", idempotency_key, {"export_id": export_id, **body}, correlation_id, mutate)

    # ======================================================================
    # UC-M14-D: audit, evidence, legal hold and control exceptions
    # ======================================================================

    def list_audit_events(self, context: ActorContext, *, cursor: str | None = None, limit: int = 50, as_of: datetime | None = None, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {INTERNAL_AUDITOR, COMPLIANCE_REVIEWER})
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()
        can_see_restricted = not context.roles.isdisjoint({COMPLIANCE_REVIEWER, COMPLIANCE_SUPERVISOR})

        def query(state: StoreState) -> ServiceResponse:
            rows = sorted(
                (
                    item for item in state.audit_events
                    if item.tenant_id == context.tenant_id
                    and item.occurred_at <= snapshot_at
                    and (not cursor or item.id > cursor)
                ),
                key=lambda item: item.id,
            )
            page = rows[: limit]
            items = []
            for item in page:
                if item.classification == "aml_restricted" and not can_see_restricted:
                    # mask the specific target too, but the wire aggregate_id stays a non-null
                    # uuid (self-reference) rather than null, matching the AuditEvent schema.
                    items.append({**item.to_api(), "action": "restricted", "aggregate_id": item.id, "evidence_asset_ids": []})
                else:
                    items.append(item.to_api())
            self._audit(state, context, "list_audit_events", "audit_event", None, correlation_id, "success", "internal")
            return ServiceResponse({"items": items, "next_cursor": page[-1].id if len(rows) > limit else None, "as_of": wire_time(snapshot_at), "total_estimate": len(rows)})

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    def create_evidence_export(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {INTERNAL_AUDITOR})
        self._body(body, {"scope", "subject_id", "purpose", "include_restricted_aml", "approval_record_id", "expires_at"}, {"scope", "subject_id", "purpose", "include_restricted_aml", "approval_record_id", "expires_at"})
        scope = body["scope"]
        if scope not in {"customer", "application", "contract", "publication", "commission_run", "refund"}:
            raise ValidationError("scope is not supported", field_name="scope")
        subject_id = require_uuid(body["subject_id"], "subject_id")
        if body["purpose"] not in {"internal_audit", "regulatory_exam", "complaint_investigation", "litigation"}:
            raise ValidationError("purpose is not supported", field_name="purpose")
        include_restricted = body["include_restricted_aml"]
        if not isinstance(include_restricted, bool):
            raise ValidationError("include_restricted_aml must be a boolean", field_name="include_restricted_aml")
        if include_restricted and context.roles.isdisjoint({COMPLIANCE_REVIEWER, COMPLIANCE_SUPERVISOR}):
            raise ForbiddenError("restricted evidence requires compliance clearance", code="restricted_evidence_forbidden")
        approval_record_id = require_uuid(body["approval_record_id"], "approval_record_id")
        if not self.evidence.exists(context.tenant_id, approval_record_id):
            raise ValidationError("approval_record_id does not exist", code="evidence_not_found", field_name="approval_record_id")
        expires_at = parse_time(body["expires_at"], "expires_at")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            manifest = self._collect_evidence_refs(state, context.tenant_id, scope, subject_id)
            manifest_sha256 = canonical_hash([(e.ref_type, e.ref_id, e.sha256) for e in manifest])
            export_id = new_id()
            export = EvidenceExport(
                id=export_id,
                tenant_id=context.tenant_id,
                scope=scope,
                subject_id=subject_id,
                purpose=body["purpose"],
                include_restricted_aml=include_restricted,
                approval_record_id=approval_record_id,
                expires_at=expires_at,
                requester_id=context.actor_id,
                manifest=manifest,
                manifest_asset_id=new_id(),
                export_asset_id=new_id(),
                manifest_sha256=manifest_sha256,
                created_at=now,
                updated_at=now,
            )
            state.evidence_exports[(context.tenant_id, export_id)] = export
            return _Outcome(export.to_api([]), 202, "evidence_export", export_id, export.version)

        return self._run_command(context, "create_evidence_export", idempotency_key, body, correlation_id, mutate)

    def get_evidence_export(self, context: ActorContext, export_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        export_id = require_uuid(export_id, "export_id")
        self._authorize(context, {INTERNAL_AUDITOR})
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            export = state.evidence_exports.get((context.tenant_id, export_id))
            if export is None:
                raise NotFoundError("evidence export was not found")
            if export.include_restricted_aml and context.roles.isdisjoint({COMPLIANCE_REVIEWER, COMPLIANCE_SUPERVISOR}):
                raise ForbiddenError("restricted evidence requires compliance clearance", code="restricted_evidence_forbidden")
            self._audit(state, context, "get_evidence_export", "evidence_export", export.id, correlation_id, "success", "aml_restricted" if export.include_restricted_aml else "internal")
            return ServiceResponse(export.to_api([]), etag=self._etag(export.version))

        try:
            return self.repository.for_tenant(context.tenant_id).atomic(query)
        except ForbiddenError as exc:
            self._audit_failure(context, "get_evidence_export", correlation_id, exc.code)
            raise

    def create_legal_hold(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {COMPLIANCE_SUPERVISOR})
        self._body(body, {"scope", "subject_ids", "reason_code", "authority_evidence_asset_id", "review_due_at"}, {"scope", "subject_ids", "reason_code", "authority_evidence_asset_id", "review_due_at"})
        if body["scope"] not in {"customer", "contract", "publication", "commission_run", "refund", "record_set"}:
            raise ValidationError("scope is not supported", field_name="scope")
        raw_ids = body["subject_ids"]
        if not isinstance(raw_ids, list) or not 1 <= len(raw_ids) <= 1000:
            raise ValidationError("subject_ids must contain 1 to 1000 items", field_name="subject_ids")
        subject_ids = [require_uuid(item, "subject_ids") for item in raw_ids]
        authority_evidence_asset_id = require_uuid(body["authority_evidence_asset_id"], "authority_evidence_asset_id")
        if not self.evidence.exists(context.tenant_id, authority_evidence_asset_id):
            raise ValidationError("authority_evidence_asset_id does not exist", code="evidence_not_found", field_name="authority_evidence_asset_id")
        review_due_at = parse_time(body["review_due_at"], "review_due_at")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            hold_id = new_id()
            hold = LegalHold(
                id=hold_id,
                tenant_id=context.tenant_id,
                scope=body["scope"],
                subject_ids=subject_ids,
                reason_code=str(body["reason_code"])[:80],
                authority_evidence_asset_id=authority_evidence_asset_id,
                created_by=context.actor_id,
                review_due_at=review_due_at,
                created_at=now,
                updated_at=now,
            )
            state.legal_holds[(context.tenant_id, hold_id)] = hold
            self._emit(
                state,
                event_type="audit.legal_hold_changed",
                tenant_id=context.tenant_id,
                aggregate_type="legal_hold",
                aggregate_id=hold_id,
                aggregate_version=1,
                correlation_id=correlation_id,
                idempotency_key=f"{idempotency_key}:legal-hold-created",
                classification="internal",
                payload={"legal_hold_id": hold_id, "state": "active", "scope": hold.scope},
                now=now,
            )
            return _Outcome(hold.to_api(self._legal_hold_actions(hold, context)), 201, "legal_hold", hold_id, hold.version)

        return self._run_command(context, "create_legal_hold", idempotency_key, body, correlation_id, mutate)

    def release_legal_hold(self, context: ActorContext, hold_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        hold_id = require_uuid(hold_id, "hold_id")
        self._authorize(context, {COMPLIANCE_SUPERVISOR})
        self._body(body, {"reason_code", "release_authority_evidence_id", "independent_approver_id", "effective_at"}, {"reason_code", "release_authority_evidence_id", "independent_approver_id", "effective_at"})
        release_authority_evidence_id = require_uuid(body["release_authority_evidence_id"], "release_authority_evidence_id")
        if not self.evidence.exists(context.tenant_id, release_authority_evidence_id):
            raise ValidationError("release_authority_evidence_id does not exist", code="evidence_not_found", field_name="release_authority_evidence_id")
        independent_approver_id = require_uuid(body["independent_approver_id"], "independent_approver_id")
        effective_at = parse_time(body["effective_at"], "effective_at")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            hold = state.legal_holds.get((context.tenant_id, hold_id))
            if hold is None:
                raise NotFoundError("legal hold was not found")
            self._cas(hold.version, expected_version)
            if context.actor_id == hold.created_by:
                raise ForbiddenError("release requires an actor independent of the hold creator", code="legal_hold_release_requires_independent_actor")
            if hold.status != "active":
                raise ConflictError("legal hold is not active", code="legal_hold_not_active")
            hold.version += 1
            hold.updated_at = now
            hold.status = "released"
            hold.released_by = context.actor_id
            hold.released_reason_code = str(body["reason_code"])[:80]
            hold.released_at = effective_at
            self._emit(
                state,
                event_type="audit.legal_hold_changed",
                tenant_id=context.tenant_id,
                aggregate_type="legal_hold",
                aggregate_id=hold_id,
                aggregate_version=hold.version,
                correlation_id=correlation_id,
                idempotency_key=f"{idempotency_key}:legal-hold-released",
                classification="internal",
                payload={"legal_hold_id": hold_id, "state": "released", "scope": hold.scope},
                now=now,
            )
            return _Outcome(hold.to_api(self._legal_hold_actions(hold, context)), 200, "legal_hold", hold_id, hold.version)

        return self._run_command(context, "release_legal_hold", idempotency_key, {"hold_id": hold_id, **body}, correlation_id, mutate)

    def record_control_exception(self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize(context, {INTERNAL_AUDITOR})
        self._body(body, {"control_code", "severity", "description", "evidence_asset_ids", "remediation_owner_id", "due_at"}, {"control_code", "severity", "description", "evidence_asset_ids", "remediation_owner_id", "due_at"})
        if body["severity"] not in {"low", "medium", "high", "critical"}:
            raise ValidationError("severity is not supported", field_name="severity")
        raw_ids = body["evidence_asset_ids"]
        if not isinstance(raw_ids, list) or not 1 <= len(raw_ids) <= 50:
            raise ValidationError("evidence_asset_ids must contain 1 to 50 items", field_name="evidence_asset_ids")
        evidence_asset_ids = [require_uuid(item, "evidence_asset_ids") for item in raw_ids]
        for asset_id in evidence_asset_ids:
            if not self.evidence.exists(context.tenant_id, asset_id):
                raise ValidationError("evidence_asset_ids contains an unknown asset", code="evidence_not_found", field_name="evidence_asset_ids")
        remediation_owner_id = require_uuid(body["remediation_owner_id"], "remediation_owner_id")
        due_at = parse_time(body["due_at"], "due_at")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            exception_id = new_id()
            exception = ControlException(
                id=exception_id,
                tenant_id=context.tenant_id,
                control_code=str(body["control_code"])[:80],
                severity=body["severity"],
                description=str(body["description"])[:4000],
                evidence_asset_ids=evidence_asset_ids,
                remediation_owner_id=remediation_owner_id,
                due_at=due_at,
                created_by=context.actor_id,
                created_at=now,
                updated_at=now,
            )
            state.control_exceptions[(context.tenant_id, exception_id)] = exception
            return _Outcome(exception.to_api(self._control_exception_actions(exception, context)), 201, "control_exception", exception_id, exception.version, classification="internal")

        return self._run_command(context, "record_control_exception", idempotency_key, body, correlation_id, mutate)

    def act_on_control_exception(self, context: ActorContext, exception_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        exception_id = require_uuid(exception_id, "exception_id")
        self._authorize(context, {CONTROL_REMEDIATION_OWNER, INTERNAL_AUDITOR})
        self._body(body, {"action", "reason_code", "evidence_asset_ids", "note"}, {"action", "reason_code", "evidence_asset_ids"})
        if body["action"] not in _CONTROL_ACTIONS:
            raise ValidationError("action is not supported", field_name="action")
        raw_ids = body["evidence_asset_ids"]
        if not isinstance(raw_ids, list) or not 1 <= len(raw_ids) <= 50:
            raise ValidationError("evidence_asset_ids must contain 1 to 50 items", field_name="evidence_asset_ids")
        evidence_asset_ids = [require_uuid(item, "evidence_asset_ids") for item in raw_ids]
        for asset_id in evidence_asset_ids:
            if not self.evidence.exists(context.tenant_id, asset_id):
                raise ValidationError("evidence_asset_ids contains an unknown asset", code="evidence_not_found", field_name="evidence_asset_ids")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            exception = state.control_exceptions.get((context.tenant_id, exception_id))
            if exception is None:
                raise NotFoundError("control exception was not found")
            self._cas(exception.version, expected_version)
            action = body["action"]
            exception.version += 1
            exception.updated_at = now
            if action == "add_remediation_evidence":
                if context.actor_id != exception.remediation_owner_id:
                    raise ForbiddenError("only the remediation owner may add remediation evidence", code="not_remediation_owner")
                if exception.status not in {"open", "remediating", "reopened"}:
                    raise ConflictError("control exception is not open for remediation", code="control_exception_not_open")
                exception.evidence_asset_ids = exception.evidence_asset_ids + evidence_asset_ids
                exception.status = "remediating"
            elif action == "request_closure":
                if context.actor_id != exception.remediation_owner_id:
                    raise ForbiddenError("only the remediation owner may request closure", code="not_remediation_owner")
                if exception.status not in {"open", "remediating"}:
                    raise ConflictError("control exception is not ready to request closure", code="control_exception_not_remediating")
                exception.status = "ready_for_review"
            elif action == "approve_closure":
                if INTERNAL_AUDITOR not in context.roles or context.actor_id == exception.remediation_owner_id:
                    raise ForbiddenError("closure requires an independent internal auditor", code="maker_checker_violation")
                if exception.status != "ready_for_review":
                    raise ConflictError("control exception is not awaiting review", code="control_exception_not_ready_for_review")
                exception.status = "closed"
                exception.closed_by = context.actor_id
                exception.closure_evidence_id = evidence_asset_ids[0]
            elif action == "reject_closure":
                if INTERNAL_AUDITOR not in context.roles:
                    raise ForbiddenError("only an internal auditor may reject closure", code="forbidden")
                if exception.status != "ready_for_review":
                    raise ConflictError("control exception is not awaiting review", code="control_exception_not_ready_for_review")
                exception.status = "remediating"
            else:  # reopen
                if INTERNAL_AUDITOR not in context.roles:
                    raise ForbiddenError("only an internal auditor may reopen a control exception", code="forbidden")
                if exception.status != "closed":
                    raise ConflictError("only a closed control exception can be reopened", code="control_exception_not_closed")
                exception.status = "reopened"
                exception.closed_by = None
                exception.closure_evidence_id = None
            return _Outcome(exception.to_api(self._control_exception_actions(exception, context)), 200, "control_exception", exception.id, exception.version, classification="internal")

        return self._run_command(context, "act_on_control_exception", idempotency_key, {"exception_id": exception_id, **body}, correlation_id, mutate)

    # ======================================================================
    # Legal-hold aware purge evaluation (used by the scheduled purge worker)
    # ======================================================================

    def evaluate_purge_candidate(self, context: ActorContext, scope: str, subject_id: str, *, correlation_id: str | None = None) -> dict[str, Any]:
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> dict[str, Any]:
            active_hold = next(
                (
                    hold for (tenant, _), hold in state.legal_holds.items()
                    if tenant == context.tenant_id and hold.status == "active" and hold.scope == scope and subject_id in hold.subject_ids
                ),
                None,
            )
            if active_hold:
                self._audit(state, context, "purge_skip", "legal_hold", active_hold.id, correlation_id, "denied", "internal")
                return {"action": "skip", "reason_code": "legal_hold_active", "hold_id": active_hold.id}
            self._audit(state, context, "purge_eligible", scope, subject_id, correlation_id, "success", "internal")
            return {"action": "eligible_for_delete", "reason_code": "no_active_hold"}

        return self.repository.for_tenant(context.tenant_id).atomic(query)

    # ======================================================================
    # Consumer-side event application (idempotent inbox)
    # ======================================================================

    def apply_application_company_decided(self, envelope: dict[str, Any]) -> dict[str, Any]:
        return self._apply_event(envelope, "application.company_decided", self._project_company_decided)

    def apply_contract_effective(self, envelope: dict[str, Any]) -> dict[str, Any]:
        return self._apply_event(envelope, "contract.effective", self._project_contract_effective)

    def apply_renewal_instruction_recorded(self, envelope: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(envelope, dict) or envelope.get("event_type") != _RENEWAL_EVENT:
            raise ValidationError("invalid renewal event", code="event_schema_invalid")
        try:
            _event_catalog().validate(envelope)
        except PlatformError as exc:
            if exc.code != "EVENT_SCHEMA_VALIDATION_FAILED":
                raise
            raise ValidationError("invalid renewal event", code="event_schema_invalid") from exc
        payload = envelope["payload"]
        if canonical_hash(payload) != envelope["payload_sha256"]:
            raise ConflictError("event payload hash is invalid", code="event_payload_hash_invalid")
        contract_id = require_uuid(payload["contract_id"], "contract_id")
        service_ids = tuple(require_uuid(value, "contract_service_ids") for value in payload["contract_service_ids"])
        recorded = parse_time(payload["recorded_at"], "recorded_at")
        ends = parse_time(payload["service_ends_at"], "service_ends_at")
        occurred = parse_time(envelope["occurred_at"], "occurred_at")
        emitted = parse_time(envelope["emitted_at"], "emitted_at")
        if (require_uuid(envelope["aggregate_id"], "aggregate_id") != contract_id
                or len(set(service_ids)) != len(service_ids)
                or any(type(envelope[field]) is not int for field in ("sequence_no", "aggregate_version"))
                or not (recorded < ends and recorded <= occurred <= emitted)):
            raise ValidationError("inconsistent renewal event", code="event_schema_invalid")
        notice = RenewalInstructionNotice(
            contract_id, require_uuid(payload["customer_id"], "customer_id"), service_ids,
            payload["decision"], ends, recorded, envelope["aggregate_version"],
        )
        event_id = require_uuid(envelope["event_id"], "event_id")

        def project(state: StoreState, tenant_id: str, _payload: dict[str, Any], _now: datetime) -> None:
            # M02 may record this before contract.effective. Never create or activate a contract here.
            # M02 records the entire period. Reordering the same services is valid.
            for (tenant, _), prior in state.renewal_notices.items():
                if (tenant == tenant_id and prior.contract_id == contract_id
                        and prior.service_ends_at == ends and set(prior.contract_service_ids) != set(service_ids)):
                    raise ConflictError("renewal service mismatch", code="renewal_service_mismatch")
            state.renewal_notices[tenant_id, event_id] = notice

        return self._apply_event({**envelope, "aggregate_id": contract_id}, _RENEWAL_EVENT, project)

    def apply_contract_terminated(self, envelope: dict[str, Any]) -> dict[str, Any]:
        return self._apply_event(envelope, "contract.terminated", self._project_contract_terminated)

    def apply_contract_service_ended(self, envelope: dict[str, Any]) -> dict[str, Any]:
        return self._apply_event(envelope, "contract.service_ended", self._project_contract_service_ended)

    def apply_commission_run_approved(self, envelope: dict[str, Any]) -> dict[str, Any]:
        return self._apply_event(envelope, "commission.run_approved", self._project_commission_run_approved)

    def apply_commission_adjustment_recorded(self, envelope: dict[str, Any]) -> dict[str, Any]:
        return self._apply_event(envelope, "commission.adjustment_recorded", self._project_commission_adjustment_recorded)

    def apply_accounting_export_acknowledged(self, envelope: dict[str, Any]) -> dict[str, Any]:
        return self._apply_event(envelope, "finance.accounting_export_acknowledged", lambda state, tenant, payload, now: None)

    def apply_legal_hold_changed(self, envelope: dict[str, Any]) -> dict[str, Any]:
        return self._apply_event(envelope, "audit.legal_hold_changed", self._project_legal_hold_changed)

    def _apply_event(self, envelope: dict[str, Any], expected_type: str, project: Callable[[StoreState, str, dict[str, Any], datetime], None]) -> dict[str, Any]:
        if envelope.get("event_type") != expected_type:
            raise ValidationError(f"envelope event_type must be {expected_type}", field_name="event_type")
        for field_name in ("event_id", "tenant_id", "payload", "aggregate_id", "sequence_no", "producer"):
            if field_name not in envelope:
                raise ValidationError(f"envelope is missing {field_name}", field_name=field_name)
        tenant_id = require_uuid(envelope["tenant_id"], "tenant_id")
        event_id = require_uuid(envelope["event_id"], "event_id")
        producer = str(envelope["producer"])
        payload = envelope["payload"]
        if not isinstance(payload, dict):
            raise ValidationError("payload must be an object", field_name="payload")
        payload_sha256 = canonical_hash(payload)
        now = self._clock()

        aggregate_id = str(envelope["aggregate_id"])
        sequence_no = int(envelope["sequence_no"])
        version = envelope.get("aggregate_version")

        def receipt(status: str, code: str) -> InboxReceipt:
            return InboxReceipt(tenant_id, "M14", producer, event_id, expected_type, payload_sha256,
                                aggregate_id, sequence_no, status, code, now if status == "applied" else None, version)

        def mutate(state: StoreState) -> dict[str, Any]:
            key = (tenant_id, "M14", producer, event_id)
            previous = state.inbox.get(key)
            if previous is not None:
                if previous.payload_sha256 != payload_sha256:
                    raise ConflictError("inbox payload conflict for a previously applied event", code="inbox_payload_conflict")
                if _RENEWAL_EVENT in (expected_type, previous.event_type) and (
                    previous.event_type, previous.aggregate_id, previous.sequence_no, previous.aggregate_version
                ) != (expected_type, aggregate_id, sequence_no, version):
                    raise ConflictError("inbox event identity changed", code="inbox_event_conflict")
                if previous.status != "retry":
                    return {"status": "duplicate"}

            if expected_type in (_RENEWAL_EVENT, "contract.effective", "contract.terminated", "contract.service_ended"):
                self._validate_contract_binding(state, tenant_id, expected_type, aggregate_id, payload)

            latest = max(
                (
                    row for row in state.inbox.values()
                    if row.tenant_id == tenant_id and row.producer == producer and row.aggregate_id == aggregate_id
                    and row.status == "applied" and row.result_code != "stale_sequence_ignored"
                ),
                key=lambda row: row.sequence_no, default=None,
            )
            last_sequence = latest.sequence_no if latest else 0
            if is_sequence_gap("M14", envelope, last_sequence):
                state.inbox[key] = receipt("retry", "sequence_gap")
                return {"status": "retry", "result_code": "sequence_gap"}
            if sequence_no <= last_sequence:
                state.inbox[key] = receipt("applied", "stale_sequence_ignored")
                return {"status": "applied", "result_code": "stale_sequence_ignored"}
            if (expected_type == _RENEWAL_EVENT and latest and latest.aggregate_version is not None
                    and version <= latest.aggregate_version):
                raise ConflictError("renewal contract version did not advance", code="renewal_version_conflict")

            project(state, tenant_id, payload, now)
            state.inbox[key] = receipt("applied", "applied")
            return {"status": "applied", "result_code": "applied"}

        return self.repository.for_tenant(tenant_id).atomic(mutate)

    @staticmethod
    def _validate_contract_binding(state: StoreState, tenant_id: str, kind: str, aggregate_id: str,
                                   payload: dict[str, Any]) -> None:
        contract = require_uuid(payload["contract_id"], "contract_id")
        customer = require_uuid(payload["customer_id"], "customer_id")
        snapshot = state.contracts.get((tenant_id, contract))
        if snapshot and snapshot.customer_id and snapshot.customer_id != customer:
            raise ConflictError("renewal customer mismatch", code="renewal_customer_mismatch")

        # Service-end events have their own sequence and may arrive before activation.
        services = set()
        if kind == "contract.service_ended":
            service = require_uuid(payload["contract_service_id"], "contract_service_id")
            if aggregate_id != service:
                raise ConflictError("service stream mismatch", code="renewal_service_mismatch")
            services.add(service)
        elif kind == _RENEWAL_EVENT:
            services.update(require_uuid(value, "contract_service_ids") for value in payload["contract_service_ids"])
        for (tenant, _), prior in state.renewal_notices.items():
            if tenant != tenant_id:
                continue
            if prior.contract_id == contract:
                if prior.customer_id != customer:
                    raise ConflictError("renewal customer mismatch", code="renewal_customer_mismatch")
            elif not services.isdisjoint(prior.contract_service_ids):
                raise ConflictError("renewal service mismatch", code="renewal_service_mismatch")
        if services and any(tenant == tenant_id and other != contract and not services.isdisjoint(row.ended_services)
                            for (tenant, other), row in state.contracts.items()):
            raise ConflictError("renewal service mismatch", code="renewal_service_mismatch")

    @staticmethod
    def _project_company_decided(state: StoreState, tenant_id: str, payload: dict[str, Any], now: datetime) -> None:
        if payload.get("decision") == "accept" and payload.get("contract_id"):
            contract_id = require_uuid(payload["contract_id"], "contract_id")
            snapshot = state.contracts.setdefault((tenant_id, contract_id), ContractSnapshot(contract_id=contract_id))
            snapshot.accepted = True

    @staticmethod
    def _project_contract_effective(state: StoreState, tenant_id: str, payload: dict[str, Any], now: datetime) -> None:
        contract_id = require_uuid(payload["contract_id"], "contract_id")
        snapshot = state.contracts.setdefault((tenant_id, contract_id), ContractSnapshot(contract_id=contract_id))
        snapshot.customer_id = require_uuid(payload["customer_id"], "customer_id")
        snapshot.effective_at = parse_time(payload["effective_at"], "effective_at")
        snapshot.service_starts_at = parse_time(payload["service_starts_at"], "service_starts_at")
        snapshot.service_ends_at = parse_time(payload["service_ends_at"], "service_ends_at")

    @staticmethod
    def _project_contract_terminated(state: StoreState, tenant_id: str, payload: dict[str, Any], now: datetime) -> None:
        contract_id = require_uuid(payload["contract_id"], "contract_id")
        snapshot = state.contracts.setdefault((tenant_id, contract_id), ContractSnapshot(contract_id=contract_id))
        snapshot.terminated_at = parse_time(payload["terminated_at"], "terminated_at")
        snapshot.refund_evaluation_required = bool(payload.get("refund_evaluation_required", False))

    @staticmethod
    def _project_contract_service_ended(state: StoreState, tenant_id: str, payload: dict[str, Any], now: datetime) -> None:
        contract_id = require_uuid(payload["contract_id"], "contract_id")
        snapshot = state.contracts.setdefault((tenant_id, contract_id), ContractSnapshot(contract_id=contract_id))
        snapshot.customer_id = require_uuid(payload["customer_id"], "customer_id")
        snapshot.ended_services[str(payload["contract_service_id"])] = parse_time(payload["ended_at"], "ended_at")

    @staticmethod
    def _project_commission_run_approved(state: StoreState, tenant_id: str, payload: dict[str, Any], now: datetime) -> None:
        state.approved_commission_runs[(tenant_id, str(payload["run_id"]))] = payload

    @staticmethod
    def _project_commission_adjustment_recorded(state: StoreState, tenant_id: str, payload: dict[str, Any], now: datetime) -> None:
        state.commission_adjustment_receipts[(tenant_id, str(payload["adjustment_id"]))] = payload

    @staticmethod
    def _project_legal_hold_changed(state: StoreState, tenant_id: str, payload: dict[str, Any], now: datetime) -> None:
        # M14 both produces and consumes this event (self-loop) so a redelivered or
        # out-of-process replay stays idempotent; the originating create/release
        # command already committed the authoritative row in the same transaction.
        hold_id = require_uuid(payload["legal_hold_id"], "legal_hold_id")
        hold = state.legal_holds.get((tenant_id, hold_id))
        if hold is not None:
            hold.status = payload["state"]

    # ======================================================================
    # Internal helpers
    # ======================================================================

    def _run_command(self, context: ActorContext, operation: str, key: str, request: dict[str, Any], correlation_id: str,
                     mutate: Callable[[StoreState], _Outcome], *,
                     before_replay: Callable[[StoreState], None] | None = None) -> ServiceResponse:
        if not _KEY_RE.fullmatch(key):
            raise ValidationError("Idempotency-Key must match the published contract", field_name="Idempotency-Key")
        fingerprint = canonical_hash(request)
        receipt_key = (context.tenant_id, context.actor_id, operation, key)

        def transaction(state: StoreState) -> tuple[_Outcome, bool]:
            if before_replay:
                before_replay(state)
            receipt = state.idempotency.get(receipt_key)
            if receipt:
                if receipt.request_sha256 != fingerprint:
                    raise ConflictError("Idempotency-Key was already used with a different payload", code="idempotency_conflict")
                return _Outcome(receipt.response_value, receipt.response_status, "replay", None, None, error=receipt.error), True
            outcome = mutate(state)
            self._audit(state, context, operation, outcome.aggregate_type, outcome.aggregate_id, correlation_id, "failed" if outcome.error else "success", outcome.classification, outcome.error.code if outcome.error else None)
            state.idempotency[receipt_key] = IdempotencyReceipt(
                tenant_id=context.tenant_id,
                actor_id=context.actor_id,
                operation=operation,
                key=key,
                request_sha256=fingerprint,
                response_status=outcome.status,
                response_value=outcome.value,
                error=outcome.error,
                completed_at=self._clock(),
            )
            return outcome, False

        try:
            outcome, replayed = self.repository.for_tenant(context.tenant_id).atomic(transaction)
        except DomainError as exc:
            self._audit_failure(context, operation, correlation_id, exc.code)
            raise
        if outcome.error:
            raise outcome.error
        etag = self._etag(outcome.aggregate_version) if outcome.aggregate_version else None
        return ServiceResponse(outcome.value, outcome.status, etag, replayed)

    def _emit(
        self,
        state: StoreState,
        *,
        event_type: str,
        tenant_id: str,
        aggregate_type: str,
        aggregate_id: str,
        aggregate_version: int,
        correlation_id: str,
        idempotency_key: str,
        classification: str,
        payload: dict[str, Any],
        now: datetime,
        causation_id: str | None = None,
    ) -> None:
        sequence = 1 + max(
            (event.sequence_no for (tenant, _), event in state.outbox.items() if tenant == tenant_id and event.aggregate_type == aggregate_type and event.aggregate_id == aggregate_id),
            default=0,
        )
        event = OutboxEvent(
            event_id=new_id(),
            event_type=event_type,
            tenant_id=tenant_id,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            aggregate_version=aggregate_version,
            sequence_no=sequence,
            correlation_id=correlation_id,
            causation_id=causation_id,
            # Two people may send the same Idempotency-Key, but event keys are unique per producer.
            idempotency_key=canonical_hash([idempotency_key, aggregate_id, sequence]),
            classification=classification,
            payload=payload,
            occurred_at=now,
            emitted_at=now,
        )
        state.outbox[(tenant_id, event.event_id)] = event

    def _post_journal(
        self,
        state: StoreState,
        *,
        source_type: str,
        source_id: str,
        lines: list[JournalLine],
        prepared_by: str,
        approved_by: str,
        accounting_date: date,
        currency: str,
        now: datetime,
        reverses_id: str | None = None,
    ) -> Journal:
        debit_total = sum((line.debit for line in lines), Decimal("0"))
        credit_total = sum((line.credit for line in lines), Decimal("0"))
        if debit_total != credit_total:
            raise ConflictError("journal debit and credit totals must balance", code="journal_unbalanced")
        if approved_by == prepared_by:
            raise ConflictError("journal approval requires a different actor than preparation", code="maker_checker_violation")
        tenant_id = self._tenant_for_source(state, source_type, source_id)
        if not tenant_id:
            raise ValidationError("could not resolve tenant for journal posting")
        journal_id = new_id()
        journal_number = f"JNL-{journal_id[:10].upper()}"
        journal = Journal(
            id=journal_id,
            tenant_id=tenant_id,
            journal_number=journal_number,
            source_type=source_type,
            source_id=source_id,
            currency=currency,
            accounting_date=accounting_date,
            prepared_by=prepared_by,
            lines=lines,
            approved_by=approved_by,
            posted_at=now,
            reverses_id=reverses_id,
            created_at=now,
            updated_at=now,
        )
        state.journals[(tenant_id, journal_id)] = journal
        state.journal_number_index[(tenant_id, journal_number)] = journal_id
        state.journal_source_index[(tenant_id, source_type, source_id)] = journal_id
        return journal

    @staticmethod
    def _tenant_for_source(state: StoreState, source_type: str, source_id: str) -> str | None:
        if source_type == "revenue":
            run = next((r for (_, rid), r in state.revenue_runs.items() if rid == source_id), None)
            return run.tenant_id if run else None
        if source_type == "refund":
            refund = next((r for (_, rid), r in state.refunds.items() if rid == source_id), None)
            return refund.tenant_id if refund else None
        if source_type == "correction":
            return next((row.tenant_id for (_, uid), row in state.period_corrections.items() if uid == source_id), None)
        return None

    def _collect_evidence_refs(self, state: StoreState, tenant_id: str, scope: str, subject_id: str) -> list[EvidenceExportManifestEntry]:
        entries: list[EvidenceExportManifestEntry] = []
        for event in state.audit_events:
            if event.tenant_id == tenant_id and event.aggregate_id == subject_id:
                entries.append(EvidenceExportManifestEntry("audit_event", event.id, canonical_hash({"action": event.action, "outcome": event.outcome, "occurred_at": wire_time(event.occurred_at)}), event.occurred_at))
        if scope == "refund":
            refund = state.refunds.get((tenant_id, subject_id))
            if refund:
                entries.append(EvidenceExportManifestEntry("refund", refund.id, canonical_hash({"status": refund.status, "amount": str(refund.requested_amount)}), refund.updated_at))
        elif scope == "customer":
            for (tenant, _), payment in state.payments.items():
                if tenant == tenant_id and payment.customer_id == subject_id:
                    entries.append(EvidenceExportManifestEntry("payment", payment.id, canonical_hash({"status": payment.status, "amount": str(payment.amount)}), payment.updated_at))
            for (tenant, _), refund in state.refunds.items():
                if tenant == tenant_id and refund.customer_id == subject_id:
                    entries.append(EvidenceExportManifestEntry("refund", refund.id, canonical_hash({"status": refund.status}), refund.updated_at))
        entries.sort(key=lambda entry: (entry.ref_type, entry.ref_id))
        return entries

    # ---- authorization and validation --------------------------------------

    def _authorize(self, context: ActorContext, roles: set[str], *, require_service: bool = False) -> None:
        if require_service and context.principal_type != "service":
            raise ForbiddenError("this operation requires a service identity", code="service_identity_required")
        if context.roles.isdisjoint(roles):
            raise ForbiddenError("actor role is not permitted for this operation")

    @staticmethod
    def _validate_finance_list_filters(
        state_filter: str | None,
        allowed_states: set[str],
        period_start: date | None,
        period_end: date | None,
        limit: int,
    ) -> None:
        if state_filter is not None and state_filter not in allowed_states:
            raise ValidationError("state is not supported for this resource", field_name="state")
        if period_start is not None and period_end is not None and period_end <= period_start:
            raise ValidationError("period_end must be after period_start", field_name="period_end")
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")

    @staticmethod
    def _period_overlaps(
        item_start: date,
        item_end: date,
        period_start: date | None,
        period_end: date | None,
    ) -> bool:
        return (period_start is None or item_end > period_start) and (period_end is None or item_start < period_end)

    @staticmethod
    def _body(body: Any, allowed: set[str], required: set[str], min_properties: int = 0) -> None:
        if not isinstance(body, dict):
            raise ValidationError("request body must be an object")
        extra = set(body) - allowed
        missing = required - set(body)
        if extra:
            raise ValidationError(f"unsupported fields: {', '.join(sorted(extra))}", field_name=sorted(extra)[0])
        if missing:
            raise ValidationError(f"missing fields: {', '.join(sorted(missing))}", field_name=sorted(missing)[0])
        if len(body) < min_properties:
            raise ValidationError("request body has too few properties")

    @staticmethod
    def _cas(current: int, expected: int | None) -> None:
        if expected is None:
            raise PreconditionRequiredError("If-Match is required")
        if current != expected:
            raise StaleVersionError("resource version has changed", current_version=current)

    @staticmethod
    def _correlation(value: str | None) -> str:
        return require_uuid(value, "X-Correlation-Id") if value else new_id()

    @staticmethod
    def _etag(version: int) -> str:
        return f'"{version}"'

    @staticmethod
    def _placeholder_customer_id(tenant_id: str, application_id: str) -> str:
        from uuid import NAMESPACE_URL, uuid5

        return str(uuid5(NAMESPACE_URL, f"longhao:{tenant_id}:application-customer:{application_id}"))

    @staticmethod
    def _placeholder_application_id(payment_id: str) -> str:
        from uuid import NAMESPACE_URL, uuid5

        return str(uuid5(NAMESPACE_URL, f"longhao:unlinked-application:{payment_id}"))

    @staticmethod
    def _callback_receipt_api(receipt: dict[str, Any]) -> dict[str, Any]:
        return {
            "receipt_id": receipt["receipt_id"],
            "event_id": receipt["event_id"],
            "status": receipt["status"],
            "received_at": wire_time(receipt["received_at"]),
            "correlation_id": receipt["correlation_id"],
        }

    def _invoice_outcome(self, invoice: Invoice, context: ActorContext, status: int) -> _Outcome:
        return _Outcome(invoice.to_api(self._invoice_actions(invoice, context)), status, "invoice", invoice.id, invoice.version)

    @staticmethod
    def _invoice_actions(invoice: Invoice, context: ActorContext) -> list[str]:
        if invoice.status == "issued" and FINANCE_OPERATOR in context.roles:
            return ["create_payment_intent"]
        return []

    @staticmethod
    def _reconciliation_actions(item: ReconciliationItem, context: ActorContext) -> list[str]:
        if item.status != "resolved" and FINANCE_CHECKER in context.roles and context.actor_id != item.created_by:
            return ["resolve_reconciliation_item"]
        return []

    @staticmethod
    def _revenue_run_actions(run: RevenueRun, context: ActorContext) -> list[str]:
        if not run.dry_run and run.status in {"calculated", "review_pending"} and FINANCE_CHECKER in context.roles and context.actor_id != run.prepared_by:
            return ["approve_revenue_run"]
        return []

    @staticmethod
    def _refund_actions(refund: Refund, context: ActorContext) -> list[str]:
        actions: list[str] = []
        if refund.status == "approval_pending" and FINANCE_CHECKER in context.roles and context.actor_id != refund.prepared_by:
            actions.append("approve_refund")
        if refund.status in {"approved", "submitted", "reconciliation_required"} and REFUND_SERVICE in context.roles and context.principal_type == "service":
            actions.append("execute_refund")
        return actions

    @staticmethod
    def _export_actions(export: AccountingExport, context: ActorContext) -> list[str]:
        return []

    @staticmethod
    def _legal_hold_actions(hold: LegalHold, context: ActorContext) -> list[str]:
        if hold.status == "active" and COMPLIANCE_SUPERVISOR in context.roles and context.actor_id != hold.created_by:
            return ["release_legal_hold"]
        return []

    @staticmethod
    def _control_exception_actions(exception: ControlException, context: ActorContext) -> list[str]:
        actions: list[str] = []
        if exception.status in {"open", "remediating", "reopened"} and context.actor_id == exception.remediation_owner_id:
            actions.append("add_remediation_evidence")
        if exception.status in {"open", "remediating"} and context.actor_id == exception.remediation_owner_id:
            actions.append("request_closure")
        if exception.status == "ready_for_review" and INTERNAL_AUDITOR in context.roles and context.actor_id != exception.remediation_owner_id:
            actions.extend(["approve_closure", "reject_closure"])
        if exception.status == "closed" and INTERNAL_AUDITOR in context.roles:
            actions.append("reopen")
        return actions

    def _audit(self, state: StoreState, context: ActorContext, action: str, aggregate_type: str, aggregate_id: str | None, correlation_id: str, outcome: str, classification: str, reason_code: str | None = None) -> None:
        event_id = new_id()
        state.audit_events.append(
            ModuleAuditEvent(
                id=event_id,
                tenant_id=context.tenant_id,
                actor_id=context.actor_id,
                actor_type=context.principal_type,
                action=f"m14.{action}",
                aggregate_type=aggregate_type,
                # the wire AuditEvent.aggregate_id is a required UUID; list-level and
                # security-denial audits have no single target aggregate, so they
                # self-reference the audit event's own id rather than emitting null.
                aggregate_id=aggregate_id if aggregate_id is not None else event_id,
                occurred_at=self._clock(),
                correlation_id=correlation_id,
                outcome=outcome,
                classification=classification,
            )
        )

    def _audit_failure(self, context: ActorContext, action: str, correlation_id: str | None, reason_code: str) -> None:
        correlation = self._correlation(correlation_id)

        def record(state: StoreState) -> None:
            self._audit(state, context, action, "security", None, correlation, "denied", "internal", reason_code)

        self.repository.for_tenant(context.tenant_id).atomic(record)

    @staticmethod
    def _stored_reconciliation(state: StoreState, tenant_id: str, item_id: str) -> ReconciliationItem:
        item = state.reconciliation_items.get((tenant_id, item_id))
        if item is None:
            raise NotFoundError("reconciliation item was not found")
        return item

    @staticmethod
    def _stored_revenue_run(state: StoreState, tenant_id: str, run_id: str) -> RevenueRun:
        run = state.revenue_runs.get((tenant_id, run_id))
        if run is None:
            raise NotFoundError("revenue run was not found")
        return run

    @staticmethod
    def _stored_refund(state: StoreState, tenant_id: str, refund_id: str) -> Refund:
        refund = state.refunds.get((tenant_id, refund_id))
        if refund is None:
            raise NotFoundError("refund was not found")
        return refund

    @staticmethod
    def _stored_export(state: StoreState, tenant_id: str, export_id: str) -> AccountingExport:
        export = state.accounting_exports.get((tenant_id, export_id))
        if export is None:
            raise NotFoundError("accounting export was not found")
        return export
