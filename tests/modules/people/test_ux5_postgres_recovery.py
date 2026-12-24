"""People on a disposable PostgreSQL with the real migrations and proposal. No environment DSNs."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import multiprocessing
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import time
import traceback
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS, PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.synthetic_seed import Seeder, iso
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.people.policy import CLASSIFICATION, PURPOSE, Change, WorkAssignment
from modules.people.postgres_repository import PeoplePersistenceUnavailable, PostgresPeopleRepository
from modules.people.repository import Result, SQLitePeopleRepository
from modules.people.service import PeopleService
import qa.test_ux_v4_people as journeys
from qa.test_ux_v4_people import (
    CHECKER, HR, SIGNER, OtherTenant, approved, change_work, frozen_report, propose, signing_ready, staff, work,
)

DB = Path(__file__).resolve().parents[3] / "database"
SCHEMA = [*sorted((DB / "migrations").glob("*.sql")), DB / "proposals/ux-v4/people/001_people_projection.sql"]
TENANT, OTHER = str(SYNTHETIC_TENANT_ID), str(OtherTenant.tenant)
SECOND_CHECKER, SUPERVISOR, REPLACEMENT = "hr-maker-checker", "research-supervisor", "analyst-2"
OTHER_CHECKER = "Bearer synthetic-other-hr-supervisor"
APPROVE = {"decision": "approve", "reason": "合成獨立核驗"}


@contextmanager
def _cluster():
    with TemporaryDirectory(prefix="people-") as root:
        try:
            import pgserver
        except ImportError:
            bins = sorted((p.parent for p in Path("/usr/lib/postgresql").glob("*/bin/initdb")
                           if int(p.parents[1].name) >= 16), key=lambda p: int(p.parent.name))
            if not bins or os.geteuid() == 0:
                pytest.fail("NOT RUN: needs pgserver, or PostgreSQL 16+ binaries and a non-root user")
            env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
            data = Path(root) / "data"
            subprocess.run([bins[-1] / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8"],
                           check=True, env=env)
            ctl = [bins[-1] / "pg_ctl", "-D", data, "-w"]
            subprocess.run([*ctl, "-o", f"-h '' -k {root}", "-l", data / "log", "start"], check=True, env=env)
            try:
                yield make_conninfo(host=root, user="postgres", dbname="postgres")
            finally:
                subprocess.run([*ctl, "-m", "fast", "stop"], check=True, env=env)
        else:
            with pgserver.get_server(str(Path(root) / "data"), cleanup_mode="delete") as server:
                yield server.get_uri()


@pytest.fixture(scope="module")
def cluster():
    # PeopleService only accepts human staff as command actors.
    actors = {(TENANT, str(person.id)) for person in PERSONAS if person.actor_type == "human"}
    actors |= {(str(p.tenant_id), str(p.actor_id)) for p in OtherTenant._principals.values() if p.actor_type == "human"}
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            for path in SCHEMA:
                db.execute(path.read_text(encoding="utf-8"))
            db.execute("CREATE ROLE fixture_people LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14")
            db.execute("CREATE ROLE fixture_sales LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10")
            db.execute("CREATE ROLE fixture_bypass LOGIN NOSUPERUSER BYPASSRLS IN ROLE longhao_m14")
            for tenant in (TENANT, OTHER):
                db.execute("INSERT INTO core.tenant(id, code) VALUES (%s, %s)", (tenant, tenant))
            for tenant, actor in sorted(actors):
                db.execute("INSERT INTO core.actor(tenant_id, id, subject_ref, actor_type, display_label) "
                           "VALUES (%s, %s, %s, 'human', 'synthetic')", (tenant, actor, actor))
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "people_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(uri, dbname=name, autocommit=True) as db:
        yield SimpleNamespace(db=db, admin=make_conninfo(uri, dbname=name),
                              dsn=make_conninfo(uri, user="fixture_people", dbname=name))


@pytest.fixture
def people(pg):
    """The mounted synthetic host. Only the repository differs from qa/test_ux_v4_people.py."""
    runtime = PlatformRuntime.bootstrap(authenticator=OtherTenant())
    runtime.people.repository = PostgresPeopleRepository(pg.dsn)
    return runtime, Seeder(TestClient(create_app(runtime)), existing_world(runtime))


def rebuilt(service: PeopleService, repository) -> PeopleService:
    """A new service over the same identities and ports, as after a restart."""
    return PeopleService(list(service.identities.values()), service.research, service.evidence_exists,
                         repository=repository, clock=service.clock)


def who(name):
    return PERSONAS_BY_KEY[name].principal()


def events(pg):
    return pg.db.execute(
        "SELECT tenant_id::text, actor_id::text, operation, idempotency_key, resource_id::text, event_type, "
        "occurred_at, response_revision, response FROM people.command_event ORDER BY tenant_id, projection_revision"
    ).fetchall()


def stored(pg):
    return pg.db.execute("SELECT tenant_id::text, revision, payload::text FROM people.projection ORDER BY 1").fetchall()


def post(seed, actor, path, revision, key, body):
    return seed.client.post("/api/v1/people" + path, json=body, headers={
        "Authorization": PERSONAS_BY_KEY[actor].authorization, "If-Match": f'"{revision}"', "Idempotency-Key": key})


def transfer(seed):
    return {"kind": "transfer", "details": {"roles": ["analyst"]}, "effective_at": iso(seed.now),
            "reason": "合成調職", "evidence_id": seed.asset(f"synthetic {uuid4()}").asset_id}


def change(tenant, actor, *, reason="合成異動", at=datetime(2026, 12, 1, 1, 2, 3, 456789, timezone.utc)):
    return Change(str(uuid4()), tenant, str(uuid4()), actor, "departure", at, {}, reason, str(uuid4()), at)


def record(repository, item, *, key="people:key-1", digest="a" * 64):
    def apply(projection):
        projection.changes[item.id] = item
        projection.revisions[item.staff_id] = 2
        return Result(item.project(), item.revision)

    return repository.command(item.tenant, item.maker_id, "request_change", key, digest, item.proposed_at, apply)


# --- Same semantics as SQLite -------------------------------------------------

@pytest.mark.parametrize("journey", [
    journeys.test_staff_lifecycle_maker_checker_access_review_and_evidence_are_traceable,
    journeys.test_trade_conflict_recusal_and_reassignment_change_actual_signer,
    journeys.test_scoped_delegation_cannot_outlive_grant_or_apply_to_other_reports,
    journeys.test_foreign_tenant_cannot_start_signing_or_submit_verified_callback,
    journeys.test_periodic_review_expiry_cas_and_idempotent_replies,
    journeys.test_m07_baseline_role_needs_all_three_approved_people_records,
    journeys.test_demo_signing_provisions_eligibility_through_independent_commands,
], ids=lambda journey: journey.__name__.removeprefix("test_"))
def test_existing_journeys_run_unchanged_on_postgres(people, pg, journey):
    journey(people)
    assert events(pg)


def test_projection_results_and_replays_match_sqlite(pg, tmp_path):
    actor = str(PERSONAS_BY_KEY[HR].id)
    items = [change(TENANT, actor, reason=f"合成 {n} 😀 \" \\ \x00 é") for n in range(12)]
    items[3].state, items[3].checker_id, items[3].approval_order = "approved", str(uuid4()), 4
    items[3].decided_at, items[3].decision_reason = datetime(2026, 12, 2, tzinfo=timezone.utc), "核"
    report, recusals = str(uuid4()), {str(uuid4()) for _ in range(3)}

    def recuse(projection):
        assignment = WorkAssignment(None, 2, set(recusals), [{"action": "recuse"}])
        projection.work[report] = assignment
        return Result({"report_version_id": report, "history": assignment.history}, 2)

    outcomes = []
    for repository in (SQLitePeopleRepository(tmp_path / "people.sqlite3"), PostgresPeopleRepository(pg.dsn)):
        assert repository.read(TENANT).changes == {}
        results = [record(repository, item, key=f"people:{n:04}") for n, item in enumerate(items)]
        results.append(repository.command(TENANT, actor, "change_work", "people:work", "c" * 64,
                                          items[0].proposed_at, recuse))
        assert not any(row.replayed for row in results)
        results.append(record(repository, items[0], key="people:0000"))
        assert results[-1].replayed
        with pytest.raises(PlatformError) as conflict:
            record(repository, items[0], key="people:0000", digest="b" * 64)
        assert (conflict.value.status, conflict.value.code) == (409, "PEOPLE_IDEMPOTENCY_CONFLICT")
        projection = repository.read(TENANT)
        assert projection.work[report].recusals == recusals
        # A dict comparison ignores order, but the staff history is read in this order.
        assert list(projection.changes) == [item.id for item in items]
        outcomes.append((results, projection, conflict.value.detail))
    assert outcomes[0] == outcomes[1]


# --- Restart ------------------------------------------------------------------

def _read_in_new_process(dsn, actor, operation, key, digest):
    repository = PostgresPeopleRepository(dsn)

    def refuse(_projection):
        raise AssertionError("a stored receipt must not run the command again")

    receipt = repository.command(TENANT, actor, operation, key, digest, datetime.now(timezone.utc), refuse)
    return os.getpid(), repository.read(TENANT), receipt


def test_restart_keeps_changes_versions_work_history_and_receipts(people, pg):
    runtime, seed = people
    version, content, _etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)
    change_work(seed, SIGNER, version, 2, "recuse")
    journeys.decide(seed, propose(seed, "transfer", {"roles": ["analyst"]}), outcome="return")
    revoke = propose(seed, "revoke", {"role": "analyst_signer"}).body
    path, key = f"/changes/{revoke['id']}/decision", "people-restart-revoke-v1"
    original = post(seed, CHECKER, path, 1, key, APPROVE)
    assert original.status_code == 200

    before, evidence = runtime.people.repository.read(TENANT), events(pg)
    views = staff(seed).body, work(seed, SUPERVISOR, version)
    assert len(evidence) == 12 and [row["kind"] for row in views[0]["history"]] == [
        "qualification", "training", "review", "transfer", "revoke"]
    # Every operation and event the service produces fits the proposed columns.
    assert {(row[2], row[5]) for row in evidence} == {
        ("request_change", "people.change_requested"), ("decide_change", "people.change_approved"),
        ("decide_change", "people.change_returned"), ("change_work", "people.work_assign"),
        ("change_work", "people.work_recuse")}
    assert all(row[4] == row[8].get("report_version_id", row[8].get("id")) and row[7] == row[8]["revision"]
               for row in evidence)

    service = rebuilt(runtime.people, PostgresPeopleRepository(pg.dsn))
    assert service.repository.read(TENANT) == before
    assert service.get_staff(who(HR), seed.actor(SIGNER)).body == views[0]
    row, = service.list_work(who(SUPERVISOR)).body["items"]
    assert row == views[1]
    replay = service.decide_change(who(CHECKER), revoke["id"], APPROVE, 1, key)
    assert (replay.body, replay.revision, replay.replayed) == (original.json(), 2, True)

    digest = pg.db.execute(
        "SELECT request_sha256 FROM people.command_event WHERE idempotency_key = %s", (key,)).fetchone()[0]
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        pid, projection, receipt = pool.submit(
            _read_in_new_process, pg.dsn, seed.actor(CHECKER), "decide_change", key, digest).result(timeout=60)
    assert pid != os.getpid() and projection == before
    assert (receipt.body, receipt.revision, receipt.replayed) == (original.json(), 2, True)
    assert events(pg) == evidence

    # A complete new host, authenticating through the stored revocation.
    second = PlatformRuntime.bootstrap(authenticator=OtherTenant())
    second.people.repository = PostgresPeopleRepository(pg.dsn)
    restarted = Seeder(TestClient(create_app(second)), existing_world(second))
    assert staff(restarted).body == views[0]
    assert "analyst_signer" not in views[0]["staff"]["roles"]


def test_restart_judges_expiry_reassignment_recusal_conflict_and_departure_now(people, pg):
    runtime, seed = people
    version, content, _etag = frozen_report(seed)
    expires = seed.now + timedelta(days=5)
    signing_ready(seed, content["credential_id"], credential_until=expires)

    def denial(name, at=None):
        service = rebuilt(runtime.people, PostgresPeopleRepository(pg.dsn))
        return service.signing_denial(TENANT, seed.actor(name), version, ("TWSE:2330",), None, PURPOSE,
                                      CLASSIFICATION, at or datetime.now(timezone.utc))

    assert denial(SIGNER) is None
    assert denial(SIGNER, expires - timedelta(milliseconds=1)) is None
    assert denial(SIGNER, expires) == "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"

    approved(seed, "grant", {"role": "analyst_signer", "purpose": PURPOSE, "classification": CLASSIFICATION,
                             "resource_id": version, "valid_until": iso(seed.now + timedelta(days=20))},
             subject=REPLACEMENT)
    signing_ready(seed, str(uuid4()), subject=REPLACEMENT)
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)
    change_work(seed, SUPERVISOR, version, 2, "assign", REPLACEMENT)
    assert denial(SIGNER) == "PEOPLE_WORK_ASSIGNED_ELSEWHERE" and denial(REPLACEMENT) is None

    change_work(seed, REPLACEMENT, version, 3, "recuse")
    assert denial(REPLACEMENT) == "PEOPLE_WORK_RECUSED"
    service = rebuilt(runtime.people, PostgresPeopleRepository(pg.dsn))
    with pytest.raises(PlatformError) as refused:
        service.change_work(who(SUPERVISOR), version, {
            "action": "assign", "assignee_id": seed.actor(REPLACEMENT), "reason": "不得改回迴避人",
            "evidence_id": seed.asset("reassign recused").asset_id}, 4, "people:reassign-recused")
    assert refused.value.code == "PEOPLE_WORK_RECUSED"

    # The disclosure blocks from submission, before any review.
    propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, subject=SIGNER, maker=SIGNER)
    assert denial(SIGNER) == "PEOPLE_INSTRUMENT_CONFLICT"

    body, key = transfer(seed), "people:departed-maker"
    route = f"/staff/{seed.actor('analyst')}/changes"
    assert post(seed, HR, route, 1, key, body).status_code == 201
    approved(seed, "departure", {}, subject=SIGNER)
    approved(seed, "departure", {}, subject=HR, maker=SECOND_CHECKER)
    assert denial(SIGNER) == "PEOPLE_EMPLOYMENT_INACTIVE"
    before = events(pg)
    service = rebuilt(runtime.people, PostgresPeopleRepository(pg.dsn))
    for principal in (who(HR), service.access_principal(who(HR))):
        with pytest.raises(PlatformError) as departed:
            service.request_change(principal, seed.actor("analyst"), body, 1, key)
        assert departed.value.status == 403
    assert events(pg) == before

    # Each current fact leads back to the command, actor and time that made it.
    current = service.repository.read(TENANT)
    for item in current.changes.values():
        trail = [row for row in before if row[4] == item.id]
        assert trail[0][1:3] == (item.maker_id, "request_change") and trail[0][8]["evidence_id"] == item.evidence_id
        assert trail[-1][8] == item.project()
        if item.state == "approved":
            assert len(trail) == 2 and trail[1][1:3] == (item.checker_id, "decide_change")
            assert timedelta(0) <= item.decided_at - trail[1][6] < timedelta(minutes=1)
    assert [(row[1], row[8]["history"][-1]["action"]) for row in before if row[4] == version] == [
        (entry["actor_id"], entry["action"]) for entry in current.work[version].history]


# --- Concurrency --------------------------------------------------------------

class HeldRepository(PostgresPeopleRepository):
    """Keeps its transaction open until another connection waits for the tenant lock."""

    def __init__(self, dsn, admin):
        super().__init__(dsn)
        self.admin, self.holding = admin, Event()

    def command(self, *args):
        *head, apply = args

        def held(projection):
            result = apply(projection)
            self.holding.set()
            deadline = time.monotonic() + 8
            with psycopg.connect(self.admin, autocommit=True) as db:
                while not db.execute(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                    "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                ).fetchone()[0]:
                    assert time.monotonic() < deadline, "the contender never waited for the tenant lock"
                    time.sleep(0.01)
            return result

        return super().command(*head, held)


def outcome(call):
    try:
        return call()
    except PlatformError as error:
        return error


def contend(pg, service, first, second):
    held = HeldRepository(pg.dsn, pg.admin)
    left, right = rebuilt(service, held), rebuilt(service, PostgresPeopleRepository(pg.dsn))
    with ThreadPoolExecutor(2) as pool:
        winner = pool.submit(outcome, lambda: first(left))
        assert held.holding.wait(20)
        loser = pool.submit(outcome, lambda: second(right))
        return winner.result(30), loser.result(30)


@pytest.mark.parametrize("second", ["approve", "return"])
def test_two_connections_deciding_one_change_leave_one_decision(people, pg, second):
    runtime, seed = people
    proposal = propose(seed, "transfer", {"roles": ["analyst"]}).body
    winner, loser = contend(
        pg, runtime.people,
        lambda service: service.decide_change(who(CHECKER), proposal["id"], APPROVE, 1, "people:first-checker"),
        lambda service: service.decide_change(who(SECOND_CHECKER), proposal["id"],
                                              {"decision": second, "reason": "另一覆核人"}, 1, "people:second-checker"),
    )
    assert winner.body["state"] == "approved" and winner.body["checker_id"] == seed.actor(CHECKER)
    assert isinstance(loser, PlatformError) and (loser.status, loser.code) == (412, "PEOPLE_VERSION_STALE")
    assert [row[5] for row in events(pg)] == ["people.change_requested", "people.change_approved"]
    current = runtime.people.repository.read(TENANT)
    assert current.changes[proposal["id"]].project() == winner.body
    assert current.revisions[seed.actor(SIGNER)] == 3
    late = post(seed, SECOND_CHECKER, f"/changes/{proposal['id']}/decision", 2, "people:late-checker", APPROVE)
    assert (late.status_code, late.json()["code"]) == (409, "PEOPLE_CHANGE_DECIDED")


def test_same_key_sent_twice_at_once_commits_once(people, pg):
    runtime, seed = people
    body = transfer(seed)

    def send(service):
        return service.request_change(who(HR), seed.actor(SIGNER), body, 1, "people:double-send")

    first, second = contend(pg, runtime.people, send, send)
    assert (first.replayed, second.replayed) == (False, True)
    assert (first.body, first.revision) == (second.body, second.revision)
    assert len(events(pg)) == 1


def test_first_commands_of_a_tenant_are_serialized_without_a_row_to_lock(people, pg):
    runtime, seed = people
    gate = Barrier(4)
    bodies = {name: transfer(seed) for name in (SIGNER, REPLACEMENT, "analyst", "sales")}

    def send(name):
        service = rebuilt(runtime.people, PostgresPeopleRepository(pg.dsn))
        gate.wait(20)
        return service.request_change(who(HR), seed.actor(name), bodies[name], 1, f"people:first-{name}")

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(send, bodies))
    assert set(runtime.people.repository.read(TENANT).changes) == {result.body["id"] for result in results}
    assert pg.db.execute("SELECT array_agg(projection_revision ORDER BY projection_revision) "
                         "FROM people.command_event").fetchone()[0] == [1, 2, 3, 4]


# --- Receipts -----------------------------------------------------------------

def test_receipt_belongs_to_the_original_caller_tenant_and_content(people, pg):
    runtime, seed = people
    route, key, body = f"/staff/{seed.actor(SIGNER)}/changes", "people:shared-key", transfer(seed)
    original = post(seed, HR, route, 1, key, body)
    assert original.status_code == 201
    approved(seed, "training", {"course_code": PURPOSE, "valid_until": iso(seed.now + timedelta(days=9))})
    before = events(pg)
    runtime.people.repository = PostgresPeopleRepository(pg.dsn)

    replay = post(seed, HR, route, 1, key, body)
    assert (replay.status_code, replay.json(), replay.headers["ETag"]) == (
        201, original.json(), original.headers["ETag"])
    assert replay.headers["Idempotency-Replayed"] == "true"
    changed = post(seed, HR, route, 1, key, {**body, "reason": "異內容"})
    assert (changed.status_code, changed.json()["code"]) == (409, "PEOPLE_IDEMPOTENCY_CONFLICT")
    # Another eligible maker with the same key and content is judged as a new command.
    other = post(seed, SECOND_CHECKER, route, 1, key, body)
    assert (other.status_code, other.json()["code"]) == (412, "PEOPLE_VERSION_STALE")
    assert original.json()["id"] not in other.text
    assert post(seed, "sales", route, 1, key, body).status_code == 403
    foreign = seed.client.post(f"/api/v1/people/changes/{original.json()['id']}/decision", json=APPROVE, headers={
        "Authorization": OTHER_CHECKER, "If-Match": '"1"', "Idempotency-Key": key})
    assert (foreign.status_code, foreign.json()["code"]) == (404, "PEOPLE_CHANGE_NOT_FOUND")
    assert events(pg) == before

    # Below the service too: the same key and digest from someone else runs their own command.
    repository = runtime.people.repository
    mine, theirs = change(TENANT, seed.actor(HR)), change(TENANT, seed.actor(CHECKER))
    assert not record(repository, mine).replayed and not record(repository, theirs).replayed
    assert record(repository, theirs).body == theirs.project()


# --- Failure inside the transaction -------------------------------------------

RAISE = "RAISE EXCEPTION 'hidden-row-value'"
FAULTS = {
    "projection_write": ("CREATE TRIGGER fault BEFORE INSERT OR UPDATE ON people.projection", RAISE),
    "event_write": ("CREATE TRIGGER fault AFTER INSERT ON people.command_event", RAISE),
    "commit": ("CREATE CONSTRAINT TRIGGER fault AFTER INSERT ON people.command_event "
               "DEFERRABLE INITIALLY DEFERRED", RAISE),
    "connection_lost": ("CREATE TRIGGER fault AFTER INSERT ON people.command_event",
                        "PERFORM pg_terminate_backend(pg_backend_pid())"),
}


@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("existing", [False, True], ids=["first_command", "later_command"])
def test_failure_midway_rolls_back_projection_and_evidence(people, pg, fault, existing):
    runtime, seed = people
    if existing:
        propose(seed, "transfer", {"roles": ["analyst"]}, subject=REPLACEMENT)
    before = stored(pg), events(pg)
    assert len(before[1]) == existing
    trigger, action = FAULTS[fault]
    pg.db.execute("CREATE FUNCTION public.fault() RETURNS trigger LANGUAGE plpgsql AS "
                  f"$$ BEGIN {action}; RETURN NEW; END $$")
    pg.db.execute(f"{trigger} FOR EACH ROW EXECUTE FUNCTION public.fault()")
    route, body = f"/staff/{seed.actor(SIGNER)}/changes", transfer(seed)
    failed = post(seed, HR, route, 1, "people:midway", body)
    assert (failed.status_code, failed.json()["code"]) == (503, "PEOPLE_PERSISTENCE_UNAVAILABLE")
    assert failed.json()["retryable"] is True and "hidden" not in failed.text
    assert (stored(pg), events(pg)) == before
    assert seed.actor(SIGNER) not in runtime.people.repository.read(TENANT).revisions

    pg.db.execute("DROP FUNCTION public.fault() CASCADE")
    retried = post(seed, HR, route, 1, "people:midway", body)
    assert retried.status_code == 201 and retried.headers["Idempotency-Replayed"] == "false"
    assert len(events(pg)) == existing + 1


def test_failed_callback_and_unknown_actor_leave_nothing(pg):
    repository = PostgresPeopleRepository(pg.dsn)
    item = change(TENANT, str(PERSONAS_BY_KEY[HR].id))

    def broken(projection):
        projection.changes[item.id] = item
        raise RuntimeError("synthetic callback failure")

    with pytest.raises(RuntimeError, match="synthetic callback failure"):
        repository.command(TENANT, item.maker_id, "request_change", "people:broken", "a" * 64, item.proposed_at, broken)
    with pytest.raises(PeoplePersistenceUnavailable):
        record(repository, change(TENANT, str(uuid4())))  # Not provisioned in core.actor.
    assert (stored(pg), events(pg)) == ([], [])


def test_committed_evidence_cannot_be_changed_or_removed(pg):
    record(PostgresPeopleRepository(pg.dsn), change(TENANT, str(PERSONAS_BY_KEY[HR].id)))
    before = events(pg)
    for statement in ("UPDATE people.command_event SET event_type = event_type", "DELETE FROM people.command_event",
                      "TRUNCATE people.command_event CASCADE"):
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            pg.db.execute(statement)  # Even for the superuser of this disposable database.
        with psycopg.connect(pg.dsn) as db, pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT,))
            db.execute(statement)
    with psycopg.connect(pg.dsn) as db, pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.execute("DELETE FROM people.projection")
    assert events(pg) == before


# --- Tenant isolation and safe failure ----------------------------------------

def test_forced_rls_separates_tenants_without_repository_filters(pg):
    repository = PostgresPeopleRepository(pg.dsn)
    other_actor = next(str(p.actor_id) for p in OtherTenant._principals.values() if str(p.tenant_id) == OTHER)
    ours, theirs = change(TENANT, str(PERSONAS_BY_KEY[HR].id)), change(OTHER, other_actor)
    record(repository, ours)
    assert repository.read(OTHER).changes == {}
    record(repository, theirs)
    assert (list(repository.read(TENANT).changes), list(repository.read(OTHER).changes)) == ([ours.id], [theirs.id])

    assert pg.db.execute("SELECT count(*) FROM pg_class WHERE relnamespace = 'people'::regnamespace "
                         "AND relkind = 'r' AND relrowsecurity AND relforcerowsecurity").fetchone() == (3,)
    with psycopg.connect(pg.dsn) as db:
        for tenant, visible in ((None, []), (TENANT, [ours.id]), (OTHER, [theirs.id])):
            if tenant:
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
            assert [str(row[0]) for row in db.execute("SELECT resource_id FROM people.command_event")] == visible
            assert len(db.execute("SELECT revision FROM people.projection").fetchall()) == len(visible)
            assert db.execute("UPDATE people.projection SET revision = revision").rowcount == len(visible)
            foreign = TENANT if tenant != TENANT else OTHER
            assert db.execute("UPDATE people.projection SET revision = 9 WHERE tenant_id = %s", (foreign,)).rowcount == 0
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"), db.transaction():
                db.execute("INSERT INTO people.projection(tenant_id, revision, payload) VALUES (%s, 1, '{}')", (foreign,))
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"), db.transaction():
                db.execute(
                    "INSERT INTO people.command_event VALUES (%s, %s, 5, %s, 'request_change', 'people:forged', %s, %s, "
                    "'people.change_requested', now(), 1, '{}')", (foreign, uuid4(), ours.maker_id, "a" * 64, uuid4()))


@pytest.mark.parametrize("tenant", ["", "not-a-tenant", str(uuid4())], ids=["missing", "malformed", "unknown"])
def test_missing_or_unknown_tenant_fails_closed(pg, tenant):
    repository = PostgresPeopleRepository(pg.dsn)
    with pytest.raises(PeoplePersistenceUnavailable):
        repository.read(tenant)
    with pytest.raises(PeoplePersistenceUnavailable):
        record(repository, change(tenant, str(PERSONAS_BY_KEY[HR].id)))
    assert (stored(pg), events(pg)) == ([], [])


def test_wrong_logins_and_unreachable_server_are_refused_without_connection_details(pg):
    dsns = [make_conninfo(pg.dsn, user=user) for user in ("fixture_sales", "fixture_bypass", "postgres", "absent-login")]
    dsns += ["postgresql://hidden-user:hidden-password@127.0.0.1:1/hidden-database", "hidden-password is not a dsn"]
    for dsn in dsns:
        with pytest.raises(PeoplePersistenceUnavailable) as refused:
            PostgresPeopleRepository(dsn)
        # Only the message lines. Source lines of this file also name the logins.
        shown = "".join(traceback.format_exception_only(refused.value)) + refused.value.detail
        assert refused.value.__suppress_context__ or refused.value.__context__ is None
        assert not any(word in shown for word in ("hidden", "fixture_", "absent-login", "127.0.0.1"))


@pytest.mark.parametrize(("break_it", "restore"), [
    ("REVOKE longhao_m14 FROM fixture_people", "GRANT longhao_m14 TO fixture_people"),
    ("REVOKE UPDATE ON people.projection FROM longhao_m14", None),
    ("REVOKE INSERT ON people.command_event FROM longhao_m14", None),
    ("ALTER TABLE people.projection NO FORCE ROW LEVEL SECURITY", None),
    ("ALTER TABLE people.command_event DISABLE ROW LEVEL SECURITY", None),
    ("ALTER TABLE people.projection OWNER TO fixture_people", None),
    ("DROP SCHEMA people CASCADE", None),
], ids=["membership", "update", "insert", "no_force", "no_rls", "owner", "schema"])
def test_lost_privilege_or_isolation_stops_the_mounted_host(people, pg, break_it, restore):
    _runtime, seed = people
    staff(seed)
    route, body = f"/staff/{seed.actor(SIGNER)}/changes", transfer(seed)
    pg.db.execute(break_it)
    try:
        read = seed.client.get("/api/v1/people/staff", headers={"Authorization": PERSONAS_BY_KEY[HR].authorization})
        for response in (read, post(seed, HR, route, 1, "people:unprivileged", body)):
            assert (response.status_code, response.json()["code"]) == (503, "PEOPLE_PERSISTENCE_UNAVAILABLE")
            assert not any(word in response.text for word in ("fixture", "longhao_m14", "people.projection"))
    finally:
        if restore:  # Roles belong to the cluster, everything else to this test's database.
            pg.db.execute(restore)


@pytest.mark.parametrize("damage", [
    "DELETE FROM people.projection", "UPDATE people.projection SET revision = revision - 1",
], ids=["missing", "behind"])
def test_projection_behind_its_evidence_never_restores_revoked_duties(people, pg, damage):
    runtime, seed = people
    approved(seed, "departure", {})
    pg.db.execute(damage)
    with pytest.raises(PeoplePersistenceUnavailable):
        runtime.people.access_principal(who(SIGNER))
    with pytest.raises(PeoplePersistenceUnavailable):
        record(runtime.people.repository, change(TENANT, seed.actor(HR)))
    assert len(events(pg)) == 2
