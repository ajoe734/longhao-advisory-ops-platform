"""S17.3 requests through standard discovery, middleware and M04 adapters."""
from dataclasses import replace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.http import create_app
from test_ux5_filing_composition import CONTENT, _actors, _bootstrap_m04, _open_case
from test_ux5_filing_http import PATH, review, schemas as schemas, submission


@pytest.fixture
def entry():
    composed = _bootstrap_m04()
    case, evidence, _ = _open_case(composed, _actors(composed.tenant_id))
    composed.url = "/api/v1" + PATH.format(aml_case_id=case)
    composed.draft = {"action": "draft", "content": CONTENT, "restricted_evidence_ids": [evidence]}
    with TestClient(create_app(composed.runtime)) as client:
        composed.client = client
        yield composed


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_native_filing_entry(entry, method):
    headers = {"Authorization": "Bearer synthetic-aml-officer"}
    if method == "GET":
        response = entry.client.get(entry.url, headers=headers)
    else:
        headers.update({"If-Match": '"1"', "Idempotency-Key": "native-draft"})
        response = entry.client.post(entry.url, headers=headers, json=entry.draft)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert entry.repository.snapshot().audit_events[-1].correlation_id == response.headers["x-correlation-id"]
