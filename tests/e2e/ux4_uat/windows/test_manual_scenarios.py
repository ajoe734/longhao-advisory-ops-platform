from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from longhao_platform.synthetic_seed import Seeder
from longhao_platform.synthetic_world import existing_world
from inspect_receipt import check_scenarios
from run_windows import build_fixture, environment


@pytest.fixture(scope="module")
def manual():
    with patch.dict("os.environ", environment(), clear=True):
        app, plan, records = build_fixture("manual")
        check_scenarios(plan)
        with TestClient(app) as client:
            s = Seeder(client, existing_world(app.state.runtime))
            yield s, records


def test_offline_matrix():
    from collections import Counter
    from inspect_receipt import matrix, results
    from run_windows import instructions
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
    cases = matrix()[1]
    rows = instructions(cases)
    assert len(rows) == 159
    assert Counter(row["capture_110"] for row in rows.values()) == {"not_run": 112, "manual-01": 43, "desk-b": 4}
    assert sum(bool(row.get("prototype")) for row in cases.values()) == 231
    for key, row in rows.items():
        assert PERSONAS_BY_KEY[row["role"]].actor_type in ("human", "customer")
        assert row["check"] == cases[key]["check"] and row["gap"]
    before = results(cases, {"checks": {}, "manual": []})
    assert list(before.values()).count("not_run") == 394
    after = results(cases, {"checks": {}, "manual": [{"id": "F20", "state": "captured"}]})
    assert after["F20"] == "captured" and list(after.values()).count("not_run") == 393


def test_refs(manual):
    import json
    from inspect_receipt import matrix
    from run_windows import bind_instructions, instructions
    s, records = manual
    assert json.loads(json.dumps(records)) == records and records["tenant"] == s.world.tenant_id
    identities = s.client.get("/internal/platform/dev-identities").json()
    assert identities["tenant_id"] == records["tenant"]
    roles = {item["key"] for item in identities["items"]}
    for row in bind_instructions(instructions(matrix()[1]), records).values():
        assert row["start_value"] and row["role"] in roles
    assert {"refund-service", "service-agent-2", "finance-checker", "contract-operator"} <= roles
    assert [x["state"] for x in records["catalog"]] == ["quarantined", "pending_product"]
    assert len(records["sales"]) == 7
    work = s.call("service-agent", "GET", "/work-items").body["items"]
    assert sum(row["status"] == "completed" and "合成瀏覽器驗收案件 " in str(row) for row in work) == 12
    assert "support:" + records["support"]["complaint"] in {row["work_item_id"] for row in work}
    s.call("member-a", "GET", "/work-items", expect=(403,))
    draft = s.call("service-agent-2", "GET", "/service-response-drafts/" + records["support"]["draft"])
    assert "approve_service_response_draft" in draft.body["allowed_actions"]


def test_matching_and_contract(manual):
    s, records = manual
    a, upgrade = records["standard"], records["upgrade"]
    path = "/customers/" + a["customer_id"] + "/portfolio-matching"
    view = s.call("suitability-reviewer", "GET", path).body
    assessment = s.call("suitability-reviewer", "GET", "/suitability-assessments/" + upgrade["assessment"])
    assert assessment.body["id"] == view["assessment_ref"]
    assert {"eligible", "needs_review", "excluded"} <= {r["state"] for r in view["candidates"]}
    s.call("sales", "GET", path, expect=(403,))
    member = s.call("member-a", "GET", "/member/portfolio-matching").body
    assert not member["handoff_id"] and not member["declined"]
    plans = member["candidates"]
    assert {r["portfolio_ref"] for r in plans} == set(upgrade["models"])
    plan, = [r for r in s.call("member-a", "GET", "/subscriptions/plans").body["items"]
             if r["plan_id"] == "model_signal"]
    assert plan["available"] and plan["capacity"] >= 2
    assert all(row["offer"]["amount"] == plan["fixed_price"]["amount"]
               and row["offer"]["billing_interval"] == plan["billing_interval"]
               and row["offer"]["term_months"] == 1 for row in plans)
    progress = s.call("member-a", "GET", "/subscriptions/applications/" + upgrade["application_id"]).body
    assert progress["preceding_contract_id"] == upgrade["preceding_contract_id"] == a["contract_id"]
    assert progress["payment"]["id"] == upgrade["payment"] and progress["fixed_total"]["amount"] == "2400.00"
    assert progress["handoff_id"] == upgrade["handoff"] and progress["contract_state"] == "effective"
    rejected = s.call("member-a", "GET", "/subscriptions/applications/" + upgrade["rejected"]).body
    assert rejected["company_acceptance"] == "rejected"
    assert rejected["preceding_contract_id"] == a["contract_id"] and not rejected["entitlement"]["active_ids"]
    path = "/contracts/" + a["contract_id"]
    assert s.call("contract-operator", "GET", path).body["state"] == "effective"
    s.call("finance-operator", "GET", path, expect=(403,))
    assert len({upgrade["contract_id"], records["private"]["contract"], a["contract_id"]}) == 3


def test_handoff_lookup(manual):
    from qa.test_ux_v4_recovery import act, get
    s, records = manual
    operator = "delivery-operator"
    data = records["recovery"]
    ids = {data["recoverable"], *data["unknown"]}
    assert len(ids) == 12
    work = s.call(operator, "GET", "/work-items").body["items"]
    assert {"delivery:" + uid for uid in ids} <= {r["work_item_id"] for r in work}
    for uid, state in [(data["unknown"][0], "unknown"), (data["recoverable"], "succeeded")]:
        assert get(s.client, "delivery", uid, "finance-operator").status_code == 403
        pending = get(s.client, "delivery", uid, operator)
        assert pending.json()["state"] == "unknown"
        if state == "unknown":
            assert act(s.client, "delivery", pending, operator, "handoff",
                       reason="provider_confirmation_required").status_code == 409
            checked = act(s.client, "delivery", pending, operator)
            pending = act(s.client, "delivery", checked, operator, "handoff", reason="provider_confirmation_required")
        assert pending.json()["timeline"][-1]["action"] == "handoff"
        result = act(s.client, "delivery", pending, operator).json()
        assert result["id"] == uid and result["state"] == state


def test_research_access_and_return(manual):
    from qa.test_ux_v4_decision import CASES, identity, action
    s, records = manual
    for kind, owner, other in (("model", "member-a", "member-b"), ("private", "member-b", "member-a")):
        row = records[kind]
        path = "/member/reports/" + row["version"] + "/access"
        s.call(owner, "GET", path)
        s.call(other, "GET", path, expect=(403,))
        assert len(set(row["reviews"])) == 2
        delivery, = [d for d in s.call("delivery-operator", "GET", "/deliveries").body["items"]
                     if d["publication_id"] == row["publication"]]
        assert delivery["id"] == row["delivery"] and delivery["accepted_at"]
    client = s.client
    conflict = client.get(CASES + "/" + records["conflict"]["decision"], headers=identity())
    assert conflict.json()["conflict_pending"] and len(conflict.json()["conflicts"]) == 1
    assert action(client, conflict, "retain_original").status_code == 403
    recovered = action(client, conflict, "retain_original", actor="research-supervisor")
    assert recovered.status_code == 200 and not recovered.json()["conflict_pending"]
    case = client.get(CASES + "/" + records["return"], headers=identity())
    returned = action(client, case, "return_to_source")
    assert returned.json()["state"] == "returned"
    assert action(client, returned, "reopen", actor="research-supervisor").json()["state"] == "opened"


def test_original_refund(manual):
    s, records = manual
    a, finance = records["standard"], records["finance"]
    path = "/finance/refunds/" + finance["refund_id"]
    row = s.call("finance-operator", "GET", path + "/impact").body
    assert row["refund"]["original_payment_id"] == a["payment_id"]
    assert row["journal"]["source_id"] == finance["refund_id"] and row["provider_receipt_asset_id"]
    assert s.service("M14", "refund_provider").submit_calls.count("synthetic-uat:" + finance["refund_id"]) == 1
    assert row["journal"]["id"] == finance["journal"] and row["provider_receipt_asset_id"] == finance["receipt"]


def test_pending_checker_and_service(manual):
    s, records = manual
    finance = records["finance"]
    uid = finance["pending"]
    path = "/finance/refunds/" + uid
    assert "approve_refund" not in s.call("finance-operator", "GET", path).body["allowed_actions"]
    pending = s.call("finance-checker", "GET", path + "/impact")
    assert "approve_refund" in pending.body["refund"]["allowed_actions"]
    decision = {"decision": "approve", "reason_code": "synthetic_checker_review",
                "evidence_asset_ids": [finance["review_evidence"]]}
    s.call("finance-operator", "POST", path + "/approval", decision, etag=pending.etag, expect=(403,))
    approved = s.call("finance-checker", "POST", path + "/approval", decision, etag=pending.etag)
    execution = {"approval_record_id": uid, "original_payment_id": records["standard"]["payment_id"],
                 "provider_idempotency_key": "refund:" + uid, "last_provider_status": "not_submitted"}
    s.call("finance-operator", "POST", path + "/execution", execution, etag=approved.etag, expect=(403,))
    assert "execute_refund" in s.call("refund-service", "GET", path).body["allowed_actions"]
    attempt = s.call("refund-service", "POST", path + "/execution", execution, etag=approved.etag)
    assert attempt.body["state"] == "reconciliation_required"
    from qa.test_ux_v4_recovery import act, get
    pending = get(s.client, "refund", uid, "finance-operator")
    assert get(s.client, "refund", uid, "delivery-operator").status_code == 403
    checked = act(s.client, "refund", pending, "finance-operator")
    handed = act(s.client, "refund", checked, "finance-operator", "handoff", reason="provider_confirmation_required")
    assert handed.json()["responsible_role"] == "finance_checker"
    other = get(s.client, "refund", uid, "finance-checker")
    assert other.json()["timeline"][-1]["action"] == "handoff"
    observed = act(s.client, "refund", other, "finance-checker")
    assert observed.json()["id"] == uid and observed.json()["state"] == "unknown"
    assert s.service("M14", "refund_provider").submit_calls.count("refund:" + uid) == 1


def test_manual_index_rejects_mixed_runs(tmp_path, manual):
    import json
    from shutil import copytree
    from inspect_receipt import digest
    from run_windows import check_manual, instructions, manual_index, save
    from test_receipt import ReceiptTests, BOUND

    # Reuse the real Edge/2 inspector fixture (synthetic PNG, never desktop evidence).
    receipt = ReceiptTests()
    receipt.setUp()
    try:
        _, refs = manual
        receipt.evidence["scenarios"] = {key: refs[key] for key in ("X6", "midnight")}
        receipt.run["mode"] = "manual"
        receipt.evidence["manual"].append(dict(id="F20", state="captured", focus="BUTTON",
                                               focusVisible=True, pageY=570, tableXY=[144, 0]))
        receipt.add_image("manual-1.png")
        receipt.run["coverage"]["F20"] = "captured"
        checksum = receipt.seal()
        guide = instructions(receipt.cases)
        records = tmp_path / "records.json"
        observation = dict(id="F20", action="capture", role="delivery-operator", extent=[780, 210, 0],
                           image="manual-1.png")

        def observe(**changes):
            save(tmp_path / "observations.json", dict(records_sha256=digest(records.read_bytes()),
                                                     items=[{**observation, **changes}]))

        output = tmp_path / "edge"
        copytree(receipt.root, output)
        save(records, {**refs, "X6": {"signature": "other"}})
        observe()
        with pytest.raises(ValueError, match="mixed manual run"):
            manual_index(tmp_path, output, receipt.run, guide)
        save(records, refs)
        with pytest.raises(ValueError, match="mixed manual records"):
            manual_index(tmp_path, output, receipt.run, guide)
        save(records, {**refs, "recovery": {"unknown": []}})
        observe()
        with pytest.raises(ValueError, match="missing starting record"):
            manual_index(tmp_path, output, receipt.run, guide)
        save(records, refs)
        for change in (dict(id="F01"), dict(image="manual-2.png"), dict(action="skip"), dict(extent=[True])):
            observe(**change)
            with pytest.raises(ValueError, match="manual index mismatch"):
                manual_index(tmp_path, output, receipt.run, guide)
        observe()
        manual_index(tmp_path, output, receipt.run, guide)
        index = tmp_path / "edge.manual.json"
        raw = index.read_bytes()
        result = check_manual(output, BOUND, checksum, digest(raw))
        assert result["not_run"] == 389 and result["acceptance"] == "pending"
        data = json.loads(raw)
        assert data["observations"][0]["records"] == guide["F20"]["records"]
        assert data["observations"][0]["start_ref"] == "recovery.unknown.0"
        with pytest.raises(FileExistsError):
            manual_index(tmp_path, output, receipt.run, guide)
        for field in ("tool_sha", "product_sha", "uat_pr", "started_utc", "browser_sha256"):
            save(index, {**data, field: "other"})
            with pytest.raises(ValueError, match="binding mismatch"):
                check_manual(output, BOUND, checksum, digest(index.read_bytes()))
        with pytest.raises(ValueError, match="digest mismatch"):
            check_manual(output, BOUND, checksum, digest(raw))
    finally:
        receipt.doCleanups()


def test_uncommitted_manual_inputs_rejected(tmp_path, monkeypatch):
    import subprocess
    from shutil import copyfile
    import run_windows as runner

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path).decode().strip()

    git("init", "--quiet")
    names = ("manual_matrix.json", "manual_scenarios.py", "test_manual_scenarios.py")
    for name in names:
        copyfile(runner.HERE / name, tmp_path / name)
    git("add", *names)
    sha = git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
              "commit-tree", git("write-tree"), "-m", "fixture")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "HERE", tmp_path)
    runner.verify_manual_tools(sha)
    for name in names:
        path = tmp_path / name
        before = path.read_bytes()
        path.write_bytes(before + b" ")
        git("add", name)
        with pytest.raises(ValueError, match="uncommitted tool file"):
            runner.verify_manual_tools(sha)
        path.write_bytes(before)


def test_manual_routes_offline():
    import json
    import subprocess
    from inspect_receipt import HERE, matrix
    from run_windows import instructions

    # Importing browser.mjs does not load Playwright or start the runner.
    script = """
      import { handoffs, manualTarget } from "./browser.mjs";
      import assert from "node:assert/strict";
      import { readFileSync } from "node:fs";
      const guide = JSON.parse(readFileSync(0, "utf8"));
      const records = { upgrade: { assessment: "current", application_id: "success", rejected: "rejection" },
        finance: { pending: "pending", refund_id: "settled" }, standard: { contract_id: "original" },
        support: { case_id: "case", complaint: "complaint" }, draft: "draft",
        model: { version: "version", publication: "publication", delivery: "a" }, private: { delivery: "b" } };
      for (const task of Object.values(guide)) {
        const [role, path] = manualTarget(task, records);
        assert.equal(role, task.role);
        assert.equal(path, task.frame === "F03" ? "/suitability/assessments/current" : task.path);
      }
      assert.equal(manualTarget(guide.F03, records, "prior"), null);
      const routes = handoffs(records);
      assert.deepEqual(routes.get("checker"), ["finance-checker", "/finance/refunds/pending"]);
      assert.deepEqual(routes.get("execute"), ["refund-service", "/finance/refunds/pending"]);
      assert.deepEqual(routes.get("refund"), ["finance-operator", "/finance/refunds/settled"]);
      assert.deepEqual(routes.get("contract"), ["contract-operator", "/contracts/original"]);
      assert.deepEqual(routes.get("return"), ["service-agent-2", "/support/case"]);
      assert.deepEqual(routes.get("assign"), ["service-supervisor", "/support/complaint"]);
      for (const route of ["draft", "review", "compliance"]) assert.equal(routes.get(route)[1], "/reviews/draft");
      for (const [, path] of routes.values()) assert.ok(!path.includes("undefined"));
    """
    subprocess.run(["node", "--input-type=module", "-e", script], cwd=HERE, check=True,
                   input=json.dumps(instructions(matrix()[1])).encode())


def test_service_return_and_assignment(manual):
    from datetime import timedelta
    from longhao_platform.synthetic_seed import iso, sha256_text
    s, records = manual
    support = records["support"]
    path = "/service-response-drafts/" + support["draft"]
    draft = s.call("service-agent-2", "GET", path)
    review = dict(draft_content_sha256=sha256_text(draft.body["text"]), decision="approve",
                  approval_mode="human_reviewed", template_version="manual", policy_version="synthetic-m13-service-v1",
                  reason_code="needs_revision", publication_reference_ids=[], valid_until=iso(s.now + timedelta(days=1)))
    s.call("service-agent", "POST", path + "/approval", review, etag=draft.etag, expect=(403,))
    rejected = s.call("service-agent-2", "POST", path + "/approval", dict(review, decision="reject"), etag=draft.etag)
    assert rejected.body["decision"] == "reject" and rejected.body["draft_id"] == support["draft"]
    case = "/service-cases/" + support["complaint"]
    pending = s.call("service-supervisor", "GET", case)
    assert pending.body["state"] == "waiting_internal"
    assignment = dict(assignee_id=s.actor("compliance-reviewer"), reason_code="independent_handler")
    assigned = s.call("service-supervisor", "POST", case + "/assignment", assignment, etag=pending.etag)
    assert assigned.body["assignee_id"] == assignment["assignee_id"]
    s.call("service-agent", "POST", case + "/resolution", {
        "resolution_code": "independent_review_done", "resolution_summary": "合成複查",
        "customer_notice_evidence_id": support["evidence"],
    }, etag=assigned.etag, expect=(403,))


def test_delivery_receipt_and_signed_audience(manual):
    from modules.report_signature.domain import canonical_hash
    s, records = manual
    row = records["model"]
    receipt, = [r for r in s.call("delivery-operator", "GET", "/deliveries").body["items"]
                if r["id"] == row["delivery"]]
    assert receipt["delivered_at"] and not receipt["read_at"]
    proof, = receipt["receipts"]
    assert proof["applied"] and proof["id"] == row["receipt"] and proof["event_id"] == row["receipt_event"]
    for kind in ("private", "model"):
        row = records[kind]
        path = "/report-versions/" + row["version"]
        version = s.call("analyst", "GET", path).body
        policy = version["audience_policy"].copy()
        assert policy.pop("audience_policy_sha256") == canonical_hash(policy) == row["policy_sha256"]
        assert version["signed_file_sha256"] == row["signed_sha256"] and version["signed_at"]
        assert version["signature_id"] == row["signature"] and version["bundle_manifest_sha256"] == row["bundle"]
        assert set(version["required_review_ids"]) == set(row["reviews"])
        assert version["decision_scope"]["event_id"] == row["event"]
        pub = s.call("service-agent", "GET", "/publications/" + row["publication"]).body
        assert pub["audience"]["snapshot_sha256"] == row["snapshot_sha256"]
        assert pub["audience_snapshot_id"] == row["audience"] and pub["recipient_count"] == 1
        assert pub["signature_id"] == row["signature"] and pub["report_version_id"] == row["version"]
    s.call("analyst-2", "GET", "/report-versions/" + records["private"]["version"], expect=(403, 404))


def test_manual_preserves_replay_scenarios(manual):
    from test_scenario_fixture import check_ledger, check_revocation
    s, records = manual
    check_ledger(s, records)
    check_revocation(s, records)


def test_referral_last(manual):
    s, records = manual
    payment = records["aml"]["refer_last"]
    s.call("finance-operator", "POST", "/aml/payment-referrals", {"original_payment_id": payment})
    item, = s.call("aml-officer", "GET", f"/aml/cases?reference={payment}").body["items"]
    s.call("sales", "GET", "/aml/cases/" + item["id"], expect=(403,))
