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
    APPLICATION, NOW, OTHER, SERVICE, STAFF, assert_only_denial, assert_unknown, catalog as catalog, ingest, snapshot,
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


def test_composed_issuer_without_scope_rejects_header(client, monkeypatch):
    issuer = client.app.state.runtime.base_authenticator
    marker = "Bearer synthetic-research-supervisor"
    result = signed_ingest(client, catalog_snapshot(str(uuid4()), source_version=1), "impact-source")
    assert result.status_code == 202
    record = result.json()
    assert client.get(path(record), params=query(record), headers={"Authorization": marker}).status_code == 200
    monkeypatch.delitem(issuer._catalog_grants, issuer._principals[marker])
    response = client.get(path(record), params=query(record), headers={
        "Authorization": marker,
        "X-Scopes": "catalog:service_impact:read",
    })
    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"


@pytest.mark.parametrize("changes", [
    {"expected_version": "2"}, {"expected_portfolio_ref": "other-model"},
    {"expected_source_snapshot_sha256": "0" * 64},
])
def test_wrong_binding_never_reads_links(catalog, http, changes):
    service, links, record = catalog
    adapter, _ = http
    before = service.repository.snapshot()
    result = adapter.get(path(record), params=query(record, **changes))
    assert result.status_code == 412 and result.json()["current_version"] == record["version"]
    assert not links.calls
    assert service.repository.snapshot() == before


@pytest.mark.parametrize("changes", [
    {"expected_version": None}, {"expected_version": "0"}, {"expected_version": "1.0"},
    {"expected_version": "1" * 5000}, {"expected_portfolio_ref": " "},
    {"expected_source_snapshot_sha256": ""}, {"expected_preview_sha256": ""},
    {"expected_preview_sha256": "F" * 64}, {"scopes": "catalog:service_impact:read"},
    {"expected_version": ["2", "1"]},
])
def test_invalid_or_ambiguous_query_is_not_downgraded_to_a_first_read(catalog, http, changes):
    service, links, record = catalog
    adapter, _ = http
    before = service.repository.snapshot()
    params = {k: v for k, v in query(record, **changes).items() if v is not None}
    result = adapter.get(path(record), params=params)
    assert result.status_code == 422
    assert result.headers["content-type"] == "application/problem+json"
    assert result.headers["cache-control"] == "no-store"
    assert not links.calls
    assert service.repository.snapshot() == before


def test_new_catalog_snapshot_invalidates_old_binding_and_digest(catalog, http):
    service, links, record = catalog
    adapter, _ = http
    first = adapter.get(path(record), params=query(record)).json()
    newer = ingest(service, version=2)
    before = service.repository.snapshot()
    for selected in (record, newer):
        result = adapter.get(path(selected), params=query(selected, expected_preview_sha256=first["preview_sha256"]))
        assert result.status_code == 412
    assert [request.record_id for request in links.calls] == [record["id"], newer["id"]]
    assert service.repository.snapshot() == before


def test_cross_tenant_source_and_mixed_evidence_are_not_disclosed(catalog, http):
    service, links, record = catalog
    adapter, identity = http
    ingest(service, tenant=OTHER.tenant_id)
    before = service.repository.snapshot()
    identity[0] = OTHER
    assert adapter.get(path(record), params=query(record)).status_code == 404
    assert not links.calls
    identity[0] = STAFF
    links.result = lambda request: snapshot(replace(request, context=OTHER))
    result = adapter.get(path(record), params=query(record))
    assert result.status_code == 200 and result.json()["reason"] == "unverified"
    assert_unknown(result.json())
    links.result = lambda request: None
    missing = adapter.get(path(record), params=query(record))
    assert missing.status_code == 200 and missing.json()["reason"] == "unavailable"
    assert_unknown(missing.json())
    assert service.repository.snapshot() == before


@pytest.mark.parametrize("revoked", ["scope", "role", "provider"])
def test_revocation_rechecks_even_with_digest_and_injected_claims(catalog, http, revoked):
    service, links, record = catalog
    adapter, identity = http
    before = service.repository.snapshot()
    first = adapter.get(path(record), params=query(record)).json()

    def deny(request):
        raise ForbiddenError("provider-private denial")

    if revoked == "provider":
        links.result = deny
    elif revoked == "scope":
        identity[0] = replace(STAFF, scopes=frozenset())
    else:
        identity[0] = replace(STAFF, roles=frozenset({"admin"}))
    result = adapter.request(
        "GET", path(record), params=query(record, expected_preview_sha256=first["preview_sha256"]),
        headers={"X-Scopes": "catalog:service_impact:read", "X-Roles": "research_supervisor"},
        json={"scopes": list(STAFF.scopes), "roles": list(STAFF.roles)},
    )
    assert result.status_code == 403 and result.json()["code"] == "forbidden"
    assert "provider-private" not in result.text and str(SERVICE) not in result.text
    assert len(links.calls) == (2 if revoked == "provider" else 1)
    assert_only_denial(service, before, identity[0])
