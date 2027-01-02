"""UX5-DELIVERY-DEV-8: cross-process recovery against real PostgreSQL.

The cross-process scenarios below rebuild the repository, service and every fake
provider port from scratch inside a freshly spawned OS process (verified by
comparing ``os.getpid()``), so nothing survives except what actually
committed to PostgreSQL. ``NOT RUN`` (hard failure) when no disposable
PostgreSQL 16+ toolchain is available.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import timedelta
import json
import multiprocessing
import os
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest
from fastapi.testclient import TestClient

from conftest import (
    ENTITLEMENT_A1, MEMBER_A, MEMBER_B, NOW, OPERATOR, PUBLICATION_X, RECIPIENT_A1, REPORT_VERSION_X, TENANT,
    WEBHOOK_KEY_ID, WEBHOOK_SECRET, send_receipt, sign_webhook,
)
from modules.crm.domain import OwnershipProjection
from modules.legendflow_delivery import plugin
from modules.legendflow_delivery.composition import ScopedHistoryAuthority
from modules.legendflow_delivery.ports import HistoryGrant
from modules.legendflow_delivery.domain import ActorContext, UnauthorizedError, wire_time
from modules.legendflow_delivery.repository import Scope
from test_ux5_host_composition import _Upstream, _as, _configured, _deliver, create_app
from test_ux5_remaining_delivery_flows import decision
from test_ux5_persistent_composition import _created, _host, cluster, pg

WEBHOOK_PATH = "/api/v1/webhooks/message-receipts"
#: dispatch_publication's own key format (publication_id:recipient_id:channel); predictable
#: without reading anything back, since there is exactly one recipient/channel in this fixture.
DISPATCH_KEY = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"


def _build_service(dsn, channel_send=None):
    return _host(dsn, channel_send=channel_send).service(environment="test")


def _consume_in_new_process(dsn, event):
    consumer = _host(dsn).consumer(tenant_id=TENANT, environment="test")
    result = consumer.consume(event)
    return os.getpid(), result.status, result.result_code


def test_inbox_ordering_after_restart_distinguishes_contract_from_entitlement(pg, member_a):
    """M02 may use the same UUID for two unrelated aggregate types."""
    from unittest.mock import Mock
    from test_contract_worker_http import _envelope

    consumer = _host(pg.dsn).consumer(tenant_id=TENANT, environment="test")
    assert consumer.consume(_created()).status == "applied"
    unrelated = _envelope("contract.terminated", "contract", ENTITLEMENT_A1, {
        "contract_id": ENTITLEMENT_A1, "customer_id": MEMBER_B, "terminated_at": "2026-11-22T00:00:00Z",
        "refund_evaluation_required": False,
    }, producer="M02", event_id=str(uuid4()))
    assert consumer.consume(unrelated).status == "applied"
    revoked = _envelope("entitlement.changed", "entitlement", ENTITLEMENT_A1, {
        "entitlement_id": ENTITLEMENT_A1, "customer_id": MEMBER_A, "contract_id": str(uuid4()),
        "state": "revoked", "decision_id": str(uuid4()), "valid_until": "2027-01-01T00:00:00Z",
    }, producer="M02", event_id=str(uuid4()))
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        pid, status, result = pool.submit(_consume_in_new_process, pg.dsn, revoked).result()
    assert pid != os.getpid() and status == "applied"
    assert consumer.consume(revoked).status == "duplicate"
    rebuilt = _host(pg.dsn)
    rebuilt.channel_send.send = Mock(wraps=rebuilt.channel_send.send)
    tally = rebuilt.dispatch_worker(environment="test").run_once("restart", TENANT)
    assert (result, tally.suppressed, tally.accepted) == ("entitlement_projection_updated", 1, 0)
    rebuilt.channel_send.send.assert_not_called()
    assert rebuilt.service(environment="test").get_member_feed(member_a).data["items"] == []


def _dispatch_and_deliver(dsn, webhook_idempotency_key):
    """Process 1: dispatch, send successfully, then a provider 'delivered' webhook receipt."""
    service = _build_service(dsn)
    service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id="c0000000-0000-0000-0000-000000000001")
    jobs = service.lease_jobs("worker-1", TENANT)
    outcome = service.process_job("worker-1", TENANT, jobs[0].id)
    delivery_id = outcome.message_id

    now = NOW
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
    state = service.repository.read(lambda state: state, scope=Scope(TENANT, area="staff_list"))
    (message,) = state.deliveries.values()
    (attempt,) = state.attempts.values()
    (receipt,) = state.receipts.values()
    job = state.jobs[TENANT, state.job_by_message[TENANT, message.id]]
    assert job.message_id == receipt.message_id == attempt.message_id == message.id
    assert (job.status, message.status, receipt.receipt_type, attempt.outcome) == ("sent", "delivered", "delivered", "accepted")
    assert attempt.provider_message_id == message.provider_message_ref == f"synthetic-{DISPATCH_KEY}"
    assert state.delivery_by_idempotency_key[TENANT, DISPATCH_KEY] == message.id
    assert state.receipt_index[TENANT, receipt.provider, receipt.provider_event_id] == receipt.id
    return os.getpid(), page.data


def _replay_webhook(dsn, webhook_idempotency_key, body, timestamp, nonce, signature):
    """Process 3: replays the exact same webhook request process 1 made."""
    raw_body = json.dumps(body, sort_keys=True).encode("utf-8")
    service = _build_service(dsn)
    with pytest.raises(UnauthorizedError, match="nonce"):
        service.receive_message_receipt(
            body, idempotency_key=webhook_idempotency_key, key_id=WEBHOOK_KEY_ID, timestamp=timestamp,
            nonce=nonce, signature=signature, method="POST", path=WEBHOOK_PATH, raw_body=raw_body,
        )
    nonce = "r" * 16
    signature = sign_webhook(WEBHOOK_SECRET, timestamp=timestamp, nonce=nonce, method="POST", path=WEBHOOK_PATH, raw_body=raw_body)
    response = service.receive_message_receipt(
        body, idempotency_key=webhook_idempotency_key, key_id=WEBHOOK_KEY_ID, timestamp=timestamp, nonce=nonce,
        signature=signature, method="POST", path=WEBHOOK_PATH, raw_body=raw_body, correlation_id="c0000000-0000-0000-0000-000000000003",
    )
    return os.getpid(), response.idempotency_replayed, response.data


def _redispatch(dsn):
    service = _build_service(dsn)
    summary = service.dispatch_publication(TENANT, PUBLICATION_X, correlation_id="c0000000-0000-0000-0000-000000000099")
    assert not service.lease_jobs("restart", TENANT)
    return os.getpid(), {"created": summary.created, "suppressed": summary.suppressed, "skipped_existing": summary.skipped_existing}


def test_two_process_recovery_reads_back_full_delivery_attempt_receipt_and_job_state(pg):
    key = "webhook-recovery-key-01"
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        first_pid, delivery_id, body, timestamp, nonce, signature = pool.submit(_dispatch_and_deliver, pg.dsn, key).result()
        second_pid, page = pool.submit(_read_back, pg.dsn).result()
        third_pid, replayed, replay_data = pool.submit(_replay_webhook, pg.dsn, key, body, timestamp, nonce, signature).result()

    assert len({first_pid, second_pid, third_pid, os.getpid()}) == 4, "each step must run in a genuinely separate OS process"
    assert replayed is True and replay_data["event_id"] == body["event_id"]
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
    from modules.legendflow_delivery.ports import FakeChannelSendPort

    host = _host(dsn)
    service = host.service(environment="test")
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

    host.clock.advance(30)
    jobs = service.lease_jobs("worker-2", TENANT)
    assert [job.id for job in jobs] == [job_id]
    outcome = service.process_job("worker-2", TENANT, job_id)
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


def _backup(cluster, source):
    name = "backup_" + uuid4().hex
    with psycopg.connect(cluster[0], dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(source)))
    return name


@pytest.mark.parametrize("kind", ["withdrawn", "corrected"])
def test_notice_after_restore_has_separate_receipt(pg, cluster, kind):
    pg.db.execute(Path("database/proposals/ux-v5/delivery/notice.sql").read_text())
    host = _host(pg.dsn)
    port = host.channel_send
    port.send, port.lookup = Mock(wraps=port.send), Mock(wraps=port.lookup)
    assert host.consumer(tenant_id=TENANT, environment="test").consume(_created()).status == "applied"
    source = pg.db.info.dbname
    pg.db.close()
    backup = _backup(cluster, source)
    assert host.dispatch_worker(environment="test").run_once("first", TENANT).accepted == 1
    restored = _host(make_conninfo(pg.dsn, dbname=backup), channel_send=port)
    worker = restored.dispatch_worker(environment="test")
    assert worker.run_once("restored", TENANT).accepted == 1
    assert (port.lookup.call_count, port.send.call_count) == (1, 1)
    actor = ActorContext(TENANT, OPERATOR, frozenset({"delivery_operator"}))
    service = restored.service(environment="test")

    def confirm(row):
        send_receipt({"service": service, "clock": restored.clock}, {
            "delivery_id": row["id"], "provider_message_ref": row["provider_message_ref"],
            "event_id": str(uuid4()), "provider_status": "delivered", "provider_occurred_at": wire_time(NOW),
            "provider_receipt_asset_id": "71000000-0000-0000-0000-000000000001",
        }, idempotency_key=str(uuid4()), nonce=str(uuid4()))

    original, = service.list_deliveries(actor).data["items"]
    confirm(original)
    event = decision(kind)
    event.update(sequence_no=2, aggregate_version=2, event_id=str(uuid4()))
    consumer = restored.consumer(tenant_id=TENANT, environment="test")
    assert consumer.consume(event).status == "applied"
    assert consumer.consume(event).status == "duplicate"
    queued = _backup(cluster, backup)
    assert worker.run_once("notice", TENANT).accepted == 1
    # Restore the queue from before the notice send too. Both messages must
    # recover by provider key, with one physical send each.
    recovered = _host(make_conninfo(pg.dsn, dbname=queued), channel_send=port)
    assert recovered.dispatch_worker(environment="test").run_once("retry", TENANT).accepted == 1
    assert (port.lookup.call_count, port.send.call_count) == (2, 2)
    service = recovered.service(environment="test")
    notice, before = service.list_deliveries(actor).data["items"]
    assert notice["purpose"] == kind + "_notice" and before["purpose"] == "service"
    assert notice["provider_message_ref"] != before["provider_message_ref"]
    assert notice["replaces_delivery_id"] == before["id"] == original["id"]
    confirm(notice)
    rows = recovered.service(environment="test").list_deliveries(actor).data["items"]
    assert {row["state"] for row in rows} == {"delivered"}
    assert len({row["receipts"][0]["id"] for row in rows}) == 2


@pytest.mark.parametrize("restore", ["blank", "rebuild", "both"])
def test_pg_consumer_restore_per_channel(pg, cluster, member_a, operator, monkeypatch, tmp_path, restore):
    from types import SimpleNamespace
    from test_ux5_postgres_repository import BIND, KEYS, _instance

    host = _instance(pg)
    host.service(environment="test").bind_member_channel(member_a, BIND, idempotency_key="bind-line-0001")
    event = _created()

    def enqueue(target):
        consumer = target.consumer(tenant_id=TENANT, environment="test")
        assert consumer.consume(event).status == "applied"
        assert consumer.consume(event).status == "duplicate"

    def ids(target):
        return {item["id"] for item in target.service(environment="test").list_deliveries(operator).data["items"]}

    if restore == "blank":
        enqueue(host)
    source = pg.db.info.dbname
    pg.db.close()
    backup = _backup(cluster, source)
    if restore != "blank":
        enqueue(host)
    original = ids(host)
    assert host.dispatch_worker(environment="test").run_once("initial", TENANT).accepted == 3
    if restore != "rebuild":
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "replacement"))
    if restore == "both":
        monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", "1")
    restored = _instance(SimpleNamespace(dsn=make_conninfo(pg.dsn, dbname=backup)), like=host)
    if restore != "blank":
        enqueue(restored)
        assert ids(restored).isdisjoint(original)
    else:
        assert ids(restored) == original
    assert restored.dispatch_worker(environment="test").run_once("restart", TENANT).accepted == 3
    assert sorted(host.channel_send.sent) == sorted(host.channel_send.looked_up) == sorted(KEYS)


HISTORY_URL = "/api/v1/deliveries"


def test_configured_history_scope(pg):
    upstream = _Upstream()
    for role in ("sales", "delivery_supervisor"):
        upstream.principals[role] = replace(upstream.principals["operator"], roles=frozenset({role}))
    runtime = _configured(pg.dsn, upstream)
    grant = HistoryGrant(tenant_id=TENANT, actor_id=OPERATOR, customer_id=MEMBER_A, role="sales",
                         valid_until=NOW + timedelta(minutes=1),
                         publications=((PUBLICATION_X, REPORT_VERSION_X, "adopted"),))

    class Source:
        is_fake = False
        current = grant

        def resolve(self, context, customer_id):
            return self.current

    source = Source()
    runtime.m09_host = replace(runtime.m09_host, history_authority=source)
    plugin.register(runtime)
    with TestClient(create_app(runtime)) as client:
        delivery_id, _ = _deliver(runtime.m09_host, client)
        params = {"customer_id": MEMBER_A}

        def read(role="sales", **query):
            return client.get(HISTORY_URL, headers=_as(role), params={**params, **query})

        assert read().json()["items"][0]["adoption_status"] == "adopted"
        for source.current in (None, replace(grant, actor_id=MEMBER_A), replace(grant, tenant_id=MEMBER_A),
                               replace(grant, valid_until=NOW), replace(grant, customer_id=OPERATOR)):
            assert read(cursor=delivery_id).status_code == 403
        source.current = replace(grant, role="delivery_supervisor", publications=())
        assert read("delivery_supervisor").json()["items"] == []
        source.current = replace(grant, role="delivery_supervisor")
        assert read("delivery_supervisor").json()["items"][0]["id"] == delivery_id
        assert read("delivery_supervisor", check_delivery_id=delivery_id).status_code == 403


def test_configured_resolver_uses_live_crm_and_rejects_untrusted_sources(pg):
    upstream = _Upstream()
    upstream.principals["sales"] = replace(upstream.principals["operator"], roles=frozenset({"sales"}))
    runtime = _configured(pg.dsn, upstream)
    host = runtime.m09_host
    current = OwnershipProjection(TENANT, MEMBER_A, OPERATOR, "active", NOW, assignment_id="assignment", effective_at=NOW)

    class Sources:
        is_fake = True
        owner = current
        reassigned = False

        def ownership(self, tenant, customer):
            assert (tenant, customer) == (TENANT, MEMBER_A)
            return self.owner

        def self_reports(self, context, customer):
            if self.reassigned:
                self.owner = replace(current, salesperson_id=MEMBER_A)
            return {(PUBLICATION_X, REPORT_VERSION_X): "not_adopted"}

        def supervisor_grant(self, context, customer):
            return None

    sources = Sources()
    authority = ScopedHistoryAuthority(host.repository, sources, host.clock)
    runtime.m09_host = replace(host, history_authority=authority)
    with pytest.raises(RuntimeError, match="trusted"):
        plugin.register(runtime)
    assert not runtime.routers
    sources.is_fake = False  # Synthetic upstream standing in at the trusted host boundary.
    plugin.register(runtime)
    with TestClient(create_app(runtime)) as client:
        _deliver(runtime.m09_host, client)

        def read():
            return client.get(HISTORY_URL, params={"customer_id": MEMBER_A}, headers=_as("sales"))

        assert read().json()["items"][0]["adoption_status"] == "not_adopted"
        for sources.owner in (None, replace(current, tenant_id=MEMBER_A), replace(current, customer_id=OPERATOR),
                              replace(current, effective_at=NOW + timedelta(seconds=1)),
                              replace(current, in_company_pool=True), replace(current, state="superseded")):
            assert read().status_code == 403
        sources.owner = current
        sources.reassigned = True
        assert read().status_code == 403

    missing = _configured(pg.dsn, upstream)
    plugin.register(missing)
    with TestClient(create_app(missing)) as client:
        assert client.get(HISTORY_URL, params={"customer_id": MEMBER_A}, headers=_as("sales")).status_code == 403
