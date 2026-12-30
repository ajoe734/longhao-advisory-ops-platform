"""UC-02-A, UC-02-B and UC-02-C subflow behavior verification through M05's mounted HTTP routes.

This file is deliberately self-contained: it uses only the in-memory ``CatalogRepository``,
production ``PortfolioCatalogService`` / ``create_fastapi_router`` and synthetic identities /
``ServiceLinkPort`` doubles. It does not import any sibling ``test_ux5_*`` test module.

UX5-CATALOG closed gaps G01-G14, so those tests are now ordinary passing cases. Setup checks use
``_ensure(...)`` (raising ``RuntimeError``) to keep them apart from the assertion each case is about.
The original reproduction record is ``ux5-catalog-subflow-behavior.md`` and the
current one is ``ux5-catalog-acceptance.md``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
import pytest

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.catalog.external_sync import CatalogSyncReceipt, CatalogSyncRequest
from modules.catalog.http import ROUTES, create_fastapi_router
from modules.catalog.service_impact import ServiceImpactRequest, ServiceLink, ServiceLinkSnapshot
from modules.pantheon_intake.domain import ActorContext, ForbiddenError


TENANT_ID = str(SYNTHETIC_TENANT_ID)
IMPACT_SCOPE = frozenset({"catalog:service_impact:read"})
EVENT_SCHEMAS = Path(__file__).resolve().parents[3] / "events" / "schemas"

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
    """Guard setup and preconditions without raising AssertionError."""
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
            "fee_basis": "synthetic net of fees",
            "trade_evidence_ref": f"synthetic://trades/{portfolio_ref}-v{source_version}",
            "source_ref": _source_ref("performance_snapshot", f"{portfolio_ref}-v{source_version}"),
        },
        "client_description": {
            "version": description_version or f"description-v{source_version}",
            "risk_disclosure_version": risk_disclosure_version,
            "text": description_text,
        },
        "display_rights": {
            "evidence_ref": f"synthetic://display-rights/{portfolio_ref}",
            "source_ref": _source_ref("display_rights", portfolio_ref),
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


class FakeSync:
    """Synthetic external catalogue. ``result`` is what it recorded, None while it is not known."""

    def __init__(self, clock: SyntheticClock) -> None:
        self.clock = clock
        self.result: str | None = None
        self.calls: list[CatalogSyncRequest] = []

    def read(self, request: CatalogSyncRequest) -> CatalogSyncReceipt | None:
        self.calls.append(request)
        return self.result and CatalogSyncReceipt(request, self.result, f"synthetic://sync/{request.sync_key}", self.clock.now)


class CatalogHarness:
    """Mounted FastAPI router over in-memory CatalogRepository."""

    def __init__(self, *, sync: bool = False) -> None:
        self.clock = SyntheticClock()
        self.repository = CatalogRepository()
        self.links = FakeServiceLinks(self.clock)
        self.sync = FakeSync(self.clock) if sync else None
        self.service = PortfolioCatalogService(
            self.repository, clock=self.clock, service_links=self.links, external_sync=self.sync,
        )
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
        pause_review_id = next(r["id"] for r in reversed(record["reviews"]) if r["action"] == "pause")
        self._as(actor)
        return self.client.post(
            f"/api/v1/catalog/portfolios/{record['id']}/resume-risk-confirmations",
            json={
                "expected_portfolio_ref": record["portfolio_ref"],
                "expected_source_snapshot_sha256": record["source_snapshot_sha256"],
                "pause_review_id": pause_review_id,
                "reason_code": "risk_cleared_after_pause",
                "evidence_ref": f"synthetic://risk-clearance/{uuid4().hex}",
            },
            headers={
                "If-Match": f'"{record["version"]}"', "Idempotency-Key": key or f"confirm-risk-{uuid4().hex}",
            },
        )

    def revise_description(
        self, record: dict[str, Any], description: dict[str, str], *, actor: ActorContext = PRODUCT, key: str | None = None,
    ):
        self._as(actor)
        return self.client.post(
            f"/api/v1/catalog/portfolios/{record['id']}/description-revisions",
            json={
                "client_description": description, "reason_code": "copy_corrected",
                "evidence_ref": "synthetic://description-draft/1",
            },
            headers={
                "If-Match": f'"{record["version"]}"', "Idempotency-Key": key or f"revise-{uuid4().hex}",
            },
        )

    def check_sync(self, record: dict[str, Any], *, actor: ActorContext = PRODUCT, key: str | None = None):
        self._as(actor)
        return self.client.post(
            f"/api/v1/catalog/portfolios/{record['id']}/sync-checks", json={},
            headers={"If-Match": f'"{record["version"]}"', "Idempotency-Key": key or f"sync-{uuid4().hex}"},
        )

    def accept(self, record):
        self.sync.result = "accepted"
        response = self.check_sync(record)
        assert response.status_code == 200 and response.json()["sync_check"]["result"] == "accepted", response.text
        return self.get_staff(record["id"]).json()

    def treatment(self, record: dict[str, Any], **changes: Any) -> dict[str, Any]:
        """The plan a reviewer approves after seeing the affected services."""
        impact = self.preview_impact(record, actor=COMPLIANCE)
        _ensure(impact.status_code == 200, f"service-impact failed: {impact.status_code}: {impact.text}")
        return {
            "service_impact_sha256": impact.json()["preview_sha256"],
            "treatment_plan": {
                "existing_services": "manual_review", "pending_applications": "reassess",
                "contract_basis_ref": "synthetic://contract-basis/1", "notification_plan_ref": "synthetic://notice/1",
                **changes,
            },
        }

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

    def approve_through_http(
        self, record: dict[str, Any], *, ensure_mode: bool = False, treat: bool = False,
    ) -> dict[str, Any]:
        """Advance a pending_product record through product, research and compliance approval."""
        steps = (
            (1, PRODUCT, "product_verified"),
            (2, RESEARCH, "research_verified"),
            (3, COMPLIANCE, "compliance_approved"),
        )
        current = record
        for expected_version, actor, action in steps:
            extra = self.treatment(current) if treat and action == "compliance_approved" else None
            resp = self.review(current["id"], expected_version, actor, action, extra=extra)
            if ensure_mode:
                _ensure(resp.status_code == 200, f"{action} returned {resp.status_code}: {resp.text}")
            else:
                assert resp.status_code == 200, resp.text
            current = resp.json()
        return current


@pytest.fixture
def synced():
    h = CatalogHarness(sync=True)
    try:
        yield h
    finally:
        h.client.close()


@pytest.fixture
def harness():
    h = CatalogHarness(sync=True)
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

    harness.accept(approved)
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
    harness.accept(v2)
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
    harness.accept(v2)
    assert [(i["listing_version"], i["description_version"]) for i in harness.list_public().json()["items"]] == [
        (2, "desc-v2"),
    ]
    history_items = harness.history(v2["id"]).json()["items"]
    assert [i["snapshot_version"] for i in history_items] == [2, 1]
    assert history_items[1]["listing_state"] == "changes_requested"
    assert history_items[1]["pool_ref"] == v1["pool_ref"]
    assert history_items[1]["reviews"][-1]["reason_code"] == "copy_inaccurate"
    assert history_items[1]["reviews"][-1]["note"] == "移除未證實報酬宣稱"


def test_uc02_a_n01_g01_newer_source_snapshot_during_review_invalidates_stale_decision(harness: CatalogHarness):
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
    assert any(
        r["reason_code"] == "research_checked_v1"
        for r in harness.get_staff(v1["id"]).json()["reviews"]
    ), "original review reason_code must be preserved after stale decision rejection"


def test_uc02_a_n01_g02_approval_and_external_sync_are_separated_from_customer_visibility(synced: CatalogHarness):
    r1 = synced.ingest(_snapshot("model-a", source_version=1))
    _ensure(r1.status_code == 202, f"v1 intake failed: {r1.status_code}")
    detail = synced.approve_through_http(r1.json(), ensure_mode=True)
    assert (detail["listing_state"], detail["external_sync_status"], detail["customer_visible"]) == ("approved", "pending", False)
    assert synced.list_public().json()["items"] == []

    # An unknown result is looked up again. It writes nothing and approves nothing twice.
    before = synced.repository.snapshot()
    unknown = synced.check_sync(detail)
    assert unknown.status_code == 200
    assert unknown.json()["sync_check"] == {"result": "unknown", "reason": "no_receipt"}
    assert synced.repository.snapshot() == before
    assert synced.list_public().json()["items"] == []

    synced.sync.result = "accepted"
    accepted = synced.check_sync(detail, key="sync-accepted-1")
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert (body["external_sync_status"], body["customer_visible"], body["version"]) == ("accepted", True, 5)
    assert body["reviews"][-1]["evidence_ref"].startswith("synthetic://sync/")
    # Both lookups asked about the one approval.
    approval = next(row for row in body["reviews"] if row["action"] == "compliance_approved")
    assert {call.sync_key for call in synced.sync.calls} == {approval["id"]}
    assert [item["listing_version"] for item in synced.list_public().json()["items"]] == [1]
    replay = synced.check_sync(detail, key="sync-accepted-1")
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == body


def test_uc02_a_n01_g03_approval_records_effective_at(harness: CatalogHarness):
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
    assert resp.status_code == 200 and "effective_at" in resp.json(), (
        f"effective_at not recorded: status={resp.status_code}, body={resp.json()}"
    )


def test_uc02_a_n01_g14_intake_records_display_rights_evidence(harness: CatalogHarness):
    payload = _snapshot("model-a", source_version=1)
    resp = harness.ingest(payload)
    assert resp.status_code == 202 and "display_rights" in resp.json(), (
        f"display_rights not recorded: status={resp.status_code}, body={resp.json()}"
    )
    assert resp.json()["display_rights"] == payload["display_rights"]


def test_uc02_a_n01_g14_missing_display_rights_cannot_enter_review(harness: CatalogHarness):
    payload = _snapshot("model-a", source_version=1)
    del payload["display_rights"]
    record = harness.ingest(payload).json()
    assert (record["listing_state"], record["integrity_codes"]) == ("quarantined", ["missing_display_rights"])
    assert record["allowed_actions"] == [] and "display_rights" not in record
    refused = harness.review(record["id"], 1, PRODUCT, "product_verified")
    assert (refused.status_code, refused.json()["code"]) == (409, "catalog_snapshot_quarantined")


def test_uc02_a_e01_g04_performance_intake_validates_fee_basis_and_trade_evidence(harness: CatalogHarness):
    payload = _snapshot("model-a", source_version=1, verified=True)
    del payload["performance_snapshot"]["fee_basis"], payload["performance_snapshot"]["trade_evidence_ref"]
    resp = harness.ingest(payload)
    _ensure(resp.status_code == 202, f"intake failed: {resp.status_code}")
    record = resp.json()
    assert record["listing_state"] == "quarantined" and record["integrity_codes"], (
        f"verified=True without fee basis or trade evidence entered {record['listing_state']} "
        f"with integrity_codes={record['integrity_codes']}"
    )
    assert record["integrity_codes"] == ["missing_performance_fee_basis", "missing_performance_trade_evidence_ref"]
    assert harness.review(record["id"], 1, PRODUCT, "product_verified").status_code == 409

    # The source supplies the evidence as a new revision. The problem revision stays as received.
    approved = harness.approve_through_http(harness.ingest(_snapshot("model-a", source_version=2)).json())
    assert approved["listing_state"] == "approved"
    harness.accept(approved)
    assert harness.list_public().json()["items"][0]["performance_return_bps"] == 375
    assert [(row["snapshot_version"], row["listing_state"]) for row in harness.history(record["id"]).json()["items"]] == [
        (2, "approved"), (1, "quarantined"),
    ]


def _forget_evidence(harness: CatalogHarness, record_id: str) -> None:
    """Turn a stored revision into one received before evidence was required."""
    def edit(state):
        snapshot = state.records[(TENANT_ID, record_id)].snapshot
        del snapshot["display_rights"], snapshot["performance_snapshot"]["fee_basis"]
    harness.repository.atomic(edit)


def test_uc02_a_e01_g04_revision_stored_before_the_rule_cannot_move_forward(harness: CatalogHarness):
    current = harness.ingest(_snapshot("model-a", source_version=1)).json()
    _forget_evidence(harness, current["id"])
    before = harness.repository.snapshot()
    seen = harness.get_staff(current["id"]).json()
    assert "product_verified" not in seen["allowed_actions"] and "request_changes" in seen["allowed_actions"]
    refused = harness.review(current["id"], 1, PRODUCT, "product_verified")
    assert (refused.status_code, refused.json()["code"]) == (409, "catalog_source_evidence_incomplete")
    assert "display_rights, performance_fee_basis" in refused.json()["detail"]
    assert harness.repository.snapshot() == before
    # Returning it stays possible, so the case is not stuck.
    assert harness.review(current["id"], 1, PRODUCT, "request_changes").status_code == 200


def test_uc02_a_e01_unsupported_performance_of_an_older_listing_is_withheld_from_members(harness: CatalogHarness):
    listed = harness.approve_through_http(harness.ingest(_snapshot("model-a", source_version=1)).json())
    harness.accept(listed)
    _forget_evidence(harness, listed["id"])
    item, = harness.list_public().json()["items"]
    assert (item["performance_verified"], item["performance_return_bps"]) == (False, None)


def test_uc02_a_e02_g05_returned_description_allows_draft_revision_without_rebuilding_source(harness: CatalogHarness):
    r1 = harness.ingest(_snapshot("model-a", source_version=1, description_version="desc-v1"))
    _ensure(r1.status_code == 202, f"v1 intake failed: {r1.status_code}")
    v1 = r1.json()
    p1 = harness.review(v1["id"], 1, PRODUCT, "product_verified")
    _ensure(p1.status_code == 200, f"product_verified failed: {p1.status_code}")
    ret = harness.review(v1["id"], 2, RESEARCH, "request_changes", reason_code="copy_inaccurate")
    _ensure(ret.status_code == 200, f"request_changes failed: {ret.status_code}")

    text = {"version": "desc-v2", "risk_disclosure_version": "risk-disclosure-v1", "text": "修正後說明"}
    draft_resp = harness.revise_description(ret.json(), text)
    assert draft_resp.status_code == 201, draft_resp.text
    draft = draft_resp.json()
    assert (draft["snapshot_version"], draft["description_revision"], draft["listing_state"]) == (1, 2, "pending_product")
    assert (draft["pool_ref"], draft["source_refs"]) == (v1["pool_ref"], v1["source_refs"])
    assert harness.get_staff(v1["id"]).json()["reviews"][-1]["reason_code"] == "copy_inaccurate"

    approved = harness.approve_through_http(draft)
    assert approved["published_record_id"] == draft["id"]
    harness.accept(approved)
    assert [(i["listing_version"], i["description_revision"], i["client_description"])
            for i in harness.list_public().json()["items"]] == [(1, 2, "修正後說明")]


# ------------------------------------------------------------------ UC-02-B


def test_uc02_b_n01_risk_change_preview_scopes_only_affected_model_and_approval_switches_published_version(
    harness: CatalogHarness,
):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, risk_level="moderate"))
    b_v1_in = harness.ingest(_snapshot("model-b", source_version=1, display_name="保守模型", risk_level="low"))
    assert a_v1_in.status_code == 202 and b_v1_in.status_code == 202
    a_v1 = harness.approve_through_http(a_v1_in.json())
    b_v1 = harness.accept(harness.approve_through_http(b_v1_in.json()))

    svc_a, app_a, svc_b = uuid4(), uuid4(), uuid4()
    harness.links.set_links("model-a", (
        ServiceLink(TENANT_ID, "model-a", "active_service", svc_a, 1),
        ServiceLink(TENANT_ID, "model-a", "pending_signature", app_a, 1),
    ))
    harness.links.set_links("model-b", (
        ServiceLink(TENANT_ID, "model-b", "active_service", svc_b, 1),
    ))

    harness.accept(a_v1)
    # Material risk update on model-a keeps v1 published while v2 is pending.
    a_v2_in = harness.ingest(
        _snapshot(
            "model-a", source_version=2, risk_level="high",
            risk_disclosure_version="risk-disclosure-v2",
        ),
    )
    assert a_v2_in.status_code == 202
    a_v2 = a_v2_in.json()
    before_pub = {item["portfolio_ref"]: (item["listing_version"], item["risk_level"]) for item in harness.list_public().json()["items"]}
    assert before_pub == {"model-a": (1, "moderate"), "model-b": (1, "low")}

    # Service impact preview is read-only and scopes strictly to model-a.
    snap_before_preview = harness.repository.snapshot()
    preview_resp = harness.preview_impact(a_v2, actor=RESEARCH)
    assert preview_resp.status_code == 200, preview_resp.text
    impact = preview_resp.json()
    assert impact["status"] == "known"
    assert impact["active_services"]["items"] == [{"id": str(svc_a), "version": 1}]
    assert impact["pending_applications"]["items"] == [{"id": str(app_a), "version": 1}]
    assert impact["pending_decisions"] == [
        "change_classification",
        "new_subscription_handling",
        "existing_service_handling",
        "pending_application_handling",
    ]
    assert harness.repository.snapshot() == snap_before_preview

    # Approving model-a v2 switches only model-a; model-b and v1 history stay intact.
    b_events_before = [e for e in snap_before_preview.outbox.values() if e.payload.get("portfolio_ref") == "model-b"]
    a_v2_approved = harness.approve_through_http(a_v2, treat=True)
    assert a_v2_approved["listing_state"] == "approved"

    harness.accept(a_v2_approved)
    after_pub = {item["portfolio_ref"]: (item["listing_version"], item["risk_level"]) for item in harness.list_public().json()["items"]}
    assert after_pub == {"model-a": (2, "high"), "model-b": (1, "low")}
    assert harness.get_staff(b_v1["id"]).json() == b_v1
    snap_after = harness.repository.snapshot()
    b_events_after = [e for e in snap_after.outbox.values() if e.payload.get("portfolio_ref") == "model-b"]
    assert b_events_after == b_events_before
    a_history = harness.history(a_v2_approved["id"]).json()["items"]
    assert [(i["snapshot_version"], i["risk_level"], i["published_listing_version"]) for i in a_history] == [
        (2, "high", 2),
        (1, "moderate", 2),
    ]
    assert a_history[1]["id"] == a_v1["id"]


def test_uc02_b_e01_copy_only_rename_updates_listing_without_creating_member_reevaluation(harness: CatalogHarness):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, display_name="平衡模型", risk_level="moderate"))
    assert a_v1_in.status_code == 202
    harness.approve_through_http(a_v1_in.json())
    harness.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", uuid4(), 1),))

    outbox_before = set(harness.repository.snapshot().outbox.keys())
    a_v2_in = harness.ingest(
        _snapshot(
            "model-a", source_version=2, display_name="平衡模型（更名）", risk_level="moderate",
            risk_disclosure_version="risk-disclosure-v1", description_version="desc-v2",
            description_text="僅修正名稱與對客敘述，未調整風險。",
        ),
    )
    assert a_v2_in.status_code == 202
    a_v2_approved = harness.approve_through_http(a_v2_in.json())
    assert a_v2_approved["listing_state"] == "approved"

    harness.accept(a_v2_approved)
    pub_items = harness.list_public().json()["items"]
    assert [(i["listing_version"], i["portfolio_name"], i["description_version"]) for i in pub_items] == [
        (2, "平衡模型（更名）", "desc-v2"),
    ]
    history_items = harness.history(a_v2_approved["id"]).json()["items"]
    assert [(i["snapshot_version"], i["portfolio_name"], i["description_version"]) for i in history_items] == [
        (2, "平衡模型（更名）", "desc-v2"),
        (1, "平衡模型", "description-v1"),
    ]

    snap_after = harness.repository.snapshot()
    new_events = sorted(
        (snap_after.outbox[k] for k in snap_after.outbox.keys() - outbox_before),
        key=lambda e: e.sequence_no,
    )
    assert [e.event_type for e in new_events] == [
        "portfolio.catalog_snapshot_received",
        "portfolio.catalog_product_verified",
        "portfolio.catalog_research_verified",
        "portfolio.catalog_approved",
        "portfolio.catalog_sync_recorded",
    ]
    assert all("reeval" not in e.event_type and "resign" not in e.event_type for e in new_events)


def test_uc02_b_e02_risk_increase_can_be_paused_while_pending_preserving_prior_approved_snapshot(
    harness: CatalogHarness,
):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, risk_level="moderate"))
    assert a_v1_in.status_code == 202
    a_v1 = harness.approve_through_http(a_v1_in.json())

    svc_a = uuid4()
    harness.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", svc_a, 1),))

    a_v2_in = harness.ingest(
        _snapshot("model-a", source_version=2, risk_level="very_high", risk_disclosure_version="risk-disclosure-v2"),
    )
    assert a_v2_in.status_code == 202
    v2 = a_v2_in.json()
    p2 = harness.review(v2["id"], 1, PRODUCT, "product_verified")
    assert p2.status_code == 200
    r2 = harness.review(v2["id"], 2, RESEARCH, "research_verified")
    assert r2.status_code == 200
    v2_pending = r2.json()

    impact_resp = harness.preview_impact(v2_pending, actor=RESEARCH)
    assert impact_resp.status_code == 200
    impact = impact_resp.json()
    assert impact["active_services"]["items"] == [{"id": str(svc_a), "version": 1}]
    assert "existing_service_handling" in impact["pending_decisions"]

    # Pause v1 while v2 treatment plan is undecided; no auto-migration occurs.
    paused = harness.review(
        a_v1["id"], 4, SUPERVISOR, "pause",
        reason_code="risk_increase_pending_plan", note="暫停新推薦，待產品主管核定處理方案",
    )
    assert paused.status_code == 200
    v1_paused = paused.json()
    assert v1_paused["listing_state"] == "paused"
    assert v1_paused["version"] == 5
    assert harness.list_public().json()["items"] == []
    assert harness.get_staff(v2_pending["id"]).json()["listing_state"] == "pending_compliance"
    history_items = harness.history(v2_pending["id"]).json()["items"]
    assert [(i["snapshot_version"], i["listing_state"], i["published_listing_version"]) for i in history_items] == [
        (2, "pending_compliance", None),
        (1, "paused", None),
    ]
    assert [r["action"] for r in history_items[1]["reviews"]] == [
        "product_verified", "research_verified", "compliance_approved", "pause",
    ]


@pytest.mark.parametrize("stage", ["product", "research", "compliance", "copy", "pending", "synced"])
def test_wrong_revision_pause_is_refused_even_in_an_emergency(synced, stage):
    h = synced
    first = h.accept(h.approve_through_http(h.ingest(_snapshot()).json()))
    if stage == "copy":
        second = h.revise_description(first, {
            "version": "copy-2", "text": "修訂對客說明", "risk_disclosure_version": first["risk_disclosure_version"],
        }).json()
    elif stage in {"pending", "synced"}:
        second = h.approve_through_http(h.ingest(_snapshot(source_version=2, display_name="更名")).json())
        if stage == "synced":
            second = h.accept(second)
    else:
        second = h.ingest(_snapshot(source_version=2, risk_level="high")).json()
        if stage == "research":
            second = h.review(second["id"], second["version"], PRODUCT, "product_verified").json()
        if stage == "compliance":
            second = _ready_for_compliance(h, second)
    target, wrong = (second, first) if stage in {"pending", "synced"} else (first, second)
    preview = h.preview_impact(wrong, actor=PRODUCT)
    assert preview.status_code == (412 if wrong is first else 200)
    scope = {"pause_scope": {"new_subscriptions": "stop", "existing_services": "keep_active"}}
    before = h.repository.snapshot()
    denied = h.review(wrong["id"], wrong["version"], PRODUCT, "pause", extra=scope)
    assert (denied.status_code, denied.json().get("code")) == (409, "catalog_not_controlling_revision")
    assert h.repository.snapshot() == before
    for page in (h.list_staff(), h.history(wrong["id"])):
        offered = {row["id"] for row in page.json()["items"] if "pause" in row["allowed_actions"]}
        assert offered == {target["id"]}
    assert "pause" not in h.get_staff(wrong["id"]).json()["allowed_actions"]
    if wrong is first:
        returned = h.review(first["id"], first["version"], PRODUCT, "request_changes")
        assert returned.status_code == 409 and h.repository.snapshot() == before
    else:
        assert "request_changes" in h.get_staff(second["id"]).json()["allowed_actions"]

    # A pending receipt may leave v1 visible, but only the newest approval can withdraw the model.
    visible, = h.list_public().json()["items"]
    assert visible["id"] == (second if stage == "synced" else first)["id"]
    stopped = h.review(target["id"], target["version"], PRODUCT, "pause", extra=scope)
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["service_restriction"]["new_subscriptions"] == "stop"
    assert h.resume_readiness(stopped.json()).status_code == 200
    if stage == "pending":
        assert h.check_sync(second).status_code == 412
    assert not h.list_public().json()["items"]
    for version in (1, 2):
        assert h.service.blocked_for_sale(TENANT_ID, {"model-a": (version, f"description-v{version}")}) == {"model-a"}


def test_uc02_b_n01_g06_material_risk_change_approval_emits_affected_member_reevaluation_handoff(
    harness: CatalogHarness,
):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, risk_level="moderate"))
    _ensure(a_v1_in.status_code == 202, f"v1 intake failed: {a_v1_in.status_code}")
    harness.approve_through_http(a_v1_in.json(), ensure_mode=True)
    harness.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", uuid4(), 1),))

    a_v2_in = harness.ingest(
        _snapshot("model-a", source_version=2, risk_level="high", risk_disclosure_version="risk-disclosure-v2"),
    )
    _ensure(a_v2_in.status_code == 202, f"v2 intake failed: {a_v2_in.status_code}")
    v2 = a_v2_in.json()
    p2 = harness.review(v2["id"], 1, PRODUCT, "product_verified")
    _ensure(p2.status_code == 200, f"product_verified failed: {p2.status_code}")
    r2 = harness.review(v2["id"], 2, RESEARCH, "research_verified")
    _ensure(r2.status_code == 200, f"research_verified failed: {r2.status_code}")

    before_outbox = set(harness.repository.snapshot().outbox.keys())
    c2 = harness.review(v2["id"], 3, COMPLIANCE, "compliance_approved", extra=harness.treatment(r2.json()))
    _ensure(c2.status_code == 200, f"compliance_approved failed: {c2.status_code}: {c2.text}")
    after_snap = harness.repository.snapshot()
    new_events = [after_snap.outbox[k] for k in after_snap.outbox.keys() - before_outbox]
    assert any(
        e.event_type == "portfolio.catalog_reassessment_required" and e.payload["affected_service_refs"]
        for e in new_events
    ), f"material risk change approval only emitted {[(e.event_type, sorted(e.payload)) for e in new_events]}"


def test_uc02_b_n01_g07_routine_snapshot_update_skips_full_reapproval_workflow(harness: CatalogHarness):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, risk_level="moderate", description_version="desc-v1"))
    _ensure(a_v1_in.status_code == 202, f"v1 intake failed: {a_v1_in.status_code}")
    harness.approve_through_http(a_v1_in.json(), ensure_mode=True)

    a_v2_in = harness.ingest(
        _snapshot(
            "model-a", source_version=2, risk_level="moderate", description_version="desc-v1",
            source_occurred_at="2026-12-20T09:00:00Z", risk_as_of="2026-12-20T08:00:00Z",
            perf_as_of="2026-12-20T08:00:00Z", return_bps=380,
        ),
    )
    _ensure(a_v2_in.status_code == 202, f"v2 intake failed: {a_v2_in.status_code}")
    v2 = a_v2_in.json()
    assert v2["listing_state"] != "pending_product", (
        f"routine metric-only snapshot entered full review queue: listing_state={v2['listing_state']}"
    )


def test_uc02_b_e01_g08_copy_only_revision_records_backend_change_classification(harness: CatalogHarness):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, display_name="平衡模型", risk_level="moderate"))
    _ensure(a_v1_in.status_code == 202, f"v1 intake failed: {a_v1_in.status_code}")
    harness.approve_through_http(a_v1_in.json(), ensure_mode=True)

    a_v2_in = harness.ingest(
        _snapshot(
            "model-a", source_version=2, display_name="平衡模型（更名）", risk_level="moderate",
            description_version="desc-v2", description_text="僅修正名稱。",
        ),
    )
    _ensure(a_v2_in.status_code == 202, f"v2 intake failed: {a_v2_in.status_code}")
    approved_v2 = harness.approve_through_http(a_v2_in.json(), ensure_mode=True)
    assert "change_classification" in approved_v2, (
        f"backend catalog response omits change_classification: keys={sorted(approved_v2)}"
    )


def test_uc02_b_e02_g09_risk_increase_without_treatment_plan_blocks_approval(
    harness: CatalogHarness,
):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, risk_level="moderate"))
    _ensure(a_v1_in.status_code == 202, f"v1 intake failed: {a_v1_in.status_code}")
    harness.approve_through_http(a_v1_in.json(), ensure_mode=True)
    harness.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", uuid4(), 1),))

    a_v2_in = harness.ingest(
        _snapshot("model-a", source_version=2, risk_level="very_high", risk_disclosure_version="risk-disclosure-v2"),
    )
    _ensure(a_v2_in.status_code == 202, f"v2 intake failed: {a_v2_in.status_code}")
    v2 = a_v2_in.json()
    p2 = harness.review(v2["id"], 1, PRODUCT, "product_verified")
    _ensure(p2.status_code == 200, f"product_verified failed: {p2.status_code}")
    r2 = harness.review(v2["id"], 2, RESEARCH, "research_verified")
    _ensure(r2.status_code == 200, f"research_verified failed: {r2.status_code}")

    resp = harness.review(v2["id"], 3, COMPLIANCE, "compliance_approved")
    assert resp.status_code in (409, 422), (
        f"risk increase approved without treatment plan: status={resp.status_code}, "
        f"state={resp.json().get('listing_state')}"
    )


# ------------------------------------------------------------------ UC-02-C

_UNSET: Any = object()


def _resume_payload(
    record: dict[str, Any],
    clock: SyntheticClock,
    *,
    service_impact_sha256: str,
    resumed_service_refs: list[str] | None = None,
    excluded_service_refs: list[dict[str, str]] | None = None,
    research_review_id: Any = _UNSET,
    source_recovery_evidence_ref: str | None = "synthetic://source-recovery/v1",
    policy_decision_refs: dict[str, str] | None = None,
    source_freshness_valid_until: str | None = None,
    reason_code: str = "ux5_catalog_resume",
    evidence_ref: str | None = None,
    new_subscriptions: str = "resume",
    existing_services: str = "resume_verified",
    replay_stale_signals: bool = False,
) -> dict[str, Any]:
    pause_review_id = next(r["id"] for r in reversed(record["reviews"]) if r["action"] == "pause")
    if research_review_id is _UNSET:
        research_review_id = next(
            (r["id"] for r in reversed(record["reviews"]) if r["action"] == "research_verified"),
            None,
        )
    valid_until = source_freshness_valid_until or (
        (clock.now + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    )
    return {
        "reason_code": reason_code,
        "evidence_ref": evidence_ref or f"synthetic://resume-evidence/{uuid4().hex}",
        "pause_review_id": pause_review_id,
        "research_review_id": research_review_id,
        "source_recovery_evidence_ref": source_recovery_evidence_ref,
        "source_freshness_valid_until": valid_until,
        "policy_decision_refs": (
            policy_decision_refs
            if policy_decision_refs is not None
            else {
                "data_freshness": "synthetic://policy/freshness-v1",
                "display_rights": "synthetic://policy/rights-v1",
            }
        ),
        "service_impact_sha256": service_impact_sha256,
        "resume_scope": {
            "new_subscriptions": new_subscriptions,
            "existing_services": existing_services,
            "replay_stale_signals": replay_stale_signals,
        },
        "resumed_service_refs": [] if resumed_service_refs is None else list(resumed_service_refs),
        "excluded_service_refs": [] if excluded_service_refs is None else list(excluded_service_refs),
    }


def test_uc02_c_n01_pause_model_a_keeps_model_b_live_and_conditional_resume_restores_only_valid_scope(
    harness: CatalogHarness,
):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, risk_level="moderate"))
    b_v1_in = harness.ingest(_snapshot("model-b", source_version=1, display_name="保守模型", risk_level="low"))
    assert a_v1_in.status_code == 202 and b_v1_in.status_code == 202
    a_v1 = harness.approve_through_http(a_v1_in.json())
    b_v1 = harness.accept(harness.approve_through_http(b_v1_in.json()))

    svc_a, app_a, svc_b = uuid4(), uuid4(), uuid4()
    harness.links.set_links("model-a", (
        ServiceLink(TENANT_ID, "model-a", "active_service", svc_a, 1),
        ServiceLink(TENANT_ID, "model-a", "pending_signature", app_a, 1),
    ))
    harness.links.set_links("model-b", (
        ServiceLink(TENANT_ID, "model-b", "active_service", svc_b, 1),
    ))

    b_events_before = [
        e for e in harness.repository.snapshot().outbox.values()
        if e.payload.get("portfolio_ref") == "model-b"
    ]

    # Pause model-a; model-b remains live and completely untouched.
    pause_resp = harness.review(
        a_v1["id"], 4, SUPERVISOR, "pause",
        reason_code="source_outage", note="來源異常暫停 model-a",
    )
    assert pause_resp.status_code == 200, pause_resp.text
    assert pause_resp.headers["ETag"] == '"5"'
    a_paused = pause_resp.json()
    assert a_paused["listing_state"] == "paused"
    assert a_paused["version"] == 5
    assert [i["portfolio_ref"] for i in harness.list_public().json()["items"]] == ["model-b"]
    assert harness.get_staff(b_v1["id"]).json() == b_v1
    assert [
        e for e in harness.repository.snapshot().outbox.values()
        if e.payload.get("portfolio_ref") == "model-b"
    ] == b_events_before

    # Readiness check is read-only and flags pre-pause research review.
    snap_before_readiness = harness.repository.snapshot()
    readiness_before = harness.resume_readiness(a_paused, actor=SUPERVISOR)
    assert readiness_before.status_code == 200, readiness_before.text
    rd_before = readiness_before.json()
    assert rd_before["restriction_retained"] is True
    by_cond_before = {c["condition"]: c for c in rd_before["conditions"]}
    assert by_cond_before["research_review"]["reason"] == "review_predates_pause"
    assert harness.repository.snapshot() == snap_before_readiness

    # Advance clock and record post-pause research clearance (keeps listing paused).
    harness.clock.advance(60)
    confirm_resp = harness.confirm_resume_risk(a_paused, actor=RESEARCH)
    assert confirm_resp.status_code == 200
    a_confirmed = confirm_resp.json()
    assert a_confirmed["version"] == 6
    assert a_confirmed["listing_state"] == "paused"
    snap_confirmed = harness.repository.snapshot()
    assert (snap_confirmed.audit_events[-1].action, snap_confirmed.audit_events[-1].result) == (
        "catalog.confirm_resume_risk", "accepted",
    )
    latest_event_after_confirm = max(
        (e for e in snap_confirmed.outbox.values() if e.aggregate_id == a_v1["id"]),
        key=lambda e: e.sequence_no,
    )
    assert latest_event_after_confirm.event_type == "portfolio.catalog_research_verified"

    # Read fresh preview digest as the resuming supervisor.
    readiness_after = harness.resume_readiness(a_confirmed, actor=SUPERVISOR)
    assert readiness_after.status_code == 200, readiness_after.text
    preview_sha = readiness_after.json()["service_impact"]["preview_sha256"]
    payload = _resume_payload(
        a_confirmed, harness.clock,
        service_impact_sha256=preview_sha,
        resumed_service_refs=[str(svc_a)],
    )

    # Replaying stale signals on resume is forbidden and leaves storage untouched.
    stale_replay = harness.resume(
        a_confirmed,
        {**payload, "resume_scope": {**payload["resume_scope"], "replay_stale_signals": True}},
        actor=SUPERVISOR,
    )
    assert stale_replay.status_code == 422, stale_replay.text
    assert stale_replay.json()["code"] == "catalog_stale_signal_replay_forbidden"
    assert harness.repository.snapshot() == snap_confirmed

    # Valid conditional resume restores only model-a and verified active scope.
    resume_resp = harness.resume(a_confirmed, payload, actor=SUPERVISOR, key="uc02-c-n01-resume-1")
    assert resume_resp.status_code == 200, resume_resp.text
    assert resume_resp.headers["ETag"] == '"7"'
    assert resume_resp.headers["Idempotency-Replayed"] == "false"
    resumed = resume_resp.json()
    assert resumed["listing_state"] == "approved"
    assert resumed["version"] == 7
    summary = resumed["resume_summary"]
    assert summary["resumed_service_refs"] == [str(svc_a)]
    assert summary["deferred_application_refs"] == [str(app_a)]
    assert summary["non_resumable_services"] == []
    assert summary["replay_stale_signals"] is False

    assert {i["portfolio_ref"] for i in harness.list_public().json()["items"]} == {"model-b"}
    assert harness.get_staff(b_v1["id"]).json() == b_v1
    snap_resumed = harness.repository.snapshot()
    assert [
        e for e in snap_resumed.outbox.values()
        if e.payload.get("portfolio_ref") == "model-b"
    ] == b_events_before
    assert (snap_resumed.audit_events[-1].action, snap_resumed.audit_events[-1].result) == (
        "catalog.resume", "accepted",
    )
    latest_event = max(
        (e for e in snap_resumed.outbox.values() if e.aggregate_id == a_v1["id"]),
        key=lambda e: e.sequence_no,
    )
    assert latest_event.event_type == "portfolio.catalog_resumed"
    assert latest_event.payload["replay_stale_signals"] is False
    assert latest_event.payload["resumed_service_refs"] == [str(svc_a)]

    # Exact idempotent replay returns original receipt without extra writes.
    replay_resp = harness.resume(a_confirmed, payload, actor=SUPERVISOR, key="uc02-c-n01-resume-1")
    assert replay_resp.status_code == 200, replay_resp.text
    assert replay_resp.headers["Idempotency-Replayed"] == "true"
    assert replay_resp.json() == resumed
    assert harness.repository.snapshot() == snap_resumed
    harness.accept(resumed)
    assert {i["portfolio_ref"] for i in harness.list_public().json()["items"]} == {"model-a", "model-b"}


def test_uc02_c_e01_source_recovered_without_research_risk_clearance_stays_paused_until_authorized_clearance(
    harness: CatalogHarness,
):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, risk_level="moderate"))
    assert a_v1_in.status_code == 202
    a_v1 = harness.approve_through_http(a_v1_in.json())
    svc_a = uuid4()
    harness.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", svc_a, 1),))

    pause_resp = harness.review(a_v1["id"], 4, SUPERVISOR, "pause", reason_code="source_outage")
    assert pause_resp.status_code == 200
    a_paused = pause_resp.json()
    harness.clock.advance(60)

    readiness_resp = harness.resume_readiness(a_paused, actor=SUPERVISOR)
    assert readiness_resp.status_code == 200
    preview_sha = readiness_resp.json()["service_impact"]["preview_sha256"]

    # Source recovery evidence without post-pause research confirmation stays paused.
    snap_paused = harness.repository.snapshot()
    blocked_resume = harness.resume(
        a_paused,
        _resume_payload(
            a_paused, harness.clock,
            service_impact_sha256=preview_sha,
            resumed_service_refs=[str(svc_a)],
            research_review_id=None,
        ),
        actor=SUPERVISOR,
    )
    assert blocked_resume.status_code == 409, blocked_resume.text
    assert blocked_resume.json()["code"] == "catalog_resume_conditions_unmet"
    assert "research_review:review_predates_pause" in blocked_resume.json()["detail"]
    assert harness.repository.snapshot() == snap_paused
    assert harness.list_public().json()["items"] == []

    # Non-research role cannot clear risk; denial is audited and state stays paused.
    assert harness.confirm_resume_risk(a_paused, actor=PRODUCT).status_code == 403
    snap_after_denial = harness.repository.snapshot()
    assert (snap_after_denial.audit_events[-1].action, snap_after_denial.audit_events[-1].result) == (
        "catalog.confirm_resume_risk", "denied",
    )
    assert harness.get_staff(a_paused["id"]).json()["version"] == 5
    assert harness.get_staff(a_paused["id"]).json()["listing_state"] == "paused"

    # Second model: technically recovered source with changed risk stays unmet on risk_level.
    r_v1_in = harness.ingest(_snapshot("model-r", source_version=1, display_name="風險異動模型", risk_level="moderate"))
    assert r_v1_in.status_code == 202
    r_v1 = harness.approve_through_http(r_v1_in.json())
    r_paused = harness.review(r_v1["id"], 4, SUPERVISOR, "pause", reason_code="source_outage").json()
    harness.clock.advance(60)
    r_v2_in = harness.ingest(
        _snapshot(
            "model-r", source_version=2, display_name="風險異動模型", risk_level="high",
            source_occurred_at="2026-12-20T09:00:00Z", risk_as_of="2026-12-20T08:00:00Z",
            perf_as_of="2026-12-20T08:00:00Z",
        ),
    )
    assert r_v2_in.status_code == 202
    r_rd = harness.resume_readiness(r_paused, actor=SUPERVISOR)
    assert r_rd.status_code == 200, r_rd.text
    r_rd_data = r_rd.json()
    assert r_rd_data["restriction_retained"] is True
    r_conds = {c["condition"]: c for c in r_rd_data["conditions"]}
    assert r_conds["source_recovery"]["status"] == "satisfied"
    assert r_conds["risk_level"]["status"] == "unmet"
    assert r_conds["risk_level"]["reason"] == "risk_level_changed"
    assert r_conds["risk_level"]["pending_role"] == "research_supervisor"

    # Authorized research clearance followed by supervisor resume restores only model-a.
    confirm_resp = harness.confirm_resume_risk(a_paused, actor=RESEARCH)
    assert confirm_resp.status_code == 200
    a_confirmed = confirm_resp.json()
    assert a_confirmed["version"] == 6
    assert a_confirmed["listing_state"] == "paused"
    fresh_rd = harness.resume_readiness(a_confirmed, actor=SUPERVISOR)
    assert fresh_rd.status_code == 200
    final_resume = harness.resume(
        a_confirmed,
        _resume_payload(
            a_confirmed, harness.clock,
            service_impact_sha256=fresh_rd.json()["service_impact"]["preview_sha256"],
            resumed_service_refs=[str(svc_a)],
        ),
        actor=SUPERVISOR,
    )
    assert final_resume.status_code == 200, final_resume.text
    assert final_resume.json()["version"] == 7
    assert final_resume.json()["listing_state"] == "approved"
    assert harness.list_public().json()["items"] == []
    snap_final = harness.repository.snapshot()
    assert (snap_final.audit_events[-1].action, snap_final.audit_events[-1].result) == ("catalog.resume", "accepted")
    a_last_event = max(
        (e for e in snap_final.outbox.values() if e.aggregate_id == a_v1["id"]),
        key=lambda e: e.sequence_no,
    )
    assert a_last_event.event_type == "portfolio.catalog_resumed"
    harness.accept(final_resume.json())
    assert [i["portfolio_ref"] for i in harness.list_public().json()["items"]] == ["model-a"]


def test_uc02_c_e02_services_ended_after_pause_leave_verified_set_and_cannot_be_resumed(
    harness: CatalogHarness,
):
    """Ended services are refused because they left the verified active set.

    No termination status reaches the catalog yet; that projection is gap G13.
    """
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, risk_level="moderate"))
    assert a_v1_in.status_code == 202
    a_v1 = harness.approve_through_http(a_v1_in.json())

    svc_active, svc_terminated, svc_unsubscribed, app_pending = uuid4(), uuid4(), uuid4(), uuid4()
    still_valid = (
        ServiceLink(TENANT_ID, "model-a", "active_service", svc_active, 1),
        ServiceLink(TENANT_ID, "model-a", "pending_signature", app_pending, 1),
    )
    harness.links.set_links("model-a", (
        *still_valid,
        ServiceLink(TENANT_ID, "model-a", "active_service", svc_terminated, 1),
        ServiceLink(TENANT_ID, "model-a", "active_service", svc_unsubscribed, 1),
    ))

    # All three services are verified as active when the model is paused.
    a_paused = harness.review(a_v1["id"], 4, SUPERVISOR, "pause", reason_code="source_outage").json()
    harness.clock.advance(60)
    a_confirmed = harness.confirm_resume_risk(a_paused, actor=RESEARCH).json()
    rd_at_pause = harness.resume_readiness(a_confirmed, actor=SUPERVISOR)
    assert rd_at_pause.status_code == 200
    impact_at_pause = rd_at_pause.json()["service_impact"]
    assert {row["id"] for row in impact_at_pause["active_services"]["items"]} == {
        str(svc_active), str(svc_terminated), str(svc_unsubscribed),
    }

    # Two of them end during the pause and leave the verified active set.
    harness.links.set_links("model-a", still_valid)
    snap_before = harness.repository.snapshot()
    all_refs = [str(svc_active), str(svc_terminated), str(svc_unsubscribed)]
    stale_preview = harness.resume(
        a_confirmed,
        _resume_payload(
            a_confirmed, harness.clock,
            service_impact_sha256=impact_at_pause["preview_sha256"],
            resumed_service_refs=all_refs,
        ),
        actor=SUPERVISOR,
    )
    assert stale_preview.status_code == 412, stale_preview.text
    assert stale_preview.json()["code"] == "stale_version"
    assert harness.repository.snapshot() == snap_before

    rd = harness.resume_readiness(a_confirmed, actor=SUPERVISOR)
    assert rd.status_code == 200
    impact = rd.json()["service_impact"]
    assert [row["id"] for row in impact["active_services"]["items"]] == [str(svc_active)]
    preview_sha = impact["preview_sha256"]
    assert preview_sha != impact_at_pause["preview_sha256"]

    # With the fresh digest, either ended service in the resumed list is rejected.
    for ended_ref in (svc_terminated, svc_unsubscribed):
        bad = harness.resume(
            a_confirmed,
            _resume_payload(
                a_confirmed, harness.clock,
                service_impact_sha256=preview_sha,
                resumed_service_refs=[str(svc_active), str(ended_ref)],
            ),
            actor=SUPERVISOR,
        )
        assert bad.status_code == 409, bad.text
        assert bad.json()["code"] == "catalog_resume_scope_invalid"
        assert harness.repository.snapshot() == snap_before

    # Omitting a verified active service without exclusion is rejected.
    incomplete = harness.resume(
        a_confirmed,
        _resume_payload(
            a_confirmed, harness.clock,
            service_impact_sha256=preview_sha,
            resumed_service_refs=[],
            excluded_service_refs=[],
        ),
        actor=SUPERVISOR,
    )
    assert incomplete.status_code == 409, incomplete.text
    assert incomplete.json()["code"] == "catalog_resume_scope_incomplete"
    assert harness.repository.snapshot() == snap_before

    # Valid resume records the ended services as excluded and replays no stale signal.
    payload = _resume_payload(
        a_confirmed, harness.clock,
        service_impact_sha256=preview_sha,
        resumed_service_refs=[str(svc_active)],
        excluded_service_refs=[
            {"service_ref": str(svc_terminated), "reason": "contract_terminated"},
            {"service_ref": str(svc_unsubscribed), "reason": "member_unsubscribed"},
        ],
    )
    ok = harness.resume(a_confirmed, payload, actor=SUPERVISOR, key="uc02-c-e02-resume-1")
    assert ok.status_code == 200, ok.text
    resumed = ok.json()
    assert resumed["version"] == 7
    assert resumed["listing_state"] == "approved"
    summary = resumed["resume_summary"]
    assert summary["resumed_service_refs"] == [str(svc_active)]
    assert summary["deferred_application_refs"] == [str(app_pending)]
    assert summary["replay_stale_signals"] is False
    excluded_by_ref = {row["service_ref"]: row for row in summary["non_resumable_services"]}
    assert excluded_by_ref == {
        str(svc_terminated): {
            "service_ref": str(svc_terminated),
            "reason": "contract_terminated",
            "resumable": False,
            "in_service_impact": False,
        },
        str(svc_unsubscribed): {
            "service_ref": str(svc_unsubscribed),
            "reason": "member_unsubscribed",
            "resumable": False,
            "in_service_impact": False,
        },
    }

    snap_after = harness.repository.snapshot()
    event = max(
        (e for e in snap_after.outbox.values() if e.aggregate_id == a_v1["id"]),
        key=lambda e: e.sequence_no,
    )
    assert event.event_type == "portfolio.catalog_resumed"
    assert event.payload["resumed_service_refs"] == [str(svc_active)]
    assert event.payload["non_resumable_services"] == summary["non_resumable_services"]
    assert event.payload["replay_stale_signals"] is False

    replay = harness.resume(a_confirmed, payload, actor=SUPERVISOR, key="uc02-c-e02-resume-1")
    assert replay.status_code == 200, replay.text
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == resumed
    assert harness.repository.snapshot() == snap_after


def test_uc02_c_n01_g10_pause_separates_new_sub_and_existing_service_scope_and_projects_pending_deliveries(
    harness: CatalogHarness,
):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, risk_level="moderate"))
    _ensure(a_v1_in.status_code == 202, f"v1 intake failed: {a_v1_in.status_code}")
    a_v1 = harness.approve_through_http(a_v1_in.json(), ensure_mode=True)
    harness.links.set_links("model-a", (
        ServiceLink(TENANT_ID, "model-a", "active_service", uuid4(), 1),
        ServiceLink(TENANT_ID, "model-a", "pending_signature", uuid4(), 1),
    ))

    impact_resp = harness.preview_impact(a_v1, actor=SUPERVISOR)
    _ensure(impact_resp.status_code == 200, f"service-impact failed: {impact_resp.status_code}")
    impact = impact_resp.json()
    pause_resp = harness.review(
        a_v1["id"], 4, SUPERVISOR, "pause",
        extra={"pause_scope": {"new_subscriptions": "pause", "existing_services": "keep_active"}},
    )
    assert pause_resp.status_code == 200 and "pending_deliveries" in impact, (
        f"pause rejected scope (status={pause_resp.status_code}, body={pause_resp.json()}) "
        f"and service-impact omitted pending_deliveries (keys={sorted(impact)})"
    )


def test_uc02_c_n01_g11_confirm_resume_risk_has_registered_http_route():
    ops = [op for _, _, op in ROUTES]
    assert "confirm_resume_risk" in ops, (
        f"confirm_resume_risk has no HTTP route in ROUTES; registered operations={ops}"
    )


def test_uc02_c_e01_g12_newer_approval_after_pause_requires_recorded_resume_scope_before_publication(
    harness: CatalogHarness,
):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, risk_level="moderate"))
    _ensure(a_v1_in.status_code == 202, f"v1 intake failed: {a_v1_in.status_code}")
    a_v1 = harness.approve_through_http(a_v1_in.json(), ensure_mode=True)
    harness.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", uuid4(), 1),))

    pause_resp = harness.review(a_v1["id"], 4, SUPERVISOR, "pause", reason_code="source_outage")
    _ensure(pause_resp.status_code == 200, f"pause failed: {pause_resp.status_code}")
    _ensure(harness.list_public().json()["items"] == [], "paused model is still public")
    harness.clock.advance(60)

    v2_in = harness.ingest(
        _snapshot(
            "model-a", source_version=2, risk_level="moderate",
            source_occurred_at="2026-12-20T09:00:00Z", risk_as_of="2026-12-20T08:00:00Z",
            perf_as_of="2026-12-20T08:00:00Z",
        ),
    )
    _ensure(v2_in.status_code == 202 and v2_in.json()["listing_state"] == "pending_product", f"v2 intake failed: {v2_in.text}")
    v2 = v2_in.json()
    p2 = harness.review(v2["id"], 1, PRODUCT, "product_verified")
    _ensure(p2.status_code == 200, f"product_verified failed: {p2.status_code}")
    r2 = harness.review(v2["id"], 2, RESEARCH, "research_verified")
    _ensure(r2.status_code == 200, f"research_verified failed: {r2.status_code}")

    # A fix may refuse this approval, keep the model closed, or publish v2 with a recorded scope.
    c2 = harness.review(v2["id"], 3, COMPLIANCE, "compliance_approved")
    _ensure(c2.status_code in (200, 409), f"compliance_approved unexpected: {c2.status_code}: {c2.text}")
    v1_state = harness.get_staff(a_v1["id"]).json()["listing_state"]
    _ensure(v1_state == "paused", f"v1 left its pause: {v1_state}")
    if c2.status_code == 200:
        harness.accept(c2.json())
    public = harness.list_public()
    _ensure(public.status_code == 200, f"public list failed: {public.status_code}")
    public_versions = [row["listing_version"] for row in public.json()["items"]]
    events = list(harness.repository.snapshot().outbox.values())
    resumed_events = [e for e in events if e.event_type == "portfolio.catalog_resumed"]
    scoped_events = [e for e in events if {"resume_scope", "non_resumable_services"} <= e.payload.keys()]
    assert public_versions == [] or scoped_events, (
        f"paused model republished without a recorded resume scope: v1={v1_state}, "
        f"public_versions={public_versions}, scoped_events={len(scoped_events)}, "
        f"catalog_resumed_events={len(resumed_events)}, resume_summary_present={'resume_summary' in c2.json()}"
    )


def _payload(harness: CatalogHarness, event_type: str) -> dict[str, Any]:
    """The latest payload of one event type, checked against the published event contract."""
    payload = [e.payload for e in harness.repository.snapshot().outbox.values() if e.event_type == event_type][-1]
    schema = json.loads((EVENT_SCHEMAS / f"{event_type}.v1.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema["properties"]["payload"], format_checker=FormatChecker()).validate(payload)
    return payload


def test_uc02_c_n01_scheduled_reopening_tells_consumers_when_it_takes_effect(harness: CatalogHarness):
    v1 = harness.approve_through_http(harness.ingest(_snapshot("model-a", source_version=1)).json(), ensure_mode=True)
    paused = harness.review(v1["id"], 4, SUPERVISOR, "pause", reason_code="source_outage")
    _ensure(paused.status_code == 200, f"pause failed: {paused.status_code}")
    harness.clock.advance(60)
    v2 = harness.ingest(_snapshot(
        "model-a", source_version=2, source_occurred_at="2026-12-20T09:00:00Z",
        risk_as_of="2026-12-20T08:00:00Z", perf_as_of="2026-12-20T08:00:00Z",
    )).json()
    for version, actor, action in ((1, PRODUCT, "product_verified"), (2, RESEARCH, "research_verified")):
        _ensure(harness.review(v2["id"], version, actor, action).status_code == 200, f"{action} failed")
    starts = harness.clock.now + timedelta(days=2)
    approved = harness.review(
        v2["id"], 3, COMPLIANCE, "compliance_approved", extra={"effective_at": starts.isoformat()},
    )
    _ensure(approved.status_code == 200, f"scheduled approval failed: {approved.text}")

    harness.accept(approved.json())
    # The model is still paused, so the event must not read as an immediate reopening.
    assert harness.list_public().json()["items"] == []
    stated = _payload(harness, "portfolio.catalog_approved")["effective_at"]
    assert datetime.fromisoformat(stated.replace("Z", "+00:00")) == starts
    assert _payload(harness, "portfolio.catalog_resumed")["effective_at"] == stated

    harness.clock.advance(2 * 24 * 3600)
    assert [row["listing_version"] for row in harness.list_public().json()["items"]] == [2]


def test_uc02_c_n01_resuming_before_the_approved_start_keeps_that_start(harness: CatalogHarness):
    v1 = harness.ingest(_snapshot("model-a", source_version=1)).json()
    for version, actor, action in ((1, PRODUCT, "product_verified"), (2, RESEARCH, "research_verified")):
        _ensure(harness.review(v1["id"], version, actor, action).status_code == 200, f"{action} failed")
    starts = harness.clock.now + timedelta(days=2)
    scheduled = harness.review(
        v1["id"], 3, COMPLIANCE, "compliance_approved", extra={"effective_at": starts.isoformat()},
    )
    _ensure(scheduled.status_code == 200, f"scheduled approval failed: {scheduled.text}")
    paused = harness.review(v1["id"], 4, SUPERVISOR, "pause", reason_code="source_outage")
    _ensure(paused.status_code == 200, f"pause failed: {paused.status_code}")
    harness.clock.advance(60)
    confirmed = harness.confirm_resume_risk(paused.json())
    _ensure(confirmed.status_code == 200, f"risk confirmation failed: {confirmed.text}")
    record = confirmed.json()
    readiness = harness.resume_readiness(record).json()
    resumed = harness.resume(record, _resume_payload(
        record, harness.clock, service_impact_sha256=readiness["service_impact"]["preview_sha256"],
        resumed_service_refs=[],
        source_freshness_valid_until=(starts + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
    ))
    _ensure(resumed.status_code == 200, f"resume failed: {resumed.text}")

    stated = _payload(harness, "portfolio.catalog_resumed")["effective_at"]
    assert datetime.fromisoformat(stated.replace("Z", "+00:00")) == starts
    assert harness.list_public().json()["items"] == []


def test_uc02_c_e02_g13_service_impact_projects_terminated_or_unsubscribed_as_non_resumable(
    harness: CatalogHarness,
):
    a_v1_in = harness.ingest(_snapshot("model-a", source_version=1, risk_level="moderate"))
    _ensure(a_v1_in.status_code == 202, f"v1 intake failed: {a_v1_in.status_code}")
    a_v1 = harness.approve_through_http(a_v1_in.json(), ensure_mode=True)
    pause_resp = harness.review(a_v1["id"], 4, SUPERVISOR, "pause", reason_code="source_outage")
    _ensure(pause_resp.status_code == 200, f"pause failed: {pause_resp.status_code}")
    a_paused = pause_resp.json()

    harness.links.set_links("model-a", (
        ServiceLink(TENANT_ID, "model-a", "active_service", uuid4(), 1),
        ServiceLink(TENANT_ID, "model-a", "contract_terminated", uuid4(), 1),  # type: ignore[arg-type]
    ))
    resp = harness.preview_impact(a_paused, actor=SUPERVISOR)
    _ensure(resp.status_code == 200, f"service-impact HTTP error: {resp.status_code}")
    impact = resp.json()
    assert impact["status"] == "known" and "non_resumable_services" in impact, (
        f"service-impact turned whole projection unknown instead of projecting non_resumable_services: "
        f"status={impact.get('status')}, reason={impact.get('reason')}, keys={sorted(impact)}"
    )


# ------------------------------------------------------------ negative suite


def _assert_forbidden_no_mutation(harness: CatalogHarness, resp, before, actor: ActorContext) -> None:
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "forbidden"
    after = harness.repository.snapshot()
    assert after.records == before.records
    assert after.outbox == before.outbox
    assert after.idempotency == before.idempotency
    assert len(after.audit_events) == len(before.audit_events) + 1
    assert after.audit_events[:-1] == before.audit_events
    denial = after.audit_events[-1]
    assert denial.actor_id == actor.actor_id
    assert denial.result == "denied"


def test_negative_unauthorized_stale_version_and_idempotent_replay_across_catalog_lifecycle(harness: CatalogHarness):
    # 1. Unauthorized denials leave records/outbox/idempotency untouched and append 1 denied audit each.
    payload_a = _snapshot("model-a", source_version=1)
    snap = harness.repository.snapshot()
    _assert_forbidden_no_mutation(harness, harness.ingest(payload_a, actor=PRODUCT), snap, PRODUCT)
    snap = harness.repository.snapshot()
    _assert_forbidden_no_mutation(harness, harness.list_staff(actor=MEMBER), snap, MEMBER)
    snap = harness.repository.snapshot()
    _assert_forbidden_no_mutation(harness, harness.list_public(actor=PRODUCT), snap, PRODUCT)

    a_v1 = harness.ingest(payload_a).json()
    snap = harness.repository.snapshot()
    _assert_forbidden_no_mutation(
        harness, harness.review(a_v1["id"], 1, RESEARCH, "product_verified"), snap, RESEARCH,
    )
    snap = harness.repository.snapshot()
    _assert_forbidden_no_mutation(
        harness, harness.review(a_v1["id"], 1, RESEARCH, "pause"), snap, RESEARCH,
    )
    snap = harness.repository.snapshot()
    _assert_forbidden_no_mutation(
        harness, harness.preview_impact(a_v1, actor=SUPERVISOR_NO_SCOPE), snap, SUPERVISOR_NO_SCOPE,
    )

    a_approved = harness.approve_through_http(a_v1)
    a_paused = harness.review(a_approved["id"], 4, SUPERVISOR, "pause", reason_code="source_outage").json()
    snap = harness.repository.snapshot()
    _assert_forbidden_no_mutation(
        harness, harness.resume_readiness(a_paused, actor=SUPERVISOR_NO_SCOPE), snap, SUPERVISOR_NO_SCOPE,
    )
    for bad_actor in (PRODUCT, RESEARCH):
        snap = harness.repository.snapshot()
        _assert_forbidden_no_mutation(
            harness,
            harness.resume(
                a_paused,
                _resume_payload(a_paused, harness.clock, service_impact_sha256="0" * 64),
                actor=bad_actor,
            ),
            snap,
            bad_actor,
        )

    # 2. Missing precondition (428) and stale version (412) rejections leave storage untouched.
    b_v1 = harness.ingest(_snapshot("model-b", source_version=1)).json()
    snap_b1 = harness.repository.snapshot()
    harness._as(PRODUCT)
    missing_if_match = harness.client.post(
        f"/api/v1/catalog/portfolios/{b_v1['id']}/reviews",
        json={"action": "product_verified", "reason_code": "checked", "evidence_ref": "synthetic://ev/1"},
        headers={"Idempotency-Key": "neg-missing-etag"},
    )
    assert missing_if_match.status_code == 428
    assert missing_if_match.json()["code"] == "precondition_required"
    assert harness.repository.snapshot() == snap_b1

    review_body_b = {"action": "product_verified", "reason_code": "neg_check", "evidence_ref": "synthetic://ev/b1"}
    b_v2_resp = harness.review(
        b_v1["id"], 1, PRODUCT, "product_verified",
        key="neg-review-1", reason_code="neg_check", evidence_ref="synthetic://ev/b1",
    )
    assert b_v2_resp.status_code == 200
    snap_b2 = harness.repository.snapshot()

    stale_review = harness.review(b_v1["id"], 1, RESEARCH, "research_verified", key="neg-review-stale")
    assert stale_review.status_code == 412
    assert stale_review.json()["code"] == "stale_version"
    assert stale_review.json()["current_version"] == 2
    assert harness.repository.snapshot() == snap_b2

    stale_impact = harness.preview_impact({**b_v2_resp.json(), "version": 1}, actor=RESEARCH)
    assert stale_impact.status_code == 412
    assert stale_impact.json()["code"] == "stale_version"
    assert harness.repository.snapshot() == snap_b2

    stale_readiness = harness.resume_readiness({**a_paused, "version": 4}, actor=SUPERVISOR)
    assert stale_readiness.status_code == 412
    assert stale_readiness.json()["code"] == "stale_version"
    assert harness.repository.snapshot() == snap_b2

    harness.clock.advance(60)
    a_confirmed = harness.confirm_resume_risk(a_paused, actor=RESEARCH).json()
    rd_a = harness.resume_readiness(a_confirmed, actor=SUPERVISOR)
    assert rd_a.status_code == 200
    snap_a6 = harness.repository.snapshot()
    resume_body_a = _resume_payload(
        a_confirmed, harness.clock,
        service_impact_sha256=rd_a.json()["service_impact"]["preview_sha256"],
        reason_code="neg_resume",
    )
    stale_resume = harness.resume(a_confirmed, resume_body_a, actor=SUPERVISOR, if_match='"5"')
    assert stale_resume.status_code == 412
    assert stale_resume.json()["code"] == "stale_version"
    assert stale_resume.json()["current_version"] == 6
    assert harness.repository.snapshot() == snap_a6

    # 3. Idempotent replay (exact receipt, no extra write) and payload mismatch (409).
    review_replay = harness.review(
        b_v1["id"], 1, PRODUCT, review_body_b["action"],
        key="neg-review-1", reason_code=review_body_b["reason_code"], evidence_ref=review_body_b["evidence_ref"],
    )
    assert review_replay.status_code == 200
    assert review_replay.headers["Idempotency-Replayed"] == "true"
    assert review_replay.json() == b_v2_resp.json()
    assert harness.repository.snapshot() == snap_a6

    review_mismatch = harness.review(
        b_v1["id"], 1, PRODUCT, "product_verified",
        key="neg-review-1", reason_code="different_reason", evidence_ref="synthetic://ev/b1",
    )
    assert review_mismatch.status_code == 409
    assert review_mismatch.json()["code"] == "idempotency_payload_mismatch"
    assert harness.repository.snapshot() == snap_a6

    c_in = harness.ingest(_snapshot("model-c", source_version=1), key="neg-intake-1")
    assert c_in.status_code == 202
    snap_c = harness.repository.snapshot()
    intake_mismatch = harness.ingest(_snapshot("model-c", source_version=2), key="neg-intake-1")
    assert intake_mismatch.status_code == 409
    assert intake_mismatch.json()["code"] == "idempotency_payload_mismatch"
    assert harness.repository.snapshot() == snap_c

    resume_ok = harness.resume(a_confirmed, resume_body_a, actor=SUPERVISOR, key="neg-resume-1")
    assert resume_ok.status_code == 200, resume_ok.text
    snap_a7 = harness.repository.snapshot()
    resume_replay = harness.resume(a_confirmed, resume_body_a, actor=SUPERVISOR, key="neg-resume-1")
    assert resume_replay.status_code == 200
    assert resume_replay.headers["Idempotency-Replayed"] == "true"
    assert resume_replay.json() == resume_ok.json()
    assert harness.repository.snapshot() == snap_a7

    resume_mismatch = harness.resume(
        a_confirmed, {**resume_body_a, "reason_code": "different_resume_reason"},
        actor=SUPERVISOR, key="neg-resume-1",
    )
    assert resume_mismatch.status_code == 409
    assert resume_mismatch.json()["code"] == "idempotency_payload_mismatch"
    assert harness.repository.snapshot() == snap_a7


@pytest.mark.parametrize("existing", ["keep_paused", "resume_verified"])
def test_uc02_c_resume_then_copy_preserves_the_explicit_scope(harness, existing):
    h = harness
    service = uuid4()
    h.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", service, 1),))
    live = h.approve_through_http(h.ingest(_snapshot()).json())
    paused = h.review(live["id"], live["version"], SUPERVISOR, "pause", extra={"pause_scope": {
        "new_subscriptions": "pause", "existing_services": "manual_review", "follow_up_owner": "合成主管",
    }}).json()
    h.clock.advance()
    confirmed = h.confirm_resume_risk(paused).json()
    digest = h.resume_readiness(confirmed).json()["service_impact"]["preview_sha256"]
    verified = existing == "resume_verified"
    refs = [str(service)] if verified else []
    response = h.resume(confirmed, _resume_payload(
        confirmed, h.clock, service_impact_sha256=digest, existing_services=existing, resumed_service_refs=refs,
    ))
    assert response.status_code == 200, response.text
    current = response.json()
    limits = [current["service_restriction"]]
    for version in ("copy-2", "copy-3"):
        draft = h.revise_description(current, {
            "version": version, "text": "合成修訂 " + version, "risk_disclosure_version": current["risk_disclosure_version"],
        })
        assert draft.status_code == 201
        current = h.approve_through_http(draft.json())
        limits.append(h.get_staff(current["id"]).json()["service_restriction"])
    expected = ("keep_active", None) if verified else ("manual_review", "合成主管")
    assert [(r["existing_services"], r["follow_up_owner"]) for r in limits] == [expected] * 3
    assert all(r["new_subscriptions"] == "open" for r in limits)
    resumed, = [e.payload for e in h.repository.snapshot().outbox.values() if e.event_type == "portfolio.catalog_resumed"]
    assert resumed["resumed_service_refs"] == refs and resumed["resume_scope"]["existing_services"] == existing


def test_uc02_b_only_effective_plans_change_inherited_scope(harness):
    h = harness
    h.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", uuid4(), 1),))
    h.approve_through_http(h.ingest(_snapshot()).json())
    second = h.approve_through_http(h.ingest(_snapshot(source_version=2, risk_level="high")).json(), treat=True)
    assert second["service_restriction"]["existing_services"] == "manual_review"
    h.clock.advance()
    third = h.ingest(_snapshot(source_version=3, risk_level="low")).json()
    h.review(third["id"], 1, PRODUCT, "product_verified")
    pending = h.review(third["id"], 2, RESEARCH, "research_verified").json()
    starts = h.clock.now + timedelta(minutes=5)
    scheduled = h.review(third["id"], 3, COMPLIANCE, "compliance_approved", extra={
        **h.treatment(pending, existing_services="stop_new_advice"), "effective_at": starts.isoformat(),
    })
    assert scheduled.status_code == 200, scheduled.text
    assert scheduled.json()["service_restriction"] == second["service_restriction"]
    h.clock.advance(300)
    current = h.get_staff(third["id"]).json()
    assert current["service_restriction"]["existing_services"] == "stop_new_advice"
    copy = h.revise_description(current, {
        "version": "copy-4", "text": "合成說明修訂", "risk_disclosure_version": current["risk_disclosure_version"],
    }).json()
    final = h.approve_through_http(copy)
    assert final["service_restriction"]["existing_services"] == "stop_new_advice"
    assert len([e for e in h.repository.snapshot().outbox.values()
                if e.event_type == "portfolio.catalog_reassessment_required"]) == 2


def _ready_for_compliance(h: CatalogHarness, draft):
    for actor, action in ((PRODUCT, "product_verified"), (RESEARCH, "research_verified")):
        response = h.review(draft["id"], draft["version"], actor, action)
        assert response.status_code == 200, response.text
        draft = response.json()
    return draft


@pytest.mark.parametrize("scenario", ["plan-copy", "plan-source", "resume-copy"])
@pytest.mark.parametrize("offset", [None, -1, 0, 60], ids=["immediate", "early", "same", "later"])
def test_scheduled_successor_respects_the_previous_decision(harness, scenario, offset):
    h = harness
    service = uuid4()
    h.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", service, 1),))
    first = h.accept(h.approve_through_http(h.ingest(_snapshot()).json()))
    reopening = scenario == "resume-copy"
    if reopening:
        first = h.review(first["id"], first["version"], SUPERVISOR, "pause", extra={"pause_scope": {
            "new_subscriptions": "pause", "existing_services": "stop_new_advice", "follow_up_owner": "合成主管",
            "contract_basis_ref": "synthetic://basis", "notification_plan_ref": "synthetic://notice",
        }}).json()
        assert first["listing_state"] == "paused"
    h.clock.advance()
    risk = "moderate" if reopening else "high"
    pending = _ready_for_compliance(h, h.ingest(_snapshot(source_version=2, risk_level=risk)).json())
    if reopening:
        event = "portfolio.catalog_resumed"
        decision = {
            "service_impact_sha256": h.preview_impact(pending, actor=COMPLIANCE).json()["preview_sha256"],
            "resume_scope": {"new_subscriptions": "resume", "existing_services": "resume_verified",
                             "replay_stale_signals": False},
            "resumed_service_refs": [str(service)],
        }
    else:
        event = "portfolio.catalog_reassessment_required"
        decision = h.treatment(pending, existing_services="stop_new_advice")
    start = h.clock.now + timedelta(minutes=10)
    scheduled = h.review(pending["id"], pending["version"], COMPLIANCE, "compliance_approved",
                         extra={**decision, "effective_at": start.isoformat().replace("+00:00", "Z")})
    assert scheduled.status_code == 200, scheduled.text
    second = h.accept(scheduled.json())
    payload = _payload(h, event)
    assert datetime.fromisoformat(payload["effective_at"]) == start

    h.clock.advance()
    if scenario == "plan-source":
        draft = h.ingest(_snapshot(source_version=3, risk_level=risk)).json()
    else:
        draft = h.revise_description(second, {
            "version": "copy-v2-fix", "text": "合成修字", "risk_disclosure_version": second["risk_disclosure_version"],
        }).json()
    successor = _ready_for_compliance(h, draft)
    assert successor["change_classification"] == "description_correction"
    assert successor["baseline"]["record_id"] == second["id"]
    before = h.repository.snapshot()
    extra = {} if offset is None else {
        "effective_at": (start + timedelta(seconds=offset)).isoformat().replace("+00:00", "Z"),
    }
    result = h.review(successor["id"], successor["version"], COMPLIANCE, "compliance_approved", extra=extra)
    if offset is None or offset < 0:
        assert (result.status_code, result.json().get("code")) == (409, "catalog_effective_at_before_scheduled")
        assert h.repository.snapshot() == before
        return

    assert result.status_code == 200, result.text
    approved = h.accept(result.json())
    assert approved["service_restriction"] == first["service_restriction"]
    assert approved.get("published_record_id") == (None if reopening else first["id"])
    assert [item["id"] for item in h.list_public().json()["items"]] == ([] if reopening else [first["id"]])
    for elapsed in (0, 120):
        h.clock.now = start + timedelta(seconds=elapsed)
        expected = second if elapsed < offset else approved
        current = h.get_staff(approved["id"]).json()
        assert current["published_record_id"] == expected["id"]
        visible, = h.list_public().json()["items"]
        assert (visible["id"], visible["risk_level"]) == (expected["id"], risk)
        limits = current["service_restriction"]
        assert limits["new_subscriptions"] == "open" and limits["follow_up_owner"] is None
        assert limits["existing_services"] == ("keep_active" if reopening else "stop_new_advice")
    assert [e.payload for e in h.repository.snapshot().outbox.values() if e.event_type in {
        "portfolio.catalog_resumed", "portfolio.catalog_reassessment_required",
    }] == [payload]


def test_uc02_a_quarantine_after_a_prelisting_pause_also_blocks_copy_approval(harness):
    """A pause can precede the first approval. A draft cannot mask a late supplier receipt."""
    h = harness
    candidate = h.ingest(_snapshot(source_version=2)).json()
    paused = h.review(candidate["id"], 1, SUPERVISOR, "pause").json()
    h.clock.advance()
    late = h.ingest(_snapshot(source_version=1)).json()
    assert late["integrity_codes"] == ["source_version_stale"]
    draft = h.revise_description(paused, {
        "version": "copy", "text": "合成修字", "risk_disclosure_version": candidate["risk_disclosure_version"],
    }).json()
    assert h.review(draft["id"], 1, PRODUCT, "product_verified").status_code == 200
    assert h.review(draft["id"], 2, RESEARCH, "research_verified").status_code == 200
    recovery = next(c for c in h.resume_readiness(paused).json()["conditions"] if c["condition"] == "source_recovery")
    assert recovery["reason"] == "latest_source_quarantined"
    before = h.repository.snapshot()
    refused = h.review(draft["id"], 3, COMPLIANCE, "compliance_approved")
    assert (refused.status_code, refused.json().get("code")) == (409, "catalog_snapshot_quarantined")
    assert h.repository.snapshot() == before
    repaired = h.ingest(_snapshot(source_version=3, description_version="description-v2")).json()
    assert repaired["listing_state"] == "pending_product"
    assert h.review(draft["id"], 3, COMPLIANCE, "compliance_approved").json()["code"] == "catalog_source_changed"
    assert h.approve_through_http(repaired)["snapshot_version"] == 3


def test_research_at_pause_time_is_not_a_recheck(harness):
    h = harness
    first = h.approve_through_http(h.ingest(_snapshot()).json())
    pending = _ready_for_compliance(h, h.ingest(_snapshot(source_version=2)).json())
    paused = h.review(first["id"], first["version"], SUPERVISOR, "pause").json()
    assert paused["reviews"][-1]["decided_at"] == pending["reviews"][-1]["decided_at"]
    before = h.repository.snapshot()
    response = h.review(pending["id"], pending["version"], COMPLIANCE, "compliance_approved")
    assert (response.status_code, response.json().get("code")) == (409, "catalog_resume_conditions_unmet")
    assert h.repository.snapshot() == before


def _scheduled_material_listing(h):
    first = h.accept(h.approve_through_http(h.ingest(_snapshot()).json()))
    pending = _ready_for_compliance(h, h.ingest(_snapshot(source_version=2, risk_level="high")).json())
    start = h.clock.now + timedelta(minutes=10)
    approval = h.review(pending["id"], pending["version"], COMPLIANCE, "compliance_approved",
                        extra={**h.treatment(pending), "effective_at": start.isoformat().replace("+00:00", "Z")})
    assert approval.status_code == 200, approval.text
    second = h.accept(approval.json())
    assert [row["id"] for row in h.list_public().json()["items"]] == [first["id"]]
    batch = _payload(h, "portfolio.catalog_reassessment_required")
    assert datetime.fromisoformat(batch["effective_at"]) == start
    return second, start


def test_scheduled_pause_target_remains_assessable_with_a_newer_draft(synced):
    h = synced
    h.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", uuid4(), 1),))
    scheduled, start = _scheduled_material_listing(h)
    draft = h.ingest(_snapshot(source_version=3, risk_level="very_high")).json()
    rows = h.list_staff().json()["items"]
    live, = (row for row in rows if row.get("customer_visible"))
    assert [row["id"] for row in rows if "pause" in row["allowed_actions"]] == [scheduled["id"]]
    before = h.repository.snapshot()
    refused = h.review(live["id"], live["version"], PRODUCT, "pause")
    assert (refused.status_code, refused.json()["code"]) == (409, "catalog_newer_revision_scheduled")
    assert h.repository.snapshot() == before
    assert h.preview_impact(draft).status_code == 200
    preview = h.preview_impact(scheduled, actor=PRODUCT)
    assert preview.status_code == 200
    stopped = h.review(scheduled["id"], scheduled["version"], PRODUCT, "pause",
                       extra={"service_impact_sha256": preview.json()["preview_sha256"]})
    assert stopped.status_code == 200
    assert h.resume_readiness(stopped.json()).status_code == 200
    assert not h.list_public().json()["items"]
    h.clock.now = start
    assert not h.list_public().json()["items"]


@pytest.mark.parametrize("offset_us", [-1, 0])
def test_scheduled_direct_resume_requires_source_valid_at_effective_time(harness, offset_us):
    h = harness
    h.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", uuid4(), 1),))
    second, start = _scheduled_material_listing(h)
    stopped = h.review(second["id"], second["version"], SUPERVISOR, "pause").json()
    h.clock.advance()
    checked = h.confirm_resume_risk(stopped).json()
    digest = h.resume_readiness(checked).json()["service_impact"]["preview_sha256"]
    expiry = start + timedelta(microseconds=offset_us)
    assert h.clock.now < expiry <= start
    body = _resume_payload(checked, h.clock, service_impact_sha256=digest, existing_services="keep_paused",
                           source_freshness_valid_until=expiry.isoformat().replace("+00:00", "Z"))
    key = f"resume-{uuid4().hex}"
    before = h.repository.snapshot()
    refused = h.resume(checked, body, key=key)
    assert (refused.status_code, refused.json().get("code")) == (409, "catalog_resume_conditions_unmet")
    assert "data_freshness:source_freshness_not_valid_at_resume" in refused.json()["detail"]
    assert h.repository.snapshot() == before
    assert not h.list_public().json()["items"]

    # The refusal consumes neither the paused version nor the command key.
    body["source_freshness_valid_until"] = (start + timedelta(microseconds=1)).isoformat().replace("+00:00", "Z")
    resumed = h.resume(checked, body, key=key)
    assert resumed.status_code == 200, resumed.text
    assert datetime.fromisoformat(_payload(h, "portfolio.catalog_resumed")["effective_at"]) == start
    h.accept(resumed.json())
    assert not h.list_public().json()["items"]
    h.clock.now = start
    assert [row["id"] for row in h.list_public().json()["items"]] == [second["id"]]


@pytest.mark.parametrize("existing", ["keep_paused", "resume_verified"])
@pytest.mark.parametrize("early_receipt", [True, False])
def test_scheduled_direct_resume_keeps_the_pause_until_effective(harness, existing, early_receipt):
    h = harness
    active, ended = uuid4(), uuid4()
    h.links.set_links("model-a", (
        ServiceLink(TENANT_ID, "model-a", "active_service", active, 1),
        ServiceLink(TENANT_ID, "model-a", "contract_terminated", ended, 1),
    ))
    second, start = _scheduled_material_listing(h)
    stopped = h.review(second["id"], second["version"], SUPERVISOR, "pause", extra={"pause_scope": {
        "new_subscriptions": "pause", "existing_services": "stop_new_advice", "follow_up_owner": "合成主管",
        "contract_basis_ref": "synthetic://basis", "notification_plan_ref": "synthetic://notice",
    }}).json()
    restriction = stopped["service_restriction"]
    h.clock.advance()
    checked = h.confirm_resume_risk(stopped).json()
    digest = h.resume_readiness(checked).json()["service_impact"]["preview_sha256"]
    verified = existing == "resume_verified"
    refs = [str(active)] if verified else []
    result = h.resume(checked, _resume_payload(
        checked, h.clock, service_impact_sha256=digest, existing_services=existing, resumed_service_refs=refs,
    ))
    assert result.status_code == 200, result.text
    event = _payload(h, "portfolio.catalog_resumed")
    assert datetime.fromisoformat(event["effective_at"]) == start
    assert event["resumed_service_refs"] == refs and not event["replay_stale_signals"]
    assert str(ended) in {item["service_ref"] for item in event["non_resumable_services"]}
    receipt = result.json()
    if early_receipt:
        h.accept(receipt)
    else:
        h.sync.result = None
        assert h.check_sync(receipt).json()["sync_check"]["result"] == "unknown"
    h.clock.now = start - timedelta(microseconds=1)
    for row in [receipt, *h.list_staff().json()["items"]]:
        assert row["service_restriction"] == restriction
        assert row["published_listing_version"] is None and "published_record_id" not in row
        assert not row["customer_visible"]
    assert not h.list_public().json()["items"]
    h.clock.now = start
    current = h.get_staff(second["id"]).json()
    assert current["published_record_id"] == second["id"]
    limits = current["service_restriction"]
    assert limits["new_subscriptions"] == "open" and limits["review_id"] == event["resume_review_id"]
    assert (limits["existing_services"], limits["follow_up_owner"]) == (
        ("keep_active", None) if verified else ("stop_new_advice", "合成主管")
    )
    if not early_receipt:
        assert not current["customer_visible"] and not h.list_public().json()["items"]
        h.accept(current)
    assert [r["id"] for r in h.list_public().json()["items"]] == [second["id"]]


@pytest.mark.parametrize("action", ["pause", "request_changes"])
@pytest.mark.parametrize("offset", [None, -1, 0, 60], ids=["immediate", "early", "same", "later"])
def test_stopped_schedule_still_bounds_copy_approval(harness, action, offset):
    h = harness
    h.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", uuid4(), 1),))
    second, start = _scheduled_material_listing(h)
    batch = _payload(h, "portfolio.catalog_reassessment_required")
    stopped = h.review(second["id"], second["version"], SUPERVISOR, action, note="確認風險說明").json()
    restriction = stopped["service_restriction"]
    assert restriction["new_subscriptions"] == ("pause" if action == "pause" else "stop")
    assert restriction["existing_services"] == "manual_review"
    assert not h.list_public().json()["items"]
    h.clock.advance()
    draft = _ready_for_compliance(h, h.revise_description(stopped, {
        "version": "copy-v3", "text": "合成修字", "risk_disclosure_version": second["risk_disclosure_version"],
    }).json())
    assert draft["change_classification"] == "description_correction"
    extra = {} if offset is None else {
        "effective_at": (start + timedelta(seconds=offset)).isoformat().replace("+00:00", "Z"),
    }
    before = h.repository.snapshot()
    result = h.review(draft["id"], draft["version"], COMPLIANCE, "compliance_approved", extra=extra)
    if offset is None or offset < 0:
        assert (result.status_code, result.json().get("code")) == (409, "catalog_effective_at_before_scheduled")
        assert h.repository.snapshot() == before and not h.list_public().json()["items"]
        return
    assert result.status_code == 200, result.text
    approved = h.accept(result.json())
    for elapsed in (-1, 0, 60, 120):
        h.clock.now = start + timedelta(seconds=elapsed)
        current = h.get_staff(approved["id"]).json()
        visible = h.list_public().json()["items"]
        if elapsed < offset:
            assert not visible and "published_record_id" not in current
            assert current["service_restriction"] == restriction
        else:
            assert current["published_record_id"] == approved["id"]
            assert [(r["description_version"], r["risk_level"]) for r in visible] == [("copy-v3", "high")]
            assert current["service_restriction"]["existing_services"] == "manual_review"
    assert [e.payload for e in h.repository.snapshot().outbox.values()
            if e.event_type == "portfolio.catalog_reassessment_required"] == [batch]


def test_pre_pause_plan_preview_cannot_override_the_research_gate(harness):
    h = harness
    h.links.set_links("model-a", (ServiceLink(TENANT_ID, "model-a", "active_service", uuid4(), 1),))
    first = h.approve_through_http(h.ingest(_snapshot()).json())
    draft = _ready_for_compliance(h, h.ingest(_snapshot(source_version=2, risk_level="high")).json())
    plan = h.treatment(draft)
    h.clock.advance()
    assert h.review(first["id"], first["version"], SUPERVISOR, "pause").status_code == 200
    before = h.repository.snapshot()
    response = h.review(draft["id"], draft["version"], COMPLIANCE, "compliance_approved", extra=plan)
    assert (response.status_code, response.json().get("code")) == (409, "catalog_resume_conditions_unmet")
    assert h.repository.snapshot() == before
