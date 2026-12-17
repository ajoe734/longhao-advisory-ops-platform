"""UC-21-D HTTP tests using DEV-9's real core, store, validator and synthetic ports."""
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from longhao_platform.app import SyntheticAuthenticator
from longhao_platform.types import PlatformError
from modules.recovery.security_incident import AGGREGATE
from modules.recovery.security_incident_http import create_security_incident_router
from test_ux5_security_incident import Case, catalog  # noqa: F401  (DEV-9 fixture)


class Http:
    def __init__(self, case):
        self.case = case
        self.path = f"/api/v1/operations/security-incidents/{case.uid}"
        self.auth = SyntheticAuthenticator()
        self.auth._principals = {"owner": case.owner, "checker": case.checker}
        app = FastAPI()

        @app.middleware("http")
        async def correlate(request, call_next):
            request.state.correlation_id = str(uuid4())
            response = await call_next(request)
            response.headers["X-Correlation-Id"] = request.state.correlation_id
            return response

        @app.exception_handler(PlatformError)
        async def problem(request, exc):
            return JSONResponse({"title": exc.code, "status": exc.status, "detail": exc.detail},
                                status_code=exc.status, media_type="application/problem+json")

        app.include_router(create_security_incident_router(self.auth, case.core), prefix="/api/v1")
        self.client = TestClient(app)

    @property
    def operation(self):
        return str(self.case.source.facts.notices[0].operation_id)

    def get(self, who="owner", suffix=""):
        return self.client.get(self.path + suffix, headers={"Authorization": who})

    def post(self, who, body, *, version=None, key=None, headers=None):
        if version is None:
            row = self.case.row()
            version = row.version if row else 0
        fields = {"Authorization": who, "If-Match": f'"{version}"',
                  "Idempotency-Key": key or f"incident:{uuid4()}", **(headers or {})}
        return self.client.post(self.path + "/actions", json=body,
                                headers={k: v for k, v in fields.items() if v is not None})

    def reject(self, who, body, status, code, **options):
        row, audits, events = self.case.snapshot()
        reply = self.post(who, body, **options)
        assert reply.status_code == status, reply.text
        assert reply.json()["title"] == code
        after, actual, outbox = self.case.snapshot()
        assert after == row and outbox == events
        if status == 403:
            assert actual[:-1] == audits and actual[-1].outcome == "denied"
        else:
            assert actual == audits
        return reply


@pytest.fixture
def http(catalog):  # noqa: F811
    test = Http(Case(catalog))
    yield test
    assert test.case.source.external_calls == []


def test_authentication_precedes_input_and_all_reads(http):
    before = http.case.snapshot()
    for suffix in ("", "/investigation", f"/notices/{http.operation}"):
        assert http.client.get(http.path + suffix).status_code == 401
    assert http.client.post(http.path + "/actions", content=b"{").status_code == 401
    http.reject("unknown", {"action": "contain"}, 401, "AUTHENTICATION_REQUIRED")
    http.reject("owner", {"action": "contain"}, 400, "UNTRUSTED_TENANT_HEADER",
                headers={"X-Tenant-Id": str(uuid4())})
    assert http.case.snapshot() == before


def test_foreign_tenant_cannot_use_same_case_and_actor(http):
    case = http.case
    case.controls()
    outsider = replace(case.owner, tenant_id=uuid4())
    http.auth._principals["foreign"] = outsider
    http.reject("foreign", {"action": "verify"}, 403, "INCIDENT_ACCESS_DENIED")
    case.grant(outsider, "view", "investigation", "notice", "verify")
    for suffix in ("", "/investigation", f"/notices/{http.operation}"):
        reply = http.get("foreign", suffix)
        assert reply.status_code == 404 and reply.json()["title"] == "INCIDENT_NOT_FOUND"
    http.reject("foreign", {"action": "verify"}, 404, "INCIDENT_NOT_FOUND")
    assert case.store.aggregate(outsider.tenant_id, AGGREGATE, case.uid) is None


def test_investigation_not_disclosed_to_viewer_or_notice_reader(http):
    case = http.case
    case.approve()
    notice = f"/notices/{http.operation}"
    before = case.snapshot()
    general = http.get("checker")
    assert general.status_code == 200
    assert set(general.json()) == {"version", "impact", "contained", "preserved", "approval",
                                  "deadline", "repair", "notification", "complete"}
    denied = http.get("checker", "/investigation")
    assert denied.status_code == http.get("checker", notice).status_code == 403
    case.grant(case.checker, "notice")
    package = http.get("checker", notice)
    facts = case.source.facts
    assert package.json() == {"content_sha256": facts.notices[0].content_sha256}
    assert http.get("checker", "/investigation").status_code == 403
    for secret in (facts.digest, str(facts.investigation_id), str(facts.notices[0].audience_id),
                   facts.groups[0], facts.data_classes[0], str(case.approval.evidence_id)):
        assert secret not in general.text + denied.text + package.text
    assert http.get("owner", "/investigation").json() == case.core.investigation(case.owner, case.uid)
    assert http.get("owner", notice).status_code == 403
    assert case.snapshot() == before and case.source.lookups == []


@pytest.mark.parametrize("header", ["If-Match", "Idempotency-Key"])
def test_missing_precondition(http, header):
    http.reject("owner", {"action": "assess", "digest": http.case.source.facts.digest},
                428, "INCIDENT_PRECONDITION_REQUIRED", headers={header: None})


def test_cannot_self_report_approval_or_replace_the_approver(http):
    case = http.case
    case.controls()
    body = {"action": "approve", "digest": case.source.facts.digest}
    http.reject("checker", {**body, "approved": True}, 422, "INCIDENT_INPUT_INVALID")
    http.reject("checker", body, 409, "INCIDENT_EVIDENCE_INVALID")
    case.grant(case.owner, "approve")
    case.stage("approve", "approved", actor_id=case.owner.actor_id)
    http.reject("owner", body, 403, "INCIDENT_INDEPENDENT_APPROVAL_REQUIRED")
