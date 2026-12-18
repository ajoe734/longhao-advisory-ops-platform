"""UX5-ATTRIBUTION-DEV-4: raw-byte claim POST and read-only receipt lookup over HTTP.

Public router results and isolated proposal-router results are kept in separate
sections. Synthetic identities only; in-process TestClient, no server started.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import json
from unittest.mock import patch
from uuid import uuid4

import pytest

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")
from fastapi import FastAPI
from fastapi.testclient import TestClient

from conftest import (
    HR_EVIDENCE, NOW, SALES_A, TENANT, seed_customer_with_contract, seed_policy,
)
from modules.ownership_pool.domain import wire_time
from modules.ownership_pool.http import (
    CLAIM_BODY_MAX_BYTES, ROUTES, create_fastapi_router, create_proposed_claim_receipt_router,
)

KEY = "claim_pool_customer:60000000-0000-0000-0000-000000000001"
# Deliberately non-canonical: key order, spacing and trailing newline.
RAW = (
    '{ "reason_code" : "pool_claim",\n  "first_contact_due_at":"2027-01-02T10:30:00+08:00",'
    f'"salesperson_id":"{SALES_A}" }}\n'
).encode()


@pytest.fixture
def entry(m11, supervisor):
    seed_policy(m11["service"], supervisor)
    seed_customer_with_contract(
        m11["consumer"], str(uuid4()), str(uuid4()), starts_at=NOW, ends_at=NOW + timedelta(days=365),
    )
    m11["clock"].advance(minutes=1)
    row, = m11["repository"].snapshot().pool_entries.values()
    return row


@pytest.fixture
def who(sales_a):
    return {"ctx": sales_a}


@pytest.fixture
def public(m11, who):
    app = FastAPI()
    app.include_router(create_fastapi_router(m11["service"], lambda request: who["ctx"]), prefix="/api/v1")
    return TestClient(app)


@pytest.fixture
def proposed(m11, who):
    app = FastAPI()
    app.include_router(create_proposed_claim_receipt_router(m11["service"], lambda request: who["ctx"]), prefix="/api/v1")
    return TestClient(app)


def counts(state):
    return len(state.assignments), len(state.idempotency), len(state.audit_events), len(state.outbox)


def post(client, entry, raw=RAW, headers=None, version=None):
    h = {"Content-Type": "application/json", "Idempotency-Key": KEY, "If-Match": f'"{version or entry.version}"'}
    h.update(headers or {})
    h = {k: v for k, v in h.items() if v is not None}
    return client.post(f"/api/v1/ownership/pool-entries/{entry.id}/claim", content=raw, headers=h)


def get_receipt(client, entry, headers=None, raw=RAW, version=None, entry_id=None):
    h = {
        "X-Original-Customer-Id": entry.customer_id, "X-Original-Idempotency-Key": KEY,
        "X-Original-If-Match": f'"{version or entry.version}"', "X-Original-Body-SHA256": sha256(raw).hexdigest(),
    }
    h.update(headers or {})
    return client.get(f"/api/v1/ownership/pool-entries/{entry_id or entry.id}/claim-receipt", headers=h)


# ---------------------------------------------------------------- public router

def test_public_post_stores_exact_received_bytes(m11, public, entry):
    before = m11["repository"].snapshot()
    response = post(public, entry)
    assert response.status_code == 201, response.text
    after = m11["repository"].snapshot()
    assert counts(after) == tuple(n + 1 for n in counts(before))
    receipt, = [r for r in after.idempotency.values() if r.operation == "claim_pool_customer"]
    assert receipt.claim_evidence.raw_body == RAW  # not json.dumps of the parsed value
    assert receipt.claim_evidence.raw_body != json.dumps(json.loads(RAW)).encode()
    assert receipt.claim_evidence.expected_version == entry.version


def test_public_stream_limit_without_content_length(m11, public, entry):
    # ASGITransport forwards each chunk. Stop at the first byte over the limit.
    raw = RAW.ljust(CLAIM_BODY_MAX_BYTES)

    async def chunks(overflow):
        yield raw[:30]
        yield raw[30:]
        if overflow:
            yield b" "
            pytest.fail("oversized request was drained")

    async def send(overflow):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=public.app), base_url="http://test") as client:
            return await post(client, entry, raw=chunks(overflow))

    before = m11["repository"].snapshot()
    rejected = asyncio.run(send(True))
    assert "content-length" not in rejected.request.headers
    assert rejected.status_code == 413
    assert m11["repository"].snapshot() == before
    accepted = asyncio.run(send(False))
    assert "content-length" not in accepted.request.headers
    assert accepted.status_code == 201
    receipt = m11["repository"].snapshot().idempotency[TENANT, SALES_A, "claim_pool_customer", KEY]
    assert receipt.claim_evidence.raw_body == raw


def test_public_post_replay_with_other_bytes_does_not_replace_original(m11, public, entry):
    assert post(public, entry).status_code == 201
    reformatted = json.dumps(json.loads(RAW)).encode()
    replay = post(public, entry, raw=reformatted)
    assert replay.status_code == 201
    assert replay.headers["Idempotency-Replayed"] == "true"
    receipt, = [r for r in m11["repository"].snapshot().idempotency.values() if r.operation == "claim_pool_customer"]
    assert receipt.claim_evidence.raw_body == RAW


def test_public_routes_do_not_publish_proposed_get(public):
    assert not any(path.endswith("/claim-receipt") for _, path, _ in ROUTES)
    assert "lookup_claim_receipt" not in {op for _, _, op in ROUTES}
    assert not any(p.endswith("/claim-receipt") for p in public.app.openapi()["paths"])
    response = public.get(f"/api/v1/ownership/pool-entries/{uuid4()}/claim-receipt")
    assert response.status_code in {404, 405}


BAD_POSTS = {
    "duplicate_if_match": dict(headers={"If-Match": None}, extra=[("If-Match", '"1"'), ("If-Match", '"1"')]),
    "leading_zero_etag": dict(headers={"If-Match": '"01"'}),
    "weak_etag": dict(headers={"If-Match": 'W/"1"'}),
    "unquoted_etag": dict(headers={"If-Match": "1"}),
    "zero_etag": dict(headers={"If-Match": '"0"'}),
    "duplicate_idempotency_key": dict(headers={"Idempotency-Key": None}, extra=[("Idempotency-Key", KEY), ("Idempotency-Key", KEY)]),
    "text_plain": dict(status=415, headers={"Content-Type": "text/plain"}),
    "form_encoded": dict(status=415, headers={"Content-Type": "application/x-www-form-urlencoded"}),
    "missing_content_type": dict(status=415, headers={"Content-Type": None}),
    "latin1_charset": dict(status=415, headers={"Content-Type": "application/json; charset=latin-1"}),
    "gzip": dict(status=415, headers={"Content-Encoding": "gzip"}),
    "oversize": dict(status=413, raw=b'{"x":"' + b"a" * CLAIM_BODY_MAX_BYTES + b'"}'),
    "invalid_utf8": dict(raw=b'{"salesperson_id":"\xff"}'),
    "utf8_bom": dict(raw=b"\xef\xbb\xbf" + RAW),
    "duplicate_fields": dict(raw=RAW.replace(b'"reason_code"', b'"reason_code":"x","reason_code"', 1)),
    "array_body": dict(raw=b"[]"),
    "empty_body": dict(raw=b""),
    "charset_open_quote_only": dict(status=415, headers={"Content-Type": 'application/json; charset="utf-8'}),
    "charset_close_quote_only": dict(status=415, headers={"Content-Type": 'application/json; charset=utf-8"'}),
    "missing_if_match": dict(status=428, headers={"If-Match": None}),
    "missing_idempotency_key": dict(headers={"Idempotency-Key": None}),
    "empty_idempotency_key": dict(headers={"Idempotency-Key": ""}),
    "huge_etag": dict(headers={"If-Match": '"' + "1" * 4301 + '"'}),
    "nan_constant": dict(raw=RAW.replace(b'"pool_claim"', b"NaN")),
    "infinity_constant": dict(raw=RAW.replace(b'"pool_claim"', b"-Infinity")),
    "lone_surrogate_escape": dict(raw=RAW.replace(b'"pool_claim"', b'"\\ud800"')),
}


@pytest.mark.parametrize("name", sorted(BAD_POSTS))
def test_public_post_rejects_before_any_side_effect(m11, public, entry, name):
    case = BAD_POSTS[name]
    before = m11["repository"].snapshot()
    headers = {"Content-Type": "application/json", "Idempotency-Key": KEY, "If-Match": f'"{entry.version}"'}
    headers.update(case.get("headers", {}))
    headers = [(k, v) for k, v in headers.items() if v is not None] + case.get("extra", [])
    service, restriction, repo = m11["service"], m11["restriction"], m11["repository"]
    with (
        patch.object(service, "claim_pool_customer", wraps=service.claim_pool_customer) as claim,
        patch.object(restriction, "is_restricted", wraps=restriction.is_restricted) as check,
        patch.object(repo, "atomic", wraps=repo.atomic) as transaction,
    ):
        response = public.post(
            f"/api/v1/ownership/pool-entries/{entry.id}/claim", content=case.get("raw", RAW), headers=headers,
        )
    claim.assert_not_called()
    check.assert_not_called()
    transaction.assert_not_called()
    assert response.status_code == case.get("status", 422), (name, response.status_code, response.text)
    assert response.headers["content-type"].startswith("application/problem+json")
    assert m11["repository"].snapshot() == before


def test_public_post_requires_authenticated_actor_before_reading_body(m11, public, who, entry):
    who["ctx"] = None
    before = m11["repository"].snapshot()
    assert post(public, entry).status_code == 401
    assert m11["repository"].snapshot() == before


# ------------------------------------------------- isolated proposal router (GET)

def test_proposed_get_confirms_lost_response_without_any_write(m11, public, proposed, entry):
    before = m11["repository"].snapshot()
    miss = get_receipt(proposed, entry)
    assert miss.status_code == 200 and miss.json() == {"kind": "unknown"}
    assert miss.headers["Cache-Control"] == "no-store"
    assert m11["repository"].snapshot() == before

    assert post(public, entry).status_code == 201  # response is then "lost"
    committed = m11["repository"].snapshot()
    for _ in range(3):
        found = get_receipt(proposed, entry)
        assert found.status_code == 200
        assert found.headers["Cache-Control"] == "no-store"
        data = found.json()
        assert data["kind"] == "accepted" and data["status"] == 201
        assert data["command"]["body"] == RAW.decode()  # exact original string
        assert data["command"]["ifMatch"] == f'"{entry.version}"'
        assert "identityKey" not in data["command"]  # never fabricated
        assert data["assignment"]["allowed_actions"] == []
        assert data["assignment"]["commission_entitlement_granted"] is False
    assert m11["repository"].snapshot() == committed  # no claim, assignment, commission or outbox


def test_proposed_router_exposes_only_the_get(proposed):
    paths = {p: sorted(ops) for p, ops in proposed.app.openapi()["paths"].items()}
    assert paths == {"/api/v1/ownership/pool-entries/{pool_entry_id}/claim-receipt": ["get"]}


def test_shared_app_claim_and_isolated_get_recheck_live_access(monkeypatch):
    """Only the in-process proposal uses GET. Both routers resolve the same synthetic staff."""
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
    from longhao_platform.synthetic_seed import Seeder, assign_owner
    from longhao_platform.synthetic_world import existing_world
    from modules.customer_identity_application.ports import VerifiedIdentity
    from modules.ownership_pool.plugin import _context_resolver

    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    monkeypatch.setenv("LONGHAO_M10_STATE_PATH", "")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    world = existing_world(runtime)

    def snapshot():
        return tuple(world.modules[name].repository.snapshot() for name in ("M10", "M11", "M12"))

    with TestClient(create_app(runtime)) as client:
        seed = Seeder(client, world)
        policies = "/ownership/company-pool-policies"
        draft = seed.call("sales-supervisor", "POST", policies, {"lapse_days": 7, "departure_immediate": True})
        seed.call("sales-supervisor-2", "POST", f"{policies}/{draft.body['id']}/approval",
                  {"decision": "approve"}, etag=draft.etag)
        proof = seed.asset("synthetic claim identity")
        seed.service("M01", "identity_provider").register(proof.asset_id, VerifiedIdentity(
            "legendflow", "synthetic:claim", "https://legendflow.example.invalid", "longhao-ops",
            seed.now, seed.now + timedelta(days=30), "aal2", "合成認領客戶", "claim@example.invalid",
        ))
        customer = seed.call("cms-operator", "POST", "/customers", {
            "external_system": "legendflow", "verified_identity_proof_ref": proof.asset_id,
            "display_name": "合成認領客戶", "marketing_source_ref": "campaign:synthetic-2026q4",
        })
        owner = assign_owner(seed, customer.body["id"], "sales-2")
        released = seed.call("sales-supervisor", "POST", f"/ownership/assignments/{owner}/release",
                             {"reason_code": "handoff"}, etag='"1"', expect=(201,))
        entry = world.modules["M11"].repository.snapshot().pool_entries[world.tenant_id, released.body["id"]]
        raw = RAW.replace(SALES_A.encode(), seed.actor("sales").upper().encode())
        auth = {"Authorization": PERSONAS_BY_KEY["sales"].authorization}
        assert post(client, entry, raw=raw, headers=auth).status_code == 201
        assert get_receipt(client, entry, raw=raw, headers=auth).status_code == 404
        assert not world.failures
        committed = snapshot()
        assert not committed[0].conversions and not committed[2].entries

        isolated = FastAPI()
        isolated.include_router(create_proposed_claim_receipt_router(
            seed.service("M11", "service"), _context_resolver(runtime),
        ), prefix="/api/v1")
        with TestClient(isolated) as lookup:
            def read(persona):
                headers = {"Authorization": PERSONAS_BY_KEY[persona].authorization}
                response = get_receipt(lookup, entry, raw=raw, headers=headers)
                assert response.headers["Cache-Control"] == "no-store"
                return response

            assert read("sales-2").json() == {"kind": "unknown"}
            assert read("sales-supervisor").status_code == 403
            assert read("sales").json()["command"]["body"].encode() == raw
            restriction = seed.service("M11", "restriction")
            restriction.restrict(world.tenant_id, entry.customer_id)
            assert read("sales").json() == {"kind": "unknown"}
            restriction.clear(world.tenant_id, entry.customer_id)
            assert read("sales").json()["kind"] == "accepted"
            assert snapshot() == committed


@pytest.mark.parametrize("override", [
    {"X-Original-Body-SHA256": sha256(b"other").hexdigest()},
    {"X-Original-Customer-Id": str(uuid4())},
    {"X-Original-Idempotency-Key": "claim_pool_customer:unknown-key"},
    {"X-Original-If-Match": '"99"'},
])
def test_proposed_get_mismatches_stay_unknown(m11, public, proposed, entry, override):
    assert post(public, entry).status_code == 201
    before = m11["repository"].snapshot()
    response = get_receipt(proposed, entry, headers=override)
    assert response.status_code == 200 and response.json() == {"kind": "unknown"}
    assert m11["repository"].snapshot() == before


@pytest.mark.parametrize("override", [
    {"X-Original-If-Match": '"01"'}, {"X-Original-If-Match": "7"}, {"X-Original-If-Match": 'W/"7"'},
    {"X-Original-Body-SHA256": "A" * 64}, {"X-Original-Body-SHA256": "a" * 63},
    {"X-Original-Idempotency-Key": "short"}, {"X-Original-Customer-Id": "not-a-uuid"},
    {"X-Original-If-Match": '"7", "7"'},
])
def test_proposed_get_invalid_inputs_are_422_without_effect(m11, proposed, entry, override):
    before = m11["repository"].snapshot()
    assert get_receipt(proposed, entry, headers=override).status_code == 422
    assert m11["repository"].snapshot() == before


@pytest.mark.parametrize("duplicate", ["X-Original-Idempotency-Key", "X-Original-If-Match"])
def test_proposed_get_duplicate_original_headers_rejected(m11, public, proposed, entry, duplicate):
    assert post(public, entry).status_code == 201
    before = m11["repository"].snapshot()
    h = [
        ("X-Original-Customer-Id", entry.customer_id), ("X-Original-Idempotency-Key", KEY),
        ("X-Original-If-Match", f'"{entry.version}"'),
        ("X-Original-Body-SHA256", sha256(RAW).hexdigest()),
    ]
    h.append((duplicate.lower(), dict(h)[duplicate]))
    response = proposed.get(f"/api/v1/ownership/pool-entries/{entry.id}/claim-receipt", headers=h)
    assert response.status_code == 422
    assert response.headers["Cache-Control"] == "no-store"
    assert m11["repository"].snapshot() == before


def test_proposed_get_cross_tenant_and_other_actor_unknown(m11, public, proposed, who, entry, other_tenant_sales, sales_b):
    assert post(public, entry).status_code == 201
    before = m11["repository"].snapshot()
    for other in (other_tenant_sales, sales_b):
        who["ctx"] = other
        response = get_receipt(proposed, entry)
        assert response.status_code == 200 and response.json() == {"kind": "unknown"}
    assert m11["repository"].snapshot() == before


def test_proposed_get_revalidates_identity_each_time(m11, public, proposed, who, entry, sales_a, supervisor):
    assert post(public, entry).status_code == 201
    before = m11["repository"].snapshot()
    who["ctx"] = None
    assert get_receipt(proposed, entry).status_code == 401
    who["ctx"] = replace(sales_a, roles=frozenset({"customer"}))  # sales role revoked
    assert get_receipt(proposed, entry).status_code == 403
    who["ctx"] = supervisor  # not a sales actor
    assert get_receipt(proposed, entry).status_code == 403
    who["ctx"] = sales_a
    assert get_receipt(proposed, entry).json()["kind"] == "accepted"
    assert m11["repository"].snapshot() == before


def test_proposed_get_after_departure_is_403_with_no_receipt_leak(m11, public, proposed, entry, hr_operator):
    assert post(public, entry).status_code == 201
    m11["clock"].advance(minutes=1)
    m11["service"].record_employee_departure(
        hr_operator, {"employee_id": SALES_A, "effective_at": wire_time(m11["clock"]()),
                      "hr_evidence_asset_id": HR_EVIDENCE, "reason_code": "resignation"},
        idempotency_key="departure:ux5-http",
    )
    before = m11["repository"].snapshot()
    response = get_receipt(proposed, entry)
    assert response.status_code == 403
    assert KEY not in response.text and "accepted" not in response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert m11["repository"].snapshot() == before


def test_proposed_get_after_reassignment_is_unknown(m11, public, proposed, entry, supervisor, sales_b):
    assert post(public, entry).status_code == 201
    m11["clock"].advance(minutes=1)
    m11["service"].assign_maintenance_owner(
        supervisor, entry.customer_id,
        {"salesperson_id": sales_b.actor_id, "effective_from": wire_time(m11["clock"]()), "reason_code": "handoff"},
        expected_version=1, idempotency_key="reassign:ux5-http",
    )
    before = m11["repository"].snapshot()
    response = get_receipt(proposed, entry)
    assert response.status_code == 200 and response.json() == {"kind": "unknown"}
    assert m11["repository"].snapshot() == before


def test_legacy_receipt_without_bytes_is_never_backfilled(m11, proposed, sales_a, entry):
    body = json.loads(RAW)
    m11["service"].claim_pool_customer(  # legacy in-process caller, no raw bytes
        sales_a, entry.id, body, expected_version=entry.version, idempotency_key=KEY,
    )
    committed = m11["repository"].snapshot()
    response = get_receipt(proposed, entry)
    assert response.status_code == 200 and response.json() == {"kind": "unknown"}
    assert m11["repository"].snapshot() == committed
    receipt, = [r for r in committed.idempotency.values() if r.operation == "claim_pool_customer"]
    assert receipt.claim_evidence.raw_body is None



def test_controller_rejects_unicode_digit_etag_before_service(m11, entry, sales_a):
    from modules.ownership_pool.http import M11Controller
    before = m11["repository"].snapshot()
    result = M11Controller(m11["service"]).handle(
        "claim_pool_customer", sales_a, path={"pool_entry_id": entry.id}, raw_body=RAW,
        headers={"Content-Type": "application/json", "Idempotency-Key": KEY, "If-Match": '"\u0661"'},
    )
    assert result.status == 422
    assert m11["repository"].snapshot() == before


@pytest.mark.parametrize("media", [
    "application/json", 'application/json; charset="utf-8"', "application/json; charset=utf-8",
    "Application/JSON ; charset=UTF-8",
])
def test_public_post_accepts_legal_media_forms(m11, public, entry, media):
    assert post(public, entry, headers={"Content-Type": media}).status_code == 201


def test_public_post_valid_escapes_and_bytes_preserved(m11, public, entry):
    raw = RAW.replace(b'"pool_claim"', b'"pool_\\u0063laim"')
    assert post(public, entry, raw=raw).status_code == 201
    receipt, = [r for r in m11["repository"].snapshot().idempotency.values() if r.operation == "claim_pool_customer"]
    assert receipt.claim_evidence.raw_body == raw


def test_public_missing_if_match_is_428_even_on_replay_and_without_audit(m11, public, entry):
    before = m11["repository"].snapshot()
    assert post(public, entry, headers={"If-Match": None}).status_code == 428
    assert m11["repository"].snapshot() == before
    assert post(public, entry).status_code == 201
    committed = m11["repository"].snapshot()
    assert post(public, entry, headers={"If-Match": None}).status_code == 428
    assert m11["repository"].snapshot() == committed


def test_oversized_etag_is_422_on_post(public, entry):
    response = post(public, entry, headers={"If-Match": '"' + "1" * 4301 + '"'})
    assert response.status_code == 422


def test_controller_case_variant_duplicate_headers_rejected(m11, entry, sales_a):
    from modules.ownership_pool.http import M11Controller
    before = m11["repository"].snapshot()
    result = M11Controller(m11["service"]).handle(
        "claim_pool_customer", sales_a, path={"pool_entry_id": entry.id}, raw_body=RAW,
        headers={"Content-Type": "application/json", "Idempotency-Key": KEY, "If-Match": '"01"', "if-match": '"1"'},
    )
    assert result.status == 422
    assert m11["repository"].snapshot() == before


def test_proposed_get_rejects_body_and_url_input(m11, public, proposed, entry):
    assert post(public, entry).status_code == 201
    committed = m11["repository"].snapshot()
    url = f"/api/v1/ownership/pool-entries/{entry.id}/claim-receipt"
    h = {
        "X-Original-Customer-Id": entry.customer_id, "X-Original-Idempotency-Key": KEY,
        "X-Original-If-Match": f'"{entry.version}"', "X-Original-Body-SHA256": sha256(RAW).hexdigest(),
    }
    for response in (
        proposed.request("GET", url, headers=h, content=b"{}"),
        proposed.get(url + f"?key={KEY}", headers=h),
        proposed.get(url + "?body=x", headers=h),
    ):
        assert response.status_code == 422
        assert response.headers["Cache-Control"] == "no-store"
    assert m11["repository"].snapshot() == committed
    assert get_receipt(proposed, entry).json()["kind"] == "accepted"


def test_company_pool_duplicate_correlation_header_unaffected(public, who):
    cid = str(uuid4())
    response = public.get("/api/v1/ownership/company-pool", headers=[("X-Correlation-Id", cid), ("X-Correlation-Id", cid)])
    assert response.status_code == 200, response.text
    assert response.headers["X-Correlation-Id"] == cid


# ------------------------------------------------- second-round regressions

def test_deep_nesting_is_422_with_zero_increment(m11, who, entry):
    app = FastAPI()
    app.include_router(create_fastapi_router(m11["service"], lambda request: who["ctx"]), prefix="/api/v1")
    client = TestClient(app, raise_server_exceptions=False)
    raw = RAW.replace(b'"pool_claim"', b"[" * 550 + b"0" + b"]" * 550)
    before = m11["repository"].snapshot()
    assert post(client, entry, raw=raw).status_code == 422
    assert m11["repository"].snapshot() == before
    # legal Unicode escapes remain accepted byte-for-byte
    escaped = RAW.replace(b'"pool_claim"', b'"pool_claim\\u00e9"')
    assert post(client, entry, raw=escaped).status_code == 201
    receipt = m11["repository"].snapshot().idempotency[TENANT, SALES_A, "claim_pool_customer", KEY]
    assert receipt.claim_evidence.raw_body == escaped


def test_zero_padded_content_length_is_413_not_500(m11, who, entry):
    app = FastAPI()
    app.include_router(create_fastapi_router(m11["service"], lambda request: who["ctx"]), prefix="/api/v1")
    client = TestClient(app, raise_server_exceptions=False)
    before = m11["repository"].snapshot()
    raw = RAW.ljust(CLAIM_BODY_MAX_BYTES + 1)
    for declared in ("16385", "16385".zfill(4301)):
        r = post(client, entry, raw=raw, headers={"Content-Length": declared})
        assert r.status_code == 413, (declared[-6:], r.status_code)
    assert m11["repository"].snapshot() == before


def test_large_valid_etag_replays_and_lookup_unknown_without_500(m11, who, public, proposed, entry):
    assert post(public, entry).status_code == 201
    committed = m11["repository"].snapshot()
    big = 10 ** 18
    r = post(public, entry, version=big)
    assert r.status_code == 201, r.text  # replay of the original key and body
    g = get_receipt(proposed, entry, version=big)
    assert g.status_code == 200 and g.json()["kind"] == "unknown"
    assert m11["repository"].snapshot() == committed
    app = FastAPI()
    app.include_router(create_fastapi_router(m11["service"], lambda request: who["ctx"]), prefix="/api/v1")
    huge = TestClient(app, raise_server_exceptions=False)
    assert post(huge, entry, version="1" * 4301).status_code == 422
    assert get_receipt(proposed, entry, version="1" * 4301).status_code == 422
    assert m11["repository"].snapshot() == committed
