"""UX5-OPPORTUNITY-DEV-5. Run this file in a fresh pytest process at the candidate HEAD."""
from __future__ import annotations

import atexit
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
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
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import errors, sql
from psycopg.types.json import Jsonb
import pytest

# Remove this copy/apply block when the steward lands the three CRM files.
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
from workers.tasks.crm.tasks import LocalEventBus, OutboxPublisher

assert Path(plugin.__file__).is_relative_to(ROOT) and Path(codec.__file__).is_relative_to(ROOT)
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
        "policy_version original_decision refund_id"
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
    app, contract, entitlement, case, source, linked, generation = (uid() for _ in range(7))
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
                              "test-policy", {"decision": "approved"}, uid())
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
