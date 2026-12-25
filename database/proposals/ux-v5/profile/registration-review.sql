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

-- What each person said about a proposed pair. merge_case.reason_code keeps the first reason only.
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

-- One person's conclusion on one received version. A later version needs its own. A version is
-- accepted once. It is accepted again only to answer correction requests that a cancelled
-- application left open, and settled_correction_ids names them.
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
    settled_correction_ids jsonb NOT NULL CHECK (jsonb_typeof(settled_correction_ids) = 'array'),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, registration_id, registration_version) REFERENCES customer.registration_version(tenant_id, id, event_version),
    FOREIGN KEY (tenant_id, reviewer_id) REFERENCES core.actor(tenant_id, id),
    CHECK (conclusion = 'accepted' OR (reason_code IS NOT NULL AND jsonb_array_length(item_codes) > 0)),
    CHECK (settled_correction_ids = '[]' OR (conclusion = 'accepted' AND reason_code IS NOT NULL))
);
CREATE UNIQUE INDEX m01_accepted_version ON customer.registration_review
    (tenant_id, registration_id, registration_version)
    WHERE conclusion = 'accepted' AND settled_correction_ids = '[]';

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
    FOREACH name IN ARRAY ARRAY['merge_case_statement','registration_review','registration_check','registration_conflict','sync_investigation'] LOOP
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

GRANT SELECT, INSERT ON customer.merge_case_statement, customer.registration_review, customer.registration_check,
    customer.registration_conflict, customer.sync_investigation TO longhao_m01;
GRANT UPDATE (resolution, resolution_ref, resolved_by, resolved_at) ON customer.correction_request TO longhao_m01;
GRANT UPDATE (status, resolution_reason, resolved_by, resolved_at) ON customer.sync_investigation TO longhao_m01;
COMMIT;
