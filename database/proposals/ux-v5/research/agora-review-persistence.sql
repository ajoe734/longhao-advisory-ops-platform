-- UX5-RESEARCH-DEV-12／M06 研究覆核持久化提案；尚未套用，不是正式 migration。
-- 套用順序：database/migrations/ 全部 → database/proposals/M06/001_agora_review.sql → 本檔。
-- 只補 agora_review/repository.py 的 StoreState 仍無處可存的內容。
-- 新增欄位允許 NULL：提案前的列沒有這些值，repository 讀到時會拒絕，不代填。
BEGIN;
SET LOCAL TIME ZONE 'UTC';

-- 1. 既有表缺少的欄位 ------------------------------------------------------------
-- core.touch_version() 會把 updated_at 改成資料庫時鐘；API 回應用的是服務時鐘，
-- 重啟後要讀回同一個值，所以另存 service_updated_at。
ALTER TABLE review.case_file
  ADD COLUMN artifact_ref jsonb CHECK (jsonb_typeof(artifact_ref) = 'object'),
  ADD COLUMN content_sha256 char(64) CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
  ADD COLUMN current_report_version_id uuid,
  ADD COLUMN service_updated_at timestamptz;
COMMENT ON COLUMN review.case_file.artifact_ref IS '覆核對象的外部引用（system／external_id／kind）。';
COMMENT ON COLUMN review.case_file.content_sha256 IS '覆核對象的內容摘要；退修請求必須綁定同一值。';
COMMENT ON COLUMN review.case_file.current_report_version_id IS 'M07 報告版本；由 M07 建立，不建跨模組外鍵。';
COMMENT ON COLUMN review.case_file.service_updated_at IS '服務時鐘的更新時間；updated_at 仍為資料庫時鐘。';

ALTER TABLE review.conversation
  ADD COLUMN kind text,
  ADD COLUMN status text CHECK (status IN ('opening', 'active', 'closed', 'failed')),
  ADD COLUMN allowed_evidence_refs jsonb CHECK (jsonb_typeof(allowed_evidence_refs) = 'array'),
  ADD COLUMN purpose text CHECK (purpose IN ('review', 'revision', 'counter_analysis', 'evidence_request')),
  ADD COLUMN service_updated_at timestamptz;
COMMENT ON COLUMN review.conversation.kind IS '外部對話引用的 kind。';
COMMENT ON COLUMN review.conversation.status IS '狀態：opening / active / closed / failed';
COMMENT ON COLUMN review.conversation.allowed_evidence_refs IS '本對話獲准引用的證據清單。';
COMMENT ON COLUMN review.conversation.purpose IS '開啟對話的用途。';
COMMENT ON COLUMN review.conversation.service_updated_at IS '服務時鐘的更新時間；updated_at 仍為資料庫時鐘。';

-- 服務保存的是退修說明全文，沒有物件資產，也沒有「被修改版本」編號。兩個舊欄位改為可空，
-- 不以假的資產或編號補值。
ALTER TABLE review.revision_request
  ALTER COLUMN base_revision_no DROP NOT NULL,
  ALTER COLUMN instruction_asset_id DROP NOT NULL,
  ADD COLUMN instructions text CHECK (length(instructions) BETWEEN 1 AND 12000),
  ADD COLUMN result_artifact_ref jsonb CHECK (jsonb_typeof(result_artifact_ref) = 'object'),
  ADD COLUMN result_content_sha256 char(64) CHECK (result_content_sha256 ~ '^[a-f0-9]{64}$'),
  ADD COLUMN revision_no integer CHECK (revision_no >= 0),
  ADD COLUMN attempt_count integer CHECK (attempt_count >= 0),
  ADD COLUMN last_error_code text,
  ADD COLUMN completed_at timestamptz,
  ADD COLUMN lease_owner text,
  ADD COLUMN lease_until timestamptz,
  ADD COLUMN next_attempt_at timestamptz,
  ADD COLUMN service_updated_at timestamptz,
  ADD CONSTRAINT m06_revision_request_instruction_ck
    CHECK (instructions IS NOT NULL OR instruction_asset_id IS NOT NULL);
COMMENT ON COLUMN review.revision_request.instructions IS '退修說明全文；送出後不可改。';
COMMENT ON COLUMN review.revision_request.result_artifact_ref IS '最新結果的外部引用；完整結果見 review.revision_result。';
COMMENT ON COLUMN review.revision_request.result_content_sha256 IS '最新結果的內容摘要。';
COMMENT ON COLUMN review.revision_request.revision_no IS '最新結果的修訂編號；尚無結果為 0。';
COMMENT ON COLUMN review.revision_request.attempt_count IS '已收到的回呼次數。';
COMMENT ON COLUMN review.revision_request.last_error_code IS '最近一次失敗代碼。';
COMMENT ON COLUMN review.revision_request.completed_at IS '外部回報的完成時間。';
COMMENT ON COLUMN review.revision_request.lease_owner IS '處理中的 worker。';
COMMENT ON COLUMN review.revision_request.lease_until IS '租約到期時間。';
COMMENT ON COLUMN review.revision_request.next_attempt_at IS '下次可重試時間。';
COMMENT ON COLUMN review.revision_request.service_updated_at IS '服務時鐘的更新時間；updated_at 仍為資料庫時鐘。';

ALTER TABLE review.revision_result
  ADD COLUMN artifact_external_ref jsonb CHECK (jsonb_typeof(artifact_external_ref) = 'object');
COMMENT ON COLUMN review.revision_result.artifact_external_ref IS '結果的完整外部引用；artifact_ref 保留其 external_id。';

-- 2. 更新規則 --------------------------------------------------------------------
-- 沿用既有對話只會更新 last_synced_at，服務不增加版本也不改 ETag。這種更新不得觸發
-- touch_version，否則重啟後的版本會與已回傳的 ETag 不同。
DROP TRIGGER guard_row ON review.conversation;
CREATE TRIGGER guard_row BEFORE UPDATE ON review.conversation FOR EACH ROW
WHEN ((to_jsonb(NEW) - 'last_synced_at') IS DISTINCT FROM (to_jsonb(OLD) - 'last_synced_at'))
EXECUTE FUNCTION core.touch_version();

CREATE TRIGGER immutable_origin BEFORE UPDATE ON review.case_file FOR EACH ROW
EXECUTE FUNCTION core.guard_fixed_record('{status,analyst_id,current_revision_no,priority,due_at,stale,professional_reviewer_id,compliance_review_required,current_report_version_id,service_updated_at}');
CREATE TRIGGER immutable_origin BEFORE UPDATE ON review.conversation FOR EACH ROW
EXECUTE FUNCTION core.guard_fixed_record('{status,last_synced_at,audit_transcript_asset_id,service_updated_at}');
CREATE TRIGGER immutable_origin BEFORE UPDATE ON review.revision_request FOR EACH ROW
EXECUTE FUNCTION core.guard_fixed_record('{status,result_artifact_ref,result_content_sha256,revision_no,attempt_count,last_error_code,completed_at,lease_owner,lease_until,next_attempt_at,service_updated_at}');

-- 3. StoreState 沒有對應表的集合 ---------------------------------------------------
CREATE TABLE review.candidate_projection (
  tenant_id uuid NOT NULL REFERENCES core.tenant (id),
  candidate_id uuid NOT NULL,
  review_case_id uuid NOT NULL,
  content_sha256 char(64) NOT NULL CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
  validation_result text NOT NULL,
  received_at timestamptz NOT NULL,
  superseded_by uuid,
  PRIMARY KEY (tenant_id, candidate_id),
  FOREIGN KEY (tenant_id, review_case_id) REFERENCES review.case_file (tenant_id, id)
);
COMMENT ON TABLE review.candidate_projection IS 'M05 候選事件的 M06 最小投影；候選本體仍以 research.candidate 為準。';
CREATE TRIGGER immutable_origin BEFORE UPDATE ON review.candidate_projection FOR EACH ROW
EXECUTE FUNCTION core.guard_fixed_record('{superseded_by}');

-- 現行服務不要求草稿所屬案件已存在，因此 case_id 不建外鍵。
CREATE TABLE review.draft_run (
  tenant_id uuid NOT NULL REFERENCES core.tenant (id),
  id uuid NOT NULL,
  case_id uuid NOT NULL,
  capability text NOT NULL,
  model_version text NOT NULL,
  prompt_version text NOT NULL,
  ruleset_version text NOT NULL,
  source_refs jsonb NOT NULL CHECK (jsonb_typeof(source_refs) = 'array'),
  input_sha256 char(64) NOT NULL,
  draft_text text NOT NULL,
  status text NOT NULL CHECK (status = 'untrusted_draft'),
  created_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id)
);
COMMENT ON TABLE review.draft_run IS '未受信任的退修說明草稿；不具覆核、簽署或發布效力。';

CREATE TABLE review.draft_review (
  tenant_id uuid NOT NULL REFERENCES core.tenant (id),
  id uuid NOT NULL,
  draft_id uuid NOT NULL,
  reviewer_id uuid NOT NULL,
  action text NOT NULL CHECK (action IN ('adopted', 'modified', 'rejected')),
  reason_code text NOT NULL,
  adopted_text text,
  reviewed_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, draft_id) REFERENCES review.draft_run (tenant_id, id),
  FOREIGN KEY (tenant_id, reviewer_id) REFERENCES core.actor (tenant_id, id)
);
COMMENT ON TABLE review.draft_review IS '人員對草稿的採用、修改或拒絕紀錄。';

-- core.inbox 必填 schema_version／aggregate_type／aggregate_version，M06 現行 InboxReceipt
-- 沒有這些欄位。逐欄保存現有收據，不編造 envelope 內容。
CREATE TABLE review.event_receipt (
  tenant_id uuid NOT NULL REFERENCES core.tenant (id),
  consumer text NOT NULL CHECK (consumer = 'M06'),
  producer text NOT NULL,
  event_id uuid NOT NULL,
  event_type text NOT NULL,
  payload_sha256 char(64) NOT NULL,
  aggregate_id uuid NOT NULL,
  sequence_no bigint NOT NULL CHECK (sequence_no > 0),
  status text NOT NULL CHECK (status IN ('applied', 'retry')),
  result_code text NOT NULL,
  applied_at timestamptz,
  PRIMARY KEY (tenant_id, consumer, producer, event_id)
);
COMMENT ON TABLE review.event_receipt IS 'M06 事件去重收據；待 consumer 保存完整 envelope 後再併入 core.inbox。';
CREATE TRIGGER immutable_origin BEFORE UPDATE ON review.event_receipt FOR EACH ROW
EXECUTE FUNCTION core.guard_fixed_record('{status,result_code,applied_at}');

-- core.idempotency_record 各模組可讀，只放定位資訊；含研究內容的原回應留在 M06。
CREATE TABLE review.command_response (
  tenant_id uuid NOT NULL,
  receipt_id uuid NOT NULL,
  aggregate_version integer CHECK (aggregate_version > 0),
  response jsonb NOT NULL CHECK (jsonb_typeof(response) = 'object'),
  PRIMARY KEY (tenant_id, receipt_id),
  FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record (tenant_id, id)
);
COMMENT ON TABLE review.command_response IS '命令原回應；同鍵重送時原樣回覆。';
COMMENT ON COLUMN review.command_response.aggregate_version IS '原 ETag 的版本；原回應沒有 ETag 時為 NULL。';

CREATE TABLE review.webhook_nonce (
  tenant_id uuid NOT NULL REFERENCES core.tenant (id),
  integration_key_id text NOT NULL,
  nonce text NOT NULL,
  seen_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, integration_key_id, nonce)
);
COMMENT ON TABLE review.webhook_nonce IS '已驗簽回呼的 nonce；保留時間內重送一律拒絕，過期後才可清除。';

-- 4. RLS、只增不改與最小權限 -------------------------------------------------------
DO $m06_tables$
DECLARE name text;
BEGIN
  FOREACH name IN ARRAY ARRAY['candidate_projection', 'draft_run', 'draft_review', 'event_receipt',
                              'command_response', 'webhook_nonce'] LOOP
    EXECUTE format('ALTER TABLE review.%I ENABLE ROW LEVEL SECURITY', name);
    EXECUTE format('ALTER TABLE review.%I FORCE ROW LEVEL SECURITY', name);
    EXECUTE format('CREATE POLICY tenant_isolation ON review.%I USING (tenant_id = core.current_tenant_id()) '
                   'WITH CHECK (tenant_id = core.current_tenant_id())', name);
  END LOOP;
  FOREACH name IN ARRAY ARRAY['draft_run', 'draft_review', 'command_response'] LOOP
    EXECUTE format('CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON review.%I '
                   'FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', name);
  END LOOP;
END $m06_tables$;
GRANT SELECT, INSERT ON review.draft_run, review.draft_review, review.command_response TO longhao_m06;
GRANT SELECT, INSERT, UPDATE ON review.candidate_projection, review.event_receipt TO longhao_m06;
-- 唯一的 DELETE：nonce 是短期防重送資料，不是業務證據。
GRANT SELECT, INSERT, DELETE ON review.webhook_nonce TO longhao_m06;
COMMIT;
