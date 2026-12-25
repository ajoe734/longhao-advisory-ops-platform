"""Regression and negative-path verification for UX5-DECISION-DEV-11 (G6).

Verifies that DecisionIntake.verify_evidence identifies exact failing asset IDs,
source times and referenced decision metadata on formal HTTP and service entry
points without adding legacy duplicate paths, breaking OpenAPI bounds, or
weakening authorization, version concurrency or idempotency guarantees.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[3]
for entry in (str(ROOT / "apps" / "api" / "src"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from longhao_platform.types import PlatformError, utc_now  # noqa: E402
from qa.test_ux_v4_decision import action, event_from, identity, platform, post_event  # noqa: E402
from qa.test_ux_v4_research import workspace  # noqa: E402
from tests.modules.decision.test_ux5_subflow_behavior import (  # noqa: E402
    ANALYST_ID,
    SUPERVISOR,
    assign,
    commit,
    effects,
    fresh_evidence,
    problem,
    read,
    receive,
    refuse,
    replay,
    review_path,
)

OLD_GENERIC_DETAIL = "證據重複、不存在、雜湊不符或超出 Portfolio 範圍。"
PROBLEM_DETAIL_MAX_LENGTH = 2000


def _assert_detail_identifies(
    detail: str,
    event: dict,
    *,
    asset_ids: list[str],
    omitted_ids: list[str] = (),
    decision_case_id: str | None = None,
) -> None:
    assert OLD_GENERIC_DETAIL not in detail
    assert len(detail) <= PROBLEM_DETAIL_MAX_LENGTH
    for asset_id in asset_ids:
        assert asset_id in detail, f"missing asset_id {asset_id} in {detail!r}"
    for asset_id in omitted_ids:
        assert asset_id not in detail, f"unexpected valid asset_id {asset_id} in {detail!r}"
    assert f"data_at={event['data_at']}" in detail
    assert f"decided_at={event['decided_at']}" in detail
    assert f"event_id={event['event_id']}" in detail
    assert f"event_version={event['event_version']}" in detail
    assert f"portfolio_ref={event['portfolio']['portfolio_ref']}" in detail
    if decision_case_id is not None:
        assert f"decision_case_id={decision_case_id}" in detail


def _with_header(record, etag: str):
    """Clone a response-like wrapper with an explicit If-Match header for stale-version tests."""
    class _Record:
        def __init__(self, body, headers):
            self._body = body
            self.headers = headers

        def json(self):
            return self._body

    return _Record(record.json(), {**dict(record.headers), "etag": etag})


def test_g6_take_refusal_identifies_missing_evidence_and_recovers_with_exact_effects(platform):
    client, world = platform
    event = event_from(client, "model")
    accepted = receive(client, world, event)
    case_id = accepted["decision_case_id"]
    record = read(client, case_id)
    asset_id = event["evidence"][0]["asset_id"]
    saved_asset = world.assets.pop(asset_id)

    take_key = f"g6-take:{uuid4()}"
    with effects(world):
        refused = action(client, record, "take", key=take_key)
    problem(refused, 422, "DECISION_EVIDENCE_INVALID")
    _assert_detail_identifies(
        refused.json()["detail"], event, asset_ids=[asset_id], decision_case_id=case_id,
    )
    after_refusal = read(client, case_id).json()
    assert (after_refusal["version"], after_refusal["state"], after_refusal["source_block"]) == (
        1, "received", None,
    )

    world.assets[asset_id] = saved_asset
    taken = commit(client, world, record, "take", key=take_key)
    assert (taken.json()["version"], taken.json()["state"], taken.json()["owner_actor_id"]) == (
        2, "opened", ANALYST_ID,
    )
    audits = [
        row for row in world.service("M05", "delivery_decisions").repository.snapshot().audit_events
        if row["decision_case_id"] == case_id
    ]
    assert [row["action"] for row in audits] == ["receive", "take"]
    assert audits[-1]["version"] == 2
    assert audits[-1]["actor_id"] == ANALYST_ID

    # Re-sending the same command with the original key and version replays even if evidence vanishes later.
    del world.assets[asset_id]
    replay(client, world, record, "take", take_key, taken)


def test_g6_multiple_evidence_reports_all_missing_ids_and_omits_valid_ids(platform):
    client, world = platform
    event = event_from(client, "model")
    valid_ref = event["evidence"][0]
    missing_1 = fresh_evidence(world, "g6-missing-1")
    missing_2 = fresh_evidence(world, "g6-missing-2")
    event["evidence"] = [valid_ref, missing_1, missing_2]

    accepted = receive(client, world, event)
    case_id = accepted["decision_case_id"]
    record = read(client, case_id)

    saved_1 = world.assets.pop(missing_1["asset_id"])
    saved_2 = world.assets.pop(missing_2["asset_id"])
    with effects(world):
        refused_both = action(client, record, "take")
    problem(refused_both, 422, "DECISION_EVIDENCE_INVALID")
    detail_both = refused_both.json()["detail"]
    _assert_detail_identifies(
        detail_both,
        event,
        asset_ids=[missing_1["asset_id"], missing_2["asset_id"]],
        omitted_ids=[valid_ref["asset_id"]],
        decision_case_id=case_id,
    )
    assert detail_both.index(missing_1["asset_id"]) < detail_both.index(missing_2["asset_id"])

    world.assets[missing_1["asset_id"]] = saved_1
    with effects(world):
        refused_one = action(client, record, "take")
    problem(refused_one, 422, "DECISION_EVIDENCE_INVALID")
    _assert_detail_identifies(
        refused_one.json()["detail"],
        event,
        asset_ids=[missing_2["asset_id"]],
        omitted_ids=[valid_ref["asset_id"], missing_1["asset_id"]],
        decision_case_id=case_id,
    )

    world.assets[missing_2["asset_id"]] = saved_2
    taken = commit(client, world, record, "take")
    assert (taken.json()["version"], taken.json()["state"]) == (2, "opened")


def test_g6_handoff_action_identifies_missing_evidence_with_zero_handoff_side_effects(platform):
    client, world = platform
    event = event_from(client, "model")
    accepted = receive(client, world, event)
    case_id = accepted["decision_case_id"]
    taken = commit(client, world, read(client, case_id), "take")
    asset_id = event["evidence"][0]["asset_id"]
    saved_asset = world.assets.pop(asset_id)

    handoff_key = f"g6-supplement:{uuid4()}"
    with effects(world):
        refused = action(client, taken, "supplement", key=handoff_key)
    problem(refused, 422, "DECISION_EVIDENCE_INVALID")
    _assert_detail_identifies(
        refused.json()["detail"], event, asset_ids=[asset_id], decision_case_id=case_id,
    )
    unchanged = read(client, case_id).json()
    assert (unchanged["version"], unchanged["state"], unchanged["review_case_id"]) == (2, "opened", None)

    world.assets[asset_id] = saved_asset
    handed = commit(client, world, taken, "supplement", key=handoff_key, handoff=True)
    assert (handed.json()["version"], handed.json()["state"]) == (3, "handed_off")
    assert handed.json()["candidate_id"] and handed.json()["review_case_id"]
    replay(client, world, taken, "supplement", handoff_key, handed)


def test_g6_intake_duplicate_mismatched_hash_and_duplicate_resend(platform, monkeypatch):
    client, world = platform
    inbox = world.service("M05", "delivery_decisions")
    event = event_from(client, "model")
    valid_ref = event["evidence"][0]
    second_ref = fresh_evidence(world, "g6-intake-second")

    # Duplicate asset_id must short-circuit before calling _evidence_exists.
    dup_event = {**deepcopy(event), "event_id": str(uuid4()), "evidence": [valid_ref, valid_ref]}
    called: list[str] = []
    real_exists = inbox.intake._evidence_exists

    def tracking_exists(source, ref):
        called.append(ref["asset_id"])
        return real_exists(source, ref)

    with monkeypatch.context() as patch:
        patch.setattr(inbox.intake, "_evidence_exists", tracking_exists)
        with effects(world, audits=1, quarantine=1):
            dup_resp = post_event(client, dup_event)
    problem(dup_resp, 422, "DECISION_EVIDENCE_INVALID")
    assert called == []
    _assert_detail_identifies(dup_resp.json()["detail"], dup_event, asset_ids=[valid_ref["asset_id"]])
    assert "重複" in dup_resp.json()["detail"]

    # Mismatched sha256 on one of two assets lists only the bad asset_id.
    bad_ref = {**second_ref, "sha256": "0" * 64}
    mismatch_event = {**deepcopy(event), "event_id": str(uuid4()), "evidence": [valid_ref, bad_ref]}
    with effects(world, audits=1, quarantine=1):
        mismatch_resp = post_event(client, mismatch_event)
    problem(mismatch_resp, 422, "DECISION_EVIDENCE_INVALID")
    _assert_detail_identifies(
        mismatch_resp.json()["detail"],
        mismatch_event,
        asset_ids=[second_ref["asset_id"]],
        omitted_ids=[valid_ref["asset_id"]],
    )

    # Identical event resend with same Idempotency-Key creates no duplicate records.
    valid_event = {**deepcopy(event), "event_id": str(uuid4()), "evidence": [valid_ref, second_ref]}
    intake_key = f"g6-intake:{uuid4()}"
    accepted = receive(client, world, valid_event, key=intake_key)
    with effects(world):
        repeated = post_event(client, valid_event, key=intake_key)
    assert repeated.status_code == 202
    assert repeated.headers["idempotency-replayed"] == "true"
    assert repeated.json() == {**accepted, "status": "duplicate"}


def test_g6_authorization_and_stale_version_fail_before_evidence_check_without_leak(platform):
    client, world = platform
    event = event_from(client, "model")
    accepted = receive(client, world, event)
    case_id = accepted["decision_case_id"]
    record = read(client, case_id)
    asset_id = event["evidence"][0]["asset_id"]
    saved_asset = world.assets.pop(asset_id)

    for unauthorized in ("sales", "analyst-reviewer"):
        with effects(world):
            denied = action(client, record, "take", actor=unauthorized)
        problem(denied, 403, "DECISION_ACCESS_DENIED")
        assert asset_id not in denied.text

    world.assets[asset_id] = saved_asset
    taken = commit(client, world, record, "take")
    del world.assets[asset_id]

    with effects(world):
        not_owner = action(client, taken, "supplement", actor="analyst-2")
    problem(not_owner, 403, "DECISION_CASE_OWNER_REQUIRED")
    assert asset_id not in not_owner.text

    with effects(world):
        not_supervisor = action(client, taken, "assign_research", analyst_id=ANALYST_ID)
    problem(not_supervisor, 403, "DECISION_SUPERVISOR_REQUIRED")
    assert asset_id not in not_supervisor.text

    stale = _with_header(taken, '"1"')
    with effects(world):
        stale_resp = action(client, stale, "supplement")
    problem(stale_resp, 412, "DECISION_VERSION_STALE")
    assert asset_id not in stale_resp.text

    with effects(world):
        missing_resp = action(client, taken, "supplement")
    problem(missing_resp, 422, "DECISION_EVIDENCE_INVALID")
    _assert_detail_identifies(
        missing_resp.json()["detail"], event, asset_ids=[asset_id], decision_case_id=case_id,
    )


def test_g6_transient_evidence_lookup_error_preserves_retryable_503_and_recovers(platform, monkeypatch):
    client, world = platform
    inbox = world.service("M05", "delivery_decisions")
    event = event_from(client, "model")
    accepted = receive(client, world, event)
    case_id = accepted["decision_case_id"]
    record = read(client, case_id)

    def timeout(_source, _ref):
        raise TimeoutError("synthetic evidence adapter timeout")

    with monkeypatch.context() as patch:
        patch.setattr(inbox.intake, "_evidence_exists", timeout)
        with effects(world, audits=1, events=1):
            unknown = action(client, record, "take")
    problem(unknown, 503, "DECISION_SOURCE_QUERY_UNKNOWN")
    assert unknown.json()["retryable"] is True
    blocked = read(client, case_id)
    assert blocked.json()["version"] == 2
    assert blocked.json()["source_block"]["reason_code"] == "DECISION_SOURCE_QUERY_UNKNOWN"
    assert blocked.json()["source_block"]["resolved_at"] is None

    taken = commit(client, world, blocked, "take")
    assert (taken.json()["version"], taken.json()["state"]) == (3, "opened")
    assert taken.json()["source_block"]["resolved_at"] is not None


def test_g6_member_authorize_research_and_verify_evidence_boundaries(platform):
    client, world = platform
    inbox = world.service("M05", "delivery_decisions")
    event = event_from(client, "member")
    accepted = receive(client, world, event)
    case_id = accepted["decision_case_id"]
    taken = commit(client, world, read(client, case_id), "take")
    handed = commit(client, world, taken, "supplement", handoff=True)
    assigned = assign(client, world, handed)
    case = inbox.repository.read(lambda store: store.cases[case_id])
    asset_id = event["evidence"][0]["asset_id"]
    saved_asset = world.assets.pop(asset_id)

    with pytest.raises(PlatformError) as direct_exc:
        inbox.intake.authorize_research(
            case.source, case.event, utc_now(), ANALYST_ID, ANALYST_ID, decision_case_id=case.id,
        )
    assert (direct_exc.value.status, direct_exc.value.code) == (422, "DECISION_EVIDENCE_INVALID")
    _assert_detail_identifies(
        direct_exc.value.detail, event, asset_ids=[asset_id], decision_case_id=case.id,
    )

    port = world.service("M05", "decision_research_read")
    with pytest.raises(PlatformError) as port_exc:
        port.get_case_for_review(
            world.tenant_id, assigned.json()["review_case_id"], member_access=(ANALYST_ID, ANALYST_ID),
        )
    assert (port_exc.value.status, port_exc.value.code) == (422, "DECISION_EVIDENCE_INVALID")
    _assert_detail_identifies(port_exc.value.detail, event, asset_ids=[asset_id])

    # ResearchWorkbench masks member PlatformError as 404; restoring evidence re-opens access.
    assert workspace(client, review_path(assigned)).status_code == 404
    world.assets[asset_id] = saved_asset
    assert workspace(client, review_path(assigned)).status_code == 200

    # Direct verify_evidence boundaries: empty evidence list and long-list detail truncation.
    empty_event = {**deepcopy(event), "evidence": []}
    with pytest.raises(PlatformError) as empty_exc:
        inbox.intake.verify_evidence(case.source, empty_event, decision_case_id=case.id)
    assert (empty_exc.value.status, empty_exc.value.code) == (422, "DECISION_EVIDENCE_INVALID")
    assert "（未提供證據）" in empty_exc.value.detail
    _assert_detail_identifies(
        empty_exc.value.detail, empty_event, asset_ids=[], decision_case_id=case.id,
    )

    many_refs = [{"asset_id": str(uuid4()), "sha256": "0" * 64} for _ in range(60)]
    many_event = {**deepcopy(event), "evidence": many_refs}
    with pytest.raises(PlatformError) as many_exc:
        inbox.intake.verify_evidence(case.source, many_event, decision_case_id=case.id)
    assert (many_exc.value.status, many_exc.value.code) == (422, "DECISION_EVIDENCE_INVALID")
    assert len(many_exc.value.detail) <= PROBLEM_DETAIL_MAX_LENGTH
    assert f" ...（共 {len(many_refs)} 筆）" in many_exc.value.detail
    _assert_detail_identifies(
        many_exc.value.detail, many_event, asset_ids=[many_refs[0]["asset_id"]], decision_case_id=case.id,
    )
