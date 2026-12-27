"""UC-18-C-E02 (G10) regression tests through mounted HTTP routes and synthetic providers.

Does not connect to PostgreSQL directly. All identities, assets, policy text and receipts
are synthetic test fixtures. No formal filing deadline, retention period or approval tier
is defined here.
"""
from __future__ import annotations

import copy
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID as TENANT
from modules.compliance import policy
from modules.compliance.service import POLICY_DECIDE, PROPOSE, USE
from qa.test_ux_v4_compliance import (
    AUDITOR,
    MARKETING,
    REVIEWER,
    SUPERVISOR,
    asset,
    checked,
    draft,
    platform,
    policy_assessment,
    problem,
    read,
    schemas,
    target,
    use,
    write,
)
from tests.modules.compliance.test_ux5_policy_applicability import SCOPE, versions

ALL_DOCUMENTS = tuple(policy.DOCUMENTS)


def _lookup(client, proof: dict, marker: str = MARKETING, status: int = 200) -> dict:
    response = client.post(
        "/api/v1/compliance/command-receipts:lookup",
        json=proof,
        headers={"Authorization": f"Bearer synthetic-{marker}"},
    )
    assert response.status_code == status, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def _counts(runtime) -> tuple[int, int, int, int]:
    audits = runtime.store.audits()
    success = sum(1 for row in audits if row.outcome == "success")
    denied = sum(1 for row in audits if row.outcome == "denied")
    outbox = len(runtime.store.outbox())
    receipts = len(runtime.store._receipts)
    return success, receipts, outbox, denied


def _delta(runtime, before: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    after = _counts(runtime)
    return tuple(now - then for now, then in zip(after, before))


def _proposal(client, document: str, *, actor: str = REVIEWER, filing: bool = True, **overrides) -> dict:
    tag = uuid4()
    body = {
        **policy_assessment(),
        "service_scope": SCOPE,
        "document": document,
        "change_summary": f"合成修訂 {document} {tag}",
        "applicability": "合成新訂閱",
        "system_impact": "合成過渡說明：舊約沿用原版。",
        "filing_note": "合成送件紀錄",
        "document_asset_id": asset(client, f"合成制度文件 {document} {tag}", actor)["asset_id"],
        "training_asset_id": asset(client, f"合成訓練證據 {document} {tag}", actor)["asset_id"],
        "filing_receipt_asset_id": (
            asset(client, f"合成申報回執 {document} {tag}", actor)["asset_id"] if filing else None
        ),
        "transition": {"existing_contracts": "合成過渡：舊約沿用原版。", "in_flight_cases": "合成過渡：依送件時版本。"},
    }
    body.update(overrides)
    return body


def _decision_body(client, row: dict, document: str, action: str, *, actor: str = SUPERVISOR, **overrides) -> dict:
    body = {
        "service_scope": SCOPE,
        "document": document,
        **target(row),
        "decision": action,
        "reason": f"合成覆核決定 {action}",
        "evidence_asset_id": asset(client, f"合成覆核依據 {document} {action} {uuid4()}", actor)["asset_id"],
    }
    body.update(overrides)
    return body


def _board(client, schemas, actor: str = REVIEWER) -> dict:
    return checked(read(client, "/policies", actor), 200, schemas, "CompliancePolicyBoard")


def _gates_closed(client) -> bool:
    gates = read(client, "/service-gates", "entitlement-service").json()["items"]
    return [
        (item["company_status"], item["customer_display_allowed"], item["service_activation_allowed"])
        for item in gates
    ] == [("TBD", False, False)] * 2


def _enact_docs(client, runtime, schemas, docs) -> dict:
    board = _board(client, schemas)
    for doc in docs:
        body = _proposal(client, doc)
        board = checked(
            write(client, "/policies/versions", body, REVIEWER, version=board["version"]),
            201, schemas, "CompliancePolicyBoard",
        )
        row = versions(board, doc)[-1]
        d_body = _decision_body(client, row, doc, "approve")
        board = checked(
            write(client, "/policies/decisions", d_body, SUPERVISOR, version=board["version"]),
            200, schemas, "CompliancePolicyBoard",
        )
    return board


def _approved_material(client, schemas) -> tuple[dict, dict]:
    created = checked(write(client, "/materials", draft(client, "合成新服務素材", scope=SCOPE)), 201, schemas, "ComplianceMaterial")
    path = f"/materials/{created['id']}"
    row = created["versions"][0]
    submitted = checked(write(client, f"{path}/submissions", target(row), MARKETING, version=1), 200, schemas, "ComplianceMaterial")
    approved = checked(
        write(client, f"{path}/decisions", {
            **target(row), "decision": "approve", "reason": "合成核准",
            "evidence_asset_id": asset(client, f"合成素材核准 {uuid4()}", REVIEWER)["asset_id"],
        }, REVIEWER, version=submitted["version"]),
        200, schemas, "ComplianceMaterial",
    )
    return approved, approved["versions"][0]


def _cited_revisions(material_view: dict) -> dict[str, int]:
    return {ref["document"]: ref["revision"] for ref in material_view["uses"][-1]["policy_versions"]}


def test_an_approval_without_its_filing_receipt_waits_until_supplemented(platform, schemas):
    client, runtime = platform
    *ready_docs, last_doc = ALL_DOCUMENTS
    board = _enact_docs(client, runtime, schemas, ready_docs)
    mat, mat_row = _approved_material(client, schemas)
    mat_path = f"/materials/{mat['id']}"

    incomplete_proposal = _proposal(client, last_doc, filing=False)
    before = _counts(runtime)
    board_v = board["version"]
    board = checked(
        write(client, "/policies/versions", incomplete_proposal, REVIEWER, version=board_v),
        201, schemas, "CompliancePolicyBoard",
    )
    assert _delta(runtime, before) == (1, 1, 1, 0)
    assert board["version"] == board_v + 1
    submitted_row = versions(board, last_doc)[-1]
    assert submitted_row["state"] == "submitted"
    assert submitted_row["filing_receipt"] is None
    assert submitted_row["effective_at"] is None

    # Approving without filing_receipt records the decision, but the rules stay unapplied.
    approve_body = _decision_body(client, submitted_row, last_doc, "approve")
    before = _counts(runtime)
    board = checked(
        write(client, "/policies/decisions", approve_body, SUPERVISOR, version=board["version"]),
        200, schemas, "CompliancePolicyBoard",
    )
    assert _delta(runtime, before) == (1, 1, 1, 0)
    pending = versions(board, last_doc)[-1]
    assert (pending["state"], pending["effective_at"]) == ("pending_effective", None)
    assert [(row["document"], row["code"]) for row in board["open_items"]] == [(last_doc, "filing_receipt")]

    def still_blocked():
        assert USE not in read(client, mat_path, MARKETING).json()["allowed_actions"]
        problem(
            write(client, f"{mat_path}/uses", use(client, mat_row), MARKETING, version=mat["version"]),
            409, "COMPLIANCE_POLICY_REVIEW_REQUIRED",
        )
        assert _gates_closed(client)

    def activation() -> dict:
        return {"service_scope": SCOPE, "document": last_doc, **target(pending), "reason": "合成生效查核",
                "evidence_asset_id": asset(client, f"合成生效查核 {uuid4()}", SUPERVISOR)["asset_id"]}

    still_blocked()
    before = _counts(runtime)
    problem(write(client, "/policies/activations", activation(), SUPERVISOR, version=board["version"]),
            409, "COMPLIANCE_POLICY_PREREQUISITE_MISSING")
    # Neither an existing attachment nor an empty supplement can stand for the receipt.
    supplement = {"service_scope": SCOPE, "document": last_doc, **target(pending), "note": "合成申報回執補件",
                  "training_asset_id": None, "filing_receipt_asset_id": incomplete_proposal["training_asset_id"]}
    problem(write(client, "/policies/supplements", supplement, REVIEWER, version=board["version"]),
            422, "COMPLIANCE_POLICY_EVIDENCE_REUSED")
    problem(write(client, "/policies/supplements", {**supplement, "filing_receipt_asset_id": None}, REVIEWER,
                  version=board["version"]), 422, "COMPLIANCE_POLICY_EVIDENCE_REQUIRED")
    assert _delta(runtime, before) == (0, 0, 0, 0)

    supplement["filing_receipt_asset_id"] = asset(client, f"合成申報回執 {uuid4()}", REVIEWER)["asset_id"]
    board = checked(write(client, "/policies/supplements", supplement, REVIEWER, version=board["version"]),
                    200, schemas, "CompliancePolicyBoard")
    assert board["open_items"] == [] and versions(board, last_doc)[-1]["state"] == "pending_effective"
    still_blocked()
    board = checked(write(client, "/policies/activations", activation(), SUPERVISOR, version=board["version"]),
                    200, schemas, "CompliancePolicyBoard")
    active = versions(board, last_doc)[-1]
    assert active["state"] == "approved" and active["effective_at"] == active["activation"]["at"]
    assert active["decision"] == pending["decision"] and active["filing_receipt"] is None

    assert USE in read(client, mat_path, MARKETING).json()["allowed_actions"]
    used = checked(
        write(client, f"{mat_path}/uses", use(client, mat_row), MARKETING, version=mat["version"]),
        201, schemas, "ComplianceMaterial",
    )
    assert _cited_revisions(used) == dict.fromkeys(ALL_DOCUMENTS, 1)
    assert _gates_closed(client)


def test_reused_policy_or_decision_evidence_is_rejected_with_zero_writes(platform, schemas):
    client, runtime = platform
    doc_name = "contract"
    base_board = _board(client, schemas)
    v = base_board["version"]

    # 1. PROPOSE reusing asset IDs across document, training and filing_receipt.
    shared_doc = _proposal(client, doc_name)
    reused_cases = [
        {**shared_doc, "training_asset_id": shared_doc["document_asset_id"]},
        {**shared_doc, "filing_receipt_asset_id": shared_doc["document_asset_id"]},
        {**shared_doc, "filing_receipt_asset_id": shared_doc["training_asset_id"]},
    ]
    # 2. PROPOSE with distinct asset IDs but identical file content (sha256 collision).
    dup_content = f"合成重複附件內容 {uuid4()}"
    dup_doc_id = asset(client, dup_content, REVIEWER)["asset_id"]
    dup_trn_id = asset(client, dup_content, REVIEWER)["asset_id"]
    dup_fil_id = asset(client, dup_content, REVIEWER)["asset_id"]
    assert len({dup_doc_id, dup_trn_id, dup_fil_id}) == 3
    reused_cases.extend([
        {**shared_doc, "document_asset_id": dup_doc_id, "training_asset_id": dup_trn_id},
        {**shared_doc, "document_asset_id": dup_doc_id, "filing_receipt_asset_id": dup_fil_id},
    ])

    before = _counts(runtime)
    for bad in reused_cases:
        problem(
            write(client, "/policies/versions", bad, REVIEWER, version=v),
            422, "COMPLIANCE_POLICY_EVIDENCE_REUSED",
        )
    assert _delta(runtime, before) == (0, 0, 0, 0)
    assert _board(client, schemas)["lines"] == base_board["lines"]

    # 3. Valid proposal, then POLICY_DECIDE (approve & return) reusing proposal evidence ID or sha256.
    doc_content = f"合成制度原文 {uuid4()}"
    trn_content = f"合成訓練原文 {uuid4()}"
    fil_content = f"合成回執原文 {uuid4()}"
    valid = _proposal(
        client, doc_name,
        document_asset_id=asset(client, doc_content, REVIEWER)["asset_id"],
        training_asset_id=asset(client, trn_content, REVIEWER)["asset_id"],
        filing_receipt_asset_id=asset(client, fil_content, REVIEWER)["asset_id"],
    )
    board = checked(
        write(client, "/policies/versions", valid, REVIEWER, version=v),
        201, schemas, "CompliancePolicyBoard",
    )
    row = versions(board, doc_name)[-1]
    collision_id = asset(client, doc_content, SUPERVISOR)["asset_id"]
    assert collision_id != valid["document_asset_id"]

    before_decide = _counts(runtime)
    for action in ("approve", "return"):
        for bad_ev in (
            valid["document_asset_id"],
            valid["training_asset_id"],
            valid["filing_receipt_asset_id"],
            collision_id,
        ):
            d_body = _decision_body(client, row, doc_name, action, evidence_asset_id=bad_ev)
            problem(
                write(client, "/policies/decisions", d_body, SUPERVISOR, version=board["version"]),
                409, "COMPLIANCE_REVIEW_EVIDENCE_REUSED",
            )
    assert _delta(runtime, before_decide) == (0, 0, 0, 0)
    assert versions(_board(client, schemas), doc_name)[-1]["state"] == "submitted"


def test_incomplete_revision_preserves_prior_effective_policy_and_exposure_history(platform, schemas):
    client, runtime = platform
    board = _enact_docs(client, runtime, schemas, ALL_DOCUMENTS)
    [contract_v1] = versions(board, "contract")
    mat, mat_row = _approved_material(client, schemas)
    mat_path = f"/materials/{mat['id']}"

    # Record exposure #1 citing v1 of all four documents.
    use1_body = use(client, mat_row)
    use1_key = str(uuid4())
    mat_after_u1 = checked(
        write(client, f"{mat_path}/uses", use1_body, MARKETING, version=mat["version"], key=use1_key),
        201, schemas, "ComplianceMaterial",
    )
    assert _cited_revisions(mat_after_u1) == dict.fromkeys(ALL_DOCUMENTS, 1)

    # Propose contract v2 missing filing_receipt.
    v2_body = _proposal(client, "contract", filing=False)
    v2_key = str(uuid4())
    board_v1 = board
    board = checked(
        write(client, "/policies/versions", v2_body, REVIEWER, version=board["version"], key=v2_key),
        201, schemas, "CompliancePolicyBoard",
    )
    board_after_v2 = board
    contract_v2 = versions(board, "contract")[-1]
    assert versions(board, "contract")[0] == contract_v1

    # An undecided v2 changes nothing: v1 stays approved and use #2 still cites it.
    assert versions(_board(client, schemas), "contract")[0] == contract_v1
    assert versions(_board(client, schemas), "contract")[0]["state"] == "approved"

    use2_body = use(client, mat_row)
    mat_after_u2 = checked(
        write(client, f"{mat_path}/uses", use2_body, MARKETING, version=mat_after_u1["version"]),
        201, schemas, "ComplianceMaterial",
    )
    assert _cited_revisions(mat_after_u2) == dict.fromkeys(ALL_DOCUMENTS, 1)

    # Return v2, then propose and approve complete v3.
    ret_body = _decision_body(client, contract_v2, "contract", "return", reason="合成缺回執退回")
    ret_key = str(uuid4())
    board_after_ret = checked(
        write(client, "/policies/decisions", ret_body, SUPERVISOR, version=board["version"], key=ret_key),
        200, schemas, "CompliancePolicyBoard",
    )
    returned_v2 = versions(board_after_ret, "contract")[1]
    assert versions(board_after_ret, "contract")[0] == contract_v1
    assert returned_v2["state"] == "returned" and returned_v2["effective_at"] is None

    v3_body = _proposal(client, "contract", filing=True)
    board = checked(
        write(client, "/policies/versions", v3_body, REVIEWER, version=board_after_ret["version"]),
        201, schemas, "CompliancePolicyBoard",
    )
    v3_row = versions(board, "contract")[-1]
    app_v3 = _decision_body(client, v3_row, "contract", "approve")
    board_final = checked(
        write(client, "/policies/decisions", app_v3, SUPERVISOR, version=board["version"]),
        200, schemas, "CompliancePolicyBoard",
    )
    history = versions(board_final, "contract")
    assert [row["state"] for row in history] == ["superseded", "returned", "approved"]
    assert history[0] == {**contract_v1, "state": "superseded"}
    assert history[1] == returned_v2
    assert history[2]["effective_at"] == history[2]["decision"]["at"]

    # Exposure #3 cites contract v3; earlier material approval, exposures #1/#2 stay untouched.
    use3_body = use(client, mat_row)
    mat_final = checked(
        write(client, f"{mat_path}/uses", use3_body, MARKETING, version=mat_after_u2["version"]),
        201, schemas, "ComplianceMaterial",
    )
    assert _cited_revisions(mat_final) == {**dict.fromkeys(ALL_DOCUMENTS, 1), "contract": 3}
    assert mat_final["versions"] == mat["versions"]
    assert mat_final["uses"][:2] == mat_after_u2["uses"]
    usage_review = checked(read(client, f"{mat_path}/usage-review", AUDITOR), 200, None)
    assert [u["id"] for u in usage_review["uses"]] == [u["id"] for u in mat_final["uses"]]

    # Historical command receipts for earlier PROPOSE, POLICY_DECIDE (return) and USE remain verifiable.
    found_use1 = _lookup(client, {
        "operation": USE, "aggregate_id": mat["id"], "expected_version": mat["version"],
        "idempotency_key": use1_key, "payload": use1_body,
    }, MARKETING)
    assert found_use1["kind"] == "accepted"
    assert found_use1["result"] == {**mat_after_u1, "allowed_actions": []}
    found_propose = _lookup(client, {
        "operation": PROPOSE, "aggregate_id": str(TENANT), "expected_version": board_v1["version"] - 1,
        "idempotency_key": v2_key, "payload": v2_body,
    }, REVIEWER)
    assert found_propose["kind"] == "accepted"
    assert found_propose["result"] == {**board_after_v2, "allowed_actions": []}
    found_return = _lookup(client, {
        "operation": POLICY_DECIDE, "aggregate_id": str(TENANT), "expected_version": board_after_v2["version"] - 1,
        "idempotency_key": ret_key, "payload": ret_body,
    }, SUPERVISOR)
    assert found_return["kind"] == "accepted"
    assert found_return["result"] == {**board_after_ret, "allowed_actions": []}
    assert _gates_closed(client)


def test_unauthorized_roles_stale_version_and_idempotent_replay(platform, schemas):
    client, runtime = platform
    doc = "disclosure"
    board = _board(client, schemas)
    v = board["version"]

    # Unauthorized roles on PROPOSE.
    prop_body = _proposal(client, doc, actor="dual-role", filing=False)
    before = _counts(runtime)
    for actor in (MARKETING, AUDITOR):
        problem(write(client, "/policies/versions", prop_body, actor, version=v), 403, "AUTHORIZATION_DENIED")
    assert _delta(runtime, before) == (0, 0, 0, 0)

    # Stale If-Match version on PROPOSE.
    problem(write(client, "/policies/versions", prop_body, "dual-role", version=v + 1), 412, "STALE_AGGREGATE_VERSION")
    assert _delta(runtime, before) == (0, 0, 0, 0)

    # Idempotent replay on PROPOSE + conflict on altered payload.
    prop_key = str(uuid4())
    first_prop = write(client, "/policies/versions", prop_body, "dual-role", version=v, key=prop_key)
    board = checked(first_prop, 201, schemas, "CompliancePolicyBoard")
    assert first_prop.headers["Idempotency-Replayed"] == "false"
    after_prop = _counts(runtime)
    replay_prop = write(client, "/policies/versions", prop_body, "dual-role", version=v, key=prop_key)
    assert replay_prop.status_code == 201 and replay_prop.headers["Idempotency-Replayed"] == "true"
    assert replay_prop.json() == board
    problem(
        write(client, "/policies/versions", {**prop_body, "change_summary": "竄改"}, "dual-role", version=v, key=prop_key),
        409, "IDEMPOTENCY_PAYLOAD_CONFLICT",
    )
    assert _delta(runtime, after_prop) == (0, 0, 0, 0)

    # Other tenant sees an isolated empty board.
    other = checked(read(client, "/policies", "other-tenant"), 200, schemas, "CompliancePolicyBoard")
    assert other["version"] == 1 and not any(line["versions"] for line in other["lines"])

    # Unauthorized roles on POLICY_DECIDE.
    row = versions(board, doc)[-1]
    before_dec = _counts(runtime)
    for actor in (MARKETING, AUDITOR, REVIEWER):
        problem(
            write(client, "/policies/decisions", _decision_body(client, row, doc, "approve", actor=actor), actor, version=board["version"]),
            403, "AUTHORIZATION_DENIED",
        )
    assert _delta(runtime, before_dec) == (0, 0, 0, 0)

    # Self-approval by dual-role proposer is ALWAYS 403 (even when filing_receipt is missing) with +1 denial audit.
    problem(
        write(client, "/policies/decisions", _decision_body(client, row, doc, "approve", actor="dual-role"), "dual-role", version=board["version"]),
        403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED",
    )
    assert _delta(runtime, before_dec) == (0, 0, 0, 1)

    # Stale If-Match on POLICY_DECIDE.
    before_stale = _counts(runtime)
    problem(
        write(client, "/policies/decisions", _decision_body(client, row, doc, "return"), SUPERVISOR, version=v),
        412, "STALE_AGGREGATE_VERSION",
    )
    assert _delta(runtime, before_stale) == (0, 0, 0, 0)

    # A key whose command was refused can be used again, here to return the incomplete version.
    ret_key = str(uuid4())
    reused = _decision_body(client, row, doc, "approve", evidence_asset_id=prop_body["document_asset_id"])
    problem(
        write(client, "/policies/decisions", reused, SUPERVISOR, version=board["version"], key=ret_key),
        409, "COMPLIANCE_REVIEW_EVIDENCE_REUSED",
    )
    ret_body = _decision_body(client, row, doc, "return", reason="合成退回")
    ret_resp = write(client, "/policies/decisions", ret_body, SUPERVISOR, version=board["version"], key=ret_key)
    board_ret = checked(ret_resp, 200, schemas, "CompliancePolicyBoard")
    after_ret = _counts(runtime)
    ret_replay = write(client, "/policies/decisions", ret_body, SUPERVISOR, version=board["version"], key=ret_key)
    assert ret_replay.status_code == 200 and ret_replay.headers["Idempotency-Replayed"] == "true"
    assert ret_replay.json() == board_ret
    problem(
        write(client, "/policies/decisions", {**ret_body, "reason": "竄改"}, SUPERVISOR, version=board["version"], key=ret_key),
        409, "IDEMPOTENCY_PAYLOAD_CONFLICT",
    )
    assert _delta(runtime, after_ret) == (0, 0, 0, 0)

    # Complete v2 + approve + replay + conflict.
    v2_body = _proposal(client, doc, filing=True)
    board_v2 = checked(write(client, "/policies/versions", v2_body, REVIEWER, version=board_ret["version"]), 201, schemas, "CompliancePolicyBoard")
    v2_row = versions(board_v2, doc)[-1]
    app_key = str(uuid4())
    app_body = _decision_body(client, v2_row, doc, "approve")
    app_resp = write(client, "/policies/decisions", app_body, SUPERVISOR, version=board_v2["version"], key=app_key)
    board_app = checked(app_resp, 200, schemas, "CompliancePolicyBoard")
    after_app = _counts(runtime)
    app_replay = write(client, "/policies/decisions", app_body, SUPERVISOR, version=board_v2["version"], key=app_key)
    assert app_replay.status_code == 200 and app_replay.headers["Idempotency-Replayed"] == "true"
    assert app_replay.json() == board_app
    problem(
        write(client, "/policies/decisions", {**app_body, "reason": "竄改"}, SUPERVISOR, version=board_v2["version"], key=app_key),
        409, "IDEMPOTENCY_PAYLOAD_CONFLICT",
    )
    assert _delta(runtime, after_app) == (0, 0, 0, 0)


def test_effective_references_defense_in_depth_filters_incomplete_rows():
    def ev(idx: int, digest_char: str) -> dict:
        return {"asset_id": f"00000000-0000-0000-0000-00000000000{idx}", "sha256": digest_char * 64, "label": f"e{idx}"}

    def make_board(row: dict) -> dict:
        board = copy.deepcopy(policy.baseline())
        for line in board["lines"]:
            if line["service_scope"] == SCOPE:
                line["versions"] = [copy.deepcopy({**row, "document": line["document"]})]
        return board

    base_row = {
        "revision": 1,
        "revision_sha256": "a" * 64,
        "state": "approved",
        "effective_at": "2026-12-24T00:00:00Z",
        "document_evidence": ev(1, "1"),
        "training_evidence": ev(2, "2"),
        "filing_receipt": ev(3, "3"),
    }
    valid_board = make_board(base_row)
    assert len(policy.effective_references(valid_board, SCOPE)) == len(ALL_DOCUMENTS)
    assert policy.simulated_ready(valid_board, SCOPE) is True

    invalid_variants = [
        {**base_row, "effective_at": None},
        {**base_row, "filing_receipt": None},
        {**base_row, "filing_receipt": {}},
        {**base_row, "filing_receipt": {"asset_id": "", "sha256": "3" * 64, "label": "empty"}},
        {**base_row, "training_evidence": ev(4, "1")},  # sha256 collision with document
        {**base_row, "filing_receipt": ev(1, "1")},  # asset_id & sha256 collision with document
    ]
    for variant in invalid_variants:
        board = make_board(variant)
        assert policy.effective_references(board, SCOPE) == []
        assert policy.simulated_ready(board, SCOPE) is False


def test_records_committed_before_the_rule_stay_verifiable_but_no_longer_apply(platform, schemas, monkeypatch):
    client, runtime = platform
    first, second, *complete_docs = ALL_DOCUMENTS
    commands = []

    def commit(operation, path, body, marker, status):
        version = _board(client, schemas)["version"]
        key = str(uuid4())
        board = checked(write(client, path, body, marker, version=version, key=key), status, schemas, "CompliancePolicyBoard")
        commands.append((marker, board, {
            "operation": operation, "aggregate_id": str(TENANT), "expected_version": version - 1,
            "idempotency_key": key, "payload": body,
        }))
        return board

    # Recreate records accepted before the prerequisite rule existed.
    with monkeypatch.context() as patch:
        patch.setattr(policy, "distinct_evidence", lambda *_: True, raising=False)
        patch.setattr(policy, "prerequisites_complete", lambda _: True, raising=False)
        patch.setattr(policy, "missing_prerequisites", lambda _: [])
        no_receipt = _proposal(client, first, filing=False)
        board = commit(PROPOSE, "/policies/versions", no_receipt, REVIEWER, 201)
        commit(POLICY_DECIDE, "/policies/decisions",
               _decision_body(client, versions(board, first)[-1], first, "approve"), SUPERVISOR, 200)
        reused = _proposal(client, second)
        reused["training_asset_id"] = reused["document_asset_id"]
        board = commit(PROPOSE, "/policies/versions", reused, REVIEWER, 201)
        commit(POLICY_DECIDE, "/policies/decisions",
               _decision_body(client, versions(board, second)[-1], second, "approve",
                              evidence_asset_id=reused["document_asset_id"]), SUPERVISOR, 200)
        _enact_docs(client, runtime, schemas, complete_docs)
        mat, mat_row = _approved_material(client, schemas)
        path = f"/materials/{mat['id']}"
        used = checked(write(client, f"{path}/uses", use(client, mat_row), MARKETING, version=mat["version"]),
                       201, schemas, "ComplianceMaterial")

    def assert_verifiable():
        before = _counts(runtime)
        found = [_lookup(client, proof, marker) for marker, _, proof in commands]
        assert [item["kind"] for item in found] == ["accepted"] * 4
        assert [item["result"] for item in found] == [{**saved, "allowed_actions": []} for _, saved, _ in commands]
        assert _delta(runtime, before) == (0, 0, 0, 0)

    assert_verifiable()
    old_rows = {doc: versions(_board(client, schemas), doc)[0] for doc in (first, second)}
    assert all(row["state"] == "approved" for row in old_rows.values())
    assert _cited_revisions(used) == dict.fromkeys(ALL_DOCUMENTS, 1)

    # The incomplete approvals no longer support a new use; the recorded one is unchanged.
    before = _counts(runtime)
    problem(write(client, f"{path}/uses", use(client, mat_row), MARKETING, version=used["version"]),
            409, "COMPLIANCE_POLICY_REVIEW_REQUIRED")
    assert _delta(runtime, before) == (0, 0, 0, 0)
    assert read(client, path, MARKETING).json()["uses"] == used["uses"]

    # Complete replacements restore use without rewriting the earlier versions or receipts.
    board = _enact_docs(client, runtime, schemas, (first, second))
    for doc, row in old_rows.items():
        assert versions(board, doc)[0] == {**row, "state": "superseded"}
    renewed = checked(write(client, f"{path}/uses", use(client, mat_row), MARKETING, version=used["version"]),
                      201, schemas, "ComplianceMaterial")
    assert renewed["uses"][:1] == used["uses"]
    assert _cited_revisions(renewed) == {**dict.fromkeys(ALL_DOCUMENTS, 1), first: 2, second: 2}
    assert_verifiable()


@pytest.mark.parametrize("duplicate", ["same_asset", "same_content", "receipt_is_document"])
def test_reused_attachments_submitted_before_the_rule_can_be_returned_and_replaced(
    platform, schemas, monkeypatch, duplicate,
):
    client, runtime = platform
    doc = "contract"
    board = _enact_docs(client, runtime, schemas, (doc,))
    [effective_v1] = versions(board, doc)

    shared = f"合成重複附件 {uuid4()}"
    legacy = _proposal(client, doc, document_asset_id=asset(client, shared, REVIEWER)["asset_id"])
    if duplicate == "same_asset":
        legacy["training_asset_id"] = legacy["document_asset_id"]
    elif duplicate == "same_content":
        legacy["training_asset_id"] = asset(client, shared, REVIEWER)["asset_id"]
        assert legacy["training_asset_id"] != legacy["document_asset_id"]
    else:
        legacy["filing_receipt_asset_id"] = legacy["document_asset_id"]

    # Recreate a submission accepted before the rule existed; every later step uses the real rule.
    propose_version, propose_key = board["version"], str(uuid4())
    with monkeypatch.context() as patch:
        patch.setattr(policy, "distinct_evidence", lambda *_: True)
        submitted = checked(
            write(client, "/policies/versions", legacy, REVIEWER, version=propose_version, key=propose_key),
            201, schemas, "CompliancePolicyBoard",
        )
    row = versions(submitted, doc)[-1]
    assert row["state"] == "submitted"

    def rejected(action: str, code: str, **overrides) -> None:
        body = _decision_body(client, row, doc, action, **overrides)
        before = _counts(runtime)
        problem(write(client, "/policies/decisions", body, SUPERVISOR, version=submitted["version"]), 409, code)
        assert _delta(runtime, before) == (0, 0, 0, 0)
        current = _board(client, schemas)
        assert (current["version"], current["lines"]) == (submitted["version"], submitted["lines"])

    # Fresh review evidence cannot make up for reused attachments.
    rejected("approve", "COMPLIANCE_POLICY_PREREQUISITE_MISSING")
    # The review evidence itself must still differ from every attachment, by id and by content.
    same_content = asset(client, shared, SUPERVISOR)["asset_id"]
    for reused in {legacy["document_asset_id"], legacy["training_asset_id"], legacy["filing_receipt_asset_id"], same_content}:
        rejected("return", "COMPLIANCE_REVIEW_EVIDENCE_REUSED", evidence_asset_id=reused)

    return_body = _decision_body(client, row, doc, "return", reason="合成附件重複退回補件")
    return_key = str(uuid4())
    before = _counts(runtime)
    returned = checked(
        write(client, "/policies/decisions", return_body, SUPERVISOR, version=submitted["version"], key=return_key),
        200, schemas, "CompliancePolicyBoard",
    )
    assert _delta(runtime, before) == (1, 1, 1, 0)
    assert returned["version"] == submitted["version"] + 1
    returned_row = versions(returned, doc)[-1]
    assert returned_row == {**row, "state": "returned", "decision": returned_row["decision"]}
    assert returned_row["decision"]["decision"] == "return"
    assert returned_row["effective_at"] is None
    assert versions(returned, doc)[0] == effective_v1

    # A complete replacement is approved without rewriting either earlier version.
    final = _enact_docs(client, runtime, schemas, (doc,))
    history = versions(final, doc)
    assert [item["state"] for item in history] == ["superseded", "returned", "approved"]
    assert history[0] == {**effective_v1, "state": "superseded"}
    assert history[1] == returned_row
    for marker, operation, version, key, body, saved in (
        (REVIEWER, PROPOSE, propose_version, propose_key, legacy, submitted),
        (SUPERVISOR, POLICY_DECIDE, submitted["version"], return_key, return_body, returned),
    ):
        found = _lookup(client, {
            "operation": operation, "aggregate_id": str(TENANT), "expected_version": version - 1,
            "idempotency_key": key, "payload": body,
        }, marker)
        assert found["kind"] == "accepted"
        assert found["result"] == {**saved, "allowed_actions": []}
