-- UC-21-D/E/F. Apply once after 0001-0009 under the migration runner's lock.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';

-- Never adopt a proposal namespace, even if empty or apparently identical.
DO $$
BEGIN
    IF to_regclass('kyc.m03_state_revision') IS NULL
       OR to_regclass('finance.payable_history') IS NULL
       OR to_regnamespace('recovery') IS NOT NULL THEN
        RAISE EXCEPTION '0010 requires a clean 0009 baseline without a recovery schema'
            USING ERRCODE = '55000';
    END IF;
END $$;

CREATE SCHEMA recovery;

-- One immutable snapshot per command. The key receipt in core contains only a
-- locator. The original response stays here even after later case transitions.
CREATE TABLE recovery.governance_revision (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    aggregate_type text NOT NULL CHECK (aggregate_type IN
        ('security_incident', 'privacy_request', 'vendor_engagement')),
    aggregate_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    state jsonb NOT NULL CHECK (jsonb_typeof(state) = 'object'),
    response jsonb NOT NULL CHECK (jsonb_typeof(response) = 'object'),
    receipt_id uuid NOT NULL,
    audit_id uuid NOT NULL,
    event_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, aggregate_type, aggregate_id, version),
    UNIQUE (tenant_id, receipt_id),
    UNIQUE (tenant_id, audit_id),
    UNIQUE (tenant_id, event_id),
    FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record(tenant_id, id),
    FOREIGN KEY (tenant_id, audit_id) REFERENCES core.audit_event(tenant_id, id),
    FOREIGN KEY (tenant_id, event_id) REFERENCES core.outbox(tenant_id, event_id)
);
ALTER TABLE recovery.governance_revision ENABLE ROW LEVEL SECURITY;
ALTER TABLE recovery.governance_revision FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON recovery.governance_revision TO longhao_m14
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_revision BEFORE UPDATE OR DELETE ON recovery.governance_revision
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON recovery.governance_revision
    FOR EACH STATEMENT EXECUTE FUNCTION core.reject_evidence_mutation();

REVOKE ALL ON SCHEMA recovery FROM PUBLIC;
REVOKE ALL ON recovery.governance_revision FROM PUBLIC;
GRANT USAGE ON SCHEMA recovery TO longhao_m14;
-- The repository writes the audit link but never reads it. Only the DB timestamps a revision.
GRANT SELECT (tenant_id, aggregate_type, aggregate_id, version, state, response, receipt_id, event_id),
      INSERT (tenant_id, aggregate_type, aggregate_id, version, state, response, receipt_id, audit_id, event_id)
    ON recovery.governance_revision TO longhao_m14;
COMMIT;
