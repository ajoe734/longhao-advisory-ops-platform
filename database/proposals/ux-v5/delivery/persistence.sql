-- UX5-DELIVERY-DEV-8 / M09 persistence proposal. Proposal only; the data
-- steward owns merge, numbering and conflict resolution against
-- database/migrations/. Depends on the already-merged baseline
-- delivery.message / delivery.channel_binding / delivery.attempt /
-- delivery.receipt tables, core.touch_version / core.current_tenant_id, and
-- the longhao_m09 / longhao_tenant_access roles from 0001..0004.
-- Supersedes and relocates database/proposals/M09/001_legendflow_delivery.sql
-- into the ux-v5 proposal layout; its three additions are carried over
-- unchanged below (communication_preference, dispatch_job,
-- message.replaces_delivery_id) and are not re-reviewed by this task.
SET TIME ZONE 'UTC';

-- =============================================================================
-- 1. Carried over from database/proposals/M09/001_legendflow_delivery.sql
-- =============================================================================

-- OpenAPI `set_communication_preference` separates marketing opt-in from
-- required service notices per channel; no baseline table carries this yet.
CREATE TABLE IF NOT EXISTS delivery.communication_preference (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  customer_id uuid NOT NULL,
  channel text NOT NULL,
  purpose text NOT NULL,
  enabled boolean NOT NULL,
  consent_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id),
  FOREIGN KEY (tenant_id, consent_id) REFERENCES customer.consent (tenant_id, id),
  CHECK (version > 0),
  CHECK (channel IN ('legendflow', 'line', 'sms', 'email', 'web')),
  CHECK (purpose IN ('service', 'marketing')),
  UNIQUE (tenant_id, customer_id, channel, purpose)
);
COMMENT ON TABLE delivery.communication_preference IS 'M09 per-channel service/marketing opt-in; marketing suppression never silences a contractual service notice.';
COMMENT ON COLUMN delivery.communication_preference.channel IS 'legendflow/line/sms/email/web';
COMMENT ON COLUMN delivery.communication_preference.purpose IS 'service (required notice) / marketing (opt-in campaign)';
COMMENT ON COLUMN delivery.communication_preference.enabled IS 'true permits sends of this purpose over this channel';
COMMENT ON COLUMN delivery.communication_preference.consent_id IS '指向 customer.consent，必須同一 tenant；marketing enabled=true 要求 granted=true 的同意。';

-- `redrive_delivery_event` (`/dead-letters/{dead_letter_id}/redrive`) CAS's a
-- distinct resource from `delivery.message`: the worker's lease/retry queue
-- for one message's outbound attempts, mirroring the shared `core.job_lease`
-- pattern but scoped to this module so dead-letter redrive has its own
-- auditable identity and version.
CREATE TABLE IF NOT EXISTS delivery.dispatch_job (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  message_id uuid NOT NULL,
  status text NOT NULL DEFAULT 'pending',
  attempt_count integer NOT NULL DEFAULT 0,
  max_attempts integer NOT NULL DEFAULT 5,
  lease_owner text,
  lease_until timestamptz,
  next_attempt_at timestamptz,
  last_error_code text,
  redrive_reason text,
  redriven_by uuid,
  dead_letter_event_id uuid,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, message_id) REFERENCES delivery.message (tenant_id, id),
  FOREIGN KEY (tenant_id, redriven_by) REFERENCES core.actor (tenant_id, id),
  CHECK (version > 0),
  CHECK (status IN ('pending', 'leased', 'sent', 'retry', 'dead_letter', 'cancelled')),
  CHECK (attempt_count >= 0 AND max_attempts > 0),
  CHECK (status <> 'dead_letter' OR dead_letter_event_id IS NOT NULL),
  UNIQUE (tenant_id, message_id)
);
ALTER TABLE delivery.dispatch_job
  ADD COLUMN IF NOT EXISTS provider_pending boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS pending_authorized_at timestamptz,
  ADD COLUMN IF NOT EXISTS pending_decision_id uuid,
  ADD CONSTRAINT m09_pending_authorization_ck CHECK (
    provider_pending = (pending_authorized_at IS NOT NULL)
    AND provider_pending = (pending_decision_id IS NOT NULL)
  );
CREATE INDEX IF NOT EXISTS ix_m09_dispatch_job_expired
  ON delivery.dispatch_job (tenant_id, lease_until) WHERE status = 'leased';
CREATE INDEX IF NOT EXISTS ix_m09_dispatch_job_due
  ON delivery.dispatch_job (tenant_id, status, next_attempt_at)
  WHERE status IN ('pending', 'retry');
COMMENT ON TABLE delivery.dispatch_job IS 'M09 per-message outbound lease/retry/dead-letter queue; redrive_delivery_event CAS''s this row, not delivery.message.';
COMMENT ON COLUMN delivery.dispatch_job.status IS 'pending/leased/sent/retry/dead_letter/cancelled';
COMMENT ON COLUMN delivery.dispatch_job.dead_letter_event_id IS '進入 dead_letter 時產生的 expected_event_id，防止過期 redrive 請求誤配。';
COMMENT ON COLUMN delivery.dispatch_job.redrive_reason IS 'delivery_supervisor 核准重驅時填寫的非空原因。';

-- Correction messages must point at the original without rewriting it.
ALTER TABLE delivery.message
  ADD COLUMN IF NOT EXISTS replaces_delivery_id uuid,
  ADD CONSTRAINT m09_message_replaces_self_ck CHECK (replaces_delivery_id IS NULL OR replaces_delivery_id <> id) NOT VALID;
ALTER TABLE delivery.message
  ADD CONSTRAINT m09_message_replaces_fk FOREIGN KEY (tenant_id, replaces_delivery_id)
    REFERENCES delivery.message (tenant_id, id) DEFERRABLE INITIALLY IMMEDIATE NOT VALID;
COMMENT ON COLUMN delivery.message.replaces_delivery_id IS 'publication.corrected 的替代訊息指回原 delivery.message；原文 body/hash/attempt 不被覆寫。';

DO $m09_rls_v1$
DECLARE
  table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY['communication_preference', 'dispatch_job']
  LOOP
    EXECUTE format('ALTER TABLE delivery.%I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE delivery.%I FORCE ROW LEVEL SECURITY', table_name);
    IF NOT EXISTS (
      SELECT 1 FROM pg_policies WHERE schemaname = 'delivery' AND tablename = table_name AND policyname = 'tenant_isolation'
    ) THEN
      EXECUTE format(
        'CREATE POLICY tenant_isolation ON delivery.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())',
        table_name
      );
    END IF;
  END LOOP;
END
$m09_rls_v1$;

DROP TRIGGER IF EXISTS guard_row ON delivery.communication_preference;
CREATE TRIGGER guard_row BEFORE UPDATE ON delivery.communication_preference
FOR EACH ROW EXECUTE FUNCTION core.touch_version();
DROP TRIGGER IF EXISTS guard_row ON delivery.dispatch_job;
CREATE TRIGGER guard_row BEFORE UPDATE ON delivery.dispatch_job
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

-- =============================================================================
-- 2. UX5-DELIVERY-DEV-8: columns the current domain model needs that the
--    baseline delivery.message / delivery.receipt / delivery.channel_binding
--    tables predate. Tables are empty at proposal-apply time (fresh
--    initdb + migrations + proposal), so no backfill is required.
-- =============================================================================

ALTER TABLE delivery.message
  ADD COLUMN IF NOT EXISTS customer_id uuid,
  ADD COLUMN IF NOT EXISTS entitlement_id uuid,
  ADD COLUMN IF NOT EXISTS purpose text NOT NULL DEFAULT 'service',
  ADD COLUMN IF NOT EXISTS provider_message_ref text,
  ADD COLUMN IF NOT EXISTS attempt_count integer NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS accepted_at timestamptz,
  ADD COLUMN IF NOT EXISTS sent_at timestamptz,
  ADD COLUMN IF NOT EXISTS delivered_at timestamptz,
  ADD COLUMN IF NOT EXISTS read_capability text NOT NULL DEFAULT 'unknown',
  ADD COLUMN IF NOT EXISTS last_entitlement_decision_id uuid,
  ADD COLUMN IF NOT EXISTS last_error_code text;
ALTER TABLE delivery.message
  ALTER COLUMN customer_id SET NOT NULL,
  ALTER COLUMN entitlement_id SET NOT NULL;
ALTER TABLE delivery.message
  ADD CONSTRAINT m09_message_purpose_ck CHECK (purpose IN ('service', 'marketing')),
  ADD CONSTRAINT m09_message_read_capability_ck CHECK (read_capability IN ('supported', 'unsupported', 'unknown')),
  ADD CONSTRAINT m09_message_attempt_count_ck CHECK (attempt_count >= 0),
  ADD CONSTRAINT m09_message_customer_fk FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id);
CREATE INDEX IF NOT EXISTS ix_m09_message_customer_id ON delivery.message (tenant_id, customer_id);
CREATE INDEX IF NOT EXISTS ix_m09_message_entitlement_id ON delivery.message (tenant_id, entitlement_id);
COMMENT ON COLUMN delivery.message.customer_id IS '指向 customer.customer，必須同一 tenant；逐會員查詢與原筆恢復的主要索引鍵。';
-- No FK to contract.entitlement: M09 (like the rest of this module's
-- cross-module references, e.g. rendered_asset_id) never re-derives
-- authorization from a joined row -- entitlement is always re-checked live
-- through the injected EntitlementPort. A hard FK here would also force
-- every test fixture to fabricate a full contract/contract_service chain
-- for a column M09 only stores for display and dead-letter triage.
COMMENT ON COLUMN delivery.message.entitlement_id IS '最後一次派送時查核的 contract.entitlement 參照；顯示與死信稽核用，授權一律即時透過 EntitlementPort 重新查核。';
COMMENT ON COLUMN delivery.message.purpose IS 'service (必要通知) / marketing (行銷，需 opt-in)';
COMMENT ON COLUMN delivery.message.provider_message_ref IS 'provider 回報的訊息參照；receive_message_receipt 用來拒絕跨訊息回呼。';
COMMENT ON COLUMN delivery.message.attempt_count IS '累計嘗試次數；與 delivery.attempt 列數一致。';
COMMENT ON COLUMN delivery.message.accepted_at IS 'provider 確認 accepted 的時間（forward-only）。';
COMMENT ON COLUMN delivery.message.sent_at IS 'provider 確認 sent 的時間（forward-only）。';
COMMENT ON COLUMN delivery.message.delivered_at IS 'provider 確認 delivered 的時間（forward-only，不可被 accepted/sent 回呼降級）。';
COMMENT ON COLUMN delivery.message.read_capability IS 'supported/unsupported/unknown；沒有回執能力的通路不可顯示「未讀」推論。';
COMMENT ON COLUMN delivery.message.last_entitlement_decision_id IS '最後一次重新查核時的 entitlement 決策 ID。';
COMMENT ON COLUMN delivery.message.last_error_code IS '最新一次失敗/抑制的安全錯誤碼；不含內文。';

-- 0003_business_guards.sql's `immutable_message` trigger predates these
-- columns: its mutable-column allowlist only covers
-- {status,last_authorized_at,checked_entitlement_version,read_at,suppression_reason},
-- which would reject every UPDATE the current domain model actually performs
-- (Delivery.apply_receipt writes accepted_at/sent_at/delivered_at/
-- read_capability; process_job/reconcile_delivery write attempt_count/
-- provider_message_ref/last_entitlement_decision_id/last_error_code).
-- Redefine the same named trigger with the corrected allowlist; the shared
-- core.guard_fixed_record() function and every other module's own trigger
-- instance are untouched.
DROP TRIGGER IF EXISTS immutable_message ON delivery.message;
CREATE TRIGGER immutable_message BEFORE UPDATE ON delivery.message FOR EACH ROW
EXECUTE FUNCTION core.guard_fixed_record('{status,last_authorized_at,checked_entitlement_version,read_at,suppression_reason,provider_message_ref,attempt_count,accepted_at,sent_at,delivered_at,read_capability,last_entitlement_decision_id,last_error_code,replaces_delivery_id}');

ALTER TABLE delivery.receipt
  ADD COLUMN IF NOT EXISTS applied boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS provider_receipt_asset_id uuid;
ALTER TABLE delivery.receipt
  ALTER COLUMN provider_receipt_asset_id SET NOT NULL,
  ADD CONSTRAINT m09_receipt_asset_fk FOREIGN KEY (tenant_id, provider_receipt_asset_id)
    REFERENCES core.object_asset (tenant_id, id);
COMMENT ON COLUMN delivery.receipt.applied IS '此回執是否實際推進 delivery.message 狀態；亂序/重複回呼可 false 但仍保留證據列。';
COMMENT ON COLUMN delivery.receipt.provider_receipt_asset_id IS '呼叫端（上游 adapter）已上傳的原始回呼 payload 資產 ID；M09 不自行上傳，僅保留參照。';

-- Known, pre-existing gap surfaced (not fixed) by this task: the current
-- LegendFlow/LINE/SMS/email channel-proof domain model
-- (modules.legendflow_delivery.ports.VerifiedChannelProof) never carries a
-- ciphertext/KMS key_ref -- only a masked display string and a keyed HMAC
-- fingerprint. Real encryption-at-rest for the raw destination is a separate,
-- not-yet-scheduled task; this proposal only stops the baseline's NOT NULL
-- from blocking the domain model that already shipped, and adds the display
-- column the domain model actually populates.
ALTER TABLE delivery.channel_binding
  ALTER COLUMN destination_ciphertext DROP NOT NULL,
  ALTER COLUMN key_ref DROP NOT NULL;
ALTER TABLE delivery.channel_binding
  ADD COLUMN IF NOT EXISTS masked_destination text;
ALTER TABLE delivery.channel_binding
  ALTER COLUMN masked_destination SET NOT NULL,
  ADD CONSTRAINT m09_destination_pair CHECK ((destination_ciphertext IS NULL) = (key_ref IS NULL));
COMMENT ON COLUMN delivery.channel_binding.destination_ciphertext IS '實際收件address/subject加密；本模組網域物件尚未攜帶密文，暫為 NULL（既有缺口，見 database/proposals/M09/README.md）。';
COMMENT ON COLUMN delivery.channel_binding.key_ref IS 'KMS reference；同上，暫為 NULL。';
COMMENT ON COLUMN delivery.channel_binding.masked_destination IS '遮罩後顯示用目的地（例：LINE:****abcd）；由已驗證的 ChannelProofPort 回傳。';

-- =============================================================================
-- 3. New M09-local projections for cross-module facts consumed from events.
--    M09 has no direct SELECT grant on the owning module's schema for any of
--    these (consent, suppression, identity link, contract termination,
--    signature revocation, publication correction) -- each is fed once, by
--    the already-inbox-deduplicated consumer, and is part of the state this
--    card's acceptance requires recovering (an unknown-outcome message must
--    never re-derive a stale answer from a cold, empty cache after restart).
-- =============================================================================

CREATE TABLE IF NOT EXISTS delivery.publication_projection (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL,
  publication_id uuid NOT NULL,
  report_version_id uuid NOT NULL,
  signature_id uuid NOT NULL,
  recommendation_series_id uuid NOT NULL,
  recommendation_version_id uuid NOT NULL,
  action text NOT NULL,
  approved_text text NOT NULL,
  body_sha256 char(64) NOT NULL,
  report_version_ids jsonb NOT NULL,
  published_at timestamptz NOT NULL,
  valid_until timestamptz NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  state text NOT NULL DEFAULT 'published',
  correction_publication_id uuid,
  withdrawal_record_id uuid,
  version integer NOT NULL DEFAULT 1,
  PRIMARY KEY (tenant_id, publication_id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant (id),
  CHECK (version > 0),
  CHECK (state IN ('published', 'corrected', 'withdrawn'))
);
COMMENT ON TABLE delivery.publication_projection IS 'M08 publication.created/withdrawn/corrected 的 M09 本地唯讀投影；不是權威來源，僅供 dispatch/process_job 避免內容安全判斷在重啟後回到空白狀態。不 FK 至 publication.publication：M09 從不信任聯結列優於已驗證事件，且避免強迫每個測試情境重建完整 publication 列。';

CREATE TABLE IF NOT EXISTS delivery.entitlement_projection (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL,
  entitlement_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  state text NOT NULL,
  decision_id uuid NOT NULL,
  valid_until timestamptz NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  version integer NOT NULL DEFAULT 1,
  PRIMARY KEY (tenant_id, entitlement_id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant (id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id),
  CHECK (version > 0)
);
COMMENT ON TABLE delivery.entitlement_projection IS 'M02 entitlement.changed 的 M09 本地唯讀投影；dispatch_publication 的 contract 終止排除檢查使用，從不單獨作為送出授權依據（授權一律即時呼叫 EntitlementPort）。不 FK 至 contract.entitlement：該表的完整寫入鏈（contract/contract_service + gate trigger）與本投影的事件來源角色不成比例。';

CREATE TABLE IF NOT EXISTS delivery.revoked_signature (
  tenant_id uuid NOT NULL,
  report_version_id uuid NOT NULL,
  revocation_id uuid NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, report_version_id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant (id)
);
COMMENT ON TABLE delivery.revoked_signature IS 'M07 report.signature_revoked 的 M09 本地投影；一旦撤銷，會員 feed／報告存取與派送一律永久排除該版本。';

CREATE TABLE IF NOT EXISTS delivery.terminated_customer (
  tenant_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  terminated_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, customer_id, contract_id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant (id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id)
);
COMMENT ON TABLE delivery.terminated_customer IS 'M02 contract.terminated 的 M09 本地投影；逐 contract 記錄，終止一份合約不可阻擋同會員其他仍生效合約的派送。';

CREATE TABLE IF NOT EXISTS delivery.correction_link (
  tenant_id uuid NOT NULL,
  replacement_publication_id uuid NOT NULL,
  original_publication_id uuid NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, replacement_publication_id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant (id)
);
COMMENT ON TABLE delivery.correction_link IS 'M08 publication.corrected 的 M09 本地投影；replacement_publication_id 可能先於或晚於原 publication.created 到達，兩個順序都要能補連 delivery.message.replaces_delivery_id。';

CREATE TABLE IF NOT EXISTS delivery.identity_link (
  tenant_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  provider text NOT NULL,
  linked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, customer_id, provider),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant (id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id)
);
COMMENT ON TABLE delivery.identity_link IS 'M01 customer.identity_linked 的 M09 本地投影；目前僅記錄存在性，供日後 customer.identity_revoked consumer 分支銜接。';

CREATE TABLE IF NOT EXISTS delivery.consent_projection (
  tenant_id uuid NOT NULL,
  consent_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  purpose text NOT NULL,
  granted boolean NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, consent_id),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant (id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id)
);
COMMENT ON TABLE delivery.consent_projection IS 'M01 customer.consent_changed 的 M09 本地投影；set_communication_preference 驗證 consent_id 歸屬與 marketing opt-in 必要同意時使用，M09 對 customer.consent 本身沒有 SELECT 權限。';

-- Unlike the other projections in this section, a suppression scope is
-- genuinely re-toggled over time for the same (customer_id, scope) pair
-- (CRM can lift a suppression it previously set) -- this table is mutable,
-- not append-only.
CREATE TABLE IF NOT EXISTS delivery.suppression (
  tenant_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  scope text NOT NULL,
  active boolean NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, customer_id, scope),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant (id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id)
);
COMMENT ON TABLE delivery.suppression IS 'M10 crm.suppression_changed 的 M09 本地投影；marketing_opt_in_blocked_by_suppression 判斷使用。可重複切換，非 append-only。';

-- Drafts have no dispatch authority. Human reviews refer to the same tenant's
-- immutable draft and actor, and never update the original assistant output.
CREATE TABLE delivery.automation_run (
  tenant_id uuid NOT NULL REFERENCES core.tenant (id),
  id uuid NOT NULL,
  capability text NOT NULL CHECK (capability = 'delivery_exception_summary'),
  model_version text NOT NULL,
  prompt_version text NOT NULL,
  ruleset_version text NOT NULL,
  source_refs uuid[] NOT NULL,
  input_sha256 char(64) NOT NULL,
  summaries jsonb NOT NULL CHECK (jsonb_typeof(summaries) = 'array'),
  created_at timestamptz NOT NULL,
  status text NOT NULL CHECK (status = 'untrusted_draft'),
  PRIMARY KEY (tenant_id, id)
);
CREATE TABLE delivery.automation_review (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  run_id uuid NOT NULL,
  reviewer_id uuid NOT NULL,
  action text NOT NULL CHECK (action IN ('adopted','modified','rejected')),
  reason_code text NOT NULL,
  reviewed_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, run_id) REFERENCES delivery.automation_run (tenant_id, id),
  FOREIGN KEY (tenant_id, reviewer_id) REFERENCES core.actor (tenant_id, id)
);

CREATE TABLE IF NOT EXISTS delivery.webhook_nonce (
  tenant_id uuid NOT NULL,
  key_id text NOT NULL,
  nonce text NOT NULL,
  received_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, key_id, nonce),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant (id)
);
COMMENT ON TABLE delivery.webhook_nonce IS 'receive_message_receipt 的一次性 webhook nonce 去重；重放一律拒絕，即使對應的 Idempotency-Key 本身是合法重送。';

-- Sidecar hash-link so M09 can locally verify its own audit chain without a
-- SELECT grant on core.audit_event (longhao_tenant_access only has INSERT on
-- it, matching every other module's least-privilege convention).
CREATE TABLE IF NOT EXISTS delivery.audit_link (
  tenant_id uuid NOT NULL,
  position bigint NOT NULL,
  id uuid NOT NULL,
  event_hash char(64) NOT NULL,
  PRIMARY KEY (tenant_id, position),
  FOREIGN KEY (tenant_id) REFERENCES core.tenant (id)
);
COMMENT ON TABLE delivery.audit_link IS 'M09 本地 core.audit_event 雜湊鏈輔助表；core.audit_event 本身對 longhao_m09 僅有 INSERT 權限。';

DO $m09_rls_v2$
DECLARE
  table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY[
    'publication_projection', 'entitlement_projection', 'revoked_signature', 'terminated_customer',
    'correction_link', 'identity_link', 'consent_projection', 'suppression', 'webhook_nonce', 'audit_link',
    'automation_run', 'automation_review'
  ]
  LOOP
    EXECUTE format('ALTER TABLE delivery.%I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE delivery.%I FORCE ROW LEVEL SECURITY', table_name);
    IF NOT EXISTS (
      SELECT 1 FROM pg_policies WHERE schemaname = 'delivery' AND tablename = table_name AND policyname = 'tenant_isolation'
    ) THEN
      EXECUTE format(
        'CREATE POLICY tenant_isolation ON delivery.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())',
        table_name
      );
    END IF;
  END LOOP;
END
$m09_rls_v2$;

DROP TRIGGER IF EXISTS guard_row ON delivery.publication_projection;
CREATE TRIGGER guard_row BEFORE UPDATE ON delivery.publication_projection
FOR EACH ROW EXECUTE FUNCTION core.touch_version();
DROP TRIGGER IF EXISTS guard_row ON delivery.entitlement_projection;
CREATE TRIGGER guard_row BEFORE UPDATE ON delivery.entitlement_projection
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

-- revoked_signature / terminated_customer / correction_link / identity_link /
-- automation_run / automation_review / webhook_nonce / audit_link are
-- insert-only facts (no UPDATE path in the domain model): reject mutation
-- instead of silently allowing an evidence row to change underneath a
-- recovered read.
DO $m09_append_only$
DECLARE
  table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY[
    'revoked_signature', 'terminated_customer', 'correction_link', 'identity_link',
    'webhook_nonce', 'audit_link', 'automation_run', 'automation_review'
  ]
  LOOP
    EXECUTE format('DROP TRIGGER IF EXISTS guard_row ON delivery.%I', table_name);
    EXECUTE format(
      'CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON delivery.%I FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()',
      table_name
    );
  END LOOP;
END
$m09_append_only$;

-- =============================================================================
-- 4. Grants. longhao_m09 already has USAGE + SELECT/INSERT/UPDATE on every
--    delivery.* table that existed in schema `delivery` at the time
--    0004_database_roles.sql ran (its ALL TABLES IN SCHEMA grant is a
--    snapshot, not forward-looking), and already has SELECT+INSERT+UPDATE on
--    core.outbox/core.inbox/core.idempotency_record and INSERT-only on
--    core.audit_event via the shared longhao_tenant_access role. Only the
--    tables this proposal creates need an explicit grant.
-- =============================================================================

GRANT SELECT, INSERT, UPDATE ON
  delivery.communication_preference, delivery.dispatch_job,
  delivery.publication_projection, delivery.entitlement_projection,
  delivery.consent_projection, delivery.suppression
TO longhao_m09;
GRANT SELECT, INSERT ON
  delivery.revoked_signature, delivery.terminated_customer, delivery.correction_link,
  delivery.identity_link, delivery.webhook_nonce, delivery.audit_link,
  delivery.automation_run, delivery.automation_review
TO longhao_m09;
