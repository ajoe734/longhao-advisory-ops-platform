-- UX5-PRICING W01 proposal only. Apply once after 0001..0004 as migration owner.
-- Independent of quote-lifecycle.sql. Either may be applied first.
BEGIN;

CREATE TABLE contract.service_plan (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, id)
);
CREATE TRIGGER guard_row BEFORE UPDATE ON contract.service_plan
    FOR EACH ROW EXECUTE FUNCTION core.touch_version();

-- One row per accepted command, with the whole plan as it stood: every version,
-- its costs, its fee, cost, capacity and contract approvals, and its decisions.
CREATE TABLE contract.service_plan_history (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    plan_id uuid NOT NULL,
    aggregate_version integer NOT NULL,
    number integer NOT NULL CHECK (number > 0 AND number <= aggregate_version),
    digest char(64) NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    operation text NOT NULL CHECK (operation IN (
        'create_service_plan', 'edit_service_plan', 'revise_service_plan', 'submit_service_plan',
        'decide_service_plan', 'suspend_service_plan', 'resume_service_plan')),
    actor_id uuid NOT NULL,
    state jsonb NOT NULL,
    occurred_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, plan_id, aggregate_version),
    FOREIGN KEY (tenant_id, plan_id) REFERENCES contract.service_plan (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor (tenant_id, id),
    -- IS TRUE, because a missing key would make the comparison NULL and pass.
    CHECK ((state @> jsonb_build_object('version', aggregate_version)
        AND jsonb_array_length(state -> 'releases') = number
        AND state #> '{releases,-1,snapshot}' @> jsonb_build_object(
            'tenant_id', tenant_id, 'plan_id', plan_id, 'number', number)) IS TRUE)
);
CREATE INDEX ix_service_plan_history_actor ON contract.service_plan_history (tenant_id, actor_id);
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.service_plan_history
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
-- Advance the head first for CAS, but never commit a head without that exact state.
ALTER TABLE contract.service_plan ADD CONSTRAINT service_plan_current_state
    FOREIGN KEY (tenant_id, id, version)
    REFERENCES contract.service_plan_history (tenant_id, plan_id, aggregate_version)
    DEFERRABLE INITIALLY DEFERRED;

-- A version's content freezes when it is submitted. Only then does it claim its
-- offer label across plans, so an abandoned draft label stays available.
CREATE TABLE contract.service_plan_version (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    plan_id uuid NOT NULL,
    number integer NOT NULL CHECK (number > 0),
    digest char(64) NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    service_code text NOT NULL,
    offer_version text NOT NULL,
    aggregate_version integer NOT NULL,
    PRIMARY KEY (tenant_id, plan_id, number),
    UNIQUE (tenant_id, plan_id, digest),
    UNIQUE (tenant_id, service_code, offer_version),
    FOREIGN KEY (tenant_id, plan_id, aggregate_version)
        REFERENCES contract.service_plan_history (tenant_id, plan_id, aggregate_version)
);
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.service_plan_version
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

-- One verified original supports one decision in the tenant, on one frozen version.
CREATE TABLE contract.service_plan_decision (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    evidence_id text NOT NULL CHECK (evidence_id <> ''),
    plan_id uuid NOT NULL,
    version_digest char(64) NOT NULL,
    action text NOT NULL CHECK (action IN ('approve', 'return', 'suspend', 'resume')),
    aggregate_version integer NOT NULL,
    PRIMARY KEY (tenant_id, evidence_id),
    UNIQUE (tenant_id, plan_id, aggregate_version),
    FOREIGN KEY (tenant_id, plan_id, version_digest)
        REFERENCES contract.service_plan_version (tenant_id, plan_id, digest),
    FOREIGN KEY (tenant_id, plan_id, aggregate_version)
        REFERENCES contract.service_plan_history (tenant_id, plan_id, aggregate_version)
);
CREATE UNIQUE INDEX uq_service_plan_review ON contract.service_plan_decision (tenant_id, plan_id, version_digest)
    WHERE action IN ('approve', 'return');
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.service_plan_decision
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

ALTER TABLE contract.service_plan ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.service_plan FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.service_plan
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
ALTER TABLE contract.service_plan_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.service_plan_history FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.service_plan_history
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
ALTER TABLE contract.service_plan_version ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.service_plan_version FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.service_plan_version
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
ALTER TABLE contract.service_plan_decision ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.service_plan_decision FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.service_plan_decision
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());

GRANT SELECT, INSERT (tenant_id, id), UPDATE (updated_at) ON contract.service_plan TO longhao_m02;
GRANT SELECT, INSERT ON contract.service_plan_history, contract.service_plan_version,
    contract.service_plan_decision TO longhao_m02;

-- Separate from uq_pricing_command_key, whose quote operations do not overlap these.
CREATE UNIQUE INDEX uq_pricing_plan_command_key
    ON core.idempotency_record (tenant_id, idempotency_key)
    WHERE operation IN ('create_service_plan', 'edit_service_plan', 'revise_service_plan', 'submit_service_plan',
        'decide_service_plan', 'suspend_service_plan', 'resume_service_plan');

COMMIT;
