"""Durable synthetic People storage. Tenant state and command evidence commit together."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from longhao_platform.types import PlatformError

from .policy import Change, WorkAssignment, wire


@dataclass(frozen=True)
class Result:
    body: dict
    revision: int | None = None
    replayed: bool = False


@dataclass
class Projection:
    changes: dict[str, Change] = field(default_factory=dict)
    revisions: dict[str, int] = field(default_factory=dict)
    work: dict[str, WorkAssignment] = field(default_factory=dict)


class SQLitePeopleRepository:
    def __init__(self, path: Path | None = None):
        self._private_directory = TemporaryDirectory(prefix="longhao-synthetic-people-") if path is None else None
        self.path = Path(self._private_directory.name) / "people.sqlite3" if self._private_directory else path
        with self._connect() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS staff_work_projection (
                    tenant TEXT PRIMARY KEY, payload TEXT NOT NULL CHECK(json_valid(payload))
                );
                CREATE TABLE IF NOT EXISTS people_command (
                    sequence INTEGER PRIMARY KEY,
                    tenant TEXT NOT NULL, actor TEXT NOT NULL, operation TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL, digest TEXT NOT NULL,
                    resource_id TEXT NOT NULL, occurred_at TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    body TEXT NOT NULL CHECK(json_valid(body)), revision INTEGER,
                    UNIQUE(tenant, actor, operation, idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS people_command_by_tenant ON people_command(tenant, sequence);
                CREATE TRIGGER IF NOT EXISTS people_command_no_update
                BEFORE UPDATE ON people_command
                BEGIN SELECT RAISE(ABORT, 'immutable people command evidence'); END;
                CREATE TRIGGER IF NOT EXISTS people_command_no_delete
                BEFORE DELETE ON people_command
                BEGIN SELECT RAISE(ABORT, 'immutable people command evidence'); END;
            """)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10)
        try:
            yield connection
        finally:
            connection.close()

    def read(self, tenant: str) -> Projection:
        with self._connect() as connection:
            return self._projection(connection, tenant)

    def command(
        self, tenant: str, actor: str, operation: str, key: str, digest: str, at: datetime,
        apply: Callable[[Projection], Result],
    ) -> Result:
        with self._connect() as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            receipt = connection.execute(
                "SELECT digest, body, revision FROM people_command "
                "WHERE tenant = ? AND actor = ? AND operation = ? AND idempotency_key = ?",
                (tenant, actor, operation, key),
            ).fetchone()
            if receipt:
                if receipt[0] != digest:
                    raise PlatformError(409, "PEOPLE_IDEMPOTENCY_CONFLICT", "此重送識別碼已用於其他內容。")
                return Result(json.loads(receipt[1]), receipt[2], replayed=True)
            projection = self._projection(connection, tenant)
            result = apply(projection)
            if operation == "change_work":
                resource = result.body["report_version_id"]
                event_type = "people.work_" + result.body["history"][-1]["action"]
            else:
                resource = result.body["id"]
                event_type = "people.change_" + result.body["state"]
            connection.execute(
                "INSERT INTO staff_work_projection(tenant, payload) VALUES (?, ?) "
                "ON CONFLICT(tenant) DO UPDATE SET payload=excluded.payload",
                (tenant, json.dumps(asdict(projection), default=_encode, ensure_ascii=False)),
            )
            connection.execute(
                "INSERT INTO people_command(tenant, actor, operation, idempotency_key, digest, resource_id, "
                "occurred_at, event_type, body, revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (tenant, actor, operation, key, digest, resource, wire(at), event_type,
                 json.dumps(result.body, ensure_ascii=False), result.revision),
            )
            return result

    @staticmethod
    def _projection(connection: sqlite3.Connection, tenant: str) -> Projection:
        stored = connection.execute("SELECT payload FROM staff_work_projection WHERE tenant = ?", (tenant,)).fetchone()
        if not stored:
            return Projection()
        document = json.loads(stored[0])
        changes = {}
        for key, row in document["changes"].items():
            for field_name in ("effective_at", "proposed_at", "decided_at"):
                if row[field_name] is not None:
                    row[field_name] = datetime.fromisoformat(row[field_name])
            changes[key] = Change(**row)
        work = {}
        for key, row in document["work"].items():
            row["recusals"] = set(row["recusals"])
            work[key] = WorkAssignment(**row)
        return Projection(changes, document["revisions"], work)


def _encode(value):
    if isinstance(value, datetime):
        return wire(value)
    if isinstance(value, set):
        return sorted(value)
    raise TypeError(f"Unsupported People JSON value: {type(value).__name__}")
