-- Steward proposal only; not an applied migration. Apply once, after
-- database/migrations/0001..0010 and
-- database/proposals/M11/001_ownership_pool_reason_code_reconciliation.sql.
-- Column mapping, locking and open decisions: ownership-pool-persistence-contract.md.
BEGIN;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                 WHERE table_schema='ownership' AND table_name='assignment' AND column_name='end_state') THEN
    RAISE EXCEPTION 'apply database/proposals/M11/001_ownership_pool_reason_code_reconciliation.sql first';
  END IF;
END $$;

-- 1. Columns the existing authoritative tables lack.
ALTER TABLE ownership.assignment ADD COLUMN source_pool_entry_id uuid;
ALTER TABLE ownership.assignment ADD FOREIGN KEY (tenant_id, source_pool_entry_id)
  REFERENCES ownership.pool_entry (tenant_id, id) DEFERRABLE INITIALLY IMMEDIATE;
-- Last line of defence behind the tenant lock and version checks: one pool
-- entry can never produce two maintenance assignments.
CREATE UNIQUE INDEX one_claim_per_pool_entry ON ownership.assignment (tenant_id, source_pool_entry_id)
  WHERE source_pool_entry_id IS NOT NULL;
COMMENT ON COLUMN ownership.assignment.source_pool_entry_id IS '認領來源名單；非認領產生的歸屬為 null。';

ALTER TABLE ownership.pool_entry
  ADD COLUMN state text NOT NULL DEFAULT 'available',
  ADD COLUMN suppressed_reason text,
  ADD COLUMN first_contact_due_at timestamptz;
-- Pre-existing rows only record who claimed them. A past suppression cannot be
-- recovered from this table; claims re-check the live restriction regardless.
UPDATE ownership.pool_entry SET state='claimed' WHERE claimed_by IS NOT NULL;
ALTER TABLE ownership.pool_entry
  ADD CONSTRAINT pool_entry_state_check CHECK (state IN ('available','claimed','suppressed')),
  ADD CONSTRAINT pool_entry_claim_state_check CHECK (
    (state='claimed') = (claimed_by IS NOT NULL) AND (claimed_by IS NULL) = (claimed_at IS NULL)),
  ADD CONSTRAINT pool_entry_suppression_check CHECK ((state='suppressed') = (suppressed_reason IS NOT NULL));
COMMENT ON COLUMN ownership.pool_entry.state IS 'available/claimed/suppressed（api/openapi.yaml PoolEntry.state）。';
COMMENT ON COLUMN ownership.pool_entry.suppressed_reason IS '僅限安全代碼，例如 compliance_hold；不得放入案件或命中內容。';
COMMENT ON COLUMN ownership.pool_entry.first_contact_due_at IS '認領時承諾的首次聯絡期限。';

-- 2. Records with no existing table.
CREATE TABLE ownership.employee_departure (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  employee_id uuid NOT NULL,
  effective_at timestamptz NOT NULL,
  hr_evidence_asset_id uuid NOT NULL,
  reason_code text NOT NULL,
  recorded_at timestamptz NOT NULL,
  assignments_closed integer NOT NULL CHECK (assignments_closed >= 0),
  pool_entries_created integer NOT NULL CHECK (pool_entries_created >= 0),
  access_revocation_event_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, employee_id) REFERENCES core.actor (tenant_id, id),
  FOREIGN KEY (tenant_id, hr_evidence_asset_id) REFERENCES core.object_asset (tenant_id, id),
  FOREIGN KEY (tenant_id, access_revocation_event_id) REFERENCES core.outbox (tenant_id, event_id)
);
CREATE INDEX employee_departure_actor ON ownership.employee_departure (tenant_id, employee_id, effective_at);
COMMENT ON TABLE ownership.employee_departure IS '離職命令的不可變收據；離職後拒絕歸屬操作的依據。';

CREATE TABLE ownership.pool_evaluation (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  policy_version_id uuid NOT NULL,
  dry_run boolean NOT NULL,
  rule_status text NOT NULL CHECK (rule_status IN ('approved','proposed')),
  as_of timestamptz NOT NULL,
  created_at timestamptz NOT NULL,
  evaluated jsonb NOT NULL CHECK (jsonb_typeof(evaluated)='array'),
  evidence_export_asset_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, policy_version_id) REFERENCES ownership.policy_version (tenant_id, id),
  CHECK (dry_run OR rule_status='approved')
);
COMMENT ON COLUMN ownership.pool_evaluation.evidence_export_asset_id IS '應用層預留的匯出識別碼；目前無匯出流程，故不設 object_asset 外鍵。';

-- Event-fed read model. M02 remains the authority for contracts and services.
CREATE TABLE ownership.contract_window (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  contract_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  service_starts_at timestamptz NOT NULL,
  service_ends_at timestamptz NOT NULL,
  terminated_at timestamptz,
  service_ended_ats jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(service_ended_ats)='object'),
  PRIMARY KEY (tenant_id, contract_id)
);
CREATE INDEX contract_window_customer ON ownership.contract_window (tenant_id, customer_id);
COMMENT ON TABLE ownership.contract_window IS 'M11 由 M02 事件建立的唯讀鏡像，不是合約或財務權威。';

CREATE TABLE ownership.contract_service_end (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  contract_service_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  ended_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, contract_service_id)
);
COMMENT ON TABLE ownership.contract_service_end IS '個別服務結束事件；可能早於 contract.effective 抵達，故獨立保存。';

CREATE TABLE ownership.job (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  kind text NOT NULL,
  payload jsonb NOT NULL CHECK (jsonb_typeof(payload)='object'),
  status text NOT NULL CHECK (status IN ('pending','leased','retry','succeeded','dead_letter')),
  attempt_count integer NOT NULL CHECK (attempt_count >= 0),
  max_attempts integer NOT NULL CHECK (max_attempts > 0),
  lease_owner text,
  lease_until timestamptz,
  next_attempt_at timestamptz,
  last_error_code text,
  redrive_reason text,
  PRIMARY KEY (tenant_id, id)
);

-- core.outbox has no redrive reason and its envelope trigger is shared.
CREATE TABLE ownership.outbox_redrive (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  event_id uuid NOT NULL,
  reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 500),
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, event_id) REFERENCES core.outbox (tenant_id, event_id)
);
CREATE INDEX outbox_redrive_latest ON ownership.outbox_redrive (tenant_id, event_id, recorded_at DESC);

-- Original claim inputs. Kept out of core.idempotency_record because every
-- module role can read that table; the exact body is only ever stored sealed.
CREATE TABLE ownership.claim_receipt_evidence (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  receipt_id uuid NOT NULL,
  pool_entry_id uuid NOT NULL,
  expected_version integer NOT NULL CHECK (expected_version > 0),
  body_ciphertext bytea CHECK (octet_length(body_ciphertext) > 0),
  key_version text CHECK (length(key_version) > 0),
  PRIMARY KEY (tenant_id, receipt_id),
  FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record (tenant_id, id),
  FOREIGN KEY (tenant_id, pool_entry_id) REFERENCES ownership.pool_entry (tenant_id, id),
  CHECK ((body_ciphertext IS NULL) = (key_version IS NULL))
);
COMMENT ON TABLE ownership.claim_receipt_evidence IS '原認領輸入；本文僅存密文，缺本文的收據維持不可確認。';

DO $$
DECLARE name text;
BEGIN
  FOREACH name IN ARRAY ARRAY['employee_departure','pool_evaluation','contract_window','contract_service_end',
                              'job','outbox_redrive','claim_receipt_evidence'] LOOP
    EXECUTE format('ALTER TABLE ownership.%I ENABLE ROW LEVEL SECURITY', name);
    EXECUTE format('ALTER TABLE ownership.%I FORCE ROW LEVEL SECURITY', name);
    EXECUTE format('CREATE POLICY tenant_isolation ON ownership.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())', name);
    EXECUTE format('GRANT SELECT, INSERT ON ownership.%I TO longhao_m11', name);
    IF name IN ('contract_window','contract_service_end','job') THEN
      EXECUTE format('GRANT UPDATE ON ownership.%I TO longhao_m11', name);
    ELSE
      EXECUTE format('CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON ownership.%I FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', name);
    END IF;
  END LOOP;
END $$;
CREATE TRIGGER guard_row BEFORE UPDATE ON ownership.job FOR EACH ROW EXECUTE FUNCTION core.touch_version();

COMMIT;
