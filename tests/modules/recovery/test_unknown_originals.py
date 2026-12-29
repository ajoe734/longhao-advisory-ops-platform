"""UC-21-C. Synthetic original reads never call the send capability."""
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from modules.customer_identity_application.domain import Job, RegistrationCorrectionRequest
from modules.publication.domain import OutboxEvent, utc_now
from longhao_platform.types import PlatformError
from modules.publication.repository import InMemoryRepository
from modules.recovery.sources import RecoverySources
from qa.test_ux_v4_recovery import QUEUE, act, auth, get, platform  # noqa: F401


CASES = pytest.mark.parametrize("kind,actor,other", [
    ("publication", "compliance-reviewer", "delivery-operator"),
    ("legendflow_sync", "delivery-operator", "compliance-reviewer"),
])


def seed_unknown(world, kind):
    tenant, uid, related = world.tenant_id, str(uuid4()), str(uuid4())
    now = utc_now()
    if kind == "publication":
        binding = world.modules["M08"]
        event = OutboxEvent(uid, "publication.created", tenant, "publication", related, 1, 1,
                            str(uuid4()), None, "private-key", "internal", {}, now, now,
                            status="retry", attempt_count=1, last_error_code="publisher_unknown")
        binding.repository.atomic(lambda s: s.outbox.update({(tenant, uid): event}))
        adapter = Mock(is_fake=True, envelopes={uid: event.envelope()})
        lookup, send = adapter.lookup, adapter.publish
        lookup.return_value = "accepted"
        def resolve(s):
            s.outbox[tenant, uid].status = "published"
    else:
        binding = world.modules["M01"]
        request = RegistrationCorrectionRequest(uid, tenant, related, str(uuid4()), None, [],
                                                "private-key", str(uuid4()), status="retry", version=2)
        job = Job(str(uuid4()), tenant, "legendflow_correction_request", {"correction_request_id": uid},
                  status="retry", attempt_count=1, last_error_code="legendflow_correction_unknown")
        def seed(s):
            s.correction_requests[tenant, uid] = request
            s.jobs[tenant, job.id] = job
        binding.repository.atomic(seed)
        adapter = binding.services["correction_adapter"]
        adapter.lookup_correction = lookup = Mock(return_value=None)
        adapter.request_correction = send = Mock()
        def resolve(s):
            request = s.correction_requests[tenant, uid]
            request.status = "sent"
            request.provider_reference = "synthetic-legendflow-correction:" + uid
            request.version += 1
            s.jobs[tenant, job.id].status = "completed"

    return uid, binding, adapter, lookup, send, resolve


@CASES
def test_unknown_original(platform, kind, actor, other):
    client, world = platform
    uid, binding, adapter, lookup, send, resolve = seed_unknown(world, kind)

    def queue():
        return client.get(QUEUE, params={"kind": kind}, headers=auth(actor)).json()["items"]
    assert [item["id"] for item in queue()] == [uid]
    assert get(client, kind, uid, other).status_code == 403
    first = get(client, kind, uid, actor)
    assert first.json()["state"] == "unknown" and "private-key" not in first.text
    assert act(client, kind, first, other).status_code == 403
    pending = act(client, kind, first, actor)
    assert pending.status_code == 200, pending.text
    assert pending.json()["last_lookup"]["state"] == "unknown", pending.text
    if kind == "publication":
        assert pending.json()["last_lookup"]["unavailable"]
        binding.services["publication_lookup"] = adapter
    else:
        lookup.return_value = "synthetic-legendflow-correction:" + uid
    assert act(client, kind, first, actor).status_code == 412
    current = get(client, kind, uid, actor)
    key = "case:" + str(uuid4())
    before = lookup.call_count
    for _ in range(2):
        result = act(client, kind, current, actor, key=key)
        assert result.json()["last_lookup"]["state"] == "succeeded", result.text
    assert lookup.call_count == before + 1
    lookup.assert_called_with(uid)
    send.assert_not_called()
    binding.repository.atomic(resolve)
    assert queue()[0]["state"] == "succeeded"
    restored = get(client, kind, uid, actor).json()
    assert restored["timeline"] == result.json()["timeline"]
    assert restored["resolution"]["allowed_actions"] == []
    assert get(client, kind, uid, other).status_code == 403
    send.assert_not_called()


@pytest.mark.parametrize("field,value", [
    (None, None),
    ("empty", None),
    ("event_id", str(uuid4())),
    ("aggregate_type", "other"),
    ("sequence_no", 2),
    ("payload", {"changed": True}),
    ("payload_sha256", "0" * 64),
    ("tenant_id", str(uuid4())),
    ("aggregate_id", str(uuid4())),
    ("aggregate_version", 2),
    ("event_type", "publication.withdrawn"),
])
def test_publication_accepted_without_matching_original_stays_unknown(platform, field, value):
    client, world = platform
    actor = "compliance-reviewer"
    uid, binding, adapter, lookup, send, _ = seed_unknown(world, "publication")
    if field is None:
        del adapter.envelopes
    elif field == "empty":
        adapter.envelopes[uid] = {}
    else:
        adapter.envelopes[uid][field] = value
    binding.services["publication_lookup"] = adapter

    first = get(client, "publication", uid, actor)
    assert first.status_code == 200
    result = act(client, "publication", first, actor)
    assert result.status_code == 200, result.text
    assert result.json()["state"] == "unknown"
    assert result.json()["last_lookup"]["state"] == "unknown"
    assert result.json()["last_lookup"]["provider_ref"] is None
    lookup.assert_called_once_with(uid)
    send.assert_not_called()


@CASES
def test_unknown_original_changes_during_lookup(platform, kind, actor, other):
    client, world = platform
    uid, binding, adapter, lookup, send, _ = seed_unknown(world, kind)
    if kind == "publication":
        binding.services["publication_lookup"] = adapter

    def advance(state):
        if kind == "publication":
            state.outbox[world.tenant_id, uid].attempt_count += 1
        else:
            state.correction_requests[world.tenant_id, uid].version += 1

    def concurrent_retry(original_id):
        binding.repository.atomic(advance)
        return "accepted" if kind == "publication" else "synthetic-receipt"

    lookup.side_effect = concurrent_retry
    first = get(client, kind, uid, actor)
    assert first.status_code == 200
    assert act(client, kind, first, other).status_code == 403
    lookup.assert_not_called()
    conflict = act(client, kind, first, actor)
    assert conflict.status_code == 412, conflict.text
    assert conflict.json()["code"] == "RECOVERY_SOURCE_CHANGED"
    current = get(client, kind, uid, actor).json()
    assert current["version"] == first.json()["version"] + 1
    assert current["last_lookup"] is None and current["timeline"] == []
    assert current["allowed_actions"] == ["query_original"]
    assert act(client, kind, first, actor).status_code == 412
    lookup.assert_called_once_with(uid)
    send.assert_not_called()


@pytest.mark.parametrize("field,value", [
    ("tenant_id", str(uuid4())),
    ("attempt_count", 2),
    ("aggregate_version", 2),
    ("payload", {"changed": True}),
])
def test_publication_source_changed_before_provider_read(platform, monkeypatch, field, value):
    client, world = platform
    uid, binding, adapter, lookup, send, _ = seed_unknown(world, "publication")
    binding.services["publication_lookup"] = adapter
    actor = "compliance-reviewer"
    first = get(client, "publication", uid, actor)
    real_lookup = RecoverySources.lookup

    def race(self, *args, **kwargs):
        # The command has read its target but the provider has not yet been called.
        binding.repository.atomic(lambda s: setattr(s.outbox[world.tenant_id, uid], field, value))
        return real_lookup(self, *args, **kwargs)

    monkeypatch.setattr(RecoverySources, "lookup", race)
    result = act(client, "publication", first, actor)
    assert result.status_code == 412, result.text
    assert result.json()["code"] == "RECOVERY_SOURCE_CHANGED"
    lookup.assert_not_called()
    send.assert_not_called()


@pytest.mark.parametrize("before", [True, False], ids=["before", "during"])
@pytest.mark.parametrize("change", ["dead_letter", "new_lease"])
def test_publication_worker_transition_with_unchanged_attempt_count(before, change):
    repository = InMemoryRepository()
    world = SimpleNamespace(tenant_id=str(uuid4()), modules={"M08": SimpleNamespace(repository=repository)})
    uid, _, adapter, lookup, send, _ = seed_unknown(world, "publication")
    tenant = world.tenant_id
    sources = RecoverySources(world)

    def transition(state):
        event = state.outbox[tenant, uid]
        if change == "dead_letter":
            event.status = "dead_letter"
        else:
            event.lease_owner = "replacement"

    if change == "new_lease":
        def lease(state):
            event = state.outbox[tenant, uid]
            event.status, event.lease_owner, event.lease_until = "leased", "first", utc_now()
        repository.atomic(lease)
    original = repository.read(lambda state: next(sources._integration_rows(state, tenant, "publication", uid)))
    if before:
        repository.atomic(transition)
    else:
        def concurrent_lookup(event_id):
            assert event_id == uid
            repository.atomic(transition)
            return "accepted"
        lookup.side_effect = concurrent_lookup

    with pytest.raises(PlatformError) as caught:
        sources._publication_lookup(tenant, original, adapter)
    assert (caught.value.status, caught.value.code) == (412, "RECOVERY_SOURCE_CHANGED")
    assert lookup.call_count == int(not before)
    send.assert_not_called()
