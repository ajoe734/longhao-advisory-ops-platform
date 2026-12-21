from dataclasses import replace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from conftest import (
    CREDENTIAL_ID, OTHER_TENANT, SIGNER, TENANT, signature_request_body, take_to_ready_to_sign,
)
from modules.report_signature.domain import DependencyUnavailableError, NotFoundError
from modules.report_signature.http import create_fastapi_router
from modules.report_signature.ports import SigningEligibilityPort


@pytest.fixture
def preview(m07, analyst, reviewer_pro, reviewer_compliance, signer):
    version = take_to_ready_to_sign(m07, analyst, reviewer_pro, reviewer_compliance, key_prefix="preview")["version"]
    service = m07["service"]
    service.eligibility = Mock(spec=SigningEligibilityPort)
    service.eligibility.signing_denial.return_value = None
    actors = {"signer": signer, "other": replace(signer, actor_id=analyst.actor_id),
              "tenant": replace(signer, tenant_id=OTHER_TENANT), "analyst": analyst,
              "service": replace(signer, principal_type="service")}

    def resolve(request):
        actor = actors.get(request.headers.get("authorization"))
        if not actor:
            raise HTTPException(401)
        return actor

    app = FastAPI()
    app.include_router(create_fastapi_router(service, resolve), prefix="/api/v1")
    root = f"/api/v1/report-versions/{version['id']}"
    with TestClient(app) as client:
        def post(actor="signer", tag='"4"', *, sign=False, **extra):
            headers = {"Authorization": actor}
            if tag:
                headers["If-Match"] = tag
            if sign:
                headers["Idempotency-Key"] = "after-preview"
                return client.post(root + "/signature", headers=headers,
                                   json=signature_request_body(version, version["required_review_ids"]))
            return client.post(root + "/signing-preview", headers=headers,
                               json={"credential_id": CREDENTIAL_ID, **extra})
        yield post, version, service


def test_preview_exact_evidence_without_writes(preview):
    post, version, service = preview
    before = service.repository.snapshot()
    response = post()
    assert response.status_code == 200
    assert response.headers["etag"] == '"4"' and response.headers["cache-control"] == "no-store"
    assert "idempotency-replayed" not in response.headers
    assert response.json() == {
        "qualification": "valid", "actor_id": SIGNER, "credential_id": CREDENTIAL_ID,
        "report_version_id": version["id"],
        **{key: version[key] for key in ("tenant_id", "report_id", "version_number", "version",
                                        "report_content_sha256", "bundle_manifest_sha256",
                                        "recommendation_version_ids", "required_review_ids")},
        "channels": [{k: row[k] for k in ("channel", "body_sha256", "recommendation_version_ids")}
                     for row in version["channel_texts"]],
        "audience_policy_sha256": version["audience_policy"]["audience_policy_sha256"],
    }
    assert service.eligibility.signing_denial.call_args.args[:7] == (
        TENANT, SIGNER, version["id"], ("TWSE:2330",), CREDENTIAL_ID, "analyst_report", "research_confidential")
    assert service.repository.snapshot() == before
    assert not service.signature_provider._sessions
