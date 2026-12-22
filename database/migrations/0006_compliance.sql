-- UC-18. Apply once after 0005 under the migration runner's lock.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';

-- Both proposal generations used this schema. Never infer ownership or
-- silently attach an empty ledger alongside existing evidence.
DO $$
BEGIN
    IF to_regclass('aml.audit_link') IS NULL OR to_regnamespace('compliance') IS NOT NULL THEN
        RAISE EXCEPTION '0006 requires a clean 0005 baseline without a compliance schema'
            USING ERRCODE = '55000';
    END IF;
END $$;

CREATE SCHEMA compliance;

-- One append per command. Keep the domain state once and only the additional
-- response fields needed to reproduce the original projection.
CREATE TABLE compliance.command_revision (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    aggregate_type text NOT NULL CHECK (aggregate_type IN ('compliance_material', 'compliance_policy')),
    aggregate_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    ordinal bigint GENERATED ALWAYS AS IDENTITY,
    state jsonb NOT NULL CHECK (jsonb_typeof(state) = 'object'),
    projection jsonb NOT NULL CHECK (jsonb_typeof(projection) = 'object'),
    receipt_id uuid NOT NULL,
    audit_id uuid NOT NULL,
    event_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, aggregate_type, aggregate_id, version),
    UNIQUE (tenant_id, receipt_id),
    UNIQUE (tenant_id, audit_id),
    UNIQUE (tenant_id, event_id),
    FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record(tenant_id, id),
    FOREIGN KEY (tenant_id, audit_id) REFERENCES core.audit_event(tenant_id, id),
    FOREIGN KEY (tenant_id, event_id) REFERENCES core.outbox(tenant_id, event_id),
    CHECK (CASE WHEN aggregate_type = 'compliance_policy'
           THEN aggregate_id = tenant_id AND state @> jsonb_build_object('version', version + 1)
           ELSE state @> jsonb_build_object('version', version, 'id', aggregate_id, 'tenant_id', tenant_id) END)
);
CREATE INDEX compliance_material_queue ON compliance.command_revision (tenant_id, ordinal)
    WHERE aggregate_type = 'compliance_material' AND version = 1;
ALTER TABLE compliance.command_revision ENABLE ROW LEVEL SECURITY;
ALTER TABLE compliance.command_revision FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON compliance.command_revision
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER immutable_command_revision BEFORE UPDATE OR DELETE ON compliance.command_revision
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

REVOKE ALL ON SCHEMA compliance FROM PUBLIC;
REVOKE ALL ON compliance.command_revision FROM PUBLIC;
GRANT USAGE ON SCHEMA compliance TO longhao_m14;
GRANT SELECT, INSERT ON compliance.command_revision TO longhao_m14;
COMMIT;
