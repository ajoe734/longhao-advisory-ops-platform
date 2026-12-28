-- Steward proposal only. Apply after customer-identity-persistence.sql.
BEGIN;

-- The reply given to the customer when an application is cancelled.
ALTER TABLE customer.application ADD COLUMN withdrawal_note text
    CHECK (withdrawal_note IS NULL OR (status = 'withdrawn' AND length(withdrawal_note) BETWEEN 1 AND 4000));

-- status keeps describing the notification only. A request is open until it is resolved.
ALTER TABLE customer.correction_request
    ADD COLUMN supplements_request_id uuid,
    ADD COLUMN internal_note text CHECK (length(internal_note) BETWEEN 1 AND 4000),
    ADD COLUMN resolution text CHECK (resolution IN ('resolved','application_withdrawn')),
    -- A registration_review for 'resolved', an application for 'application_withdrawn'.
    ADD COLUMN resolution_ref uuid,
    ADD COLUMN resolved_by uuid,
    ADD COLUMN resolved_at timestamptz,
    ADD FOREIGN KEY (tenant_id, supplements_request_id) REFERENCES customer.correction_request(tenant_id, id),
    ADD FOREIGN KEY (tenant_id, resolved_by) REFERENCES core.actor(tenant_id, id),
    ADD CHECK (supplements_request_id <> id),
    ADD CHECK (num_nonnulls(resolution, resolution_ref, resolved_by, resolved_at) IN (0, 4));

-- The source version an event was first sent for. A replay with other content contradicts that
-- version, not whichever one is the latest by then.
ALTER TABLE customer.registration_event ADD COLUMN event_version bigint NOT NULL CHECK (event_version > 0);

-- What each person said about a proposed pair. merge_case.reason_code changes with the review, so
-- it never tells where evidence came from. A case without a 'proposal' row only holds the sign-up
-- proof M01 cited for a contact or link conflict, and has no identity evidence.
CREATE TABLE customer.merge_case_statement (
    tenant_id uuid NOT NULL,
    merge_case_id uuid NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    role text NOT NULL CHECK (role IN ('proposal','review')),
    actor_id uuid NOT NULL,
    reason_code text NOT NULL CHECK (length(reason_code) BETWEEN 1 AND 80),
    note text CHECK (length(note) BETWEEN 1 AND 4000),
    evidence_asset_ids jsonb NOT NULL CHECK (jsonb_typeof(evidence_asset_ids) = 'array'),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, merge_case_id, ordinal),
    FOREIGN KEY (tenant_id, merge_case_id) REFERENCES customer.merge_case(tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor(tenant_id, id),
    CHECK (role = 'review' OR jsonb_array_length(evidence_asset_ids) > 0)
);

-- A contact hint only holds the source. If an explicit link is attempted to
-- the target, hold that side too until this pair is resolved. Do not change
-- a prior review, its version, or its immutable statements to record the link.
CREATE TABLE customer.merge_link_hold (
    tenant_id uuid NOT NULL,
    merge_case_id uuid NOT NULL,
    requested_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, merge_case_id),
    FOREIGN KEY (tenant_id, merge_case_id) REFERENCES customer.merge_case(tenant_id, id),
    FOREIGN KEY (tenant_id, requested_by) REFERENCES core.actor(tenant_id, id)
);

-- A company decision in M02 that named the customer's own data. The question about
-- registration_version stays until a later version is accepted, also when the application is
-- cancelled. decision_id is M02's and may be recorded here first, so it is not a foreign key.
CREATE TABLE customer.company_return (
    tenant_id uuid NOT NULL,
    decision_id uuid NOT NULL,
    application_id uuid NOT NULL,
    customer_id uuid NOT NULL,
    item_codes jsonb NOT NULL CHECK (jsonb_typeof(item_codes) = 'array' AND jsonb_array_length(item_codes) BETWEEN 1 AND 20),
    decided_at timestamptz NOT NULL,
    -- NULL when the website had sent nothing for this person yet.
    registration_id uuid,
    registration_version bigint,
    -- The request that asks the customer. Without one, held_reason says why nobody is asked.
    correction_request_id uuid,
    held_reason text CHECK (held_reason IN ('no_registration','newer_version_received','registration_not_submitted',
                                            'source_check_required','application_closed')),
    recorded_by uuid NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, decision_id),
    FOREIGN KEY (tenant_id, application_id) REFERENCES customer.application(tenant_id, id),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customer.customer(tenant_id, id),
    FOREIGN KEY (tenant_id, registration_id, registration_version) REFERENCES customer.registration_version(tenant_id, id, event_version),
    FOREIGN KEY (tenant_id, correction_request_id) REFERENCES customer.correction_request(tenant_id, id),
    FOREIGN KEY (tenant_id, recorded_by) REFERENCES core.actor(tenant_id, id),
    CHECK (num_nonnulls(correction_request_id, held_reason) = 1),
    CHECK (num_nonnulls(registration_id, registration_version) = CASE WHEN held_reason = 'no_registration' THEN 0 ELSE 2 END)
);

-- One person's conclusion on one received version. A later version needs its own. A version is
-- accepted once, and a later question is answered by a new version only.
CREATE TABLE customer.registration_review (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    registration_id uuid NOT NULL,
    registration_version bigint NOT NULL,
    reviewer_id uuid NOT NULL,
    conclusion text NOT NULL CHECK (conclusion IN ('accepted','not_accepted')),
    item_codes jsonb NOT NULL CHECK (jsonb_typeof(item_codes) = 'array'),
    reason_code text CHECK (length(reason_code) BETWEEN 1 AND 80),
    ruleset_version text NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, registration_id, registration_version) REFERENCES customer.registration_version(tenant_id, id, event_version),
    FOREIGN KEY (tenant_id, reviewer_id) REFERENCES core.actor(tenant_id, id),
    CHECK (conclusion = 'accepted' OR (reason_code IS NOT NULL AND jsonb_array_length(item_codes) > 0))
);
CREATE UNIQUE INDEX m01_accepted_version ON customer.registration_review
    (tenant_id, registration_id, registration_version) WHERE conclusion = 'accepted';

-- A repeated automatic check of the same received version, for example after a file was repaired.
CREATE TABLE customer.registration_check (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    registration_id uuid NOT NULL,
    registration_version bigint NOT NULL,
    status text NOT NULL CHECK (status IN ('validated','attachment_unreadable','data_inconsistent')),
    inconsistency_codes jsonb NOT NULL CHECK (jsonb_typeof(inconsistency_codes) = 'array'),
    unreadable_asset_ids jsonb NOT NULL CHECK (jsonb_typeof(unreadable_asset_ids) = 'array'),
    requested_by uuid NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, registration_id, registration_version) REFERENCES customer.registration_version(tenant_id, id, event_version),
    FOREIGN KEY (tenant_id, requested_by) REFERENCES core.actor(tenant_id, id)
);

-- Refused content is evidence for the source. It never becomes a received version, so the
-- claimed version and assets are not foreign keys.
CREATE TABLE customer.registration_conflict (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    registration_id uuid NOT NULL,
    -- The kept version it contradicts. NULL when it only differs from a late notification.
    kept_version bigint,
    event_id uuid NOT NULL,
    event_version bigint NOT NULL,
    code text NOT NULL CHECK (code IN ('registration_event_payload_mismatch','registration_version_conflict')),
    request_sha256 char(64) NOT NULL CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
    answers_version text,
    answer_snapshot_asset_id uuid,
    answer_sha256 char(64) CHECK (answer_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, registration_id, event_id, request_sha256),
    FOREIGN KEY (tenant_id, registration_id, kept_version) REFERENCES customer.registration_version(tenant_id, id, event_version)
);

-- Technical work for the transfer owner. It holds identities of files, never answers. A finding
-- belongs to registration_version. A newer version ends open work as 'superseded'.
CREATE TABLE customer.sync_investigation (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    registration_id uuid NOT NULL,
    registration_version bigint NOT NULL,
    source_event_id uuid NOT NULL,
    asset_ids jsonb NOT NULL CHECK (jsonb_typeof(asset_ids) = 'array'),
    reason_code text NOT NULL CHECK (length(reason_code) BETWEEN 1 AND 80),
    requested_by uuid NOT NULL,
    status text NOT NULL CHECK (status IN ('open','repaired','source_damaged','superseded')),
    resolution_reason text CHECK (length(resolution_reason) BETWEEN 1 AND 80),
    resolved_by uuid,
    resolved_at timestamptz,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, registration_id, registration_version) REFERENCES customer.registration_version(tenant_id, id, event_version),
    FOREIGN KEY (tenant_id, registration_id, source_event_id) REFERENCES customer.registration_event(tenant_id, registration_id, event_id),
    FOREIGN KEY (tenant_id, requested_by) REFERENCES core.actor(tenant_id, id),
    FOREIGN KEY (tenant_id, resolved_by) REFERENCES core.actor(tenant_id, id),
    CHECK (num_nonnulls(resolution_reason, resolved_by, resolved_at) = CASE WHEN status = 'open' THEN 0 ELSE 3 END)
);
CREATE UNIQUE INDEX m01_open_investigation ON customer.sync_investigation(tenant_id, registration_id) WHERE status = 'open';

DO $m01$
DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['merge_case_statement','merge_link_hold','company_return','registration_review','registration_check','registration_conflict','sync_investigation'] LOOP
        EXECUTE format('ALTER TABLE customer.%I ENABLE ROW LEVEL SECURITY', name);
        EXECUTE format('ALTER TABLE customer.%I FORCE ROW LEVEL SECURITY', name);
        EXECUTE format('CREATE POLICY tenant_isolation ON customer.%I USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())', name);
        IF name = 'sync_investigation' THEN
            EXECUTE format('CREATE TRIGGER guard_row BEFORE UPDATE ON customer.%I FOR EACH ROW EXECUTE FUNCTION core.touch_version()', name);
        ELSE
            EXECUTE format('CREATE TRIGGER guard_row BEFORE UPDATE OR DELETE ON customer.%I FOR EACH ROW EXECUTE FUNCTION core.reject_evidence_mutation()', name);
        END IF;
    END LOOP;
END
$m01$;

GRANT SELECT, INSERT ON customer.merge_case_statement, customer.merge_link_hold, customer.company_return, customer.registration_review,
    customer.registration_check, customer.registration_conflict, customer.sync_investigation TO longhao_m01;
GRANT UPDATE (resolution, resolution_ref, resolved_by, resolved_at) ON customer.correction_request TO longhao_m01;
GRANT UPDATE (status, resolution_reason, resolved_by, resolved_at) ON customer.sync_investigation TO longhao_m01;
COMMIT;
