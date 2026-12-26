"""UX5-AUDIT (UC-20) end-to-end acceptance suite over mounted HTTP routes.

Covers all three subflows (UC-20-A, UC-20-B, UC-20-C), all six exceptions,
gaps G1-G12, negative authorization/SoD, If-Match/Idempotency, and OpenAPI parity.

Synthetic boundary: uses in-memory storage, synthetic identities, and explicit
synthetic control populations where a multi-outcome ledger is required. Production
sampling policy parameters remain TBD and are never presented as approved policy.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest

from longhao_platform.types import utc_now
from qa.test_ux_v4_audit import fresh_event, operating_proof
from qa.test_ux_v4_audit import (
    LEAD,
    OTHER_OWNER,
    OWNER,
    PREFIX,
    REVIEWER,
    auth,
    checked,
    denied,
    get,
    identity,
    internal_asset,
    plan_body,
    post,
    schemas,  # noqa: F401
    source_event,
)
from tests.modules.audit.test_ux5_population_lock import (
    MANIFEST,
    ORIGINALS,
    OTHER,
    digest,
    event,
    selected,
)
from tests.modules.audit.test_ux5_subflow_behavior import (
    EXTENSION_APPROVE,
    EXTENSION_TEXT,
    OWNER_AUDITOR,
    commit,
    day,
    extension_clock,  # noqa: F401
    platform,  # noqa: F401
    population_desk,  # noqa: F401
    population_plan_body,
    refuse,
    synthetic_control_population,
)


def _patch(client, path, body, actor=LEAD, *, version, key=None):
    return client.patch(
        f"{PREFIX}{path}",
        json=body,
        headers={**auth(actor), "If-Match": f'"{version}"', "Idempotency-Key": key or str(uuid4())},
    )


def _seal_plan(client, runtime, path, version):
    for source_id in selected():
        sampled, _ = commit(
            client, runtime, f"{path}/samples",
            {"source_event_id": source_id, "selection_reason": "UX5 確定性抽樣", "collection_minutes": 6},
            LEAD, version=version, status=201, expected_version=version + 1,
        )
        version = sampled["version"]
    sealed, _ = commit(
        client, runtime, f"{path}/evidence-pack", {"note": "UX5 鎖定樣本"},
        LEAD, version=version, expected_version=version + 1,
    )
    return sealed


def test_ux5_uc20_a_full_lifecycle_g1_to_g4_and_g12(population_desk, schemas):  # noqa: F811
    """UC-20-A: G1 workflow scopes, G2a return/revise, G2b population basis, G3 gap persistence, G4 amendment."""
    client, runtime, source = population_desk

    # G1: Non-M14 workflow scopes are accepted under OpenAPI.
    research_scope = {"aggregate_type": "research_report", "aggregate_id": str(uuid4())}
    aml_scope = {"aggregate_type": "aml_case", "aggregate_id": str(uuid4())}
    role_scope = {"aggregate_type": "access_role", "aggregate_id": str(uuid4())}
    g1_plan = checked(post(client, "/plans", {
        "kind": "annual", "title": "跨流程風險年度計畫", "objective": "涵蓋研究、AML 與權限",
        "period_start": "2025-01-01", "period_end": "2025-02-01",
        "scopes": [research_scope, aml_scope, role_scope],
        "reviewer_id": identity(client, REVIEWER),
    }, LEAD), 201, schemas, "AuditPlanDetail")
    assert g1_plan["scopes"] == [research_scope, aml_scope, role_scope]
    assert g1_plan["policy_status"] == "TBD"

    # G2a: Draft return by reviewer -> revise by lead -> independent approval.
    draft = population_plan_body(client, kind="annual", title="UX5 年度計畫")
    plan, _ = commit(client, runtime, "/plans", draft, LEAD, status=201, schema="AuditPlanDetail", schemas=schemas, expected_version=1)
    path = f"/plans/{plan['id']}"
    assert "revise_audit_plan" in plan["allowed_actions"]

    refuse(client, runtime, lambda: post(client, f"{path}/approval", {"decision": "return", "note": "主查不得退回"}, LEAD, version=1), 403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED", denied_audits=1)
    returned = checked(post(client, f"{path}/approval", {"decision": "return", "note": "範圍需補資源"}, REVIEWER, version=1), 200, schemas, "AuditPlanDetail")
    assert returned["state"] == "draft" and returned["approval"] is None
    assert len(returned["approval_returns"]) == 1 and returned["version"] == 2

    refuse(client, runtime, lambda: _patch(client, path, {**draft, "objective": "他人不得修改"}, REVIEWER, version=2), 403, "AUDIT_LEAD_REQUIRED", denied_audits=1)
    revised = checked(_patch(client, path, {**draft, "objective": "補充資源後之範圍"}, LEAD, version=2), 200, schemas, "AuditPlanDetail")
    assert revised["version"] == 3 and revised["objective"] == "補充資源後之範圍"
    assert len(revised["approval_returns"]) == 1

    approved, _ = commit(client, runtime, f"{path}/approval", {"note": "核定修正版範圍"}, REVIEWER, version=3, schema="AuditPlanDetail", schemas=schemas, expected_version=4)
    assert approved["state"] == "fieldwork"

    # G3: Incomplete population blocks sampling, names missing outcome types, and persists gap history after supplement.
    only_success = [event(1, "success"), event(3, "success", **OTHER)]
    source.rows = deepcopy(only_success)
    source.proof.update(count=2, manifest_sha256=digest([
        {"id": r["id"], "version": 1, "outcome": r["outcome"], "source_sha256": digest(r)} for r in only_success
    ]))
    blocked = post(client, f"{path}/samples", {
        "source_event_id": only_success[0]["id"], "selection_reason": "母體缺口測試", "collection_minutes": 4,
    }, LEAD, version=4)
    denied(blocked, 409, "AUDIT_POPULATION_OUTCOME_GAP")
    assert "failed" in blocked.text

    gapped, _ = commit(client, runtime, f"{path}/population-gaps", {"note": "要求補齊失敗及拒絕事件"}, LEAD, version=4, status=201, schema="AuditPlanDetail", schemas=schemas, expected_version=5)
    assert gapped["population_gaps"][0]["missing_outcomes"] == ["failed"]

    # Supplement and lock deterministically.
    source.rows = deepcopy(ORIGINALS)
    source.proof.update(source_version="ledger-8", count=len(ORIGINALS), manifest_sha256=digest(MANIFEST))
    refuse(client, runtime, lambda: post(client, f"{path}/population-gaps", {"note": "母體已齊不可登記缺口"}, LEAD, version=5), 409, "AUDIT_POPULATION_COMPLETE")
    sealed = _seal_plan(client, runtime, path, 5)
    assert sealed["state"] == "evidence_ready"
    assert "population" not in sealed and "sample_lock" not in sealed
    assert len(sealed["population_gaps"]) == 1

    # G2b: Dedicated /population endpoint exposes population, lock basis, and gap history.
    basis = checked(get(client, f"{path}/population", REVIEWER), 200, schemas, "AuditPopulationBasis")
    assert basis["population"]["count"] == len(ORIGINALS)
    assert basis["sample_lock"]["source_ids"] == selected()
    assert len(basis["population_gaps"]) == 1
    refuse(client, runtime, lambda: get(client, f"{path}/population", OWNER), 403, "AUTHORIZATION_DENIED")
    refuse(client, runtime, lambda: get(client, f"{path}/population", "outside-tenant"), 404, "AUDIT_PLAN_NOT_FOUND")

    # G4: Amendment creates linked new draft version without mutating original plan.
    before_version = sealed["version"]
    amended = checked(post(client, f"{path}/amendments", {
        "objective": "緊急新增查核範圍", "resource_impact": "需增加 16 小時內稽工時",
    }, LEAD, version=before_version), 201, schemas, "AuditPlanDetail")
    assert amended["id"] != plan["id"] and amended["state"] == "draft" and amended["version"] == 1
    assert amended["supersedes_plan_id"] == plan["id"]
    assert amended["resource_impact"] == "需增加 16 小時內稽工時"
    assert checked(get(client, path, LEAD), 200, schemas, "AuditPlanDetail")["version"] == before_version


def test_ux5_uc20_a_g12_unmodified_assembly_declares_population(platform):  # noqa: F811
    """G12: unmodified runtime assembly declares population manifest and rejects single-outcome sampling."""
    client, runtime = platform
    source = source_event(client)
    plan, _ = commit(client, runtime, "/plans", plan_body(client, source), LEAD, status=201, expected_version=1)
    path = f"/plans/{plan['id']}"
    commit(client, runtime, f"{path}/approval", {"note": "核定"}, REVIEWER, version=1, expected_version=2)
    sampled = post(client, f"{path}/samples", {
        "source_event_id": source["id"], "selection_reason": "單一成功事件", "collection_minutes": 5,
    }, LEAD, version=2)
    denied(sampled, 409, "AUDIT_POPULATION_OUTCOME_GAP")
    assert "failed" in sampled.text
    assert get(client, path, LEAD).json()["samples"] == []


def test_ux5_uc20_b_evidence_responses_limitations_and_restricted_access(platform, schemas):  # noqa: F811
    """UC-20-B: G5a responses, G5b precedence/limitations, G6 nonexistent evidence, G7 restricted access approval."""
    client, runtime = platform

    # G6: Workpaper documenting missing original evidence with sample_ids=[].
    source = source_event(client)
    draft = plan_body(client, source, kind="project")
    with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
        plan, _ = commit(client, runtime, "/plans", draft, LEAD, status=201, expected_version=1)
        path = f"/plans/{plan['id']}"
        commit(client, runtime, f"{path}/approval", {"note": "核定"}, REVIEWER, version=1, expected_version=2)
        missing_wp = checked(post(client, f"{path}/workpapers", {
            "title": "原研究簽署缺失底稿", "procedure": "調閱當時簽署版",
            "conclusion": "當時簽署版本不存在", "sample_ids": [],
            "missing_evidence": [{"kind": "research_signature", "status": "not_found", "note": "當時無歸檔"}],
        }, LEAD, version=2), 201, schemas, "AuditPlanDetail")
        assert missing_wp["workpapers"][0]["missing_evidence"][0]["status"] == "not_found"
        # Empty sample_ids AND missing_evidence omitted must be rejected.
        refuse(client, runtime, lambda: post(client, f"{path}/workpapers", {
            "title": "空底稿", "procedure": "x", "conclusion": "y", "sample_ids": [],
        }, LEAD, version=3), 422, "AUDIT_INVALID_REQUEST")

        # Sample, seal, create G5b workpaper and finding for G5a.
        sampled = checked(post(client, f"{path}/samples", {
            "source_event_id": chosen["id"], "selection_reason": "核對時序", "collection_minutes": 8,
        }, LEAD, version=3), 201, schemas, "AuditPlanDetail")
        sample_id = sampled["samples"][0]["id"]
        checked(post(client, f"{path}/evidence-pack", {"note": "封存"}, LEAD, version=4), 200, schemas, "AuditPlanDetail")

    wp = checked(post(client, f"{path}/workpapers", {
        "title": "控制時序底稿", "procedure": "核對控制是否先於推薦",
        "conclusion": "查有後補限制", "sample_ids": [sample_id],
        "control_precedence_verified": False, "limitations": "原簽核紀錄不存在",
    }, LEAD, version=5), 201, schemas, "AuditPlanDetail")
    paper = wp["workpapers"][-1]
    assert paper["control_precedence_verified"] is False and paper["limitations"] == "原簽核紀錄不存在"

    found = checked(post(client, f"{path}/findings", {
        "title": "補說明缺失", "description": "請責任單位補充說明", "severity": "high",
        "due_on": day(10), "workpaper_id": paper["id"], "responsible_unit": "finance",
        "owner_id": identity(client, OWNER),
    }, LEAD, version=6), 201, schemas, "AuditPlanDetail")
    assert found["version"] == 7

    # G5a: Responsible unit appends explanation without altering evidence or conclusion.
    evidence_url = f"{path}/samples/{sample_id}/evidence"
    original_evidence = checked(get(client, evidence_url, REVIEWER), 200, schemas, "AuditSourceSnapshot")
    resp_url = f"{path}/workpapers/{paper['id']}/responses"
    added = checked(post(client, resp_url, {
        "explanation": "僅補充說明，不改原事件時間", "evidence_status": "original_not_found",
    }, OWNER, version=7), 201, schemas, "AuditWorkpaperResponseReceipt")
    assert added["workpaper_responses"]["responses"][0]["evidence_status"] == "original_not_found"
    assert checked(get(client, evidence_url, REVIEWER), 200, schemas, "AuditSourceSnapshot") == original_evidence
    assert checked(get(client, path, REVIEWER), 200, schemas, "AuditPlanDetail")["workpapers"][-1]["conclusion"] == "查有後補限制"
    refuse(client, runtime, lambda: post(client, resp_url, {"explanation": "他人單位越權"}, OTHER_OWNER, version=8), 404, "AUDIT_WORKPAPER_NOT_FOUND", denied_audits=1)
    refuse(client, runtime, lambda: get(client, resp_url, OTHER_OWNER), 404, "AUDIT_WORKPAPER_NOT_FOUND")

    # G7: Limited-purpose restricted AML access request & independent approval.
    export_resp = post(client, "/evidence-exports", {
        "scope": "customer", "subject_id": str(uuid4()), "purpose": "internal_audit",
        "include_restricted_aml": True, "approval_record_id": internal_asset(client, "dual-auditor"),
        "expires_at": (utc_now() + timedelta(days=1)).isoformat(),
    }, "dual-auditor")
    assert export_resp.status_code == 202
    export_id = export_resp.json()["id"]
    assert get(client, f"/evidence-exports/{export_id}", "dual-auditor").status_code == 200
    events = get(client, "/events", "dual-auditor", limit=200).json()["items"]
    restricted = next(row for row in events if row["aggregate_id"] == export_id and row["classification"] == "aml_restricted")

    r_plan, _ = commit(client, runtime, "/plans", plan_body(client, restricted), LEAD, status=201, expected_version=1)
    r_path = f"/plans/{r_plan['id']}"
    commit(client, runtime, f"{r_path}/approval", {"note": "核定"}, REVIEWER, version=1, expected_version=2)
    assert restricted["id"] not in {row["id"] for row in get(client, f"{r_path}/source-events", LEAD).json()["items"]}

    refuse(client, runtime, lambda: post(client, f"{r_path}/population-gaps",
        {"note": "查核調閱限制"}, LEAD, version=2), 409, "AUDIT_RESTRICTED_ACCESS_REQUIRED")
    req_detail = checked(post(client, f"{r_path}/access-requests", {
        "purpose": "internal_audit", "scope": "restricted_aml", "reason": "限本計畫查核 AML 控制",
    }, LEAD, version=2), 201, schemas, "AuditPlanDetail")
    req_id = req_detail["access_requests"][0]["id"]
    # Pending request still hides restricted evidence.
    assert restricted["id"] not in {row["id"] for row in get(client, f"{r_path}/source-events", LEAD).json()["items"]}
    # Non-supervisor cannot approve; audited denial.
    refuse(client, runtime, lambda: post(client, f"{r_path}/access-requests/{req_id}/decision", {
        "decision": "approve", "note": "無權主管核定",
    }, LEAD, version=3), 403, "AUTHORIZATION_DENIED", denied_audits=1)
    listed = checked(get(client, f"{r_path}/access-requests", "dual-auditor"), 200, schemas, "AuditAccessRequestList")
    assert listed["access_requests"][0]["state"] == "pending"
    decided = checked(post(client, f"{r_path}/access-requests/{req_id}/decision", {
        "decision": "approve", "note": "核准限本計畫及本目的調閱",
    }, "dual-auditor", version=3), 200, schemas, "AuditAccessRequestList")
    assert decided["access_requests"][0]["state"] == "approve"
    assert restricted["id"] in {row["id"] for row in get(client, f"{r_path}/source-events", LEAD).json()["items"]}

    # Post-fieldwork state guard: request and approve after sealing, block further decisions after reporting.
    post_source = source_event(client)
    post_draft = plan_body(client, post_source, kind="project")
    with synthetic_control_population(client, post_draft, post_source, selected_outcome="success") as chosen:
        post_plan, _ = commit(client, runtime, "/plans", post_draft, LEAD, status=201, expected_version=1)
        post_path = f"/plans/{post_plan['id']}"
        commit(client, runtime, f"{post_path}/approval", {"note": "核定"}, REVIEWER, version=1, expected_version=2)
        sampled_post = checked(post(client, f"{post_path}/samples", {
            "source_event_id": chosen["id"], "selection_reason": "核對時序", "collection_minutes": 5,
        }, LEAD, version=2), 201, schemas, "AuditPlanDetail")
        sealed_post = checked(post(client, f"{post_path}/evidence-pack", {"note": "封存"}, LEAD, version=3),
                              200, schemas, "AuditPlanDetail")
        assert sealed_post["state"] == "evidence_ready"
        assert sampled_post["version"] == 3
        pending = checked(post(client, f"{post_path}/access-requests", {
            "purpose": "internal_audit", "scope": "restricted_aml", "reason": "封存後提出之待核定調閱申請",
        }, LEAD, version=4), 201, schemas, "AuditPlanDetail")
        pending_req_id = pending["access_requests"][0]["id"]
    checked(post(client, f"{post_path}/access-requests/{pending_req_id}/decision", {
        "decision": "approve", "note": "封存後核准",
    }, "dual-auditor", version=5), 200, schemas, "AuditAccessRequestList")
    checked(post(client, f"{post_path}/workpapers", {
        "title": "已封存底稿", "procedure": "核對原件", "conclusion": "證據齊備",
        "sample_ids": [sampled_post["samples"][0]["id"]],
    }, LEAD, version=6), 201, schemas, "AuditPlanDetail")
    reported_post = checked(post(client, f"{post_path}/reports", {"note": "結案報告"}, LEAD, version=7),
                            201, schemas, "AuditPlanDetail")
    assert reported_post["state"] == "reported"
    refuse(client, runtime, lambda: post(client, f"{post_path}/access-requests/{pending_req_id}/decision", {
        "decision": "reject", "note": "報告後不得核定",
    }, "dual-auditor", version=8), 409, "AUDIT_STATE_CONFLICT")


def test_ux5_uc20_c_remediation_proof_return_extension_recurrence_and_metrics(platform, schemas, extension_clock):  # noqa: F811
    """UC-20-C: G8 structured remediation, G10a/b operating proof & unmet conditions, G9 recurrence, G11 board metrics."""
    client, runtime = platform
    source = source_event(client)
    draft = plan_body(client, source, kind="project")
    with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
        plan, _ = commit(client, runtime, "/plans", draft, LEAD, status=201, expected_version=1)
        path = f"/plans/{plan['id']}"
        commit(client, runtime, f"{path}/approval", {"note": "核定"}, REVIEWER, version=1, expected_version=2)
        sampled = checked(post(client, f"{path}/samples", {
            "source_event_id": chosen["id"], "selection_reason": "UX5 抽樣", "collection_minutes": 10,
        }, LEAD, version=2), 201, schemas, "AuditPlanDetail")
        sample_id = sampled["samples"][0]["id"]
        checked(post(client, f"{path}/evidence-pack", {"note": "封存"}, LEAD, version=3), 200, schemas, "AuditPlanDetail")

    wp = checked(post(client, f"{path}/workpapers", {
        "title": "控制改善查核底稿", "procedure": "複核控制運作", "conclusion": "需改善", "sample_ids": [sample_id],
    }, LEAD, version=4), 201, schemas, "AuditPlanDetail")
    wp_id = wp["workpapers"][0]["id"]
    found = checked(post(client, f"{path}/findings", {
        "title": "缺少核決閘門", "description": "須導入前置檢核並附運作證明", "severity": "high",
        "due_on": day(10), "workpaper_id": wp_id, "responsible_unit": "finance",
        "owner_id": identity(client, OWNER),
    }, LEAD, version=5), 201, schemas, "AuditPlanDetail")
    f1_id = found["findings"][0]["id"]
    f1_path = f"{path}/findings/{f1_id}"

    # G10a & G10b: Announcement-only remediation cannot be closed; return captures unmet_conditions.
    weak = checked(post(client, f"{f1_path}/remediation", {
        "summary": "僅内部宣導", "evidence_text": "已寄信提醒同仁",
    }, OWNER, version=6), 200, schemas, "AuditFindingReceipt")
    weak_sha = weak["finding"]["submissions"][0]["sha256"]
    refuse(client, runtime, lambda: post(client, f"{f1_path}/review", {
        "decision": "close", "submission_sha256": weak_sha, "note": "嘗試無證明結案",
    }, REVIEWER, version=7), 409, "AUDIT_OPERATING_PROOF_REQUIRED")
    returned = checked(post(client, f"{f1_path}/review", {
        "decision": "return", "submission_sha256": weak_sha, "note": "退回補證",
        "unmet_conditions": ["缺少新控制運作樣本證明", "未填寫根因分析"],
    }, REVIEWER, version=7), 200, schemas, "AuditPlanDetail")
    assert returned["findings"][0]["reviews"][-1]["unmet_conditions"] == ["缺少新控制運作樣本證明", "未填寫根因分析"]

    # Overdue extension preserves original due_on and overdue fact (G11).
    extension_clock(11)
    ext_req = checked(post(client, f"{f1_path}/extensions", {
        **EXTENSION_TEXT, "requested_due_on": day(20),
    }, OWNER, version=8), 201, schemas, "AuditFindingExtensionReceipt")["extension"]
    checked(post(client, f"{f1_path}/extensions/{ext_req['pending_id']}/decision", EXTENSION_APPROVE, REVIEWER, version=9), 200, schemas, "AuditFindingExtensionReceipt")

    # G8: Structured remediation with operating proof assets -> independent close.
    proof_asset = internal_asset(client, OWNER)
    strong = checked(post(client, f"{f1_path}/remediation", {
        "summary": "已導入核決前置閘門並完成抽測",
        "evidence_text": "附新樣本運作紀錄",
        "root_cause": "缺少核決前系統檢核",
        "corrective_actions": ["導入核決前置閘門", "新增例外日報檢核"],
        "evidence_asset_ids": [proof_asset],
        "control_period_start": day(0),
        "control_period_end": day(0),
    }, OWNER, version=10), 200, schemas, "AuditFindingReceipt")
    sub = strong["finding"]["submissions"][-1]
    assert sub["root_cause"] == "缺少核決前系統檢核" and sub["evidence_asset_ids"] == [proof_asset]
    refuse(client, runtime, lambda: post(client, f"{f1_path}/review", {
        "decision": "close", "recheck_sample_ids": [fresh_event(client, path)], "submission_sha256": sub["sha256"], "note": "不得兼任結案",
    }, OWNER_AUDITOR, version=11), 404, "AUDIT_PLAN_NOT_FOUND")
    closed_f1 = checked(post(client, f"{f1_path}/review", {
        "decision": "close", "recheck_sample_ids": [fresh_event(client, path)], "submission_sha256": sub["sha256"], "note": "獨立驗證運作有效",
    }, REVIEWER, version=11), 200, schemas, "AuditPlanDetail")
    assert closed_f1["findings"][0]["state"] == "closed"

    # G9: Recurrence finding linked to closed f1 preserves prior closure history.
    recurred = checked(post(client, f"{f1_path}/recurrence", {
        "title": "核決閘門再發缺失", "description": "新期間再發同類控制失效", "severity": "critical",
        "due_on": day(25), "workpaper_id": wp_id, "responsible_unit": "finance",
        "owner_id": identity(client, OWNER),
    }, LEAD, version=12), 201, schemas, "AuditPlanDetail")
    prior, f2 = recurred["findings"]
    assert prior == closed_f1["findings"][0]
    assert f2["related_finding_id"] == f1_id and f2["state"] == "open"

    # Close f2 and issue board report with G11 metrics.
    f2_path = f"{path}/findings/{f2['id']}"
    f2_rem = checked(post(client, f"{f2_path}/remediation", {
        **operating_proof(), "summary": "永久修復再發問題", "evidence_text": "完成新抽測",
        "evidence_asset_ids": [internal_asset(client, OWNER)],
    }, OWNER, version=13), 200, schemas, "AuditFindingReceipt")
    checked(post(client, f"{f2_path}/review", {
        "decision": "close", "recheck_sample_ids": [fresh_event(client, path)], "submission_sha256": f2_rem["finding"]["submissions"][-1]["sha256"],
        "note": "複查再發改善有效",
    }, REVIEWER, version=14), 200, schemas, "AuditPlanDetail")

    reported = checked(post(client, f"{path}/reports", {"note": "UX5 董事會總結報告", "due_start": day(0), "due_end": day(26)}, LEAD, version=15), 201, schemas, "AuditPlanDetail")
    report = reported["report"]
    assert report["policy_status"] == "TBD"
    assert report["overdue_count"] == 1
    assert report["extended_count"] == 1
    assert report["on_time_closed_count"] == 1
    assert report["due_count"] == 2
    assert report["on_time_rate"] == "0.5000"
    assert report["recurrence_count"] == 1
    assert report["recurrence_rate"] == "0.5000"
    assert report["residual_high_risk_count"] == 0
    assert reported["findings"][0]["effective_due_on"] == day(20)
    assert reported["findings"][0]["original_overdue"] is True
    assert len(reported["findings"][0]["extensions"]) == 1


@pytest.mark.parametrize("changed", [False, True])
def test_builtin_population_lock(platform, schemas, changed):
    from dataclasses import replace
    from modules.audit.service import APPROVE
    from tests.modules.audit.test_ux5_population_lock import POLICY
    from qa.test_ux_v4_audit import approve_plan

    client, runtime = platform
    audit = runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
    audit.sampling_policy = dict(POLICY, size=2)
    source = source_event(client)
    ledger = audit.evidence.service.finance.repository
    original = next(item for item in ledger.snapshot().audit_events if item.id == source["id"])
    failure = replace(original, id=str(uuid4()), outcome="failed")
    ledger.atomic(lambda state: state.audit_events.append(failure))
    path, _ = approve_plan(client, plan_body(client, source), LEAD, schemas)

    def sample(event, version):
        return post(client, path + "/samples", {"source_event_id": event.id, "selection_reason": "全查",
                                               "collection_minutes": 3}, version=version)

    checked(sample(original, 2), 201, schemas)
    source_event(client)  # unrelated M14 write and audited read
    assert len(get(client, path + "/source-events").json()["items"]) == 2
    if changed:
        ledger.atomic(lambda state: state.audit_events.append(replace(original, id=str(uuid4()))))
        denied(sample(failure, 3), 409, "AUDIT_POPULATION_CHANGED")
        return
    sampled = checked(sample(failure, 3), 201, schemas)
    checked(post(client, path + "/evidence-pack", {"note": "封存"}, version=4), 200, schemas)
    ids = [item["id"] for item in sampled["samples"]]
    checked(post(client, path + "/workpapers", {"sample_ids": ids, "title": "查核", "procedure": "核對",
                                                "conclusion": "已查核"}, version=5), 201, schemas)
    report = checked(post(client, path + "/reports", {"note": "完成"}, version=6), 201, schemas)
    assert report["report"]["sample_ids"] == ids
