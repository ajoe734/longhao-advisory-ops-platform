-- UX5-MATCH steward proposal only.
-- Apply once after database/migrations/0001..0010 as migration owner.
-- Compatible with database/migrations/0001_domains.sql (does not rewrite contract.entitlement).
--
-- Problem: contract.entitlement.restriction_code is a single nullable text column,
-- whereas the Entitlement API exposes restriction_codes[] and M02 now distinguishes
-- automatic condition suspensions ('condition_not_met') from manual supervisor holds.
-- When both a condition suspension and a manual hold exist on the same entitlement,
-- production storage must preserve both reasons without overwriting either.
--
-- All trigger functions are SECURITY INVOKER and schema-qualified so they remain
-- safe under SET LOCAL search_path = pg_catalog.
BEGIN;

CREATE TABLE contract.entitlement_restriction (
    tenant_id uuid NOT NULL REFERENCES core.tenant (id),
    entitlement_id uuid NOT NULL,
    reason_code text NOT NULL CHECK (char_length(reason_code) BETWEEN 1 AND 80),
    source_kind text NOT NULL CHECK (source_kind IN ('condition', 'manual')),
    decision_id uuid NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, entitlement_id, reason_code),
    FOREIGN KEY (tenant_id, entitlement_id) REFERENCES contract.entitlement (tenant_id, id),
    FOREIGN KEY (tenant_id, decision_id) REFERENCES contract.entitlement_decision (tenant_id, id),
    CHECK ((source_kind = 'condition') = (reason_code = 'condition_not_met'))
);

COMMENT ON TABLE contract.entitlement_restriction IS '權益暫停原因與來源（condition / manual），避免單欄 restriction_code 覆蓋人工暫停。';
COMMENT ON COLUMN contract.entitlement_restriction.source_kind IS 'condition 僅限系統自動暫停（condition_not_met）；manual 為主管人工暫停，條件恢復不得自動解除。';

CREATE FUNCTION contract.guard_entitlement_restriction_source() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY INVOKER
AS $$
DECLARE
    v_policy text;
BEGIN
    SELECT d.policy_version
      INTO v_policy
      FROM contract.entitlement_decision AS d
     WHERE d.tenant_id = NEW.tenant_id
       AND d.id = NEW.decision_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'entitlement_decision not found for tenant' USING ERRCODE = '23503';
    END IF;

    IF NEW.source_kind = 'manual' AND v_policy <> 'manual_supervisor_action' THEN
        RAISE EXCEPTION 'manual restriction must reference a manual_supervisor_action decision' USING ERRCODE = '23514';
    END IF;

    IF NEW.source_kind = 'condition' AND v_policy = 'manual_supervisor_action' THEN
        RAISE EXCEPTION 'condition restriction cannot reference a manual_supervisor_action decision' USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_guard_entitlement_restriction_source
    BEFORE INSERT OR UPDATE ON contract.entitlement_restriction
    FOR EACH ROW
    EXECUTE FUNCTION contract.guard_entitlement_restriction_source();

ALTER TABLE contract.entitlement_restriction ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.entitlement_restriction FORCE ROW LEVEL SECURITY;

CREATE POLICY entitlement_restriction_tenant_isolation ON contract.entitlement_restriction
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);

GRANT SELECT, INSERT, DELETE ON contract.entitlement_restriction TO longhao_m02;

COMMIT;
