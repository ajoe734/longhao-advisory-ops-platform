"""UX5-LEDGER-DEV-7. compose_payables and the existing HTTP entry against real PostgreSQL.

Exercises modules.payables.postgres_repository.PostgresRepository through the same
compose_payables()/HTTP surface as test_commands.py/test_http.py -- no second command
path, no shadow receipts. A missing PostgreSQL 16+ toolchain fails with NOT_RUN rather
than silently skipping or relaxing an assertion.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

from database.tools.verify_database import numbered_migrations
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.types import PlatformError
from modules.payables.composition import compose_payables
from modules.payables.domain import AGGREGATE, APPROVE, CREATE, EVENT, SUBMIT, VERIFY, payable_id
from modules.payables.postgres_repository import PostgresConfig
from test_commands import CHECKER, MAKER, TENANT, Source
from test_http import OPERATOR, REVIEWER, ROOT as API_ROOT, headers, problem, write
from tests.modules.audit.verify_population_schema import binaries

SCHEMA = numbered_migrations()
OTHER = UUID(int=15307)
APP = "payables_pc_test"


class SyntheticChain:
    """Only this synthetic port may resolve the previous audit hash; longhao_m14 itself
    only has INSERT on core.audit_event, so the lookup runs through a SECURITY DEFINER
    function the admin connection installs in the cluster fixture."""

    @staticmethod
    def lock_prior_hash(db, tenant):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(tenant),))
        return db.execute("SELECT core.payables_pc_synthetic_prior()").fetchone()[0]


def storage(root, user=APP):
    return PostgresConfig(make_conninfo(host=str(root), dbname="postgres", user=user), SyntheticChain())


@pytest.fixture(scope="module")
def cluster():
    """Normal PG on an authorized runner. No external DSN, TCP listener or reused data directory."""
    pg = binaries()
    if pg is None or os.geteuid() == 0:
        pytest.fail("NOT RUN: an unprivileged user and PostgreSQL 16+ (native or pgserver) are required")
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="payables-pc-") as root, pytest.MonkeyPatch.context() as settings:
        for key in list(os.environ):
            if key.startswith("PG"):
                settings.delenv(key)
        data = Path(root) / "data"
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8",
                        "--no-locale"], env=env, capture_output=True, check=True)
        ctl = [pg / "pg_ctl", "-D", data, "-w"]
        subprocess.run([*ctl, "-l", data / "log", "-o", f"-h '' -k {shlex.quote(root)}", "start"], env=env, check=True)
        try:
            with psycopg.connect(host=root, user="postgres", port=5432, dbname="postgres", autocommit=True) as admin:
                assert admin.info.server_version >= 160000
                for path in SCHEMA:
                    admin.execute(path.read_text())
                admin.execute(sql.SQL(
                    "CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14"
                ).format(sql.Identifier(APP)))
                admin.execute("CREATE ROLE payables_pc_unrelated LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m12")
                admin.execute("""
                    CREATE FUNCTION core.synthetic_fault() RETURNS trigger LANGUAGE plpgsql AS $$
                        BEGIN RAISE EXCEPTION 'synthetic fault'; END $$;
                    CREATE FUNCTION core.payables_pc_synthetic_prior() RETURNS text LANGUAGE sql SECURITY DEFINER
                        SET search_path=pg_catalog AS $$
                            SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                            ORDER BY created_at DESC, id DESC LIMIT 1
                        $$;
                """)
                for tenant in (TENANT, OTHER):
                    admin.execute("INSERT INTO core.tenant (id,code) VALUES (%s,%s)", (tenant, str(tenant)))
                    for actor, roles in ((MAKER.actor_id, ["finance_operator"]), (CHECKER.actor_id, ["finance_checker"])):
                        admin.execute("""
                            INSERT INTO core.actor (tenant_id,id,subject_ref,actor_type,display_label,role_codes)
                            VALUES (%s,%s,%s,'human','synthetic',%s)
                        """, (tenant, actor, str(actor), Jsonb(roles)))
                yield root, admin
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], env=env, check=True)


def counts(db, uid, tenant=TENANT):
    """Rows for this one payable only -- the cluster fixture is module-scoped and a
    shared tenant otherwise accumulates every other test's aggregates too."""
    return db.execute("""
        SELECT (SELECT count(*) FROM finance.payable_history WHERE tenant_id=%(t)s AND payable_id=%(u)s),
               (SELECT count(*) FROM core.idempotency_record
                 WHERE tenant_id=%(t)s AND redacted_response->>'aggregate_id'=%(us)s),
               (SELECT count(*) FROM core.audit_event WHERE tenant_id=%(t)s AND resource_id=%(u)s AND outcome='success'),
               (SELECT count(*) FROM core.outbox WHERE tenant_id=%(t)s AND aggregate_id=%(u)s)
    """, {"t": tenant, "u": uid, "us": str(uid)}).fetchone()


def registry(tmp_path, *, reject_approval=False, missing=False):
    """The central registry, or a copy without the payable event or without its ``approved`` status."""
    config = PlatformConfig(environment="test")
    if not reject_approval and not missing:
        return config
    path = config.event_registry_path
    rows = [{**row, "schema": str(path.parent / row["schema"])} for row in json.loads(path.read_text())]
    [row] = [row for row in rows if row["event_type"] == EVENT]
    if missing:
        rows.remove(row)
    else:
        schema = json.loads(Path(row["schema"]).read_text())
        schema["properties"]["payload"]["properties"]["status"]["enum"].remove("approved")
        row["schema"] = str(tmp_path / "payable.json")
        Path(row["schema"]).write_text(json.dumps(schema))
    (tmp_path / "registry.json").write_text(json.dumps(rows))
    return replace(config, event_registry_path=tmp_path / "registry.json")


def build(tmp_path, root, *, tenant=TENANT, user=APP, reject_approval=False):
    """A fresh runtime wired to the durable store -- the same compose_payables entry point."""
    config = registry(tmp_path, reject_approval=reject_approval)
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    source = Source()
    if tenant != TENANT:
        source.voucher = source.voucher.model_copy(update={"tenant_id": tenant})
        source.acceptance = source.acceptance.model_copy(update={"tenant_id": tenant})
        source.policy = source.policy.model_copy(update={"tenant_id": tenant})
        issue = runtime.authenticator.authenticate
        runtime.authenticator.authenticate = lambda request: replace(issue(request), tenant_id=tenant)
    service = compose_payables(runtime, source=source, persistence=storage(root, user))
    touched = []

    def forbidden(*args, **kwargs):
        touched.append(True)
        raise AssertionError("payables must never fall back to the runtime's in-memory store")

    for method in ("aggregate", "record_denial", "execute"):
        setattr(runtime.store, method, forbidden)
    return runtime, source, service, touched


class Case:
    """Minimal stand-in for test_commands.Case, backed by the durable store."""

    def __init__(self, tmp_path, root, *, tenant=TENANT, user=APP, prefix="case", reject_approval=False):
        self.runtime, self.source, self.service, self.touched = build(
            tmp_path, root, tenant=tenant, user=user, reject_approval=reject_approval)
        self.tenant = tenant
        self.prefix = prefix
        self.uid = payable_id(tenant, self.source.voucher.voucher_id)
        self.claim = {"voucher_id": str(self.source.voucher.voucher_id), "voucher_version": 7, "purpose": "合成資料授權"}
        self.proof = {"voucher_version": 7, "acceptance_id": str(self.source.acceptance.acceptance_id),
                      "acceptance_version": 2}


@pytest.fixture
def case(tmp_path, cluster, monkeypatch, request):
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    root, _ = cluster
    return Case(tmp_path, root, prefix=request.node.name)


def w(client, case, step, **kwargs):
    """write() with a per-test default idempotency key -- the cluster fixture is
    module-scoped, so unqualified "original-N" keys would collide across tests."""
    kwargs.setdefault("key", f"{case.prefix}-{step}")
    return write(client, case, step, **kwargs)


@pytest.fixture
def client(case):
    with TestClient(create_app(case.runtime)) as http:
        yield http


def test_four_step_command_and_history_through_http(case, client, cluster):
    root, db = cluster
    replies = []
    for step, status in enumerate(("draft", "verified", "submitted", "approved")):
        result = w(client, case, step)
        assert result.status_code == (200 if step else 201), result.text
        assert result.headers["etag"] == f'"{step + 1}"' and result.headers["idempotency-replayed"] == "false"
        assert result.json()["status"] == status and result.json()["version"] == step + 1
        replies.append(result.json())
    assert counts(db, case.uid) == (4, 4, 4, 4)
    rows = db.execute("""
        SELECT version, status, voucher, acceptance, policy, submitted_by::text, approved_by::text,
               gross_amount, untaxed_amount, tax_amount, currency
        FROM finance.payable_history WHERE tenant_id=%s AND payable_id=%s ORDER BY version
    """, (TENANT, case.uid)).fetchall()
    assert [row[0] for row in rows] == [1, 2, 3, 4]
    assert [row[1] for row in rows] == ["draft", "verified", "submitted", "approved"]
    assert rows[-1][5] == str(MAKER.actor_id) and rows[-1][6] == str(CHECKER.actor_id)
    # Every revision keeps the chosen voucher/acceptance/policy verbatim and the exact
    # decimal strings read back as matching numeric(20,6) projections -- not just a
    # status/version skeleton.
    voucher, acceptance, policy = (case.source.voucher.model_dump(mode="json"),
                                   case.source.acceptance.model_dump(mode="json"),
                                   case.source.policy.model_dump(mode="json"))
    assert [row[2] for row in rows] == [voucher] * 4
    assert rows[0][3] is None and [row[3] for row in rows[1:]] == [acceptance] * 3
    assert rows[0][4] is None and rows[1][4] is None and [row[4] for row in rows[2:]] == [policy] * 2
    for row in rows:
        assert (row[7], row[8], row[9], row[10]) == (
            Decimal(case.source.voucher.gross.amount), Decimal(case.source.voucher.untaxed_amount),
            Decimal(case.source.voucher.tax_amount), case.source.voucher.gross.currency)
    # The audit chain links each of this run's four success rows to the one before it,
    # tags every one financial, attributes maker vs checker correctly and never leaks
    # the free-text purpose; outbox carries the full envelope; the receipt is per-key.
    audits = db.execute("""
        SELECT prior_hash, event_hash, classification, actor_id, action, correlation_id
        FROM core.audit_event WHERE tenant_id=%s AND resource_id=%s AND outcome='success'
        ORDER BY created_at, id
    """, (TENANT, case.uid)).fetchall()
    assert len(audits) == 4
    for index in range(1, 4):
        assert audits[index][0] == audits[index - 1][1]
    assert [row[2] for row in audits] == ["financial"] * 4
    assert [row[3] for row in audits] == [MAKER.actor_id] * 3 + [CHECKER.actor_id]
    assert [row[4] for row in audits] == [CREATE, VERIFY, SUBMIT, APPROVE]
    assert case.claim["purpose"] not in str(audits)
    outbox_rows = db.execute("""
        SELECT event_type, schema_version, producer, aggregate_type, aggregate_version, sequence_no,
               classification, correlation_id
        FROM core.outbox WHERE tenant_id=%s AND aggregate_id=%s ORDER BY aggregate_version
    """, (TENANT, case.uid)).fetchall()
    assert len(outbox_rows) == 4
    for index, row in enumerate(outbox_rows, start=1):
        assert (row[0], row[1], row[2], row[3]) == (EVENT, "1.0.0", "M14", AGGREGATE)
        assert (row[4], row[5], row[6]) == (index, index, "internal")
        assert row[7] == audits[index - 1][5]
    assert case.claim["purpose"] not in str(outbox_rows)
    idempotency_rows = db.execute("""
        SELECT operation, idempotency_key, response_status
        FROM core.idempotency_record WHERE tenant_id=%s AND redacted_response->>'aggregate_id'=%s
        ORDER BY completed_at
    """, (TENANT, str(case.uid))).fetchall()
    assert idempotency_rows == [(CREATE, f"{case.prefix}-0", 200), (VERIFY, f"{case.prefix}-1", 200),
                                (SUBMIT, f"{case.prefix}-2", 200), (APPROVE, f"{case.prefix}-3", 200)]
    # Every step's history, receipt, audit and outbox row shares one PostgreSQL
    # transaction -- the four rows for the same version are visible together or not at all.
    atomic = db.execute("""
        SELECT h.xmin = i.xmin AND i.xmin = o.xmin AND o.xmin = a.xmin
        FROM finance.payable_history h
        JOIN core.idempotency_record i ON i.tenant_id=h.tenant_id
          AND i.redacted_response->>'aggregate_id'=h.payable_id::text
          AND (i.redacted_response->>'version')::bigint=h.version
        JOIN core.outbox o ON o.tenant_id=h.tenant_id AND o.aggregate_id=h.payable_id AND o.aggregate_version=h.version
        JOIN core.audit_event a ON a.tenant_id=h.tenant_id AND a.correlation_id=o.correlation_id AND a.outcome='success'
        WHERE h.tenant_id=%s AND h.payable_id=%s
    """, (TENANT, case.uid)).fetchall()
    assert atomic == [(True,)] * 4
    head = db.execute("""
        SELECT voucher_id, supplier_id, created_by, purpose, simulation_only, payment_status, version
        FROM finance.payable WHERE tenant_id=%s AND id=%s
    """, (TENANT, case.uid)).fetchone()
    assert head == (case.source.voucher.voucher_id, case.source.voucher.supplier_id, MAKER.actor_id,
                    case.claim["purpose"], True, "not_initiated", 4)
    # Replaying every original receipt must not touch the source or add new rows.
    case.source.offline = True
    for step, original in enumerate(replies):
        replay = w(client, case, step)
        assert replay.json() == original and replay.headers["idempotency-replayed"] == "true"
    assert counts(db, case.uid) == (4, 4, 4, 4)
    assert case.touched == []


def test_correction_revokes_submission_and_keeps_prior_evidence(case, client, cluster):
    root, db = cluster
    assert w(client, case, 0).status_code == 201
    assert w(client, case, 1).status_code == 200
    assert w(client, case, 2).status_code == 200
    case.source.voucher = case.source.voucher.model_copy(update={"version": 8, "supplier_version": 4})
    case.source.acceptance = case.source.acceptance.model_copy(update={"voucher_version": 8, "version": 3})
    proof = {**case.proof, "voucher_version": 8, "acceptance_version": 3}
    corrected = write(client, case, 1, version=3, body=proof, key="correct-proof")
    assert corrected.status_code == 200
    body = corrected.json()
    assert body["status"] == "verified" and body["submitted_by"] is None and body["policy"] is None
    # The draft->verified transition (v1) and this submitted->verified correction (v3)
    # each archive the state they replace; a correction never drops an earlier review.
    assert len(body["previous_reviews"]) == 2 and body["previous_reviews"][-1]["status"] == "submitted"
    problem(w(client, case, 3, version=4), 409, "PAYABLE_STATE_CONFLICT")
    assert w(client, case, 2, version=4, key="resubmit").status_code == 200
    assert w(client, case, 3, version=5).status_code == 200
    assert counts(db, case.uid) == (6, 6, 6, 6)
    reviews = db.execute("""
        SELECT a.version, a.status FROM finance.payable_history a JOIN finance.payable_history b
          ON (a.tenant_id,a.payable_id,a.version+1)=(b.tenant_id,b.payable_id,b.version)
        WHERE a.tenant_id=%s AND a.payable_id=%s AND b.status='verified' ORDER BY a.version
    """, (TENANT, case.uid)).fetchall()
    assert [row[0] for row in reviews] == [1, 3]


def test_same_key_different_payload_is_a_conflict(case, client, cluster):
    root, db = cluster
    assert w(client, case, 0).status_code == 201
    problem(w(client, case, 0, body={**case.claim, "purpose": case.claim["purpose"] + " "}),
            409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert counts(db, case.uid) == (1, 1, 1, 1)


def test_outbox_key_at_max_length_and_reused_across_operations_does_not_collide(case, client, cluster):
    """A valid 128-char caller key -- the top of IDEMPOTENCY_PATTERN's 8-128 range --
    must not overflow the outbox envelope's idempotency_key maxLength=160 once
    namespaced by actor/operation/version (postgres_repository.py::_outbox); reusing
    the exact same raw key across four different operations on the same aggregate
    must not collide in core.outbox either, since all four fields are hashed together."""
    root, db = cluster
    long_key = "k" * 128
    for step, status in enumerate(("draft", "verified", "submitted", "approved")):
        result = write(client, case, step, key=long_key)
        assert result.status_code == (201 if step == 0 else 200), result.text
        assert result.json()["status"] == status
    assert counts(db, case.uid) == (4, 4, 4, 4)


def test_cross_tenant_isolation(tmp_path, cluster):
    root, db = cluster
    other = Case(tmp_path, root, tenant=OTHER, prefix="cross-tenant")
    with TestClient(create_app(other.runtime)) as client:
        assert w(client, other, 0).status_code == 201
    assert counts(db, other.uid, OTHER) == (1, 1, 1, 1)
    # A fresh, never-written tenant must never see OTHER's rows, regardless of what
    # the shared TENANT constant has accumulated from earlier tests in this module.
    isolated = uuid4()
    db.execute("INSERT INTO core.tenant (id,code) VALUES (%s,%s)", (isolated, str(isolated)))
    with psycopg.connect(storage(root).dsn) as reader:
        reader.execute("SET LOCAL ROLE longhao_m14")
        reader.execute("SELECT set_config('app.tenant_id',%s,true)", (str(isolated),))
        assert reader.execute("SELECT * FROM finance.payable").fetchall() == []
        assert reader.execute("SELECT * FROM finance.payable_history").fetchall() == []
    with psycopg.connect(storage(root, "payables_pc_unrelated").dsn) as reader:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            reader.execute("SELECT * FROM finance.payable")


def test_dual_connection_cas_on_approval(case, client, cluster):
    root, db = cluster
    for step in range(3):
        assert w(client, case, step).is_success
    barrier = Barrier(2, timeout=10)

    def approve(index):
        with TestClient(client.app) as other:
            barrier.wait()
            return write(other, case, 3, key=f"approver-{index}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(approve, (1, 2)))
    success, conflict = sorted(replies, key=lambda r: r.status_code)
    assert success.status_code == 200
    problem(conflict, 412, "STALE_AGGREGATE_VERSION")
    assert counts(db, case.uid) == (4, 4, 4, 4)


def test_dual_connection_same_key_competition(case, client, cluster):
    root, db = cluster
    barrier = Barrier(2, timeout=10)

    def create(index):
        with TestClient(client.app) as other:
            barrier.wait()
            return write(other, case, 0, key="same-create-key")

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(create, (1, 2)))
    assert all(reply.status_code == 201 for reply in replies)
    assert replies[0].json() == replies[1].json()
    assert sorted(reply.headers["idempotency-replayed"] for reply in replies) == ["false", "true"]
    assert counts(db, case.uid) == (1, 1, 1, 1)


def test_write_failure_at_each_point_rolls_back_and_allows_retry(case, client, cluster):
    root, db = cluster
    for table in ("core.audit_event", "core.outbox", "core.idempotency_record", "finance.payable",
                  "finance.payable_history"):
        target = sql.Identifier(*table.split("."))
        db.execute(sql.SQL("""
            CREATE TRIGGER payables_pc_fault AFTER INSERT ON {} FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()
        """).format(target))
        try:
            response = w(client, case, 0)
            problem(response, 503, "PAYABLE_PERSISTENCE_UNAVAILABLE")
            assert counts(db, case.uid) == (0, 0, 0, 0)
        finally:
            db.execute(sql.SQL("DROP TRIGGER payables_pc_fault ON {}").format(target))
    result = w(client, case, 0)
    assert result.status_code == 201 and result.headers["idempotency-replayed"] == "false"
    assert counts(db, case.uid) == (1, 1, 1, 1)


def test_update_failure_on_existing_revision_rolls_back_and_allows_retry(case, client, cluster):
    """The five-table loop above only exercises version==1 (an INSERT into
    finance.payable); version>1 goes through an UPDATE instead and needs its own fault."""
    root, db = cluster
    assert w(client, case, 0).status_code == 201
    db.execute("""
        CREATE TRIGGER payables_pc_update_fault AFTER UPDATE ON finance.payable
        FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()
    """)
    try:
        problem(w(client, case, 1), 503, "PAYABLE_PERSISTENCE_UNAVAILABLE")
        assert counts(db, case.uid) == (1, 1, 1, 1)
    finally:
        db.execute("DROP TRIGGER payables_pc_update_fault ON finance.payable")
    result = w(client, case, 1)
    assert result.status_code == 200 and result.headers["idempotency-replayed"] == "false"
    assert counts(db, case.uid) == (2, 2, 2, 2)


def test_commit_time_fault_rolls_back_and_allows_retry(case, client, cluster):
    """An ordinary ``AFTER INSERT`` trigger fires at statement time; a ``DEFERRABLE
    INITIALLY DEFERRED`` constraint trigger fires only at COMMIT, after every row for
    this command has already been staged -- proving the failure mapping in
    PostgresRepository._connection (the outer ``except (psycopg.Error, ...)``) also
    covers a fault surfacing only when the connection's own commit runs, not just one
    that surfaces mid-statement."""
    root, db = cluster
    db.execute("""
        CREATE CONSTRAINT TRIGGER payables_pc_commit_fault AFTER INSERT ON finance.payable_history
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()
    """)
    try:
        problem(w(client, case, 0), 503, "PAYABLE_PERSISTENCE_UNAVAILABLE")
        assert counts(db, case.uid) == (0, 0, 0, 0)
    finally:
        db.execute("DROP TRIGGER payables_pc_commit_fault ON finance.payable_history")
    result = w(client, case, 0)
    assert result.status_code == 201 and result.headers["idempotency-replayed"] == "false"
    assert counts(db, case.uid) == (1, 1, 1, 1)


def test_create_unique_violation_surfaces_as_conflict_not_persistence_unavailable(case, client, cluster):
    """postgres_repository.py::_write_revision's ``except errors.UniqueViolation`` must
    leave this call's own connection transaction healthy -- otherwise ``_connection``'s
    generic health check turns the intended 412 (remapped to 409 PAYABLE_DUPLICATE_VOUCHER
    for CREATE by service.py) into a misleading 503 PAYABLE_PERSISTENCE_UNAVAILABLE.

    The advisory locks in execute() already serialize concurrent CREATEs for the same
    aggregate id, so a real two-connection race never reaches the version==1 INSERT at
    all -- the second caller's own _state() re-read simply sees version 1 first. To
    reach the INSERT itself, a BEFORE INSERT trigger steals this exact primary key from
    within the same statement's own transaction, one level above itself (pg_trigger_depth
    guards the obvious self-recursion), so the application's own INSERT collides with a
    row that was never visible to its own _state() read a moment earlier."""
    root, db = cluster
    db.execute("""
        CREATE FUNCTION core.payables_pc_steal_slot() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF pg_trigger_depth() = 1 THEN
                    INSERT INTO finance.payable (tenant_id,id,voucher_id,supplier_id,created_by,purpose)
                    VALUES (NEW.tenant_id, NEW.id, NEW.voucher_id, NEW.supplier_id, NEW.created_by, 'external');
                END IF;
                RETURN NEW;
            END $$;
        CREATE TRIGGER payables_pc_steal_slot BEFORE INSERT ON finance.payable
            FOR EACH ROW EXECUTE FUNCTION core.payables_pc_steal_slot();
    """)
    try:
        problem(w(client, case, 0), 409, "PAYABLE_DUPLICATE_VOUCHER")
        assert counts(db, case.uid) == (0, 0, 0, 0)
    finally:
        db.execute("""
            DROP TRIGGER payables_pc_steal_slot ON finance.payable;
            DROP FUNCTION core.payables_pc_steal_slot();
        """)
        db.execute("DELETE FROM finance.payable WHERE tenant_id=%s AND id=%s", (TENANT, case.uid))
    retry = w(client, case, 0)
    assert retry.status_code == 201 and retry.headers["idempotency-replayed"] == "false"
    assert counts(db, case.uid) == (1, 1, 1, 1)


def test_composing_persistence_twice_on_the_same_runtime_is_a_duplicate(tmp_path, cluster):
    """compose_payables(persistence=...) must fail the same DUPLICATE_COMMAND_HANDLER
    way a second in-memory composition already does (test_commands.py), not silently
    build a second CommandBus and mount a second router."""
    root, _ = cluster
    config = PlatformConfig(environment="test")
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    compose_payables(runtime, source=Source(), persistence=storage(root))
    assert len(runtime.routers) == 1
    with pytest.raises(PlatformError, match="DUPLICATE_COMMAND_HANDLER"):
        compose_payables(runtime, source=Source(), persistence=storage(root))
    assert len(runtime.routers) == 1


@pytest.mark.parametrize("user", ["postgres", "payables_pc_unrelated"])
def test_wrong_database_role_rejected_without_memory_fallback(tmp_path, cluster, user):
    """Neither the cluster superuser nor a role outside longhao_m14 (here, one in the
    unrelated longhao_m12 group) may ever be silently answered from the runtime's
    in-memory store."""
    root, _ = cluster
    case = Case(tmp_path, root, user=user, prefix=f"wrong-role-{user}")
    with TestClient(create_app(case.runtime)) as client:
        problem(w(client, case, 0), 503, "PAYABLE_PERSISTENCE_UNAVAILABLE")
        problem(client.get(f"{API_ROOT}/{case.uid}", headers={"Authorization": REVIEWER}),
                503, "PAYABLE_PERSISTENCE_UNAVAILABLE")
    assert case.touched == []


def test_identity_and_separation_denials_persist_to_postgres(case, client, cluster, monkeypatch):
    root, db = cluster
    principals = case.runtime.base_authenticator._principals
    assert w(client, case, 0).status_code == 201
    # A different actor_id than the real maker -- core.audit_event's FK to core.actor
    # means this has to be a real, already-seeded actor, not an arbitrary uuid4().
    monkeypatch.setitem(principals, OPERATOR, replace(MAKER, actor_id=CHECKER.actor_id))
    problem(w(client, case, 1), 403, "PAYABLE_MAKER_REQUIRED")
    monkeypatch.setitem(principals, OPERATOR, MAKER)
    assert w(client, case, 1).status_code == 200
    assert w(client, case, 2).status_code == 200
    monkeypatch.setitem(principals, OPERATOR, replace(MAKER, roles=MAKER.roles | CHECKER.roles))
    problem(w(client, case, 3, token=OPERATOR, key=f"{case.prefix}-self-approve"), 403, "PAYABLE_SELF_APPROVAL")
    assert counts(db, case.uid) == (3, 3, 3, 3)
    assert db.execute("""
        SELECT count(*) FROM core.audit_event WHERE tenant_id=%s AND resource_id=%s AND outcome='denied'
    """, (TENANT, case.uid)).fetchone() == (2,)
    monkeypatch.setitem(principals, OPERATOR, MAKER)
    assert w(client, case, 3).status_code == 200
    assert counts(db, case.uid) == (4, 4, 4, 4)


def test_revoked_actor_denial_persists_and_blocks_replay(case, client, cluster, monkeypatch):
    """PostgresRepository.record_denial, exercised end to end: a revoked actor replaying
    an already-successful receipt's exact key must stay denied -- authorization runs
    ahead of the idempotency record, never shortcut to the old receipt -- and once
    authority is restored, the original receipt (not a new command) is what replays."""
    root, db = cluster
    assert w(client, case, 0).status_code == 201
    principals = case.runtime.base_authenticator._principals
    monkeypatch.setitem(principals, OPERATOR, replace(MAKER, enabled=False))
    problem(w(client, case, 0), 403, "PAYABLE_ACCESS_DENIED")
    assert counts(db, case.uid) == (1, 1, 1, 1)
    assert db.execute("""
        SELECT count(*) FROM core.audit_event WHERE tenant_id=%s AND resource_id=%s AND outcome='denied'
    """, (TENANT, case.uid)).fetchone() == (1,)
    monkeypatch.setitem(principals, OPERATOR, MAKER)
    replay = w(client, case, 0)
    assert replay.status_code == 201 and replay.headers["idempotency-replayed"] == "true"
    assert counts(db, case.uid) == (1, 1, 1, 1)


def test_cross_tenant_http_read_returns_not_found(case, client, cluster, tmp_path):
    root, db = cluster
    assert w(client, case, 0).status_code == 201
    other_runtime, _other_source, _other_service, other_touched = build(tmp_path, root, tenant=OTHER)
    with TestClient(create_app(other_runtime)) as other_client:
        problem(other_client.get(f"{API_ROOT}/{case.uid}", headers={"Authorization": REVIEWER}),
                404, "PAYABLE_NOT_FOUND")
    assert other_touched == []


def test_missing_event_contract_rolls_back_already_inserted_audit(tmp_path, cluster):
    """With no finance.payable_changed contract, PostgresRepository._outbox's catalog.require() fails after _audit() already
    inserted a success row in this same connection's transaction; the whole command
    must still roll back atomically."""
    root, db = cluster
    runtime = PlatformRuntime.bootstrap(registry(tmp_path, missing=True), discover_modules=False)
    source = Source()
    compose_payables(runtime, source=source, persistence=storage(root))
    uid = payable_id(TENANT, source.voucher.voucher_id)
    claim = {"voucher_id": str(source.voucher.voucher_id), "voucher_version": 7, "purpose": "合成資料授權"}
    with TestClient(create_app(runtime)) as client:
        response = client.post(API_ROOT, json=claim, headers=headers(OPERATOR, 0, "missing-contract-key"))
    assert response.status_code == 500 and response.json()["code"] == "EVENT_CONTRACT_NOT_REGISTERED"
    assert counts(db, uid) == (0, 0, 0, 0)


def test_event_schema_validation_failure_rolls_back_atomically(tmp_path, cluster):
    """Mirrors test_commands.py::test_catalog_failure_rolls_back_command_and_key for the
    PostgreSQL path: a schema that rejects the approved payload fails inside _outbox()
    after _audit() already inserted this attempt's row -- it must roll back with the rest."""
    root, db = cluster
    case = Case(tmp_path, root, prefix="schema-fail", reject_approval=True)
    with TestClient(create_app(case.runtime)) as client:
        assert w(client, case, 0).status_code == 201
        assert w(client, case, 1).status_code == 200
        assert w(client, case, 2).status_code == 200
        before = counts(db, case.uid)
        response = w(client, case, 3)
        assert response.status_code == 500 and response.json()["code"] == "EVENT_SCHEMA_VALIDATION_FAILED"
        assert counts(db, case.uid) == before
    assert case.touched == []
