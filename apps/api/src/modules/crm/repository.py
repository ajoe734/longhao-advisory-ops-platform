from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
import pickle
import sqlite3
from threading import RLock
from typing import Any, Callable, TypeVar

from .domain import (
    ApplicationProjection,
    AuditEvent,
    ContractProjection,
    Conversion,
    CrmWorkItem,
    EntitlementProjection,
    IdempotencyReceipt,
    InboxReceipt,
    MarketingAttribution,
    Opportunity,
    OutboxEvent,
    OwnershipProjection,
    PaymentProjection,
    SalesActivity,
    Suppression,
    SupportCaseProjection,
)

from .source_policy import SourceAssignment, SourceDecision, SourceGeneration, SourceRule


@dataclass
class StoreState:
    marketing_attributions: dict[tuple[str, str], MarketingAttribution] = field(default_factory=dict)
    opportunities: dict[tuple[str, str], Opportunity] = field(default_factory=dict)
    source_rules: dict[tuple[str, str, int], SourceRule] = field(default_factory=dict)
    source_decisions: dict[tuple[str, str], SourceDecision] = field(default_factory=dict)
    # Source event idempotency must survive a process restart.  A decision is
    # the immutable evaluated snapshot; this explicit index is the durable
    # uniqueness authority for a provider source event.
    source_signal_receipts: dict[tuple[str, str, str], str] = field(default_factory=dict)
    source_generations: dict[tuple[str, str], SourceGeneration] = field(default_factory=dict)
    source_assignments: dict[tuple[str, str], SourceAssignment] = field(default_factory=dict)
    activities: dict[tuple[str, str], SalesActivity] = field(default_factory=dict)
    conversions: dict[tuple[str, str], Conversion] = field(default_factory=dict)
    conversion_by_contract_service: dict[tuple[str, str], str] = field(default_factory=dict)
    work_items: dict[tuple[str, str], CrmWorkItem] = field(default_factory=dict)
    work_item_by_dedupe: dict[tuple[str, str], str] = field(default_factory=dict)
    suppressions: dict[tuple[str, str], Suppression] = field(default_factory=dict)

    # read-only local mirrors of upstream events (never the authority for
    # live authorization/financial decisions; see ports.py)
    applications: dict[tuple[str, str], ApplicationProjection] = field(default_factory=dict)
    contracts: dict[tuple[str, str], ContractProjection] = field(default_factory=dict)
    entitlements: dict[tuple[str, str], EntitlementProjection] = field(default_factory=dict)
    ownership: dict[tuple[str, str], OwnershipProjection] = field(default_factory=dict)
    support_cases: dict[tuple[str, str], SupportCaseProjection] = field(default_factory=dict)
    payments: dict[tuple[str, str], PaymentProjection] = field(default_factory=dict)
    consents: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    kyc_refresh_due: dict[tuple[str, str], Any] = field(default_factory=dict)
    #: (tenant_id, contract_service_id) -> parent contract_id, learned from
    #: ``contract.service_ended``; used to resolve the coarser contract_id
    #: carried by ``finance.refund_confirmed`` back to the contract_service_id
    #: granularity this module stores conversions under.
    contract_service_to_contract: dict[tuple[str, str], str] = field(default_factory=dict)

    audit_events: list[AuditEvent] = field(default_factory=list)
    outbox: dict[tuple[str, str], OutboxEvent] = field(default_factory=dict)
    inbox: dict[tuple[str, str, str, str], InboxReceipt] = field(default_factory=dict)
    idempotency: dict[tuple[str, str, str, str], IdempotencyReceipt] = field(default_factory=dict)
    automation_runs: dict[tuple[str, str], Any] = field(default_factory=dict)
    automation_reviews: dict[tuple[str, str], Any] = field(default_factory=dict)


T = TypeVar("T")


class InMemoryRepository:
    """Copy-on-write transaction adapter used by module and UAT tests.

    The callback's state, audit, outbox, inbox and idempotency changes become
    visible together. An exception rolls the complete transaction back.
    """

    is_fake = True

    def __init__(self) -> None:
        self._state = StoreState()
        self._lock = RLock()

    def atomic(self, callback: Callable[[StoreState], T]) -> T:
        with self._lock:
            working = deepcopy(self._state)
            result = callback(working)
            self._state = working
            return deepcopy(result)

    def read(self, callback: Callable[[StoreState], T]) -> T:
        with self._lock:
            return deepcopy(callback(self._state))

    def snapshot(self) -> StoreState:
        return self.read(lambda state: state)

    def replace_for_test(self, state: StoreState) -> None:
        with self._lock:
            self._state = deepcopy(state)


class SqliteRepository:
    """Development/test durable adapter for M10 recovery exercises.

    The production projection is the tenant-scoped PostgreSQL proposal in
    ``database/proposals/M10``.  The composed local app intentionally uses
    synthetic providers, so this adapter stores the typed in-memory state as
    one SQLite transaction rather than pretending a production database is
    available.  It preserves the same ``atomic``/``read`` contract and is
    explicitly fake, which keeps the existing production fail-closed guard.

    The state path is opt-in (``LONGHAO_M10_STATE_PATH``).  This avoids a
    shared hidden store for ordinary isolated tests while allowing the public
    FastAPI recovery test to construct a fresh runtime against the same
    durable record.
    """

    is_fake = True

    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self._lock = RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _initialize(self) -> None:
        with self._lock, self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS m10_durable_state "
                "(singleton INTEGER PRIMARY KEY CHECK (singleton = 1), payload BLOB NOT NULL)"
            )
            connection.execute(
                "INSERT OR IGNORE INTO m10_durable_state (singleton, payload) VALUES (1, ?)",
                (sqlite3.Binary(pickle.dumps(StoreState(), protocol=pickle.HIGHEST_PROTOCOL)),),
            )

    @staticmethod
    def _decode(payload: bytes) -> StoreState:
        state = pickle.loads(payload)  # nosec B301 -- path is operator-configured and local-only.
        if not isinstance(state, StoreState):
            raise RuntimeError("M10 durable state has an unexpected type")
        # State files created before source-event uniqueness was introduced
        # remain recoverable: decisions were already the old logical receipt.
        for (tenant_id, signal_id), decision in state.source_decisions.items():
            if decision.reason == "annual_review_pending":
                continue
            state.source_signal_receipts.setdefault((tenant_id, decision.signal.source, signal_id), signal_id)
        return state

    @staticmethod
    def _encode(state: StoreState) -> sqlite3.Binary:
        return sqlite3.Binary(pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL))

    @classmethod
    def _load(cls, connection: sqlite3.Connection) -> StoreState:
        row = connection.execute("SELECT payload FROM m10_durable_state WHERE singleton = 1").fetchone()
        if row is None:
            raise RuntimeError("M10 durable state was not initialized")
        return cls._decode(row[0])

    def atomic(self, callback: Callable[[StoreState], T]) -> T:
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                working = deepcopy(self._load(connection))
                result = callback(working)
                connection.execute(
                    "UPDATE m10_durable_state SET payload = ? WHERE singleton = 1",
                    (self._encode(working),),
                )
                connection.commit()
                return deepcopy(result)
            except Exception:
                connection.rollback()
                raise

    def read(self, callback: Callable[[StoreState], T]) -> T:
        with self._lock, self._connect() as connection:
            return deepcopy(callback(self._load(connection)))

    def snapshot(self) -> StoreState:
        return self.read(lambda state: state)

    def replace_for_test(self, state: StoreState) -> None:
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "UPDATE m10_durable_state SET payload = ? WHERE singleton = 1",
                    (self._encode(deepcopy(state)),),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
