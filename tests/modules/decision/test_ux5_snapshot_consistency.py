"""UC-05 SQLite snapshot and transaction ownership regressions."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "apps/api/src") not in sys.path:
    sys.path.insert(0, str(ROOT / "apps/api/src"))

from modules.decision.repository import DecisionStore, SQLiteDecisionRepository  # noqa: E402


@pytest.fixture
def reader(tmp_path):
    with closing(SQLiteDecisionRepository(tmp_path / "decisions.sqlite")) as repository:
        yield repository


@pytest.fixture
def wal_writer(reader):
    assert reader._connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    with closing(SQLiteDecisionRepository(reader.database_path)) as writer:
        assert writer._connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        yield writer


def _add_pair(store: DecisionStore) -> None:
    event = json.loads((ROOT / "events/examples/decision.case_changed.v1.json").read_text(encoding="utf-8"))
    store.audit_events.append({
        "id": "synthetic-audit", "tenant_id": event["tenant_id"],
        "decision_case_id": event["aggregate_id"], "correlation_id": event["correlation_id"],
    })
    store.outbox[event["event_id"]] = event


def _counts(store: DecisionStore) -> tuple[int, int]:
    return len(store.audit_events), len(store.outbox)


def test_snapshot_keeps_one_version_across_concurrent_commit(reader, wal_writer):
    db = reader._connection
    steps = []

    def interleave(sql):
        # SQLite traces a statement before it runs. _load has consumed the
        # audit cursor by the time it starts the outbox statement.
        if "FROM m05_decision_audit" in sql:
            steps.append("audit")
        elif "FROM m05_decision_outbox" in sql:
            wal_writer.atomic(_add_pair)
            steps.append("committed before outbox")

    db.set_trace_callback(interleave)
    try:
        snapshot = reader.snapshot()
    finally:
        db.set_trace_callback(None)

    # sqlite3 suppresses trace callback exceptions. Check the commit here.
    assert steps == ["audit", "committed before outbox"]
    assert _counts(snapshot) == (0, 0)
    assert not db.in_transaction
    fresh = reader.snapshot()
    assert _counts(fresh) == (1, 1)
    assert fresh == wal_writer.snapshot()


def _fail_callback(store):
    _add_pair(store)
    raise RuntimeError("synthetic callback failure")


def _assert_recovered(reader):
    assert not reader._connection.in_transaction
    assert reader.snapshot() == DecisionStore()
    reader.atomic(_add_pair)
    assert reader.read(_counts) == (1, 1)
    assert not reader._connection.in_transaction


def test_callback_failure_releases_transaction_and_discards_changes(reader):
    with pytest.raises(RuntimeError, match="synthetic callback failure"):
        reader.read(_fail_callback)
    _assert_recovered(reader)


def _assert_load_denied(reader):
    db = reader._connection
    denied = []

    def deny_outbox(action, table, column, database, source):
        if action == sqlite3.SQLITE_READ and table == "m05_decision_outbox":
            denied.append(db.in_transaction)
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    db.set_authorizer(deny_outbox)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="m05_decision_outbox"):
            reader.snapshot()
    finally:
        db.set_authorizer(None)
    assert denied == [True]


def test_load_failure_releases_transaction_before_next_write(reader):
    _assert_load_denied(reader)
    _assert_recovered(reader)


def test_load_failure_preserves_pending_rows_until_caller_rollback(reader):
    db = reader._connection
    db.execute("BEGIN IMMEDIATE")
    pending = DecisionStore()
    _add_pair(pending)
    reader._write(pending)

    assert reader.snapshot() == pending
    _assert_load_denied(reader)
    assert db.in_transaction
    assert reader.snapshot() == pending
    db.rollback()
    _assert_recovered(reader)


def test_reentrant_reads_keep_outer_snapshot_until_callback_returns(reader, wal_writer):
    def inspect(store):
        wal_writer.atomic(_add_pair)
        assert reader.snapshot() == store
        with pytest.raises(RuntimeError, match="synthetic callback failure"):
            reader.read(_fail_callback)
        assert reader._connection.in_transaction
        return reader.read(_counts)

    assert reader.read(inspect) == (0, 0)
    assert reader.read(_counts) == (1, 1)


def test_nested_reads_leave_commit_to_atomic(reader):
    def write(store):
        assert reader.snapshot() == store
        with pytest.raises(RuntimeError, match="synthetic callback failure"):
            reader.read(_fail_callback)
        assert reader._connection.in_transaction
        _add_pair(store)

    reader.atomic(write)
    assert not reader._connection.in_transaction
    assert reader.read(_counts) == (1, 1)


def test_same_connection_write_cannot_take_over_read_transaction(reader):
    def try_write(store):
        with pytest.raises(sqlite3.OperationalError, match="within a transaction"):
            reader.atomic(_add_pair)
        assert reader._connection.in_transaction
        assert reader.snapshot() == store

    reader.read(try_write)
    _assert_recovered(reader)
