"""UX5-RESEARCH-DEV-18: pre-fix reproduction and boundary tests for G3.

Calls the mounted FastAPI research workbench HTTP routes and synthetic M06/M07/M08
stores only. Repository snapshots are read-only assertions.
"""
from __future__ import annotations

from qa.test_ux_v4_research import auth, make_case, platform, upload, workspace


def test_g3_signal_only_revision_comparison_surfaces_channel_text_changes(platform):
    """Formal HTTP reproduction: changing only signal_text must appear in comparison."""
    client, world = platform
    path, _case_id, _cand_id, _ = make_case(client, world)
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
