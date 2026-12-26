"""S03.2 contract impact through the assembled application. Owner sources are synthetic and nothing is written."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS, PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.types import Principal
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION
from modules.kyc_suitability import plugin
from modules.kyc_suitability.domain import ActorContext, DependencyUnavailableError, ForbiddenError
from modules.kyc_suitability.postgres_repository import PostgresRepository
from modules.matching.domain import Inputs
from modules.matching.synthetic import SyntheticContractLinks
from qa.test_ux_v4_matching import CompanyAuthorityFixture, OTHER_TENANT, REVIEWER, TwoTenantAuthenticator, auth
from tests.modules.matching import test_ux5_contract_impact as projection
from tests.modules.matching.test_ux5_contract_impact import (
    CONTRACT_A, CONTRACT_B, CUSTOMER, LISTS, NOW, TENANT, UPGRADE, assert_unknown, database, ids, upgrade,
)
from tests.modules.matching.test_ux5_postgres_recovery import FixturePorts, _revisions

HOME = str(SYNTHETIC_TENANT_ID)
MATCHING = f"/api/v1/customers/{CUSTOMER}/portfolio-matching"
IMPACT = MATCHING + "/contract-impact"
VERSIONS = {"previous_version": "1", "current_version": "2"}


class Sources(projection.Sources):
    def __init__(self, tenant):
        super().__init__()
        self.tenant = tenant

    def read(self, tenant_id, customer_id):
        return super().read(tenant_id, customer_id) if tenant_id == self.tenant else Inputs(False, None, None, None)


class Links(projection.Links):
    def __init__(self, tenant):
        super().__init__()
        self.contracts = tuple(replace(row, tenant_id=tenant) for row in self.contracts)
        self.upgrades = (replace(upgrade("model-b"), tenant_id=tenant),)


def evaluate(client, version, headers):
    response = client.post(MATCHING + "/evaluations", json={"action": "evaluate"},
                           headers=headers | {"If-Match": f'"{version}"', "Idempotency-Key": f"evaluate-{version}"})
    assert response.status_code == 200, response.text
    return response.json()


def two_evaluations(client, sources, headers=()):
    """The corrected profile keeps model-a and loses model-b."""
    first = evaluate(client, 1, dict(headers))
    sources.correct(allowed_risks=frozenset({"low"}))
    second = evaluate(client, first["version"], dict(headers))
    assert [first["evaluation_version"], second["evaluation_version"]] == [1, 2]


@pytest.fixture(scope="module")
def assembled():
    authority = CompanyAuthorityFixture()
    authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
    runtime = PlatformRuntime.bootstrap(authenticator=TwoTenantAuthenticator(), company_approvals=authority)
    matching = runtime.m03_matching
    assert type(matching.contract_links) is SyntheticContractLinks  # Each case below replaces it.
    matching.sources, matching.clock = Sources(HOME), lambda: NOW
    with TestClient(create_app(runtime)) as client:
        assert client.get("/health/ready").json()["loaded_modules"] == 14
        two_evaluations(client, matching.sources, auth(REVIEWER))
        yield SimpleNamespace(client=client, runtime=runtime, matching=matching, authority=authority)


@pytest.fixture
def app(assembled):
    """Every request below, answered or refused, must leave all stored state as it was."""
    def stored():
        store = assembled.runtime.store
        return assembled.matching.repository.snapshot(), deepcopy(
            [store._aggregates, store._receipts, store._audits, store._outbox, store._inbox])

    approval = assembled.authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
    links = assembled.matching.contract_links = Links(HOME)
    before = stored()
    assert len(before[0].matching_workspaces[HOME, CUSTOMER].runs) == 2 and before[0].audit_events and before[0].outbox
    yield SimpleNamespace(**vars(assembled), links=links, approval=approval)
    assert stored() == before


def get(app, headers=None, path=IMPACT, params=VERSIONS):
    return app.client.get(path, params=params, headers=auth(REVIEWER) if headers is None else headers)


def refused(response, status, code):
    assert (response.status_code, response.json()["code"]) == (status, code), response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert not any(str(ref) in response.text for ref in (CONTRACT_A, CONTRACT_B, UPGRADE))
    return {name: value for name, value in response.json().items() if name != "correlation_id"}


def test_reviewer_reads_the_projection_and_only_the_unsupported_contract_is_affected(app):
    response = get(app)
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["status"], data["customer_id"]) == ("known", CUSTOMER)
    assert ids(data, "affected_contracts") == [str(CONTRACT_B)]
    assert ids(data, "unaffected_contracts") == [str(CONTRACT_A)]
    assert ids(data, "upgrade_requests") == [str(UPGRADE)]
    assert response.headers["cache-control"] == "no-store" and "etag" not in response.headers

    # The provider authorizes the signed-in reviewer for the suitability purpose, never a caller's claim.
    request, = app.links.calls
    reviewer = PERSONAS_BY_KEY[REVIEWER].principal()
    assert request.context == ActorContext(HOME, str(reviewer.actor_id), reviewer.roles, purpose="suitability_review")
    assert data == app.matching.contract_impact(request.context, CUSTOMER, previous_version=1, current_version=2)


def test_route_returns_the_service_result_unchanged(app, monkeypatch):
    calls = []
    result = {"status": "unknown", "marker": [None, 0, "結論"]}

    def contract_impact(context, customer_id, **versions):
        calls.append((customer_id, versions))
        return result

    monkeypatch.setattr(app.matching, "contract_impact", contract_impact)
    assert get(app, path=IMPACT.replace(CUSTOMER, CUSTOMER.upper())).json() == result
    assert calls == [(CUSTOMER, {"previous_version": 1, "current_version": 2})]


def raising(error):
    def read(request):
        raise error("synthetic detail")
    return read


@pytest.mark.parametrize("fault, reason", [
    (None, "unavailable"),
    (lambda links: lambda request: None, "unavailable"),
    (lambda links: raising(TimeoutError), "unavailable"),
    (lambda links: raising(ConnectionError), "unavailable"),
    (lambda links: raising(DependencyUnavailableError), "unavailable"),
    (lambda links: lambda request: replace(links.snapshot(request), complete=False), "incomplete"),
    (lambda links: lambda request: replace(links.snapshot(request), valid_until=NOW), "expired"),
    (lambda links: lambda request: replace(links.snapshot(request), observed_at=NOW + timedelta(seconds=1)), "unverified"),
    (lambda links: lambda request: replace(links.snapshot(request), contracts=(
        links.contracts[0], replace(links.contracts[1], tenant_id=str(OTHER_TENANT)))), "unverified"),
])
def test_unproven_source_is_unknown_and_never_reads_as_no_impact(app, fault, reason):
    if fault is None:
        app.matching.contract_links = None  # A configured host may leave it out.
    else:
        app.links.result = fault(app.links)
    response = get(app)
    assert response.status_code == 200
    data = response.json()
    assert_unknown(data, reason)
    assert "synthetic detail" not in response.text
    # The evaluation comparison does not depend on the contract source.
    assert [row["portfolio_ref"] for row in data["portfolios"] if row["changed"]] == ["model-b"]


def test_proven_empty_source_is_the_only_zero(app):
    app.links.contracts = app.links.upgrades = ()
    data = get(app).json()
    assert data["status"] == "known" and all(data[name] == {"items": [], "count": 0} for name in LISTS)


@pytest.mark.parametrize("persona", [row.key for row in PERSONAS if "suitability_reviewer" not in row.roles])
def test_members_and_other_roles_learn_nothing(app, persona):
    existing = refused(get(app, auth(persona)), 403, "matching_staff_required")
    absent = get(app, auth(persona), IMPACT.replace(CUSTOMER, str(uuid4())))
    malformed = get(app, auth(persona), IMPACT.replace(CUSTOMER, "not-a-uuid"), {"extra": "1"})
    assert refused(absent, 403, "matching_staff_required") == existing
    assert refused(malformed, 403, "matching_staff_required") == existing
    assert not app.links.calls


def test_missing_or_disabled_identity_is_refused(app):
    assert get(app, {}).status_code == 401
    refused(get(app, auth(REVIEWER, "qa-disabled ")), 403, "PRINCIPAL_NOT_ALLOWED")
    assert not app.links.calls


def test_other_tenant_cannot_tell_an_existing_customer_from_an_absent_one(app):
    other, absent = auth(REVIEWER, "qa-other-tenant "), IMPACT.replace(CUSTOMER, str(uuid4()))
    # First without approval, then approved for the other tenant itself.
    for tenant, status, code in ((SYNTHETIC_TENANT_ID, 403, "COMPANY_CAPABILITY_NOT_APPROVED"),
                                 (OTHER_TENANT, 404, "matching_subject_not_found")):
        app.authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = replace(app.approval, tenant_id=tenant)
        assert refused(get(app, other), status, code) == refused(get(app, other, absent), status, code)
    assert not app.links.calls


def test_source_denial_does_not_disclose_contracts(app):
    app.links.result = raising(ForbiddenError)
    response = get(app)
    refused(response, 403, "matching_contract_access_denied")
    assert "synthetic detail" not in response.text


@pytest.mark.parametrize("customer", ["not-a-uuid", CUSTOMER.replace("-", ""), "{" + CUSTOMER + "}", CUSTOMER + "%20"])
def test_malformed_customer_is_refused(app, customer):
    refused(get(app, path=IMPACT.replace(CUSTOMER, customer)), 422, "matching_invalid_customer")
    assert not app.links.calls


@pytest.mark.parametrize("name", list(VERSIONS))
@pytest.mark.parametrize("value", ["", "0", "-1", "+1", "01", "1.0", "1e0", " 1", "1\n", "１", "true", "1" * 19])
def test_malformed_version_is_refused(app, name, value):
    refused(get(app, params=VERSIONS | {name: value}), 422, "matching_invalid_version")
    assert not app.links.calls


@pytest.mark.parametrize("query", [
    "", "previous_version=1", "current_version=2",
    "previous_version=1&current_version=2&current_version=2",
    "previous_version=1&previous_version=2&current_version=2",
    "previous_version=1&current_version=2&evaluation_version=2",
    "previous_version=1&current_version=2&tenant_id=" + str(OTHER_TENANT),
    "previous_version=1&current_version=2&extra=",
    "previous_version=1&Current_Version=2",
])
def test_missing_repeated_or_unknown_parameter_is_refused(app, query):
    refused(get(app, path=f"{IMPACT}?{query}", params=None), 422, "matching_invalid_query")
    assert not app.links.calls


@pytest.mark.parametrize("previous, current, status, code", [
    (2, 1, 422, "matching_invalid_version"), (1, 1, 422, "matching_invalid_version"),
    (1, 3, 404, "matching_evaluation_not_found"),
])
def test_versions_must_name_two_saved_evaluations_in_order(app, previous, current, status, code):
    refused(get(app, params={"previous_version": previous, "current_version": current}), status, code)
    assert not app.links.calls


class HostPorts(FixturePorts):
    """Declarations of a non-synthetic host. The caller is chosen here, no identity provider is involved."""

    def __init__(self, sources):
        self.principal = Principal(UUID(int=605), UUID(TENANT), "reviewer", frozenset({"suitability_reviewer"}))
        self.read = sources.read


def test_configured_postgres_host_serves_the_route_without_new_revisions(database):
    sources, authority = Sources(TENANT), CompanyAuthorityFixture()
    approval = replace(authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY), tenant_id=UUID(TENANT))
    authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = approval
    ports = HostPorts(sources)
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False),
        authenticator=ports, company_approvals=authority, discover_modules=False)
    runtime.m03_host = plugin.M03Host(PostgresRepository(database.dsn, ports), ports, ports, ports, ports)
    plugin.register(runtime)
    runtime.m03_matching.clock = lambda: NOW
    with TestClient(create_app(runtime)) as client:
        two_evaluations(client, sources)
        rows = _revisions(database.admin)
        assert_unknown(client.get(IMPACT, params=VERSIONS).json(), "unavailable")
        runtime.m03_matching.contract_links = links = Links(TENANT)
        data = client.get(IMPACT, params=VERSIONS).json()
        assert ids(data, "affected_contracts") == [str(CONTRACT_B)]
        assert ids(data, "unaffected_contracts") == [str(CONTRACT_A)]
        ports.principal = replace(ports.principal, tenant_id=UUID(projection.OTHER))
        authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = replace(approval, tenant_id=UUID(projection.OTHER))
        refused(client.get(IMPACT, params=VERSIONS), 404, "matching_subject_not_found")
    assert len(links.calls) == 1
    assert _revisions(database.admin) == rows
