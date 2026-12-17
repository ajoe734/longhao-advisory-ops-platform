"""UC-13-C/E. Exercise the HTTP boundary with DEV-3's file store and synthetic originals."""
from contextlib import closing
from dataclasses import replace
import json
import sqlite3
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from modules.pricing.http import create_quote_router
from test_ux5_quote_commands import (
    ACCEPT, ADAPTER, CHECKER, CREATE, END, OPS, QUOTE, REVIEW, SALES, counts,
    approved as approved, draft as draft, path as path, service as service, sources as sources,
)


URL = f"/api/v1/pricing/quotes/{QUOTE}"
DECISIONS = URL + "/decisions"
RECEIPTS = URL + "/receipts"


def snapshot(path):
    with closing(sqlite3.connect(path)) as db:
        return tuple(db.execute(f"SELECT * FROM quote_{name} ORDER BY rowid").fetchall()
                     for name in ("head", "history", "command", "audit", "outbox"))


def headers(who, cmd):
    return {"Authorization": who, "If-Match": f'"{cmd.expected_version}"',
            "Idempotency-Key": cmd.idempotency_key}


def isolated_app(issuer, commands):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=issuer,
                                        discover_modules=False)
    app = create_app(runtime)
    app.include_router(create_quote_router(runtime.authenticator, commands), prefix="/api/v1")
    return app


@pytest.fixture
def issuer():
    auth = SyntheticAuthenticator()
    auth._principals = {"sales": SALES, "checker": CHECKER, "ops": OPS, "adapter": ADAPTER}
    return auth


@pytest.fixture
def client(issuer, service):
    with TestClient(isolated_app(issuer, service)) as client:
        yield client


def reject(client, path, method, url, status, code, **kwargs):
    before = snapshot(path)
    response = client.request(method, url, **kwargs)
    assert snapshot(path) == before
    assert response.status_code == status, response.text
    assert response.json().get("code") == code, response.text
    assert response.headers["cache-control"] == "no-store"
    assert "internal cost floor" not in response.text
    return response


def test_authentication_precedes_malformed_body(client, path):
    reject(client, path, "POST", URL, 401, "AUTHENTICATION_REQUIRED", content=b"{")


def test_same_actor_in_another_tenant_cannot_decide(client, issuer, path, draft):
    issuer._principals["checker"] = replace(CHECKER, tenant_id=uuid4())
    reject(client, path, "POST", DECISIONS, 404, "QUOTE_NOT_FOUND",
           headers=headers("checker", REVIEW), json=REVIEW.payload)


def test_current_principal_required_even_for_replay(client, issuer, path, approved):
    issuer._principals["checker"] = replace(CHECKER, roles=frozenset({"sales"}))
    reject(client, path, "POST", DECISIONS, 403, "QUOTE_ACCESS_DENIED",
           headers={**headers("checker", REVIEW), "X-Roles": "sales_supervisor"}, json=REVIEW.payload)


def test_claimed_verification_cannot_replace_evidence(client, path, approved):
    reject(client, path, "POST", RECEIPTS, 422, "INVALID_QUOTE_REFERENCES",
           headers=headers("adapter", ACCEPT), json={**ACCEPT.payload, "verified": True})


def test_stale_aggregate_cannot_accept(client, path, approved):
    reject(client, path, "POST", RECEIPTS, 412, "STALE_AGGREGATE_VERSION",
           headers=headers("adapter", replace(ACCEPT, expected_version=1)), json=ACCEPT.payload)


@pytest.mark.parametrize("late", [False, True], ids=["wrong-digest", "expired"])
def test_verified_receipt_must_match_current_terms(client, sources, path, approved, late):
    if late:
        sources.now = END
    else:
        sources.receipts["accept"] = replace(sources.receipts["accept"], quote_digest="0" * 64)
    reject(client, path, "POST", RECEIPTS, 409, "QUOTE_DECISION_INVALID",
           headers=headers("adapter", ACCEPT), json=ACCEPT.payload)


def test_replay_returns_original_and_rejects_changed_references(client, path, approved):
    before = snapshot(path)
    response = client.post(URL, headers=headers("sales", CREATE), json=CREATE.payload)
    assert response.status_code == 201, response.text
    assert response.headers["idempotency-replayed"] == "true"
    assert response.headers["etag"] == '"1"'
    assert response.json()["status"] == "pending_approval"
    assert snapshot(path) == before
    reject(client, path, "POST", URL, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT",
           headers=headers("sales", CREATE), json={**CREATE.payload, "terms_ref": "terms-2"})
