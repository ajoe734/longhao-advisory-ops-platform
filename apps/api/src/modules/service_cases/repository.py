from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from threading import RLock
from typing import Callable, Protocol, TypeVar

from .activities import ServiceActivity
from .domain import (
    AuditEvent,
    CaseInteraction,
    CaseResolution,
    IdempotencyReceipt,
    InboxReceipt,
    Job,
    OutboxEvent,
    ResponseApproval,
    ResponseAttempt,
    ResponseDispatch,
    ResponseDraft,
    ResponseReceipt,
    ServiceCase,
    SlaEvent,
)
from .fulfillment import FulfillmentRecord
from .ports import FinanceCosts


@dataclass
class StoredInboxReceipt(InboxReceipt):
    """Keep the verified stream and version on the receipt across restarts.

    ``core.inbox`` requires ``aggregate_type``, ``aggregate_version`` and
    ``schema_version`` NOT NULL; the bare domain ``InboxReceipt`` the
    in-memory fake stores does not carry them, so a durable repository needs
    a consumer that supplies this richer shape instead.
    """

    aggregate_type: str
    aggregate_version: int
    schema_version: str


@dataclass
class StoreState:
    cases: dict[tuple[str, str], ServiceCase] = field(default_factory=dict)
    case_number_index: dict[tuple[str, str], str] = field(default_factory=dict)
    # Immutable business identity -> original ServiceCase, including after closure.
    annual_review_cases: dict[tuple[str, str, str, str], str] = field(default_factory=dict)
    activities: dict[tuple[str, str], ServiceActivity] = field(default_factory=dict)
    interactions: dict[tuple[str, str], CaseInteraction] = field(default_factory=dict)
    inbound_messages: dict[tuple[str, str, str], tuple[str, str]] = field(default_factory=dict)
    fulfillments: dict[tuple[str, str], FulfillmentRecord] = field(default_factory=dict)
    # Cost reads commit the inputs and consistency checks with their audit event.
    # (tenant, case, revision) -> finance inputs, never computed totals.
    cost_snapshots: dict[tuple[str, str, str], FinanceCosts] = field(default_factory=dict, repr=False)
    # (tenant, kind, source) -> (finance version, source version, digest)
    cost_source_heads: dict[tuple[str, str, str], tuple[int, int, str]] = field(default_factory=dict, repr=False)
    cost_finance_versions: dict[str, int] = field(default_factory=dict, repr=False)
    # (tenant, fulfillment) -> (finance version, activity IDs, complete)
    cost_memberships: dict[tuple[str, str], tuple[int, set[str], bool]] = field(default_factory=dict, repr=False)
    sla_events: dict[tuple[str, str], SlaEvent] = field(default_factory=dict)
    response_drafts: dict[tuple[str, str], ResponseDraft] = field(default_factory=dict)
    response_approvals: dict[tuple[str, str], ResponseApproval] = field(default_factory=dict)
    response_dispatches: dict[tuple[str, str], ResponseDispatch] = field(default_factory=dict)
    response_attempts: dict[tuple[str, str], ResponseAttempt] = field(default_factory=dict)
    response_receipts: dict[tuple[str, str], ResponseReceipt] = field(default_factory=dict)
    case_resolutions: dict[tuple[str, str], CaseResolution] = field(default_factory=dict)
    audit_events: list[AuditEvent] = field(default_factory=list)
    outbox: dict[tuple[str, str], OutboxEvent] = field(default_factory=dict)
    inbox: dict[tuple[str, str, str, str], StoredInboxReceipt] = field(default_factory=dict)
    idempotency: dict[tuple[str, str, str, str], IdempotencyReceipt] = field(default_factory=dict)
    jobs: dict[tuple[str, str], Job] = field(default_factory=dict)
    webhook_nonces: dict[tuple[str, str, str], datetime] = field(default_factory=dict)


T = TypeVar("T")


@dataclass(frozen=True)
class Scope:
    """Which tenant a durable repository must scope its connection and advisory lock to.

    ``tenant_id`` is normally required; a caller may pass ``None`` only when
    every concrete deployment path actually supplies a tenant before the
    repository is a durable one (e.g. a worker's ``tenant_id=None`` default
    used only against :class:`InMemoryRepository`, which ignores ``scope``
    entirely). :class:`PostgresRepository` rejects a scope without a tenant.
    """

    tenant_id: str | None


class Repository(Protocol):
    """Shape required by every M13 service, worker and consumer entrypoint."""

    is_fake: bool

    def atomic(self, callback: Callable[[StoreState], T], *, scope: Scope) -> T:
        """Idempotent, atomic application. A raised error leaves no partial commit."""
        ...

    def read(self, callback: Callable[[StoreState], T], *, scope: Scope) -> T:
        """Read-only; never persists a mutation the callback happens to make."""
        ...


class InMemoryRepository:
    """Copy-on-write transaction adapter used by module and UAT tests.

    The callback's state, audit, outbox, inbox and idempotency changes become
    visible together. An exception rolls the complete transaction back.
    ``scope`` is accepted for interface parity with :class:`Repository` and
    ignored: the fake always exposes (and persists) the complete, every-tenant
    working set regardless of ``scope.tenant_id``.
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
