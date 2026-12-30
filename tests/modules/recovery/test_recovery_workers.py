"""UC-21-C. Only the external endpoints are synthetic."""
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest

from modules.customer_identity_application.domain import Job, RegistrationCorrectionRequest
from modules.publication.domain import OutboxEvent, Publication, utc_now
from modules.publication.ports import EventLookupResult
from qa.test_ux_v4_recovery import QUEUE, act, auth, get, platform  # noqa: F401
from tests.modules.customer_identity_application.test_ux5_profile_subflow_behavior import Desk
from workers.tasks.publication.tasks import LocalEventBus, OutboxPublisher
from workers.tasks.customer_identity_application import tasks as correction


def publication(world, event_type):
    tenant, uid, now = world.tenant_id, str(uuid4()), utc_now()
    event = OutboxEvent(uid, event_type, tenant, "publication", str(uuid4()), 1, 1,
                        str(uuid4()), None, "private-key", "internal", {}, now, now)
    repo = world.modules["M08"].repository
    version_id = str(uuid4())
    record = Publication(
        id=event.aggregate_id, tenant_id=tenant, recommendation_version_id=version_id,
        report_version_id=str(uuid4()), signature_id=str(uuid4()), recommendation_version_ids=[version_id],
        bundle_manifest_sha256="a" * 64, created_from_signature_event_id=str(uuid4()),
        audience_snapshot_id=str(uuid4()), valid_until=now + timedelta(days=1), created_at=now, updated_at=now,
        state={"publication.created": "published", "publication.corrected": "corrected",
               "publication.withdrawn": "withdrawn"}[event_type],
    )

    def seed(state):
        state.publications[tenant, record.id] = record
        error = repo.send_journal.reserve(event, record.recommendation_version_id)
        assert error is None
        state.outbox[tenant, uid] = event

    repo.atomic(seed)
    return uid


def publication_envelope(world, uid):
    return world.modules["M08"].repository.read(lambda s: s.outbox[world.tenant_id, uid].envelope())


def queue(client, kind, actor):
    response = client.get(QUEUE, params={"kind": kind}, headers=auth(actor))
    assert response.status_code == 200
    return {row["id"]: row for row in response.json()["items"]}


@pytest.mark.parametrize("mode", ["timeout", "unknown", "rejected"])
def test_publication_worker(platform, mode):
    client, world = platform
    repo = world.modules["M08"].repository
    events = {publication(world, name): name for name in
              ("publication.created", "publication.withdrawn", "publication.corrected")}
    bus = LocalEventBus()
    if mode == "rejected":
        bus.publish = Mock(return_value="rejected")
    else:
        bus.failure_mode = mode
    if mode != "rejected":
        bus.publish = Mock(wraps=bus.publish)
    bus.lookup = Mock(wraps=bus.lookup)
    clock = [utc_now()]
    worker = OutboxPublisher(repo, bus, clock=lambda: clock[0])
    for attempt in range(5):
        worker.run_once("worker")
        clock[0] += timedelta(minutes=10)
        assert bus.publish.call_count == len(events)
        assert bus.lookup.call_count == len(events) * (attempt + int(mode == "unknown"))
        rows = queue(client, "publication", "compliance-reviewer")
        for uid, name in events.items():
            event = repo.read(lambda s: s.outbox[world.tenant_id, uid])
            assert event.status == ("dead_letter" if attempt == 4 else "retry")
            if mode == "rejected":
                assert event.last_error_code == "publisher_not_accepted" and uid not in rows
                assert get(client, "publication", uid, "compliance-reviewer").status_code == 404
            else:
                assert rows[uid]["state"] == "unknown"
                assert rows[uid]["domain_state"] == f"{name}:{event.last_error_code}"


@pytest.mark.parametrize("kind,actor", [
    ("publication", "compliance-reviewer"), ("legendflow_sync", "delivery-operator"),
])
def test_worker_recovery(platform, monkeypatch, kind, actor):
    client, world = platform
    clock = [utc_now()]
    if kind == "publication":
        binding = world.modules["M08"]
        adapter = binding.services["publication_lookup"] = LocalEventBus()
        uid = publication(world, "publication.withdrawn")
        worker = OutboxPublisher(binding.repository, adapter, clock=lambda: clock[0])
        adapter.publish = send = Mock(wraps=adapter.publish)
    else:
        binding = world.modules["M01"]
        adapter = binding.services["correction_adapter"]
        tenant, uid = world.tenant_id, str(uuid4())
        request = RegistrationCorrectionRequest(uid, tenant, str(uuid4()), str(uuid4()), None, [], "k", str(uuid4()))
        job = Job(str(uuid4()), tenant, "legendflow_correction_request", {"correction_request_id": uid})

        def seed(state):
            state.correction_requests[tenant, uid] = request
            state.jobs[tenant, job.id] = job

        binding.repository.atomic(seed)
        monkeypatch.setattr(correction, "utc_now", lambda: clock[0])
        worker = correction.LegendFlowCorrectionWorker(binding.repository, adapter)
        adapter.request_correction = send = Mock(wraps=adapter.request_correction)

    adapter.failure_mode = "timeout"
    worker.run_once("worker")
    assert queue(client, kind, actor)[uid]["state"] == "unknown"
    adapter.failure_mode = None
    # Simulate a delayed external receipt becoming visible before the next worker pass.
    if kind == "publication":
        adapter.envelopes[uid] = publication_envelope(world, uid)
    else:
        adapter.requests[uid] = {}
    assert act(client, kind, get(client, kind, uid, actor), actor).json()["last_lookup"]["state"] == "succeeded"
    handed = act(client, kind, get(client, kind, uid, actor), actor, "handoff", reason="domain_follow_up")
    assert handed.json()["resolution"]["allowed_actions"] == []
    assert send.call_count == 1
    reviewer = actor + "-2"
    previous = get(client, kind, uid, reviewer)
    assert previous.json()["resolution"]["allowed_actions"] == []
    clock[0] += timedelta(minutes=10)
    worker.run_once("worker")
    sent = send.call_count
    if kind == "publication":
        assert sent == 1
    assert queue(client, kind, reviewer)[uid]["state"] == "succeeded"
    current = get(client, kind, uid, reviewer)
    assert [row["action"] for row in current.json()["timeline"]] == ["query_original", "handoff"]
    assert current.json()["resolution"]["allowed_actions"] == ["close"]
    close = dict(action="close", root_cause="callback_lost", follow_up="provider_improvement")
    assert act(client, kind, previous, reviewer, **close).status_code == 412
    assert act(client, kind, current, actor, **close).status_code == 409
    assert act(client, kind, current, reviewer, **close).status_code == 200
    result = get(client, kind, uid, actor).json()["resolution"]
    assert result["closure"]["effects"] == 1 and result["closure"]["current"]
    assert result["allowed_actions"] == []
    assert send.call_count == sent


def test_publication_receipt_must_match_the_withdrawal_before_reporting_success(platform):
    client, world = platform
    kind, actor = "publication", "compliance-reviewer"
    binding = world.modules["M08"]
    bus = binding.services["publication_lookup"] = LocalEventBus()
    uid = publication(world, "publication.withdrawn")
    bus.failure_mode = "timeout"
    bus.publish = Mock(wraps=bus.publish)
    assert OutboxPublisher(binding.repository, bus).run_once("worker").retried == 1
    expected = publication_envelope(world, uid)
    wrong = {**expected, "aggregate_version": expected["aggregate_version"] + 1}

    def observe(reply, stored):
        bus.envelopes = {uid: stored} if stored is not None else {}
        if stored is Ellipsis:
            del bus.envelopes
        bus.lookup = Mock(return_value=reply)
        response = act(client, kind, get(client, kind, uid, actor), actor)
        assert response.status_code == 200
        bus.lookup.assert_called_once_with(uid)
        assert bus.publish.call_count == 1
        body = response.json()
        assert body["resolution"]["allowed_actions"] == []
        assert "private-key" not in response.text
        observation = body["last_lookup"]
        return observation["state"], observation["unavailable"], observation["provider_ref"] == uid

    accepted = EventLookupResult("accepted", envelope=expected)
    unknown = ("unknown", False, False)
    actual = {
        "matching receipt": observe(accepted, expected),
        "absent receipt store": observe("accepted", ...),
        "provider receipt only": observe(accepted, ...),
        "different version": observe("accepted", wrong),
        "boolean version": observe("accepted", {**expected, "aggregate_version": True}),
        "different tenant": observe("accepted", {**expected, "tenant_id": str(uuid4())}),
        "missing local receipt": observe("accepted", None),
        "conflicting envelope": observe(EventLookupResult("accepted", envelope=wrong), expected),
        "conflicting local copy": observe(accepted, wrong),
        "not found": observe("not_found", None),
        "not sent": observe(EventLookupResult("confirmed_not_sent"), None),
        "unavailable": observe(EventLookupResult("lookup_unavailable"), None),
    }
    assert actual == {
        "matching receipt": ("succeeded", False, True),
        "absent receipt store": unknown,
        "provider receipt only": ("succeeded", False, True),
        "different version": unknown,
        "boolean version": unknown,
        "different tenant": unknown,
        "missing local receipt": unknown,
        "conflicting envelope": unknown,
        "conflicting local copy": unknown,
        "not found": unknown,
        "not sent": unknown,
        "unavailable": ("unknown", True, False),
    }
    assert binding.repository.read(lambda state: state.outbox[world.tenant_id, uid].status) == "retry"


def investigate(client, kind, uid, actor):
    assert act(client, kind, get(client, kind, uid, actor), actor).status_code == 200
    response = act(client, kind, get(client, kind, uid, actor), actor, "handoff", reason="domain_follow_up")
    assert response.status_code == 200
    return response.json()


def assert_unresolved(client, kind, uid, actor, previous):
    reviewer = actor + "-2"
    row = queue(client, kind, reviewer)[uid]
    detail = get(client, kind, uid, reviewer)
    assert detail.status_code == 200
    data = detail.json()
    assert data["state"] == row["state"] == "unknown"
    assert data["timeline"] == previous["timeline"]
    assert data["last_lookup"] == previous["last_lookup"]
    assert data["responsible_role"] == previous["responsible_role"]
    assert data["resolution"]["allowed_actions"] == row["resolution"]["allowed_actions"] == []
    assert act(client, kind, detail, reviewer, "close", root_cause="callback_lost", follow_up="none").status_code == 409


@pytest.mark.parametrize("outcome", ["resolved", "application_withdrawn", "leased"])
def test_correction_investigation(monkeypatch, outcome):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    desk = Desk()
    client, kind, actor = desk.client, "legendflow_sync", "delivery-operator"
    site = desk.signup()
    desk.deliver(desk.event(site))
    if outcome == "application_withdrawn":
        application = desk.apply(site.customer)
        assert application.status_code in (200, 201)
    adapter = desk.world.service("M01", "correction_adapter")
    adapter.failure_mode = "unknown"
    clock = [utc_now()]
    monkeypatch.setattr(correction, "utc_now", lambda: clock[0])
    response = desk.correct(site.rid, 1)
    assert response.status_code == 202
    uid = response.json()["id"]
    desk.world.tick()
    previous = investigate(client, kind, uid, actor)
    clock[0] += timedelta(minutes=10)
    if outcome == "leased":
        jobs = desk.repo.atomic(lambda state: correction.LegendFlowCorrectionWorker._lease(state, "crashed", 1))
        assert jobs[0].payload["correction_request_id"] == uid and jobs[0].status == "leased"
        assert_unresolved(client, kind, uid, actor, previous)
        return

    adapter.failure_mode = None
    desk.world.tick()
    reviewer = actor + "-2"
    closed = act(client, kind, get(client, kind, uid, reviewer), reviewer, "close",
                 root_cause="callback_lost", follow_up="none")
    assert closed.status_code == 200
    before = closed.json()
    assert before["resolution"]["closure"]["current"]
    if outcome == "resolved":
        desk.deliver(desk.event(site, 2))
        assert desk.conclude(site.rid, 2).status_code == 201
    else:
        assert desk.withdraw(application.json()["id"], application.json()["version"]).status_code == 200
    after = get(client, kind, uid, reviewer).json()
    assert after["version"] == before["version"] + 1
    assert after["domain_state"] == before["domain_state"] == "sent"
    assert after["resolution"]["closure"] == before["resolution"]["closure"]
    assert after["resolution"]["allowed_actions"] == []


@pytest.mark.parametrize("outcome", ["leased", "rejected"])
def test_publication_investigation(platform, outcome):
    client, world = platform
    kind, actor = "publication", "compliance-reviewer"
    binding = world.modules["M08"]
    uid = publication(world, "publication.withdrawn")
    bus = binding.services["publication_lookup"] = LocalEventBus()
    bus.failure_mode = "timeout"
    clock = [utc_now()]
    worker = OutboxPublisher(binding.repository, bus, clock=lambda: clock[0])
    worker.run_once("worker")
    previous = investigate(client, kind, uid, actor)
    clock[0] += timedelta(minutes=10)
    if outcome == "leased":
        assert (world.tenant_id, uid) in worker._lease("crashed", 50)
    else:
        bus.lookup_mode = "confirmed_not_sent"
        bus.publish = Mock(return_value="rejected")
        worker.run_once("worker")
        bus.publish.assert_called_once_with(publication_envelope(world, uid))
        event = binding.repository.read(lambda state: state.outbox[world.tenant_id, uid])
        assert event.last_error_code == "publisher_not_accepted"
    assert_unresolved(client, kind, uid, actor, previous)


@pytest.mark.parametrize("code,visible", [
    ("lookup_unavailable", "lookup_unavailable"),
    ("broker_lookup_503", "broker_lookup_503"),
    ("publisher_not_accepted", "lookup_unavailable"),
    ("send_journal_locked", "lookup_unavailable"),
    ("synthetic provider free text", "lookup_unavailable"),
    ("legacy provider free text", "dead_letter"),
])
def test_withdrawal_lookup_stop_can_be_handed_off_without_resending(platform, code, visible):
    from modules.publication import ports

    client, world = platform
    kind, actor = "publication", "compliance-reviewer"
    binding = world.modules["M08"]
    uid = publication(world, "publication.withdrawn")
    bus = binding.services["publication_lookup"] = LocalEventBus()
    bus.failure_mode = "timeout"
    bus.publish = Mock(wraps=bus.publish)
    clock = [utc_now()]
    worker = OutboxPublisher(binding.repository, bus, clock=lambda: clock[0])
    assert worker.run_once("first").retried == 1
    assert queue(client, kind, actor)[uid]["domain_state"] == "publication.withdrawn:local_bus_timeout"
    clock[0] += timedelta(minutes=10)
    bus.lookup = Mock(return_value=ports.EventLookupResult(ports.LOOKUP_UNAVAILABLE, reason=code))
    assert worker.run_once("next").dead_lettered == 1

    if code == "legacy provider free text":
        # Existing rows from before the worker filtered broker diagnostics.
        def legacy(state):
            state.outbox[world.tenant_id, uid].last_error_code = code

        binding.repository.atomic(legacy)
    else:
        event = binding.repository.snapshot().outbox[world.tenant_id, uid]
        assert event.last_error_code == visible
    reason = f"publication.withdrawn:{visible}"
    assert queue(client, kind, actor)[uid]["domain_state"] == reason
    bus.lookup = Mock(side_effect=TimeoutError)
    handed = investigate(client, kind, uid, actor)
    assert handed["last_lookup"]["unavailable"]
    assert handed["domain_state"] == reason
    assert_unresolved(client, kind, uid, actor, handed)
    bus.publish.assert_called_once_with(publication_envelope(world, uid))


@pytest.mark.parametrize("field,value", [
    ("tenant_id", str(uuid4())),
    ("aggregate_version", 2),
    ("payload", {"changed": True}),
    ("payload_sha256", "0" * 64),
])
def test_mismatched_late_receipt_cannot_publish_or_close(platform, field, value):
    client, world = platform
    kind, actor = "publication", "compliance-reviewer"
    binding = world.modules["M08"]
    uid = publication(world, "publication.withdrawn")
    bus = binding.services["publication_lookup"] = LocalEventBus()
    bus.failure_mode = "timeout"
    bus.publish = Mock(wraps=bus.publish)
    clock = [utc_now()]
    worker = OutboxPublisher(binding.repository, bus, clock=lambda: clock[0])
    assert worker.run_once("first").retried == 1
    bus.failure_mode = None
    expected = publication_envelope(world, uid)
    bus.envelopes[uid] = {**expected, field: value}
    handed = investigate(client, kind, uid, actor)
    assert handed["last_lookup"]["state"] == "unknown"
    assert handed["last_lookup"]["provider_ref"] is None
    clock[0] += timedelta(minutes=10)
    assert worker.run_once("next").dead_lettered == 1
    event = binding.repository.snapshot().outbox[world.tenant_id, uid]
    assert event.status == "dead_letter" and event.last_error_code == "lookup_envelope_mismatch"
    assert_unresolved(client, kind, uid, actor, handed)
    bus.publish.assert_called_once_with(expected)
