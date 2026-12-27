"""Restart just the UC04 service against the same M01, M02 and synthetic provider."""
from modules.contracts_entitlements.domain import ActorContext

import pytest

from longhao_platform.types import PlatformError
from modules.subscriptions.service import Subscriptions
from tests.modules.ux5_subscription.test_ux5_subflow_behavior import _unknown_activation, harness


@pytest.fixture
def checkpoint(tmp_path, monkeypatch):
    path = str(tmp_path / "subscriptions.sqlite")
    monkeypatch.setenv("LONGHAO_SYNTHETIC_SUBSCRIPTIONS_PATH", path)
    return path


def test_bound_application_and_lost_activation_survive_restart(checkpoint, harness, monkeypatch):
    provider = harness.service("M02", "legendflow_subscriptions")
    tenant = harness.world.tenant_id
    original = harness.service("M02", "subscriptions")

    def restart():
        return Subscriptions(harness.world, original.runtime, provider, checkpoint_path=checkpoint)

    calls = []
    submit = provider.submit

    def observed(*args):
        # A crash inside the provider must already leave an unknown reservation on disk.
        calls.append((args, restart().activations.get(args[:3], {}).get("state")))
        return submit(*args)

    monkeypatch.setattr(provider, "submit", observed)
    app, _, right = _unknown_activation(harness)
    key = tenant, app
    scope = (*key, (right,))
    recovered = restart()
    assert recovered.records == original.records
    assert recovered.handoffs == original.handoffs and recovered.handoffs
    assert recovered.requests == original.requests and recovered.requests
    assert recovered.sync[key] == original.sync[key] == recovered.activations[scope]
    first = len(calls)
    assert first > 0 and all(state == "unknown" for _, state in calls)
    recovered.sync_active()
    assert len(calls) == first
    assert recovered.progress(*key)["legendflow"]["state"] == "unknown"
    with pytest.raises(PlatformError):
        recovered.progress(*key, customer="another-member")

    provider.not_executed[scope] = "synthetic-not-executed"
    context = ActorContext(tenant, "11111111-1111-4111-8111-111111111111", frozenset({"contract_operator"}))
    command = dict(reason="provider_confirmed_not_executed", key="retry-after-restart", correlation="synthetic")
    assert recovered.retry_activation(context, app, **command) is False
    again = restart()
    assert again.retry_activation(context, app, **command) is True
    assert (tenant, app, "synthetic-not-executed") in again.consumed_non_execution
    assert len(calls) == first + 1
    provider.acknowledge(*scope, ("model-a",))
    again.sync_active()
    final = restart()
    assert final.progress(*key)["legendflow"]["state"] == "acknowledged"
    assert final.sync[key]["receipt"] == provider.lookup(*scope)
    assert len(calls) == first + 1
