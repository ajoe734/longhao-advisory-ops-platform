"""UC-08-D / W01: shared reports and the private recommendation feed."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import (
    SERVICE_CODE, Seeder, iso, onboard_customer, publish_research, seed_configuration,
)
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import utc_now
from modules.legendflow_delivery.domain import DependencyUnavailableError, wire_time
from modules.legendflow_delivery.ports import FakeReportEligibilityPort
from modules.legendflow_delivery.service import LegendflowDeliveryService


def _auth(member):
    return {"Authorization": PERSONAS_BY_KEY[member].authorization}


def _denied(seed, version_id, actor="member-a", *, tenant=None, code="report_access_not_entitled"):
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
    assert problem["code"] == code and problem["correlation_id"] == correlation
    assert not {"content_sha256", "download_url", "report_version_id", "audit_access_id"} & problem.keys()
    assert version_id not in response.text and "synthetic-" not in response.text
    event, = seed.world.modules["M09"].repository.read(
        lambda state: [e for e in state.audit_events if e.correlation_id == correlation])
    assert (event.action, event.result, event.reason_code) == ("request_member_report_access", "denied", code)
    assert (event.tenant_id, event.actor_id, event.aggregate_id) == (tenant or seed.world.tenant_id, seed.actor(actor), version_id)


def test_member_joining_after_publication_can_read_shared_report_without_delivery(monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        world = existing_world(runtime)
        seed = Seeder(client, world)
        config = seed_configuration(seed)
        first = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
        research = publish_research(seed)
        assert research["stage"] == "published"
        later = onboard_customer(seed, config, "member-b", "合成會員乙", "+886900008602", annual_fee="24000.00")
        entitlement, = seed.call(
            "contract-operator", "GET", f"/customers/{later['customer_id']}/entitlements",
        ).body["items"]
        assert (entitlement["state"], entitlement["service_code"]) == ("active", SERVICE_CODE)
        publication = seed.call("analyst", "GET", f"/publications/{research['publication_id']}").body
        assert (publication["state"], publication["audience"]["kind"]) == ("published", "research")
        deliveries = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
        assert [row["customer_id"] for row in deliveries] == [first["customer_id"]]
        assert seed.call("member-b", "GET", "/member/feed").body["items"] == []

        path = f"/api/v1/member/reports/{research['report_version_id']}/access"
        response = client.get(path, headers=_auth("member-b"))
        assert response.status_code == 200, response.json().get("code")
        ticket = response.json()
        assert ticket["report_version_id"] == research["report_version_id"]
        original = client.get(path, headers=_auth("member-a")).json()
        assert original["content_sha256"] == ticket["content_sha256"]
        assert original["download_url"] != ticket["download_url"]
        assert seed.call("member-b", "GET", "/member/feed").body["items"] == []
        event, = world.modules["M09"].repository.read(
            lambda state: [e for e in state.audit_events if e.id == ticket["audit_access_id"]])
        assert (event.result, event.actor_id, event.aggregate_id) == (
            "succeeded", seed.actor("member-b"), research["report_version_id"])
        proof = event.eligibility
        version = seed.call("analyst", "GET", f"/report-versions/{research['report_version_id']}").body
        assert proof.policy_sha256 == version["audience_policy"]["audience_policy_sha256"]
        assert (proof.scope, proof.publication_id, proof.signature_id) == (
            "research", publication["id"], publication["signature_id"])
        assert (proof.entitlement.customer_id, proof.entitlement.entitlement_id, proof.entitlement_version,
                proof.entitlement.decision_id) == (
            later["customer_id"], entitlement["id"], entitlement["version"], entitlement["last_decision_id"])
        assert ticket["download_url"] not in repr(event)

        # Delay the event relay. Both live authorities must veto a new request
        # even while M09's local records are unchanged.
        with patch.object(world, "tick"):
            seed.call("contract-supervisor", "POST", f"/entitlements/{entitlement['id']}/suspension", {
                "reason_code": "synthetic_check", "evidence_ref": seed.asset("hold").asset_id,
            }, etag=f'"{entitlement["version"]}"')
            _denied(seed, research["report_version_id"], "member-b")
            assert client.get(path, headers=_auth("member-a")).status_code == 200
            seed.call("compliance-supervisor", "POST", f"/signatures/{publication['signature_id']}/revocation", {
                "reason_code": "synthetic_check", "evidence_asset_id": seed.asset("revocation").asset_id,
                "effective_at": iso(utc_now()), "notify_recipients": True,
            }, etag='"1"')
            assert not world.modules["M09"].repository.snapshot().revoked_signatures
            _denied(seed, research["report_version_id"])
        world.tick()
        assert (world.tenant_id, research["report_version_id"]) in world.modules["M09"].repository.snapshot().revoked_signatures
        _denied(seed, research["report_version_id"])


@pytest.fixture(scope="module")
def published():
    with pytest.MonkeyPatch.context() as env:
        env.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
        runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
        with TestClient(create_app(runtime)) as client:
            seed = Seeder(client, existing_world(runtime))
            config = seed_configuration(seed)
            onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008603")
            research = publish_research(seed)
            assert research["stage"] == "published"
            assert seed.call("member-a", "GET", "/member/feed").body["items"]
            yield seed, research


def test_another_signed_service_does_not_match_an_active_right(published, monkeypatch):
    seed, research = published
    monkeypatch.setattr(synthetic_seed, "SERVICE_CODE", "OTHER_RESEARCH")
    other = publish_research(seed, instrument="2317", title="合成不同服務")
    assert other["stage"] == "published"
    seed.call("member-a", "GET", f"/member/reports/{research['report_version_id']}/access")
    _denied(seed, other["report_version_id"])


def test_actor_tenant_and_customer_are_all_bound_to_the_request(published, monkeypatch):
    seed, research = published
    version = research["report_version_id"]
    _denied(seed, version, "member-b")
    _denied(seed, version, "delivery-operator", code="member_session_required")
    _denied(seed, str(uuid4()))
    _denied(seed, research["candidate_id"])
    # The authenticated actor is the same, but the verified tenant is different.
    tenant = uuid4()
    principal = replace(PERSONAS_BY_KEY["member-a"].principal(), tenant_id=tenant)
    with patch.object(seed.client.app.state.runtime.base_authenticator, "authenticate", return_value=principal):
        _denied(seed, version, tenant=str(tenant))
    # A stale resolver returns A's customer ID to B. The authoritative link disagrees.
    customer = seed.world.customer_for(seed.actor("member-a"))
    monkeypatch.setattr(seed.world, "customer_for", lambda actor: customer)
    _denied(seed, version, "member-b")


@pytest.mark.parametrize("asset_kind", ["private", "foreign", "unknown", "altered", "private_evidence"])
def test_a_delivery_never_promotes_private_or_unknown_material(published, monkeypatch, asset_kind):
    seed, research = published
    world = seed.world
    version_id = research["report_version_id"]
    report = world.modules["M07"].repository.read(lambda state: state.versions[world.tenant_id, version_id])
    asset_id = report.evidence_snapshot_asset_ids[0] if asset_kind == "private_evidence" else report.report_asset_id
    asset = world.assets[asset_id]
    if asset_kind == "altered":
        asset = replace(asset, content="changed content")
    elif asset_kind == "unknown":
        asset = replace(asset, classification="unclassified")
    else:
        owner = str(uuid4()) if asset_kind == "foreign" else world.customer_for(seed.actor("member-a"))
        asset = replace(asset, classification="customer_confidential", customer_id=owner)
    monkeypatch.setitem(world.assets, asset_id, asset)
    _denied(seed, version_id)


@pytest.mark.parametrize(("module", "table", "changes"), [
    ("M05", "candidates", {"customer_distribution_allowed": False}),
    ("M05", "candidates", {"license_scope_ref": "unknown"}),
    ("M07", "versions", {"status": "draft"}),
    ("M07", "versions", {"decision_scope": {"portfolio_kind": "member"}}),
    ("M07", "signatures", {"bundle_sha256": "0" * 64}),
    ("M08", "verified_reports", {"revoked": True}),
    ("M08", "verified_reports", {"revoked": None}),
    ("M08", "verified_reports", {"report_version_id": str(uuid4())}),
    ("M08", "publications", {"signature_id": str(uuid4())}),
    ("M08", "publications", {"state": "withdrawn"}),
    ("M08", "publications", {"state": "corrected"}),
    ("M08", "publications", {"valid_until": utc_now() - timedelta(days=1)}),
    ("M08", "publications", {"audience": None}),
    ("M08", "snapshots", {"snapshot_sha256": "0" * 64}),
    ("M02", "contracts", {"status": "terminated"}),
    ("M02", "entitlements", {"status": "eligible"}),
    ("M02", "entitlements", {"status": "revoked"}),
    ("M02", "entitlements", {"restriction_codes": ["hold"]}),
    ("M02", "entitlements", {"restriction_codes": None}),
    ("M02", "entitlements", {"valid_until": utc_now() - timedelta(days=1)}),
    ("M02", "entitlements", {"valid_from": utc_now() + timedelta(days=1)}),
    ("M02", "entitlements", {"last_decision_id": None}),
    ("M02", "entitlements", {"tenant_id": str(uuid4())}),
    ("M02", "entitlements", {"customer_id": str(uuid4())}),
])
def test_inconsistent_live_evidence_vetoes_even_an_existing_delivery(published, monkeypatch, module, table, changes):
    seed, research = published
    # Inject an inconsistent read at the synthetic provider boundary only.
    # No writes to any owner repository. M09 still runs the complete resolver.
    repository = seed.world.modules[module].repository
    snapshot = repository.snapshot()
    rows = getattr(snapshot, table)
    replies = {key: replace(row, **changes) for key, row in rows.items()}
    assert replies
    altered = replace(snapshot, **{table: replies})
    monkeypatch.setattr(repository, "read", lambda reader: reader(altered))
    _denied(seed, research["report_version_id"])


@pytest.mark.parametrize("module", ["M01", "M02", "M05", "M07", "M08"])
def test_unavailable_authority_has_no_delivery_fallback(published, monkeypatch, module):
    seed, research = published

    def unavailable(reader):
        raise DependencyUnavailableError("synthetic-private-detail")

    monkeypatch.setattr(seed.world.modules[module].repository, "read", unavailable)
    _denied(seed, research["report_version_id"])


def test_report_store_must_match_before_signing(published, monkeypatch):
    seed, research = published
    monkeypatch.setattr(seed.service("M09", "report_access"), "content_sha256", lambda *_: "0" * 64)
    _denied(seed, research["report_version_id"])


def test_ticket_and_signer_share_the_earlier_entitlement_deadline(published, monkeypatch):
    seed, research = published
    repository = seed.world.modules["M02"].repository
    snapshot = repository.snapshot()
    deadline = utc_now() + timedelta(seconds=30)
    rights = {key: replace(row, valid_until=deadline) for key, row in snapshot.entitlements.items()}
    monkeypatch.setattr(repository, "read", lambda reader: reader(replace(snapshot, entitlements=rights)))
    signer = seed.service("M09", "report_access")
    version = research["report_version_id"]
    with patch.object(signer, "sign", wraps=signer.sign) as sign:
        ticket = seed.call("member-a", "GET", f"/member/reports/{version}/access").body
    assert ticket["expires_at"] == wire_time(deadline)
    sign.assert_called_once_with(
        seed.world.tenant_id, version, seed.world.customer_for(seed.actor("member-a")),
        expected_sha256=ticket["content_sha256"], expires_at=deadline,
    )


def test_production_rejects_a_fake_eligibility_reader_even_if_other_ports_are_real():
    adapter = SimpleNamespace(is_fake=False)
    publications = SimpleNamespace(is_fake=False, report_eligibility=FakeReportEligibilityPort())
    with pytest.raises(RuntimeError, match="fake M09 adapters"):
        LegendflowDeliveryService(
            adapter, publications=publications, recipients=adapter, entitlements=adapter, report_access=adapter,
            channel_proof=adapter, channel_send=adapter, integration_keys=adapter, hmac_key=b"0" * 32,
            environment="production",
        )
