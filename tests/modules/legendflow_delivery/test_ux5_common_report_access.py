"""BUS-20-02 through mounted HTTP handlers and the synthetic signature/dispatch workers."""
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from unittest.mock import patch
from uuid import uuid4

import pytest

from longhao_platform import synthetic_seed
from longhao_platform.synthetic_seed import SERVICE_CODE, publish_research
from longhao_platform.types import utc_now
from modules.compliance.gate import CAPABILITIES, CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION, SERVICE_ACTIVATION
from modules.decision.source_authority import EventKey, SourceCondition
from modules.legendflow_delivery.domain import wire_time
from modules.legendflow_delivery.ports import CommonReportGrant
from modules.member_portfolio.synthetic import SYNTHETIC_MEMBER_SERVICE_CODE
from modules.report_signature.domain import canonical_hash
from qa import test_ux_v4_member_portfolio as private
from qa.test_ux_v4_decision import CASES, action, identity, post_event
from qa.test_ux_v4_research import decision_handoff, publish_decision
from qa.test_ux_v4_uat import bind_dedicated, tenant
from tests.e2e.ux4_uat.test_bound_receipts import bound_event
from tests.modules.legendflow_delivery.test_ux5_report_eligibility import _auth, _denied, published


class SyntheticCommonAuthority:
    """Fixture for the missing M07 projection, never a replacement eligibility resolver."""

    def __init__(self, world, version):
        self.key = world.tenant_id, version.id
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
        return self.grant if (tenant_id, report_version_id) == self.key else None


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
    seed, company = members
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
        assert ticket["expires_at"] == wire_time(proof.valid_until)
        assert seed.call(member, "GET", "/member/feed").body["items"] == []
    assert not seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    assert not seed.world.failures

    # Same URL and permission, different live company and Decision source responses.
    with patch.object(company, "unavailable", True):
        _denied(seed, version.id, "member-b")
        _read(seed, version, "member-a")
    _read(seed, version, "member-b")
    inbox = seed.service("M05", "delivery_decisions")
    source = inbox.intake.source_authority
    case = inbox.repository.read(lambda rows: rows.cases[version.decision_scope["decision_case_id"]])
    key = EventKey(seed.world.tenant_id, **case.source.reference(), event_id=case.event["event_id"],
                   event_version=case.event["event_version"])
    with patch.dict(source.conditions, {key: SourceCondition(key, "withdrawn", 2, utc_now())}):
        _denied(seed, version.id)
    with patch.object(source, "condition", side_effect=TimeoutError):
        _denied(seed, version.id)
    with patch.object(authority, "current", return_value=None):
        _denied(seed, version.id)
    with patch.object(authority, "current", side_effect=TimeoutError):
        _denied(seed, version.id)
    _, proof = _read(seed, version, "member-a")
    seed.call("contract-supervisor", "POST", f"/entitlements/{proof.entitlement.entitlement_id}/suspension", {
        "reason_code": "synthetic_check", "evidence_ref": seed.asset("synthetic hold").asset_id,
    }, etag=f'"{proof.entitlement_version}"')
    _denied(seed, version.id)
    _read(seed, version, "member-b")
    _withdraw(seed, publication["id"], version, "member-b")


def _withdraw(seed, publication_id, version, actor):
    path = f"/publications/{publication_id}"
    original = seed.call("analyst", "GET", path)
    body = {
        "reason_code": "synthetic_withdrawal", "evidence_asset_id": seed.asset("review decision").asset_id,
        "notify_recipients": False, "notice_template_version": "synthetic-v1",
    }
    headers = {**_auth("compliance-supervisor"), "If-Match": original.etag, "Idempotency-Key": str(uuid4())}
    with patch.object(seed.world, "tick"):
        first, replay = [seed.client.post(f"/api/v1{path}/withdrawal", json=body, headers=headers) for _ in range(2)]
        assert first.status_code == replay.status_code == 200
        assert first.json() == replay.json() and replay.headers["Idempotency-Replayed"] == "true"
        assert first.json()["state"] == "withdrawn"
        _denied(seed, version.id, actor)
    seed.world.tick()
    _denied(seed, version.id, actor)
    events = seed.world.modules["M08"].repository.read(lambda state: [
        event for event in state.outbox.values()
        if event.event_type == "publication.withdrawn" and event.aggregate_id == publication_id])
    assert len(events) == 1 and _version(seed, version.id) == version


def test_research_access_does_not_expand_the_original_delivery(members, monkeypatch):
    seed, _ = members
    version = _version(seed, publish_research(seed)["report_version_id"])
    _denied(seed, version.id, "member-b")
    first, = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    assert first["customer_id"] == seed.world.customer_for(seed.actor("member-a")) and first["accepted_at"]
    _install(seed, version, monkeypatch)
    channel = seed.service("M09", "channel_send")
    with patch.object(channel, "send", wraps=channel.send) as send:
        before, _ = _read(seed, version, "member-b")
        store = seed.service("M09", "report_access")
        with patch.object(store, "content_sha256", return_value="0" * 64):
            _denied(seed, version.id, "member-b")
        seed.world.tick()
        after, _ = _read(seed, version, "member-b")
        assert before["audit_access_id"] != after["audit_access_id"]
        assert before["content_sha256"] == after["content_sha256"]
        send.assert_not_called()
    assert seed.call("member-b", "GET", "/member/feed").body["items"] == []
    assert seed.call("delivery-operator", "GET", "/deliveries").body["items"] == [first]


@pytest.mark.parametrize("stage", ["queue", "send"])
def test_broken_version_link_blocks_signal_before_provider_send(tenant, stage):
    (seed, _, _, _), _ = tenant
    store = seed.service("M09", "report_access")
    channel = seed.service("M09", "channel_send")
    original = store.content_sha256
    checks = []

    def digest(tenant_id, version_id):
        checks.append(version_id)
        if stage == "send" and len(checks) == 1:
            return original(tenant_id, version_id)
        return "0" * 64

    with patch.object(store, "content_sha256", side_effect=digest), patch.object(
        channel, "send", wraps=channel.send,
    ) as send:
        report = publish_research(seed)
        assert report["stage"] == "published"
        assert checks == [report["report_version_id"]] * (1 if stage == "queue" else 2)
        _denied(seed, report["report_version_id"])
        send.assert_not_called()
        assert seed.call("member-a", "GET", "/member/feed").body["items"] == []
    # Read repair does not trigger a new dispatch.
    _read(seed, _version(seed, report["report_version_id"]), "member-a")
    blocked, = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    assert blocked["state"] == "suppressed" and not blocked["accepted_at"]
    assert blocked["last_error_code"] == "report_not_readable"


@pytest.mark.parametrize("change", [
    {"tenant_id": str(uuid4())}, {"report_version_id": str(uuid4())}, {"signature_id": str(uuid4())},
    {"source_candidate_id": str(uuid4())}, {"bundle_manifest_sha256": "0" * 64},
    {"content_sha256": "0" * 64}, {"policy_sha256": "0" * 64}, {"source_ref_sha256": "0" * 64},
    {"evidence_sha256": ()}, {"classification": "unknown"}, {"classification": "private_holdings"},
    {"audience": "model"}, {"source_distribution_allowed": False}, {"source_distribution_allowed": 1},
    {"valid_from": utc_now() + timedelta(days=1)}, {"valid_until": utc_now() - timedelta(days=1)},
])
def test_inconsistent_grant_blocks_even_the_original_recipient(published, monkeypatch, change):
    seed, report = published
    version = _version(seed, report["report_version_id"])
    authority = _install(seed, version, monkeypatch)
    authority.grant = replace(authority.grant, **change)
    _denied(seed, version.id)


@pytest.mark.parametrize("fault", ["private_body", "private_evidence", "unknown", "changed_evidence",
                                    "no_source", "no_bundle", "altered_policy"])
def test_return_for_reclassification_or_original_authority_repair(published, monkeypatch, fault):
    seed, report = published
    world = seed.world
    version = _version(seed, report["report_version_id"])
    _install(seed, version, monkeypatch)
    with monkeypatch.context() as provider:
        if fault == "no_source":
            repo = world.modules["M05"].repository
            snapshot = replace(repo.snapshot(), candidates={})
            provider.setattr(repo, "read", lambda read: read(snapshot))
        elif fault in {"no_bundle", "altered_policy"}:
            bundles = seed.service("M08", "report_bundles")
            verify = bundles.verify

            def inconsistent(*args):
                bundle = verify(*args)
                if fault == "no_bundle":
                    return replace(bundle, consistent=False)
                return replace(bundle, audience=replace(bundle.audience, policy_sha256="0" * 64))

            provider.setattr(bundles, "verify", inconsistent)
        else:
            key = version.evidence_snapshot_asset_ids[0] if "evidence" in fault else version.report_asset_id
            asset = world.assets[key]
            if fault == "changed_evidence":
                content = "different synthetic evidence"
                asset = replace(asset, content=content, sha256=sha256(content.encode()).hexdigest())
            elif fault == "unknown":
                asset = replace(asset, classification="unclassified")
            else:
                asset = replace(asset, classification="customer_confidential",
                                customer_id=world.customer_for(seed.actor("member-a")))
            provider.setitem(world.assets, key, asset)
        _denied(seed, version.id)
    _read(seed, version, "member-a")


def test_private_portfolio_and_supplement_only_for_current_owner(tenant, monkeypatch):
    (seed, company, _, _), _ = tenant
    for capability in CAPABILITIES:
        company.approve(capability, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
    route, binding, event = bound_event(seed, monkeypatch)
    seed.call("member-a", "GET", route, expect=(404,))
    accepted = post_event(seed.client, event)
    assert accepted.status_code == 202
    case = seed.client.get(f"{CASES}/{accepted.json()['decision_case_id']}", headers=identity())
    received = action(seed.client, action(seed.client, case, "take"), "supplement")
    assigned = action(seed.client, received, "assign_research", actor="research-supervisor",
                      analyst_id=seed.actor("analyst"))
    assert assigned.status_code == 200
    formal = publish_decision(seed.client, seed.world, assigned.json(), SYNTHETIC_MEMBER_SERVICE_CODE)
    version = _version(seed, formal["id"])
    assert version.decision_scope["portfolio_kind"] == "member"
    _install(seed, version, monkeypatch)  # A contradictory common claim cannot overrule a private scope.
    _denied(seed, version.id)
    _, proof = _read(seed, version, "member-b")
    assert proof.common_grant is None and proof.owner_customer_id == str(binding.customer_id)
    assert seed.call("member-a", "GET", "/member/feed").body["items"] == []
    feed, = seed.call("member-b", "GET", "/member/feed").body["items"]
    assert feed["report_version_ids"] == [version.id]
    current = seed.call("member-b", "GET", route)
    with monkeypatch.context() as owner:
        owner.setattr(private, "MEMBER", "member-b")
        private.consent(seed, route, current.etag, scopes=())
    _denied(seed, version.id, "member-b")
    assert seed.call("member-b", "GET", "/member/feed").body["items"] == []
    assert _version(seed, version.id) == version


def test_correction_keeps_exact_history_and_requires_its_own_grant(members, monkeypatch):
    seed, _ = members
    original = publish_research(seed)
    version = _version(seed, original["report_version_id"])
    _install(seed, version, monkeypatch)
    _read(seed, version, "member-b")

    # A new external source ID on the same instrument. Both versions go
    # through real M07 reviews, signature callbacks and publication workers.
    make_ref = synthetic_seed._pantheon_ref

    def revised_ref(external_id, *args, **kwargs):
        return make_ref(f"{external_id}-revision", *args, **kwargs)

    with patch.object(synthetic_seed, "_pantheon_ref", revised_ref):
        replacement = publish_research(seed, title="合成更正研究")
    new_version = _version(seed, replacement["report_version_id"])
    assert new_version.id != version.id and new_version.signature_id != version.signature_id
    assert new_version.report_content_sha256 != version.report_content_sha256
    _denied(seed, new_version.id, "member-b")
    path = f"/publications/{original['publication_id']}"
    current = seed.call("analyst", "GET", path)
    body = {
        "replacement_publication_id": replacement["publication_id"],
        "replacement_report_version_id": new_version.id, "reason_code": "synthetic_correction",
    }
    with patch.object(seed.world, "tick"):
        linked = seed.call("analyst-reviewer", "POST", path + "/correction-links", body, etag=current.etag)
        assert linked.body["state"] == "corrected"
        _denied(seed, version.id, "member-b")
    seed.world.tick()
    _install(seed, new_version, monkeypatch)
    _read(seed, new_version, "member-b")
    _denied(seed, version.id)
    _denied(seed, version.id, "member-b")
    assert _version(seed, version.id) == version
    feed = seed.call("member-a", "GET", "/member/feed").body["items"]
    history, = [row for row in feed if row["publication_id"] == original["publication_id"]]
    assert history["report_version_ids"] == [version.id] and history["state"] == "corrected"
    assert history["correction_publication_id"] == replacement["publication_id"]
    assert seed.call("member-b", "GET", "/member/feed").body["items"] == []
