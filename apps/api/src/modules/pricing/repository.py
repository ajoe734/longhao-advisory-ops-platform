"""Fixed quote persistence port, snapshot codec and synthetic SQLite adapter."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import asdict
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Protocol
from uuid import UUID, uuid4

from longhao_platform.types import Command, CommandResult, PlatformError, Principal

from .quotes import FixedTerms, PlanEvidence, Quote, QuoteVersion, VerifiedPolicy, VerifiedReceipt, VerifiedReview


class QuoteReader(Protocol):
    journal: PricingJournal

    def load(self, version: int | None = None) -> tuple[Quote, UUID] | None: ...

    def refusals(self, customer: str, service: str) -> set[str]:
        """Every refusal of this service by this customer, whoever made the offer."""
        ...


class QuoteTransaction(QuoteReader, Protocol):
    """After live authorization, reserve the tenant key or return its completed result."""

    def bind_receipt(self, ref: str, digest: str) -> None: ...

    def replay(self, cmd: Command, fingerprint: str) -> CommandResult | None: ...

    def save(self, cmd: Command, fingerprint: str, quote: Quote, maker: UUID, status: str) -> CommandResult: ...


class QuoteRepository(Protocol):
    def read(self, principal: Principal, quote_id: UUID) -> AbstractContextManager[QuoteReader]: ...

    def write(self, principal: Principal, quote_id: UUID,
              apply: Callable[[QuoteTransaction], CommandResult]) -> CommandResult:
        """Run the entire authorized decision again on a retry. Return only after commit."""
        ...

    def pending_sends(self, tenant_id: UUID) -> list[tuple[UUID, int, UUID]]:
        """Committed sends the provider has not confirmed, as (quote, version, sender).

        One that was never handed over stops being pending once its version is replaced, withdrawn or
        answered. One that was handed over stays until its own result is recorded, whatever came later.
        """
        ...


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      default=lambda instant: instant.isoformat())


def _restore(document: str) -> Quote:
    state = json.loads(document)
    state["changes"] = tuple(state.get("changes", ()))
    snapshot = state.pop("snapshot")
    terms = snapshot.pop("terms")
    for name in ("service_start", "service_end"):
        terms[name] = date.fromisoformat(terms[name])
    for name in ("valid_from", "valid_until"):
        terms[name] = datetime.fromisoformat(terms[name])
    policy = snapshot.pop("policy")
    if policy is not None:
        for name in ("effective_from", "valid_until"):
            policy[name] = datetime.fromisoformat(policy[name])
        policy = VerifiedPolicy(**policy)
    snapshot["created_at"] = datetime.fromisoformat(snapshot["created_at"])
    state["updated_at"] = datetime.fromisoformat(state["updated_at"])
    for name in ("review", "withdrawal"):
        if (review := state[name]) is not None:
            review["decided_at"] = datetime.fromisoformat(review["decided_at"])
            review["fields"] = tuple(review.get("fields", ()))
            state[name] = VerifiedReview(**review)
    for receipt in state["receipts"]:
        receipt["occurred_at"] = datetime.fromisoformat(receipt["occurred_at"])
    state["receipts"] = tuple(VerifiedReceipt(**r) for r in state["receipts"])
    if (plan := state.get("plan")) is not None:
        state["plan"] = PlanEvidence(**plan)
    return Quote(snapshot=QuoteVersion(**snapshot, policy=policy, terms=FixedTerms(**terms)), **state)


class SQLiteQuoteRepository:
    """Local SQLite only. Keep the write lock from authorized load through the final receipt."""

    def __init__(self, path: Path):
        self.path = path
        with closing(sqlite3.connect(path, timeout=10)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS pricing_journal (
                    tenant_id TEXT NOT NULL, resource_id TEXT NOT NULL, kind TEXT NOT NULL,
                    version INTEGER NOT NULL, actor_id TEXT NOT NULL, command_key TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, document TEXT NOT NULL, recorded_at TEXT NOT NULL, outbox TEXT NOT NULL,
                    PRIMARY KEY (tenant_id,resource_id,kind,version), UNIQUE (tenant_id,command_key)
                );
                CREATE TRIGGER IF NOT EXISTS pricing_no_update BEFORE UPDATE ON pricing_journal
                    BEGIN SELECT RAISE(ABORT, 'immutable pricing journal'); END;
                CREATE TRIGGER IF NOT EXISTS pricing_no_delete BEFORE DELETE ON pricing_journal
                    BEGIN SELECT RAISE(ABORT, 'immutable pricing journal'); END;
                CREATE TABLE IF NOT EXISTS pricing_receipt (
                    tenant TEXT NOT NULL, evidence_id TEXT NOT NULL, digest TEXT NOT NULL,
                    PRIMARY KEY (tenant, evidence_id)
                );
                CREATE TABLE IF NOT EXISTS quote_head (
                    tenant TEXT NOT NULL, quote_id TEXT NOT NULL, version INTEGER NOT NULL,
                    PRIMARY KEY (tenant, quote_id)
                );
                CREATE TABLE IF NOT EXISTS quote_history (
                    tenant TEXT NOT NULL, quote_id TEXT NOT NULL, version INTEGER NOT NULL,
                    maker TEXT NOT NULL, digest TEXT NOT NULL, operation TEXT NOT NULL, evidence_id TEXT,
                    state TEXT NOT NULL CHECK (json_valid(state)),
                    PRIMARY KEY (tenant, quote_id, version),
                    FOREIGN KEY (tenant, quote_id) REFERENCES quote_head
                );
                CREATE INDEX IF NOT EXISTS quote_evidence
                    ON quote_history (tenant, operation, evidence_id) WHERE evidence_id IS NOT NULL;
                CREATE TRIGGER IF NOT EXISTS quote_history_no_update BEFORE UPDATE ON quote_history
                    BEGIN SELECT RAISE(ABORT, 'immutable quote history'); END;
                CREATE TRIGGER IF NOT EXISTS quote_history_no_delete BEFORE DELETE ON quote_history
                    BEGIN SELECT RAISE(ABORT, 'immutable quote history'); END;
                CREATE TABLE IF NOT EXISTS quote_command (
                    tenant TEXT NOT NULL, command_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    quote_id TEXT NOT NULL, version INTEGER NOT NULL, event_id TEXT,
                    response TEXT NOT NULL CHECK (json_valid(response)),
                    PRIMARY KEY (tenant, command_key),
                    FOREIGN KEY (tenant, quote_id, version) REFERENCES quote_history
                );
                CREATE TABLE IF NOT EXISTS quote_audit (
                    sequence INTEGER PRIMARY KEY, tenant TEXT NOT NULL, quote_id TEXT NOT NULL,
                    version INTEGER NOT NULL, record TEXT NOT NULL CHECK (json_valid(record)),
                    event_hash TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'quote',
                    history_id TEXT AS (CASE WHEN kind='quote' THEN quote_id END),
                    journal_id TEXT AS (CASE WHEN kind!='quote' THEN quote_id END),
                    UNIQUE (tenant, quote_id, kind, version),
                    FOREIGN KEY (tenant, history_id, version) REFERENCES quote_history,
                    FOREIGN KEY (tenant, journal_id, kind, version) REFERENCES pricing_journal
                );
                CREATE TABLE IF NOT EXISTS quote_outbox (
                    tenant TEXT NOT NULL, event_id TEXT NOT NULL, quote_id TEXT NOT NULL,
                    version INTEGER NOT NULL, event_type TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                    correlation_id TEXT NOT NULL, causation_id TEXT, occurred_at TEXT NOT NULL,
                    payload TEXT NOT NULL CHECK (json_valid(payload)), payload_sha256 TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'quote',
                    history_id TEXT AS (CASE WHEN kind='quote' THEN quote_id END),
                    journal_id TEXT AS (CASE WHEN kind!='quote' THEN quote_id END),
                    PRIMARY KEY (tenant, event_id), UNIQUE (tenant, quote_id, kind, version),
                    FOREIGN KEY (tenant, history_id, version) REFERENCES quote_history,
                    FOREIGN KEY (tenant, journal_id, kind, version) REFERENCES pricing_journal
                );
            """)

    def read(self, principal: Principal, quote_id: UUID) -> AbstractContextManager[QuoteReader]:
        return self._transaction(principal, quote_id, write=False)

    def write(self, principal: Principal, quote_id: UUID,
              apply: Callable[[QuoteTransaction], CommandResult]) -> CommandResult:
        with self._transaction(principal, quote_id, write=True) as tx:
            return apply(tx)

    def pending_sends(self, tenant_id: UUID) -> list[tuple[UUID, int, UUID]]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            waiting = db.execute("""
                SELECT q.quote_id, q.version, json_extract(a.record,'$.actor_id')
                FROM quote_head q
                JOIN quote_history h USING (tenant, quote_id, version)
                JOIN quote_history s ON (s.tenant,s.quote_id,s.digest) = (q.tenant,q.quote_id,h.digest)
                                    AND s.operation='send_quote'
                JOIN quote_audit a ON (a.tenant,a.quote_id,a.version,a.kind) = (s.tenant,s.quote_id,s.version,'quote')
                WHERE q.tenant=? AND json_extract(h.state,'$.withdrawal') IS NULL AND NOT EXISTS (
                    SELECT 1 FROM json_each(h.state,'$.receipts') r
                    WHERE json_extract(r.value,'$.outcome')<>'unknown') AND NOT EXISTS (
                    SELECT 1 FROM pricing_journal j
                    WHERE j.tenant_id=q.tenant AND j.resource_id=q.quote_id AND j.kind='delivery'
                      AND json_extract(j.document,'$.digest')=h.digest)
                ORDER BY a.sequence
            """, (str(tenant_id),)).fetchall()
            handed_over = db.execute("""
                SELECT j.resource_id, json_extract(j.document,'$.version'), j.actor_id
                FROM pricing_journal j
                WHERE j.tenant_id=? AND j.kind='delivery' AND json_extract(j.document,'$.outcome') IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM pricing_journal d
                    WHERE (d.tenant_id,d.resource_id,d.kind) = (j.tenant_id,j.resource_id,j.kind)
                      AND json_extract(d.document,'$.digest')=json_extract(j.document,'$.digest')
                      AND json_extract(d.document,'$.outcome') IS NOT NULL)
                ORDER BY j.recorded_at, j.resource_id
            """, (str(tenant_id),)).fetchall()
        return [(UUID(quote_id), version, UUID(sender)) for quote_id, version, sender in [*waiting, *handed_over]]

    @contextmanager
    def _transaction(self, principal: Principal, quote_id: UUID, *, write: bool) -> Iterator[_Transaction]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield _Transaction(db, principal, quote_id)


class _Transaction:
    def __init__(self, db: sqlite3.Connection, principal: Principal, quote_id: UUID):
        self.db = db
        self.actor = str(principal.actor_id)
        self.tenant = str(principal.tenant_id)
        self.key = (self.tenant, str(quote_id))
        self.journal = PricingJournal(db, self.tenant, self.actor, quote_id, emit=self._emit_journal)

    def load(self, version: int | None = None) -> tuple[Quote, UUID] | None:
        row = self.db.execute(
            "SELECT h.state, h.maker FROM quote_head q JOIN quote_history h USING (tenant, quote_id) "
            "WHERE q.tenant=? AND q.quote_id=? AND h.version=coalesce(?, q.version)",
            (*self.key, version),
        ).fetchone()
        return (_restore(row[0]), UUID(row[1])) if row else None

    def replay(self, cmd: Command, fingerprint: str) -> CommandResult | None:
        row = self.db.execute(
            "SELECT fingerprint, version, response, event_id FROM quote_command WHERE tenant=? AND command_key=?",
            (self.tenant, cmd.idempotency_key),
        ).fetchone()
        if not row:
            return None
        if row[0] != fingerprint:
            raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
        return CommandResult(cmd.aggregate_id, row[1], json.loads(row[2]), (UUID(row[3]),) if row[3] else (), True)

    def save(self, cmd: Command, fingerprint: str, quote: Quote, maker: UUID, status: str) -> CommandResult:
        response = {"number": quote.snapshot.number, "digest": quote.snapshot.digest, "status": status}
        event_ids = ()
        # Exact duplicate evidence under a fresh key: remember the result without a second business event.
        if quote.version != cmd.expected_version:
            self._advance(cmd, quote, maker)
            event_id = uuid4()
            self._record(cmd, quote, event_id, response)
            event_ids = (event_id,)
        self.db.execute(
            "INSERT INTO quote_command (tenant, command_key, fingerprint, quote_id, version, event_id, response) "
            "VALUES (?,?,?,?,?,?,?)",
            (self.tenant, cmd.idempotency_key, fingerprint, self.key[1], quote.version,
             str(event_ids[0]) if event_ids else None, _json(response)),
        )
        return CommandResult(cmd.aggregate_id, quote.version, response, event_ids)

    def bind_receipt(self, ref, digest):
        self.db.execute("INSERT INTO pricing_receipt VALUES (?,?,?) ON CONFLICT DO NOTHING",
                        (self.tenant, ref, digest))
        if self.db.execute("SELECT digest FROM pricing_receipt WHERE tenant=? AND evidence_id=?",
                           (self.tenant, ref)).fetchone() != (digest,):
            raise PlatformError(409, "QUOTE_EVIDENCE_REUSED")

    def refusals(self, customer, service):
        return {row[0] for row in self.db.execute("""
            SELECT DISTINCT json_extract(r.value,'$.evidence_id')
            FROM quote_history h, json_each(h.state,'$.receipts') r
            WHERE h.tenant=? AND h.operation='receive_quote_receipt'
              AND json_extract(h.state,'$.snapshot.customer_id')=?
              AND json_extract(h.state,'$.snapshot.terms.service_code')=?
              AND json_extract(r.value,'$.outcome')='rejected'
        """, (self.tenant, customer, service))}

    def _advance(self, cmd: Command, quote: Quote, maker: UUID) -> None:
        evidence_id = cmd.payload.get("evidence_id")
        digest = quote.snapshot.digest
        if cmd.name == "receive_quote_receipt":
            self.bind_receipt(evidence_id, digest)
        # Same-snapshot contradictions must reach Quote.receive and be kept. Never rebind
        # an upstream original to a different version, recipient or aggregate.
        if evidence_id and self.db.execute(
            "SELECT 1 FROM quote_history WHERE tenant=? AND operation=? AND evidence_id=? AND digest<>?",
            (self.tenant, cmd.name, evidence_id, digest),
        ).fetchone():
            raise PlatformError(409, "QUOTE_EVIDENCE_REUSED")
        if cmd.expected_version == 0:
            changed = self.db.execute(
                "INSERT INTO quote_head (tenant, quote_id, version) VALUES (?,?,?) ON CONFLICT DO NOTHING",
                (*self.key, quote.version),
            )
        else:
            changed = self.db.execute(
                "UPDATE quote_head SET version=? WHERE tenant=? AND quote_id=? AND version=?",
                (quote.version, *self.key, cmd.expected_version),
            )
        if changed.rowcount != 1:
            raise PlatformError(412, "STALE_AGGREGATE_VERSION")
        self.db.execute(
            "INSERT INTO quote_history (tenant, quote_id, version, maker, digest, operation, evidence_id, state) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (*self.key, quote.version, str(maker), digest, cmd.name, evidence_id, _json(asdict(quote))),
        )

    def _record(self, cmd: Command, quote: Quote, event_id: UUID, response: dict) -> None:
        self._emit(cmd, quote.version, quote.updated_at, event_id, response, "quote", "pricing.quote_changed")

    def _emit_journal(self, kind, key, version, now, correlation, event):
        cmd = Command("record_" + kind, "pricing_" + kind, UUID(self.key[1]), version - 1, key, {},
                      correlation_id=correlation)
        self._emit(cmd, version, now, UUID(event["id"]), event, kind, event["type"])

    def _emit(self, cmd, version, now, event_id, response, kind, event_type):
        previous = self.db.execute(
            "SELECT event_hash FROM quote_audit WHERE tenant=? ORDER BY sequence DESC LIMIT 1", (self.tenant,),
        ).fetchone()
        audit = _json({
            "tenant_id": self.tenant, "event_id": str(uuid4()), "actor_id": self.actor, "action": cmd.name,
            "resource_type": cmd.aggregate_type, "resource_id": self.key[1], "version": version,
            "correlation_id": str(cmd.correlation_id), "outcome": "success", "classification": "personal",
            "redacted_changes": {kind: "changed"}, "occurred_at": now,
            "prior_hash": previous[0] if previous else None,
        })
        self.db.execute(
            "INSERT INTO quote_audit (tenant, quote_id, version, record, event_hash, kind) VALUES (?,?,?,?,?,?)",
            (*self.key, version, audit, sha256(audit.encode()).hexdigest(), kind),
        )
        payload = _json(response)
        self.db.execute(
            "INSERT INTO quote_outbox (tenant, event_id, quote_id, version, event_type, correlation_id, "
            "causation_id, occurred_at, payload, payload_sha256, kind) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (self.tenant, str(event_id), self.key[1], version, event_type,
             str(cmd.correlation_id), str(cmd.causation_id) if cmd.causation_id else None,
             now.isoformat(), payload, sha256(payload.encode()).hexdigest(), kind),
        )


class _StaleSnapshot(Exception):
    """Retry a reservation conflict in a fresh serializable transaction."""


class PricingJournal:
    """Append one document and emit its audit and outbox records in the same transaction."""

    def __init__(self, db, tenant, actor, resource, *, emit, postgres=False):
        self.db, self.tenant, self.actor, self.resource = db, str(tenant), str(actor), str(resource)
        self.emit, self.postgres = emit, postgres

    def query(self, statement, params):
        if self.postgres:
            statement = statement.replace("pricing_journal", "contract.pricing_journal").replace("?", "%s")
        return self.db.execute(statement, params)

    def entries(self, kind):
        rows = self.query(
            "SELECT document FROM pricing_journal WHERE tenant_id=? AND resource_id=? AND kind=? ORDER BY version",
            (self.tenant, self.resource, kind))
        return [json.loads(row[0]) for row in rows]

    def append(self, kind, key, expected, document, now, correlation):
        data = _json(document)
        fingerprint = sha256(_json([self.actor, self.resource, kind, expected, data]).encode()).hexdigest()
        previous = self.query("SELECT fingerprint,version FROM pricing_journal WHERE tenant_id=? AND command_key=?",
                              (self.tenant, key)).fetchone()
        if previous:
            if previous[0] != fingerprint:
                raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
            return previous[1], True
        version = self.query("SELECT count(*) FROM pricing_journal WHERE tenant_id=? AND resource_id=? AND kind=?",
                             (self.tenant, self.resource, kind)).fetchone()[0]
        if expected is not None and expected != version:
            raise PlatformError(412, "STALE_AGGREGATE_VERSION")
        event = _json({"id": str(uuid4()), "type": "pricing." + kind, "resource": self.resource,
                       "version": version + 1, "correlation_id": str(correlation)})
        if self.query("""
            INSERT INTO pricing_journal
            (tenant_id,resource_id,kind,version,actor_id,command_key,fingerprint,document,recorded_at,outbox)
            VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING
        """, (self.tenant, self.resource, kind, version + 1, self.actor, key, fingerprint, data,
              now.isoformat(), event)).rowcount != 1:
            raise _StaleSnapshot()
        self.emit(kind, key, version + 1, now, correlation, json.loads(event))
        return version + 1, False
