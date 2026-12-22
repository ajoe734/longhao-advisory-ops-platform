-- UX5-BONUS-DEV-6: M12 獎金結算 PostgreSQL 補充提案（尚未套用，非正式 migration）。
-- 母卡：UX5-BONUS；接續依據：database/proposals/M12/001_commissions.sql。
-- 套用順序：database/migrations/0001..0010 → database/proposals/M12/001_commissions.sql → 本檔。
-- 僅補齊 commissions StoreState 仍缺少的儲存表、付款列回執不可逆 trigger 與最小權限；
-- 既有 baseline CHECK（含 ENG-COM-01 的 prepared_by <> approved_by 及 approved_at NOT NULL）一律保留不放寬。
BEGIN;
SET TIME ZONE 'UTC';

-- ---------------------------------------------------------------------------
-- Prerequisite guard: require database/proposals/M12/001_commissions.sql first.
-- ---------------------------------------------------------------------------
DO $$
BEGIN
  IF to_regclass('commission.payout_batch_run') IS NULL
     OR to_regclass('commission.payout_batch_ack') IS NULL
     OR to_regprocedure('commission.guard_policy_version_terms()') IS NULL
     OR NOT EXISTS (
       SELECT 1 FROM pg_attribute
       WHERE attrelid = 'commission.payout_line'::regclass
         AND attname = 'accepted'
         AND NOT attisdropped
     )
     OR NOT EXISTS (
       SELECT 1 FROM pg_attribute
       WHERE attrelid = 'commission.policy_version'::regclass
         AND attname = 'age_anchor'
         AND NOT attisdropped
     )
     OR NOT EXISTS (
       SELECT 1 FROM pg_constraint
       WHERE conrelid = 'commission.entry'::regclass
         AND conname = 'm12_entry_sales_actor_or_zero_ck'
         AND contype = 'c'
     ) THEN
    RAISE EXCEPTION 'apply database/migrations/* and database/proposals/M12/001_commissions.sql first'
      USING ERRCODE = '55000';
  END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 0. Complete leftover baseline CHECK drop missed by M12/001_commissions.sql
--    L234-239. PostgreSQL 16 pg_get_constraintdef(oid) wraps sub-expressions
--    in extra parentheses, so M12/001's exact string match never dropped the
--    unnamed baseline entry_check, leaving both entry_check and
--    m12_entry_sales_actor_or_zero_ck active. Only drop the exact baseline
--    entry_check; commission.adjustment CHECKs (ENG-COM-01) stay untouched.
-- ---------------------------------------------------------------------------
DO $$
DECLARE c_name text;
BEGIN
  SELECT conname INTO c_name
  FROM pg_constraint
  WHERE conrelid = 'commission.entry'::regclass
    AND contype = 'c'
    AND conname <> 'm12_entry_sales_actor_or_zero_ck'
    AND (
      pg_get_constraintdef(oid) = 'CHECK (((beneficiary_type <> ''sales''::text) OR (beneficiary_actor_id IS NOT NULL)))'
      OR pg_get_constraintdef(oid, true) = 'CHECK (beneficiary_type <> ''sales''::text OR beneficiary_actor_id IS NOT NULL)'
    );
  IF c_name IS NOT NULL THEN
    EXECUTE format('ALTER TABLE commission.entry DROP CONSTRAINT %I', c_name);
  END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 1. commission.calculation_run_recognition
--    Stores CommissionRun.recognition_ids (tuple[str, ...]) written by
--    create_commission_run and read by run_calculation_job.
--    No cross-module FK to finance.revenue_recognition because enqueue only
--    validates UUIDs before the worker reads the revenue port.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS commission.calculation_run_recognition (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  recognition_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, run_id, recognition_id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, run_id) REFERENCES commission.calculation_run(tenant_id, id)
);
CREATE INDEX IF NOT EXISTS ix_commission_calc_run_recognition_rec
  ON commission.calculation_run_recognition (tenant_id, recognition_id);
ALTER TABLE commission.calculation_run_recognition ENABLE ROW LEVEL SECURITY;
ALTER TABLE commission.calculation_run_recognition FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON commission.calculation_run_recognition
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON commission.calculation_run_recognition
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
COMMENT ON TABLE commission.calculation_run_recognition IS 'M12 計獎批次涵蓋的收入認列 ID 清單（對應 CommissionRun.recognition_ids）；建立後不可變更。';
COMMENT ON COLUMN commission.calculation_run_recognition.tenant_id IS '組織隔離鍵；由可信任服務在交易開始設定。';
COMMENT ON COLUMN commission.calculation_run_recognition.run_id IS '指向 commission.calculation_run，必須同一 tenant。';
COMMENT ON COLUMN commission.calculation_run_recognition.recognition_id IS '收入認列 UUID；入隊時不建跨模組 FK，待 worker 查證財會來源。';
COMMENT ON COLUMN commission.calculation_run_recognition.created_at IS '建立的 UTC 絕對時間。';

-- ---------------------------------------------------------------------------
-- 2. commission.pending_adjustment_draft
--    Stores StoreState.pending_adjustment_drafts (PendingAdjustmentDraft)
--    emitted when consuming finance.refund_confirmed so maker (service actor)
--    and checker (human staff) stay distinct.
--    No FK on refund_id to finance.refund/refund_allocation while refund_id
--    vs refund_allocation_id semantics remain unresolved (M12 contract §4).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS commission.pending_adjustment_draft (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  original_entry_id uuid NOT NULL,
  refund_id uuid NOT NULL,
  dedupe_key text NOT NULL,
  prepared_by uuid NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, original_entry_id) REFERENCES commission.entry(tenant_id, id),
  FOREIGN KEY (tenant_id, prepared_by) REFERENCES core.actor(tenant_id, id),
  CHECK (version > 0),
  CHECK (dedupe_key ~ '^[a-f0-9]{64}$'),
  UNIQUE (tenant_id, dedupe_key)
);
CREATE INDEX IF NOT EXISTS ix_commission_pending_adj_draft_refund
  ON commission.pending_adjustment_draft (tenant_id, refund_id);
CREATE INDEX IF NOT EXISTS ix_commission_pending_adj_draft_entry
  ON commission.pending_adjustment_draft (tenant_id, original_entry_id);
ALTER TABLE commission.pending_adjustment_draft ENABLE ROW LEVEL SECURITY;
ALTER TABLE commission.pending_adjustment_draft FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON commission.pending_adjustment_draft
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON commission.pending_adjustment_draft
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
COMMENT ON TABLE commission.pending_adjustment_draft IS 'M12 消費 finance.refund_confirmed 產生的待覆核追調草稿；非正式 adjustment。';
COMMENT ON COLUMN commission.pending_adjustment_draft.tenant_id IS '組織隔離鍵；由可信任服務在交易開始設定。';
COMMENT ON COLUMN commission.pending_adjustment_draft.id IS '資源識別碼；在同一租戶內唯一。';
COMMENT ON COLUMN commission.pending_adjustment_draft.version IS '版本號；append-only 草稿固定為 1。';
COMMENT ON COLUMN commission.pending_adjustment_draft.created_at IS '建立的 UTC 絕對時間。';
COMMENT ON COLUMN commission.pending_adjustment_draft.updated_at IS '建立時間；append-only 草稿不可更新。';
COMMENT ON COLUMN commission.pending_adjustment_draft.original_entry_id IS '指向 commission.entry，必須同一 tenant。';
COMMENT ON COLUMN commission.pending_adjustment_draft.refund_id IS '退款識別 UUID；語意與 finance.refund_allocation 是否等價仍待核定，故暫不建跨模組 FK。';
COMMENT ON COLUMN commission.pending_adjustment_draft.dedupe_key IS 'canonical_hash({original_entry_id, refund_id}) 的 64 位小寫 hex。';
COMMENT ON COLUMN commission.pending_adjustment_draft.prepared_by IS '建立草稿的 maker actor（通常為 service actor），指向 core.actor。';

-- ---------------------------------------------------------------------------
-- 3. commission.command_response
--    Module-private companion to shared core.idempotency_record.
--    core.idempotency_record keeps dedupe/fingerprint/status/expiry and a
--    non-sensitive locator in redacted_response; M12 full replay JSON and
--    optional DomainError stay private to commission/audit roles.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS commission.command_response (
  tenant_id uuid NOT NULL,
  receipt_id uuid NOT NULL,
  response jsonb NOT NULL,
  error jsonb,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, receipt_id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record(tenant_id, id),
  CHECK (jsonb_typeof(response) = 'object'),
  CHECK (error IS NULL OR jsonb_typeof(error) = 'object')
);
ALTER TABLE commission.command_response ENABLE ROW LEVEL SECURITY;
ALTER TABLE commission.command_response FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON commission.command_response
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON commission.command_response
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
COMMENT ON TABLE commission.command_response IS 'M12 命令重播原回應與可選錯誤明細；共用 core.idempotency_record 僅留去重鍵、指紋與定位資訊。';
COMMENT ON COLUMN commission.command_response.tenant_id IS '組織隔離鍵；由可信任服務在交易開始設定。';
COMMENT ON COLUMN commission.command_response.receipt_id IS '指向 core.idempotency_record，必須同一 tenant。';
COMMENT ON COLUMN commission.command_response.response IS '同 Idempotency-Key 重送時回放的原始回應物件。';
COMMENT ON COLUMN commission.command_response.error IS '可選的 DomainError 結構化資訊（無錯誤時為 null）。';
COMMENT ON COLUMN commission.command_response.created_at IS '建立的 UTC 絕對時間。';

-- ---------------------------------------------------------------------------
-- 4. commission.job
--    Stores StoreState.jobs (calculate_commission_run / assemble_payout_batch).
--    core.job_lease only holds periodic scheduler leases and fencing tokens
--    without payload, status, attempt_count, max_attempts, next_attempt_at,
--    last_error_code or redrive_reason.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS commission.job (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  kind text NOT NULL,
  payload jsonb NOT NULL,
  status text NOT NULL DEFAULT 'pending',
  attempt_count integer NOT NULL DEFAULT 0,
  max_attempts integer NOT NULL DEFAULT 5,
  lease_owner text,
  lease_until timestamptz,
  next_attempt_at timestamptz,
  last_error_code text,
  redrive_reason text,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  CHECK (version > 0),
  CHECK (kind IN ('calculate_commission_run', 'assemble_payout_batch')),
  CHECK (jsonb_typeof(payload) = 'object'),
  CHECK (status IN ('pending', 'leased', 'retry', 'done', 'dead_letter')),
  CHECK (attempt_count >= 0),
  CHECK (max_attempts > 0),
  CHECK (status <> 'leased' OR (lease_owner IS NOT NULL AND lease_until IS NOT NULL)),
  CHECK (redrive_reason IS NULL OR length(redrive_reason) <= 500)
);
CREATE INDEX IF NOT EXISTS ix_commission_job_claim
  ON commission.job (tenant_id, status, next_attempt_at, lease_until);
ALTER TABLE commission.job ENABLE ROW LEVEL SECURITY;
ALTER TABLE commission.job FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON commission.job
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE ON commission.job
  FOR EACH ROW EXECUTE FUNCTION core.touch_version();
CREATE TRIGGER m12_job_immutable_definition BEFORE UPDATE ON commission.job
  FOR EACH ROW EXECUTE FUNCTION core.guard_fixed_record(
    '{status,attempt_count,lease_owner,lease_until,next_attempt_at,last_error_code,redrive_reason}'
  );
COMMENT ON TABLE commission.job IS 'M12 背景工作佇列（計算批次與付款批次組裝）；core.job_lease 僅供排程租約使用。';
COMMENT ON COLUMN commission.job.tenant_id IS '組織隔離鍵；由可信任服務在交易開始設定。';
COMMENT ON COLUMN commission.job.id IS '工作識別碼；在同一租戶內唯一。';
COMMENT ON COLUMN commission.job.version IS 'CAS 樂觀鎖版本；更新時由資料庫遞增。';
COMMENT ON COLUMN commission.job.created_at IS '建立的 UTC 絕對時間。';
COMMENT ON COLUMN commission.job.updated_at IS '最近更新時間（DB 時鐘）。';
COMMENT ON COLUMN commission.job.kind IS '工作類型：calculate_commission_run 或 assemble_payout_batch。';
COMMENT ON COLUMN commission.job.payload IS '工作輸入 JSON 物件（例如 run_id 或 batch_id）；建立後不可變更。';
COMMENT ON COLUMN commission.job.status IS 'pending / leased / retry / done / dead_letter。';
COMMENT ON COLUMN commission.job.attempt_count IS '已失敗嘗試次數。';
COMMENT ON COLUMN commission.job.max_attempts IS '進入 dead_letter 前的最大嘗試次數；建立後不可變更。';
COMMENT ON COLUMN commission.job.lease_owner IS '目前持租的 worker ID。';
COMMENT ON COLUMN commission.job.lease_until IS '租約到期 UTC 時間。';
COMMENT ON COLUMN commission.job.next_attempt_at IS '允許下次重試的 UTC 時間。';
COMMENT ON COLUMN commission.job.last_error_code IS '最近一次非敏感錯誤代碼。';
COMMENT ON COLUMN commission.job.redrive_reason IS 'dead_letter 人工重送原因（<=500 字）。';

-- ---------------------------------------------------------------------------
-- 5. commission.payout_line immutability guard
--    Once accepted is recorded (true/false), it cannot be flipped or cleared;
--    all identity and amount columns on payout_line are immutable after insert.
-- ---------------------------------------------------------------------------
CREATE FUNCTION commission.guard_payout_line_terms() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.accepted IS NOT NULL AND NEW.accepted IS DISTINCT FROM OLD.accepted THEN
    RAISE EXCEPTION 'payout_line acceptance outcome is immutable once recorded'
      USING ERRCODE = '23514';
  END IF;
  IF (to_jsonb(NEW) - ARRAY['accepted', 'version', 'updated_at'])
     IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['accepted', 'version', 'updated_at']) THEN
    RAISE EXCEPTION 'immutable payout_line identity or amount'
      USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS m12_payout_line_immutable_terms ON commission.payout_line;
CREATE TRIGGER m12_payout_line_immutable_terms BEFORE UPDATE ON commission.payout_line
  FOR EACH ROW EXECUTE FUNCTION commission.guard_payout_line_terms();

-- ---------------------------------------------------------------------------
-- 6. Least-privilege grants (0004_database_roles.sql ran before M12/001 and this file).
--    No DELETE or TRUNCATE granted to longhao_m12 or longhao_audit.
-- ---------------------------------------------------------------------------
REVOKE ALL ON FUNCTION commission.guard_policy_version_terms() FROM PUBLIC;
REVOKE ALL ON FUNCTION commission.guard_payout_line_terms() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION commission.guard_policy_version_terms(), commission.guard_payout_line_terms()
  TO longhao_m12;

GRANT SELECT, INSERT ON
  commission.payout_batch_run,
  commission.payout_batch_ack,
  commission.calculation_run_recognition,
  commission.pending_adjustment_draft,
  commission.command_response
  TO longhao_m12;
GRANT SELECT, INSERT, UPDATE ON commission.job TO longhao_m12;

GRANT SELECT ON
  commission.payout_batch_run,
  commission.payout_batch_ack,
  commission.calculation_run_recognition,
  commission.pending_adjustment_draft,
  commission.command_response,
  commission.job
  TO longhao_audit;

COMMIT;
