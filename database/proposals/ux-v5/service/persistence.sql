-- UX5-SERVICE-DEV-19 / M13 persistence proposal. Proposal only; the data
-- steward owns merge, numbering and conflict resolution against
-- database/migrations/. Baseline: database/migrations/0001..0004 (core.*,
-- support.case_file/interaction/sla_event/response_draft/response_approval/
-- response_dispatch/response_attempt/response_receipt, longhao_m13 role).
-- Supersedes and relocates database/proposals/M13/001_service_cases.sql into
-- the ux-v5 proposal layout; its five additions (case_file maintenance/
-- refund/SLA/escalation columns, support.case_resolution,
-- support.response_dispatch lease columns, support.webhook_nonce, the
-- CAS/append-only triggers and tenant_isolation RLS it wires) are carried
-- over unchanged below so this file alone, applied after 0001..0004, is a
-- complete, idempotent M13 storage schema. Its own content is not re-reviewed
-- by this task.
SET TIME ZONE 'UTC';

-- =============================================================================
-- 1. Carried over from database/proposals/M13/001_service_cases.sql
-- =============================================================================

ALTER TABLE support.case_file
  ADD COLUMN IF NOT EXISTS maintenance_owner_id uuid,
  ADD COLUMN IF NOT EXISTS linked_refund_id uuid,
  ADD COLUMN IF NOT EXISTS sla_paused_reason text,
  ADD COLUMN IF NOT EXISTS escalated_queue text,
  ADD COLUMN IF NOT EXISTS escalated_due_at timestamptz,
  ADD COLUMN IF NOT EXISTS escalation_evidence_asset_id uuid;
DO $m13_carry_fk$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_maintenance_owner_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_maintenance_owner_fk
      FOREIGN KEY (tenant_id, maintenance_owner_id) REFERENCES core.actor(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_linked_refund_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_linked_refund_fk
      FOREIGN KEY (tenant_id, linked_refund_id) REFERENCES finance.refund(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_escalation_evidence_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_escalation_evidence_fk
      FOREIGN KEY (tenant_id, escalation_evidence_asset_id) REFERENCES core.object_asset(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_escalated_queue_ck') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_escalated_queue_ck
      CHECK (escalated_queue IS NULL OR escalated_queue IN ('analyst', 'finance', 'compliance', 'technical', 'service_supervisor')) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_escalation_pair_ck') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_escalation_pair_ck
      CHECK ((escalated_queue IS NULL) = (escalated_due_at IS NULL)) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_category_ck') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_category_ck
      CHECK (category IN ('application', 'contract', 'access', 'research_question', 'billing', 'refund', 'complaint', 'technical', 'other')) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_priority_ck') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_priority_ck
      CHECK (priority IN ('normal', 'high', 'urgent')) NOT VALID;
  END IF;
END
$m13_carry_fk$;
COMMENT ON COLUMN support.case_file.owner_actor_id IS '客服承辦人（wire ServiceCase.assignee_id）；與業務維護人分離。';
COMMENT ON COLUMN support.case_file.maintenance_owner_id IS '業務維護／轉換歸屬；只由ownership.assignment_changed投影更新，assign/resolve不得變更。';
COMMENT ON COLUMN support.case_file.linked_refund_id IS '指向 finance.refund；只能由客服提出escalation後，經finance.refund_confirmed事件回填，客服無approve/execute權限。';
COMMENT ON COLUMN support.case_file.sla_paused_reason IS '合規允許的SLA暫停理由版本化代碼；waiting_internal本身不自動暫停。';
COMMENT ON COLUMN support.case_file.escalated_queue IS '目前升級目標佇列；AML/compliance僅留安全狀態，不帶案情內容。';
COMMENT ON COLUMN support.case_file.escalated_due_at IS '升級回覆期限。';
COMMENT ON COLUMN support.case_file.escalation_evidence_asset_id IS '升級所需最小必要內容的物件參照；不得將原始案件全文放入本欄。';

CREATE TABLE IF NOT EXISTS support.case_resolution (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  case_id uuid NOT NULL,
  resolution_code text NOT NULL,
  resolution_summary text NOT NULL,
  customer_notice_evidence_id uuid NOT NULL,
  resolved_by uuid NOT NULL,
  resolved_at timestamptz NOT NULL,
  linked_refund_id uuid,
  follow_up_due_at timestamptz,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, case_id) REFERENCES support.case_file(tenant_id, id),
  FOREIGN KEY (tenant_id, customer_notice_evidence_id) REFERENCES core.object_asset(tenant_id, id),
  FOREIGN KEY (tenant_id, resolved_by) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, linked_refund_id) REFERENCES finance.refund(tenant_id, id),
  CHECK (version > 0),
  CHECK (length(resolution_code) BETWEEN 1 AND 80),
  CHECK (length(resolution_summary) BETWEEN 1 AND 4000)
);
COMMENT ON TABLE support.case_resolution IS 'M13 不可變結案證據；reopen後再次resolve新增一列，不覆寫或刪除原紀錄。';

ALTER TABLE support.response_dispatch
  ADD COLUMN IF NOT EXISTS lease_owner text,
  ADD COLUMN IF NOT EXISTS lease_until timestamptz,
  ADD COLUMN IF NOT EXISTS next_attempt_at timestamptz,
  ADD COLUMN IF NOT EXISTS attempt_count integer NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS last_error_code text;
DO $m13_carry_dispatch_ck$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_response_dispatch_attempt_count_ck') THEN
    ALTER TABLE support.response_dispatch ADD CONSTRAINT m13_response_dispatch_attempt_count_ck CHECK (attempt_count >= 0) NOT VALID;
  END IF;
END
$m13_carry_dispatch_ck$;
COMMENT ON COLUMN support.response_dispatch.lease_owner IS '目前持有發送lease的worker識別；null代表可被租用。';
COMMENT ON COLUMN support.response_dispatch.lease_until IS 'lease到期時間；逾期視為可再被租用。';
COMMENT ON COLUMN support.response_dispatch.next_attempt_at IS '下次允許重試時間（指數退避）。';
COMMENT ON COLUMN support.response_dispatch.attempt_count IS '已嘗試送出次數；達上限轉failed，不盲目重送unknown結果。';
COMMENT ON COLUMN support.response_dispatch.last_error_code IS '最近一次失敗的安全錯誤代碼。';

CREATE TABLE IF NOT EXISTS support.webhook_nonce (
  tenant_id uuid NOT NULL,
  provider text NOT NULL,
  nonce text NOT NULL,
  received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, provider, nonce),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  CHECK (length(nonce) BETWEEN 16 AND 128)
);
COMMENT ON TABLE support.webhook_nonce IS 'receive_service_response_receipt的X-Webhook-Nonce去重；同nonce重放一律拒絕，不視為應用層duplicate。';

DROP TRIGGER IF EXISTS m13_guard_evidence ON support.webhook_nonce;
CREATE TRIGGER m13_guard_evidence BEFORE UPDATE OR DELETE ON support.webhook_nonce
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

DROP TRIGGER IF EXISTS m13_touch_version ON support.case_file;
CREATE TRIGGER m13_touch_version BEFORE UPDATE ON support.case_file
FOR EACH ROW EXECUTE FUNCTION core.touch_version();
DROP TRIGGER IF EXISTS m13_touch_version ON support.response_draft;
CREATE TRIGGER m13_touch_version BEFORE UPDATE ON support.response_draft
FOR EACH ROW EXECUTE FUNCTION core.touch_version();
DROP TRIGGER IF EXISTS m13_touch_version ON support.response_dispatch;
CREATE TRIGGER m13_touch_version BEFORE UPDATE ON support.response_dispatch
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

DROP TRIGGER IF EXISTS m13_guard_evidence ON support.interaction;
CREATE TRIGGER m13_guard_evidence BEFORE UPDATE OR DELETE ON support.interaction
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
DROP TRIGGER IF EXISTS m13_guard_evidence ON support.sla_event;
CREATE TRIGGER m13_guard_evidence BEFORE UPDATE OR DELETE ON support.sla_event
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
DROP TRIGGER IF EXISTS m13_guard_evidence ON support.response_approval;
CREATE TRIGGER m13_guard_evidence BEFORE UPDATE OR DELETE ON support.response_approval
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
DROP TRIGGER IF EXISTS m13_guard_evidence ON support.response_attempt;
CREATE TRIGGER m13_guard_evidence BEFORE UPDATE OR DELETE ON support.response_attempt
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
DROP TRIGGER IF EXISTS m13_guard_evidence ON support.response_receipt;
CREATE TRIGGER m13_guard_evidence BEFORE UPDATE OR DELETE ON support.response_receipt
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
DROP TRIGGER IF EXISTS m13_guard_evidence ON support.case_resolution;
CREATE TRIGGER m13_guard_evidence BEFORE UPDATE OR DELETE ON support.case_resolution
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

DO $m13_rls_v1$
DECLARE
  table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY[
    'case_file', 'interaction', 'sla_event', 'response_draft', 'response_approval',
    'response_dispatch', 'response_attempt', 'response_receipt', 'case_resolution', 'webhook_nonce'
  ]
  LOOP
    EXECUTE format('ALTER TABLE support.%I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE support.%I FORCE ROW LEVEL SECURITY', table_name);
    IF NOT EXISTS (
      SELECT 1 FROM pg_policies WHERE schemaname = 'support' AND tablename = table_name AND policyname = 'tenant_isolation'
    ) THEN
      EXECUTE format(
        'CREATE POLICY tenant_isolation ON support.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())',
        table_name
      );
    END IF;
  END LOOP;
END
$m13_rls_v1$;

-- =============================================================================
-- 2. UX5-SERVICE-DEV-19 additions. Every StoreState field the restartable
--    repository contract needs that the baseline + carried-over proposal
--    above does not yet express: the remaining ServiceCase identity/handoff
--    columns, the immutable annual-review business key, UC-14 cost evidence
--    (exact Decimal amounts, never float), the operational job queue and the
--    local audit hash-chain helper (core.audit_event grants INSERT only).
-- =============================================================================

-- The baseline support.case_file predates intake_channel/subject/description
-- (ServiceCase's required open-case fields); every M13 command already
-- requires them, so they are NOT NULL once backfilled.
ALTER TABLE support.case_file
  ADD COLUMN IF NOT EXISTS intake_channel text,
  ADD COLUMN IF NOT EXISTS subject text,
  ADD COLUMN IF NOT EXISTS description text,
  ADD COLUMN IF NOT EXISTS payment_id uuid,
  ADD COLUMN IF NOT EXISTS original_content_asset_id uuid,
  ADD COLUMN IF NOT EXISTS service_origin text,
  ADD COLUMN IF NOT EXISTS contract_service_id uuid,
  ADD COLUMN IF NOT EXISTS contact_consent_id uuid,
  ADD COLUMN IF NOT EXISTS opening_actor_id uuid,
  ADD COLUMN IF NOT EXISTS handoff_actor_id uuid,
  ADD COLUMN IF NOT EXISTS handoff_credential_ref text,
  ADD COLUMN IF NOT EXISTS round_id uuid,
  ADD COLUMN IF NOT EXISTS prior_assignees jsonb NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS annual_review jsonb;
DO $m13_dev19_case_file_ck$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_intake_channel_ck') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_intake_channel_ck
      CHECK (intake_channel IN ('web', 'line', 'email', 'phone', 'onsite')) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_subject_ck') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_subject_ck
      CHECK (length(subject) BETWEEN 1 AND 200) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_description_ck') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_description_ck
      CHECK (length(description) BETWEEN 1 AND 12000) NOT VALID;
  END IF;
END
$m13_dev19_case_file_ck$;
COMMENT ON COLUMN support.case_file.intake_channel IS 'web/line/email/phone/onsite，依 api/openapi.yaml ServiceCaseCreate.intake_channel。';
COMMENT ON COLUMN support.case_file.subject IS '案件主旨。';
COMMENT ON COLUMN support.case_file.description IS '案件完整描述。';
DO $m13_dev19_case_file_fk$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_payment_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_payment_fk
      FOREIGN KEY (tenant_id, payment_id) REFERENCES finance.payment(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_original_content_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_original_content_fk
      FOREIGN KEY (tenant_id, original_content_asset_id) REFERENCES core.object_asset(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_contract_service_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_contract_service_fk
      FOREIGN KEY (tenant_id, contract_service_id) REFERENCES contract.contract_service(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_contact_consent_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_contact_consent_fk
      FOREIGN KEY (tenant_id, contact_consent_id) REFERENCES customer.consent(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_opening_actor_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_opening_actor_fk
      FOREIGN KEY (tenant_id, opening_actor_id) REFERENCES core.actor(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_handoff_actor_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_handoff_actor_fk
      FOREIGN KEY (tenant_id, handoff_actor_id) REFERENCES core.actor(tenant_id, id) NOT VALID;
  END IF;
END
$m13_dev19_case_file_fk$;
COMMENT ON COLUMN support.case_file.payment_id IS '指向 finance.payment；案件原始對應之付款，必須同一 tenant。';
COMMENT ON COLUMN support.case_file.original_content_asset_id IS '原始申訴／來信內容的物件參照；不得以案件摘要取代。';
COMMENT ON COLUMN support.case_file.service_origin IS '案件起源服務類型（例如 professional_request）；決定 work_queue 投影。';
COMMENT ON COLUMN support.case_file.contract_service_id IS '指向 contract.contract_service；鎖定本案所屬的合約服務項。';
COMMENT ON COLUMN support.case_file.contact_consent_id IS '指向 customer.consent；客服主動聯繫所需同意證據。';
COMMENT ON COLUMN support.case_file.opening_actor_id IS '開案承辦人；與目前 assignee（owner_actor_id）可不同。';
COMMENT ON COLUMN support.case_file.handoff_actor_id IS '最近一次升級／轉交的發起人。';
COMMENT ON COLUMN support.case_file.handoff_credential_ref IS '轉交所需之資格證據版本參照。';
COMMENT ON COLUMN support.case_file.round_id IS '所屬服務回合識別；用於跨模組關聯同一輪次的互動與事件。';
COMMENT ON COLUMN support.case_file.prior_assignees IS '曾經承辦過的 actor id 清單（JSON 陣列），用於重新指派時的歷史核對。';
COMMENT ON COLUMN support.case_file.annual_review IS 'UC-14-A 年度回顧原始義務、修正歷史與約診紀錄；schema_version 由應用層的 storage_codec 驗證，不支援的版本拒絕讀回。';

CREATE TABLE IF NOT EXISTS support.annual_review_case_index (
  tenant_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  obligation_id text NOT NULL,
  cycle_id text NOT NULL,
  case_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, contract_id, obligation_id, cycle_id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, case_id) REFERENCES support.case_file(tenant_id, id)
);
COMMENT ON TABLE support.annual_review_case_index IS '年度回顧不可變業務鍵（contract/obligation/cycle）到原案件的索引；案件結案後仍保留，避免重複開案。';

DROP TRIGGER IF EXISTS m13_guard_evidence ON support.annual_review_case_index;
CREATE TRIGGER m13_guard_evidence BEFORE UPDATE OR DELETE ON support.annual_review_case_index
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

ALTER TABLE support.interaction
  ADD COLUMN IF NOT EXISTS summary text,
  ADD COLUMN IF NOT EXISTS publication_reference_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS round_id uuid,
  ADD COLUMN IF NOT EXISTS fingerprint char(64);
COMMENT ON COLUMN support.interaction.summary IS '人工或AI摘要內容；原始內容仍在 content_asset_id。';
COMMENT ON COLUMN support.interaction.publication_reference_ids IS '本次互動引用的已發布內容 id（JSON 陣列）。';
COMMENT ON COLUMN support.interaction.round_id IS '記錄互動當下案件所屬的服務回合。';
COMMENT ON COLUMN support.interaction.fingerprint IS '同一 external_message_id 重送時用於核對內容是否一致的 canonical hash；內容不同必須拒絕，不可靜默覆寫。';

ALTER TABLE support.sla_event
  ADD COLUMN IF NOT EXISTS target_queue text,
  ADD COLUMN IF NOT EXISTS round_id uuid,
  ADD COLUMN IF NOT EXISTS note text,
  ADD COLUMN IF NOT EXISTS evidence_asset_ids jsonb NOT NULL DEFAULT '[]'::jsonb;
COMMENT ON COLUMN support.sla_event.target_queue IS '升級事件的目標佇列（action=escalated 時使用）。';
COMMENT ON COLUMN support.sla_event.round_id IS '事件發生當下案件所屬的服務回合。';
COMMENT ON COLUMN support.sla_event.note IS '人工補充說明；不得含未經遮罩的客戶原文。';
COMMENT ON COLUMN support.sla_event.evidence_asset_ids IS '佐證物件參照清單（JSON 陣列）。';

ALTER TABLE support.response_draft
  ADD COLUMN IF NOT EXISTS draft_text text;
COMMENT ON COLUMN support.response_draft.draft_text IS '草稿文字內容的本地快取；content_asset_id/content_sha256 才是權威證據。';

ALTER TABLE support.response_dispatch
  ADD COLUMN IF NOT EXISTS round_id uuid;
COMMENT ON COLUMN support.response_dispatch.round_id IS '送出當下案件所屬的服務回合。';

ALTER TABLE support.response_receipt
  ADD COLUMN IF NOT EXISTS matched_attempt_id uuid;
COMMENT ON COLUMN support.response_receipt.matched_attempt_id IS '核對出的對應 support.response_attempt；回條先於或晚於送出嘗試送達時可為 NULL。';

CREATE TABLE IF NOT EXISTS support.fulfillment (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  case_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  contract_service_id uuid NOT NULL,
  entitlement_id uuid NOT NULL,
  actor_id uuid NOT NULL,
  occurred_at timestamptz NOT NULL,
  recorded_at timestamptz NOT NULL,
  minutes_spent integer NOT NULL,
  outcome text NOT NULL,
  outcome_summary text NOT NULL,
  publication_id uuid,
  report_version_id uuid,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, case_id) REFERENCES support.case_file(tenant_id, id),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.contract(tenant_id, id),
  FOREIGN KEY (tenant_id, contract_service_id) REFERENCES contract.contract_service(tenant_id, id),
  FOREIGN KEY (tenant_id, entitlement_id) REFERENCES contract.entitlement(tenant_id, id),
  FOREIGN KEY (tenant_id, publication_id) REFERENCES publication.publication(tenant_id, id),
  CHECK (version > 0),
  CHECK (minutes_spent > 0 AND minutes_spent <= 1440),
  CHECK ((publication_id IS NULL) = (report_version_id IS NULL))
);
COMMENT ON TABLE support.fulfillment IS 'UC-14 服務履行紀錄；不可變，供成本分攤的 cost_ref 比對 id/version/contract_service_id/actor_id/occurred_at。';

DROP TRIGGER IF EXISTS m13_guard_evidence ON support.fulfillment;
CREATE TRIGGER m13_guard_evidence BEFORE UPDATE OR DELETE ON support.fulfillment
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

CREATE TABLE IF NOT EXISTS support.cost_snapshot (
  tenant_id uuid NOT NULL,
  case_id uuid NOT NULL,
  revision char(64) NOT NULL,
  finance_version integer NOT NULL,
  currency char(3) NOT NULL,
  snapshot jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, case_id, revision),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, case_id) REFERENCES support.case_file(tenant_id, id),
  CHECK (finance_version > 0)
);
COMMENT ON TABLE support.cost_snapshot IS 'UC-14 一次成本讀取的完整來源快照；snapshot 內的金額一律以字串保存精確十進位，絕不使用 float。revision 是該快照的 canonical hash，與應用層回應一致。';
COMMENT ON COLUMN support.cost_snapshot.snapshot IS '經 storage_codec.encode_finance_costs 編碼的 FinanceCosts；schema_version 不支援時讀回必須拒絕。';

DROP TRIGGER IF EXISTS m13_guard_evidence ON support.cost_snapshot;
CREATE TRIGGER m13_guard_evidence BEFORE UPDATE OR DELETE ON support.cost_snapshot
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

CREATE TABLE IF NOT EXISTS support.cost_source_head (
  tenant_id uuid NOT NULL,
  kind text NOT NULL,
  source text NOT NULL,
  finance_version integer NOT NULL,
  source_version integer NOT NULL,
  digest char(64) NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, kind, source),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  CHECK (kind IN ('snapshot', 'performer_rate', 'rate', 'activity', 'expense')),
  CHECK (finance_version > 0 AND source_version > 0)
);
COMMENT ON TABLE support.cost_source_head IS 'UC-14 跨案件共用成本來源（費率／活動分攤池）的最新已核對版本與內容 digest；偵測版本倒退或同版本內容衝突。';

CREATE TABLE IF NOT EXISTS support.cost_membership (
  tenant_id uuid NOT NULL,
  fulfillment_id uuid NOT NULL,
  finance_version integer NOT NULL,
  activity_ids jsonb NOT NULL,
  complete boolean NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, fulfillment_id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  CHECK (finance_version > 0)
);
COMMENT ON TABLE support.cost_membership IS '每筆履行紀錄已知參與的分攤活動集合；不同受益案件各自讀取時用於互相核對完整性，不得遺漏或互相矛盾。';

CREATE TABLE IF NOT EXISTS support.cost_finance_watermark (
  tenant_id uuid PRIMARY KEY,
  finance_version integer NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  CHECK (finance_version > 0)
);
COMMENT ON TABLE support.cost_finance_watermark IS '租戶已核對過的最新 finance.version 下限；任何更舊版本的來源一律拒絕。';

CREATE TABLE IF NOT EXISTS support.job (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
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
  CHECK (status IN ('pending', 'leased', 'completed', 'retry', 'dead_letter')),
  CHECK (attempt_count >= 0 AND max_attempts > 0)
);
COMMENT ON TABLE support.job IS 'M13 自有的小型操作性工作佇列（例如 request_suppression）；version 由 core.touch_version 管理，Job 網域物件本身不帶版本欄位。';

DROP TRIGGER IF EXISTS m13_touch_version ON support.job;
CREATE TRIGGER m13_touch_version BEFORE UPDATE ON support.job
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

CREATE TABLE IF NOT EXISTS support.audit_link (
  tenant_id uuid NOT NULL,
  position bigint NOT NULL,
  id uuid NOT NULL,
  event_hash char(64) NOT NULL,
  PRIMARY KEY (tenant_id, position),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id)
);
COMMENT ON TABLE support.audit_link IS 'M13 本地 core.audit_event 雜湊鏈輔助表；core.audit_event 本身對 longhao_m13 僅有 INSERT 權限，鏈結串接只能在本模組自己的表上查詢前一筆 hash。';

DROP TRIGGER IF EXISTS m13_guard_evidence ON support.audit_link;
CREATE TRIGGER m13_guard_evidence BEFORE UPDATE OR DELETE ON support.audit_link
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

DO $m13_dev19_rls$
DECLARE
  table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY[
    'annual_review_case_index', 'fulfillment', 'cost_snapshot', 'cost_source_head',
    'cost_membership', 'cost_finance_watermark', 'job', 'audit_link'
  ]
  LOOP
    EXECUTE format('ALTER TABLE support.%I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE support.%I FORCE ROW LEVEL SECURITY', table_name);
    IF NOT EXISTS (
      SELECT 1 FROM pg_policies WHERE schemaname = 'support' AND tablename = table_name AND policyname = 'tenant_isolation'
    ) THEN
      EXECUTE format(
        'CREATE POLICY tenant_isolation ON support.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())',
        table_name
      );
    END IF;
  END LOOP;
END
$m13_dev19_rls$;

-- =============================================================================
-- 3. UX5-SERVICE additions for UC-14 case continuity: what the customer
--    received stays on the case, one problem keeps one case, corrected time
--    keeps its first value, and member activities keep attendance, absence
--    and contact willingness apart.
-- =============================================================================

CREATE TABLE IF NOT EXISTS support.service_activity (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  status text NOT NULL DEFAULT 'planned',
  title text NOT NULL,
  scheduled_at timestamptz NOT NULL,
  publication_id uuid NOT NULL,
  report_version_id uuid NOT NULL,
  created_by uuid NOT NULL,
  budget_amount numeric(20, 6) NOT NULL,
  budget_currency char(3) NOT NULL,
  participants jsonb NOT NULL,
  cancel_reason text,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, publication_id) REFERENCES publication.publication(tenant_id, id),
  FOREIGN KEY (tenant_id, created_by) REFERENCES core.actor(tenant_id, id),
  CHECK (version > 0),
  CHECK (status IN ('planned', 'cancelled')),
  CHECK (length(title) BETWEEN 1 AND 200),
  CHECK (budget_amount >= 0),
  CHECK ((status = 'cancelled') = (cancel_reason IS NOT NULL))
);
COMMENT ON TABLE support.service_activity IS 'UC-14-E 會員活動。participants 逐人保留每次出席與聯絡意願登錄（schema_version 由 storage_codec 驗證），未登錄視為未知，不得推定出席。';
DROP TRIGGER IF EXISTS m13_touch_version ON support.service_activity;
CREATE TRIGGER m13_touch_version BEFORE UPDATE ON support.service_activity
FOR EACH ROW EXECUTE FUNCTION core.touch_version();
ALTER TABLE support.service_activity ENABLE ROW LEVEL SECURITY;
ALTER TABLE support.service_activity FORCE ROW LEVEL SECURITY;

ALTER TABLE support.case_file
  ADD COLUMN IF NOT EXISTS replacement_publication_id uuid,
  ADD COLUMN IF NOT EXISTS delivery_id uuid,
  ADD COLUMN IF NOT EXISTS delivery_state text,
  ADD COLUMN IF NOT EXISTS delivery_affected_at timestamptz,
  ADD COLUMN IF NOT EXISTS delivery_recovered_at timestamptz,
  ADD COLUMN IF NOT EXISTS joined_to_case_id uuid,
  ADD COLUMN IF NOT EXISTS activity_id uuid,
  ADD COLUMN IF NOT EXISTS research_request jsonb;
COMMENT ON COLUMN support.case_file.replacement_publication_id IS '更正後的替代版本；publication_id 保留客戶當時收到的版本，不得覆寫。';
COMMENT ON COLUMN support.case_file.delivery_affected_at IS '客戶反映交付問題的時間；恢復後不得改寫。';
COMMENT ON COLUMN support.case_file.joined_to_case_id IS '客服確認為同一問題後指向原案；本案原話與首次收件時間保留。';
COMMENT ON COLUMN support.case_file.research_request IS '本案提出的新個別建議研究需求與答覆版本；schema_version 由 storage_codec 驗證。';

ALTER TABLE support.sla_event
  ADD COLUMN IF NOT EXISTS next_step text,
  ADD COLUMN IF NOT EXISTS next_step_due_at timestamptz,
  ADD COLUMN IF NOT EXISTS restricted boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN support.sla_event.restricted IS '受限事項轉交；讀取時只顯示中性狀態，不回傳原因或說明。';

ALTER TABLE support.response_draft
  ADD COLUMN IF NOT EXISTS publication_id uuid;
COMMENT ON COLUMN support.response_draft.publication_id IS '專業說明所依據的正式研究版本；核准與送出都必須引用同一版本。';

-- Administrative work is costed to the case without a contract service.
ALTER TABLE support.fulfillment
  ALTER COLUMN contract_id DROP NOT NULL,
  ALTER COLUMN contract_service_id DROP NOT NULL,
  ALTER COLUMN entitlement_id DROP NOT NULL,
  ADD COLUMN IF NOT EXISTS work_source_id text,
  ADD COLUMN IF NOT EXISTS source_minutes integer,
  ADD COLUMN IF NOT EXISTS correction_reason text,
  ADD COLUMN IF NOT EXISTS corrects_id uuid;
COMMENT ON COLUMN support.fulfillment.source_minutes IS '通話或會議紀錄量得的原始分鐘數；校正後仍保留。';
COMMENT ON COLUMN support.fulfillment.corrects_id IS '被本筆取代的原工時紀錄；原紀錄不可變且不重複計入成本。';

DO $m13_continuity_ck$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_joined_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_joined_fk
      FOREIGN KEY (tenant_id, joined_to_case_id) REFERENCES support.case_file(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_joined_ck') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_joined_ck
      CHECK (joined_to_case_id IS NULL OR (joined_to_case_id <> id AND status = 'closed')) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_activity_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_activity_fk
      FOREIGN KEY (tenant_id, activity_id) REFERENCES support.service_activity(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_replacement_fk') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_replacement_fk
      FOREIGN KEY (tenant_id, replacement_publication_id) REFERENCES publication.publication(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_case_file_delivery_ck') THEN
    ALTER TABLE support.case_file ADD CONSTRAINT m13_case_file_delivery_ck
      CHECK ((delivery_id IS NULL) = (delivery_affected_at IS NULL)
        AND (delivery_recovered_at IS NULL OR delivery_recovered_at >= delivery_affected_at)) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_response_draft_publication_fk') THEN
    ALTER TABLE support.response_draft ADD CONSTRAINT m13_response_draft_publication_fk
      FOREIGN KEY (tenant_id, publication_id) REFERENCES publication.publication(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_fulfillment_corrects_fk') THEN
    ALTER TABLE support.fulfillment ADD CONSTRAINT m13_fulfillment_corrects_fk
      FOREIGN KEY (tenant_id, corrects_id) REFERENCES support.fulfillment(tenant_id, id) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_fulfillment_service_pair_ck') THEN
    ALTER TABLE support.fulfillment ADD CONSTRAINT m13_fulfillment_service_pair_ck
      CHECK ((contract_service_id IS NULL) = (entitlement_id IS NULL)
        AND (contract_service_id IS NULL OR contract_id IS NOT NULL)) NOT VALID;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'm13_fulfillment_correction_ck') THEN
    ALTER TABLE support.fulfillment ADD CONSTRAINT m13_fulfillment_correction_ck
      CHECK (corrects_id IS NULL OR (correction_reason IS NOT NULL AND source_minutes IS NOT NULL)) NOT VALID;
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_policies WHERE schemaname = 'support' AND tablename = 'service_activity' AND policyname = 'tenant_isolation'
  ) THEN
    CREATE POLICY tenant_isolation ON support.service_activity
      USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
  END IF;
END
$m13_continuity_ck$;

-- One entry can be corrected once, and one measured call or meeting is counted once.
CREATE UNIQUE INDEX IF NOT EXISTS m13_fulfillment_corrects_uq
  ON support.fulfillment (tenant_id, corrects_id) WHERE corrects_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS m13_fulfillment_work_source_uq
  ON support.fulfillment (tenant_id, work_source_id) WHERE work_source_id IS NOT NULL AND corrects_id IS NULL;

-- =============================================================================
-- 4. Grants. longhao_m13 already has USAGE + SELECT/INSERT/UPDATE on every
--    support.* table that existed in schema `support` when 0004_database_roles.sql
--    ran (case_file/interaction/sla_event/response_draft/response_approval/
--    response_dispatch/response_attempt/response_receipt; its ALL TABLES IN
--    SCHEMA grant is a snapshot, not forward-looking), and already has
--    SELECT+INSERT+UPDATE on core.outbox/core.inbox/core.idempotency_record
--    and INSERT-only on core.audit_event via longhao_tenant_access. Only the
--    tables this proposal (and the carried-over M13/001 proposal) create
--    need an explicit grant.
-- =============================================================================

GRANT SELECT, INSERT ON support.case_resolution, support.webhook_nonce TO longhao_m13;
GRANT SELECT, INSERT ON
  support.annual_review_case_index, support.fulfillment, support.cost_snapshot, support.audit_link
TO longhao_m13;
GRANT SELECT, INSERT, UPDATE ON
  support.cost_source_head, support.cost_membership, support.cost_finance_watermark, support.job, support.service_activity
TO longhao_m13;
