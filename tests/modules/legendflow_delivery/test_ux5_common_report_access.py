"""BUS-20-02 through mounted HTTP handlers and the synthetic signature/dispatch workers."""
from datetime import timedelta
from unittest.mock import patch

import pytest

from longhao_platform.synthetic_seed import SERVICE_CODE, publish_research
from longhao_platform.types import utc_now
from modules.compliance.gate import CAPABILITIES, CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION, SERVICE_ACTIVATION
from modules.legendflow_delivery.ports import CommonReportGrant
from modules.member_portfolio.synthetic import SYNTHETIC_MEMBER_SERVICE_CODE
from modules.report_signature.domain import canonical_hash
from qa.test_ux_v4_research import decision_handoff, publish_decision
from qa.test_ux_v4_uat import bind_dedicated, tenant
from tests.modules.legendflow_delivery.test_ux5_report_eligibility import _auth, _denied


class SyntheticCommonAuthority:
    """Fixture for the missing M07 projection, never a replacement eligibility resolver."""

    def __init__(self, world, version):
        self.grant = CommonReportGrant(
            tenant_id=world.tenant_id, report_version_id=version.id, signature_id=version.signature_id,
            bundle_manifest_sha256=version.bundle_manifest_sha256, content_sha256=version.report_content_sha256,
            policy_sha256=version.audience_policy["audience_policy_sha256"],
            source_candidate_id=version.source_candidate_id, source_ref_sha256=canonical_hash(version.source_artifact_ref),
            evidence_sha256=tuple(world.assets[key].sha256 for key in version.evidence_snapshot_asset_ids),
            classification="common_research_body", audience="active_members", source_distribution_allowed=True,
            valid_from=version.signed_at, valid_until=utc_now() + timedelta(seconds=90),
        )

    def current(self, tenant_id, report_version_id):
        return self.grant


@pytest.fixture
def members(tenant, monkeypatch):
    (seed, company, _, _), _ = tenant
    for capability in CAPABILITIES:
        company.approve(capability, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
    bind_dedicated(seed, monkeypatch)
    return seed, company


def _version(seed, version_id):
    return seed.world.modules["M07"].repository.read(lambda state: state.versions[seed.world.tenant_id, version_id])


def _install(seed, version, monkeypatch):
    authority = SyntheticCommonAuthority(seed.world, version)
    monkeypatch.setitem(seed.world.modules["M07"].services, "common_report_authority", authority)
    return authority


def _read(seed, version, member):
    result = seed.client.get(f"/api/v1/member/reports/{version.id}/access", headers=_auth(member))
    assert result.status_code == 200, result.json().get("code")
    ticket = result.json()
    assert (ticket["report_version_id"], ticket["content_sha256"]) == (version.id, version.report_content_sha256)
    audit, = seed.world.modules["M09"].repository.read(
        lambda state: [row for row in state.audit_events if row.id == ticket["audit_access_id"]])
    assert audit.actor_id == seed.actor(member) and audit.result == "succeeded"
    return ticket, audit.eligibility


def test_two_members_without_model_subscription_read_same_body_but_no_signal(members, monkeypatch):
    seed, _ = members
    formal = publish_decision(seed.client, seed.world, decision_handoff(seed.client), MODEL_SIGNAL_SUBSCRIPTION)
    version = _version(seed, formal["id"])
    assert version.decision_scope["portfolio_kind"] == "model"
    publication, = seed.call("analyst", "GET", "/publications").body["items"]
    assert publication["recipient_count"] == 0 and publication["state"] == "published"
    assert not seed.service("M02", "subscriptions").sync
    for member in ("member-a", "member-b"):
        _denied(seed, version.id, member)
    authority = _install(seed, version, monkeypatch)
    for member, code in (("member-a", SERVICE_CODE), ("member-b", SYNTHETIC_MEMBER_SERVICE_CODE)):
        ticket, proof = _read(seed, version, member)
        assert proof.common_grant == authority.grant
        assert proof.feature_code == code and proof.service_codes == (MODEL_SIGNAL_SUBSCRIPTION,)
        assert proof.publication_id == publication["id"]
        assert proof.valid_until == authority.grant.valid_until
        assert seed.call(member, "GET", "/member/feed").body["items"] == []
    assert not seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    assert not seed.world.failures


def test_research_access_does_not_expand_the_original_delivery(members, monkeypatch):
    seed, _ = members
    version = _version(seed, publish_research(seed)["report_version_id"])
    _denied(seed, version.id, "member-b")
    first, = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    assert first["customer_id"] == seed.world.customer_for(seed.actor("member-a")) and first["accepted_at"]
    _install(seed, version, monkeypatch)
    channel = seed.service("M09", "channel_send")
    with patch.object(channel, "send", wraps=channel.send) as send:
        _read(seed, version, "member-b")
        seed.world.tick()
        _read(seed, version, "member-b")
        send.assert_not_called()
    assert seed.call("member-b", "GET", "/member/feed").body["items"] == []
    assert seed.call("delivery-operator", "GET", "/deliveries").body["items"] == [first]


def test_broken_version_link_blocks_signal_before_provider_send(tenant):
    (seed, _, _, _), _ = tenant
    store = seed.service("M09", "report_access")
    channel = seed.service("M09", "channel_send")
    with patch.object(store, "content_sha256", return_value="0" * 64), patch.object(
        channel, "send", wraps=channel.send,
    ) as send:
        report = publish_research(seed)
        assert report["stage"] == "published"
        _denied(seed, report["report_version_id"])
        send.assert_not_called()
        assert seed.call("member-a", "GET", "/member/feed").body["items"] == []
    # Read repair does not trigger a new dispatch.
    _read(seed, _version(seed, report["report_version_id"]), "member-a")
    blocked, = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    assert blocked["state"] == "suppressed" and not blocked["accepted_at"]
