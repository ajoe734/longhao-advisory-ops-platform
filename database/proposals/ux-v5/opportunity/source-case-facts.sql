-- UX5-OPPORTUNITY proposal only. The data steward assigns the shared migration number.
-- Baseline: database/proposals/M10/002_source_policy_recovery.sql (PostgreSQL 16).
-- Additive columns for UC-11-A to F. Existing RLS policies on these tables keep applying.
SET TIME ZONE 'UTC';

ALTER TABLE crm.source_rule_version
  ADD COLUMN IF NOT EXISTS data_fields jsonb NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS sample_review jsonb,
  ADD COLUMN IF NOT EXISTS return_reason text,
  DROP CONSTRAINT IF EXISTS source_rule_version_lifecycle_state_check,
  ADD CONSTRAINT source_rule_version_lifecycle_state_check
    CHECK (lifecycle_state IN ('draft','simulated','sample_failed','submitted','approved','returned')),
  ADD CONSTRAINT ck_m10_rule_data_fields CHECK (jsonb_typeof(data_fields) = 'array'),
  ADD CONSTRAINT ck_m10_rule_sample CHECK (sample_review IS NULL OR jsonb_typeof(sample_review) = 'object'),
  -- maker cannot approve or return the same version
  ADD CONSTRAINT ck_m10_rule_independent_checker CHECK (checker_id IS NULL OR maker_id IS NULL OR checker_id <> maker_id);
COMMENT ON COLUMN crm.source_rule_version.settings IS 'maturity_days/minimum_sample/minimum_signals/renewal_window_days/observation_window_days/contact_cooldown_days 的快照；後兩項為 null 表示待公司核定，只可試算。';

ALTER TABLE crm.source_decision
  ADD COLUMN IF NOT EXISTS linked_opportunity_id uuid,
  ADD COLUMN IF NOT EXISTS prior_opportunity_id uuid,
  ADD COLUMN IF NOT EXISTS checks jsonb NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS facts jsonb,
  ADD COLUMN IF NOT EXISTS history jsonb NOT NULL DEFAULT '[]'::jsonb,
  ADD CONSTRAINT fk_m10_decision_linked_opportunity
    FOREIGN KEY (tenant_id, linked_opportunity_id) REFERENCES crm.opportunity(tenant_id, id),
  ADD CONSTRAINT fk_m10_decision_prior_opportunity
    FOREIGN KEY (tenant_id, prior_opportunity_id) REFERENCES crm.opportunity(tenant_id, id),
  -- A new cycle continues from a finished case. It never continues from itself.
  ADD CONSTRAINT ck_m10_decision_prior CHECK (prior_opportunity_id IS NULL OR opportunity_id IS NULL OR prior_opportunity_id <> opportunity_id),
  -- An event either opened a case or joined one, never both.
  ADD CONSTRAINT ck_m10_decision_one_case CHECK (opportunity_id IS NULL OR linked_opportunity_id IS NULL),
  ADD CONSTRAINT ck_m10_decision_json CHECK (jsonb_typeof(checks) = 'array' AND jsonb_typeof(history) = 'array');
COMMENT ON TABLE crm.source_decision IS '每個來源事件的目前結果。等待資料、契約、付款或容量者以原事件重評，前次結果依序保留在 history；其餘結果不改寫。';

COMMENT ON COLUMN crm.source_decision.linked_opportunity_id IS '事件接回的既有機會，可為未結或已結束。接回已結束的機會不改變其狀態與版本。';
COMMENT ON COLUMN crm.source_decision.prior_opportunity_id IS '同客戶、同目標服務最近一次已結束的機會。結束原因讀 crm.opportunity.loss_reason_code，結束時間讀 source_assignment 的 withdrawn_at 或 failed_at，成交讀 converted_at。';

ALTER TABLE crm.source_assignment
  ADD COLUMN IF NOT EXISTS next_step_due_at timestamptz,
  ADD COLUMN IF NOT EXISTS need_summary text,
  ADD COLUMN IF NOT EXISTS need_confirmed_at timestamptz,
  ADD COLUMN IF NOT EXISTS assessment_requested_at timestamptz,
  ADD COLUMN IF NOT EXISTS withdrawn_at timestamptz,
  ADD COLUMN IF NOT EXISTS date_corrections jsonb NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS reclassification text,
  ADD COLUMN IF NOT EXISTS reclassification_reason text,
  ADD COLUMN IF NOT EXISTS reclassified_by uuid,
  ADD COLUMN IF NOT EXISTS reclassified_at timestamptz,
  ADD COLUMN IF NOT EXISTS service_case_id uuid,
  DROP CONSTRAINT IF EXISTS source_assignment_contact_outcome_check,
  ADD CONSTRAINT source_assignment_contact_outcome_check CHECK (contact_outcome IN (
    'assigned','contacted','unreachable','interested','deferred','applying','waitlisted',
    'declined','unsuitable','application_failed','no_new_service_need','withdrawn','misclassified')),
  ADD CONSTRAINT fk_m10_assignment_reclassified_by
    FOREIGN KEY (tenant_id, reclassified_by) REFERENCES core.actor(tenant_id, id) DEFERRABLE INITIALLY IMMEDIATE,
  ADD CONSTRAINT ck_m10_assignment_withdrawal CHECK ((failure_reason IS NOT DISTINCT FROM 'withdrawn') = (withdrawn_at IS NOT NULL)),
  ADD CONSTRAINT ck_m10_assignment_reclassified CHECK (
    (reclassification IS NULL AND reclassification_reason IS NULL AND reclassified_by IS NULL AND reclassified_at IS NULL AND service_case_id IS NULL)
    OR (reclassification IN ('service_request','source_corrected') AND reclassification_reason IS NOT NULL
        AND reclassified_by IS NOT NULL AND reclassified_at IS NOT NULL AND reclassified_by <> owner_actor_id
        AND (reclassification = 'service_request') = (service_case_id IS NOT NULL)));
COMMENT ON COLUMN crm.source_assignment.service_case_id IS 'M13 服務案的識別碼，由 port 回傳。M10 不寫入 M13 資料表。';

CREATE TABLE IF NOT EXISTS crm.source_contact (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  recorded_at timestamptz NOT NULL,
  opportunity_id uuid NOT NULL,
  actor_id uuid NOT NULL,
  outcome text NOT NULL,
  next_step text NOT NULL,
  contacted_at timestamptz,
  channel text,
  need_summary text,
  next_step_due_at timestamptz,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, opportunity_id) REFERENCES crm.opportunity(tenant_id, id),
  FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor(tenant_id, id),
  CHECK (outcome IN ('contacted','unreachable','interested','deferred','applying','waitlisted')),
  CHECK (channel IS NULL OR channel IN ('phone','message','email','meeting')),
  CHECK ((contacted_at IS NULL) = (channel IS NULL)),
  CHECK (contacted_at IS NULL OR contacted_at <= recorded_at),
  CHECK (outcome NOT IN ('contacted','interested') OR contacted_at IS NOT NULL),
  CHECK (outcome <> 'interested' OR need_summary IS NOT NULL),
  CHECK (outcome <> 'deferred' OR next_step_due_at IS NOT NULL)
);
COMMENT ON TABLE crm.source_contact IS '每次聯絡結果只新增不改寫。開啟頁面不算聯絡。';
CREATE INDEX IF NOT EXISTS ix_m10_source_contact_case ON crm.source_contact (tenant_id, opportunity_id, recorded_at);
ALTER TABLE crm.source_contact ENABLE ROW LEVEL SECURITY;
ALTER TABLE crm.source_contact FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON crm.source_contact
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());

-- crm.work_item.dedupe_key carries the contract period or the opportunity after the
-- worklist name, so a finished cycle does not hide the next one. No type change.
