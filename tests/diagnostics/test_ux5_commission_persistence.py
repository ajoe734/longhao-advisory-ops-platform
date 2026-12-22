"""UX5-BONUS-DEV-6: M12 commission PostgreSQL persistence and constraint diagnostics.

Disposable PostgreSQL 16+ only (pgserver, falling back to native initdb/pg_ctl).
Never reads external DSN environment variables or touches production services.
Uses synthetic identities and data only.

NOTE: .github/workflows/ci.yml does NOT currently select tests/diagnostics/.
See tests/diagnostics/ux5-commission-persistence.md for reproducible commands.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

from pglast import parse_sql
import psycopg
from psycopg import errors, sql
from psycopg.conninfo import make_conninfo
import pytest

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "database"
MIGRATIONS = sorted((DB / "migrations").glob("[0-9][0-9][0-9][0-9]_*.sql"))
M12_PROPOSAL = DB / "proposals/M12/001_commissions.sql"
BONUS_PROPOSAL = DB / "proposals/ux-v5/bonus/commission-persistence.sql"
SYNTHETIC_SEED = DB / "seeds/001_synthetic.sql"

# Synthetic IDs aligned with database/seeds/001_synthetic.sql
TENANT_A = "a2d788c2-2287-5f87-a543-e0ad843ccea7"
TENANT_B = "b439fa49-31bd-5745-a6ae-1a867e5f1495"
MAKER_A = "a665d12c-b470-53f4-9235-526534a41f0c"
CHECKER_A = "bb21b711-f25f-5af7-b2db-5798385c0e65"
SALES_A = "4aab91c6-b5a8-54d9-abc2-12fa75dbcf5e"
SERVICE_ACTOR_ID = "00000000-0000-0000-0000-000000000001"
ASSET_POLICY_A = "30b0857b-ebe7-55df-9174-2dcdc938e1c5"
ASSET_EVIDENCE_A = "aef44348-8f51-58e6-9bc3-17061a049827"
REV_RUN_A = "64df9789-d020-530d-bcc9-5c2fb3740d8c"
REV_SCHED_A = "a58efbc3-aa0a-5c89-b026-1d9d110af014"
REV_REC_A1 = "694e30af-4053-5cc5-bfac-0a741e168be4"
REV_REC_A2 = "11111111-2222-4333-8444-555555555502"

MAKER_B = "22222222-2222-4222-8222-222222222201"
CHECKER_B = "22222222-2222-4222-8222-222222222202"
RETENTION_B = "22222222-2222-4222-8222-222222222203"
ASSET_B = "22222222-2222-4222-8222-222222222204"
REV_REC_B1 = "22222222-2222-4222-8222-222222222205"

NOW = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=10)
ZERO_HASH = "0" * 64
POLICY_HASH = "a" * 64
INPUT_HASH = "b" * 64
DEDUPE_HASH_1 = "c" * 64
DEDUPE_HASH_2 = "d" * 64
EVENT_HASH = "e" * 64
PAYLOAD_HASH = "f" * 64

PROPOSAL_TABLES = (
    "payout_batch_run",
    "payout_batch_ack",
    "calculation_run_recognition",
    "pending_adjustment_draft",
    "command_response",
    "job",
)


@contextmanager
def _cluster():
    with TemporaryDirectory(prefix="ux5-commission-pg-") as root:
        try:
            import pgserver
        except ImportError:
            bins = sorted(
                (p.parent for p in Path("/usr/lib/postgresql").glob("*/bin/initdb") if int(p.parents[1].name) >= 16),
                key=lambda p: int(p.parent.name),
            )
            if not bins or os.geteuid() == 0:
                pytest.fail("NOT RUN: needs pgserver or PostgreSQL 16+ binaries with a non-root user")
            env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
            data = Path(root) / "data"
            subprocess.run(
                [bins[-1] / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8"],
                check=True,
                env=env,
            )
            ctl = [bins[-1] / "pg_ctl", "-D", data, "-w"]
            subprocess.run([*ctl, "-o", f"-h '' -k {root}", "-l", data / "log", "start"], check=True, env=env)
            try:
                yield make_conninfo(host=root, user="postgres", dbname="postgres")
            finally:
                subprocess.run([*ctl, "-m", "fast", "stop"], check=True, env=env)
        else:
            with pgserver.get_server(str(Path(root) / "data"), cleanup_mode="delete") as server:
                yield server.get_uri()


def _seed_extra_synthetic_fixtures(db: psycopg.Connection) -> None:
    """Seed minimal synthetic actors/assets/recognition rows without disabling any triggers."""
    with db.transaction():
        # Tenant A: service actor + second approved revenue recognition row for 2-line partial payout tests.
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT_A,))
        db.execute(
            """
            INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label, role_codes)
            VALUES (%s, %s, 'synthetic:m12_service', 'service', 'Synthetic M12 Service', '["platform_worker"]')
            ON CONFLICT (tenant_id, id) DO NOTHING
            """,
            (TENANT_A, SERVICE_ACTOR_ID),
        )
        db.execute(
            """
            INSERT INTO finance.revenue_recognition
              (tenant_id, id, run_id, schedule_id, recognition_key, recognized_at, untaxed_amount, currency, confirmed_by, commission_eligible, policy_version)
            VALUES (%s, %s, %s, %s, 'fixture-revenue-nov-2', %s, '2000.000000', 'TWD', %s, true, 'SYNTHETIC_MONTHLY_EXAMPLE')
            """,
            (TENANT_A, REV_REC_A2, REV_RUN_A, REV_SCHED_A, NOW, CHECKER_A),
        )

        # Tenant B: isolated synthetic actors, retention policy, and object asset.
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT_B,))
        for actor_id, subj, actor_type, roles in (
            (SERVICE_ACTOR_ID, "synthetic:other_m12_service", "service", '["platform_worker"]'),
            (MAKER_B, "synthetic:other_maker", "human", '["commission_operator"]'),
            (CHECKER_B, "synthetic:other_checker", "human", '["commission_approver"]'),
        ):
            db.execute(
                """
                INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label, role_codes)
                VALUES (%s, %s, %s, %s, 'Synthetic Other Actor', %s::jsonb)
                """,
                (TENANT_B, actor_id, subj, actor_type, roles),
            )
        db.execute(
            """
            INSERT INTO core.retention_policy (tenant_id, id, policy_code, policy_version, trigger_event, duration_days)
            VALUES (%s, %s, 'SYNTHETIC_OTHER_NO_AUTO_DELETE', 1, 'controlled_event', NULL)
            """,
            (TENANT_B, RETENTION_B),
        )
        db.execute(
            """
            INSERT INTO core.object_asset
              (tenant_id, id, storage_key, object_version, sha256, byte_length, media_type, classification, key_ref, retention_policy_id)
            VALUES (%s, %s, 'synthetic/other/policy', 'v1', %s, 10, 'application/json', 'internal', 'synthetic-kms-not-a-key', %s)
            """,
            (TENANT_B, ASSET_B, POLICY_HASH, RETENTION_B),
        )


@pytest.fixture(scope="module")
def cluster():
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            for path in MIGRATIONS:
                db.execute(path.read_text(encoding="utf-8"))
            db.execute(M12_PROPOSAL.read_text(encoding="utf-8"))
            db.execute(BONUS_PROPOSAL.read_text(encoding="utf-8"))
            db.execute(SYNTHETIC_SEED.read_text(encoding="utf-8"))
            _seed_extra_synthetic_fixtures(db)
            db.execute("CREATE ROLE fixture_m12 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m12")
            db.execute("CREATE ROLE fixture_audit LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_audit")
            db.execute("CREATE ROLE fixture_other_module LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m01")
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "commission_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    try:
        yield SimpleNamespace(
            uri=uri,
            dbname=name,
            admin_dsn=make_conninfo(uri, dbname=name),
            dsn=make_conninfo(uri, user="fixture_m12", dbname=name),
            audit_dsn=make_conninfo(uri, user="fixture_audit", dbname=name),
            other_dsn=make_conninfo(uri, user="fixture_other_module", dbname=name),
        )
    finally:
        with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
            admin.execute(
                sql.SQL("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()"),
                (name,),
            )
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))


def _set_tenant(cur: psycopg.Cursor, tenant_id: str) -> None:
    cur.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))


def _insert_policy(
    cur: psycopg.Cursor,
    *,
    tenant_id: str = TENANT_A,
    proposed_by: str = MAKER_A,
    policy_code: str | None = None,
    base_pool_rate: Decimal | None = None,
    decay_interaction: str = "marketing_decay_only",
    tail_lineage_rule: str = "sticky_assisted_share",
    age_anchor: str = "first_paid_effective_start",
    year3_rule: str = "zero_unless_continuous_auto",
    asset_id: str = ASSET_POLICY_A,
) -> str:
    policy_id = str(uuid4())
    code = policy_code or f"POL-{policy_id[:8]}"
    cur.execute(
        """
        INSERT INTO commission.policy_version (
          tenant_id, id, policy_code, policy_version, approval_status, proposed_by,
          base_pool_rate, decay_interaction, tail_lineage_rule, age_anchor,
          year3_assisted_marketing_rule, pool_policy_version, recognition_policy_version,
          rounding_mode, rounding_scale, full_policy_asset_id, effective_from, notes
        )
        VALUES (%s, %s, %s, 1, 'draft', %s, %s, %s, %s, %s, %s, 'pool-v1', 'rec-v1', 'ROUND_HALF_UP', 2, %s, %s, 'synthetic')
        """,
        (
            tenant_id,
            policy_id,
            code,
            proposed_by,
            base_pool_rate,
            decay_interaction,
            tail_lineage_rule,
            age_anchor,
            year3_rule,
            asset_id,
            NOW,
        ),
    )
    return policy_id


def _approve_policy(
    cur: psycopg.Cursor,
    policy_id: str,
    *,
    approver: str = CHECKER_A,
    rate: Decimal = Decimal("0.030000"),
    effective_from: datetime = LATER,
) -> None:
    cur.execute(
        """
        UPDATE commission.policy_version
        SET approval_status = 'approved',
            approved_by = %s,
            approved_at = %s,
            base_pool_rate = %s,
            effective_from = %s
        WHERE id = %s
        """,
        (approver, LATER, rate, effective_from, policy_id),
    )


def _insert_run(
    cur: psycopg.Cursor,
    policy_id: str,
    *,
    tenant_id: str = TENANT_A,
    mode: str = "live",
    status: str = "queued",
    run_key: str | None = None,
    prepared_by: str = MAKER_A,
    approved_by: str | None = None,
    approved_at: datetime | None = None,
    completed_at: datetime | None = None,
) -> str:
    run_id = str(uuid4())
    key = run_key or f"run-{run_id}"
    cur.execute(
        """
        INSERT INTO commission.calculation_run (
          tenant_id, id, status, policy_version_id, mode, period_key, run_key,
          period_start, period_end, revenue_cutoff_at, input_sha256, policy_sha256,
          currency, prepared_by, approved_by, approved_at, started_by, started_at, completed_at
        )
        VALUES (
          %s, %s, %s, %s, %s, '2026-11', %s,
          '2026-11-01', '2026-12-01', %s, %s, %s,
          'TWD', %s, %s, %s, %s, %s, %s
        )
        """,
        (
            tenant_id,
            run_id,
            status,
            policy_id,
            mode,
            key,
            NOW,
            ZERO_HASH,
            POLICY_HASH,
            prepared_by,
            approved_by,
            approved_at,
            prepared_by,
            NOW,
            completed_at,
        ),
    )
    return run_id


def _insert_entry(
    cur: psycopg.Cursor,
    run_id: str,
    *,
    tenant_id: str = TENANT_A,
    recognition_id: str = REV_REC_A1,
    beneficiary_type: str = "sales",
    beneficiary_actor_id: str | None = SALES_A,
    award_amount: Decimal = Decimal("150.000000"),
) -> str:
    entry_id = str(uuid4())
    cur.execute(
        """
        INSERT INTO commission.entry (
          tenant_id, id, run_id, recognition_id, beneficiary_type, beneficiary_actor_id,
          eligible_untaxed_amount, base_pool_amount, award_amount, currency,
          customer_year, age_coefficient, calculation_snapshot
        )
        VALUES (%s, %s, %s, %s, %s, %s, '1000.000000', '300.000000', %s, 'TWD', 1, '1.000000', '{}'::jsonb)
        """,
        (tenant_id, entry_id, run_id, recognition_id, beneficiary_type, beneficiary_actor_id, award_amount),
    )
    return entry_id


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_sql_syntax_and_prerequisite_guard(cluster):
    statements = parse_sql(BONUS_PROPOSAL.read_text(encoding="utf-8"))
    assert len(statements) >= 20

    uri, _ = cluster
    fresh = "commission_prereq_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(fresh)))
    try:
        with psycopg.connect(uri, dbname=fresh, autocommit=True) as db:
            for path in MIGRATIONS:
                db.execute(path.read_text(encoding="utf-8"))
            with pytest.raises(errors.ObjectNotInPrerequisiteState) as exc_info:
                db.execute(BONUS_PROPOSAL.read_text(encoding="utf-8"))
            assert exc_info.value.sqlstate == "55000"
            db.execute("ROLLBACK")

            db.execute(M12_PROPOSAL.read_text(encoding="utf-8"))
            # Before supplemental SQL: reproduce real PG16 bug where M12/001 fails to drop baseline entry_check.
            entry_checks_before = {
                row[0]: row[1]
                for row in db.execute(
                    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conrelid = 'commission.entry'::regclass AND contype = 'c'"
                ).fetchall()
            }
            assert "m12_entry_sales_actor_or_zero_ck" in entry_checks_before
            assert entry_checks_before.get("entry_check") == (
                "CHECK (((beneficiary_type <> 'sales'::text) OR (beneficiary_actor_id IS NOT NULL)))"
            )

            db.execute(BONUS_PROPOSAL.read_text(encoding="utf-8"))
            # After supplemental SQL: leftover baseline entry_check is gone; replacement CHECK remains active.
            entry_checks_after = {
                row[0]: row[1]
                for row in db.execute(
                    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conrelid = 'commission.entry'::regclass AND contype = 'c'"
                ).fetchall()
            }
            assert "entry_check" not in entry_checks_after
            assert "m12_entry_sales_actor_or_zero_ck" in entry_checks_after

            tables = {
                (row[0], row[1])
                for row in db.execute(
                    "SELECT schemaname, tablename FROM pg_tables WHERE schemaname IN ('commission', 'core')"
                ).fetchall()
            }
            expected = {
                ("commission", "policy_version"),
                ("commission", "calculation_run"),
                ("commission", "calculation_run_recognition"),
                ("commission", "entry"),
                ("commission", "adjustment"),
                ("commission", "pending_adjustment_draft"),
                ("commission", "payout_batch"),
                ("commission", "payout_batch_run"),
                ("commission", "payout_batch_ack"),
                ("commission", "payout_line"),
                ("commission", "command_response"),
                ("commission", "job"),
                ("core", "audit_event"),
                ("core", "outbox"),
                ("core", "inbox"),
                ("core", "idempotency_record"),
            }
            assert expected <= tables
    finally:
        with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(fresh)))


def test_policy_approval_finalizes_rate_and_effective_date_then_locks_both(pg):
    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_A)
            policy_id = _insert_policy(cur, base_pool_rate=None)

            # Immutable column cannot be edited even in draft.
            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    cur.execute("UPDATE commission.policy_version SET notes = 'tampered' WHERE id = %s", (policy_id,))
            assert exc.value.sqlstate == "23514"

            # Maker cannot self-approve.
            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    _approve_policy(cur, policy_id, approver=MAKER_A)
            assert exc.value.sqlstate == "23514"

            # Distinct enabled human approver finalizes base_pool_rate and effective_from.
            _approve_policy(cur, policy_id, approver=CHECKER_A, rate=Decimal("0.030000"), effective_from=LATER)
            status, rate, eff, version = cur.execute(
                "SELECT approval_status, base_pool_rate, effective_from, version FROM commission.policy_version WHERE id = %s",
                (policy_id,),
            ).fetchone()
            assert status == "approved"
            assert rate == Decimal("0.030000")
            assert eff == LATER
            assert version == 2

            # Once approved, neither base_pool_rate nor effective_from may change.
            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    cur.execute(
                        "UPDATE commission.policy_version SET base_pool_rate = 0.050000 WHERE id = %s",
                        (policy_id,),
                    )
            assert exc.value.sqlstate == "23514"

            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    cur.execute(
                        "UPDATE commission.policy_version SET effective_from = %s WHERE id = %s",
                        (LATER + timedelta(days=1), policy_id),
                    )
            assert exc.value.sqlstate == "23514"

            # Cannot revert approved policy back to draft.
            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    cur.execute(
                        "UPDATE commission.policy_version SET approval_status = 'draft' WHERE id = %s",
                        (policy_id,),
                    )
            assert exc.value.sqlstate == "23514"


def test_calculation_run_live_gate_and_worker_updates(pg):
    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_A)

            # Policy missing age_anchor blocks live, allows simulation.
            p_age = _insert_policy(cur, age_anchor="unresolved")
            _approve_policy(cur, p_age)
            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    _insert_run(cur, p_age, mode="live")
            assert exc.value.sqlstate == "23514"
            sim_id = _insert_run(cur, p_age, mode="simulation")
            assert sim_id

            # Policy missing year3_assisted_marketing_rule blocks live.
            p_y3 = _insert_policy(cur, year3_rule="unresolved")
            _approve_policy(cur, p_y3)
            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    _insert_run(cur, p_y3, mode="live")
            assert exc.value.sqlstate == "23514"

            # Fully resolved approved policy allows live run + recognition link rows.
            p_ok = _insert_policy(cur)
            _approve_policy(cur, p_ok)
            run_id = _insert_run(cur, p_ok, mode="live", status="queued")
            cur.execute(
                "INSERT INTO commission.calculation_run_recognition (tenant_id, run_id, recognition_id) VALUES (%s, %s, %s)",
                (TENANT_A, run_id, REV_REC_A1),
            )

            # Worker updates status, completed_at, input_sha256 and currency.
            cur.execute(
                """
                UPDATE commission.calculation_run
                SET status = 'calculated', completed_at = %s, input_sha256 = %s, currency = 'USD'
                WHERE id = %s
                """,
                (LATER, INPUT_HASH, run_id),
            )
            status, sha, curr, version = cur.execute(
                "SELECT status, input_sha256, currency, version FROM commission.calculation_run WHERE id = %s",
                (run_id,),
            ).fetchone()
            assert (status, sha, curr, version) == ("calculated", INPUT_HASH, "USD", 2)

            # Failure transition requires failure_code.
            fail_run_id = _insert_run(cur, p_ok, mode="live", status="queued")
            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    cur.execute("UPDATE commission.calculation_run SET status = 'failed' WHERE id = %s", (fail_run_id,))
            assert exc.value.sqlstate == "23514"
            cur.execute(
                "UPDATE commission.calculation_run SET status = 'failed', failure_code = 'revenue_source_timeout' WHERE id = %s",
                (fail_run_id,),
            )

            # Immutable run fields remain locked.
            for stmt in (
                ("UPDATE commission.calculation_run SET run_key = 'tampered' WHERE id = %s", (run_id,)),
                ("UPDATE commission.calculation_run SET policy_sha256 = %s WHERE id = %s", (ZERO_HASH, run_id)),
                ("UPDATE commission.calculation_run SET policy_version_id = %s WHERE id = %s", (p_age, run_id)),
            ):
                with pytest.raises(errors.CheckViolation) as exc:
                    with conn.transaction():
                        cur.execute(*stmt)
                assert exc.value.sqlstate == "23514"

            # calculation_run_recognition is append-only (no UPDATE; no DELETE privilege or trigger).
            with pytest.raises(errors.InsufficientPrivilege):
                with conn.transaction():
                    cur.execute(
                        "UPDATE commission.calculation_run_recognition SET recognition_id = %s WHERE run_id = %s",
                        (REV_REC_A2, run_id),
                    )
            with pytest.raises(errors.InsufficientPrivilege):
                with conn.transaction():
                    cur.execute("DELETE FROM commission.calculation_run_recognition WHERE run_id = %s", (run_id,))


def test_entry_zero_award_organic_sales_allowed_nonzero_without_actor_rejected(pg):
    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_A)
            p_ok = _insert_policy(cur)
            _approve_policy(cur, p_ok)
            run_id = _insert_run(cur, p_ok, mode="live", status="calculated", completed_at=LATER)

            # Organic self-renewal: sales row with NULL beneficiary_actor_id and award_amount=0 succeeds.
            zero_entry = _insert_entry(
                cur, run_id, recognition_id=REV_REC_A1, beneficiary_type="sales", beneficiary_actor_id=None, award_amount=Decimal("0")
            )
            assert zero_entry

            # Non-zero sales award without beneficiary_actor_id must be rejected.
            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    _insert_entry(
                        cur,
                        run_id,
                        recognition_id=REV_REC_A2,
                        beneficiary_type="sales",
                        beneficiary_actor_id=None,
                        award_amount=Decimal("150.000000"),
                    )
            assert exc.value.sqlstate == "23514"
            assert exc.value.diag.constraint_name == "m12_entry_sales_actor_or_zero_ck"

            # Non-zero sales award WITH beneficiary_actor_id succeeds.
            paid_entry = _insert_entry(
                cur,
                run_id,
                recognition_id=REV_REC_A2,
                beneficiary_type="sales",
                beneficiary_actor_id=SALES_A,
                award_amount=Decimal("150.000000"),
            )
            assert paid_entry

            # commission.entry is append-only.
            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    cur.execute("UPDATE commission.entry SET award_amount = 0 WHERE id = %s", (paid_entry,))
            assert exc.value.sqlstate == "23514"


def test_adjustment_preserves_eng_com_01_maker_checker_and_draft_flow(pg):
    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_A)
            p_ok = _insert_policy(cur)
            _approve_policy(cur, p_ok)
            run_id = _insert_run(
                cur, p_ok, mode="live", status="approved", approved_by=CHECKER_A, approved_at=LATER, completed_at=LATER
            )
            entry_id = _insert_entry(cur, run_id)
            refund_id = str(uuid4())

            # Service actor drafts PendingAdjustmentDraft.
            draft_id = str(uuid4())
            cur.execute(
                """
                INSERT INTO commission.pending_adjustment_draft
                  (tenant_id, id, original_entry_id, refund_id, dedupe_key, prepared_by)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (TENANT_A, draft_id, entry_id, refund_id, DEDUPE_HASH_1, SERVICE_ACTOR_ID),
            )

            # ENG-COM-01 preserved: single-actor self-approval is rejected by DB CHECK.
            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    cur.execute(
                        """
                        INSERT INTO commission.adjustment (
                          tenant_id, original_entry_id, adjustment_amount, currency, reason_code,
                          prepared_by, approved_by, approved_at, recovery_method, dedupe_key,
                          original_recipient_id, exceeds_original_award
                        )
                        VALUES (%s, %s, -50, 'TWD', 'refund', %s, %s, %s, 'ledger_offset', %s, %s, false)
                        """,
                        (TENANT_A, entry_id, MAKER_A, MAKER_A, LATER, DEDUPE_HASH_2, SALES_A),
                    )
            assert exc.value.sqlstate == "23514"

            # approved_at NOT NULL preserved.
            with pytest.raises(errors.NotNullViolation) as exc:
                with conn.transaction():
                    cur.execute(
                        """
                        INSERT INTO commission.adjustment (
                          tenant_id, original_entry_id, adjustment_amount, currency, reason_code,
                          prepared_by, approved_by, approved_at, recovery_method, dedupe_key,
                          original_recipient_id, exceeds_original_award
                        )
                        VALUES (%s, %s, -50, 'TWD', 'refund', %s, %s, NULL, 'ledger_offset', %s, %s, false)
                        """,
                        (TENANT_A, entry_id, SERVICE_ACTOR_ID, CHECKER_A, DEDUPE_HASH_2, SALES_A),
                    )
            assert exc.value.sqlstate == "23502"

            # Distinct maker (service draft) + checker (human) succeeds.
            adj_id = str(uuid4())
            cur.execute(
                """
                INSERT INTO commission.adjustment (
                  tenant_id, id, original_entry_id, adjustment_amount, currency, reason_code,
                  prepared_by, approved_by, approved_at, recovery_method, dedupe_key,
                  original_recipient_id, exceeds_original_award
                )
                VALUES (%s, %s, %s, -50, 'TWD', 'refund', %s, %s, %s, 'ledger_offset', %s, %s, false)
                """,
                (TENANT_A, adj_id, entry_id, SERVICE_ACTOR_ID, CHECKER_A, LATER, DEDUPE_HASH_1, SALES_A),
            )
            row = cur.execute(
                "SELECT original_recipient_id::text, exceeds_original_award, prepared_by::text, approved_by::text FROM commission.adjustment WHERE id = %s",
                (adj_id,),
            ).fetchone()
            assert row == (SALES_A, False, SERVICE_ACTOR_ID, CHECKER_A)

            # Both pending_adjustment_draft and adjustment are append-only.
            with pytest.raises(errors.InsufficientPrivilege):
                with conn.transaction():
                    cur.execute("UPDATE commission.pending_adjustment_draft SET refund_id = %s WHERE id = %s", (str(uuid4()), draft_id))
            with pytest.raises(errors.CheckViolation) as exc:
                with conn.transaction():
                    cur.execute("UPDATE commission.adjustment SET adjustment_amount = -10 WHERE id = %s", (adj_id,))
            assert exc.value.sqlstate == "23514"


def test_payout_ack_dedupe_and_partial_acceptance_survives_reconnect(pg):
    batch_id = str(uuid4())
    event_id = str(uuid4())
    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_A)
            p_ok = _insert_policy(cur)
            _approve_policy(cur, p_ok)
            run_id = _insert_run(
                cur, p_ok, mode="live", status="approved", approved_by=CHECKER_A, approved_at=LATER, completed_at=LATER
            )
            entry_a = _insert_entry(cur, run_id, recognition_id=REV_REC_A1, award_amount=Decimal("100.000000"))
            entry_b = _insert_entry(cur, run_id, recognition_id=REV_REC_A2, award_amount=Decimal("200.000000"))

            cur.execute(
                """
                INSERT INTO commission.payout_batch (
                  tenant_id, id, status, period_key, prepared_by, currency, total_amount,
                  payroll_mapping_version, control_sha256
                )
                VALUES (%s, %s, 'draft', '2026-11', %s, 'TWD', '300.000000', 'map-v1', %s)
                """,
                (TENANT_A, batch_id, MAKER_A, INPUT_HASH),
            )
            cur.execute(
                "INSERT INTO commission.payout_batch_run (tenant_id, batch_id, run_id) VALUES (%s, %s, %s)",
                (TENANT_A, batch_id, run_id),
            )
            line_a = str(uuid4())
            line_b = str(uuid4())
            for line_id, entry_id, amt in ((line_a, entry_a, "100.000000"), (line_b, entry_b, "200.000000")):
                cur.execute(
                    """
                    INSERT INTO commission.payout_line (tenant_id, id, batch_id, entry_id, amount, adjustment_ids)
                    VALUES (%s, %s, %s, %s, %s, '[]'::jsonb)
                    """,
                    (TENANT_A, line_id, batch_id, entry_id, amt),
                )
            cur.execute(
                "UPDATE commission.payout_batch SET status = 'approved', approved_by = %s WHERE id = %s",
                (CHECKER_A, batch_id),
            )

            # Partial acknowledgement: line_a accepted=true, line_b accepted=false.
            cur.execute(
                """
                INSERT INTO commission.payout_batch_ack
                  (tenant_id, batch_id, event_id, external_batch_ref, status, acknowledgement_evidence_id)
                VALUES (%s, %s, %s, 'EXT-PAY-001', 'partial', %s)
                """,
                (TENANT_A, batch_id, event_id, ASSET_EVIDENCE_A),
            )
            cur.execute("UPDATE commission.payout_line SET accepted = true WHERE id = %s", (line_a,))
            cur.execute("UPDATE commission.payout_line SET accepted = false WHERE id = %s", (line_b,))
            cur.execute(
                "UPDATE commission.payout_batch SET status = 'paid', paid_at = %s, export_asset_id = %s WHERE id = %s",
                (LATER, ASSET_EVIDENCE_A, batch_id),
            )

            # Duplicate ack event_id rejected directly; idempotent ON CONFLICT leaves 1 row.
            with pytest.raises(errors.UniqueViolation) as exc:
                with conn.transaction():
                    cur.execute(
                        """
                        INSERT INTO commission.payout_batch_ack
                          (tenant_id, batch_id, event_id, external_batch_ref, status, acknowledgement_evidence_id)
                        VALUES (%s, %s, %s, 'EXT-PAY-001', 'partial', %s)
                        """,
                        (TENANT_A, batch_id, event_id, ASSET_EVIDENCE_A),
                    )
            assert exc.value.sqlstate == "23505"
            cur.execute(
                """
                INSERT INTO commission.payout_batch_ack
                  (tenant_id, batch_id, event_id, external_batch_ref, status, acknowledgement_evidence_id)
                VALUES (%s, %s, %s, 'EXT-PAY-001', 'partial', %s)
                ON CONFLICT (tenant_id, batch_id, event_id) DO NOTHING
                """,
                (TENANT_A, batch_id, event_id, ASSET_EVIDENCE_A),
            )

            # Once accepted is recorded (true or false), flipping or mutating amount is rejected.
            for stmt in (
                ("UPDATE commission.payout_line SET accepted = true WHERE id = %s", (line_b,)),
                ("UPDATE commission.payout_line SET accepted = false WHERE id = %s", (line_a,)),
                ("UPDATE commission.payout_line SET amount = 1 WHERE id = %s", (line_a,)),
            ):
                with pytest.raises(errors.CheckViolation) as exc:
                    with conn.transaction():
                        cur.execute(*stmt)
                assert exc.value.sqlstate == "23514"

            # Append-only payout_batch_ack / payout_batch_run reject updates.
            with pytest.raises(errors.InsufficientPrivilege):
                with conn.transaction():
                    cur.execute("UPDATE commission.payout_batch_ack SET status = 'accepted' WHERE batch_id = %s", (batch_id,))
            with pytest.raises(errors.InsufficientPrivilege):
                with conn.transaction():
                    cur.execute("UPDATE commission.payout_batch_run SET run_id = %s WHERE batch_id = %s", (str(uuid4()), batch_id))

    # Brand-new connection verifies durability after reconnect.
    with psycopg.connect(pg.dsn) as fresh:
        with fresh.transaction():
            cur = fresh.cursor()
            _set_tenant(cur, TENANT_A)
            ack_count = cur.execute(
                "SELECT count(*) FROM commission.payout_batch_ack WHERE batch_id = %s AND event_id = %s",
                (batch_id, event_id),
            ).fetchone()[0]
            assert ack_count == 1
            batch_status = cur.execute("SELECT status FROM commission.payout_batch WHERE id = %s", (batch_id,)).fetchone()[0]
            assert batch_status == "paid"
            lines = dict(
                cur.execute("SELECT id::text, accepted FROM commission.payout_line WHERE batch_id = %s", (batch_id,)).fetchall()
            )
            assert lines == {line_a: True, line_b: False}
            run_links = cur.execute(
                "SELECT count(*) FROM commission.payout_batch_run WHERE batch_id = %s", (batch_id,)
            ).fetchone()[0]
            assert run_links == 1


def test_concurrent_two_connections_same_run_key_and_adjustment_dedupe_key(pg):
    # Setup shared approved policy and entry.
    with psycopg.connect(pg.dsn) as setup:
        with setup.transaction():
            cur = setup.cursor()
            _set_tenant(cur, TENANT_A)
            policy_id = _insert_policy(cur)
            _approve_policy(cur, policy_id)
            base_run_id = _insert_run(
                cur, policy_id, mode="live", status="approved", approved_by=CHECKER_A, approved_at=LATER, completed_at=LATER
            )
            entry_id = _insert_entry(cur, base_run_id)

    def race(action):
        barrier = Barrier(2)

        def worker():
            try:
                with psycopg.connect(pg.dsn) as conn:
                    with conn.transaction():
                        cur = conn.cursor()
                        cur.execute("SET LOCAL lock_timeout = '5s'")
                        _set_tenant(cur, TENANT_A)
                        barrier.wait(timeout=10)
                        action(cur)
                return ("ok", None)
            except psycopg.Error as exc:
                return ("err", exc.sqlstate)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(worker)
            f2 = pool.submit(worker)
            return [f1.result(timeout=15), f2.result(timeout=15)]

    # A. calculation_run with identical run_key
    shared_run_key = f"race-run-{uuid4().hex}"
    results_run = race(lambda cur: _insert_run(cur, policy_id, mode="live", run_key=shared_run_key))
    assert sorted(results_run) == [("err", "23505"), ("ok", None)]

    # B. adjustment with identical dedupe_key
    shared_adj_key = "1" * 64
    results_adj = race(
        lambda cur: cur.execute(
            """
            INSERT INTO commission.adjustment (
              tenant_id, original_entry_id, adjustment_amount, currency, reason_code,
              prepared_by, approved_by, approved_at, recovery_method, dedupe_key,
              original_recipient_id, exceeds_original_award
            )
            VALUES (%s, %s, -25, 'TWD', 'refund', %s, %s, %s, 'ledger_offset', %s, %s, false)
            """,
            (TENANT_A, entry_id, SERVICE_ACTOR_ID, CHECKER_A, LATER, shared_adj_key, SALES_A),
        )
    )
    assert sorted(results_adj) == [("err", "23505"), ("ok", None)]

    # C. pending_adjustment_draft with identical dedupe_key
    shared_draft_key = "2" * 64
    refund_id = str(uuid4())
    results_draft = race(
        lambda cur: cur.execute(
            """
            INSERT INTO commission.pending_adjustment_draft
              (tenant_id, original_entry_id, refund_id, dedupe_key, prepared_by)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (TENANT_A, entry_id, refund_id, shared_draft_key, SERVICE_ACTOR_ID),
        )
    )
    assert sorted(results_draft) == [("err", "23505"), ("ok", None)]

    # Verify exactly 1 row persisted in each table.
    with psycopg.connect(pg.dsn) as check:
        with check.transaction():
            cur = check.cursor()
            _set_tenant(cur, TENANT_A)
            assert cur.execute("SELECT count(*) FROM commission.calculation_run WHERE run_key = %s", (shared_run_key,)).fetchone()[0] == 1
            assert cur.execute("SELECT count(*) FROM commission.adjustment WHERE dedupe_key = %s", (shared_adj_key,)).fetchone()[0] == 1
            assert (
                cur.execute(
                    "SELECT count(*) FROM commission.pending_adjustment_draft WHERE dedupe_key = %s", (shared_draft_key,)
                ).fetchone()[0]
                == 1
            )


def test_mid_transaction_failure_rolls_back_business_and_dedupe_records(pg):
    with psycopg.connect(pg.dsn) as setup:
        with setup.transaction():
            cur = setup.cursor()
            _set_tenant(cur, TENANT_A)
            policy_id = _insert_policy(cur)
            _approve_policy(cur, policy_id)

    receipt_id = str(uuid4())
    run_id = str(uuid4())
    run_key = f"rollback-run-{uuid4().hex}"
    idem_key = f"idem-rollback-{uuid4().hex}"
    job_id = str(uuid4())
    event_id = str(uuid4())
    audit_id = str(uuid4())
    corr_id = str(uuid4())

    def write_bundle(cur: psycopg.Cursor, *, trigger_failure: bool) -> None:
        cur.execute(
            """
            INSERT INTO core.idempotency_record
              (tenant_id, id, actor_id, operation, idempotency_key, request_sha256, response_status, redacted_response, completed_at, expires_at)
            VALUES (%s, %s, %s, 'create_commission_run', %s, %s, 202, %s::jsonb, %s, %s)
            """,
            (TENANT_A, receipt_id, MAKER_A, idem_key, INPUT_HASH, json.dumps({"run_id": run_id}), NOW, NOW + timedelta(days=7)),
        )
        cur.execute(
            "INSERT INTO commission.command_response (tenant_id, receipt_id, response) VALUES (%s, %s, %s::jsonb)",
            (TENANT_A, receipt_id, json.dumps({"id": run_id, "state": "queued"})),
        )
        cur.execute(
            """
            INSERT INTO commission.calculation_run (
              tenant_id, id, status, policy_version_id, mode, period_key, run_key,
              period_start, period_end, revenue_cutoff_at, input_sha256, policy_sha256,
              currency, prepared_by, started_by, started_at
            )
            VALUES (%s, %s, 'queued', %s, 'live', '2026-11', %s, '2026-11-01', '2026-12-01', %s, %s, %s, 'TWD', %s, %s, %s)
            """,
            (TENANT_A, run_id, policy_id, run_key, NOW, ZERO_HASH, POLICY_HASH, MAKER_A, MAKER_A, NOW),
        )
        cur.execute(
            "INSERT INTO commission.calculation_run_recognition (tenant_id, run_id, recognition_id) VALUES (%s, %s, %s)",
            (TENANT_A, run_id, REV_REC_A1),
        )
        cur.execute(
            """
            INSERT INTO commission.job (tenant_id, id, kind, payload)
            VALUES (%s, %s, 'calculate_commission_run', %s::jsonb)
            """,
            (TENANT_A, job_id, json.dumps({"run_id": run_id})),
        )
        cur.execute(
            """
            INSERT INTO core.outbox (
              tenant_id, event_id, event_type, producer, aggregate_type, aggregate_id,
              aggregate_version, sequence_no, idempotency_key, classification,
              payload_sha256, payload, correlation_id, occurred_at, emitted_at
            )
            VALUES (%s, %s, 'commission.run_calculated', 'M12', 'commission_run', %s, 1, 1, %s, 'internal', %s, '{}'::jsonb, %s, %s, %s)
            """,
            (TENANT_A, event_id, run_id, f"{idem_key}:evt", PAYLOAD_HASH, corr_id, NOW, NOW),
        )
        cur.execute(
            """
            INSERT INTO core.audit_event (
              tenant_id, id, actor_id, action, resource_type, resource_id,
              correlation_id, outcome, classification, occurred_at, event_hash
            )
            VALUES (%s, %s, %s, 'm12.create_commission_run', 'commission_run', %s, %s, 'success', 'internal', %s, %s)
            """,
            (TENANT_A, audit_id, MAKER_A, run_id, corr_id, NOW, EVENT_HASH),
        )
        if trigger_failure:
            # Real DB constraint violation: non-zero sales entry missing beneficiary_actor_id.
            _insert_entry(cur, run_id, beneficiary_type="sales", beneficiary_actor_id=None, award_amount=Decimal("99"))

    with pytest.raises(errors.CheckViolation) as exc:
        with psycopg.connect(pg.dsn) as conn:
            with conn.transaction():
                cur = conn.cursor()
                _set_tenant(cur, TENANT_A)
                write_bundle(cur, trigger_failure=True)
    assert exc.value.sqlstate == "23514"

    # Nothing committed in business or dedupe/outbox/audit tables.
    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_A)
            assert cur.execute("SELECT count(*) FROM core.idempotency_record WHERE idempotency_key = %s", (idem_key,)).fetchone()[0] == 0
            assert cur.execute("SELECT count(*) FROM commission.command_response WHERE receipt_id = %s", (receipt_id,)).fetchone()[0] == 0
            assert cur.execute("SELECT count(*) FROM commission.calculation_run WHERE run_key = %s", (run_key,)).fetchone()[0] == 0
            assert cur.execute("SELECT count(*) FROM commission.calculation_run_recognition WHERE run_id = %s", (run_id,)).fetchone()[0] == 0
            assert cur.execute("SELECT count(*) FROM commission.job WHERE id = %s", (job_id,)).fetchone()[0] == 0
            assert cur.execute("SELECT count(*) FROM core.outbox WHERE event_id = %s", (event_id,)).fetchone()[0] == 0
    with psycopg.connect(pg.audit_dsn) as audit_conn:
        with audit_conn.transaction():
            cur = audit_conn.cursor()
            _set_tenant(cur, TENANT_A)
            assert cur.execute("SELECT count(*) FROM core.audit_event WHERE id = %s", (audit_id,)).fetchone()[0] == 0

    # Replaying the same idempotency_key and run_key without failure now succeeds cleanly.
    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_A)
            write_bundle(cur, trigger_failure=False)
    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_A)
            assert cur.execute("SELECT count(*) FROM core.idempotency_record WHERE idempotency_key = %s", (idem_key,)).fetchone()[0] == 1
            assert cur.execute("SELECT count(*) FROM commission.calculation_run WHERE run_key = %s", (run_key,)).fetchone()[0] == 1


def test_job_lifecycle_and_core_inbox_outbox_reuse(pg):
    job_id = str(uuid4())
    inbox_event_id = str(uuid4())
    outbox_event_id = str(uuid4())
    agg_id = str(uuid4())
    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_A)

            # commission.job lifecycle + constraints.
            cur.execute(
                "INSERT INTO commission.job (tenant_id, id, kind, payload, max_attempts) VALUES (%s, %s, 'calculate_commission_run', '{\"run_id\":\"abc\"}'::jsonb, 2)",
                (TENANT_A, job_id),
            )
            with pytest.raises(errors.CheckViolation):
                with conn.transaction():
                    cur.execute("UPDATE commission.job SET status = 'leased' WHERE id = %s", (job_id,))
            with pytest.raises(errors.CheckViolation):
                with conn.transaction():
                    cur.execute("UPDATE commission.job SET kind = 'assemble_payout_batch' WHERE id = %s", (job_id,))
            with pytest.raises(errors.CheckViolation):
                with conn.transaction():
                    cur.execute("UPDATE commission.job SET max_attempts = 99 WHERE id = %s", (job_id,))

            cur.execute(
                "UPDATE commission.job SET status = 'leased', lease_owner = 'w1', lease_until = %s WHERE id = %s",
                (LATER, job_id),
            )
            cur.execute(
                "UPDATE commission.job SET status = 'retry', attempt_count = 1, last_error_code = 'timeout', lease_owner = NULL, lease_until = NULL, next_attempt_at = %s WHERE id = %s",
                (LATER, job_id),
            )
            cur.execute(
                "UPDATE commission.job SET status = 'dead_letter', attempt_count = 2, last_error_code = 'timeout' WHERE id = %s",
                (job_id,),
            )
            cur.execute(
                "UPDATE commission.job SET status = 'retry', redrive_reason = 'manual retry after source recovery' WHERE id = %s",
                (job_id,),
            )
            cur.execute("UPDATE commission.job SET status = 'done' WHERE id = %s", (job_id,))
            status, version = cur.execute("SELECT status, version FROM commission.job WHERE id = %s", (job_id,)).fetchone()
            assert (status, version) == ("done", 6)

            # core.inbox reuse & immutability.
            cur.execute(
                """
                INSERT INTO core.inbox (
                  tenant_id, status, consumer, producer, event_id, payload_sha256,
                  event_type, schema_version, aggregate_type, aggregate_id,
                  aggregate_version, sequence_no, received_at, result_code
                )
                VALUES (%s, 'retry', 'M12', 'M14', %s, %s, 'finance.refund_confirmed', '1.0.0', 'refund', %s, 1, 2, %s, 'sequence_gap')
                """,
                (TENANT_A, inbox_event_id, PAYLOAD_HASH, agg_id, NOW),
            )
            with pytest.raises(errors.UniqueViolation):
                with conn.transaction():
                    cur.execute(
                        """
                        INSERT INTO core.inbox (
                          tenant_id, status, consumer, producer, event_id, payload_sha256,
                          event_type, schema_version, aggregate_type, aggregate_id,
                          aggregate_version, sequence_no, received_at
                        )
                        VALUES (%s, 'received', 'M12', 'M14', %s, %s, 'finance.refund_confirmed', '1.0.0', 'refund', %s, 1, 2, %s)
                        """,
                        (TENANT_A, inbox_event_id, PAYLOAD_HASH, agg_id, NOW),
                    )
            with pytest.raises(errors.CheckViolation):
                with conn.transaction():
                    cur.execute("UPDATE core.inbox SET payload_sha256 = %s WHERE event_id = %s", (ZERO_HASH, inbox_event_id))
            cur.execute(
                "UPDATE core.inbox SET status = 'applied', applied_at = %s, result_code = 'pending_adjustment_drafted' WHERE event_id = %s",
                (LATER, inbox_event_id),
            )

            # core.outbox reuse.
            cur.execute(
                """
                INSERT INTO core.outbox (
                  tenant_id, event_id, event_type, producer, aggregate_type, aggregate_id,
                  aggregate_version, sequence_no, idempotency_key, classification,
                  payload_sha256, payload, correlation_id, occurred_at, emitted_at
                )
                VALUES (%s, %s, 'commission.run_approved', 'M12', 'commission_run', %s, 2, 1, 'idem-outbox-test', 'internal', %s, '{}'::jsonb, %s, %s, %s)
                """,
                (TENANT_A, outbox_event_id, agg_id, PAYLOAD_HASH, str(uuid4()), NOW, NOW),
            )
            cur.execute(
                "UPDATE core.outbox SET status = 'leased', lease_owner = 'w1', lease_until = %s WHERE event_id = %s",
                (LATER, outbox_event_id),
            )
            cur.execute("UPDATE core.outbox SET status = 'published', lease_owner = NULL, lease_until = NULL WHERE event_id = %s", (outbox_event_id,))


def test_forced_rls_cross_tenant_and_missing_tenant_rejection(pg):
    # Catalog verification: all 6 proposal tables enforce RLS + FORCE RLS and grant no DELETE to longhao_m12.
    with psycopg.connect(pg.admin_dsn) as admin:
        for table in PROPOSAL_TABLES:
            relrowsecurity, relforcerowsecurity = admin.execute(
                """
                SELECT c.relrowsecurity, c.relforcerowsecurity
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'commission' AND c.relname = %s
                """,
                (table,),
            ).fetchone()
            assert relrowsecurity is True, f"{table} missing ENABLE RLS"
            assert relforcerowsecurity is True, f"{table} missing FORCE RLS"
            can_delete = admin.execute(
                "SELECT has_table_privilege('longhao_m12', %s, 'DELETE')",
                (f"commission.{table}",),
            ).fetchone()[0]
            assert can_delete is False, f"{table} must not grant DELETE to longhao_m12"

    # Seed one row in every proposal table under TENANT_A, plus one job under TENANT_B.
    job_a = str(uuid4())
    job_b = str(uuid4())
    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_A)
            p_a = _insert_policy(cur)
            _approve_policy(cur, p_a)
            run_a = _insert_run(
                cur, p_a, mode="live", status="approved", approved_by=CHECKER_A, approved_at=LATER, completed_at=LATER
            )
            entry_a = _insert_entry(cur, run_a)
            batch_a = str(uuid4())
            cur.execute(
                """
                INSERT INTO commission.payout_batch
                  (tenant_id, id, status, period_key, prepared_by, currency, total_amount, payroll_mapping_version, control_sha256)
                VALUES (%s, %s, 'draft', '2026-11', %s, 'TWD', '150.000000', 'map-v1', %s)
                """,
                (TENANT_A, batch_a, MAKER_A, INPUT_HASH),
            )
            cur.execute("INSERT INTO commission.payout_batch_run (tenant_id, batch_id, run_id) VALUES (%s, %s, %s)", (TENANT_A, batch_a, run_a))
            cur.execute(
                """
                INSERT INTO commission.payout_batch_ack
                  (tenant_id, batch_id, event_id, external_batch_ref, status, acknowledgement_evidence_id)
                VALUES (%s, %s, %s, 'EXT-A', 'partial', %s)
                """,
                (TENANT_A, batch_a, str(uuid4()), ASSET_EVIDENCE_A),
            )
            cur.execute(
                "INSERT INTO commission.calculation_run_recognition (tenant_id, run_id, recognition_id) VALUES (%s, %s, %s)",
                (TENANT_A, run_a, REV_REC_A1),
            )
            cur.execute(
                """
                INSERT INTO commission.pending_adjustment_draft (tenant_id, original_entry_id, refund_id, dedupe_key, prepared_by)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (TENANT_A, entry_a, str(uuid4()), DEDUPE_HASH_1, SERVICE_ACTOR_ID),
            )
            receipt_a = str(uuid4())
            cur.execute(
                """
                INSERT INTO core.idempotency_record
                  (tenant_id, id, actor_id, operation, idempotency_key, request_sha256, response_status, redacted_response, completed_at, expires_at)
                VALUES (%s, %s, %s, 'create_commission_run', 'rls-idem-key-a', %s, 202, '{}'::jsonb, %s, %s)
                """,
                (TENANT_A, receipt_a, MAKER_A, INPUT_HASH, NOW, NOW + timedelta(days=7)),
            )
            cur.execute(
                "INSERT INTO commission.command_response (tenant_id, receipt_id, response) VALUES (%s, %s, '{}'::jsonb)",
                (TENANT_A, receipt_a),
            )
            cur.execute(
                "INSERT INTO commission.job (tenant_id, id, kind, payload) VALUES (%s, %s, 'calculate_commission_run', '{}'::jsonb)",
                (TENANT_A, job_a),
            )

        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_B)
            cur.execute(
                "INSERT INTO commission.job (tenant_id, id, kind, payload) VALUES (%s, %s, 'calculate_commission_run', '{}'::jsonb)",
                (TENANT_B, job_b),
            )

    def assert_all_blocked(tenant_setting: str | None) -> None:
        with psycopg.connect(pg.dsn) as conn:
            with conn.transaction():
                cur = conn.cursor()
                if tenant_setting is not None:
                    _set_tenant(cur, tenant_setting)
                for table in PROPOSAL_TABLES:
                    assert cur.execute(sql.SQL("SELECT count(*) FROM commission.{}").format(sql.Identifier(table))).fetchone()[0] == (
                        1 if (table == "job" and tenant_setting == TENANT_B) else 0
                    )
                inserts = [
                    ("INSERT INTO commission.payout_batch_run (tenant_id, batch_id, run_id) VALUES (%s, %s, %s)", (TENANT_A, batch_a, run_a)),
                    (
                        "INSERT INTO commission.payout_batch_ack (tenant_id, batch_id, event_id, external_batch_ref, status, acknowledgement_evidence_id) VALUES (%s, %s, %s, 'EXT-X', 'partial', %s)",
                        (TENANT_A, batch_a, str(uuid4()), ASSET_EVIDENCE_A),
                    ),
                    (
                        "INSERT INTO commission.calculation_run_recognition (tenant_id, run_id, recognition_id) VALUES (%s, %s, %s)",
                        (TENANT_A, run_a, REV_REC_A2),
                    ),
                    (
                        "INSERT INTO commission.pending_adjustment_draft (tenant_id, original_entry_id, refund_id, dedupe_key, prepared_by) VALUES (%s, %s, %s, %s, %s)",
                        (TENANT_A, entry_a, str(uuid4()), DEDUPE_HASH_2, SERVICE_ACTOR_ID),
                    ),
                    (
                        "INSERT INTO commission.command_response (tenant_id, receipt_id, response) VALUES (%s, %s, '{}'::jsonb)",
                        (TENANT_A, receipt_a),
                    ),
                    (
                        "INSERT INTO commission.job (tenant_id, id, kind, payload) VALUES (%s, %s, 'calculate_commission_run', '{}'::jsonb)",
                        (TENANT_A, str(uuid4())),
                    ),
                ]
                for stmt, params in inserts:
                    with pytest.raises(errors.InsufficientPrivilege) as exc:
                        with conn.transaction():
                            cur.execute(stmt, params)
                    assert exc.value.sqlstate == "42501"

    # Missing tenant setting (unset) & cross-tenant (TENANT_B) both reject reads and writes.
    assert_all_blocked(None)
    assert_all_blocked("")
    assert_all_blocked(TENANT_B)

    # Cross-tenant UPDATE against TENANT_A job updates 0 rows; reparenting TENANT_B job to TENANT_A fails.
    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_B)
            cur.execute("UPDATE commission.job SET status = 'done' WHERE id = %s", (job_a,))
            assert cur.rowcount == 0
            with pytest.raises((errors.InsufficientPrivilege, errors.CheckViolation)):
                with conn.transaction():
                    cur.execute("UPDATE commission.job SET tenant_id = %s WHERE id = %s", (TENANT_A, job_b))

    with psycopg.connect(pg.dsn) as conn:
        with conn.transaction():
            cur = conn.cursor()
            _set_tenant(cur, TENANT_A)
            assert cur.execute("SELECT status FROM commission.job WHERE id = %s", (job_a,)).fetchone()[0] == "pending"

    # Unrelated module role (longhao_m01) cannot read M12 private tables.
    with psycopg.connect(pg.other_dsn) as other:
        with other.transaction():
            cur = other.cursor()
            _set_tenant(cur, TENANT_A)
            for table in ("command_response", "job"):
                with pytest.raises(errors.InsufficientPrivilege) as exc:
                    with other.transaction():
                        cur.execute(sql.SQL("SELECT 1 FROM commission.{}").format(sql.Identifier(table)))
                assert exc.value.sqlstate == "42501"
