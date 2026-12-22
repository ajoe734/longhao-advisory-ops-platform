-- Proposal for review. Apply after migrations 0001-0004 (core tenant, actor, RLS and capability roles).
BEGIN;
CREATE SCHEMA IF NOT EXISTS people;

-- json, not jsonb. The service reads the order of payload.changes as the staff
-- history, and jsonb re-sorts object keys. jsonb also rejects an escaped NUL
-- that the published text fields accept.
CREATE TABLE people.projection (
    tenant_id uuid PRIMARY KEY REFERENCES core.tenant(id),
    revision bigint NOT NULL CHECK (revision > 0),
    payload json NOT NULL CHECK (json_typeof(payload) = 'object')
);

-- Immutable command journal serves as maker/checker evidence and outbox.
-- Replay uses the original body and ETag once the authenticated actor and
-- operation match. A different digest under the same key is rejected.
CREATE TABLE people.command_event (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    event_id uuid NOT NULL,
    projection_revision bigint NOT NULL CHECK (projection_revision > 0),
    actor_id uuid NOT NULL,
    operation text NOT NULL CHECK (operation IN ('request_change', 'decide_change', 'change_work')),
    idempotency_key text NOT NULL CHECK (char_length(idempotency_key) BETWEEN 8 AND 128),
    request_sha256 text NOT NULL CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
    -- A change ID, or the M07 report version ID for change_work.
    resource_id uuid NOT NULL,
    event_type text NOT NULL CHECK (event_type IN (
        'people.change_requested', 'people.change_approved', 'people.change_returned',
        'people.work_assign', 'people.work_recuse'
    )),
    occurred_at timestamptz NOT NULL,
    response_revision bigint NOT NULL CHECK (response_revision > 0),
    response json NOT NULL CHECK (json_typeof(response) = 'object'),
    PRIMARY KEY (tenant_id, event_id),
    UNIQUE (tenant_id, projection_revision),
    UNIQUE (tenant_id, actor_id, operation, idempotency_key),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.actor(tenant_id, id)
);

-- A separate receipt keeps delivery status out of the immutable evidence.
-- A projector replays by event_id and writes its own idempotent receipt.
CREATE TABLE people.delivery_receipt (
    tenant_id uuid NOT NULL,
    event_id uuid NOT NULL,
    consumer text NOT NULL,
    processed_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, event_id, consumer),
    FOREIGN KEY (tenant_id, event_id) REFERENCES people.command_event(tenant_id, event_id)
);

CREATE FUNCTION people.forbid_history_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'people command evidence is append-only';
END;
$$;
CREATE TRIGGER people_append_only BEFORE UPDATE OR DELETE ON people.command_event
FOR EACH ROW EXECUTE FUNCTION people.forbid_history_write();
-- Row triggers do not fire for TRUNCATE.
CREATE TRIGGER people_no_truncate BEFORE TRUNCATE ON people.command_event
FOR EACH STATEMENT EXECUTE FUNCTION people.forbid_history_write();

ALTER TABLE people.projection ENABLE ROW LEVEL SECURITY;
ALTER TABLE people.projection FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON people.projection
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());

ALTER TABLE people.command_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE people.command_event FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON people.command_event
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());

ALTER TABLE people.delivery_receipt ENABLE ROW LEVEL SECURITY;
ALTER TABLE people.delivery_receipt FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON people.delivery_receipt
    USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id());

REVOKE ALL ON SCHEMA people FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA people FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA people FROM PUBLIC;

-- The governance role already owns staff credentials and revocations (0004).
-- No DELETE anywhere, no UPDATE on evidence. The delivery projector is not
-- implemented, so its role and grants stay with the database steward.
GRANT USAGE ON SCHEMA people TO longhao_m14;
GRANT SELECT, INSERT, UPDATE ON people.projection TO longhao_m14;
GRANT SELECT, INSERT ON people.command_event TO longhao_m14;
COMMIT;
