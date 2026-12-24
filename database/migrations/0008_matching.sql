-- UC-03. Apply once under the migration runner's lock. 0007 belongs to audit.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';

-- The experimental store used the same name. Ownership and history must be
-- reconciled separately, even when the existing table appears empty or identical.
DO $$
BEGIN
    IF to_regclass('kyc.m03_state_revision') IS NOT NULL THEN
        RAISE EXCEPTION '0008 refuses existing kyc.m03_state_revision; preserve evidence for reconciliation'
            USING ERRCODE = '55000';
    END IF;
    IF to_regclass('compliance.command_revision') IS NULL THEN
        RAISE EXCEPTION '0008 requires the numbered baseline through 0006'
            USING ERRCODE = '55000';
    END IF;
END $$;

CREATE TABLE kyc.m03_state_revision (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    collection text NOT NULL CHECK (collection IN (
        'submissions', 'documents', 'assessments', 'refresh_cases', 'signed_applications',
        'audit_events', 'outbox', 'inbox', 'idempotency', 'matching_workspaces',
        'automation_runs', 'automation_reviews', 'suitability_overrides'
    )),
    key_digest text NOT NULL CHECK (key_digest ~ '^[0-9a-f]{64}$'),
    revision bigint NOT NULL CHECK (revision >= 1),
    ordinal bigint GENERATED ALWAYS AS IDENTITY,
    format_version smallint NOT NULL CHECK (format_version = 1),
    key_ref text NOT NULL CHECK (length(key_ref) BETWEEN 1 AND 512),
    ciphertext bytea NOT NULL CHECK (octet_length(ciphertext) > 0),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, collection, key_digest, revision),
    CHECK (revision = 1 OR collection NOT IN (
        'audit_events', 'idempotency', 'automation_runs', 'automation_reviews', 'suitability_overrides'
    ))
);
ALTER TABLE kyc.m03_state_revision ENABLE ROW LEVEL SECURITY;
ALTER TABLE kyc.m03_state_revision FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON kyc.m03_state_revision
    TO longhao_m03 USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON kyc.m03_state_revision
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
REVOKE ALL ON kyc.m03_state_revision FROM PUBLIC;
GRANT SELECT, INSERT ON kyc.m03_state_revision TO longhao_m03;
COMMIT;
