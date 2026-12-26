-- UX5-LEDGER steward proposal only. Apply after database/migrations/0009_payables.sql.
-- Payment batches (UC-15-C) and cost records (UC-15-E) of apps/api/src/modules/finance/.
-- Mapping and open decisions: spending-persistence-contract.md. No payment authority.
BEGIN;
SET LOCAL lock_timeout = '5s';

DO $$
BEGIN
  IF to_regclass('finance.payable_history') IS NULL OR to_regclass('finance.spending_record') IS NOT NULL THEN
    RAISE EXCEPTION 'requires 0009_payables and no earlier finance.spending_record' USING ERRCODE = '55000';
  END IF;
END $$;

-- ---- one head per record, one immutable revision per command -----------------
-- An asset request that was returned and a later allocation share the payable's
-- cost id, so the kind is part of the key.
CREATE TABLE finance.spending_record (
  tenant_id uuid NOT NULL REFERENCES core.tenant(id),
  kind text NOT NULL CHECK (kind IN ('payment_batch','cost_allocation','finance_budget','finance_asset','finance_deposit')),
  id uuid NOT NULL,
  version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (tenant_id, kind, id)
);
CREATE TRIGGER fixed_original BEFORE UPDATE ON finance.spending_record
FOR EACH ROW EXECUTE FUNCTION core.guard_fixed_record('{}');
CREATE TRIGGER guard_row BEFORE UPDATE ON finance.spending_record
FOR EACH ROW EXECUTE FUNCTION core.touch_version();

-- Amounts stay the original decimal strings, as in finance.payable_history.
CREATE TABLE finance.spending_revision (
  tenant_id uuid NOT NULL,
  kind text NOT NULL,
  record_id uuid NOT NULL,
  version bigint NOT NULL CHECK (version > 0),
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  recorded_by uuid NOT NULL,
  operation text NOT NULL,
  state jsonb NOT NULL,
  PRIMARY KEY (tenant_id, kind, record_id, version),
  FOREIGN KEY (tenant_id, kind, record_id) REFERENCES finance.spending_record(tenant_id, kind, id),
  FOREIGN KEY (tenant_id, recorded_by) REFERENCES core.actor(tenant_id, id),
  CONSTRAINT spending_simulation CHECK ((state @> '{"simulation_only":true}') IS TRUE),
  CONSTRAINT spending_status CHECK ((state ->> 'status' = ANY (CASE kind
    WHEN 'payment_batch' THEN ARRAY['review_pending','returned','released']
    WHEN 'cost_allocation' THEN ARRAY['review_pending','basis_missing','returned','approved']
    WHEN 'finance_budget' THEN ARRAY['review_pending','returned','active','change_pending']
    WHEN 'finance_asset' THEN ARRAY['review_pending','returned','active','change_pending','disposed']
    ELSE ARRAY['review_pending','returned','active','change_pending','refunded'] END)) IS TRUE),
  -- Whoever prepared something never decides it.
  CONSTRAINT spending_maker_checker CHECK ((
    coalesce(state ->> 'released_by' <> state ->> 'prepared_by', true)
    AND coalesce(state ->> 'approved_by' <> state ->> 'prepared_by', true)
    AND coalesce(state #>> '{method,approved_by}' <> state #>> '{method,prepared_by}', true)
    AND NOT jsonb_path_exists(state, '$.events[*] ? (@.decided_by == @.requested_by)')
  ) IS TRUE)
);
CREATE INDEX ix_spending_revision_actor ON finance.spending_revision (tenant_id, recorded_by);
ALTER TABLE finance.spending_record ADD CONSTRAINT spending_current_revision
  FOREIGN KEY (tenant_id, kind, id, version) REFERENCES finance.spending_revision(tenant_id, kind, record_id, version)
  DEFERRABLE INITIALLY DEFERRED;
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON finance.spending_revision
FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

CREATE FUNCTION finance.guard_spending_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM core.require_enabled_human(NEW.tenant_id, NEW.recorded_by);
  IF NOT EXISTS (SELECT 1 FROM core.actor WHERE tenant_id = NEW.tenant_id AND id = NEW.recorded_by
                 AND role_codes ?| ARRAY['finance_operator','finance_checker']) THEN
    RAISE EXCEPTION 'missing finance role' USING ERRCODE = '23514';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM finance.spending_record
                 WHERE (tenant_id, kind, id, version) = (NEW.tenant_id, NEW.kind, NEW.record_id, NEW.version)) THEN
    RAISE EXCEPTION 'spending head mismatch' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER check_revision AFTER INSERT ON finance.spending_revision
FOR EACH ROW EXECUTE FUNCTION finance.guard_spending_revision();

-- ---- one live instruction per payable ----------------------------------------
CREATE TABLE finance.payment_instruction (
  tenant_id uuid NOT NULL,
  instruction_key uuid NOT NULL,
  kind text NOT NULL DEFAULT 'payment_batch' CHECK (kind = 'payment_batch'),
  batch_id uuid NOT NULL,
  payable_id uuid NOT NULL,
  supplier_id uuid NOT NULL,
  supplier_version bigint NOT NULL CHECK (supplier_version > 0),
  masked_account text NOT NULL CHECK (masked_account ~ '^\*{2,}[0-9]{2,6}$'),
  amount numeric(20,6) NOT NULL CHECK (amount > 0),
  currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
  live boolean NOT NULL,
  status text NOT NULL CHECK (status IN ('pending','submitted','unknown','not_executed','confirmed','failed')),
  attempts integer NOT NULL CHECK (attempts >= 0),
  reference text,
  bank_line_ref text,
  settled_on date,
  PRIMARY KEY (tenant_id, instruction_key),
  UNIQUE (tenant_id, batch_id, payable_id),
  FOREIGN KEY (tenant_id, kind, batch_id) REFERENCES finance.spending_record(tenant_id, kind, id),
  FOREIGN KEY (tenant_id, payable_id) REFERENCES finance.payable(tenant_id, id),
  CHECK ((status = 'pending') = (attempts = 0)),
  -- Paid means the bank line is known.
  CHECK ((status = 'confirmed') = (bank_line_ref IS NOT NULL AND settled_on IS NOT NULL)),
  CHECK (status <> 'confirmed' OR reference IS NOT NULL),
  -- Only a returned batch or a definite failure lets go of the payable.
  CHECK (live = (status <> 'failed') OR (NOT live AND status = 'pending'))
);
CREATE UNIQUE INDEX ux_m14_payment_instruction_live ON finance.payment_instruction (tenant_id, payable_id) WHERE live;

CREATE FUNCTION finance.guard_payment_instruction() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE progress text[] := ARRAY['live','status','attempts','reference','bank_line_ref','settled_on'];
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'pending' OR NOT NEW.live THEN
      RAISE EXCEPTION 'a payment instruction starts pending' USING ERRCODE = '23514';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM finance.payable p JOIN finance.payable_history h
                   ON (h.tenant_id, h.payable_id, h.version) = (p.tenant_id, p.id, p.version)
                   WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.payable_id AND h.status = 'approved'
                     AND (h.gross_amount, h.currency) = (NEW.amount, NEW.currency) AND p.supplier_id = NEW.supplier_id) THEN
      RAISE EXCEPTION 'payment instruction does not match an approved payable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
  END IF;
  IF to_jsonb(NEW) - progress IS DISTINCT FROM to_jsonb(OLD) - progress OR (NEW.live AND NOT OLD.live) THEN
    RAISE EXCEPTION 'authorized payment instruction is fixed' USING ERRCODE = '23514';
  END IF;
  IF NEW.status = OLD.status THEN
    IF NEW.attempts <> OLD.attempts THEN
      RAISE EXCEPTION 'invalid payment attempt' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
  END IF;
  -- Sending again needs the rail's own statement that it never acted.
  IF NEW.attempts <> OLD.attempts + (NEW.status = 'submitted')::integer OR NOT (CASE OLD.status
       WHEN 'pending' THEN NEW.status = 'submitted'
       WHEN 'submitted' THEN NEW.status IN ('unknown','not_executed','confirmed','failed')
       WHEN 'unknown' THEN NEW.status IN ('not_executed','confirmed','failed')
       WHEN 'not_executed' THEN NEW.status IN ('submitted','unknown','confirmed','failed')
       ELSE false END) THEN
    RAISE EXCEPTION 'invalid payment transition % to %', OLD.status, NEW.status USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard_row BEFORE INSERT OR UPDATE ON finance.payment_instruction
FOR EACH ROW EXECUTE FUNCTION finance.guard_payment_instruction();

-- ---- one record carries a payable's cost --------------------------------------
CREATE TABLE finance.cost_claim (
  tenant_id uuid NOT NULL,
  payable_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('cost_allocation','finance_asset','finance_deposit')),
  record_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, payable_id),
  FOREIGN KEY (tenant_id, payable_id) REFERENCES finance.payable(tenant_id, id),
  FOREIGN KEY (tenant_id, kind, record_id) REFERENCES finance.spending_record(tenant_id, kind, id)
);
-- A returned first request holds nothing. Anything else keeps the cost where it is.
CREATE FUNCTION finance.guard_cost_claim() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.tenant_id, NEW.payable_id, NEW.record_id) IS DISTINCT FROM (OLD.tenant_id, OLD.payable_id, OLD.record_id)
     OR (NEW.kind <> OLD.kind AND NOT EXISTS (
       SELECT 1 FROM finance.spending_record r JOIN finance.spending_revision v
         ON (v.tenant_id, v.kind, v.record_id, v.version) = (r.tenant_id, r.kind, r.id, r.version)
       WHERE (r.tenant_id, r.kind, r.id) = (OLD.tenant_id, OLD.kind, OLD.record_id)
         AND v.state ->> 'status' = 'returned' AND v.state ->> 'effective' IS NULL)) THEN
    RAISE EXCEPTION 'this cost is already recorded' USING ERRCODE = '23505', CONSTRAINT = 'cost_claim_pkey';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard_row BEFORE UPDATE ON finance.cost_claim
FOR EACH ROW EXECUTE FUNCTION finance.guard_cost_claim();

-- ---- isolation and grants ------------------------------------------------------
DO $$
DECLARE table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY['spending_record','spending_revision','payment_instruction','cost_claim'] LOOP
    EXECUTE format('ALTER TABLE finance.%I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE finance.%I FORCE ROW LEVEL SECURITY', table_name);
    EXECUTE format('CREATE POLICY tenant_isolation ON finance.%I TO longhao_m14 '
      'USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())', table_name);
  END LOOP;
END $$;
GRANT SELECT, INSERT (tenant_id, kind, id), UPDATE (updated_at) ON finance.spending_record TO longhao_m14;
GRANT SELECT, INSERT (tenant_id, kind, record_id, version, recorded_by, operation, state)
  ON finance.spending_revision TO longhao_m14;
GRANT SELECT, INSERT, UPDATE (live, status, attempts, reference, bank_line_ref, settled_on)
  ON finance.payment_instruction TO longhao_m14;
GRANT SELECT, INSERT, UPDATE (kind) ON finance.cost_claim TO longhao_m14;
REVOKE ALL ON FUNCTION finance.guard_spending_revision(), finance.guard_payment_instruction(),
  finance.guard_cost_claim() FROM PUBLIC;
COMMIT;
