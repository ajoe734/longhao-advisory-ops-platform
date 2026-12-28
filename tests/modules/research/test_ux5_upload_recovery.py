"""UC-06-B through the workbench HTTP routes and synthetic M06/M07 storage."""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps/api/src"))

from qa.test_ux_v4_research import auth, make_case, platform, upload, workspace


@pytest.fixture
def revision(platform):
    client, world = platform
    path, *_ = make_case(client, world)
    first = upload(client, path, workspace(client, path), "原稿\r\n配置 5%\r\n")
    assert first.status_code == 201
    base = first.json()["versions"][0]
    body = {
        "filename": "外部編修.md", "content": "修訂稿\r\n配置 8%\r\n補充風險依據。\r\n",
        "base_version_id": base["id"], "change_summary": "修正配置並補入風險來源",
        "signal_text": base["channel_texts"][0]["body"],
    }
    headers = {**auth("analyst"), "If-Match": first.headers["etag"], "Idempotency-Key": "ux5-upload-recovery"}
    return client, world, path, first.json(), body, headers


def test_invalid_unchanged_and_stale_do_not_create_versions(revision):
    client, world, path, first, body, headers = revision
    url = path + "/research-versions"
    # The same valid payload is used below. Only the UTF-8 encoding is corrupted here.
    raw = json.dumps(body, ensure_ascii=False).encode().replace("修訂稿".encode(), b"\xff")
    invalid = client.post(url, headers={**headers, "Content-Type": "application/json"}, content=raw)
    assert invalid.status_code == 422 and invalid.json()["code"] == "RESEARCH_INPUT_INVALID"
    same = client.post(url, headers=headers, json={**body, "content": first["preview"]})
    assert same.status_code == 409 and same.json()["code"] == "RESEARCH_UNCHANGED"
    assert workspace(client, path).json() == first

    # A change to the client signal alone is material even with identical file bytes.
    other = client.post(url, headers={**headers, "Idempotency-Key": "other-editor"},
                        json={**body, "content": first["preview"], "signal_text": "調整適用範圍"})
    assert other.status_code == 201
    stale = client.post(url, headers=headers, json=body)
    assert stale.status_code == 412 and stale.json()["code"] == "RESEARCH_VERSION_STALE"
    mismatch = client.post(url, headers={**headers, "If-Match": other.headers["etag"]}, json=body)
    assert mismatch.status_code == 409 and mismatch.json()["code"] == "RESEARCH_BASE_MISMATCH"
    assert workspace(client, path).json() == other.json()
    assert len(world.modules["M07"].repository.snapshot().versions) == 2


def test_lost_response_recovers_original_receipt_and_complete_comparison(revision):
    client, world, path, first, body, headers = revision
    url = path + "/research-versions"
    body["content"] += "".join(f"數值 {i}\n" for i in range(210)) + "最末行"
    original = client.post(url, json=body, headers=headers)
    assert original.status_code == 201 and original.headers["idempotency-replayed"] == "false"
    committed = world.modules["M07"].repository.snapshot()
    assert len(committed.versions) == 2
    assets = set(world.assets)

    # Simulate a discarded reply. Only the original request is available to the caller.
    recovered = client.post(url, json=body, headers=headers)
    assert recovered.status_code == 201 and recovered.headers["idempotency-replayed"] == "true"
    assert recovered.headers["etag"] == original.headers["etag"]
    assert recovered.json() == original.json()
    conflict = client.post(url, json={**body, "change_summary": "另一筆"}, headers=headers)
    assert conflict.status_code == 409 and conflict.json()["code"] == "RESEARCH_IDEMPOTENCY_CONFLICT"
    assert set(world.assets) == assets
    assert world.modules["M07"].repository.snapshot() == committed

    new, old = recovered.json()["versions"]
    assert old == first["versions"][0]
    assert new["change_summary"] == body["change_summary"] and new["reviews"] == []
    assert new["publication_scope_pending"] and new["version_number"] == 2
    compared = workspace(client, path, version_id=new["id"], compare_from_asset_id=old["artifact"]["id"]).json()
    assert compared["preview"] == body["content"]
    assert compared["comparison"]["truncated"]
    assert compared["comparison"]["before_sha256"] == old["report_content_sha256"]
    assert compared["comparison"]["after_sha256"] == sha256(body["content"].encode()).hexdigest()
    assert any(row["changed_numbers"] for row in compared["comparison"]["lines"])
    assert workspace(client, path, version_id=old["id"]).json()["preview"] == first["preview"]
    for version, text in ((old, first["preview"]), (new, body["content"])):
        downloaded = client.get(path + "/research-artifacts/" + version["artifact"]["id"], headers=auth("analyst"))
        assert downloaded.content == text.encode()

    # Recovering v2 after a later edit returns its receipt without rolling back v3.
    latest = upload(client, path, original, "更新後的完整稿", base=new["id"])
    assert latest.status_code == 201
    later = client.post(url, json=body, headers=headers)
    assert later.headers["idempotency-replayed"] == "true" and later.json() == original.json()
    assert workspace(client, path).json() == latest.json()
    assert len(world.modules["M07"].repository.snapshot().versions) == 3


def test_recovery_reauthorizes_actor_and_all_compared_files(revision, monkeypatch):
    client, world, path, first, body, headers = revision
    url = path + "/research-versions"
    result = client.post(url, json=body, headers=headers)
    assert result.status_code == 201
    for actor, status in (("analyst-2", 404), ("analyst-reviewer", 403), ("platform-admin", 403)):
        denied = client.post(url, json=body, headers={**headers, **auth(actor)})
        assert denied.status_code == status and body["content"] not in denied.text
    assert workspace(client, path, "analyst-2", version_id=body["base_version_id"]).status_code == 404
    assert workspace(client, path, compare_from_asset_id=str(uuid4())).status_code == 404

    # A once shared artifact can leave the shared research scope before recovery.
    # Neither the preview nor the old comparison lines may leak via the receipt.
    for version in result.json()["versions"]:
        asset_id = version["artifact"]["id"]
        with monkeypatch.context() as patch:
            private = replace(world.assets[asset_id], customer_id=str(uuid4()), classification="customer_confidential")
            patch.setitem(world.assets, asset_id, private)
            assert workspace(client, path, compare_from_asset_id=asset_id).status_code == 404
            assert client.get(path + "/research-artifacts/" + asset_id, headers=auth("analyst")).status_code == 404
            denied = client.post(url, json=body, headers=headers)
            assert denied.status_code == 404
            assert first["preview"] not in denied.text and body["change_summary"] not in denied.text
    assert client.post(url, json=body, headers=headers).headers["idempotency-replayed"] == "true"
    assert len(world.modules["M07"].repository.snapshot().versions) == 2


def test_foreign_base_with_current_etag_preserves_both_cases_and_all_files(revision):
    client, world, path, first, body, headers = revision
    other_path, *_ = make_case(client, world, instrument="2317")
    other = upload(client, other_path, workspace(client, other_path), "另一案原稿", instrument="2317")
    assert other.status_code == 201
    foreign = other.json()["versions"][0]
    before = world.modules["M07"].repository.snapshot()
    assets = set(world.assets)
    url = path + "/research-versions"
    denied = client.post(url, headers=headers, json={**body, "base_version_id": foreign["id"]})
    assert denied.status_code == 409 and denied.json()["code"] == "RESEARCH_BASE_MISMATCH"
    assert world.modules["M07"].repository.snapshot() == before
    assert set(world.assets) == assets
    assert workspace(client, path).json() == first

    # Correct only the base. The refused attempt must not consume the upload key.
    accepted = client.post(url, headers=headers, json=body)
    assert accepted.status_code == 201
    current, previous = accepted.json()["versions"]
    assert previous == first["versions"][0]
    assert current["reviews"] == [] and current["publication_scope_pending"]
    assert workspace(client, other_path).json() == other.json()
    for case, version, content in (
        (path, previous, first["preview"]), (path, current, body["content"]), (other_path, foreign, "另一案原稿"),
    ):
        artifact = version["artifact"]
        response = client.get(f"{case}/research-artifacts/{artifact['id']}", headers=auth("analyst"))
        assert response.status_code == 200 and response.content == content.encode()
        assert sha256(response.content).hexdigest() == artifact["sha256"] == version["report_content_sha256"]
