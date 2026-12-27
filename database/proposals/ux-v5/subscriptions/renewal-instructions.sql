-- M02 / UC-11 F-E04. Steward proposal only, once after 0001..0010.
-- Independent of subscription-persistence.sql. No implicit consent or backfill.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';
SET LOCAL search_path = pg_catalog;

-- The evidence itself stays in the controlled object store. The verified
-- document digest covers semantic terms, not the bytes in core.object_asset.
CREATE TABLE contract.renewal_instruction (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    evidence_id uuid NOT NULL,
    contract_id uuid NOT NULL,
    customer_id uuid NOT NULL,
    contract_version integer NOT NULL CHECK (contract_version > 1),
    contract_service_ids uuid[] NOT NULL,
    decision text NOT NULL CHECK (decision IN ('declined', 'authorized')),
    requested_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    actor_id uuid NOT NULL,
    document_sha256 char(64) NOT NULL CHECK (document_sha256 ~ '^[0-9a-f]{64}$'),
    receipt_id uuid NOT NULL,
    request_sha256 char(64) NOT NULL CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
    audit_id uuid NOT NULL,
    event_id uuid NOT NULL,
    response jsonb NOT NULL,
    PRIMARY KEY (tenant_id, evidence_id),
    UNIQUE (tenant_id, contract_id, contract_version),
    UNIQUE (tenant_id, receipt_id),
    UNIQUE (tenant_id, audit_id),
    UNIQUE (tenant_id, event_id),
    FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.contract (tenant_id, id),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor (tenant_id, id),
    FOREIGN KEY (tenant_id, evidence_id) REFERENCES core.object_asset (tenant_id, id),
    FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record (tenant_id, id),
    FOREIGN KEY (tenant_id, audit_id) REFERENCES core.audit_event (tenant_id, id),
    FOREIGN KEY (tenant_id, event_id) REFERENCES core.outbox (tenant_id, event_id),
    CHECK (array_ndims(contract_service_ids) = 1 AND cardinality(contract_service_ids) BETWEEN 1 AND 20),
    CHECK (isfinite(requested_at) AND isfinite(recorded_at) AND requested_at <= recorded_at),
    CHECK (jsonb_typeof(response) = 'object' AND response @> jsonb_build_object(
        'tenant_id', tenant_id, 'id', contract_id, 'customer_id', customer_id, 'version', contract_version))
);
CREATE INDEX ix_renewal_instruction_customer ON contract.renewal_instruction (tenant_id, customer_id);
CREATE INDEX ix_renewal_instruction_actor ON contract.renewal_instruction (tenant_id, actor_id);
COMMENT ON COLUMN contract.renewal_instruction.contract_version IS '命令成功後的契約版次。原件摘要綁定的是命令前一版。';
COMMENT ON COLUMN contract.renewal_instruction.response IS '限 M02 回放原 Contract 與 ETag 使用，不含原件。';

-- Do not add evidence identifiers to contract_service, which other modules read.
-- No matching notice means NULL even when the existing auto_renew flag is false.
CREATE VIEW contract.service_renewal_instruction WITH (security_invoker = true) AS
SELECT s.tenant_id, s.contract_id, s.id AS contract_service_id, s.auto_renew,
       latest.decision AS renewal_instruction, latest.contract_version, latest.evidence_id
FROM contract.contract_service s
LEFT JOIN LATERAL (
    SELECT r.decision, r.contract_version, r.evidence_id
    FROM contract.renewal_instruction r
    WHERE r.tenant_id = s.tenant_id AND r.contract_id = s.contract_id
      AND s.id = ANY (r.contract_service_ids)
    ORDER BY r.contract_version DESC LIMIT 1
) latest ON true;

-- The projection may change only to the latest recorded decision. This is
-- checked even when a caller attempts to set the flag outside the command.
CREATE FUNCTION contract.guard_service_renewal_flag() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    allowed boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.auto_renew THEN
            RAISE EXCEPTION 'new service periods start without authorization' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.auto_renew IS DISTINCT FROM OLD.auto_renew THEN
        SELECT v.renewal_instruction = 'authorized' INTO allowed
        FROM contract.service_renewal_instruction v
        WHERE v.tenant_id = NEW.tenant_id AND v.contract_id = NEW.contract_id AND v.contract_service_id = NEW.id;
        IF allowed IS DISTINCT FROM NEW.auto_renew THEN
            RAISE EXCEPTION 'renewal flag requires a matching instruction' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_renewal_flag BEFORE INSERT OR UPDATE OF auto_renew ON contract.contract_service
    FOR EACH ROW EXECUTE FUNCTION contract.guard_service_renewal_flag();

-- AFTER INSERT prevents side effects for a skipped conflicting insert. Parent
-- and service updates use the existing core.touch_version() triggers exactly once.
CREATE FUNCTION contract.apply_renewal_instruction() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    period_ids uuid[];
    period_end timestamptz;
    valid_period boolean;
    changed integer;
BEGIN
    IF NEW.tenant_id IS DISTINCT FROM core.current_tenant_id() THEN
        RAISE EXCEPTION 'tenant mismatch' USING ERRCODE = '42501';
    END IF;
    PERFORM core.require_enabled_human(NEW.tenant_id, NEW.actor_id);
    UPDATE contract.contract
       SET updated_at = clock_timestamp()
     WHERE tenant_id = NEW.tenant_id AND id = NEW.contract_id AND customer_id = NEW.customer_id
       AND status IN ('accepted', 'effective') AND version = NEW.contract_version - 1;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'contract status, customer or version changed' USING ERRCODE = '40001';
    END IF;

    -- One package can have multiple leaves in a single service chain.
    -- Every writer of a successor must take the same parent lock first.
    PERFORM 1 FROM contract.contract_service s
    WHERE s.tenant_id = NEW.tenant_id AND s.contract_id = NEW.contract_id ORDER BY s.id FOR UPDATE;
    SELECT array_agg(s.id ORDER BY s.id), min(s.ends_at),
           count(DISTINCT s.starts_at) = 1 AND count(DISTINCT s.ends_at) = 1
           AND max(s.created_at) <= NEW.requested_at
           AND bool_and((s.features_snapshot ->> 'billing_interval' IN ('month', 'year')) IS TRUE)
           AND (NEW.decision = 'declined' OR bool_and(NOT s.auto_renew))
    INTO period_ids, period_end, valid_period
    FROM contract.contract_service s
    WHERE s.tenant_id = NEW.tenant_id AND s.contract_id = NEW.contract_id
      AND NOT EXISTS (
          SELECT 1 FROM contract.contract_service child
          WHERE child.tenant_id = s.tenant_id AND child.contract_id = s.contract_id
            AND child.predecessor_service_id = s.id
      );
    IF valid_period IS NOT TRUE OR period_ids IS DISTINCT FROM NEW.contract_service_ids
       OR NEW.recorded_at >= period_end OR NEW.recorded_at > clock_timestamp() THEN
        RAISE EXCEPTION 'invalid or incomplete renewal period' USING ERRCODE = '23514';
    END IF;
    -- Local prerequisites only. The handler must still recheck current payment
    -- facts, package approval, activation capability and clearance before INSERT.
    IF NEW.decision = 'authorized' THEN
        PERFORM 1 FROM contract.entitlement e
        WHERE e.tenant_id = NEW.tenant_id AND e.contract_service_id = ANY (period_ids)
        ORDER BY e.id FOR UPDATE;
        IF EXISTS (
            SELECT 1 FROM contract.contract_service s
            WHERE s.tenant_id = NEW.tenant_id AND s.id = ANY (period_ids)
              AND NOT EXISTS (
                  SELECT 1 FROM contract.entitlement e
                  WHERE e.tenant_id = s.tenant_id AND e.contract_service_id = s.id
                    AND e.feature_code = s.service_code AND e.customer_id = NEW.customer_id
                    AND e.status = 'locked' AND e.payment_condition_ref IS NULL AND e.restriction_code IS NULL
              )
        ) THEN
            RAISE EXCEPTION 'service not eligible for authorization' USING ERRCODE = '23514';
        END IF;
    END IF;
    -- Filing order cannot turn an older customer request into a newer one.
    -- Equal customer timestamps are ordered by the contract version.
    IF NEW.requested_at < (
        SELECT max(prior.requested_at) FROM contract.renewal_instruction prior
        WHERE prior.tenant_id = NEW.tenant_id AND prior.contract_id = NEW.contract_id
          AND prior.contract_service_ids = period_ids AND prior.contract_version < NEW.contract_version
    ) THEN
        RAISE EXCEPTION 'request predates the latest accepted instruction' USING ERRCODE = '23514';
    END IF;
    IF (SELECT prior.decision FROM contract.renewal_instruction prior
        WHERE prior.tenant_id = NEW.tenant_id AND prior.contract_id = NEW.contract_id
          AND prior.contract_service_ids = period_ids AND prior.contract_version < NEW.contract_version
        ORDER BY prior.contract_version DESC LIMIT 1) = NEW.decision THEN
        RAISE EXCEPTION 'unchanged renewal instruction' USING ERRCODE = '23514';
    END IF;

    -- Check the completed receipt and the exact safe payload. The adapter
    -- verifies the canonical byte digest; jsonb::text has different whitespace.
    IF NOT EXISTS (
        SELECT 1 FROM core.idempotency_record r
        JOIN core.outbox o ON o.tenant_id = r.tenant_id AND o.event_id = NEW.event_id
        WHERE r.tenant_id = NEW.tenant_id AND r.id = NEW.receipt_id
          AND r.actor_id = NEW.actor_id AND r.operation = 'record_renewal_instruction'
          AND r.request_sha256 = NEW.request_sha256 AND r.response_status = 200 AND r.completed_at IS NOT NULL
          AND o.producer = 'M02' AND o.event_type = 'contract.renewal_instruction_recorded'
          AND o.schema_version = '1.0.0' AND o.classification = 'customer_confidential'
          AND o.aggregate_type = 'contract' AND o.aggregate_id = NEW.contract_id
          AND o.aggregate_version = NEW.contract_version AND o.occurred_at = NEW.recorded_at
          AND o.emitted_at >= o.occurred_at AND o.payload_sha256 ~ '^[0-9a-f]{64}$'
          AND o.idempotency_key = ('renewal-instruction:' || NEW.contract_id::text || ':' || NEW.contract_version::text)
          AND o.payload = jsonb_build_object(
              'contract_id', NEW.contract_id, 'customer_id', NEW.customer_id, 'decision', NEW.decision,
              'contract_service_ids', period_ids,
              'service_ends_at', to_char(period_end AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
              'recorded_at', to_char(NEW.recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))
    ) THEN
        RAISE EXCEPTION 'invalid renewal receipt or event' USING ERRCODE = '23514';
    END IF;
    UPDATE contract.contract_service SET auto_renew = (NEW.decision = 'authorized')
    WHERE tenant_id = NEW.tenant_id AND contract_id = NEW.contract_id AND id = ANY (period_ids);
    GET DIAGNOSTICS changed = ROW_COUNT;
    IF changed <> cardinality(period_ids) THEN
        RAISE EXCEPTION 'service period changed' USING ERRCODE = '40001';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER apply_instruction AFTER INSERT ON contract.renewal_instruction
    FOR EACH ROW EXECUTE FUNCTION contract.apply_renewal_instruction();

-- Separate purpose: an operator records fresh purchase consent after a refusal.
-- No FK to customer.application as an amendment does not create an application.
CREATE TABLE contract.renewal_amendment_consent (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    customer_consent_evidence_id uuid NOT NULL,
    contract_id uuid NOT NULL,
    contract_version integer NOT NULL CHECK (contract_version > 0),
    after_nonrenewal uuid NOT NULL,
    declined_service_ids uuid[] NOT NULL,
    consent_document_sha256 char(64) NOT NULL CHECK (consent_document_sha256 ~ '^[0-9a-f]{64}$'),
    receipt_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, customer_consent_evidence_id),
    UNIQUE (tenant_id, contract_id, contract_version),
    UNIQUE (tenant_id, receipt_id),
    FOREIGN KEY (tenant_id, contract_id) REFERENCES contract.contract (tenant_id, id),
    FOREIGN KEY (tenant_id, customer_consent_evidence_id) REFERENCES core.object_asset (tenant_id, id),
    FOREIGN KEY (tenant_id, after_nonrenewal) REFERENCES contract.renewal_instruction (tenant_id, evidence_id),
    FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record (tenant_id, id),
    CHECK (customer_consent_evidence_id <> after_nonrenewal),
    CHECK (array_ndims(declined_service_ids) = 1 AND cardinality(declined_service_ids) BETWEEN 1 AND 20)
);
CREATE INDEX ix_renewal_amendment_decline ON contract.renewal_amendment_consent (tenant_id, after_nonrenewal);
COMMENT ON COLUMN contract.renewal_amendment_consent.contract_version IS '同意書綁定的購買前契約版次。';
COMMENT ON COLUMN contract.renewal_amendment_consent.after_nonrenewal IS '涵蓋此次續購所涉拒絕服務的最近拒絕原件。';

CREATE FUNCTION contract.guard_renewal_amendment_consent() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    covered uuid[];
BEGIN
    PERFORM 1 FROM contract.contract c
    WHERE c.tenant_id = NEW.tenant_id AND c.id = NEW.contract_id
      AND c.status IN ('accepted', 'effective') AND c.version = NEW.contract_version FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'amendment base version changed' USING ERRCODE = '40001';
    END IF;
    SELECT array_agg(v.contract_service_id ORDER BY v.contract_service_id) INTO covered
    FROM contract.service_renewal_instruction v
    WHERE v.tenant_id = NEW.tenant_id AND v.contract_id = NEW.contract_id
      AND v.contract_service_id = ANY (NEW.declined_service_ids)
      AND v.renewal_instruction = 'declined' AND v.evidence_id = NEW.after_nonrenewal
      AND NOT EXISTS (
          SELECT 1 FROM contract.contract_service child WHERE child.tenant_id = v.tenant_id
            AND child.contract_id = v.contract_id AND child.predecessor_service_id = v.contract_service_id
      );
    IF covered IS DISTINCT FROM NEW.declined_service_ids OR NOT EXISTS (
        SELECT 1 FROM core.idempotency_record r WHERE r.tenant_id = NEW.tenant_id
          AND r.id = NEW.receipt_id AND r.operation = 'create_contract_amendment'
          AND r.response_status = 201 AND r.completed_at IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'invalid prior refusal or amendment receipt' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER check_amendment_consent BEFORE INSERT ON contract.renewal_amendment_consent
    FOR EACH ROW EXECUTE FUNCTION contract.guard_renewal_amendment_consent();

ALTER TABLE contract.renewal_instruction ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.renewal_instruction FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.renewal_instruction
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());
ALTER TABLE contract.renewal_amendment_consent ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.renewal_amendment_consent FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.renewal_amendment_consent
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());

CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.renewal_instruction
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON contract.renewal_instruction
    FOR EACH STATEMENT EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON contract.renewal_amendment_consent
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON contract.renewal_amendment_consent
    FOR EACH STATEMENT EXECUTE FUNCTION core.reject_evidence_mutation();

REVOKE ALL ON contract.renewal_instruction, contract.renewal_amendment_consent,
    contract.service_renewal_instruction FROM PUBLIC;
REVOKE ALL ON FUNCTION contract.guard_service_renewal_flag(), contract.apply_renewal_instruction(),
    contract.guard_renewal_amendment_consent() FROM PUBLIC;
GRANT SELECT, INSERT ON contract.renewal_instruction, contract.renewal_amendment_consent TO longhao_m02;
GRANT SELECT ON contract.service_renewal_instruction TO longhao_m02, longhao_audit;
GRANT SELECT (tenant_id, evidence_id, contract_id, customer_id, contract_version, contract_service_ids,
    decision, requested_at, recorded_at, actor_id, document_sha256, receipt_id, request_sha256,
    audit_id, event_id) ON contract.renewal_instruction TO longhao_audit;
GRANT SELECT ON contract.renewal_amendment_consent TO longhao_audit;
GRANT EXECUTE ON FUNCTION contract.guard_service_renewal_flag(), contract.apply_renewal_instruction(),
    contract.guard_renewal_amendment_consent() TO longhao_m02;
COMMIT;
