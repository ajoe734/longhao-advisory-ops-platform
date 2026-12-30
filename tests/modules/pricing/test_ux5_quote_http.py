"""UC-13-C/E. Exercise the HTTP boundary with DEV-3's file store and synthetic originals."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
import json
import sqlite3
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.pricing.http import create_quote_router
from modules.pricing.quotes import VerifiedReceipt, VerifiedReview
from qa.test_ux_v4_subscriptions import platform as subscription_platform
from test_ux5_quote_commands import (
    ACCEPT, ADAPTER, CHECKER, CREATE, END, OPS, QUOTE, REVIEW, REVISE, SALES, START, counts,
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


# The platform has no pricing route of its own until pricing-host.patch mounts the closed ones.
UNMOUNTED = 401 if hasattr(PlatformRuntime, "pricing_sources") else 404


def mount(app, *routers):
    """Serve these routes first. With pricing-host.patch, create_app already mounted the closed ones."""
    before = len(app.router.routes)
    for router in routers:
        app.include_router(router, prefix="/api/v1")
    app.router.routes[:] = app.router.routes[before:] + app.router.routes[:before]


def isolated_app(issuer, commands):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=issuer,
                                        discover_modules=False)
    app = create_app(runtime)
    mount(app, create_quote_router(runtime.authenticator, commands))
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


def reject(client, path, method, url, status, code, *, clarification=False, **kwargs):
    before = snapshot(path)
    response = client.request(method, url, **kwargs)
    if clarification:
        after = snapshot(path)
        assert after[:3] == before[:3]
        assert after[3][:-1] == before[3] and after[4][:-1] == before[4]
        assert json.loads(after[3][-1][4])["action"] == "record_clarification"
        assert after[4][-1][4] == "pricing.clarification"
    else:
        assert snapshot(path) == before
    assert response.status_code == status, response.text
    assert response.json().get("code") == code, response.text
    assert response.headers["cache-control"] == "no-store"
    assert "internal cost floor" not in response.text
    return response


def test_authentication_precedes_malformed_body(client, path):
    reject(client, path, "POST", URL, 401, "AUTHENTICATION_REQUIRED", content=b"{")
    reject(client, path, "POST", URL, 401, "AUTHENTICATION_REQUIRED",
           headers={**headers("unknown", CREATE), "X-Role": "sales", "X-Actor-Id": str(SALES.actor_id)},
           json=CREATE.payload)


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
    reject(client, path, "POST", RECEIPTS, 409, "QUOTE_DECISION_INVALID", clarification=late,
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


def test_key_binds_actor_and_version_before_cas(client, path, issuer, approved):
    issuer._principals["other"] = replace(CHECKER, actor_id=uuid4())
    for who, version in (("other", 1), ("checker", 2)):
        reject(client, path, "POST", DECISIONS, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT",
               headers=headers(who, replace(REVIEW, expected_version=version)), json=REVIEW.payload)


def test_missing_grant_or_terms_cannot_create_a_quote(client, path, sources):
    h = headers("sales", CREATE)
    sources.denied.add("create_quote")
    reject(client, path, "POST", URL, 404, "QUOTE_NOT_FOUND", headers=h, json=CREATE.payload)
    sources.denied.clear()
    sources.terms.clear()
    reject(client, path, "POST", URL, 422, "QUOTE_TERMS_UNAVAILABLE", headers=h, json=CREATE.payload)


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
        for tag in ('"0"', "1", 'W/"1"', '"01"', "*", '"-1"', '"1","2"', '"2147483648"', '"' + "9" * 5000 + '"'):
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
                response = reject(client, path, "POST", url, 422, "INVALID_QUOTE_REFERENCES",
                                  headers=headers(who, cmd), json={**cmd.payload, key: "private-content"})
                assert "private-content" not in response.text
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
    for url, who in ((URL, "sales"), (PREVIEW, "ops"), (ACCEPTANCE, "ops")):
        reject(client, path, "GET", url, 422, "INVALID_QUOTE_REFERENCE",
               headers={"Authorization": who}, json={"verified": True})


def check_acceptance(client, version, status):
    response = client.get(ACCEPTANCE, headers={"Authorization": "ops", "If-Match": f'"{version}"'})
    assert response.status_code == 200, response.text
    assert response.headers["etag"] == f'"{version}"'
    assert response.json() == {"quote_id": str(QUOTE), "version": version, "status": status,
                               "accepted": status == "accepted",
                               **({"application_conditions": ["application"], "contract_impact": "no_application"}
                                  if status == "accepted" else {})}


def test_internal_and_preview_projections_are_separate(client, path, service, sources, approved):
    before = snapshot(path)
    internal = client.get(URL, headers={"Authorization": "sales"})
    assert internal.headers["etag"] == '"2"'
    assert internal.json()["reason"] == "internal cost floor"
    reject(client, path, "GET", URL, 403, "QUOTE_ACCESS_DENIED", headers={"Authorization": "ops"})
    reject(client, path, "GET", PREVIEW, 403, "QUOTE_ACCESS_DENIED", headers={"Authorization": "sales"})
    response = client.get(PREVIEW, headers={"Authorization": "ops"})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert "etag" not in response.headers
    assert response.json() == service.preview(OPS, QUOTE)
    assert response.json().keys() == {
        "customer_id", "quote_id", "version", "service_code", "service_scope", "fixed_price", "billing_interval",
        "relationship", "service_start", "service_end", "start_condition", "withdrawal_condition",
        "valid_from", "valid_until",
    }
    assert response.json()["fixed_price"] == {"amount": "1200.00", "currency": "TWD"}
    assert response.json()["version"] == 1
    for private in ("internal cost floor", "synthetic-band", approved.snapshot.digest, str(CHECKER.actor_id)):
        assert private not in response.text
    check_acceptance(client, 2, "awaiting_customer")
    sources.policy = None
    reject(client, path, "GET", PREVIEW, 409, "QUOTE_PREVIEW_UNAVAILABLE", headers={"Authorization": "ops"})
    assert snapshot(path) == before


def test_return_and_revision_preserve_authorized_history(client, sources, path, draft):
    sources.reviews["review"] = replace(sources.reviews["review"], action="return", reason="capacity")
    returned = client.post(DECISIONS, headers=headers("checker", REVIEW), json=REVIEW.payload)
    assert returned.json()["status"] == "returned"
    reject(client, path, "GET", PREVIEW, 409, "QUOTE_PREVIEW_UNAVAILABLE", headers={"Authorization": "ops"})
    cmd = replace(REVISE, expected_version=2)
    revised = client.post(REVISIONS, headers=headers("sales", cmd), json=cmd.payload)
    assert revised.status_code == 200 and revised.headers["etag"] == '"3"'
    assert revised.json()["number"] == 2 and revised.json()["digest"] != draft.snapshot.digest
    assert revised.json()["status"] == "pending_approval"
    history = client.get(URL + "?version=2", headers={"Authorization": "checker"})
    assert history.headers["etag"] == '"2"' and history.json()["reason"] == "capacity"
    assert client.get(URL, headers={"Authorization": "checker"}).json()["reason"] is None
    assert counts(path) == (1, 3, 3, 3, 3)


def test_unknown_lookup_replay_and_expiry_do_not_confer_consent(client, path, sources, approved):
    sources.receipts["unknown"] = replace(sources.receipts["accept"], evidence_id="unknown", outcome="unknown")
    unknown = client.post(RECEIPTS, headers=headers("adapter", ACCEPT), json={"evidence_id": "unknown"})
    assert unknown.json()["status"] == "unknown"
    check_acceptance(client, 3, "unknown")
    current = replace(ACCEPT, expected_version=3, idempotency_key=str(uuid4()))
    h = headers("adapter", current)
    response = client.post(RECEIPTS, headers=h, json=current.payload)
    assert response.json()["status"] == "accepted"
    check_acceptance(client, 4, "accepted")
    before = snapshot(path)
    sources.now = END
    check_acceptance(client, 4, "expired")
    replay = client.post(RECEIPTS, headers=h, json=current.payload)
    assert replay.json() == response.json() and replay.headers["idempotency-replayed"] == "true"
    check_acceptance(client, 4, "expired")
    assert snapshot(path) == before


@pytest.mark.parametrize("same_key", [False, True])
def test_competing_decisions_commit_once(client, path, draft, same_key):
    barrier = Barrier(2)

    def decide(key):
        barrier.wait(timeout=5)
        return client.post(DECISIONS, headers={**headers("checker", REVIEW), "Idempotency-Key": key},
                           json=REVIEW.payload)

    with ThreadPoolExecutor(2) as pool:
        key = REVIEW.idempotency_key
        replies = list(pool.map(decide, (key, key if same_key else str(uuid4()))))
    if same_key:
        assert all(r.status_code == 200 for r in replies)
        assert {r.headers["idempotency-replayed"] for r in replies} == {"false", "true"}
        assert replies[0].json() == replies[1].json()
    else:
        assert sorted(r.status_code for r in replies) == [200, 412]
        assert next(r for r in replies if r.status_code == 412).json()["code"] == "STALE_AGGREGATE_VERSION"
    assert counts(path) == (1, 2, 2, 2, 2)


def test_full_http_flow_keeps_original_contract_and_subscription_unchanged(
    subscription_platform, service, sources, path,
):
    demo, _, _, active = subscription_platform
    world, client = demo.world, demo.client
    subscriptions = world.service("M02", "subscriptions")
    # This app and all seeded module repositories are scoped to one test.
    assert client.get(URL).status_code == UNMOUNTED
    mount(client.app, create_quote_router(client.app.state.runtime.authenticator, service))

    def records():
        return (tuple(world.modules[m].repository.snapshot() for m in ("M01", "M02", "M10", "M12", "M14")),
                deepcopy((subscriptions.requests, subscriptions.records, world.events, world.failures)))

    before = records()
    contract = active["contract_id"]
    assert before[0][1].contracts[(world.tenant_id, contract)].status == "effective"
    assert any(e.contract_id == contract and e.status == "active" for e in before[0][1].entitlements.values())
    sales, checker, ops, adapter = (PERSONAS_BY_KEY[k] for k in (
        "sales", "sales-supervisor", "contract-operator", "legendflow-adapter",
    ))
    sources.binding = replace(sources.binding, tenant_id=world.tenant_id, customer_id=active["customer_id"],
                              preceding_contract_id=contract, owner_actor_id=sales.principal().actor_id)
    sources.policy = replace(sources.policy, tenant_id=world.tenant_id)

    def post(url, actor, cmd):
        supplied = str(uuid4())
        response = client.post(url, headers={**headers(actor.authorization, cmd), "X-Correlation-Id": supplied},
                               json=cmd.payload)
        assert response.status_code == (201 if cmd == CREATE else 200), response.text
        assert response.headers["idempotency-replayed"] == "false"
        correlation = response.headers["x-correlation-id"]
        assert correlation != supplied
        with closing(sqlite3.connect(path)) as db:
            audit = json.loads(db.execute("SELECT record FROM quote_audit ORDER BY sequence DESC LIMIT 1").fetchone()[0])
            event = db.execute("SELECT correlation_id,version FROM quote_outbox WHERE correlation_id=?",
                               (correlation,)).fetchone()
        assert audit["action"] == cmd.name and audit["actor_id"] == str(actor.principal().actor_id)
        assert audit["correlation_id"] == correlation
        assert event == (correlation, response.json()["version"])
        assert records() == before
        return response.json()

    created = post(URL, sales, CREATE)
    assert created["status"] == "pending_approval"
    sources.reviews["review"] = VerifiedReview(
        quote_digest=created["digest"], evidence_id="review", actor_id=str(checker.principal().actor_id),
        authority_ref="synthetic-band", action="approve", decided_at=START,
    )
    assert post(DECISIONS, checker, REVIEW)["status"] == "awaiting_customer"
    assert client.get(PREVIEW, headers={"Authorization": ops.authorization}).status_code == 200
    reject(client, path, "POST", RECEIPTS, 403, "QUOTE_RECEIPT_UNVERIFIED",
           headers=headers(adapter.authorization, ACCEPT), json=ACCEPT.payload)
    assert records() == before
    sources.receipts["accept"] = VerifiedReceipt(
        tenant_id=world.tenant_id, customer_id=active["customer_id"], quote_digest=created["digest"],
        approval_id="review", evidence_id="accept", outcome="accepted", occurred_at=START,
    )
    accepted = post(RECEIPTS, adapter, ACCEPT)
    assert accepted["status"] == "accepted"
    replay = client.post(RECEIPTS, headers=headers(adapter.authorization, ACCEPT), json=ACCEPT.payload)
    assert replay.headers["idempotency-replayed"] == "true" and replay.json() == accepted
    assert counts(path) == (1, 3, 3, 3, 3)
    assert records() == before
