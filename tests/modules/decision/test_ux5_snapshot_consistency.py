"""UC-05 SQLite snapshot and transaction ownership regressions."""
from contextlib import closing
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/api/src"))

from modules.decision.repository import DecisionStore, SQLiteDecisionRepository  # noqa: E402


@pytest.fixture
def reader(tmp_path):
    with closing(SQLiteDecisionRepository(tmp_path / "decisions.sqlite")) as repository:
        yield repository


def _add_pair(store: DecisionStore) -> None:
    event = json.loads((ROOT / "events/examples/decision.case_changed.v1.json").read_text(encoding="utf-8"))
    store.audit_events.append({
        "id": "synthetic-audit", "tenant_id": event["tenant_id"],
        "decision_case_id": event["aggregate_id"], "correlation_id": event["correlation_id"],
    })
    store.outbox[event["event_id"]] = event


def _counts(store: DecisionStore) -> tuple[int, int]:
    return len(store.audit_events), len(store.outbox)


def test_snapshot_keeps_one_version_across_concurrent_commit(reader):
    db = reader._connection
    assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    with closing(SQLiteDecisionRepository(reader.database_path)) as writer:
        assert writer._connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        steps = []

        def interleave(sql):
            # SQLite traces a statement before it runs. _load has consumed the
            # audit cursor by the time it starts the outbox statement.
            if "FROM m05_decision_audit" in sql:
                steps.append("audit")
            elif "FROM m05_decision_outbox" in sql:
                writer.atomic(_add_pair)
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
        assert fresh == writer.snapshot()
