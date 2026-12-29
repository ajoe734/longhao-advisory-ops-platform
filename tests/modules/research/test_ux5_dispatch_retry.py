"""UC-07-C. Exercise M09's real lease, inbox and receipt paths with fake ports."""
import json
from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from longhao_platform.contracts import ROOT
from qa.test_ux_v4_research import platform  # noqa: F401
from modules.legendflow_delivery.domain import DependencyUnavailableError, canonical_hash, wire_time
from tests.modules.legendflow_delivery.conftest import (
    ENTITLEMENT_A1, MEMBER_A, PUBLICATION_X, TENANT, dispatch, isolated_journal, m09, seed_publication, send_receipt, set_entitlement,
)
from workers.tasks.legendflow_delivery.consumer import M09EventConsumer
from workers.tasks.legendflow_delivery.tasks import DispatchWorker


@pytest.fixture
def queued(m09, monkeypatch):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    channel = m09["channel_send"]
    monkeypatch.setattr(channel, "send", Mock(wraps=channel.send))
    monkeypatch.setattr(channel, "lookup", Mock(wraps=channel.lookup))
    return m09, DispatchWorker(m09["service"])


def test_unavailable_report_exhausts_only_its_own_job(queued):
    env, worker = queued
    repo, clock = env["repository"], env["clock"]
    original, = repo.snapshot().jobs.values()
    other = str(uuid4())
    seed_publication(env, publication_id=other, recipient_id=str(uuid4()))
    dispatch(env, other)
    check = Mock(side_effect=DependencyUnavailableError("offline"))
    env["publications"].guard_report(TENANT, PUBLICATION_X, check)
    for attempt in range(1, 6):
        result = worker.run_once("dispatch", TENANT)
        assert result.accepted == int(attempt == 1)
        assert result.dead_lettered == int(attempt == 5)
        state = repo.snapshot()
        job = state.jobs[TENANT, original.id]
        assert job.attempt_count == attempt and not state.provider_pending
        assert job.message_id == original.message_id and job.lease_owner is None
        if attempt < 5:
            assert job.status == "retry"
            clock.advance(2 ** attempt - 1)
            assert not worker.run_once("dispatch", TENANT).leased
            clock.advance(1)
    assert job.status == "dead_letter" and job.dead_letter_event_id
    clock.advance(600)
    assert not worker.run_once("dispatch", TENANT).leased
    assert check.call_count == 5
    env["channel_send"].send.assert_called_once()
    assert env["channel_send"].send.call_args.args[2].startswith(other)
    env["channel_send"].lookup.assert_not_called()


def _stop(env, kind):
    name = "publication.withdrawn" if kind == "withdraw" else "entitlement.changed"
    event = json.loads((ROOT / f"events/examples/{name}.v1.json").read_text())
    event["tenant_id"] = TENANT
    if kind == "withdraw":
        event["aggregate_id"] = event["payload"]["publication_id"] = PUBLICATION_X
    else:
        event["aggregate_id"] = event["payload"]["entitlement_id"] = ENTITLEMENT_A1
        event["payload"].update(customer_id=MEMBER_A, state="suspended")
    event["payload_sha256"] = canonical_hash(event["payload"])
    assert M09EventConsumer(env["repository"], env["service"]).consume(event).status == "applied"


@pytest.mark.parametrize("race", ["lease", "receipt", "withdraw", "revoke", "later_withdraw", "later_revoke", "snapshot"])
def test_interrupted_read_respects_current_job(queued, race):
    env, worker = queued
    repo, clock, publications = env["repository"], env["clock"], env["publications"]
    initial, = repo.snapshot().jobs.values()

    def interrupt(*args):
        if race == "lease":
            clock.advance(31)
        elif race == "receipt":
            send_receipt(env, {
                "event_id": str(uuid4()), "provider_message_ref": "synthetic-confirmed",
                "delivery_id": initial.message_id, "provider_status": "delivered",
                "provider_occurred_at": wire_time(clock()), "provider_receipt_asset_id": str(uuid4()),
            }, idempotency_key=str(uuid4()))
        elif race in {"withdraw", "revoke"}:
            _stop(env, race)
        raise ConnectionError()

    publications.guard_report(TENANT, PUBLICATION_X, interrupt)
    result = worker.run_once("dispatch", TENANT)
    state = repo.snapshot()
    assert not state.provider_pending
    job = state.jobs[TENANT, initial.id]
    if race.startswith("later_") or race == "snapshot":
        assert (job.status, job.attempt_count) == ("retry", 1)
        if race == "snapshot":
            original = publications.get(TENANT, PUBLICATION_X)
            publications.register(TENANT, replace(original, signature_id=str(uuid4())))
        else:
            _stop(env, race.removeprefix("later_"))
        publications.guard_report(TENANT, PUBLICATION_X, lambda *_: True)
        clock.advance(2)
        worker.run_once("dispatch", TENANT)
    else:
        assert job.attempt_count == 0
    state = repo.snapshot()
    row = state.deliveries[TENANT, initial.message_id]
    if race == "lease":
        assert result.lease_lost == 1 and job.status == "leased"
    elif race == "receipt":
        assert row.status == "delivered" and job.status == "sent"
    else:
        assert row.status == "suppressed" and state.jobs[TENANT, initial.id].status == "cancelled"
        if race == "snapshot":
            assert row.suppression_reason == "report_not_readable"
    assert not state.provider_pending
    env["channel_send"].send.assert_not_called()
    env["channel_send"].lookup.assert_not_called()


@pytest.mark.parametrize("port,method", [
    ("publications", "get"), ("publications", "permits"),
    ("publications", "report_readable"), ("entitlements", "current"),
])
def test_dependency_error_does_not_commit_or_send(m09, monkeypatch, port, method):
    set_entitlement(m09)
    snapshot = seed_publication(m09)
    service, repo = m09["service"], m09["repository"]
    event = json.loads((ROOT / "events/examples/publication.created.v1.json").read_text())
    event.update(tenant_id=TENANT, aggregate_id=PUBLICATION_X)
    event["payload"].update(publication_id=PUBLICATION_X, report_version_id=snapshot.report_version_id,
                            signature_id=snapshot.signature_id, valid_until=wire_time(snapshot.valid_until))
    event["payload_sha256"] = canonical_hash(event["payload"])
    consumer = M09EventConsumer(repo, service)

    def offline(*args):
        raise DependencyUnavailableError("synthetic outage")

    with monkeypatch.context() as patch:
        patch.setattr(m09[port], method, offline)
        result = consumer.consume(event)
        assert (result.status, result.result_code) == ("retry", "publication_dependency_unavailable")
        state = repo.snapshot()
        assert not state.inbox and not state.publications and not state.jobs and not state.deliveries
    assert consumer.consume(event).status == "applied"
    assert consumer.consume(event).status == "duplicate"
    row, = repo.snapshot().deliveries.values()
    worker = DispatchWorker(service)
    with monkeypatch.context() as patch:
        patch.setattr(m09[port], method, offline)
        patch.setattr(m09["channel_send"], "send", Mock(side_effect=AssertionError("premature send")))
        assert service._check_original_link(row) == "unavailable"
        assert worker.run_once("dispatch", TENANT).unknown == 1
        state = repo.snapshot()
        job, = state.jobs.values()
        assert (job.message_id, job.status, job.attempt_count) == (row.id, "retry", 1)
        assert not state.provider_pending and not state.attempts
    m09["clock"].advance(2)
    assert worker.run_once("dispatch", TENANT).accepted == 1
    assert worker.run_once("dispatch", TENANT).leased == 0
    assert service._check_original_link(row) == "readable"


def test_already_excluded_recipient_has_no_live_right_and_cannot_block_others(m09):
    set_entitlement(m09)
    seed_publication(m09)
    recipients = m09["recipients"]
    active, = recipients.recipients(TENANT, PUBLICATION_X)
    excluded = replace(active, recipient_id=str(uuid4()), customer_id=str(uuid4()), entitlement_id=str(uuid4()),
                       eligible=False, eligibility_reason="contract_terminated")
    recipients.set(TENANT, PUBLICATION_X, [active, excluded])
    summary = dispatch(m09)
    assert (summary.created, summary.suppressed) == (1, 1)
    assert DispatchWorker(m09["service"]).run_once("dispatch", TENANT).accepted == 1
    rows = {m.recipient_id: m for m in m09["repository"].snapshot().deliveries.values()}
    assert rows[active.recipient_id].status == "accepted"
    assert rows[excluded.recipient_id].suppression_reason == "contract_terminated"


def test_exhausted_preflight_is_visible_and_only_original_can_be_redriven(platform, monkeypatch):
    from qa.test_ux_v5_research import Desk, _check_receipts, _subscribed_request
    from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import _MutableClock, _pause_m09_dispatch
    from tests.modules.legendflow_delivery.test_ux5_redrive_preflight import _redrive, _work

    desk = Desk(*platform)
    _, version, access, request = _subscribed_request(desk)
    service = desk.world.service("M09", "service")
    channel = service.channel_send
    monkeypatch.setattr(channel, "send", Mock(wraps=channel.send))
    with _pause_m09_dispatch(desk.world):
        assert desk.answer(version, request) == "accepted"
    clock = _MutableClock()
    monkeypatch.setattr(service, "_clock", clock)
    worker = DispatchWorker(service)
    with monkeypatch.context() as outage:
        outage.setattr(access, "content_sha256", Mock(side_effect=TimeoutError()))
        for delay in (0, 2, 4, 8, 16):
            clock.advance(delay)
            assert worker.run_once("dispatch", desk.world.tenant_id).leased == 1
        state = service.repository.snapshot()
        job, = state.jobs.values()
        assert job.status == "dead_letter" and job.attempt_count == 5
        assert not state.provider_pending and not state.attempts
        outcome = desk.outcome(version)
        item, = outcome["delivery"]["items"]
        assert outcome["reading"]["state"] == "blocked"
        assert item["state"] == "exception" and item["failed"] == 1
        before = _work(service)
        denied = _redrive(desk.seed, job, "preflight-still-down")
        assert denied.status_code == 409 and denied.json()["code"] == "report_not_readable"
        assert _work(service) == before
    item, = desk.outcome(version)["delivery"]["items"]
    assert item["state"] == "exception" and item["failed"] == 1 and not item["waiting"]
    channel.send.assert_not_called()
    assert _redrive(desk.seed, job, "preflight-restored").status_code == 202
    desk.world.tick()
    channel.send.assert_called_once()
    assert desk.count() == (1, 1, 1)
    _check_receipts(desk, version)
