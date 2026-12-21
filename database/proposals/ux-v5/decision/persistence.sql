-- Steward proposal only. Apply after database/migrations/0001..0005.
-- Independent of database/proposals/M05/002_decision_inbox.sql, which
-- predates UX5-DECISION-DEV-2..4 and is missing the source_block/conflict
-- query/quarantine columns those cards introduced; this proposal is derived
-- from the current apps/api/src/modules/decision/{repository,service}.py
-- shape instead of extending that outdated schema.
BEGIN;

-- One mutable aggregate row per decision case. `state` holds the exact
-- projection apps/api/src/modules/decision/repository.py's
-- `_case_to_json`/`_case_from_json` already produce and consume (event,
-- changes, conflicts, timeline, source_block/history, ...); `version` is
-- the same optimistic-concurrency field the service increments on every
-- mutation (DecisionCase.version) and is checked as a database CAS on
-- update, never only in application memory.
CREATE TABLE research.decision_case (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL,
    event_id uuid NOT NULL,
    payload_sha256 char(64) NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    version integer NOT NULL CHECK (version > 0),
    state jsonb NOT NULL CHECK (jsonb_typeof(state) = 'object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, event_id),
    CHECK (state @> jsonb_build_object(
        'id', id, 'version', version, 'source', jsonb_build_object('tenant_id', tenant_id),
        'event', jsonb_build_object('event_id', event_id, 'payload_sha256', payload_sha256)
    ))
);
ALTER TABLE research.decision_case ENABLE ROW LEVEL SECURITY;
ALTER TABLE research.decision_case FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON research.decision_case
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());

-- Missing/inactive member bindings go here before a case exists. The
-- original receipt survives resolution. Conflicting resends of an existing
-- case, authority queries and withdrawal history live in decision_case.state.
CREATE TABLE research.decision_source_quarantine (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    event_id uuid NOT NULL,
    payload_sha256 char(64) NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    state jsonb NOT NULL CHECK (jsonb_typeof(state) = 'object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, event_id, payload_sha256),
    CHECK (state @> jsonb_build_object('event_id', event_id, 'payload_sha256', payload_sha256))
);
ALTER TABLE research.decision_source_quarantine ENABLE ROW LEVEL SECURITY;
ALTER TABLE research.decision_source_quarantine FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON research.decision_source_quarantine
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());

-- core.idempotency_record is shared by all modules. Keep only a locator
-- there. The original action result includes research and member data.
CREATE TABLE research.decision_action_response (
    tenant_id uuid NOT NULL,
    receipt_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    request_sha256 char(64) NOT NULL,
    response jsonb NOT NULL CHECK (jsonb_typeof(response) = 'object'),
    PRIMARY KEY (tenant_id, receipt_id),
    FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record(tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor(tenant_id, id),
    CHECK (response @> jsonb_build_object('tenant_id', tenant_id))
);
ALTER TABLE research.decision_action_response ENABLE ROW LEVEL SECURITY;
ALTER TABLE research.decision_action_response FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON research.decision_action_response
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());

GRANT SELECT, INSERT ON research.decision_action_response TO longhao_m05;
GRANT SELECT, INSERT, UPDATE ON research.decision_case, research.decision_source_quarantine TO longhao_m05;
COMMIT;
