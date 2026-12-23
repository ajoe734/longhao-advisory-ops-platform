"""UC-02-C conditional resume command tests through PortfolioCatalogService.

Synthetic identities, snapshots and service links only.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest

from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.catalog.service_impact import ServiceLink, ServiceLinkSnapshot
from modules.pantheon_intake.domain import ActorContext, ValidationError
from qa.test_ux_v4_catalog import catalog_snapshot


TENANT = str(uuid4())
SCOPE = "catalog:service_impact:read"
STAFF_COMPLIANCE = ActorContext(
    TENANT, str(uuid4()), frozenset({"compliance_supervisor"}), scopes=frozenset({SCOPE}),
)
STAFF_RESEARCH = ActorContext(
    TENANT, str(uuid4()), frozenset({"research_supervisor"}), scopes=frozenset({SCOPE}),
)
STEPS = (
    ("product_operator", "product_verified"),
    ("research_supervisor", "research_verified"),
    ("compliance_reviewer", "compliance_approved"),
)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 12, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


class SyntheticLinks:
    is_fake = True

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.calls = []
        self.result = lambda request: ServiceLinkSnapshot(
            request=request,
            source_version=9,
            observed_at=clock.now - timedelta(minutes=1),
            valid_until=clock.now + timedelta(minutes=5),
            complete=True,
            links=(
                ServiceLink(request.context.tenant_id, request.portfolio_ref, "active_service", UUID(int=1), 1),
            ),
        )

    def read(self, request):
        self.calls.append(request)
        return self.result(request)


def _ingest(service: PortfolioCatalogService, version: int = 1, *, model: str = "model-a") -> dict:
    adapter = ActorContext(TENANT, str(uuid4()), frozenset({"pantheon_adapter"}), principal_type="integration")
    payload = catalog_snapshot(str(uuid4()), source_version=version)
    payload["portfolio"]["external_id"] = model
    payload["portfolio"]["source_ref"]["external_id"] = model
    return service.ingest_snapshot(adapter, payload, idempotency_key=str(uuid4())).data


def _review(service: PortfolioCatalogService, record: dict, role: str, action: str) -> dict:
    return service.review(
        ActorContext(record["tenant_id"], str(uuid5(NAMESPACE_URL, role)), frozenset({role})),
        record["id"],
        {"action": action, "reason_code": f"synthetic_{action}", "evidence_ref": f"synthetic://{action}"},
        expected_version=record["version"],
        idempotency_key=str(uuid4()),
    ).data


def _paused_approved(service: PortfolioCatalogService, model: str = "model-a") -> dict:
    record = _ingest(service, 1, model=model)
    for role, action in STEPS:
        record = _review(service, record, role, action)
    return _review(service, record, "compliance_supervisor", "pause")


def test_paused_listing_has_no_resume_command_gap() -> None:
    """Reproduces the baseline gap at 15bf3d69: paused listings have no resume command."""
    clock = Clock()
    links = SyntheticLinks(clock)
    service = PortfolioCatalogService(CatalogRepository(), clock=clock, service_links=links)
    paused = _paused_approved(service)

    detail = service.get_staff(STAFF_RESEARCH, paused["id"]).data
    assert detail["listing_state"] == "paused"
    assert detail["allowed_actions"] == []

    with pytest.raises(ValidationError):
        service.review(
            STAFF_COMPLIANCE,
            paused["id"],
            {"action": "resume", "reason_code": "synthetic_resume", "evidence_ref": "synthetic://resume"},
            expected_version=paused["version"],
            idempotency_key=str(uuid4()),
        )

    pause_review_id = paused["reviews"][-1]["id"]
    service.resume(
        STAFF_COMPLIANCE,
        paused["id"],
        {
            "reason_code": "synthetic_resume",
            "evidence_ref": "synthetic://resume",
            "pause_review_id": pause_review_id,
            "research_review_id": None,
            "source_recovery_evidence_ref": "synthetic://source-recovery",
            "source_freshness_valid_until": (clock.now + timedelta(hours=1)).isoformat(),
            "policy_decision_refs": {
                "data_freshness": "synthetic://policy/freshness",
                "display_rights": "synthetic://policy/display-rights",
            },
            "service_impact_sha256": None,
            "resume_scope": {
                "new_subscriptions": "resume",
                "existing_services": "resume_verified",
                "replay_stale_signals": False,
            },
            "resumed_service_refs": [],
            "excluded_service_refs": [],
        },
        expected_version=paused["version"],
        expected_portfolio_ref=paused["portfolio_ref"],
        expected_source_snapshot_sha256=paused["source_snapshot_sha256"],
        idempotency_key=str(uuid4()),
    )
