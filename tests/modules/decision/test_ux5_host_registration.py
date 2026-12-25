"""UC-05 through M05 discovery. Only Decision storage runs against PostgreSQL."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from hashlib import sha256
import hmac
import json
import multiprocessing
import os
from pathlib import Path
from secrets import token_bytes
import sys
from time import time
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
import pytest

ROOT = Path(__file__).resolve().parents[3]
for entry in (ROOT, ROOT / "apps/api/src", Path(__file__).resolve().parent):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Principal
from modules.catalog import CatalogRepository
from modules.catalog.http import ROUTES as CATALOG
from modules.decision.repository import InMemoryDecisionRepository
from modules.pantheon_intake import plugin
from modules.pantheon_intake.http import ROUTES as CANDIDATES
from modules.pantheon_intake.ports import FakeWebhookSignatureVerifier
from modules.pantheon_intake.repository import InMemoryRepository
from qa.test_ux_v4_catalog import catalog_snapshot
from qa.test_ux_v4_decision import identity
from test_ux5_persistent_composition import (
    CASES, EVENTS, PANTHEON_ACTOR, _Authenticator, _TrustedVerifier, _event_body, _host,
    _register_actor, _runtime,
)
from test_ux5_postgres_recovery import ANALYST, OTHER, _counts, cluster, pg
from tests.modules.pantheon_intake.conftest import candidate_body

DECISION = (
    ("POST", "/decision-events", "ingest_decision_event"),
    ("GET", "/decision-cases", "list_decision_cases"),
    ("GET", "/decision-cases/{decision_case_id}", "get_decision_case"),
    ("GET", "/decision-cases/{decision_case_id}/source-status", "get_decision_source_status"),
    ("POST", "/decision-cases/{decision_case_id}/actions", "act_on_decision_case"),
)
# Keep the adapter actor fixed but make the development signature invalid.
_SIGNING_KEY = token_bytes(32)


# Test-only declarations for the other M05 ports. No provider is connected.
class _Identity(_Authenticator):
    is_fake = False


class _Candidates(InMemoryRepository):
    is_fake = False


class _Catalog(CatalogRepository):
    is_fake = False


def _configured(pg):
    principal = Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))
    runtime = _runtime(_Identity(principal))
    verifier = _TrustedVerifier({plugin.SYNTHETIC_PANTHEON_KEY_ID: _SIGNING_KEY})
    runtime.decision_host = _host(pg, verifier=verifier)
    runtime.pantheon_repository = _Candidates()
    runtime.catalog_repository = _Catalog()
    return runtime


def _assert_routes(runtime):
    mounted = Counter(
        (method, route.path, route.operation_id)
        for router in runtime.routers for route in router.routes for method in route.methods
        if "M05" in route.tags
    )
    assert mounted == Counter((*CANDIDATES, *CATALOG, *DECISION))


def test_m05_registers_decision_once(pg, monkeypatch):
    runtime = _configured(pg)

    def forbidden(*args, **kwargs):
        pytest.fail("configured M05 must not construct synthetic dependencies")

    for name in ("InMemoryRepository", "FakeWebhookSignatureVerifier"):
        monkeypatch.setattr(plugin, name, forbidden)
    monkeypatch.setattr("modules.catalog.CatalogRepository", forbidden)
    monkeypatch.setattr("modules.decision.synthetic.register", forbidden)
    plugin.register(runtime)
    _assert_routes(runtime)
    with pytest.raises(PlatformError) as error:
        plugin.register(runtime)
    assert error.value.code == "DUPLICATE_ROUTER"
    _assert_routes(runtime)
    assert existing_world(runtime) is None


def test_discovery_reports_broken_m05_until_host_is_configured(pg, monkeypatch):
    runtime = _configured(pg)
    # Keep the actual manifest, discovery and M05 plugin. Exclude all other
    # plugins so this production-mode probe cannot consult their configuration.
    manifest = json.loads(runtime.config.manifest_path.read_text(encoding="utf-8"))
    for row in manifest["modules"]:
        if row["id"] != "M05":
            monkeypatch.setitem(sys.modules, f"modules.{row['slug']}.plugin", None)

    host = runtime.decision_host
    del runtime.decision_host
    runtime.discover_modules()
    status, report = runtime.readiness()
    assert status == 503 and report["broken_modules"] == ["M05"]
    assert not runtime.routers
    runtime.decision_host = host
    runtime.discover_modules()
    status, report = runtime.readiness()
    assert report["broken_modules"] == [] and report["loaded_modules"] == 1
    assert status == 503 and report["missing_module_count"] == 13
    _assert_routes(runtime)
    with TestClient(create_app(runtime)) as client:
        assert client.get(CASES).json()["items"] == []


class _AsyncVerifier:
    is_fake = False

    async def verify(self, **kwargs):
        raise AssertionError("the adapter contract is synchronous")


@pytest.mark.parametrize("field,value", [
    ("tenant_id", OTHER),
    ("repository", InMemoryDecisionRepository()),
    ("verifier", FakeWebhookSignatureVerifier()),
    ("verifier", _AsyncVerifier()),
    ("intake", None),
    ("handoff", None),
    ("clock", None),
])
def test_invalid_decision_dependency_mounts_nothing(pg, field, value, tmp_path, monkeypatch):
    sqlite = tmp_path / "forbidden.db"
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", str(sqlite))
    runtime = _configured(pg)
    runtime.decision_host = replace(runtime.decision_host, **{field: value})
    with pytest.raises(RuntimeError):
        plugin.register(runtime)
    assert not runtime.routers and existing_world(runtime) is None and not sqlite.exists()


@pytest.mark.parametrize("field,value", [
    ("decision_host", None),
    ("decision_host", object()),
    ("authenticator", _Authenticator(None)),
    ("base_authenticator", SyntheticAuthenticator()),
    ("pantheon_repository", None),
    ("pantheon_repository", InMemoryRepository()),
    ("catalog_repository", None),
    ("catalog_repository", CatalogRepository()),
    ("catalog_service_links", object()),
])
def test_missing_or_untrusted_m05_dependencies_fail_before_mount(pg, field, value):
    runtime = _configured(pg)
    setattr(runtime, field, value)
    with pytest.raises(RuntimeError):
        plugin.register(runtime)
    assert not runtime.routers and existing_world(runtime) is None


@pytest.mark.parametrize("env", ["test", "development"])
def test_synthetic_is_explicit_and_exclusive(env, monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    config = PlatformConfig(environment=env, synthetic_providers=False)
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    with pytest.raises(RuntimeError):
        plugin.register(runtime)
    assert not runtime.routers and existing_world(runtime) is None

    runtime = PlatformRuntime.bootstrap(replace(config, synthetic_providers=True), discover_modules=False)
    runtime.decision_host = object()
    with pytest.raises(RuntimeError):
        plugin.register(runtime)
    assert not runtime.routers and existing_world(runtime) is None
    del runtime.decision_host
    plugin.register(runtime)
    _assert_routes(runtime)
    with TestClient(create_app(runtime)) as client:
        listing = client.get(CASES, headers=identity())
        assert listing.status_code == 200 and len(listing.json()["items"]) == 2
        assert client.get("/api/v1/research-candidates", headers=identity()).status_code == 200
        assert client.get("/api/v1/catalog/portfolios", headers=identity("research-supervisor")).status_code == 200


def _post_signed(client, path, body, *, secret=_SIGNING_KEY, key=None):
    raw = json.dumps(body, ensure_ascii=False).encode()
    timestamp, nonce = str(int(time())), uuid4().hex
    material = f"{timestamp}\n{nonce}\nPOST\n{path}\n{sha256(raw).hexdigest()}".encode()
    return client.post(path, content=raw, headers={
        "Content-Type": "application/json", "Idempotency-Key": key or f"event:{uuid4()}",
        "X-Integration-Key-Id": plugin.SYNTHETIC_PANTHEON_KEY_ID,
        "X-Webhook-Timestamp": timestamp, "X-Webhook-Nonce": nonce,
        "X-Webhook-Signature": hmac.new(secret, material, sha256).hexdigest(),
    })


def test_m05_and_catalog_use_the_same_host_tenant_and_verifier(pg):
    runtime = _configured(pg)
    plugin.register(runtime)
    with TestClient(create_app(runtime)) as client:
        for path, body, repository, collection in (
            ("/api/v1/research-candidates", candidate_body(external_event_id=str(uuid4())),
             runtime.pantheon_repository, "candidates"),
            ("/api/v1/catalog/intake", catalog_snapshot(str(uuid4()), source_version=1),
             runtime.catalog_repository, "records"),
        ):
            denied = _post_signed(client, path, body, secret=plugin.SYNTHETIC_PANTHEON_SECRET)
            assert denied.status_code == 401 and not getattr(repository.snapshot(), collection)
            accepted = _post_signed(client, path, body)
            assert accepted.status_code == 202, accepted.text
            assert list(getattr(repository.snapshot(), collection)) == [(pg.tenant, accepted.json()["id"])]

        assert client.get("/api/v1/research-candidates").status_code == 200
        auth = runtime.authenticator
        auth.principal = replace(auth.principal, roles=frozenset({"product_operator"}))
        assert client.get("/api/v1/catalog/portfolios").status_code == 200
        auth.principal = replace(auth.principal, tenant_id=UUID(OTHER))
        assert client.get("/api/v1/catalog/portfolios").status_code == 403
        assert _counts(pg) == (0, 0, 0, 0, 0)


def test_signed_ingress_and_action_receipts_are_scoped(pg):
    _register_actor(pg, PANTHEON_ACTOR, "service")
    runtime = _configured(pg)
    plugin.register(runtime)
    auth = runtime.authenticator
    analyst = auth.principal
    event = _event_body()
    with TestClient(create_app(runtime)) as client:
        denied = _post_signed(client, EVENTS, event, secret=plugin.SYNTHETIC_PANTHEON_SECRET)
        assert denied.status_code == 401 and denied.json()["code"] == "INTEGRATION_SIGNATURE_INVALID"
        assert _counts(pg) == (0, 0, 0, 0, 0)
        received = _post_signed(client, EVENTS, event, key="ingest:original")
        assert received.status_code == 202 and received.json()["status"] == "accepted"
        repeat = _post_signed(client, EVENTS, event, key="ingest:original")
        assert repeat.status_code == 202 and repeat.headers["Idempotency-Replayed"] == "true"
        assert repeat.json() == {**received.json(), "status": "duplicate"}
        assert _counts(pg) == (1, 1, 0, 1, 1)

        case = f"{CASES}/{received.json()['decision_case_id']}"
        endpoint = case + "/actions"
        command = {"action": "take", "reason": "接手合成研究案"}
        headers = {"If-Match": '"1"', "Idempotency-Key": "action:take"}
        assert client.get(case).headers["ETag"] == '"1"'
        missing = client.post(endpoint, headers={"Idempotency-Key": "action:take"}, json=command)
        assert missing.status_code == 428 and missing.json()["code"] == "DECISION_VERSION_REQUIRED"
        auth.principal = replace(analyst, roles=frozenset({"analyst_reviewer"}))
        assert client.get(case).status_code == 200
        assert client.post(endpoint, headers=headers, json=command).status_code == 403
        auth.principal = analyst
        accepted = client.post(endpoint, headers=headers, json=command)
        assert accepted.status_code == 200 and accepted.headers["ETag"] == '"2"'
        assert accepted.headers["Idempotency-Replayed"] == "false"
        stale = client.post(endpoint, headers={**headers, "Idempotency-Key": "action:stale"}, json=command)
        assert stale.status_code == 412 and stale.json()["code"] == "DECISION_VERSION_STALE"
        conflict = client.post(endpoint, headers=headers, json={**command, "reason": "另一個原因"})
        assert conflict.status_code == 409 and conflict.json()["code"] == "DECISION_IDEMPOTENCY_CONFLICT"

        auth.principal = replace(analyst, tenant_id=UUID(OTHER))
        assert client.get(CASES).json()["items"] == []
        assert client.get(case).status_code == 404
        assert client.post(endpoint, headers=headers, json=command).status_code == 404
        auth.principal = replace(analyst, enabled=False)
        assert client.get(case).status_code == 403
        assert client.post(endpoint, headers=headers, json=command).status_code == 403
        auth.principal = analyst
        replay = client.post(endpoint, headers=headers, json=command)
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == accepted.json()
        assert _counts(pg) == (1, 2, 1, 2, 2)


def _read_and_replay(dsn, tenant, case, headers, command):
    runtime = _configured(SimpleNamespace(dsn=dsn, tenant=tenant))
    plugin.register(runtime)
    with TestClient(create_app(runtime)) as client:
        current = client.get(case)
        receipt = client.post(case + "/actions", headers=headers, json=command)
        assert current.status_code == receipt.status_code == 200
        assert current.headers["ETag"] == '"3"' and receipt.headers["ETag"] == '"2"'
        assert receipt.headers["Idempotency-Replayed"] == "true"
        return os.getpid(), current.json(), receipt.json()


def test_outage_then_recover_and_replay_in_fresh_process(pg, cluster, tmp_path, monkeypatch):
    sqlite = tmp_path / "forbidden.db"
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", str(sqlite))
    _register_actor(pg, PANTHEON_ACTOR, "service")
    runtime = _configured(pg)
    plugin.register(runtime)
    with TestClient(create_app(runtime)) as client:
        event = _event_body()
        received = _post_signed(client, EVENTS, event)
        assert received.status_code == 202
        case = f"{CASES}/{received.json()['decision_case_id']}"
        endpoint = case + "/actions"
        command = {"action": "take", "reason": "接手"}
        headers = {"If-Match": '"1"', "Idempotency-Key": "action:original"}
        original = client.post(endpoint, headers=headers, json=command)
        assert original.status_code == 200 and original.headers["ETag"] == '"2"'
        next_headers = {"If-Match": '"2"', "Idempotency-Key": "action:next"}
        supplement = {"action": "request_evidence", "reason": "請補來源"}
        name = sql.Identifier(pg.db.info.dbname)
        with psycopg.connect(cluster[0], dbname="template1", autocommit=True) as admin:
            admin.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(name))
            try:
                for response in (
                    client.get(CASES),
                    client.post(endpoint, headers=headers, json=command),
                    client.post(endpoint, headers=next_headers, json=supplement),
                ):
                    assert response.status_code == 503
                    assert response.json()["code"] == "DECISION_PERSISTENCE_UNAVAILABLE"
                assert _counts(pg) == (1, 2, 1, 2, 2)
            finally:
                admin.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS true").format(name))

        assert client.get(case).headers["ETag"] == '"2"'
        recovered = client.post(endpoint, headers=next_headers, json=supplement)
        assert recovered.status_code == 200 and recovered.headers["ETag"] == '"3"'
        assert recovered.headers["Idempotency-Replayed"] == "false"

    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        pid, current, receipt = pool.submit(_read_and_replay, pg.dsn, pg.tenant, case, headers, command).result()
    assert pid != os.getpid() and current == recovered.json() and current["event"] == event
    assert receipt == original.json()
    assert _counts(pg) == (1, 3, 2, 3, 3)
    assert not sqlite.exists()
