"""UX5-DELIVERY-DEV-8: single-process PostgreSQL composition coverage.

Disposable PostgreSQL 16+ only (pgserver, falling back to a native
``/usr/lib/postgresql/*/bin`` toolchain). ``NOT RUN`` (hard pytest failure,
not a silent skip) when neither is available, so a missing toolchain can
never read as a passing suite. All channel/entitlement/publication ports
stay the same synthetic fakes every other M09 test uses -- only the
repository is real; see ``tests/modules/legendflow_delivery/README.md`` for
what this proves and does not prove.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
from uuid import uuid4, uuid5

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
import pytest

from conftest import (
    FixedClock, ENTITLEMENT_A1, HMAC_KEY, MEMBER_A, MEMBER_B, NOW, OPERATOR, PUBLICATION_X, RECIPIENT_A1, REPORT_VERSION_X,
    SERVICE_AGENT, SIGNATURE_X, SUPERVISOR, TENANT, WEBHOOK_KEY_ID, WEBHOOK_SECRET,
)
from modules.legendflow_delivery.composition import M09Host, configured_repository
from modules.legendflow_delivery.domain import ActorContext, DependencyUnavailableError, StaleVersionError, wire_time
from modules.legendflow_delivery.ports import (
    EntitlementStatus, FakeChannelProofPort, FakeChannelSendPort, FakeEntitlementPort, FakeIntegrationKeyPort,
    FakePublicationPort, FakePublicationRecipientPort, FakeReportAccessPort, IntegrationKey, PublicationSnapshot, RecipientSnapshot,
)
from modules.legendflow_delivery.postgres_repository import PostgresRepository
from modules.legendflow_delivery.service import _RECIPIENT_NAMESPACE_ACTOR

DB = Path(__file__).resolve().parents[3] / "database"
SCHEMA = [*sorted((DB / "migrations").glob("*.sql")), DB / "proposals/ux-v5/delivery/persistence.sql"]
RECIPIENT_B = "30000000-0000-0000-0000-000000000002"
ENTITLEMENT_B = "40000000-0000-0000-0000-000000000002"


def binaries() -> Path | None:
    try:
        import pgserver

        return Path(pgserver.__file__).parent / "pginstall" / "bin"
    except ImportError:
        pass
    paths = sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True)
    return paths[0] if paths else None


@contextmanager
def _cluster():
    with TemporaryDirectory(prefix="m09-persistent-") as root:
        bindir = binaries()
        if bindir is None or not (bindir / "postgres").is_file():
            pytest.fail("NOT RUN: disposable PostgreSQL 16+ (native or pgserver) is required")
        try:
            import pgserver

            with pgserver.get_server(str(Path(root) / "data"), cleanup_mode="delete") as server:
                yield server.get_uri()
            return
        except ImportError:
            pass
        import os

        data = Path(root) / "data"
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        subprocess.run([bindir / "initdb", "-D", str(data), "-U", "postgres", "-A", "trust", "-E", "UTF8"], check=True, env=env)
        ctl = [str(bindir / "pg_ctl"), "-D", str(data), "-w"]
        subprocess.run([*ctl, "-o", f"-h '' -k {root}", "-l", str(data / "log"), "start"], check=True, env=env)
        try:
            yield make_conninfo(host=root, user="postgres", dbname="postgres")
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], check=True, env=env)


def _seed_upstream(db) -> None:
    """A real publication.publication / publication.recipient row.

    M09 is downstream of the full M05-M08 signing pipeline; fabricating a
    real, trigger-validated chain all the way from a research candidate is
    out of this card's scope (M09's own persistence, not the upstream
    pipeline's schema). ``session_replication_role=replica`` bypasses
    triggers ONLY for these upstream rows -- exactly standing in for
    what ``FakePublicationPort``/``FakePublicationRecipientPort`` already
    represent in every other M09 test. Every M09-owned write in this test
    file runs with full triggers, FKs and RLS under the non-privileged
    ``fixture_m09`` role -- no bypass there.
    """
    db.execute("INSERT INTO core.tenant (id, code) VALUES (%s, 'ux5-delivery-dev-8')", (TENANT,))
    for actor_id, kind in (
        (str(uuid5(_RECIPIENT_NAMESPACE_ACTOR, WEBHOOK_KEY_ID)), "service"),
        ("00000000-0000-0000-0000-000000000001", "service"), (MEMBER_A, "human"), (MEMBER_B, "human"),
        (OPERATOR, "human"), (SUPERVISOR, "human"), (SERVICE_AGENT, "human"),
    ):
        db.execute(
            "INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label) VALUES (%s,%s,%s,%s,'fixture')",
            (TENANT, actor_id, actor_id, kind),
        )
    for member in (MEMBER_A, MEMBER_B):
        db.execute("INSERT INTO customer.customer (tenant_id, id) VALUES (%s, %s)", (TENANT, member))
    db.execute(
        "INSERT INTO core.retention_policy (tenant_id, id, policy_code, policy_version, trigger_event) VALUES (%s,%s,'m09_fixture',1,'report_provided')",
        (TENANT, "72000000-0000-0000-0000-000000000001"),
    )
    db.execute(
        """
        INSERT INTO core.object_asset (tenant_id, id, storage_key, object_version, sha256, byte_length, media_type, classification, key_ref, retention_policy_id)
        VALUES (%s, %s, 'm09/fixture/rendered', '1', %s, 10, 'text/plain', 'personal', 'kms-ref-1', %s)
        """,
        # dispatch_publication sets Delivery.rendered_asset_id = snapshot.report_version_id.
        (TENANT, REPORT_VERSION_X, "a" * 64, "72000000-0000-0000-0000-000000000001"),
    )
    db.execute(
        "INSERT INTO core.object_asset (tenant_id, id, storage_key, object_version, sha256, byte_length, media_type, classification, key_ref, retention_policy_id) "
        "VALUES (%s, %s, 'm09/fixture/receipt', '1', %s, 10, 'text/plain', 'personal', 'kms-ref-2', %s)",
        (TENANT, "71000000-0000-0000-0000-000000000001", "b" * 64, "72000000-0000-0000-0000-000000000001"),
    )
    db.execute("SET session_replication_role = replica")
    try:
        db.execute(
            """
            INSERT INTO publication.publication (tenant_id, id, recommendation_version_id, signature_id, bundle_sha256, queued_at, published_at, expires_at, status)
            VALUES (%s, %s, %s, %s, %s, now(), now(), %s, 'published')
            """,
            (TENANT, PUBLICATION_X, "83000000-0000-0000-0000-000000000001", SIGNATURE_X, "c" * 64, NOW.replace(year=NOW.year + 1)),
        )
        db.execute(
            """
            INSERT INTO publication.recipient (tenant_id, id, snapshot_id, customer_id, entitlement_id, entitlement_version, eligibility_reason)
            VALUES (%s, %s, %s, %s, %s, 1, 'active_entitlement')
            """,
            (TENANT, RECIPIENT_A1, "32000000-0000-0000-0000-000000000001", MEMBER_A, ENTITLEMENT_A1),
        )
        db.execute(
            """
            INSERT INTO publication.recipient (tenant_id, id, snapshot_id, customer_id, entitlement_id, entitlement_version, eligibility_reason)
            VALUES (%s, %s, %s, %s, %s, 1, 'active_entitlement')
            """,
            (TENANT, RECIPIENT_B, "32000000-0000-0000-0000-000000000001", MEMBER_B, ENTITLEMENT_B),
        )
    finally:
        db.execute("RESET session_replication_role")


@pytest.fixture(scope="module")
def cluster():
    """Migrations + proposal + roles + the upstream seed, applied once per module.

    Each test below clones this already-seeded database (``CREATE DATABASE
    ... TEMPLATE ...``) instead of re-running ``initdb``/migrations/seed per
    test -- the same isolation-without-the-startup-cost pattern used by the
    sibling UX5-DECISION-DEV-5/UX5-OPS-DEV-22 PostgreSQL test suites.
    """
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True, row_factory=dict_row) as db:
            assert db.info.server_version >= 160000
            for path in SCHEMA:
                db.execute(path.read_text(encoding="utf-8"))
            with db.transaction():
                db.execute("CREATE ROLE fixture_m09 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m09")
                db.execute("CREATE ROLE fixture_unrelated LOGIN NOSUPERUSER NOBYPASSRLS")
                _seed_upstream(db)
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "m09_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(uri, dbname=name, autocommit=True, row_factory=dict_row) as db:
        yield SimpleNamespace(
            db=db, dsn=make_conninfo(uri, user="fixture_m09", dbname=name),
            unrelated_dsn=make_conninfo(uri, user="fixture_unrelated", dbname=name),
            superuser_dsn=make_conninfo(uri, dbname=name),
        )


def _host(dsn: str, *, channel_send: FakeChannelSendPort | None = None) -> M09Host:
    publications = FakePublicationPort()
    publications.register(TENANT, PublicationSnapshot(
        publication_id=PUBLICATION_X, report_version_id=REPORT_VERSION_X, signature_id=SIGNATURE_X,
        recommendation_series_id="a" * 8 + "-0000-0000-0000-000000000000",
        recommendation_version_id="83000000-0000-0000-0000-000000000001",
        action="entry", approved_text="合成核定文案", body_sha256="a" * 64,
        report_version_ids=(REPORT_VERSION_X,), published_at=NOW, valid_until=NOW.replace(year=NOW.year + 1),
    ))
    recipients = FakePublicationRecipientPort()
    recipients.set(TENANT, PUBLICATION_X, [RecipientSnapshot(RECIPIENT_A1, MEMBER_A, ENTITLEMENT_A1, 1, "active_entitlement")])
    entitlements = FakeEntitlementPort()
    entitlements.set(TENANT, EntitlementStatus(
        entitlement_id=ENTITLEMENT_A1, customer_id=MEMBER_A, state="active",
        decision_id="d" * 8 + "-0000-0000-0000-000000000000", valid_until=NOW.replace(year=NOW.year + 1),
    ))
    report_access = FakeReportAccessPort()
    report_access.register(TENANT, REPORT_VERSION_X, "a" * 64)
    integration_keys = FakeIntegrationKeyPort()
    integration_keys.register(IntegrationKey(key_id=WEBHOOK_KEY_ID, tenant_id=TENANT, secret=WEBHOOK_SECRET, provider="legendflow"))
    return M09Host(
        repository=configured_repository(dsn), publications=publications, recipients=recipients,
        entitlements=entitlements, report_access=report_access, channel_proof=FakeChannelProofPort(),
        channel_send=channel_send or FakeChannelSendPort(), integration_keys=integration_keys, hmac_key=HMAC_KEY,
        clock=FixedClock(),
    )


def test_missing_dsn_rejected_without_memory_fallback():
    with pytest.raises(RuntimeError, match="DSN"):
        configured_repository("")


@pytest.mark.parametrize("role", ["postgres", "fixture_unrelated"])
def test_wrong_role_rejected_without_memory_fallback(pg, role):
    dsn = pg.superuser_dsn if role == "postgres" else pg.unrelated_dsn
    with pytest.raises(RuntimeError):
        PostgresRepository(dsn)


def test_dispatch_and_member_feed_round_trip_through_real_postgres(pg):
    host = _host(pg.dsn)
    service = host.service(environment="test")
    summary = service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id="c0000000-0000-0000-0000-000000000001")
    assert (summary.created, summary.suppressed, summary.skipped_existing) == (1, 0, 0)

    member = ActorContext(TENANT, MEMBER_A, frozenset({"member"}), principal_type="customer", customer_id=MEMBER_A, purpose="self_service")
    feed = service.get_member_feed(member)
    assert feed.data["items"][0]["publication_id"] == PUBLICATION_X

    rows = pg.db.execute("SELECT customer_id, status FROM delivery.message WHERE tenant_id=%s", (TENANT,)).fetchall()
    assert [(str(row["customer_id"]), row["status"]) for row in rows] == [(MEMBER_A, "queued")]
    jobs = pg.db.execute("SELECT status FROM delivery.dispatch_job WHERE tenant_id=%s", (TENANT,)).fetchall()
    assert [row["status"] for row in jobs] == ["pending"]


def test_concurrent_same_idempotency_key_single_effect(pg):
    host = _host(pg.dsn)
    service = host.service(environment="test")
    service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id="c0000000-0000-0000-0000-000000000001")
    delivery_id = pg.db.execute("SELECT id FROM delivery.message WHERE tenant_id=%s", (TENANT,)).fetchone()["id"]

    operator = ActorContext(TENANT, OPERATOR, frozenset({"delivery_operator"}), principal_type="staff")
    barrier = threading.Barrier(2)

    def call(index):
        independent = _host(pg.dsn).service(environment="test")
        barrier.wait(timeout=10)
        response = independent.reconcile_delivery(
            operator, str(delivery_id), {"reason_code": "race"}, expected_version=1,
            idempotency_key="race-key-0001", correlation_id=f"c000000{index}-0000-0000-0000-000000000002",
        )
        return "ok", response.idempotency_replayed, response.data

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(call, range(2)))
    assert results[0][2] == results[1][2]
    assert sorted(r[0] for r in results) == ["ok", "ok"]
    assert sorted(r[1] for r in results) == [False, True]
    attempts = pg.db.execute("SELECT count(*) AS n FROM delivery.attempt WHERE tenant_id=%s", (TENANT,)).fetchone()["n"]
    assert attempts == 1
    assert _counts(pg)["core.idempotency_record"] == 1
    audits = pg.db.execute(
        "SELECT a.resource_id, a.redacted_changes FROM core.audit_event a "
        "JOIN delivery.audit_link l USING (tenant_id,id) WHERE a.action='reconcile_delivery'"
    ).fetchall()
    assert len(audits) == 1
    assert audits[0]["resource_id"] == delivery_id
    assert audits[0]["redacted_changes"]["reason_code"] == "race"


def test_different_payload_same_key_is_a_conflict(pg):
    host = _host(pg.dsn)
    service = host.service(environment="test")
    service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id="c0000000-0000-0000-0000-000000000001")
    delivery_id = pg.db.execute("SELECT id FROM delivery.message WHERE tenant_id=%s", (TENANT,)).fetchone()["id"]
    operator = ActorContext(TENANT, OPERATOR, frozenset({"delivery_operator"}), principal_type="staff")

    service.reconcile_delivery(operator, str(delivery_id), {"reason_code": "first"}, expected_version=1,
                                idempotency_key="conflict-key", correlation_id="c0000000-0000-0000-0000-000000000003")
    from modules.legendflow_delivery.domain import ConflictError
    with pytest.raises(ConflictError):
        service.reconcile_delivery(operator, str(delivery_id), {"reason_code": "second"}, expected_version=1,
                                    idempotency_key="conflict-key", correlation_id="c0000000-0000-0000-0000-000000000004")


def test_version_conflict_rejected(pg):
    host = _host(pg.dsn)
    service = host.service(environment="test")
    service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id="c0000000-0000-0000-0000-000000000001")
    delivery_id = pg.db.execute("SELECT id FROM delivery.message WHERE tenant_id=%s", (TENANT,)).fetchone()["id"]
    operator = ActorContext(TENANT, OPERATOR, frozenset({"delivery_operator"}), principal_type="staff")

    service.reconcile_delivery(operator, str(delivery_id), {"reason_code": "winner"}, expected_version=1,
                                idempotency_key="winner-key", correlation_id="c0000000-0000-0000-0000-000000000005")
    with pytest.raises(StaleVersionError):
        service.reconcile_delivery(operator, str(delivery_id), {"reason_code": "loser"}, expected_version=1,
                                    idempotency_key="loser-key", correlation_id="c0000000-0000-0000-0000-000000000006")


def test_cross_tenant_isolation_with_nonprivileged_role(pg):
    other_tenant = "10000000-0000-0000-0000-000000000099"
    pg.db.execute("INSERT INTO core.tenant (id, code) VALUES (%s, 'other-tenant')", (other_tenant,))
    pg.db.execute(
        "INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label) VALUES (%s,%s,%s,'human','fixture')",
        (other_tenant, OPERATOR, OPERATOR),
    )
    host = _host(pg.dsn)
    service = host.service(environment="test")
    service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id="c0000000-0000-0000-0000-000000000001")

    operator = ActorContext(other_tenant, OPERATOR, frozenset({"delivery_operator"}), principal_type="staff")
    page = service.list_deliveries(operator)
    assert page.data["items"] == []

    with psycopg.connect(pg.dsn) as direct:
        assert direct.execute("""
            SELECT NOT rolsuper AND NOT rolbypassrls AND row_security_active('delivery.message')
            FROM pg_roles WHERE rolname=current_user
        """).fetchone()[0]
        direct.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT,))
        assert direct.execute("SELECT count(*) FROM delivery.message").fetchone()[0] == 1
        direct.execute("SELECT set_config('app.tenant_id', %s, true)", (other_tenant,))
        for table in ("delivery.message", "delivery.dispatch_job", "delivery.publication_projection", "core.outbox"):
            assert direct.execute(sql.SQL("SELECT count(*) FROM {}").format(
                sql.Identifier(*table.split(".")))).fetchone()[0] == 0
        assert direct.execute("UPDATE delivery.message SET status='failed'").rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            direct.execute("INSERT INTO delivery.webhook_nonce VALUES (%s, 'fixture', 'denied', now())", (TENANT,))


def test_unrelated_role_has_no_grant_at_all(pg):
    with psycopg.connect(pg.unrelated_dsn) as direct:
        direct.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            direct.execute("SELECT * FROM delivery.message")


def test_persistent_consumer_requires_a_tenant_from_the_subscription(pg):
    from workers.tasks.legendflow_delivery.consumer import M09EventConsumer

    host = _host(pg.dsn)
    with pytest.raises(RuntimeError, match="tenant"):
        host.consumer(environment="test")
    with pytest.raises(RuntimeError, match="tenant"):
        M09EventConsumer(host.repository, host.service(environment="test"))
    assert _counts(pg)["core.inbox"] == 0


def test_consumer_rejects_another_subscription_before_reading_or_calling_ports(pg):
    from unittest.mock import Mock
    from modules.legendflow_delivery.domain import ValidationError

    host = _host(pg.dsn)
    host.publications.get = Mock(wraps=host.publications.get)
    consumer = host.consumer(tenant_id=str(uuid4()), environment="test")
    before = _counts(pg)
    with pytest.raises(ValidationError) as error:
        consumer.consume(_created())
    assert error.value.code == "event_scope_mismatch"
    assert _counts(pg) == before
    host.publications.get.assert_not_called()
    assert host.consumer(tenant_id=TENANT, environment="test").consume(_created()).status == "applied"
    assert _counts(pg)["core.inbox"] == 1


def _created():
    from test_contract_worker_http import _envelope

    return _envelope("publication.created", "publication", PUBLICATION_X, {
        "publication_id": PUBLICATION_X, "report_version_id": REPORT_VERSION_X,
        "signature_id": SIGNATURE_X, "audience_snapshot_id": "32000000-0000-0000-0000-000000000001",
        "bundle_manifest_sha256": "c" * 64, "valid_until": "2027-11-23T01:02:03Z",
    })


def _break_commit(pg, table):
    # An initially deferred trigger runs after the unit has flushed every row.
    # nextval survives rollback, proving the injected failure actually ran.
    assert table in {"inbox", "idempotency_record", "outbox"}
    pg.db.execute(f"""
        CREATE SEQUENCE delivery.failure_probe;
        GRANT USAGE ON SEQUENCE delivery.failure_probe TO longhao_m09;
        CREATE FUNCTION delivery.fail_commit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          PERFORM nextval('delivery.failure_probe');
          RAISE EXCEPTION 'injected at commit';
        END $$;
        CREATE CONSTRAINT TRIGGER fail_commit AFTER INSERT ON core.{table}
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION delivery.fail_commit();
    """)


def _counts(pg):
    return {table: pg.db.execute(sql.SQL("SELECT count(*) AS n FROM {}").format(
        sql.Identifier(*table.split(".")))).fetchone()["n"] for table in (
        "delivery.message", "delivery.publication_projection", "delivery.dispatch_job", "delivery.attempt",
        "delivery.receipt", "delivery.webhook_nonce", "delivery.audit_link", "core.idempotency_record",
        "core.inbox", "core.audit_event", "core.outbox",
    )}


def test_consume_commit_failure_leaves_no_fanout(pg):
    host = _host(pg.dsn)
    consumer = host.consumer(tenant_id=TENANT, environment="test")
    before = _counts(pg)
    _break_commit(pg, "inbox")
    with pytest.raises(DependencyUnavailableError):
        consumer.consume(_created())
    assert pg.db.execute("SELECT is_called FROM delivery.failure_probe").fetchone()["is_called"]
    assert _counts(pg) == before
    pg.db.execute("DROP TRIGGER fail_commit ON core.inbox")
    assert consumer.consume(_created()).status == "applied"
    assert consumer.consume(_created()).status == "duplicate"
    after = _counts(pg)
    for table in ("delivery.message", "delivery.dispatch_job", "core.inbox", "core.audit_event", "core.outbox"):
        assert after[table] == 1


def test_reconcile_commit_failure_rolls_back_command_and_audit(pg, operator):
    host = _host(pg.dsn)
    service = host.service(environment="test")
    service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id=str(uuid4()))
    (row,) = service.list_deliveries(operator).data["items"]
    host.channel_send.seed_accepted(f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow", "original-ref")
    _break_commit(pg, "idempotency_record")
    before = _counts(pg)

    def command():
        return service.reconcile_delivery(operator, row["id"], {"reason_code": "probe"},
                                          expected_version=1, idempotency_key="probe-rollback")

    with pytest.raises(DependencyUnavailableError):
        command()
    assert pg.db.execute("SELECT is_called FROM delivery.failure_probe").fetchone()["is_called"]
    assert _counts(pg) == before
    assert pg.db.execute("SELECT status,version FROM delivery.message").fetchone() == {"status": "queued", "version": 1}
    pg.db.execute("DROP TRIGGER fail_commit ON core.idempotency_record")
    assert command().data["provider_message_ref"] == "original-ref"
    assert command().idempotency_replayed
    after = _counts(pg)
    for table in ("delivery.attempt", "core.idempotency_record", "core.outbox", "core.audit_event", "delivery.audit_link"):
        assert after[table] == before[table] + 1


def _client(host, identity):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(host.router(lambda request: identity, environment="test"), prefix="/api/v1")
    return TestClient(app)


def _two_member_host(pg):
    first = _host(pg.dsn)
    first.recipients.set(TENANT, PUBLICATION_X, [
        RecipientSnapshot(RECIPIENT_A1, MEMBER_A, ENTITLEMENT_A1, 1, "active_entitlement"),
        RecipientSnapshot(RECIPIENT_B, MEMBER_B, ENTITLEMENT_B, 1, "active_entitlement"),
    ])
    second_right = replace(first.entitlements.current(TENANT, ENTITLEMENT_A1),
                           customer_id=MEMBER_B, entitlement_id=ENTITLEMENT_B)
    first.entitlements.set(TENANT, second_right)
    return first


@pytest.mark.parametrize("operation", ["reconcile", "webhook"])
def test_outbox_does_not_collide_when_two_actors_reuse_a_command_key(pg, operator, operation):
    from conftest import send_receipt
    from modules.legendflow_delivery.ports import SendOutcome
    from workers.tasks.legendflow_delivery.tasks import LocalEventBus

    first = _two_member_host(pg)
    for recipient in (RECIPIENT_A1, RECIPIENT_B):
        first.channel_send.queue(f"{PUBLICATION_X}:{recipient}:legendflow", SendOutcome("timeout", recipient))
    assert first.consumer(tenant_id=TENANT, environment="test").consume(_created()).status == "applied"
    assert first.dispatch_worker(environment="test").run_once("initial", TENANT).unknown == 2
    rows = first.service(environment="test").list_deliveries(operator).data["items"]
    assert len(rows) == 2
    for index, row in enumerate(rows):
        host = _host(pg.dsn)
        service = host.service(environment="test")
        ref = row["provider_message_ref"]
        if operation == "reconcile":
            actor = replace(operator, actor_id=(OPERATOR, SUPERVISOR)[index])
            host.channel_send.seed_accepted(f"{PUBLICATION_X}:{ref}:legendflow", ref)
            result = service.reconcile_delivery(actor, row["id"], {"reason_code": "check"},
                                                expected_version=row["version"], idempotency_key="shared-key")
        else:
            key_id = WEBHOOK_KEY_ID if index == 0 else "synthetic-second-adapter"
            if index:
                pg.db.execute("INSERT INTO core.actor (tenant_id,id,subject_ref,actor_type,display_label) "
                              "VALUES (%s,%s,%s,'service','fixture')",
                              (TENANT, uuid5(_RECIPIENT_NAMESPACE_ACTOR, key_id), key_id))
                host.integration_keys.register(IntegrationKey(key_id, TENANT, WEBHOOK_SECRET, "legendflow"))
            body = {"delivery_id": row["id"], "provider_message_ref": ref, "event_id": str(uuid4()),
                    "provider_status": "accepted", "provider_occurred_at": wire_time(NOW),
                    "provider_receipt_asset_id": "71000000-0000-0000-0000-000000000001"}
            result = send_receipt({"service": service, "clock": host.clock}, body,
                                  key_id=key_id, idempotency_key="shared-key", nonce=uuid4().hex)
        assert result.status == 202 and not result.idempotency_replayed

    assert _counts(pg)["core.idempotency_record"] == 2
    restarted = replace(_host(pg.dsn), publisher=LocalEventBus())
    assert restarted.outbox_publisher(environment="test").run_once("relay", tenant_id=TENANT).processed == 6
    events = [e for e in restarted.publisher.envelopes.values() if e["payload"]["state"] == "accepted"]
    assert {e["payload"]["delivery_id"] for e in events} == {row["id"] for row in rows}
    assert len({e["idempotency_key"] for e in events}) == 2
    assert all(bool(e["payload"]["receipt_id"]) == (operation == "webhook") for e in events)


def test_routed_two_members_recover_original_without_resend(pg, operator, member_a, member_b):
    from unittest.mock import Mock

    from modules.legendflow_delivery.ports import SendOutcome
    from workers.tasks.legendflow_delivery.tasks import LocalEventBus

    first = _two_member_host(pg)
    second_right = first.entitlements.current(TENANT, ENTITLEMENT_B)
    key = f"{PUBLICATION_X}:{RECIPIENT_B}:legendflow"
    first.channel_send.queue(key, SendOutcome("timeout"))
    assert first.consumer(tenant_id=TENANT, environment="test").consume(_created()).status == "applied"
    worker = first.dispatch_worker(environment="test").run_once("initial", TENANT)
    assert (worker.leased, worker.accepted, worker.unknown) == (2, 1, 1)

    host = replace(_host(pg.dsn), publisher=LocalEventBus())
    host.entitlements.set(TENANT, second_right)
    host.channel_send.seed_accepted(key, "original-messaging-reference")
    host.channel_send.send = Mock(wraps=host.channel_send.send)
    host.channel_send.lookup = Mock(wraps=host.channel_send.lookup)
    with _client(host, operator) as client:
        rows = {item["customer_id"]: item for item in client.get("/api/v1/deliveries").json()["items"]}
        assert {m: item["state"] for m, item in rows.items()} == {MEMBER_A: "accepted", MEMBER_B: "unknown"}
        row = rows[MEMBER_B]
        path = f"/api/v1/deliveries/{row['id']}/reconciliation"
        headers = {"Idempotency-Key": "lookup-original", "If-Match": f'"{row["version"]}"'}
        response = client.post(path, headers=headers, json={"reason_code": "check"})
        assert response.status_code == 202
        assert response.json()["provider_message_ref"] == "original-messaging-reference"
        replay = client.post(path, headers=headers, json={"reason_code": "check"})
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == response.json()
        assert client.post(path, headers=headers, json={"reason_code": "changed"}).status_code == 409
    host.clock.advance(30)
    host.dispatch_worker(environment="test").run_once("recovered", TENANT)
    host.channel_send.lookup.assert_called_once_with("legendflow", key)
    host.channel_send.send.assert_not_called()
    host.entitlements.set(TENANT, replace(second_right, state="revoked"))
    with _client(host, member_a) as client:
        assert client.get("/api/v1/deliveries").status_code == 403
        assert len(client.get("/api/v1/member/feed").json()["items"]) == 1
    with _client(host, member_b) as client:
        assert client.get("/api/v1/member/feed", params={"customer_id": MEMBER_A}).json()["items"] == []
    publisher = host.outbox_publisher(environment="test")
    assert publisher.run_once("events", tenant_id=TENANT).processed == 5
    assert publisher.run_once("again", tenant_id=TENANT).processed == 0
    assert sorted(e["sequence_no"] for e in host.publisher.envelopes.values()) == [1, 1, 2, 2, 3]


def test_host_rejects_implicit_fakes_and_fails_closed_after_disconnect(pg, operator):
    from modules.legendflow_delivery.repository import InMemoryRepository
    from workers.tasks.legendflow_delivery.tasks import LocalEventBus

    host = replace(_host(pg.dsn), publisher=LocalEventBus())
    for build in (host.service, host.consumer, host.dispatch_worker, host.outbox_publisher):
        with pytest.raises(RuntimeError):
            build()
    with pytest.raises(RuntimeError):
        replace(host, repository=InMemoryRepository()).service(environment="test")
    with _client(host, operator) as client:
        assert client.get("/api/v1/deliveries").status_code == 200
        with psycopg.connect(pg.superuser_dsn, dbname="template1", autocommit=True) as admin:
            admin.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(
                sql.Identifier(pg.db.info.dbname)))
        response = client.get("/api/v1/deliveries")
        assert response.status_code == 503
        assert pg.dsn not in response.text
        with pytest.raises(RuntimeError):
            configured_repository(pg.dsn)
        with pytest.raises(DependencyUnavailableError):
            host.dispatch_worker(environment="test").run_once("worker", TENANT)


def test_version_race_with_distinct_keys_rejects_one_writer(pg, operator):
    host = _host(pg.dsn)
    service = host.service(environment="test")
    service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id=str(uuid4()))
    row, = service.list_deliveries(operator).data["items"]
    barrier = threading.Barrier(2)

    def call(index):
        worker = _host(pg.dsn)
        lookup = worker.channel_send.lookup

        def simultaneous(*args):
            barrier.wait(timeout=10)
            return lookup(*args)

        worker.channel_send.lookup = simultaneous
        try:
            return worker.service(environment="test").reconcile_delivery(
                operator, row["id"], {"reason_code": "race"}, expected_version=row["version"],
                idempotency_key=f"distinct-race-{index}",
            ).status
        except StaleVersionError as error:
            return error.status

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(call, range(2))) == [202, 412]
    assert _counts(pg)["delivery.attempt"] == _counts(pg)["core.idempotency_record"] == 1


@pytest.mark.parametrize("cause", [
    "withdrawal", "revocation", "unreadable", "different_version", "contract_ended",
    "linked_report", "recommendation", "approved_text", "right_expired_during_check",
])
def test_restart_refuses_stale_authority(pg, cause):
    from datetime import timedelta
    from unittest.mock import Mock
    from test_contract_worker_http import _envelope

    first = _host(pg.dsn)
    consumer = first.consumer(tenant_id=TENANT, environment="test")
    assert consumer.consume(_created()).status == "applied"
    if cause == "withdrawal":
        assert consumer.consume(_envelope("publication.withdrawn", "publication", PUBLICATION_X, {
            "publication_id": PUBLICATION_X, "withdrawal_record_id": str(uuid4()),
            "effective_at": wire_time(NOW), "notify_recipients": True,
        }, sequence_no=2, event_id=str(uuid4()))).status == "applied"
    if cause == "contract_ended":
        contract = str(uuid4())
        assert consumer.consume(_envelope("entitlement.changed", "entitlement", ENTITLEMENT_A1, {
            "entitlement_id": ENTITLEMENT_A1, "customer_id": MEMBER_A, "contract_id": contract,
            "state": "active", "decision_id": str(uuid4()), "valid_until": "2027-01-01T00:00:00Z",
        }, producer="M02", event_id=str(uuid4()))).status == "applied"
        assert consumer.consume(_envelope("contract.terminated", "contract", contract, {
            "contract_id": contract, "customer_id": MEMBER_A, "terminated_at": wire_time(NOW),
            "refund_evaluation_required": False,
        }, producer="M02", event_id=str(uuid4()))).status == "applied"

    host = _host(pg.dsn)
    if cause == "revocation":
        right = host.entitlements.current(TENANT, ENTITLEMENT_A1)
        host.entitlements.set(TENANT, replace(right, state="revoked"))
    elif cause == "unreadable":
        host.publications.guard_report(TENANT, PUBLICATION_X, lambda *args: False)
    elif cause == "right_expired_during_check":
        right = host.entitlements.current(TENANT, ENTITLEMENT_A1)
        host.entitlements.set(TENANT, replace(right, valid_until=NOW + timedelta(seconds=1)))

        def delayed_check(*args):
            host.clock.advance(2)
            return True

        host.publications.guard_report(TENANT, PUBLICATION_X, delayed_check)
    elif cause in {"different_version", "linked_report", "recommendation", "approved_text"}:
        original = host.publications.get(TENANT, PUBLICATION_X)
        changes = {
            "different_version": {"report_version_id": str(uuid4())},
            "linked_report": {"report_version_ids": (REPORT_VERSION_X, str(uuid4()))},
            "recommendation": {"recommendation_version_id": str(uuid4())},
            "approved_text": {"approved_text": "不同的合成核定文案"},
        }
        host.publications.register(TENANT, replace(original, **changes[cause]))
    host.channel_send.send = Mock(wraps=host.channel_send.send)
    host.dispatch_worker(environment="test").run_once("after-restart", TENANT)
    host.channel_send.send.assert_not_called()
    assert pg.db.execute("SELECT status FROM delivery.message").fetchone()["status"] == "suppressed"


def test_revoked_supporting_report_survives_restart_and_prevents_replacement(pg, member_a):
    from unittest.mock import Mock
    from modules.legendflow_delivery.domain import ConflictError
    from test_contract_worker_http import _envelope

    linked = str(uuid4())
    first = _host(pg.dsn)
    original = first.publications.get(TENANT, PUBLICATION_X)
    snapshot = replace(original, report_version_ids=(REPORT_VERSION_X, linked))
    first.publications.register(TENANT, snapshot)
    consumer = first.consumer(tenant_id=TENANT, environment="test")
    assert consumer.consume(_created()).status == "applied"
    signature = str(uuid4())
    event = _envelope("report.signature_revoked", "signature", signature, {
        "signature_id": signature, "report_version_id": linked, "revocation_id": str(uuid4()),
        "effective_at": wire_time(NOW),
    }, producer="M07", event_id=str(uuid4()))
    assert consumer.consume(event).status == "applied"

    host = _host(pg.dsn)
    assert host.service(environment="test").get_member_feed(member_a).data["items"] == []
    with pytest.raises(ConflictError, match="publication content"):
        host.service(environment="test").dispatch_publication(TENANT, PUBLICATION_X, correlation_id=str(uuid4()))
    host.publications.register(TENANT, snapshot)
    host.channel_send.send = Mock(wraps=host.channel_send.send)
    assert host.dispatch_worker(environment="test").run_once("after-restart", TENANT).suppressed == 1
    host.channel_send.send.assert_not_called()
    assert pg.db.execute("SELECT suppression_reason FROM delivery.message").fetchone()["suppression_reason"] == "signature_revoked"


@pytest.mark.parametrize("entry", ["send", "feed", "report"])
def test_durable_revocation_overrides_a_stale_positive_port(pg, member_a, entry):
    from unittest.mock import Mock
    from modules.legendflow_delivery.domain import ForbiddenError
    from test_contract_worker_http import _envelope
    from test_uat import _track_report

    first = _host(pg.dsn)
    consumer = first.consumer(tenant_id=TENANT, environment="test")
    assert consumer.consume(_created()).status == "applied"

    def change(status, sequence):
        event = _envelope("entitlement.changed", "entitlement", ENTITLEMENT_A1, {
            "entitlement_id": ENTITLEMENT_A1, "customer_id": MEMBER_A,
            "contract_id": "f0000000-0000-0000-0000-000000000001", "state": status,
            "decision_id": str(uuid4()), "valid_until": "2027-01-01T00:00:00Z",
        }, producer="M02", event_id=str(uuid4()), sequence_no=sequence)
        assert consumer.consume(event).status == "applied"

    change("active", 1)
    if entry != "send":
        change("revoked", 2)
    host = _host(pg.dsn)
    service = host.service(environment="test")
    if entry == "send":
        def revoke_during_check(*args):
            change("revoked", 2)
            return True

        host.publications.guard_report(TENANT, PUBLICATION_X, revoke_during_check)
        host.channel_send.send = Mock(wraps=host.channel_send.send)
        assert host.dispatch_worker(environment="test").run_once("stale", TENANT).suppressed == 1
        host.channel_send.send.assert_not_called()
    elif entry == "feed":
        assert service.get_member_feed(member_a).data["items"] == []
        change("active", 3)
        assert len(service.get_member_feed(member_a).data["items"]) == 1
    else:
        _track_report(vars(host))
        host.report_access.sign = Mock(wraps=host.report_access.sign)
        with pytest.raises(ForbiddenError):
            service.request_member_report_access(member_a, REPORT_VERSION_X)
        host.report_access.sign.assert_not_called()
        change("active", 3)
        assert service.request_member_report_access(member_a, REPORT_VERSION_X).status == 200


def test_feed_rechecks_expiry_after_external_checks(pg, member_a):
    from datetime import timedelta

    host = _host(pg.dsn)
    host.consumer(tenant_id=TENANT, environment="test").consume(_created())
    right = host.entitlements.current(TENANT, ENTITLEMENT_A1)
    host.entitlements.set(TENANT, replace(right, valid_until=NOW + timedelta(seconds=1)))

    def delayed_permission(*args):
        host.clock.advance(2)
        return True

    host.publications.guard(TENANT, PUBLICATION_X, delayed_permission)
    assert host.service(environment="test").get_member_feed(member_a).data["items"] == []


def test_reconciliation_wins_during_failed_send_authorization(pg, operator):
    from unittest.mock import Mock

    host = _host(pg.dsn)
    host.consumer(tenant_id=TENANT, environment="test").consume(_created())
    other = _host(pg.dsn)
    service = other.service(environment="test")
    row, = service.list_deliveries(operator).data["items"]
    other.channel_send.seed_accepted(f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow", "original")

    def denied(*args):
        response = service.reconcile_delivery(operator, row["id"], {"reason_code": "check"},
                                              expected_version=row["version"], idempotency_key="lookup-concurrent")
        assert response.data["state"] == "accepted"
        return False

    host.publications.guard_report(TENANT, PUBLICATION_X, denied)
    host.channel_send.send = Mock(wraps=host.channel_send.send)
    host.dispatch_worker(environment="test").run_once("concurrent", TENANT)
    host.channel_send.send.assert_not_called()
    recovered, = service.list_deliveries(operator).data["items"]
    assert (recovered["state"], recovered["provider_message_ref"], recovered["attempt_count"]) == (
        "accepted", "original", 1,
    )
    assert pg.db.execute("SELECT status FROM delivery.dispatch_job").fetchone()["status"] == "sent"


def test_send_raises_timeout_preserves_lookup_only_recovery(pg, operator):
    from unittest.mock import Mock

    host = _host(pg.dsn)
    host.consumer(tenant_id=TENANT, environment="test").consume(_created())
    host.channel_send.send = Mock(side_effect=TimeoutError())
    host.channel_send.lookup = Mock(side_effect=TimeoutError())
    key = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"
    assert host.dispatch_worker(environment="test").run_once("initial", TENANT).unknown == 1
    host.channel_send.send.assert_called_once()
    host.channel_send.lookup.assert_called_once_with("legendflow", key)
    restarted = _host(pg.dsn)
    row, = restarted.service(environment="test").list_deliveries(operator).data["items"]
    assert (row["state"], row["attempt_count"]) == ("unknown", 1)
    restarted.clock.advance(60)
    restarted.channel_send.seed_accepted(key, "after-timeout")
    restarted.channel_send.send = Mock(wraps=restarted.channel_send.send)
    assert restarted.dispatch_worker(environment="test").run_once("restart", TENANT).accepted == 1
    restarted.channel_send.send.assert_not_called()


def test_http_lookup_timeout_allows_same_command_after_restart(pg, operator):
    from unittest.mock import Mock, call
    from modules.legendflow_delivery.ports import SendOutcome

    key = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"
    host = _host(pg.dsn)
    host.channel_send.queue(key, SendOutcome("timeout", "original-ref"))
    assert host.consumer(tenant_id=TENANT, environment="test").consume(_created()).status == "applied"
    assert host.dispatch_worker(environment="test").run_once("initial", TENANT).unknown == 1
    path = "/api/v1/deliveries"
    lookup = Mock(side_effect=[TimeoutError("private adapter detail"), SendOutcome("accepted", "original-ref")])
    with _client(host, operator) as client:
        row, = client.get(path).json()["items"]
        url = f"{path}/{row['id']}/reconciliation"
        headers = {"If-Match": f'"{row["version"]}"', "Idempotency-Key": "timeout-retry"}
        host.channel_send.lookup = lookup
        failed = client.post(url, headers=headers, json={"reason_code": "check"})
        assert failed.status_code == 503 and failed.json()["retryable"] is True
        assert "private adapter detail" not in failed.text
    assert _counts(pg)["core.idempotency_record"] == 0

    restarted = _host(pg.dsn)
    restarted.channel_send.lookup = lookup
    restarted.channel_send.send = Mock(wraps=restarted.channel_send.send)
    with _client(restarted, operator) as client:
        assert client.get(path).json()["items"] == [row]
        recovered = client.post(url, headers=headers, json={"reason_code": "check"})
        assert recovered.status_code == 202
        assert (recovered.json()["state"], recovered.json()["provider_message_ref"]) == ("accepted", "original-ref")
        replayed = client.post(url, headers=headers, json={"reason_code": "check"})
        assert replayed.headers["Idempotency-Replayed"] == "true" and replayed.json() == recovered.json()
    restarted.clock.advance(60)
    restarted.dispatch_worker(environment="test").run_once("restart", TENANT)
    assert lookup.call_args_list == [call("legendflow", key)] * 2
    restarted.channel_send.send.assert_not_called()


@pytest.mark.parametrize("stop", ["withdrawal", "revocation", "expiry"])
def test_unknown_after_stop_still_resolves_original_without_resending(pg, operator, member_a, stop):
    from unittest.mock import Mock
    from modules.legendflow_delivery.ports import SendOutcome
    from test_contract_worker_http import _envelope

    first = _host(pg.dsn)
    consumer = first.consumer(tenant_id=TENANT, environment="test")
    assert consumer.consume(_created()).status == "applied"
    key = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"
    first.channel_send.queue(key, SendOutcome("timeout", "before-stop"))
    assert first.dispatch_worker(environment="test").run_once("initial", TENANT).unknown == 1
    original, = first.service(environment="test").list_deliveries(operator).data["items"]
    if stop == "withdrawal":
        assert consumer.consume(_envelope("publication.withdrawn", "publication", PUBLICATION_X, {
            "publication_id": PUBLICATION_X, "withdrawal_record_id": str(uuid4()),
            "effective_at": wire_time(NOW), "notify_recipients": True,
        }, sequence_no=2, event_id=str(uuid4()))).status == "applied"

    host = _host(pg.dsn)
    host.clock.advance(366 * 86400 if stop == "expiry" else 60)
    if stop == "revocation":
        right = host.entitlements.current(TENANT, ENTITLEMENT_A1)
        host.entitlements.set(TENANT, replace(right, state="revoked"))
    host.channel_send.send = Mock(wraps=host.channel_send.send)
    host.channel_send.lookup = Mock(return_value=SendOutcome("accepted", "before-stop"))
    worker = host.dispatch_worker(environment="test")
    assert worker.run_once("recover", TENANT).accepted == 1
    host.channel_send.lookup.assert_called_once_with("legendflow", key)
    assert worker.run_once("again", TENANT).leased == 0
    host.channel_send.send.assert_not_called()
    service = host.service(environment="test")
    recovered, = service.list_deliveries(operator).data["items"]
    assert (recovered["id"], recovered["state"], recovered["provider_message_ref"]) == (
        original["id"], "accepted", "before-stop",
    )
    assert service.get_member_feed(member_a).data["items"] == []


@pytest.mark.parametrize("accepted_by", ["send", "lookup", "reconcile"])
def test_attempt_times_follow_authorization_and_the_actual_provider_call(pg, operator, accepted_by):
    """An accepted attempt must finish after the decision that authorized its send."""
    from modules.legendflow_delivery.ports import SendOutcome
    from modules.legendflow_delivery.repository import Scope

    host = _host(pg.dsn)
    assert host.consumer(tenant_id=TENANT, environment="test").consume(_created()).status == "applied"
    key = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"
    if accepted_by != "send":
        host.channel_send.queue(key, SendOutcome("timeout", "original-ref"))
    if accepted_by == "lookup":
        host.channel_send.seed_accepted(key, "original-ref")

    def delayed(method, seconds):
        def call(*args):
            host.clock.advance(seconds)
            return method(*args)
        return call

    host.entitlements.current = delayed(host.entitlements.current, 1)
    host.channel_send.send = delayed(host.channel_send.send, 2)
    host.channel_send.lookup = delayed(host.channel_send.lookup, 3)
    tally = host.dispatch_worker(environment="test").run_once("timing", TENANT)
    if accepted_by == "reconcile":
        assert tally.unknown == 1
        host.channel_send.seed_accepted(key, "original-ref")
        service = host.service(environment="test")
        row, = service.list_deliveries(operator).data["items"]
        service.reconcile_delivery(operator, row["id"], {"reason_code": "check"},
                                   expected_version=row["version"], idempotency_key="timed-lookup")
    else:
        assert tally.accepted == 1

    state = configured_repository(pg.dsn).read(lambda s: s, scope=Scope(TENANT, "staff_list"))
    message, = state.deliveries.values()
    attempts = sorted(state.attempts.values(), key=lambda a: a.attempt_no)
    accepted = attempts[-1]
    assert message.status == accepted.outcome == "accepted"
    assert message.last_authorized_at == attempts[0].started_at > NOW
    assert (attempts[0].finished_at - attempts[0].started_at).total_seconds() == 2
    assert accepted.finished_at == message.accepted_at == host.clock()
    if accepted_by != "send":
        assert attempts[0].outcome == "unknown" and len(attempts) == 2
        assert accepted.started_at >= attempts[0].finished_at
        assert (accepted.finished_at - accepted.started_at).total_seconds() == 3


def test_worker_crash_after_send_recovers_lease_by_lookup_only(pg):
    from unittest.mock import Mock
    from test_contract_worker_http import _envelope

    host = _host(pg.dsn)
    service = host.service(environment="test")
    consumer = host.consumer(tenant_id=TENANT, environment="test")
    assert consumer.consume(_created()).status == "applied"
    decision = str(uuid4())
    host.clock.advance(10)
    checked_at = host.clock()
    host.entitlements.set(TENANT, replace(host.entitlements.current(TENANT, ENTITLEMENT_A1), decision_id=decision))
    job, = service.lease_jobs("lost", TENANT)
    _break_commit(pg, "outbox")
    host.channel_send.send = Mock(wraps=host.channel_send.send)
    with pytest.raises(DependencyUnavailableError):
        service.process_job("lost", TENANT, job.id)
    host.channel_send.send.assert_called_once()
    assert pg.db.execute("SELECT is_called FROM delivery.failure_probe").fetchone()["is_called"]
    pg.db.execute("DROP TRIGGER fail_commit ON core.outbox")
    assert _counts(pg)["delivery.attempt"] == 0
    assert consumer.consume(_envelope("publication.withdrawn", "publication", PUBLICATION_X, {
        "publication_id": PUBLICATION_X, "withdrawal_record_id": str(uuid4()),
        "effective_at": wire_time(checked_at), "notify_recipients": True,
    }, sequence_no=2, event_id=str(uuid4()))).status == "applied"

    host = _host(pg.dsn)
    host.clock.advance(60)
    key = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"
    host.channel_send.seed_accepted(key, "before-crash")
    host.channel_send.send = Mock(wraps=host.channel_send.send)
    host.channel_send.lookup = Mock(wraps=host.channel_send.lookup)
    result = host.dispatch_worker(environment="test").run_once("restart", TENANT)
    assert result.accepted == 1
    host.channel_send.lookup.assert_called_once_with("legendflow", key)
    host.channel_send.send.assert_not_called()
    evidence = pg.db.execute("SELECT provider_message_ref, last_authorized_at, last_entitlement_decision_id "
                             "FROM delivery.message").fetchone()
    assert evidence["provider_message_ref"] == "before-crash"
    assert evidence["last_authorized_at"] == checked_at
    assert str(evidence["last_entitlement_decision_id"]) == decision


def test_rebuilt_http_redrive_rechecks_deadline_and_records_latest_send_decision(pg, supervisor, operator):
    from datetime import timedelta
    from unittest.mock import Mock
    from modules.legendflow_delivery.ports import SendOutcome

    staff = replace(supervisor, roles=supervisor.roles | operator.roles)
    host = _host(pg.dsn)
    host.consumer(tenant_id=TENANT, environment="test").consume(_created())
    key = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"
    host.channel_send.queue(key, *[SendOutcome("rejected", error_code="temporary")] * 5)
    worker = host.dispatch_worker(environment="test")
    for _ in range(5):
        assert worker.run_once("failure", TENANT).failed == 1
        host.clock.advance(60)

    restart = _host(pg.dsn)
    restart.clock.advance(301)
    right = restart.entitlements.current(TENANT, ENTITLEMENT_A1)
    restart.entitlements.set(TENANT, replace(right, valid_until=restart.clock() + timedelta(seconds=1)))

    def delayed_permission(*args):
        restart.clock.advance(2)
        return True

    restart.publications.guard(TENANT, PUBLICATION_X, delayed_permission)
    with _client(restart, staff) as client:
        row, = client.get("/api/v1/deliveries").json()["items"]
        job = row["dead_letter"]
        path = f"/api/v1/dead-letters/{job['id']}/redrive"
        body = {"reason_code": "confirmed", "expected_event_id": job["event_id"], "approved_by": staff.actor_id,
                "revalidate_entitlement": True, "revalidate_content_expiry": True}
        headers = {"If-Match": f'"{job["version"]}"', "Idempotency-Key": "expired-right"}
        assert client.post(path, headers=headers, json=dict(body, reason_code=["bad"])).status_code == 422
        denied = client.post(path, headers=headers, json=body)
        assert denied.status_code == 409 and denied.json()["code"] == "entitlement_not_active_cannot_redrive"
        restart.entitlements.set(TENANT, right)
        assert client.post(path, headers=headers, json=body).status_code == 409
        headers["Idempotency-Key"] = "current-right"
        accepted = client.post(path, headers=headers, json=body)
        assert accepted.status_code == 202

    sender = _host(pg.dsn)
    sender.clock.advance(360)
    with _client(sender, staff) as client:
        replay = client.post(path, headers=headers, json=body)
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == accepted.json()
    audits = pg.db.execute(
        "SELECT outcome, redacted_changes->>'reason_code' AS reason FROM core.audit_event "
        "WHERE action='redrive_delivery_event' AND resource_id=%s ORDER BY outcome", (job["id"],)
    ).fetchall()
    assert audits == [
        {"outcome": "denied", "reason": "entitlement_not_active_cannot_redrive"},
        {"outcome": "success", "reason": "confirmed"},
    ]
    decision = str(uuid4())
    sender.entitlements.set(TENANT, replace(right, decision_id=decision))
    sender.channel_send.send = Mock(wraps=sender.channel_send.send)
    assert sender.dispatch_worker(environment="test").run_once("send", TENANT).accepted == 1
    sender.channel_send.send.assert_called_once_with("legendflow", "legendflow", key, row["content_sha256"])
    after = _host(pg.dsn)
    after.clock.advance(420)
    assert after.dispatch_worker(environment="test").run_once("again", TENANT).leased == 0
    final, = after.service(environment="test").list_deliveries(staff).data["items"]
    assert (final["id"], final["state"], final["attempt_count"]) == (row["id"], "accepted", 6)
    assert final["last_entitlement_decision_id"] == decision
    assert pg.db.execute("SELECT last_authorized_at FROM delivery.message").fetchone()["last_authorized_at"] == sender.clock()


def test_rejected_redrive_receipt_survives_rebuild(pg, supervisor):
    from modules.legendflow_delivery.domain import ConflictError
    from modules.legendflow_delivery.repository import Scope

    host = _host(pg.dsn)
    host.service(environment="test").dispatch_publication(TENANT, PUBLICATION_X, correlation_id=str(uuid4()))
    job, = host.repository.read(lambda state: list(state.jobs.values()), scope=Scope(TENANT, "lease"))
    body = {"reason_code": "not-dead", "expected_event_id": str(uuid4()), "approved_by": supervisor.actor_id,
            "revalidate_entitlement": True, "revalidate_content_expiry": True}
    for _ in range(2):
        with pytest.raises(ConflictError) as error:
            _host(pg.dsn).service(environment="test").redrive_delivery_event(
                supervisor, job.id, body, expected_version=job.version, idempotency_key="reject-durable",
            )
        assert error.value.code == "job_not_dead_letter"
    assert _counts(pg)["core.idempotency_record"] == _counts(pg)["core.audit_event"] == 1
    assert pg.db.execute("SELECT outcome FROM core.audit_event").fetchone()["outcome"] == "denied"


def test_automation_review_uses_durable_scoped_repository(pg, operator):
    from modules.legendflow_delivery.automation import DeliveryExceptionAutomationService, LocalExceptionSummaryAssistant
    from modules.legendflow_delivery.repository import Scope

    def automation():
        return DeliveryExceptionAutomationService(configured_repository(pg.dsn), LocalExceptionSummaryAssistant(),
                                                  environment="test")

    run = automation().summarize(operator, [{"delivery_id": str(uuid4()), "error_code": "content_expired", "attempt_count": 1}])
    review = automation().record_review(operator, run.id, action="rejected", reason_code="superseded")
    state = configured_repository(pg.dsn).read(lambda state: state, scope=Scope(TENANT, "automation"))
    assert state.automation_runs[TENANT, run.id] == run
    assert state.automation_reviews[TENANT, review.id] == review
    assert _counts(pg)["delivery.message"] == 0


def test_replayed_consent_revocation_cannot_restore_grant(pg):
    from test_contract_worker_http import _envelope
    from modules.legendflow_delivery.repository import Scope

    consent = str(uuid4())
    for seq, granted in enumerate((True, False), 1):
        event = _envelope("customer.consent_changed", "customer", MEMBER_A, {
            "customer_id": MEMBER_A, "consent_id": consent, "purpose": "marketing", "granted": granted,
        }, producer="M01", sequence_no=seq, event_id=str(uuid4()))
        assert _host(pg.dsn).consumer(tenant_id=TENANT, environment="test").consume(event).status == "applied"
        assert _host(pg.dsn).consumer(tenant_id=TENANT, environment="test").consume(event).status == "duplicate"
    assert not configured_repository(pg.dsn).read(
        lambda state: state.consents[TENANT, consent]["granted"], scope=Scope(TENANT, "preference"),
    )


def test_provider_round_trips_do_not_hold_a_postgres_transaction(pg, member_a):
    from test_uat import _track_report

    host = _host(pg.dsn)
    _track_report(vars(host))

    def instrument(name, method):
        def checked(*args, **kwargs):
            active = pg.db.execute("""
                SELECT count(*) AS n FROM pg_stat_activity
                WHERE datname=current_database() AND usename='fixture_m09' AND xact_start IS NOT NULL
            """).fetchone()["n"]
            assert active == 0, name
            return method(*args, **kwargs)
        return checked

    for port, names in (
        (host.publications, ["get", "permits", "report_readable"]),
        (host.entitlements, ["current"]), (host.channel_send, ["send", "lookup"]),
        (host.publications.report_eligibility, ["resolve"]), (host.report_access, ["content_sha256", "sign"]),
    ):
        for name in names:
            setattr(port, name, instrument(name, getattr(port, name)))

    assert host.consumer(tenant_id=TENANT, environment="test").consume(_created()).status == "applied"
    assert host.dispatch_worker(environment="test").run_once("outside", TENANT).accepted == 1
    service = host.service(environment="test")
    assert service.get_member_feed(member_a).data["items"]
    grant = service.request_member_report_access(member_a, REPORT_VERSION_X)
    audit = pg.db.execute("SELECT redacted_changes FROM core.audit_event WHERE id=%s",
                          (grant.data["audit_access_id"],)).fetchone()["redacted_changes"]
    assert audit["eligibility"]["report_version_id"] == REPORT_VERSION_X
    assert "download_url" not in str(audit)


def test_webhook_commit_failure_does_not_burn_nonce_or_receipt(pg):
    from conftest import send_receipt

    host = _host(pg.dsn)
    service = host.service(environment="test")
    service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id=str(uuid4()))
    assert host.dispatch_worker(environment="test").run_once("sent", TENANT).accepted == 1
    message = pg.db.execute("SELECT id, provider_message_ref FROM delivery.message").fetchone()
    body = {"delivery_id": str(message["id"]), "provider_message_ref": message["provider_message_ref"],
            "event_id": str(uuid4()), "provider_status": "delivered", "provider_occurred_at": wire_time(NOW),
            "provider_receipt_asset_id": "71000000-0000-0000-0000-000000000001"}
    before = _counts(pg)
    _break_commit(pg, "outbox")

    def deliver():
        return send_receipt({"service": service, "clock": host.clock}, body, idempotency_key="webhook-after-rollback")

    with pytest.raises(DependencyUnavailableError):
        deliver()
    assert pg.db.execute("SELECT is_called FROM delivery.failure_probe").fetchone()["is_called"]
    assert _counts(pg) == before
    assert pg.db.execute("SELECT status FROM delivery.message").fetchone()["status"] == "accepted"
    pg.db.execute("DROP TRIGGER fail_commit ON core.outbox")
    assert deliver().status == 202
    after = _counts(pg)
    for table in ("delivery.receipt", "delivery.webhook_nonce", "core.idempotency_record",
                  "core.audit_event", "delivery.audit_link", "core.outbox"):
        assert after[table] == before[table] + 1


def test_runtime_role_loses_forced_rls_after_startup(pg, operator):
    host = _host(pg.dsn)
    pg.db.execute("ALTER TABLE delivery.message NO FORCE ROW LEVEL SECURITY")
    with pytest.raises(DependencyUnavailableError):
        host.service(environment="test").list_deliveries(operator)
    with pytest.raises(RuntimeError):
        configured_repository(pg.dsn)


def test_inbox_preserves_aggregate_version_independently_of_sequence(pg):
    from modules.legendflow_delivery.domain import ConflictError

    event = dict(_created(), aggregate_version=7)
    assert _host(pg.dsn).consumer(tenant_id=TENANT, environment="test").consume(event).status == "applied"
    row = pg.db.execute("SELECT aggregate_version,sequence_no FROM core.inbox").fetchone()
    assert row == {"aggregate_version": 7, "sequence_no": 1}
    with pytest.raises(ConflictError):
        _host(pg.dsn).consumer(tenant_id=TENANT, environment="test").consume(dict(event, aggregate_version=8))
    assert _counts(pg)["core.outbox"] == 1


def test_timeout_reference_survives_empty_lookup_and_refuses_replacement(pg, operator):
    from modules.legendflow_delivery.domain import ConflictError
    from modules.legendflow_delivery.ports import SendOutcome

    key = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"
    host = _host(pg.dsn)
    host.service(environment="test").dispatch_publication(TENANT, PUBLICATION_X, correlation_id=str(uuid4()))
    host.channel_send.queue(key, SendOutcome("timeout", "original-ref"))
    assert host.dispatch_worker(environment="test").run_once("timeout", TENANT).unknown == 1
    restarted = _host(pg.dsn)
    service = restarted.service(environment="test")
    row, = service.list_deliveries(operator).data["items"]
    assert row["state"] == "unknown" and row["provider_message_ref"] == "original-ref"
    assert pg.db.execute("SELECT provider_message_id FROM delivery.attempt").fetchone()["provider_message_id"] == "original-ref"
    restarted.channel_send.seed_accepted(key, "other-ref")
    with pytest.raises(ConflictError, match="reference"):
        service.reconcile_delivery(operator, row["id"], {"reason_code": "verify"},
                                   expected_version=row["version"], idempotency_key="wrong-ref")
    assert service.list_deliveries(operator).data["items"] == [row]
    restarted.channel_send.seed_accepted(key, "original-ref")
    confirmed = service.reconcile_delivery(operator, row["id"], {"reason_code": "verify"},
                                           expected_version=row["version"], idempotency_key="right-ref")
    assert confirmed.data["state"] == "accepted"
    assert confirmed.data["provider_message_ref"] == "original-ref"


def test_interrupted_timeout_lookup_preserves_reference_before_restart(pg, operator):
    from unittest.mock import Mock
    from modules.legendflow_delivery.ports import SendOutcome

    key = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"
    host = _host(pg.dsn)
    host.consumer(tenant_id=TENANT, environment="test").consume(_created())
    host.channel_send.queue(key, SendOutcome("timeout", "original-ref"))
    host.channel_send.lookup = Mock(side_effect=InterruptedError("worker stopped during lookup"))
    with pytest.raises(InterruptedError):
        host.dispatch_worker(environment="test").run_once("interrupted", TENANT)
    host.channel_send.lookup.assert_called_once_with("legendflow", key)

    restarted = _host(pg.dsn)
    row, = restarted.service(environment="test").list_deliveries(operator).data["items"]
    assert (row["state"], row["provider_message_ref"], row["attempt_count"]) == ("unknown", "original-ref", 1)
    assert pg.db.execute("SELECT provider_message_id FROM delivery.attempt").fetchone()["provider_message_id"] == "original-ref"
    restarted.clock.advance(60)
    restarted.channel_send.send = Mock(wraps=restarted.channel_send.send)
    restarted.channel_send.lookup = Mock(return_value=SendOutcome("accepted"))
    assert restarted.dispatch_worker(environment="test").run_once("restart", TENANT).accepted == 1
    restarted.channel_send.lookup.assert_called_once_with("legendflow", key)
    restarted.channel_send.send.assert_not_called()
    recovered, = restarted.service(environment="test").list_deliveries(operator).data["items"]
    assert (recovered["id"], recovered["state"], recovered["provider_message_ref"]) == (row["id"], "accepted", "original-ref")


@pytest.mark.parametrize("caller", ["worker", "operator"])
def test_unrelated_rejection_cannot_make_unknown_retryable(pg, operator, caller):
    from unittest.mock import Mock
    from modules.legendflow_delivery.domain import ConflictError
    from modules.legendflow_delivery.ports import SendOutcome

    key = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"
    first = _host(pg.dsn)
    first.consumer(tenant_id=TENANT, environment="test").consume(_created())
    first.channel_send.queue(key, SendOutcome("timeout", "original-ref"))
    assert first.dispatch_worker(environment="test").run_once("timeout", TENANT).unknown == 1
    host = _host(pg.dsn)
    host.clock.advance(60)
    service = host.service(environment="test")
    row, = service.list_deliveries(operator).data["items"]
    host.channel_send.lookup = Mock(return_value=SendOutcome("rejected", "other-ref"))
    host.channel_send.send = Mock(wraps=host.channel_send.send)
    with pytest.raises(ConflictError) as error:
        if caller == "worker":
            host.dispatch_worker(environment="test").run_once("restart", TENANT)
        else:
            service.reconcile_delivery(operator, row["id"], {"reason_code": "verify"},
                                       expected_version=row["version"], idempotency_key="unrelated-rejection")
    assert error.value.code == "receipt_reference_mismatch"
    host.channel_send.lookup.assert_called_once_with("legendflow", key)
    assert service.list_deliveries(operator).data["items"] == [row]
    assert _counts(pg)["core.idempotency_record"] == 0
    host.clock.advance(60)
    host.channel_send.lookup.return_value = SendOutcome("accepted", "original-ref")
    assert host.dispatch_worker(environment="test").run_once("recover", TENANT).accepted == 1
    host.channel_send.send.assert_not_called()


class _HostContract:
    """Test-only host declarations. No external adapter is connected."""

    is_fake = False

    def __init__(self):
        from uuid import UUID
        from longhao_platform.types import Principal

        self.principal = Principal(UUID(OPERATOR), UUID(TENANT), "fixture", frozenset({"delivery_operator"}))
        self.customer_id = None
        self.report_eligibility = self
        self.lookups = []

    def authenticate(self, request):
        from longhao_platform.types import PlatformError

        if request.headers.get("authorization") != "Bearer synthetic-host":
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        return self.principal

    def customer_for(self, principal):
        assert principal == self.principal and principal.actor_type == "customer"
        return self.customer_id

    def current(self, tenant_id, entitlement_id):
        assert (tenant_id, entitlement_id) == (TENANT, ENTITLEMENT_A1)
        return EntitlementStatus(ENTITLEMENT_A1, MEMBER_A, "active", str(uuid4()), NOW.replace(year=NOW.year + 1))

    def permits(self, tenant_id, publication_id, customer_id, entitlement_id):
        return (tenant_id, publication_id, customer_id, entitlement_id) == (TENANT, PUBLICATION_X, MEMBER_A, ENTITLEMENT_A1)

    def lookup(self, channel, key):
        from modules.legendflow_delivery.ports import SendOutcome

        self.lookups.append((channel, key))
        return SendOutcome("accepted", "original-ref")

    def _unexpected(self, *args, **kwargs):
        pytest.fail("unexpected adapter call")

    get = report_readable = recipients = content_sha256 = sign = verify = send = resolve = _unexpected


def _configured_host(pg, ports):
    return M09Host(
        repository=configured_repository(pg.dsn), publications=ports, recipients=ports,
        entitlements=ports, report_access=ports, channel_proof=ports, channel_send=ports,
        integration_keys=ports, hmac_key=HMAC_KEY, clock=FixedClock(),
    )


def test_production_router_refuses_unverified_identity_callback(pg, operator):
    host = _configured_host(pg, _HostContract())
    with pytest.raises(RuntimeError, match="identity"):
        host.router(lambda request: operator)


def _runtime(pg, *, environment="production", synthetic=False, host=True, resolver=True):
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from modules.legendflow_delivery.composition import M09ContextResolver

    ports = _HostContract()
    config = PlatformConfig(environment=environment,
                            synthetic_providers=synthetic, allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(config, authenticator=ports, discover_modules=False)
    if host:
        runtime.m09_host = _configured_host(pg, ports)
    if resolver:
        runtime.m09_context_resolver = M09ContextResolver(ports, ports)
    return runtime


def test_configured_mount_rejects_missing_mixed_and_untrusted_dependencies(pg):
    from longhao_platform.app import SyntheticAuthenticator
    from longhao_platform.synthetic_world import existing_world
    from modules.legendflow_delivery.composition import M09ContextResolver, register_configured

    mixed = _runtime(pg, environment="test", synthetic=True)
    with pytest.raises(RuntimeError):
        register_configured(mixed)
    assert not mixed.routers
    runtime = _runtime(pg)
    host, auth = runtime.m09_host, runtime.authenticator
    for bad in (None, SimpleNamespace(customer_for=lambda p: MEMBER_A), SyntheticAuthenticator()):
        with pytest.raises(RuntimeError):
            M09ContextResolver(auth, bad)
        with pytest.raises(RuntimeError):
            M09ContextResolver(bad, auth)
    for invalid in (None, _host(pg.dsn), replace(host, hmac_key=None),
                    replace(host, hmac_key="x" * 32), replace(host, channel_send=FakeChannelSendPort())):
        runtime.m09_host = invalid
        with pytest.raises(RuntimeError):
            register_configured(runtime)
    runtime.m09_host = host
    for invalid in (None, lambda request: MEMBER_A, M09ContextResolver(_HostContract(), auth)):
        runtime.m09_context_resolver = invalid
        with pytest.raises(RuntimeError):
            register_configured(runtime)
    assert not runtime.routers and existing_world(runtime) is None


def _seed_unknown_delivery(pg):
    from modules.legendflow_delivery.ports import SendOutcome

    first = _host(pg.dsn)
    key = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"
    first.channel_send.queue(key, SendOutcome("timeout", "original-ref"))
    assert first.consumer(tenant_id=TENANT, environment="test").consume(_created()).status == "applied"
    assert first.dispatch_worker(environment="test").run_once("initial", TENANT).unknown == 1
    return key


def test_configured_platform_http_reauthenticates_and_recovers_the_original_record(pg):
    from longhao_platform.synthetic_world import existing_world
    from modules.legendflow_delivery.composition import register_configured

    key = _seed_unknown_delivery(pg)
    runtime = _runtime(pg)
    register_configured(runtime)
    with pytest.raises(RuntimeError, match="already registered"):
        register_configured(runtime)
    assert len(runtime.routers) == 1 and existing_world(runtime) is None
    assert not runtime.module_statuses  # explicit mount does not claim plugin discovery
    _assert_platform_recovery(pg, runtime, key)


def _assert_platform_recovery(pg, runtime, key):
    from uuid import UUID
    from fastapi.testclient import TestClient
    from longhao_platform.http import create_app

    auth = runtime.authenticator
    with TestClient(create_app(runtime)) as client:
        path = "/api/v1/deliveries"
        assert client.get(path).status_code == 401
        client.headers["authorization"] = "Bearer synthetic-host"
        page = client.get(path)
        assert page.status_code == 200
        row, = page.json()["items"]
        assert (row["state"], row["provider_message_ref"]) == ("unknown", "original-ref")
        recovery = path + "/" + row["id"] + "/reconciliation"
        headers = {"If-Match": f'"{row["version"]}"', "Idempotency-Key": "platform-replay"}
        assert client.post(recovery, headers=headers, json={"reason_code": ["bad"]}).status_code == 422
        assert not auth.lookups
        response = client.post(recovery, headers=headers, json={"reason_code": "check"})
        assert response.status_code == 202
        assert (response.json()["id"], response.json()["state"]) == (row["id"], "accepted")
        assert response.json()["provider_message_ref"] == "original-ref"
        replay = client.post(recovery, headers=headers, json={"reason_code": "check"})
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == response.json()
        assert auth.lookups == [("legendflow", key)]

        staff = auth.principal
        auth.principal = replace(staff, enabled=False)
        assert client.get(path).status_code == 403
        assert client.post(recovery, headers=headers, json={"reason_code": "check"}).status_code == 403
        auth.principal = replace(staff, roles=frozenset({"service_agent"}))
        assert client.get(path).status_code == 200
        assert client.post(recovery, headers=headers, json={"reason_code": "check"}).status_code == 403
        auth.principal = replace(staff, actor_type="service")
        assert client.get(path).status_code == 403
        auth.principal = replace(staff, actor_type="customer", roles=frozenset({"member"}), actor_id=UUID(MEMBER_B))
        feed = "/api/v1/member/feed"
        assert client.get(feed).json()["code"] == "CUSTOMER_BINDING_REQUIRED"
        auth.customer_id = MEMBER_A
        assert client.get(path).status_code == 403
        item, = client.get(feed, params={"customer_id": MEMBER_B}).json()["items"]
        assert item["publication_id"] == PUBLICATION_X
        auth.customer_id = MEMBER_B
        assert client.get(feed, params={"customer_id": MEMBER_A}).json()["items"] == []

        other = uuid4()
        pg.db.execute("INSERT INTO core.tenant (id, code) VALUES (%s, 'other')", (other,))
        pg.db.execute("INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label) "
                      "VALUES (%s,%s,'other-staff','human','fixture')", (other, OPERATOR))
        auth.principal = replace(staff, tenant_id=other)
        assert client.get(path, params={"tenant_id": TENANT}).json()["items"] == []
        assert client.post(recovery, headers=headers, json={"reason_code": "check"}).status_code == 404
        assert auth.lookups == [("legendflow", key)]
    runtime.m09_host.clock.advance(60)
    worker = runtime.m09_host.dispatch_worker()
    worker.run_once("post-reconciliation", TENANT)
    assert worker.run_once("again", TENANT).leased == 0
    assert auth.lookups == [("legendflow", key)]
    assert pg.db.execute("SELECT status, provider_message_ref FROM delivery.message").fetchone() == {
        "status": "accepted", "provider_message_ref": "original-ref",
    }


@pytest.mark.parametrize(("environment", "case"), [
    (mode, case)
    for mode in ("test", "development", "production")
    for case in ("configured", "no-host", "no-resolver", "mixed", "synthetic")
    if mode != "production" or case not in {"mixed", "synthetic"}
])
def test_platform_discovery(pg, monkeypatch, environment, case):
    """Discover M09 from the platform manifest after committing an unknown delivery."""
    from longhao_platform.synthetic_world import existing_world
    from modules.legendflow_delivery.plugin import register

    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    key = _seed_unknown_delivery(pg)
    runtime = _runtime(pg, environment=environment, synthetic=case in {"mixed", "synthetic"},
                       host=case not in {"no-host", "synthetic"}, resolver=case not in {"no-resolver", "synthetic"})
    runtime.discover_modules()
    status, = [m.status for m in runtime.module_statuses if m.module_id == "M09"]
    world = existing_world(runtime)

    def mounts():
        return sum("M09" in getattr(router, "tags", ()) for router in runtime.routers)

    if case not in {"configured", "synthetic"}:
        assert (status, mounts()) == ("broken", 0)
        assert world is None or "M09" not in world.modules
        return

    assert (status, mounts()) == ("loaded", 1)
    with pytest.raises(RuntimeError, match="already registered"):
        register(runtime)
    assert mounts() == 1
    if case == "synthetic":
        assert world is not None and world.modules["M09"].repository.is_fake
        assert world.status()["workers"].count("M09.dispatch") == 1
    else:
        assert world is None
        _assert_platform_recovery(pg, runtime, key)


@pytest.mark.parametrize("injected", ["host", "resolver"])
def test_synthetic_registration_rejects_even_one_configured_dependency(pg, injected):
    from longhao_platform.synthetic_world import existing_world
    from modules.legendflow_delivery.plugin import register

    runtime = _runtime(pg, environment="test", synthetic=True,
                       host=injected == "host", resolver=injected == "resolver")
    with pytest.raises(RuntimeError, match="configured host"):
        register(runtime)
    assert not runtime.routers and existing_world(runtime) is None
