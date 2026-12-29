-- UX5-OPPORTUNITY-DEV-5 proposal. Apply after M10/001, M10/002 and source-case-facts.
-- No backfill or migration number. Reapplying this supplement preserves all rows.
BEGIN;

-- Finish exactly the two column widenings in M10/001. On PG16 pg_get_constraintdef
-- prints '= ANY', so its '%IN%' lookup can leave the original checks in effect.
-- Never remove a check unless the validated wider replacement is already installed.
DO $column_checks$
BEGIN
  IF EXISTS (SELECT FROM pg_constraint WHERE conrelid='crm.opportunity'::regclass
             AND conname='crm_opportunity_kind_ck' AND contype='c' AND convalidated
             AND pg_get_constraintdef(oid) LIKE '%''retention''%') THEN
    ALTER TABLE crm.opportunity DROP CONSTRAINT IF EXISTS opportunity_kind_check;
  END IF;
  IF EXISTS (SELECT FROM pg_constraint WHERE conrelid='crm.conversion'::regclass
             AND conname='crm_conversion_decision_status_ck' AND contype='c' AND convalidated
             AND pg_get_constraintdef(oid) LIKE '%''under_review''%''reversed''%') THEN
    ALTER TABLE crm.conversion DROP CONSTRAINT IF EXISTS conversion_decision_status_check;
  END IF;
END
$column_checks$;

-- core.touch_version owns updated_at. Preserve the command clock used by the API too.
ALTER TABLE crm.opportunity
  ADD COLUMN IF NOT EXISTS business_updated_at timestamptz,
  ADD COLUMN IF NOT EXISTS source_pool_entry_id uuid,
  ADD COLUMN IF NOT EXISTS claim_assignment_id uuid,
  ADD COLUMN IF NOT EXISTS owner_since timestamptz,
  ADD COLUMN IF NOT EXISTS source_contract_id uuid;
DO $source_contract$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='crm.opportunity'::regclass
                 AND conname='fk_m10_source_contract') THEN
    ALTER TABLE crm.opportunity ADD CONSTRAINT fk_m10_source_contract
      FOREIGN KEY (tenant_id, source_contract_id) REFERENCES contract.contract(tenant_id, id);
  END IF;
END
$source_contract$;
ALTER TABLE crm.activity
  ADD COLUMN IF NOT EXISTS promise_review text,
  ADD COLUMN IF NOT EXISTS owner_since timestamptz;
ALTER TABLE crm.conversion
  ADD COLUMN IF NOT EXISTS business_updated_at timestamptz,
  ADD COLUMN IF NOT EXISTS original_decision jsonb,
  -- The original singular FK points to the first activity in the approved subset.
  -- Do not backfill historical decisions by guessing from cumulative claim evidence.
  ADD COLUMN IF NOT EXISTS qualifying_activity_ids uuid[] NOT NULL DEFAULT '{}',
  ADD COLUMN IF NOT EXISTS refund_id uuid;
ALTER TABLE crm.work_item ADD COLUMN IF NOT EXISTS business_updated_at timestamptz;
ALTER TABLE crm.suppression ADD COLUMN IF NOT EXISTS business_updated_at timestamptz;

-- The event list is ordered and a later evaluation may refer to the same signal.
ALTER TABLE crm.source_generation ADD COLUMN IF NOT EXISTS source_event_ids uuid[];
ALTER TABLE crm.source_rule_version
  ADD COLUMN IF NOT EXISTS hypothesis text,
  ADD COLUMN IF NOT EXISTS stop jsonb;
ALTER TABLE crm.source_signal_receipt ADD COLUMN IF NOT EXISTS finalized boolean NOT NULL DEFAULT true;
ALTER TABLE crm.source_decision ADD COLUMN IF NOT EXISTS annual_receipt jsonb;
ALTER TABLE crm.source_assignment ADD COLUMN IF NOT EXISTS transfers jsonb NOT NULL DEFAULT '[]';
ALTER TABLE crm.source_contact ADD COLUMN IF NOT EXISTS contact_no integer CHECK (contact_no > 0);
CREATE UNIQUE INDEX IF NOT EXISTS ux_m10_contact_order ON crm.source_contact (tenant_id, opportunity_id, contact_no);
CREATE UNIQUE INDEX IF NOT EXISTS ux_m10_signal_identity ON crm.source_signal_receipt (tenant_id, source_event_id);

-- The proposal has no row for upstream mirrors or draft automation. One typed value per
-- (tenant, collection, upstream id), never a serialized StoreState or a second business row.
CREATE TABLE IF NOT EXISTS crm.runtime_projection (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  collection text NOT NULL CHECK (collection IN (
    'applications','contracts','entitlements','ownership','support_cases','payments',
    'consents','kyc_refresh_due','contract_service_to_contract','automation_runs','automation_reviews')),
  object_id uuid NOT NULL,
  codec_version integer NOT NULL,
  value jsonb NOT NULL,
  PRIMARY KEY (tenant_id, collection, object_id)
);

-- Only redacted metadata belongs in shared core.idempotency_record.
CREATE TABLE IF NOT EXISTS crm.command_response (
  tenant_id uuid NOT NULL,
  receipt_id uuid NOT NULL,
  codec_version integer NOT NULL,
  aggregate_version integer,
  response json NOT NULL,
  error jsonb,
  PRIMARY KEY (tenant_id, receipt_id),
  FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record(tenant_id, id)
);

DO $m10$
DECLARE
  t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['runtime_projection','command_response'] LOOP
    EXECUTE format('ALTER TABLE crm.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE crm.%I FORCE ROW LEVEL SECURITY', t);
    IF NOT EXISTS (SELECT FROM pg_policies WHERE schemaname='crm' AND tablename=t AND policyname='tenant_isolation') THEN
      EXECUTE format('CREATE POLICY tenant_isolation ON crm.%I USING (tenant_id = core.current_tenant_id())
                      WITH CHECK (tenant_id = core.current_tenant_id())', t);
    END IF;
  END LOOP;
END
$m10$;

GRANT SELECT, INSERT, UPDATE ON crm.source_rule_version, crm.source_signal_receipt,
  crm.source_decision, crm.source_assignment, crm.runtime_projection TO longhao_m10;
GRANT SELECT, INSERT ON crm.source_generation, crm.source_contact, crm.command_response TO longhao_m10;

-- Read back only M10's own redacted audit trail under the existing tenant policy.
-- Restrictive SELECT applies alongside tenant_isolation and never grants UPDATE/DELETE.
DROP POLICY IF EXISTS m10_own_audit ON core.audit_event;
CREATE POLICY m10_own_audit ON core.audit_event AS RESTRICTIVE FOR SELECT TO longhao_m10
  USING (action LIKE 'm10.%' AND classification IN ('internal','personal')
         AND redacted_changes->>'module' = 'M10');
GRANT SELECT (tenant_id,id,actor_id,action,resource_type,resource_id,correlation_id,
              outcome,classification,redacted_changes,occurred_at,event_hash)
  ON core.audit_event TO longhao_m10;
COMMIT;
