"""Hosted disposable PostgreSQL, numbered migrations and the actual FastAPI routes."""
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

from database.tools.verify_database import numbered_migrations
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
                for migration in numbered_migrations():
                    db.execute(migration.read_text())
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
    template = getattr(request, "param", "postgres")
    with psycopg.connect(cluster, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(cluster, dbname=name, autocommit=True) as db:
        yield SimpleNamespace(admin=db, dsn=make_conninfo(cluster, dbname=name, user="fixture_m03"))
        with capsys.disabled():
            table, = db.execute("SELECT to_regclass('kyc.m03_state_revision')").fetchone()
            print(f"\nM03 {request.node.name} PG {db.info.server_version} numbered migrations / longhao_m03 "
                  f"kyc.m03_state_revision={table}")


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


def _revisions(db):
    # A replay must not append even a byte-identical copy that _load would hide.
    return db.execute("SELECT tableoid, xmin, * FROM kyc.m03_state_revision ORDER BY ordinal").fetchall()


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
    rows = _revisions(pg.admin)
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as second:
        assert second.submit(_restart, pg.dsn, True).result(timeout=60) == original
    assert _snapshot(pg.dsn) == committed
    assert _revisions(pg.admin) == rows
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
    after_refresh = _revisions(pg.admin)
    assert after_refresh[:len(rows)] == rows
    assert pg.admin.execute("""
        SELECT revision FROM kyc.m03_state_revision WHERE collection='matching_workspaces' ORDER BY ordinal
    """).fetchall() == [(1,), (2,), (3,)]
    assert updated.runs[0] == workspace.runs[0] and updated.receipts == workspace.receipts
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
    assert _revisions(pg.admin) == after_refresh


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
    assert len(_revisions(pg.admin)) == 3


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
        assert _revisions(pg.admin) == []
        pg.admin.execute("DROP TRIGGER fault ON kyc.m03_state_revision")
        assert _post(client).headers["Idempotency-Replayed"] == "false"
        committed = _snapshot(pg.dsn)
        pg.admin.execute("ALTER TABLE kyc.m03_state_revision RENAME TO unavailable")
        assert _post(client).status_code == client.get(STAFF).status_code == 503
        pg.admin.execute("ALTER TABLE kyc.unavailable RENAME TO m03_state_revision")
        assert _post(client).headers["Idempotency-Replayed"] == "true"
        assert _snapshot(pg.dsn) == committed


def test_denied_replays_and_cross_tenant_routes(pg):
    runtime, ports, authority = _mount(pg.dsn)
    subject = TENANT, CUSTOMER
    with TestClient(create_app(runtime)) as client:
        first = _post(client)
        assert first.status_code == 200
        ports.principal = MEMBER_ACTOR
        chosen = _choose(client)
        assert chosen.status_code == 200
        committed = _snapshot(pg.dsn)
        assert _choose(client, "model-b").status_code == 409
        ports.linked = None
        assert _choose(client).status_code == 403
        ports.linked = str(UUID(int=555))
        assert _choose(client).status_code == 404
        ports.linked = CUSTOMER
        for principal in (MEMBER_ACTOR, replace(REVIEWER, enabled=False), replace(REVIEWER, actor_type="service"),
                          replace(REVIEWER, actor_type="other"), replace(REVIEWER, roles=frozenset({"sales"}))):
            ports.principal = principal
            assert _post(client).status_code == 403
            assert client.get(STAFF + "?evaluation_version=1").status_code == client.get(METRICS).status_code == 403
        ports.principal = REVIEWER
        assert _post(client, body={"action": "request_clarification"}).status_code == 409
        assert _post(client, key="late-version").status_code == 412
        ports.available = False
        assert _post(client).status_code == 404
        ports.available = True
        approval = authority.rows[MODEL_SIGNAL_SUBSCRIPTION]
        authority.rows.clear()
        assert _post(client).status_code == 403
        ports.principal = MEMBER_ACTOR
        assert _choose(client).status_code == client.get(MEMBER).status_code == 403
        assert runtime.m03_matching.subscription_input(*subject, chosen.json()["handoff_id"]) is None
        # Allow the same operations for B, with identical customer, actor and idempotency key.
        authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = replace(approval, tenant_id=UUID(OTHER))
        ports.principal = replace(REVIEWER, tenant_id=UUID(OTHER))
        assert client.get(STAFF + "?evaluation_version=1").status_code == 404
        assert client.get(METRICS).json()["evaluated_members"] == 0
        ports.version = 2
        other = _post(client)
        assert other.headers["Idempotency-Replayed"] == "false" and other.json()["profile_version"] == "2"
        assert _snapshot(pg.dsn) == committed
        assert set(_snapshot(pg.dsn, OTHER).matching_workspaces) == {(OTHER, CUSTOMER)}
        with pytest.raises(PlatformError, match="MATCHING_TENANT_MISMATCH"):
            runtime.m03_matching.refresh_tracked([subject], tenant_id=OTHER)
        assert _snapshot(pg.dsn) == committed


def test_database_scope_protection_and_host_guards(pg):
    runtime, ports, _ = _runtime(pg.dsn)
    host = runtime.m03_host
    for name, invalid in (("applications", FakeApplicationGateway()), ("customers", FakeCustomerGateway()),
                          ("matching_inputs", SyntheticMatchingInputs(None, None)), ("matching_inputs", None),
                          ("bindings", SimpleNamespace(customer_for=lambda _: CUSTOMER)),
                          ("customers", SimpleNamespace(is_fake=False))):
        runtime.m03_host = replace(host, **{name: invalid})
        with pytest.raises(RuntimeError):
            plugin.register(runtime)
        assert not runtime.routers and existing_world(runtime) is None
    runtime.m03_host = host
    runtime.authenticator = SimpleNamespace(authenticate=ports.authenticate)
    with pytest.raises(RuntimeError):
        plugin.register(runtime)
    for user in ("postgres", "wrong_module"):
        with pytest.raises(RuntimeError, match="PostgreSQL"):
            PostgresRepository(make_conninfo(pg.dsn, user=user), ports)
    store = host.repository.for_tenant(TENANT)
    with pytest.raises(domain.ValidationError):
        host.repository.for_tenant(None)
    envelope = json.loads((ROOT / "events/examples/application.customer_signed.v1.json").read_text())
    with pytest.raises(PlatformError):
        M03EventConsumer(store).consume(dict(envelope, tenant_id=OTHER))
    assert store.read(lambda state: state) == StoreState()
    assert M03EventConsumer(store).consume(envelope).status == "applied"
    with psycopg.connect(pg.dsn, autocommit=True) as db:
        assert db.execute("SELECT count(*) FROM kyc.m03_state_revision").fetchone() == (0,)
        db.execute("SELECT set_config('app.tenant_id', %s, false)", (TENANT,))
        assert db.execute("SELECT count(*) FROM kyc.m03_state_revision").fetchone() == (3,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("""INSERT INTO kyc.m03_state_revision
                          (tenant_id, collection, key_digest, revision, format_version, key_ref, ciphertext)
                          SELECT %s, collection, key_digest, revision, format_version, key_ref, ciphertext
                          FROM kyc.m03_state_revision""", (OTHER,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("UPDATE kyc.m03_state_revision SET revision=2")
    # Append a bad revision as the fixture DBA. Original evidence stays immutable.
    assert pg.admin.execute("""
        INSERT INTO kyc.m03_state_revision
            (tenant_id, collection, key_digest, revision, format_version, key_ref, ciphertext)
        SELECT tenant_id, collection, key_digest, revision+1, format_version, 'wrong-purpose', ciphertext
        FROM kyc.m03_state_revision WHERE collection='signed_applications'
        RETURNING revision
    """).fetchall() == [(2,)]
    with pytest.raises(PlatformError, match="INCONSISTENT"):
        store.read(lambda state: state)


def test_kyc_and_workers_use_same_tenant_store(pg):
    runtime, ports, _ = _mount(pg.dsn)
    store = runtime.m03_host.repository.for_tenant(TENANT)
    envelope = json.loads((ROOT / "events/examples/application.customer_signed.v1.json").read_text())
    assert M03EventConsumer(store).consume(envelope).status == "applied"
    assert M03EventConsumer(store).consume(envelope).status == "duplicate"
    with TestClient(create_app(runtime)) as client:
        ports.principal = MEMBER_ACTOR
        form = "m03-kyc-form-v1"
        created = _post(client, KYC, "start-kyc", 1, {"form_version": form, "customer_signature_id": SIGNATURE})
        assert created.status_code == 201
        submission = created.json()["id"]
        path = f"/api/v1/kyc-submissions/{submission}"
        upload = _post(client, path + "/document-uploads", "doc-upload", 1, {
            "document_type": "identity_front", "filename_extension": "pdf", "media_type": "application/pdf",
            "size_bytes": 1024, "sha256": "a" * 64,
        })
        assert upload.status_code == 201
        doc = upload.json()["asset_id"]
        assert DocumentScanWorker(store, FakeDocumentScanner()).run_once("scan").processed == 1
        submitted = _post(client, path + "/submit", "submit-kyc", 2, {
            "form_version": form, "document_ids": [doc], "declaration_consent_id": SIGNATURE, "answers": [
                {"question_id": "occupation", "answer_type": "text", "text_value": "合成答案"},
                {"question_id": "identity_basis", "answer_type": "choice", "choice_codes": ["national_id"]},
            ],
        })
        assert submitted.status_code == 202 and submitted.json()["state"] == "submitted"
        actor = domain.ActorContext(TENANT, str(REVIEWER.actor_id), REVIEWER.roles)
        assistant = LocalOcrAssistant()
        assistant.register(doc, {"occupation": "合成建議"})
        ocr = OcrAutomationService(store, assistant)
        run = ocr.extract(actor, submission, doc)
        review = ocr.record_review(actor, run.id, question_id="occupation", action="confirmed_customer_answer", note="合成")
        ports.principal = replace(REVIEWER, roles=REVIEWER.roles | {"suitability_authorizer"})
        decision = {"decision": "approve", "identity_verification_method": "manual_document_review",
                    "verification_evidence_ids": [doc], "reason_code": "ok", "next_review_due_at": domain.wire_time(UNTIL)}
        assert _post(client, path + "/decision", "decision-1", 3, decision).status_code == 200
        assessment = {
            "kyc_submission_id": submission, "questionnaire_version": "m03-suitability-questionnaire-v1",
            "rule_version": "m03-suitability-rule-v1", "service_codes": ["annual_advisory"],
            "answers": [{"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["low"]}],
            "decision": "not_suitable", "conditions": [], "reason_code": "test", "next_review_due_at": domain.wire_time(UNTIL),
        }
        assessments = f"/api/v1/applications/{APP}/suitability-assessments"
        assessed = _post(client, assessments, "assessment-1", 1, assessment)
        assert assessed.status_code == 201, assessed.text
        ports.principal = REVIEWER
        assert _post(client, assessments, "assessment-1", 1, assessment).status_code == 403
        assert client.get(assessments).json()["items"] == [assessed.json()]
        ports.principal = replace(REVIEWER, roles=frozenset({"sales"}))
        assert _post(client, path + "/decision", "decision-1", 3, decision).status_code == 403
        ports.principal = REVIEWER
        refresh = _post(client, f"/api/v1/customers/{CUSTOMER}/due-diligence-refreshes", "refresh-1", 1, {
            "trigger": "scheduled", "reason_code": "periodic_refresh", "due_at": domain.wire_time(UNTIL), "form_version": form,
        })
        assert refresh.status_code == 201
        assert DueDiligenceWorker(store, FakeExternalVerification()).run_once("verify").processed == 1
        assert _post(client).status_code == 200
    bus = LocalEventBus()
    publisher = OutboxPublisher(store, bus)
    assert publisher.run_once("publish").processed == len(bus.envelopes) > 0
    assert publisher.run_once("publish").processed == 0
    state = _snapshot(pg.dsn)
    assert all(vars(state).values())
    assert state.automation_runs[TENANT, run.id] == run and state.automation_reviews[TENANT, review.id] == review
    assert state.submissions[TENANT, submission].answers["occupation"]["value"] == "合成答案"
    assert state.documents[TENANT, doc].scan_status == "clean"
    assert all(case.status == "completed" for case in state.refresh_cases.values())
    assert all(event.status == "published" for event in state.outbox.values())
    assert _snapshot(pg.dsn, OTHER) == StoreState()
