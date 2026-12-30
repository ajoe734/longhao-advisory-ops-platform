"""UX5-ATTRIBUTION-DEV-11. Real migrations and the production repository in a disposable
PostgreSQL 16+ cluster (pgserver, else /usr/lib/postgresql). A missing toolchain is a failure,
never a skip. No environment DSN is read; every identity, asset and key is synthetic."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
import pytest

from conftest import (
    HANDOFF_EVIDENCE, HR_EVIDENCE, HR_OPERATOR, NOW, OTHER_TENANT, SALES_A, SALES_B, SERVICE_ACTOR, SUPERVISOR,
    SUPERVISOR_B, TENANT, FixedClock, contract_effective_envelope, contract_service_ended_envelope,
    contract_terminated_envelope, seed_policy,
)
from modules.ownership_pool.automation import HandoffAutomationService, LocalHandoffAssistant
from modules.ownership_pool.domain import (
    AuditEvent, ConflictError, DependencyUnavailableError, Job, NotFoundError, StaleVersionError, ValidationError,
    canonical_hash, wire_time,
)
from modules.ownership_pool.ports import FakeEvidencePort, FakeRestrictionPort
from modules.ownership_pool.postgres_repository import PostgresRepository
from modules.ownership_pool.repository import InMemoryRepository
from modules.ownership_pool.service import OwnershipPoolService
from workers.tasks.ownership_pool.consumer import M11EventConsumer
from workers.tasks.ownership_pool.tasks import LocalEventBus, OutboxPublisher, TaskRunner

DB = Path(__file__).resolve().parents[3] / "database"
SCHEMA = [
    *sorted((DB / "migrations").glob("*.sql")),
    DB / "proposals/M11/001_ownership_pool_reason_code_reconciliation.sql",
    DB / "proposals/ux-v5/attribution/ownership-pool-persistence.sql",
]
SYSTEM_ACTOR = "00000000-0000-0000-0000-000000000001"
OTHER_SALES = "20000000-0000-0000-0000-000000000007"
OTHER_SUPERVISOR = "20000000-0000-0000-0000-000000000008"
RETENTION = timedelta(days=3650)
KEY = "claim_pool_customer:postgres-0001"


class FixtureProtection:
    """Stands in for the host's authenticated encryption. Test use only."""

    is_fake = True

    def __init__(self, secret: bytes = b"fixture-key") -> None:
        self.secret = secret

    def _stream(self, size: int) -> bytes:
        return b"".join(sha256(self.secret + bytes([n])).digest() for n in range(size // 32 + 1))[:size]

    def _tag(self, tenant: str, purpose: str, body: bytes) -> bytes:
        return hmac.digest(self.secret, "\0".join((tenant, purpose)).encode() + body, "sha256")

    def seal(self, tenant: str, purpose: str, plaintext: bytes) -> tuple[str, bytes]:
        body = bytes(a ^ b for a, b in zip(plaintext, self._stream(len(plaintext))))
        return "fixture-v1", self._tag(tenant, purpose, body) + body

    def unseal(self, tenant: str, purpose: str, key_ref: str, ciphertext: bytes) -> bytes:
        tag, body = ciphertext[:32], ciphertext[32:]
        if key_ref != "fixture-v1" or not hmac.compare_digest(tag, self._tag(tenant, purpose, body)):
            raise ValueError("cannot authenticate")
        return bytes(a ^ b for a, b in zip(body, self._stream(len(body))))


# ---- disposable cluster ------------------------------------------------------


@contextmanager
def _cluster():
    with TemporaryDirectory(prefix="m11-") as root:
        try:
            import pgserver
        except ImportError:
            bins = sorted(
                (path.parent for path in Path("/usr/lib/postgresql").glob("*/bin/initdb") if int(path.parents[1].name) >= 16),
                key=lambda path: int(path.parent.name),
            )
            if not bins:
                pytest.fail("NOT RUN: a disposable PostgreSQL 16+ toolchain is required")
            data, env = Path(root) / "data", {k: v for k, v in os.environ.items() if not k.startswith("PG")}
            subprocess.run([bins[-1] / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8"], check=True, env=env)
            ctl = [bins[-1] / "pg_ctl", "-D", data, "-w"]
            subprocess.run([*ctl, "-o", f"-h '' -k {root}", "-l", Path(root) / "log", "start"], check=True, env=env)
            try:
                yield make_conninfo(host=root, user="postgres", dbname="postgres")
            finally:
                subprocess.run([*ctl, "-m", "fast", "stop"], check=True, env=env)
        else:
            with pgserver.get_server(str(Path(root) / "data"), cleanup_mode="delete") as server:
                yield server.get_uri()


def _seed(db) -> None:
    staff = (SUPERVISOR, SUPERVISOR_B, SALES_A, SALES_B, HR_OPERATOR, OTHER_SALES, OTHER_SUPERVISOR)
    policy = str(uuid4())
    for tenant in (TENANT, OTHER_TENANT):
        db.execute("INSERT INTO core.tenant (id, code) VALUES (%s, %s)", (tenant, tenant))
        for actor in (*staff, SERVICE_ACTOR, SYSTEM_ACTOR):
            db.execute(
                "INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label) VALUES (%s,%s,%s,%s,'fixture')",
                (tenant, actor, actor, "human" if actor in staff else "service"),
            )
        db.execute(
            "INSERT INTO core.retention_policy (tenant_id, id, policy_code, policy_version, trigger_event) "
            "VALUES (%s,%s,'fixture',1,'fixture')", (tenant, policy),
        )
        for asset in (HR_EVIDENCE, HANDOFF_EVIDENCE):
            db.execute(
                "INSERT INTO core.object_asset (tenant_id, id, storage_key, object_version, sha256, byte_length, media_type, "
                "classification, key_ref, retention_policy_id) VALUES (%s,%s,%s,'1',%s,0,'text/plain','internal','fixture',%s)",
                (tenant, asset, asset, "0" * 64, policy),
            )


@pytest.fixture(scope="module")
def cluster():
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            for path in SCHEMA:
                db.execute(path.read_text(encoding="utf-8"))
            db.execute("CREATE ROLE fixture_m11 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m11")
            db.execute("CREATE ROLE wrong_module LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10")
            db.execute("CREATE ROLE bypasses_rls LOGIN NOSUPERUSER BYPASSRLS IN ROLE longhao_m11")
            _seed(db)
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "m11_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(uri, dbname=name, autocommit=True, row_factory=dict_row) as db:
        yield SimpleNamespace(db=db, dsn=make_conninfo(uri, user="fixture_m11", dbname=name), clock=FixedClock())


# ---- composition -------------------------------------------------------------


def open_repository(pg, *, tenant=TENANT, protection=None, retention=RETENTION, dsn=None) -> PostgresRepository:
    return PostgresRepository(dsn or pg.dsn, tenant, protection or FixtureProtection(), receipt_retention=retention)


def compose(pg, repository) -> SimpleNamespace:
    """A fresh service and consumer. Two calls share nothing but the database."""
    evidence, restriction = FakeEvidencePort(), FakeRestrictionPort()
    for asset in (HR_EVIDENCE, HANDOFF_EVIDENCE):
        evidence.register(TENANT, asset)
    return SimpleNamespace(
        repository=repository, restriction=restriction,
        service=OwnershipPoolService(repository, evidence, restriction, clock=pg.clock),
        consumer=M11EventConsumer(repository, restriction, clock=pg.clock),
    )


def start(pg, **options) -> SimpleNamespace:
    return compose(pg, open_repository(pg, **options))


def new_customer(pg, tenant=TENANT) -> str:
    customer = str(uuid4())
    pg.db.execute("INSERT INTO customer.customer (tenant_id, id) VALUES (%s, %s)", (tenant, customer))
    return customer


def new_actor(pg, tenant=TENANT) -> str:
    actor = str(uuid4())
    pg.db.execute(
        "INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label) VALUES (%s,%s,%s,'human','fixture')",
        (tenant, actor, actor),
    )
    return actor


def pooled_customer(pg, app):
    """A first contract without an owner puts the customer in the company pool."""
    customer = new_customer(pg)
    app.consumer.consume(contract_effective_envelope(customer, str(uuid4()), starts_at=NOW, ends_at=NOW + timedelta(days=365)))
    pg.clock.advance(minutes=1)
    return next(entry for entry in app.repository.snapshot().pool_entries.values() if entry.customer_id == customer)


def claim_body(actor_id: str, **overrides) -> dict:
    return {"salesperson_id": actor_id, "first_contact_due_at": "2027-01-02T10:30:00+08:00", "reason_code": "pool_claim", **overrides}


def claim(app, actor, entry, *, key=KEY, version=None, raw=None, **overrides):
    raw = raw or json.dumps(claim_body(actor.actor_id, **overrides)).encode()
    return app.service.claim_pool_customer(
        actor, entry.id, json.loads(raw), expected_version=version or entry.version, idempotency_key=key, raw_body=raw,
    )


def lookup(app, actor, entry, raw: bytes, *, key=KEY) -> dict:
    return app.service.lookup_claim_receipt(
        actor, entry.id, customer_id=entry.customer_id, idempotency_key=key, expected_version=entry.version,
        raw_body_sha256=sha256(raw).hexdigest(),
    ).data


STORED = (
    "ownership.policy_version", "ownership.assignment", "ownership.pool_entry", "ownership.employee_departure",
    "ownership.pool_evaluation", "ownership.contract_window", "ownership.contract_service_end", "ownership.job",
    "ownership.outbox_redrive", "ownership.claim_receipt_evidence", "core.outbox", "core.inbox",
    "core.idempotency_record", "core.audit_event",
)


def stored(pg) -> dict[str, list]:
    """Every row of every table M11 writes, read by the cluster owner."""
    return {
        table: pg.db.execute(
            sql.SQL("SELECT to_jsonb(t) AS row FROM {} t ORDER BY to_jsonb(t)::text").format(sql.Identifier(*table.split(".")))
        ).fetchall()
        for table in STORED
    }


def counts(pg) -> dict[str, int]:
    return {table: len(rows) for table, rows in stored(pg).items()}


def stored_audit(pg) -> list[AuditEvent]:
    """Rebuild domain audit events the way a longhao_audit reader sees them."""
    with pg.db.transaction():
        pg.db.execute("SET LOCAL ROLE longhao_audit")
        pg.db.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT,))
        rows = pg.db.execute("SELECT * FROM core.audit_event ORDER BY created_at, id").fetchall()
    events = []
    for row in rows:
        event = AuditEvent(
            id=str(row["id"]), tenant_id=str(row["tenant_id"]), actor_id=str(row["actor_id"]), action=row["action"],
            aggregate_type=row["resource_type"], correlation_id=str(row["correlation_id"]), recorded_at=row["occurred_at"],
            **row["redacted_changes"],
        )
        assert str(row["resource_id"]) == (event.aggregate_id or event.id)
        assert row["outcome"] == ("denied" if event.reason_code else "success")
        events.append(event)
    return events


# ---- restart -----------------------------------------------------------------


def restart_scenario(pg, app, restart, supervisor, sales_a):
    entry = None

    def prepare():
        nonlocal entry
        seed_policy(app.service, supervisor)
        entry = pooled_customer(pg, app)
        return claim(app, sales_a, entry)

    first = prepare()
    restarted = restart()
    replay = claim(restarted, sales_a, entry)
    history = restarted.service.get_ownership_history(sales_a, entry.customer_id)
    return first, replay, history


def test_in_memory_control_loses_everything_on_restart(m11, supervisor, sales_a):
    """Control: the same steps fail on the process-local repository."""
    pg = SimpleNamespace(clock=FixedClock(), db=SimpleNamespace(execute=lambda *_: None))
    app = compose(pg, InMemoryRepository())
    with pytest.raises(NotFoundError):
        restart_scenario(pg, app, lambda: compose(pg, InMemoryRepository()), supervisor, sales_a)


def test_postgres_restart_replays_the_claim_and_keeps_the_history(pg, supervisor, sales_a):
    first, replay, history = restart_scenario(pg, start(pg), lambda: start(pg), supervisor, sales_a)
    assert replay.idempotency_replayed and not first.idempotency_replayed
    assert (replay.data, replay.status, replay.etag) == (first.data, first.status, first.etag)
    assert [item["id"] for item in history.data["items"]] == [first.data["id"]]


class RestartEveryCommit:
    """Production repository; after each commit a new one must read back the callback's state."""

    def __init__(self, pg) -> None:
        self.pg, self.repository, self.audit, self.commits = pg, open_repository(pg), [], 0

    def read(self, callback):
        return self.repository.read(callback)

    def snapshot(self):
        return self.repository.snapshot()

    def atomic(self, callback):
        seen = []

        def capture(state):
            result = callback(state)
            seen.append(deepcopy(state))
            return result

        result = self.repository.atomic(capture)
        expected, reopened = seen[0], open_repository(self.pg).snapshot()
        self.audit += expected.audit_events
        expected.audit_events = []
        for name in ("policies", "assignments", "pool_entries", "jobs"):
            rows, loaded = getattr(expected, name), getattr(reopened, name)
            for key, row in rows.items():
                # core.touch_version() stamps updated_at with the database clock on every UPDATE.
                if row != loaded[key]:
                    assert loaded[key].updated_at != row.updated_at
                    rows[key] = replace(row, updated_at=loaded[key].updated_at)
        assert reopened == expected
        self.commits += 1
        return result


def test_every_commit_reads_back_identically_in_a_new_repository(pg, supervisor, sales_a, hr_operator, ownership_service):
    repository = RestartEveryCommit(pg)
    app = compose(pg, repository)
    assert PostgresRepository.is_fake is False
    policy_version = seed_policy(app.service, supervisor)
    app.service.create_company_pool_policy(
        supervisor, {"lapse_days": 7, "departure_immediate": True}, idempotency_key="policy-create-0001",
    )

    # Claim, release, reassign, then the salesperson leaves.
    entry = pooled_customer(pg, app)
    claimed = claim(app, sales_a, entry)
    pg.clock.advance(minutes=1)
    app.service.release_maintenance_owner(
        supervisor, claimed.data["id"], {"reason_code": "handoff", "note": "合成備註", "evidence_asset_ids": [HANDOFF_EVIDENCE]},
        expected_version=1, idempotency_key="release-0001",
    )
    pg.clock.advance(minutes=1)
    app.service.assign_maintenance_owner(
        supervisor, entry.customer_id,
        {"salesperson_id": SALES_B, "effective_from": wire_time(pg.clock()), "reason_code": "redevelopment"},
        expected_version=1, idempotency_key="assign-0001",
    )
    pg.clock.advance(minutes=1)
    departure = {
        "employee_id": SALES_B, "effective_at": wire_time(pg.clock()), "hr_evidence_asset_id": HR_EVIDENCE, "reason_code": "resigned",
    }
    app.service.record_employee_departure(hr_operator, departure, idempotency_key="departure-0001")

    # A lapsed customer goes back to the pool; a restricted one is suppressed on release.
    pg.clock.advance(minutes=1)
    lapsed, contract, service_id = new_customer(pg), str(uuid4()), str(uuid4())
    ended = pg.clock()
    app.service.assign_maintenance_owner(
        supervisor, lapsed, {"salesperson_id": SALES_A, "effective_from": wire_time(ended), "reason_code": "assignment"},
        expected_version=1, idempotency_key="assign-0002",
    )
    app.consumer.consume(contract_service_ended_envelope(lapsed, contract, service_id, ended_at=ended))
    app.consumer.consume(contract_effective_envelope(lapsed, contract, starts_at=NOW, ends_at=NOW + timedelta(days=365)))
    app.consumer.consume(contract_service_ended_envelope(lapsed, contract, service_id, ended_at=ended, sequence_no=2))
    skipped = contract_terminated_envelope(lapsed, contract, terminated_at=ended, sequence_no=3)
    assert app.consumer.consume(skipped).status == "retry"
    app.consumer.consume(contract_terminated_envelope(lapsed, contract, terminated_at=ended, sequence_no=2))
    assert app.consumer.consume(skipped).status == "applied"
    pg.clock.advance(days=8)
    sweep = {"as_of": wire_time(pg.clock()), "policy_version": policy_version, "customer_ids": [lapsed]}
    for dry_run, key in ((True, "sweep-dry-0001"), (False, "sweep-live-0001")):
        result = app.service.evaluate_company_pool(ownership_service, {**sweep, "dry_run": dry_run}, idempotency_key=key)
        assert result.data["eligible_count"] == 1
    held = new_customer(pg)
    owned = app.service.assign_maintenance_owner(
        supervisor, held, {"salesperson_id": SALES_A, "effective_from": wire_time(pg.clock()), "reason_code": "assignment"},
        expected_version=1, idempotency_key="assign-0003",
    )
    app.restriction.restrict(TENANT, held)
    pg.clock.advance(minutes=1)
    app.service.release_maintenance_owner(
        supervisor, owned.data["id"], {"reason_code": "handoff"}, expected_version=1, idempotency_key="release-0002",
    )

    # Workers: publish, exhaust, redrive; an operational job likewise.
    bus = LocalEventBus()
    publisher = OutboxPublisher(repository, bus, max_attempts=1, clock=pg.clock)
    assert publisher.run_once("worker", 1).processed == 1
    bus.failure_mode = "timeout"
    assert publisher.run_once("worker", 1).dead_lettered == 1
    dead = next(event for event in repository.snapshot().outbox.values() if event.status == "dead_letter")
    publisher.redrive(TENANT, dead.event_id, "已核對業務結果")
    job = Job(str(uuid4()), TENANT, "probe", {"n": 1}, max_attempts=1, created_at=pg.clock(), updated_at=pg.clock())
    repository.atomic(lambda state: state.jobs.__setitem__((TENANT, job.id), job))
    runner = TaskRunner(repository, clock=pg.clock)
    runner.lease("worker")
    runner.fail(TENANT, job.id, "worker", "probe_failed")
    runner.redrive(TENANT, job.id, "已核對")

    final = open_repository(pg).snapshot()
    assert {item.entry_reason for item in final.pool_entries.values()} == {
        "unassigned_web", "manual_release", "employee_departure", "paid_service_lapse",
    }
    assert {item.state for item in final.pool_entries.values()} == {"available", "claimed", "suppressed"}
    assert {item.end_state for item in final.assignments.values()} == {None, "superseded", "released", "departure"}
    assert len(final.departures) == 1 and len(final.evaluations) == 2 and len(final.service_ends) == 1
    assert final.outbox[TENANT, dead.event_id].redrive_reason == "已核對業務結果"
    assert {event.status for event in final.outbox.values()} == {"pending", "published", "retry"}
    assert repository.commits > 20
    # Audit is insert-only for M11, so its content is checked as the audit reader.
    by_id = lambda event: event.id  # noqa: E731
    assert sorted(stored_audit(pg), key=by_id) == sorted(repository.audit, key=by_id)
    hashes = {str(row["id"]): row["event_hash"] for row in pg.db.execute("SELECT id, event_hash FROM core.audit_event")}
    assert hashes == {event.id: canonical_hash(vars(event)) for event in repository.audit}


# ---- concurrency -------------------------------------------------------------


def race(service_a, service_b, sales_a, sales_b, entry):
    def attempt(app, actor):
        try:
            return claim(app, actor, entry, key=f"race-{actor.actor_id}")
        except Exception as exc:  # compared below, never swallowed
            return exc

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(attempt, service_a, sales_a), pool.submit(attempt, service_b, sales_b)]
        return [future.result(timeout=30) for future in futures]


def test_two_connections_claiming_one_customer_commit_exactly_once(pg, supervisor, sales_a, sales_b):
    app_a, app_b = start(pg), start(pg)
    seed_policy(app_a.service, supervisor)
    entry = pooled_customer(pg, app_a)
    before = counts(pg)

    def hold_until_the_other_waits(tenant_id, customer_id):
        # Runs inside the winner's transaction, so both transactions really overlap.
        deadline = time.monotonic() + 8
        while not pg.db.execute("SELECT 1 FROM pg_locks WHERE locktype='advisory' AND NOT granted "
                                "AND database=(SELECT oid FROM pg_database WHERE datname=current_database())").fetchone():
            assert time.monotonic() < deadline, "the second claim never reached the tenant lock"
            time.sleep(0.01)
        return False

    app_a.restriction.is_restricted = app_b.restriction.is_restricted = hold_until_the_other_waits
    results = race(app_a, app_b, sales_a, sales_b, entry)
    winner, = [item for item in results if not isinstance(item, Exception)]
    loser, = [item for item in results if isinstance(item, Exception)]

    # The in-memory repository gives the losing claim the same result.
    memory = SimpleNamespace(clock=FixedClock(), db=SimpleNamespace(execute=lambda *_: None))
    control = compose(memory, InMemoryRepository())
    seed_policy(control.service, supervisor)
    control_loser, = [
        item for item in race(control, control, sales_a, sales_b, pooled_customer(memory, control)) if isinstance(item, Exception)
    ]
    assert type(loser) is type(control_loser) is StaleVersionError
    assert (loser.code, loser.current_version) == (control_loser.code, control_loser.current_version)

    after = counts(pg)
    grown = {table: after[table] - before[table] for table in STORED if after[table] != before[table]}
    assert grown == {
        "ownership.assignment": 1, "core.outbox": 1, "core.idempotency_record": 1, "ownership.claim_receipt_evidence": 1,
        "core.audit_event": 2,  # one success, one rejection
    }
    state = open_repository(pg).snapshot()
    assert state.current_assignment[TENANT, entry.customer_id] == winner.data["id"]
    assert state.pool_entries[TENANT, entry.id].claimed_by == winner.data["salesperson_id"]
    with pytest.raises(ConflictError) as late:
        claim(start(pg), sales_b, entry, key="race-late-0001", version=entry.version + 1)
    assert late.value.code == "pool_entry_not_available"


def test_a_writer_outside_the_tenant_lock_is_caught_by_the_version_check(pg, supervisor, sales_a):
    app = start(pg)
    seed_policy(app.service, supervisor)
    entry = pooled_customer(pg, app)
    before = counts(pg)

    def edit_behind_the_lock(tenant_id, customer_id):
        pg.db.execute("UPDATE ownership.pool_entry SET evaluation_snapshot='{}' WHERE id=%s", (entry.id,))
        return False

    app.restriction.is_restricted = edit_behind_the_lock
    with pytest.raises(StaleVersionError):
        claim(app, sales_a, entry)
    assert counts(pg) == {**before, "core.audit_event": before["core.audit_event"] + 1}


# ---- original key and receipt ------------------------------------------------


def test_original_key_replays_only_for_its_caller_and_payload(pg, supervisor, sales_a, sales_b):
    app = start(pg)
    seed_policy(app.service, supervisor)
    entry = pooled_customer(pg, app)
    raw = json.dumps(claim_body(SALES_A), indent=1).encode()
    first = claim(app, sales_a, entry, raw=raw)
    committed = stored(pg)

    restarted = start(pg)
    replay = claim(restarted, sales_a, entry, raw=raw)
    assert replay.idempotency_replayed and (replay.data, replay.etag) == (first.data, first.etag)
    accepted = lookup(restarted, sales_a, entry, raw)
    assert accepted["kind"] == "accepted" and accepted["command"]["body"] == raw.decode()
    assert accepted["assignment"] == {**first.data, "allowed_actions": []}
    # Another caller cannot tell this receipt from one that never existed.
    assert lookup(restarted, sales_b, entry, raw) == lookup(restarted, sales_b, entry, raw, key="never-used-0001") == {"kind": "unknown"}
    assert stored(pg) == committed

    with pytest.raises(ConflictError) as reused:
        claim(restarted, sales_a, entry, reason_code="another_reason")
    assert reused.value.code == "idempotency_conflict"
    with pytest.raises(StaleVersionError):  # same key, other caller: a new command, not a replay
        claim(restarted, sales_b, entry)
    audit = "core.audit_event"
    assert {**stored(pg), audit: None} == {**committed, audit: None}

    # The exact body exists only as ciphertext.
    everything = json.dumps(stored(pg), ensure_ascii=False, default=str)
    assert json.dumps(raw.decode())[1:-1] not in everything and raw.hex() not in everything
    row = pg.db.execute("SELECT * FROM ownership.claim_receipt_evidence").fetchone()
    assert b"first_contact_due_at" not in row["body_ciphertext"] and row["key_version"] == "fixture-v1"


def test_unreadable_or_expired_original_is_unconfirmable_but_still_replays(pg, supervisor, sales_a):
    app = start(pg, retention=timedelta(seconds=1))
    seed_policy(app.service, supervisor)
    raw = json.dumps(claim_body(SALES_A)).encode()
    pg.clock.value = pg.db.execute("SELECT clock_timestamp() AS now").fetchone()["now"] - timedelta(days=1)
    entry = pooled_customer(pg, app)
    first = claim(app, sales_a, entry, raw=raw)
    assert lookup(app, sales_a, entry, raw) == {"kind": "unknown"}
    assert claim(start(pg), sales_a, entry, raw=raw).data == first.data

    app = start(pg)
    other = pooled_customer(pg, app)
    second = claim(app, sales_a, other, raw=raw, key="claim-sealed-0001")
    assert lookup(app, sales_a, other, raw, key="claim-sealed-0001")["kind"] == "accepted"
    rotated = start(pg, protection=FixtureProtection(b"lost-key"))
    assert lookup(rotated, sales_a, other, raw, key="claim-sealed-0001") == {"kind": "unknown"}
    assert claim(rotated, sales_a, other, raw=raw, key="claim-sealed-0001").data == second.data


# ---- rollback ----------------------------------------------------------------


@pytest.mark.parametrize("table", ["core.audit_event", "core.outbox", "core.idempotency_record", "ownership.claim_receipt_evidence"])
def test_a_failed_write_rolls_back_the_whole_claim(pg, supervisor, sales_a, table):
    app = start(pg)
    seed_policy(app.service, supervisor)
    entry = pooled_customer(pg, app)
    before = stored(pg)
    pg.db.execute("CREATE FUNCTION public.fail_write() RETURNS trigger LANGUAGE plpgsql AS "
                  "$$ BEGIN RAISE EXCEPTION 'secret-row-value' USING ERRCODE='58030'; END $$")
    pg.db.execute(sql.SQL("CREATE TRIGGER fail_write BEFORE INSERT ON {} FOR EACH ROW EXECUTE FUNCTION public.fail_write()")
                  .format(sql.Identifier(*table.split("."))))
    with pytest.raises(DependencyUnavailableError) as failed:
        claim(app, sales_a, entry)
    assert failed.value.code == "persistence_unavailable" and "secret" not in str(failed.value)
    after = stored(pg)
    audit = "core.audit_event"
    assert {**after, audit: None} == {**before, audit: None}
    assert len(after[audit]) - len(before[audit]) == (table != audit)  # only the separate rejection record

    pg.db.execute(sql.SQL("DROP TRIGGER fail_write ON {}").format(sql.Identifier(*table.split("."))))
    assert not claim(start(pg), sales_a, entry).idempotency_replayed


def test_a_lost_connection_or_callback_error_commits_nothing(pg, supervisor, sales_a):
    app = start(pg)
    seed_policy(app.service, supervisor)
    entry = pooled_customer(pg, app)
    before = stored(pg)

    def lose_connection(state):
        state.pool_entries[TENANT, entry.id].state = "suppressed"
        assert pg.db.execute("SELECT count(pg_terminate_backend(pid)) AS n FROM pg_stat_activity "
                             "WHERE usename='fixture_m11' AND datname=current_database()").fetchone()["n"] == 1

    with pytest.raises(DependencyUnavailableError):
        app.repository.atomic(lose_connection)

    # The callback's own error comes out unchanged, as in memory. A port timeout
    # is an OSError and must not be reported as a database outage.
    for error in (LookupError("callback failed"), TimeoutError("port timed out")):
        def interrupt(state):
            state.assignments.clear()
            raise error

        for run in (app.repository.atomic, app.repository.read):
            with pytest.raises(type(error)) as raised:
                run(interrupt)
            assert raised.value is error
    app.repository.read(lambda state: state.assignments.clear())
    assert stored(pg) == before


# ---- isolation and safe failure ----------------------------------------------


def test_forced_rls_rejects_cross_tenant_reads_and_writes(pg, supervisor, sales_a, other_tenant_sales, other_tenant_supervisor):
    app = start(pg)
    seed_policy(app.service, supervisor)
    entry = pooled_customer(pg, app)
    before = stored(pg)

    # The same record written under the other tenant's identity.
    with pytest.raises(DependencyUnavailableError):
        app.service.propose_policy_version(other_tenant_supervisor)
    with pytest.raises(DependencyUnavailableError):
        claim(app, other_tenant_sales, entry)
    other = start(pg, tenant=OTHER_TENANT)
    assert not other.repository.snapshot().pool_entries and not other.repository.snapshot().outbox
    with pytest.raises(NotFoundError):
        claim(other, other_tenant_sales, entry)
    assert {**stored(pg), "core.audit_event": None} == {**before, "core.audit_event": None}

    tables = [table for table in STORED if table != "core.audit_event"]
    forced = pg.db.execute("SELECT bool_and(relrowsecurity AND relforcerowsecurity) AS ok, count(*) AS n FROM pg_class "
                           "WHERE oid = ANY(%s::regclass[])", (list(STORED),)).fetchone()
    assert forced == {"ok": True, "n": len(STORED)}
    with psycopg.connect(pg.dsn, autocommit=True) as db:
        db.execute("SET ROLE longhao_m11")
        for tenant in ("", OTHER_TENANT):  # no tenant setting, then the wrong tenant
            db.execute("SELECT set_config('app.tenant_id', %s, false)", (tenant,))
            for table in tables:
                query = sql.SQL("SELECT count(*) FROM {} WHERE tenant_id=%s").format(sql.Identifier(*table.split(".")))
                assert db.execute(query, (TENANT,)).fetchone() == (0,)
            assert db.execute("UPDATE ownership.pool_entry SET claimed_at=NULL").rowcount == 0
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute("INSERT INTO ownership.contract_service_end VALUES (%s,%s,%s,now())", (TENANT, uuid4(), uuid4()))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("SELECT * FROM core.audit_event")


def test_missing_tenant_role_or_privilege_fails_without_leaking_the_connection(pg):
    secret = "do-not-leak"
    attempts = [
        dict(tenant=""), dict(tenant=None), dict(tenant=str(uuid4())), dict(dsn=" "),
        dict(dsn=make_conninfo(pg.dsn, user="wrong_module", password=secret)),
        dict(dsn=make_conninfo(pg.dsn, user="postgres", password=secret)),
        dict(dsn=make_conninfo(pg.dsn, user="bypasses_rls", password=secret)),
        dict(dsn=f"host=/nonexistent-m11 user=fixture_m11 password={secret}"),
        dict(retention=timedelta()),
    ]
    for options in attempts:
        with pytest.raises(RuntimeError) as refused:
            open_repository(pg, **options)
        assert refused.value.__suppress_context__ or refused.value.__context__ is None
        assert all(word not in str(refused.value) for word in (secret, "fixture_m11", "wrong_module", "/"))

    repository = open_repository(pg)
    pg.db.execute("REVOKE UPDATE ON ownership.pool_entry FROM longhao_m11")
    with pytest.raises(DependencyUnavailableError) as revoked:
        repository.snapshot()
    assert str(revoked.value) == "M11 persistence is unavailable"


# ---- explicit refusals ---------------------------------------------------------


def test_automation_records_are_refused_not_dropped(pg, sales_a):
    repository = open_repository(pg)
    before = stored(pg)
    with pytest.raises(DependencyUnavailableError) as refused:
        HandoffAutomationService(repository, LocalHandoffAssistant()).summarize(
            sales_a, {"reason_code": "handoff", "valid_from": wire_time(NOW), "valid_until": None}, [],
        )
    assert refused.value.code == "automation_storage_unsupported" and not refused.value.retryable
    assert stored(pg) == before


def test_database_only_rules_become_safe_domain_errors(pg, supervisor):
    app = start(pg)
    seed_policy(app.service, supervisor)

    def assign(customer, key, version=1):
        return app.service.assign_maintenance_owner(
            supervisor, customer, {"salesperson_id": SALES_A, "effective_from": wire_time(NOW), "reason_code": "assignment"},
            expected_version=version, idempotency_key=key,
        )

    with pytest.raises(ConflictError) as unknown_customer:
        assign(str(uuid4()), "assign-unknown-0001")
    assert unknown_customer.value.code == "ownership_reference_missing"
    customer = new_customer(pg)
    assign(customer, "assign-first-0001")
    with pytest.raises(ValidationError) as empty_interval:
        assign(customer, "assign-empty-0001")
    assert empty_interval.value.code == "invalid_interval_order"
    with pytest.raises(ValidationError) as unstorable:
        app.service.assign_maintenance_owner(
            supervisor, new_customer(pg), {"salesperson_id": SALES_A, "effective_from": wire_time(NOW), "reason_code": "nul\x00"},
            expected_version=1, idempotency_key="assign-nul-0001",
        )
    assert str(unstorable.value) == "a value cannot be stored"
    assert len(open_repository(pg).snapshot().assignments) == 1


# ---- B1 / B2 / B3 & mixed-batch boundaries (UX5-ATTRIBUTION-DEV-15) ----------


def test_pg16_b1_reassigning_suppressed_entry_closes_it_and_prevents_double_ownership(pg, supervisor, sales_a, sales_b):
    app = start(pg)
    seed_policy(app.service, supervisor)
    customer = new_customer(pg)
    app.restriction.restrict(TENANT, customer, source="compliance")
    app.consumer.consume(contract_effective_envelope(customer, str(uuid4()), starts_at=NOW, ends_at=NOW + timedelta(days=30)))

    entry = next(e for e in open_repository(pg).snapshot().pool_entries.values() if e.customer_id == customer)
    assert (entry.state, entry.suppressed_reason) == ("suppressed", "compliance_hold")

    pg.clock.advance(seconds=1)
    assigned = app.service.assign_maintenance_owner(
        supervisor, customer,
        {"salesperson_id": SALES_B, "effective_from": wire_time(pg.clock()), "reason_code": "assignment"},
        expected_version=entry.version, idempotency_key="pg16-b1-assign-001",
    )
    assert assigned.status == 201

    reloaded = open_repository(pg).snapshot()
    closed_entry = reloaded.pool_entries[(TENANT, entry.id)]
    assert closed_entry.state == "claimed"
    assert closed_entry.suppressed_reason is None
    assert closed_entry.claimed_by == SALES_B

    app.restriction.clear(TENANT, customer)
    listed = next(row for row in app.service.list_company_pool(sales_a).data["items"] if row["id"] == entry.id)
    assert (listed["state"], listed["allowed_actions"]) == ("claimed", [])
    with pytest.raises(ConflictError) as conflict:
        claim(app, sales_a, closed_entry, key="pg16-b1-claim-001", version=closed_entry.version)
    assert conflict.value.code == "pool_entry_not_available"

    open_rows = [a for a in open_repository(pg).snapshot().assignments.values() if a.customer_id == customer and a.valid_until is None]
    assert len(open_rows) == 1 and open_rows[0].owner_actor_id == SALES_B


def test_pg16_b2_departure_boundaries_satisfy_strict_interval_check(pg, supervisor, hr_operator, sales_a, sales_b):
    app = start(pg)
    seed_policy(app.service, supervisor)

    # Equal boundary: effective_at == valid_from and now == valid_from.
    c_equal = new_customer(pg)
    t_equal = pg.clock()
    a_equal = app.service.assign_maintenance_owner(
        supervisor, c_equal,
        {"salesperson_id": SALES_A, "effective_from": wire_time(t_equal), "reason_code": "assignment"},
        expected_version=1, idempotency_key="pg16-b2-equal-assign",
    )
    with pytest.raises(ValidationError) as eq_err:
        app.service.assign_maintenance_owner(
            supervisor, c_equal,
            {"salesperson_id": SALES_B, "effective_from": wire_time(t_equal), "reason_code": "assignment"},
            expected_version=1, idempotency_key="pg16-b2-equal-reject",
        )
    assert eq_err.value.code == "invalid_interval_order"

    dep_equal = app.service.record_employee_departure(
        hr_operator,
        {"employee_id": SALES_A, "effective_at": wire_time(t_equal), "hr_evidence_asset_id": HR_EVIDENCE, "reason_code": "resignation"},
        idempotency_key="pg16-b2-equal-dep",
    )
    assert dep_equal.status == 202 and dep_equal.data["assignments_closed"] == 1
    snap_equal = open_repository(pg).snapshot()
    closed_equal = snap_equal.assignments[(TENANT, a_equal.data["id"])]
    assert closed_equal.valid_from == t_equal
    assert closed_equal.valid_until == t_equal + timedelta(microseconds=1)
    assert closed_equal.end_state == "departure"
    entry_equal = next(e for e in snap_equal.pool_entries.values() if e.customer_id == c_equal)
    assert entry_equal.evaluation_snapshot["departure_effective_at"] == wire_time(t_equal)
    assert snap_equal.departures[(TENANT, dep_equal.data["departure_id"])].effective_at == t_equal

    # Retroactive boundary: effective_at < valid_from and now == valid_from.
    pg.clock.advance(minutes=1)
    c_retro = new_customer(pg)
    t_retro_from = pg.clock()
    t_retro_eff = t_retro_from - timedelta(hours=1)
    a_retro = app.service.assign_maintenance_owner(
        supervisor, c_retro,
        {"salesperson_id": SALES_B, "effective_from": wire_time(t_retro_from), "reason_code": "assignment"},
        expected_version=1, idempotency_key="pg16-b2-retro-assign",
    )
    dep_retro = app.service.record_employee_departure(
        hr_operator,
        {"employee_id": SALES_B, "effective_at": wire_time(t_retro_eff), "hr_evidence_asset_id": HR_EVIDENCE, "reason_code": "resignation"},
        idempotency_key="pg16-b2-retro-dep",
    )
    assert dep_retro.status == 202 and dep_retro.data["assignments_closed"] == 1
    snap_retro = open_repository(pg).snapshot()
    closed_retro = snap_retro.assignments[(TENANT, a_retro.data["id"])]
    assert closed_retro.valid_from == t_retro_from
    assert closed_retro.valid_until == t_retro_from + timedelta(microseconds=1)
    assert closed_retro.end_state == "departure"
    entry_retro = next(e for e in snap_retro.pool_entries.values() if e.customer_id == c_retro)
    assert entry_retro.evaluation_snapshot["departure_effective_at"] == wire_time(t_retro_eff)
    assert snap_retro.departures[(TENANT, dep_retro.data["departure_id"])].effective_at == t_retro_eff

    # Future-dated boundary: valid_from > now and effective_at <= now.
    pg.clock.advance(minutes=1)
    sales_c = new_actor(pg)
    c_future = new_customer(pg)
    t_future_now = pg.clock()
    t_future_from = t_future_now + timedelta(days=2)
    a_future = app.service.assign_maintenance_owner(
        supervisor, c_future,
        {"salesperson_id": sales_c, "effective_from": wire_time(t_future_from), "reason_code": "assignment"},
        expected_version=1, idempotency_key="pg16-b2-future-assign",
    )
    dep_future = app.service.record_employee_departure(
        hr_operator,
        {"employee_id": sales_c, "effective_at": wire_time(t_future_now), "hr_evidence_asset_id": HR_EVIDENCE, "reason_code": "resignation"},
        idempotency_key="pg16-b2-future-dep",
    )
    assert dep_future.status == 202 and dep_future.data["assignments_closed"] == 1
    snap_future = open_repository(pg).snapshot()
    closed_future = snap_future.assignments[(TENANT, a_future.data["id"])]
    assert closed_future.valid_from == t_future_from
    assert closed_future.valid_until == t_future_from + timedelta(microseconds=1)
    assert closed_future.end_state == "departure"
    entry_future = next(e for e in snap_future.pool_entries.values() if e.customer_id == c_future)
    assert entry_future.evaluation_snapshot["departure_effective_at"] == wire_time(t_future_now)
    assert snap_future.departures[(TENANT, dep_future.data["departure_id"])].effective_at == t_future_now


def test_pg16_b3_departure_draft_only_and_retroactive_policy_fallback(
    pg, supervisor, supervisor_b, hr_operator, sales_a, sales_b
):
    app = start(pg)
    draft = app.service.propose_policy_version(supervisor, lapse_days=7)

    # Case A: draft-only policy still records departure, revokes access, and cites no draft policy.
    c_draft = new_customer(pg)
    a_draft = app.service.assign_maintenance_owner(
        supervisor, c_draft,
        {"salesperson_id": SALES_A, "effective_from": wire_time(pg.clock()), "reason_code": "assignment"},
        expected_version=1, idempotency_key="pg16-b3-draft-assign",
    )
    dep_draft = app.service.record_employee_departure(
        hr_operator,
        {"employee_id": SALES_A, "effective_at": wire_time(pg.clock()), "hr_evidence_asset_id": HR_EVIDENCE, "reason_code": "resignation"},
        idempotency_key="pg16-b3-draft-dep",
    )
    assert dep_draft.status == 202
    assert dep_draft.data["assignments_closed"] == 1
    assert dep_draft.data["pool_entries_created"] == 0

    reloaded_draft = open_repository(pg).snapshot()
    closed_draft = reloaded_draft.assignments[(TENANT, a_draft.data["id"])]
    assert closed_draft.valid_until > closed_draft.valid_from
    assert closed_draft.end_state == "departure"
    assert (TENANT, c_draft) not in reloaded_draft.current_assignment
    assert not reloaded_draft.pool_entries

    with pytest.raises(ValidationError) as revoked_err:
        app.service.assign_maintenance_owner(
            supervisor, c_draft,
            {"salesperson_id": SALES_A, "effective_from": wire_time(pg.clock() + timedelta(seconds=1)), "reason_code": "assignment"},
            expected_version=1, idempotency_key="pg16-b3-revoked-assign",
        )
    assert revoked_err.value.code == "salesperson_departed"

    reassigned = app.service.assign_maintenance_owner(
        supervisor, c_draft,
        {"salesperson_id": SALES_B, "effective_from": wire_time(pg.clock() + timedelta(seconds=1)), "reason_code": "assignment"},
        expected_version=1, idempotency_key="pg16-b3-reassign-b",
    )
    assert reassigned.status == 201

    # Case B: retroactive departure falls back to approved policy effective at registration time.
    c_retro = new_customer(pg)
    sales_c = new_actor(pg)
    t0 = pg.clock()
    a_retro = app.service.assign_maintenance_owner(
        supervisor, c_retro,
        {"salesperson_id": sales_c, "effective_from": wire_time(t0), "reason_code": "assignment"},
        expected_version=1, idempotency_key="pg16-b3-retro-assign",
    )
    pg.clock.value = t0 + timedelta(days=5)
    app.service.approve_policy_version(supervisor_b, draft.data["id"], expected_version=1)
    pg.clock.value = t0 + timedelta(days=10)
    t_eff = t0 + timedelta(days=2)
    dep_retro = app.service.record_employee_departure(
        hr_operator,
        {"employee_id": sales_c, "effective_at": wire_time(t_eff), "hr_evidence_asset_id": HR_EVIDENCE, "reason_code": "resignation"},
        idempotency_key="pg16-b3-retro-dep",
    )
    assert dep_retro.status == 202
    assert dep_retro.data["assignments_closed"] == 1
    assert dep_retro.data["pool_entries_created"] == 1

    reloaded_retro = open_repository(pg).snapshot()
    closed_retro = reloaded_retro.assignments[(TENANT, a_retro.data["id"])]
    assert closed_retro.valid_until == t_eff
    retro_entry = next(e for e in reloaded_retro.pool_entries.values() if e.customer_id == c_retro)
    assert retro_entry.policy_version == "company_pool_lapse:1"
    assert retro_entry.evaluation_snapshot["departure_effective_at"] == wire_time(t_eff)


def test_pg16_mixed_batch_evaluation_preview_and_live_agree_with_no_partial_writes(pg, supervisor, ownership_service):
    app = start(pg)
    policy = seed_policy(app.service, supervisor)
    customers = []
    for index in (1, 2):
        customer = new_customer(pg)
        customers.append(customer)
        app.consumer.consume(contract_effective_envelope(
            customer, str(uuid4()), starts_at=NOW - timedelta(days=40), ends_at=NOW - timedelta(days=10),
        ))
        pg.clock.advance(seconds=1)
        app.service.assign_maintenance_owner(
            supervisor, customer,
            {"salesperson_id": SALES_A, "effective_from": wire_time(pg.clock()), "reason_code": "assignment"},
            expected_version=1, idempotency_key=f"pg16-batch-assign-{index}",
        )

    second_valid_from = pg.clock()
    pg.clock.advance(seconds=1)

    for offset_us in (-1, 0):
        cutoff = wire_time(second_valid_from + timedelta(microseconds=offset_us))
        before = stored(pg)
        for dry_run in (True, False):
            with pytest.raises(ValidationError) as err:
                app.service.evaluate_company_pool(
                    ownership_service,
                    {"as_of": cutoff, "policy_version": policy, "dry_run": dry_run, "customer_ids": customers},
                    idempotency_key=f"pg16-batch-{offset_us}-{int(dry_run)}",
                )
            assert err.value.code == "invalid_interval_order"
            assert err.value.field_name == "as_of"
        after = stored(pg)
        audit = "core.audit_event"
        assert {**after, audit: None} == {**before, audit: None}

    ok_cutoff = wire_time(second_valid_from + timedelta(microseconds=1))
    preview = app.service.evaluate_company_pool(
        ownership_service,
        {"as_of": ok_cutoff, "policy_version": policy, "dry_run": True, "customer_ids": customers},
        idempotency_key="pg16-batch-ok-dry",
    )
    assert preview.status == 202 and preview.data["eligible_count"] == 2
    assert sum(1 for e in open_repository(pg).snapshot().pool_entries.values() if e.entry_reason == "paid_service_lapse") == 0

    live = app.service.evaluate_company_pool(
        ownership_service,
        {"as_of": ok_cutoff, "policy_version": policy, "dry_run": False, "customer_ids": customers},
        idempotency_key="pg16-batch-ok-live",
    )
    assert live.status == 202 and live.data["eligible_count"] == 2
    assert sum(1 for e in open_repository(pg).snapshot().pool_entries.values() if e.entry_reason == "paid_service_lapse") == 2


def test_contract_gap_filled_by_renewal_survives_worker_restart(pg):
    from conftest import _envelope

    customer, contract = new_customer(pg), str(uuid4())
    end = NOW + timedelta(days=365)
    effective = contract_effective_envelope(customer, contract, starts_at=NOW, ends_at=end)
    renewal = _envelope(
        event_type="contract.renewal_instruction_recorded", producer="M02", aggregate_type="contract",
        aggregate_id=contract, aggregate_version=2, sequence_no=2,
        payload={"contract_id": contract, "customer_id": customer, "decision": "authorized",
                 "contract_service_ids": [str(uuid4())], "service_ends_at": wire_time(end),
                 "recorded_at": wire_time(NOW)},
    )
    terminated = contract_terminated_envelope(customer, contract, terminated_at=end, sequence_no=3)
    for event in (terminated, renewal):
        assert start(pg).consumer.consume(event).status == "retry"
    assert start(pg).consumer.consume(effective).status == "applied"
    assert start(pg).consumer.consume(renewal).result_code == "renewal_instruction_observed"
    assert start(pg).consumer.consume(terminated).status == "applied"
    state = start(pg).repository.snapshot()
    assert state.contracts[TENANT, contract].terminated_at == end
    for event in (effective, renewal, terminated):
        assert start(pg).consumer.consume(event).status == "duplicate"
    assert start(pg).repository.snapshot() == state


def test_host_verifies_unseen_termination_only_for_its_tenant(pg):
    from modules.ownership_pool.plugin import M11Host
    from test_ux5_postgres_composition import HostPorts, bare_runtime

    ports = HostPorts()
    runtime = bare_runtime(ports)
    host = M11Host((open_repository(pg, protection=ports),), ports, ports)
    event = contract_terminated_envelope(new_customer(pg), str(uuid4()), terminated_at=NOW, sequence_no=1)
    checked = []

    def verify(row):
        checked.append(row)
        return row == event

    source = SimpleNamespace(is_fake=False, tenant_id=TENANT, verify_termination=verify)
    with pytest.raises(RuntimeError, match="tenant mismatch"):
        host.consumer_for(runtime, OTHER_TENANT, source)
    with pytest.raises(RuntimeError, match="trusted adapters"):
        host.consumer_for(runtime, TENANT, SimpleNamespace(is_fake=True, verify_termination=verify))
    consumer = host.consumer_for(runtime, TENANT, source)
    with pytest.raises(ValidationError):
        consumer.consume(dict(event, tenant_id=OTHER_TENANT))
    assert not checked
    with pytest.raises(NotFoundError):
        consumer.consume(dict(event, event_id=str(uuid4())))
    assert not consumer.repository.snapshot().inbox
    assert consumer.consume(event).result_code == "termination_before_effect"
    restarted = M11Host((open_repository(pg, protection=ports),), ports, ports)
    assert restarted.consumer_for(runtime, TENANT, source).consume(event).status == "duplicate"
    assert len(checked) == 2
    state = consumer.repository.snapshot()
    assert not state.contracts and not state.current_assignment
    assert len(state.inbox) == 1
