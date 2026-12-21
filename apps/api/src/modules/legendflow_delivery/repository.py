from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from threading import RLock
from typing import Any, Callable, Protocol, TypeVar

from .domain import (
    AuditEvent,
    ChannelBinding,
    CommunicationPreference,
    Delivery,
    DeliveryAttempt,
    DeliveryReceiptRecord,
    DispatchJob,
    EntitlementProjection,
    IdempotencyReceipt,
    InboxReceipt,
    OutboxEvent,
    PublicationProjection,
    WebhookNonceReceipt,
)


@dataclass(frozen=True)
class PendingSend:
    authorized_at: datetime
    decision_id: str


@dataclass
class StoredInboxReceipt(InboxReceipt):
    """Keep the verified stream and version on the receipt across restarts."""

    aggregate_type: str
    aggregate_version: int
    schema_version: str


@dataclass
class StoreState:
    deliveries: dict[tuple[str, str], Delivery] = field(default_factory=dict)
    delivery_by_idempotency_key: dict[tuple[str, str], str] = field(default_factory=dict)
    attempts: dict[tuple[str, str], DeliveryAttempt] = field(default_factory=dict)
    receipts: dict[tuple[str, str], DeliveryReceiptRecord] = field(default_factory=dict)
    receipt_index: dict[tuple[str, str, str], str] = field(default_factory=dict)
    channel_bindings: dict[tuple[str, str], ChannelBinding] = field(default_factory=dict)
    binding_index: dict[tuple[str, str, str, str], str] = field(default_factory=dict)
    preferences: dict[tuple[str, str], CommunicationPreference] = field(default_factory=dict)
    preference_index: dict[tuple[str, str, str, str], str] = field(default_factory=dict)
    jobs: dict[tuple[str, str], DispatchJob] = field(default_factory=dict)
    # An interrupted send must be resolved by lookup even if finalization never committed.
    provider_pending: dict[tuple[str, str], PendingSend] = field(default_factory=dict)
    job_by_message: dict[tuple[str, str], str] = field(default_factory=dict)
    publications: dict[tuple[str, str], PublicationProjection] = field(default_factory=dict)
    entitlements: dict[tuple[str, str], EntitlementProjection] = field(default_factory=dict)
    suppressions: dict[tuple[str, str, str], bool] = field(default_factory=dict)
    consents: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    #: (tenant_id, customer_id, contract_id) -> terminated_at; keyed per contract so
    #: terminating one contract never blocks dispatch for the customer's other contracts.
    terminated_customers: dict[tuple[str, str, str], Any] = field(default_factory=dict)
    #: (tenant_id, replacement_publication_id) -> original_publication_id, recorded when
    #: publication.corrected arrives so replacement deliveries can be linked either order.
    correction_links: dict[tuple[str, str], str] = field(default_factory=dict)
    revoked_signatures: dict[tuple[str, str], str] = field(default_factory=dict)
    identity_links: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    webhook_nonces: dict[tuple[str, str], WebhookNonceReceipt] = field(default_factory=dict)
    audit_events: list[AuditEvent] = field(default_factory=list)
    outbox: dict[tuple[str, str], OutboxEvent] = field(default_factory=dict)
    inbox: dict[tuple[str, str, str, str], StoredInboxReceipt] = field(default_factory=dict)
    idempotency: dict[tuple[str, str, str, str], IdempotencyReceipt] = field(default_factory=dict)
    automation_runs: dict[tuple[str, str], Any] = field(default_factory=dict)
    automation_reviews: dict[tuple[str, str], Any] = field(default_factory=dict)


T = TypeVar("T")


@dataclass(frozen=True)
class Scope:
    """Tenant from trusted context, plus which rows one callback needs.

    ``area`` tells a durable repository which collections to load before the
    callback runs; the in-memory fake ignores it and always exposes the full
    working set. ``command`` (actor_id, operation, idempotency_key) lets a
    durable repository preload exactly one ``IdempotencyReceipt`` instead of
    every receipt ever recorded for the tenant.
    """

    tenant_id: str | None
    area: str
    command: tuple[str, str, str] | None = None
    customer_id: str | None = None


class Repository(Protocol):
    """Shape required by every M09 service, worker and consumer entrypoint."""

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
    ignored: the fake always exposes (and persists) the complete tenant-wide
    working set, independent of ``scope.area``.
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
