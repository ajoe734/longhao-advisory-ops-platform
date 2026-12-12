"""UX4-CATALOG acceptance probes against the composed application boundary.

The Pantheon source is deliberately synthetic, but the probe uses the actual
signed ingress route, role-derived principal resolution, public-member route
and review command router.  It must not be replaced by a direct store fixture.

Regression evidence for this candidate:

| Finding / acceptance | Trigger against `fe16886` | Repair boundary | Verification |
| --- | --- | --- | --- |
| Member sees only approved listing | The normal `member` route returned 403 because M05 rejected a customer principal before resource authorization. | M05 `ActorContext` accepts the trusted `customer` principal; `list_public` still requires its `member` role. | `test_catalog_full_http_review_history_and_pause_flow` and `test_catalog_quarantines_unverified_or_unattributed_model_snapshots`. |
| Pause, role evidence and old snapshot safety | A compliance supervisor pause was recorded as product work; a paused v2 fell back to public approved v1. | Catalog review role resolution is deterministic; public projection fences a lineage where pause is at or after its latest approval. | `test_catalog_full_http_review_history_and_pause_flow`. |
| UI asset delivery | The new feature did not import its own stylesheet. | Catalog feature entrypoint imports `styles.css`. | `test_catalog_feature_registers_its_style_entrypoint`. |

This file deliberately does not certify the external Pantheon provider: it
exercises the local signed-adapter contract only.
"""
from __future__ import annotations

from hashlib import sha256
import hmac
import json
from time import time
from typing import Any
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from modules.pantheon_intake.plugin import (
    SYNTHETIC_PANTHEON_KEY_ID,
    SYNTHETIC_PANTHEON_SECRET,
)


def _source_ref(kind: str, suffix: str) -> dict[str, str]:
    return {
        "system": "pantheon",
        "external_id": f"pantheon-{kind}-{suffix}",
        "kind": kind,
        "version": "synthetic-v1",
    }


def catalog_snapshot(event_id: str, *, source_version: int, label: str = "平衡模型", verified: bool = True) -> dict[str, Any]:
    """A complete model-only source snapshot; individual tests mutate it for negatives."""
    return {
        "external_event_id": event_id,
        "external_version": source_version,
        "source_occurred_at": "2026-12-11T09:00:00Z",
        "legal_entity": {
            "external_id": "pantheon-legal-entity-001",
            "legal_name": "Pantheon 投資公司（合成）",
            "jurisdiction": "TW",
            "source_ref": _source_ref("legal_entity", "001"),
        },
        "pool": {
            "external_id": "pantheon-model-pool-001",
            "capital_owner": "pantheon_investment_company",
            "member_assets_included": False,
            "source_ref": _source_ref("pool", "001"),
        },
        "agent": {
            "external_id": "pantheon-agent-001",
            "source_ref": _source_ref("agent", "001"),
        },
        "portfolio": {
            "external_id": "pantheon-model-portfolio-001",
            "display_name": label,
            "strategy_category": "balanced",
            "market": "TW",
            "portfolio_kind": "model",
            "source_ref": _source_ref("portfolio", "001"),
        },
        "risk_snapshot": {
            "as_of": "2026-12-10T00:00:00Z",
            "risk_level": "moderate",
            "source_ref": _source_ref("risk_snapshot", f"{source_version}"),
        },
        "performance_snapshot": {
            "as_of": "2026-12-10T00:00:00Z",
            "period_start": "2026-01-01T00:00:00Z",
            "period_end": "2026-12-10T00:00:00Z",
            "return_bps": 375,
            "verified": verified,
            "source_ref": _source_ref("performance_snapshot", f"{source_version}"),
        },
        "client_description": {
            "version": f"description-v{source_version}",
            "risk_disclosure_version": "risk-disclosure-v1",
            "text": "合成對客說明；會員自行決定是否採納並自行下單。",
        },
    }


@pytest.fixture
def client():
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test", synthetic_providers=True, allow_missing_modules=True)
    )
    statuses = {row.module_id: row.status for row in runtime.module_statuses}
    assert statuses["M05"] == "loaded"
    with TestClient(create_app(runtime)) as test_client:
        yield test_client


def ingest(client, payload: dict[str, Any], nonce: str):
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    timestamp = str(int(time()))
    material = f"{timestamp}\n{nonce}\nPOST\n/api/v1/catalog/intake\n{sha256(raw).hexdigest()}".encode("utf-8")
    signature = hmac.new(SYNTHETIC_PANTHEON_SECRET, material, sha256).hexdigest()
    return client.post(
        "/api/v1/catalog/intake",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "Idempotency-Key": f"catalog-ingest-{nonce}",
            "X-Integration-Key-Id": SYNTHETIC_PANTHEON_KEY_ID,
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Nonce": nonce,
            "X-Webhook-Signature": signature,
        },
    )


def review(client, record_id: str, version: int, identity: str, action: str, suffix: str):
    return client.post(
        f"/api/v1/catalog/portfolios/{record_id}/reviews",
        json={
            "action": action,
            "reason_code": f"ux4_catalog_{action}",
            "evidence_ref": f"synthetic://catalog-evidence/{suffix}",
        },
        headers={
            "Authorization": f"Bearer synthetic-{identity}",
            "Idempotency-Key": f"catalog-review-{suffix}",
            "If-Match": f'"{version}"',
        },
    )


def test_catalog_full_http_review_history_and_pause_flow(client):
    """UC-02: an approved version survives pending revision, but pause removes it from members."""
    first = ingest(client, catalog_snapshot("00000000-0000-0000-0000-000000000501", source_version=1), "catalog-v1")
    assert first.status_code == 202
    record_v1 = first.json()
    record_id = record_v1["id"]
    assert record_v1["listing_state"] == "pending_product"

    # A signed-in member uses the customer route and cannot see an unreviewed source receipt.
    member = client.get("/api/v1/member/catalog/portfolios", headers={"Authorization": "Bearer synthetic-member-a"})
    assert member.status_code == 200
    assert member.json()["items"] == []

    # Review responsibilities are enforced server-side; research cannot skip product review.
    skipped = review(client, record_id, 1, "research-supervisor", "product_verified", "skip-product")
    assert skipped.status_code == 403

    product = review(client, record_id, 1, "product-operator", "product_verified", "product-v1")
    assert product.status_code == 200
    research = review(client, record_id, 2, "research-supervisor", "research_verified", "research-v1")
    assert research.status_code == 200
    approved = review(client, record_id, 3, "compliance-reviewer", "compliance_approved", "compliance-v1")
    assert approved.status_code == 200
    assert approved.json()["listing_state"] == "approved"

    public_v1 = client.get("/api/v1/member/catalog/portfolios", headers={"Authorization": "Bearer synthetic-member-a"})
    assert public_v1.status_code == 200
    assert [item["listing_version"] for item in public_v1.json()["items"]] == [1]
    assert {"source_refs", "reviews", "integrity_codes", "listing_state", "tenant_id"}.isdisjoint(public_v1.json()["items"][0])

    second = ingest(
        client,
        catalog_snapshot("00000000-0000-0000-0000-000000000502", source_version=2, label="平衡模型（更新）"),
        "catalog-v2",
    )
    assert second.status_code == 202
    record_v2 = second.json()
    assert record_v2["snapshot_version"] == 2

    # A new Pantheon source is retained but cannot overwrite the already-approved client version.
    still_v1 = client.get("/api/v1/member/catalog/portfolios", headers={"Authorization": "Bearer synthetic-member-a"})
    assert [item["listing_version"] for item in still_v1.json()["items"]] == [1]
    history = client.get(f"/api/v1/catalog/portfolios/{record_v2['id']}/history", headers={"Authorization": "Bearer synthetic-product-operator"})
    assert history.status_code == 200
    assert [item["snapshot_version"] for item in history.json()["items"]] == [2, 1]
    assert history.json()["items"][1]["portfolio_name"] == "平衡模型"

    assert review(client, record_v2["id"], 1, "product-operator", "product_verified", "product-v2").status_code == 200
    assert review(client, record_v2["id"], 2, "research-supervisor", "research_verified", "research-v2").status_code == 200
    approved_v2 = review(client, record_v2["id"], 3, "compliance-reviewer", "compliance_approved", "compliance-v2")
    assert approved_v2.status_code == 200
    public_v2 = client.get("/api/v1/member/catalog/portfolios", headers={"Authorization": "Bearer synthetic-member-a"})
    assert [(item["listing_version"], item["portfolio_name"]) for item in public_v2.json()["items"]] == [(2, "平衡模型（更新）")]

    paused = review(client, record_v2["id"], 4, "compliance-supervisor", "pause", "pause-v2")
    assert paused.status_code == 200
    assert paused.json()["reviews"][-1]["role"] == "compliance_supervisor"
    paused_public = client.get("/api/v1/member/catalog/portfolios", headers={"Authorization": "Bearer synthetic-member-a"})
    assert paused_public.status_code == 200
    assert paused_public.json()["items"] == []


def test_catalog_quarantines_unverified_or_unattributed_model_snapshots(client):
    payload = catalog_snapshot("00000000-0000-0000-0000-000000000503", source_version=1, verified=False)
    payload["agent"].pop("source_ref")
    payload["pool"]["member_assets_included"] = True
    response = ingest(client, payload, "catalog-quarantine")

    assert response.status_code == 202
    record = response.json()
    assert record["listing_state"] == "quarantined"
    assert set(record["integrity_codes"]) >= {
        "missing_or_invalid_agent_source",
        "performance_not_verified",
        "model_member_funds_mixed",
    }
    assert record["allowed_actions"] == []

    # The member route returns no unverified or mixed-fund snapshot, while customer identities cannot read staff detail.
    public = client.get("/api/v1/member/catalog/portfolios", headers={"Authorization": "Bearer synthetic-member-a"})
    assert public.status_code == 200
    assert public.json()["items"] == []
    staff_detail = client.get(f"/api/v1/catalog/portfolios/{record['id']}", headers={"Authorization": "Bearer synthetic-member-a"})
    assert staff_detail.status_code == 403


def test_catalog_feature_registers_its_style_entrypoint():
    root = PlatformConfig().manifest_path.parents[1]
    feature_entry = root / "apps/admin/src/features/catalog/index.ts"
    assert 'import "./styles.css";' in feature_entry.read_text(encoding="utf-8")

