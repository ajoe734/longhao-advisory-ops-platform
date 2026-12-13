"""UC-09 and UC-10 through public HTTP, M02's real owner data, and adapter fixtures."""
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.synthetic_seed import Seeder, iso, onboard_customer, seed_configuration
from longhao_platform.synthetic_world import existing_world
from modules.member_portfolio.ports import MemberDecisionReference, MemberSourceSnapshot
from modules.member_portfolio.service import ANALYSIS, EVENT, POLICY_SHA256, POLICY_VERSION, REPORTING
from modules.member_portfolio.synthetic import SYNTHETIC_MEMBER_SERVICE_CODE, SyntheticMemberEligibility
from modules.compliance.gate import (
    CUSTOMER_DISPLAY, DEDICATED_MEMBER_PORTFOLIO, SERVICE_ACTIVATION, VerifiedCompanyApproval,
)

ROOT = Path(__file__).resolve().parents[1]
BASE = "/member-portfolio-workspaces"
MEMBER = "member-a"
SUPERVISOR = "member-portfolio-supervisor"
ADVISOR = "member-portfolio-advisor"
OTHER_ADVISOR = "member-portfolio-advisor-2"
OTHER_TENANT = uuid4()


class TwoTenantAuthenticator(SyntheticAuthenticator):
    def authenticate(self, request):
        authorization = request.headers.get("authorization", "")
        if authorization.startswith("qa-other-tenant "):
            request = replace(request, headers={
                **request.headers, "authorization": authorization.removeprefix("qa-other-tenant "),
            })
            return replace(super().authenticate(request), tenant_id=OTHER_TENANT)
        return super().authenticate(request)


class ApprovedMemberPortfolioAuthority:
    """Explicit verified company approval for M02's positive UC-09/10 flows."""

    def __init__(self):
        self.rows = {}

    def current(self, tenant_id, capability):
        return self.rows.get(capability)

    def approve_member_portfolio(self):
        now = datetime.now(timezone.utc)
        self.rows[DEDICATED_MEMBER_PORTFOLIO] = VerifiedCompanyApproval(
            uuid4(), SYNTHETIC_TENANT_ID, DEDICATED_MEMBER_PORTFOLIO, 1,
            frozenset({CUSTOMER_DISPLAY, SERVICE_ACTIVATION}), "a" * 64,
            now - timedelta(hours=1), now + timedelta(hours=1),
        )


def approved_member_runtime(*, authenticator=None):
    authority = ApprovedMemberPortfolioAuthority()
    authority.approve_member_portfolio()
    return PlatformRuntime.bootstrap(
        PlatformConfig(environment="test"), authenticator=authenticator, company_approvals=authority,
    )


@pytest.fixture
def scenario(monkeypatch):
    monkeypatch.setattr(synthetic_seed, "SERVICE_CODE", SYNTHETIC_MEMBER_SERVICE_CODE)
    runtime = approved_member_runtime(authenticator=TwoTenantAuthenticator())
    with TestClient(create_app(runtime)) as client:
        health = client.get("/health/ready")
        assert health.status_code == 200 and health.json()["loaded_modules"] == 14
        s = Seeder(client, existing_world(runtime))
        config = seed_configuration(s)
        onboarding = onboard_customer(s, config, MEMBER, "合成親帶會員甲", "+886900000101")
        yield s, runtime, config, onboarding


@pytest.fixture(scope="module")
def validator():
    document = yaml.safe_load((ROOT / "api/openapi.yaml").read_text())
    return Draft202012Validator(document, format_checker=FormatChecker())


def validate(validator, schema, body):
    validator.evolve(schema={"$ref": f"#/components/schemas/{schema}"}).validate(body)


def auth(persona, other_tenant=False):
    marker = PERSONAS_BY_KEY[persona].authorization
    return {"Authorization": f"qa-other-tenant {marker}" if other_tenant else marker}


def workspace(entry):
    return f"{BASE}/{entry['contract_id']}"


def consent(s, route, etag, scopes=(ANALYSIS, REPORTING), **kwargs):
    return s.call(MEMBER, "POST", f"{route}/authorization", {
        "scopes": list(scopes), "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256,
    }, etag=etag, **kwargs)


def source_for(s, entry, **fields):
    now = datetime.now(timezone.utc)
    profile = s.call("cms-operator", "GET", f"/customers/{entry['customer_id']}").body
    base = MemberSourceSnapshot(
        id=uuid4(), tenant_id=UUID(s.world.tenant_id), customer_id=UUID(entry["customer_id"]),
        profile_version=profile["version"], agent_ref="synthetic-member-agent-01", source_ref="synthetic-holdings-17",
        source_kind="authorized_member_snapshot", observed_at=now - timedelta(minutes=5), received_at=now,
        valid_until=now + timedelta(days=1), evidence_sha256=sha256(b"synthetic holding source").hexdigest(),
        investment_condition_ref="synthetic-investment-context-01",
    )
    source = replace(base, **fields)
    s.service("M02", "member_portfolio_inputs").register_source(source)
    return source


def bind(s, route, etag, source, **kwargs):
    return s.call(SUPERVISOR, "POST", f"{route}/portfolio", {
        "source_snapshot_id": str(source.id), "advisor_id": s.actor(ADVISOR),
    }, etag=etag, **kwargs)


def get_binding(s, ref):
    port = s.service("M02", "member_portfolio_binding")
    return port.lookup_binding(UUID(s.world.tenant_id), UUID(ref))


def decision_for(s, binding, **fields):
    at = datetime.now(timezone.utc)
    row = MemberDecisionReference(
        id=uuid4(), tenant_id=binding.tenant_id, member_portfolio_ref=binding.member_portfolio_ref,
        customer_id=binding.customer_id, agent_ref=binding.agent_ref, authorization_id=binding.authorization_id,
        profile_version=binding.profile_version, source_snapshot_id=binding.source_snapshot_id, decision_at=at,
        research_kind="shared", report_version_id=uuid4(), publication_id=uuid4(), published_at=at,
        recipient_customer_id=binding.customer_id,
    )
    row = replace(row, **fields)
    s.service("M02", "member_portfolio_inputs").register_decision(row)
    return row


def test_member_binding_rechecks_owner_agent_authorization_profile_and_entitlement(scenario, validator):
    s, runtime, config, entry = scenario
    route = workspace(entry)
    other = onboard_customer(s, config, "member-b", "合成親帶會員乙", "+886900000102", stop_after="accepted")
    assert s.call("member-b", "GET", BASE).body["items"] == []
    s.call("member-b", "GET", workspace(other), expect=(404,))
    owned = s.call(MEMBER, "GET", BASE)
    validate(validator, "MemberPortfolioWorkspaceList", owned.body)
    assert [row["contract_id"] for row in owned.body["items"]] == [entry["contract_id"]]
    s.call("member-b", "GET", route, expect=(404,))
    s.call("platform-admin", "GET", route, expect=(403,))
    s.call("analyst", "GET", route, expect=(403,))
    assert s.client.get(f"/api/v1{route}", headers=auth(SUPERVISOR, other_tenant=True)).status_code == 404

    initial = s.call(MEMBER, "GET", route)
    assert initial.etag == '"1"' and initial.body["status"] == "authorization_required"
    validate(validator, "MemberPortfolioWorkspace", initial.body)
    source = source_for(s, entry)
    bind(s, route, initial.etag, source, expect=(409,))
    consent(s, route, initial.etag, scopes=(REPORTING,), expect=(422,))
    s.call("member-b", "POST", route + "/authorization", {
        "scopes": [ANALYSIS], "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256,
    }, etag=initial.etag, expect=(404,))

    authorized = consent(s, route, initial.etag, scopes=(ANALYSIS,))
    assert authorized.etag == '"2"'
    validate(validator, "MemberPortfolioCommandReceipt", authorized.body)
    for invalid in (
        source_for(s, entry, customer_id=uuid4()),
        source_for(s, entry, tenant_id=OTHER_TENANT),
        source_for(s, entry, source_kind="model_pool"),
    ):
        bind(s, route, authorized.etag, invalid, expect=(404,))
    stale = source_for(s, entry, valid_until=datetime.now(timezone.utc) - timedelta(seconds=1))
    bind(s, route, authorized.etag, stale, expect=(409,))
    wrong_profile = source_for(s, entry, profile_version=source.profile_version + 1)
    bind(s, route, authorized.etag, wrong_profile, expect=(409,))

    current = bind(s, route, authorized.etag, source)
    assert current.etag == '"3"'
    detail = s.call(ADVISOR, "GET", route)
    validate(validator, "MemberPortfolioWorkspace", detail.body)
    s.call(OTHER_ADVISOR, "GET", route, expect=(404,))
    assert detail.body["portfolio"]["agent_ref"] == source.agent_ref
    assert detail.body["portfolio"]["source_as_of"] == iso(source.observed_at)
    ref = detail.body["member_portfolio_ref"]
    port = s.service("M02", "member_portfolio_binding")
    binding = get_binding(s, ref)
    assert binding.customer_id == UUID(entry["customer_id"]) and binding.member_id == UUID(s.actor(MEMBER))
    assert binding.agent_ref == source.agent_ref and binding.profile_version == source.profile_version
    assert binding.entitlement_id == UUID(detail.body["entitlement_id"])
    assert binding.entitlement_version >= 1 and binding.entitlement_valid_until > binding.bound_at
    assert binding.authorization_id == UUID(detail.body["authorization"]["analysis_grant_id"])
    assert binding.authorization_record_id == UUID(detail.body["authorization"]["id"])
    assert port.lookup_binding(OTHER_TENANT, UUID(ref)) is None
    assert port.lookup_binding(binding.tenant_id, uuid4()) is None
    assert not hasattr(port, "execute")
    with pytest.raises(FrozenInstanceError):
        binding.agent_ref = "forged"

    profile = s.call("cms-operator", "GET", f"/customers/{entry['customer_id']}")
    s.call("cms-operator", "PATCH", f"/customers/{entry['customer_id']}", {"display_name": "合成新版 Profile"}, etag=profile.etag)
    assert get_binding(s, ref) is None
    assert s.call(MEMBER, "GET", route).body["status"] == "authorization_required"
    renewed = consent(s, route, current.etag)
    bind(s, route, renewed.etag, source, expect=(409,))
    refreshed = bind(s, route, renewed.etag, source_for(s, entry, observed_at=datetime.now(timezone.utc)))
    updated = get_binding(s, ref)
    assert updated.profile_version > binding.profile_version and updated.authorization_id != binding.authorization_id
    history = s.call(MEMBER, "GET", route).body["source_history"]
    assert [row["source_snapshot_id"] for row in history] == [str(source.id), str(updated.source_snapshot_id)]

    revoked = consent(s, route, refreshed.etag, scopes=())
    assert get_binding(s, ref) is None
    assert s.call(MEMBER, "GET", route).body["authorization_history"][-1]["scopes"] == []
    s.call(ADVISOR, "GET", route, expect=(404,))
    assert s.call(SUPERVISOR, "GET", route).body["portfolio"] is None
    consent(s, route, refreshed.etag, expect=(412,))
    assert revoked.etag != refreshed.etag
    events = [event for event in runtime.store.outbox() if event.event_type == EVENT]
    assert [event.payload["change"] for event in events] == ["authorization", "portfolio", "authorization", "portfolio", "authorization"]
    assert all(set(event.payload) == {"contract_id", "change"} for event in events)
    assert all(event.classification == "customer_confidential" for event in events)


def test_private_decisions_and_member_execution_evidence_are_distinct(scenario, validator):
    s, runtime, _, entry = scenario
    route = workspace(entry)
    initial = s.call(MEMBER, "GET", route)
    authorized = consent(s, route, initial.etag, scopes=(ANALYSIS,))
    bound = bind(s, route, authorized.etag, source_for(s, entry))
    ref = s.call(MEMBER, "GET", route).body["member_portfolio_ref"]
    binding = get_binding(s, ref)
    shared = decision_for(s, binding)
    supplement = decision_for(s, binding, research_kind="supplemental")
    unpublished = decision_for(s, binding, publication_id=None, recipient_customer_id=None, published_at=None)
    wrong_recipient = decision_for(s, binding, recipient_customer_id=uuid4())
    forged_profile = decision_for(s, binding, profile_version=binding.profile_version + 1)
    wrong_agent = decision_for(s, binding, agent_ref="synthetic-model-agent")
    wrong_source = decision_for(s, binding, source_snapshot_id=uuid4())
    wrong_tenant = decision_for(s, binding, tenant_id=OTHER_TENANT)

    detail = s.call(MEMBER, "GET", route)
    validate(validator, "MemberPortfolioWorkspace", detail.body)
    shown = {row["decision_id"]: row for row in detail.body["decisions"]}
    assert set(shown) == {str(shared.id), str(supplement.id)}
    assert {row["research_kind"] for row in shown.values()} == {"shared", "supplemental"}
    assert all(row["adoption_status"] == "unknown" and row["execution_status"] == "unknown" for row in shown.values())
    advisor_view = s.call(ADVISOR, "GET", route).body
    assert str(unpublished.id) in {row["decision_id"] for row in advisor_view["decisions"]}
    assert str(wrong_recipient.id) not in str(advisor_view)

    report_path = f"{route}/decisions/{shared.id}/adoption-reports"
    s.call(MEMBER, "POST", report_path, {"adoption": "adopted"}, etag=bound.etag, expect=(409,))
    reporting = consent(s, route, bound.etag)
    still_bound = get_binding(s, ref)
    assert still_bound.authorization_id == binding.authorization_id
    assert still_bound.authorization_version == binding.authorization_version + 1
    for row in (unpublished, wrong_recipient, forged_profile, wrong_agent, wrong_source, wrong_tenant):
        s.call(MEMBER, "POST", f"{route}/decisions/{row.id}/adoption-reports", {
            "adoption": "adopted",
        }, etag=reporting.etag, expect=(404,))
    s.call(ADVISOR, "POST", report_path, {"adoption": "adopted"}, etag=reporting.etag, expect=(403,))
    s.call("member-b", "POST", report_path, {"adoption": "adopted"}, etag=reporting.etag, expect=(404,))
    s.call(MEMBER, "POST", report_path, {"adoption": "adopted", "model_fill_id": str(uuid4())}, etag=reporting.etag, expect=(422,))

    adopted = s.call(MEMBER, "POST", report_path, {"adoption": "adopted"}, etag=reporting.etag)
    validate(validator, "MemberPortfolioCommandReceipt", adopted.body)
    record = s.call(MEMBER, "GET", route).body
    assert record["adoption_reports"][0]["execution_evidence"] is None
    assert next(row for row in record["decisions"] if row["decision_id"] == str(shared.id))["execution_status"] == "unknown"

    second = f"{route}/decisions/{supplement.id}/adoption-reports"
    s.call(MEMBER, "POST", second, {"adoption": "not_adopted", "executed_at": iso(datetime.now(timezone.utc))}, etag=adopted.etag, expect=(422,))
    declined = s.call(MEMBER, "POST", second, {"adoption": "not_adopted"}, etag=adopted.etag)
    s.call(MEMBER, "POST", report_path, {"adoption": "adopted", "executed_at": iso(shared.published_at - timedelta(seconds=1))}, etag=declined.etag, expect=(422,))
    body = {"adoption": "adopted", "executed_at": iso(datetime.now(timezone.utc))}
    key = {"Idempotency-Key": "member-self-report-001"}
    evidence = s.call(MEMBER, "POST", report_path, body, etag=declined.etag, headers=key)
    replay = s.client.post("/api/v1" + report_path, json=body, headers={**auth(MEMBER), **key, "If-Match": declined.etag})
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == evidence.body
    s.call(MEMBER, "POST", report_path, body, etag=declined.etag, expect=(412,))

    completed = s.call(MEMBER, "GET", route).body
    assert len(completed["adoption_reports"]) == 3
    assert completed["adoption_reports"][-1]["execution_evidence"]["source"] == "member_self_report"
    assert completed["adoption_reports"][-1]["member_id"] == s.actor(MEMBER)
    assert {row["adoption_status"] for row in completed["decisions"]} == {"adopted", "not_adopted"}
    execution = {row["decision_id"]: row["execution_status"] for row in completed["decisions"]}
    assert execution == {str(shared.id): "member_reported", str(supplement.id): "unknown"}
    assert completed["adoption_reports"][-1]["report_version_id"] == str(shared.report_version_id)

    no_reporting = consent(s, route, evidence.etag, scopes=(ANALYSIS,))
    assert get_binding(s, ref) is not None
    s.call(MEMBER, "POST", report_path, body, etag=no_reporting.etag, expect=(409,))

    entitlement = next(row for row in s.call("contract-operator", "GET", f"/customers/{entry['customer_id']}/entitlements").body["items"]
                       if row["id"] == completed["entitlement_id"])
    proof = s.asset("synthetic suspension approval").asset_id
    s.call("contract-supervisor", "POST", f"/entitlements/{entitlement['id']}/suspension", {
        "reason_code": "synthetic_check", "evidence_ref": proof,
    }, etag=f'"{entitlement["version"]}"')
    assert get_binding(s, ref) is None
    assert s.call(MEMBER, "GET", BASE).body["items"] == []
    s.call(MEMBER, "GET", route, expect=(404,))
    assert s.call(SUPERVISOR, "GET", route).body["status"] == "service_inactive"
    s.call(MEMBER, "POST", report_path, body, etag=no_reporting.etag, expect=(404,))
    assert any(row.action == "report_member_portfolio_adoption" and row.classification == "personal" for row in runtime.store.audits())


@pytest.mark.parametrize("personal_service", [False, True])
def test_standard_or_unpaid_contract_cannot_open_portfolio(monkeypatch, personal_service):
    if personal_service:
        monkeypatch.setattr(synthetic_seed, "SERVICE_CODE", SYNTHETIC_MEMBER_SERVICE_CODE)
    runtime = approved_member_runtime()
    with TestClient(create_app(runtime)) as client:
        s = Seeder(client, existing_world(runtime))
        entry = onboard_customer(
            s, seed_configuration(s), MEMBER, "合成會員甲", "+886900000101",
            stop_after="accepted" if personal_service else None,
        )
        route = workspace(entry)
        if not personal_service:
            assert s.call(MEMBER, "GET", f"/contracts/{entry['contract_id']}").body["state"] == "effective"
            assert s.call(MEMBER, "GET", BASE).body["items"] == []
            s.call(MEMBER, "GET", route, expect=(404,))
            return
        assert s.call(MEMBER, "GET", BASE).body["items"] == []
        s.call(MEMBER, "GET", route, expect=(404,))


def test_owner_can_discover_and_withdraw_without_service_reads(scenario, validator, monkeypatch):
    s, runtime, _, entry = scenario
    route = workspace(entry)
    workspace_view = s.call(MEMBER, "GET", route)
    granted = consent(s, route, workspace_view.etag)
    before = s.call(MEMBER, "GET", route).body
    entitlement = before["entitlement_id"]
    proof = s.asset("synthetic withdrawal after suspension").asset_id
    row = next(row for row in s.call("contract-operator", "GET", f"/customers/{entry['customer_id']}/entitlements").body["items"]
               if row["id"] == entitlement)
    s.call("contract-supervisor", "POST", f"/entitlements/{entitlement}/suspension", {
        "reason_code": "synthetic_withdrawal_check", "evidence_ref": proof,
    }, etag=f'"{row["version"]}"')
    assert s.call(MEMBER, "GET", BASE).body["items"] == []
    s.call(MEMBER, "GET", route, expect=(404,))
    assert s.call(SUPERVISOR, "GET", route).body["status"] == "service_inactive"

    # Only the M02 ownership port and Member authorization state may be used.
    def unavailable(*_args):
        pytest.fail("withdrawal must not use service eligibility or Profile reads")

    monkeypatch.setattr(SyntheticMemberEligibility, "contracts", unavailable)
    monkeypatch.setattr(SyntheticMemberEligibility, "contract", unavailable)
    monkeypatch.setattr(SyntheticMemberEligibility, "profile_version", unavailable)
    withdrawal_url = BASE + "/withdrawable-authorizations"
    projected = s.call(MEMBER, "GET", withdrawal_url).body
    validate(validator, "MemberWithdrawableAuthorizations", projected)
    assert set(projected) == {"items", "next_cursor", "policy_version", "policy_sha256"}
    assert projected["items"] == [{
        "contract_id": entry["contract_id"], "version": granted.body["version"],
        "authorization_version": before["authorization"]["version"], "scopes": [REPORTING, ANALYSIS],
    }]
    assert s.call("member-b", "GET", withdrawal_url).body["items"] == []
    s.call(ADVISOR, "GET", withdrawal_url, expect=(403,))
    s.call(SUPERVISOR, "GET", withdrawal_url, expect=(403,))
    s.call(MEMBER, "GET", withdrawal_url, headers=auth(MEMBER, other_tenant=True), expect=(404,))
    s.call(MEMBER, "GET", withdrawal_url + "?limit=0", expect=(422,))

    selected = projected["items"][0]
    command = {"scopes": [], "policy_version": projected["policy_version"], "policy_sha256": projected["policy_sha256"]}
    etag = f'"{selected["version"]}"'
    s.call("member-b", "POST", route + "/authorization", command, etag=etag, expect=(404,))
    # Even a different verified identity mapped to the same customer cannot change this grant.
    s.world.link_customer(s.actor("member-b"), entry["customer_id"])
    assert s.call("member-b", "GET", withdrawal_url).body["items"] == []
    s.call("member-b", "POST", route + "/authorization", command, etag=etag, expect=(404,))
    s.call(MEMBER, "POST", route + "/authorization", command, etag=etag,
           headers=auth(MEMBER, other_tenant=True), expect=(404,))
    s.call(MEMBER, "POST", route + "/authorization", command,
           etag=f'"{selected["version"] - 1}"', expect=(412,))

    replay_key = {"Idempotency-Key": "withdrawal-owner-check-001"}
    result = s.call(MEMBER, "POST", route + "/authorization", command, etag=etag, headers=replay_key)
    replay = s.call(MEMBER, "POST", route + "/authorization", command, etag=etag, headers=replay_key)
    assert replay.body == result.body and result.body["version"] == selected["version"] + 1
    assert s.call(MEMBER, "GET", withdrawal_url).body["items"] == []
    assert any(row.action == "set_member_portfolio_authorization" and row.classification == "personal"
               for row in runtime.store.audits())
