"""M14 HTTP receipt for one synthetic refund application, before approval or payout."""
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

# Keep both pytest entry points on this worktree's API and synthetic fixtures.
ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "apps/api/src"), str(ROOT)]

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, onboard_customer, seed_configuration
from longhao_platform.synthetic_world import existing_world
from modules.finance_control import plugin
from qa.test_ux_v4_finance import refund_body
from tests.modules.finance_control.conftest import TAX_CODE, TAX_MAPPING_VERSION, invoice_body, money


def test_request_refund_replays_original_and_rejects_changed_body():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=True))
    with TestClient(create_app(runtime)) as client:
        demo = Seeder(client, existing_world(runtime))
        repo = demo.world.modules["M14"].repository
        provider = demo.service("M14", "refund_provider")
        assert repo.is_fake and provider.is_fake
        entry = onboard_customer(demo, seed_configuration(demo), "member-a", "合成退款會員", "+886900000191")
        draft = refund_body(demo, entry, 100, unearned=100)
        baseline = repo.snapshot()
        platform_outbox = runtime.store.outbox()
        assert not baseline.refunds and not provider.submit_calls

        preview = demo.call("finance-operator", "POST", "/finance/refunds/preview", draft, expect=(200,))
        body = {**draft, "preview_sha256": preview.body["preview_sha256"]}
        original = json.dumps(body).encode()
        key = f"request_refund:{uuid4()}"
        headers = {
            "Authorization": PERSONAS_BY_KEY["finance-operator"].authorization,
            "Content-Type": "application/json",
            "Idempotency-Key": key,
        }

        def submit(content):
            response = client.post("/api/v1/finance/refunds", headers=headers, content=content)
            state = repo.snapshot()
            assert len(state.refunds) == 1
            assert not provider.submit_calls
            assert state.outbox == baseline.outbox
            assert runtime.store.outbox() == platform_outbox
            assert state.journals == baseline.journals
            return response, state.refunds

        first, saved = submit(original)
        assert first.status_code == 201
        assert first.headers["Idempotency-Replayed"] == "false"
        assert first.json()["state"] == "approval_pending"
        refund = saved[demo.world.tenant_id, first.json()["id"]]
        assert refund.idempotency_key == key
        assert refund.original_payment_id == entry["payment_id"]
        assert refund.status == "approval_pending" and refund.requested_amount == 100

        replay, after_replay = submit(original)
        assert replay.status_code == 201
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == first.json()
        assert after_replay == saved

        changed = json.dumps({**body, "reason_code": "synthetic_corrected"}).encode()
        conflict, after_conflict = submit(changed)
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"
        assert after_conflict == saved


REFUNDS = "/api/v1/finance/refunds"
MAKER = PERSONAS_BY_KEY["finance-operator"].authorization
SECOND_MAKER = "Bearer synthetic-second-maker"
OTHER_TENANT = "Bearer synthetic-other-tenant-maker"


class MakerIdentities(SyntheticAuthenticator):
    """Second maker and same actor in a different tenant, only at the test identity boundary."""

    def __init__(self):
        self._principals = {**self._principals,
                            SECOND_MAKER: replace(self._principals[MAKER], actor_id=uuid4()),
                            OTHER_TENANT: replace(self._principals[MAKER], tenant_id=uuid4())}

    def personas(self):
        other = {**PERSONAS_BY_KEY["finance-operator"].public_view(), "key": "other-maker",
                 "actor_id": str(self._principals[SECOND_MAKER].actor_id),
                 "label": "合成製單人乙", "authorization": SECOND_MAKER}
        return [*super().personas(), other]


@contextmanager
def finance_client(*, full=False):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=True),
                                        discover_modules=full, authenticator=MakerIdentities())
    if not full:
        plugin.register(runtime)
    with TestClient(create_app(runtime)) as client:
        demo = Seeder(client, existing_world(runtime))
        repo = demo.world.modules["M14"].repository
        provider = demo.service("M14", "refund_provider")
        assert repo.is_fake and provider.is_fake
        demo.service("M14", "tax_mappings").approve(demo.world.tenant_id, TAX_CODE, TAX_MAPPING_VERSION)
        yield demo, repo, provider, runtime


def paid_draft(demo):
    invoice = invoice_body(customer_id=str(uuid4()), contract_id=str(uuid4()), contract_service_id=str(uuid4()))
    bill = demo.call("finance-operator", "POST", "/finance/invoices", invoice).body
    payment = demo.call("finance-operator", "POST", "/finance/payment-intents", {
        "application_id": str(uuid4()), "invoice_id": bill["id"], "amount": money("1050"),
        "method": "card", "return_route": "application_progress",
    }).body["id"]
    demo.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()), "provider_transaction_ref": f"synthetic-{uuid4()}",
        "payment_intent_id": payment, "status": "paid", "amount": money("1050"),
        "provider_occurred_at": demo.now.isoformat(), "evidence_asset_id": demo.asset("synthetic payment").asset_id,
    }, headers=demo.webhook_headers("payment-provider-01"))
    entry = {**invoice, "payment_id": payment, "invoice_line_id": bill["lines"][0]["invoice_line_id"]}
    return {**refund_body(demo, entry, 100, unearned=100), "reason_code": "合成退款"}


@pytest.fixture
def finance():
    with finance_client() as (demo, repo, provider, runtime):
        draft = paid_draft(demo)
        paid_draft(demo)  # another accessible payment, before measuring any effects
        baseline, outbox = repo.snapshot(), runtime.store.outbox()
        yield demo, repo, draft
        state = repo.snapshot()
        assert not provider.submit_calls
        assert (state.journals, state.outbox, runtime.store.outbox()) == (baseline.journals, baseline.outbox, outbox)
        assert all(r.provider_idempotency_key is None and r.approved_amount is None for r in state.refunds.values())


def reserve(demo, draft):
    key = f"request_refund:{uuid4()}"
    preview = demo.client.post(REFUNDS + "/preview", json=draft, headers={
        "Authorization": MAKER, "Idempotency-Key": f"preview_refund:{uuid4()}", "X-Refund-Intent-Key": key,
    })
    assert preview.status_code == 200
    body = {**draft, "preview_sha256": preview.json()["preview_sha256"]}
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    digest = sha256(raw).hexdigest()
    assert preview.headers["X-Refund-Intent-SHA256"] == digest
    payment = "/api/v1/finance/payments/" + draft["original_payment_id"]
    trace = demo.client.get(payment + "/trace", headers={"Authorization": MAKER})
    assert preview.headers["X-Refund-Intent-Scope"] == trace.headers["X-Refund-Intent-Scope"]
    lookup = {"Authorization": MAKER, "X-Refund-Intent-Key": key, "X-Refund-Intent-SHA256": digest}
    submit = {"Authorization": MAKER, "Idempotency-Key": key, "X-Refund-Intent-SHA256": digest,
              "Content-Type": "application/json"}
    return payment + "/refund-intent", lookup, submit, raw


def test_bound_intent_replay_current_state_and_missing_receipt(finance):
    demo, repo, draft = finance
    client = demo.client
    path, lookup, submit, raw = reserve(demo, draft)
    before = repo.snapshot()
    prepared = client.get(path, headers=lookup).json()
    assert prepared["status"] == "retry_allowed" and prepared["body"].encode() == raw
    assert prepared["sha256"] == sha256(raw).hexdigest()
    assert not repo.snapshot().refunds
    first = client.post(REFUNDS, headers=submit, content=raw)
    assert first.status_code == 201 and first.headers["Idempotency-Replayed"] == "false"
    assert first.json()["state"] == "approval_pending"
    replay = client.post(REFUNDS, headers=submit, content=raw)
    assert replay.status_code == 201 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == first.json()
    for changed in (raw + b" ", raw.replace(b'"100"', b'"101"'), raw.replace(b'"synthetic-finance-ux4"', b'"v2"')):
        conflict = client.post(REFUNDS, headers=submit, content=changed)
        assert conflict.status_code == 409 and conflict.json()["code"] == "idempotency_conflict"
    record = client.get(path, headers=lookup).json()
    assert record["status"] == "accepted" and "body" not in record and record["refund"] == first.json()
    assert record["preview_sha256"] == json.loads(raw)["preview_sha256"]
    saved = repo.snapshot()
    assert len(saved.refunds) == 1
    audit = saved.audit_events[len(before.audit_events):]
    assert [(e.action, e.outcome) for e in audit] == [
        ("m14.get_refund_intent", "success"), ("m14.request_refund", "success"),
        *(("m14.request_refund", "denied") for _ in range(3)), ("m14.get_refund_intent", "success"),
    ]
    assert audit[1].aggregate_id == first.json()["id"]
    assert all(e.actor_id == demo.actor("finance-operator") and e.tenant_id == demo.world.tenant_id for e in audit)

    # Another independent application with the same amount must not win the lookup.
    second_draft = {**draft, "customer_request_evidence_id": demo.asset("other request").asset_id}
    _, _, other, other_raw = reserve(demo, second_draft)
    assert client.post(REFUNDS, headers=other, content=other_raw).status_code == 201
    rejected = demo.call("finance-checker", "POST", f"/finance/refunds/{first.json()['id']}/approval",
                         {"decision": "request_changes", "reason_code": "clarify"}, etag=first.headers["ETag"])
    assert rejected.body["state"] == "rejected" and rejected.body["version"] == 2
    assert client.get(path, headers=lookup).json()["refund"] == rejected.body
    # Simulate an expired command cache. The consumed reservation is still authoritative.
    slot = (demo.world.tenant_id, demo.actor("finance-operator"), "request_refund", submit["Idempotency-Key"])
    repo.atomic(lambda state: state.idempotency.pop(slot))
    missing = client.get(path, headers=lookup).json()
    assert missing["status"] == "unknown" and "body" not in missing and "refund" not in missing
    assert client.post(REFUNDS, headers=submit, content=raw).status_code == 409
    assert len(repo.snapshot().refunds) == 2


def test_lookup_requires_current_maker_tenant_payment_key_and_digest(finance):
    demo, repo, draft = finance
    client = demo.client
    path, lookup, submit, raw = reserve(demo, draft)
    # A different maker must never be able to obtain the pre-submit command bytes.
    denied = client.get(path, headers={**lookup, "Authorization": SECOND_MAKER})
    assert denied.status_code == 404 and "body" not in denied.json()
    assert draft["customer_request_evidence_id"] not in denied.text
    assert client.post(REFUNDS, headers=submit, content=raw).status_code == 201
    saved = repo.snapshot()
    other_payment, = [p.id for p in saved.payments.values() if p.id != draft["original_payment_id"]]
    checks = [
        (path, {}, 401),
        (path, {**lookup, "Authorization": PERSONAS_BY_KEY["finance-checker"].authorization}, 403),
        (path, {**lookup, "Authorization": SECOND_MAKER}, 404),
        (path, {**lookup, "Authorization": OTHER_TENANT}, 404),
        (path, {**lookup, "X-Refund-Intent-SHA256": "0" * 64}, 404),
        (path, {**lookup, "X-Refund-Intent-Key": str(uuid4())}, 404),
        (path.replace(draft["original_payment_id"], other_payment), lookup, 404),
        (path, {"Authorization": MAKER}, 422),
    ]
    for url, headers, status in checks:
        response = client.get(url, headers=headers)
        assert response.status_code == status
        assert not ({"refund", "body", "scope", "requested_amount", "key", "sha256"} & response.json().keys())
        assert all(value not in response.text for value in (
            submit["Idempotency-Key"], draft["customer_request_evidence_id"], next(iter(saved.refunds))[1],
        ))
    assert client.post(REFUNDS, headers={**submit, "Authorization": SECOND_MAKER}, content=raw).status_code == 404
    assert client.post(REFUNDS, headers={"Authorization": SECOND_MAKER, "Idempotency-Key": submit["Idempotency-Key"]},
                       json=draft).status_code == 404
    state = repo.snapshot()
    assert replace(state, audit_events=saved.audit_events) == saved
    assert all(e.outcome == "denied" for e in state.audit_events[len(saved.audit_events):])


def test_stale_source_returns_original_refusal_even_if_response_is_lost(finance):
    demo, repo, draft = finance
    path, lookup, submit, raw = reserve(demo, draft)
    other = {**draft, "customer_request_evidence_id": demo.asset("different request").asset_id}
    demo.call("finance-operator", "POST", "/finance/refunds", other, expect=(201,))
    for _ in range(2):
        response = demo.client.post(REFUNDS, headers=submit, content=raw)
        assert response.status_code == 409 and response.json()["code"] == "refund_preview_stale"
        returned = demo.client.get(path, headers=lookup).json()
        assert returned["status"] == "returned" and returned["code"] == "refund_preview_stale"
        assert "body" not in returned and "refund" not in returned
    state = repo.snapshot()
    assert len(state.refunds) == 1 and (demo.world.tenant_id, submit["Idempotency-Key"]) not in state.refund_idempotency_index
    assert [e.outcome for e in state.audit_events if e.action == "m14.request_refund"] == ["success", "failed"]
