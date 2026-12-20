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
from uuid import uuid4

import psycopg
from psycopg.conninfo import make_conninfo
import pytest

from modules.aml_cft import plugin
from modules.aml_cft.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, FilingReceipt, ForbiddenError,
    NotFoundError, StaleVersionError, SYSTEM_ACTOR_ID, ValidationError, utc_now,
)
from modules.aml_cft.ports import FakeApplicationAccess, FakeEvidenceStore, FakeScreeningProvider, OriginalPayment
from modules.aml_cft.postgres_repository import PostgresRepository
from modules.aml_cft.repository import AssetLocation, Scope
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

    def __init__(self, folder, crash=False):
        self.folder, self.crash = folder, crash

    def submit(self, intent, document):
        receipt = FilingReceipt(intent.tenant_id, intent.submission_id, intent.provider, intent.approval_sha256,
                                "proof-" + intent.submission_id, "accepted")
        with (self.folder / "calls").open("a") as log:
            log.write("submit\n")
        with (self.folder / intent.submission_id).open("x") as proof:
            json.dump(asdict(receipt), proof)
        if self.crash:
            os._exit(72)  # remote accepted, no response reached the service
        return receipt

    def lookup(self, tenant_id, submission_id):
        with (self.folder / "calls").open("a") as log:
            log.write("lookup\n")
        path = self.folder / submission_id
        return FilingReceipt(**json.loads(path.read_bytes())) if path.exists() else None


def _service(dsn, folder, crash=False):
    store = PostgresRepository(dsn, Archive(folder))
    evidence = FakeEvidenceStore()
    for asset in (HIT, NOTE):
        evidence.add(T, asset, restricted_preview=asset)
    applications = FakeApplicationAccess()
    applications.register(T, APP, CUSTOMER)
    return AmlCftService(store, FakeScreeningProvider(), evidence, applications,
                         filing_provider=Channel(folder, crash), environment="test")


@pytest.fixture
def pg(tmp_path):
    with _cluster() as uri, psycopg.connect(uri, autocommit=True) as db:
        assert db.info.server_version >= 160000
        for migration in sorted((DB / "migrations").glob("000[1-4]_*.sql")):
            db.execute(migration.read_text())
        db.execute((DB / "seeds/001_synthetic.sql").read_text())
        with db.transaction():
            for proposal in ("M04/001_aml_cft.sql", "M04/002_ux4_payment_referrals.sql", "ux-v5/aml/filing-lifecycle.sql"):
                db.execute((DB / "proposals" / proposal).read_text())
            db.execute("""
                GRANT SELECT,INSERT ON aml.case_screening_link,aml.case_evidence_link,aml.case_read_grant,
                  aml.filing_revision,aml.filing_evidence,aml.filing_decision,aml.filing_intent,aml.filing_receipt TO longhao_m04;
                GRANT SELECT,INSERT,UPDATE ON aml.declaration_receipt TO longhao_m04;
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


def _open(pg):
    service = pg.service()
    request = dict(application_id=APP, customer_id=CUSTOMER, kyc_submission_id=KYC, screening_policy_version="test-v1",
                   scope=["sanctions"], restricted_identity_asset_id=HIT, reason_code="test")
    created = service.start_aml_screening(OFFICER, request, idempotency_key="screen-01")
    worker = ScreeningDispatchWorker(pg.service().repository, FakeScreeningProvider())
    assert worker.run_once("test-worker", tenant_id=T).dispatched == 1
    assert pg.service().start_aml_screening(OFFICER, request, idempotency_key="screen-01").data == created.data
    now = utc_now()
    callback = dict(screening_id=created.data["id"], event_id=str(uuid4()), provider_ref="test", list_version="list-1",
                    screened_at=now.isoformat(), result="possible_match", restricted_result_asset_id=HIT,
                    result_sha256=sha256(HIT.encode()).hexdigest())
    service.receive_aml_screening(ADAPTER, callback, webhook_timestamp=str(int(now.timestamp())),
                                  webhook_nonce="n"*32, integration_key_id="synthetic", idempotency_key="callback-01")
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
    service = _service(dsn, folder, crash=mode == "crash")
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
