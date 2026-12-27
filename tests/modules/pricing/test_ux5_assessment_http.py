"""Real runtime and router in process. Synthetic issuer, fake assessment authority and source."""
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime
from decimal import MAX_EMAX, MIN_ETINY, Decimal
import json
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import PlatformError
from modules.pricing.assessment import Cost
from modules.pricing.assessment_http import create_assessment_router
from modules.pricing.assessment_service import AssessmentService
from modules.pricing.http import create_quote_router
from qa.test_ux_v4_subscriptions import platform as subscription_platform
from test_ux5_assessment_authority import (
    CASE, EVIDENCE, GRANT, PROPOSAL, REF, SALES, SNAPSHOT, FakeAuthority, FakeSource,
    authority as authority, service as reader, source as source,
)
from test_ux5_quote_commands import OPS, draft as draft, path as path, service as service, sources as sources
from test_ux5_quote_http import snapshot as quote_records
from test_ux5_value_assessment import compare


URL = f"/api/v1/pricing/opportunities/{CASE}/assessment"
HEADERS = {"Authorization": "synthetic-owner", "If-Match": '"read-7"'}


@pytest.fixture
def issuer():
    auth = SyntheticAuthenticator()
    auth._principals = {HEADERS["Authorization"]: SALES, "synthetic-ops": OPS}
    return auth


def isolated_app(issuer, reader):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=issuer,
                                        discover_modules=False)
    runtime.include_router(create_assessment_router(runtime.authenticator, reader))
    return create_app(runtime)


@pytest.fixture
def client(issuer, reader):
    with TestClient(isolated_app(issuer, reader)) as client:
        yield client


def get(client, *, headers=HEADERS):
    response = client.get(URL, headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["etag"] == headers["If-Match"]
    return response.json()


def reject(client, status, code, *, headers=HEADERS, url=URL, **kwargs):
    response = client.request("GET", url, headers=headers, **kwargs)
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"] == "application/problem+json"
    problem = response.json()
    assert problem["code"] == code
    assert problem["correlation_id"] == response.headers["x-correlation-id"]
    assert "etag" not in response.headers
    for secret in ("private-source", "result", "internal_simulation", "draft-v3", "fixed_fee", "scope-a",
                   "source-6", "synthetic-proposal", str(REF.customer_id), str(REF.tenant_id)):
        assert secret not in response.text
    return problem


def test_whole_assessment_view_shape_and_one_source_read(client, source):
    weighted = Cost("prior", "already_weighted", Decimal("0.000000"))
    proposal = replace(PROPOSAL, costs=(*PROPOSAL.costs, weighted))
    source.snapshot = replace(SNAPSHOT, proposal=proposal)
    expected = json.loads(json.dumps(asdict(compare(proposal)), default=lambda v:
        format(v, "f") if isinstance(v, Decimal) else v.isoformat()))
    reply = get(client)
    assert datetime.fromisoformat(reply["result"]["evidence"]["as_of"]) == EVIDENCE.as_of
    expected["evidence"]["as_of"] = "2026-12-01T00:00:00Z"
    assert reply == {
        "kind": "authorized", "case_id": str(CASE), "revision": GRANT.revision,
        "identity_scope": GRANT.identity_scope, "source_version": REF.source_version, "result": expected,
    }
    assert source.calls == [REF]


def test_last_decimal_digit_and_explicit_gaps_are_distinct_from_absent_source(client, source):
    low = replace(PROPOSAL, fixed_fee=Decimal("200.000001"), retention_probability=Decimal("0.5"))
    q = "0.5" + "0" * 118 + "1"
    high = replace(low, retention_probability=Decimal(q))
    source.snapshot = replace(SNAPSHOT, original=high, proposal=low)
    result = get(client)["result"]
    assert result["original"]["scenario"]["retention_probability"] == q
    assert result["delta"] == "-0." + "0" * 125 + "1"
    missing = replace(PROPOSAL, fixed_fee=None, retention_probability=None, allocation_basis=None,
                      costs=(Cost("outreach", "contact", None),))
    source.snapshot = replace(SNAPSHOT, proposal=missing, evidence=replace(EVIDENCE, source="model"))
    result = get(client)["result"]
    assert result["evidence"] == {"source": "model", "purpose": "commercial_assessment",
                                  "as_of": "2026-12-01T00:00:00Z"}
    assert result["original"]["expected_contribution"] == "670.0"
    assert result["proposal"]["expected_contribution"] is result["delta"] is None
    assert result["proposal"]["scenario"]["costs"][0]["amount"] is None
    assert result["proposal"]["missing_inputs"] == list(compare(missing).proposal.missing_inputs)
    source.snapshot = None
    assert get(client) == {"kind": "unknown"}


def test_exact_wire_zeros_and_unrenderable_probability(client, source):
    for q in (Decimal(f"0E{MIN_ETINY}"), Decimal(f"-0E+{MAX_EMAX}")):
        proposal = replace(PROPOSAL, retention_probability=q, fixed_fee=Decimal("-0.000000"))
        source.snapshot = replace(SNAPSHOT, proposal=proposal)
        scenario = get(client)["result"]["proposal"]["scenario"]
        assert scenario["fixed_fee"] == "0.000000"
        assert scenario["retention_probability"] == "0"
    proposal = replace(PROPOSAL, fixed_fee=None, retention_probability=Decimal("1E-2000000"))
    source.snapshot = replace(SNAPSHOT, proposal=proposal)
    reject(client, 503, "INVALID_ASSESSMENT_SOURCE")


def test_verified_identity_and_closed_inputs_precede_source_lookup(client, source, authority):
    reject(client, 401, "AUTHENTICATION_REQUIRED", headers={}, content=b"{")
    reject(client, 401, "AUTHENTICATION_REQUIRED", headers=[*HEADERS.items(), ("authorization", "other")])
    reject(client, 400, "UNTRUSTED_TENANT_HEADER", headers={**HEADERS, "X-Tenant-Id": str(uuid4())})
    reject(client, 403, "ASSESSMENT_ACCESS_DENIED", headers={
        **HEADERS, "Authorization": "synthetic-ops", "X-Actor-Id": str(SALES.actor_id),
        "X-Role": "sales", "X-Allowed": "true",
    })
    reject(client, 422, "INVALID_ASSESSMENT_REFERENCE", url=URL.replace(str(CASE), "not-an-id"))
    reject(client, 422, "INVALID_ASSESSMENT_REFERENCE", url=URL + "?allowed=true&tenant_id=mine")
    reject(client, 422, "INVALID_ASSESSMENT_REFERENCE", json={"allowed": True, "snapshot": {}})
    reject(client, 428, "ASSESSMENT_REVISION_REQUIRED", headers={"Authorization": HEADERS["Authorization"]})
    reject(client, 422, "INVALID_ASSESSMENT_REVISION", headers=[*HEADERS.items(), ("if-match", '"read-7"')])
    for tag in ("*", 'W/"read-7"', '""', '"a","b"', "read-7"):
        reject(client, 422, "INVALID_ASSESSMENT_REVISION", headers={**HEADERS, "If-Match": tag})
    assert client.post(URL, headers=HEADERS, json={"allowed": True}).status_code == 405
    assert authority.calls == source.calls == []


def test_unconfigured_host_never_substitutes_a_fake(issuer):
    for reader in (None, AssessmentService(None, FakeSource()), AssessmentService(FakeAuthority(), None)):
        with TestClient(isolated_app(issuer, reader)) as client:
            reject(client, 401, "AUTHENTICATION_REQUIRED", headers={})
            reject(client, 503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")


@pytest.mark.parametrize("missing", [True, False])
def test_unavailable_authenticator_returns_a_problem(issuer, reader, source, missing):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=issuer,
                                        discover_modules=False)
    runtime.include_router(create_assessment_router(None if missing else runtime.authenticator, reader))
    with (patch.object(issuer, "authenticate", side_effect=RuntimeError("private-source")),
          TestClient(create_app(runtime), raise_server_exceptions=False) as client):
        reject(client, 503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")
    assert not source.calls


def test_wrong_case_tenant_actor_or_revoked_grant_hides_assessment(client, issuer, authority, source):
    assert get(client)["kind"] == "authorized"
    reject(client, 404, "ASSESSMENT_NOT_FOUND", url=URL.replace(str(CASE), str(uuid4())))
    for actor in (replace(SALES, tenant_id=uuid4()), replace(SALES, actor_id=uuid4()),
                  replace(SALES, subject="different-subject")):
        issuer._principals[HEADERS["Authorization"]] = actor
        reject(client, 404, "ASSESSMENT_NOT_FOUND")
    issuer._principals[HEADERS["Authorization"]] = SALES
    authority.grant = None
    reject(client, 404, "ASSESSMENT_NOT_FOUND", headers={**HEADERS, "X-Allowed": "true"})
    assert source.calls == [REF]


def test_inflight_revocation_by_authority_or_issuer(client, issuer, authority, source):
    source.on_load = lambda: setattr(authority, "grant", None)
    reject(client, 404, "ASSESSMENT_NOT_FOUND")
    authority.grant = GRANT
    source.on_load = lambda: issuer._principals.update({HEADERS["Authorization"]: replace(SALES, enabled=False)})
    reject(client, 403, "ASSESSMENT_ACCESS_DENIED")
    assert source.calls == [REF, REF]
    reject(client, 403, "ASSESSMENT_ACCESS_DENIED")
    assert source.calls == [REF, REF]


def test_version_drift_and_limited_purpose_never_expose_previous_reply(client, source, authority):
    assert get(client)["kind"] == "authorized"
    reject(client, 412, "STALE_ASSESSMENT", headers={**HEADERS, "If-Match": '"read-6"'})
    assert source.calls == [REF]
    source.snapshot = replace(SNAPSHOT, ref=replace(REF, source_version="old"))
    reject(client, 412, "STALE_ASSESSMENT")
    source.snapshot = replace(SNAPSHOT, ref=replace(REF, tenant_id=uuid4()))
    reject(client, 404, "ASSESSMENT_NOT_FOUND")
    source.snapshot = replace(SNAPSHOT, evidence=replace(EVIDENCE, purpose="other"))
    reject(client, 404, "ASSESSMENT_NOT_FOUND")
    source.snapshot = SNAPSHOT
    source.on_load = lambda: setattr(authority, "grant", replace(GRANT, revision="read-8"))
    reject(client, 412, "STALE_ASSESSMENT")
    assert get(client, headers={**HEADERS, "If-Match": '"read-8"'})["revision"] == "read-8"


def test_failures_are_sanitized_without_fallback_and_recovery_rereads(client, source, authority):
    assert get(client)["kind"] == "authorized"
    with patch.object(authority, "current", side_effect=RuntimeError("private-source")):
        assert reject(client, 503, "ASSESSMENT_UNAVAILABLE")["retryable"]
    assert source.calls == [REF]
    with patch.object(source, "load", side_effect=PlatformError(500, "PRIVATE", "private-source")):
        assert reject(client, 503, "ASSESSMENT_UNAVAILABLE")["retryable"]
    with patch.object(source, "load", side_effect=PermissionError("private-source")):
        reject(client, 404, "ASSESSMENT_NOT_FOUND")
    source.snapshot = replace(SNAPSHOT, policy_version="")
    reject(client, 503, "INVALID_ASSESSMENT_SOURCE")
    source.snapshot = SNAPSHOT
    assert get(client)["kind"] == "authorized"
    assert source.calls == [REF, REF, REF]


def test_reads_leave_quote_contract_payment_and_commands_unchanged(
    subscription_platform, path, service, draft, authority, source, reader,
):
    demo, _, _, active = subscription_platform
    world, client = demo.world, demo.client
    runtime = client.app.state.runtime
    assert client.get(URL).status_code == 404
    client.app.include_router(create_quote_router(runtime.authenticator, service), prefix="/api/v1")
    client.app.include_router(create_assessment_router(runtime.authenticator, reader), prefix="/api/v1")
    persona = PERSONAS_BY_KEY["sales"]
    actor = persona.principal()
    ref = replace(REF, tenant_id=actor.tenant_id, customer_id=UUID(active["customer_id"]))
    authority.grant = replace(GRANT, principal=actor, ref=ref, owner_actor_id=actor.actor_id)
    source.snapshot = replace(SNAPSHOT, ref=ref)
    headers = {**HEADERS, "Authorization": persona.authorization}
    subscriptions = world.service("M02", "subscriptions")

    def records():
        return (quote_records(path),
                tuple(world.modules[m].repository.snapshot() for m in ("M01", "M02", "M10", "M12", "M14")),
                deepcopy((subscriptions.requests, subscriptions.records, world.events, world.failures)),
                runtime.store.audits(), runtime.store.outbox())

    before = records()
    assert before[0][0] and before[1][1].contracts[(world.tenant_id, active["contract_id"])].status == "effective"
    with (patch.object(runtime.commands, "execute", wraps=runtime.commands.execute) as command,
          patch.object(service, "execute", wraps=service.execute) as quote):
        assert get(client, headers=headers)["kind"] == "authorized"
        assert records() == before
        source.snapshot = None
        assert get(client, headers=headers) == {"kind": "unknown"}
        authority.grant = None
        reject(client, 404, "ASSESSMENT_NOT_FOUND", headers=headers)
        assert records() == before
        command.assert_not_called()
        quote.assert_not_called()


def test_restricted_policy_rechecks_issuer_and_hides_from_non_owner(client, issuer, authority, source):
    from datetime import UTC, datetime
    from modules.pricing.assessment_service import DisclosurePolicy

    policy = DisclosurePolicy(version=1, approved=True, effective_from=datetime(2020, 1, 1, tzinfo=UTC),
                              valid_until=datetime(2100, 1, 1, tzinfo=UTC))
    source.snapshot = replace(SNAPSHOT, evidence=replace(EVIDENCE, purpose="other"))
    authority.grant = replace(GRANT, disclosure_policy=policy)
    source.on_load = lambda: issuer._principals.update({HEADERS["Authorization"]: replace(SALES, enabled=False)})
    reject(client, 403, "ASSESSMENT_ACCESS_DENIED")
    supervisor = replace(SALES, actor_id=uuid4(), roles=frozenset({"sales_supervisor"}))
    issuer._principals[HEADERS["Authorization"]] = supervisor
    authority.grant = replace(authority.grant, principal=supervisor)
    source.on_load = None
    reject(client, 404, "ASSESSMENT_NOT_FOUND", headers={**HEADERS, "If-Match": '"read-6"'})
    source.on_load = lambda: setattr(authority, "grant", replace(authority.grant, revision="read-8"))
    reject(client, 404, "ASSESSMENT_NOT_FOUND")
