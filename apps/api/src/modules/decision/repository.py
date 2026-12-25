"""Durable local storage for the UC-05 Decision Inbox.

The production proposal maps these records to M05-owned PostgreSQL tables.  The
synthetic adapter uses SQLite so a process restart exercises the same atomic
boundary: a decision case, its source/idempotency receipts, its audit record,
and its outbox fact either all commit or none do.  SQLite is deliberately a
local adapter only; it is not a provider integration or a production database
substitute.
"""
from __future__ import annotations

from contextlib import nullcontext
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from threading import RLock
from typing import Any, Callable, TypeVar

from modules.pantheon_intake.domain import wire_time

from .intake import PortfolioSource
from .member_portfolio import MemberPortfolioBinding


@dataclass
class DecisionStore:
    cases: dict[str, Any] = field(default_factory=dict)
    events: dict[tuple[str, str], Any] = field(default_factory=dict)
    # event ID, payload digest and the time this receipt was made
    ingest_keys: dict[tuple[str, str, str], tuple[str, str, str]] = field(default_factory=dict)
    source_quarantine: dict[tuple[str, str, str], dict[str, Any]] = field(default_factory=dict)
    receipts: dict[tuple[str, str, str], tuple[str, dict[str, Any]]] = field(default_factory=dict)
    audit_events: list[dict[str, Any]] = field(default_factory=list)
    outbox: dict[str, dict[str, Any]] = field(default_factory=dict)


T = TypeVar("T")


class InMemoryDecisionRepository:
    """Copy-on-write adapter for unit tests that do not need restart recovery."""

    is_fake = True

    def __init__(self) -> None:
        self._store = DecisionStore()
        self._lock = RLock()

    def atomic(self, callback: Callable[[DecisionStore], T]) -> T:
        with self._lock:
            candidate = deepcopy(self._store)
            result = callback(candidate)
            self._store = candidate
            return deepcopy(result)

    def read(self, callback: Callable[[DecisionStore], T]) -> T:
        with self._lock:
            return deepcopy(callback(deepcopy(self._store)))

    def snapshot(self) -> DecisionStore:
        return self.read(lambda store: store)

    def has_event(self, tenant_id: str, event_id: str) -> bool:
        return self.read(lambda store: (tenant_id, event_id) in store.events)


class SQLiteDecisionRepository:
    """SQLite-backed local repository with explicit deduplication constraints."""

    is_fake = False

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self.database_path, check_same_thread=False, isolation_level=None)
        self._connection.row_factory = sqlite3.Row
        self._lock = RLock()
        self._initialize()

    def _initialize(self) -> None:
        with self._lock:
            self._connection.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE IF NOT EXISTS m05_decision_case (
                    tenant_id TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    case_id TEXT NOT NULL UNIQUE,
                    payload_sha256 TEXT NOT NULL,
                    case_json TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, event_id)
                );
                CREATE TABLE IF NOT EXISTS m05_decision_ingest_receipt (
                    tenant_id TEXT NOT NULL,
                    integration_actor_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    received_at TEXT,
                    PRIMARY KEY (tenant_id, integration_actor_id, idempotency_key)
                );
                CREATE TABLE IF NOT EXISTS m05_decision_source_quarantine (
                    tenant_id TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    quarantine_json TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, event_id, payload_sha256)
                );
                CREATE TABLE IF NOT EXISTS m05_decision_action_receipt (
                    tenant_id TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, actor_id, idempotency_key)
                );
                CREATE TABLE IF NOT EXISTS m05_decision_audit (
                    audit_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    event_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS m05_decision_outbox (
                    event_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    aggregate_id TEXT NOT NULL,
                    aggregate_version INTEGER NOT NULL,
                    event_json TEXT NOT NULL
                );
                """
            )
            # Databases written before receipts kept their own time.
            columns = {row["name"] for row in self._connection.execute("PRAGMA table_info(m05_decision_ingest_receipt)")}
            if "received_at" not in columns:
                self._connection.execute("ALTER TABLE m05_decision_ingest_receipt ADD COLUMN received_at TEXT")

    def atomic(self, callback: Callable[[DecisionStore], T]) -> T:
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                store = self._load()
                result = callback(store)
                self._write(store)
                self._connection.execute("COMMIT")
            except Exception:
                self._connection.execute("ROLLBACK")
                raise
            return deepcopy(result)

    def read(self, callback: Callable[[DecisionStore], T]) -> T:
        with self._lock:
            # Pin all SELECTs to one snapshot without reserving the writer lock.
            # A nested read borrows its caller's transaction and must not end it.
            db = self._connection
            owns_transaction = not db.in_transaction
            with db if owns_transaction else nullcontext():
                if owns_transaction:
                    db.execute("BEGIN")
                return deepcopy(callback(self._load()))

    def snapshot(self) -> DecisionStore:
        return self.read(lambda store: store)

    def has_event(self, tenant_id: str, event_id: str) -> bool:
        return self.read(lambda store: (tenant_id, event_id) in store.events)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def _load(self) -> DecisionStore:
        # Importing the case class here avoids a module-import cycle with the
        # service that owns its behavior.
        from .service import DecisionCase

        store = DecisionStore()
        for row in self._connection.execute("SELECT tenant_id, event_id, case_json FROM m05_decision_case"):
            case = _case_from_json(json.loads(row["case_json"]), DecisionCase)
            store.cases[case.id] = case
            store.events[(row["tenant_id"], row["event_id"])] = case
        for row in self._connection.execute("SELECT * FROM m05_decision_ingest_receipt"):
            known = store.events.get((row["tenant_id"], row["event_id"]))
            store.ingest_keys[(row["tenant_id"], row["integration_actor_id"], row["idempotency_key"])] = (
                row["event_id"], row["payload_sha256"],
                row["received_at"] or (wire_time(known.received_at) if known else ""),
            )
        for row in self._connection.execute("SELECT tenant_id, event_id, payload_sha256, quarantine_json FROM m05_decision_source_quarantine"):
            store.source_quarantine[(row["tenant_id"], row["event_id"], row["payload_sha256"])] = json.loads(row["quarantine_json"])
        for row in self._connection.execute("SELECT tenant_id, actor_id, idempotency_key, fingerprint, response_json FROM m05_decision_action_receipt"):
            store.receipts[(row["tenant_id"], row["actor_id"], row["idempotency_key"])] = (
                row["fingerprint"], json.loads(row["response_json"]),
            )
        store.audit_events = [json.loads(row["event_json"]) for row in self._connection.execute(
            "SELECT event_json FROM m05_decision_audit ORDER BY rowid"
        )]
        store.outbox = {
            row["event_id"]: json.loads(row["event_json"])
            for row in self._connection.execute("SELECT event_id, event_json FROM m05_decision_outbox")
        }
        return store

    def _write(self, store: DecisionStore) -> None:
        # The service hands this adapter an aggregate snapshot.  Replacing its
        # own narrow tables in one SQLite transaction keeps every derived
        # receipt/audit/outbox row consistent without reaching into M05/M06
        # owned repositories.
        for table in (
            "m05_decision_case", "m05_decision_ingest_receipt", "m05_decision_source_quarantine",
            "m05_decision_action_receipt", "m05_decision_audit", "m05_decision_outbox",
        ):
            self._connection.execute(f"DELETE FROM {table}")
        self._connection.executemany(
            "INSERT INTO m05_decision_case (tenant_id, event_id, case_id, payload_sha256, case_json) VALUES (?, ?, ?, ?, ?)",
            [
                (case.source.tenant_id, case.event["event_id"], case.id, case.event["payload_sha256"], _dump(_case_to_json(case)))
                for case in store.cases.values()
            ],
        )
        self._connection.executemany(
            "INSERT INTO m05_decision_ingest_receipt (tenant_id, integration_actor_id, idempotency_key, event_id, payload_sha256, received_at) VALUES (?, ?, ?, ?, ?, ?)",
            [(tenant, actor, key, *receipt) for (tenant, actor, key), receipt in store.ingest_keys.items()],
        )
        self._connection.executemany(
            "INSERT INTO m05_decision_source_quarantine (tenant_id, event_id, payload_sha256, quarantine_json) VALUES (?, ?, ?, ?)",
            [(tenant, event_id, digest, _dump(value)) for (tenant, event_id, digest), value in store.source_quarantine.items()],
        )
        self._connection.executemany(
            "INSERT INTO m05_decision_action_receipt (tenant_id, actor_id, idempotency_key, fingerprint, response_json) VALUES (?, ?, ?, ?, ?)",
            [(tenant, actor, key, fingerprint, _dump(value)) for (tenant, actor, key), (fingerprint, value) in store.receipts.items()],
        )
        self._connection.executemany(
            "INSERT INTO m05_decision_audit (audit_id, tenant_id, event_json) VALUES (?, ?, ?)",
            [(str(value["id"]), str(value["tenant_id"]), _dump(value)) for value in store.audit_events],
        )
        self._connection.executemany(
            "INSERT INTO m05_decision_outbox (event_id, tenant_id, event_type, aggregate_id, aggregate_version, event_json) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (event_id, str(value["tenant_id"]), str(value["event_type"]), str(value["aggregate_id"]), int(value["aggregate_version"]), _dump(value))
                for event_id, value in store.outbox.items()
            ],
        )


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _case_to_json(case: Any) -> dict[str, Any]:
    source = case.source
    binding = source.member_binding
    return {
        "id": case.id,
        "source": {
            "tenant_id": source.tenant_id,
            "integration_actor_id": source.integration_actor_id,
            "kind": source.kind,
            "portfolio_ref": source.portfolio_ref,
            "agent_ref": source.agent_ref,
            "owner_ref": source.owner_ref,
            "pool_ref": source.pool_ref,
            "research_actor_ids": sorted(source.research_actor_ids),
            "member_binding": _binding_to_json(binding) if binding else None,
        },
        "event": case.event,
        "changes": case.changes,
        "received_at": wire_time(case.received_at),
        "updated_at": wire_time(case.updated_at),
        "state": case.state,
        "version": case.version,
        "owner_actor_id": case.owner_actor_id,
        "candidate_id": case.candidate_id,
        "review_case_id": case.review_case_id,
        "assigned_analyst_id": case.assigned_analyst_id,
        "linked_research": case.linked_research,
        "conflicts": case.conflicts,
        "timeline": case.timeline,
        "source_block": case.source_block,
        "source_history": case.source_history,
        "evidence_requests": case.evidence_requests,
        "superseded_versions": case.superseded_versions,
        "event_received_at": wire_time(case.event_received_at) if case.event_received_at else None,
        "deadline": case.deadline,
        "anomaly_notes": case.anomaly_notes,
    }


def _case_from_json(value: dict[str, Any], case_type: type[Any]) -> Any:
    raw_source = value["source"]
    source = PortfolioSource(
        raw_source["tenant_id"], raw_source["integration_actor_id"], raw_source["kind"], raw_source["portfolio_ref"],
        raw_source["agent_ref"], raw_source["owner_ref"], raw_source["pool_ref"],
        frozenset(raw_source["research_actor_ids"]), _binding_from_json(raw_source["member_binding"]),
    )
    return case_type(
        id=value["id"], source=source, event=value["event"], changes=value["changes"],
        received_at=_parse_time(value["received_at"]), updated_at=_parse_time(value["updated_at"]),
        state=value["state"], version=value["version"], owner_actor_id=value["owner_actor_id"],
        candidate_id=value["candidate_id"], review_case_id=value["review_case_id"],
        assigned_analyst_id=value["assigned_analyst_id"], linked_research=value["linked_research"],
        conflicts=value["conflicts"], timeline=value["timeline"],
        source_block=value.get("source_block"), source_history=value.get("source_history", []),
        evidence_requests=value.get("evidence_requests", []), superseded_versions=value.get("superseded_versions", []),
        event_received_at=_parse_time(value["event_received_at"]) if value.get("event_received_at") else None,
        deadline=value.get("deadline"), anomaly_notes=value.get("anomaly_notes", []),
    )


def _binding_to_json(binding: MemberPortfolioBinding) -> dict[str, Any]:
    result = asdict(binding)
    result["revoked_at"] = wire_time(binding.revoked_at) if binding.revoked_at else None
    result["effective_from"] = wire_time(binding.effective_from)
    result["effective_until"] = wire_time(binding.effective_until) if binding.effective_until else None
    return result


def _binding_from_json(value: dict[str, Any] | None) -> MemberPortfolioBinding | None:
    if value is None:
        return None
    return MemberPortfolioBinding(
        **{**value, "revoked_at": _parse_time(value["revoked_at"]) if value.get("revoked_at") else None,
           "effective_from": _parse_time(value["effective_from"]),
           "effective_until": _parse_time(value["effective_until"]) if value["effective_until"] else None}
    )


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
