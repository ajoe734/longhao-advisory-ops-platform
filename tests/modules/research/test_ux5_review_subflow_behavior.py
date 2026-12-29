"""UC-06-A to UC-06-D behavior verification and gap reproduction through mounted HTTP routes.

All business mutations go through the mounted FastAPI application routers (and ``world.tick()``
for event relay). Repository snapshots are read-only for assertions. Identities, decision/source
feeds, credentials and signature providers use the existing synthetic environment.

UX5-RESEARCH-DEV-17 recorded the ``gap_g1`` to ``gap_g11`` cases as open product gaps. UX5-RESEARCH closed
them, so each now states the required behavior as an ordinary test under its original number.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from datetime import timedelta
from uuid import uuid4

from modules.research.artifacts import PrivacyRules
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


def rows(value: dict, name: str) -> list[dict]:
    """Issues without their history, for comparing what is open."""
    return [{key: row[key] for key in ("id", "raised_as", "category", "description", "state")} for row in value[name]]


def answers(value: dict, text: str = "已於本版補入並註明來源") -> list[dict]:
    return [{"issue_id": row["id"], "response": text} for row in value["open_issues"]]


def revise(client, path, snapshot, content, *, base, key, responses=None, actor="analyst"):
    """The same upload the page sends, with an answer to each open issue."""
    return client.post(f"{path}/research-versions", headers={
        **auth(actor), "If-Match": snapshot.headers["etag"], "Idempotency-Key": key,
    }, json={
        "filename": "研究修訂.md", "content": content, "change_summary": "補入估值假設與風險來源",
        "signal_text": "合成草案：待覆核後再確認適用範圍", "base_version_id": base,
        "issue_responses": answers(snapshot.json()) if responses is None else responses,
    })


def judge(client, path, version, disposition, *, key, resolved=None, issues=None, actor="analyst-reviewer", kind="professional"):
    ready = disposition == "approve"
    body = {
        "disposition": disposition, "review_type": kind, "note": "合成覆核：已逐項核對文件及研究依據",
        "checklist": {"source_confirmed": ready, "figures_confirmed": ready, "risks_confirmed": ready},
    }
    if resolved is not None:
        body["resolved_issue_ids"] = resolved
    if issues is not None:
        body["issues"] = issues
    return client.post(f"{path}/research-versions/{version['id']}/review", json=body, headers={
        **auth(actor), "Idempotency-Key": key, "If-Match": f'"{version["version"]}"',
    })


def step(client, path, name, body, *, key=None, actor="analyst", snapshot=None):
    snapshot = snapshot or workspace(client, path, actor=actor)
    return client.post(f"{path}/{name}", json=body, headers={
        **auth(actor), "If-Match": snapshot.headers.get("etag", '"1"'), "Idempotency-Key": key or f"{name}-{uuid4()}",
    })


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
    """Each discipline confirms the version and that the issues it raised are resolved."""
    def own(actor, kind):
        return [row["id"] for row in workspace(client, path, actor=actor).json()["open_issues"] if row["raised_as"] == kind]

    pro = judge(client, path, version, "approve", key=f"{key_prefix}-pro", resolved=own("analyst-reviewer", "professional"))
    assert pro.status_code == 201, pro.text
    comp = judge(
        client,
        path,
        pro.json()["versions"][0],
        "approve",
        actor="compliance-reviewer",
        kind="compliance",
        key=f"{key_prefix}-comp",
        resolved=own("compliance-reviewer", "compliance"),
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

    supplemented = revise(
        client, path, after_return_ws, "補充研究稿：已補齊毛利率敏感度來源與風險假設。", base=v1_after["id"], key="uc06-c-n01-v2",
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

    # The issue is still open, so this version cannot be confirmed as resolved.
    issue, = unrelated.json()["open_issues"]
    assert issue["state"] == "open" and issue["version_number"] == 1
    refused = judge(client, path, v2, "approve", key="uc06-c-e01-refused", resolved=[])
    assert refused.status_code == 422 and refused.json()["code"] == "RESEARCH_ISSUES_OPEN"
    unanswered = judge(client, path, v2, "approve", key="uc06-c-e01-unanswered", resolved=[issue["id"]])
    assert unanswered.status_code == 422 and unanswered.json()["code"] == "RESEARCH_ISSUE_UNANSWERED"

    # Reviewer returns the same issue again; no parallel report, case or issue is created and scope/freeze remain blocked.
    returned_v2 = judge(client, path, v2, "return", key="uc06-c-e01-r2", issues=[{
        "issue_id": issue["id"], "category": "source", "description": "補回內容與現金流依據無關", "responsible_role": "research_ops"}])
    assert returned_v2.status_code == 201, returned_v2.text
    v2_state = returned_v2.json()["versions"][0]
    assert v2_state["state"] == "changes_requested"
    assert len(world.modules["M07"].repository.snapshot().reports) == 1
    same, = returned_v2.json()["open_issues"]
    assert same["responsible_role"] == "research_ops"
    assert workspace(client, path).json()["open_issues"] == [same]
    request = returned_v2.request
    replay = client.post(request.url, headers=request.headers, content=request.content)
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json()["open_issues"] == [same]
    assert same["id"] == issue["id"] and [row["kind"] for row in same["rounds"]] == ["raised", "returned"]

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
    fixed = revise(client, path, returned_v2, "第三版研究：已補入自由現金流依據與來源。", base=v2_state["id"], key="uc06-c-e01-v3")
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
    closed, = analyst_ws["resolved_issues"]
    assert analyst_ws["open_issues"] == [] and closed["id"] == issue["id"]
    assert [(row["kind"], row["version_number"]) for row in closed["rounds"]] == [
        ("raised", 1), ("returned", 2), ("answered", 3), ("resolved", 3)]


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

    # The refused version takes no further review through the page or through M07 itself.
    comp = judge(client, path, v1_rejected, "approve", actor="compliance-reviewer", kind="compliance", key="uc06-c-e02-comp")
    assert comp.status_code == 409 and comp.json()["code"] == "RESEARCH_REVIEW_UNAVAILABLE"
    direct = client.post(f"{API}/report-versions/{v1['id']}/reviews", headers={
        **auth("compliance-reviewer"), "If-Match": f'"{v1_rejected["version"]}"', "Idempotency-Key": "uc06-c-e02-direct",
    }, json={
        "review_type": "compliance", "decision": "approve", "reason_code": "bypass", "review_policy_version": "m07-review-policy-v1",
        "report_content_sha256": v1["report_content_sha256"], "bundle_manifest_sha256": v1["bundle_manifest_sha256"],
        "checklist_result_asset_id": stored_review.checklist_result_asset_id,
    })
    assert direct.status_code == 409 and direct.json()["code"] == "research_version_rejected"
    v1_after_comp = v1_rejected

    scope_blocked = client.post(
        f"{path}/research-versions/{v1_after_comp['id']}/publication-scope",
        headers={
            **auth("analyst"),
            "If-Match": rejected.headers["etag"],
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


def test_uc06_c_n01_gap_g5_return_requires_structured_issues_and_owner(platform):
    client, world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"
    v1 = upload(client, path, workspace(client, path), "研究稿待退修。", instrument=instrument).json()["versions"][0]

    asked = [
        {"category": "assumption", "description": "缺少毛利率假設", "responsible_role": "research_ops"},
        {"category": "conclusion", "description": "結論未說明下檔情境", "responsible_role": "analyst"},
    ]
    structured = judge(client, path, v1, "request_evidence", key="uc06-c-g5-structured", issues=asked)
    assert structured.status_code == 201, structured.text
    found = structured.json()["open_issues"]
    assert [{key: row[key] for key in asked[0]} for row in found] == asked
    assert {row["raised_as"] for row in found} == {"professional"} and {row["version_number"] for row in found} == {1}
    assert structured.json()["stage"] == "source_insufficient"

    # The same command again adds nothing. An issue without a description is refused.
    replay = judge(client, path, v1, "request_evidence", key="uc06-c-g5-structured", issues=asked)
    assert replay.headers["idempotency-replayed"] == "true" and replay.json() == structured.json()
    current = structured.json()["versions"][0]
    vague = judge(client, path, current, "return", key="uc06-c-g5-vague", issues=[{**asked[0], "description": " "}])
    assert vague.status_code == 422 and len(workspace(client, path).json()["open_issues"]) == 2

    # The analyst answers one of them with a source and no new file. Only the raising side can close it.
    answered = step(client, path, "issue-responses", {"responses": [
        {"issue_id": found[0]["id"], "response": "已補回公司年報第 12 頁"}]})
    assert answered.status_code == 201, answered.text
    assert [row["state"] for row in answered.json()["open_issues"]] == ["answered", "open"]
    body = {"issue_ids": [found[0]["id"]], "note": "已核對年報出處"}
    for actor in ("analyst", "compliance-reviewer"):
        refused = step(client, path, "issue-resolutions", body, actor=actor)
        assert refused.status_code == 409, refused.text
    assert step(client, path, "issue-resolutions", body, actor="analyst-2").status_code == 404
    early = step(client, path, "issue-resolutions", {"issue_ids": [found[1]["id"]], "note": "尚無回覆"}, actor="analyst-reviewer")
    assert early.status_code == 422 and early.json()["code"] == "RESEARCH_ISSUE_UNANSWERED"
    closed = step(client, path, "issue-resolutions", body, actor="analyst-reviewer")
    assert closed.status_code == 201, closed.text
    assert [row["id"] for row in closed.json()["resolved_issues"]] == [found[0]["id"]]
    assert [row["id"] for row in closed.json()["open_issues"]] == [found[1]["id"]]
    # The same problem may return later in the same words. It is a new command, not a replay.
    for number in range(2):
        repeated = step(client, path, "return-to-source", {"issues": [
            {"category": "source", "description": "來源時點不明", "responsible_role": "analyst"}]}, key=f"uc06-c-g5-again-{number}")
        assert repeated.status_code == 201, repeated.text
    steps = [row.reason_code for row in world.modules["M06"].repository.snapshot().audit_events
             if row.action == "m06.record_research_step" and row.result == "succeeded"]
    assert steps == ["responded", "issues_resolved", "returned", "returned"]


def test_uc06_c_e02_the_assigned_analyst_can_end_the_research_and_nothing_goes_on(platform):
    """The assigned analyst ends both the research and its handed-off decision through the single decline path."""
    client, world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"
    v1 = upload(client, path, workspace(client, path), "分析師不採用的研究稿。", instrument=instrument).json()["versions"][0]
    approve_both_reviews(client, path, v1, key_prefix="uc06-c-analyst")
    ended = step(client, path, "not-adopt", {"reason": "不值得再補"}, key="uc06-c-analyst-not-adopt")
    assert ended.status_code == 201, ended.text
    assert ended.json()["stage"] == "closed" and ended.json()["closure"]["decision_state"] == "stopped"
    assert [row["id"] for row in ended.json()["versions"]] == [v1["id"]]

    closed = client.get(f"{API}/decision-cases/{decision['id']}", headers=auth("research-supervisor")).json()
    assert (closed["state"], closed["next_step"], closed["allowed_actions"]) == ("declined", "closed", [])
    declines = [row for row in closed["timeline"] if row["action"] == "decline"]
    assert len(declines) == 1
    assert (declines[0]["actor_role"], declines[0]["next_role"], declines[0]["reason"]) == ("analyst", None, "不值得再補")

    # Replaying the same command returns the exact same result without bumping versions or duplicating timeline entries.
    replayed = step(client, path, "not-adopt", {"reason": "不值得再補"}, key="uc06-c-analyst-not-adopt")
    assert replayed.status_code == 201 and replayed.headers["idempotency-replayed"] == "true"
    assert replayed.json() == ended.json()
    after_replay = client.get(f"{API}/decision-cases/{decision['id']}", headers=auth("research-supervisor")).json()
    assert after_replay["version"] == closed["version"]
    assert sum(1 for row in after_replay["timeline"] if row["action"] == "decline") == 1

    # Once closed, the candidate cannot be scoped, frozen, signed or published, while history and audits remain intact.
    scoped = client.post(f"{path}/research-versions/{v1['id']}/publication-scope", headers={
        **auth("analyst"), "If-Match": ended.headers["etag"], "Idempotency-Key": "uc06-c-analyst-scope"}, json=scope_payload("不應建立"))
    assert scoped.status_code == 409
    ver = client.get(f"{API}/report-versions/{v1['id']}", headers=auth("analyst"))
    frozen = client.post(f"{API}/report-versions/{v1['id']}/freeze", headers={
        **auth("analyst"), "If-Match": ver.headers["etag"], "Idempotency-Key": "uc06-c-analyst-freeze"}, json={
            "report_content_sha256": v1["report_content_sha256"],
            "bundle_manifest_sha256": v1["bundle_manifest_sha256"],
            "required_review_ids": [row["id"] for row in v1["reviews"] if row["decision"] == "approve"],
            "canonicalization": "RFC8785",
        })
    assert frozen.status_code in {409, 422}
    assert not world.modules["M08"].repository.snapshot().publications
    assert any(row["action"] == "decline" for row in world.service("M05", "delivery_decisions").repository.snapshot().audit_events)


def test_uc06_c_step5_direct_http_decline_on_handed_off_decision(platform):
    """Direct POST /decision-cases/{id}/actions decline enforces role, ownership, CAS and idempotency."""
    from modules.pantheon_intake.domain import canonical_hash, wire_time

    client, world = platform
    inbox = client.app.state.runtime.decision_inbox
    seed_case = next(row for row in inbox.repository.read(lambda store: list(store.cases.values())) if row.source.kind == "model")

    def ingest_model_case(minutes_ago: int) -> str:
        event = {
            **{name: value for name, value in seed_case.event.items() if name != "payload_sha256"},
            "event_id": str(uuid4()),
            "rationale": "UC-06-C 步驟 5 決策停止測試（合成）。",
            "decided_at": wire_time(utc_now() - timedelta(minutes=minutes_ago)),
            "executed_at": None,
        }
        event["payload_sha256"] = canonical_hash(event)
        inbox.ingest(world.tenant_id, seed_case.source.integration_actor_id, event, f"uc06c-{event['event_id']}", str(uuid4()))
        listed = client.get(f"{API}/decision-cases", headers=auth("analyst")).json()["items"]
        return next(row["id"] for row in listed if row["event_id"] == event["event_id"])

    # 1) Unclaimed decision cannot be declined.
    unclaimed_id = ingest_model_case(40)
    unclaimed = client.get(f"{API}/decision-cases/{unclaimed_id}", headers=auth("analyst"))
    assert "decline" not in unclaimed.json()["allowed_actions"]
    r_unclaimed = client.post(f"{API}/decision-cases/{unclaimed_id}/actions", json={"action": "decline", "reason": "未接手"},
                              headers={**auth("analyst"), "If-Match": unclaimed.headers["etag"], "Idempotency-Key": "uc06-d-unclaimed"})
    assert (r_unclaimed.status_code, r_unclaimed.json()["code"]) == (409, "DECISION_ACTION_UNAVAILABLE")

    # 2) Handed-off but unassigned decision cannot be declined by an analyst.
    taken_id = ingest_model_case(35)
    taken = client.get(f"{API}/decision-cases/{taken_id}", headers=auth("analyst"))
    opened = client.post(f"{API}/decision-cases/{taken_id}/actions", json={"action": "take", "reason": "接手"},
                         headers={**auth("analyst"), "If-Match": taken.headers["etag"], "Idempotency-Key": "uc06-d-take-unassigned"})
    handed = client.post(f"{API}/decision-cases/{taken_id}/actions", json={"action": "supplement", "reason": "送研究"},
                         headers={**auth("analyst"), "If-Match": opened.headers["etag"], "Idempotency-Key": "uc06-d-hand-unassigned"})
    assert handed.status_code == 200 and handed.json()["assigned_analyst_id"] is None
    assert "decline" not in handed.json()["allowed_actions"]
    r_unassigned = client.post(f"{API}/decision-cases/{taken_id}/actions", json={"action": "decline", "reason": "尚未派案"},
                               headers={**auth("analyst"), "If-Match": handed.headers["etag"], "Idempotency-Key": "uc06-d-unassigned"})
    assert (r_unassigned.status_code, r_unassigned.json()["code"]) == (409, "DECISION_ACTION_UNAVAILABLE")

    # 3) Supervisor hands off and assigns analyst (owner_actor_id != assigned_analyst_id): assigned analyst can decline,
    #    non-owner analyst and sales are rejected, stale If-Match returns 412, same key replays identically.
    sup_id = ingest_model_case(30)
    sup_case = client.get(f"{API}/decision-cases/{sup_id}", headers=auth("research-supervisor"))
    sup_open = client.post(f"{API}/decision-cases/{sup_id}/actions", json={"action": "take", "reason": "主管接手"},
                           headers={**auth("research-supervisor"), "If-Match": sup_case.headers["etag"], "Idempotency-Key": "uc06-d-sup-take"})
    sup_hand = client.post(f"{API}/decision-cases/{sup_id}/actions", json={"action": "supplement", "reason": "送研究"},
                           headers={**auth("research-supervisor"), "If-Match": sup_open.headers["etag"], "Idempotency-Key": "uc06-d-sup-hand"})
    sup_assign = client.post(
        f"{API}/decision-cases/{sup_id}/actions",
        json={"action": "assign_research", "reason": "派案分析師", "analyst_id": str(PERSONAS_BY_KEY["analyst"].id)},
        headers={**auth("research-supervisor"), "If-Match": sup_hand.headers["etag"], "Idempotency-Key": "uc06-d-sup-assign"},
    )
    assert sup_assign.status_code == 200, sup_assign.text
    decision = sup_assign.json()
    case_path = f"{API}/decision-cases/{decision['id']}"
    review_path = f"{API}/review-cases/{decision['review_case_id']}"
    v1 = upload(client, review_path, workspace(client, review_path), "待決策停止的研究稿。",
                instrument=decision["event"]["instrument"]["instrument_code"]).json()["versions"][0]
    current = client.get(case_path, headers=auth("analyst"))
    assert current.json()["state"] == "handed_off"
    assert current.json()["owner_actor_id"] != current.json()["assigned_analyst_id"]
    assert current.json()["allowed_actions"] == ["decline"]
    etag = current.headers["etag"]

    r_other = client.post(f"{case_path}/actions", json={"action": "decline", "reason": "越權"},
                          headers={**auth("analyst-2"), "If-Match": etag, "Idempotency-Key": "uc06-d-other-01"})
    assert (r_other.status_code, r_other.json()["code"]) == (403, "DECISION_CASE_OWNER_REQUIRED")
    r_sales = client.post(f"{case_path}/actions", json={"action": "decline", "reason": "業務越權"},
                          headers={**auth("sales"), "If-Match": etag, "Idempotency-Key": "uc06-d-sales-01"})
    assert (r_sales.status_code, r_sales.json()["code"]) == (403, "DECISION_ACCESS_DENIED")
    stale_etag = f'"{max(1, current.json()["version"] - 1)}"'
    assert stale_etag != etag
    r_stale = client.post(f"{case_path}/actions", json={"action": "decline", "reason": "舊版本"},
                          headers={**auth("analyst"), "If-Match": stale_etag, "Idempotency-Key": "uc06-d-stale-01"})
    assert (r_stale.status_code, r_stale.json()["code"]) == (412, "DECISION_VERSION_STALE")

    closed = client.post(f"{case_path}/actions", json={"action": "decline", "reason": "研究不採用，直接結案"},
                         headers={**auth("analyst"), "If-Match": etag, "Idempotency-Key": "uc06-d-ok-01"})
    assert closed.status_code == 200, closed.text
    detail = closed.json()
    assert (detail["state"], detail["next_step"], detail["allowed_actions"]) == ("declined", "closed", [])

    replay = client.post(f"{case_path}/actions", json={"action": "decline", "reason": "研究不採用，直接結案"},
                         headers={**auth("analyst"), "If-Match": etag, "Idempotency-Key": "uc06-d-ok-01"})
    assert replay.status_code == 200 and replay.headers["idempotency-replayed"] == "true"
    assert replay.json() == detail

    # Research candidate stays readable as history with its original draft, but cannot proceed to scope/sign/publish.
    ws_after = workspace(client, review_path).json()
    assert ws_after["stage"] == "closed" and ws_after["closure"]["decision_state"] == "stopped"
    assert [row["id"] for row in ws_after["versions"]] == [v1["id"]]
    assert not world.modules["M08"].repository.snapshot().publications


def test_uc06_recovered_signing_package_exposes_review_ids_for_freeze(platform):
    """UC-06.recovered: signing-package exposes review ids so ReportVersionsScreen.freeze never sends []."""
    client, _world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"
    v1 = upload(client, path, workspace(client, path), "待雙覆核的初版草稿。", instrument=instrument).json()["versions"][0]
    approve_both_reviews(client, path, v1, key_prefix="uc06-rec-v1")
    scoped = client.post(
        f"{path}/research-versions/{v1['id']}/publication-scope",
        headers={**auth("analyst"), "If-Match": workspace(client, path).headers["etag"], "Idempotency-Key": "uc06-rec-scope"},
        json=scope_payload("UC-06.recovered 正式簽章包"),
    )
    assert scoped.status_code == 201, scoped.text
    v2 = next(row for row in scoped.json()["versions"] if row["version_number"] == 2)
    version_path = f"{API}/report-versions/{v2['id']}"
    before = client.get(version_path, headers=auth("analyst"))
    assert before.status_code == 200
    pending = client.get(version_path + "/signing-package", headers=auth("analyst"))
    assert pending.status_code == 200
    assert set(pending.json()["missing_reviews"]) == {"professional", "compliance"}
    approve_both_reviews(client, path, v2, key_prefix="uc06-rec-v2")

    ver = client.get(f"{API}/report-versions/{v2['id']}", headers=auth("analyst"))
    assert ver.status_code == 200 and ver.json()["required_review_ids"] == []
    pkg = client.get(f"{API}/report-versions/{v2['id']}/signing-package", headers=auth("analyst"))
    assert pkg.status_code == 200, pkg.text
    assert pkg.json()["report_version_id"] == v2["id"]
    assert pkg.json()["version"] == ver.json()["version"]
    assert pkg.json()["missing_reviews"] == []
    previous = client.get(f"{API}/report-versions/{v1['id']}/signing-package", headers=auth("analyst"))
    assert previous.status_code == 200, previous.text
    old_ids = [row["id"] for row in previous.json()["reviews"]]
    assert len(old_ids) == 2
    latest = {row["review_type"]: row for row in pkg.json()["reviews"]}
    review_ids = [row["id"] for row in latest.values() if row["decision"] == "approve"]
    assert len(review_ids) == 2

    assert set(old_ids).isdisjoint(review_ids)

    assert [row["code"] for row in pkg.json()["blockers"]] == ["not_frozen"]
    etag = ver.headers["etag"]
    for suffix, ids, match, expected in (
        ("empty", [], etag, (422, "validation_failed")),
        ("old", old_ids, etag, (422, "missing_review")),
        ("partial", review_ids[:1], etag, (422, "missing_review")),
        ("overflow", review_ids * 5 + review_ids[:1], etag, (422, "validation_failed")),
        ("duplicate", review_ids * 2, etag, (422, "duplicate_review_id")),
        ("stale", review_ids, before.headers["etag"], (412, "stale_version")),
    ):
        refused = client.post(
            f"{API}/report-versions/{v2['id']}/freeze",
            headers={**auth("analyst"), "If-Match": match, "Idempotency-Key": f"uc06-rec-{suffix}"},
            json={
                "report_content_sha256": ver.json()["report_content_sha256"],
                "bundle_manifest_sha256": ver.json()["bundle_manifest_sha256"],
                "required_review_ids": ids,
                "canonicalization": "RFC8785",
            },
        )
        assert (refused.status_code, refused.json()["code"]) == expected, suffix
        reread = client.get(version_path, headers=auth("analyst"))
        assert reread.status_code == 200 and reread.headers["etag"] == etag
        assert reread.json()["state"] == "in_review" and reread.json()["required_review_ids"] == []

    frozen = client.post(
        f"{API}/report-versions/{v2['id']}/freeze",
        headers={**auth("analyst"), "If-Match": ver.headers["etag"], "Idempotency-Key": "uc06-rec-freeze"},
        json={
            "report_content_sha256": ver.json()["report_content_sha256"],
            "bundle_manifest_sha256": ver.json()["bundle_manifest_sha256"],
            "required_review_ids": review_ids,
            "canonicalization": "RFC8785",
        },
    )
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["state"] == "ready_to_sign"
    assert set(frozen.json()["required_review_ids"]) == set(review_ids)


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

    # An older client gives no issue list. Its reason becomes the issue, and its plain approval closes nothing.
    issue, = workspace(client, path).json()["open_issues"]
    assert issue["state"] == "open" and issue["version_number"] == 1
    plain = review(client, path, v2_resp.json()["versions"][0], "approve")
    assert plain.status_code == 201
    second = review(client, path, plain.json()["versions"][0], "approve", actor="compliance-reviewer", kind="compliance")
    assert second.status_code == 201
    after = workspace(client, path).json()
    assert rows(after, "open_issues") == rows({"open_issues": [issue]}, "open_issues")
    assert after["review_requirement"]["missing"] == [] and after["allowed_publication_scope"] is False


def test_uc06_c_e02_gap_g7_a_refused_version_ends_and_only_a_new_version_continues(platform):
    client, _world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"

    v1 = upload(client, path, workspace(client, path), "不應採用的研究稿。", instrument=instrument).json()["versions"][0]
    rejected = review(client, path, v1, "reject", ready=False)
    assert rejected.status_code == 201, rejected.text
    for actor in ("analyst-reviewer", "compliance-reviewer"):
        assert workspace(client, path, actor=actor).json()["allowed_reviews"] == []

    # The step table of UC-06-C leaves the end of the case to the analyst, who may revise or not adopt.
    choices = workspace(client, path).json()
    assert choices["allowed_upload"] is True and "not_adopt" in choices["allowed_actions"]
    revised = revise(client, path, rejected, "重寫後的研究稿，已補齊依據。", base=v1["id"], key="uc06-c-g7-v2")
    assert revised.status_code == 201, revised.text
    assert workspace(client, path, actor="analyst-reviewer").json()["allowed_reviews"] == ["professional"]


def test_uc06_c_e02_gap_g8_not_adopt_ends_the_research_and_its_decision(platform):
    client, world = platform
    decision = decision_handoff(client)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"
    v1 = upload(client, path, workspace(client, path), "待判斷是否不採用之研究稿。", instrument=instrument).json()["versions"][0]
    body = {"reason": "決策已失效，不採用此研究"}

    assert step(client, path, "not-adopt", body, actor="analyst-reviewer").status_code == 409
    assert step(client, path, "not-adopt", {"reason": ""}).status_code == 422
    stale = client.post(f"{path}/not-adopt", json=body, headers={**auth("analyst"), "If-Match": '"1"', "Idempotency-Key": "not-adopt-stale"})
    assert stale.status_code == 412
    before = workspace(client, path, actor="research-supervisor")
    ended = step(client, path, "not-adopt", body, key="uc06-c-g8-not-adopt", actor="research-supervisor", snapshot=before)
    assert ended.status_code == 201, ended.text
    value = ended.json()
    assert value["stage"] == "closed" and value["allowed_actions"] == []
    assert value["closure"]["reason"] == body["reason"] and value["closure"]["stopped_version_ids"] == [v1["id"]]
    assert value["closure"]["decision_state"] == "stopped"
    replay = step(client, path, "not-adopt", body, key="uc06-c-g8-not-adopt", actor="research-supervisor", snapshot=before)
    assert replay.headers["idempotency-replayed"] == "true" and replay.json() == value

    # Both cases ended once. Nothing asks for more work and no command brings either back.
    after = client.get(f"{API}/decision-cases/{decision['id']}", headers=auth("research-supervisor")).json()
    assert after["state"] == "declined" and after["next_step"] == "closed"
    assert [row["action"] for row in after["timeline"]].count("decline") == 1
    case = client.get(path, headers=auth("analyst")).json()
    assert case["state"] == "rejected"
    history = workspace(client, path)
    assert history.status_code == 200 and history.json()["closure"] == value["closure"]
    assert history.json()["preview"] and history.json()["source_needs_attention"] is False
    late = revise(client, path, history, "結束後的補稿", base=v1["id"], key="uc06-c-g8-late")
    assert late.status_code == 409 and late.json()["code"] == "RESEARCH_CASE_CLOSED"
    assert review(client, path, v1, "approve").status_code == 409
    assert freeze_version(client, {**v1, "reviews": [{"id": str(uuid4())}]}).status_code == 409
    assert not world.modules["M07"].repository.snapshot().signature_requests
    assert not world.modules["M08"].repository.snapshot().publications


def test_withdrawn_and_expired_decision_sources_close_workbench_and_artifact_reads_while_declined_stays_readable(platform):
    """Withdrawn or expired decision sources must fail closed (404) on workbench and artifact reads."""
    from modules.decision.source_authority import EventKey, SourceCondition

    client, world = platform
    decision = decision_handoff(client)
    path = f"{API}/review-cases/{decision['review_case_id']}"
    v1 = upload(
        client, path, workspace(client, path), "撤回前草稿",
        instrument=decision["event"]["instrument"]["instrument_code"],
    ).json()["versions"][0]
    art = f"{path}/research-artifacts/{v1['artifact']['id']}"
    assert workspace(client, path).status_code == 200
    assert client.get(art, headers=auth("analyst")).status_code == 200
    key = EventKey(
        world.tenant_id, **decision["event"]["portfolio"],
        event_id=decision["event"]["event_id"], event_version=decision["event"]["event_version"],
    )
    authority = world.service("M05", "delivery_decisions").intake.source_authority
    authority.conditions[key] = SourceCondition(key, "withdrawn", 3, utc_now() - timedelta(minutes=1))
    world.tick()
    assert client.get(f"{API}/decision-cases/{decision['id']}", headers=auth("research-supervisor")).json()["state"] == "source_withdrawn"
    assert workspace(client, path).status_code == 404
    assert workspace(client, path, actor="research-supervisor").status_code == 404
    assert client.get(art, headers=auth("analyst")).status_code == 404


def test_expired_decision_source_closes_reads_even_after_analyst_not_adopt(platform):
    """Even when research was marked not adopted (case.status == 'rejected'), source_expired fails closed (404)."""
    from modules.decision.source_authority import EventKey, SourceCondition

    client, world = platform
    decision = decision_handoff(client)
    path = f"{API}/review-cases/{decision['review_case_id']}"
    v1 = upload(
        client, path, workspace(client, path), "過期前草稿",
        instrument=decision["event"]["instrument"]["instrument_code"],
    ).json()["versions"][0]
    art = f"{path}/research-artifacts/{v1['artifact']['id']}"
    # Record an M06-only rejection (without declining M05) to verify that a subsequent
    # source_expired notice still closes workbench and artifact reads (404).
    from modules.agora_review.domain import ActorContext as ReviewActorContext

    case_version = workspace(client, path).json()["case_version"]
    analyst_principal = PERSONAS_BY_KEY["analyst"].principal()
    world.service("M06", "service").record_research_step(
        ReviewActorContext(world.tenant_id, str(analyst_principal.actor_id), analyst_principal.roles, purpose="research_workbench"),
        decision["review_case_id"], "not_adopted", str(uuid4()),
        expected_version=case_version, idempotency_key="uc06-exp-m06-only",
    )
    assert workspace(client, path).status_code == 200
    key = EventKey(
        world.tenant_id, **decision["event"]["portfolio"],
        event_id=decision["event"]["event_id"], event_version=decision["event"]["event_version"],
    )
    authority = world.service("M05", "delivery_decisions").intake.source_authority
    authority.conditions[key] = SourceCondition(key, "expired", 3, utc_now() - timedelta(minutes=1))
    world.tick()
    assert client.get(f"{API}/decision-cases/{decision['id']}", headers=auth("research-supervisor")).json()["state"] == "source_expired"
    assert workspace(client, path).status_code == 404
    assert workspace(client, path, actor="research-supervisor").status_code == 404
    assert client.get(art, headers=auth("analyst")).status_code == 404


def test_declined_decision_remains_readable_as_closed_research_history(platform):
    """Explicitly declined decision remains readable as closed history with artifact download intact."""
    client, _world = platform
    decision = decision_handoff(client)
    path = f"{API}/review-cases/{decision['review_case_id']}"
    v1 = upload(
        client, path, workspace(client, path), "不採用保留歷史草稿",
        instrument=decision["event"]["instrument"]["instrument_code"],
    ).json()["versions"][0]
    art = f"{path}/research-artifacts/{v1['artifact']['id']}"
    record = client.get(f"{API}/decision-cases/{decision['id']}", headers=auth("research-supervisor"))
    declined = client.post(
        f"{API}/decision-cases/{decision['id']}/actions",
        json={"action": "decline", "reason": "決策明確不採用"},
        headers={**auth("research-supervisor"), "If-Match": record.headers["etag"], "Idempotency-Key": "uc06-declined-history"},
    )
    assert declined.status_code == 200, declined.text
    history = workspace(client, path)
    assert history.status_code == 200, history.text
    assert history.json()["stage"] == "closed"
    assert history.json()["closure"]["status"] == "not_adopted"
    assert history.json()["closure"]["decision_state"] == "stopped"
    assert client.get(art, headers=auth("analyst")).status_code == 200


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
    v2_resp = revise(client, path, returned, "補齊新證據之修訂版：支持本次建議方向。", base=v1_ret["id"], key="uc06-a-e01-v2")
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


def test_uc06_a_e01_gap_g1_analyst_returns_an_unadopted_source_and_confirms_again(platform):
    client, world = platform
    path, case_id, candidate_id, _ = make_case(client, world)
    decision_mock(world, case_id, candidate_id)
    before = workspace(client, path)
    assert before.status_code == 200 and before.json()["stage"] == "original_available"

    body = {"issues": [{"category": "source", "description": "缺少營收來源，現有依據不足以支持本次方向", "responsible_role": "research_ops"}]}
    assert step(client, path, "return-to-source", body, actor="analyst-reviewer").status_code == 409
    returned = step(client, path, "return-to-source", body, key="uc06-a-e01-g1", snapshot=before)
    assert returned.status_code == 201, returned.text
    issue, = returned.json()["open_issues"]
    assert returned.json()["stage"] == "source_insufficient" and issue["raised_as"] == "analyst"
    assert client.get(path, headers=auth("analyst")).json()["state"] == "revision_requested"

    # Ticking every box does not replace the missing basis.
    ticked = client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(returned), json=adopt_body(returned))
    assert ticked.status_code == 422 and ticked.json()["code"] == "RESEARCH_ISSUES_OPEN"
    reply = step(client, path, "issue-responses", {"responses": [{"issue_id": issue["id"], "response": "僅調整標題"}]})
    assert reply.status_code == 201
    source = workspace(client, path)
    assert source.json()["report"] is None and "return_to_source" in source.json()["allowed_actions"]
    again = step(client, path, "return-to-source", {"issues": [
        {**body["issues"][0], "issue_id": issue["id"], "description": "補件與營收無關"}]}, snapshot=source)
    assert again.status_code == 201
    same, = again.json()["open_issues"]
    assert same["id"] == issue["id"] and [row["kind"] for row in same["rounds"]] == ["raised", "answered", "returned"]
    blocked = client.post(f"{path}/research-versions/adopt-source",
                          headers={**adopt_headers(again), "Idempotency-Key": "unanswered-return"}, json=adopt_body(again))
    assert blocked.status_code == 422 and blocked.json()["code"] == "RESEARCH_ISSUES_OPEN"
    answered = step(client, path, "issue-responses", {"responses": [{"issue_id": issue["id"], "response": "已補回營收公告"}]})
    assert answered.status_code == 201, answered.text
    old = client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before), json=adopt_body(before))
    assert old.status_code in {409, 412}
    adopted = client.post(f"{path}/research-versions/adopt-source",
                          headers={**adopt_headers(answered), "Idempotency-Key": "uc06-a-e01-g1-adopt"},
                          json={**adopt_body(answered), "resolved_issue_ids": [issue["id"]]})
    assert adopted.status_code == 201, adopted.text
    assert adopted.json()["open_issues"] == [] and adopted.json()["resolved_issues"][0]["id"] == issue["id"]
    assert adopted.json()["preview"] == before.json()["preview"]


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

    # Quarantined backdated callback isolates the version; immediate re-sign is blocked.
    refreshed = client.get(f"{API}/report-versions/{formal['id']}", headers=auth("analyst-signer"))
    assert refreshed.status_code == 200 and refreshed.json()["state"] == "signature_pending"
    blocked_retry = client.post(
        f"{API}/report-versions/{formal['id']}/signature",
        headers={
            **auth("analyst-signer"),
            "If-Match": refreshed.headers["etag"],
            "Idempotency-Key": "uc06-d-e01-sign-blocked-after-quarantine",
        },
        json=sign_body,
    )
    assert blocked_retry.status_code == 409

    # Recover via a fresh reviewed and frozen revision with a valid non-backdated timestamp.
    v3_resp = upload(client, path, workspace(client, path), "隔離查明後重新確認之研究。", base=formal["id"], key="uc06-d-e01-v3")
    assert v3_resp.status_code == 201, v3_resp.text
    v3 = v3_resp.json()["versions"][0]
    rev3 = approve_both_reviews(client, path, v3, key_prefix="uc06-d-e01-v3")
    scoped_2 = client.post(
        f"{path}/research-versions/{v3['id']}/publication-scope",
        headers={
            **auth("analyst"),
            "If-Match": rev3.headers["etag"],
            "Idempotency-Key": "uc06-d-e01-scope-2",
        },
        json=scope_payload(f"【{instrument}】合格簽署隔離後恢復測試訊號。"),
    )
    assert scoped_2.status_code == 201, scoped_2.text
    formal_2 = approve_both_reviews(client, path, scoped_2.json()["versions"][0], key_prefix="uc06-d-e01-formal-2").json()["versions"][0]
    frozen_2 = freeze_version(client, formal_2, key="uc06-d-e01-freeze-2")
    assert frozen_2.status_code == 200, frozen_2.text
    formal_2 = frozen_2.json()
    sign_body_2 = {
        "report_content_sha256": formal_2["report_content_sha256"],
        "bundle_manifest_sha256": formal_2["bundle_manifest_sha256"],
        "credential_id": credential_id,
        "required_review_ids": formal_2["required_review_ids"],
        "signing_intent_confirmed": True,
    }
    session_2 = client.post(
        f"{API}/report-versions/{formal_2['id']}/signature",
        headers={
            **auth("analyst-signer"),
            "If-Match": frozen_2.headers["etag"],
            "Idempotency-Key": "uc06-d-e01-sign-2",
        },
        json=sign_body_2,
    )
    assert session_2.status_code == 202, session_2.text
    good_cb = client.post(
        f"{API}/webhooks/analyst-signatures",
        headers={**cb_headers, "Idempotency-Key": "uc06-d-e01-cb-valid"},
        json={
            "event_id": str(uuid4()),
            "signature_request_id": session_2.json()["id"],
            "provider_session_ref": session_2.json()["provider_session_ref"],
            "report_version_id": formal_2["id"],
            "report_content_sha256": formal_2["report_content_sha256"],
            "bundle_manifest_sha256": formal_2["bundle_manifest_sha256"],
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
    stored_version = world.modules["M07"].repository.snapshot().versions[world.tenant_id, formal_2["id"]]
    assert stored_version.signed_at is not None and stored_version.signed_at >= stored_version.frozen_at


def accept_replacement(client, world, candidate_id: str) -> str:
    """The intake service checks the replacement as it checked the original. M06 then opens its case."""
    candidate = world.modules["M05"].repository.snapshot().candidates[world.tenant_id, candidate_id]
    accepted = client.post(f"{API}/research-candidates/{candidate_id}/validation", headers={
        **auth("research-intake-service"), "If-Match": f'"{candidate.version}"', "Idempotency-Key": f"accept-{candidate_id}",
    }, json={
        "observed_content_sha256": candidate.content_sha256, "evidence_access_confirmed": True,
        "license_scope_confirmed": True, "source_snapshot_asset_id": candidate.snapshot_asset_id,
    })
    assert accepted.status_code == 202, accepted.text
    world.tick()
    return accepted.json()["review_case_id"]


def test_uc06_d_n01_gap_g9_superseded_source_lists_changes_and_the_same_analyst_continues(platform):
    client, world = platform
    path, case_id, cand_id, _ = make_case(client, world, instrument="2330")
    before = workspace(client, path)
    adopted = client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before), json=adopt_body(before))
    assert adopted.status_code == 201, adopted.text
    v1 = adopted.json()["versions"][0]
    returned = judge(client, path, v1, "request_evidence", key="uc06-d-g9-return", issues=[
        {"category": "risk", "description": "缺少匯率風險", "responsible_role": "analyst"}])
    assert returned.status_code == 201, returned.text
    _, replacement = supersede_candidate_via_webhook(client, world, instrument="2330")

    # The change is named at once. The case waits until the new source has passed intake.
    waiting = workspace(client, path)
    assert waiting.json()["stage"] == "source_changed" and waiting.json()["source_changes"]["ready"] is False
    assert {row["field"] for row in waiting.json()["source_changes"]["fields"]} >= {"version", "content"}
    assert "continue_on_source" not in waiting.json()["allowed_actions"]
    early = step(client, path, "source-continuation", {})
    assert early.status_code == 409 and early.json()["code"] == "replacement_not_ready"

    successor = accept_replacement(client, world, replacement)
    changed = workspace(client, path)
    assert changed.json()["source_changes"]["ready"] is True
    lines = changed.json()["source_changes"]["comparison"]["lines"]
    assert any("修正關鍵假設" in (row["after"] or "") and "conclusion" in row["topics"] for row in lines)
    for actor in ("analyst-2", "analyst-reviewer"):
        assert step(client, path, "source-continuation", {}, actor=actor, snapshot=changed).status_code in {403, 404}
    moved = step(client, path, "source-continuation", {}, key="uc06-d-g9-continue", snapshot=changed)
    assert moved.status_code == 201, moved.text
    assert moved.json() == {"review_case_id": successor, "continued_from": case_id}
    assert step(client, path, "source-continuation", {}, key="uc06-d-g9-continue", snapshot=changed).json() == moved.json()

    # The new case starts from the new source. The open issue comes along, the old confirmation does not.
    new_path = f"{API}/review-cases/{successor}"
    current = workspace(client, new_path)
    assert current.status_code == 200, current.text
    assert current.json()["assignee_id"] == str(PERSONAS_BY_KEY["analyst"].id)
    assert current.json()["continued_from"] == {"review_case_id": case_id, "candidate_id": cand_id}
    assert current.json()["report"] is None and "修正關鍵假設" in current.json()["preview"]
    assert rows(current.json(), "open_issues") == rows(returned.json(), "open_issues")
    old = workspace(client, path).json()
    assert old["versions"][0]["id"] == v1["id"] and old["source_changes"]["continue_case_id"] == successor


def test_uc06_d_n01_gap_g10_conflict_blocks_the_analyst_and_a_takeover_confirms_again(platform):
    client, world = platform
    path, case_id, _cand_id, _ = make_case(client, world, instrument="2330")
    before = workspace(client, path)
    adopted = client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before), json=adopt_body(before))
    assert adopted.status_code == 201, adopted.text
    v1 = approve_both_reviews(client, path, adopted.json()["versions"][0], key_prefix="uc06-d-g10").json()["versions"][0]
    assert workspace(client, path).json()["allowed_publication_scope"] is True

    # The assigned analyst declares an interest during the review.
    propose_people_conflict(client, world, persona="analyst", instrument="TWSE:2330")
    blocked = workspace(client, path)
    value = blocked.json()
    assert value["stage"] == "eligibility_blocked" and value["eligibility"]["own_denial"] == "RESEARCH_INSTRUMENT_CONFLICT"
    assert not (value["allowed_upload"] or value["allowed_publication_scope"] or value["allowed_reviews"])
    refused = upload(client, path, blocked, "衝突後續寫", base=v1["id"])
    assert refused.status_code == 409 and refused.json()["code"] == "RESEARCH_ASSIGNEE_BLOCKED"
    # Another reader learns that someone else must take over, not why.
    reviewer = workspace(client, path, actor="analyst-reviewer").json()["eligibility"]
    assert reviewer["assignee_state"] == "blocked" and reviewer["own_denial"] is None and reviewer["available_analysts"] == []

    # The supervisor reads the case here and assigns exactly that version.
    supervisor = workspace(client, path, actor="research-supervisor").json()
    available = {row["actor_id"] for row in supervisor["eligibility"]["available_analysts"]}
    taker = str(PERSONAS_BY_KEY["analyst-2"].id)
    assert taker in available and str(PERSONAS_BY_KEY["analyst"].id) not in available
    moved = client.post(f"{path}/assignment", headers={
        **auth("research-supervisor"), "If-Match": f'"{supervisor["case_version"]}"', "Idempotency-Key": "uc06-d-g10-assign",
    }, json={"assignee_id": taker, "reason_code": "conflict_reassignment"})
    assert moved.status_code == 200, moved.text

    # The case, its versions and both reviews stay. The new analyst answers for them only after confirming.
    taken = workspace(client, path, actor="analyst-2")
    assert taken.json()["review_case_id"] == case_id and len(taken.json()["versions"][0]["reviews"]) == 2
    assert taken.json()["stage"] == "takeover_required" and taken.json()["allowed_publication_scope"] is False
    assert taken.json()["takeover"]["previous_author_id"] == str(PERSONAS_BY_KEY["analyst"].id)
    wrong = step(client, path, "takeover-confirmation", {"report_version_id": str(uuid4()), "note": "已閱"}, actor="analyst-2")
    assert wrong.status_code == 412
    confirmed = step(client, path, "takeover-confirmation", {"report_version_id": v1["id"], "note": "已重新核對來源、數字與風險"},
                     actor="analyst-2")
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["takeover"]["confirmed_at"] and confirmed.json()["allowed_publication_scope"] is True
    assert workspace(client, path, actor="analyst").status_code == 404


def test_uc06_d_e01_gap_g11_a_conflicted_person_is_refused_and_no_one_left_is_shown_as_waiting(platform):
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world, instrument="2330")
    before = workspace(client, path)
    adopted = client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before), json=adopt_body(before))
    assert adopted.status_code == 201, adopted.text

    def assign(actor, key):
        current = workspace(client, path, actor="research-supervisor")
        return current, client.post(f"{path}/assignment", headers={
            **auth("research-supervisor"), "If-Match": f'"{current.json()["case_version"]}"', "Idempotency-Key": key,
        }, json={"assignee_id": str(PERSONAS_BY_KEY[actor].id), "reason_code": "test_conflict_guard"})

    propose_people_conflict(client, world, persona="analyst-signer", instrument="TWSE:2330")
    current, refused = assign("analyst-signer", "uc06-d-g11-assign")
    assert refused.status_code == 409 and refused.json()["code"] == "RESEARCH_INSTRUMENT_CONFLICT"
    assert workspace(client, path, actor="research-supervisor").json() == current.json()

    # Everyone who could write is out. The case waits for a person, and nothing goes to a customer.
    for persona in ("analyst", "analyst-2"):
        propose_people_conflict(client, world, persona=persona, instrument="TWSE:2330")
    waiting = workspace(client, path, actor="research-supervisor").json()
    assert waiting["stage"] == "eligibility_blocked"
    assert waiting["eligibility"]["awaiting_qualified_analyst"] is True and waiting["eligibility"]["available_analysts"] == []
    assert not world.modules["M07"].repository.snapshot().signature_requests
    assert not world.modules["M08"].repository.snapshot().publications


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


def test_uc06_b_n01_gap_g2_download_records_audit_and_exposes_downloadable_scope(platform):
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world)
    ws = workspace(client, path)
    source = ws.json()["source_artifact"]
    scope = ws.json()["download_scope"]
    assert [(row["role"], row["asset_id"], row["downloadable"]) for row in scope] == [
        ("common_research", source["id"], True), ("internal_source", None, False)]
    assert "內部取證" in scope[1]["reason"]

    downloaded = client.get(f"{path}/research-artifacts/{source['id']}", headers=auth("analyst"))
    assert downloaded.status_code == 200, downloaded.text
    record, = [row for row in world.modules["M06"].repository.snapshot().audit_events
               if row.action == "m06.download_research_artifact"]
    assert (record.aggregate_id, record.actor_id) == (source["id"], str(PERSONAS_BY_KEY["analyst"].id))
    # A download leaves the version and the page as they were, and a refused one is not a download.
    assert workspace(client, path).headers["etag"] == ws.headers["etag"]
    assert client.get(f"{path}/research-artifacts/{uuid4()}", headers=auth("analyst")).status_code == 404
    assert len([row for row in world.modules["M06"].repository.snapshot().audit_events
                if row.action == "m06.download_research_artifact"]) == 1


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
    row, = comparison["lines"]
    assert comparison["change_count"] == 1 and row["part"] == "signal"
    assert v1["channel_texts"][0]["body"] in row["before"] and "減持" in row["after"]
    assert set(row["topics"]) >= {"direction", "risk", "conclusion"}

    figures = client.post(f"{path}/research-versions", headers={
        **auth("analyst"), "If-Match": changed_signal.headers["etag"], "Idempotency-Key": "uc06-b-g3-v3",
    }, json={
        "filename": "figures.md", "content": "研究內文固定不變。\n目標價 120 元，下檔風險 8%。\n",
        "base_version_id": changed_signal.json()["versions"][0]["id"], "change_summary": "補入目標價與下檔風險",
        "signal_text": "由增持調整為減持：下修目標價與毛利率風險",
    })
    assert figures.status_code == 201, figures.text
    row, = figures.json()["comparison"]["lines"]
    assert row["part"] == "report" and row["changed_numbers"] is True
    assert set(row["topics"]) == {"figure", "risk", "conclusion"}


def test_uc06_b_e01_gap_g4_shared_upload_blocks_unredacted_customer_pii(platform):
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world)
    secret = ("A123456789", "0912-345-678", "member@synthetic.invalid")
    initial = workspace(client, path)
    draft = f"研究正文。\n客戶身分證 {secret[0]}，手機 {secret[1]}，信箱 {secret[2]}。"
    refused = upload(client, path, initial, draft, key="uc06-b-g4-pii")
    assert refused.status_code == 422 and refused.json()["code"] == "RESEARCH_PRIVATE_CONTENT"
    detail = refused.json()["detail"]
    assert "文件第 2 行：身分證或居留證號、手機號碼、電子郵件" in detail and not any(value in detail for value in secret)

    # The wording for customers is held to the same rule. Nothing was kept and the original is untouched.
    body = {"filename": "修訂.md", "content": "研究正文。", "change_summary": "調整", "signal_text": f"請洽 {secret[1]}",
            "title": "合成研究", "instrument": {"market": "TWSE", "instrument_code": "2330", "instrument_type": "equity"}}
    headers = {**auth("analyst"), "If-Match": initial.headers["etag"]}
    message = client.post(f"{path}/research-versions", json=body, headers={**headers, "Idempotency-Key": "uc06-b-g4-signal"})
    assert message.status_code == 422 and "對客訊號第 1 行" in message.json()["detail"]
    assert not world.modules["M07"].repository.snapshot().versions
    assert not any(secret[0] in asset.content for asset in world.assets.values())
    assert workspace(client, path).json()["preview"] == initial.json()["preview"]
    # The page says which rules apply and that nobody has approved them. A host can replace the formats.
    rules = initial.json()["privacy_check"]
    assert rules["policy_status"] == "pending_approval" and rules["kinds"] == ["身分證或居留證號", "手機號碼", "電子郵件", "會員識別碼"]
    workbench = client.app.state.runtime.research_workbench
    workbench.privacy = PrivacyRules("synthetic-format-2", {"合成會員編號": re.compile(r"SYN-M-\d+")})
    assert workspace(client, path).json()["privacy_check"]["kinds"] == ["合成會員編號", "會員識別碼"]
    other = client.post(f"{path}/research-versions", json={**body, "signal_text": "見 SYN-M-1"},
                        headers={**headers, "Idempotency-Key": "uc06-b-g4-replaced"})
    assert other.status_code == 422 and "對客訊號第 1 行：合成會員編號" in other.json()["detail"]
    workbench.privacy = PrivacyRules()
    clean = client.post(f"{path}/research-versions", json={**body, "signal_text": "去識別後的對客訊號"},
                        headers={**headers, "Idempotency-Key": "uc06-b-g4-clean"})
    assert clean.status_code == 201, clean.text


def _ingest_model_decision_case(client, world, minutes_ago: int, rationale: str) -> str:
    from modules.pantheon_intake.domain import canonical_hash, wire_time

    inbox = client.app.state.runtime.decision_inbox
    seed_case = next(row for row in inbox.repository.read(lambda store: list(store.cases.values())) if row.source.kind == "model")
    event = {
        **{name: value for name, value in seed_case.event.items() if name != "payload_sha256"},
        "event_id": str(uuid4()),
        "rationale": rationale,
        "decided_at": wire_time(utc_now() - timedelta(minutes=minutes_ago)),
        "executed_at": None,
    }
    event["payload_sha256"] = canonical_hash(event)
    inbox.ingest(world.tenant_id, seed_case.source.integration_actor_id, event, f"uc06d-{event['event_id']}", str(uuid4()))
    listed = client.get(f"{API}/decision-cases", headers=auth("analyst")).json()["items"]
    return next(row["id"] for row in listed if row["event_id"] == event["event_id"])


def _supervisor_handoff_and_assign(client, case_id: str, analyst_key: str, *, key_prefix: str) -> dict:
    rec = client.get(f"{API}/decision-cases/{case_id}", headers=auth("research-supervisor"))
    opened = client.post(f"{API}/decision-cases/{case_id}/actions", json={"action": "take", "reason": "主管接手"},
                         headers={**auth("research-supervisor"), "If-Match": rec.headers["etag"], "Idempotency-Key": f"{key_prefix}-take"})
    assert opened.status_code == 200, opened.text
    handed = client.post(f"{API}/decision-cases/{case_id}/actions", json={"action": "supplement", "reason": "送研究"},
                         headers={**auth("research-supervisor"), "If-Match": opened.headers["etag"], "Idempotency-Key": f"{key_prefix}-hand"})
    assert handed.status_code == 200, handed.text
    assigned = client.post(
        f"{API}/decision-cases/{case_id}/actions",
        json={"action": "assign_research", "reason": "派案分析師", "analyst_id": str(PERSONAS_BY_KEY[analyst_key].id)},
        headers={**auth("research-supervisor"), "If-Match": handed.headers["etag"], "Idempotency-Key": f"{key_prefix}-assign"},
    )
    assert assigned.status_code == 200, assigned.text
    return assigned.json()


def _reassign_review_case(client, path: str, assignee_key: str, *, key: str) -> None:
    case_version = workspace(client, path, actor="research-supervisor").json()["case_version"]
    reassigned = client.post(
        f"{path}/assignment",
        json={"assignee_id": str(PERSONAS_BY_KEY[assignee_key].id), "reason_code": "qualification_reassignment"},
        headers={**auth("research-supervisor"), "If-Match": f'"{case_version}"', "Idempotency-Key": key},
    )
    assert reassigned.status_code == 200, reassigned.text


def _m05_decline_audits(world, decision_case_id: str) -> list[dict]:
    return [
        row for row in world.service("M05", "delivery_decisions").repository.snapshot().audit_events
        if row["decision_case_id"] == decision_case_id and row["action"] == "decline"
    ]


def _m06_not_adopt_audits(world, review_case_id: str) -> list:
    return [
        row for row in world.modules["M06"].repository.snapshot().audit_events
        if row.aggregate_id == review_case_id and row.action == "m06.record_research_step"
        and row.reason_code == "not_adopted" and row.result == "succeeded"
    ]


def test_uc06_d_reassigned_analyst_not_adopt_closes_decision_without_draft(platform):
    """UC-06-D reassign without draft then UC-06-C step 5 not-adopt closes both cases."""
    client, world = platform
    decision = decision_handoff(client)
    decision_id = decision["id"]
    review_id = decision["review_case_id"]
    path = f"{API}/review-cases/{review_id}"
    old_id = str(PERSONAS_BY_KEY["analyst"].id)
    new_id = str(PERSONAS_BY_KEY["analyst-2"].id)

    _reassign_review_case(client, path, "analyst-2", key="uc06-d-no-draft-reassign")

    sup_view = client.get(f"{API}/decision-cases/{decision_id}", headers=auth("research-supervisor")).json()
    assert sup_view["assigned_analyst_id"] == new_id
    assert sup_view["next_step"] == "continue_research"
    assert "decline" in sup_view["allowed_actions"]

    listed = client.get(f"{API}/decision-cases", headers=auth("research-supervisor")).json()["items"]
    summary = next(row for row in listed if row["id"] == decision_id)
    assert summary["assigned_analyst_id"] == new_id and summary["next_step"] == "continue_research"

    old_m05 = client.get(f"{API}/decision-cases/{decision_id}", headers=auth("analyst"))
    assert "decline" not in old_m05.json()["allowed_actions"]
    old_decline = client.post(
        f"{API}/decision-cases/{decision_id}/actions",
        json={"action": "decline", "reason": "舊受派人嘗試結案"},
        headers={**auth("analyst"), "If-Match": old_m05.headers["etag"], "Idempotency-Key": "uc06-d-old-decline-1"},
    )
    assert (old_decline.status_code, old_decline.json()["code"]) == (409, "DECISION_ACTION_UNAVAILABLE")

    old_not_adopt = step(client, path, "not-adopt", {"reason": "舊受派人嘗試不採用"}, actor="analyst", key="uc06-d-old-na-1")
    assert (old_not_adopt.status_code, old_not_adopt.json()["code"]) == (404, "RESEARCH_SOURCE_NOT_FOUND")

    new_m05 = client.get(f"{API}/decision-cases/{decision_id}", headers=auth("analyst-2")).json()
    assert new_m05["allowed_actions"] == ["decline"]
    assert new_m05["assigned_analyst_id"] == new_id

    snap = workspace(client, path, actor="analyst-2")
    ended = step(client, path, "not-adopt", {"reason": "不值得再補"}, actor="analyst-2",
                 key="uc06-d-not-adopt-no-draft", snapshot=snap)
    assert ended.status_code == 201, ended.text
    assert ended.json()["stage"] == "closed"
    assert ended.json()["closure"]["decision_state"] == "stopped"
    assert ended.json()["closure"]["reason"] == "不值得再補"
    assert ended.json()["allowed_actions"] == []

    closed = client.get(f"{API}/decision-cases/{decision_id}", headers=auth("research-supervisor")).json()
    assert (closed["state"], closed["next_step"], closed["allowed_actions"], closed["assigned_analyst_id"]) == (
        "declined", "closed", [], new_id,
    )
    declines = [row for row in closed["timeline"] if row["action"] == "decline"]
    assert len(declines) == 1
    assert (declines[0]["actor_id"], declines[0]["actor_role"], declines[0]["next_role"], declines[0]["reason"]) == (
        new_id, "analyst", None, "不值得再補",
    )

    replay = step(client, path, "not-adopt", {"reason": "不值得再補"}, actor="analyst-2",
                  key="uc06-d-not-adopt-no-draft", snapshot=snap)
    assert replay.status_code == 201 and replay.headers["idempotency-replayed"] == "true"
    assert replay.json() == ended.json()
    after_replay = client.get(f"{API}/decision-cases/{decision_id}", headers=auth("research-supervisor")).json()
    assert after_replay["version"] == closed["version"]
    assert old_id != after_replay["assigned_analyst_id"]

    assert len(_m05_decline_audits(world, decision_id)) == 1
    assert len(_m06_not_adopt_audits(world, review_id)) == 1
    assert not world.modules["M07"].repository.snapshot().signature_requests
    assert not world.modules["M08"].repository.snapshot().publications


def test_uc06_d_reassigned_analyst_not_adopt_closes_decision_after_draft_and_takeover(platform):
    """UC-06-D upload draft, reassign, takeover-confirmation, then UC-06-C step 5 not-adopt closes both cases."""
    client, world = platform
    decision = decision_handoff(client)
    decision_id = decision["id"]
    review_id = decision["review_case_id"]
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{review_id}"
    new_id = str(PERSONAS_BY_KEY["analyst-2"].id)

    v1 = upload(client, path, workspace(client, path), "改派前原稿。", instrument=instrument).json()["versions"][0]
    _reassign_review_case(client, path, "analyst-2", key="uc06-d-with-draft-reassign")

    old_m05 = client.get(f"{API}/decision-cases/{decision_id}", headers=auth("analyst"))
    assert "decline" not in old_m05.json()["allowed_actions"]
    old_decline = client.post(
        f"{API}/decision-cases/{decision_id}/actions",
        json={"action": "decline", "reason": "舊受派人嘗試結案"},
        headers={**auth("analyst"), "If-Match": old_m05.headers["etag"], "Idempotency-Key": "uc06-d-old-decline-2"},
    )
    assert (old_decline.status_code, old_decline.json()["code"]) == (409, "DECISION_ACTION_UNAVAILABLE")

    new_m05 = client.get(f"{API}/decision-cases/{decision_id}", headers=auth("analyst-2")).json()
    assert new_m05["allowed_actions"] == ["decline"]

    taken_over = step(
        client, path, "takeover-confirmation",
        {"report_version_id": v1["id"], "note": "已接手檢視原稿"},
        actor="analyst-2", key="uc06-d-takeover-confirm",
    )
    assert taken_over.status_code == 201 and taken_over.json()["stage"] == "review_required"

    ended = step(
        client, path, "not-adopt", {"reason": "不值得再補"},
        actor="analyst-2", key="uc06-d-not-adopt-with-draft", snapshot=taken_over,
    )
    assert ended.status_code == 201, ended.text
    assert ended.json()["stage"] == "closed"
    assert ended.json()["closure"]["decision_state"] == "stopped"
    assert ended.json()["closure"]["stopped_version_ids"] == [v1["id"]]
    assert ended.json()["allowed_actions"] == []

    closed = client.get(f"{API}/decision-cases/{decision_id}", headers=auth("research-supervisor")).json()
    assert (closed["state"], closed["next_step"], closed["allowed_actions"], closed["assigned_analyst_id"]) == (
        "declined", "closed", [], new_id,
    )

    replay = step(
        client, path, "not-adopt", {"reason": "不值得再補"},
        actor="analyst-2", key="uc06-d-not-adopt-with-draft", snapshot=taken_over,
    )
    assert replay.status_code == 201 and replay.headers["idempotency-replayed"] == "true"
    assert replay.json() == ended.json()
    after_replay = client.get(f"{API}/decision-cases/{decision_id}", headers=auth("research-supervisor")).json()
    assert after_replay["version"] == closed["version"]

    assert len(_m05_decline_audits(world, decision_id)) == 1
    assert len(_m06_not_adopt_audits(world, review_id)) == 1
    assert not world.modules["M07"].repository.snapshot().signature_requests
    assert not world.modules["M08"].repository.snapshot().publications


def test_uc06_d_reassigned_analyst_direct_m05_decline_and_supervisor_unassigned_guards(platform):
    """Supervisor retains authority; unassigned blocks analysts; reassignment moves direct M05 decline right."""
    client, world = platform
    case_id = _ingest_model_decision_case(client, world, 50, "UC-06-D 直接 M05 decline 權限移轉（合成）。")
    new_id = str(PERSONAS_BY_KEY["analyst-2"].id)

    rec = client.get(f"{API}/decision-cases/{case_id}", headers=auth("research-supervisor"))
    opened = client.post(f"{API}/decision-cases/{case_id}/actions", json={"action": "take", "reason": "主管接手"},
                         headers={**auth("research-supervisor"), "If-Match": rec.headers["etag"], "Idempotency-Key": "uc06-d-sup-t1"})
    handed = client.post(f"{API}/decision-cases/{case_id}/actions", json={"action": "supplement", "reason": "送研究"},
                         headers={**auth("research-supervisor"), "If-Match": opened.headers["etag"], "Idempotency-Key": "uc06-d-sup-h1"})
    assert handed.status_code == 200 and handed.json()["assigned_analyst_id"] is None
    assert "decline" in handed.json()["allowed_actions"]

    unassigned_analyst = client.post(
        f"{API}/decision-cases/{case_id}/actions",
        json={"action": "decline", "reason": "未派案不可結案"},
        headers={**auth("analyst"), "If-Match": handed.headers["etag"], "Idempotency-Key": "uc06-d-unassigned-na"},
    )
    assert (unassigned_analyst.status_code, unassigned_analyst.json()["code"]) == (403, "DECISION_CASE_OWNER_REQUIRED")

    assigned = client.post(
        f"{API}/decision-cases/{case_id}/actions",
        json={"action": "assign_research", "reason": "派案分析師", "analyst_id": str(PERSONAS_BY_KEY["analyst"].id)},
        headers={**auth("research-supervisor"), "If-Match": handed.headers["etag"], "Idempotency-Key": "uc06-d-sup-a1"},
    )
    assert assigned.status_code == 200, assigned.text
    review_path = f"{API}/review-cases/{assigned.json()['review_case_id']}"

    _reassign_review_case(client, review_path, "analyst-2", key="uc06-d-direct-reassign")

    old_m05 = client.get(f"{API}/decision-cases/{case_id}", headers=auth("analyst"))
    assert old_m05.json()["allowed_actions"] == []
    old_decline = client.post(
        f"{API}/decision-cases/{case_id}/actions",
        json={"action": "decline", "reason": "舊人越權結案"},
        headers={**auth("analyst"), "If-Match": old_m05.headers["etag"], "Idempotency-Key": "uc06-d-old-403"},
    )
    assert (old_decline.status_code, old_decline.json()["code"]) == (403, "DECISION_CASE_OWNER_REQUIRED")

    new_m05 = client.get(f"{API}/decision-cases/{case_id}", headers=auth("analyst-2"))
    assert new_m05.json()["allowed_actions"] == ["decline"]
    etag = new_m05.headers["etag"]
    stale_etag = f'"{max(1, new_m05.json()["version"] - 1)}"'
    assert stale_etag != etag
    stale = client.post(
        f"{API}/decision-cases/{case_id}/actions",
        json={"action": "decline", "reason": "舊版競爭"},
        headers={**auth("analyst-2"), "If-Match": stale_etag, "Idempotency-Key": "uc06-d-stale-412"},
    )
    assert (stale.status_code, stale.json()["code"]) == (412, "DECISION_VERSION_STALE")

    closed = client.post(
        f"{API}/decision-cases/{case_id}/actions",
        json={"action": "decline", "reason": "改派後直接結案"},
        headers={**auth("analyst-2"), "If-Match": etag, "Idempotency-Key": "uc06-d-new-ok"},
    )
    assert closed.status_code == 200, closed.text
    detail = closed.json()
    assert (detail["state"], detail["next_step"], detail["allowed_actions"], detail["assigned_analyst_id"]) == (
        "declined", "closed", [], new_id,
    )

    replay = client.post(
        f"{API}/decision-cases/{case_id}/actions",
        json={"action": "decline", "reason": "改派後直接結案"},
        headers={**auth("analyst-2"), "If-Match": etag, "Idempotency-Key": "uc06-d-new-ok"},
    )
    assert replay.status_code == 200 and replay.headers["idempotency-replayed"] == "true"
    assert replay.json() == detail

    assert len(_m05_decline_audits(world, case_id)) == 1
    assert not world.modules["M08"].repository.snapshot().publications
    ws_after = workspace(client, review_path, actor="analyst-2").json()
    assert ws_after["stage"] == "closed" and ws_after["closure"]["decision_state"] == "stopped"


def test_uc06_c_not_adopt_recovers_from_decision_failure_and_version_race(platform, monkeypatch):
    """M05 failure never yields a cached half-closed 201; transient M06 failure and races recover cleanly."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from modules.agora_review.domain import DependencyUnavailableError

    client, world = platform
    inbox = client.app.state.runtime.decision_inbox
    m06_service = world.service("M06", "service")

    # Sub-case A: M05 version race before M06 closes.
    case_a = _ingest_model_decision_case(client, world, 60, "UC-06-C M05 版本競爭恢復（合成）。")
    dec_a = _supervisor_handoff_and_assign(client, case_a, "analyst", key_prefix="uc06-rec-a")
    path_a = f"{API}/review-cases/{dec_a['review_case_id']}"
    _reassign_review_case(client, path_a, "analyst-2", key="uc06-rec-a-reassign")
    snap_a = workspace(client, path_a, actor="analyst-2")

    orig_act = inbox.act
    bumped = {"done": False}

    def act_with_race(principal, case_id, body, expected_version, key, correlation_id):
        if case_id == case_a and body.get("action") == "decline" and not bumped["done"]:
            bumped["done"] = True
            orig_act(
                PERSONAS_BY_KEY["research-supervisor"].principal(), case_a,
                {"action": "set_deadline", "reason": "競爭更新期限", "due_at": iso(utc_now() + timedelta(days=2))},
                expected_version, "uc06-rec-a-deadline", str(uuid4()),
            )
        return orig_act(principal, case_id, body, expected_version, key, correlation_id)

    monkeypatch.setattr(inbox, "act", act_with_race)
    r_race = step(client, path_a, "not-adopt", {"reason": "版本競爭後重試"}, actor="analyst-2",
                  key="uc06-rec-a-not-adopt", snapshot=snap_a)
    assert (r_race.status_code, r_race.json()["code"]) == (412, "DECISION_VERSION_STALE")
    assert workspace(client, path_a, actor="analyst-2").json()["stage"] != "closed"
    assert client.get(f"{API}/decision-cases/{case_a}", headers=auth("research-supervisor")).json()["state"] == "handed_off"
    assert len(_m05_decline_audits(world, case_a)) == 0
    assert len(_m06_not_adopt_audits(world, dec_a["review_case_id"])) == 0

    r_retry = step(client, path_a, "not-adopt", {"reason": "版本競爭後重試"}, actor="analyst-2",
                   key="uc06-rec-a-not-adopt", snapshot=snap_a)
    assert r_retry.status_code == 201 and r_retry.headers["idempotency-replayed"] == "false", r_retry.text
    assert r_retry.json()["stage"] == "closed" and r_retry.json()["closure"]["decision_state"] == "stopped"
    assert client.get(f"{API}/decision-cases/{case_a}", headers=auth("research-supervisor")).json()["state"] == "declined"
    assert len(_m05_decline_audits(world, case_a)) == 1
    assert len(_m06_not_adopt_audits(world, dec_a["review_case_id"])) == 1

    r_replay = step(client, path_a, "not-adopt", {"reason": "版本競爭後重試"}, actor="analyst-2",
                    key="uc06-rec-a-not-adopt", snapshot=snap_a)
    assert r_replay.status_code == 201 and r_replay.headers["idempotency-replayed"] == "true"
    assert r_replay.json() == r_retry.json()
    assert len(_m05_decline_audits(world, case_a)) == 1
    assert len(_m06_not_adopt_audits(world, dec_a["review_case_id"])) == 1
    monkeypatch.setattr(inbox, "act", orig_act)

    # Sub-case B: Transient M06 failure after M05 already declined -> same-key retry resumes cleanly.
    case_b = _ingest_model_decision_case(client, world, 65, "UC-06-C M06 暫時失敗恢復（合成）。")
    dec_b = _supervisor_handoff_and_assign(client, case_b, "analyst", key_prefix="uc06-rec-b")
    path_b = f"{API}/review-cases/{dec_b['review_case_id']}"
    _reassign_review_case(client, path_b, "analyst-2", key="uc06-rec-b-reassign")
    snap_b = workspace(client, path_b, actor="analyst-2")

    orig_record_step = m06_service.record_research_step
    failed_once = {"done": False}

    def fail_once(context, review_case_id, step_name, evidence_asset_id, **kwargs):
        if review_case_id == dec_b["review_case_id"] and step_name == "not_adopted" and not failed_once["done"]:
            failed_once["done"] = True
            raise DependencyUnavailableError("temporary m06 outage", code="dependency_unavailable")
        return orig_record_step(context, review_case_id, step_name, evidence_asset_id, **kwargs)

    monkeypatch.setattr(m06_service, "record_research_step", fail_once)
    r_503 = step(client, path_b, "not-adopt", {"reason": "暫時異常後重試"}, actor="analyst-2",
                 key="uc06-rec-b-not-adopt", snapshot=snap_b)
    assert r_503.status_code == 503, r_503.text
    assert client.get(f"{API}/decision-cases/{case_b}", headers=auth("research-supervisor")).json()["state"] == "declined"
    assert len(_m05_decline_audits(world, case_b)) == 1
    assert len(_m06_not_adopt_audits(world, dec_b["review_case_id"])) == 0
    m06_before_resume = world.modules["M06"].repository.read(lambda s: s.cases[world.tenant_id, dec_b["review_case_id"]])
    assert m06_before_resume.status not in {"closed", "rejected"}

    r_resumed = step(client, path_b, "not-adopt", {"reason": "暫時異常後重試"}, actor="analyst-2",
                     key="uc06-rec-b-not-adopt", snapshot=snap_b)
    assert r_resumed.status_code == 201 and r_resumed.headers["idempotency-replayed"] == "false", r_resumed.text
    assert r_resumed.json()["stage"] == "closed" and r_resumed.json()["closure"]["decision_state"] == "stopped"
    m06_after_resume = world.modules["M06"].repository.read(lambda s: s.cases[world.tenant_id, dec_b["review_case_id"]])
    assert m06_after_resume.status == "rejected"
    assert len(_m05_decline_audits(world, case_b)) == 1
    assert len(_m06_not_adopt_audits(world, dec_b["review_case_id"])) == 1

    r_resumed_replay = step(client, path_b, "not-adopt", {"reason": "暫時異常後重試"}, actor="analyst-2",
                            key="uc06-rec-b-not-adopt", snapshot=snap_b)
    assert r_resumed_replay.status_code == 201 and r_resumed_replay.headers["idempotency-replayed"] == "true"
    assert r_resumed_replay.json() == r_resumed.json()
    assert len(_m05_decline_audits(world, case_b)) == 1
    assert len(_m06_not_adopt_audits(world, dec_b["review_case_id"])) == 1
    monkeypatch.setattr(m06_service, "record_research_step", orig_record_step)

    # Sub-case C: Concurrent not-adopt version race (analyst-2 vs research-supervisor).
    case_c = _ingest_model_decision_case(client, world, 70, "UC-06-C 併發不採用版本競爭（合成）。")
    dec_c = _supervisor_handoff_and_assign(client, case_c, "analyst", key_prefix="uc06-rec-c")
    path_c = f"{API}/review-cases/{dec_c['review_case_id']}"
    _reassign_review_case(client, path_c, "analyst-2", key="uc06-rec-c-reassign")
    snap_c = workspace(client, path_c, actor="analyst-2")
    barrier = Barrier(2)

    def submit(actor: str, key: str):
        barrier.wait()
        return client.post(
            f"{path_c}/not-adopt",
            json={"reason": "併發不採用"},
            headers={**auth(actor), "If-Match": snap_c.headers["etag"], "Idempotency-Key": key},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda args: submit(*args), [
            ("analyst-2", "uc06-rec-c-analyst"),
            ("research-supervisor", "uc06-rec-c-sup"),
        ]))
    assert sorted(res.status_code for res in results) == [201, 412]
    assert client.get(f"{API}/decision-cases/{case_c}", headers=auth("research-supervisor")).json()["state"] == "declined"
    ws_c = workspace(client, path_c, actor="analyst-2").json()
    assert ws_c["stage"] == "closed" and ws_c["closure"]["decision_state"] == "stopped"
    assert len(_m05_decline_audits(world, case_c)) == 1
    assert len(_m06_not_adopt_audits(world, dec_c["review_case_id"])) == 1
    assert not world.modules["M08"].repository.snapshot().publications


def test_uc06_c_member_not_adopt_recovers_after_m06_failure_with_strict_isolation(platform, monkeypatch):
    """Member not-adopt resumes cleanly only for the exact original command while keeping member isolation."""
    from modules.agora_review.domain import DependencyUnavailableError
    from qa.test_ux_v4_decision import action, sample_case

    client, world = platform
    inbox = client.app.state.runtime.decision_inbox
    m06_service = world.service("M06", "service")

    received = action(client, action(client, sample_case(client, "member"), "take"), "supplement")
    decision = action(
        client, received, "assign_research", actor="research-supervisor",
        analyst_id=str(PERSONAS_BY_KEY["analyst"].id),
    ).json()
    decision_id = decision["id"]
    review_id = decision["review_case_id"]
    portfolio_ref = decision["event"]["portfolio"]["portfolio_ref"]
    path = f"{API}/review-cases/{review_id}"
    snap = workspace(client, path, actor="analyst")
    assert snap.status_code == 200, snap.text

    orig_record_step = m06_service.record_research_step
    failed_once = {"done": False}

    def fail_once(context, review_case_id, step_name, evidence_asset_id, **kwargs):
        if review_case_id == review_id and step_name == "not_adopted" and not failed_once["done"]:
            failed_once["done"] = True
            raise DependencyUnavailableError("temporary m06 outage", code="dependency_unavailable")
        return orig_record_step(context, review_case_id, step_name, evidence_asset_id, **kwargs)

    monkeypatch.setattr(m06_service, "record_research_step", fail_once)
    reason = "會員案暫時異常後重試"
    key = "uc06-member-rec-key"
    r_503 = step(client, path, "not-adopt", {"reason": reason}, actor="analyst", key=key, snapshot=snap)
    assert r_503.status_code == 503, r_503.text
    assert client.get(f"{API}/decision-cases/{decision_id}", headers=auth("research-supervisor")).json()["state"] == "declined"
    assert len(_m05_decline_audits(world, decision_id)) == 1
    m06_mid = world.modules["M06"].repository.read(lambda s: s.cases[world.tenant_id, review_id])
    assert m06_mid.status == "assigned"
    assert len(_m06_not_adopt_audits(world, review_id)) == 0

    # General reads stay denied once M05 is declined (no relaxation of general history reads).
    for reader in ("analyst", "research-supervisor", "analyst-2"):
        r_read = workspace(client, path, actor=reader)
        assert (r_read.status_code, r_read.json()["code"]) == (404, "RESEARCH_SOURCE_NOT_FOUND")

    # Different actor (even supervisor in member grant or unrelated analyst), different key, or revoked grant stay denied.
    for other_actor in ("research-supervisor", "analyst-2"):
        r_other = step(client, path, "not-adopt", {"reason": reason}, actor=other_actor, key=key, snapshot=snap)
        assert (r_other.status_code, r_other.json()["code"]) == (404, "RESEARCH_SOURCE_NOT_FOUND")

    r_other_key = step(client, path, "not-adopt", {"reason": reason}, actor="analyst", key="uc06-member-other-key", snapshot=snap)
    assert (r_other_key.status_code, r_other_key.json()["code"]) == (404, "RESEARCH_SOURCE_NOT_FOUND")

    r_diff_body = step(client, path, "not-adopt", {"reason": "改掉理由"}, actor="analyst", key=key, snapshot=snap)
    assert (r_diff_body.status_code, r_diff_body.json()["code"]) == (409, "RESEARCH_IDEMPOTENCY_CONFLICT")

    grant_key = (world.tenant_id, portfolio_ref)
    original_grant = inbox.intake._member_research_grants[grant_key]
    analyst_id = str(PERSONAS_BY_KEY["analyst"].id)
    try:
        inbox.intake._member_research_grants[grant_key] = original_grant - {analyst_id}
        r_revoked = step(client, path, "not-adopt", {"reason": reason}, actor="analyst", key=key, snapshot=snap)
        assert (r_revoked.status_code, r_revoked.json()["code"]) == (404, "RESEARCH_SOURCE_NOT_FOUND")
    finally:
        inbox.intake._member_research_grants[grant_key] = original_grant

    m06_still = world.modules["M06"].repository.read(lambda s: s.cases[world.tenant_id, review_id])
    assert m06_still.status == "assigned"
    assert len(_m06_not_adopt_audits(world, review_id)) == 0

    # Authorized exact retry resumes cleanly to rejected with 1 audit on each side.
    r_resumed = step(client, path, "not-adopt", {"reason": reason}, actor="analyst", key=key, snapshot=snap)
    assert r_resumed.status_code == 201 and r_resumed.headers["idempotency-replayed"] == "false", r_resumed.text
    resumed = r_resumed.json()
    assert resumed["stage"] == "closed"
    assert resumed["closure"]["status"] == "not_adopted"
    assert resumed["closure"]["decision_state"] == "stopped"
    assert resumed["allowed_actions"] == []
    m06_done = world.modules["M06"].repository.read(lambda s: s.cases[world.tenant_id, review_id])
    assert m06_done.status == "rejected"
    assert len(_m05_decline_audits(world, decision_id)) == 1
    assert len(_m06_not_adopt_audits(world, review_id)) == 1

    # Idempotent replay of the exact same command returns the cached 201 receipt.
    r_replay = step(client, path, "not-adopt", {"reason": reason}, actor="analyst", key=key, snapshot=snap)
    assert r_replay.status_code == 201 and r_replay.headers["idempotency-replayed"] == "true"
    assert r_replay.json() == resumed
    assert len(_m05_decline_audits(world, decision_id)) == 1
    assert len(_m06_not_adopt_audits(world, review_id)) == 1

    # Post-completion: general reads stay 404, mismatched reason stays 409, revoked grant blocks replay.
    for reader in ("analyst", "research-supervisor"):
        r_read_after = workspace(client, path, actor=reader)
        assert (r_read_after.status_code, r_read_after.json()["code"]) == (404, "RESEARCH_SOURCE_NOT_FOUND")
    r_diff_after = step(client, path, "not-adopt", {"reason": "結案後改理由"}, actor="analyst", key=key, snapshot=snap)
    assert (r_diff_after.status_code, r_diff_after.json()["code"]) == (409, "RESEARCH_IDEMPOTENCY_CONFLICT")
    try:
        inbox.intake._member_research_grants[grant_key] = original_grant - {analyst_id}
        r_revoked_replay = step(client, path, "not-adopt", {"reason": reason}, actor="analyst", key=key, snapshot=snap)
        assert (r_revoked_replay.status_code, r_revoked_replay.json()["code"]) == (404, "RESEARCH_SOURCE_NOT_FOUND")
    finally:
        inbox.intake._member_research_grants[grant_key] = original_grant

    assert not world.modules["M07"].repository.snapshot().signature_requests
    assert not world.modules["M08"].repository.snapshot().publications


def test_uc06_c_decision_decline_blocked_when_signature_pending_or_signed_and_allowed_unsigned(platform):
    """M05 decline matches research rules: blocked during signature_pending and after signed, allowed while unsigned."""
    from qa.test_ux_v5_research import Desk, another_decision

    client, world = platform
    desk = Desk(client, world)

    # Unsigned positive case 1: frozen ready_to_sign (not yet sent).
    d_unsigned = another_decision(desk)
    p_u, _v_u = desk.ready(d_unsigned)
    for actor in ("analyst", "research-supervisor"):
        view_u = client.get(f"{API}/decision-cases/{d_unsigned['id']}", headers=auth(actor))
        assert "decline" in view_u.json()["allowed_actions"]
    u_etag = client.get(f"{API}/decision-cases/{d_unsigned['id']}", headers=auth("analyst")).headers["etag"]
    u_declined = client.post(
        f"{API}/decision-cases/{d_unsigned['id']}/actions",
        json={"action": "decline", "reason": "未送簽不採用"},
        headers={**auth("analyst"), "If-Match": u_etag, "Idempotency-Key": "uc06-dec-unsigned-ok"},
    )
    assert u_declined.status_code == 200, u_declined.text
    assert (u_declined.json()["state"], u_declined.json()["next_step"], u_declined.json()["allowed_actions"]) == (
        "declined", "closed", [],
    )
    assert workspace(client, p_u).json()["stage"] == "closed"

    # Signature pending negative case + original query & callback preserved + signed negative case.
    base_counts = desk.count()
    d = another_decision(desk)
    p, v = desk.ready(d)
    req = desk.sign(v)
    assert req.status_code == 202, req.text
    assert workspace(client, p).json()["allowed_actions"] == []
    assert desk.count() == (base_counts[0] + 1, base_counts[1], base_counts[2])

    for actor in ("analyst", "research-supervisor"):
        view = client.get(f"{API}/decision-cases/{d['id']}", headers=auth(actor))
        assert "decline" not in view.json()["allowed_actions"], f"{actor} unexpectedly offered decline while signature_pending"
        refused = client.post(
            f"{API}/decision-cases/{d['id']}/actions",
            json={"action": "decline", "reason": "合成不採用"},
            headers={**auth(actor), "If-Match": view.headers["etag"], "Idempotency-Key": f"uc06-pend-{actor}"},
        )
        assert (refused.status_code, refused.json()["code"]) == (409, "DECISION_ACTION_UNAVAILABLE")

    assert client.get(f"{API}/decision-cases/{d['id']}", headers=auth("research-supervisor")).json()["state"] == "handed_off"
    assert workspace(client, p).json()["stage"] == "signature_pending"
    assert len(_m05_decline_audits(world, d["id"])) == 0
    assert desk.count() == (base_counts[0] + 1, base_counts[1], base_counts[2])

    # Original signature query and provider callback remain intact.
    assert desk.ask(v).status_code == 200
    assert desk.answer(v, req.json()) == "accepted"
    assert desk.outcome(v)["reading"]["state"] == "readable"
    assert desk.count() == (base_counts[0] + 1, base_counts[1] + 1, base_counts[2] + 1)

    # Signed negative case (must go through formal withdrawal/correction).
    for actor in ("analyst", "research-supervisor"):
        view = client.get(f"{API}/decision-cases/{d['id']}", headers=auth(actor))
        assert "decline" not in view.json()["allowed_actions"], f"{actor} unexpectedly offered decline after signed"
        refused = client.post(
            f"{API}/decision-cases/{d['id']}/actions",
            json={"action": "decline", "reason": "已簽不可不採用"},
            headers={**auth(actor), "If-Match": view.headers["etag"], "Idempotency-Key": f"uc06-signed-{actor}"},
        )
        assert (refused.status_code, refused.json()["code"]) == (409, "DECISION_ACTION_UNAVAILABLE")
    assert client.get(f"{API}/decision-cases/{d['id']}", headers=auth("research-supervisor")).json()["state"] == "handed_off"
    assert workspace(client, p).json()["stage"] == "signed"
    assert len(_m05_decline_audits(world, d["id"])) == 0

    # Even after a subsequent intake draft v2 is uploaded, historical signed version still blocks decline/not_adopt.
    v2 = upload(client, p, workspace(client, p), "已簽後的新版草稿。", base=v["id"])
    assert v2.status_code == 201, v2.text
    assert "not_adopt" not in workspace(client, p).json()["allowed_actions"]
    for actor in ("analyst", "research-supervisor"):
        view = client.get(f"{API}/decision-cases/{d['id']}", headers=auth(actor))
        assert "decline" not in view.json()["allowed_actions"]
        refused = client.post(
            f"{API}/decision-cases/{d['id']}/actions",
            json={"action": "decline", "reason": "有已簽版本不可不採用"},
            headers={**auth(actor), "If-Match": view.headers["etag"], "Idempotency-Key": f"uc06-signed-v2-{actor}"},
        )
        assert (refused.status_code, refused.json()["code"]) == (409, "DECISION_ACTION_UNAVAILABLE")
    assert len(_m05_decline_audits(world, d["id"])) == 0

    # Unsigned positive case 2: confirmed signing failure returns version to ready_to_sign.
    d_fail = another_decision(desk)
    p_f, v_f = desk.ready(d_fail)
    req_f = desk.sign(v_f)
    assert req_f.status_code == 202, req_f.text
    pending_f = client.get(f"{API}/decision-cases/{d_fail['id']}", headers=auth("analyst"))
    assert "decline" not in pending_f.json()["allowed_actions"]
    desk.provider.settle(req_f.json()["provider_session_ref"], "failed")
    assert desk.ask(v_f).json()["result"] == "failed"
    reopened_f = client.get(f"{API}/decision-cases/{d_fail['id']}", headers=auth("analyst"))
    assert "decline" in reopened_f.json()["allowed_actions"]
    declined_f = client.post(
        f"{API}/decision-cases/{d_fail['id']}/actions",
        json={"action": "decline", "reason": "確認簽署失敗後不採用"},
        headers={**auth("analyst"), "If-Match": reopened_f.headers["etag"], "Idempotency-Key": "uc06-fail-unsigned-ok"},
    )
    assert declined_f.status_code == 200, declined_f.text
    assert (declined_f.json()["state"], declined_f.json()["next_step"], declined_f.json()["allowed_actions"]) == (
        "declined", "closed", [],
    )
    assert workspace(client, p_f).json()["stage"] == "closed"
