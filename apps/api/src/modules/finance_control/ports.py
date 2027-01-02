from __future__ import annotations

from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
from threading import Lock
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol

from .domain import ActorContext, ConflictError, DependencyUnavailableError

if TYPE_CHECKING:
    from .closing import OpenLedger


@dataclass(frozen=True)
class RefundEligibility:
    """Only an unlinked payment can be eligible without a dated decision."""

    tenant_id: str
    original_payment_id: str
    eligible: bool
    decided_at: datetime | None = None
    expires_at: datetime | None = None


class RefundEligibilityPort(Protocol):
    is_fake: bool

    def refund_payment_eligibility(self, context: ActorContext, original_payment_id: str) -> RefundEligibility: ...


class FakeRefundEligibility:
    """Explicit stand-in for isolated M14 tests with no linked reviews."""

    is_fake = True

    def refund_payment_eligibility(self, context: ActorContext, original_payment_id: str) -> RefundEligibility:
        return RefundEligibility(context.tenant_id, original_payment_id, True)


@dataclass(frozen=True)
class RefundProviderResult:
    status: str  # confirmed | failed | unknown | not_submitted (authoritative query only)
    provider_refund_ref: str | None
    occurred_at: datetime | None
    # The transfer as the provider holds it, ``reference`` being what ``submit`` was given. An adapter leaves
    # them empty unless the provider states them. Without the journal they alone tie a key to its refund, and
    # the amount and payment are not enough for that: one payment can have two refunds of the same amount.
    amount: Decimal | None = None
    currency: str | None = None
    reference: str | None = None


class RefundProviderPort(Protocol):
    is_fake: bool

    def submit(self, idempotency_key: str, amount: Decimal, currency: str, reference: str) -> RefundProviderResult:
        """``reference`` is ``<original payment>/<refund>``. The provider keeps it and returns it unchanged."""
        ...

    def query(self, idempotency_key: str) -> RefundProviderResult | None:
        """A ``None`` lookup result is inconclusive and does not prove non-submission."""
        ...


class RefundTerms(NamedTuple):
    payment_id: str
    amount: Decimal
    currency: str


@dataclass(frozen=True)
class RefundDispatchRecord:
    tenant_id: str
    refund_id: str
    terms: RefundTerms
    provider_key: str | None
    sent: bool
    held: bool
    provider_refund_ref: str | None = None


class RefundDispatchJournal:
    """Durable refund dispatch ledger kept outside the business database.

    A database restore can roll back a refund to ``approved`` with an empty
    ``provider_idempotency_key`` after an attempt already reached the provider.
    This journal notes every refund when it is requested, binds the first submitted
    provider key, and holds unproven histories so callers cannot swap keys and
    trigger a second payout. It also binds the command key of an execution to its request.

    The journal can be restored as well. Each commit replaces a mark beside it, and the
    two name each other by inode and change time, which the system sets and no copy can
    bring back. When neither fits, or in lookup-only mode, every refund noted as unsent is
    held, also one whose key was withdrawn. A snapshot of the whole block device goes
    unnoticed, and so does the original directory when it was only renamed away and back.
    Both need lookup-only mode.

    ``held`` on an unsent refund means it may have been sent since. The provider's word that
    the original key never arrived still releases it. On a sent refund it means the payout was
    confirmed and rules out any retry, also when the provider gave no receipt for it.

    SQLite supplies the durability and the locks, so the file needs a local volume that all processes share.
    """

    def __init__(self, *, path: Path | None = None, synthetic: bool = False, lookup_only: bool | None = None) -> None:
        self.is_fake = synthetic
        self._lookup_only = lookup_only
        self._memory = sqlite3.connect(":memory:", check_same_thread=False) if synthetic else None
        self._memory_mark: tuple[int, str] | None = None
        self._memory_senders: set[str] = set()
        self._lock = Lock()
        root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        self.path = path if path is not None else root / "longhao" / "refund-dispatch.sqlite3"

    @property
    def lookup_only(self) -> bool:
        if self._lookup_only is not None:
            return self._lookup_only
        return os.environ.get("LONGHAO_REFUND_LOOKUP_ONLY", "0") != "0"

    # ---- storage -------------------------------------------------------------

    @contextmanager
    def _transaction(self):
        try:
            if self._memory is None:
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with self._lock:
                cm = nullcontext(self._memory) if self._memory is not None else closing(
                    sqlite3.connect(self.path, timeout=10, isolation_level=None)
                )
                with cm as db:
                    if self._memory is None:
                        db.execute("PRAGMA synchronous=FULL")
                    # Committed on its own: a refusal below must not take the holds back.
                    with self._change(db):
                        self._create(db)
                        if self.lookup_only:
                            self._hold_unsent(db)
                    with self._change(db):
                        yield db
        except (ConflictError, DependencyUnavailableError):
            raise
        except (sqlite3.Error, OSError):
            raise self._unavailable() from None

    @staticmethod
    def _unavailable() -> DependencyUnavailableError:
        return DependencyUnavailableError("refund dispatch journal unavailable", code="refund_journal_unavailable")

    @staticmethod
    def _create(db: sqlite3.Connection) -> None:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS refund_dispatch (
                tenant_id TEXT NOT NULL,
                refund_id TEXT NOT NULL,
                payment_id TEXT NOT NULL,
                amount TEXT NOT NULL,
                currency TEXT NOT NULL,
                provider_key TEXT,
                sent INTEGER NOT NULL DEFAULT 0,
                held INTEGER NOT NULL DEFAULT 0,
                provider_refund_ref TEXT,
                PRIMARY KEY (tenant_id, refund_id)
            )
            """
        )
        db.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS ux_refund_dispatch_provider_key
                ON refund_dispatch (tenant_id, provider_key)
                WHERE provider_key IS NOT NULL
            """
        )
        db.execute("CREATE TABLE IF NOT EXISTS refund_dispatch_mark (mark_identity TEXT NOT NULL)")
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS refund_command (
                tenant_id TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                command_key TEXT NOT NULL,
                request_sha256 TEXT NOT NULL,
                PRIMARY KEY (tenant_id, actor_id, command_key)
            )
            """
        )

    @staticmethod
    def _hold_unsent(db: sqlite3.Connection) -> None:
        db.execute("UPDATE refund_dispatch SET held = 1 WHERE sent = 0 AND held = 0")

    @contextmanager
    def _change(self, db: sqlite3.Connection):
        """Commit together with a new mark. A process may stop anywhere in between."""
        db.execute("BEGIN IMMEDIATE")
        try:
            before, trusted = db.total_changes, self._trusted(db)
            if not trusted:
                self._create(db)
                self._hold_unsent(db)
            yield
            changed = not trusted or db.total_changes != before
            if changed:
                generation = max(self._generation(db), (self._read_mark() or (0, ""))[0]) + 1
                # The mark names the file as it is before this commit, and the commit names the mark.
                self._write_mark(generation, self._identity(self.path))
                db.execute(f"PRAGMA user_version = {generation}")
                db.execute("DELETE FROM refund_dispatch_mark")
                db.execute("INSERT INTO refund_dispatch_mark VALUES (?)", (self._identity(self._mark_path),))
            db.execute("COMMIT")
        except BaseException:
            try:
                db.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    @staticmethod
    def _generation(db: sqlite3.Connection) -> int:
        return db.execute("PRAGMA user_version").fetchone()[0]

    def _trusted(self, db: sqlite3.Connection) -> bool:
        """Whether this is the very file the last commit left, and not a copy from whatever moment."""
        mark = self._read_mark()
        tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if mark is None:
            return "refund_dispatch" not in tables or db.execute("SELECT 1 FROM refund_dispatch").fetchone() is None
        generation, unchanged = mark
        # The process stopped after writing this mark and before its commit reached the file.
        if self._memory is None and unchanged == self._identity(self.path):
            return True
        named = db.execute("SELECT mark_identity FROM refund_dispatch_mark").fetchone() if "refund_dispatch_mark" in tables else None
        return named is not None and (generation, self._identity(self._mark_path)) == (self._generation(db), named[0])

    @property
    def _mark_path(self) -> Path:
        return self.path.with_suffix(".mark")

    def _identity(self, path: Path) -> str:
        """A copy made within the same clock tick still has another inode."""
        if self._memory is not None:
            return "memory"
        found = os.stat(path)
        return f"{found.st_ino}:{found.st_ctime_ns}"

    def _read_mark(self) -> tuple[int, str] | None:
        if self._memory is not None:
            return self._memory_mark
        try:
            generation, identity = self._mark_path.read_text(encoding="ascii").split()
            return int(generation), identity
        except FileNotFoundError:
            return None
        except ValueError:
            return -1, ""

    def _write_mark(self, generation: int, identity: str) -> None:
        if self._memory is not None:
            self._memory_mark = generation, identity
            return
        draft = self.path.with_suffix(".mark-new")
        with open(draft, "w", encoding="ascii") as file:
            file.write(f"{generation} {identity}")
            file.flush()
            os.fsync(file.fileno())
        os.replace(draft, self._mark_path)

    # ---- one sender at a time ------------------------------------------------

    @contextmanager
    def sending(self, tenant_id: str, payment_id: str):
        """Nobody else looks up or sends a refund of this payment. The system frees the lock of a process that died."""
        name = sha256(f"{tenant_id}:{payment_id}".encode()).hexdigest()
        lock = None
        if self._memory is not None:
            with self._lock:
                alone = name not in self._memory_senders
                self._memory_senders.add(name)
        else:
            folder = self.path.with_suffix(".senders")
            try:
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                lock = sqlite3.connect(folder / name, timeout=0, isolation_level=None)
                lock.execute("BEGIN EXCLUSIVE")
                alone = True
            except (sqlite3.Error, OSError) as error:
                if lock is not None:
                    lock.close()
                if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                    raise self._unavailable() from None
                alone = False
        if not alone:
            raise ConflictError("a refund of this payment is being sent", code="refund_result_pending")
        try:
            yield
        finally:
            if lock is not None:
                lock.close()
            else:
                with self._lock:
                    self._memory_senders.discard(name)

    # ---- one request per command key -----------------------------------------

    def check_command(self, tenant_id: str, actor_id: str, command_key: str, request_sha256: str) -> None:
        with self._transaction() as db:
            self._check_command(db, tenant_id, actor_id, command_key, request_sha256)

    def claim_command(self, tenant_id: str, actor_id: str, command_key: str, request_sha256: str) -> None:
        """Bind an execution's Idempotency-Key to its request before anything happens under it.

        The store keeps its receipt together with the result, so it cannot stop a second request with the same
        key that started earlier, nor one that follows an interrupted command.
        """
        with self._transaction() as db:
            if not self._check_command(db, tenant_id, actor_id, command_key, request_sha256):
                db.execute("INSERT INTO refund_command VALUES (?, ?, ?, ?)", (tenant_id, actor_id, command_key, request_sha256))

    @staticmethod
    def _check_command(db: sqlite3.Connection, tenant_id: str, actor_id: str, command_key: str, request_sha256: str) -> bool:
        row = db.execute("SELECT request_sha256 FROM refund_command WHERE tenant_id = ? AND actor_id = ? AND command_key = ?",
                         (tenant_id, actor_id, command_key)).fetchone()
        if row is not None and row[0] != request_sha256:
            raise ConflictError("Idempotency-Key was already used with a different payload", code="idempotency_conflict")
        return row is not None

    # ---- what is known about a refund ----------------------------------------

    _COLUMNS = "tenant_id, refund_id, payment_id, amount, currency, provider_key, sent, held, provider_refund_ref"

    @staticmethod
    def _record(row: tuple) -> RefundDispatchRecord:
        tenant_id, refund_id, payment_id, amount, currency, provider_key, sent, held, ref = row
        return RefundDispatchRecord(tenant_id, refund_id, RefundTerms(payment_id, Decimal(amount), currency),
                                    provider_key, bool(sent), bool(held), ref)

    @classmethod
    def _load(cls, db: sqlite3.Connection, tenant_id: str, refund_id: str) -> RefundDispatchRecord | None:
        row = db.execute(
            f"SELECT {cls._COLUMNS} FROM refund_dispatch WHERE tenant_id = ? AND refund_id = ?",
            (tenant_id, refund_id),
        ).fetchone()
        return cls._record(row) if row is not None else None

    @classmethod
    def _save(cls, db: sqlite3.Connection, record: RefundDispatchRecord) -> None:
        if cls._load(db, record.tenant_id, record.refund_id) == record:
            return
        try:
            db.execute(
                f"""
                INSERT INTO refund_dispatch ({cls._COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id, refund_id) DO UPDATE SET
                    provider_key = excluded.provider_key, sent = excluded.sent, held = excluded.held,
                    provider_refund_ref = excluded.provider_refund_ref
                """,
                (record.tenant_id, record.refund_id, record.terms.payment_id, str(record.terms.amount),
                 record.terms.currency, record.provider_key, int(record.sent), int(record.held),
                 record.provider_refund_ref),
            )
        except sqlite3.IntegrityError:
            raise ConflictError("provider key already in use", code="provider_idempotency_key_mismatch") from None

    @staticmethod
    def _check_key(row: RefundDispatchRecord | None, provider_key: str) -> None:
        if row is not None and row.provider_key not in (None, provider_key):
            raise ConflictError(
                "provider_idempotency_key must stay constant across retries",
                code="provider_idempotency_key_mismatch",
            )

    def inspect(self, tenant_id: str, refund_id: str) -> RefundDispatchRecord | None:
        with self._transaction() as db:
            return self._load(db, tenant_id, refund_id)

    def of_payment(self, tenant_id: str, payment_id: str) -> dict[str, RefundDispatchRecord]:
        """Every refund ever noted for this payment, also one the store has lost."""
        with self._transaction() as db:
            rows = db.execute(
                f"SELECT {self._COLUMNS} FROM refund_dispatch WHERE tenant_id = ? AND payment_id = ?",
                (tenant_id, payment_id),
            ).fetchall()
        return {record.refund_id: record for record in map(self._record, rows)}

    def owner_of_key(self, tenant_id: str, provider_key: str) -> str | None:
        with self._transaction() as db:
            row = db.execute(
                "SELECT refund_id FROM refund_dispatch WHERE tenant_id = ? AND provider_key = ?", (tenant_id, provider_key),
            ).fetchone()
        return row[0] if row is not None else None

    def receipts_of_others(self, tenant_id: str, refund_id: str) -> set[str]:
        with self._transaction() as db:
            return {ref for (ref,) in db.execute(
                "SELECT provider_refund_ref FROM refund_dispatch"
                " WHERE tenant_id = ? AND refund_id <> ? AND provider_refund_ref IS NOT NULL", (tenant_id, refund_id))}

    # ---- the life of an attempt ----------------------------------------------

    def note(self, tenant_id: str, refund_id: str, terms: RefundTerms) -> None:
        """Note a new refund before the store commits it. A refund that was never noted has an unproven history."""
        with self._transaction() as db:
            self._save(db, RefundDispatchRecord(tenant_id, refund_id, terms, None, False, self.lookup_only))

    def reserve(self, tenant_id: str, refund_id: str, terms: RefundTerms, provider_key: str | None = None) -> None:
        """Confirm the terms before the store commits an approval, with the key of an attempt it still remembers."""
        with self._transaction() as db:
            row = self._load(db, tenant_id, refund_id)
            row = row or RefundDispatchRecord(tenant_id, refund_id, terms, None, False, True)
            if row.provider_key is None and provider_key is not None:
                row = replace(row, provider_key=provider_key, sent=True, held=False)
            self._save(db, row)

    def hold_unproven(self, tenant_id: str, refund_id: str, terms: RefundTerms) -> None:
        with self._transaction() as db:
            self._hold(db, tenant_id, refund_id, terms)

    def _hold(self, db: sqlite3.Connection, tenant_id: str, refund_id: str, terms: RefundTerms) -> None:
        row = self._load(db, tenant_id, refund_id)
        row = row or RefundDispatchRecord(tenant_id, refund_id, terms, None, False, True)
        self._save(db, replace(row, held=True))

    def claim_for_submit(
        self,
        tenant_id: str,
        refund_id: str,
        terms: RefundTerms,
        provider_key: str,
        *,
        allow_retry_same_key: bool = False,
    ) -> None:
        """Bind the key before the provider hears of it.

        ``allow_retry_same_key`` means the provider attested that this refund's known key never reached it.
        """
        with self._transaction() as db:
            row = self._load(db, tenant_id, refund_id)
            self._check_key(row, provider_key)
            unproven = self.lookup_only or (
                not allow_retry_same_key if row is None
                else row.held and (row.sent or not allow_retry_same_key) or row.terms != terms
            )
            repeated = row is not None and row.provider_key == provider_key and not allow_retry_same_key
            if unproven:
                self._hold(db, tenant_id, refund_id, terms)
            elif not repeated:
                self._save(db, RefundDispatchRecord(tenant_id, refund_id, terms, provider_key, True, False))
        # Raised after the commit, so the hold stays.
        if unproven or repeated:
            raise ConflictError(
                "refund execution history is unproven; query the original provider key for reconciliation",
                code="refund_reconciliation_required",
            )

    def withdraw(self, tenant_id: str, refund_id: str, terms: RefundTerms, provider_key: str) -> None:
        """The provider attested that this key never arrived and the refund goes back to its reviewer. The key stays.

        A lost journal notes it anew: the store named the key, and the proof is about that key.
        """
        with self._transaction() as db:
            row = self._load(db, tenant_id, refund_id)
            row = row or RefundDispatchRecord(tenant_id, refund_id, terms, None, False, True)
            if row.provider_key in (None, provider_key) and not (row.sent and row.held):
                self._save(db, replace(row, provider_key=provider_key, sent=False, held=False))

    def record_known(
        self,
        tenant_id: str,
        refund_id: str,
        terms: RefundTerms,
        provider_key: str,
        *,
        paid: bool,
        provider_refund_ref: str | None,
    ) -> None:
        """Take over what the store knows. A confirmed payout is never sent again, with or without a receipt."""
        with self._transaction() as db:
            row = self._load(db, tenant_id, refund_id)
            self._check_key(row, provider_key)
            row = row or RefundDispatchRecord(tenant_id, refund_id, terms, None, True, False)
            self._save(db, replace(row, provider_key=provider_key, sent=True,
                                   held=row.held and row.sent or paid,
                                   provider_refund_ref=row.provider_refund_ref or provider_refund_ref))


class FakeRefundProvider:
    """Deterministic refund provider stand-in; outcomes are injected by tests.

    A missing lookup is inconclusive. Only the provider can explicitly attest
    that a previous attempt never reached it.
    """

    is_fake = True

    def __init__(self) -> None:
        self._outcomes: dict[str, RefundProviderResult | str] = {}
        self._submitted: set[str] = set()
        self._not_submitted: set[str] = set()
        self.submit_calls: list[str] = []
        self.query_calls: list[str] = []
        self.submitted_transfers: list[tuple[str, Decimal, str, str]] = []

    def confirm_not_submitted(self, idempotency_key: str) -> None:
        assert idempotency_key not in self._submitted
        self._not_submitted.add(idempotency_key)

    def register(self, idempotency_key: str, outcome: RefundProviderResult | str) -> None:
        self._outcomes[idempotency_key] = outcome

    def submit(self, idempotency_key: str, amount: Decimal, currency: str, reference: str) -> RefundProviderResult:
        self.submit_calls.append(idempotency_key)
        if idempotency_key in self._submitted:
            raise DependencyUnavailableError(
                "refund provider idempotency key was already submitted; query before resubmitting",
                code="refund_provider_duplicate_submit",
            )
        self._submitted.add(idempotency_key)
        self._not_submitted.discard(idempotency_key)
        self.submitted_transfers.append((idempotency_key, amount, currency, reference))
        outcome = self._outcomes.get(idempotency_key)
        if outcome is None:
            raise DependencyUnavailableError("refund provider timed out", code="refund_provider_timeout")
        return self._answer(idempotency_key)

    def query(self, idempotency_key: str) -> RefundProviderResult | None:
        self.query_calls.append(idempotency_key)
        if idempotency_key in self._not_submitted:
            return RefundProviderResult("not_submitted", None, None)
        if idempotency_key not in self._submitted:
            return None
        return self._answer(idempotency_key)

    def _answer(self, idempotency_key: str) -> RefundProviderResult:
        """The registered outcome, together with the transfer this key was really used for."""
        outcome = self._outcomes.get(idempotency_key)
        if outcome in (None, "timeout"):
            outcome = RefundProviderResult("unknown", None, None)
        assert isinstance(outcome, RefundProviderResult)
        for key, amount, currency, reference in self.submitted_transfers:
            if key == idempotency_key:
                return replace(outcome, amount=amount, currency=currency, reference=reference)
        return outcome


@dataclass(frozen=True)
class SettlementLine:
    provider_transaction_ref: str
    gross_amount: Decimal
    fee_amount: Decimal
    net_amount: Decimal
    currency: str
    bank_line_ref: str


class SettlementStatementPort(Protocol):
    is_fake: bool

    def parse(self, tenant_id: str, asset_id: str, sha256: str) -> list[SettlementLine]: ...


class FakeSettlementStatements:
    is_fake = True

    def __init__(self) -> None:
        self._statements: dict[tuple[str, str, str], list[SettlementLine]] = {}

    def register(self, tenant_id: str, asset_id: str, sha256: str, lines: list[SettlementLine]) -> None:
        self._statements[(tenant_id, asset_id, sha256)] = lines

    def parse(self, tenant_id: str, asset_id: str, sha256: str) -> list[SettlementLine]:
        key = (tenant_id, asset_id, sha256)
        if key not in self._statements:
            raise DependencyUnavailableError("settlement statement asset is not available", code="statement_not_found")
        return list(self._statements[key])


class EvidenceAssetPort(Protocol):
    is_fake: bool

    def exists(self, tenant_id: str, asset_id: str) -> bool: ...


class FakeEvidenceAssets:
    is_fake = True

    def __init__(self) -> None:
        self._assets: set[tuple[str, str]] = set()

    def add(self, tenant_id: str, asset_id: str) -> None:
        self._assets.add((tenant_id, asset_id))

    def exists(self, tenant_id: str, asset_id: str) -> bool:
        return (tenant_id, asset_id) in self._assets


class TaxMappingPort(Protocol):
    is_fake: bool

    def approved(self, tenant_id: str, tax_code: str, tax_mapping_version: str) -> bool: ...


class FakeTaxMappings:
    is_fake = True

    def __init__(self) -> None:
        self._approved: set[tuple[str, str, str]] = set()

    def approve(self, tenant_id: str, tax_code: str, tax_mapping_version: str) -> None:
        self._approved.add((tenant_id, tax_code, tax_mapping_version))

    def approved(self, tenant_id: str, tax_code: str, tax_mapping_version: str) -> bool:
        return (tenant_id, tax_code, tax_mapping_version) in self._approved


class ExportFilePort(Protocol):
    """Writes the accounting file and registers it in ``core.object_asset``.

    The same tenant and ``export_sha256`` must return the same asset, because a
    command that failed after this call is sent again.
    """

    is_fake: bool

    def store(self, tenant_id: str, export_sha256: str, export_format: str, journals: list[dict[str, Any]]) -> str: ...


class RecognitionPolicyPort(Protocol):
    is_fake: bool

    def approved(self, tenant_id: str, policy_version: str) -> bool: ...


class FakeRecognitionPolicies:
    """The synthetic world treats its one policy as approved. That is not a company decision."""

    is_fake = True

    def __init__(self, *versions: str) -> None:
        self._approved = set(versions)

    def approved(self, tenant_id: str, policy_version: str) -> bool:
        return policy_version in self._approved


class PayerCheckPort(Protocol):
    """Answers only whether the restricted check on this payment ended with clearance, never why."""

    is_fake: bool

    def cleared(self, tenant_id: str, payment_id: str) -> bool: ...


class LedgerSourcePort(Protocol):
    """Open items of the sub-ledgers other modules own, such as payables and commission payouts."""

    is_fake: bool

    def open_items(self, tenant_id: str, period_start: date, period_end: date) -> list[OpenLedger]: ...
