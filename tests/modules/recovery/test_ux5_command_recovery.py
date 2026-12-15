"""UC-21-C. Real in-process FastAPI routes and transaction store, synthetic originals/providers."""
from uuid import UUID, uuid4

from longhao_platform.synthetic_seed import Seeder, publish_research, run
from longhao_platform.types import utc_now
from modules.finance_control.ports import RefundProviderResult
from qa.test_ux_v4_recovery import DeferredSignature, _dispatch_timeout, act, get, platform


def check_original(client, kind, uid, actor, *, reason=None):
    """Lose a committed response, re-read, then check only the original key and CAS."""
    original = get(client, kind, uid, actor)
    assert original.status_code == 200
    action = "handoff" if reason else "query_original"
    key = f"recovery:{uuid4()}"
    store = client.app.state.runtime.store

    def records():
        return (
            [item.event_id for item in store.audits() if item.resource_id == UUID(uid) and item.outcome == "success"],
            [item.event_id for item in store.outbox() if item.aggregate_id == UUID(uid)],
        )

    before = records()
    # Ignore the first response body. The GET is independent of the POST.
    assert act(client, kind, original, actor, action, reason=reason, key=key).status_code == 200
    current = get(client, kind, uid, actor)
    assert current.status_code == 200
    version = original.json()["version"] + 1
    assert current.headers["etag"] == f'"{version}"'
    after = records()
    assert all(len(new) == len(old) + 1 for old, new in zip(before, after))
    event, = [item for item in store.outbox() if item.idempotency_key == key + ":1"]
    assert event.event_type == "operations.recovery_recorded" and event.payload["action"] == action

    replay = act(client, kind, original, actor, action, reason=reason, key=key)
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.headers["etag"] == current.headers["etag"]
    step = replay.json()["timeline"][-1]
    assert step == current.json()["timeline"][-1]
    assert step["action"] == action and step["reason"] == reason
    # Keys are scoped by actor and fingerprinted over resource, expected version and input.
    assert act(client, kind, current, actor, action, reason=reason, key=key).status_code == 409
    changed = {"action": "query_original"} if reason else {"action": "handoff", "reason": "domain_follow_up"}
    assert act(client, kind, original, actor, key=key, **changed).status_code == 409
    assert act(client, kind, original, actor, action, reason=reason).status_code == 412
    denied = act(client, kind, original, "platform-admin", action, reason=reason, key=key)
    assert denied.status_code == 403 and "timeline" not in denied.json()
    assert records() == after
    assert get(client, kind, uid, actor).json()["timeline"] == current.json()["timeline"]
    return current.json()


def test_another_actors_lookup_is_not_this_receipt_and_never_signs(platform, monkeypatch):
    client, world = platform
    seed = DeferredSignature(client, world)
    publish_research(seed)
    callback, headers = seed.callback
    uid = callback["signature_request_id"]
    signer = "analyst-signer"
    service = world.service("M07", "signature_provider")
    assert service.is_fake
    looked_up = []
    monkeypatch.setattr(service, "lookup", lambda ref: looked_up.append(ref) or "verified")
    repo = world.modules["M07"].repository
    original = get(client, "signature", uid, signer)
    key = f"lookup-original:{uuid4()}"
    # A different principal uses the same text key against the same version.
    other = act(client, "signature", original, "compliance-reviewer", key=key)
    assert other.status_code == 200 and other.json()["last_lookup"]["state"] == "succeeded"
    assert other.json()["domain_state"] == "pending" and not other.json()["last_receipt"]
    stale = act(client, "signature", original, signer, key=key)
    assert stale.status_code == 412 and "timeline" not in stale.json()
    assert looked_up == [original.json()["provider_ref"]]
    checked = check_original(client, "signature", uid, signer)
    assert checked["state"] == "unknown" and checked["domain_state"] == "pending"
    assert looked_up == [original.json()["provider_ref"]] * 2
    assert not repo.snapshot().signatures
    receiver = Seeder(client, world)
    for _ in range(2):
        receiver.call("signature-adapter", "POST", "/webhooks/analyst-signatures", callback,
                      headers={**headers, "Idempotency-Key": "synthetic-original-signature"}, expect=(202,))
    current = get(client, "signature", uid, signer).json()
    assert current["state"] == "succeeded" and current["last_receipt"]["kind"] == "callback"
    assert len(repo.snapshot().signature_requests) == len(repo.snapshot().signatures) == 1
    assert len(service._sessions) == 1


def test_lookup_and_handoff_after_delivery_timeout_do_not_send_or_tick_workers(platform, monkeypatch):
    client, world = platform
    message, adapter, sends, _ = _dispatch_timeout(world, monkeypatch)
    queries, ticks = [], []
    lookup = adapter.lookup

    def observe(channel, key):
        queries.append(key)
        return lookup(channel, key)

    monkeypatch.setattr(adapter, "lookup", observe)
    world.add_worker("synthetic-recovery-check", lambda: ticks.append(True))
    operator = "delivery-operator"
    first = check_original(client, "delivery", message.id, operator)
    assert first["state"] == "unknown"
    handed = check_original(client, "delivery", message.id, operator, reason="callback_evidence_required")
    assert handed["allowed_actions"] == ["query_original"]
    assert handed["responsible_role"] == "delivery_operator"
    assert [item["action"] for item in handed["timeline"]] == ["query_original", "handoff"]
    assert sends == queries == [message.provider_idempotency_key]
    assert not ticks
    assert len(world.modules["M09"].repository.snapshot().deliveries) == 1


def test_refund_observation_cannot_pay_again_post_a_journal_or_reactivate_entitlement(platform):
    client, world = platform
    summary = run(client, world)
    entry = summary["customers"][0]
    uid = summary["finance"]["refund_id"]
    seed = Seeder(client, world)
    route = f"/finance/refunds/{uid}"
    actor = "finance-operator"
    source = seed.call(actor, "GET", route)
    approval = seed.call("finance-checker", "POST", route + "/approval", {
        "decision": "approve", "reason_code": "synthetic_approval",
    }, etag=source.etag)
    provider = seed.service("M14", "refund_provider")
    assert provider.is_fake
    key = f"synthetic-refund:{uid}"
    provider.register(key, "timeout")
    result = seed.call("refund-service", "POST", route + "/execution", {
        "approval_record_id": uid, "original_payment_id": entry["payment_id"],
        "provider_idempotency_key": key, "last_provider_status": "not_submitted",
    }, etag=approval.etag, expect=(202,))
    assert result.body["state"] == "reconciliation_required"
    finance, contracts = (world.modules[module].repository for module in ("M14", "M02"))
    paid = finance.snapshot()
    enabled = contracts.snapshot()
    assert (world.tenant_id, entry["payment_id"]) in paid.payments
    assert any(item.contract_id == entry["contract_id"] and item.status == "active"
               for item in enabled.entitlements.values())

    provider.register(key, RefundProviderResult("confirmed", "synthetic-observation", utc_now()))
    checked = check_original(client, "refund", uid, actor)
    assert checked["last_lookup"]["state"] == "succeeded"
    assert checked["state"] == "unknown" and checked["domain_state"] == "reconciliation_required"
    assert checked["last_receipt"]["kind"] == "attempt"
    handed = check_original(client, "refund", uid, actor, reason="provider_confirmation_required")
    assert handed["responsible_role"] == "finance_checker"
    assert provider.submit_calls == [key]
    after = finance.snapshot()
    assert after.payments == paid.payments and after.refunds == paid.refunds
    assert after.journals == paid.journals and not any(j.source_id == uid for j in after.journals.values())
    assert contracts.snapshot().entitlements == enabled.entitlements
    assert contracts.snapshot().entitlement_decisions == enabled.entitlement_decisions
