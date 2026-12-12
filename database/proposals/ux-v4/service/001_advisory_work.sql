-- Data steward proposal. Existing case, dispatch and timeline routes remain authoritative.
ALTER TABLE support.case_file
  ADD COLUMN advisory_service_origin text,
  ADD COLUMN advisory_contract_service_id uuid,
  ADD COLUMN advisory_consent_id uuid,
  ADD COLUMN opening_actor_id uuid,
  ADD COLUMN handoff_actor_id uuid,
  ADD COLUMN handoff_credential_ref text,
  ADD COLUMN prior_assignee_ids uuid[] NOT NULL DEFAULT '{}',
  ADD CONSTRAINT m13_advisory_origin_ck CHECK (
    advisory_service_origin IN ('contract_service', 'annual_review', 'professional_request', 'consented_event_followup')
  ),
  ADD FOREIGN KEY (tenant_id, advisory_contract_service_id) REFERENCES contract.contract_service (tenant_id, id),
  ADD FOREIGN KEY (tenant_id, advisory_consent_id) REFERENCES customer.consent (tenant_id, id),
  ADD FOREIGN KEY (tenant_id, opening_actor_id) REFERENCES core.actor (tenant_id, id),
  ADD FOREIGN KEY (tenant_id, handoff_actor_id) REFERENCES core.actor (tenant_id, id);

-- The original migration already has a scoped external-message uniqueness
-- guard. Keep an immutable fingerprint to distinguish replay from misrouting.
ALTER TABLE support.interaction
  ADD COLUMN inbound_payload_sha256 text CHECK (inbound_payload_sha256 ~ '^[a-f0-9]{64}$');

CREATE TABLE support.service_fulfillment (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  case_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  contract_service_id uuid NOT NULL,
  entitlement_id uuid NOT NULL,
  performed_by uuid NOT NULL,
  occurred_at timestamptz NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  minutes_spent integer NOT NULL CHECK (minutes_spent BETWEEN 1 AND 1440),
  outcome text NOT NULL CHECK (outcome IN ('research_explained', 'review_completed', 'request_addressed', 'follow_up_required')),
  outcome_summary text NOT NULL CHECK (length(trim(outcome_summary)) BETWEEN 1 AND 2000),
  publication_id uuid,
  report_version_id uuid,
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, case_id) REFERENCES support.case_file (tenant_id, id),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.contract (tenant_id, id),
  FOREIGN KEY (tenant_id, contract_service_id) REFERENCES contract.contract_service (tenant_id, id),
  FOREIGN KEY (tenant_id, entitlement_id) REFERENCES contract.entitlement (tenant_id, id),
  FOREIGN KEY (tenant_id, performed_by) REFERENCES core.actor (tenant_id, id),
  FOREIGN KEY (tenant_id, publication_id) REFERENCES publication.publication (tenant_id, id),
  FOREIGN KEY (tenant_id, report_version_id) REFERENCES report.report_version (tenant_id, id),
  CHECK (occurred_at <= recorded_at),
  CHECK ((publication_id IS NULL) = (report_version_id IS NULL)),
  CHECK (outcome <> 'research_explained' OR publication_id IS NOT NULL)
);

CREATE INDEX ix_service_fulfillment_case ON support.service_fulfillment (tenant_id, case_id, occurred_at, id);
ALTER TABLE support.service_fulfillment ENABLE ROW LEVEL SECURITY;
ALTER TABLE support.service_fulfillment FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON support.service_fulfillment
  USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON support.service_fulfillment
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
