"""Minimal reproductions of the UX5-OPS gaps for the acceptance review.

Not collected by the suites. Run G3 separately while restore remains blocked.
"""
from datetime import timedelta
import importlib.util
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from modules.legendflow_delivery.ports import SendOutcome
from modules.publication.domain import ActorContext, canonical_hash, utc_now
from modules.publication.ports import (
    AudienceCandidate,
    FakeContentAssetStore,
    FakeEntitlementAudienceRegistry,
    FakeEvidenceStore,
    FakeReportBundleRegistry,
)
from modules.publication.repository import InMemoryRepository
from modules.publication.service import PublicationService
from qa.test_ux_v4_recovery import QUEUE, auth, platform  # noqa: F401
from workers.tasks.legendflow_delivery.tasks import DispatchWorker
from workers.tasks.publication.consumer import M08EventConsumer
from workers.tasks.publication.tasks import LocalEventBus, OutboxPublisher, PublicationWorker, UnknownExternalResult

_path = Path(__file__).parents[1] / "legendflow_delivery/conftest.py"
_spec = importlib.util.spec_from_file_location("m09_open_gap_fixtures", _path)
fixtures = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixtures)
isolated_journal = fixtures.isolated_journal
m09 = fixtures.m09


@pytest.mark.parametrize("reply", ["original", "unknown", "wrong_key", "wrong_reference"])
def test_g18_a_delivery_sent_after_the_backup_is_looked_up_before_sending(m09, monkeypatch, reply):
    fixtures.set_entitlement(m09, state="active")
    fixtures.seed_publication(m09)
    fixtures.dispatch(m09)
    backup = m09["repository"].snapshot()
    channel = m09["channel_send"]
    channel.send, channel.lookup = Mock(wraps=channel.send), Mock(wraps=channel.lookup)
    assert DispatchWorker(m09["service"]).run_once("after-backup", fixtures.TENANT).accepted == 1
    assert (channel.lookup.call_count, channel.send.call_count) == (0, 1)

    original, = m09["repository"].snapshot().deliveries.values()
    key, ref = original.provider_idempotency_key, original.provider_message_ref
    assert key == channel.send.call_args.args[2] and ref
    m09["repository"].replace_for_test(backup)
    if reply != "original":
        monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", "1")
    if reply == "unknown":
        channel.lookup.return_value = SendOutcome("unknown")
    elif reply != "original":
        channel.lookup.return_value = SendOutcome(
            "accepted", ref if reply == "wrong_key" else "unrelated",
            idempotency_key=key if reply == "wrong_reference" else "unrelated",
        )
    worker = DispatchWorker(m09["service"])
    result = worker.run_once("restored", fixtures.TENANT)
    channel.lookup.assert_called_once_with(original.channel, key)
    channel.send.assert_called_once()
    if reply != "original":
        assert result.unknown == 1
        assert m09["repository"].snapshot().deliveries[fixtures.TENANT, original.id].provider_message_ref is None
        monkeypatch.delenv("LONGHAO_DELIVERY_LOOKUP_ONLY")
        m09["clock"].advance(60)
        channel.lookup.reset_mock(return_value=True)
        result = worker.run_once("confirmed", fixtures.TENANT)
        channel.lookup.assert_called_once_with(original.channel, key)
    assert result.accepted == 1
    restored, = m09["repository"].snapshot().deliveries.values()
    assert (restored.id, restored.provider_idempotency_key, restored.provider_message_ref) == (original.id, key, ref)
    channel.send.assert_called_once()


@pytest.mark.parametrize("kind, persona", [
    ("publication", "compliance-reviewer"), ("legendflow_sync", "delivery-operator"),
])
def test_g3_an_unknown_result_has_a_recovery_list(platform, kind, persona):  # noqa: F811
    client, _ = platform
    response = client.get(QUEUE, params={"kind": kind}, headers=auth(persona))
    assert response.status_code == 200, (response.status_code, response.json()["code"])


def _create_formal_publication_outbox_event(repository: InMemoryRepository):
    now = utc_now()
    tenant = fixtures.TENANT
    analyst = ActorContext(tenant, str(uuid4()), frozenset({"analyst"}))
    instrument = {"market": "TWSE", "instrument_code": "2330", "instrument_type": "equity"}
    report_bundles = FakeReportBundleRegistry()
    entitlements = FakeEntitlementAudienceRegistry()
    service = PublicationService(
        repository, FakeContentAssetStore(), FakeEvidenceStore(), report_bundles, entitlements, clock=lambda: now,
    )
    series = service.create_recommendation_series(
        analyst,
        {
            "instrument_ref": instrument,
            "strategy_scope_ref": "probe-g3-strategy",
            "research_origin_ref": {"system": "pantheon", "external_id": "probe-g3", "kind": "research_candidate"},
        },
        idempotency_key="probe-g3-series",
    ).data
    report_version_id = str(uuid4())
    version = service.create_recommendation_version(
        analyst,
        series["id"],
        {
            "action": "entry",
            "rationale": "synthetic probe g3",
            "supporting_report_version_ids": [report_version_id],
            "valid_from": now.isoformat().replace("+00:00", "Z"),
            "valid_until": (now + timedelta(hours=6)).isoformat().replace("+00:00", "Z"),
            "source_candidate_id": str(uuid4()),
        },
        expected_version=1,
        idempotency_key="probe-g3-version",
    ).data
    stored_version = repository.snapshot().versions[(tenant, version["id"])]
    report_content_sha256 = "a" * 64
    bundle_manifest_sha256 = "b" * 64
    report_bundles.register(
        tenant, report_version_id, version["id"],
        content_sha256=stored_version.content_sha256,
        report_content_sha256=report_content_sha256,
        bundle_manifest_sha256=bundle_manifest_sha256,
    )
    entitlements.set_candidates(tenant, instrument, (
        AudienceCandidate(
            customer_id=str(uuid4()),
            entitlement_id=str(uuid4()),
            contract_id=str(uuid4()),
            entitlement_version=1,
            eligible=True,
            reason_code="active_entitlement",
        ),
    ))
    verified_at = now.isoformat().replace("+00:00", "Z")
    valid_until = (now + timedelta(hours=6)).isoformat().replace("+00:00", "Z")
    payload = {
        "report_version_id": report_version_id,
        "signature_id": str(uuid4()),
        "report_content_sha256": report_content_sha256,
        "bundle_manifest_sha256": bundle_manifest_sha256,
        "signed_file_sha256": "c" * 64,
        "verified_at": verified_at,
        "valid_until": valid_until,
    }
    M08EventConsumer(service).consume({
        "event_id": str(uuid4()),
        "event_type": "report.signature_verified",
        "schema_version": "1.0.0",
        "tenant_id": tenant,
        "producer": "M07",
        "aggregate_type": "report_version",
        "aggregate_id": report_version_id,
        "aggregate_version": 1,
        "sequence_no": 1,
        "occurred_at": verified_at,
        "emitted_at": verified_at,
        "correlation_id": str(uuid4()),
        "causation_id": None,
        "idempotency_key": "probe-g3-sig-0001",
        "classification": "research_confidential",
        "payload_sha256": canonical_hash(payload),
        "payload": payload,
    })
    assert PublicationWorker(service).run_once("probe-g3-worker").processed == 1
    (event,) = repository.snapshot().outbox.values()
    return event


def test_g3_the_publication_outbox_already_keeps_an_unknown_result():
    """Passes today: the source fact exists, so G3 needs a reader and not a new outbox state."""
    repository, bus = InMemoryRepository(), LocalEventBus()
    event = _create_formal_publication_outbox_event(repository)
    bus.publish = Mock(side_effect=UnknownExternalResult(event.event_id))
    bus.lookup = Mock(wraps=bus.lookup)
    assert OutboxPublisher(repository, bus).run_once("worker").retried == 1
    kept = repository.read(lambda state: state.outbox[event.tenant_id, event.event_id])
    assert (kept.status, kept.last_error_code) == ("retry", "publisher_unknown")
    assert bus.publish.call_count == 1
    assert bus.lookup.call_count == 1
    assert bus.lookup(event.event_id) == "not_found"


@pytest.mark.parametrize("code", [
    "lookup_unavailable", "lookup_envelope_mismatch", "lookup_broker_contradiction",
    "send_journal_not_configured", "send_journal_missing", "send_journal_table_missing",
    "send_journal_corrupted", "send_journal_locked_after_claim", "send_journal_unavailable_after_claim",
    "send_journal_claim_stale", "send_journal_unreserved", "send_journal_envelope_mismatch",
    "send_journal_db_contradiction", "send_journal_action_conflict", "send_journal_broker_contradiction",
    "send_journal_locked", "send_journal_unavailable",
    "send_journal_locked_on_takeover", "send_journal_unavailable_on_takeover",
])
def test_publication_stop_investigation(platform, monkeypatch, code):
    from modules.publication.ports import EventLookupResult
    from modules.publication.send_journal import SendJournalError
    from tests.modules.recovery.test_recovery_workers import investigate, publication, queue

    client, world = platform
    binding = world.modules["M08"]
    repo = binding.repository
    uid = publication(world, "publication.withdrawn")
    actor = "compliance-reviewer"
    bus = binding.services["publication_lookup"] = LocalEventBus()
    bus.failure_mode = "timeout"
    bus.publish = Mock(wraps=bus.publish)
    clock = [utc_now()]
    worker = OutboxPublisher(repo, bus, clock=lambda: clock[0])
    preclaim = code.removesuffix("_on_takeover") in {"send_journal_locked", "send_journal_unavailable"}
    if preclaim:
        # A first lock error cannot follow a timeout, which already has a claim.
        if code.endswith("_on_takeover"):
            assert worker._lease("stalled", 1) == [(world.tenant_id, uid)]
            clock[0] += timedelta(seconds=31)
    else:
        assert worker.run_once("first").retried == 1
        assert queue(client, "publication", actor)[uid]["domain_state"] == "publication.withdrawn:local_bus_timeout"
        clock[0] += timedelta(minutes=10)

    if code == "lookup_unavailable":
        bus.lookup_mode = "unavailable"
    elif code == "lookup_envelope_mismatch":
        bus.envelopes[uid] = {"other": True}
    elif code == "lookup_broker_contradiction":
        bus.lookup = Mock(return_value=EventLookupResult("confirmed_not_sent", {"other": True}))
    elif code == "send_journal_not_configured":
        monkeypatch.setattr(repo, "send_journal", None)
    else:
        # Inject storage faults at the journal boundary. Exercise worker code
        # mapping, source classification, access checks and commands for real.
        fault = code.removesuffix("_after_claim").removesuffix("_on_takeover")
        retryable = fault in {"send_journal_locked", "send_journal_unavailable", "send_journal_claim_stale"}
        method = "claim"
        if fault in {"send_journal_broker_contradiction", "send_journal_claim_stale"}:
            bus.lookup_mode = "confirmed_not_sent"
            method = "reclaim_for_confirmed_resend"
        error = SendJournalError(fault, "synthetic journal fault", retryable=retryable)
        monkeypatch.setattr(repo.send_journal, method, Mock(side_effect=error))

    worker.run_once("next")
    event = repo.read(lambda state: state.outbox[world.tenant_id, uid])
    assert event.last_error_code == code
    assert event.status in {"retry", "dead_letter"}
    row = queue(client, "publication", actor)[uid]
    assert row["state"] == "unknown"
    assert row["domain_state"] == f"publication.withdrawn:{code}"
    # An independent query still cannot prove acceptance.
    binding.services["publication_lookup"] = LocalEventBus()
    result = investigate(client, "publication", uid, actor)
    assert [item["action"] for item in result["timeline"]] == ["query_original", "handoff"]
    assert bus.publish.call_count == int(not preclaim)
