"""UX5-RESEARCH-DEV-18: pre-fix reproduction and post-fix boundary tests for G3.

Calls the mounted FastAPI research workbench HTTP routes and synthetic M06/M07/M08
stores only. Repository snapshots are read-only assertions.
"""
from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from qa.test_ux_v4_research import (
    API,
    auth,
    decision_mock,
    iso,
    make_case,
    platform,
    review,
    upload,
    utc_now,
    workspace,
)


def _audit_tuples(world, module_id: str) -> list[tuple[str, str | None, int | None, str]]:
    return [
        (row.action, row.aggregate_id, row.aggregate_version, row.result)
        for row in world.modules[module_id].repository.snapshot().audit_events
    ]


def test_g3_signal_only_revision_comparison_surfaces_channel_text_changes(platform):
    """Formal HTTP reproduction: changing only signal_text must appear in comparison."""
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world)
    m06_audits_before = len(_audit_tuples(world, "M06"))
    content = "研究內文固定不變。\n維持基本假設。\n"
    first = upload(client, path, workspace(client, path), content, key="ux5-dev18-g3-v1")
    assert first.status_code == 201, first.text
    v1 = first.json()["versions"][0]
    original_signal = v1["channel_texts"][0]["body"]
    updated_signal = "由增持調整為減持：目標價 120 降至 95，毛利率風險升高"

    revised = client.post(
        f"{path}/research-versions",
        headers={
            **auth("analyst"),
            "If-Match": first.headers["etag"],
            "Idempotency-Key": "ux5-dev18-g3-v2",
        },
        json={
            "filename": "signal-only.md",
            "content": content,
            "base_version_id": v1["id"],
            "change_summary": "調整對客訊號方向、數值與風險文字",
            "signal_text": updated_signal,
        },
    )
    assert revised.status_code == 201, revised.text
    comparison = revised.json()["comparison"]
    assert comparison["before_sha256"] == v1["report_content_sha256"]
    assert comparison["after_sha256"] == v1["report_content_sha256"]
    assert comparison["change_count"] > 0, f"expected signal diff, got comparison={comparison}"
    assert comparison["lines"], f"expected diff lines for signal change, got comparison={comparison}"
    assert any(
        row["before"] and original_signal in row["before"]
        and row["after"] and updated_signal in row["after"]
        and row["changed_numbers"] is True
        and row["classification"] == "text"
        for row in comparison["lines"]
    ), f"signal diff line missing expected content: {comparison['lines']}"

    queried = workspace(
        client, path,
        version_id=revised.json()["versions"][0]["id"],
        compare_from_asset_id=v1["artifact"]["id"],
    )
    assert queried.status_code == 200, queried.text
    assert queried.json()["comparison"] == comparison

    # Terminal state, versions, audit records and side-effect counts.
    v2, prior = revised.json()["versions"]
    assert [v2["version_number"], prior["version_number"]] == [2, 1]
    assert v2["state"] == "draft" and v2["reviews"] == [] and v2["publication_scope_pending"] is True
    assert prior == v1
    m07_state = world.modules["M07"].repository.snapshot()
    m08_state = world.modules["M08"].repository.snapshot()
    assert len(m07_state.reports) == 1
    assert len(m07_state.versions) == 2
    assert len(m07_state.signature_requests) == 0
    assert len(m07_state.outbox) == 0
    assert len(m08_state.publications) == 0
    assert len(_audit_tuples(world, "M06")) == m06_audits_before
    m07_audits = _audit_tuples(world, "M07")
    assert ("m07.create_report", revised.json()["report"]["id"], 1, "succeeded") in m07_audits
    assert ("m07.create_report_version", v1["id"], 1, "succeeded") in m07_audits
    assert ("m07.create_report_version", v2["id"], 1, "succeeded") in m07_audits

    # Same body AND same signal_text is rejected via the single compare path.
    assets_before = set(world.assets)
    unchanged = client.post(
        f"{path}/research-versions",
        headers={
            **auth("analyst"),
            "If-Match": revised.headers["etag"],
            "Idempotency-Key": "ux5-dev18-g3-unchanged",
        },
        json={
            "filename": "signal-only.md",
            "content": content,
            "base_version_id": v2["id"],
            "change_summary": "無實質修改重送",
            "signal_text": updated_signal,
        },
    )
    assert unchanged.status_code == 409, unchanged.text
    assert unchanged.json()["code"] == "RESEARCH_UNCHANGED"
    assert world.modules["M07"].repository.snapshot() == m07_state
    assert set(world.assets) == assets_before


def test_g3_signal_diff_prioritized_under_truncation_multiline_csv_and_publication_scope(platform):
    """Multi-line signal diffs precede >200 CSV body diffs, keep disjoint keys, and surface on scope confirmation."""
    client, world = platform
    path, case_id, candidate_id, _ = make_case(client, world)
    decision_mock(world, case_id, candidate_id)
    body_v1 = "metric,value\n" + "".join(f"row_{i},{i}\n" for i in range(215))
    body_v2 = "metric,value\n" + "".join(f"row_{i},{i + 100}\n" for i in range(215))

    first = upload(
        client, path, workspace(client, path), body_v1,
        filename="metrics.csv", key="ux5-dev18-csv-v1",
    )
    assert first.status_code == 201, first.text
    v1 = first.json()["versions"][0]
    original_signal = v1["channel_texts"][0]["body"]
    updated_signal = "方向調整：中性轉保守\n目標價由 100 調整為 82\n風險：毛利率下滑"

    revised = client.post(
        f"{path}/research-versions",
        headers={
            **auth("analyst"),
            "If-Match": first.headers["etag"],
            "Idempotency-Key": "ux5-dev18-csv-v2",
        },
        json={
            "filename": "metrics.csv",
            "content": body_v2,
            "base_version_id": v1["id"],
            "change_summary": "更新 CSV 數據與多行對客訊號",
            "signal_text": updated_signal,
        },
    )
    assert revised.status_code == 201, revised.text
    comparison = revised.json()["comparison"]
    assert comparison["truncated"] is True
    assert len(comparison["lines"]) == 200
    assert comparison["change_count"] == 3 + 215

    lines = comparison["lines"]
    # Signal lines must appear first so truncation never hides client-facing changes.
    signal_rows = lines[:3]
    assert signal_rows[0]["before"] and original_signal in signal_rows[0]["before"]
    assert signal_rows[0]["after"] and "方向調整：中性轉保守" in signal_rows[0]["after"]
    assert signal_rows[0]["changed_numbers"] is False
    assert signal_rows[0]["classification"] == "text"
    assert signal_rows[1]["before"] is None and signal_rows[1]["after"] and "100" in signal_rows[1]["after"]
    assert signal_rows[1]["changed_numbers"] is True and signal_rows[1]["classification"] == "text"
    assert signal_rows[2]["before"] is None and signal_rows[2]["after"] and "風險：毛利率下滑" in signal_rows[2]["after"]
    assert signal_rows[2]["changed_numbers"] is False and signal_rows[2]["classification"] == "text"

    # CSV body rows follow with classification == "table" and disjoint line keys.
    assert all(row["classification"] == "table" for row in lines[3:])
    keys = [(row["before_line"], row["after_line"]) for row in lines]
    assert len(keys) == len(set(keys))
    body_line_count = len(body_v1.splitlines())
    assert all(
        (row["before_line"] is None or row["before_line"] > body_line_count)
        and (row["after_line"] is None or row["after_line"] > body_line_count)
        for row in signal_rows
    )

    # publication-scope reuses report_asset_id while updating signal_text.
    v2 = revised.json()["versions"][0]
    pro = review(client, path, v2, "approve", key="ux5-dev18-scope-pro")
    assert pro.status_code == 201, pro.text
    comp = review(
        client, path, pro.json()["versions"][0], "approve",
        actor="compliance-reviewer", kind="compliance", key="ux5-dev18-scope-comp",
    )
    assert comp.status_code == 201, comp.text
    formal_signal = "正式發布訊號：維持減持，目標價 80"
    now = utc_now()
    scoped = client.post(
        f"{path}/research-versions/{v2['id']}/publication-scope",
        headers={
            **auth("analyst"),
            "If-Match": comp.headers["etag"],
            "Idempotency-Key": "ux5-dev18-scope-confirm",
        },
        json={
            "action": "entry",
            "rationale": "核對訊號變更後確認正式發布範圍",
            "signal_text": formal_signal,
            "template_version": "syn-g3-v1",
            "audience_policy": {
                "policy_id": str(uuid4()),
                "policy_version": "syn-g3-v1",
                "service_codes": ["SYNTHETIC_RESEARCH"],
                "restriction_policy_version": "syn-g3-v1",
            },
            "valid_from": iso(now),
            "valid_until": iso(now + timedelta(days=3)),
        },
    )
    assert scoped.status_code == 201, scoped.text
    formal = scoped.json()["versions"][0]
    assert formal["artifact"]["id"] == v2["artifact"]["id"]
    scope_diff = scoped.json()["comparison"]
    assert scope_diff["before_sha256"] == v2["report_content_sha256"]
    assert scope_diff["after_sha256"] == formal["report_content_sha256"]
    assert scope_diff["change_count"] == 3
    assert any(row["after"] and formal_signal in row["after"] and row["changed_numbers"] is True for row in scope_diff["lines"])

    queried = workspace(
        client, path,
        version_id=formal["id"],
        compare_from_asset_id=v2["artifact"]["id"],
    )
    assert queried.status_code == 200, queried.text
    assert queried.json()["comparison"] == scope_diff


def test_g3_negative_guards_unauthorized_stale_and_idempotency(platform):
    """Unauthorized callers, stale versions, and duplicate/conflicting keys are handled safely."""
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world)
    content = "負向驗證固定本文。\n"
    first = upload(client, path, workspace(client, path), content, key="ux5-dev18-neg-v1")
    assert first.status_code == 201, first.text
    v1 = first.json()["versions"][0]
    secret_signal = "敏感方向訊號：目標價 135 轉 105"
    payload = {
        "filename": "neg.md",
        "content": content,
        "base_version_id": v1["id"],
        "change_summary": "負向測試訊號變更",
        "signal_text": secret_signal,
    }
    url = f"{path}/research-versions"

    # Unauthorized callers on upload and workbench.
    for actor, upload_status in (("analyst-2", 404), ("analyst-reviewer", 403), ("platform-admin", 403)):
        denied = client.post(
            url,
            headers={**auth(actor), "If-Match": first.headers["etag"], "Idempotency-Key": f"ux5-dev18-denied-{actor}"},
            json=payload,
        )
        assert denied.status_code == upload_status, f"{actor}: {denied.status_code} {denied.text}"
        assert secret_signal not in denied.text
    assert workspace(client, path, "analyst-2").status_code == 404
    assert workspace(client, path, "platform-admin").status_code == 403

    # First valid signal-only upload establishes v2 and ETag progression.
    headers = {**auth("analyst"), "If-Match": first.headers["etag"], "Idempotency-Key": "ux5-dev18-neg-v2"}
    created = client.post(url, headers=headers, json=payload)
    assert created.status_code == 201, created.text
    assert created.headers["idempotency-replayed"] == "false"
    m07_after_v2 = world.modules["M07"].repository.snapshot()
    assets_after_v2 = set(world.assets)

    # Exact replay with same Idempotency-Key returns original receipt without side effects.
    replayed = client.post(url, headers=headers, json=payload)
    assert replayed.status_code == 201, replayed.text
    assert replayed.headers["idempotency-replayed"] == "true"
    assert replayed.headers["etag"] == created.headers["etag"]
    assert replayed.json() == created.json()
    assert world.modules["M07"].repository.snapshot() == m07_after_v2
    assert set(world.assets) == assets_after_v2

    # Same Idempotency-Key with altered signal_text conflicts cleanly.
    conflict = client.post(url, headers=headers, json={**payload, "signal_text": "另一個訊號內容"})
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["code"] == "RESEARCH_IDEMPOTENCY_CONFLICT"
    assert world.modules["M07"].repository.snapshot() == m07_after_v2
    assert set(world.assets) == assets_after_v2

    # Stale If-Match returns 412; fresh If-Match with stale base_version_id returns 409.
    stale_etag = client.post(
        url,
        headers={**auth("analyst"), "If-Match": first.headers["etag"], "Idempotency-Key": "ux5-dev18-stale-etag"},
        json={**payload, "signal_text": "過期版次更新"},
    )
    assert stale_etag.status_code == 412, stale_etag.text
    assert stale_etag.json()["code"] == "RESEARCH_VERSION_STALE"

    stale_base = client.post(
        url,
        headers={**auth("analyst"), "If-Match": created.headers["etag"], "Idempotency-Key": "ux5-dev18-stale-base"},
        json={**payload, "signal_text": "過期基底更新"},
    )
    assert stale_base.status_code == 409, stale_base.text
    assert stale_base.json()["code"] == "RESEARCH_BASE_MISMATCH"
    assert world.modules["M07"].repository.snapshot() == m07_after_v2
    assert set(world.assets) == assets_after_v2


def test_g3_signal_only_revision_preserves_source_prior_versions_and_signed_evidence(platform):
    """Signal-only revision after signing keeps source, v1, signature evidence and publication immutable."""
    client, world = platform
    path, _case_id, _cand_id, published = make_case(client, world, signed=True)
    initial = workspace(client, path)
    assert initial.status_code == 200, initial.text
    v1 = initial.json()["versions"][0]
    assert v1["id"] == published["report_version_id"] and v1["state"] == "signed"

    source_asset_id = initial.json()["source_artifact"]["id"]
    source_bytes_before = client.get(f"{path}/research-artifacts/{source_asset_id}", headers=auth("analyst")).content
    v1_bytes_before = client.get(f"{path}/research-artifacts/{v1['artifact']['id']}", headers=auth("analyst")).content
    m07_before = world.modules["M07"].repository.snapshot()
    m08_before = world.modules["M08"].repository.snapshot()
    v1_record_before = m07_before.versions[(world.tenant_id, v1["id"])]
    pub_before = client.get(f"{API}/publications/{published['publication_id']}", headers=auth("analyst")).json()

    updated_signal = "簽後另存訊號修訂：目標價 150 下修至 110，須重跑覆核與簽署"
    amended = client.post(
        f"{path}/research-versions",
        headers={
            **auth("analyst"),
            "If-Match": initial.headers["etag"],
            "Idempotency-Key": "ux5-dev18-after-sign-v2",
        },
        json={
            "filename": "signed-followup.md",
            "content": v1_bytes_before.decode("utf-8"),
            "base_version_id": v1["id"],
            "change_summary": "簽後另存僅調整對客訊號之新草稿",
            "signal_text": updated_signal,
        },
    )
    assert amended.status_code == 201, amended.text
    v2, intact_v1 = amended.json()["versions"]
    assert v2["version_number"] == 2 and v2["state"] == "draft"
    assert v2["publication_scope_pending"] is True and v2["reviews"] == []
    assert intact_v1 == v1

    comparison = amended.json()["comparison"]
    assert comparison["before_sha256"] == v1["report_content_sha256"]
    assert comparison["after_sha256"] == v2["report_content_sha256"]
    assert comparison["change_count"] > 0
    assert any(row["after"] and updated_signal in row["after"] and row["changed_numbers"] is True for row in comparison["lines"])

    # Original source, v1 bytes, signed record, signature requests and publication stay unchanged.
    assert client.get(f"{path}/research-artifacts/{source_asset_id}", headers=auth("analyst")).content == source_bytes_before
    assert client.get(f"{path}/research-artifacts/{v1['artifact']['id']}", headers=auth("analyst")).content == v1_bytes_before
    m07_after = world.modules["M07"].repository.snapshot()
    m08_after = world.modules["M08"].repository.snapshot()
    v1_record_after = m07_after.versions[(world.tenant_id, v1["id"])]
    assert v1_record_after.status == v1_record_before.status == "signed"
    assert v1_record_after.signed_at == v1_record_before.signed_at
    assert v1_record_after.signed_file_sha256 == v1_record_before.signed_file_sha256
    assert v1_record_after.bundle_manifest_sha256 == v1_record_before.bundle_manifest_sha256
    assert v1_record_after.channel_texts == v1_record_before.channel_texts
    assert m07_after.signature_requests == m07_before.signature_requests
    assert m08_after.publications == m08_before.publications
    assert client.get(f"{API}/publications/{published['publication_id']}", headers=auth("analyst")).json() == pub_before
