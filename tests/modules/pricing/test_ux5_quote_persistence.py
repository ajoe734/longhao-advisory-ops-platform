"""W04/W05. Real quote repository and core migrations, synthetic authorities only."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from longhao_platform.types import PlatformError
from modules.pricing.commands import QuoteCommands
from modules.pricing.postgres_repository import PostgresQuoteRepository
from modules.pricing.quotes import VerifiedReceipt, VerifiedReview
from test_ux5_quote_commands import (
    ACCEPT, ADAPTER, CHECKER, CREATE, OPS, QUOTE, REVIEW, REVISE, SALES, START, TENANT, Sources, command, denied,
    check_accepted_terms_stay, check_unresolved_deliveries, uc04,
)

DB = Path(__file__).resolve().parents[3] / "database"
PROPOSAL = DB / "proposals/ux-v5/pricing/quote-lifecycle.sql"
MIGRATIONS = sorted((DB / "migrations").glob("000[1-4]_*.sql"))
# UUID references from the synthetic seed. Both tenants intentionally share resource IDs.
OPPORTUNITY = "d138dace-2034-5309-87be-8283fb1684e8"
CUSTOMER = "37c81365-3290-5667-8091-8e32df231885"
CONTRACT = "cbec69c7-a0a2-5523-8e6f-7f5b5bf9d471"
OTHER = uuid4()
CREATE_PG = replace(CREATE, payload={"opportunity_id": OPPORTUNITY, "terms_ref": "terms-1"})


class SyntheticChain:
    """Only the missing platform lock/tip port is synthetic. No audit read grant."""
    tip = None

    def __init__(self):
        # Keep the actual connections alive so garbage collection cannot hide a leak.
        self.connections = []

    def lock_prior_hash(self, db, tenant_id):
        self.connections.append(db)
        assert db.execute("SELECT core.current_tenant_id(),current_user").fetchone() == (tenant_id, "longhao_m02")
        assert not db.execute("SELECT has_table_privilege('core.audit_event','SELECT')").fetchone()[0]
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 2))", (str(tenant_id),))
        return self.tip


def authority(tenant=TENANT):
    sources = Sources()
    sources.binding = replace(sources.binding, tenant_id=str(tenant), customer_id=CUSTOMER,
                              opportunity_id=OPPORTUNITY, preceding_contract_id=CONTRACT)
    sources.policy = replace(sources.policy, tenant_id=str(tenant))
    return sources


def commands(pg, sources):
    return QuoteCommands(PostgresQuoteRepository(pg.dsn, audit_chain=pg.chain), sources, clock=lambda: sources.now,
                         application_progress=uc04(sources))


def test_missing_chain_or_database_fails_closed(monkeypatch):
    with pytest.raises(ValueError):
        PostgresQuoteRepository("dbname=synthetic", audit_chain=None)

    def disconnected(*args, **kwargs):
        raise psycopg.OperationalError("synthetic connection failure")

    monkeypatch.setattr(psycopg, "connect", disconnected)
    service = commands(SimpleNamespace(dsn="dbname=synthetic", chain=SyntheticChain()), authority())
    denied(503, service.execute, CREATE_PG, SALES)
    denied(503, service.get, SALES, QUOTE)
    denied(503, service.preview, OPS, QUOTE)
    denied(503, service.accepted_for_application, OPS, QUOTE, expected_version=1)


def _seed(db, tenant, label):
    seed = (DB / "seeds/001_synthetic.sql").read_text()
    # Reuse the entire signed contract fixture, including its referenced originals.
    seed = seed.replace("a2d788c2-2287-5f87-a543-e0ad843ccea7", str(tenant))
    seed = seed.replace("b439fa49-31bd-5745-a6ae-1a867e5f1495", str(uuid4()))
    seed = seed.replace("4aab91c6-b5a8-54d9-abc2-12fa75dbcf5e", str(SALES.actor_id))
    db.execute(seed.replace("SYNTHETIC_LONGHAO", label).replace("SYNTHETIC_OTHER", label + "_EMPTY"))
    for actor in (CHECKER, OPS, ADAPTER):
        db.execute("""
            INSERT INTO core.actor (tenant_id,id,subject_ref,actor_type,display_label,role_codes)
            VALUES (%s,%s,%s,%s,'synthetic',%s::jsonb)
        """, (tenant, actor.actor_id, actor.subject, actor.actor_type, json.dumps(sorted(actor.roles))))


@pytest.fixture(scope="module")
def postgres():
    paths = [Path("/usr/lib/postgresql/16/bin")]
    bundled = find_spec("pgserver")
    if bundled and bundled.origin:
        paths.append(Path(bundled.origin).parent / "pginstall/bin")
    paths.extend(sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True))
    binaries = next((p for p in paths if (p / "initdb").exists() and
                     int(subprocess.check_output([p / "postgres", "--version"], text=True)
                         .split()[2].split(".")[0]) >= 16), None)
    if not binaries or os.geteuid() == 0:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("hosted pricing checks require PostgreSQL 16+ and an unprivileged runner")
        pytest.skip("PostgreSQL 16+ and an unprivileged runner required")
    return binaries


@contextmanager
def disposable(binaries):
    with TemporaryDirectory(prefix="quotes-") as root:
        data = Path(root) / "pgdata"
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        env["LC_ALL"] = "C"
        subprocess.run([binaries / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8",
                        "--no-locale"], check=True, env=env)
        yield data, env


def test_standalone_proposal_applies_without_a_server(postgres):
    # A separate database directory: this privileged check cannot prove RLS.
    with disposable(postgres) as (data, env):
        for path in [*MIGRATIONS, PROPOSAL, DB / "seeds/001_synthetic.sql"]:
            script = "\n".join(line for line in path.read_text().splitlines() if line.strip()) + "\n\n"
            result = subprocess.run(
                [postgres / "postgres", "--single", "-j", "-D", data, "-c", "shared_memory_type=mmap",
                 "-c", "dynamic_shared_memory_type=mmap", "postgres"],
                input=script, text=True, capture_output=True, env=env, check=True,
            )
            assert not re.search(r"\b(ERROR|FATAL|PANIC):", result.stderr), (path, result.stderr)


@pytest.fixture(scope="module")
def cluster(postgres):
    # Run only on an authorized hosted runner, never against a configured DSN.
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("requires hosted disposable PostgreSQL 16+ with two connections")
    with disposable(postgres) as (data, env):
        root = str(data.parent)
        ctl = [postgres / "pg_ctl", "-D", data, "-w"]
        subprocess.run([*ctl, "-l", data / "log", "-o", f"-h '' -k {shlex.quote(root)}", "start"],
                       check=True, env=env)
        try:
            admin = make_conninfo(host=root, user="postgres", dbname="postgres", port=5432)
            with psycopg.connect(admin, autocommit=True) as db:
                db.execute("CREATE DATABASE pricing_fixture")
            with psycopg.connect(admin, dbname="pricing_fixture", autocommit=True) as db:
                assert db.info.server_version >= 160000
                for path in [*MIGRATIONS, PROPOSAL]:
                    db.execute(path.read_text())
                db.execute("CREATE ROLE pricing_user LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m02")
                _seed(db, TENANT, "QUOTES_A")
                _seed(db, OTHER, "QUOTES_B")
            yield admin
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], check=True, env=env)


@pytest.fixture
def pg(cluster):
    # Clone a pristine migrated database. Only the fixture owner observes rows and injects faults.
    name = "q_" + uuid4().hex
    with psycopg.connect(cluster, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE pricing_fixture").format(sql.Identifier(name)))
        try:
            with psycopg.connect(cluster, dbname=name, autocommit=True) as db:
                yield SimpleNamespace(db=db, dsn=make_conninfo(cluster, dbname=name, user="pricing_user"),
                                      chain=SyntheticChain())
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture
def sources():
    return authority()


@pytest.fixture
def service(pg, sources):
    return commands(pg, sources)


def draft(service, sources, quote_id=QUOTE):
    created = service.execute(replace(CREATE_PG, aggregate_id=quote_id, idempotency_key=str(uuid4())), SALES)
    sources.reviews["review"] = VerifiedReview(
        quote_digest=created.response["digest"], evidence_id="review", actor_id=str(CHECKER.actor_id),
        authority_ref="synthetic-band", action="approve", decided_at=START, reason="internal only",
    )
    return service.get(SALES, quote_id)


@pytest.fixture
def approved(service, sources):
    original = draft(service, sources)
    service.execute(REVIEW, CHECKER)
    sources.receipts["accept"] = VerifiedReceipt(
        tenant_id=str(TENANT), customer_id=CUSTOMER, quote_digest=original.snapshot.digest,
        approval_id="review", evidence_id="accept", outcome="accepted", occurred_at=START,
    )
    return service.get(SALES, QUOTE)


def counts(pg, tenant=TENANT):
    return pg.db.execute("""
        SELECT (SELECT count(*) FROM contract.quote WHERE tenant_id=%(t)s),
               (SELECT count(*) FROM contract.quote_history WHERE tenant_id=%(t)s),
               (SELECT count(*) FROM contract.quote_evidence_binding WHERE tenant_id=%(t)s),
               (SELECT count(*) FROM core.idempotency_record WHERE tenant_id=%(t)s),
               (SELECT count(*) FROM core.audit_event WHERE tenant_id=%(t)s AND resource_type='fixed_quote'),
               (SELECT count(*) FROM core.outbox WHERE tenant_id=%(t)s AND aggregate_type='fixed_quote')
    """, {"t": tenant}).fetchone()


def test_restart_history_replay_and_live_scope(pg, service, sources, approved):
    original = service.get(SALES, QUOTE, version=1)
    assert service.preview(OPS, QUOTE)["fixed_price"]["amount"] == "1200.00"
    result = service.execute(ACCEPT, ADAPTER)
    accepted = service.get(SALES, QUOTE)
    assert service.accepted_for_application(OPS, QUOTE, expected_version=3).consent == sources.receipts["accept"]
    check_accepted_terms_stay(service, sources)
    service.execute(REVISE, SALES)
    sources.receipts.clear()
    restarted = commands(pg, sources)
    assert [restarted.get(SALES, QUOTE, version=i) for i in (1, 2, 3)] == [original, approved, accepted]
    latest = restarted.get(SALES, QUOTE)
    assert (latest.version, latest.snapshot.number, latest.snapshot.terms.amount) == (4, 2, "1350.00")
    assert restarted.accepted_for_application(OPS, QUOTE, expected_version=4) is None
    assert restarted.execute(replace(ACCEPT, correlation_id=uuid4()), ADAPTER) == replace(result, replayed=True)
    sources.denied.add(ACCEPT.name)
    denied(404, restarted.execute, ACCEPT, ADAPTER)
    sources.binding = replace(sources.binding, customer_id=str(uuid4()))
    denied(404, restarted.get, SALES, QUOTE, version=1)
    denied(404, restarted.execute, REVIEW, CHECKER)
    assert counts(pg) == (1, 4, 2, 4, 4, 4)


def test_same_original_duplicate_and_contradiction(pg, service, sources, approved):
    receipt = sources.receipts["accept"]
    service.execute(ACCEPT, ADAPTER)
    duplicate = replace(ACCEPT, expected_version=3, idempotency_key=str(uuid4()))
    result = service.execute(duplicate, ADAPTER)
    assert result.version == 3 and not result.event_ids
    assert commands(pg, sources).execute(duplicate, ADAPTER) == replace(result, replayed=True)
    sources.receipts["accept"] = replace(receipt, outcome="rejected")
    conflict = service.execute(replace(duplicate, idempotency_key=str(uuid4())), ADAPTER)
    assert conflict.response["status"] == "conflict"
    assert service.get(SALES, QUOTE).receipts == (receipt, sources.receipts["accept"])
    assert service.accepted_for_application(OPS, QUOTE, expected_version=4) is None
    assert counts(pg) == (1, 4, 2, 5, 4, 4)


def test_noncanonical_reference_cannot_commit_an_unreadable_quote(pg, service, sources):
    sources.binding = replace(sources.binding, opportunity_id=OPPORTUNITY.upper())
    cmd = replace(CREATE_PG, payload={**CREATE_PG.payload, "opportunity_id": OPPORTUNITY.upper()})
    denied(422, service.execute, cmd, SALES)
    assert counts(pg) == (0, 0, 0, 0, 0, 0)
    sources.binding = replace(sources.binding, opportunity_id=OPPORTUNITY)
    assert service.execute(CREATE_PG, SALES).version == 1


def test_rls_tenant_keys_and_evidence(pg, service, sources):
    first = service.execute(CREATE_PG, SALES)
    other = authority(OTHER)
    second = commands(pg, other)
    sales_b = replace(SALES, tenant_id=OTHER)
    denied(404, second.get, sales_b, QUOTE, version=1)
    denied(404, second.preview, replace(OPS, tenant_id=OTHER), QUOTE)
    denied(404, service.execute, CREATE_PG, sales_b)
    result = second.execute(CREATE_PG, sales_b)
    assert not result.replayed and second.get(sales_b, QUOTE).snapshot.tenant_id == str(OTHER)
    assert result.response["digest"] != service.get(SALES, QUOTE).snapshot.digest
    for handler, auth, created, tenant in ((service, sources, first, TENANT), (second, other, result, OTHER)):
        auth.reviews["review"] = VerifiedReview(
            quote_digest=created.response["digest"], evidence_id="review", actor_id=str(CHECKER.actor_id),
            authority_ref="synthetic-band", action="approve", decided_at=START,
        )
        assert not handler.execute(REVIEW, replace(CHECKER, tenant_id=tenant)).replayed
    assert counts(pg) == counts(pg, OTHER) == (1, 2, 1, 2, 2, 2)
    with psycopg.connect(pg.dsn, autocommit=True) as db:
        assert db.execute("SELECT count(*) FROM contract.quote").fetchone() == (0,)
        db.execute("SELECT set_config('app.tenant_id',%s,false)", (str(OTHER),))
        for table in ("quote", "quote_history", "quote_evidence_binding"):
            assert db.execute("SELECT row_security_active(%s::regclass)", ("contract." + table,)).fetchone()[0]
            assert not db.execute(sql.SQL("SELECT 1 FROM contract.{} WHERE tenant_id=%s").format(
                sql.Identifier(table)), (TENANT,)).fetchone()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("SELECT event_hash FROM core.audit_event")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("UPDATE contract.quote SET customer_id=%s", (uuid4(),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("INSERT INTO contract.quote_evidence_binding VALUES (%s,'decide_quote','bad',%s)",
                       (TENANT, "a" * 64))
    denied(503, commands(SimpleNamespace(dsn=pg.db.info.dsn, chain=pg.chain), sources).get, SALES, QUOTE)


def test_immutable_rows_and_bound_result(pg, service, approved):
    for table in ("quote_history", "quote_evidence_binding"):
        for mutation in ("UPDATE contract.{} SET digest=digest", "DELETE FROM contract.{}"):
            with pytest.raises(psycopg.errors.CheckViolation, match="append-only evidence"):
                pg.db.execute(sql.SQL(mutation).format(sql.Identifier(table)))
    for cmd, actor in (
        (replace(REVIEW, payload={"evidence_id": "another"}), CHECKER),
        (replace(REVIEW, expected_version=2), CHECKER),
        (REVIEW, replace(CHECKER, actor_id=OPS.actor_id)),
        (replace(ACCEPT, idempotency_key=REVIEW.idempotency_key), ADAPTER),
        (replace(CREATE_PG, idempotency_key=REVIEW.idempotency_key, aggregate_id=uuid4()), SALES),
    ):
        denied(409, service.execute, cmd, actor)
    assert counts(pg) == (1, 2, 1, 2, 2, 2)


def race(pg, actor, pairs):
    # Both real connections must already have loaded their snapshots before
    # either tries to reserve a key. A serialization retry must not wait again.
    barrier = Barrier(2)

    def run(pair):
        cmd, sources = pair
        scope = sources.scope

        def synchronize(*args):
            sources.scope = scope
            barrier.wait(timeout=10)
            return scope(*args)

        sources.scope = synchronize
        try:
            return commands(pg, sources).execute(cmd, actor)
        except PlatformError as exc:
            if exc.status >= 500:
                pytest.fail(f"{exc.code} (SQLSTATE {getattr(exc.__context__, 'sqlstate', None)})")
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(run, pairs))


def test_same_key_concurrent_replay(pg):
    results = race(pg, SALES, [(CREATE_PG, authority()), (CREATE_PG, authority())])
    first, replay = sorted(results, key=lambda r: r.replayed)
    assert not first.replayed and replay == replace(first, replayed=True)
    assert counts(pg) == (1, 1, 0, 1, 1, 1)


def test_same_key_different_quote_conflicts(pg):
    other = replace(CREATE_PG, aggregate_id=uuid4())
    results = race(pg, SALES, [(CREATE_PG, authority()), (other, authority())])
    assert results.count("IDEMPOTENCY_PAYLOAD_CONFLICT") == 1
    assert counts(pg) == (1, 1, 0, 1, 1, 1)


def test_same_key_across_operations_conflicts(pg, service, sources):
    # Only the pricing index covers this collision. Both commands are valid alone.
    original = draft(service, sources)
    revise = replace(REVISE, expected_version=1, idempotency_key=CREATE_PG.idempotency_key)
    create = replace(CREATE_PG, aggregate_id=uuid4())
    results = race(pg, SALES, [(revise, sources), (create, authority())])
    assert results.count("IDEMPOTENCY_PAYLOAD_CONFLICT") == 1
    loser = results.index("IDEMPOTENCY_PAYLOAD_CONFLICT")
    winner = (revise, create)[1 - loser]
    assert service.execute(winner, SALES) == replace(results[1 - loser], replayed=True)
    if loser == 0:
        assert service.get(SALES, QUOTE) == original
    else:
        denied(404, service.get, SALES, create.aggregate_id)
    assert counts(pg) == (2 if loser == 0 else 1, 2, 0, 2, 2, 2)


@pytest.fixture
def connections(pg, monkeypatch):
    # Retain even connections that never get as far as the audit chain.
    opened = []
    connect = psycopg.connect

    def track(*args, **kwargs):
        db = connect(*args, **kwargs)
        opened.append(db)
        return db

    monkeypatch.setattr(psycopg, "connect", track)
    yield opened
    assert all(db.closed for db in opened)


def suppress_reservation(pg):
    # Fault injection only. Exercise INSERT 0 + invisible receipt independently
    # of whether the server normally raises 40001 during conflict detection.
    pg.db.execute("""
        CREATE FUNCTION public.skip_reservation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RETURN NULL; END $$;
        CREATE TRIGGER skip_reservation BEFORE INSERT ON core.idempotency_record
        FOR EACH ROW WHEN (current_setting('pricing.skip_reservation', true) = 'on')
        EXECUTE FUNCTION public.skip_reservation();
    """)


@pytest.mark.parametrize("case", ["replay", "payload", "operation", "revoked"])
@pytest.mark.parametrize("inject", [False, True], ids=["concurrent", "zero_rows"])
def test_same_key_committed_after_load(pg, service, sources, connections, monkeypatch, case, inject):
    contender = CREATE_PG
    if case == "payload":
        contender = replace(CREATE_PG, payload={**CREATE_PG.payload, "terms_ref": "terms-2"})
    elif case == "operation":
        other = uuid4()
        draft(service, sources, other)
        contender = replace(REVISE, aggregate_id=other, expected_version=1, idempotency_key=CREATE_PG.idempotency_key)

    pg.db.execute("""
        INSERT INTO core.idempotency_record
            (tenant_id,actor_id,operation,idempotency_key,request_sha256,expires_at)
        SELECT %s,%s,'create_quote','filler-' || i,repeat('0',64),'infinity'
        FROM generate_series(1,4096) AS i
    """, (TENANT, SALES.actor_id))
    pg.db.execute("ANALYZE core.idempotency_record")
    if inject:
        suppress_reservation(pg)

    # Explain the actual completion UPDATE with A's parameters, role and RLS.
    execute = psycopg.Connection.execute
    plan = []

    def observe(db, query, params=None, **kwargs):
        if isinstance(query, str) and query.lstrip().startswith("UPDATE core.idempotency_record"):
            plan.extend(execute(db, "EXPLAIN (COSTS OFF) " + query, params).fetchall())
        return execute(db, query, params, **kwargs)

    monkeypatch.setattr(psycopg.Connection, "execute", observe)
    scope = sources.scope
    attempts = []
    winner = None

    def interleave(*args):
        nonlocal winner
        assert all(db.closed for db in connections[:-1])
        attempts.append(args)
        binding = scope(*args)
        if len(attempts) == 1:
            # B has loaded its snapshot. Run A to commit on a separate connection
            # before returning control to B, with no timing or thread assumptions.
            waiting = connections[-1]
            if inject:
                waiting.execute("SET LOCAL pricing.skip_reservation = 'on'")
            winner = commands(pg, authority()).execute(CREATE_PG, SALES)
            assert not waiting.closed and connections[-1].closed
            assert any("Index Scan" in line for line, in plan), plan
            if case == "revoked":
                sources.denied.add(contender.name)
        return binding

    sources.scope = interleave
    if case == "replay":
        replay = service.execute(contender, SALES)
        assert replay == replace(winner, replayed=True)
    else:
        with pytest.raises(PlatformError) as error:
            service.execute(contender, SALES)
        expected = (404, "QUOTE_NOT_FOUND") if case == "revoked" else (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
        assert (error.value.status, error.value.code) == expected
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert not winner.replayed and len(winner.event_ids) == 1
    written = 2 if case == "operation" else 1
    assert counts(pg) == (written, written, 0, 4096 + written, written, written)


def test_missing_reservation_retry_is_bounded(pg, service, sources, connections):
    suppress_reservation(pg)
    scope = sources.scope

    def skip(*args):
        assert all(db.closed for db in connections[:-1])
        connections[-1].execute("SET LOCAL pricing.skip_reservation = 'on'")
        return scope(*args)

    sources.scope = skip
    with pytest.raises(PlatformError) as error:
        service.execute(CREATE_PG, SALES)
    assert (error.value.status, error.value.code) == (503, "QUOTE_PERSISTENCE_UNAVAILABLE")
    assert len(connections) == 3
    assert counts(pg) == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize("damage", ["incomplete", "wrong_aggregate"])
def test_visible_invalid_receipt_fails_without_retry(pg, service, connections, damage):
    service.execute(CREATE_PG, SALES)
    if damage == "incomplete":
        pg.db.execute("UPDATE core.idempotency_record SET completed_at=NULL WHERE tenant_id=%s", (TENANT,))
    else:
        pg.db.execute("""
            UPDATE core.idempotency_record SET redacted_response=jsonb_set(redacted_response,
                '{aggregate_id}',to_jsonb(%s::uuid)) WHERE tenant_id=%s
        """, (uuid4(), TENANT))
    denied(503, service.execute, CREATE_PG, SALES)
    assert len(connections) == 2
    assert counts(pg) == (1, 1, 0, 1, 1, 1)


def test_two_decisions_one_expected_version(pg, service, sources):
    original = draft(service, sources)
    other = authority()
    other.reviews["return"] = replace(sources.reviews["review"], evidence_id="return", action="return")
    rival = replace(REVIEW, idempotency_key=str(uuid4()), payload={"evidence_id": "return"})
    results = race(pg, CHECKER, [(REVIEW, sources), (rival, other)])
    assert results.count("STALE_AGGREGATE_VERSION") == 1
    assert service.get(SALES, QUOTE, version=1) == original
    winner = results[1 - results.index("STALE_AGGREGATE_VERSION")]
    assert service.get(SALES, QUOTE).review.action == (
        "return" if winner.response["status"] == "returned" else "approve")
    assert counts(pg) == (1, 2, 1, 2, 2, 2)


def test_first_binding_wins_across_quotes(pg, service, sources):
    other_id, other = uuid4(), authority()
    originals = [draft(service, sources), draft(service, other, other_id)]
    rival = replace(REVIEW, aggregate_id=other_id, idempotency_key=str(uuid4()))
    results = race(pg, CHECKER, [(REVIEW, sources), (rival, other)])
    assert results.count("QUOTE_EVIDENCE_REUSED") == 1
    loser = results.index("QUOTE_EVIDENCE_REUSED")
    assert service.get(SALES, (QUOTE, other_id)[loser]) == originals[loser]
    assert pg.db.execute("SELECT digest FROM contract.quote_evidence_binding").fetchall() == [
        (originals[1 - loser].snapshot.digest,)]
    assert counts(pg) == (2, 3, 1, 3, 3, 3)


def test_audit_and_outbox_are_minimal_and_match_result(pg, service, sources):
    draft(service, sources)
    # Feed the previous committed hash to the synthetic platform boundary.
    pg.chain.tip, = pg.db.execute("SELECT event_hash FROM core.audit_event WHERE resource_id=%s", (QUOTE,)).fetchone()
    cmd = replace(REVIEW, causation_id=uuid4())
    result = service.execute(cmd, CHECKER)
    row = pg.db.execute("""
        SELECT id,actor_id,action,resource_type,resource_id,correlation_id,outcome,classification,
               redacted_changes,occurred_at,prior_hash,event_hash
        FROM core.audit_event WHERE correlation_id=%s
    """, (cmd.correlation_id,)).fetchone()
    assert row[1:-1] == (CHECKER.actor_id, cmd.name, "fixed_quote", QUOTE, cmd.correlation_id,
                         "success", "personal", {"quote": "changed"}, START, pg.chain.tip)
    material = dict(tenant_id=str(TENANT), event_id=str(row[0]), actor_id=str(CHECKER.actor_id), action=cmd.name,
                    resource_type=cmd.aggregate_type, resource_id=str(QUOTE), correlation_id=str(cmd.correlation_id),
                    outcome="success", classification="personal", redacted_changes={"quote": "changed"},
                    occurred_at=START.isoformat(), prior_hash=pg.chain.tip)
    assert row[-1] == sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    event = pg.db.execute("""
        SELECT tenant_id,aggregate_id,aggregate_version,sequence_no,status,event_type,producer,schema_version,
               correlation_id,causation_id,payload,payload_sha256 FROM core.outbox WHERE event_id=%s
    """, result.event_ids).fetchone()
    assert set(result.response) == {"number", "digest", "status"}
    assert event[:-1] == (TENANT, QUOTE, 2, 2, "pending", "pricing.quote_changed", "M02", "1.0.0",
                          cmd.correlation_id, cmd.causation_id, result.response)
    assert event[-1] == sha256(json.dumps(result.response, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@pytest.mark.parametrize(("table", "operation", "defer"), [
    ("core.idempotency_record", "INSERT", False),
    ("contract.quote", "INSERT", False),
    ("contract.quote", "UPDATE", False),
    ("contract.quote_evidence_binding", "INSERT", False),
    ("contract.quote_history", "INSERT", False),
    ("core.audit_event", "INSERT", False),
    ("core.outbox", "INSERT", False),
    ("core.idempotency_record", "UPDATE", False),
    ("core.idempotency_record", "UPDATE", True),
])
def test_fault_rolls_back_every_step_and_commit(pg, service, sources, approved, table, operation, defer):
    pg.db.execute("""
        CREATE FUNCTION public.fail_write() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'pricing fault'; END $$;
    """)
    target = sql.Identifier(*table.split("."))
    pg.db.execute(sql.SQL("CREATE {} TRIGGER injected AFTER {} ON {} {} "
                          "FOR EACH ROW EXECUTE FUNCTION public.fail_write()").format(
        sql.SQL("CONSTRAINT" if defer else ""), sql.SQL(operation), target,
        sql.SQL("DEFERRABLE INITIALLY DEFERRED" if defer else "")))
    initial = (table, operation) == ("contract.quote", "INSERT")
    cmd, actor = (replace(CREATE_PG, aggregate_id=uuid4()), SALES) if initial else (ACCEPT, ADAPTER)
    with pytest.raises(PlatformError) as error:
        service.execute(cmd, actor)
    assert error.value.status == 503 and error.value.__context__.diag.message_primary == "pricing fault"
    assert all(db.closed for db in pg.chain.connections)
    assert counts(pg) == (1, 2, 1, 2, 2, 2)
    restarted = commands(pg, sources)
    assert restarted.get(SALES, QUOTE) == approved
    if initial:
        denied(404, restarted.get, SALES, cmd.aggregate_id)
    pg.db.execute(sql.SQL("DROP TRIGGER injected ON {}").format(target))
    result = restarted.execute(cmd, actor)
    assert not result.replayed and restarted.execute(cmd, actor) == replace(result, replayed=True)
    assert counts(pg) == (2 if initial else 1, 3, 1 if initial else 2, 3, 3, 3)


def test_serialization_retry_rechecks_permission_and_is_bounded(pg, service, sources):
    pg.db.execute("""
        CREATE FUNCTION public.abort_commit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'retry' USING ERRCODE = '40001'; END $$;
        CREATE CONSTRAINT TRIGGER retry AFTER UPDATE ON core.idempotency_record DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.abort_commit();
    """)
    attempts = []
    scope = sources.scope

    def track(*args):
        assert all(db.closed for db in pg.chain.connections)
        attempts.append(args)
        return scope(*args)

    sources.scope = track
    denied(503, service.execute, CREATE_PG, SALES)
    assert len(attempts) == len(pg.chain.connections) == 3
    assert all(db.closed for db in pg.chain.connections)

    def revoke(*args):
        binding = scope(*args)
        sources.denied.add("create_quote")
        return binding

    sources.scope = revoke
    denied(404, service.execute, CREATE_PG, SALES)
    assert len(pg.chain.connections) == 4 and pg.chain.connections[-1].closed
    assert counts(pg) == (0, 0, 0, 0, 0, 0)


def test_committed_sends_are_found_again_until_confirmed_or_replaced(pg, sources, approved):
    class Provider:
        sent, lost = [], True

        def send_once(self, key, customer, document):
            self.sent.append(key)
            if self.lost:
                raise TimeoutError()
            return "sent"

        def lookup(self, key):
            return "unknown" if self.lost else "sent"

    def process():  # a new process keeps nothing from the last one
        return QuoteCommands(PostgresQuoteRepository(pg.dsn, audit_chain=pg.chain), sources, clock=lambda: sources.now,
                             application_progress=lambda snapshot: None, delivery=provider)

    provider, digest = Provider(), approved.snapshot.digest
    pending = PostgresQuoteRepository(pg.dsn, audit_chain=pg.chain).pending_sends
    assert pending(TENANT) == []
    process().execute(command("send_quote", 2, digest=digest), OPS)
    assert pending(TENANT) == [(QUOTE, 3, OPS.actor_id)] and pending(OTHER) == []
    process().deliver_pending(TENANT)  # handed over, but the reply is lost
    assert pending(TENANT) == [(QUOTE, 3, OPS.actor_id)]
    process().deliver_pending(TENANT)
    provider.lost = False
    process().deliver_pending(TENANT)
    assert pending(TENANT) == [] and provider.sent == [digest]

    provider.lost = True
    process().execute(REVISE, SALES)
    current = process().get(SALES, QUOTE)
    sources.reviews["second"] = replace(sources.reviews["review"], evidence_id="second",
                                        quote_digest=current.snapshot.digest)
    process().execute(command("decide_quote", 4, evidence_id="second"), CHECKER)
    process().execute(command("send_quote", 5, digest=current.snapshot.digest), OPS)
    assert pending(TENANT) == [(QUOTE, 6, OPS.actor_id)]
    process().execute(command("revise_quote", 6, terms_ref="terms-1"), SALES)
    process().deliver_pending(TENANT)
    assert pending(TENANT) == [] and provider.sent == [digest]


def test_a_document_handed_over_is_only_looked_up_until_its_result_is_known(pg, sources, approved):
    check_unresolved_deliveries(lambda: PostgresQuoteRepository(pg.dsn, audit_chain=pg.chain), sources, approved)


def test_a_refusal_binds_whoever_made_the_offer(pg, service, sources, approved):
    sources.receipts["refusal"] = replace(sources.receipts["accept"], evidence_id="refusal", outcome="rejected")
    service.execute(command("receive_quote_receipt", 2, evidence_id="refusal"), ADAPTER)
    with pytest.raises(PlatformError) as error:
        service.execute(REVISE, SALES)
    assert (error.value.code, error.value.detail) == ("QUOTE_PLAN_BLOCKED", "contact_restricted")
    sources.binding = replace(sources.binding, cleared_refusals=frozenset({"refusal"}))
    assert service.execute(REVISE, SALES).version == 4


def test_journal_is_atomic_with_core_audit_and_outbox(pg):
    repo = PostgresQuoteRepository(pg.dsn, audit_chain=pg.chain)
    key, correlation = str(uuid4()), uuid4()

    def save(tx):
        return tx.journal.append("assessment", key, 0, {"choice": "trial"}, START, correlation)

    def abort(tx):
        save(tx)
        raise RuntimeError("abort after outbox")

    with pytest.raises(RuntimeError):
        repo.write(SALES, QUOTE, abort)
    assert repo.write(SALES, QUOTE, save) == (1, False)
    assert repo.write(SALES, QUOTE, save) == (1, True)
    with repo.read(SALES, QUOTE) as tx:
        assert tx.journal.entries("assessment") == [{"choice": "trial"}]
    for table in ("audit_event", "outbox"):
        assert pg.db.execute(f"SELECT count(*) FROM core.{table} WHERE correlation_id=%s",
                             (correlation,)).fetchone() == (1,)


@pytest.mark.parametrize("mode", ["replay", "conflict", "append"])
def test_journal_race(pg, mode):
    repo = PostgresQuoteRepository(pg.dsn, audit_chain=pg.chain)
    barrier, key = Barrier(2), str(uuid4())

    def run(index):
        first = True
        def save(tx):
            nonlocal first
            if first:
                first = False
                tx.journal.entries("assessment")
                barrier.wait(timeout=10)
            return tx.journal.append("assessment", str(uuid4()) if mode == "append" else key,
                                     None if mode == "append" else 0,
                                     {"item": index if mode != "replay" else 0}, START, uuid4())
        try:
            return repo.write(SALES, QUOTE, save)
        except PlatformError as exc:
            return exc.status, exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(run, range(2)))
    assert results == [(1, False), {"replay": (1, True), "append": (2, False),
                                    "conflict": (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")}[mode]]


def test_journal_zero_rows_retries_visible_winner(pg):
    suppress_reservation(pg)
    pg.db.execute("""
        CREATE TRIGGER skip_journal BEFORE INSERT ON contract.pricing_journal
        FOR EACH ROW WHEN (current_setting('pricing.skip_reservation', true) = 'on')
        EXECUTE FUNCTION public.skip_reservation()
    """)
    repo = PostgresQuoteRepository(pg.dsn, audit_chain=pg.chain)
    key, correlation = str(uuid4()), uuid4()
    attempts = []

    def append(tx):
        return tx.journal.append("assessment", key, 0, {"choice": "trial"}, START, correlation)

    def race_winner(tx):
        attempts.append(tx.db)
        if len(attempts) == 1:
            assert not tx.journal.entries("assessment")
            tx.db.execute("SET LOCAL pricing.skip_reservation = 'on'")
            assert repo.write(SALES, QUOTE, append) == (1, False)
        return append(tx)

    assert repo.write(SALES, QUOTE, race_winner) == (1, True)
    assert len(attempts) == 2 and all(db.closed for db in attempts)
