-- M04. Apply once after 0004, never on a proposal overlay.
BEGIN;
SET LOCAL TIME ZONE 'UTC';
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';
SET LOCAL row_security = off;

DO $$
BEGIN
  IF to_regclass('aml.case_screening_link') IS NOT NULL
     OR to_regclass('aml.case_payment_referral') IS NOT NULL
     OR to_regclass('aml.filing_revision') IS NOT NULL THEN
    RAISE EXCEPTION '0005 requires a clean 0004 baseline' USING ERRCODE='55000';
  END IF;
END $$;

-- Preserve original risk and CAS values. Unknown history is not new evidence.
ALTER TABLE aml.case_file
  ADD COLUMN legacy_risk_level text,
  ADD COLUMN application_id uuid,
  ADD FOREIGN KEY (tenant_id, application_id) REFERENCES customer.application(tenant_id,id),
  DROP CONSTRAINT case_file_risk_level_check,
  DISABLE TRIGGER guard_row;
UPDATE aml.case_file SET legacy_risk_level=risk_level, risk_level='standard'
  WHERE risk_level IN ('medium','undetermined');
UPDATE aml.case_file c SET application_id=a.id
  FROM aml.screening s JOIN kyc.submission k
    ON (s.tenant_id,s.submission_id,s.customer_id)=(k.tenant_id,k.id,k.customer_id)
  JOIN customer.application a
    ON (k.tenant_id,k.application_id,k.customer_id)=(a.tenant_id,a.id,a.customer_id)
  WHERE (c.tenant_id,c.screening_id,c.customer_id)=(s.tenant_id,s.id,s.customer_id);
ALTER TABLE aml.case_file ENABLE TRIGGER guard_row,
  ADD CONSTRAINT m04_case_file_risk_level_ck CHECK (risk_level IN ('low','standard','high'));

-- Seed and previous writers can still supply the triggering screening alone.
CREATE FUNCTION aml.bind_application() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source_id uuid;
BEGIN
  IF TG_OP='UPDATE' AND (OLD.application_id IS DISTINCT FROM NEW.application_id
      OR OLD.customer_id<>NEW.customer_id OR OLD.screening_id IS DISTINCT FROM NEW.screening_id
      OR OLD.legacy_risk_level IS DISTINCT FROM NEW.legacy_risk_level) THEN
    RAISE EXCEPTION 'immutable case source' USING ERRCODE='23514';
  END IF;
  IF NEW.screening_id IS NOT NULL THEN
    SELECT k.application_id INTO STRICT source_id FROM aml.screening s JOIN kyc.submission k
      ON (s.tenant_id,s.submission_id,s.customer_id)=(k.tenant_id,k.id,k.customer_id)
      WHERE (s.tenant_id,s.id,s.customer_id)=(NEW.tenant_id,NEW.screening_id,NEW.customer_id);
    NEW.application_id := coalesce(NEW.application_id,source_id);
    IF NEW.application_id <> source_id THEN
      RAISE EXCEPTION 'screening application mismatch' USING ERRCODE='23514';
    END IF;
  END IF;
  IF NOT EXISTS (SELECT FROM customer.application a WHERE
      (a.tenant_id,a.id,a.customer_id)=(NEW.tenant_id,NEW.application_id,NEW.customer_id)) THEN
    RAISE EXCEPTION 'case application unavailable' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER bind_application BEFORE INSERT OR UPDATE ON aml.case_file
  FOR EACH ROW EXECUTE FUNCTION aml.bind_application();

LOCK TABLE aml.business_clearance IN ACCESS EXCLUSIVE MODE;
-- Service allocates count + 1. Never renumber or discard old decisions.
DO $$
BEGIN
  IF EXISTS (SELECT FROM aml.business_clearance GROUP BY tenant_id,application_id
             HAVING max(version) <> count(*)) THEN
    RAISE EXCEPTION 'inconsistent clearance history' USING ERRCODE='23514';
  END IF;
END $$;
ALTER TABLE aml.business_clearance
  DROP CONSTRAINT business_clearance_check,
  ADD CHECK (decision='expired' OR valid_until > decided_at),
  ADD UNIQUE (tenant_id,application_id,version);

ALTER TABLE aml.screening
  ADD COLUMN policy_version text,
  ADD COLUMN provider_ref text,
  ADD COLUMN restricted_identity_asset_id uuid,
  ADD COLUMN expires_at timestamptz,
  ADD FOREIGN KEY (tenant_id,restricted_identity_asset_id) REFERENCES core.object_asset(tenant_id,id),
  ADD COLUMN scope jsonb,
  ADD COLUMN reason_code text,
  ADD COLUMN manual_required boolean NOT NULL DEFAULT false,
  ADD CONSTRAINT m04_screening_scope_ck CHECK (scope IS NULL OR jsonb_typeof(scope)='array');

-- start_aml_screening creates the screening row before the provider has
-- accepted dispatch (provider/provider_request_id/list_version are not yet
-- known), but the baseline schema requires list_version NOT NULL and a
-- UNIQUE(tenant_id, provider, provider_request_id) that would collide across
-- concurrently pending rows (same tenant, provider='', provider_request_id='').
-- Relax list_version for the pending window and replace the baseline unique
-- constraint with a partial index that only applies once a real provider
-- request id has been assigned.
ALTER TABLE aml.screening ALTER COLUMN list_version DROP NOT NULL;
ALTER TABLE aml.screening DROP CONSTRAINT screening_tenant_id_provider_provider_request_id_key;
CREATE UNIQUE INDEX m04_screening_provider_request_uidx
  ON aml.screening (tenant_id, provider, provider_request_id)
  WHERE provider_request_id <> '';

-- OpenAPI AmlCase.screening_ids is an array (one case can accumulate more than
-- one possible/confirmed match); the baseline case_file keeps a single
-- screening_id FK as the triggering screening. This link table is the
-- additive, backward-compatible way to represent the full set without
-- dropping the baseline column.
CREATE TABLE aml.case_screening_link (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  case_id uuid NOT NULL,
  screening_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, case_id) REFERENCES aml.case_file(tenant_id, id),
  FOREIGN KEY (tenant_id, screening_id) REFERENCES aml.screening(tenant_id, id),
  CHECK (version > 0),
  UNIQUE (tenant_id, case_id, screening_id)
);

-- OpenAPI AmlCase.restricted_evidence_ids is an array; the baseline schema has
-- no case-level evidence set (only a per-case_action evidence_asset_id).
CREATE TABLE aml.case_evidence_link (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  case_id uuid NOT NULL,
  evidence_asset_id uuid NOT NULL,
  added_by uuid NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, case_id) REFERENCES aml.case_file(tenant_id, id),
  FOREIGN KEY (tenant_id, evidence_asset_id) REFERENCES core.object_asset(tenant_id, id),
  FOREIGN KEY (tenant_id, added_by) REFERENCES core.actor(tenant_id, id),
  CHECK (version > 0),
  UNIQUE (tenant_id, case_id, evidence_asset_id)
);

-- submit_aml_declaration has no backing table in the baseline catalog; the
-- declaration itself is customer evidence, not a clearance decision (see
-- UAT-M04-007). One declaration per application; resubmission (e.g. after
-- requires_information) is a version bump, not a new row.
CREATE TABLE aml.declaration_receipt (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  application_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  form_version text NOT NULL,
  declaration_consent_id uuid NOT NULL,
  restricted_answer_asset_id uuid NOT NULL,
  restricted_document_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  customer_signature_id uuid NOT NULL,
  received_at timestamptz NOT NULL,
  state text NOT NULL DEFAULT 'received',
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, application_id) REFERENCES customer.application(tenant_id, id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer(tenant_id, id),
  FOREIGN KEY (tenant_id, declaration_consent_id) REFERENCES customer.consent(tenant_id, id),
  FOREIGN KEY (tenant_id, restricted_answer_asset_id) REFERENCES core.object_asset(tenant_id, id),
  FOREIGN KEY (tenant_id, customer_signature_id) REFERENCES contract.customer_signature(tenant_id, id),
  CHECK (version > 0),
  CHECK (state IN ('received', 'requires_information')),
  CHECK (jsonb_typeof(restricted_document_ids) = 'array'),
  UNIQUE (tenant_id, application_id)
);

-- Internal audit access to a specific restricted case is always a scoped,
-- time-boxed grant (REQ-M04-010); it is never derived from aml_officer or
-- aml_supervisor role membership. No public operationId exists for this yet
-- (see contract-changes.md); the application service only exposes it as an
-- internal capability pending shared API registration.
CREATE TABLE aml.case_read_grant (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  case_id uuid NOT NULL,
  auditor_actor_id uuid NOT NULL,
  granted_by uuid NOT NULL,
  reason_code text NOT NULL,
  expires_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, case_id) REFERENCES aml.case_file(tenant_id, id),
  FOREIGN KEY (tenant_id, auditor_actor_id) REFERENCES core.actor(tenant_id, id),
  FOREIGN KEY (tenant_id, granted_by) REFERENCES core.actor(tenant_id, id),
  CHECK (version > 0),
  CHECK (length(reason_code) BETWEEN 1 AND 80),
  CHECK (expires_at > created_at)
);

DO $m04_rls$
DECLARE
  table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY['case_screening_link', 'case_evidence_link', 'declaration_receipt', 'case_read_grant']
  LOOP
    EXECUTE format('ALTER TABLE aml.%I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE aml.%I FORCE ROW LEVEL SECURITY', table_name);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON aml.%I TO longhao_m04 USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())',
      table_name
    );
  END LOOP;
END
$m04_rls$;

CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.case_screening_link
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.case_evidence_link
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER guard_row BEFORE UPDATE ON aml.declaration_receipt
FOR EACH ROW EXECUTE FUNCTION core.touch_version();
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.case_read_grant
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

COMMENT ON TABLE aml.case_screening_link IS 'M04 full screening_ids set for a case; aml.case_file.screening_id keeps the baseline single triggering screening.';
COMMENT ON TABLE aml.case_evidence_link IS 'M04 case-level restricted evidence set backing AmlCase.restricted_evidence_ids.';
COMMENT ON TABLE aml.declaration_receipt IS 'M04 customer/staff AML declaration evidence; never itself a business_clearance decision (UAT-M04-007).';
COMMENT ON TABLE aml.case_read_grant IS 'M04 scoped, time-boxed internal-audit read grant for a single restricted case; distinct from aml_officer/aml_supervisor role access.';
ALTER TABLE aml.screening DROP CONSTRAINT screening_status_check;
ALTER TABLE aml.screening ADD CONSTRAINT m04_ux4_screening_status_ck
  CHECK (status IN ('pending', 'clear', 'possible_match', 'confirmed_match', 'error', 'identity_conflict', 'edd_required'));

-- A finance referral can arrive before any screening. It still points to the
-- original payment and application in the same tenant.
ALTER TABLE aml.case_file ALTER COLUMN screening_id DROP NOT NULL;
CREATE TABLE aml.case_payment_referral (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  case_id uuid NOT NULL,
  application_id uuid NOT NULL,
  original_payment_id uuid NOT NULL,
  policy_version text NOT NULL,
  referred_by uuid NOT NULL,
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, original_payment_id),
  FOREIGN KEY (tenant_id, case_id) REFERENCES aml.case_file (tenant_id, id),
  FOREIGN KEY (tenant_id, application_id) REFERENCES customer.application (tenant_id, id),
  FOREIGN KEY (tenant_id, original_payment_id) REFERENCES finance.payment (tenant_id, id),
  FOREIGN KEY (tenant_id, referred_by) REFERENCES core.actor (tenant_id, id),
  CHECK (length(policy_version) BETWEEN 1 AND 80)
);

ALTER TABLE aml.case_payment_referral ENABLE ROW LEVEL SECURITY;
ALTER TABLE aml.case_payment_referral FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON aml.case_payment_referral TO longhao_m04
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.case_payment_referral
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

-- Grant only the operations
-- M04 needs on the append-only referral, without granting cross-module access.
GRANT SELECT, INSERT ON aml.case_payment_referral TO longhao_m04;

CREATE TABLE aml.filing_revision (
  tenant_id uuid NOT NULL,
  case_id uuid NOT NULL,
  revision integer NOT NULL CHECK (revision > 0),
  case_version integer NOT NULL CHECK (case_version > 0),
  maker_id uuid NOT NULL,
  created_at timestamptz NOT NULL,
  content_asset_id uuid NOT NULL,
  document_sha256 char(64) NOT NULL CHECK (document_sha256 ~ '^[0-9a-f]{64}$'),
  evidence_count integer NOT NULL CHECK (evidence_count > 0),
  correction_of integer,
  original_receipt_id text,
  PRIMARY KEY (tenant_id, case_id, revision),
  UNIQUE (tenant_id, case_id, revision, maker_id, document_sha256),
  UNIQUE (tenant_id, case_id, revision, evidence_count),
  FOREIGN KEY (tenant_id, case_id) REFERENCES aml.case_file (tenant_id, id),
  FOREIGN KEY (tenant_id, maker_id) REFERENCES core.actor (tenant_id, id),
  FOREIGN KEY (tenant_id, content_asset_id) REFERENCES core.object_asset (tenant_id, id),
  CHECK ((correction_of IS NULL) = (original_receipt_id IS NULL)),
  CHECK (correction_of < revision)
);

-- Require the last position at commit, and every predecessor down to 1.
-- A fixed upper bound prevents adding more evidence after sealing the draft.
CREATE TABLE aml.filing_evidence (
  tenant_id uuid NOT NULL,
  case_id uuid NOT NULL,
  revision integer NOT NULL,
  position integer NOT NULL CHECK (position BETWEEN 1 AND evidence_count),
  evidence_count integer NOT NULL,
  previous_position integer GENERATED ALWAYS AS (nullif(position, 1) - 1) STORED,
  asset_id uuid NOT NULL,
  object_version text NOT NULL CHECK (btrim(object_version) <> ''),
  sha256 char(64) NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  PRIMARY KEY (tenant_id, case_id, revision, position),
  UNIQUE (tenant_id, case_id, revision, asset_id),
  FOREIGN KEY (tenant_id, case_id, revision, evidence_count)
    REFERENCES aml.filing_revision (tenant_id, case_id, revision, evidence_count),
  FOREIGN KEY (tenant_id, case_id, revision, previous_position)
    REFERENCES aml.filing_evidence (tenant_id, case_id, revision, position),
  FOREIGN KEY (tenant_id, case_id, asset_id)
    REFERENCES aml.case_evidence_link (tenant_id, case_id, evidence_asset_id),
  FOREIGN KEY (tenant_id, asset_id) REFERENCES core.object_asset (tenant_id, id)
);

ALTER TABLE aml.filing_revision ADD CONSTRAINT filing_last_evidence
  FOREIGN KEY (tenant_id, case_id, revision, evidence_count)
  REFERENCES aml.filing_evidence (tenant_id, case_id, revision, position)
  DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE aml.filing_decision (
  tenant_id uuid NOT NULL,
  case_id uuid NOT NULL,
  revision integer NOT NULL,
  maker_id uuid NOT NULL,
  document_sha256 char(64) NOT NULL CHECK (document_sha256 ~ '^[0-9a-f]{64}$'),
  reviewer_id uuid NOT NULL CHECK (reviewer_id <> maker_id),
  qualification_asset_id uuid NOT NULL,
  reason_asset_id uuid NOT NULL,
  decision text NOT NULL CHECK (decision IN ('approve', 'return')),
  decided_at timestamptz NOT NULL,
  case_version integer NOT NULL CHECK (case_version > 0),
  decision_sha256 char(64) NOT NULL CHECK (decision_sha256 ~ '^[0-9a-f]{64}$'),
  PRIMARY KEY (tenant_id, case_id, revision),
  UNIQUE (tenant_id, case_id, revision, decision, decision_sha256, case_version),
  FOREIGN KEY (tenant_id, case_id, revision, maker_id, document_sha256)
    REFERENCES aml.filing_revision (tenant_id, case_id, revision, maker_id, document_sha256),
  FOREIGN KEY (tenant_id, reviewer_id) REFERENCES core.actor (tenant_id, id),
  FOREIGN KEY (tenant_id, qualification_asset_id) REFERENCES core.object_asset (tenant_id, id),
  FOREIGN KEY (tenant_id, reason_asset_id) REFERENCES core.object_asset (tenant_id, id)
);

CREATE TABLE aml.filing_intent (
  tenant_id uuid NOT NULL,
  submission_id uuid NOT NULL,
  case_id uuid NOT NULL,
  revision integer NOT NULL,
  provider text NOT NULL CHECK (btrim(provider) <> ''),
  approval_sha256 char(64) NOT NULL CHECK (approval_sha256 ~ '^[0-9a-f]{64}$'),
  decision text NOT NULL DEFAULT 'approve' CHECK (decision = 'approve'),
  submitted_by uuid NOT NULL,
  submitted_at timestamptz NOT NULL,
  original_case_version integer NOT NULL CHECK (original_case_version > 0),
  case_version integer NOT NULL CHECK (case_version = original_case_version + 1),
  operation text NOT NULL DEFAULT 'command_aml_filing' CHECK (operation = 'command_aml_filing'),
  key_sha256 char(64) NOT NULL CHECK (key_sha256 ~ '^[0-9a-f]{64}$'),
  request_sha256 char(64) NOT NULL CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
  PRIMARY KEY (tenant_id, submission_id),
  UNIQUE (tenant_id, case_id, revision),
  UNIQUE (tenant_id, submitted_by, operation, key_sha256),
  UNIQUE (tenant_id, submission_id, case_id, revision, provider, approval_sha256),
  FOREIGN KEY (tenant_id, submitted_by) REFERENCES core.actor (tenant_id, id),
  FOREIGN KEY (tenant_id, case_id, revision, decision, approval_sha256, original_case_version)
    REFERENCES aml.filing_decision (tenant_id, case_id, revision, decision, decision_sha256, case_version)
);

CREATE TABLE aml.filing_receipt (
  tenant_id uuid NOT NULL,
  submission_id uuid NOT NULL,
  case_id uuid NOT NULL,
  revision integer NOT NULL,
  provider text NOT NULL CHECK (btrim(provider) <> ''),
  approval_sha256 char(64) NOT NULL CHECK (approval_sha256 ~ '^[0-9a-f]{64}$'),
  receipt_id text NOT NULL CHECK (btrim(receipt_id) <> ''),
  outcome text NOT NULL CHECK (outcome IN ('accepted', 'correction_required')),
  received_at timestamptz NOT NULL,
  case_version integer NOT NULL CHECK (case_version > 0),
  receipt_asset_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, submission_id),
  UNIQUE (tenant_id, provider, receipt_id),
  UNIQUE (tenant_id, case_id, revision, receipt_id),
  FOREIGN KEY (tenant_id, receipt_asset_id) REFERENCES core.object_asset (tenant_id, id),
  FOREIGN KEY (tenant_id, submission_id, case_id, revision, provider, approval_sha256)
    REFERENCES aml.filing_intent (tenant_id, submission_id, case_id, revision, provider, approval_sha256)
);

ALTER TABLE aml.filing_revision ADD CONSTRAINT filing_correction_source
  FOREIGN KEY (tenant_id, case_id, correction_of, original_receipt_id)
  REFERENCES aml.filing_receipt (tenant_id, case_id, revision, receipt_id);

-- Invoker rights. Core assets are append-only under 0002. Check metadata at insert.
CREATE FUNCTION aml.check_filing_asset() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  asset_column text;
  asset core.object_asset%ROWTYPE;
BEGIN
  FOREACH asset_column IN ARRAY TG_ARGV LOOP
    SELECT * INTO asset FROM core.object_asset
      WHERE tenant_id = NEW.tenant_id AND id = (to_jsonb(NEW) ->> asset_column)::uuid
        AND classification = 'restricted_aml' AND btrim(key_ref) <> '';
    IF NOT FOUND THEN
      RAISE EXCEPTION 'restricted original required' USING ERRCODE = '23514';
    END IF;
    IF TG_TABLE_NAME = 'filing_evidence' THEN
      IF NEW.object_version <> asset.object_version OR NEW.sha256 <> asset.sha256 THEN
        RAISE EXCEPTION 'evidence mismatch' USING ERRCODE = '23514';
      END IF;
    END IF;
  END LOOP;
  RETURN NEW;
END $$;

CREATE TRIGGER check_asset BEFORE INSERT ON aml.filing_revision
  FOR EACH ROW EXECUTE FUNCTION aml.check_filing_asset('content_asset_id');
CREATE TRIGGER check_asset BEFORE INSERT ON aml.filing_evidence
  FOR EACH ROW EXECUTE FUNCTION aml.check_filing_asset('asset_id');
CREATE TRIGGER check_asset BEFORE INSERT ON aml.filing_decision
  FOR EACH ROW EXECUTE FUNCTION aml.check_filing_asset('qualification_asset_id', 'reason_asset_id');
CREATE TRIGGER check_asset BEFORE INSERT ON aml.filing_receipt
  FOR EACH ROW EXECUTE FUNCTION aml.check_filing_asset('receipt_asset_id');

ALTER TABLE aml.filing_revision ENABLE ROW LEVEL SECURITY;
ALTER TABLE aml.filing_revision FORCE ROW LEVEL SECURITY;
CREATE POLICY filing_m04 ON aml.filing_revision TO longhao_m04
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.filing_revision
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

ALTER TABLE aml.filing_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE aml.filing_evidence FORCE ROW LEVEL SECURITY;
CREATE POLICY filing_m04 ON aml.filing_evidence TO longhao_m04
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.filing_evidence
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

ALTER TABLE aml.filing_decision ENABLE ROW LEVEL SECURITY;
ALTER TABLE aml.filing_decision FORCE ROW LEVEL SECURITY;
CREATE POLICY filing_m04 ON aml.filing_decision TO longhao_m04
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.filing_decision
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

ALTER TABLE aml.filing_intent ENABLE ROW LEVEL SECURITY;
ALTER TABLE aml.filing_intent FORCE ROW LEVEL SECURITY;
CREATE POLICY filing_m04 ON aml.filing_intent TO longhao_m04
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.filing_intent
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

ALTER TABLE aml.filing_receipt ENABLE ROW LEVEL SECURITY;
ALTER TABLE aml.filing_receipt FORCE ROW LEVEL SECURITY;
CREATE POLICY filing_m04 ON aml.filing_receipt TO longhao_m04
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.filing_receipt
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

CREATE TABLE aml.automation_run (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  case_id uuid NOT NULL,
  capability text NOT NULL CHECK (capability='aml_case_summary'),
  model_version text NOT NULL,
  prompt_version text NOT NULL,
  ruleset_version text NOT NULL,
  source_refs jsonb NOT NULL CHECK (jsonb_typeof(source_refs)='array'),
  input_sha256 char(64) NOT NULL CHECK (input_sha256 ~ '^[0-9a-f]{64}$'),
  draft_asset_id uuid NOT NULL,
  status text NOT NULL CHECK (status='untrusted_draft'),
  created_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id,id),
  FOREIGN KEY (tenant_id,case_id) REFERENCES aml.case_file(tenant_id,id),
  FOREIGN KEY (tenant_id,draft_asset_id) REFERENCES core.object_asset(tenant_id,id)
);
ALTER TABLE aml.automation_run ENABLE ROW LEVEL SECURITY;
ALTER TABLE aml.automation_run FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON aml.automation_run TO longhao_m04
  USING (tenant_id=core.current_tenant_id()) WITH CHECK (tenant_id=core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.automation_run
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER check_asset BEFORE INSERT ON aml.automation_run
  FOR EACH ROW EXECUTE FUNCTION aml.check_filing_asset('draft_asset_id');
CREATE TRIGGER check_identity BEFORE INSERT OR UPDATE OF restricted_identity_asset_id ON aml.screening
  FOR EACH ROW WHEN (NEW.restricted_identity_asset_id IS NOT NULL)
  EXECUTE FUNCTION aml.check_filing_asset('restricted_identity_asset_id');

-- Only M04 event pointers and digests are readable. No SELECT on core.audit_event.
CREATE TABLE aml.audit_link (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  position bigint NOT NULL CHECK (position > 0),
  event_hash char(64) NOT NULL CHECK (event_hash ~ '^[0-9a-f]{64}$'),
  PRIMARY KEY (tenant_id,id),
  UNIQUE (tenant_id,position),
  FOREIGN KEY (tenant_id,id) REFERENCES core.audit_event(tenant_id,id)
);
ALTER TABLE aml.audit_link ENABLE ROW LEVEL SECURITY;
ALTER TABLE aml.audit_link FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON aml.audit_link TO longhao_m04
  USING (tenant_id=core.current_tenant_id()) WITH CHECK (tenant_id=core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.audit_link
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

GRANT SELECT,INSERT ON aml.case_screening_link,aml.case_evidence_link,aml.case_read_grant,
  aml.filing_revision,aml.filing_evidence,aml.filing_decision,aml.filing_intent,aml.filing_receipt,
  aml.automation_run,aml.audit_link TO longhao_m04;
GRANT SELECT,INSERT,UPDATE ON aml.declaration_receipt TO longhao_m04;
-- A gap is a preservation flag, never a reconstructed decision or receipt.
CREATE VIEW aml.history_gap WITH (security_invoker=true) AS
  SELECT tenant_id,id,'missing_application' AS reason FROM aml.case_file WHERE application_id IS NULL
  UNION ALL SELECT tenant_id,id,'missing_action_original' FROM aml.case_action
    WHERE restricted_detail_ciphertext IS NULL
  UNION ALL SELECT tenant_id,id,'missing_screening_context' FROM aml.screening
    WHERE policy_version IS NULL OR restricted_identity_asset_id IS NULL OR scope IS NULL
  UNION ALL SELECT tenant_id,id,'missing_receipt_original' FROM aml.case_action a
    WHERE action_code='record_filing_reference';
GRANT SELECT ON aml.history_gap TO longhao_m04;
COMMIT;
