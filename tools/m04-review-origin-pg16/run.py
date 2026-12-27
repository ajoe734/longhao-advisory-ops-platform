#!/usr/bin/env python3
"""Disposable PostgreSQL 16 verification runner and receipt verifier for M04 proposal 003_review_origin.

Subcommands:
  run     Execute all 8 verification stages against an EMPTY disposable PostgreSQL 16 database,
          always preserving commands.log and receipt.json (even on failure) and exiting non-zero
          on any error.
  verify  Validate receipt.json and commands.log strictly using Python stdlib only. Rejects
          wrong candidate SHA, wrong proposal file fingerprints, wrong PG major version,
          non-empty pre-run DB, missing/duplicate/reordered/failed stages, mixed run/attempt,
          incomplete assertions (all 53 distinct RO IDs including 4 PERFORM calls), broken
          fresh-connection lineage/isolation, missing advisory-lock waits in C2/C3, or
          missing/tampered logs.

Never writes database URLs or passwords to stdout, logs, or receipt.json.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Callable, TextIO

SCHEMA_VERSION = 1
TASK_ID = "UX5-M04-REVIEW-ORIGIN-PROPOSAL-20261227"
MODE = "disposable-pg16"

PROPOSAL_SQL = "database/proposals/M04/003_review_origin.sql"
PROPOSAL_TEST_SQL = "database/proposals/M04/003_review_origin_test.sql"
PROPOSAL_DOC = "database/proposals/M04/003_review_origin.md"
PROPOSAL_FILES = (PROPOSAL_SQL, PROPOSAL_TEST_SQL, PROPOSAL_DOC)

EXPECTED_MIGRATIONS = (
    "0001_domains.sql",
    "0002_isolation_indexes.sql",
    "0003_business_guards.sql",
    "0004_database_roles.sql",
    "0005_aml_cft.sql",
    "0006_compliance.sql",
    "0007_audit.sql",
    "0008_matching.sql",
    "0009_payables.sql",
    "0010_recovery_governance.sql",
)
SEED_FILE = "database/seeds/001_synthetic.sql"
BASELINE_TESTS = (
    ("database/tests/001_invariants.sql", 52),
    ("database/tests/002_rls_roles.sql", 12),
    ("database/tests/003_aml_cft.sql", 10),
)

# Exact 53 distinct RO assertion IDs (49 SELECT + 4 PERFORM: RO-23..RO-26).
# Kept independent of the SQL test file so dropped assertions are always detected.
EXPECTED_RO_IDS = (
    "RO-01",
    "RO-02",
    "RO-03a",
    "RO-03b",
    "RO-04a",
    "RO-04b",
    "RO-05",
    "RO-06",
    "RO-07a",
    "RO-07b",
    "RO-08",
    "RO-09",
    "RO-10a",
    "RO-10b",
    "RO-11",
    "RO-12",
    "RO-13",
    "RO-14a",
    "RO-14b",
    "RO-15a",
    "RO-15b",
    "RO-16a",
    "RO-16b",
    "RO-16c",
    "RO-17a",
    "RO-17b",
    "RO-17c",
    "RO-18a",
    "RO-18b",
    "RO-18c",
    "RO-18d",
    "RO-19a",
    "RO-19b",
    "RO-19c",
    "RO-19d",
    "RO-19e",
    "RO-19f",
    "RO-20a",
    "RO-20b",
    "RO-20c",
    "RO-21",
    "RO-22",
    "RO-23",
    "RO-24",
    "RO-25",
    "RO-26",
    "RO-27a",
    "RO-27b",
    "RO-27c",
    "RO-27d",
    "RO-27e",
    "RO-27f",
    "RO-27g",
)

REQUIRED_STAGES = (
    "preflight",
    "migrations_and_seed",
    "baseline_before_proposal",
    "apply_proposal",
    "baseline_after_proposal",
    "proposal_contract_tests",
    "fresh_connection_lineage_and_isolation",
    "concurrency_races_c1_c4",
)

SCOPED_DIRTY_PATHS = (
    "database",
    "tools/m04-review-origin-pg16",
    ".github/workflows/m04-review-origin-pg16.yml",
)

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")

# Synthetic fixture UUIDs matching database/proposals/M04/003_review_origin_test.sql
T1 = "a2d788c2-2287-5f87-a543-e0ad843ccea7"
T2 = "b439fa49-31bd-5745-a6ae-1a867e5f1495"
CUST1 = "37c81365-3290-5667-8091-8e32df231885"
PKG = "80b26ee1-e765-51fa-8021-3c70645d7fb3"
ACTOR_AML = "b44e574a-39b0-5d78-98f0-a91477cab96b"
LEGACY_SEED_CASE = "f7d4331c-ea80-550d-bc01-3c075521f48b"

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]
LOG_FILENAME = "commands.log"
RECEIPT_FILENAME = "receipt.json"


def _ro(number: int) -> str:
    return f"04030000-0000-5000-8000-{number:012d}"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git_output(repo_root: Path, *args: str) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        return proc.returncode, proc.stdout.strip()
    except OSError as exc:
        return 127, str(exc)


class StageError(RuntimeError):
    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class RunLogger:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._fh: TextIO = path.open("w", encoding="utf-8")

    def log(self, message: str) -> None:
        line = f"[{_utc_now()}] {message}\n"
        self._fh.write(line)
        self._fh.flush()
        sys.stdout.write(line)
        sys.stdout.flush()

    def close(self) -> str:
        self._fh.flush()
        self._fh.close()
        return _sha256_file(self._path)


def _sanitize_argv(argv: list[str]) -> list[str]:
    # Never leak values if someone ever passed something suspicious; CLI only accepts env var name.
    return ["python", "tools/m04-review-origin-pg16/run.py", *argv]


def _run_sql_file(dsn: str, path: Path, logger: RunLogger) -> tuple[list[str], str]:
    import psycopg

    sql_text = path.read_text(encoding="utf-8")
    digest = hashlib.sha256(sql_text.encode("utf-8")).hexdigest()
    notices: list[str] = []

    def collect(diag: Any) -> None:
        primary = getattr(diag, "message_primary", None) or ""
        if primary:
            notices.append(primary)

    with psycopg.connect(
        dsn,
        autocommit=True,
        connect_timeout=5,
        options="-c statement_timeout=120000 -c client_min_messages=notice",
    ) as conn:
        conn.add_notice_handler(collect)
        conn.execute(sql_text, prepare=False)
        tx_status = conn.info.transaction_status
        if tx_status != psycopg.pq.TransactionStatus.IDLE:
            raise StageError(f"{path.name}: connection left in transaction status {tx_status!r} instead of IDLE")

    assert_pass = [msg for msg in notices if msg.startswith("ASSERT-PASS: ")]
    logger.log(f"SQL OK {path.name} sha256={digest} notices={len(notices)} assert_pass={len(assert_pass)}")
    return assert_pass, digest


def _extract_ro_ids(assert_pass_notices: list[str]) -> list[str]:
    ids: list[str] = []
    for msg in assert_pass_notices:
        token = msg.removeprefix("ASSERT-PASS: ").partition(" ")[0]
        ids.append(token)
    return ids


@contextmanager
def _origin_tx(dsn: str, level: Any, *, setup: bool = False):
    import psycopg

    expected_level = level.name.lower().replace("_", " ")
    with psycopg.connect(
        dsn,
        autocommit=False,
        connect_timeout=5,
        options="-c statement_timeout=20000",
    ) as db:
        db.isolation_level = level
        actual_row = db.execute("SHOW transaction_isolation").fetchone()
        actual_level = actual_row[0].lower() if actual_row else ""
        if actual_level != expected_level:
            raise StageError(
                f"isolation level mismatch: expected {expected_level!r}, got {actual_level!r}"
            )
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (T1,))
        if not setup:
            db.execute("SET LOCAL ROLE longhao_m04")
        yield db


def _insert_origin(db: Any, child: int, parent: int | None) -> None:
    db.execute(
        "INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (%s, %s, %s)",
        (T1, _ro(child), _ro(parent) if parent is not None else None),
    )


def _fetch_edges(dsn: str, cases: tuple[int, ...]) -> list[list[str | None]]:
    import psycopg

    with _origin_tx(dsn, psycopg.IsolationLevel.READ_COMMITTED) as db:
        rows = db.execute(
            "SELECT case_id::text, parent_case_id::text FROM aml.case_review_origin "
            "WHERE tenant_id = %s AND case_id = ANY(%s::uuid[]) ORDER BY case_id",
            (T1, [_ro(c) for c in cases]),
        ).fetchall()
        db.rollback()
    return [[row[0], row[1]] for row in rows]


def _stage_preflight(
    repo_root: Path,
    expected_sha: str,
    dsn_env: str,
    receipt: dict[str, Any],
    logger: RunLogger,
) -> tuple[str, dict[str, Any]]:
    import psycopg

    if not SHA40_RE.fullmatch(expected_sha):
        raise StageError(f"invalid --expected-sha (must be 40 lowercase hex): {expected_sha!r}", exit_code=2)

    rc_head, checkout_sha = _git_output(repo_root, "rev-parse", "HEAD")
    receipt["checkout_sha"] = checkout_sha if rc_head == 0 else ""
    if rc_head != 0:
        raise StageError(f"git rev-parse HEAD failed: {checkout_sha}", exit_code=2)
    if checkout_sha != expected_sha:
        raise StageError(f"checkout SHA mismatch: expected {expected_sha}, got {checkout_sha}", exit_code=2)

    rc_status, dirty = _git_output(repo_root, "status", "--porcelain", "--", *SCOPED_DIRTY_PATHS)
    receipt["scoped_dirty"] = dirty if rc_status == 0 else f"<git-error:{rc_status}>"
    if rc_status != 0:
        raise StageError(f"git status failed: {dirty}", exit_code=2)
    if dirty:
        raise StageError(f"scoped working tree is dirty:\n{dirty}", exit_code=2)

    proposal_hashes: dict[str, str] = {}
    for rel in PROPOSAL_FILES:
        full = repo_root / rel
        if not full.is_file():
            raise StageError(f"missing proposal file: {rel}", exit_code=2)
        proposal_hashes[rel] = _sha256_file(full)
    receipt["proposal_files"] = proposal_hashes

    dsn = os.environ.get(dsn_env, "")
    if not dsn:
        raise StageError(f"environment variable {dsn_env} is empty or unset", exit_code=2)

    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as conn:
        ver_num_row = conn.execute("SHOW server_version_num").fetchone()
        ver_str_row = conn.execute("SELECT version()").fetchone()
        ver_num = int(ver_num_row[0]) if ver_num_row else 0
        ver_str = str(ver_str_row[0]) if ver_str_row else ""
        is_empty_row = conn.execute(
            "SELECT to_regclass('core.tenant') IS NULL AND to_regclass('aml.case_review_origin') IS NULL"
        ).fetchone()
        is_empty = bool(is_empty_row and is_empty_row[0])

    receipt["postgres"] = {
        "server_version_num": ver_num,
        "version": ver_str,
        "disposable_empty_before_run": is_empty,
    }
    logger.log(f"PG server_version_num={ver_num} version={ver_str!r} empty={is_empty}")

    if not (160000 <= ver_num < 170000) or not ver_str.startswith("PostgreSQL 16"):
        raise StageError(f"expected disposable PostgreSQL 16, got {ver_num} ({ver_str})", exit_code=2)
    if not is_empty:
        raise StageError(
            "refusing non-empty database: core.tenant or aml.case_review_origin already exists",
            exit_code=2,
        )

    return dsn, {
        "checkout_sha": checkout_sha,
        "scoped_dirty": "",
        "proposal_files": proposal_hashes,
        "server_version_num": ver_num,
        "version": ver_str,
        "disposable_empty_before_run": True,
    }


def _stage_migrations_and_seed(repo_root: Path, dsn: str, logger: RunLogger) -> dict[str, Any]:
    mig_dir = repo_root / "database/migrations"
    migrations = sorted(mig_dir.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    actual_names = tuple(p.name for p in migrations)
    if actual_names != EXPECTED_MIGRATIONS:
        raise StageError(
            f"unexpected migration list: expected {list(EXPECTED_MIGRATIONS)}, got {list(actual_names)}"
        )

    seed_path = repo_root / SEED_FILE
    if not seed_path.is_file():
        raise StageError(f"missing seed file: {SEED_FILE}")

    mig_records = []
    for path in migrations:
        _, digest = _run_sql_file(dsn, path, logger)
        mig_records.append(
            {"path": path.relative_to(repo_root).as_posix(), "sha256": digest, "status": "passed"}
        )

    _, seed_digest = _run_sql_file(dsn, seed_path, logger)
    seed_record = {"path": SEED_FILE, "sha256": seed_digest, "status": "passed"}
    return {"migrations": mig_records, "seed": seed_record}


def _stage_baseline(repo_root: Path, dsn: str, logger: RunLogger) -> dict[str, Any]:
    records = []
    for rel, expected_count in BASELINE_TESTS:
        path = repo_root / rel
        if not path.is_file():
            raise StageError(f"missing baseline test file: {rel}")
        notices, digest = _run_sql_file(dsn, path, logger)
        actual_count = len(notices)
        if actual_count != expected_count:
            raise StageError(
                f"{rel}: expected {expected_count} ASSERT-PASS notices, observed {actual_count}"
            )
        records.append(
            {
                "path": rel,
                "sha256": digest,
                "assertion_count": actual_count,
                "expected_count": expected_count,
                "status": "passed",
            }
        )
    return {"tests": records}


def _stage_apply_proposal(repo_root: Path, dsn: str, logger: RunLogger) -> dict[str, Any]:
    path = repo_root / PROPOSAL_SQL
    _, digest = _run_sql_file(dsn, path, logger)
    return {"path": PROPOSAL_SQL, "sha256": digest, "status": "passed"}


def _stage_proposal_contract_tests(repo_root: Path, dsn: str, logger: RunLogger) -> dict[str, Any]:
    path = repo_root / PROPOSAL_TEST_SQL
    notices, digest = _run_sql_file(dsn, path, logger)
    passed_ids = _extract_ro_ids(notices)
    expected_set = set(EXPECTED_RO_IDS)
    actual_set = set(passed_ids)
    if len(passed_ids) != len(EXPECTED_RO_IDS) or len(actual_set) != len(EXPECTED_RO_IDS):
        missing = sorted(expected_set - actual_set)
        extra = sorted(actual_set - expected_set)
        duplicates = sorted({rid for rid in passed_ids if passed_ids.count(rid) > 1})
        raise StageError(
            f"{PROPOSAL_TEST_SQL}: expected {len(EXPECTED_RO_IDS)} distinct assertions, "
            f"got total={len(passed_ids)} unique={len(actual_set)} "
            f"missing={missing} extra={extra} duplicates={duplicates}"
        )
    if actual_set != expected_set:
        raise StageError(
            f"{PROPOSAL_TEST_SQL}: assertion ID mismatch missing={sorted(expected_set - actual_set)} "
            f"extra={sorted(actual_set - expected_set)}"
        )
    logger.log(f"ASSERT-PASS-SET OK count={len(passed_ids)} (includes PERFORM RO-23..RO-26)")
    return {
        "path": PROPOSAL_TEST_SQL,
        "sha256": digest,
        "assertion_count": len(passed_ids),
        "passed_ids": sorted(passed_ids),
        "ro23_26_scope": "sql_simulation_only",
    }


def _stage_fresh_connection(dsn: str, logger: RunLogger) -> dict[str, Any]:
    import psycopg

    expected_referrals = [(_ro(11), _ro(101)), (_ro(12), _ro(201))]
    expected_edges = [
        (_ro(101), None),
        (_ro(102), _ro(101)),
        (_ro(103), _ro(102)),
        (_ro(104), _ro(103)),
        (_ro(201), None),
        (_ro(202), _ro(201)),
    ]

    with _origin_tx(dsn, psycopg.IsolationLevel.READ_COMMITTED) as db:
        referrals = db.execute(
            "SELECT original_payment_id::text, case_id::text FROM aml.case_payment_referral "
            "WHERE tenant_id = %s AND application_id = %s ORDER BY original_payment_id",
            (T1, _ro(1)),
        ).fetchall()
        if referrals != expected_referrals:
            raise StageError(
                f"FRESH-CHECK-FAIL: payment referrals mismatch expected={expected_referrals} actual={referrals}"
            )

        edges = db.execute(
            "SELECT o.case_id::text, o.parent_case_id::text FROM aml.case_review_origin o "
            "JOIN aml.case_file c ON (c.tenant_id, c.id) = (o.tenant_id, o.case_id) "
            "WHERE o.tenant_id = %s AND c.application_id = %s ORDER BY o.case_id",
            (T1, _ro(1)),
        ).fetchall()
        if edges != expected_edges:
            raise StageError(
                f"FRESH-CHECK-FAIL: app_ro_1 edge set mismatch expected={expected_edges} actual={edges}"
            )

        roots_out: dict[str, tuple[str, int]] = {}
        for label, leaf, exp_root, exp_depth in (
            ("pay_a", 104, 101, 3),
            ("pay_b", 202, 201, 1),
        ):
            roots = db.execute(
                "WITH RECURSIVE lineage(node, parent, depth) AS ("
                "  SELECT case_id, parent_case_id, 0 FROM aml.case_review_origin "
                "   WHERE tenant_id = %s AND case_id = %s "
                "  UNION ALL "
                "  SELECT o.case_id, o.parent_case_id, l.depth + 1 "
                "    FROM lineage l JOIN aml.case_review_origin o "
                "      ON o.tenant_id = %s AND o.case_id = l.parent"
                ") SELECT node::text, depth FROM lineage WHERE parent IS NULL",
                (T1, _ro(leaf), T1),
            ).fetchall()
            if roots != [(_ro(exp_root), exp_depth)]:
                raise StageError(
                    f"FRESH-CHECK-FAIL: {label} lineage mismatch expected=[({_ro(exp_root)}, {exp_depth})] actual={roots}"
                )
            roots_out[label] = (roots[0][0], int(roots[0][1]))

        legacy_rows = db.execute(
            "SELECT o.case_id FROM aml.case_file c "
            "LEFT JOIN aml.case_review_origin o ON (o.tenant_id, o.case_id) = (c.tenant_id, c.id) "
            "WHERE c.tenant_id = %s AND c.id = %s",
            (T1, LEGACY_SEED_CASE),
        ).fetchall()
        if legacy_rows != [(None,)]:
            raise StageError(
                f"FRESH-CHECK-FAIL: legacy seed case must exist without origin row, got {legacy_rows}"
            )

        db.execute("SELECT set_config('app.tenant_id', %s, true)", (T2,))
        t2_count = int(db.execute("SELECT count(*) FROM aml.case_review_origin").fetchone()[0])
        if t2_count != 0:
            raise StageError(f"FRESH-CHECK-FAIL: T2 tenant isolation leaked {t2_count} rows")

        db.execute("SELECT set_config('app.tenant_id', '', true)")
        empty_count = int(db.execute("SELECT count(*) FROM aml.case_review_origin").fetchone()[0])
        if empty_count != 0:
            raise StageError(f"FRESH-CHECK-FAIL: empty tenant context leaked {empty_count} rows")

        db.rollback()

    logger.log(
        "FRESH-CHECK-PASS: pay_a(depth=3->case_a), pay_b(depth=1->case_b), "
        "exact 6 edges, legacy unknown, T2/empty isolated"
    )
    return {
        "fresh_connection": True,
        "role": "longhao_m04",
        "isolation_level": "read committed",
        "pay_a_root": roots_out["pay_a"][0],
        "pay_a_depth": roots_out["pay_a"][1],
        "pay_b_root": roots_out["pay_b"][0],
        "pay_b_depth": roots_out["pay_b"][1],
        "exact_edge_count": len(edges),
        "edges": [[c, p] for c, p in edges],
        "legacy_unknown": True,
        "t2_visible_count": t2_count,
        "empty_tenant_visible_count": empty_count,
    }


def _seed_concurrency_fixture(dsn: str) -> None:
    import psycopg

    with _origin_tx(dsn, psycopg.IsolationLevel.READ_COMMITTED, setup=True) as db:
        db.execute(
            "INSERT INTO customer.application ("
            "  tenant_id, id, customer_id, service_code, status, "
            "  package_version_id, service_selections, intent"
            ") VALUES ("
            "  %s, %s, %s, 'RESEARCH_ACCESS', 'accepted', %s, "
            "  '[{\"service_code\":\"RESEARCH_ACCESS\",\"quote_version\":\"SYNTHETIC\",\"currency\":\"TWD\"}]'::jsonb, "
            "  'new'"
            ")",
            (T1, _ro(2), CUST1, PKG),
        )
        db.execute("SET LOCAL ROLE longhao_m04")
        for case_num in (1101, 1102, 1201, 1202, 1301, 1302, 1303, 1401, 1402):
            db.execute(
                "INSERT INTO aml.case_file ("
                "  tenant_id, id, customer_id, application_id, screening_id, "
                "  status, owner_actor_id, risk_level"
                ") VALUES (%s, %s, %s, %s, NULL, 'open', %s, 'standard')",
                (T1, _ro(case_num), CUST1, _ro(2), ACTOR_AML),
            )
        _insert_origin(db, 1301, None)
        db.commit()


def _wait_for_advisory_blocker(dsn: str, waiter_pid: int, blocker_pid: int, pending: Any) -> None:
    import psycopg

    deadline = time.monotonic() + 10.0
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as obs:
        while time.monotonic() < deadline:
            if pending.done():
                pending.result()
                raise StageError("second insert finished before first transaction released its advisory lock")
            row = obs.execute(
                "SELECT 1 FROM pg_locks "
                "WHERE pid = %s AND locktype = 'advisory' AND NOT granted "
                "AND %s = ANY(pg_blocking_pids(pid))",
                (waiter_pid, blocker_pid),
            ).fetchone()
            if row:
                return
            time.sleep(0.05)
    raise StageError(
        f"timed out waiting for pid={waiter_pid} to block on advisory lock held by pid={blocker_pid}"
    )


def _race_read_committed(
    dsn: str,
    first: tuple[int, int | None],
    second: tuple[int, int | None],
    *,
    expect_cycle: bool,
) -> dict[str, Any]:
    import psycopg

    left_committed = False
    with (
        _origin_tx(dsn, psycopg.IsolationLevel.READ_COMMITTED) as left,
        _origin_tx(dsn, psycopg.IsolationLevel.READ_COMMITTED) as right,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        blocker_pid = left.info.backend_pid
        waiter_pid = right.info.backend_pid
        _insert_origin(left, first[0], first[1])
        pending = pool.submit(_insert_origin, right, second[0], second[1])
        try:
            _wait_for_advisory_blocker(dsn, waiter_pid, blocker_pid, pending)
            left.commit()
            left_committed = True
        finally:
            if not left_committed:
                left.rollback()

        if expect_cycle:
            try:
                pending.result(timeout=10.0)
            except psycopg.Error as exc:
                right.rollback()
                if exc.sqlstate != "23514" or "cyclic review origin" not in str(exc):
                    raise StageError(
                        f"C2 expected SQLSTATE 23514 'cyclic review origin', got {exc.sqlstate} {exc}"
                    ) from exc
                return {
                    "advisory_lock_wait_observed": True,
                    "t2_sqlstate": exc.sqlstate,
                    "t2_message_matched": True,
                    "t2_committed": False,
                }
            right.rollback()
            raise StageError("C2 expected cyclic review origin rejection, but second insert succeeded")

        try:
            pending.result(timeout=10.0)
            right.commit()
        except Exception:
            right.rollback()
            raise
        return {
            "advisory_lock_wait_observed": True,
            "t2_sqlstate": None,
            "t2_committed": True,
        }


def _stage_concurrency_races(dsn: str, logger: RunLogger) -> dict[str, Any]:
    import psycopg

    _seed_concurrency_fixture(dsn)
    cases: dict[str, Any] = {}

    # C1: REPEATABLE READ vs REPEATABLE READ reverse edges both rejected with 25000.
    c1_sqlstates: list[str] = []
    with (
        _origin_tx(dsn, psycopg.IsolationLevel.REPEATABLE_READ) as left,
        _origin_tx(dsn, psycopg.IsolationLevel.REPEATABLE_READ) as right,
    ):
        for db in (left, right):
            db.execute("SELECT count(*) FROM aml.case_review_origin").fetchone()
        for label, db, child, parent in (("T1", left, 1101, 1102), ("T2", right, 1102, 1101)):
            try:
                _insert_origin(db, child, parent)
            except psycopg.Error as exc:
                if exc.sqlstate != "25000" or "READ COMMITTED" not in str(exc):
                    db.rollback()
                    raise StageError(f"C1 {label}: expected 25000 READ COMMITTED, got {exc.sqlstate} {exc}") from exc
                c1_sqlstates.append(exc.sqlstate)
                db.rollback()
            else:
                db.rollback()
                raise StageError(f"C1 {label}: expected SQLSTATE 25000 rejection")
    c1_edges = _fetch_edges(dsn, (1101, 1102))
    if c1_edges != []:
        raise StageError(f"C1 must leave zero rows, got {c1_edges}")
    cases["C1"] = {
        "passed": True,
        "isolation_levels": ["repeatable read", "repeatable read"],
        "t1_sqlstate": c1_sqlstates[0],
        "t2_sqlstate": c1_sqlstates[1],
        "edges": c1_edges,
    }
    logger.log("CONC-PASS: C1 REPEATABLE READ reverse edges both rejected (25000)")

    # C2: READ COMMITTED concurrent reverse edge A->B vs B->A with advisory lock wait observation.
    c2_res = _race_read_committed(dsn, (1201, 1202), (1202, 1201), expect_cycle=True)
    c2_edges = _fetch_edges(dsn, (1201, 1202))
    expected_c2 = [[_ro(1201), _ro(1202)]]
    if c2_edges != expected_c2:
        raise StageError(f"C2 edges mismatch expected={expected_c2} actual={c2_edges}")
    cases["C2"] = {
        "passed": True,
        "isolation_levels": ["read committed", "read committed"],
        **c2_res,
        "edges": c2_edges,
    }
    logger.log("CONC-PASS: C2 READ COMMITTED concurrent reverse edge rejected (23514) after advisory wait")

    # C3: READ COMMITTED concurrent normal chain preserved (1303->1302->1301->NULL).
    c3_res = _race_read_committed(dsn, (1302, 1301), (1303, 1302), expect_cycle=False)
    c3_edges = _fetch_edges(dsn, (1301, 1302, 1303))
    expected_c3 = [
        [_ro(1301), None],
        [_ro(1302), _ro(1301)],
        [_ro(1303), _ro(1302)],
    ]
    if c3_edges != expected_c3:
        raise StageError(f"C3 edges mismatch expected={expected_c3} actual={c3_edges}")
    cases["C3"] = {
        "passed": True,
        "isolation_levels": ["read committed", "read committed"],
        **c3_res,
        "edges": c3_edges,
    }
    logger.log("CONC-PASS: C3 READ COMMITTED concurrent normal chain preserved after advisory wait")

    # C4: Mixed isolation READ COMMITTED vs SERIALIZABLE reverse edge rejected with 25000.
    with _origin_tx(dsn, psycopg.IsolationLevel.SERIALIZABLE) as right:
        right.execute("SELECT count(*) FROM aml.case_review_origin").fetchone()
        with _origin_tx(dsn, psycopg.IsolationLevel.READ_COMMITTED) as left:
            _insert_origin(left, 1401, 1402)
            left.commit()
        try:
            _insert_origin(right, 1402, 1401)
        except psycopg.Error as exc:
            if exc.sqlstate != "25000" or "READ COMMITTED" not in str(exc):
                right.rollback()
                raise StageError(f"C4 T2: expected 25000 READ COMMITTED, got {exc.sqlstate} {exc}") from exc
            c4_sqlstate = exc.sqlstate
            right.rollback()
        else:
            right.rollback()
            raise StageError("C4 T2: expected SQLSTATE 25000 rejection")
    c4_edges = _fetch_edges(dsn, (1401, 1402))
    expected_c4 = [[_ro(1401), _ro(1402)]]
    if c4_edges != expected_c4:
        raise StageError(f"C4 edges mismatch expected={expected_c4} actual={c4_edges}")
    cases["C4"] = {
        "passed": True,
        "isolation_levels": ["read committed", "serializable"],
        "t2_sqlstate": c4_sqlstate,
        "edges": c4_edges,
    }
    logger.log("CONC-PASS: C4 mixed READ COMMITTED vs SERIALIZABLE reverse edge rejected (25000)")

    return {"cases": cases}


def _execute_stage(
    receipt: dict[str, Any],
    logger: RunLogger,
    name: str,
    command: str,
    fn: Callable[[], Any],
) -> Any:
    started = _utc_now()
    logger.log(f"STAGE START {name}: {command}")
    record: dict[str, Any] = {
        "name": name,
        "run_id": receipt["run_id"],
        "run_attempt": receipt["run_attempt"],
        "candidate_sha": receipt["candidate_sha"],
        "command": command,
        "status": "failed",
        "exit_code": 1,
        "started_at": started,
        "finished_at": None,
        "details": None,
        "error": None,
    }
    try:
        result = fn()
        record["status"] = "passed"
        record["exit_code"] = 0
        record["details"] = result
        logger.log(f"STAGE PASS {name}")
        return result
    except StageError as exc:
        record["exit_code"] = exc.exit_code or 1
        record["error"] = str(exc)
        logger.log(f"STAGE FAIL {name} exit={record['exit_code']}: {exc}")
        raise
    except Exception as exc:
        record["exit_code"] = 1
        record["error"] = f"{type(exc).__name__}: {exc}"
        logger.log(f"STAGE FAIL {name} exit=1: {record['error']}")
        raise
    finally:
        record["finished_at"] = _utc_now()
        receipt["stages"].append(record)


def cmd_run(args: argparse.Namespace) -> int:
    repo_root = args.repo_root.resolve()
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / LOG_FILENAME
    receipt_path = out_dir / RECEIPT_FILENAME

    receipt: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "task_id": TASK_ID,
        "mode": MODE,
        "candidate_sha": args.expected_sha,
        "checkout_sha": "",
        "scoped_dirty": "",
        "run_id": args.run_id,
        "run_attempt": args.attempt,
        "dsn_env": args.dsn_env,
        "proposal_files": {},
        "postgres": {
            "server_version_num": None,
            "version": None,
            "disposable_empty_before_run": False,
        },
        "command": _sanitize_argv(sys.argv[1:]),
        "started_at": _utc_now(),
        "finished_at": None,
        "stages": [],
        "status": "failed",
        "exit_code": 1,
        "fatal": None,
        "log_file": LOG_FILENAME,
        "log_sha256": None,
    }

    logger = RunLogger(log_path)
    exit_code = 1
    try:
        if not args.run_id.strip():
            raise StageError("--run-id must be non-empty", exit_code=2)
        if not args.attempt.strip():
            raise StageError("--attempt must be non-empty", exit_code=2)

        dsn_holder: list[str] = []

        def run_preflight() -> dict[str, Any]:
            dsn, details = _stage_preflight(repo_root, args.expected_sha, args.dsn_env, receipt, logger)
            dsn_holder.append(dsn)
            return details

        _execute_stage(
            receipt,
            logger,
            "preflight",
            f"preflight(sha={args.expected_sha}, dsn_env={args.dsn_env}, pg16+empty)",
            run_preflight,
        )
        dsn = dsn_holder[0]

        _execute_stage(
            receipt,
            logger,
            "migrations_and_seed",
            "execute database/migrations/0001..0010 + database/seeds/001_synthetic.sql",
            lambda: _stage_migrations_and_seed(repo_root, dsn, logger),
        )
        _execute_stage(
            receipt,
            logger,
            "baseline_before_proposal",
            "execute database/tests/001..003 (expect 52/12/10 ASSERT-PASS)",
            lambda: _stage_baseline(repo_root, dsn, logger),
        )
        _execute_stage(
            receipt,
            logger,
            "apply_proposal",
            f"execute {PROPOSAL_SQL}",
            lambda: _stage_apply_proposal(repo_root, dsn, logger),
        )
        _execute_stage(
            receipt,
            logger,
            "baseline_after_proposal",
            "execute database/tests/001..003 (expect 52/12/10 ASSERT-PASS)",
            lambda: _stage_baseline(repo_root, dsn, logger),
        )
        _execute_stage(
            receipt,
            logger,
            "proposal_contract_tests",
            f"execute {PROPOSAL_TEST_SQL} (expect 53 distinct RO IDs incl. 4 PERFORM)",
            lambda: _stage_proposal_contract_tests(repo_root, dsn, logger),
        )
        _execute_stage(
            receipt,
            logger,
            "fresh_connection_lineage_and_isolation",
            "fresh READ COMMITTED connection as longhao_m04: referrals, 6 edges, roots, legacy, T2/empty",
            lambda: _stage_fresh_connection(dsn, logger),
        )
        _execute_stage(
            receipt,
            logger,
            "concurrency_races_c1_c4",
            "dual-connection races C1..C4 with SHOW transaction_isolation & pg_locks/pg_blocking_pids",
            lambda: _stage_concurrency_races(dsn, logger),
        )

        receipt["status"] = "passed"
        receipt["exit_code"] = 0
        receipt["fatal"] = None
        exit_code = 0
        logger.log(f"RUN PASS candidate={args.expected_sha} run={args.run_id} attempt={args.attempt}")
    except StageError as exc:
        exit_code = exc.exit_code or 1
        receipt["status"] = "failed"
        receipt["exit_code"] = exit_code
        receipt["fatal"] = str(exc)
        logger.log(f"RUN FAIL exit={exit_code}: {exc}")
    except Exception as exc:
        exit_code = 1
        receipt["status"] = "failed"
        receipt["exit_code"] = 1
        receipt["fatal"] = f"{type(exc).__name__}: {exc}"
        logger.log(f"RUN FAIL exit=1: {receipt['fatal']}")
    finally:
        receipt["finished_at"] = _utc_now()
        try:
            receipt["log_sha256"] = logger.close()
        except Exception:
            receipt["log_sha256"] = None
        receipt_path.write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return exit_code


def _verify_baseline_details(stage_name: str, details: Any, problems: list[str]) -> None:
    if not isinstance(details, dict):
        problems.append(f"stage {stage_name}: details must be an object")
        return
    tests = details.get("tests")
    if not isinstance(tests, list) or len(tests) != len(BASELINE_TESTS):
        problems.append(f"stage {stage_name}: expected {len(BASELINE_TESTS)} baseline tests")
        return
    for item, (exp_path, exp_count) in zip(tests, BASELINE_TESTS):
        if not isinstance(item, dict):
            problems.append(f"stage {stage_name}: invalid baseline record for {exp_path}")
            continue
        if item.get("path") != exp_path:
            problems.append(f"stage {stage_name}: expected path {exp_path!r}, got {item.get('path')!r}")
        if item.get("status") != "passed":
            problems.append(f"stage {stage_name}: {exp_path} status is {item.get('status')!r}")
        if item.get("expected_count") != exp_count or item.get("assertion_count") != exp_count:
            problems.append(
                f"stage {stage_name}: {exp_path} expected {exp_count} assertions, "
                f"got actual={item.get('assertion_count')!r} expected={item.get('expected_count')!r}"
            )
        if not SHA64_RE.fullmatch(str(item.get("sha256", ""))):
            problems.append(f"stage {stage_name}: {exp_path} missing valid sha256")


def verify_evidence(
    evidence_dir: Path,
    expected_sha: str,
    expected_run_id: str,
    expected_attempt: str,
    repo_root: Path,
) -> tuple[list[str], dict[str, Any] | None]:
    problems: list[str] = []
    if not SHA40_RE.fullmatch(expected_sha):
        return [f"expected_sha must be a 40-char lowercase hex SHA, got {expected_sha!r}"], None

    receipt_path = evidence_dir / RECEIPT_FILENAME
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"receipt: cannot read {receipt_path}: {exc}"], None
    if not isinstance(receipt, dict):
        return ["receipt: root JSON value must be an object"], None

    def expect(field: str, actual: Any, expected: Any) -> None:
        if actual != expected:
            problems.append(f"{field}: expected {expected!r}, got {actual!r}")

    expect("schema", receipt.get("schema"), SCHEMA_VERSION)
    expect("task_id", receipt.get("task_id"), TASK_ID)
    expect("mode", receipt.get("mode"), MODE)
    expect("status", receipt.get("status"), "passed")
    expect("exit_code", receipt.get("exit_code"), 0)
    expect("fatal", receipt.get("fatal"), None)
    expect("candidate_sha", receipt.get("candidate_sha"), expected_sha)
    expect("checkout_sha", receipt.get("checkout_sha"), expected_sha)
    expect("scoped_dirty", receipt.get("scoped_dirty"), "")
    expect("run_id", receipt.get("run_id"), expected_run_id)
    expect("run_attempt", receipt.get("run_attempt"), expected_attempt)

    # Proposal file fingerprints must match all 3 files on disk under repo_root.
    recorded_proposals = receipt.get("proposal_files")
    if not isinstance(recorded_proposals, dict):
        problems.append("proposal_files: must be an object")
        recorded_proposals = {}
    if set(recorded_proposals.keys()) != set(PROPOSAL_FILES):
        problems.append(
            f"proposal_files: expected exact keys {list(PROPOSAL_FILES)}, "
            f"got {sorted(recorded_proposals.keys())}"
        )
    for rel in PROPOSAL_FILES:
        disk_path = repo_root / rel
        if not disk_path.is_file():
            problems.append(f"proposal_files: missing on disk {rel}")
            continue
        actual_hash = _sha256_file(disk_path)
        if recorded_proposals.get(rel) != actual_hash:
            problems.append(
                f"proposal_files[{rel}]: expected {actual_hash!r}, got {recorded_proposals.get(rel)!r}"
            )

    # PostgreSQL 16 version and empty disposable DB check.
    pg = receipt.get("postgres")
    if not isinstance(pg, dict):
        problems.append("postgres: must be an object")
    else:
        ver_num = pg.get("server_version_num")
        if not isinstance(ver_num, int) or isinstance(ver_num, bool) or not (160000 <= ver_num < 170000):
            problems.append(f"postgres.server_version_num: expected PG16 (160000..169999), got {ver_num!r}")
        ver_str = pg.get("version")
        if not isinstance(ver_str, str) or not ver_str.startswith("PostgreSQL 16"):
            problems.append(f"postgres.version: expected string starting with 'PostgreSQL 16', got {ver_str!r}")
        if pg.get("disposable_empty_before_run") is not True:
            problems.append("postgres.disposable_empty_before_run: must be True")

    # Log integrity check (no path traversal, non-empty, matching sha256).
    log_file = receipt.get("log_file")
    if log_file != LOG_FILENAME or Path(str(log_file)).name != str(log_file):
        problems.append(f"log_file: expected {LOG_FILENAME!r}, got {log_file!r}")
    else:
        log_path = evidence_dir / log_file
        if not log_path.is_file():
            problems.append(f"log_file: missing {log_file}")
        else:
            raw_log = log_path.read_bytes()
            if not raw_log:
                problems.append(f"log_file: {log_file} is empty")
            actual_log_hash = hashlib.sha256(raw_log).hexdigest()
            if receipt.get("log_sha256") != actual_log_hash:
                problems.append(
                    f"log_sha256: expected {actual_log_hash!r}, got {receipt.get('log_sha256')!r}"
                )

    # Stages: exact list, exact order, no duplicates, all passed, matching run/attempt/sha.
    stages = receipt.get("stages")
    if not isinstance(stages, list):
        problems.append("stages: must be a list")
        return problems, receipt

    stage_names = [s.get("name") if isinstance(s, dict) else None for s in stages]
    if stage_names != list(REQUIRED_STAGES):
        missing = [n for n in REQUIRED_STAGES if n not in stage_names]
        extra = [n for n in stage_names if n not in REQUIRED_STAGES]
        dups = sorted({n for n in stage_names if isinstance(n, str) and stage_names.count(n) > 1})
        problems.append(
            f"stages: expected exact order {list(REQUIRED_STAGES)}, got {stage_names} "
            f"(missing={missing}, extra={extra}, duplicates={dups})"
        )

    by_name: dict[str, dict[str, Any]] = {}
    for stage in stages:
        if not isinstance(stage, dict):
            problems.append("stages: entry must be an object")
            continue
        name = str(stage.get("name"))
        if name not in by_name:
            by_name[name] = stage
        if stage.get("status") != "passed":
            problems.append(f"stage {name}: status is {stage.get('status')!r}")
        if stage.get("exit_code") != 0:
            problems.append(f"stage {name}: exit_code is {stage.get('exit_code')!r}")
        if stage.get("error") is not None:
            problems.append(f"stage {name}: error is {stage.get('error')!r}")
        if not stage.get("command"):
            problems.append(f"stage {name}: command is missing")
        if stage.get("run_id") != expected_run_id:
            problems.append(f"stage {name}: run_id mismatch expected {expected_run_id!r}, got {stage.get('run_id')!r}")
        if stage.get("run_attempt") != expected_attempt:
            problems.append(
                f"stage {name}: run_attempt mismatch expected {expected_attempt!r}, got {stage.get('run_attempt')!r}"
            )
        if stage.get("candidate_sha") != expected_sha:
            problems.append(
                f"stage {name}: candidate_sha mismatch expected {expected_sha!r}, got {stage.get('candidate_sha')!r}"
            )

    # Deep stage payload checks.
    if "migrations_and_seed" in by_name:
        details = by_name["migrations_and_seed"].get("details")
        if not isinstance(details, dict):
            problems.append("stage migrations_and_seed: details must be an object")
        else:
            migs = details.get("migrations")
            exp_mig_paths = [f"database/migrations/{name}" for name in EXPECTED_MIGRATIONS]
            if not isinstance(migs, list) or [m.get("path") for m in migs if isinstance(m, dict)] != exp_mig_paths:
                problems.append("stage migrations_and_seed: migrations list must match exact 0001..0010")
            elif not all(m.get("status") == "passed" and SHA64_RE.fullmatch(str(m.get("sha256", ""))) for m in migs):
                problems.append("stage migrations_and_seed: every migration must be passed with valid sha256")
            seed = details.get("seed")
            if (
                not isinstance(seed, dict)
                or seed.get("path") != SEED_FILE
                or seed.get("status") != "passed"
                or not SHA64_RE.fullmatch(str(seed.get("sha256", "")))
            ):
                problems.append(f"stage migrations_and_seed: seed must be {SEED_FILE} passed with valid sha256")

    for bname in ("baseline_before_proposal", "baseline_after_proposal"):
        if bname in by_name:
            _verify_baseline_details(bname, by_name[bname].get("details"), problems)

    if "apply_proposal" in by_name:
        details = by_name["apply_proposal"].get("details")
        if not isinstance(details, dict):
            problems.append("stage apply_proposal: details must be an object")
        else:
            if details.get("path") != PROPOSAL_SQL:
                problems.append(f"stage apply_proposal: path must be {PROPOSAL_SQL!r}")
            if details.get("sha256") != recorded_proposals.get(PROPOSAL_SQL):
                problems.append("stage apply_proposal: sha256 does not match proposal_files")

    if "proposal_contract_tests" in by_name:
        details = by_name["proposal_contract_tests"].get("details")
        if not isinstance(details, dict):
            problems.append("stage proposal_contract_tests: details must be an object")
        else:
            if details.get("path") != PROPOSAL_TEST_SQL:
                problems.append(f"stage proposal_contract_tests: path must be {PROPOSAL_TEST_SQL!r}")
            if details.get("sha256") != recorded_proposals.get(PROPOSAL_TEST_SQL):
                problems.append("stage proposal_contract_tests: sha256 does not match proposal_files")
            passed_ids = details.get("passed_ids")
            if not isinstance(passed_ids, list):
                problems.append("stage proposal_contract_tests: passed_ids must be a list")
            elif (
                details.get("assertion_count") != len(EXPECTED_RO_IDS)
                or len(passed_ids) != len(EXPECTED_RO_IDS)
                or len(set(passed_ids)) != len(EXPECTED_RO_IDS)
                or set(passed_ids) != set(EXPECTED_RO_IDS)
            ):
                missing = sorted(set(EXPECTED_RO_IDS) - set(passed_ids))
                extra = sorted(set(passed_ids) - set(EXPECTED_RO_IDS))
                problems.append(
                    f"stage proposal_contract_tests: expected exact 53 distinct RO IDs "
                    f"(count={details.get('assertion_count')!r}, missing={missing}, extra={extra})"
                )
            if details.get("ro23_26_scope") != "sql_simulation_only":
                problems.append("stage proposal_contract_tests: ro23_26_scope must be 'sql_simulation_only'")

    if "fresh_connection_lineage_and_isolation" in by_name:
        details = by_name["fresh_connection_lineage_and_isolation"].get("details")
        if not isinstance(details, dict):
            problems.append("stage fresh_connection_lineage_and_isolation: details must be an object")
        else:
            checks = (
                ("fresh_connection", True),
                ("role", "longhao_m04"),
                ("isolation_level", "read committed"),
                ("pay_a_root", _ro(101)),
                ("pay_a_depth", 3),
                ("pay_b_root", _ro(201)),
                ("pay_b_depth", 1),
                ("exact_edge_count", 6),
                ("legacy_unknown", True),
                ("t2_visible_count", 0),
                ("empty_tenant_visible_count", 0),
            )
            for key, exp in checks:
                if details.get(key) != exp:
                    problems.append(
                        f"stage fresh_connection_lineage_and_isolation: {key} expected {exp!r}, got {details.get(key)!r}"
                    )
            expected_edges = [
                [_ro(101), None],
                [_ro(102), _ro(101)],
                [_ro(103), _ro(102)],
                [_ro(104), _ro(103)],
                [_ro(201), None],
                [_ro(202), _ro(201)],
            ]
            if details.get("edges") != expected_edges:
                problems.append(
                    "stage fresh_connection_lineage_and_isolation: edges do not match expected 6 edges"
                )

    if "concurrency_races_c1_c4" in by_name:
        details = by_name["concurrency_races_c1_c4"].get("details")
        cases = details.get("cases") if isinstance(details, dict) else None
        if not isinstance(cases, dict) or set(cases.keys()) != {"C1", "C2", "C3", "C4"}:
            problems.append("stage concurrency_races_c1_c4: cases must contain exact keys C1..C4")
        else:
            for cname in ("C1", "C2", "C3", "C4"):
                if not isinstance(cases.get(cname), dict) or cases[cname].get("passed") is not True:
                    problems.append(f"stage concurrency_races_c1_c4: {cname} did not pass")
            c1 = cases.get("C1") if isinstance(cases.get("C1"), dict) else {}
            if c1.get("t1_sqlstate") != "25000" or c1.get("t2_sqlstate") != "25000" or c1.get("edges") != []:
                problems.append("stage concurrency_races_c1_c4: C1 must reject both with 25000 and leave []")
            c2 = cases.get("C2") if isinstance(cases.get("C2"), dict) else {}
            if (
                c2.get("advisory_lock_wait_observed") is not True
                or c2.get("t2_sqlstate") != "23514"
                or c2.get("t2_committed") is not False
                or c2.get("edges") != [[_ro(1201), _ro(1202)]]
            ):
                problems.append(
                    "stage concurrency_races_c1_c4: C2 must observe advisory lock wait, reject 23514, keep 1201->1202"
                )
            c3 = cases.get("C3") if isinstance(cases.get("C3"), dict) else {}
            if (
                c3.get("advisory_lock_wait_observed") is not True
                or c3.get("t2_committed") is not True
                or c3.get("edges")
                != [[_ro(1301), None], [_ro(1302), _ro(1301)], [_ro(1303), _ro(1302)]]
            ):
                problems.append(
                    "stage concurrency_races_c1_c4: C3 must observe advisory lock wait and keep 3-node chain"
                )
            c4 = cases.get("C4") if isinstance(cases.get("C4"), dict) else {}
            if c4.get("t2_sqlstate") != "25000" or c4.get("edges") != [[_ro(1401), _ro(1402)]]:
                problems.append("stage concurrency_races_c1_c4: C4 must reject 25000 and keep 1401->1402")

    return problems, receipt


def cmd_verify(args: argparse.Namespace) -> int:
    evidence_dir = args.evidence_dir.resolve()
    repo_root = args.repo_root.resolve()
    problems, receipt = verify_evidence(
        evidence_dir=evidence_dir,
        expected_sha=args.expected_sha,
        expected_run_id=args.run_id,
        expected_attempt=args.attempt,
        repo_root=repo_root,
    )
    if problems:
        for problem in problems:
            print(f"FAIL: {problem}")
        return 1

    assert receipt is not None
    receipt_digest = _sha256_file(evidence_dir / RECEIPT_FILENAME)
    pg = receipt["postgres"]
    print(
        f"PASS {TASK_ID} candidate={receipt['candidate_sha']} "
        f"run={receipt['run_id']} attempt={receipt['run_attempt']} "
        f"pg={pg['server_version_num']} stages={len(receipt['stages'])}/{len(REQUIRED_STAGES)} "
        f"ro_assertions={len(EXPECTED_RO_IDS)} "
        f"receipt_sha256={receipt_digest} log_sha256={receipt['log_sha256']}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_run = sub.add_parser("run", help="Run all 8 verification stages against an empty disposable PG16 DB")
    p_run.add_argument("--dsn-env", default="LONGHAO_TEST_DATABASE_URL")
    p_run.add_argument("--expected-sha", required=True)
    p_run.add_argument("--run-id", required=True)
    p_run.add_argument("--attempt", required=True)
    p_run.add_argument("--out-dir", type=Path, required=True)
    p_run.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)

    p_verify = sub.add_parser("verify", help="Verify receipt.json and commands.log strictly")
    p_verify.add_argument("--evidence-dir", type=Path, required=True)
    p_verify.add_argument("--expected-sha", required=True)
    p_verify.add_argument("--run-id", required=True)
    p_verify.add_argument("--attempt", required=True)
    p_verify.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.subcommand == "run":
        return cmd_run(args)
    if args.subcommand == "verify":
        return cmd_verify(args)
    raise AssertionError(f"unexpected subcommand: {args.subcommand}")


if __name__ == "__main__":
    sys.exit(main())
