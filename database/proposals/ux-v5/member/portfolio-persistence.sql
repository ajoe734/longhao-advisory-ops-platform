-- UX5-MEMBER-DEV-9 / DEV-13：會員專屬投組持久化提案；尚未套用，不是正式 migration。
-- 套用順序：database/migrations/ 全部 → ux-v4/member_portfolio/001_member_portfolio.sql → 本檔。
-- 補齊 001 四張表的排序、版本觸發器、索引與模組權限，並新增 DEV-13 的 G2 唯一參照聲明、
-- G6 資料更新請求、G8 來源矛盾狀態、G16 商業分析用途、G18 實績差異回報與 G21 外部參照申請表。
-- 稽核、outbox 與冪等收據沿用 core 既有表。
-- 新增的 NOT NULL 欄位沒有預設值：表內若已有列會直接失敗，須先由資料 steward 核定回填來源。
BEGIN;

-- 1. 歷史順序 ------------------------------------------------------------------
-- 每個成功命令只追加一列歷史。記下該命令產生的工作區版本，重啟後才能依原順序讀回，
-- 也能發現缺漏的列。時間欄位可能相同，不能當成順序。
ALTER TABLE contract.member_portfolio_authorization
  ADD COLUMN workspace_version integer NOT NULL CHECK (workspace_version > 0),
  ADD UNIQUE (tenant_id, contract_id, workspace_version);
ALTER TABLE contract.member_portfolio_source_revision
  ADD COLUMN workspace_version integer NOT NULL CHECK (workspace_version > 0),
  ADD UNIQUE (tenant_id, contract_id, workspace_version);
ALTER TABLE contract.member_portfolio_adoption_report
  ADD COLUMN workspace_version integer NOT NULL CHECK (workspace_version > 0),
  ADD UNIQUE (tenant_id, contract_id, workspace_version);
COMMENT ON COLUMN contract.member_portfolio_authorization.workspace_version IS '寫入本列的命令所產生的工作區版本。';
COMMENT ON COLUMN contract.member_portfolio_source_revision.workspace_version IS '寫入本列的命令所產生的工作區版本。';
COMMENT ON COLUMN contract.member_portfolio_adoption_report.workspace_version IS '寫入本列的命令所產生的工作區版本。';

-- G16: 允許會員獨立授權 internal_business_analysis（仍須同時含 member_portfolio_analysis）。
ALTER TABLE contract.member_portfolio_authorization
  DROP CONSTRAINT IF EXISTS member_portfolio_authorization_scopes_check;
ALTER TABLE contract.member_portfolio_authorization
  ADD CONSTRAINT member_portfolio_authorization_scopes_check
  CHECK (scopes <@ ARRAY['member_portfolio_analysis', 'member_execution_reporting', 'internal_business_analysis']);

-- G8: 來源矛盾狀態（可空 jsonb；保留原證據並於取得較新對帳快照後標記 resolved_at）。
ALTER TABLE contract.member_portfolio_workspace
  ADD COLUMN source_conflict jsonb CHECK (source_conflict IS NULL OR jsonb_typeof(source_conflict) = 'object');

-- 2. 工作區版本 ----------------------------------------------------------------
-- 001 掛的 core.touch_version() 會讀 NEW.id，但工作區主鍵是 (tenant_id, contract_id)，
-- 沒有 id 欄位，任何 UPDATE 都會失敗。改用同語義的專屬觸發器。
CREATE FUNCTION contract.touch_member_portfolio_workspace() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.tenant_id, NEW.contract_id, NEW.customer_id, NEW.created_at)
       IS DISTINCT FROM (OLD.tenant_id, OLD.contract_id, OLD.customer_id, OLD.created_at)
     OR (OLD.member_portfolio_ref IS NOT NULL AND NEW.member_portfolio_ref IS DISTINCT FROM OLD.member_portfolio_ref) THEN
    RAISE EXCEPTION 'immutable identity' USING ERRCODE='23514';
  END IF;
  NEW.version := OLD.version + 1;
  NEW.updated_at := clock_timestamp();
  RETURN NEW;
END $$;
DROP TRIGGER guard_row ON contract.member_portfolio_workspace;
CREATE TRIGGER guard_row BEFORE UPDATE ON contract.member_portfolio_workspace
  FOR EACH ROW EXECUTE FUNCTION contract.touch_member_portfolio_workspace();
CREATE TRIGGER guard_delete BEFORE DELETE ON contract.member_portfolio_workspace
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

-- 3. DEV-13 新增持久化表（G2 / G6 / G18 / G21）--------------------------------
-- G2: 每個租戶內，同一個專屬外部 agent_ref 只能歸屬單一會員（資料庫層並行唯一保證）。
CREATE TABLE contract.member_portfolio_agent_claim (
  tenant_id uuid NOT NULL,
  agent_ref text NOT NULL CHECK (char_length(agent_ref) BETWEEN 1 AND 160),
  customer_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  claimed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, agent_ref),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.member_portfolio_workspace (tenant_id, contract_id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id)
);

-- G21: 外部參照建立申請與查詢歷程（僅追加）。
CREATE TABLE contract.member_portfolio_reference_request (
  tenant_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  workspace_version integer NOT NULL CHECK (workspace_version > 0),
  request_id uuid NOT NULL,
  status text NOT NULL CHECK (status IN ('pending_unknown', 'confirmed', 'not_found', 'mismatch')),
  payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, contract_id, workspace_version),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.member_portfolio_workspace (tenant_id, contract_id)
);

-- G6: 請求會員更新／釐清資料的紀錄（僅追加）。
CREATE TABLE contract.member_portfolio_data_request (
  tenant_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  workspace_version integer NOT NULL CHECK (workspace_version > 0),
  request_id uuid NOT NULL,
  payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
  requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, contract_id, workspace_version),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.member_portfolio_workspace (tenant_id, contract_id)
);

-- G18: 執行／成本資料差異回報（僅追加，不改寫原來源或損益）。
CREATE TABLE contract.member_portfolio_discrepancy (
  tenant_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  workspace_version integer NOT NULL CHECK (workspace_version > 0),
  discrepancy_id uuid NOT NULL,
  payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
  reported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, contract_id, workspace_version),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.member_portfolio_workspace (tenant_id, contract_id)
);

-- G10: 會員明示刪除資料權利請求（僅追加，區隔拒絕／撤回／明示刪除）。
CREATE TABLE contract.member_portfolio_privacy_request (
  tenant_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  workspace_version integer NOT NULL CHECK (workspace_version > 0),
  request_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('delete', 'stop_use')),
  payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
  requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, contract_id, workspace_version),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.member_portfolio_workspace (tenant_id, contract_id)
);

-- G9: 契約側剩餘可履行服務評估待辦（消費者持久化，僅追加，依 review_id 去重）。
CREATE TABLE contract.member_portfolio_remaining_review (
  tenant_id uuid NOT NULL,
  review_id text NOT NULL CHECK (char_length(review_id) BETWEEN 1 AND 200),
  contract_id uuid NOT NULL,
  authorization_version integer NOT NULL CHECK (authorization_version >= 0),
  payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, review_id)
);

CREATE TABLE contract.member_portfolio_review_resolution (
  tenant_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  workspace_version integer NOT NULL CHECK (workspace_version > 0),
  review_id text NOT NULL,
  payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
  PRIMARY KEY (tenant_id, contract_id, workspace_version),
  UNIQUE (tenant_id, review_id),
  FOREIGN KEY (tenant_id, review_id) REFERENCES contract.member_portfolio_remaining_review (tenant_id, review_id)
);
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.member_portfolio_review_resolution
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

DO $member_dev13_rls$
DECLARE
  relation text;
BEGIN
  FOREACH relation IN ARRAY ARRAY[
    'member_portfolio_agent_claim',
    'member_portfolio_reference_request',
    'member_portfolio_data_request',
    'member_portfolio_discrepancy',
    'member_portfolio_privacy_request',
    'member_portfolio_review_resolution',
    'member_portfolio_remaining_review'
  ]
  LOOP
    EXECUTE format('ALTER TABLE contract.%I ENABLE ROW LEVEL SECURITY', relation);
    EXECUTE format('ALTER TABLE contract.%I FORCE ROW LEVEL SECURITY', relation);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON contract.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())',
      relation
    );
  END LOOP;
END
$member_dev13_rls$;

CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.member_portfolio_agent_claim
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.member_portfolio_reference_request
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.member_portfolio_data_request
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.member_portfolio_discrepancy
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.member_portfolio_privacy_request
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.member_portfolio_remaining_review
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

-- 4. 外鍵索引 ------------------------------------------------------------------
CREATE INDEX ix_member_portfolio_workspace_customer
  ON contract.member_portfolio_workspace (tenant_id, customer_id);
CREATE INDEX ix_member_portfolio_workspace_advisor
  ON contract.member_portfolio_workspace (tenant_id, advisor_id);
CREATE INDEX ix_member_portfolio_authorization_member
  ON contract.member_portfolio_authorization (tenant_id, member_actor_id);
CREATE INDEX ix_member_portfolio_source_advisor
  ON contract.member_portfolio_source_revision (tenant_id, advisor_id);
CREATE INDEX ix_member_portfolio_adoption_authorization
  ON contract.member_portfolio_adoption_report (tenant_id, contract_id, authorization_id);
CREATE INDEX ix_member_portfolio_adoption_member
  ON contract.member_portfolio_adoption_report (tenant_id, member_actor_id);
CREATE INDEX ix_member_portfolio_agent_claim_customer
  ON contract.member_portfolio_agent_claim (tenant_id, customer_id);
CREATE INDEX ix_member_portfolio_reference_request_req
  ON contract.member_portfolio_reference_request (tenant_id, request_id);
CREATE INDEX ix_member_portfolio_privacy_request_req
  ON contract.member_portfolio_privacy_request (tenant_id, request_id);
CREATE INDEX ix_member_portfolio_remaining_review_contract
  ON contract.member_portfolio_remaining_review (tenant_id, contract_id);

-- 5. 模組權限 ------------------------------------------------------------------
-- 0004 的 GRANT ... ON ALL TABLES 不涵蓋之後才建立的表。歷史表只能追加；
-- 工作區的版本與時間只由資料庫產生。不授予 DELETE、TRUNCATE，也不開放給其他模組。
GRANT SELECT ON contract.member_portfolio_workspace, contract.member_portfolio_authorization,
  contract.member_portfolio_source_revision, contract.member_portfolio_adoption_report,
  contract.member_portfolio_agent_claim, contract.member_portfolio_reference_request,
  contract.member_portfolio_data_request, contract.member_portfolio_discrepancy,
  contract.member_portfolio_privacy_request, contract.member_portfolio_review_resolution, contract.member_portfolio_remaining_review TO longhao_m02;
GRANT INSERT (tenant_id, contract_id, customer_id, member_portfolio_ref, advisor_id,
    current_analysis_grant_id, profile_version, source_snapshot, source_conflict),
  UPDATE (member_portfolio_ref, advisor_id, current_analysis_grant_id, profile_version, source_snapshot, source_conflict)
  ON contract.member_portfolio_workspace TO longhao_m02;
GRANT INSERT ON contract.member_portfolio_authorization, contract.member_portfolio_source_revision,
  contract.member_portfolio_adoption_report, contract.member_portfolio_agent_claim,
  contract.member_portfolio_reference_request, contract.member_portfolio_data_request,
  contract.member_portfolio_discrepancy, contract.member_portfolio_privacy_request,
  contract.member_portfolio_review_resolution, contract.member_portfolio_remaining_review TO longhao_m02;

COMMIT;
