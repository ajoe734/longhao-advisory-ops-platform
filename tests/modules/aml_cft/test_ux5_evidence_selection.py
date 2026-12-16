"""Backend contract for UX5-AML-DEV-2: add_aml_case_action/decide_aml_case only
ever record restricted evidence an officer or supervisor explicitly cited in
the request body. The real FastAPI app, route and AmlCftService (not a
reimplementation) decide what is recorded; this file locks in the
tenant-scoped authorization and required-evidence validation that the
frontend's explicit EvidenceSelection (apps/admin's AmlCaseScreen) depends on,
so an existing asset can never be substituted for the one actually selected.
"""
from uuid import uuid4

from longhao_platform.synthetic_seed import onboard_customer
from qa.test_ux_v4_aml import auth, post_callback, scenario  # noqa: F401


def _restricted_case(s, config, member="member-a"):
    review = onboard_customer(s, config, member, "合成待查案主", "+886900000299", stop_after="screening")
    post_callback(s, review["screening_id"], "possible_match")
    queue = s.call("aml-officer", "GET", f"/aml/cases?reference={review['application_id']}").body
    return queue["items"][0]["id"]


def _investigation_body(asset_id, action="record_investigation"):
    return {"action": action, "reason_code": f"synthetic_{action}", "restricted_note_asset_id": asset_id}


def _escalate(s, config):
    case_id = _restricted_case(s, config)
    path = f"/aml/cases/{case_id}"
    version = s.call("aml-officer", "GET", path).body["version"]
    note = s.asset(f"note-{uuid4()}", content="合成移交證據", classification="aml_restricted")
    s.call("aml-officer", "POST", f"{path}/actions", _investigation_body(note.asset_id, "escalate"), etag=f'"{version}"')
    return path, version + 1


def test_decision_records_exactly_the_explicitly_selected_evidence_not_any_existing_asset(scenario):
    s, config = scenario
    path, decide_version = _escalate(s, config)

    other_existing = s.asset(f"other-{uuid4()}", content="同租戶另一筆既有證據", classification="aml_restricted")
    chosen = s.asset(f"chosen-{uuid4()}", content="本次核決明確選取的證據", classification="aml_restricted")
    committed = s.call("aml-supervisor", "POST", f"{path}/decision", {
        "decision": "approve", "risk_level": "standard", "reason_code": "synthetic_approve",
        "restricted_evidence_ids": [chosen.asset_id],
    }, etag=f'"{decide_version}"').body
    assert committed["decision"] == "approved"

    current = s.call("aml-officer", "GET", path).body
    assert chosen.asset_id in current["restricted_evidence_ids"]
    assert other_existing.asset_id not in current["restricted_evidence_ids"]
    decision_action = next(row for row in current["actions"] if row["action"] == "decision_approve")
    assert decision_action["note_asset_id"] == chosen.asset_id


def test_decision_can_cite_multiple_explicitly_selected_evidence_assets(scenario):
    s, config = scenario
    path, decide_version = _escalate(s, config)

    first = s.asset(f"first-{uuid4()}", content="核決證據一", classification="aml_restricted")
    second = s.asset(f"second-{uuid4()}", content="核決證據二", classification="aml_restricted")
    s.call("aml-supervisor", "POST", f"{path}/decision", {
        "decision": "approve", "risk_level": "standard", "reason_code": "synthetic_multi",
        "restricted_evidence_ids": [first.asset_id, second.asset_id],
    }, etag=f'"{decide_version}"')

    current = s.call("aml-officer", "GET", path).body
    assert first.asset_id in current["restricted_evidence_ids"]
    assert second.asset_id in current["restricted_evidence_ids"]


def test_an_evidence_id_outside_this_tenants_store_is_rejected_and_nothing_is_recorded(scenario):
    # AmlCftService.add_aml_case_action validates restricted_note_asset_id with
    # self.evidence.exists(context.tenant_id, asset_id): an id never registered
    # for this tenant (e.g. one that only exists, if at all, under a different
    # tenant's asset store) is indistinguishable from a foreign/cross-tenant
    # asset and must be refused the same way, recording nothing.
    s, config = scenario
    case_id = _restricted_case(s, config)
    path = f"/aml/cases/{case_id}"
    version = s.call("aml-officer", "GET", path).body["version"]
    never_registered = str(uuid4())

    blocked = s.call("aml-officer", "POST", f"{path}/actions",
                      _investigation_body(never_registered), etag=f'"{version}"', expect=(422,))
    assert blocked.body["code"] == "evidence_not_found"

    current = s.call("aml-officer", "GET", path).body
    assert current["version"] == version
    assert current["actions"] == []
    assert never_registered not in str(current)


def test_decision_rejects_an_evidence_id_outside_this_tenants_store_even_with_valid_supervisor_authority(scenario):
    s, config = scenario
    path, decide_version = _escalate(s, config)
    never_registered = str(uuid4())

    blocked = s.call("aml-supervisor", "POST", f"{path}/decision", {
        "decision": "approve", "risk_level": "standard", "reason_code": "synthetic_cross_tenant",
        "restricted_evidence_ids": [never_registered],
    }, etag=f'"{decide_version}"', expect=(422,))
    assert blocked.body["code"] == "evidence_not_found"

    current = s.call("aml-supervisor", "GET", path).body
    assert current["version"] == decide_version
    assert all(row["action"] != "decision_approve" for row in current["actions"])


def test_missing_required_evidence_fields_are_rejected_and_record_nothing(scenario):
    s, config = scenario
    path, decide_version = _escalate(s, config)
    version = decide_version - 1

    no_note = s.client.post(
        f"/api/v1{path}/actions",
        json={"action": "record_investigation", "reason_code": "synthetic_missing_note"},
        headers={**auth("aml-officer"), "If-Match": f'"{version}"', "Idempotency-Key": f"missing-note-{uuid4()}"},
    )
    assert no_note.status_code in (400, 422)

    empty_evidence = s.client.post(
        f"/api/v1{path}/decision",
        json={"decision": "approve", "risk_level": "standard", "reason_code": "synthetic_empty",
              "restricted_evidence_ids": []},
        headers={**auth("aml-supervisor"), "If-Match": f'"{decide_version}"', "Idempotency-Key": f"empty-evidence-{uuid4()}"},
    )
    assert empty_evidence.status_code in (400, 422)

    current = s.call("aml-officer", "GET", path).body
    assert current["version"] == decide_version
    assert all(row["action"] != "decision_approve" for row in current["actions"])


def test_original_note_receipt_requires_the_submitting_role_and_tenant(scenario):
    s, config = scenario
    path = f"/aml/cases/{_restricted_case(s, config)}"
    case = s.call("aml-officer", "GET", path)
    note = case.body["screenings"][0]["result_asset_id"]
    assert note in case.body["restricted_evidence_ids"]
    assert any(row["asset_id"] == note and row["text"] for row in case.body["evidence_previews"])
    body = _investigation_body(note)
    headers = {"If-Match": case.etag, "Idempotency-Key": f"ui-note:{uuid4()}"}

    def post(persona, *, other_tenant=False):
        return s.client.post(f"/api/v1{path}/actions", json=body,
                             headers={**auth(persona, other_tenant=other_tenant), **headers})

    committed = post("aml-officer")
    assert committed.status_code == 200
    denied = post("aml-supervisor")
    assert denied.status_code == 403
    foreign = post("aml-officer", other_tenant=True)
    assert foreign.status_code == 422 and foreign.json()["code"] == "evidence_not_found"
    for response in (denied, foreign):
        assert response.headers.get("Idempotency-Replayed") != "true"
        assert note not in response.text

    replay = post("aml-officer")
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == committed.json()
    current = s.call("aml-officer", "GET", path).body
    assert current["version"] == case.body["version"] + 1
    assert [row["note_asset_id"] for row in current["actions"]] == [note]


def test_decision_replays_only_the_original_ordered_case_references_in_the_original_tenant(scenario):
    s, config = scenario
    path, version = _escalate(s, config)
    case = s.call("aml-supervisor", "GET", path)
    ids = [case.body["actions"][0]["note_asset_id"], case.body["screenings"][0]["result_asset_id"]]
    assert len(set(ids)) == 2
    assert set(ids) == set(case.body["restricted_evidence_ids"])
    assert set(ids) == {row["asset_id"] for row in case.body["evidence_previews"] if row["text"]}
    headers = {"If-Match": case.etag, "Idempotency-Key": f"ui-multi:{uuid4()}"}

    def post(evidence, *, other_tenant=False):
        body = {"decision": "approve", "risk_level": "standard", "reason_code": "synthetic_multi",
                "restricted_evidence_ids": evidence}
        return s.client.post(f"/api/v1{path}/decision", json=body,
                             headers={**auth("aml-supervisor", other_tenant=other_tenant), **headers})

    committed = post(ids)
    assert committed.status_code == 200
    foreign = post(ids, other_tenant=True)
    assert foreign.status_code == 422 and foreign.json()["code"] == "evidence_not_found"
    assert not any(asset in foreign.text for asset in ids)
    modified = post(ids[::-1])
    assert modified.status_code == 409 and modified.json()["code"] == "idempotency_conflict"
    replay = post(ids)
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == committed.json()
    current = s.call("aml-supervisor", "GET", path).body
    assert current["version"] == version + 1
    assert [row["note_asset_id"] for row in current["actions"] if row["action"] == "decision_approve"] == [ids[0]]
