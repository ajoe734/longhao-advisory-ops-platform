"""UC-03 storage on the numbered schema. Runtime isolation requires the hosted server."""
import psycopg
from psycopg import sql
import pytest

from database.tools.verify_database import ROOT, numbered_migrations
from longhao_platform.types import PlatformError
from modules.kyc_suitability.postgres_repository import PostgresRepository
from tests.modules.compliance.test_ux5_postgres_recovery import engine, offline_sql
from tests.modules.matching.test_ux5_postgres_recovery import (
    OTHER, TENANT, FixturePorts, _restart, _revisions, _snapshot, cluster, pg,
)


MIGRATION = ROOT / "migrations/0008_matching.sql"
PROPOSAL_SUSPENSION = ROOT / "proposals/ux-v5/matching/service-suspension-reasons.sql"
BASELINE = [path for path in numbered_migrations() if path.name[:4] < "0008"]

SUSPENSION_PROPOSAL_VERIFY_SQL = """
DO $$
DECLARE
    tbl regclass := 'contract.entitlement_restriction'::regclass;
    t1 uuid := '11111111-1111-1111-1111-111111111111';
    actor1 uuid := '22222222-2222-2222-2222-222222222222';
    actor2 uuid := '22222222-2222-2222-2222-222222222223';
    cust1 uuid := '33333333-3333-3333-3333-333333333333';
    app1 uuid := '44444444-4444-4444-4444-444444444444';
    pkg1 uuid := '55555555-5555-5555-5555-555555555555';
    asset1 uuid := '66666666-6666-6666-6666-666666666666';
    sig1 uuid := '77777777-7777-7777-7777-777777777777';
    acc_dec uuid := '88888888-8888-8888-8888-888888888888';
    acc1 uuid := '99999999-9999-9999-9999-999999999999';
    ctr1 uuid := 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
    svc1 uuid := 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
    ent1 uuid := 'cccccccc-cccc-cccc-cccc-cccccccccccc';
    ent2 uuid := 'dddddddd-dddd-dddd-dddd-dddddddddddd';
    d_cond uuid := 'e0000000-0000-0000-0000-000000000001';
    d_man uuid := 'e0000000-0000-0000-0000-000000000002';
    d_other_ent uuid := 'e0000000-0000-0000-0000-000000000003';
    d_active uuid := 'e0000000-0000-0000-0000-000000000004';
    d_cond_bad_policy uuid := 'e0000000-0000-0000-0000-000000000005';
    d_man_bad_policy uuid := 'e0000000-0000-0000-0000-000000000006';
    d_clear_cond uuid := 'e0000000-0000-0000-0000-000000000007';
    r_cond uuid;
    v_failed boolean;
    v_active_count integer;
BEGIN
    IF NOT EXISTS (SELECT FROM pg_class WHERE oid=tbl AND relrowsecurity AND relforcerowsecurity)
       OR NOT EXISTS (SELECT FROM pg_policy WHERE polrelid=tbl AND polname='tenant_isolation'
                      AND polqual IS NOT NULL AND polwithcheck IS NOT NULL) THEN
        RAISE EXCEPTION 'missing entitlement_restriction tenant isolation';
    END IF;
    IF NOT has_table_privilege('longhao_m02', tbl, 'SELECT')
       OR NOT has_table_privilege('longhao_m02', tbl, 'INSERT')
       OR NOT has_table_privilege('longhao_m02', tbl, 'UPDATE')
       OR has_table_privilege('longhao_m02', tbl, 'DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR NOT has_function_privilege('longhao_m02', 'contract.guard_entitlement_restriction_source()'::regprocedure, 'EXECUTE')
       OR NOT has_table_privilege('longhao_audit', tbl, 'SELECT')
       OR has_table_privilege('longhao_audit', tbl, 'INSERT,UPDATE,DELETE') THEN
        RAISE EXCEPTION 'unexpected entitlement_restriction grants';
    END IF;

    -- Seed minimal valid parent rows (wrapped inside DO block; rolled back by caller if needed).
    INSERT INTO core.tenant (id, code) VALUES (t1, 'UX5_MATCH_PROP');
    INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label, role_codes)
      VALUES (t1, actor1, 'synthetic:prop-supervisor', 'human', 'Synthetic Supervisor', '["contract_supervisor"]'),
             (t1, actor2, 'synthetic:prop-approver', 'human', 'Synthetic Approver', '["compliance"]');
    INSERT INTO core.retention_policy (tenant_id, id, policy_code, policy_version, trigger_event, duration_days)
      VALUES (t1, '12121212-1212-1212-1212-121212121212', 'PROP_NO_AUTO_DELETE', 1, 'controlled_event', NULL);
    INSERT INTO core.object_asset (tenant_id, id, storage_key, object_version, sha256, byte_length, media_type, classification, key_ref, retention_policy_id)
      VALUES (t1, asset1, 'synthetic/prop/package', 'v1', repeat('a', 64), 10, 'application/json', 'internal', 'synthetic-kms', '12121212-1212-1212-1212-121212121212');
    INSERT INTO customer.customer (tenant_id, id, status, locale)
      VALUES (t1, cust1, 'active', 'zh-TW');
    INSERT INTO contract.package_version (tenant_id, id, package_code, package_version, asset_id, package_sha256, effective_from, proposed_by, approved_by, approved_at, acceptance_conditions, approval_status)
      VALUES (t1, pkg1, 'PKG-PROP', 1, asset1, repeat('b', 64), '2026-01-01T00:00:00Z', actor1, actor2, '2026-01-01T00:00:00Z', '{"fixture_only":true}', 'approved');
    INSERT INTO customer.application (tenant_id, id, customer_id, service_code, status, package_version_id, service_selections, intent)
      VALUES (t1, app1, cust1, 'RESEARCH_ACCESS', 'customer_signed', pkg1, '[{"service_code":"RESEARCH_ACCESS","quote_version":"PROP","currency":"TWD"}]', 'new');
    INSERT INTO contract.customer_signature (tenant_id, id, application_id, package_version_id, customer_id, content_sha256, signed_file_sha256, signed_asset_id, provider, provider_transaction_id, assurance_level, customer_signed_at, evidence_asset_id)
      VALUES (t1, sig1, app1, pkg1, cust1, repeat('b', 64), repeat('c', 64), asset1, 'fake', 'tx-prop-1', 'synthetic', '2026-01-02T00:00:00Z', asset1);
    INSERT INTO kyc.submission (tenant_id, id, application_id, customer_id, submission_version, status, submitted_at, reviewed_by, reviewed_at, valid_until)
      VALUES (t1, '13131313-1313-1313-1313-131313131313', app1, cust1, 1, 'approved', '2026-01-02T01:00:00Z', actor1, '2026-01-02T02:00:00Z', '2027-01-02T00:00:00Z');
    INSERT INTO kyc.suitability_assessment (tenant_id, id, submission_id, customer_id, status, questionnaire_version, rule_version, answers_snapshot, restrictions, assessed_by, assessed_at, valid_until)
      VALUES (t1, '14141414-1414-1414-1414-141414141414', '13131313-1313-1313-1313-131313131313', cust1, 'suitable', 'q1', 'r1', '{}'::jsonb, '[]'::jsonb, actor1, '2026-01-02T03:00:00Z', '2027-01-02T00:00:00Z');
    INSERT INTO aml.screening (tenant_id, id, customer_id, submission_id, provider, provider_request_id, list_version, request_sha256, status, screened_at)
      VALUES (t1, '15151515-1515-1515-1515-151515151515', cust1, '13131313-1313-1313-1313-131313131313', 'fake', 'req-1', 'l1', repeat('d', 64), 'clear', '2026-01-02T03:30:00Z');
    INSERT INTO aml.case_file (tenant_id, id, customer_id, screening_id, status, owner_actor_id, risk_level)
      VALUES (t1, '16161616-1616-1616-1616-161616161616', cust1, '15151515-1515-1515-1515-151515151515', 'cleared', actor1, 'low');
    INSERT INTO aml.business_clearance (tenant_id, id, customer_id, application_id, case_id, decision, policy_version, decided_by, decided_at, valid_until, safe_reason_code)
      VALUES (t1, '17171717-1717-1717-1717-171717171717', cust1, app1, '16161616-1616-1616-1616-161616161616', 'approved', 'SYNTHETIC_AML', actor1, '2026-01-02T04:00:00Z', '2027-01-02T00:00:00Z', 'approved');
    INSERT INTO contract.acceptance_decision (tenant_id, id, application_id, customer_signature_id, decision, decided_by, decided_at, safe_reason_code, evidence_snapshot)
      VALUES (t1, acc_dec, app1, sig1, 'accept', actor1, '2026-01-03T00:00:00Z', 'accepted', '{"fixture_only":true}');
    INSERT INTO contract.company_acceptance (tenant_id, id, decision_id, application_id, customer_signature_id, kyc_submission_id, suitability_assessment_id, aml_clearance_id, accepted_by, accepted_at, conditions_snapshot)
      VALUES (t1, acc1, acc_dec, app1, sig1, '13131313-1313-1313-1313-131313131313', '14141414-1414-1414-1414-141414141414', '17171717-1717-1717-1717-171717171717', actor1, '2026-01-03T00:00:00Z', '{"fixture_only":true}');
    UPDATE customer.application SET status='accepted', decision_at='2026-01-03T00:00:00Z', decision_reason_code='accepted' WHERE tenant_id=t1 AND id=app1;
    INSERT INTO contract.contract (tenant_id, id, application_id, customer_id, customer_signature_id, company_acceptance_id, contract_number, status, effective_at, ends_at, currency, terms_snapshot)
      VALUES (t1, ctr1, app1, cust1, sig1, acc1, 'PROP-C-1', 'effective', '2026-01-03T00:00:00Z', '2027-01-03T00:00:00Z', 'TWD', '{"fixture_only":true}');
    INSERT INTO contract.contract_service (tenant_id, id, contract_id, service_code, service_chain_id, starts_at, ends_at, auto_renew, untaxed_contract_amount, tax_profile_ref, features_snapshot)
      VALUES (t1, svc1, ctr1, 'RESEARCH_ACCESS', '18181818-1818-1818-1818-181818181818', '2026-01-03T00:00:00Z', '2027-01-03T00:00:00Z', false, '100.000000', 'SYNTHETIC', '["RESEARCH_ACCESS"]');
    INSERT INTO contract.entitlement (tenant_id, id, status, customer_id, contract_service_id, feature_code, valid_from, valid_until)
      VALUES (t1, ent1, 'suspended', cust1, svc1, 'RESEARCH_ACCESS', '2026-01-03T00:00:00Z', '2027-01-03T00:00:00Z'),
             (t1, ent2, 'suspended', cust1, svc1, 'leveraged_fx', '2026-01-03T00:00:00Z', '2027-01-03T00:00:00Z');

    INSERT INTO contract.entitlement_decision (id, tenant_id, entitlement_id, from_status, to_status, actor_id, reason_code, gate_snapshot, effective_at) VALUES
      (d_cond, t1, ent1, 'active', 'suspended', actor1, 'condition_not_met', '{"policy_version":"recheck-v1"}'::jsonb, '2026-02-01T00:00:00Z'),
      (d_man, t1, ent1, 'suspended', 'suspended', actor1, 'synthetic_manual_hold', '{"policy_version":"manual_supervisor_action"}'::jsonb, '2026-02-02T00:00:00Z'),
      (d_other_ent, t1, ent2, 'active', 'suspended', actor1, 'condition_not_met', '{"policy_version":"recheck-v1"}'::jsonb, '2026-02-01T00:00:00Z'),
      (d_active, t1, ent1, 'suspended', 'active', actor1, 'condition_not_met', '{"policy_version":"recheck-v1"}'::jsonb, '2026-02-03T00:00:00Z'),
      (d_cond_bad_policy, t1, ent1, 'active', 'suspended', actor1, 'condition_not_met', '{"policy_version":"manual_supervisor_action"}'::jsonb, '2026-02-01T00:00:00Z'),
      (d_man_bad_policy, t1, ent2, 'active', 'suspended', actor1, 'synthetic_manual_hold', '{"policy_version":"recheck-v1"}'::jsonb, '2026-02-01T00:00:00Z'),
      (d_clear_cond, t1, ent1, 'suspended', 'active', actor1, 'suitability_restored', '{"policy_version":"recheck-v1"}'::jsonb, '2026-02-04T00:00:00Z');

    -- Positive: coexistence of condition and manual restrictions on the same entitlement.
    INSERT INTO contract.entitlement_restriction (tenant_id, entitlement_id, reason_code, source_kind, decision_id)
      VALUES (t1, ent1, 'condition_not_met', 'condition', d_cond)
      RETURNING id INTO r_cond;
    INSERT INTO contract.entitlement_restriction (tenant_id, entitlement_id, reason_code, source_kind, decision_id)
      VALUES (t1, ent1, 'synthetic_manual_hold', 'manual', d_man);

    -- Positive: clearing condition leaves manual restriction active.
    UPDATE contract.entitlement_restriction
       SET cleared_at = '2026-02-04T00:00:00Z', cleared_decision_id = d_clear_cond
     WHERE tenant_id = t1 AND id = r_cond;

    SELECT count(*) INTO v_active_count
      FROM contract.entitlement_restriction
     WHERE tenant_id = t1 AND entitlement_id = ent1 AND cleared_at IS NULL;
    IF v_active_count <> 1 THEN
        RAISE EXCEPTION 'expected 1 active manual restriction after clearing condition, got %', v_active_count;
    END IF;

    -- Negative checks (each must fail with 23514).
    v_failed := false;
    BEGIN
        INSERT INTO contract.entitlement_restriction (tenant_id, entitlement_id, reason_code, source_kind, decision_id)
          VALUES (t1, ent1, 'condition_not_met', 'manual', d_man);
    EXCEPTION WHEN check_violation THEN v_failed := true; END;
    IF NOT v_failed THEN RAISE EXCEPTION 'manual with condition_not_met should fail'; END IF;

    v_failed := false;
    BEGIN
        INSERT INTO contract.entitlement_restriction (tenant_id, entitlement_id, reason_code, source_kind, decision_id)
          VALUES (t1, ent1, 'condition_not_met', 'condition', d_other_ent);
    EXCEPTION WHEN check_violation THEN v_failed := true; END;
    IF NOT v_failed THEN RAISE EXCEPTION 'wrong entitlement decision should fail'; END IF;

    v_failed := false;
    BEGIN
        INSERT INTO contract.entitlement_restriction (tenant_id, entitlement_id, reason_code, source_kind, decision_id)
          VALUES (t1, ent1, 'condition_not_met', 'condition', d_active);
    EXCEPTION WHEN check_violation THEN v_failed := true; END;
    IF NOT v_failed THEN RAISE EXCEPTION 'non-suspended decision should fail'; END IF;

    v_failed := false;
    BEGIN
        INSERT INTO contract.entitlement_restriction (tenant_id, entitlement_id, reason_code, source_kind, decision_id)
          VALUES (t1, ent1, 'other_reason', 'manual', d_man);
    EXCEPTION WHEN check_violation THEN v_failed := true; END;
    IF NOT v_failed THEN RAISE EXCEPTION 'mismatched reason_code should fail'; END IF;

    v_failed := false;
    BEGIN
        INSERT INTO contract.entitlement_restriction (tenant_id, entitlement_id, reason_code, source_kind, decision_id)
          VALUES (t1, ent1, 'condition_not_met', 'condition', d_cond_bad_policy);
    EXCEPTION WHEN check_violation THEN v_failed := true; END;
    IF NOT v_failed THEN RAISE EXCEPTION 'condition with manual_supervisor_action policy should fail'; END IF;

    v_failed := false;
    BEGIN
        INSERT INTO contract.entitlement_restriction (tenant_id, entitlement_id, reason_code, source_kind, decision_id)
          VALUES (t1, ent2, 'synthetic_manual_hold', 'manual', d_man_bad_policy);
    EXCEPTION WHEN check_violation THEN v_failed := true; END;
    IF NOT v_failed THEN RAISE EXCEPTION 'manual with non-manual policy should fail'; END IF;

    v_failed := false;
    BEGIN
        UPDATE contract.entitlement_restriction SET cleared_at = '2026-02-05T00:00:00Z'
         WHERE tenant_id = t1 AND entitlement_id = ent1 AND source_kind = 'manual' AND cleared_at IS NULL;
    EXCEPTION WHEN check_violation THEN v_failed := true; END;
    IF NOT v_failed THEN RAISE EXCEPTION 'clearing manual without cleared_decision_id should fail'; END IF;

    v_failed := false;
    BEGIN
        UPDATE contract.entitlement_restriction
           SET cleared_at = '2026-02-05T00:00:00Z', cleared_decision_id = d_clear_cond
         WHERE tenant_id = t1 AND entitlement_id = ent1 AND source_kind = 'manual' AND cleared_at IS NULL;
    EXCEPTION WHEN check_violation THEN v_failed := true; END;
    IF NOT v_failed THEN RAISE EXCEPTION 'clearing manual with non-manual decision should fail'; END IF;

    v_failed := false;
    BEGIN
        UPDATE contract.entitlement_restriction SET reason_code = 'mutated'
         WHERE tenant_id = t1 AND id = r_cond;
    EXCEPTION WHEN check_violation THEN v_failed := true; END;
    IF NOT v_failed THEN RAISE EXCEPTION 'mutating cleared row should fail'; END IF;

    v_failed := false;
    BEGIN
        DELETE FROM contract.entitlement_restriction WHERE tenant_id = t1 AND id = r_cond;
    EXCEPTION WHEN check_violation THEN v_failed := true; END;
    IF NOT v_failed THEN RAISE EXCEPTION 'DELETE should be rejected as append-only evidence'; END IF;

    RAISE NOTICE 'entitlement_restriction proposal verified';
END $$;
"""


# The same metadata check can be moved into verify_database by the data steward.
MATCHING_SCHEMA_SQL = """
DO $$
DECLARE ledger regclass := 'kyc.m03_state_revision'::regclass;
BEGIN
    IF NOT EXISTS (SELECT FROM pg_class WHERE oid=ledger AND relrowsecurity AND relforcerowsecurity)
       OR NOT EXISTS (SELECT FROM pg_policy WHERE polrelid=ledger AND polname='tenant_isolation'
                      AND polroles=ARRAY['longhao_m03'::regrole::oid]
                      AND polqual IS NOT NULL AND polwithcheck IS NOT NULL) THEN
        RAISE EXCEPTION 'missing M03 tenant isolation';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid=ledger AND contype='f'
                   AND confrelid='core.tenant'::regclass AND convalidated)
       OR NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid=ledger AND tgenabled='O'
                      AND tgfoid='core.reject_evidence_mutation()'::regprocedure) THEN
        RAISE EXCEPTION 'missing M03 evidence constraints';
    END IF;
    IF NOT has_schema_privilege('longhao_m03','kyc','USAGE')
       OR has_schema_privilege('longhao_m03','kyc','CREATE')
       OR NOT has_table_privilege('longhao_m03',ledger,'SELECT')
       OR NOT has_table_privilege('longhao_m03',ledger,'INSERT')
       OR has_table_privilege('longhao_m03',ledger,'UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR EXISTS (SELECT FROM pg_roles WHERE rolname ~ '^longhao_' AND rolname <> 'longhao_m03'
                  AND has_table_privilege(oid,ledger,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')) THEN
        RAISE EXCEPTION 'unexpected M03 grants';
    END IF;
    RAISE NOTICE 'M03 revision metadata verified';
END $$;
"""


def test_offline_numbered_migrations(engine):
    scripts = [migration.read_text() for migration in numbered_migrations()]
    notices = offline_sql(engine, [*scripts, MATCHING_SCHEMA_SQL])
    assert not any(word in notices for word in ("ERROR:", "FATAL:", "PANIC:")), notices
    assert "NOTICE:  M03 revision metadata verified" in notices


def test_offline_incomplete_baseline_refused(engine):
    scripts = [path.read_text() for path in BASELINE if path.name[:4] < "0006"]
    notices = offline_sql(engine, [*scripts, MIGRATION.read_text(), "ROLLBACK;", """
        DO $$ BEGIN
            IF to_regclass('kyc.m03_state_revision') IS NOT NULL THEN
                RAISE EXCEPTION 'partial M03 installation';
            END IF;
            RAISE NOTICE 'no M03 revisions installed';
        END $$;
    """])
    errors = [line for line in notices.splitlines() if any(w in line for w in ("ERROR:", "FATAL:", "PANIC:"))]
    assert len(errors) == 1 and "0008 requires the numbered baseline through 0006" in errors[0], notices
    assert "NOTICE:  no M03 revisions installed" in notices


def _baseline_rows(db):
    tables = ("kyc.submission", "kyc.submission_document", "kyc.suitability_assessment",
              "core.idempotency_record", "core.outbox")
    query = sql.SQL("SELECT xmin, * FROM {} ORDER BY tenant_id, id")
    return {name: db.execute(query.format(sql.Identifier(*name.split(".")))).fetchall() for name in tables}


@pytest.mark.parametrize("pg", ["template0"], indirect=True)
def test_seeded_numbered_upgrade_preserves_history_and_receipts(pg):
    db = pg.admin
    for path in BASELINE:
        db.execute(path.read_text())
    db.execute((ROOT / "seeds/001_synthetic.sql").read_text())
    # A second submission and a completed pre-upgrade receipt in the original
    # schema. Neither is authority for creating a matching workspace.
    db.execute("""
        INSERT INTO kyc.submission (tenant_id, application_id, customer_id, submission_version, answers_ciphertext, key_ref)
        SELECT tenant_id, application_id, customer_id, submission_version+1, 'synthetic', 'fixture'
        FROM kyc.submission
    """)
    db.execute("""
        INSERT INTO core.idempotency_record (tenant_id, actor_id, operation, idempotency_key, request_sha256,
                                             response_status, redacted_response, completed_at, expires_at)
        SELECT tenant_id, assessed_by, 'assess_suitability', 'prior-key', repeat('a', 64), 201,
               jsonb_build_object('id', id, 'version', version), assessed_at, valid_until
        FROM kyc.suitability_assessment
    """)
    db.execute("INSERT INTO core.tenant (id,code) VALUES (%s,'MATCH_FIXTURE')", (TENANT,))
    before = _baseline_rows(db)
    assert all(before.values()) and len(before["kyc.submission"]) == 2
    assert db.execute("SELECT to_regclass('kyc.m03_state_revision')").fetchone() == (None,)
    with pytest.raises(RuntimeError, match="schema unavailable"):
        _snapshot(pg.dsn)
    db.execute(MIGRATION.read_text())
    db.execute(MATCHING_SCHEMA_SQL)
    assert _baseline_rows(db) == before and _revisions(db) == []
    original = _restart(pg.dsn, False)
    rows = _revisions(db)
    assert rows and _restart(pg.dsn, True) == original
    assert _revisions(db) == rows and _baseline_rows(db) == before


@pytest.mark.parametrize("legacy", [True, False], ids=["dev12", "reinstall"])
def test_existing_store_refused_without_changing_originals(pg, legacy):
    db = pg.admin
    if legacy:
        # The only structural addition since DEV-12 is the immutability trigger.
        # Use the real migrated table in this disposable clone, never a second DDL source.
        db.execute("DROP TRIGGER guard_row ON kyc.m03_state_revision")
    original = _restart(pg.dsn, False)
    rows = _revisions(db)
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match="0008 refuses existing"):
        db.execute(MIGRATION.read_text())
    db.execute("ROLLBACK")
    assert db.execute("""
        SELECT count(*) FROM pg_trigger WHERE tgrelid='kyc.m03_state_revision'::regclass AND tgname='guard_row'
    """).fetchone() == (0 if legacy else 1,)
    assert rows and _revisions(db) == rows
    assert _restart(pg.dsn, True) == original
    assert _revisions(db) == rows


def test_forced_tenant_isolation_and_append_only_grants(pg):
    db = pg.admin
    db.execute(MATCHING_SCHEMA_SQL)
    _restart(pg.dsn, False)
    rows = _revisions(db)
    with psycopg.connect(pg.dsn, autocommit=True) as app:
        app.execute("SET ROLE longhao_m03")
        assert app.execute("SELECT row_security_active('kyc.m03_state_revision')").fetchone() == (True,)
        count = "SELECT count(*) FROM kyc.m03_state_revision"
        assert app.execute(count).fetchone() == (0,)
        app.execute("SELECT set_config('app.tenant_id',%s,false)", (OTHER,))
        assert app.execute(count).fetchone() == (0,)
        app.execute("SELECT set_config('app.tenant_id',%s,false)", (TENANT,))
        assert app.execute(count).fetchone() == (len(rows),)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
            app.execute("""
                INSERT INTO kyc.m03_state_revision
                    (tenant_id, collection, key_digest, revision, format_version, key_ref, ciphertext)
                SELECT %s, collection, key_digest, revision, format_version, key_ref, ciphertext
                FROM kyc.m03_state_revision LIMIT 1
            """, (OTHER,))
        for statement in ("UPDATE kyc.m03_state_revision SET revision=2", "DELETE FROM kyc.m03_state_revision",
                          "TRUNCATE kyc.m03_state_revision"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app.execute(statement)
    with psycopg.connect(pg.dsn, user="wrong_module", autocommit=True) as other:
        other.execute("SELECT set_config('app.tenant_id',%s,false)", (TENANT,))
        for statement in ("SELECT * FROM kyc.m03_state_revision", "INSERT INTO kyc.m03_state_revision DEFAULT VALUES"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                other.execute(statement)
    for statement in ("UPDATE kyc.m03_state_revision SET revision=2", "DELETE FROM kyc.m03_state_revision"):
        with pytest.raises(psycopg.errors.CheckViolation, match="append-only evidence"):
            db.execute(statement)
    store = PostgresRepository(pg.dsn, FixturePorts()).for_tenant(TENANT)
    db.execute("ALTER TABLE kyc.m03_state_revision NO FORCE ROW LEVEL SECURITY")
    with pytest.raises(RuntimeError, match="schema unavailable"):
        _snapshot(pg.dsn)
    with pytest.raises(PlatformError, match="M03_PERSISTENCE_INCONSISTENT"):
        store.read(lambda state: state)
    db.execute("ALTER TABLE kyc.m03_state_revision FORCE ROW LEVEL SECURITY")
    assert store.read(lambda state: state) == _snapshot(pg.dsn)
    assert _revisions(db) == rows


def test_offline_service_suspension_reasons_proposal(engine):
    scripts = [*[migration.read_text() for migration in numbered_migrations()],
               PROPOSAL_SUSPENSION.read_text(), "BEGIN;", SUSPENSION_PROPOSAL_VERIFY_SQL, "ROLLBACK;"]
    notices = offline_sql(engine, scripts)
    assert not any(word in notices for word in ("ERROR:", "FATAL:", "PANIC:")), notices
    assert "NOTICE:  entitlement_restriction proposal verified" in notices


def test_service_suspension_reasons_proposal_rls_and_grants(pg):
    db = pg.admin
    db.execute(PROPOSAL_SUSPENSION.read_text())
    db.execute(SUSPENSION_PROPOSAL_VERIFY_SQL)
    t1 = "11111111-1111-1111-1111-111111111111"
    ent1 = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    d_cond = "e0000000-0000-0000-0000-000000000001"
    with psycopg.connect(pg.dsn, user="postgres", autocommit=True) as app:
        app.execute("SET ROLE longhao_m02")
        assert app.execute("SELECT row_security_active('contract.entitlement_restriction')").fetchone() == (True,)
        assert app.execute("SELECT count(*) FROM contract.entitlement_restriction").fetchone() == (0,)
        app.execute("SELECT set_config('app.tenant_id',%s,false)", (OTHER,))
        assert app.execute("SELECT count(*) FROM contract.entitlement_restriction").fetchone() == (0,)
        app.execute("SELECT set_config('app.tenant_id',%s,false)", (t1,))
        assert app.execute("SELECT count(*) FROM contract.entitlement_restriction").fetchone() == (2,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
            app.execute(
                "INSERT INTO contract.entitlement_restriction (tenant_id, entitlement_id, reason_code, source_kind, decision_id) "
                "VALUES (%s, %s, 'condition_not_met', 'condition', %s)",
                (OTHER, ent1, d_cond),
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute("DELETE FROM contract.entitlement_restriction WHERE tenant_id=%s", (t1,))
    with pytest.raises(psycopg.errors.CheckViolation, match="append-only evidence"):
        db.execute("DELETE FROM contract.entitlement_restriction WHERE tenant_id=%s", (t1,))
    with psycopg.connect(pg.dsn, user="postgres", autocommit=True) as auditor:
        auditor.execute("SET ROLE longhao_audit")
        auditor.execute("SELECT set_config('app.tenant_id',%s,false)", (t1,))
        assert auditor.execute("SELECT count(*) FROM contract.entitlement_restriction").fetchone() == (2,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            auditor.execute(
                "INSERT INTO contract.entitlement_restriction (tenant_id, entitlement_id, reason_code, source_kind, decision_id) "
                "VALUES (%s, %s, 'condition_not_met', 'condition', %s)",
                (t1, ent1, d_cond),
            )
    with psycopg.connect(pg.dsn, user="wrong_module", autocommit=True) as other:
        other.execute("SELECT set_config('app.tenant_id',%s,false)", (t1,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            other.execute("SELECT * FROM contract.entitlement_restriction")
