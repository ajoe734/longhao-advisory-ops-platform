from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Protocol

from modules.compliance.gate import SERVICE_ACTIVATION
from modules.contracts_entitlements.domain import ActorContext, ConflictError, DomainError, Job, utc_now
from modules.contracts_entitlements.ports import CompanyReturnPort
from modules.contracts_entitlements.repository import InMemoryRepository, StoreState
from modules.contracts_entitlements.service import COMPANY_RETURN, ContractsEntitlementsService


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
    """Local adapter; records synthetic envelopes and never reaches a network.

    Stands in for both the shared event bus and the LegendFlow entitlement
    projection notifier. Real delivery to LegendFlow remains NOT_CONNECTED.
    """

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
class WorkerResult:
    processed: int
    retried: int
    dead_lettered: int


class OutboxPublisher:
    def __init__(
        self, repository: InMemoryRepository, publisher: EventPublisherPort, *,
        max_attempts: int = 5, clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.repository = repository
        self.publisher = publisher
        self.max_attempts = max_attempts
        self._clock = clock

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
        now = self._clock()

        def lease(state: StoreState) -> list[tuple[str, str]]:
            candidates = sorted(
                (
                    (key, event) for key, event in state.outbox.items()
                    if (
                        (event.status in {"pending", "retry"} and (event.next_attempt_at is None or event.next_attempt_at <= now))
                        or (event.status == "leased" and event.lease_until is not None and event.lease_until <= now)
                    )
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
        now = self._clock()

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
    """Lease and run M02 operational jobs with bounded retry and safe redrive."""

    def __init__(self, repository: InMemoryRepository, *, clock: Callable[[], datetime] = utc_now) -> None:
        self.repository = repository
        self._clock = clock

    def lease(self, worker_id: str, limit: int = 20, *, kinds: set[str] | None = None) -> list[Job]:
        now = self._clock()

        def lease_jobs(state: StoreState) -> list[Job]:
            selected = [
                job for job in state.jobs.values()
                if (kinds is None or job.kind in kinds)
                and (
                    (job.status in {"pending", "retry"} and (job.next_attempt_at is None or job.next_attempt_at <= now))
                    or (job.status == "leased" and job.lease_until is not None and job.lease_until <= now)
                )
            ][:limit]
            for job in selected:
                job.status = "leased"
                job.lease_owner = worker_id
                job.lease_until = now + timedelta(seconds=30)
                job.updated_at = now
            return selected

        return self.repository.atomic(lease_jobs)

    def complete(self, tenant_id: str, job_id: str, worker_id: str, result: dict[str, Any] | None = None) -> None:
        def finish(state: StoreState) -> None:
            job = state.jobs[(tenant_id, job_id)]
            if job.lease_owner != worker_id or job.status != "leased":
                raise ConflictError("job lease was lost", code="worker_lease_lost")
            job.status = "done"
            job.result = result
            job.last_error_code = None
            job.lease_owner = None
            job.lease_until = None
            job.updated_at = self._clock()

        self.repository.atomic(finish)

    def fail(self, job: Job, worker_id: str, code: str | None = None, *, final: bool = False) -> bool:
        now = self._clock()

        def give_up(state: StoreState) -> bool:
            stored = state.jobs[(job.tenant_id, job.id)]
            if stored.lease_owner != worker_id or stored.status != "leased":
                raise ConflictError("job lease was lost", code="worker_lease_lost")
            stored.attempt_count += 1
            stored.last_error_code = code
            stored.lease_owner = None
            stored.lease_until = None
            stored.updated_at = now
            if final or stored.attempt_count >= stored.max_attempts:
                stored.status = "dead_letter"
                return True
            stored.status = "retry"
            stored.next_attempt_at = now + timedelta(seconds=min(300, 2 ** stored.attempt_count))
            return False

        return self.repository.atomic(give_up)

    def redrive(self, tenant_id: str, job_id: str, reason: str) -> Job:
        if not reason.strip():
            raise ValueError("manual redrive requires a reason")
        now = self._clock()

        def redrive_job(state: StoreState) -> Job:
            job = state.jobs[(tenant_id, job_id)]
            if job.status != "dead_letter":
                raise ConflictError("only dead-letter jobs can be redriven", code="job_not_dead_letter")
            job.status = "retry"
            job.next_attempt_at = now
            job.lease_owner = None
            job.lease_until = None
            job.redrive_reason = reason[:500]
            job.updated_at = now
            return job

        return self.repository.atomic(redrive_job)


def _entitlement_service_identity(tenant_id: str) -> ActorContext:
    return ActorContext(
        tenant_id, "00000000-0000-0000-0000-000000000003",
        frozenset({"entitlement_service"}), principal_type="service", purpose="gate_recheck",
    )


class EntitlementRecheckWorker:
    """Processes gate-change jobs produced by the inbound event consumer.

    It only re-triggers ``evaluate_entitlements`` for a contract that already
    exists (i.e. the application was already accepted); it never grants
    entitlements on its own authority and never acts before a human company
    acceptance decision has been recorded.
    """

    def __init__(self, repository: InMemoryRepository, service: ContractsEntitlementsService, *, clock: Callable[[], datetime] = utc_now) -> None:
        self.repository = repository
        self.service = service
        self._clock = clock

    _KINDS = {"gate_changed_recheck", "payment_confirmed_recheck", "refund_confirmed_recheck"}

    def run_once(self, worker_id: str, limit: int = 20) -> WorkerResult:
        runner = TaskRunner(self.repository, clock=self._clock)
        jobs = runner.lease(worker_id, limit, kinds=self._KINDS)
        processed = retried = dead = 0
        for job in jobs:
            try:
                if job.kind == "refund_confirmed_recheck":
                    contract_id = job.payload["contract_id"]
                else:
                    application_id = job.payload["application_id"]
                    contract_id = self.repository.read(lambda state: state.contract_by_application.get((job.tenant_id, application_id)))
                if contract_id is None:
                    if job.kind == "payment_confirmed_recheck":
                        self.service.review_late_payment(job.tenant_id, application_id)
                    runner.complete(job.tenant_id, job.id, worker_id)
                    processed += 1
                    continue
                contract = self.repository.read(lambda state: state.contracts.get((job.tenant_id, contract_id)))
                if contract is None:
                    runner.complete(job.tenant_id, job.id, worker_id)
                    processed += 1
                    continue
                self.service.evaluate_entitlements(
                    _entitlement_service_identity(job.tenant_id), contract_id,
                    # job.id is deterministic across retries, unlike a fresh new_id(); otherwise the
                    # idempotency fingerprint would differ on retry and a safe replay would 409 instead.
                    {"cause_event_id": job.id, "policy_version": "worker-auto-recheck-v1"},
                    expected_version=contract.version, idempotency_key=f"worker-recheck:{job.id}",
                )
                runner.complete(job.tenant_id, job.id, worker_id)
                processed += 1
            except Exception:
                job_dead = runner.fail(job, worker_id)
                dead += int(job_dead)
                retried += int(not job_dead)
        return WorkerResult(processed, retried, dead)


class CompanyReturnWorker:
    """Hands each ``customer_data`` return to M01, which asks the customer and keeps the question open.

    The decision identifies the request, so M01 is always asked first whether it already recorded it.
    A lost answer or an expired lease therefore never asks the customer twice. A refusal is final
    and waits for a person; the return keeps holding new acceptances until M01 has recorded it.
    """

    def __init__(self, repository: InMemoryRepository, returns: CompanyReturnPort, *, clock: Callable[[], datetime] = utc_now) -> None:
        self.repository = repository
        self.returns = returns
        self._clock = clock

    def run_once(self, worker_id: str, limit: int = 20) -> WorkerResult:
        runner = TaskRunner(self.repository, clock=self._clock)
        processed = retried = dead = 0
        for job in runner.lease(worker_id, limit, kinds={COMPANY_RETURN}):
            command = {key: value for key, value in job.payload.items() if key != "application_id"}
            try:
                result = self.returns.find(job.tenant_id, command["decision_id"]) or self.returns.record(
                    job.tenant_id, job.payload["application_id"], command)
            except DomainError as exc:
                failed = runner.fail(job, worker_id, exc.code, final=not exc.retryable)
            except Exception:
                failed = runner.fail(job, worker_id, "company_return_unknown")
            else:
                runner.complete(job.tenant_id, job.id, worker_id, result)
                processed += 1
                continue
            dead += int(failed)
            retried += int(not failed)
        return WorkerResult(processed, retried, dead)


class DueStartWorker:
    """Re-evaluates contracts at period end and when a new period can start.

    ``evaluate_entitlements`` reads every gate again at that moment, so a
    condition that lapsed while waiting suspends the entitlement instead of
    activating it. A renewed period needs its own payment. Contracts whose
    approved condition does not ask for payment have no payment event, so their
    new periods are picked up here as well.
    """

    def __init__(self, repository: InMemoryRepository, service: ContractsEntitlementsService) -> None:
        self.repository = repository
        self.service = service

    def run_once(self, limit: int = 20) -> WorkerResult:
        now = self.service._clock()

        def due(state: StoreState) -> dict[tuple[str, str], tuple[Any, Any, str]]:
            rows = {}
            for (tenant_id, _), entitlement in state.entitlements.items():
                if entitlement.status in {"expired", "revoked"}:
                    continue
                period = state.contract_services[(tenant_id, entitlement.contract_service_id)]
                contract = state.contracts[(tenant_id, entitlement.contract_id)]
                if contract.status == "terminated" or contract.termination_due(now):
                    continue  # DueTerminationWorker owns the registered cutoff.
                key = tenant_id, contract.id
                if now >= period.ends_at:
                    # One evaluation covers all periods. Ending the old one must not
                    # depend on a renewal, its payment, or permission to start it.
                    rows[key] = (contract, entitlement, "end")
                    continue
                if key in rows or entitlement.status not in {"locked", "eligible"}:
                    continue
                paid = self.service.payment_ref(state, contract, period)
                waiting = entitlement.status == "locked" and paid is not None and paid.startswith("not-required:")
                if paid is not None and (period.starts_at <= now or waiting):
                    rows[key] = (contract, entitlement, "start")
            return rows

        processed = retried = 0
        for (tenant_id, contract_id), (contract, entitlement, action) in self.repository.read(due).items():
            if processed + retried >= limit:
                break
            if action == "start" and not self.service._capabilities_available(tenant_id, (entitlement.feature_code,), SERVICE_ACTIVATION):
                continue  # Evaluating now would only record another refusal; wait for the company approval.
            try:
                self.service.evaluate_entitlements(
                    _entitlement_service_identity(tenant_id), contract_id,
                    {"cause_event_id": entitlement.id, "policy_version": f"worker-due-{action}-v1"},
                    expected_version=contract.version,
                    idempotency_key=f"worker-due-{action}:{entitlement.id}:{entitlement.version}",
                )
                processed += 1
            except Exception:
                retried += 1  # Unchanged periods are picked up again on the next run.
        return WorkerResult(processed, retried, 0)


class DueTerminationWorker:
    """Ends a contract once its registered termination date arrives, whatever the refund state is."""

    def __init__(self, repository: InMemoryRepository, service: ContractsEntitlementsService) -> None:
        self.repository = repository
        self.service = service

    def run_once(self, limit: int = 20) -> WorkerResult:
        now = self.service._clock()
        due = self.repository.read(lambda state: [
            row for row in state.contracts.values() if row.status != "terminated" and row.termination_due(now)
        ])[:limit]
        processed = retried = 0
        for contract in due:
            try:
                self.service.complete_due_termination(
                    _entitlement_service_identity(contract.tenant_id), contract.id,
                    expected_version=contract.version, idempotency_key=f"worker-due-termination:{contract.id}",
                )
                processed += 1
            except Exception:
                retried += 1  # Still registered, so the next run picks it up again.
        return WorkerResult(processed, retried, 0)
