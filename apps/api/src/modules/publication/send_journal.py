"""Out-of-band send journal for M08 outbox delivery.

Stored outside the publication database restore set so rolling back PostgreSQL
cannot grant a previously attempted event permission to send again. An absent,
corrupt, uninitialized, locked, or contradictory journal never authorizes a
send: the worker stops automatic delivery and records an inspectable error.

Only a fresh deployment may call :meth:`SendJournal.provision`. Workers and
command writers never auto-create the file or recreate missing tables.
"""
from __future__ import annotations

from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from threading import Lock
from typing import Iterator

from .domain import OutboxEvent, canonical_hash, new_id

_SCHEMA_VERSION = "1"
_REQUIRED_TABLES = frozenset({"m08_journal_meta", "m08_envelope", "m08_started"})


class SendJournalError(Exception):
    """Raised whenever the out-of-band journal cannot authorize an outbox action."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class DispatchClaim:
    """Durable claim bound to one business action slot and one event hash.

    ``mode="lookup_only"`` carries the ticket observed before calling the
    broker's lookup endpoint. :meth:`SendJournal.reclaim_for_confirmed_resend`
    performs a compare-and-swap on that exact ticket so a stale
    ``confirmed_not_sent`` reply can never authorize a second send.
    """

    action_slot: str
    event_hash: str
    mode: str
    ticket: str
    confirmed_accepted: bool = False


class SendJournal:
    """Durable SQLite send journal shared by all M08 writers and workers."""

    def __init__(
        self,
        *,
        file: Path | str | None = None,
        synthetic: bool = False,
        lock_timeout_seconds: float = 5.0,
    ) -> None:
        if synthetic != (file is None):
            raise ValueError("provide a persistent journal file or explicitly request synthetic memory")
        if lock_timeout_seconds < 0:
            raise ValueError("lock_timeout_seconds must be non-negative")
        self.is_fake: bool = synthetic
        self._lock_timeout_seconds = float(lock_timeout_seconds)
        self._lock = Lock()
        if file is not None:
            path = Path(file)
            if path.is_dir():
                raise ValueError("send journal path must be a file, not a directory")
            self.path: Path | None = path
            self._uri: str | None = path.as_uri() + "?mode=rw"
            self._memory: sqlite3.Connection | None = None
        else:
            self.path = None
            self._uri = None
            self._memory = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
            self._memory.execute("BEGIN IMMEDIATE")
            try:
                self._initialize(self._memory)
                self._memory.execute("COMMIT")
            except BaseException:
                if self._memory.in_transaction:
                    self._memory.execute("ROLLBACK")
                raise

    @staticmethod
    def _initialize(db: sqlite3.Connection) -> None:
        # Called only by provision() or synthetic in-memory construction.
        # Normal runtime transactions never create or repair missing tables.
        db.execute("CREATE TABLE m08_journal_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT INTO m08_journal_meta (key, value) VALUES ('schema_version', ?)", (_SCHEMA_VERSION,))
        db.execute("INSERT INTO m08_journal_meta (key, value) VALUES ('journal_id', ?)", (new_id(),))
        db.execute(
            "CREATE TABLE m08_envelope ("
            "event_hash TEXT PRIMARY KEY, "
            "envelope_digest TEXT NOT NULL, "
            "identity_digest TEXT NOT NULL, "
            "action_slot TEXT NOT NULL"
            ")"
        )
        db.execute(
            "CREATE TABLE m08_started ("
            "action_slot TEXT PRIMARY KEY, "
            "event_hash TEXT NOT NULL, "
            "ticket TEXT NOT NULL, "
            "confirmed INTEGER NOT NULL DEFAULT 0"
            ")"
        )

    @classmethod
    def provision(cls, file: Path | str) -> Path:
        """Explicit one-time setup for a new, empty deployment before first use.

        Never call on a restore. Refuses any existing file, including a 0-byte file.
        """
        target = Path(file)
        target.touch(mode=0o600, exist_ok=False)
        uri = target.as_uri() + "?mode=rw"
        try:
            with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=FULL")
                db.execute("BEGIN IMMEDIATE")
                try:
                    cls._initialize(db)
                    db.execute("COMMIT")
                except BaseException:
                    if db.in_transaction:
                        db.execute("ROLLBACK")
                    raise
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return target

    @staticmethod
    def _event_hash(event: OutboxEvent) -> str:
        return canonical_hash(event.event_id)

    @staticmethod
    def _envelope_digest(event: OutboxEvent) -> str:
        return canonical_hash(event.envelope())

    @staticmethod
    def _identity_digest(event: OutboxEvent, recommendation_version_id: str) -> str:
        return canonical_hash([
            event.tenant_id,
            event.aggregate_id,
            recommendation_version_id,
            event.aggregate_version,
            event.event_type,
        ])

    @staticmethod
    def _action_slot(event: OutboxEvent, recommendation_version_id: str) -> str:
        # Binds tenant, business recommendation version, and aggregate version.
        # A restore that rebuilds publication_id/event_id still collides on this
        # slot, and mutually exclusive terminal transitions (withdrawn vs
        # corrected) at the same aggregate_version also collide.
        return canonical_hash([
            event.tenant_id,
            recommendation_version_id,
            event.aggregate_version,
        ])

    @staticmethod
    def _map_sqlite_error(exc: BaseException) -> SendJournalError:
        if isinstance(exc, SendJournalError):
            return exc
        msg = str(exc).lower()
        if isinstance(exc, sqlite3.OperationalError):
            if "locked" in msg or "busy" in msg:
                return SendJournalError("send_journal_locked", "M08 send journal is locked", retryable=True)
            if "no such table" in msg or "no such column" in msg:
                return SendJournalError(
                    "send_journal_table_missing", "M08 send journal schema table is missing", retryable=False,
                )
            if "not a database" in msg or "malformed" in msg or "corrupt" in msg:
                return SendJournalError("send_journal_corrupted", "M08 send journal file is corrupted", retryable=False)
            return SendJournalError("send_journal_unavailable", "M08 send journal is unavailable", retryable=True)
        if isinstance(exc, sqlite3.DatabaseError):
            return SendJournalError("send_journal_corrupted", "M08 send journal database is corrupted", retryable=False)
        return SendJournalError("send_journal_unavailable", "M08 send journal is unavailable", retryable=True)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        if self._memory is None:
            assert self.path is not None and self._uri is not None
            try:
                if not self.path.is_file():
                    raise SendJournalError("send_journal_missing", "M08 send journal file is missing")
                if self.path.stat().st_size == 0:
                    raise SendJournalError("send_journal_table_missing", "M08 send journal file is empty")
            except OSError as exc:
                raise self._map_sqlite_error(exc) from exc

        timeout_ms = max(0, int(self._lock_timeout_seconds * 1000))
        with self._lock:
            try:
                connection = (
                    nullcontext(self._memory)
                    if self._memory is not None
                    else closing(
                        sqlite3.connect(
                            self._uri,
                            uri=True,
                            timeout=self._lock_timeout_seconds,
                            isolation_level=None,
                        )
                    )
                )
                with connection as db:
                    try:
                        db.execute(f"PRAGMA busy_timeout = {timeout_ms}")
                        db.execute("PRAGMA synchronous = FULL")
                        db.execute("BEGIN IMMEDIATE")
                        tables = {
                            name
                            for (name,) in db.execute(
                                "SELECT name FROM sqlite_master WHERE type='table'"
                            ).fetchall()
                        }
                        if not _REQUIRED_TABLES.issubset(tables):
                            raise SendJournalError(
                                "send_journal_table_missing",
                                "M08 send journal is missing required tables",
                            )
                        meta = db.execute(
                            "SELECT value FROM m08_journal_meta WHERE key='schema_version'"
                        ).fetchone()
                        if meta != (_SCHEMA_VERSION,):
                            raise SendJournalError(
                                "send_journal_corrupted",
                                "M08 send journal schema_version is missing or unsupported",
                            )
                        yield db
                        if db.in_transaction:
                            db.execute("COMMIT")
                    except BaseException:
                        if db.in_transaction:
                            try:
                                db.execute("ROLLBACK")
                            except sqlite3.Error:
                                pass
                        raise
            except SendJournalError:
                raise
            except (sqlite3.Error, OSError) as exc:
                raise self._map_sqlite_error(exc) from exc

    def _verify_envelope_row(
        self,
        db: sqlite3.Connection,
        event: OutboxEvent,
        recommendation_version_id: str,
    ) -> tuple[str, str]:
        event_hash = self._event_hash(event)
        expected_envelope = self._envelope_digest(event)
        expected_identity = self._identity_digest(event, recommendation_version_id)
        expected_slot = self._action_slot(event, recommendation_version_id)
        row = db.execute(
            "SELECT envelope_digest, identity_digest, action_slot FROM m08_envelope WHERE event_hash=?",
            (event_hash,),
        ).fetchone()
        if row is None:
            raise SendJournalError(
                "send_journal_unreserved",
                "M08 outbox event has no reservation in the send journal",
            )
        stored_envelope, stored_identity, stored_slot = row
        if stored_envelope != expected_envelope:
            raise SendJournalError(
                "send_journal_envelope_mismatch",
                "M08 outbox envelope does not match the send journal reservation",
            )
        if stored_identity != expected_identity or stored_slot != expected_slot:
            raise SendJournalError(
                "send_journal_db_contradiction",
                "M08 outbox identity contradicts the send journal reservation",
            )
        return event_hash, expected_slot

    def reserve(self, event: OutboxEvent, recommendation_version_id: str) -> str | None:
        """Record an immutable envelope before the business DB commits.

        Returns ``None`` on success or an error code on failure. Never raises
        so urgent withdrawals and corrections remain recordable in the DB even
        during a journal outage.
        """
        event_hash = self._event_hash(event)
        envelope_digest = self._envelope_digest(event)
        identity_digest = self._identity_digest(event, recommendation_version_id)
        action_slot = self._action_slot(event, recommendation_version_id)
        try:
            with self._transaction() as db:
                db.execute(
                    "INSERT INTO m08_envelope (event_hash, envelope_digest, identity_digest, action_slot) "
                    "VALUES (?, ?, ?, ?) ON CONFLICT(event_hash) DO NOTHING",
                    (event_hash, envelope_digest, identity_digest, action_slot),
                )
                stored = db.execute(
                    "SELECT envelope_digest, identity_digest, action_slot FROM m08_envelope WHERE event_hash=?",
                    (event_hash,),
                ).fetchone()
                if stored != (envelope_digest, identity_digest, action_slot):
                    return "send_journal_envelope_mismatch"
                return None
        except SendJournalError as exc:
            return exc.code

    def claim(
        self,
        event: OutboxEvent,
        recommendation_version_id: str,
        *,
        lookup_only: bool,
        require_existing_claim: bool = False,
    ) -> DispatchClaim:
        """Atomically verify reservation and claim the business action slot."""
        with self._transaction() as db:
            event_hash, action_slot = self._verify_envelope_row(db, event, recommendation_version_id)
            previous = db.execute(
                "SELECT event_hash, ticket, confirmed FROM m08_started WHERE action_slot=?",
                (action_slot,),
            ).fetchone()
            if previous is not None:
                started_event_hash, current_ticket, confirmed = previous
                if started_event_hash != event_hash:
                    raise SendJournalError(
                        "send_journal_action_conflict",
                        "Another event already claimed this M08 business action version",
                    )
                return DispatchClaim(
                    action_slot=action_slot,
                    event_hash=event_hash,
                    mode="lookup_only",
                    ticket=current_ticket,
                    confirmed_accepted=bool(confirmed),
                )
            if require_existing_claim:
                raise SendJournalError(
                    "send_journal_db_contradiction",
                    "M08 outbox DB state indicates a prior send attempt, but send journal claim row is missing",
                    retryable=False,
                )
            ticket = new_id()
            db.execute(
                "INSERT INTO m08_started (action_slot, event_hash, ticket, confirmed) VALUES (?, ?, ?, 0)",
                (action_slot, event_hash, ticket),
            )
            return DispatchClaim(
                action_slot=action_slot,
                event_hash=event_hash,
                mode="lookup_only" if lookup_only else "send",
                ticket=ticket,
                confirmed_accepted=False,
            )

    def verify_send_ticket(self, claim: DispatchClaim) -> None:
        """Confirm that ``claim.ticket`` is still the active unconfirmed ticket."""
        with self._transaction() as db:
            row = db.execute(
                "SELECT event_hash, ticket, confirmed FROM m08_started WHERE action_slot=?",
                (claim.action_slot,),
            ).fetchone()
            if row is None:
                raise SendJournalError(
                    "send_journal_db_contradiction",
                    "M08 send journal claim disappeared before publish",
                    retryable=False,
                )
            started_event_hash, current_ticket, confirmed = row
            if started_event_hash != claim.event_hash:
                raise SendJournalError(
                    "send_journal_action_conflict",
                    "Another event claimed this M08 business action version",
                    retryable=False,
                )
            if current_ticket != claim.ticket or confirmed:
                raise SendJournalError(
                    "send_journal_claim_stale",
                    "M08 send journal ticket was superseded before publish",
                    retryable=True,
                )

    def reclaim_for_confirmed_resend(
        self,
        claim: DispatchClaim,
        event: OutboxEvent,
        recommendation_version_id: str,
    ) -> DispatchClaim:
        """Issue a fresh send ticket ONLY after broker confirms non-delivery."""
        with self._transaction() as db:
            event_hash, action_slot = self._verify_envelope_row(db, event, recommendation_version_id)
            if action_slot != claim.action_slot or event_hash != claim.event_hash:
                raise SendJournalError(
                    "send_journal_db_contradiction",
                    "Dispatch claim does not match the current event",
                )
            row = db.execute(
                "SELECT event_hash, ticket, confirmed FROM m08_started WHERE action_slot=?",
                (action_slot,),
            ).fetchone()
            if row is None:
                raise SendJournalError(
                    "send_journal_db_contradiction",
                    "M08 send journal claim disappeared before resend",
                )
            started_event_hash, current_ticket, confirmed = row
            if started_event_hash != event_hash:
                raise SendJournalError(
                    "send_journal_action_conflict",
                    "Another event claimed this M08 business action version",
                )
            # Check ticket staleness before confirmed=1: if another worker rotated
            # the ticket and succeeded while this worker was stalled after lookup,
            # this worker's observation is stale rather than a broker contradiction.
            if current_ticket != claim.ticket:
                raise SendJournalError(
                    "send_journal_claim_stale",
                    "M08 send journal ticket changed before confirmed resend; re-lookup required",
                    retryable=True,
                )
            if confirmed:
                raise SendJournalError(
                    "send_journal_broker_contradiction",
                    "Broker reported not sent for an event already confirmed accepted in send journal",
                )
            new_ticket = new_id()
            result = db.execute(
                "UPDATE m08_started SET ticket=? WHERE action_slot=? AND event_hash=? AND ticket=? AND confirmed=0",
                (new_ticket, action_slot, event_hash, claim.ticket),
            )
            if result.rowcount != 1:
                raise SendJournalError(
                    "send_journal_claim_stale",
                    "Unable to atomically rotate M08 send journal ticket for confirmed resend",
                    retryable=True,
                )
            return DispatchClaim(
                action_slot=action_slot,
                event_hash=event_hash,
                mode="send",
                ticket=new_ticket,
                confirmed_accepted=False,
            )

    def confirm_accepted(self, claim: DispatchClaim) -> None:
        """Mark the claimed event as durably accepted by the broker."""
        with self._transaction() as db:
            result = db.execute(
                "UPDATE m08_started SET confirmed=1 WHERE action_slot=? AND event_hash=?",
                (claim.action_slot, claim.event_hash),
            )
            if result.rowcount != 1:
                raise SendJournalError(
                    "send_journal_db_contradiction",
                    "M08 send journal claim missing when recording accepted confirmation",
                )
