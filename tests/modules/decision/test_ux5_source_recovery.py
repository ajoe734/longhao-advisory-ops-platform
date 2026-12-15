"""UX5-DECISION-DEV: UC-05-B/C gap fill, verified against the real M05 router.

Scope note: UX5-DECISION (the full card, UC-05 / S05.1 / S05.2) keeps its own
delivery and external acceptance. This file only proves the specific,
independently-verifiable gaps this development task closes against the v4
implementation already covered by qa/test_ux_v4_decision.py:

  1. same event / same content resend stays a single research work, even
     after handoff (v4 only proved this before handoff);
  2. a conflicting version is isolated and keeps its own verification
     conclusion, independent of any other conflicting version's resolution;
  3. a source-authority query that cannot currently answer (an explicit
     fake standing in for the real Pantheon/M02 integration -- there is no
     such adapter in this repository) blocks without quarantining and
     recovers by reusing the same case/event, not a new one;
  4. a validity window that has merely elapsed is a distinct, recoverable
     terminal condition from one explicitly deactivated, and keeps the
     authority's own timestamp instead of only the receive time;
  5. the formal case-detail entry point denies a role with no research
     scope and recovers cleanly after a stale version and an unknown query.

No new wire action or state is introduced: api/openapi.yaml's closed
DecisionActionCode/DecisionCaseSummary.state enums are out of this task's
write_scopes, so every behaviour below is reached through the existing
eight actions and five states, distinguished by new, free-form Problem
`code` values and additive (not breaking) response fields.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
for entry in (str(ROOT / "apps" / "api" / "src"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from longhao_platform.types import utc_now  # noqa: E402
from modules.decision.synthetic import SyntheticMemberPortfolioLookup  # noqa: E402
from modules.pantheon_intake.domain import wire_time  # noqa: E402
from qa.test_ux_v4_decision import (  # noqa: E402
    CASES, action, event_from, identity, platform, post_event, sample_case,
)


def test_resend_after_handoff_stays_duplicate_without_new_research_work(platform):
    client, world = platform
    event = event_from(client, "model")
    accepted = post_event(client, event)
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"
    taken = action(client, client.get(case_url, headers=identity()), "take")
    handed_off = action(client, taken, "supplement")
    assert handed_off.status_code == 200 and handed_off.json()["review_case_id"]
    review_id = handed_off.json()["review_case_id"]
    assert len(world.modules["M06"].repository.snapshot().cases) == 1

    replay = post_event(client, event)
    assert replay.status_code == 202
    assert replay.json() == {**accepted.json(), "status": "duplicate"}
    assert replay.headers["idempotency-replayed"] == "true"

    detail = client.get(case_url, headers=identity("research-supervisor")).json()
    assert detail["state"] == "handed_off" and detail["review_case_id"] == review_id
    assert len(world.modules["M06"].repository.snapshot().cases) == 1


def test_retain_original_preserves_each_conflicts_own_verification_reason(platform):
    client, _world = platform
    event = event_from(client, "model")
    accepted = post_event(client, event, key="reason-original")
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"
    first_conflict = post_event(client, {**event, "event_version": 2, "rationale": "第一版異內容"}, key="reason-original")
    assert first_conflict.status_code == 409 and first_conflict.json()["code"] == "DECISION_HASH_CONFLICT"

    record = client.get(case_url, headers=identity())
    first_reason = "已核對來源時間與法人，確認原版正確"
    resolved = action(client, record, "retain_original", actor="research-supervisor", reason=first_reason)
    assert resolved.status_code == 200 and not resolved.json()["conflict_pending"]
    (only,) = resolved.json()["conflicts"]
    assert only["resolved_at"] and only["resolution_reason"] == first_reason

    second_conflict = post_event(client, {**event, "event_version": 3, "rationale": "第二版異內容"}, key="reason-original")
    assert second_conflict.status_code == 409 and second_conflict.json()["code"] == "DECISION_HASH_CONFLICT"
    pending = client.get(case_url, headers=identity("research-supervisor"))
    assert pending.json()["conflict_pending"] is True
    by_version = {row["event_version"]: row for row in pending.json()["conflicts"]}
    assert by_version[2]["resolved_at"] and by_version[2]["resolution_reason"] == first_reason
    assert by_version[3]["resolved_at"] is None and by_version[3]["resolution_reason"] is None

    second_reason = "第二版同樣查無新依據，維持原版"
    resolved_again = action(client, pending, "retain_original", actor="research-supervisor", reason=second_reason)
    by_version = {row["event_version"]: row for row in resolved_again.json()["conflicts"]}
    assert by_version[2]["resolution_reason"] == first_reason, "earlier resolution must not be overwritten"
    assert by_version[3]["resolution_reason"] == second_reason


def test_member_source_query_unknown_blocks_without_quarantine_and_recovers_same_case(platform, monkeypatch):
    client, world = platform
    event = event_from(client, "member")
    real_lookup = SyntheticMemberPortfolioLookup.lookup
    calls: list[int] = []

    def unknown_once(self, tenant_id, portfolio_ref):
        if not calls:
            calls.append(1)
            raise RuntimeError("synthetic source authority unavailable (explicit adapter-gap fake)")
        return real_lookup(self, tenant_id, portfolio_ref)

    monkeypatch.setattr(SyntheticMemberPortfolioLookup, "lookup", unknown_once)
    blocked = post_event(client, event, key="member-unknown-retry")
    assert blocked.status_code == 503
    assert blocked.json()["code"] == "DECISION_SOURCE_QUERY_UNKNOWN"
    assert blocked.json()["retryable"] is True
    assert client.get(CASES, params={"q": event["event_id"]}, headers=identity()).json()["items"] == []
    supervisor_queue = client.get(CASES, headers=identity("research-supervisor")).json()
    assert not any(row["event_id"] == event["event_id"] for row in supervisor_queue["source_quarantine"])

    recovered = post_event(client, event, key="member-unknown-retry")
    assert recovered.status_code == 202 and recovered.json()["status"] == "accepted"
    replay = post_event(client, event, key="member-unknown-retry")
    assert replay.status_code == 202 and replay.json() == {**recovered.json(), "status": "duplicate"}


def test_model_evidence_query_unknown_blocks_and_recovers_same_case(platform, monkeypatch):
    client, world = platform
    intake = world.service("M05", "delivery_decisions").intake
    original_evidence_exists = intake._evidence_exists
    calls: list[int] = []

    def flaky(source, ref):
        if not calls:
            calls.append(1)
            raise RuntimeError("synthetic evidence store unavailable (explicit adapter-gap fake)")
        return original_evidence_exists(source, ref)

    monkeypatch.setattr(intake, "_evidence_exists", flaky)
    event = event_from(client, "model")
    blocked = post_event(client, event, key="model-unknown-retry")
    assert blocked.status_code == 503
    assert blocked.json()["code"] == "DECISION_SOURCE_QUERY_UNKNOWN"
    assert blocked.json()["retryable"] is True
    assert client.get(CASES, params={"q": event["event_id"]}, headers=identity()).json()["items"] == []

    recovered = post_event(client, event, key="model-unknown-retry")
    assert recovered.status_code == 202 and recovered.json()["status"] == "accepted"


def test_expired_member_binding_is_a_distinct_terminal_state_with_source_time_and_recovers(platform, monkeypatch):
    client, _world = platform
    event = event_from(client, "member")
    event["decided_at"] = wire_time(utc_now() - timedelta(minutes=5))
    real_lookup = SyntheticMemberPortfolioLookup.lookup
    expiry = utc_now() - timedelta(minutes=1)

    def expired(self, tenant_id, portfolio_ref):
        binding = real_lookup(self, tenant_id, portfolio_ref)
        return replace(binding, effective_until=expiry) if binding else None

    with monkeypatch.context() as patch:
        patch.setattr(SyntheticMemberPortfolioLookup, "lookup", expired)
        blocked = post_event(client, event, key="expired-recovery")
        assert blocked.status_code == 409 and blocked.json()["code"] == "DECISION_MEMBER_BINDING_EXPIRED"

        def deactivated(self, tenant_id, portfolio_ref):
            binding = real_lookup(self, tenant_id, portfolio_ref)
            return replace(binding, entitlement_active=False) if binding else None

        patch.setattr(SyntheticMemberPortfolioLookup, "lookup", deactivated)
        other_event = event_from(client, "member")
        deactivated_response = post_event(client, other_event, key="deactivated-distinct")
        assert deactivated_response.status_code == 409
        assert deactivated_response.json()["code"] == "DECISION_MEMBER_BINDING_INACTIVE"
        assert deactivated_response.json()["code"] != blocked.json()["code"], (
            "expiry and explicit deactivation must be distinguishable terminal states"
        )

    supervisor_queue = client.get(CASES, headers=identity("research-supervisor")).json()
    row = next(r for r in supervisor_queue["source_quarantine"] if r["event_id"] == event["event_id"])
    assert row["reason_code"] == "DECISION_MEMBER_BINDING_EXPIRED"
    assert row["source_time"] == wire_time(expiry)
    assert row["resolved_at"] is None

    recovered = post_event(client, event, key="expired-recovery")
    assert recovered.status_code == 202 and recovered.json()["status"] == "accepted"
    resolved_queue = client.get(CASES, headers=identity("research-supervisor")).json()
    resolved_row = next(r for r in resolved_queue["source_quarantine"] if r["event_id"] == event["event_id"])
    assert resolved_row["resolved_at"]


def test_existing_case_resend_unknown_query_persists_block_until_explicitly_verified(platform, monkeypatch):
    """Codex reopen finding 1: a resend of an already-received event under a
    different version/content whose source re-verification cannot currently
    answer must keep the original case blocked (version, query time and reason
    persisted), and the block must not clear itself just because the authority
    later answers again for the same version -- only an explicit retain_original
    decision may resolve it.
    """
    client, _world = platform
    event = event_from(client, "member")
    accepted = post_event(client, event, key="existing-case-unknown")
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"
    baseline = client.get(case_url, headers=identity()).json()
    assert baseline["conflict_pending"] is False

    real_lookup = SyntheticMemberPortfolioLookup.lookup
    calls: list[int] = []

    def unknown_once(self, tenant_id, portfolio_ref):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("synthetic source authority unavailable (explicit adapter-gap fake)")
        return real_lookup(self, tenant_id, portfolio_ref)

    monkeypatch.setattr(SyntheticMemberPortfolioLookup, "lookup", unknown_once)
    conflicting = {**event, "event_version": 2, "rationale": "重送異版本但來源查詢未知"}
    blocked = post_event(client, conflicting, key="existing-case-unknown")
    assert blocked.status_code == 503
    assert blocked.json()["code"] == "DECISION_SOURCE_QUERY_UNKNOWN"

    after_block = client.get(case_url, headers=identity("research-supervisor")).json()
    assert after_block["conflict_pending"] is True, "a persisted block must survive past the failed request"
    (row,) = [r for r in after_block["conflicts"] if r["event_version"] == 2]
    assert row["resolved_at"] is None and row["query_state"] is None and row["received_at"]

    taken_blocked = action(client, client.get(case_url, headers=identity()), "take")
    assert taken_blocked.status_code == 409

    # The adapter can answer again, but re-verifying the same version must only
    # confirm it, not silently clear the block by itself.
    retried = post_event(client, conflicting, key="existing-case-unknown")
    assert retried.status_code == 409 and retried.json()["code"] == "DECISION_HASH_CONFLICT"
    confirmed = client.get(case_url, headers=identity("research-supervisor")).json()
    (confirmed_row,) = [r for r in confirmed["conflicts"] if r["event_version"] == 2]
    assert confirmed_row["resolved_at"] is None, "provider recovery alone must not resolve the block"
    assert confirmed_row["query_state"] == "confirmed"

    resolved = action(
        client, client.get(case_url, headers=identity()), "retain_original",
        actor="research-supervisor", reason="已查明同一來源版本，維持原案",
    )
    assert resolved.status_code == 200 and not resolved.json()["conflict_pending"]


def test_retain_original_requires_target_and_only_resolves_the_verified_version(platform):
    """Codex reopen finding 2: a single human-typed reason must not resolve every
    pending conflicting version at once; the operator must identify which
    isolated version they are deciding on, and only that version's conflict
    advances while the other stays blocked.
    """
    client, _world = platform
    event = event_from(client, "model")
    accepted = post_event(client, event, key="multi-pending")
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"

    first = post_event(client, {**event, "event_version": 2, "rationale": "第一版異內容"}, key="multi-pending")
    assert first.status_code == 409
    second = post_event(client, {**event, "event_version": 3, "rationale": "第二版異內容"}, key="multi-pending")
    assert second.status_code == 409

    pending = client.get(case_url, headers=identity("research-supervisor"))
    assert pending.json()["conflict_pending"] is True
    by_version = {row["event_version"]: row for row in pending.json()["conflicts"]}

    ambiguous = action(
        client, pending, "retain_original", actor="research-supervisor",
        reason="這個理由不該一次解除兩筆衝突",
    )
    assert ambiguous.status_code == 422 and ambiguous.json()["code"] == "DECISION_CONFLICT_TARGET_REQUIRED"
    unchanged = client.get(case_url, headers=identity("research-supervisor")).json()
    assert unchanged["conflict_pending"] is True
    assert all(row["resolved_at"] is None for row in unchanged["conflicts"])

    targeted = action(
        client, pending, "retain_original", actor="research-supervisor",
        reason="已核對來源，確認原版正確", target_payload_sha256=by_version[2]["payload_sha256"],
    )
    assert targeted.status_code == 200
    by_version_after = {row["event_version"]: row for row in targeted.json()["conflicts"]}
    assert by_version_after[2]["resolved_at"] and by_version_after[2]["query_state"] == "confirmed"
    assert by_version_after[2]["resolution_reason"] == "已核對來源，確認原版正確"
    assert by_version_after[3]["resolved_at"] is None, "the other pending conflict must remain isolated and blocked"
    assert targeted.json()["conflict_pending"] is True


def test_retain_original_cannot_substitute_a_reason_for_an_unavailable_source_check(platform, monkeypatch):
    """Codex reopen finding 2: resolving a conflict always performs the explicit
    fake-adapter source check at the moment of resolution; a reason typed while
    the authority genuinely cannot answer must not be accepted as a verification.
    """
    client, _world = platform
    event = event_from(client, "member")
    accepted = post_event(client, event, key="unknown-at-resolve")
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"
    conflict = post_event(client, {**event, "event_version": 2, "rationale": "異內容"}, key="unknown-at-resolve")
    assert conflict.status_code == 409

    real_lookup = SyntheticMemberPortfolioLookup.lookup
    calls: list[int] = []

    def unknown_once(self, tenant_id, portfolio_ref):
        if not calls:
            calls.append(1)
            raise RuntimeError("synthetic source authority unavailable (explicit adapter-gap fake)")
        return real_lookup(self, tenant_id, portfolio_ref)

    monkeypatch.setattr(SyntheticMemberPortfolioLookup, "lookup", unknown_once)
    pending = client.get(case_url, headers=identity("research-supervisor"))
    attempt = action(
        client, pending, "retain_original", actor="research-supervisor",
        reason="雖然查不到，但我主觀認定原版正確",
    )
    assert attempt.status_code == 503 and attempt.json()["code"] == "DECISION_SOURCE_QUERY_UNKNOWN"
    still_pending = client.get(case_url, headers=identity("research-supervisor")).json()
    assert still_pending["conflict_pending"] is True
    assert all(row["resolved_at"] is None for row in still_pending["conflicts"])


def test_act_time_member_binding_expiry_is_a_persisted_distinct_terminal_state_and_recovers(platform, monkeypatch):
    """Codex reopen finding 3: an already-received case whose member source is
    found expired only when an action is attempted (not at intake) must get a
    distinct, persisted terminal reason/source-time -- not a generic, ephemeral
    409 that leaves the case looking completely untouched -- and must recover
    through the same case once the authority genuinely confirms validity again.
    """
    client, _world = platform
    event = event_from(client, "member")
    event["decided_at"] = wire_time(utc_now() - timedelta(minutes=5))
    received = post_event(client, event, key="act-time-expiry")
    assert received.status_code == 202
    case_url = f"{CASES}/{received.json()['decision_case_id']}"
    record = client.get(case_url, headers=identity())
    assert record.json()["state"] == "received" and record.json()["source_block"] is None

    real_lookup = SyntheticMemberPortfolioLookup.lookup
    expiry = utc_now() - timedelta(minutes=1)

    def expired(self, tenant_id, portfolio_ref):
        binding = real_lookup(self, tenant_id, portfolio_ref)
        return replace(binding, effective_until=expiry) if binding else None

    with monkeypatch.context() as patch:
        patch.setattr(SyntheticMemberPortfolioLookup, "lookup", expired)
        blocked = action(client, record, "take")
        assert blocked.status_code == 409 and blocked.json()["code"] == "DECISION_MEMBER_BINDING_EXPIRED"

        persisted = client.get(case_url, headers=identity()).json()
        assert persisted["state"] == "received", "the attempted action itself must not silently succeed"
        assert persisted["source_block"]["reason_code"] == "DECISION_MEMBER_BINDING_EXPIRED"
        assert persisted["source_block"]["source_time"] == wire_time(expiry)
        assert persisted["source_block"]["resolved_at"] is None
        assert persisted["version"] > record.json()["version"], "the block itself is a recorded version change"

    recovered = action(client, client.get(case_url, headers=identity()), "take")
    assert recovered.status_code == 200 and recovered.json()["state"] == "opened"
    assert recovered.json()["source_block"]["resolved_at"]


def test_formal_entry_point_denies_wrong_role_and_recovers_after_stale_version_and_unknown_query(platform, monkeypatch):
    client, _world = platform
    record = sample_case(client, "member")
    case_id = record.json()["id"]
    case_url = f"{CASES}/{case_id}"

    # 負向權限：完全沒有研究角色的身分一律拒絕，不透露案件是否存在。
    assert client.get(case_url, headers=identity("sales")).status_code == 403
    assert client.get(CASES, headers=identity("sales")).status_code == 403

    # 版本過時（412）之後的恢復：重新讀取取得新版次後，才能再送出操作。
    taken = action(client, record, "take")
    assert taken.status_code == 200 and taken.json()["state"] == "opened"
    stale = action(client, record, "supplement")
    assert stale.status_code == 412
    refreshed = client.get(case_url, headers=identity())
    assert refreshed.json()["version"] == taken.json()["version"]

    # 來源查詢未知（503，可重試）之後的恢復：同一案件、同一冪等鍵重送即可成功，不產生新案件。
    real_lookup = SyntheticMemberPortfolioLookup.lookup
    calls: list[int] = []

    def unknown_once(self, tenant_id, portfolio_ref):
        if not calls:
            calls.append(1)
            raise RuntimeError("synthetic source authority unavailable (explicit adapter-gap fake)")
        return real_lookup(self, tenant_id, portfolio_ref)

    monkeypatch.setattr(SyntheticMemberPortfolioLookup, "lookup", unknown_once)
    blocked = action(client, refreshed, "supplement", key="recover-unknown-query")
    assert blocked.status_code == 503
    assert blocked.json()["code"] == "DECISION_SOURCE_QUERY_UNKNOWN"
    assert blocked.json()["retryable"] is True
    unchanged = client.get(case_url, headers=identity())
    assert unchanged.json()["version"] == refreshed.json()["version"]

    recovered = action(client, refreshed, "supplement", key="recover-unknown-query")
    assert recovered.status_code == 200 and recovered.json()["review_case_id"]
    assert client.get(case_url, headers=identity()).json()["id"] == case_id
