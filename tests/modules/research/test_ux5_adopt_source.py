"""Synthetic UC06-A through the mounted FastAPI workbench and M07."""
import json
from dataclasses import replace
from datetime import timedelta

from qa.test_ux_v4_research import auth, make_case, platform, review, workspace


def adoption(snapshot):
    source = snapshot.json().get("adoption")
    return {
        "source_digest": source["digest"] if source else "0" * 64,
        "title": "合成研究", "instrument": {"market": "TWSE", "instrument_code": "2330", "instrument_type": "equity"},
        "signal_text": "維持配置", "risks": "價格波動", "audience": "合成研究訂戶",
        "source_confirmed": True, "recommendation_confirmed": True,
        "risks_confirmed": True, "audience_confirmed": True,
    }


def headers(snapshot):
    return {**auth("analyst"), "If-Match": snapshot.headers["etag"], "Idempotency-Key": "adopt-source-01"}


def test_adoption(platform):
    client, world = platform
    path, _, candidate_id, _ = make_case(client, world)
    before = workspace(client, path)
    assert before.json()["preview"] and before.json()["report"] is None
    url = path + "/research-versions/adopt-source"
    body, request = adoption(before), headers(before)
    result = client.post(url, headers=request, json=body)
    assert result.status_code == 201, result.text
    assert result.json()["preview"] == before.json()["preview"]
    version, = result.json()["versions"]
    assert version["state"] == "draft" and version["publication_scope_pending"]
    assert not version["reviews"] and not result.json()["allowed_publication_scope"]
    state = world.modules["M07"].repository.snapshot()
    stored = state.versions[world.tenant_id, version["id"]]
    assert stored.source_candidate_id == candidate_id
    assert stored.report_asset_id == before.json()["source_artifact"]["id"]
    assert stored.report_content_sha256 == before.json()["source_artifact"]["sha256"]
