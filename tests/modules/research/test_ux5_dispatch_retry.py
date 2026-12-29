"""UC-07-C. Exercise M09's real lease, inbox and receipt paths with fake ports."""
import json
from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from longhao_platform.contracts import ROOT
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
