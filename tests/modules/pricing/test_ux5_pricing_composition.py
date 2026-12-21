"""In-process M02 host. Only identity, upstream originals and the clock are synthetic."""
from concurrent.futures import ThreadPoolExecutor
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
    ACCEPT, CHECKER, CREATE, END, QUOTE, REVIEW, REVISE, SALES, START, TERMS, counts,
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
def client(runtime, ports):
    compose_pricing(runtime, **ports)
    with TestClient(create_app(runtime)) as client:
        yield client


def create(client, cmd=CREATE_CASE):
    return client.post(quote.URL, headers=quote.headers("sales", cmd), json=cmd.payload)


@pytest.mark.parametrize(("port", "method", "code"), [
    ("authenticator", "authenticate", "PRICING_AUTHENTICATOR_UNAVAILABLE"),
    ("quote_repository", "read", "QUOTE_PERSISTENCE_UNAVAILABLE"),
    ("quote_repository", "write", "QUOTE_PERSISTENCE_UNAVAILABLE"),
    *(("quote_authority", name, "QUOTE_AUTHORITY_UNAVAILABLE")
      for name in ("scope", "fixed_terms", "current_policy", "verified_review", "verified_receipt")),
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


@pytest.mark.parametrize("factory", [create_quote_router, create_assessment_router])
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
