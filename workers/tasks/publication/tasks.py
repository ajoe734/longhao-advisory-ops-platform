from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

from modules.publication.domain import (
    ActorContext,
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    NotFoundError,
    OutboxEvent,
    new_id,
    utc_now,
)
from modules.publication.ports import (
    EventLookupResult,
    EventPublisherPort,
    LOOKUP_ACCEPTED,
    LOOKUP_CONFIRMED_NOT_SENT,
    LOOKUP_UNAVAILABLE,
    LOOKUP_UNCONFIRMED,
    LookupUnavailableError,
)
from modules.publication.repository import InMemoryRepository, StoreState
from modules.publication.send_journal import SendJournalError
from modules.publication.service import PublicationService, PublishOutcome


_LEASE_LOST = "worker_lease_lost"
_PUBLISHER_UNKNOWN = "publisher_unknown"
_PRESERVED_UNCONFIRMED_ERRORS = frozenset({"publisher_not_accepted", "local_bus_timeout"})


class RetryableTaskError(Exception):
    """A transport timeout does not establish that the event was unsent."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class UnknownExternalResult(Exception):
    def __init__(self, provider_ref: str) -> None:
        super().__init__(provider_ref)
        self.provider_ref = provider_ref


class LocalEventBus:
    """Local adapter; records synthetic envelopes and never reaches a network."""

    is_fake = True

    def __init__(self) -> None:
        self.envelopes: dict[str, dict[str, Any]] = {}
        self.failure_mode: str | None = None
        self.lookup_mode: str | None = None

    def publish(self, envelope: dict[str, Any]) -> str:
        if self.failure_mode == "timeout":
            raise RetryableTaskError("local_bus_timeout")
        if self.failure_mode == "unknown":
            raise UnknownExternalResult(envelope["event_id"])
        if self.failure_mode == "rejected":
            return "rejected"
        if self.envelopes.setdefault(envelope["event_id"], envelope) != envelope:
            raise UnknownExternalResult(envelope["event_id"])
        return "accepted"

    def lookup(self, event_id: str) -> str:
        if self.lookup_mode == "unavailable":
            raise LookupUnavailableError("local_bus_lookup_unavailable")
        if self.lookup_mode == "timeout":
            raise TimeoutError("local_bus_lookup_timeout")
        if self.lookup_mode == "unconfirmed":
            return LOOKUP_UNCONFIRMED
        if event_id in self.envelopes:
            return LOOKUP_ACCEPTED
        if self.lookup_mode == "confirmed_not_sent":
            return LOOKUP_CONFIRMED_NOT_SENT
        return "not_found"


@dataclass(frozen=True)
class WorkerResult:
    processed: int
    retried: int
    dead_lettered: int
    # Items another worker took over. They are left untouched; that worker reports their outcome.
    lease_lost: int = 0


def _require_lease(item: Any, worker_id: str, kind: str) -> None:
    if item.lease_owner != worker_id or item.status != "leased":
        raise ConflictError(f"{kind} lease was lost", code=_LEASE_LOST)


class OutboxPublisher:
    """Leases M08's own outbox (publication.created/withdrawn/corrected) to the shared bus."""

    def __init__(
        self,
        repository: InMemoryRepository,
        publisher: EventPublisherPort,
        *,
        max_attempts: int = 5,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.repository = repository
        self.publisher = publisher
        self.max_attempts = max_attempts
        self.clock = clock

    def run_once(self, worker_id: str, limit: int = 50) -> WorkerResult:
        leased = self._lease(worker_id, limit)
        processed = retried = dead = lost = 0
        for tenant_id, event_id in leased:
            try:
                result = self._deliver(tenant_id, event_id, worker_id)
            except ConflictError as exc:
                if exc.code != _LEASE_LOST:
                    raise
                lost += 1
                continue
            processed += int(result == "published")
            retried += int(result == "retry")
            dead += int(result == "dead_letter")
        return WorkerResult(processed, retried, dead, lost)

    def _classify_lookup(self, event: OutboxEvent, raw: Any) -> tuple[str, str | None]:
        envelopes = getattr(self.publisher, "envelopes", None)
        has_envelopes = isinstance(envelopes, dict)
        if isinstance(raw, EventLookupResult):
            status = raw.status
            reason = raw.reason
            provided_envelope = raw.envelope
        elif isinstance(raw, str):
            status = raw
            reason = None
            provided_envelope = None
        else:
            return "unconfirmed", None

        if status == LOOKUP_ACCEPTED:
            if provided_envelope is not None and provided_envelope != event.envelope():
                return "mismatch", "lookup_envelope_mismatch"
            if has_envelopes and envelopes.get(event.event_id) != event.envelope():
                return "mismatch", "lookup_envelope_mismatch"
            return "accepted", None
        if status == LOOKUP_CONFIRMED_NOT_SENT:
            if has_envelopes and event.event_id in envelopes:
                return "mismatch", "lookup_broker_contradiction"
            if provided_envelope is not None:
                return "mismatch", "lookup_broker_contradiction"
            return "confirmed_not_sent", None
        if status == LOOKUP_UNAVAILABLE:
            return "unavailable", reason or "lookup_unavailable"
        return "unconfirmed", reason

    def _deliver(self, tenant_id: str, event_id: str, worker_id: str) -> str:
        def prepare(state: StoreState) -> tuple[OutboxEvent, str | None, str | None, int]:
            event = state.outbox[(tenant_id, event_id)]
            _require_lease(event, worker_id, "outbox")
            publication = state.publications.get((tenant_id, event.aggregate_id))
            rec_version_id = publication.recommendation_version_id if publication is not None else None
            previous_error = event.last_error_code
            previous_attempts = event.attempt_count
            # Persist pending-check marker atomically before any external call.
            # Any crash, timeout, or takeover leaves the next owner lookup-only.
            event.last_error_code = _PUBLISHER_UNKNOWN
            return event, rec_version_id, previous_error, previous_attempts

        event, recommendation_version_id, previous_error, previous_attempts = self.repository.atomic(prepare)
        if recommendation_version_id is None:
            return self._dead_letter(tenant_id, event_id, worker_id, "send_journal_db_contradiction")
        journal = getattr(self.repository, "send_journal", None)
        if journal is None:
            return self._dead_letter(tenant_id, event_id, worker_id, "send_journal_not_configured")

        lookup_only = previous_attempts > 0 or previous_error is not None
        try:
            claim = journal.claim(event, recommendation_version_id, lookup_only=lookup_only)
        except SendJournalError as exc:
            if exc.retryable:
                return self._fail(tenant_id, event_id, worker_id, exc.code)
            return self._dead_letter(tenant_id, event_id, worker_id, exc.code)

        if claim.mode == "send" and claim.ticket is not None:
            receipt: Any = None
            try:
                self.repository.read(
                    lambda state: _require_lease(state.outbox[(tenant_id, event_id)], worker_id, "outbox")
                )
                receipt = self.publisher.publish(event.envelope())
            except (UnknownExternalResult, TimeoutError, ConnectionError, DependencyUnavailableError):
                receipt = None
            except RetryableTaskError as exc:
                # Never release the claim on a transport retry error.
                return self._fail(tenant_id, event_id, worker_id, exc.code)

            if isinstance(receipt, str) and receipt == "accepted":
                try:
                    journal.confirm_accepted(claim)
                except SendJournalError as exc:
                    if exc.retryable:
                        return self._fail(tenant_id, event_id, worker_id, exc.code)
                    return self._dead_letter(tenant_id, event_id, worker_id, exc.code)
                self._complete(tenant_id, event_id, worker_id)
                return "published"
            if isinstance(receipt, str) and receipt == "rejected":
                return self._fail(tenant_id, event_id, worker_id, "publisher_not_accepted")

        # Lookup-first path for takeover, timeout, unknown, restore, or abnormal receipt.
        lookup_fn = getattr(self.publisher, "lookup", None)
        if not callable(lookup_fn):
            return self._dead_letter(tenant_id, event_id, worker_id, "lookup_unavailable")
        try:
            raw_lookup = lookup_fn(event_id)
        except (NotImplementedError, LookupUnavailableError, DependencyUnavailableError) as exc:
            code = getattr(exc, "code", None) or "lookup_unavailable"
            return self._dead_letter(tenant_id, event_id, worker_id, code)
        except (UnknownExternalResult, RetryableTaskError, TimeoutError, ConnectionError):
            classification, reason = "unconfirmed", None
        else:
            classification, reason = self._classify_lookup(event, raw_lookup)

        if classification == "accepted":
            try:
                journal.confirm_accepted(claim)
            except SendJournalError as exc:
                if exc.retryable:
                    return self._fail(tenant_id, event_id, worker_id, exc.code)
                return self._dead_letter(tenant_id, event_id, worker_id, exc.code)
            self._complete(tenant_id, event_id, worker_id)
            return "published"
        if classification == "mismatch":
            return self._dead_letter(tenant_id, event_id, worker_id, reason or "lookup_envelope_mismatch")
        if classification == "unavailable":
            return self._dead_letter(tenant_id, event_id, worker_id, reason or "lookup_unavailable")
        if classification != "confirmed_not_sent":
            error_code = (
                previous_error
                if lookup_only and previous_error in _PRESERVED_UNCONFIRMED_ERRORS
                else _PUBLISHER_UNKNOWN
            )
            return self._fail(tenant_id, event_id, worker_id, error_code)

        # Authoritative confirmed_not_sent is the ONLY path allowed to resend.
        try:
            resend_claim = journal.reclaim_for_confirmed_resend(claim, event, recommendation_version_id)
        except SendJournalError as exc:
            if exc.retryable:
                return self._fail(tenant_id, event_id, worker_id, exc.code)
            return self._dead_letter(tenant_id, event_id, worker_id, exc.code)

        try:
            self.repository.read(
                lambda state: _require_lease(state.outbox[(tenant_id, event_id)], worker_id, "outbox")
            )
            resend_receipt = self.publisher.publish(event.envelope())
        except (UnknownExternalResult, TimeoutError, ConnectionError, DependencyUnavailableError):
            return self._fail(tenant_id, event_id, worker_id, _PUBLISHER_UNKNOWN)
        except RetryableTaskError as exc:
            return self._fail(tenant_id, event_id, worker_id, exc.code)

        if isinstance(resend_receipt, str) and resend_receipt == "accepted":
            try:
                journal.confirm_accepted(resend_claim)
            except SendJournalError as exc:
                if exc.retryable:
                    return self._fail(tenant_id, event_id, worker_id, exc.code)
                return self._dead_letter(tenant_id, event_id, worker_id, exc.code)
            self._complete(tenant_id, event_id, worker_id)
            return "published"
        if isinstance(resend_receipt, str) and resend_receipt == "rejected":
            return self._fail(tenant_id, event_id, worker_id, "publisher_not_accepted")
        return self._fail(tenant_id, event_id, worker_id, _PUBLISHER_UNKNOWN)

    def _lease(self, worker_id: str, limit: int) -> list[tuple[str, str]]:
        now = self.clock()

        def eligible(event) -> bool:
            if event.next_attempt_at is not None and event.next_attempt_at > now:
                return False
            if event.status in {"pending", "retry"}:
                return True
            # A "leased" row whose lease expired (worker crashed/stalled)
            # must be reclaimable, or it is stuck forever.
            return event.status == "leased" and event.lease_until is not None and event.lease_until <= now

        def lease(state: StoreState) -> list[tuple[str, str]]:
            candidates = sorted(
                ((key, event) for key, event in state.outbox.items() if eligible(event)),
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
            _require_lease(event, worker_id, "outbox")
            event.status = "published"
            event.lease_owner = None
            event.lease_until = None
            event.last_error_code = None

        self.repository.atomic(complete)

    def _fail(self, tenant_id: str, event_id: str, worker_id: str, code: str) -> str:
        now = self.clock()

        def fail(state: StoreState) -> str:
            event = state.outbox[(tenant_id, event_id)]
            _require_lease(event, worker_id, "outbox")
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

        return self.repository.atomic(fail)

    def _dead_letter(self, tenant_id: str, event_id: str, worker_id: str, code: str) -> str:
        def dead(state: StoreState) -> str:
            event = state.outbox[(tenant_id, event_id)]
            _require_lease(event, worker_id, "outbox")
            event.attempt_count += 1
            event.last_error_code = code
            event.lease_owner = None
            event.lease_until = None
            event.next_attempt_at = None
            event.status = "dead_letter"
            return event.status

        return self.repository.atomic(dead)


class PublicationWorker:
    """Leases ``publish_recommendation_version`` jobs with bounded retry, timeout,

    deadletter and safe redrive. All the publish decision logic (hash
    cross-check, expiry, audience resolution) lives in
    :class:`PublicationService.process_publish_job`; this worker only owns
    scheduling.
    """

    def __init__(self, service: PublicationService) -> None:
        self.service = service
        self.repository = service.repository
        self.clock = service._clock

    def lease(self, worker_id: str, limit: int = 20) -> list[tuple[str, str]]:
        now = self.clock()

        def eligible(job) -> bool:
            if job.kind != "publish_recommendation_version":
                return False
            if job.next_attempt_at is not None and job.next_attempt_at > now:
                return False
            if job.status in {"pending", "retry"}:
                return True
            # A "leased" job whose lease expired (worker crashed/stalled)
            # must be reclaimable, or it is stuck forever (UAT-M08-011).
            return job.status == "leased" and job.lease_until is not None and job.lease_until <= now

        def lease_jobs(state: StoreState) -> list[tuple[str, str]]:
            selected = [(tenant, job.id) for (tenant, _), job in state.jobs.items() if eligible(job)][:limit]
            for tenant, job_id in selected:
                job = state.jobs[(tenant, job_id)]
                job.status = "leased"
                job.lease_owner = worker_id
                job.lease_until = now + timedelta(seconds=30)
                job.updated_at = now
            return selected

        return self.repository.atomic(lease_jobs)

    def run_once(self, worker_id: str, limit: int = 20) -> WorkerResult:
        leased = self.lease(worker_id, limit)
        published = retried = dead = lost = 0
        for tenant_id, job_id in leased:
            try:
                # The service refuses a job another worker holds, but not one
                # that worker already finished or rescheduled.
                self.repository.read(lambda state: _require_lease(state.jobs[(tenant_id, job_id)], worker_id, "publish job"))
                outcome = self.service.process_publish_job(job_id, tenant_id, worker_id)
            except ConflictError as exc:
                if exc.code != _LEASE_LOST:
                    raise
                lost += 1
                continue
            if outcome.status == "published":
                published += 1
            elif outcome.status == "retry":
                retried += 1
            elif outcome.status in {"dead_letter"}:
                dead += 1
        return WorkerResult(published, retried, dead, lost)

    def redrive(self, tenant_id: str, job_id: str, actor: ActorContext, reason: str) -> PublishOutcome:
        if not reason.strip():
            raise ValueError("manual redrive requires a reason")
        # Reuses the same role gate as withdraw_publication: redrive overrides
        # an automated dead-letter decision and must stay compliance-ops-only.
        self.service._authorize(actor, {"compliance_supervisor"}, operation="redrive_publish_job")
        if actor.tenant_id != tenant_id:
            # Role check alone is not tenant isolation: a compliance_supervisor
            # from another tenant must not redrive or audit-touch this tenant's job.
            self.service._audit_failure(actor, "redrive_publish_job", None, "forbidden")
            raise ForbiddenError("actor cannot redrive jobs for another tenant")
        worker_id = f"redrive:{actor.actor_id}"
        now = self.clock()
        audit_correlation_id = new_id()

        def redrive_job(state: StoreState) -> None:
            job = state.jobs.get((tenant_id, job_id))
            if job is None:
                raise NotFoundError("publish job was not found")
            if job.status != "dead_letter":
                raise ConflictError("only dead-letter jobs can be redriven", code="job_not_dead_letter")
            job.status = "leased"
            job.lease_owner = worker_id
            job.lease_until = now + timedelta(seconds=30)
            job.next_attempt_at = None
            job.redrive_reason = reason[:500]
            job.updated_at = now
            self.service._audit_as(
                state, tenant_id, actor.actor_id, actor.purpose, "redrive_publish_job",
                "job", job.id, job.attempt_count, audit_correlation_id, "accepted", reason[:500],
            )

        self.repository.atomic(redrive_job)
        return self.service.process_publish_job(job_id, tenant_id, worker_id)
