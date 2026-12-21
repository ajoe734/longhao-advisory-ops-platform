from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from modules.legendflow_delivery.domain import ConflictError, utc_now
from modules.legendflow_delivery.repository import InMemoryRepository, Scope, StoreState
from modules.legendflow_delivery.service import LegendflowDeliveryService


class RetryableTaskError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class UnknownExternalResult(Exception):
    def __init__(self, provider_ref: str) -> None:
        super().__init__(provider_ref)
        self.provider_ref = provider_ref


class EventPublisherPort(Protocol):
    is_fake: bool

    def publish(self, envelope: dict[str, Any]) -> str: ...

    def lookup(self, event_id: str) -> str: ...


class LocalEventBus:
    """Local adapter; records synthetic envelopes and never reaches a network."""

    is_fake = True

    def __init__(self) -> None:
        self.envelopes: dict[str, dict[str, Any]] = {}
        self.failure_mode: str | None = None

    def publish(self, envelope: dict[str, Any]) -> str:
        if self.failure_mode == "timeout":
            raise RetryableTaskError("local_bus_timeout")
        if self.failure_mode == "unknown":
            raise UnknownExternalResult(envelope["event_id"])
        self.envelopes.setdefault(envelope["event_id"], envelope)
        return "accepted"

    def lookup(self, event_id: str) -> str:
        return "accepted" if event_id in self.envelopes else "not_found"


@dataclass(frozen=True)
class OutboxWorkerResult:
    processed: int
    retried: int
    dead_lettered: int


class OutboxPublisher:
    """Publishes committed ``delivery.status_changed`` events to M08/M13."""

    def __init__(self, repository: InMemoryRepository, publisher: EventPublisherPort, *, max_attempts: int = 5) -> None:
        self.repository = repository
        self.publisher = publisher
        self.max_attempts = max_attempts

    def run_once(self, worker_id: str, limit: int = 50, *, tenant_id: str | None = None) -> OutboxWorkerResult:
        leased = self._lease(worker_id, limit, tenant_id=tenant_id)
        processed = retried = dead = 0
        for tenant_id, event_id in leased:
            event = self.repository.read(lambda state: state.outbox[(tenant_id, event_id)], scope=Scope(tenant_id, area="outbox"))
            try:
                result = self.publisher.publish(event.envelope())
                if result != "accepted":
                    raise RetryableTaskError("publisher_not_accepted")
                self._complete(tenant_id, event_id, worker_id)
                processed += 1
            except UnknownExternalResult:
                if self.publisher.lookup(event.event_id) == "accepted":
                    self._complete(tenant_id, event_id, worker_id)
                    processed += 1
                else:
                    is_dead = self._fail(tenant_id, event_id, worker_id, "publisher_unknown")
                    dead += int(is_dead)
                    retried += int(not is_dead)
            except RetryableTaskError as exc:
                is_dead = self._fail(tenant_id, event_id, worker_id, exc.code)
                dead += int(is_dead)
                retried += int(not is_dead)
        return OutboxWorkerResult(processed, retried, dead)

    def _lease(self, worker_id: str, limit: int, *, tenant_id: str | None = None) -> list[tuple[str, str]]:
        now = utc_now()

        def lease(state: StoreState) -> list[tuple[str, str]]:
            candidates = sorted(
                (
                    (key, event) for key, event in state.outbox.items()
                    if (tenant_id is None or key[0] == tenant_id)
                    and event.status in {"pending", "retry"}
                    and (event.next_attempt_at is None or event.next_attempt_at <= now)
                    and (event.lease_until is None or event.lease_until <= now)
                ),
                key=lambda item: (item[1].emitted_at, item[1].sequence_no),
            )[:limit]
            keys: list[tuple[str, str]] = []
            for key, event in candidates:
                event.status = "leased"
                event.lease_owner = worker_id
                event.lease_until = now + timedelta(seconds=30)
                keys.append(key)
            return keys

        return self.repository.atomic(lease, scope=Scope(tenant_id, area="outbox"))

    def _complete(self, tenant_id: str, event_id: str, worker_id: str) -> None:
        def complete(state: StoreState) -> None:
            event = state.outbox[(tenant_id, event_id)]
            if event.lease_owner != worker_id or event.status != "leased":
                raise ConflictError("outbox lease was lost", code="worker_lease_lost")
            event.status = "published"
            event.lease_owner = None
            event.lease_until = None
            event.last_error_code = None

        self.repository.atomic(complete, scope=Scope(tenant_id, area="outbox"))

    def _fail(self, tenant_id: str, event_id: str, worker_id: str, code: str) -> bool:
        now = utc_now()

        def fail(state: StoreState) -> bool:
            event = state.outbox[(tenant_id, event_id)]
            if event.lease_owner != worker_id or event.status != "leased":
                raise ConflictError("outbox lease was lost", code="worker_lease_lost")
            event.attempt_count += 1
            event.last_error_code = code
            event.lease_owner = None
            event.lease_until = None
            if event.attempt_count >= self.max_attempts:
                event.status = "dead_letter"
                return True
            event.status = "retry"
            event.next_attempt_at = now + timedelta(seconds=min(300, 2 ** event.attempt_count))
            return False

        return self.repository.atomic(fail, scope=Scope(tenant_id, area="outbox"))


@dataclass(frozen=True)
class DispatchWorkerResult:
    leased: int
    accepted: int
    failed: int
    unknown: int
    suppressed: int
    expired: int
    dead_lettered: int


class DispatchWorker:
    """Leases ``DispatchJob`` rows and drives one provider attempt each.

    A ``timeout``/``unknown`` provider result is always resolved by querying
    the provider for the message's stable idempotency key before deciding
    retry/dead-letter (see ``LegendflowDeliveryService.process_job``), so a
    worker restart never produces a second logical message.
    """

    def __init__(self, service: LegendflowDeliveryService) -> None:
        self.service = service

    def run_once(self, worker_id: str, tenant_id: str, limit: int = 20) -> DispatchWorkerResult:
        jobs = self.service.lease_jobs(worker_id, tenant_id, limit)
        tally = {"accepted": 0, "failed": 0, "unknown": 0, "suppressed": 0, "expired": 0, "dead_letter": 0}
        for job in jobs:
            outcome = self.service.process_job(worker_id, tenant_id, job.id)
            tally[outcome.result] = tally.get(outcome.result, 0) + 1
        return DispatchWorkerResult(
            leased=len(jobs), accepted=tally["accepted"], failed=tally["failed"], unknown=tally["unknown"],
            suppressed=tally["suppressed"], expired=tally["expired"], dead_lettered=tally["dead_letter"],
        )
