"""HTTP entry for UC-02-C: read the open conditions, then resume one paused model.

The baseline has the DEV-12 service command but no route for it. Identities,
snapshots and service links are synthetic; the router, controller, service and
repository are the production classes.
"""

from __future__ import annotations

from dataclasses import replace
import json
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from modules.catalog.http import ROUTES, create_fastapi_router
from modules.pantheon_intake.domain import DependencyUnavailableError, ForbiddenError
from qa.test_ux_v4_catalog import catalog_snapshot, client as client, ingest as signed_ingest
from test_ux5_resume_command import (
    ACTIVE_A, FOREIGN_SERVICE, MEMBER, PENDING_APP_A, SCOPE, STAFF_COMPLIANCE, STAFF_COMPLIANCE_REVIEWER,
    STAFF_PRODUCT, STAFF_RESEARCH, TERMINATED_A, UNSUBSCRIBED_A, _accept, _approve, _confirm_risk, _ingest, _paused_approved,
    _preview_sha, _resume_body, catalog as catalog,
)


OTHER_TENANT = replace(STAFF_COMPLIANCE, tenant_id=str(uuid4()))
KEY = "synthetic-resume-0001"
DROP = object()


def url(record_id, suffix):
    return f"/api/v1/catalog/portfolios/{record_id}/{suffix}"


@pytest.fixture
def http(catalog):
    identity = [STAFF_COMPLIANCE]
    app = FastAPI()
    app.include_router(create_fastapi_router(catalog[0], lambda request: identity[0]), prefix="/api/v1")
    with TestClient(app, raise_server_exceptions=False) as adapter:
        yield adapter, identity


def query(record, **changes):
    values = {
        "expected_version": str(record["version"]), "expected_portfolio_ref": record["portfolio_ref"],
        "expected_source_snapshot_sha256": record["source_snapshot_sha256"], **changes,
    }
    return {name: value for name, value in values.items() if value is not DROP}


def readiness(adapter, record, **changes):
    return adapter.get(url(record["id"], "resume-readiness"), params=query(record, **changes))


def post(adapter, record, body, *, versions=None, keys=(KEY,), record_id=None):
    """Send separate field lines, and raw bytes when the test needs exact JSON."""
    headers = [("Content-Type", "application/json")]
    headers += [("If-Match", value) for value in ([f'"{record["version"]}"'] if versions is None else versions)]
    headers += [("Idempotency-Key", value) for value in keys]
    raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
    return adapter.post(url(record_id or record["id"], "resumes"), content=raw, headers=headers)


@pytest.fixture
def ready(catalog):
    """A paused model with every condition met, and a body that resumes it."""
    service, port, clock = catalog
    record = _confirm_risk(service, _paused_approved(service)).data
    assert record["version"] == 6
    body = {
        "expected_portfolio_ref": record["portfolio_ref"],
        "expected_source_snapshot_sha256": record["source_snapshot_sha256"],
        **_resume_body(record, clock, service_impact_sha256=_preview_sha(service, record)),
    }
    port.calls.clear()
    return record, body


def assert_problem(response, status, code):
    assert response.status_code == status, response.text
    problem = response.json()
    assert (problem.get("status"), problem.get("code")) == (status, code), problem
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["cache-control"] == "no-store"
    assert "etag" not in response.headers and "idempotency-replayed" not in response.headers
    return problem


def without_correlation(problem):
    return {name: value for name, value in problem.items() if name not in {"correlation_id", "instance"}}


def assert_only_denial(service, before, actor, action):
    after = service.repository.snapshot()
    denial = after.audit_events[-1]
    assert after.audit_events == [*before.audit_events, denial]
    assert (denial.tenant_id, denial.actor_id) == (actor.tenant_id, actor.actor_id)
    assert (denial.action, denial.aggregate_id, denial.result) == (f"catalog.{action}", None, "denied")
    assert (after.records, after.outbox, after.idempotency) == (before.records, before.outbox, before.idempotency)


# ------------------------------------------------------------------- routes


def test_both_routes_are_registered():
    assert ("GET", "/catalog/portfolios/{portfolio_id}/resume-readiness", "check_resume_readiness") in ROUTES
    assert ("POST", "/catalog/portfolios/{portfolio_id}/resumes", "resume_portfolio_catalog") in ROUTES


# ---------------------------------------------------------- read conditions


def test_readiness_lists_open_conditions_without_changing_anything(catalog, http):
    service, port, _ = catalog
    paused = _paused_approved(service)
    before = service.repository.snapshot()
    response = readiness(http[0], paused)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert "etag" not in response.headers and "idempotency-replayed" not in response.headers
    data = response.json()
    assert data["portfolio_ref"] == "model-a" and data["restriction_retained"] is True
    conditions = {row["condition"]: row for row in data["conditions"]}
    assert conditions["pause_release"]["review"]["id"] == paused["reviews"][-1]["id"]
    assert conditions["research_review"]["reason"] == "review_predates_pause"
    assert conditions["display_rights"]["reason"] == "pending_approval"
    assert len(port.calls) == 1 and port.calls[0].context == STAFF_COMPLIANCE
    assert service.repository.snapshot() == before


@pytest.mark.parametrize("changes", [
    {"expected_version": DROP}, {"expected_version": "0"}, {"expected_version": "05"},
    {"expected_version": "1" * 5000}, {"expected_version": ["5", "5"]}, {"expected_portfolio_ref": DROP},
    {"expected_portfolio_ref": " "}, {"expected_portfolio_ref": "x" * 257},
    {"expected_source_snapshot_sha256": DROP}, {"expected_source_snapshot_sha256": "F" * 64},
    {"expected_preview_sha256": "0" * 64}, {"scopes": SCOPE},
])
def test_readiness_refuses_invalid_or_ambiguous_query(catalog, http, changes):
    service, port, _ = catalog
    paused = _paused_approved(service)
    before = service.repository.snapshot()
    assert_problem(readiness(http[0], paused, **changes), 422, "validation_failed")
    assert not port.calls and service.repository.snapshot() == before


def test_readiness_refuses_changed_binding_and_a_listing_that_is_not_paused(catalog, http):
    service, port, _ = catalog
    paused = _paused_approved(service)
    listed = _approve(service, _ingest(service, model="model-b"))
    before = service.repository.snapshot()
    for changes in ({"expected_version": "1"}, {"expected_portfolio_ref": "model-b"},
                    {"expected_source_snapshot_sha256": "0" * 64}):
        problem = assert_problem(readiness(http[0], paused, **changes), 412, "stale_version")
        assert problem["current_version"] == paused["version"]
    assert_problem(readiness(http[0], listed), 409, "catalog_listing_not_paused")
    assert not port.calls and service.repository.snapshot() == before


# ------------------------------------------------------------------- resume


def test_resume_restores_only_the_selected_model_and_scope(catalog, http, ready):
    service, port, _ = catalog
    record, body = ready
    still_paused = _paused_approved(service, model="model-b")
    listed = _approve(service, _ingest(service, model="model-c"))
    _accept(catalog, listed)
    before = service.repository.snapshot()
    assert [row["portfolio_ref"] for row in service.list_public(MEMBER).data["items"]] == ["model-c"]

    # What the read route shows is what the command accepts.
    seen = readiness(http[0], record)
    assert seen.status_code == 200, seen.text
    assert seen.json()["service_impact"]["preview_sha256"] == body["service_impact_sha256"]
    port.calls.clear()

    response = post(http[0], record, body)
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["id"], data["listing_state"], data["version"]) == (record["id"], "approved", 7)
    assert response.headers["etag"] == '"7"'
    assert response.headers["idempotency-replayed"] == "false"
    assert response.headers["cache-control"] == "no-store"
    summary = data["resume_summary"]
    assert summary["resume_scope"] == body["resume_scope"]
    assert summary["resumed_service_refs"] == [str(ACTIVE_A)]
    assert summary["deferred_application_refs"] == [str(PENDING_APP_A)]
    assert {row["service_ref"]: row["resumable"] for row in summary["non_resumable_services"]} == {
        str(TERMINATED_A): False, str(UNSUBSCRIBED_A): False,
    }

    after = service.repository.snapshot()
    assert {key for key in after.records if after.records[key] != before.records.get(key)} == {
        (record["tenant_id"], record["id"]),
    }
    assert after.records[(record["tenant_id"], still_paused["id"])].state == "paused"
    assert after.records[(record["tenant_id"], listed["id"])].state == "approved"
    _accept(catalog, data)
    assert {row["portfolio_ref"] for row in service.list_public(MEMBER).data["items"]} == {"model-a", "model-c"}
    event_key, = after.outbox.keys() - before.outbox.keys()
    event = after.outbox[event_key]
    assert (event.event_type, event.aggregate_id) == ("portfolio.catalog_resumed", record["id"])
    assert (event.idempotency_key, event.correlation_id) == (KEY, response.headers["x-correlation-id"])
    assert after.audit_events[:-1] == before.audit_events
    assert len(port.calls) == 1


@pytest.mark.parametrize(("changes", "condition"), [
    ({"pause_review_id": str(uuid4())}, "pause_release:pause_review_mismatch"),
    ({"research_review_id": None}, "research_review:research_review_mismatch"),
    ({"source_recovery_evidence_ref": None}, "source_recovery:source_recovery_unverified"),
    ({"source_freshness_valid_until": "2026-12-11T00:00:00Z"}, "data_freshness:source_freshness_expired"),
    ({"policy_decision_refs": {"display_rights": "synthetic://rights"}}, "data_freshness:pending_approval"),
    ({"policy_decision_refs": {"data_freshness": "synthetic://freshness"}}, "display_rights:pending_approval"),
], ids=["pause", "research", "source-recovery", "expired", "freshness-decision", "rights-decision"])
def test_unmet_condition_is_named_and_changes_nothing(catalog, http, ready, changes, condition):
    service, _, _ = catalog
    record, body = ready
    before = service.repository.snapshot()
    problem = assert_problem(post(http[0], record, {**body, **changes}), 409, "catalog_resume_conditions_unmet")
    assert condition in problem["detail"]
    assert service.repository.snapshot() == before


def test_unavailable_or_changed_service_links_change_nothing(catalog, http, ready):
    service, port, _ = catalog
    record, body = ready
    before = service.repository.snapshot()

    def unavailable(request):
        raise DependencyUnavailableError("provider-private outage")

    port.result = unavailable
    response = post(http[0], record, body)
    problem = assert_problem(response, 409, "catalog_resume_conditions_unmet")
    assert "service_links:unavailable" in problem["detail"] and "provider-private" not in response.text
    port.result = lambda request: port.snapshot(request, source_version=10, links=())
    assert_problem(post(http[0], record, body), 412, "stale_version")
    assert service.repository.snapshot() == before


@pytest.mark.parametrize(("changes", "code"), [
    ({"resumed_service_refs": [str(ACTIVE_A), str(FOREIGN_SERVICE)]}, "catalog_resume_scope_invalid"),
    ({"excluded_service_refs": []}, "catalog_resume_scope_incomplete"),
], ids=["foreign-service", "unlisted-service"])
def test_scope_outside_the_verified_services_changes_nothing(catalog, http, ready, changes, code):
    service, _, _ = catalog
    record, body = ready
    before = service.repository.snapshot()
    assert_problem(post(http[0], record, {**body, **changes}), 409, code)
    assert service.repository.snapshot() == before


@pytest.mark.parametrize("changes", [
    {"expected_portfolio_ref": "model-b"}, {"expected_source_snapshot_sha256": "0" * 64},
], ids=["model", "source"])
def test_wrong_source_binding_changes_nothing(catalog, http, ready, changes):
    service, port, _ = catalog
    record, body = ready
    before = service.repository.snapshot()
    problem = assert_problem(post(http[0], record, {**body, **changes}), 412, "stale_version")
    assert problem["current_version"] == record["version"]
    assert not port.calls and service.repository.snapshot() == before


@pytest.mark.parametrize("verified", [True, False], ids=["newer-source", "newer-quarantine"])
def test_source_received_after_the_check_blocks_resume(catalog, http, ready, verified):
    service, _, _ = catalog
    record, body = ready
    _ingest(service, 2, verified=verified)
    before = service.repository.snapshot()
    assert_problem(post(http[0], record, body), 409, "catalog_resume_conditions_unmet")
    assert service.repository.snapshot() == before


def test_version_changed_after_the_check_blocks_resume(catalog, http, ready):
    service, port, _ = catalog
    record, body = ready
    newer = _confirm_risk(service, record).data
    before = service.repository.snapshot()
    problem = assert_problem(post(http[0], record, body), 412, "stale_version")
    assert problem["current_version"] == newer["version"]
    assert not port.calls and service.repository.snapshot() == before


# ----------------------------------------------- preconditions and the body


@pytest.mark.parametrize(("versions", "status", "code"), [
    ([], 428, "precondition_required"),
    (['W/"6"'], 422, "validation_failed"), (["*"], 422, "validation_failed"), (["6"], 422, "validation_failed"),
    (['"0"'], 422, "validation_failed"), (['"06"'], 422, "validation_failed"),
    (['"5", "6"'], 422, "validation_failed"), (['"6"', '"6"'], 422, "validation_failed"),
    (['"' + "9" * 5000 + '"'], 422, "validation_failed"),
    (['"5"'], 412, "stale_version"), (['"7"'], 412, "stale_version"),
], ids=["missing", "weak", "star", "unquoted", "zero", "leading-zero", "list", "repeated", "huge", "older", "newer"])
def test_if_match_is_required_once_strong_and_current(catalog, http, ready, versions, status, code):
    service, port, _ = catalog
    record, body = ready
    before = service.repository.snapshot()
    assert_problem(post(http[0], record, body, versions=versions), status, code)
    assert not port.calls and service.repository.snapshot() == before


@pytest.mark.parametrize("keys", [
    (), (KEY, KEY), (KEY, "synthetic-resume-0002"), ("",), ("short",), ("x" * 129,), ("synthetic resume 1",),
    (f"{KEY}, {KEY}",),
], ids=["missing", "repeated", "two-keys", "empty", "short", "long", "space", "list"])
def test_idempotency_key_is_required_once_and_well_formed(catalog, http, ready, keys):
    service, port, _ = catalog
    record, body = ready
    before = service.repository.snapshot()
    problem = assert_problem(post(http[0], record, body, keys=keys), 422, "validation_failed")
    assert problem["field_errors"][0]["field"] == "Idempotency-Key"
    assert not port.calls and service.repository.snapshot() == before


def _twice(body, name, value):
    """Append a second member. A lenient parser would keep it and drop the first."""
    return json.dumps(body).encode()[:-1] + f', "{name}": {json.dumps(value)}}}'.encode()


@pytest.mark.parametrize("make_raw", [
    lambda body: b"", lambda body: b"null", lambda body: b"[]", lambda body: b'"text"',
    lambda body: json.dumps(body).encode()[:-1], lambda body: json.dumps(body).encode() + b"{}",
    lambda body: json.dumps(body).encode("utf-16"), lambda body: b'{"note": "\xff"}',
    lambda body: json.dumps({**body, "note": "\ud800"}).encode(),
    lambda body: json.dumps({**body, "note": float("nan")}).encode(),
    lambda body: b"[" * 200_000,
    lambda body: _twice(body, "note", body["note"]),
    lambda body: _twice(body, "reason_code", "other"),
    lambda body: _twice(body, "\\u006eote", "other"),
    lambda body: _twice(body, "expected_portfolio_ref", body["expected_portfolio_ref"]),
    lambda body: json.dumps(body).replace(
        '"new_subscriptions":', '"new_subscriptions": "keep_paused", "new_subscriptions":').encode(),
    lambda body: json.dumps(body).replace('"reason": "contract', '"reason": "x", "reason": "contract').encode(),
], ids=[
    "empty", "null", "array", "string", "truncated", "trailing", "utf-16", "bad-utf-8", "lone-surrogate", "nan",
    "too-deep", "same-value-twice", "field-twice", "escaped-name-twice", "binding-twice", "scope-field-twice",
    "nested-list-field-twice",
])
def test_malformed_or_duplicate_json_is_refused(catalog, http, ready, make_raw):
    service, port, _ = catalog
    record, body = ready
    before = service.repository.snapshot()
    problem = assert_problem(post(http[0], record, make_raw(body)), 422, "validation_failed")
    # Refused as unreadable, not read as an empty object with fields missing.
    assert problem["field_errors"][0]["field"] == "body"
    assert not port.calls and service.repository.snapshot() == before


@pytest.mark.parametrize("changes", [
    {"expected_portfolio_ref": DROP}, {"expected_portfolio_ref": 1}, {"expected_portfolio_ref": " "},
    {"expected_source_snapshot_sha256": DROP}, {"expected_source_snapshot_sha256": "F" * 64},
    {"expected_source_snapshot_sha256": ["0" * 64]}, {"expected_version": 6}, {"tenant_id": "synthetic"},
    {"roles": ["compliance_supervisor"]}, {"resume_scope": DROP}, {"resumed_service_refs": "all"},
])
def test_missing_or_unsupported_fields_are_refused(catalog, http, ready, changes):
    service, port, _ = catalog
    record, body = ready
    body = {name: value for name, value in {**body, **changes}.items() if value is not DROP}
    before = service.repository.snapshot()
    assert_problem(post(http[0], record, body), 422, "validation_failed")
    assert not port.calls and service.repository.snapshot() == before


@pytest.mark.parametrize("raw", [b"{", b"", b"[]", b"0"])
def test_existing_review_route_still_reads_bad_json_as_an_empty_object(catalog, http, raw):
    """Guards unchanged behaviour, so these also pass on the baseline."""
    service, _, _ = catalog
    record = _ingest(service)
    http[1][0] = STAFF_PRODUCT
    before = service.repository.snapshot()
    response = http[0].post(
        url(record["id"], "reviews"), content=raw, headers={"If-Match": '"1"', "Idempotency-Key": "k"},
    )
    assert response.status_code == 422 and response.json()["field_errors"][0]["field"] == "action"
    assert service.repository.snapshot() == before


# -------------------------------------------------------------- idempotency


def test_same_key_and_content_returns_the_first_receipt_and_writes_once(catalog, http, ready):
    service, port, _ = catalog
    record, body = ready
    first = post(http[0], record, body)
    assert first.status_code == 200, first.text
    committed = service.repository.snapshot()

    def unavailable(request):
        raise DependencyUnavailableError("synthetic outage")

    port.result = unavailable  # A receipt must not depend on another lookup.
    reordered = json.dumps(dict(reversed(body.items())), indent=2).encode()
    for sent in (body, reordered):
        replay = post(http[0], record, sent)
        assert replay.status_code == 200 and replay.json() == first.json()
        assert replay.headers["idempotency-replayed"] == "true"
        assert replay.headers["etag"] == first.headers["etag"]
        assert replay.headers["cache-control"] == "no-store"
    assert len(port.calls) == 1 and service.repository.snapshot() == committed


def test_same_key_with_other_content_is_refused(catalog, http, ready):
    service, _, _ = catalog
    record, body = ready
    first = post(http[0], record, body)
    assert first.status_code == 200, first.text
    committed = service.repository.snapshot()
    for changes in ({"reason_code": "other"}, {"expected_source_snapshot_sha256": "0" * 64}):
        assert_problem(post(http[0], record, {**body, **changes}), 409, "idempotency_payload_mismatch")
    assert_problem(post(http[0], record, body, versions=[first.headers["etag"]]), 409, "idempotency_payload_mismatch")
    # A new key is a new command, and the listing has already moved on.
    assert_problem(post(http[0], record, body, keys=("synthetic-resume-0002",)), 412, "stale_version")
    assert service.repository.snapshot() == committed


# ------------------------------------------------------------ authorization


@pytest.mark.parametrize("actor", [
    STAFF_RESEARCH, STAFF_PRODUCT, MEMBER, replace(MEMBER, scopes=frozenset({SCOPE})),
    replace(STAFF_COMPLIANCE, scopes=frozenset()), replace(STAFF_COMPLIANCE, roles=frozenset({"admin"})),
    replace(STAFF_COMPLIANCE, principal_type="service"),
], ids=["research", "product", "member", "member-with-scope", "no-scope", "other-role", "service"])
def test_resume_denial_is_the_same_whether_or_not_the_model_exists(catalog, http, ready, actor):
    service, port, _ = catalog
    adapter, identity = http
    record, body = ready
    identity[0] = actor
    problems = []
    for record_id in (record["id"], str(uuid4())):
        before = service.repository.snapshot()
        problems.append(assert_problem(post(adapter, record, body, record_id=record_id), 403, "forbidden"))
        assert_only_denial(service, before, actor, "resume_portfolio_catalog")
    assert without_correlation(problems[0]) == without_correlation(problems[1])
    assert not port.calls


@pytest.mark.parametrize("actor", [
    MEMBER, replace(STAFF_RESEARCH, scopes=frozenset()), replace(STAFF_COMPLIANCE, roles=frozenset({"admin"})),
], ids=["member", "no-scope", "other-role"])
def test_readiness_denial_is_the_same_whether_or_not_the_model_exists(catalog, http, actor):
    service, port, _ = catalog
    adapter, identity = http
    paused = _paused_approved(service)
    identity[0] = actor
    problems = []
    for record in (paused, {**paused, "id": str(uuid4())}):
        before = service.repository.snapshot()
        problems.append(assert_problem(readiness(adapter, record), 403, "forbidden"))
        assert_only_denial(service, before, actor, "check_resume_readiness")
    assert without_correlation(problems[0]) == without_correlation(problems[1])
    assert not port.calls


def test_other_tenant_sees_the_same_answer_as_for_an_unknown_model(catalog, http, ready):
    service, port, _ = catalog
    adapter, identity = http
    record, body = ready
    identity[0] = OTHER_TENANT
    unknown = {**record, "id": str(uuid4())}
    before = service.repository.snapshot()
    for send in (lambda row: post(adapter, row, body), lambda row: readiness(adapter, row)):
        foreign, missing = (assert_problem(send(row), 404, "resource_not_found") for row in (record, unknown))
        assert without_correlation(foreign) == without_correlation(missing)
        assert foreign["current_version"] is None
    assert not port.calls and service.repository.snapshot() == before


def test_provider_denial_is_not_disclosed(catalog, http, ready):
    service, port, _ = catalog
    record, body = ready

    def deny(request):
        raise ForbiddenError("provider-private denial")

    port.result = deny
    before = service.repository.snapshot()
    response = post(http[0], record, body)
    assert_problem(response, 403, "forbidden")
    assert "provider-private" not in response.text
    assert_only_denial(service, before, STAFF_COMPLIANCE, "resume_portfolio_catalog")


def test_compliance_reviewer_resumes_with_the_digest_they_read_themselves(http, ready):
    record, body = ready
    http[1][0] = STAFF_COMPLIANCE_REVIEWER
    # The digest in ``body`` was read by the supervisor and is bound to that person.
    assert_problem(post(http[0], record, body), 412, "stale_version")
    seen = readiness(http[0], record)
    assert seen.status_code == 200, seen.text
    body = {**body, "service_impact_sha256": seen.json()["service_impact"]["preview_sha256"]}
    response = post(http[0], record, body)
    assert response.status_code == 200, response.text
    assert response.json()["reviews"][-1]["role"] == "compliance_reviewer"


def test_composed_revoked_grant_cannot_be_replaced_by_a_header(client, monkeypatch):
    issuer = client.app.state.runtime.base_authenticator
    marker = "Bearer synthetic-compliance-supervisor"
    result = signed_ingest(client, catalog_snapshot(str(uuid4()), source_version=1), "resume-source")
    assert result.status_code == 202
    record = result.json()
    principal = issuer._principals[marker]
    assert SCOPE in issuer.catalog_scopes(principal)
    monkeypatch.delitem(issuer._catalog_grants, principal)
    headers = {"Authorization": marker, "X-Scopes": SCOPE}
    read = client.get(url(record["id"], "resume-readiness"), params=query(record), headers=headers)
    assert (read.status_code, read.json().get("code")) == (403, "forbidden")
    body = {
        "expected_portfolio_ref": record["portfolio_ref"],
        "expected_source_snapshot_sha256": record["source_snapshot_sha256"],
    }
    write = client.post(url(record["id"], "resumes"), json=body, headers={
        **headers, "If-Match": '"1"', "Idempotency-Key": KEY,
    })
    assert (write.status_code, write.json().get("code")) == (403, "forbidden")
