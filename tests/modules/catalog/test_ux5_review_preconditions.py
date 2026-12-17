"""Review preconditions through M05's registered routes and signed synthetic intake."""

from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.catalog import CatalogRepository
from qa.test_ux_v4_catalog import catalog_snapshot, client as client, ingest


PRODUCT = PERSONAS_BY_KEY["product-operator"]
KEY = "catalog-review-product"
BODY = {
    "action": "product_verified",
    "reason_code": "source_checked",
    "evidence_ref": "synthetic://catalog/product",
}


@pytest.fixture(autouse=True)
def repository(monkeypatch):
    # Keep a handle to the real local store constructed at M05 registration.
    store = CatalogRepository()
    monkeypatch.setattr("modules.catalog.CatalogRepository", lambda: store)
    return store


@pytest.fixture
def path(client):
    response = ingest(client, catalog_snapshot(str(uuid4()), source_version=1), uuid4().hex)
    assert response.status_code == 202
    assert response.json()["listing_state"] == "pending_product"
    return f"/api/v1/catalog/portfolios/{response.json()['id']}"


def review(client, path, *values, actor=PRODUCT, key=KEY, body=BODY):
    headers = [("Authorization", actor.authorization), ("Idempotency-Key", key)]
    headers.extend(("If-Match", value) for value in values)
    return client.post(f"{path}/reviews", headers=headers, json=body)


def read(client, path):
    response = client.get(path, headers={"Authorization": PRODUCT.authorization})
    assert response.status_code == 200
    record = response.json()
    assert response.headers["ETag"] == f'"{record["version"]}"'
    return record


@pytest.mark.parametrize("values", [
    pytest.param(('"01"',), id="leading-zero"),
    pytest.param(('"1"', '"1"'), id="repeated-same"),
    pytest.param(('"1"', '"2"'), id="repeated-different"),
])
def test_invalid_if_match(client, path, repository, values):
    original = read(client, path)
    before = repository.snapshot()
    assert original["version"] == 1 and original["reviews"] == []
    result = review(client, path, *values)
    assert result.status_code == 422
    assert result.json()["code"] == "validation_failed"
    assert result.json()["field_errors"][0]["field"] == "If-Match"
    assert read(client, path) == original
    assert repository.snapshot() == before
