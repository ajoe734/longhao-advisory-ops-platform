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

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
from time import time
from typing import Any
from uuid import uuid4
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION, VerifiedCompanyApproval
from modules.pantheon_intake.plugin import (
    SYNTHETIC_PANTHEON_KEY_ID,
    SYNTHETIC_PANTHEON_SECRET,
)


class ApprovedCatalogAuthority:
    """Explicit company approval for this test's member-display positive path."""

    def __init__(self):
        now = datetime.now(timezone.utc)
        self.approval = VerifiedCompanyApproval(
            uuid4(), SYNTHETIC_TENANT_ID, MODEL_SIGNAL_SUBSCRIPTION, 1,
            frozenset({CUSTOMER_DISPLAY}), "a" * 64,
            now - timedelta(hours=1), now + timedelta(hours=1),
        )

    def current(self, tenant_id, capability):
        if tenant_id == SYNTHETIC_TENANT_ID and capability == MODEL_SIGNAL_SUBSCRIPTION:
            return self.approval
        return None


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
            "fee_basis": "合成費用口徑：扣除管理費後",
            "trade_evidence_ref": f"synthetic://trades/pantheon-model-portfolio-001-v{source_version}",
            "source_ref": _source_ref("performance_snapshot", f"{source_version}"),
        },
        "client_description": {
            "version": f"description-v{source_version}",
            "risk_disclosure_version": "risk-disclosure-v1",
            "text": "合成對客說明；會員自行決定是否採納並自行下單。",
        },
        "display_rights": {
            "evidence_ref": "synthetic://display-rights/pantheon-model-portfolio-001",
            "source_ref": _source_ref("display_rights", "001"),
        },
    }


@pytest.fixture
def client():
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test", synthetic_providers=True, allow_missing_modules=True),
        company_approvals=ApprovedCatalogAuthority(),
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


def check_sync(client, row, key):
    response = client.post(f"/api/v1/catalog/portfolios/{row['id']}/sync-checks", json={}, headers={
        "Authorization": "Bearer synthetic-product-operator",
        "If-Match": f'"{row["version"]}"', "Idempotency-Key": key,
    })
    assert response.status_code == 200, response.text
    return response.json()


def acknowledge(client, row):
    from longhao_platform.synthetic_world import existing_world

    sync = existing_world(client.app.state.runtime).service("M05", "catalog_sync")
    sync.acknowledge(row["id"], row["reviews"][-1]["id"])
    result = check_sync(client, row, uuid4().hex)
    assert result["customer_visible"] is True
    return result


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

    assert approved.json()["customer_visible"] is False
    key = uuid4().hex
    waiting = check_sync(client, approved.json(), key)
    assert waiting["sync_check"] == {"result": "unknown", "reason": "no_receipt"}
    assert waiting["customer_visible"] is False
    assert client.get("/api/v1/member/catalog/portfolios", headers={
        "Authorization": "Bearer synthetic-member-a"}).json()["items"] == []
    acknowledge(client, approved.json())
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
    visible = acknowledge(client, approved_v2.json())
    public_v2 = client.get("/api/v1/member/catalog/portfolios", headers={"Authorization": "Bearer synthetic-member-a"})
    assert [(item["listing_version"], item["portfolio_name"]) for item in public_v2.json()["items"]] == [(2, "平衡模型（更新）")]

    paused = review(client, record_v2["id"], visible["version"], "compliance-supervisor", "pause", "pause-v2")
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


@pytest.mark.parametrize(("entity", "field", "code"), [
    ("performance_snapshot", "fee_basis", "missing_performance_fee_basis"),
    ("performance_snapshot", "trade_evidence_ref", "missing_performance_trade_evidence_ref"),
    ("display_rights", None, "missing_display_rights"),
])
def test_catalog_refuses_review_while_any_source_evidence_is_missing(client, entity, field, code):
    """UC-02-A: each missing item is named and the revision cannot be submitted for review."""
    payload = catalog_snapshot(str(uuid4()), source_version=1)
    if field is None:
        del payload[entity]
    else:
        del payload[entity][field]
    response = ingest(client, payload, uuid4().hex)

    assert response.status_code == 202, response.text
    record = response.json()
    assert (record["listing_state"], record["integrity_codes"]) == ("quarantined", [code])
    assert record["allowed_actions"] == []
    refused = review(client, record["id"], 1, "product-operator", "product_verified", uuid4().hex)
    assert (refused.status_code, refused.json()["code"]) == (409, "catalog_snapshot_quarantined")
    public = client.get("/api/v1/member/catalog/portfolios", headers={"Authorization": "Bearer synthetic-member-a"})
    assert public.json()["items"] == []

    # Supplying the evidence is a new source revision; the incomplete one is kept as received.
    complete = ingest(client, catalog_snapshot(str(uuid4()), source_version=2), uuid4().hex).json()
    assert (complete["listing_state"], complete["integrity_codes"]) == ("pending_product", [])
    accepted = review(client, complete["id"], 1, "product-operator", "product_verified", uuid4().hex)
    assert accepted.status_code == 200, accepted.text


@pytest.mark.parametrize("stop_action", ["pause", "request_changes"])
def test_active_listing_stop_never_restores_an_older_approval(client, stop_action):
    def snapshot(version):
        response = ingest(client, catalog_snapshot(str(uuid4()), source_version=version), uuid4().hex)
        assert response.status_code == 202, response.text
        return response.json()

    def act(record, version, actor, action):
        response = review(client, record["id"], version, actor, action, uuid4().hex)
        assert response.status_code == 200, response.text
        return response.json()

    def approve(record):
        act(record, 1, "product-operator", "product_verified")
        act(record, 2, "research-supervisor", "research_verified")
        return acknowledge(client, act(record, 3, "compliance-reviewer", "compliance_approved"))

    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY

    def get(path, actor):
        response = client.get(path, headers={"Authorization": PERSONAS_BY_KEY[actor].authorization})
        assert response.status_code == 200, response.text
        return response.json()["items"]

    public = "/api/v1/member/catalog/portfolios"
    first, second = snapshot(1), snapshot(2)
    approve(first)
    assert [row["listing_version"] for row in get(public, "member-a")] == [1]
    visible = approve(second)
    assert [row["listing_version"] for row in get(public, "member-a")] == [2]

    draft = snapshot(3)
    act(draft, 1, "product-operator", "request_changes")
    assert [row["listing_version"] for row in get(public, "member-a")] == [2]

    stopped = act(second, visible["version"], "compliance-supervisor", stop_action)
    assert stopped["published_listing_version"] is None
    assert get(public, "member-a") == []
    history = get(f"/api/v1/catalog/portfolios/{second['id']}/history", "product-operator")
    assert [row["snapshot_version"] for row in history] == [3, 2, 1]
    assert all(row["published_listing_version"] is None for row in history)
    fourth = snapshot(4)
    approve(fourth)
    assert [row["listing_version"] for row in get(public, "member-a")] == [4]


def test_signed_source_order_and_utc_snapshot_ranges(client):
    high = catalog_snapshot(str(uuid4()), source_version=5)
    invalid = catalog_snapshot(str(uuid4()), source_version=50, verified=False)
    wrong = ingest(client, invalid, uuid4().hex)
    assert wrong.status_code == 202 and wrong.json()["listing_state"] == "quarantined"
    high["risk_snapshot"]["as_of"] = "2026-12-10T08:00:00+08:00"
    usable = ingest(client, high, uuid4().hex)
    assert usable.status_code == 202 and usable.json()["listing_state"] == "pending_product"
    assert usable.json()["snapshot_version"] == 5

    older = ingest(client, catalog_snapshot(str(uuid4()), source_version=4), uuid4().hex)
    assert older.status_code == 202 and "source_version_stale" in older.json()["integrity_codes"]

    malformed = catalog_snapshot(str(uuid4()), source_version=6)
    malformed["risk_snapshot"]["source_ref"].pop("kind")
    malformed["performance_snapshot"]["period_start"] = "2026-12-10T09:00:00+08:00"
    received = ingest(client, malformed, uuid4().hex)
    assert received.status_code == 202 and received.json()["listing_state"] == "quarantined"
    assert received.json()["source_refs"]["risk_snapshot"] is None
    assert {"missing_or_invalid_risk_snapshot_source", "performance_period_invalid"} <= set(received.json()["integrity_codes"])

    invalid_enum = catalog_snapshot(str(uuid4()), source_version=7)
    invalid_enum["risk_snapshot"]["risk_level"] = ["unsupported"]
    assert ingest(client, invalid_enum, uuid4().hex).status_code == 422


def test_catalog_feature_registers_its_style_entrypoint():
    root = PlatformConfig().manifest_path.parents[1]
    feature_entry = root / "apps/admin/src/features/catalog/index.ts"
    assert 'import "./styles.css";' in feature_entry.read_text(encoding="utf-8")
