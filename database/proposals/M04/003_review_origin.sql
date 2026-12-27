-- M04 proposal for 0005+ databases (NOT a numbered formal migration).
-- Do not apply alongside a formal steward-allocated migration for this table.
-- Never infer review ancestry from timestamps or application-level clearances.
-- An explicit NULL parent_case_id denotes a root case.
-- An absent row means provenance is unknown (including pre-upgrade cases).
BEGIN;
SET LOCAL TIME ZONE 'UTC';
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';

DO $$
BEGIN
  IF pg_catalog.to_regclass('aml.case_payment_referral') IS NULL
     OR pg_catalog.to_regclass('aml.audit_link') IS NULL
     OR pg_catalog.to_regclass('aml.case_review_origin') IS NOT NULL THEN
    RAISE EXCEPTION '003_review_origin proposal requires a clean 0005+ baseline without aml.case_review_origin'
      USING ERRCODE = '55000';
  END IF;
END $$;

CREATE TABLE aml.case_review_origin (
  tenant_id uuid NOT NULL,
  case_id uuid NOT NULL,
  parent_case_id uuid,
  PRIMARY KEY (tenant_id, case_id),
  FOREIGN KEY (tenant_id, case_id) REFERENCES aml.case_file (tenant_id, id),
  -- Keep parent_case_id referencing aml.case_file (not aml.case_review_origin) so
  -- post-upgrade explicit reviews of pre-upgrade legacy cases remain expressible
  -- without inventing historical provenance rows for those legacy cases.
  FOREIGN KEY (tenant_id, parent_case_id) REFERENCES aml.case_file (tenant_id, id),
  CHECK (parent_case_id IS DISTINCT FROM case_id)
);

CREATE INDEX ix_aml_case_review_origin_parent_case_id
  ON aml.case_review_origin (tenant_id, parent_case_id)
  WHERE parent_case_id IS NOT NULL;

ALTER TABLE aml.case_review_origin ENABLE ROW LEVEL SECURITY;
ALTER TABLE aml.case_review_origin FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON aml.case_review_origin TO longhao_m04
  USING (tenant_id = core.current_tenant_id())
  WITH CHECK (tenant_id = core.current_tenant_id());

CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON aml.case_review_origin
  FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON aml.case_review_origin
  FOR EACH STATEMENT EXECUTE FUNCTION core.reject_evidence_mutation();

-- Validate same-(tenant, application, customer) binding and reject any cycle
-- (including 2-node, N-node, legacy back-edge, multi-row, and concurrent cycles).
-- Runs AFTER INSERT so RLS WITH CHECK (42501), CHECK (23514), PK (23505), and
-- composite FKs (23503) enforce in canonical PostgreSQL order first and all rows
-- inserted by a single multi-row statement are visible to the cycle check.
-- All writes require READ COMMITTED isolation (SQLSTATE 25000 otherwise),
-- matching apps/api/src/modules/aml_cft/postgres_repository.py:73, so
-- pg_advisory_xact_lock always precedes a fresh MVCC snapshot for the recursive
-- cycle check (preventing REPEATABLE READ stale-snapshot and mixed
-- SERIALIZABLE/READ COMMITTED concurrent cycles). SELECT reads remain
-- permitted under any isolation level.
CREATE FUNCTION aml.check_review_origin() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
  child_app_id uuid;
  child_customer_id uuid;
  parent_app_id uuid;
  parent_customer_id uuid;
BEGIN
  IF pg_catalog.lower(pg_catalog.current_setting('transaction_isolation')) <> 'read committed' THEN
    RAISE EXCEPTION 'aml.case_review_origin writes require READ COMMITTED isolation'
      USING ERRCODE = '25000';
  END IF;

  SELECT cf.application_id, cf.customer_id
    INTO child_app_id, child_customer_id
    FROM aml.case_file AS cf
   WHERE cf.tenant_id = NEW.tenant_id
     AND cf.id = NEW.case_id;
  IF NOT FOUND OR child_app_id IS NULL THEN
    RAISE EXCEPTION 'invalid review origin: child case requires bound application'
      USING ERRCODE = '23514';
  END IF;

  IF NEW.parent_case_id IS NULL THEN
    RETURN NULL;
  END IF;

  SELECT cf.application_id, cf.customer_id
    INTO parent_app_id, parent_customer_id
    FROM aml.case_file AS cf
   WHERE cf.tenant_id = NEW.tenant_id
     AND cf.id = NEW.parent_case_id;
  IF NOT FOUND
     OR parent_app_id IS NULL
     OR parent_app_id IS DISTINCT FROM child_app_id
     OR parent_customer_id IS DISTINCT FROM child_customer_id THEN
    RAISE EXCEPTION 'invalid review origin: parent must match tenant, application and customer'
      USING ERRCODE = '23514';
  END IF;

  -- Serialize concurrent origin writes within the same (tenant, application)
  -- using a dedicated namespace distinct from M04 tenant lock (seed 4).
  PERFORM pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(
      'aml.case_review_origin:' || NEW.tenant_id::text || ':' || child_app_id::text,
      17
    )
  );

  IF EXISTS (
    WITH RECURSIVE ancestry(node_id, visited) AS (
      SELECT NEW.parent_case_id, ARRAY[NEW.parent_case_id]
      UNION ALL
      SELECT o.parent_case_id, ancestry.visited || o.parent_case_id
        FROM ancestry
        JOIN aml.case_review_origin AS o
          ON o.tenant_id = NEW.tenant_id
         AND o.case_id = ancestry.node_id
       WHERE o.parent_case_id IS NOT NULL
         AND NOT (o.parent_case_id = ANY(ancestry.visited))
    )
    SELECT 1 FROM ancestry WHERE node_id = NEW.case_id
  ) THEN
    RAISE EXCEPTION 'cyclic review origin'
      USING ERRCODE = '23514';
  END IF;

  RETURN NULL;
END $$;

CREATE TRIGGER check_review_origin AFTER INSERT ON aml.case_review_origin
  FOR EACH ROW EXECUTE FUNCTION aml.check_review_origin();

REVOKE ALL ON aml.case_review_origin FROM PUBLIC;
GRANT SELECT, INSERT ON aml.case_review_origin TO longhao_m04;
REVOKE ALL ON FUNCTION aml.check_review_origin() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION aml.check_review_origin() TO longhao_m04;

COMMENT ON TABLE aml.case_review_origin IS
  'M04 private review provenance. Append in the same transaction as the case. Explicit NULL parent denotes root; missing row means unknown history. No restricted content.';
COMMENT ON COLUMN aml.case_review_origin.tenant_id IS
  'Tenant isolation key matching aml.case_file.tenant_id.';
COMMENT ON COLUMN aml.case_review_origin.case_id IS
  'Case whose provenance is recorded; unique per tenant.';
COMMENT ON COLUMN aml.case_review_origin.parent_case_id IS
  'Explicit parent case in the same tenant, application, and customer; NULL denotes an explicit root case.';
COMMIT;
