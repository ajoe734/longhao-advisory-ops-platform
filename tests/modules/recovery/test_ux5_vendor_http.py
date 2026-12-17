"""UC-21-F via TestClient, with the DEV-8 core, synthetic ports and test catalog."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from modules.recovery.vendor_http import create_vendor_router
from test_ux5_vendor_governance import Case, catalog  # noqa: F401


class Http:
    def __init__(self, case):
        self.case = case
        self.path = f"/api/v1/operations/vendor-engagements/{case.uid}"
        self.auth = SyntheticAuthenticator()
        self.auth._principals = {"owner": case.owner, "checker": case.checker}
        runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=self.auth,
                                            discover_modules=False)
        app = create_app(runtime)
        app.include_router(create_vendor_router(runtime.authenticator, case.core), prefix="/api/v1")
        self.client = TestClient(app)


@pytest.fixture
def http(catalog):  # noqa: F811
    api = Http(Case(catalog))
    with api.client:
        yield api
    assert not api.case.provider.external_actions


@pytest.mark.parametrize("operation", ["view", "eligible", "submit"])
def test_vendor_entry_points(http, operation):
    headers = {"Authorization": "owner"}
    if operation == "view":
        reply = http.client.get(http.path, headers=headers)
        assert reply.status_code == 200, reply.text
        assert reply.json()["status"] == "new" and reply.headers["etag"] == '"0"'
    elif operation == "eligible":
        reply = http.client.get(http.path + "/eligible", headers=headers, params={"revision": 1, "digest": "a" * 64})
        assert reply.status_code == 200, reply.text
        assert reply.json() == {"eligible": False}
    else:
        reply = http.client.post(http.path + "/actions", headers={
            **headers, "If-Match": '"0"', "Idempotency-Key": str(uuid4()),
        }, json={"action": "submit", "scope_digest": http.case.provider.source.digest})
        assert reply.status_code == 200, reply.text
        assert reply.json()["status"] == "review" and reply.headers["etag"] == '"1"'
    assert reply.headers["cache-control"] == "no-store"
