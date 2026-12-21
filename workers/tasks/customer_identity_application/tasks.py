from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from modules.customer_identity_application.domain import ConflictError, Job, OutboxEvent, utc_now
from modules.customer_identity_application.repository import Repository, Scope, StoreState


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

    def lookup_correction(self, correction_request_id: str) -> str | None:
        """Return only a confirmed receipt for this ID. Never dispatch."""
        ...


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
        if self.failure_mode == "unknown":
            raise UnknownExternalResult(correction_id)
        return f"synthetic-legendflow-correction:{correction_id}"

    def lookup_correction(self, correction_request_id: str) -> str | None:
        if correction_request_id not in self.requests:
            return None
        return f"synthetic-legendflow-correction:{correction_request_id}"


class LegendFlowCorrectionWorker:
    """Dispatch a queued correction request while preserving the original answers.

    This worker does not mutate ``LegendFlowRegistration``.  A successful
    callback must arrive later as a new immutable registration source version.
    """

    def __init__(self, repository: Repository, adapter: LegendFlowCorrectionPort, *, scope: Scope | None = None) -> None:
        self.repository = repository
        self.scope = scope
        self.adapter = adapter

    def run_once(self, worker_id: str, limit: int = 50) -> WorkerResult:
        leased = self.repository.atomic(lambda state: self._lease(state, worker_id, limit, self.scope), scope=self.scope)
        processed = retried = dead = 0
        for job in leased:
            try:
                # An interrupted lease may have dispatched before it expired.
                # No provider contract currently proves a resend is safe.
                if job.attempt_count == 1:
                    reference = self.adapter.request_correction(job.payload)
                else:
                    reference = self.adapter.lookup_correction(job.payload["correction_request_id"])
                if not isinstance(reference, str) or not reference.strip() or len(reference) > 256:
                    raise RetryableTaskError("unconfirmed_correction_receipt")
            except (RetryableTaskError, UnknownExternalResult, OSError) as exc:
                code = exc.code if isinstance(exc, RetryableTaskError) else "legendflow_correction_unknown"
                terminal = self.repository.atomic(lambda state: self._fail(state, job, code), scope=self.scope)
                dead += int(terminal)
                retried += int(not terminal)
            else:
                self.repository.atomic(lambda state: self._complete(state, job, reference), scope=self.scope)
                processed += 1
        return WorkerResult(processed, retried, dead)

    @staticmethod
    def _lease(state: StoreState, worker_id: str, limit: int, scope: Scope | None = None) -> list[Job]:
        now = utc_now()
        leased: list[Job] = []
        for job in state.jobs.values():
            if scope and job.tenant_id != scope.tenant_id:
                continue
            if len(leased) >= limit or job.kind != "legendflow_correction_request":
                continue
            if job.status not in {"pending", "retry", "leased"} or (job.next_attempt_at is not None and job.next_attempt_at > now):
                continue
            if job.lease_until is not None and job.lease_until > now:
                continue
            # Historical jobs leased by the generic runner did not count attempts.
            if job.status != "pending":
                job.attempt_count = max(1, job.attempt_count)
            job.status = "leased"
            job.lease_owner = worker_id
            job.lease_until = now + timedelta(minutes=2)
            job.attempt_count += 1
            job.updated_at = now
            leased.append(job)
        return leased

    @staticmethod
    def _owned_job(state: StoreState, lease: Job) -> Job:
        job = state.jobs[(lease.tenant_id, lease.id)]
        if job.status != "leased" or job.lease_owner != lease.lease_owner or job.attempt_count != lease.attempt_count:
            raise ConflictError("correction job lease is no longer owned", code="job_lease_lost")
        return job

    def _complete(self, state: StoreState, lease: Job, provider_reference: str) -> None:
        job = self._owned_job(state, lease)
        now = utc_now()
        job.status = "completed"
        job.lease_owner = None
        job.lease_until = None
        job.last_error_code = None
        job.next_attempt_at = None
        job.updated_at = now
        correction = state.correction_requests[(job.tenant_id, job.payload["correction_request_id"])]
        correction.status = "sent"
        correction.provider_reference = provider_reference
        correction.version += 1
        correction.updated_at = now

    def _fail(self, state: StoreState, lease: Job, code: str) -> bool:
        job = self._owned_job(state, lease)
        now = utc_now()
        terminal = job.attempt_count >= job.max_attempts
        job.status = "manual_recovery" if terminal else "retry"
        job.lease_owner = None
        job.lease_until = None
        job.last_error_code = code
        job.next_attempt_at = None if terminal else now + timedelta(seconds=min(300, 2 ** job.attempt_count))
        job.updated_at = now
        correction = state.correction_requests[(job.tenant_id, job.payload["correction_request_id"])]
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
    def __init__(self, repository: Repository, publisher: EventPublisherPort, *, max_attempts: int = 5, scope: Scope | None = None) -> None:
        self.repository = repository
        self.scope = scope
        self.publisher = publisher
        self.max_attempts = max_attempts

    def run_once(self, worker_id: str, limit: int = 50) -> WorkerResult:
        leased = self._lease(worker_id, limit)
        processed = retried = dead = 0
        for event, reconcile in leased:
            try:
                result = self.publisher.lookup(event.event_id) if reconcile else "not_found"
                if result == "not_found":
                    try:
                        result = self.publisher.publish(event.envelope())
                    except UnknownExternalResult:
                        result = self.publisher.lookup(event.event_id)
                if result != "accepted":
                    raise RetryableTaskError("publisher_unknown")
            except (RetryableTaskError, UnknownExternalResult, OSError) as exc:
                code = exc.code if isinstance(exc, RetryableTaskError) else "publisher_unknown"
                is_dead = self._fail(event, code)
                dead += int(is_dead)
                retried += int(not is_dead)
            else:
                self._complete(event)
                processed += 1
        return WorkerResult(processed, retried, dead)

    def _lease(self, worker_id: str, limit: int) -> list[tuple[OutboxEvent, bool]]:
        now = utc_now()

        def lease(state: StoreState) -> list[tuple[OutboxEvent, bool]]:
            candidates = sorted(
                (
                    event for event in state.outbox.values()
                    if (self.scope is None or event.tenant_id == self.scope.tenant_id)
                    and event.status in {"pending", "retry", "leased"}
                    and (event.next_attempt_at is None or event.next_attempt_at <= now)
                    and (event.lease_until is None or event.lease_until <= now)
                ),
                key=lambda event: (event.emitted_at, event.sequence_no),
            )[:limit]
            claimed = []
            for event in candidates:
                claimed.append((event, event.status != "pending"))
                event.status = "leased"
                event.lease_owner = worker_id
                event.lease_until = now + timedelta(seconds=30)
            return claimed

        return self.repository.atomic(lease, scope=self.scope)

    @staticmethod
    def _owned_event(state: StoreState, lease: OutboxEvent) -> OutboxEvent:
        event = state.outbox[(lease.tenant_id, lease.event_id)]
        if (event.status != "leased" or event.lease_owner != lease.lease_owner
                or event.lease_until != lease.lease_until):
            raise ConflictError("outbox lease was lost", code="worker_lease_lost")
        return event

    def _complete(self, lease: OutboxEvent) -> None:
        def complete(state: StoreState) -> None:
            event = self._owned_event(state, lease)
            event.status = "published"
            event.lease_owner = None
            event.lease_until = None
            event.last_error_code = None

        self.repository.atomic(complete, scope=self.scope)

    def _fail(self, lease: OutboxEvent, code: str) -> bool:
        now = utc_now()

        def fail(state: StoreState) -> bool:
            event = self._owned_event(state, lease)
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

        return self.repository.atomic(fail, scope=self.scope)


class TaskRunner:
    """Lease and run M01 operational jobs with bounded retry and safe redrive."""

    def __init__(self, repository: Repository, *, scope: Scope | None = None) -> None:
        self.repository = repository
        self.scope = scope

    def lease(self, worker_id: str, limit: int = 20) -> list[Job]:
        now = utc_now()

        def lease_jobs(state: StoreState) -> list[Job]:
            selected = [
                job for job in state.jobs.values()
                if (self.scope is None or job.tenant_id == self.scope.tenant_id)
                and job.kind != "legendflow_correction_request" and job.status in {"pending", "retry"}
                and (job.next_attempt_at is None or job.next_attempt_at <= now)
                and (job.lease_until is None or job.lease_until <= now)
            ][:limit]
            for job in selected:
                job.status = "leased"
                job.lease_owner = worker_id
                job.lease_until = now + timedelta(seconds=30)
                job.updated_at = now
            return selected

        return self.repository.atomic(lease_jobs, scope=self.scope)

    def redrive(self, tenant_id: str, job_id: str, reason: str) -> Job:
        if self.scope and tenant_id != self.scope.tenant_id:
            raise ConflictError("job is outside the worker tenant")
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

        return self.repository.atomic(redrive_job, scope=self.scope)
