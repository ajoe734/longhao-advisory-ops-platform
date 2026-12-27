"""UX5-MEMBER-DEV-9: MemberPortfolioService over PostgreSQL, in a disposable Unix socket cluster.

Formal migrations, the ux-v4 proposal and this card's SQL are applied as shipped. Identities,
eligibility, sources, decisions and the audit chain port are synthetic. No environment DSN is read.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import multiprocessing
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.bus import CommandBus
from longhao_platform.contracts import EventCatalog, PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.store import InMemoryAtomicStore, _sha256
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.types import Command, HandlerResult, PlatformError
from modules.member_portfolio.http import create_router
from modules.member_portfolio.ports import MemberDecisionReference, MemberService, MemberSourceSnapshot
from modules.member_portfolio.postgres_repository import PostgresConfig, PostgresRepository
from modules.member_portfolio.service import (
    AGGREGATE, ANALYSIS, BIND_SOURCE, POLICY_SHA256, POLICY_VERSION, REPORT_ADOPTION, REPORTING,
    SET_AUTHORIZATION, MemberPortfolioService, portfolio_ref,
)
from modules.member_portfolio.synthetic import SyntheticMemberInputs
from qa.test_ux_v4_member_portfolio import ApprovedMemberPortfolioAuthority

DB = Path(__file__).resolve().parents[3] / "database"
CATALOG = EventCatalog.load(DB.parent / "events/registry.json")
VALID_UNTIL = datetime.now(timezone.utc) + timedelta(days=1)
UNAVAILABLE = "MEMBER_PORTFOLIO_PERSISTENCE_UNAVAILABLE"
OTHER = UUID("10000000-0000-0000-0000-000000000002")
CONTRACT = UUID("70000000-0000-0000-0000-000000000001")
SECOND = UUID("70000000-0000-0000-0000-000000000002")
CUSTOMERS = {"member-a": UUID("71000000-0000-0000-0000-000000000001"),
             "member-b": UUID("71000000-0000-0000-0000-000000000002")}
CONTRACTS = {CONTRACT: CUSTOMERS["member-a"], SECOND: CUSTOMERS["member-b"]}
MEMBER, MEMBER_B, SUPERVISOR, ADVISOR = (
    PERSONAS_BY_KEY[key].principal()
    for key in ("member-a", "member-b", "member-portfolio-supervisor", "member-portfolio-advisor")
)
TABLES = ("contract.member_portfolio_workspace", "contract.member_portfolio_authorization",
          "contract.member_portfolio_source_revision", "contract.member_portfolio_adoption_report",
          "core.audit_event", "core.outbox", "core.idempotency_record")
HISTORIES = TABLES[1:4]


# -- synthetic ports and composition -------------------------------------------


SERVICE_VALID_UNTIL = datetime.now(timezone.utc) + timedelta(days=30)


class Eligibility:
    """Fixed M01/M02 facts. Everything the store must remember is absent from here."""

    def contracts(self, tenant_id):
        return tuple(self.contract(tenant_id, uid) for uid in CONTRACTS)

    def contract(self, tenant_id, contract_id):
        if contract_id not in CONTRACTS:
            return None
        return MemberService(contract_id, CONTRACTS[contract_id], UUID(int=contract_id.int + 9), 1,
                             SERVICE_VALID_UNTIL)

    def owned_contract_ids(self, tenant_id, customer_id):
        return tuple(uid for uid, owner in CONTRACTS.items() if owner == customer_id)

    def profile_version(self, tenant_id, customer_id):
        return 3

    def customer_for(self, tenant_id, member_id):
        return {MEMBER.actor_id: CUSTOMERS["member-a"], MEMBER_B.actor_id: CUSTOMERS["member-b"]}.get(member_id)

    def advisor_is_authorized(self, tenant_id, actor_id):
        return actor_id == ADVISOR.actor_id


class SyntheticChain:
    """Test double: M02 cannot SELECT core.audit_event, so the platform owns the chain head."""

    @staticmethod
    def lock_prior_hash(db, tenant):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(tenant),))
        return db.execute("SELECT core.member_fixture_prior() AS prior").fetchone()["prior"]


def source(number, *, tenant=TENANT, customer="member-a"):
    at = datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(hours=number)
    return MemberSourceSnapshot(
        UUID(int=number, version=4), tenant, CUSTOMERS[customer], 3, "synthetic-agent", f"synthetic-holdings-{number}",
        "authorized_member_snapshot", at, at, VALID_UNTIL,
        sha256(str(number).encode()).hexdigest(), "synthetic-conditions",
    )


def compose(store, inputs=None):
    """The wiring a formal host would use: one store behind both the service and its bus."""
    inputs = inputs or SyntheticMemberInputs()
    return MemberPortfolioService(SimpleNamespace(store=store, commands=CommandBus(store)), Eligibility(), inputs)


def repository(dsn):
    return PostgresRepository(CATALOG, PostgresConfig(dsn, SyntheticChain()))


def restart(dsn, inputs=None):
    return compose(repository(dsn), inputs)


def grant(version, scopes=(ANALYSIS, REPORTING), key=None, contract=CONTRACT):
    return Command(SET_AUTHORIZATION, AGGREGATE, contract, version, key or f"grant-{uuid4()}", {
        "scopes": list(scopes), "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256})


def bind(service, version, row, key=None, contract=CONTRACT):
    service.inputs.register_source(row)
    return Command(BIND_SOURCE, AGGREGATE, contract, version, key or f"bind-{uuid4()}", {
        "source_snapshot_id": str(row.id), "advisor_id": str(ADVISOR.actor_id)})


def adopt(version, decision, key=None, **fields):
    return Command(REPORT_ADOPTION, AGGREGATE, CONTRACT, version, key or f"adopt-{uuid4()}", {
        "decision_id": str(decision.id), "adoption": "adopted", "executed_at": None, **fields})


def publish(service):
    row = service.lookup_binding(TENANT, portfolio_ref(TENANT, CONTRACT))
    at = datetime.now(timezone.utc)
    decision = MemberDecisionReference(
        uuid4(), TENANT, row.member_portfolio_ref, row.customer_id, row.agent_ref, row.authorization_id,
        row.profile_version, row.source_snapshot_id, at, "shared", uuid4(), uuid4(), at, row.customer_id)
    service.inputs.register_decision(decision)
    return decision


def refused(status, code, call, *args, **kwargs):
    with pytest.raises(PlatformError) as error:
        call(*args, **kwargs)
    assert (error.value.status, error.value.code) == (status, code)
    return error.value


# -- disposable cluster --------------------------------------------------------


@contextmanager
def _cluster():
    # Same isolated modes as M01 test_ux5_postgres_repository, but a missing server is a failure.
    with TemporaryDirectory(prefix="m02mp-") as root:
        try:
            import pgserver
        except ImportError:
            bins = [p.parent for p in Path("/usr/lib/postgresql").glob("*/bin/initdb")
                    if int(p.parents[1].name) >= 16]
            if not bins or os.geteuid() == 0:
                pytest.fail("NOT RUN: requires an unprivileged user and PostgreSQL 16+ or pgserver")
            pg = max(bins, key=lambda path: int(path.parent.name))
            data = Path(root) / "data"
            subprocess.run([pg / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8"], check=True)
            ctl = [pg / "pg_ctl", "-D", data, "-w"]
            subprocess.run([*ctl, "-o", f"-h '' -k {root}", "-l", str(data / "log"), "start"], check=True)
            try:
                yield make_conninfo(host=root, user="postgres", dbname="postgres")
            finally:
                subprocess.run([*ctl, "-m", "fast", "stop"], check=True)
        else:
            with pgserver.get_server(str(Path(root) / "data"), cleanup_mode="delete") as server:
                yield server.get_uri()


def _seed(db, tenant):
    """Owner rows from M01/M02 that the four tables reference."""
    def add(table, **values):
        db.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(*table.split(".")), sql.SQL(",").join(map(sql.Identifier, values)),
            sql.SQL(",").join(sql.Placeholder() for _ in values)), tuple(values.values()))

    asset, package, policy = uuid4(), uuid4(), uuid4()
    now = datetime.now(timezone.utc)
    add("core.tenant", id=tenant, code=str(tenant))
    for actor in (MEMBER, MEMBER_B, SUPERVISOR, ADVISOR, PERSONAS_BY_KEY["contract-operator"].principal()):
        add("core.actor", tenant_id=tenant, id=actor.actor_id, subject_ref=actor.subject, actor_type="human",
            display_label="synthetic")
    add("core.retention_policy", tenant_id=tenant, id=policy, policy_code="synthetic", policy_version=1,
        trigger_event="fixture")
    add("core.object_asset", tenant_id=tenant, id=asset, storage_key="fixture", object_version="1", sha256="a" * 64,
        byte_length=1, media_type="text/plain", classification="personal", key_ref="fixture",
        retention_policy_id=policy)
    add("contract.package_version", tenant_id=tenant, id=package, package_code="synthetic", package_version=1,
        asset_id=asset, package_sha256="a" * 64, effective_from=now, proposed_by=SUPERVISOR.actor_id,
        acceptance_conditions="{}", approval_status="draft")
    for contract, customer in CONTRACTS.items():
        application, signature = uuid4(), uuid4()
        add("customer.customer", tenant_id=tenant, id=customer, status="active")
        add("customer.application", tenant_id=tenant, id=application, customer_id=customer, service_code="fixture",
            package_version_id=package, service_selections='["fixture"]')
        add("contract.customer_signature", tenant_id=tenant, id=signature, application_id=application,
            package_version_id=package, customer_id=customer, content_sha256="a" * 64, signed_file_sha256="a" * 64,
            signed_asset_id=asset, provider="fixture", provider_transaction_id=str(contract), assurance_level="aal2",
            customer_signed_at=now, evidence_asset_id=asset)
        add("contract.contract", tenant_id=tenant, id=contract, application_id=application, customer_id=customer,
            customer_signature_id=signature, contract_number=str(contract), currency="TWD", terms_snapshot="{}")


@pytest.fixture(scope="module")
def cluster():
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            for path in (*sorted((DB / "migrations").glob("*.sql")),
                         DB / "proposals/ux-v4/member_portfolio/001_member_portfolio.sql",
                         DB / "proposals/ux-v5/member/portfolio-persistence.sql"):
                db.execute(path.read_text())
            for login, role in (("fixture_m02", "longhao_m02"), ("wrong_module", "longhao_m10")):
                db.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE {}").format(
                    sql.Identifier(login), sql.Identifier(role)))
            db.execute("CREATE ROLE rls_bypass LOGIN NOSUPERUSER BYPASSRLS IN ROLE longhao_m02")
            db.execute("""
                CREATE FUNCTION core.member_fixture_prior() RETURNS text
                LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
                    SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                    ORDER BY created_at DESC LIMIT 1 $$
            """)
            for tenant in (TENANT, OTHER):
                _seed(db, tenant)
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "m02_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(uri, dbname=name, autocommit=True, row_factory=dict_row) as db:
        yield SimpleNamespace(db=db, dsn=make_conninfo(uri, user="fixture_m02", dbname=name))


def counts(pg, tenant=TENANT):
    return tuple(pg.db.execute(sql.SQL("SELECT count(*) AS n FROM {} WHERE tenant_id=%s").format(
        sql.Identifier(*table.split("."))), (tenant,)).fetchone()["n"] for table in TABLES)


def race(*calls):
    barrier = Barrier(len(calls))

    def run(call):
        barrier.wait(timeout=10)
        try:
            return call()
        except PlatformError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(run, calls))


# -- acceptance ----------------------------------------------------------------


def test_replacing_the_in_memory_store_loses_the_workspace():
    first = compose(InMemoryAtomicStore(CATALOG))
    first.execute(MEMBER, grant(0))
    first.execute(SUPERVISOR, bind(first, 1, source(1)))
    assert first.lookup_binding(TENANT, portfolio_ref(TENANT, CONTRACT)) is not None
    again = compose(InMemoryAtomicStore(CATALOG), first.inputs)
    lost = again.detail(MEMBER, CONTRACT)
    assert (lost["version"], lost["authorization_history"], lost["source_history"]) == (1, [], [])
    assert again.lookup_binding(TENANT, portfolio_ref(TENANT, CONTRACT)) is None


def _write_history(dsn):
    """Runs in its own process: nothing but PostgreSQL survives it."""
    service = restart(dsn)
    service.execute(MEMBER, grant(0, (ANALYSIS,)))
    service.execute(SUPERVISOR, bind(service, 1, source(1)))
    service.execute(MEMBER, grant(2))
    service.execute(SUPERVISOR, bind(service, 3, source(2)))


def test_another_process_reads_back_every_history_and_the_current_source(pg):
    writer = multiprocessing.get_context("spawn").Process(target=_write_history, args=(pg.dsn,))
    writer.start()
    writer.join(60)
    if writer.is_alive():
        writer.terminate()
        writer.join()
    assert writer.exitcode == 0

    service = restart(pg.dsn)
    detail = service.detail(MEMBER, CONTRACT)
    assert (detail["version"], detail["status"]) == (5, "active")
    first, second = detail["authorization_history"]
    assert (first["version"], first["scopes"], second["version"], second["scopes"]) == (
        1, [ANALYSIS], 2, [ANALYSIS, REPORTING])
    assert first["analysis_grant_id"] == second["analysis_grant_id"] and first["id"] != second["id"]
    assert [row["source_snapshot_id"] for row in detail["source_history"]] == [str(source(n).id) for n in (1, 2)]
    assert detail["portfolio"] == detail["source_history"][-1]
    assert service.lookup_binding(TENANT, portfolio_ref(TENANT, CONTRACT)).source_snapshot_id == source(2).id

    decision = publish(service)
    service.execute(MEMBER, adopt(4, decision, executed_at=decision.published_at.isoformat()))
    service.execute(MEMBER, adopt(5, decision, adoption="not_adopted"))
    before = service.detail(MEMBER, CONTRACT)
    evidence, plain = before["adoption_reports"]
    assert evidence["execution_evidence"]["source"] == "member_self_report" and plain["execution_evidence"] is None
    assert evidence["authorization_id"] == second["id"] and evidence["authorization_version"] == 2
    after = restart(pg.dsn, service.inputs).detail(MEMBER, CONTRACT)
    assert after["adoption_reports"] == before["adoption_reports"] and after["decisions"] == before["decisions"]
    assert {**after, "entitlement_valid_until": None} == {**before, "entitlement_valid_until": None}
    assert counts(pg) == (1, 2, 2, 2, 6, 6, 6)


def _masked(value):
    """Random ids and clocks differ between two runs. Everything else must not."""
    if isinstance(value, dict):
        return {key: "*" if key in {"id", "analysis_grant_id", "authorization_id", "recorded_at", "bound_at",
                                    "adoption_report_id", "source_valid_until", "executed_at"} and item is not None
                else _masked(item) for key, item in value.items()}
    return [_masked(item) for item in value] if isinstance(value, (list, tuple)) else value


def test_versions_errors_events_and_fingerprints_match_the_in_memory_store(pg):
    memory = InMemoryAtomicStore(CATALOG)
    outcomes = []
    for store in (memory, repository(pg.dsn)):
        service, seen = compose(store), []
        bus = service.runtime.commands

        def run(actor, command, through=service.execute):
            try:
                result = through(actor, command)
                seen.append((result.version, _masked(result.response), len(result.event_ids), result.replayed))
            except PlatformError as exc:
                seen.append((exc.status, exc.code, exc.detail))

        def direct(actor, command):
            return bus.execute(command, actor)

        original = grant(0, (ANALYSIS,), "parity-key-1")
        run(MEMBER, original)
        run(MEMBER, original)
        run(MEMBER, grant(0, key="parity-key-1"))
        run(MEMBER, grant(0, key="parity-key-2"))
        run(MEMBER, grant(-1, key="parity-key-3"))
        run(MEMBER, grant(1, key="short"))
        run(MEMBER, replace(original, idempotency_key="parity-key-4", expected_version=1,
                            payload={**original.payload, "noise": 1.5}))
        run(MEMBER, replace(original, idempotency_key="parity-key-5", expected_version=1,
                            payload={**original.payload, "policy_version": "old"}))
        run(SUPERVISOR, bind(service, 1, source(1), "parity-key-1"))
        run(SUPERVISOR, bind(service, 2, source(2), "parity-key-6"))
        run(SUPERVISOR, bind(service, 3, source(1), "parity-key-7"))
        run(MEMBER, grant(3, key="parity-key-8"))
        decision = publish(service)
        run(MEMBER, replace(adopt(4, decision, "parity-key-9"), payload={"decision_id": "missing", "adoption": "adopted"}))
        run(SUPERVISOR, grant(4, key="parity-key-10"), direct)
        run(replace(MEMBER, enabled=False), grant(4, key="parity-key-11"), direct)
        run(MEMBER, replace(grant(4, key="parity-key-12"), aggregate_type="other"), direct)
        run(MEMBER, grant(4, (), "parity-key-13"))
        run(MEMBER, grant(5, (), "parity-key-14"))
        aggregate = store.aggregate(TENANT, AGGREGATE, CONTRACT)
        outcomes.append((seen, aggregate.version, _masked(aggregate.state)))
    assert outcomes[0] == outcomes[1]
    codes = [row[1] for row in outcomes[0][0] if isinstance(row[1], str)]
    assert codes == [
        "IDEMPOTENCY_PAYLOAD_CONFLICT", "STALE_AGGREGATE_VERSION", "INVALID_EXPECTED_VERSION",
        "IDEMPOTENCY_KEY_REQUIRED", "NON_CANONICAL_NUMBER", "MEMBER_POLICY_STALE", "MEMBER_SOURCE_OUT_OF_ORDER",
        "MEMBER_DECISION_NOT_FOUND", "AUTHORIZATION_DENIED", "ACTOR_DISABLED", "COMMAND_AGGREGATE_MISMATCH",
        "AUTHORIZATION_NOT_FOUND"]

    names = ("event_type", "schema_version", "producer", "aggregate_type", "aggregate_id", "aggregate_version",
             "sequence_no", "classification", "payload_sha256", "payload", "status", "causation_id")
    events = pg.db.execute("SELECT * FROM core.outbox ORDER BY sequence_no").fetchall()
    assert [{name: row[name] for name in names} for row in events] == [
        {name: getattr(row, name) for name in names} for row in memory.outbox()]
    assert [row["sequence_no"] for row in events] == [1, 2, 3, 4, 5]
    names = ("actor_id", "action", "resource_type", "resource_id", "outcome", "classification", "redacted_changes")
    audits = pg.db.execute("SELECT * FROM core.audit_event ORDER BY created_at").fetchall()
    assert [{name: row[name] for name in names} for row in audits] == [
        {name: getattr(row, name) for name in names} for row in memory.audits()]
    # The stored chain is verifiable from the stored rows alone, with store.py's own material.
    prior = None
    for row in audits:
        material = {name: str(row[name]) for name in ("tenant_id", "actor_id", "action", "resource_type",
                                                      "resource_id", "correlation_id", "outcome", "classification")}
        occurred = row["occurred_at"].astimezone(timezone.utc).isoformat()
        assert row["prior_hash"] == prior and row["event_hash"] == _sha256({
            **material, "event_id": str(row["id"]), "redacted_changes": row["redacted_changes"],
            "occurred_at": occurred, "prior_hash": prior})
        prior = row["event_hash"]
    saved = pg.db.execute("SELECT idempotency_key, request_sha256 FROM core.idempotency_record").fetchall()
    assert {(row["idempotency_key"], row["request_sha256"]) for row in saved} == {
        (key[3], row.fingerprint) for key, row in memory._receipts.items()}


@pytest.mark.parametrize("table", [*TABLES, "commit"])
def test_any_failed_write_leaves_nothing_and_the_same_key_still_works(pg, table):
    service = restart(pg.dsn)
    service.execute(MEMBER, grant(0))
    service.execute(SUPERVISOR, bind(service, 1, source(1)))
    decision = publish(service)
    command = {
        TABLES[1]: lambda: (MEMBER, grant(2)),
        TABLES[2]: lambda: (SUPERVISOR, bind(service, 2, source(2))),
    }.get(table, lambda: (MEMBER, adopt(2, decision)))()
    before, state = counts(pg), service.runtime.store.aggregate(TENANT, AGGREGATE, CONTRACT)
    # The sequence is not transactional: it proves the injected failure really ran.
    pg.db.execute("CREATE SEQUENCE core.fixture_hits")
    pg.db.execute("""CREATE FUNCTION core.fixture_fail() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER AS $$
                     BEGIN PERFORM nextval('core.fixture_hits'); RAISE EXCEPTION 'fixture'; END $$""")
    target = sql.Identifier(*("core.outbox" if table == "commit" else table).split("."))
    pg.db.execute(sql.SQL(
        "CREATE CONSTRAINT TRIGGER fixture_fail AFTER INSERT ON {} DEFERRABLE INITIALLY DEFERRED "
        "FOR EACH ROW EXECUTE FUNCTION core.fixture_fail()" if table == "commit" else
        "CREATE TRIGGER fixture_fail AFTER INSERT OR UPDATE ON {} FOR EACH ROW EXECUTE FUNCTION core.fixture_fail()"
    ).format(target))
    refused(503, UNAVAILABLE, service.execute, *command)
    assert pg.db.execute("SELECT is_called FROM core.fixture_hits").fetchone()["is_called"]
    pg.db.execute(sql.SQL("DROP TRIGGER fixture_fail ON {}").format(target))
    assert counts(pg) == before
    assert restart(pg.dsn).runtime.store.aggregate(TENANT, AGGREGATE, CONTRACT) == state
    result = service.execute(*command)
    assert (result.version, result.replayed) == (3, False)


def test_first_command_failure_does_not_leave_an_empty_workspace(pg):
    pg.db.execute("ALTER TABLE core.audit_event ADD CONSTRAINT fixture_failure CHECK (false) NOT VALID")
    refused(503, UNAVAILABLE, restart(pg.dsn).execute, MEMBER, grant(0))
    assert counts(pg) == (0,) * 7


def test_state_the_tables_cannot_hold_is_refused_before_commit(pg):
    store = repository(pg.dsn)
    service = compose(store)
    service.execute(MEMBER, grant(0))
    before = counts(pg)

    def altered(change):
        def handler(current, command, principal):
            outcome = service._set_authorization(current, command, principal)
            change(outcome.state)
            return outcome
        return handler

    changes = (
        lambda state: state["authorizations"][-1].update(new_field="lost at restart"),
        lambda state: state["authorizations"][0].update(scopes=[]),
        lambda state: state["authorizations"].pop(0),
        lambda state: state["authorizations"].pop(),
        lambda state: state.pop("adoption_reports"),
    )
    for change in changes:
        refused(500, "INVALID_HANDLER_RESULT", store.execute, grant(1), MEMBER, producer="M02", handler=altered(change))
    refused(500, "INVALID_HANDLER_RESULT", store.execute, grant(1), MEMBER, producer="M02", handler=lambda *_: None)
    refused(500, "INVALID_AUDIT_CLASSIFICATION", store.execute, grant(1), MEMBER, producer="M02",
            handler=lambda *_: HandlerResult({}, (), classification="unknown"))
    refused(500, "MEMBER_PORTFOLIO_COMMAND_UNSUPPORTED", store.execute, grant(1), MEMBER, producer="M05",
            handler=service._set_authorization)
    assert counts(pg) == before


def test_replay_after_restart_returns_the_original_and_adds_nothing(pg):
    first = restart(pg.dsn)
    original = grant(0, key="replay-key-1")
    result = first.execute(MEMBER, original)
    first.execute(SUPERVISOR, bind(first, 1, source(1)))
    before = counts(pg)
    # A new correlation id is a retry of the same request, not a different one.
    replay = restart(pg.dsn).execute(MEMBER, replace(original, correlation_id=uuid4()))
    assert replay.replayed and not result.replayed
    assert (replay.aggregate_id, replay.version, replay.response, replay.event_ids) == (
        result.aggregate_id, result.version, result.response, result.event_ids)
    refused(409, "IDEMPOTENCY_PAYLOAD_CONFLICT", restart(pg.dsn).execute, MEMBER, grant(0, (ANALYSIS,), "replay-key-1"))
    refused(412, "STALE_AGGREGATE_VERSION", restart(pg.dsn).execute, MEMBER, grant(0, key="replay-key-2"))
    assert counts(pg) == before
    # The key belongs to one actor and operation: another member may use the same text.
    other = restart(pg.dsn).execute(MEMBER_B, grant(0, key="replay-key-1", contract=SECOND))
    assert not other.replayed and other.aggregate_id == SECOND


def test_receipt_lookup_matches_the_in_memory_store(pg):
    for store in (InMemoryAtomicStore(CATALOG), repository(pg.dsn)):
        service = compose(store)
        original = grant(0, key="receipt-key")
        result = service.execute(MEMBER, original)
        service.execute(SUPERVISOR, bind(service, 1, source(1)))
        seen = []
        found = store.receipt(original, MEMBER, aggregate_predicate=lambda row: seen.append(row) or True)
        assert found == replace(result, replayed=True) and seen[0].version == 2
        assert store.receipt(original, MEMBER) == found
        assert store.receipt(original, MEMBER, aggregate_predicate=lambda row: False) is None
        for command, actor in (
            (grant(0, (ANALYSIS,), "receipt-key"), MEMBER), (replace(original, idempotency_key="unknown-key"), MEMBER),
            (replace(original, idempotency_key="x"), MEMBER), (replace(original, expected_version=-1), MEMBER),
            (replace(original, expected_version=True), MEMBER), (replace(original, payload={"x": 1.5}), MEMBER),
            (replace(original, aggregate_id=SECOND), MEMBER), (replace(original, aggregate_type="other"), MEMBER),
            (original, MEMBER_B), (original, replace(MEMBER, tenant_id=OTHER)), (original, replace(MEMBER, enabled=False)),
        ):
            assert store.receipt(command, actor) is None


@pytest.mark.parametrize("version", [0, 1])
def test_two_connections_at_the_same_version_have_one_winner(pg, version):
    a, b = restart(pg.dsn), restart(pg.dsn)
    if version:
        a.execute(MEMBER, grant(0))
    before = counts(pg)
    results = race(lambda: a.execute(MEMBER, grant(version, (ANALYSIS,))),
                   lambda: b.execute(MEMBER, grant(version, (ANALYSIS, REPORTING))))
    [loser] = [row for row in results if isinstance(row, PlatformError)]
    [winner] = [row for row in results if not isinstance(row, PlatformError)]
    assert (loser.status, loser.code, winner.version) == (412, "STALE_AGGREGATE_VERSION", version + 1)
    assert tuple(new - old for new, old in zip(counts(pg), before)) == (1 - version, 1, 0, 0, 1, 1, 1)
    assert restart(pg.dsn).runtime.store.aggregate(TENANT, AGGREGATE, CONTRACT).version == version + 1


def test_two_connections_with_the_same_key_run_the_handler_once(pg):
    command = grant(0)
    results = race(*(lambda: restart(pg.dsn).execute(MEMBER, command) for _ in range(2)))
    assert sorted(row.replayed for row in results) == [False, True]
    assert results[0].event_ids == results[1].event_ids and results[0].response == results[1].response
    assert counts(pg) == (1, 1, 0, 0, 1, 1, 1)


def test_withdrawal_survives_restart_and_history_cannot_be_changed(pg):
    service = restart(pg.dsn)
    ref = portfolio_ref(TENANT, CONTRACT)
    service.execute(MEMBER, grant(0))
    service.execute(SUPERVISOR, bind(service, 1, source(1)))
    decision = publish(service)
    service.execute(MEMBER, adopt(2, decision))
    assert service.lookup_binding(TENANT, ref) is not None
    kept = service.runtime.store.aggregate(TENANT, AGGREGATE, CONTRACT).state
    service.execute(MEMBER, grant(3, ()))

    again = restart(pg.dsn, service.inputs)
    assert again.lookup_binding(TENANT, ref) is None
    assert again.withdrawable_authorizations(MEMBER, None, 10)["items"] == []
    detail = again.detail(MEMBER, CONTRACT)
    assert detail["status"] == "authorization_required" and detail["authorization"]["scopes"] == []
    assert detail["authorization_history"][:1] == kept["authorizations"]
    assert detail["source_history"] == kept["source_history"]
    assert detail["adoption_reports"] == kept["adoption_reports"]
    refused(409, "MEMBER_REPORTING_NOT_AUTHORIZED", again.execute, MEMBER, adopt(4, decision))
    head = pg.db.execute("SELECT * FROM contract.member_portfolio_workspace").fetchone()
    assert head["current_analysis_grant_id"] is None and head["version"] == 4

    before = counts(pg)
    with psycopg.connect(pg.dsn, autocommit=True) as module:
        module.execute("SET ROLE longhao_m02")
        module.execute("SELECT set_config('app.tenant_id', %s, false)", (str(TENANT),))
        for db, error in ((module, psycopg.errors.InsufficientPrivilege), (pg.db, psycopg.errors.CheckViolation)):
            for table in HISTORIES:
                name = sql.Identifier(*table.split("."))
                with pytest.raises(error):
                    db.execute(sql.SQL("UPDATE {} SET workspace_version=99").format(name))
                with pytest.raises(error):
                    db.execute(sql.SQL("DELETE FROM {}").format(name))
            with pytest.raises(error):
                db.execute("DELETE FROM contract.member_portfolio_workspace")
        for column in ("version=9", "customer_id=gen_random_uuid()", "created_at=now()"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                module.execute("UPDATE contract.member_portfolio_workspace SET " + column)
        with pytest.raises(psycopg.errors.CheckViolation):
            module.execute("UPDATE contract.member_portfolio_workspace SET member_portfolio_ref=gen_random_uuid()")
    assert counts(pg) == before


def test_missing_history_is_refused_instead_of_served_as_current(pg):
    service = restart(pg.dsn)
    service.execute(MEMBER, grant(0))
    service.execute(SUPERVISOR, bind(service, 1, source(1)))
    service.execute(SUPERVISOR, bind(service, 2, source(2)))
    pg.db.execute("ALTER TABLE contract.member_portfolio_source_revision DISABLE TRIGGER guard_row")
    pg.db.execute("DELETE FROM contract.member_portfolio_source_revision WHERE workspace_version=2")
    error = refused(503, UNAVAILABLE, service.lookup_binding, TENANT, portfolio_ref(TENANT, CONTRACT))
    assert not error.retryable


def test_other_tenants_and_modules_can_neither_read_nor_write(pg):
    service = restart(pg.dsn)
    command = grant(0, key="tenant-key")
    service.execute(MEMBER, command)
    service.execute(SUPERVISOR, bind(service, 1, source(1)))
    foreign = replace(MEMBER, tenant_id=OTHER)
    assert service.runtime.store.aggregate(OTHER, AGGREGATE, CONTRACT) is None
    assert service.lookup_binding(OTHER, portfolio_ref(TENANT, CONTRACT)) is None
    assert service.detail(foreign, CONTRACT)["authorization_history"] == []
    # The same contract id, actor and key in another tenant are independent rows.
    mine = counts(pg)
    assert not service.execute(foreign, command).replayed
    assert counts(pg) == mine and counts(pg, OTHER) == (1, 1, 0, 0, 1, 1, 1)

    with psycopg.connect(pg.dsn, autocommit=True) as db:
        flags = db.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=session_user").fetchone()
        assert flags == (False, False)
        db.execute("SET ROLE longhao_m02")
        for table in TABLES[:4]:
            assert db.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(*table.split(".")))).fetchall() == []
        db.execute("SELECT set_config('app.tenant_id', %s, false)", (str(OTHER),))
        assert db.execute("SELECT DISTINCT tenant_id FROM contract.member_portfolio_authorization").fetchall() == [(OTHER,)]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("""INSERT INTO contract.member_portfolio_workspace (tenant_id,contract_id,customer_id)
                          VALUES (%s,%s,%s)""", (TENANT, SECOND, CUSTOMERS["member-b"]))
        assert db.execute("UPDATE contract.member_portfolio_workspace SET profile_version=9 WHERE tenant_id=%s",
                          (TENANT,)).rowcount == 0
    with psycopg.connect(make_conninfo(pg.dsn, user="wrong_module"), autocommit=True) as db:
        db.execute("SELECT set_config('app.tenant_id', %s, false)", (str(TENANT),))
        for table in TABLES[:4]:
            name = sql.Identifier(*table.split("."))
            for statement in ("SELECT * FROM {}", "INSERT INTO {} DEFAULT VALUES", "DELETE FROM {}"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    db.execute(sql.SQL(statement).format(name))

    before = counts(pg)
    for login in ("postgres", "wrong_module", "rls_bypass", "missing_login"):
        denied = restart(make_conninfo(pg.dsn, user=login))
        refused(503, UNAVAILABLE, denied.lookup_binding, TENANT, portfolio_ref(TENANT, CONTRACT))
        refused(503, UNAVAILABLE, denied.runtime.commands.execute, grant(2), MEMBER)
    pg.db.execute("ALTER TABLE contract.member_portfolio_authorization NO FORCE ROW LEVEL SECURITY")
    refused(503, UNAVAILABLE, service.runtime.commands.execute, grant(2), MEMBER)
    assert counts(pg) == before


def test_denials_are_kept_without_other_writes_even_for_unregistered_actors(pg):
    bus = restart(pg.dsn).runtime.commands
    refused(403, "AUTHORIZATION_DENIED", bus.execute, grant(0), SUPERVISOR)
    unknown = replace(SUPERVISOR, actor_id=uuid4())
    refused(403, "AUTHORIZATION_DENIED", bus.execute, grant(0), unknown)
    assert counts(pg) == (0, 0, 0, 0, 2, 0, 0)
    rows = pg.db.execute("SELECT actor_id,outcome,redacted_changes FROM core.audit_event ORDER BY created_at").fetchall()
    assert rows == [
        {"actor_id": SUPERVISOR.actor_id, "outcome": "denied", "redacted_changes": {"AUTHORIZATION_DENIED": "changed"}},
        {"actor_id": None, "outcome": "denied",
         "redacted_changes": {"AUTHORIZATION_DENIED": "changed", "ACTOR_NOT_REGISTERED": "changed"}},
    ]


def test_existing_http_routes_keep_status_etag_and_replay_header(pg):
    def client():
        approvals = ApprovedMemberPortfolioAuthority()
        approvals.approve_member_portfolio()
        runtime = PlatformRuntime.bootstrap(
            PlatformConfig(environment="test"), discover_modules=False, company_approvals=approvals)
        runtime.include_router(create_router(runtime, restart(pg.dsn)))
        return TestClient(create_app(runtime))

    route = f"/api/v1/member-portfolio-workspaces/{CONTRACT}"
    body = {"scopes": [ANALYSIS], "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256}

    def send(http, key, tag, payload=body):
        return http.post(route + "/authorization", json=payload, headers={
            "Authorization": PERSONAS_BY_KEY["member-a"].authorization, "Idempotency-Key": key, "If-Match": tag})

    with client() as http:
        created = send(http, "http-key-1", '"1"')
        assert (created.status_code, created.headers["ETag"], created.headers["Idempotency-Replayed"]) == (
            200, '"2"', "false")
    with client() as http:
        replay = send(http, "http-key-1", '"1"')
        assert (replay.status_code, replay.json(), replay.headers["ETag"]) == (200, created.json(), '"2"')
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert send(http, "http-key-1", '"1"', {**body, "scopes": [ANALYSIS, REPORTING]}).status_code == 409
        assert send(http, "http-key-2", '"1"').status_code == 412
        read = http.get(route, headers={"Authorization": PERSONAS_BY_KEY["member-a"].authorization})
        assert (read.status_code, read.headers["ETag"], len(read.json()["authorization_history"])) == (200, '"2"', 1)
    assert counts(pg) == (1, 1, 0, 0, 1, 1, 1)


def test_reader_never_mixes_two_commits(pg, monkeypatch):
    service = restart(pg.dsn)
    service.execute(MEMBER, grant(0))
    fired = []

    def commit_between_reads(db, *args):
        head = execute(db, *args)
        if "FROM contract.member_portfolio_workspace" in str(args[0]) and not fired:
            fired.append(True)
            restart(pg.dsn).execute(MEMBER, grant(1))
        return head

    execute = psycopg.Connection.execute
    monkeypatch.setattr(psycopg.Connection, "execute", commit_between_reads)
    record = service.runtime.store.aggregate(TENANT, AGGREGATE, CONTRACT)
    assert fired and (record.version, len(record.state["authorizations"])) == (1, 1)
    assert service.runtime.store.aggregate(TENANT, AGGREGATE, CONTRACT).version == 2


def test_ux_v4_version_trigger_could_not_update_a_workspace(pg):
    """Smallest reproduction of why the ux-v5 SQL replaces guard_row on the workspace."""
    restart(pg.dsn).execute(MEMBER, grant(0))
    change = "UPDATE contract.member_portfolio_workspace SET profile_version=1"
    pg.db.execute("DROP TRIGGER guard_row ON contract.member_portfolio_workspace")
    pg.db.execute("""CREATE TRIGGER guard_row BEFORE UPDATE ON contract.member_portfolio_workspace
                     FOR EACH ROW EXECUTE FUNCTION core.touch_version()""")
    with pytest.raises(psycopg.errors.UndefinedColumn, match='"id"'):
        pg.db.execute(change)


def test_configuration_is_explicit_and_never_printed():
    assert "secret" not in repr(PostgresConfig("password=secret", SyntheticChain()))
    for config in (None, PostgresConfig(" ", SyntheticChain()), PostgresConfig("dbname=x", None)):
        refused(500, "MEMBER_PORTFOLIO_PERSISTENCE_INVALID", PostgresRepository, CATALOG, config)


def test_dev13_agent_claim_enforces_concurrent_cross_member_uniqueness_and_new_tables(pg):
    """G2/G3/G6/G8/G16/G18/G21 persisted and recovered across process restart."""
    from modules.member_portfolio.service import (
        COMMERCIAL, REPORT_DISCREPANCY, REQUEST_DATA_UPDATE, REQUEST_REFERENCE, RECONCILE_REFERENCE,
    )
    from modules.member_portfolio.synthetic import SyntheticExternalReferenceAdapter

    # G3: initial decline stored on contract SECOND without prior grant.
    svc = restart(pg.dsn)
    svc.execute(MEMBER_B, grant(0, scopes=(), key="decline-initial-1", contract=SECOND))
    reloaded = restart(pg.dsn)
    dec_detail = reloaded.detail(MEMBER_B, SECOND)
    assert len(dec_detail["authorization_history"]) == 1
    assert dec_detail["authorization_history"][0]["scopes"] == []

    # G16: commercial analysis scope persisted and read back cleanly.
    svc.execute(MEMBER, grant(0, scopes=(ANALYSIS, REPORTING, COMMERCIAL), key="grant-comm-1"))
    assert COMMERCIAL in restart(pg.dsn).detail(MEMBER, CONTRACT)["authorization"]["scopes"]

    # G2: concurrent bind of the exact same exclusive agent_ref by two members allows exactly one winner.
    svc.execute(MEMBER_B, grant(1, scopes=(ANALYSIS, REPORTING), key="grant-b-1", contract=SECOND))
    s1 = replace(source(10, customer="member-a"), agent_ref="shared-exclusive-agent-99")
    s2 = replace(source(11, customer="member-b"), agent_ref="shared-exclusive-agent-99")
    svc_a = restart(pg.dsn)
    svc_b = restart(pg.dsn)
    svc_a.inputs.register_source(s1)
    svc_b.inputs.register_source(s2)
    results = race(
        lambda: svc_a.execute(SUPERVISOR, Command(
            BIND_SOURCE, AGGREGATE, CONTRACT, 1, "race-agent-a",
            {"source_snapshot_id": str(s1.id), "advisor_id": str(ADVISOR.actor_id)}, uuid4(),
        )),
        lambda: svc_b.execute(SUPERVISOR, Command(
            BIND_SOURCE, AGGREGATE, SECOND, 2, "race-agent-b",
            {"source_snapshot_id": str(s2.id), "advisor_id": str(ADVISOR.actor_id)}, uuid4(),
        )),
    )
    ok_count = sum(not isinstance(r, PlatformError) for r in results)
    conflict_count = sum(isinstance(r, PlatformError) and r.code == "MEMBER_AGENT_REF_CONFLICT" for r in results)
    assert (ok_count, conflict_count) == (1, 1), results

    # G6/G8/G18: data request, same-timestamp conflict, and discrepancy survive restart.
    winner = CONTRACT if not isinstance(results[0], PlatformError) else SECOND
    winner_member = MEMBER if winner == CONTRACT else MEMBER_B
    winner_cust = "member-a" if winner == CONTRACT else "member-b"
    winner_ver = restart(pg.dsn).detail(winner_member, winner)["version"] - 1
    same_ts = s1.observed_at if winner == CONTRACT else s2.observed_at
    clash_src = replace(source(12, customer=winner_cust), observed_at=same_ts,
                        agent_ref="shared-exclusive-agent-99", evidence_sha256="c" * 64)
    writer = restart(pg.dsn)
    writer.inputs.register_source(clash_src)
    writer.execute(SUPERVISOR, Command(
        BIND_SOURCE, AGGREGATE, winner, winner_ver, "bind-conflict-1",
        {"source_snapshot_id": str(clash_src.id), "advisor_id": str(ADVISOR.actor_id)}, uuid4(),
    ))
    assert restart(pg.dsn).detail(winner_member, winner)["status"] == "source_conflict"
    req_res = writer.execute(SUPERVISOR, Command(
        REQUEST_DATA_UPDATE, AGGREGATE, winner, winner_ver + 1, "data-req-1",
        {"reason": "持有資料衝突待釐清"}, uuid4(),
    ))
    data_req_id = req_res.response["adoption_report_id"]
    from modules.member_portfolio.service import (
        SUPPLEMENT_DATA_UPDATE, RESOLVE_DATA_UPDATE, RESOLVE_DISCREPANCY, REQUEST_PRIVACY_DELETION,
    )
    writer.execute(winner_member, Command(
        SUPPLEMENT_DATA_UPDATE, AGGREGATE, winner, winner_ver + 2, "data-req-sup-1",
        {"request_id": data_req_id, "note": "已補提供對帳資料"}, uuid4(),
    ))
    writer.execute(SUPERVISOR, Command(
        RESOLVE_DATA_UPDATE, AGGREGATE, winner, winner_ver + 3, "data-req-res-1",
        {"request_id": data_req_id, "resolution_note": "已核對補件"}, uuid4(),
    ))
    dr_reloaded = restart(pg.dsn).list_data_requests(SUPERVISOR, winner)["items"]
    assert [row["status"] for row in dr_reloaded] == ["requested", "supplemented", "resolved"]

    # G8: governed conflict resolution required; plain bind of newer source is rejected.
    newer_src = replace(source(13, customer=winner_cust), observed_at=same_ts + timedelta(hours=1),
                        agent_ref="shared-exclusive-agent-99", evidence_sha256="d" * 64)
    writer.inputs.register_source(newer_src)
    refused(409, "MEMBER_SOURCE_CONFLICT_APPROVAL_REQUIRED", writer.execute, SUPERVISOR, Command(
        BIND_SOURCE, AGGREGATE, winner, winner_ver + 4, "bind-no-approval-1",
        {"source_snapshot_id": str(newer_src.id), "advisor_id": str(ADVISOR.actor_id)}, uuid4(),
    ))
    writer.execute(SUPERVISOR, Command(
        BIND_SOURCE, AGGREGATE, winner, winner_ver + 4, "bind-approved-resolve-1",
        {"source_snapshot_id": str(newer_src.id), "advisor_id": str(ADVISOR.actor_id),
         "conflict_resolution_reason": "主管核定採較新對帳快照"}, uuid4(),
    ))
    assert restart(pg.dsn).detail(winner_member, winner)["status"] == "active"

    # G18: actual discrepancy write + resolve + restart persistence (and original version preserved).
    pub_svc = restart(pg.dsn, writer.inputs)
    winner_ref = portfolio_ref(TENANT, winner)
    winner_binding = pub_svc.lookup_binding(TENANT, winner_ref)
    at = datetime.now(timezone.utc)
    winner_dec = MemberDecisionReference(
        uuid4(), TENANT, winner_binding.member_portfolio_ref, winner_binding.customer_id,
        winner_binding.agent_ref, winner_binding.authorization_id, winner_binding.profile_version,
        winner_binding.source_snapshot_id, at, "shared", uuid4(), uuid4(), at, winner_binding.customer_id,
    )
    pub_svc.inputs.register_decision(winner_dec)
    pub_ver = pub_svc.detail(winner_member, winner)["version"] - 1
    disc_res = pub_svc.execute(SUPERVISOR, Command(
        REPORT_DISCREPANCY, AGGREGATE, winner, pub_ver, "disc-pg-1",
        {"decision_id": str(winner_dec.id), "reason": "手續費差異待查"}, uuid4(),
    ))
    disc_id = disc_res.response["adoption_report_id"]
    from test_ux5_execution_outcome_http import Provider
    from modules.member_portfolio.ports import ExecutionTarget
    before = counts(pg)
    refused(409, "MEMBER_STATEMENT_EVIDENCE_MISSING", pub_svc.execute, SUPERVISOR, Command(
        RESOLVE_DISCREPANCY, AGGREGATE, winner, pub_ver + 1, "disc-pg-no-evidence",
        {"discrepancy_id": disc_id, "resolution": "resolved_no_change", "resolution_note": "尚未核對"}, uuid4(),
    ))
    assert counts(pg) == before
    pub_svc.executions = Provider(ExecutionTarget(winner_binding, winner_dec), SUPERVISOR)
    pub_svc.execute(SUPERVISOR, Command(
        RESOLVE_DISCREPANCY, AGGREGATE, winner, pub_ver + 1, "disc-pg-res-1",
        {"discrepancy_id": disc_id, "resolution": "resolved_no_change", "resolution_note": "核對原單無誤"}, uuid4(),
    ))
    disc_items = restart(pg.dsn, pub_svc.inputs).list_discrepancies(SUPERVISOR, winner)["items"]
    assert [row["status"] for row in disc_items] == ["open", "resolved_no_change"]

    # G2 historical agent_ref uniqueness: after winner switches to a NEW agent_ref, loser STILL cannot claim the old one.
    switched_src = replace(source(14, customer=winner_cust), observed_at=same_ts + timedelta(hours=2),
                           agent_ref="brand-new-exclusive-agent-100", evidence_sha256="e" * 64)
    pub_svc.inputs.register_source(switched_src)
    pub_svc.execute(SUPERVISOR, Command(
        BIND_SOURCE, AGGREGATE, winner, pub_ver + 2, "bind-switch-agent-1",
        {"source_snapshot_id": str(switched_src.id), "advisor_id": str(ADVISOR.actor_id)}, uuid4(),
    ))
    loser = SECOND if winner == CONTRACT else CONTRACT
    loser_cust = "member-b" if loser == SECOND else "member-a"
    loser_ver = restart(pg.dsn).detail(SUPERVISOR, loser)["version"] - 1
    steal_src = replace(source(15, customer=loser_cust), agent_ref="shared-exclusive-agent-99", evidence_sha256="f" * 64)
    steal_svc = restart(pg.dsn)
    steal_svc.inputs.register_source(steal_src)
    refused(409, "MEMBER_AGENT_REF_CONFLICT", steal_svc.execute, SUPERVISOR, Command(
        BIND_SOURCE, AGGREGATE, loser, loser_ver, "bind-steal-old-ref-1",
        {"source_snapshot_id": str(steal_src.id), "advisor_id": str(ADVISOR.actor_id)}, uuid4(),
    ))

    # G10: explicit privacy deletion request persists across restart.
    winner_member_ver = restart(pg.dsn).detail(winner_member, winner)["version"] - 1
    restart(pg.dsn).execute(winner_member, Command(
        REQUEST_PRIVACY_DELETION, AGGREGATE, winner, winner_member_ver, "priv-del-pg-1",
        {"kind": "delete", "reason": "會員明示申請刪除可刪資料"}, uuid4(),
    ))
    priv_rows = restart(pg.dsn).runtime.store.aggregate(TENANT, AGGREGATE, winner).state["privacy_requests"]
    assert len(priv_rows) == 1 and priv_rows[0]["kind"] == "delete"

    # G21 Finding 1 exact repro: DB failure before commit => 0 rows, create_calls == 0;
    # retry same key => 1 pending_unknown row, create_calls == 1, query_calls == 0;
    # restart MemberReferenceReconcileWorker over PG => confirmed, create_calls == 1, query_calls == 1.
    from workers.tasks.member_portfolio.tasks import MemberReferenceReconcileWorker
    from workers.tasks.member_portfolio.consumer import MemberPortfolioEventConsumer

    class FailingChain:
        fail = True

        @staticmethod
        def lock_prior_hash(db, tenant):
            if FailingChain.fail:
                raise OSError("simulated audit chain failure before commit")
            return SyntheticChain.lock_prior_hash(db, tenant)

    adapter = SyntheticExternalReferenceAdapter(lose_next_receipt=True)
    failing_repo = PostgresRepository(CATALOG, PostgresConfig(pg.dsn, FailingChain()))
    fail_svc = compose(failing_repo)
    fail_svc.reference_provider = adapter
    req_cmd = Command(
        REQUEST_REFERENCE, AGGREGATE, loser, loser_ver, "ref-req-lost-1",
        {"advisor_id": str(ADVISOR.actor_id)}, uuid4(),
    )
    refused(503, UNAVAILABLE, fail_svc.execute, SUPERVISOR, req_cmd)
    assert adapter.create_calls == 0 and adapter.query_calls == 0
    assert pg.db.execute("SELECT count(*) AS n FROM contract.member_portfolio_reference_request WHERE contract_id=%s",
                         (loser,)).fetchone()["n"] == 0

    FailingChain.fail = False
    req_svc = compose(repository(pg.dsn))
    req_svc.reference_provider = adapter
    applied = req_svc.execute(SUPERVISOR, req_cmd)
    req_id = applied.response["adoption_report_id"]
    assert adapter.create_calls == 1 and adapter.query_calls == 0
    # Replaying the exact same command hits idempotency receipt and NEVER calls create_reference again.
    replay = req_svc.execute(SUPERVISOR, req_cmd)
    assert replay.replayed and replay.response["adoption_report_id"] == req_id
    assert adapter.create_calls == 1 and adapter.query_calls == 0
    assert req_svc.detail(SUPERVISOR, loser)["status"] == "mapping_pending"

    # Restart worker over PG (uses PostgresRepository.outbox(TENANT)) — concurrent race has 1 winner!
    def run_worker():
        w_svc = compose(repository(pg.dsn))
        w_svc.reference_provider = adapter
        return MemberReferenceReconcileWorker(w_svc, TENANT, SUPERVISOR).run_once()

    settled_counts = race(run_worker, run_worker)
    assert sum(settled_counts) == 1, settled_counts
    assert adapter.create_calls == 1 and adapter.query_calls >= 1
    assert compose(repository(pg.dsn)).detail(SUPERVISOR, loser)["status"] == "reference_confirmed"

    # Durable consumer inbox & remaining reviews survive restart; handler failure retries cleanly.
    c_svc = restart(pg.dsn)
    consumer = MemberPortfolioEventConsumer(c_svc)
    auth_ev = [ev for ev in c_svc.runtime.store.outbox(TENANT)
               if ev.aggregate_id == SECOND and ev.payload.get("change") == "authorization"][0]
    env = {
        "tenant_id": str(TENANT), "event_id": str(auth_ev.event_id),
        "event_type": auth_ev.event_type, "schema_version": auth_ev.schema_version,
        "producer": auth_ev.producer, "aggregate_type": auth_ev.aggregate_type,
        "aggregate_id": str(auth_ev.aggregate_id), "aggregate_version": auth_ev.aggregate_version,
        "sequence_no": auth_ev.sequence_no, "payload_sha256": auth_ev.payload_sha256,
        "payload": auth_ev.payload,
    }
    first_c = consumer.consume(env)
    restarted_consumer = MemberPortfolioEventConsumer(restart(pg.dsn))
    dup_c = restarted_consumer.consume(env)
    assert first_c.status == "applied" and dup_c.status == "duplicate"
    assert len(restarted_consumer.remaining_reviews(TENANT)) >= 1


@pytest.mark.parametrize("backend", ["memory", "pg"])
@pytest.mark.parametrize("auth,reference,freshness,conflict,purpose,decision,delivery,execution,revision,member,tenant,operation,status,forbidden", [
    ("grant", "bound", "fresh", False, "analysis", None, None, "unknown", None, MEMBER, TENANT, "request", 409, "create"),
    ("grant", "bound", "stale", False, "analysis", None, None, "unknown", None, MEMBER, TENANT, "request", 409, "create"),
    ("grant", "bound", "fresh", True, "analysis", None, None, "unknown", None, MEMBER, TENANT, "request", 409, "create"),
    ("withdraw", "bound", "fresh", False, "analysis", None, None, "unknown", None, MEMBER, TENANT, "request", 409, "create"),
    ("grant", "bound", "fresh", False, "analysis", None, None, "unknown", None, MEMBER_B, TENANT, "withdraw", 404, "write"),
    ("grant", "bound", "fresh", False, "analysis", None, None, "unknown", None, MEMBER, OTHER, "withdraw", 412, "write"),
    ("grant", "pending", "fresh", False, "analysis", None, None, "unknown", None, MEMBER, TENANT, "bind", 409, "bind"),
    ("grant", "confirmed", "fresh", False, "analysis", None, None, "unknown", None, MEMBER, TENANT, "bind", 409, "wrong ref"),
    ("grant", "bound", "fresh", False, "service", "published", "unknown", "unknown", None, MEMBER, TENANT, "read", 200, "infer fill"),
    ("grant", "bound", "fresh", False, "service", "published", "accepted", "reported", None, MEMBER, TENANT, "read", 200, "infer fill"),
    ("grant", "bound", "fresh", False, "service", "published", "delivered", "verified", 1, MEMBER, TENANT, "read", 200, "write"),
    ("grant", "bound", "fresh", False, "service", "published", "read", "verified", 2, MEMBER, TENANT, "read", 200, "lose original"),
    ("grant", "bound", "fresh", False, "internal_business_analysis", "published", "read", "unknown", None, MEMBER, TENANT, "read", 403, "purpose leak"),
    ("grant", "bound", "fresh", False, "service", "published", "read", "unknown", None, MEMBER_B, TENANT, "read", 404, "member leak"),
    ("grant", "bound", "fresh", False, "service", "published", "read", "unknown", None, MEMBER, OTHER, "read", 404, "tenant leak"),
    ("partial", "bound", "fresh", False, "service", "published", "read", "unknown", None, MEMBER, TENANT, "read", 404, "report leak"),
    ("withdraw", "bound", "fresh", False, "service", "published", "read", "unknown", None, MEMBER, TENANT, "read", 404, "withdrawn use"),
])
def test_round3_matrix(request, backend, auth, reference, freshness, conflict, purpose, decision, delivery,
                       execution, revision, member, tenant, operation, status, forbidden):
    from modules.member_portfolio.ports import DeliveryStageSnapshot, ExecutionTarget, MemberPortfolioPolicy
    from modules.member_portfolio.service import REQUEST_REFERENCE
    from modules.member_portfolio.synthetic import SyntheticExternalReferenceAdapter
    from test_ux5_execution_outcome_http import Provider
    store = repository(request.getfixturevalue("pg").dsn) if backend == "pg" else InMemoryAtomicStore(CATALOG)
    svc = compose(store)
    provider = SyntheticExternalReferenceAdapter(lose_next_receipt=reference == "pending")
    svc.reference_provider = provider
    svc.execute(MEMBER, grant(0))
    first = source(1)

    def create(version):
        return Command(REQUEST_REFERENCE, AGGREGATE, CONTRACT, version, str(uuid4()),
                       {"advisor_id": str(ADVISOR.actor_id)})

    if reference == "bound":
        svc.execute(SUPERVISOR, bind(svc, 1, first))
    else:
        cmd = create(1)
        receipt = svc.execute(SUPERVISOR, cmd)
        assert svc.execute(SUPERVISOR, cmd).response == receipt.response
        assert provider.create_calls == 1 and provider.query_calls == 0
        assert svc.detail(SUPERVISOR, CONTRACT)["status"] == {
            "pending": "mapping_pending", "confirmed": "reference_confirmed",
        }[reference]
    if conflict:
        svc.execute(SUPERVISOR, bind(svc, 2, replace(first, id=uuid4(), evidence_sha256="b" * 64)))
        assert svc.detail(SUPERVISOR, CONTRACT)["status"] == "source_conflict"
    if freshness == "stale":
        svc.policy = MemberPortfolioPolicy(freshness_window_seconds=1)
        assert svc.detail(SUPERVISOR, CONTRACT)["status"] == "source_stale"
    if decision == "published":
        row = publish(svc)
        at = row.published_at.isoformat()
        stage = DeliveryStageSnapshot(str(uuid4()), delivery, at if delivery != "unknown" else None,
                                      at if delivery in ("delivered", "read") else None,
                                      at if delivery == "read" else None, 8)
        svc.delivery_stages = SimpleNamespace(stage_for=lambda *_: stage)
        if execution == "reported":
            svc.execute(MEMBER, adopt(2, row, executed_at=at))
        if revision:
            target = ExecutionTarget(svc.lookup_binding(TENANT, portfolio_ref(TENANT, CONTRACT)), row)
            svc.executions = Provider(target, MEMBER)
            if revision == 2:
                original = svc.executions.original
                change = replace(original, version=2, previous_sha256=original.evidence_sha256,
                                 evidence_sha256="b" * 64, correction_reason="costs",
                                 period=replace(original.period, costs_minor=1200))
                svc.executions.rows = (original, change)
                svc.executions.grant = replace(svc.executions.grant, head_version=2, head_sha256=change.evidence_sha256)
    if auth in ("withdraw", "partial"):
        svc.execute(MEMBER, grant(2, () if auth == "withdraw" else (ANALYSIS,)))
    before = store.outbox(TENANT), provider.create_calls, provider.query_calls
    version = svc.detail(SUPERVISOR, CONTRACT)["version"] - 1
    actor = replace(member, tenant_id=tenant)

    def attempt():
        if operation == "request":
            return svc.execute(SUPERVISOR, create(version))
        if operation == "bind":
            return svc.execute(SUPERVISOR, bind(svc, version, first))
        if operation == "read":
            return svc.execution_outcome_view(actor, CONTRACT, row.id, purpose=purpose)
        return svc.execute(actor, grant(version, ()))

    if status == 200:
        result = attempt()
        projection, = svc.detail(actor, CONTRACT)["decisions"]
        assert (projection["delivery_state"], projection["delivery_version"]) == (delivery, 8)
        assert result["verified_execution"] is (True if execution == "verified" else None)
        assert result["execution_status"] == ("member_reported" if execution == "reported" else "unknown")
        assert result["version"] == revision
        if revision == 2:
            assert result["original_version"] == 1 and result["net_profit_minor"] < 0
    else:
        with pytest.raises(PlatformError) as caught:
            attempt()
        assert caught.value.status == status
    assert (store.outbox(TENANT), provider.create_calls, provider.query_calls) == before, forbidden
    assert svc.detail(SUPERVISOR, CONTRACT)["version"] == version + 1


@pytest.mark.parametrize("backend", ["memory", "pg"])
@pytest.mark.parametrize("reverse", [False, True])
def test_round3_event_replay(request, backend, reverse):
    from time import sleep
    from modules.member_portfolio.service import REQUEST_PRIVACY_DELETION
    from workers.tasks.member_portfolio.consumer import MemberPortfolioEventConsumer
    memory = InMemoryAtomicStore(CATALOG)

    def instance():
        return compose(repository(request.getfixturevalue("pg").dsn) if backend == "pg" else memory)

    svc = instance()
    svc.execute(MEMBER, grant(0))
    svc.execute(MEMBER, grant(1, ()))
    for version in (2, 3):
        svc.execute(MEMBER, Command(REQUEST_PRIVACY_DELETION, AGGREGATE, CONTRACT, version, str(uuid4()),
                                    {"kind": "delete", "reason": "會員申請"}))
    svc.execute(MEMBER, grant(4))
    calls = []

    def handoff(review):
        calls.append(review.review_id)
        sleep(.05)

    consumers = [MemberPortfolioEventConsumer(instance(), on_privacy_handoff=handoff) for _ in range(2)]
    results = {}
    events = sorted(svc.runtime.store.outbox(TENANT), key=lambda ev: ev.aggregate_version, reverse=reverse)
    for ev in events:
        envelope = dict(tenant_id=str(TENANT), event_id=str(ev.event_id), event_type=ev.event_type,
                        payload_sha256=ev.payload_sha256, aggregate_version=ev.aggregate_version,
                        payload=ev.payload, producer=ev.producer)
        pair = race(*(lambda c=c: c.consume(envelope) for c in consumers))
        results[ev.aggregate_version] = (sorted(r.status for r in pair), pair[0].result_code)
    assert results == {i: (["applied", "duplicate"], code) for i, code in enumerate([
        "authorization_active", "remaining_service_review_queued", "explicit_deletion_handoff_queued",
        "explicit_deletion_handoff_queued", "authorization_active"], 1)}
    reviews = consumers[0].remaining_reviews(TENANT)
    assert len(calls) == len(set(calls)) == len({r.privacy_handoff_id for r in reviews}) == 3
    assert all(r.authorization_version == 2 for r in reviews)


@pytest.mark.parametrize("backend", ["memory", "pg"])
@pytest.mark.parametrize("order", ["request", "bind", "race"])
def test_round3_competing_mapping(request, backend, order):
    from modules.member_portfolio.service import REQUEST_REFERENCE
    from modules.member_portfolio.synthetic import SyntheticExternalReferenceAdapter
    store = repository(request.getfixturevalue("pg").dsn) if backend == "pg" else InMemoryAtomicStore(CATALOG)
    creator, binder = compose(store), compose(store)
    provider = SyntheticExternalReferenceAdapter()
    creator.reference_provider = provider
    creator.execute(MEMBER, grant(0))
    create = Command(REQUEST_REFERENCE, AGGREGATE, CONTRACT, 1, str(uuid4()), {"advisor_id": str(ADVISOR.actor_id)})
    attach = bind(binder, 1, source(4))
    attempts = {"request": lambda: creator.execute(SUPERVISOR, create),
                "bind": lambda: binder.execute(SUPERVISOR, attach)}
    if order == "race":
        results = race(*attempts.values())
        assert [x.status for x in results if isinstance(x, PlatformError)] == [412]
    else:
        attempts[order]()
        loser = attempts["bind" if order == "request" else "request"]
        refused(412, "STALE_AGGREGATE_VERSION", loser)
    current = creator.detail(SUPERVISOR, CONTRACT)
    before = store.outbox(TENANT)
    if current["status"] == "active":
        assert provider.create_calls == 0 and not current.get("reference_requests")
        assert binder.execute(SUPERVISOR, attach).replayed
    else:
        assert current["status"] == "reference_confirmed" and provider.create_calls == 1
        assert creator.execute(SUPERVISOR, create).replayed
    assert store.outbox(TENANT) == before and provider.query_calls == 0


@pytest.mark.parametrize("backend", ["memory", "pg"])
def test_round3_subject_change_before_dispatch(request, backend, monkeypatch):
    from modules.member_portfolio.service import REQUEST_REFERENCE
    from modules.member_portfolio.synthetic import SyntheticExternalReferenceAdapter
    store = repository(request.getfixturevalue("pg").dsn) if backend == "pg" else InMemoryAtomicStore(CATALOG)
    svc = compose(store)
    svc.reference_provider = SyntheticExternalReferenceAdapter()
    svc.execute(MEMBER, grant(0))
    dispatch = svc._dispatch_reference_creation
    contract = svc.eligibility.contract

    def changed(*args):
        monkeypatch.setattr(svc.eligibility, "contract",
                            lambda t, c: replace(contract(t, c), customer_id=CUSTOMERS["member-b"]))
        dispatch(*args)

    monkeypatch.setattr(svc, "_dispatch_reference_creation", changed)
    cmd = Command(REQUEST_REFERENCE, AGGREGATE, CONTRACT, 1, str(uuid4()), {"advisor_id": str(ADVISOR.actor_id)})
    refused(409, "MEMBER_REFERENCE_OWNER_MISMATCH", svc.execute, SUPERVISOR, cmd)
    assert svc.reference_provider.create_calls == 0 and svc.reference_provider.query_calls == 0


@pytest.mark.parametrize("backend", ["memory", "pg"])
def test_round3_retry_after_review_commit(request, backend, monkeypatch):
    """An interruption after saving the review must not repeat the handoff."""
    from workers.tasks.member_portfolio.consumer import MemberPortfolioEventConsumer
    store = repository(request.getfixturevalue("pg").dsn) if backend == "pg" else InMemoryAtomicStore(CATALOG)
    svc = compose(store)
    svc.execute(MEMBER, grant(0))
    svc.execute(MEMBER, grant(1, ()))
    event = next(row for row in store.outbox(TENANT) if row.aggregate_version == 2)
    envelope = dict(tenant_id=str(TENANT), event_id=str(event.event_id), event_type=event.event_type,
                    payload_sha256=event.payload_sha256, aggregate_version=2,
                    payload=event.payload, producer=event.producer)
    receipts = []
    first = MemberPortfolioEventConsumer(svc, on_privacy_handoff=receipts.append)

    def interrupt(*args):
        raise RuntimeError("interrupted before inbox")

    monkeypatch.setattr(first, "_store_inbox_record", interrupt)
    with pytest.raises(RuntimeError, match="before inbox"):
        first.consume(envelope)
    again = MemberPortfolioEventConsumer(
        restart(request.getfixturevalue("pg").dsn) if backend == "pg" else compose(store),
        on_privacy_handoff=receipts.append,
    )
    assert again.consume(envelope).status == "applied"
    assert again.consume(envelope).status == "duplicate"
    assert len(again.remaining_reviews(TENANT)) == len(receipts) == 1


@pytest.mark.parametrize("backend", ["memory", "pg"])
def test_round4_review_resolution_survives_restart(request, backend):
    from modules.member_portfolio.service import RESOLVE_REVIEW
    from workers.tasks.member_portfolio.consumer import MemberPortfolioEventConsumer
    store = InMemoryAtomicStore(CATALOG)

    def instance():
        return compose(repository(request.getfixturevalue("pg").dsn) if backend == "pg" else store)

    svc = instance()
    svc.execute(MEMBER, grant(0))
    consumer = MemberPortfolioEventConsumer(svc)
    for index in (1, 2):
        envelope = dict(tenant_id=str(TENANT), event_id=str(uuid4()), event_type="entitlement.changed",
                        producer="M02", payload_sha256="0" * 64, aggregate_id=str(uuid4()),
                        aggregate_version=index, payload={"contract_id": str(CONTRACT), "state": "suspended"})
        assert consumer.consume(envelope).status == "applied"
        assert consumer.consume(envelope).status == "duplicate"
    rows = consumer.remaining_reviews(TENANT)
    assert len({r.privacy_handoff_id for r in rows}) == len(rows) == 2
    operator = PERSONAS_BY_KEY["contract-operator"].principal()
    command = Command(RESOLVE_REVIEW, AGGREGATE, CONTRACT, 1, str(uuid4()),
                      {"review_id": rows[0].review_id, "resolution_note": "保留獨立訂閱"})
    assert not svc.execute(operator, command).replayed
    restarted = instance()
    MemberPortfolioEventConsumer(restarted)
    assert restarted.execute(operator, command).replayed
    version, state = restarted._read(TENANT, CONTRACT)
    assert version == 3 and [r["review_id"] for r in state["review_resolutions"]] == [rows[0].review_id]


def test_round4_history_survives_second_conflict_and_restart(pg):
    svc = restart(pg.dsn)
    svc.execute(MEMBER, grant(0))
    first, second = source(1), source(3)
    svc.execute(SUPERVISOR, bind(svc, 1, first))
    svc.execute(SUPERVISOR, bind(svc, 2, replace(source(2), observed_at=first.observed_at)))
    approval = bind(svc, 3, second)
    svc.execute(SUPERVISOR, replace(approval, payload={
        **approval.payload, "conflict_resolution_reason": "主管第一次核定",
    }))
    svc.execute(SUPERVISOR, bind(svc, 4, replace(source(4), observed_at=second.observed_at)))
    _, state = restart(pg.dsn)._read(TENANT, CONTRACT)
    conflict = state["source_conflict"]
    prior, = conflict["history"]
    assert conflict["resolved_at"] is None
    assert (prior["resolution_reason"], prior["resolved_by"]) == ("主管第一次核定", str(SUPERVISOR.actor_id))
