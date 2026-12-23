-- UX5-RESEARCH-DEV-11：M07 報告簽署狀態持久化提案；尚未套用，不是正式 migration。
-- 套用順序：database/migrations/ 全部 → database/proposals/M07/001_report_signature.sql → 本檔。
-- 只補 report_signature/repository.py 的 StoreState 仍無處可存的欄位；既有凍結、簽章與
-- outbox trigger（frozen_report_guard／signature_gate／signature_requires_outbox）一律不改。
-- 新增的 NOT NULL 欄位沒有預設值：表內若已有列會直接失敗，須先由資料 steward 核定回填來源，
-- 不以假的作者或來源補值。
BEGIN;

-- 1. 既有表缺少的欄位 ------------------------------------------------------------
-- core.touch_version() 會把 updated_at 改成資料庫時鐘；服務寫入 API 回應與簽署回條的是自己的
-- 時鐘，重啟後要讀回同一個值，所以另存 service_updated_at。
ALTER TABLE report.report
  ADD COLUMN created_by uuid NOT NULL,
  ADD COLUMN service_updated_at timestamptz NOT NULL,
  ADD FOREIGN KEY (tenant_id, created_by) REFERENCES core.actor (tenant_id, id);
COMMENT ON COLUMN report.report.created_by IS '建立報告的分析師，指向 core.actor。';
COMMENT ON COLUMN report.report.service_updated_at IS '服務時鐘的更新時間；updated_at 仍為資料庫時鐘。';

ALTER TABLE report.report_version
  ADD COLUMN created_by uuid NOT NULL,
  ADD COLUMN source_artifact_ref jsonb NOT NULL CHECK (jsonb_typeof(source_artifact_ref) = 'object'),
  ADD COLUMN research_intake_only boolean NOT NULL,
  ADD COLUMN service_updated_at timestamptz NOT NULL,
  ADD FOREIGN KEY (tenant_id, created_by) REFERENCES core.actor (tenant_id, id);
COMMENT ON COLUMN report.report_version.created_by IS '版本作者；覆核者不得為同一人（maker-checker）。';
COMMENT ON COLUMN report.report_version.source_artifact_ref IS '外部來源原件引用（system／external_id／kind／version／checksum）。';
COMMENT ON COLUMN report.report_version.research_intake_only IS '只完成研究收件、尚未核實發布範圍，不得凍結。';
COMMENT ON COLUMN report.report_version.service_updated_at IS '服務時鐘的更新時間；updated_at 仍為資料庫時鐘。';

ALTER TABLE report.signature_request
  ADD COLUMN manual_review_flagged_at timestamptz,
  ADD COLUMN service_updated_at timestamptz NOT NULL;
COMMENT ON COLUMN report.signature_request.manual_review_flagged_at IS 'provider 狀態無法解釋、轉人工對帳的時間；設定後 callback 不得自行結案。';
COMMENT ON COLUMN report.signature_request.service_updated_at IS '服務時鐘的更新時間；updated_at 仍為資料庫時鐘。';

-- 凍結前的「未解決否決」依實際記錄先後判斷；reviewed_at 可能同時，不能代表順序。
ALTER TABLE report.review_decision ADD COLUMN record_no bigint GENERATED ALWAYS AS IDENTITY;
COMMENT ON COLUMN report.review_decision.record_no IS '覆核寫入順序。';

-- 2. 補上述新欄位的不可變保護，以及重複簽署的資料庫層防線 --------------------------
CREATE FUNCTION report.guard_fixed_columns() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM unnest(TG_ARGV) AS c(name)
             WHERE to_jsonb(NEW)->c.name IS DISTINCT FROM to_jsonb(OLD)->c.name) THEN
    RAISE EXCEPTION 'immutable origin: %', TG_TABLE_NAME USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION report.guard_fixed_columns() FROM PUBLIC;
CREATE TRIGGER fixed_origin BEFORE UPDATE ON report.report
FOR EACH ROW EXECUTE FUNCTION report.guard_fixed_columns('created_by');
CREATE TRIGGER fixed_origin BEFORE UPDATE ON report.report_version
FOR EACH ROW EXECUTE FUNCTION report.guard_fixed_columns('created_by', 'source_artifact_ref', 'research_intake_only');
-- 原簽署請求在呼叫 provider 前先預約（provider_transaction_id 與 redirect_url 為 NULL），
-- 只允許回填一次供應商回應欄位；一旦寫入供應商參考，只有處理狀態可以前進。
CREATE FUNCTION report.guard_signature_request_origin() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE mutable_columns text[];
BEGIN
  IF (NEW.provider_transaction_id IS NULL) IS DISTINCT FROM (NEW.redirect_url IS NULL) THEN
    RAISE EXCEPTION 'provider reference and redirect_url must be populated together' USING ERRCODE='23514';
  END IF;
  IF OLD.provider_transaction_id IS NULL THEN
    mutable_columns := ARRAY[
      'provider','provider_transaction_id','redirect_url','expires_at',
      'status','last_receipt_id','manual_review_flagged_at','service_updated_at',
      'version','updated_at'
    ];
  ELSE
    mutable_columns := ARRAY[
      'status','last_receipt_id','manual_review_flagged_at','service_updated_at',
      'version','updated_at'
    ];
  END IF;
  IF (to_jsonb(NEW)-mutable_columns) IS DISTINCT FROM (to_jsonb(OLD)-mutable_columns) THEN
    RAISE EXCEPTION 'immutable payload or calculation identity: %', TG_TABLE_NAME USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION report.guard_signature_request_origin() FROM PUBLIC;
CREATE TRIGGER fixed_origin BEFORE UPDATE ON report.signature_request
FOR EACH ROW EXECUTE FUNCTION report.guard_signature_request_origin();

CREATE UNIQUE INDEX one_open_signature_request ON report.signature_request (tenant_id, report_version_id)
  WHERE status IN ('pending', 'submitted');
CREATE UNIQUE INDEX one_revocation_per_signature ON report.revocation (tenant_id, signature_id);

-- 3. StoreState 沒有對應表的集合 ---------------------------------------------------
-- candidate_id 來自 M05／M06 事件，可能先於 M05 資料列抵達，故不建跨模組外鍵。
CREATE TABLE report.superseded_candidate (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  candidate_id uuid NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, candidate_id)
);
COMMENT ON TABLE report.superseded_candidate IS '已被取代或過期的來源候選；凍結、送簽與驗簽都須拒絕。';

CREATE TABLE report.draft_assist_run (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  id uuid NOT NULL,
  capability text NOT NULL,
  model_version text NOT NULL,
  prompt_version text NOT NULL,
  ruleset_version text NOT NULL,
  source_refs jsonb NOT NULL CHECK (jsonb_typeof(source_refs) = 'array'),
  input_sha256 char(64) NOT NULL,
  findings jsonb NOT NULL CHECK (jsonb_typeof(findings) = 'array'),
  status text NOT NULL CHECK (status = 'untrusted_draft'),
  created_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id)
);
COMMENT ON TABLE report.draft_assist_run IS '未受信任的草稿檢查結果；不具覆核或簽署效力。';

-- core.inbox 必填 schema_version／aggregate_type／aggregate_version，M07 現行 InboxReceipt 沒有
-- 這些欄位。逐欄保存現有收據，不編造 envelope 內容；日後收據補齊後再併回 core.inbox。
CREATE TABLE report.consumer_receipt (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  consumer text NOT NULL CHECK (consumer = 'M07'),
  producer text NOT NULL,
  event_id uuid NOT NULL,
  event_type text NOT NULL,
  payload_sha256 char(64) NOT NULL,
  aggregate_id uuid NOT NULL,
  sequence_no bigint NOT NULL CHECK (sequence_no > 0),
  status text NOT NULL CHECK (status IN ('applied', 'retry')),
  result_code text NOT NULL,
  applied_at timestamptz,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, consumer, producer, event_id)
);
COMMENT ON TABLE report.consumer_receipt IS 'M07 事件去重收據；同一 event_id 只套用一次。';
CREATE TRIGGER fixed_origin BEFORE UPDATE ON report.consumer_receipt
FOR EACH ROW EXECUTE FUNCTION core.guard_fixed_record('{status,result_code,applied_at}');

-- core.idempotency_record 各模組共用，只放 aggregate 定位；含研究內容的原回應留在 M07。
CREATE TABLE report.command_response (
  tenant_id uuid NOT NULL,
  receipt_id uuid NOT NULL,
  aggregate_id uuid,
  aggregate_version integer,
  response jsonb NOT NULL,
  error jsonb CHECK (error IS NULL OR jsonb_typeof(error) = 'object'),
  PRIMARY KEY (tenant_id, receipt_id),
  FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record (tenant_id, id)
);
COMMENT ON TABLE report.command_response IS '命令原回應與其 aggregate；同鍵重播回傳此內容。';

-- longhao_m07 對 core.audit_event 只有 INSERT。結果未知時須能查回原請求的關聯 ID，因此只把
-- 「建立簽署請求」這一筆稽核的內容留在本模組，並以外鍵綁定正式稽核列。
CREATE TABLE report.signature_request_origin (
  tenant_id uuid NOT NULL,
  signature_request_id uuid NOT NULL,
  audit_id uuid NOT NULL,
  actor_id uuid NOT NULL,
  purpose text NOT NULL,
  aggregate_version integer NOT NULL CHECK (aggregate_version > 0),
  correlation_id uuid NOT NULL,
  recorded_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, signature_request_id),
  FOREIGN KEY (tenant_id, signature_request_id) REFERENCES report.signature_request (tenant_id, id),
  FOREIGN KEY (tenant_id, audit_id) REFERENCES core.audit_event (tenant_id, id),
  FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor (tenant_id, id)
);
COMMENT ON TABLE report.signature_request_origin IS '原簽署請求的稽核定位與關聯 ID；供結果未知時對帳。';

-- 4. RLS、只增不改與最小權限 -------------------------------------------------------
DO $$
DECLARE name text;
BEGIN
  FOREACH name IN ARRAY ARRAY['superseded_candidate', 'draft_assist_run', 'consumer_receipt',
                              'command_response', 'signature_request_origin'] LOOP
    EXECUTE format('ALTER TABLE report.%I ENABLE ROW LEVEL SECURITY', name);
    EXECUTE format('ALTER TABLE report.%I FORCE ROW LEVEL SECURITY', name);
    EXECUTE format('CREATE POLICY tenant_isolation ON report.%I USING (tenant_id = core.current_tenant_id()) '
                   'WITH CHECK (tenant_id = core.current_tenant_id())', name);
    IF name <> 'consumer_receipt' THEN
      EXECUTE format('CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON report.%I '
                     'FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', name);
    END IF;
  END LOOP;
END $$;
GRANT SELECT, INSERT ON report.superseded_candidate, report.draft_assist_run,
  report.command_response, report.signature_request_origin TO longhao_m07;
GRANT SELECT, INSERT, UPDATE ON report.consumer_receipt TO longhao_m07;

COMMIT;
