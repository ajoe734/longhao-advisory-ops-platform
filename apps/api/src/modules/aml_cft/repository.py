from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from threading import RLock
from typing import Any, Callable, Protocol, TypeVar
import os

from .domain import (
    AmlCaseAction,
    AmlCaseFile,
    AmlCaseReadGrant,
    AmlDeclaration,
    AmlScreening,
    AuditEvent,
    BusinessClearance,
    FilingDecision,
    FilingReceipt,
    FilingRevision,
    IdempotencyReceipt,
    InboxReceipt,
    Job,
    OutboxEvent,
)


@dataclass
class StoreState:
    screenings: dict[tuple[str, str], AmlScreening] = field(default_factory=dict)
    screening_request_index: dict[tuple[str, str, str], str] = field(default_factory=dict)
    cases: dict[tuple[str, str], AmlCaseFile] = field(default_factory=dict)
    case_id_by_payment: dict[tuple[str, str], str] = field(default_factory=dict)
    case_actions: dict[tuple[str, str], AmlCaseAction] = field(default_factory=dict)
    filings: dict[tuple[str, str], list[FilingRevision]] = field(default_factory=dict)
    filing_receipts: dict[tuple[str, str, str], str] = field(default_factory=dict)
    # Latest (revision, state) per case where the full history is not loaded.
    filing_states: dict[tuple[str, str], tuple[int, str]] = field(default_factory=dict)
    declarations: dict[tuple[str, str], AmlDeclaration] = field(default_factory=dict)
    declaration_by_application: dict[tuple[str, str], str] = field(default_factory=dict)
    clearances: dict[tuple[str, str], BusinessClearance] = field(default_factory=dict)
    clearance_by_application: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    read_grants: dict[tuple[str, str], AmlCaseReadGrant] = field(default_factory=dict)
    audit_events: list[AuditEvent] = field(default_factory=list)
    outbox: dict[tuple[str, str], OutboxEvent] = field(default_factory=dict)
    inbox: dict[tuple[str, str, str, str], InboxReceipt] = field(default_factory=dict)
    idempotency: dict[tuple[str, str, str, str], IdempotencyReceipt] = field(default_factory=dict)
    jobs: dict[tuple[str, str], Job] = field(default_factory=dict)
    automation_runs: dict[tuple[str, str], Any] = field(default_factory=dict)


T = TypeVar("T")


@dataclass(frozen=True)
class Scope:
    """Tenant from trusted context, plus the rows needed by one callback."""

    tenant_id: str | None
    area: str = "domain"
    case_id: str | None = None
    command: tuple[str, str, str] | None = None  # actor, operation, key
    auditor_id: str | None = None
    inbox_header: tuple[str, str, int] | None = None  # schema, aggregate type and version
    payment_id: str | None = None


class Repository(Protocol):
    is_fake: bool

    def atomic(self, callback: Callable[[StoreState], T], *, scope: Scope) -> T: ...

    def read(self, callback: Callable[[StoreState], T], *, scope: Scope) -> T: ...


@dataclass(frozen=True)
class AssetLocation:
    storage_key: str
    object_version: str
    key_ref: str
    retention_policy_id: str


class RestrictedArchive(Protocol):
    """Immutable, encrypted originals. No content or key material in shared JSON."""

    is_fake: bool

    def put(self, tenant: str, asset_id: str, purpose: str, content: bytes) -> AssetLocation: ...

    def get(self, tenant: str, asset_id: str, location: AssetLocation) -> bytes: ...

    def qualification(self, tenant: str, decision: FilingDecision) -> bytes: ...

    def receipt_original(self, receipt: FilingReceipt) -> bytes: ...

    def seal(self, tenant: str, action_id: str, detail: bytes) -> bytes: ...

    def unseal(self, tenant: str, action_id: str, ciphertext: bytes) -> bytes: ...


def configured_repository(archive: RestrictedArchive | None, *, environment: str) -> Repository:
    """Shared by the HTTP plugin and worker composition. Never fall back on error."""
    dsn = os.environ.get("LONGHAO_M04_DATABASE_URL", "").strip()
    if not dsn:
        raise RuntimeError("LONGHAO_M04_DATABASE_URL required (fake M04 adapters are forbidden in production)")
    if archive is None or (environment != "test" and getattr(archive, "is_fake", True)):
        raise RuntimeError("M04 restricted archive required")
    from .postgres_repository import PostgresRepository

    return PostgresRepository(dsn, archive)


class InMemoryRepository:
    """Copy-on-write transaction adapter used by module and UAT tests.

    The callback's state, audit, outbox, inbox and idempotency changes become
    visible together. An exception rolls the complete transaction back.
    """

    is_fake = True

    def __init__(self) -> None:
        self._state = StoreState()
        self._lock = RLock()

    def atomic(self, callback: Callable[[StoreState], T], *, scope: Scope | None = None) -> T:
        with self._lock:
            working = deepcopy(self._state)
            result = callback(working)
            self._state = working
            return deepcopy(result)

    def read(self, callback: Callable[[StoreState], T], *, scope: Scope | None = None) -> T:
        with self._lock:
            return deepcopy(callback(self._state))

    def snapshot(self) -> StoreState:
        return self.read(lambda state: state)

    def replace_for_test(self, state: StoreState) -> None:
        with self._lock:
            self._state = deepcopy(state)
