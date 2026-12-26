-- UX5-CATALOG-DEV-9：型錄收件與上架審查的持久化提案；尚未套用，不是正式 migration。
-- 套用順序：database/migrations/ 全部 → database/proposals/M05/002_portfolio_catalog.sql → 本檔。
-- 002 的欄位、CHECK 與 trigger 一律保留，這裡只補租戶隔離、授權與 CatalogStore 無處可存的內容。
-- 新增的 NOT NULL 欄位沒有預設值（說明版次除外）：表內若已有列會直接失敗，須先由資料 steward 核定回填來源。
-- 本檔放寬 002 的兩個唯一鍵與兩個狀態／動作 CHECK，理由寫在各段；其餘 002 約束不動。
BEGIN;

-- 1. 來源快照 --------------------------------------------------------------------
-- 來源雜湊由正規化內容計算，包含 source_occurred_at 的原始時區位移；timestamptz 只留絕對時間，
-- 無法重算。因此保存雜湊當時的原文，並由資料庫核對原文、雜湊與 002 各欄一致。
ALTER TABLE catalog.portfolio_snapshot
  ADD COLUMN received_no bigint GENERATED ALWAYS AS IDENTITY,
  ADD COLUMN source_snapshot_text text NOT NULL,
  ADD COLUMN display_rights jsonb CHECK (jsonb_typeof(display_rights) = 'object'),
  -- 同一來源快照的說明版次。1 是收件原文，2 起是產品營運另存的說明。
  ADD COLUMN description_revision integer NOT NULL DEFAULT 1 CHECK (description_revision > 0),
  -- 002 以事件或來源版本唯一。說明另存版本沿用同一來源事件，因此唯一鍵要帶說明版次。
  DROP CONSTRAINT ux_catalog_source_event,
  DROP CONSTRAINT ux_catalog_portfolio_snapshot_version,
  ADD CONSTRAINT ux_catalog_source_event UNIQUE (tenant_id, external_event_id, description_revision),
  ADD CONSTRAINT ux_catalog_portfolio_snapshot_version
    UNIQUE (tenant_id, external_portfolio_id, snapshot_version, description_revision),
  -- snapshot_retained：上架或審查中的模型收到只更新指標的快照，留存但不進審查。
  DROP CONSTRAINT portfolio_snapshot_listing_state_check,
  ADD CONSTRAINT portfolio_snapshot_listing_state_check CHECK (listing_state IN (
    'pending_product', 'pending_research', 'pending_compliance', 'approved', 'changes_requested', 'paused',
    'quarantined', 'snapshot_retained'
  )),
  ADD CONSTRAINT portfolio_snapshot_tenant FOREIGN KEY (tenant_id) REFERENCES core.tenant (id),
  ADD CONSTRAINT portfolio_snapshot_tenant_id UNIQUE (tenant_id, id),
  ADD CONSTRAINT portfolio_snapshot_source_hash CHECK (
    encode(sha256(convert_to(source_snapshot_text, 'UTF8')), 'hex') = source_snapshot_sha256::text
  ),
  ADD CONSTRAINT portfolio_snapshot_source_columns CHECK (
    source_snapshot_text::jsonb - 'source_occurred_at' = jsonb_build_object(
      'external_event_id', external_event_id, 'external_version', snapshot_version,
      'legal_entity', legal_entity_snapshot, 'pool', pool_snapshot, 'agent', agent_snapshot,
      'portfolio', portfolio_snapshot, 'risk_snapshot', risk_snapshot,
      'performance_snapshot', performance_snapshot, 'client_description', client_description
    ) || CASE WHEN display_rights IS NULL THEN '{}'::jsonb
         ELSE jsonb_build_object('display_rights', display_rights) END
    AND (source_snapshot_text::jsonb ->> 'source_occurred_at')::timestamptz = source_occurred_at
    AND portfolio_snapshot ->> 'external_id' = external_portfolio_id
  );
COMMENT ON COLUMN catalog.portfolio_snapshot.received_no IS '收件寫入順序；來源版本新舊仍以 snapshot_version 判斷。';
COMMENT ON COLUMN catalog.portfolio_snapshot.display_rights IS '展示權利證據引用；NULL 表示來源未提供，不代表已授權。';
COMMENT ON COLUMN catalog.portfolio_snapshot.source_snapshot_text IS '計算 source_snapshot_sha256 的正規化原文，保留來源時間的原始時區位移。';

-- 002 的 trigger 未涵蓋 id、tenant_id、created_at 與本案新欄位；只有審查狀態可以前進。
CREATE TRIGGER fixed_source BEFORE UPDATE ON catalog.portfolio_snapshot
FOR EACH ROW EXECUTE FUNCTION core.guard_fixed_record('{listing_state}');
CREATE TRIGGER keep_source BEFORE DELETE ON catalog.portfolio_snapshot
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

-- 2. 審查紀錄 --------------------------------------------------------------------
-- decided_at 可能相同，不能代表審查先後。外鍵帶 tenant_id：外鍵檢查不受 RLS 限制，
-- 002 只以 id 參照時，可對其他租戶的快照新增審查列。
ALTER TABLE catalog.portfolio_listing_review
  ADD COLUMN review_no integer NOT NULL CHECK (review_no > 0),
  -- 該決定除理由外所固定的內容：生效時間、限制範圍、處理方案、恢復範圍或同步回執。
  ADD COLUMN details jsonb CHECK (jsonb_typeof(details) = 'object'),
  -- 002 只允許五種審查動作。恢復與對外同步回執也是同一條只增不改的證據。
  DROP CONSTRAINT portfolio_listing_review_action_check,
  ADD CONSTRAINT portfolio_listing_review_action_check CHECK (action IN (
    'product_verified', 'research_verified', 'compliance_approved', 'request_changes', 'pause',
    'resume', 'external_sync_accepted', 'external_sync_rejected'
  )),
  ADD CONSTRAINT portfolio_listing_review_order UNIQUE (tenant_id, portfolio_snapshot_id, review_no),
  ADD CONSTRAINT portfolio_listing_review_snapshot FOREIGN KEY (tenant_id, portfolio_snapshot_id)
    REFERENCES catalog.portfolio_snapshot (tenant_id, id),
  ADD CONSTRAINT portfolio_listing_review_actor FOREIGN KEY (tenant_id, actor_id)
    REFERENCES core.actor (tenant_id, id);
COMMENT ON COLUMN catalog.portfolio_listing_review.review_no IS '同一來源快照的審查順序，自 1 起算。';

-- 3. 命令原回應 ------------------------------------------------------------------
-- core.idempotency_record 各模組共用，只放快照定位；含來源引用與審查證據的原回應留在型錄。
-- response 用 json 而非 jsonb，重播時欄位順序與數字寫法和原回應相同。
CREATE TABLE catalog.command_response (
  tenant_id uuid NOT NULL,
  receipt_id uuid NOT NULL,
  portfolio_snapshot_id uuid NOT NULL,
  etag text NOT NULL,
  response json NOT NULL,
  PRIMARY KEY (tenant_id, receipt_id),
  FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record (tenant_id, id),
  FOREIGN KEY (tenant_id, portfolio_snapshot_id) REFERENCES catalog.portfolio_snapshot (tenant_id, id),
  CONSTRAINT command_response_identity CHECK (COALESCE(
    json_typeof(response) = 'object'
    AND response ->> 'id' = portfolio_snapshot_id::text
    AND response ->> 'tenant_id' = tenant_id::text
    AND etag = '"' || (response ->> 'version') || '"',
    false
  ))
);
COMMENT ON TABLE catalog.command_response IS '型錄命令的原回應與原 ETag；同鍵重播回傳此內容。';
CREATE TRIGGER keep_response BEFORE UPDATE OR DELETE ON catalog.command_response
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

-- 4. RLS 與最小權限 ---------------------------------------------------------------
DO $$
DECLARE name text;
BEGIN
  FOREACH name IN ARRAY ARRAY['portfolio_snapshot', 'portfolio_listing_review', 'command_response'] LOOP
    EXECUTE format('ALTER TABLE catalog.%I ENABLE ROW LEVEL SECURITY', name);
    EXECUTE format('ALTER TABLE catalog.%I FORCE ROW LEVEL SECURITY', name);
    EXECUTE format('CREATE POLICY tenant_isolation ON catalog.%I USING (tenant_id = core.current_tenant_id()) '
                   'WITH CHECK (tenant_id = core.current_tenant_id())', name);
  END LOOP;
END $$;
GRANT USAGE ON SCHEMA catalog TO longhao_m05;
GRANT SELECT, INSERT ON catalog.portfolio_snapshot, catalog.portfolio_listing_review, catalog.command_response
  TO longhao_m05;
GRANT UPDATE (listing_state, version, updated_at) ON catalog.portfolio_snapshot TO longhao_m05;

COMMIT;
