-- Proposal for the data steward. Workspace, versioned consent and attestation
-- belong to M02. M05/M08/M09 references are consumed through read interfaces.
CREATE TABLE contract.member_portfolio_workspace (
  tenant_id uuid NOT NULL,
  contract_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  member_portfolio_ref uuid,
  advisor_id uuid,
  current_analysis_grant_id uuid,
  profile_version integer,
  source_snapshot jsonb,
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, contract_id),
  UNIQUE (tenant_id, member_portfolio_ref),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.contract (tenant_id, id),
  FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id),
  FOREIGN KEY (tenant_id, advisor_id) REFERENCES core.actor (tenant_id, id),
  CHECK (profile_version IS NULL OR profile_version > 0),
  CHECK (source_snapshot IS NULL OR jsonb_typeof(source_snapshot) = 'object')
);

CREATE TABLE contract.member_portfolio_authorization (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  contract_id uuid NOT NULL,
  member_actor_id uuid NOT NULL,
  authorization_version integer NOT NULL CHECK (authorization_version > 0),
  analysis_grant_id uuid,
  profile_version integer,
  policy_version text NOT NULL,
  policy_sha256 text NOT NULL CHECK (policy_sha256 ~ '^[a-f0-9]{64}$'),
  scopes text[] NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, contract_id, authorization_version),
  UNIQUE (tenant_id, contract_id, id),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.member_portfolio_workspace (tenant_id, contract_id),
  FOREIGN KEY (tenant_id, member_actor_id) REFERENCES core.actor (tenant_id, id),
  CHECK (scopes <@ ARRAY['member_portfolio_analysis', 'member_execution_reporting']),
  CHECK (cardinality(scopes) = 0 OR ('member_portfolio_analysis' = ANY(scopes) AND analysis_grant_id IS NOT NULL)),
  CHECK (profile_version IS NULL OR profile_version > 0)
);

CREATE TABLE contract.member_portfolio_source_revision (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  contract_id uuid NOT NULL,
  advisor_id uuid NOT NULL,
  analysis_grant_id uuid NOT NULL,
  profile_version integer NOT NULL CHECK (profile_version > 0),
  snapshot jsonb NOT NULL CHECK (jsonb_typeof(snapshot) = 'object'),
  bound_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.member_portfolio_workspace (tenant_id, contract_id),
  FOREIGN KEY (tenant_id, advisor_id) REFERENCES core.actor (tenant_id, id)
);

CREATE TABLE contract.member_portfolio_adoption_report (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  contract_id uuid NOT NULL,
  authorization_id uuid NOT NULL,
  member_actor_id uuid NOT NULL,
  decision_ref uuid NOT NULL,
  publication_ref uuid NOT NULL,
  report_version_ref uuid NOT NULL,
  research_kind text NOT NULL CHECK (research_kind IN ('shared', 'supplemental')),
  adoption text NOT NULL CHECK (adoption IN ('adopted', 'not_adopted')),
  execution_evidence_id uuid,
  reported_executed_at timestamptz,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.member_portfolio_workspace (tenant_id, contract_id),
  FOREIGN KEY (tenant_id, contract_id, authorization_id) REFERENCES contract.member_portfolio_authorization (tenant_id, contract_id, id),
  FOREIGN KEY (tenant_id, member_actor_id) REFERENCES core.actor (tenant_id, id),
  CHECK ((execution_evidence_id IS NULL) = (reported_executed_at IS NULL)),
  CHECK (reported_executed_at IS NULL OR (adoption = 'adopted' AND reported_executed_at <= recorded_at))
);

CREATE INDEX member_portfolio_adoption_history
  ON contract.member_portfolio_adoption_report (tenant_id, contract_id, decision_ref, recorded_at);

DO $member_rls$
DECLARE
  relation text;
BEGIN
  FOREACH relation IN ARRAY ARRAY['member_portfolio_workspace', 'member_portfolio_authorization', 'member_portfolio_source_revision', 'member_portfolio_adoption_report']
  LOOP
    EXECUTE format('ALTER TABLE contract.%I ENABLE ROW LEVEL SECURITY', relation);
    EXECUTE format('ALTER TABLE contract.%I FORCE ROW LEVEL SECURITY', relation);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON contract.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())',
      relation
    );
  END LOOP;
END
$member_rls$;

CREATE TRIGGER guard_row BEFORE UPDATE ON contract.member_portfolio_workspace
  FOR EACH ROW EXECUTE FUNCTION core.touch_version();
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.member_portfolio_authorization
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.member_portfolio_source_revision
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.member_portfolio_adoption_report
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
