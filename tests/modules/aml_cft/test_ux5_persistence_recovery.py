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
