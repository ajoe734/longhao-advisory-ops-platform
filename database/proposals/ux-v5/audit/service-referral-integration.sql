-- Proposed 0011 after 0010. No data is synthesized for earlier SLA events.
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE support.sla_event ADD COLUMN case_version integer CHECK (case_version > 0);

CREATE TABLE internal_audit.service_referral (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1,
  state text NOT NULL CHECK (state IN ('pending_triage','linked_finding','rejected')),
  case_id uuid NOT NULL,
  source_event_id uuid NOT NULL,
  source_event_id_origin text NOT NULL CHECK (source_event_id_origin IN ('m13_event_id','derived_query_shim')),
  source_fingerprint char(64) NOT NULL CHECK (source_fingerprint ~ '^[a-f0-9]{64}$'),
  initial_snapshot_json jsonb NOT NULL,
  linked_plan_id uuid,
  linked_finding_id uuid,
  decision_json jsonb,
  created_by uuid NOT NULL,
  created_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id,id),
  UNIQUE (tenant_id,source_event_id),
  UNIQUE (tenant_id,id,source_event_id,source_event_id_origin,source_fingerprint),
  FOREIGN KEY (tenant_id,created_by) REFERENCES core.actor(tenant_id,id),
  FOREIGN KEY (tenant_id,linked_plan_id) REFERENCES internal_audit.plan(tenant_id,id),
  FOREIGN KEY (tenant_id,linked_plan_id,linked_finding_id) REFERENCES internal_audit.record(tenant_id,plan_id,id),
  CHECK ((state='linked_finding') = (linked_plan_id IS NOT NULL)),
  CHECK ((state='linked_finding') = (linked_finding_id IS NOT NULL)),
  CHECK ((version=1 AND state='pending_triage' AND decision_json IS NULL) OR
         (version=2 AND state<>'pending_triage' AND decision_json IS NOT NULL)),
  CHECK (initial_snapshot_json @> jsonb_build_object(
    'id',id,'tenant_id',tenant_id,'version',1,'state','pending_triage','created_by',created_by,
    'source_fingerprint',source_fingerprint,'policy_status','TBD',
    'source',jsonb_build_object('source_event_id',source_event_id,'case_id',case_id,
                               'source_event_id_origin',source_event_id_origin))),
  CHECK (initial_snapshot_json @> '{"source":{"restricted":false}}' OR
         initial_snapshot_json @> '{"source":{"restricted":true,"reason_code":null,"evidence_asset_ids":[]}}')
);
CREATE INDEX referral_case ON internal_audit.service_referral(tenant_id,case_id);
CREATE TRIGGER audit_service_referral_version BEFORE UPDATE ON internal_audit.service_referral
  FOR EACH ROW EXECUTE FUNCTION core.touch_version();

CREATE TABLE internal_audit.service_referral_history (
  tenant_id uuid NOT NULL,
  referral_id uuid NOT NULL,
  seq integer NOT NULL CHECK (seq IN (1,2)),
  event_kind text NOT NULL CHECK (event_kind IN ('received','linked_finding','rejected')),
  actor_id uuid NOT NULL,
  recorded_at timestamptz NOT NULL,
  detail_json jsonb NOT NULL,
  PRIMARY KEY (tenant_id,referral_id,seq),
  FOREIGN KEY (tenant_id,referral_id) REFERENCES internal_audit.service_referral(tenant_id,id),
  FOREIGN KEY (tenant_id,actor_id) REFERENCES core.actor(tenant_id,id),
  CHECK ((seq=1) = (event_kind='received')),
  CHECK (detail_json @> jsonb_build_object('event',event_kind,'actor_id',actor_id,'policy_status','TBD'))
);

-- Only the offline migration steward can install a verified old ID -> SLA ID binding.
-- Each side is unique. Keep the old source, history and receipt identities unchanged.
CREATE TABLE internal_audit.service_referral_event_alias (
  tenant_id uuid NOT NULL,
  alias_source_event_id uuid NOT NULL,
  alias_origin text NOT NULL DEFAULT 'm13_event_id' CHECK (alias_origin='m13_event_id'),
  referral_id uuid NOT NULL,
  legacy_id uuid NOT NULL CHECK (legacy_id <> alias_source_event_id),
  legacy_origin text NOT NULL DEFAULT 'derived_query_shim' CHECK (legacy_origin='derived_query_shim'),
  legacy_fingerprint char(64) NOT NULL,
  official_fingerprint char(64) NOT NULL CHECK (official_fingerprint ~ '^[a-f0-9]{64}$'),
  proof_asset_id uuid NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id,alias_source_event_id),
  UNIQUE (tenant_id,referral_id),
  FOREIGN KEY (tenant_id,proof_asset_id) REFERENCES core.object_asset(tenant_id,id),
  FOREIGN KEY (tenant_id,referral_id,legacy_id,legacy_origin,legacy_fingerprint)
    REFERENCES internal_audit.service_referral(tenant_id,id,source_event_id,source_event_id_origin,source_fingerprint)
);

DO $$
DECLARE relation regclass;
BEGIN
  FOREACH relation IN ARRAY ARRAY['internal_audit.service_referral'::regclass,
    'internal_audit.service_referral_history'::regclass,'internal_audit.service_referral_event_alias'::regclass]
  LOOP
    EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY',relation);
    EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY',relation);
    EXECUTE format('CREATE POLICY tenant_isolation ON %s USING (tenant_id=core.current_tenant_id()) WITH CHECK (tenant_id=core.current_tenant_id())',relation);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %s FOR EACH STATEMENT EXECUTE FUNCTION core.reject_evidence_mutation()',relation);
    IF relation <> 'internal_audit.service_referral'::regclass THEN
      EXECUTE format('CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON %s FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()',relation);
    END IF;
  END LOOP;
END $$;
GRANT SELECT,INSERT ON internal_audit.service_referral, internal_audit.service_referral_history TO longhao_m14;
GRANT UPDATE (state,linked_plan_id,linked_finding_id,decision_json) ON internal_audit.service_referral TO longhao_m14;
GRANT SELECT ON internal_audit.service_referral_event_alias TO longhao_m14;
COMMIT;
