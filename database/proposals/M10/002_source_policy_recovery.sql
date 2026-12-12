-- M10 proposal only. The data steward assigns the shared migration number.
-- Baseline: database/migrations/0001_domains.sql (PostgreSQL 16).
--
-- UC-11/12 source rules are not an in-memory worklist hint.  A source event,
-- the exact rule/version used to evaluate it, the resulting exclusion or
-- opportunity, the fair assignment and maturity cohort are retained M10 facts.
-- Each command writes these rows, core.audit_event and core.outbox in one
-- transaction.  The local SQLite repository is only a synthetic recovery
-- adapter; this is the production relational projection.
SET TIME ZONE 'UTC';

CREATE TABLE IF NOT EXISTS crm.source_rule_version (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  source_code text NOT NULL,
  rule_number integer NOT NULL,
  lifecycle_state text NOT NULL,
  effective_from timestamptz NOT NULL,
  settings jsonb NOT NULL,
  simulation jsonb,
  maker_id uuid,
  checker_id uuid,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, maker_id) REFERENCES core.actor(tenant_id, id) DEFERRABLE INITIALLY IMMEDIATE,
  FOREIGN KEY (tenant_id, checker_id) REFERENCES core.actor(tenant_id, id) DEFERRABLE INITIALLY IMMEDIATE,
  CHECK (version > 0),
  CHECK (source_code IN ('S01','S02','S03','S04','S05','S06','S07')),
  CHECK (rule_number > 0),
  CHECK (lifecycle_state IN ('draft','simulated','approved','returned')),
  CHECK (jsonb_typeof(settings) = 'object'),
  CHECK (simulation IS NULL OR jsonb_typeof(simulation) = 'object'),
  UNIQUE (tenant_id, source_code, rule_number)
);
COMMENT ON TABLE crm.source_rule_version IS 'UC-11/12 來源規則的版本化 maker/checker 事實；approved版本及其 simulation 不以目前設定回推。';
COMMENT ON COLUMN crm.source_rule_version.settings IS 'maturity_days/minimum_sample/minimum_signals/renewal_window_days 的不可省略快照；未核定閾值只以TBD草稿狀態保存。';
COMMENT ON COLUMN crm.source_rule_version.simulation IS '草稿模擬的樣本、baseline與draft reason count；approve前必須存在。';

CREATE TABLE IF NOT EXISTS crm.source_generation (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  source_code text NOT NULL,
  rule_id uuid NOT NULL,
  rule_number integer NOT NULL,
  rule_revision integer NOT NULL,
  generated_at timestamptz NOT NULL,
  source_event_count integer NOT NULL,
  assigned_count integer NOT NULL,
  excluded_count integer NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, rule_id) REFERENCES crm.source_rule_version(tenant_id, id),
  CHECK (version > 0 AND rule_number > 0 AND rule_revision > 0),
  CHECK (source_code IN ('S01','S02','S03','S04','S05','S06','S07')),
  CHECK (source_event_count >= 0 AND assigned_count >= 0 AND excluded_count >= 0),
  CHECK (source_event_count = assigned_count + excluded_count)
);
COMMENT ON TABLE crm.source_generation IS '一次來源篩選命令的 durable receipt；對應 crm.source_generation_recorded outbox event。';

CREATE TABLE IF NOT EXISTS crm.source_signal_receipt (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  source_code text NOT NULL,
  source_event_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  occurred_at timestamptz NOT NULL,
  condition_code text NOT NULL,
  consent_purpose text NOT NULL,
  consent_evidence_id uuid,
  consent_granted boolean NOT NULL,
  signal_snapshot jsonb NOT NULL,
  generation_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, generation_id) REFERENCES crm.source_generation(tenant_id, id),
  CHECK (version > 0),
  CHECK (source_code IN ('S01','S02','S03','S04','S05','S06','S07')),
  CHECK (jsonb_typeof(signal_snapshot) = 'object'),
  UNIQUE (tenant_id, source_code, source_event_id)
);
COMMENT ON TABLE crm.source_signal_receipt IS '上游來源事件去重與評估時點快照；同tenant/source/event只可得到一個 M10 decision。';

CREATE TABLE IF NOT EXISTS crm.source_decision (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  source_receipt_id uuid NOT NULL,
  generation_id uuid NOT NULL,
  rule_id uuid NOT NULL,
  rule_number integer NOT NULL,
  evaluated_at timestamptz NOT NULL,
  decision_reason text NOT NULL,
  offer_snapshot jsonb,
  opportunity_id uuid,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, source_receipt_id) REFERENCES crm.source_signal_receipt(tenant_id, id),
  FOREIGN KEY (tenant_id, generation_id) REFERENCES crm.source_generation(tenant_id, id),
  FOREIGN KEY (tenant_id, rule_id) REFERENCES crm.source_rule_version(tenant_id, id),
  FOREIGN KEY (tenant_id, opportunity_id) REFERENCES crm.opportunity(tenant_id, id),
  CHECK (version > 0 AND rule_number > 0),
  CHECK (offer_snapshot IS NULL OR jsonb_typeof(offer_snapshot) = 'object'),
  UNIQUE (tenant_id, source_receipt_id)
);
COMMENT ON TABLE crm.source_decision IS '每個已接收來源事件的不可覆寫結果；包含排除原因或建立的 opportunity 引用。';

CREATE TABLE IF NOT EXISTS crm.source_assignment (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  decision_id uuid NOT NULL,
  opportunity_id uuid NOT NULL,
  owner_actor_id uuid NOT NULL,
  assigned_at timestamptz NOT NULL,
  maturity_days integer NOT NULL,
  maintenance_owner_id uuid,
  recommended_at timestamptz,
  failed_at timestamptz,
  failure_reason text,
  contact_outcome text NOT NULL DEFAULT 'assigned',
  next_step text,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant(id),
  FOREIGN KEY (tenant_id, decision_id) REFERENCES crm.source_decision(tenant_id, id),
  FOREIGN KEY (tenant_id, opportunity_id) REFERENCES crm.opportunity(tenant_id, id),
  FOREIGN KEY (tenant_id, owner_actor_id) REFERENCES core.actor(tenant_id, id) DEFERRABLE INITIALLY IMMEDIATE,
  FOREIGN KEY (tenant_id, maintenance_owner_id) REFERENCES core.actor(tenant_id, id) DEFERRABLE INITIALLY IMMEDIATE,
  CHECK (version > 0 AND maturity_days BETWEEN 1 AND 3650),
  CHECK (contact_outcome IN ('assigned','contacted','unreachable','interested','deferred','applying','declined','unsuitable','application_failed')),
  UNIQUE (tenant_id, opportunity_id),
  UNIQUE (tenant_id, decision_id)
);
COMMENT ON TABLE crm.source_assignment IS '公平分派、成熟期與案件結果快照；maintenance owner、facilitator與commission recipient 不互相覆寫。';

-- All source-policy facts are tenant-isolated.  Rules and decisions are
-- retained after outcome changes; only permitted draft/lifecycle or case
-- fields change through the M10 command handler and its audit/outbox tx.
DO $m10_source_policy_rls$
DECLARE
  table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY[
    'source_rule_version', 'source_generation', 'source_signal_receipt',
    'source_decision', 'source_assignment'
  ] LOOP
    EXECUTE format('ALTER TABLE crm.%I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE crm.%I FORCE ROW LEVEL SECURITY', table_name);
    IF NOT EXISTS (
      SELECT 1 FROM pg_policies WHERE schemaname = 'crm' AND tablename = table_name AND policyname = 'tenant_isolation'
    ) THEN
      EXECUTE format(
        'CREATE POLICY tenant_isolation ON crm.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())',
        table_name
      );
    END IF;
  END LOOP;
END
$m10_source_policy_rls$;

CREATE INDEX IF NOT EXISTS ix_m10_source_generation_rule
  ON crm.source_generation (tenant_id, source_code, rule_number, generated_at);
CREATE INDEX IF NOT EXISTS ix_m10_source_decision_rule
  ON crm.source_decision (tenant_id, rule_id, evaluated_at);
CREATE INDEX IF NOT EXISTS ix_m10_source_assignment_cohort
  ON crm.source_assignment (tenant_id, assigned_at, owner_actor_id);

-- Implementation transaction boundary (repository contract):
--   source_rule_version / source_generation / source_signal_receipt /
--   source_decision / source_assignment + core.audit_event + core.outbox
-- commit together. `core.outbox` already enforces producer/idempotency-key
-- uniqueness; the two M10 lifecycle events use stable source-rule revision
-- and generation ids so recovery cannot emit a second logical event.
