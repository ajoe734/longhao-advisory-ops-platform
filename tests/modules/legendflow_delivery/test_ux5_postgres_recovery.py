"""UX5-DELIVERY-DEV-8: cross-process recovery against real PostgreSQL.

Every scenario below rebuilds the repository, service and every fake
provider port from scratch inside a freshly spawned OS process (verified by
comparing ``os.getpid()``), so nothing survives except what actually
committed to PostgreSQL. ``NOT RUN`` (hard failure) when no disposable
PostgreSQL 16+ toolchain is available.
"""
from __future__ import annotations

from contextlib import contextmanager
from concurrent.futures import ProcessPoolExecutor
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
import pytest

from conftest import (
    ENTITLEMENT_A1, HMAC_KEY, MEMBER_A, MEMBER_B, NOW, OPERATOR, PUBLICATION_X, RECIPIENT_A1, REPORT_VERSION_X,
    SERVICE_AGENT, SIGNATURE_X, SUPERVISOR, WEBHOOK_KEY_ID, WEBHOOK_SECRET, sign_webhook,
)

DB = Path(__file__).resolve().parents[3] / "database"
SCHEMA = [*sorted((DB / "migrations").glob("*.sql")), DB / "proposals/ux-v5/delivery/persistence.sql"]
TENANT = "10000000-0000-0000-0000-000000000001"
ACTOR_SEED = "20000000-0000-0000-0000-000000000009"
WEBHOOK_PATH = "/api/v1/webhooks/message-receipts"
#: dispatch_publication's own key format (publication_id:recipient_id:channel); predictable
#: without reading anything back, since there is exactly one recipient/channel in this fixture.
DISPATCH_KEY = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"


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
    with TemporaryDirectory(prefix="m09-recovery-") as root:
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
    """See test_ux5_persistent_composition.py's ``_seed_upstream`` for the full rationale
    (session_replication_role bypasses triggers only for the two upstream rows M09 never owns)."""
    db.execute("INSERT INTO core.tenant (id, code) VALUES (%s, 'ux5-delivery-dev-8-recovery')", (TENANT,))
    for actor_id, kind in (
        (ACTOR_SEED, "human"), (MEMBER_A, "human"), (MEMBER_B, "human"),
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
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True, row_factory=dict_row) as db:
            assert db.info.server_version >= 160000
            for path in SCHEMA:
                db.execute(path.read_text(encoding="utf-8"))
            with db.transaction():
                db.execute("CREATE ROLE fixture_m09r LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m09")
                _seed_upstream(db)
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "m09r_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(uri, dbname=name, autocommit=True, row_factory=dict_row) as db:
        yield SimpleNamespace(db=db, dsn=make_conninfo(uri, user="fixture_m09r", dbname=name))


def _build_service(dsn, channel_send=None):
    """Fresh repository + fresh fake ports; the exact shape every M09 process boots with."""
    from modules.legendflow_delivery.composition import M09Host, configured_repository
    from modules.legendflow_delivery.ports import (
        EntitlementStatus, FakeChannelProofPort, FakeChannelSendPort, FakeEntitlementPort, FakeIntegrationKeyPort,
        FakePublicationPort, FakePublicationRecipientPort, FakeReportAccessPort, IntegrationKey, PublicationSnapshot,
        RecipientSnapshot,
    )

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
    host = M09Host(
        repository=configured_repository(dsn), publications=publications, recipients=recipients,
        entitlements=entitlements, report_access=report_access, channel_proof=FakeChannelProofPort(),
        channel_send=channel_send or FakeChannelSendPort(), integration_keys=integration_keys, hmac_key=HMAC_KEY,
    )
    return host.service(environment="test")


def _dispatch_and_deliver(dsn, webhook_idempotency_key):
    """Process 1: dispatch, send successfully, then a provider 'delivered' webhook receipt."""
    from modules.legendflow_delivery.domain import utc_now

    service = _build_service(dsn)
    service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id="c0000000-0000-0000-0000-000000000001")
    jobs = service.lease_jobs("worker-1", TENANT)
    outcome = service.process_job("worker-1", TENANT, jobs[0].id)
    delivery_id = outcome.message_id

    now = utc_now()
    body = {
        "event_id": "e1000000-0000-0000-0000-000000000001", "provider_message_ref": f"synthetic-{DISPATCH_KEY}",
        "delivery_id": delivery_id, "provider_status": "delivered",
        "provider_occurred_at": now.isoformat().replace("+00:00", "Z"),
        "provider_receipt_asset_id": "71000000-0000-0000-0000-000000000001",
    }
    raw_body = json.dumps(body, sort_keys=True).encode("utf-8")
    timestamp = str(int(now.timestamp()))
    nonce = "n" * 16
    signature = sign_webhook(WEBHOOK_SECRET, timestamp=timestamp, nonce=nonce, method="POST", path=WEBHOOK_PATH, raw_body=raw_body)
    service.receive_message_receipt(
        body, idempotency_key=webhook_idempotency_key, key_id=WEBHOOK_KEY_ID, timestamp=timestamp, nonce=nonce,
        signature=signature, method="POST", path=WEBHOOK_PATH, raw_body=raw_body, correlation_id="c0000000-0000-0000-0000-000000000002",
    )
    return os.getpid(), delivery_id, body, timestamp, nonce, signature


def _read_back(dsn):
    """Process 2: nothing shared with process 1 except the DSN."""
    from modules.legendflow_delivery.domain import ActorContext

    service = _build_service(dsn)
    staff = ActorContext(TENANT, OPERATOR, frozenset({"service_agent"}), principal_type="staff")
    page = service.list_deliveries(staff)
    return os.getpid(), page.data


def _replay_webhook(dsn, webhook_idempotency_key, body, timestamp, nonce, signature):
    """Process 3: replays the exact same webhook request process 1 made."""
    raw_body = json.dumps(body, sort_keys=True).encode("utf-8")
    service = _build_service(dsn)
    response = service.receive_message_receipt(
        body, idempotency_key=webhook_idempotency_key, key_id=WEBHOOK_KEY_ID, timestamp=timestamp, nonce=nonce,
        signature=signature, method="POST", path=WEBHOOK_PATH, raw_body=raw_body, correlation_id="c0000000-0000-0000-0000-000000000003",
    )
    return os.getpid(), response.idempotency_replayed, response.data


def _redispatch(dsn):
    service = _build_service(dsn)
    summary = service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id="c0000000-0000-0000-0000-000000000099")
    return os.getpid(), {"created": summary.created, "suppressed": summary.suppressed, "skipped_existing": summary.skipped_existing}


def test_two_process_recovery_reads_back_full_delivery_attempt_receipt_and_job_state(pg):
    key = "webhook-recovery-key-01"
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        first_pid, delivery_id, body, timestamp, nonce, signature = pool.submit(_dispatch_and_deliver, pg.dsn, key).result()
        second_pid, page = pool.submit(_read_back, pg.dsn).result()
        third_pid, replayed, replay_data = pool.submit(_replay_webhook, pg.dsn, key, body, timestamp, nonce, signature).result()

    assert len({first_pid, second_pid, third_pid, os.getpid()}) == 4, "each step must run in a genuinely separate OS process"
    assert replayed is True
    (item,) = page["items"]
    assert item["id"] == delivery_id and item["state"] == "delivered" and item["attempt_count"] == 1
    assert len(item["receipts"]) == 1 and item["receipts"][0]["state"] == "delivered" and item["receipts"][0]["applied"] is True

    rows = pg.db.execute("SELECT status, attempt_count FROM delivery.message WHERE tenant_id=%s", (TENANT,)).fetchall()
    assert [(r["status"], r["attempt_count"]) for r in rows] == [("delivered", 1)]
    attempts = pg.db.execute("SELECT count(*) AS n FROM delivery.attempt WHERE tenant_id=%s", (TENANT,)).fetchone()["n"]
    assert attempts == 1
    receipts = pg.db.execute("SELECT count(*) AS n FROM delivery.receipt WHERE tenant_id=%s", (TENANT,)).fetchone()["n"]
    assert receipts == 1


def test_redispatch_after_restart_skips_the_already_created_delivery(pg):
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        pool.submit(_dispatch_and_deliver, pg.dsn, "webhook-redispatch-key-01").result()
        second_pid, summary = pool.submit(_redispatch, pg.dsn).result()
    assert second_pid != os.getpid()
    assert (summary["created"], summary["suppressed"], summary["skipped_existing"]) == (0, 0, 1)
    rows = pg.db.execute("SELECT count(*) AS n FROM delivery.message WHERE tenant_id=%s", (TENANT,)).fetchone()["n"]
    assert rows == 1


def _dispatch_with_provider_timeout(dsn):
    """Process 1: the provider call times out locally; M09 never learns the real outcome."""
    from modules.legendflow_delivery.ports import FakeChannelSendPort, SendOutcome

    inner = FakeChannelSendPort()
    inner.queue(DISPATCH_KEY, SendOutcome("timeout"))
    service = _build_service(dsn, channel_send=inner)
    service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id="c0000000-0000-0000-0000-000000000001")
    jobs = service.lease_jobs("worker-1", TENANT)
    outcome = service.process_job("worker-1", TENANT, jobs[0].id)
    return os.getpid(), outcome.message_id, outcome.result


def _reconcile_unknown_after_restart(dsn, provider_message_id):
    """Process 2: a fresh provider port is seeded with what the provider actually did --
    the real send that process 1's local timeout never confirmed. process_job must look
    this up before ever calling send() again, and must keep the provider's own reference."""
    from dataclasses import replace

    from modules.legendflow_delivery.domain import utc_now
    from modules.legendflow_delivery.ports import FakeChannelSendPort
    from modules.legendflow_delivery.repository import Scope

    service = _build_service(dsn)
    message_id, job_id = service.repository.read(
        lambda s: next((m.id, s.job_by_message[TENANT, m.id]) for (t, _), m in s.deliveries.items() if t == TENANT),
        scope=Scope(TENANT, area="staff_list"),
    )

    class _CountingChannelSendPort:
        is_fake = True

        def __init__(self, inner) -> None:
            self._inner = inner
            self.send_calls = 0

        def send(self, *args, **kwargs):
            self.send_calls += 1
            return self._inner.send(*args, **kwargs)

        def lookup(self, *args, **kwargs):
            return self._inner.lookup(*args, **kwargs)

    inner = FakeChannelSendPort()
    inner.seed_accepted(DISPATCH_KEY, provider_message_id)
    counting = _CountingChannelSendPort(inner)
    service.channel_send = counting

    # Simulate the bounded-retry backoff window having elapsed, without burning real
    # wall-clock time in the test -- an operator-visible "ready to retry now" state.
    def pull_forward(state):
        job = state.jobs[TENANT, job_id]
        state.jobs[TENANT, job_id] = replace(job, next_attempt_at=utc_now())

    service.repository.atomic(pull_forward, scope=Scope(TENANT, area="lease"))

    jobs = service.lease_jobs("worker-2", TENANT)
    outcome = service.process_job("worker-2", TENANT, jobs[0].id)
    message = service.repository.read(lambda s: s.deliveries[TENANT, message_id], scope=Scope(TENANT, area="staff_list"))
    return os.getpid(), outcome.result, message.provider_message_ref, counting.send_calls


def test_unknown_outcome_after_restart_looks_up_the_original_record_before_resending(pg):
    provider_message_id = "provider-reference-from-real-send-0001"
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        first_pid, message_id, first_result = pool.submit(_dispatch_with_provider_timeout, pg.dsn).result()
        assert first_result == "unknown"
        second_pid, second_result, provider_ref, send_calls = pool.submit(
            _reconcile_unknown_after_restart, pg.dsn, provider_message_id,
        ).result()

    assert first_pid != second_pid
    assert second_result == "accepted"
    assert send_calls == 0, "an unknown outcome must be resolved via lookup(), never a blind resend"
    assert provider_ref == provider_message_id, "the recovered record must keep the provider's own reference, not a freshly fabricated one"

    row = pg.db.execute("SELECT status, attempt_count, provider_message_ref FROM delivery.message WHERE id=%s", (message_id,)).fetchone()
    assert row == {"status": "accepted", "attempt_count": 2, "provider_message_ref": provider_message_id}
