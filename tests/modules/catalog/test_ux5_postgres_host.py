"""UC-02 over signed HTTP on the M05 host, with the PostgreSQL catalogue store. No environment DSNs.

Builds on the disposable cluster of test_ux5_postgres_recovery.py (UX5-CATALOG-DEV-9).
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import hmac
import json
import multiprocessing
import os
from time import time
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.types import PlatformError, Principal
from modules.catalog.postgres_repository import PostgresCatalogRepository
from modules.decision.composition import DecisionHost
from modules.decision.intake import DecisionIntake
from modules.decision.postgres_repository import PostgresDecisionRepository
from modules.pantheon_intake import plugin
from modules.pantheon_intake.postgres_repository import PostgresPantheonRepository
from test_ux5_postgres_recovery import (
    ADAPTER, COMPLIANCE, OTHER, PRODUCT, RESEARCH, RETENTION, STEPS, TENANT, _Ports, _source, _Verifier, cluster, pg,
)

INTAKE = "/api/v1/catalog/intake"
LISTINGS = "/api/v1/catalog/portfolios"
# Not the development secret, so a signature made with that one must be refused.
SIGNING_KEY = b"ux5-catalog-dev-10-synthetic-host-key"
TABLES = (
    "catalog.portfolio_snapshot", "catalog.portfolio_listing_review", "catalog.command_response",
    "core.idempotency_record", "core.audit_event", "core.outbox",
)


# ---- host ------------------------------------------------------------------


def _principal(actor, role, tenant=TENANT, **changes):
    return Principal(UUID(actor), UUID(tenant), "synthetic", frozenset({role}), **changes)


PRINCIPALS = {role: _principal(actor, role) for actor, role, _, _ in STEPS}


class _Identity:
    """Test double: the bearer value names a fixed principal."""

    is_fake = False

    def authenticate(self, request):
        principal = PRINCIPALS.get(request.headers.get("authorization", "").removeprefix("Bearer "))
        if principal is None:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        return principal


def _runtime(dsn, tenant=TENANT):
    """A production-mode runtime that shares nothing with an earlier one except the database."""
    config = PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(config, authenticator=_Identity(), discover_modules=False)
    ports = _Ports()
    runtime.decision_host = DecisionHost(
        repository=PostgresDecisionRepository(dsn, tenant, receipt_retention=RETENTION),
        intake=DecisionIntake([], ports.refuse, ports, str(UUID(int=0xdead)), {}, source_authority=ports),
        find_research=ports.refuse, handoff=ports.refuse, eligible_analysts=ports.refuse, assign=ports.refuse,
        verifier=_Verifier({plugin.SYNTHETIC_PANTHEON_KEY_ID: SIGNING_KEY}), tenant_id=tenant,
    )
    runtime.pantheon_repository = PostgresPantheonRepository(dsn, tenant, receipt_retention=RETENTION)
    runtime.catalog_repository = PostgresCatalogRepository(dsn, tenant, receipt_retention=RETENTION)
    return runtime


def _client(dsn, tenant=TENANT):
    runtime = _runtime(dsn, tenant)
    plugin.register(runtime)
    return TestClient(create_app(runtime))


def _in_new_process(call, *args):
    """The runtime, its connections and all process memory are gone when this returns."""
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        pid, *result = pool.submit(call, *args).result(timeout=120)
    assert pid != os.getpid()
    return pid, *result


# ---- requests --------------------------------------------------------------


def _post_signed(client, body, key, *, secret=SIGNING_KEY):
    raw = json.dumps(body, ensure_ascii=False).encode()
    timestamp, nonce = str(int(time())), uuid4().hex
    material = f"{timestamp}\n{nonce}\nPOST\n{INTAKE}\n{sha256(raw).hexdigest()}".encode()
    return client.post(INTAKE, content=raw, headers={
        "Content-Type": "application/json", "Idempotency-Key": key,
        "X-Integration-Key-Id": plugin.SYNTHETIC_PANTHEON_KEY_ID, "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Nonce": nonce, "X-Webhook-Signature": hmac.new(secret, material, sha256).hexdigest(),
    })


def _as(name, **headers):
    return {"Authorization": f"Bearer {name}", **headers}


def _review(client, listing, version, step, key, *, name=None, **changes):
    _, role, action, _ = step
    body = {"action": action, "reason_code": "checked", "evidence_ref": "synthetic://evidence", "note": action}
    return client.post(f"{LISTINGS}/{listing}/reviews", json={**body, **changes}, headers=_as(
        name or role, **{"Idempotency-Key": key, "If-Match": f'"{version}"'}))


def _state(pg):
    """Every row this module can write, read by the cluster owner past RLS."""
    return {table: [row for row, in pg.db.execute(f"SELECT to_jsonb(t)::text FROM {table} t ORDER BY 1")]
            for table in TABLES}


def _counts(pg):
    return tuple(len(rows) for rows in _state(pg).values())


# ---- restart ---------------------------------------------------------------


def _sources():
    """An approved revision, a riskier one under review and one that is quarantined."""
    riskier, unverified = _source(2), _source(3, verified=False)
    riskier["risk_snapshot"]["risk_level"] = "high"
    return [_source(1), riskier, unverified]


def _commands(client, sources):
    """One command history. A later host sends exactly the same requests."""
    responses = [_post_signed(client, sources[0], "host-intake-1")]
    first = responses[0].json()["id"]
    responses += [_review(client, first, version, step, f"host-{step[2]}")
                  for version, step in enumerate(STEPS[:3], 1)]
    responses.append(_post_signed(client, sources[1], "host-intake-2"))
    responses.append(_review(client, responses[-1].json()["id"], 1, STEPS[0], "host-product_verified"))
    responses.append(_post_signed(client, sources[2], "host-intake-3"))
    return responses


def _receipts(responses):
    # Raw bytes: a replay must not even reorder the original body.
    return [(row.status_code, row.headers["ETag"], row.headers["Idempotency-Replayed"], row.content)
            for row in responses]


def _views(client, listings):
    views = {}
    for path in ["", *(f"/{row}{suffix}" for row in listings for suffix in ("", "/history"))]:
        response = client.get(LISTINGS + path, headers=_as("product_operator"))
        body = response.json()
        body.pop("as_of", None)  # the time of the read itself
        views[path] = response.status_code, response.headers.get("ETag"), body
    return views


def _write_then_read(dsn, sources):
    with _client(dsn) as client:
        responses = _commands(client, sources)
        listings = list(dict.fromkeys(row.json()["id"] for row in responses))
        return os.getpid(), _receipts(responses), listings, _views(client, listings)


def _only_read(dsn, listings):
    with _client(dsn) as client:
        return os.getpid(), _views(client, listings)


def _send_again(dsn, sources):
    with _client(dsn) as client:
        return os.getpid(), _receipts(_commands(client, sources))


def test_rebuilt_host_reads_back_versions_reviews_and_lineage(pg):
    sources = _sources()
    writer, receipts, listings, before = _in_new_process(_write_then_read, pg.dsn, sources)
    assert [(status, etag) for status, etag, _, _ in receipts] == [
        (202, '"1"'), (200, '"2"'), (200, '"3"'), (200, '"4"'), (202, '"1"'), (200, '"2"'), (202, '"1"')]
    stored = _state(pg)
    reader, after = _in_new_process(_only_read, pg.dsn, listings)
    assert reader != writer and after == before and _state(pg) == stored

    details = [after[f"/{listing}"] for listing in listings]
    assert [(status, etag) for status, etag, _ in details] == [(200, '"4"'), (200, '"2"'), (200, '"1"')]
    assert [(row["snapshot_version"], row["listing_state"], row["published_listing_version"], row["integrity_codes"])
            for _, _, row in details] == [
        (1, "approved", 1, []), (2, "pending_research", 1, []), (3, "quarantined", 1, ["performance_not_verified"])]
    decided = [[(row["actor_id"], row["role"], row["action"], row["note"]) for row in detail["reviews"]]
               for _, _, detail in details]
    signed_off = [(actor, role, action, action) for actor, role, action, _ in STEPS[:3]]
    assert decided == [signed_off, signed_off[:1], []]
    for source, (_, _, row) in zip(sources, details):
        assert row["source_refs"] == {name: source[name]["source_ref"] for name in row["source_refs"]}
        assert row["risk_level"] == source["risk_snapshot"]["risk_level"]
    # The same lineage, newest source revision first, from whichever revision it is opened.
    for listing in listings:
        assert [row["id"] for row in after[f"/{listing}/history"][2]["items"]] == listings[::-1]


def test_rebuilt_host_answers_a_resent_key_with_the_original_receipt(pg):
    sources = _sources()
    writer, receipts, _, _ = _in_new_process(_write_then_read, pg.dsn, sources)
    stored = _state(pg)
    # records, reviews, responses, receipts, audit, outbox
    assert _counts(pg) == (3, 4, 7, 7, 7, 7)
    sender, again = _in_new_process(_send_again, pg.dsn, sources)
    assert sender != writer
    assert {replayed for _, _, replayed, _ in receipts} == {"false"}
    assert again == [(status, etag, "true", body) for status, etag, _, body in receipts]
    # Not only the same number of audit and outbox rows: every row is unchanged.
    assert _state(pg) == stored
