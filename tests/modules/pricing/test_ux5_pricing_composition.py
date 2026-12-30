"""In-process M02 host with synthetic identity, originals, clock and connection failure."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from fastapi import APIRouter
from fastapi.testclient import TestClient
import psycopg
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.pricing.assessment_http import create_assessment_router
from modules.pricing.composition import compose_pricing
from modules.pricing.http import create_quote_router
from modules.pricing.postgres_repository import PostgresQuoteRepository
from modules.pricing.quotes import VerifiedReceipt, VerifiedReview
from modules.pricing.repository import SQLiteQuoteRepository
from test_ux5_assessment_authority import (
    CASE, GRANT, REF, SNAPSHOT, authority as authority, source as source,
)
import test_ux5_assessment_http as assessment
from test_ux5_quote_commands import (
    ACCEPT, CHECKER, CREATE, END, QUOTE, REVIEW, REVISE, SALES, START, TERMS, counts, uc04,
    path as path, sources as sources,
)
import test_ux5_quote_http as quote
from test_ux5_quote_http import issuer as issuer
from test_ux5_quote_persistence import SyntheticChain


CREATE_CASE = replace(CREATE, payload={"opportunity_id": str(CASE), "terms_ref": "terms-1"})
READ = {**assessment.HEADERS, "Authorization": "sales"}


@pytest.fixture
def runtime(issuer):
    return PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=issuer,
                                     discover_modules=False)


@pytest.fixture
def ports(path, sources, authority, source):
    sources.binding = replace(sources.binding, opportunity_id=str(CASE), customer_id=str(REF.customer_id))
    return dict(quote_authority=sources, quote_repository=SQLiteQuoteRepository(path),
                assessment_authority=authority, assessment_source=source, clock=lambda: sources.now)


@pytest.fixture
def client(runtime, ports, sources):
    compose_pricing(runtime, **ports, application_progress=uc04(sources))
    with TestClient(create_app(runtime)) as client:
        yield client


def create(client, cmd=CREATE_CASE):
    return client.post(quote.URL, headers=quote.headers("sales", cmd), json=cmd.payload)


@pytest.mark.parametrize(("port", "method", "code"), [
    ("authenticator", "authenticate", "PRICING_AUTHENTICATOR_UNAVAILABLE"),
    ("quote_repository", "read", "QUOTE_PERSISTENCE_UNAVAILABLE"),
    ("quote_repository", "write", "QUOTE_PERSISTENCE_UNAVAILABLE"),
    *(("quote_authority", name, "QUOTE_AUTHORITY_UNAVAILABLE")
      for name in ("scope", "fixed_terms", "current_policy", "plan", "verified_review", "verified_receipt")),
    ("assessment_authority", "current", "ASSESSMENT_AUTHORITY_UNAVAILABLE"),
    ("assessment_source", "load", "ASSESSMENT_AUTHORITY_UNAVAILABLE"),
])
def test_missing_or_incomplete_port_leaves_host_unchanged(runtime, ports, path, port, method, code):
    runtime.include_router(APIRouter(prefix="/other"))
    before = runtime.routers.copy()
    target = runtime.authenticator if port == "authenticator" else ports[port]
    for missing in (True, False):
        if missing:
            fault = patch.object(runtime, port, None) if port == "authenticator" else patch.dict(ports, {port: None})
        else:
            fault = patch.object(target, method, False)
        with fault, pytest.raises(PlatformError) as error:
            compose_pricing(runtime, **ports)
        assert (error.value.status, error.value.code) == (503, code)
        assert runtime.routers == before
    compose_pricing(runtime, **ports)
    assert runtime.routers[:-1] == before
    assert counts(path) == (0, 0, 0, 0, 0)


def test_async_source_cannot_be_used_by_the_synchronous_reader(runtime, ports):
    class AsyncSource:
        async def load(self, ref):
            return None

    ports["assessment_source"] = AsyncSource()
    with pytest.raises(PlatformError, match="ASSESSMENT_AUTHORITY_UNAVAILABLE"):
        compose_pricing(runtime, **ports)
    assert not runtime.routers


def test_failed_install_can_retry_without_partial_mount(runtime, ports):
    runtime.include_router(APIRouter(prefix="/other"))
    before = runtime.routers.copy()
    install = runtime.include_router

    def fail_after_append(router):
        install(router)
        with pytest.raises(PlatformError, match="PRICING_ALREADY_CONFIGURED"):
            compose_pricing(runtime, **ports)
        raise RuntimeError("synthetic host failure")

    with pytest.raises(PlatformError, match="PRICING_CONFIGURATION_INVALID"):
        compose_pricing(runtime, **{**ports, "clock": None})
    with patch.object(runtime, "include_router", fail_after_append), pytest.raises(RuntimeError, match="host failure"):
        compose_pricing(runtime, **ports)
    assert runtime.routers == before
    compose_pricing(runtime, **ports)
    assert runtime.routers[:-1] == before
    with TestClient(create_app(runtime)) as client:
        assert create(client).status_code == 201
        assert assessment.get(client, headers=READ)["kind"] == "authorized"


@pytest.mark.parametrize("factory", [create_quote_router, create_assessment_router, lambda *_: APIRouter(prefix="/pricing/plans")])
def test_existing_manual_router_cannot_be_shadowed(runtime, ports, factory):
    original = factory(runtime.authenticator, None)
    runtime.include_router(original)
    with pytest.raises(PlatformError, match="PRICING_ALREADY_CONFIGURED"):
        compose_pricing(runtime, **ports)
    assert runtime.routers == [original]


def test_concurrent_and_repeated_composition_preserves_first_binding(runtime, ports, path, tmp_path):
    start = Barrier(2)

    def install(_):
        start.wait(timeout=5)
        try:
            compose_pricing(runtime, **ports)
            return "installed"
        except PlatformError as error:
            return error.code

    with patch.object(runtime, "include_router", wraps=runtime.include_router) as register:
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(install, range(2))) == ["PRICING_ALREADY_CONFIGURED", "installed"]
        before = runtime.routers.copy()
        other = tmp_path / "other.sqlite3"
        with pytest.raises(PlatformError, match="PRICING_ALREADY_CONFIGURED"):
            compose_pricing(runtime, **{**ports, "quote_repository": SQLiteQuoteRepository(other)})
        register.assert_called_once()
    assert len(before) == 1 and runtime.routers == before
    with TestClient(create_app(runtime)) as client:
        assert create(client).status_code == 201
        assert assessment.get(client, headers=READ)["kind"] == "authorized"
    assert counts(path) == (1, 1, 1, 1, 1)
    assert counts(other) == (0, 0, 0, 0, 0)


def test_both_routers_use_runtime_identity_and_injected_originals(runtime, ports, path, authority, source):
    ref = replace(REF, source_version="host-snapshot")
    authority.grant = replace(GRANT, ref=ref, identity_scope="host-session")
    source.snapshot = replace(SNAPSHOT, ref=ref, policy_version="host-policy")
    assert runtime.authenticator is not runtime.base_authenticator
    services = compose_pricing(runtime, **ports)
    assert not authority.calls and not source.calls
    with TestClient(create_app(runtime)) as client:
        quote.reject(client, path, "POST", quote.URL, 401, "AUTHENTICATION_REQUIRED", json=CREATE_CASE.payload)
        assessment.reject(client, 401, "AUTHENTICATION_REQUIRED", headers={})
        with patch.object(runtime.authenticator, "authenticate", wraps=runtime.authenticator.authenticate) as auth:
            created = create(client)
            view = assessment.get(client, headers=READ)
            assert [call.args[0].path for call in auth.call_args_list] == [quote.URL, assessment.URL, assessment.URL]
    assert created.status_code == 201 and created.json()["status"] == "pending_approval"
    draft = services.quotes.get(SALES, QUOTE).snapshot
    assert draft.digest == created.json()["digest"] and draft.created_at == START
    assert authority.calls == [(SALES, CASE), (SALES, CASE)] and source.calls == [ref]
    assert view["identity_scope"] == "host-session" and view["source_version"] == "host-snapshot"
    assert view["result"]["policy_version"] == "host-policy"
    assert view["result"]["mode"] == "internal_simulation"


def test_quote_review_preview_receipt_and_revision_use_the_same_store(client, path, sources):
    sources.terms["terms-1"] = replace(TERMS, amount="1789.25")
    created = create(client)
    assert created.status_code == 201
    digest = created.json()["digest"]
    sources.reviews["review"] = VerifiedReview(
        quote_digest=digest, evidence_id="review", actor_id=str(CHECKER.actor_id),
        authority_ref="synthetic-band", action="approve", decided_at=START, reason="internal cost floor",
    )
    decision = client.post(quote.DECISIONS, headers=quote.headers("checker", REVIEW), json=REVIEW.payload)
    assert decision.status_code == 200 and decision.json()["status"] == "awaiting_customer"
    preview = client.get(quote.PREVIEW, headers={"Authorization": "ops"})
    assert preview.json()["fixed_price"] == {"amount": "1789.25", "currency": "TWD"}
    for private in ("internal cost floor", "policy_version", "source_version", "expected_contribution"):
        assert private not in preview.text
    sources.receipts["accept"] = VerifiedReceipt(
        tenant_id=sources.binding.tenant_id, customer_id=str(REF.customer_id), quote_digest=digest,
        approval_id="review", evidence_id="accept", outcome="accepted", occurred_at=START,
    )
    quote.reject(client, path, "POST", quote.RECEIPTS, 412, "STALE_AGGREGATE_VERSION",
                 headers=quote.headers("adapter", replace(ACCEPT, expected_version=1)), json=ACCEPT.payload)
    receipt = client.post(quote.RECEIPTS, headers=quote.headers("adapter", ACCEPT), json=ACCEPT.payload)
    assert receipt.status_code == 200 and receipt.json()["status"] == "accepted"
    quote.check_acceptance(client, 3, "accepted")
    quote.reject(client, path, "POST", quote.REVISIONS, 409, "QUOTE_CHANGE_BLOCKED",
                 headers=quote.headers("sales", REVISE), json=REVISE.payload)
    sources.application_ended = True
    revised = client.post(quote.REVISIONS, headers=quote.headers("sales", REVISE), json=REVISE.payload)
    assert revised.status_code == 200 and revised.json()["number"] == 2
    quote.check_acceptance(client, 4, "pending_approval")
    history = client.get(quote.URL + "?version=3", headers={"Authorization": "sales"})
    assert history.json()["receipts"] == ["accepted"] and history.headers["etag"] == '"3"'
    assert counts(path) == (1, 4, 4, 4, 4)


@pytest.mark.parametrize("same_key", [True, False])
def test_competing_creates_and_replay_commit_one_version(client, path, same_key):
    start = Barrier(2)
    second = CREATE_CASE if same_key else replace(CREATE_CASE, idempotency_key=str(uuid4()))

    def submit(cmd):
        start.wait(timeout=5)
        return create(client, cmd)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(submit, (CREATE_CASE, second)))
    if same_key:
        assert all(r.status_code == 201 for r in responses)
        assert {r.headers["idempotency-replayed"] for r in responses} == {"true", "false"}
        assert responses[0].json() == responses[1].json()
    else:
        assert sorted(r.status_code for r in responses) == [201, 412]
        assert next(r for r in responses if r.status_code == 412).json()["code"] == "STALE_AGGREGATE_VERSION"
    assert counts(path) == (1, 1, 1, 1, 1)
    winner = CREATE_CASE if responses[0].status_code == 201 else second
    quote.reject(client, path, "POST", quote.URL, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT",
                 headers=quote.headers("sales", winner), json={**winner.payload, "terms_ref": "terms-2"})


def test_cross_tenant_and_revoked_access_cannot_read_or_replay(client, path, issuer, sources, source):
    created = create(client)
    assert created.status_code == 201
    assert assessment.get(client, headers=READ)["kind"] == "authorized"
    before = quote.snapshot(path)
    with patch.dict(issuer._principals, sales=replace(SALES, tenant_id=uuid4())):
        quote.reject(client, path, "GET", quote.URL, 404, "QUOTE_NOT_FOUND", headers=READ)
        quote.reject(client, path, "POST", quote.URL, 404, "QUOTE_NOT_FOUND",
                     headers=quote.headers("sales", CREATE_CASE), json=CREATE_CASE.payload)
        assessment.reject(client, 404, "ASSESSMENT_NOT_FOUND", headers=READ)
    with patch.dict(issuer._principals, sales=replace(SALES, enabled=False)):
        quote.reject(client, path, "POST", quote.URL, 403, "QUOTE_ACCESS_DENIED",
                     headers=quote.headers("sales", CREATE_CASE), json=CREATE_CASE.payload)
        assessment.reject(client, 403, "ASSESSMENT_ACCESS_DENIED", headers=READ)
    sources.denied.add("create_quote")
    quote.reject(client, path, "POST", quote.URL, 404, "QUOTE_NOT_FOUND",
                 headers=quote.headers("sales", CREATE_CASE), json=CREATE_CASE.payload)
    sources.denied.clear()
    sources.now = END
    replay = create(client)
    assert replay.headers["idempotency-replayed"] == "true" and replay.json() == created.json()
    assert source.calls == [REF] and quote.snapshot(path) == before


def test_missing_terms_and_authority_outage_never_synthesize_approval(client, path, sources):
    request = dict(headers=quote.headers("sales", CREATE_CASE), json=CREATE_CASE.payload)
    with patch.dict(sources.terms, clear=True):
        quote.reject(client, path, "POST", quote.URL, 422, "QUOTE_TERMS_UNAVAILABLE", **request)
    failure = PlatformError(503, "QUOTE_AUTHORITY_UNAVAILABLE", retryable=True)
    with patch.object(sources, "current_policy", side_effect=failure):
        reply = quote.reject(client, path, "POST", quote.URL, 503, failure.code, **request)
        assert reply.json()["retryable"]
    assert counts(path) == (0, 0, 0, 0, 0)
    sources.policy = None
    assert create(client).json()["status"] == "internal_simulation"
    quote.reject(client, path, "GET", quote.PREVIEW, 409, "QUOTE_PREVIEW_UNAVAILABLE",
                 headers={"Authorization": "ops"})
    assert counts(path) == (1, 1, 1, 1, 1)


def test_disconnected_postgres_never_falls_back_to_local_storage(runtime, ports, path):
    ports["quote_repository"] = PostgresQuoteRepository("dbname=synthetic", audit_chain=SyntheticChain())
    with patch.object(psycopg, "connect", side_effect=psycopg.OperationalError("private-source")) as connect:
        compose_pricing(runtime, **ports)
        connect.assert_not_called()
        with TestClient(create_app(runtime)) as client:
            write = quote.reject(client, path, "POST", quote.URL, 503, "QUOTE_PERSISTENCE_UNAVAILABLE",
                                 headers=quote.headers("sales", CREATE_CASE), json=CREATE_CASE.payload)
            read = quote.reject(client, path, "GET", quote.URL, 503, "QUOTE_PERSISTENCE_UNAVAILABLE", headers=READ)
            assert all(r.json()["retryable"] and "private-source" not in r.text for r in (read, write))
            assert assessment.get(client, headers=READ)["kind"] == "authorized"
        assert connect.call_count == 2
    assert counts(path) == (0, 0, 0, 0, 0)
    assert not runtime.store.audits() and not runtime.store.outbox()


def test_assessment_rechecks_after_load_and_never_writes(client, runtime, ports, path, authority, source):
    assert create(client).status_code == 201
    assert counts(path) == (1, 1, 1, 1, 1)
    before = quote.snapshot(path), runtime.store.audits(), runtime.store.outbox()
    repository = ports["quote_repository"]
    with (patch.object(repository, "write", wraps=repository.write) as write,
          patch.object(repository, "read", wraps=repository.read) as read,
          patch.object(runtime.commands, "execute", wraps=runtime.commands.execute) as execute):
        assert assessment.get(client, headers=READ)["kind"] == "authorized"
        assessment.reject(client, 412, "STALE_ASSESSMENT", headers={**READ, "If-Match": '"read-6"'})
        with patch.object(authority, "current", side_effect=TimeoutError("private-source")):
            assessment.reject(client, 503, "ASSESSMENT_UNAVAILABLE", headers=READ)
        assert source.calls == [REF]
        with patch.object(source, "load", side_effect=TimeoutError("private-source")):
            assert assessment.reject(client, 503, "ASSESSMENT_UNAVAILABLE", headers=READ)["retryable"]
        source.on_load = lambda: setattr(authority, "grant", replace(GRANT, revision="read-8"))
        assessment.reject(client, 412, "STALE_ASSESSMENT", headers=READ)
        authority.grant = GRANT
        source.on_load = lambda: setattr(authority, "grant", None)
        assessment.reject(client, 404, "ASSESSMENT_NOT_FOUND", headers=READ)
        authority.grant = GRANT
        source.on_load = None
        source.snapshot = None
        assert assessment.get(client, headers=READ) == {"kind": "unknown"}
        assert source.calls == [REF] * 4
        read.assert_not_called()
        write.assert_not_called()
        execute.assert_not_called()
    assert (quote.snapshot(path), runtime.store.audits(), runtime.store.outbox()) == before


def test_assessment_alongside_discovered_modules_leaves_subscriptions_unchanged(ports, authority, source):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    persona = PERSONAS_BY_KEY["sales"]
    actor = persona.principal()
    ref = replace(REF, tenant_id=actor.tenant_id)
    authority.grant = replace(GRANT, principal=actor, owner_actor_id=actor.actor_id, ref=ref)
    source.snapshot = replace(SNAPSHOT, ref=ref)
    compose_pricing(runtime, **ports)
    with TestClient(create_app(runtime)) as client:
        world = existing_world(runtime)
        subscriptions = world.service("M02", "subscriptions")

        def records():
            return (tuple(world.modules[m].repository.snapshot() for m in ("M01", "M02", "M10", "M12", "M14")),
                    deepcopy((subscriptions.requests, subscriptions.records, world.events, world.failures)),
                    runtime.store.audits(), runtime.store.outbox())

        before = records()
        headers = {**READ, "Authorization": persona.authorization}
        assert assessment.get(client, headers=headers)["kind"] == "authorized"
        assert records() == before
        authority.grant = None
        assessment.reject(client, 404, "ASSESSMENT_NOT_FOUND", headers=headers)
        assert records() == before


def test_subscription_progress_binds_application_to_identity_and_digest():
    from types import SimpleNamespace
    from modules.pricing.composition import subscription_progress

    calls = []

    def progress(tenant, application, *, customer):
        calls.append((tenant, application, customer))
        return {"application_id": application, "contract_state": None, "application_version": 1,
                "package_version_id": "p", "preceding_contract_id": "k"}

    snapshot = SimpleNamespace(tenant_id="t", customer_id="c", opportunity_id="o", quote_id="q", digest="v1")
    bindings = {("t", "c", "o", "q", "v1"): "app"}
    line = {"service_code": "a", "quantity": 1}
    terms = {"tenant_id": "t", "application_id": "app", "customer_id": "c", "package_version_id": "p",
             "preceding_contract_id": "k", "service_selections": [line]}
    held = {"applied": {**terms, "application_version": 1}, "selected": terms}
    lookup = subscription_progress(lambda *args: bindings.get(args), SimpleNamespace(
        progress=progress, records=lambda tenant, application: (held["applied"], held["selected"])))
    assert lookup(snapshot)["application_id"] == "app"
    assert lookup(snapshot)["service_selections"] == [line]
    # M01 and M02 must hold the same application, in the version the progress was read from.
    for side, change in (("applied", {"service_selections": [line, line]}), ("selected", {"service_selections": []}),
                         ("applied", {"tenant_id": "other"}), ("selected", {"application_id": "other"}),
                         ("applied", {"application_version": True}),
                         ("applied", {"customer_id": "other"}), ("selected", {"customer_id": "other"}),
                         ("applied", {"application_version": 2}), ("applied", {"package_version_id": "q"}),
                         ("selected", {"preceding_contract_id": "other"})):
        kept = held[side]
        held[side] = {**kept, **change}
        with pytest.raises(PlatformError, match="QUOTE_APPLICATION_MISMATCH"):
            lookup(snapshot)
        held[side] = kept
    calls[:] = calls[:1]
    snapshot.digest = "v2"
    assert lookup(snapshot) is None and calls == [("t", "app", "c")]
