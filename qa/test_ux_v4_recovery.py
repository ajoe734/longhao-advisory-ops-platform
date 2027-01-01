"""UC-21: recover three provider timeouts through the platform's original records."""
from __future__ import annotations

import hmac
import json
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from secrets import token_bytes
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Result, Seeder, iso, publish_research, run
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import utc_now
from modules.decision.synthetic import SyntheticMemberPortfolioLookup
from modules.finance_control.ports import RefundProviderResult
from modules.legendflow_delivery.ports import (
    EntitlementStatus, IntegrationKey, PublicationSnapshot, RecipientSnapshot, SendOutcome,
)
from modules.report_signature.domain import ActorContext as SignatureActor
from qa.test_ux_v4_decision import action, sample_case
from qa.test_ux_v4_research import publish_decision
from workers.tasks.legendflow_delivery.tasks import DispatchWorker

QUEUE = "/api/v1/operations/recovery"


@pytest.fixture
def platform(monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    assert runtime.readiness()[1]["broken_modules"] == []
    with TestClient(create_app(runtime)) as client:
        yield client, existing_world(runtime)


def auth(name: str) -> dict[str, str]:
    return {"Authorization": PERSONAS_BY_KEY[name].authorization}


def get(client, kind, original_id, persona):
    return client.get(f"{QUEUE}/{original_id}", params={"kind": kind}, headers=auth(persona))


def act(client, kind, record, persona, action="query_original", *, key=None, reason=None, **extra):
    data = {"action": action, **extra}
    if reason is not None:
        data["reason"] = reason
    return client.post(f"{QUEUE}/{record.json()['id']}/actions", params={"kind": kind}, headers={
        **auth(persona), "If-Match": record.headers["etag"], "Idempotency-Key": key or f"case:{uuid4()}",
    }, json=data)


class DeferredSignature(Seeder):
    callback = None
    original_correlation = None

    def call(self, persona, method, path, body=None, *, headers=None, **kwargs):
        if path.endswith("/signature") and method == "POST":
            self.original_correlation = str(uuid4())
            headers = {**(headers or {}), "X-Correlation-Id": self.original_correlation}
        if path == "/webhooks/analyst-signatures":
            self.callback = (body, headers)
            return Result(202, {}, "")
        return super().call(persona, method, path, body, headers=headers, **kwargs)


def test_unknown_signature_looks_up_single_authorized_original_and_waits_for_verified_callback(platform, monkeypatch):
    client, world = platform
    signer = "analyst-signer"
    provider = world.service("M07", "signature_provider")
    create = provider.create_session
    created = []
    queries = []
    timeout = True

    def create_session(**kwargs):
        result = create(**kwargs)
        created.append(result.provider_transaction_id)
        return result

    def lookup(provider_id):
        queries.append(provider_id)
        if timeout:
            raise TimeoutError("合成查詢逾時")
        return "verified"

    monkeypatch.setattr(provider, "create_session", create_session)
    monkeypatch.setattr(provider, "lookup", lookup)
    seed = DeferredSignature(client, world)
    report = publish_research(seed)
    callback, integration_headers = seed.callback
    original_id = callback["signature_request_id"]
    pending = get(client, "signature", original_id, signer)
    assert pending.status_code == 200
    assert pending.json()["state"] == "waiting"
    assert pending.json()["related_id"] == report["report_version_id"]
    assert pending.json()["correlation_id"] == seed.original_correlation
    assert pending.json()["provider_ref"] == created[0]
    assert "redirect_url" not in pending.text and "credential_id" not in pending.text
    assert get(client, "signature", original_id, "analyst-reviewer").json()["allowed_actions"] == []
    assert act(client, "signature", pending, "analyst-reviewer").status_code == 403
    assert act(client, "signature", pending, signer, provider_session_ref="outside-boundary").status_code == 422
    assert act(client, "signature", pending, signer, "handoff", reason="domain_follow_up").status_code == 409

    unknown = act(client, "signature", pending, signer, key="signature-lookup-one")
    assert unknown.status_code == 200 and unknown.json()["state"] == "unknown"
    assert unknown.json()["last_lookup"]["unavailable"]
    repeated = act(client, "signature", pending, signer, key="signature-lookup-one")
    assert repeated.headers["idempotency-replayed"] == "true"
    assert repeated.json() == unknown.json()
    assert queries == created
    runtime = client.app.state.runtime
    tenant_id = UUID(world.tenant_id)
    recovery = runtime.store.aggregate(tenant_id, "provider_recovery", UUID(original_id))
    assert recovery is not None and recovery.version == 1
    assert recovery.state["last_lookup"]["unavailable"] is True
    audit = [row for row in runtime.store.audits(tenant_id) if row.resource_id == UUID(original_id)]
    outbox = [row for row in runtime.store.outbox(tenant_id) if row.aggregate_id == UUID(original_id)]
    assert [(row.action, row.outcome) for row in audit] == [
        ("m14.act_on_provider_recovery_case", "denied"),
        ("m14.act_on_provider_recovery_case", "success"),
    ]
    assert [row.event_type for row in outbox] == ["operations.recovery_recorded"]
    assert created[0] not in json.dumps([recovery.state, [row.payload for row in outbox]])
    # The recovery router may be composed again around the same runtime command
    # store; its investigation state is not a router-local cache.
    with TestClient(create_app(runtime)) as resumed:
        restored = get(resumed, "signature", original_id, signer)
        assert restored.json()["timeline"] == unknown.json()["timeline"]
        assert restored.headers["etag"] == unknown.headers["etag"]
    assert act(client, "signature", pending, signer).status_code == 412

    timeout = False
    observed = act(client, "signature", unknown, signer)
    assert observed.json()["last_lookup"]["state"] == "succeeded"
    assert observed.json()["state"] == "unknown" and observed.json()["domain_state"] == "pending"
    assigned = act(client, "signature", observed, signer, "handoff", reason="callback_evidence_required")
    assert assigned.json()["responsible_role"] == "compliance_reviewer"
    assert assigned.json()["timeline"][-1]["actor_role"] == "analyst_signer"
    assert world.modules["M07"].repository.snapshot().signatures == {}

    callback_headers = {**auth("signature-adapter"), **integration_headers, "Idempotency-Key": "original-sig-callback"}
    response = client.post("/api/v1/webhooks/analyst-signatures", json=callback, headers=callback_headers)
    repeated_callback = client.post("/api/v1/webhooks/analyst-signatures", json=callback, headers=callback_headers)
    assert response.status_code == repeated_callback.status_code == 202
    resolved = get(client, "signature", original_id, signer).json()
    assert resolved["state"] == "succeeded" and resolved["last_receipt"]["kind"] == "callback"
    assert resolved["last_receipt"]["ref"] == response.json()["receipt_id"]
    assert resolved["allowed_actions"] == []
    assert len(created) == len(world.modules["M07"].repository.snapshot().signatures) == 1


@pytest.fixture
def pending_member(platform, monkeypatch):
    """Run the actual member assignment, review, freeze and signing flow up to the provider callback."""
    client, world = platform
    received = action(client, action(client, sample_case(client, "member"), "take"), "supplement")
    assigned = action(client, received, "assign_research", actor="research-supervisor",
                      analyst_id=str(PERSONAS_BY_KEY["analyst"].id))
    assert assigned.status_code == 200
    post = client.post
    provider = world.service("M07", "signature_provider")
    lookup = provider.lookup
    queries = []

    def counted(ref):
        queries.append(ref)
        return lookup(ref)

    class DeferredCallback(Exception):
        pass

    def defer(url, **kwargs):
        if url.endswith("/webhooks/analyst-signatures"):
            raise DeferredCallback(kwargs)
        return post(url, **kwargs)

    monkeypatch.setattr(provider, "lookup", counted)
    with monkeypatch.context() as patch, pytest.raises(DeferredCallback) as callback:
        patch.setattr(client, "post", defer)
        publish_decision(client, world, assigned.json(), "SYNTHETIC_RESEARCH")
    return assigned.json(), callback.value.args[0], queries


def signature_list(client, uid, actor):
    response = client.get(QUEUE, params={"kind": "signature", "q": uid}, headers=auth(actor))
    assert response.status_code == 200
    return response.json()["items"]


@pytest.mark.parametrize("verification", ["verified", "failed"])
def test_signature_receipt_stays_with_original_when_callbacks_share_a_trace(platform, pending_member, verification):
    client, world = platform
    _, member, _ = pending_member
    correlation = str(uuid4())

    def receive(body, headers):
        result = client.post("/api/v1/webhooks/analyst-signatures",
                             json={**body, "verification_result": verification},
                             headers={**headers, "X-Correlation-Id": correlation})
        assert result.status_code == 202 and result.json()["status"] == "accepted", result.text
        assert result.json()["correlation_id"] == correlation
        return body["signature_request_id"], result.json()["receipt_id"]

    # The same provider trace can span a confidential member case and a shared report.
    first = receive(member["json"], member["headers"])
    seed = DeferredSignature(client, world)
    publish_research(seed)
    callback, integration_headers = seed.callback
    second = receive(callback, {**auth("signature-adapter"), **integration_headers, "Idempotency-Key": "shared-trace"})
    assert first[0] != second[0] and first[1] != second[1]
    for uid, receipt in (first, second):
        response = get(client, "signature", uid, "compliance-reviewer")
        assert response.status_code == 200
        latest = response.json()["last_receipt"]
        assert latest is not None and latest["ref"] == receipt
        if verification == "failed":
            row, = signature_list(client, uid, "compliance-reviewer")
            assert row["last_receipt"] == latest

    if verification == "failed":
        # A late callback is quarantined against the closed request. Replaying the
        # earlier acceptance cannot roll back the last receipt or change its owner.
        late = client.post("/api/v1/webhooks/analyst-signatures", json={
            **member["json"], "event_id": str(uuid4()), "verification_result": "failed",
        }, headers={**member["headers"], "X-Correlation-Id": correlation, "Idempotency-Key": "late-callback"})
        assert late.status_code == 202 and late.json()["status"] == "quarantined"
        assert receive(member["json"], member["headers"]) == first
        row, = signature_list(client, first[0], "compliance-reviewer")
        assert row["state"] == "failed"
        assert row["last_receipt"] == {
            "kind": "callback", "ref": late.json()["receipt_id"], "at": late.json()["received_at"], "state": "quarantined",
        }
        other = get(client, "signature", second[0], "compliance-reviewer").json()
        assert other["last_receipt"]["ref"] == second[1]


@pytest.mark.parametrize("actor", ["analyst-signer", "compliance-reviewer"])
def test_member_research_grant_revoked_during_lookup(platform, pending_member, monkeypatch, actor):
    client, world = platform
    decision, callback, queries = pending_member
    uid = callback["json"]["signature_request_id"]
    ref = callback["json"]["provider_session_ref"]
    runtime = client.app.state.runtime
    grants = runtime.decision_inbox.intake._member_research_grants
    pair = world.tenant_id, decision["event"]["portfolio"]["portfolio_ref"]
    grant = str(PERSONAS_BY_KEY[actor].id)
    if actor == "analyst-signer":
        grant = f"m07:{grant}"
    assert grant in grants[pair]
    provider = world.service("M07", "signature_provider")
    lookup = provider.lookup
    pending = get(client, "signature", uid, actor)
    assert pending.json()["allowed_actions"] == ["query_original"]

    with monkeypatch.context() as patch:
        def revoke_during_lookup(reference):
            result = lookup(reference)
            patch.setitem(grants, pair, grants[pair] - {grant})
            return result

        patch.setattr(provider, "lookup", revoke_during_lookup)
        denied = act(client, "signature", pending, actor, key="during-revocation")
        assert queries == [ref]
        assert denied.status_code == 404 and uid not in denied.text and "last_lookup" not in denied.text
        assert act(client, "signature", pending, actor, key="during-revocation").status_code == 404
        assert queries == [ref]
        tenant, resource = UUID(world.tenant_id), UUID(uid)
        assert runtime.store.aggregate(tenant, "provider_recovery", resource) is None
        assert not any(row.aggregate_id == resource for row in runtime.store.outbox(tenant))
        assert get(client, "signature", uid, "analyst-reviewer").json()["timeline"] == []

    restored = act(client, "signature", pending, actor, key="during-revocation")
    assert restored.status_code == 200 and restored.headers["Idempotency-Replayed"] == "false"
    assert len(restored.json()["timeline"]) == 1 and queries == [ref, ref]
    assert len(provider._sessions) == 1 and not world.modules["M07"].repository.snapshot().signatures


def test_member_signature_query_handoff_and_callback(platform, pending_member, monkeypatch):
    client, world = platform
    _, callback, queries = pending_member
    body = callback["json"]
    uid, ref = body["signature_request_id"], body["provider_session_ref"]
    signer, reviewer, compliance = "analyst-signer", "analyst-reviewer", "compliance-reviewer"
    report = f"/api/v1/report-versions/{body['report_version_id']}"
    assert client.get(report, headers=auth(signer)).status_code == 404
    pending = get(client, "signature", uid, signer)
    assert pending.status_code == 200 and pending.json()["state"] == "waiting"
    assert pending.json()["related_id"] == body["report_version_id"]
    assert pending.json()["correlation_id"] and pending.json()["wait_seconds"] >= 0
    assert "credential_id" not in pending.text and "redirect_url" not in pending.text
    for actor in (signer, reviewer, compliance):
        row, = signature_list(client, uid, actor)
        assert row["id"] == uid and row["provider_ref"] == ref
        assert row["allowed_actions"] == get(client, "signature", uid, actor).json()["allowed_actions"]
        assert row["allowed_actions"] == ([] if actor == reviewer else ["query_original"])
    assert act(client, "signature", pending, reviewer).status_code == 403
    first = act(client, "signature", pending, signer, key="member-original")
    assert first.status_code == 200, first.text
    assert first.json()["last_lookup"]["state"] == "waiting"
    replay = act(client, "signature", pending, signer, key="member-original")
    assert replay.headers["idempotency-replayed"] == "true" and replay.json() == first.json()
    assert queries == [ref]
    handoff = act(client, "signature", first, signer, "handoff", reason="callback_evidence_required")
    assert handoff.json()["responsible_role"] == "compliance_reviewer"
    assert act(client, "signature", first, reviewer, "handoff", reason="domain_follow_up").status_code == 403
    checked = act(client, "signature", handoff, compliance)
    assert checked.status_code == 200 and queries == [ref, ref]
    assert [step["actor_role"] for step in checked.json()["timeline"]] == [
        "analyst_signer", "analyst_signer", "compliance_reviewer",
    ]
    repo = world.modules["M07"].repository
    state = repo.snapshot()
    assert not state.signatures
    lookups = {step["correlation_id"]: step["actor_id"] for step in checked.json()["timeline"]
               if step["action"] == "query_original"}
    assert {row.correlation_id: row.actor_id for row in state.audit_events
            if row.action == "m07.recover_signature" and row.aggregate_id == uid and row.result == "succeeded"
            and row.correlation_id in lookups} == lookups
    assert not world.modules["M08"].repository.snapshot().publications
    path = "/api/v1/webhooks/analyst-signatures"
    receipt = client.post(path, **callback)
    assert receipt.status_code == 202
    duplicate = client.post(path, json=body, headers={**callback["headers"], "Idempotency-Key": "member-duplicate"})
    assert duplicate.status_code == 202 and duplicate.json()["status"] == "duplicate"
    assert duplicate.json()["receipt_id"] == receipt.json()["receipt_id"]
    world.tick()
    world.tick()
    resolved = get(client, "signature", uid, signer).json()
    assert resolved["state"] == "succeeded" and resolved["allowed_actions"] == []
    assert resolved["last_receipt"]["ref"] == receipt.json()["receipt_id"]
    assert len(world.service("M07", "signature_provider")._sessions) == len(repo.snapshot().signatures) == 1
    assert len(world.modules["M08"].repository.snapshot().publications) == 1
    assert client.get(report, headers=auth(signer)).status_code == 404
    for key in ("signed_asset_id", "verification_evidence_asset_id"):
        asset = world.assets[body[key]]
        with monkeypatch.context() as patch:
            patch.setitem(world.assets, asset.asset_id, replace(asset, customer_id=str(uuid4())))
            assert signature_list(client, uid, signer) == []
            assert get(client, "signature", uid, compliance).status_code == 404
            assert act(client, "signature", pending, signer, key="member-original").status_code == 404


def test_member_signature_rechecks_binding_grants_and_transfer(platform, pending_member, monkeypatch):
    client, world = platform
    decision, callback, queries = pending_member
    uid = callback["json"]["signature_request_id"]
    runtime = client.app.state.runtime
    intake = runtime.decision_inbox.intake
    pair = world.tenant_id, decision["event"]["portfolio"]["portfolio_ref"]
    binding = intake._member_lookup.lookup(*pair)
    grants = intake._member_research_grants
    signer, reviewer, compliance = "analyst-signer", "analyst-reviewer", "compliance-reviewer"
    pending = get(client, "signature", uid, compliance)
    first = act(client, "signature", pending, compliance, key="member-compliance")
    assert first.status_code == 200

    def denied(actor, key="member-compliance"):
        before = list(queries)
        assert signature_list(client, uid, actor) == []
        assert get(client, "signature", uid, actor).status_code == 404
        replay = act(client, "signature", pending, actor, key=key)
        assert replay.status_code == 404 and "timeline" not in replay.json()
        assert act(client, "signature", first, actor).status_code == 404
        assert act(client, "signature", first, actor, "handoff", reason="domain_follow_up").status_code == 404
        assert queries == before

    for records in ((), (replace(binding, customer_id=str(uuid4())),),
                    (replace(binding, authorization_active=False),),
                    (replace(binding, entitlement_active=False),),
                    (replace(binding, profile_version=binding.profile_version + 1),)):
        with monkeypatch.context() as patch:
            patch.setattr(intake, "_member_lookup", SyntheticMemberPortfolioLookup(records))
            for actor in (signer, reviewer, compliance):
                denied(actor)
    for actor in (signer, reviewer, compliance, "analyst"):
        grant = str(PERSONAS_BY_KEY[actor].id)
        if actor == signer:
            grant = f"m07:{grant}"
        with monkeypatch.context() as patch:
            patch.setitem(grants, pair, grants[pair] - {grant})
            if actor == "analyst":
                for role in (signer, reviewer, compliance):
                    denied(role)
            else:
                denied(actor)
                unaffected = compliance if actor == signer else signer
                assert get(client, "signature", uid, unaffected).status_code == 200

    version = world.modules["M07"].repository.snapshot().versions[world.tenant_id, callback["json"]["report_version_id"]]
    for asset_id in (decision["event"]["evidence"][0]["asset_id"], version.report_asset_id,
                     version.bundle_manifest_asset_id, *version.evidence_snapshot_asset_ids):
        with monkeypatch.context() as patch:
            patch.setitem(world.assets, asset_id, replace(world.assets[asset_id], classification="research_confidential"))
            denied(signer)

    class ForeignTenant(SyntheticAuthenticator):
        def authenticate(self, request):
            return replace(super().authenticate(request), tenant_id=uuid4())

    with monkeypatch.context() as patch:
        patch.setattr(runtime, "authenticator", ForeignTenant())
        for actor in (signer, reviewer, compliance):
            denied(actor)

    seed = Seeder(client, world)
    service = world.service("M07", "service")
    context = SignatureActor(world.tenant_id, seed.actor(signer), frozenset({"analyst_signer"}))
    assert service.authorize_signature_recovery(context, uid, report_version_id=str(uuid4()), for_action=True) == []
    rejected = world.modules["M07"].repository.snapshot().audit_events[-1]
    assert (rejected.action, rejected.aggregate_id, rejected.result) == ("m07.recover_signature", uid, "rejected")
    transfer(seed, "analyst-2", ["analyst_signer"])
    denied("analyst-2")
    transfer(seed, signer, ["analyst_signer"])
    assert signature_list(client, uid, signer)[0]["allowed_actions"] == ["query_original", "handoff"]
    pure = act(client, "signature", first, signer, key="member-signer-only")
    assert pure.status_code == 200 and queries == [callback["json"]["provider_session_ref"]] * 2
    with monkeypatch.context() as patch:
        patch.setitem(grants, pair, grants[pair] - {f"m07:{seed.actor(signer)}"})
        assert act(client, "signature", first, signer, key="member-signer-only").status_code == 404
        denied(signer)
    transfer(seed, signer, ["analyst_reviewer", "delivery_operator"])
    denied(signer)
    assert act(client, "signature", first, signer, key="member-signer-only").status_code == 404
    assert get(client, "signature", uid, compliance).status_code == 200
    # A reassignment must still match the decision inbox's authorized assignee.
    case_id = decision["review_case_id"]
    case = world.modules["M06"].repository.snapshot().cases[world.tenant_id, case_id]
    assignment = f"/review-cases/{case_id}/assignment"
    body = {"assignee_id": seed.actor("analyst-2"), "reason_code": "handover"}
    etag = f'"{case.version}"'
    blocked = seed.call("research-supervisor", "POST", assignment, body, etag=etag, expect=(409,))
    assert blocked.body["code"] == "RESEARCH_DUTY_INACTIVE"
    transfer(seed, "analyst-2", ["analyst", "analyst_signer"])
    seed.call("research-supervisor", "POST", assignment, body, etag=etag, expect=(200,))
    denied(compliance)
    denied(reviewer)
    assert len(queries) == 2
    assert runtime.store.aggregate(UUID(world.tenant_id), "provider_recovery", UUID(uid)).version == 2


def test_member_signature_unknown_metric_rechecks_reviewer_grant(platform, pending_member, monkeypatch):
    """The analytics drill-down also consumes RecoverySources.read, including historical periods."""
    client, world = platform
    decision, callback, queries = pending_member
    uid = callback["json"]["signature_request_id"]
    reviewer = "analyst-reviewer"
    compliance = "compliance-reviewer"

    def unavailable(ref):
        queries.append(ref)
        raise TimeoutError("合成查詢逾時")

    monkeypatch.setattr(world.service("M07", "signature_provider"), "lookup", unavailable)
    pending = get(client, "signature", uid, compliance)
    result = act(client, "signature", pending, compliance)
    assert result.status_code == 200 and result.json()["state"] == "unknown"

    def records(**params):
        response = client.get("/api/v1/analytics/metrics/unknown_resolution_time/records",
                              headers=auth(reviewer), params=params)
        assert response.status_code == 200
        return response.json()

    visible = records()
    row, = visible["records"]
    assert row["id"] == uid and row["state"] == "pending"
    assert row["sources"][0]["resource"] == "signature_unknown"
    grants = client.app.state.runtime.decision_inbox.intake._member_research_grants
    pair = world.tenant_id, decision["event"]["portfolio"]["portfolio_ref"]
    monkeypatch.setitem(grants, pair, grants[pair] - {str(PERSONAS_BY_KEY[reviewer].id)})
    views = (records(), records(as_of=visible["period"]["as_of"]))
    assert [data["total"] for data in views] == [0, 0]
    assert all(not data["records"] for data in views)
    assert get(client, "signature", uid, compliance).status_code == 200
    assert queries == [callback["json"]["provider_session_ref"]]


def _dispatch_timeout(world, monkeypatch):
    now = utc_now()
    pub, report, signature, series, recommendation = (str(uuid4()) for _ in range(5))
    recipient, customer, entitlement = (str(uuid4()) for _ in range(3))
    world.service("M09", "publications").register(world.tenant_id, PublicationSnapshot(
        pub, report, signature, series, recommendation, "entry", "合成研究", "a" * 64, (report,), now, now + timedelta(days=1),
    ))
    world.service("M09", "recipients").set(world.tenant_id, pub, [
        RecipientSnapshot(recipient, customer, entitlement, 1, "active_entitlement"),
    ])
    world.service("M09", "entitlements").set(world.tenant_id, EntitlementStatus(
        entitlement, customer, "active", str(uuid4()), now + timedelta(days=1),
    ))
    service = world.service("M09", "service")
    adapter = world.service("M09", "channel_send")
    provider_key = f"{pub}:{recipient}:legendflow"
    adapter.queue(provider_key, SendOutcome("timeout"))
    send, send_calls = adapter.send, []

    def counted_send(channel, destination_fingerprint, idempotency_key, content_sha256):
        send_calls.append(idempotency_key)
        return send(channel, destination_fingerprint, idempotency_key, content_sha256)

    monkeypatch.setattr(adapter, "send", counted_send)
    original_correlation = str(uuid4())
    service.dispatch_publication(world.tenant_id, pub, correlation_id=original_correlation)
    DispatchWorker(service).run_once("synthetic-timeout", world.tenant_id)
    (message,) = world.modules["M09"].repository.snapshot().deliveries.values()
    assert message.status == "unknown" and send_calls == [provider_key]
    return message, adapter, send_calls, original_correlation


def test_delivery_query_uses_original_provider_key_and_never_requeues_or_resends(platform, monkeypatch):
    client, world = platform
    message, adapter, sends, correlation = _dispatch_timeout(world, monkeypatch)
    operator = "delivery-operator"
    pending = get(client, "delivery", message.id, operator)
    assert pending.json()["state"] == "unknown"
    assert pending.json()["related_id"] == message.publication_id
    assert pending.json()["lookup_key_sha256"] == sha256(message.provider_idempotency_key.encode()).hexdigest()
    assert pending.json()["correlation_id"] == correlation
    assert pending.json()["last_receipt"]["kind"] == "attempt"
    assert isinstance(pending.json()["wait_seconds"], int)
    assert message.provider_idempotency_key not in pending.text
    assert get(client, "delivery", message.id, "finance-operator").status_code == 403
    assert get(client, "delivery", message.id, "platform-admin").status_code == 403
    assert act(client, "delivery", pending, "platform-admin").status_code == 403

    looked_up, ticks = [], []
    lookup = adapter.lookup

    def counted_lookup(channel, key):
        looked_up.append((channel, key))
        return lookup(channel, key)

    monkeypatch.setattr(adapter, "lookup", counted_lookup)
    world.add_worker("synthetic-guarantee", lambda: ticks.append("ran"))
    first = act(client, "delivery", pending, operator, key="delivery-check-unknown")
    assert first.status_code == 200 and first.json()["state"] == "unknown"
    handed = act(client, "delivery", first, operator, "handoff", reason="provider_confirmation_required")
    assert handed.status_code == 200 and handed.json()["responsible_role"] == "delivery_operator"
    reopened = get(client, "delivery", message.id, operator).json()
    assert reopened["state"] == "unknown" and reopened["last_lookup"] == first.json()["last_lookup"]
    assert reopened["allowed_actions"] == ["query_original"]
    assert [event["action"] for event in reopened["timeline"]] == ["query_original", "handoff"]
    filtered = client.get(QUEUE, params={"kind": "delivery", "state": "unknown"}, headers=auth(operator))
    assert any(item["id"] == message.id and item["state"] == "unknown" for item in filtered.json()["items"])
    assert looked_up == [("legendflow", message.provider_idempotency_key)]
    assert ticks == [] and sends == [message.provider_idempotency_key]
    adapter.seed_accepted(message.provider_idempotency_key, "synthetic-original-message")
    confirmed = act(client, "delivery", handed, operator, key="delivery-query-original")
    repeated = act(client, "delivery", handed, operator, key="delivery-query-original")
    assert repeated.headers["idempotency-replayed"] == "true" and repeated.json() == confirmed.json()
    assert confirmed.json()["state"] == "succeeded"
    assert confirmed.json()["provider_ref"] == "synthetic-original-message"
    assert looked_up == [("legendflow", message.provider_idempotency_key)] * 2
    assert ticks == [] and sends == [message.provider_idempotency_key]

    path = "/api/v1/webhooks/message-receipts"
    integration_key = IntegrationKey("synthetic-recovery-key", world.tenant_id, token_bytes(32), "legendflow")
    world.service("M09", "integration_keys").register(integration_key)
    payload = json.dumps({
        "event_id": str(uuid4()), "delivery_id": message.id, "provider_status": "delivered",
        "provider_message_ref": "synthetic-original-message", "provider_occurred_at": iso(utc_now()),
        "provider_receipt_asset_id": str(uuid4()),
    }).encode()
    for index in range(2):
        timestamp, nonce = str(int(utc_now().timestamp())), uuid4().hex
        signed = f"{timestamp}\n{nonce}\nPOST\n{path}\n{sha256(payload).hexdigest()}".encode()
        receipt = client.post(path, content=payload, headers={
            "X-Integration-Key-Id": integration_key.key_id, "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Nonce": nonce, "X-Webhook-Signature": hmac.new(integration_key.secret, signed, sha256).hexdigest(),
            "Idempotency-Key": f"callback-original-{index}", "Content-Type": "application/json",
        })
        assert receipt.status_code == 202, receipt.json()
    assert len(world.modules["M09"].repository.snapshot().receipts) == 1
    assert sends == [message.provider_idempotency_key]


def test_refund_timeout_queries_same_key_without_resubmitting_and_accounts_once(platform, monkeypatch):
    client, world = platform
    summary = run(client, world)
    original_id = summary["finance"]["refund_id"]
    finance = "finance-operator"
    provider = world.service("M14", "refund_provider")
    original = client.get(f"/api/v1/finance/refunds/{original_id}", headers=auth(finance))
    assert original.status_code == 200
    approved = client.post(f"/api/v1/finance/refunds/{original_id}/approval", headers={
        **auth("finance-checker"), "Idempotency-Key": "approve-original-refund", "If-Match": original.headers["etag"],
    }, json={"decision": "approve", "reason_code": "synthetic_approval"})
    assert approved.status_code == 200, approved.json()
    provider_key, correlation = f"refund-original:{original_id}", str(uuid4())
    provider.register(provider_key, "timeout")
    executed = client.post(f"/api/v1/finance/refunds/{original_id}/execution", headers={
        **auth("refund-service"), "Idempotency-Key": "original-execution-key",
        "If-Match": approved.headers["etag"], "X-Correlation-Id": correlation,
    }, json={
        "approval_record_id": original_id, "original_payment_id": original.json()["original_payment_id"],
        "provider_idempotency_key": provider_key, "last_provider_status": "not_submitted",
    })
    assert executed.status_code == 202 and executed.json()["state"] == "reconciliation_required", executed.json()
    pending = get(client, "refund", original_id, finance)
    assert pending.status_code == 200 and pending.json()["state"] == "unknown"
    assert pending.json()["correlation_id"] == correlation
    assert pending.json()["related_id"] == original.json()["original_payment_id"]
    assert pending.json()["provider"] and pending.json()["last_receipt"]["kind"] == "attempt"
    assert provider_key not in pending.text and pending.json()["lookup_key_sha256"] == sha256(provider_key.encode()).hexdigest()
    assert act(client, "refund", pending, "refund-service").status_code == 403

    foreign = replace(PERSONAS_BY_KEY[finance].principal(), tenant_id=uuid4())

    class TenantAuthenticator(SyntheticAuthenticator):
        def authenticate(self, request):
            if request.headers.get("authorization") == "synthetic-foreign-tenant":
                return foreign
            return super().authenticate(request)

    monkeypatch.setattr(client.app.state.runtime, "authenticator", TenantAuthenticator())
    foreign_headers = {"Authorization": "synthetic-foreign-tenant"}
    assert client.get(QUEUE, headers=foreign_headers).json()["items"] == []
    assert client.get(f"{QUEUE}/{original_id}", params={"kind": "refund"}, headers=foreign_headers).status_code == 404
    assert client.get(QUEUE, headers={**auth(finance), "X-Tenant-Id": str(uuid4())}).status_code == 400

    queried_keys, query = [], provider.query

    def counted_query(key):
        queried_keys.append(key)
        return query(key)

    monkeypatch.setattr(provider, "query", counted_query)
    still_unknown = act(client, "refund", pending, finance, key="lookup-original-refund")
    assert still_unknown.json()["last_lookup"]["state"] == "unknown"
    repeated = act(client, "refund", pending, finance, key="lookup-original-refund")
    assert repeated.headers["idempotency-replayed"] == "true"
    handoff = act(client, "refund", still_unknown, finance, "handoff", reason="provider_confirmation_required")
    assert handoff.json()["responsible_role"] == "finance_checker"

    provider_ref = "synthetic-confirmed-original-refund"
    provider.register(provider_key, RefundProviderResult("confirmed", provider_ref, utc_now()))
    observed = act(client, "refund", handoff, "finance-checker")
    assert observed.status_code == 200
    assert observed.json()["last_lookup"]["state"] == "succeeded"
    assert observed.json()["last_lookup"]["provider_ref"] == provider_ref
    assert observed.json()["state"] == "unknown" and observed.json()["domain_state"] == "reconciliation_required"
    assert provider.submit_calls == [provider_key] and queried_keys == [provider_key] * 2
    repo = world.modules["M14"].repository
    assert not any(row.source_id == original_id for row in repo.snapshot().journals.values())
    callback_body = {
        "event_id": str(uuid4()), "refund_id": original_id, "provider_refund_ref": provider_ref, "status": "confirmed",
        "amount": approved.json()["approved_amount"], "provider_occurred_at": iso(utc_now()),
        "evidence_asset_id": world.register_asset("synthetic refund callback evidence").asset_id,
    }
    for index in range(2):
        receipt = client.post("/api/v1/webhooks/refunds", json=callback_body, headers={
            **auth("payment-adapter"), "Idempotency-Key": f"duplicate-refund-callback-{index}",
        })
        assert receipt.status_code == 202, receipt.json()
    closed = get(client, "refund", original_id, finance).json()
    assert closed["state"] == "succeeded" and closed["last_receipt"]["kind"] == "callback"
    assert closed["provider_ref"] == provider_ref
    assert sum(row.source_id == original_id for row in repo.snapshot().journals.values()) == 1
    assert provider.submit_calls == [provider_key]


def test_empty_queues_and_unauthorized_principals(platform):
    client, _world = platform
    assert client.get(QUEUE).status_code == 401
    assert client.get(QUEUE, headers=auth("platform-admin")).status_code == 403
    assert client.get(QUEUE, headers=auth("member-a")).status_code == 403
    response = client.get(QUEUE, headers=auth("delivery-operator"))
    assert response.status_code == 200 and response.json()["items"] == []
    assert client.get(QUEUE, params={"kind": "signature"}, headers=auth("delivery-operator")).status_code == 403
    assert client.get(QUEUE, params={"kind": "refund", "limit": -1}, headers=auth("finance-operator")).status_code == 422


def test_definitive_delivery_rejection_is_failed_even_if_next_lookup_is_unknown(platform, monkeypatch):
    client, world = platform
    original, provider, sends, _correlation = _dispatch_timeout(world, monkeypatch)
    operator = "delivery-operator"
    pending = get(client, "delivery", original.id, operator)
    with monkeypatch.context() as patch:
        patch.setattr(provider, "lookup", lambda channel, key: SendOutcome("rejected", error_code="recipient_rejected"))
        failed = act(client, "delivery", pending, operator)
        assert failed.status_code == 200 and failed.json()["state"] == failed.json()["last_lookup"]["state"] == "failed"
    inconclusive = act(client, "delivery", failed, operator)
    assert inconclusive.status_code == 200 and inconclusive.json()["state"] == "failed"
    assert inconclusive.json()["last_lookup"]["state"] == "unknown"
    page = client.get(QUEUE, params={"state": "failed", "q": original.id}, headers=auth(operator)).json()
    assert len(page["items"]) == page["counts"]["failed"] == 1 and page["counts"]["unknown"] == 0
    assert sends == [original.provider_idempotency_key]


def transfer(seed, actor, roles, *, effective_at=None):
    path = f"/people/staff/{seed.actor(actor)}"
    current = seed.call("hr-operator", "GET", path)
    change = seed.call("hr-operator", "POST", f"{path}/changes", {
        "kind": "transfer", "details": {"roles": roles}, "effective_at": iso(effective_at or utc_now()),
        "reason": "合成調職", "evidence_id": seed.asset("recovery transfer").asset_id,
    }, etag=current.etag, expect=(201,))
    seed.call("hr-supervisor", "POST", f"/people/changes/{change.body['id']}/decision",
              {"decision": "approve", "reason": "確認新職務"}, etag=change.etag, expect=(200,))


@pytest.mark.parametrize("answer", ["pending", "failed", "verified"])
@pytest.mark.parametrize("actor", ["analyst-signer", "compliance-reviewer"])
def test_signature_transfer_takes_effect_during_lookup(platform, monkeypatch, actor, answer):
    client, world = platform
    runtime = client.app.state.runtime
    seed = DeferredSignature(client, world)
    publish_research(seed)
    uid = seed.callback[0]["signature_request_id"]
    effective_at = utc_now() + timedelta(hours=1)
    transfer(seed, actor, ["analyst_reviewer", "delivery_operator"], effective_at=effective_at)
    pending = get(client, "signature", uid, actor)
    assert pending.json()["allowed_actions"] == ["query_original"]
    provider = world.service("M07", "signature_provider")
    queries = []

    def m07():
        state = world.modules["M07"].repository.snapshot()
        return state.versions, state.signature_requests, state.signatures, state.idempotency, state.outbox

    before = m07()

    def lookup_across_transfer(ref):
        queries.append(ref)
        monkeypatch.setattr(runtime.people, "clock", lambda: effective_at)
        return answer

    monkeypatch.setattr(provider, "lookup", lookup_across_transfer)
    response = act(client, "signature", pending, actor, key="during-transfer")
    assert queries == [pending.json()["provider_ref"]]
    assert response.status_code == 403 and "last_lookup" not in response.text
    assert act(client, "signature", pending, actor, key="during-transfer").status_code == 403
    assert len(queries) == 1
    # The answer must not reopen the version for signing on behalf of someone who lost the duty.
    assert m07() == before
    detail = get(client, "signature", uid, actor).json()
    assert detail["allowed_actions"] == [] and detail["timeline"] == [] and detail["last_lookup"] is None
    tenant, resource = UUID(world.tenant_id), UUID(uid)
    assert runtime.store.aggregate(tenant, "provider_recovery", resource) is None
    assert not any(row.aggregate_id == resource for row in runtime.store.outbox(tenant))
    assert [row.outcome for row in runtime.store.audits(tenant) if row.resource_id == resource] == ["denied", "denied"]


@pytest.mark.parametrize("roles, read_status", [
    (["delivery_operator"], 403),
    (["delivery_operator", "analyst_reviewer"], 200),
])
def test_recovery_rechecks_original_permission_after_transfer(platform, roles, read_status):
    client, world = platform
    signer = "analyst-signer"
    seed = DeferredSignature(client, world)
    publish_research(seed)
    original_id = seed.callback[0]["signature_request_id"]
    pending = get(client, "signature", original_id, signer)
    key = "signature-before-transfer"
    first = act(client, "signature", pending, signer, key=key)
    assert first.status_code == 200
    assert act(client, "signature", pending, signer, key=key).headers["idempotency-replayed"] == "true"

    # The same actor keeps write access to a different recovery domain.
    transfer(seed, signer, roles)

    detail = get(client, "signature", original_id, signer)
    assert detail.status_code == read_status
    if read_status == 200:
        assert detail.json()["allowed_actions"] == []
    assert client.get(QUEUE, params={"kind": "delivery"}, headers=auth(signer)).status_code == 200
    replay = act(client, "signature", pending, signer, key=key)
    assert replay.status_code == 403
    assert "timeline" not in replay.json()
    assert act(client, "signature", first, signer).status_code == 403
    assert act(client, "signature", pending, signer).status_code == 403
    store = client.app.state.runtime.store
    tenant, resource = UUID(world.tenant_id), UUID(original_id)
    assert store.aggregate(tenant, "provider_recovery", resource).version == 1
    assert len([row for row in store.outbox(tenant) if row.aggregate_id == resource]) == 1
    assert [row.outcome for row in store.audits(tenant) if row.resource_id == resource] == [
        "success", "denied", "denied", "denied",
    ]


@pytest.mark.parametrize("later", ["failed", "cancelled", "rejected", "not_found"])
def test_signature_recovery_conflict_never_authorizes_replay(platform, monkeypatch, later):
    """Lookups must share M07 history, even across a new router and a reloaded repository."""
    client, world = platform
    seed = DeferredSignature(client, world)
    publish_research(seed)
    uid = seed.callback[0]["signature_request_id"]
    actor = "compliance-reviewer"
    provider = world.service("M07", "signature_provider")
    repo = world.modules["M07"].repository
    original = get(client, "signature", uid, actor)
    ref = original.json()["provider_ref"]
    answers = ["verified", later]
    calls = []

    def observe(key):
        calls.append(key)
        return answers.pop(0)

    monkeypatch.setattr(provider, "lookup", observe)
    first = act(client, "signature", original, actor, key="first-lookup")
    assert first.status_code == 200 and first.json()["last_lookup"]["state"] == "succeeded"
    assert first.json()["domain_state"] == "pending"
    repo.replace_for_test(repo.snapshot())
    with TestClient(create_app(client.app.state.runtime)) as resumed:
        current = get(resumed, "signature", uid, actor)
        assert current.headers["etag"] == first.headers["etag"]
        second = act(resumed, "signature", current, actor, key="conflicting-lookup")
        assert second.status_code == 200
        assert second.json()["last_lookup"]["state"] == "unknown"
        assert second.json()["domain_state"] == "pending" and second.json()["resolution"]["plans"] == []
        assert "propose_plan" not in second.json()["resolution"]["allowed_actions"]
        replay = act(resumed, "signature", current, actor, key="conflicting-lookup")
        assert replay.headers["idempotency-replayed"] == "true" and replay.json() == second.json()
    state = repo.snapshot()
    request = state.signature_requests[world.tenant_id, uid]
    assert request.manual_review_flagged_at is not None
    assert request.provider_transaction_id == ref and calls == [ref, ref]
    assert len(provider._sessions) == 1 and not state.signatures
    assert not world.modules["M08"].repository.snapshot().publications


@pytest.mark.parametrize("again, state", [("failed", "failed"), ("pending", "waiting"), ("verified", "unknown")])
def test_a_failed_signature_can_be_traced_again(platform, monkeypatch, again, state):
    client, world = platform
    seed = DeferredSignature(client, world)
    publish_research(seed)
    uid, version_id = (seed.callback[0][name] for name in ("signature_request_id", "report_version_id"))
    actor = "compliance-reviewer"
    provider, repo = world.service("M07", "signature_provider"), world.modules["M07"].repository
    answers = ["failed", again]
    monkeypatch.setattr(provider, "lookup", lambda ref: answers.pop(0))
    first = act(client, "signature", get(client, "signature", uid, actor), actor)
    assert first.json()["last_lookup"]["state"] == first.json()["domain_state"] == "failed"
    before = repo.snapshot()
    assert before.versions[world.tenant_id, version_id].status == "ready_to_sign"

    second = act(client, "signature", get(client, "signature", uid, actor), actor)
    assert second.status_code == 200, second.text
    assert second.json()["last_lookup"]["state"] == state and second.json()["domain_state"] == "failed"
    after = repo.snapshot()
    request = after.signature_requests[world.tenant_id, uid]
    # Only a contradiction changes the original. It then waits for a person.
    assert (request == before.signature_requests[world.tenant_id, uid]) == (again != "verified")
    assert (request.manual_review_flagged_at is not None) == (again == "verified")
    assert after.versions == before.versions and not after.signatures
    assert len(provider._sessions) == 1
    if again == "verified":
        assert second.json()["resolution"]["plans"] == []


def test_signature_recovery_does_not_consult_a_different_provider(platform, monkeypatch):
    client, world = platform
    seed = DeferredSignature(client, world)
    publish_research(seed)
    uid = seed.callback[0]["signature_request_id"]
    original = get(client, "signature", uid, "analyst-signer")
    adapter = world.service("M07", "signature_provider")
    service = world.service("M07", "service")
    calls = []

    class OtherProvider:
        is_fake = True

        def lookup(self, key):
            calls.append(key)
            return "failed"

    monkeypatch.setattr(adapter, "lookup", OtherProvider().lookup)
    monkeypatch.setattr(service, "signature_provider", OtherProvider())
    result = act(client, "signature", original, "analyst-signer")
    assert result.status_code == 200 and not calls
    assert result.json()["last_lookup"]["state"] == "unknown" and result.json()["last_lookup"]["unavailable"]
    assert result.json()["resolution"]["plans"] == []
    assert len(adapter._sessions) == 1 and not world.modules["M07"].repository.snapshot().signatures
