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
-- contract.entitlement_decision columns in 0001_domains.sql:
--   (tenant_id, id, version, created_at, updated_at, entitlement_id, from_status,
--    to_status, actor_id, reason_code, gate_snapshot, effective_at)
-- There is no policy_version column on contract.entitlement_decision; when
-- gate_snapshot contains 'policy_version', the guard trigger enforces agreement
-- with source_kind ('manual_supervisor_action' <-> 'manual').
--
-- All trigger functions are SECURITY INVOKER and schema-qualified so they remain
-- safe under SET LOCAL search_path = pg_catalog.
BEGIN;

CREATE TABLE contract.entitlement_restriction (
    tenant_id uuid NOT NULL REFERENCES core.tenant (id),
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    entitlement_id uuid NOT NULL,
    reason_code text NOT NULL CHECK (char_length(reason_code) BETWEEN 1 AND 80),
    source_kind text NOT NULL CHECK (source_kind IN ('condition', 'manual')),
    decision_id uuid NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    cleared_at timestamptz,
    cleared_decision_id uuid,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, entitlement_id) REFERENCES contract.entitlement (tenant_id, id),
    FOREIGN KEY (tenant_id, decision_id) REFERENCES contract.entitlement_decision (tenant_id, id),
    FOREIGN KEY (tenant_id, cleared_decision_id) REFERENCES contract.entitlement_decision (tenant_id, id),
    CHECK ((source_kind = 'condition') = (reason_code = 'condition_not_met')),
    CHECK ((cleared_at IS NULL) = (cleared_decision_id IS NULL))
);

CREATE UNIQUE INDEX uq_entitlement_restriction_active
    ON contract.entitlement_restriction (tenant_id, entitlement_id, reason_code)
    WHERE cleared_at IS NULL;

COMMENT ON TABLE contract.entitlement_restriction IS '權益暫停原因與來源（condition / manual），避免單欄 restriction_code 覆蓋人工暫停。';
COMMENT ON COLUMN contract.entitlement_restriction.source_kind IS 'condition 僅限系統自動暫停（condition_not_met）；manual 為主管人工暫停，條件恢復不得自動解除。';
COMMENT ON COLUMN contract.entitlement_restriction.cleared_at IS '解除時間；證據列不可刪除，解除時須記錄 cleared_decision_id。';
COMMENT ON COLUMN contract.entitlement_restriction.cleared_decision_id IS '解除該限制所依據的 contract.entitlement_decision，須屬同一 tenant 與 entitlement。';

CREATE FUNCTION contract.guard_entitlement_restriction_source() RETURNS trigger
    LANGUAGE plpgsql
    SECURITY INVOKER
AS $$
DECLARE
    v_decision contract.entitlement_decision%ROWTYPE;
    v_cleared contract.entitlement_decision%ROWTYPE;
    v_policy text;
    v_cleared_policy text;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.cleared_at IS NOT NULL OR NEW.cleared_decision_id IS NOT NULL THEN
            RAISE EXCEPTION 'new entitlement_restriction cannot start cleared' USING ERRCODE = '23514';
        END IF;

        SELECT *
          INTO v_decision
          FROM contract.entitlement_decision AS d
         WHERE d.tenant_id = NEW.tenant_id
           AND d.id = NEW.decision_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'entitlement_decision not found for tenant' USING ERRCODE = '23503';
        END IF;

        IF v_decision.entitlement_id <> NEW.entitlement_id THEN
            RAISE EXCEPTION 'entitlement_decision belongs to a different entitlement' USING ERRCODE = '23514';
        END IF;

        IF v_decision.to_status <> 'suspended' THEN
            RAISE EXCEPTION 'entitlement_restriction decision must transition to suspended' USING ERRCODE = '23514';
        END IF;

        IF v_decision.reason_code <> NEW.reason_code THEN
            RAISE EXCEPTION 'entitlement_restriction reason_code must match decision.reason_code' USING ERRCODE = '23514';
        END IF;

        IF v_decision.gate_snapshot ? 'policy_version' THEN
            v_policy := v_decision.gate_snapshot ->> 'policy_version';
            IF NEW.source_kind = 'manual' AND v_policy IS DISTINCT FROM 'manual_supervisor_action' THEN
                RAISE EXCEPTION 'manual restriction must reference a manual_supervisor_action decision' USING ERRCODE = '23514';
            END IF;
            IF NEW.source_kind = 'condition' AND v_policy = 'manual_supervisor_action' THEN
                RAISE EXCEPTION 'condition restriction cannot reference a manual_supervisor_action decision' USING ERRCODE = '23514';
            END IF;
        END IF;

        RETURN NULL;
    END IF;

    -- TG_OP = 'UPDATE': immutable evidence columns and single clear transition only.
    IF OLD.cleared_at IS NOT NULL THEN
        RAISE EXCEPTION 'cleared entitlement_restriction is immutable' USING ERRCODE = '23514';
    END IF;

    IF NEW.tenant_id <> OLD.tenant_id
       OR NEW.id <> OLD.id
       OR NEW.entitlement_id <> OLD.entitlement_id
       OR NEW.reason_code <> OLD.reason_code
       OR NEW.source_kind <> OLD.source_kind
       OR NEW.decision_id <> OLD.decision_id
       OR NEW.recorded_at <> OLD.recorded_at THEN
        RAISE EXCEPTION 'entitlement_restriction identity and source fields are immutable' USING ERRCODE = '23514';
    END IF;

    IF NEW.cleared_at IS NOT NULL THEN
        IF NEW.cleared_decision_id IS NULL THEN
            RAISE EXCEPTION 'clearing entitlement_restriction requires cleared_decision_id' USING ERRCODE = '23514';
        END IF;
        SELECT *
          INTO v_cleared
          FROM contract.entitlement_decision AS d
         WHERE d.tenant_id = NEW.tenant_id
           AND d.id = NEW.cleared_decision_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'clearing entitlement_decision not found for tenant' USING ERRCODE = '23503';
        END IF;

        IF v_cleared.entitlement_id <> NEW.entitlement_id THEN
            RAISE EXCEPTION 'clearing entitlement_decision belongs to a different entitlement' USING ERRCODE = '23514';
        END IF;

        IF OLD.source_kind = 'manual' AND v_cleared.gate_snapshot ? 'policy_version' THEN
            v_cleared_policy := v_cleared.gate_snapshot ->> 'policy_version';
            IF v_cleared_policy IS DISTINCT FROM 'manual_supervisor_action' THEN
                RAISE EXCEPTION 'manual restriction can only be cleared by a manual_supervisor_action decision' USING ERRCODE = '23514';
            END IF;
        END IF;
    END IF;

    RETURN NULL;
END;
$$;

CREATE TRIGGER trg_guard_entitlement_restriction_source
    AFTER INSERT OR UPDATE ON contract.entitlement_restriction
    FOR EACH ROW
    EXECUTE FUNCTION contract.guard_entitlement_restriction_source();

CREATE TRIGGER trg_reject_entitlement_restriction_delete
    BEFORE DELETE ON contract.entitlement_restriction
    FOR EACH ROW
    EXECUTE FUNCTION core.reject_evidence_mutation();

ALTER TABLE contract.entitlement_restriction ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.entitlement_restriction FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation ON contract.entitlement_restriction
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());

GRANT SELECT, INSERT, UPDATE ON contract.entitlement_restriction TO longhao_m02;
GRANT SELECT ON contract.entitlement_restriction TO longhao_audit;
GRANT EXECUTE ON FUNCTION contract.guard_entitlement_restriction_source() TO longhao_m02;

COMMIT;
