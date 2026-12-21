"""Real migrations + proposals in a disposable Unix socket cluster. No environment DSNs."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import multiprocessing
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from conftest import (
    CUSTOMER_ACTOR_A, NOW, OPERATOR, PACKAGE, PROOF_A, PROOF_B, SUPERVISOR, TENANT,
    application_body, create_customer, customer_context,
)
from modules.customer_identity_application.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, ForbiddenError, NotFoundError,
    StaleVersionError, ValidationError, canonical_hash,
)
from modules.customer_identity_application.ports import (
    FakeCustomerSources, FakeEvidenceStore, FakeIdentityProvider, VerifiedIdentity,
)
from modules.customer_identity_application.postgres_repository import PostgresRepository
from modules.customer_identity_application.repository import Scope
from modules.customer_identity_application.service import CustomerIdentityApplicationService
from test_contract_worker_http import incoming
from workers.tasks.customer_identity_application.consumer import M01EventConsumer
from workers.tasks.customer_identity_application.tasks import (
    LegendFlowCorrectionWorker, LocalEventBus, LocalLegendFlowCorrectionAdapter, OutboxPublisher,
)

DB = Path(__file__).resolve().parents[3] / "database"
OTHER = "10000000-0000-0000-0000-000000000002"
ADAPTER = ActorContext(TENANT, "20000000-0000-0000-0000-000000000005",
                       frozenset({"legendflow_adapter"}), principal_type="service")
WORKER = Scope.of(ADAPTER)
RID = "60000000-0000-0000-0000-000000000001"


@contextmanager
def _cluster():
    # Same isolated fixture modes as M04 test_ux5_persistence_recovery.
    with TemporaryDirectory(prefix="m01-") as root:
        try:
            import pgserver
        except ImportError:
            bins = [p.parent for p in Path("/usr/lib/postgresql").glob("*/bin/initdb")
                    if int(p.parents[1].name) >= 16]
            if not bins or os.geteuid() == 0:
                pytest.skip("requires disposable PG16+ or pgserver")
            pg = sorted(bins)[-1]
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


@pytest.fixture(scope="module")
def cluster():
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            for migration in sorted((DB / "migrations").glob("*.sql")):
                db.execute(migration.read_text())
            db.execute((DB / "seeds/001_synthetic.sql").read_text())
            db.execute((DB / "proposals/M01/001_customer_identity_application.sql").read_text())
            db.execute((DB / "proposals/ux-v5/profile/customer-identity-persistence.sql").read_text())
            db.execute("CREATE ROLE fixture_m01 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m01")
            db.execute("CREATE ROLE wrong_module LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10")
            for tenant in (TENANT, OTHER):
                db.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, tenant))
                for actor in (ADAPTER.actor_id, OPERATOR, SUPERVISOR, CUSTOMER_ACTOR_A):
                    db.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                                  VALUES (%s,%s,%s,%s,'synthetic')""",
                               (tenant, actor, actor, "service" if actor == ADAPTER.actor_id else "human"))
                policy = db.execute("""INSERT INTO core.retention_policy(tenant_id,policy_code,policy_version,trigger_event)
                                       VALUES (%s,'synthetic',1,'fixture') RETURNING id""", (tenant,)).fetchone()[0]
                for asset in (PROOF_A, PROOF_B):
                    db.execute("""INSERT INTO core.object_asset(tenant_id,id,storage_key,object_version,sha256,
                                  byte_length,media_type,classification,key_ref,retention_policy_id)
                                  VALUES (%s,%s,%s,'1',%s,1,'text/plain','personal','fixture',%s)""",
                               (tenant, asset, asset, "a"*64, policy))
                db.execute("""INSERT INTO contract.package_version(tenant_id,id,package_code,package_version,
                              asset_id,package_sha256,effective_from,proposed_by,acceptance_conditions,approval_status)
                              VALUES (%s,%s,'synthetic',1,%s,%s,%s,%s,'{}','draft')""",
                           (tenant, PACKAGE, PROOF_A, "a"*64, NOW, OPERATOR))
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster, tmp_path):
    uri, template = cluster
    name = "m01_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    dsn = make_conninfo(uri, user="fixture_m01", dbname=name)
    with psycopg.connect(uri, dbname=name, autocommit=True) as db:
        yield SimpleNamespace(db=db, dsn=dsn, folder=tmp_path, service=lambda: _service(dsn, tmp_path))


class FixtureVault:
    """Synthetic protection boundary. Opaque handles refer to disposable files, no real KMS."""
    is_fake = True

    def __init__(self, folder):
        self.folder = folder

    def seal(self, tenant, purpose, plaintext):
        token = uuid4().bytes
        (self.folder / token.hex()).write_bytes(plaintext)
        return sha256((tenant + purpose).encode()).hexdigest(), token

    def unseal(self, tenant, purpose, key_ref, ciphertext):
        assert key_ref == sha256((tenant + purpose).encode()).hexdigest()
        return (self.folder / ciphertext.hex()).read_bytes()


def _service(dsn, folder):
    repository = PostgresRepository(dsn, FixtureVault(folder), receipt_retention=timedelta(days=1))
    provider = FakeIdentityProvider({"fixture"}, "ops")
    evidence = FakeEvidenceStore()
    for proof in (PROOF_A, PROOF_B):
        provider.register(proof, VerifiedIdentity(
            "legendflow", proof, "fixture", "ops", NOW, NOW + timedelta(hours=1), "aal2",
            "合成帳戶", "same@example.invalid",
        ))
        for tenant in (TENANT, OTHER):
            evidence.add(tenant, proof, sha256="a"*64)
    return CustomerIdentityApplicationService(
        repository, provider, evidence, FakeCustomerSources(), clock=lambda: NOW,
        hmac_key=b"s" * 32, environment="test",
    )


def _body(version):
    return dict(event_id=str(uuid4()), registration_id=RID, event_version=version,
                verified_identity_proof_ref=PROOF_A, submission_state="submitted", occurred_at=NOW.isoformat(),
                answers_version=f"Q-{version}", answer_snapshot_asset_id=PROOF_A, answer_sha256="a"*64,
                attachments=[dict(asset_id=PROOF_B, attachment_version=1, sha256="a"*64,
                                  media_type="application/pdf", readable=True)])


def _ingest(service, body, adapter=ADAPTER):
    return service.receive_legendflow_registration(adapter, body, idempotency_key=body["event_id"])


def _write_versions(dsn, folder, first, second):
    service = _service(dsn, folder)
    _ingest(service, first)
    _ingest(service, second)


def _counts(db):
    tables = ("customer.customer", "customer.external_identity", "customer.contact_lookup",
              "customer.registration", "customer.registration_version", "customer.registration_event",
              "core.audit_event", "core.outbox", "core.idempotency_record", "customer.command_response")
    return tuple(db.execute(sql.SQL("SELECT count(*) FROM {} WHERE tenant_id=%s").format(
        sql.Identifier(*table.split("."))), (TENANT,)).fetchone()[0] for table in tables)


def test_process_restart_preserves_versions_and_exact_receipt(pg, operator):
    first, second = _body(1), _body(2)
    writer = multiprocessing.get_context("spawn").Process(
        target=_write_versions, args=(pg.dsn, pg.folder, first, second))
    writer.start()
    writer.join(40)
    if writer.is_alive():
        writer.terminate()
        writer.join()
    assert writer.exitcode == 0
    service = pg.service()
    assert _counts(pg.db) == (1, 1, 1, 1, 2, 2, 2, 2, 2, 2)
    detail = service.get_legendflow_registration(operator, RID)
    assert detail.etag == '"2"' and detail.data["event_id"] == second["event_id"]
    [attachment] = detail.data["attachments"]
    assert attachment == dict(asset_id=PROOF_B, attachment_version=1, sha256="a"*64,
                              media_type="application/pdf", state="readable")
    replay = _ingest(service, first)
    assert replay.idempotency_replayed and replay.data["event_id"] == first["event_id"]
    assert replay.data["answers_version"] == "Q-1"
    assert _counts(pg.db) == (1, 1, 1, 1, 2, 2, 3, 2, 2, 2)
    assert service.list_legendflow_registrations(operator).data["items"][0]["version"] == 2
    assert _ingest(service, dict(second, event_id=str(uuid4()))).data["event_id"] == second["event_id"]
    with pytest.raises(ConflictError, match="different payload"):
        _ingest(service, dict(second, answers_version="changed"))
    with pytest.raises(psycopg.errors.CheckViolation):
        pg.db.execute("UPDATE customer.registration_version SET answers_version='lost' WHERE tenant_id=%s", (TENANT,))


def test_late_receipt_failure_rolls_back_every_write(pg):
    body = _body(1)
    pg.db.execute("ALTER TABLE customer.command_response ADD CONSTRAINT fixture_failure CHECK (false)")
    with pytest.raises(DependencyUnavailableError):
        _ingest(pg.service(), body)
    assert _counts(pg.db) == (0,) * 10
    pg.db.execute("ALTER TABLE customer.command_response DROP CONSTRAINT fixture_failure")
    assert not _ingest(pg.service(), body).idempotency_replayed
    assert _counts(pg.db) == (1, 1, 1, 1, 1, 1, 1, 2, 1, 1)
