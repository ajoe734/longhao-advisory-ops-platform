-- M05 proposal only. The data steward assigns the shared migration number.
-- UC-05 Decision Inbox local SQLite adapter mirrors these M05-owned facts;
-- this proposal is the production PostgreSQL target, not an applied migration.
SET TIME ZONE 'UTC';

CREATE TABLE IF NOT EXISTS research.decision_case (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  external_event_id uuid NOT NULL,
  payload_sha256 char(64) NOT NULL,
  portfolio_kind text NOT NULL CHECK (portfolio_kind IN ('model', 'member')),
  portfolio_ref text NOT NULL,
  source_json jsonb NOT NULL,
  event_json jsonb NOT NULL,
  holding_changes_json jsonb NOT NULL,
  state text NOT NULL CHECK (state IN ('received', 'opened', 'needs_evidence', 'returned', 'handed_off')),
  version bigint NOT NULL CHECK (version > 0),
  owner_actor_id uuid NULL,
  candidate_id uuid NULL REFERENCES research.candidate(id),
  review_case_id uuid NULL,
  linked_research_json jsonb NULL,
  received_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, external_event_id),
  CHECK (payload_sha256 ~ '^[a-f0-9]{64}$')
);

CREATE TABLE IF NOT EXISTS research.decision_ingest_receipt (
  tenant_id uuid NOT NULL,
  integration_actor_id uuid NOT NULL,
  idempotency_key text NOT NULL,
  external_event_id uuid NOT NULL,
  payload_sha256 char(64) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, integration_actor_id, idempotency_key),
  FOREIGN KEY (tenant_id, external_event_id) REFERENCES research.decision_case(tenant_id, external_event_id),
  CHECK (length(idempotency_key) BETWEEN 8 AND 128),
  CHECK (payload_sha256 ~ '^[a-f0-9]{64}$')
);

CREATE TABLE IF NOT EXISTS research.decision_source_quarantine (
  tenant_id uuid NOT NULL,
  external_event_id uuid NOT NULL,
  payload_sha256 char(64) NOT NULL,
  reason_code text NOT NULL,
  received_at timestamptz NOT NULL,
  resolved_at timestamptz NULL,
  correlation_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, external_event_id, payload_sha256),
  CHECK (payload_sha256 ~ '^[a-f0-9]{64}$')
);

CREATE TABLE IF NOT EXISTS research.decision_conflict (
  tenant_id uuid NOT NULL,
  decision_case_id uuid NOT NULL,
  payload_sha256 char(64) NOT NULL,
  event_version integer NOT NULL CHECK (event_version > 0),
  received_at timestamptz NOT NULL,
  resolved_at timestamptz NULL,
  PRIMARY KEY (tenant_id, decision_case_id, payload_sha256),
  FOREIGN KEY (tenant_id, decision_case_id) REFERENCES research.decision_case(tenant_id, id),
  CHECK (payload_sha256 ~ '^[a-f0-9]{64}$')
);

CREATE TABLE IF NOT EXISTS research.decision_role_history (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  decision_case_id uuid NOT NULL,
  action text NOT NULL,
  actor_id uuid NOT NULL,
  actor_role text NOT NULL CHECK (actor_role IN ('pantheon_adapter', 'analyst', 'research_supervisor')),
  next_role text NULL CHECK (next_role IS NULL OR next_role IN ('pantheon_adapter', 'analyst', 'research_supervisor')),
  reason text NULL,
  correlation_id uuid NOT NULL,
  recorded_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, decision_case_id) REFERENCES research.decision_case(tenant_id, id)
);

CREATE TABLE IF NOT EXISTS research.decision_action_receipt (
  tenant_id uuid NOT NULL,
  actor_id uuid NOT NULL,
  idempotency_key text NOT NULL,
  request_sha256 char(64) NOT NULL,
  response_json jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, actor_id, idempotency_key),
  CHECK (length(idempotency_key) BETWEEN 8 AND 128),
  CHECK (request_sha256 ~ '^[a-f0-9]{64}$')
);

-- Command handlers insert the case/receipt/history, core audit record and
-- `decision.case_changed` outbox event in one database transaction. The
-- worker reads only committed outbox rows; M06 remains a consumer and never
-- writes these M05-owned tables directly.
COMMENT ON TABLE research.decision_case IS 'UC-05 accepted model/member decision event; source event and payload are immutable after acceptance.';
COMMENT ON TABLE research.decision_source_quarantine IS 'Unverifiable member binding or same-event different-hash receipt; retains no mutable replacement of the original event.';
COMMENT ON TABLE research.decision_action_receipt IS 'Actor-scoped command idempotency response; replay returns its original receipt across process recovery.';
