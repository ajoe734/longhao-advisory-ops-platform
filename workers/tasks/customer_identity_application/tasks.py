from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from modules.customer_identity_application.domain import ConflictError, Job, utc_now
from modules.customer_identity_application.repository import InMemoryRepository, StoreState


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


class LegendFlowCorrectionPort(Protocol):
    """Local contract for returning a correction request to the customer site."""

    is_fake: bool

    def request_correction(self, payload: dict[str, Any]) -> str: ...


class LocalLegendFlowCorrectionAdapter:
    """Synthetic adapter recording correction requests without contacting LegendFlow."""

    is_fake = True

    def __init__(self) -> None:
        self.requests: dict[str, dict[str, Any]] = {}
        self.failure_mode: str | None = None

    def request_correction(self, payload: dict[str, Any]) -> str:
        if self.failure_mode == "timeout":
            raise RetryableTaskError("legendflow_correction_timeout")
        correction_id = str(payload["correction_request_id"])
        self.requests.setdefault(correction_id, dict(payload))
        return f"synthetic-legendflow-correction:{correction_id}"


class LegendFlowCorrectionWorker:
    """Dispatch a queued correction request while preserving the original answers.

    This worker does not mutate ``LegendFlowRegistration``.  A successful
    callback must arrive later as a new immutable registration source version.
    """

    def __init__(self, repository: InMemoryRepository, adapter: LegendFlowCorrectionPort) -> None:
        self.repository = repository
        self.adapter = adapter

    def run_once(self, worker_id: str, limit: int = 50) -> WorkerResult:
        leased = self.repository.atomic(lambda state: self._lease(state, worker_id, limit))
        processed = retried = dead = 0
        for tenant_id, job_id in leased:
            job = self.repository.read(lambda state: state.jobs[(tenant_id, job_id)])
            try:
                provider_reference = self.adapter.request_correction(job.payload)
                self.repository.atomic(lambda state: self._complete(state, tenant_id, job_id, worker_id, provider_reference))
                processed += 1
            except RetryableTaskError as exc:
                terminal = self.repository.atomic(lambda state: self._fail(state, tenant_id, job_id, worker_id, exc.code))
                dead += int(terminal)
                retried += int(not terminal)
        return WorkerResult(processed, retried, dead)

    @staticmethod
    def _lease(state: StoreState, worker_id: str, limit: int) -> list[tuple[str, str]]:
        now = utc_now()
        leased: list[tuple[str, str]] = []
        for (tenant_id, job_id), job in state.jobs.items():
            if len(leased) >= limit or job.kind != "legendflow_correction_request":
                continue
            if job.status not in {"pending", "retry"} or (job.next_attempt_at is not None and job.next_attempt_at > now):
                continue
            if job.lease_until is not None and job.lease_until > now:
                continue
            job.status = "leased"
            job.lease_owner = worker_id
            job.lease_until = now + timedelta(minutes=2)
            job.attempt_count += 1
            job.updated_at = now
            leased.append((tenant_id, job_id))
        return leased

    @staticmethod
    def _correction(state: StoreState, tenant_id: str, job: Job):
        correction_id = str(job.payload["correction_request_id"])
        return state.correction_requests[(tenant_id, correction_id)]

    def _complete(self, state: StoreState, tenant_id: str, job_id: str, worker_id: str, provider_reference: str) -> None:
        job = state.jobs[(tenant_id, job_id)]
        if job.status != "leased" or job.lease_owner != worker_id:
            raise ConflictError("correction job lease is no longer owned", code="job_lease_lost")
        now = utc_now()
        job.status = "completed"
        job.lease_owner = None
        job.lease_until = None
        job.last_error_code = None
        job.updated_at = now
        correction = self._correction(state, tenant_id, job)
        correction.status = "sent"
        correction.provider_reference = provider_reference
        correction.version += 1
        correction.updated_at = now

    def _fail(self, state: StoreState, tenant_id: str, job_id: str, worker_id: str, code: str) -> bool:
        job = state.jobs[(tenant_id, job_id)]
        if job.status != "leased" or job.lease_owner != worker_id:
            raise ConflictError("correction job lease is no longer owned", code="job_lease_lost")
        now = utc_now()
        terminal = job.attempt_count >= job.max_attempts
        job.status = "manual_recovery" if terminal else "retry"
        job.lease_owner = None
        job.lease_until = None
        job.last_error_code = code
        job.next_attempt_at = None if terminal else now + timedelta(seconds=min(300, 2 ** job.attempt_count))
        job.updated_at = now
        correction = self._correction(state, tenant_id, job)
        correction.status = "manual_recovery" if terminal else "retry"
        correction.version += 1
        correction.updated_at = now
        return terminal


@dataclass(frozen=True)
class WorkerResult:
    processed: int
    retried: int
    dead_lettered: int


class OutboxPublisher:
    def __init__(self, repository: InMemoryRepository, publisher: EventPublisherPort, *, max_attempts: int = 5) -> None:
        self.repository = repository
        self.publisher = publisher
        self.max_attempts = max_attempts

    def run_once(self, worker_id: str, limit: int = 50) -> WorkerResult:
        leased = self._lease(worker_id, limit)
        processed = retried = dead = 0
        for tenant_id, event_id in leased:
            event = self.repository.read(lambda state: state.outbox[(tenant_id, event_id)])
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
        return WorkerResult(processed, retried, dead)

    def _lease(self, worker_id: str, limit: int) -> list[tuple[str, str]]:
        now = utc_now()

        def lease(state: StoreState) -> list[tuple[str, str]]:
            candidates = sorted(
                (
                    (key, event) for key, event in state.outbox.items()
                    if event.status in {"pending", "retry"}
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

        return self.repository.atomic(lease)

    def _complete(self, tenant_id: str, event_id: str, worker_id: str) -> None:
        def complete(state: StoreState) -> None:
            event = state.outbox[(tenant_id, event_id)]
            if event.lease_owner != worker_id or event.status != "leased":
                raise ConflictError("outbox lease was lost", code="worker_lease_lost")
            event.status = "published"
            event.lease_owner = None
            event.lease_until = None
            event.last_error_code = None

        self.repository.atomic(complete)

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

        return self.repository.atomic(fail)


class TaskRunner:
    """Lease and run M01 operational jobs with bounded retry and safe redrive."""

    def __init__(self, repository: InMemoryRepository) -> None:
        self.repository = repository

    def lease(self, worker_id: str, limit: int = 20) -> list[Job]:
        now = utc_now()

        def lease_jobs(state: StoreState) -> list[Job]:
            selected = [
                job for job in state.jobs.values()
                if job.status in {"pending", "retry"}
                and (job.next_attempt_at is None or job.next_attempt_at <= now)
                and (job.lease_until is None or job.lease_until <= now)
            ][:limit]
            for job in selected:
                job.status = "leased"
                job.lease_owner = worker_id
                job.lease_until = now + timedelta(seconds=30)
                job.updated_at = now
            return selected

        return self.repository.atomic(lease_jobs)

    def redrive(self, tenant_id: str, job_id: str, reason: str) -> Job:
        if not reason.strip():
            raise ValueError("manual redrive requires a reason")

        def redrive_job(state: StoreState) -> Job:
            job = state.jobs[(tenant_id, job_id)]
            if job.status != "dead_letter":
                raise ConflictError("only dead-letter jobs can be redriven", code="job_not_dead_letter")
            job.status = "retry"
            job.next_attempt_at = utc_now()
            job.lease_owner = None
            job.lease_until = None
            job.redrive_reason = reason[:500]
            job.updated_at = utc_now()
            return job

        return self.repository.atomic(redrive_job)
