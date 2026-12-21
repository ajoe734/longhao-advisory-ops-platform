-- Steward proposal only. Apply after 0001..0005 and
-- database/proposals/M01/001_customer_identity_application.sql.
BEGIN;

-- Preserve caller order of evidence and acquisition touches on reload.
ALTER TABLE customer.merge_case_evidence ADD COLUMN ordinal integer CHECK (ordinal >= 0);
ALTER TABLE customer.application_touch ADD COLUMN ordinal integer CHECK (ordinal >= 0);
CREATE UNIQUE INDEX m01_evidence_position ON customer.merge_case_evidence
    (tenant_id, merge_case_id, evidence_role, ordinal);
CREATE UNIQUE INDEX m01_touch_position ON customer.application_touch
    (tenant_id, application_id, ordinal);

-- Stable ownership, even when the same registration UUID exists in another tenant.
CREATE TABLE customer.registration (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    customer_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, id, customer_id),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer(tenant_id, id)
);

-- Multiple transport events can attest the same source version. Keep even
-- stale notifications that did not create a new version.
CREATE TABLE customer.registration_event (
    tenant_id uuid NOT NULL,
    event_id uuid NOT NULL,
    registration_id uuid NOT NULL,
    request_sha256 char(64) NOT NULL CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, event_id),
    UNIQUE (tenant_id, registration_id, event_id),
    FOREIGN KEY (tenant_id, registration_id) REFERENCES customer.registration(tenant_id, id)
);

CREATE TABLE customer.registration_version (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    event_version bigint NOT NULL CHECK (event_version > 0),
    event_id uuid NOT NULL,
    submission_state text NOT NULL CHECK (submission_state IN ('submitted','unsubmitted','sync_failed')),
    status text NOT NULL CHECK (status IN ('validated','unsubmitted','sync_failed','attachment_unreadable','data_inconsistent')),
    occurred_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL,
    source_reason_code text,
    answers_version text,
    -- Claimed source references can be missing/unreadable. They are not
    -- authorizations to dereference an object outside the tenant evidence port.
    answer_snapshot_asset_id uuid,
    answer_sha256 char(64) CHECK (answer_sha256 ~ '^[0-9a-f]{64}$'),
    attachments jsonb NOT NULL CHECK (jsonb_typeof(attachments) = 'array'),
    consent_versions jsonb NOT NULL CHECK (jsonb_typeof(consent_versions) = 'array'),
    inconsistency_codes jsonb NOT NULL CHECK (jsonb_typeof(inconsistency_codes) = 'array'),
    PRIMARY KEY (tenant_id, id, event_version),
    UNIQUE (tenant_id, event_id),
    FOREIGN KEY (tenant_id, id, event_id) REFERENCES customer.registration_event(tenant_id, registration_id, event_id),
    CHECK ((submission_state = 'submitted' AND num_nonnulls(answers_version, answer_snapshot_asset_id, answer_sha256) = 3)
        OR (submission_state <> 'submitted' AND num_nonnulls(answers_version, answer_snapshot_asset_id, answer_sha256) = 0))
);

CREATE TABLE customer.correction_request (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    registration_id uuid NOT NULL,
    customer_id uuid NOT NULL,
    original_registration_version bigint NOT NULL,
    original_answers_version text,
    requested_fields jsonb NOT NULL CHECK (jsonb_typeof(requested_fields) = 'array' AND jsonb_array_length(requested_fields) BETWEEN 1 AND 20),
    reason_code text NOT NULL,
    requested_by uuid NOT NULL,
    status text NOT NULL CHECK (status IN ('queued','retry','sent','manual_recovery')),
    provider_reference text,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, registration_id, customer_id) REFERENCES customer.registration(tenant_id, id, customer_id),
    FOREIGN KEY (tenant_id, registration_id, original_registration_version) REFERENCES customer.registration_version(tenant_id, id, event_version),
    FOREIGN KEY (tenant_id, requested_by) REFERENCES core.actor(tenant_id, id),
    CHECK ((status = 'sent') = (provider_reference IS NOT NULL))
);
-- No resolution command exists. Preserve historical duplicates on import;
-- the service checks all open rows under the same tenant transaction lock.
CREATE INDEX m01_open_corrections ON customer.correction_request(tenant_id, registration_id, customer_id);

CREATE TABLE customer.m01_job (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    kind text NOT NULL,
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    correction_id uuid GENERATED ALWAYS AS (
        CASE WHEN kind = 'legendflow_correction_request' THEN (payload->>'correction_request_id')::uuid END
    ) STORED,
    status text NOT NULL CHECK (status IN ('pending','leased','retry','completed','manual_recovery','dead_letter')),
    attempt_count integer NOT NULL CHECK (attempt_count >= 0),
    max_attempts integer NOT NULL CHECK (max_attempts > 0),
    lease_owner text,
    lease_until timestamptz,
    next_attempt_at timestamptz,
    last_error_code text,
    redrive_reason text,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, correction_id),
    FOREIGN KEY (tenant_id, correction_id) REFERENCES customer.correction_request(tenant_id, id),
    CHECK (kind <> 'legendflow_correction_request' OR correction_id IS NOT NULL)
);
CREATE INDEX m01_job_due ON customer.m01_job(tenant_id, kind, status, next_attempt_at);

-- The platform receipt carries only a redacted pointer. The exact response
-- (which may contain PII) is sealed by the host and never serialized to logs.
CREATE TABLE customer.command_response (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    key_ref text NOT NULL CHECK (length(key_ref) > 0),
    ciphertext bytea NOT NULL CHECK (octet_length(ciphertext) > 0),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, id) REFERENCES core.idempotency_record(tenant_id, id)
);

DO $m01$
DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['registration','registration_event','registration_version',
                                 'correction_request','m01_job','command_response'] LOOP
        EXECUTE format('ALTER TABLE customer.%I ENABLE ROW LEVEL SECURITY', name);
        EXECUTE format('ALTER TABLE customer.%I FORCE ROW LEVEL SECURITY', name);
        EXECUTE format('CREATE POLICY tenant_isolation ON customer.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())', name);
        IF name IN ('correction_request','m01_job') THEN
            EXECUTE format('CREATE TRIGGER guard_row BEFORE UPDATE ON customer.%I FOR EACH ROW EXECUTE FUNCTION core.touch_version()', name);
        ELSE
            EXECUTE format('CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON customer.%I FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', name);
        END IF;
    END LOOP;
END
$m01$;

GRANT SELECT, INSERT ON customer.contact_lookup, customer.application_touch, customer.merge_case_evidence,
    customer.customer_alias, customer.registration, customer.registration_version, customer.registration_event,
    customer.correction_request, customer.m01_job, customer.command_response TO longhao_m01;
GRANT UPDATE (status, provider_reference) ON customer.correction_request TO longhao_m01;
GRANT UPDATE (status, attempt_count, lease_owner, lease_until, next_attempt_at, last_error_code, redrive_reason)
    ON customer.m01_job TO longhao_m01;
COMMIT;
