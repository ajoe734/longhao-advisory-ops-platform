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
    case = client.get(path, headers=auth("analyst")).json()
    v1_after = ws["versions"][0]
    require_spec(
        v1_after["state"] == "rejected"
        and case["state"] == "rejected"
        and ws["allowed_upload"] is False
        and ws["allowed_reviews"] == [],
        (
            f"version.state={v1_after['state']} case.state={case['state']} "
            f"allowed_upload={ws['allowed_upload']} allowed_reviews={ws['allowed_reviews']}"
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
