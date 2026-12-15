"""UX5-MEMBER-DEV backend authority regression.

The admin screen fix in ``apps/admin/src/features/member_portfolio/MemberPortfolioScreen.tsx``
(UX5-MEMBER-DEV) only resolves an "unknown result" banner -- after a lost
response for ``WorkspaceDetail``'s generic mutation, or for the self-service
withdrawal entry (``WithdrawalPanel``, same ``/authorization`` command with
empty scopes) -- by resending the exact same command (same Idempotency-Key,
same If-Match, same body) and reading its receipt: a replayed idempotent
success, or a definitive conflict. There is no GET-based inference anywhere
in that screen; a plain reread (or a bare click) never resolves it, because
the workspace's shared aggregate version -- and even a sub-resource's own
version/count/value -- can be advanced by a completely unrelated, concurrent
command with no relation to the pending one at all.

This file exercises the real HTTP contract that guarantee depends on
(``apps/api/src/modules/member_portfolio/{service,http}.py`` through
``longhao_platform``'s shared command bus and FastAPI app), the way
``qa/test_ux_v4_member_portfolio.py`` already does for the rest of UC-09/UC-10:
  * resubmitting the exact same command (same Idempotency-Key, same If-Match,
    same body) after a "lost" response replays the prior result exactly once
    -- no duplicate event, no duplicate version bump;
  * a stale If-Match (the aggregate moved on while the response was lost) is
    rejected with 412 and never silently reapplied;
  * a different identity cannot replay or inherit another principal's pending
    command merely by reusing the same Idempotency-Key string;
  * withdrawing authorization restricts further use (binding, adoption
    reporting) while the authorization and adoption history required for
    legal retention stay visible, unchanged, on the same workspace.

Design reference (``docs/ux-v5/text/UC_09.txt``, ``S09_1.txt``, ``S09_2.txt`` at
``440793a2bfeb10e4de378e16ebeac3c19ca7b7a2``, task packet at
``836e09a0a73a1905e7514714733ab2ebaa9c1b68``): UC-09-C "待回執時主動作切成查原建立，
結果未知不重建" and S09.2's "建立結果未知｜允許／恢復：查原請求；確定不存在且條件
有效才安全重試" -- recovery is a query against the original request, not a second
attempt made on faith.
"""
from __future__ import annotations

import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]
for entry in (ROOT / "apps" / "api" / "src", ROOT):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from longhao_platform import synthetic_seed  # noqa: E402
from longhao_platform.app import PlatformRuntime  # noqa: E402
from longhao_platform.contracts import PlatformConfig  # noqa: E402
from longhao_platform.http import create_app  # noqa: E402
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID  # noqa: E402
from longhao_platform.synthetic_seed import Seeder, onboard_customer, seed_configuration  # noqa: E402
from longhao_platform.synthetic_world import existing_world  # noqa: E402
from modules.compliance.gate import (  # noqa: E402
    CUSTOMER_DISPLAY, DEDICATED_MEMBER_PORTFOLIO, SERVICE_ACTIVATION, VerifiedCompanyApproval,
)
from modules.member_portfolio.ports import MemberDecisionReference, MemberSourceSnapshot  # noqa: E402
from modules.member_portfolio.service import ANALYSIS, EVENT, POLICY_SHA256, POLICY_VERSION, REPORTING  # noqa: E402
from modules.member_portfolio.synthetic import SYNTHETIC_MEMBER_SERVICE_CODE  # noqa: E402

BASE = "/member-portfolio-workspaces"
MEMBER = "member-a"
OTHER_MEMBER = "member-b"
SUPERVISOR = "member-portfolio-supervisor"
ADVISOR = "member-portfolio-advisor"


class ApprovedMemberPortfolioAuthority:
    """Verified company approval for M02, mirrored from qa/test_ux_v4_member_portfolio.py
    so this file drives the same real gate the official screen's backend is subject to."""

    def __init__(self) -> None:
        self.rows: dict[str, VerifiedCompanyApproval] = {}

    def current(self, tenant_id, capability):
        return self.rows.get(capability)

    def approve_member_portfolio(self) -> None:
        now = datetime.now(timezone.utc)
        self.rows[DEDICATED_MEMBER_PORTFOLIO] = VerifiedCompanyApproval(
            uuid4(), SYNTHETIC_TENANT_ID, DEDICATED_MEMBER_PORTFOLIO, 1,
            frozenset({CUSTOMER_DISPLAY, SERVICE_ACTIVATION}), "a" * 64,
            now - timedelta(hours=1), now + timedelta(hours=1),
        )


@pytest.fixture
def scenario(monkeypatch):
    monkeypatch.setattr(synthetic_seed, "SERVICE_CODE", SYNTHETIC_MEMBER_SERVICE_CODE)
    authority = ApprovedMemberPortfolioAuthority()
    authority.approve_member_portfolio()
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), company_approvals=authority)
    with TestClient(create_app(runtime)) as client:
        health = client.get("/health/ready")
        assert health.status_code == 200
        s = Seeder(client, existing_world(runtime))
        config = seed_configuration(s)
        onboarded = onboard_customer(s, config, MEMBER, "合成親帶會員甲", "+886900000201")
        yield s, runtime, onboarded


def workspace(entry: dict) -> str:
    return f"{BASE}/{entry['contract_id']}"


def auth_header(persona: str) -> str:
    return PERSONAS_BY_KEY[persona].authorization


def consent(s: Seeder, route: str, etag: str, scopes=(ANALYSIS,), **kwargs):
    return s.call(MEMBER, "POST", f"{route}/authorization", {
        "scopes": list(scopes), "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256,
    }, etag=etag, **kwargs)


def source_for(s: Seeder, entry: dict, **fields):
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


def bind(s: Seeder, route: str, etag: str, source: MemberSourceSnapshot, **kwargs):
    return s.call(SUPERVISOR, "POST", f"{route}/portfolio", {
        "source_snapshot_id": str(source.id), "advisor_id": s.actor(ADVISOR),
    }, etag=etag, **kwargs)


def decision_for(s: Seeder, binding, **fields):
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


def member_events(runtime) -> list:
    return [event for event in runtime.store.outbox() if event.event_type == EVENT]


def test_resend_with_the_same_idempotency_key_replays_the_workspace_detail_mutation_exactly_once(scenario):
    """WorkspaceDetail's "重送原請求": the generic mutation path (e.g. granting or
    changing scope through the drawer) that follows an "unknown" result must be
    safe to resend -- exactly the guarantee the frontend fix relies on instead of
    ever treating a bare reread as proof of the original command's outcome."""
    s, runtime, entry = scenario
    route = workspace(entry)
    initial = s.call(MEMBER, "GET", route)
    key = {"Idempotency-Key": "workspace-detail-lost-001"}

    first = consent(s, route, initial.etag, scopes=(ANALYSIS,), headers=key)
    # The response for this exact command was "lost"; WorkspaceDetail resends the
    # identical Mutation (same path/body/version/key) it still holds.
    replay = consent(s, route, initial.etag, scopes=(ANALYSIS,), headers=key)
    assert replay.body == first.body
    assert first.body["version"] == 2
    assert len(member_events(runtime)) == 1, "a resent lost response must not emit a second event"


def test_resend_with_the_same_idempotency_key_replays_the_withdrawal_exactly_once(scenario):
    """The self-service withdrawal entry (WithdrawalPanel) posts to the very same
    /authorization command with empty scopes; its "unknown result" recovery
    depends on the identical idempotent-replay guarantee."""
    s, runtime, entry = scenario
    route = workspace(entry)
    granted = consent(s, route, s.call(MEMBER, "GET", route).etag, scopes=(ANALYSIS, REPORTING))
    key = {"Idempotency-Key": "withdrawal-lost-001"}
    withdrawal_body = {"scopes": [], "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256}

    first = s.call(MEMBER, "POST", f"{route}/authorization", withdrawal_body, etag=granted.etag, headers=key)
    assert first.body["version"] == 3
    replayed = s.client.post(
        f"/api/v1{route}/authorization", json=withdrawal_body,
        headers={"Authorization": auth_header(MEMBER), "If-Match": granted.etag, **key},
    )
    assert replayed.headers["Idempotency-Replayed"] == "true"
    assert replayed.json() == first.body
    history = s.call(MEMBER, "GET", route).body["authorization_history"]
    assert [set(row["scopes"]) for row in history] == [{ANALYSIS, REPORTING}, set()]
    # No matter how many times the lost response is resent, exactly one withdrawal
    # authorization record and one domain event exist for it -- never a duplicate command.
    assert sum(1 for row in history if not row["scopes"]) == 1
    assert len(member_events(runtime)) == 2


def test_a_stale_version_after_a_lost_response_is_rejected_and_never_silently_reapplied(scenario):
    """412 must not be treated as "safe to resend with the old command": the UI
    clears the pending retry instead of resubmitting a stale version, and any
    further attempt against the now-current state must be judged independently."""
    s, runtime, entry = scenario
    route = workspace(entry)
    stale_etag = s.call(MEMBER, "GET", route).etag
    key = {"Idempotency-Key": "stale-after-lost-response-001"}

    # The response for this grant is "lost" in transit, but it did commit.
    first = consent(s, route, stale_etag, scopes=(ANALYSIS,), headers=key)
    assert first.body["version"] == 2

    # A client still holding the pre-command version attempts the *stale*
    # precondition under a different Idempotency-Key (as if it had forgotten the
    # original one and resent blind): this must 412, not silently apply using the
    # outdated version, and must not fabricate a second grant.
    rejected = s.client.post(
        f"/api/v1{route}/authorization",
        json={"scopes": [ANALYSIS], "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256},
        headers={"Authorization": auth_header(MEMBER), "If-Match": stale_etag, "Idempotency-Key": "stale-after-lost-response-002"},
    )
    assert rejected.status_code == 412
    after = s.call(MEMBER, "GET", route).body
    assert after["version"] == 2, "the rejected stale attempt must not have advanced the aggregate again"
    assert len(member_events(runtime)) == 1


def test_a_different_identity_cannot_replay_or_inherit_another_members_pending_command(scenario):
    """Identity switch must not reuse the previous authorization or command, even
    when the exact same Idempotency-Key string is reused by a different principal."""
    s, runtime, entry = scenario
    route = workspace(entry)
    initial = s.call(MEMBER, "GET", route)
    shared_key = {"Idempotency-Key": "shared-literal-key-across-identities-001"}

    member_a_result = consent(s, route, initial.etag, scopes=(ANALYSIS,), headers=shared_key)
    assert member_a_result.body["version"] == 2

    # member-b reuses the identical Idempotency-Key string against member-a's own
    # contract. The receipt is keyed by (tenant, actor, command, key), so this must
    # be judged fresh under member-b's own authorization, not replayed as
    # member-a's result -- and member-b does not own this contract, so it is denied.
    other_attempt = s.client.post(
        f"/api/v1{route}/authorization", json={"scopes": [ANALYSIS], "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256},
        headers={"Authorization": auth_header(OTHER_MEMBER), "If-Match": initial.etag, **shared_key},
    )
    assert other_attempt.status_code == 404
    assert other_attempt.json()["code"] == "MEMBER_WORKSPACE_NOT_FOUND"
    unchanged = s.call(MEMBER, "GET", route).body
    assert unchanged["version"] == 2 and unchanged["authorization"]["scopes"] == [ANALYSIS]


def test_withdrawal_restricts_future_use_while_authorization_and_adoption_history_stay_visible(scenario):
    """Acceptance: 本人撤回後後續資料利用受限且歷史依法保留."""
    s, runtime, entry = scenario
    route = workspace(entry)
    initial = s.call(MEMBER, "GET", route)
    authorized = consent(s, route, initial.etag, scopes=(ANALYSIS, REPORTING))
    source = source_for(s, entry)
    bound = bind(s, route, authorized.etag, source)

    binding_port = s.service("M02", "member_portfolio_binding")
    ref = s.call(MEMBER, "GET", route).body["member_portfolio_ref"]
    binding = binding_port.lookup_binding(UUID(s.world.tenant_id), UUID(ref))
    decision = decision_for(s, binding)
    report_path = f"{route}/decisions/{decision.id}/adoption-reports"
    adopted = s.call(MEMBER, "POST", report_path, {"adoption": "adopted"}, etag=bound.etag)

    withdrawn = consent(s, route, adopted.etag, scopes=())
    assert binding_port.lookup_binding(UUID(s.world.tenant_id), UUID(ref)) is None, (
        "further use of the member's data must stop once authorization is withdrawn"
    )
    s.call(MEMBER, "POST", report_path, {"adoption": "adopted"}, etag=withdrawn.etag, expect=(409,))
    s.call(ADVISOR, "GET", route, expect=(404,))

    after = s.call(MEMBER, "GET", route).body
    assert [set(row["scopes"]) for row in after["authorization_history"]] == [{ANALYSIS, REPORTING}, set()]
    assert len(after["adoption_reports"]) == 1
    assert after["adoption_reports"][0]["id"] == adopted.body["adoption_report_id"]
    assert after["adoption_reports"][0]["decision_id"] == str(decision.id)
    assert after["source_history"][0]["source_snapshot_id"] == str(source.id)
    supervisor_view = s.call(SUPERVISOR, "GET", route).body
    assert supervisor_view["portfolio"] is None and supervisor_view["status"] == "authorization_required"


def test_report_and_withdrawal_replay_independently_preserving_research(scenario, monkeypatch):
    s, runtime, entry = scenario
    with monkeypatch.context() as research:
        research.setattr(synthetic_seed, "SERVICE_CODE", "RESEARCH_ACCESS")
        independent = onboard_customer(s, seed_configuration(s), MEMBER, "合成親帶會員甲", "+886900000201")
    assert independent["customer_id"] == entry["customer_id"]
    entitlements = f"/customers/{entry['customer_id']}/entitlements"

    def active_versions():
        items = s.call("contract-operator", "GET", entitlements).body["items"]
        return {item["id"]: item["version"] for item in items if item["state"] == "active"}

    route = workspace(entry)
    granted = consent(s, route, s.call(MEMBER, "GET", route).etag, scopes=(ANALYSIS, REPORTING))
    bound = bind(s, route, granted.etag, source_for(s, entry))
    port = s.service("M02", "member_portfolio_binding")
    ref = UUID(s.call(MEMBER, "GET", route).body["member_portfolio_ref"])
    tenant = UUID(s.world.tenant_id)
    decision = decision_for(s, port.lookup_binding(tenant, ref))
    report_path = f"{route}/decisions/{decision.id}/adoption-reports"
    report_body = {"adoption": "adopted", "executed_at": None}
    withdrawal_body = {"scopes": [], "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256}
    report = s.call(MEMBER, "POST", report_path, report_body, etag=bound.etag,
                    headers={"Idempotency-Key": "report-lost-003"})
    before = s.call(MEMBER, "GET", route).body
    active = active_versions()
    assert len(active) == 2
    assert len(before["decisions"]) == 1 and len(member_events(runtime)) == 3
    withdrawal = s.call(MEMBER, "POST", f"{route}/authorization", withdrawal_body, etag=report.etag,
                        headers={"Idempotency-Key": "withdraw-lost-004"})
    assert (report.body["version"], withdrawal.body["version"]) == (4, 5)
    assert port.lookup_binding(tenant, ref) is None
    assert len(member_events(runtime)) == 4
    for path, body, key, etag, original in (
        (f"{route}/authorization", withdrawal_body, "withdraw-lost-004", report.etag, withdrawal),
        (report_path, report_body, "report-lost-003", bound.etag, report),
    ):
        replay = s.client.post(f"/api/v1{path}", json=body, headers={
            "Authorization": auth_header(MEMBER), "If-Match": etag, "Idempotency-Key": key,
        })
        assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == original.body
        assert len(member_events(runtime)) == 4
    after = s.call(MEMBER, "GET", route).body
    assert after["decisions"] == [] and after["authorization"]["scopes"] == []
    assert after["source_history"] == before["source_history"]
    assert after["adoption_reports"] == before["adoption_reports"]
    assert active_versions() == active
    assert s.call(MEMBER, "GET", f"/contracts/{independent['contract_id']}").body["state"] == "effective"
    renewed = consent(s, route, withdrawal.etag, scopes=(ANALYSIS, REPORTING))
    rebound = bind(s, route, renewed.etag, source_for(s, entry))
    assert s.call(MEMBER, "GET", route).body["decisions"] == []
    s.call(MEMBER, "POST", report_path, report_body, etag=rebound.etag, expect=(404,))


def test_withdrawal_replay_checks_current_ownership_before_receipt(scenario):
    s, runtime, entry = scenario
    route = workspace(entry)
    granted = consent(s, route, s.call(MEMBER, "GET", route).etag)
    headers = {"Authorization": auth_header(MEMBER), "If-Match": granted.etag,
               "Idempotency-Key": "withdrawal-ownership-recovery-001"}
    body = {"scopes": [], "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256}

    def submit():
        return s.client.post(f"/api/v1{route}/authorization", headers=headers, json=body)

    first = submit()
    assert first.status_code == 200 and first.json()["version"] == 3
    events = member_events(runtime)
    assert len(events) == 2
    s.world.link_customer(s.actor(MEMBER), s.actor(MEMBER))
    rejected = submit()
    assert rejected.status_code == 404 and rejected.json()["code"] == "MEMBER_WORKSPACE_NOT_FOUND"
    assert s.client.get(f"/api/v1{route}", headers={"Authorization": auth_header(MEMBER)}).status_code == 404
    assert member_events(runtime) == events

    s.world.link_customer(s.actor(MEMBER), entry["customer_id"])
    replay = submit()
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == first.json()
    assert s.call(MEMBER, "GET", route).body["authorization"]["scopes"] == []
    assert member_events(runtime) == events


@pytest.mark.parametrize("operation", ["report", "withdraw", "renew", "partial"])
def test_access_refusal_precedes_receipt_without_duplicating_history(scenario, operation, monkeypatch):
    s, runtime, entry = scenario
    route = workspace(entry)
    grant = consent(s, route, s.call(MEMBER, "GET", route).etag, scopes=(ANALYSIS, REPORTING))
    bound = bind(s, route, grant.etag, source_for(s, entry))
    path = f"{route}/authorization"
    etag = bound.etag
    body = {"scopes": [], "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256}
    if operation in {"report", "partial"}:
        ref = UUID(s.call(MEMBER, "GET", route).body["member_portfolio_ref"])
        port = s.service("M02", "member_portfolio_binding")
        decision = decision_for(s, port.lookup_binding(UUID(s.world.tenant_id), ref))
        if operation == "report":
            path = f"{route}/decisions/{decision.id}/adoption-reports"
            body = {"adoption": "adopted", "executed_at": None}
        else:
            body["scopes"] = [ANALYSIS]
    elif operation == "renew":
        etag = consent(s, route, etag, scopes=()).etag
        body["scopes"] = [ANALYSIS]

    key = auth_header(MEMBER)
    headers = {"Authorization": key, "If-Match": etag, "Idempotency-Key": f"recovery-{operation}-001"}

    def submit():
        return s.client.post(f"/api/v1{path}", headers=headers, json=body)

    first = submit()
    assert first.status_code == 200 and first.headers["Idempotency-Replayed"] == "false"
    snapshot = s.call(MEMBER, "GET", route).body
    events = member_events(runtime)
    assert len(events) == (4 if operation == "renew" else 3)
    assert snapshot["version"] == first.json()["version"] == len(events) + 1
    assert len(snapshot["adoption_reports"]) == int(operation == "report")
    assert len(snapshot["authorization_history"]) == {"report": 1, "withdraw": 2, "renew": 3, "partial": 2}[operation]
    if operation != "report":
        assert snapshot["authorization"]["scopes"] == body["scopes"]

    own = f"{BASE}/withdrawable-authorizations"
    if operation == "partial":
        assert port.lookup_binding(UUID(s.world.tenant_id), ref) is not None
        assert len(snapshot["decisions"]) == 1
        assert "report_member_portfolio_adoption" not in snapshot["allowed_actions"]
        row, = s.call(MEMBER, "GET", own).body["items"]
        assert row["version"] == 4 and row["scopes"] == [ANALYSIS]

    principals = runtime.base_authenticator._principals
    if operation == "report":
        with monkeypatch.context() as disabled:
            disabled.setitem(principals, key, replace(principals[key], enabled=False))
            refused = submit()
            assert refused.status_code == 403 and refused.json()["code"] == "COMPANY_CAPABILITY_NOT_APPROVED"
            s.call(MEMBER, "GET", own, expect=(403,))
        s.world.link_customer(s.actor(MEMBER), s.actor(MEMBER))
        assert submit().status_code == 404
        assert s.call(MEMBER, "GET", own).body["items"] == []
        s.world.link_customer(s.actor(MEMBER), entry["customer_id"])
    with monkeypatch.context() as missing:
        missing.delitem(principals, key)
        assert submit().status_code == 401
    with monkeypatch.context() as restricted:
        if operation == "withdraw":
            restricted.setitem(principals, key, replace(principals[key], enabled=False))
            code = "MEMBER_ACTION_FORBIDDEN"
        else:
            restricted.setattr(runtime.service_capabilities._authority, "rows", {})
            if operation == "report":
                row, = s.call(MEMBER, "GET", own).body["items"]
                assert row["version"] == snapshot["version"]
            code = "COMPANY_CAPABILITY_NOT_APPROVED"
            assert s.client.get(f"/api/v1{route}", headers={"Authorization": key}).status_code == 403
        refused = submit()
        assert refused.status_code == 403 and refused.json()["code"] == code
    assert member_events(runtime) == events
    replay = submit()
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == first.json()
    restored = s.call(MEMBER, "GET", route).body
    for field in ("version", "authorization_history", "source_history", "adoption_reports"):
        assert restored[field] == snapshot[field]
    assert member_events(runtime) == events
