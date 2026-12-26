-- Unnumbered UC-21-G proposal. The runner owns the migration lock and 0010 checksum.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';
SET LOCAL search_path = pg_catalog;
SET LOCAL row_security = off;
LOCK TABLE recovery.governance_revision IN ACCESS EXCLUSIVE MODE;

-- Compare server-normalized expressions on the same table. NOT VALID avoids
-- scanning historical rows for this temporary comparison constraint.
ALTER TABLE recovery.governance_revision ADD CONSTRAINT expected_0010_kinds
    CHECK (aggregate_type IN ('security_incident','privacy_request','vendor_engagement')) NOT VALID;

DO $$
DECLARE
    ledger CONSTANT regclass := 'recovery.governance_revision'::regclass;
    tenant_filter CONSTANT text := '(tenant_id = core.current_tenant_id())';
BEGIN
    IF NOT EXISTS (
        SELECT FROM pg_constraint original JOIN pg_constraint expected ON original.conrelid = expected.conrelid
        WHERE original.conrelid = ledger AND original.conname = 'governance_revision_aggregate_type_check'
          AND original.contype = 'c' AND original.convalidated AND expected.conname = 'expected_0010_kinds'
          AND pg_get_expr(original.conbin, ledger) = pg_get_expr(expected.conbin, ledger)
    ) THEN
        RAISE EXCEPTION 'drills require the 0010 aggregate types' USING ERRCODE = '55000';
    END IF;

    IF to_regclass('recovery.drill_batch') IS NOT NULL
       OR to_regclass('recovery.drill_attempt') IS NOT NULL
       OR to_regclass('recovery.drill_report') IS NOT NULL THEN
        RAISE EXCEPTION 'drill attempt tables already exist' USING ERRCODE = '55000';
    END IF;

    IF NOT EXISTS (SELECT FROM pg_class WHERE oid = ledger AND relrowsecurity AND relforcerowsecurity)
       OR (SELECT count(*) FROM pg_policy WHERE polrelid = ledger) <> 1
       OR NOT EXISTS (
            SELECT FROM pg_policy WHERE polrelid = ledger AND polname = 'tenant_isolation'
              AND polcmd = '*' AND polpermissive AND polroles = ARRAY['longhao_m14'::regrole::oid]
              AND pg_get_expr(polqual, ledger) = tenant_filter AND pg_get_expr(polwithcheck, ledger) = tenant_filter
       ) THEN
        RAISE EXCEPTION 'drills require tenant isolation' USING ERRCODE = '55000';
    END IF;

    IF EXISTS (
        SELECT * FROM (VALUES
            ('PRIMARY KEY (tenant_id, aggregate_type, aggregate_id, version)'),
            ('UNIQUE (tenant_id, receipt_id)'), ('UNIQUE (tenant_id, audit_id)'), ('UNIQUE (tenant_id, event_id)'),
            ('FOREIGN KEY (tenant_id) REFERENCES core.tenant(id)'),
            ('FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record(tenant_id, id)'),
            ('FOREIGN KEY (tenant_id, audit_id) REFERENCES core.audit_event(tenant_id, id)'),
            ('FOREIGN KEY (tenant_id, event_id) REFERENCES core.outbox(tenant_id, event_id)')
        ) AS required(binding)
        EXCEPT SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = ledger AND convalidated
    ) OR (SELECT count(*) FROM pg_trigger WHERE tgrelid = ledger AND tgenabled = 'O'
            AND tgfoid = 'core.reject_evidence_mutation()'::regprocedure AND tgqual IS NULL
            AND tgattr = ''::int2vector AND ((tgname = 'guard_revision' AND tgtype = 27)
                                         OR (tgname = 'no_truncate' AND tgtype = 34))) <> 2 THEN
        RAISE EXCEPTION 'drills require immutable linked evidence' USING ERRCODE = '55000';
    END IF;
END $$;

-- A missing JSON field must not turn a run into a NULL key or bypass the partial index.
ALTER TABLE recovery.governance_revision
    DROP CONSTRAINT expected_0010_kinds,
    DROP CONSTRAINT governance_revision_aggregate_type_check,
    ADD CONSTRAINT governance_revision_aggregate_type_check CHECK
        (aggregate_type IN ('security_incident','privacy_request','vendor_engagement','recovery_drill')),
    ADD CONSTRAINT recovery_drill_attempt_check CHECK (
        CASE WHEN aggregate_type <> 'recovery_drill' THEN true
             WHEN jsonb_typeof(state->'attempts') = 'array' THEN
                 (jsonb_array_length(state->'attempts') > 0
                  AND state #> '{attempts,-1,attempt}' = to_jsonb(jsonb_array_length(state->'attempts'))
                  AND response->>'action' IN ('request','approve','return','run','verify')) IS TRUE
             ELSE false END
    );

CREATE UNIQUE INDEX recovery_drill_run_once
    ON recovery.governance_revision (tenant_id, aggregate_id, (jsonb_array_length(state->'attempts')))
    WHERE aggregate_type = 'recovery_drill' AND response->>'action' = 'run';

-- Append-only metadata binding each synthetic recovery batch to its tenant,
-- integrity digests, and exact eight business-check baselines. Never stores
-- pickle bytes, backup payloads, PII, or credentials.
CREATE TABLE recovery.drill_batch (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    point_id uuid NOT NULL,
    label text NOT NULL CHECK (btrim(label) <> ''),
    datasets text[] NOT NULL CHECK (cardinality(datasets) > 0),
    batch_sha256 text NOT NULL CHECK (batch_sha256 ~ '^[0-9a-f]{64}$'),
    stored_sha256 text NOT NULL CHECK (stored_sha256 ~ '^[0-9a-f]{64}$'),
    expected_checks jsonb NOT NULL CHECK (
        (jsonb_typeof(expected_checks) = 'object'
        AND jsonb_typeof(expected_checks -> 'record_counts') = 'string'
        AND jsonb_typeof(expected_checks -> 'research_versions') = 'string'
        AND jsonb_typeof(expected_checks -> 'signature_evidence') = 'string'
        AND jsonb_typeof(expected_checks -> 'entitlements') = 'string'
        AND jsonb_typeof(expected_checks -> 'deliveries') = 'string'
        AND jsonb_typeof(expected_checks -> 'payments_paid') = 'string'
        AND jsonb_typeof(expected_checks -> 'refunds') = 'string'
        AND jsonb_typeof(expected_checks -> 'journal_balance') = 'string'
        AND (expected_checks - ARRAY[
            'record_counts', 'research_versions', 'signature_evidence', 'entitlements',
            'deliveries', 'payments_paid', 'refunds', 'journal_balance'
        ]) = '{}'::jsonb) IS TRUE
    ),
    taken_at timestamptz NOT NULL,
    synthetic boolean NOT NULL CHECK (synthetic IS TRUE),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, point_id),
    UNIQUE (tenant_id, point_id, batch_sha256)
);

ALTER TABLE recovery.drill_batch ENABLE ROW LEVEL SECURITY;
ALTER TABLE recovery.drill_batch FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON recovery.drill_batch TO longhao_m14
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_batch BEFORE UPDATE OR DELETE ON recovery.drill_batch
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON recovery.drill_batch
    FOR EACH STATEMENT EXECUTE FUNCTION core.reject_evidence_mutation();

REVOKE ALL ON recovery.drill_batch FROM PUBLIC;
GRANT SELECT (tenant_id, point_id, label, datasets, batch_sha256, stored_sha256, expected_checks, taken_at, synthetic, created_at),
      INSERT (tenant_id, point_id, label, datasets, batch_sha256, stored_sha256, expected_checks, taken_at, synthetic)
    ON recovery.drill_batch TO longhao_m14;

-- Append-only claim record committed before isolated restore begins.
-- An attempt without a matching recovery.drill_report represents an unknown outcome
-- and blocks re-execution across processes and retries (same key or new key).
CREATE TABLE recovery.drill_attempt (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    drill_id uuid NOT NULL,
    attempt integer NOT NULL CHECK (attempt > 0),
    point_id uuid NOT NULL,
    batch_sha256 text NOT NULL CHECK (batch_sha256 ~ '^[0-9a-f]{64}$'),
    synthetic boolean NOT NULL CHECK (synthetic IS TRUE),
    started_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, drill_id, attempt),
    UNIQUE (tenant_id, drill_id, attempt, point_id, batch_sha256),
    FOREIGN KEY (tenant_id, point_id, batch_sha256)
        REFERENCES recovery.drill_batch (tenant_id, point_id, batch_sha256)
);

ALTER TABLE recovery.drill_attempt ENABLE ROW LEVEL SECURITY;
ALTER TABLE recovery.drill_attempt FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON recovery.drill_attempt TO longhao_m14
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_attempt BEFORE UPDATE OR DELETE ON recovery.drill_attempt
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON recovery.drill_attempt
    FOR EACH STATEMENT EXECUTE FUNCTION core.reject_evidence_mutation();

REVOKE ALL ON recovery.drill_attempt FROM PUBLIC;
GRANT SELECT (tenant_id, drill_id, attempt, point_id, batch_sha256, synthetic, started_at, created_at),
      INSERT (tenant_id, drill_id, attempt, point_id, batch_sha256, synthetic, started_at)
    ON recovery.drill_attempt TO longhao_m14;

-- Append-only original drill report committed independently of command bus commit,
-- so a transaction failure on audit/outbox/receipt/revision never loses the report
-- or causes the isolated restore to run a second time.
CREATE TABLE recovery.drill_report (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    drill_id uuid NOT NULL,
    attempt integer NOT NULL CHECK (attempt > 0),
    point_id uuid NOT NULL,
    batch_sha256 text NOT NULL CHECK (batch_sha256 ~ '^[0-9a-f]{64}$'),
    synthetic boolean NOT NULL CHECK (synthetic IS TRUE),
    report jsonb NOT NULL CHECK (jsonb_typeof(report) = 'object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, drill_id, attempt),
    FOREIGN KEY (tenant_id, drill_id, attempt, point_id, batch_sha256)
        REFERENCES recovery.drill_attempt (tenant_id, drill_id, attempt, point_id, batch_sha256)
);

ALTER TABLE recovery.drill_report ENABLE ROW LEVEL SECURITY;
ALTER TABLE recovery.drill_report FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON recovery.drill_report TO longhao_m14
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_report BEFORE UPDATE OR DELETE ON recovery.drill_report
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON recovery.drill_report
    FOR EACH STATEMENT EXECUTE FUNCTION core.reject_evidence_mutation();

REVOKE ALL ON recovery.drill_report FROM PUBLIC;
GRANT SELECT (tenant_id, drill_id, attempt, point_id, batch_sha256, synthetic, report, created_at),
      INSERT (tenant_id, drill_id, attempt, point_id, batch_sha256, synthetic, report)
    ON recovery.drill_report TO longhao_m14;

COMMIT;
