-- UC-21-D/E/F proposal only. Apply after the platform migrations.
BEGIN;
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
CREATE POLICY tenant_isolation ON recovery.governance_revision
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_revision BEFORE UPDATE OR DELETE ON recovery.governance_revision
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
COMMIT;
