"""UC-02 over signed HTTP on the M05 host, with the PostgreSQL catalogue store. No environment DSNs.

Builds on the disposable cluster of test_ux5_postgres_recovery.py (UX5-CATALOG-DEV-9).
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import hmac
import json
import multiprocessing
import os
from time import monotonic, sleep, time
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.types import PlatformError, Principal
from modules.catalog import CatalogRepository
from modules.catalog.postgres_repository import PostgresCatalogRepository
from modules.decision.composition import DecisionHost
from modules.decision.intake import DecisionIntake
from modules.decision.postgres_repository import PostgresDecisionRepository
from modules.pantheon_intake import plugin
from modules.pantheon_intake.postgres_repository import PostgresPantheonRepository
from test_ux5_postgres_recovery import (
    MEMBER, OTHER, PRODUCT, RESEARCH, RETENTION, STEPS, TENANT, WRONG_ROLE, _Ports, _source, _Verifier, cluster, pg,
)

INTAKE = "/api/v1/catalog/intake"
LISTINGS = "/api/v1/catalog/portfolios"
# Not the development secret, so a signature made with that one must be refused.
SIGNING_KEY = b"ux5-catalog-dev-10-synthetic-host-key"
TABLES = (
    "catalog.portfolio_snapshot", "catalog.portfolio_listing_review", "catalog.command_response",
    "core.idempotency_record", "core.audit_event", "core.outbox",
)


@pytest.fixture(scope="module", autouse=True)
def executed(cluster, request):
    yield
    # The shared fixture prints its own total under the UX5-CATALOG-DEV-9 label.
    with request.config.pluginmanager.getplugin("capturemanager").global_and_fixture_disabled():
        print(f"\nUX5-CATALOG-DEV-10: {len(cluster.used)} host cases executed on PostgreSQL")


# ---- host ------------------------------------------------------------------


def _principal(actor, role, tenant=TENANT, **changes):
    return Principal(UUID(actor), UUID(tenant), "synthetic", frozenset({role}), **changes)


PRINCIPALS = {
    **{role: _principal(actor, role) for actor, role, _, _ in STEPS},
    "other_tenant": _principal(PRODUCT, "product_operator", OTHER),
    "analyst": _principal(RESEARCH, "analyst"),
    "member": _principal(MEMBER, "member", actor_type="customer"),
    "disabled": _principal(PRODUCT, "product_operator", enabled=False),
}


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


def _signed(body, key, *, secret=SIGNING_KEY, path=INTAKE, at=None):
    raw = json.dumps(body, ensure_ascii=False).encode()
    timestamp, nonce = str(int(time()) if at is None else at), uuid4().hex
    material = f"{timestamp}\n{nonce}\nPOST\n{path}\n{sha256(raw).hexdigest()}".encode()
    return raw, {
        "Content-Type": "application/json", "Idempotency-Key": key,
        "X-Integration-Key-Id": plugin.SYNTHETIC_PANTHEON_KEY_ID, "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Nonce": nonce, "X-Webhook-Signature": hmac.new(secret, material, sha256).hexdigest(),
    }


def _post_signed(client, body, key):
    raw, headers = _signed(body, key)
    return client.post(INTAKE, content=raw, headers=headers)


def _as(name, **headers):
    return {"Authorization": f"Bearer {name}", **headers}


def _review(client, listing, version, step, key, *, name=None, **changes):
    _, role, action, _ = step
    body = {"action": action, "reason_code": "checked", "evidence_ref": "synthetic://evidence", "note": action}
    return client.post(f"{LISTINGS}/{listing}/reviews", json={**body, **changes}, headers=_as(
        name or role, **{"Idempotency-Key": key, "If-Match": f'"{version}"'}))


def _refusal(response):
    return response.status_code, response.json()["code"]


def _state(pg):
    """Every row this module can write, read by the cluster owner past RLS."""
    return {table: [row for row, in pg.db.execute(f"SELECT to_jsonb(t)::text FROM {table} t ORDER BY 1")]
            for table in TABLES}


def _counts(pg):
    """In TABLES order: records, reviews, responses, receipts, audit, outbox."""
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
    assert _counts(pg) == (3, 4, 7, 7, 7, 7)
    sender, again = _in_new_process(_send_again, pg.dsn, sources)
    assert sender != writer
    assert {replayed for _, _, replayed, _ in receipts} == {"false"}
    assert again == [(status, etag, "true", body) for status, etag, _, body in receipts]
    # Not only the same number of audit and outbox rows: every row is unchanged.
    assert _state(pg) == stored


def test_same_key_with_other_content_is_refused_and_changes_nothing(pg):
    source = _source()
    with _client(pg.dsn) as client:
        received = _post_signed(client, source, "host-intake")
        listing = received.json()["id"]
        reviewed = _review(client, listing, 1, STEPS[0], "host-review")
        assert (received.status_code, reviewed.status_code) == (202, 200)
    stored = _state(pg)
    edited = {**source, "client_description": {**source["client_description"], "text": "另一份合成說明"}}
    with _client(pg.dsn) as client:
        for response, code in (
            (_post_signed(client, edited, "host-intake"), "idempotency_payload_mismatch"),
            (_post_signed(client, _source(2), "host-intake"), "idempotency_payload_mismatch"),
            (_post_signed(client, edited, "host-intake-new-key"), "catalog_event_payload_mismatch"),
            (_review(client, listing, 1, STEPS[0], "host-review", note="changed"), "idempotency_payload_mismatch"),
            # A current version does not turn a used key into a new command.
            (_review(client, listing, 2, STEPS[0], "host-review", note="changed"), "idempotency_payload_mismatch"),
        ):
            assert _refusal(response) == (409, code) and "Idempotency-Replayed" not in response.headers
            assert _state(pg) == stored
        # The original request is still answered from its own receipt.
        for again, first in ((_post_signed(client, source, "host-intake"), received),
                             (_review(client, listing, 1, STEPS[0], "host-review"), reviewed)):
            assert again.headers["Idempotency-Replayed"] == "true" and again.content == first.content
    assert _state(pg) == stored


# ---- two hosts -------------------------------------------------------------


@contextmanager
def _writers_held(pg):
    """Hold the store's tenant lock, so that commands sent meanwhile really overlap."""
    key = "hashtextextended('catalog:' || %s, 0)"
    pg.db.execute(f"SELECT pg_advisory_lock({key})", (TENANT,))
    try:
        yield
    finally:
        pg.db.execute(f"SELECT pg_advisory_unlock({key})", (TENANT,))


def _waiting(pg, expected):
    """Backends queued for the tenant lock in this database."""
    deadline = monotonic() + 8  # below the store's own 10 s lock timeout
    while monotonic() < deadline:
        pids = [pid for pid, in pg.db.execute(
            "SELECT l.pid FROM pg_locks l JOIN pg_database d ON d.oid = l.database "
            "WHERE d.datname = current_database() AND l.locktype = 'advisory' AND NOT l.granted")]
        if len(pids) == expected:
            return pids
        sleep(0.02)
    pytest.fail(f"expected {expected} commands to wait for the tenant lock")


@pytest.mark.parametrize("rival", [STEPS[0], STEPS[3]], ids=["same_action", "verify_or_pause"])
def test_two_hosts_reviewing_one_version_decide_once(pg, rival):
    with _client(pg.dsn) as one, _client(pg.dsn) as two, ThreadPoolExecutor(2) as pool:
        assert one.app.state.runtime.catalog_repository is not two.app.state.runtime.catalog_repository
        listing = _post_signed(one, _source(), "host-intake").json()["id"]
        requests = [(one, STEPS[0], "review-one"), (two, rival, "review-two")]
        with _writers_held(pg):
            sent = [pool.submit(_review, client, listing, 1, step, key) for client, step, key in requests]
            _waiting(pg, 2)
        responses = [future.result(timeout=30) for future in sent]
    assert sorted(row.status_code for row in responses) == [200, 412]
    won = next(i for i, row in enumerate(responses) if row.status_code == 200)
    winner, loser = responses[won], responses[1 - won]
    assert winner.headers["ETag"] == '"2"' and winner.headers["Idempotency-Replayed"] == "false"
    assert _refusal(loser) == (412, "stale_version") and loser.json()["current_version"] == 2
    # One intake and one review; nothing from the loser.
    assert _counts(pg) == (1, 1, 2, 2, 2, 2)
    stored = _state(pg)
    with _client(pg.dsn) as client:
        current = client.get(f"{LISTINGS}/{listing}", headers=_as("product_operator"))
        assert current.headers["ETag"] == '"2"' and current.json()["reviews"] == winner.json()["reviews"]
        _, step, key = requests[1 - won]
        assert _refusal(_review(client, listing, 1, step, key)) == (412, "stale_version")
    assert _state(pg) == stored


# ---- refused callers -------------------------------------------------------


def test_bad_signatures_write_nothing(pg):
    source = _source()
    signed, headers = _signed(source, "host-intake")
    without = {name: value for name, value in headers.items() if name != "X-Webhook-Signature"}
    attempts = {
        "development secret": _signed(source, "host-intake", secret=plugin.SYNTHETIC_PANTHEON_SECRET),
        "body changed after signing": (signed.replace(b'"moderate"', b'"low"'), headers),
        "signed for another route": _signed(source, "host-intake", path="/api/v1/research-candidates"),
        "expired": _signed(source, "host-intake", at=int(time()) - 86_400),
        "unknown key": (signed, {**headers, "X-Integration-Key-Id": "unknown-integration"}),
        "no signature": (signed, without),
        "staff login instead of a signature": (signed, _as("product_operator", **without)),
    }
    assert attempts["body changed after signing"][0] != signed
    with _client(pg.dsn) as client:
        for name, (raw, sent) in attempts.items():
            response = client.post(INTAKE, content=raw, headers=sent)
            assert _refusal(response) == (401, "INTEGRATION_SIGNATURE_INVALID"), name
        assert _counts(pg) == (0, 0, 0, 0, 0, 0)
        # The untouched request is good, once.
        assert client.post(INTAKE, content=signed, headers=headers).status_code == 202
        stored = _state(pg)
        assert _counts(pg) == (1, 0, 1, 1, 1, 1)
        assert _refusal(client.post(INTAKE, content=signed, headers=headers)) == (401, "INTEGRATION_SIGNATURE_INVALID")
    assert _state(pg) == stored


def _staff_requests(client, listing, name):
    path = f"{LISTINGS}/{listing}"
    return [
        *(client.get(target, headers=_as(name)) for target in (LISTINGS, path, path + "/history")),
        _review(client, listing, 1, STEPS[0], f"refused-{name}", name=name),
    ]


def test_other_tenants_neither_read_nor_write_this_catalogue(pg):
    source = _source()
    with _client(pg.dsn) as client:
        listing = _post_signed(client, source, "host-intake").json()["id"]
        stored = _state(pg)
        for response in _staff_requests(client, listing, "other_tenant"):
            assert _refusal(response) == (403, "PRINCIPAL_NOT_ALLOWED")
        assert _state(pg) == stored
    # The other tenant's own host, on the same database.
    with _client(pg.dsn, OTHER) as client:
        items, *refused = _staff_requests(client, listing, "other_tenant")
        assert items.status_code == 200 and items.json()["items"] == []
        assert [_refusal(response) for response in refused] == [(404, "resource_not_found")] * 3
        assert _state(pg) == stored
        # The same event and key belong to that tenant only.
        theirs = _post_signed(client, source, "host-intake")
        assert theirs.status_code == 202 and theirs.headers["Idempotency-Replayed"] == "false"
        assert theirs.json()["id"] != listing and theirs.json()["tenant_id"] == OTHER
    added = {table: set(rows) - set(stored[table]) for table, rows in _state(pg).items()}
    assert {table: len(rows) for table, rows in added.items()} == {
        table: int(table != "catalog.portfolio_listing_review") for table in TABLES}
    assert {json.loads(row)["tenant_id"] for rows in added.values() for row in rows} == {OTHER}
    assert all(set(stored[table]) <= set(rows) for table, rows in _state(pg).items())


def test_callers_without_permission_leave_only_a_denial_audit(pg):
    with _client(pg.dsn) as client:
        listing = _post_signed(client, _source(), "host-intake").json()["id"]
        stored = _state(pg)
        for name, refusal in (("nobody", (401, "AUTHENTICATION_REQUIRED")), ("disabled", (403, "PRINCIPAL_NOT_ALLOWED"))):
            assert [_refusal(row) for row in _staff_requests(client, listing, name)] == [refusal] * 4
        assert _state(pg) == stored  # refused by the host, before the catalogue
        refused = [*_staff_requests(client, listing, "analyst"), *_staff_requests(client, listing, "member"),
                   _review(client, listing, 1, WRONG_ROLE, "refused-role")]
        assert [_refusal(row) for row in refused] == [(403, "forbidden")] * 9
    after = _state(pg)
    audit = [json.loads(row) for row in set(after.pop("core.audit_event")) - set(stored.pop("core.audit_event"))]
    assert after == stored
    assert len(audit) == 9 and {row["outcome"] for row in audit} == {"denied"}


# ---- lost connections ------------------------------------------------------


@contextmanager
def _database_closed(pg, cluster):
    """PostgreSQL itself refuses new connections. The open `pg.db` can still inspect rows."""
    statement = sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS {}")
    name = sql.Identifier(pg.db.info.dbname)
    with psycopg.connect(cluster.uri, dbname="template1", autocommit=True) as admin:
        admin.execute(statement.format(name, sql.SQL("false")))
        try:
            yield
        finally:
            admin.execute(statement.format(name, sql.SQL("true")))


def _assert_unavailable(pg, response):
    assert _refusal(response) == (503, "catalog_persistence_unavailable") and response.json()["retryable"] is True
    for detail in (pg.db.info.dbname, "fixture_m05", "longhao_m05", "psycopg", "FATAL"):
        assert detail not in response.text


def test_unreachable_database_is_reported_and_never_replaced_by_memory(pg, cluster, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("the in-memory catalogue must not be constructed")

    monkeypatch.setattr(CatalogRepository, "__init__", forbidden)
    second, unmounted = _source(2), _runtime(pg.dsn)
    with _client(pg.dsn) as client:
        listing = _post_signed(client, _source(), "host-intake").json()["id"]
        stored = _state(pg)
        path = f"{LISTINGS}/{listing}"
        with _database_closed(pg, cluster):
            for response in (
                *(client.get(target, headers=_as("product_operator")) for target in (LISTINGS, path, path + "/history")),
                _post_signed(client, second, "host-intake-2"),
                _review(client, listing, 1, STEPS[0], "host-review"),
                _review(client, listing, 1, WRONG_ROLE, "refused-role"),  # nor a denial without its audit
            ):
                _assert_unavailable(pg, response)
            # A host starting now gets no store, and M05 does not mount without one.
            with pytest.raises(RuntimeError):
                PostgresCatalogRepository(pg.dsn, TENANT, receipt_retention=RETENTION)
            del unmounted.catalog_repository
            with pytest.raises(RuntimeError):
                plugin.register(unmounted)
            assert not unmounted.routers
        assert _state(pg) == stored
        # The same host and keys work again, as first attempts: nothing was kept in the process.
        for response, status in ((_post_signed(client, second, "host-intake-2"), 202),
                                 (_review(client, listing, 1, STEPS[0], "host-review"), 200)):
            assert response.status_code == status and response.headers["Idempotency-Replayed"] == "false"
    assert _counts(pg) == (2, 1, 3, 3, 3, 3)


def test_connection_lost_during_a_review_commits_nothing(pg):
    with _client(pg.dsn) as client, ThreadPoolExecutor(1) as pool:
        listing = _post_signed(client, _source(), "host-intake").json()["id"]
        stored = _state(pg)
        with _writers_held(pg):
            sent = pool.submit(_review, client, listing, 1, STEPS[0], "host-review")
            pid, = _waiting(pg, 1)
            assert pg.db.execute("SELECT pg_terminate_backend(%s)", (pid,)).fetchone() == (True,)
            _assert_unavailable(pg, sent.result(timeout=30))
        assert _state(pg) == stored
        again = _review(client, listing, 1, STEPS[0], "host-review")
        assert (again.status_code, again.headers["ETag"], again.headers["Idempotency-Replayed"]) == (200, '"2"', "false")
    assert _counts(pg) == (1, 1, 2, 2, 2, 2)


def test_configured_receipt_and_impact_use_the_verified_grant_and_survive_restart(pg, monkeypatch):
    """Use the configured M05 host and real store. Only issuer and remote ports are doubles."""
    from datetime import timedelta

    from longhao_platform.types import utc_now
    from modules.catalog.external_sync import CatalogSyncReceipt
    from modules.catalog.identity import IMPACT_SCOPE
    from modules.catalog.service_impact import ServiceLinkSnapshot
    from modules.catalog.synthetic import SyntheticCatalogSync

    class Receipts:
        is_fake = False
        seen = []

        def read(self, request):
            self.seen.append(request)
            return CatalogSyncReceipt(request, "accepted", "synthetic://external/receipt", utc_now())

    class Links:
        is_fake = False
        seen = []

        def read(self, request):
            self.seen.append(request)
            now = utc_now()
            return ServiceLinkSnapshot(request, 1, now, now + timedelta(minutes=10), True, ())

    runtime = _runtime(pg.dsn)
    for port in (SyntheticCatalogSync(TENANT), object(), Receipts):
        with pytest.raises(RuntimeError):
            runtime.catalog_external_sync = port
        assert not runtime.routers
    receipts = runtime.catalog_external_sync = Receipts()
    links = runtime.catalog_service_links = Links()
    plugin.register(runtime)
    grants = {}
    monkeypatch.setattr(runtime.base_authenticator, "catalog_scopes", grants.get, raising=False)
    with TestClient(create_app(runtime)) as client:
        listing = _post_signed(client, _source(), "configured-source").json()["id"]
        for version, step in enumerate(STEPS[:3], 1):
            result = _review(client, listing, version, step, f"configured-{version}")
            assert result.status_code == 200, result.text
        approved = result.json()
        assert not approved["customer_visible"] and approved["external_sync_status"] == "pending"
        path = f"{LISTINGS}/{listing}"
        query = {"expected_version": approved["version"], "expected_portfolio_ref": approved["portfolio_ref"],
                 "expected_source_snapshot_sha256": approved["source_snapshot_sha256"]}
        refused = client.get(path + "/service-impact", params=query,
                             headers=_as("product_operator", **{"X-Scopes": IMPACT_SCOPE}))
        assert refused.status_code == 403 and not links.seen
        grant = grants[PRINCIPALS["product_operator"]] = frozenset({IMPACT_SCOPE})
        impact = client.get(path + "/service-impact", params=query, headers=_as("product_operator"))
        assert impact.status_code == 200 and impact.json()["status"] == "known", impact.text
        assert len(links.seen) == 1 and links.seen[0].context.scopes == grant
        grants.clear()
        assert client.get(path + "/service-impact", params=query, headers=_as("product_operator")).status_code == 403
        assert len(links.seen) == 1
        confirmed = client.post(path + "/sync-checks", json={}, headers=_as("product_operator", **{
            "If-Match": '"4"', "Idempotency-Key": "configured-receipt"}))
        assert confirmed.status_code == 200 and confirmed.json()["customer_visible"] is True, confirmed.text
        assert len(receipts.seen) == 1 and receipts.seen[0].sync_key == approved["reviews"][-1]["id"]
    with _client(pg.dsn) as client:
        stored = client.get(path, headers=_as("product_operator")).json()
        assert stored["external_sync_status"] == "accepted" and stored["customer_visible"] is True
