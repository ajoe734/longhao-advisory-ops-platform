from __future__ import annotations

from longhao_platform.event_ordering import is_sequence_gap

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from modules.legendflow_delivery.domain import (
    AuditEvent,
    ConflictError,
    DependencyUnavailableError,
    EntitlementProjection,
    ValidationError,
    canonical_hash,
    new_id,
    require_uuid,
    utc_now,
)
from modules.legendflow_delivery.repository import Repository, Scope, StoredInboxReceipt, StoreState
from modules.legendflow_delivery.service import LegendflowDeliveryService


#: event_type -> (producer, aggregate_type, required payload fields)
_CONTRACTS: dict[str, tuple[str, str, set[str]]] = {
    "customer.identity_linked": ("M01", "customer", {"customer_id", "identity_id", "provider"}),
    "customer.consent_changed": ("M01", "customer", {"customer_id", "consent_id", "purpose", "granted"}),
    "contract.terminated": ("M02", "contract", {"contract_id", "customer_id", "terminated_at", "refund_evaluation_required"}),
    "entitlement.changed": ("M02", "entitlement", {"entitlement_id", "customer_id", "contract_id", "state", "decision_id", "valid_until"}),
    "report.signature_revoked": ("M07", "signature", {"signature_id", "report_version_id", "revocation_id", "effective_at"}),
    "publication.created": ("M08", "publication", {"publication_id", "report_version_id", "signature_id", "audience_snapshot_id", "bundle_manifest_sha256", "valid_until"}),
    "publication.withdrawn": ("M08", "publication", {"publication_id", "withdrawal_record_id", "effective_at", "notify_recipients"}),
    "publication.corrected": ("M08", "publication", {"publication_id", "replacement_publication_id", "replacement_report_version_id"}),
    "crm.suppression_changed": ("M10", "suppression", {"suppression_id", "customer_id", "scope", "active"}),
}

_ROOT = Path(__file__).resolve().parents[3]
_SCHEMA_DIR = _ROOT / "events" / "schemas"
_SCHEMA_VALIDATORS: dict[str, Draft202012Validator] = {}


def _validator_for(event_type: str) -> Draft202012Validator:
    """Authoritative per-event validator built from the canonical ``events/schemas``.

    Reuses the exact contract schemas (uuid/enum/date-time formats, classification
    consts, additionalProperties:false) instead of re-deriving a weaker, hand-rolled
    check that can drift from the published contract.
    """
    validator = _SCHEMA_VALIDATORS.get(event_type)
    if validator is None:
        schema_path = _SCHEMA_DIR / f"{event_type}.v1.schema.json"
        try:
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValidationError("event schema could not be loaded", code="event_schema_invalid") from exc
        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        _SCHEMA_VALIDATORS[event_type] = validator
    return validator


@dataclass(frozen=True)
class ConsumeResult:
    status: str
    result_code: str


class M09EventConsumer:
    """Inbox-deduplicated consumer for the nine events M09 subscribes to.

    Resolve publication inputs outside storage. Recheck deduplication under
    the write lock and commit fan-out, projections, inbox and audit together.
    """

    def __init__(self, repository: Repository, service: LegendflowDeliveryService, *, tenant_id: str | None = None) -> None:
        if service.repository is not repository:
            raise ValueError("M09 consumer and service must share a repository")
        if tenant_id is None and repository.is_fake is not True:
            raise RuntimeError("M09 requires a trusted subscription tenant")
        self.tenant_id = require_uuid(tenant_id, "tenant_id") if tenant_id is not None else None
        self.repository = repository
        self.service = service

    def consume(self, envelope: dict[str, Any]) -> ConsumeResult:
        self._validate_envelope(envelope)
        tenant_id = envelope["tenant_id"]
        if self.tenant_id is not None and tenant_id != self.tenant_id:
            raise ValidationError("event is outside the subscribed tenant", code="event_scope_mismatch")
        event_id = envelope["event_id"]
        event_type = envelope["event_type"]
        key = (tenant_id, "M09", envelope["producer"], event_id)
        scope = Scope(tenant_id, area="consumer")

        dispatch = None
        if event_type == "publication.created":
            decision, info = self.repository.read(lambda state: self._decide(state, envelope, key), scope=scope)
            if decision == "duplicate":
                return ConsumeResult("duplicate", info or "")
            if decision == "proceed":
                payload = envelope["payload"]
                try:
                    dispatch = self.service.prepare_dispatch(
                        tenant_id, payload["publication_id"], correlation_id=envelope["correlation_id"],
                        causation_id=event_id, report_version_id=payload["report_version_id"],
                        signature_id=payload["signature_id"],
                    )
                except DependencyUnavailableError:
                    return ConsumeResult("retry", "publication_dependency_unavailable")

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
            if event_type == "publication.created":
                if dispatch is None:  # concurrent gap resolution, fetch ports on redelivery
                    return ConsumeResult("retry", "publication_dependency_unavailable")
                summary = dispatch(state)
                result_code = f"dispatched:created={summary.created},suppressed={summary.suppressed},skipped={summary.skipped_existing}"
            else:
                result_code = self._apply(state, envelope)
            self._finalize(state, envelope, key, result_code)
            return ConsumeResult("applied", result_code)

        try:
            return self.repository.atomic(transaction, scope=scope)
        except DependencyUnavailableError as exc:
            # Roll back the full projection, jobs and inbox before retrying.
            if exc.code != "send_journal_unavailable":
                raise
            return ConsumeResult("retry", exc.code)

    def _decide(self, state: StoreState, envelope: dict[str, Any], key: tuple[str, str, str, str]) -> tuple[str, str | None]:
        existing = state.inbox.get(key)
        if existing:
            if (existing.payload_sha256 != envelope["payload_sha256"]
                    or existing.aggregate_type != envelope["aggregate_type"]
                    or existing.aggregate_id != envelope["aggregate_id"]
                    or existing.event_type != envelope["event_type"]
                    or existing.schema_version != envelope["schema_version"]
                    or existing.sequence_no != envelope["sequence_no"]
                    or existing.aggregate_version != envelope["aggregate_version"]):
                raise ConflictError("event_id was replayed with a different payload", code="inbox_payload_mismatch")
            if existing.status != "retry":
                return "duplicate", existing.result_code
        tenant_id = envelope["tenant_id"]
        last_sequence = max(
            (
                receipt.sequence_no for receipt in state.inbox.values()
                if receipt.tenant_id == tenant_id
                and receipt.producer == envelope["producer"]
                and receipt.aggregate_type == envelope["aggregate_type"]
                and receipt.aggregate_id == envelope["aggregate_id"]
                and receipt.status == "applied"
            ),
            default=0,
        )
        if is_sequence_gap("M09", envelope, last_sequence):
            return "sequence_gap", None
        if envelope["sequence_no"] <= last_sequence:
            return "stale", None
        return "proceed", None

    def _finalize(self, state: StoreState, envelope: dict[str, Any], key: tuple[str, str, str, str], result_code: str) -> None:
        applied_at = utc_now()
        state.inbox[key] = self._receipt(envelope, "applied", result_code, applied_at)
        state.audit_events.append(
            AuditEvent(
                id=new_id(), tenant_id=envelope["tenant_id"], actor_id="00000000-0000-0000-0000-000000000001",
                purpose="event_projection", action=f"m09.consume.{envelope['event_type']}", aggregate_type=envelope["aggregate_type"],
                aggregate_id=envelope["aggregate_id"], aggregate_version=envelope["aggregate_version"],
                correlation_id=envelope["correlation_id"], result=result_code, reason_code=None, recorded_at=applied_at,
            )
        )

    def _apply(self, state: StoreState, envelope: dict[str, Any]) -> str:
        event_type = envelope["event_type"]
        payload = envelope["payload"]
        tenant_id = envelope["tenant_id"]

        if event_type == "customer.identity_linked":
            state.identity_links.setdefault((tenant_id, payload["customer_id"]), set()).add(payload["provider"])
            return "identity_link_recorded"

        if event_type == "customer.consent_changed":
            state.consents[(tenant_id, payload["consent_id"])] = {
                "customer_id": payload["customer_id"], "purpose": payload["purpose"], "granted": payload["granted"],
            }
            if not payload["granted"]:
                changed = 0
                for (tenant, _), preference in state.preferences.items():
                    if tenant == tenant_id and preference.consent_id == payload["consent_id"] and preference.purpose == "marketing" and preference.enabled:
                        preference.enabled = False
                        preference.version += 1
                        preference.updated_at = utc_now()
                        changed += 1
                return f"consent_recorded:marketing_preferences_revoked={changed}"
            return "consent_recorded"

        if event_type == "contract.terminated":
            # Keyed per contract: a customer may hold several contracts, and
            # terminating one must never block dispatch tied to another that
            # is still active.
            state.terminated_customers[(tenant_id, payload["customer_id"], payload["contract_id"])] = utc_now()
            return "contract_termination_recorded"

        if event_type == "entitlement.changed":
            previous = state.entitlements.get((tenant_id, payload["entitlement_id"]))
            state.entitlements[(tenant_id, payload["entitlement_id"])] = EntitlementProjection(
                tenant_id=tenant_id, entitlement_id=payload["entitlement_id"], customer_id=payload["customer_id"],
                contract_id=payload["contract_id"], state=payload["state"], decision_id=payload["decision_id"],
                valid_until=self._time(payload["valid_until"]), updated_at=utc_now(),
            )
            if (previous and previous.state == "suspended" and payload["state"] == "active"
                    and previous.customer_id == payload["customer_id"] and previous.contract_id == payload["contract_id"]):
                self.service.resume_held(state, tenant_id, payload["entitlement_id"],
                                         envelope["correlation_id"], envelope["event_id"])
            return "entitlement_projection_updated"

        if event_type == "report.signature_revoked":
            state.revoked_signatures[(tenant_id, payload["report_version_id"])] = payload["revocation_id"]
            return "signature_revocation_recorded"

        if event_type == "publication.withdrawn":
            projection = state.publications.get((tenant_id, payload["publication_id"]))
            if projection is None or projection.state != "published":
                return "publication_withdrawal_ignored_not_published"
            projection.state = "withdrawn"
            projection.withdrawal_record_id = payload["withdrawal_record_id"]
            projection.updated_at = utc_now()
            # Defense in depth: process_job independently re-checks
            # publication.state == "withdrawn" before every send, so content
            # is never dispatched stale even without this; this also cancels
            # the still-queued/retrying jobs immediately (regardless of
            # notify_recipients, which only controls recipient notification)
            # instead of leaving them visible as pending/queued until the
            # worker next leases them.
            cancelled = self.service.cancel_queued_deliveries(state, tenant_id, payload["publication_id"], "publication_withdrawn")
            if payload["notify_recipients"] is True:
                self.service.queue_notices(state, projection, envelope["correlation_id"], envelope["event_id"])
                return f"publication_marked_withdrawn:cancelled={cancelled}:notify"
            return f"publication_marked_withdrawn:cancelled={cancelled}"

        if event_type == "publication.corrected":
            projection = state.publications.get((tenant_id, payload["publication_id"]))
            if projection is None or projection.state != "published":
                return "publication_correction_ignored_not_published"
            projection.state = "corrected"
            projection.correction_publication_id = payload["replacement_publication_id"]
            projection.updated_at = utc_now()
            # Recorded both directions so replacement deliveries are linked to
            # the original regardless of whether publication.created for the
            # replacement was dispatched before or after this event arrives.
            state.correction_links[(tenant_id, payload["replacement_publication_id"])] = payload["publication_id"]
            linked = self.service.link_correction_deliveries(state, tenant_id, payload["publication_id"], payload["replacement_publication_id"])
            self.service.cancel_queued_deliveries(state, tenant_id, payload["publication_id"], "publication_corrected")
            self.service.queue_notices(state, projection, envelope["correlation_id"], envelope["event_id"])
            return f"publication_marked_corrected:linked={linked}"

        if event_type == "crm.suppression_changed":
            state.suppressions[(tenant_id, payload["customer_id"], payload["scope"])] = payload["active"]
            return "suppression_projection_updated"

        raise ValidationError("event type is not consumed by M09", code="unsupported_event_type")

    def _validate_envelope(self, envelope: dict[str, Any]) -> None:
        required = {
            "event_id", "event_type", "schema_version", "tenant_id", "producer", "aggregate_type",
            "aggregate_id", "aggregate_version", "sequence_no", "occurred_at", "emitted_at", "correlation_id",
            "causation_id", "idempotency_key", "classification", "payload_sha256", "payload",
        }
        if not isinstance(envelope, dict) or set(envelope) != required:
            raise ValidationError("event envelope fields do not match schema", code="event_schema_invalid")
        contract = _CONTRACTS.get(envelope["event_type"])
        if not contract:
            raise ValidationError("event type is not consumed by M09", code="unsupported_event_type")
        producer, aggregate_type, payload_fields = contract
        # Authoritative structural/type/enum/uuid/classification check against
        # the same JSON Schema published in events/schemas for this event type.
        errors = sorted(_validator_for(envelope["event_type"]).iter_errors(envelope), key=lambda error: list(error.absolute_path))
        if errors:
            raise ValidationError("event envelope fields do not match schema", code="event_schema_invalid")
        if envelope["schema_version"] != "1.0.0" or envelope["producer"] != producer or envelope["aggregate_type"] != aggregate_type:
            raise ValidationError("event contract metadata is invalid", code="event_schema_invalid")
        if set(envelope["payload"]) != payload_fields:
            raise ValidationError("event payload fields do not match schema", code="event_schema_invalid")
        if (aggregate_type in {"publication", "entitlement"}
                and envelope["aggregate_id"] != envelope["payload"][aggregate_type + "_id"]):
            raise ValidationError("event aggregate does not match payload", code="event_scope_mismatch")
        if canonical_hash(envelope["payload"]) != envelope["payload_sha256"]:
            raise ConflictError("event payload hash is invalid", code="event_payload_hash_invalid")

    @staticmethod
    def _receipt(envelope: dict[str, Any], status: str, code: str, applied_at: datetime | None) -> StoredInboxReceipt:
        return StoredInboxReceipt(
            tenant_id=envelope["tenant_id"], consumer="M09", producer=envelope["producer"], event_id=envelope["event_id"],
            aggregate_type=envelope["aggregate_type"], aggregate_version=envelope["aggregate_version"],
            schema_version=envelope["schema_version"],
            event_type=envelope["event_type"], payload_sha256=envelope["payload_sha256"], aggregate_id=envelope["aggregate_id"],
            sequence_no=envelope["sequence_no"], status=status, result_code=code, applied_at=applied_at,
        )

    @staticmethod
    def _time(value: str) -> datetime:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValidationError("event time must include timezone", code="event_schema_invalid")
        return parsed.astimezone(timezone.utc)
