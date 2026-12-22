-- UX5-DELIVERY-DEV-9 / M08 persistence proposal. Steward proposal only.
-- Apply after every file in database/migrations/ and after
-- database/proposals/M08/001_publication.sql, which already adds the "hold"
-- action, the rationale/candidate references, the additional supporting
-- reports and the deferred publication -> audience_snapshot reference. This
-- file only adds what publication/repository.py's StoreState still cannot
-- store. It is independent of the M09 persistence.sql next to it.
BEGIN;
SET LOCAL TIME ZONE 'UTC';

-- =============================================================================
-- 1. Columns the current domain model needs on the baseline tables
-- =============================================================================

-- core.touch_version() overwrites updated_at with the database clock. The
-- service returns its own time to the caller (for a withdrawal or correction
-- that is the business time), so a read after restart needs the original.
-- NULL marks a row written before this proposal; the repository refuses to
-- guess a value for it.
ALTER TABLE publication.recommendation_series
  ADD COLUMN service_updated_at timestamptz;
ALTER TABLE publication.publication
  ADD COLUMN service_updated_at timestamptz,
  ADD COLUMN audience jsonb,
  ADD CONSTRAINT m08_publication_audience_ck
    CHECK (audience IS NULL OR (jsonb_typeof(audience) = 'object'
      AND audience ?& ARRAY['kind','portfolio_ref','snapshot_sha256','rule_version','stopped']));
COMMENT ON COLUMN publication.recommendation_series.service_updated_at IS 'M08 服務時鐘的最後異動時間；updated_at 仍為資料庫寫入時間。';
COMMENT ON COLUMN publication.publication.service_updated_at IS 'M08 服務時鐘的最後異動時間（含更正、撤回）；updated_at 仍為資料庫寫入時間。';
COMMENT ON COLUMN publication.publication.audience IS '發布當下凍結的訂閱範圍摘要；未限定組合的發布為 NULL。';

-- The rule is only known when the audience is resolved at publish time and is
-- stored on audience_snapshot.rule_version. The domain model has no value for
-- it when a recommendation version is created, so none is invented here.
ALTER TABLE publication.recommendation_version
  ALTER COLUMN audience_rule_version DROP NOT NULL;

-- =============================================================================
-- 2. Correction link
-- =============================================================================

-- A correction stores correction_of_id on the *replacement* row. The baseline
-- touch_version trigger would raise that row's version even though the
-- replacement itself did not change, and a later If-Match on it would fail.
-- Linking is therefore its own write: once only, and changing nothing else.
CREATE FUNCTION publication.guard_correction_link() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.correction_of_id IS NOT NULL OR NEW.correction_of_id = NEW.id
     OR (to_jsonb(NEW) - 'correction_of_id') IS DISTINCT FROM (to_jsonb(OLD) - 'correction_of_id') THEN
    RAISE EXCEPTION 'correction link is written once and changes nothing else' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER correction_link BEFORE UPDATE ON publication.publication FOR EACH ROW
WHEN (NEW.correction_of_id IS DISTINCT FROM OLD.correction_of_id)
EXECUTE FUNCTION publication.guard_correction_link();
DROP TRIGGER guard_row ON publication.publication;
CREATE TRIGGER guard_row BEFORE UPDATE ON publication.publication FOR EACH ROW
WHEN (NEW.correction_of_id IS NOT DISTINCT FROM OLD.correction_of_id)
EXECUTE FUNCTION core.touch_version();
DROP TRIGGER immutable_publication ON publication.publication;
CREATE TRIGGER immutable_publication BEFORE UPDATE ON publication.publication FOR EACH ROW
EXECUTE FUNCTION core.guard_fixed_record('{status,published_at,withdrawal_reason_code,correction_of_id,service_updated_at}');
-- One original has one replacement; the column already limits the reverse.
CREATE UNIQUE INDEX m08_one_replacement_per_original
  ON publication.publication (tenant_id, correction_of_id) WHERE correction_of_id IS NOT NULL;

-- =============================================================================
-- 3. Tables with no baseline equivalent
-- =============================================================================

-- Every evaluated candidate, including the excluded ones, in hash order.
-- publication.recipient only holds the eligible ones. Kept apart from
-- audience_snapshot because M09 and M13 can read that table.
CREATE TABLE publication.audience_candidate (
  tenant_id uuid NOT NULL,
  snapshot_id uuid NOT NULL,
  position integer NOT NULL CHECK (position >= 0),
  customer_id uuid NOT NULL,
  entitlement_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  entitlement_version integer NOT NULL,
  eligible boolean NOT NULL,
  reason_code text NOT NULL,
  source_version text NOT NULL,
  PRIMARY KEY (tenant_id, snapshot_id, position),
  FOREIGN KEY (tenant_id, snapshot_id) REFERENCES publication.audience_snapshot (tenant_id, id)
);
COMMENT ON TABLE publication.audience_candidate IS '受眾快照評估過的全部會員與排除原因，依雜湊順序保存。';

-- M07 facts as M08 received them. Not a copy of report.signature: a
-- revocation may arrive first, and the service re-checks these values against
-- the live bundle before publishing.
CREATE TABLE publication.verified_report (
  tenant_id uuid NOT NULL REFERENCES core.tenant (id),
  report_version_id uuid NOT NULL,
  signature_id uuid NOT NULL,
  report_content_sha256 char(64) NOT NULL,
  bundle_manifest_sha256 char(64) NOT NULL,
  verified_at timestamptz NOT NULL,
  valid_until timestamptz NOT NULL,
  revoked boolean NOT NULL,
  revocation_id uuid,
  PRIMARY KEY (tenant_id, report_version_id)
);
COMMENT ON TABLE publication.verified_report IS 'M07 report.signature_verified 的 M08 投影。';

CREATE TABLE publication.revoked_signature (
  tenant_id uuid NOT NULL REFERENCES core.tenant (id),
  signature_id uuid NOT NULL,
  report_version_id uuid NOT NULL,
  revocation_id uuid NOT NULL,
  effective_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, signature_id)
);
COMMENT ON TABLE publication.revoked_signature IS 'M07 report.signature_revoked 的 M08 投影；先於簽署事件到達時仍須阻擋發布。';

CREATE TABLE publication.entitlement_projection (
  tenant_id uuid NOT NULL REFERENCES core.tenant (id),
  entitlement_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  state text NOT NULL,
  version integer NOT NULL CHECK (version > 0),
  valid_until timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, entitlement_id)
);
COMMENT ON TABLE publication.entitlement_projection IS 'M02 entitlement.changed 的 M08 投影；version 為來源 aggregate 版本，不作發布授權。';

CREATE TABLE publication.publish_job (
  tenant_id uuid NOT NULL REFERENCES core.tenant (id),
  id uuid NOT NULL,
  kind text NOT NULL,
  payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
  status text NOT NULL CHECK (status IN ('pending','leased','retry','complete','dead_letter')),
  attempt_count integer NOT NULL CHECK (attempt_count >= 0),
  max_attempts integer NOT NULL CHECK (max_attempts > 0),
  lease_owner text,
  lease_until timestamptz,
  next_attempt_at timestamptz,
  last_error_code text,
  redrive_reason text,
  result_code text,
  created_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id)
);
COMMENT ON TABLE publication.publish_job IS 'M08 簽署事件觸發的發布工作、租約、重試與死信。';

-- core.inbox requires schema_version, aggregate_type and aggregate_version.
-- M08's InboxReceipt does not carry them, and filling them in here would
-- fabricate event metadata. Same deduplication key, M08's own fields.
CREATE TABLE publication.event_receipt (
  tenant_id uuid NOT NULL REFERENCES core.tenant (id),
  consumer text NOT NULL CHECK (consumer = 'M08'),
  producer text NOT NULL,
  event_id uuid NOT NULL,
  event_type text NOT NULL,
  payload_sha256 char(64) NOT NULL,
  aggregate_id uuid NOT NULL,
  sequence_no bigint NOT NULL CHECK (sequence_no > 0),
  status text NOT NULL CHECK (status IN ('applied','retry')),
  result_code text NOT NULL,
  applied_at timestamptz,
  PRIMARY KEY (tenant_id, consumer, producer, event_id)
);
COMMENT ON TABLE publication.event_receipt IS 'M08 事件去重收據；待 consumer 保存完整 envelope 後再併入 core.inbox。';

-- core.idempotency_record is readable by every module. It only keeps a
-- locator; the response a replay returns stays with M08.
CREATE TABLE publication.command_response (
  tenant_id uuid NOT NULL,
  receipt_id uuid NOT NULL,
  actor_id uuid NOT NULL,
  request_sha256 char(64) NOT NULL,
  response jsonb NOT NULL CHECK (jsonb_typeof(response) = 'object' AND response @> jsonb_build_object('tenant_id', tenant_id)),
  response_etag text,
  PRIMARY KEY (tenant_id, receipt_id),
  FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record (tenant_id, id),
  FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor (tenant_id, id)
);
COMMENT ON TABLE publication.command_response IS 'M08 命令的原始回應，供同鍵重送時原樣回覆。';

DO $m08_tables$
DECLARE table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY['audience_candidate','verified_report','revoked_signature',
    'entitlement_projection','publish_job','event_receipt','command_response'] LOOP
    EXECUTE format('ALTER TABLE publication.%I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE publication.%I FORCE ROW LEVEL SECURITY', table_name);
    EXECUTE format('CREATE POLICY tenant_isolation ON publication.%I USING (tenant_id = core.current_tenant_id()) '
      'WITH CHECK (tenant_id = core.current_tenant_id())', table_name);
  END LOOP;
  FOREACH table_name IN ARRAY ARRAY['audience_candidate','command_response'] LOOP
    EXECUTE format('CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON publication.%I '
      'FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', table_name);
  END LOOP;
END $m08_tables$;
CREATE TRIGGER immutable_job BEFORE UPDATE ON publication.publish_job FOR EACH ROW
EXECUTE FUNCTION core.guard_fixed_record('{status,attempt_count,lease_owner,lease_until,next_attempt_at,last_error_code,redrive_reason,result_code}');
CREATE TRIGGER immutable_receipt BEFORE UPDATE ON publication.event_receipt FOR EACH ROW
EXECUTE FUNCTION core.guard_fixed_record('{status,result_code,applied_at}');

-- 0004_database_roles.sql granted on the tables that existed when it ran.
-- 001_publication.sql created recommendation_version_support without a grant.
GRANT SELECT, INSERT ON publication.recommendation_version_support, publication.audience_candidate,
  publication.command_response TO longhao_m08;
GRANT SELECT, INSERT, UPDATE ON publication.verified_report, publication.revoked_signature,
  publication.entitlement_projection, publication.publish_job, publication.event_receipt TO longhao_m08;
COMMIT;
