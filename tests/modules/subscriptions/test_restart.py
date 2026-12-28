"""Restart just the UC04 service against the same M01, M02 and synthetic provider."""

import json
import sqlite3
from contextlib import closing

import pytest

from longhao_platform.types import PlatformError
from modules.contracts_entitlements.domain import ActorContext
from modules.subscriptions.service import Subscriptions
from tests.modules.ux5_subscription.test_ux5_subflow_behavior import RevisionCase, _unknown_activation, harness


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
    with pytest.raises(PlatformError) as conflict:
        again.retry_activation(context, app, **{**command, "reason": "changed_reason"})
    assert (conflict.value.status, conflict.value.code) == (409, "idempotency_conflict")
    assert len(calls) == first + 1
    provider.acknowledge(*scope, ("model-a",))
    again.sync_active()
    final = restart()
    assert final.progress(*key)["legendflow"]["state"] == "acknowledged"
    assert final.sync[key]["receipt"] == provider.lookup(*scope)
    assert len(calls) == first + 1


def test_revised_binding_replays_only_its_own_terms_after_restart(checkpoint, harness):
    case = RevisionCase(harness)
    handoff = case.choose("model-b", "model-c")
    version = case.progress()["application_version"]
    key = "subscription-restart-revision"
    case.revise(handoff, key=key)
    live = harness.service("M02", "subscriptions")
    tenant = harness.world.tenant_id
    restored = Subscriptions(harness.world, live.runtime, live.legendflow, checkpoint_path=checkpoint)
    assert restored.records == live.records
    assert restored.replaced == live.replaced
    assert restored.progress(tenant, case.id, customer=case.customer)["fixed_total"]["amount"] == "2400.00"
    actor, = [actor for owner, actor, customer, request in live.requests
              if owner == tenant and customer == case.customer and request == key]
    command = dict(plan_id="model_signal", expected_version=version, key=key, correlation="synthetic")
    assert restored.revise(tenant, case.customer, actor, case.id, handoff=handoff, **command)
    with pytest.raises(PlatformError) as error:
        restored.revise(tenant, case.customer, actor, case.id, handoff=None, **command)
    assert error.value.code == "idempotency_conflict"
    assert restored.replaced == live.replaced
    assert case.m01().version == version + 1
    assert not case.contracts()


def test_running_http_reader_sees_worker_confirmation(checkpoint, harness):
    app, _, right = _unknown_activation(harness)
    live = harness.service("M02", "subscriptions")
    tenant = harness.world.tenant_id
    worker = Subscriptions(harness.world, live.runtime, live.legendflow, checkpoint_path=checkpoint)
    path = "/subscriptions/applications"

    def technical():
        page = harness.call("contract-operator", "GET", path + "?view=technical").body
        return {row["application_id"] for row in page["items"]}

    assert app in technical()
    live.legendflow.acknowledge(tenant, app, (right,), ("model-a",))
    worker.sync_active()
    assert worker.sync[tenant, app]["state"] == "acknowledged"
    detail = harness.call("contract-operator", "GET", f"{path}/{app}").body
    assert detail["legendflow"]["state"] == "acknowledged"
    assert app not in technical()


def test_running_payment_reader_checks_the_bound_invoice(checkpoint, harness):
    live = harness.service("M02", "subscriptions")
    worker = Subscriptions(harness.world, live.runtime, live.legendflow, checkpoint_path=checkpoint)
    tenant = harness.world.tenant_id
    app, _, _ = _unknown_activation(harness)
    payment = harness.service("M02", "payments").condition_ref(tenant, app)
    other, = [pid for owner, pid in harness.m14_state().payments if owner == tenant and pid != payment]
    assert worker.matches_payment(tenant, app, payment)
    assert not worker.matches_payment(tenant, app, other)


def test_running_decision_reader_checks_current_model_binding(checkpoint, harness):
    live = harness.service("M02", "subscriptions")
    worker = Subscriptions(harness.world, live.runtime, live.legendflow, checkpoint_path=checkpoint)
    tenant = harness.world.tenant_id
    app, contract_id, _ = _unknown_activation(harness)
    application = harness.service("M02", "service").applications.get(tenant, app)
    contract = harness.m02_state().contracts[tenant, contract_id]
    assert worker.guard_terms(application, contract.package_version_id, "service_activation")
    assert worker.guard_renewal(contract, contract.service_selections)
    harness.service("M03", "matching_inputs").set_catalog(None, None)
    assert not worker.guard_renewal(contract, contract.service_selections)
    assert not worker.guard_terms(application, contract.package_version_id, "service_activation")


def test_activation_recovery_requires_operator_even_on_replay(checkpoint, harness):
    app, _, right = _unknown_activation(harness)
    tenant = harness.world.tenant_id
    live = harness.service("M02", "subscriptions")
    scope = tenant, app, (right,)
    actor = harness.actor_id("contract-operator")
    operator = ActorContext(tenant, actor, frozenset({"contract_operator"}))
    command = dict(reason="provider_confirmed_not_executed", key="operator-recovery", correlation="synthetic")
    live.legendflow.not_executed[scope] = "synthetic-not-executed"

    def assert_denied(service):
        for context in (
            ActorContext(tenant, actor, frozenset({"company_acceptor"})),
            ActorContext(tenant, actor, operator.roles, principal_type="service"),
            ActorContext(tenant, actor, operator.roles, principal_type="customer"),
            ActorContext(tenant, actor, operator.roles, principal_type="integration"),
        ):
            with pytest.raises(PlatformError) as denied:
                service.retry_activation(context, app, **command)
            assert (denied.value.status, denied.value.code) == (403, "subscription_access_denied")

    def audits():
        return [row for row in harness.m02_state().audit_events if row.action == "m02.retry_subscription_activation"]

    assert_denied(live)
    assert not audits() and not live.sync_retries
    assert live.legendflow.not_executed[scope] == "synthetic-not-executed"
    assert not live.retry_activation(operator, app, **command)
    restored = Subscriptions(harness.world, live.runtime, live.legendflow, checkpoint_path=checkpoint)
    assert_denied(restored)
    assert restored.retry_activation(operator, app, **command)
    assert len(audits()) == 1

    # v1 persisted only the reserved scope. Upgrade without losing the reservation
    # or inventing a reason for a command whose body can no longer be verified.
    with closing(sqlite3.connect(checkpoint)) as db, db:
        payload, = db.execute("SELECT payload FROM subscriptions WHERE tenant=?", (tenant,)).fetchone()
        data = json.loads(payload)
        data["version"] = 1
        data["retries"] = [[[tenant, actor, command["key"]], scope]]
        db.execute("UPDATE subscriptions SET payload=? WHERE tenant=?", (json.dumps(data), tenant))
    before = list(live.legendflow.submissions)
    legacy = Subscriptions(harness.world, live.runtime, live.legendflow, checkpoint_path=checkpoint)
    legacy.sync_active()
    upgraded = Subscriptions(harness.world, live.runtime, live.legendflow, checkpoint_path=checkpoint)
    with pytest.raises(PlatformError) as conflict:
        upgraded.retry_activation(operator, app, **command)
    assert (conflict.value.status, conflict.value.code) == (409, "idempotency_conflict")
    assert len(audits()) == 1 and live.legendflow.submissions == before
