"""Read projections and original-request lookup adapters for M07, M09 and M14."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any

from longhao_platform.synthetic_world import SyntheticWorld
from longhao_platform.types import PlatformError, Principal
from modules.finance_control.domain import ActorContext as FinanceActor, DomainError as FinanceError
from modules.legendflow_delivery.domain import (
    CHANNEL_PROVIDER_NAME, ActorContext as DeliveryActor, DomainError as DeliveryError,
)
from modules.report_signature.domain import ActorContext as SignatureActor, DomainError as SignatureError, wire_time

READ_ROLES = {
    "signature": frozenset({"analyst_signer", "analyst_reviewer", "compliance_reviewer"}),
    "delivery": frozenset({"delivery_operator"}),
    "refund": frozenset({"finance_operator", "finance_checker"}),
}
WRITE_ROLES = {
    "signature": ("analyst_signer", "compliance_reviewer"),
    "delivery": ("delivery_operator",),
    "refund": ("finance_operator", "finance_checker"),
}
HANDOFF_ROLES = {"signature": "compliance_reviewer", "delivery": "delivery_operator", "refund": "finance_checker"}
MODULES = {"signature": "M07", "delivery": "M09", "refund": "M14"}
STATE_TABLE = {"signature": "signature_requests", "delivery": "deliveries", "refund": "refunds"}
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
    prior_anomaly: bool = False
    owner_actor_id: str | None = None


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

    def _repository(self, kind: str):
        binding = self.world.modules.get(MODULES[kind])
        if binding is None:
            raise PlatformError(503, "RECOVERY_SOURCE_UNAVAILABLE", "原業務模組暫時無法查詢。", retryable=True)
        return binding.repository

    def read(self, principal: Principal, kind: str, now: datetime, original_id: str | None = None) -> list[Original]:
        tenant = str(principal.tenant_id)
        if principal.roles.isdisjoint(READ_ROLES[kind]) or tenant != self.world.tenant_id:
            return []

        def project(state: Any) -> list[Original]:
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
                if kind == "signature":
                    if row.signer_id != str(principal.actor_id) and principal.roles.isdisjoint(
                        {"analyst_reviewer", "compliance_reviewer"}
                    ):
                        continue
                    output.append(self._signature(state, row, now))
                elif kind == "delivery":
                    if original_id is not None or row.status not in {"queued", "suppressed"}:
                        output.append(self._delivery(state, row))
                elif row.provider_idempotency_key is not None:
                    output.append(self._refund(state, row))
            return output

        return self._repository(kind).read(project)

    @staticmethod
    def _signature(state: Any, row: Any, now: datetime) -> Original:
        audit = [
            event for event in state.audit_events if event.tenant_id == row.tenant_id
            and event.aggregate_type == "signature_request" and event.aggregate_id == row.id
        ]
        requested = next((event for event in audit if event.action == "m07.request_analyst_signature"), None)
        received = {event.correlation_id for event in audit if event.action == "m07.receive_analyst_signature"}
        if not row.last_receipt_id:
            # Older failed callbacks lack a stored receipt ID. Never attribute
            # a shared trace to one of its requests by event ID or by recency.
            received.difference_update(
                event.correlation_id for event in state.audit_events if event.tenant_id == row.tenant_id
                and event.action == "m07.receive_analyst_signature" and event.aggregate_id != row.id
            )
        callbacks = (
            item.response_value for item in state.idempotency.values()
            if item.tenant_id == row.tenant_id and item.operation == "receive_analyst_signature"
            and isinstance(item.response_value, dict) and item.response_value.get("status") != "duplicate"
            and (item.response_value.get("receipt_id") == row.last_receipt_id if row.last_receipt_id
                 else item.response_value.get("correlation_id") in received)
        )
        latest = max(callbacks, key=lambda item: item["received_at"], default=None)
        receipt = None
        if latest:
            receipt = {"kind": "callback", "ref": latest["receipt_id"], "state": latest["status"], "at": latest["received_at"]}
        elif row.last_receipt_id and row.status == "verified":
            receipt = _receipt("callback", row.last_receipt_id, "verified", row.updated_at)
        terminal = {"verified": "succeeded", "failed": "failed", "expired": "closed"}
        status = terminal.get(row.status)
        if status is None:
            status = "unknown" if row.manual_review_flagged_at or row.expires_at <= now else "waiting"
        return Original(
            "signature", row.id, row.version, row.report_version_id, safe_ref(row.provider),
            safe_ref(row.provider_transaction_id), _fingerprint(row.provider_transaction_id),
            requested.correlation_id if requested else None, row.status, status, row.requested_at, row.updated_at,
            receipt, bool(row.manual_review_flagged_at), row.signer_id,
        )

    @staticmethod
    def _delivery(state: Any, row: Any) -> Original:
        event = min((
            event for event in state.outbox.values() if event.tenant_id == row.tenant_id
            and event.aggregate_id == row.id and event.event_type == "delivery.status_changed"
        ), key=lambda item: item.aggregate_version, default=None)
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
        status = "succeeded" if row.status in {"accepted", "sent", "delivered"} else row.status
        return Original(
            "delivery", row.id, row.version, row.publication_id, CHANNEL_PROVIDER_NAME.get(row.channel, row.channel),
            safe_ref(row.provider_message_ref), _fingerprint(row.provider_idempotency_key), event.correlation_id if event else None,
            row.status, status if status in {"succeeded", "failed", "unknown"} else "closed",
            min((attempt.started_at for attempt in unknown), default=last.started_at if last else row.created_at),
            row.accepted_at or row.updated_at, receipt, bool(unknown),
        )

    @staticmethod
    def _refund(state: Any, row: Any) -> Original:
        audit = [
            item for item in state.audit_events if item.tenant_id == row.tenant_id and item.aggregate_id == row.id
        ]
        executions = [item for item in audit if item.action == "m14.execute_refund"]
        origin = next(iter(executions), None) or next((item for item in audit if item.action == "m14.request_refund"), None)
        callback_ids = {
            lookup.split(":", 1)[1] for (tenant, lookup), item in state.webhook_receipts.items()
            if tenant == row.tenant_id and lookup.startswith("refund:") and item.get("refund_id") == row.id
        }
        receipt = _latest_callback(state, row.tenant_id, "receive_refund_webhook", callback_ids)
        if receipt is None and executions:
            last = executions[-1]
            receipt = _receipt("attempt", last.id, last.outcome, last.occurred_at)
        payment = state.payments.get((row.tenant_id, row.original_payment_id))
        status = {
            "confirmed": "succeeded", "accounting_adjusted": "succeeded", "closed": "succeeded",
            "failed": "failed", "rejected": "closed",
        }.get(row.status, "unknown")
        return Original(
            "refund", row.id, row.version, row.original_payment_id, safe_ref(payment.provider) if payment else None,
            safe_ref(row.provider_refund_ref), _fingerprint(row.provider_idempotency_key), origin.correlation_id if origin else None,
            row.status, status, origin.occurred_at if executions else row.updated_at, row.confirmed_at or row.updated_at, receipt,
        )

    def lookup(self, principal: Principal, original: Original, key: str, correlation_id: str) -> Observation:
        tenant, actor = str(principal.tenant_id), str(principal.actor_id)
        module_id = MODULES[original.kind]
        service = self.world.service(module_id, "service")
        if service is None:
            raise PlatformError(503, "RECOVERY_SOURCE_UNAVAILABLE", "原業務模組暫時無法查詢。", retryable=True)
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

            row = self._repository(original.kind).read(
                lambda state: getattr(state, STATE_TABLE[original.kind]).get((tenant, original.id)),
            )
            if row is None or row.version != original.version:
                raise PlatformError(412, "RECOVERY_SOURCE_CHANGED", "原業務物件已有更新，請重新載入。")

            if original.kind == "signature":
                adapter = self.world.service("M07", "signature_provider")
                self._require_synthetic(adapter)
                service.get_report_version(SignatureActor(tenant, actor, principal.roles), row.report_version_id,
                                           correlation_id=correlation_id)
                found = adapter.lookup(row.provider_transaction_id)
                state = {
                    "signed": "succeeded", "completed": "succeeded", "verified": "succeeded",
                    "failed": "failed", "rejected": "failed", "pending": "waiting",
                }.get(found, "unknown")
                return Observation(state, safe_ref(row.provider_transaction_id))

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
