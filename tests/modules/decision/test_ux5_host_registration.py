"""UC-05 through M05 discovery. Only Decision storage runs against PostgreSQL."""
from __future__ import annotations

from pathlib import Path
import sys
from uuid import UUID

ROOT = Path(__file__).resolve().parents[3]
for entry in (ROOT / "apps/api/src", Path(__file__).resolve().parent):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from longhao_platform.types import Principal
from modules.catalog import CatalogRepository
from modules.pantheon_intake import plugin
from modules.pantheon_intake.repository import InMemoryRepository
from test_ux5_persistent_composition import _Authenticator, _host, _runtime
from test_ux5_postgres_recovery import ANALYST, cluster, pg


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
    runtime.decision_host = _host(pg)
    runtime.pantheon_repository = _Candidates()
    runtime.catalog_repository = _Catalog()
    return runtime


def test_m05_registers_decision_once(pg):
    runtime = _configured(pg)
    plugin.register(runtime)
    operations = [route.operation_id for router in runtime.routers for route in router.routes]
    assert operations.count("list_decision_cases") == 1
