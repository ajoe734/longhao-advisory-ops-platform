"""UC-13-A storage on a disposable PostgreSQL 16+. Real rules, schema, role and RLS.

Amounts, approvals, people and the audit chain tip are synthetic. Repository probes use handle() to load, replay, run one Plan
command and save. The HTTP probe goes through the production router. It never builds stored rows itself.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
import multiprocessing
import os
from pathlib import Path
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

from longhao_platform.types import Command, PlatformError
from modules.pricing.plan_repository import PostgresPlanRepository
from modules.pricing.plans import Plan, VerifiedDecision
from test_ux5_plan_versions import COSTS, HOUR, LIVE, NOW, TERMS, TICK, bases as kinds_of
from test_ux5_quote_commands import CHECKER, OPS, SALES, TENANT
from test_ux5_quote_persistence import (
    CREATE_PG, MIGRATIONS, OTHER, SyntheticChain, _seed, authority, commands as quote_commands,
)
from tests.modules.audit.verify_population_schema import binaries

PRICING = Path(__file__).resolve().parents[3] / "database/proposals/ux-v5/pricing"
QUOTES, PLANS = PRICING / "quote-lifecycle.sql", PRICING / "plan-versions.sql"
PLAN = uuid4()
MAKER = SALES
TABLES = ("service_plan", "service_plan_history", "service_plan_version", "service_plan_decision")
EVIDENCE = TABLES[1:]
UNAVAILABLE = (503, "PLAN_PERSISTENCE_UNAVAILABLE")


# ---- disposable server ---------------------------------------------------

@pytest.fixture(scope="module")
def cluster(request):
    """A private Unix socket and temporary data only, on an authorized hosted runner.

    There, a missing toolchain fails. It never skips.
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("requires hosted disposable PostgreSQL 16+ with two connections")
    pg = binaries()
    if not pg or os.geteuid() == 0:
        pytest.fail("NOT RUN: PostgreSQL 16+ executables and an unprivileged user are required")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="plans-") as root:
        ctl = [pg / "pg_ctl", "-D", Path(root) / "data", "-w"]

        def server(action, *args):
            subprocess.run([*ctl, action, *args], env=env, stdout=subprocess.DEVNULL, check=True)

        def start():
            server("start", "-l", Path(root) / "log", "-o", f"-h '' -k {shlex.quote(root)}")

        subprocess.run([pg / "initdb", "-D", Path(root) / "data", "-U", "postgres", "-A", "trust", "-E", "UTF8",
                        "--no-locale"], env=env, stdout=subprocess.DEVNULL, check=True)
        start()
        info = SimpleNamespace(admin=make_conninfo(host=root, user="postgres", dbname="postgres", port=5432),
                               start=start, stop=lambda: server("stop", "-m", "fast"), ran=0)
        try:
            with psycopg.connect(info.admin, autocommit=True) as db:
                version = db.execute("SHOW server_version").fetchone()[0]
                assert db.info.server_version >= 160000
                db.execute("CREATE DATABASE plan_fixture")
            with psycopg.connect(info.admin, dbname="plan_fixture", autocommit=True) as db:
                for path in [*MIGRATIONS, QUOTES, PLANS]:
                    db.execute(path.read_text())
                db.execute("CREATE ROLE plan_user LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m02")
                _seed(db, TENANT, "PLANS_A")
                _seed(db, OTHER, "PLANS_B")
            yield info
            with request.config.pluginmanager.getplugin("capturemanager").global_and_fixture_disabled():
                print(f"\n[plan persistence] PostgreSQL {version}: {info.ran} database cases ran")
        finally:
            server("stop", "-m", "fast")


@contextmanager
def clone(cluster, template="plan_fixture"):
    name = "p_" + uuid4().hex
    with psycopg.connect(cluster.admin, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(*map(sql.Identifier, (name, template))))
    try:
        yield make_conninfo(cluster.admin, dbname=name)
    finally:
        # A plain DROP also proves that the repository left no connection open.
        with psycopg.connect(cluster.admin, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture
def owner_dsn(cluster):
    cluster.ran += 1
    with clone(cluster) as dsn:
        yield dsn


@pytest.fixture
def pg(owner_dsn):
    """db belongs to the fixture owner, who only observes rows and injects faults."""
    with psycopg.connect(owner_dsn, autocommit=True) as db:
        yield SimpleNamespace(db=db, dsn=make_conninfo(owner_dsn, user="plan_user"), chain=SyntheticChain())


@pytest.fixture
def repo(pg):
    return PostgresPlanRepository(pg.dsn, audit_chain=pg.chain)


# ---- one plan command through the repository -----------------------------

def terms_of(**changes):
    return replace(TERMS, **changes)


def bases(terms, tenant=TENANT, plan_id=PLAN, only=None):
    """In the order a stored version keeps them."""
    return tuple(replace(b, tenant_id=str(tenant), plan_id=str(plan_id))
                 for b in sorted(kinds_of(terms, *(only or ())), key=lambda b: b.kind))


def command(name, version, plan_id=PLAN, **payload):
    return Command(f"{name}_service_plan", "service_plan", plan_id, version, str(uuid4()), payload)


def handle(repo, principal, cmd, step):
    def apply(tx):
        plan = tx.load()
        if receipt := tx.replay():
            return receipt
        after = step(plan)
        return tx.save(after, after.status(len(after.releases), now=after.updated_at, availability=None))

    return repo.write(principal, cmd, apply)


def drafting(terms=TERMS, principal=MAKER, plan_id=PLAN, evidence=None, at=NOW):
    return lambda _: Plan.draft(
        tenant_id=str(principal.tenant_id), plan_id=str(plan_id), terms=terms, maker_id=str(principal.actor_id),
        bases=bases(terms, principal.tenant_id, plan_id) if evidence is None else evidence, now=at)


def create(repo, terms=TERMS, principal=MAKER, plan_id=PLAN, evidence=None):
    return handle(repo, principal, command("create", 0, plan_id, offer=terms.offer_version),
                  drafting(terms, principal, plan_id, evidence))


def submitting(at=NOW, principal=MAKER):
    return lambda p: p.submit(expected_version=p.version, actor_id=str(principal.actor_id), now=at)


def deciding(action="approve", evidence="approval-1", at=NOW + HOUR, number=None, principal=CHECKER, **changes):
    def step(plan):
        release = plan.releases[-1 if number is None else number - 1]
        return plan.decide(VerifiedDecision(**{
            "version_digest": release.snapshot.digest, "evidence_id": evidence, "actor_id": str(principal.actor_id),
            "authority_ref": "synthetic-authority", "action": action, "decided_at": at,
            "reason": None if action == "approve" else "合成原因", **changes,
        }), expected_version=plan.version, now=at)
    return step


def revising(terms, at, principal=MAKER, plan_id=PLAN):
    return lambda p: p.revise(expected_version=p.version, terms=terms, maker_id=str(principal.actor_id), now=at,
                              bases=bases(terms, principal.tenant_id, plan_id))


def approve(repo, plan_id=PLAN, tenant=TENANT, evidence="approval-1"):
    handle(repo, replace(MAKER, tenant_id=tenant), command("submit", 1, plan_id), submitting())
    return handle(repo, replace(CHECKER, tenant_id=tenant), command("decide", 2, plan_id, evidence_id=evidence),
                  deciding(evidence=evidence))


def stored(repo, principal=MAKER, plan_id=PLAN, version=None):
    with repo.read(principal, plan_id) as tx:
        return tx.load(version)


def changes(repo, principal=MAKER, plan_id=PLAN):
    with repo.read(principal, plan_id) as tx:
        return tx.history()


def counts(db, tenant=TENANT):
    """Head, history, frozen versions, decisions, receipts, audit, outbox."""
    return db.execute("""
        SELECT (SELECT count(*) FROM contract.service_plan WHERE tenant_id=%(t)s),
               (SELECT count(*) FROM contract.service_plan_history WHERE tenant_id=%(t)s),
               (SELECT count(*) FROM contract.service_plan_version WHERE tenant_id=%(t)s),
               (SELECT count(*) FROM contract.service_plan_decision WHERE tenant_id=%(t)s),
               (SELECT count(*) FROM core.idempotency_record WHERE tenant_id=%(t)s
                  AND operation LIKE '%%_service_plan'),
               (SELECT count(*) FROM core.audit_event WHERE tenant_id=%(t)s AND resource_type='service_plan'),
               (SELECT count(*) FROM core.outbox WHERE tenant_id=%(t)s AND aggregate_type='service_plan')
    """, {"t": tenant}).fetchone()


def refused(status, code, call, *args, **kwargs):
    with pytest.raises(PlatformError) as error:
        call(*args, **kwargs)
    assert (error.value.status, error.value.code) == (status, code)
    return error.value


CHANGE = LIVE + timedelta(days=2)
TERMS_2 = terms_of(offer_version="offer-2", amount="1500.50", capacity_limit=5, effective_from=CHANGE)


def full_history(repo):
    """Incomplete draft, completed, approved, suspended, resumed, then an approved second version."""
    bare = terms_of(costs=COSTS[:1], capacity_limit=None)
    create(repo, bare, evidence=bases(bare, only=("fee", "contract")))
    handle(repo, OPS, command("edit", 1), lambda p: p.edit(
        expected_version=1, terms=TERMS, bases=bases(TERMS), maker_id=str(OPS.actor_id), now=NOW))
    handle(repo, MAKER, command("submit", 2), submitting())
    handle(repo, CHECKER, command("decide", 3), deciding())
    handle(repo, CHECKER, command("suspend", 4), deciding("suspend", "stop-1", LIVE))
    handle(repo, CHECKER, command("resume", 5), deciding("resume", "resume-1", LIVE + HOUR, suspension_id="stop-1"))
    handle(repo, MAKER, command("revise", 6), revising(TERMS_2, LIVE + 2 * HOUR))
    handle(repo, MAKER, command("submit", 7), submitting(LIVE + 2 * HOUR))
    handle(repo, CHECKER, command("decide", 8), deciding(evidence="approval-2", at=LIVE + 3 * HOUR))
    return [stored(repo, version=v) for v in range(1, 10)]


HISTORY = [("create", 1, MAKER, None), ("edit", 1, OPS, None), ("submit", 1, MAKER, None),
           ("decide", 1, CHECKER, "approval-1"), ("suspend", 1, CHECKER, "stop-1"),
           ("resume", 1, CHECKER, "resume-1"), ("revise", 2, MAKER, None), ("submit", 2, MAKER, None),
           ("decide", 2, CHECKER, "approval-2")]


def _read_in_child(dsn, *key):  # Ids are random per process, so the parent passes its own.
    repo = PostgresPlanRepository(dsn, audit_chain=SyntheticChain())
    return os.getpid(), [stored(repo, *key, v) for v in range(1, 10)], stored(repo, *key), changes(repo, *key)


# ---- reading back --------------------------------------------------------

def test_a_new_process_reads_every_version_basis_and_decision(pg, repo):
    written = full_history(repo)
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        pid, versions, latest, history = pool.submit(_read_in_child, pg.dsn, MAKER, PLAN).result(timeout=120)
    assert pid != os.getpid()
    assert versions == written and latest == written[-1] and latest.version == 9
    assert [(c.aggregate_version, c.operation, c.number, c.actor_id, c.evidence_id) for c in history] == [
        (i, f"{name}_service_plan", number, who.actor_id, evidence)
        for i, (name, number, who, evidence) in enumerate(HISTORY, 1)]
    assert [c.occurred_at for c in history] == [p.updated_at for p in versions]
    # The draft keeps its gaps. The approved versions keep their own costs, capacity and approvals.
    assert versions[0].release(1).snapshot.terms.capacity_limit is None
    first, second = (latest.release(n).snapshot for n in (1, 2))
    assert first.terms == TERMS and set(first.terms.costs) == set(COSTS) and first.bases == bases(TERMS)
    assert (second.terms.amount, second.terms.capacity_limit) == ("1500.50", 5) and second.bases == bases(TERMS_2)
    capacity = next(b for b in second.bases if b.kind == "capacity")
    assert capacity.content_digest == TERMS_2.basis_digest("capacity") and capacity.authority_ref
    assert first.makers == tuple(sorted((str(MAKER.actor_id), str(OPS.actor_id))))
    # Rules give the same answers on the restored plan.
    assert latest.current(CHANGE - TICK).snapshot == first and latest.current(CHANGE).snapshot == second
    assert latest.contracted(first.digest).review.evidence_id == "approval-1"
    assert stored(repo, version=10) is None and stored(repo, plan_id=uuid4()) is None


def test_the_effective_version_traces_to_its_approval(pg, repo):
    latest = full_history(repo)[-1]
    row = pg.db.execute("""
        SELECT v.number, v.digest, d.evidence_id, h.actor_id, h.occurred_at,
               h.state #>> '{releases,-1,review,authority_ref}', a.actor_id
        FROM contract.service_plan_version v
        JOIN contract.service_plan_decision d ON (d.tenant_id,d.plan_id,d.version_digest,d.action)
           = (v.tenant_id,v.plan_id,v.digest,'approve')
        JOIN contract.service_plan_history h ON (h.tenant_id,h.plan_id,h.aggregate_version)
           = (d.tenant_id,d.plan_id,d.aggregate_version)
        JOIN core.audit_event a ON (a.tenant_id,a.resource_id,a.action,a.occurred_at)
           = (h.tenant_id,h.plan_id,h.operation,h.occurred_at)
        WHERE (v.service_code,v.offer_version)=(%s,%s)
    """, (TERMS.service_code, "offer-2")).fetchall()
    effective = latest.current(CHANGE)
    assert row == [(2, effective.snapshot.digest, "approval-2", CHECKER.actor_id, effective.review.decided_at,
                    "synthetic-authority", CHECKER.actor_id)]


def test_audit_and_outbox_match_the_result_and_hold_no_terms(pg, repo):
    create(repo)
    pg.chain.tip, = pg.db.execute("SELECT event_hash FROM core.audit_event WHERE resource_id=%s", (PLAN,)).fetchone()
    cmd = replace(command("submit", 1), causation_id=uuid4())
    result = handle(repo, MAKER, cmd, submitting())
    audit = pg.db.execute("""
        SELECT actor_id,action,resource_type,outcome,classification,redacted_changes,occurred_at,prior_hash
        FROM core.audit_event WHERE correlation_id=%s""", (cmd.correlation_id,)).fetchall()
    assert audit == [(MAKER.actor_id, cmd.name, "service_plan", "success", "internal",
                      {"service_plan": "changed"}, NOW, pg.chain.tip)]
    event = pg.db.execute("""
        SELECT event_id,event_type,producer,aggregate_id,aggregate_version,sequence_no,status,classification,
               causation_id,payload FROM core.outbox WHERE correlation_id=%s""", (cmd.correlation_id,)).fetchall()
    assert event == [(*result.event_ids, "pricing.service_plan_changed", "M02", PLAN, 2, 2, "pending", "internal",
                      cmd.causation_id, result.response)]
    assert result.response == {"number": 1, "digest": stored(repo).release(1).snapshot.digest,
                               "status": "pending_approval"}


# ---- immutability --------------------------------------------------------

def test_stored_history_cannot_be_changed_or_deleted(pg, repo):
    before = full_history(repo)
    for table in EVIDENCE:
        name = sql.Identifier(table)
        for mutation in ("UPDATE contract.{} SET aggregate_version=aggregate_version", "DELETE FROM contract.{}"):
            with pytest.raises(psycopg.errors.CheckViolation, match="append-only evidence"):
                pg.db.execute(sql.SQL(mutation).format(name))
            with psycopg.connect(pg.dsn) as db, pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute(sql.SQL(mutation).format(name))
    with psycopg.connect(pg.dsn) as db, pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.execute("UPDATE contract.service_plan SET version=1")
    assert [stored(repo, version=v) for v in range(1, 10)] == before


def rewritten(plan):
    """An approved first version with another price, resealed so that Plan itself accepts it."""
    release = plan.releases[0]
    terms = replace(release.snapshot.terms, amount="1.00")
    snapshot = replace(release.snapshot, terms=terms, bases=bases(terms))
    release = replace(release, snapshot=snapshot, review=replace(release.review, version_digest=snapshot.digest))
    return replace(plan, releases=(release, *plan.releases[1:]), controls=())


@pytest.mark.parametrize("case", ["rewritten", "dropped_control", "early_suspension", "two_steps",
                                  "foreign_maker", "wrong_name", "wrong_action", "unchanged", "other_plan"])
def test_only_one_named_command_can_follow_the_stored_state(pg, repo, case):
    create(repo)
    approve(repo)
    handle(repo, CHECKER, command("suspend", 3), deciding("suspend", "stop-1", LIVE))
    before, rows = stored(repo), counts(pg.db)
    late, revise = LIVE + HOUR, revising(terms_of(offer_version="offer-2", effective_from=CHANGE), LIVE + HOUR)
    name, step = {
        "rewritten": ("revise", lambda p: revise(rewritten(p))),
        "dropped_control": ("revise", lambda p: revise(replace(p, controls=()))),
        # Plan.decide refuses it as signed before the latest write. Plan alone cannot tell.
        "early_suspension": ("suspend", lambda p: replace(p, version=p.version + 1, updated_at=late, controls=(
            *p.controls, replace(p.controls[0], evidence_id="stop-2", decided_at=LIVE - TICK)))),
        "two_steps": ("submit", lambda p: replace(submitting(late)(revise(p)), version=p.version + 2)),
        "foreign_maker": ("revise", revising(TERMS_2, late, principal=OPS)),
        "wrong_name": ("edit", revise),
        "wrong_action": ("resume", deciding("suspend", "stop-2", late)),
        "unchanged": ("revise", lambda p: p),
        "other_plan": ("create", drafting(plan_id=uuid4())),
    }[case]
    refused(409, "PLAN_HISTORY_CONFLICT", handle, repo, MAKER, command(name, before.version), step)
    assert stored(repo) == before and counts(pg.db) == rows


@pytest.mark.parametrize("damage", ["decision", "version", "digest", "document"])
def test_a_state_that_disagrees_with_its_evidence_rows_is_not_returned(pg, repo, damage):
    create(repo)
    approve(repo)
    pg.db.execute("SET session_replication_role = replica")  # The fixture owner bypasses the guards.
    pg.db.execute({
        "decision": "DELETE FROM contract.service_plan_decision",
        "version": "UPDATE contract.service_plan_version SET digest=repeat('0',64)",
        "digest": "UPDATE contract.service_plan_history SET digest=repeat('0',64)",
        "document": "UPDATE contract.service_plan_history SET state=state #- '{releases,0,snapshot,terms}'",
    }[damage])
    refused(*UNAVAILABLE, stored, repo)


# ---- idempotency ---------------------------------------------------------

def test_same_key_returns_the_original_receipt_and_writes_once(pg, repo):
    cmd = command("create", 0, offer="offer-1")
    first = handle(repo, MAKER, cmd, drafting())
    assert not first.replayed and len(first.event_ids) == 1 and first.version == 1
    approve(repo)  # The plan has moved on. The receipt has not.
    rows = counts(pg.db)

    def never(_):
        pytest.fail("a replay must not run the command again")

    again = handle(PostgresPlanRepository(pg.dsn, audit_chain=pg.chain), MAKER,
                   replace(cmd, correlation_id=uuid4()), never)
    assert again == replace(first, replayed=True) and counts(pg.db) == rows == (1, 3, 1, 1, 3, 3, 3)
    for other, who in (
        (replace(cmd, payload={"offer": "offer-9"}), MAKER), (replace(cmd, expected_version=1), MAKER),
        (replace(cmd, name="edit_service_plan"), MAKER), (replace(cmd, aggregate_id=uuid4()), MAKER), (cmd, OPS),
    ):
        refused(409, "IDEMPOTENCY_PAYLOAD_CONFLICT", handle, repo, who, other, never)
    assert counts(pg.db) == rows


def test_a_resent_decision_under_a_new_key_adds_no_second_change(pg, repo):
    create(repo)
    approve(repo)
    before = stored(repo)
    result = handle(repo, CHECKER, command("decide", 3), lambda p: p.decide(
        p.releases[0].review, expected_version=3, now=NOW + 2 * HOUR))
    assert (result.version, result.event_ids) == (3, ()) and stored(repo) == before
    assert counts(pg.db) == (1, 3, 1, 1, 4, 3, 3)


def test_a_quote_and_a_plan_may_share_a_key(pg, repo):
    quote = quote_commands(pg, authority()).execute(CREATE_PG, SALES)
    plan = handle(repo, SALES, replace(command("create", 0), idempotency_key=CREATE_PG.idempotency_key), drafting())
    assert (quote.version, plan.version) == (1, 1) and not plan.replayed


def test_a_command_that_never_reserved_its_key_is_not_committed(pg, repo):
    refused(*UNAVAILABLE, repo.write, MAKER, command("create", 0), lambda tx: tx.save(drafting()(None), "draft"))
    for bad in ({"name": "create_quote"}, {"aggregate_type": "fixed_quote"}):
        refused(404, "COMMAND_NOT_REGISTERED", handle, repo, MAKER, replace(command("create", 0), **bad), drafting())
    assert counts(pg.db) == (0,) * 7


# ---- uniqueness across plans ---------------------------------------------

def test_an_offer_version_and_a_decision_original_belong_to_one_plan(pg, repo):
    other = uuid4()
    create(repo)
    approve(repo)
    create(repo, plan_id=other)  # A draft holds no claim yet.
    refused(409, "PLAN_OFFER_VERSION_TAKEN", handle, repo, MAKER, command("submit", 1, other), submitting())
    terms = terms_of(offer_version="offer-b")
    handle(repo, MAKER, command("edit", 1, other), lambda p: p.edit(
        expected_version=1, terms=terms, bases=bases(terms, plan_id=other), maker_id=str(MAKER.actor_id), now=NOW))
    handle(repo, MAKER, command("submit", 2, other), submitting())
    rows = counts(pg.db)
    refused(409, "PLAN_EVIDENCE_REUSED", handle, repo, CHECKER, command("decide", 3, other), deciding())
    assert counts(pg.db) == rows and stored(repo, plan_id=other).releases[-1].review is None
    handle(repo, CHECKER, command("decide", 3, other), deciding(evidence="approval-b"))


# ---- concurrency ---------------------------------------------------------

def race(repo, *contenders):
    """Both connections hold their snapshot before either reserves a key."""
    barrier = Barrier(len(contenders))

    def run(contender):
        principal, cmd, step = contender
        waited = []

        def apply(tx):
            plan = tx.load()
            if not waited:  # A serialization retry must not wait again.
                waited.append(barrier.wait(timeout=20))
            if receipt := tx.replay():
                return receipt
            after = step(plan)
            return tx.save(after, after.status(len(after.releases), now=after.updated_at, availability=None))

        try:
            return repo.write(principal, cmd, apply)
        except PlatformError as exc:
            if exc.status >= 500:
                pytest.fail(f"{exc.code} (SQLSTATE {getattr(exc.__context__, 'sqlstate', None)})")
            return exc.code

    with ThreadPoolExecutor(len(contenders)) as pool:
        return list(pool.map(run, contenders))


@pytest.mark.parametrize("case", ["approve_or_return", "suspend_or_revise", "submit_or_edit", "create_twice"])
def test_two_connections_on_one_version_have_one_winner(pg, repo, case):
    if case != "create_twice":
        create(repo)
    if case == "approve_or_return":
        handle(repo, MAKER, command("submit", 1), submitting())
        pair = [(CHECKER, command("decide", 2), deciding()),
                (CHECKER, command("decide", 2), deciding("return", "return-1"))]
    elif case == "suspend_or_revise":
        approve(repo)
        pair = [(CHECKER, command("suspend", 3), deciding("suspend", "stop-1", LIVE)),
                (MAKER, command("revise", 3), revising(TERMS_2, LIVE))]
    elif case == "submit_or_edit":
        pair = [(MAKER, command("submit", 1), submitting()),
                (MAKER, command("edit", 1), lambda p: p.edit(
                    expected_version=1, terms=terms_of(name="另一名稱"), bases=bases(TERMS),
                    maker_id=str(MAKER.actor_id), now=NOW))]
    else:
        pair = [(MAKER, command("create", 0), drafting()), (OPS, command("create", 0), drafting(principal=OPS))]
    before = counts(pg.db)
    results = race(repo, *pair)
    assert results.count("STALE_AGGREGATE_VERSION") == 1
    lost = results.index("STALE_AGGREGATE_VERSION")
    (_, cmd, _), won = pair[1 - lost], results[1 - lost]
    after = counts(pg.db)
    # One head, one history row, one receipt, one audit and one event. Nothing of the loser remains.
    assert (after[1], *after[4:]) == tuple(n + 1 for n in (before[1], *before[4:])) and after[0] == 1
    assert after[2] - before[2] == (cmd.name == "submit_service_plan")
    assert after[3] - before[3] == (cmd.name in ("decide_service_plan", "suspend_service_plan"))
    assert stored(repo).version == won.version == cmd.expected_version + 1
    assert changes(repo)[-1].operation == cmd.name
    for table, column in (("audit_event", "correlation_id"), ("outbox", "correlation_id")):
        assert not pg.db.execute(sql.SQL("SELECT 1 FROM core.{} WHERE {}=%s").format(
            sql.Identifier(table), sql.Identifier(column)), (pair[lost][1].correlation_id,)).fetchone()


def test_same_key_at_the_same_time_writes_once(pg, repo):
    cmd = command("create", 0)
    first, again = sorted(race(repo, (MAKER, cmd, drafting()), (MAKER, cmd, drafting())), key=lambda r: r.replayed)
    assert not first.replayed and again == replace(first, replayed=True)
    assert counts(pg.db) == (1, 1, 0, 0, 1, 1, 1)


def test_two_plans_at_the_same_time_both_succeed_unless_they_claim_one_offer(pg, repo):
    other = uuid4()
    results = race(repo, (MAKER, command("create", 0), drafting()),
                   (MAKER, command("create", 0, other), drafting(plan_id=other)))
    assert [r.version for r in results] == [1, 1]
    results = race(repo, (MAKER, command("submit", 1), submitting()),
                   (MAKER, command("submit", 1, other), submitting()))
    assert results.count("PLAN_OFFER_VERSION_TAKEN") == 1
    assert counts(pg.db) == (2, 3, 1, 0, 3, 3, 3)


# ---- rollback ------------------------------------------------------------

@pytest.mark.parametrize(("table", "operation", "name", "defer"), [
    ("core.idempotency_record", "INSERT", "decide", False),
    ("contract.service_plan", "INSERT", "create", False),
    ("contract.service_plan", "UPDATE", "decide", False),
    ("contract.service_plan_history", "INSERT", "decide", False),
    ("contract.service_plan_version", "INSERT", "submit", False),
    ("contract.service_plan_decision", "INSERT", "decide", False),
    ("core.audit_event", "INSERT", "decide", False),
    ("core.outbox", "INSERT", "decide", False),
    ("core.idempotency_record", "UPDATE", "decide", False),
    ("core.idempotency_record", "UPDATE", "decide", True),
])
def test_a_failure_at_any_step_or_at_commit_leaves_nothing(pg, repo, table, operation, name, defer):
    if name != "create":
        create(repo)
    if name == "decide":
        handle(repo, MAKER, command("submit", 1), submitting())
    before, rows = stored(repo), counts(pg.db)
    principal, cmd, step = {
        "create": (MAKER, command("create", 0), drafting()), "submit": (MAKER, command("submit", 1), submitting()),
        "decide": (CHECKER, command("decide", 2), deciding()),
    }[name]
    target = sql.Identifier(*table.split("."))
    pg.db.execute("""CREATE FUNCTION public.fail_write() RETURNS trigger LANGUAGE plpgsql AS
                     $$ BEGIN RAISE EXCEPTION 'plan fault'; END $$""")
    pg.db.execute(sql.SQL("CREATE {} TRIGGER injected AFTER {} ON {} {} FOR EACH ROW "
                          "EXECUTE FUNCTION public.fail_write()").format(
        sql.SQL("CONSTRAINT" if defer else ""), sql.SQL(operation), target,
        sql.SQL("DEFERRABLE INITIALLY DEFERRED" if defer else "")))
    error = refused(*UNAVAILABLE, handle, repo, principal, cmd, step)
    assert error.retryable and error.__context__.diag.message_primary == "plan fault"
    assert all(db.closed for db in pg.chain.connections)
    assert stored(repo) == before and counts(pg.db) == rows
    pg.db.execute(sql.SQL("DROP TRIGGER injected ON {}").format(target))
    result = handle(repo, principal, cmd, step)
    assert not result.replayed and handle(repo, principal, cmd, step) == replace(result, replayed=True)


def test_serialization_retry_is_bounded_and_runs_the_whole_decision_again(pg, repo):
    pg.db.execute("""
        CREATE FUNCTION public.abort_commit() RETURNS trigger LANGUAGE plpgsql AS
        $$ BEGIN RAISE EXCEPTION 'retry' USING ERRCODE='40001'; END $$;
        CREATE CONSTRAINT TRIGGER retry AFTER UPDATE ON core.idempotency_record DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.abort_commit();
    """)
    runs = []

    def step(plan):
        assert all(db.closed for db in pg.chain.connections)
        runs.append(plan)
        return drafting()(plan)

    refused(*UNAVAILABLE, handle, repo, MAKER, command("create", 0), step)
    assert runs == [None] * 3 and counts(pg.db) == (0,) * 7


@pytest.mark.parametrize("text", ["a\0b", "a\ud800b"], ids=["nul", "surrogate"])
def test_text_without_a_stored_form_is_refused_not_reported_as_an_outage(pg, repo, text):
    terms = terms_of(service_scope=text)  # plans.py accepts it.
    refused(422, "PLAN_CONTENT_NOT_STORABLE", create, repo, terms)
    assert counts(pg.db) == (0,) * 7


# ---- tenants and privileges ----------------------------------------------

def test_tenants_cannot_read_or_write_each_other(pg, repo):
    full_history(repo)
    maker_b = replace(MAKER, tenant_id=OTHER)
    assert stored(repo, maker_b) is None and stored(repo, maker_b, version=1) is None and changes(repo, maker_b) == ()
    rows = counts(pg.db)
    foreign = stored(repo)
    # The stored plan does not exist for them, and its content cannot be saved as theirs.
    refused(412, "STALE_AGGREGATE_VERSION", handle, repo, maker_b, command("submit", 9), lambda _: foreign)
    refused(409, "PLAN_HISTORY_CONFLICT", handle, repo, maker_b, command("create", 0), drafting())
    assert counts(pg.db) == rows and counts(pg.db, OTHER) == (0,) * 7
    # The same ids, offer label and evidence id are free in their own tenant.
    create(repo, principal=maker_b)
    approve(repo, tenant=OTHER)
    assert stored(repo, maker_b).release(1).snapshot.tenant_id == str(OTHER) and stored(repo) == foreign
    with psycopg.connect(pg.dsn, autocommit=True) as db:
        for table in TABLES:
            assert db.execute(sql.SQL("SELECT count(*) FROM contract.{}").format(sql.Identifier(table))
                              ).fetchone() == (0,)
        db.execute("SELECT set_config('app.tenant_id',%s,false)", (str(OTHER),))
        for table in TABLES:
            assert db.execute(sql.SQL("SELECT DISTINCT tenant_id FROM contract.{}").format(sql.Identifier(table))
                              ).fetchall() == [(OTHER,)]
        for statement, values in (
            ("INSERT INTO contract.service_plan (tenant_id,id) VALUES (%s,%s)", (TENANT, uuid4())),
            ("INSERT INTO contract.service_plan_version VALUES (%s,%s,3,repeat('a',64),'s','o',1)", (TENANT, PLAN)),
            ("INSERT INTO contract.service_plan_decision VALUES (%s,'e',%s,repeat('a',64),'approve',1)",
             (TENANT, PLAN)),
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
                db.execute(statement, values)
        assert db.execute("UPDATE contract.service_plan SET updated_at=now() WHERE tenant_id=%s",
                          (TENANT,)).rowcount == 0


@pytest.mark.parametrize("change", [
    "ALTER ROLE {login} SUPERUSER", "ALTER ROLE {login} BYPASSRLS", "REVOKE longhao_m02 FROM {login}",
    "ALTER TABLE contract.service_plan_history OWNER TO {login}",
    "REVOKE INSERT ON contract.service_plan_decision FROM longhao_m02",
    "REVOKE SELECT ON contract.service_plan_version FROM longhao_m02",
    "REVOKE UPDATE (updated_at) ON contract.service_plan FROM longhao_m02",
    "REVOKE INSERT ON core.outbox FROM longhao_tenant_access",
    "GRANT UPDATE ON contract.service_plan_history TO longhao_m02",
    "GRANT TRUNCATE ON contract.service_plan_decision TO longhao_m02",
    "GRANT SELECT ON core.audit_event TO longhao_m02",
    "ALTER TABLE contract.service_plan NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE contract.service_plan_history DISABLE ROW LEVEL SECURITY",
    "ALTER TABLE contract.service_plan_decision RENAME TO elsewhere",
])
def test_a_privileged_or_underprivileged_login_cannot_start_or_continue(pg, repo, change):
    login = "plan_" + uuid4().hex
    pg.db.execute(f"CREATE ROLE {login} LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m02")
    dsn = make_conninfo(pg.dsn, user=login)
    try:
        running = PostgresPlanRepository(dsn, audit_chain=pg.chain)
        create(running)
        rows = counts(pg.db)
        pg.db.execute(change.format(login=login))
        refused(*UNAVAILABLE, PostgresPlanRepository, dsn, audit_chain=pg.chain)
        # A repository that started before the change stops as well.
        refused(*UNAVAILABLE, stored, running)
        refused(*UNAVAILABLE, handle, running, MAKER, command("submit", 1), submitting())
        if "RENAME" not in change:
            assert counts(pg.db) == rows
    finally:
        pg.db.execute(f"REASSIGN OWNED BY {login} TO postgres")
        pg.db.execute(f"DROP ROLE {login}")


# ---- outage --------------------------------------------------------------

def test_a_stopped_server_is_reported_and_nothing_is_served_from_memory(cluster, owner_dsn):
    chain = SyntheticChain()
    dsn = make_conninfo(owner_dsn, user="plan_user")
    repo = PostgresPlanRepository(dsn, audit_chain=chain)
    created = command("create", 0)
    first = handle(repo, MAKER, created, drafting())
    before, submit = stored(repo), command("submit", 1)
    cluster.stop()
    try:
        for call in (lambda: stored(repo), lambda: changes(repo), lambda: handle(repo, MAKER, submit, submitting()),
                     lambda: handle(repo, MAKER, created, drafting()),
                     lambda: PostgresPlanRepository(dsn, audit_chain=chain)):
            assert refused(*UNAVAILABLE, call).retryable
    finally:
        cluster.start()
    # The restarted server has the earlier write and none of the refused one.
    assert stored(repo) == before and len(changes(repo)) == 1
    assert handle(repo, MAKER, created, drafting()) == replace(first, replayed=True)
    assert handle(repo, MAKER, submit, submitting()).version == 2


def test_a_connection_lost_during_the_write_leaves_nothing(pg, repo):
    create(repo)
    approve(repo)
    before, rows = stored(repo), counts(pg.db)
    cmd, step = command("suspend", 3), deciding("suspend", "stop-1", LIVE)
    chain = SyntheticChain()

    def cut(db, tenant_id):  # The plan, history and decision rows are already written.
        pg.db.execute("SELECT pg_terminate_backend(%s, 5000)", (db.info.backend_pid,))
        return SyntheticChain.lock_prior_hash(chain, db, tenant_id)

    lost = PostgresPlanRepository(pg.dsn, audit_chain=SimpleNamespace(lock_prior_hash=cut))
    assert refused(*UNAVAILABLE, handle, lost, CHECKER, cmd, step).retryable
    assert stored(repo) == before and counts(pg.db) == rows
    assert not handle(repo, CHECKER, cmd, step).replayed


def test_an_unknown_commit_outcome_is_settled_only_by_the_original_key(pg, repo, monkeypatch):
    create(repo)
    cmd = command("submit", 1)
    leave = psycopg.transaction.Transaction.__exit__

    def unanswered(self, *exc):
        leave(self, *exc)
        raise psycopg.OperationalError("connection lost after COMMIT was sent")

    with monkeypatch.context() as patch:
        patch.setattr(psycopg.transaction.Transaction, "__exit__", unanswered)
        assert refused(*UNAVAILABLE, handle, repo, MAKER, cmd, submitting()).retryable
    rows = counts(pg.db)
    assert rows == (1, 2, 1, 0, 2, 2, 2)  # It had committed. A blind second write would add rows.
    settled = handle(repo, MAKER, cmd, submitting())
    assert settled.replayed and settled.version == 2 and counts(pg.db) == rows
    refused(412, "STALE_AGGREGATE_VERSION", handle, repo, MAKER, replace(cmd, idempotency_key=str(uuid4())),
            submitting())


def test_missing_connection_or_audit_chain_is_refused():
    for dsn, chain in ((" ", SyntheticChain()), ("dbname=synthetic", None)):
        with pytest.raises(ValueError):
            PostgresPlanRepository(dsn, audit_chain=chain)


# ---- proposal ------------------------------------------------------------

def test_the_two_pricing_proposals_do_not_depend_on_each_other(cluster):
    cluster.ran += 1
    with clone(cluster, "template0") as dsn, psycopg.connect(dsn, autocommit=True) as db:
        for path in [*MIGRATIONS, PLANS]:
            db.execute(path.read_text())
        # Before the quote proposal exists, and again after it.
        login = make_conninfo(dsn, user="plan_user")
        PostgresPlanRepository(login, audit_chain=SyntheticChain())
        db.execute(QUOTES.read_text())
        PostgresPlanRepository(login, audit_chain=SyntheticChain())
        granted = db.execute("""
            SELECT table_name, string_agg(privilege_type, ',' ORDER BY privilege_type)
            FROM information_schema.role_table_grants
            WHERE grantee='longhao_m02' AND table_schema='contract' AND table_name ~ '^(quote|service_plan)'
            GROUP BY 1""").fetchall()
        assert dict(granted) == {"quote": "SELECT", "quote_history": "INSERT,SELECT",
                                 "quote_evidence_binding": "INSERT,SELECT", "service_plan": "SELECT",
                                 **{name: "INSERT,SELECT" for name in EVIDENCE}}


def test_plan_http_replay_competition_and_restart(pg, repo):
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from modules.pricing.http import create_plan_router
    from test_ux5_quote_http import SyntheticAuthenticator
    from test_ux5_plan_versions import decision, reading

    issuer = SyntheticAuthenticator()
    issuer._principals = {"maker": MAKER, "checker": CHECKER}
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=issuer,
                                        discover_modules=False)
    now = NOW
    originals = SimpleNamespace(
        allowed=lambda actor, uid, operation: uid == PLAN,
        content=lambda actor, uid, ref: (TERMS, bases(TERMS)),
        availability=lambda plan: reading(plan, now),
        decision=lambda actor, plan, ref: decision(plan, ref, now, actor_id=str(actor.actor_id), evidence_id=ref),
    )
    runtime.include_router(create_plan_router(issuer, repo, originals, lambda: now))
    url = f"/api/v1/pricing/plans/{PLAN}"
    with TestClient(create_app(runtime)) as client:
        def post(action, version, key=None, **payload):
            return client.post(url + "/" + action + "_service_plan", json=payload, headers={
                "Authorization": "checker" if action in ("decide", "suspend") else "maker",
                "If-Match": f'"{version}"', "Idempotency-Key": key or str(uuid4()),
            })

        key = str(uuid4())
        assert post("create", 0, key, terms_ref="terms").json()["status"] == "draft"
        assert post("submit", 1).json()["status"] == "pending_approval"
        assert post("create", 0, key, terms_ref="terms").headers["idempotency-replayed"] == "true"
        assert post("submit", 1).status_code == 412
        now += HOUR
        assert post("decide", 2, evidence_id="approve").json()["status"] == "scheduled"
        now = LIVE
        assert client.get(url, headers={"Authorization": "maker"}).json()["status"] == "effective"
        assert post("suspend", 3, evidence_id="suspend").json()["status"] == "suspended"
    reopened = PostgresPlanRepository(pg.dsn, audit_chain=pg.chain)
    assert stored(reopened).version == 4 and len(changes(reopened)) == 4
