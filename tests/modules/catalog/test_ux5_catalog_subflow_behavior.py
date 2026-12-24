"""UC-02-A, UC-02-B and UC-02-C subflow behavior verification through M05's mounted HTTP routes.

This file is deliberately self-contained: it uses only the in-memory ``CatalogRepository``,
production ``PortfolioCatalogService`` / ``create_fastapi_router`` and synthetic identities /
``ServiceLinkPort`` doubles. It does not import any sibling ``test_ux5_*`` test module.

Product gaps are marked ``@pytest.mark.xfail(strict=True, raises=AssertionError, reason=...)``.
All setup and precondition checks inside gap tests use ``_ensure(...)`` (raising ``RuntimeError``)
so only the final gap assertion can trigger ``AssertionError``. Detailed case mapping and
reproduction records live in ``ux5-catalog-subflow-behavior.md``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.catalog.http import ROUTES, create_fastapi_router
from modules.catalog.service_impact import ServiceImpactRequest, ServiceLink, ServiceLinkSnapshot
from modules.pantheon_intake.domain import ActorContext, ForbiddenError


TENANT_ID = str(SYNTHETIC_TENANT_ID)
IMPACT_SCOPE = frozenset({"catalog:service_impact:read"})

INTEGRATION = ActorContext(
    TENANT_ID, "00000000-0000-4000-8000-00000000c001", frozenset({"pantheon_adapter"}),
    principal_type="integration", purpose="catalog_intake",
)
PRODUCT = ActorContext(
    TENANT_ID, "00000000-0000-4000-8000-00000000c002", frozenset({"product_operator"}),
    scopes=IMPACT_SCOPE,
)
RESEARCH = ActorContext(
    TENANT_ID, "00000000-0000-4000-8000-00000000c003", frozenset({"research_supervisor"}),
    scopes=IMPACT_SCOPE,
)
COMPLIANCE = ActorContext(
    TENANT_ID, "00000000-0000-4000-8000-00000000c004", frozenset({"compliance_reviewer"}),
    scopes=IMPACT_SCOPE,
)
SUPERVISOR = ActorContext(
    TENANT_ID, "00000000-0000-4000-8000-00000000c005", frozenset({"compliance_supervisor"}),
    scopes=IMPACT_SCOPE,
)
SUPERVISOR_NO_SCOPE = ActorContext(
    TENANT_ID, "00000000-0000-4000-8000-00000000c006", frozenset({"compliance_supervisor"}),
)
MEMBER = ActorContext(
    TENANT_ID, "00000000-0000-4000-8000-00000000c007", frozenset({"member"}),
    principal_type="customer", purpose="member_catalog",
)


def _ensure(condition: bool, message: str) -> None:
    """Guard setup/preconditions inside xfail gap tests without raising AssertionError."""
    if not condition:
        raise RuntimeError(f"gap test precondition failed: {message}")


def _source_ref(kind: str, suffix: str) -> dict[str, str]:
    return {
        "system": "pantheon",
        "external_id": f"pantheon-{kind}-{suffix}",
        "kind": kind,
        "version": "synthetic-v1",
    }


def _snapshot(
    portfolio_ref: str = "model-a",
    *,
    source_version: int = 1,
    display_name: str = "平衡模型",
    risk_level: str = "moderate",
    verified: bool = True,
    description_version: str | None = None,
    risk_disclosure_version: str = "risk-disclosure-v1",
    description_text: str = "合成對客說明；會員自行決定是否採納並自行下單。",
    source_occurred_at: str = "2026-12-19T09:00:00Z",
    risk_as_of: str = "2026-12-19T08:00:00Z",
    perf_as_of: str = "2026-12-19T08:00:00Z",
    return_bps: int = 375,
    external_event_id: str | None = None,
) -> dict[str, Any]:
    return {
        "external_event_id": external_event_id or str(uuid4()),
        "external_version": source_version,
        "source_occurred_at": source_occurred_at,
        "legal_entity": {
            "external_id": "pantheon-legal-entity-001",
            "legal_name": "Pantheon 投資公司（合成）",
            "jurisdiction": "TW",
            "source_ref": _source_ref("legal_entity", "001"),
        },
        "pool": {
            "external_id": f"pantheon-pool-{portfolio_ref}",
            "capital_owner": "pantheon_investment_company",
            "member_assets_included": False,
            "source_ref": _source_ref("pool", portfolio_ref),
        },
        "agent": {
            "external_id": f"pantheon-agent-{portfolio_ref}",
            "source_ref": _source_ref("agent", portfolio_ref),
        },
        "portfolio": {
            "external_id": portfolio_ref,
            "display_name": display_name,
            "strategy_category": "balanced",
            "market": "TW",
            "portfolio_kind": "model",
            "source_ref": _source_ref("portfolio", portfolio_ref),
        },
        "risk_snapshot": {
            "as_of": risk_as_of,
            "risk_level": risk_level,
            "source_ref": _source_ref("risk_snapshot", f"{portfolio_ref}-v{source_version}"),
        },
        "performance_snapshot": {
            "as_of": perf_as_of,
            "period_start": "2026-01-01T00:00:00Z",
            "period_end": perf_as_of,
            "return_bps": return_bps,
            "verified": verified,
            "source_ref": _source_ref("performance_snapshot", f"{portfolio_ref}-v{source_version}"),
        },
        "client_description": {
            "version": description_version or f"description-v{source_version}",
            "risk_disclosure_version": risk_disclosure_version,
            "text": description_text,
        },
    }


@dataclass
class SyntheticClock:
    now: datetime = field(default_factory=lambda: datetime(2026, 12, 20, 9, 0, 0, tzinfo=timezone.utc))

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int = 60) -> datetime:
        self.now = self.now + timedelta(seconds=seconds)
        return self.now


class FakeServiceLinks:
    """Synthetic ServiceLinkPort returning deterministic per-model snapshots."""

    def __init__(self, clock: SyntheticClock) -> None:
        self.clock = clock
        self.observed_at = clock.now
        self.valid_until = clock.now + timedelta(hours=2)
        self.links_by_model: dict[str, tuple[ServiceLink, ...]] = {}
        self.calls: list[ServiceImpactRequest] = []

    def set_links(self, portfolio_ref: str, links: tuple[ServiceLink, ...]) -> None:
        self.links_by_model[portfolio_ref] = links

    def read(self, request: ServiceImpactRequest) -> ServiceLinkSnapshot | None:
        self.calls.append(request)
        if request.context.principal_type != "staff" or "catalog:service_impact:read" not in request.context.scopes:
            raise ForbiddenError("synthetic service link denial")
        return ServiceLinkSnapshot(
            request=request,
            source_version=1,
            observed_at=self.observed_at,
            valid_until=self.valid_until,
            complete=True,
            links=self.links_by_model.get(request.portfolio_ref, ()),
        )


class CatalogHarness:
    """Mounted FastAPI router over in-memory CatalogRepository."""

    def __init__(self) -> None:
        self.clock = SyntheticClock()
        self.repository = CatalogRepository()
        self.links = FakeServiceLinks(self.clock)
        self.service = PortfolioCatalogService(self.repository, clock=self.clock, service_links=self.links)
        self.current_actor: ActorContext = PRODUCT
        app = FastAPI()
        app.include_router(create_fastapi_router(self.service, lambda _req: self.current_actor), prefix="/api/v1")
        self.client = TestClient(app, raise_server_exceptions=False)

    def _as(self, actor: ActorContext) -> None:
        self.current_actor = actor

    def ingest(self, payload: dict[str, Any], *, actor: ActorContext = INTEGRATION, key: str | None = None):
        self._as(actor)
        return self.client.post(
            "/api/v1/catalog/intake",
            json=payload,
            headers={"Idempotency-Key": key or f"intake-{uuid4().hex}"},
        )

    def review(
        self,
        record_id: str,
        version: int,
        actor: ActorContext,
        action: str,
        *,
        key: str | None = None,
        reason_code: str | None = None,
        evidence_ref: str | None = None,
        note: str | None = None,
        extra: dict[str, Any] | None = None,
    ):
        self._as(actor)
        body: dict[str, Any] = {
            "action": action,
            "reason_code": reason_code or f"ux5_catalog_{action}",
            "evidence_ref": evidence_ref or f"synthetic://catalog-evidence/{uuid4().hex}",
        }
        if note is not None:
            body["note"] = note
        if extra:
            body.update(extra)
        return self.client.post(
            f"/api/v1/catalog/portfolios/{record_id}/reviews",
            json=body,
            headers={
                "Idempotency-Key": key or f"review-{uuid4().hex}",
                "If-Match": f'"{version}"',
            },
        )

    def get_staff(self, record_id: str, *, actor: ActorContext = PRODUCT):
        self._as(actor)
        return self.client.get(f"/api/v1/catalog/portfolios/{record_id}")

    def list_staff(self, *, actor: ActorContext = PRODUCT):
        self._as(actor)
        return self.client.get("/api/v1/catalog/portfolios")

    def history(self, record_id: str, *, actor: ActorContext = PRODUCT):
        self._as(actor)
        return self.client.get(f"/api/v1/catalog/portfolios/{record_id}/history")

    def list_public(self, *, actor: ActorContext = MEMBER):
        self._as(actor)
        return self.client.get("/api/v1/member/catalog/portfolios")

    def preview_impact(self, record: dict[str, Any], *, actor: ActorContext = RESEARCH):
        self._as(actor)
        return self.client.get(
            f"/api/v1/catalog/portfolios/{record['id']}/service-impact",
            params={
                "expected_version": str(record["version"]),
                "expected_portfolio_ref": record["portfolio_ref"],
                "expected_source_snapshot_sha256": record["source_snapshot_sha256"],
            },
        )

    def resume_readiness(self, record: dict[str, Any], *, actor: ActorContext = SUPERVISOR):
        self._as(actor)
        return self.client.get(
            f"/api/v1/catalog/portfolios/{record['id']}/resume-readiness",
            params={
                "expected_version": str(record["version"]),
                "expected_portfolio_ref": record["portfolio_ref"],
                "expected_source_snapshot_sha256": record["source_snapshot_sha256"],
            },
        )

    def confirm_resume_risk(self, record: dict[str, Any], *, actor: ActorContext = RESEARCH, key: str | None = None):
        """Call service directly because confirm_resume_risk has no HTTP route yet (G11)."""
        pause_review_id = next(r["id"] for r in reversed(record["reviews"]) if r["action"] == "pause")
        return self.service.confirm_resume_risk(
            actor,
            record["id"],
            {
                "pause_review_id": pause_review_id,
                "reason_code": "risk_cleared_after_pause",
                "evidence_ref": f"synthetic://risk-clearance/{uuid4().hex}",
            },
            expected_version=record["version"],
            expected_portfolio_ref=record["portfolio_ref"],
            expected_source_snapshot_sha256=record["source_snapshot_sha256"],
            idempotency_key=key or f"confirm-risk-{uuid4().hex}",
        )

    def resume(
        self,
        record: dict[str, Any],
        body: dict[str, Any],
        *,
        actor: ActorContext = SUPERVISOR,
        if_match: str | None = None,
        key: str | None = None,
    ):
        self._as(actor)
        payload = {
            "expected_portfolio_ref": record["portfolio_ref"],
            "expected_source_snapshot_sha256": record["source_snapshot_sha256"],
            **body,
        }
        return self.client.post(
            f"/api/v1/catalog/portfolios/{record['id']}/resumes",
            content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "If-Match": if_match or f'"{record["version"]}"',
                "Idempotency-Key": key or f"resume-{uuid4().hex}",
            },
        )

    def approve_through_http(self, record: dict[str, Any], *, ensure_mode: bool = False) -> dict[str, Any]:
        """Advance a pending_product record through product, research and compliance approval."""
        steps = (
            (1, PRODUCT, "product_verified"),
            (2, RESEARCH, "research_verified"),
            (3, COMPLIANCE, "compliance_approved"),
        )
        current = record
        for expected_version, actor, action in steps:
            resp = self.review(current["id"], expected_version, actor, action)
            if ensure_mode:
                _ensure(resp.status_code == 200, f"{action} returned {resp.status_code}: {resp.text}")
            else:
                assert resp.status_code == 200, resp.text
            current = resp.json()
        return current


@pytest.fixture
def harness():
    h = CatalogHarness()
    try:
        yield h
    finally:
        h.client.close()


# ------------------------------------------------------------------ UC-02-A


def test_uc02_a_n01_staff_approval_preserves_frozen_source_and_audit_trail(harness: CatalogHarness):
    payload = _snapshot("model-a", source_version=1, description_version="desc-v1", risk_disclosure_version="disc-v1")
    first = harness.ingest(payload, key="uc02-a-n01-intake-1")
    assert first.status_code == 202
    assert first.headers["Idempotency-Replayed"] == "false"
    assert first.headers["ETag"] == '"1"'
    v1 = first.json()
    assert v1["listing_state"] == "pending_product"
    assert v1["version"] == 1

    # Resending identical intake returns original receipt without extra writes.
    snap_after_intake = harness.repository.snapshot()
    replay = harness.ingest(payload, key="uc02-a-n01-intake-1")
    assert replay.status_code == 202
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == v1
    assert harness.repository.snapshot() == snap_after_intake

    # Unapproved record is invisible to members.
    before_public = harness.list_public()
    assert before_public.status_code == 200
    assert before_public.json()["items"] == []

    # Three-stage review freezes source snapshot digest and disclosure versions.
    approved = harness.approve_through_http(v1)
    assert approved["version"] == 4
    assert approved["listing_state"] == "approved"
    assert approved["source_snapshot_sha256"] == v1["source_snapshot_sha256"]
    assert approved["description_version"] == "desc-v1"
    assert approved["risk_disclosure_version"] == "disc-v1"
    assert approved["pool_legal_entity_name"] == "Pantheon 投資公司（合成）"
    assert [r["action"] for r in approved["reviews"]] == [
        "product_verified", "research_verified", "compliance_approved",
    ]
    assert [r["role"] for r in approved["reviews"]] == [
        "product_operator", "research_supervisor", "compliance_reviewer",
    ]

    # Audit and outbox contain exactly the 4 accepted lifecycle steps.
    store = harness.repository.snapshot()
    assert [(a.action, a.result) for a in store.audit_events] == [
        ("catalog.ingest_snapshot", "accepted"),
        ("catalog.product_verified", "accepted"),
        ("catalog.research_verified", "accepted"),
        ("catalog.compliance_approved", "accepted"),
    ]
    events = sorted(store.outbox.values(), key=lambda e: e.sequence_no)
    assert [e.event_type for e in events] == [
        "portfolio.catalog_snapshot_received",
        "portfolio.catalog_product_verified",
        "portfolio.catalog_research_verified",
        "portfolio.catalog_approved",
    ]

    # Public projection strips internal review/source/integrity fields.
    public = harness.list_public()
    assert public.status_code == 200
    items = public.json()["items"]
    assert len(items) == 1
    assert items[0]["listing_version"] == 1
    assert items[0]["description_version"] == "desc-v1"
    assert items[0]["risk_disclosure_version"] == "disc-v1"
    assert {"source_refs", "reviews", "integrity_codes", "listing_state", "tenant_id"}.isdisjoint(items[0])


def test_uc02_a_e01_unverified_performance_is_quarantined_and_corrected_revision_approves_while_preserving_original(
    harness: CatalogHarness,
):
    bad = harness.ingest(_snapshot("model-a", source_version=1, verified=False, return_bps=990))
    assert bad.status_code == 202
    v1 = bad.json()
    assert v1["listing_state"] == "quarantined"
    assert v1["performance_verified"] is False
    assert v1["integrity_codes"] == ["performance_not_verified"]
    assert v1["allowed_actions"] == []

    store_v1 = harness.repository.snapshot()
    assert [(a.action, a.result) for a in store_v1.audit_events] == [("catalog.ingest_snapshot", "quarantined")]
    assert [e.event_type for e in store_v1.outbox.values()] == ["portfolio.catalog_quarantined"]

    # Quarantined snapshot cannot be reviewed or published.
    blocked = harness.review(v1["id"], 1, PRODUCT, "product_verified")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "catalog_snapshot_quarantined"
    assert harness.repository.snapshot() == store_v1
    assert harness.list_public().json()["items"] == []

    # Corrected v2 approves while preserving original quarantined v1 in history.
    good = harness.ingest(_snapshot("model-a", source_version=2, verified=True, return_bps=350))
    assert good.status_code == 202
    v2 = harness.approve_through_http(good.json())
    assert v2["listing_state"] == "approved"
    public_items = harness.list_public().json()["items"]
    assert [(i["listing_version"], i["performance_verified"], i["performance_return_bps"]) for i in public_items] == [
        (2, True, 350),
    ]
    history_items = harness.history(v2["id"]).json()["items"]
    assert [i["snapshot_version"] for i in history_items] == [2, 1]
    assert history_items[1]["listing_state"] == "quarantined"
    assert history_items[1]["source_snapshot_sha256"] == v1["source_snapshot_sha256"]
    assert history_items[1]["performance_return_bps"] == 990


def test_uc02_a_e02_returned_description_keeps_original_record_and_resubmitted_revision_reapproves(
    harness: CatalogHarness,
):
    v1_resp = harness.ingest(_snapshot("model-a", source_version=1, description_version="desc-v1", description_text="含未證實宣稱"))
    assert v1_resp.status_code == 202
    v1 = v1_resp.json()
    p1 = harness.review(v1["id"], 1, PRODUCT, "product_verified")
    assert p1.status_code == 200
    returned = harness.review(
        v1["id"], 2, RESEARCH, "request_changes",
        reason_code="copy_inaccurate", note="移除未證實報酬宣稱",
    )
    assert returned.status_code == 200
    v1_ret = returned.json()
    assert v1_ret["listing_state"] == "changes_requested"
    assert v1_ret["version"] == 3
    assert v1_ret["allowed_actions"] == []
    assert v1_ret["reviews"][-1]["reason_code"] == "copy_inaccurate"
    assert v1_ret["reviews"][-1]["note"] == "移除未證實報酬宣稱"
    assert harness.list_public().json()["items"] == []

    # Further review on returned version is rejected with no state mutation.
    before_retry = harness.repository.snapshot()
    rejected = harness.review(v1["id"], 3, COMPLIANCE, "compliance_approved")
    assert rejected.status_code == 409
    assert harness.repository.snapshot() == before_retry

    # Revised snapshot with same pool_ref approves while keeping original returned version.
    v2_resp = harness.ingest(_snapshot("model-a", source_version=2, description_version="desc-v2", description_text="修正後對客說明"))
    assert v2_resp.status_code == 202
    v2 = harness.approve_through_http(v2_resp.json())
    assert v2["listing_state"] == "approved"
    assert v2["pool_ref"] == v1["pool_ref"]
    assert [(i["listing_version"], i["description_version"]) for i in harness.list_public().json()["items"]] == [
        (2, "desc-v2"),
    ]
    history_items = harness.history(v2["id"]).json()["items"]
    assert [i["snapshot_version"] for i in history_items] == [2, 1]
    assert history_items[1]["listing_state"] == "changes_requested"
    assert history_items[1]["pool_ref"] == v1["pool_ref"]
    assert history_items[1]["reviews"][-1]["reason_code"] == "copy_inaccurate"
    assert history_items[1]["reviews"][-1]["note"] == "移除未證實報酬宣稱"


@pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason="G01: review accepts compliance_approved on v1 even after newer source snapshot v2 exists",
)
def test_uc02_a_n01_gap_g01_newer_source_snapshot_during_review_invalidates_stale_decision(harness: CatalogHarness):
    r1 = harness.ingest(_snapshot("model-a", source_version=1))
    _ensure(r1.status_code == 202, f"v1 intake failed: {r1.status_code}")
    v1 = r1.json()
    p1 = harness.review(v1["id"], 1, PRODUCT, "product_verified")
    _ensure(p1.status_code == 200, f"product_verified failed: {p1.status_code}")
    res1 = harness.review(v1["id"], 2, RESEARCH, "research_verified", reason_code="research_checked_v1")
    _ensure(res1.status_code == 200, f"research_verified failed: {res1.status_code}")

    # Newer source snapshot arrives while v1 is pending compliance review.
    r2 = harness.ingest(_snapshot("model-a", source_version=2, risk_level="high"))
    _ensure(r2.status_code == 202 and r2.json()["listing_state"] == "pending_product", f"v2 intake unexpected: {r2.text}")

    stale_approve = harness.review(v1["id"], 3, COMPLIANCE, "compliance_approved")
    assert stale_approve.status_code in (409, 412), (
        f"stale v1 approved despite newer v2: status={stale_approve.status_code}, "
        f"state={stale_approve.json().get('listing_state')}"
    )


@pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason="G02: approved listing lacks external sync status and is immediately customer-visible",
)
def test_uc02_a_n01_gap_g02_approval_and_external_sync_are_separated_from_customer_visibility(harness: CatalogHarness):
    r1 = harness.ingest(_snapshot("model-a", source_version=1))
    _ensure(r1.status_code == 202, f"v1 intake failed: {r1.status_code}")
    detail = harness.approve_through_http(r1.json(), ensure_mode=True)
    pub = harness.list_public()
    _ensure(pub.status_code == 200, f"public list failed: {pub.status_code}")
    public_items = pub.json()["items"]
    assert "external_sync_status" in detail and public_items == [], (
        f"approved record lacks sync state and is immediately customer-visible "
        f"(public_count={len(public_items)}, keys={sorted(detail)})"
    )


@pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason="G03: review rejects effective_at field; no effective time or display rights contract exists",
)
def test_uc02_a_n01_gap_g03_approval_and_intake_support_effective_at_and_display_rights(harness: CatalogHarness):
    r1 = harness.ingest(_snapshot("model-a", source_version=1))
    _ensure(r1.status_code == 202, f"v1 intake failed: {r1.status_code}")
    v1 = r1.json()
    p1 = harness.review(v1["id"], 1, PRODUCT, "product_verified")
    _ensure(p1.status_code == 200, f"product_verified failed: {p1.status_code}")
    res1 = harness.review(v1["id"], 2, RESEARCH, "research_verified")
    _ensure(res1.status_code == 200, f"research_verified failed: {res1.status_code}")

    resp = harness.review(
        v1["id"], 3, COMPLIANCE, "compliance_approved",
        extra={"effective_at": "2026-12-25T00:00:00Z"},
    )
    assert resp.status_code == 200, f"effective_at rejected: status={resp.status_code}, body={resp.json()}"


@pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason="G04: intake checks only performance_snapshot.verified bool, not fee basis or trade evidence",
)
def test_uc02_a_e01_gap_g04_performance_intake_validates_fee_basis_and_trade_evidence(harness: CatalogHarness):
    payload = _snapshot("model-a", source_version=1, verified=True)
    _ensure("fee_basis" not in payload["performance_snapshot"], "unexpected fee_basis field")
    _ensure("trade_evidence_ref" not in payload["performance_snapshot"], "unexpected trade_evidence_ref field")
    resp = harness.ingest(payload)
    _ensure(resp.status_code == 202, f"intake failed: {resp.status_code}")
    record = resp.json()
    assert record["listing_state"] == "quarantined" and record["integrity_codes"], (
        f"verified=True without fee basis or trade evidence entered {record['listing_state']} "
        f"with integrity_codes={record['integrity_codes']}"
    )


@pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason="G05: revised client description cannot be submitted without incrementing source snapshot_version",
)
def test_uc02_a_e02_gap_g05_returned_description_allows_draft_revision_without_rebuilding_source(harness: CatalogHarness):
    r1 = harness.ingest(_snapshot("model-a", source_version=1, description_version="desc-v1"))
    _ensure(r1.status_code == 202, f"v1 intake failed: {r1.status_code}")
    v1 = r1.json()
    p1 = harness.review(v1["id"], 1, PRODUCT, "product_verified")
    _ensure(p1.status_code == 200, f"product_verified failed: {p1.status_code}")
    ret = harness.review(v1["id"], 2, RESEARCH, "request_changes", reason_code="copy_inaccurate")
    _ensure(ret.status_code == 200, f"request_changes failed: {ret.status_code}")

    draft_resp = harness.ingest(
        _snapshot("model-a", source_version=1, description_version="desc-v2", description_text="修正後說明"),
    )
    assert draft_resp.status_code in (200, 201, 202), (
        f"unchanged source version description revision rejected: "
        f"status={draft_resp.status_code}, code={draft_resp.json().get('code')}"
    )
