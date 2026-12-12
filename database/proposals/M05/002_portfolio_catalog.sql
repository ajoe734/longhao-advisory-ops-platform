-- UX4-CATALOG proposal only. The data steward assigns the shared migration number.
-- Pantheon remains the authority for investment-company legal entity, pool,
-- agent, portfolio, positions, risk and performance facts.  This schema owns
-- only the immutable received snapshot and LongGood's listing-review trail.
SET TIME ZONE 'UTC';

CREATE SCHEMA IF NOT EXISTS catalog;

CREATE TABLE IF NOT EXISTS catalog.portfolio_snapshot (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL,
  external_event_id uuid NOT NULL,
  external_portfolio_id text NOT NULL,
  snapshot_version integer NOT NULL CHECK (snapshot_version > 0),
  source_occurred_at timestamptz NOT NULL,
  received_at timestamptz NOT NULL,
  legal_entity_snapshot jsonb NOT NULL,
  pool_snapshot jsonb NOT NULL,
  agent_snapshot jsonb NOT NULL,
  portfolio_snapshot jsonb NOT NULL,
  risk_snapshot jsonb NOT NULL,
  performance_snapshot jsonb NOT NULL,
  client_description jsonb NOT NULL,
  source_snapshot_sha256 char(64) NOT NULL CHECK (source_snapshot_sha256 ~ '^[a-f0-9]{64}$'),
  integrity_codes jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(integrity_codes) = 'array'),
  listing_state text NOT NULL CHECK (listing_state IN ('pending_product','pending_research','pending_compliance','approved','changes_requested','paused','quarantined')),
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ux_catalog_source_event UNIQUE (tenant_id, external_event_id),
  CONSTRAINT ux_catalog_portfolio_snapshot_version UNIQUE (tenant_id, external_portfolio_id, snapshot_version),
  CONSTRAINT catalog_model_pool_only CHECK (
    CASE WHEN listing_state = 'quarantined' THEN integrity_codes <> '[]'::jsonb
    ELSE integrity_codes = '[]'::jsonb AND COALESCE(
      pool_snapshot ->> 'capital_owner' = 'pantheon_investment_company'
      AND (pool_snapshot -> 'member_assets_included') = 'false'::jsonb
      AND portfolio_snapshot ->> 'portfolio_kind' = 'model',
      false
    )
    END
  )
);

CREATE TABLE IF NOT EXISTS catalog.portfolio_listing_review (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL,
  portfolio_snapshot_id uuid NOT NULL REFERENCES catalog.portfolio_snapshot(id),
  actor_id uuid NOT NULL,
  role_code text NOT NULL CHECK (role_code IN ('product_operator','research_supervisor','compliance_reviewer','compliance_supervisor')),
  action text NOT NULL CHECK (action IN ('product_verified','research_verified','compliance_approved','request_changes','pause')),
  reason_code text NOT NULL,
  evidence_ref text NOT NULL,
  note text,
  decided_at timestamptz NOT NULL
);

-- Source facts are immutable after receipt.  State, version and updated_at are
-- the only mutable listing fields; reviews are append-only evidence rows.
CREATE OR REPLACE FUNCTION catalog.guard_portfolio_snapshot_source()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.external_event_id IS DISTINCT FROM NEW.external_event_id
     OR OLD.external_portfolio_id IS DISTINCT FROM NEW.external_portfolio_id
     OR OLD.snapshot_version IS DISTINCT FROM NEW.snapshot_version
     OR OLD.source_occurred_at IS DISTINCT FROM NEW.source_occurred_at
     OR OLD.received_at IS DISTINCT FROM NEW.received_at
     OR OLD.legal_entity_snapshot IS DISTINCT FROM NEW.legal_entity_snapshot
     OR OLD.pool_snapshot IS DISTINCT FROM NEW.pool_snapshot
     OR OLD.agent_snapshot IS DISTINCT FROM NEW.agent_snapshot
     OR OLD.portfolio_snapshot IS DISTINCT FROM NEW.portfolio_snapshot
     OR OLD.risk_snapshot IS DISTINCT FROM NEW.risk_snapshot
     OR OLD.performance_snapshot IS DISTINCT FROM NEW.performance_snapshot
     OR OLD.client_description IS DISTINCT FROM NEW.client_description
     OR OLD.source_snapshot_sha256 IS DISTINCT FROM NEW.source_snapshot_sha256
     OR OLD.integrity_codes IS DISTINCT FROM NEW.integrity_codes THEN
    RAISE EXCEPTION 'Pantheon source snapshot facts are immutable' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS catalog_guard_portfolio_snapshot_source ON catalog.portfolio_snapshot;
CREATE TRIGGER catalog_guard_portfolio_snapshot_source
BEFORE UPDATE ON catalog.portfolio_snapshot
FOR EACH ROW EXECUTE FUNCTION catalog.guard_portfolio_snapshot_source();

-- Listing reviews are evidence, not editable workflow notes.  A correction or
-- pause appends a new decision; it must never rewrite the maker/checker trail.
CREATE OR REPLACE FUNCTION catalog.guard_portfolio_listing_review_append_only()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'catalog portfolio listing reviews are append-only' USING ERRCODE = '23514';
END;
$$;

DROP TRIGGER IF EXISTS catalog_guard_portfolio_listing_review_append_only ON catalog.portfolio_listing_review;
CREATE TRIGGER catalog_guard_portfolio_listing_review_append_only
BEFORE UPDATE OR DELETE ON catalog.portfolio_listing_review
FOR EACH ROW EXECUTE FUNCTION catalog.guard_portfolio_listing_review_append_only();
