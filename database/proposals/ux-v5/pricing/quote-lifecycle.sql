-- UX5-PRICING W04/W05 proposal only. Apply once after 0001..0004 as migration owner.
BEGIN;

CREATE TABLE contract.quote (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    customer_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    preceding_contract_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id),
    FOREIGN KEY (tenant_id, opportunity_id) REFERENCES crm.opportunity (tenant_id, id),
    FOREIGN KEY (tenant_id, preceding_contract_id) REFERENCES contract.contract (tenant_id, id)
);
CREATE INDEX ix_quote_customer ON contract.quote (tenant_id, customer_id);
CREATE INDEX ix_quote_opportunity ON contract.quote (tenant_id, opportunity_id);
CREATE INDEX ix_quote_preceding ON contract.quote (tenant_id, preceding_contract_id);
CREATE TRIGGER guard_row BEFORE UPDATE ON contract.quote
    FOR EACH ROW EXECUTE FUNCTION core.touch_version();

CREATE TABLE contract.quote_evidence_binding (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    operation text NOT NULL CHECK (operation IN ('decide_quote', 'receive_quote_receipt')),
    evidence_id text NOT NULL CHECK (evidence_id <> ''),
    digest char(64) NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (tenant_id, operation, evidence_id),
    -- A history entry referencing an original must also match its first digest.
    UNIQUE (tenant_id, operation, evidence_id, digest)
);
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.quote_evidence_binding
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

CREATE TABLE contract.quote_history (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    quote_id uuid NOT NULL,
    aggregate_version integer NOT NULL,
    number integer NOT NULL CHECK (number > 0 AND number <= aggregate_version),
    maker_id uuid NOT NULL,
    digest char(64) NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    operation text NOT NULL,
    evidence_id text,
    state jsonb NOT NULL,
    occurred_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, quote_id, aggregate_version),
    FOREIGN KEY (tenant_id, quote_id) REFERENCES contract.quote (tenant_id, id),
    FOREIGN KEY (tenant_id, maker_id) REFERENCES core.actor (tenant_id, id),
    FOREIGN KEY (tenant_id, operation, evidence_id, digest)
        REFERENCES contract.quote_evidence_binding (tenant_id, operation, evidence_id, digest),
    CHECK ((operation IN ('create_quote', 'revise_quote', 'send_quote') AND evidence_id IS NULL)
        OR (operation IN ('decide_quote', 'receive_quote_receipt') AND evidence_id IS NOT NULL)),
    CHECK (state @> jsonb_build_object('version', aggregate_version,
        'snapshot', jsonb_build_object('tenant_id', tenant_id, 'quote_id', quote_id, 'number', number)))
);
CREATE INDEX ix_quote_history_number
    ON contract.quote_history (tenant_id, quote_id, number, aggregate_version DESC);
CREATE INDEX ix_quote_history_maker ON contract.quote_history (tenant_id, maker_id);
CREATE INDEX ix_quote_history_evidence
    ON contract.quote_history (tenant_id, operation, evidence_id) WHERE evidence_id IS NOT NULL;
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.quote_history
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
-- Advance the head first for CAS, but never commit a head without that exact snapshot.
ALTER TABLE contract.quote ADD CONSTRAINT quote_current_snapshot
    FOREIGN KEY (tenant_id, id, version)
    REFERENCES contract.quote_history (tenant_id, quote_id, aggregate_version)
    DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE contract.quote ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.quote FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.quote
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
ALTER TABLE contract.quote_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.quote_history FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.quote_history
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
ALTER TABLE contract.quote_evidence_binding ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.quote_evidence_binding FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.quote_evidence_binding
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());

GRANT SELECT, INSERT (tenant_id, id, customer_id, opportunity_id, preceding_contract_id),
    UPDATE (updated_at) ON contract.quote TO longhao_m02;
GRANT SELECT, INSERT ON contract.quote_history, contract.quote_evidence_binding TO longhao_m02;

-- Preserve the core actor+operation key. Only these commands share a stricter tenant key.
CREATE UNIQUE INDEX uq_pricing_command_key
    ON core.idempotency_record (tenant_id, idempotency_key)
    WHERE operation IN ('create_quote', 'revise_quote', 'send_quote', 'decide_quote', 'receive_quote_receipt');

CREATE TABLE contract.pricing_journal (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id), resource_id uuid NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('assessment','clarification','delivery')),
    version INTEGER NOT NULL CHECK (version > 0), actor_id uuid NOT NULL, command_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'), document TEXT NOT NULL, recorded_at timestamptz NOT NULL, outbox TEXT NOT NULL,
    FOREIGN KEY (tenant_id,actor_id) REFERENCES core.actor (tenant_id,id),
    PRIMARY KEY (tenant_id,resource_id,kind,version), UNIQUE (tenant_id,command_key)
);
ALTER TABLE contract.pricing_journal ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.pricing_journal FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.pricing_journal
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.pricing_journal
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
GRANT SELECT, INSERT ON contract.pricing_journal TO longhao_m02;

COMMIT;
