-- UX5-MEMBER-DEV-9：會員專屬投組持久化提案；尚未套用，不是正式 migration。
-- 套用順序：database/migrations/ 全部 → ux-v4/member_portfolio/001_member_portfolio.sql → 本檔。
-- 只補 001 的四張表缺少的排序、版本觸發器、索引與模組權限。稽核、outbox 與冪等收據沿用 core 既有表。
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

-- 3. 外鍵索引 ------------------------------------------------------------------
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

-- 4. 模組權限 ------------------------------------------------------------------
-- 0004 的 GRANT ... ON ALL TABLES 不涵蓋之後才建立的表。歷史表只能追加；
-- 工作區的版本與時間只由資料庫產生。不授予 DELETE、TRUNCATE，也不開放給其他模組。
GRANT SELECT ON contract.member_portfolio_workspace, contract.member_portfolio_authorization,
  contract.member_portfolio_source_revision, contract.member_portfolio_adoption_report TO longhao_m02;
GRANT INSERT (tenant_id, contract_id, customer_id, member_portfolio_ref, advisor_id,
    current_analysis_grant_id, profile_version, source_snapshot),
  UPDATE (member_portfolio_ref, advisor_id, current_analysis_grant_id, profile_version, source_snapshot)
  ON contract.member_portfolio_workspace TO longhao_m02;
GRANT INSERT ON contract.member_portfolio_authorization, contract.member_portfolio_source_revision,
  contract.member_portfolio_adoption_report TO longhao_m02;

COMMIT;
