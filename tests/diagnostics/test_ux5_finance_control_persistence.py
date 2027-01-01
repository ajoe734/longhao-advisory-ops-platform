"""UX5-LEDGER-DEV-9. M14 StoreState against the real migrations, M14/001 and the supplement.

A disposable PostgreSQL 16+ with a private socket and no TCP. No environment DSN.
The state comes from the real FinanceControlService. The SQL that stores it is test
code, because postgres_repository.py does not exist yet.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "apps/api/src"), str(ROOT)]

import psycopg
from psycopg import errors, sql
from psycopg.types.json import Json, Jsonb
import pytest

from database.tools.verify_database import numbered_migrations
from modules.finance_control import domain
from modules.finance_control.automation import AutomationReview, AutomationRun, LocalReconciliationAssistant, ReconciliationNarrationService
from modules.finance_control.domain import ActorContext, ConflictError, Job, RefundIntent, canonical_hash
from modules.finance_control.ports import (
    FakeEvidenceAssets, FakeRefundEligibility, FakeRefundProvider, FakeSettlementStatements, FakeTaxMappings, RefundProviderResult, SettlementLine,
)
from modules.finance_control.repository import ContractSnapshot, InMemoryRepository, StoreState
from modules.finance_control.service import FinanceControlService
from tests.modules.audit.verify_population_schema import binaries

DB = ROOT / "database"
M14 = DB / "proposals/M14/001_finance_control.sql"
SUPPLEMENT = DB / "proposals/ux-v5/ledger/finance-control-persistence.sql"
CONTRACT = SUPPLEMENT.with_name("finance-control-persistence-contract.md")
SEED = DB / "seeds/001_synthetic.sql"
NEW_TABLES = [
    "refund_intent", "provider_callback_receipt", "settlement_import", "contract_snapshot", "commission_notice",
    "accounting_export_journal", "evidence_export", "legal_hold_case", "legal_hold_subject", "command_response",
    "control_job", "renewal_notice", "period_close", "period_correction",
]

# Rows of database/seeds/001_synthetic.sql.
TENANT, OTHER = "a2d788c2-2287-5f87-a543-e0ad843ccea7", "b439fa49-31bd-5745-a6ae-1a867e5f1495"
MAKER, CHECKER = "a665d12c-b470-53f4-9235-526534a41f0c", "bb21b711-f25f-5af7-b2db-5798385c0e65"
COMPLIANCE, ADMIN = "579e85c0-2b59-5b2e-9dd0-fab4b9774af2", "ceac1141-723b-5509-a1dd-6d0c4f62000c"
OWNER, WORKER = "4aab91c6-b5a8-54d9-abc2-12fa75dbcf5e", "efd0c7ca-c4ed-52b9-ab0c-93d497dc8043"
CUSTOMER, APPLICATION = "37c81365-3290-5667-8091-8e32df231885", "407712d5-8af7-51bc-a226-b5f37c38887e"
CONTRACT_ID, SERVICE = "cbec69c7-a0a2-5523-8e6f-7f5b5bf9d471", "d0498c2c-83f6-5f42-be4b-4ae42435fa82"
SEEDED_PAYMENT = "2d7c5072-4306-58e5-86ab-78610ff98178"
ASSET, RETENTION = "a047861d-f470-5e51-b456-1c3d42e91f9c", "141426a2-b610-51ae-b9c0-7743d8ade4f6"
NOW = datetime(2026, 3, 10, 1, 2, 3, 456789, tzinfo=timezone.utc)
POLICY = "service_period_straight_line_v1"


# ---- disposable cluster -------------------------------------------------------


@dataclass
class Cluster:
    root: str
    ctl: list
    env: dict

    def start(self):
        subprocess.run([*self.ctl, "-l", f"{self.root}/log", "-o", f"-h '' -k {shlex.quote(self.root)}", "start"],
                       check=True, env=self.env, capture_output=True)

    def stop(self, mode):
        subprocess.run([*self.ctl, "-m", mode, "stop"], check=True, env=self.env, capture_output=True)

    def connect(self, dbname, user="postgres", **kwargs):
        return psycopg.connect(host=self.root, port=5432, user=user, dbname=dbname, **kwargs)

    def database(self, template):
        name = "ledger_" + uuid4().hex
        with self.connect("template1", autocommit=True) as db:
            db.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
        return name


def apply(db, *paths):
    for path in paths:
        db.execute(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def cluster():
    pg = binaries()
    if pg is None or os.geteuid() == 0:
        pytest.fail("NOT RUN: an unprivileged user and PostgreSQL 16+ (native or pgserver) are required")
    with TemporaryDirectory(prefix="ledger-") as root, pytest.MonkeyPatch.context() as settings:
        for key in [key for key in os.environ if key.startswith("PG")]:
            settings.delenv(key)
        env = {**os.environ, "LC_ALL": "C"}
        data = Path(root) / "data"
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8", "--no-locale"],
                       check=True, env=env, capture_output=True)
        server = Cluster(root, [pg / "pg_ctl", "-D", data, "-w"], env)
        server.start()
        try:
            with server.connect("postgres", autocommit=True) as db:
                assert db.info.server_version >= 160000
                assert db.execute("SHOW listen_addresses").fetchone() == ("",)
                for name in ("baseline", "supplemented"):
                    db.execute(f"CREATE DATABASE {name}")
            with server.connect("baseline", autocommit=True) as db:
                apply(db, *numbered_migrations(), M14)
                db.execute("CREATE ROLE fixture_m14 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14")
                db.execute("CREATE ROLE fixture_m12 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m12")
            with server.connect("supplemented", autocommit=True) as db:
                apply(db, *numbered_migrations(), M14, SUPPLEMENT, SEED)
            yield server
        finally:
            server.stop("immediate")  # nothing in this directory is kept


@pytest.fixture
def pg(cluster):
    name = cluster.database("supplemented")

    @contextmanager
    def session(tenant=TENANT, user="fixture_m14"):
        """One connection and one transaction, as the application login."""
        with cluster.connect(name, user=user) as db:
            db.execute("SET LOCAL timezone = 'UTC'")
            db.execute("SET LOCAL statement_timeout = '20s'")
            if tenant is not None:
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
            assert db.execute("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user").fetchone() == (False,)
            yield db

    def admin(query, params=()):
        with cluster.connect(name, autocommit=True) as db:
            db.execute("SET timezone = 'UTC'")
            return db.execute(query, params).fetchall()

    return SimpleNamespace(session=session, admin=admin, cluster=cluster, name=name)


# ---- a state produced by the real service ------------------------------------


def money(amount, currency="TWD"):
    return {"amount": amount, "currency": currency}


def actor(actor_id, *roles, kind="staff"):
    return ActorContext(TENANT, actor_id, frozenset(roles), principal_type=kind)


OPERATOR, REVIEWER = actor(MAKER, "finance_operator"), actor(CHECKER, "finance_checker")
PSP, PAYER = actor(WORKER, "payment_adapter", kind="service"), actor(WORKER, "refund_service", kind="service")


class Scenario:
    def __init__(self):
        self.repository, self.provider = InMemoryRepository(), FakeRefundProvider()
        self.statements, self.evidence, taxes = FakeSettlementStatements(), FakeEvidenceAssets(), FakeTaxMappings()
        self.evidence.add(TENANT, ASSET)
        taxes.approve(TENANT, "TW_VAT_5", "tax-v1")
        self.service = FinanceControlService(
            self.repository, self.provider, self.statements, self.evidence, taxes, clock=lambda: NOW,
            refund_eligibility=FakeRefundEligibility())
        self.envelopes: list[dict[str, Any]] = []
        self.keys = 0

    @property
    def state(self) -> StoreState:
        return self.repository.snapshot()

    def key(self):
        self.keys += 1
        return f"ledger-dev-9-{self.keys:04}"

    def call(self, name, context, *args, **kwargs):
        return getattr(self.service, name)(context, *args, idempotency_key=kwargs.pop("key", None) or self.key(), **kwargs).data

    def event(self, handler, event_type, producer, aggregate_type, payload, *, aggregate=None, sequence=1):
        envelope = {
            "event_id": str(uuid4()), "event_type": event_type, "schema_version": "1.0.0", "tenant_id": TENANT,
            "producer": producer, "aggregate_type": aggregate_type, "aggregate_id": aggregate or str(uuid4()),
            "aggregate_version": sequence, "sequence_no": sequence, "correlation_id": str(uuid4()),
            "idempotency_key": f"source-{len(self.envelopes)}", "classification": "internal", "payload": payload,
        }
        if event_type == "contract.renewal_instruction_recorded":
            envelope.update(classification="customer_confidential", causation_id=None)
            self.envelopes.append(envelope.copy())
            envelope.update(payload_sha256=canonical_hash(payload), occurred_at=domain.wire_time(NOW),
                            emitted_at=domain.wire_time(NOW))
        else:
            self.envelopes.append(envelope)
        return getattr(self.service, handler)(envelope)

    def paid(self, lines, currency, ref):
        """Bill and capture. ``lines`` is (month, untaxed, tax). The provider replaces its intent reference."""
        invoice = self.call("create_invoice", OPERATOR, {
            "customer_id": CUSTOMER, "contract_id": CONTRACT_ID, "invoice_date": "2026-01-01", "due_date": "2026-01-15",
            "invoice_type": "prepayment",
            "lines": [{
                "contract_service_id": SERVICE, "service_code": "advisory_basic", "quantity": 1, "tax_code": "TW_VAT_5",
                "service_period_start": f"2026-{month:02}-01", "service_period_end": f"2026-{month + 1:02}-01",
                "untaxed_service_amount": money(untaxed, currency), "tax_amount": money(tax, currency),
                "tax_mapping_version": "tax-v1",
            } for month, untaxed, tax in lines],
        })
        payment = self.call("create_payment_intent", OPERATOR, {
            "application_id": APPLICATION, "invoice_id": invoice["id"], "amount": invoice["total_amount"],
            "method": "card", "return_route": "application_progress"})
        self.call("receive_payment_webhook", PSP, {
            "event_id": str(uuid4()), "provider_transaction_ref": ref, "payment_intent_id": payment["id"], "status": "paid",
            "amount": invoice["total_amount"], "provider_occurred_at": "2026-01-02T03:04:05.678901Z", "evidence_asset_id": ASSET})
        return invoice, payment

    def draft(self, invoice, payment, allocations):
        currency = invoice["total_amount"]["currency"]
        rows = [{
            "invoice_line_ref": invoice["lines"][line]["invoice_line_id"], "recognition_id": recognition,
            "unearned_amount": money(unearned, currency), "earned_reversal_amount": money(earned, currency),
            "tax_adjustment_amount": money(tax, currency),
        } for line, recognition, unearned, earned, tax in allocations]
        total = sum(Decimal(v) for a in allocations for v in a[2:])
        return {
            "customer_id": CUSTOMER, "contract_id": CONTRACT_ID, "original_payment_id": payment["id"],
            "reason_code": "合成退費", "requested_amount": domain.money_to_api(total, currency), "allocations": rows,
            "calculation_policy_version": "refund-v1", "customer_request_evidence_id": ASSET,
        }

    def reserve(self, draft):
        key = self.key()
        preview = self.call("preview_refund", OPERATOR, draft, intent_key=key)
        return key, {**draft, "preview_sha256": preview["preview_sha256"]}

    def request(self, key, body):
        intent = self.state.refund_intents[TENANT, key]
        return self.call("request_refund", OPERATOR, body, key=key, intent_digest=intent.digest, wire_body=intent.body.encode())

    def execute(self, refund, provider_key):
        """Approve, then submit to a provider that never answers."""
        approved = self.call("approve_refund", REVIEWER, refund["id"],
                             {"decision": "approve", "reason_code": "ok", "evidence_asset_ids": [ASSET]},
                             expected_version=refund["version"])
        self.provider.register(provider_key, "timeout")
        return self.call("execute_refund", PAYER, refund["id"], {
            "approval_record_id": refund["id"], "original_payment_id": refund["original_payment_id"],
            "provider_idempotency_key": provider_key, "last_provider_status": "not_submitted",
        }, expected_version=approved["version"])


@pytest.fixture(scope="module")
def scenario():
    s = Scenario()
    s.event("apply_application_company_decided", "application.company_decided", "M02", "application", {
        "application_id": APPLICATION, "acceptance_id": str(uuid4()), "decision": "accept", "contract_id": CONTRACT_ID})
    s.event("apply_contract_effective", "contract.effective", "M02", "contract", {
        "contract_id": CONTRACT_ID, "customer_id": CUSTOMER, "effective_at": "2025-12-31T16:00:00Z",
        "service_starts_at": "2025-12-31T16:00:00Z", "service_ends_at": "2026-12-31T16:00:00Z"}, aggregate=CONTRACT_ID)
    s.event("apply_contract_service_ended", "contract.service_ended", "M02", "contract_service", {
        "contract_service_id": SERVICE, "contract_id": CONTRACT_ID, "customer_id": CUSTOMER,
        "ended_at": "2026-12-31T16:00:00Z"}, aggregate=SERVICE)
    run, adjustment = str(uuid4()), str(uuid4())
    s.event("apply_commission_run_approved", "commission.run_approved", "M12", "commission_run", {
        "run_id": run, "policy_id": str(uuid4()), "approval_id": str(uuid4()), "ledger_manifest_sha256": "a" * 64}, aggregate=run)
    s.event("apply_commission_adjustment_recorded", "commission.adjustment_recorded", "M12", "commission_adjustment", {
        "adjustment_id": adjustment, "original_entry_id": str(uuid4()), "refund_id": str(uuid4()),
        "original_recipient_id": None}, aggregate=adjustment)
    gap = s.event("apply_contract_terminated", "contract.terminated", "M02", "contract", {
        "contract_id": CONTRACT_ID, "customer_id": CUSTOMER, "terminated_at": "2026-12-31T16:00:00Z",
        "refund_evaluation_required": True}, aggregate=CONTRACT_ID, sequence=3)
    assert gap["status"] == "retry"
    other_contract = str(uuid4())
    s.event("apply_renewal_instruction_recorded", "contract.renewal_instruction_recorded", "M02", "contract", {
        "contract_id": other_contract, "customer_id": CUSTOMER, "contract_service_ids": [str(uuid4())],
        "decision": "declined", "recorded_at": domain.wire_time(NOW),
        "service_ends_at": domain.wire_time(NOW + timedelta(days=30))}, aggregate=other_contract)

    twd, twd_payment = s.paid([(1, "1000.123456", "50.000001"), (2, "2000.5", "100.25")], "TWD", "psp-twd")
    usd, usd_payment = s.paid([(5, "300.000001", "0")], "USD", "psp-usd")

    paid = Decimal(twd["total_amount"]["amount"])
    s.statements.register(TENANT, ASSET, "b" * 64, [
        SettlementLine("psp-twd", paid, Decimal("30.000001"), paid - Decimal("30.000001"), "TWD", "bank-1"),
        SettlementLine("psp-unknown", Decimal("9.5"), Decimal("0.5"), Decimal("9"), "TWD", "bank-2")])
    s.call("import_settlement", OPERATOR, {
        "provider": "synthetic_payment_provider", "batch_ref": "batch-1", "settlement_date": "2026-01-03",
        "statement_asset_id": ASSET, "statement_sha256": "b" * 64, "format_version": "v1", "declared_count": 2,
        "declared_gross": domain.money_to_api(paid + Decimal("9.5"), "TWD"), "declared_fee": money("30.500001"),
        "declared_net": domain.money_to_api(paid - Decimal("21.000001"), "TWD")})
    item = next(iter(s.state.reconciliation_items.values()))
    s.call("resolve_reconciliation_item", REVIEWER, item.id, {
        "decision": "reject", "reason_code": "need_bank_copy", "evidence_asset_id": ASSET}, expected_version=1)

    revenue = s.call("run_revenue_recognition", OPERATOR, {
        "period_start": "2026-01-01", "period_end": "2026-02-01", "recognition_policy_version": POLICY,
        "cutoff_at": "2026-02-01T00:00:00Z", "dry_run": False})
    s.call("approve_revenue_run", REVIEWER, revenue["id"], {
        "decision": "approve", "reason_code": "ok", "review_evidence_id": ASSET,
        "calculation_manifest_sha256": revenue["calculation_manifest_sha256"]}, expected_version=revenue["version"])
    recognition = next(iter(s.state.revenue_recognitions.values()))

    # Confirmed later by callback. Two allocations share the second invoice line.
    confirmed = s.reserve(s.draft(twd, twd_payment, [
        (1, None, "100.000001", "0", "5"), (0, recognition.id, "0", "10.5", "0"), (1, None, "7", "0", "0")]))
    stale = s.reserve(s.draft(twd, twd_payment, [(1, None, "50", "0", "0")]))
    refund = s.request(*confirmed)
    with pytest.raises(ConflictError):  # the first request changed the balance, so this intent is returned
        s.request(*stale)
    executed = s.execute(refund, "provider-key-confirmed")
    assert executed["state"] == "reconciliation_required"
    s.call("receive_refund_webhook", PSP, {
        "event_id": str(uuid4()), "refund_id": refund["id"], "provider_refund_ref": "psp-refund-1", "status": "confirmed",
        "amount": executed["approved_amount"], "provider_occurred_at": "2026-03-09T00:00:00Z", "evidence_asset_id": ASSET})
    unknown = s.execute(s.call("request_refund", OPERATOR, s.draft(usd, usd_payment, [(0, None, "0.000001", "0", "0")])),
                        "provider-key-unknown")
    assert unknown["state"] == "reconciliation_required"
    s.reserve(s.draft(usd, usd_payment, [(0, None, "12.34", "0", "0")]))

    journals = [journal.id for journal in s.state.journals.values()]
    batch = {
        "period_start": "2026-01-01", "period_end": "2026-04-01", "journal_ids": journals,
        "account_mapping_version": "synthetic-accounts", "tax_mapping_version": "tax-v1", "export_format": "json_v1"}
    with pytest.raises(ConflictError) as blocked:
        s.call("create_accounting_export", OPERATOR, batch)
    assert blocked.value.code == "period_close_blocked"
    s.call("resolve_reconciliation_item", REVIEWER, item.id, {
        "decision": "accept_timing", "reason_code": "bank_copy_received", "evidence_asset_id": ASSET}, expected_version=2)
    export = s.call("create_accounting_export", OPERATOR, batch)
    s.call("acknowledge_accounting_export", actor(WORKER, "accounting_adapter", kind="service"), export["id"], {
        "event_id": str(uuid4()), "external_batch_ref": "erp-1", "export_sha256": export["export_sha256"], "status": "partial",
        "accepted_journal_ids": journals[:1], "rejected_journal_ids": journals[1:], "rejection_evidence_asset_id": ASSET})

    # The first journal recognizes January revenue. March still has a rejected export.
    period = "2026-01-01:2026-02-01"
    view = s.service.get_period_close(REVIEWER, period).data
    assert view["state"] == "approval_pending", view
    disclosures = [{"ledger": row["ledger"], "treatment": "disclosed_open", "reason_code": "under_review"}
                   for row in view["ledgers"] if row["status"] != "clear"]
    closed = s.call("approve_period_close", REVIEWER, period, {
        "control_sha256": view["control_sha256"], "disclosures": disclosures,
        "reason_code": "reviewed", "review_evidence_id": ASSET})
    assert closed["state"] == "closed"
    correction = s.call("request_period_correction", OPERATOR, {
        "recognition_id": recognition.id, "amount": money("1"), "reason_code": "late_evidence", "evidence_asset_id": ASSET})
    assert correction["state"] == "review_pending"

    auditor, owner = actor(COMPLIANCE, "internal_auditor"), actor(OWNER, "control_remediation_owner")
    control = s.call("record_control_exception", auditor, {
        "control_code": "M14-SOD", "severity": "high", "description": "合成例外", "evidence_asset_ids": [ASSET],
        "remediation_owner_id": OWNER, "due_at": "2026-04-01T00:00:00Z"})
    for version, (who, action) in enumerate([(owner, "add_remediation_evidence"), (owner, "request_closure"),
                                             (auditor, "approve_closure")], start=1):
        s.call("act_on_control_exception", who, control["id"],
               {"action": action, "reason_code": "ok", "evidence_asset_ids": [ASSET]}, expected_version=version)
    for release in (False, True):
        hold = s.call("create_legal_hold", actor(COMPLIANCE, "compliance_supervisor"), {
            "scope": "refund", "subject_ids": [refund["id"], str(uuid4())], "reason_code": "dispute",
            "authority_evidence_asset_id": ASSET, "review_due_at": "2026-06-01T00:00:00Z"})
        if release:
            s.call("release_legal_hold", actor(ADMIN, "compliance_supervisor"), hold["id"], {
                "reason_code": "settled", "release_authority_evidence_id": ASSET, "independent_approver_id": ADMIN,
                "effective_at": "2026-03-10T00:00:00Z"}, expected_version=1)
    s.call("create_evidence_export", auditor, {
        "scope": "refund", "subject_id": refund["id"], "purpose": "internal_audit", "include_restricted_aml": False,
        "approval_record_id": ASSET, "expires_at": "2026-04-01T00:00:00Z"})

    narration = ReconciliationNarrationService(s.repository, LocalReconciliationAssistant())
    draft = narration.suggest(OPERATOR, [{
        "item_id": item.id, "difference_type": item.difference_type, "expected_amount": "0", "actual_amount": "9.5",
        "currency": "TWD", "evidence_refs": [ASSET]}])
    narration.record_review(REVIEWER, draft.id, action="modified", reason_code="clarified")

    def job(state):  # TaskRunner leases jobs. Nothing in this repository enqueues them yet.
        row = Job(str(uuid4()), TENANT, "settlement_parse", {"asset": ASSET}, status="leased", attempt_count=1,
                  lease_owner="worker-1", lease_until=NOW + timedelta(seconds=30), created_at=NOW, updated_at=NOW)
        state.jobs[TENANT, row.id] = row
    s.repository.atomic(job)
    return s


# ---- StoreState to tables -------------------------------------------------------


def day(value):
    return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Table:
    """How one collection is stored. Every dataclass field is a column or has a stated source."""
    name: str
    record: type
    renamed: dict[str, str] = field(default_factory=dict)
    elsewhere: dict[str, str] = field(default_factory=dict)
    convert: dict[str, Callable] = field(default_factory=dict)
    # Required columns that StoreState has no field for.
    extra: Callable[[Any, StoreState], dict[str, Any]] = lambda row, state: {}

    def values(self, row):
        return {self.renamed.get(f.name, f.name): self.convert.get(f.name, lambda v: v)(getattr(row, f.name))
                for f in fields(self.record) if f.name not in self.elsewhere}


def _payment_extra(row, state):
    refs = [ref for (_, _, ref), owner in state.payment_provider_index.items() if owner == row.id]
    return {"provider_intent_ref": next((ref for ref in refs if ref != row.provider_transaction_id), None)}


CALCULATION = ("included_schedule_ids", "exception_schedule_ids", "entries", "exceptions")
TABLES = {
    "invoices": Table("finance.invoice", domain.Invoice,
        elsewhere={"lines": "finance.invoice_line", "paid_amount": "sum of captured finance.payment"},
        extra=lambda r, s: {"untaxed_amount": r.untaxed_amount, "tax_amount": r.tax_amount, "gross_amount": r.total_amount,
                            "issued_at": r.created_at, "tax_profile_ref": r.lines[0].tax_mapping_version}),
    "payments": Table("finance.payment", domain.Payment, extra=_payment_extra),
    "settlement_imports": Table("finance.settlement_import", domain.SettlementImport),
    "settlements": Table("finance.settlement", domain.Settlement),
    "reconciliation_items": Table("finance.reconciliation_item", domain.ReconciliationItem,
        extra=lambda r, s: {"source_type": "settlement_import" if r.source_line else "payment_callback", "source_ref": r.id,
                            "difference_amount": r.actual_amount - r.expected_amount}),
    "service_schedules": Table("finance.service_schedule", domain.ServiceSchedule,
        elsewhere={"invoice_id": "invoice_line", "currency": "invoice"}, convert={"period_start": day, "period_end": day}),
    "period_closes": Table("finance.period_close", domain.PeriodClose),
    "period_corrections": Table("finance.period_correction", domain.PeriodCorrection),
    "revenue_runs": Table("finance.revenue_run", domain.RevenueRun,
        elsewhere={"journal_ids": "finance.journal source", **dict.fromkeys(CALCULATION, "calculation_detail")},
        extra=lambda r, s: {"calculation_detail": {name: getattr(r, name) for name in CALCULATION}}),
    "journals": Table("finance.journal", domain.Journal,
        elsewhere={"lines": "finance.journal_line", "version": "trigger", "updated_at": "trigger"}),
    "revenue_recognitions": Table("finance.revenue_recognition", domain.RevenueRecognition),
    "refund_intents": Table("finance.refund_intent", RefundIntent, renamed={"key": "intent_key"},
        extra=lambda r, s: {"body_sha256": r.digest}),
    "refunds": Table("finance.refund", domain.Refund,
        renamed={"original_payment_id": "payment_id", "requested_amount": "amount", "provider_refund_ref": "provider_refund_id"},
        elsewhere={"allocations": "finance.refund_allocation"}),
    "accounting_exports": Table("finance.accounting_export", domain.AccountingExport,
        renamed={"export_asset_id": "asset_id", "acknowledgement_ref": "external_batch_id"},
        extra=lambda r, s: {"period_key": r.period_start.strftime("%Y-%m")}),
    "control_exceptions": Table("finance.control_exception", domain.ControlException, renamed={"remediation_owner_id": "owner_actor_id"},
        extra=lambda r, s: {"resource_type": "control_exception", "resource_id": r.id}),
    "legal_holds": Table("finance.legal_hold_case", domain.LegalHold, elsewhere={"subject_ids": "core.legal_hold"}),
    "evidence_exports": Table("finance.evidence_export", domain.EvidenceExport,
        convert={"manifest": lambda rows: [{**vars(row), "occurred_at": domain.wire_time(row.occurred_at)} for row in rows]}),
    "contracts": Table("finance.contract_snapshot", ContractSnapshot,
        convert={"ended_services": lambda v: {key: domain.wire_time(at) for key, at in v.items()}},
        extra=lambda r, s: {"tenant_id": TENANT}),
    "jobs": Table("finance.control_job", Job),
    "automation_runs": Table("finance.reconciliation_automation_run", AutomationRun, renamed={"suggestions": "output_draft"},
        convert={"suggestions": lambda rows: [{**vars(row), "evidence_refs": list(row.evidence_refs)} for row in rows]},
        extra=lambda r, s: {"requested_by": MAKER}),
    "automation_reviews": Table("finance.reconciliation_automation_review", AutomationReview,
        renamed={"reviewer_id": "reviewed_by", "reviewed_at": "created_at"}),
}
SEPARATE = {
    # StoreState collections without their own dataclass table, or shared core tables.
    "webhook_receipts", "approved_commission_runs", "commission_adjustment_receipts", "audit_events", "outbox", "inbox",
    "idempotency", "renewal_notices",
}
INDEXES = {
    "invoice_number_index": "SELECT tenant_id, invoice_number, id FROM finance.invoice",
    "payment_provider_index": """SELECT tenant_id, provider, provider_transaction_id, id FROM finance.payment
        UNION SELECT tenant_id, provider, provider_intent_ref, id FROM finance.payment WHERE provider_intent_ref IS NOT NULL""",
    "settlement_provider_index": """SELECT tenant_id, source_line ->> 'provider_transaction_ref', id FROM finance.settlement
        WHERE source_line IS NOT NULL""",
    "revenue_run_key_index": "SELECT tenant_id, run_key, id FROM finance.revenue_run",
    "recognition_key_index": "SELECT tenant_id, recognition_key, id FROM finance.revenue_recognition",
    "refund_idempotency_index": "SELECT tenant_id, idempotency_key, id FROM finance.refund",
    "journal_number_index": "SELECT tenant_id, journal_number, id FROM finance.journal",
    "journal_source_index": "SELECT tenant_id, source_type, source_id, id FROM finance.journal",
    "export_hash_index": "SELECT tenant_id, destination, export_sha256, id FROM finance.accounting_export",
    "exported_journal_index": "SELECT tenant_id, journal_id, export_id FROM finance.accounting_export_journal",
}
UNUSED = {"control_exceptions_counter"}
CLASSIFICATION = {"internal": "internal", "customer_confidential": "financial", "aml_restricted": "restricted_aml"}
OUTCOME = {"success": "success", "denied": "denied", "failed": "error"}


def bind(value):
    if isinstance(value, (set, frozenset, tuple)):
        value = sorted(value) if isinstance(value, (set, frozenset)) else list(value)
    return Jsonb(value) if isinstance(value, (dict, list)) else value


def plain(value):
    """Database and dataclass values in one comparable form. Decimal keeps equality, not trailing zeros."""
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    if isinstance(value, tuple):
        return list(value)
    return value


def insert(db, table, **values):
    db.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(*table.split(".")), sql.SQL(",").join(map(sql.Identifier, values)),
        sql.SQL(",").join([sql.Placeholder()] * len(values)),
    ), [bind(value) for value in values.values()])


def put(db, name, row, state, **changes):
    table = TABLES[name]
    insert(db, table.name, **{**table.values(row), **table.extra(row, state), **changes})


def put_asset(db, uid):
    insert(db, "core.object_asset", tenant_id=TENANT, id=uid, storage_key=f"synthetic/{uid}", object_version="1",
           sha256="0" * 64, byte_length=1, media_type="application/json", classification="internal",
           key_ref="synthetic-not-a-key", retention_policy_id=RETENTION)


def put_invoice(db, invoice, state):
    put(db, "invoices", invoice, state)
    for line in invoice.lines:
        insert(db, "finance.invoice_line", tenant_id=TENANT, invoice_id=invoice.id, description_code=line.service_code, **vars(line))


def put_journal(db, journal, state):
    # Lines cannot be added to a posted journal, so it is posted last.
    put(db, "journals", journal, state, status="draft", approved_by=None, posted_at=None)
    for line in journal.lines:
        insert(db, "finance.journal_line", tenant_id=TENANT, journal_id=journal.id, **vars(line))
    db.execute("UPDATE finance.journal SET status='posted', approved_by=%s, posted_at=%s WHERE id=%s",
               (journal.approved_by, journal.posted_at, journal.id))


def put_refund(db, refund, state, **changes):
    put(db, "refunds", refund, state, **changes)
    refund_id = changes.get("id", refund.id)
    for number, item in enumerate(refund.allocations, start=1):
        rows = [("unearned_prepayment", item.unearned_amount, None)]  # written even at zero, so no position is lost
        if item.earned_reversal_amount:
            rows.append(("earned_revenue", item.earned_reversal_amount, item.recognition_id))
        if item.tax_adjustment_amount:
            rows.append(("tax", item.tax_adjustment_amount, None))
        for kind, amount, recognition in rows:
            insert(db, "finance.refund_allocation", tenant_id=TENANT, refund_id=refund_id, allocation_no=number,
                   allocation_type=kind, amount=amount, currency=item.currency, recognition_id=recognition,
                   invoice_line_ref=item.invoice_line_ref)


def put_intent(db, intent, state):
    put(db, "refund_intents", intent, state, status="prepared")


def consume(db, intent):
    return db.execute("UPDATE finance.refund_intent SET status=%s, consumed_at=clock_timestamp() "
                      "WHERE intent_key=%s AND status='prepared'",
                      (intent.status, intent.key)).rowcount


def put_audit(db, event):
    material = {
        "actor_id": event.actor_id, "action": event.action, "resource_type": event.aggregate_type,
        "resource_id": event.aggregate_id, "correlation_id": event.correlation_id, "outcome": OUTCOME[event.outcome],
        "classification": CLASSIFICATION[event.classification],
    }
    insert(db, "core.audit_event", tenant_id=event.tenant_id, id=event.id, occurred_at=event.occurred_at,
           event_hash=canonical_hash(material), redacted_changes={}, **material)


OUTBOX = {"next_attempt_at": "available_at"}


def put_outbox(db, event):
    insert(db, "core.outbox", producer="M14", payload_sha256=event.payload_sha256,
           **{OUTBOX.get(key, key): value for key, value in vars(event).items()})


def put_receipt(db, receipt):
    uid = str(uuid4())
    # expires_at is required by core and has no approved value. One day is a test value only.
    insert(db, "core.idempotency_record", tenant_id=receipt.tenant_id, id=uid, actor_id=receipt.actor_id,
           operation=receipt.operation, idempotency_key=receipt.key, request_sha256=receipt.request_sha256,
           response_status=receipt.response_status, completed_at=receipt.completed_at,
           expires_at=receipt.completed_at + timedelta(days=1))
    error = receipt.error and {"type": type(receipt.error).__name__, **vars(receipt.error)}
    db.execute("INSERT INTO finance.command_response (tenant_id, receipt_id, response, error) VALUES (%s, %s, %s, %s)",
               (receipt.tenant_id, uid, Json(receipt.response_value), error and Json(error)))


def put_callback(db, key, receipt):
    kind, event_id = key.split(":", 1)
    insert(db, "finance.provider_callback_receipt", tenant_id=TENANT, callback_type=kind, event_id=event_id, **receipt)


def store(db, s: Scenario):
    """Everything in one transaction, in foreign key order."""
    state = s.state
    # The service mints these IDs without creating a file. The database needs a registered asset.
    for row in state.accounting_exports.values():
        put_asset(db, row.export_asset_id)
    for row in state.evidence_exports.values():
        put_asset(db, row.manifest_asset_id)
        put_asset(db, row.export_asset_id)
    for row in state.contracts.values():
        put(db, "contracts", row, state)
    for row in state.invoices.values():
        put_invoice(db, row, state)
    for name in ("payments", "settlement_imports", "settlements", "reconciliation_items", "service_schedules", "revenue_runs"):
        for row in getattr(state, name).values():
            put(db, name, row, state)
    for row in state.journals.values():
        put_journal(db, row, state)
    for row in state.revenue_recognitions.values():
        put(db, "revenue_recognitions", row, state)
    for row in state.refund_intents.values():
        put_intent(db, row, state)
    for row in state.refunds.values():
        put_refund(db, row, state)
    for row in state.refund_intents.values():
        assert consume(db, row) == 1 if row.status != "prepared" else True
    for (_, key), row in state.webhook_receipts.items():
        put_callback(db, key, row)
    for name in ("period_closes", "period_corrections", "accounting_exports", "control_exceptions", "evidence_exports", "jobs", "automation_runs", "automation_reviews"):
        for row in getattr(state, name).values():
            put(db, name, row, state)
    for (_, journal), export in state.exported_journal_index.items():
        insert(db, "finance.accounting_export_journal", tenant_id=TENANT, journal_id=journal, export_id=export)
    for row in state.legal_holds.values():
        put(db, "legal_holds", row, state)
        for position, subject in enumerate(row.subject_ids, start=1):
            uid = str(uuid4())
            insert(db, "core.legal_hold", tenant_id=TENANT, id=uid, target_type=row.scope, target_id=subject, action="hold",
                   reason_code=row.reason_code, actor_id=row.created_by, effective_at=row.created_at)
            insert(db, "finance.legal_hold_subject", tenant_id=TENANT, hold_id=row.id, position=position, core_hold_id=uid)
            if row.status == "released":
                insert(db, "core.legal_hold", tenant_id=TENANT, target_type=row.scope, target_id=subject, action="release",
                       reason_code=row.released_reason_code, actor_id=row.released_by, prior_hold_id=uid,
                       effective_at=row.released_at)
    for kind, rows in (("run_approved", state.approved_commission_runs), ("adjustment_recorded", state.commission_adjustment_receipts)):
        for (_, reference), payload in rows.items():
            insert(db, "finance.commission_notice", tenant_id=TENANT, notice_type=kind, reference_id=reference, payload=payload)
    # Producers write their own events. The receipt has no schema version or aggregate type, so those come from here.
    sources = {envelope["event_id"]: envelope for envelope in s.envelopes}
    for envelope in s.envelopes:
        insert(db, "core.outbox", **envelope, payload_sha256=canonical_hash(envelope["payload"]), occurred_at=NOW, emitted_at=NOW)
    for row in state.inbox.values():
        origin = sources[row.event_id]
        assert row.aggregate_version == origin["aggregate_version"]
        insert(db, "core.inbox", **vars(row), received_at=NOW,
               **{key: origin[key] for key in ("schema_version", "aggregate_type")})
    for (tenant, event), notice in state.renewal_notices.items():
        insert(db, "finance.renewal_notice", tenant_id=tenant, event_id=event, **vars(notice))
    for row in state.audit_events:
        put_audit(db, row)
    for row in state.outbox.values():
        put_outbox(db, row)
    for row in state.idempotency.values():
        put_receipt(db, row)


@pytest.fixture
def stored(pg, scenario):
    with pg.session() as db:
        store(db, scenario)
    return pg


def rows(db, query, params=()):
    return [tuple(plain(value) for value in row) for row in db.execute(query, params)]


# ---- contract and schema ----------------------------------------------------------


def test_contract_lists_every_collection_with_one_status():
    listed = {}
    for line in CONTRACT.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if line.startswith("| `") and len(cells) == 4 and cells[1] in {"沿用", "補充", "沿用＋補充", "推導", "待核定", "不保存"}:
            for name in re.findall(r"`(\w+)`", cells[0]):
                assert name not in listed, name
                listed[name] = cells[1]
    assert listed.keys() == {f.name for f in fields(StoreState)}
    assert {*TABLES, *SEPARATE, *INDEXES, *UNUSED} == listed.keys()


def test_applies_in_order_and_keeps_the_central_database_checks(cluster):
    """Empty database first, then the central seed and assertions on top of both proposals."""
    with cluster.connect(cluster.database("template0"), autocommit=True) as db:
        apply(db, *numbered_migrations())
        with pytest.raises(errors.ObjectNotInPrerequisiteState, match="M14/001"):
            apply(db, SUPPLEMENT)
        db.execute("ROLLBACK")
        apply(db, M14, SUPPLEMENT)
        apply(db, SEED, *sorted((DB / "tests").glob("*.sql")))
    # Also on a database that already holds rows.
    with cluster.connect(cluster.database("baseline"), autocommit=True) as db:
        apply(db, SEED, SUPPLEMENT)
        assert db.execute("SELECT count(*) FROM finance.payment").fetchone() == (1,)


# ---- round trip ---------------------------------------------------------------------


def test_every_collection_survives_a_server_crash(stored, scenario):
    """All rows are written once, the server is killed, and a new connection reads them back."""
    state = scenario.state
    unused = {f.name for f in fields(StoreState)} - {*TABLES, *SEPARATE, *INDEXES}
    assert unused == UNUSED and state.control_exceptions_counter == 0
    assert all(getattr(state, name) for name in {*TABLES, *SEPARATE, *INDEXES}), "every collection must have data"
    stored.cluster.stop("immediate")
    stored.cluster.start()

    with stored.session() as db:
        for name, table in TABLES.items():
            key = {"contracts": "contract_id", "refund_intents": "intent_key"}.get(name, "id")
            for row in getattr(state, name).values():
                expected = {column: plain(value) for column, value in {**table.values(row), **table.extra(row, state)}.items()}
                query = sql.SQL("SELECT {} FROM {} WHERE {}=%s").format(
                    sql.SQL(",").join(map(sql.Identifier, expected)), sql.Identifier(*table.name.split(".")), sql.Identifier(key))
                [actual] = rows(db, query, (expected[key],))
                assert dict(zip(expected, actual)) == expected, name

        # Fields that are not plain columns.
        for row in state.invoices.values():
            assert rows(db, "SELECT id, line_no, contract_service_id, service_code, service_period_start, service_period_end, "
                            "quantity, untaxed_amount, tax_amount, tax_code, tax_mapping_version "
                            "FROM finance.invoice_line WHERE invoice_id=%s ORDER BY line_no", (row.id,)
                        ) == [tuple(vars(line).values()) for line in row.lines]
            assert rows(db, "SELECT coalesce(sum(amount), 0) FROM finance.payment WHERE invoice_id=%s AND paid_at IS NOT NULL",
                        (row.id,)) == [(row.paid_amount,)]
        for row in state.service_schedules.values():
            assert rows(db, "SELECT i.id, i.currency FROM finance.service_schedule s "
                            "JOIN finance.invoice_line l ON (l.tenant_id, l.id) = (s.tenant_id, s.invoice_line_id) "
                            "JOIN finance.invoice i ON (i.tenant_id, i.id) = (l.tenant_id, l.invoice_id) WHERE s.id=%s",
                        (row.id,)) == [(row.invoice_id, row.currency)]
        for row in state.revenue_runs.values():
            assert rows(db, "SELECT id FROM finance.journal WHERE source_type='revenue' AND source_id=%s",
                        (row.id,)) == [(uid,) for uid in row.journal_ids]
        for row in state.journals.values():
            assert rows(db, "SELECT line_no, account_code, debit, credit, cost_center FROM finance.journal_line "
                            "WHERE journal_id=%s ORDER BY line_no", (row.id,)) == [tuple(vars(line).values()) for line in row.lines]
        for row in state.refunds.values():
            assert rows(db, """
                SELECT invoice_line_ref, coalesce(sum(amount) FILTER (WHERE allocation_type='unearned_prepayment'), 0),
                       coalesce(sum(amount) FILTER (WHERE allocation_type='earned_revenue'), 0),
                       coalesce(sum(amount) FILTER (WHERE allocation_type='tax'), 0), currency, max(recognition_id::text)
                FROM finance.refund_allocation WHERE refund_id=%s
                GROUP BY allocation_no, invoice_line_ref, currency ORDER BY allocation_no
            """, (row.id,)) == [tuple(vars(item).values()) for item in row.allocations]
        for row in state.legal_holds.values():
            assert rows(db, "SELECT h.target_id FROM finance.legal_hold_subject s JOIN core.legal_hold h "
                            "ON (h.tenant_id, h.id) = (s.tenant_id, s.core_hold_id) WHERE s.hold_id=%s ORDER BY s.position",
                        (row.id,)) == [(uid,) for uid in row.subject_ids]
            assert rows(db, "SELECT count(*) FROM finance.legal_hold_subject s JOIN core.legal_hold r "
                            "ON (r.tenant_id, r.prior_hold_id) = (s.tenant_id, s.core_hold_id) WHERE s.hold_id=%s AND r.action='release'",
                        (row.id,)) == [(len(row.subject_ids) if row.status == "released" else 0,)]

        # Seeded rows are the central fixtures, not this scenario.
        for name, query in INDEXES.items():
            found = {tuple(row[:-1]): row[-1] for row in rows(db, query)}
            expected = getattr(state, name)
            assert {key: found.get(key) for key in expected} == expected, name
            assert not any("synthetic-pay" not in key and "SYNTHETIC-INV-1" not in key and "synthetic-revenue-run" not in key
                           and "fixture-revenue-nov" not in key for key in found.keys() - expected.keys()), name

        assert {(tenant, f"{kind}:{event}"): {"payload_sha256": digest, "status": status, f"{kind}_id": payment or refund}
                for tenant, kind, event, digest, status, payment, refund in rows(db, """
                    SELECT tenant_id, callback_type, event_id, payload_sha256, status, payment_id, refund_id
                    FROM finance.provider_callback_receipt""")} == state.webhook_receipts
        notices = {kind: {} for kind in ("run_approved", "adjustment_recorded")}
        for tenant, kind, reference, payload in rows(db, "SELECT tenant_id, notice_type, reference_id, payload FROM finance.commission_notice"):
            notices[kind][tenant, reference] = payload
        assert notices == {"run_approved": state.approved_commission_runs, "adjustment_recorded": state.commission_adjustment_receipts}
        assert {(tenant, event): values for tenant, event, *values in rows(db, """
            SELECT tenant_id, event_id, contract_id, customer_id, contract_service_ids, decision, service_ends_at,
                   recorded_at, aggregate_version FROM finance.renewal_notice
        """)} == {key: [plain(v) for v in vars(row).values()] for key, row in state.renewal_notices.items()}
        for collection, table, renamed in ((state.outbox, "core.outbox", OUTBOX), (state.inbox, "core.inbox", {})):
            for row in collection.values():
                names = [renamed.get(name, name) for name in vars(row)]
                [actual] = rows(db, f"SELECT {','.join(names)} FROM {table} WHERE event_id=%s "  # noqa: S608 - fixed names
                                    + ("AND consumer='M14'" if table == "core.inbox" else ""), (row.event_id,))
                assert actual == tuple(plain(value) for value in vars(row).values())
        for (tenant, who, operation, key), row in state.idempotency.items():
            [(digest, status, response, error, completed)] = rows(db, """
                SELECT r.request_sha256, r.response_status, p.response, p.error, r.completed_at
                FROM core.idempotency_record r JOIN finance.command_response p ON (p.tenant_id, p.receipt_id) = (r.tenant_id, r.id)
                WHERE (r.tenant_id, r.actor_id, r.operation, r.idempotency_key) = (%s, %s, %s, %s)""", (tenant, who, operation, key))
            assert (digest, status, completed) == (row.request_sha256, row.response_status, row.completed_at)
            assert json.dumps(response) == json.dumps(row.response_value)  # same key order
            assert (error and error["code"]) == (row.error and row.error.code)
        with pytest.raises(errors.InsufficientPrivilege):  # M14 may append audit, not read it
            db.execute("SELECT 1 FROM core.audit_event")
    ids = [event.id for event in state.audit_events]
    assert stored.admin("SELECT count(*) FROM core.audit_event WHERE id = ANY(%s::uuid[])", (ids,)) == [(len(ids),)]


# ---- refund intent and provider key -------------------------------------------------


def base(db, scenario):
    """Only what a refund needs."""
    state = scenario.state
    for row in state.invoices.values():
        put_invoice(db, row, state)
    for row in state.payments.values():
        put(db, "payments", row, state)
    for row in state.revenue_runs.values():
        put(db, "service_schedules", state.service_schedules[TENANT, row.included_schedule_ids[0]], state)
        put(db, "revenue_runs", row, state)
    for row in state.revenue_recognitions.values():
        put(db, "revenue_recognitions", row, state)


FRESH = {"status": "approval_pending", "approved_by": None, "approved_amount": None, "provider_refund_id": None,
         "provider_idempotency_key": None, "confirmed_at": None, "version": 1}


@pytest.fixture
def intent(pg, scenario):
    """The accepted intent of the scenario, reserved but not used yet."""
    state = scenario.state
    row = next(item for item in state.refund_intents.values() if item.status == "accepted")
    refund = state.refunds[TENANT, state.refund_idempotency_index[TENANT, row.key]]
    with pg.session() as db:
        base(db, scenario)
        put_intent(db, row, state)
    return SimpleNamespace(row=row, refund=refund, state=state)


def test_intent_is_read_back_exactly_after_reconnecting(pg, intent):
    with pg.session() as db:
        [(key, who, payment, body, digest, status)] = rows(
            db, "SELECT intent_key, actor_id, payment_id, body, body_sha256, status FROM finance.refund_intent")
    assert RefundIntent(TENANT, who, payment, key, body, status) == RefundIntent(
        TENANT, MAKER, intent.refund.original_payment_id, intent.row.key, intent.row.body)
    assert digest == sha256(body.encode()).hexdigest() == intent.row.digest


def test_intent_is_used_once(pg, intent):
    with pg.session() as db:
        put_refund(db, intent.refund, intent.state, **FRESH)
        assert consume(db, intent.row) == 1
    with pg.session() as db:
        assert consume(db, intent.row) == 0
        assert rows(db, "SELECT status, version, consumed_at IS NOT NULL FROM finance.refund_intent") == [("accepted", 2, True)]
    for change in ("status='prepared', consumed_at=NULL", "status='returned'", "status='accepted'"):
        with pytest.raises(errors.CheckViolation, match="single use"), pg.session() as db:
            db.execute(f"UPDATE finance.refund_intent SET {change}")
    with pytest.raises(errors.UniqueViolation), pg.session() as db:
        put_refund(db, intent.refund, intent.state, **FRESH, id=str(uuid4()))
    with pytest.raises(errors.CheckViolation, match="already used"), pg.session() as db:
        put_intent(db, intent.row, intent.state)


def test_two_connections_consume_one_intent(pg, intent):
    def attempt(db):
        put_refund(db, intent.refund, intent.state, **FRESH, id=str(uuid4()))
        assert consume(db, intent.row) == 1

    assert isinstance(race(pg, attempt, attempt), errors.UniqueViolation)
    with pg.session() as db:
        assert rows(db, "SELECT count(*) FROM finance.refund WHERE idempotency_key=%s", (intent.row.key,)) == [(1,)]


@pytest.mark.parametrize(("change", "message"), [
    ({"prepared_by": ADMIN}, "does not match"),
    ({"payment_id": SEEDED_PAYMENT}, "does not match"),
    ({"preview_sha256": "f" * 64}, "does not match"),
    ({"preview_sha256": None}, "does not match"),
])
def test_refund_must_match_its_intent(pg, intent, change, message):
    with pytest.raises(errors.CheckViolation, match=message), pg.session() as db:
        put_refund(db, intent.refund, intent.state, **{**FRESH, **change})
        consume(db, intent.row)
    with pg.session() as db:
        assert rows(db, "SELECT status FROM finance.refund_intent") == [("prepared",)]


def test_reserved_key_cannot_be_used_or_closed_without_its_refund(pg, intent):
    with pytest.raises(errors.CheckViolation, match="must consume"), pg.session() as db:
        put_refund(db, intent.refund, intent.state, **FRESH)  # refused at commit
    with pytest.raises(errors.CheckViolation, match="does not match"), pg.session() as db:
        consume(db, intent.row)
    with pytest.raises(errors.CheckViolation, match="already has a refund"), pg.session() as db:
        put_refund(db, intent.refund, intent.state, **FRESH)
        db.execute("UPDATE finance.refund_intent SET status='returned', consumed_at=clock_timestamp()")


@pytest.mark.parametrize("reserve_first", [True, False])
def test_reserving_a_key_races_with_a_refund_that_uses_it(pg, scenario, intent, reserve_first):
    """Neither connection can see the other's row, so only the key lock catches this."""
    row = next(item for item in scenario.state.refund_intents.values() if item.status == "prepared")

    def reserve(db):
        put_intent(db, row, intent.state)

    def refund(db):
        put_refund(db, intent.refund, intent.state, **{**FRESH, "id": str(uuid4()), "idempotency_key": row.key})
        db.execute("SET CONSTRAINTS ALL IMMEDIATE")

    order = (reserve, refund) if reserve_first else (refund, reserve)
    assert isinstance(race(pg, *order), errors.CheckViolation)


@pytest.mark.parametrize("change", [
    {"body_sha256": "0" * 64}, {"body": "{}"}, {"payment_id": SEEDED_PAYMENT}, {"intent_key": "short"},
    {"intent_key": "has space"}, {"actor_id": str(uuid4())}, {"status": "accepted"},
])
def test_intent_content_is_verified(pg, scenario, intent, change):
    row = next(item for item in scenario.state.refund_intents.values() if item.status == "prepared")
    if "body" in change:
        change = {**change, "body_sha256": sha256(change["body"].encode()).hexdigest()}
    with pytest.raises(errors.IntegrityError), pg.session() as db:
        put(db, "refund_intents", row, intent.state, **change)


@pytest.mark.parametrize("change", ["body='{}'", "actor_id=%(other)s", "intent_key='another-key'", "body_sha256=repeat('0',64)"])
def test_intent_cannot_be_rewritten_while_it_is_closed(pg, intent, change):
    with pytest.raises(errors.CheckViolation, match="immutable payload"), pg.session() as db:
        db.execute(f"UPDATE finance.refund_intent SET status='returned', consumed_at=clock_timestamp(), {change}", {"other": ADMIN})


@pytest.fixture
def unknown(pg, scenario):
    """A refund submitted to a provider that never answered."""
    state = scenario.state
    row = next(item for item in state.refunds.values() if item.status == "reconciliation_required")
    with pg.session() as db:
        base(db, scenario)
        put_refund(db, row, state)
    return row


class StaleVersion(Exception):
    pass


REFUND = ("SELECT status, version, amount, currency, provider_idempotency_key, provider_refund_id, confirmed_at "
          "FROM finance.refund WHERE id=%s")


def test_unknown_outcome_is_unchanged_after_a_server_crash(pg, unknown):
    pg.cluster.stop("immediate")
    pg.cluster.start()
    with pg.session() as db:
        assert rows(db, REFUND, (unknown.id,)) == [
            ("reconciliation_required", unknown.version, Decimal("0.000001"), "USD", "provider-key-unknown", None, None)]


def test_resending_with_the_same_provider_key_keeps_one_refund(pg, unknown):
    def resend(db):  # FinanceControlService.execute_refund prepare(): same key, version + 1, status kept
        done = db.execute("UPDATE finance.refund SET provider_idempotency_key=%s WHERE id=%s AND version=%s",
                          (unknown.provider_idempotency_key, unknown.id, unknown.version))
        if done.rowcount != 1:
            raise StaleVersion

    assert isinstance(race(pg, resend, resend), StaleVersion)
    with pg.session() as db:
        assert rows(db, "SELECT id, status, version FROM finance.refund WHERE provider_idempotency_key=%s",
                    (unknown.provider_idempotency_key,)) == [(unknown.id, "reconciliation_required", unknown.version + 1)]


def test_provider_key_is_fixed_and_belongs_to_one_refund(pg, unknown, scenario):
    for value in ("another-provider-key", None):
        with pytest.raises(errors.CheckViolation, match="fixed once submitted"), pg.session() as db:
            db.execute("UPDATE finance.refund SET provider_idempotency_key=%s, status='failed' WHERE id=%s", (value, unknown.id))
    with pytest.raises(errors.UniqueViolation) as taken, pg.session() as db:
        put(db, "refunds", unknown, scenario.state, id=str(uuid4()), idempotency_key="another-request")
    assert taken.value.diag.constraint_name == "ux_m14_refund_provider_idempotency_key"
    with pytest.raises(errors.CheckViolation, match="m14_refund_submission_key_ck"), pg.session() as db:
        put(db, "refunds", unknown, scenario.state, id=str(uuid4()), idempotency_key="another-request", provider_idempotency_key=None)


def test_confirming_takes_two_updates_to_match_the_service_version(pg, unknown, scenario):
    """The service adds two versions in one transaction. Each UPDATE adds one."""
    provider = FakeRefundProvider()
    provider.register("provider-key-unknown", RefundProviderResult("confirmed", "psp-late", NOW))
    provider._submitted.add("provider-key-unknown")
    repository = InMemoryRepository()
    repository.replace_for_test(scenario.state)
    service = FinanceControlService(repository, provider, scenario.statements, scenario.evidence, FakeTaxMappings(),
                                    clock=lambda: NOW, refund_eligibility=FakeRefundEligibility())
    result = service.execute_refund(PAYER, unknown.id, {
        "approval_record_id": unknown.id, "original_payment_id": unknown.original_payment_id,
        "provider_idempotency_key": "provider-key-unknown", "last_provider_status": "not_submitted",
    }, expected_version=unknown.version, idempotency_key="late-confirmation").data
    with pg.session() as db:  # prepare() commits first
        db.execute("UPDATE finance.refund SET status=status WHERE id=%s", (unknown.id,))
    with pg.session() as db:
        for status in ("confirmed", "accounting_adjusted"):
            db.execute("UPDATE finance.refund SET status=%s WHERE id=%s", (status, unknown.id))
        [(version,)] = rows(db, "SELECT version FROM finance.refund WHERE id=%s", (unknown.id,))
    # finalize() and _finalize_refund_confirmed() each add one.
    assert (result["state"], result["version"]) == ("accounting_adjusted", version) == ("accounting_adjusted", unknown.version + 3)


# ---- two connections -------------------------------------------------------------------


def race(pg, first, second, *, commit_first=True):
    """Keep ``first`` open until ``second`` really waits for it, then end ``first``. Returns the error of ``second``."""
    pids: list[int] = []

    def competitor():
        try:
            with pg.session() as db:
                pids.append(db.info.backend_pid)
                second(db)
        except (psycopg.Error, StaleVersion) as exc:
            return exc

    with ThreadPoolExecutor(1) as pool:
        with pg.session() as db:
            first(db)
            waiting = pool.submit(competitor)
            deadline = time.monotonic() + 15
            while not (pids and pg.admin("SELECT %s = ANY(pg_blocking_pids(%s))", (db.info.backend_pid, pids[0])) == [(True,)]):
                assert not waiting.done(), f"the second connection never waited: {waiting.result()!r}"
                assert time.monotonic() < deadline, "the second connection never waited"
                time.sleep(0.01)
            if not commit_first:
                db.rollback()
        return waiting.result(timeout=30)


def competing(name, state):
    """An insert that repeats one dedup key with a new row ID, the constraint that decides, and its table."""
    def pick(collection, status=None):
        return next(row for row in getattr(state, collection).values() if status in (None, getattr(row, "status", None)))

    # base() already holds the scenario's run and recognition, so those two compete for a new key.
    records = {
        "refund": ("refunds", pick("refunds", "reconciliation_required"), FRESH, "refund_tenant_id_idempotency_key_key"),
        "revenue_run": ("revenue_runs", pick("revenue_runs"), {"run_key": "competing"}, "revenue_run_tenant_id_run_key_key"),
        "settlement_import": ("settlement_imports", pick("settlement_imports"), {}, "ux_m14_settlement_import_statement"),
        "recognition": ("revenue_recognitions", pick("revenue_recognitions"), {"recognition_key": "competing"},
                        "revenue_recognition_tenant_id_recognition_key_key"),
        "intent": ("refund_intents", pick("refund_intents", "prepared"), {}, "refund_intent_tenant_id_intent_key_key"),
    }
    if name in records:
        collection, row, changes, constraint = records[name]
        return lambda db: put(db, collection, row, state, **{**changes, "id": str(uuid4())}), constraint, TABLES[collection].name
    if name == "settlement":  # the same provider transaction in a different batch
        row = pick("settlements")
        return (lambda db: put(db, "settlements", row, state, id=str(uuid4()), provider_settlement_id=str(uuid4())),
                "ux_m14_settlement_provider_transaction", "finance.settlement")
    if name == "callback":
        (_, key), row = next(iter(state.webhook_receipts.items()))
        return lambda db: put_callback(db, key, row), "provider_callback_receipt_pkey", "finance.provider_callback_receipt"
    receipt = next(iter(state.idempotency.values()))
    # PostgreSQL shortens this generated name to 63 characters.
    return lambda db: put_receipt(db, receipt), "idempotency_record_tenant_id_actor_id_operation", "core.idempotency_record"


@pytest.mark.parametrize("commit_first", [True, False], ids=["first-commits", "first-rolls-back"])
@pytest.mark.parametrize("name", ["refund", "revenue_run", "settlement_import", "settlement", "recognition", "intent",
                                  "callback", "receipt"])
def test_same_dedup_key_on_two_connections_succeeds_once(pg, scenario, name, commit_first):
    with pg.session() as db:
        base(db, scenario)
    attempt, constraint, table = competing(name, scenario.state)
    [(before,)] = pg.admin(f"SELECT count(*) FROM {table}")
    second = race(pg, attempt, attempt, commit_first=commit_first)
    if commit_first:
        assert isinstance(second, errors.UniqueViolation) and second.diag.constraint_name.startswith(constraint), second
    else:
        assert second is None
    assert pg.admin(f"SELECT count(*) FROM {table}") == [(before + 1,)]


def test_rejected_settlement_file_can_be_sent_again(pg, scenario):
    row = next(iter(scenario.state.settlement_imports.values()))
    with pg.session() as db:
        for status in ("rejected", "rejected", "exceptions"):
            put(db, "settlement_imports", row, scenario.state, id=str(uuid4()), status=status)
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute("UPDATE finance.settlement_import SET declared_gross=declared_gross+1")
        assert db.execute("UPDATE finance.settlement_import SET matched_count=2 WHERE status='exceptions' RETURNING version").fetchone() == (2,)


def test_journal_belongs_to_one_live_export(stored, scenario):
    state = scenario.state
    [export] = state.accounting_exports.values()
    journal, = export.accepted_journal_ids
    rejected, = export.rejected_journal_ids
    other = str(uuid4())
    with stored.session() as db:
        put(db, "accounting_exports", export, state, id=other, export_sha256="c" * 64)
    claim = "UPDATE finance.accounting_export_journal SET export_id=%s WHERE journal_id=%s"
    with pytest.raises(errors.UniqueViolation), stored.session() as db:
        insert(db, "finance.accounting_export_journal", tenant_id=TENANT, journal_id=journal, export_id=other)
    with pytest.raises(errors.CheckViolation, match="live export"), stored.session() as db:
        db.execute(claim, (other, journal))
    with stored.session() as db:
        db.execute("UPDATE finance.accounting_export SET status='failed' WHERE id=%s", (export.id,))
    with pytest.raises(errors.CheckViolation, match="live export"), stored.session() as db:
        db.execute(claim, (other, journal))
    with stored.session() as db:
        assert db.execute(claim, (other, rejected)).rowcount == 1


# ---- amounts -----------------------------------------------------------------------------


@pytest.mark.parametrize(("amount", "currency"), [
    ("99999999999999.999999", "TWD"), ("0.000001", "USD"), ("1050.10", "JPY"), ("33.333333", "TWD"),
])
def test_amounts_and_currency_are_exact_at_the_declared_scale(pg, scenario, amount, currency):
    state, value = scenario.state, Decimal(amount)
    assert domain.parse_money(money(amount, currency), "amount") == (value, currency)
    with pg.session() as db:
        for row in state.invoices.values():
            put_invoice(db, row, state)
        for row in state.payments.values():
            put(db, "payments", row, state, amount=value, currency=currency)
        put(db, "refunds", next(iter(state.refunds.values())), state, amount=value, approved_amount=value, currency=currency)
        put(db, "settlements", next(iter(state.settlements.values())), state,
            gross_amount=value, fee_amount=value, net_amount=0, currency=currency)
        put(db, "settlement_imports", next(iter(state.settlement_imports.values())), state, currency=currency, status="matched",
            **{name: value for name in ("declared_gross", "declared_fee", "gross", "fee")}, declared_net=0, net=0)
        put(db, "revenue_runs", next(iter(state.revenue_runs.values())), state,
            recognized_untaxed_total=value, deferred_remaining=value, currency=currency)
    with pg.session() as db:
        for query in (
            "SELECT amount, amount, currency FROM finance.payment WHERE provider='synthetic_payment_provider'",
            "SELECT amount, approved_amount, currency FROM finance.refund",
            "SELECT gross_amount, fee_amount, currency FROM finance.settlement WHERE source_line IS NOT NULL",
            "SELECT declared_gross, fee, currency FROM finance.settlement_import",
            "SELECT recognized_untaxed_total, deferred_remaining, currency FROM finance.revenue_run WHERE run_key<>'synthetic-revenue-run'",
        ):
            found = rows(db, query)
            assert found and set(found) == {(value, value, currency)}, query
            assert {str(row[0]) for row in found} == {f"{value:.6f}"}, query


def test_finer_amounts_are_rounded_silently_so_the_adapter_must_compare(pg, scenario):
    """numeric(20,6) rounds before any CHECK runs. RETURNING is the only way to notice."""
    row = next(iter(scenario.state.settlement_imports.values()))
    sent = Decimal("1.0000005")
    with pg.session() as db:
        put(db, "settlement_imports", row, scenario.state, declared_gross=sent, declared_fee=0, declared_net=sent, status="received")
        [(stored_value,)] = rows(db, "SELECT declared_gross FROM finance.settlement_import")
    assert stored_value == Decimal("1.000001") != sent
    with pytest.raises(errors.NumericValueOutOfRange), pg.session() as db:
        put(db, "settlement_imports", row, scenario.state, id=str(uuid4()), declared_gross=Decimal("100000000000000"))


# ---- atomicity ------------------------------------------------------------------------------

COMMAND_TABLES = ["finance.refund", "finance.refund_allocation", "finance.refund_intent", "finance.settlement_import",
                  "core.audit_event", "core.outbox", "core.idempotency_record", "finance.command_response"]


@pytest.mark.parametrize("fail_after", ["business", "consume", "audit", "outbox", "receipt", "commit"])
def test_failure_midway_leaves_nothing(pg, scenario, intent, fail_after):
    state = scenario.state
    snapshot = ("SELECT " + ",".join(f"(SELECT count(*) FROM {table})" for table in COMMAND_TABLES)
                + ", (SELECT string_agg(status, ',') FROM finance.refund_intent)")
    receipt = state.idempotency[TENANT, MAKER, "request_refund", intent.row.key]
    event = next(iter(state.outbox.values()))
    audit = next(e for e in state.audit_events if e.action == "m14.request_refund")

    def command(db, failing=None):
        steps = {
            "business": lambda: put_refund(db, intent.refund, state, **FRESH),
            "consume": lambda: consume(db, intent.row),
            "audit": lambda: put_audit(db, audit),
            "outbox": lambda: put_outbox(db, event),
            "receipt": lambda: put_receipt(db, receipt),
        }
        if failing == "commit":
            del steps["consume"]  # every statement succeeds, then the deferred check refuses the commit
        for name, step in steps.items():
            step()
            if name == failing:
                db.execute("SELECT 1/0")

    before = pg.admin(snapshot)
    with pytest.raises(errors.CheckViolation if fail_after == "commit" else errors.DivisionByZero), pg.session() as db:
        command(db, fail_after)
    assert pg.admin(snapshot) == before
    with pg.session() as db:
        command(db)
    [after] = pg.admin(snapshot)
    assert [new - old for new, old in zip(after[:-1], before[0][:-1])] == [1, 5, 0, 0, 1, 1, 1, 1]
    assert after[-1] == "accepted"


# ---- where the database is stricter than the current service ------------------------------------


def test_service_versions_and_outbox_keys_and_missing_references(pg, scenario):
    """Exercise the current service keys, then explicitly collide them in the database."""
    s = Scenario()
    line = (6, "100", "5")
    twice, _ = s.paid([line, line], "TWD", "psp-same-period")
    s.call("create_payment_intent", OPERATOR, {
        "application_id": APPLICATION, "amount": money("100"), "method": "card", "return_route": "application_progress"})
    unlinked = next(row for row in s.state.payments.values() if row.invoice_id is None)
    with pg.session() as db:
        put_invoice(db, s.state.invoices[TENANT, twice["id"]], s.state)
        first, second = s.state.service_schedules.values()
        assert (first.schedule_version, second.schedule_version) == (1, 2)
        for row in (first, second):
            put(db, "service_schedules", row, s.state)
    with pytest.raises(errors.UniqueViolation) as same_period, pg.session() as db:
        put(db, "service_schedules", second, s.state, id=str(uuid4()), schedule_version=first.schedule_version)
    assert same_period.value.diag.table_name == "service_schedule"
    with pytest.raises(errors.ForeignKeyViolation) as customer, pg.session() as db:
        put(db, "payments", unlinked, s.state)
    assert customer.value.diag.constraint_name == "payment_tenant_id_customer_id_fkey"

    for who in (COMPLIANCE, ADMIN):  # two people, one Idempotency-Key, two holds
        s.call("create_legal_hold", actor(who, "compliance_supervisor"), {
            "scope": "refund", "subject_ids": [str(uuid4())], "reason_code": "dispute",
            "authority_evidence_asset_id": ASSET, "review_due_at": "2026-06-01T00:00:00Z"}, key="shared-key")
    events = [event for event in s.state.outbox.values() if event.event_type == "audit.legal_hold_changed"]
    assert len(events) == 2
    assert events[0].idempotency_key != events[1].idempotency_key
    with pg.session() as db:
        for event in events:
            put_outbox(db, event)
    with pytest.raises(errors.UniqueViolation) as outbox, pg.session() as db:
        put_outbox(db, replace(events[1], event_id=str(uuid4()), aggregate_id=str(uuid4()),
                               idempotency_key=events[0].idempotency_key))
    assert outbox.value.diag.constraint_name == "outbox_tenant_id_producer_idempotency_key_key"

    export = next(iter(scenario.state.accounting_exports.values()))
    with pytest.raises(errors.ForeignKeyViolation) as asset_id, pg.session() as db:
        put(db, "accounting_exports", export, scenario.state)
    assert asset_id.value.diag.constraint_name == "accounting_export_tenant_id_asset_id_fkey"


def test_the_service_and_database_deduplicate_a_resent_file(pg):
    s = Scenario()
    s.statements.register(TENANT, ASSET, "b" * 64, [])
    body = {"provider": "psp", "batch_ref": "batch-1", "settlement_date": "2026-01-03", "statement_asset_id": ASSET,
            "statement_sha256": "b" * 64, "format_version": "v1", "declared_count": 0, "declared_gross": money("0"),
            "declared_fee": money("0"), "declared_net": money("0")}
    first = s.call("import_settlement", OPERATOR, body)
    assert s.call("import_settlement", OPERATOR, body) == first
    row, = s.state.settlement_imports.values()
    with pg.session() as db:
        put(db, "settlement_imports", row, s.state)
    with pytest.raises(errors.UniqueViolation) as same_file, pg.session() as db:
        put(db, "settlement_imports", row, s.state, id=str(uuid4()))
    assert same_file.value.diag.constraint_name == "ux_m14_settlement_import_statement"


# ---- isolation --------------------------------------------------------------------------------


def test_new_tables_are_exactly_the_listed_ones_and_force_rls(cluster):
    query = """SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity,
                      (SELECT array_agg(p.polname::text) FROM pg_policy p WHERE p.polrelid = c.oid
                       AND p.polqual IS NOT NULL AND p.polwithcheck IS NOT NULL)
               FROM pg_class c WHERE c.relnamespace = 'finance'::regnamespace AND c.relkind = 'r'"""
    with cluster.connect("baseline") as old, cluster.connect("supplemented") as new:
        known = {row[0] for row in old.execute(query)}
        added = {row[0]: row[1:] for row in new.execute(query) if row[0] not in known}
    assert added == {name: (True, ["tenant_isolation"]) for name in NEW_TABLES}


@pytest.mark.parametrize("table", NEW_TABLES)
def test_other_tenants_missing_tenant_and_other_roles_are_refused(stored, table):
    name = f"finance.{table}"
    copy = f"INSERT INTO {name} SELECT * FROM jsonb_populate_record(NULL::{name}, %s)"
    [(row, total)] = stored.admin(f"SELECT to_jsonb(t), count(*) OVER () FROM {name} t LIMIT 1")
    with stored.session() as db:
        assert db.execute(f"SELECT row_security_active('{name}'), count(*) FROM {name}").fetchone() == (True, total)
    writable = stored.admin("SELECT has_table_privilege('longhao_m14', %s, 'UPDATE')", (name,)) == [(True,)]
    for tenant in (OTHER, None):
        with stored.session(tenant) as db:
            assert db.execute(f"SELECT count(*) FROM {name}").fetchone() == (0,)
            if writable:
                assert db.execute(f"UPDATE {name} SET tenant_id=tenant_id").rowcount == 0
        with pytest.raises(errors.InsufficientPrivilege, match="row-level security"), stored.session(tenant) as db:
            db.execute(copy, (Jsonb(row),))
    with pytest.raises(errors.InsufficientPrivilege, match="permission denied"), stored.session() as db:
        db.execute(f"DELETE FROM {name}")
    if not writable:
        with pytest.raises(errors.InsufficientPrivilege, match="permission denied"), stored.session() as db:
            db.execute(f"UPDATE {name} SET tenant_id=tenant_id")
    with pytest.raises(errors.InsufficientPrivilege), stored.session(user="fixture_m12") as db:
        db.execute(f"SELECT 1 FROM {name}")
    assert stored.admin(f"SELECT count(*) FROM {name}") == [(total,)]


def test_append_only_evidence_rejects_changes_even_from_the_owner(stored):
    for table in ("provider_callback_receipt", "legal_hold_subject", "command_response"):
        for statement in (f"UPDATE finance.{table} SET tenant_id=tenant_id", f"DELETE FROM finance.{table}"):
            with pytest.raises(errors.CheckViolation, match="append-only"):
                stored.admin(statement)


def test_references_cannot_cross_tenants(pg, scenario):
    """The composite foreign keys refuse another tenant's payment even with a valid tenant setting."""
    pg.admin("INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label) "
             "VALUES (%s, %s, 'other-maker', 'human', 'synthetic') RETURNING id", (OTHER, MAKER))
    row = next(item for item in scenario.state.refund_intents.values() if item.status == "prepared")
    with pg.session() as db:
        base(db, scenario)
    with pytest.raises(errors.ForeignKeyViolation), pg.session(OTHER) as db:
        put(db, "refund_intents", row, scenario.state, tenant_id=OTHER)
