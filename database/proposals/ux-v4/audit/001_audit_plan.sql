-- UC-20 append-only evidence proposal for data-steward ordering.
BEGIN;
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

DO $$
DECLARE
  relation regclass;
BEGIN
  FOREACH relation IN ARRAY ARRAY['internal_audit.plan'::regclass, 'internal_audit.scope'::regclass,
                                 'internal_audit.sample'::regclass, 'internal_audit.record'::regclass]
  LOOP
    EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
    EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
    EXECUTE format('CREATE POLICY tenant_isolation ON %s USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())', relation);
    IF relation <> 'internal_audit.plan'::regclass THEN
      EXECUTE format('CREATE TRIGGER immutable_evidence BEFORE UPDATE OR DELETE ON %s FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', relation);
    END IF;
  END LOOP;
END $$;
COMMIT;
