-- UX5-DECISION-DEV-7 steward proposal only. Apply after database/migrations/
-- and database/proposals/M05/001_pantheon_intake.sql. Adds only what those two
-- cannot hold for apps/api/src/modules/pantheon_intake/repository.py StoreState.
-- Independent of persistence.sql (decision inbox) in this directory.
BEGIN;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_attribute
    WHERE attrelid = 'research.candidate'::regclass AND attname = 'external_event_id' AND NOT attisdropped
  ) THEN
    RAISE EXCEPTION 'apply database/proposals/M05/001_pantheon_intake.sql first' USING ERRCODE = '55000';
  END IF;
END $$;

-- core.touch_version overwrites updated_at with the database clock, so the
-- service's own updated_at (part of the API response) needs its own column.
ALTER TABLE research.candidate
  ADD COLUMN state_updated_at timestamptz,
  ADD COLUMN last_active_state text
    CHECK (last_active_state IN ('received','validating','quarantined','ready','rejected')),
  ADD COLUMN rejection_reason_code text CHECK (length(rejection_reason_code) BETWEEN 1 AND 80),
  ADD COLUMN rejection_note text CHECK (length(rejection_note) <= 4000),
  ADD COLUMN rejection_evidence_asset_ids jsonb NOT NULL DEFAULT '[]'::jsonb
    CHECK (jsonb_typeof(rejection_evidence_asset_ids) = 'array'),
  -- NOT VALID keeps existing rows. They must be backfilled before the
  -- repository is mounted, because it refuses incomplete candidates.
  ADD CONSTRAINT m05_candidate_state_updated_at_required CHECK (state_updated_at IS NOT NULL) NOT VALID,
  ADD CONSTRAINT m05_candidate_lineage_refs_required CHECK (
    coalesce(jsonb_typeof(lineage -> 'artifact_ref') = 'object'
      AND jsonb_typeof(lineage -> 'raw_evidence_refs') = 'array', false)
  ) NOT VALID;
COMMENT ON COLUMN research.candidate.state_updated_at IS '服務時鐘的最近更新時間；updated_at 由資料庫觸發器覆寫。';
COMMENT ON COLUMN research.candidate.last_active_state IS '被新版本取代前的最後狀態，供對外狀態顯示。';
COMMENT ON COLUMN research.candidate.rejection_reason_code IS '覆核者退回候選的原因代碼。';
COMMENT ON COLUMN research.candidate.rejection_note IS '覆核者退回候選的說明。';
COMMENT ON COLUMN research.candidate.rejection_evidence_asset_ids IS '退回時引用的證據 ID 陣列；未驗證是否存在於 core.object_asset。';

-- Every received source fact is fixed, not only those listed in M05/001.
CREATE TRIGGER m05_fixed_source_facts BEFORE UPDATE ON research.candidate
FOR EACH ROW EXECUTE FUNCTION core.guard_fixed_record(
  '{status,state_updated_at,review_case_id,validation_failure_codes,superseded_by_candidate_id,last_active_state,customer_distribution_allowed,validated_snapshot_asset_id,conflicting_receipts,rejection_reason_code,rejection_note,rejection_evidence_asset_ids}'
);

-- Several source events may resolve to one candidate (same version and hash
-- under a new event ID). research.candidate only holds the first event.
CREATE TABLE research.candidate_source_event (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  producer text NOT NULL,
  external_event_id uuid NOT NULL,
  candidate_id uuid NOT NULL,
  payload_fingerprint char(64) NOT NULL CHECK (payload_fingerprint ~ '^[0-9a-f]{64}$'),
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, producer, external_event_id),
  FOREIGN KEY (tenant_id, candidate_id) REFERENCES research.candidate(tenant_id, id)
);
CREATE INDEX ix_candidate_source_event_candidate ON research.candidate_source_event (tenant_id, candidate_id);

-- core.idempotency_record is shared by all modules and only gets a locator.
-- The original response or error is needed to replay the same result.
CREATE TABLE research.candidate_command_response (
  tenant_id uuid NOT NULL,
  receipt_id uuid NOT NULL,
  actor_id uuid NOT NULL,
  request_sha256 char(64) NOT NULL,
  response jsonb NOT NULL CHECK (jsonb_typeof(response) = 'object'),
  error jsonb CHECK (jsonb_typeof(error) = 'object'),
  aggregate_version integer CHECK (aggregate_version > 0),
  PRIMARY KEY (tenant_id, receipt_id),
  FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record(tenant_id, id),
  FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor(tenant_id, id)
);

-- core.job_lease only holds a scheduler lease and fencing token. Evidence
-- verification jobs also need payload, retry and redrive state.
CREATE TABLE research.intake_job (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  kind text NOT NULL,
  payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
  status text NOT NULL CHECK (status IN ('pending','leased','retry','completed','dead_letter')),
  attempt_count integer NOT NULL CHECK (attempt_count >= 0),
  max_attempts integer NOT NULL CHECK (max_attempts > 0),
  lease_owner text,
  lease_until timestamptz,
  next_attempt_at timestamptz,
  last_error_code text,
  redrive_reason text CHECK (length(redrive_reason) <= 500),
  created_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id)
);

-- Untrusted triage drafts. No validation or rejection authority.
CREATE TABLE research.candidate_automation_run (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  capability text NOT NULL,
  model_version text NOT NULL,
  prompt_version text NOT NULL,
  ruleset_version text NOT NULL,
  source_refs jsonb NOT NULL CHECK (jsonb_typeof(source_refs) = 'array'),
  input_sha256 char(64) NOT NULL CHECK (input_sha256 ~ '^[0-9a-f]{64}$'),
  suggestions jsonb NOT NULL CHECK (jsonb_typeof(suggestions) = 'array'),
  created_at timestamptz NOT NULL,
  status text NOT NULL CHECK (status = 'untrusted_draft'),
  PRIMARY KEY (tenant_id, id)
);

-- Envelopes refused before a candidate exists (unsupported schema version).
CREATE TABLE research.intake_safety_receipt (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  reason_code text NOT NULL,
  received_schema_version text,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, id)
);

DO $$
DECLARE table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY[
    'candidate_source_event', 'candidate_command_response', 'intake_job', 'candidate_automation_run',
    'intake_safety_receipt'
  ] LOOP
    EXECUTE format('ALTER TABLE research.%I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE research.%I FORCE ROW LEVEL SECURITY', table_name);
    EXECUTE format('CREATE POLICY tenant_isolation ON research.%I USING (tenant_id = core.current_tenant_id()) '
      'WITH CHECK (tenant_id = core.current_tenant_id())', table_name);
    EXECUTE format('GRANT SELECT, INSERT ON research.%I TO longhao_m05', table_name);
    IF table_name <> 'intake_job' THEN
      EXECUTE format('CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON research.%I '
        'FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', table_name);
    END IF;
  END LOOP;
END $$;
GRANT UPDATE ON research.intake_job TO longhao_m05;
COMMIT;
