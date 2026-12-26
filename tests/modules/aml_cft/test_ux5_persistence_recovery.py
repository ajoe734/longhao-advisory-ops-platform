"""DEV-9. Synthetic identities, synthetic immutable originals and disposable PG only."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import timedelta
from hashlib import sha256
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
from psycopg.conninfo import make_conninfo
import pytest

from modules.aml_cft import plugin
from modules.aml_cft.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, FilingReceipt, ForbiddenError,
    NotFoundError, StaleVersionError, SYSTEM_ACTOR_ID, ValidationError, utc_now,
)
from modules.aml_cft.ports import (
    FakeApplicationAccess,
    FakeEvidenceStore,
    FakeOriginalPayments,
    FakeScreeningProvider,
    OriginalPayment,
)
from modules.aml_cft.postgres_repository import PostgresRepository
from modules.aml_cft.repository import AssetLocation, InMemoryRepository, Scope
from modules.aml_cft.service import AmlCftService
from workers.tasks.aml_cft.consumer import AmlEventConsumer
from workers.tasks.aml_cft.tasks import LocalEventBus, OutboxPublisher, RetentionSweeper, ScreeningDispatchWorker

DB = Path(__file__).resolve().parents[3] / "database"
# From database/seeds/001_synthetic.sql
T = "a2d788c2-2287-5f87-a543-e0ad843ccea7"
OTHER = "b439fa49-31bd-5745-a6ae-1a867e5f1495"
APP = "407712d5-8af7-51bc-a226-b5f37c38887e"
CUSTOMER = "37c81365-3290-5667-8091-8e32df231885"
KYC = "e2e1a8b7-5dc5-5cdc-8664-aba3f4ebd99e"
POLICY = "141426a2-b610-51ae-b9c0-7743d8ade4f6"
# A second synthetic application that has never had a clearance (added by the ``either`` fixture).
NEW_APP = "70000000-0000-0000-0000-000000000001"
NEW_KYC = "70000000-0000-0000-0000-000000000002"
PAYMENT = "2d7c5072-4306-58e5-86ab-78610ff98178"
OFFICER = ActorContext(T, "20000000-0000-0000-0000-000000000001", frozenset({"aml_officer"}))
REVIEWER = ActorContext(T, "20000000-0000-0000-0000-000000000002", frozenset({"aml_supervisor"}))
ADAPTER = ActorContext(T, "efd0c7ca-c4ed-52b9-ab0c-93d497dc8043", frozenset({"aml_adapter"}), principal_type="service")
HIT = "60000000-0000-0000-0000-000000000001"
NOTE = "60000000-0000-0000-0000-000000000002"
CONTENT = "受限合成原稿\r\n" + "文" * 4100
REASON = "合成核決理由"
DRAFT = dict(action="draft", content=CONTENT, restricted_evidence_ids=[HIT])


def test_production_requires_explicit_postgres(monkeypatch):
    monkeypatch.delenv("LONGHAO_M04_DATABASE_URL", raising=False)
    runtime = SimpleNamespace(config=SimpleNamespace(environment="production", synthetic_providers=False))
    with pytest.raises(RuntimeError, match="LONGHAO_M04_DATABASE_URL"):
        plugin.register(runtime)


@contextmanager
def _cluster():
    # No external database URL is read. Hosted runners may have native PG instead of pgserver.
    with TemporaryDirectory(prefix="m04-") as root:
        try:
            import pgserver
        except ImportError:
            bins = sorted(Path("/usr/lib/postgresql").glob("*/bin/initdb"), reverse=True)
            if not bins or int(bins[0].parents[1].name) < 16 or os.geteuid() == 0:
                pytest.skip("disposable PG16+ or pgserver required")
            pg = bins[0].parent
            data = Path(root) / "data"
            subprocess.run([pg / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8"], check=True)
            ctl = [pg / "pg_ctl", "-D", data, "-w"]
            subprocess.run([*ctl, "-o", f"-h '' -k {root}", "-l", str(data / "log"), "start"], check=True)
            try:
                yield make_conninfo(host=root, user="postgres", dbname="postgres")
            finally:
                subprocess.run([*ctl, "-m", "fast", "stop"], check=True)
        else:
            with pgserver.get_server(str(Path(root) / "data"), cleanup_mode="delete") as server:
                yield server.get_uri()


class Archive:
    """File-backed synthetic object boundary, including independent proof fixtures."""
    is_fake = True

    def __init__(self, folder):
        self.folder = folder

    def put(self, tenant, asset_id, purpose, content):
        path = self.folder / f"{tenant}-{asset_id}"
        with path.open("xb") as file:
            file.write(content)
        return AssetLocation(path.name, "fixture-v1", "fixture-key-ref", POLICY)

    def get(self, tenant, asset_id, location):
        assert location.storage_key == f"{tenant}-{asset_id}"
        return (self.folder / location.storage_key).read_bytes()

    def qualification(self, tenant, decision):
        assert tenant == T and decision.reviewer_id == REVIEWER.actor_id
        return b"synthetic historical qualification"

    def receipt_original(self, receipt):
        raw = (self.folder / receipt.submission_id).read_bytes()
        assert json.loads(raw) == asdict(receipt)
        return raw

    def seal(self, tenant, action_id, detail):
        return self.put(tenant, action_id, "test", detail).storage_key.encode()

    def unseal(self, tenant, action_id, ciphertext):
        assert ciphertext.decode() == f"{tenant}-{action_id}"
        return (self.folder / ciphertext.decode()).read_bytes()


class Channel:
    is_fake = True
    name = "synthetic-offline"

    def __init__(self, folder, crash=None):
        self.folder, self.crash = folder, crash

    def submit(self, intent, document):
        if self.crash == "before":
            os._exit(71)  # committed intent, no bytes sent
        receipt = FilingReceipt(intent.tenant_id, intent.submission_id, intent.provider, intent.approval_sha256,
                                "proof-" + intent.submission_id, "accepted")
        with (self.folder / "calls").open("a") as log:
            log.write("submit\n")
        with (self.folder / intent.submission_id).open("x") as proof:
            json.dump(asdict(receipt), proof)
        if self.crash == "crash":
            os._exit(72)  # remote accepted, no response reached the service
        return receipt

    def lookup(self, tenant_id, submission_id):
        with (self.folder / "calls").open("a") as log:
            log.write("lookup\n")
        path = self.folder / submission_id
        return FilingReceipt(**json.loads(path.read_bytes())) if path.exists() else None


def _service(dsn, folder, crash=None, store=None, *, original_payments=None, clock=utc_now):
    store = store or PostgresRepository(dsn, Archive(folder))
    evidence = FakeEvidenceStore()
    for asset in (HIT, NOTE):
        evidence.add(T, asset, restricted_preview=asset)
    applications = FakeApplicationAccess()
    applications.register(T, APP, CUSTOMER)
    applications.register(T, NEW_APP, CUSTOMER)
    return AmlCftService(store, FakeScreeningProvider(), evidence, applications,
                         original_payments=original_payments,
                         filing_provider=Channel(folder, crash), clock=clock, environment="test")


@pytest.fixture
def pg(tmp_path):
    with _cluster() as uri, psycopg.connect(uri, autocommit=True) as db:
        assert db.info.server_version >= 160000
        for migration in sorted((DB / "migrations").glob("*.sql")):
            db.execute(migration.read_text())
        db.execute((DB / "seeds/001_synthetic.sql").read_text())
        with db.transaction():
            db.execute("""
                CREATE ROLE fixture_m04 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m04;
                CREATE ROLE fixture_other LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10
            """)
            for tenant, actor, kind in ((T, OFFICER.actor_id, "human"), (OTHER, OFFICER.actor_id, "human"),
                                        (T, REVIEWER.actor_id, "human"), (T, SYSTEM_ACTOR_ID, "service")):
                db.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                              VALUES (%s,%s,%s,%s,'synthetic')""", (tenant, actor, actor, kind))
            for asset in (HIT, NOTE):
                db.execute("""INSERT INTO core.object_asset(tenant_id,id,storage_key,object_version,sha256,byte_length,
                            media_type,classification,key_ref,retention_policy_id)
                            VALUES (%s,%s,%s,'v1',%s,36,'text/plain','restricted_aml','test',%s)""",
                           (T, asset, asset, sha256(asset.encode()).hexdigest(), POLICY))
        dsn = make_conninfo(uri, user="fixture_m04")
        yield SimpleNamespace(db=db, dsn=dsn, folder=tmp_path, service=lambda: _service(dsn, tmp_path))


def _screen(pg, result, age=0):
    service = pg.service()
    request = dict(application_id=APP, customer_id=CUSTOMER, kyc_submission_id=KYC, screening_policy_version="test-v1",
                   scope=["sanctions"], restricted_identity_asset_id=HIT, reason_code="test")
    created = service.start_aml_screening(OFFICER, request, idempotency_key="screen-01")
    worker = ScreeningDispatchWorker(pg.service().repository, FakeScreeningProvider())
    assert worker.run_once("test-worker", tenant_id=T).dispatched == 1
    assert pg.service().start_aml_screening(OFFICER, request, idempotency_key="screen-01").data == created.data
    now = utc_now()
    callback = dict(screening_id=created.data["id"], event_id=str(uuid4()), provider_ref="test", list_version="list-1",
                    screened_at=(now - timedelta(days=age)).isoformat(), result=result, restricted_result_asset_id=HIT,
                    result_sha256=sha256(HIT.encode()).hexdigest())
    service.receive_aml_screening(ADAPTER, callback, webhook_timestamp=str(int(now.timestamp())),
                                  webhook_nonce="n"*32, integration_key_id="synthetic", idempotency_key="callback-01")
    return created.data["id"]


def _open(pg):
    _screen(pg, "possible_match")
    case, = pg.service().list_aml_cases(OFFICER, state_filter="open").data["items"]
    assert case["version"] == 1 and case["restricted_evidence_ids"] == [HIT]
    return case["id"]


def _command(service, case, body, version, key, actor=OFFICER):
    return service.command_aml_filing(actor, case, body, expected_version=version, idempotency_key=key)


def _approve(pg, case):
    draft = _command(pg.service(), case, DRAFT, 1, "draft-01")
    body = dict(action="approve", revision=1, document_sha256=draft.data["document_sha256"], reason=REASON)
    approved = _command(pg.service(), case, body, 2, "approve-01", REVIEWER)
    return dict(action="submit", revision=1, approval_sha256=approved.data["approval_sha256"])


def test_persistent_chain(pg):
    case = _open(pg)
    body = _approve(pg, case)
    settled = _command(pg.service(), case, body, 3, "submit-01")
    assert settled.status == 200 and settled.data["version"] == 5
    assert _command(pg.service(), case, body, 3, "submit-01").data == settled.data
    assert _command(pg.service(), case, DRAFT, 1, "draft-01").data["state"] == "draft"
    with pytest.raises(StaleVersionError):
        _command(pg.service(), case, body, 3, "new-key-01")
    with pytest.raises(ForbiddenError):
        _command(pg.service(), case, body, 3, "submit-01", replace(OFFICER, roles=frozenset({"sales"})))
    assert (pg.folder / "calls").read_text() == "submit\n"
    pg.db.execute("""UPDATE core.idempotency_record SET redacted_response=jsonb_set(redacted_response,'{version}','2')
                     WHERE operation='command_aml_filing' AND response_status=202""")
    with pytest.raises(DependencyUnavailableError):
        _command(pg.service(), case, body, 3, "submit-01")
    assert (pg.folder / "calls").read_text() == "submit\n"


def _counts(pg, case):
    return pg.db.execute("""
        SELECT version,
          (SELECT count(*) FROM aml.filing_intent),
          (SELECT count(*) FROM aml.filing_receipt),
          (SELECT count(*) FROM core.idempotency_record WHERE operation IN ('command_aml_filing','record_aml_filing_receipt')),
          (SELECT count(*) FROM core.audit_event WHERE outcome='success' AND action LIKE '%%filing%%'
             AND action<>'m04.get_aml_filing' AND classification='restricted_aml'),
          (SELECT count(*) FROM core.outbox WHERE producer='M04' AND aggregate_id=c.id AND aggregate_version>1)
        FROM aml.case_file c WHERE id=%s
    """, (case,)).fetchone()


def _child(dsn, folder, case, mode, body, key, barrier):
    service = _service(dsn, folder, crash=mode)
    if barrier:
        barrier.wait(timeout=45)
    if mode == "draft":
        try:
            _command(service, case, body, 1, key)
        except StaleVersionError:
            os._exit(41)
        return
    result = _command(service, case, body, 3, key)
    assert result.idempotency_replayed and result.data["state"] == "accepted"
    row, = service.get_aml_filing(OFFICER, case).data["revisions"]
    assert row["document"]["content"] == CONTENT and row["decision"]["reason"] == REASON
    assert row["intent"]["submission_id"] == result.data["receipt"]["submission_id"]
    assert row["receipt"] == result.data["receipt"]


def _processes(pg, case, mode, bodies):
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(len(bodies)) if len(bodies) > 1 else None
    children = [ctx.Process(target=_child, args=(pg.dsn, pg.folder, case, mode, body, key, barrier))
                for body, key in bodies]
    try:
        for child in children:
            child.start()
        for child in children:
            child.join(75)
        return sorted(child.exitcode for child in children)
    finally:
        for child in children:
            if child.is_alive():
                child.kill()
                child.join()


def test_restart_before_remote_acceptance_never_submits_again(pg):
    case = _open(pg)
    body = _approve(pg, case)
    assert _processes(pg, case, "before", [(body, "submit-01")]) == [71]
    pending = _command(pg.service(), case, body, 3, "submit-01")
    assert pending.idempotency_replayed and pending.status == 202 and pending.data["receipt"] is None
    assert _counts(pg, case) == (4, 1, 0, 3, 3, 3)
    assert (pg.folder / "calls").read_text() == "lookup\n"


def test_restart_after_remote_acceptance_and_replay_after_ttl(pg):
    case = _open(pg)
    body = _approve(pg, case)
    submit = [(body, "submit-01")]
    assert _processes(pg, case, "crash", submit) == [72]
    assert _counts(pg, case) == (4, 1, 0, 3, 3, 3)
    pending, = pg.service().get_aml_filing(OFFICER, case).data["revisions"]
    assert pending["state"] == "pending" and not pending["receipt"]
    for actor, error in [(replace(OFFICER, tenant_id=OTHER), NotFoundError),
                         (replace(OFFICER, roles=frozenset({"sales"})), ForbiddenError)]:
        with pytest.raises(error):
            _command(pg.service(), case, body, 3, "submit-01", actor)
        with pytest.raises(error):
            pg.service().get_aml_filing(actor, case)
    with pytest.raises(ConflictError):
        _command(pg.service(), case, body, 4, "submit-01")
    assert (pg.folder / "calls").read_text().splitlines() == ["submit"]
    # Admin simulates ordinary receipt retention in this disposable cluster only.
    pg.db.execute("DELETE FROM core.idempotency_record WHERE response_status=202 AND operation='command_aml_filing'")
    assert _processes(pg, case, "recover", submit) == [0]
    assert _processes(pg, case, "read", submit) == [0]
    assert _counts(pg, case) == (5, 1, 1, 3, 4, 4)
    receipt = _command(pg.service(), case, body, 3, "submit-01")
    assert receipt.data["submission_id"] == pending["intent"]["submission_id"]
    correction = dict(DRAFT, action="correct", content="合成補正", correction_of=1)
    _command(pg.service(), case, correction, 5, "correct-01")
    old, new = pg.service().get_aml_filing(OFFICER, case).data["revisions"]
    assert new["document"]["original_receipt_id"] == old["receipt"]["receipt_id"]
    assert _command(pg.service(), case, body, 3, "submit-01").data == receipt.data
    assert (pg.folder / "calls").read_text().splitlines() == ["submit", "lookup"]
    assert pg.db.execute("SELECT count(*) FROM core.audit_event WHERE outcome='denied'").fetchone() == (5,)
    for table, columns in (("core.outbox", "payload,idempotency_key"), ("core.audit_event", "redacted_changes"),
                           ("core.idempotency_record", "redacted_response,idempotency_key"), ("core.job_lease", "checkpoint")):
        shared = str(pg.db.execute(f"SELECT {columns} FROM {table}").fetchall())
        assert all(value not in shared for value in ("受限合成", REASON, old["receipt"]["receipt_id"],
                                                     old["intent"]["submission_id"], "submit-01"))


@pytest.mark.parametrize("version", [4, 5])
def test_fault_at_commit_rolls_back_business_audit_idempotency_and_outbox(pg, version):
    case = _open(pg)
    body = _approve(pg, case)
    # The real driver reaches COMMIT after the final outbox insert. No mocked transaction.
    pg.db.execute(f"""
        CREATE FUNCTION public.fixture_fault() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'synthetic deferred failure'; END $$;
        CREATE CONSTRAINT TRIGGER fixture_commit_fault AFTER INSERT ON core.outbox
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.aggregate_version={version})
          EXECUTE FUNCTION public.fixture_fault()
    """)
    with pytest.raises(DependencyUnavailableError):
        _command(pg.service(), case, body, 3, "submit-01")
    calls = pg.folder / "calls"
    if version == 4:
        assert _counts(pg, case) == (3, 0, 0, 2, 2, 2) and not calls.exists()
    else:
        assert _counts(pg, case) == (4, 1, 0, 3, 3, 3) and calls.read_text() == "submit\n"
    pg.db.execute("DROP TRIGGER fixture_commit_fault ON core.outbox")
    result = _command(pg.service(), case, body, 3, "submit-01")
    assert result.status == 200 and _counts(pg, case) == (5, 1, 1, 4, 4, 4)
    assert calls.read_text().splitlines() == (["submit"] if version == 4 else ["submit", "lookup"])


def test_two_processes_compete_on_same_case_version(pg):
    case = _open(pg)
    commands = [(DRAFT, "writer-a"), (dict(DRAFT, content="合成第二份"), "writer-b")]
    assert _processes(pg, case, "draft", commands) == [0, 41]
    assert _counts(pg, case) == (2, 0, 0, 1, 1, 1)
    winner, = pg.service().get_aml_filing(OFFICER, case).data["revisions"]
    body, key = next(pair for pair in commands if pair[0]["content"] == winner["document"]["content"])
    assert _command(pg.service(), case, body, 1, key).idempotency_replayed
    with pytest.raises(ConflictError):
        _command(pg.service(), case, dict(body, content="changed"), 1, key)
    assert _counts(pg, case) == (2, 0, 0, 1, 1, 1)


def test_real_roles_native_plugin_and_missing_storage(pg, monkeypatch):
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from uuid import UUID

    case = _open(pg)
    body = _approve(pg, case)
    original = _command(pg.service(), case, body, 3, "submit-01")
    archive = Archive(pg.folder)
    with pytest.raises(RuntimeError):
        PostgresRepository(make_conninfo(pg.dsn, user="fixture_other"), archive)
    with pytest.raises(RuntimeError):
        PostgresRepository(pg.db.info.dsn, archive)  # never run with migration privileges
    with psycopg.connect(pg.dsn) as conn:
        for tenant, visible in ((T, 1), (OTHER, 0)):
            conn.execute("SELECT set_config('app.tenant_id',%s,true)", (tenant,))
            assert conn.execute("SELECT count(*) FROM aml.filing_receipt").fetchone() == (visible,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "INSERT INTO aml.case_read_grant(tenant_id,case_id,auditor_actor_id,granted_by,reason_code,expires_at) "
                "VALUES (%s,%s,%s,%s,'test',now()+interval '1 hour')", (T, case, OFFICER.actor_id, REVIEWER.actor_id))
    with psycopg.connect(make_conninfo(pg.dsn, user="fixture_other")) as conn:
        conn.execute("SELECT set_config('app.tenant_id',%s,true)", (T,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT * FROM aml.filing_intent")

    monkeypatch.setenv("LONGHAO_M04_DATABASE_URL", pg.dsn)
    issuer = SyntheticAuthenticator()
    actor = replace(issuer._principals["Bearer synthetic-aml-officer"], tenant_id=UUID(T), actor_id=UUID(OFFICER.actor_id))
    issuer._principals = {"test": actor, "sales": replace(actor, roles=frozenset({"sales"})),
                          "other": replace(actor, tenant_id=UUID(OTHER))}
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=False),
                                        authenticator=issuer, discover_modules=False)
    with pytest.raises(RuntimeError, match="archive"):
        plugin.register(runtime)
    service = pg.service()
    runtime.aml_adapters = plugin.AmlAdapters(archive, service.screening_provider, service.evidence,
                                             service.application_access, filing_provider=service.filing_provider)
    plugin.register(runtime)
    path = f"/api/v1/aml/cases/{case}/filing"
    with TestClient(create_app(runtime)) as client:
        for identity, status in (("test", 200), ("sales", 403), ("other", 404)):
            result = client.get(path, headers={"Authorization": identity})
            assert result.status_code == status and result.headers["cache-control"] == "no-store"
            assert (original.data["receipt"]["receipt_id"] in result.text) == (status == 200)
        asset = pg.db.execute("SELECT storage_key FROM core.object_asset JOIN aml.filing_revision "
                              "ON content_asset_id=id").fetchone()[0]
        (pg.folder / asset).write_bytes(b"substituted")
        assert client.get(path, headers={"Authorization": "test"}).status_code == 503
    pg.db.execute("REVOKE INSERT ON aml.filing_intent FROM longhao_m04")
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        plugin.register(runtime)


def test_other_state_and_worker_recovery(pg, monkeypatch):
    from workers.tasks.aml_cft import configured_workers

    case = _open(pg)
    service = pg.service()
    auditor = replace(OFFICER, roles=frozenset({"internal_auditor"}))
    with pytest.raises(ForbiddenError):
        service.get_aml_case(auditor, case)
    service.grant_case_read(REVIEWER, case, auditor.actor_id, reason_code="fixture", expires_at=utc_now()+timedelta(hours=1))
    action = dict(action="record_investigation", reason_code="test", restricted_note_asset_id=NOTE)
    service.add_aml_case_action(OFFICER, case, action, expected_version=1, idempotency_key="action-01")
    detail = pg.service().get_aml_case(auditor, case).data
    assert detail["actions"][0]["note_asset_id"] == NOTE
    assert detail["screenings"][0]["policy_version"] == "test-v1"
    assert set(detail["restricted_evidence_ids"]) == {HIT, NOTE}
    with pytest.raises(ForbiddenError):
        pg.service().get_aml_filing(auditor, case)
    draft = _command(service, case, dict(DRAFT, restricted_evidence_ids=[NOTE, HIT]), 2, "draft-02", replace(REVIEWER, roles=OFFICER.roles))
    with pytest.raises(ForbiddenError, match="independent review"):
        _command(pg.service(), case, dict(action="approve", revision=1, reason=REASON,
                                         document_sha256=draft.data["document_sha256"]), 3, "approve-02",
                 replace(OFFICER, roles=REVIEWER.roles))
    assert pg.service().get_aml_filing(REVIEWER, case).data["revisions"][0]["document"]["evidence"][0][0] == NOTE
    pg.db.execute("""INSERT INTO core.legal_hold(tenant_id,target_type,target_id,action,reason_code,actor_id,effective_at)
                     VALUES (%s,'aml.case_file',%s,'hold','fixture',%s,now())""", (T, case, REVIEWER.actor_id))
    assert RetentionSweeper(pg.service().repository).sweep(T).skipped_hold == 1
    with pytest.raises(DependencyUnavailableError):
        service.apply_legal_hold(REVIEWER, case, reason_code="unauthorized_local_hold")
    service.original_payments = SimpleNamespace(confirmed_payment=lambda tenant, payment: OriginalPayment(APP, CUSTOMER))
    finance = replace(OFFICER, roles=frozenset({"finance_operator"}))
    service.refer_third_party_payment(finance, {"original_payment_id": PAYMENT}, idempotency_key="payment-01")
    items = pg.service().list_aml_cases(OFFICER, reference=PAYMENT).data["items"]
    assert [item["id"] for item in items] == [case]
    assert pg.service().get_business_clearance(replace(REVIEWER, roles=frozenset({"company_acceptor"})),
                                                APP).data["decision"] == "pending"

    monkeypatch.setenv("LONGHAO_M04_DATABASE_URL", pg.dsn)
    bus = LocalEventBus()
    workers = configured_workers(T, Archive(pg.folder), FakeScreeningProvider(), bus, environment="test")
    with pytest.raises(ValidationError):
        workers.outbox.run_once("unscoped")
    assert workers.run_once("restart")[1].processed == 6
    assert OutboxPublisher(pg.service().repository, bus).run_once("again", tenant_id=T).processed == 0
    events = sorted((e for e in bus.envelopes.values() if e["event_type"] == "aml.case_changed"),
                    key=lambda e: e["sequence_no"])
    assert [e["sequence_no"] for e in events] == [1, 2, 3, 4]
    with pytest.raises(ForbiddenError):
        workers.consumer.consume(dict(events[0], tenant_id=OTHER))
    assert workers.consumer.consume(events[1]).status == "retry"
    for event in events[:2]:
        assert AmlEventConsumer(pg.service().repository, tenant_id=T).consume(event).status == "applied"
    assert workers.consumer.consume(events[1]).status == "duplicate"
    assert pg.db.execute("SELECT count(*) FROM core.inbox WHERE consumer='M04' AND status='applied'").fetchone() == (2,)
    assert pg.db.execute("SELECT status FROM core.outbox WHERE producer='M07'").fetchone() == ("pending",)


def test_declaration_has_its_own_cas_and_receipt(pg):
    consent = pg.db.execute("""
        INSERT INTO customer.consent(tenant_id,customer_id,purpose,notice_version,granted,recorded_at,evidence_asset_id,channel)
        VALUES (%s,%s,'fixture','v1',true,now(),%s,'test') RETURNING id
    """, (T, CUSTOMER, NOTE)).fetchone()[0]
    signature = pg.db.execute("SELECT id FROM contract.customer_signature WHERE application_id=%s", (APP,)).fetchone()[0]
    body = dict(form_version="fixture", declaration_consent_id=str(consent), customer_signature_id=str(signature),
                restricted_answer_asset_id=HIT, restricted_document_ids=[])
    first = pg.service().submit_aml_declaration(OFFICER, APP, body, expected_version=None, idempotency_key="declare-1")
    updated = dict(body, restricted_document_ids=[NOTE])
    second = pg.service().submit_aml_declaration(OFFICER, APP, updated, expected_version=1, idempotency_key="declare-2")
    assert second.data["version"] == 2 and second.data["id"] == first.data["id"]
    assert pg.service().submit_aml_declaration(OFFICER, APP, body, expected_version=None,
                                               idempotency_key="declare-1").data == first.data
    with pytest.raises(StaleVersionError):
        pg.service().submit_aml_declaration(OFFICER, APP, body, expected_version=1, idempotency_key="declare-3")

    # UX5-AML: the open case shows that latest filing. An audit grant for the case does not include it.
    either = SimpleNamespace(service=pg.service, provider=FakeScreeningProvider())
    hit = _start(either)
    _dispatch(either)
    _report(either, hit, "possible_match")
    case, = pg.service().list_aml_cases(OFFICER, view="new_match").data["items"]
    shown = pg.service().get_aml_case(OFFICER, case["id"]).data["customer_submission"]
    assert (shown["version"], shown["state"]) == (2, "received")
    assert [row["asset_id"] for row in shown["documents"]] == [HIT, NOTE]
    auditor = replace(OFFICER, roles=frozenset({"internal_auditor"}))
    pg.service().grant_case_read(REVIEWER, case["id"], auditor.actor_id, reason_code="fixture",
                                 expires_at=utc_now() + timedelta(hours=1))
    assert "customer_submission" not in pg.service().get_aml_case(auditor, case["id"]).data


# UC-17-D-E01 (G3): a provider timeout after a supervisor decision, on both stores.


@pytest.fixture(params=["memory", "postgres"])
def either(request, tmp_path):
    if request.param == "postgres":
        pg = request.getfixturevalue("pg")
        pg.db.execute("""INSERT INTO customer.application(tenant_id,id,customer_id,service_code,status,package_version_id,
                           service_selections,intent)
                         SELECT tenant_id,%s,customer_id,service_code,'draft',package_version_id,service_selections,intent
                         FROM customer.application WHERE id=%s""", (NEW_APP, APP))
        pg.db.execute("""INSERT INTO kyc.submission(tenant_id,id,application_id,customer_id,submission_version,status,submitted_at)
                         SELECT tenant_id,%s,%s,customer_id,1,'submitted',submitted_at
                         FROM kyc.submission WHERE id=%s""", (NEW_KYC, NEW_APP, KYC))
        return SimpleNamespace(
            service=pg.service,
            make_service=lambda *, original_payments=None, clock=utc_now: _service(
                pg.dsn, pg.folder, original_payments=original_payments, clock=clock,
            ),
            provider=FakeScreeningProvider(),
            audits=lambda screening: pg.db.execute(
                """SELECT action, redacted_changes->>'result', redacted_changes->>'reason_code'
                   FROM core.audit_event WHERE resource_id=%s AND action='m04.screening_provider_timeout'""",
                (screening,)).fetchall(),
        )
    store = InMemoryRepository()
    return SimpleNamespace(
        service=lambda: _service(None, tmp_path, store=store),
        make_service=lambda *, original_payments=None, clock=utc_now: _service(
            None, tmp_path, store=store, original_payments=original_payments, clock=clock,
        ),
        provider=FakeScreeningProvider(),
        audits=lambda screening: [
            (e.action, e.result, e.reason_code) for e in store.snapshot().audit_events
            if e.aggregate_id == screening and e.action == "m04.screening_provider_timeout"
        ],
    )


def _start(either, app=APP, kyc=KYC):
    request = dict(application_id=app, customer_id=CUSTOMER, kyc_submission_id=kyc, screening_policy_version="test-v1",
                   scope=["sanctions"], restricted_identity_asset_id=HIT, reason_code="test")
    return either.service().start_aml_screening(OFFICER, request, idempotency_key=str(uuid4())).data["id"]


def _report(either, screening, result):
    now = utc_now()
    either.service().receive_aml_screening(ADAPTER, dict(
        screening_id=screening, event_id=str(uuid4()), provider_ref="test", list_version="list-1",
        screened_at=(now - timedelta(minutes=1)).isoformat(), result=result, restricted_result_asset_id=HIT,
        result_sha256=sha256(HIT.encode()).hexdigest()), webhook_timestamp=str(int(now.timestamp())),
        webhook_nonce=uuid4().hex, integration_key_id="synthetic", idempotency_key=str(uuid4()))


def _dispatch(either, failure_mode=None):
    either.provider.failure_mode = failure_mode
    return ScreeningDispatchWorker(either.service().repository, either.provider).run_once("test-worker", tenant_id=T)


def _decide(either, decision):
    case, = either.service().list_aml_cases(OFFICER, state_filter="open").data["items"]
    either.service().decide_aml_case(REVIEWER, case["id"], dict(
        decision=decision, risk_level="high", reason_code="test", restricted_evidence_ids=[NOTE]),
        expected_version=case["version"], idempotency_key=str(uuid4()))


def _clearances(either, app=APP):
    """Every stored clearance in order, and the ids already announced to other modules."""
    store = either.service().repository
    rows = store.read(lambda state: [state.clearances[T, ref] for ref in state.clearance_by_application.get((T, app), [])],
                      scope=Scope(T, "clearance"))
    events = store.read(lambda state: sorted(e.aggregate_id for e in state.outbox.values()
                                             if e.event_type == "business_clearance.changed"
                                             and e.payload["application_id"] == app), scope=Scope(T, "outbox"))
    return rows, events


def _check(either, screening):
    screening, job = either.service().repository.read(lambda state: (
        state.screenings[T, screening], next(j for j in state.jobs.values() if j.payload["screening_id"] == screening),
    ), scope=Scope(T, "dispatch"))
    return (screening.state, screening.manual_required), (job.status, job.last_error_code)


def _settle(either, case, key=None, version=None):
    version = version or either.service().get_aml_case(REVIEWER, case).data["version"]
    return either.service().command_aml_filing(REVIEWER, case, dict(
        action="no_filing", reason=REASON, restricted_evidence_ids=[NOTE]),
        expected_version=version, idempotency_key=key or str(uuid4()))


def _act(either, case, action, **fields):
    version = either.service().get_aml_case(OFFICER, case).data["version"]
    return either.service().add_aml_case_action(OFFICER, case, dict(
        action=action, reason_code=action, restricted_note_asset_id=NOTE, **fields),
        expected_version=version, idempotency_key=str(uuid4())).data


def _denied(either):
    hit = _start(either)
    _dispatch(either)
    _report(either, hit, "possible_match")
    case, = either.service().list_aml_cases(OFFICER, state_filter="open").data["items"]
    _decide(either, "deny")
    return case["id"]


TIMED_OUT = ("error", True), ("dead_letter", "screening_provider_timeout")
TIMEOUT_AUDIT = [("m04.screening_provider_timeout", "manual_required", "screening_provider_timeout")]


def test_timeout_keeps_a_denial_until_a_new_decision(either):
    hit = _start(either)
    _dispatch(either)
    _report(either, hit, "possible_match")
    _decide(either, "deny")
    denied = _clearances(either)
    assert denied[0][-1].decision == "denied"

    for _ in range(2):  # a second timeout does not wear the denial down either
        checked = _start(either)
        assert _dispatch(either, "timeout").manual_required == 1
        assert _clearances(either)[0][-1].decision == "denied"
        assert _clearances(either) == denied
        assert _check(either, checked) == TIMED_OUT
        assert either.audits(checked) == TIMEOUT_AUDIT

    # Only a new review and decision releases it, and an approval is again open to timeouts.
    review = _start(either)
    _dispatch(either)
    _report(either, review, "edd_required")
    _decide(either, "approve")
    rows, events = _clearances(either)
    assert rows[:len(denied[0])] == denied[0] and rows[-1].decision == "approved"
    _start(either)
    _dispatch(either, "timeout")
    after, announced = _clearances(either)
    assert after[:-1] == rows and after[-1].decision == "pending" and len(announced) == len(events) + 1


@pytest.mark.parametrize(("app", "kyc", "prior"), [(APP, KYC, "approved"), (NEW_APP, NEW_KYC, None)])
def test_timeout_without_a_denial_still_asks_for_a_manual_check(either, app, kyc, prior):
    if prior:
        clear = _start(either)
        _dispatch(either)
        _report(either, clear, "clear")
    before, announced = _clearances(either, app)
    assert (before[-1].decision if before else None) == prior

    checked = _start(either, app, kyc)
    assert _dispatch(either, "timeout").manual_required == 1
    rows, events = _clearances(either, app)
    assert rows[:-1] == before
    assert (rows[-1].decision, rows[-1].safe_reason_code, rows[-1].version) == ("pending", "manual_required", len(before) + 1)
    assert events == sorted([*announced, rows[-1].id])
    assert _check(either, checked) == TIMED_OUT and either.audits(checked) == TIMEOUT_AUDIT


@pytest.mark.parametrize("decision", ["approve", "deny"])
def test_timeout_never_rewrites_a_check_that_was_already_answered(either, decision):
    # The callback overtakes the dispatch job, so the job times out on an answered check.
    answered = _start(either)
    _report(either, answered, "possible_match")
    _decide(either, decision)
    before = _clearances(either)
    assert _dispatch(either, "timeout").manual_required == 1
    assert _clearances(either) == before
    assert _check(either, answered) == (("possible_match", False), ("dead_letter", "screening_provider_timeout"))
    assert either.audits(answered) == []


def test_restriction_review_filing_and_closing_survive_restart(pg, monkeypatch):
    """UX5-AML: every step reads what the previous connection stored. No table was added for it."""
    from workers.tasks.aml_cft import tasks

    def act(case, action, **fields):
        version = pg.service().get_aml_case(OFFICER, case).data["version"]
        return pg.service().add_aml_case_action(OFFICER, case, dict(
            action=action, reason_code=action, restricted_note_asset_id=NOTE, **fields),
            expected_version=version, idempotency_key=str(uuid4())).data

    def decide(case, decision, **fields):
        version = pg.service().get_aml_case(REVIEWER, case).data["version"]
        return pg.service().decide_aml_case(REVIEWER, case, dict(
            decision=decision, risk_level="high", reason_code=decision, restricted_evidence_ids=[NOTE], **fields),
            expected_version=version, idempotency_key=str(uuid4())).data

    either = SimpleNamespace(service=pg.service, provider=FakeScreeningProvider())
    failed = _start(either)
    _dispatch(either, "timeout")
    row, = pg.service().list_aml_screenings(OFFICER).data["items"]
    assert (row["id"], row["state"], row["dispatch_state"]) == (failed, "error", "dead_letter")
    assert (row["kyc_submission_id"], row["restricted_identity_asset_id"], row["scope"]) == (KYC, HIT, ["sanctions"])

    hit = _start(either)
    _dispatch(either)
    _report(either, hit, "possible_match")
    assert pg.service().list_aml_screenings(OFFICER).data["items"] == []
    original, = [item["id"] for item in pg.service().list_aml_cases(OFFICER, view="new_match").data["items"]]
    act(original, "request_edd", requested_items=["source_of_funds"])
    act(original, "escalate", recommendation="restrict", restriction_scope=["payment_refund"])
    decide(original, "deny", restriction_scope=["payment_refund"], release_conditions=["合成解除條件"])
    denied, stored = pg.service().get_aml_case(OFFICER, original).data, _clearances(either)
    assert denied["neutral_status"] == {
        **{key: denied["neutral_status"][key] for key in ("version", "decided_at", "expires_at")},
        "decision": "denied", "delivery": "pending"}

    review = act(original, "open_related_review")["id"]
    act(review, "request_information", requested_items=["source_of_funds"])
    assert _clearances(either) == stored
    detail = pg.service().get_aml_case(REVIEWER, review).data
    assert (detail["triggers"], detail["original_decision"]["case_id"]) == (["related_review"], original)
    assert detail["original_decision"]["restriction_scope"] == ["payment_refund"]
    assert detail["original_decision"]["release_conditions"] == ["合成解除條件"]
    assert detail["actions"][0]["related_case_id"] == original
    assert detail["allowed_actions"] == ["decide_aml_case"]
    assert pg.service().get_aml_case(OFFICER, original).data == denied
    assert pg.db.execute("""SELECT count(*), max(sequence_no) FROM core.outbox
                            WHERE event_type='application.information_requested'""").fetchone()[0] == 2

    version = detail["version"]
    draft = _command(pg.service(), review, dict(DRAFT, restricted_evidence_ids=[NOTE]), version, "draft-review").data

    def filing_work(**view):
        return {row["case_id"]: (row["revision"], row["state"]) for row in pg.service().list_aml_filings(OFFICER, **view).data["items"]}

    waiting = filing_work(view="awaiting_decision")
    assert (waiting[review], waiting[original]) == ((1, "draft"), (None, "undecided"))
    ready = _command(pg.service(), review, dict(action="approve", revision=1, reason=REASON,
                     document_sha256=draft["document_sha256"]), version + 1, "approve-review", REVIEWER).data
    decide(review, "approve")
    due = utc_now() + timedelta(days=30)
    with pytest.raises(ConflictError, match="receipt"):
        act(review, "close_case", due_at=due.isoformat())
    assert ready["state"] == filing_work()[review][1] == "approved"

    # The other decided case never had a filing. A supervisor has to say so before it closes.
    with pytest.raises(ConflictError) as undecided:
        act(original, "close_case", due_at=due.isoformat())
    assert undecided.value.code == "filing_undecided"
    _settle(either, original)
    assert act(original, "close_case", due_at=due.isoformat())["state"] == "closed"
    clear = _start(either)
    _dispatch(either)
    _report(either, clear, "clear")
    assert _clearances(either)[0][-1].decision == "approved"

    worker = tasks.ReviewDueWorker(pg.service().repository)
    assert worker.run_once(tenant_id=T) == 0
    monkeypatch.setattr(tasks, "utc_now", lambda: due + timedelta(hours=1))
    assert worker.run_once(tenant_id=T) == 0  # The review decided after the original carries the date from now on.
    _settle(either, review)
    act(review, "close_case", due_at=due.isoformat())
    assert [worker.run_once(tenant_id=T) for _ in range(2)] == [1, 0]
    scheduled = pg.db.execute("""SELECT case_id FROM aml.case_action WHERE action_code='open_related_review'
                                 AND actor_id=%s""", (SYSTEM_ACTOR_ID,)).fetchone()[0]
    opened = pg.service().get_aml_case(REVIEWER, str(scheduled)).data
    assert opened["original_decision"]["case_id"] == review and opened["actions"][0]["reason_code"] == "scheduled_review"
    assert _clearances(either)[0][-1].decision == "approved"


@pytest.mark.parametrize("later", ["none", "not_closed", "closed_with_a_later_date", "decided_after_the_date"])
def test_review_date_follows_the_latest_supervisor_decision(either, monkeypatch, later):
    from workers.tasks.aml_cft import tasks

    first = _denied(either)
    _settle(either, first)
    due, next_due = (utc_now() + timedelta(days=days) for days in (30, 180))
    _act(either, first, "close_case", due_at=due.isoformat())

    def due_at(at):
        listed = [row["id"] for row in either.service().list_aml_cases(OFFICER, view="review_due", as_of=at).data["items"]]
        monkeypatch.setattr(tasks, "utc_now", lambda: at)
        return listed, tasks.ReviewDueWorker(either.service().repository).run_once(tenant_id=T)

    passed = due + timedelta(hours=1)
    assert due_at(due - timedelta(days=1)) == ([], 0)
    if later == "none":
        assert due_at(passed) == ([first], 1)
        assert due_at(passed)[1] == 0
        return
    second = _act(either, first, "open_related_review")["id"]
    if later == "decided_after_the_date":
        assert due_at(passed) == ([], 0)
        # Advance the command clock too. Keep a fresh repository on every PG read.
        original = either.service

        def after_due():
            service = original()
            service._clock = lambda: passed
            return service

        monkeypatch.setattr(either, "service", after_due)
    _decide(either, "approve")
    assert (_clearances(either)[0][-1].decided_at > due) == (later == "decided_after_the_date")
    if later == "closed_with_a_later_date":
        _settle(either, second)
        _act(either, second, "close_case", due_at=next_due.isoformat())
    before = _clearances(either)
    assert [due_at(passed) for _ in range(2)] == [([], 0)] * 2
    assert _clearances(either) == before and before[0][-1].decision == "approved"
    if later == "closed_with_a_later_date":
        assert due_at(next_due + timedelta(hours=1)) == ([second], 1)


def test_decision_not_to_file_is_read_back_and_binds_to_the_drafts_it_judged(either):
    case, due = _denied(either), (utc_now() + timedelta(days=30)).isoformat()

    def version():
        return either.service().get_aml_case(OFFICER, case).data["version"]

    def refused(code):
        with pytest.raises(ConflictError) as error:
            _act(either, case, "close_case", due_at=due)
        assert error.value.code == code

    def listed():
        # The PostgreSQL seed also holds an older decided case.
        return [(row["revision"], row["state"]) for row in either.service().list_aml_filings(OFFICER).data["items"]
                if row["case_id"] == case]

    refused("filing_undecided")
    assert listed() == [(None, "undecided")]
    with pytest.raises(ForbiddenError):
        either.service().command_aml_filing(OFFICER, case, dict(action="no_filing", reason=REASON, restricted_evidence_ids=[NOTE]),
                                            expected_version=version(), idempotency_key=str(uuid4()))
    asked = version()
    first = _settle(either, case, "no-filing-01", asked)
    assert first.data == dict(version=asked + 1, revision=None, state="no_filing", reviewer_id=REVIEWER.actor_id, reason=REASON,
                              decided_at=first.data["decided_at"], restricted_evidence_ids=[NOTE])
    replay = _settle(either, case, "no-filing-01", asked)
    assert replay.data == first.data and replay.idempotency_replayed and version() == asked + 1
    with pytest.raises(ConflictError) as reused:
        either.service().command_aml_filing(REVIEWER, case, dict(action="no_filing", reason="另一理由", restricted_evidence_ids=[NOTE]),
                                            expected_version=asked, idempotency_key="no-filing-01")
    assert reused.value.code == "idempotency_conflict"
    assert listed() == [(None, "no_filing")]
    assert "no_filing" not in str(either.service().get_aml_case(OFFICER, case).data)
    assert "decide_aml_case" not in either.service().get_aml_case(REVIEWER, case).data["allowed_actions"]

    # A new draft reopens the question. The earlier decision stays on record and still replays.
    _command(either.service(), case, DRAFT, version(), "draft-after")
    refused("filing_unresolved")
    handler = replace(OFFICER, roles=OFFICER.roles | REVIEWER.roles)
    with pytest.raises(ForbiddenError) as self_review:
        _command(either.service(), case, dict(action="no_filing", reason=REASON, restricted_evidence_ids=[NOTE]),
                 version(), str(uuid4()), handler)
    assert self_review.value.code == "maker_checker_violation"
    sales = replace(OFFICER, roles=frozenset({"sales"}))
    with pytest.raises(ForbiddenError) as denied:
        either.service().get_aml_filing(sales, case)
    assert REASON not in str(denied.value) and "no_filing" not in str(denied.value)
    assert listed() == [(1, "draft")]
    assert _settle(either, case, "no-filing-01", asked).data == first.data
    second = _settle(either, case)
    assert second.data["revision"] == 1 and listed() == [(1, "no_filing")]
    history = either.service().get_aml_filing(REVIEWER, case).data
    assert history["no_filing_decisions"] == [first.data, second.data] and history["revisions"][0]["state"] == "draft"
    assert _act(either, case, "close_case", due_at=due)["state"] == "closed"
    assert either.service().get_aml_filing(OFFICER, case).data["no_filing_decisions"] == [first.data, second.data]


def test_refund_payment_eligibility_persists_across_two_reads_and_restart(either):
    """Fresh repository/service per read proves persistence across restart on both memory and PG16."""
    other_payment = "70000000-0000-0000-0000-000000000009"
    payments = FakeOriginalPayments()
    payments.register(T, PAYMENT, APP, CUSTOMER)
    payments.register(T, other_payment, NEW_APP, CUSTOMER)

    finance_op = replace(OFFICER, roles=frozenset({"finance_operator"}))
    finance_checker = replace(OFFICER, roles=frozenset({"finance_checker"}))
    refund_svc = ActorContext(
        T, "20000000-0000-0000-0000-000000000099", frozenset({"refund_service"}), principal_type="service",
    )

    def fresh(*, pay=payments, clock=utc_now):
        return either.make_service(original_payments=pay, clock=clock)

    class NormalizingPayments:
        is_fake = True

        def __init__(self, inner):
            self._inner = inner

        def confirmed_payment(self, tenant_id, payment_id):
            return self._inner.confirmed_payment(str(UUID(tenant_id)), str(UUID(payment_id)))

    def assert_clean(result, case_id):
        text = json.dumps(result.to_dict(), ensure_ascii=False)
        for token in (case_id, REASON, CONTENT[:12], "payment_refund", "合成解除條件", "no_filing", "reason_code"):
            assert token not in text
        assert result.policy_status == "TBD"

    # Unlinked payment (same customer, other service) is eligible.
    unrelated = fresh().refund_payment_eligibility(finance_checker, other_payment)
    assert (unrelated.linkage, unrelated.status, unrelated.eligible) == ("unlinked", "not_linked", True)
    for alt_tenant in (UUID(T).hex, T.upper()):
        alt_unlinked = fresh(pay=NormalizingPayments(payments)).refund_payment_eligibility(
            replace(finance_checker, tenant_id=alt_tenant),
            other_payment,
        )
        assert (alt_unlinked.linkage, alt_unlinked.status, alt_unlinked.eligible) == ("unlinked", "not_linked", True)
        assert alt_unlinked.tenant_id == T

    # Refer PAYMENT -> fresh read returns pending / ineligible (including equivalent UUID strings).
    fresh().refer_third_party_payment(finance_op, {"original_payment_id": PAYMENT}, idempotency_key="ref-pay-01")
    case_id = fresh().list_aml_cases(OFFICER, reference=PAYMENT).data["items"][0]["id"]
    pending = fresh().refund_payment_eligibility(finance_checker, PAYMENT)
    assert (pending.linkage, pending.status, pending.eligible) == ("linked", "pending", False)
    assert_clean(pending, case_id)
    for alt_tenant in (UUID(T).hex, T.upper()):
        for pay_adapter in (payments, NormalizingPayments(payments)):
            alt_pending = fresh(pay=pay_adapter).refund_payment_eligibility(
                replace(finance_checker, tenant_id=alt_tenant),
                UUID(PAYMENT).hex,
            )
            assert (alt_pending.linkage, alt_pending.status, alt_pending.eligible) == ("linked", "pending", False)
            assert alt_pending.tenant_id == T
            assert alt_pending.original_payment_id == PAYMENT
            assert_clean(alt_pending, case_id)

    # Deny with restriction details + filing draft/no_filing -> fresh read stays denied and neutral.
    v = fresh().get_aml_case(REVIEWER, case_id).data["version"]
    fresh().decide_aml_case(
        REVIEWER, case_id,
        dict(decision="deny", risk_level="high", reason_code="deny_code", restricted_evidence_ids=[NOTE],
             restriction_scope=["payment_refund"], release_conditions=["合成解除條件"]),
        expected_version=v, idempotency_key="deny-pay-01",
    )
    v = fresh().get_aml_case(OFFICER, case_id).data["version"]
    _command(fresh(), case_id, dict(DRAFT, restricted_evidence_ids=[NOTE]), v, "draft-pay-01")
    _settle(either, case_id, "nofiling-pay-01", v + 1)
    denied = fresh().refund_payment_eligibility(finance_checker, PAYMENT)
    assert (denied.linkage, denied.status, denied.eligible) == ("linked", "denied", False)
    assert_clean(denied, case_id)
    alt_denied = fresh(pay=NormalizingPayments(payments)).refund_payment_eligibility(
        replace(finance_checker, tenant_id=UUID(T).hex),
        PAYMENT,
    )
    assert (alt_denied.linkage, alt_denied.status, alt_denied.eligible) == ("linked", "denied", False)
    assert alt_denied.tenant_id == T
    assert_clean(alt_denied, case_id)

    # Open related review and approve -> two reads across restarts agree.
    review_id = _act(either, case_id, "open_related_review")["id"]
    rv = fresh().get_aml_case(REVIEWER, review_id).data["version"]
    fresh().decide_aml_case(
        REVIEWER, review_id,
        dict(decision="approve", risk_level="low", reason_code="clear_code", restricted_evidence_ids=[NOTE]),
        expected_version=rv, idempotency_key="approve-pay-01",
    )
    read1 = fresh().refund_payment_eligibility(finance_checker, PAYMENT)
    assert (read1.linkage, read1.status, read1.eligible, read1.version_changed) == ("linked", "approved", True, False)
    assert read1.clearance_id is not None and read1.clearance_version is not None and read1.expires_at is not None
    read2 = fresh().refund_payment_eligibility(
        refund_svc, PAYMENT,
        expected_clearance_version=read1.clearance_version,
        expected_clearance_id=read1.clearance_id,
    )
    assert (read2.linkage, read2.status, read2.eligible, read2.version_changed) == ("linked", "approved", True, False)
    assert read2.clearance_id == read1.clearance_id and read2.clearance_version == read1.clearance_version
    alt_approved = fresh(pay=NormalizingPayments(payments)).refund_payment_eligibility(
        replace(refund_svc, tenant_id=UUID(T).hex),
        UUID(PAYMENT).hex,
        expected_clearance_version=read1.clearance_version,
        expected_clearance_id=UUID(read1.clearance_id).hex,
    )
    assert (alt_approved.linkage, alt_approved.status, alt_approved.eligible, alt_approved.version_changed) == (
        "linked", "approved", True, False,
    )
    assert alt_approved.tenant_id == T
    assert alt_approved.original_payment_id == PAYMENT

    # In-flight clock advance before expiry stays approved with post-read checked_at; crossing rejects immediately.
    class AdvancingPayments:
        is_fake = True

        def __init__(self, inner, clock_box, advance_to):
            self._inner = inner
            self._clock_box = clock_box
            self._advance_to = advance_to

        def confirmed_payment(self, tenant_id, payment_id):
            self._clock_box[0] = self._advance_to
            return self._inner.confirmed_payment(tenant_id, payment_id)

    before_expiry = read1.expires_at - timedelta(seconds=1)
    clock_box = [read1.expires_at - timedelta(seconds=2)]
    still_valid = fresh(
        pay=AdvancingPayments(payments, clock_box, before_expiry),
        clock=lambda: clock_box[0],
    ).refund_payment_eligibility(
        refund_svc, PAYMENT,
        expected_clearance_version=read1.clearance_version,
        expected_clearance_id=read1.clearance_id,
    )
    assert (still_valid.linkage, still_valid.status, still_valid.eligible, still_valid.version_changed) == (
        "linked", "approved", True, False,
    )
    assert still_valid.checked_at == before_expiry

    clock_box[0] = read1.expires_at - timedelta(seconds=1)
    crossed_expiry = fresh(
        pay=AdvancingPayments(payments, clock_box, read1.expires_at),
        clock=lambda: clock_box[0],
    ).refund_payment_eligibility(
        refund_svc, PAYMENT,
        expected_clearance_version=read1.clearance_version,
        expected_clearance_id=read1.clearance_id,
    )
    assert (crossed_expiry.linkage, crossed_expiry.status, crossed_expiry.eligible, crossed_expiry.version_changed) == (
        "linked", "expired", False, False,
    )
    assert crossed_expiry.checked_at == read1.expires_at

    # Expiry check at boundary after restart.
    expired = fresh(clock=lambda: read1.expires_at).refund_payment_eligibility(
        refund_svc, PAYMENT,
        expected_clearance_version=read1.clearance_version,
    )
    assert (expired.linkage, expired.status, expired.eligible) == ("linked", "expired", False)

    # Version changed after a newer clear screening.
    clear = _start(either)
    _dispatch(either)
    _report(either, clear, "clear")
    stale = fresh().refund_payment_eligibility(
        refund_svc, PAYMENT,
        expected_clearance_version=read1.clearance_version,
    )
    assert (stale.linkage, stale.status, stale.eligible, stale.version_changed) == (
        "linked", "version_changed", False, True,
    )
    assert stale.clearance_version == read1.clearance_version + 1
    current = fresh().refund_payment_eligibility(
        refund_svc, PAYMENT,
        expected_clearance_version=stale.clearance_version,
        expected_clearance_id=stale.clearance_id,
    )
    assert (current.linkage, current.status, current.eligible, current.version_changed) == (
        "linked", "approved", True, False,
    )

    # Revoked after approval -> fresh read returns denied and eligible=False.
    rev_id = _act(either, review_id, "open_related_review")["id"]
    rev_v = fresh().get_aml_case(REVIEWER, rev_id).data["version"]
    fresh().decide_aml_case(
        REVIEWER, rev_id,
        dict(decision="deny", risk_level="high", reason_code="revoke_code", restricted_evidence_ids=[NOTE]),
        expected_version=rev_v, idempotency_key="revoke-pay-01",
    )
    revoked = fresh().refund_payment_eligibility(
        refund_svc, PAYMENT,
        expected_clearance_version=current.clearance_version,
    )
    assert (revoked.linkage, revoked.status, revoked.eligible, revoked.version_changed) == (
        "linked", "denied", False, True,
    )
    assert_clean(revoked, rev_id)

    # Same customer's other service remains unaffected.
    still_ok = fresh().refund_payment_eligibility(finance_checker, other_payment)
    assert (still_ok.linkage, still_ok.status, still_ok.eligible) == ("unlinked", "not_linked", True)

    # Wrong tenant and lookup failures fail closed as indeterminate.
    wrong = fresh().refund_payment_eligibility(replace(finance_checker, tenant_id=OTHER), PAYMENT)
    assert (wrong.linkage, wrong.status, wrong.eligible) == ("indeterminate", "indeterminate", False)
    wrong_hex = fresh(pay=NormalizingPayments(payments)).refund_payment_eligibility(
        replace(finance_checker, tenant_id=UUID(OTHER).hex),
        PAYMENT,
    )
    assert (wrong_hex.linkage, wrong_hex.status, wrong_hex.eligible) == ("indeterminate", "indeterminate", False)
    assert wrong_hex.tenant_id == OTHER
    missing_port = fresh(pay=None).refund_payment_eligibility(finance_checker, PAYMENT)
    assert (missing_port.linkage, missing_port.status, missing_port.eligible) == ("indeterminate", "indeterminate", False)
    payments.failure_mode = "unavailable"
    failed = fresh().refund_payment_eligibility(refund_svc, PAYMENT)
    assert (failed.linkage, failed.status, failed.eligible) == ("indeterminate", "indeterminate", False)
    payments.failure_mode = None

    # Unauthorized roles rejected.
    for bad in (
        replace(OFFICER, roles=frozenset({"sales"})),
        replace(OFFICER, roles=frozenset({"refund_service"})),
        replace(refund_svc, roles=frozenset({"finance_checker"})),
    ):
        with pytest.raises(ForbiddenError):
            fresh().refund_payment_eligibility(bad, PAYMENT)


def test_refund_payment_eligibility_pg_rls_readonly_and_storage_fault(pg):
    """PG16 RLS isolation, zero side effects, archive independence and read-fault fail-closed."""
    payments = FakeOriginalPayments()
    payments.register(T, PAYMENT, APP, CUSTOMER)
    finance_op = replace(OFFICER, roles=frozenset({"finance_operator"}))
    finance_checker = replace(OFFICER, roles=frozenset({"finance_checker"}))
    service = _service(pg.dsn, pg.folder, original_payments=payments)
    service.refer_third_party_payment(finance_op, {"original_payment_id": PAYMENT}, idempotency_key="rls-ref-01")
    case_id = service.list_aml_cases(OFFICER, reference=PAYMENT).data["items"][0]["id"]
    cv = service.get_aml_case(REVIEWER, case_id).data["version"]
    service.decide_aml_case(
        REVIEWER, case_id,
        dict(decision="deny", risk_level="high", reason_code="deny_rls", restricted_evidence_ids=[NOTE]),
        expected_version=cv, idempotency_key="rls-deny-01",
    )

    # RLS isolates referral and clearance rows by app.tenant_id under longhao_m04.
    with psycopg.connect(pg.dsn) as conn:
        for tenant, expected in ((T, 1), (OTHER, 0)):
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
            assert conn.execute("SELECT count(*) FROM aml.case_payment_referral").fetchone() == (expected,)
            assert conn.execute("SELECT count(*) FROM aml.business_clearance").fetchone()[0] >= expected
            if tenant == OTHER:
                assert conn.execute("SELECT count(*) FROM aml.business_clearance").fetchone() == (0,)

    def table_counts():
        return pg.db.execute("""
            SELECT
              (SELECT count(*) FROM core.audit_event),
              (SELECT count(*) FROM core.outbox),
              (SELECT count(*) FROM aml.business_clearance),
              (SELECT count(*) FROM aml.case_file)
        """).fetchone()

    before = table_counts()
    fresh = _service(pg.dsn, pg.folder, original_payments=payments)
    res = fresh.refund_payment_eligibility(finance_checker, PAYMENT)
    assert (res.linkage, res.status, res.eligible) == ("linked", "denied", False)
    assert table_counts() == before

    # Corrupting the sealed restricted case_action blob breaks get_aml_case, not refund_payment_eligibility.
    action_id = pg.db.execute("SELECT id FROM aml.case_action WHERE case_id=%s", (case_id,)).fetchone()[0]
    (pg.folder / f"{T}-{action_id}").write_bytes(b"corrupted-restricted-blob")
    with pytest.raises(DependencyUnavailableError):
        _service(pg.dsn, pg.folder, original_payments=payments).get_aml_case(OFFICER, case_id)
    still_neutral = _service(pg.dsn, pg.folder, original_payments=payments).refund_payment_eligibility(
        finance_checker, PAYMENT,
    )
    assert (still_neutral.linkage, still_neutral.status, still_neutral.eligible) == ("linked", "denied", False)

    # DB read fault after repo init fails closed as indeterminate without leaking DSN/SQL details.
    fault_service = _service(pg.dsn, pg.folder, original_payments=payments)
    pg.db.execute("REVOKE SELECT ON aml.case_payment_referral FROM longhao_m04")
    fault_res = fault_service.refund_payment_eligibility(finance_checker, PAYMENT)
    assert (fault_res.linkage, fault_res.status, fault_res.eligible) == ("indeterminate", "indeterminate", False)
    rendered = json.dumps(fault_res.to_dict(), ensure_ascii=False)
    for secret in ("postgresql://", "SELECT", "case_payment_referral", "permission denied"):
        assert secret not in rendered
