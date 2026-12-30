-- UX5-LEDGER-DEV-9 steward proposal only. Apply after database/migrations/ and
-- database/proposals/M14/001_finance_control.sql. Adds only what those two
-- cannot hold for apps/api/src/modules/finance_control/repository.py StoreState.
-- Mapping, adapter duties and open decisions: finance-control-persistence-contract.md.
BEGIN;
SET LOCAL lock_timeout = '5s';

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_attribute
    WHERE attrelid = 'finance.refund'::regclass AND attname = 'provider_idempotency_key' AND NOT attisdropped
  ) THEN
    RAISE EXCEPTION 'apply database/proposals/M14/001_finance_control.sql first' USING ERRCODE = '55000';
  END IF;
END $$;

-- ---- columns missing from existing tables -----------------------------------
-- Nullable where existing rows have no source for the value. The repository must
-- refuse such rows instead of guessing.

ALTER TABLE finance.invoice
  ADD COLUMN invoice_type text CHECK (invoice_type IN ('service','prepayment','adjustment'));
COMMENT ON COLUMN finance.invoice.invoice_type IS 'InvoiceCreate.invoice_type。';

ALTER TABLE finance.payment
  ADD COLUMN provider_intent_ref text,
  ADD COLUMN capture_evidence_asset_id uuid,
  ADD FOREIGN KEY (tenant_id, capture_evidence_asset_id) REFERENCES core.object_asset(tenant_id, id);
-- Capture replaces provider_transaction_id, but settlement files may still carry
-- the reference issued with the intent.
CREATE UNIQUE INDEX ux_m14_payment_provider_intent_ref
  ON finance.payment (tenant_id, provider, provider_intent_ref) WHERE provider_intent_ref IS NOT NULL;
COMMENT ON COLUMN finance.payment.provider_intent_ref IS '建立付款意圖時的供應商參照；請款後 provider_transaction_id 可能改變。';
COMMENT ON COLUMN finance.payment.capture_evidence_asset_id IS '確認收款回呼引用的證據。';

ALTER TABLE finance.settlement
  ADD COLUMN source_line jsonb CHECK (jsonb_typeof(source_line) = 'object');
-- The baseline key is batch:transaction, so a second batch could settle the same
-- transaction again. Same scope as StoreState.settlement_provider_index.
CREATE UNIQUE INDEX ux_m14_settlement_provider_transaction
  ON finance.settlement (tenant_id, (source_line ->> 'provider_transaction_ref')) WHERE source_line IS NOT NULL;
COMMENT ON COLUMN finance.settlement.source_line IS '結算檔原始行，金額為十進位字串。';

ALTER TABLE finance.reconciliation_item
  ADD COLUMN owner_id uuid,
  ADD COLUMN source_line jsonb CHECK (jsonb_typeof(source_line) = 'object'),
  ADD COLUMN resolution_evidence_asset_id uuid,
  ADD COLUMN created_by uuid,
  ADD COLUMN business_date date,
  ADD COLUMN held_receipt jsonb CHECK (jsonb_typeof(held_receipt) = 'object'),
  DROP CONSTRAINT m14_reconciliation_difference_type_ck,
  ADD CONSTRAINT m14_reconciliation_difference_type_ck CHECK (difference_type IS NULL OR difference_type IN (
    'unmatched_payment','unmatched_settlement','amount_mismatch','duplicate','fee_mismatch','timing','third_party_payer'
  )) NOT VALID,
  ADD CONSTRAINT m14_reconciliation_review_ck CHECK (resolved_by IS NULL OR created_by IS NULL OR resolved_by <> created_by),
  ADD FOREIGN KEY (tenant_id, created_by) REFERENCES core.actor(tenant_id, id),
  ADD FOREIGN KEY (tenant_id, owner_id) REFERENCES core.actor(tenant_id, id),
  ADD FOREIGN KEY (tenant_id, resolution_evidence_asset_id) REFERENCES core.object_asset(tenant_id, id);
COMMENT ON COLUMN finance.reconciliation_item.owner_id IS 'ReconciliationItem.owner_id。';
COMMENT ON COLUMN finance.reconciliation_item.created_by IS '匯入結算檔的人員，不得核定自己匯入的差異。';
COMMENT ON COLUMN finance.reconciliation_item.business_date IS '結算日或供應商收款日，決定差異屬於哪個會計期間。';
COMMENT ON COLUMN finance.reconciliation_item.held_receipt IS '付款人待核實時保留的原收款通知，核實後據以入帳。';
COMMENT ON COLUMN finance.reconciliation_item.source_line IS '結算檔原始行，配對後原樣寫入 finance.settlement。';
COMMENT ON COLUMN finance.reconciliation_item.resolution_evidence_asset_id IS '最近一次裁決引用的證據。';

-- Invoice and currency are reached through the line, so they are not copied here.
ALTER TABLE finance.service_schedule
  ADD COLUMN invoice_line_id uuid,
  ADD FOREIGN KEY (tenant_id, invoice_line_id) REFERENCES finance.invoice_line(tenant_id, id);
CREATE INDEX ix_finance_service_schedule_invoice_line_id ON finance.service_schedule (tenant_id, invoice_line_id);
COMMENT ON COLUMN finance.service_schedule.invoice_line_id IS '產生本排程的發票行；發票與幣別由此取得。';

-- A batch posts what it could recognize and names what it left out, so exception_count
-- may stay above zero. An empty batch with exceptions still cannot be posted.
DO $$
DECLARE old_check text;
BEGIN
  SELECT conname INTO STRICT old_check FROM pg_constraint
  WHERE conrelid = 'finance.revenue_run'::regclass AND contype = 'c'
    AND pg_get_constraintdef(oid) LIKE '%dry_run%' AND pg_get_constraintdef(oid) LIKE '%exception_count = 0%';
  EXECUTE format('ALTER TABLE finance.revenue_run DROP CONSTRAINT %I', old_check);
END $$;
ALTER TABLE finance.revenue_run
  ADD COLUMN adjusts_close_id uuid,
  ADD COLUMN adjustment_reason_code text,
  ADD COLUMN adjustment_evidence_id uuid,
  ADD COLUMN accounting_date date,
  ADD CONSTRAINT m14_revenue_run_posting_ck CHECK (status NOT IN ('approved','posted') OR (
    NOT dry_run AND approved_by IS NOT NULL AND approved_at IS NOT NULL AND (exception_count = 0 OR entry_count > 0))),
  ADD CONSTRAINT m14_revenue_run_adjustment_ck CHECK (
    (adjusts_close_id IS NULL) = (adjustment_reason_code IS NULL) AND (adjusts_close_id IS NULL) = (adjustment_evidence_id IS NULL)),
  ADD FOREIGN KEY (tenant_id, adjustment_evidence_id) REFERENCES core.object_asset(tenant_id, id);
COMMENT ON COLUMN finance.revenue_run.adjusts_close_id IS '補認列所更正的關帳版本。';
COMMENT ON COLUMN finance.revenue_run.accounting_date IS '分錄入帳日。更正已關帳期間時由覆核人指定。';

ALTER TABLE finance.revenue_recognition
  ADD COLUMN period_start date,
  ADD COLUMN period_end date,
  ADD CONSTRAINT m14_recognition_period_ck CHECK ((period_start IS NULL) = (period_end IS NULL) AND period_end > period_start);
COMMENT ON COLUMN finance.revenue_recognition.period_start IS '本列涵蓋的履約起日；空值表示涵蓋整段排程。';
COMMENT ON COLUMN finance.revenue_recognition.period_end IS '本列涵蓋的履約迄日（不含）。';

ALTER TABLE finance.refund
  ADD COLUMN preview_sha256 char(64) CHECK (preview_sha256 ~ '^[0-9a-f]{64}$'),
  ADD COLUMN allocation_snapshot_id uuid,
  ADD COLUMN approval_evidence_asset_ids jsonb NOT NULL DEFAULT '[]'::jsonb
    CHECK (jsonb_typeof(approval_evidence_asset_ids) = 'array'),
  ADD COLUMN provider_receipt_asset_id uuid,
  ADD FOREIGN KEY (tenant_id, provider_receipt_asset_id) REFERENCES core.object_asset(tenant_id, id),
  -- An outcome that may be unknown can only be looked up by its provider key.
  ADD CONSTRAINT m14_refund_submission_key_ck CHECK (
    status NOT IN ('submitted','reconciliation_required') OR provider_idempotency_key IS NOT NULL
  ) NOT VALID;
COMMENT ON COLUMN finance.refund.preview_sha256 IS '申請時綁定的試算摘要。';
COMMENT ON COLUMN finance.refund.allocation_snapshot_id IS 'finance.refund_confirmed 事件的分配快照 ID。';
COMMENT ON COLUMN finance.refund.approval_evidence_asset_ids IS '核准時引用的證據 ID 陣列；未驗證是否存在於 core.object_asset。';
COMMENT ON COLUMN finance.refund.provider_receipt_asset_id IS '供應商確認退款的回執。';

CREATE FUNCTION finance.guard_refund_provider_key() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.provider_idempotency_key IS NOT NULL
     AND NEW.provider_idempotency_key IS DISTINCT FROM OLD.provider_idempotency_key THEN
    RAISE EXCEPTION 'provider idempotency key is fixed once submitted' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER m14_refund_provider_key BEFORE UPDATE ON finance.refund
FOR EACH ROW EXECUTE FUNCTION finance.guard_refund_provider_key();

-- One wire allocation is stored as several rows. Two allocations may share an
-- invoice line, so the position is needed to rebuild the original list.
ALTER TABLE finance.refund_allocation
  ADD COLUMN allocation_no integer CHECK (allocation_no > 0);
CREATE UNIQUE INDEX ux_m14_refund_allocation_position
  ON finance.refund_allocation (tenant_id, refund_id, allocation_no, allocation_type) WHERE allocation_no IS NOT NULL;
COMMENT ON COLUMN finance.refund_allocation.allocation_no IS '原申請 allocations 的順序，從 1 起算。';

ALTER TABLE finance.accounting_export
  ADD COLUMN export_format text CHECK (export_format IN ('csv_v1','json_v1')),
  ADD COLUMN currency text CHECK (currency ~ '^[A-Z]{3}$'),
  ADD COLUMN replaces_export_id uuid CHECK (replaces_export_id <> id),
  ADD FOREIGN KEY (tenant_id, replaces_export_id) REFERENCES finance.accounting_export(tenant_id, id);
COMMENT ON COLUMN finance.accounting_export.replaces_export_id IS '會計系統明確拒收後重送時，指向被取代的批次。';
COMMENT ON COLUMN finance.accounting_export.export_format IS 'AccountingExportRequest.export_format。';
COMMENT ON COLUMN finance.accounting_export.currency IS 'debit_total 與 credit_total 的幣別。';

ALTER TABLE finance.control_exception
  ADD COLUMN created_by uuid,
  ADD FOREIGN KEY (tenant_id, created_by) REFERENCES core.actor(tenant_id, id);
COMMENT ON COLUMN finance.control_exception.created_by IS '開立控制例外的稽核人員。';

-- ---- refund intent ----------------------------------------------------------
-- database/proposals/ux-v5/refund/original-intent-contract.md. The exact UTF-8
-- body is evidence, so it is text and never reserialized.
CREATE TABLE finance.refund_intent (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  intent_key text NOT NULL CHECK (intent_key ~ '^[A-Za-z0-9._:-]{8,128}$'),
  actor_id uuid NOT NULL,
  payment_id uuid NOT NULL,
  body text NOT NULL,
  body_sha256 char(64) NOT NULL,
  status text NOT NULL DEFAULT 'prepared' CHECK (status IN ('prepared','accepted','returned')),
  consumed_at timestamptz,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, intent_key),
  FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, payment_id) REFERENCES finance.payment(tenant_id, id),
  CHECK (body_sha256 = encode(sha256(convert_to(body, 'UTF8')), 'hex')),
  CHECK (coalesce((body::json ->> 'original_payment_id')::uuid = payment_id
    AND (body::json ->> 'preview_sha256') ~ '^[0-9a-f]{64}$', false)),
  CHECK ((status = 'prepared') = (consumed_at IS NULL))
);
CREATE INDEX ix_finance_refund_intent_actor_id ON finance.refund_intent (tenant_id, actor_id);
CREATE INDEX ix_finance_refund_intent_payment_id ON finance.refund_intent (tenant_id, payment_id);

-- The lock covers a key that is reserved by one transaction while another one
-- uses it for a refund. Neither can see the other's uncommitted row.
CREATE FUNCTION finance.lock_refund_key(p_tenant uuid, p_key text) RETURNS void LANGUAGE sql AS $$
  SELECT pg_advisory_xact_lock(hashtextextended('m14_refund_key:' || p_tenant::text || ':' || p_key, 0))
$$;

CREATE FUNCTION finance.guard_refund_intent() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE existing finance.refund%ROWTYPE;
BEGIN
  PERFORM finance.lock_refund_key(NEW.tenant_id, NEW.intent_key);
  SELECT * INTO existing FROM finance.refund WHERE tenant_id = NEW.tenant_id AND idempotency_key = NEW.intent_key;
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'prepared' OR existing.id IS NOT NULL THEN
      RAISE EXCEPTION 'refund intent key is already used' USING ERRCODE = '23514';
    END IF;
  ELSIF OLD.status <> 'prepared' OR NEW.status = 'prepared' THEN
    RAISE EXCEPTION 'refund intent is single use' USING ERRCODE = '23514';
  ELSIF NEW.status = 'returned' AND existing.id IS NOT NULL THEN
    RAISE EXCEPTION 'returned refund intent already has a refund' USING ERRCODE = '23514';
  ELSIF NEW.status = 'accepted' AND (existing.payment_id, existing.prepared_by, existing.preview_sha256::text)
      IS DISTINCT FROM (NEW.payment_id, NEW.actor_id, NEW.body::json ->> 'preview_sha256') THEN
    RAISE EXCEPTION 'accepted refund intent does not match its refund' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER fixed_original BEFORE UPDATE ON finance.refund_intent
FOR EACH ROW EXECUTE FUNCTION core.guard_fixed_record('{status,consumed_at}');
CREATE TRIGGER guard_row BEFORE UPDATE ON finance.refund_intent
FOR EACH ROW EXECUTE FUNCTION core.touch_version();
CREATE TRIGGER single_use BEFORE INSERT OR UPDATE ON finance.refund_intent
FOR EACH ROW EXECUTE FUNCTION finance.guard_refund_intent();

-- A refund whose key was reserved must consume that reservation in the same
-- transaction. Checked at commit, because the refund is inserted first.
CREATE FUNCTION finance.assert_refund_intent_consumed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM finance.lock_refund_key(NEW.tenant_id, NEW.idempotency_key);
  IF EXISTS (SELECT 1 FROM finance.refund_intent WHERE tenant_id = NEW.tenant_id
             AND intent_key = NEW.idempotency_key AND status <> 'accepted') THEN
    RAISE EXCEPTION 'refund must consume its reserved intent' USING ERRCODE = '23514';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER m14_refund_intent_consumed AFTER INSERT ON finance.refund
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION finance.assert_refund_intent_consumed();

-- ---- provider callbacks and settlement files --------------------------------
-- core.inbox is for platform events. Provider callbacks have no schema version,
-- aggregate version or sequence, so storing them there would mean inventing them.
CREATE TABLE finance.provider_callback_receipt (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  callback_type text NOT NULL CHECK (callback_type IN ('payment','refund')),
  event_id uuid NOT NULL,
  payload_sha256 char(64) NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
  status text NOT NULL CHECK (status IN ('accepted','quarantined')),
  payment_id uuid,
  refund_id uuid,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, callback_type, event_id),
  FOREIGN KEY (tenant_id, payment_id) REFERENCES finance.payment(tenant_id, id),
  FOREIGN KEY (tenant_id, refund_id) REFERENCES finance.refund(tenant_id, id),
  CHECK ((callback_type = 'payment') = (payment_id IS NOT NULL) AND (callback_type = 'refund') = (refund_id IS NOT NULL))
);
CREATE INDEX ix_finance_provider_callback_receipt_payment_id ON finance.provider_callback_receipt (tenant_id, payment_id);
CREATE INDEX ix_finance_provider_callback_receipt_refund_id ON finance.provider_callback_receipt (tenant_id, refund_id);

CREATE TABLE finance.settlement_import (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  status text NOT NULL CHECK (status IN ('received','parsing','matched','exceptions','rejected')),
  provider text NOT NULL,
  batch_ref text NOT NULL,
  settlement_date date NOT NULL,
  statement_asset_id uuid NOT NULL,
  statement_sha256 char(64) NOT NULL CHECK (statement_sha256 ~ '^[0-9a-f]{64}$'),
  format_version text NOT NULL,
  currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
  declared_gross numeric(20,6) NOT NULL,
  declared_fee numeric(20,6) NOT NULL,
  declared_net numeric(20,6) NOT NULL,
  declared_count integer NOT NULL CHECK (declared_count >= 0),
  gross numeric(20,6) NOT NULL DEFAULT 0,
  fee numeric(20,6) NOT NULL DEFAULT 0,
  net numeric(20,6) NOT NULL DEFAULT 0,
  matched_count integer NOT NULL DEFAULT 0 CHECK (matched_count >= 0),
  exception_count integer NOT NULL DEFAULT 0 CHECK (exception_count >= 0),
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, statement_asset_id) REFERENCES core.object_asset(tenant_id, id),
  CHECK (net = gross - fee),
  -- A rejected file may declare totals that do not reconcile. That is why it was rejected.
  CHECK (status IN ('received','parsing','rejected') OR declared_net = declared_gross - declared_fee)
);
-- The same file is imported once. A rejected file may be sent again.
CREATE UNIQUE INDEX ux_m14_settlement_import_statement
  ON finance.settlement_import (tenant_id, provider, batch_ref, statement_sha256) WHERE status <> 'rejected';
CREATE INDEX ix_finance_settlement_import_statement_asset_id ON finance.settlement_import (tenant_id, statement_asset_id);
CREATE TRIGGER fixed_original BEFORE UPDATE ON finance.settlement_import
FOR EACH ROW EXECUTE FUNCTION core.guard_fixed_record('{status,gross,fee,net,matched_count,exception_count}');
CREATE TRIGGER guard_row BEFORE UPDATE ON finance.settlement_import
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

-- ---- projections of other modules' events -----------------------------------
-- contract.contract has the live state. Recognition needs the state M14 has
-- consumed, which commits together with its core.inbox receipt.
CREATE TABLE finance.contract_snapshot (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  contract_id uuid NOT NULL,
  customer_id uuid,
  accepted boolean NOT NULL DEFAULT false,
  effective_at timestamptz,
  service_starts_at timestamptz,
  service_ends_at timestamptz,
  terminated_at timestamptz,
  refund_evaluation_required boolean NOT NULL DEFAULT false,
  ended_services jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(ended_services) = 'object'),
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, contract_id),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.contract(tenant_id, id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer(tenant_id, id)
);
CREATE INDEX ix_finance_contract_snapshot_customer_id ON finance.contract_snapshot (tenant_id, customer_id);
CREATE TRIGGER guard_row BEFORE UPDATE ON finance.contract_snapshot
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

-- M14 cannot read commission.calculation_run, and commission.adjustment has no
-- refund or original recipient. References are not foreign keys for that reason.
CREATE TABLE finance.commission_notice (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  notice_type text NOT NULL CHECK (notice_type IN ('run_approved','adjustment_recorded')),
  reference_id uuid NOT NULL,
  payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, notice_type, reference_id),
  CHECK (coalesce((payload ->> CASE notice_type WHEN 'run_approved' THEN 'run_id' ELSE 'adjustment_id' END)::uuid
    = reference_id, false))
);
CREATE TRIGGER guard_row BEFORE UPDATE ON finance.commission_notice
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

-- ---- accounting export claims -----------------------------------------------
-- journal_ids is a JSON array, which cannot stop two exports from claiming the
-- same journal at the same time.
CREATE TABLE finance.accounting_export_journal (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  journal_id uuid NOT NULL,
  export_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, journal_id),
  FOREIGN KEY (tenant_id, journal_id) REFERENCES finance.journal(tenant_id, id),
  FOREIGN KEY (tenant_id, export_id) REFERENCES finance.accounting_export(tenant_id, id)
);
CREATE INDEX ix_finance_accounting_export_journal_export_id ON finance.accounting_export_journal (tenant_id, export_id);
CREATE FUNCTION finance.guard_export_claim() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.tenant_id, NEW.journal_id) IS DISTINCT FROM (OLD.tenant_id, OLD.journal_id)
     OR NOT EXISTS (SELECT 1 FROM finance.accounting_export
                    WHERE tenant_id = OLD.tenant_id AND id = OLD.export_id
                      AND NOT accepted_journal_ids ? OLD.journal_id::text
                      AND (status = 'failed' OR rejected_journal_ids ? OLD.journal_id::text)) THEN
    RAISE EXCEPTION 'journal already belongs to a live export' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard_row BEFORE UPDATE ON finance.accounting_export_journal
FOR EACH ROW EXECUTE FUNCTION finance.guard_export_claim();

-- ---- month close and corrections of a closed period --------------------------
-- Each approval or later correction is one more row. No version is ever changed.
CREATE TABLE finance.period_close (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  period_start date NOT NULL,
  period_end date NOT NULL CHECK (period_end > period_start),
  close_version integer NOT NULL CHECK (close_version > 0),
  kind text NOT NULL CHECK (kind IN ('close','correction')),
  previous_id uuid,
  control jsonb NOT NULL CHECK (jsonb_typeof(control) = 'object'),
  control_sha256 char(64) NOT NULL CHECK (control_sha256 ~ '^[0-9a-f]{64}$'),
  disclosures jsonb NOT NULL CHECK (jsonb_typeof(disclosures) = 'array'),
  adjustments jsonb NOT NULL CHECK (jsonb_typeof(adjustments) = 'array'),
  reason_code text NOT NULL,
  review_evidence_id uuid NOT NULL,
  approved_by uuid NOT NULL,
  created_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, period_start, period_end, close_version),
  UNIQUE (tenant_id, previous_id),
  CHECK ((close_version = 1) = (kind = 'close') AND (close_version = 1) = (previous_id IS NULL)),
  FOREIGN KEY (tenant_id, previous_id) REFERENCES finance.period_close(tenant_id, id),
  FOREIGN KEY (tenant_id, review_evidence_id) REFERENCES core.object_asset(tenant_id, id),
  FOREIGN KEY (tenant_id, approved_by) REFERENCES core.actor(tenant_id, id)
);
ALTER TABLE finance.revenue_run
  ADD FOREIGN KEY (tenant_id, adjusts_close_id) REFERENCES finance.period_close(tenant_id, id);

CREATE TABLE finance.period_correction (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  recognition_id uuid NOT NULL,
  original_journal_id uuid NOT NULL,
  close_id uuid NOT NULL,
  amount numeric(20,6) NOT NULL CHECK (amount > 0),
  currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
  reason_code text NOT NULL,
  evidence_asset_id uuid NOT NULL,
  status text NOT NULL CHECK (status IN ('review_pending','posted','rejected')),
  prepared_by uuid NOT NULL,
  approved_by uuid CHECK (approved_by <> prepared_by),
  accounting_date date,
  journal_id uuid,
  PRIMARY KEY (tenant_id, id),
  CHECK ((status = 'review_pending') = (approved_by IS NULL)),
  CHECK ((status = 'posted') = (journal_id IS NOT NULL) AND (status = 'posted') = (accounting_date IS NOT NULL)),
  FOREIGN KEY (tenant_id, recognition_id) REFERENCES finance.revenue_recognition(tenant_id, id),
  FOREIGN KEY (tenant_id, original_journal_id) REFERENCES finance.journal(tenant_id, id),
  FOREIGN KEY (tenant_id, close_id) REFERENCES finance.period_close(tenant_id, id),
  FOREIGN KEY (tenant_id, journal_id) REFERENCES finance.journal(tenant_id, id),
  FOREIGN KEY (tenant_id, evidence_asset_id) REFERENCES core.object_asset(tenant_id, id),
  FOREIGN KEY (tenant_id, prepared_by) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, approved_by) REFERENCES core.actor(tenant_id, id)
);
CREATE TRIGGER guard_row BEFORE UPDATE ON finance.period_correction
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

-- ---- evidence and legal hold ------------------------------------------------
CREATE TABLE finance.evidence_export (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  status text NOT NULL CHECK (status IN ('queued','building','ready','failed','expired')),
  scope text NOT NULL CHECK (scope IN ('customer','application','contract','publication','commission_run','refund')),
  subject_id uuid NOT NULL,
  purpose text NOT NULL CHECK (purpose IN ('internal_audit','regulatory_exam','complaint_investigation','litigation')),
  include_restricted_aml boolean NOT NULL,
  approval_record_id uuid NOT NULL,
  requester_id uuid NOT NULL,
  expires_at timestamptz NOT NULL,
  manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest) = 'array'),
  manifest_sha256 char(64) CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
  manifest_asset_id uuid,
  export_asset_id uuid,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, approval_record_id) REFERENCES core.object_asset(tenant_id, id),
  FOREIGN KEY (tenant_id, requester_id) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, manifest_asset_id) REFERENCES core.object_asset(tenant_id, id),
  FOREIGN KEY (tenant_id, export_asset_id) REFERENCES core.object_asset(tenant_id, id)
);
CREATE INDEX ix_finance_evidence_export_requester_id ON finance.evidence_export (tenant_id, requester_id);
CREATE TRIGGER fixed_original BEFORE UPDATE ON finance.evidence_export
FOR EACH ROW EXECUTE FUNCTION core.guard_fixed_record('{status,manifest,manifest_sha256,manifest_asset_id,export_asset_id}');
CREATE TRIGGER guard_row BEFORE UPDATE ON finance.evidence_export
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

-- core.legal_hold stays the enforced record, one append-only row per subject.
-- It has no authority evidence, review date or grouping, so those live here.
CREATE TABLE finance.legal_hold_case (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','released')),
  scope text NOT NULL CHECK (scope IN ('customer','contract','publication','commission_run','refund','record_set')),
  reason_code text NOT NULL,
  authority_evidence_asset_id uuid NOT NULL,
  created_by uuid NOT NULL,
  review_due_at timestamptz NOT NULL,
  released_by uuid,
  released_reason_code text,
  released_at timestamptz,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, authority_evidence_asset_id) REFERENCES core.object_asset(tenant_id, id),
  FOREIGN KEY (tenant_id, created_by) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, released_by) REFERENCES core.actor(tenant_id, id),
  CHECK (released_by <> created_by),
  CHECK (num_nonnulls(released_by, released_reason_code, released_at) = CASE status WHEN 'released' THEN 3 ELSE 0 END)
);
CREATE INDEX ix_finance_legal_hold_case_created_by ON finance.legal_hold_case (tenant_id, created_by);
CREATE TRIGGER fixed_original BEFORE UPDATE ON finance.legal_hold_case
FOR EACH ROW EXECUTE FUNCTION core.guard_fixed_record('{status,released_by,released_reason_code,released_at}');
CREATE TRIGGER guard_row BEFORE UPDATE ON finance.legal_hold_case
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

CREATE TABLE finance.legal_hold_subject (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  hold_id uuid NOT NULL,
  position integer NOT NULL CHECK (position > 0),
  core_hold_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, hold_id, position),
  UNIQUE (tenant_id, core_hold_id),
  FOREIGN KEY (tenant_id, hold_id) REFERENCES finance.legal_hold_case(tenant_id, id),
  FOREIGN KEY (tenant_id, core_hold_id) REFERENCES core.legal_hold(tenant_id, id)
);

-- ---- command receipts and jobs ----------------------------------------------
-- core.idempotency_record is readable by every module, so it only gets a locator.
-- The original response is json, which keeps its key order for an exact replay.
CREATE TABLE finance.command_response (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  receipt_id uuid NOT NULL,
  response json NOT NULL CHECK (json_typeof(response) = 'object'),
  error json CHECK (json_typeof(error) = 'object'),
  PRIMARY KEY (tenant_id, receipt_id),
  FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record(tenant_id, id)
);

-- core.job_lease only holds a scheduler lease and fencing token.
CREATE TABLE finance.control_job (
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
  PRIMARY KEY (tenant_id, id),
  CHECK ((status = 'leased') = (lease_owner IS NOT NULL AND lease_until IS NOT NULL))
);

-- A decision may precede the contract snapshot. Keep each applied instruction with its receipt.
CREATE TABLE finance.renewal_notice (
  tenant_id uuid NOT NULL,
  consumer text NOT NULL DEFAULT 'M14' CHECK (consumer = 'M14'),
  producer text NOT NULL DEFAULT 'M02' CHECK (producer = 'M02'),
  event_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  contract_service_ids jsonb NOT NULL CHECK (
    jsonb_typeof(contract_service_ids) = 'array' AND jsonb_array_length(contract_service_ids) > 0),
  decision text NOT NULL CHECK (decision IN ('authorized', 'declined')),
  service_ends_at timestamptz NOT NULL,
  recorded_at timestamptz NOT NULL CHECK (recorded_at < service_ends_at),
  aggregate_version integer NOT NULL CHECK (aggregate_version > 0),
  PRIMARY KEY (tenant_id, event_id),
  UNIQUE (tenant_id, contract_id, aggregate_version),
  FOREIGN KEY (tenant_id, consumer, producer, event_id)
    REFERENCES core.inbox (tenant_id, consumer, producer, event_id)
);

-- ---- isolation and grants ---------------------------------------------------
DO $$
DECLARE table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY[
    'refund_intent', 'provider_callback_receipt', 'settlement_import', 'contract_snapshot', 'commission_notice',
    'accounting_export_journal', 'evidence_export', 'legal_hold_case', 'legal_hold_subject', 'command_response',
    'control_job', 'period_close', 'period_correction', 'renewal_notice'
  ] LOOP
    EXECUTE format('ALTER TABLE finance.%I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE finance.%I FORCE ROW LEVEL SECURITY', table_name);
    EXECUTE format('CREATE POLICY tenant_isolation ON finance.%I USING (tenant_id = core.current_tenant_id()) '
      'WITH CHECK (tenant_id = core.current_tenant_id())', table_name);
    EXECUTE format('GRANT SELECT, INSERT ON finance.%I TO longhao_m14', table_name);
    IF table_name IN ('provider_callback_receipt', 'legal_hold_subject', 'command_response', 'period_close', 'renewal_notice') THEN
      EXECUTE format('CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON finance.%I '
        'FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', table_name);
    ELSE
      EXECUTE format('GRANT UPDATE ON finance.%I TO longhao_m14', table_name);
    END IF;
  END LOOP;
END $$;

-- M14/001 created these after 0004 had granted the existing finance tables.
GRANT SELECT, INSERT ON finance.reconciliation_automation_run, finance.reconciliation_automation_review TO longhao_m14;

REVOKE ALL ON FUNCTION finance.guard_refund_provider_key(), finance.lock_refund_key(uuid, text),
  finance.guard_refund_intent(), finance.assert_refund_intent_consumed(), finance.guard_export_claim() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION finance.lock_refund_key(uuid, text) TO longhao_m14;
COMMIT;
