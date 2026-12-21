-- M14 / UX5-LEDGER W03, W05. Apply once after 0007; 0008 is a sibling migration
-- owned elsewhere and finance.payable has no dependency on it.
-- The application supplies the canonical payable_id. No payment authority.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';

-- Both proposal generations used this table. Refuse even an empty overlay;
-- never infer ownership or silently attach an empty ledger alongside existing evidence.
DO $$
BEGIN
    IF to_regclass('internal_audit.sample_lock') IS NULL OR to_regclass('finance.payable') IS NOT NULL THEN
        RAISE EXCEPTION '0009 requires a clean 0007 baseline without finance.payable'
            USING ERRCODE = '55000';
    END IF;
END $$;

CREATE TABLE finance.payable (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL,
    voucher_id uuid NOT NULL,
    supplier_id uuid NOT NULL,
    created_by uuid NOT NULL,
    purpose text NOT NULL CHECK (length(purpose) BETWEEN 1 AND 240 AND purpose !~ '^[[:space:]]|[[:space:]]$'),
    simulation_only boolean NOT NULL DEFAULT true CHECK (simulation_only),
    payment_status text NOT NULL DEFAULT 'not_initiated' CHECK (payment_status = 'not_initiated'),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, voucher_id),
    FOREIGN KEY (tenant_id, created_by) REFERENCES core.actor (tenant_id, id)
);
CREATE INDEX ix_payable_maker ON finance.payable (tenant_id, created_by);
CREATE TRIGGER fixed_original BEFORE UPDATE ON finance.payable
    FOR EACH ROW EXECUTE FUNCTION core.guard_fixed_record('{}');
CREATE TRIGGER guard_row BEFORE UPDATE ON finance.payable
    FOR EACH ROW EXECUTE FUNCTION core.touch_version();

-- Keep the original decimal strings ("1" and "1.00" are different evidence).
-- Validate before relying on any numeric(20,6) projection for control totals.
CREATE FUNCTION finance.payable_amount(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT jsonb_typeof(value) = 'string'
       AND (value #>> '{}') ~ '^(0|[1-9][0-9]{0,13})(\.[0-9]{1,6})?$'
$$;
CREATE FUNCTION finance.payable_code(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT jsonb_typeof(value) = 'string'
       AND (value #>> '{}') COLLATE "C" ~ '^[A-Za-z0-9._:-]{1,80}$'
$$;

-- One immutable revision per successful command, including the initial draft.
-- Only the head advances. A missing revision prevents commit.
CREATE TABLE finance.payable_history (
    tenant_id uuid NOT NULL,
    payable_id uuid NOT NULL,
    version bigint NOT NULL CHECK (version > 0),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL CHECK (status IN ('draft','verified','submitted','approved')),
    voucher jsonb NOT NULL,
    acceptance jsonb,
    policy jsonb,
    submitted_by uuid,
    approved_by uuid,
    voucher_version bigint GENERATED ALWAYS AS ((voucher->>'version')::bigint) STORED NOT NULL,
    supplier_version bigint GENERATED ALWAYS AS ((voucher->>'supplier_version')::bigint) STORED NOT NULL,
    acceptance_id uuid GENERATED ALWAYS AS ((acceptance->>'acceptance_id')::uuid) STORED,
    acceptance_version bigint GENERATED ALWAYS AS ((acceptance->>'version')::bigint) STORED,
    currency text GENERATED ALWAYS AS (voucher #>> '{gross,currency}') STORED NOT NULL,
    gross_amount numeric(20,6) GENERATED ALWAYS AS ((voucher #>> '{gross,amount}')::numeric) STORED NOT NULL,
    untaxed_amount numeric(20,6) GENERATED ALWAYS AS ((voucher->>'untaxed_amount')::numeric) STORED NOT NULL,
    tax_amount numeric(20,6) GENERATED ALWAYS AS ((voucher->>'tax_amount')::numeric) STORED NOT NULL,
    PRIMARY KEY (tenant_id, payable_id, version),
    FOREIGN KEY (tenant_id, payable_id) REFERENCES finance.payable (tenant_id, id),
    FOREIGN KEY (tenant_id, submitted_by) REFERENCES core.actor (tenant_id, id),
    FOREIGN KEY (tenant_id, approved_by) REFERENCES core.actor (tenant_id, id),
    CHECK ((status = 'draft') = (version = 1)),
    CHECK ((status = 'draft') = (acceptance IS NULL)),
    CHECK ((status IN ('submitted','approved')) = (policy IS NOT NULL)),
    CHECK ((submitted_by IS NULL) = (policy IS NULL)),
    CHECK ((status = 'approved') = (approved_by IS NOT NULL)),
    CHECK (approved_by IS NULL OR approved_by <> submitted_by),

    -- Match Voucher.model_dump(mode='json'), including both nullable cost fields.
    -- IS TRUE closes CHECK's SQL NULL escape for missing fields.
    CONSTRAINT payable_voucher CHECK ((
        voucher_version > 0 AND supplier_version > 0
        AND voucher @> jsonb_build_object('tenant_id', tenant_id, 'version', voucher_version,
                                         'supplier_version', supplier_version)
        AND voucher - ARRAY['tenant_id','version','voucher_id','supplier_id','supplier_version',
            'gross','untaxed_amount','tax_amount','tax_code','period_start','period_end',
            'expense_category','cost_center','cost_driver','allocation_version',
            'budget_cleared','account_verified'] = '{}'::jsonb
        AND jsonb_typeof(voucher->'budget_cleared') = 'boolean'
        AND jsonb_typeof(voucher->'account_verified') = 'boolean'
        AND finance.payable_code(voucher->'tax_code')
        AND finance.payable_code(voucher->'expense_category')
        AND finance.payable_code(voucher->'cost_center')
        AND (voucher->'cost_driver' = 'null'::jsonb OR finance.payable_code(voucher->'cost_driver'))
        AND (voucher->'allocation_version' = 'null'::jsonb OR
             (jsonb_typeof(voucher->'allocation_version') = 'number'
              AND (voucher->>'allocation_version')::bigint > 0))
        AND voucher->>'period_start' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
        AND voucher->>'period_end' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
        AND (voucher->>'period_start')::date <= (voucher->>'period_end')::date
        AND currency COLLATE "C" ~ '^[A-Z]{3}$'
        AND (voucher->'gross') - ARRAY['currency','amount'] = '{}'::jsonb
        AND finance.payable_amount(voucher #> '{gross,amount}')
        AND finance.payable_amount(voucher->'untaxed_amount')
        AND finance.payable_amount(voucher->'tax_amount')
        AND gross_amount > 0 AND gross_amount = untaxed_amount + tax_amount
    ) IS TRUE),
    CONSTRAINT payable_acceptance CHECK (acceptance IS NULL OR (
        acceptance_id IS NOT NULL AND acceptance_version > 0
        AND acceptance = jsonb_build_object(
            'tenant_id', tenant_id, 'acceptance_id', acceptance_id, 'version', acceptance_version,
            'voucher_id', voucher->'voucher_id', 'voucher_version', voucher_version,
            'supplier_id', voucher->'supplier_id', 'accepted', true)
    ) IS TRUE),
    CONSTRAINT payable_trial_policy CHECK (policy IS NULL OR (
        voucher @> '{"budget_cleared":true,"account_verified":true}'
        AND policy @> jsonb_build_object('tenant_id', tenant_id, 'tax_code', voucher->'tax_code')
        AND policy - ARRAY['tenant_id','approval_version','ceiling','tax_version','tax_code','tax_rate'] = '{}'::jsonb
        AND finance.payable_code(policy->'approval_version')
        AND finance.payable_code(policy->'tax_version')
        AND (policy->'ceiling') - ARRAY['currency','amount'] = '{}'::jsonb
        AND policy #>> '{ceiling,currency}' = currency
        AND finance.payable_amount(policy #> '{ceiling,amount}')
        AND (policy #>> '{ceiling,amount}')::numeric >= gross_amount
        AND jsonb_typeof(policy->'tax_rate') = 'string'
        AND policy->>'tax_rate' ~ '^(0(\.[0-9]{1,6})?|1(\.0{1,6})?)$'
        AND untaxed_amount * (policy->>'tax_rate')::numeric = tax_amount
    ) IS TRUE)
);
CREATE INDEX ix_payable_submission ON finance.payable_history (tenant_id, submitted_by);
CREATE INDEX ix_payable_approval ON finance.payable_history (tenant_id, approved_by);
ALTER TABLE finance.payable ADD CONSTRAINT payable_current_revision
    FOREIGN KEY (tenant_id, id, version) REFERENCES finance.payable_history (tenant_id, payable_id, version)
    DEFERRABLE INITIALLY DEFERRED;
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON finance.payable_history
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

-- Invoker rights. The server still owns identity, source freshness, RBAC and CAS.
CREATE FUNCTION finance.guard_payable_revision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    head finance.payable%ROWTYPE;
    prior finance.payable_history%ROWTYPE;
    acting_id uuid;
    required_role text;
BEGIN
    SELECT * INTO head FROM finance.payable
      WHERE (tenant_id,id,version) = (NEW.tenant_id,NEW.payable_id,NEW.version);
    IF NOT FOUND OR NOT (NEW.voucher @> jsonb_build_object(
            'voucher_id', head.voucher_id, 'supplier_id', head.supplier_id)) THEN
        RAISE EXCEPTION 'payable original or head mismatch' USING ERRCODE='23514';
    END IF;
    IF NEW.submitted_by IS NOT NULL AND NEW.submitted_by <> head.created_by THEN
        RAISE EXCEPTION 'original maker required' USING ERRCODE='23514';
    END IF;
    acting_id := coalesce(NEW.approved_by, head.created_by);
    required_role := CASE WHEN NEW.status='approved' THEN 'finance_checker' ELSE 'finance_operator' END;
    PERFORM core.require_enabled_human(NEW.tenant_id, acting_id);
    IF NOT EXISTS (SELECT 1 FROM core.actor WHERE tenant_id=NEW.tenant_id AND id=acting_id
                   AND role_codes @> jsonb_build_array(required_role)) THEN
        RAISE EXCEPTION 'missing payable role' USING ERRCODE='23514';
    END IF;
    IF NEW.version = 1 THEN RETURN NEW; END IF;

    SELECT * INTO prior FROM finance.payable_history
      WHERE (tenant_id,payable_id,version) = (NEW.tenant_id,NEW.payable_id,NEW.version-1);
    IF NOT FOUND OR prior.status='approved'
       OR (NEW.status='submitted' AND prior.status<>'verified')
       OR (NEW.status='approved' AND prior.status<>'submitted') THEN
        RAISE EXCEPTION 'invalid payable predecessor' USING ERRCODE='23514';
    END IF;
    IF NEW.status='verified' THEN
        IF NEW.voucher_version < prior.voucher_version
           OR (NEW.voucher_version = prior.voucher_version AND NEW.voucher <> prior.voucher)
           OR (NEW.acceptance_id = prior.acceptance_id AND (
               NEW.acceptance_version < prior.acceptance_version OR
               (NEW.acceptance_version = prior.acceptance_version AND NEW.acceptance <> prior.acceptance))) THEN
            RAISE EXCEPTION 'stale or conflicting evidence' USING ERRCODE='23514';
        END IF;
    ELSIF NEW.voucher <> prior.voucher OR NEW.acceptance IS DISTINCT FROM prior.acceptance
          OR (NEW.status='approved' AND NEW.policy IS DISTINCT FROM prior.policy) THEN
        RAISE EXCEPTION 'submitted evidence changed' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER check_revision AFTER INSERT ON finance.payable_history
    FOR EACH ROW EXECUTE FUNCTION finance.guard_payable_revision();

ALTER TABLE finance.payable ENABLE ROW LEVEL SECURITY;
ALTER TABLE finance.payable FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON finance.payable TO longhao_m14
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
ALTER TABLE finance.payable_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE finance.payable_history FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON finance.payable_history TO longhao_m14
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
GRANT SELECT, INSERT (tenant_id,id,voucher_id,supplier_id,created_by,purpose), UPDATE (updated_at)
    ON finance.payable TO longhao_m14;
GRANT SELECT, INSERT (tenant_id,payable_id,version,status,voucher,acceptance,policy,submitted_by,approved_by)
    ON finance.payable_history TO longhao_m14;

COMMIT;
