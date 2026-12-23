"""UX5-ATTRIBUTION-DEV-12. ``plugin.register`` on the production PostgreSQL repository, and
per-event lease isolation. LONGHAO_TEST_DATABASE_URL names a disposable server (only databases
and a login role created here are used, then dropped); without it a private cluster is started.
A missing PostgreSQL is a failure, never a skip. Every identity, asset and key is synthetic."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import json
import os
import time
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
import pytest

from conftest import (
    HANDOFF_EVIDENCE, HR_EVIDENCE, OTHER_TENANT, SALES_A, SALES_B, SUPERVISOR, SUPERVISOR_B, TENANT,
    contract_effective_envelope, seed_policy,
)
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Principal
from modules.ownership_pool import plugin
from modules.ownership_pool.domain import ConflictError, DependencyUnavailableError, utc_now, wire_time
from modules.ownership_pool.http import create_proposed_claim_receipt_router
from modules.ownership_pool.ports import FakeEvidencePort, FakeRestrictionPort
from modules.ownership_pool.postgres_repository import PostgresRepository
from modules.ownership_pool.repository import InMemoryRepository
from modules.ownership_pool.service import OwnershipPoolService
from test_ux5_postgres_recovery import (
    OTHER_SALES, OTHER_SUPERVISOR, RETENTION, SCHEMA, STORED, FixtureProtection, _cluster, _seed, counts, new_customer, stored,
)
from workers.tasks.ownership_pool.consumer import M11EventConsumer
from workers.tasks.ownership_pool.tasks import OutboxPublisher, RetryableTaskError, UnknownExternalResult

KEY = "claim_pool_customer:composed-0001"
UNSERVED_TENANT = "10000000-0000-0000-0000-000000000003"
AUDIT = "core.audit_event"
BATCH = 4


# ---- disposable database -----------------------------------------------------


@pytest.fixture(scope="module")
def cluster():
    shared = os.environ.get("LONGHAO_TEST_DATABASE_URL")
    if shared:
        yield from _prepared(shared)
    else:
        with _cluster() as uri:
            yield from _prepared(uri)


def _prepared(uri):
    server = SimpleNamespace(uri=uri, name="m11_comp_" + uuid4().hex, password=uuid4().hex)
    name = sql.Identifier(server.name)
    with psycopg.connect(uri, autocommit=True) as admin:
        assert admin.info.server_version >= 160000
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(name))
        try:
            with psycopg.connect(uri, dbname=server.name, autocommit=True) as db:
                for path in SCHEMA:
                    db.execute(path.read_text(encoding="utf-8"))
                _seed(db)
            admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {} IN ROLE longhao_m11").format(
                name, sql.Literal(server.password)))
            yield server
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(name))
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(name))


@pytest.fixture
def pg(cluster, request, capsys):
    name = "m11_comp_" + uuid4().hex
    with psycopg.connect(cluster.uri, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(cluster.name)))
        try:
            with psycopg.connect(cluster.uri, dbname=name, autocommit=True, row_factory=dict_row) as db:
                with capsys.disabled():  # the hosted log then lists every case that really used PostgreSQL
                    print(f"\nM11 composition PG {db.info.server_version} {request.node.name}")
                yield SimpleNamespace(
                    db=db, admin=admin, name=name,
                    dsn=make_conninfo(cluster.uri, user=cluster.name, password=cluster.password, dbname=name),
                )
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


# ---- configured host ---------------------------------------------------------


class HostPorts:
    """Declares itself trusted for this test only. No network, KMS or identity provider."""

    is_fake = False
    _protection = FixtureProtection()
    people = {
        actor: Principal(UUID(actor), UUID(tenant), actor, frozenset(roles.split()), kind)
        for actor, tenant, roles, kind in (
            (SUPERVISOR, TENANT, "sales_supervisor", "human"), (SUPERVISOR_B, TENANT, "sales_supervisor", "human"),
            (SALES_A, TENANT, "sales", "human"), (SALES_B, TENANT, "sales", "human"),
            (OTHER_SALES, OTHER_TENANT, "sales", "human"), (OTHER_SUPERVISOR, OTHER_TENANT, "sales_supervisor", "human"),
        )
    }
    people["unserved"] = replace(people[SALES_A], tenant_id=UUID(UNSERVED_TENANT))
    people["disabled"] = replace(people[SALES_A], enabled=False)
    people["customer"] = replace(people[SALES_A], actor_type="customer")

    def authenticate(self, request):
        principal = self.people.get(request.headers.get("authorization"))
        if principal is None:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        return principal

    def seal(self, *args):
        return self._protection.seal(*args)

    def unseal(self, *args):
        return self._protection.unseal(*args)

    def exists(self, tenant_id, asset_id):
        return asset_id in {HR_EVIDENCE, HANDOFF_EVIDENCE}

    def is_restricted(self, tenant_id, customer_id):
        return False


def repository(pg, tenant=TENANT, protection=None) -> PostgresRepository:
    return PostgresRepository(pg.dsn, tenant, protection or HostPorts(), receipt_retention=RETENTION)


def bare_runtime(ports, environment="production", synthetic=False) -> PlatformRuntime:
    config = PlatformConfig(environment=environment, synthetic_providers=synthetic, allow_missing_modules=False)
    return PlatformRuntime.bootstrap(config, authenticator=ports, discover_modules=False)


def start(pg, environment="production") -> SimpleNamespace:
    """One process start. Two starts share nothing but the database."""
    ports = HostPorts()
    runtime = bare_runtime(ports, environment)
    runtime.m11_host = plugin.M11Host((repository(pg), repository(pg, OTHER_TENANT)), ports, ports)
    registered = []
    build = plugin.create_fastapi_router
    with pytest.MonkeyPatch.context() as patch:
        # Observes what register() mounts; the real router is still built and used.
        patch.setattr(plugin, "create_fastapi_router", lambda *args: registered.append(args) or build(*args))
        plugin.register(runtime)
    assert len(runtime.routers) == 1 and existing_world(runtime) is None
    # The lookup is unpublished, so it is mounted beside the app on the registered service.
    proposed = FastAPI()
    proposed.include_router(create_proposed_claim_receipt_router(*registered[0]), prefix="/api/v1")
    return SimpleNamespace(
        ports=ports, repository=runtime.m11_host.repositories[0], client=TestClient(create_app(runtime)),
        lookup=TestClient(proposed),
    )


def send(app, actor, method, path, body=None, *, key=None, version=None, raw=None):
    headers = {"Authorization": actor, "Content-Type": "application/json"}
    if key:
        headers["Idempotency-Key"] = key
    if version:
        headers["If-Match"] = f'"{version}"'
    content = raw if raw is not None else json.dumps(body).encode() if body is not None else None
    return app.client.request(method, "/api/v1" + path, content=content, headers=headers)


def approve_policy(app, maker=SUPERVISOR, checker=SUPERVISOR_B) -> None:
    path = "/ownership/company-pool-policies"
    draft = send(app, maker, "POST", path, {"lapse_days": 7, "departure_immediate": True}, key="policy-draft-0001")
    assert draft.status_code == 201, draft.text
    approved = send(app, checker, "POST", f"{path}/{draft.json()['id']}/approval", {"decision": "approve"},
                    key="policy-approve-0001", version=1)
    assert approved.status_code == 200, approved.text


def pooled(pg, app):
    """A first contract without an owner puts the customer in the company pool."""
    customer, now = new_customer(pg), utc_now()
    consumer = M11EventConsumer(app.repository, app.ports)
    consumer.consume(contract_effective_envelope(customer, str(uuid4()), starts_at=now, ends_at=now + timedelta(days=365)))
    return next(entry for entry in app.repository.snapshot().pool_entries.values() if entry.customer_id == customer)


def claim_bytes(actor, **overrides) -> bytes:
    due = wire_time(utc_now() + timedelta(days=7))
    return json.dumps({"salesperson_id": actor, "first_contact_due_at": due, "reason_code": "pool_claim", **overrides}).encode()


def claim(app, actor, entry, raw, *, key=KEY, version=None):
    return send(app, actor, "POST", f"/ownership/pool-entries/{entry.id}/claim", raw=raw, key=key, version=version or entry.version)


def original_receipt(app, actor, entry, raw, *, key=KEY):
    return app.lookup.get(f"/api/v1/ownership/pool-entries/{entry.id}/claim-receipt", headers={
        "Authorization": actor, "X-Original-Customer-Id": entry.customer_id, "X-Original-Idempotency-Key": key,
        "X-Original-If-Match": f'"{entry.version}"', "X-Original-Body-SHA256": sha256(raw).hexdigest(),
    })


# ---- restart -----------------------------------------------------------------


@pytest.mark.parametrize("environment", ["production", "test"])
def test_a_restarted_host_reads_back_the_original_claim_receipt(pg, environment):
    app = start(pg, environment)
    approve_policy(app)
    entry, raw = pooled(pg, app), claim_bytes(SALES_A)
    first = claim(app, SALES_A, entry, raw)
    assert first.status_code == 201 and first.headers["Idempotency-Replayed"] == "false", first.text
    committed = stored(pg)

    restarted = start(pg, environment)
    assert restarted.repository is not app.repository
    replay = claim(restarted, SALES_A, entry, raw)
    assert replay.headers["Idempotency-Replayed"] == "true", replay.text
    assert (replay.status_code, replay.json(), replay.headers["ETag"]) == (201, first.json(), first.headers["ETag"])
    receipt = original_receipt(restarted, SALES_A, entry, raw).json()
    assert receipt["kind"] == "accepted" and receipt["command"]["body"].encode() == raw
    assert receipt["assignment"] == {**first.json(), "allowed_actions": []}
    # Replay and lookup added no claim, receipt, audit or outbox row, and changed none.
    assert stored(pg) == committed
    history = send(restarted, SALES_A, "GET", f"/customers/{entry.customer_id}/ownership-history")
    assert [item["id"] for item in history.json()["items"]] == [first.json()["id"]]

    changed = claim(restarted, SALES_A, entry, claim_bytes(SALES_A, reason_code="another_reason"))
    assert (changed.status_code, changed.json()["code"]) == (409, "idempotency_conflict")
    assert {**stored(pg), AUDIT: None} == {**committed, AUDIT: None}


# ---- concurrency and tenants ---------------------------------------------------


def test_two_hosts_claiming_one_customer_commit_exactly_once(pg):
    apps = start(pg), start(pg)
    approve_policy(apps[0])
    entry = pooled(pg, apps[0])
    before = counts(pg)

    def hold_until_the_other_waits(tenant_id, customer_id):
        # Runs inside the winner's transaction, so both transactions really overlap.
        deadline = time.monotonic() + 8
        while not pg.db.execute("SELECT 1 FROM pg_locks WHERE locktype='advisory' AND NOT granted "
                                "AND database=(SELECT oid FROM pg_database WHERE datname=current_database())").fetchone():
            assert time.monotonic() < deadline, "the second claim never reached the tenant lock"
            time.sleep(0.01)
        return False

    for app in apps:
        app.ports.is_restricted = hold_until_the_other_waits
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(claim, app, actor, entry, claim_bytes(actor), key=f"race-{actor}")
                   for app, actor in zip(apps, (SALES_A, SALES_B))]
        won, lost = sorted((future.result(timeout=30) for future in futures), key=lambda response: response.status_code)
    assert (won.status_code, lost.status_code, lost.json()["code"]) == (201, 412, "stale_version")

    after = counts(pg)
    assert {table: after[table] - before[table] for table in STORED if after[table] != before[table]} == {
        "ownership.assignment": 1, "core.outbox": 1, "core.idempotency_record": 1, "ownership.claim_receipt_evidence": 1,
        AUDIT: 2,  # one success, one rejection
    }
    state = repository(pg).snapshot()
    assert state.current_assignment[TENANT, entry.customer_id] == won.json()["id"]
    assert state.pool_entries[TENANT, entry.id].claimed_by == won.json()["salesperson_id"]


def test_each_verified_tenant_only_reaches_its_own_storage(pg):
    app = start(pg)
    approve_policy(app)
    entry, raw = pooled(pg, app), claim_bytes(SALES_A)
    pool = "/ownership/company-pool"
    assert [row["id"] for row in send(app, SALES_A, "GET", pool).json()["items"]] == [entry.id]
    before = stored(pg)

    assert send(app, OTHER_SALES, "GET", pool).json()["items"] == []
    assert send(app, OTHER_SALES, "GET", f"/customers/{entry.customer_id}/ownership-history").json().get("items", []) == []
    foreign = claim(app, OTHER_SALES, entry, claim_bytes(OTHER_SALES))
    assert (foreign.status_code, foreign.json()["code"]) == (404, "resource_not_found")
    for caller in ("unserved", "disabled", "customer"):
        for refused in (send(app, caller, "GET", pool), claim(app, caller, entry, raw)):
            assert (refused.status_code, refused.json()["code"]) == (403, "PRINCIPAL_NOT_ALLOWED")
    assert send(app, "nobody", "GET", pool).status_code == 401
    after = stored(pg)
    assert {**after, AUDIT: None} == {**before, AUDIT: None}
    added = [row["row"]["tenant_id"] for row in after[AUDIT] if row not in before[AUDIT]]
    assert added and set(added) == {OTHER_TENANT}  # refusals are recorded for the caller's own tenant only

    # The other tenant works on its own rows, and they stay out of the first tenant.
    path = "/ownership/company-pool-policies"
    own = send(app, OTHER_SUPERVISOR, "POST", path, {"lapse_days": 9, "departure_immediate": True}, key="policy-draft-0001")
    assert own.status_code == 201, own.text
    assert [policy.lapse_days for policy in repository(pg, OTHER_TENANT).snapshot().policies.values()] == [9]
    assert [policy.lapse_days for policy in repository(pg).snapshot().policies.values()] == [7]
    assert claim(app, SALES_A, entry, raw).status_code == 201


# ---- provider mode -------------------------------------------------------------


@pytest.fixture
def no_fakes(monkeypatch):
    def forbidden(self, *args, **kwargs):
        raise AssertionError("a configured host must never build in-memory or fake components")

    for component in (InMemoryRepository, FakeEvidencePort, FakeRestrictionPort):
        monkeypatch.setattr(component, "__init__", forbidden)


def refuse(runtime) -> str:
    with pytest.raises(RuntimeError) as refused:
        plugin.register(runtime)
    assert runtime.routers == []
    return str(refused.value)


@pytest.mark.parametrize("environment", ["development", "test"])
def test_only_explicit_synthetic_mode_uses_memory(environment):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment=environment), discover_modules=False)
    plugin.register(runtime)
    binding = existing_world(runtime).modules["M11"]
    assert len(runtime.routers) == 1 and type(binding.repository) is InMemoryRepository
    assert type(binding.services["restriction"]) is FakeRestrictionPort


def test_unclear_provider_mode_or_missing_host_is_refused(no_fakes):
    host = object.__new__(plugin.M11Host)
    for environment, synthetic, configured in (
        ("production", False, None), ("test", False, None), ("development", False, None), ("test", False, object()),
        ("production", True, None), ("staging", True, None), ("staging", False, host), (None, True, None),
        ("test", None, None), ("test", "true", None), ("test", 1, None), ("test", 0, host),
        ("test", True, host), ("development", True, object()),
    ):
        runtime = SimpleNamespace(config=SimpleNamespace(environment=environment, synthetic_providers=synthetic),
                                  m11_host=configured, routers=[])
        assert "explicit provider mode" in refuse(runtime)


def test_discovery_reports_an_unconfigured_production_host_as_broken(no_fakes):
    config = PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(config, authenticator=HostPorts())
    status, = [row for row in runtime.module_statuses if row.module_id == "M11"]
    assert (status.status, status.error_code) == ("broken", "MODULE_REGISTRATION_FAILED")
    response = TestClient(create_app(runtime)).get("/api/v1/ownership/company-pool", headers={"Authorization": SALES_A})
    assert response.status_code == 404


@pytest.mark.parametrize("environment", ["production", "test", "development"])
def test_a_host_with_any_fake_or_unbound_component_is_refused(pg, monkeypatch, environment):
    ports, fakes = HostPorts(), (InMemoryRepository(), FakeEvidencePort(), FakeRestrictionPort())
    memory, evidence, restriction = fakes
    good = plugin.M11Host((repository(pg),), ports, ports)
    sealed_with_fixture = repository(pg, protection=FixtureProtection())

    class Lookalike(PostgresRepository):
        pass

    lookalike = Lookalike(pg.dsn, TENANT, ports, receipt_retention=RETENTION)
    for name, invalid in (
        ("repositories", ()), ("repositories", None), ("repositories", good.repositories[0]), ("repositories", (memory,)),
        ("repositories", (*good.repositories, memory)), ("repositories", (lookalike,)),
        ("repositories", (sealed_with_fixture,)), ("repositories", (repository(pg), repository(pg))),
        ("evidence", evidence), ("evidence", None), ("evidence", SimpleNamespace(exists=ports.exists)),
        ("evidence", SimpleNamespace(is_fake=False)), ("restriction", restriction), ("restriction", None),
        ("restriction", SimpleNamespace(is_fake=0, is_restricted=ports.is_restricted)),
    ):
        runtime = bare_runtime(ports, environment)
        runtime.m11_host = replace(good, **{name: invalid})
        assert refuse(runtime).startswith("M11 host requires")

    runtime = bare_runtime(ports, environment)
    runtime.m11_host = good
    runtime.authenticator = SimpleNamespace(authenticate=ports.authenticate)
    refuse(runtime)
    if environment != "production":  # the platform itself refuses this default in production
        runtime = PlatformRuntime.bootstrap(PlatformConfig(environment=environment, synthetic_providers=False), discover_modules=False)
        runtime.m11_host = good
        refuse(runtime)

    runtime = bare_runtime(ports, environment)
    runtime.m11_host = good
    plugin.register(runtime)
    assert len(runtime.routers) == 1


def test_an_unavailable_database_fails_startup_and_requests_without_a_fallback(pg, no_fakes):
    app = start(pg)
    approve_policy(app)
    entry, raw = pooled(pg, app), claim_bytes(SALES_A)
    before = stored(pg)
    host = plugin.M11Host((repository(pg),), app.ports, app.ports)
    allow = sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS {}")
    pg.admin.execute(allow.format(sql.Identifier(pg.name), sql.SQL("false")))

    runtime = bare_runtime(app.ports)
    runtime.m11_host = host
    assert refuse(runtime) == "M11 host PostgreSQL is unavailable"
    with pytest.raises(RuntimeError, match="connection unavailable"):
        repository(pg)
    for response in (send(app, SALES_A, "GET", "/ownership/company-pool"), claim(app, SALES_A, entry, raw)):
        assert (response.status_code, response.json()["code"]) == (503, "persistence_unavailable")
        assert pg.name not in response.text and "m11_comp" not in response.text

    pg.admin.execute(allow.format(sql.Identifier(pg.name), sql.SQL("true")))
    assert stored(pg) == before  # nothing was accepted elsewhere while the database was away
    recovered = claim(app, SALES_A, entry, raw)
    assert recovered.status_code == 201 and recovered.headers["Idempotency-Replayed"] == "false"


# ---- outbox lease isolation ------------------------------------------------------


class Bus:
    """Runs ``interrupt`` while the first event is out, then answers it with ``outcome``."""

    is_fake = True

    def __init__(self, outcome="accepted", interrupt=lambda event_id: None) -> None:
        self.outcome, self.interrupt, self.sent = outcome, interrupt, []

    def publish(self, envelope):
        self.sent.append(envelope["event_id"])
        if len(self.sent) > 1:
            return "accepted"
        self.interrupt(envelope["event_id"])
        if self.outcome == "timeout":
            raise RetryableTaskError("local_bus_timeout")
        if self.outcome != "accepted":
            raise UnknownExternalResult(envelope["event_id"])
        return "accepted"

    def lookup(self, event_id):
        return "accepted" if self.outcome == "unknown_accepted" else "not_found"


def outbox_rows(pg) -> dict[str, dict]:
    return {row["row"]["event_id"]: row["row"] for row in stored(pg)["core.outbox"]}


@pytest.fixture
def batch(pg, supervisor):
    app = SimpleNamespace(repository=repository(pg), ports=HostPorts())
    seed_policy(OwnershipPoolService(app.repository, app.ports, app.ports), supervisor)
    for _ in range(BATCH // 2):
        pooled(pg, app)  # one assignment_changed and one pool_entered event
    assert [row["status"] for row in outbox_rows(pg).values()] == ["pending"] * BATCH
    return app


@pytest.mark.parametrize("takeover", ["leased", "published"])
@pytest.mark.parametrize("outcome", ["accepted", "unknown_accepted", "timeout", "unknown_missing"])
def test_a_lost_first_lease_leaves_the_rest_of_the_batch_running(pg, batch, outcome, takeover):
    """The first two outcomes write back a completion, the last two a failure."""
    taken = {}

    def take_over(event_id):
        def change(state):
            event = state.outbox[TENANT, event_id]
            assert (event.status, event.lease_owner) == ("leased", "old-worker")
            event.status = takeover
            event.lease_owner = "new-worker" if takeover == "leased" else None
            event.lease_until = utc_now() + timedelta(seconds=30) if takeover == "leased" else None

        repository(pg).atomic(change)  # another process, another connection
        taken[event_id] = outbox_rows(pg)[event_id]

    bus = Bus(outcome, take_over)
    result = OutboxPublisher(batch.repository, bus).run_once("old-worker")

    rows, (first, *others) = outbox_rows(pg), bus.sent
    assert len(others) == BATCH - 1 and set(bus.sent) == set(rows)
    assert rows[first] == taken[first]  # every column, including version and updated_at
    assert [(rows[key]["status"], rows[key]["lease_owner"]) for key in others] == [("published", None)] * (BATCH - 1)
    assert (result.processed, result.retried, result.dead_lettered, result.lease_lost) == (BATCH - 1, 0, 0, 1)

    if takeover == "leased":  # the new owner is still able to finish it
        OutboxPublisher(repository(pg), Bus())._complete(TENANT, first, "new-worker")
    assert {row["status"] for row in outbox_rows(pg).values()} == {"published"}


def test_counts_without_a_lost_lease_are_unchanged(pg, batch):
    result = OutboxPublisher(batch.repository, Bus("timeout")).run_once("worker")
    assert (result.processed, result.retried, result.dead_lettered, result.lease_lost) == (BATCH - 1, 1, 0, 0)


@pytest.mark.parametrize("outcome", ["accepted", "timeout"])
def test_other_errors_while_writing_back_still_escape(pg, batch, outcome):
    def outage(_event_id):
        pg.db.execute("REVOKE UPDATE ON core.outbox FROM longhao_tenant_access")

    with pytest.raises(DependencyUnavailableError) as failed:
        OutboxPublisher(batch.repository, Bus(outcome, outage)).run_once("worker")
    assert failed.value.code == "persistence_unavailable"
    assert [row["status"] for row in outbox_rows(pg).values()] == ["leased"] * BATCH


@pytest.mark.parametrize("outcome", ["accepted", "timeout"])
def test_another_conflict_code_is_not_mistaken_for_a_lost_lease(pg, batch, outcome):
    def broken_rule(_event_id):
        pg.db.execute("CREATE FUNCTION public.refuse() RETURNS trigger LANGUAGE plpgsql AS "
                      "$$ BEGIN RAISE EXCEPTION 'refused' USING ERRCODE='23514'; END $$")
        pg.db.execute("CREATE TRIGGER refuse BEFORE UPDATE ON core.outbox FOR EACH ROW EXECUTE FUNCTION public.refuse()")

    with pytest.raises(ConflictError) as failed:
        OutboxPublisher(batch.repository, Bus(outcome, broken_rule)).run_once("worker")
    assert failed.value.code == "ownership_rule_conflict"


def test_an_error_raised_by_the_publisher_itself_still_escapes(batch):
    def misuse(_event_id):
        raise ConflictError("not a write-back", code="worker_lease_lost")

    with pytest.raises(ConflictError):
        OutboxPublisher(batch.repository, Bus("accepted", misuse)).run_once("worker")
