-- UX5-AUDIT W01/W04 proposal. Apply after 0001..0004 and UX4 001_audit_plan.sql.
-- Only authenticated handlers supply verified declarations and sampling decisions.
BEGIN;

CREATE TABLE internal_audit.population (
  tenant_id uuid NOT NULL,
  plan_id uuid NOT NULL,
  selection_version integer NOT NULL CHECK (selection_version > 0),
  approval_record_id uuid NOT NULL,
  as_of timestamptz NOT NULL CHECK (isfinite(as_of)),
  -- Preserve the approved order and exact canonical UTF-8 input to digest().
  scope_json text NOT NULL,
  scope_sha256 char(64) NOT NULL CHECK (scope_sha256 = encode(sha256(convert_to(scope_json, 'UTF8')), 'hex')),
  source_version text NOT NULL CHECK (source_version ~ '[^[:space:]]'),
  complete boolean NOT NULL CHECK (complete),
  outcomes text[] NOT NULL CHECK (outcomes = ARRAY['denied','failed','success']),
  population_count bigint NOT NULL,
  denied_count bigint NOT NULL CHECK (denied_count >= 0),
  failed_count bigint NOT NULL CHECK (failed_count > 0),
  success_count bigint NOT NULL CHECK (success_count > 0),
  manifest_asset_id uuid NOT NULL,
  manifest_sha256 char(64) NOT NULL CHECK (manifest_sha256 ~ '^[a-f0-9]{64}$'),
  population_sha256 char(64) NOT NULL CHECK (population_sha256 ~ '^[a-f0-9]{64}$'),
  method text NOT NULL CHECK (method = 'sha256-rank-v1'),
  seed text NOT NULL CHECK (seed ~ '[^[:space:]]'),
  sample_size smallint NOT NULL CHECK (sample_size BETWEEN 1 AND 500 AND sample_size <= population_count),
  CHECK (population_count = denied_count + failed_count + success_count),
  PRIMARY KEY (tenant_id, plan_id, selection_version),
  -- One frozen basis per UX4 approval. No implicit reselection or replacement.
  UNIQUE (tenant_id, plan_id),
  UNIQUE (tenant_id, plan_id, selection_version, sample_size),
  UNIQUE (tenant_id, plan_id, selection_version, population_sha256, sample_size),
  FOREIGN KEY (tenant_id, plan_id) REFERENCES internal_audit.plan(tenant_id, id),
  FOREIGN KEY (tenant_id, plan_id, approval_record_id) REFERENCES internal_audit.record(tenant_id, plan_id, id),
  FOREIGN KEY (tenant_id, manifest_asset_id) REFERENCES core.object_asset(tenant_id, id)
);

-- Persist all winners on first capture, including those not collected yet.
CREATE TABLE internal_audit.selection (
  tenant_id uuid NOT NULL,
  plan_id uuid NOT NULL,
  selection_version integer NOT NULL,
  sample_size smallint NOT NULL,
  selection_rank smallint NOT NULL CHECK (selection_rank BETWEEN 1 AND sample_size),
  source_event_id uuid NOT NULL,
  event_version bigint NOT NULL CHECK (event_version > 0),
  source_sha256 char(64) NOT NULL CHECK (source_sha256 ~ '^[a-f0-9]{64}$'),
  PRIMARY KEY (tenant_id, plan_id, selection_version, selection_rank),
  UNIQUE (tenant_id, plan_id, selection_version, source_event_id),
  UNIQUE (tenant_id, plan_id, selection_version, source_event_id, source_sha256),
  FOREIGN KEY (tenant_id, plan_id, selection_version, sample_size)
    REFERENCES internal_audit.population(tenant_id, plan_id, selection_version, sample_size)
);

-- UX4 sample remains the sole original. Tie its ID, source and hash together.
CREATE UNIQUE INDEX audit_sample_identity ON internal_audit.sample
  (tenant_id, plan_id, id, source_event_id, source_sha256);

CREATE TABLE internal_audit.sample_capture (
  tenant_id uuid NOT NULL,
  plan_id uuid NOT NULL,
  selection_version integer NOT NULL,
  capture_position smallint NOT NULL CHECK (capture_position BETWEEN 1 AND 500),
  sample_id uuid NOT NULL,
  source_event_id uuid NOT NULL,
  source_sha256 char(64) NOT NULL,
  selection_reason text NOT NULL CHECK (selection_reason ~ '[^[:space:]]' AND length(selection_reason) <= 1000),
  PRIMARY KEY (tenant_id, plan_id, selection_version, capture_position),
  UNIQUE (tenant_id, plan_id, sample_id),
  FOREIGN KEY (tenant_id, plan_id, selection_version, source_event_id, source_sha256)
    REFERENCES internal_audit.selection(tenant_id, plan_id, selection_version, source_event_id, source_sha256),
  FOREIGN KEY (tenant_id, plan_id, sample_id, source_event_id, source_sha256)
    REFERENCES internal_audit.sample(tenant_id, plan_id, id, source_event_id, source_sha256)
);

-- One seal per plan in UX4. The final position references the last capture
-- of this exact basis. The seal guard requires the whole ordered series.
CREATE TABLE internal_audit.sample_lock (
  tenant_id uuid NOT NULL,
  plan_id uuid NOT NULL,
  lock_version integer NOT NULL,
  selection_version integer NOT NULL,
  population_sha256 char(64) NOT NULL,
  sample_size smallint NOT NULL,
  seal_record_id uuid NOT NULL,
  locked_by uuid NOT NULL,
  locked_at timestamptz NOT NULL CHECK (isfinite(locked_at)),
  pack_sha256 char(64) NOT NULL CHECK (pack_sha256 ~ '^[a-f0-9]{64}$'),
  PRIMARY KEY (tenant_id, plan_id, lock_version),
  UNIQUE (tenant_id, plan_id, selection_version),
  CHECK (lock_version > selection_version),
  FOREIGN KEY (tenant_id, plan_id, selection_version, population_sha256, sample_size)
    REFERENCES internal_audit.population(tenant_id, plan_id, selection_version, population_sha256, sample_size),
  FOREIGN KEY (tenant_id, plan_id, selection_version, sample_size)
    REFERENCES internal_audit.sample_capture(tenant_id, plan_id, selection_version, capture_position),
  FOREIGN KEY (tenant_id, plan_id, seal_record_id) REFERENCES internal_audit.record(tenant_id, plan_id, id),
  FOREIGN KEY (tenant_id, locked_by) REFERENCES core.actor(tenant_id, id)
);

DO $$
DECLARE
  relation regclass;
BEGIN
  FOREACH relation IN ARRAY ARRAY['internal_audit.population'::regclass, 'internal_audit.selection'::regclass,
                                  'internal_audit.sample_capture'::regclass, 'internal_audit.sample_lock'::regclass]
  LOOP
    EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
    EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
    EXECUTE format('CREATE POLICY tenant_isolation ON %s USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())', relation);
    EXECUTE format('CREATE TRIGGER immutable_evidence BEFORE UPDATE OR DELETE ON %s FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', relation);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %s FOR EACH STATEMENT EXECUTE FUNCTION core.reject_evidence_mutation()', relation);
  END LOOP;
END $$;

COMMIT;
