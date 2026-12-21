-- Steward proposal only. Apply after database/migrations/0001..0004.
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
    UNIQUE (tenant_id, event_id)
);
ALTER TABLE research.decision_case ENABLE ROW LEVEL SECURITY;
ALTER TABLE research.decision_case FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON research.decision_case
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());

-- A resend whose content hash differs from the open case is quarantined
-- here until retain_original or a later authority query resolves it.
-- `state` mirrors the in-memory quarantine row exactly (event_id,
-- payload_sha256, reason_code, received_at, resolved_at, correlation_id,
-- source_time, and -- once DecisionInbox._query has run -- queried_at,
-- query_state, query_reason, authority_sha256). The row mutates in place
-- (only resolved_at/queried_at change after the initial insert), so this
-- is a narrow second mutable table rather than an append-only ledger.
CREATE TABLE research.decision_source_quarantine (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    event_id uuid NOT NULL,
    payload_sha256 char(64) NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    state jsonb NOT NULL CHECK (jsonb_typeof(state) = 'object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, event_id, payload_sha256)
);
ALTER TABLE research.decision_source_quarantine ENABLE ROW LEVEL SECURITY;
ALTER TABLE research.decision_source_quarantine FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON research.decision_source_quarantine
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());

-- No module-local idempotency or audit/outbox tables are created. The
-- ingest transport key (tenant, integration_actor_id, idempotency_key) and
-- the action command key (tenant, actor_id, idempotency_key) both live in
-- the platform's shared core.idempotency_record, distinguished only by
-- `operation` ('decision_ingest' / 'decision_action'); `request_sha256`
-- carries the event digest or the command fingerprint respectively, and
-- `redacted_response` carries the small locator/response payload needed to
-- replay a duplicate exactly. core.audit_event and core.outbox (already
-- RLS-enabled by 0001/0002) hold every decision audit row and
-- "decision.case_changed" outbox envelope directly, with
-- resource_type/aggregate_type='decision_case' and producer='M05'. Schema
-- USAGE on `research` and privileges on these three core tables already
-- exist for longhao_m05 from database/migrations/0004_database_roles.sql;
-- only the two new tables above need their own grants.
GRANT SELECT, INSERT, UPDATE ON research.decision_case, research.decision_source_quarantine TO longhao_m05;
COMMIT;
