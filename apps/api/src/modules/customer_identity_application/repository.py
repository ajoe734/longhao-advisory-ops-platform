from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from threading import RLock
from typing import Any, Callable, Protocol, TypeVar

from .domain import (
    ActorContext,
    Application,
    AuditEvent,
    Consent,
    Customer,
    ExternalIdentity,
    IdempotencyReceipt,
    InboxReceipt,
    Job,
    LegendFlowRegistration,
    MergeCase,
    OutboxEvent,
    RegistrationCorrectionRequest,
)


@dataclass(frozen=True)
class Scope:
    tenant_id: str
    actor_id: str

    @classmethod
    def of(cls, context: ActorContext) -> Scope:
        return cls(context.tenant_id, context.actor_id)


@dataclass
class ReceivedEvent(InboxReceipt):
    aggregate_type: str = ""
    schema_version: str = "1.0.0"


@dataclass
class StoreState:
    # Proof metadata needed for new rows, not exposed on the wire.
    assurance_levels: dict[tuple[str, str], str] = field(default_factory=dict)
    contact_types: dict[tuple[str, str], str] = field(default_factory=dict)
    customers: dict[tuple[str, str], Customer] = field(default_factory=dict)
    identities: dict[tuple[str, str], ExternalIdentity] = field(default_factory=dict)
    identity_index: dict[tuple[str, str, str], str] = field(default_factory=dict)
    contact_index: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    applications: dict[tuple[str, str], Application] = field(default_factory=dict)
    consents: dict[tuple[str, str], Consent] = field(default_factory=dict)
    registrations: dict[tuple[str, str, int], LegendFlowRegistration] = field(default_factory=dict)
    registration_events: dict[tuple[str, str], tuple[str, str]] = field(default_factory=dict)
    registration_latest_versions: dict[tuple[str, str], int] = field(default_factory=dict)
    correction_requests: dict[tuple[str, str], RegistrationCorrectionRequest] = field(default_factory=dict)
    merge_cases: dict[tuple[str, str], MergeCase] = field(default_factory=dict)
    aliases: dict[tuple[str, str], str] = field(default_factory=dict)
    audit_events: list[AuditEvent] = field(default_factory=list)
    outbox: dict[tuple[str, str], OutboxEvent] = field(default_factory=dict)
    inbox: dict[tuple[str, str, str, str], InboxReceipt] = field(default_factory=dict)
    idempotency: dict[tuple[str, str, str, str], IdempotencyReceipt] = field(default_factory=dict)
    jobs: dict[tuple[str, str], Job] = field(default_factory=dict)
    automation_runs: dict[tuple[str, str], Any] = field(default_factory=dict)
    automation_reviews: dict[tuple[str, str], Any] = field(default_factory=dict)

    def next_sequence(self, tenant_id: str, aggregate_type: str, aggregate_id: str) -> int:
        return 1 + max((
            event.sequence_no for (tenant, _), event in self.outbox.items()
            if tenant == tenant_id and event.aggregate_type == aggregate_type and event.aggregate_id == aggregate_id
        ), default=0)

    def open_corrections(self, registration: LegendFlowRegistration) -> list[RegistrationCorrectionRequest]:
        # No resolution command exists yet. Every notification state, including
        # sent, still represents an open request. Preserve historical duplicates.
        return sorted(
            (row for (tenant, _), row in self.correction_requests.items()
             if tenant == row.tenant_id == registration.tenant_id
             and row.registration_id == registration.id and row.customer_id == registration.customer_id),
            key=lambda row: (row.created_at, row.id),
        )

    def correction_job_id(self, request: RegistrationCorrectionRequest) -> str | None:
        matches = [
            job.id for (tenant, _), job in self.jobs.items()
            if tenant == job.tenant_id == request.tenant_id and job.kind == "legendflow_correction_request"
            and job.payload.get("correction_request_id") == request.id
            and job.payload.get("registration_id") == request.registration_id
            and job.payload.get("customer_id") == request.customer_id
        ]
        return matches[0] if len(matches) == 1 else None


T = TypeVar("T")


class Repository(Protocol):
    is_fake: bool

    def atomic(self, callback: Callable[[StoreState], T], *, scope: Scope | None) -> T: ...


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

    def read(self, callback: Callable[[StoreState], T]) -> T:
        with self._lock:
            return deepcopy(callback(self._state))

    def snapshot(self) -> StoreState:
        return self.read(lambda state: state)

    def replace_for_test(self, state: StoreState) -> None:
        with self._lock:
            self._state = deepcopy(state)
