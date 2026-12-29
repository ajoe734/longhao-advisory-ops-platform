"""UX5-OPPORTUNITY-DEV-5. Run this file in a fresh pytest process at the candidate HEAD."""
from __future__ import annotations

import atexit
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import fields, replace
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import time
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
from psycopg import errors, sql
from psycopg.types.json import Jsonb
import pytest

# Remove this copy/apply block when the steward lands the CRM host and worker files.
CHECKOUT = Path(__file__).resolve().parents[2]
HEAD = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=CHECKOUT, text=True).strip()
assert HEAD == os.environ.get("CANDIDATE_SHA", HEAD)
COPY = TemporaryDirectory(prefix="m10-candidate-")
atexit.register(COPY.cleanup)
ROOT = Path(COPY.name)
PATCH = "project/ux-v5-evidence/UX5-OPPORTUNITY/crm-postgres-host.patch"
with (ROOT / "candidate.tar").open("wb") as archive:
    subprocess.run(["git", "archive", HEAD], cwd=CHECKOUT, stdout=archive, check=True)
subprocess.run(["tar", "-xf", "candidate.tar"], cwd=ROOT, check=True)
subprocess.run(["git", "apply", "--check", PATCH], cwd=ROOT, check=True)
subprocess.run(["git", "apply", "--whitespace=error", PATCH], cwd=ROOT, check=True)
sys.path[:0] = [str(ROOT / "apps/api/src"), str(ROOT)]

from database.tools.verify_database import numbered_migrations
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.synthetic_seed import Seeder, iso
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.crm import automation as a, domain as d, plugin, source_policy as p, storage_codec as codec
from modules.crm.ports import FakeEvidencePort
from modules.crm.postgres_repository import PostgresRepository, TenantRepository
from modules.crm.repository import StoreState
from modules.crm.service import CrmService
from modules.crm.synthetic_sources import OFFERS, synthetic_id
from qa.test_ux_v4_crm import actor_for, call, case_path, generate
from tests.modules.audit.verify_population_schema import binaries
from tests.modules.crm.envelope import make_envelope
from workers.tasks.crm.consumer import M10EventConsumer
from workers.tasks.crm import tasks as worker_tasks
from workers.tasks.crm.tasks import LocalEventBus, OutboxPublisher, WorklistSweepWorker

assert all(Path(module.__file__).is_relative_to(ROOT) for module in (plugin, codec, worker_tasks))
DB = ROOT / "database"
SUPPLEMENT = DB / "proposals/ux-v5/opportunity/crm-runtime-storage.sql"
TENANT = str(SYNTHETIC_TENANT_ID)
SEEDED = "a2d788c2-2287-5f87-a543-e0ad843ccea7"
OTHER = "b439fa49-31bd-5745-a6ae-1a867e5f1495"
ACTOR = "4aab91c6-b5a8-54d9-abc2-12fa75dbcf5e"
CHECKER = "bb21b711-f25f-5af7-b2db-5798385c0e65"
CUSTOMER = "37c81365-3290-5667-8091-8e32df231885"
SERVICE = "d0498c2c-83f6-5f42-be4b-4ae42435fa82"
ASSET = "a047861d-f470-5e51-b456-1c3d42e91f9c"
NOW = datetime(2026, 12, 1, 2, 3, 4, 567890, tzinfo=timezone.utc)


def uid():
    return str(uuid4())


class Cluster:
    """PG16, Unix socket in an owner-only temporary directory, fresh database per test."""

    def __init__(self, pg, root):
        self.root = root
        self.env = dict(os.environ, LC_ALL="C")
        self.ctl = [pg / "pg_ctl", "-D", root / "data", "-w"]
        subprocess.run([pg / "initdb", "-D", root / "data", "-A", "trust", "-U", "postgres",
                        "-E", "UTF8", "--no-locale"], env=self.env, check=True, capture_output=True)

    def start(self):
        subprocess.run([*self.ctl, "-l", self.root / "server.log", "-o", f"-h '' -k {shlex.quote(str(self.root))}",
                        "start"], env=self.env, check=True, capture_output=True)

    def stop(self):
        subprocess.run([*self.ctl, "-m", "immediate", "stop"], env=self.env, check=True, capture_output=True)

    def dsn(self, database, user="fixture_m10"):
        return psycopg.conninfo.make_conninfo(host=str(self.root), port=5432, dbname=database, user=user)

    def admin(self, database="postgres"):
        return psycopg.connect(self.dsn(database, "postgres"), autocommit=True)


@pytest.fixture(scope="module")
def cluster():
    pg = binaries()
    assert pg is not None and os.geteuid() != 0, "PostgreSQL 16 and an unprivileged runner are required"
    with TemporaryDirectory(prefix="crm-") as root, pytest.MonkeyPatch.context() as settings:
        for key in list(os.environ):
            if key.startswith("PG"):
                settings.delenv(key)
        server = Cluster(pg, Path(root))
        server.start()
        try:
            with server.admin() as db:
                assert 160000 <= db.info.server_version < 170000
                assert db.execute("SHOW listen_addresses").fetchone() == ("",)
                version = db.execute("SELECT version()").fetchone()[0]
                print(HEAD, version)
                if proof := os.getenv("M10_PG_PROOF"):
                    Path(proof).write_text(json.dumps({"head": HEAD, "version": version,
                                                       "server_version_num": db.info.server_version}))
                db.execute("CREATE DATABASE prepared")
            with server.admin("prepared") as db:
                for path in [*numbered_migrations(), DB / "seeds/001_synthetic.sql",
                             DB / "proposals/M10/001_crm.sql", DB / "proposals/M10/002_source_policy_recovery.sql",
                             SUPPLEMENT.with_name("source-case-facts.sql"), SUPPLEMENT, SUPPLEMENT]:
                    db.execute(path.read_text())
                db.execute("CREATE ROLE fixture_m10 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10")
                db.execute("CREATE ROLE fixture_wrong LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m13")
                db.execute("CREATE ROLE fixture_bypass LOGIN NOSUPERUSER BYPASSRLS IN ROLE longhao_m10")
                # The legacy seed predates M10's mandatory due_at and worklist fields.
                db.execute("UPDATE crm.opportunity SET due_at=%s WHERE due_at IS NULL", (NOW,))
                db.execute("UPDATE crm.work_item SET worklist='renewal',reason_codes=ARRAY[reason_code] WHERE worklist IS NULL")
                db.execute("INSERT INTO core.tenant(id,code) VALUES (%s,'M10_HTTP_SYNTHETIC')", (TENANT,))
                for persona in ("sales", "sales-2", "sales-supervisor", "service-agent"):
                    db.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                                  VALUES (%s,%s,%s,'human','synthetic')""", (TENANT, PERSONAS_BY_KEY[persona].id, persona))
                for tenant in (TENANT, SEEDED):
                    db.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                                  VALUES (%s,'00000000-0000-0000-0000-000000000001','m10-worker','service','synthetic')""",
                               (tenant,))
                for index in range(3):
                    db.execute("INSERT INTO customer.customer(tenant_id,id) VALUES (%s,%s)",
                               (TENANT, synthetic_id(f"customers/S07-{index}")))
            yield server
        finally:
            server.stop()


@pytest.fixture
def pg(cluster, monkeypatch):
    monkeypatch.delenv("LONGHAO_M10_STATE_PATH", raising=False)
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    name = "m10_" + uuid4().hex
    with cluster.admin() as db:
        db.execute(sql.SQL("CREATE DATABASE {} TEMPLATE prepared").format(sql.Identifier(name)))

    def admin(query, params=None):
        with cluster.admin(name) as db:
            result = db.execute(query, params)
            return result.fetchall() if result.description else None

    def dsn(user="fixture_m10"):
        return cluster.dsn(name, user)

    return SimpleNamespace(admin=admin, cluster=cluster, dsn=dsn, repo=PostgresRepository(dsn()))


# Explicit independent manifest. Adding even a defaulted field requires a storage decision.
FIELDS = {
    StoreState: (
        "marketing_attributions opportunities source_rules source_decisions source_signal_receipts "
        "source_generations source_assignments activities conversions conversion_by_contract_service "
        "work_items work_item_by_dedupe suppressions applications contracts entitlements ownership "
        "support_cases payments consents kyc_refresh_due contract_service_to_contract audit_events "
        "outbox inbox idempotency automation_runs automation_reviews"
    ),
    d.MarketingAttribution: (
        "id tenant_id version created_at updated_at customer_id source_type acquired_at evidence_sha256 "
        "campaign_ref channel_ref evidence_asset_id supersedes_id"
    ),
    d.Opportunity: (
        "id tenant_id version created_at updated_at customer_id kind target_service_code due_at status "
        "owner_actor_id contract_service_id open_reason_code loss_reason_code converted_at "
        "source_pool_entry_id claim_assignment_id owner_since"
    ),
    d.SalesActivity: (
        "id tenant_id version created_at updated_at customer_id opportunity_id actor_id activity_type "
        "occurred_at evidence_asset_id two_way outcome_code qualifies_for_claim "
        "customer_response_evidence_id needs_summary late_entry late_entry_approved_by "
        "late_entry_approved_at promise_review owner_since"
    ),
    d.ClaimRecord: (
        "salesperson_id activity_ids claimed_at reason_code"
    ),
    d.Conversion: (
        "id tenant_id version created_at updated_at customer_id opportunity_id contract_service_id "
        "application_id conversion_kind finance_transaction_ref claimed_salesperson_id claim_history "
        "evidence_activity_ids decision_status sales_actor_id decided_by decision_at attribution_id "
        "policy_version original_decision refund_id qualifying_activity_ids"
    ),
    d.CrmWorkItem: (
        "id tenant_id version created_at updated_at customer_id worklist dedupe_key next_action due_at "
        "reason_codes status opportunity_id owner_actor_id evidence_refs suggestion_origin note"
    ),
    d.Suppression: (
        "id tenant_id version created_at updated_at customer_id scope reason_code actor_id valid_from "
        "reason_ref valid_until"
    ),
    d.ApplicationProjection: (
        "tenant_id application_id customer_id package_version_id intent customer_signed company_decision "
        "contract_id"
    ),
    d.ContractProjection: (
        "tenant_id contract_id customer_id effective_at terminated_at service_ends_at"
    ),
    d.EntitlementProjection: (
        "tenant_id entitlement_id customer_id contract_id state valid_until"
    ),
    d.OwnershipProjection: (
        "tenant_id customer_id salesperson_id state updated_at in_company_pool assignment_id "
        "effective_at"
    ),
    d.SupportCaseProjection: (
        "tenant_id case_id customer_id category priority open resolved_at"
    ),
    d.PaymentProjection: (
        "tenant_id application_id status customer_id reason_code confirmed_at"
    ),
    d.AuditEvent: (
        "id tenant_id actor_id purpose action aggregate_type aggregate_id aggregate_version "
        "correlation_id result reason_code recorded_at"
    ),
    d.OutboxEvent: (
        "event_id event_type tenant_id aggregate_type aggregate_id aggregate_version sequence_no "
        "correlation_id causation_id idempotency_key classification payload occurred_at emitted_at "
        "status attempt_count lease_owner lease_until next_attempt_at last_error_code"
    ),
    d.InboxReceipt: (
        "tenant_id consumer producer event_id event_type payload_sha256 aggregate_id sequence_no status "
        "result_code applied_at"
    ),
    d.IdempotencyReceipt: (
        "tenant_id actor_id operation key request_sha256 response_status response_value error "
        "completed_at aggregate_version"
    ),
    p.RuleSettings: (
        "maturity_days minimum_sample minimum_signals renewal_window_days observation_window_days "
        "contact_cooldown_days"
    ),
    p.SourceRule: (
        "source number settings effective_from maker_id checker_id status revision simulation "
        "data_fields sample_review return_reason hypothesis stop"
    ),
    p.FixedOffer: (
        "code version title amount currency billing_interval terms service_code status"
    ),
    p.SourceSignal: (
        "id source customer_id occurred_at condition segment campaign offer_code consent_purpose "
        "consent_evidence_id consent_granted signals current_service current_contract_id "
        "current_entitlement_id service_ends_at eligible service_restricted obligation annual_event_id "
        "demand"
    ),
    p.AnnualObligation: (
        "tenant_id contract_id obligation_id cycle_id version customer_id contract_service_id "
        "entitlement_id valid_from valid_until due_at"
    ),
    p.DemandEvidence: (
        "id kind summary recorded_at"
    ),
    p.SourceGeneration: (
        "id tenant_id source rule_number rule_revision generated_at source_event_ids assigned_count "
        "excluded_count"
    ),
    p.SourceDecision: (
        "signal rule_number evaluated_at reason offer opportunity_id generation_id annual_receipt checks "
        "facts linked_opportunity_id prior_opportunity_id history"
    ),
    p.ContactRecord: (
        "recorded_at actor_id outcome next_step contacted_at channel need_summary next_step_due_at"
    ),
    p.DateCorrection: (
        "signal_id before after reason recorded_at"
    ),
    p.Reclassification: (
        "classification reason actor_id recorded_at service_case_id"
    ),
    p.SourceAssignment: (
        "source rule_number offer signal owner_id assigned_at maturity_days maintenance_owner_id "
        "recommended_at failed_at failure_reason next_step outcome contacts next_step_due_at "
        "need_summary need_confirmed_at assessment_requested_at corrections withdrawn_at reclassified "
        "transfers"
    ),
    a.AutomationRun: (
        "id tenant_id capability model_version prompt_version ruleset_version source_refs input_sha256 "
        "drafts created_at status"
    ),
    a.AutomationReview: (
        "id tenant_id run_id reviewer_id action reason_code reviewed_at"
    ),
    a.ContactDraft: (
        "work_item_id headline suggested_next_step"
    ),
}


def test_codec_field_contract_and_errors():
    assert set(FIELDS) == {StoreState, *codec._RECORDS.values()}
    for cls, names in FIELDS.items():
        assert [f.name for f in fields(cls)] == names.split()
    data = (NOW, NOW.date(), ("a", None), [1, False], {"漢字": 1.25})
    assert codec.decode(json.loads(json.dumps(codec.encode(data)))) == data
    for error_cls in codec._ERRORS.values():
        error = error_cls("test", code="test_code", current_version=7, field_name="version")
        restored = codec.decode(codec.encode(error))
        assert type(restored) is error_cls and vars(restored) == vars(error)
    record = codec.encode(p.RuleSettings(7, 1, 3))
    for broken in [dict(record, version=2), dict(record, version=True), dict(record, extra=0),
                   dict(record, data={}), dict(record, data=dict(record["data"], maturity_days=True)),
                   dict(record, data=dict(record["data"], extra="x")), {**record, "$m10": "OtherType"}]:
        with pytest.raises(d.DependencyUnavailableError):
            codec.decode(broken)
    with pytest.raises(d.DependencyUnavailableError):
        codec.encode(object())


def test_explicit_bad_dsn_never_uses_memory(monkeypatch):
    monkeypatch.delenv("LONGHAO_M10_STATE_PATH", raising=False)
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    runtime.m10_database_url = ""
    with pytest.raises(RuntimeError, match="DSN"):
        plugin.register(runtime)
    assert not runtime.routers


@contextmanager
def host(pg, injected=False):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    if injected:
        runtime.m10_repository = pg.repo.for_tenant(TENANT)
    else:
        runtime.m10_database_url = pg.dsn()
    plugin.register(runtime)
    world = existing_world(runtime)
    assert isinstance(world.modules["M10"].repository, TenantRepository)
    assert isinstance(world.service("M10", "service"), plugin.PostgresCrmService)
    with TestClient(create_app(runtime)) as client:
        yield Seeder(client, world)


def test_http_source_assignment_contact_close_and_recovery(pg):
    with host(pg) as s:
        call(s, "sales", "POST", "/crm/sources/S07/generations", {"number": 1}, '"1"', expect=(403,))
        first = generate(s, "S07", key="m10-source-run")
        assigned = [r for r in first.body["decisions"] if r["reason"] == "assigned"]
        assert len(assigned) == 2 and len(first.body["decisions"]) == 3
        seller, path = actor_for(s, assigned[0]), case_path(assigned[0])
        call(s, "sales-2" if seller == "sales" else "sales", "GET", path, expect=(403, 404))
        contact = {"action": "record_outcome", "outcome": "interested", "need_summary": "合成需求",
                   "contacted_at": iso(datetime.now(timezone.utc)), "channel": "phone", "next_step": "合成回覆",
                   "next_step_due_at": iso(datetime.now(timezone.utc) + timedelta(days=1))}
        changed = call(s, seller, "POST", path, contact, '"1"', key="m10-contact-one")
        assert changed.etag == '"2"'
    pg.cluster.stop()
    pg.cluster.start()
    with host(pg, injected=True) as s:
        assert generate(s, "S07", key="m10-source-run").body == first.body
        assert call(s, seller, "POST", path, contact, '"1"', key="m10-contact-one").body == changed.body
        call(s, seller, "POST", path, dict(contact, next_step="changed"), '"1"', key="m10-contact-one", expect=(409,))
        close = {"action": "close_failed", "outcome": "declined"}
        call(s, seller, "POST", path, close, '"1"', expect=(412,))
        result = call(s, seller, "POST", path, close, changed.etag, key="m10-close-once")
        assert result.etag == '"3"'
        assert call(s, seller, "GET", path).body["opportunity"]["state"] == "lost"
        assert generate(s, "S07").body["decisions"] == []
    state = pg.repo.for_tenant(TENANT).snapshot()
    assert len(state.source_signal_receipts) == 3 and len(state.source_assignments) == 2
    assert len(state.work_items) == 1 and next(iter(state.work_items.values())).status == "done"
    assert pg.admin("SELECT outcome,channel FROM crm.source_contact WHERE tenant_id=%s", (TENANT,)) == [("interested", "phone")]
    assert pg.admin("SELECT count(*) FROM core.outbox WHERE tenant_id=%s AND aggregate_id=%s",
                    (TENANT, assigned[0]["opportunity_id"])) == [(3,)]


def populated(state):
    """Synthetic entity graph, including fields that the public routes never expose."""
    t, at, later = SEEDED, NOW, NOW + timedelta(days=3)
    contract = "cbec69c7-a0a2-5523-8e6f-7f5b5bf9d471"
    app, entitlement, case, source, linked, generation = (uid() for _ in range(6))
    original = next(iter(state.marketing_attributions.values()))
    prior = next(iter(state.opportunities.values()))
    attribution = d.MarketingAttribution(uid(), t, 1, at, at, CUSTOMER, "web", at, "a"*64,
                                         "batch", "fixture", ASSET, original.id)
    state.marketing_attributions[t, attribution.id] = attribution
    opp = d.Opportunity(uid(), t, 1, at, at, CUSTOMER, "renewal", "RESEARCH_ACCESS", later,
                        "lost", ACTOR, contract, "renewal_due", "withdrawn", later, uid(), uid(), at)
    state.opportunities[t, opp.id] = opp
    activity = d.SalesActivity(uid(), t, 1, at, at, CUSTOMER, opp.id, ACTOR, "meeting", at,
                               ASSET, True, "contacted", True, uid(), "詳細", True, CHECKER, later, "pending", at)
    state.activities[t, activity.id] = activity
    claim = d.ClaimRecord(ACTOR, (activity.id,), later, "evidence")
    conversion = d.Conversion(uid(), t, 1, at, at, CUSTOMER, opp.id, SERVICE, app, "renewal", uid(), ACTOR,
                              (claim,), (activity.id,), "approved", ACTOR, CHECKER, later, attribution.id,
                              "test-policy", {"decision": "approved"}, uid(), (activity.id,))
    state.conversions[t, conversion.id] = conversion
    state.conversion_by_contract_service[t, SERVICE] = conversion.id
    item = d.CrmWorkItem(uid(), t, 1, at, at, CUSTOMER, "renewal", uid(), "call", later, ("one", "two"),
                         "assigned", opp.id, ACTOR, (ASSET,), "human", "備註")
    state.work_items[t, item.id] = item
    state.work_item_by_dedupe[t, item.dedupe_key] = item.id
    restriction = d.Suppression(uid(), t, 1, at, at, CUSTOMER, "sales_contact", "opt_out", ACTOR, at, uid(), later)
    state.suppressions[t, restriction.id] = restriction
    state.applications[t, app] = d.ApplicationProjection(t, app, CUSTOMER, uid(), "new", True, "accept", contract)
    state.contracts[t, contract] = d.ContractProjection(t, contract, CUSTOMER, at, later, later)
    state.entitlements[t, entitlement] = d.EntitlementProjection(t, entitlement, CUSTOMER, contract, "active", later)
    state.ownership[t, CUSTOMER] = d.OwnershipProjection(t, CUSTOMER, ACTOR, "active", at, False, uid(), at)
    state.support_cases[t, case] = d.SupportCaseProjection(t, case, CUSTOMER, "general", "normal", False, at)
    state.payments[t, app] = d.PaymentProjection(t, app, "confirmed", CUSTOMER, "paid", at)
    state.contract_service_to_contract[t, SERVICE] = contract
    state.consents[t, uid()] = {"customer_id": CUSTOMER, "purpose": "marketing", "granted": True}
    state.kyc_refresh_due[t, CUSTOMER] = {"due": later, "days": (date(2026, 12, 1),)}
    run = a.AutomationRun(uid(), t, "daily", "v1", "p1", "r1", (item.id,), "b"*64,
                          (a.ContactDraft(item.id, "備忘", "檢視"),), at)
    state.automation_runs[t, run.id] = run
    review = a.AutomationReview(uid(), t, run.id, ACTOR, "rejected", "other", later)
    state.automation_reviews[t, review.id] = review
    settings = p.RuleSettings(7, 3, 2, 30, 60, 4)
    state.source_rules[t, "S05", 2] = p.SourceRule(
        "S05", 2, settings, at, ACTOR, CHECKER, "approved", 7, {"count": 1}, ("contract_term",),
        {"accepted": True}, "old", "hypothesis", {"reason": "test"})
    obligation = p.AnnualObligation(t, contract, uid(), uid(), 4, CUSTOMER, SERVICE, entitlement, at, later, later)
    signal = p.SourceSignal(source, "S05", CUSTOMER, at, "renewable_contract", "segment", "campaign", "standard",
                            "marketing", uid(), True, 3, "basic", contract, entitlement, later, True, False,
                            obligation, uid(), p.DemandEvidence(uid(), "question", "合成提問", at))
    offer = OFFERS["standard"]
    state.source_generations[t, generation] = p.SourceGeneration(generation, t, "S05", 2, 7, at, (source, linked), 1, 1)
    decision = p.SourceDecision(signal, 2, at, "assigned", offer, opp.id, generation, {"status": "done"},
                                (("policy", None), ("terms", "ok")), {"test": [1, 2]}, None, prior.id,
                                ((at, 1, "capacity_unknown"),))
    state.source_decisions[t, source] = decision
    state.source_decisions[t, linked] = replace(decision, signal=replace(signal, id=linked), opportunity_id=None,
                                                linked_opportunity_id=opp.id, reason="duplicate_open_opportunity")
    for event in (source, linked):
        state.source_signal_receipts[t, "S05", event] = generation
    contact = p.ContactRecord(at, ACTOR, "interested", "call", at, "phone", "確認", later)
    correction = p.DateCorrection(source, at, later, "corrected", at)
    reclassified = p.Reclassification("service_request", "redirect", CHECKER, at, case)
    state.source_assignments[t, opp.id] = p.SourceAssignment(
        "S05", 2, offer, signal, ACTOR, at, 7, CHECKER, at, later, "withdrawn", "call", "withdrawn",
        (contact, replace(contact, next_step="second")), later, "確認", at, at, (correction,), later,
        reclassified, ({"from": ACTOR, "to": CHECKER},))
    state.audit_events.append(d.AuditEvent(uid(), t, ACTOR, "operations", "m10.test", "opportunity", opp.id,
                                           1, uid(), "rejected", "replay", at))
    event = d.OutboxEvent(uid(), "crm.opportunity_changed", t, "opportunity", opp.id, 1, 1, uid(), uid(), uid(),
                          "customer_confidential", {"opportunity_id": opp.id}, at, at, "leased", 2,
                          "worker", later, later, "test")
    state.outbox[t, event.event_id] = event
    state.inbox[t, "M10", "M10", event.event_id] = d.InboxReceipt(
        t, "M10", "M10", event.event_id, event.event_type, event.payload_sha256, opp.id, 1, "applied", "ok", at)
    error = d.ConflictError("already claimed", code="duplicate", current_version=1, field_name="id")
    state.idempotency[t, ACTOR, "claim_conversion", "test-key"] = d.IdempotencyReceipt(
        t, ACTOR, "claim_conversion", "test-key", "c"*64, 409, {"nested": (at, False)}, error, at, 1)
    return state


def test_all_fields_round_trip(pg):
    expected = pg.repo.for_tenant(SEEDED).atomic(populated)
    assert all(vars(expected).values())
    restored = PostgresRepository(pg.dsn()).for_tenant(SEEDED).snapshot()
    for name in vars(expected):
        if name == "idempotency":
            for key, receipt in expected.idempotency.items():
                got = restored.idempotency[key]
                assert type(got.error) is type(receipt.error) and vars(got.error) == vars(receipt.error)
                assert replace(got, error=None) == replace(receipt, error=None)
        else:
            assert getattr(restored, name) == getattr(expected, name), name
    assert pg.admin("SELECT contact_no,next_step FROM crm.source_contact ORDER BY contact_no") == [(1, "call"), (2, "second")]
    assert pg.admin("SELECT count(*) FROM crm.conversion WHERE conversion_type='sales_assisted'") == [(1,)]
    assert pg.admin("SELECT count(*) FROM core.idempotency_record WHERE redacted_response IS NOT NULL") == [(0,)]
    pg.admin(SUPPLEMENT.read_text())
    assert pg.repo.for_tenant(SEEDED).snapshot().source_decisions == expected.source_decisions


@pytest.mark.parametrize("corrupt", [
    "UPDATE crm.command_response SET codec_version=2",
    "UPDATE crm.runtime_projection SET codec_version=2",
    """UPDATE crm.source_signal_receipt SET signal_snapshot=jsonb_set(signal_snapshot,'{data,demand,data,new_field}','1')""",
    """UPDATE crm.source_rule_version SET settings=jsonb_set(settings,'{version}','2')""",
    """UPDATE crm.source_rule_version SET settings=settings #- '{data,minimum_sample}'""",
    """UPDATE crm.command_response SET error=jsonb_set(error,'{$m10}','"UnknownError"')""",
])
def test_unknown_or_missing_data_fails_closed(pg, corrupt):
    repo = pg.repo.for_tenant(SEEDED)
    repo.atomic(populated)
    pg.admin(corrupt)
    with pytest.raises(d.DependencyUnavailableError):
        repo.read(lambda _: pytest.fail("partial read"))
    with pytest.raises(d.DependencyUnavailableError):
        repo.atomic(lambda _: pytest.fail("overwrite"))


def test_reject_unknown_field_during_write_and_inconsistent_indices(pg):
    repo = pg.repo.for_tenant(SEEDED)
    before = repo.snapshot()
    with pytest.raises(d.DependencyUnavailableError):
        repo.atomic(lambda state: setattr(next(iter(state.opportunities.values())), "unknown_field", "new"))
    with pytest.raises(d.DependencyUnavailableError):
        repo.atomic(lambda state: state.work_item_by_dedupe.clear())
    assert repo.snapshot() == before


def race(action):
    gate = Barrier(2, timeout=10)

    def worker(i):
        gate.wait()
        return action(i)

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(worker, (0, 1)))


def check_generation_audits(state, command_results):
    # The composed HTTP middleware also ticks M10's self-consumer after each POST.
    assert [e.result for e in state.audit_events if e.action == "m10.generate_crm_source"] == command_results
    assert Counter(e.action for e in state.audit_events) == {
        "m10.generate_crm_source": len(command_results),
        "m10.consume.crm.opportunity_changed": 2, "m10.consume.crm.source_generation_recorded": 1,
    }
    assert Counter(e.result_code for e in state.inbox.values()) == {
        "opportunity_change_acknowledged": 2, "source_generation_acknowledged": 1,
    }
    assert {e.event_id for e in state.inbox.values()} == {e.event_id for e in state.outbox.values()}


def test_two_hosts_same_key_then_competing_versions(pg):
    with host(pg) as one, host(pg, injected=True) as two:
        clients = [one, two]
        results = race(lambda i: call(clients[i], "sales-supervisor", "POST", "/crm/sources/S07/generations",
                                      {"number": 1}, '"1"', key="m10-concurrent-source"))
        assert results[0].body == results[1].body
        state = pg.repo.for_tenant(TENANT).snapshot()
        assert len(state.source_generations) == len(state.idempotency) == 1
        check_generation_audits(state, ["succeeded"])
        assert len(state.source_decisions) == 3 and len(state.opportunities) == 2
        assert len(state.outbox) == 3
        row = next(r for r in results[0].body["decisions"] if r["reason"] == "assigned")
        seller, path = actor_for(one, row), case_path(row)
        results = race(lambda i: call(clients[i], seller, "POST", path, {
            "action": "record_outcome", "outcome": "unreachable", "next_step": f"retry-{i}"},
            '"1"', key=f"competing-key-{i}", expect=(200, 412)))
        assert sorted(r.status for r in results) == [200, 412]
    state = PostgresRepository(pg.dsn()).for_tenant(TENANT).snapshot()
    assert state.opportunities[TENANT, row["opportunity_id"]].version == 2
    assert len(state.source_assignments[TENANT, row["opportunity_id"]].contacts) == 1
    assert len(state.idempotency) == 2 and len(state.outbox) == 4


def upstream(pg, event):
    """Only the upstream producer is synthetic. Store its original envelope for the M10 consumer."""
    values = dict(event, payload=Jsonb(event["payload"]))
    pg.admin(sql.SQL("INSERT INTO core.outbox ({}) VALUES ({})").format(
        sql.SQL(",").join(map(sql.Identifier, values)), sql.SQL(",").join([sql.Placeholder()] * len(values))),
        tuple(values.values()))
    return event


def test_registered_sweep_resumes_inbox_and_deduplicates_work(pg):
    app, customer, package = uid(), synthetic_id("customers/S07-0"), uid()
    common = dict(tenant_id=TENANT, aggregate_type="application", aggregate_id=app)
    created = upstream(pg, make_envelope(**common, producer="M01", event_type="application.created",
                                         payload=dict(application_id=app, customer_id=customer,
                                                      package_version_id=package, intent="new")))
    signed = upstream(pg, make_envelope(**common, producer="M02", event_type="application.customer_signed",
                                        payload=dict(application_id=app, customer_signature_id=uid(),
                                                     package_version_id=package, document_sha256="d"*64,
                                                     customer_signed_at="2026-11-20T00:00:00.000000Z")))
    with host(pg) as s:
        consumer = s.world.modules["M10"].consumer
        assert consumer.consume(created).status == "applied"
        assert consumer.consume(signed).status == "applied"
    with host(pg, injected=True) as s:
        assert s.world.modules["M10"].consumer.consume(created).status == "duplicate"
        sweep = dict(s.world.workers)["M10.worklist_sweep"]
        assert sweep()[TENANT].created == 1
        assert sweep()[TENANT].created == 0
        rows = call(s, "sales-supervisor", "GET", "/crm/worklists?as_of=2099-01-01T00:00:00Z").body["items"]
        assert len(rows) == 1 and rows[0]["worklist"] == "pending_review" and rows[0]["customer_id"] == customer
    assert pg.admin("SELECT count(*) FROM crm.work_item WHERE tenant_id=%s", (TENANT,)) == [(1,)]
    assert pg.admin("SELECT count(*) FROM core.inbox WHERE tenant_id=%s AND status='applied'", (TENANT,)) == [(2,)]


def test_consumer_concurrent_redelivery_and_outbox_restart(pg):
    event = make_envelope(tenant_id=SEEDED, producer="M01", event_type="customer.consent_changed",
                          aggregate_type="customer", aggregate_id=CUSTOMER,
                          payload=dict(customer_id=CUSTOMER, consent_id=uid(), purpose="marketing", granted=False))

    def consume(env):
        repo = PostgresRepository(pg.dsn()).for_tenant(SEEDED)
        return M10EventConsumer(repo, CrmService(repo, FakeEvidencePort())).consume(env).status

    repo = pg.repo.for_tenant(SEEDED)
    with pytest.raises(d.DependencyUnavailableError):
        consume(event)  # No authoritative producer metadata.
    before = repo.snapshot()
    assert not before.outbox and not before.inbox and not before.suppressions and not before.audit_events
    upstream(pg, event)
    assert sorted(race(lambda _: consume(event))) == ["applied", "duplicate"]
    assert consume(event) == "duplicate"
    changed = dict(event["payload"], granted=True)
    with pytest.raises(d.ConflictError) as error:
        consume(dict(event, payload=changed, payload_sha256=d.canonical_hash(changed)))
    assert error.value.code == "inbox_payload_mismatch"
    state = repo.snapshot()
    assert len(state.inbox) == len(state.audit_events) == len(state.outbox) == len(state.suppressions) == 1
    bus = LocalEventBus()
    assert OutboxPublisher(repo, bus).run_once("one").processed == 1
    assert OutboxPublisher(PostgresRepository(pg.dsn()).for_tenant(SEEDED), bus).run_once("two").processed == 0
    assert len(bus.envelopes) == 1 and next(iter(repo.snapshot().outbox.values())).status == "published"


@pytest.mark.parametrize("table", [
    "crm.opportunity", "crm.source_contact", "core.audit_event", "core.outbox", "core.inbox",
    "core.idempotency_record", "crm.command_response",
])
def test_fault_after_each_insert_rolls_back_whole_unit(pg, table):
    # A real AFTER trigger aborts the PostgreSQL transaction, including earlier successful inserts.
    repo = pg.repo.for_tenant(SEEDED)
    before = repo.snapshot()
    pg.admin("""CREATE FUNCTION crm.fixture_abort() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'synthetic failure'; END $$""")
    pg.admin(sql.SQL("CREATE TRIGGER fixture_abort AFTER INSERT ON {} FOR EACH ROW EXECUTE FUNCTION crm.fixture_abort()")
             .format(sql.Identifier(*table.split("."))))
    with pytest.raises(d.DependencyUnavailableError):
        repo.atomic(populated)
    assert repo.snapshot() == before
    for name in ("core.audit_event", "core.inbox", "core.idempotency_record", "crm.command_response",
                 "crm.source_contact", "crm.source_signal_receipt", "crm.runtime_projection", "crm.source_decision"):
        assert pg.admin(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(*name.split(".")))) == [(0,)]
    assert pg.admin("SELECT count(*) FROM core.outbox WHERE producer='M10'") == [(0,)]


def test_interrupted_backend_recovers_once(pg):
    # Disconnect after receipt insertion, before commit. Only this synthetic session is terminated.
    pg.admin("""CREATE FUNCTION crm.disconnect_fixture() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN PERFORM pg_advisory_xact_lock(701,10); RETURN NEW; END $$""")
    pg.admin("""CREATE TRIGGER disconnect_fixture AFTER INSERT ON crm.command_response
                FOR EACH ROW EXECUTE FUNCTION crm.disconnect_fixture()""")
    path, key = "/crm/sources/S07/generations", "m10-disconnected"
    with host(pg) as s, ThreadPoolExecutor(max_workers=1) as pool:
        with psycopg.connect(pg.dsn("postgres"), autocommit=True) as control:
            control.execute("SELECT pg_advisory_lock(701,10)")
            future = pool.submit(call, s, "sales-supervisor", "POST", path, {"number": 1}, '"1"', expect=(503,), key=key)
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                blocked = control.execute("""
                    SELECT pid FROM pg_stat_activity WHERE datname=current_database() AND usename='fixture_m10'
                    AND pg_backend_pid()=ANY(pg_blocking_pids(pid))
                """).fetchall()
                if blocked:
                    break
                time.sleep(0.02)
            assert len(blocked) == 1
            assert control.execute("SELECT pg_terminate_backend(%s,3000)", (blocked[0][0],)).fetchone() == (True,)
        future.result(timeout=10)
    state = pg.repo.for_tenant(TENANT).snapshot()
    assert not state.opportunities and not state.idempotency and not state.outbox and not state.source_generations
    # CrmService separately records the rejected attempt after rolling back the command.
    assert [event.result for event in state.audit_events] == ["rejected"]
    pg.admin("DROP TRIGGER disconnect_fixture ON crm.command_response")
    pg.cluster.stop()
    pg.cluster.start()
    with host(pg) as s:
        assert generate(s, "S07", key=key).body == generate(s, "S07", key=key).body
    state = pg.repo.for_tenant(TENANT).snapshot()
    assert len(state.source_generations) == len(state.idempotency) == 1
    check_generation_audits(state, ["rejected", "succeeded"])


@pytest.mark.parametrize("tenant", [None, OTHER])
def test_database_rls_without_context_and_with_other_tenant(pg, tenant):
    pg.repo.for_tenant(SEEDED).atomic(populated)
    with psycopg.connect(pg.dsn()) as db:
        db.execute("SET LOCAL ROLE longhao_m10")
        if tenant:
            db.execute("SELECT set_config('app.tenant_id',%s,true)", (tenant,))
        for table in ("crm.opportunity", "crm.activity", "crm.conversion", "crm.source_signal_receipt",
                      "crm.source_rule_version", "crm.source_generation", "crm.source_decision", "crm.source_assignment",
                      "crm.source_contact", "crm.runtime_projection", "crm.command_response", "core.audit_event",
                      "core.outbox", "core.inbox", "core.idempotency_record"):
            ident = sql.Identifier(*table.split("."))
            assert db.execute(sql.SQL("SELECT tenant_id FROM {}").format(ident)).fetchall() == []
        assert db.execute("UPDATE crm.opportunity SET status='lost' WHERE tenant_id=%s", (SEEDED,)).rowcount == 0
        with pytest.raises(errors.InsufficientPrivilege), db.transaction():
            db.execute("INSERT INTO crm.runtime_projection VALUES (%s,'consents',%s,1,'{}')", (SEEDED, uid()))
        with pytest.raises(errors.InsufficientPrivilege), db.transaction():
            db.execute("""INSERT INTO crm.opportunity(tenant_id,customer_id,kind,target_service_code)
                          VALUES (%s,%s,'new','synthetic')""", (SEEDED, CUSTOMER))
        db.execute("SELECT set_config('app.tenant_id',%s,true)", (SEEDED,))
        assert db.execute("SELECT count(*) FROM crm.opportunity").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM core.audit_event").fetchone()[0] == 1
        with pytest.raises(errors.InsufficientPrivilege), db.transaction():
            db.execute("UPDATE crm.runtime_projection SET tenant_id=%s", (OTHER,))
        with pytest.raises(errors.InsufficientPrivilege), db.transaction():
            db.execute("DELETE FROM crm.source_contact")
    assert pg.repo.for_tenant(OTHER).snapshot() == StoreState()


def test_foreign_keys_payloads_and_annual_obligation_cannot_cross_tenants(pg):
    repo = pg.repo.for_tenant(SEEDED)
    row = d.ContractProjection(OTHER, uid(), CUSTOMER)
    for key, value in (((OTHER, row.contract_id), replace(row, tenant_id=SEEDED)), ((SEEDED, row.contract_id), row)):
        with pytest.raises(d.DependencyUnavailableError):
            repo.atomic(lambda state: state.contracts.update({key: value}))
    with pytest.raises(d.DependencyUnavailableError):
        repo.atomic(lambda state: state.consents.update({(SEEDED, uid()): {"tenant_id": OTHER}}))
    assert not repo.snapshot().contracts and not repo.snapshot().consents
    repo.atomic(populated)
    pg.admin("""UPDATE crm.source_signal_receipt SET signal_snapshot=jsonb_set(
        signal_snapshot,'{data,obligation,data,tenant_id}',to_jsonb(%s::text))""", (OTHER,))
    with pytest.raises(d.DependencyUnavailableError):
        repo.snapshot()


@pytest.mark.parametrize("table, column, target, constraint", [
    ("work_item", "opportunity_id", "d138dace-2034-5309-87be-8283fb1684e8",
     "work_item_tenant_id_opportunity_id_fkey"),
    ("opportunity", "source_contract_id", "cbec69c7-a0a2-5523-8e6f-7f5b5bf9d471",
     "fk_m10_source_contract"),
])
def test_database_rejects_foreign_reference_only(pg, table, column, target, constraint):
    # Both tenants and their respective customers exist. Only the parent reference differs in scope.
    statement = {
        "work_item": """INSERT INTO crm.work_item
            (tenant_id,id,customer_id,opportunity_id,reason_code,next_action,due_at,dedupe_key,explanation,worklist)
            VALUES (%s,%s,%s,%s,'renewal','call',%s,'fk-probe','{}','renewal')""",
        "opportunity": """INSERT INTO crm.opportunity
            (tenant_id,id,customer_id,source_contract_id,due_at,kind,target_service_code)
            VALUES (%s,%s,%s,%s,%s,'renewal','RESEARCH_ACCESS')""",
    }[table]
    row_id = uid()
    with psycopg.connect(pg.dsn()) as db:
        db.execute("SET LOCAL ROLE longhao_m10")
        db.execute("SELECT set_config('app.tenant_id',%s,true)", (SEEDED,))
        assert db.execute(statement, (SEEDED, row_id, CUSTOMER, target, NOW)).rowcount == 1
        db.execute("SELECT set_config('app.tenant_id',%s,true)", (TENANT,))
        with pytest.raises(errors.ForeignKeyViolation) as denied, db.transaction():
            db.execute(statement, (TENANT, row_id, synthetic_id("customers/S07-0"), target, NOW))
        assert denied.value.diag.constraint_name == constraint
    query = sql.SQL("SELECT tenant_id::text,{}::text FROM crm.{} WHERE id=%s").format(
        sql.Identifier(column), sql.Identifier(table))
    assert pg.admin(query, (row_id,)) == [(SEEDED, target)]
    assert pg.repo.for_tenant(TENANT).snapshot() == StoreState()


def test_wrong_database_role_and_lost_rls_reject_every_access(pg):
    with psycopg.connect(pg.dsn("fixture_wrong")) as db:
        db.execute("SELECT set_config('app.tenant_id',%s,true)", (SEEDED,))
        with pytest.raises(errors.InsufficientPrivilege):
            db.execute("SELECT id FROM crm.opportunity")
    for user in ("fixture_wrong", "postgres", "fixture_bypass"):
        with pytest.raises(RuntimeError, match="unavailable"):
            PostgresRepository(pg.dsn(user))
    repo = pg.repo.for_tenant(SEEDED)
    assert repo.snapshot().opportunities
    pg.admin("ALTER TABLE crm.source_contact NO FORCE ROW LEVEL SECURITY")
    with pytest.raises(d.DependencyUnavailableError):
        repo.snapshot()
    pg.admin("ALTER TABLE crm.source_contact FORCE ROW LEVEL SECURITY")
    pg.admin("CREATE POLICY fixture_allow ON crm.opportunity USING (true)")
    with pytest.raises(d.DependencyUnavailableError):
        repo.snapshot()
    pg.admin("DROP POLICY fixture_allow ON crm.opportunity")
    pg.admin("REVOKE INSERT ON crm.command_response FROM longhao_m10")
    with pytest.raises(d.DependencyUnavailableError):
        repo.atomic(lambda _: pytest.fail("must check grants before the callback"))


def test_host_rejects_mixed_authorities_and_synthetic_production(pg, monkeypatch, tmp_path):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    runtime.m10_repository = pg.repo.for_tenant(OTHER)
    with pytest.raises(RuntimeError, match="tenant mismatch"):
        plugin.register(runtime)
    runtime.m10_repository = pg.repo
    runtime.m10_database_url = pg.dsn()
    with pytest.raises(RuntimeError, match="conflicting"):
        plugin.register(runtime)
    del runtime.m10_repository
    path = tmp_path / "unused.sqlite"
    with monkeypatch.context() as settings:
        settings.setenv("LONGHAO_M10_STATE_PATH", str(path))
        with pytest.raises(RuntimeError, match="conflicting"):
            plugin.register(runtime)
        assert not path.exists()
    runtime.config = PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)
    runtime.m10_tenant_id = TENANT
    with pytest.raises(RuntimeError, match="fake M10 adapters"):
        plugin.register(runtime)
    assert not runtime.routers


def test_host_rejects_foreign_authenticated_principal(pg):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    principal = PERSONAS_BY_KEY["sales"].principal()
    request = SimpleNamespace(method="GET", url=SimpleNamespace(path="/api/v1/crm/worklists"), headers={})
    resolver = plugin._context_resolver(runtime, pg.repo.for_tenant(TENANT).tenant)
    runtime.authenticator = SimpleNamespace(authenticate=lambda _: principal)
    assert resolver(request).tenant_id == TENANT
    runtime.authenticator = SimpleNamespace(authenticate=lambda _: replace(principal, tenant_id=UUID(OTHER)))
    with pytest.raises(PlatformError):
        resolver(request)


def test_missing_database_access_returns_503_and_no_fallback(pg):
    with host(pg) as s:
        pg.admin("ALTER TABLE crm.source_assignment DISABLE ROW LEVEL SECURITY")
        call(s, "sales-supervisor", "GET", "/crm/sources/S07", expect=(503,))
        call(s, "sales-supervisor", "POST", "/crm/sources/S07/generations", {"number": 1}, '"1"', expect=(503,))
        assert isinstance(s.world.modules["M10"].repository, TenantRepository)
    assert pg.admin("SELECT count(*) FROM crm.source_generation") == [(0,)]


def test_m10_widened_column_values_and_refund_replay(pg):
    repo = pg.repo.for_tenant(SEEDED)
    state = repo.atomic(populated)
    service = CrmService(repo, FakeEvidencePort())
    consumer = M10EventConsumer(repo, service)
    refund = uid()
    event = upstream(pg, make_envelope(
        event_type="finance.refund_confirmed", tenant_id=SEEDED, producer="M14", aggregate_type="refund",
        aggregate_id=refund, payload=dict(refund_id=refund, contract_id=state.contract_service_to_contract[SEEDED, SERVICE],
                                         original_payment_id=uid(), allocation_snapshot_id=uid(), confirmed_at=iso(NOW))))
    assert consumer.consume(event).result_code == "conversions_reversed:1"
    assert consumer.consume(event).status == "duplicate"
    converted = next(iter(repo.snapshot().conversions.values()))
    assert (converted.decision_status, converted.refund_id, converted.version) == ("reversed", refund, 2)
    assert converted.original_decision["state"] == "approved" and converted.sales_actor_id == ACTOR
    item = d.Opportunity(uid(), SEEDED, 1, NOW, NOW, CUSTOMER, "retention", "RESEARCH_ACCESS", NOW)
    repo.atomic(lambda s: s.opportunities.update({(SEEDED, item.id): item}))
    assert repo.snapshot().opportunities[SEEDED, item.id] == item
    with pytest.raises(d.DependencyUnavailableError):
        bad = replace(item, id=uid(), kind="unknown")
        repo.atomic(lambda s: s.opportunities.update({(SEEDED, bad.id): bad}))


def test_gap_retries_same_inbox_receipt_after_predecessor(pg):
    app = uid()
    common = dict(event_type="application.company_decided", tenant_id=TENANT, producer="M02",
                  aggregate_type="application", aggregate_id=app)
    late = upstream(pg, make_envelope(**common, sequence_no=2, aggregate_version=7, payload={
        "application_id": app, "acceptance_id": uid(), "decision": "accept", "contract_id": uid()}))
    first = upstream(pg, make_envelope(**common, sequence_no=1, aggregate_version=3, payload={
        "application_id": app, "acceptance_id": uid(), "decision": "request_changes", "contract_id": None}))
    with host(pg) as s:
        assert s.world.modules["M10"].consumer.consume(late).status == "retry"
    query = "SELECT id,status,aggregate_version FROM core.inbox WHERE event_id=%s"
    (receipt, status, version), = pg.admin(query, (late["event_id"],))
    assert (status, version) == ("retry", 7)
    with host(pg, injected=True) as s:
        consume = s.world.modules["M10"].consumer.consume
        assert [consume(event).status for event in (first, late, late)] == ["applied", "applied", "duplicate"]
    assert pg.admin(query, (late["event_id"],)) == [(receipt, "applied", 7)]
    assert len(pg.repo.for_tenant(TENANT).snapshot().audit_events) == 2


def test_two_applications_resweep_and_reject_stale_versions(pg):
    repo = pg.repo.for_tenant(TENANT)
    service = CrmService(repo, FakeEvidencePort(), clock=lambda: NOW)
    customer = synthetic_id("customers/S07-0")

    def applications(state):
        for app in (uid(), uid()):
            service.record_application_created(state, TENANT, app, customer, uid(), "new")
            service.record_application_customer_signed(state, TENANT, app)

    repo.atomic(applications)
    sweep = WorklistSweepWorker(service)
    assert sweep.run_once([TENANT])[TENANT].created == 1
    (key, first), = repo.snapshot().work_items.items()
    assert first.version == 2 and first.worklist == "pending_review"
    assert sweep.run_once([TENANT])[TENANT].updated == 2
    pg.cluster.stop()
    pg.cluster.start()
    fresh = PostgresRepository(pg.dsn()).for_tenant(TENANT)
    assert fresh.snapshot().work_items == {key: replace(first, version=4)}
    for version in (3, 4, 6):
        with pytest.raises(d.StaleVersionError):
            fresh.atomic(lambda state: state.work_items.update({key: replace(first, version=version, note="stale")}))
    assert pg.admin("SELECT version,note FROM crm.work_item WHERE tenant_id=%s", (TENANT,)) == [(4, None)]


def test_multiple_signals_keep_every_opportunity_version_and_event(pg):
    with host(pg) as s:
        source = s.world.service("M10", "service").source_inputs
        initial = source.signal_records[synthetic_id("signals/S07-0")]
        assigned = next(row for row in generate(s, "S07").body["decisions"] if row["signal_id"] == initial.id)
        oid = assigned["opportunity_id"]
        for count in (1, 2):
            ids = [uid() for _ in range(count)]
            for identifier in ids:
                source.signal_records[identifier] = replace(initial, id=identifier)
            result = generate(s, "S07", key=f"multi-signal-{count}")
            assert {r["signal_id"]: r["linked_opportunity_id"] for r in result.body["decisions"]} == dict.fromkeys(ids, oid)
            assert generate(s, "S07", key=f"multi-signal-{count}").body == result.body
        call(s, actor_for(s, assigned), "POST", case_path(assigned),
             {"action": "close_failed", "outcome": "declined"}, '"2"', expect=(412,))
    state = PostgresRepository(pg.dsn()).for_tenant(TENANT).snapshot()
    assert state.opportunities[TENANT, oid].version == 4
    assert sorted((e.sequence_no, e.aggregate_version) for e in state.outbox.values()
                  if e.aggregate_id == oid) == [(1, 1), (2, 2), (3, 3), (4, 4)]
    assert len(state.source_signal_receipts) == 6


def test_audit_offset_and_utc_match_after_reopen(pg):
    context = d.ActorContext(SEEDED, ACTOR, frozenset({"sales"}))
    expected = []
    for clock in (NOW.astimezone(timezone(timedelta(hours=8))), NOW):
        repo = PostgresRepository(pg.dsn()).for_tenant(SEEDED)
        service = CrmService(repo, FakeEvidencePort(), clock=lambda: clock)
        oid = next(iter(repo.snapshot().opportunities.values())).id

        def record(state):
            service._audit(state, context, "get_opportunity", "opportunity", oid, 1, uid(), "succeeded")
            return state.audit_events[-1]

        event = repo.atomic(record)
        expected.append(replace(event, recorded_at=NOW))
        restored = PostgresRepository(pg.dsn()).for_tenant(SEEDED).snapshot().audit_events
        assert restored == expected
        assert codec.encode(event) == codec.encode(expected[-1])
        assert pg.admin("SELECT occurred_at,event_hash FROM core.audit_event WHERE id=%s", (event.id,)) == [
            (NOW, d.canonical_hash(codec.encode(expected[-1])))]
    assert len(restored) == 2


@pytest.mark.parametrize("selection", ["only_b", "late_a", "implicit", "owner_since", "both"])
def test_policy_selected_activity_survives_refund_and_replay(pg, selection):
    repo = pg.repo.for_tenant(SEEDED)
    evidence = FakeEvidencePort()
    evidence.register(SEEDED, ASSET)
    seller = d.ActorContext(SEEDED, ACTOR, frozenset({"sales"}))
    checker = d.ActorContext(SEEDED, CHECKER, frozenset({"sales_supervisor"}))
    app, payment, oid = uid(), uid(), uid()
    a_id, b_id = sorted([uid(), uid()])
    start = NOW - timedelta(days=5)
    closed = NOW - timedelta(days=2)

    def prepare(state):
        state.opportunities[SEEDED, oid] = d.Opportunity(
            oid, SEEDED, 1, start, start, CUSTOMER, "renewal", "RESEARCH_ACCESS", NOW, owner_actor_id=ACTOR)
        for identifier in (a_id, b_id):
            late = identifier == a_id and selection in {"late_a", "implicit"}
            at = closed + timedelta(hours=1) if late else closed - timedelta(hours=1)
            state.activities[SEEDED, identifier] = d.SalesActivity(
                identifier, SEEDED, 1, at, at, CUSTOMER, oid, ACTOR, "meeting", at, ASSET, True,
                "contacted", True, customer_response_evidence_id=ASSET,
                owner_since=None if selection == "owner_since" and identifier == a_id else start)

    lookups = []

    def transaction_at(tenant, row, code, now):
        lookups.append(row.id)
        assert (tenant, row.application_id, row.contract_service_id, row.finance_transaction_ref,
                code, now) == (SEEDED, app, SERVICE, payment, "RESEARCH_ACCESS", NOW)
        return closed

    repo.atomic(prepare)
    inputs = SimpleNamespace(departed=lambda *_: False, transaction_at=transaction_at)
    service = plugin.PostgresCrmService(repo, evidence, clock=lambda: NOW, source_inputs=inputs)
    claim = service.claim_conversion(seller, oid, {
        "application_id": app, "contract_id": SERVICE, "finance_transaction_ref": payment,
        "sales_activity_ids": [a_id, b_id], "conversion_type": "renewal",
        "claimed_salesperson_id": ACTOR, "reason_code": "assisted",
    }, expected_version=1, idempotency_key="claim-a-b")
    cid = claim.data["id"]
    body = dict(decision="approve", approved_salesperson_id=ACTOR, reason_code="verified",
                causality_evidence_asset_id=ASSET)
    if selection != "implicit":
        body["qualifying_activity_ids"] = [b_id] if selection == "only_b" else [a_id, b_id]
    if selection == "both":
        body["qualifying_activity_ids"] = [b_id, a_id, b_id]
    expected = (b_id, a_id) if selection == "both" else (b_id,)
    # An unbound base service lacks the approved subset. Never infer it during flush.
    raw = CrmService(repo, evidence, clock=lambda: NOW, source_inputs=inputs)
    with pytest.raises(d.DependencyUnavailableError):
        raw.decide_conversion(checker, cid, body, expected_version=1, idempotency_key="no-selection")
    assert repo.snapshot().conversions[SEEDED, cid].decision_status == "proposed"
    lookups.clear()
    decision = service.decide_conversion(checker, cid, body, expected_version=1, idempotency_key="approve-b")
    assert decision.data["evidence_activity_ids"] == [a_id, b_id]
    query = "SELECT qualifying_activity_id::text,decision_status,version FROM crm.conversion WHERE id=%s"
    assert pg.admin(query, (cid,)) == [(b_id, "approved", 2)]
    reopened = PostgresRepository(pg.dsn()).for_tenant(SEEDED)
    service = plugin.PostgresCrmService(reopened, evidence, clock=lambda: NOW, source_inputs=inputs)
    assert reopened.snapshot().conversions[SEEDED, cid].qualifying_activity_ids == expected
    assert service.decide_conversion(checker, cid, body, expected_version=1, idempotency_key="approve-b").idempotency_replayed
    assert lookups == [cid]
    refund = uid()
    event = upstream(pg, make_envelope(
        event_type="finance.refund_confirmed", tenant_id=SEEDED, producer="M14", aggregate_type="refund",
        aggregate_id=refund, payload=dict(refund_id=refund, contract_id=SERVICE, original_payment_id=payment,
                                         allocation_snapshot_id=uid(), confirmed_at=iso(NOW))))
    consumer = M10EventConsumer(reopened, service)
    assert consumer.consume(event).result_code == "conversions_reversed:1"
    assert consumer.consume(event).status == "duplicate"
    assert pg.admin(query, (cid,)) == [(b_id, "reversed", 3)]
    assert reopened.snapshot().conversions[SEEDED, cid].qualifying_activity_ids == expected
    with pytest.raises(d.DependencyUnavailableError):
        def rewrite(state):
            record = state.conversions[SEEDED, cid]
            record.qualifying_activity_ids = (a_id,)
            record.version += 1
        reopened.atomic(rewrite)
    assert OutboxPublisher(reopened, LocalEventBus()).run_once("resend").processed == 3
    assert pg.admin(query, (cid,)) == [(b_id, "reversed", 3)]


@pytest.mark.parametrize("values", [(1, True, 1.0, 1), (1, 1.0, True, 1)])
def test_nested_json_type_changes_survive_reopen(pg, values):
    key = TENANT, uid()
    for value in values:
        repo = PostgresRepository(pg.dsn()).for_tenant(TENANT)
        repo.atomic(lambda state: state.consents.update({key: {"nested": [{"v": value}]}}))
        actual = PostgresRepository(pg.dsn()).for_tenant(TENANT).snapshot().consents[key]["nested"][0]["v"]
        assert type(actual) is type(value) and actual == value


@pytest.mark.parametrize("accepted", [False, True])
def test_interrupted_outbox_lease_reconciles_before_resend(pg, monkeypatch, accepted):
    class Bus(LocalEventBus):
        attempts = 0

        def publish(self, envelope):
            self.attempts += 1
            return super().publish(envelope)

    repo = pg.repo.for_tenant(SEEDED)
    event = make_envelope(tenant_id=SEEDED, producer="M01", event_type="customer.consent_changed",
                          aggregate_type="customer", aggregate_id=CUSTOMER,
                          payload=dict(customer_id=CUSTOMER, consent_id=uid(), purpose="marketing", granted=False))
    M10EventConsumer(repo, CrmService(repo, FakeEvidencePort())).consume(upstream(pg, event))
    bus = Bus()
    clock = datetime.now(timezone.utc) + timedelta(seconds=1)
    monkeypatch.setattr(worker_tasks, "utc_now", lambda: clock)
    first = OutboxPublisher(repo, bus)
    first._lease("interrupted", 1)
    (key, leased), = repo.snapshot().outbox.items()
    assert leased.status == "leased" and leased.lease_until > clock
    if accepted:
        assert bus.publish(leased.envelope()) == "accepted"
    pg.cluster.stop()
    pg.cluster.start()
    fresh = PostgresRepository(pg.dsn()).for_tenant(SEEDED)
    restarted = OutboxPublisher(fresh, bus)
    assert restarted.run_once("early").processed == 0
    assert fresh.snapshot().outbox[key] == leased
    clock = leased.lease_until
    results = race(lambda _: OutboxPublisher(fresh, bus).run_once("recovered"))
    assert sorted(r.processed for r in results) == [0, 1]
    with pytest.raises(d.ConflictError, match="lease was lost"):
        first._complete(*key, "interrupted")
    assert restarted.run_once("retry").processed == 0
    assert bus.attempts == 1 and bus.envelopes == {leased.event_id: leased.envelope()}
    published = fresh.snapshot().outbox[key]
    assert published.status == "published" and published.lease_owner is published.lease_until is None


def test_expired_lease_unknown_lookup_never_blindly_republishes(pg, monkeypatch):
    repo = pg.repo.for_tenant(SEEDED)
    state = repo.atomic(populated)
    (key, event), = state.outbox.items()
    clock = event.lease_until
    monkeypatch.setattr(worker_tasks, "utc_now", lambda: clock)
    bus = LocalEventBus()
    worker = OutboxPublisher(repo, bus)
    with monkeypatch.context() as settings:
        settings.setattr(bus, "lookup", lambda _: "unknown")
        assert worker.run_once("worker").retried == 1
    assert not bus.envelopes
    retry = repo.snapshot().outbox[key]
    assert retry.status == "retry" and retry.last_error_code == "publisher_unknown"
    assert worker.run_once("worker").processed == 0
    clock = retry.next_attempt_at
    assert worker.run_once("worker").processed == 1
    assert bus.envelopes == {key[1]: event.envelope()}
