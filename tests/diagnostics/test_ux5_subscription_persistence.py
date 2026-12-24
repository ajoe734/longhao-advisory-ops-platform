"""Disposable PostgreSQL 16+ verification for UX5-SUBSCRIPTION-DEV-5 proposal.

Applies official migrations 0001..0010 plus
database/proposals/ux-v5/subscriptions/subscription-persistence.sql on a private
Unix-socket PostgreSQL 16+ cluster (zero skips: fails if PG16+ or unprivileged
user is unavailable).

Synthetic data only. Does not modify production services or external providers.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import uuid4

import pglast
import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.errors import (
    AdminShutdown,
    CheckViolation,
    ForeignKeyViolation,
    InsufficientPrivilege,
    UniqueViolation,
)
import pytest

from modules.matching.domain import Listing, Offer
from modules.matching.rules import Candidate, Decision
from modules.matching.service import Handoff, Run
from modules.subscriptions.service import PLANS, SyntheticLegendFlow

REPO = Path(__file__).resolve().parents[2]
DB = REPO / "database"
MIGRATIONS = sorted((DB / "migrations").glob("[0-9][0-9][0-9][0-9]_*.sql"))
SUB_PROPOSAL = DB / "proposals/ux-v5/subscriptions/subscription-persistence.sql"
PRICING_PROPOSAL = DB / "proposals/ux-v5/pricing/quote-lifecycle.sql"

TENANT_A = uuid4()
TENANT_B = uuid4()

TABLES = (
    "contract.subscription_application",
    "contract.subscription_handoff",
    "contract.subscription_request",
    "contract.subscription_activation_sync",
)

MODEL_PORTFOLIO_1 = {
    "portfolio_ref": "pf-synthetic-001",
    "listing_version": 1,
    "description_version": "desc-v1",
    "offer_version": "offer-v1",
}
MODEL_PORTFOLIO_2 = {
    "portfolio_ref": "pf-synthetic-002",
    "listing_version": 1,
    "description_version": "desc-v1",
    "offer_version": "offer-v1",
}
MODEL_SELECTION_1 = {
    "service_code": "model_signal_subscription",
    "offer_version": "offer-v1",
    "quantity": 1,
    "billing_interval": "month",
    "quoted_price": {"amount": "1200.00", "currency": "TWD"},
    "tax_mapping_version": "tax-2026",
}
STANDARD_SELECTION = {
    "service_code": "RESEARCH_ACCESS",
    "offer_version": "ux4-fixed-standard_member-1",
    "quantity": 1,
    "billing_interval": "year",
    "quoted_price": {"amount": "36000.00", "currency": "TWD"},
    "tax_mapping_version": "tax-2026",
}


def _find_pg_binaries() -> Path:
    candidates = [Path("/usr/lib/postgresql/16/bin")]
    bundled = find_spec("pgserver")
    if bundled and bundled.origin:
        candidates.append(Path(bundled.origin).parent / "pginstall/bin")
    candidates.extend(sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True))
    for path in candidates:
        if (path / "initdb").exists() and (path / "pg_ctl").exists() and (path / "postgres").exists():
            version = subprocess.check_output([str(path / "postgres"), "--version"], text=True)
            major = int(version.split()[2].split(".")[0])
            if major >= 16:
                return path
    pytest.fail("Disposable PostgreSQL 16+ binaries (pgserver or native) are required; zero skips permitted")


def _req_hash(plan_id: str, handoff_id: str | None, preceding_contract_id: str | None) -> str:
    payload = json.dumps(
        {
            "plan_id": plan_id,
            "handoff_id": handoff_id,
            "preceding_contract_id": preceding_contract_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(payload.encode()).hexdigest()


def _seed_tenant_base(db: psycopg.Connection, tenant_id, code: str) -> dict:
    actor_id = uuid4()
    acceptor_id = uuid4()
    customer_1 = uuid4()
    customer_2 = uuid4()
    policy_id = uuid4()
    pkg_asset_id = uuid4()
    sig_asset_id = uuid4()
    sig_ev_asset_id = uuid4()
    package_id = uuid4()

    db.execute("INSERT INTO core.tenant (id, code) VALUES (%s, %s)", (tenant_id, code))
    db.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))
    db.execute(
        """
        INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label, role_codes)
        VALUES (%s, %s, %s, 'human', 'Synthetic member actor', '["member"]'::jsonb),
               (%s, %s, %s, 'human', 'Synthetic acceptor', '["company_acceptor"]'::jsonb)
        """,
        (tenant_id, actor_id, f"synthetic:member:{code}", tenant_id, acceptor_id, f"synthetic:acceptor:{code}"),
    )
    db.execute(
        """
        INSERT INTO customer.customer (tenant_id, id, status, locale)
        VALUES (%s, %s, 'applicant', 'zh-TW'),
               (%s, %s, 'applicant', 'zh-TW')
        """,
        (tenant_id, customer_1, tenant_id, customer_2),
    )
    db.execute(
        """
        INSERT INTO core.retention_policy (tenant_id, id, policy_code, policy_version, trigger_event, duration_days)
        VALUES (%s, %s, %s, 1, 'controlled_event', NULL)
        """,
        (tenant_id, policy_id, f"RET-{code}"),
    )
    for asset_id, key in (
        (pkg_asset_id, "pkg"),
        (sig_asset_id, "sig"),
        (sig_ev_asset_id, "sig_ev"),
    ):
        db.execute(
            """
            INSERT INTO core.object_asset
              (tenant_id, id, storage_key, object_version, sha256, byte_length, media_type, classification, key_ref, retention_policy_id)
            VALUES (%s, %s, %s, 'v1', %s, 10, 'application/json', 'internal', 'synthetic-kms', %s)
            """,
            (tenant_id, asset_id, f"synthetic/{code}/{key}", sha256(f"{code}:{key}".encode()).hexdigest(), policy_id),
        )
    db.execute(
        """
        INSERT INTO contract.package_version
          (tenant_id, id, package_code, package_version, asset_id, package_sha256,
           effective_from, proposed_by, approved_by, approved_at, acceptance_conditions, approval_status)
        VALUES (%s, %s, %s, 1, %s, %s, '2026-01-01T00:00:00Z', %s, %s, '2025-12-31T00:00:00Z',
                '{"fixture_only":true}'::jsonb, 'approved')
        """,
        (
            tenant_id,
            package_id,
            f"PKG-{code}",
            pkg_asset_id,
            sha256(f"pkg:{code}".encode()).hexdigest(),
            actor_id,
            acceptor_id,
        ),
    )
    return {
        "tenant_id": tenant_id,
        "code": code,
        "actor_id": actor_id,
        "acceptor_id": acceptor_id,
        "customer_1": customer_1,
        "customer_2": customer_2,
        "package_id": package_id,
        "sig_asset_id": sig_asset_id,
        "sig_ev_asset_id": sig_ev_asset_id,
    }


def _create_application(
    db: psycopg.Connection,
    fixture: dict,
    *,
    customer_id=None,
    service_code: str = "model_signal_subscription",
    selections: list[dict] | None = None,
    status: str = "draft",
) -> object:
    app_id = uuid4()
    db.execute(
        """
        INSERT INTO customer.application
          (tenant_id, id, customer_id, service_code, status, package_version_id, service_selections, intent)
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, 'new')
        """,
        (
            fixture["tenant_id"],
            app_id,
            customer_id or fixture["customer_1"],
            service_code,
            status,
            fixture["package_id"],
            json.dumps(selections if selections is not None else [MODEL_SELECTION_1]),
        ),
    )
    return app_id


def _make_effective_contract_and_entitlement(
    db: psycopg.Connection,
    fixture: dict,
    app_id,
    *,
    customer_id=None,
    contract_status: str = "effective",
    entitlement_status: str = "active",
    services: int = 1,
) -> dict:
    tenant_id = fixture["tenant_id"]
    cust_id = customer_id or fixture["customer_1"]
    sig_id = uuid4()
    kyc_sub_id = uuid4()
    suit_id = uuid4()
    screen_id = uuid4()
    aml_case_id = uuid4()
    clearance_id = uuid4()
    decision_id = uuid4()
    acceptance_id = uuid4()
    contract_id = uuid4()
    suffix = str(uuid4())[:8]

    db.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))
    db.execute(
        """
        INSERT INTO contract.customer_signature
          (tenant_id, id, application_id, package_version_id, customer_id, content_sha256,
           signed_file_sha256, signed_asset_id, provider, provider_transaction_id,
           assurance_level, customer_signed_at, evidence_asset_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'synthetic-sign', %s, 'synthetic', '2026-11-01T02:00:00Z', %s)
        """,
        (
            tenant_id,
            sig_id,
            app_id,
            fixture["package_id"],
            cust_id,
            sha256(f"c:{suffix}".encode()).hexdigest(),
            sha256(f"f:{suffix}".encode()).hexdigest(),
            fixture["sig_asset_id"],
            f"tx-{suffix}",
            fixture["sig_ev_asset_id"],
        ),
    )
    db.execute(
        """
        INSERT INTO kyc.submission
          (tenant_id, id, application_id, customer_id, submission_version, status,
           submitted_at, reviewed_by, reviewed_at, valid_until)
        VALUES (%s, %s, %s, %s, 1, 'approved', '2026-11-01T03:00:00Z', %s, '2026-11-01T04:00:00Z', '2028-11-01T00:00:00Z')
        """,
        (tenant_id, kyc_sub_id, app_id, cust_id, fixture["acceptor_id"]),
    )
    db.execute(
        """
        INSERT INTO kyc.suitability_assessment
          (tenant_id, id, submission_id, customer_id, status, questionnaire_version, rule_version,
           answers_snapshot, restrictions, assessed_by, assessed_at, valid_until)
        VALUES (%s, %s, %s, %s, 'suitable', 'q-1', 'r-1', '{"fixture_only":true}'::jsonb, '[]'::jsonb,
                %s, '2026-11-01T04:10:00Z', '2028-11-01T00:00:00Z')
        """,
        (tenant_id, suit_id, kyc_sub_id, cust_id, fixture["acceptor_id"]),
    )
    db.execute(
        """
        INSERT INTO aml.screening
          (tenant_id, id, customer_id, submission_id, provider, provider_request_id, list_version,
           request_sha256, status, screened_at)
        VALUES (%s, %s, %s, %s, 'synthetic-screen', %s, 'list-1', %s, 'clear', '2026-11-01T04:20:00Z')
        """,
        (tenant_id, screen_id, cust_id, kyc_sub_id, f"scr-{suffix}", sha256(f"scr:{suffix}".encode()).hexdigest()),
    )
    db.execute(
        """
        INSERT INTO aml.case_file (tenant_id, id, customer_id, screening_id, status, owner_actor_id, risk_level)
        VALUES (%s, %s, %s, %s, 'cleared', %s, 'low')
        """,
        (tenant_id, aml_case_id, cust_id, screen_id, fixture["acceptor_id"]),
    )
    db.execute(
        """
        INSERT INTO aml.business_clearance
          (tenant_id, id, customer_id, application_id, case_id, decision, policy_version,
           decided_by, decided_at, valid_until, safe_reason_code)
        VALUES (%s, %s, %s, %s, %s, 'approved', 'SYNTH-AML', %s, '2026-11-01T04:30:00Z', '2028-11-01T00:00:00Z', 'approved')
        """,
        (tenant_id, clearance_id, cust_id, app_id, aml_case_id, fixture["acceptor_id"]),
    )
    db.execute(
        """
        INSERT INTO contract.acceptance_decision
          (tenant_id, id, application_id, customer_signature_id, decision, decided_by, decided_at,
           safe_reason_code, evidence_snapshot)
        VALUES (%s, %s, %s, %s, 'accept', %s, '2026-11-01T05:00:00Z', 'accepted', '{"fixture_only":true}'::jsonb)
        """,
        (tenant_id, decision_id, app_id, sig_id, fixture["acceptor_id"]),
    )
    db.execute(
        """
        INSERT INTO contract.company_acceptance
          (tenant_id, id, decision_id, application_id, customer_signature_id, kyc_submission_id,
           suitability_assessment_id, aml_clearance_id, accepted_by, accepted_at, conditions_snapshot)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, '2026-11-01T05:00:00Z', '{"fixture_only":true}'::jsonb)
        """,
        (tenant_id, acceptance_id, decision_id, app_id, sig_id, kyc_sub_id, suit_id, clearance_id, fixture["acceptor_id"]),
    )
    db.execute(
        """
        UPDATE customer.application
           SET status = 'accepted', decision_at = '2026-11-01T05:00:00Z', decision_reason_code = 'accepted'
         WHERE tenant_id = %s AND id = %s
        """,
        (tenant_id, app_id),
    )
    db.execute(
        """
        INSERT INTO contract.contract
          (tenant_id, id, application_id, customer_id, customer_signature_id, company_acceptance_id,
           contract_number, status, effective_at, ends_at, currency, terms_snapshot)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, '2026-11-01T05:00:00Z', '2028-11-01T05:00:00Z', 'TWD', '{"fixture_only":true}'::jsonb)
        """,
        (tenant_id, contract_id, app_id, cust_id, sig_id, acceptance_id, f"C-{suffix}", contract_status),
    )
    entitlement_ids = []
    for index in range(services):
        service_id, entitlement_id = uuid4(), uuid4()
        db.execute(
            """
            INSERT INTO contract.contract_service
              (tenant_id, id, contract_id, service_code, service_chain_id, starts_at, ends_at,
               auto_renew, untaxed_contract_amount, tax_profile_ref, features_snapshot)
            VALUES (%s, %s, %s, 'model_signal_subscription', %s, '2026-11-01T05:00:00Z', '2028-11-01T05:00:00Z',
                    false, '1200.000000', 'SYNTH-TAX', '["signal.read"]'::jsonb)
            """,
            (tenant_id, service_id, contract_id, uuid4()),
        )
        db.execute(
            """
            INSERT INTO contract.entitlement
              (tenant_id, id, customer_id, contract_service_id, feature_code, status,
               valid_from, valid_until, payment_condition_ref)
            VALUES (%s, %s, %s, %s, 'signal.read', %s, '2026-11-01T05:00:00Z', '2028-11-01T05:00:00Z', %s)
            """,
            (
                tenant_id,
                entitlement_id,
                cust_id,
                service_id,
                entitlement_status,
                f"pay-{suffix}-{index}" if entitlement_status == "active" else None,
            ),
        )
        entitlement_ids.append(entitlement_id)
    return {
        "contract_id": contract_id,
        "entitlement_id": entitlement_ids[0],
        "entitlement_ids": entitlement_ids,
    }


@contextmanager
def _worker_tx(dsn: str, tenant_id=None):
    with closing(psycopg.connect(dsn, autocommit=False)) as conn, conn.transaction():
        conn.execute("SET LOCAL search_path = pg_catalog")
        conn.execute("SET LOCAL ROLE longhao_m02")
        if tenant_id is not None:
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))
        yield conn


def _insert_idempotency(db: psycopg.Connection, tenant_id, actor_id, key: str, req_hash: str):
    receipt_id = uuid4()
    db.execute(
        """
        INSERT INTO core.idempotency_record
          (tenant_id, id, actor_id, operation, idempotency_key, request_sha256, expires_at)
        VALUES (%s, %s, %s, 'create_subscription_application', %s, %s, '2027-12-31T00:00:00Z')
        """,
        (tenant_id, receipt_id, actor_id, key, req_hash),
    )
    return receipt_id


def _bind_subscription(
    db: psycopg.Connection,
    *,
    tenant_id,
    actor_id,
    customer_id,
    application_id,
    plan_id: str,
    portfolios: list[dict],
    handoff_id,
    evaluation_version: int | None,
    idempotency_key: str,
    preceding_contract_id=None,
) -> tuple[object, str]:
    req_hash = _req_hash(
        plan_id,
        str(handoff_id) if handoff_id is not None else None,
        str(preceding_contract_id) if preceding_contract_id is not None else None,
    )
    receipt_id = _insert_idempotency(db, tenant_id, actor_id, idempotency_key, req_hash)
    db.execute(
        """
        INSERT INTO contract.subscription_application
          (tenant_id, application_id, plan_id, portfolios, handoff_id, evaluation_version)
        VALUES (%s, %s, %s, %s::jsonb, %s, %s)
        """,
        (tenant_id, application_id, plan_id, json.dumps(portfolios), handoff_id, evaluation_version),
    )
    if handoff_id is not None:
        db.execute(
            """
            INSERT INTO contract.subscription_handoff
              (tenant_id, handoff_id, customer_id, application_id, evaluation_version)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (tenant_id, handoff_id, customer_id, application_id, evaluation_version),
        )
    db.execute(
        """
        INSERT INTO contract.subscription_request
          (tenant_id, actor_id, customer_id, idempotency_key, receipt_id, request_sha256, application_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (tenant_id, actor_id, customer_id, idempotency_key, receipt_id, req_hash, application_id),
    )
    return receipt_id, req_hash


def _insert_sync(
    db: psycopg.Connection, tenant_id, app_id, entitlement_ids, portfolio_refs, *, receipt=None, received_at=None, key=None
) -> None:
    db.execute(
        """
        INSERT INTO contract.subscription_activation_sync
          (tenant_id, application_id, sync_idempotency_key, state, entitlement_ids, portfolio_refs,
           submission_count, first_submitted_at, receipt_ref, receipt_received_at, adapter_name, receipt_payload)
        VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, 1, '2026-11-01T05:59:00Z', %s, %s, %s, %s::jsonb)
        """,
        (
            tenant_id,
            app_id,
            key or f"sync-{uuid4().hex}",
            "unknown" if receipt is None else "acknowledged",
            json.dumps([str(item) for item in entitlement_ids]),
            json.dumps(portfolio_refs),
            None if receipt is None else f"synthetic-legendflow:{app_id}",
            None if receipt is None else received_at or "2026-11-01T06:00:00Z",
            None if receipt is None else "synthetic",
            None if receipt is None else json.dumps(receipt),
        ),
    )


def _matching_input(customer_id, package_id, refs: tuple[str, ...]) -> dict:
    """The production M03 handoff payload, so field names and types cannot drift from it."""
    now = datetime(2026, 11, 1, tzinfo=timezone.utc)
    plan = PLANS["model_signal"]
    candidates = tuple(
        Candidate(
            Listing(ref, version, ref, "TW", "medium", now, f"desc-{version}", "synthetic"),
            "eligible",
            "eligible",
            Offer(ref, version, f"offer-{version}", str(package_id), plan.service_code, plan.interval, plan.amount,
                  "TWD", "tax-2026", now, now, plan.title, 1, frozenset()),
        )
        for version, ref in enumerate(refs, start=1)
    )
    run = Run(4, Decision("eligible", "eligible", "assessment", "profile", candidates), now)
    return Handoff(str(uuid4()), run, refs).to_subscription_input(str(customer_id))


@pytest.fixture(scope="module")
def pg_env():
    if os.geteuid() == 0:
        pytest.fail("Disposable PostgreSQL must run as an unprivileged user")
    binaries = _find_pg_binaries()
    assert len(MIGRATIONS) >= 10, f"Expected migrations 0001..0010, found {MIGRATIONS}"
    with TemporaryDirectory(prefix="ux5-sub-pg-") as root:
        root_path = Path(root)
        data = root_path / "pgdata"
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        env["LC_ALL"] = "C"
        subprocess.run(
            [str(binaries / "initdb"), "-D", str(data), "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-locale"],
            check=True,
            capture_output=True,
            env=env,
        )
        ctl = [str(binaries / "pg_ctl"), "-D", str(data), "-w"]
        subprocess.run(
            [*ctl, "-l", str(root_path / "pg.log"), "-o", f"-h '' -k {shlex.quote(str(root_path))}", "start"],
            check=True,
            capture_output=True,
            env=env,
        )
        try:
            admin_base = make_conninfo(host=str(root_path), user="postgres", dbname="postgres", port=5432)
            with closing(psycopg.connect(admin_base, autocommit=True)) as db:
                assert db.info.server_version >= 160000
                db.execute("CREATE DATABASE sub_fixture")
                db.execute("CREATE DATABASE sub_pricing_compat")

            sub_admin = make_conninfo(host=str(root_path), user="postgres", dbname="sub_fixture", port=5432)
            with closing(psycopg.connect(sub_admin, autocommit=True)) as db:
                for path in [*MIGRATIONS, SUB_PROPOSAL]:
                    db.execute(path.read_text(encoding="utf-8"))
                db.execute("CREATE ROLE subscription_worker LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m02")
                fixture_a = _seed_tenant_base(db, TENANT_A, "SYNTH_SUB_A")
                fixture_b = _seed_tenant_base(db, TENANT_B, "SYNTH_SUB_B")

            compat_admin = make_conninfo(host=str(root_path), user="postgres", dbname="sub_pricing_compat", port=5432)
            worker_dsn = make_conninfo(host=str(root_path), user="subscription_worker", dbname="sub_fixture", port=5432)
            yield {
                "admin_dsn": sub_admin,
                "compat_admin_dsn": compat_admin,
                "worker_dsn": worker_dsn,
                "a": fixture_a,
                "b": fixture_b,
            }
        finally:
            subprocess.run([*ctl, "stop", "-m", "fast"], check=False, capture_output=True, env=env)


def test_sql_syntax_rls_grants_and_pricing_proposal_compatibility(pg_env):
    stmts = pglast.parse_sql(SUB_PROPOSAL.read_text(encoding="utf-8"))
    assert len(stmts) >= 25

    with closing(psycopg.connect(pg_env["compat_admin_dsn"], autocommit=True)) as db:
        for path in [*MIGRATIONS, PRICING_PROPOSAL, SUB_PROPOSAL]:
            db.execute(path.read_text(encoding="utf-8"))
        present = {
            row[0]
            for row in db.execute(
                """
                SELECT n.nspname || '.' || c.relname
                  FROM pg_class c
                  JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname = 'contract'
                   AND c.relname IN (
                       'quote', 'quote_history', 'quote_evidence_binding',
                       'subscription_application', 'subscription_handoff',
                       'subscription_request', 'subscription_activation_sync'
                   )
                """
            ).fetchall()
        }
        assert len(present) == 7

    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as db:
        rows = db.execute(
            """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                   has_table_privilege('longhao_m02', c.oid, 'DELETE'),
                   has_table_privilege('longhao_audit', c.oid, 'SELECT'),
                   has_table_privilege('longhao_audit', c.oid, 'INSERT'),
                   has_table_privilege('longhao_m02', c.oid, 'SELECT'),
                   has_table_privilege('longhao_m02', c.oid, 'INSERT')
              FROM pg_class c
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'contract'
               AND c.relkind = 'r'
               AND c.relname LIKE 'subscription_%'
             ORDER BY c.relname
            """
        ).fetchall()
        assert len(rows) == 4
        for name, rls, force_rls, m02_del, audit_sel, audit_ins, m02_sel, m02_ins in rows:
            assert rls and force_rls, f"{name} must enable and force RLS"
            assert not m02_del, f"longhao_m02 must not have DELETE on {name}"
            assert audit_sel and not audit_ins, f"longhao_audit must have SELECT only on {name}"
            assert m02_sel and m02_ins, f"longhao_m02 must have SELECT/INSERT on {name}"

        # Column-level UPDATE grant only on subscription_activation_sync.
        assert not db.execute(
            "SELECT has_column_privilege('longhao_m02', 'contract.subscription_activation_sync', 'sync_idempotency_key', 'UPDATE')"
        ).fetchone()[0]
        assert not db.execute(
            "SELECT has_column_privilege('longhao_m02', 'contract.subscription_activation_sync', 'submission_count', 'UPDATE')"
        ).fetchone()[0]
        assert db.execute(
            "SELECT has_column_privilege('longhao_m02', 'contract.subscription_activation_sync', 'state', 'UPDATE')"
        ).fetchone()[0]

        # Contract §1.4: M02 reads payments directly, but invoices only through the M14 repository.
        assert db.execute(
            """
            SELECT has_table_privilege('longhao_m02', 'finance.payment', 'SELECT'),
                   has_table_privilege('longhao_m02', 'finance.invoice', 'SELECT'),
                   has_table_privilege('longhao_m02', 'finance.invoice_line', 'SELECT')
            """
        ).fetchone() == (True, False, False)


def test_four_states_roundtrip_across_reconnect_and_schema_guards(pg_env):
    fa = pg_env["a"]
    tenant = fa["tenant_id"]
    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as admin:
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant),))
        app_model = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        app_std = _create_application(
            admin, fa, service_code="RESEARCH_ACCESS", selections=[STANDARD_SELECTION]
        )
        app_bad_1 = _create_application(admin, fa, selections=[MODEL_SELECTION_1, MODEL_SELECTION_1])
        app_bad_2 = _create_application(
            admin, fa, service_code="RESEARCH_ACCESS", selections=[STANDARD_SELECTION]
        )
        app_bad_3 = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        app_bad_cust = _create_application(admin, fa, customer_id=fa["customer_2"], selections=[MODEL_SELECTION_1])
        ce = _make_effective_contract_and_entitlement(admin, fa, app_model)

    handoff_id = uuid4()
    key_model = f"key-model-{uuid4().hex[:12]}"
    key_std = f"key-std-{uuid4().hex[:12]}"
    sync_key = f"sync-{uuid4().hex[:16]}"
    ent_id = str(ce["entitlement_id"])
    receipt_payload = {
        "application_id": str(app_model),
        "receipt_ref": f"synthetic-legendflow:{app_model}",
        "entitlement_ids": [ent_id],
        "portfolio_refs": [MODEL_PORTFOLIO_1["portfolio_ref"]],
        "received_at": "2026-11-01T06:00:00Z",
        "adapter": "synthetic",
    }

    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        _, req_hash_model = _bind_subscription(
            db,
            tenant_id=tenant,
            actor_id=fa["actor_id"],
            customer_id=fa["customer_1"],
            application_id=app_model,
            plan_id="model_signal",
            portfolios=[MODEL_PORTFOLIO_1],
            handoff_id=handoff_id,
            evaluation_version=3,
            idempotency_key=key_model,
        )
        _bind_subscription(
            db,
            tenant_id=tenant,
            actor_id=fa["actor_id"],
            customer_id=fa["customer_1"],
            application_id=app_std,
            plan_id="standard_member",
            portfolios=[],
            handoff_id=None,
            evaluation_version=None,
            idempotency_key=key_std,
        )
        db.execute(
            """
            INSERT INTO contract.subscription_activation_sync
              (tenant_id, application_id, sync_idempotency_key, state, entitlement_ids,
               portfolio_refs, submission_count, first_submitted_at, receipt_ref,
               receipt_received_at, adapter_name, receipt_payload)
            VALUES (%s, %s, %s, 'acknowledged', %s::jsonb, %s::jsonb, 1, '2026-11-01T05:59:00Z',
                    %s, '2026-11-01T06:00:00Z', 'synthetic', %s::jsonb)
            """,
            (
                tenant,
                app_model,
                sync_key,
                json.dumps([ent_id]),
                json.dumps([MODEL_PORTFOLIO_1["portfolio_ref"]]),
                receipt_payload["receipt_ref"],
                json.dumps(receipt_payload),
            ),
        )

    # Reconnect on a brand-new connection and reconstruct all four state views.
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        rec = db.execute(
            """
            SELECT s.tenant_id, a.customer_id, s.application_id, s.plan_id, a.package_version_id,
                   a.service_selections, s.portfolios, s.handoff_id, s.evaluation_version, a.preceding_contract_id
              FROM contract.subscription_application s
              JOIN customer.application a ON (a.tenant_id, a.id) = (s.tenant_id, s.application_id)
             WHERE s.tenant_id = %s AND s.application_id = %s
            """,
            (tenant, app_model),
        ).fetchone()
        assert rec == (
            tenant,
            fa["customer_1"],
            app_model,
            "model_signal",
            fa["package_id"],
            [MODEL_SELECTION_1],
            [MODEL_PORTFOLIO_1],
            handoff_id,
            3,
            None,
        )
        std = db.execute(
            "SELECT plan_id, portfolios, handoff_id, evaluation_version FROM contract.subscription_application WHERE tenant_id = %s AND application_id = %s",
            (tenant, app_std),
        ).fetchone()
        assert std == ("standard_member", [], None, None)

        h_row = db.execute(
            "SELECT customer_id, application_id, evaluation_version FROM contract.subscription_handoff WHERE tenant_id = %s AND handoff_id = %s",
            (tenant, handoff_id),
        ).fetchone()
        assert h_row == (fa["customer_1"], app_model, 3)

        r_row = db.execute(
            "SELECT request_sha256, application_id FROM contract.subscription_request WHERE tenant_id = %s AND actor_id = %s AND customer_id = %s AND idempotency_key = %s",
            (tenant, fa["actor_id"], fa["customer_1"], key_model),
        ).fetchone()
        assert r_row == (req_hash_model, app_model)

        s_row = db.execute(
            "SELECT state, sync_idempotency_key, submission_count, receipt_payload FROM contract.subscription_activation_sync WHERE tenant_id = %s AND application_id = %s",
            (tenant, app_model),
        ).fetchone()
        assert s_row == ("acknowledged", sync_key, 1, receipt_payload)

    # Negative schema guards.
    with pytest.raises(CheckViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_application
                  (tenant_id, application_id, plan_id, portfolios, handoff_id, evaluation_version)
                VALUES (%s, %s, 'model_signal', %s::jsonb, NULL, NULL)
                """,
                (tenant, app_bad_3, json.dumps([MODEL_PORTFOLIO_1])),
            )

    with pytest.raises(CheckViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_application
                  (tenant_id, application_id, plan_id, portfolios, handoff_id, evaluation_version)
                VALUES (%s, %s, 'standard_member', '[]'::jsonb, %s, 1)
                """,
                (tenant, app_bad_2, uuid4()),
            )

    # Duplicate portfolio_ref rejected by insert trigger.
    with pytest.raises(CheckViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_application
                  (tenant_id, application_id, plan_id, portfolios, handoff_id, evaluation_version)
                VALUES (%s, %s, 'model_signal', %s::jsonb, %s, 1)
                """,
                (tenant, app_bad_1, json.dumps([MODEL_PORTFOLIO_1, MODEL_PORTFOLIO_1]), uuid4()),
            )

    # Mismatched portfolios vs service_selections length rejected by insert trigger.
    with pytest.raises(CheckViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_application
                  (tenant_id, application_id, plan_id, portfolios, handoff_id, evaluation_version)
                VALUES (%s, %s, 'model_signal', %s::jsonb, %s, 1)
                """,
                (tenant, app_bad_3, json.dumps([MODEL_PORTFOLIO_1, MODEL_PORTFOLIO_2]), uuid4()),
            )

    # Cross-customer handoff rejected by insert trigger.
    with pytest.raises(CheckViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            bad_handoff = uuid4()
            db.execute(
                """
                INSERT INTO contract.subscription_application
                  (tenant_id, application_id, plan_id, portfolios, handoff_id, evaluation_version)
                VALUES (%s, %s, 'model_signal', %s::jsonb, %s, 1)
                """,
                (tenant, app_bad_cust, json.dumps([MODEL_PORTFOLIO_1]), bad_handoff),
            )
            db.execute(
                """
                INSERT INTO contract.subscription_handoff
                  (tenant_id, handoff_id, customer_id, application_id, evaluation_version)
                VALUES (%s, %s, %s, %s, 1)
                """,
                (tenant, bad_handoff, fa["customer_1"], app_bad_cust),
            )


def test_concurrent_same_tenant_handoff_binds_only_one_application(pg_env):
    fa = pg_env["a"]
    tenant = fa["tenant_id"]
    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as admin:
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant),))
        app_1 = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        app_2 = _create_application(admin, fa, selections=[MODEL_SELECTION_1])

    shared_handoff = uuid4()
    barrier = Barrier(2)

    def attempt(app_id, key_suffix: str):
        with closing(psycopg.connect(pg_env["worker_dsn"], autocommit=False)) as conn:
            try:
                with conn.transaction():
                    conn.execute("SET LOCAL search_path = pg_catalog")
                    conn.execute("SET LOCAL ROLE longhao_m02")
                    conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
                    barrier.wait(timeout=10)
                    _bind_subscription(
                        conn,
                        tenant_id=tenant,
                        actor_id=fa["actor_id"],
                        customer_id=fa["customer_1"],
                        application_id=app_id,
                        plan_id="model_signal",
                        portfolios=[MODEL_PORTFOLIO_1],
                        handoff_id=shared_handoff,
                        evaluation_version=1,
                        idempotency_key=f"race-key-{key_suffix}-{uuid4().hex[:8]}",
                    )
                return ("committed", app_id)
            except UniqueViolation as exc:
                return ("unique_violation", exc.sqlstate)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(attempt, app_1, "one")
        f2 = pool.submit(attempt, app_2, "two")
        results = [f1.result(), f2.result()]

    committed = [r for r in results if r[0] == "committed"]
    conflicts = [r for r in results if r[0] == "unique_violation"]
    assert len(committed) == 1 and len(conflicts) == 1
    assert conflicts[0][1] == "23505"
    winner = committed[0][1]

    # Third independent connection confirms only one binding survived.
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        apps = db.execute(
            "SELECT application_id FROM contract.subscription_application WHERE tenant_id = %s AND handoff_id = %s",
            (tenant, shared_handoff),
        ).fetchall()
        handoffs = db.execute(
            "SELECT application_id FROM contract.subscription_handoff WHERE tenant_id = %s AND handoff_id = %s",
            (tenant, shared_handoff),
        ).fetchall()
        reqs = db.execute(
            "SELECT application_id FROM contract.subscription_request WHERE tenant_id = %s AND application_id IN (%s, %s)",
            (tenant, app_1, app_2),
        ).fetchall()
        assert apps == [(winner,)]
        assert handoffs == [(winner,)]
        assert reqs == [(winner,)]


def test_same_request_key_same_content_replays_different_content_rejected(pg_env):
    fa = pg_env["a"]
    tenant = fa["tenant_id"]
    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as admin:
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant),))
        app_id = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        app_other = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        app_cust2 = _create_application(admin, fa, customer_id=fa["customer_2"], selections=[MODEL_SELECTION_1])

    handoff_id = uuid4()
    key_1 = f"idem-key-{uuid4().hex[:12]}"
    key_2 = f"idem-key-{uuid4().hex[:12]}"

    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        receipt_1, orig_hash = _bind_subscription(
            db,
            tenant_id=tenant,
            actor_id=fa["actor_id"],
            customer_id=fa["customer_1"],
            application_id=app_id,
            plan_id="model_signal",
            portfolios=[MODEL_PORTFOLIO_1],
            handoff_id=handoff_id,
            evaluation_version=2,
            idempotency_key=key_1,
        )

    # Reconnect: same key + same hash replays original application_id.
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        row = db.execute(
            """
            SELECT request_sha256, application_id
              FROM contract.subscription_request
             WHERE tenant_id = %s AND actor_id = %s AND customer_id = %s AND idempotency_key = %s
            """,
            (tenant, fa["actor_id"], fa["customer_1"], key_1),
        ).fetchone()
        assert row == (orig_hash, app_id)

        # Same key with different payload hash is rejected at core.idempotency_record and subscription_request.
        different_hash = _req_hash("standard_member", None, None)
        assert different_hash != orig_hash

    with pytest.raises(UniqueViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            _insert_idempotency(db, tenant, fa["actor_id"], key_1, different_hash)

    # Different receipt with mismatched request_sha256 cannot link to existing key or alter it.
    with pytest.raises(CheckViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            diff_receipt = _insert_idempotency(db, tenant, fa["actor_id"], f"idem-alt-{uuid4().hex[:10]}", different_hash)
            db.execute(
                """
                INSERT INTO contract.subscription_request
                  (tenant_id, actor_id, customer_id, idempotency_key, receipt_id, request_sha256, application_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (tenant, fa["actor_id"], fa["customer_1"], f"idem-alt-{uuid4().hex[:10]}", diff_receipt, orig_hash, app_other),
            )

    # Same actor reusing same key for another customer is rejected (passes trigger with real receipt_1, hits UNIQUE).
    with pytest.raises(UniqueViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_request
                  (tenant_id, actor_id, customer_id, idempotency_key, receipt_id, request_sha256, application_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (tenant, fa["actor_id"], fa["customer_2"], key_1, receipt_1, orig_hash, app_cust2),
            )

    # The receipt digest omits customer_id, so contract §2.1 step 1 must read by the full key:
    # another customer sees a matching receipt but no request row, hence no application to replay.
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        assert db.execute(
            """
            SELECT i.request_sha256, r.application_id
              FROM core.idempotency_record i
              LEFT JOIN contract.subscription_request r
                ON r.tenant_id = i.tenant_id AND r.actor_id = i.actor_id
               AND r.idempotency_key = i.idempotency_key AND r.customer_id = %s
             WHERE i.tenant_id = %s AND i.actor_id = %s
               AND i.operation = 'create_subscription_application' AND i.idempotency_key = %s
            """,
            (fa["customer_2"], tenant, fa["actor_id"], key_1),
        ).fetchone() == (orig_hash, None)

    # Another customer with a new key and receipt cannot attach to the existing handoff's application.
    key_cust2 = f"idem-key-{uuid4().hex[:12]}"
    with pytest.raises(CheckViolation, match="customer_id must match customer.application.customer_id"):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            receipt_cust2 = _insert_idempotency(db, tenant, fa["actor_id"], key_cust2, orig_hash)
            db.execute(
                """
                INSERT INTO contract.subscription_request
                  (tenant_id, actor_id, customer_id, idempotency_key, receipt_id, request_sha256, application_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (tenant, fa["actor_id"], fa["customer_2"], key_cust2, receipt_cust2, orig_hash, app_id),
            )
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        assert db.execute(
            "SELECT count(*) FROM core.idempotency_record WHERE tenant_id = %s AND idempotency_key = %s",
            (tenant, key_cust2),
        ).fetchone()[0] == 0

    # Second idempotency key for same handoff and same terms can resolve to the same application_id (service.py:198).
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        r2 = _insert_idempotency(db, tenant, fa["actor_id"], key_2, orig_hash)
        db.execute(
            """
            INSERT INTO contract.subscription_request
              (tenant_id, actor_id, customer_id, idempotency_key, receipt_id, request_sha256, application_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (tenant, fa["actor_id"], fa["customer_1"], key_2, r2, orig_hash, app_id),
        )

    # Append-only guard: UPDATE and DELETE refused for worker and admin.
    with pytest.raises(InsufficientPrivilege):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                "UPDATE contract.subscription_request SET application_id = %s WHERE tenant_id = %s AND idempotency_key = %s",
                (app_other, tenant, key_1),
            )
    with pytest.raises(CheckViolation):
        with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=False)) as admin, admin.transaction():
            admin.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
            admin.execute(
                "DELETE FROM contract.subscription_request WHERE tenant_id = %s AND idempotency_key = %s",
                (tenant, key_1),
            )


def test_unknown_activation_sync_preserves_key_across_reconnect_without_second_submission(pg_env):
    fa = pg_env["a"]
    tenant = fa["tenant_id"]
    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as admin:
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant),))
        app_id = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        app_non_eff = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        app_inactive_ent = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        ce = _make_effective_contract_and_entitlement(admin, fa, app_id)
        ce_non_eff = _make_effective_contract_and_entitlement(
            admin, fa, app_non_eff, contract_status="accepted", entitlement_status="locked"
        )
        ce_inactive = _make_effective_contract_and_entitlement(
            admin, fa, app_inactive_ent, contract_status="effective", entitlement_status="locked"
        )

    handoff_id = uuid4()
    sync_key = f"lf-sync-{uuid4().hex[:16]}"
    ent_tuple = (str(ce["entitlement_id"]),)
    pf_tuple = (MODEL_PORTFOLIO_1["portfolio_ref"],)
    provider = SyntheticLegendFlow()
    provider.mode = "unknown"

    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        _bind_subscription(
            db,
            tenant_id=tenant,
            actor_id=fa["actor_id"],
            customer_id=fa["customer_1"],
            application_id=app_id,
            plan_id="model_signal",
            portfolios=[MODEL_PORTFOLIO_1],
            handoff_id=handoff_id,
            evaluation_version=1,
            idempotency_key=f"sync-bind-{uuid4().hex[:10]}",
        )
        # Negative insert guards before valid insert:
        with pytest.raises(CheckViolation):
            with db.transaction():
                db.execute(
                    """
                    INSERT INTO contract.subscription_activation_sync
                      (tenant_id, application_id, sync_idempotency_key, state, entitlement_ids,
                       portfolio_refs, submission_count, first_submitted_at)
                    VALUES (%s, %s, %s, 'unknown', %s::jsonb, %s::jsonb, 1, '2026-11-01T06:00:00Z')
                    """,
                    (tenant, app_id, f"bad-ent-{uuid4().hex[:10]}", json.dumps([str(ce_inactive["entitlement_id"])]), json.dumps(list(pf_tuple))),
                )

        db.execute(
            """
            INSERT INTO contract.subscription_activation_sync
              (tenant_id, application_id, sync_idempotency_key, state, entitlement_ids,
               portfolio_refs, submission_count, first_submitted_at)
            VALUES (%s, %s, %s, 'unknown', %s::jsonb, %s::jsonb, 1, '2026-11-01T06:00:00Z')
            """,
            (tenant, app_id, sync_key, json.dumps(list(ent_tuple)), json.dumps(list(pf_tuple))),
        )

    # First external submit happens once, returns None (unknown outcome).
    assert provider.submit(str(tenant), str(app_id), ent_tuple, pf_tuple) is None
    assert len(provider.submissions) == 1

    # Reconnect: read back original key and verify duplicate submit/mutation is blocked.
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        state, saved_key, sub_count, version = db.execute(
            """
            SELECT state, sync_idempotency_key, submission_count, version
              FROM contract.subscription_activation_sync
             WHERE tenant_id = %s AND application_id = %s
            """,
            (tenant, app_id),
        ).fetchone()
        assert (state, saved_key, sub_count, version) == ("unknown", sync_key, 1, 1)

        # Polling lookup (no second submit).
        assert provider.lookup(str(tenant), str(app_id)) is None
        new_ver = db.execute(
            """
            UPDATE contract.subscription_activation_sync
               SET lookup_count = lookup_count + 1, last_checked_at = '2026-11-01T06:01:00Z'
             WHERE tenant_id = %s AND application_id = %s AND version = %s
            RETURNING version
            """,
            (tenant, app_id, version),
        ).fetchone()[0]
        assert new_ver == 2
        assert len(provider.submissions) == 1

    # Cannot insert a second sync row for the same application or same key.
    with pytest.raises(UniqueViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_activation_sync
                  (tenant_id, application_id, sync_idempotency_key, state, entitlement_ids,
                   portfolio_refs, submission_count, first_submitted_at)
                VALUES (%s, %s, %s, 'unknown', %s::jsonb, %s::jsonb, 1, '2026-11-01T06:02:00Z')
                """,
                (tenant, app_id, f"dup-{uuid4().hex[:12]}", json.dumps(list(ent_tuple)), json.dumps(list(pf_tuple))),
            )

    # Worker cannot mutate sync_idempotency_key or submission_count (42501 column-level privilege).
    with pytest.raises(InsufficientPrivilege):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                "UPDATE contract.subscription_activation_sync SET sync_idempotency_key = %s WHERE tenant_id = %s AND application_id = %s",
                (f"mut-{uuid4().hex[:12]}", tenant, app_id),
            )
    with pytest.raises(InsufficientPrivilege):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                "UPDATE contract.subscription_activation_sync SET submission_count = 0 WHERE tenant_id = %s AND application_id = %s",
                (tenant, app_id),
            )
    # Even admin with table-level UPDATE is blocked by trigger (23514).
    with pytest.raises(CheckViolation):
        with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=False)) as admin, admin.transaction():
            admin.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
            admin.execute(
                "UPDATE contract.subscription_activation_sync SET sync_idempotency_key = %s WHERE tenant_id = %s AND application_id = %s",
                (f"mut-{uuid4().hex[:12]}", tenant, app_id),
            )

    # Provider later acknowledges the original submission; lookup recovers receipt without resubmitting.
    provider.acknowledge(str(tenant), str(app_id), ent_tuple, pf_tuple)
    receipt = provider.lookup(str(tenant), str(app_id))
    assert receipt is not None and len(provider.submissions) == 1

    # Mismatched receipt_payload is rejected by CHECK constraint.
    bad_receipt = {**receipt, "portfolio_refs": ["pf-wrong"]}
    with pytest.raises(CheckViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                """
                UPDATE contract.subscription_activation_sync
                   SET state = 'acknowledged', lookup_count = lookup_count + 1,
                       last_checked_at = '2026-11-01T06:02:00Z',
                       receipt_ref = %s, receipt_received_at = %s,
                       adapter_name = %s, receipt_payload = %s::jsonb
                 WHERE tenant_id = %s AND application_id = %s AND version = 2
                """,
                (receipt["receipt_ref"], receipt["received_at"], receipt["adapter"], json.dumps(bad_receipt), tenant, app_id),
            )

    # Valid receipt transitions unknown -> acknowledged cleanly via CAS.
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        ack_ver = db.execute(
            """
            UPDATE contract.subscription_activation_sync
               SET state = 'acknowledged', lookup_count = lookup_count + 1,
                   last_checked_at = '2026-11-01T06:02:00Z',
                   receipt_ref = %s, receipt_received_at = %s,
                   adapter_name = %s, receipt_payload = %s::jsonb
             WHERE tenant_id = %s AND application_id = %s AND version = 2
            RETURNING version
            """,
            (receipt["receipt_ref"], receipt["received_at"], receipt["adapter"], json.dumps(receipt), tenant, app_id),
        ).fetchone()[0]
        assert ack_ver == 3

    # Reconnect: acknowledged receipt is terminal and immutable.
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        final_row = db.execute(
            "SELECT state, sync_idempotency_key, submission_count, lookup_count, receipt_payload FROM contract.subscription_activation_sync WHERE tenant_id = %s AND application_id = %s",
            (tenant, app_id),
        ).fetchone()
        assert final_row == ("acknowledged", sync_key, 1, 2, receipt)

    with pytest.raises(CheckViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                "UPDATE contract.subscription_activation_sync SET lookup_count = 3 WHERE tenant_id = %s AND application_id = %s",
                (tenant, app_id),
            )

    # Non-effective contract and inactive entitlement cannot insert sync rows.
    for bad_app, bad_ent in ((app_non_eff, ce_non_eff["entitlement_id"]), (app_inactive_ent, ce_inactive["entitlement_id"])):
        with pytest.raises(CheckViolation):
            with _worker_tx(pg_env["worker_dsn"], tenant) as db:
                _bind_subscription(
                    db,
                    tenant_id=tenant,
                    actor_id=fa["actor_id"],
                    customer_id=fa["customer_1"],
                    application_id=bad_app,
                    plan_id="model_signal",
                    portfolios=[MODEL_PORTFOLIO_1],
                    handoff_id=uuid4(),
                    evaluation_version=1,
                    idempotency_key=f"bad-sync-{uuid4().hex[:10]}",
                )
                db.execute(
                    """
                    INSERT INTO contract.subscription_activation_sync
                      (tenant_id, application_id, sync_idempotency_key, state, entitlement_ids,
                       portfolio_refs, submission_count, first_submitted_at)
                    VALUES (%s, %s, %s, 'unknown', %s::jsonb, %s::jsonb, 1, '2026-11-01T06:00:00Z')
                    """,
                    (tenant, bad_app, f"bad-key-{uuid4().hex[:10]}", json.dumps([str(bad_ent)]), json.dumps(list(pf_tuple))),
                )


def test_transaction_abort_and_deferred_fk_leave_zero_partial_bindings(pg_env):
    fa = pg_env["a"]
    tenant = fa["tenant_id"]
    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as admin:
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant),))
        app_abort = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        app_no_handoff = _create_application(admin, fa, selections=[MODEL_SELECTION_1])

    handoff_abort = uuid4()
    key_abort = f"abort-key-{uuid4().hex[:12]}"
    # Mid-transaction failure on subscription_request rolls back everything.
    with pytest.raises(CheckViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            req_hash = _req_hash("model_signal", str(handoff_abort), None)
            receipt_id = _insert_idempotency(db, tenant, fa["actor_id"], key_abort, req_hash)
            db.execute(
                """
                INSERT INTO contract.subscription_application
                  (tenant_id, application_id, plan_id, portfolios, handoff_id, evaluation_version)
                VALUES (%s, %s, 'model_signal', %s::jsonb, %s, 1)
                """,
                (tenant, app_abort, json.dumps([MODEL_PORTFOLIO_1]), handoff_abort),
            )
            db.execute(
                """
                INSERT INTO contract.subscription_handoff
                  (tenant_id, handoff_id, customer_id, application_id, evaluation_version)
                VALUES (%s, %s, %s, %s, 1)
                """,
                (tenant, handoff_abort, fa["customer_1"], app_abort),
            )
            # Intentional hash mismatch triggers CheckViolation after app + handoff were inserted.
            db.execute(
                """
                INSERT INTO contract.subscription_request
                  (tenant_id, actor_id, customer_id, idempotency_key, receipt_id, request_sha256, application_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (tenant, fa["actor_id"], fa["customer_1"], key_abort, receipt_id, "0" * 64, app_abort),
            )

    # Deferred FK rejects committing a model_signal subscription_application without its handoff row.
    handoff_missing = uuid4()
    with pytest.raises(ForeignKeyViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_application
                  (tenant_id, application_id, plan_id, portfolios, handoff_id, evaluation_version)
                VALUES (%s, %s, 'model_signal', %s::jsonb, %s, 1)
                """,
                (tenant, app_no_handoff, json.dumps([MODEL_PORTFOLIO_1]), handoff_missing),
            )

    # Reconnect confirms zero partial rows exist in any table.
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        assert db.execute(
            "SELECT count(*) FROM contract.subscription_application WHERE tenant_id = %s AND application_id IN (%s, %s)",
            (tenant, app_abort, app_no_handoff),
        ).fetchone()[0] == 0
        assert db.execute(
            "SELECT count(*) FROM contract.subscription_handoff WHERE tenant_id = %s AND handoff_id IN (%s, %s)",
            (tenant, handoff_abort, handoff_missing),
        ).fetchone()[0] == 0
        assert db.execute(
            "SELECT count(*) FROM contract.subscription_request WHERE tenant_id = %s AND idempotency_key = %s",
            (tenant, key_abort),
        ).fetchone()[0] == 0
        assert db.execute(
            "SELECT count(*) FROM core.idempotency_record WHERE tenant_id = %s AND idempotency_key = %s",
            (tenant, key_abort),
        ).fetchone()[0] == 0


def test_cross_tenant_read_and_write_denied_by_rls(pg_env):
    fa, fb = pg_env["a"], pg_env["b"]
    ta, tb = fa["tenant_id"], fb["tenant_id"]
    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as admin:
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(ta),))
        app_a = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        ce_a = _make_effective_contract_and_entitlement(admin, fa, app_a)
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tb),))
        app_b = _create_application(admin, fb, selections=[MODEL_SELECTION_1])

    handoff_a = uuid4()
    key_a = f"rls-key-{uuid4().hex[:12]}"
    with _worker_tx(pg_env["worker_dsn"], ta) as db:
        receipt_a, hash_a = _bind_subscription(
            db,
            tenant_id=ta,
            actor_id=fa["actor_id"],
            customer_id=fa["customer_1"],
            application_id=app_a,
            plan_id="model_signal",
            portfolios=[MODEL_PORTFOLIO_1],
            handoff_id=handoff_a,
            evaluation_version=1,
            idempotency_key=key_a,
        )
        db.execute(
            """
            INSERT INTO contract.subscription_activation_sync
              (tenant_id, application_id, sync_idempotency_key, state, entitlement_ids,
               portfolio_refs, submission_count, first_submitted_at)
            VALUES (%s, %s, %s, 'unknown', %s::jsonb, %s::jsonb, 1, '2026-11-01T06:00:00Z')
            """,
            (ta, app_a, f"rls-sync-{uuid4().hex[:12]}", json.dumps([str(ce_a["entitlement_id"])]), json.dumps([MODEL_PORTFOLIO_1["portfolio_ref"]])),
        )

    # Under TENANT_B, all four tables hide TENANT_A rows.
    with _worker_tx(pg_env["worker_dsn"], tb) as db:
        for table in TABLES:
            assert db.execute(f"SELECT count(*) FROM {table} WHERE tenant_id = %s", (ta,)).fetchone()[0] == 0
        # UPDATE against TENANT_A sync row affects 0 rows.
        cur = db.execute(
            "UPDATE contract.subscription_activation_sync SET lookup_count = 99 WHERE tenant_id = %s AND application_id = %s",
            (ta, app_a),
        )
        assert cur.rowcount == 0

    # Under TENANT_B, INSERT claiming TENANT_A fails RLS WITH CHECK (42501) on all four tables.
    with pytest.raises(InsufficientPrivilege):
        with _worker_tx(pg_env["worker_dsn"], tb) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_application
                  (tenant_id, application_id, plan_id, portfolios, handoff_id, evaluation_version)
                VALUES (%s, %s, 'standard_member', '[]'::jsonb, NULL, NULL)
                """,
                (ta, app_a),
            )
    with pytest.raises(InsufficientPrivilege):
        with _worker_tx(pg_env["worker_dsn"], tb) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_handoff
                  (tenant_id, handoff_id, customer_id, application_id, evaluation_version)
                VALUES (%s, %s, %s, %s, 1)
                """,
                (ta, uuid4(), fa["customer_1"], app_a),
            )
    with pytest.raises(InsufficientPrivilege):
        with _worker_tx(pg_env["worker_dsn"], tb) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_request
                  (tenant_id, actor_id, customer_id, idempotency_key, receipt_id, request_sha256, application_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (ta, fa["actor_id"], fa["customer_1"], f"spoof-{uuid4().hex[:10]}", receipt_a, hash_a, app_a),
            )
    with pytest.raises(InsufficientPrivilege):
        with _worker_tx(pg_env["worker_dsn"], tb) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_activation_sync
                  (tenant_id, application_id, sync_idempotency_key, state, entitlement_ids,
                   portfolio_refs, submission_count, first_submitted_at)
                VALUES (%s, %s, %s, 'unknown', %s::jsonb, %s::jsonb, 1, '2026-11-01T06:00:00Z')
                """,
                (ta, app_a, f"spoof-sync-{uuid4().hex[:10]}", json.dumps([str(ce_a["entitlement_id"])]), json.dumps([MODEL_PORTFOLIO_1["portfolio_ref"]])),
            )

    # Cross-tenant composite FK spoofing under TENANT_B targeting TENANT_A application_id fails FK (23503).
    with pytest.raises(ForeignKeyViolation):
        with _worker_tx(pg_env["worker_dsn"], tb) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_application
                  (tenant_id, application_id, plan_id, portfolios, handoff_id, evaluation_version)
                VALUES (%s, %s, 'standard_member', '[]'::jsonb, NULL, NULL)
                """,
                (tb, app_a),
            )

    # Unset app.tenant_id returns 0 rows and refuses INSERT with 42501.
    with _worker_tx(pg_env["worker_dsn"], tenant_id=None) as db:
        for table in TABLES:
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    with pytest.raises(InsufficientPrivilege):
        with _worker_tx(pg_env["worker_dsn"], tenant_id=None) as db:
            db.execute(
                """
                INSERT INTO contract.subscription_application
                  (tenant_id, application_id, plan_id, portfolios, handoff_id, evaluation_version)
                VALUES (%s, %s, 'standard_member', '[]'::jsonb, NULL, NULL)
                """,
                (tb, app_b),
            )


def test_production_matching_handoff_persists_and_incomplete_rows_are_rejected(pg_env):
    fa = pg_env["a"]
    tenant = fa["tenant_id"]
    match = _matching_input(fa["customer_1"], fa["package_id"], ("pf-b", "pf-a"))
    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as admin:
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant),))
        app_id = _create_application(admin, fa, selections=match["service_selections"])
        app_bad = _create_application(admin, fa, selections=match["service_selections"][:1])

    def bind(db, application_id, portfolios, handoff_id):
        _bind_subscription(
            db,
            tenant_id=tenant,
            actor_id=fa["actor_id"],
            customer_id=fa["customer_1"],
            application_id=application_id,
            plan_id="model_signal",
            portfolios=portfolios,
            handoff_id=handoff_id,
            evaluation_version=match["evaluation_version"],
            idempotency_key=f"match-{uuid4().hex}",
        )

    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        bind(db, app_id, match["portfolios"], match["handoff_id"])
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        saved = db.execute(
            "SELECT portfolios, handoff_id::text, evaluation_version FROM contract.subscription_application WHERE tenant_id = %s AND application_id = %s",
            (tenant, app_id),
        ).fetchone()
        assert saved == (match["portfolios"], match["handoff_id"], match["evaluation_version"])

    good = match["portfolios"][0]
    bad_rows = [{k: v for k, v in good.items() if k != field} for field in good]
    bad_rows += [{**good, "offer_version": " "}]
    bad_rows += [{**good, "listing_version": value} for value in ("1", 0, 1.5, None)]
    for row in bad_rows:
        with pytest.raises(CheckViolation):
            with _worker_tx(pg_env["worker_dsn"], tenant) as db:
                bind(db, app_bad, [row], uuid4())


def test_terms_digest_exposes_application_change_after_binding(pg_env):
    fa = pg_env["a"]
    tenant = fa["tenant_id"]
    query = """
        SELECT s.terms_sha256 = contract.subscription_terms_sha256(
                   a.package_version_id, a.service_selections, a.preceding_contract_id)
          FROM contract.subscription_application s
          JOIN customer.application a ON (a.tenant_id, a.id) = (s.tenant_id, s.application_id)
         WHERE s.tenant_id = %s AND s.application_id = %s
    """
    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as admin:
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant),))
        app_id = _create_application(admin, fa, service_code="RESEARCH_ACCESS", selections=[STANDARD_SELECTION])
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            # A supplied digest is ignored; the trigger derives it from the referenced row.
            db.execute(
                """
                INSERT INTO contract.subscription_application (tenant_id, application_id, plan_id, terms_sha256)
                VALUES (%s, %s, 'standard_member', %s)
                """,
                (tenant, app_id, "0" * 64),
            )
            assert db.execute(query, (tenant, app_id)).fetchone() == (True,)

        changed = {**STANDARD_SELECTION, "quoted_price": {"amount": "1.00", "currency": "TWD"}}
        admin.execute(
            "UPDATE customer.application SET service_selections = %s::jsonb WHERE tenant_id = %s AND id = %s",
            (json.dumps([changed]), tenant, app_id),
        )
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        assert db.execute(query, (tenant, app_id)).fetchone() == (False,)


def test_activation_sync_scope_and_receipt_must_match_the_binding(pg_env):
    fa = pg_env["a"]
    tenant = fa["tenant_id"]
    match = _matching_input(fa["customer_1"], fa["package_id"], ("pf-b", "pf-a"))
    apps = {}
    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as admin:
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant),))
        for plan_id, selections in (
            ("model_signal", match["service_selections"]),
            ("standard_member", [PLANS["standard_member"].selection()]),
            ("dedicated_member", [PLANS["dedicated_member"].selection()]),
        ):
            app_id = _create_application(
                admin, fa, service_code=PLANS[plan_id].service_code, selections=selections
            )
            contract = _make_effective_contract_and_entitlement(admin, fa, app_id, services=len(selections))
            apps[plan_id] = (app_id, sorted(str(item) for item in contract["entitlement_ids"]))

    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        for plan_id, (app_id, _) in apps.items():
            model = plan_id == "model_signal"
            _bind_subscription(
                db,
                tenant_id=tenant,
                actor_id=fa["actor_id"],
                customer_id=fa["customer_1"],
                application_id=app_id,
                plan_id=plan_id,
                portfolios=match["portfolios"] if model else [],
                handoff_id=match["handoff_id"] if model else None,
                evaluation_version=match["evaluation_version"] if model else None,
                idempotency_key=f"scope-{uuid4().hex}",
            )

    app_id, entitlements = apps["model_signal"]
    refs = ["pf-a", "pf-b"]
    receipt = {
        "application_id": str(app_id),
        "receipt_ref": f"synthetic-legendflow:{app_id}",
        "entitlement_ids": entitlements,
        "portfolio_refs": refs,
        "received_at": "2026-11-01T06:00:00Z",
        "adapter": "synthetic",
    }
    rejected = [
        (app_id, entitlements[:1], refs, {}),  # partially active set
        (app_id, entitlements, ["pf-a"], {}),
        (app_id, entitlements, ["pf-b", "pf-a"], {}),  # not in the order sync_active sends
        (app_id, entitlements, ["pf-a", "pf-other"], {}),
        (*apps["standard_member"], [], {}),
        (*apps["standard_member"], ["shared-1", "shared-2"], {}),
        (*apps["dedicated_member"], ["pf-a"], {}),
        (app_id, entitlements, refs, {"receipt": {}}),
        (app_id, entitlements, refs, {"receipt": receipt, "received_at": "2026-11-01T06:00:01Z"}),
        (app_id, entitlements, refs, {"receipt": {**receipt, "received_at": "2026-11-01T06:00:00"}}),
    ]
    rejected += [
        (app_id, entitlements, refs, {"receipt": {k: v for k, v in receipt.items() if k != field}}) for field in receipt
    ]
    for target, ids, portfolio_refs, extra in rejected:
        with pytest.raises(CheckViolation):
            with _worker_tx(pg_env["worker_dsn"], tenant) as db:
                _insert_sync(db, tenant, target, ids, portfolio_refs, **extra)

    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        _insert_sync(db, tenant, app_id, entitlements, refs, receipt=receipt)
        _insert_sync(db, tenant, *apps["standard_member"], [PLANS["standard_member"].shared_model_ref])
        _insert_sync(db, tenant, *apps["dedicated_member"], [])
    # An unknown row cannot carry part of a receipt.
    with pytest.raises(CheckViolation):
        with _worker_tx(pg_env["worker_dsn"], tenant) as db:
            db.execute(
                "UPDATE contract.subscription_activation_sync SET receipt_ref = 'partial' WHERE tenant_id = %s AND application_id = %s",
                (tenant, apps["dedicated_member"][0]),
            )


def test_two_workers_reserve_and_submit_activation_only_once(pg_env):
    fa = pg_env["a"]
    tenant = fa["tenant_id"]
    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as admin:
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant),))
        app_id = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        entitlement_id = str(_make_effective_contract_and_entitlement(admin, fa, app_id)["entitlement_id"])
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        _bind_subscription(
            db,
            tenant_id=tenant,
            actor_id=fa["actor_id"],
            customer_id=fa["customer_1"],
            application_id=app_id,
            plan_id="model_signal",
            portfolios=[MODEL_PORTFOLIO_1],
            handoff_id=uuid4(),
            evaluation_version=1,
            idempotency_key=f"workers-{uuid4().hex}",
        )

    barrier = Barrier(2)
    sent = []

    def work(key):
        try:
            with _worker_tx(pg_env["worker_dsn"], tenant) as db:
                barrier.wait(timeout=10)
                _insert_sync(db, tenant, app_id, [entitlement_id], [MODEL_PORTFOLIO_1["portfolio_ref"]], key=key)
        except UniqueViolation:
            return "lookup_only"
        sent.append(key)  # stands for the external call, made only after the reservation commits
        return "submitted"

    keys = [f"worker-{uuid4().hex}" for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(work, keys)) == ["lookup_only", "submitted"]
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        saved = db.execute(
            "SELECT sync_idempotency_key FROM contract.subscription_activation_sync WHERE tenant_id = %s AND application_id = %s",
            (tenant, app_id),
        ).fetchall()
    assert [row[0] for row in saved] == sent


def test_connection_lost_before_commit_leaves_no_binding_and_original_key_can_retry(pg_env):
    fa = pg_env["a"]
    tenant = fa["tenant_id"]
    with closing(psycopg.connect(pg_env["admin_dsn"], autocommit=True)) as admin:
        admin.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant),))
        app_id = _create_application(admin, fa, selections=[MODEL_SELECTION_1])
        handoff_id = uuid4()
        binding = {
            "tenant_id": tenant,
            "actor_id": fa["actor_id"],
            "customer_id": fa["customer_1"],
            "application_id": app_id,
            "plan_id": "model_signal",
            "portfolios": [MODEL_PORTFOLIO_1],
            "handoff_id": handoff_id,
            "evaluation_version": 1,
            "idempotency_key": f"lost-{uuid4().hex}",
        }
        with pytest.raises(AdminShutdown):
            with _worker_tx(pg_env["worker_dsn"], tenant) as db:
                _bind_subscription(db, **binding)
                admin.execute("SELECT pg_terminate_backend(%s, 5000)", (db.info.backend_pid,))
                db.execute("SELECT 1")

    counts = """
        SELECT (SELECT count(*) FROM contract.subscription_application WHERE application_id = %(app)s),
               (SELECT count(*) FROM contract.subscription_handoff WHERE handoff_id = %(handoff)s),
               (SELECT count(*) FROM contract.subscription_request WHERE idempotency_key = %(key)s),
               (SELECT count(*) FROM core.idempotency_record WHERE idempotency_key = %(key)s)
    """
    params = {"app": app_id, "handoff": handoff_id, "key": binding["idempotency_key"]}
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        assert db.execute(counts, params).fetchone() == (0, 0, 0, 0)
        _bind_subscription(db, **binding)
    with _worker_tx(pg_env["worker_dsn"], tenant) as db:
        assert db.execute(counts, params).fetchone() == (1, 1, 1, 1)
