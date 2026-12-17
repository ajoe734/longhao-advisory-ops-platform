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
  4. expired and withdrawn cases are distinct terminal states. Ambiguous
     loss of a live binding stays blocked pending positive re-verification;
  5. the formal case-detail entry point enforces roles and version recovery.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
for entry in (str(ROOT / "apps" / "api" / "src"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from longhao_platform.types import utc_now  # noqa: E402
from modules.decision.synthetic import SyntheticMemberPortfolioLookup  # noqa: E402
from modules.decision.source_authority import AuthorityEvent, EventKey
from modules.pantheon_intake.domain import canonical_hash, wire_time  # noqa: E402
from qa.test_ux_v4_decision import (  # noqa: E402
    CASES, action, event_from, identity, platform, post_event, sample_case,
)


def authorize_variant(world, event):
    key = EventKey(world.tenant_id, **event["portfolio"], event_id=event["event_id"],
                   event_version=event["event_version"])
    digest = canonical_hash({k: v for k, v in event.items() if k != "payload_sha256"})
    authority = world.service("M05", "delivery_decisions").intake.source_authority
    authority.records[key] = AuthorityEvent(key, digest, utc_now() - timedelta(minutes=1))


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
    assert post_event(client, event, key="expired-recovery").json()["status"] == "duplicate"
    page = client.get(CASES, headers=identity("research-supervisor")).json()
    assert next(r for r in page["source_quarantine"] if r["event_id"] == event["event_id"]) == resolved_row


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
    authorize_variant(_world, dict(event, event_version=2, rationale="重送異版本但來源查詢未知"))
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
    assert blocked.json()["retryable"] is True, (
        "Codex reopen finding 1: an existing case's resent-version query-unknown "
        "must be retryable, not silently default to false"
    )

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
    authorize_variant(_world, dict(event, event_version=2, rationale="第一版異內容"))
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


def test_act_time_expiry_closes_the_case_and_reactivation_requires_a_new_event(platform, monkeypatch):
    """Codex reopen finding 3: an already-received case whose member source is
    found expired only when an action is attempted (not at intake) must get a
    distinct, persisted terminal reason/source-time -- not a generic, ephemeral
    409 that leaves the case looking completely untouched -- and must never silently re-open.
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
        assert persisted["state"] == "source_expired" and persisted["allowed_actions"] == []
        assert persisted["source_block"]["reason_code"] == "DECISION_MEMBER_BINDING_EXPIRED"
        assert persisted["source_block"]["source_time"] == wire_time(expiry)
        assert persisted["source_block"]["resolved_at"] is None
        assert persisted["version"] > record.json()["version"], "the block itself is a recorded version change"

    assert action(client, client.get(case_url, headers=identity()), "take").status_code == 409
    assert post_event(client, dict(event, event_id=str(uuid4()))).status_code == 202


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
    blocked_case = client.get(case_url, headers=identity())
    assert blocked_case.json()["version"] == refreshed.json()["version"] + 1
    assert blocked_case.json()["source_block"]["reason_code"] == "DECISION_SOURCE_QUERY_UNKNOWN"
    assert action(client, refreshed, "supplement", key="recover-unknown-query").status_code == 412

    recovered = action(client, blocked_case, "supplement", key="recover-unknown-query")
    assert recovered.status_code == 200 and recovered.json()["review_case_id"]
    assert client.get(case_url, headers=identity()).json()["id"] == case_id


# --- Codex second-round reopen findings (candidate_generation 2aaa64d9...) ---


def test_retain_original_version_bumps_and_audits_each_query_state_change_not_just_resolution(platform, monkeypatch):
    """Codex reopen round 2, finding 1: a query_state transition (null ->
    confirmed on a resend, or confirmed -> null on a second timeout) is itself
    a persisted state change with its own version and audit/outbox/timeline
    entry -- not an invisible mutation the next GET's ETag never reflects.
    """
    client, _world = platform
    event = event_from(client, "member")
    accepted = post_event(client, event, key="query-state-version")
    authorize_variant(_world, dict(event, event_version=2, rationale="異內容"))
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"
    conflict = post_event(client, {**event, "event_version": 2, "rationale": "異內容"}, key="query-state-version")
    assert conflict.status_code == 409
    baseline = client.get(case_url, headers=identity("research-supervisor")).json()

    # A repeat query is versioned even when the authority still confirms it.
    resend = post_event(client, {**event, "event_version": 2, "rationale": "異內容"}, key="query-state-version")
    assert resend.status_code == 409
    after_confirm = client.get(case_url, headers=identity("research-supervisor")).json()
    confirm_row = next(r for r in after_confirm["conflicts"] if r["event_version"] == 2)
    assert confirm_row["query_state"] == "confirmed"
    assert after_confirm["version"] > baseline["version"], "a query_state change must itself bump the case version"

    # Resolving it now hits a timeout: query_state flips confirmed -> null,
    # itself another persisted, retryable change -- not a silent no-op. The
    # live re-check that gates retain_original itself (check_current_source)
    # answers normally (1st lookup call); only the conflict's own
    # re-verification inside retain_original (2nd call) times out.
    real_lookup = SyntheticMemberPortfolioLookup.lookup
    calls: list[int] = []

    def fail_second_call(self, tenant_id, portfolio_ref):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("synthetic source authority unavailable (explicit adapter-gap fake)")
        return real_lookup(self, tenant_id, portfolio_ref)

    monkeypatch.setattr(SyntheticMemberPortfolioLookup, "lookup", fail_second_call)
    pending = client.get(case_url, headers=identity("research-supervisor"))
    attempt = action(
        client, pending, "retain_original", actor="research-supervisor",
        reason="重新核對時逾時", target_payload_sha256=confirm_row["payload_sha256"],
    )
    assert attempt.status_code == 503 and attempt.json()["code"] == "DECISION_SOURCE_QUERY_UNKNOWN"
    assert attempt.json()["retryable"] is True
    after_timeout = client.get(case_url, headers=identity("research-supervisor")).json()
    reset_row = next(r for r in after_timeout["conflicts"] if r["event_version"] == 2)
    assert reset_row["query_state"] is None
    assert reset_row["queried_at"], "every real query attempt must record when it happened"
    assert after_timeout["version"] > after_confirm["version"], "reverting query_state is itself a persisted change"


def test_retain_original_ambiguous_target_failure_does_not_incidentally_clear_a_source_block(platform, monkeypatch):
    """Codex reopen round 2, finding 1: the live source-authority recheck must
    not resolve case.source_block as a side effect when the requested action
    then fails its own validation (an ambiguous target among several pending
    conflicts) -- validate the instruction first; a failure must not
    incidentally clear an unrelated block.
    """
    client, _world = platform
    event = event_from(client, "member")
    event["decided_at"] = wire_time(utc_now() - timedelta(minutes=5))
    accepted = post_event(client, event, key="ambiguous-target-block")
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"
    first = post_event(client, {**event, "event_version": 2, "rationale": "第一版異內容"}, key="ambiguous-target-block")
    assert first.status_code == 409
    second = post_event(client, {**event, "event_version": 3, "rationale": "第二版異內容"}, key="ambiguous-target-block")
    assert second.status_code == 409

    real_lookup = SyntheticMemberPortfolioLookup.lookup
    with monkeypatch.context() as patch:
        patch.setattr(SyntheticMemberPortfolioLookup, "lookup", lambda *args: None)
        current = client.get(case_url, headers=identity("research-supervisor"))
        blocked = action(
            client, current, "retain_original", actor="research-supervisor",
            reason="確認來源狀態", target_payload_sha256=current.json()["conflicts"][0]["payload_sha256"],
        )
        assert blocked.status_code == 409 and blocked.json()["code"] == "DECISION_MEMBER_BINDING_MISSING"

        # The binding answers normally again, so the live recheck would allow
        # clearing the block -- but the action itself is ambiguous and must
        # fail first, before that clearing ever happens.
        patch.setattr(SyntheticMemberPortfolioLookup, "lookup", real_lookup)
        ambiguous = action(
            client, client.get(case_url, headers=identity("research-supervisor")), "retain_original",
            actor="research-supervisor", reason="這個理由不該一次解除兩筆衝突",
        )
        assert ambiguous.status_code == 422 and ambiguous.json()["code"] == "DECISION_CONFLICT_TARGET_REQUIRED"

    after = client.get(case_url, headers=identity("research-supervisor")).json()
    assert after["source_block"]["resolved_at"] is None, "a failed retain_original must not clear an unrelated source_block"
    assert after["conflict_pending"] is True


def test_query_conflict_source_rejects_fabricated_evidence_and_cross_kind_resend(platform):
    """Codex reopen round 2, finding 2: resolving an isolated conflicting
    version always re-runs the same source/evidence checks a fresh submission
    would face; fabricated evidence or a resend that no longer even claims
    this case's own source identity must never be "confirmed" merely for
    being syntactically well-formed.
    """
    client, _world = platform
    event = event_from(client, "model")
    accepted = post_event(client, event, key="fabricated-evidence")
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"

    fabricated_evidence = [{"asset_id": str(uuid4()), "sha256": "b" * 64}]
    first = post_event(
        client, {**event, "event_version": 2, "rationale": "第一版異內容", "evidence": fabricated_evidence},
        key="fabricated-evidence",
    )
    assert first.status_code == 409 and first.json()["code"] == "DECISION_HASH_CONFLICT"

    pending = client.get(case_url, headers=identity("research-supervisor"))
    by_version = {row["event_version"]: row for row in pending.json()["conflicts"]}
    assert by_version[2]["query_state"] == "evidence_invalid"
    resolved = action(
        client, pending, "retain_original", actor="research-supervisor",
        reason="證據無法核對，不予採用", target_payload_sha256=by_version[2]["payload_sha256"],
    )
    assert resolved.status_code == 200
    by_version_after = {row["event_version"]: row for row in resolved.json()["conflicts"]}
    assert by_version_after[2]["query_state"] == "evidence_invalid", "fabricated evidence must never be confirmed"
    assert by_version_after[2]["resolved_at"]

    # A resend that claims a different source kind for the same event_id can
    # never be the authority's own record of this (model) case either.
    member_portfolio = event_from(client, "member")["portfolio"]
    cross_kind = post_event(
        client, {**event, "event_version": 3, "portfolio": member_portfolio, "rationale": "換成會員來源"},
        key="fabricated-evidence",
    )
    assert cross_kind.status_code == 409
    pending2 = client.get(case_url, headers=identity("research-supervisor"))
    by_version2 = {row["event_version"]: row for row in pending2.json()["conflicts"]}
    resolved2 = action(
        client, pending2, "retain_original", actor="research-supervisor",
        reason="來源身分已不符原案", target_payload_sha256=by_version2[3]["payload_sha256"],
    )
    assert resolved2.status_code == 200
    by_version_after2 = {row["event_version"]: row for row in resolved2.json()["conflicts"]}
    assert by_version_after2[3]["query_state"] == "identity_mismatch"
    assert by_version_after2[3]["conflicting_rationale"] is None


def test_query_conflict_source_rejects_a_second_digest_claiming_an_already_confirmed_version(platform):
    """Codex reopen round 2, finding 2: at most one payload may hold a given
    event_version; a second, differently-hashed claim for a version the
    authority already confirmed can never also be confirmed.
    """
    client, _world = platform
    event = event_from(client, "model")
    accepted = post_event(client, event, key="version-collision")
    authorize_variant(_world, dict(event, event_version=2, rationale="v2 第一種內容"))
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"

    first = post_event(client, {**event, "event_version": 2, "rationale": "v2 第一種內容"}, key="version-collision")
    assert first.status_code == 409
    pending = client.get(case_url, headers=identity("research-supervisor"))
    by_hash = {row["event_version"]: row["payload_sha256"] for row in pending.json()["conflicts"]}
    resolved = action(
        client, pending, "retain_original", actor="research-supervisor",
        reason="已核對，確認此版本", target_payload_sha256=by_hash[2],
    )
    assert resolved.status_code == 200
    confirmed_row = next(r for r in resolved.json()["conflicts"] if r["event_version"] == 2)
    assert confirmed_row["query_state"] == "confirmed"

    second = post_event(client, {**event, "event_version": 2, "rationale": "v2 第二種不同內容"}, key="version-collision")
    assert second.status_code == 409
    pending2 = client.get(case_url, headers=identity("research-supervisor"))
    second_row = next(r for r in pending2.json()["conflicts"] if r["resolved_at"] is None)
    attempt = action(
        client, pending2, "retain_original", actor="research-supervisor",
        reason="同版次不同內容，不應同時核驗通過", target_payload_sha256=second_row["payload_sha256"],
    )
    assert attempt.status_code == 200
    second_after = next(r for r in attempt.json()["conflicts"] if r["payload_sha256"] == second_row["payload_sha256"])
    assert second_after["query_state"] == "digest_mismatch", (
        "a second payload claiming an already-confirmed version must not also be confirmed"
    )


def test_member_binding_missing_is_persisted_but_does_not_imply_revocation(platform, monkeypatch):
    client, _world = platform
    event = event_from(client, "member")
    received = post_event(client, event, key="binding-missing-recheck")
    assert received.status_code == 202
    case_url = f"{CASES}/{received.json()['decision_case_id']}"
    record = client.get(case_url, headers=identity())

    def withdrawn(self, tenant_id, portfolio_ref):
        return None

    with monkeypatch.context() as patch:
        patch.setattr(SyntheticMemberPortfolioLookup, "lookup", withdrawn)
        blocked = action(client, record, "take")
        assert blocked.status_code == 409 and blocked.json()["code"] == "DECISION_MEMBER_BINDING_MISSING"

        persisted = client.get(case_url, headers=identity()).json()
        assert persisted["state"] == "received"  # No dated withdrawal or expiry notice.
        assert persisted["source_block"]["reason_code"] == "DECISION_MEMBER_BINDING_MISSING"
        assert persisted["source_block"]["resolved_at"] is None
        assert persisted["version"] > record.json()["version"], "the block itself is a recorded version change"

    recovered = action(client, client.get(case_url, headers=identity()), "take")
    assert recovered.status_code == 200 and recovered.json()["state"] == "opened"
    assert recovered.json()["source_block"]["resolved_at"]


def test_model_source_withdrawn_from_registry_blocks_existing_case_actions(platform):
    """Codex reopen round 2, finding 3: a model/pool withdrawn from the source
    registry must also stop dispatch on an already-received case -- not just
    reject a brand new event with 403 while existing take/supplement keep
    succeeding unboundedly.
    """
    client, world = platform
    intake = world.service("M05", "delivery_decisions").intake
    event = event_from(client, "model")
    received = post_event(client, event, key="model-withdrawn")
    assert received.status_code == 202
    case_url = f"{CASES}/{received.json()['decision_case_id']}"
    record = client.get(case_url, headers=identity())
    source_key = (world.tenant_id, event["portfolio"]["portfolio_ref"])
    removed = intake._sources.pop(source_key)
    try:
        new_event = {**event, "event_id": str(uuid4())}
        assert post_event(client, new_event, key="model-withdrawn-new").status_code == 403

        blocked = action(client, record, "take")
        assert blocked.status_code == 409 and blocked.json()["code"] == "DECISION_SOURCE_WITHDRAWN"
        persisted = client.get(case_url, headers=identity()).json()
        assert persisted["state"] == "source_withdrawn" and persisted["allowed_actions"] == []
        assert persisted["source_block"]["reason_code"] == "DECISION_SOURCE_WITHDRAWN"
        assert persisted["source_block"]["source_time"] is None  # Registry absence supplies no source clock.
        page = client.get(CASES, params={"q": event["event_id"]}, headers=identity()).json()
        assert page["counts"]["pending"] == 0
        assert page["items"][0]["state"] == "source_withdrawn"
        intake._sources[source_key] = replace(removed, owner_ref="SYN-NEW-OWNER", agent_ref="SYN-NEW-AGENT")
        assert action(client, client.get(case_url, headers=identity()), "take").status_code == 409
        assert action(client, client.get(case_url, headers=identity()), "supplement").status_code == 409
        assert not world.modules["M06"].repository.snapshot().cases
    finally:
        intake._sources[source_key] = removed
    assert action(client, client.get(case_url, headers=identity()), "take").status_code == 409


def test_source_block_reason_refreshes_when_the_live_condition_changes(platform, monkeypatch):
    """Codex reopen round 2, finding 3: a persisted source_block must reflect
    the most recently confirmed reason, not freeze at whichever reason was
    first detected, when the authority's own answer changes between checks
    (expired, then separately deactivated).
    """
    client, _world = platform
    event = event_from(client, "member")
    event["decided_at"] = wire_time(utc_now() - timedelta(minutes=5))
    received = post_event(client, event, key="reason-refresh")
    assert received.status_code == 202
    case_url = f"{CASES}/{received.json()['decision_case_id']}"
    record = client.get(case_url, headers=identity())

    real_lookup = SyntheticMemberPortfolioLookup.lookup
    expiry = utc_now() - timedelta(minutes=1)

    def expired(self, tenant_id, portfolio_ref):
        binding = real_lookup(self, tenant_id, portfolio_ref)
        return replace(binding, effective_until=expiry) if binding else None

    withdrawn_at = utc_now() - timedelta(seconds=20)

    def inactive(self, tenant_id, portfolio_ref):
        binding = real_lookup(self, tenant_id, portfolio_ref)
        return replace(binding, authorization_active=False, authorization_version=2, revoked_at=withdrawn_at)

    with monkeypatch.context() as patch:
        patch.setattr(SyntheticMemberPortfolioLookup, "lookup", expired)
        first = action(client, record, "take")
        assert first.status_code == 409 and first.json()["code"] == "DECISION_MEMBER_BINDING_EXPIRED"
        first_persisted = client.get(case_url, headers=identity()).json()
        assert first_persisted["source_block"]["reason_code"] == "DECISION_MEMBER_BINDING_EXPIRED"

        patch.setattr(SyntheticMemberPortfolioLookup, "lookup", inactive)
        second = action(client, client.get(case_url, headers=identity()), "take")
        assert second.status_code == 409 and second.json()["code"] == "DECISION_MEMBER_BINDING_INACTIVE"
        second_persisted = client.get(case_url, headers=identity()).json()
        assert second_persisted["source_block"]["reason_code"] == "DECISION_MEMBER_BINDING_INACTIVE", (
            "the persisted block must track the latest confirmed reason, not freeze on the first"
        )
        assert second_persisted["version"] > first_persisted["version"]
        assert second_persisted["state"] == "source_withdrawn"
        assert second_persisted["source_block"]["source_version"] == 2
        assert second_persisted["source_block"]["source_time"] == wire_time(withdrawn_at)
        assert second_persisted["source_history"] == [first_persisted["source_block"]]
        assert second_persisted["source_history"][0]["source_time"] == wire_time(expiry)


def test_legacy_conflict_row_missing_content_does_not_crash_and_recovers_on_resend(platform):
    """Codex reopen round 2, finding 4: a conflict row persisted before
    `event`/`queried_at` existed (the base four columns only) must never
    crash retain_original with a 500 -- it stays a recoverable pending state,
    and resending the same digest restores the content needed to resolve it.
    """
    client, world = platform
    event = event_from(client, "model")
    accepted = post_event(client, event, key="legacy-conflict-row")
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"
    conflict = post_event(client, {**event, "event_version": 2, "rationale": "異內容"}, key="legacy-conflict-row")
    assert conflict.status_code == 409
    case_id = accepted.json()["decision_case_id"]

    repository = world.service("M05", "delivery_decisions").repository

    def downgrade(store):
        case = store.cases[case_id]
        ((digest, row),) = case.conflicts.items()
        case.conflicts[digest] = {
            "payload_sha256": row["payload_sha256"], "event_version": row["event_version"],
            "received_at": row["received_at"], "resolved_at": row["resolved_at"],
        }
        return None

    repository.atomic(downgrade)

    pending = client.get(case_url, headers=identity("research-supervisor"))
    assert pending.status_code == 200
    (row,) = pending.json()["conflicts"]
    assert row["resolution_reason"] is None and row["query_state"] is None and row["queried_at"] is None

    stuck = action(client, pending, "retain_original", actor="research-supervisor", reason="理應待查，不應拋 500")
    assert stuck.status_code == 503 and stuck.json()["code"] == "DECISION_CONFLICT_CONTENT_MISSING"
    assert stuck.json()["retryable"] is True

    restored = post_event(client, {**event, "event_version": 2, "rationale": "異內容"}, key="legacy-conflict-row")
    assert restored.status_code == 409
    recovered_pending = client.get(case_url, headers=identity("research-supervisor"))
    resolved = action(
        client, recovered_pending, "retain_original", actor="research-supervisor",
        reason="內容已補回，核對後維持原版",
    )
    assert resolved.status_code == 200 and not resolved.json()["conflict_pending"]


def test_replayed_action_receipt_missing_source_block_is_backfilled(platform):
    """Codex reopen round 2, finding 4: replaying an action receipt persisted
    before `source_block` existed must still satisfy the current closed
    response contract -- backfilled, not simply omitted.
    """
    client, world = platform
    event = event_from(client, "model")
    accepted = post_event(client, event, key="legacy-receipt-replay")
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"
    record = client.get(case_url, headers=identity())
    taken = action(client, record, "take", key="legacy-receipt-take")
    assert taken.status_code == 200

    repository = world.service("M05", "delivery_decisions").repository

    def downgrade(store):
        for receipt_key, (fingerprint, value) in list(store.receipts.items()):
            if receipt_key[2] == "legacy-receipt-take":
                value.pop("source_block", None)
                store.receipts[receipt_key] = (fingerprint, value)
        return None

    repository.atomic(downgrade)

    replayed = action(client, record, "take", key="legacy-receipt-take")
    assert replayed.status_code == 200
    assert replayed.json()["source_block"] is None


def test_responses_satisfy_the_closed_decision_case_and_page_contracts(platform):
    """Codex reopen round 2, finding 4: http.py only validates the two
    REQUEST schemas; this closes the gap experimentally by validating actual
    GET/act/List responses -- including the new queried_at field and a
    model-source withdrawal reason -- against the regenerated closed
    contract (api/openapi.yaml, built from api/build_contracts.py).
    """
    import yaml
    from jsonschema import Draft202012Validator, FormatChecker

    from longhao_platform.contracts import ROOT

    with (ROOT / "api/openapi.yaml").open(encoding="utf-8") as file:
        schemas = yaml.safe_load(file)["components"]["schemas"]
    validators = {
        name: Draft202012Validator(
            {"$ref": f"#/components/schemas/{name}", "components": {"schemas": schemas}},
            format_checker=FormatChecker(),
        )
        for name in ("DecisionCase", "DecisionInboxPage")
    }

    client, world = platform
    event = event_from(client, "model")
    accepted = post_event(client, event, key="contract-regression")
    case_url = f"{CASES}/{accepted.json()['decision_case_id']}"
    conflict = post_event(client, {**event, "event_version": 2, "rationale": "異內容"}, key="contract-regression")
    assert conflict.status_code == 409
    detail = client.get(case_url, headers=identity("research-supervisor")).json()
    assert list(validators["DecisionCase"].iter_errors(detail)) == []

    page = client.get(CASES, params={"portfolio_kind": "model"}, headers=identity("research-supervisor")).json()
    assert list(validators["DecisionInboxPage"].iter_errors(page)) == []

    # A separate, conflict-free case for the withdrawal reason -- `case_url`
    # above is permanently conflict_pending and only retain_original stays
    # available on it, which is not what this withdrawal check exercises.
    intake = world.service("M05", "delivery_decisions").intake
    other_event = {**event, "event_id": str(uuid4())}
    other_accepted = post_event(client, other_event, key="contract-regression-withdrawn")
    other_case_url = f"{CASES}/{other_accepted.json()['decision_case_id']}"
    source_key = (world.tenant_id, event["portfolio"]["portfolio_ref"])
    removed = intake._sources.pop(source_key)
    try:
        record = client.get(other_case_url, headers=identity())
        blocked = action(client, record, "take")
        assert blocked.status_code == 409 and blocked.json()["code"] == "DECISION_SOURCE_WITHDRAWN"
    finally:
        intake._sources[source_key] = removed
    withdrawn_detail = client.get(other_case_url, headers=identity()).json()
    assert list(validators["DecisionCase"].iter_errors(withdrawn_detail)) == []
