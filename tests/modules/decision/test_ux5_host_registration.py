"""UC-05 through M05 discovery. Only Decision storage runs against PostgreSQL."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from hashlib import sha256
import hmac
import json
from pathlib import Path
from secrets import token_bytes
import sys
from time import time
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

    for name in ("InMemoryRepository", "CatalogRepository", "FakeWebhookSignatureVerifier"):
        monkeypatch.setattr(plugin, name, forbidden)
    monkeypatch.setattr("modules.decision.synthetic.register", forbidden)
    plugin.register(runtime)
    _assert_routes(runtime)
    with pytest.raises(PlatformError) as error:
        plugin.register(runtime)
    assert error.value.code == "DUPLICATE_ROUTER"
    _assert_routes(runtime)
    assert existing_world(runtime) is None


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
