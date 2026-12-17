"""UC-13-C/E. Exercise the HTTP boundary with DEV-3's file store and synthetic originals."""
from contextlib import closing
from dataclasses import replace
import json
import sqlite3
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from modules.pricing.http import create_quote_router
from test_ux5_quote_commands import (
    ACCEPT, ADAPTER, CHECKER, CREATE, END, OPS, QUOTE, REVIEW, REVISE, SALES, counts,
    approved as approved, draft as draft, path as path, service as service, sources as sources,
)


URL = f"/api/v1/pricing/quotes/{QUOTE}"
DECISIONS = URL + "/decisions"
RECEIPTS = URL + "/receipts"
PREVIEW = URL + "/preview"
ACCEPTANCE = URL + "/acceptance"
REVISIONS = URL + "/revisions"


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


def test_missing_composition_fails_closed(issuer, path, approved):
    with TestClient(isolated_app(issuer, None)) as client:
        reject(client, path, "GET", PREVIEW, 401, "AUTHENTICATION_REQUIRED")
        reject(client, path, "GET", PREVIEW, 503, "QUOTE_AUTHORITY_UNAVAILABLE",
               headers={"Authorization": "ops"})
        reject(client, path, "POST", RECEIPTS, 503, "QUOTE_AUTHORITY_UNAVAILABLE",
               headers=headers("adapter", ACCEPT), json=ACCEPT.payload)


def test_only_authenticated_roles_and_originals_authorize(client, issuer, path, sources, draft):
    h = headers("checker", REVIEW)
    reject(client, path, "POST", DECISIONS, 401, "AUTHENTICATION_REQUIRED",
           headers=[*h.items(), ("authorization", "sales")], json=REVIEW.payload)
    reject(client, path, "POST", DECISIONS, 400, "UNTRUSTED_TENANT_HEADER",
           headers={**h, "X-Tenant-Id": str(CHECKER.tenant_id)}, json=REVIEW.payload)
    reject(client, path, "POST", DECISIONS, 403, "QUOTE_ACCESS_DENIED",
           headers={**headers("sales", REVIEW), "X-Actor-Id": str(CHECKER.actor_id),
                    "X-Role": "sales_supervisor", "X-Verified": "true"}, json=REVIEW.payload)
    issuer._principals["maker"] = replace(SALES, roles=CHECKER.roles)
    reject(client, path, "POST", DECISIONS, 403, "QUOTE_MAKER_CANNOT_REVIEW",
           headers=headers("maker", REVIEW), json=REVIEW.payload)
    sources.reviews.clear()
    reject(client, path, "POST", DECISIONS, 403, "QUOTE_REVIEW_UNVERIFIED",
           headers={**h, "X-Verified": "true"}, json=REVIEW.payload)


def test_service_identity_and_verified_receipt_are_both_required(client, issuer, path, sources, approved):
    issuer._principals["human"] = replace(ADAPTER, actor_type="human")
    reject(client, path, "POST", RECEIPTS, 403, "QUOTE_ACCESS_DENIED",
           headers=headers("human", ACCEPT), json=ACCEPT.payload)
    sources.receipts.clear()
    reject(client, path, "POST", RECEIPTS, 403, "QUOTE_RECEIPT_UNVERIFIED",
           headers={**headers("adapter", ACCEPT), "X-Verified": "true"}, json=ACCEPT.payload)


@pytest.mark.parametrize(("url", "who", "grant"), [
    (URL, "sales", "read_quote"), (URL + "?version=1", "checker", "read_quote"),
    (PREVIEW, "ops", "preview_quote"), (ACCEPTANCE, "ops", "check_accepted_quote"),
])
def test_reads_recheck_scope_and_identity(client, issuer, path, sources, approved, url, who, grant):
    h = {"Authorization": who}
    if url == ACCEPTANCE:
        h["If-Match"] = '"2"'
    reject(client, path, "GET", url, 401, "AUTHENTICATION_REQUIRED")
    original = issuer._principals[who]
    issuer._principals[who] = replace(original, tenant_id=uuid4())
    reject(client, path, "GET", url, 404, "QUOTE_NOT_FOUND", headers=h)
    issuer._principals[who] = replace(original, enabled=False)
    reject(client, path, "GET", url, 403, "QUOTE_ACCESS_DENIED", headers=h)
    issuer._principals[who] = original
    sources.denied.add(grant)
    reject(client, path, "GET", url, 404, "QUOTE_NOT_FOUND", headers=h)


def test_replayed_commands_require_current_grant_and_assignment(client, path, sources, approved):
    sources.denied.add("decide_quote")
    reject(client, path, "POST", DECISIONS, 404, "QUOTE_NOT_FOUND",
           headers=headers("checker", REVIEW), json=REVIEW.payload)
    sources.binding = replace(sources.binding, owner_actor_id=uuid4())
    reject(client, path, "POST", URL, 403, "QUOTE_ACCESS_DENIED",
           headers=headers("sales", CREATE), json=CREATE.payload)


def test_preconditions_are_single_strong_and_bounded_before_dispatch(client, path, service):
    with patch.object(service, "execute", wraps=service.execute) as execute:
        h = headers("sales", CREATE)
        for field in ("If-Match", "Idempotency-Key"):
            reject(client, path, "POST", URL, 428, "QUOTE_PRECONDITION_REQUIRED",
                   headers={k: v for k, v in h.items() if k != field}, json=CREATE.payload)
            reject(client, path, "POST", URL, 422, "INVALID_QUOTE_PRECONDITION",
                   headers=[*h.items(), (field.lower(), h[field])], json=CREATE.payload)
        for key in ("", "1234567", "a" * 129, "bad key!", "a1234567,b1234567"):
            reject(client, path, "POST", URL, 422, "INVALID_QUOTE_PRECONDITION",
                   headers={**h, "Idempotency-Key": key}, json=CREATE.payload)
        reject(client, path, "POST", URL, 422, "INVALID_QUOTE_VERSION",
               headers={**h, "If-Match": '"1"'}, json=CREATE.payload)
        for tag in ('"0"', "1", 'W/"1"', '"01"', "*", '"-1"', '"1","2"', '"2147483648"', '"' + "9"*5000 + '"'):
            reject(client, path, "POST", DECISIONS, 422, "INVALID_QUOTE_VERSION",
                   headers={**headers("checker", REVIEW), "If-Match": tag}, json=REVIEW.payload)
        for url in (URL + "?actor=sales", URL.replace(str(QUOTE), "invalid")):
            reject(client, path, "POST", url, 422, "INVALID_QUOTE_REFERENCE", headers=h, json=CREATE.payload)
        execute.assert_not_called()


def test_malformed_json_and_media_never_reach_execute(client, path, service):
    h = headers("checker", REVIEW)
    with patch.object(service, "execute", wraps=service.execute) as execute:
        for raw in (b"", b"{", b"\xff", b"null", b"[]", b"42", b"{}", b'{"evidence_id":NaN}',
                    b'{"evidence_id":"x","evidence_id":"review"}', b'{"evidence_id":"\\ud800"}',
                    b'{"evidence_id":"review"}' + b" " * 1024):
            reject(client, path, "POST", DECISIONS, 422, "INVALID_QUOTE_REFERENCES",
                   content=raw, headers={**h, "Content-Type": "application/json"})
        for media in ([], [("Content-Type", "text/plain")], [("Content-Type", "application/json")] * 2):
            reject(client, path, "POST", DECISIONS, 415, "QUOTE_JSON_REQUIRED",
                   content=json.dumps(REVIEW.payload), headers=[*h.items(), *media])
        execute.assert_not_called()


def test_closed_reference_sets_before_dispatch(client, path, service):
    with patch.object(service, "execute", wraps=service.execute) as execute:
        for url, cmd, who in ((URL, CREATE, "sales"), (DECISIONS, REVIEW, "checker"),
                              (RECEIPTS, ACCEPT, "adapter"), (REVISIONS, REVISE, "sales")):
            for key in cmd.payload:
                for ref in (False, 1, None, [], {}, "", " padded", "a\nb", "x" * 129):
                    reject(client, path, "POST", url, 422, "INVALID_QUOTE_REFERENCES",
                           headers=headers(who, cmd), json={**cmd.payload, key: ref})
                reject(client, path, "POST", url, 422, "INVALID_QUOTE_REFERENCES",
                       headers=headers(who, cmd), json={k: v for k, v in cmd.payload.items() if k != key})
            for key in ("role", "tenant_id", "actor_id", "version", "verified", "amount", "outcome", "action"):
                reject(client, path, "POST", url, 422, "INVALID_QUOTE_REFERENCES",
                       headers=headers(who, cmd), json={**cmd.payload, key: "private-content"})
        execute.assert_not_called()


def test_read_parameters_never_select_an_unrequested_version(client, path, approved):
    for version in ("", "0", "-1", "01", "1.0", "2147483648"):
        reject(client, path, "GET", URL + "?version=" + version, 422, "INVALID_QUOTE_VERSION",
               headers={"Authorization": "sales"})
    for url in (URL + "?version=1&version=2", URL + "?tenant_id=other", PREVIEW + "?version=1",
                ACCEPTANCE + "?version=2"):
        reject(client, path, "GET", url, 422, "INVALID_QUOTE_REFERENCE", headers={"Authorization": "ops"})
    reject(client, path, "GET", ACCEPTANCE, 428, "QUOTE_PRECONDITION_REQUIRED",
           headers={"Authorization": "ops"})
    reject(client, path, "GET", ACCEPTANCE, 412, "STALE_AGGREGATE_VERSION",
           headers={"Authorization": "ops", "If-Match": '"1"'})
    reject(client, path, "GET", PREVIEW, 422, "INVALID_QUOTE_REFERENCE",
           headers={"Authorization": "ops"}, json={"verified": True})
