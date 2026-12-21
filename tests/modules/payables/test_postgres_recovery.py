"""UX5-LEDGER-DEV-7. Cross-process recovery: only PostgreSQL survives a restart.

The in-memory composition loses every command and receipt once the interpreter that
held it exits (first baseline below). The durable composition must instead let a
brand-new process -- a fresh runtime, service and PostgresRepository, zero shared
Python state -- read back the original, its full history, and replay every original
receipt without re-reading the external source or emitting a second event.
"""
from __future__ import annotations

import multiprocessing
import os
import shlex
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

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
from modules.payables.postgres_repository import PostgresConfig
from test_commands import CHECKER, MAKER, TENANT, Source, proposal
from test_http import headers as auth_headers
from tests.modules.audit.verify_population_schema import binaries

SCHEMA = [*sorted((PLATFORM_ROOT / "database/migrations").glob("*.sql")),
          PLATFORM_ROOT / "database/proposals/ux-v5/ledger/payables.sql"]
ROOT_PATH = "/api/v1/finance/payables"
APP = "payables_recovery_test"


class SyntheticChain:
    @staticmethod
    def lock_prior_hash(db, tenant):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(tenant),))
        return db.execute("SELECT core.payables_recovery_synthetic_prior()").fetchone()[0]


def storage(root):
    return PostgresConfig(make_conninfo(host=str(root), dbname="postgres", user=APP), SyntheticChain())


def _steps(case):
    return [
        (ROOT_PATH, "create_payable", case.claim, 0),
        (f"{ROOT_PATH}/{case.uid}/verification", "verify_payable", case.proof, 1),
        (f"{ROOT_PATH}/{case.uid}/submission", "submit_payable", {}, 2),
        (f"{ROOT_PATH}/{case.uid}/approval", "approve_payable", {}, 3),
    ]


class _Case:
    def __init__(self, tmp_path, source):
        self.source = source
        self.uid = payable_id(TENANT, source.voucher.voucher_id)
        self.claim = {"voucher_id": str(source.voucher.voucher_id), "voucher_version": 7, "purpose": "合成資料授權"}
        self.proof = {"voucher_version": 7, "acceptance_id": str(source.acceptance.acceptance_id),
                      "acceptance_version": 2}


def _run(config, source, persistence, calls, *, disconnect_source=False):
    """Top-level so ProcessPoolExecutor(spawn) can pickle it. Returns JSON-safe tuples."""
    import pathlib
    import tempfile

    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY

    tmp_path = pathlib.Path(tempfile.mkdtemp())
    case = _Case(tmp_path, source)
    if disconnect_source:
        # Prove replay needs nothing from the source, not just that it happens not to
        # be called: if the command path ever re-read it, this would raise and fail
        # the request outright, instead of a silent call-count coincidence.
        case.source.offline = True
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    compose_payables(runtime, source=case.source, persistence=persistence)
    operator = PERSONAS_BY_KEY["finance-operator"].authorization
    checker = PERSONAS_BY_KEY["finance-checker"].authorization
    results = []
    with TestClient(create_app(runtime)) as client:
        for path, operation, body, step in _steps(case):
            if step not in calls:
                continue
            token = checker if operation == "approve_payable" else operator
            response = client.post(path, json=body, headers=auth_headers(token, step, f"recovery-{step}"))
            results.append((response.status_code, response.headers.get("idempotency-replayed"),
                            response.json() if response.status_code < 500 else response.json()))
    return case.uid, results, len(source.calls)


@pytest.fixture
def engine():
    pg = binaries()
    if pg is None or os.geteuid() == 0:
        pytest.fail("NOT RUN: an unprivileged user and PostgreSQL 16+ (native or pgserver) are required")
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="payables-recovery-") as root, pytest.MonkeyPatch.context() as settings:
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
                admin.execute("""
                    CREATE FUNCTION core.payables_recovery_synthetic_prior() RETURNS text
                        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
                            SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                            ORDER BY created_at DESC, id DESC LIMIT 1
                        $$;
                """)
                admin.execute("INSERT INTO core.tenant (id,code) VALUES (%s,%s)", (TENANT, str(TENANT)))
                for actor, roles in ((MAKER.actor_id, ["finance_operator"]), (CHECKER.actor_id, ["finance_checker"])):
                    admin.execute("""
                        INSERT INTO core.actor (tenant_id,id,subject_ref,actor_type,display_label,role_codes)
                        VALUES (%s,%s,%s,'human','synthetic',%s)
                    """, (TENANT, actor, str(actor), Jsonb(roles)))
            yield root, env
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], env=env, check=True)


def process(operation, *args, **kwargs):
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as worker:
        return worker.submit(operation, *args, **kwargs).result(timeout=90)


def counts(db, uid):
    return db.execute("""
        SELECT (SELECT count(*) FROM finance.payable_history WHERE tenant_id=%(t)s AND payable_id=%(u)s),
               (SELECT count(*) FROM core.idempotency_record
                 WHERE tenant_id=%(t)s AND redacted_response->>'aggregate_id'=%(us)s),
               (SELECT count(*) FROM core.audit_event WHERE tenant_id=%(t)s AND resource_id=%(u)s AND outcome='success'),
               (SELECT count(*) FROM core.outbox WHERE tenant_id=%(t)s AND aggregate_id=%(u)s)
    """, {"t": TENANT, "u": uid, "us": str(uid)}).fetchone()


def _read(config, source, persistence, uid):
    """Top-level so ProcessPoolExecutor(spawn) can pickle it."""
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY

    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    compose_payables(runtime, source=source, persistence=persistence)
    with TestClient(create_app(runtime)) as client:
        response = client.get(f"{ROOT_PATH}/{uid}",
                              headers={"Authorization": PERSONAS_BY_KEY["finance-checker"].authorization})
        return response.status_code, response.json(), len(source.calls)


def fresh_source():
    return Source()


def registry_config():
    """A tmp registry on real disk -- both parent and spawned child read the same path."""
    import tempfile

    return proposal(Path(tempfile.mkdtemp(prefix="payables-registry-")))


def test_memory_composition_loses_everything_across_a_process_boundary():
    """Baseline: without a durable store, a second interpreter has no memory of anything."""
    source = fresh_source()
    config = registry_config()
    first = process(_run, config, source, None, {0})
    uid, results, _ = first
    assert results[0][0] == 201 and results[0][1] == "false"
    # A second, fresh process with its own fresh in-memory store cannot know the
    # original command happened; the identical idempotency key starts a second,
    # independent aggregate space and is free to create successfully again.
    second = process(_run, config, source, None, {0})
    assert second[1][0][0] == 201 and second[1][0][1] == "false"
    assert second[1][0][2]["version"] == first[1][0][2]["version"] == 1


def test_two_process_reconstruction_replays_without_resource_rereads(engine):
    root, _ = engine
    config = registry_config()
    source = fresh_source()
    persistence = storage(root)

    first = process(_run, config, source, persistence, {0, 1, 2, 3})
    uid, results, calls_in_first_process = first
    assert [r[0] for r in results] == [201, 200, 200, 200]
    assert [r[1] for r in results] == ["false"] * 4
    originals = [r[2] for r in results]
    assert calls_in_first_process > 0

    # A brand-new interpreter, brand-new runtime, brand-new PostgresRepository --
    # only PostgreSQL carries the aggregate, its history and the receipts forward.
    # The source is also deliberately disconnected in this second process: if replay
    # ever fell back to re-reading it, the request would hard-fail rather than merely
    # leave a call counter looking coincidentally unchanged.
    second = process(_run, config, source, persistence, {0, 1, 2, 3}, disconnect_source=True)
    reconstructed_uid, replayed, calls_in_second_process = second
    assert reconstructed_uid == uid
    assert [r[0] for r in replayed] == [201, 200, 200, 200]
    assert [r[1] for r in replayed] == ["true"] * 4
    assert [r[2] for r in replayed] == originals
    # The second process replayed every original receipt; it must never have asked
    # the external source for the voucher, acceptance or policy a second time.
    assert calls_in_second_process == 0
    # And it must not have re-run the command or re-emitted any event either --
    # the four tables stay at exactly four rows for this aggregate, not eight.
    # longhao_m14 only has INSERT on core.audit_event (not SELECT), so this reads
    # as the cluster superuser rather than through the application's own role.
    with psycopg.connect(host=root, user="postgres", dbname="postgres") as reader:
        assert counts(reader, uid) == (4, 4, 4, 4)


def test_two_process_reconstruction_reads_current_and_history(engine):
    root, _ = engine
    config = registry_config()
    source = fresh_source()
    persistence = storage(root)

    first = process(_run, config, source, persistence, {0, 1, 2, 3})
    uid, results, _ = first
    final = results[-1][2]

    status, body, read_calls = process(_read, config, source, persistence, uid)
    assert status == 200 and body == final
    # A plain read must never consult the external source either.
    assert read_calls == 0
