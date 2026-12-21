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
    ENTITLEMENT_A1, HMAC_KEY, MEMBER_A, MEMBER_B, NOW, OPERATOR, PUBLICATION_X, RECIPIENT_A1, REPORT_VERSION_X,
    SERVICE_AGENT, SIGNATURE_X, SUPERVISOR, TENANT, WEBHOOK_KEY_ID, WEBHOOK_SECRET,
)
from modules.legendflow_delivery.composition import M09Host, configured_repository
from modules.legendflow_delivery.domain import ActorContext, DependencyUnavailableError, StaleVersionError
from modules.legendflow_delivery.ports import (
    EntitlementStatus, FakeChannelProofPort, FakeChannelSendPort, FakeEntitlementPort, FakeIntegrationKeyPort,
    FakePublicationPort, FakePublicationRecipientPort, FakeReportAccessPort, IntegrationKey, PublicationSnapshot, RecipientSnapshot,
)
from modules.legendflow_delivery.postgres_repository import PostgresRepository
from modules.legendflow_delivery.service import _RECIPIENT_NAMESPACE_ACTOR

DB = Path(__file__).resolve().parents[3] / "database"
SCHEMA = [*sorted((DB / "migrations").glob("*.sql")), DB / "proposals/ux-v5/delivery/persistence.sql"]
CONTRACT_X = "41000000-0000-0000-0000-000000000001"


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
    triggers ONLY for these two upstream rows -- exactly standing in for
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
    db.execute("INSERT INTO customer.customer (tenant_id, id) VALUES (%s, %s)", (TENANT, MEMBER_A))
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
    results = [None, None]

    def call(index):
        barrier.wait()
        try:
            response = service.reconcile_delivery(
                operator, str(delivery_id), {"reason_code": "race"}, expected_version=1,
                idempotency_key="race-key-0001", correlation_id=f"c000000{index}-0000-0000-0000-000000000002",
            )
            results[index] = ("ok", response.idempotency_replayed)
        except StaleVersionError:
            results[index] = ("stale", None)

    threads = [threading.Thread(target=call, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(r[0] for r in results) == ["ok", "ok"]
    assert sorted(r[1] for r in results) == [False, True]
    attempts = pg.db.execute("SELECT count(*) AS n FROM delivery.attempt WHERE tenant_id=%s", (TENANT,)).fetchone()["n"]
    assert attempts == 1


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

    direct = psycopg.connect(pg.dsn)
    direct.execute("SELECT set_config('app.tenant_id', %s, false)", (other_tenant,))
    assert direct.execute("SELECT count(*) AS n FROM delivery.message").fetchone()[0] == 0
    direct.close()


def test_unrelated_role_has_no_grant_at_all(pg):
    direct = psycopg.connect(pg.unrelated_dsn)
    direct.execute("SELECT set_config('app.tenant_id', %s, false)", (TENANT,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        direct.execute("SELECT * FROM delivery.message")
    direct.close()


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
    from workers.tasks.legendflow_delivery.consumer import M09EventConsumer

    host = _host(pg.dsn)
    consumer = M09EventConsumer(host.repository, host.service(environment="test"))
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
    for table in ("delivery.attempt", "core.idempotency_record", "core.outbox"):
        assert after[table] == before[table] + 1
