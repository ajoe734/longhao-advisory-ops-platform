"""UC-02-C step 4: what still blocks a paused listing, read through the real catalog commands."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest

from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.catalog.service_impact import ServiceLink, ServiceLinkSnapshot
from modules.pantheon_intake.domain import ActorContext
from qa.test_ux_v4_catalog import catalog_snapshot


TENANT = str(uuid4())
SCOPE = "catalog:service_impact:read"
STAFF = ActorContext(TENANT, str(uuid4()), frozenset({"research_supervisor"}), scopes=frozenset({SCOPE}))
STEPS = (
    ("product_operator", "product_verified"),
    ("research_supervisor", "research_verified"),
    ("compliance_reviewer", "compliance_approved"),
)


class Clock:
    """Every reading is one second later, so receipts and reviews have a real order."""

    def __init__(self):
        self.now = datetime(2026, 12, 12, tzinfo=timezone.utc)

    def __call__(self):
        self.now += timedelta(seconds=1)
        return self.now


class SyntheticLinks:
    is_fake = True

    def __init__(self, clock):
        self.calls = []
        self.result = lambda request: links(request, clock.now)

    def read(self, request):
        self.calls.append(request)
        return self.result(request)


def links(request, now, **changes):
    rows = tuple(
        ServiceLink(request.context.tenant_id, request.portfolio_ref, kind, UUID(int=n), n)
        for n, kind in ((1, "active_service"), (2, "pending_signature"))
    )
    return replace(ServiceLinkSnapshot(
        request=request, source_version=9, observed_at=now - timedelta(minutes=1),
        valid_until=now + timedelta(minutes=1), complete=True, links=rows,
    ), **changes)


@pytest.fixture
def catalog():
    clock = Clock()
    port = SyntheticLinks(clock)
    return PortfolioCatalogService(CatalogRepository(), clock=clock, service_links=port), port


def ingest(service, version, *, risk="moderate", model="model-a", tenant=TENANT, verified=True):
    adapter = ActorContext(tenant, str(uuid4()), frozenset({"pantheon_adapter"}), principal_type="integration")
    payload = catalog_snapshot(str(uuid4()), source_version=version, verified=verified)
    payload["portfolio"]["external_id"] = model
    payload["risk_snapshot"]["risk_level"] = risk
    return service.ingest_snapshot(adapter, payload, idempotency_key=str(uuid4())).data


def review(service, record, role, action):
    return service.review(
        ActorContext(record["tenant_id"], str(uuid5(NAMESPACE_URL, role)), frozenset({role})), record["id"],
        {"action": action, "reason_code": f"synthetic_{action}", "evidence_ref": f"synthetic://{action}"},
        expected_version=record["version"], idempotency_key=str(uuid4()),
    ).data


def approve(service, record):
    for role, action in STEPS:
        record = review(service, record, role, action)
    return record


def paused(service, version=1, **source):
    return review(service, approve(service, ingest(service, version, **source)), "compliance_supervisor", "pause")


def readiness(service, record, actor=STAFF, **changes):
    return service.check_resume_readiness(actor, record["id"], **{
        "expected_version": record["version"], "expected_portfolio_ref": record["portfolio_ref"],
        "expected_source_snapshot_sha256": record["source_snapshot_sha256"], **changes,
    }).data


def test_paused_listing_reports_what_is_still_missing(catalog):
    service, _ = catalog
    record = paused(service)
    # The existing reads say the listing is paused and offer nothing further.
    detail = service.get_staff(STAFF, record["id"]).data
    assert detail["listing_state"] == "paused" and detail["allowed_actions"] == []
    assert readiness(service, record)["conditions"]
