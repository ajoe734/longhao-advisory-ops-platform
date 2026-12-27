"""Exercise the actual discovery hook. No product server, network adapter or live secret."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID

from fastapi.testclient import TestClient
import pytest

from conftest import OPERATOR, TENANT
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Principal
from modules.customer_identity_application import plugin
from modules.customer_identity_application.composition import M01Host
from modules.customer_identity_application.ports import FakeCustomerSources, FakeEvidenceStore, FakeIdentityProvider
from modules.customer_identity_application.postgres_repository import PostgresRepository
from modules.customer_identity_application.repository import InMemoryRepository
from test_ux5_postgres_repository import (
    ADAPTER, OTHER, RID, WORKER, _body, _ingest, cluster, pg,
)
from workers.tasks.customer_identity_application.tasks import (
    LegendFlowCorrectionWorker, LocalEventBus, LocalLegendFlowCorrectionAdapter, OutboxPublisher, TaskRunner,
)


@pytest.mark.parametrize("environment,synthetic", [
    ("production", False), ("production", True), ("test", False), ("development", False),
    ("development", "true"), ("test", None), ("unknown", True),
])
def test_register_requires_unambiguous_configuration_before_mount(environment, synthetic):
    runtime = SimpleNamespace(config=SimpleNamespace(environment=environment, synthetic_providers=synthetic))
    with pytest.raises(RuntimeError, match="host configuration"):
        plugin.register(runtime)
    assert existing_world(runtime) is None


def test_explicit_synthetic_world_only():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    plugin.register(runtime)
    world = existing_world(runtime)
    assert isinstance(world.modules["M01"].repository, InMemoryRepository)
    assert world.service("M01", "identity_provider").is_fake
    assert len(runtime.routers) == 1
    assert [s.name for s in runtime.work_item_sources] == ["legendflow_registrations"]
    mixed = PlatformRuntime.bootstrap(PlatformConfig(environment="development"), discover_modules=False)
    mixed.m01_host = object()
    with pytest.raises(RuntimeError):
        plugin.register(mixed)
    assert not mixed.routers and not mixed.work_item_sources


class HostContract:
    """Test-only implementation of host trust declarations. All external I/O is forbidden."""
    is_fake = False
    principal = Principal(UUID(OPERATOR), UUID(TENANT), "fixture", frozenset({"cms_operator"}))

    def authenticate(self, request):
        return self.principal

    def customer_for(self, principal):
        assert principal == self.principal
        return None

    def _unexpected(self, *args):
        pytest.fail("no external adapter calls in this registration test")

    verify = is_account_proof = exists = customer_authored = merge_allowed = content_sha256 = content_size = answers = snapshots = _unexpected
    request_correction = lookup_correction = publish = lookup = seal = unseal = _unexpected


def _runtime(pg):
    ports = HostContract()
    config = PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(config, authenticator=ports, discover_modules=False)
    store = PostgresRepository(pg.dsn, ports, receipt_retention=timedelta(days=1))
    runtime.m01_host = M01Host(store, ports, ports, ports, ports, ports, ports, b"x"*32)
    return runtime


def test_mounted_configured_host_reads_persistent_original_and_reauthenticates(pg):
    original = _ingest(pg.service(), _body(1))
    runtime = _runtime(pg)
    plugin.register(runtime)
    assert existing_world(runtime) is None
    assert [source.name for source in runtime.work_item_sources] == ["legendflow_registrations"]
    workers = runtime.m01_host.workers_for(TENANT, ADAPTER.actor_id)
    for handler in (workers.consumer, workers.corrections, workers.jobs, workers.outbox):
        assert handler.repository is runtime.m01_host.repository and handler.scope == WORKER
    auth = runtime.authenticator
    path = "/api/v1/legendflow/registrations/" + RID
    with TestClient(create_app(runtime)) as client:
        receipt = client.get(path)
        assert receipt.status_code == 200 and receipt.headers["etag"] == '"1"'
        assert receipt.json()["event_id"] == original.data["event_id"]
        assert client.get("/api/v1/legendflow/registration-work-items").json()["items"][0]["id"] == RID
        auth.principal = replace(auth.principal, tenant_id=UUID(OTHER))
        assert client.get(path).status_code == 404
        auth.principal = replace(auth.principal, roles=frozenset({"sales"}))
        assert client.get(path).status_code == 403
        auth.principal = replace(auth.principal, enabled=False)
        assert client.get(path).status_code == 403
        auth.principal = replace(auth.principal, enabled=True, actor_type="customer")
        # A missing verified member link cannot fall back to the actor UUID.
        problem = client.get("/api/v1/customers/" + OPERATOR)
        assert problem.status_code == 403 and problem.json()["code"] == "CUSTOMER_BINDING_REQUIRED"


def test_missing_unmarked_and_synthetic_adapters_refused_before_mount(pg):
    runtime = _runtime(pg)
    host = runtime.m01_host
    assert "x"*32 not in repr(host)
    for key, invalid in (
        ("repository", InMemoryRepository()), ("repository", pg.service().repository),
        ("identity_provider", SimpleNamespace(is_fake=False, verify=host.identity_provider.verify)),
        ("identity_provider", FakeIdentityProvider(set(), "fixture")), ("identity_provider", None),
        ("evidence", FakeEvidenceStore()), ("customer_sources", FakeCustomerSources()),
        ("bindings", SimpleNamespace(customer_for=lambda p: str(p.actor_id))),
        ("publisher", LocalEventBus()), ("corrections", LocalLegendFlowCorrectionAdapter()),
        ("corrections", SimpleNamespace(is_fake=False, request_correction=lambda p: None)),
        ("hmac_key", b"short"), ("hmac_key", None),
    ):
        runtime.m01_host = replace(host, **{key: invalid})
        with pytest.raises(RuntimeError):
            plugin.register(runtime)
        with pytest.raises(RuntimeError):
            runtime.m01_host.workers_for(TENANT, ADAPTER.actor_id)
        assert not runtime.routers and not runtime.work_item_sources and existing_world(runtime) is None
    runtime.m01_host = host
    runtime.authenticator = SyntheticAuthenticator()
    with pytest.raises(RuntimeError):
        plugin.register(runtime)
    assert not runtime.routers and existing_world(runtime) is None


def test_direct_persistent_workers_cannot_bypass_host_checks(pg):
    store = _runtime(pg).m01_host.repository
    with pytest.raises(RuntimeError, match="service actor"):
        TaskRunner(store)
    with pytest.raises(RuntimeError, match="service actor"):
        TaskRunner(store, scope=replace(WORKER, actor_type="human"))
    with pytest.raises(RuntimeError, match="trusted"):
        OutboxPublisher(store, LocalEventBus(), scope=WORKER)
    with pytest.raises(RuntimeError, match="trusted"):
        LegendFlowCorrectionWorker(store, LocalLegendFlowCorrectionAdapter(), scope=WORKER)
