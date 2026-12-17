"""S02.2 uses the real catalog command and read paths with synthetic service links."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.pantheon_intake.domain import ActorContext, StaleVersionError
from qa.test_ux_v4_catalog import catalog_snapshot


NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)
STAFF = ActorContext(
    str(uuid4()), str(uuid4()), frozenset({"research_supervisor"}),
    scopes=frozenset({"catalog:service_impact:read"}),
)
OTHER = replace(STAFF, tenant_id=str(uuid4()))
SERVICE = UUID(int=1)
APPLICATION = UUID(int=2)


class SyntheticLinks:
    is_fake = True

    def __init__(self):
        self.calls = []
        self.result = lambda request: None

    def read(self, request):
        self.calls.append(request)
        return self.result(request)


def snapshot(request):
    from modules.catalog.service_impact import ServiceLink, ServiceLinkSnapshot

    return ServiceLinkSnapshot(
        request=request, source_version=9, observed_at=NOW - timedelta(minutes=1),
        valid_until=NOW + timedelta(minutes=1), complete=True,
        links=(
            ServiceLink(request.context.tenant_id, request.portfolio_ref, "active_service", SERVICE, 3),
            ServiceLink(request.context.tenant_id, request.portfolio_ref, "pending_signature", APPLICATION, 1),
        ),
    )


def ingest(service, *, tenant=STAFF.tenant_id, version=1, model="model-a", verified=True):
    adapter = ActorContext(tenant, str(uuid4()), frozenset({"pantheon_adapter"}), principal_type="integration")
    payload = catalog_snapshot(str(uuid4()), source_version=version, verified=verified)
    payload["portfolio"]["external_id"] = model
    payload["portfolio"]["source_ref"]["external_id"] = model
    return service.ingest_snapshot(adapter, payload, idempotency_key=str(uuid4())).data


def preview(service, record, actor=STAFF, previous=None):
    return service.preview_service_impact(
        actor, record["id"], expected_version=record["version"],
        expected_portfolio_ref=record["portfolio_ref"],
        expected_source_snapshot_sha256=record["source_snapshot_sha256"],
        expected_preview_sha256=previous,
    ).data


def assert_unknown(data):
    assert data["status"] == "unknown"
    assert data["active_services"] is None and data["pending_applications"] is None
    assert data["preview_sha256"] is None
    assert str(SERVICE) not in str(data) and str(APPLICATION) not in str(data)


def test_missing_source_is_not_zero_impact():
    service = PortfolioCatalogService(CatalogRepository(), clock=lambda: NOW)
    record = ingest(service)
    assert_unknown(preview(service, record))


def test_same_model_in_another_tenant_cannot_supply_services():
    port = SyntheticLinks()
    service = PortfolioCatalogService(CatalogRepository(), clock=lambda: NOW, service_links=port)
    record = ingest(service)
    other = ingest(service, tenant=OTHER.tenant_id)
    assert record["portfolio_ref"] == other["portfolio_ref"]
    port.result = lambda request: snapshot(replace(request, context=OTHER))
    assert_unknown(preview(service, record))


def test_new_source_revision_invalidates_previous_preview():
    port = SyntheticLinks()
    port.result = snapshot
    service = PortfolioCatalogService(CatalogRepository(), clock=lambda: NOW, service_links=port)
    first = ingest(service)
    old = preview(service, first)
    second = ingest(service, version=2)
    assert first["version"] == second["version"] == 1
    with pytest.raises(StaleVersionError):
        preview(service, first, previous=old["preview_sha256"])
    assert len(port.calls) == 1
    with pytest.raises(StaleVersionError):
        preview(service, second, previous=old["preview_sha256"])
