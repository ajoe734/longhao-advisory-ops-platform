"""Hosted disposable PostgreSQL, the M03 proposal and the actual FastAPI routes."""
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from multiprocessing import get_context
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig, ROOT
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Principal
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION
from modules.kyc_suitability import domain, plugin
from modules.kyc_suitability.automation import LocalOcrAssistant, OcrAutomationService
from modules.kyc_suitability.ports import (
    FakeApplicationGateway, FakeCustomerGateway, FakeDocumentScanner, FakeExternalVerification, SignedApplication,
)
from modules.kyc_suitability.postgres_repository import PostgresRepository
from modules.kyc_suitability.repository import StoreState
from modules.matching.domain import Inputs, Profile
from modules.matching.synthetic import SyntheticMatchingInputs
from qa.test_ux_v4_matching import CompanyAuthorityFixture, MEMBER, METRICS, catalog
from workers.tasks.kyc_suitability.consumer import M03EventConsumer
from workers.tasks.kyc_suitability.tasks import DocumentScanWorker, DueDiligenceWorker, LocalEventBus, OutboxPublisher

TENANT, OTHER = str(SYNTHETIC_TENANT_ID), str(UUID(int=502))
CUSTOMER, APP, SIGNATURE = (str(UUID(int=i)) for i in (501, 503, 504))
STAFF = f"/api/v1/customers/{CUSTOMER}/portfolio-matching"
KYC = f"/api/v1/applications/{APP}/kyc-submissions"
NOW = datetime(2026, 12, 21, 8, 0, 0, 123456, tzinfo=timezone.utc)
UNTIL = NOW + timedelta(days=2)
REVIEWER = Principal(UUID(int=505), UUID(TENANT), "reviewer", frozenset({"suitability_reviewer", "kyc_reviewer"}))
MEMBER_ACTOR = Principal(UUID(int=506), UUID(TENANT), "member", frozenset({"member"}), actor_type="customer")


@pytest.fixture(scope="module")
def cluster():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("multi-connection PostgreSQL runs in the authorized hosted module job")
    bins = [p.parent for p in Path("/usr/lib/postgresql").glob("*/bin/initdb") if int(p.parents[1].name) >= 16]
    assert bins, "hosted M03 verification requires PostgreSQL 16+"
    pg = sorted(bins)[-1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    with TemporaryDirectory(prefix="m03-") as root:
        data = Path(root) / "data"
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8",
                        "--no-locale"], check=True, env=env, capture_output=True)
        ctl = [pg / "pg_ctl", "-D", data, "-w"]
        subprocess.run([*ctl, "start", "-l", Path(root) / "log", "-o", f"-h '' -k {root}"], check=True, env=env)
        try:
            dsn = make_conninfo(host=root, dbname="postgres", user="postgres")
            with psycopg.connect(dsn, autocommit=True) as db:
                assert db.info.server_version >= 160000
                for migration in sorted((ROOT / "database/migrations").glob("*.sql")):
                    db.execute(migration.read_text())
                db.execute((ROOT / "database/proposals/ux-v5/matching/persistence.sql").read_text())
                db.execute("CREATE ROLE fixture_m03 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m03")
                db.execute("CREATE ROLE wrong_module LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10")
                for tenant in (TENANT, OTHER):
                    db.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, tenant))
            yield dsn
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], check=True, env=env)


@pytest.fixture
def pg(cluster, capsys, request):
    name = "m03_" + uuid4().hex
    with psycopg.connect(cluster, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE postgres").format(sql.Identifier(name)))
    with psycopg.connect(cluster, dbname=name, autocommit=True) as db:
        yield SimpleNamespace(admin=db, dsn=make_conninfo(cluster, dbname=name, user="fixture_m03"))
        with capsys.disabled():
            print(f"\nM03 {request.node.name} PG {db.info.server_version} migrations + proposal / longhao_m03")


class FixturePorts:
    """Synthetic host declarations for this test only. No network, real KMS or identity provider."""

    is_fake = False
    principal = REVIEWER
    linked = CUSTOMER
    version = 1
    available = True

    def authenticate(self, request):
        return self.principal

    def customer_for(self, principal):
        return self.linked if principal == MEMBER_ACTOR else None

    def get_signed_application(self, tenant_id, application_id):
        assert (tenant_id, application_id) == (TENANT, APP)
        return SignedApplication(APP, CUSTOMER, SIGNATURE, NOW)

    def get_customer_version(self, tenant_id, customer_id):
        assert (tenant_id, customer_id) == (TENANT, CUSTOMER)
        return 1

    def read(self, tenant_id, customer_id):
        if not self.available or customer_id != CUSTOMER:
            return Inputs(False, None, None, None)
        listings, offers = catalog({"configuration": {"package_id": APP}}, NOW)
        profile = Profile("assessment", str(self.version), "suitable", UNTIL + timedelta(days=self.version - 1),
                          frozenset({"low", "moderate"}), frozenset(), frozenset(), frozenset({"RESEARCH_ACCESS"}))
        return Inputs(True, profile, listings[:2], offers[:2])

    def subscribed_portfolios(self, tenant_id, handoff_id):
        return frozenset({"model-a"})

    def seal(self, tenant, purpose, plaintext):
        # Only an association check, deliberately no cryptography in the fixture.
        return tenant + purpose, b"synthetic:" + plaintext

    def unseal(self, tenant, purpose, key_ref, ciphertext):
        assert key_ref == tenant + purpose and ciphertext.startswith(b"synthetic:")
        return ciphertext.removeprefix(b"synthetic:")


def _runtime(dsn):
    ports = FixturePorts()
    authority = CompanyAuthorityFixture()
    authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
    config = PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(config, authenticator=ports, company_approvals=authority, discover_modules=False)
    runtime.m03_host = plugin.M03Host(PostgresRepository(dsn, ports), ports, ports, ports, ports)
    return runtime, ports, authority


def _mount(dsn):
    runtime, ports, authority = _runtime(dsn)
    plugin.register(runtime)
    assert existing_world(runtime) is None and len(runtime.routers) == 2
    assert runtime.m03_matching.repository is runtime.m03_host.repository
    runtime.m03_matching.clock = lambda: NOW
    return runtime, ports, authority


def _post(client, path=STAFF + "/evaluations", key="original-1", version=1, body=None):
    return client.post(path, headers={"If-Match": f'"{version}"', "Idempotency-Key": key},
                       json=body or {"action": "evaluate"})


def _choose(client, ref="model-a"):
    return _post(client, MEMBER + "/selection", "selection-1", 2, {"action": "select", "portfolio_refs": [ref]})


def _snapshot(dsn, tenant=TENANT):
    return PostgresRepository(dsn, FixturePorts()).for_tenant(tenant).read(lambda state: state)


def _restart(dsn, replay):
    runtime, ports, _ = _mount(dsn)
    with TestClient(create_app(runtime)) as client:
        history = client.get(STAFF + "?evaluation_version=1")
        assert history.status_code == (200 if replay else 404)
        kyc = _post(client, KYC, "kyc-start", 1, {"form_version": "m03-kyc-form-v1", "customer_signature_id": SIGNATURE})
        assert kyc.status_code == 201, kyc.text
        evaluation = _post(client)
        assert evaluation.status_code == 200 and evaluation.json()["state"] == "eligible"
        ports.principal = MEMBER_ACTOR
        choice = _choose(client)
        assert choice.status_code == 200 and choice.json()["handoff_id"]
        for response in (evaluation, choice, kyc):
            assert response.headers["Idempotency-Replayed"] == str(replay).lower()
        if replay:
            assert history.json()["evaluation_version"] == 1 and history.json()["version"] == 3
            assert history.json()["evaluated_at"] == evaluation.json()["evaluated_at"]
            assert client.get(MEMBER).json() == choice.json()
        handoff = runtime.m03_matching.subscription_input(TENANT, CUSTOMER, choice.json()["handoff_id"])
        assert handoff["evaluation_version"] == 1
        assert handoff["portfolios"] == [{"portfolio_ref": "model-a", "listing_version": 1,
                                         "description_version": "desc-1", "offer_version": "fixed-v1"}]
        assert handoff["service_selections"][0]["quoted_price"]["amount"] == "1500.00"
        return kyc.json(), evaluation.json(), choice.json(), handoff


def test_restart_preserves_exact_receipts_and_historical_handoff(pg):
    # Shutdown the entire first interpreter before starting the second.
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as first:
        original = first.submit(_restart, pg.dsn, False).result(timeout=60)
    committed = _snapshot(pg.dsn)
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as second:
        assert second.submit(_restart, pg.dsn, True).result(timeout=60) == original
    assert _snapshot(pg.dsn) == committed
    assert len(committed.idempotency) == len(committed.submissions) == 1
    assert len(committed.audit_events) == 3 and len(committed.outbox) == 2
    workspace = committed.matching_workspaces[TENANT, CUSTOMER]
    assert len(workspace.receipts) == len(workspace.activity) == 2
    assert len(workspace.runs) == 1 and workspace.runs[0].decision.profile_valid_until == UNTIL
    runtime, ports, _ = _mount(pg.dsn)
    ports.version = 2
    handoff_id = original[-1]["handoff_id"]
    assert runtime.m03_matching.subscription_input(TENANT, CUSTOMER, handoff_id) is None
    runtime.m03_matching.refresh_tracked(tenant_id=TENANT)
    updated = _snapshot(pg.dsn).matching_workspaces[TENANT, CUSTOMER]
    assert [run.decision.profile_valid_until for run in updated.runs] == [UNTIL, UNTIL + timedelta(days=1)]
    assert updated.handoffs == workspace.handoffs and updated.pending_handoff is None
    assert updated.closed_handoffs[handoff_id] == frozenset({"model-a"})
    with TestClient(create_app(runtime)) as client:
        assert client.get(STAFF + "?evaluation_version=1").json()["profile_version"] == "1"
        assert client.get(STAFF).json()["profile_version"] == "2"
        assert _post(client).json() == original[1]
        ports.principal = MEMBER_ACTOR
        assert _choose(client).json() == original[2]
        assert runtime.m03_matching.subscription_input(TENANT, CUSTOMER, handoff_id) is None


def _compete(dsn, key, barrier):
    runtime, _, _ = _mount(dsn)
    with TestClient(create_app(runtime)) as client:
        barrier.wait(timeout=30)
        response = _post(client, key=key)
        return response.status_code, response.headers.get("Idempotency-Replayed"), response.json()


@pytest.mark.parametrize("same_key", [True, False])
def test_first_write_competition(pg, same_key):
    ctx = get_context("spawn")
    with ctx.Manager() as manager, ProcessPoolExecutor(2, mp_context=ctx) as pool:
        barrier = manager.Barrier(2)
        keys = ("compete-a", "compete-a" if same_key else "compete-b")
        futures = [pool.submit(_compete, pg.dsn, key, barrier) for key in keys]
        results = [f.result(timeout=60) for f in futures]
    if same_key:
        assert {result[:2] for result in results} == {(200, "false"), (200, "true")}
        assert results[0][-1] == results[1][-1]
    else:
        assert {result[:2] for result in results} == {(200, "false"), (412, None)}
    state = _snapshot(pg.dsn)
    workspace = state.matching_workspaces[TENANT, CUSTOMER]
    assert len(workspace.runs) == len(workspace.receipts) == len(workspace.activity) == 1
    assert len(state.audit_events) == len(state.outbox) == 1


@pytest.mark.parametrize("timing", ["before_insert", "commit"])
def test_rollback_after_audit_and_outbox(pg, timing):
    runtime, _, _ = _mount(pg.dsn)
    pg.admin.execute("""
        CREATE FUNCTION kyc.synthetic_fault() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'synthetic failure'; END $$;
    """)
    if timing == "commit":
        pg.admin.execute("""CREATE CONSTRAINT TRIGGER fault AFTER INSERT ON kyc.m03_state_revision
                            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION kyc.synthetic_fault()""")
    else:
        pg.admin.execute("""CREATE TRIGGER fault BEFORE INSERT ON kyc.m03_state_revision FOR EACH ROW
                            WHEN (NEW.collection = 'matching_workspaces') EXECUTE FUNCTION kyc.synthetic_fault()""")
    with TestClient(create_app(runtime)) as client:
        failure = _post(client)
        assert failure.status_code == 503 and "synthetic failure" not in failure.text
        assert _snapshot(pg.dsn) == StoreState()
        pg.admin.execute("DROP TRIGGER fault ON kyc.m03_state_revision")
        assert _post(client).headers["Idempotency-Replayed"] == "false"
        committed = _snapshot(pg.dsn)
        pg.admin.execute("ALTER TABLE kyc.m03_state_revision RENAME TO unavailable")
        assert _post(client).status_code == client.get(STAFF).status_code == 503
        pg.admin.execute("ALTER TABLE kyc.unavailable RENAME TO m03_state_revision")
        assert _post(client).headers["Idempotency-Replayed"] == "true"
        assert _snapshot(pg.dsn) == committed
