"""Read-only UC-21 provider and governance projections."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from hashlib import sha256
from typing import Any, Callable, Protocol, TypeVar
from uuid import UUID

from longhao_platform.synthetic_world import SyntheticWorld
from longhao_platform.types import PlatformError, Principal
from modules.finance_control.domain import ActorContext as FinanceActor, DomainError as FinanceError
from modules.legendflow_delivery.domain import (
    CHANNEL_PROVIDER_NAME, ActorContext as DeliveryActor, DomainError as DeliveryError,
)
from modules.people.policy import RecoveryAccess, SIGNING_ROLE
from modules.publication.domain import canonical_hash
from modules.publication.ports import EventLookupResult, LOOKUP_ACCEPTED, LOOKUP_UNAVAILABLE, receipt_matches
from modules.report_signature.domain import ActorContext as SignatureActor, DomainError as SignatureError, wire_time
from modules.report_signature.service import RecoverySession
from modules.report_signature.signing import SigningDesk

from . import privacy_ports as personal, security_incident_ports as incident, vendor_ports as vendor
from .cases import inventory

# Internal command capability, never a directory or login role.
ORIGINAL_SIGNER = "signature_recovery_owner"
# TBD OPS-02: duty to investigate only, never a grant to publish or send.
LOOKUP_ONLY = {"publication": "compliance_reviewer", "legendflow_sync": "delivery_operator"}
READ_ROLES = {
    **{kind: frozenset({role}) for kind, role in LOOKUP_ONLY.items()},
    "signature": frozenset({SIGNING_ROLE, "analyst_reviewer", "compliance_reviewer"}),
    "delivery": frozenset({"delivery_operator", "delivery_supervisor"}),
    "refund": frozenset({"finance_operator", "finance_checker"}),
    "payment": frozenset({"finance_operator", "finance_checker"}),
}
WRITE_ROLES = {
    **{kind: (role,) for kind, role in LOOKUP_ONLY.items()},
    "signature": (SIGNING_ROLE, "compliance_reviewer"),
    "delivery": ("delivery_operator",),
    "refund": ("finance_operator", "finance_checker"),
    "payment": ("finance_operator", "finance_checker"),
}
HANDOFF_ROLES = {**LOOKUP_ONLY, "signature": "compliance_reviewer", "delivery": "delivery_operator", "refund": "finance_checker",
                 "payment": "finance_checker"}
# Who may approve a recovery plan or close a case. Always a different person. Pending rights-matrix approval.
REVIEW_ROLES = {
    **{kind: (role,) for kind, role in LOOKUP_ONLY.items()},  # TBD OPS-02, independent peer
    "signature": (SIGNING_ROLE, "compliance_reviewer"),
    "delivery": ("delivery_supervisor", "delivery_operator"),
    "refund": ("finance_checker", "finance_operator"),
    "payment": ("finance_checker", "finance_operator"),
}
MODULES = {"publication": "M08", "legendflow_sync": "M01", "signature": "M07", "delivery": "M09", "refund": "M14", "payment": "M14"}
STATE_TABLE = {"delivery": "deliveries", "refund": "refunds", "payment": "payments"}
# The customer's payment was collected. A later refund or dispute is known too, and never undoes that fact.
COLLECTED = frozenset({"paid", "refund_pending", "refunded", "disputed"})
SAFE_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}")


@dataclass(frozen=True)
class Original:
    kind: str
    id: str
    version: int
    related_id: str
    provider: str | None
    reference: str | None
    key_fingerprint: str | None
    correlation_id: str | None
    domain_state: str
    state: str
    started_at: datetime
    updated_at: datetime
    last_receipt: dict[str, str] | None
    # Only grows, and does so whenever a decision made on an earlier read is stale.
    revision: int
    # Only grows when the business result itself changes. Progress such as delivered or read leaves it alone.
    result_revision: int
    prior_anomaly: bool = False
    owner_actor_id: str | None = None
    publication_source_digest: str | None = None


@dataclass(frozen=True)
class Observation:
    state: str
    provider_ref: str | None = None
    unavailable: bool = False


def safe_ref(value: str | None) -> str | None:
    return value if value is not None and SAFE_REF.fullmatch(value) else None


def _fingerprint(value: str | None) -> str | None:
    return sha256(value.encode()).hexdigest() if value is not None else None


def _receipt(kind: str, reference: str, state: str, when: datetime) -> dict[str, str]:
    return {"kind": kind, "ref": reference, "state": state, "at": wire_time(when)}


def _latest_callback(state: Any, tenant: str, operation: str, event_ids: set[str]) -> dict[str, str] | None:
    rows = [
        row.response_value for row in state.idempotency.values()
        if row.tenant_id == tenant and row.operation == operation and isinstance(row.response_value, dict)
        and row.response_value.get("event_id") in event_ids and row.response_value.get("status") != "duplicate"
    ]
    if not rows:
        return None
    row = max(rows, key=lambda item: item["received_at"])
    return {"kind": "callback", "ref": row["receipt_id"], "state": row["status"], "at": row["received_at"]}


class RecoverySources:
    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world

    def hold_signature(self, execute: Callable[[], Any]) -> Any:
        """Protect the synthetic signing and review checks before entering the inbox and store."""
        review = self.world.modules.get("M06")
        if review is None:
            return self._repository("signature").read(lambda _: execute())
        return self._repository("signature").read(lambda _: review.repository.read(lambda _: execute()))

    def _repository(self, kind: str):
        binding = self.world.modules.get(MODULES[kind])
        if binding is None:
            raise PlatformError(503, "RECOVERY_SOURCE_UNAVAILABLE", "原業務模組暫時無法查詢。", retryable=True)
        return binding.repository

    def _service(self, kind: str):
        service = self.world.service(MODULES[kind], "service")
        if service is None:
            raise PlatformError(503, "RECOVERY_SOURCE_UNAVAILABLE", "原業務模組暫時無法查詢。", retryable=True)
        return service

    @staticmethod
    def _integration_rows(state: Any, tenant: str, kind: str, original_id: str | None):
        """Read the worker's original result. A lookup alone never confirms completion."""
        if kind == "publication":
            for (owner, uid), event in state.outbox.items():
                if (owner != tenant or event.tenant_id != tenant or uid != event.event_id
                        or original_id is not None and original_id != uid
                        or event.aggregate_type != "publication"
                        or event.event_type not in {"publication.created", "publication.withdrawn", "publication.corrected"}):
                    continue
                published = event.status == "published"
                if not published and event.status not in {"retry", "dead_letter", "leased"}:
                    continue
                # A later rejection describes only that attempt. Keep it available
                # to an existing investigation without opening a new one.
                stopped = event.status in {"retry", "dead_letter"}
                error = event.last_error_code
                ambiguous = stopped and bool(error) and error != "publisher_not_accepted"
                # OutboxPublisher increments attempts only on failure.
                revision = event.attempt_count + 1 + int(published)
                status = event.status
                # M08 can retain a broker-specific lookup code. Keep machine
                # codes within the 80-character domain_state, never provider prose.
                if (stopped and isinstance(error, str) and len(event.event_type) + 1 + len(error) <= 80
                        and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", error)):
                    status = error
                yield Original(kind, uid, revision, event.aggregate_id, "publication",
                               uid if published else None, _fingerprint(uid), event.correlation_id,
                               f"{event.event_type}:{status}", "succeeded" if published else "unknown",
                               event.occurred_at, event.emitted_at, None, revision, revision,
                               prior_anomaly=ambiguous,
                               # A worker can change leases or stop retrying without
                               # changing the attempt count or displayed error code.
                               publication_source_digest=canonical_hash((
                                   event.envelope(), event.status, event.last_error_code,
                                   event.lease_owner, event.lease_until, event.next_attempt_at,
                               )))
            return

        for (owner, jid), job in state.jobs.items():
            if (owner != tenant or job.tenant_id != tenant or job.id != jid
                    or job.kind != "legendflow_correction_request"):
                continue
            uid = job.payload.get("correction_request_id")
            if original_id is not None and uid != original_id:
                continue
            request = state.correction_requests.get((tenant, uid))
            if not request or request.tenant_id != tenant or request.id != uid:
                continue
            sent = job.status == "completed" and request.status == "sent" and safe_ref(request.provider_reference)
            leased = job.status == "leased" and request.status == "retry"
            if not sent and not leased and (job.status not in {"retry", "manual_recovery"} or request.status != job.status
                             or request.provider_reference or job.last_error_code not in {
                                 "legendflow_correction_unknown", "legendflow_correction_timeout",
                                 "unconfirmed_correction_receipt"}):
                continue
            # M01 resolves a correction once, independently of its notification.
            # Preserve the sent revision recorded by existing closures.
            result_revision = request.version - int(request.resolution is not None) if sent else 0
            status = "sent" if sent else "leased" if leased else job.last_error_code
            yield Original(kind, uid, request.version, request.registration_id, "LegendFlow",
                           request.provider_reference if sent else None, _fingerprint(uid), None, status,
                           "succeeded" if sent else "unknown", request.created_at, request.updated_at,
                           None, request.version, result_revision, prior_anomaly=not sent and not leased)

    def read(
        self, principal: Principal, kind: str, now: datetime, original_id: str | None = None,
        *, access: RecoveryAccess | None = None,
    ) -> list[Original]:
        tenant = str(principal.tenant_id)
        # Analytics calls read with its existing principal. Only the recovery
        # workbench resolves additional, purpose-specific original duties.
        if access is None:
            access = RecoveryAccess.from_roles(principal.roles)
        if (not principal.enabled or principal.actor_type != "human"
                or access.roles.isdisjoint(READ_ROLES[kind]) or tenant != self.world.tenant_id):
            return []
        if kind == "signature":
            actor = SignatureActor(tenant, str(principal.actor_id), access.roles, purpose="signature_recovery")
            try:
                sessions = self._service(kind).authorize_signature_recovery(actor, original_id)
            except SignatureError as exc:
                raise PlatformError(exc.status, exc.code, "原業務模組未接受查詢。") from exc
            # M07 uses the signing grant only for the original signer. A live
            # grant on another report cannot preserve this original's scope.
            return [
                self._signature(row, now) for row in sessions
                if SIGNING_ROLE not in actor.roles or row.signer_id != actor.actor_id
                or access.covers_signature(row.report_version_id)
            ]

        def project(state: Any) -> list[Original]:
            if kind in LOOKUP_ONLY:
                return list(self._integration_rows(state, tenant, kind, original_id))
            rows = getattr(state, STATE_TABLE[kind])
            if original_id is not None:
                row = rows.get((tenant, original_id))
                candidates = [((tenant, original_id), row)] if row is not None else []
            else:
                candidates = rows.items()
            output = []
            for (owner_tenant, _), row in candidates:
                if owner_tenant != tenant:
                    continue
                if kind == "delivery":
                    if original_id is not None or row.status not in {"queued", "suppressed"}:
                        output.append(self._delivery(state, row))
                elif kind == "payment":
                    # A customer still inside an open checkout is not an exception.
                    if original_id is not None or row.status != "pending" or row.expires_at <= now:
                        output.append(self._payment(state, row, now))
                elif row.provider_idempotency_key is not None:
                    output.append(self._refund(state, row))
            return output

        return self._repository(kind).read(project)

    @staticmethod
    def _signature(row: RecoverySession, now: datetime) -> Original:
        terminal = {"verified": "succeeded", "failed": "failed", "expired": "closed"}
        status = terminal.get(row.status)
        if status is None:
            status = "unknown" if row.manual_review_flagged_at or row.expires_at <= now else "waiting"
        return Original(
            "signature", row.id, row.version, row.report_version_id, safe_ref(row.provider),
            safe_ref(row.provider_transaction_id), _fingerprint(row.provider_transaction_id),
            row.correlation_id, row.status, status, row.requested_at, row.updated_at,
            row.last_receipt, row.version, row.version, bool(row.manual_review_flagged_at), row.signer_id,
        )

    @staticmethod
    def _delivery_state(status: str) -> str:
        if status in {"accepted", "sent", "delivered"}:
            return "succeeded"
        return status if status in {"failed", "unknown"} else "closed"

    @classmethod
    def _delivery(cls, state: Any, row: Any) -> Original:
        events = sorted((
            event for event in state.outbox.values() if event.tenant_id == row.tenant_id
            and event.aggregate_id == row.id and event.event_type == "delivery.status_changed"
        ), key=lambda item: item.aggregate_version)
        event = events[0] if events else None
        states = [cls._delivery_state(item.payload["state"]) for item in events]
        attempts = [
            attempt for (tenant, _), attempt in state.attempts.items()
            if tenant == row.tenant_id and attempt.message_id == row.id
        ]
        unknown = [attempt for attempt in attempts if attempt.outcome == "unknown"]
        last = max(attempts, key=lambda item: item.attempt_no, default=None)
        callback = max((
            receipt for (tenant, _), receipt in state.receipts.items()
            if tenant == row.tenant_id and receipt.message_id == row.id
        ), key=lambda item: item.received_at, default=None)
        if callback:
            receipt = _receipt("callback", callback.id, callback.receipt_type, callback.received_at)
        else:
            receipt = _receipt("attempt", last.id, last.outcome, last.updated_at) if last else None
        return Original(
            "delivery", row.id, row.version, row.publication_id, CHANNEL_PROVIDER_NAME.get(row.channel, row.channel),
            safe_ref(row.provider_message_ref), _fingerprint(row.provider_idempotency_key), event.correlation_id if event else None,
            row.status, cls._delivery_state(row.status),
            min((attempt.started_at for attempt in unknown), default=last.started_at if last else row.created_at),
            row.accepted_at or row.updated_at, receipt, row.version,
            sum(before != after for before, after in zip(states, states[1:])), bool(unknown),
        )

    @staticmethod
    def _refund(state: Any, row: Any) -> Original:
        audit = [
            item for item in state.audit_events if item.tenant_id == row.tenant_id and item.aggregate_id == row.id
        ]
        executions = [item for item in audit if item.action == "m14.execute_refund"]
        origin = next(iter(executions), None) or next((item for item in audit if item.action == "m14.request_refund"), None)
        callbacks = {
            lookup.split(":", 1)[1]: item["status"] for (tenant, lookup), item in state.webhook_receipts.items()
            if tenant == row.tenant_id and lookup.startswith("refund:") and item.get("refund_id") == row.id
        }
        receipt = _latest_callback(state, row.tenant_id, "receive_refund_webhook", set(callbacks))
        if receipt is None and executions:
            last = executions[-1]
            receipt = _receipt("attempt", last.id, last.outcome, last.occurred_at)
        payment = state.payments.get((row.tenant_id, row.original_payment_id))
        status = {
            "confirmed": "succeeded", "accounting_adjusted": "succeeded", "closed": "succeeded",
            "failed": "failed", "rejected": "closed",
        }.get(row.status, "unknown")
        # An unresolved attempt also changes the row's version, but it is no result.
        # It counts only when it reopens one.
        results = list(callbacks.values()).count("accepted") + sum(
            item.tenant_id == row.tenant_id and item.operation == "execute_refund" and not item.error
            and item.response_value["id"] == row.id and item.response_value["state"] != "reconciliation_required"
            for item in state.idempotency.values()
        )
        revision = 2 * results + (status == "unknown")
        return Original(
            "refund", row.id, row.version, row.original_payment_id, safe_ref(payment.provider) if payment else None,
            safe_ref(row.provider_refund_ref), _fingerprint(row.provider_idempotency_key), origin.correlation_id if origin else None,
            row.status, status, origin.occurred_at if executions else row.updated_at, row.confirmed_at or row.updated_at, receipt,
            revision, revision,
        )

    @staticmethod
    def _payment(state: Any, row: Any, now: datetime) -> Original:
        origin = next((item for item in state.audit_events if item.tenant_id == row.tenant_id
                       and item.aggregate_id == row.id), None)
        events = {
            lookup.split(":", 1)[1] for (tenant, lookup), item in state.webhook_receipts.items()
            if tenant == row.tenant_id and lookup.startswith("payment:") and item.get("payment_id") == row.id
        }
        status = "succeeded" if row.status in COLLECTED else "failed" if row.status == "failed" else None
        if status is None:
            # An expired checkout does not show whether the customer paid. Never infer a failure.
            status = "waiting" if row.status in ("pending", "authorized") and row.expires_at > now else "unknown"
        return Original(
            "payment", row.id, row.version, row.invoice_id or row.application_id or row.id, safe_ref(row.provider),
            safe_ref(row.provider_transaction_id), _fingerprint(row.provider_transaction_id),
            origin.correlation_id if origin else None, row.status, status, row.created_at, row.updated_at,
            _latest_callback(state, row.tenant_id, "receive_payment_webhook", events), row.version,
            int(status in ("succeeded", "failed")),
        )

    def effects(self, principal: Principal, original: Original) -> int:
        """How many times the original took effect, counted in the owning module's own records."""
        tenant = str(principal.tenant_id)
        if original.kind in LOOKUP_ONLY:
            def confirmed(state: Any) -> int:
                rows = list(self._integration_rows(state, tenant, original.kind, original.id))
                if original not in rows:
                    raise PlatformError(412, "RECOVERY_SOURCE_CHANGED", "原業務物件已有更新，請重新載入。")
                return sum(row.state == "succeeded" for row in rows)
            return self._repository(original.kind).read(confirmed)
        if original.kind == "delivery":
            def delivered(state: Any) -> int:
                accepted = [row.provider_message_id for row in state.attempts.values()
                            if row.tenant_id == tenant and row.message_id == original.id and row.outcome == "accepted"]
                confirmed = any(row.tenant_id == tenant and row.message_id == original.id and row.applied
                                and row.receipt_type != "failed" for row in state.receipts.values())
                # A verified callback proves it too, and looking the same message up again is not another delivery.
                return max(len({ref for ref in accepted if ref}), int(bool(accepted) or confirmed))
            return self._repository("delivery").read(delivered)
        if original.kind == "signature":
            return self._repository("signature").read(lambda state: sum(
                row.tenant_id == tenant and row.request_id == original.id for row in state.signatures.values()))
        if original.kind == "payment":
            def collected(state: Any) -> int:
                row = state.payments[tenant, original.id]
                # A duplicate stops counting once it is refunded in full. This payment's own collection never does.
                standing = sum(item.tenant_id == tenant and item.status in COLLECTED - {"refunded"} and (
                    item.id == row.id or row.invoice_id is not None and item.invoice_id == row.invoice_id)
                    for item in state.payments.values())
                return max(standing, int(row.status in COLLECTED))
            return self._repository("payment").read(collected)
        return self._repository("refund").read(lambda state: sum(
            row.tenant_id == tenant and row.source_type == "refund" and row.source_id == original.id
            and row.reverses_id is None for row in state.journals.values()))

    def _publication_lookup(self, tenant: str, original: Original, adapter: Any) -> Observation:
        """Match M08's broker evidence without changing the outbox or invoking publish."""
        def checked_envelope(state: Any) -> dict[str, Any]:
            current = next(self._integration_rows(state, tenant, "publication", original.id), None)
            if current != original:
                raise PlatformError(412, "RECOVERY_SOURCE_CHANGED", "原業務物件已有更新，請重新載入。")
            return state.outbox[tenant, original.id].envelope()

        repository = self._repository("publication")
        expected = repository.read(checked_envelope)
        try:
            reply = adapter.lookup(original.id)
            if isinstance(reply, EventLookupResult):
                status, supplied = reply.status, reply.envelope
            elif isinstance(reply, str):
                status, supplied = reply, None
            else:
                return Observation("unknown")
            if status != LOOKUP_ACCEPTED:
                return Observation("unknown", unavailable=status == LOOKUP_UNAVAILABLE)
            # A bare status is useful only with an independently stored envelope.
            if not receipt_matches(expected, supplied, getattr(adapter, "envelopes", None)):
                return Observation("unknown")
            return Observation("succeeded", original.id)
        except Exception:
            return Observation("unknown", unavailable=True)
        finally:
            # Include any secondary receipt read, even if the provider failed.
            repository.read(checked_envelope)

    def lookup(
        self, principal: Principal, original: Original, key: str, correlation_id: str, recheck: Callable[[], Any],
    ) -> Observation:
        tenant, actor = str(principal.tenant_id), str(principal.actor_id)
        if original.kind in LOOKUP_ONLY:
            publication = original.kind == "publication"
            adapter = self.world.service(MODULES[original.kind], "publication_lookup" if publication else "correction_adapter")
            if adapter is None:
                return Observation("unknown", unavailable=True)
            self._require_synthetic(adapter)
            if publication:
                return self._publication_lookup(tenant, original, adapter)
            try:
                ref = adapter.lookup_correction(original.id)
                if isinstance(ref, str) and safe_ref(ref):
                    return Observation("succeeded", ref)
            except Exception:
                # A failed lookup never proves the original failed.
                return Observation("unknown", unavailable=True)
            return Observation("unknown")
        if original.kind == "payment":
            # M14 has no payment status port yet. The result stays unknown until a verified callback arrives.
            return Observation("unknown", unavailable=True)
        service = self._service(original.kind)
        try:
            if original.kind == "delivery":
                adapter = self.world.service("M09", "channel_send")
                self._require_synthetic(adapter)
                response = service.reconcile_delivery(
                    DeliveryActor(tenant, actor, principal.roles), original.id, {"reason_code": "ux4_query_original"},
                    expected_version=original.version, idempotency_key=key, correlation_id=correlation_id,
                ).data
                attempt = self._repository("delivery").read(lambda state: next((
                    row for row in state.attempts.values() if row.tenant_id == tenant and row.message_id == original.id
                    and row.attempt_no == response["attempt_count"]
                ), None))
                if attempt is None:
                    return Observation("unknown", unavailable=True)
                return Observation(
                    {"accepted": "succeeded", "rejected": "failed"}.get(attempt.outcome, "unknown"),
                    safe_ref(attempt.provider_message_id),
                )

            if original.kind == "signature":
                roles = principal.roles
                if ORIGINAL_SIGNER in roles and original.owner_actor_id == actor:
                    # Only this M07 recovery operation accepts the original
                    # signer appointment without a fresh signing review.
                    roles = frozenset({SIGNING_ROLE})
                context = SignatureActor(tenant, actor, roles, purpose="signature_recovery")
                sessions = service.authorize_signature_recovery(
                    context, original.id,
                    report_version_id=original.related_id, for_action=True, correlation_id=correlation_id,
                )
                if not sessions:
                    raise PlatformError(404, "RECOVERY_ORIGINAL_NOT_FOUND", "找不到可查詢的原業務物件。")
                row, = sessions
                if (row.id != original.id or row.report_version_id != original.related_id
                        or row.version != original.version or row.signer_id != original.owner_actor_id
                        or _fingerprint(row.provider_transaction_id) != original.key_fingerprint):
                    raise PlatformError(412, "RECOVERY_SOURCE_CHANGED", "原業務物件已有更新，請重新載入。")
                adapter = self.world.service("M07", "signature_provider")
                self._require_synthetic(adapter)
                if adapter is not service.signature_provider or not row.provider_transaction_id:
                    return Observation("unknown", unavailable=True)
                # The desk persists the observation with the original request.
                # A raw provider answer can contradict evidence from S07.2.
                answer = SigningDesk(service).query_original(
                    context, row.report_version_id, row.id, idempotency_key=key, correlation_id=correlation_id,
                    recheck=recheck,
                ).data
                if answer["provider_state"] == "unavailable":
                    return Observation("unknown", unavailable=True)
                state = {
                    "established": "succeeded", "waiting": "waiting",
                    "failed": "failed", "cancelled": "failed", "not_found": "failed",
                }.get(answer["result"], "unknown")
                return Observation(state, safe_ref(row.provider_transaction_id))

            row = self._repository("refund").read(lambda state: state.refunds.get((tenant, original.id)))
            if row is None or row.version != original.version:
                raise PlatformError(412, "RECOVERY_SOURCE_CHANGED", "原業務物件已有更新，請重新載入。")
            adapter = self.world.service("M14", "refund_provider")
            self._require_synthetic(adapter)
            service.get_refund(FinanceActor(tenant, actor, principal.roles), row.id, correlation_id=correlation_id)
            found = adapter.query(row.provider_idempotency_key)
            if found is None:
                return Observation("unknown")
            return Observation(
                {"confirmed": "succeeded", "failed": "failed"}.get(found.status, "unknown"),
                safe_ref(found.provider_refund_ref),
            )
        except TimeoutError:
            return Observation("unknown", unavailable=True)
        except (SignatureError, DeliveryError, FinanceError) as exc:
            if exc.status == 503:
                return Observation("unknown", unavailable=True)
            raise PlatformError(exc.status, exc.code, "原業務模組未接受查詢。") from exc

    @staticmethod
    def _require_synthetic(adapter: Any) -> None:
        if not getattr(adapter, "is_fake", False):
            raise PlatformError(503, "RECOVERY_ADAPTER_UNAVAILABLE", "合成查詢 adapter 未載入。", retryable=True)


@dataclass(frozen=True, slots=True)
class CaseGrant:
    """Current duty and last committed aggregate version from the authoritative journal.

    Zero explicitly attests a new case. Missing history must never default to zero.
    """
    principal: Principal
    aggregate: str
    case_id: UUID
    action: str
    committed_version: int


class CaseAuthority(Protocol):
    def resolve(self, tenant_id: UUID, actor_id: UUID, aggregate: str, case_id: UUID,
                action: str) -> CaseGrant | None:
        """Resolve current identity, employment and purpose against this exact original."""
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class TrustedGovernanceSources:
    """Server adapters only. No defaults, inferred rights or synthetic world."""
    authority: CaseAuthority
    incident_evidence: incident.IncidentEvidence
    incident_receipts: incident.IncidentReceipts
    privacy_originals: personal.PrivacyOriginals
    privacy_receipts: personal.PrivacyReceipts
    vendor_scopes: vendor.VendorScopes
    vendor_assessments: vendor.VendorAssessments
    vendor_receipts: vendor.VendorReceipts


_Projection = TypeVar("_Projection")


def _read(expected: type[_Projection], reader: Callable[..., _Projection | None],
          *args: object) -> _Projection | None:
    try:
        value = reader(*args)
    except Exception:
        # Even PlatformError from a backend may contain privileged details.
        raise PlatformError(503, "GOVERNANCE_SOURCE_UNAVAILABLE") from None
    if value is not None and type(value) is not expected:
        raise PlatformError(503, "GOVERNANCE_SOURCE_INVALID")
    return value


@dataclass(frozen=True, slots=True)
class GovernanceProjections:
    """Check concrete records at the boundary. Domain handlers verify material and identity."""
    sources: TrustedGovernanceSources
    test_fixture: bool

    def impact(self, tenant_id: UUID, uid: UUID) -> incident.Impact | None:
        value = _read(incident.Impact, self.sources.incident_evidence.impact, tenant_id, uid)
        if value is not None and value.synthetic is True and not self.test_fixture:
            raise PlatformError(403, "INCIDENT_ACCESS_DENIED")
        return value

    def _cases(self, source: object, method: str, tenant_id: UUID) -> tuple[UUID, ...]:
        rows = _read(tuple, partial(inventory, source, method), tenant_id)
        if rows is None or not all(type(uid) is UUID for uid in rows):
            raise PlatformError(503, "GOVERNANCE_SOURCE_INVALID")
        return rows

    def incidents(self, tenant_id: UUID) -> tuple[UUID, ...]:
        return self._cases(self.sources.incident_evidence, "incidents", tenant_id)

    def requests(self, tenant_id: UUID) -> tuple[UUID, ...]:
        return self._cases(self.sources.privacy_originals, "requests", tenant_id)

    def engagements(self, tenant_id: UUID) -> tuple[UUID, ...]:
        return self._cases(self.sources.vendor_scopes, "engagements", tenant_id)

    def evidence(self, tenant_id: UUID, uid: UUID, action: str, version: int) -> incident.Evidence | None:
        return _read(incident.Evidence, self.sources.incident_evidence.evidence, tenant_id, uid, action, version)

    def read(self, tenant_id: UUID, uid: UUID) -> personal.Original | None:
        value = _read(personal.Original, self.sources.privacy_originals.read, tenant_id, uid)
        if value is not None and not self.test_fixture and any(
                isinstance(item, personal.SyntheticExpiredContract) for item in value.scope):
            raise PlatformError(403, "PRIVACY_ACCESS_DENIED")
        return value

    def scope(self, tenant_id: UUID, uid: UUID) -> vendor.VendorScope | None:
        value = _read(vendor.VendorScope, self.sources.vendor_scopes.scope, tenant_id, uid)
        if value is not None and value.synthetic is True and not self.test_fixture:
            raise PlatformError(403, "VENDOR_ACCESS_DENIED")
        return value

    def assessment(self, tenant_id: UUID, uid: UUID, digest: str) -> vendor.Terms | None:
        return _read(vendor.Terms, self.sources.vendor_assessments.assessment, tenant_id, uid, digest)


@dataclass(frozen=True, slots=True)
class OriginalReceipts:
    expected: type[incident.Receipt] | type[personal.Receipt] | type[vendor.ExitReceipt]
    reader: Callable[[UUID, UUID, UUID], incident.Receipt | personal.Receipt | vendor.ExitReceipt | None]

    def lookup(self, tenant_id: UUID, uid: UUID, operation_id: UUID):
        return _read(self.expected, self.reader, tenant_id, uid, operation_id)
