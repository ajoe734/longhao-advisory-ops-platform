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
    CUSTOMER_ACTOR_A, MERGE_EVIDENCE, NOW, OPERATOR, PACKAGE, PROOF_A, PROOF_B, PROOF_C, REVIEW_EVIDENCE, SUPERVISOR, TENANT,
    application_body, create_customer, customer_context,
)
from modules.customer_identity_application.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, ForbiddenError, MergeStatement, NotFoundError,
    StaleVersionError, ValidationError, canonical_hash,
)
from modules.customer_identity_application.ports import (
    FakeCustomerSources, FakeEvidenceStore, FakeIdentityProvider, SourceSnapshot, VerifiedIdentity,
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
            db.execute((DB / "proposals/ux-v5/profile/registration-review.sql").read_text())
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
                for asset in (PROOF_A, PROOF_B, PROOF_C, MERGE_EVIDENCE, REVIEW_EVIDENCE):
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


def _service(dsn, folder, *, allow_unmatched_staff_link=None):
    repository = PostgresRepository(dsn, FixtureVault(folder), receipt_retention=timedelta(days=1))
    provider = FakeIdentityProvider({"fixture"}, "ops")
    evidence = FakeEvidenceStore()
    for proof in (PROOF_A, PROOF_B, PROOF_C):
        provider.register(proof, VerifiedIdentity(
            "legendflow", proof, "fixture", "ops", NOW, NOW + timedelta(hours=1), "aal2",
            "合成帳戶", "other@example.invalid" if proof == PROOF_C else "same@example.invalid",
        ))
        for tenant in (TENANT, OTHER):
            evidence.add(tenant, proof, sha256="a"*64)
            evidence.add(tenant, MERGE_EVIDENCE, sha256="a"*64)
            evidence.add(tenant, REVIEW_EVIDENCE, sha256="a"*64)
    return CustomerIdentityApplicationService(
        repository, provider, evidence, FakeCustomerSources(), clock=lambda: NOW,
        hmac_key=b"s" * 32, environment="test", allow_unmatched_staff_link=allow_unmatched_staff_link,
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
    assert replay.data["answers_version"] == "Q-1" and replay.etag == '"1"'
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


def _race(*calls):
    barrier = Barrier(len(calls))

    def run(call):
        barrier.wait(timeout=10)
        try:
            return call()
        except (StaleVersionError, ConflictError) as exc:
            return exc

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(run, calls))


def test_two_connections_same_key_and_version_competition(pg, operator, supervisor):
    a, b = pg.service(), pg.service()
    first, second = _race(
        lambda: create_customer(a, operator, PROOF_A, "same-key"),
        lambda: create_customer(b, operator, PROOF_A, "same-key"),
    )
    assert first.data == second.data and first.idempotency_replayed != second.idempotency_replayed
    assert _counts(pg.db) == (1, 1, 1, 0, 0, 0, 1, 2, 1, 1)
    customer = first.data["id"]

    def update(service, name):
        return service.update_customer(operator, customer, {"display_name": name},
                                       expected_version=1, idempotency_key="change-" + name)

    results = _race(lambda: update(a, "left"), lambda: update(b, "right"))
    assert sorted(r.status for r in results) == [200, 412]
    winner = next(r for r in results if r.status == 200)
    loser = next(r for r in results if r.status == 412)
    assert loser.current_version == 2
    current = pg.service().get_customer(operator, customer)
    assert current.etag == '"2"' and current.data["display_name"] == winner.data["display_name"]
    assert _counts(pg.db)[7:] == (3, 2, 2)
    assert not pg.db.execute("""SELECT 1 FROM core.idempotency_record WHERE tenant_id=%s
                                AND redacted_response::text LIKE '%%display_name%%'""", (TENANT,)).fetchall()
    assert create_customer(b, operator, PROOF_A, "same-key").data == first.data
    # HTTP keys belong to one actor and operation. The outbox is producer-wide.
    peer = replace(operator, actor_id=SUPERVISOR)
    other = create_customer(b, peer, PROOF_B, "same-key")
    assert other.data["id"] != customer and _counts(pg.db)[7:] == (5, 3, 3)
    assert len(a.list_customer_merges(supervisor).data["items"]) == 1


def test_rls_role_and_worker_tenant_isolation(pg, operator):
    for login in ("postgres", "wrong_module"):
        with pytest.raises(RuntimeError, match="role"):
            _service(make_conninfo(pg.dsn, user=login), pg.folder)
    service = pg.service()
    with pytest.raises(ForbiddenError):
        service.repository.atomic(lambda state: None, scope=None)
    with pytest.raises(ForbiddenError):
        service.repository.atomic(lambda state: None, scope=Scope(TENANT, OPERATOR))
    with pytest.raises(ForbiddenError):
        service.list_customers(replace(operator, actor_id=str(uuid4())))
    body = _body(1)
    customer = _ingest(service, body).data["customer_id"]
    foreign = replace(operator, tenant_id=OTHER)
    with pytest.raises(NotFoundError):
        service.get_legendflow_registration(foreign, RID)
    with pytest.raises(NotFoundError):
        service.get_customer(foreign, customer)
    with psycopg.connect(pg.dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m01")
        assert db.execute("SELECT * FROM customer.registration").fetchall() == []
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (OTHER,))
        assert db.execute("SELECT * FROM customer.registration_version").fetchall() == []
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("INSERT INTO customer.registration VALUES (%s,%s,%s)", (TENANT, uuid4(), customer))
    # The same subject, event, key and registration ID in another tenant are independent.
    other = _ingest(service, body, replace(ADAPTER, tenant_id=OTHER))
    assert other.data["customer_id"] != customer
    assert service.get_legendflow_registration(foreign, RID).data["customer_id"] == other.data["customer_id"]
    bus = LocalEventBus()
    assert OutboxPublisher(service.repository, bus, scope=WORKER).run_once("fixture").processed == 2
    assert {e["tenant_id"] for e in bus.envelopes.values()} == {TENANT}
    assert pg.db.execute("SELECT status FROM core.outbox WHERE tenant_id=%s", (OTHER,)).fetchall() == [
        ("pending",), ("pending",),
    ]


def test_competing_corrections_and_restart_after_unknown_dispatch(pg, operator):
    a, b = pg.service(), pg.service()
    _ingest(a, _body(1))
    body = dict(requested_fields=["answers_version"], reason_code="fixture")

    def request(service, key):
        return service.request_legendflow_correction(operator, RID, body, expected_version=1, idempotency_key=key)

    calls = _race(lambda: request(a, "request-a"), lambda: request(b, "request-b"))
    assert sorted(r.status for r in calls) == [202, 409]
    original = next(r for r in calls if r.status == 202)
    key = "request-a" if calls[0] is original else "request-b"
    adapter = LocalLegendFlowCorrectionAdapter()
    adapter.failure_mode = "unknown"
    assert LegendFlowCorrectionWorker(a.repository, adapter, scope=WORKER).run_once("one").retried == 1
    [sent_id] = adapter.requests
    assert sent_id == original.data["id"]
    pg.db.execute("UPDATE customer.m01_job SET next_attempt_at=NULL WHERE tenant_id=%s", (TENANT,))
    _ingest(b, _body(2))
    adapter.request_correction = lambda _: pytest.fail("unknown result must only be looked up")
    worker = LegendFlowCorrectionWorker(pg.service().repository, adapter, scope=WORKER)
    assert worker.run_once("two").processed == 1
    assert worker.run_once("three").processed == 0
    replay = request(pg.service(), key)
    assert replay.idempotency_replayed and replay.data == original.data
    receipt = pg.service().get_legendflow_registration(operator, RID, include_open_corrections=True)
    [entry] = receipt.data["open_corrections"]
    assert receipt.etag == '"2"' and entry["original_registration_version"] == 1
    assert entry["job_id"] and entry["request"]["state"] == "sent"
    assert entry["request"]["provider_reference"] == adapter.lookup_correction(sent_id)
    assert pg.db.execute("SELECT status,attempt_count FROM customer.m01_job WHERE tenant_id=%s",
                         (TENANT,)).fetchall() == [("completed", 2)]


def test_inbox_projection_rollback_replay_hash_and_scope(pg, operator):
    service = pg.service()
    customer = create_customer(service, operator, PROOF_A, "inbox-create").data["id"]
    assignment = str(uuid4())
    event = incoming("ownership.assignment_changed", "M11", "maintenance_assignment", assignment, 1, {
        "assignment_id": assignment, "customer_id": customer, "salesperson_id": SUPERVISOR,
        "effective_at": NOW.isoformat(), "state": "active",
    })
    consumer = M01EventConsumer(service.repository, scope=WORKER)
    with pytest.raises(ValidationError, match="tenant"):
        consumer.consume(dict(event, tenant_id=OTHER))
    pg.db.execute("ALTER TABLE core.inbox ADD CONSTRAINT fixture_failure CHECK (false) NOT VALID")
    with pytest.raises(DependencyUnavailableError):
        consumer.consume(event)
    assert pg.db.execute("SELECT count(*) FROM core.inbox WHERE tenant_id=%s", (TENANT,)).fetchone() == (0,)
    assert service.get_customer(operator, customer).etag == '"1"'
    pg.db.execute("ALTER TABLE core.inbox DROP CONSTRAINT fixture_failure")
    other = M01EventConsumer(pg.service().repository, scope=WORKER)
    results = _race(lambda: consumer.consume(event), lambda: other.consume(event))
    assert sorted(r.status for r in results) == ["applied", "duplicate"]
    assert pg.service().get_customer(operator, customer).data["maintenance_owner_id"] == SUPERVISOR
    payload = {**event["payload"], "state": "released"}
    with pytest.raises(ConflictError, match="different payload"):
        other.consume(dict(event, payload=payload, payload_sha256=canonical_hash(payload)))
    assert pg.db.execute("SELECT count(*) FROM core.audit_event WHERE tenant_id=%s AND action LIKE 'm01.consume.%%'",
                         (TENANT,)).fetchone() == (1,)
    assert pg.db.execute("SELECT status,aggregate_type FROM core.inbox WHERE tenant_id=%s",
                         (TENANT,)).fetchall() == [("applied", "maintenance_assignment")]


def test_outbox_reclaims_expired_lease_and_reconciles_before_publish(pg, operator):
    service = pg.service()
    create_customer(service, operator, PROOF_A, "outbox-create")
    bus = LocalEventBus()
    publisher = OutboxPublisher(service.repository, bus, scope=WORKER)
    [(lease, reconcile)] = publisher._lease("old", 1)
    assert not reconcile and lease.sequence_no == 1
    bus.publish(lease.envelope())  # Simulate process loss between external acceptance and commit.
    pg.db.execute("UPDATE core.outbox SET lease_until=now()-interval '1 minute' WHERE event_id=%s", (lease.event_id,))
    publish = bus.publish

    def dispatch(event):
        assert event["event_id"] != lease.event_id
        return publish(event)

    bus.publish = dispatch
    other = OutboxPublisher(pg.service().repository, bus, scope=WORKER)
    results = _race(lambda: publisher.run_once("new-a"), lambda: other.run_once("new-b"))
    assert sum(r.processed for r in results) == 2
    assert sorted(e["sequence_no"] for e in bus.envelopes.values()) == [1, 2]
    assert other.run_once("restart").processed == 0
    with pytest.raises(ConflictError):
        publisher._complete(lease)


def test_applications_touches_withdrawal_consent_and_alias(pg, operator, supervisor):
    a, b = pg.service(), pg.service()
    customer = create_customer(a, operator, PROOF_A, "app-create").data["id"]
    actor = customer_context(customer)
    first = a.create_application(actor, application_body(customer), idempotency_key="application-1")
    second = b.create_application(actor, application_body(customer, "touch:2"), idempotency_key="application-2")
    assert first.data == second.data
    application = first.data["id"]
    assert a.repository.atomic(lambda s: s.applications[TENANT, application].acquisition_touches,
                               scope=Scope.of(actor)) == ["touch:first", "touch:2"]
    assert a.repository.atomic(lambda s: s.customers[TENANT, customer].acquisition_touches,
                               scope=Scope.of(actor)) == ["campaign:first", "touch:first", "touch:2"]
    b.withdraw_application(actor, application, {"reason_code": "fixture"}, expected_version=1,
                           idempotency_key="withdraw-1")
    assert a.get_application(actor, application).data["state"] == "withdrawn"
    b.evidence.add(TENANT, PROOF_B, customer)
    consent = b.record_consent(actor, customer, dict(purpose="privacy", document_version="one",
                               document_sha256="b"*64, granted=True, evidence_asset_id=PROOF_B),
                               expected_version=2, idempotency_key="consent-1")
    saved = a.repository.atomic(lambda s: s.consents[TENANT, consent.data["id"]], scope=Scope.of(actor))
    assert saved.document_sha256 == "b"*64
    source = create_customer(a, operator, PROOF_B, "app-other").data["id"]
    [case] = b.list_customer_merges(supervisor).data["items"]
    for owner in (source, customer):
        b.customer_sources.set(TENANT, owner, [
            SourceSnapshot("contracts", "available", None, []), SourceSnapshot("finance", "available", None, []),
        ])
    b.propose_customer_merge(operator, {
        "source_customer_id": source, "target_customer_id": customer, "evidence_asset_ids": [MERGE_EVIDENCE], "reason_code": "fixture",
    }, idempotency_key="merge-evidence")
    b.decide_customer_merge(supervisor, case["id"], {
        "decision": "approve", "reason_code": "fixture", "evidence_asset_ids": [REVIEW_EVIDENCE],
    }, expected_version=2, idempotency_key="merge-case")
    assert a.repository.atomic(lambda s: s.aliases[TENANT, source], scope=Scope.of(operator)) == customer
    assert pg.db.execute("SELECT evidence_role FROM customer.merge_case_evidence WHERE tenant_id=%s ORDER BY 1",
                         (TENANT,)).fetchall() == [("proposal",), ("proposal",), ("review",)]


def test_inbox_sequence_gap_recovers_same_receipt_after_restart(pg, operator):
    service = pg.service()
    customer = create_customer(service, operator, PROOF_A, "gap-create").data["id"]
    actor = customer_context(customer)
    application = service.create_application(actor, application_body(customer), idempotency_key="gap-draft").data["id"]
    # M02-owned synthetic evidence is inserted by the fixture principal only.
    signature = str(uuid4())
    pg.db.execute("""INSERT INTO contract.customer_signature
                     (tenant_id,id,application_id,package_version_id,customer_id,content_sha256,signed_file_sha256,
                      signed_asset_id,provider,provider_transaction_id,assurance_level,customer_signed_at,evidence_asset_id)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'fixture','fixture','aal2',%s,%s)""",
                  (TENANT, signature, application, PACKAGE, customer, "a"*64, "a"*64, PROOF_A, NOW, PROOF_A))
    signed = incoming("application.customer_signed", "M02", "application", application, 1, {
        "application_id": application, "customer_signature_id": signature, "package_version_id": PACKAGE,
        "document_sha256": "a"*64, "customer_signed_at": NOW.isoformat(),
    })
    decision = incoming("application.company_decided", "M02", "application", application, 2, {
        "application_id": application, "acceptance_id": str(uuid4()), "decision": "reject", "contract_id": None,
    })

    def consume(event):
        return M01EventConsumer(pg.service().repository, scope=WORKER).consume(event)

    assert consume(decision).status == "retry"
    assert service.get_application(actor, application).data["state"] == "draft"
    assert consume(signed).status == "applied"
    assert consume(decision).status == "applied"
    assert consume(decision).status == "duplicate"
    result = service.get_application(actor, application)
    assert result.data["state"] == "rejected" and result.etag == '"3"'
    assert pg.db.execute("SELECT sequence_no,status,version FROM core.inbox WHERE tenant_id=%s ORDER BY 1",
                         (TENANT,)).fetchall() == [(1, "applied", 1), (2, "applied", 2)]


def test_identity_conflict_error_replay_and_protected_data_failure(pg, operator, supervisor):
    first = create_customer(pg.service(), operator, PROOF_A, "customer-one").data["id"]
    other = create_customer(pg.service(), operator, PROOF_C, "customer-two").data["id"]
    assert pg.db.execute("SELECT count(*) FROM customer.merge_case").fetchone() == (0,)
    for key in ("conflict-key", "conflict-key", "another-key"):
        with pytest.raises(ConflictError) as error:
            pg.service().link_external_identity(
                operator, first, dict(provider="legendflow", verified_proof_ref=PROOF_C),
                expected_version=1, idempotency_key=key,
            )
        assert error.value.code == "identity_link_conflict"
    assert _counts(pg.db)[6:] == (4, 4, 4, 4)
    [case] = pg.service().list_customer_merges(supervisor).data["items"]
    assert (case["source_customer_id"], case["target_customer_id"]) == (first, other)
    assert pg.db.execute("SELECT count(*) FROM customer.merge_case_statement").fetchone() == (0,)
    assert pg.db.execute("SELECT outcome,resource_id::text FROM core.audit_event WHERE action='m01.link_external_identity'").fetchall() == [
        ("denied", case["id"])] * 2
    assert pg.service().get_customer_merge(operator, case["id"]).data["identity_evidence_required"]
    assert pg.service().get_customer_360(operator, first)["identity_review"] == {"pending": True, "case_ids": [case["id"]]}
    with pytest.raises(ConflictError) as error:
        pg.service().create_application(operator, application_body(first), idempotency_key="blocked-new")
    assert error.value.code == "identity_review_pending"
    before = _counts(pg.db)
    for path in pg.folder.iterdir():
        path.unlink()  # Simulate unavailable fixture vault after commit.
    with pytest.raises(DependencyUnavailableError):
        create_customer(pg.service(), operator, PROOF_A, "customer-one")
    with pytest.raises(DependencyUnavailableError):
        pg.service().get_customer(operator, first)
    assert _counts(pg.db) == before


@pytest.mark.parametrize("third_party", [False, True])
def test_staff_link_shared_contact_is_atomic_and_keeps_submission_separate(pg, operator, supervisor, third_party):
    first = create_customer(pg.service(), operator, PROOF_A, "customer-one").data["id"]
    target = create_customer(pg.service(), operator, PROOF_C, "customer-two").data["id"] if third_party else first

    def link():
        return pg.service().link_external_identity(operator, target, dict(provider="legendflow", verified_proof_ref=PROOF_B),
                                                   expected_version=1, idempotency_key="shared-contact")

    before = _counts(pg.db)
    pg.db.execute("ALTER TABLE customer.command_response ADD CONSTRAINT fail_link CHECK (false) NOT VALID")
    with pytest.raises(DependencyUnavailableError):
        link()
    assert _counts(pg.db) == before
    assert pg.db.execute("SELECT count(*) FROM customer.merge_case").fetchone() == (0,)
    pg.db.execute("ALTER TABLE customer.command_response DROP CONSTRAINT fail_link")
    for _ in range(2):
        with pytest.raises(ConflictError) as error:
            link()
        assert error.value.code == "identity_link_conflict"
    assert tuple(a - b for a, b in zip(_counts(pg.db), before)) == (1, 1, 1, 0, 0, 0, 1, 2, 1, 1)
    received = _ingest(pg.service(), dict(_body(1), verified_identity_proof_ref=PROOF_B)).data
    source = received["customer_id"]
    assert source not in {target, first}
    cases = pg.service().list_customer_merges(supervisor).data["items"]
    assert {(c["source_customer_id"], c["target_customer_id"]) for c in cases} == {(source, target), (source, first)}
    assert len(cases) == (2 if third_party else 1)
    assert pg.db.execute("SELECT count(*) FROM customer.merge_case_statement").fetchone() == (0,)
    assert pg.db.execute("SELECT count(*) FROM customer.merge_link_hold").fetchone() == (1,)
    with pytest.raises(psycopg.errors.CheckViolation):
        pg.db.execute("DELETE FROM customer.merge_link_hold")
    with pytest.raises(NotFoundError):
        pg.service().get_customer(customer_context(source), target)
    for customer in (target, source):
        assert pg.service().get_customer_360(operator, customer)["identity_review"]["pending"]
    with pytest.raises(ConflictError) as error:
        pg.service().complete_registration_review(operator, RID, {"conclusion": "accepted"}, expected_version=1,
                                                  idempotency_key="review-held")
    assert error.value.code == "identity_review_pending"


def test_staff_link_without_contact_match_can_require_independent_review(pg, operator, supervisor):
    customer = create_customer(pg.service(), operator, PROOF_C, "customer-one").data["id"]
    service = _service(pg.dsn, pg.folder, allow_unmatched_staff_link=False)
    with pytest.raises(ConflictError) as error:
        service.link_external_identity(operator, customer, dict(provider="legendflow", verified_proof_ref=PROOF_A),
                                       expected_version=1, idempotency_key="review-all")
    assert error.value.code == "identity_link_conflict"
    source = _ingest(pg.service(), _body(1)).data["customer_id"]
    assert source != customer
    [case] = pg.service().list_customer_merges(supervisor).data["items"]
    assert (case["source_customer_id"], case["target_customer_id"]) == (source, customer)
    assert pg.service().get_customer_merge(operator, case["id"]).data["identity_evidence_required"]


def test_successful_staff_link_persists_new_contact_for_later_accounts(pg, operator, supervisor):
    first = create_customer(pg.service(), operator, PROOF_C, "customer-one").data["id"]
    response = pg.service().link_external_identity(operator, first, dict(provider="legendflow", verified_proof_ref=PROOF_A),
                                                    expected_version=1, idempotency_key="new-contact")
    assert response.status == 201
    assert pg.db.execute("SELECT proof_asset_id::text FROM customer.contact_lookup ORDER BY 1").fetchall() == [(PROOF_A,), (PROOF_C,)]
    later = _ingest(pg.service(), dict(_body(1), verified_identity_proof_ref=PROOF_B)).data
    [case] = pg.service().list_customer_merges(supervisor).data["items"]
    assert (case["source_customer_id"], case["target_customer_id"]) == (later["customer_id"], first)


def test_schema_and_runtime_grants_are_required(pg):
    pg.db.execute("ALTER TABLE customer.registration_version NO FORCE ROW LEVEL SECURITY")
    with pytest.raises(RuntimeError, match="schema"):
        pg.service()
    pg.db.execute("ALTER TABLE customer.registration_version FORCE ROW LEVEL SECURITY")
    pg.db.execute("REVOKE UPDATE (provider_reference) ON customer.correction_request FROM longhao_m01")
    with pytest.raises(RuntimeError, match="schema"):
        pg.service()


def _reviewer(actor=SUPERVISOR, *roles):
    return ActorContext(TENANT, actor, frozenset(roles), principal_type="staff")


def test_conclusions_checks_and_technical_work_survive_a_restart(pg, operator):
    service, missing = pg.service(), str(uuid4())
    body = _body(1)
    body["attachments"][0].update(asset_id=missing, size_bytes=4)
    assert _ingest(service, body).data["state"] == "attachment_unreadable"
    opened = service.request_registration_sync_investigation(
        operator, RID, {"reason_code": "fixture"}, expected_version=1, idempotency_key="investigate").data
    assert opened["asset_ids"] == [missing]
    with pytest.raises(ConflictError) as error:
        pg.service().request_registration_sync_investigation(
            operator, RID, {"reason_code": "again"}, expected_version=1, idempotency_key="investigate-2")
    assert error.value.code == "investigation_already_open"
    # The refused content is kept once, although the command itself is rolled back.
    for _ in range(2):
        with pytest.raises(ConflictError):
            _ingest(pg.service(), dict(body, answers_version="changed"))
    assert pg.db.execute("SELECT count(*), min(answers_version) FROM customer.registration_conflict").fetchone() == (1, "changed")

    admin = _reviewer(SUPERVISOR, "platform_admin")
    with pytest.raises(ConflictError) as error:
        pg.service().resolve_registration_sync_investigation(
            admin, opened["id"], {"outcome": "repaired", "reason_code": "fixture"}, expected_version=1, idempotency_key="settle-1")
    assert error.value.code == "source_still_unverified"
    repaired = pg.service()
    for tenant in (TENANT, OTHER):
        repaired.evidence.add(tenant, missing, sha256="a"*64, content="四")  # Three bytes, not the declared four.
    with pytest.raises(ConflictError):
        repaired.resolve_registration_sync_investigation(
            admin, opened["id"], {"outcome": "repaired", "reason_code": "fixture"}, expected_version=1, idempotency_key="settle-2")
    repaired.evidence.add(TENANT, missing, sha256="a"*64, content="abcd")
    closed = repaired.resolve_registration_sync_investigation(
        admin, opened["id"], {"outcome": "repaired", "reason_code": "fixture"}, expected_version=1, idempotency_key="settle-3").data
    assert (closed["state"], closed["version"], closed["resolved_by"]) == ("repaired", 2, SUPERVISOR)

    fresh = pg.service()
    view = fresh.get_registration_review(operator, RID).data
    assert (view["state"], view["blockers"]) == ("validated", ["source_conflict_open"])
    assert [row["state"] for row in view["checks"]] == ["validated"] and view["investigations"][0]["state"] == "repaired"
    # The received version is still what arrived. Only the appended check changed the current state.
    assert pg.db.execute("SELECT status FROM customer.registration_version").fetchall() == [("attachment_unreadable",)]
    for table in ("registration_check", "registration_conflict"):
        with pytest.raises(psycopg.errors.CheckViolation):
            pg.db.execute(sql.SQL("DELETE FROM customer.{}").format(sql.Identifier(table)))
    with psycopg.connect(pg.dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m01")
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (OTHER,))
        for table in ("registration_review", "registration_check", "registration_conflict", "sync_investigation"):
            assert db.execute(sql.SQL("SELECT * FROM customer.{}").format(sql.Identifier(table))).fetchall() == []


def test_two_reviewers_record_one_acceptance_and_close_the_correction(pg, operator):
    a, b = pg.service(), pg.service()
    _ingest(a, _body(1))
    ask = dict(requested_fields=["answers_version"], reason_code="fixture", note="internal only")
    first = a.request_legendflow_correction(operator, RID, ask, expected_version=1, idempotency_key="ask-first").data
    adapter = LocalLegendFlowCorrectionAdapter()
    worker = LegendFlowCorrectionWorker(a.repository, adapter, scope=WORKER)
    assert worker.run_once("one").processed == 1
    more = b.request_legendflow_correction(
        operator, RID, dict(requested_fields=["answers_version"], reason_code="clearer", supplements_request_id=first["id"]),
        expected_version=1, idempotency_key="ask-more").data
    assert more["supplements_request_id"] == first["id"] and "internal" not in str(adapter.requests)
    _ingest(b, _body(2))
    peer = _reviewer(SUPERVISOR, "kyc_reviewer")
    calls = _race(
        lambda: a.complete_registration_review(operator, RID, {"conclusion": "accepted"}, expected_version=2, idempotency_key="accept-a"),
        lambda: b.complete_registration_review(peer, RID, {"conclusion": "accepted"}, expected_version=2, idempotency_key="accept-b"),
    )
    assert sorted(row.status for row in calls) == [201, 409]
    done = next(row for row in calls if row.status == 201).data
    assert pg.db.execute("""SELECT resolution, resolution_ref::text, resolved_by::text, internal_note
                            FROM customer.correction_request ORDER BY created_at, internal_note NULLS LAST""").fetchall() == [
        ("resolved", done["id"], done["reviewer_id"], "internal only"), ("resolved", done["id"], done["reviewer_id"], None)]
    # The supplement was closed before it was sent, so a later run has nothing to send.
    assert worker.run_once("two").processed == 0 and list(adapter.requests) == [first["id"]]
    view = pg.service().get_registration_review(operator, RID).data
    assert view["review_state"] == "checked" and view["reviews"][0]["registration_version"] == 2
    _ingest(pg.service(), dict(_body(3), answer_sha256="b"*64))
    assert pg.service().get_registration_review(operator, RID).data["review_state"] == "recheck_required"
    assert pg.db.execute("SELECT count(*) FROM core.outbox WHERE event_type='customer.profile_updated'").fetchone() == (1,)


def test_an_accepted_version_is_final_and_only_the_checked_one_lets_an_approval_count(pg, operator):
    service = pg.service()
    customer = create_customer(service, operator, PROOF_A, "hold-create").data["id"]
    application = service.create_application(
        customer_context(customer), application_body(customer), idempotency_key="hold-application").data["id"]
    # The M03 decision is a fixture. Its own event is covered with the composed modules.
    pg.db.execute("UPDATE customer.application SET kyc_status='approved' WHERE id=%s", (application,))

    def shown():
        view = pg.service().get_application(operator, application).data
        return view["kyc_status"], view["version"]

    def conclude(conclusion, version, key, **body):
        return pg.service().complete_registration_review(
            operator, RID, {"conclusion": conclusion, **body}, expected_version=version, idempotency_key=key)

    doubt = {"item_codes": ["answers_version"], "reason_code": "fixture"}
    status, start = shown()
    assert status == "approved"
    _ingest(pg.service(), _body(1))
    assert shown() == ("refresh_required", start + 1)
    assert conclude("not_accepted", 1, "doubt-before", **doubt).status == 201
    assert conclude("accepted", 1, "accept-one").status == 201
    assert shown() == ("approved", start + 2)
    # The refused order was a service answer in memory and an index error here. Both are the same refusal now.
    for conclusion, key, body in (("not_accepted", "doubt-after", doubt), ("accepted", "accept-two", {})):
        with pytest.raises(ConflictError) as error:
            conclude(conclusion, 1, key, **body)
        assert error.value.code == "review_already_recorded"
    assert "complete_registration_review" not in pg.service().get_registration_review(operator, RID).data["allowed_actions"]
    assert pg.db.execute("SELECT conclusion FROM customer.registration_review ORDER BY conclusion").fetchall() == [
        ("accepted",), ("not_accepted",)]

    _ingest(pg.service(), dict(_body(2), answers_version="changed", answer_snapshot_asset_id=PROOF_B))
    assert shown() == ("refresh_required", start + 3)
    # M02 is told about every change of the condition, and M03's own decision is never rewritten.
    assert pg.db.execute("SELECT count(*) FROM core.outbox WHERE event_type='customer.profile_updated'").fetchone() == (3,)
    assert pg.db.execute("SELECT kyc_status FROM customer.application WHERE id=%s", (application,)).fetchone() == ("approved",)


def test_an_investigation_is_handed_over_to_the_next_version(pg, operator):
    missing, bodies = [str(uuid4()), str(uuid4())], [_body(1), _body(2)]
    for body, asset in zip(bodies, missing):
        body["attachments"][0]["asset_id"] = asset
    _ingest(pg.service(), bodies[0])
    opened = pg.service().request_registration_sync_investigation(
        operator, RID, {"reason_code": "fixture"}, expected_version=1, idempotency_key="investigate").data
    _ingest(pg.service(), bodies[1])
    old, new = sorted(pg.service().get_registration_review(operator, RID).data["investigations"], key=lambda row: row["registration_version"])
    assert (old["id"], old["state"], old["version"], old["resolved_by"]) == (opened["id"], "superseded", 2, ADAPTER.actor_id)
    assert (new["state"], new["source_event_id"], new["asset_ids"], new["requested_by"]) == (
        "open", bodies[1]["event_id"], [missing[1]], OPERATOR)
    settled = pg.service().resolve_registration_sync_investigation(
        _reviewer(SUPERVISOR, "platform_admin"), new["id"], {"outcome": "source_damaged", "reason_code": "fixture"},
        expected_version=1, idempotency_key="settle-damage").data
    assert settled["state"] == "source_damaged"
    asked = pg.service().request_legendflow_correction(
        operator, RID, dict(requested_fields=["attachments"], reason_code="fixture"), expected_version=2, idempotency_key="ask-again")
    assert asked.status == 202
    assert pg.db.execute("SELECT registration_version, status FROM customer.sync_investigation ORDER BY 1").fetchall() == [
        (1, "superseded"), (2, "source_damaged")]


def test_added_evidence_the_survivor_and_the_reply_are_persistent(pg, operator, supervisor):
    service = pg.service()
    old = create_customer(service, operator, PROOF_A, "create-old").data["id"]
    new = create_customer(service, operator, PROOF_B, "create-new").data["id"]
    [case] = service.list_customer_merges(supervisor).data["items"]
    approve = {"decision": "approve", "reason_code": "fixture"}
    with pytest.raises(ValidationError) as error:
        service.decide_customer_merge(supervisor, case["id"], approve, expected_version=1, idempotency_key="approve-1")
    assert error.value.code == "identity_evidence_required"
    peer = _reviewer(ADAPTER.actor_id, "cms_operator", "cms_supervisor")
    with pytest.raises(ForbiddenError):  # A service actor cannot act as staff, even with the role.
        pg.service().propose_customer_merge(peer, {"source_customer_id": new, "target_customer_id": old,
                                            "evidence_asset_ids": [PROOF_A], "reason_code": "x"}, idempotency_key="peer-key-1")
    both = _reviewer(SUPERVISOR, "cms_operator", "cms_supervisor")
    again = pg.service().propose_customer_merge(both, {
        "source_customer_id": new, "target_customer_id": old, "evidence_asset_ids": [MERGE_EVIDENCE], "reason_code": "fixture",
    }, idempotency_key="add-evidence").data
    assert (again["id"], again["version"]) == (case["id"], 2)
    with pytest.raises(ForbiddenError) as error:
        pg.service().decide_customer_merge(both, case["id"], approve, expected_version=2, idempotency_key="approve-2")
    assert error.value.code == "maker_checker_violation"
    assert pg.db.execute("""SELECT ordinal, added_by::text FROM customer.merge_case_evidence ORDER BY ordinal""").fetchall() == [
        (0, OPERATOR), (1, SUPERVISOR)]
    asked = pg.service().decide_customer_merge(_reviewer(CUSTOMER_ACTOR_A, "cms_supervisor"), case["id"],
                                              {"decision": "request_changes", "reason_code": "fixture"},
                                              expected_version=2, idempotency_key="ask-evidence").data
    assert asked["status"] == "evidence_requested"
    page = pg.service().get_customer_360(operator, new)
    assert page["identity_review"] == {"pending": True, "case_ids": [case["id"]]}

    actor = customer_context(old)
    application = service.create_application(actor, application_body(old), idempotency_key="reply-app").data["id"]
    service.withdraw_application(actor, application, {"reason_code": "fixture", "note": "已依您的要求取消"},
                                 expected_version=1, idempotency_key="reply-withdraw")
    assert pg.service().get_application(actor, application).data["withdrawal_note"] == "已依您的要求取消"


def test_restricted_handling_is_read_from_the_stored_clearance(pg, operator):
    customer = create_customer(pg.service(), operator, PROOF_A, "create-one").data["id"]
    application = pg.service().create_application(customer_context(customer), application_body(customer), idempotency_key="clearance-app").data["id"]
    clearance = str(uuid4())
    # M04 owns this row. M01 only keeps its reference and the decision it was told.
    pg.db.execute("""INSERT INTO aml.business_clearance
        (tenant_id,id,customer_id,application_id,decision,policy_version,decided_by,decided_at,valid_until,safe_reason_code)
        VALUES (%s,%s,%s,%s,'pending','fixture',%s,now(),now()+interval '1 day','fixture')""",
                  (TENANT, clearance, customer, application, SUPERVISOR))

    def shown():
        return pg.service().get_customer_360(operator, customer)["specialist_handling"]

    seen = [shown()]
    for sequence, decision in enumerate(("pending", "denied", "expired", "approved"), 1):
        M01EventConsumer(pg.service().repository, scope=WORKER).consume(incoming(
            "business_clearance.changed", "M04", "business_clearance", clearance, sequence, {
                "clearance_id": clearance, "application_id": application, "decision": decision, "expires_at": None}))
        seen.append(shown())
    assert seen == [False, True, True, True, False]


def test_a_shared_contact_needs_evidence_from_someone_other_than_the_reviewer(pg, operator, supervisor):
    old = create_customer(pg.service(), operator, PROOF_A, "create-old").data["id"]
    new = create_customer(pg.service(), operator, PROOF_B, "create-new").data["id"]
    [case] = pg.service().list_customer_merges(supervisor).data["items"]
    approve = {"decision": "approve", "reason_code": "本人驗證相符", "note": "兩人核對"}

    def deciding():
        """Both customers are free of contracts and money, so only the identity evidence is in question."""
        service = pg.service()
        for customer in (old, new):
            service.customer_sources.set(TENANT, customer, [
                SourceSnapshot(name, "available", None, []) for name in ("contracts", "finance")])
        return service

    with pytest.raises(ValidationError) as error:
        deciding().decide_customer_merge(supervisor, case["id"], {**approve, "evidence_asset_ids": [PROOF_A]},
                                         expected_version=1, idempotency_key="approve-alone")
    assert error.value.code == "sign_up_proof_not_evidence"
    assert pg.db.execute("SELECT count(*) FROM customer.customer_alias").fetchone() == (0,)
    assert pg.db.execute("SELECT status, version FROM customer.merge_case").fetchall() == [("proposed", 1)]

    added = pg.service().propose_customer_merge(operator, {
        "source_customer_id": new, "target_customer_id": old, "evidence_asset_ids": [MERGE_EVIDENCE], "reason_code": "網站身分驗證完成",
    }, idempotency_key="add-evidence").data
    assert (added["id"], added["version"]) == (case["id"], 2)
    view = pg.service().get_customer_merge(supervisor, case["id"]).data
    assert view["identity_evidence_required"] is False and [row["reason_code"] for row in view["statements"]] == ["網站身分驗證完成"]
    done = deciding().decide_customer_merge(supervisor, case["id"], approve, expected_version=2, idempotency_key="approve-second")
    assert done.data["status"] == "applied"
    assert [(row["role"], row["actor_id"], row["reason_code"], row["note"], row["evidence_asset_ids"])
            for row in pg.service().get_customer_merge(operator, case["id"]).data["statements"]] == [
        ("proposal", OPERATOR, "網站身分驗證完成", None, [MERGE_EVIDENCE]), ("review", SUPERVISOR, "本人驗證相符", "兩人核對", [])]
    with pytest.raises(psycopg.errors.CheckViolation):
        pg.db.execute("UPDATE customer.merge_case_statement SET reason_code='lost'")
    with psycopg.connect(pg.dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m01")
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (OTHER,))
        assert db.execute("SELECT * FROM customer.merge_case_statement").fetchall() == []


def test_a_stored_request_for_evidence_leaves_the_sign_up_proof_a_hint(pg, operator, supervisor):
    old = create_customer(pg.service(), operator, PROOF_A, "create-old").data["id"]
    new = create_customer(pg.service(), operator, PROOF_B, "create-new").data["id"]
    [case] = pg.service().list_customer_merges(supervisor).data["items"]

    def shown(merge_case=case["id"]):
        view = pg.service().get_customer_merge(operator, merge_case).data
        return view["status"], view["identity_evidence_required"], [row["role"] for row in view["statements"]]

    def propose(evidence, key):
        return pg.service().propose_customer_merge(operator, {
            "source_customer_id": new, "target_customer_id": old, "evidence_asset_ids": evidence, "reason_code": "網站身分驗證完成",
        }, idempotency_key=key).data

    assert shown() == ("proposed", True, [])
    pg.service().decide_customer_merge(supervisor, case["id"], {"decision": "request_changes", "reason_code": "無法確認本人"},
                                       expected_version=1, idempotency_key="ask-evidence")
    assert shown() == ("evidence_requested", True, ["review"])
    # The stored link names the proof each account signed up with. Neither one is about both accounts.
    for number, evidence in enumerate(([PROOF_B], [PROOF_A], [PROOF_B, MERGE_EVIDENCE])):
        with pytest.raises(ValidationError) as error:
            propose(evidence, f"hint-key-{number}")
        assert error.value.code == "sign_up_proof_not_evidence"
    assert shown() == ("evidence_requested", True, ["review"])
    assert pg.db.execute("SELECT count(*) FROM customer.merge_case").fetchone() == (1,)
    again = propose([MERGE_EVIDENCE], "real-evidence")
    assert again["id"] != case["id"] and shown(again["id"]) == ("proposed", False, ["proposal"])
    assert shown() == ("evidence_requested", True, ["review"])


@contextmanager
def _no_merge_writes(pg):
    """Check inserts and updates across both tenants, excluding the required failure audit."""
    tables = ("customer.customer", "customer.external_identity", "customer.merge_case",
              "customer.merge_case_statement", "customer.merge_case_evidence", "customer.merge_link_hold", "customer.customer_alias",
              "core.outbox", "core.inbox", "core.idempotency_record", "customer.command_response")

    def snapshot():
        return {table: pg.db.execute(sql.SQL("SELECT xmin::text, ctid::text FROM {} ORDER BY ctid").format(
            sql.Identifier(*table.split(".")))).fetchall() for table in tables}

    before = snapshot()
    yield
    assert snapshot() == before


def test_a_stored_link_conflict_with_a_sign_up_proof_still_requires_identity_evidence(pg, operator, supervisor):
    old = create_customer(pg.service(), operator, PROOF_A, "create-old").data["id"]
    new = create_customer(pg.service(), operator, PROOF_B, "create-new").data["id"]
    [original] = pg.service().list_customer_merges(supervisor).data["items"]
    case_id = original["id"]
    pg.service().decide_customer_merge(supervisor, case_id, {"decision": "request_changes", "reason_code": "無法確認本人"},
                                       expected_version=1, idempotency_key="ask-evidence-link")
    assert pg.db.execute("SELECT status, version FROM customer.merge_case").fetchall() == [("rejected", 2)]
    for customer, proof in ((new, PROOF_A), (old, PROOF_B)):
        before = _counts(pg.db)
        for _ in range(2):
            with pytest.raises(ConflictError) as error:
                pg.service().link_external_identity(
                    operator, customer, {"provider": "legendflow", "verified_proof_ref": proof},
                    expected_version=1, idempotency_key="conflict-" + proof,
                )
            assert error.value.code == "identity_link_conflict"
        assert tuple(a - b for a, b in zip(_counts(pg.db), before)) == (0, 0, 0, 0, 0, 0, 1, 0, 1, 1)
        assert pg.service().get_customer_360(operator, customer)["identity_review"] == {"pending": True, "case_ids": [case_id]}
    assert pg.db.execute("SELECT status, version FROM customer.merge_case").fetchall() == [("rejected", 2)]
    view = pg.service().get_customer_merge(supervisor, case_id).data
    assert (view["status"], view["identity_evidence_required"]) == ("evidence_requested", True)
    assert [row["role"] for row in view["statements"]] == ["review"]

    proposal = {"source_customer_id": new, "target_customer_id": old,
                "evidence_asset_ids": [MERGE_EVIDENCE], "reason_code": "網站身分驗證完成"}
    approve = {"decision": "approve", "reason_code": "本人驗證相符"}
    other = replace(operator, tenant_id=OTHER)
    with _no_merge_writes(pg), pytest.raises(NotFoundError):
        pg.service().link_external_identity(other, new, {"provider": "legendflow", "verified_proof_ref": PROOF_A},
                                            expected_version=1, idempotency_key="link-other")
    with _no_merge_writes(pg), pytest.raises(NotFoundError):
        pg.service().propose_customer_merge(other, proposal, idempotency_key="other-tenant")
    with _no_merge_writes(pg), pytest.raises(NotFoundError):
        pg.service().get_customer_merge(other, case_id)

    added = pg.service().propose_customer_merge(operator, proposal, idempotency_key="add-evidence").data
    assert added["id"] != case_id and added["version"] == 1
    with _no_merge_writes(pg):
        replay = pg.service().propose_customer_merge(operator, proposal, idempotency_key="add-evidence")
        assert replay.idempotency_replayed and replay.data == added
    with _no_merge_writes(pg), pytest.raises(NotFoundError):
        pg.service().decide_customer_merge(replace(supervisor, tenant_id=OTHER), added["id"], approve,
                                           expected_version=1, idempotency_key="other-decision")
    with _no_merge_writes(pg), pytest.raises(ValidationError) as error:
        pg.service().decide_customer_merge(supervisor, added["id"], {**approve, "evidence_asset_ids": [PROOF_B]},
                                           expected_version=1, idempotency_key="invalid-review")
    assert error.value.code == "sign_up_proof_not_evidence"
    service = pg.service()
    for customer in (old, new):
        service.customer_sources.set(TENANT, customer, [
            SourceSnapshot(name, "available", None, []) for name in ("contracts", "finance")])
    done = service.decide_customer_merge(supervisor, added["id"], approve, expected_version=1, idempotency_key="approve-final")
    assert done.data["status"] == "applied"
    assert pg.db.execute("SELECT count(*) FROM customer.customer_alias").fetchone() == (1,)


@pytest.mark.parametrize("mixed", [False, True])
def test_legacy_link_proposal_cannot_supply_identity_evidence(pg, operator, supervisor, mixed):
    """Persist the old statement shape with the production repository, then reopen the service."""
    old = create_customer(pg.service(), operator, PROOF_A, "legacy-old").data["id"]
    new = create_customer(pg.service(), operator, PROOF_B, "legacy-new").data["id"]
    [case] = pg.service().list_customer_merges(supervisor).data["items"]

    original = [PROOF_B, MERGE_EVIDENCE] if mixed else [PROOF_B]

    def legacy(state):
        row = state.merge_cases[TENANT, case["id"]]
        row.reason_code = "external_subject_conflict"
        row.evidence_asset_ids = original
        row.statements.append(MergeStatement("proposal", OPERATOR, row.reason_code, None, original, NOW))
        row.version += 1

    pg.service().repository.atomic(legacy, scope=Scope.of(operator))
    service = pg.service()
    for customer in (old, new):
        service.customer_sources.set(TENANT, customer, [
            SourceSnapshot(name, "available", None, []) for name in ("contracts", "finance")])
    view = service.get_customer_merge(supervisor, case["id"]).data
    assert view["identity_evidence_required"] and view["statements"][0]["evidence_asset_ids"] == []
    approve = {"decision": "approve", "reason_code": "覆核"}
    with _no_merge_writes(pg), pytest.raises(ValidationError) as error:
        service.decide_customer_merge(supervisor, case["id"], approve, expected_version=2, idempotency_key="legacy-denied")
    assert error.value.code == "identity_evidence_required"
    added = service.propose_customer_merge(_reviewer(CUSTOMER_ACTOR_A, "cms_operator", "cms_supervisor"), {
        "source_customer_id": new, "target_customer_id": old, "evidence_asset_ids": [MERGE_EVIDENCE],
        "reason_code": "網站身分驗證完成",
    }, idempotency_key="legacy-supplement").data
    assert (added["id"], added["version"]) == (case["id"], 3)
    view = service.get_customer_merge(supervisor, case["id"]).data
    assert not view["identity_evidence_required"]
    assert [row["evidence_asset_ids"] for row in view["statements"]] == [[], [MERGE_EVIDENCE]]
    for actor in (OPERATOR, CUSTOMER_ACTOR_A):
        with _no_merge_writes(pg), pytest.raises(ForbiddenError) as error:
            service.decide_customer_merge(_reviewer(actor, "cms_operator", "cms_supervisor"), case["id"], approve,
                                          expected_version=3, idempotency_key="legacy-maker-" + actor)
        assert error.value.code == "maker_checker_violation"
    done = service.decide_customer_merge(supervisor, case["id"], approve, expected_version=3, idempotency_key="legacy-done")
    assert done.data["status"] == "applied"
    assert pg.db.execute("SELECT evidence_asset_ids FROM customer.merge_case_statement ORDER BY ordinal").fetchall() == [
        (original,), ([MERGE_EVIDENCE],), ([],)]


def test_a_question_left_by_a_cancelled_application_is_persistent_until_it_is_answered(pg, operator):
    customer = create_customer(pg.service(), operator, PROOF_A, "doubt-create").data["id"]

    def apply(intent, key):
        body = {**application_body(customer), "intent": intent}
        return pg.service().create_application(customer_context(customer), body, idempotency_key=key).data["id"]

    def accept(key, version=1):
        return pg.service().complete_registration_review(
            operator, RID, {"conclusion": "accepted"}, expected_version=version, idempotency_key=key)

    first = apply("new", "doubt-application-1")
    _ingest(pg.service(), _body(1))
    assert accept("doubt-accept-1").status == 201
    asked = pg.service().request_legendflow_correction(
        operator, RID, dict(requested_fields=["answers_version"], reason_code="fixture"), expected_version=1, idempotency_key="doubt-ask").data
    pg.service().withdraw_application(customer_context(customer), first, {"reason_code": "fixture"},
                                      expected_version=1, idempotency_key="doubt-withdraw")
    second = apply("renewal", "doubt-application-2")
    pg.db.execute("UPDATE customer.application SET kyc_status='approved' WHERE id=%s", (second,))
    assert pg.service().get_application(operator, second).data["kyc_status"] == "refresh_required"
    view = pg.service().get_registration_review(operator, RID).data
    assert (view["review_state"], [row["correction_request_id"] for row in view["doubts"]]) == ("doubt_unresolved", [asked["id"]])
    with pytest.raises(ConflictError) as error:
        accept("doubt-accept-2")
    assert error.value.code == "correction_awaiting_new_version"
    _ingest(pg.service(), dict(_body(2), answers_version="changed", answer_snapshot_asset_id=PROOF_B))
    assert pg.service().get_application(operator, second).data["kyc_status"] == "refresh_required"
    assert accept("doubt-accept-3", 2).status == 201
    assert pg.service().get_application(operator, second).data["kyc_status"] == "approved"
    assert pg.service().get_registration_review(operator, RID).data["review_state"] == "checked"
    # The index still refuses a second acceptance of one version.
    with pytest.raises(psycopg.errors.UniqueViolation):
        pg.db.execute("""INSERT INTO customer.registration_review
            SELECT tenant_id, gen_random_uuid(), registration_id, registration_version, reviewer_id, conclusion, item_codes,
                   reason_code, ruleset_version, created_at FROM customer.registration_review LIMIT 1""")


def test_a_company_return_is_persistent_and_asks_once(pg, operator):
    customer = create_customer(pg.service(), operator, PROOF_A, "return-create").data["id"]
    contracts = replace(ADAPTER, roles=frozenset(), scopes=frozenset({"m01:company_return"}))

    def at(minutes):
        service = pg.service()
        service._clock = lambda: NOW + timedelta(minutes=minutes)
        return service

    def apply(intent):
        body = {**application_body(customer), "intent": intent}
        application = pg.service().create_application(customer_context(customer), body, idempotency_key="return-" + intent).data["id"]
        pg.db.execute("UPDATE customer.application SET kyc_status='approved' WHERE id=%s", (application,))
        return application

    def back(minutes, application, *fields, decision=None):
        return at(minutes).request_correction_for_company_return(contracts, application, {
            "decision_id": decision or str(uuid4()), "decided_at": (NOW + timedelta(minutes=minutes)).isoformat(),
            "correction_items": ["customer_data", "suitability"], "requested_fields": list(fields)})

    def accept(version):
        return at(version * 10).complete_registration_review(
            operator, RID, {"conclusion": "accepted"}, expected_version=version, idempotency_key=f"return-accept-{version}")

    def kyc(application):
        return pg.service().get_application(operator, application).data["kyc_status"]

    first = apply("new")
    assert back(1, first, "phone").data["held_reason"] == "no_registration"
    assert kyc(first) == "refresh_required"
    _ingest(at(10), _body(1))
    assert accept(1).status == 201 and kyc(first) == "approved"

    decision = str(uuid4())
    done = back(11, first, "answers_version", decision=decision)
    assert (done.status, done.data["state"]) == (202, "correction_requested")
    assert back(12, first, "answers_version", decision=decision).data == done.data
    # The receipt can expire. The unique decision still finds the first result.
    pg.db.execute("SET session_replication_role = replica")
    pg.db.execute("DELETE FROM customer.command_response")
    pg.db.execute("DELETE FROM core.idempotency_record")
    pg.db.execute("SET session_replication_role = DEFAULT")
    assert back(13, first, "answers_version", decision=decision).data == done.data
    assert back(14, first, "answers_version").data["correction_request_id"] == done.data["correction_request_id"]
    assert pg.db.execute("SELECT count(*), count(DISTINCT correction_id) FROM customer.m01_job").fetchone() == (1, 1)
    assert pg.db.execute("SELECT payload->>'reason_code' FROM customer.m01_job").fetchone() == ("company_return_customer_data",)
    assert kyc(first) == "refresh_required"

    version = pg.service().get_application(operator, first).data["version"]
    pg.service().withdraw_application(customer_context(customer), first, {"reason_code": "fixture"},
                                      expected_version=version, idempotency_key="return-withdraw")
    second = apply("renewal")
    assert kyc(second) == "refresh_required"
    with pytest.raises(ConflictError) as error:
        accept(1)
    assert error.value.code == "correction_awaiting_new_version"
    _ingest(at(20), dict(_body(2), answers_version="changed", answer_snapshot_asset_id=PROOF_B))
    assert accept(2).status == 201 and kyc(second) == "approved"

    assert pg.db.execute("SELECT count(*) FROM customer.company_return").fetchone() == (3,)
    with pytest.raises(psycopg.errors.CheckViolation):
        pg.db.execute("UPDATE customer.company_return SET item_codes='[\"lost\"]'")
    with psycopg.connect(pg.dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m01")
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (OTHER,))
        assert db.execute("SELECT * FROM customer.company_return").fetchall() == []


def test_a_late_conflict_is_stored_with_the_version_it_contradicts(pg, operator):
    first, second = _body(1), _body(2)
    repeated = dict(first, event_id=str(uuid4()))
    for body in (first, repeated, second):
        _ingest(pg.service(), body)
    for late in (dict(first, answers_version="changed"), dict(repeated, answers_version="changed", event_version=3),
                 dict(first, answers_version="other", event_id=str(uuid4()))):
        with pytest.raises(ConflictError):
            _ingest(pg.service(), late)
    assert pg.db.execute("SELECT kept_version FROM customer.registration_conflict").fetchall() == [(1,)] * 3
    assert pg.service().get_registration_review(operator, RID).data["blockers"] == []
    assert pg.service().complete_registration_review(
        operator, RID, {"conclusion": "accepted"}, expected_version=2, idempotency_key="late-accept").status == 201
    with pytest.raises(ConflictError):
        _ingest(pg.service(), dict(first, event_version=2))  # Version 2 with the content of version 1.
    assert pg.db.execute("SELECT max(kept_version) FROM customer.registration_conflict").fetchone() == (2,)
    assert pg.db.execute("SELECT event_version FROM customer.registration_event ORDER BY 1").fetchall() == [(1,), (1,), (2,)]


def test_revised_terms_and_the_next_signature_are_persistent(pg, operator):
    customer = create_customer(pg.service(), operator, PROOF_A, "revise-create").data["id"]
    actor, body = customer_context(customer), application_body(customer)
    application = pg.service().create_application(actor, body, idempotency_key="revise-draft").data["id"]

    def consume(*event):
        return M01EventConsumer(pg.service().repository, scope=WORKER).consume(incoming(*event)).result_code

    def signed(sequence):
        signature = str(uuid4())
        pg.db.execute("""INSERT INTO contract.customer_signature
                         (tenant_id,id,application_id,package_version_id,customer_id,content_sha256,signed_file_sha256,
                          signed_asset_id,provider,provider_transaction_id,assurance_level,customer_signed_at,evidence_asset_id)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'fixture',%s,'aal2',%s,%s)""",
                      (TENANT, signature, application, PACKAGE, customer, "a"*64, "a"*64, PROOF_A, signature, NOW, PROOF_A))
        return signature, consume("application.customer_signed", "M02", "application", application, sequence, {
            "application_id": application, "customer_signature_id": signature, "package_version_id": PACKAGE,
            "document_sha256": "a"*64, "customer_signed_at": NOW.isoformat()})

    def returned(sequence):
        return consume("application.company_decided", "M02", "application", application, sequence, {
            "application_id": application, "acceptance_id": str(uuid4()), "decision": "request_changes", "contract_id": None})

    def stored():
        return pg.db.execute("""SELECT status, version, customer_signature_id::text, suitability_status, kyc_status, service_selections
                                FROM customer.application WHERE id=%s""", (application,)).fetchone()

    first, code = signed(1)
    assert code == "customer_signature_applied"
    pg.db.execute("UPDATE customer.application SET kyc_status='approved', suitability_status='suitable' WHERE id=%s", (application,))
    assert returned(2) == "company_decision_applied"
    selections = [dict(body["service_selections"][0], offer_version="synthetic-v2")]
    change = {"package_version_id": PACKAGE, "service_selections": selections}
    version = stored()[1]
    with pytest.raises(StaleVersionError):
        pg.service().revise_application(actor, application, change, expected_version=version - 1, idempotency_key="revise-stale")
    with pytest.raises(ForbiddenError):
        pg.service().revise_application(operator, application, change, expected_version=version, idempotency_key="revise-staff")
    with pytest.raises(NotFoundError):
        pg.service().revise_application(customer_context(str(uuid4())), application, change, expected_version=version, idempotency_key="revise-other")
    done = pg.service().revise_application(actor, application, change, expected_version=version, idempotency_key="revise-once")
    # A restarted service answers the same request from its receipt.
    again = pg.service().revise_application(actor, application, change, expected_version=version, idempotency_key="revise-once")
    assert (again.data, again.idempotency_replayed) == (done.data, True)
    assert stored() == ("draft", version + 1, None, "pending", "approved", selections)
    assert pg.db.execute("SELECT count(*) FROM core.outbox WHERE event_type='application.revised'").fetchone() == (1,)

    second, code = signed(3)
    assert (code, second != first) == ("customer_signature_applied", True)
    assert returned(4) == "company_decision_applied"
    third, code = signed(5)  # The same terms again need no revision.
    assert code == "customer_signature_replaced"
    assert stored()[:1] + stored()[2:3] == ("customer_signed", third)
