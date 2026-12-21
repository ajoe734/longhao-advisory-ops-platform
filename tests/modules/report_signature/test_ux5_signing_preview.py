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
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from qa.test_ux_v4_people import SIGNER as PERSONA, frozen_report, people, propose, signing_ready
from tests.modules.people.test_ux5_effective_authority import no_business_change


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


def test_authentication_scope_and_preconditions(preview):
    post, _, service = preview
    service.qualifications.verify = Mock(wraps=service.qualifications.verify)
    assert post("anonymous").status_code == 401
    assert post("service").status_code == 401
    assert post("analyst").status_code == 403
    assert post("tenant").status_code == 404
    assert post(tenant_id=TENANT, actor_id=SIGNER).status_code == 422
    assert post(credential_id="nonempty").status_code == 422
    assert post(tag=None).status_code == 428
    assert post(tag='W/"4"').status_code == 422
    assert post(tag='"3"').status_code == 412
    service.report_access = Mock(side_effect=NotFoundError("hidden"))
    assert post().status_code == 404
    assert service.report_access.call_args.args[1] == "request_analyst_signature"
    service.qualifications.verify.assert_not_called()
    service.eligibility.signing_denial.assert_not_called()


@pytest.mark.parametrize("case, expected", [
    ("expired", "invalid"), ("other", "invalid"), ("wrong_subject", "invalid"),
    ("conflict", "invalid"), ("missing_policy", "unknown"), ("registry_failure", "unknown"),
    ("policy_failure", "unknown"), ("malformed", "unknown"),
])
def test_live_authorities(preview, case, expected):
    post, _, service = preview
    registry = service.qualifications
    credential = registry.verify(TENANT, SIGNER, CREDENTIAL_ID)
    if case == "expired":
        registry.register(TENANT, SIGNER, CREDENTIAL_ID, replace(credential, expires_at=credential.expires_at.replace(year=2000)))
    if case == "wrong_subject":
        registry.verify = Mock(return_value=replace(credential, signer_id=OTHER_TENANT))
    if case == "missing_policy":
        service.eligibility = None
    if case == "conflict":
        service.eligibility.signing_denial.return_value = "PEOPLE_INSTRUMENT_CONFLICT"
    if case == "registry_failure":
        registry.verify = Mock(side_effect=DependencyUnavailableError("private error"))
    if case == "policy_failure":
        service.eligibility.signing_denial.side_effect = TimeoutError("private error")
    if case == "malformed":
        registry.verify = Mock(return_value=None)
    before = service.repository.snapshot()
    response = post("other" if case == "other" else "signer")
    assert response.status_code == 200 and response.json()["qualification"] == expected
    assert "private error" not in response.text and "subject:" not in response.text
    assert service.repository.snapshot() == before and not service.signature_provider._sessions


@pytest.mark.parametrize("change", ["version", "superseded", "access"])
def test_change_during_lookup(preview, change):
    post, version, service = preview
    verify = service.qualifications.verify

    def lookup(*args):
        state = service.repository.snapshot()
        row = state.versions[TENANT, version["id"]]
        if change == "version":
            row.version += 1
        elif change == "superseded":
            state.superseded_candidates.add((TENANT, row.source_candidate_id))
        else:
            service.report_access = Mock(side_effect=NotFoundError("revoked"))
        service.repository.replace_for_test(state)
        return verify(*args)

    service.qualifications.verify = lookup
    response = post()
    assert response.status_code == {"version": 412, "superseded": 409, "access": 404}[change]
    assert "qualification" not in response.json() and not service.signature_provider._sessions


def test_command_rechecks_after_valid_preview(preview):
    post, _, service = preview
    assert post().json()["qualification"] == "valid"
    assert post(tag='"3"', sign=True).status_code == 412
    service.eligibility.signing_denial.return_value = "PEOPLE_INSTRUMENT_CONFLICT"
    assert post(sign=True).status_code == 403
    service.eligibility.signing_denial.return_value = None
    service.qualifications._credentials.clear()
    assert post(sign=True).status_code == 403
    assert not service.signature_provider._sessions
    assert not service.repository.snapshot().signature_requests


def test_platform_auth_and_live_people_conflict(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    url = f"/api/v1/report-versions/{version}/signing-preview"
    body = {"credential_id": content["credential_id"]}
    headers = {"Authorization": PERSONAS_BY_KEY[PERSONA].authorization, "If-Match": etag}
    with no_business_change(runtime, seed, version):
        assert seed.client.post(url, json=body).status_code == 401
        other = dict(headers, Authorization="Bearer synthetic-other-analyst-signer")
        assert seed.client.post(url, headers=other, json=body).status_code in (403, 404)
        response = seed.client.post(url, headers=headers, json=body)
        assert response.status_code == 200, response.text
        assert response.headers["etag"] == etag
        assert response.json()["actor_id"] == seed.actor(PERSONA)
        assert response.json()["qualification"] == "valid"
    propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=PERSONA)
    with no_business_change(runtime, seed, version):
        assert seed.client.post(url, headers=headers, json=body).json()["qualification"] == "invalid"
