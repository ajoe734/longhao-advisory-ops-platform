"""In-process platform HTTP with synthetic facts, identities and optional target."""
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import http
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from modules.analytics.http import improvement_ports
from tests.modules.analytics.test_ux5_improvement_handoff import case  # noqa: F401

PREVIEW = "/api/v1/analytics/improvements/preview"
SUBMIT = "/api/v1/analytics/improvements/submit"
AUTH = {"Authorization": "synthetic-supervisor"}


@pytest.fixture
def boundary(case, monkeypatch):
    adapter, actor, payload, facts, target = case
    issuer = SyntheticAuthenticator()
    issuer._principals = {
        AUTH["Authorization"]: actor,
        "denied": replace(actor, roles=frozenset({"marketing"})),
        "other-tenant": replace(actor, tenant_id=uuid4()),
        "other-actor": replace(actor, actor_id=uuid4()),
    }
    runtime = PlatformRuntime.bootstrap(authenticator=issuer, discover_modules=False)
    monkeypatch.setattr(http, "AnalyticsService", lambda live, mock, **options: adapter.analytics)
    with TestClient(http.create_app(runtime)) as client:
        yield client, payload, facts, target


def test_preview_without_target(boundary):
    client, payload, facts, target = boundary
    response = client.post(PREVIEW, json=payload["selection"], headers=AUTH)
    assert response.status_code == 200, response.text
    snapshot = response.json()
    assert snapshot["selection"] == payload["selection"]
    assert snapshot["fingerprint"] == payload["fingerprint"]
    assert snapshot["source_version"] == facts.dataset.version
    assert snapshot["rule_versions"] == ["S03@2.1"]
    assert snapshot["evidence"] and all("link" not in ref for ref in snapshot["evidence"])


def test_submit_without_target(boundary):
    client, payload, _, _ = boundary
    client.app.dependency_overrides[improvement_ports] = lambda: {}
    response = client.post(SUBMIT, json=payload, headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.json() == {"state": "not_connected", "work_id": None}


@pytest.fixture
def connected(boundary):
    client, _, _, target = boundary
    client.app.dependency_overrides[improvement_ports] = lambda: {"M10": target, "M13": target}
    return boundary


def assert_problem(response, status, code):
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == code
    assert response.json()["correlation_id"] == response.headers["X-Correlation-Id"]


@pytest.mark.parametrize("path", [PREVIEW, SUBMIT])
@pytest.mark.parametrize("headers,status,code", [
    ({}, 401, "AUTHENTICATION_REQUIRED"),
    ({"Authorization": "denied"}, 403, "IMPROVEMENT_SOURCE_DENIED"),
    ({**AUTH, "X-Tenant-Id": "other"}, 400, "UNTRUSTED_TENANT_HEADER"),
])
def test_authentication_and_source_access(connected, path, headers, status, code):
    client, payload, _, target = connected
    body = payload if path == SUBMIT else payload["selection"]
    assert_problem(client.post(path, json=body, headers=headers), status, code)
    assert not target.calls


@pytest.mark.parametrize("identity", ["other-tenant", "other-actor"])
def test_identical_rows_do_not_transfer_authority(connected, identity):
    client, payload, facts, target = connected
    response = client.post(SUBMIT, json=payload, headers={"Authorization": identity})
    assert_problem(response, 409, "IMPROVEMENT_SOURCE_CHANGED")
    if identity == "other-tenant":
        assert facts.tenants and str(target.actor.tenant_id) not in facts.tenants
    assert not target.calls


def test_source_version_changed_after_preview(connected):
    client, payload, facts, target = connected
    preview = client.post(PREVIEW, json=payload["selection"], headers=AUTH)
    payload["fingerprint"] = preview.json()["fingerprint"]
    facts.dataset = replace(facts.dataset, version="generation-v2")
    assert_problem(client.post(SUBMIT, json=payload, headers=AUTH), 409, "IMPROVEMENT_SOURCE_CHANGED")
    assert not target.calls


@pytest.mark.parametrize("path", [PREVIEW, SUBMIT])
@pytest.mark.parametrize("field,value", [
    ("tenant_id", "other"), ("actor_id", "other"), ("roles", ["sales_supervisor"]), ("ports", {}),
])
def test_no_client_context(connected, path, field, value):
    client, payload, _, target = connected
    body = payload if path == SUBMIT else payload["selection"]
    assert_problem(client.post(path, json={**body, field: value}, headers=AUTH), 422, "IMPROVEMENT_INVALID")
    assert_problem(client.post(path, json=body, params={field: "other"}, headers=AUTH), 422, "IMPROVEMENT_INVALID")
    assert not target.calls


@pytest.mark.parametrize("change", [
    {"module": "M14"}, {"module": "M13"}, {"expected_version": True}, {"expected_version": None},
])
def test_invalid_command(connected, change):
    client, payload, _, target = connected
    response = client.post(SUBMIT, json={**payload, **change}, headers=AUTH)
    assert_problem(response, 422, "IMPROVEMENT_INVALID")
    assert not target.calls


def test_synthetic_version_conflict(connected):
    client, payload, _, target = connected
    response = client.post(SUBMIT, json={**payload, "expected_version": 7}, headers=AUTH)
    assert_problem(response, 409, "VERSION_CONFLICT")
    assert target.calls[-1][2].request.expected_version == 7
    assert not target.writes


def test_synthetic_lookup_timeout_never_executes(connected):
    client, payload, _, target = connected
    target.uncertain = True
    response = client.post(SUBMIT, json=payload, headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"state": "unknown", "work_id": None}
    assert [action for action, *_ in target.calls] == ["lookup"]


def test_synthetic_execute_timeout_recovers_original(connected):
    client, payload, _, target = connected
    target.timeout = True
    response = client.post(SUBMIT, json=payload, headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"state": "unknown", "work_id": None}
    recovered = client.post(SUBMIT, json=payload, headers={**AUTH, "Analytics-Lookup-Only": "true"})
    assert recovered.json() == {"state": "confirmed", "work_id": target.writes[payload["idempotency_key"]].work_id}
    assert [action for action, *_ in target.calls] == ["lookup", "execute", "lookup"]


def test_synthetic_same_key_replay_and_conflicting_reuse(connected):
    client, payload, _, target = connected
    payload["fingerprint"] = client.post(PREVIEW, json=payload["selection"], headers=AUTH).json()["fingerprint"]
    for _ in range(2):
        response = client.post(SUBMIT, json=payload, headers=AUTH)
        assert response.status_code == 200
        assert response.json() == {"state": "confirmed", "work_id": "work-1"}
    conflict = client.post(SUBMIT, json={**payload, "measure": "另一措施"}, headers=AUTH)
    assert_problem(conflict, 409, "KEY_REUSED")
    assert [action for action, *_ in target.calls] == ["lookup", "execute", "lookup", "lookup"]
    assert all(principal == target.actor for _, principal, _ in target.calls)


def test_submit_requires_explicit_version_and_strict_selection(connected):
    client, payload, _, target = connected
    missing_version = {key: value for key, value in payload.items() if key != "expected_version"}
    injected = {**payload, "selection": {**payload["selection"], "roles": ["sales_supervisor"]}}
    for body in (missing_version, injected):
        assert_problem(client.post(SUBMIT, json=body, headers=AUTH), 422, "IMPROVEMENT_INVALID")
    assert not target.calls


def test_synthetic_assignee_denied(connected):
    client, payload, _, target = connected
    response = client.post(SUBMIT, json={**payload, "owner_id": str(uuid4())}, headers=AUTH)
    assert_problem(response, 403, "TARGET_DENIED")
    assert [action for action, *_ in target.calls] == ["lookup"]


def test_lookup_only_never_creates_on_absence_or_replays_side_effects(connected):
    client, payload, facts, target = connected
    headers = {**AUTH, "Analytics-Lookup-Only": "true"}
    assert client.post(SUBMIT, json=payload, headers=headers).json()["state"] == "unknown"
    assert not target.writes
    assert client.post(SUBMIT, json=payload, headers={**AUTH, "Analytics-Lookup-Only": "false"}).status_code == 422
    target.timeout = True
    assert client.post(SUBMIT, json=payload, headers=AUTH).json()["state"] == "unknown"
    facts.dataset = replace(facts.dataset, version="changed")
    for _ in range(2):
        assert client.post(SUBMIT, json=payload, headers=headers).json() == {"state": "confirmed", "work_id": "work-1"}
    assert [action for action, *_ in target.calls] == ["lookup", "lookup", "execute", "lookup", "lookup"]
    assert len(target.writes) == 1


def test_extended_http_authorized_work_round_trip(case):
    """Only facts and owner persistence are synthetic. Use the actual analytics router."""
    from datetime import UTC, datetime
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from longhao_platform.types import PlatformError
    from modules.analytics.domain import UX5_EXTENDED_POLICY
    from modules.analytics.http import AnalyticsBindings, HandoffAccess, analytics_router
    from modules.analytics.improvement_handoff import ImprovementWorkRecord
    from modules.analytics.service import AnalyticsService

    _, actor, payload, facts, target = case
    current = actor
    now = datetime(2026, 4, 2, tzinfo=UTC)
    first = facts.dataset
    second = replace(first, samples=tuple(
        replace(row, id="after-" + row.id, at=row.at.replace(month=3), group=row.group.replace("2026-01", "2026-03"),
                evidence=tuple(replace(ref, at=ref.at.replace(month=3), id="after-" + ref.id) for ref in row.evidence))
        for row in first.samples
    ))

    class PeriodFacts:
        def metric(self, tenant, metric, period, principal):
            assert tenant == str(actor.tenant_id)
            if metric == facts.metric_id:
                return first if period.start.month == 1 else second
            return facts.metric(tenant, metric, period, principal)

    class Reader:
        def read(self, principal, work_id):
            return work

    app = FastAPI()

    @app.exception_handler(PlatformError)
    async def problem(_request, exc):
        return JSONResponse({"code": exc.code}, status_code=exc.status)

    service = AnalyticsService(PeriodFacts(), PeriodFacts(), clock=lambda: now, policy=UX5_EXTENDED_POLICY)
    app.include_router(analytics_router(service, lambda: current), prefix="/api/v1")
    access = HandoffAccess(tenant_id=str(actor.tenant_id), actor_id=str(actor.actor_id), improvement_version=3)
    app.state.analytics_bindings = AnalyticsBindings(
        improvements={"M10": target}, work=Reader(), access=lambda principal: access,
    )
    headers = {"Idempotency-Key": payload["idempotency_key"], "If-Match": f'"{payload["expected_version"]}"'}
    selection = {**payload["selection"], "source": "S03", "rule_version": "S03@2.1"}
    compare = "/api/v1/analytics/improvements/compare"
    metrics = "/api/v1/analytics/metrics"
    with TestClient(app) as client:
        context = client.get(metrics).json()["handoff"]
        assert context == {"improvement_version": 3, "data_gap_version": None, "works": []}
        assert "handoff" not in client.get(metrics, params={"mode": "mock_reconciliation"}).json()
        preview = client.post(PREVIEW, json=selection, headers={"Idempotency-Key": payload["idempotency_key"]}).json()
        assert preview["selection"] == selection and len(preview["population_digest"]) == 64
        body = {**payload, "selection": selection, "fingerprint": preview["fingerprint"],
                "observe_from": "2026-03-01", "observe_until": "2026-04-01"}
        invalid = {**body, "selection": payload["selection"], "idempotency_key": "unfiltered"}
        assert client.post(SUBMIT, json=invalid, headers={"Idempotency-Key": "unfiltered", "If-Match": f'"{body["expected_version"]}"'}).status_code == 409
        assert not target.writes
        target.timeout = True
        assert client.post(SUBMIT, json=body, headers=headers).json()["state"] == "unknown"
        lookup = {**headers, "Analytics-Lookup-Only": "true"}
        receipt = client.post(SUBMIT, json=body, headers=lookup).json()
        assert receipt == {"state": "confirmed", "work_id": "work-1"}
        command, = [cmd for op, _, cmd in target.calls if op == "execute"]
        source = command.source
        work = ImprovementWorkRecord(
            work_id=receipt["work_id"], tenant_id=str(actor.tenant_id), module=command.request.module,
            owner_id=command.request.owner_id, selection=source.selection, population_digest=source.population_digest,
            baseline_value=source.value, baseline_numerator=source.numerator, baseline_denominator=source.denominator,
            unit=source.unit, metric_version=source.metric_version, source_version=source.source_version,
            rule_versions=source.rule_versions, target=command.request.target, observe_from=command.request.observe_from,
            observe_until=command.request.observe_until,
        )
        access = access.model_copy(update={"work_ids": (work.work_id, "wrong-id")})
        refs = client.get(metrics).json()["handoff"]["works"]
        assert refs == [{"work_id": "work-1", "metric": facts.metric_id, "observe_from": "2026-03-01", "observe_until": "2026-04-01"}]
        request = {"work_id": "work-1", "as_of": "2026-04-02T00:00:00Z"}
        assert client.post(compare, json={**request, "selection": selection}, headers=headers).status_code == 422
        assert client.post(compare, json={**request, "work_id": "wrong-id"}, headers=headers).status_code == 404
        result = client.post(compare, json=request, headers=headers).json()
        assert result["comparable"] and result["selection"] == selection
        assert result["baseline"]["population_digest"] == source.population_digest
        assert len(result["baseline"]["record_ids"]) == len(result["followup"]["record_ids"]) == 101
        assert set(result["baseline"]["record_ids"]).isdisjoint(result["followup"]["record_ids"])
        assert result["baseline"]["accounting"] is None and result["followup"]["accounting"] is None
        current = replace(actor, roles=frozenset({"marketing"}))
        revoked = client.get(metrics).json()["handoff"]
        assert not revoked["works"] and revoked["improvement_version"] is None
        assert client.post(compare, json=request, headers=headers).status_code == 403
        assert client.post(SUBMIT, json=body, headers=lookup).status_code == 403
        current = actor
        access = access.model_copy(update={"tenant_id": str(uuid4())})
        assert client.get(metrics).status_code == 403
        current = replace(actor, tenant_id=uuid4())
        assert client.post(compare, json=request, headers=headers).status_code == 404
        assert len(target.writes) == 1


@pytest.mark.parametrize("endpoint", ["submit", "dispatch"])
def test_if_match_header_enforcement_and_version_binding(case, endpoint):
    """F3: Strong ETag If-Match header required on ux5_extended submit & dispatch and matched to expected_version."""
    from datetime import UTC, datetime
    from decimal import Decimal
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from longhao_platform.types import PlatformError
    from modules.analytics.domain import UX5_EXTENDED_POLICY, Dataset, Evidence, Sample
    from modules.analytics.http import analytics_router
    from modules.analytics.improvement_handoff import Receipt
    from modules.analytics.service import AnalyticsService

    _, actor, imp_payload, _facts, _target = case
    now = datetime(2026, 4, 2, tzinfo=UTC)
    writes = {}
    calls = []

    class _GapFacts:
        def metric(self, tenant, mid, period, principal):
            if mid == "complaint_rate":
                return Dataset("m13-v1", gaps=("missing",))
            return Dataset("empty")

    class _Target:
        def lookup(self, principal, command):
            calls.append(("lookup", command.request.expected_version, command.request.idempotency_key))
            return writes.get(command.request.idempotency_key)

        def execute(self, principal, command):
            calls.append(("execute", command.request.expected_version, command.request.idempotency_key))
            r = Receipt(digest=command.digest, work_id="w-ifmatch")
            writes[command.request.idempotency_key] = r
            return r

    target = _Target()
    if endpoint == "submit":
        from modules.analytics.http import improvement_ports
        svc = AnalyticsService(_facts, _facts, clock=lambda: now, policy=UX5_EXTENDED_POLICY)
        url = SUBMIT
        body = {**imp_payload, "expected_version": 0, "idempotency_key": "ifmatch-imp-0001"}
        # Re-preview under UX5_EXTENDED_POLICY so fingerprint matches
        from modules.analytics.improvement_handoff import ImprovementHandoff
        snap = ImprovementHandoff(svc).preview(actor, body["selection"])
        body["fingerprint"] = snap.fingerprint
        dep = improvement_ports
        dep_val = lambda: {"M10": target}
    else:
        from modules.analytics.http import data_gap_ports
        sup = replace(actor, roles=frozenset({"service_supervisor"}))
        actor = sup
        svc = AnalyticsService(_GapFacts(), _GapFacts(), clock=lambda: now, policy=UX5_EXTENDED_POLICY)
        url = "/api/v1/analytics/data-gaps/dispatch"
        body = {
            "scope": "metric", "metric": "complaint_rate", "start": "2026-01-01", "end": "2026-02-01",
            "as_of": "2026-02-01T00:00:00Z", "module": "M13", "owner_id": str(actor.actor_id),
            "gap_summary": "補客訴來源", "expected_version": 0, "idempotency_key": "ifmatch-gap-0001",
        }
        dep = data_gap_ports
        dep_val = lambda: {"M13": target}

    app = FastAPI()

    @app.exception_handler(PlatformError)
    async def _problem(_request, exc):
        return JSONResponse({"code": exc.code, "detail": exc.detail}, status_code=exc.status)

    app.include_router(analytics_router(svc, lambda: actor), prefix="/api/v1")
    app.dependency_overrides[dep] = dep_val

    base_headers = {"Idempotency-Key": body["idempotency_key"]}
    with TestClient(app) as client:
        # Missing If-Match -> 428
        assert client.post(url, json=body, headers=base_headers).status_code == 428
        # Weak, unquoted, negative, leading-zero, wildcard, duplicate -> 422
        for bad in ('W/"0"', "0", '"-1"', '"00"', '"*"', '"abc"'):
            assert client.post(url, json=body, headers={**base_headers, "If-Match": bad}).status_code == 422, bad
        # Mismatched header vs body expected_version -> 422
        assert client.post(url, json=body, headers={**base_headers, "If-Match": '"1"'}).status_code == 422
        # Bool expected_version rejected -> 422
        assert client.post(url, json={**body, "expected_version": True}, headers={**base_headers, "If-Match": '"1"'}).status_code == 422
        # Duplicate If-Match header -> 422
        dup_resp = client.post(url, json=body, headers=[("Idempotency-Key", body["idempotency_key"]), ("If-Match", '"0"'), ("If-Match", '"0"')])
        assert dup_resp.status_code == 422
        assert not calls
        # Matching "0" succeeds
        ok = client.post(url, json=body, headers={**base_headers, "If-Match": '"0"'})
        assert ok.status_code == 200 and ok.json() == {"state": "confirmed", "work_id": "w-ifmatch"}
        # Lookup-only with mismatched If-Match -> 422 (no lookup call)
        calls_before = len(calls)
        assert client.post(url, json=body, headers={**base_headers, "If-Match": '"9"', "Analytics-Lookup-Only": "true"}).status_code == 422
        assert len(calls) == calls_before
        # Lookup-only with matching original If-Match recovers receipt
        rec = client.post(url, json=body, headers={**base_headers, "If-Match": '"0"', "Analytics-Lookup-Only": "true"})
        assert rec.status_code == 200 and rec.json() == {"state": "confirmed", "work_id": "w-ifmatch"}
        # Omitting expected_version in body while providing If-Match header merges cleanly
        no_ver_body = {k: v for k, v in body.items() if k != "expected_version"}
        ok_hdr = client.post(url, json=no_ver_body, headers={**base_headers, "If-Match": '"0"'})
        assert ok_hdr.status_code == 200 and ok_hdr.json() == {"state": "confirmed", "work_id": "w-ifmatch"}
        assert len(writes) == 1


def test_v4_published_if_match_backward_compatible_and_rejects_mismatch(connected):
    """F3: v4_published allows omitting If-Match for compatibility but rejects malformed or mismatched If-Match."""
    client, payload, _facts, target = connected
    # Missing If-Match still works on v4_published
    assert client.post(SUBMIT, json=payload, headers={**AUTH, "If-Match": 'W/"1"'}).status_code == 422
    assert client.post(SUBMIT, json=payload, headers={**AUTH, "If-Match": '"99"'}).status_code == 422
    assert not target.writes
    ok = client.post(SUBMIT, json=payload, headers=AUTH)
    assert ok.status_code == 200 and ok.json()["state"] == "confirmed"
    assert len(target.writes) == 1
