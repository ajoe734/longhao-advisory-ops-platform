"""UX5-LEDGER-DEV-4. Exercise the proposed DDL directly, never an application store."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from copy import deepcopy
from decimal import Decimal
import os
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import UUID, uuid4

import psycopg
from psycopg import errors, sql
from psycopg.types.json import Jsonb
import pytest

from modules.payables.domain import APPROVE, CREATE, SUBMIT, VERIFY, payable_id
from test_commands import CHECKER, MAKER, TENANT, case
from tests.modules.audit.verify_population_schema import binaries

DB = Path(__file__).resolve().parents[3] / "database"
SCHEMA = [*sorted((DB / "migrations").glob("*.sql")), DB / "proposals/ux-v5/ledger/payables.sql"]
OTHER, SECOND_CHECKER, OTHER_ONLY, DISABLED, SERVICE, WRONG_ROLE = (uuid4() for _ in range(6))


@pytest.fixture
def revisions(case):
    # Actual DEV-3 results are fixtures only. No SQL is executed by these commands.
    rows = [case.run(op).response for op in (CREATE, VERIFY, SUBMIT)]
    source = case.source
    source.voucher = source.voucher.model_copy(update={
        "version": 8, "supplier_version": 4, "cost_driver": "hours", "allocation_version": 2**32,
    })
    source.acceptance = source.acceptance.model_copy(update={"voucher_version": 8, "version": 3})
    source.policy = source.policy.model_copy(update={"approval_version": "trial-2", "tax_version": "tax-2"})
    proof = {**case.proof, "voucher_version": 8, "acceptance_version": 3}
    rows.append(case.run(VERIFY, version=3, key="correct-proof", body=proof).response)
    rows.append(case.run(SUBMIT, version=4, key="resubmit").response)
    rows.append(case.run(APPROVE, version=5).response)
    return rows


def seed():
    for tenant in (TENANT, OTHER):
        yield sql.SQL("INSERT INTO core.tenant (id,code) VALUES ({},{})").format(tenant, str(tenant))
        for actor in (MAKER.actor_id, CHECKER.actor_id, SECOND_CHECKER, OTHER_ONLY, DISABLED, SERVICE, WRONG_ROLE):
            if actor == OTHER_ONLY and tenant != OTHER:
                continue
            roles = ["finance_operator"] if actor == WRONG_ROLE else ["finance_checker"]
            if actor == MAKER.actor_id:
                roles.append("finance_operator")  # even a dual-role maker cannot approve
            yield sql.SQL("""
                INSERT INTO core.actor (tenant_id,id,subject_ref,actor_type,display_label,enabled,role_codes)
                VALUES ({},{},{},{},'synthetic',{},{})
            """).format(tenant, actor, str(actor), "service" if actor == SERVICE else "human",
                        actor != DISABLED, Jsonb(roles))


# Test statements for the two tables. Explicit expected version, no automatic retry.
def head(row):
    v = row["voucher"]
    return sql.SQL("""
        INSERT INTO finance.payable (tenant_id,id,voucher_id,supplier_id,created_by,purpose)
        VALUES ({},{},{},{},{},{})
    """).format(v["tenant_id"], row["payable_id"], v["voucher_id"], v["supplier_id"],
                row["created_by"], row["purpose"])


def cas(row):
    return sql.SQL("""
        UPDATE finance.payable SET updated_at=clock_timestamp()
        WHERE tenant_id={} AND id={} AND version={} RETURNING version
    """).format(row["voucher"]["tenant_id"], row["payable_id"], row["version"] - 1)


def revision(row):
    return sql.SQL("""
        INSERT INTO finance.payable_history
            (tenant_id,payable_id,version,status,voucher,acceptance,policy,submitted_by,approved_by)
        VALUES ({},{},{},{},{},{},{},{},{})
    """).format(row["voucher"]["tenant_id"], row["payable_id"], row["version"], row["status"],
                Jsonb(row["voucher"]), Jsonb(row["acceptance"]) if row["acceptance"] is not None else None,
                Jsonb(row["policy"]) if row["policy"] is not None else None, row["submitted_by"], row["approved_by"])


@contextmanager
def disposable():
    pg = binaries()
    if pg is None or os.geteuid() == 0:
        pytest.fail("NOT RUN: an unprivileged user and PostgreSQL 16+ (native or pgserver) are required")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="payables-") as root:
        data = Path(root) / "data"
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8",
                        "--no-locale"], check=True, env=env, capture_output=True)
        yield pg, data, env


def test_offline_migrations_and_six_revisions(revisions):
    """Single-user PostgreSQL can check DDL and the chain, never RLS or concurrent transactions."""
    steps = list(seed())
    for row in revisions:
        steps.extend([head(row) if row["version"] == 1 else cas(row), revision(row)])
    parts = [p.read_text() for p in SCHEMA] + [
        "BEGIN;\n" + ";\n".join(s.as_string() for s in steps) + ";\nCOMMIT;",
        """DO $$ BEGIN
            IF (SELECT count(*) FROM finance.payable_history) <> 6 OR NOT EXISTS (
                SELECT FROM finance.payable p JOIN finance.payable_history h
                  ON (p.tenant_id,p.id,p.version)=(h.tenant_id,h.payable_id,h.version)
                WHERE p.version=6 AND h.status='approved' AND h.voucher_version=8
            ) THEN RAISE EXCEPTION 'missing revisions'; END IF;
            RAISE NOTICE 'payable chain verified';
        END $$;""",
    ]
    script = "\n\n".join("\n".join(line for line in part.splitlines() if line.strip()) for part in parts)
    with disposable() as (pg, data, env):
        result = subprocess.run(
            [pg / "postgres", "--single", "-j", "-D", data, "-c", "log_min_messages=notice",
             "-c", "shared_memory_type=mmap", "-c", "dynamic_shared_memory_type=mmap", "postgres"],
            input=script + "\n\n", capture_output=True, text=True, env=env, check=True,
        )
        assert not re.search(r"\b(ERROR|FATAL|PANIC):", result.stderr), result.stderr
        assert "payable chain verified" in result.stderr
