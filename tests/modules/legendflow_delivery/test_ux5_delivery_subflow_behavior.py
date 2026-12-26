"""UC-08-A through UC-08-D subflow behavior tests through the formal platform host.

Task: UX5-DELIVERY-DEV-15 (handoff to UX5-DELIVERY W01-W04).
Every state change enters through mounted FastAPI /api/v1 routes, HMAC-signed
webhooks, event consumers, or dispatch workers. Repositories are read-only
for assertions (event counts, receipts, lineage, and audit evidence). Only
synthetic identities, assets, and fake provider ports are used; no real
notifications or external calls are made.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from secrets import token_bytes
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import (
    PERSONAS_BY_AUTHORIZATION,
    PERSONAS_BY_KEY,
    SyntheticPersona,
)
from longhao_platform.synthetic_seed import (
    Seeder,
    iso,
    onboard_customer,
    publish_research,
    seed_configuration,
)
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import utc_now
from modules.compliance.gate import (
    CAPABILITIES,
    CUSTOMER_DISPLAY,
    MODEL_SIGNAL_SUBSCRIPTION,
    SERVICE_ACTIVATION,
)
from modules.legendflow_delivery.domain import CHANNEL_PROVIDER_NAME, wire_time
from modules.legendflow_delivery.ports import IntegrationKey, SendOutcome
from modules.member_portfolio.synthetic import SYNTHETIC_MEMBER_SERVICE_CODE
from qa import test_ux_v4_member_portfolio as private
from qa.test_ux_v4_compliance import CompanyAuthorityFixture
from qa.test_ux_v4_decision import CASES, action, event_from, identity, post_event
from qa.test_ux_v4_research import publish_decision
from qa.test_ux_v4_subscriptions import SubscriptionSeeder
from qa.test_ux_v4_uat import bind_dedicated, subscribe_model
from tests.e2e.ux4_uat.test_bound_receipts import bound_event
from tests.modules.legendflow_delivery.test_ux5_common_report_access import (
    SyntheticCommonAuthority,
)
from workers.tasks.legendflow_delivery.tasks import DispatchWorker


class _MutableClock:
    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or utc_now()

    def __call__(self) -> datetime:
        return self._now

    def advance(self, seconds: int) -> None:
        self._now += timedelta(seconds=seconds)


def _auth(persona_key: str) -> dict[str, str]:
    return {"Authorization": PERSONAS_BY_KEY[persona_key].authorization}


def _register_member_c(monkeypatch: pytest.MonkeyPatch) -> SyntheticPersona:
    persona = SyntheticPersona(
        "member-c", "合成客戶丙", "客戶", frozenset({"member"}), actor_type="customer",
    )
    monkeypatch.setitem(PERSONAS_BY_KEY, persona.key, persona)
    monkeypatch.setitem(PERSONAS_BY_AUTHORIZATION, persona.authorization, persona)
    monkeypatch.setitem(
        SyntheticAuthenticator._principals, persona.authorization, persona.principal(),
    )
    return persona


@pytest.fixture
def delivery_host(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    authority = CompanyAuthorityFixture()
    for capability in CAPABILITIES:
        authority.approve(capability, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test"), company_approvals=authority,
    )
    with TestClient(create_app(runtime)) as client:
        assert runtime.readiness()[1]["broken_modules"] == []
        seed = SubscriptionSeeder(client, existing_world(runtime))
        config = seed_configuration(seed)
        yield seed, runtime, authority, config


@contextmanager
def _pause_m09_dispatch(world):
    original_workers = list(world.workers)
    world.workers[:] = [
        (name, (lambda: None) if name == "M09.dispatch" else fn)
        for name, fn in original_workers
    ]
    try:
        yield
    finally:
        world.workers[:] = original_workers


def _m07_version(seed: Seeder, version_id: str):
    return seed.world.modules["M07"].repository.read(
        lambda state: state.versions[seed.world.tenant_id, version_id],
    )


def _m08_outbox_events(seed: Seeder, event_type: str, aggregate_id: str | None = None):
    return seed.world.modules["M08"].repository.read(
        lambda state: [
            ev for ev in state.outbox.values()
            if ev.event_type == event_type
            and (aggregate_id is None or ev.aggregate_id == aggregate_id)
        ],
    )


def _m09_outbox_events(seed: Seeder, event_type: str, aggregate_id: str | None = None):
    return seed.world.modules["M09"].repository.read(
        lambda state: [
            ev for ev in state.outbox.values()
            if ev.event_type == event_type
            and (aggregate_id is None or ev.aggregate_id == aggregate_id)
        ],
    )


def _m09_deliveries_map(seed: Seeder):
    return seed.world.modules["M09"].repository.read(
        lambda state: {row.customer_id: row for row in state.deliveries.values()},
    )


def _m09_job_for_message(seed: Seeder, message_id: str):
    return seed.world.modules["M09"].repository.read(
        lambda state: state.jobs[
            seed.world.tenant_id, state.job_by_message[seed.world.tenant_id, message_id]
        ],
    )


def _m09_audits(seed: Seeder, *, action: str | None = None, correlation_id: str | None = None):
    return seed.world.modules["M09"].repository.read(
        lambda state: [
            row for row in state.audit_events
            if (action is None or row.action == action)
            and (correlation_id is None or row.correlation_id == correlation_id)
        ],
    )


def _send_signed_receipt(
    seed: Seeder,
    delivery_row: dict,
    *,
    provider_status: str,
    occurred_at: datetime | None = None,
    event_id: str | None = None,
):
    key_id = "synthetic-ux5-dev15-key"
    keys = seed.service("M09", "integration_keys")
    provider = CHANNEL_PROVIDER_NAME[delivery_row["channel"]]
    if key_id not in getattr(keys, "_keys", {}):
        keys.register(IntegrationKey(key_id, seed.world.tenant_id, token_bytes(32), provider))
    key = keys.resolve(key_id)
    now = occurred_at or utc_now()
    path = "/webhooks/message-receipts"
    payload = {
        "event_id": event_id or str(uuid4()),
        "delivery_id": delivery_row["id"],
        "provider_message_ref": delivery_row["provider_message_ref"] or f"ref-{delivery_row['id'][:8]}",
        "provider_status": provider_status,
        "provider_occurred_at": wire_time(now),
        "provider_receipt_asset_id": seed.asset(f"receipt-{delivery_row['id']}-{provider_status}").asset_id,
    }
    raw = json.dumps(payload).encode("utf-8")
    headers = seed.webhook_headers(key.key_id, epoch=True)
    headers["X-Webhook-Nonce"] = uuid4().hex
    material = "\n".join((
        headers["X-Webhook-Timestamp"],
        headers["X-Webhook-Nonce"],
        "POST",
        "/api/v1" + path,
        hashlib.sha256(raw).hexdigest(),
    ))
    headers["X-Webhook-Signature"] = hmac.new(
        key.secret, material.encode("utf-8"), hashlib.sha256,
    ).hexdigest()
    return seed.call(None, "POST", path, raw=raw, headers=headers, expect=(202,))


def _assert_report_denied(
    seed: Seeder,
    version_id: str,
    actor: str,
    *,
    expected_code: str = "report_access_not_entitled",
):
    correlation = str(uuid4())
    signer = seed.service("M09", "report_access")
    with patch.object(signer, "sign", wraps=signer.sign) as sign:
        response = seed.client.get(
            f"/api/v1/member/reports/{version_id}/access",
            headers={**_auth(actor), "X-Correlation-Id": correlation},
        )
        sign.assert_not_called()
    assert response.status_code == 403
    problem = response.json()
    assert problem["code"] == expected_code and problem["correlation_id"] == correlation
    assert not {"content_sha256", "download_url", "report_version_id", "audit_access_id"} & problem.keys()
    assert version_id not in response.text
    event, = _m09_audits(seed, correlation_id=correlation)
    assert (event.action, event.result, event.reason_code) == (
        "request_member_report_access", "denied", expected_code,
    )
    assert (event.tenant_id, event.actor_id, event.aggregate_id) == (
        seed.world.tenant_id, seed.actor(actor), version_id,
    )
    return event


def _terminate_contract(seed: Seeder, contract_id: str) -> None:
    current = seed.call("contract-operator", "GET", f"/contracts/{contract_id}")
    evidence = seed.asset(f"termination-request-{contract_id}")
    now = utc_now()
    resp = seed.call(
        "contract-operator",
        "POST",
        f"/contracts/{contract_id}/termination",
        {
            "requested_at": iso(now),
            "effective_at": iso(now),
            "reason_code": "customer_requested",
            "customer_request_evidence_id": evidence.asset_id,
            "refund_evaluation_required": True,
        },
        etag=current.etag,
    )
    assert resp.body["state"] == "terminated"


def _publish_revised_research(seed: Seeder, suffix: str, title: str):
    make_ref = synthetic_seed._pantheon_ref

    def revised_ref(external_id, *args, **kwargs):
        return make_ref(f"{external_id}-{suffix}", *args, **kwargs)

    with patch.object(synthetic_seed, "_pantheon_ref", revised_ref):
        return publish_research(seed, title=title)


def _subscribe_member_a_to_model(seed: Seeder, authority, config, monkeypatch: pytest.MonkeyPatch):
    from qa import test_ux_v4_subscriptions as subscription

    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    catalog = subscription.catalog

    def model_catalog(summary, now):
        listings, offers = catalog(summary, now)
        return tuple(
            tuple(
                row if row.portfolio_ref != "model-a" else type(row)(**{**row.__dict__, "portfolio_ref": "MODEL-SYN-01"})
                for row in rows
            )
            for rows in (listings, offers)
        )

    with monkeypatch.context() as mp:
        mp.setattr(subscription, "catalog", model_catalog)
        subscribe_model((seed, authority, config, member_a), refs=["MODEL-SYN-01", "model-b"])
    return member_a


def _onboard_member_b_dedicated_and_research(seed: Seeder, config, monkeypatch: pytest.MonkeyPatch):
    """Onboard member-b with dedicated private portfolio (distinct service tier)."""
    contract_id = bind_dedicated(seed, monkeypatch)
    route = f"{private.BASE}/{contract_id}"
    customer_id = seed.call("member-b", "GET", route).body["customer_id"]
    return {"contract_id": contract_id, "route": route, "customer_id": customer_id}


# ---------------------------------------------------------------------------
# UC-08-A: Common research publication, tiered delivery, receipts & guards
# ---------------------------------------------------------------------------


def test_uc08_a_n01_tiered_model_and_common_research_delivery_and_receipts(delivery_host, monkeypatch):
    """UX5-UC-08-A-N01: model signal goes only to subscriber; other-tier member reads common research."""
    seed, _runtime, authority, config = delivery_host
    member_a = _subscribe_member_a_to_model(seed, authority, config, monkeypatch)
    _onboard_member_b_dedicated_and_research(seed, config, monkeypatch)

    model_event = post_event(seed.client, event_from(seed.client, "model"))
    assert model_event.status_code == 202
    case = seed.client.get(f"{CASES}/{model_event.json()['decision_case_id']}", headers=identity())
    assigned = action(
        seed.client,
        action(seed.client, action(seed.client, case, "take"), "supplement"),
        "assign_research",
        actor="research-supervisor",
        analyst_id=seed.actor("analyst"),
    )
    assert assigned.status_code == 200
    formal = publish_decision(seed.client, seed.world, assigned.json(), MODEL_SIGNAL_SUBSCRIPTION)
    version = _m07_version(seed, formal["id"])

    publications = seed.call("analyst", "GET", "/publications").body["items"]
    publication, = publications
    assert publication["audience"]["kind"] == "model"
    assert publication["recipient_count"] == 1
    assert len(_m08_outbox_events(seed, "publication.created", publication["id"])) == 1

    # Role boundary: member cannot read staff delivery list.
    assert seed.client.get("/api/v1/deliveries", headers=_auth("member-a")).status_code == 403

    deliveries = seed.call("service-agent", "GET", "/deliveries").body["items"]
    assert len(deliveries) == 1
    row = deliveries[0]
    assert row["customer_id"] == member_a["customer_id"]
    assert row["state"] == "accepted" and row["accepted_at"]
    assert row["delivered_at"] is None and row["read_at"] is None

    # Deduplicated delivered receipt, followed by separate read receipt.
    event_id = str(uuid4())
    t_delivered = utc_now()
    t_read = t_delivered + timedelta(seconds=5)
    first = _send_signed_receipt(seed, row, provider_status="delivered", occurred_at=t_delivered, event_id=event_id)
    dup = _send_signed_receipt(seed, row, provider_status="delivered", occurred_at=t_delivered, event_id=event_id)
    assert first.body["status"] == "accepted" and dup.body["status"] == "duplicate"
    assert first.body["receipt_id"] == dup.body["receipt_id"]
    read_resp = _send_signed_receipt(seed, row, provider_status="read", occurred_at=t_read)
    assert read_resp.body["status"] == "accepted"

    after_row, = seed.call("service-agent", "GET", "/deliveries").body["items"]
    assert after_row["state"] == "delivered"
    assert after_row["accepted_at"] and after_row["delivered_at"] and after_row["read_at"]
    assert len(after_row["receipts"]) == 2
    assert {r["state"] for r in after_row["receipts"]} == {"delivered", "read"}
    assert len(_m09_outbox_events(seed, "delivery.status_changed", row["id"])) >= 3

    # Without M07 CommonReportAuthority, member-b (other tier, unsubscribed) is denied (Gap G1).
    _assert_report_denied(seed, version.id, "member-b")

    # With M07 common grant installed, member-b reads exact same body without signal delivery.
    common = SyntheticCommonAuthority(seed.world, version)
    monkeypatch.setitem(seed.world.modules["M07"].services, "common_report_authority", common)
    ticket_a = seed.call("member-a", "GET", f"/member/reports/{version.id}/access").body
    ticket_b = seed.call("member-b", "GET", f"/member/reports/{version.id}/access").body
    assert ticket_a["content_sha256"] == ticket_b["content_sha256"] == version.report_content_sha256
    assert ticket_a["download_url"] != ticket_b["download_url"]
    assert seed.call("member-b", "GET", "/member/feed").body["items"] == []
    assert len(seed.call("delivery-operator", "GET", "/deliveries").body["items"]) == 1
    audit_b, = [e for e in _m09_audits(seed, action="request_member_report_access") if e.id == ticket_b["audit_access_id"]]
    assert audit_b.result == "succeeded" and audit_b.eligibility.common_grant == common.grant


def test_uc08_a_e01_terminated_member_stopped_while_valid_member_delivered(delivery_host):
    """UX5-UC-08-A-E01: terminating one member stops only that delivery before provider send."""
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    member_b = onboard_customer(seed, config, "member-b", "合成會員乙", "+886900008602")

    with _pause_m09_dispatch(seed.world):
        research = publish_research(seed)
    assert research["stage"] == "published"
    queued = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    assert {r["customer_id"]: r["state"] for r in queued} == {
        member_a["customer_id"]: "queued", member_b["customer_id"]: "queued",
    }

    messages_before = _m09_deliveries_map(seed)
    channel = seed.service("M09", "channel_send")
    with patch.object(channel, "send", wraps=channel.send) as send:
        with _pause_m09_dispatch(seed.world):
            _terminate_contract(seed, member_a["contract_id"])
            seed.world.relay()
        seed.world.tick()
    assert send.call_count == 1
    assert send.call_args.args[2] == messages_before[member_b["customer_id"]].provider_idempotency_key

    by_customer = {r["customer_id"]: r for r in seed.call("delivery-operator", "GET", "/deliveries").body["items"]}
    stopped_a = by_customer[member_a["customer_id"]]
    sent_b = by_customer[member_b["customer_id"]]
    assert stopped_a["state"] == "suppressed" and stopped_a["accepted_at"] is None
    assert stopped_a["last_error_code"] in {"contract_terminated", "entitlement_not_active", "entitlement_revoked"}
    assert sent_b["state"] == "accepted" and sent_b["accepted_at"] is not None

    # Member A loses feed & report access with denied audit; Member B retains both.
    assert seed.call("member-a", "GET", "/member/feed").body["items"] == []
    _assert_report_denied(seed, research["report_version_id"], "member-a")
    assert [row["publication_id"] for row in seed.call("member-b", "GET", "/member/feed").body["items"]] == [
        research["publication_id"],
    ]
    assert seed.call("member-b", "GET", f"/member/reports/{research['report_version_id']}/access").status == 200

    # Re-dispatching the publication skips both existing deliveries (no duplicate sends).
    summary = seed.service("M09", "service").dispatch_publication(
        seed.world.tenant_id, research["publication_id"], correlation_id=str(uuid4()),
    )
    assert summary.skipped_existing == 2 and summary.created == 0


@pytest.mark.parametrize("cause", ["consent_withdrawn", "profile_changed"])
def test_uc08_a_e02_private_consent_or_profile_change_stops_private_only(delivery_host, monkeypatch, cause):
    """UX5-UC-08-A-E02: consent withdrawal or profile update suppresses private item without revoking common access."""
    seed, _runtime, authority, config = delivery_host
    _subscribe_member_a_to_model(seed, authority, config, monkeypatch)
    route, binding, event = bound_event(seed, monkeypatch)
    owner_customer = str(binding.customer_id)

    # Publish a model report granted as common research so we can confirm unrelated common access persists.
    model_event = post_event(seed.client, event_from(seed.client, "model"))
    assert model_event.status_code == 202
    model_case = seed.client.get(f"{CASES}/{model_event.json()['decision_case_id']}", headers=identity())
    model_assigned = action(
        seed.client,
        action(seed.client, action(seed.client, model_case, "take"), "supplement"),
        "assign_research",
        actor="research-supervisor",
        analyst_id=seed.actor("analyst"),
    )
    common_formal = publish_decision(seed.client, seed.world, model_assigned.json(), MODEL_SIGNAL_SUBSCRIPTION)
    common_version = _m07_version(seed, common_formal["id"])
    monkeypatch.setitem(
        seed.world.modules["M07"].services,
        "common_report_authority",
        SyntheticCommonAuthority(seed.world, common_version),
    )
    assert seed.call("member-b", "GET", f"/member/reports/{common_version.id}/access").status == 200

    # Publish a private member recommendation, pausing M09.dispatch before the send step.
    accepted = post_event(seed.client, event)
    assert accepted.status_code == 202
    case = seed.client.get(f"{CASES}/{accepted.json()['decision_case_id']}", headers=identity())
    assigned = action(
        seed.client,
        action(seed.client, action(seed.client, case, "take"), "supplement"),
        "assign_research",
        actor="research-supervisor",
        analyst_id=seed.actor("analyst"),
    )
    assert assigned.status_code == 200
    with _pause_m09_dispatch(seed.world):
        formal = publish_decision(seed.client, seed.world, assigned.json(), SYNTHETIC_MEMBER_SERVICE_CODE)
    private_version = _m07_version(seed, formal["id"])
    private_pub, = [
        p for p in seed.call("analyst", "GET", "/publications").body["items"]
        if p["report_version_id"] == private_version.id
    ]
    assert private_pub["audience"]["kind"] == "member"

    # Trigger material private change before provider send.
    if cause == "consent_withdrawn":
        current = seed.call("member-b", "GET", route)
        with monkeypatch.context() as mp:
            mp.setattr(private, "MEMBER", "member-b")
            private.consent(seed, route, current.etag, scopes=())
    else:
        profile_path = f"/customers/{owner_customer}"
        before_profile = seed.call("cms-operator", "GET", profile_path)
        seed.call("cms-operator", "PATCH", profile_path, {"display_name": "合成重大變更乙"}, etag=before_profile.etag)

    channel = seed.service("M09", "channel_send")
    with patch.object(channel, "send", wraps=channel.send) as send:
        seed.world.tick()
    send.assert_not_called()

    private_deliveries = [
        r for r in seed.call("delivery-operator", "GET", "/deliveries").body["items"]
        if r["publication_id"] == private_pub["id"]
    ]
    assert len(private_deliveries) == 1
    assert private_deliveries[0]["state"] == "suppressed"
    # Note: M09 maps a permits() denial (consent withdrawal / profile change) to entitlement_revoked
    # before checking report_readable(); recorded in ux5-delivery-subflow-behavior.md.
    assert private_deliveries[0]["last_error_code"] == "entitlement_revoked"
    assert _m07_version(seed, private_version.id) == private_version
    assert seed.call("member-b", "GET", "/member/feed").body["items"] == []
    _assert_report_denied(seed, private_version.id, "member-b")

    # Common research right on the unrelated model report remains active.
    assert seed.call("member-b", "GET", f"/member/reports/{common_version.id}/access").status == 200


# ---------------------------------------------------------------------------
# UC-08-B: Partial success / unknown / failed reconciliation & safe redrive
# ---------------------------------------------------------------------------


def test_uc08_b_n01_partial_success_unknown_failed_reconcile_and_redrive_on_host(delivery_host, monkeypatch):
    """UX5-UC-08-B-N01: reconcile unknown before redriving confirmed failure; never resend success."""
    seed, _runtime, _authority, config = delivery_host
    _register_member_c(monkeypatch)
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    member_b = onboard_customer(seed, config, "member-b", "合成會員乙", "+886900008602")
    member_c = onboard_customer(seed, config, "member-c", "合成會員丙", "+886900008603")

    with _pause_m09_dispatch(seed.world):
        research = publish_research(seed)
    assert research["stage"] == "published"

    m09_service = seed.service("M09", "service")
    clock = _MutableClock(utc_now())
    m09_service._clock = clock
    messages = _m09_deliveries_map(seed)
    key_a = messages[member_a["customer_id"]].provider_idempotency_key
    key_b = messages[member_b["customer_id"]].provider_idempotency_key
    key_c = messages[member_c["customer_id"]].provider_idempotency_key
    id_by_key = {
        key_a: member_a["customer_id"],
        key_b: member_b["customer_id"],
        key_c: member_c["customer_id"],
    }

    port = seed.service("M09", "channel_send")
    port.send = Mock(wraps=port.send)
    port.lookup = Mock(wraps=port.lookup)
    port.queue(key_b, SendOutcome("timeout"))
    port.queue(key_c, *[SendOutcome("rejected", error_code="provider_rejected")] * 5)

    worker = DispatchWorker(m09_service)
    for _ in range(5):
        worker.run_once("ux5-host", seed.world.tenant_id)
        clock.advance(60)

    def send_counts():
        from collections import Counter
        return Counter(id_by_key[c.args[2]] for c in port.send.call_args_list)

    def lookup_counts():
        from collections import Counter
        return Counter(id_by_key[c.args[1]] for c in port.lookup.call_args_list)

    rows = {r["customer_id"]: r for r in seed.call("delivery-operator", "GET", "/deliveries").body["items"]}
    _send_signed_receipt(seed, rows[member_a["customer_id"]], provider_status="delivered", occurred_at=clock())
    rows = {r["customer_id"]: r for r in seed.call("delivery-operator", "GET", "/deliveries").body["items"]}
    assert {cid: r["state"] for cid, r in rows.items()} == {
        member_a["customer_id"]: "delivered",
        member_b["customer_id"]: "unknown",
        member_c["customer_id"]: "failed",
    }
    assert send_counts() == {
        member_a["customer_id"]: 1,
        member_b["customer_id"]: 1,
        member_c["customer_id"]: 5,
    }
    assert lookup_counts() == {member_b["customer_id"]: 5}

    # Formal host RBAC separation: supervisor cannot list/reconcile; operator cannot redrive.
    unknown_row = rows[member_b["customer_id"]]
    failed_job = _m09_job_for_message(seed, rows[member_c["customer_id"]]["id"])
    assert seed.client.get("/api/v1/deliveries", headers=_auth("delivery-supervisor")).status_code == 403
    assert seed.client.post(
        f"/api/v1/deliveries/{unknown_row['id']}/reconciliation",
        json={"reason_code": "check_original"},
        headers={**_auth("delivery-supervisor"), "If-Match": f'"{unknown_row["version"]}"', "Idempotency-Key": "sup-rec-denied"},
    ).status_code == 403
    redrive_body = {
        "reason_code": "confirmed_failure_retry",
        "expected_event_id": failed_job.dead_letter_event_id,
        "approved_by": seed.actor("delivery-supervisor"),
        "revalidate_entitlement": True,
        "revalidate_content_expiry": True,
    }
    assert seed.client.post(
        f"/api/v1/dead-letters/{failed_job.id}/redrive",
        json={**redrive_body, "approved_by": seed.actor("delivery-operator")},
        headers={**_auth("delivery-operator"), "If-Match": f'"{failed_job.version}"', "Idempotency-Key": "op-redrive-denied"},
    ).status_code == 403

    # Step 2: Reconcile unknown (still unknown -> no send), then provider confirms acceptance -> no resend.
    still_unknown = seed.call(
        "delivery-operator",
        "POST",
        f"/deliveries/{unknown_row['id']}/reconciliation",
        {"reason_code": "check_original"},
        etag=f'"{unknown_row["version"]}"',
        expect=(202,),
    )
    assert still_unknown.body["state"] == "unknown"
    assert send_counts()[member_b["customer_id"]] == 1
    assert lookup_counts()[member_b["customer_id"]] == 6

    port.seed_accepted(key_b, "provider-ref-b-orig")
    resolved_b = seed.call(
        "delivery-operator",
        "POST",
        f"/deliveries/{unknown_row['id']}/reconciliation",
        {"reason_code": "check_original"},
        etag=f'"{still_unknown.body["version"]}"',
        expect=(202,),
    )
    assert resolved_b.body["state"] == "accepted"
    assert resolved_b.body["provider_message_ref"] == "provider-ref-b-orig"
    assert send_counts()[member_b["customer_id"]] == 1
    assert lookup_counts()[member_b["customer_id"]] == 7

    # Step 3: Supervisor safely redrives confirmed failed delivery (idempotent replay verified).
    redrive_key = "ux5-dev15-redrive-c"
    redrive_headers = {
        **_auth("delivery-supervisor"),
        "If-Match": f'"{failed_job.version}"',
        "Idempotency-Key": redrive_key,
    }
    with patch.object(seed.world, "tick"):
        first_redrive = seed.client.post(
            f"/api/v1/dead-letters/{failed_job.id}/redrive", json=redrive_body, headers=redrive_headers,
        )
        replay_redrive = seed.client.post(
            f"/api/v1/dead-letters/{failed_job.id}/redrive", json=redrive_body, headers=redrive_headers,
        )
    assert first_redrive.status_code == replay_redrive.status_code == 202
    assert replay_redrive.json() == first_redrive.json()
    assert replay_redrive.headers["idempotency-replayed"] == "true"

    worker_result = worker.run_once("ux5-host", seed.world.tenant_id)
    assert worker_result.accepted == 1
    assert send_counts() == {
        member_a["customer_id"]: 1,
        member_b["customer_id"]: 1,
        member_c["customer_id"]: 6,
    }

    final_rows = {r["customer_id"]: r for r in seed.call("delivery-operator", "GET", "/deliveries").body["items"]}
    assert final_rows[member_a["customer_id"]]["state"] == "delivered"
    assert final_rows[member_b["customer_id"]]["state"] == "accepted"
    assert final_rows[member_c["customer_id"]]["state"] == "accepted"
    for cid, original_msg in messages.items():
        assert final_rows[cid]["id"] == original_msg.id
        assert final_rows[cid]["publication_id"] == research["publication_id"]
        assert final_rows[cid]["content_sha256"] == original_msg.rendered_sha256

    assert any(
        e.actor_id == seed.actor("delivery-operator") and e.result == "succeeded"
        for e in _m09_audits(seed, action="reconcile_delivery")
    )
    assert any(
        e.actor_id == seed.actor("delivery-supervisor") and e.result == "succeeded"
        for e in _m09_audits(seed, action="redrive_delivery_event")
    )


def test_uc08_b_e01_expired_failed_delivery_blocks_redrive_and_preserves_miss(delivery_host):
    """UX5-UC-08-B-E01: expired dead-letter rejects redrive while keeping the original miss beside a new signal."""
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")

    with _pause_m09_dispatch(seed.world):
        research = publish_research(seed)
    m09_service = seed.service("M09", "service")
    original_clock = m09_service._clock
    clock = _MutableClock(utc_now())
    m09_service._clock = clock
    message = _m09_deliveries_map(seed)[member_a["customer_id"]]
    port = seed.service("M09", "channel_send")
    port.send = Mock(wraps=port.send)
    port.queue(message.provider_idempotency_key, *[SendOutcome("rejected", error_code="provider_rejected")] * 5)

    worker = DispatchWorker(m09_service)
    for _ in range(5):
        worker.run_once("ux5-host", seed.world.tenant_id)
        clock.advance(60)
    failed_job = _m09_job_for_message(seed, message.id)
    assert failed_job.status == "dead_letter"

    # Advance past the 30-day publication validity window.
    clock.advance(31 * 86400)
    denied = seed.call(
        "delivery-supervisor",
        "POST",
        f"/dead-letters/{failed_job.id}/redrive",
        {
            "reason_code": "retry_after_expiry",
            "expected_event_id": failed_job.dead_letter_event_id,
            "approved_by": seed.actor("delivery-supervisor"),
            "revalidate_entitlement": True,
            "revalidate_content_expiry": True,
        },
        etag=f'"{failed_job.version}"',
        expect=(409,),
    )
    assert denied.body["code"] == "content_expired_cannot_redrive"
    assert port.send.call_count == 5
    assert any(
        e.result == "denied" and e.reason_code == "content_expired_cannot_redrive"
        for e in _m09_audits(seed, action="redrive_delivery_event")
    )

    # Restore live clock and publish a new current recommendation; original miss remains intact.
    m09_service._clock = original_clock
    _publish_revised_research(seed, "b-e01-new", "有效新建議研究")
    items = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    assert len(items) == 2
    by_id = {row["id"]: row for row in items}
    assert by_id[message.id]["state"] == "failed"
    assert by_id[message.id]["attempt_count"] == 5
    assert by_id[message.id]["last_error_code"] == "provider_rejected"
    newer, = [row for row in items if row["id"] != message.id]
    assert newer["state"] == "accepted"


def test_uc08_b_e02_delivered_unread_is_not_failed_and_never_resent(delivery_host):
    """UX5-UC-08-B-E02: delivered but unread delivery is never treated as technical failure or redriven."""
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")

    port = seed.service("M09", "channel_send")
    port.send = Mock(wraps=port.send)
    publish_research(seed)
    row, = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    _send_signed_receipt(seed, row, provider_status="delivered")

    assert seed.call("delivery-operator", "GET", "/deliveries?state=failed").body["items"] == []
    delivered, = seed.call("delivery-operator", "GET", "/deliveries?state=delivered").body["items"]
    assert delivered["customer_id"] == member_a["customer_id"]
    assert delivered["delivered_at"] is not None and delivered["read_at"] is None
    assert delivered["allowed_actions"] == []

    job = _m09_job_for_message(seed, delivered["id"])
    denied = seed.call(
        "delivery-supervisor",
        "POST",
        f"/dead-letters/{job.id}/redrive",
        {
            "reason_code": "unread_retry_attempt",
            "expected_event_id": str(uuid4()),
            "approved_by": seed.actor("delivery-supervisor"),
            "revalidate_entitlement": True,
            "revalidate_content_expiry": True,
        },
        etag=f'"{job.version}"',
        expect=(409,),
    )
    assert denied.body["code"] == "job_not_dead_letter"
    assert port.send.call_count == 1
    assert any(
        e.result == "denied" and e.reason_code == "job_not_dead_letter"
        for e in _m09_audits(seed, action="redrive_delivery_event")
    )


# ---------------------------------------------------------------------------
# UC-08-C: Withdrawal, correction links, unsigned block & terminated notice
# ---------------------------------------------------------------------------


def test_uc08_c_n01_withdrawal_stops_queued_and_correction_links_deliveries(delivery_host):
    """UX5-UC-08-C-N01: withdrawal stops unsent queued delivery; correction links replacement to original."""
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    member_b = onboard_customer(seed, config, "member-b", "合成會員乙", "+886900008602")

    # Part 1: Withdrawal stops queued member-b delivery while preserving delivered member-a fact.
    with _pause_m09_dispatch(seed.world):
        recalled = publish_research(seed)
    m09_service = seed.service("M09", "service")
    messages = _m09_deliveries_map(seed)
    job_a = _m09_job_for_message(seed, messages[member_a["customer_id"]].id)
    leased = m09_service.lease_jobs("worker-a-only", seed.world.tenant_id, limit=10)
    assert any(j.id == job_a.id for j in leased)
    # Process ONLY member-a; member-b remains queued.
    assert m09_service.process_job("worker-a-only", seed.world.tenant_id, job_a.id).result == "accepted"
    rows = {r["customer_id"]: r for r in seed.call("delivery-operator", "GET", "/deliveries").body["items"]}
    _send_signed_receipt(seed, rows[member_a["customer_id"]], provider_status="delivered")

    pub_path = f"/publications/{recalled['publication_id']}"
    pub = seed.call("analyst", "GET", pub_path)
    withdraw_body = {
        "reason_code": "material_error",
        "evidence_asset_id": seed.asset("withdrawal-evidence-c-n01").asset_id,
        "notify_recipients": True,
        "notice_template_version": "notice-v1",
    }
    assert seed.client.post(
        f"/api/v1{pub_path}/withdrawal",
        json=withdraw_body,
        headers={**_auth("analyst"), "If-Match": pub.etag, "Idempotency-Key": "analyst-cannot-withdraw"},
    ).status_code == 403

    w_key = "ux5-dev15-withdraw-c-n01"
    w_headers = {
        **_auth("compliance-supervisor"),
        "If-Match": pub.etag,
        "Idempotency-Key": w_key,
    }
    w_resp = seed.client.post(f"/api/v1{pub_path}/withdrawal", json=withdraw_body, headers=w_headers)
    w_replay = seed.client.post(f"/api/v1{pub_path}/withdrawal", json=withdraw_body, headers=w_headers)
    assert w_resp.status_code == w_replay.status_code == 200
    assert w_resp.json()["state"] == "withdrawn"
    assert w_replay.json() == w_resp.json()
    assert w_replay.headers["idempotency-replayed"] == "true"

    seed.world.tick()
    assert len(_m08_outbox_events(seed, "publication.withdrawn", recalled["publication_id"])) == 1
    after_rows = {
        r["customer_id"]: r
        for r in seed.call("delivery-operator", "GET", "/deliveries").body["items"]
        if r["publication_id"] == recalled["publication_id"]
    }
    assert after_rows[member_a["customer_id"]]["state"] == "delivered"
    assert after_rows[member_b["customer_id"]]["state"] == "suppressed"
    assert after_rows[member_b["customer_id"]]["last_error_code"] == "publication_withdrawn"
    assert after_rows[member_b["customer_id"]]["accepted_at"] is None
    _assert_report_denied(seed, recalled["report_version_id"], "member-a")
    _assert_report_denied(seed, recalled["report_version_id"], "member-b")
    assert seed.call("member-a", "GET", "/member/feed").body["items"] == []

    # Part 2: Correction links replacement publication and replacement delivery lineage.
    orig = _publish_revised_research(seed, "c-n01-orig", "原版合成研究")
    repl = _publish_revised_research(seed, "c-n01-repl", "更正版合成研究")
    orig_path = f"/publications/{orig['publication_id']}"
    orig_pub = seed.call("analyst", "GET", orig_path)
    corr_body = {
        "replacement_publication_id": repl["publication_id"],
        "replacement_report_version_id": repl["report_version_id"],
        "reason_code": "material_correction",
    }
    assert seed.client.post(
        f"/api/v1{orig_path}/correction-links",
        json=corr_body,
        headers={**_auth("analyst"), "If-Match": orig_pub.etag, "Idempotency-Key": "analyst-cannot-correct"},
    ).status_code == 403
    linked = seed.call("analyst-reviewer", "POST", f"{orig_path}/correction-links", corr_body, etag=orig_pub.etag)
    assert linked.body["state"] == "corrected"
    assert linked.body["correction_publication_id"] == repl["publication_id"]

    seed.world.tick()
    assert len(_m08_outbox_events(seed, "publication.corrected", orig["publication_id"])) == 1

    all_deliveries = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    orig_by_cust = {r["customer_id"]: r for r in all_deliveries if r["publication_id"] == orig["publication_id"]}
    repl_by_cust = {r["customer_id"]: r for r in all_deliveries if r["publication_id"] == repl["publication_id"]}
    for cid in (member_a["customer_id"], member_b["customer_id"]):
        assert repl_by_cust[cid]["replaces_delivery_id"] == orig_by_cust[cid]["id"]

    feed_a = {row["publication_id"]: row for row in seed.call("member-a", "GET", "/member/feed").body["items"]}
    assert feed_a[orig["publication_id"]]["state"] == "corrected"
    assert feed_a[orig["publication_id"]]["correction_publication_id"] == repl["publication_id"]
    assert feed_a[repl["publication_id"]]["state"] == "published"
    _assert_report_denied(seed, orig["report_version_id"], "member-a")
    assert seed.call("member-a", "GET", f"/member/reports/{repl['report_version_id']}/access").status == 200


def test_uc08_c_e01_unsigned_replacement_blocked_and_timestamps_not_backdated(delivery_host):
    """UX5-UC-08-C-E01: unsigned draft cannot publish or link as correction; original timestamps remain intact."""
    seed, _runtime, _authority, config = delivery_host
    onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")

    orig = publish_research(seed)
    orig_path = f"/publications/{orig['publication_id']}"
    orig_pub = seed.call("analyst", "GET", orig_path)
    orig_version = _m07_version(seed, orig["report_version_id"])

    # Create an unsigned recommendation version referencing a non-published report ID.
    unsigned_report_id = str(uuid4())
    series = seed.call("analyst", "POST", "/recommendation-series", {
        "instrument_ref": {"market": "TWSE", "instrument_code": "2317", "instrument_type": "equity"},
        "strategy_scope_ref": "unsigned-correction-check",
        "research_origin_ref": synthetic_seed._pantheon_ref("unsigned-c-e01", "report"),
    })
    seed.call(
        "analyst",
        "POST",
        f"/recommendation-series/{series.body['id']}/versions",
        {
            "action": "entry",
            "rationale": "未簽署草稿不得發布或關聯更正",
            "supporting_report_version_ids": [unsigned_report_id],
            "valid_from": iso(utc_now()),
            "valid_until": iso(utc_now() + timedelta(days=30)),
            "source_candidate_id": orig["candidate_id"],
        },
        etag=series.etag,
    )
    assert [p["id"] for p in seed.call("analyst", "GET", "/publications").body["items"]] == [orig["publication_id"]]

    blocked = seed.call(
        "analyst-reviewer",
        "POST",
        f"{orig_path}/correction-links",
        {
            "replacement_publication_id": str(uuid4()),
            "replacement_report_version_id": unsigned_report_id,
            "reason_code": "unsigned_draft_attempt",
        },
        etag=orig_pub.etag,
        expect=(422,),
    )
    assert blocked.body["code"] == "replacement_not_found"
    assert len(_m08_outbox_events(seed, "publication.corrected", orig["publication_id"])) == 0
    assert seed.call("analyst", "GET", orig_path).body["state"] == "published"

    repl = _publish_revised_research(seed, "c-e01-signed", "已簽署更正研究")
    repl_version = _m07_version(seed, repl["report_version_id"])
    seed.call(
        "analyst-reviewer",
        "POST",
        f"{orig_path}/correction-links",
        {
            "replacement_publication_id": repl["publication_id"],
            "replacement_report_version_id": repl["report_version_id"],
            "reason_code": "signed_correction",
        },
        etag=orig_pub.etag,
    )
    orig_after = seed.call("analyst", "GET", orig_path).body
    assert orig_after["published_at"] == orig_pub.body["published_at"]
    assert _m07_version(seed, orig["report_version_id"]).signed_at == orig_version.signed_at
    assert repl_version.signed_at >= orig_version.signed_at


def test_uc08_c_e02_withdrawn_record_stays_immutable_and_requires_new_version(delivery_host):
    """UX5-UC-08-C-E02: withdrawn publication cannot be revived; reissue creates a new version while keeping withdrawal."""
    seed, _runtime, _authority, config = delivery_host
    onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")

    orig = publish_research(seed)
    assert seed.call("member-a", "GET", f"/member/reports/{orig['report_version_id']}/access").status == 200
    orig_path = f"/publications/{orig['publication_id']}"
    orig_pub = seed.call("analyst", "GET", orig_path)

    with patch.object(seed.world, "tick"):
        withdrawn = seed.call(
            "compliance-supervisor",
            "POST",
            f"{orig_path}/withdrawal",
            {
                "reason_code": "recalled_then_reassessed",
                "evidence_asset_id": seed.asset("withdraw-c-e02").asset_id,
                "notify_recipients": False,
                "notice_template_version": "notice-v1",
            },
            etag=orig_pub.etag,
        )
        assert withdrawn.body["state"] == "withdrawn"
        # Old URL immediately re-validates and fails even before event relay.
        _assert_report_denied(seed, orig["report_version_id"], "member-a")

    seed.world.tick()
    _assert_report_denied(seed, orig["report_version_id"], "member-a")
    assert seed.call(
        "compliance-supervisor",
        "POST",
        f"{orig_path}/withdrawal",
        {
            "reason_code": "second_withdraw",
            "evidence_asset_id": seed.asset("withdraw-c-e02-2").asset_id,
            "notify_recipients": False,
            "notice_template_version": "notice-v1",
        },
        etag=withdrawn.etag,
        expect=(409,),
    ).body["code"] == "publication_terminal"

    reissued = _publish_revised_research(seed, "c-e02-reissue", "重簽新版研究")
    assert reissued["publication_id"] != orig["publication_id"]
    assert reissued["report_version_id"] != orig["report_version_id"]
    assert seed.call(
        "analyst-reviewer",
        "POST",
        f"{orig_path}/correction-links",
        {
            "replacement_publication_id": reissued["publication_id"],
            "replacement_report_version_id": reissued["report_version_id"],
            "reason_code": "cannot_overwrite_withdrawn",
        },
        etag=withdrawn.etag,
        expect=(409,),
    ).body["code"] == "publication_not_correctable"

    assert seed.call("member-a", "GET", f"/member/reports/{reissued['report_version_id']}/access").status == 200
    orig_final = seed.call("analyst", "GET", orig_path).body
    assert orig_final["state"] == "withdrawn"
    assert orig_final["withdrawal_reason_code"] == "recalled_then_reassessed"
    assert orig_final["recipient_count"] == 1
    assert [p["id"] for p in seed.call("analyst", "GET", "/publications?state=withdrawn").body["items"]] == [
        orig["publication_id"],
    ]
    assert len(_m08_outbox_events(seed, "publication.withdrawn", orig["publication_id"])) == 1
    _assert_report_denied(seed, orig["report_version_id"], "member-a")


def test_uc08_c_e03_terminated_member_gets_no_new_signal_while_history_preserved(delivery_host):
    """UX5-UC-08-C-E03: correction does not reopen subscription or send a new signal to a terminated member."""
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    member_b = onboard_customer(seed, config, "member-b", "合成會員乙", "+886900008602")

    orig = publish_research(seed)
    _terminate_contract(seed, member_a["contract_id"])
    seed.world.tick()

    repl = _publish_revised_research(seed, "c-e03-repl", "更正後新研究")
    orig_path = f"/publications/{orig['publication_id']}"
    orig_pub = seed.call("analyst", "GET", orig_path)
    seed.call(
        "analyst-reviewer",
        "POST",
        f"{orig_path}/correction-links",
        {
            "replacement_publication_id": repl["publication_id"],
            "replacement_report_version_id": repl["report_version_id"],
            "reason_code": "material_correction",
        },
        etag=orig_pub.etag,
    )
    seed.world.tick()

    entitlements_a = seed.call(
        "contract-operator", "GET", f"/customers/{member_a['customer_id']}/entitlements",
    ).body["items"]
    assert all(e["state"] != "active" for e in entitlements_a)

    repl_pub = seed.call("analyst", "GET", f"/publications/{repl['publication_id']}").body
    assert repl_pub["recipient_count"] == 1
    repl_deliveries = [
        r for r in seed.call("delivery-operator", "GET", "/deliveries").body["items"]
        if r["publication_id"] == repl["publication_id"]
    ]
    assert [r["customer_id"] for r in repl_deliveries] == [member_b["customer_id"]]
    assert seed.call("member-a", "GET", "/member/feed").body["items"] == []

    # Original affected cohort & delivery record remain intact.
    orig_after = seed.call("analyst", "GET", orig_path).body
    assert orig_after["recipient_count"] == 2
    orig_deliveries = [
        r for r in seed.call("service-agent", "GET", "/deliveries").body["items"]
        if r["publication_id"] == orig["publication_id"]
    ]
    assert {r["customer_id"] for r in orig_deliveries} == {member_a["customer_id"], member_b["customer_id"]}


# ---------------------------------------------------------------------------
# UC-08-D: Exact version link repair, terminated retention & private isolation
# ---------------------------------------------------------------------------


def test_uc08_d_n01_exact_version_link_repair_never_swaps_to_newer_version(delivery_host):
    """UX5-UC-08-D-N01: repairing v1 digest restores exact v1 download across tiers and never swaps to v2."""
    seed, _runtime, _authority, config = delivery_host
    onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601", annual_fee="36000.00")
    onboard_customer(seed, config, "member-b", "合成會員乙", "+886900008602", annual_fee="24000.00")

    v1 = publish_research(seed, title="正式研究 V1")
    v2 = _publish_revised_research(seed, "d-n01-v2", "正式研究 V2")
    assert v1["report_version_id"] != v2["report_version_id"]
    v1_ver = _m07_version(seed, v1["report_version_id"])
    v2_ver = _m07_version(seed, v2["report_version_id"])
    assert v1_ver.report_content_sha256 != v2_ver.report_content_sha256

    store = seed.service("M09", "report_access")
    channel = seed.service("M09", "channel_send")
    with patch.object(channel, "send", wraps=channel.send) as send:
        with patch.object(store, "content_sha256", return_value="0" * 64):
            _assert_report_denied(seed, v1_ver.id, "member-b")
        ticket_a = seed.call("member-a", "GET", f"/member/reports/{v1_ver.id}/access").body
        ticket_b = seed.call("member-b", "GET", f"/member/reports/{v1_ver.id}/access").body
        send.assert_not_called()

    assert ticket_a["report_version_id"] == ticket_b["report_version_id"] == v1_ver.id
    assert ticket_a["content_sha256"] == ticket_b["content_sha256"] == v1_ver.report_content_sha256
    assert ticket_a["content_sha256"] != v2_ver.report_content_sha256
    assert ticket_a["download_url"] != ticket_b["download_url"]


def test_uc08_d_e01_terminated_member_access_denied_while_staff_retains_evidence(delivery_host):
    """UX5-UC-08-D-E01: terminated member cannot access report link, while staff retain full audit evidence."""
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")

    research = publish_research(seed)
    row, = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    _send_signed_receipt(seed, row, provider_status="delivered")
    assert seed.call("member-a", "GET", f"/member/reports/{research['report_version_id']}/access").status == 200

    _terminate_contract(seed, member_a["contract_id"])
    seed.world.tick()

    _assert_report_denied(seed, research["report_version_id"], "member-a")
    assert seed.call("member-a", "GET", "/member/feed").body["items"] == []

    retained_delivery, = seed.call("service-agent", "GET", "/deliveries").body["items"]
    assert retained_delivery["id"] == row["id"]
    assert retained_delivery["entitlement_id"] == row["entitlement_id"]
    assert retained_delivery["content_sha256"] == row["content_sha256"]
    assert retained_delivery["receipts"][0]["state"] == "delivered"

    retained_pub = seed.call("service-agent", "GET", f"/publications/{research['publication_id']}").body
    assert retained_pub["report_version_id"] == research["report_version_id"]
    assert len(retained_pub["audience"]["snapshot_sha256"]) == 64
    assert seed.call("analyst", "GET", f"/report-versions/{research['report_version_id']}").status == 200


def test_uc08_d_e02_private_portfolio_and_supplement_isolated_with_security_audit(delivery_host, monkeypatch):
    """UX5-UC-08-D-E02: cross-member read of private holdings or supplement is denied and audited."""
    seed, _runtime, _authority, config = delivery_host
    onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    route, binding, event = bound_event(seed, monkeypatch)

    # Member A cannot read Member B's private workspace/holdings.
    seed.call("member-a", "GET", route, expect=(404,))

    accepted = post_event(seed.client, event)
    assert accepted.status_code == 202
    case = seed.client.get(f"{CASES}/{accepted.json()['decision_case_id']}", headers=identity())
    assigned = action(
        seed.client,
        action(seed.client, action(seed.client, case, "take"), "supplement"),
        "assign_research",
        actor="research-supervisor",
        analyst_id=seed.actor("analyst"),
    )
    formal = publish_decision(seed.client, seed.world, assigned.json(), SYNTHETIC_MEMBER_SERVICE_CODE)
    private_version = _m07_version(seed, formal["id"])

    # Unauthorized cross-member read denied with security audit event.
    _assert_report_denied(seed, private_version.id, "member-a")

    # Even a contradictory CommonReportAuthority grant cannot expose a member-scoped report.
    monkeypatch.setitem(
        seed.world.modules["M07"].services,
        "common_report_authority",
        SyntheticCommonAuthority(seed.world, private_version),
    )
    _assert_report_denied(seed, private_version.id, "member-a")
    assert seed.call("member-a", "GET", "/member/feed").body["items"] == []

    # Unassigned analyst cannot read the private report version.
    seed.call("analyst-2", "GET", f"/report-versions/{private_version.id}", expect=(403, 404))

    # Authorized owner reads her own private report with no common grant.
    ticket_b = seed.call("member-b", "GET", f"/member/reports/{private_version.id}/access").body
    audit_b, = [e for e in _m09_audits(seed, action="request_member_report_access") if e.id == ticket_b["audit_access_id"]]
    assert audit_b.eligibility.common_grant is None
    assert audit_b.eligibility.owner_customer_id == str(binding.customer_id)
    feed_b, = seed.call("member-b", "GET", "/member/feed").body["items"]
    assert feed_b["report_version_ids"] == [private_version.id]

    # General staff publication/delivery listings do not expose private holdings content.
    pub_list = seed.call("service-agent", "GET", "/publications").body["items"]
    deliv_list = seed.call("service-agent", "GET", "/deliveries").body["items"]
    assert "synthetic holding source" not in json.dumps(pub_list)
    assert "synthetic holding source" not in json.dumps(deliv_list)
