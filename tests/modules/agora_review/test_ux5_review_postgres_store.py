"""M06 rollback cases that UX5-RESEARCH-DEV-12 left open, on the same disposable PostgreSQL cluster.

DEV-12 injects failures on core.outbox and core.audit_event, during COMMIT, for
two commands. These cases fail the inbox receipt, the audit row of an event, the
command receipt and the remaining COMMITs. Every step uses a new repository and
service, reads the raw rows as well, then sends the original key again.
"""
from __future__ import annotations

from collections import Counter

import psycopg
from psycopg import sql
import pytest

from conftest import (
    CANDIDATE_A, CANDIDATE_B, CASE_A, CASE_B, REPLACEMENT_CANDIDATE, TENANT, candidate_superseded_envelope,
    candidate_validated_envelope,
)
import test_ux5_postgres_recovery as dev12
from modules.agora_review import postgres_repository as adapter
from modules.agora_review.postgres_repository import AgoraReviewPersistenceUnavailable

cluster, pg = dev12.cluster, dev12.pg

INBOX, LEDGER, RESPONSE = "review.event_receipt", "core.idempotency_record", "review.command_response"
AUDIT, OUTBOX, NONCE = "core.audit_event", "core.outbox", "review.webhook_nonce"
# What the driver sees; the caller only ever gets AgoraReviewPersistenceUnavailable.
CAUSE = {
    "insert": psycopg.errors.RaiseException, "commit": psycopg.errors.RaiseException,
    "disconnect": psycopg.errors.AdminShutdown,
}


class _Fault:
    """A trigger that refuses the row at once, refuses it during COMMIT, or ends the session during COMMIT."""

    def __init__(self, pg, table, kind):
        self.db, self.table, self.kind = pg.db, sql.Identifier(*table.split(".")), kind
        fail = ("PERFORM pg_terminate_backend(pg_backend_pid()); PERFORM pg_sleep(5);" if kind == "disconnect" else "")
        # The sequence survives the rollback, so it proves that the fault was reached.
        self.db.execute(sql.SQL("""
            CREATE SEQUENCE review.fault_reached;
            CREATE FUNCTION review.fault() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER AS $$
            BEGIN
                PERFORM nextval('review.fault_reached');
                {}
                RAISE EXCEPTION 'injected failure';
            END $$;
            CREATE CONSTRAINT TRIGGER fault AFTER INSERT OR UPDATE ON {}
                DEFERRABLE INITIALLY {} FOR EACH ROW EXECUTE FUNCTION review.fault();
        """).format(sql.SQL(fail), self.table, sql.SQL("IMMEDIATE" if kind == "insert" else "DEFERRED")))
        self.enable(False)

    def enable(self, on):
        self.db.execute(sql.SQL("ALTER TABLE {} {} TRIGGER fault").format(self.table, sql.SQL("ENABLE" if on else "DISABLE")))

    def reached(self):
        return self.db.execute("SELECT CASE WHEN is_called THEN last_value ELSE 0 END FROM review.fault_reached").fetchone()[0]

    def refuses(self, action):
        before = self.reached()
        self.enable(True)
        try:
            with pytest.raises(AgoraReviewPersistenceUnavailable) as caught:
                action()
        finally:
            self.enable(False)
        assert isinstance(caught.value.__context__, CAUSE[self.kind]) and "injected" not in str(caught.value)
        assert self.reached() == before + 1


def _rows(pg):
    """Every row M06 can write, read by the administrator without RLS or the repository."""
    return {
        name: Counter(row for (row,) in pg.db.execute(
            sql.SQL("SELECT to_jsonb(t)::text FROM {} t").format(sql.Identifier(*name.split("."))),
        )) for name in adapter._INSERTED
    }


def _added(before, after):
    return {name: count for name in before if (count := after[name].total() - before[name].total())}


def _state(pg):
    return dev12._repository(pg.dsn).snapshot()


# AUDIT fails after the inbox receipt was written, so that receipt has to roll back as well.
@pytest.mark.parametrize("table", [INBOX, AUDIT])
@pytest.mark.parametrize("kind", CAUSE)
def test_failed_inbox_or_audit_write_leaves_no_trace_of_the_event(pg, table, kind):
    deferred = candidate_validated_envelope(CANDIDATE_B, CASE_B, sequence=3)
    app = dev12._app(pg.dsn)
    receipt = app.consumer._receipt(deferred, "retry", "sequence_gap", None)
    app.repository.atomic(lambda state: state.inbox.update({(TENANT, "M06", "M05", deferred["event_id"]): receipt}))
    fault = _Fault(pg, table, kind)
    created = {"review.case_file": 1, "review.candidate_projection": 1, AUDIT: 1}

    for envelope, result, added in (
        (candidate_validated_envelope(), "case_created", {**created, INBOX: 1}),
        (candidate_superseded_envelope(sequence=2), "case_marked_stale", {INBOX: 1, AUDIT: 1}),
        (deferred, "case_created", created),  # Its receipt exists already and is updated.
    ):
        rows, state = _rows(pg), _state(pg)
        fault.refuses(lambda: dev12._app(pg.dsn).consumer.consume(envelope))
        assert _rows(pg) == rows and _state(pg) == state

        applied = dev12._app(pg.dsn).consumer.consume(envelope)
        assert (applied.status, applied.result_code) == ("applied", result)
        once = _rows(pg)
        assert _added(rows, once) == added
        assert dev12._app(pg.dsn).consumer.consume(envelope).status == "duplicate"
        assert _rows(pg) == once

    state = _state(pg)
    assert state.cases.keys() == {(TENANT, CASE_A), (TENANT, CASE_B)}
    assert (state.cases[TENANT, CASE_A].version, state.cases[TENANT, CASE_A].stale) == (2, True)
    assert state.candidates[TENANT, CANDIDATE_A].superseded_by == REPLACEMENT_CANDIDATE
    assert {(item.status, item.result_code) for item in state.inbox.values()} == {
        ("applied", "case_created"), ("applied", "case_marked_stale"),
    }


_ALL = ("assign_review_case", "open_servant_conversation", "request_servant_revision", "receive_servant_revision")


@pytest.mark.parametrize(("table", "kind", "failing"), [
    (LEDGER, "insert", _ALL),
    (RESPONSE, "insert", _ALL),
    # DEV-12 already refuses the COMMIT of the other two commands.
    (RESPONSE, "commit", _ALL[:2]),
    (RESPONSE, "disconnect", _ALL),
])
def test_failed_receipt_write_or_commit_leaves_no_trace_of_the_command(pg, table, kind, failing):
    dev12._app(pg.dsn).consumer.consume(candidate_validated_envelope())
    fault, done = _Fault(pg, table, kind), {}
    commands = {
        "assign_review_case": (dev12._assign, {}),
        "open_servant_conversation": (dev12._converse, {"review.conversation": 1}),
        "request_servant_revision": (
            lambda app: dev12._revise(app, done["open_servant_conversation"].data), {"review.revision_request": 1, OUTBOX: 1},
        ),
        "receive_servant_revision": (
            lambda app: dev12._callback(app, dev12._callback_body(
                done["open_servant_conversation"].data, done["request_servant_revision"].data)),
            {"review.revision_result": 1, OUTBOX: 1, NONCE: 1},
        ),
    }
    for name, (command, added) in commands.items():
        # A verified webhook records its nonce in an earlier transaction of its own.
        nonce = {NONCE: 1} if NONCE in added else {}
        if name in failing:
            rows, state = _rows(pg), _state(pg)
            fault.refuses(lambda: command(dev12._app(pg.dsn)))
            after, restored = _rows(pg), _state(pg)
            # Only the separately committed refusal is new; no success audit is left.
            assert _added(rows, after) == {AUDIT: 1, **nonce}
            assert dev12._denied(pg)[-1] == (f"m06.{name}", "review_persistence_unavailable")
            assert all(after[key] == rows[key] for key in rows if key not in (AUDIT, NONCE))
            restored.webhook_nonces = state.webhook_nonces
            assert restored == state

        rows = _rows(pg)
        done[name] = command(dev12._app(pg.dsn))
        assert done[name].idempotency_replayed is False
        once = _rows(pg)
        assert _added(rows, once) == {**added, AUDIT: 1, LEDGER: 1, RESPONSE: 1}
        replayed = command(dev12._app(pg.dsn))
        assert (replayed.idempotency_replayed, replayed.data, replayed.etag) == (True, done[name].data, done[name].etag)
        assert _added(once, _rows(pg)) == nonce
        assert all(_rows(pg)[key] == once[key] for key in once if key != NONCE)

    assert _state(pg).cases[TENANT, CASE_A].version == 5
    assert len(dev12._denied(pg)) == len(failing)
