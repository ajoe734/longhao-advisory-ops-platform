from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from longhao_platform.contracts import EventCatalog, ROOT
from longhao_platform.event_ordering import is_sequence_gap
from longhao_platform.types import PlatformError

from modules.crm.domain import (
    AuditEvent,
    ConflictError,
    InboxReceipt,
    ValidationError,
    canonical_hash,
    new_id,
)
from modules.crm.repository import InMemoryRepository, StoreState
from modules.crm.service import CrmService


@dataclass(frozen=True)
class ConsumeResult:
    status: str
    result_code: str


class M10EventConsumer:
    """Inbox-deduplicated consumer for the events M10 subscribes to.

    ``finance.refund_confirmed`` is the only event that triggers a
    cross-aggregate business effect (reversing a previously *approved*
    conversion's attribution); it still commits inside the same transaction
    as the inbox receipt because the reversal only ever touches this
    module's own ``crm.conversion`` row -- unlike M09's publication dispatch,
    there is no external provider call to keep out of the DB transaction.
    Every other event's dedup check, projection update, inbox receipt and
    audit row commit together in a single repository transaction so a crash
    (or a concurrent redelivery) can never apply the projection without also
    recording the inbox receipt, or vice versa.
    """

    def __init__(self, repository: InMemoryRepository, service: CrmService) -> None:
        self._catalog = EventCatalog.load(ROOT / "events/registry.json")
        self.repository = repository
        self.service = service

    def consume(self, envelope: dict[str, Any]) -> ConsumeResult:
        self._validate_envelope(envelope)
        tenant_id = envelope["tenant_id"]
        event_id = envelope["event_id"]
        key = (tenant_id, "M10", envelope["producer"], event_id)

        def transaction(state: StoreState) -> ConsumeResult:
            decision, info = self._decide(state, envelope, key)
            if decision == "duplicate":
                return ConsumeResult("duplicate", info or "")
            if decision == "sequence_gap":
                state.inbox[key] = self._receipt(envelope, "retry", "sequence_gap", None)
                return ConsumeResult("retry", "sequence_gap")
            if decision == "stale":
                self._finalize(state, envelope, key, "stale_sequence_ignored")
                return ConsumeResult("applied", "stale_sequence_ignored")
            result_code = self._apply(state, envelope)
            self._finalize(state, envelope, key, result_code)
            return ConsumeResult("applied", result_code)

        return self.repository.atomic(transaction)

    def _decide(self, state: StoreState, envelope: dict[str, Any], key: tuple[str, str, str, str]) -> tuple[str, str | None]:
        existing = state.inbox.get(key)
        if existing:
            if existing.payload_sha256 != envelope["payload_sha256"]:
                raise ConflictError("event_id was replayed with a different payload", code="inbox_payload_mismatch")
            if (existing.event_type, existing.aggregate_id, existing.sequence_no) != (
                    envelope["event_type"], envelope["aggregate_id"], envelope["sequence_no"]):
                raise ConflictError("event stream changed", code="inbox_envelope_mismatch")
            if existing.status != "retry":
                return "duplicate", existing.result_code
        tenant_id = envelope["tenant_id"]
        if any(row.tenant_id == tenant_id and row.consumer == "M10" and row.event_id == envelope["event_id"]
               and row.producer != envelope["producer"] for row in state.inbox.values()):
            raise ConflictError("event producer changed", code="inbox_envelope_mismatch")
        last_sequence = max(
            (
                receipt.sequence_no for receipt in state.inbox.values()
                if receipt.tenant_id == tenant_id
                and receipt.consumer == "M10" and (definition := self._catalog.get(receipt.event_type))
                and definition.aggregate_type == envelope["aggregate_type"]
                and receipt.producer == envelope["producer"]
                and receipt.aggregate_id == envelope["aggregate_id"]
                and receipt.status == "applied"
            ),
            default=0,
        )
        if is_sequence_gap("M10", envelope, last_sequence):
            return "sequence_gap", None
        if envelope["sequence_no"] <= last_sequence:
            return "stale", None
        return "proceed", None

    def _finalize(self, state: StoreState, envelope: dict[str, Any], key: tuple[str, str, str, str], result_code: str) -> None:
        applied_at = self.service._clock()
        state.inbox[key] = self._receipt(envelope, "applied", result_code, applied_at)
        state.audit_events.append(
            AuditEvent(
                id=new_id(), tenant_id=envelope["tenant_id"], actor_id="00000000-0000-0000-0000-000000000001",
                purpose="event_projection", action=f"m10.consume.{envelope['event_type']}", aggregate_type=envelope["aggregate_type"],
                aggregate_id=envelope["aggregate_id"], aggregate_version=envelope["aggregate_version"],
                correlation_id=envelope["correlation_id"], result=result_code, reason_code=None, recorded_at=applied_at,
            )
        )

    def _apply(self, state: StoreState, envelope: dict[str, Any]) -> str:
        event_type = envelope["event_type"]
        payload = envelope["payload"]
        tenant_id = envelope["tenant_id"]
        now = self.service._clock()

        if event_type == "customer.created":
            self.service.record_customer_created(state, tenant_id, payload["customer_id"], payload["marketing_attribution_id"], now)
            return "marketing_attribution_recorded"

        if event_type == "customer.consent_changed":
            self.service.record_consent_changed(
                state, tenant_id, payload["customer_id"], payload["consent_id"], payload["purpose"], payload["granted"],
                correlation_id=envelope["correlation_id"],
            )
            return "consent_recorded"

        if event_type == "application.created":
            self.service.record_application_created(state, tenant_id, payload["application_id"], payload["customer_id"], payload["package_version_id"], payload["intent"])
            return "application_projection_created"

        if event_type == "application.customer_signed":
            self.service.record_application_customer_signed(state, tenant_id, payload["application_id"])
            return "application_marked_signed"

        if event_type == "application.company_decided":
            self.service.record_application_company_decided(state, tenant_id, payload["application_id"], payload["decision"], payload["contract_id"])
            return "application_decision_recorded"

        if event_type == "contract.effective":
            self.service.record_contract_effective(
                state, tenant_id, payload["contract_id"], payload["customer_id"], self._time(payload["effective_at"]), self._time(payload["service_ends_at"]),
            )
            return "contract_projection_updated"

        if event_type == "contract.renewal_instruction_recorded":
            contract = state.contracts.get((tenant_id, payload["contract_id"]))
            if contract is not None and contract.customer_id != payload["customer_id"]:
                raise ValidationError("renewal customer differs from contract", code="event_schema_invalid")
            # This signal can precede contract.effective. Only the normal worklist
            # sweep may act after rechecking the current M02 term and payment facts.
            return "renewal_recheck_requested"

        if event_type == "contract.terminated":
            self.service.record_contract_terminated(state, tenant_id, payload["contract_id"], payload["customer_id"], self._time(payload["terminated_at"]))
            return "contract_termination_recorded"

        if event_type == "contract.service_ended":
            self.service.record_contract_service_ended(state, tenant_id, payload["contract_service_id"], payload["contract_id"])
            return "contract_service_mapping_recorded"

        if event_type == "entitlement.changed":
            self.service.record_entitlement_changed(
                state, tenant_id, payload["entitlement_id"], payload["customer_id"], payload["contract_id"], payload["state"], self._time(payload["valid_until"]),
            )
            return "entitlement_projection_updated"

        if event_type == "ownership.assignment_changed":
            self.service.record_ownership_assignment_changed(state, tenant_id, payload["customer_id"], payload["salesperson_id"], payload["state"], now,
                assignment_id=payload["assignment_id"], effective_at=self._time(payload["effective_at"]))
            return "ownership_assignment_recorded"

        if event_type == "ownership.pool_entered":
            self.service.record_ownership_pool_entered(state, tenant_id, payload["customer_id"], payload["entry_reason"], now)
            return "pool_entry_recorded"

        if event_type == "ownership.employee_departed":
            # No customer_id on this event: downstream Pool re-entry for that
            # employee's book is M11's own responsibility; M10 only needs the
            # fact recorded for audit continuity, not a worklist effect here.
            return "employee_departure_noted"

        if event_type == "support.case_opened":
            if payload["customer_id"] is None:
                return "support_case_ignored_no_customer"
            self.service.record_support_case_opened(
                state, tenant_id, payload["case_id"], payload["customer_id"], payload["category"], payload["priority"],
                now, envelope["correlation_id"],
            )
            return "support_case_recorded"

        if event_type == "support.case_resolved":
            self.service.record_support_case_resolved(state, tenant_id, payload["case_id"], now, envelope["correlation_id"])
            return "support_case_resolution_recorded"

        if event_type == "finance.payment_confirmed":
            self.service.record_payment_confirmed(state, tenant_id, payload["application_id"], self._time(payload["confirmed_at"]))
            return "payment_confirmation_recorded"

        if event_type == "finance.payment_failed":
            self.service.record_payment_failed(state, tenant_id, payload["application_id"], payload["customer_id"], payload["customer_safe_reason_code"], now)
            return "payment_failure_worklist_updated"

        if event_type == "finance.refund_confirmed":
            return self.service.reverse_conversion_for_refund(state, tenant_id, payload["contract_id"], now, envelope["correlation_id"], refund_id=payload["refund_id"])

        if event_type == "kyc.refresh_required":
            self.service.record_kyc_refresh_required(state, tenant_id, payload["customer_id"], payload["refresh_case_id"], self._time(payload["due_at"]), now)
            return "incomplete_application_worklist_updated"

        if event_type == "crm.opportunity_changed":
            # M10 both produces and consumes this event (events/registry.json
            # lists M10 as its own consumer); the producing command already
            # wrote the opportunity row synchronously in the same
            # transaction that emitted it, so there is nothing left to
            # project here -- this consumption only exists for inbox/audit
            # continuity on deployments where the command path and this
            # worker are separate processes sharing one durable store.
            return "opportunity_change_acknowledged"

        if event_type == "crm.suppression_changed":
            return "suppression_change_acknowledged"

        if event_type == "crm.source_rule_changed":
            # Source-policy writes and their outbox entry commit atomically on
            # the command path.  The self-consumption acknowledgement keeps
            # an independently deployed consumer inbox sequence-continuous.
            return "source_rule_change_acknowledged"

        if event_type == "crm.source_generation_recorded":
            return "source_generation_acknowledged"

        raise ValidationError("event type is not consumed by M10", code="unsupported_event_type")

    def _validate_envelope(self, envelope: dict[str, Any]) -> None:
        if not isinstance(envelope, dict) or not isinstance(envelope.get("event_type"), str):
            raise ValidationError("invalid event envelope", code="event_schema_invalid")
        definition = self._catalog.get(envelope["event_type"])
        if not definition or "M10" not in definition.consumers:
            raise ValidationError("event type is not consumed by M10", code="unsupported_event_type")
        try:
            self._catalog.validate(envelope)
        except PlatformError as exc:
            raise ValidationError("invalid event envelope", code="event_schema_invalid") from exc
        if canonical_hash(envelope["payload"]) != envelope["payload_sha256"]:
            raise ConflictError("event payload hash is invalid", code="event_payload_hash_invalid")
        if envelope["event_type"] == "contract.renewal_instruction_recorded":
            payload = envelope["payload"]
            service_ids = payload["contract_service_ids"]
            if (payload["contract_id"] != envelope["aggregate_id"]
                    or len(set(value.lower() for value in service_ids)) != len(service_ids)
                    or self._time(payload["recorded_at"]) >= self._time(payload["service_ends_at"])):
                raise ValidationError("renewal instruction is inconsistent", code="event_schema_invalid")

    @staticmethod
    def _receipt(envelope: dict[str, Any], status: str, code: str, applied_at: datetime | None) -> InboxReceipt:
        return InboxReceipt(
            tenant_id=envelope["tenant_id"], consumer="M10", producer=envelope["producer"], event_id=envelope["event_id"],
            event_type=envelope["event_type"], payload_sha256=envelope["payload_sha256"], aggregate_id=envelope["aggregate_id"],
            sequence_no=envelope["sequence_no"], status=status, result_code=code, applied_at=applied_at,
        )

    @staticmethod
    def _time(value: str) -> datetime:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValidationError("event time must include timezone", code="event_schema_invalid")
        return parsed.astimezone(timezone.utc)
