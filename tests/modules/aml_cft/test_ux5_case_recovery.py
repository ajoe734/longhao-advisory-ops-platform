"""Backend invariants the UX5-AML-DEV frontend recovery (apps/admin's AmlCaseScreen
in Screens.tsx) depends on: resubmitting an add_aml_case_action/decide_aml_case
command with the SAME Idempotency-Key after evidence validation replays the committed outcome,
even against a stale If-Match version, while a DIFFERENT key for what looks
like the same intent is a genuinely new command with its own action record.
History has no command key. Only the original POST receipt confirms success.
"""
from uuid import uuid4

from longhao_platform.synthetic_seed import onboard_customer
from modules.aml_cft.ports import FakeEvidenceStore
from qa.test_ux_v4_aml import auth, post_callback, scenario  # noqa: F401 (scenario is a fixture)


def _restricted_case(s, config, member="member-a"):
    review = onboard_customer(s, config, member, "合成待查案主", "+886900000199", stop_after="screening")
    post_callback(s, review["screening_id"], "possible_match")
    queue = s.call("aml-officer", "GET", f"/aml/cases?reference={review['application_id']}").body
    return queue["items"][0]["id"]


def _investigation_body(asset_id, action="record_investigation"):
    return {"action": action, "reason_code": f"synthetic_{action}", "restricted_note_asset_id": asset_id}


def _raw_post(s, persona, path, body, *, version, key):
    return s.client.post(f"/api/v1{path}", json=body,
                          headers={**auth(persona), "If-Match": f'"{version}"', "Idempotency-Key": key})


def test_same_idempotency_key_replays_the_committed_action_even_against_a_stale_version(scenario, monkeypatch):
    s, config = scenario
    case_id = _restricted_case(s, config)
    path = f"/aml/cases/{case_id}"
    version = s.call("aml-officer", "GET", path).body["version"]
    asset = s.asset(f"evidence-{uuid4()}", content="合成作業證據", classification="aml_restricted")
    key = f"ui-lost:{uuid4()}"
    body = _investigation_body(asset.asset_id)

    committed = _raw_post(s, "aml-officer", f"{path}/actions", body, version=version, key=key)
    assert committed.status_code == 200 and committed.headers["ETag"] == f'"{version + 1}"'
    with monkeypatch.context() as patch:
        patch.setattr(FakeEvidenceStore, "exists", lambda *_: False)
        blocked = _raw_post(s, "aml-officer", f"{path}/actions", body, version=version, key=key)
        assert blocked.status_code == 422 and blocked.json()["code"] == "evidence_not_found"
        assert blocked.json()["retryable"] is False


    # This is exactly what the UI's "重送原請求" sends: it only ever has the
    # version it originally submitted, never the one the server reached.
    stale_retry = _raw_post(s, "aml-officer", f"{path}/actions", body, version=version, key=key)
    assert stale_retry.status_code == 200
    assert stale_retry.headers["Idempotency-Replayed"] == "true"
    assert stale_retry.json() == committed.json()

    current = s.call("aml-officer", "GET", path).body
    assert current["version"] == version + 1
    assert len(current["actions"]) == 1
    recorded = current["actions"][0]
    assert recorded["action"] == "record_investigation"
    assert recorded["note_asset_id"] == asset.asset_id


def test_a_different_key_for_the_same_intent_is_a_genuinely_new_command_not_a_replay(scenario):
    s, config = scenario
    case_id = _restricted_case(s, config)
    path = f"/aml/cases/{case_id}"
    version = s.call("aml-officer", "GET", path).body["version"]
    first_asset = s.asset(f"evidence-{uuid4()}", content="合成作業證據一", classification="aml_restricted")
    second_asset = s.asset(f"evidence-{uuid4()}", content="合成作業證據二", classification="aml_restricted")

    first = s.call("aml-officer", "POST", f"{path}/actions", _investigation_body(first_asset.asset_id),
                    etag=f'"{version}"')
    assert first.etag == f'"{version + 1}"'

    # The UI must never do this unless it has confirmed the first command's
    # fate from the original receipt: the server has no way to tell this
    # apart from a legitimate second, distinct investigation action.
    second = s.call("aml-officer", "POST", f"{path}/actions", _investigation_body(second_asset.asset_id),
                     etag=f'"{version + 1}"')
    assert second.etag == f'"{version + 2}"'

    current = s.call("aml-officer", "GET", path).body
    assert [row["note_asset_id"] for row in current["actions"]] == [first_asset.asset_id, second_asset.asset_id]


def test_412_on_a_fresh_key_reports_the_current_version_for_comparison(scenario):
    s, config = scenario
    case_id = _restricted_case(s, config)
    path = f"/aml/cases/{case_id}"
    version = s.call("aml-officer", "GET", path).body["version"]
    asset = s.asset(f"evidence-{uuid4()}", content="合成作業證據", classification="aml_restricted")
    body = _investigation_body(asset.asset_id)
    s.call("aml-officer", "POST", f"{path}/actions", body, etag=f'"{version}"')

    stale = s.call("aml-officer", "POST", f"{path}/actions", body, etag=f'"{version}"', expect=(412,))
    assert stale.body["code"] == "stale_version"
    assert stale.body["current_version"] == version + 1


def test_decision_actions_are_recorded_under_their_own_code_alongside_investigation_actions(scenario, monkeypatch):
    s, config = scenario
    case_id = _restricted_case(s, config)
    path = f"/aml/cases/{case_id}"
    version = s.call("aml-officer", "GET", path).body["version"]
    investigate_asset = s.asset(f"evidence-{uuid4()}", content="合成調查證據", classification="aml_restricted")
    s.call("aml-officer", "POST", f"{path}/actions", _investigation_body(investigate_asset.asset_id, "escalate"),
           etag=f'"{version}"')

    decide_version = version + 1
    decision_asset = s.asset(f"evidence-{uuid4()}", content="合成核定證據", classification="aml_restricted")
    decision_key = f"ui-decide:{uuid4()}"
    decision_body = {"decision": "approve", "risk_level": "standard", "reason_code": "synthetic_approve",
                      "restricted_evidence_ids": [decision_asset.asset_id]}
    denied = _raw_post(s, "aml-officer", f"{path}/decision", decision_body, version=decide_version, key=decision_key)
    assert denied.status_code == 403
    committed = _raw_post(s, "aml-supervisor", f"{path}/decision", decision_body, version=decide_version, key=decision_key)
    assert committed.status_code == 200
    with monkeypatch.context() as patch:
        patch.setattr(FakeEvidenceStore, "exists", lambda *_: False)
        blocked = _raw_post(s, "aml-supervisor", f"{path}/decision", decision_body, version=decide_version, key=decision_key)
        assert blocked.status_code == 422 and blocked.json()["code"] == "evidence_not_found"
        assert blocked.json()["retryable"] is False

    changed = _raw_post(s, "aml-supervisor", f"{path}/decision", {**decision_body, "risk_level": "high"},
                        version=decide_version, key=decision_key)
    assert changed.status_code == 409 and changed.json()["code"] == "idempotency_conflict"
    replay = _raw_post(s, "aml-supervisor", f"{path}/decision", decision_body, version=decide_version, key=decision_key)
    assert replay.status_code == 200
    assert replay.headers["Idempotency-Replayed"] == "true"

    current = s.call("aml-officer", "GET", path).body
    actions = {row["action"]: row for row in current["actions"]}
    assert len(current["actions"]) == 2
    assert actions["escalate"]["note_asset_id"] == investigate_asset.asset_id
    assert actions["decision_approve"]["note_asset_id"] == decision_asset.asset_id
    assert replay.json() == committed.json()
    assert current["version"] == decide_version + 1
    assert actions["escalate"]["actor_id"] != actions["decision_approve"]["actor_id"]
    summary = s.call("sales", "GET", f"/aml/check-statuses?application_id={current['application_id']}").body
    assert summary["items"][0]["status"] == "approved"
    for restricted in (case_id, investigate_asset.asset_id, decision_asset.asset_id, "synthetic_approve"):
        assert restricted not in str(summary)
