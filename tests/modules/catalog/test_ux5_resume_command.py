"""UC-02-C conditional resume command tests through PortfolioCatalogService.

Baseline gap reproduced at 15bf3d69547b0d04b290e814fb66cfdfb431e126 in red
commit 02917b9297198487ee3594a66a4745513eb0a698:
``AttributeError: 'PortfolioCatalogService' object has no attribute 'resume'``.

All data, identities, snapshots and service links in this file are synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from jsonschema import Draft202012Validator
import pytest

from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.catalog.domain import CatalogReview, utc_now
from modules.catalog.synthetic import SyntheticCatalogSync
from modules.catalog.service_impact import ServiceLink, ServiceLinkSnapshot
from modules.pantheon_intake.domain import (
    ActorContext,
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    NotFoundError,
    PreconditionRequiredError,
    StaleVersionError,
    ValidationError,
)
from qa.test_ux_v4_catalog import catalog_snapshot
import test_ux5_postgres_recovery as pg_cases
from test_ux5_postgres_recovery import cluster, pg  # noqa: F401 - fixtures


TENANT = str(uuid4())
SCOPE = "catalog:service_impact:read"
STAFF_COMPLIANCE = ActorContext(
    TENANT, str(uuid4()), frozenset({"compliance_supervisor"}), scopes=frozenset({SCOPE}),
)
STAFF_COMPLIANCE_REVIEWER = ActorContext(
    TENANT, str(uuid4()), frozenset({"compliance_reviewer"}), scopes=frozenset({SCOPE}),
)
STAFF_RESEARCH = ActorContext(
    TENANT, str(uuid4()), frozenset({"research_supervisor"}), scopes=frozenset({SCOPE}),
)
STAFF_PRODUCT = ActorContext(
    TENANT, str(uuid4()), frozenset({"product_operator"}), scopes=frozenset({SCOPE}),
)
MEMBER = ActorContext(TENANT, str(uuid4()), frozenset({"member"}), principal_type="customer")

ACTIVE_A = UUID(int=101)
TERMINATED_A = UUID(int=102)
UNSUBSCRIBED_A = UUID(int=103)
PENDING_APP_A = UUID(int=201)
FOREIGN_SERVICE = UUID(int=999)

STEPS = (
    ("product_operator", "product_verified"),
    ("research_supervisor", "research_verified"),
    ("compliance_reviewer", "compliance_approved"),
)


class Clock:
    """Monotonic synthetic clock advancing one second per call."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 12, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


class SyntheticLinks:
    is_fake = True

    def __init__(self, clock: Clock, default_links: tuple[tuple[str, UUID], ...] | None = None) -> None:
        self.clock = clock
        self.observed_at = clock.now - timedelta(minutes=1)
        self.valid_until = clock.now + timedelta(minutes=10)
        self.calls = []
        rows = default_links if default_links is not None else (
            ("active_service", ACTIVE_A),
            ("active_service", TERMINATED_A),
            ("active_service", UNSUBSCRIBED_A),
            ("pending_signature", PENDING_APP_A),
        )
        self.default_links = rows
        self.result = lambda request: self.snapshot(request)

    def snapshot(self, request, **changes) -> ServiceLinkSnapshot:
        links = tuple(
            ServiceLink(request.context.tenant_id, request.portfolio_ref, kind, ref, idx + 1)
            for idx, (kind, ref) in enumerate(self.default_links)
        )
        base = ServiceLinkSnapshot(
            request=request,
            source_version=9,
            observed_at=self.observed_at,
            valid_until=self.valid_until,
            complete=True,
            links=links,
        )
        return replace(base, **changes)

    def read(self, request):
        self.calls.append(request)
        return self.result(request)


@pytest.fixture
def catalog():
    clock = Clock()
    port = SyntheticLinks(clock)
    repo = CatalogRepository()
    port.sync = SyntheticCatalogSync(TENANT, clock=clock)
    service = PortfolioCatalogService(repo, clock=clock, service_links=port, external_sync=port.sync)
    return service, port, clock


def _accept(catalog, row):
    service, port, _ = catalog
    port.sync.acknowledge(row["id"], row["reviews"][-1]["id"])
    receipt = service.check_external_sync(
        STAFF_PRODUCT, row["id"], expected_version=row["version"], idempotency_key=uuid4().hex,
    )
    assert receipt.data["customer_visible"] is True


def _ingest(
    service: PortfolioCatalogService,
    version: int = 1,
    *,
    model: str = "model-a",
    tenant: str = TENANT,
    risk: str = "moderate",
    verified: bool = True,
) -> dict:
    adapter = ActorContext(tenant, str(uuid4()), frozenset({"pantheon_adapter"}), principal_type="integration")
    payload = catalog_snapshot(str(uuid4()), source_version=version, verified=verified)
    payload["portfolio"]["external_id"] = model
    payload["portfolio"]["source_ref"]["external_id"] = model
    payload["risk_snapshot"]["risk_level"] = risk
    return service.ingest_snapshot(adapter, payload, idempotency_key=str(uuid4())).data


def _review(service: PortfolioCatalogService, record: dict, role: str, action: str) -> dict:
    return service.review(
        ActorContext(record["tenant_id"], str(uuid5(NAMESPACE_URL, role)), frozenset({role})),
        record["id"],
        {"action": action, "reason_code": f"synthetic_{action}", "evidence_ref": f"synthetic://{action}"},
        expected_version=record["version"],
        idempotency_key=str(uuid4()),
    ).data


def _approve(service: PortfolioCatalogService, record: dict) -> dict:
    for role, action in STEPS:
        record = _review(service, record, role, action)
    return record


def _paused_approved(service: PortfolioCatalogService, *, model: str = "model-a", version: int = 1, tenant: str = TENANT) -> dict:
    record = _ingest(service, version, model=model, tenant=tenant)
    record = _approve(service, record)
    return _review(service, record, "compliance_supervisor", "pause")


def _confirm_risk(
    service: PortfolioCatalogService,
    record: dict,
    *,
    actor: ActorContext = STAFF_RESEARCH,
    pause_review_id: str | None = None,
    idempotency_key: str | None = None,
    expected_version: int | None = None,
    **overrides,
):
    if pause_review_id is None:
        pause_review_id = next(r["id"] for r in reversed(record["reviews"]) if r["action"] == "pause")
    body = {
        "pause_review_id": pause_review_id,
        "reason_code": "risk_reverified",
        "evidence_ref": "synthetic://research-risk-check",
        "note": "synthetic confirmation",
        **overrides,
    }
    return service.confirm_resume_risk(
        actor,
        record["id"],
        body,
        expected_version=record["version"] if expected_version is None else expected_version,
        expected_portfolio_ref=record["portfolio_ref"],
        expected_source_snapshot_sha256=record["source_snapshot_sha256"],
        idempotency_key=idempotency_key or str(uuid4()),
    )


def _preview_sha(service: PortfolioCatalogService, record: dict, actor: ActorContext = STAFF_COMPLIANCE) -> str:
    return service.check_resume_readiness(
        actor,
        record["id"],
        expected_version=record["version"],
        expected_portfolio_ref=record["portfolio_ref"],
        expected_source_snapshot_sha256=record["source_snapshot_sha256"],
    ).data["service_impact"]["preview_sha256"]


def _resume_body(
    record: dict,
    clock: Clock,
    *,
    pause_review_id: str | None = None,
    research_review_id: str | None = None,
    service_impact_sha256: str | None = None,
    new_subscriptions: str = "resume",
    existing_services: str = "resume_verified",
    replay_stale_signals: bool = False,
    resumed_service_refs: list[str] | None = None,
    excluded_service_refs: list[dict[str, str]] | None = None,
    **overrides,
) -> dict:
    if pause_review_id is None:
        pause_review_id = next(r["id"] for r in reversed(record["reviews"]) if r["action"] == "pause")
    if research_review_id is None:
        research_review_id = next(
            (r["id"] for r in reversed(record["reviews"]) if r["action"] == "research_verified"), None,
        )
    body = {
        "reason_code": "synthetic_resume_approved",
        "evidence_ref": "synthetic://resume-decision",
        "pause_review_id": pause_review_id,
        "research_review_id": research_review_id,
        "source_recovery_evidence_ref": "synthetic://source-recovery",
        "source_freshness_valid_until": (clock.now + timedelta(hours=1)).isoformat(),
        "policy_decision_refs": {
            "data_freshness": "synthetic://policy/freshness",
            "display_rights": "synthetic://policy/display-rights",
        },
        "service_impact_sha256": service_impact_sha256,
        "resume_scope": {
            "new_subscriptions": new_subscriptions,
            "existing_services": existing_services,
            "replay_stale_signals": replay_stale_signals,
        },
        "resumed_service_refs": (
            [str(ACTIVE_A)] if resumed_service_refs is None else resumed_service_refs
        ),
        "excluded_service_refs": (
            [
                {"service_ref": str(TERMINATED_A), "reason": "contract_terminated"},
                {"service_ref": str(UNSUBSCRIBED_A), "reason": "member_unsubscribed"},
            ]
            if excluded_service_refs is None
            else excluded_service_refs
        ),
        "note": "synthetic resume",
    }
    body.update(overrides)
    return body


def _call_resume(
    service: PortfolioCatalogService,
    record: dict,
    body: dict,
    *,
    actor: ActorContext = STAFF_COMPLIANCE,
    expected_version: int | None = None,
    use_explicit_version: bool = False,
    expected_portfolio_ref: str | None = None,
    expected_source_snapshot_sha256: str | None = None,
    idempotency_key: str | None = None,
):
    version = expected_version if use_explicit_version else (record["version"] if expected_version is None else expected_version)
    return service.resume(
        actor,
        record["id"],
        body,
        expected_version=version,
        expected_portfolio_ref=record["portfolio_ref"] if expected_portfolio_ref is None else expected_portfolio_ref,
        expected_source_snapshot_sha256=(
            record["source_snapshot_sha256"]
            if expected_source_snapshot_sha256 is None
            else expected_source_snapshot_sha256
        ),
        idempotency_key=idempotency_key if idempotency_key is not None else str(uuid4()),
    )


def _outbox_events(service: PortfolioCatalogService, record_id: str | None = None) -> list:
    events = list(service.repository.snapshot().outbox.values())
    if record_id is not None:
        events = [e for e in events if e.aggregate_id == record_id]
    return events


def _prepare_resumable(service: PortfolioCatalogService, clock: Clock, record: dict, actor: ActorContext = STAFF_COMPLIANCE):
    confirmed = _confirm_risk(service, record).data
    sha = _preview_sha(service, confirmed, actor=actor)
    body = _resume_body(confirmed, clock, service_impact_sha256=sha)
    return confirmed, body


# ---------------------------------------------------------------- happy paths


def test_approved_listing_confirm_risk_then_resume_restores_public_state(catalog):
    service, _, clock = catalog
    paused = _paused_approved(service)
    pause_review = paused["reviews"][-1]
    assert service.list_public(MEMBER).data["items"] == []

    # Step 1: research confirms risk while staying paused.
    confirmed_resp = _confirm_risk(service, paused)
    confirmed = confirmed_resp.data
    assert confirmed["listing_state"] == "paused"
    assert confirmed["version"] == paused["version"] + 1
    assert confirmed["allowed_actions"] == []
    assert service.list_public(MEMBER).data["items"] == []

    # DEV-11 readiness sees research_review satisfied while still paused.
    readiness = service.check_resume_readiness(
        STAFF_COMPLIANCE, confirmed["id"],
        expected_version=confirmed["version"],
        expected_portfolio_ref=confirmed["portfolio_ref"],
        expected_source_snapshot_sha256=confirmed["source_snapshot_sha256"],
    ).data
    conditions = {row["condition"]: row for row in readiness["conditions"]}
    assert conditions["research_review"]["status"] == "satisfied"
    assert readiness["restriction_retained"] is True

    before_outbox = len(_outbox_events(service, confirmed["id"]))
    before_audit = len(service.repository.snapshot().audit_events)

    # Step 2: compliance resumes the listing with verified service scope.
    body = _resume_body(confirmed, clock, service_impact_sha256=readiness["service_impact"]["preview_sha256"])
    resumed_resp = _call_resume(service, confirmed, body)
    resumed = resumed_resp.data
    assert resumed_resp.status == 200
    assert resumed_resp.etag == f'"{resumed["version"]}"'
    assert resumed_resp.idempotency_replayed is False
    assert resumed["listing_state"] == "approved"
    assert resumed["version"] == confirmed["version"] + 1
    assert service.list_public(MEMBER).data["items"] == []

    # Original pause reason and full review trail are preserved.
    actions = [r["action"] for r in resumed["reviews"]]
    assert actions == [
        "product_verified", "research_verified", "compliance_approved", "pause", "research_verified", "resume",
    ]
    assert resumed["reviews"][3] == pause_review
    assert resumed["reviews"][-1]["role"] == "compliance_supervisor"

    summary = resumed["resume_summary"]
    assert summary["restored_state"] == "approved"
    assert summary["pause_review_id"] == pause_review["id"]
    assert summary["resumed_service_refs"] == [str(ACTIVE_A)]
    assert summary["deferred_application_refs"] == [str(PENDING_APP_A)]
    assert summary["replay_stale_signals"] is False
    assert summary["non_resumable_services"] == [
        {"service_ref": str(TERMINATED_A), "reason": "contract_terminated", "resumable": False, "in_service_impact": True},
        {"service_ref": str(UNSUBSCRIBED_A), "reason": "member_unsubscribed", "resumable": False, "in_service_impact": True},
    ]

    # Exactly one audit event and one portfolio.catalog_resumed outbox event were added.
    new_events = _outbox_events(service, resumed["id"])
    assert len(new_events) == before_outbox + 1
    event = max(new_events, key=lambda e: e.sequence_no)
    assert event.event_type == "portfolio.catalog_resumed"
    assert event.payload["listing_state"] == "approved"
    assert event.payload["replay_stale_signals"] is False
    assert event.payload["resumed_service_refs"] == [str(ACTIVE_A)]
    assert event.payload["non_resumable_services"] == summary["non_resumable_services"]
    assert event.payload["pause_review_id"] == pause_review["id"]
    assert "member_id" not in event.payload and "customer_id" not in event.payload

    audits = service.repository.snapshot().audit_events
    assert len(audits) == before_audit + 1
    assert (audits[-1].action, audits[-1].result, audits[-1].aggregate_id) == ("catalog.resume", "accepted", resumed["id"])
    _accept(catalog, resumed)
    assert [item["listing_version"] for item in service.list_public(MEMBER).data["items"]] == [1]


def test_compliance_reviewer_role_can_resume_with_deterministic_role(catalog):
    service, _, clock = catalog
    paused = _paused_approved(service)
    confirmed, body = _prepare_resumable(service, clock, paused, actor=STAFF_COMPLIANCE_REVIEWER)
    resumed = _call_resume(service, confirmed, body, actor=STAFF_COMPLIANCE_REVIEWER).data
    assert resumed["listing_state"] == "approved"
    assert resumed["reviews"][-1]["role"] == "compliance_reviewer"


@pytest.mark.parametrize(("prior_steps", "expected_state"), [
    ((), "pending_product"),
    ((("product_operator", "product_verified"),), "pending_research"),
    ((("product_operator", "product_verified"), ("research_supervisor", "research_verified")), "pending_compliance"),
])
def test_never_approved_revision_restores_to_pre_pause_state_and_stays_private(catalog, prior_steps, expected_state):
    service, _, clock = catalog
    record = _ingest(service, 1)
    for role, action in prior_steps:
        record = _review(service, record, role, action)
    paused = _review(service, record, "product_operator", "pause")
    confirmed = _confirm_risk(service, paused).data
    sha = _preview_sha(service, confirmed)

    # Opening subscriptions or resuming active services on an unapproved version is forbidden.
    for bad_scope in ({"new_subscriptions": "resume", "existing_services": "keep_paused"},
                      {"new_subscriptions": "keep_paused", "existing_services": "resume_verified"}):
        before = service.repository.snapshot()
        with pytest.raises(ConflictError) as exc:
            _call_resume(
                service, confirmed,
                _resume_body(
                    confirmed, clock, service_impact_sha256=sha,
                    resumed_service_refs=[str(ACTIVE_A)] if bad_scope["existing_services"] == "resume_verified" else [],
                    excluded_service_refs=[
                        {"service_ref": str(TERMINATED_A), "reason": "contract_terminated"},
                        {"service_ref": str(UNSUBSCRIBED_A), "reason": "member_unsubscribed"},
                    ],
                    **bad_scope,
                ),
            )
        assert exc.value.code == "catalog_unapproved_scope_forbidden"
        assert service.repository.snapshot() == before

    # With keep_paused scopes, it restores strictly to the pre-pause workflow state.
    body = _resume_body(
        confirmed, clock, service_impact_sha256=sha,
        new_subscriptions="keep_paused", existing_services="keep_paused",
        resumed_service_refs=[],
    )
    resumed = _call_resume(service, confirmed, body).data
    assert resumed["listing_state"] == expected_state
    assert resumed["listing_state"] != "approved"
    assert service.list_public(MEMBER).data["items"] == []

    # Can continue normal review flow from the restored state.
    if expected_state == "pending_product":
        assert _review(service, resumed, "product_operator", "product_verified")["listing_state"] == "pending_research"
    elif expected_state == "pending_research":
        assert _review(service, resumed, "research_supervisor", "research_verified")["listing_state"] == "pending_compliance"
    else:
        assert _review(service, resumed, "compliance_reviewer", "compliance_approved")["listing_state"] == "approved"


def test_multi_cycle_pause_confirm_resume_preserves_exact_pre_pause_state(catalog):
    service, _, clock = catalog
    record = _ingest(service, 1)
    # Cycle 1: pause at pending_product -> confirm -> resume -> must be pending_product (not pending_research).
    pause1 = _review(service, record, "product_operator", "pause")
    pause1_id = pause1["reviews"][-1]["id"]
    confirm1 = _confirm_risk(service, pause1).data
    confirm1_id = confirm1["reviews"][-1]["id"]
    sha1 = _preview_sha(service, confirm1)
    resumed1 = _call_resume(
        service, confirm1,
        _resume_body(
            confirm1, clock, service_impact_sha256=sha1,
            new_subscriptions="keep_paused", existing_services="keep_paused", resumed_service_refs=[],
        ),
    ).data
    assert resumed1["listing_state"] == "pending_product"

    # Advance to pending_research, then Cycle 2: pause -> confirm -> resume -> must be pending_research.
    pending_research = _review(service, resumed1, "product_operator", "product_verified")
    assert pending_research["listing_state"] == "pending_research"
    pause2 = _review(service, pending_research, "product_operator", "pause")
    pause2_id = pause2["reviews"][-1]["id"]

    # Old pause_review_id from Cycle 1 is rejected on confirm_resume_risk.
    with pytest.raises(ConflictError) as exc:
        _confirm_risk(service, pause2, pause_review_id=pause1_id)
    assert exc.value.code == "catalog_pause_review_mismatch"

    confirm2 = _confirm_risk(service, pause2, pause_review_id=pause2_id).data
    sha2 = _preview_sha(service, confirm2)

    # Old pause_review_id or old research_review_id from Cycle 1 is rejected on resume.
    with pytest.raises(ConflictError) as exc:
        _call_resume(
            service, confirm2,
            _resume_body(
                confirm2, clock, pause_review_id=pause1_id, service_impact_sha256=sha2,
                new_subscriptions="keep_paused", existing_services="keep_paused", resumed_service_refs=[],
            ),
        )
    assert "pause_review_mismatch" in str(exc.value)

    with pytest.raises(ConflictError) as exc:
        _call_resume(
            service, confirm2,
            _resume_body(
                confirm2, clock, research_review_id=confirm1_id, service_impact_sha256=sha2,
                new_subscriptions="keep_paused", existing_services="keep_paused", resumed_service_refs=[],
            ),
        )
    assert "research_review_mismatch" in str(exc.value)

    resumed2 = _call_resume(
        service, confirm2,
        _resume_body(
            confirm2, clock, service_impact_sha256=sha2,
            new_subscriptions="keep_paused", existing_services="keep_paused", resumed_service_refs=[],
        ),
    ).data
    assert resumed2["listing_state"] == "pending_research"
    assert service.list_public(MEMBER).data["items"] == []


# ------------------------------------------- newer / quarantined revisions


def test_newer_approved_version_blocks_resuming_older_paused_revision(catalog):
    service, _, clock = catalog
    v1_paused = _paused_approved(service, version=1)
    v1_confirmed = _confirm_risk(service, v1_paused).data
    v2_approved = _approve(service, _ingest(service, 2))
    assert v2_approved["listing_state"] == "approved"
    before = service.repository.snapshot()

    with pytest.raises(StaleVersionError):
        _call_resume(
            service, v1_confirmed,
            _resume_body(v1_confirmed, clock, service_impact_sha256="a" * 64),
        )
    assert service.repository.snapshot() == before
    _accept(catalog, v2_approved)
    assert [item["listing_version"] for item in service.list_public(MEMBER).data["items"]] == [2]


def test_newer_usable_revision_blocks_resume_of_paused_revision(catalog):
    service, _, clock = catalog
    v1_paused = _paused_approved(service, version=1)
    v1_confirmed = _confirm_risk(service, v1_paused).data
    sha = _preview_sha(service, v1_confirmed)
    _ingest(service, 2)
    before_events = len(_outbox_events(service, v1_confirmed["id"]))

    with pytest.raises(ConflictError) as exc:
        _call_resume(service, v1_confirmed, _resume_body(v1_confirmed, clock, service_impact_sha256=sha))
    assert exc.value.code == "catalog_resume_conditions_unmet"
    assert "newer_source_revision" in str(exc.value)
    assert service.get_staff(STAFF_COMPLIANCE, v1_confirmed["id"]).data["listing_state"] == "paused"
    assert len(_outbox_events(service, v1_confirmed["id"])) == before_events


def test_newer_quarantine_hidden_behind_late_receipt_blocks_resume(catalog):
    service, _, clock = catalog
    v5_paused = _paused_approved(service, version=5)
    v5_confirmed = _confirm_risk(service, v5_paused).data
    sha = _preview_sha(service, v5_confirmed)
    _ingest(service, 7, verified=False)
    late = _ingest(service, 4)
    assert late["integrity_codes"] == ["source_version_stale"]
    before_events = len(_outbox_events(service, v5_confirmed["id"]))

    with pytest.raises(ConflictError) as exc:
        _call_resume(service, v5_confirmed, _resume_body(v5_confirmed, clock, service_impact_sha256=sha))
    assert exc.value.code == "catalog_resume_conditions_unmet"
    assert "latest_source_quarantined" in str(exc.value)
    assert service.get_staff(STAFF_COMPLIANCE, v5_confirmed["id"]).data["listing_state"] == "paused"
    assert len(_outbox_events(service, v5_confirmed["id"])) == before_events

    with pytest.raises(ConflictError) as exc:
        _confirm_risk(service, v5_confirmed)
    assert exc.value.code == "catalog_snapshot_quarantined"


# ----------------------------------------- unmet DEV-11 conditions in atomic


@pytest.mark.parametrize("bad_case", [
    "no_research_review",
    "pre_pause_research_review",
    "wrong_research_review_id",
    "missing_source_recovery_evidence",
    "missing_freshness_policy",
    "missing_display_rights_policy",
    "missing_freshness_window",
    "expired_freshness_window",
    "invalid_freshness_window_before_source",
])
def test_unmet_readiness_conditions_keep_listing_paused_with_no_event(catalog, bad_case):
    service, _, clock = catalog
    paused = _paused_approved(service)
    if bad_case in {"no_research_review", "pre_pause_research_review"}:
        record = paused
        pre_pause_research_id = next(r["id"] for r in paused["reviews"] if r["action"] == "research_verified")
    else:
        record = _confirm_risk(service, paused).data
        pre_pause_research_id = None
    sha = _preview_sha(service, record)
    body = _resume_body(record, clock, service_impact_sha256=sha)

    if bad_case == "no_research_review":
        body["research_review_id"] = None
    elif bad_case == "pre_pause_research_review":
        body["research_review_id"] = pre_pause_research_id
    elif bad_case == "wrong_research_review_id":
        body["research_review_id"] = str(uuid4())
    elif bad_case == "missing_source_recovery_evidence":
        body["source_recovery_evidence_ref"] = None
    elif bad_case == "missing_freshness_policy":
        body["policy_decision_refs"]["data_freshness"] = None
    elif bad_case == "missing_display_rights_policy":
        body["policy_decision_refs"]["display_rights"] = None
    elif bad_case == "missing_freshness_window":
        body["source_freshness_valid_until"] = None
    elif bad_case == "expired_freshness_window":
        body["source_freshness_valid_until"] = (clock.now - timedelta(seconds=1)).isoformat()
    elif bad_case == "invalid_freshness_window_before_source":
        body["source_freshness_valid_until"] = "2026-12-10T00:00:00Z"

    before_events = len(_outbox_events(service, record["id"]))
    with pytest.raises(ConflictError) as exc:
        _call_resume(service, record, body)
    assert exc.value.code == "catalog_resume_conditions_unmet"
    assert service.get_staff(STAFF_COMPLIANCE, record["id"]).data["listing_state"] == "paused"
    assert len(_outbox_events(service, record["id"])) == before_events


@pytest.mark.parametrize(("change", "expected_reason"), [
    (None, "unavailable"),
    ({"complete": False}, "incomplete"),
    ({"valid_until": datetime(2026, 12, 12, tzinfo=timezone.utc)}, "expired"),
    ({"links": None}, "unverified"),
    (TimeoutError("secret-provider-timeout"), "unavailable"),
    (ConnectionError("secret-provider-conn"), "unavailable"),
    (DependencyUnavailableError("secret-provider-down"), "unavailable"),
])
def test_service_link_failures_keep_listing_paused_without_leaking_details(catalog, change, expected_reason):
    service, port, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))

    def broken(request):
        if isinstance(change, Exception):
            raise change
        return None if change is None else port.snapshot(request, **change)

    port.result = broken
    before_events = len(_outbox_events(service, confirmed["id"]))
    with pytest.raises(ConflictError) as exc:
        _call_resume(service, confirmed, body)
    assert exc.value.code == "catalog_resume_conditions_unmet"
    assert f"service_links:{expected_reason}" in str(exc.value)
    assert "secret-provider" not in str(exc.value)
    assert service.get_staff(STAFF_COMPLIANCE, confirmed["id"]).data["listing_state"] == "paused"
    assert len(_outbox_events(service, confirmed["id"])) == before_events


def test_unwired_service_link_port_keeps_listing_paused(catalog):
    service, _, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    unwired = PortfolioCatalogService(service.repository, clock=clock, service_links=None)
    before_events = len(_outbox_events(service, confirmed["id"]))
    with pytest.raises(ConflictError) as exc:
        _call_resume(unwired, confirmed, body)
    assert "service_links:unavailable" in str(exc.value)
    assert service.get_staff(STAFF_COMPLIANCE, confirmed["id"]).data["listing_state"] == "paused"
    assert len(_outbox_events(service, confirmed["id"])) == before_events


def test_mismatched_service_impact_digest_is_rejected(catalog):
    service, _, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    body["service_impact_sha256"] = "0" * 64
    before = service.repository.snapshot()
    with pytest.raises(StaleVersionError):
        _call_resume(service, confirmed, body)
    assert service.repository.snapshot() == before


def test_service_link_valid_until_expiring_before_commit_is_rejected(catalog):
    service, port, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))

    def expires_at_commit(request):
        # Valid when read, already expired by the time atomic() calls self._clock().
        return port.snapshot(request, valid_until=clock.now + timedelta(seconds=1))

    port.result = expires_at_commit
    before_events = len(_outbox_events(service, confirmed["id"]))
    with pytest.raises(ConflictError) as exc:
        _call_resume(service, confirmed, body)
    assert "service_links:expired" in str(exc.value)
    assert len(_outbox_events(service, confirmed["id"])) == before_events


def test_freshness_window_expiring_before_commit_is_rejected(catalog):
    service, _, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    # Set freshness deadline equal to the commit clock tick (will be <= now at commit).
    body["source_freshness_valid_until"] = (clock.now + timedelta(seconds=1)).isoformat()
    before_events = len(_outbox_events(service, confirmed["id"]))
    with pytest.raises(ConflictError) as exc:
        _call_resume(service, confirmed, body)
    assert "source_freshness_expired" in str(exc.value)
    assert len(_outbox_events(service, confirmed["id"])) == before_events


# ------------------------------------ locking & triple-check concurrency


def test_service_link_lookup_does_not_hold_catalog_lock(catalog):
    service, port, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    acquired = []

    def probe_lock(request):
        def try_acquire():
            got = service.repository._lock.acquire(blocking=False)
            if got:
                service.repository._lock.release()
            acquired.append(got)

        worker = Thread(target=try_acquire)
        worker.start()
        worker.join(timeout=2)
        return port.snapshot(request)

    port.result = probe_lock
    resumed = _call_resume(service, confirmed, body).data
    assert resumed["listing_state"] == "approved"
    assert acquired == [True]


@pytest.mark.parametrize("race", ["new_source", "quarantined_source", "review"])
def test_change_during_service_link_lookup_is_rejected(catalog, race):
    service, port, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    after_race = None

    def interleaved(request):
        nonlocal after_race
        if race == "review":
            _confirm_risk(service, confirmed)
        else:
            _ingest(service, 2, verified=(race == "new_source"))
        after_race = service.repository.snapshot()
        return port.snapshot(request)

    port.result = interleaved
    with pytest.raises(StaleVersionError):
        _call_resume(service, confirmed, body)
    assert after_race is not None and service.repository.snapshot() == after_race


def test_change_between_check2_and_check3_atomic_is_rejected(catalog, monkeypatch):
    service, _, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    original_atomic = service.repository.atomic
    raced = False

    def racing_atomic(callback):
        nonlocal raced
        if not raced:
            raced = True
            _ingest(service, 2)
        return original_atomic(callback)

    monkeypatch.setattr(service.repository, "atomic", racing_atomic)
    before_events = len(_outbox_events(service, confirmed["id"]))
    with pytest.raises(StaleVersionError):
        _call_resume(service, confirmed, body)
    assert service.get_staff(STAFF_COMPLIANCE, confirmed["id"]).data["listing_state"] == "paused"
    assert len(_outbox_events(service, confirmed["id"])) == before_events


# ------------------------------------ RBAC, preconditions & idempotency


@pytest.mark.parametrize("actor", [
    STAFF_PRODUCT,
    STAFF_RESEARCH,
    replace(STAFF_COMPLIANCE, roles=frozenset({"admin"})),
    replace(STAFF_COMPLIANCE, scopes=frozenset()),
    replace(STAFF_COMPLIANCE, scopes=SCOPE),  # string instead of frozenset
    MEMBER,
    ActorContext(TENANT, str(uuid4()), frozenset({"pantheon_adapter"}), principal_type="integration"),
])
def test_resume_unauthorized_callers_are_denied_and_audited(catalog, actor):
    service, port, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    before = service.repository.snapshot()
    calls_before = len(port.calls)
    with pytest.raises(ForbiddenError):
        _call_resume(service, confirmed, body, actor=actor)
    after = service.repository.snapshot()
    denied = after.audit_events.pop()
    assert after == before and len(port.calls) == calls_before
    assert (denied.action, denied.actor_id, denied.result) == (
        "catalog.resume_portfolio_catalog", actor.actor_id, "denied",
    )


def test_resume_provider_denial_is_forbidden_without_leaking_details(catalog):
    service, port, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))

    def deny(request):
        raise ForbiddenError("private-provider-detail")

    port.result = deny
    with pytest.raises(ForbiddenError) as exc:
        _call_resume(service, confirmed, body)
    assert "private-provider-detail" not in str(exc.value)
    assert service.repository.snapshot().audit_events[-1].action == "catalog.resume_portfolio_catalog"


@pytest.mark.parametrize("actor", [
    STAFF_PRODUCT,
    STAFF_COMPLIANCE_REVIEWER,
    STAFF_COMPLIANCE,
    MEMBER,
    ActorContext(TENANT, str(uuid4()), frozenset({"pantheon_adapter"}), principal_type="integration"),
])
def test_confirm_resume_risk_unauthorized_callers_are_denied_and_audited(catalog, actor):
    service, _, _ = catalog
    paused = _paused_approved(service)
    before = service.repository.snapshot()
    with pytest.raises(ForbiddenError):
        _confirm_risk(service, paused, actor=actor)
    after = service.repository.snapshot()
    denied = after.audit_events.pop()
    assert after == before
    assert (denied.action, denied.actor_id, denied.result) == (
        "catalog.confirm_resume_risk", actor.actor_id, "denied",
    )


def test_cross_tenant_resume_is_not_found_and_skips_service_links(catalog):
    service, port, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    other = replace(STAFF_COMPLIANCE, tenant_id=str(uuid4()))
    calls_before = len(port.calls)
    with pytest.raises(NotFoundError):
        _call_resume(service, confirmed, body, actor=other)
    assert len(port.calls) == calls_before


def test_resume_preconditions_and_version_checks(catalog):
    service, port, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    calls_before = len(port.calls)

    with pytest.raises(PreconditionRequiredError):
        _call_resume(service, confirmed, body, expected_version=None, use_explicit_version=True)
    with pytest.raises(ValidationError):
        _call_resume(service, confirmed, body, expected_version=True, use_explicit_version=True)
    with pytest.raises(ValidationError):
        _call_resume(service, confirmed, body, expected_version=0, use_explicit_version=True)
    with pytest.raises(ValidationError):
        _call_resume(service, confirmed, body, idempotency_key="")
    with pytest.raises(StaleVersionError):
        _call_resume(service, confirmed, body, expected_version=confirmed["version"] - 1, use_explicit_version=True)
    with pytest.raises(StaleVersionError):
        _call_resume(service, confirmed, body, expected_portfolio_ref="model-b")
    with pytest.raises(StaleVersionError):
        _call_resume(service, confirmed, body, expected_source_snapshot_sha256="0" * 64)
    assert len(port.calls) == calls_before

    # Non-paused listing is rejected with catalog_listing_not_paused.
    live = _approve(service, _ingest(service, 1, model="model-live"))
    with pytest.raises(ConflictError) as exc:
        _call_resume(service, live, body)
    assert exc.value.code == "catalog_listing_not_paused"


def test_resume_idempotency_replay_and_payload_mismatch(catalog):
    service, port, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    key = "resume-idem-001"
    first = _call_resume(service, confirmed, body, idempotency_key=key)
    assert first.idempotency_replayed is False
    snapshot_after = service.repository.snapshot()
    calls_after = len(port.calls)

    # Same key + same payload replays receipt without touching service links or adding events.
    replay = _call_resume(service, confirmed, body, idempotency_key=key)
    assert replay.idempotency_replayed is True
    assert replay.etag == first.etag
    assert replay.data == first.data
    assert replay.status == first.status
    assert len(port.calls) == calls_after
    assert service.repository.snapshot() == snapshot_after

    # Same key + different payload fails with idempotency_payload_mismatch.
    changed = {**body, "reason_code": "different_reason"}
    with pytest.raises(ConflictError) as exc:
        _call_resume(service, confirmed, changed, idempotency_key=key)
    assert exc.value.code == "idempotency_payload_mismatch"
    assert service.repository.snapshot() == snapshot_after


# ------------------------------------ model isolation & service scope


def test_resuming_model_a_does_not_affect_model_b(catalog):
    service, _, clock = catalog
    model_a = _paused_approved(service, model="model-a")
    model_b = _paused_approved(service, model="model-b")
    b_before = service.get_staff(STAFF_COMPLIANCE, model_b["id"]).data
    b_events_before = _outbox_events(service, model_b["id"])

    confirmed_a, body_a = _prepare_resumable(service, clock, model_a)
    resumed_a = _call_resume(service, confirmed_a, body_a).data
    assert resumed_a["listing_state"] == "approved"
    _accept(catalog, resumed_a)
    assert [item["portfolio_ref"] for item in service.list_public(MEMBER).data["items"]] == ["model-a"]

    assert service.get_staff(STAFF_COMPLIANCE, model_b["id"]).data == b_before
    assert _outbox_events(service, model_b["id"]) == b_events_before


def test_service_scope_validation_and_empty_service_set(catalog):
    service, port, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))

    # Stale signal replay is explicitly forbidden.
    with pytest.raises(ValidationError) as exc:
        _call_resume(service, confirmed, {**body, "resume_scope": {**body["resume_scope"], "replay_stale_signals": True}})
    assert exc.value.code == "catalog_stale_signal_replay_forbidden"

    # Overlapping resumed & excluded service refs rejected.
    with pytest.raises(ValidationError):
        _call_resume(service, confirmed, {**body, "resumed_service_refs": [str(ACTIVE_A), str(TERMINATED_A)]})

    # Foreign / unknown service ref in resumed_service_refs rejected.
    with pytest.raises(ConflictError) as exc:
        _call_resume(service, confirmed, {**body, "resumed_service_refs": [str(ACTIVE_A), str(FOREIGN_SERVICE)]})
    assert exc.value.code == "catalog_resume_scope_invalid"

    # Unaccounted active service rejected.
    with pytest.raises(ConflictError) as exc:
        _call_resume(service, confirmed, {**body, "resumed_service_refs": []})
    assert exc.value.code == "catalog_resume_scope_incomplete"

    # Proven empty service set succeeds cleanly.
    port.default_links = ()
    empty_sha = _preview_sha(service, confirmed)
    empty_body = _resume_body(
        confirmed, clock, service_impact_sha256=empty_sha,
        resumed_service_refs=[], excluded_service_refs=[],
    )
    resumed = _call_resume(service, confirmed, empty_body).data
    assert resumed["listing_state"] == "approved"
    assert resumed["resume_summary"]["resumed_service_refs"] == []
    assert resumed["resume_summary"]["non_resumable_services"] == []


# ------------------------------------ atomicity & mid-transaction rollback


def test_mid_transaction_failure_rolls_back_resume_completely(catalog, monkeypatch):
    service, _, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    before = service.repository.snapshot()

    def boom(*args, **kwargs):
        raise RuntimeError("injected outbox failure")

    monkeypatch.setattr(service, "_append_event", boom)
    with pytest.raises(RuntimeError, match="injected outbox failure"):
        _call_resume(service, confirmed, body)
    assert service.repository.snapshot() == before
    assert service.get_staff(STAFF_COMPLIANCE, confirmed["id"]).data["listing_state"] == "paused"


def test_mid_transaction_failure_rolls_back_confirm_resume_risk_completely(catalog, monkeypatch):
    service, _, _ = catalog
    paused = _paused_approved(service)
    before = service.repository.snapshot()

    def boom(*args, **kwargs):
        raise RuntimeError("injected risk confirm failure")

    monkeypatch.setattr(service, "_append_event", boom)
    with pytest.raises(RuntimeError, match="injected risk confirm failure"):
        _confirm_risk(service, paused)
    assert service.repository.snapshot() == before
    assert service.get_staff(STAFF_COMPLIANCE, paused["id"]).data["listing_state"] == "paused"


# ------------------------------------ takeover review findings (Claude)


def test_confirm_resume_risk_event_matches_the_registered_schema(catalog):
    """The event name is already registered and its v1 payload is closed."""
    service, _, _ = catalog
    confirmed = _confirm_risk(service, _paused_approved(service)).data
    event = max(_outbox_events(service, confirmed["id"]), key=lambda e: e.sequence_no)
    schemas = Path(__file__).resolve().parents[3] / "events" / "schemas"
    schema = json.loads((schemas / f"{event.event_type}.v1.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(event.envelope())
    assert event.payload["listing_state"] == "paused"


def test_approved_listing_cannot_be_published_with_new_subscriptions_kept_paused(catalog):
    """Restoring ``approved`` republishes the listing, so the narrower scope cannot be honoured."""
    service, _, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    body["resume_scope"]["new_subscriptions"] = "keep_paused"
    before = service.repository.snapshot()
    with pytest.raises(ConflictError) as exc:
        _call_resume(service, confirmed, body)
    assert exc.value.code == "catalog_resume_scope_unsupported"
    assert service.repository.snapshot() == before
    assert service.list_public(MEMBER).data["items"] == []


@pytest.mark.parametrize("field", ["new_subscriptions", "existing_services"])
@pytest.mark.parametrize("value", [[], {}, None, True])
def test_malformed_resume_scope_is_a_validation_error(catalog, field, value):
    service, port, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    calls = len(port.calls)
    body["resume_scope"][field] = value
    with pytest.raises(ValidationError) as exc:
        _call_resume(service, confirmed, body)
    assert exc.value.field_name == f"resume_scope.{field}"
    assert len(port.calls) == calls


def test_excluded_pending_application_is_not_also_deferred(catalog):
    service, _, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    body["excluded_service_refs"].append({"service_ref": str(PENDING_APP_A), "reason": "member_unsubscribed"})
    body["excluded_service_refs"].append({"service_ref": str(FOREIGN_SERVICE), "reason": "contract_terminated"})
    summary = _call_resume(service, confirmed, body).data["resume_summary"]
    listed = {row["service_ref"]: row["in_service_impact"] for row in summary["non_resumable_services"]}
    # A reference the verified links do not know stays marked as the caller's claim only.
    assert listed[str(PENDING_APP_A)] is True and listed[str(FOREIGN_SERVICE)] is False
    assert summary["deferred_application_refs"] == []


def test_conditions_still_open_when_a_resume_is_accepted(catalog):
    """Pins which DEV-11 conditions the command settles by other evidence; see the contract, section 3."""
    service, _, clock = catalog
    confirmed, body = _prepare_resumable(service, clock, _paused_approved(service))
    readiness = service.check_resume_readiness(
        STAFF_COMPLIANCE, confirmed["id"], expected_version=confirmed["version"],
        expected_portfolio_ref=confirmed["portfolio_ref"],
        expected_source_snapshot_sha256=confirmed["source_snapshot_sha256"],
    ).data
    assert {row["condition"]: row["reason"] for row in readiness["conditions"] if row["status"] != "satisfied"} == {
        "pause_release": "release_not_recorded",
        "source_recovery": "no_source_after_pause",
        "risk_level": "no_source_after_pause",
        "product_review": "review_predates_pause",
        "compliance_review": "review_predates_pause",
        "data_freshness": "pending_approval",
        "display_rights": "pending_approval",
    }
    assert _call_resume(service, confirmed, body).data["listing_state"] == "approved"


def test_confirm_resume_risk_preconditions_and_idempotency(catalog):
    service, _, _ = catalog
    paused = _paused_approved(service)
    before = service.repository.snapshot()
    with pytest.raises(StaleVersionError):
        _confirm_risk(service, paused, expected_version=paused["version"] - 1)
    with pytest.raises(ValidationError):
        _confirm_risk(service, paused, expected_version=0)
    with pytest.raises(ValidationError):
        _confirm_risk(service, paused, idempotency_key=" ")
    with pytest.raises(PreconditionRequiredError):
        service.confirm_resume_risk(
            STAFF_RESEARCH, paused["id"], {}, expected_version=None, expected_portfolio_ref=paused["portfolio_ref"],
            expected_source_snapshot_sha256=paused["source_snapshot_sha256"], idempotency_key="confirm-001",
        )
    assert service.repository.snapshot() == before

    first = _confirm_risk(service, paused, idempotency_key="confirm-001")
    committed = service.repository.snapshot()
    replay = _confirm_risk(service, paused, idempotency_key="confirm-001")
    assert replay.idempotency_replayed is True and replay.data == first.data
    with pytest.raises(ConflictError) as exc:
        _confirm_risk(service, paused, idempotency_key="confirm-001", evidence_ref="synthetic://other")
    assert exc.value.code == "idempotency_payload_mismatch"
    assert service.repository.snapshot() == committed


@pytest.mark.parametrize("step", ["_append_audit", "_append_event", "_staff_response"])
@pytest.mark.parametrize("command", ["confirm", "resume"])
def test_failure_after_any_write_step_leaves_nothing_behind(catalog, monkeypatch, step, command):
    """Fail after the step has run, so its own writes must be undone too."""
    service, _, clock = catalog
    paused = _paused_approved(service)
    confirmed, body = _prepare_resumable(service, clock, paused) if command == "resume" else (paused, None)
    before = service.repository.snapshot()
    real = getattr(service, step)

    def late_failure(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("injected late failure")

    monkeypatch.setattr(service, step, late_failure)
    with pytest.raises(RuntimeError, match="injected late failure"):
        _call_resume(service, confirmed, body) if command == "resume" else _confirm_risk(service, paused)
    assert service.repository.snapshot() == before


# ------------------------------------ PostgreSQL storage as it is today


def test_both_resume_commands_persist_in_postgres_and_replay_after_a_restart(pg):
    """The catalogue proposal stores the resume decision, its scope and both original answers."""
    links = SyntheticLinks(SimpleNamespace(now=utc_now()))
    links.is_fake = False

    def restarted():
        return PortfolioCatalogService(pg_cases._repository(pg.dsn), environment="production", service_links=links)

    service = restarted()
    record = pg_cases._ingest(service, pg_cases._source()).data
    for version, step in enumerate(pg_cases.STEPS, 1):
        record = pg_cases._review(service, record["id"], version, step).data
    assert record["listing_state"] == "paused"
    research = ActorContext(pg_cases.TENANT, pg_cases.RESEARCH, frozenset({"research_supervisor"}))
    confirmed = _confirm_risk(service, record, actor=research, idempotency_key="confirm-risk-pg").data
    assert confirmed["listing_state"] == "paused"
    assert _confirm_risk(restarted(), record, actor=research, idempotency_key="confirm-risk-pg").data == confirmed

    actor = ActorContext(
        pg_cases.TENANT, pg_cases.COMPLIANCE, frozenset({"compliance_supervisor"}), scopes=frozenset({SCOPE}),
    )
    confirmed = service.get_staff(actor, record["id"]).data
    body = _resume_body(
        confirmed, SimpleNamespace(now=utc_now()), service_impact_sha256=_preview_sha(service, confirmed, actor),
    )
    resumed = _call_resume(service, confirmed, body, actor=actor, idempotency_key="resume-pg-1")
    after = pg_cases._rows(pg)
    replay = _call_resume(restarted(), confirmed, body, actor=actor, idempotency_key="resume-pg-1")
    assert replay.idempotency_replayed and replay.data == resumed.data and pg_cases._rows(pg) == after

    stored = restarted().get_staff(actor, record["id"]).data
    assert stored["listing_state"] == "approved"
    review = stored["reviews"][-1]
    summary = resumed.data["resume_summary"]
    assert review["action"] == "resume" and review["id"] == summary["resume_review_id"]
    assert review["details"] == {name: value for name, value in summary.items() if name != "resume_review_id"}
    events = [event for event in pg_cases._repository(pg.dsn).snapshot().outbox.values()
              if event.event_type == "portfolio.catalog_resumed"]
    assert len(events) == 1 and events[0].payload["resumed_service_refs"] == summary["resumed_service_refs"]
