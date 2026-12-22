-- UX5-SUBSCRIPTION-DEV-5 steward proposal only.
-- Apply once after database/migrations/0001..0010 as migration owner.
-- Compatible with database/proposals/ux-v5/pricing/quote-lifecycle.sql (no name collisions).
-- Covers the four in-memory dicts in apps/api/src/modules/subscriptions/service.py:
--   records  -> contract.subscription_application (references customer.application)
--   handoffs -> contract.subscription_handoff
--   requests -> contract.subscription_request (anchored to core.idempotency_record)
--   sync     -> contract.subscription_activation_sync
--
-- Existing facts (customer_id, package_version_id, service_selections,
-- preceding_contract_id, contract/entitlement status) are referenced, never duplicated.
-- All trigger functions are SECURITY INVOKER and schema-qualified so they remain
-- safe under SET LOCAL search_path = pg_catalog.
BEGIN;

-- Fingerprint of the terms that stay on customer.application. Selection keeps a frozen
-- copy and guard_terms compares it with the live row; the digest preserves that check
-- without storing the terms twice.
CREATE FUNCTION contract.subscription_terms_sha256(
    p_package_version_id uuid, p_service_selections jsonb, p_preceding_contract_id uuid
) RETURNS char(64) LANGUAGE sql STABLE AS $$
    SELECT pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
        pg_catalog.jsonb_build_array(p_package_version_id, p_service_selections, p_preceding_contract_id)::text,
        'UTF8')), 'hex')
$$;

-- 1. Subscriptions.records delta beyond customer.application.
CREATE TABLE contract.subscription_application (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    application_id uuid NOT NULL,
    plan_id text NOT NULL CHECK (plan_id IN ('model_signal', 'standard_member', 'dedicated_member')),
    portfolios jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(portfolios) = 'array'),
    handoff_id uuid,
    evaluation_version integer CHECK (evaluation_version IS NULL OR evaluation_version > 0),
    terms_sha256 char(64) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, application_id),
    FOREIGN KEY (tenant_id, application_id) REFERENCES customer.application (tenant_id, id),
    CHECK ((plan_id = 'model_signal') = (handoff_id IS NOT NULL)),
    CHECK ((handoff_id IS NOT NULL) = (evaluation_version IS NOT NULL)),
    CHECK (
        (plan_id = 'model_signal' AND jsonb_array_length(portfolios) BETWEEN 1 AND 10)
        OR (plan_id <> 'model_signal' AND portfolios = '[]'::jsonb)
    )
);
CREATE UNIQUE INDEX uq_subscription_application_handoff
    ON contract.subscription_application (tenant_id, handoff_id)
    WHERE handoff_id IS NOT NULL;

CREATE FUNCTION contract.guard_subscription_application_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_selections jsonb;
    v_terms_sha256 char(64);
    v_elem jsonb;
    v_field text;
    v_distinct_refs integer;
    v_portfolio_count integer;
BEGIN
    IF NEW.tenant_id IS DISTINCT FROM core.current_tenant_id() THEN
        RAISE EXCEPTION 'new row violates row-level security policy for table "%"', TG_TABLE_NAME
            USING ERRCODE = '42501';
    END IF;
    SELECT a.service_selections,
           contract.subscription_terms_sha256(a.package_version_id, a.service_selections, a.preceding_contract_id)
      INTO v_selections, v_terms_sha256
      FROM customer.application a
     WHERE a.tenant_id = NEW.tenant_id
       AND a.id = NEW.application_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'subscription_application requires an existing same-tenant customer.application'
            USING ERRCODE = '23503';
    END IF;
    -- Always derived here; a caller-supplied value is ignored.
    NEW.terms_sha256 := v_terms_sha256;

    IF pg_catalog.jsonb_typeof(v_selections) <> 'array' THEN
        RAISE EXCEPTION 'customer.application.service_selections must be a JSON array'
            USING ERRCODE = '23514';
    END IF;

    IF NEW.plan_id = 'model_signal' THEN
        v_portfolio_count := pg_catalog.jsonb_array_length(NEW.portfolios);
        IF v_portfolio_count <> pg_catalog.jsonb_array_length(v_selections) THEN
            RAISE EXCEPTION 'model_signal portfolios length must match customer.application.service_selections length'
                USING ERRCODE = '23514';
        END IF;

        FOR v_elem IN SELECT e FROM pg_catalog.jsonb_array_elements(NEW.portfolios) AS t(e) LOOP
            IF pg_catalog.jsonb_typeof(v_elem) <> 'object' THEN
                RAISE EXCEPTION 'each portfolio entry must be a JSON object'
                    USING ERRCODE = '23514';
            END IF;
            -- IS DISTINCT FROM: a missing key yields NULL, which a plain <> would let through.
            FOREACH v_field IN ARRAY ARRAY['portfolio_ref', 'description_version', 'offer_version'] LOOP
                IF pg_catalog.jsonb_typeof(v_elem -> v_field) IS DISTINCT FROM 'string'
                   OR pg_catalog.btrim(v_elem ->> v_field) = '' THEN
                    RAISE EXCEPTION 'portfolio entry missing non-empty text field: %', v_field
                        USING ERRCODE = '23514';
                END IF;
            END LOOP;
            -- matching.domain.Listing.listing_version is an int.
            IF pg_catalog.jsonb_typeof(v_elem -> 'listing_version') IS DISTINCT FROM 'number'
               OR v_elem ->> 'listing_version' !~ '^[1-9][0-9]*$' THEN
                RAISE EXCEPTION 'portfolio entry listing_version must be a positive integer'
                    USING ERRCODE = '23514';
            END IF;
        END LOOP;

        SELECT pg_catalog.count(DISTINCT e ->> 'portfolio_ref')::integer INTO v_distinct_refs
          FROM pg_catalog.jsonb_array_elements(NEW.portfolios) AS t(e);
        IF v_distinct_refs <> v_portfolio_count THEN
            RAISE EXCEPTION 'model_signal portfolios must have distinct portfolio_ref values'
                USING ERRCODE = '23514';
        END IF;
    ELSE
        IF pg_catalog.jsonb_array_length(v_selections) <> 1 THEN
            RAISE EXCEPTION 'fixed non-model plan requires exactly one service selection'
                USING ERRCODE = '23514';
        END IF;
    END IF;

    RETURN NEW;
END $$;

CREATE TRIGGER guard_subscription_application_bi
    BEFORE INSERT ON contract.subscription_application
    FOR EACH ROW EXECUTE FUNCTION contract.guard_subscription_application_insert();
CREATE TRIGGER guard_row
    BEFORE UPDATE OR DELETE ON contract.subscription_application
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

COMMENT ON TABLE contract.subscription_application IS 'UC-04 訂閱申辦與 M01 customer.application 的專屬綁定延伸；不複製既有方案/客戶/前約事實。';
COMMENT ON COLUMN contract.subscription_application.application_id IS '指向同租戶 customer.application(tenant_id, id)。';
COMMENT ON COLUMN contract.subscription_application.plan_id IS '現行方案代碼：model_signal / standard_member / dedicated_member。';
COMMENT ON COLUMN contract.subscription_application.portfolios IS '模型匹配選定組合快照（portfolio_ref/listing_version/description_version/offer_version）；非 model_signal 固定為 []。';
COMMENT ON COLUMN contract.subscription_application.handoff_id IS '模型匹配交接識別碼；僅 model_signal 必填且於租戶內唯一。';
COMMENT ON COLUMN contract.subscription_application.evaluation_version IS '模型匹配評估版本；與 handoff_id 同為空或同為正整數。';
COMMENT ON COLUMN contract.subscription_application.terms_sha256 IS '綁定當下 customer.application 契約包、服務選擇與前約的摘要；由觸發器計算，供簽署與承接前核對條件未變。';

-- 2. Subscriptions.handoffs: one-to-one binding per (tenant_id, handoff_id).
CREATE TABLE contract.subscription_handoff (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    handoff_id uuid NOT NULL,
    customer_id uuid NOT NULL,
    application_id uuid NOT NULL,
    evaluation_version integer NOT NULL CHECK (evaluation_version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, handoff_id),
    UNIQUE (tenant_id, application_id),
    UNIQUE (tenant_id, handoff_id, application_id),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id),
    FOREIGN KEY (tenant_id, application_id) REFERENCES contract.subscription_application (tenant_id, application_id)
);
CREATE INDEX ix_subscription_handoff_customer
    ON contract.subscription_handoff (tenant_id, customer_id, handoff_id);

-- Ensure no model_signal subscription_application commits without its matching handoff row.
-- NULL handoff_id skips validation under MATCH SIMPLE.
ALTER TABLE contract.subscription_application
    ADD CONSTRAINT fk_subscription_application_handoff
    FOREIGN KEY (tenant_id, handoff_id, application_id)
    REFERENCES contract.subscription_handoff (tenant_id, handoff_id, application_id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE FUNCTION contract.guard_subscription_handoff_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_app_customer_id uuid;
    v_plan_id text;
    v_handoff_id uuid;
    v_eval_version integer;
BEGIN
    IF NEW.tenant_id IS DISTINCT FROM core.current_tenant_id() THEN
        RAISE EXCEPTION 'new row violates row-level security policy for table "%"', TG_TABLE_NAME
            USING ERRCODE = '42501';
    END IF;
    SELECT a.customer_id INTO v_app_customer_id
      FROM customer.application a
     WHERE a.tenant_id = NEW.tenant_id
       AND a.id = NEW.application_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'subscription_handoff requires an existing same-tenant customer.application'
            USING ERRCODE = '23503';
    END IF;
    IF v_app_customer_id <> NEW.customer_id THEN
        RAISE EXCEPTION 'subscription_handoff customer_id must match customer.application.customer_id'
            USING ERRCODE = '23514';
    END IF;

    SELECT s.plan_id, s.handoff_id, s.evaluation_version
      INTO v_plan_id, v_handoff_id, v_eval_version
      FROM contract.subscription_application s
     WHERE s.tenant_id = NEW.tenant_id
       AND s.application_id = NEW.application_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'subscription_handoff requires an existing same-tenant subscription_application'
            USING ERRCODE = '23503';
    END IF;
    IF v_plan_id <> 'model_signal'
       OR v_handoff_id IS DISTINCT FROM NEW.handoff_id
       OR v_eval_version IS DISTINCT FROM NEW.evaluation_version THEN
        RAISE EXCEPTION 'subscription_handoff must match model_signal subscription_application handoff_id and evaluation_version'
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END $$;

CREATE TRIGGER guard_subscription_handoff_bi
    BEFORE INSERT ON contract.subscription_handoff
    FOR EACH ROW EXECUTE FUNCTION contract.guard_subscription_handoff_insert();
CREATE TRIGGER guard_row
    BEFORE UPDATE OR DELETE ON contract.subscription_handoff
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

COMMENT ON TABLE contract.subscription_handoff IS '模型匹配交接與申辦的租戶內唯一綁定；主鍵防止並行寫入重複建案。';
COMMENT ON COLUMN contract.subscription_handoff.handoff_id IS 'M03 matching 交接識別碼；於 tenant_id 內唯一。';
COMMENT ON COLUMN contract.subscription_handoff.customer_id IS '須與 customer.application.customer_id 一致。';
COMMENT ON COLUMN contract.subscription_handoff.application_id IS '所綁定之唯一申辦 ID。';
COMMENT ON COLUMN contract.subscription_handoff.evaluation_version IS '須與 subscription_application.evaluation_version 一致。';

-- 3. Subscriptions.requests: idempotency mapping anchored to core.idempotency_record.
CREATE TABLE contract.subscription_request (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    actor_id uuid NOT NULL,
    customer_id uuid NOT NULL,
    idempotency_key text NOT NULL CHECK (idempotency_key ~ '^[A-Za-z0-9._:-]{8,128}$'),
    receipt_id uuid NOT NULL,
    request_sha256 char(64) NOT NULL CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
    application_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, actor_id, customer_id, idempotency_key),
    UNIQUE (tenant_id, receipt_id),
    UNIQUE (tenant_id, actor_id, idempotency_key),
    FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor (tenant_id, id),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer (tenant_id, id),
    FOREIGN KEY (tenant_id, application_id) REFERENCES contract.subscription_application (tenant_id, application_id)
);
-- Non-unique: service.py:198 allows a new key for the same handoff to resolve to the same application_id.
CREATE INDEX ix_subscription_request_application
    ON contract.subscription_request (tenant_id, application_id);

CREATE FUNCTION contract.guard_subscription_request_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_op text;
    v_rec_actor uuid;
    v_rec_key text;
    v_rec_hash char(64);
    v_app_customer uuid;
BEGIN
    IF NEW.tenant_id IS DISTINCT FROM core.current_tenant_id() THEN
        RAISE EXCEPTION 'new row violates row-level security policy for table "%"', TG_TABLE_NAME
            USING ERRCODE = '42501';
    END IF;
    SELECT r.operation, r.actor_id, r.idempotency_key, r.request_sha256
      INTO v_op, v_rec_actor, v_rec_key, v_rec_hash
      FROM core.idempotency_record r
     WHERE r.tenant_id = NEW.tenant_id
       AND r.id = NEW.receipt_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'subscription_request requires an existing same-tenant core.idempotency_record'
            USING ERRCODE = '23503';
    END IF;
    IF v_op <> 'create_subscription_application'
       OR v_rec_actor <> NEW.actor_id
       OR v_rec_key <> NEW.idempotency_key
       OR v_rec_hash <> NEW.request_sha256 THEN
        RAISE EXCEPTION 'subscription_request must match core.idempotency_record operation, actor, key, and request_sha256'
            USING ERRCODE = '23514';
    END IF;

    SELECT a.customer_id INTO v_app_customer
      FROM customer.application a
     WHERE a.tenant_id = NEW.tenant_id
       AND a.id = NEW.application_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'subscription_request requires an existing same-tenant customer.application'
            USING ERRCODE = '23503';
    END IF;
    IF v_app_customer <> NEW.customer_id THEN
        RAISE EXCEPTION 'subscription_request customer_id must match customer.application.customer_id'
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END $$;

CREATE TRIGGER guard_subscription_request_bi
    BEFORE INSERT ON contract.subscription_request
    FOR EACH ROW EXECUTE FUNCTION contract.guard_subscription_request_insert();
CREATE TRIGGER guard_row
    BEFORE UPDATE OR DELETE ON contract.subscription_request
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

COMMENT ON TABLE contract.subscription_request IS 'UC-04 建立申辦的請求冪等索引；指紋與收據錨定於 core.idempotency_record。';
COMMENT ON COLUMN contract.subscription_request.receipt_id IS '指向同租戶 core.idempotency_record(tenant_id, id)，operation 須為 create_subscription_application。';
COMMENT ON COLUMN contract.subscription_request.request_sha256 IS '正規化 (plan_id, handoff_id, preceding_contract_id) 之 SHA-256 十六進位小寫摘要。';

-- 4. Subscriptions.sync: outbound LegendFlow activation sync state & receipt.
CREATE TABLE contract.subscription_activation_sync (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    application_id uuid NOT NULL,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    sync_idempotency_key text NOT NULL CHECK (sync_idempotency_key ~ '^[A-Za-z0-9._:-]{8,128}$'),
    state text NOT NULL CHECK (state IN ('unknown', 'acknowledged')),
    entitlement_ids jsonb NOT NULL CHECK (
        jsonb_typeof(entitlement_ids) = 'array' AND jsonb_array_length(entitlement_ids) > 0
    ),
    portfolio_refs jsonb NOT NULL CHECK (jsonb_typeof(portfolio_refs) = 'array'),
    submission_count smallint NOT NULL DEFAULT 1 CHECK (submission_count IN (0, 1)),
    lookup_count integer NOT NULL DEFAULT 0 CHECK (lookup_count >= 0),
    first_submitted_at timestamptz,
    last_checked_at timestamptz,
    receipt_ref text CHECK (receipt_ref IS NULL OR length(receipt_ref) BETWEEN 1 AND 256),
    receipt_received_at timestamptz,
    adapter_name text CHECK (adapter_name IS NULL OR length(adapter_name) BETWEEN 1 AND 80),
    receipt_payload jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, application_id),
    UNIQUE (tenant_id, sync_idempotency_key),
    FOREIGN KEY (tenant_id, application_id) REFERENCES contract.subscription_application (tenant_id, application_id),
    CHECK (state <> 'unknown' OR (submission_count = 1 AND first_submitted_at IS NOT NULL)),
    CHECK ((submission_count = 1) = (first_submitted_at IS NOT NULL)),
    CHECK (num_nonnulls(receipt_ref, receipt_received_at, adapter_name, receipt_payload)
        = CASE state WHEN 'acknowledged' THEN 4 ELSE 0 END),
    -- COALESCE: a receipt missing any key compares to NULL, which CHECK would accept.
    CHECK (receipt_payload IS NULL OR COALESCE(
        jsonb_typeof(receipt_payload) = 'object'
        AND receipt_payload ->> 'application_id' = application_id::text
        AND receipt_payload ->> 'receipt_ref' = receipt_ref
        AND receipt_payload ->> 'adapter' = adapter_name
        AND receipt_payload -> 'entitlement_ids' = entitlement_ids
        AND receipt_payload -> 'portfolio_refs' = portfolio_refs
        AND receipt_payload ->> 'received_at' ~ '(Z|[+-][0-9]{2}:[0-9]{2})$',
        false
    ))
);
CREATE INDEX ix_subscription_activation_sync_unknown
    ON contract.subscription_activation_sync (tenant_id, updated_at)
    WHERE state = 'unknown';

CREATE FUNCTION contract.guard_subscription_activation_sync_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_contract_id uuid;
    v_contract_status text;
    v_plan_id text;
    v_portfolios jsonb;
    v_selection_count integer;
    v_expected_refs jsonb;
    v_elem jsonb;
    v_ent_text text;
    v_ent_id uuid;
    v_seen_count integer := 0;
    v_distinct_count integer;
    v_active_match integer;
BEGIN
    IF NEW.tenant_id IS DISTINCT FROM core.current_tenant_id() THEN
        RAISE EXCEPTION 'new row violates row-level security policy for table "%"', TG_TABLE_NAME
            USING ERRCODE = '42501';
    END IF;
    SELECT s.plan_id, s.portfolios, pg_catalog.jsonb_array_length(a.service_selections)
      INTO v_plan_id, v_portfolios, v_selection_count
      FROM contract.subscription_application s
      JOIN customer.application a ON (a.tenant_id, a.id) = (s.tenant_id, s.application_id)
     WHERE s.tenant_id = NEW.tenant_id
       AND s.application_id = NEW.application_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'subscription_activation_sync requires an existing same-tenant subscription_application'
            USING ERRCODE = '23503';
    END IF;
    SELECT c.id, c.status INTO v_contract_id, v_contract_status
      FROM contract.contract c
     WHERE c.tenant_id = NEW.tenant_id
       AND c.application_id = NEW.application_id;
    IF NOT FOUND OR v_contract_status <> 'effective' THEN
        RAISE EXCEPTION 'subscription_activation_sync requires an effective same-tenant contract for this application'
            USING ERRCODE = '23514';
    END IF;

    FOR v_elem IN SELECT e FROM pg_catalog.jsonb_array_elements(NEW.entitlement_ids) AS t(e) LOOP
        IF pg_catalog.jsonb_typeof(v_elem) <> 'string' THEN
            RAISE EXCEPTION 'entitlement_ids entries must be UUID strings'
                USING ERRCODE = '23514';
        END IF;
        v_ent_text := v_elem #>> '{}';
        IF v_ent_text !~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN
            RAISE EXCEPTION 'entitlement_ids entry is not a valid UUID: %', v_ent_text
                USING ERRCODE = '23514';
        END IF;
        v_ent_id := v_ent_text::uuid;
        SELECT pg_catalog.count(*)::integer INTO v_active_match
          FROM contract.entitlement e
          JOIN contract.contract_service cs
            ON (cs.tenant_id, cs.id) = (e.tenant_id, e.contract_service_id)
         WHERE e.tenant_id = NEW.tenant_id
           AND e.id = v_ent_id
           AND cs.contract_id = v_contract_id
           AND e.status = 'active';
        IF v_active_match <> 1 THEN
            RAISE EXCEPTION 'entitlement_id % is not an active entitlement of this effective contract', v_ent_id
                USING ERRCODE = '23514';
        END IF;
        v_seen_count := v_seen_count + 1;
    END LOOP;

    SELECT pg_catalog.count(DISTINCT (e #>> '{}')::uuid)::integer INTO v_distinct_count
      FROM pg_catalog.jsonb_array_elements(NEW.entitlement_ids) AS t(e);
    IF v_distinct_count <> v_seen_count THEN
        RAISE EXCEPTION 'entitlement_ids must be distinct'
            USING ERRCODE = '23514';
    END IF;
    -- Same rule as Subscriptions._active_ids: a partially active set is never sent.
    IF v_seen_count <> v_selection_count THEN
        RAISE EXCEPTION 'entitlement_ids must cover every service selection of the application'
            USING ERRCODE = '23514';
    END IF;

    FOR v_elem IN SELECT e FROM pg_catalog.jsonb_array_elements(NEW.portfolio_refs) AS t(e) LOOP
        IF pg_catalog.jsonb_typeof(v_elem) <> 'string' OR pg_catalog.btrim(v_elem #>> '{}') = '' THEN
            RAISE EXCEPTION 'portfolio_refs entries must be non-empty strings'
                USING ERRCODE = '23514';
        END IF;
    END LOOP;
    -- Same scope as Subscriptions.sync_active: the selected portfolios in code point order,
    -- one shared model for standard_member, none for dedicated_member.
    IF v_plan_id = 'standard_member' THEN
        IF pg_catalog.jsonb_array_length(NEW.portfolio_refs) <> 1 THEN
            RAISE EXCEPTION 'standard_member sync requires exactly one shared model reference'
                USING ERRCODE = '23514';
        END IF;
    ELSE
        SELECT COALESCE(pg_catalog.jsonb_agg(e -> 'portfolio_ref' ORDER BY (e ->> 'portfolio_ref') COLLATE pg_catalog."C"), '[]'::jsonb)
          INTO v_expected_refs
          FROM pg_catalog.jsonb_array_elements(v_portfolios) AS t(e);
        IF NEW.portfolio_refs <> v_expected_refs THEN
            RAISE EXCEPTION 'portfolio_refs must equal the sorted portfolios bound to the application'
                USING ERRCODE = '23514';
        END IF;
    END IF;

    RETURN NEW;
END $$;

-- A timestamptz cast is not immutable, so this comparison is a trigger, not a CHECK.
CREATE FUNCTION contract.guard_subscription_activation_sync_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.receipt_payload ->> 'received_at')::timestamptz IS DISTINCT FROM NEW.receipt_received_at THEN
        RAISE EXCEPTION 'receipt_received_at must equal receipt_payload.received_at'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

-- Dedicated version trigger: this table uses composite PK (tenant_id, application_id) with no id column,
-- so core.touch_version() cannot be attached directly.
CREATE FUNCTION contract.guard_subscription_activation_sync_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.tenant_id <> OLD.tenant_id OR NEW.application_id <> OLD.application_id THEN
        RAISE EXCEPTION 'immutable subscription_activation_sync identity'
            USING ERRCODE = '23514';
    END IF;
    IF OLD.state = 'acknowledged' THEN
        RAISE EXCEPTION 'acknowledged subscription_activation_sync receipt is immutable'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.sync_idempotency_key <> OLD.sync_idempotency_key THEN
        RAISE EXCEPTION 'immutable sync_idempotency_key'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.submission_count <> OLD.submission_count THEN
        RAISE EXCEPTION 'submission_count cannot change after initial sync record; poll lookup with original key'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.entitlement_ids <> OLD.entitlement_ids
       OR NEW.portfolio_refs <> OLD.portfolio_refs
       OR NEW.first_submitted_at IS DISTINCT FROM OLD.first_submitted_at
       OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'immutable sync scope and submission timestamp'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.lookup_count < OLD.lookup_count THEN
        RAISE EXCEPTION 'lookup_count cannot decrease'
            USING ERRCODE = '23514';
    END IF;

    NEW.version := OLD.version + 1;
    NEW.updated_at := pg_catalog.clock_timestamp();
    RETURN NEW;
END $$;

CREATE TRIGGER guard_subscription_activation_sync_bi
    BEFORE INSERT ON contract.subscription_activation_sync
    FOR EACH ROW EXECUTE FUNCTION contract.guard_subscription_activation_sync_insert();
CREATE TRIGGER guard_subscription_activation_sync_bu
    BEFORE UPDATE ON contract.subscription_activation_sync
    FOR EACH ROW EXECUTE FUNCTION contract.guard_subscription_activation_sync_update();
CREATE TRIGGER guard_subscription_activation_sync_receipt_biu
    BEFORE INSERT OR UPDATE ON contract.subscription_activation_sync
    FOR EACH ROW EXECUTE FUNCTION contract.guard_subscription_activation_sync_receipt();
CREATE TRIGGER guard_subscription_activation_sync_bd
    BEFORE DELETE ON contract.subscription_activation_sync
    FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation();

COMMENT ON TABLE contract.subscription_activation_sync IS 'UC-04 LegendFlow 開通同步狀態與不可變回執；unknown 重連後保留原 sync_idempotency_key 且禁止第二次送出。';
COMMENT ON COLUMN contract.subscription_activation_sync.sync_idempotency_key IS '租戶內唯一且不可變的外送冪等鍵。';
COMMENT ON COLUMN contract.subscription_activation_sync.submission_count IS '初次建立後不可遞增（0 或 1）；unknown 狀態下固定為 1。';
COMMENT ON COLUMN contract.subscription_activation_sync.receipt_payload IS '外部回執原件 JSON；須與 application_id、receipt_ref、adapter、entitlement_ids、portfolio_refs、received_at 精確一致，缺鍵即拒絕。';

-- 5. Row-Level Security & least-privilege grants (mirrors decision/persistence.sql & pricing/quote-lifecycle.sql).
ALTER TABLE contract.subscription_application ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.subscription_application FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.subscription_application
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());

ALTER TABLE contract.subscription_handoff ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.subscription_handoff FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.subscription_handoff
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());

ALTER TABLE contract.subscription_request ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.subscription_request FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.subscription_request
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());

ALTER TABLE contract.subscription_activation_sync ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract.subscription_activation_sync FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract.subscription_activation_sync
    USING (tenant_id = core.current_tenant_id())
    WITH CHECK (tenant_id = core.current_tenant_id());

REVOKE ALL ON contract.subscription_application FROM PUBLIC;
REVOKE ALL ON contract.subscription_handoff FROM PUBLIC;
REVOKE ALL ON contract.subscription_request FROM PUBLIC;
REVOKE ALL ON contract.subscription_activation_sync FROM PUBLIC;

GRANT SELECT, INSERT ON
    contract.subscription_application,
    contract.subscription_handoff,
    contract.subscription_request
    TO longhao_m02;

GRANT SELECT, INSERT, UPDATE (
    version,
    state,
    lookup_count,
    last_checked_at,
    receipt_ref,
    receipt_received_at,
    adapter_name,
    receipt_payload,
    updated_at
) ON contract.subscription_activation_sync TO longhao_m02;

GRANT SELECT ON
    contract.subscription_application,
    contract.subscription_handoff,
    contract.subscription_request,
    contract.subscription_activation_sync
    TO longhao_audit;

GRANT EXECUTE ON FUNCTION
    contract.guard_subscription_application_insert(),
    contract.guard_subscription_handoff_insert(),
    contract.guard_subscription_request_insert(),
    contract.guard_subscription_activation_sync_insert(),
    contract.guard_subscription_activation_sync_update(),
    contract.guard_subscription_activation_sync_receipt()
    TO longhao_m02;

GRANT EXECUTE ON FUNCTION contract.subscription_terms_sha256(uuid, jsonb, uuid)
    TO longhao_m02, longhao_audit;

COMMIT;
