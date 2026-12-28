"""What was sent to the payment rail, kept apart from the business store.

A restore can take back a batch, its release and even its instruction key. The rail keeps the money it
already moved. Every process shares this journal, no restore of the business store touches it, and
``PaymentJournal.exchange`` is the only caller of ``PaymentRail.submit``.

SQLite supplies the durability and the locks, so the file needs a local volume that all processes share.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import weakref
from collections.abc import Callable, Iterable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, TypeAdapter, ValidationError

from longhao_platform.types import PlatformError
from modules.payables.ports import Money, _Snapshot

from .domain import refuse
from .ports import PayeeAccount, PaymentRail, PaymentResult

UNKNOWN, NOT_EXECUTED = PaymentResult(status="unknown"), PaymentResult(status="not_executed")

# ``sent`` ties the key to the account and amount this system transmitted. ``held`` never sends again.
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS instruction (
      tenant TEXT NOT NULL, payable TEXT NOT NULL, key TEXT NOT NULL, terms TEXT,
      attempt INTEGER NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0, held INTEGER NOT NULL DEFAULT 0,
      state TEXT NOT NULL CHECK (state IN ('reserved','unknown','not_executed','failed','confirmed')),
      settled TEXT, PRIMARY KEY (tenant, key))
"""
_CUTOVER = """
    CREATE TABLE IF NOT EXISTS cutover (tenant TEXT NOT NULL, inventory_sha256 TEXT NOT NULL,
      recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (tenant, inventory_sha256))
"""


@dataclass(frozen=True)
class Order:
    """One authorized instruction. The terms never change once the key was used."""

    tenant_id: UUID
    payable_id: str
    key: str
    account: PayeeAccount
    amount: Money

    @property
    def terms(self) -> str:
        return _terms(self.account.supplier_id, self.account.supplier_version, self.account.masked_account, self.amount)


@dataclass(frozen=True)
class Entry:
    payable: str
    key: str
    terms: str | None
    attempt: int
    sent: bool
    held: bool
    state: str
    settled: str | None

    def account(self, tenant: UUID) -> PayeeAccount | None:
        if self.terms is None:
            return None
        supplier, version, masked, _, _ = json.loads(self.terms)
        return PayeeAccount(tenant_id=tenant, supplier_id=UUID(supplier), supplier_version=version, masked_account=masked,
                            verified=True)


@dataclass(frozen=True)
class Answer:
    action: Literal["submit", "inquiry"]
    result: PaymentResult
    reason: str | None = None


class PastInstruction(_Snapshot):
    """One line of the approved inventory. ``terms`` stays empty when the original payee cannot be proved."""

    payable_id: UUID
    instruction_key: UUID
    status: Literal["unknown", "failed"]
    terms: PastTerms | None


class PastTerms(_Snapshot):
    supplier_id: UUID
    supplier_version: Annotated[int, Field(gt=0)]
    masked_account: str
    amount: Money


PastInstruction.model_rebuild()


def _terms(supplier: UUID, version: int, masked: str, amount: Money) -> str:
    return json.dumps([str(supplier), version, masked, format(Decimal(amount.amount).normalize(), "f"), amount.currency])


def shared_path() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "longhao" / "supplier-payments.sqlite3"


class PaymentJournal:
    def __init__(self, path: Path | None = None):
        """Without ``path`` the journal lives and ends with this object, like the in-memory store it belongs to."""
        if path is None:
            private = tempfile.mkdtemp(prefix="m14-payments-")
            weakref.finalize(self, shutil.rmtree, private, ignore_errors=True)
            path = Path(private) / "supplier-payments.sqlite3"
        self.path = path
        # Set for every process of a restore before it starts. An empty lookup is no proof that nothing was paid.
        self.lookup_only = os.environ.get("LONGHAO_SPENDING_LOOKUP_ONLY", "0") != "0"

    # ---- storage -------------------------------------------------------------

    @contextmanager
    def _open(self):
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as db:
                db.execute("PRAGMA synchronous=FULL")
                db.execute("BEGIN IMMEDIATE")
                db.execute(_SCHEMA)
                db.execute(_CUTOVER)
                yield db
                db.execute("COMMIT")
        except (sqlite3.Error, OSError):
            raise PlatformError(503, "PAYMENT_JOURNAL_UNAVAILABLE", retryable=True) from None

    @staticmethod
    def _entries(db, tenant: UUID, field: Literal["payable", "key"], value: str) -> list[Entry]:
        return [Entry(*row) for row in db.execute(
            f"SELECT payable, key, terms, attempt, sent, held, state, settled FROM instruction "
            f"WHERE tenant=? AND {field}=? ORDER BY rowid", (str(tenant), value))]

    @staticmethod
    def _update(db, order: Order, **values) -> None:
        db.execute(f"UPDATE instruction SET {', '.join(name + '=?' for name in values)} WHERE tenant=? AND key=?",
                   (*values.values(), str(order.tenant_id), order.key))

    @contextmanager
    def _turn(self, tenant: UUID, payable: str, wait: float = 0):
        """Yield whether nobody else is sending for this payable. The system frees the lock of a process that died."""
        folder = self.path.with_suffix(".senders")
        lock = None
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock = sqlite3.connect(folder / sha256(f"{tenant}:{payable}".encode()).hexdigest(), timeout=wait,
                                   isolation_level=None)
            lock.execute("BEGIN EXCLUSIVE")
            alone = True
        except (sqlite3.Error, OSError):
            alone = False
        try:
            yield alone
        finally:
            if lock is not None:
                lock.close()

    # ---- what a new authorization has to respect -------------------------------

    def entries(self, tenant: UUID, payable: str) -> list[Entry]:
        with self._open() as db:
            return self._entries(db, tenant, "payable", payable)

    @staticmethod
    def holding(entries: Iterable[Entry]) -> list[Entry]:
        """Instructions that are, or may still become, this payable's payment."""
        return [entry for entry in entries if entry.state in ("unknown", "confirmed")
                or entry.state == "not_executed" and entry.sent]

    def reserve(self, order: Order) -> bool:
        """Note an authorization before the store does. True when the rail already had it, so only a lookup can follow."""
        with self._open() as db:
            known = self._entries(db, order.tenant_id, "payable", order.payable_id)
            for entry in self.holding(known):
                if entry.key != order.key:
                    refuse("PAYMENT_ALREADY_INSTRUCTED", entry.key)
            db.execute("INSERT INTO instruction (tenant, payable, key, terms, state) VALUES (?,?,?,?,'reserved') "
                       "ON CONFLICT DO NOTHING", (str(order.tenant_id), order.payable_id, order.key, order.terms))
            return any(entry.key == order.key and entry.sent and entry.terms == order.terms for entry in known)

    def missing(self, tenant: UUID, keys: Iterable[str]) -> set[str]:
        """Released instructions this journal never saw: older than it, or lost with an earlier copy of it."""
        with self._open() as db:
            return set(keys) - {key for key, in db.execute("SELECT key FROM instruction WHERE tenant=?", (str(tenant),))}

    def sending(self, tenant: UUID, payable: str) -> bool:
        with self._turn(tenant, payable) as alone:
            return not alone

    # ---- the rail ----------------------------------------------------------------

    def exchange(self, rail: PaymentRail, order: Order, attempt: int, *, send: bool) -> Answer:
        """Look first. Send only what the rail says it never executed and this journal says is still to be sent."""
        action = "inquiry"
        try:
            with self._turn(order.tenant_id, order.payable_id, wait=5 if send else 0) as alone:
                with self._open() as db:
                    known = self._entries(db, order.tenant_id, "key", order.key)
                if not known:
                    return Answer(action, UNKNOWN, "payment_history_missing")
                if known[0].terms != order.terms:
                    return Answer(action, UNKNOWN, "payment_terms_mismatch")
                result = self._ask(rail.query, order.tenant_id, order.key)
                if result == NOT_EXECUTED and send and alone and self._start(order, attempt):
                    action = "submit"
                    result = self._ask(rail.submit, order.tenant_id, order.key, order.account, order.amount)
                result, reason = self._observe(order, result, alone)
                if send and known[0].held and result == NOT_EXECUTED:
                    reason = "payment_lookup_only"
                return Answer(action, result, reason)
        except PlatformError as exc:
            if exc.code != "PAYMENT_JOURNAL_UNAVAILABLE":
                raise
            # Without a record of it the answer is not used. The same key can be looked up again.
            return Answer(action, UNKNOWN, "payment_journal_unavailable")

    @staticmethod
    def _ask(call: Callable, *args) -> PaymentResult:
        try:
            return PaymentResult.model_validate(call(*args))
        except (OSError, ValidationError):
            return UNKNOWN

    def _start(self, order: Order, attempt: int) -> bool:
        """Commit the attempt before the rail hears of it. A crash from here on leaves an unknown payment."""
        with self._open() as db:
            known = self._entries(db, order.tenant_id, "payable", order.payable_id)
            [entry] = [entry for entry in known if entry.key == order.key]
            if (entry.held or entry.state not in ("reserved", "not_executed") or attempt <= entry.attempt
                    or any(other.key != order.key for other in self.holding(known))):
                return False
            self._update(db, order, state="unknown", sent=1, attempt=attempt)
            return True

    def _observe(self, order: Order, result: PaymentResult, alone: bool) -> tuple[PaymentResult, str | None]:
        line = (result.reference, result.bank_line_ref, result.settled_on)
        paid = result.status == "confirmed" and None not in line
        conflict = (UNKNOWN, "payment_evidence_conflict")
        with self._open() as db:
            [entry] = self._entries(db, order.tenant_id, "key", order.key)
            if entry.settled is not None:
                same = paid and entry.settled == result.model_dump_json()
                return (result, None) if same else conflict if result != UNKNOWN else (UNKNOWN, None)
            if not entry.sent and (entry.held or paid or result.status == "failed"):
                # The rail knows this key, but nothing here proves which account it was sent to.
                self._update(db, order, held=1, state="unknown")
                return UNKNOWN, "payment_terms_unproven"
            if paid:
                if entry.state == "failed":
                    self._update(db, order, held=1, state="unknown")
                    return conflict
                self._update(db, order, state="confirmed", settled=result.model_dump_json())
                return result, None
            if (result.status == "not_executed" and result != NOT_EXECUTED
                    or result.status == "failed" and line[1:] != (None, None)
                    or entry.state == "failed" and result == NOT_EXECUTED):
                if alone and entry.state != "failed":
                    self._update(db, order, state="unknown")
                return conflict
            if not alone:
                # Somebody is sending. "Not executed" may only mean "not yet", so it settles nothing here.
                return (result if result == NOT_EXECUTED else UNKNOWN), None
            if entry.state != "failed":
                self._update(db, order, state=result.status if result.status != "confirmed" else "unknown")
            return result, None

    # ---- history older than the journal ---------------------------------------------

    def adopt(self, tenant: UUID, stored: dict[str, dict], inventory: bytes, approved_sha256: str) -> None:
        """Offline only. Take over an independently approved list of every instruction ever released.

        ``stored`` holds the released items of the business store by key. Adopted keys are looked up and never
        sent. A line without terms stays unknown, because an answer about it cannot be tied to an account.
        """
        if not self.lookup_only:
            refuse("PAYMENT_HISTORY_OFFLINE_ONLY")
        if sha256(inventory).hexdigest() != approved_sha256:
            refuse("PAYMENT_HISTORY_NOT_APPROVED")
        try:
            listed = TypeAdapter(list[PastInstruction]).validate_json(inventory)
        except ValidationError:
            raise PlatformError(422, "PAYMENT_HISTORY_INVALID") from None
        lines = {str(line.instruction_key): line for line in listed}
        if len(lines) != len(listed):
            raise PlatformError(422, "PAYMENT_HISTORY_INVALID")
        with self._open() as db:
            recorded = {key for key, in db.execute("SELECT key FROM instruction WHERE tenant=?", (str(tenant),))}
            for key in sorted(set(stored) - recorded - set(lines)):
                refuse("PAYMENT_HISTORY_INCOMPLETE", key)
            for key, line in lines.items():
                terms = line.terms and _terms(line.terms.supplier_id, line.terms.supplier_version,
                                              line.terms.masked_account, line.terms.amount)
                item, known = stored.get(key), self._entries(db, tenant, "key", key)
                facts = [(entry.payable, entry.terms) for entry in known if entry.terms]
                if item is not None:
                    facts.append((item["payable_id"], _terms(UUID(item["supplier_id"]), item["supplier_version"],
                                                             item["masked_account"], Money(**item["gross"]))))
                if any(payable != str(line.payable_id) or terms not in (None, held) for payable, held in facts) or (
                        item is not None and (item["status"] == "failed") != (line.status == "failed")):
                    refuse("PAYMENT_HISTORY_CONTRADICTS", key)
                if not known:
                    db.execute("INSERT INTO instruction (tenant, payable, key, terms, sent, held, state) VALUES (?,?,?,?,?,1,?)",
                               (str(tenant), str(line.payable_id), key, terms, terms is not None, line.status))
                elif terms is not None and known[0].held and not known[0].sent:
                    db.execute("UPDATE instruction SET terms=?, sent=1 WHERE tenant=? AND key=?", (terms, str(tenant), key))
            db.execute("INSERT INTO cutover (tenant, inventory_sha256) VALUES (?,?) ON CONFLICT DO NOTHING",
                       (str(tenant), approved_sha256))
