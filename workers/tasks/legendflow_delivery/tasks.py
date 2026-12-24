from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from modules.legendflow_delivery.domain import ConflictError, OutboxEvent, utc_now
from modules.legendflow_delivery.repository import Repository, Scope, StoreState
from modules.legendflow_delivery.service import LegendflowDeliveryService


_LEASE_LOST = "worker_lease_lost"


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
    # Events another worker took over. They are left untouched; that worker reports their outcome.
    lease_lost: int = 0


class OutboxPublisher:
    """Publishes committed ``delivery.status_changed`` events to M08/M13.

    An event whose lease was taken over is skipped and counted, so it cannot
    stop the rest of the batch. Any other error still ends the run.
    """

    def __init__(self, repository: Repository, publisher: EventPublisherPort, *, max_attempts: int = 5) -> None:
        self.repository = repository
        self.publisher = publisher
        self.max_attempts = max_attempts

    def run_once(self, worker_id: str, limit: int = 50, *, tenant_id: str | None = None) -> OutboxWorkerResult:
        processed = retried = dead = lost = 0
        for event in self._lease(worker_id, limit, tenant_id=tenant_id):
            try:
                result = self._deliver(event)
            except ConflictError as exc:
                if exc.code != _LEASE_LOST:
                    raise
                lost += 1
                continue
            processed += int(result == "published")
            retried += int(result == "retry")
            dead += int(result == "dead_letter")
        return OutboxWorkerResult(processed, retried, dead, lost)

    def _deliver(self, leased: OutboxEvent) -> str:
        event = self._renew(leased)
        try:
            if self.publisher.publish(event.envelope()) != "accepted":
                raise RetryableTaskError("publisher_not_accepted")
        except UnknownExternalResult:
            if self.publisher.lookup(event.event_id) != "accepted":
                return self._fail(event, "publisher_unknown")
        except RetryableTaskError as exc:
            return self._fail(event, exc.code)
        return self._complete(event)

    def _lease(self, worker_id: str, limit: int, *, tenant_id: str | None = None) -> list[OutboxEvent]:
        now = utc_now()

        def lease(state: StoreState) -> list[OutboxEvent]:
            selected = sorted(
                (
                    event for key, event in state.outbox.items()
                    if (tenant_id is None or key[0] == tenant_id)
                    and event.status in {"pending", "retry", "leased"}
                    and (event.next_attempt_at is None or event.next_attempt_at <= now)
                    and (event.lease_until is None or event.lease_until <= now)
                ),
                key=lambda event: (event.emitted_at, event.sequence_no),
            )[:limit]
            for event in selected:
                event.status = "leased"
                event.lease_owner = worker_id
                event.lease_until = now + timedelta(seconds=30)
            return selected

        return self.repository.atomic(lease, scope=Scope(tenant_id, area="outbox"))

    @staticmethod
    def _held(state: StoreState, leased: OutboxEvent) -> OutboxEvent:
        """The stored event, only while this exact lease still holds it.

        ``lease_until`` tells two leases apart when a restarted worker reuses its name.
        """
        event = state.outbox[(leased.tenant_id, leased.event_id)]
        if (event.status, event.lease_owner, event.lease_until) != ("leased", leased.lease_owner, leased.lease_until):
            raise ConflictError("outbox lease was lost", code=_LEASE_LOST)
        return event

    def _renew(self, leased: OutboxEvent) -> OutboxEvent:
        """Start each event on a full lease, so a slow one does not expire the rest of the batch."""
        now = utc_now()

        def renew(state: StoreState) -> OutboxEvent:
            event = self._held(state, leased)
            event.lease_until = now + timedelta(seconds=30)
            return event

        return self.repository.atomic(renew, scope=Scope(leased.tenant_id, area="outbox"))

    def _complete(self, leased: OutboxEvent) -> str:
        def complete(state: StoreState) -> str:
            event = self._held(state, leased)
            event.status = "published"
            event.lease_owner = None
            event.lease_until = None
            event.last_error_code = None
            return event.status

        return self.repository.atomic(complete, scope=Scope(leased.tenant_id, area="outbox"))

    def _fail(self, leased: OutboxEvent, code: str) -> str:
        now = utc_now()

        def fail(state: StoreState) -> str:
            event = self._held(state, leased)
            event.attempt_count += 1
            event.last_error_code = code
            event.lease_owner = None
            event.lease_until = None
            if event.attempt_count >= self.max_attempts:
                event.status = "dead_letter"
                return event.status
            event.status = "retry"
            event.next_attempt_at = now + timedelta(seconds=min(300, 2 ** event.attempt_count))
            return event.status

        return self.repository.atomic(fail, scope=Scope(leased.tenant_id, area="outbox"))


@dataclass(frozen=True)
class DispatchWorkerResult:
    leased: int
    accepted: int
    failed: int
    unknown: int
    suppressed: int
    expired: int
    dead_lettered: int
    # Jobs another worker took over or that were cancelled after leasing; left untouched.
    lease_lost: int = 0


class DispatchWorker:
    """Leases ``DispatchJob`` rows and drives one provider attempt each.

    A ``timeout``/``unknown`` provider result is always resolved by querying
    the provider for the message's stable idempotency key before deciding
    retry/dead-letter (see ``LegendflowDeliveryService.process_job``), so a
    worker restart never produces a second logical message. A job whose lease
    was lost is skipped and counted, so it cannot stop the rest of the batch;
    any other error still ends the run.
    """

    def __init__(self, service: LegendflowDeliveryService) -> None:
        self.service = service

    def run_once(self, worker_id: str, tenant_id: str, limit: int = 20) -> DispatchWorkerResult:
        jobs = self.service.lease_jobs(worker_id, tenant_id, limit)
        tally = {"accepted": 0, "failed": 0, "unknown": 0, "suppressed": 0, "expired": 0, "dead_letter": 0}
        lost = 0
        for job in jobs:
            try:
                outcome = self.service.process_job(worker_id, tenant_id, job.id, lease_until=job.lease_until)
            except ConflictError as exc:
                if exc.code != _LEASE_LOST:
                    raise
                lost += 1
                continue
            tally[outcome.result] = tally.get(outcome.result, 0) + 1
        return DispatchWorkerResult(
            leased=len(jobs), accepted=tally["accepted"], failed=tally["failed"], unknown=tally["unknown"],
            suppressed=tally["suppressed"], expired=tally["expired"], dead_lettered=tally["dead_letter"], lease_lost=lost,
        )
