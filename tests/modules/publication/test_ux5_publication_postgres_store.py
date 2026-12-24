"""M08 event intake when COMMIT itself fails, against a disposable PostgreSQL 16+ cluster.

Reuses the cluster, migrations and synthetic upstream rows of
``test_ux5_postgres_recovery``. A missing toolchain is a failure there, never a
skip. The sibling file injects COMMIT failures into publishing and withdrawal;
this one covers the consumer transaction that comes before them.
"""
from __future__ import annotations

import json

import psycopg
import pytest

from conftest import TENANT, create_series, revocation_event
from modules.publication.domain import ConflictError, canonical_hash
from modules.publication.postgres_repository import PublicationPersistenceUnavailable
from test_ux5_postgres_recovery import (
    ANALYST_CONTEXT, _app, _consume_process, _counts, _draft, _repository, _spawn, cluster, pg,  # noqa: F401 (fixtures)
)

# Fires inside COMMIT and reports the rows the transaction had written by then,
# so a rollback assertion cannot pass because nothing was ever written.
FAULT = """
    CREATE FUNCTION publication.intake_rows() RETURNS jsonb LANGUAGE sql AS $$
        SELECT jsonb_build_object(
            'inbox', (SELECT count(*) FROM publication.event_receipt),
            'jobs', (SELECT coalesce(jsonb_agg(status), '[]') FROM publication.publish_job),
            'reports_revoked', (SELECT coalesce(jsonb_agg(revoked), '[]') FROM publication.verified_report),
            'revoked_signatures', (SELECT count(*) FROM publication.revoked_signature),
            'audit', (SELECT count(*) FROM core.audit_event),
            'outbox', (SELECT count(*) FROM core.outbox WHERE producer = 'M08'))
    $$;
    CREATE FUNCTION publication.fail_intake() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER AS $$
    BEGIN
        RAISE EXCEPTION 'injected commit failure' USING DETAIL = publication.intake_rows()::text;
    END $$;
    CREATE CONSTRAINT TRIGGER fail_commit AFTER INSERT ON publication.event_receipt
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION publication.fail_intake();
"""


def _rows(pg):  # noqa: F811
    return pg.db.execute("SELECT publication.intake_rows()").fetchone()[0]


def _consume_with_failing_commit(pg, app, event):  # noqa: F811
    """Returns the stored rows before the attempt and those written when COMMIT failed."""
    pg.db.execute(FAULT)
    before, counts, state = _rows(pg), _counts(pg), app.repository.snapshot()
    with pytest.raises(PublicationPersistenceUnavailable) as caught:
        app.consumer.consume(event)
    assert (caught.value.status, caught.value.retryable) == (503, True) and "injected" not in str(caught.value)
    cause = caught.value.__context__
    assert isinstance(cause, psycopg.errors.RaiseException) and cause.diag.message_primary == "injected commit failure"
    assert _rows(pg) == before and _counts(pg) == counts
    # A rebuilt repository sees the state from before the event, field by field.
    assert _repository(pg.dsn).snapshot() == state
    pg.db.execute("DROP TRIGGER fail_commit ON publication.event_receipt")
    return before, json.loads(cause.diag.message_detail)


def _assert_altered_replay_is_refused(pg, event, **changes):  # noqa: F811
    """Same event_id with other content and a valid hash of its own."""
    payload = {**event["payload"], **changes}
    before, state = _counts(pg), _repository(pg.dsn).snapshot()
    with pytest.raises(ConflictError) as caught:
        _app(pg.dsn).consumer.consume({**event, "payload": payload, "payload_sha256": canonical_hash(payload)})
    assert caught.value.code == "inbox_payload_mismatch"
    assert _counts(pg) == before and _repository(pg.dsn).snapshot() == state


def test_signature_event_commit_failure_leaves_nothing_and_a_resend_publishes_once(pg):  # noqa: F811
    app = _app(pg.dsn)
    series = create_series(app.service, ANALYST_CONTEXT, "series:intake").data
    version, (event,) = _draft(pg.db, app, series["id"], 1)
    before, written = _consume_with_failing_commit(pg, app, event)
    assert before == {
        "inbox": 0, "jobs": [], "reports_revoked": [], "revoked_signatures": 0, "audit": before["audit"], "outbox": 0,
    }
    # Intake itself emits no M08 event; publication.created belongs to the publish transaction.
    assert written == {
        **before, "inbox": 1, "jobs": ["pending"], "reports_revoked": [False], "audit": before["audit"] + 1,
    }
    assert app.worker.run_once("worker").processed == 0

    # Two new processes receive the same event; only the first one has any effect.
    assert _spawn((_consume_process, pg.dsn, event), (_consume_process, pg.dsn, event)) == [("applied", 1), ("duplicate", 0)]
    state = _repository(pg.dsn).snapshot()
    assert list(state.publications_by_version) == [(TENANT, version["id"])]
    assert [(job.status, job.result_code) for job in state.jobs.values()] == [("complete", "published")]
    assert [item.event_type for item in state.outbox.values()] == ["publication.created"]
    assert _rows(pg) == {**written, "jobs": ["complete"], "audit": before["audit"] + 2, "outbox": 1}
    _assert_altered_replay_is_refused(pg, event, signed_file_sha256="d" * 64)


def test_revocation_event_commit_failure_leaves_nothing_and_a_resend_blocks_publication(pg):  # noqa: F811
    app = _app(pg.dsn)
    series = create_series(app.service, ANALYST_CONTEXT, "series:intake-revoked").data
    _, (event,) = _draft(pg.db, app, series["id"], 1)
    app.consumer.consume(event)
    revocation = revocation_event(event["aggregate_id"], event["payload"]["signature_id"])
    # Unlike the first event, this one changes rows that are already committed.
    before, written = _consume_with_failing_commit(pg, app, revocation)
    assert before == {
        "inbox": 1, "jobs": ["pending"], "reports_revoked": [False], "revoked_signatures": 0,
        "audit": before["audit"], "outbox": 0,
    }
    applied = {
        "inbox": 2, "jobs": ["dead_letter"], "reports_revoked": [True], "revoked_signatures": 1,
        "audit": before["audit"] + 1, "outbox": 0,
    }
    assert written == applied

    assert _spawn((_consume_process, pg.dsn, revocation), (_consume_process, pg.dsn, revocation)) == [
        ("applied", 0), ("duplicate", 0),
    ]
    state = _repository(pg.dsn).snapshot()
    assert _rows(pg) == applied and not state.publications
    assert [job.last_error_code for job in state.jobs.values()] == ["supporting_report_signature_revoked"]
    _assert_altered_replay_is_refused(pg, revocation, effective_at="2026-11-23T06:31:00Z")
