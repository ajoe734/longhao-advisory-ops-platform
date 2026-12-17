"""S02.2 read adapter. Only identity and link evidence are synthetic."""

from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from modules.catalog.http import CatalogController, create_fastapi_router
from modules.pantheon_intake.domain import ForbiddenError
from qa.test_ux_v4_catalog import catalog_snapshot, client as client, ingest as signed_ingest
from test_ux5_service_impact import (
    APPLICATION, NOW, OTHER, SERVICE, STAFF, assert_unknown, catalog as catalog, ingest, snapshot,
)


def path(record):
    return f"/api/v1/catalog/portfolios/{record['id']}/service-impact"


def query(record, **changes):
    return {
        "expected_version": str(record["version"]),
        "expected_portfolio_ref": record["portfolio_ref"],
        "expected_source_snapshot_sha256": record["source_snapshot_sha256"],
        **changes,
    }


@pytest.fixture
def http(catalog):
    identity = [STAFF]
    app = FastAPI()
    app.include_router(create_fastapi_router(catalog[0], lambda request: identity[0]), prefix="/api/v1")
    with TestClient(app) as adapter:
        yield adapter, identity


def test_controller_reads_bound_source_and_rechecks_digest(catalog):
    service, links, record = catalog
    controller = CatalogController(service)
    before = service.repository.snapshot()

    def read(**changes):
        return controller.handle(
            "preview_service_impact", STAFF, path={"portfolio_id": record["id"]},
            query=query(record, **changes), headers={"X-Correlation-Id": "synthetic-impact"},
        )

    first = read()
    assert first.status == 200 and first.body["status"] == "known"
    assert first.headers["X-Correlation-Id"] == "synthetic-impact"
    assert first.body["active_services"]["items"] == [{"id": str(SERVICE), "version": 3}]
    digest = first.body["preview_sha256"]
    assert read(expected_preview_sha256=digest).body == first.body
    links.result = lambda request: replace(snapshot(request), links=())
    assert read(expected_preview_sha256=digest).status == 412
    assert len(links.calls) == 3
    assert service.repository.snapshot() == before


def test_http_rechecks_known_then_expired_and_distinguishes_empty(catalog, http):
    service, links, record = catalog
    adapter, _ = http
    before = service.repository.snapshot()
    response = adapter.get(path(record), params=query(record))
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "idempotency-replayed" not in response.headers
    data = response.json()
    assert data["pending_applications"] == {"count": 1, "items": [{"id": str(APPLICATION), "version": 1}]}
    assert links.calls[0].context == STAFF
    assert links.calls[0].source_snapshot_sha256 == record["source_snapshot_sha256"]
    repeat = query(record, expected_preview_sha256=data["preview_sha256"])
    assert adapter.get(path(record), params=repeat).json() == data
    links.result = lambda request: replace(snapshot(request), valid_until=NOW)
    changed = adapter.get(path(record), params=repeat)
    assert changed.status_code == 412 and changed.json()["code"] == "stale_version"
    assert str(APPLICATION) not in changed.text
    expired = adapter.get(path(record), params=query(record)).json()
    assert_unknown(expired)
    assert expired["reason"] == "expired"
    links.result = lambda request: replace(snapshot(request), links=())
    empty = adapter.get(path(record), params=query(record)).json()
    assert empty["status"] == "known"
    assert empty["active_services"] == empty["pending_applications"] == {"count": 0, "items": []}
    assert len(links.calls) == 5
    assert service.repository.snapshot() == before


def test_composed_resolver_does_not_grant_scope_to_staff(client):
    result = signed_ingest(client, catalog_snapshot(str(uuid4()), source_version=1), "impact-source")
    assert result.status_code == 202
    record = result.json()
    response = client.get(path(record), params=query(record), headers={
        "Authorization": "Bearer synthetic-research-supervisor",
        "X-Scopes": "catalog:service_impact:read",
    })
    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"
