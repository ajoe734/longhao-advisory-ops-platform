-- UX5-AML W04 proposal only, after 0001-0004 and M04/001. Run in one transaction.
-- No grants. Steward provisions restricted M04 access separately.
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
