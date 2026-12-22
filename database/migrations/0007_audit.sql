-- UC-20. Only authenticated handlers supply verified declarations and decisions.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';

-- Both proposal generations used internal_audit. Refuse even an empty overlay.
DO $$
BEGIN
  IF to_regclass('compliance.command_revision') IS NULL
     OR to_regnamespace('internal_audit') IS NOT NULL THEN
    RAISE EXCEPTION '0007 requires a clean 0006 baseline without an internal_audit schema'
      USING ERRCODE = '55000';
  END IF;
END $$;

CREATE SCHEMA internal_audit;

CREATE TABLE internal_audit.plan (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  plan_kind text NOT NULL CHECK (plan_kind IN ('annual','project')),
  status text NOT NULL CHECK (status IN ('draft','fieldwork','evidence_ready','reported')),
  lead_id uuid NOT NULL,
  reviewer_id uuid NOT NULL,
  period_start date NOT NULL,
  period_end date NOT NULL CHECK (period_end > period_start),
  scope_sha256 char(64) NOT NULL CHECK (scope_sha256 ~ '^[a-f0-9]{64}$'),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, id),
  CHECK (lead_id <> reviewer_id),
  FOREIGN KEY (tenant_id, lead_id) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, reviewer_id) REFERENCES core.actor(tenant_id, id)
);

CREATE TABLE internal_audit.scope (
  tenant_id uuid NOT NULL,
  plan_id uuid NOT NULL,
  source_type text NOT NULL,
  subject_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, plan_id, source_type, subject_id),
  FOREIGN KEY (tenant_id, plan_id) REFERENCES internal_audit.plan(tenant_id, id)
);

CREATE TABLE internal_audit.sample (
  tenant_id uuid NOT NULL,
  plan_id uuid NOT NULL,
  id uuid NOT NULL,
  source_type text NOT NULL,
  subject_id uuid NOT NULL,
  source_event_id uuid NOT NULL,
  source_sha256 char(64) NOT NULL CHECK (source_sha256 ~ '^[a-f0-9]{64}$'),
  snapshot_asset_id uuid NOT NULL,
  collector_id uuid NOT NULL,
  collected_at timestamptz NOT NULL,
  collection_minutes smallint NOT NULL CHECK (collection_minutes BETWEEN 1 AND 1440),
  PRIMARY KEY (tenant_id, plan_id, id),
  UNIQUE (tenant_id, plan_id, source_event_id),
  FOREIGN KEY (tenant_id, plan_id, source_type, subject_id)
    REFERENCES internal_audit.scope(tenant_id, plan_id, source_type, subject_id),
  FOREIGN KEY (tenant_id, snapshot_asset_id) REFERENCES core.object_asset(tenant_id, id),
  FOREIGN KEY (tenant_id, collector_id) REFERENCES core.actor(tenant_id, id)
);

CREATE TABLE internal_audit.record (
  tenant_id uuid NOT NULL,
  plan_id uuid NOT NULL,
  id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('approval','seal','workpaper','finding','remediation','review','report')),
  parent_record_id uuid,
  actor_id uuid NOT NULL,
  document_asset_id uuid NOT NULL,
  document_sha256 char(64) NOT NULL CHECK (document_sha256 ~ '^[a-f0-9]{64}$'),
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, plan_id, id),
  FOREIGN KEY (tenant_id, plan_id) REFERENCES internal_audit.plan(tenant_id, id),
  FOREIGN KEY (tenant_id, plan_id, parent_record_id) REFERENCES internal_audit.record(tenant_id, plan_id, id),
  FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, document_asset_id) REFERENCES core.object_asset(tenant_id, id)
);
CREATE UNIQUE INDEX audit_one_immutable_record_per_plan ON internal_audit.record (tenant_id, plan_id, kind)
WHERE kind IN ('approval','seal','report');
CREATE INDEX audit_record_parent_idx ON internal_audit.record (tenant_id, plan_id, parent_record_id);
CREATE TRIGGER audit_plan_version BEFORE UPDATE ON internal_audit.plan
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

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
  -- One frozen basis per approval. No implicit reselection or replacement.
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

-- The sample is the sole original. Tie its ID, source and hash together.
CREATE UNIQUE INDEX audit_sample_identity ON internal_audit.sample
  (tenant_id, plan_id, id, source_event_id, source_sha256);

CREATE TABLE internal_audit.sample_capture (
  tenant_id uuid NOT NULL,
  plan_id uuid NOT NULL,
  selection_version integer NOT NULL,
  capture_position smallint NOT NULL CHECK (capture_position BETWEEN 1 AND 500),
  capture_version integer NOT NULL,
  sample_id uuid NOT NULL,
  source_event_id uuid NOT NULL,
  source_sha256 char(64) NOT NULL,
  selection_reason text NOT NULL CHECK (selection_reason ~ '[^[:space:]]' AND length(selection_reason) <= 1000),
  CHECK (capture_version >= selection_version AND (capture_position = 1) = (capture_version = selection_version)),
  PRIMARY KEY (tenant_id, plan_id, selection_version, capture_position),
  UNIQUE (tenant_id, plan_id, capture_version),
  UNIQUE (tenant_id, plan_id, sample_id),
  FOREIGN KEY (tenant_id, plan_id, selection_version, source_event_id, source_sha256)
    REFERENCES internal_audit.selection(tenant_id, plan_id, selection_version, source_event_id, source_sha256),
  FOREIGN KEY (tenant_id, plan_id, sample_id, source_event_id, source_sha256)
    REFERENCES internal_audit.sample(tenant_id, plan_id, id, source_event_id, source_sha256)
);

-- One seal per plan. The final position references the last capture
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
  FOREACH relation IN ARRAY ARRAY[
    'internal_audit.plan'::regclass, 'internal_audit.scope'::regclass,
    'internal_audit.sample'::regclass, 'internal_audit.record'::regclass,
    'internal_audit.population'::regclass, 'internal_audit.selection'::regclass,
    'internal_audit.sample_capture'::regclass, 'internal_audit.sample_lock'::regclass
  ] LOOP
    EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
    EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
    EXECUTE format('CREATE POLICY tenant_isolation ON %s USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())', relation);
    IF relation <> 'internal_audit.plan'::regclass THEN
      EXECUTE format('CREATE TRIGGER immutable_evidence BEFORE UPDATE OR DELETE ON %s FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', relation);
      EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %s FOR EACH STATEMENT EXECUTE FUNCTION core.reject_evidence_mutation()', relation);
    END IF;
  END LOOP;
END $$;

-- The handler first performs the plan CAS. Compare the resulting version
-- at insertion only: later workpapers and reports advance the mutable plan.
CREATE FUNCTION internal_audit.guard_population() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  approved jsonb := NEW.scope_json::jsonb;
BEGIN
  PERFORM 1 FROM internal_audit.plan p
    JOIN internal_audit.record r ON (r.tenant_id, r.plan_id) = (p.tenant_id, p.id)
    JOIN core.object_asset a ON (a.tenant_id, a.id) = (p.tenant_id, NEW.manifest_asset_id)
    WHERE (p.tenant_id, p.id) = (NEW.tenant_id, NEW.plan_id)
      AND p.status = 'fieldwork' AND p.version = NEW.selection_version
      AND p.scope_sha256 = NEW.scope_sha256
      AND approved->>'period_start' = to_char(p.period_start, 'YYYY-MM-DD')
      AND approved->>'period_end' = to_char(p.period_end, 'YYYY-MM-DD')
      AND jsonb_array_length(approved->'scopes') BETWEEN 1 AND 30
      AND r.id = NEW.approval_record_id AND r.kind = 'approval'
      AND r.recorded_at = NEW.as_of AND r.actor_id = p.reviewer_id
      AND a.classification = 'internal' AND a.sha256 = NEW.manifest_sha256
    FOR UPDATE OF p;
  IF NOT FOUND OR EXISTS (
    SELECT FROM internal_audit.sample WHERE (tenant_id, plan_id) = (NEW.tenant_id, NEW.plan_id)
  ) THEN
    RAISE EXCEPTION 'invalid approval, manifest or pre-existing sample' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER verified_population AFTER INSERT ON internal_audit.population
FOR EACH ROW EXECUTE FUNCTION internal_audit.guard_population();

-- Ranks are unique and bounded by the immutable size FK. Requiring all ranks
-- and the first original at commit also precludes late changes to the list.
CREATE FUNCTION internal_audit.require_initial_selection() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (SELECT count(*) FROM internal_audit.selection
      WHERE (tenant_id, plan_id, selection_version) = (NEW.tenant_id, NEW.plan_id, NEW.selection_version))
      <> NEW.sample_size OR NOT EXISTS (
    SELECT FROM internal_audit.sample_capture
    WHERE (tenant_id, plan_id, selection_version) = (NEW.tenant_id, NEW.plan_id, NEW.selection_version)
      AND capture_position = 1
  ) THEN
    RAISE EXCEPTION 'incomplete initial selection' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER initial_selection AFTER INSERT ON internal_audit.population
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION internal_audit.require_initial_selection();

-- Plans without a configured policy can retain standalone originals. Once a basis exists, every sample
-- must be bound in its own transaction and in collection order.
CREATE FUNCTION internal_audit.require_capture() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  -- Serialize with first capture. A changed tenant context at commit must
  -- not make an existing population appear to be an unconfigured plan.
  PERFORM 1 FROM internal_audit.plan WHERE (tenant_id, id) = (NEW.tenant_id, NEW.plan_id) FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'sample plan unavailable' USING ERRCODE = '23514';
  END IF;
  IF EXISTS (SELECT FROM internal_audit.population
             WHERE (tenant_id, plan_id) = (NEW.tenant_id, NEW.plan_id))
     AND NOT EXISTS (SELECT FROM internal_audit.sample_capture
                     WHERE (tenant_id, plan_id, sample_id) = (NEW.tenant_id, NEW.plan_id, NEW.id)) THEN
    RAISE EXCEPTION 'unbound original' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER bound_original AFTER INSERT ON internal_audit.sample
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION internal_audit.require_capture();

CREATE FUNCTION internal_audit.guard_capture() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM 1 FROM internal_audit.plan p
    JOIN internal_audit.population b ON (b.tenant_id, b.plan_id) = (p.tenant_id, p.id)
    JOIN internal_audit.sample s ON (s.tenant_id, s.plan_id) = (p.tenant_id, p.id)
    JOIN core.object_asset a ON (a.tenant_id, a.id) = (s.tenant_id, s.snapshot_asset_id)
    WHERE (p.tenant_id, p.id) = (NEW.tenant_id, NEW.plan_id) AND p.status = 'fieldwork'
      AND p.version = NEW.capture_version AND p.scope_sha256 = b.scope_sha256
      AND b.scope_json::jsonb->'scopes' @> jsonb_build_array(
        jsonb_build_object('aggregate_type', s.source_type, 'aggregate_id', s.subject_id))
      AND p.lead_id = s.collector_id AND s.id = NEW.sample_id
      AND a.classification = 'internal' AND a.sha256 = NEW.source_sha256
    FOR UPDATE OF p;
  IF NOT FOUND OR NEW.capture_position <> (
    SELECT count(*) FROM internal_audit.sample_capture
    WHERE (tenant_id, plan_id, selection_version) = (NEW.tenant_id, NEW.plan_id, NEW.selection_version)
  ) THEN
    RAISE EXCEPTION 'invalid original or capture order' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER verified_capture AFTER INSERT ON internal_audit.sample_capture
FOR EACH ROW EXECUTE FUNCTION internal_audit.guard_capture();

CREATE FUNCTION internal_audit.guard_sample_lock() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM 1 FROM internal_audit.plan p
    JOIN internal_audit.population b ON (b.tenant_id, b.plan_id) = (p.tenant_id, p.id)
    JOIN internal_audit.record r ON (r.tenant_id, r.plan_id) = (p.tenant_id, p.id)
    JOIN core.object_asset a ON (a.tenant_id, a.id) = (r.tenant_id, r.document_asset_id)
    WHERE (p.tenant_id, p.id) = (NEW.tenant_id, NEW.plan_id)
      AND p.version = NEW.lock_version AND p.status = 'evidence_ready'
      AND p.scope_sha256 = b.scope_sha256 AND b.selection_version = NEW.selection_version
      AND r.id = NEW.seal_record_id AND r.kind = 'seal'
      AND p.lead_id = NEW.locked_by AND r.actor_id = NEW.locked_by AND r.recorded_at = NEW.locked_at
      AND r.document_sha256 = NEW.pack_sha256 AND a.sha256 = NEW.pack_sha256 AND a.classification = 'internal'
    FOR UPDATE OF p;
  IF NOT FOUND OR NEW.sample_size <> (
    SELECT count(*) FROM internal_audit.sample_capture
    WHERE (tenant_id, plan_id, selection_version) = (NEW.tenant_id, NEW.plan_id, NEW.selection_version)
  ) OR NEW.sample_size <> (
    SELECT count(*) FROM internal_audit.sample WHERE (tenant_id, plan_id) = (NEW.tenant_id, NEW.plan_id)
  ) THEN
    RAISE EXCEPTION 'invalid seal or incomplete sample set' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER verified_sample_lock AFTER INSERT ON internal_audit.sample_lock
FOR EACH ROW EXECUTE FUNCTION internal_audit.guard_sample_lock();

-- A seal must never commit without its corresponding lock.
CREATE FUNCTION internal_audit.require_sample_lock() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (
    SELECT FROM internal_audit.sample_lock
    WHERE (tenant_id, plan_id, seal_record_id) = (NEW.tenant_id, NEW.plan_id, NEW.id)
  ) THEN
    RAISE EXCEPTION 'unbound seal' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER bound_seal AFTER INSERT ON internal_audit.record
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.kind = 'seal')
EXECUTE FUNCTION internal_audit.require_sample_lock();

REVOKE ALL ON SCHEMA internal_audit FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA internal_audit FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA internal_audit FROM PUBLIC;
GRANT USAGE ON SCHEMA internal_audit TO longhao_m14;
GRANT SELECT, INSERT ON internal_audit.plan, internal_audit.scope,
  internal_audit.sample, internal_audit.record, internal_audit.population,
  internal_audit.selection, internal_audit.sample_capture, internal_audit.sample_lock TO longhao_m14;
GRANT UPDATE ON internal_audit.plan TO longhao_m14;

COMMIT;
