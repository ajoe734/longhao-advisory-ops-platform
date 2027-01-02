"""UX5-LEDGER: finance_control keeps its records in PostgreSQL and finds them after a restart.

Every case goes through the production PostgresRepository and FinanceControlService, and the
host cases through module discovery and HTTP. The disposable cluster and the scenario helpers
are those of tests/diagnostics/test_ux5_finance_control_persistence.py. A missing PostgreSQL
toolchain is a failure there, never a skip. Payment, statement, tax, evidence and file adapters
are synthetic stand-ins for the external systems.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import fields, replace
from datetime import timedelta
from decimal import Decimal
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "apps/api/src"), str(ROOT)]

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.types import PlatformError, Principal
from modules.finance_control.automation import LocalReconciliationAssistant, ReconciliationNarrationService
from modules.finance_control.domain import (
    ConflictError, DependencyUnavailableError, Job, NotFoundError, StaleVersionError, ValidationError, canonical_hash, wire_time,
)
from modules.finance_control.plugin import M14Host
from modules.finance_control.ports import (
    FakeEvidenceAssets, FakeRecognitionPolicies, FakeRefundEligibility, FakeRefundProvider, FakeSettlementStatements, FakeTaxMappings,
    RefundEligibility, RefundProviderResult, SettlementLine,
)
from modules.finance_control.postgres_repository import PostgresRepository, _bind, _Unit
from modules.finance_control.repository import InMemoryRepository, StoreState
from modules.finance_control.service import FinanceControlService
from tests.diagnostics.test_ux5_finance_control_persistence import (  # noqa: F401 (fixtures)
    APPLICATION, ADMIN, ASSET, CHECKER, COMPLIANCE, CONTRACT_ID, CUSTOMER, MAKER, NOW, OPERATOR, OTHER, OWNER, PAYER, POLICY,
    PSP, RETENTION, REVIEWER, SERVICE, TENANT, WORKER, Scenario, actor, cluster, insert, money, pg,
)
from tests.modules.finance_control import test_ux5_refund_restore_identity as identity
from workers.tasks.finance_control.tasks import LocalEventBus, OutboxPublisher, TaskRunner

API = "/api/v1"
SEEDED = ("revenue_recognition", "service_schedule", "revenue_run", "settlement", "payment", "invoice_line", "invoice")


# ---- adapters and helpers -----------------------------------------------------------


class HostRefunds(FakeRefundProvider):
    is_fake = False


class HostStatements(FakeSettlementStatements):
    is_fake = False


class HostEvidence(FakeEvidenceAssets):
    is_fake = False


class HostTaxes(FakeTaxMappings):
    is_fake = False


class HostPolicies(FakeRecognitionPolicies):
    is_fake = False


class HostFiles:
    """Registers the file the way a storage adapter would, on its own connection."""

    is_fake = False

    def __init__(self, admin):
        self.admin, self.stored = admin, []

    def store(self, tenant_id, export_sha256, export_format, journals):
        uid = str(uuid5(NAMESPACE_URL, f"{tenant_id}:{export_sha256}:{export_format}"))
        self.stored.append((export_sha256, journals))
        self.admin("""INSERT INTO core.object_asset (tenant_id, id, storage_key, object_version, sha256, byte_length, media_type,
                          classification, key_ref, retention_policy_id)
                      VALUES (%s, %s, %s, '1', %s, 1, 'application/json', 'internal', 'synthetic-not-a-key', %s)
                      ON CONFLICT DO NOTHING RETURNING id""",
                   (tenant_id, uid, f"synthetic/{uid}", canonical_hash(journals), RETENTION))
        return uid


def settled(state: StoreState) -> dict:
    """State without the three values the database owns: its clock and two version counters."""
    plain = {}
    for f in fields(StoreState):
        if f.name == "audit_events":
            continue
        value = deepcopy(getattr(state, f.name))
        for row in value.values() if isinstance(value, dict) else ():
            if f.name != "jobs" and hasattr(row, "updated_at"):
                row.updated_at = None
            if f.name in {"journals", "invoices"}:
                row.version = None
            if f.name == "idempotency" and row.error:
                row.error = (type(row.error).__name__, vars(row.error))
        plain[f.name] = value
    return plain


class Checked:
    """After every commit, a new connection must read exactly what the service left behind."""

    is_fake = False

    def __init__(self, store):
        self.store, self.commits = store, 0

    def for_tenant(self, tenant):
        inner = self.store.for_tenant(tenant)

        def atomic(callback):
            left = {}

            def run(state):
                result = callback(state)
                left.update(settled(state))
                return result

            result = inner.atomic(run)
            assert settled(inner.read(lambda state: state)) == left
            self.commits += 1
            return result

        return SimpleNamespace(is_fake=False, atomic=atomic, read=inner.read, application_customer=inner.application_customer)


class Durable(Scenario):
    """The DEV-9 scenario with the production repository. ``restart`` keeps only the outside world."""

    def __init__(self, pg):
        super().__init__()
        self.pg = pg
        self.dsn = f"host={pg.cluster.root} port=5432 user=fixture_m14 dbname={pg.name}"
        self.files, self.taxes = HostFiles(pg.admin), HostTaxes()
        self.taxes.approve(TENANT, "TW_VAT_5", "tax-v1")
        self.restart()

    def restart(self, *, crash=False):
        if crash:
            self.pg.cluster.stop("immediate")
            self.pg.cluster.start()
        self.repository = Checked(PostgresRepository(self.dsn))
        self.service = self.new_service(self.repository)
        return self

    def new_service(self, repository, **changes):
        return FinanceControlService(repository, self.provider, self.statements, self.evidence, self.taxes,
                                     **{"clock": lambda: NOW, "refund_eligibility": FakeRefundEligibility(),
                                        "export_files": self.files, "recognition_policies": HostPolicies(POLICY),
                                        **changes})

    @property
    def tenant(self):
        return self.repository.store.for_tenant(TENANT)

    @property
    def state(self):
        return self.tenant.read(lambda state: state)

    def event(self, handler, event_type, producer, aggregate_type, payload, *, aggregate=None, sequence=1, stored=True):
        envelope = {
            "event_id": str(uuid4()), "event_type": event_type, "schema_version": "1.0.0", "tenant_id": TENANT,
            "producer": producer, "aggregate_type": aggregate_type, "aggregate_id": aggregate or str(uuid4()),
            "aggregate_version": sequence, "sequence_no": sequence, "correlation_id": str(uuid4()),
            "idempotency_key": str(uuid4()), "classification": "internal", "payload": payload,
        }
        if stored:
            self.publish(envelope)
        return envelope, lambda: getattr(self.service, handler)(envelope)

    def publish(self, envelope):
        with self.pg.cluster.connect(self.pg.name) as db:
            insert(db, "core.outbox", **envelope, payload_sha256=canonical_hash(envelope["payload"]), occurred_at=NOW, emitted_at=NOW)

    def activate(self):
        for handler, kind, payload in (
            ("apply_application_company_decided", "application.company_decided", {
                "application_id": APPLICATION, "acceptance_id": str(uuid4()), "decision": "accept", "contract_id": CONTRACT_ID}),
            ("apply_contract_effective", "contract.effective", {
                "contract_id": CONTRACT_ID, "customer_id": CUSTOMER, "effective_at": "2025-12-31T16:00:00Z",
                "service_starts_at": "2025-12-31T16:00:00Z", "service_ends_at": "2026-12-31T16:00:00Z"}),
        ):
            assert self.event(handler, kind, "M02", kind.split(".")[0], payload)[1]()["status"] == "applied"

    def statement(self, *lines, batch="batch-1", digest="b" * 64):
        rows = [SettlementLine(ref, Decimal(gross), Decimal(fee), Decimal(gross) - Decimal(fee), "TWD", f"bank-{ref}")
                for ref, gross, fee in lines]
        self.statements.register(TENANT, ASSET, digest, rows)
        total = {name: money(str(sum((getattr(row, f"{name}_amount") for row in rows), Decimal(0)))) for name in ("gross", "fee", "net")}
        return {"provider": "synthetic_payment_provider", "batch_ref": batch, "settlement_date": "2026-01-03",
                "statement_asset_id": ASSET, "statement_sha256": digest, "format_version": "v1", "declared_count": len(rows),
                **{f"declared_{name}": value for name, value in total.items()}}

    def calculate(self):
        return self.call("run_revenue_recognition", OPERATOR, {
            "period_start": "2026-01-01", "period_end": "2026-02-01", "recognition_policy_version": POLICY,
            "cutoff_at": "2026-02-01T00:00:00Z", "dry_run": False})

    def post(self, run, who=REVIEWER, **options):
        return self.call("approve_revenue_run", who, run["id"], {
            "decision": "approve", "reason_code": "ok", "review_evidence_id": ASSET,
            "calculation_manifest_sha256": run["calculation_manifest_sha256"]}, expected_version=run["version"], **options)

    def export(self, journals, **options):
        return self.call("create_accounting_export", OPERATOR, {
            "period_start": "2026-01-01", "period_end": "2026-04-01", "journal_ids": journals,
            "account_mapping_version": "synthetic-accounts", "tax_mapping_version": "tax-v1", "export_format": "json_v1"}, **options)


@pytest.fixture(autouse=True)
def _isolated_refund_journal(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "m14-state"))
    monkeypatch.delenv("LONGHAO_REFUND_LOOKUP_ONLY", raising=False)


@pytest.fixture
def history(pg):  # noqa: F811
    """The central seed as is: finance rows from before the supplement."""
    return pg


@pytest.fixture
def desk(history):
    with history.cluster.connect(history.name) as db:
        db.execute("SET LOCAL session_replication_role = replica")
        for table in SEEDED:
            db.execute(f"DELETE FROM finance.{table}")
    return Durable(history)


# ---- records survive a restart ---------------------------------------------------------


def test_the_whole_money_trail_continues_across_crashes(desk):
    """Receivable, receipt, settlement, recognition, refund, export and its acknowledgement, with a crash between steps."""
    desk.activate()
    invoice, payment = desk.paid([(1, "1000.123456", "50.000001"), (2, "2000.5", "100.25")], "TWD", "psp-twd")
    desk.restart(crash=True)

    paid = invoice["total_amount"]["amount"]
    batch = desk.call("import_settlement", OPERATOR, desk.statement(("psp-twd", paid, "30.000001"), ("psp-late", "9.5", "0.5")))
    assert (batch["state"], batch["matched_count"], batch["exception_count"]) == ("exceptions", 1, 1)
    desk.restart(crash=True)

    [item] = desk.service.list_reconciliation_items(REVIEWER).data["items"]
    assert (item["difference_type"], item["actual_amount"], item["state"]) == ("unmatched_settlement", money("9.5"), "open")
    held = desk.call("resolve_reconciliation_item", REVIEWER, item["id"], {
        "decision": "reject", "reason_code": "need_bank_copy", "evidence_asset_id": ASSET}, expected_version=item["version"])
    assert (held["state"], held["version"]) == ("investigating", 2)

    run = desk.calculate()
    assert run["recognized_untaxed_total"] == money("1000.123456")
    desk.restart(crash=True)
    posted = desk.post(run)
    assert (posted["state"], len(posted["journal_ids"])) == ("posted", 1)
    [recognition] = desk.state.revenue_recognitions.values()

    key, body = desk.reserve(desk.draft(invoice, payment, [
        (1, None, "100.000001", "0", "5"), (0, recognition.id, "0", "10.5", "0"), (1, None, "7", "0", "0")]))
    stale_key, stale = desk.reserve(desk.draft(invoice, payment, [(1, None, "50", "0", "0")]))
    desk.restart(crash=True)
    refund = desk.request(key, body)
    with pytest.raises(ConflictError):  # the first request changed the balance; the refusal is remembered
        desk.request(stale_key, stale)
    assert desk.state.refund_intents[TENANT, stale_key].status == "returned"
    executed = desk.execute(refund, "provider-key-1")
    assert executed["state"] == "reconciliation_required"
    desk.restart(crash=True)

    desk.call("receive_refund_webhook", PSP, {
        "event_id": str(uuid4()), "refund_id": refund["id"], "provider_refund_ref": "psp-refund-1", "status": "confirmed",
        "amount": executed["approved_amount"], "provider_occurred_at": "2026-03-09T00:00:00Z", "evidence_asset_id": ASSET})
    with pytest.raises(ConflictError) as blocked:  # the bank difference of January is still under investigation
        desk.export([row.id for row in desk.state.journals.values()])
    assert blocked.value.code == "period_close_blocked"
    desk.call("resolve_reconciliation_item", REVIEWER, item["id"], {
        "decision": "accept_timing", "reason_code": "bank_copy_received", "evidence_asset_id": ASSET}, expected_version=2)
    export = desk.export([row.id for row in desk.state.journals.values()])
    desk.restart(crash=True)
    first, second = desk.state.accounting_exports[TENANT, export["id"]].journal_ids
    acknowledged = desk.call("acknowledge_accounting_export", actor(WORKER, "accounting_adapter", kind="service"), export["id"], {
        "event_id": str(uuid4()), "external_batch_ref": "erp-1", "export_sha256": export["export_sha256"], "status": "accepted",
        "accepted_journal_ids": [first, second], "rejected_journal_ids": [], "rejection_evidence_asset_id": ASSET})
    assert acknowledged["state"] == "acknowledged"
    desk.restart(crash=True)

    trace = desk.service.get_payment_trace(OPERATOR, payment["id"]).data
    assert trace["refunded"] == refund["requested_amount"] and trace["earned_reversed"] == money("10.5")
    assert [row["statement_line"]["provider_transaction_ref"] for row in trace["settlements"]] == ["psp-twd"]
    assert [row["recognition_id"] for row in trace["recognitions"]] == [recognition.id]
    [final] = desk.state.refunds.values()
    assert (final.status, final.provider_refund_ref, len(final.allocations)) == ("accounting_adjusted", "psp-refund-1", 3)
    # Balanced in the database as well, read by a role that is not the module.
    assert desk.pg.admin("SELECT count(*), sum(debit) = sum(credit) FROM finance.journal_line") == [(6, True)]  # two for revenue, four for the refund


def test_a_closed_month_its_correction_and_a_resent_export_survive_crashes(desk):
    """Only days before the termination are earned. The close is locked, then corrected in an open period."""
    desk.activate()
    _, payment = desk.paid([(1, "310", "15.5")], "TWD", "psp-1")
    desk.event("apply_contract_terminated", "contract.terminated", "M02", "contract", {
        "contract_id": CONTRACT_ID, "customer_id": CUSTOMER, "terminated_at": "2026-01-11T00:00:00Z",
        "refund_evaluation_required": True}, aggregate=str(uuid4()))[1]()
    run = desk.post(desk.calculate())
    assert run["recognized_untaxed_total"] == money("100") and run["accounting_date"] == "2026-01-31"
    desk.restart(crash=True)

    period = {"period_start": "2026-01-01", "period_end": "2026-02-01"}
    desk.call("import_settlement", OPERATOR, desk.statement(("psp-1", "325.5", "3")))
    accounting = actor(WORKER, "accounting_adapter", kind="service")

    def send(status):
        export = desk.call("create_accounting_export", OPERATOR, {
            **period, "journal_ids": run["journal_ids"], "account_mapping_version": "synthetic-accounts",
            "tax_mapping_version": "tax-v1", "export_format": "json_v1"})
        desk.call("acknowledge_accounting_export", accounting, export["id"], {
            "event_id": str(uuid4()), "external_batch_ref": "erp", "export_sha256": export["export_sha256"], "status": status,
            "accepted_journal_ids": run["journal_ids"] if status == "accepted" else [],
            "rejected_journal_ids": [] if status == "accepted" else run["journal_ids"], "rejection_evidence_asset_id": ASSET})
        desk.restart(crash=True)
        return export

    returned, accepted = send("rejected"), send("accepted")
    assert accepted["id"] != returned["id"] and accepted["replaces_export_id"] == returned["id"]

    key = "2026-01-01:2026-02-01"
    view = desk.service.get_period_close(REVIEWER, key).data
    assert (view["state"], view["blockers"]) == ("approval_pending", [])
    closed = desk.call("approve_period_close", REVIEWER, key, {
        "control_sha256": view["control_sha256"], "disclosures": [], "reason_code": "reviewed", "review_evidence_id": ASSET})
    assert (closed["state"], closed["close_version"]) == ("closed", 1)
    desk.restart(crash=True)

    [recognition] = desk.state.revenue_recognitions.values()
    correction = desk.call("request_period_correction", OPERATOR, {
        "recognition_id": recognition.id, "amount": money("10"), "reason_code": "late_evidence", "evidence_asset_id": ASSET})
    desk.restart(crash=True)
    posted = desk.call("approve_period_correction", REVIEWER, correction["id"], {
        "decision": "approve", "reason_code": "agreed", "review_evidence_id": ASSET, "accounting_date": "2026-03-10"}, expected_version=1)
    assert (posted["state"], posted["version"]) == ("posted", 2)
    desk.restart(crash=True)
    after = desk.service.get_period_close(REVIEWER, key).data
    assert after["versions"][0] == closed["versions"][0] and after["restated"] and after["close_version"] == 2
    assert desk.service.get_payment_trace(OPERATOR, payment["id"]).data["prepayment_remaining"] == money("220")
    # The database refuses to rewrite an approved close, whoever asks through the module role.
    with pytest.raises(Exception, match="evidence|permission"):
        with desk.pg.cluster.connect(desk.pg.name) as db:
            db.execute("UPDATE finance.period_close SET reason_code = 'changed'")


def test_another_process_finishes_what_this_one_prepared(desk):
    desk.activate()
    desk.paid([(1, "100", "5")], "TWD", "psp-1")
    run = desk.calculate()
    script = f"""
import sys
sys.path[:0] = {[str(ROOT / "apps/api/src"), str(ROOT)]!r}
from modules.finance_control.domain import ActorContext
from modules.finance_control.ports import FakeEvidenceAssets, FakeRecognitionPolicies, FakeRefundProvider, FakeSettlementStatements, FakeTaxMappings
from modules.finance_control.postgres_repository import PostgresRepository
from modules.finance_control.service import FinanceControlService
evidence = FakeEvidenceAssets(); evidence.add({TENANT!r}, {ASSET!r})
service = FinanceControlService(PostgresRepository({desk.dsn!r}), FakeRefundProvider(), FakeSettlementStatements(), evidence, FakeTaxMappings(),
                                recognition_policies=FakeRecognitionPolicies({POLICY!r}))
print(service.approve_revenue_run(ActorContext({TENANT!r}, {CHECKER!r}, frozenset(["finance_checker"])), {run["id"]!r}, {{
    "decision": "approve", "reason_code": "ok", "review_evidence_id": {ASSET!r},
    "calculation_manifest_sha256": {run["calculation_manifest_sha256"]!r}}}, expected_version=1, idempotency_key="other-process").data["state"])
"""
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120,
                          env={key: value for key, value in os.environ.items() if not key.startswith("PG")})
    assert (done.returncode, done.stdout.strip()) == (0, "posted"), done.stderr
    assert desk.service.get_revenue_run(REVIEWER, run["id"]).data["state"] == "posted"


def test_a_resent_command_returns_the_original_after_a_restart(desk):
    desk.activate()
    desk.paid([(1, "100", "5")], "TWD", "psp-1")
    run = desk.calculate()
    first = desk.post(run, key="approve-once")
    before = settled(desk.state)
    desk.restart(crash=True)
    again = desk.service.approve_revenue_run(REVIEWER, run["id"], {
        "decision": "approve", "reason_code": "ok", "review_evidence_id": ASSET,
        "calculation_manifest_sha256": run["calculation_manifest_sha256"]}, expected_version=1, idempotency_key="approve-once")
    assert again.idempotency_replayed and again.data == first and list(again.data) == list(first)
    assert settled(desk.state) == before
    with pytest.raises(ConflictError) as reused:
        desk.post({**run, "calculation_manifest_sha256": "0" * 64}, key="approve-once")
    assert reused.value.code == "idempotency_conflict"


def test_an_unknown_payout_is_looked_up_by_its_original_key_after_a_restart(desk):
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-1")
    refund = desk.call("request_refund", OPERATOR, desk.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    unknown = desk.execute(refund, "provider-key-1")
    assert unknown["state"] == "reconciliation_required"
    desk.restart(crash=True)

    def execute(key):
        return desk.call("execute_refund", PAYER, refund["id"], {
            "approval_record_id": refund["id"], "original_payment_id": payment["id"], "provider_idempotency_key": key,
            "last_provider_status": "not_submitted"}, expected_version=unknown["version"])

    with pytest.raises(ConflictError) as other:
        execute("provider-key-2")
    assert other.value.code == "provider_idempotency_key_mismatch"
    desk.provider.register("provider-key-1", RefundProviderResult("confirmed", "psp-late", NOW))
    assert execute("provider-key-1")["state"] == "accounting_adjusted"
    assert desk.provider.submit_calls == ["provider-key-1"]  # asked again, paid once
    assert len(desk.state.journals) == 1


def test_controls_holds_drafts_and_jobs_are_kept(desk):
    auditor, supervisor = actor(COMPLIANCE, "internal_auditor"), actor(COMPLIANCE, "compliance_supervisor")
    control = desk.call("record_control_exception", auditor, {
        "control_code": "M14-SOD", "severity": "high", "description": "合成例外", "evidence_asset_ids": [ASSET],
        "remediation_owner_id": OWNER, "due_at": "2026-04-01T00:00:00Z"})
    owner = actor(OWNER, "control_remediation_owner")
    steps = [(owner, "add_remediation_evidence"), (owner, "request_closure"), (auditor, "approve_closure"), (auditor, "reopen")]
    for version, (who, action) in enumerate(steps, start=1):
        desk.restart()
        control = desk.call("act_on_control_exception", who, control["id"], {
            "action": action, "reason_code": "ok", "evidence_asset_ids": [ASSET]}, expected_version=version)
    assert (control["state"], control["closed_by"], control["version"]) == ("reopened", None, 5)

    subjects = [str(uuid4()), str(uuid4())]
    hold = desk.call("create_legal_hold", supervisor, {
        "scope": "refund", "subject_ids": subjects, "reason_code": "dispute", "authority_evidence_asset_id": ASSET,
        "review_due_at": "2026-06-01T00:00:00Z"})
    desk.restart()
    assert desk.service.evaluate_purge_candidate(supervisor, "refund", subjects[1])["action"] == "skip"
    desk.call("release_legal_hold", actor(ADMIN, "compliance_supervisor"), hold["id"], {
        "reason_code": "settled", "release_authority_evidence_id": ASSET, "independent_approver_id": ADMIN,
        "effective_at": "2026-03-10T00:00:00Z"}, expected_version=1)
    # The shared table that other modules enforce has one hold and one release per subject.
    assert sorted(desk.pg.admin("SELECT target_id::text, action FROM core.legal_hold WHERE target_id = ANY(%s::uuid[])", (subjects,))
                  ) == sorted((uid, action) for uid in subjects for action in ("hold", "release"))

    narration = ReconciliationNarrationService(desk.repository, LocalReconciliationAssistant())
    draft = narration.suggest(OPERATOR, [{
        "item_id": str(uuid4()), "difference_type": "timing", "expected_amount": "0", "actual_amount": "9.5",
        "currency": "TWD", "evidence_refs": [ASSET]}])
    narration.record_review(REVIEWER, draft.id, action="modified", reason_code="clarified")
    assert desk.state.automation_runs[TENANT, draft.id] == draft and draft.requested_by == MAKER

    job = Job(str(uuid4()), TENANT, "settlement_parse", {"asset": ASSET}, created_at=NOW, updated_at=NOW)
    desk.tenant.atomic(lambda state: state.jobs.update({(TENANT, job.id): job}))
    clock = {"now": NOW}
    [leased] = TaskRunner(desk.tenant, clock=lambda: clock["now"]).lease("worker-1")
    desk.restart()
    clock["now"] += timedelta(seconds=31)
    [again] = TaskRunner(desk.tenant, clock=lambda: clock["now"]).lease("worker-2")
    assert (leased.lease_owner, again.id, again.lease_owner, again.attempt_count) == ("worker-1", job.id, "worker-2", 1)


def test_events_are_published_once_by_whichever_worker_holds_the_lease(desk):
    desk.paid([(1, "100", "5")], "TWD", "psp-1")
    bus, clock = LocalEventBus(), {"now": NOW}
    bus.failure_mode = "timeout"
    assert OutboxPublisher(desk.tenant, bus, clock=lambda: clock["now"]).run_once("worker-1").retried == 1
    desk.restart(crash=True)
    bus.failure_mode, clock["now"] = None, NOW + timedelta(minutes=10)
    worker = OutboxPublisher(desk.tenant, bus, clock=lambda: clock["now"])
    assert (worker.run_once("worker-2").processed, worker.run_once("worker-2").processed) == (1, 0)
    [event] = bus.envelopes.values()
    assert event["event_type"] == "finance.payment_confirmed" and len(event["idempotency_key"]) <= 160


# ---- one result under competition and failure -----------------------------------------------


def compete(desk, *commands):
    """Every command gets its own repository, as separate API processes would."""
    services = [desk.new_service(PostgresRepository(desk.dsn)) for _ in commands]

    def attempt(pair):
        try:
            return pair[1](pair[0])
        except (ConflictError, StaleVersionError) as exc:
            return exc

    with ThreadPoolExecutor(len(commands)) as pool:
        return list(pool.map(attempt, zip(services, commands)))


def test_two_processes_with_one_key_create_one_record(desk):
    body = {"customer_id": CUSTOMER, "contract_id": CONTRACT_ID, "invoice_date": "2026-01-01", "due_date": "2026-01-15",
            "invoice_type": "service", "lines": [{
                "contract_service_id": SERVICE, "service_code": "advisory_basic", "quantity": 1, "tax_code": "TW_VAT_5",
                "service_period_start": "2026-01-01", "service_period_end": "2026-02-01", "tax_mapping_version": "tax-v1",
                "untaxed_service_amount": money("100"), "tax_amount": money("5")}]}
    results = compete(desk, *[lambda service: service.create_invoice(OPERATOR, body, idempotency_key="one-invoice")] * 4)
    assert {row.data["id"] for row in results} == {next(iter(desk.state.invoices))[1]}
    assert sorted(row.idempotency_replayed for row in results) == [False, True, True, True]


def test_two_reviewers_post_one_batch(desk):
    desk.activate()
    desk.paid([(1, "100", "5")], "TWD", "psp-1")
    run = desk.calculate()

    def approve(who):
        return lambda service: service.approve_revenue_run(who, run["id"], {
            "decision": "approve", "reason_code": "ok", "review_evidence_id": ASSET,
            "calculation_manifest_sha256": run["calculation_manifest_sha256"]}, expected_version=1, idempotency_key="approve-it")

    results = compete(desk, approve(REVIEWER), approve(actor(ADMIN, "finance_checker")))
    [refused] = [row for row in results if isinstance(row, Exception)]
    assert isinstance(refused, StaleVersionError) and refused.current_version == 2
    assert len(desk.state.journals) == len(desk.state.revenue_recognitions) == 1


def test_a_row_changed_outside_the_tenant_lock_is_not_overwritten(desk):
    """Maintenance SQL does not take the module's lock, so the version in the UPDATE is the last guard."""
    desk.activate()
    desk.paid([(1, "100", "5")], "TWD", "psp-1")
    run = desk.calculate()

    def reject(state):
        assert desk.pg.admin("UPDATE finance.revenue_run SET updated_at = now() WHERE id = %s RETURNING version", (run["id"],)) == [(2,)]
        row = state.revenue_runs[TENANT, run["id"]]
        row.status, row.version = "failed", 2

    with pytest.raises(StaleVersionError):
        desk.tenant.atomic(reject)
    kept = desk.state.revenue_runs[TENANT, run["id"]]
    assert (kept.status, kept.version) == ("review_pending", 2)


@pytest.mark.parametrize("step", ["_flush_billing", "_flush_messages", "_flush_receipts"])
def test_a_failure_while_writing_leaves_nothing_and_the_same_command_succeeds_later(desk, monkeypatch, step):
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-1")
    tables = ("finance.refund", "finance.payment", "finance.journal", "core.outbox", "core.idempotency_record", "core.audit_event",
              "finance.provider_callback_receipt")
    counts = "SELECT " + ",".join(f"(SELECT count(*) FROM {name})" for name in tables)
    refund = desk.call("request_refund", OPERATOR, desk.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    unknown = desk.execute(refund, "provider-key-1")
    before, rows = settled(desk.state), desk.pg.admin(counts)
    body = {"event_id": str(uuid4()), "refund_id": refund["id"], "provider_refund_ref": "psp-refund-1", "status": "confirmed",
            "amount": unknown["approved_amount"], "provider_occurred_at": "2026-03-09T00:00:00Z", "evidence_asset_id": ASSET}

    original = getattr(_Unit, step)

    def broken(self, old, new):
        original(self, old, new)
        self.db.execute("SELECT 1/0")

    with monkeypatch.context() as patch, pytest.raises(DependencyUnavailableError):
        patch.setattr(_Unit, step, broken)
        desk.call("receive_refund_webhook", PSP, body, key="refund-callback")
    assert (settled(desk.state), desk.pg.admin(counts)) == (before, rows)
    assert desk.call("receive_refund_webhook", PSP, body, key="refund-callback")["status"] == "accepted"
    assert desk.state.refunds[TENANT, refund["id"]].status == "accounting_adjusted"


# ---- where the database is stricter than memory ------------------------------------------------


def test_a_resent_statement_file_joins_the_original_import_and_a_corrected_batch_only_adds_a_difference(desk):
    desk.paid([(1, "100", "5")], "TWD", "psp-1")
    body = desk.statement(("psp-1", "105", "3"))
    first = desk.call("import_settlement", OPERATOR, body)
    desk.restart(crash=True)
    assert desk.call("import_settlement", OPERATOR, body)["id"] == first["id"] and len(desk.state.settlement_imports) == 1
    with pytest.raises(ConflictError) as changed:
        desk.call("import_settlement", OPERATOR, {**body, "declared_fee": money("4")})
    assert changed.value.code == "settlement_import_conflict"
    later = desk.call("import_settlement", OPERATOR, {**body, "batch_ref": "batch-2"})
    assert (later["matched_count"], later["exception_count"]) == (0, 1)
    assert len(desk.state.settlements) == 1 and [row.difference_type for row in desk.state.reconciliation_items.values()] == ["duplicate"]


def test_amounts_the_columns_cannot_hold_are_refused_instead_of_rounded(desk):
    """The API allows six decimals, but a parsed statement returns any Decimal."""
    desk.statements.register(TENANT, ASSET, "c" * 64, [
        SettlementLine(f"psp-{i}", Decimal("1.0000005"), Decimal(0), Decimal("1.0000005"), "TWD", "bank") for i in range(2)])
    body = desk.statement(digest="d" * 64) | {
        "statement_sha256": "c" * 64, "declared_count": 2, "declared_gross": money("2.000001"), "declared_net": money("2.000001")}
    with pytest.raises(ValidationError):
        desk.call("import_settlement", OPERATOR, body)
    state = desk.state
    assert not state.settlement_imports and not state.settlements and not state.reconciliation_items
    for amount in ("0.0000001", "100000000000000", "NaN"):
        with pytest.raises(ValidationError) as refused:
            _bind(Decimal(amount))
        assert refused.value.code == "amount_precision_unsupported"
    assert _bind(Decimal("99999999999999.999999")) == Decimal("99999999999999.999999")


def test_a_payment_without_an_invoice_belongs_to_the_applicant(desk):
    body = {"application_id": APPLICATION, "amount": money("100"), "method": "card", "return_route": "application_progress"}
    intent = desk.call("create_payment_intent", OPERATOR, body)
    assert desk.state.payments[TENANT, intent["id"]].customer_id == CUSTOMER
    with pytest.raises(ValidationError) as unknown:
        desk.call("create_payment_intent", OPERATOR, {**body, "application_id": str(uuid4())})
    assert unknown.value.code == "application_not_found"


def test_the_same_service_month_can_be_billed_twice(desk):
    desk.activate()
    desk.paid([(1, "100", "5"), (1, "20", "1")], "TWD", "psp-1")
    desk.paid([(1, "3", "0")], "TWD", "psp-2")
    assert sorted(row.schedule_version for row in desk.state.service_schedules.values()) == [1, 2, 3]
    assert desk.calculate()["recognized_untaxed_total"] == money("123")


def test_two_people_may_send_the_same_key(desk):
    for who in (COMPLIANCE, ADMIN):
        desk.call("create_legal_hold", actor(who, "compliance_supervisor"), {
            "scope": "refund", "subject_ids": [str(uuid4())], "reason_code": "dispute", "authority_evidence_asset_id": ASSET,
            "review_due_at": "2026-06-01T00:00:00Z"}, key="shared-key")
    assert len(desk.state.legal_holds) == 2 and len({row.idempotency_key for row in desk.state.outbox.values()}) == 2


def test_an_unknown_contract_is_a_correctable_error_without_database_details(desk):
    with pytest.raises(ValidationError) as missing:
        desk.call("create_invoice", OPERATOR, {
            "customer_id": CUSTOMER, "contract_id": str(uuid4()), "invoice_date": "2026-01-01", "due_date": "2026-01-15",
            "invoice_type": "service", "lines": [{
                "contract_service_id": SERVICE, "service_code": "advisory_basic", "quantity": 1, "tax_code": "TW_VAT_5",
                "service_period_start": "2026-01-01", "service_period_end": "2026-02-01", "tax_mapping_version": "tax-v1",
                "untaxed_service_amount": money("100"), "tax_amount": money("5")}]})
    assert (missing.value.code, missing.value.detail) == ("finance_reference_not_found", "a referenced record does not exist")
    assert not desk.state.invoices


def test_events_need_their_original_and_wait_for_the_missing_one(desk):
    ended = {"contract_id": CONTRACT_ID, "customer_id": CUSTOMER, "terminated_at": "2026-06-30T16:00:00Z", "refund_evaluation_required": True}
    started = {"contract_id": CONTRACT_ID, "customer_id": CUSTOMER, "effective_at": "2025-12-31T16:00:00Z",
               "service_starts_at": "2025-12-31T16:00:00Z", "service_ends_at": "2026-12-31T16:00:00Z"}
    late, apply_late = desk.event("apply_contract_terminated", "contract.terminated", "M02", "contract", ended,
                                  aggregate=CONTRACT_ID, sequence=2, stored=False)
    with pytest.raises(DependencyUnavailableError) as absent:
        apply_late()
    assert absent.value.code == "source_event_not_found" and not desk.state.inbox
    desk.publish(late)
    assert apply_late()["status"] == "retry"
    desk.restart(crash=True)
    assert desk.event("apply_contract_effective", "contract.effective", "M02", "contract", started, aggregate=CONTRACT_ID)[1]()["status"] == "applied"
    assert apply_late()["status"] == "applied" and apply_late()["status"] == "duplicate"
    snapshot = desk.state.contracts[TENANT, CONTRACT_ID]
    assert snapshot.effective_at and snapshot.terminated_at and snapshot.refund_evaluation_required


def test_the_accounting_file_is_stored_before_the_export_and_never_invented(desk):
    desk.activate()
    desk.paid([(1, "100", "5")], "TWD", "psp-1")
    [journal] = desk.post(desk.calculate())["journal_ids"]
    without = desk.new_service(desk.repository, export_files=None)
    desk.service, complete = without, desk.service
    with pytest.raises(DependencyUnavailableError) as missing:
        desk.export([journal])
    assert missing.value.code == "export_file_unavailable" and not desk.state.accounting_exports
    desk.service = complete
    export = desk.export([journal], key="export-once")
    assert desk.export([journal], key="export-once") == export
    [(digest, [content])] = desk.files.stored  # the resent command wrote no second file
    assert (digest, content["id"], content["currency"]) == (export["export_sha256"], journal, "TWD")
    assert desk.pg.admin("SELECT count(*) FROM core.object_asset WHERE id=%s", (export["export_asset_id"],)) == [(1,)]
    with pytest.raises(ConflictError) as twice:
        desk.export([journal])
    assert twice.value.code == "journal_already_exported"


def test_audit_reads_fail_instead_of_showing_an_empty_trail(desk):
    auditor = actor(COMPLIANCE, "internal_auditor")
    with pytest.raises(DependencyUnavailableError) as listing:
        desk.service.list_audit_events(auditor)
    with pytest.raises(DependencyUnavailableError) as evidence:
        desk.call("create_evidence_export", auditor, {
            "scope": "customer", "subject_id": CUSTOMER, "purpose": "internal_audit", "include_restricted_aml": False,
            "approval_record_id": ASSET, "expires_at": "2026-04-01T00:00:00Z"})
    assert listing.value.code == evidence.value.code == "audit_reader_unavailable" and not desk.state.evidence_exports
    assert desk.pg.admin("SELECT action, outcome FROM core.audit_event WHERE action LIKE 'm14.%%'") == [("m14.create_evidence_export", "denied")]


def test_rows_from_before_the_supplement_are_refused_not_guessed(history):
    store = PostgresRepository(f"host={history.cluster.root} port=5432 user=fixture_m14 dbname={history.name}")
    with pytest.raises(DependencyUnavailableError) as incomplete:
        store.for_tenant(TENANT).read(lambda state: state)
    assert incomplete.value.code == "finance_history_incomplete"
    assert not store.for_tenant(OTHER).read(lambda state: state).invoices


def test_only_the_module_role_on_the_complete_schema_is_accepted(history):
    root, name = history.cluster.root, history.name
    for dsn in ("", f"host={root} user=postgres dbname={name}", f"host={root} user=fixture_m12 dbname={name}",
                f"host={root} user=fixture_m14 dbname=baseline", f"host={root} user=fixture_m14 dbname=absent"):
        with pytest.raises(RuntimeError) as refused:
            PostgresRepository(dsn)
        assert root not in str(refused.value)


def test_a_stopped_database_is_reported_and_nothing_falls_back_to_memory(desk):
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-1")
    desk.pg.cluster.stop("immediate")
    try:
        with pytest.raises(DependencyUnavailableError) as stopped:
            desk.service.get_payment_trace(OPERATOR, payment["id"])
    finally:
        desk.pg.cluster.start()
    assert (stopped.value.status, stopped.value.retryable, stopped.value.code) == (503, True, "persistence_unavailable")
    assert desk.service.get_payment_trace(OPERATOR, payment["id"]).data["invoice"]["id"] == invoice["id"]


# ---- the configured host, through discovery and HTTP -----------------------------------------------


class HostAuthenticator:
    """The test names a verified principal in the Authorization header."""

    is_fake = False
    principals = {
        "operator": Principal(UUID(MAKER), UUID(TENANT), "operator", frozenset({"finance_operator"})),
        "checker": Principal(UUID(CHECKER), UUID(TENANT), "checker", frozenset({"finance_checker"})),
        "sales": Principal(UUID(OWNER), UUID(TENANT), "sales", frozenset({"sales_agent"})),
        "payer": Principal(UUID(WORKER), UUID(TENANT), "payer", frozenset({"refund_service"}), actor_type="service"),
        "psp": Principal(UUID(WORKER), UUID(TENANT), "psp", frozenset({"payment_adapter"}), actor_type="service"),
        "disabled": Principal(UUID(MAKER), UUID(TENANT), "operator", frozenset({"finance_operator"}), enabled=False),
        "member": Principal(UUID(int=7), UUID(TENANT), "member", frozenset({"member"}), actor_type="customer"),
        "other": Principal(UUID(MAKER), UUID(OTHER), "operator", frozenset({"finance_operator", "finance_checker"})),
    }

    def authenticate(self, request):
        principal = self.principals.get(request.headers.get("authorization"))
        if principal is None:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        return principal


def host(desk):
    evidence, taxes = HostEvidence(), HostTaxes()
    evidence.add(TENANT, ASSET)
    taxes.approve(TENANT, "TW_VAT_5", "tax-v1")
    return M14Host(PostgresRepository(desk.dsn), HostRefunds(), HostStatements(), evidence, taxes, desk.files, HostPolicies(POLICY))


def start(configured, *, environment="production", synthetic=False, authenticator=None):
    config = PlatformConfig(environment=environment, synthetic_providers=synthetic, allow_missing_modules=environment != "production")
    runtime = PlatformRuntime.bootstrap(config, authenticator=authenticator or HostAuthenticator(), discover_modules=False)
    runtime.m14_host = configured
    runtime.discover_modules()
    [row] = [row for row in runtime.module_statuses if row.module_id == "M14"]
    return runtime, row.status


def headers(who, key=None):
    return {"Authorization": who, **({"Idempotency-Key": key} if key else {})}


def test_a_restarted_production_host_serves_the_same_records(desk):
    invoice = {"customer_id": CUSTOMER, "contract_id": CONTRACT_ID, "invoice_date": "2026-01-01", "due_date": "2026-01-15",
               "invoice_type": "service", "lines": [{
                   "contract_service_id": SERVICE, "service_code": "advisory_basic", "quantity": 1, "tax_code": "TW_VAT_5",
                   "service_period_start": "2026-01-01", "service_period_end": "2026-02-01", "tax_mapping_version": "tax-v1",
                   "untaxed_service_amount": money("100"), "tax_amount": money("5")}]}
    runtime, status = start(host(desk))
    assert status == "loaded" and runtime.m14_finance_control.repository.is_fake is False
    with TestClient(create_app(runtime)) as client:
        billed = client.post(f"{API}/finance/invoices", json=invoice, headers=headers("operator", "invoice-1"))
        assert billed.status_code == 201, billed.text
        payment = client.post(f"{API}/finance/payment-intents", headers=headers("operator", "payment-1"), json={
            "application_id": APPLICATION, "invoice_id": billed.json()["id"], "amount": money("105"), "method": "card",
            "return_route": "application_progress"}).json()
        callback = {"event_id": str(uuid4()), "provider_transaction_ref": "psp-1", "payment_intent_id": payment["id"], "status": "paid",
                    "amount": money("105"), "provider_occurred_at": "2026-01-02T03:04:05Z", "evidence_asset_id": ASSET}
        assert client.post(f"{API}/webhooks/payments", json=callback, headers=headers("psp", "callback-1")).json()["status"] == "accepted"
        path = f"{API}/finance/payments/{payment['id']}/trace"
        before = client.get(path, headers=headers("checker")).json()
    del runtime

    desk.pg.cluster.stop("immediate")
    desk.pg.cluster.start()
    runtime, _ = start(host(desk))
    with TestClient(create_app(runtime)) as client:
        assert client.get(path, headers=headers("checker")).json() == before
        assert (before["payment_state"], before["provider_transaction_ref"]) == ("paid", "psp-1")
        again = client.post(f"{API}/finance/invoices", json=invoice, headers=headers("operator", "invoice-1"))
        assert (again.json(), again.headers["Idempotency-Replayed"]) == (billed.json(), "true")
        # The provider repeats its callback with another command key. It is still one receipt.
        assert client.post(f"{API}/webhooks/payments", json=callback, headers=headers("psp", "callback-2")).json()["status"] == "duplicate"
        for who, expected in {"other": 404, "sales": 403, "disabled": 403, "member": 403, "nobody": 401}.items():
            assert client.get(path, headers=headers(who)).status_code == expected, who
    assert len(desk.state.invoices) == len(desk.state.payments) == 1


def test_an_incomplete_host_is_not_served(desk):
    complete = host(desk)
    fakes = {"repository": InMemoryRepository(), "refund_provider": FakeRefundProvider(), "settlement_statements": FakeSettlementStatements(),
             "evidence": FakeEvidenceAssets(), "tax_mappings": FakeTaxMappings(), "export_files": None,
             "refund_eligibility": FakeRefundEligibility()}
    for candidate in (SimpleNamespace(**vars(complete)), *(replace(complete, **{name: fake}) for name, fake in fakes.items())):
        runtime, status = start(candidate)
        assert status == "broken" and not hasattr(runtime, "m14_finance_control")
    assert start(complete, environment="test", synthetic=True)[1] == "broken"
    assert start(complete, environment="test", authenticator=SyntheticAuthenticator())[1] == "broken"
    assert start(None)[1] == "broken"  # production without a host never uses the in-memory fakes
    assert start(complete, environment="test")[1] == "loaded"


def test_renewal_notice_survives_restart_before_contract_activation(desk):
    def instruction(sequence, decision, customer=CUSTOMER):
        payload = {"contract_id": CONTRACT_ID, "customer_id": customer, "contract_service_ids": [SERVICE],
                   "decision": decision, "recorded_at": wire_time(NOW),
                   "service_ends_at": wire_time(NOW + timedelta(days=30))}
        event, apply = desk.event("apply_renewal_instruction_recorded", "contract.renewal_instruction_recorded",
                                  "M02", "contract", payload, aggregate=CONTRACT_ID, sequence=sequence, stored=False)
        event.update(classification="customer_confidential", causation_id=None)
        desk.publish(event)
        event.update(payload_sha256=canonical_hash(payload), occurred_at=wire_time(NOW), emitted_at=wire_time(NOW))
        return event["event_id"], apply

    first, authorize = instruction(1, "authorized")
    assert authorize()["status"] == "applied"
    desk.restart()
    assert authorize()["status"] == "duplicate"
    second, decline = instruction(2, "declined")
    assert decline()["status"] == "applied"
    state = desk.restart().state
    assert state.renewal_notices[TENANT, first].decision == "authorized"
    notice = state.renewal_notices[TENANT, second]
    assert (notice.decision, notice.contract_service_ids, notice.aggregate_version) == ("declined", (SERVICE,), 2)
    assert (TENANT, CONTRACT_ID) not in state.contracts
    wrong, apply = instruction(3, "authorized", str(uuid4()))
    with pytest.raises(ConflictError) as error:
        apply()
    assert error.value.code == "renewal_customer_mismatch"
    restored = desk.restart().state
    assert (TENANT, "M14", "M02", wrong) not in restored.inbox
    assert restored.renewal_notices == state.renewal_notices


def test_host_refund_uses_a_trusted_source_and_rechecks_after_restart(desk):
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-original")
    refund = desk.call("request_refund", OPERATOR, desk.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    path = f"{API}/finance/refunds/{refund['id']}"
    original = payment["id"]
    key = "provider-guarded"
    configured = host(desk)
    provider = configured.refund_provider
    provider.register(key, RefundProviderResult("confirmed", "psp-guarded", NOW))
    checks = []
    decision = NOW - timedelta(days=1)

    class HostEligibility:
        is_fake = False  # synthetic analogue of a host-vouched adapter

        def refund_payment_eligibility(self, context, original_payment_id):
            checks.append((context.tenant_id, original_payment_id, context.principal_type))
            # Simulate the actual reverse lookup through another M14 repository.
            assert desk.state.payments[TENANT, original_payment_id].paid_at
            return RefundEligibility(context.tenant_id, original_payment_id, True, decision, decision + timedelta(days=10))

    connected = replace(configured, refund_eligibility=HostEligibility())

    def post(configuration, action, etag, request_key):
        runtime, status = start(configuration)
        assert status == "loaded"
        runtime.m14_finance_control._clock = lambda: now
        actor, body = ("checker", {"decision": "approve", "reason_code": "ok"}) if action == "approval" else (
            "payer", {"approval_record_id": refund["id"], "original_payment_id": original,
                      "provider_idempotency_key": key, "last_provider_status": "not_submitted"})
        with TestClient(create_app(runtime)) as client:
            return client.post(f"{path}/{action}", headers={**headers(actor, request_key), "If-Match": etag}, json=body)

    now = NOW
    assert post(configured, "approval", '"1"', "without-approval-source").status_code == 503
    approved = post(connected, "approval", '"1"', "first-approval")
    assert approved.status_code == 200
    etag = approved.headers["etag"]
    desk.restart(crash=True)
    assert post(configured, "execution", etag, "without-payout-source").status_code == 503
    decision = NOW + timedelta(seconds=1)
    now = decision + timedelta(seconds=1)
    for _ in range(2):
        blocked = post(connected, "execution", etag, "changed-decision")
        assert blocked.status_code == 409 and blocked.json()["code"] == "refund_reapproval_required"
    desk.restart()
    pending = desk.state.refunds[TENANT, refund["id"]]
    assert (pending.status, pending.version, pending.approved_amount, pending.approved_by) == ("approval_pending", 3, None, None)
    assert not provider.submit_calls and not desk.state.journals
    approved = post(connected, "approval", '"3"', "second-approval")
    assert approved.status_code == 200
    for _ in range(2):
        paid = post(connected, "execution", approved.headers["etag"], "pay-reviewed")
        assert paid.status_code == 202 and paid.json()["state"] == "accounting_adjusted"
    assert provider.submit_calls == [key] and len(desk.state.journals) == 1
    assert checks == [(TENANT, original, kind) for kind in ("staff", "service", "staff", "service", "service")]


@pytest.mark.parametrize("stage", ["approval", "after_query", "before_submit"])
def test_a_refusal_at_each_release_check_is_durable_and_submits_nothing(desk, monkeypatch, stage):
    """Review changes first, then a dispute, each arriving at the same check and followed by a crash."""
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-guarded")
    refund = desk.call("request_refund", OPERATOR, desk.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    clear, target = FakeRefundEligibility().refund_payment_eligibility, {"approval": 1, "after_query": 1, "before_submit": 2}[stage]
    key = "provider-guarded"
    desk.provider.register(key, RefundProviderResult("confirmed", "psp-guarded", NOW))

    def approve():
        return desk.call("approve_refund", REVIEWER, refund["id"], {"decision": "approve", "reason_code": "ok"},
                         expected_version=refund["version"])

    held = refund if stage == "approval" else approve()

    def release():
        return approve() if stage == "approval" else desk.call("execute_refund", PAYER, refund["id"], {
            "approval_record_id": refund["id"], "original_payment_id": payment["id"],
            "provider_idempotency_key": key, "last_provider_status": "not_submitted"}, expected_version=held["version"])

    for change, code in (("denied", "payment_not_refundable"), ("expired", "payment_not_refundable"),
                         ("outage", "refund_eligibility_unavailable"), ("disputed", "payment_not_refundable")):
        checks = []

        def check(context, original):
            checks.append(original)
            if len(checks) == target:
                if change == "denied":
                    return RefundEligibility(TENANT, original, False)
                if change == "expired":
                    return RefundEligibility(TENANT, original, True, NOW - timedelta(days=1), NOW)
                if change == "outage":
                    raise RuntimeError("synthetic restricted investigation")
                desk.call("receive_payment_webhook", PSP, {
                    "event_id": str(uuid4()), "provider_transaction_ref": "psp-guarded", "payment_intent_id": payment["id"],
                    "status": "disputed", "amount": invoice["total_amount"], "provider_occurred_at": wire_time(NOW),
                    "evidence_asset_id": ASSET})
            return clear(context, original)

        monkeypatch.setattr(desk.service.refund_eligibility, "refund_payment_eligibility", check)
        with pytest.raises((ConflictError, DependencyUnavailableError)) as refused:
            release()
        assert (refused.value.code, len(checks)) == (code, target), change
        state = desk.restart(crash=True).state
        saved = state.refunds[TENANT, refund["id"]]
        assert (saved.status, saved.version, saved.provider_idempotency_key) == (held["state"], held["version"], None)
        assert not desk.provider.submit_calls and not state.journals
        assert state.payments[TENANT, payment["id"]].status == ("disputed" if change == "disputed" else "paid")
        assert "restricted" not in repr(state.audit_events)


def test_recovered_attempt_is_query_only_across_a_crash_during_eligibility_outage(desk):
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-recovered")
    draft = desk.draft(invoice, payment, [(0, None, "40", "0", "0")])
    refund = desk.call("request_refund", OPERATOR, draft)
    approved = desk.call("approve_refund", REVIEWER, refund["id"], {"decision": "approve", "reason_code": "ok"},
                         expected_version=refund["version"])
    # Finance has the approval, while the provider has already accepted the original key.
    key = "provider-recovered"
    desk.provider.register(key, "timeout")
    assert desk.provider.submit(key, Decimal("40"), "TWD", f"{payment['id']}/{refund['id']}").status == "unknown"
    body = {"approval_record_id": refund["id"], "original_payment_id": payment["id"],
            "last_provider_status": "confirmed_absent", "provider_idempotency_key": key}
    desk.service.refund_eligibility = None
    for _ in range(2):
        with pytest.raises(DependencyUnavailableError) as blocked:
            desk.call("execute_refund", PAYER, refund["id"], body, expected_version=approved["version"],
                      key="lookup-during-outage")
        assert blocked.value.code == "refund_eligibility_unavailable"
        desk.restart(crash=True)
    held = desk.state.refunds[TENANT, refund["id"]]
    assert (held.status, held.provider_idempotency_key) == ("reconciliation_required", key)
    assert not desk.state.journals
    with pytest.raises(ConflictError, match=refund["id"]):
        desk.call("request_refund", OPERATOR, draft)
    with pytest.raises(ConflictError) as changed:
        desk.call("execute_refund", PAYER, refund["id"], body | {"provider_idempotency_key": "provider-replacement"},
                  expected_version=held.version)
    assert changed.value.code == "provider_idempotency_key_mismatch"
    desk.provider.register(key, RefundProviderResult("confirmed", "psp-late", NOW))
    settled = desk.call("execute_refund", PAYER, refund["id"], body, expected_version=held.version)
    assert settled["state"] == "accounting_adjusted" and desk.provider.submit_calls == [key]
    assert len(desk.restart().state.journals) == 1


def test_unknown_result_is_query_only_and_late_receipt_preserves_dispute(desk, monkeypatch):
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-disputed")
    draft = desk.draft(invoice, payment, [(0, None, "40", "0", "0")])
    requested = desk.call("request_refund", OPERATOR, draft)
    key = "provider-unknown"
    unknown = desk.execute(requested, key)
    desk.restart(crash=True)
    with pytest.raises(ConflictError, match=requested["id"]):
        desk.call("request_refund", OPERATOR, draft)
    queries = []

    def query(provider_key):
        queries.append(provider_key)
        return None if len(queries) == 1 else RefundProviderResult("not_submitted", None, None)

    monkeypatch.setattr(desk.provider, "query", query)
    for _ in range(2):
        unknown = desk.call("execute_refund", PAYER, requested["id"], {
            "approval_record_id": requested["id"], "original_payment_id": payment["id"],
            "last_provider_status": "confirmed_absent", "provider_idempotency_key": key},
            expected_version=unknown["version"])
        assert unknown["state"] == "reconciliation_required"
    assert queries == [key, key] and desk.provider.submit_calls == [key]
    desk.call("receive_payment_webhook", PSP, {
        "event_id": str(uuid4()), "provider_transaction_ref": "psp-disputed", "payment_intent_id": payment["id"],
        "status": "disputed", "amount": invoice["total_amount"], "provider_occurred_at": wire_time(NOW), "evidence_asset_id": ASSET})
    desk.call("receive_refund_webhook", PSP, {
        "event_id": str(uuid4()), "refund_id": requested["id"], "provider_refund_ref": "psp-receipt",
        "status": "confirmed", "amount": requested["requested_amount"], "provider_occurred_at": wire_time(NOW),
        "evidence_asset_id": ASSET})
    desk.restart()
    assert desk.state.payments[TENANT, payment["id"]].status == "disputed"
    assert len(desk.state.journals) == 1


def test_duplicate_after_posting_keeps_the_original_recognition_on_restart(desk):
    from tests.diagnostics.test_ux5_opportunity_subflow_exceptions import historical_checkout

    desk.activate()
    invoice, first = desk.paid([(1, "100", "5")], "TWD", "psp-first")
    draft = desk.draft(invoice, first, [(0, None, "100", "0", "5")]) | {"reason_code": "duplicate_charge"}
    with pytest.raises(ConflictError) as only:
        desk.call("request_refund", OPERATOR, draft)
    assert only.value.code == "duplicate_payment_unverified"
    other = historical_checkout(desk.tenant, TENANT, first["id"])
    desk.call("receive_payment_webhook", PSP, {
        "event_id": str(uuid4()), "provider_transaction_ref": "psp-second", "payment_intent_id": other["id"],
        "status": "paid", "amount": invoice["total_amount"], "provider_occurred_at": wire_time(NOW), "evidence_asset_id": ASSET})
    assert desk.post(desk.calculate())["state"] == "posted"
    before = desk.state.revenue_recognitions
    assert len(before) == 1
    desk.restart()
    requested = desk.request(*desk.reserve(draft))
    pending = desk.execute(requested, "provider-excess")
    desk.call("receive_refund_webhook", PSP, {
        "event_id": str(uuid4()), "refund_id": pending["id"], "provider_refund_ref": "psp-excess",
        "status": "confirmed", "amount": requested["requested_amount"], "provider_occurred_at": wire_time(NOW),
        "evidence_asset_id": ASSET})
    desk.restart()
    state = desk.state
    assert state.revenue_recognitions == before
    assert state.payments[TENANT, first["id"]].status == "refunded"
    assert state.payments[TENANT, other["id"]].status == "paid"
    lines = state.journals[TENANT, state.journal_source_index[TENANT, "refund", pending["id"]]].lines
    assert {row.account_code for row in lines} == {"unearned_prepayment_liability", "tax_payable", "cash_refunded"}


def test_a_settled_duplicate_leaves_the_disputed_retained_payment_its_revenue_on_restart(desk):
    from tests.diagnostics.test_ux5_opportunity_subflow_exceptions import historical_checkout

    desk.activate()
    invoice, first = desk.paid([(1, "100", "5")], "TWD", "psp-first")
    other = historical_checkout(desk.tenant, TENANT, first["id"])

    def notify(status):
        return desk.call("receive_payment_webhook", PSP, {
            "event_id": str(uuid4()), "provider_transaction_ref": "psp-second", "payment_intent_id": other["id"],
            "status": status, "amount": invoice["total_amount"], "provider_occurred_at": wire_time(NOW), "evidence_asset_id": ASSET})

    notify("paid")
    draft = desk.draft(invoice, first, [(0, None, "100", "0", "5")]) | {"reason_code": "duplicate_charge"}
    requested = desk.request(*desk.reserve(draft))
    pending = desk.execute(requested, "provider-excess")
    desk.call("receive_refund_webhook", PSP, {
        "event_id": str(uuid4()), "refund_id": pending["id"], "provider_refund_ref": "psp-excess",
        "status": "confirmed", "amount": requested["requested_amount"], "provider_occurred_at": wire_time(NOW),
        "evidence_asset_id": ASSET})
    notify("disputed")
    desk.restart()
    assert desk.state.payments[TENANT, other["id"]].status == "disputed"
    run = desk.calculate()
    assert (run["entry_count"], run["exception_count"]) == (1, 0)
    assert desk.post(run)["state"] == "posted"
    desk.restart()
    assert [row.untaxed_amount for row in desk.state.revenue_recognitions.values()] == [Decimal("100")]


def test_approved_restore_with_intact_journal_rejects_changed_key_and_recovers_original(desk):
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-restore-intact")
    refund = desk.call("request_refund", OPERATOR, desk.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    approved = desk.call("approve_refund", REVIEWER, refund["id"], {
        "decision": "approve", "reason_code": "ok", "evidence_asset_ids": [ASSET],
    }, expected_version=refund["version"])
    approved_state = deepcopy(desk.state)
    key = "provider-restore-orig"
    desk.provider.register(key, "timeout")
    desk.provider.register("provider-restore-new", RefundProviderResult("confirmed", "psp-dup", NOW))
    sent = desk.call("execute_refund", PAYER, refund["id"], {
        "approval_record_id": refund["id"], "original_payment_id": payment["id"],
        "provider_idempotency_key": key, "last_provider_status": "not_submitted",
    }, expected_version=approved["version"])
    assert sent["state"] == "reconciliation_required"

    # Roll back only the business DB rows to the approved snapshot while preserving the dispatch journal.
    with desk.pg.cluster.connect(desk.pg.name) as db:
        db.execute("SET LOCAL session_replication_role = replica")
        db.execute("DELETE FROM finance.refund_allocation WHERE refund_id=%s", (refund["id"],))
        db.execute("DELETE FROM finance.refund WHERE id=%s", (refund["id"],))
        db.execute("DELETE FROM finance.command_response")
        db.execute("DELETE FROM core.idempotency_record")
    desk.tenant.atomic(lambda state: state.refunds.update({(TENANT, refund["id"]): approved_state.refunds[(TENANT, refund["id"])]}))
    desk.restart(crash=True)
    rolled = desk.state.refunds[TENANT, refund["id"]]
    assert (rolled.status, rolled.provider_idempotency_key) == ("approved", None)

    with pytest.raises(ConflictError) as denied:
        desk.call("execute_refund", PAYER, refund["id"], {
            "approval_record_id": refund["id"], "original_payment_id": payment["id"],
            "provider_idempotency_key": "provider-restore-new", "last_provider_status": "not_submitted",
        }, expected_version=rolled.version)
    assert denied.value.code == "provider_idempotency_key_mismatch"
    assert desk.provider.submit_calls == [key] and "provider-restore-new" not in desk.provider.query_calls
    assert not desk.state.journals

    desk.provider.register(key, RefundProviderResult("confirmed", "psp-orig-confirmed", NOW))
    settled = desk.call("execute_refund", PAYER, refund["id"], {
        "approval_record_id": refund["id"], "original_payment_id": payment["id"],
        "provider_idempotency_key": key, "last_provider_status": "not_submitted",
    }, expected_version=rolled.version)
    assert settled["state"] == "accounting_adjusted"
    assert desk.provider.submit_calls == [key]
    assert desk.pg.admin("SELECT sum(debit), sum(credit) FROM finance.journal_line") == [(Decimal("40"), Decimal("40"))]


@pytest.mark.parametrize("provider_reply", [None, RefundProviderResult("not_submitted", None, None)])
def test_approved_restore_without_journal_or_lookup_only_stops_changed_key(desk, tmp_path, monkeypatch, provider_reply):
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-restore-lost")
    refund = desk.call("request_refund", OPERATOR, desk.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    approved = desk.call("approve_refund", REVIEWER, refund["id"], {
        "decision": "approve", "reason_code": "ok", "evidence_asset_ids": [ASSET],
    }, expected_version=refund["version"])
    orig_key, changed_key = "provider-lost-orig", "provider-lost-new"
    desk.provider.register(orig_key, "timeout")
    assert desk.provider.submit(orig_key, Decimal("40"), "TWD", f"{payment['id']}/{refund['id']}").status == "unknown"
    desk.provider.register(changed_key, RefundProviderResult("confirmed", "psp-changed", NOW))
    if provider_reply is not None:
        desk.provider.confirm_not_submitted(changed_key)

    # Simulate journal loss (fresh XDG_STATE_HOME) and lookup-only mode.
    empty_state = tmp_path / "lost-journal"
    empty_state.mkdir(exist_ok=True)
    monkeypatch.setenv("XDG_STATE_HOME", str(empty_state))
    monkeypatch.setenv("LONGHAO_REFUND_LOOKUP_ONLY", "1")
    desk.restart(crash=True)

    with pytest.raises(ConflictError) as blocked:
        desk.call("execute_refund", PAYER, refund["id"], {
            "approval_record_id": refund["id"], "original_payment_id": payment["id"],
            "provider_idempotency_key": changed_key, "last_provider_status": "confirmed_absent",
        }, expected_version=approved["version"])
    assert blocked.value.code == "refund_reconciliation_required"
    assert desk.provider.submit_calls == [orig_key] and not desk.state.journals
    kept = desk.state.refunds[TENANT, refund["id"]]
    assert (kept.status, kept.provider_idempotency_key) == ("approved", None)

    # Turning off lookup-only does not clear held=1; changed key remains blocked.
    monkeypatch.delenv("LONGHAO_REFUND_LOOKUP_ONLY", raising=False)
    desk.restart(crash=True)
    with pytest.raises(ConflictError) as still_blocked:
        desk.call("execute_refund", PAYER, refund["id"], {
            "approval_record_id": refund["id"], "original_payment_id": payment["id"],
            "provider_idempotency_key": changed_key, "last_provider_status": "confirmed_absent",
        }, expected_version=kept.version)
    assert still_blocked.value.code == "refund_reconciliation_required"
    assert desk.provider.submit_calls == [orig_key]

    # Original key can still be queried and reconciled cleanly.
    desk.provider.register(orig_key, RefundProviderResult("confirmed", "psp-orig-ok", NOW))
    settled = desk.call("execute_refund", PAYER, refund["id"], {
        "approval_record_id": refund["id"], "original_payment_id": payment["id"],
        "provider_idempotency_key": orig_key, "last_provider_status": "not_submitted",
    }, expected_version=kept.version)
    assert settled["state"] == "accounting_adjusted"
    assert desk.provider.submit_calls == [orig_key] and len(desk.state.journals) == 1


def test_concurrent_execute_refund_across_repositories_submits_and_posts_once(desk):
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-concurrent")
    refund = desk.call("request_refund", OPERATOR, desk.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    approved = desk.call("approve_refund", REVIEWER, refund["id"], {
        "decision": "approve", "reason_code": "ok", "evidence_asset_ids": [ASSET],
    }, expected_version=refund["version"])
    desk.provider.register("provider-race-1", RefundProviderResult("confirmed", "psp-race-1", NOW))
    desk.provider.register("provider-race-2", RefundProviderResult("confirmed", "psp-race-2", NOW))

    def execute(prov_key, idem_key):
        return lambda service: service.execute_refund(PAYER, refund["id"], {
            "approval_record_id": refund["id"], "original_payment_id": payment["id"],
            "provider_idempotency_key": prov_key, "last_provider_status": "not_submitted",
        }, expected_version=approved["version"], idempotency_key=idem_key)

    results = compete(
        desk,
        execute("provider-race-1", "race-cmd-1"),
        execute("provider-race-1", "race-cmd-2"),
        execute("provider-race-2", "race-cmd-3"),
    )
    successes = [r for r in results if not isinstance(r, Exception)]
    assert len(successes) == 1 and successes[0].data["state"] == "accounting_adjusted"
    assert len(desk.provider.submit_calls) == 1
    assert len(desk.state.journals) == 1
    assert desk.pg.admin("SELECT sum(debit), sum(credit) FROM finance.journal_line") == [(Decimal("40"), Decimal("40"))]

    # Exact Idempotency-Key replay returns cached response without calling the provider again.
    winning_cmd = f"race-cmd-{results.index(successes[0]) + 1}"
    winning_key = desk.provider.submit_calls[0]
    queries_before = len(desk.provider.query_calls)
    replayed = desk.service.execute_refund(PAYER, refund["id"], {
        "approval_record_id": refund["id"], "original_payment_id": payment["id"],
        "provider_idempotency_key": winning_key, "last_provider_status": "not_submitted",
    }, expected_version=approved["version"], idempotency_key=winning_cmd)
    assert replayed.idempotency_replayed is True
    assert replayed.data == successes[0].data
    assert len(desk.provider.query_calls) == queries_before
    assert len(desk.provider.submit_calls) == 1


@pytest.mark.parametrize("journal", ["unclaimed", "lost"])
def test_a_stored_key_the_provider_never_received_is_sent_once_after_a_restart(desk, tmp_path, monkeypatch, journal):
    """The process died after the store kept the key and before the journal claimed it."""
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-stored-key")
    refund = desk.call("request_refund", OPERATOR, desk.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    approved = desk.call("approve_refund", REVIEWER, refund["id"], {
        "decision": "approve", "reason_code": "ok", "evidence_asset_ids": [ASSET],
    }, expected_version=refund["version"])

    def crash(*args, **kwargs):
        raise DependencyUnavailableError("refund dispatch journal unavailable", code="refund_journal_unavailable")

    def execute(key, version, service=None, command=None):
        return (service or desk.service).execute_refund(PAYER, refund["id"], {
            "approval_record_id": refund["id"], "original_payment_id": payment["id"],
            "provider_idempotency_key": key, "last_provider_status": "confirmed_absent",
        }, expected_version=version, idempotency_key=command or desk.key())

    monkeypatch.setattr(desk.service.refund_journal, "claim_for_submit", crash)
    with pytest.raises(DependencyUnavailableError):
        execute("provider-stored", approved["version"])
    if journal == "lost":
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "new-volume"))
    desk.restart(crash=True)
    row = desk.state.refunds[TENANT, refund["id"]]
    assert (row.status, row.provider_idempotency_key) == ("submitted", "provider-stored")
    assert desk.provider.submit_calls == []

    with pytest.raises(ConflictError) as changed:
        execute("provider-other", row.version)
    assert changed.value.code == "provider_idempotency_key_mismatch"
    desk.provider.confirm_not_submitted("provider-stored")
    desk.provider.register("provider-stored", RefundProviderResult("confirmed", "psp-ok", NOW))
    first = execute("provider-stored", row.version, command="stored-once")
    desk.restart(crash=True)
    again = execute("provider-stored", row.version, command="stored-once")
    assert again.idempotency_replayed and again.data == first.data and first.data["state"] == "accounting_adjusted"
    assert desk.provider.submit_calls == ["provider-stored"]
    assert desk.pg.admin("SELECT sum(debit), sum(credit) FROM finance.journal_line") == [(Decimal("40"), Decimal("40"))]


# ---- one sender at a time, and a journal that catches up ------------------------------------------


def _approved_refund(desk, ref):
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", ref)
    refund = desk.call("request_refund", OPERATOR, desk.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    return desk.call("approve_refund", REVIEWER, refund["id"], {
        "decision": "approve", "reason_code": "ok", "evidence_asset_ids": [ASSET],
    }, expected_version=refund["version"])


def _pay(service, refund, key, version, command):
    return service.execute_refund(PAYER, refund["id"], {
        "approval_record_id": refund["id"], "original_payment_id": refund["original_payment_id"],
        "provider_idempotency_key": key, "last_provider_status": "confirmed_absent",
    }, expected_version=version, idempotency_key=command)


def test_a_second_process_cannot_take_a_refund_in_transit_for_one_never_sent(desk, monkeypatch):
    """The provider has not received the first request yet, so its "not submitted" is true and still no permission."""
    approved = _approved_refund(desk, "psp-overlap")
    key = "provider-overlap"
    desk.provider.register(key, RefundProviderResult("confirmed", "psp-overlap-refund", NOW))
    second = desk.new_service(PostgresRepository(desk.dsn))
    assert second.refund_journal is not desk.service.refund_journal
    assert second.refund_journal.path == desk.service.refund_journal.path
    submit, overlap = desk.provider.submit, []

    def in_transit(*args):
        monkeypatch.setattr(desk.provider, "submit", submit)
        desk.provider.confirm_not_submitted(key)
        row = desk.state.refunds[TENANT, approved["id"]]
        assert row.status == "submitted"
        with pytest.raises(ConflictError) as waiting:
            _pay(second, approved, key, row.version, "overlap-second")
        overlap.append((row.version, waiting.value.code))
        return submit(*args)

    monkeypatch.setattr(desk.provider, "submit", in_transit)
    first = _pay(desk.service, approved, key, approved["version"], "overlap-first")
    assert first.data["state"] == "accounting_adjusted" and overlap == [(approved["version"] + 1, "refund_result_pending")]
    assert desk.provider.submit_calls == desk.provider.query_calls == [key]
    assert desk.pg.admin("SELECT count(DISTINCT journal_id), sum(debit), sum(credit) FROM finance.journal_line") == [(1, 40, 40)]


def test_a_process_that_died_while_sending_leaves_no_lock_and_its_key_can_be_sent_again(desk):
    approved = _approved_refund(desk, "psp-died")
    key = "provider-died"
    script = f"""
import os, sys
sys.path[:0] = {[str(ROOT / "apps/api/src"), str(ROOT)]!r}
from modules.finance_control.domain import ActorContext
from modules.finance_control.ports import (FakeEvidenceAssets, FakeRefundEligibility, FakeRefundProvider, FakeSettlementStatements,
                                           FakeTaxMappings)
from modules.finance_control.postgres_repository import PostgresRepository
from modules.finance_control.service import FinanceControlService
provider = FakeRefundProvider()
provider.submit = lambda *args: os._exit(9)
service = FinanceControlService(PostgresRepository({desk.dsn!r}), provider, FakeSettlementStatements(), FakeEvidenceAssets(),
                                FakeTaxMappings(), refund_eligibility=FakeRefundEligibility())
service.execute_refund(ActorContext({TENANT!r}, {PAYER.actor_id!r}, frozenset(["refund_service"]), principal_type="service"), {approved["id"]!r}, {{
    "approval_record_id": {approved["id"]!r}, "original_payment_id": {approved["original_payment_id"]!r},
    "provider_idempotency_key": {key!r}, "last_provider_status": "not_submitted"}},
    expected_version={approved["version"]}, idempotency_key="died-first")
"""
    died = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120,
                          env={name: value for name, value in os.environ.items() if not name.startswith("PG")})
    assert died.returncode == 9, died.stderr
    row = desk.restart(crash=True).state.refunds[TENANT, approved["id"]]
    assert (row.status, row.provider_idempotency_key) == ("submitted", key)
    desk.provider.confirm_not_submitted(key)
    desk.provider.register(key, RefundProviderResult("confirmed", "psp-after-crash", NOW))
    assert _pay(desk.service, approved, key, row.version, "died-second").data["state"] == "accounting_adjusted"
    assert desk.provider.submit_calls == [key] and len(desk.state.journals) == 1


@pytest.mark.parametrize("entry", ["execute", "callback"])
def test_a_confirmation_the_journal_missed_is_added_by_the_replay_after_a_restart(desk, monkeypatch, entry):
    approved = _approved_refund(desk, "psp-missed")
    key, receipt = "provider-missed", "psp-missed-refund"
    desk.provider.register(key, RefundProviderResult("confirmed", receipt, NOW) if entry == "execute" else "timeout")
    callback = {"event_id": str(uuid4()), "refund_id": approved["id"], "provider_refund_ref": receipt, "status": "confirmed",
                "amount": approved["approved_amount"], "provider_occurred_at": wire_time(NOW), "evidence_asset_id": ASSET}
    if entry == "callback":
        _pay(desk.service, approved, key, approved["version"], "missed-sent")

    def command():
        if entry == "execute":
            return _pay(desk.service, approved, key, approved["version"], "missed-once")
        return desk.service.receive_refund_webhook(PSP, callback, idempotency_key="missed-once")

    def unavailable(*args, **kwargs):
        raise DependencyUnavailableError("refund dispatch journal unavailable", code="refund_journal_unavailable")

    monkeypatch.setattr(desk.service.refund_journal, "record_known", unavailable)
    with pytest.raises(DependencyUnavailableError) as missed:
        command()
    assert missed.value.code == "refund_journal_unavailable"
    desk.restart(crash=True)
    assert desk.state.refunds[TENANT, approved["id"]].status == "accounting_adjusted"
    before, queries = desk.service.refund_journal.inspect(TENANT, approved["id"]), list(desk.provider.query_calls)
    assert (before.held, before.provider_refund_ref) == (False, None)
    assert command().idempotency_replayed
    after = desk.service.refund_journal.inspect(TENANT, approved["id"])
    assert (after.provider_key, after.held, after.provider_refund_ref) == (key, True, receipt)
    assert desk.provider.submit_calls == [key] and desk.provider.query_calls == queries
    assert desk.pg.admin("SELECT count(DISTINCT journal_id), sum(debit), sum(credit) FROM finance.journal_line") == [(1, 40, 40)]


@pytest.mark.parametrize("looked_up", [False, True])
def test_two_processes_with_one_receipt_book_it_once(desk, monkeypatch, looked_up):
    """Each has passed every check before either of them books."""
    refunds = [_approved_refund(desk, f"psp-shared-{number}") for number in range(2)]
    keys, versions = ("provider-shared-0", "provider-shared-1"), [row["version"] for row in refunds]
    if looked_up:
        for number, key in enumerate(keys):
            desk.provider.register(key, "timeout")
            versions[number] = _pay(desk.service, refunds[number], key, versions[number], f"looked-up-{number}").data["version"]
    for key in keys:
        desk.provider.register(key, RefundProviderResult("confirmed", "receipt-shared", NOW))
    services = [desk.new_service(PostgresRepository(desk.dsn)) for _ in keys]
    identity.together_at_the_last_step(monkeypatch, *services)
    with ThreadPoolExecutor(2) as pool:
        states = list(pool.map(lambda row: _pay(*row).data["state"], zip(
            services, refunds, keys, versions, ("shared-0", "shared-1"), strict=True)))
    assert sorted(states) == ["accounting_adjusted", "reconciliation_required"]
    desk.restart(crash=True)
    assert sorted(desk.provider.submit_calls) == list(keys)
    assert desk.pg.admin("SELECT count(DISTINCT journal_id), sum(debit), sum(credit) FROM finance.journal_line") == [(1, 40, 40)]


def test_a_shared_receipt_is_not_booked_by_the_replay_after_a_journal_outage(desk, monkeypatch):
    first, second = (_approved_refund(desk, f"psp-outage-{number}") for number in range(2))
    for key in ("provider-first", "provider-second"):
        desk.provider.register(key, RefundProviderResult("confirmed", "receipt-shared", NOW))
    assert _pay(desk.service, first, "provider-first", first["version"], "first-once").data["state"] == "accounting_adjusted"
    submit = desk.provider.submit

    def unavailable(*args, **kwargs):
        raise DependencyUnavailableError("refund dispatch journal unavailable", code="refund_journal_unavailable")

    with monkeypatch.context() as broken:
        broken.setattr(desk.provider, "submit", lambda *args: (
            broken.setattr(desk.service.refund_journal, "_transaction", unavailable), submit(*args))[1])
        with pytest.raises(DependencyUnavailableError) as missed:
            _pay(desk.service, second, "provider-second", second["version"], "second-once")
    assert missed.value.code == "refund_journal_unavailable"
    desk.restart(crash=True)
    replay = _pay(desk.service, second, "provider-second", second["version"], "second-once")
    assert replay.idempotency_replayed and replay.data["state"] == "reconciliation_required"
    assert desk.service.refund_journal.inspect(TENANT, second["id"]).provider_refund_ref is None
    assert desk.provider.submit_calls == ["provider-first", "provider-second"]
    assert desk.pg.admin("SELECT count(DISTINCT journal_id), sum(debit), sum(credit) FROM finance.journal_line") == [(1, 40, 40)]


@pytest.mark.parametrize("decision", ["reject", "request_changes", "approve"])
def test_an_attested_key_can_be_decided_on_after_a_restart_without_the_journal(desk, tmp_path, monkeypatch, decision):
    refund, draft = identity.stored_but_never_sent(desk)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "new-volume"))
    desk.restart(crash=True)
    identity.sent_back_without_a_journal(desk, refund)
    clock, eligibility = desk.service._clock, desk.service.refund_eligibility
    desk.restart(crash=True)
    desk.service._clock, desk.service.refund_eligibility = clock, eligibility
    for key in ("provider-a", "provider-b"):
        desk.provider.register(key, RefundProviderResult("confirmed", f"receipt-{key}", NOW))
    if decision == "approve":
        assert identity.decide(desk, refund) == "approved"
        assert identity.pay(desk, refund, "provider-a", "confirmed_absent") == "accounting_adjusted"
    else:
        assert identity.decide(desk, refund, {"decision": decision, "reason_code": "no"}) == "rejected"
        again = identity.ask(desk, draft)
        assert (identity.decide(desk, again), identity.pay(desk, again, "provider-b")) == ("approved", "accounting_adjusted")
    assert desk.provider.submit_calls == ["provider-a" if decision == "approve" else "provider-b"]
    assert desk.pg.admin("SELECT count(DISTINCT journal_id), sum(debit), sum(credit) FROM finance.journal_line") == [(1, 40, 40)]


@pytest.mark.parametrize("decision", ["reject", "approve"])
def test_an_approval_to_look_up_survives_a_restart_and_never_pays(desk, decision):
    """The key never arrived, and the payer was not eligible when the lookup was approved."""
    refund, draft = identity.stored_but_never_sent(desk)
    with desk.pg.cluster.connect(desk.pg.name) as db:  # as a backup from before the approval has it
        db.execute("UPDATE finance.refund SET status='approval_pending', approved_by=NULL, approved_amount=NULL,"
                   " provider_idempotency_key=provider_idempotency_key WHERE id=%s", (refund["id"],))
    desk.restart(crash=True)
    identity.payer_is(desk, "denied")
    assert identity.decide(desk, refund) == "approved"
    desk.restart(crash=True)
    saved = desk.state.refunds[TENANT, refund["id"]]
    assert (saved.status, saved.approved_by, saved.approved_amount) == ("approved", REVIEWER.actor_id, None)
    desk.provider.confirm_not_submitted("provider-a")
    for key in ("provider-a", "provider-b"):
        desk.provider.register(key, RefundProviderResult("confirmed", f"receipt-{key}", NOW))
    assert identity.pay(desk, refund, "provider-b") == "provider_idempotency_key_mismatch"
    assert identity.pay(desk, refund, "provider-a", "confirmed_absent") == "refund_reapproval_required"
    desk.restart(crash=True)
    assert desk.provider.submit_calls == [] and not desk.state.journals
    if decision == "approve":
        assert identity.decide(desk, refund) == "approved"
        assert identity.pay(desk, refund, "provider-a", "confirmed_absent") == "accounting_adjusted"
    else:
        assert identity.decide(desk, refund, identity.REJECT) == "rejected"
        again = identity.ask(desk, draft)
        assert (identity.decide(desk, again), identity.pay(desk, again, "provider-b")) == ("approved", "accounting_adjusted")
    assert desk.provider.submit_calls == ["provider-a" if decision == "approve" else "provider-b"]
    assert desk.pg.admin("SELECT count(DISTINCT journal_id), sum(debit), sum(credit) FROM finance.journal_line") == [(1, 40, 40)]


def test_a_key_of_another_transfer_does_not_block_the_first_payout_after_a_restart(desk):
    refund = _approved_refund(desk, "psp-mistaken-key")
    desk.provider.register("foreign-key", RefundProviderResult("confirmed", "receipt-foreign", NOW))
    desk.provider.submit("foreign-key", Decimal("40"), "TWD", "another system")
    assert identity.pay(desk, refund, "foreign-key") == "refund_reconciliation_required"
    desk.restart(crash=True)
    assert not desk.service.refund_journal.inspect(TENANT, refund["id"]).held
    desk.provider.register("provider-a", RefundProviderResult("confirmed", "receipt-a", NOW))
    assert identity.pay(desk, refund, "provider-a") == "accounting_adjusted"
    assert desk.provider.submit_calls == ["foreign-key", "provider-a"]
    assert desk.pg.admin("SELECT count(DISTINCT journal_id), sum(debit), sum(credit) FROM finance.journal_line") == [(1, 40, 40)]


def test_one_command_key_pays_one_of_two_refunds_in_two_processes(desk):
    """Nothing is shared but the database, the journal and the provider."""
    services = [desk.new_service(PostgresRepository(desk.dsn)) for _ in range(2)]
    assert services[0].refund_journal is not services[1].refund_journal
    identity.check_one_command_key_in_two_commands(desk, services)
    desk.restart(crash=True)
    assert desk.pg.admin("SELECT count(DISTINCT journal_id), sum(debit), sum(credit) FROM finance.journal_line") == [(2, 80, 80)]


def test_an_interrupted_command_keeps_its_key_across_a_crash(desk):
    first, second = (_approved_refund(desk, f"psp-command-{number}") for number in range(2))
    submit = desk.provider.submit
    for key in ("provider-a", "provider-b"):
        desk.provider.register(key, RefundProviderResult("confirmed", f"receipt-{key}", NOW))

    def cut_off(*args):
        submit(*args)
        raise ConnectionError("synthetic drop after the provider accepted")

    with pytest.MonkeyPatch.context() as broken:
        broken.setattr(desk.provider, "submit", cut_off)
        assert identity.pay(desk, first, "provider-a", command="command-shared") == "refund_provider_unavailable"
    for refund, key, result in ((second, "provider-b", "idempotency_conflict"), (first, "provider-a", "accounting_adjusted"),
                                (first, "provider-a", "accounting_adjusted"), (second, "provider-b", "idempotency_conflict")):
        desk.restart(crash=True)
        assert identity.pay(desk, refund, key, command="command-shared") == result
    assert desk.provider.submit_calls == ["provider-a"] and desk.provider.query_calls == ["provider-a", "provider-a"]
    assert desk.pg.admin("SELECT count(DISTINCT journal_id), sum(debit), sum(credit) FROM finance.journal_line") == [(1, 40, 40)]
