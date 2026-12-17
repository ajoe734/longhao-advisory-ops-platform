"""S17.3 via an isolated M04 router. No registration in the shared App."""
from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import SyntheticAuthenticator
from longhao_platform.types import Principal
from modules.aml_cft import http
from modules.aml_cft.plugin import _context_resolver

from conftest import AUDITOR, OFFICER, OTHER_TENANT, SALES_ACTOR, SUPERVISOR, TENANT
from test_ux5_filing_lifecycle import DRAFT, case_id as case_id, flow as flow


PATH = "/aml/cases/{aml_case_id}/filing"
PROPOSED = (("POST", PATH, "command_aml_filing"), ("GET", PATH, "get_aml_filing"))


@pytest.fixture
def filing(flow, monkeypatch):
    auth = SyntheticAuthenticator()
    officer = Principal(UUID(OFFICER), UUID(TENANT), "maker", frozenset({"aml_officer"}))
    auth._principals = {
        "maker": officer,
        "reviewer": replace(officer, actor_id=UUID(SUPERVISOR), subject="reviewer", roles=frozenset({"aml_supervisor"})),
        "sales": replace(officer, actor_id=UUID(SALES_ACTOR), subject="sales", roles=frozenset({"sales"})),
        "audit": replace(officer, actor_id=UUID(AUDITOR), subject="audit", roles=frozenset({"internal_auditor"})),
        "other": replace(officer, tenant_id=UUID(OTHER_TENANT)),
    }
    resolve = _context_resolver(SimpleNamespace(authenticator=auth))
    app = FastAPI()
    # Only this router sees the proposed operation IDs, only during construction.
    with monkeypatch.context() as patch:
        patch.setattr(http, "ROUTES", PROPOSED)
        router = http.create_fastapi_router(flow.service, resolve)
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, url="/api/v1" + PATH.format(aml_case_id=flow.case),
                              identities=auth._principals, flow=flow)


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_filing_dispatch(filing, method):
    headers = {"Authorization": "maker"}
    if method == "POST":
        headers.update({"If-Match": '"1"', "Idempotency-Key": "draft-01"})
        response = filing.client.post(filing.url, headers=headers, json=DRAFT)
    else:
        response = filing.client.get(filing.url, headers=headers)
    assert response.status_code == 200, response.json()["code"]
    if method == "POST":
        assert response.json()["state"] == "draft"
        assert response.headers["etag"] == '"2"'
        assert response.headers["idempotency-replayed"] == "false"
        filing.flow.check(["draft"], 1, 0)
    else:
        assert response.json() == {"version": 1, "revisions": []}
        assert response.headers["etag"] == '"1"'
        assert "idempotency-replayed" not in response.headers
        filing.flow.check([], 0, 0, reads=1)
