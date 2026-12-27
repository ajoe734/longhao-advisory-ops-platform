-- Freeze drill writes first. If evidence exists, roll the application back
-- independently and repair forward. Never discard or rewrite revisions, attempts or reports.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';
SET LOCAL search_path = pg_catalog;
-- Refuse a filtered view, even for an owner subject to FORCE ROW LEVEL SECURITY.
SET LOCAL row_security = off;
LOCK TABLE recovery.governance_revision IN ACCESS EXCLUSIVE MODE;

ALTER TABLE recovery.governance_revision ADD CONSTRAINT expected_drill_kinds
    CHECK (aggregate_type IN ('security_incident','privacy_request','vendor_engagement','recovery_drill')) NOT VALID;
DO $$
DECLARE
    ledger CONSTANT regclass := 'recovery.governance_revision'::regclass;
BEGIN
    IF NOT EXISTS (
        SELECT FROM pg_constraint original JOIN pg_constraint expected ON original.conrelid = expected.conrelid
        WHERE original.conrelid = ledger AND original.conname = 'governance_revision_aggregate_type_check'
          AND original.contype = 'c' AND original.convalidated AND expected.conname = 'expected_drill_kinds'
          AND pg_get_expr(original.conbin, ledger) = pg_get_expr(expected.conbin, ledger)
    ) OR NOT EXISTS (
        SELECT FROM pg_index WHERE indexrelid = to_regclass('recovery.recovery_drill_run_once')
          AND indrelid = ledger AND indisunique AND indisvalid AND indpred IS NOT NULL
    ) OR to_regclass('recovery.drill_batch') IS NULL
      OR to_regclass('recovery.drill_attempt') IS NULL
      OR to_regclass('recovery.drill_report') IS NULL THEN
        RAISE EXCEPTION 'unexpected drill schema' USING ERRCODE = '55000';
    END IF;

    LOCK TABLE recovery.drill_batch, recovery.drill_attempt, recovery.drill_report IN ACCESS EXCLUSIVE MODE;

    IF EXISTS (SELECT FROM recovery.governance_revision WHERE aggregate_type = 'recovery_drill')
       OR EXISTS (SELECT FROM recovery.drill_batch)
       OR EXISTS (SELECT FROM recovery.drill_attempt)
       OR EXISTS (SELECT FROM recovery.drill_report) THEN
        RAISE EXCEPTION 'preserve existing drill evidence and repair forward' USING ERRCODE = '55000';
    END IF;
END $$;

DROP TABLE recovery.drill_report;
DROP TABLE recovery.drill_attempt;
DROP TABLE recovery.drill_batch;
DROP INDEX recovery.recovery_drill_run_once;
ALTER TABLE recovery.governance_revision
    DROP CONSTRAINT expected_drill_kinds,
    DROP CONSTRAINT recovery_drill_attempt_check,
    DROP CONSTRAINT governance_revision_aggregate_type_check,
    ADD CONSTRAINT governance_revision_aggregate_type_check CHECK
        (aggregate_type IN ('security_incident','privacy_request','vendor_engagement'));
COMMIT;
