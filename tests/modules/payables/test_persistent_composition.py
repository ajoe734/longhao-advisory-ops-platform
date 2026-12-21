"""UX5-LEDGER-DEV-7. compose_payables and the existing HTTP entry against real PostgreSQL.

Exercises modules.payables.postgres_repository.PostgresRepository through the same
compose_payables()/HTTP surface as test_commands.py/test_http.py -- no second command
path, no shadow receipts. A missing PostgreSQL 16+ toolchain fails with NOT_RUN rather
than silently skipping or relaxing an assertion.
"""
from __future__ import annotations

import os
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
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

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import ROOT as PLATFORM_ROOT
from longhao_platform.http import create_app
from modules.payables.composition import compose_payables
from modules.payables.domain import payable_id
from modules.payables.postgres_repository import PostgresConfig, PostgresRepository
from test_commands import CHECKER, MAKER, TENANT, Source, proposal
from test_http import OPERATOR, REVIEWER, ROOT as API_ROOT, headers, problem, write
from tests.modules.audit.verify_population_schema import binaries

SCHEMA = [*sorted((PLATFORM_ROOT / "database/migrations").glob("*.sql")),
          PLATFORM_ROOT / "database/proposals/ux-v5/ledger/payables.sql"]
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


def build(tmp_path, root, *, tenant=TENANT, user=APP):
    """A fresh runtime wired to the durable store -- the same compose_payables entry point."""
    config = proposal(tmp_path)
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

    def __init__(self, tmp_path, root, *, tenant=TENANT, user=APP, prefix="case"):
        self.runtime, self.source, self.service, self.touched = build(tmp_path, root, tenant=tenant, user=user)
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
        SELECT version, status, voucher, acceptance, policy, submitted_by::text, approved_by::text
        FROM finance.payable_history WHERE tenant_id=%s AND payable_id=%s ORDER BY version
    """, (TENANT, case.uid)).fetchall()
    assert [row[0] for row in rows] == [1, 2, 3, 4]
    assert [row[1] for row in rows] == ["draft", "verified", "submitted", "approved"]
    assert rows[-1][5] == str(MAKER.actor_id) and rows[-1][6] == str(CHECKER.actor_id)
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
