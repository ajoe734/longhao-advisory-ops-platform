"""UC-03-C-E01 overdue suitability reassessment notice records and delivery worker.

Notice copy and notification timing remain TBD until formally approved. This module never
changes a matching conclusion or suspends existing contracts; it only notifies the member
that new matching recommendations are paused and lists services still active in M02.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Protocol
from uuid import uuid4

from modules.kyc_suitability.domain import (
    AuditEvent,
    DependencyUnavailableError,
    OutboxEvent,
    new_id,
    utc_now,
    wire_time,
)

OVERDUE_SUSPENDED_SCOPE = "new_matching_recommendations"
OVERDUE_TEMPLATE_VERSION = "TBD_OVERDUE_SUITABILITY_NOTICE"
OVERDUE_POLICY_STATUS = "TBD"
MAX_DISPATCH_ATTEMPTS = 3
OVERDUE_NOTICE_EVENT = "portfolio_matching.overdue_notice_recorded"
_SYSTEM_ACTOR_ID = "00000000-0000-0000-0000-000000000001"
_DISPATCH_ERRORS = (DependencyUnavailableError, TimeoutError, ConnectionError)
_UNKNOWN_ERRORS = (TimeoutError, ConnectionError)


@dataclass(frozen=True)
class OverdueNotice:
    notice_id: str
    evaluation_version: int
    profile_valid_until: datetime
    suspended_scope: str
    continuing_services: tuple[str, ...]
    continuing_contract_ids: tuple[str, ...]
    continuing_services_known: bool
    template_version: str
    policy_status: str
    state: str
    idempotency_key: str
    attempts: int
    provider_receipt_ref: str | None
    last_error_code: str | None
    created_at: datetime
    sent_at: datetime | None
    updated_at: datetime

    def to_staff_api(self) -> dict[str, Any]:
        return {
            "notice_id": self.notice_id,
            "evaluation_version": self.evaluation_version,
            "profile_valid_until": wire_time(self.profile_valid_until),
            "suspended_scope": self.suspended_scope,
            "continuing_services": list(self.continuing_services),
            "continuing_contract_ids": list(self.continuing_contract_ids),
            "continuing_services_known": self.continuing_services_known,
            "template_version": self.template_version,
            "policy_status": self.policy_status,
            "state": self.state,
            "idempotency_key": self.idempotency_key,
            "attempts": self.attempts,
            "provider_receipt_ref": self.provider_receipt_ref,
            "last_error_code": self.last_error_code,
            "created_at": wire_time(self.created_at),
            "sent_at": wire_time(self.sent_at) if self.sent_at else None,
            "updated_at": wire_time(self.updated_at),
        }

    def to_member_api(self) -> dict[str, Any]:
        return {
            "notice_id": self.notice_id,
            "profile_valid_until": wire_time(self.profile_valid_until),
            "suspended_scope": self.suspended_scope,
            "continuing_services": list(self.continuing_services),
            "continuing_services_known": self.continuing_services_known,
            "template_version": self.template_version,
            "policy_status": self.policy_status,
            "state": self.state,
            "provider_receipt_ref": self.provider_receipt_ref,
            "created_at": wire_time(self.created_at),
            "sent_at": wire_time(self.sent_at) if self.sent_at else None,
            "updated_at": wire_time(self.updated_at),
        }


class OverdueNoticeProviderPort(Protocol):
    """Notification delivery adapter contract for overdue suitability notices.

    Providers MUST deduplicate deliveries by ``(tenant_id, notice.idempotency_key)``
    so a retry after a crash between provider acceptance and local persistence
    never sends a second message. Callers should also invoke ``lookup`` before
    resending (or accepting recovery/supersession) so an already-accepted receipt
    is adopted without re-dispatching.
    """

    is_fake: bool

    def send(self, tenant_id: str, customer_id: str, notice: OverdueNotice) -> str:
        """Deliver ``notice`` idempotently by ``(tenant_id, notice.idempotency_key)``.

        If the provider already accepted that key, MUST return the existing receipt
        reference without delivering a duplicate message.
        """
        ...

    def lookup(self, tenant_id: str, idempotency_key: str) -> str | None:
        """Return the receipt reference if ``(tenant_id, idempotency_key)`` was already accepted, else ``None``."""
        ...


class FakeOverdueNoticeProvider:
    """In-memory synthetic notification provider with deterministic fault injection."""

    is_fake = True

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.receipts: dict[tuple[str, str], str] = {}
        self.next_send_error: Exception | None = None
        self.next_lookup_error: Exception | None = None
        self.record_before_timeout: bool = False

    def send(self, tenant_id: str, customer_id: str, notice: OverdueNotice) -> str:
        error = self.next_send_error
        self.next_send_error = None
        key = (tenant_id, notice.idempotency_key)
        if error is not None:
            if isinstance(error, _UNKNOWN_ERRORS) and self.record_before_timeout:
                self.record_before_timeout = False
                self._record(tenant_id, customer_id, notice)
            raise error
        return self._record(tenant_id, customer_id, notice)

    def lookup(self, tenant_id: str, idempotency_key: str) -> str | None:
        error = self.next_lookup_error
        self.next_lookup_error = None
        if error is not None:
            raise error
        return self.receipts.get((tenant_id, idempotency_key))

    def _record(self, tenant_id: str, customer_id: str, notice: OverdueNotice) -> str:
        key = (tenant_id, notice.idempotency_key)
        if key in self.receipts:
            return self.receipts[key]
        receipt = f"synthetic-notice-{uuid4()}"
        self.receipts[key] = receipt
        self.sent.append({
            "tenant_id": tenant_id,
            "customer_id": customer_id,
            "notice_id": notice.notice_id,
            "idempotency_key": notice.idempotency_key,
            "receipt_ref": receipt,
            "suspended_scope": notice.suspended_scope,
            "continuing_services": list(notice.continuing_services),
            "continuing_services_known": notice.continuing_services_known,
            "template_version": notice.template_version,
            "policy_status": notice.policy_status,
        })
        return receipt


def emit_overdue_notice_event(
    state: Any,
    catalog: Any,
    tenant_id: str,
    customer_id: str,
    workspace: Any,
    notice: OverdueNotice,
    *,
    actor_id: str,
    correlation_id: str,
    now: datetime,
) -> None:
    action = f"overdue_notice_{notice.state}"
    workspace.activity.append((workspace.version, actor_id, action, now))
    sequence = len(workspace.activity)
    state.audit_events.append(AuditEvent(
        id=new_id(),
        tenant_id=tenant_id,
        actor_id=actor_id,
        purpose="matching_refresh",
        action="m03.record_overdue_notice",
        aggregate_type="portfolio_matching",
        aggregate_id=customer_id,
        aggregate_version=workspace.version,
        correlation_id=correlation_id,
        result="succeeded",
        reason_code=action,
        recorded_at=now,
    ))
    event = OutboxEvent(
        event_id=new_id(),
        event_type=OVERDUE_NOTICE_EVENT,
        tenant_id=tenant_id,
        aggregate_type="portfolio_matching",
        aggregate_id=customer_id,
        aggregate_version=workspace.version,
        sequence_no=sequence,
        correlation_id=correlation_id,
        causation_id=None,
        idempotency_key=f"portfolio_matching_overdue:{customer_id}:{notice.notice_id}:{sequence}",
        classification="customer_confidential",
        payload={
            "notice_id": notice.notice_id,
            "customer_id": customer_id,
            "evaluation_version": notice.evaluation_version,
            "profile_valid_until": wire_time(notice.profile_valid_until),
            "state": notice.state,
            "continuing_services_known": notice.continuing_services_known,
            "continuing_service_count": len(notice.continuing_services),
            "template_version": notice.template_version,
            "policy_status": notice.policy_status,
        },
        occurred_at=now,
        emitted_at=now,
    )
    catalog.validate(event.envelope())
    state.outbox[(tenant_id, event.event_id)] = event


class OverdueNoticeWorker:
    """Delivers queued overdue notices with lookup-before-resend recovery on unknown outcomes."""

    def __init__(
        self,
        repository: Any,
        matching: Any,
        provider: OverdueNoticeProviderPort,
        *,
        catalog: Any,
        clock=utc_now,
    ) -> None:
        self.repository = repository
        self.matching = matching
        self.provider = provider
        self.catalog = catalog
        self.clock = clock

    def run_once(self, tenant_id: str | None = None) -> int:
        from .rules import evaluate

        store = self.repository.for_tenant(tenant_id)
        pending = store.read(lambda state: [
            (subject, row)
            for subject, workspace in sorted(state.matching_workspaces.items())
            if tenant_id is None or subject[0] == tenant_id
            for row in workspace.overdue_notices
            if row.state in {"queued", "unknown"}
        ])
        processed = 0
        for subject, notice in pending:
            owner, customer_id = subject
            try:
                inputs = self.matching.sources.read(*subject)
            except _DISPATCH_ERRORS:
                continue
            now = self.clock()
            recovered = False
            if inputs.exists:
                live = evaluate(inputs, now)
                recovered = (
                    live.profile_valid_until is not None
                    and live.profile_valid_until > notice.profile_valid_until
                    and live.reason != "profile_expired_or_incomplete"
                )

            # Always look up before sending or superseding so a crash after
            # provider acceptance (when the local row is still queued) adopts
            # the existing receipt instead of re-sending or mis-reporting superseded.
            try:
                existing = self.provider.lookup(owner, notice.idempotency_key)
            except _DISPATCH_ERRORS:
                continue
            if existing is not None:
                if self._update(
                    subject, notice.notice_id, state="sent", attempts=max(notice.attempts, 1),
                    provider_receipt_ref=existing, sent_at=now, last_error_code=None, now=now,
                ):
                    processed += 1
                continue
            if recovered:
                if self._update(subject, notice.notice_id, state="superseded", last_error_code=None, now=now):
                    processed += 1
                continue
            if notice.state == "unknown" and notice.attempts >= MAX_DISPATCH_ATTEMPTS:
                if self._update(
                    subject, notice.notice_id, state="failed",
                    last_error_code="dispatch_attempts_exhausted", now=now,
                ):
                    processed += 1
                continue

            attempts = notice.attempts + 1
            try:
                receipt = self.provider.send(owner, customer_id, notice)
            except _UNKNOWN_ERRORS:
                if self._update(
                    subject, notice.notice_id, state="unknown", attempts=attempts,
                    last_error_code="provider_outcome_unknown", now=now,
                ):
                    processed += 1
                continue
            except DependencyUnavailableError as exc:
                code = exc.code or "provider_unavailable"
                target = "failed" if attempts >= MAX_DISPATCH_ATTEMPTS else "queued"
                if self._update(
                    subject, notice.notice_id, state=target, attempts=attempts,
                    last_error_code=code, now=now,
                ):
                    processed += 1
                continue
            if self._update(
                subject, notice.notice_id, state="sent", attempts=attempts,
                provider_receipt_ref=receipt, sent_at=now, last_error_code=None, now=now,
            ):
                processed += 1
        return processed

    def _update(self, subject: tuple[str, str], notice_id: str, *, now: datetime, **changes: Any) -> bool:
        store = self.repository.for_tenant(subject[0])

        def mutate(state: Any) -> bool:
            workspace = state.matching_workspaces.get(subject)
            if workspace is None:
                return False
            for idx, current in enumerate(workspace.overdue_notices):
                if current.notice_id != notice_id:
                    continue
                if current.state not in {"queued", "unknown"}:
                    return False
                updated = replace(current, updated_at=now, **changes)
                workspace.overdue_notices[idx] = updated
                emit_overdue_notice_event(
                    state, self.catalog, subject[0], subject[1], workspace, updated,
                    actor_id=_SYSTEM_ACTOR_ID, correlation_id=new_id(), now=now,
                )
                return True
            return False

        return store.atomic(mutate)
