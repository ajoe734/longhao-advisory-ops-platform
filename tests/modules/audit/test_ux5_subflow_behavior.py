"""UC-20-A, B and C subflow behavior verification through mounted /api/v1/audit HTTP routes.

Uses in-memory storage and synthetic identities reused from qa.test_ux_v4_audit and
tests.modules.audit.test_ux5_population_lock. All former G1-G12 product gaps against
docs/ux-v5/text/UC_20.txt are resolved with zero strict xfails; see
tests/modules/audit/ux5-audit-acceptance.md and tests/modules/audit/ux5-subflow-behavior.md.
No storage state is mutated directly; runtime.store is read solely to verify audit/outbox/receipt deltas.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest

from qa.test_ux_v4_audit import PLAN_DETAILS
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import Principal, utc_now
from modules.audit.service import APPROVE, REPORT, SEAL
from qa.test_ux_v4_audit import fresh_event, operating_proof
from qa.test_ux_v4_audit import (
    LEAD,
    OTHER_OWNER,
    OWNER,
    PREFIX,
    REVIEWER,
    ExtendedSyntheticAuth,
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
from tests.modules.audit.test_ux5_evidence_isolation import grant_sample_access, synthetic_event_population
from tests.modules.audit.test_ux5_idempotency_headers import deltas, snapshot
from tests.modules.audit.test_ux5_population_lock import (
    MANIFEST,
    ORIGINALS,
    OTHER,
    POLICY,
    PERIOD,
    Source,
    digest,
    event,
    selected,
    synthetic_control_population,
)

OWNER_AUDITOR = "owner-auditor"
EXTENSION_TEXT = {
    "reason": "供應商延後交付運作紀錄",
    "interim_controls": "每日人工雙核並保留檢核表",
    "residual_risk": "人工覆核期間仍可能遺漏單筆例外",
}
EXTENSION_APPROVE = {"decision": "approve", "note": "已核對暫時控制與殘餘風險"}


class SubflowSyntheticAuth(ExtendedSyntheticAuth):
    """Add an owner principal who also holds internal_auditor to test SoD boundaries."""

    def authenticate(self, request):
        if request.headers.get("authorization") == "Bearer synthetic-beneficiary":
            reviewer = PERSONAS_BY_KEY[REVIEWER].principal()
            return Principal(reviewer.actor_id, reviewer.tenant_id, "beneficiary",
                             reviewer.roles | {"compliance_supervisor"})
        if request.headers.get("authorization") == f"Bearer synthetic-{OWNER_AUDITOR}":
            owner = PERSONAS_BY_KEY[OWNER].principal()
            return Principal(
                owner.actor_id,
                owner.tenant_id,
                "test-owner-auditor",
                owner.roles | {"internal_auditor"},
            )
        return super().authenticate(request)


@pytest.fixture
def platform():
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test"),
        authenticator=SubflowSyntheticAuth(),
    )
    with TestClient(create_app(runtime)) as client:
        yield client, runtime


@pytest.fixture
def population_desk(platform, monkeypatch):
    client, runtime = platform
    audit = runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
    source = Source()
    monkeypatch.setattr(audit.evidence, "service", source)
    monkeypatch.setattr(audit, "sampling_policy", deepcopy(POLICY))
    yield client, runtime, source


@pytest.fixture
def extension_clock(monkeypatch):
    """Move only the extension module's clock. Stored evidence is never edited."""

    def move(offset: int):
        at = datetime.fromisoformat(day(offset) + "T08:00:00+00:00")
        monkeypatch.setattr("modules.audit.finding_extension.utc_now", lambda: at)

    return move


def day(offset: int) -> str:
    return (utc_now().date() + timedelta(days=offset)).isoformat()


def population_plan_body(client, *, kind="annual", title="合成年度稽核計畫"):
    return {
        **PERIOD,
        "kind": kind,
        "title": title,
        "objective": "獨立抽樣含成功、失敗與拒絕之完整母體",
        **PLAN_DETAILS, "reviewer_id": identity(client, REVIEWER),
    }


def commit(
    client,
    runtime,
    path,
    body,
    actor=LEAD,
    *,
    version=None,
    status=200,
    key=None,
    schema=None,
    schemas=None,
    expected_action=None,
    expected_version=None,
):
    idem_key = key or str(uuid4())
    before = snapshot(runtime.store)
    response = post(client, path, body, actor, version=version, key=idem_key)
    after = snapshot(runtime.store)
    assert response.status_code == status, response.text
    assert response.headers["Idempotency-Replayed"] == "false"
    payload = response.json()
    if schema and schemas:
        checked(response, status, schemas, schema)
    if expected_version is not None:
        assert response.headers["ETag"] == f'"{expected_version}"'
    assert deltas(before, after)[1:] == (1, 1, 1), deltas(before, after)
    latest_audit = after[2][-1]
    assert latest_audit.outcome == "success"
    if expected_action is not None:
        assert latest_audit.action == expected_action
    return payload, idem_key


def refuse(client, runtime, call, status, code, *, denied_audits=0):
    before = snapshot(runtime.store)
    response = call()
    after = snapshot(runtime.store)
    denied(response, status, code)
    assert "ETag" not in response.headers and "Idempotency-Replayed" not in response.headers
    assert (after[0], after[1], after[3]) == (before[0], before[1], before[3])
    added_audits = after[2][len(before[2]):]
    assert len(added_audits) == denied_audits
    assert all(entry.outcome == "denied" for entry in added_audits)
    return response


def build_finding_plan(client, runtime, schemas, *, due_offset=10):
    """Create a sealed plan with one open finding via formal HTTP endpoints."""
    source = source_event(client)
    draft = plan_body(client, source, kind="project")
    created, _ = commit(
        client, runtime, "/plans", draft, LEAD,
        status=201, schema="AuditPlanDetail", schemas=schemas,
        expected_action="m14.create_audit_plan", expected_version=1,
    )
    path = f"/plans/{created['id']}"
    with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
        commit(
            client, runtime, f"{path}/approval", {"note": "核定合成查核範圍"}, REVIEWER,
            version=1, schema="AuditPlanDetail", schemas=schemas,
            expected_action="m14.approve_audit_plan", expected_version=2,
        )
        sampled, _ = commit(
            client, runtime, f"{path}/samples",
            {"source_event_id": chosen["id"], "selection_reason": "合成控制抽樣", "collection_minutes": 12},
            LEAD, version=2, status=201, schema="AuditPlanDetail", schemas=schemas,
            expected_action="m14.sample_audit_evidence", expected_version=3,
        )
        sample_id = sampled["samples"][0]["id"]
        commit(
            client, runtime, f"{path}/evidence-pack", {"note": "封存合成樣本證據"}, LEAD,
            version=3, schema="AuditPlanDetail", schemas=schemas,
            expected_action="m14.seal_audit_evidence_pack", expected_version=4,
        )
    paper, _ = commit(
        client, runtime, f"{path}/workpapers",
        {"title": "合成控制底稿", "procedure": "核對原始事件時間與證據", "conclusion": "需改善", "sample_ids": [sample_id]},
        LEAD, version=4, status=201, schema="AuditPlanDetail", schemas=schemas,
        expected_action="m14.create_audit_workpaper", expected_version=5,
    )
    workpaper_id = paper["workpapers"][0]["id"]
    due_on = day(due_offset)
    with_finding, _ = commit(
        client, runtime, f"{path}/findings",
        {
            "title": "需補控制運作佐證",
            "description": "請提交根因與可驗證運作紀錄",
            "severity": "high",
            "due_on": due_on,
            "workpaper_id": workpaper_id,
            "responsible_unit": "finance",
            "owner_id": identity(client, OWNER),
        },
        LEAD, version=5, status=201, schema="AuditPlanDetail", schemas=schemas,
        expected_action="m14.create_audit_finding", expected_version=6,
    )
    return path, with_finding["findings"][0]["id"], due_on, with_finding, sample_id, source


# ---- UC-20-A: 核定計畫、完整母體與獨立抽樣 -----------------------------------------


def test_uc20_a_n01_plan_approval_full_population_and_deterministic_lock(population_desk, schemas):
    """UX5-UC-20-A-N01 Steps 1-4: draft -> independent approval -> full population -> reproducible lock."""
    client, runtime, _ = population_desk
    draft = population_plan_body(client, kind="annual")
    plan, _ = commit(
        client, runtime, "/plans", draft, LEAD,
        status=201, schema="AuditPlanDetail", schemas=schemas,
        expected_action="m14.create_audit_plan", expected_version=1,
    )
    path = f"/plans/{plan['id']}"
    assert plan["state"] == "draft" and plan["policy_status"] == "TBD"

    refuse(client, runtime, lambda: get(client, f"{path}/source-events", LEAD), 409, "AUDIT_SCOPE_APPROVAL_REQUIRED")
    refuse(
        client, runtime,
        lambda: post(client, f"{path}/approval", {"note": "被查單位越權核定"}, OWNER, version=1),
        403, "AUTHORIZATION_DENIED",
    )
    refuse(
        client, runtime,
        lambda: post(client, f"{path}/approval", {"note": "主查不得自核"}, LEAD, version=1),
        403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED", denied_audits=1,
    )

    approved, _ = commit(
        client, runtime, f"{path}/approval", {"note": "核定年度範圍與資源"}, REVIEWER,
        version=1, schema="AuditPlanDetail", schemas=schemas,
        expected_action="m14.approve_audit_plan", expected_version=2,
    )
    assert approved["state"] == "fieldwork"
    assert approved["approval"]["scope_sha256"] == plan["scope_sha256"]

    population = checked(get(client, f"{path}/source-events", LEAD), 200, schemas, "AuditScopedSourceList")
    assert [row["outcome"] for row in population["items"]] == ["success", "failed", "denied"]
    assert population["next_cursor"] is None

    picks = selected()
    version = 2
    sample_ids = []
    for source_id in picks:
        sampled, _ = commit(
            client, runtime, f"{path}/samples",
            {"source_event_id": source_id, "selection_reason": "依核定抽樣種子選樣", "collection_minutes": 10},
            LEAD, version=version, status=201, schema="AuditPlanDetail", schemas=schemas,
            expected_action="m14.sample_audit_evidence", expected_version=version + 1,
        )
        sample_ids.append(sampled["samples"][-1]["id"])
        version += 1

    sealed, _ = commit(
        client, runtime, f"{path}/evidence-pack", {"note": "鎖定完整母體抽樣快照"}, LEAD,
        version=version, schema="AuditPlanDetail", schemas=schemas,
        expected_action="m14.seal_audit_evidence_pack", expected_version=version + 1,
    )
    assert sealed["state"] == "evidence_ready"
    assert sealed["version"] == 5
    assert sealed["evidence_pack"]["sample_ids"] == sample_ids
    assert sealed["evidence_pack"]["scope_sha256"] == plan["scope_sha256"]

    reread = checked(get(client, path, REVIEWER), 200, schemas, "AuditPlanDetail")
    assert reread["state"] == "evidence_ready" and reread["evidence_pack"] == sealed["evidence_pack"]
    for sid in sample_ids:
        snap = checked(get(client, f"{path}/samples/{sid}/evidence", REVIEWER), 200, schemas, "AuditSourceSnapshot")
        assert snap["id"] in picks

    plan_audits = [
        row for row in runtime.store.audits()
        if row.resource_type == "audit_plan" and str(row.resource_id) == plan["id"] and row.outcome == "success"
    ]
    assert [row.action for row in plan_audits] == [
        "m14.create_audit_plan",
        "m14.approve_audit_plan",
        "m14.sample_audit_evidence",
        "m14.sample_audit_evidence",
        "m14.seal_audit_evidence_pack",
    ]
    plan_events = [row for row in runtime.store.outbox() if row.aggregate_type == "audit_plan"]
    assert [ev.sequence_no for ev in plan_events] == [1, 2, 3, 4, 5]


def test_uc20_a_e01_completed_only_population_blocks_lock_until_supplemented(population_desk, schemas):
    """UX5-UC-20-A-E01: success-only population blocks sampling/locking until full outcomes are supplied."""
    client, runtime, source = population_desk
    only_success = [event(1, "success"), event(3, "success", **OTHER)]
    only_success_manifest = [
        {"id": row["id"], "version": 1, "outcome": row["outcome"], "source_sha256": digest(row)}
        for row in only_success
    ]
    source.rows = deepcopy(only_success)
    source.proof.update(count=2, manifest_sha256=digest(only_success_manifest))

    plan, _ = commit(
        client, runtime, "/plans", population_plan_body(client), LEAD,
        status=201, schema="AuditPlanDetail", schemas=schemas, expected_version=1,
    )
    path = f"/plans/{plan['id']}"
    approved, _ = commit(
        client, runtime, f"{path}/approval", {"note": "核定範圍"}, REVIEWER,
        version=1, schema="AuditPlanDetail", schemas=schemas, expected_version=2,
    )
    assert SEAL not in approved["allowed_actions"]

    short = checked(get(client, f"{path}/source-events", LEAD), 200, schemas, "AuditScopedSourceList")
    assert [row["outcome"] for row in short["items"]] == ["success", "success"]

    refuse(
        client, runtime,
        lambda: post(
            client, f"{path}/samples",
            {"source_event_id": only_success[0]["id"], "selection_reason": "母體僅已完成", "collection_minutes": 5},
            LEAD, version=2,
        ),
        409, "AUDIT_POPULATION_OUTCOME_GAP",
    )
    refuse(
        client, runtime,
        lambda: post(client, f"{path}/evidence-pack", {"note": "嘗試於缺口下鎖定"}, LEAD, version=2),
        409, "AUDIT_SAMPLE_REQUIRED",
    )
    assert checked(get(client, path, LEAD), 200, schemas, "AuditPlanDetail")["version"] == 2

    # Custodian supplements complete all-outcome population.
    source.rows = deepcopy(ORIGINALS)
    source.proof.update(source_version="ledger-8", count=len(ORIGINALS), manifest_sha256=digest(MANIFEST))

    full = checked(get(client, f"{path}/source-events", LEAD), 200, schemas, "AuditScopedSourceList")
    assert [row["outcome"] for row in full["items"]] == ["success", "failed", "denied"]

    version = 2
    for source_id in selected():
        commit(
            client, runtime, f"{path}/samples",
            {"source_event_id": source_id, "selection_reason": "補齊母體後獨立選樣", "collection_minutes": 8},
            LEAD, version=version, status=201, schema="AuditPlanDetail", schemas=schemas,
            expected_action="m14.sample_audit_evidence", expected_version=version + 1,
        )
        version += 1

    sealed, _ = commit(
        client, runtime, f"{path}/evidence-pack", {"note": "完整母體後鎖定快照"}, LEAD,
        version=version, schema="AuditPlanDetail", schemas=schemas,
        expected_action="m14.seal_audit_evidence_pack", expected_version=version + 1,
    )
    assert sealed["state"] == "evidence_ready" and sealed["version"] == 5
    for sample in sealed["samples"]:
        snap = checked(get(client, f"{path}/samples/{sample['id']}/evidence", REVIEWER), 200, schemas, "AuditSourceSnapshot")
        assert snap["source_sha256"] == sample["source_sha256"]


def test_uc20_a_e02_approved_plan_stays_immutable_and_emergency_project_preserves_completed_audit(
    population_desk, schemas,
):
    """UX5-UC-20-A-E02: completed annual audit stays immutable when an emergency project plan runs."""
    client, runtime, _ = population_desk
    annual, _ = commit(
        client, runtime, "/plans", population_plan_body(client, kind="annual", title="原年度計畫"), LEAD,
        status=201, schema="AuditPlanDetail", schemas=schemas, expected_version=1,
    )
    annual_path = f"/plans/{annual['id']}"
    commit(client, runtime, f"{annual_path}/approval", {"note": "核定年度計畫"}, REVIEWER, version=1, expected_version=2)
    version = 2
    sample_ids = []
    for source_id in selected():
        sampled, _ = commit(
            client, runtime, f"{annual_path}/samples",
            {"source_event_id": source_id, "selection_reason": "年度抽樣", "collection_minutes": 6},
            LEAD, version=version, status=201, expected_version=version + 1,
        )
        sample_ids.append(sampled["samples"][-1]["id"])
        version += 1
    commit(client, runtime, f"{annual_path}/evidence-pack", {"note": "年度封存"}, LEAD, version=version, expected_version=version + 1)
    commit(
        client, runtime, f"{annual_path}/workpapers",
        {"title": "年度底稿", "procedure": "核對完整母體", "conclusion": "控制有效", "sample_ids": sample_ids},
        LEAD, version=version + 1, status=201, expected_version=version + 2,
    )
    reported, _ = commit(
        client, runtime, f"{annual_path}/reports", {"note": "年度報告完成"}, LEAD,
        version=version + 2, status=201, schema="AuditPlanDetail", schemas=schemas,
        expected_action="m14.issue_audit_report", expected_version=version + 3,
    )
    assert reported["state"] == "reported" and reported["version"] == 7

    # Original completed plan cannot be altered or re-approved.
    refuse(
        client, runtime,
        lambda: post(client, f"{annual_path}/approval", {"note": "嘗試改核"}, REVIEWER, version=7),
        409, "AUDIT_STATE_CONFLICT",
    )
    refuse(
        client, runtime,
        lambda: post(
            client, f"{annual_path}/samples",
            {"source_event_id": ORIGINALS[0]["id"], "selection_reason": "嘗試改寫", "collection_minutes": 5},
            LEAD, version=7,
        ),
        409, "AUDIT_STATE_CONFLICT",
    )

    # Separate emergency project plan runs independently.
    emergency, _ = commit(
        client, runtime, "/plans", population_plan_body(client, kind="project", title="緊急專案查核"), LEAD,
        status=201, schema="AuditPlanDetail", schemas=schemas, expected_version=1,
    )
    emergency_path = f"/plans/{emergency['id']}"
    commit(client, runtime, f"{emergency_path}/approval", {"note": "核定緊急專案"}, REVIEWER, version=1, expected_version=2)
    e_version = 2
    for source_id in selected():
        commit(
            client, runtime, f"{emergency_path}/samples",
            {"source_event_id": source_id, "selection_reason": "緊急專案抽樣", "collection_minutes": 4},
            LEAD, version=e_version, status=201, expected_version=e_version + 1,
        )
        e_version += 1
    e_sealed, _ = commit(
        client, runtime, f"{emergency_path}/evidence-pack", {"note": "緊急專案鎖樣"}, LEAD,
        version=e_version, schema="AuditPlanDetail", schemas=schemas, expected_version=e_version + 1,
    )
    assert e_sealed["state"] == "evidence_ready" and e_sealed["id"] != annual["id"]

    # Completed annual audit remains untouched.
    annual_after = checked(get(client, annual_path, REVIEWER), 200, schemas, "AuditPlanDetail")
    assert annual_after == {**reported, "allowed_actions": annual_after["allowed_actions"]}
    assert annual_after["state"] == "reported" and annual_after["version"] == 7
    assert annual_after["report"]["report_sha256"] == reported["report"]["report_sha256"]


# ---- UC-20-B: 原證據取用、缺口與查核結論 -----------------------------------------


def test_uc20_b_n01_immutable_evidence_snapshot_workpaper_and_finding_handoff(platform, schemas):
    """UX5-UC-20-B-N01 Steps 1-4: read locked original snapshot -> workpaper -> finding handoff blocks report."""
    client, runtime = platform
    path, finding_id, _, detail, sample_id, source = build_finding_plan(client, runtime, schemas)
    snap = checked(get(client, f"{path}/samples/{sample_id}/evidence", REVIEWER), 200, schemas, "AuditSourceSnapshot")
    for field in ("id", "aggregate_id", "occurred_at", "action", "outcome", "evidence_asset_ids", "before_sha256", "after_sha256"):
        assert snap[field] == source[field]
    assert snap["source_sha256"] == detail["samples"][0]["source_sha256"]
    assert detail["findings"][0]["id"] == finding_id and detail["findings"][0]["state"] == "open"
    assert REPORT in detail["allowed_actions"]  # Interim risk reporting is available.

    # Open finding prevents issuing final report without independent verification.
    refuse(
        client, runtime,
        lambda: post(client, f"{path}/reports", {"note": "口頭稱已改善即嘗試結案報告"}, LEAD, version=6),
        409, "AUDIT_REPORT_NOT_READY",
    )
    plan_audits = [
        row for row in runtime.store.audits()
        if row.resource_type == "audit_plan" and str(row.resource_id) == detail["id"] and row.outcome == "success"
    ]
    assert len(plan_audits) == 6
    assert plan_audits[-1].action == "m14.create_audit_finding"


def test_uc20_b_e01_missing_original_evidence_preserved_and_supplemental_never_rewrites_event_time(platform, schemas):
    """UX5-UC-20-B-E01: post-hoc supplemental evidence creates a new event and never rewrites original time."""
    client, runtime = platform
    source = source_event(client)
    draft = plan_body(client, source, kind="project")
    created, _ = commit(
        client, runtime, "/plans", draft, LEAD,
        status=201, schema="AuditPlanDetail", schemas=schemas, expected_version=1,
    )
    path = f"/plans/{created['id']}"
    with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
        commit(client, runtime, f"{path}/approval", {"note": "核定查核範圍"}, REVIEWER, version=1, expected_version=2)
        sampled, _ = commit(
            client, runtime, f"{path}/samples",
            {"source_event_id": chosen["id"], "selection_reason": "檢視當時原件", "collection_minutes": 10},
            LEAD, version=2, status=201, expected_version=3,
        )
        sample_id = sampled["samples"][0]["id"]
        original_snap = checked(
            get(client, f"{path}/samples/{sample_id}/evidence", LEAD), 200, schemas, "AuditSourceSnapshot",
        )
        # Responsible unit submits supplemental evidence after approval.
        supplement_asset = internal_asset(client, OWNER)
        updated = post(
            client,
            f"/control-exceptions/{source['aggregate_id']}/actions",
            {
                "action": "add_remediation_evidence",
                "reason_code": "post_hoc_supplement",
                "evidence_asset_ids": [supplement_asset],
            },
            OWNER,
            version=1,
        )
        assert updated.status_code == 200, updated.text

        # Post-approval supplemental event cannot be sampled into the existing approved plan.
        events = get(client, "/events", LEAD, limit=200).json()["items"]
        orig_row = next(row for row in events if row["id"] == source["id"])
        supp_row = next(
            row for row in events
            if row["aggregate_id"] == source["aggregate_id"] and row["action"] == "m14.act_on_control_exception"
        )
        assert orig_row["occurred_at"] == original_snap["occurred_at"]
        assert orig_row["evidence_asset_ids"] == original_snap["evidence_asset_ids"]
        assert supplement_asset not in orig_row["evidence_asset_ids"]
        assert supp_row["id"] != orig_row["id"]
        assert supp_row["occurred_at"] >= orig_row["occurred_at"]
        assert updated.json()["version"] == 2 and updated.json()["state"] == "remediating"

        refuse(
            client, runtime,
            lambda: post(
                client, f"{path}/samples",
                {"source_event_id": supp_row["id"], "selection_reason": "嘗試將後補當作原證據", "collection_minutes": 5},
                LEAD, version=3,
            ),
            404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE",
        )
        commit(client, runtime, f"{path}/evidence-pack", {"note": "保留原件快照與缺失事實"}, LEAD, version=3, expected_version=4)
        reread_snap = checked(
            get(client, f"{path}/samples/{sample_id}/evidence", REVIEWER), 200, schemas, "AuditSourceSnapshot",
        )
        assert reread_snap == original_snap

    # Workpaper and finding record the original evidence gap.
    paper, _ = commit(
        client, runtime, f"{path}/workpapers",
        {
            "title": "原證據缺失底稿",
            "procedure": "比對當時事件與後補紀錄時間",
            "conclusion": "當時缺乏必要佐證，後補資料不回溯消除缺失",
            "sample_ids": [sample_id],
        },
        LEAD, version=4, status=201, schema="AuditPlanDetail", schemas=schemas, expected_version=5,
    )
    finding_plan, _ = commit(
        client, runtime, f"{path}/findings",
        {
            "title": "原證據缺失未補前已執行",
            "description": "原事件缺證據，後補附件時間晚於原事件",
            "severity": "high",
            "due_on": day(10),
            "workpaper_id": paper["workpapers"][0]["id"],
            "responsible_unit": "finance",
            "owner_id": identity(client, OWNER),
        },
        LEAD, version=5, status=201, schema="AuditPlanDetail", schemas=schemas, expected_version=6,
    )
    assert finding_plan["version"] == 6 and finding_plan["findings"][0]["state"] == "open"


def test_uc20_b_e02_restricted_evidence_blocked_without_clearance_and_logged_when_authorized(platform, schemas):
    """UX5-UC-20-B-E02: sensitive content withheld without authorization; authorized reads leave audit logs."""
    client, runtime = platform
    subject_id = str(uuid4())
    # Lead auditor without compliance clearance cannot request or read restricted AML exports.
    denied_create_cid = str(uuid4())
    unauthorized_create = client.post(
        f"{PREFIX}/evidence-exports",
        headers={**auth(LEAD), "Idempotency-Key": str(uuid4()), "X-Correlation-Id": denied_create_cid},
        json={
            "scope": "customer",
            "subject_id": subject_id,
            "purpose": "internal_audit",
            "include_restricted_aml": True,
            "approval_record_id": internal_asset(client, LEAD),
            "expires_at": (utc_now() + timedelta(days=1)).isoformat(),
        },
    )
    assert unauthorized_create.status_code == 403, unauthorized_create.text
    assert unauthorized_create.json()["code"] == "restricted_evidence_forbidden"
    assert unauthorized_create.json()["correlation_id"] == denied_create_cid
    assert subject_id not in unauthorized_create.text

    # Authorized dual-role auditor creates limited-purpose export.
    export_resp = post(
        client, "/evidence-exports",
        {
            "scope": "customer",
            "subject_id": subject_id,
            "purpose": "internal_audit",
            "include_restricted_aml": True,
            "approval_record_id": internal_asset(client, "dual-auditor"),
            "expires_at": (utc_now() + timedelta(days=1)).isoformat(),
        },
        "dual-auditor",
    )
    assert export_resp.status_code == 202, export_resp.text
    export_id = export_resp.json()["id"]

    # Unauthorized auditor cannot read the sensitive export; denial is audited.
    denied_read_cid = str(uuid4())
    unauthorized_read = client.get(
        f"{PREFIX}/evidence-exports/{export_id}",
        headers={**auth(LEAD), "X-Correlation-Id": denied_read_cid},
    )
    assert unauthorized_read.status_code == 403, unauthorized_read.text
    assert unauthorized_read.json()["code"] == "restricted_evidence_forbidden"
    assert unauthorized_read.json()["correlation_id"] == denied_read_cid
    assert subject_id not in unauthorized_read.text and "manifest" not in unauthorized_read.text

    # Authorized read succeeds and leaves an auditable access event.
    auth_read_cid = str(uuid4())
    authorized_read = client.get(
        f"{PREFIX}/evidence-exports/{export_id}",
        headers={**auth("dual-auditor"), "X-Correlation-Id": auth_read_cid},
    )
    assert authorized_read.status_code == 200, authorized_read.text
    events = get(client, "/events", "dual-auditor", limit=200).json()["items"]
    assert any(
        row["action"] == "m14.get_evidence_export" and row["outcome"] == "denied"
        and row["correlation_id"] == denied_read_cid
        for row in events
    )
    assert any(
        row["action"] == "m14.get_evidence_export" and row["outcome"] == "success"
        and row["classification"] == "aml_restricted"
        and row["correlation_id"] == auth_read_cid
        and row["actor_id"] == str(UUID(int=91))
        for row in events
    )

    # Plan sample evidence isolation & access audit trail.
    internal_ev = next(row for row in events if row["aggregate_id"] == export_id and row["classification"] == "internal")
    restricted_ev = next(row for row in events if row["aggregate_id"] == export_id and row["classification"] == "aml_restricted")
    plan, _ = commit(client, runtime, "/plans", plan_body(client, internal_ev), "dual-auditor", status=201, expected_version=1)
    path = f"/plans/{plan['id']}"
    scoped_rows = [
        row for row in events
        if row["aggregate_type"] == internal_ev["aggregate_type"]
        and row["aggregate_id"] == internal_ev["aggregate_id"]
    ]
    with synthetic_event_population(client, plan_body(client, internal_ev), internal_ev, scoped_rows) as chosen:
        commit(client, runtime, f"{path}/approval", {"note": "核定範圍"}, REVIEWER, version=1, expected_version=2)
        refuse(
            client, runtime,
            lambda: post(
                client, f"{path}/samples",
                {"source_event_id": restricted_ev["id"], "selection_reason": "越級抽樣", "collection_minutes": 5},
                "dual-auditor", version=2,
            ),
            404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE",
        )
        selection = {"source_event_id": chosen["id"], "selection_reason": "限內部核准證據", "collection_minutes": 5}
        refuse(client, runtime, lambda: post(client, path + "/samples", selection, "dual-auditor", version=2),
               409, "AUDIT_RESTRICTED_ACCESS_REQUIRED")
        grant_sample_access(client, path, "dual-auditor", 2)
        sampled, _ = commit(
            client, runtime, f"{path}/samples", selection,
            "dual-auditor", version=4, status=201, expected_version=5,
        )
        sample_id = sampled["samples"][0]["id"]
    evidence_url = f"{path}/samples/{sample_id}/evidence"
    for actor, status, code in (
        (OWNER, 403, "AUTHORIZATION_DENIED"),
        ("outside-tenant", 404, "AUDIT_PLAN_NOT_FOUND"),
        ("platform-admin", 404, "AUDIT_PLAN_NOT_FOUND"),
    ):
        blocked = get(client, evidence_url, actor)
        denied(blocked, status, code)
        assert blocked.headers["Cache-Control"] == "no-store"
        assert internal_ev["id"] not in blocked.text and restricted_ev["id"] not in blocked.text

    read_resp = get(client, evidence_url, REVIEWER)
    checked(read_resp, 200, schemas, "AuditSourceSnapshot")
    refreshed_events = get(client, "/events", REVIEWER, limit=200).json()["items"]
    access_entry = next(
        row for row in refreshed_events
        if row["correlation_id"] == read_resp.headers["X-Correlation-Id"]
    )
    assert access_entry["action"] == "m14.list_audit_events" and access_entry["outcome"] == "success"
    assert access_entry["actor_id"] == identity(client, REVIEWER)


# ---- UC-20-C: 改善提交、獨立複查、展延與再發 -------------------------------------


def test_uc20_c_n01_remediation_enters_submitted_only_and_requires_independent_close(platform, schemas):
    """UX5-UC-20-C-N01 Steps 1-4: owner submission -> submitted (not closed) -> independent close -> board report."""
    client, runtime = platform
    path, finding_id, _, detail, sample_id, source = build_finding_plan(client, runtime, schemas)
    finding_path = f"{path}/findings/{finding_id}"

    ws = checked(get(client, "/workspace", OWNER), 200, schemas, "AuditWorkspace")
    assert ws["plans"] == [] and len(ws["assignments"]) == 1
    assert ws["assignments"][0]["id"] == finding_id
    assert "workpaper_id" not in ws["assignments"][0]
    assert source["id"] not in str(ws)

    remediated, _ = commit(
        client, runtime, f"{finding_path}/remediation",
        {
            "summary": "已執行控制修正措施",
            "evidence_text": "已附新樣本執行紀錄",
            **operating_proof(), "evidence_asset_ids": [internal_asset(client, OWNER)],
        },
        OWNER, version=6, schema="AuditFindingReceipt", schemas=schemas,
        expected_action="m14.submit_audit_remediation", expected_version=7,
    )
    assert remediated["finding"]["state"] == "submitted"
    sub_sha = remediated["finding"]["submissions"][0]["sha256"]

    # Owner, owner+auditor, and lead auditor cannot close independently.
    close_body = {"decision": "close", "submission_sha256": sub_sha, "note": "嘗試自行結案"}
    refuse(client, runtime, lambda: post(client, f"{finding_path}/review", close_body, OWNER, version=7), 403, "AUTHORIZATION_DENIED")
    refuse(client, runtime, lambda: post(client, f"{finding_path}/review", close_body, OWNER_AUDITOR, version=7), 404, "AUDIT_PLAN_NOT_FOUND")
    refuse(
        client, runtime,
        lambda: post(client, f"{finding_path}/review", close_body, LEAD, version=7),
        403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED", denied_audits=1,
    )

    closed, _ = commit(
        client, runtime, f"{finding_path}/review",
        {"decision": "close", "recheck_sample_ids": [fresh_event(client, path)], "submission_sha256": sub_sha, "note": "經獨立複查新樣本確認有效"},
        REVIEWER, version=7, schema="AuditPlanDetail", schemas=schemas,
        expected_action="m14.review_audit_finding", expected_version=8,
    )
    assert closed["findings"][0]["state"] == "closed"

    reported, _ = commit(
        client, runtime, f"{path}/reports", {"note": "彙整董事會報告"}, LEAD,
        version=8, status=201, schema="AuditPlanDetail", schemas=schemas,
        expected_action="m14.issue_audit_report", expected_version=9,
    )
    assert reported["state"] == "reported"
    assert reported["report"]["audience"] == "board"
    assert reported["report"]["finding_ids"] == [finding_id]
    assert reported["report"]["report_sha256"]
    assert reported["version"] == 9


def test_uc20_c_e01_insufficient_proof_returns_finding_without_resetting_deadline(platform, schemas, extension_clock):
    """UX5-UC-20-C-E01: returning an announcement-only submission keeps original due_on and never resets overdue clock."""
    client, runtime = platform
    path, finding_id, due_on, _, sample_id, _ = build_finding_plan(client, runtime, schemas, due_offset=10)
    finding_path = f"{path}/findings/{finding_id}"

    first_sub, _ = commit(
        client, runtime, f"{finding_path}/remediation",
        {"summary": "已完成內部宣導", "evidence_text": "僅寄發宣導通知，尚未附新控制運作樣本"},
        OWNER, version=6, schema="AuditFindingReceipt", schemas=schemas, expected_version=7,
    )
    first_sha = first_sub["finding"]["submissions"][0]["sha256"]

    returned, _ = commit(
        client, runtime, f"{finding_path}/review",
        {"decision": "return", "unmet_conditions": ["缺運作證明"], "submission_sha256": first_sha, "note": "措施僅為宣導且缺運作證明，退回補新樣本"},
        REVIEWER, version=7, schema="AuditPlanDetail", schemas=schemas,
        expected_action="m14.review_audit_finding", expected_version=8,
    )
    assert returned["findings"][0]["state"] == "returned"
    assert returned["findings"][0]["due_on"] == due_on

    # After the original deadline passes, the returned finding is overdue — never reset.
    extension_clock(11)
    ext_view = get(client, f"{finding_path}/extensions", REVIEWER).json()
    assert ext_view["due_on"] == due_on and ext_view["effective_due_on"] == due_on
    assert ext_view["original_overdue"] is True and ext_view["effective_overdue"] is True

    refuse(
        client, runtime,
        lambda: post(client, f"{path}/reports", {"note": "退回中不得出具報告"}, LEAD, version=8),
        409, "AUDIT_REPORT_NOT_READY",
    )
    refuse(
        client, runtime,
        lambda: post(
            client, f"{finding_path}/review",
            {"decision": "close", "submission_sha256": first_sha, "note": "未重送不得複查"},
            REVIEWER, version=8,
        ),
        409, "AUDIT_FINDING_STATE_CONFLICT",
    )

    second_sub, _ = commit(
        client, runtime, f"{finding_path}/remediation",
        {
            "summary": "已實施並補齊新樣本",
            "evidence_text": "附雙人核決新控制運作紀錄",
            **operating_proof(), "evidence_asset_ids": [internal_asset(client, OWNER)],
        },
        OWNER, version=8, schema="AuditFindingReceipt", schemas=schemas, expected_version=9,
    )
    second_sha = second_sub["finding"]["submissions"][1]["sha256"]
    assert second_sha != first_sha

    refuse(
        client, runtime,
        lambda: post(
            client, f"{finding_path}/review",
            {"decision": "close", "submission_sha256": first_sha, "note": "持舊雜湊結案"},
            REVIEWER, version=9,
        ),
        409, "AUDIT_REMEDIATION_HASH_MISMATCH",
    )
    closed, _ = commit(
        client, runtime, f"{finding_path}/review",
        {"decision": "close", "recheck_sample_ids": [fresh_event(client, path)], "submission_sha256": second_sha, "note": "新樣本驗證有效"},
        REVIEWER, version=9, schema="AuditPlanDetail", schemas=schemas, expected_version=10,
    )
    assert closed["findings"][0]["state"] == "closed"
    assert closed["findings"][0]["due_on"] == due_on
    assert len(closed["findings"][0]["submissions"]) == 2
    assert len(closed["findings"][0]["reviews"]) == 2


def test_uc20_c_e02_overdue_extension_keeps_original_deadline_and_overdue_fact(platform, schemas, extension_clock):
    """UX5-UC-20-C-E02: overdue extension approval applies new deadline while preserving original due_on and overdue fact."""
    client, runtime = platform
    path, finding_id, due_on, initial_detail, sample_id, _ = build_finding_plan(client, runtime, schemas, due_offset=10)
    ext_path = f"{path}/findings/{finding_id}/extensions"
    new_due = day(20)

    extension_clock(11)
    requested, _ = commit(
        client, runtime, ext_path, {**EXTENSION_TEXT, "requested_due_on": new_due},
        OWNER, version=6, status=201,
        expected_action="m14.request_audit_finding_extension", expected_version=7,
    )
    ext_state = requested["extension"]
    ext_id = ext_state["pending_id"]
    assert ext_state["due_on"] == due_on and ext_state["effective_due_on"] == due_on
    assert ext_state["original_overdue"] is True and ext_state["effective_overdue"] is True
    assert ext_state["policy_status"] == "TBD"

    # Self-approval and lead approval are rejected and audited.
    refuse(
        client, runtime,
        lambda: post(client, f"{ext_path}/{ext_id}/decision", EXTENSION_APPROVE, OWNER, version=7),
        403, "AUTHORIZATION_DENIED", denied_audits=1,
    )
    refuse(
        client, runtime,
        lambda: post(client, f"{ext_path}/{ext_id}/decision", EXTENSION_APPROVE, LEAD, version=7),
        403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED", denied_audits=1,
    )

    extension_clock(12)
    decided, _ = commit(
        client, runtime, f"{ext_path}/{ext_id}/decision", EXTENSION_APPROVE,
        REVIEWER, version=7, status=200,
        expected_action="m14.decide_audit_finding_extension", expected_version=8,
    )
    after = decided["extension"]
    assert after["due_on"] == due_on and after["effective_due_on"] == new_due
    assert after["original_overdue"] is True and after["effective_overdue"] is False
    assert after["pending_id"] is None
    record = after["extensions"][0]
    for snapshot_facts in (record, record["decision"]):
        assert snapshot_facts["due_on"] == due_on
        assert snapshot_facts["effective_due_on"] == due_on
        assert snapshot_facts["original_overdue"] is True
        assert snapshot_facts["effective_overdue"] is True

    plan_view = checked(get(client, path, REVIEWER), 200, schemas, "AuditPlanDetail")
    assert plan_view["version"] == 8
    f_view = plan_view["findings"][0]
    assert f_view["due_on"] == due_on
    assert f_view["effective_due_on"] == new_due
    assert f_view["original_overdue"] is True
    assert f_view["effective_overdue"] is False
    assert len(f_view["extensions"]) == 1


# ---- Cross-cutting Negative Cases -------------------------------------------------


def test_negative_unauthorized_and_sod_refusals_leave_zero_mutations(platform, schemas):
    """Negative case: unauthenticated, cross-role, cross-owner, and cross-tenant calls mutate nothing."""
    client, runtime = platform
    path, finding_id, due_on, detail, sample_id, source = build_finding_plan(client, runtime, schemas)
    workpaper_id = detail["workpapers"][0]["id"]
    finding_path = f"{path}/findings/{finding_id}"

    assert client.get(f"{PREFIX}/workspace").status_code == 401
    assert client.post(f"{PREFIX}/plans", json=plan_body(client, source)).status_code == 401
    refuse(client, runtime, lambda: get(client, "/workspace", "member-a"), 403, "AUTHORIZATION_DENIED")
    refuse(client, runtime, lambda: get(client, "/workspace", "audit-service"), 403, "AUDIT_STAFF_REQUIRED")

    draft = plan_body(client, source)
    refuse(client, runtime, lambda: post(client, "/plans", draft, OWNER), 403, "AUTHORIZATION_DENIED")
    refuse(client, runtime, lambda: post(client, f"{path}/approval", {"note": "x"}, OWNER, version=6), 403, "AUTHORIZATION_DENIED")
    refuse(
        client, runtime,
        lambda: post(client, f"{path}/samples", {"source_event_id": source["id"], "selection_reason": "x", "collection_minutes": 1}, OWNER, version=6),
        403, "AUTHORIZATION_DENIED",
    )
    refuse(
        client, runtime,
        lambda: post(client, f"{path}/workpapers", {"title": "x", "procedure": "x", "conclusion": "x", "sample_ids": [sample_id]}, OWNER, version=6),
        403, "AUTHORIZATION_DENIED",
    )
    refuse(
        client, runtime,
        lambda: post(
            client, f"{path}/findings",
            {"title": "x", "description": "x", "severity": "low", "due_on": due_on, "workpaper_id": workpaper_id, "responsible_unit": "finance", "owner_id": identity(client, OWNER)},
            OWNER, version=6,
        ),
        403, "AUTHORIZATION_DENIED",
    )
    refuse(client, runtime, lambda: post(client, f"{path}/reports", {"note": "x"}, OWNER, version=6), 403, "AUTHORIZATION_DENIED")

    for call in (
        lambda: post(client, f"{path}/samples", {"source_event_id": source["id"], "selection_reason": "x", "collection_minutes": 1}, REVIEWER, version=6),
        lambda: post(client, f"{path}/evidence-pack", {"note": "x"}, REVIEWER, version=6),
        lambda: post(client, f"{path}/workpapers", {"title": "x", "procedure": "x", "conclusion": "x", "sample_ids": [sample_id]}, REVIEWER, version=6),
        lambda: post(
            client, f"{path}/findings",
            {"title": "x", "description": "x", "severity": "low", "due_on": due_on, "workpaper_id": workpaper_id, "responsible_unit": "finance", "owner_id": identity(client, OWNER)},
            REVIEWER, version=6,
        ),
        lambda: post(client, f"{path}/reports", {"note": "x"}, REVIEWER, version=6),
    ):
        refuse(client, runtime, call, 403, "AUDIT_LEAD_REQUIRED", denied_audits=1)

    refuse(
        client, runtime,
        lambda: post(client, f"{finding_path}/remediation", {"summary": "x", "evidence_text": "x"}, OTHER_OWNER, version=6),
        404, "AUDIT_FINDING_NOT_FOUND",
    )
    refuse(
        client, runtime,
        lambda: post(client, f"{finding_path}/extensions", {**EXTENSION_TEXT, "requested_due_on": day(20)}, OTHER_OWNER, version=6),
        404, "AUDIT_FINDING_NOT_FOUND", denied_audits=1,
    )
    for actor in ("outside-tenant", "platform-admin"):
        refuse(client, runtime, lambda: get(client, path, actor), 404, "AUDIT_PLAN_NOT_FOUND")


def test_negative_stale_or_missing_if_match_refused_across_lifecycle(platform, schemas):
    """Negative case: missing or stale/future If-Match headers are rejected with zero side effects."""
    client, runtime = platform
    path, finding_id, due_on, detail, sample_id, source = build_finding_plan(client, runtime, schemas)
    workpaper_id = detail["workpapers"][0]["id"]
    finding_path = f"{path}/findings/{finding_id}"

    operations = [
        (f"{path}/approval", {"note": "x"}, REVIEWER, 6),
        (f"{path}/samples", {"source_event_id": source["id"], "selection_reason": "x", "collection_minutes": 1}, LEAD, 6),
        (f"{path}/evidence-pack", {"note": "x"}, LEAD, 6),
        (f"{path}/workpapers", {"title": "x", "procedure": "x", "conclusion": "x", "sample_ids": [sample_id]}, LEAD, 6),
        (
            f"{path}/findings",
            {"title": "x", "description": "x", "severity": "low", "due_on": due_on, "workpaper_id": workpaper_id, "responsible_unit": "finance", "owner_id": identity(client, OWNER)},
            LEAD, 6,
        ),
        (f"{finding_path}/remediation", {"summary": "x", "evidence_text": "x"}, OWNER, 6),
        (f"{finding_path}/extensions", {**EXTENSION_TEXT, "requested_due_on": day(20)}, OWNER, 6),
        (f"{finding_path}/review", {"decision": "close", "submission_sha256": "a" * 64, "note": "x"}, REVIEWER, 6),
        (f"{path}/reports", {"note": "x"}, LEAD, 6),
    ]
    for url, body, actor, current_version in operations:
        refuse(client, runtime, lambda: post(client, url, body, actor, version=None), 428, "AUDIT_IF_MATCH_REQUIRED")
        refuse(client, runtime, lambda: post(client, url, body, actor, version=current_version - 1), 412, "STALE_AGGREGATE_VERSION")
        refuse(client, runtime, lambda: post(client, url, body, actor, version=current_version + 1), 412, "STALE_AGGREGATE_VERSION")


def test_negative_idempotent_replay_and_payload_conflict_never_duplicate_records(platform, schemas):
    """Negative case: repeating the same Idempotency-Key returns original receipt without duplicating records."""
    client, runtime = platform
    source = source_event(client)
    draft = plan_body(client, source, kind="project")

    def replay_and_conflict(url, body, conflict_body, actor, *, version, status, expected):
        before = snapshot(runtime.store)
        replay = post(client, url, body, actor, version=version, key=saved_key)
        assert replay.status_code == status, replay.text
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == expected
        assert snapshot(runtime.store) == before
        refuse(
            client, runtime,
            lambda: post(client, url, conflict_body, actor, version=version, key=saved_key),
            409, "IDEMPOTENCY_PAYLOAD_CONFLICT",
        )

    plan, saved_key = commit(client, runtime, "/plans", draft, LEAD, status=201, expected_version=1)
    replay_and_conflict("/plans", draft, {**draft, "title": "異動標題"}, LEAD, version=None, status=201, expected=plan)
    path = f"/plans/{plan['id']}"

    with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
        approve_body = {"note": "核定範圍"}
        approved, saved_key = commit(client, runtime, f"{path}/approval", approve_body, REVIEWER, version=1, expected_version=2)
        replay_and_conflict(f"{path}/approval", approve_body, {"note": "不同備註"}, REVIEWER, version=1, status=200, expected=approved)

        sample_body = {"source_event_id": chosen["id"], "selection_reason": "合成抽樣", "collection_minutes": 7}
        sampled, saved_key = commit(client, runtime, f"{path}/samples", sample_body, LEAD, version=2, status=201, expected_version=3)
        replay_and_conflict(f"{path}/samples", sample_body, {**sample_body, "collection_minutes": 8}, LEAD, version=2, status=201, expected=sampled)
        sample_id = sampled["samples"][0]["id"]

        seal_body = {"note": "封存快照"}
        sealed, saved_key = commit(client, runtime, f"{path}/evidence-pack", seal_body, LEAD, version=3, expected_version=4)
        replay_and_conflict(f"{path}/evidence-pack", seal_body, {"note": "另一備註"}, LEAD, version=3, status=200, expected=sealed)

    paper_body = {"title": "合成底稿", "procedure": "核對原件", "conclusion": "需改善", "sample_ids": [sample_id]}
    paper, saved_key = commit(client, runtime, f"{path}/workpapers", paper_body, LEAD, version=4, status=201, expected_version=5)
    replay_and_conflict(f"{path}/workpapers", paper_body, {**paper_body, "title": "改名"}, LEAD, version=4, status=201, expected=paper)

    finding_body = {
        "title": "合成缺失", "description": "請補證據", "severity": "medium", "due_on": day(10),
        "workpaper_id": paper["workpapers"][0]["id"], "responsible_unit": "finance", "owner_id": identity(client, OWNER),
    }
    found, saved_key = commit(client, runtime, f"{path}/findings", finding_body, LEAD, version=5, status=201, expected_version=6)
    replay_and_conflict(f"{path}/findings", finding_body, {**finding_body, "title": "改名"}, LEAD, version=5, status=201, expected=found)
    finding_id = found["findings"][0]["id"]
    finding_path = f"{path}/findings/{finding_id}"

    ext_body = {**EXTENSION_TEXT, "requested_due_on": day(20)}
    ext_req, saved_key = commit(client, runtime, f"{finding_path}/extensions", ext_body, OWNER, version=6, status=201, expected_version=7)
    replay_and_conflict(f"{finding_path}/extensions", ext_body, {**ext_body, "requested_due_on": day(25)}, OWNER, version=6, status=201, expected=ext_req)

    rem_body = {
        "summary": "提交改善",
        "evidence_text": "已附證據",
        **operating_proof(), "evidence_asset_ids": [internal_asset(client, OWNER)],
    }
    remediated, saved_key = commit(client, runtime, f"{finding_path}/remediation", rem_body, OWNER, version=7, expected_version=8)
    replay_and_conflict(f"{finding_path}/remediation", rem_body, {**rem_body, "summary": "改寫"}, OWNER, version=7, status=200, expected=remediated)

    sub_sha = remediated["finding"]["submissions"][0]["sha256"]
    review_body = {"decision": "close", "recheck_sample_ids": [fresh_event(client, path)], "submission_sha256": sub_sha, "note": "獨立結案"}
    reviewed, saved_key = commit(client, runtime, f"{finding_path}/review", review_body, REVIEWER, version=8, expected_version=9)
    replay_and_conflict(f"{finding_path}/review", review_body, {**review_body, "note": "不同複查備註"}, REVIEWER, version=8, status=200, expected=reviewed)

    report_body = {"note": "出具報告"}
    reported, saved_key = commit(client, runtime, f"{path}/reports", report_body, LEAD, version=9, status=201, expected_version=10)
    replay_and_conflict(f"{path}/reports", report_body, {"note": "不同報告"}, LEAD, version=9, status=201, expected=reported)
    assert len(reported["samples"]) == 1 and len(reported["workpapers"]) == 1 and len(reported["findings"]) == 1


# ---- Product gaps (strict xfail, handed back to UX5-AUDIT) -----------------------


class ProductGap(Exception):
    """The product still lacks a UC-20 requirement. Nothing else may count as xfail."""


product_gap = pytest.mark.xfail(strict=True, raises=ProductGap)
UNROUTED = {(404, None), (405, None)}  # The framework's own refusals carry no problem code.
UNPUBLISHED = {(422, "AUDIT_INVALID_REQUEST")}


def met(response, status, known_gaps):
    """Return the body once the product conforms. An unexpected refusal is an error, not a gap."""
    if response.status_code == status:
        return response.json()
    assert (response.status_code, response.json().get("code")) in known_gaps, response.text
    raise ProductGap(f"{response.status_code} {response.text}")


def unrouted(response):
    return response.status_code in {404, 405} and "code" not in response.json()


def lock_selected(client, runtime, path, version):
    """Sample the policy's own selection and seal it, starting from the given plan version."""
    for source_id in selected():
        sampled, _ = commit(
            client, runtime, f"{path}/samples",
            {"source_event_id": source_id, "selection_reason": "依核定方法選樣", "collection_minutes": 5},
            LEAD, version=version, status=201,
        )
        version = sampled["version"]
    sealed, _ = commit(client, runtime, f"{path}/evidence-pack", {"note": "鎖定"}, LEAD, version=version)
    return sealed


def test_gap_g1_a_n01_plan_scope_supports_research_member_aml_and_permission_workflows(platform):
    """UC-20-A Step 1: plan scope should allow selecting research, member, AML, and permission workflows."""
    client, _ = platform
    scope = {"aggregate_type": "research_report", "aggregate_id": str(uuid4())}
    response = post(
        client, "/plans",
        {
            "kind": "annual",
            "title": "涵蓋研究與權限之年度計畫",
            "objective": "涵蓋研究、會員、收退款、AML、權限",
            "period_start": "2025-01-01",
            "period_end": "2025-02-01",
            "scopes": [scope],
            **PLAN_DETAILS, "reviewer_id": identity(client, REVIEWER),
        },
        LEAD,
    )
    assert met(response, 201, UNPUBLISHED)["scopes"] == [scope]


def test_gap_g2a_a_n01_unapproved_plan_can_be_returned_revised_and_resubmitted(population_desk):
    """UC-20-A Step 2: a returned draft is revised and then approved at its latest version."""
    client, runtime, _ = population_desk
    draft = population_plan_body(client)
    plan, _ = commit(client, runtime, "/plans", draft, LEAD, status=201, expected_version=1)
    path = f"/plans/{plan['id']}"

    returned = met(
        post(client, f"{path}/approval", {"decision": "return", "note": "範圍需補資源"}, REVIEWER, version=1),
        200, UNPUBLISHED,
    )
    assert returned["approval"] is None and returned["version"] == 2
    assert len(returned["approval_returns"]) == 1
    revised = met(
        client.patch(
            f"{PREFIX}{path}", json={**draft, "objective": "修正後範圍"},
            headers={**auth(LEAD), "If-Match": f'"{returned["version"]}"', "Idempotency-Key": str(uuid4())},
        ),
        200, UNROUTED,
    )
    assert revised["objective"] == "修正後範圍" and revised["version"] == 3
    assert len(revised["approval_returns"]) == 1
    approved, _ = commit(
        client, runtime, f"{path}/approval", {"note": "核定修正後範圍"}, REVIEWER,
        version=revised["version"], expected_version=4,
    )
    assert approved["state"] == "fieldwork" and approved["objective"] == "修正後範圍"


def test_gap_g2b_a_n01_locked_plan_exposes_population_and_lock_basis(population_desk, schemas):
    """UC-20-A Steps 3-4 & evidence: a locked plan exposes its full population and selection basis via /population."""
    client, runtime, _ = population_desk
    plan, _ = commit(client, runtime, "/plans", population_plan_body(client), LEAD, status=201, expected_version=1)
    path = f"/plans/{plan['id']}"
    commit(client, runtime, f"{path}/approval", {"note": "核定"}, REVIEWER, version=1, expected_version=2)
    sealed = lock_selected(client, runtime, path, 2)
    assert "population" not in sealed and "sample_lock" not in sealed
    basis = checked(get(client, f"{path}/population", LEAD), 200, schemas, "AuditPopulationBasis")
    assert basis["population"]["count"] == len(ORIGINALS)
    assert basis["sample_lock"]["source_ids"] == selected()
    refuse(client, runtime, lambda: get(client, f"{path}/population", OWNER), 403, "AUTHORIZATION_DENIED")
    refuse(client, runtime, lambda: get(client, f"{path}/population", "outside-tenant"), 404, "AUDIT_PLAN_NOT_FOUND")


def test_gap_g3_a_e01_population_gap_names_missing_outcomes_and_persists_after_supplement(population_desk, schemas):
    """UC-20-A E01: blocking response names missing outcome types and locked plan preserves the initial gap record."""
    client, runtime, source = population_desk
    only_success = [event(1, "success"), event(3, "success", **OTHER)]
    manifest = [{"id": r["id"], "version": 1, "outcome": r["outcome"], "source_sha256": digest(r)} for r in only_success]
    source.rows = deepcopy(only_success)
    source.proof.update(count=2, manifest_sha256=digest(manifest))

    plan, _ = commit(client, runtime, "/plans", population_plan_body(client), LEAD, status=201, expected_version=1)
    path = f"/plans/{plan['id']}"
    commit(client, runtime, f"{path}/approval", {"note": "核定"}, REVIEWER, version=1, expected_version=2)
    blocked = post(
        client, f"{path}/samples",
        {"source_event_id": only_success[0]["id"], "selection_reason": "缺口測試", "collection_minutes": 5},
        LEAD, version=2,
    )
    denied(blocked, 409, "AUDIT_POPULATION_OUTCOME_GAP")
    assert "failed" in blocked.text

    recorded, _ = commit(
        client, runtime, f"{path}/population-gaps", {"note": "要求資料單位補齊失敗與拒絕紀錄"},
        LEAD, version=2, status=201, schema="AuditPlanDetail", schemas=schemas, expected_version=3,
    )
    assert recorded["population_gaps"][0]["code"] == "AUDIT_POPULATION_OUTCOME_GAP"
    assert "failed" in recorded["population_gaps"][0]["missing_outcomes"]

    source.rows = deepcopy(ORIGINALS)
    source.proof.update(source_version="ledger-8", count=len(ORIGINALS), manifest_sha256=digest(MANIFEST))
    sealed = lock_selected(client, runtime, path, get(client, path, LEAD).json()["version"])
    assert len(sealed["population_gaps"]) == 1
    assert sealed["population_gaps"][0]["missing_outcomes"] == ["failed"]
    basis = checked(get(client, f"{path}/population", REVIEWER), 200, schemas, "AuditPopulationBasis")
    assert len(basis["population_gaps"]) == 1


def test_gap_g4_a_e02_plan_change_creates_linked_new_version_with_resource_impact(population_desk):
    """UC-20-A E02: plan change creates a linked new version showing scope and resource impact."""
    client, runtime, _ = population_desk
    plan, _ = commit(client, runtime, "/plans", population_plan_body(client), LEAD, status=201, expected_version=1)
    path = f"/plans/{plan['id']}"
    commit(client, runtime, f"{path}/approval", {"note": "核定原年度計畫"}, REVIEWER, version=1, expected_version=2)

    impact = {"resource_impact": "需增加 16 小時內稽工時"}
    key = str(uuid4())
    changed = post(client, f"{path}/amendments", {"objective": "新增緊急查核範圍", **impact}, LEAD, version=2, key=key)
    linked = met(changed, 201, UNPUBLISHED)
    assert linked["supersedes_plan_id"] == plan["id"] and linked["resource_impact"] == impact["resource_impact"]
    assert linked["id"] != plan["id"] and linked["state"] == "draft"
    # Original plan remains intact and unchanged at version 2.
    assert get(client, path, LEAD).json()["version"] == 2

    lock_selected(client, runtime, path, 2)
    replay = post(client, f"{path}/amendments", {"objective": "新增緊急查核範圍", **impact}, LEAD, version=2, key=key)
    assert replay.status_code == 201 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == linked
    refuse(client, runtime, lambda: post(client, f"{path}/amendments", impact, LEAD, version=2),
           412, "STALE_AGGREGATE_VERSION")


def test_gap_g5a_b_n01_responsible_unit_can_explain_without_rewriting_the_original(platform, schemas):
    """UC-20-B Step 3: the unit adds an explanation and the original event stays as captured."""
    client, runtime = platform
    path, _, _, detail, sample_id, _ = build_finding_plan(client, runtime, schemas)
    evidence = f"{path}/samples/{sample_id}/evidence"
    original = checked(get(client, evidence, REVIEWER), 200, schemas, "AuditSourceSnapshot")
    met(
        post(
            client, f"{path}/workpapers/{detail['workpapers'][0]['id']}/responses",
            {"explanation": "已確認當時未完成簽核，僅補充說明不改原事件時間"},
            OWNER, version=6,
        ),
        201, UNROUTED,
    )
    assert get(client, evidence, REVIEWER).json() == original


def test_gap_g5b_b_n01_workpaper_records_control_precedence_and_limitations(platform, schemas):
    """UC-20-B Steps 2 and 4: the workpaper states whether the control preceded the act and what limits it."""
    client, runtime = platform
    path, _, _, _, sample_id, _ = build_finding_plan(client, runtime, schemas)
    structured = {"control_precedence_verified": False, "limitations": "原簽核紀錄不存在"}
    documented = met(
        post(
            client, f"{path}/workpapers",
            {
                "title": "控制時序核對底稿",
                "procedure": "核對控制是否早於行為發生",
                "conclusion": "查有後補限制",
                "sample_ids": [sample_id],
                **structured,
            },
            LEAD, version=6,
        ),
        201, UNPUBLISHED,
    )
    assert structured.items() <= documented["workpapers"][-1].items()


def test_gap_g6_b_e01_missing_original_event_can_be_documented_as_nonexistent_workpaper(platform):
    """UC-20-B E01: auditor can record missing/nonexistent original evidence in a workpaper even without a sample event."""
    client, runtime = platform
    draft = plan_body(client, source_event(client), kind="project")
    plan, _ = commit(client, runtime, "/plans", draft, LEAD, status=201, expected_version=1)
    path = f"/plans/{plan['id']}"
    commit(client, runtime, f"{path}/approval", {"note": "核定"}, REVIEWER, version=1, expected_version=2)

    missing = [{"kind": "research_signature", "status": "not_found"}]
    documented = met(
        post(
            client, f"{path}/workpapers",
            {
                "title": "原研究簽署缺失底稿",
                "procedure": "調閱當時簽署版本",
                "conclusion": "當時簽署版本不存在，保留缺失事實",
                "sample_ids": [],
                "missing_evidence": missing,
            },
            LEAD, version=2,
        ),
        201, UNPUBLISHED,
    )
    assert documented["workpapers"][-1]["missing_evidence"] == missing


def test_gap_g7_b_e02_plan_member_requests_and_receives_limited_restricted_access(platform):
    """UC-20-B E02: the uncleared lead applies, a cleared colleague approves, and only then is evidence listed."""
    client, runtime = platform
    export_resp = post(
        client, "/evidence-exports",
        {
            "scope": "customer",
            "subject_id": str(uuid4()),
            "purpose": "internal_audit",
            "include_restricted_aml": True,
            "approval_record_id": internal_asset(client, "dual-auditor"),
            "expires_at": (utc_now() + timedelta(days=1)).isoformat(),
        },
        "dual-auditor",
    )
    assert export_resp.status_code == 202
    export_id = export_resp.json()["id"]
    assert get(client, f"/evidence-exports/{export_id}", "dual-auditor").status_code == 200
    events = get(client, "/events", "dual-auditor", limit=200).json()["items"]
    restricted = next(row for row in events if row["aggregate_id"] == export_id and row["classification"] == "aml_restricted")

    # The applicant leads the plan, so plan visibility cannot be what refuses the request.
    plan, _ = commit(client, runtime, "/plans", plan_body(client, restricted), LEAD, status=201, expected_version=1)
    path = f"/plans/{plan['id']}"
    commit(client, runtime, f"{path}/approval", {"note": "核定"}, REVIEWER, version=1, expected_version=2)

    def listed():
        response = get(client, f"{path}/source-events", LEAD)
        assert response.status_code == 200, response.text
        return restricted["id"] in {row["id"] for row in response.json()["items"]}

    assert not listed()
    requested = met(
        post(
            client, f"{path}/access-requests",
            {"purpose": "internal_audit", "scope": "restricted_aml", "reason": "查核 AML 控制"},
            LEAD, version=2,
        ),
        201, UNROUTED,
    )
    assert not listed(), "A pending request must not disclose the evidence"
    request_id = requested["access_requests"][-1]["id"]
    met(
        post(
            client, f"{path}/access-requests/{request_id}/decision",
            {"decision": "approve", "note": "限本計畫及本目的"},
            "dual-auditor", version=requested["version"],
        ),
        200, UNROUTED,
    )
    assert listed()


def test_gap_g8_c_n01_structured_root_cause_operating_proof_and_recheck_sample(platform, schemas):
    """UC-20-C Steps 1-3: structured root cause, corrective actions, and operating-proof assets are kept."""
    client, runtime = platform
    path, finding_id, _, _, sample_id, _ = build_finding_plan(client, runtime, schemas)
    structured = {
        "root_cause": "缺少核決前系統檢核",
        "corrective_actions": ["導入核決前置閘門"],
        "evidence_asset_ids": [internal_asset(client, OWNER)],
    }
    submitted = met(
        post(
            client, f"{path}/findings/{finding_id}/remediation",
            {"summary": "已補雙人核決控制", "evidence_text": "附上新樣本運作紀錄", **structured},
            OWNER, version=6,
        ),
        200, UNPUBLISHED,
    )
    assert structured.items() <= submitted["finding"]["submissions"][-1].items()


def test_gap_g9_c_n01_recurrence_opens_linked_finding_preserving_prior_closure(platform, schemas):
    """UC-20-C Step 4: recurring control failure creates a linked new finding while preserving prior closure basis."""
    client, runtime = platform
    path, finding_id, _, detail, sample_id, _ = build_finding_plan(client, runtime, schemas)
    finding_path = f"{path}/findings/{finding_id}"
    rem, _ = commit(
        client, runtime, f"{finding_path}/remediation",
        {"summary": "改善", "evidence_text": "新樣本", **operating_proof(), "evidence_asset_ids": [internal_asset(client, OWNER)]},
        OWNER, version=6, expected_version=7,
    )
    sub_sha = rem["finding"]["submissions"][0]["sha256"]
    closed, _ = commit(
        client, runtime, f"{finding_path}/review",
        {"decision": "close", "recheck_sample_ids": [fresh_event(client, path)], "submission_sha256": sub_sha, "note": "結案"}, REVIEWER, version=7, expected_version=8,
    )

    repeat = {
        "title": "再發缺失",
        "description": "關聯前次已結案缺失",
        "severity": "high",
        "due_on": day(20),
        "workpaper_id": detail["workpapers"][0]["id"],
        "responsible_unit": "finance",
        "owner_id": identity(client, OWNER),
    }
    reported, _ = commit(client, runtime, f"{path}/reports", {"note": "原查核結案"}, LEAD,
                         version=8, status=201, expected_version=9)
    next_path, _, _, next_detail, _, _ = build_finding_plan(client, runtime, schemas)
    linked_body = {**repeat, "workpaper_id": next_detail["workpapers"][0]["id"],
                   "related_plan_id": reported["id"], "related_finding_id": finding_id}
    cross = post(client, f"{next_path}/findings", linked_body, LEAD, version=6)
    assert cross.status_code == 201, cross.text
    assert cross.json()["findings"][-1]["related_plan_id"] == reported["id"]
    recurred = post(client, f"{finding_path}/recurrence", repeat, LEAD, version=9)
    assert recurred.json()["report_history"][-1] == reported["report"]
    assert recurred.json()["state"] == "evidence_ready"
    prior, linked = met(recurred, 201, UNPUBLISHED)["findings"]
    assert linked["related_finding_id"] == finding_id and linked["state"] == "open"
    assert prior == closed["findings"][0]


def submit_announcement_only(client, runtime, schemas):
    """Leave a finding awaiting review with a remediation that carries no operating proof."""
    path, finding_id, _, _, sample_id, _ = build_finding_plan(client, runtime, schemas)
    finding_path = f"{path}/findings/{finding_id}"
    submitted, _ = commit(
        client, runtime, f"{finding_path}/remediation",
        {"summary": "僅完成內部宣導", "evidence_text": "已發信通知同仁，尚無新控制運作樣本證明"},
        OWNER, version=6, expected_version=7,
    )
    return f"{finding_path}/review", submitted["finding"]["submissions"][0]["sha256"]


def test_gap_g10a_c_e01_closing_without_operating_proof_is_blocked(platform, schemas):
    """UC-20-C E01: an announcement-only remediation does not pass independent review."""
    client, runtime = platform
    review_path, sub_sha = submit_announcement_only(client, runtime, schemas)
    closing = post(
        client, review_path,
        {"decision": "close", "submission_sha256": sub_sha, "note": "無運作證明下嘗試結案"},
        REVIEWER, version=7,
    )
    denied(closing, 409, "AUDIT_OPERATING_PROOF_REQUIRED")


def test_gap_g10b_c_e01_return_lists_unmet_conditions(platform, schemas):
    """UC-20-C E01: returning the remediation records which conditions are still unmet."""
    client, runtime = platform
    review_path, sub_sha = submit_announcement_only(client, runtime, schemas)
    unmet = ["缺少新控制運作樣本證明"]
    returned = met(
        post(
            client, review_path,
            {"decision": "return", "submission_sha256": sub_sha, "note": "退回補證", "unmet_conditions": unmet},
            REVIEWER, version=7,
        ),
        200, UNPUBLISHED,
    )
    assert returned["findings"][0]["state"] == "returned"
    assert returned["findings"][0]["reviews"][-1]["unmet_conditions"] == unmet


def test_gap_g11_c_e02_published_plan_and_board_report_expose_extensions_overdue_and_rates(
    platform, schemas, extension_clock,
):
    """UC-20-C E02 & metrics: published plan and board report expose extension/overdue facts and effectiveness rates."""
    client, runtime = platform
    path, finding_id, _, _, sample_id, _ = build_finding_plan(client, runtime, schemas, due_offset=10)
    finding_path = f"{path}/findings/{finding_id}"
    ext_path = f"{finding_path}/extensions"

    extension_clock(11)
    ext_req, _ = commit(
        client, runtime, ext_path, {**EXTENSION_TEXT, "requested_due_on": day(20)},
        OWNER, version=6, status=201, expected_version=7,
    )
    ext_id = ext_req["extension"]["pending_id"]
    commit(client, runtime, f"{ext_path}/{ext_id}/decision", EXTENSION_APPROVE, REVIEWER, version=7, expected_version=8)
    rem, _ = commit(
        client, runtime, f"{finding_path}/remediation",
        {"summary": "展延後改善", "evidence_text": "新運作樣本", **operating_proof(), "evidence_asset_ids": [internal_asset(client, OWNER)]},
        OWNER, version=8, expected_version=9,
    )
    sub_sha = rem["finding"]["submissions"][0]["sha256"]
    commit(
        client, runtime, f"{finding_path}/review",
        {"decision": "close", "recheck_sample_ids": [fresh_event(client, path)], "submission_sha256": sub_sha, "note": "獨立結案"}, REVIEWER, version=9, expected_version=10,
    )
    reported, _ = commit(
        client, runtime, f"{path}/reports", {"note": "董事會彙整報告"}, LEAD,
        version=10, status=201, expected_version=11,
    )
    finding_pub = reported["findings"][0]
    report_pub = reported["report"]
    assert {"extensions", "effective_due_on", "original_overdue"} <= set(finding_pub)
    assert finding_pub["original_overdue"] is True
    assert {"overdue_count", "extended_count", "on_time_rate", "recurrence_rate", "policy_status"} <= set(report_pub)
    assert report_pub["extended_count"] == 1 and report_pub["policy_status"] == "TBD"


def test_gap_g12_a_n01_composed_m14_declares_the_population(platform):
    """UC-20-A Steps 3-4 on the unmodified assembly: no source, policy or clock is replaced here.

    The scope holds one success only. A declared population is therefore refused for its missing
    outcomes, whereas today the sample is stored unverified and the pack can never be sealed.
    """
    client, runtime = platform
    source = source_event(client)
    plan, _ = commit(client, runtime, "/plans", plan_body(client, source), LEAD, status=201, expected_version=1)
    path = f"/plans/{plan['id']}"
    commit(client, runtime, f"{path}/approval", {"note": "核定"}, REVIEWER, version=1, expected_version=2)
    sampled = post(
        client, f"{path}/samples",
        {"source_event_id": source["id"], "selection_reason": "母體僅含成功事件", "collection_minutes": 5},
        LEAD, version=2,
    )
    denied(sampled, 409, "AUDIT_POPULATION_OUTCOME_GAP")
    assert "failed" in sampled.text
    assert get(client, path, LEAD).json()["samples"] == []

def test_access_beneficiary_cannot_decide(platform):
    client, runtime = platform
    plan, _ = commit(client, runtime, "/plans", plan_body(client, source_event(client)), LEAD, status=201)
    path = f"/plans/{plan['id']}"
    commit(client, runtime, f"{path}/approval", {"note": "核定"}, REVIEWER, version=1)
    requested = post(client, f"{path}/access-requests",
                     {"purpose": "internal_audit", "scope": "restricted_aml", "reason": "查核"},
                     LEAD, version=2).json()
    inbox = get(client, "/workspace", "dual-auditor").json()
    assert inbox["access_inbox"][0]["access_requests"] == requested["access_requests"]
    assert inbox["plans"] == [] and inbox["assignments"] == []
    assert "access_inbox" not in get(client, "/workspace", "beneficiary").json()
    decision = f"{path}/access-requests/{requested['access_requests'][0]['id']}/decision"
    body = {"decision": "approve", "note": "核准"}
    refuse(client, runtime, lambda: post(client, decision, body, "beneficiary", version=3),
           403, "AUDIT_ACCESS_APPROVER_REQUIRED", denied_audits=1)
    assert post(client, decision, body, "dual-auditor", version=3).status_code == 200


def test_access_after_first_sample_recover_expanded_manifest_by_amendment(population_desk):
    from modules.audit.population import digest, select

    client, runtime, source = population_desk
    plan, _ = commit(client, runtime, "/plans", population_plan_body(client), LEAD, status=201)
    path = f"/plans/{plan['id']}"
    sample = lambda identifier: {"source_event_id": identifier, "selection_reason": "重新核對", "collection_minutes": 3}
    commit(client, runtime, path + "/approval", {"note": "核准"}, REVIEWER, version=1)
    first, _ = commit(client, runtime, path + "/samples", sample(selected()[0]), LEAD, version=2, status=201)

    def authorize(target, version):
        requested, _ = commit(client, runtime, target + "/access-requests", {
            "purpose": "internal_audit", "scope": "restricted_aml", "reason": "取用受限紀錄",
        }, LEAD, version=version, status=201)
        decision = target + "/access-requests/" + requested["access_requests"][0]["id"] + "/decision"
        commit(client, runtime, decision, {"decision": "approve", "note": "限本計畫"},
               "compliance-supervisor", version=version + 1)

    authorize(path, 3)
    source.purpose = "internal_audit_restricted"
    restricted = event(2, classification="aml_restricted")
    source.rows[1] = restricted
    manifest = sorted([*MANIFEST, {"id": restricted["id"], "version": 1, "outcome": restricted["outcome"],
                                   "source_sha256": digest(restricted)}], key=lambda row: row["id"])
    source.proof.update(count=len(manifest), manifest_sha256=digest(manifest), source_version="expanded")
    refuse(client, runtime, lambda: post(client, path + "/samples", sample(selected()[1]), LEAD, version=5),
           409, "AUDIT_POPULATION_CHANGED")
    revised, _ = commit(client, runtime, path + "/amendments", {"resource_impact": "受限主體擴大，重核"},
                        LEAD, version=5, status=201)
    target = f"/plans/{revised['id']}"
    commit(client, runtime, target + "/approval", {"note": "核准"}, REVIEWER, version=1)
    authorize(target, 2)
    new_selection = select({"manifest": manifest, "manifest_sha256": digest(manifest)}, POLICY)
    for version, identifier in enumerate(new_selection, 4):
        commit(client, runtime, target + "/samples", sample(identifier), LEAD, version=version, status=201)
    sealed, _ = commit(client, runtime, target + "/evidence-pack", {"note": "封存"}, LEAD, version=6)
    assert sealed["state"] == "evidence_ready"
    assert get(client, path, LEAD).json()["samples"] == first["samples"]
