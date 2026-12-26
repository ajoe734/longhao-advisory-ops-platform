"""UC-06-A to UC-06-D behavior verification and gap reproduction through mounted HTTP routes.

All business mutations go through the mounted FastAPI application routers (and ``world.tick()``
for event relay). Repository snapshots are read-only for assertions. Identities, decision/source
feeds, credentials and signature providers use the existing synthetic environment.

A ``product_gap`` test states what the UX-v5 UC-06 specification requires and fails today.
Only ``SpecGap`` (an ``AssertionError`` subclass) counts as a product gap, so fixture breakage
or unexpected passes fail the suite.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import timedelta
from uuid import uuid4

import pytest

from qa.test_ux_v4_research import (
    API,
    PERSONAS_BY_KEY,
    QualifiedCredential,
    Seeder,
    auth,
    decision_handoff,
    decision_mock,
    iso,
    make_case,
    platform,
    provision_signer_eligibility,
    review,
    upload,
    utc_now,
    workspace,
)
from tests.modules.research.test_ux5_adopt_source import (
    adoption as adopt_body,
    headers as adopt_headers,
)


class SpecGap(AssertionError):
    """The product does not yet satisfy the UC-06 specification."""


def product_gap(code: str, reason: str):
    return pytest.mark.xfail(strict=True, raises=SpecGap, reason=f"{code}: {reason}")


def require_spec(condition: bool, actual: str) -> None:
    if not condition:
        raise SpecGap(actual)


def audit_tuples(world, module_id: str) -> list[tuple[str, str | None, int | None, str]]:
    return [
        (row.action, row.aggregate_id, row.aggregate_version, row.result)
        for row in world.modules[module_id].repository.snapshot().audit_events
    ]


def scope_payload(signal_text: str, *, service_code: str = "SYNTHETIC_RESEARCH") -> dict:
    now = utc_now()
    return {
        "action": "entry",
        "rationale": "合成研究覆核通過後確認正式對客範圍。",
        "signal_text": signal_text,
        "template_version": "syn-uc06-v1",
        "audience_policy": {
            "policy_id": str(uuid4()),
            "policy_version": "syn-uc06-v1",
            "service_codes": [service_code],
            "restriction_policy_version": "syn-uc06-v1",
        },
        "valid_from": iso(now),
        "valid_until": iso(now + timedelta(days=7)),
    }


def freeze_version(client, version: dict, *, actor: str = "analyst", key: str | None = None):
    return client.post(
        f"{API}/report-versions/{version['id']}/freeze",
        headers={
            **auth(actor),
            "If-Match": f'"{version["version"]}"',
            "Idempotency-Key": key or f"freeze-{version['id']}-{uuid4()}",
        },
        json={
            "report_content_sha256": version["report_content_sha256"],
            "bundle_manifest_sha256": version["bundle_manifest_sha256"],
            "canonicalization": "RFC8785",
            "required_review_ids": [row["id"] for row in version["reviews"]],
        },
    )


def approve_both_reviews(client, path: str, version: dict, *, key_prefix: str):
    pro = review(client, path, version, "approve", key=f"{key_prefix}-pro")
    assert pro.status_code == 201, pro.text
    comp = review(
        client,
        path,
        pro.json()["versions"][0],
        "approve",
        actor="compliance-reviewer",
        kind="compliance",
        key=f"{key_prefix}-comp",
    )
    assert comp.status_code == 201, comp.text
    return comp


def supersede_candidate_via_webhook(
    client,
    world,
    *,
    instrument: str = "2330",
    content: str = "Pantheon 更新版研究原稿：修正關鍵假設。",
):
    from modules.pantheon_intake.plugin import SYNTHETIC_PANTHEON_KEY_ID, SYNTHETIC_PANTHEON_SECRET

    now = utc_now()
    artifact = world.register_asset(
        f"pantheon artifact {instrument} v2",
        content=content,
        classification="research_confidential",
        asset_id=str(uuid4()),
    )
    evidence = world.register_asset(
        f"pantheon evidence {instrument} v2",
        content=f"synthetic evidence bundle v2 for {instrument}",
        classification="research_confidential",
        asset_id=str(uuid4()),
    )
    provenance = world.register_asset(
        f"pantheon provenance {instrument} v2",
        content=f"synthetic provenance v2 for {instrument}",
        classification="research_confidential",
        asset_id=str(uuid4()),
    )
    candidate_body = {
        "external_event_id": str(uuid4()),
        "origin": "persona_autonomous",
        "ticket_ref": {"system": "pantheon", "external_id": f"ticket-{instrument}", "kind": "ticket", "version": "2"},
        "artifact_ref": {"system": "pantheon", "external_id": f"artifact-{instrument}", "kind": "report", "version": "2"},
        "artifact_content_sha256": artifact.sha256,
        "evidence_bundle_refs": [
            {
                "system": "pantheon",
                "external_id": f"evidence-{instrument}",
                "kind": "evidence",
                "version": "2",
                "checksum_sha256": evidence.sha256,
            }
        ],
        "source_available_at": iso(now - timedelta(hours=2)),
        "source_created_at": iso(now - timedelta(hours=1)),
        "data_scope": "research_only",
        "provenance_snapshot_asset_id": provenance.asset_id,
        "license_scope_ref": "customer_distribution_licensed",
    }
    raw = json.dumps(candidate_body, ensure_ascii=False).encode("utf-8")
    timestamp, nonce, route = str(int(time.time())), uuid4().hex, f"{API}/research-candidates"
    material = f"{timestamp}\n{nonce}\nPOST\n{route}\n{hashlib.sha256(raw).hexdigest()}".encode("utf-8")
    signature = hmac.new(SYNTHETIC_PANTHEON_SECRET, material, hashlib.sha256).hexdigest()
    response = client.post(
        route,
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Integration-Key-Id": SYNTHETIC_PANTHEON_KEY_ID,
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Nonce": nonce,
            "X-Webhook-Signature": signature,
            "Idempotency-Key": f"supersede-{instrument}-{uuid4()}",
        },
    )
    assert response.status_code == 202, response.text
    world.tick()
    return response, response.json()["id"]


def propose_people_conflict(client, world, *, persona: str = "analyst-signer", instrument: str = "TWSE:2330"):
    actor_id = str(PERSONAS_BY_KEY[persona].id)
    current = client.get(f"{API}/people/staff/{actor_id}", headers=auth(persona))
    assert current.status_code == 200, current.text
    evidence = world.register_asset(
        f"people conflict {persona} {uuid4()}",
        content="synthetic conflict disclosure evidence",
    )
    created = client.post(
        f"{API}/people/staff/{actor_id}/changes",
        headers={
            **auth(persona),
            "If-Match": current.headers["etag"],
            "Idempotency-Key": f"conflict-{uuid4()}",
        },
        json={
            "kind": "conflict_disclosure",
            "details": {"instruments": [instrument]},
            "effective_at": iso(utc_now() - timedelta(minutes=1)),
            "reason": "合成利益衝突揭露",
            "evidence_id": evidence.asset_id,
        },
    )
    assert created.status_code == 201, created.text
    return created


# ---------------------------------------------------------------------------
# UC-06-C: 退回補充、再次覆核與不採用
# ---------------------------------------------------------------------------


def test_uc06_c_n01_return_supplement_rereview_and_negative_guards(platform):
    client, world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"

    initial = workspace(client, path)
    assert initial.status_code == 200, initial.text
    uploaded = upload(
        client,
        path,
        initial,
        "初版研究稿：缺少毛利率敏感度來源。",
        instrument=instrument,
        key="uc06-c-n01-v1",
    )
    assert uploaded.status_code == 201, uploaded.text
    v1 = uploaded.json()["versions"][0]
    assert v1["version_number"] == 1 and v1["state"] == "draft"

    # Round 1: reviewer requests additional evidence.
    return_key = "uc06-c-n01-return-1"
    returned = review(client, path, v1, "request_evidence", ready=False, key=return_key)
    assert returned.status_code == 201, returned.text
    v1_after = returned.json()["versions"][0]
    assert v1_after["state"] == "changes_requested"
    assert v1_after["version"] == v1["version"] + 1
    assert returned.json()["allowed_publication_scope"] is False
    assert ("m07.record_report_review", v1_after["reviews"][0]["id"], 1, "succeeded") in audit_tuples(world, "M07")

    # Negative guards: unauthorized callers, self-review, wrong discipline, stale ETag, idempotency conflict.
    before_reviews = dict(world.modules["M07"].repository.snapshot().reviews)
    before_succeeded_audits = [row for row in audit_tuples(world, "M07") if row[3] == "succeeded"]

    assert review(client, path, v1_after, "approve", actor="analyst-2").status_code == 404
    assert review(client, path, v1_after, "approve", actor="platform-admin").status_code == 403
    self_review = review(client, path, v1_after, "approve", actor="analyst")
    assert self_review.status_code == 403 and self_review.json()["code"] == "RESEARCH_REVIEW_ROLE_REQUIRED"
    wrong_kind = review(client, path, v1_after, "approve", actor="compliance-reviewer", kind="professional")
    assert wrong_kind.status_code == 403 and wrong_kind.json()["code"] == "RESEARCH_REVIEW_ROLE_REQUIRED"

    stale = review(client, path, v1, "approve")
    assert stale.status_code == 412 and stale.json()["code"] == "RESEARCH_VERSION_STALE"

    # Idempotent replay returns the original receipt without duplicating review records.
    replay = review(client, path, v1, "request_evidence", ready=False, key=return_key)
    assert replay.status_code == 201 and replay.headers["idempotency-replayed"] == "true"
    assert replay.json() == returned.json()
    conflict = client.post(
        f"{path}/research-versions/{v1['id']}/review",
        headers={**auth("analyst-reviewer"), "If-Match": f'"{v1["version"]}"', "Idempotency-Key": return_key},
        json={
            "disposition": "request_evidence",
            "review_type": "professional",
            "note": "修改後的說明文字",
            "checklist": {"source_confirmed": False, "figures_confirmed": False, "risks_confirmed": False},
        },
    )
    assert conflict.status_code == 409 and conflict.json()["code"] == "RESEARCH_IDEMPOTENCY_CONFLICT"

    assert world.modules["M07"].repository.snapshot().reviews == before_reviews
    assert [row for row in audit_tuples(world, "M07") if row[3] == "succeeded"] == before_succeeded_audits

    # Round 2: supplement on the same review case and report; prior review remains visible.
    after_return_ws = workspace(client, path)
    assert after_return_ws.status_code == 200
    assert after_return_ws.json()["versions"][0]["reviews"][0]["disposition"] == "request_evidence"
    assert after_return_ws.json()["versions"][0]["reviews"][0]["note"]

    supplemented = upload(
        client,
        path,
        after_return_ws,
        "補充研究稿：已補齊毛利率敏感度來源與風險假設。",
        base=v1_after["id"],
        key="uc06-c-n01-v2",
    )
    assert supplemented.status_code == 201, supplemented.text
    assert supplemented.json()["review_case_id"] == decision["review_case_id"]
    assert supplemented.json()["report"]["id"] == uploaded.json()["report"]["id"]
    v2, prior_v1 = supplemented.json()["versions"]
    assert len(supplemented.json()["versions"]) == 2
    assert v2["version_number"] == 2 and v2["state"] == "draft" and v2["reviews"] == []
    assert prior_v1["id"] == v1_after["id"] and len(prior_v1["reviews"]) == 1
    assert supplemented.json()["comparison"] is not None

    # Fresh reviews on v2 unlock publication-scope confirmation; formal v3 then freezes cleanly.
    reviewed_v2 = approve_both_reviews(client, path, v2, key_prefix="uc06-c-n01-v2")
    assert reviewed_v2.json()["allowed_publication_scope"] is False  # compliance-reviewer cannot confirm scope
    assert workspace(client, path, actor="analyst").json()["allowed_publication_scope"] is True

    scoped = client.post(
        f"{path}/research-versions/{v2['id']}/publication-scope",
        headers={
            **auth("analyst"),
            "If-Match": reviewed_v2.headers["etag"],
            "Idempotency-Key": "uc06-c-n01-scope",
        },
        json=scope_payload("【2330】補充研究已完成覆核並確認對客範圍。"),
    )
    assert scoped.status_code == 201, scoped.text
    formal_v3 = scoped.json()["versions"][0]
    assert formal_v3["publication_scope_pending"] is False and formal_v3["reviews"] == []

    reviewed_v3 = approve_both_reviews(client, path, formal_v3, key_prefix="uc06-c-n01-v3")
    formal_v3 = reviewed_v3.json()["versions"][0]
    frozen = freeze_version(client, formal_v3, key="uc06-c-n01-freeze")
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["state"] == "ready_to_sign"
    assert ("m07.freeze_report_version", formal_v3["id"], formal_v3["version"] + 1, "succeeded") in audit_tuples(
        world, "M07"
    )
    assert any(
        row.event_type == "report.version_frozen" and row.aggregate_id == formal_v3["id"]
        for row in world.modules["M07"].repository.snapshot().outbox.values()
    )


def test_uc06_c_e01_unrelated_supplement_stays_blocked_across_rounds(platform):
    client, world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"

    v1 = upload(client, path, workspace(client, path), "初版研究：缺少現金流依據。", instrument=instrument).json()["versions"][0]
    returned_v1 = review(client, path, v1, "request_evidence", ready=False, key="uc06-c-e01-r1")
    assert returned_v1.status_code == 201, returned_v1.text
    v1_state = returned_v1.json()["versions"][0]
    assert v1_state["state"] == "changes_requested"

    # Analyst uploads an unrelated wording change on the same case.
    unrelated = upload(
        client,
        path,
        returned_v1,
        "無關修訂：僅調整段落標題與排版。",
        base=v1_state["id"],
        key="uc06-c-e01-v2",
    )
    assert unrelated.status_code == 201, unrelated.text
    v2 = unrelated.json()["versions"][0]

    # Reviewer returns v2 again; no parallel report or case is created and scope/freeze remain blocked.
    returned_v2 = review(client, path, v2, "return", ready=False, key="uc06-c-e01-r2")
    assert returned_v2.status_code == 201, returned_v2.text
    v2_state = returned_v2.json()["versions"][0]
    assert v2_state["state"] == "changes_requested"
    assert len(world.modules["M07"].repository.snapshot().reports) == 1

    scope_blocked = client.post(
        f"{path}/research-versions/{v2_state['id']}/publication-scope",
        headers={
            **auth("analyst"),
            "If-Match": returned_v2.headers["etag"],
            "Idempotency-Key": "uc06-c-e01-scope-blocked",
        },
        json=scope_payload("不應通過的對客範圍"),
    )
    assert scope_blocked.status_code == 409 and scope_blocked.json()["code"] == "RESEARCH_SUBSTANTIVE_REVIEW_REQUIRED"
    assert freeze_version(client, v2_state, key="uc06-c-e01-freeze-blocked").status_code == 409

    # Round 3 actually addresses the issue; both reviews approve and all three rounds stay preserved.
    fixed = upload(
        client,
        path,
        returned_v2,
        "第三版研究：已補入自由現金流依據與來源。",
        base=v2_state["id"],
        key="uc06-c-e01-v3",
    )
    assert fixed.status_code == 201, fixed.text
    v3 = fixed.json()["versions"][0]
    reviewed_v3 = approve_both_reviews(client, path, v3, key_prefix="uc06-c-e01-v3")
    assert reviewed_v3.json()["allowed_publication_scope"] is False  # compliance-reviewer cannot confirm scope
    analyst_ws = workspace(client, path, actor="analyst").json()
    assert analyst_ws["allowed_publication_scope"] is True
    versions = analyst_ws["versions"]
    assert [row["version_number"] for row in versions] == [3, 2, 1]
    assert [row["disposition"] for row in versions[0]["reviews"]] == ["approve", "approve"]
    assert versions[1]["reviews"][0]["disposition"] == "return"
    assert versions[2]["reviews"][0]["disposition"] == "request_evidence"
    assert len(world.modules["M07"].repository.snapshot().reviews) == 4


def test_uc06_c_e02_reject_blocks_scope_freeze_and_preserves_evidence(platform):
    client, world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"

    initial = workspace(client, path)
    uploaded = upload(client, path, initial, "決策已失效的研究草稿。", instrument=instrument, key="uc06-c-e02-v1")
    assert uploaded.status_code == 201, uploaded.text
    v1 = uploaded.json()["versions"][0]

    # Author/analyst cannot record a reviewer rejection.
    denied = review(client, path, v1, "reject", actor="analyst", ready=False)
    assert denied.status_code == 403 and denied.json()["code"] == "RESEARCH_REVIEW_ROLE_REQUIRED"

    # Reviewer rejects v1.
    reject_key = "uc06-c-e02-reject"
    rejected = review(client, path, v1, "reject", ready=False, key=reject_key)
    assert rejected.status_code == 201, rejected.text
    v1_rejected = rejected.json()["versions"][0]
    review_id = v1_rejected["reviews"][0]["id"]
    m07_state = world.modules["M07"].repository.snapshot()
    stored_review = m07_state.reviews[world.tenant_id, review_id]
    assert stored_review.decision == "reject"
    assert stored_review.reason_code == "research_reject"
    checklist = json.loads(world.assets[stored_review.checklist_result_asset_id].content)
    assert checklist["disposition"] == "reject" and checklist["note"]
    assert ("m07.record_report_review", review_id, 1, "succeeded") in audit_tuples(world, "M07")

    # Idempotent replay creates no duplicate review record.
    replay = review(client, path, v1, "reject", ready=False, key=reject_key)
    assert replay.status_code == 201 and replay.headers["idempotency-replayed"] == "true"
    assert len(world.modules["M07"].repository.snapshot().reviews) == 1

    # Even if compliance later approves, the unresolved professional rejection blocks scope & freeze.
    comp = review(
        client,
        path,
        v1_rejected,
        "approve",
        actor="compliance-reviewer",
        kind="compliance",
        key="uc06-c-e02-comp",
    )
    assert comp.status_code == 201, comp.text
    assert comp.json()["allowed_publication_scope"] is False
    v1_after_comp = comp.json()["versions"][0]

    scope_blocked = client.post(
        f"{path}/research-versions/{v1_after_comp['id']}/publication-scope",
        headers={
            **auth("analyst"),
            "If-Match": comp.headers["etag"],
            "Idempotency-Key": "uc06-c-e02-scope-blocked",
        },
        json=scope_payload("不應成立的對客訊號"),
    )
    assert scope_blocked.status_code == 409 and scope_blocked.json()["code"] == "RESEARCH_SUBSTANTIVE_REVIEW_REQUIRED"
    assert freeze_version(client, v1_after_comp, key="uc06-c-e02-freeze-blocked").status_code == 409
    assert not world.modules["M07"].repository.snapshot().signature_requests
    assert not world.modules["M08"].repository.snapshot().publications

    # Source artifact and draft v1 remain readable and downloadable.
    for asset_id in (initial.json()["source_artifact"]["id"], v1["artifact"]["id"]):
        dl = client.get(f"{path}/research-artifacts/{asset_id}", headers=auth("analyst"))
        assert dl.status_code == 200 and dl.content


@product_gap("G5", "退修介面不接受結構化問題清單與負責對象")
def test_uc06_c_n01_gap_g5_return_requires_structured_issues_and_owner(platform):
    client, _world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"
    v1 = upload(client, path, workspace(client, path), "研究稿待退修。", instrument=instrument).json()["versions"][0]

    structured = client.post(
        f"{path}/research-versions/{v1['id']}/review",
        headers={
            **auth("analyst-reviewer"),
            "If-Match": f'"{v1["version"]}"',
            "Idempotency-Key": "uc06-c-g5-structured",
        },
        json={
            "disposition": "request_evidence",
            "review_type": "professional",
            "note": "請補回毛利率假設來源",
            "checklist": {"source_confirmed": False, "figures_confirmed": False, "risks_confirmed": False},
            "issues": [
                {
                    "category": "assumption",
                    "description": "缺少毛利率假設",
                    "responsible_role": "research_ops",
                }
            ],
        },
    )
    require_spec(
        structured.status_code == 201,
        f"structured return issues rejected: status={structured.status_code} code={structured.json().get('code')}",
    )


@product_gap("G6", "補回無關內容後新版本未保留跨版未解問題追蹤")
def test_uc06_c_e01_gap_g6_unrelated_upload_keeps_unresolved_issue_open(platform):
    client, _world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"

    v1 = upload(client, path, workspace(client, path), "初版：缺少風險來源。", instrument=instrument).json()["versions"][0]
    returned = review(client, path, v1, "request_evidence", ready=False)
    assert returned.status_code == 201, returned.text
    v2_resp = upload(client, path, returned, "無關修改：僅調整標題。", base=v1["id"])
    assert v2_resp.status_code == 201, v2_resp.text

    ws = workspace(client, path).json()
    v2 = ws["versions"][0]
    has_open_issue_tracker = bool(ws.get("open_issues") or ws.get("unresolved_issues") or v2.get("unresolved_issues"))
    require_spec(
        has_open_issue_tracker,
        f"v2 state={v2['state']} reviews={v2['reviews']} keys={sorted(ws.keys())} without carried-over unresolved issues",
    )


@product_gap("G7", "reject 未成為終態，版本仍為 changes_requested 且案件仍可繼續上傳與覆核")
def test_uc06_c_e02_gap_g7_reject_is_terminal_and_blocks_further_edits_or_approvals(platform):
    client, _world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"

    v1 = upload(client, path, workspace(client, path), "不應採用的研究稿。", instrument=instrument).json()["versions"][0]
    rejected = review(client, path, v1, "reject", ready=False)
    assert rejected.status_code == 201, rejected.text

    ws = workspace(client, path).json()
    reviewer_ws = workspace(client, path, actor="analyst-reviewer").json()
    case = client.get(path, headers=auth("analyst")).json()
    v1_after = ws["versions"][0]
    require_spec(
        v1_after["state"] == "rejected"
        and case["state"] == "rejected"
        and ws["allowed_upload"] is False
        and reviewer_ws["allowed_reviews"] == [],
        (
            f"version.state={v1_after['state']} case.state={case['state']} "
            f"allowed_upload={ws['allowed_upload']} reviewer_allowed_reviews={reviewer_ws['allowed_reviews']}"
        ),
    )


@product_gap("G8", "缺少分析師主動不採用入口且退修拒絕後未同步停止決策案（須與 UX5-DECISION 協調）")
def test_uc06_c_e02_gap_g8_analyst_not_adopt_closes_case_and_stops_decision(platform):
    client, _world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"

    v1 = upload(client, path, workspace(client, path), "待判斷是否不採用之研究稿。", instrument=instrument).json()["versions"][0]
    rejected = review(client, path, v1, "reject", ready=False)
    assert rejected.status_code == 201, rejected.text

    not_adopt = client.post(
        f"{path}/not-adopt",
        headers={
            **auth("analyst"),
            "If-Match": rejected.headers["etag"],
            "Idempotency-Key": "uc06-c-g8-not-adopt",
        },
        json={"reason": "決策已失效，不採用此研究"},
    )
    decision_after = client.get(f"{API}/decision-cases/{decision['id']}", headers=auth("analyst")).json()
    require_spec(
        not_adopt.status_code in (200, 201) or decision_after["state"] != "handed_off",
        f"not_adopt.status={not_adopt.status_code} decision.state={decision_after['state']}",
    )


# ---------------------------------------------------------------------------
# UC-06-A-E01: 現有依據不能支持本次方向，退回補充且舊確認不沿用
# ---------------------------------------------------------------------------


def test_uc06_a_e01_insufficient_evidence_return_voids_prior_approval_until_fresh_version(platform):
    client, world = platform
    path, case_id, candidate_id, _ = make_case(client, world)
    decision_mock(world, case_id, candidate_id)
    before = workspace(client, path)
    assert before.status_code == 200 and before.json()["report"] is None

    adopted = client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before), json=adopt_body(before))
    assert adopted.status_code == 201, adopted.text
    v1 = adopted.json()["versions"][0]
    assert v1["state"] == "draft"

    # Compliance approves first, then professional reviewer returns for insufficient evidence.
    comp = review(client, path, v1, "approve", actor="compliance-reviewer", kind="compliance", key="uc06-a-e01-comp-v1")
    assert comp.status_code == 201, comp.text
    v1_comp = comp.json()["versions"][0]

    returned = review(client, path, v1_comp, "request_evidence", ready=False, key="uc06-a-e01-return-v1")
    assert returned.status_code == 201, returned.text
    v1_ret = returned.json()["versions"][0]
    assert v1_ret["state"] == "changes_requested"
    assert workspace(client, path, actor="analyst").json()["allowed_publication_scope"] is False

    scope_blocked = client.post(
        f"{path}/research-versions/{v1_ret['id']}/publication-scope",
        headers={
            **auth("analyst"),
            "If-Match": returned.headers["etag"],
            "Idempotency-Key": "uc06-a-e01-scope-blocked",
        },
        json=scope_payload("不應沿用舊確認的對客訊號"),
    )
    assert scope_blocked.status_code == 409 and scope_blocked.json()["code"] == "RESEARCH_SUBSTANTIVE_REVIEW_REQUIRED"
    assert freeze_version(client, v1_ret, key="uc06-a-e01-freeze-blocked").status_code == 409

    # New evidence version does not inherit v1's prior approval.
    v2_resp = upload(
        client,
        path,
        returned,
        "補齊新證據之修訂版：支持本次建議方向。",
        base=v1_ret["id"],
        key="uc06-a-e01-v2",
    )
    assert v2_resp.status_code == 201, v2_resp.text
    v2 = v2_resp.json()["versions"][0]
    assert v2["reviews"] == [] and v2["state"] == "draft"
    assert review(client, path, v1_ret, "approve").status_code == 412

    reviewed_v2 = approve_both_reviews(client, path, v2, key_prefix="uc06-a-e01-v2")
    assert workspace(client, path, actor="analyst").json()["allowed_publication_scope"] is True
    scoped = client.post(
        f"{path}/research-versions/{v2['id']}/publication-scope",
        headers={
            **auth("analyst"),
            "If-Match": reviewed_v2.headers["etag"],
            "Idempotency-Key": "uc06-a-e01-scope-v2",
        },
        json=scope_payload("【2330】補齊證據後確認對客範圍。"),
    )
    assert scoped.status_code == 201, scoped.text
    assert any(
        action == "m07.record_report_review" and result == "succeeded"
        for action, _agg_id, _ver, result in audit_tuples(world, "M07")
    )


@product_gap("G1", "尚未採用原稿前缺少非 Servant 的退回來源入口")
def test_uc06_a_e01_gap_g1_analyst_can_return_unadopted_source_to_source_from_s061(platform):
    client, world = platform
    path, case_id, candidate_id, _ = make_case(client, world)
    decision_mock(world, case_id, candidate_id)
    before = workspace(client, path)
    assert before.status_code == 200 and before.json()["report"] is None

    return_source = client.post(
        f"{path}/return-to-source",
        headers={
            **auth("analyst"),
            "If-Match": before.headers["etag"],
            "Idempotency-Key": "uc06-a-e01-g1-return",
        },
        json={"reason": "現有依據不足以支持本次方向"},
    )
    rev_without_conv = client.post(
        f"{path}/revision-requests",
        headers={
            **auth("analyst"),
            "If-Match": before.headers["etag"],
            "Idempotency-Key": "uc06-a-e01-g1-rev",
        },
        json={"instructions": "請補齊依據", "required_evidence_refs": [], "requested_output": "additional_evidence"},
    )
    require_spec(
        return_source.status_code in (200, 201, 202) or rev_without_conv.status_code in (200, 201, 202),
        f"return_to_source.status={return_source.status_code} revision_without_conv.status={rev_without_conv.status_code}",
    )


# ---------------------------------------------------------------------------
# UC-06-D: 審查中出現重大新資訊或資格改變
# ---------------------------------------------------------------------------


def test_uc06_d_n01_superseded_source_and_reassignment_and_people_conflict_block_stale_confirmation(platform):
    client, world = platform

    # Part A: Superseded source marks M06 stale and M07 superseded; old draft can no longer be edited or reviewed.
    path_a, case_a, _cand_a, _ = make_case(client, world, instrument="2330")
    before_a = workspace(client, path_a)
    adopted_a = client.post(f"{path_a}/research-versions/adopt-source", headers=adopt_headers(before_a), json=adopt_body(before_a))
    assert adopted_a.status_code == 201, adopted_a.text
    v1_a = adopted_a.json()["versions"][0]
    pro_a = review(client, path_a, v1_a, "approve", key="uc06-d-n01-a-pro")
    assert pro_a.status_code == 201, pro_a.text
    v1_a_reviewed = pro_a.json()["versions"][0]

    supersede_candidate_via_webhook(client, world, instrument="2330")

    case_after = client.get(path_a, headers=auth("analyst"))
    assert case_after.status_code == 200
    assert case_after.json()["state"] == "stale"
    assert case_after.json()["source_version_stale"] is True
    assert any(action == "m06.consume.research.candidate_superseded" for action, *_ in audit_tuples(world, "M06"))
    assert any(action == "m07.consume.research.candidate_superseded" for action, *_ in audit_tuples(world, "M07"))

    ws_a = workspace(client, path_a)
    assert ws_a.status_code == 200
    assert ws_a.json()["source_needs_attention"] is True
    assert ws_a.json()["allowed_upload"] is False
    assert ws_a.json()["allowed_reviews"] == []
    assert ws_a.json()["allowed_publication_scope"] is False

    blocked_upload = upload(client, path_a, ws_a, "過期來源後的修訂", base=v1_a_reviewed["id"], key="uc06-d-n01-a-up")
    assert blocked_upload.status_code == 409 and blocked_upload.json()["code"] == "RESEARCH_SOURCE_CHANGED"
    blocked_review = review(
        client,
        path_a,
        v1_a_reviewed,
        "approve",
        actor="compliance-reviewer",
        kind="compliance",
        key="uc06-d-n01-a-comp",
    )
    assert blocked_review.status_code == 409 and blocked_review.json()["code"] == "RESEARCH_REVIEW_UNAVAILABLE"

    # Part B: Supervisor reassignment hands off the same case & history cleanly with negative guards.
    path_b, case_b, _cand_b, _ = make_case(client, world, instrument="2317")
    before_b = workspace(client, path_b)
    body_b = {**adopt_body(before_b), "instrument": {"market": "TWSE", "instrument_code": "2317", "instrument_type": "equity"}}
    adopted_b = client.post(
        f"{path_b}/research-versions/adopt-source",
        headers={**adopt_headers(before_b), "Idempotency-Key": "adopt-source-2317"},
        json=body_b,
    )
    assert adopted_b.status_code == 201, adopted_b.text
    v1_b = adopted_b.json()["versions"][0]
    ret_b = review(client, path_b, v1_b, "request_evidence", ready=False, key="uc06-d-n01-b-ret")
    assert ret_b.status_code == 201, ret_b.text

    case_b_get = client.get(path_b, headers=auth("analyst"))
    assert case_b_get.status_code == 200, case_b_get.text
    assign_body = {"assignee_id": str(PERSONAS_BY_KEY["analyst-2"].id), "reason_code": "qualification_reassignment"}
    assert client.post(
        f"{path_b}/assignment",
        headers={**auth("analyst"), "If-Match": case_b_get.headers["etag"], "Idempotency-Key": "reassign-unauth"},
        json=assign_body,
    ).status_code == 403
    assert client.post(
        f"{path_b}/assignment",
        headers={**auth("research-supervisor"), "If-Match": '"1"', "Idempotency-Key": "reassign-stale"},
        json=assign_body,
    ).status_code == 412

    assign_key = "uc06-d-n01-b-reassign"
    reassigned = client.post(
        f"{path_b}/assignment",
        headers={**auth("research-supervisor"), "If-Match": case_b_get.headers["etag"], "Idempotency-Key": assign_key},
        json=assign_body,
    )
    assert reassigned.status_code == 200, reassigned.text
    assert reassigned.json()["version"] == case_b_get.json()["version"] + 1
    assert ("m06.assign_review_case", case_b, reassigned.json()["version"], "succeeded") in audit_tuples(world, "M06")

    assign_audits_before = [row for row in audit_tuples(world, "M06") if row[0] == "m06.assign_review_case"]
    assign_replay = client.post(
        f"{path_b}/assignment",
        headers={**auth("research-supervisor"), "If-Match": case_b_get.headers["etag"], "Idempotency-Key": assign_key},
        json=assign_body,
    )
    assert assign_replay.status_code == 200 and assign_replay.headers["idempotency-replayed"] == "true"
    assert [row for row in audit_tuples(world, "M06") if row[0] == "m06.assign_review_case"] == assign_audits_before

    assert workspace(client, path_b, actor="analyst").status_code == 404
    assert upload(client, path_b, ret_b, "原分析師不得續寫", base=v1_b["id"], actor="analyst").status_code == 404

    ws_b2 = workspace(client, path_b, actor="analyst-2")
    assert ws_b2.status_code == 200
    assert ws_b2.json()["review_case_id"] == case_b
    assert ws_b2.json()["report"]["id"] == adopted_b.json()["report"]["id"]
    assert ws_b2.json()["versions"][0]["reviews"][0]["disposition"] == "request_evidence"
    v2_b = upload(
        client,
        path_b,
        ws_b2,
        "接手分析師重新確認並上傳新版。",
        base=v1_b["id"],
        actor="analyst-2",
        instrument="2317",
        key="uc06-d-n01-b-v2",
    )
    assert v2_b.status_code == 201, v2_b.text
    assert v2_b.json()["versions"][0]["author_id"] == str(PERSONAS_BY_KEY["analyst-2"].id)

    # Part C: People conflict disclosure mid-review immediately flips signing-preview invalid and blocks signature.
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path_c = f"{API}/review-cases/{decision['review_case_id']}"
    v1_c = upload(client, path_c, workspace(client, path_c), "決策研究初稿。", instrument=instrument).json()["versions"][0]
    rev1_c = approve_both_reviews(client, path_c, v1_c, key_prefix="uc06-d-n01-c-v1")
    scoped_c = client.post(
        f"{path_c}/research-versions/{v1_c['id']}/publication-scope",
        headers={
            **auth("analyst"),
            "If-Match": rev1_c.headers["etag"],
            "Idempotency-Key": "uc06-d-n01-c-scope",
        },
        json=scope_payload(f"【{instrument}】衝突檢查測試訊號。"),
    )
    assert scoped_c.status_code == 201, scoped_c.text
    formal_c = scoped_c.json()["versions"][0]
    rev2_c = approve_both_reviews(client, path_c, formal_c, key_prefix="uc06-d-n01-c-formal")
    formal_c = rev2_c.json()["versions"][0]
    frozen_c = freeze_version(client, formal_c, key="uc06-d-n01-c-freeze")
    assert frozen_c.status_code == 200, frozen_c.text

    signer_id = str(PERSONAS_BY_KEY["analyst-signer"].id)
    credential_id = str(uuid4())
    world.service("M07", "qualifications").register(
        world.tenant_id,
        signer_id,
        credential_id,
        QualifiedCredential(credential_id, signer_id, "analyst_report", utc_now() + timedelta(days=30), f"subject:{signer_id}"),
    )
    provision_signer_eligibility(Seeder(client, world), credential_id)

    preview_ok = client.post(
        f"{API}/report-versions/{formal_c['id']}/signing-preview",
        headers={**auth("analyst-signer"), "If-Match": frozen_c.headers["etag"]},
        json={"credential_id": credential_id},
    )
    assert preview_ok.status_code == 200 and preview_ok.json()["qualification"] == "valid"

    propose_people_conflict(client, world, persona="analyst-signer", instrument=f"TWSE:{instrument}")

    preview_blocked = client.post(
        f"{API}/report-versions/{formal_c['id']}/signing-preview",
        headers={**auth("analyst-signer"), "If-Match": frozen_c.headers["etag"]},
        json={"credential_id": credential_id},
    )
    assert preview_blocked.status_code == 200 and preview_blocked.json()["qualification"] == "invalid"

    sign_blocked = client.post(
        f"{API}/report-versions/{formal_c['id']}/signature",
        headers={
            **auth("analyst-signer"),
            "If-Match": frozen_c.headers["etag"],
            "Idempotency-Key": "uc06-d-n01-c-sign-blocked",
        },
        json={
            "report_content_sha256": formal_c["report_content_sha256"],
            "bundle_manifest_sha256": formal_c["bundle_manifest_sha256"],
            "credential_id": credential_id,
            "required_review_ids": [row["id"] for row in formal_c["reviews"]],
            "signing_intent_confirmed": True,
        },
    )
    assert sign_blocked.status_code == 403 and sign_blocked.json()["code"] == "PEOPLE_INSTRUMENT_CONFLICT"
    assert not world.modules["M07"].repository.snapshot().signature_requests
    assert not world.modules["M08"].repository.snapshot().publications


def test_uc06_d_e01_no_qualified_signer_blocks_signing_until_recovery_without_backdating(platform):
    client, world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"

    v1 = upload(client, path, workspace(client, path), "待合格簽署人確認之研究。", instrument=instrument).json()["versions"][0]
    rev1 = approve_both_reviews(client, path, v1, key_prefix="uc06-d-e01-v1")
    scoped = client.post(
        f"{path}/research-versions/{v1['id']}/publication-scope",
        headers={
            **auth("analyst"),
            "If-Match": rev1.headers["etag"],
            "Idempotency-Key": "uc06-d-e01-scope",
        },
        json=scope_payload(f"【{instrument}】合格簽署恢復測試訊號。"),
    )
    assert scoped.status_code == 201, scoped.text
    formal = scoped.json()["versions"][0]
    rev2 = approve_both_reviews(client, path, formal, key_prefix="uc06-d-e01-formal")
    formal = rev2.json()["versions"][0]
    frozen = freeze_version(client, formal, key="uc06-d-e01-freeze")
    assert frozen.status_code == 200, frozen.text
    frozen_at = frozen.json()["frozen_at"]

    signer_id = str(PERSONAS_BY_KEY["analyst-signer"].id)
    credential_id = str(uuid4())
    world.service("M07", "qualifications").register(
        world.tenant_id,
        signer_id,
        credential_id,
        QualifiedCredential(credential_id, signer_id, "analyst_report", utc_now() + timedelta(days=30), f"subject:{signer_id}"),
    )
    # Without People eligibility approvals, People strips analyst_signer so preview is forbidden
    # and signature creation is denied with PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING.
    preview_missing = client.post(
        f"{API}/report-versions/{formal['id']}/signing-preview",
        headers={**auth("analyst-signer"), "If-Match": frozen.headers["etag"]},
        json={"credential_id": credential_id},
    )
    assert preview_missing.status_code == 403 and preview_missing.json()["code"] == "forbidden", preview_missing.text

    sign_body = {
        "report_content_sha256": formal["report_content_sha256"],
        "bundle_manifest_sha256": formal["bundle_manifest_sha256"],
        "credential_id": credential_id,
        "required_review_ids": [row["id"] for row in formal["reviews"]],
        "signing_intent_confirmed": True,
    }
    denied = client.post(
        f"{API}/report-versions/{formal['id']}/signature",
        headers={
            **auth("analyst-signer"),
            "If-Match": frozen.headers["etag"],
            "Idempotency-Key": "uc06-d-e01-sign-denied",
        },
        json=sign_body,
    )
    assert denied.status_code == 403 and denied.json()["code"] == "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"
    assert not world.modules["M07"].repository.snapshot().signature_requests
    assert not world.modules["M08"].repository.snapshot().publications

    # Recover via formal People maker/checker eligibility approvals on the same report version.
    seeder = Seeder(client, world)
    provision_signer_eligibility(seeder, credential_id)
    preview_ok = client.post(
        f"{API}/report-versions/{formal['id']}/signing-preview",
        headers={**auth("analyst-signer"), "If-Match": frozen.headers["etag"]},
        json={"credential_id": credential_id},
    )
    assert preview_ok.status_code == 200 and preview_ok.json()["qualification"] == "valid"

    session_1 = client.post(
        f"{API}/report-versions/{formal['id']}/signature",
        headers={
            **auth("analyst-signer"),
            "If-Match": frozen.headers["etag"],
            "Idempotency-Key": "uc06-d-e01-sign-1",
        },
        json=sign_body,
    )
    assert session_1.status_code == 202, session_1.text

    # Backdated callback (signed_at before frozen_at) is quarantined and reopens ready_to_sign.
    signed_asset = world.register_asset("uc06-d-e01 signed", classification="research_confidential", asset_id=str(uuid4()))
    verification = world.register_asset("uc06-d-e01 verify", classification="research_confidential", asset_id=str(uuid4()))
    from datetime import datetime

    backdated_time = iso(datetime.fromisoformat(frozen_at.replace("Z", "+00:00")) - timedelta(minutes=5))
    cb_headers = {
        **auth("signature-adapter"),
        **seeder.webhook_headers("m07-signature-provider", signature="valid"),
    }
    bad_cb = client.post(
        f"{API}/webhooks/analyst-signatures",
        headers={**cb_headers, "Idempotency-Key": "uc06-d-e01-cb-backdated"},
        json={
            "event_id": str(uuid4()),
            "signature_request_id": session_1.json()["id"],
            "provider_session_ref": session_1.json()["provider_session_ref"],
            "report_version_id": formal["id"],
            "report_content_sha256": formal["report_content_sha256"],
            "bundle_manifest_sha256": formal["bundle_manifest_sha256"],
            "verification_result": "verified",
            "signed_asset_id": signed_asset.asset_id,
            "signed_file_sha256": signed_asset.sha256,
            "signer_subject_ref": f"subject:{signer_id}",
            "signed_at": backdated_time,
            "verification_evidence_asset_id": verification.asset_id,
        },
    )
    assert bad_cb.status_code == 202 and bad_cb.json()["status"] == "quarantined"
    assert any(
        row.reason_code == "signed_at_out_of_window"
        for row in world.modules["M07"].repository.snapshot().audit_events
    )
    assert not world.modules["M07"].repository.snapshot().signatures
    assert not world.modules["M08"].repository.snapshot().publications

    # Re-read fresh ETag, open a new signature session, and verify with a non-backdated timestamp.
    refreshed = client.get(f"{API}/report-versions/{formal['id']}", headers=auth("analyst-signer"))
    assert refreshed.status_code == 200 and refreshed.json()["state"] == "ready_to_sign"
    session_2 = client.post(
        f"{API}/report-versions/{formal['id']}/signature",
        headers={
            **auth("analyst-signer"),
            "If-Match": refreshed.headers["etag"],
            "Idempotency-Key": "uc06-d-e01-sign-2",
        },
        json=sign_body,
    )
    assert session_2.status_code == 202, session_2.text
    good_cb = client.post(
        f"{API}/webhooks/analyst-signatures",
        headers={**cb_headers, "Idempotency-Key": "uc06-d-e01-cb-valid"},
        json={
            "event_id": str(uuid4()),
            "signature_request_id": session_2.json()["id"],
            "provider_session_ref": session_2.json()["provider_session_ref"],
            "report_version_id": formal["id"],
            "report_content_sha256": formal["report_content_sha256"],
            "bundle_manifest_sha256": formal["bundle_manifest_sha256"],
            "verification_result": "verified",
            "signed_asset_id": signed_asset.asset_id,
            "signed_file_sha256": signed_asset.sha256,
            "signer_subject_ref": f"subject:{signer_id}",
            "signed_at": iso(utc_now()),
            "verification_evidence_asset_id": verification.asset_id,
        },
    )
    assert good_cb.status_code == 202 and good_cb.json()["status"] == "accepted"
    world.tick()
    assert len(world.modules["M08"].repository.snapshot().publications) == 1
    stored_version = world.modules["M07"].repository.snapshot().versions[world.tenant_id, formal["id"]]
    assert stored_version.signed_at is not None and stored_version.signed_at >= stored_version.frozen_at


@product_gap("G9", "來源被新版取代後工作區未列變更明細或提供同案重綁恢復動作")
def test_uc06_d_n01_gap_g9_superseded_source_lists_changes_and_recovers_on_same_case(platform):
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world, instrument="2330")
    before = workspace(client, path)
    adopted = client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before), json=adopt_body(before))
    assert adopted.status_code == 201, adopted.text
    supersede_candidate_via_webhook(client, world, instrument="2330")

    ws = workspace(client, path).json()
    has_replacement_info = bool(ws.get("source_changes") or ws.get("replacement_candidate_id"))
    require_spec(
        has_replacement_info,
        f"stale workbench keys={sorted(ws.keys())} source_needs_attention={ws['source_needs_attention']} without replacement/diff details",
    )


@product_gap("G10", "研究工作區未顯示本人資格/衝突阻擋，且改派接手後未清除前手確認狀態")
def test_uc06_d_n01_gap_g10_workbench_surfaces_qualification_conflict_and_clears_prior_confirmation_on_takeover(platform):
    client, world = platform
    path, case_id, _cand_id, _ = make_case(client, world, instrument="2330")
    before = workspace(client, path)
    adopted = client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before), json=adopt_body(before))
    assert adopted.status_code == 201, adopted.text
    v1 = adopted.json()["versions"][0]
    approve_both_reviews(client, path, v1, key_prefix="uc06-d-g10")

    # Sub-check 1: reassign to conflicted analyst-signer; workbench should surface qualification/conflict state.
    propose_people_conflict(client, world, persona="analyst-signer", instrument="TWSE:2330")
    case_get = client.get(path, headers=auth("analyst"))
    assert case_get.status_code == 200, case_get.text
    reassigned_signer = client.post(
        f"{path}/assignment",
        headers={
            **auth("research-supervisor"),
            "If-Match": case_get.headers["etag"],
            "Idempotency-Key": "uc06-d-g10-assign-signer",
        },
        json={"assignee_id": str(PERSONAS_BY_KEY["analyst-signer"].id), "reason_code": "conflict_probe"},
    )
    assert reassigned_signer.status_code == 200, reassigned_signer.text
    signer_ws = workspace(client, path, actor="analyst-signer").json()

    # Sub-check 2: reassign to analyst-2; prior confirmation should not immediately unlock publication scope.
    case_get2 = client.get(path, headers=auth("analyst-signer"))
    assert case_get2.status_code == 200, case_get2.text
    reassigned_2 = client.post(
        f"{path}/assignment",
        headers={
            **auth("research-supervisor"),
            "If-Match": case_get2.headers["etag"],
            "Idempotency-Key": "uc06-d-g10-assign-2",
        },
        json={"assignee_id": str(PERSONAS_BY_KEY["analyst-2"].id), "reason_code": "takeover_probe"},
    )
    assert reassigned_2.status_code == 200, reassigned_2.text
    ws_2 = workspace(client, path, actor="analyst-2").json()

    conflict_surfaced = bool(
        signer_ws.get("source_needs_attention") is True or signer_ws.get("qualification_status") == "invalid"
    )
    takeover_requires_reconfirm = ws_2.get("allowed_publication_scope") is False
    require_spec(
        conflict_surfaced and takeover_requires_reconfirm,
        (
            f"conflict_surfaced={conflict_surfaced} "
            f"(signer source_needs_attention={signer_ws.get('source_needs_attention')}, "
            f"qualification_status={signer_ws.get('qualification_status')}) "
            f"takeover_allowed_publication_scope={ws_2.get('allowed_publication_scope')}"
        ),
    )


@product_gap("G11", "指派研究案未檢查分析師利益衝突或資格，且缺少待合格人員阻塞狀態")
def test_uc06_d_e01_gap_g11_assignment_rejects_conflicted_staff_and_exposes_pending_qualified_state(platform):
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world, instrument="2330")
    propose_people_conflict(client, world, persona="analyst-signer", instrument="TWSE:2330")
    case_get = client.get(path, headers=auth("analyst"))
    assert case_get.status_code == 200, case_get.text

    assigned = client.post(
        f"{path}/assignment",
        headers={
            **auth("research-supervisor"),
            "If-Match": case_get.headers["etag"],
            "Idempotency-Key": "uc06-d-g11-assign",
        },
        json={"assignee_id": str(PERSONAS_BY_KEY["analyst-signer"].id), "reason_code": "test_conflict_guard"},
    )
    require_spec(
        assigned.status_code in (403, 409, 422) or assigned.json().get("state") == "awaiting_qualified_analyst",
        f"conflicted analyst assignment accepted: status={assigned.status_code} state={assigned.json().get('state')}",
    )


# ---------------------------------------------------------------------------
# UC-06-B: 下載、外部工具編修、上傳及差異確認（補缺項與缺口）
# ---------------------------------------------------------------------------


def test_uc06_b_e01_control_char_and_oversized_upload_blocked_then_recovered(platform):
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world)
    initial = workspace(client, path)
    first = upload(client, path, initial, "原稿\n配置 5%\n風險中性。", key="uc06-b-e01-v1")
    assert first.status_code == 201, first.text
    v1 = first.json()["versions"][0]
    before_versions = dict(world.modules["M07"].repository.snapshot().versions)
    before_audits = audit_tuples(world, "M07")

    # Control character in upload body is rejected.
    ctrl = upload(client, path, first, "修訂\x00內文", base=v1["id"], key="uc06-b-e01-ctrl")
    assert ctrl.status_code == 422 and ctrl.json()["code"] == "RESEARCH_FILE_INVALID"

    # Payload exceeding 64 KiB is rejected.
    oversized = upload(client, path, first, "a" * 65_537, base=v1["id"], key="uc06-b-e01-big")
    assert oversized.status_code == 422
    assert oversized.json()["code"] in {"RESEARCH_INPUT_INVALID", "RESEARCH_FILE_INVALID"}

    # No new version or succeeded mutation audit was recorded, and v1 stays readable & downloadable.
    assert world.modules["M07"].repository.snapshot().versions == before_versions
    assert audit_tuples(world, "M07") == before_audits
    dl_v1 = client.get(f"{path}/research-artifacts/{v1['artifact']['id']}", headers=auth("analyst"))
    assert dl_v1.status_code == 200
    assert hashlib.sha256(dl_v1.content).hexdigest() == v1["report_content_sha256"]

    # Clean recovery creates v2 with diff, audit entry, and idempotent replay.
    clean_key = "uc06-b-e01-clean"
    clean = upload(client, path, first, "修訂稿\n配置 7%\n風險中性，補齊來源。", base=v1["id"], key=clean_key)
    assert clean.status_code == 201, clean.text
    v2 = clean.json()["versions"][0]
    assert v2["version_number"] == 2 and v2["reviews"] == []
    assert clean.json()["comparison"]["before_sha256"] == v1["report_content_sha256"]
    assert clean.json()["comparison"]["after_sha256"] == v2["report_content_sha256"]
    assert ("m07.create_report_version", v2["id"], 1, "succeeded") in audit_tuples(world, "M07")

    replay = upload(client, path, first, "修訂稿\n配置 7%\n風險中性，補齊來源。", base=v1["id"], key=clean_key)
    assert replay.status_code == 201 and replay.headers["idempotency-replayed"] == "true"
    assert len(world.modules["M07"].repository.snapshot().versions) == 2


def test_uc06_b_e02_stale_base_conflict_compare_then_merge_creates_fresh_unreviewed_version(platform):
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world)
    initial = workspace(client, path)
    first = upload(client, path, initial, "原稿\n配置 5%\n", key="uc06-b-e02-v1")
    assert first.status_code == 201, first.text
    v1 = first.json()["versions"][0]

    dl_v1 = client.get(f"{path}/research-artifacts/{v1['artifact']['id']}", headers=auth("analyst"))
    assert dl_v1.status_code == 200

    # Concurrent update creates v2 and gets a professional approval.
    second = upload(client, path, first, "他人更新稿\n配置 6%\n", base=v1["id"], key="uc06-b-e02-v2")
    assert second.status_code == 201, second.text
    v2 = second.json()["versions"][0]
    pro_v2 = review(client, path, v2, "approve", key="uc06-b-e02-v2-pro")
    assert pro_v2.status_code == 201, pro_v2.text
    v2_reviewed = pro_v2.json()["versions"][0]

    # Stale uploads cannot overwrite v2 or carry over its review.
    stale_etag = upload(client, path, first, "過時基底稿（舊 ETag）", base=v1["id"], key="uc06-b-e02-stale1")
    assert stale_etag.status_code == 412 and stale_etag.json()["code"] == "RESEARCH_VERSION_STALE"
    stale_base = upload(client, path, pro_v2, "過時基底稿（新 ETag）", base=v1["id"], key="uc06-b-e02-stale2")
    assert stale_base.status_code == 409 and stale_base.json()["code"] == "RESEARCH_BASE_MISMATCH"
    assert len(world.modules["M07"].repository.snapshot().versions) == 2

    # Compare v1 against latest v2 before uploading merged v3.
    compared = workspace(client, path, version_id=v2_reviewed["id"], compare_from_asset_id=v1["artifact"]["id"])
    assert compared.status_code == 200, compared.text
    assert compared.json()["comparison"]["before_sha256"] == v1["report_content_sha256"]
    assert compared.json()["comparison"]["after_sha256"] == v2_reviewed["report_content_sha256"]

    merged = upload(client, path, pro_v2, "合併新版\n配置 6%\n補入原編修風險說明。", base=v2_reviewed["id"], key="uc06-b-e02-v3")
    assert merged.status_code == 201, merged.text
    versions = merged.json()["versions"]
    assert [row["version_number"] for row in versions] == [3, 2, 1]
    assert versions[0]["reviews"] == [] and versions[0]["state"] == "draft"
    assert len(versions[1]["reviews"]) == 1 and versions[1]["id"] == v2_reviewed["id"]
    assert ("m07.create_report_version", versions[0]["id"], 1, "succeeded") in audit_tuples(world, "M07")


@product_gap("G2", "下載原稿未寫入稽核紀錄且工作區未揭露可下載範圍分類")
def test_uc06_b_n01_gap_g2_download_records_audit_and_exposes_downloadable_scope(platform):
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world)
    ws = workspace(client, path).json()
    source_id = ws["source_artifact"]["id"]
    m06_before = len(audit_tuples(world, "M06"))
    m07_before = len(audit_tuples(world, "M07"))

    downloaded = client.get(f"{path}/research-artifacts/{source_id}", headers=auth("analyst"))
    assert downloaded.status_code == 200, downloaded.text

    m06_after = len(audit_tuples(world, "M06"))
    m07_after = len(audit_tuples(world, "M07"))
    scope_exposed = bool(ws.get("downloadable_scope") or ws.get("download_scope"))
    audit_recorded = m06_after > m06_before or m07_after > m07_before
    require_spec(
        audit_recorded and scope_exposed,
        (
            f"download audit_recorded={audit_recorded} "
            f"(m06 {m06_before}->{m06_after}, m07 {m07_before}->{m07_after}) "
            f"scope_exposed={scope_exposed} keys={sorted(ws.keys())}"
        ),
    )


# Fixed in UX5-RESEARCH-DEV-18 (G3): comparison now surfaces channel_texts changes.
def test_uc06_b_n01_gap_g3_comparison_surfaces_signal_and_direction_risk_changes(platform):
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world)
    content = "研究內文固定不變。\n維持基本假設。\n"
    first = upload(client, path, workspace(client, path), content, key="uc06-b-g3-v1")
    assert first.status_code == 201, first.text
    v1 = first.json()["versions"][0]

    changed_signal = client.post(
        f"{path}/research-versions",
        headers={
            **auth("analyst"),
            "If-Match": first.headers["etag"],
            "Idempotency-Key": "uc06-b-g3-v2",
        },
        json={
            "filename": "signal-only.md",
            "content": content,
            "base_version_id": v1["id"],
            "change_summary": "調整對客方向與風險描述",
            "signal_text": "由增持調整為減持：下修目標價與毛利率風險",
        },
    )
    assert changed_signal.status_code == 201, changed_signal.text
    comparison = changed_signal.json()["comparison"]
    has_signal_diff = bool(
        comparison["change_count"] > 0 or comparison.get("signal_changed") or comparison.get("signal_diff")
    )
    require_spec(
        has_signal_diff,
        f"signal-only revision comparison={comparison}",
    )


@product_gap("G4", "共用研究庫上傳未偵測或攔截未去識別之客戶個資")
def test_uc06_b_e01_gap_g4_shared_upload_blocks_unredacted_customer_pii(platform):
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world)
    pii_draft = "合成研究稿件含未去識別個資：客戶身分證 A123456789，手機 0912-345-678，信箱 member@synthetic.invalid。"
    uploaded = upload(client, path, workspace(client, path), pii_draft, key="uc06-b-g4-pii")
    require_spec(
        uploaded.status_code == 422,
        f"shared upload with synthetic PII accepted: status={uploaded.status_code}",
    )
