"""UC-20-B Step 3 (G5a): responsible-unit explanations on audit workpapers."""
from __future__ import annotations

import json
from datetime import timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.types import Command, PlatformError, Principal, utc_now
from modules.audit.evidence import audit_schema
from qa.test_ux_v4_audit import fresh_event, operating_proof
from qa.test_ux_v4_audit import (
    LEAD, OTHER_OWNER, OWNER, PREFIX, REVIEWER, ExtendedSyntheticAuth, approve_plan, auth, checked, denied, get,
    identity, internal_asset, plan_body, platform, post, schemas, source_event,  # noqa: F401
)
from tests.modules.audit.test_ux5_idempotency_headers import deltas, snapshot
from tests.modules.audit.test_ux5_subflow_behavior import synthetic_control_population

RESPOND = "m14.respond_audit_workpaper"
OWNER_AUDITOR = "owner-auditor"
EXPLANATION = "已確認當時未完成簽核，僅補充管理單位說明，不改動原事件時間"
MISSING_NOTE = "查無當時核准原件，明示原紀錄不存在，後續改善另案辦理"


def day(offset: int) -> str:
    return (utc_now().date() + timedelta(days=offset)).isoformat()


def responses_of(response, status: int, version: int, replayed: bool | None = None) -> dict:
    assert response.status_code == status, response.text
    assert response.headers["ETag"] == f'"{version}"'
    if replayed is not None:
        assert response.headers["Idempotency-Replayed"] == str(replayed).lower()
    body = response.json()
    assert body.keys() == {"workpaper_responses"}
    view = body["workpaper_responses"]
    assert view["version"] == version
    return view


def refused(runtime, call, status: int, code: str, *, plan_path: str, recorded: str | None = None):
    """Assert zero business mutation and optionally exactly one denial audit entry."""
    before = snapshot(runtime.store)
    response = call()
    after = snapshot(runtime.store)
    denied(response, status, code)
    assert response.headers["content-type"] == "application/problem+json"
    assert "ETag" not in response.headers and "Idempotency-Replayed" not in response.headers
    assert (after[0], after[1], after[3]) == (before[0], before[1], before[3])
    added = after[2][len(before[2]):]
    assert after[2][:len(before[2])] == before[2]
    if recorded is None:
        assert not added
        return
    entry, = added
    assert (entry.action, entry.outcome, entry.redacted_changes) == (recorded, "denied", {code: "changed"})
    assert entry.resource_type == "audit_plan" and str(entry.resource_id) == plan_path.removeprefix("/plans/")
    assert entry.correlation_id == UUID(response.headers["X-Correlation-Id"])


@pytest.fixture
def case(platform, schemas, request):  # noqa: F811
    """A sealed plan at version 6 with one sample, one workpaper, and one finding owned by OWNER."""
    client, runtime = platform
    source = source_event(client)
    draft = plan_body(client, source, kind="project")
    with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
        plan_path, _ = approve_plan(client, draft, LEAD, schemas)
        sampled = checked(post(client, f"{plan_path}/samples", {
            "source_event_id": chosen["id"], "selection_reason": "合成選樣", "collection_minutes": 5,
        }, LEAD, version=2), 201, schemas, "AuditPlanDetail")
        sample_id = sampled["samples"][0]["id"]
        checked(post(client, f"{plan_path}/evidence-pack", {"note": "封存"}, LEAD, version=3),
                200, schemas, "AuditPlanDetail")
    paper = checked(post(client, f"{plan_path}/workpapers", {
        "title": "控制時序底稿", "procedure": "核對當時核准原件", "conclusion": "查有證據缺口，需管理單位說明",
        "sample_ids": [sample_id], "limitations": "缺原件", "control_precedence_verified": False,
        "missing_evidence": [{"kind": "signature", "status": "not_found"}],
    }, LEAD, version=4), 201, schemas, "AuditPlanDetail")
    workpaper_id = paper["workpapers"][0]["id"]
    version = 5
    if getattr(request, "param", None) == "gap":
        paper = checked(post(client, plan_path + "/workpapers", {
            "title": "簽署缺件", "procedure": "核對原件", "conclusion": "無法驗證",
            "sample_ids": [], "limitations": "缺原件", "control_precedence_verified": False,
            "missing_evidence": [{"kind": "research_signature", "status": "not_found"}],
        }, version=version), 201, schemas, "AuditPlanDetail")
        workpaper_id = paper["workpapers"][-1]["id"]
        version += 1
    found = checked(post(client, f"{plan_path}/findings", {
        "title": "需補說明與改善", "description": "請說明當時缺口原因", "severity": "high",
        "due_on": day(10), "workpaper_id": workpaper_id, "responsible_unit": "finance",
        "owner_id": identity(client, OWNER),
    }, LEAD, version=version), 201, schemas, "AuditPlanDetail")
    finding_id = found["findings"][0]["id"]

    authenticate = runtime.authenticator.authenticate

    def with_dual_personas(request):
        marker = request.headers.get("authorization")
        if marker == f"Bearer synthetic-{OWNER_AUDITOR}":
            owner = PERSONAS_BY_KEY[OWNER].principal()
            return Principal(owner.actor_id, owner.tenant_id, "test-owner-auditor", owner.roles | {"internal_auditor"})
        return authenticate(request)

    with patch.object(runtime.authenticator, "authenticate", with_dual_personas):
        yield {
            "client": client,
            "runtime": runtime,
            "plan_path": plan_path,
            "plan_id": plan_path.removeprefix("/plans/"),
            "sample_id": sample_id,
            "workpaper_id": workpaper_id,
            "finding_id": finding_id,
            "responses_path": f"{plan_path}/workpapers/{workpaper_id}/responses",
            "published": found,
            "source": source,
            "draft": draft,
        }


def send_raw(client, path, actor, raw, *headers):
    merged = [*auth(actor).items(), ("Content-Type", "application/json"), *headers]
    return client.post(PREFIX + path, headers=merged, content=raw)


def test_owner_appends_explanations_without_rewriting_original_evidence_or_conclusion(case, schemas):  # noqa: F811
    client, runtime = case["client"], case["runtime"]
    plan_path, path = case["plan_path"], case["responses_path"]
    evidence_path = f"{plan_path}/samples/{case['sample_id']}/evidence"
    original_evidence = checked(get(client, evidence_path, REVIEWER), 200, schemas, "AuditSourceSnapshot")

    before = snapshot(runtime.store)
    first = responses_of(post(client, path, {"explanation": EXPLANATION}, OWNER, version=6), 201, 7, replayed=False)
    assert first["plan_id"] == case["plan_id"] and first["workpaper_id"] == case["workpaper_id"]
    assert first["plan_state"] == "evidence_ready"
    row1, = first["responses"]
    assert row1["actor_id"] == identity(client, OWNER)
    assert row1["responsible_unit"] == "finance"
    assert row1["explanation"] == EXPLANATION
    assert row1["evidence_status"] == "supplemental_explanation"
    from modules.audit.population import digest
    paper = case["published"]["workpapers"][0]
    assert row1["workpaper_sha256"] == digest({k: v for k, v in paper.items() if k != "responses"})
    assert len(row1["workpaper_sha256"]) == 64 and len(row1["sha256"]) == 64

    second = responses_of(
        post(client, path, {"explanation": MISSING_NOTE, "evidence_status": "original_not_found"}, OWNER, version=7),
        201, 8, replayed=False,
    )
    assert len(second["responses"]) == 2
    assert second["responses"][0] == row1
    assert second["responses"][1]["evidence_status"] == "original_not_found"
    assert second["responses"][1]["explanation"] == MISSING_NOTE

    after = snapshot(runtime.store)
    assert deltas(before, after) == (0, 2, 2, 2)
    assert [entry.action for entry in after[2][-2:]] == [RESPOND, RESPOND]
    assert not any(text in str(after[1]) + str(after[2]) for text in (EXPLANATION, MISSING_NOTE))

    # Original evidence snapshot is byte-for-byte unchanged.
    assert checked(get(client, evidence_path, REVIEWER), 200, schemas, "AuditSourceSnapshot") == original_evidence

    # Published AuditPlanDetail keeps OpenAPI shape, strips responses, and keeps conclusion/finding unchanged.
    detail = checked(get(client, plan_path, LEAD), 200, schemas, "AuditPlanDetail")
    assert detail["version"] == 8
    assert detail["workpapers"] == case["published"]["workpapers"]
    assert detail["findings"] == case["published"]["findings"]
    assert detail["findings"][0]["state"] == "open"
    assert detail["findings"][0]["submissions"] == []

    # Owner, lead, and reviewer all read the exact same entries; owner gets no auditor fields.
    for reader in (OWNER, LEAD, REVIEWER):
        fetched = get(client, path, reader)
        assert fetched.status_code == 200, fetched.text
        assert fetched.headers["ETag"] == '"8"'
        assert fetched.json() == second
    owner_text = json.dumps(second)
    for secret_key in ("sample_ids", "source_event_id", "procedure", "conclusion", "snapshot"):
        assert secret_key not in owner_text

    # Explanation never counts as remediation submission: independent review is still blocked.
    finding_path = f"{plan_path}/findings/{case['finding_id']}"
    refused(
        runtime,
        lambda: post(client, f"{finding_path}/review", {
            "decision": "close", "submission_sha256": "a" * 64, "note": "誤以說明當改善",
        }, REVIEWER, version=8),
        409, "AUDIT_FINDING_STATE_CONFLICT", plan_path=plan_path,
    )

    # Full lifecycle through remediation, close, and board report succeeds; reported plan blocks new responses.
    rem = checked(post(client, f"{finding_path}/remediation", {
        "summary": "已補控制", "evidence_text": "新運作樣本",
        **operating_proof(), "evidence_asset_ids": [internal_asset(client, OWNER)],
    }, OWNER, version=8), 200, schemas, "AuditFindingReceipt")
    sub_sha = rem["finding"]["submissions"][0]["sha256"]
    checked(post(client, f"{finding_path}/review", {
        "decision": "close", "recheck_sample_ids": [fresh_event(client, plan_path)], "submission_sha256": sub_sha, "note": "獨立結案",
    }, REVIEWER, version=9), 200, schemas, "AuditPlanDetail")
    reported = checked(post(client, f"{plan_path}/reports", {"note": "董事會報告"}, LEAD, version=10),
                       201, schemas, "AuditPlanDetail")
    assert reported["state"] == "reported" and len(reported["report"]["report_sha256"]) == 64

    refused(
        runtime,
        lambda: post(client, path, {"explanation": "報告後不得補寫"}, OWNER, version=11),
        409, "AUDIT_STATE_CONFLICT", plan_path=plan_path,
    )
    after_report = get(client, path, OWNER)
    assert after_report.status_code == 200 and after_report.json()["plan_state"] == "reported"
    assert len(after_report.json()["responses"]) == 2


def test_multi_owner_isolation_and_other_workpaper_boundary(case, schemas):  # noqa: F811
    client, runtime = case["client"], case["runtime"]
    plan_path, path = case["plan_path"], case["responses_path"]

    # Add a second finding owned by OTHER_OWNER on the SAME workpaper.
    checked(post(client, f"{plan_path}/findings", {
        "title": "客服單位缺失", "description": "請客服補充說明", "severity": "medium",
        "due_on": day(12), "workpaper_id": case["workpaper_id"], "responsible_unit": "customer_service",
        "owner_id": identity(client, OTHER_OWNER),
    }, LEAD, version=6), 201, schemas, "AuditPlanDetail")

    # Add a SECOND workpaper with a finding owned ONLY by OWNER.
    paper2_plan = checked(post(client, f"{plan_path}/workpapers", {
        "title": "僅財會底稿", "procedure": "核對財會紀錄", "conclusion": "僅財會責任",
        "sample_ids": [case["sample_id"]],
    }, LEAD, version=7), 201, schemas, "AuditPlanDetail")
    workpaper2_id = paper2_plan["workpapers"][1]["id"]
    checked(post(client, f"{plan_path}/findings", {
        "title": "僅財會缺失", "description": "僅財會回應", "severity": "low",
        "due_on": day(15), "workpaper_id": workpaper2_id, "responsible_unit": "finance",
        "owner_id": identity(client, OWNER),
    }, LEAD, version=8), 201, schemas, "AuditPlanDetail")
    path2 = f"{plan_path}/workpapers/{workpaper2_id}/responses"

    owner_view = responses_of(post(client, path, {"explanation": "財會說明"}, OWNER, version=9), 201, 10)
    other_view = responses_of(post(client, path, {"explanation": "客服說明"}, OTHER_OWNER, version=10), 201, 11)

    assert [r["explanation"] for r in owner_view["responses"]] == ["財會說明"]
    assert [r["explanation"] for r in other_view["responses"]] == ["客服說明"]
    assert [r["explanation"] for r in get(client, path, OWNER).json()["responses"]] == ["財會說明"]
    assert [r["explanation"] for r in get(client, path, OTHER_OWNER).json()["responses"]] == ["客服說明"]
    for auditor in (LEAD, REVIEWER):
        full = get(client, path, auditor).json()
        assert [(r["responsible_unit"], r["explanation"]) for r in full["responses"]] == [
            ("finance", "財會說明"), ("customer_service", "客服說明"),
        ]

    # OTHER_OWNER owns no finding on workpaper2 -> 404 on both GET and POST (POST audited).
    denied(get(client, path2, OTHER_OWNER), 404, "AUDIT_WORKPAPER_NOT_FOUND")
    refused(
        runtime,
        lambda: post(client, path2, {"explanation": "越權底稿"}, OTHER_OWNER, version=11),
        404, "AUDIT_WORKPAPER_NOT_FOUND", plan_path=plan_path, recorded=RESPOND,
    )


def test_authorization_and_sod_refusals_leave_zero_mutations_and_audit(case, schemas):  # noqa: F811
    client, runtime = case["client"], case["runtime"]
    plan_path, path = case["plan_path"], case["responses_path"]

    # Unauthenticated requests.
    assert client.get(PREFIX + path).status_code == 401
    assert client.post(PREFIX + path, json={"explanation": EXPLANATION}).status_code == 401

    for actor, status, code in (
        ("audit-service", 403, "AUDIT_STAFF_REQUIRED"),
        ("member-a", 403, "AUTHORIZATION_DENIED"),
        (OTHER_OWNER, 404, "AUDIT_WORKPAPER_NOT_FOUND"),
        ("dual-auditor", 404, "AUDIT_WORKPAPER_NOT_FOUND"),
        ("outside-tenant", 404, "AUDIT_PLAN_NOT_FOUND"),
        ("platform-admin", 404, "AUDIT_WORKPAPER_NOT_FOUND"),
    ):
        denied(get(client, path, actor), status, code)

    for actor, status, code in (
        ("audit-service", 403, "AUTHORIZATION_DENIED"),
        ("member-a", 403, "AUTHORIZATION_DENIED"),
        (LEAD, 403, "AUTHORIZATION_DENIED"),
        (REVIEWER, 403, "AUTHORIZATION_DENIED"),
        (OTHER_OWNER, 404, "AUDIT_WORKPAPER_NOT_FOUND"),
        ("dual-auditor", 403, "AUTHORIZATION_DENIED"),
        ("outside-tenant", 404, "AUDIT_PLAN_NOT_FOUND"),
        ("platform-admin", 403, "AUTHORIZATION_DENIED"),
    ):
        refused(
            runtime,
            lambda: post(client, path, {"explanation": EXPLANATION}, actor, version=6),
            status, code, plan_path=plan_path, recorded=RESPOND,
        )

    # Denial for outside-tenant is recorded in the caller's own tenant without body text.
    own_audits = runtime.store.audits(PERSONAS_BY_KEY[OWNER].principal().tenant_id)
    assert not any(entry.actor_id == UUID(int=92) for entry in own_audits)
    outside_entry, = runtime.store.audits(UUID(int=93))
    assert outside_entry.actor_id == UUID(int=92) and EXPLANATION not in str(outside_entry)

    # Owner who also holds internal_auditor (not assigned to the plan) may explain,
    # but still cannot read the plan, read raw evidence, or review their own finding.
    created = responses_of(post(client, path, {"explanation": "雙角色責任人說明"}, OWNER_AUDITOR, version=6), 201, 7)
    assert len(created["responses"]) == 1
    assert get(client, path, OWNER_AUDITOR).status_code == 200
    denied(get(client, plan_path, OWNER_AUDITOR), 404, "AUDIT_PLAN_NOT_FOUND")
    denied(get(client, f"{plan_path}/samples/{case['sample_id']}/evidence", OWNER_AUDITOR), 404, "AUDIT_PLAN_NOT_FOUND")

    # Primary boundary refuses assigning the lead as a finding owner; defense-in-depth
    # guard in _respond_workpaper also blocks lead/reviewer even on pre-existing data.
    refused(
        runtime,
        lambda: post(client, f"{plan_path}/findings", {
            "title": "主查雙重身分測試", "description": "測試 SoD", "severity": "low",
            "due_on": day(12), "workpaper_id": case["workpaper_id"], "responsible_unit": "finance",
            "owner_id": identity(client, LEAD),
        }, LEAD, version=7),
        422, "AUDIT_REMEDIATION_ASSIGNMENT_INVALID", plan_path=plan_path,
    )
    from copy import deepcopy
    from modules.audit.service import APPROVE

    audit_service = runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
    stored_plan = deepcopy(runtime.store.aggregate(SYNTHETIC_TENANT_ID, "audit_plan", UUID(case["plan_id"])).state)
    stored_plan["findings"][0]["owner_id"] = stored_plan["lead_id"]
    lead_owner = PERSONAS_BY_KEY[LEAD].principal()
    lead_owner = Principal(lead_owner.actor_id, lead_owner.tenant_id, "test-lead-owner",
                           lead_owner.roles | {"control_remediation_owner"})
    cmd = Command(RESPOND, "audit_plan", UUID(case["plan_id"]), 7, str(uuid4()),
                  {"workpaper_id": case["workpaper_id"], "explanation": "主查冒充單位說明"}, uuid4())
    with pytest.raises(PlatformError) as exc_info:
        audit_service._respond_workpaper(stored_plan, cmd, lead_owner)
    assert (exc_info.value.status, exc_info.value.code) == (403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED")
    assert len(stored_plan["workpapers"][0]["responses"]) == 1


def test_closed_findings_block_new_responses_but_keep_read(case, schemas):  # noqa: F811
    client, runtime = case["client"], case["runtime"]
    plan_path, path = case["plan_path"], case["responses_path"]
    finding_path = f"{plan_path}/findings/{case['finding_id']}"

    rem = checked(post(client, f"{finding_path}/remediation", {
        "summary": "已改善", "evidence_text": "新控制運作樣本", **operating_proof(), "evidence_asset_ids": [internal_asset(client, OWNER)],
    }, OWNER, version=6), 200, schemas, "AuditFindingReceipt")
    sub_sha = rem["finding"]["submissions"][0]["sha256"]
    checked(post(client, f"{finding_path}/review", {
        "decision": "close", "recheck_sample_ids": [fresh_event(client, plan_path)], "submission_sha256": sub_sha, "note": "確認有效",
    }, REVIEWER, version=7), 200, schemas, "AuditPlanDetail")

    refused(
        runtime,
        lambda: post(client, path, {"explanation": "結案後不得補說明"}, OWNER, version=8),
        409, "AUDIT_FINDING_STATE_CONFLICT", plan_path=plan_path,
    )
    assert get(client, path, OWNER).status_code == 200
    assert get(client, path, OWNER).json()["responses"] == []


def test_headers_idempotency_json_and_bus_validation(case):
    client, runtime = case["client"], case["runtime"]
    plan_path, path = case["plan_path"], case["responses_path"]
    body = {"explanation": EXPLANATION, "evidence_status": "supplemental_explanation"}
    raw = json.dumps(body)
    key = ("Idempotency-Key", str(uuid4()))
    match = ("If-Match", '"6"')

    for headers, status, code in (
        ([key], 428, "AUDIT_IF_MATCH_REQUIRED"),
        ([key, ("If-Match", "6")], 422, "AUDIT_ETAG_INVALID"),
        ([key, ("If-Match", 'W/"6"')], 422, "AUDIT_ETAG_INVALID"),
        ([key, ("If-Match", "*")], 422, "AUDIT_ETAG_INVALID"),
        ([key, match, match], 422, "AUDIT_ETAG_INVALID"),
        ([key, ("If-Match", '"5"')], 412, "STALE_AGGREGATE_VERSION"),
        ([key, ("If-Match", '"7"')], 412, "STALE_AGGREGATE_VERSION"),
        ([match], 428, "IDEMPOTENCY_KEY_REQUIRED"),
        ([match, key, key], 428, "IDEMPOTENCY_KEY_REQUIRED"),
        ([match, ("Idempotency-Key", "short")], 428, "IDEMPOTENCY_KEY_REQUIRED"),
    ):
        refused(runtime, lambda: send_raw(client, path, OWNER, raw, *headers), status, code, plan_path=plan_path)

    for bad_raw in (
        '{"explanation":"a","explanation":"b"}',
        "",
        "{",
        b'{"explanation":"\xff"}',
    ):
        refused(runtime, lambda: send_raw(client, path, OWNER, bad_raw, key, match), 400, "AUDIT_INVALID_JSON", plan_path=plan_path)

    for bad_body in (
        [],
        None,
        {},
        {"explanation": 123},
        {"explanation": ""},
        {"explanation": "字" * 2001},
        {"explanation": EXPLANATION, "evidence_status": "unknown_status"},
        {"explanation": EXPLANATION, "workpaper_id": case["workpaper_id"]},
        {"explanation": EXPLANATION, "occurred_at": "2020-01-01T00:00:00Z"},
        {"explanation": EXPLANATION, "conclusion": "覆寫結論"},
        {"explanation": EXPLANATION, "state": "closed"},
    ):
        refused(
            runtime,
            lambda: send_raw(client, path, OWNER, json.dumps(bad_body), key, match),
            422, "AUDIT_INVALID_REQUEST", plan_path=plan_path,
        )

    refused(
        runtime,
        lambda: send_raw(client, path, OWNER, json.dumps({"explanation": "  \n "}), key, match),
        422, "AUDIT_REQUIRED_TEXT", plan_path=plan_path,
    )

    # Direct CommandBus execution also validates payload strictly.
    owner_principal = PERSONAS_BY_KEY[OWNER].principal()
    for invalid_payload in (
        {"workpaper_id": case["workpaper_id"], "explanation": "   "},
        {"workpaper_id": case["workpaper_id"], "explanation": EXPLANATION, "extra": "x"},
        {"workpaper_id": "not-a-uuid", "explanation": EXPLANATION},
    ):
        with pytest.raises(PlatformError) as exc_info:
            runtime.commands.execute(
                Command(
                    RESPOND, "audit_plan", UUID(case["plan_id"]), 6, str(uuid4()), invalid_payload, uuid4(),
                ),
                owner_principal,
            )
        assert (exc_info.value.status, exc_info.value.code) == (422, "AUDIT_INVALID_REQUEST")

    # Idempotent replay and payload conflict.
    first = responses_of(post(client, path, body, OWNER, version=6, key="explain-once"), 201, 7, replayed=False)
    committed = snapshot(runtime.store)
    upper = f"{plan_path}/workpapers/{case['workpaper_id'].upper()}/responses"
    replay = post(client, upper, body, OWNER, version=6, key="explain-once")
    assert responses_of(replay, 201, 7, replayed=True) == first
    assert snapshot(runtime.store) == committed
    refused(
        runtime,
        lambda: post(client, path, {"explanation": "異內容衝突"}, OWNER, version=6, key="explain-once"),
        409, "IDEMPOTENCY_PAYLOAD_CONFLICT", plan_path=plan_path,
    )


def test_operating_proof_bound_to_tenant_and_plan(case):
    client, runtime = case["client"], case["runtime"]
    path = case["plan_path"]
    finding = f"{path}/findings/{case['finding_id']}"
    assignment = get(client, "/workspace", OWNER).json()["assignments"][0]
    assert assignment["requested_evidence"] == ["signature"]
    assert assignment["response_workpaper_id"] == case["workpaper_id"]
    body = {"summary": "修正", "evidence_text": "改善紀錄", **operating_proof()}
    bad = {**body, "evidence_asset_ids": [str(uuid4())]}
    refused(runtime, lambda: post(client, finding + "/remediation", bad, OWNER, version=6),
            422, "AUDIT_INVALID_REQUEST", plan_path=path)
    valid = {**body, "evidence_asset_ids": [internal_asset(client, OWNER)]}
    receipt = post(client, finding + "/remediation", valid, OWNER, version=6).json()
    review = {"decision": "close", "note": "異人複查", "submission_sha256": receipt["finding"]["submissions"][0]["sha256"]}
    refused(runtime, lambda: post(client, finding + "/review", {**review, "decision": "return"},
                                 REVIEWER, version=7), 422, "AUDIT_INVALID_REQUEST", plan_path=path)
    for samples in ([], [str(uuid4())]):
        refused(runtime, lambda: post(client, finding + "/review", {**review, "recheck_sample_ids": samples},
                                     REVIEWER, version=7), 422, "AUDIT_INVALID_REQUEST", plan_path=path)
    new_id = fresh_event(client, path)
    closed = post(client, finding + "/review", {**review, "recheck_sample_ids": [new_id]}, REVIEWER, version=7).json()
    assert closed["findings"][0]["state"] == "closed"
    assert closed["evidence_pack"] == case["published"]["evidence_pack"]
    assert closed["samples"] == case["published"]["samples"]
    assert closed["findings"][0]["reviews"][0]["recheck_sample_ids"] == [new_id]
    assert "recheck_originals" not in closed["findings"][0]["reviews"][0]
    owner = get(client, "/workspace", OWNER).json()["assignments"][0]
    assert owner["state"] == "closed" and new_id not in str(owner)
    stored = runtime.store.aggregate(SYNTHETIC_TENANT_ID, "audit_plan", UUID(case["plan_id"])).state
    review = stored["findings"][0]["reviews"][0]
    captured, = review["recheck_originals"]
    from modules.audit.population import digest
    assert digest(captured["snapshot"]) == captured["source_sha256"]
    assert captured["snapshot"]["id"] == new_id and captured["captured_by"] == review["actor_id"]



def test_governance_interim_report_preserves_unresolved_risk(case):
    client = case["client"]
    path = case["plan_path"]
    response = post(client, path + "/reports", {"note": "期中未解高風險", "interim": True}, LEAD, version=6)
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["state"] == "evidence_ready" and saved["report"] is None
    interim = saved["report_history"][-1]
    assert interim["residual_high_risk_count"] == 1
    assert interim["due_count"] == 0 and interim["on_time_rate"] is None
    assert interim["finding_ids"] == [case["finding_id"]]
    route = path + "/report-deliveries"
    delivery = {"report_id": interim["id"], "report_sha256": interim["report_sha256"], "channel": "board",
                "stage": "sent", "reference": "合成送件單", "asset_id": internal_asset(client)}
    premature = post(client, route, {**delivery, "stage": "received"}, LEAD, version=7)
    denied(premature, 409, "AUDIT_DELIVERY_SEQUENCE_INVALID")
    sent = post(client, route, delivery, LEAD, version=7)
    assert sent.status_code == 201 and sent.json()["report_deliveries"][0]["stage"] == "sent"
    received = {**delivery, "stage": "received", "reference": "合成收件單", "asset_id": internal_asset(client)}
    denied(post(client, route, received, REVIEWER, version=8), 403, "AUDIT_LEAD_REQUIRED")
    result = post(client, route, received, LEAD, version=8)
    assert result.status_code == 201
    assert [entry["stage"] for entry in result.json()["report_deliveries"]] == ["sent", "received"]
    assert result.json()["report_history"] == [interim]


def test_request_original_before_finding_with_limited_owner_inbox(case):
    client = case["client"]
    path = case["plan_path"]
    body = {"title": "索取當時版本", "procedure": "核對簽署", "conclusion": "原件待補",
            "sample_ids": [case["sample_id"]], "missing_evidence": [{"kind": "原始簽署", "status": "unavailable"}],
            "requested_owner_id": identity(client, OTHER_OWNER)}
    created = post(client, path + "/workpapers", body, LEAD, version=6)
    assert created.status_code == 201, created.text
    paper = created.json()["workpapers"][-1]
    inbox = get(client, "/workspace", OTHER_OWNER).json()
    assert inbox["plans"] == inbox["assignments"] == []
    assert inbox["evidence_requests"] == [{"response_workpaper_id": paper["id"], "plan_id": case["plan_id"],
                                            "version": 7, "requested_evidence": ["原始簽署"]}]
    response_path = path + "/workpapers/" + paper["id"] + "/responses"
    denied(get(client, response_path, OWNER), 404, "AUDIT_WORKPAPER_NOT_FOUND")
    saved = post(client, response_path, {"explanation": "原件未保存", "evidence_status": "original_not_found"},
                 OTHER_OWNER, version=7)
    assert saved.status_code == 201, saved.text
    assert get(client, response_path, LEAD).json()["responses"][0]["explanation"] == "原件未保存"

def test_valid_asset_alone_does_not_replace_operating_details(case):
    from tests.modules.audit.test_ux5_evidence_isolation import grant_sample_access

    client, runtime = case["client"], case["runtime"]
    path = case["plan_path"]
    finding = f"{path}/findings/{case['finding_id']}"
    submission = post(client, finding + "/remediation", {
        "summary": "公告", "evidence_text": "僅附件", "evidence_asset_ids": [internal_asset(client, OWNER)],
    }, OWNER, version=6).json()["finding"]["submissions"][0]
    review = {"decision": "close", "note": "抽測", "submission_sha256": submission["sha256"],
              "recheck_sample_ids": [case["sample_id"]]}
    refused(runtime, lambda: post(client, finding + "/review", review, REVIEWER, version=7),
            409, "AUDIT_OPERATING_PROOF_REQUIRED", plan_path=path)
    assert get(client, path, LEAD).json()["findings"][0]["state"] == "submitted"
    grant_sample_access(client, path, LEAD, 7)
    denied(get(client, path + "/source-events", REVIEWER, recheck_finding_id=case["finding_id"]),
           409, "AUDIT_OPERATING_PROOF_REQUIRED")


@pytest.mark.parametrize("scenario", ["cross_day", "new_subject", "read", "early_period", "future_end"])
def test_recheck_window(case, scenario):
    client, runtime = case["client"], case["runtime"]
    path = case["plan_path"]
    finding = f"{path}/findings/{case['finding_id']}"
    base = utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
    submit = base + timedelta(days=9)
    check = base + timedelta(days=10)
    body = {"summary": "修正", "evidence_text": "改善紀錄", **operating_proof(),
            "control_period_start": day(2), "control_period_end": day(8),
            "evidence_asset_ids": [internal_asset(client, OWNER)]}
    if scenario == "early_period":
        body["control_period_start"] = day(-1)
    if scenario == "future_end":
        body["control_period_end"] = day(11)
    if scenario in ("read", "new_subject"):
        body.update(operating_proof())
        submit = utc_now()
        check = submit + timedelta(seconds=30)
    with patch("modules.audit.evidence.utc_now", return_value=submit):
        if scenario in ("early_period", "future_end"):
            refused(runtime, lambda: post(client, finding + "/remediation", body, OWNER, version=6),
                    422, "AUDIT_INVALID_REQUEST", plan_path=path)
            assert get(client, path).json()["findings"][0]["state"] == "open"
            return
        receipt = post(client, finding + "/remediation", body, OWNER, version=6).json()
    review = {"decision": "close", "note": "異人複查",
              "submission_sha256": receipt["finding"]["submissions"][0]["sha256"]}

    def close(event_id):
        return post(client, finding + "/review", {**review, "recheck_sample_ids": [event_id]}, REVIEWER, version=7)

    with patch("modules.audit.evidence.utc_now", return_value=check):
        if scenario == "read":
            invalid = [fresh_event(client, path, action="m14." + action) for action in
                       ("get_accounting_export", "get_revenue_run", "list_accounting_exports")]
        elif scenario == "cross_day":
            invalid = [case["sample_id"], case["published"]["samples"][0]["source"]["id"],
                       *(fresh_event(client, path, occurred_at=t) for t in
                         (base + timedelta(days=5), submit, check + timedelta(seconds=1))),
                       fresh_event(client, path, occurred_at=check, classification="aml_restricted"),
                       fresh_event(client, path, occurred_at=check, tenant_id=str(uuid4())),
                       fresh_event(client, path, occurred_at=check, aggregate_id=str(uuid4())),
                       fresh_event(client, path, occurred_at=check, aggregate_type="payment")]
        else:
            invalid = []
        for event_id in invalid:
            refused(runtime, lambda: close(event_id), 422, "AUDIT_INVALID_REQUEST", plan_path=path)
            assert get(client, path).json()["findings"][0]["state"] == "submitted"
        if scenario == "read":
            return
        event_id = (source_event(client)["id"] if scenario == "new_subject" else
                    fresh_event(client, path, occurred_at=submit + timedelta(hours=12)))
        result = close(event_id)
        assert result.status_code == 200, result.text
        closed = result.json()
        assert closed["findings"][0]["state"] == "closed"
        assert closed["findings"][0]["reviews"][0]["recheck_sample_ids"] == [event_id]
        assert closed["evidence_pack"] == case["published"]["evidence_pack"]
        assert post(client, path + "/reports", {"note": "結案報告"}, LEAD, version=8).status_code == 201


def test_read_sample(platform, schemas):
    """Only the GET is linked to this paper, even though the entire population is sealed."""
    from dataclasses import replace
    from modules.audit.service import APPROVE
    from tests.modules.audit.test_ux5_population_lock import POLICY

    client, runtime = platform
    audit = runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
    ledger = audit.evidence.service.finance.repository

    def export():
        response = post(client, "/evidence-exports", {
            "scope": "customer", "subject_id": str(uuid4()), "purpose": "internal_audit",
            "include_restricted_aml": False, "approval_record_id": internal_asset(client),
            "expires_at": (utc_now() + timedelta(days=1)).isoformat(),
        }, LEAD)
        assert response.status_code == 202, response.text
        return response.json()["id"]

    def read(subject, actor):
        assert get(client, f"/evidence-exports/{subject}", actor).status_code == 200
        row = ledger.snapshot().audit_events[-1]
        assert row.action.endswith("get_evidence_export") and row.actor_id == identity(client, actor)
        return row

    original = export()
    create = ledger.snapshot().audit_events[-1]
    sampled = read(original, LEAD)
    failure = replace(create, id=str(uuid4()), outcome="failed")
    ledger.atomic(lambda state: state.audit_events.append(failure))
    audit.sampling_policy = dict(POLICY, size=3)
    path, _ = approve_plan(client, plan_body(client, vars(sampled)), LEAD, schemas)
    for version, row in enumerate((create, sampled, failure), 2):
        checked(post(client, path + "/samples", {"source_event_id": row.id, "selection_reason": "全查",
                                                 "collection_minutes": 3}, version=version), 201, schemas)
    sealed = checked(post(client, path + "/evidence-pack", {"note": "封存"}, version=5), 200, schemas)
    sample_id, = [s["id"] for s in sealed["samples"] if s["source"]["id"] == sampled.id]
    paper = checked(post(client, path + "/workpapers", {"sample_ids": [sample_id], "title": "讀取控制",
                    "procedure": "查核調閱", "conclusion": "需改善"}, version=6), 201, schemas)
    # Every sealed sample needs a conclusion for reporting. Keep writes off the finding's paper.
    writes = [s["id"] for s in sealed["samples"] if s["id"] != sample_id]
    checked(post(client, path + "/workpapers", {"sample_ids": writes, "title": "建立控制",
                 "procedure": "核對成功和失敗紀錄", "conclusion": "已驗證"}, version=7), 201, schemas)
    found = checked(post(client, path + "/findings", {
        "title": "調閱缺失", "description": "補強查核", "severity": "high", "due_on": day(10),
        "workpaper_id": paper["workpapers"][0]["id"], "responsible_unit": "finance",
        "owner_id": identity(client, OWNER)}, version=8), 201, schemas)
    finding = path + "/findings/" + found["findings"][0]["id"]
    early = read(original, LEAD)
    receipt = post(client, finding + "/remediation", {"summary": "改善", "evidence_text": "運作紀錄",
                   **operating_proof(), "evidence_asset_ids": [internal_asset(client, OWNER)]}, OWNER, version=9).json()

    def close(*ids):
        return post(client, finding + "/review", {"decision": "close", "note": "調閱複查",
                    "submission_sha256": receipt["finding"]["submissions"][0]["sha256"],
                    "recheck_sample_ids": list(ids)}, REVIEWER, version=10)

    other = export()
    for invalid in (early.id, read(original, REVIEWER).id, read(other, REVIEWER).id,
                    fresh_event(client, path, action="m14.list_evidence_exports"),
                    fresh_event(client, path, action=sampled.action, actor_id=None),
                    fresh_event(client, path, action=sampled.action, classification="aml_restricted"),
                    fresh_event(client, path, action=sampled.action, tenant_id=str(uuid4())),
                    fresh_event(client, path, action=create.action)):
        refused(runtime, lambda: close(invalid), 422, "AUDIT_INVALID_REQUEST", plan_path=path)
    valid = [read(subject, LEAD).id for subject in (original, other)]
    closed = checked(close(*valid), 200, schemas)
    assert closed["findings"][0]["state"] == "closed"
    assert closed["findings"][0]["reviews"][0]["recheck_sample_ids"] == valid
    assert closed["evidence_pack"] == sealed["evidence_pack"]
    checked(post(client, path + "/reports", {"note": "結案報告"}, version=11), 201, schemas)


@pytest.mark.parametrize("case", ["gap", "write", "restricted"], indirect=True)
def test_independent_write_candidates(case, request, schemas):
    from tests.modules.audit.test_ux5_evidence_isolation import grant_sample_access

    mode = request.node.callspec.params["case"]
    client, runtime = case["client"], case["runtime"]
    path, plan = case["plan_path"], case["published"]
    version = plan["version"]
    finding = f"{path}/findings/{case['finding_id']}"
    early = fresh_event(client, path)
    receipt = checked(post(client, finding + "/remediation", {
        "summary": "改善", "evidence_text": "運作紀錄", **operating_proof(),
        "evidence_asset_ids": [internal_asset(client, OWNER)],
    }, OWNER, version=version), 200, schemas)
    version += 1

    def close(event):
        return post(client, finding + "/review", {
            "decision": "close", "note": "獨立驗證",
            "submission_sha256": receipt["finding"]["submissions"][-1]["sha256"],
            "recheck_sample_ids": [event],
        }, REVIEWER, version=version)

    restricted = fresh_event(client, path, classification="aml_restricted")
    for invalid in (early, plan["samples"][0]["source"]["id"], restricted,
                    fresh_event(client, path, tenant_id=str(uuid4())),
                    fresh_event(client, path, action="m14.get_evidence_export"),
                    fresh_event(client, path, aggregate_id=str(uuid4()))):
        refused(runtime, lambda: close(invalid), 422, "AUDIT_INVALID_REQUEST", plan_path=path)
    if mode == "restricted":
        params = {"recheck_finding_id": case["finding_id"]}
        route = path + "/source-events"
        denied(get(client, route, REVIEWER, **params), 409, "AUDIT_RESTRICTED_ACCESS_REQUIRED")
        grant_sample_access(client, path, LEAD, version)
        version += 2
        outside = fresh_event(client, path, classification="aml_restricted", aggregate_id=str(uuid4()))
        refused(runtime, lambda: close(outside), 422, "AUDIT_INVALID_REQUEST", plan_path=path)
        fresh_event(client, path, classification="aml_restricted", actor_id=identity(client, REVIEWER))
        items = checked(get(client, route, REVIEWER, **params), 200, schemas, "AuditScopedSourceList")["items"]
        assert [item["id"] for item in items] == [restricted]
        assert "actor_id" not in items[0]
        denied(get(client, route, LEAD, **params), 403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED")
        assert restricted not in get(client, route, REVIEWER).text
        assert all(row["action"] == "restricted" for row in get(client, "/events", REVIEWER, limit=200).json()["items"]
                   if row["id"] == restricted)
        valid = restricted
    else:
        own = fresh_event(client, path, actor_id=identity(client, REVIEWER).upper())
        refused(runtime, lambda: close(own), 422, "AUDIT_INVALID_REQUEST", plan_path=path)
        valid = fresh_event(client, path)
    closed = checked(close(valid), 200, schemas, "AuditPlanDetail")
    assert closed["findings"][0]["state"] == "closed"
    if mode == "restricted":
        denied(get(client, route, REVIEWER, **params), 409, "AUDIT_FINDING_STATE_CONFLICT")
    assert closed["workpapers"] == plan["workpapers"]
    assert closed["evidence_pack"] == plan["evidence_pack"]
    checked(post(client, path + "/reports", {"note": "正式報告"}, version=version + 1), 201, schemas)
