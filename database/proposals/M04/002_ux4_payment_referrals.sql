-- M04 proposal. Apply after 001 with the shared data steward.
ALTER TABLE aml.screening DROP CONSTRAINT IF EXISTS screening_status_check;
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
CREATE POLICY tenant_isolation ON aml.case_payment_referral
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.case_payment_referral
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

-- This proposal follows the baseline role migration. Grant only the operations
-- M04 needs on the append-only referral, without granting cross-module access.
GRANT SELECT, INSERT ON aml.case_payment_referral TO longhao_m04;
