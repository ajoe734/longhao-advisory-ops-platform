-- UC-18 proposal for data steward migration ordering.
BEGIN;
CREATE SCHEMA compliance;
CREATE TABLE compliance.aggregate (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  kind text NOT NULL CHECK (kind IN ('material', 'policy')),
  created_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, created_by) REFERENCES core.actor(tenant_id, id)
);
CREATE UNIQUE INDEX compliance_one_policy_board ON compliance.aggregate (tenant_id) WHERE kind = 'policy';
CREATE TRIGGER compliance_aggregate_cas BEFORE UPDATE ON compliance.aggregate
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

CREATE TABLE compliance.revision (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  aggregate_id uuid NOT NULL,
  lineage text NOT NULL,
  number integer NOT NULL CHECK (number > 0),
  manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest) = 'object'),
  manifest_sha256 char(64) NOT NULL CHECK (manifest_sha256 ~ '^[a-f0-9]{64}$'),
  created_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  content_asset_id uuid NOT NULL,
  training_asset_id uuid,
  filing_receipt_asset_id uuid,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, aggregate_id, lineage, number),
  UNIQUE (tenant_id, id, manifest_sha256),
  FOREIGN KEY (tenant_id, aggregate_id) REFERENCES compliance.aggregate(tenant_id, id),
  FOREIGN KEY (tenant_id, created_by) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, content_asset_id) REFERENCES core.object_asset(tenant_id, id),
  FOREIGN KEY (tenant_id, training_asset_id) REFERENCES core.object_asset(tenant_id, id),
  FOREIGN KEY (tenant_id, filing_receipt_asset_id) REFERENCES core.object_asset(tenant_id, id)
);

CREATE TABLE compliance.transition (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  revision_id uuid NOT NULL,
  decision text NOT NULL CHECK (decision IN ('submit', 'return', 'approve', 'supersede', 'withdraw')),
  actor_id uuid NOT NULL,
  reason text,
  evidence_asset_id uuid,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, revision_id, decision),
  FOREIGN KEY (tenant_id, revision_id) REFERENCES compliance.revision(tenant_id, id),
  FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, evidence_asset_id) REFERENCES core.object_asset(tenant_id, id),
  CHECK (decision IN ('submit', 'supersede') OR (length(trim(reason)) > 0 AND reason IS NOT NULL AND evidence_asset_id IS NOT NULL))
);

CREATE TABLE compliance.material_use (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  revision_id uuid NOT NULL,
  revision_sha256 char(64) NOT NULL,
  actor_id uuid NOT NULL,
  evidence_asset_id uuid NOT NULL,
  placement_ref text NOT NULL,
  source_ref text NOT NULL,
  cost_twd_cents bigint NOT NULL CHECK (cost_twd_cents >= 0),
  opportunities bigint NOT NULL CHECK (opportunities >= 0),
  conversions bigint NOT NULL CHECK (conversions BETWEEN 0 AND opportunities),
  policy_versions jsonb NOT NULL CHECK (jsonb_typeof(policy_versions) = 'array'),
  mode text NOT NULL CHECK (mode = 'synthetic'),
  used_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, revision_id, evidence_asset_id),
  FOREIGN KEY (tenant_id, revision_id, revision_sha256) REFERENCES compliance.revision(tenant_id, id, manifest_sha256),
  FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, evidence_asset_id) REFERENCES core.object_asset(tenant_id, id)
);
CREATE INDEX compliance_use_source ON compliance.material_use (tenant_id, source_ref, used_at);

DO $$
DECLARE
  relation regclass;
BEGIN
  FOREACH relation IN ARRAY ARRAY['compliance.aggregate'::regclass, 'compliance.revision'::regclass,
                                 'compliance.transition'::regclass, 'compliance.material_use'::regclass]
  LOOP
    EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
    EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
    EXECUTE format('CREATE POLICY tenant_isolation ON %s USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())', relation);
    IF relation <> 'compliance.aggregate'::regclass THEN
      EXECUTE format('CREATE TRIGGER immutable_evidence BEFORE UPDATE OR DELETE ON %s FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', relation);
    END IF;
  END LOOP;
END $$;
COMMIT;
