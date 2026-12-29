"""UC-14-D step 6 -> UC-20-B/C service-case major-deficiency referral intake, triage and readback.

It keeps three triage states (``pending_triage``, ``linked_finding``, ``rejected``) and
reads remediation, extension, independent review and closure status live from the
existing UC-20-C finding via ``AuditService.read_plan``.

Policy values (what constitutes a material deficiency, remediation deadlines,
and governance reporting schedules) are NOT approved and stay marked ``TBD``.
No unregistered outbox events are emitted from runtime handlers.
"""
from __future__ import annotations

import copy
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID, uuid4, uuid5

from jsonschema import Draft202012Validator

from longhao_platform.bus import HandlerSpec
from longhao_platform.store import IDEMPOTENCY_PATTERN, command_fingerprint
from longhao_platform.types import (
    Command,
    CommandResult,
    HandlerResult,
    PendingEvent,
    PlatformError,
    Principal,
    utc_now,
)
from modules.service_cases.domain import (
    ActorContext,
    DependencyUnavailableError,
    DomainError,
    ForbiddenError,
    NotFoundError,
)

from . import finding_extension
from .evidence import AUDITOR, wire_time
from .population import digest

REFERRAL = "audit_service_referral"
RECEIVE = "receive_audit_service_referral"
ACCEPT = "accept_audit_service_referral"
REJECT = "reject_audit_service_referral"

PENDING_TRIAGE = "pending_triage"
LINKED_FINDING = "linked_finding"
REJECTED = "rejected"
REFERRAL_STATES = frozenset({PENDING_TRIAGE, LINKED_FINDING, REJECTED})

ELIGIBLE_ACTIONS = frozenset({"escalated", "reopened"})
SOURCE_EVENT_ID_ORIGINS = frozenset({"m13_event_id"})

# Fixed audit changed_fields tokens — never put free text, reasons or restricted content here.
AUDIT_RECEIVED = "service_referral_received"
AUDIT_LINKED = "service_referral_linked"
AUDIT_REJECTED = "service_referral_rejected"

# Strict allowlists for outward projections of restricted matters.
# Internal decision/history records remain preserved in aggregate state.
_RESTRICTED_DECISION_ALLOWLIST = ("outcome", "decided_by", "decided_at", "policy_status")
_RESTRICTED_DECISION_PLAN_ALLOWLIST = ("plan_id", "finding_id")
_RESTRICTED_HISTORY_ALLOWLIST = ("event", "at", "actor_id", "state", "policy_status")
_RESTRICTED_HISTORY_PLAN_ALLOWLIST = ("plan_id", "finding_id")

POLICY_STATUS = "TBD"
POLICY_METADATA: dict[str, str] = {
    "policy_status": POLICY_STATUS,
    "materiality_criteria": POLICY_STATUS,
    "remediation_deadline_policy": POLICY_STATUS,
    "governance_reporting_schedule": POLICY_STATUS,
}

_REFERRAL_NAMESPACE = UUID("8b7d4c62-5d2c-5c4c-9f2a-4c1b7e8d9a31")
CHANGED = "audit.service_referral_changed"

_UUID_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 64}
_TEXT_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 2000}

_ACCEPT_SCHEMA = Draft202012Validator({
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "plan_id": _UUID_SCHEMA,
        "finding_id": _UUID_SCHEMA,
        "materiality_rationale": _TEXT_SCHEMA,
    },
    "required": ["plan_id", "finding_id", "materiality_rationale"],
})

_REJECT_SCHEMA = Draft202012Validator({
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "rejection_reason": _TEXT_SCHEMA,
    },
    "required": ["rejection_reason"],
})

_RECEIVE_SCHEMA = Draft202012Validator({
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "case_id": _UUID_SCHEMA,
        "source_event_id": _UUID_SCHEMA,
        "source": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "case_id": _UUID_SCHEMA,
                "case_version": {"anyOf": [{"type": "integer", "minimum": 1}, {"type": "null"}]},
                "observed_case_version": {"type": "integer", "minimum": 1},
                "source_event_id": _UUID_SCHEMA,
                "source_event_id_origin": {"type": "string", "enum": sorted(SOURCE_EVENT_ID_ORIGINS)},
                "action": {"type": "string", "enum": sorted(ELIGIBLE_ACTIONS)},
                "reason_code": {"anyOf": [{"type": "string", "minLength": 1, "maxLength": 200}, {"type": "null"}]},
                "occurred_at": {"type": "string", "minLength": 1, "maxLength": 64},
                "evidence_asset_ids": {"type": "array", "items": _UUID_SCHEMA},
                "restricted": {"type": "boolean"},
                "target_queue": {"anyOf": [{"type": "string", "maxLength": 200}, {"type": "null"}]},
            },
            "required": [
                "case_id",
                "case_version",
                "source_event_id",
                "action",
                "reason_code",
                "occurred_at",
                "evidence_asset_ids",
                "restricted",
            ],
        },
        "source_fingerprint": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
    },
    "required": ["case_id", "source_event_id"],
})


def referral_id_for(tenant_id: UUID, source_event_id: UUID) -> UUID:
    """Deterministic aggregate ID enforcing uniqueness per (tenant_id, source_event_id)."""
    return uuid5(_REFERRAL_NAMESPACE, f"{tenant_id}:{source_event_id}")


@dataclass(frozen=True, slots=True)
class ServiceReferralSourceEvent:
    """Minimal read-only projection supplied by the source port.

    ``case_version`` is the immutable event-level case version when supplied by the
    source; it is ``None`` when the source query only exposes the current case version.
    ``observed_case_version`` captures the case version observed at query time and is
    excluded from the immutable event fingerprint.
    ``restricted`` must be an explicit ``bool``; omitting it leaves ``None`` and is
    rejected as ``502 AUDIT_SERVICE_SOURCE_INVALID`` at source validation boundaries.
    """

    case_id: str
    case_version: int | None
    source_event_id: str
    action: str
    reason_code: str | None
    occurred_at: str
    evidence_asset_ids: tuple[str, ...] = ()
    restricted: bool | None = None
    target_queue: str | None = None
    source_event_id_origin: str = "m13_event_id"
    observed_case_version: int | None = None


class ServiceReferralSourcePort(Protocol):
    """Read-only port returning service-case escalation/reopen facts."""

    def list_case_events(
        self,
        actor: Principal,
        case_id: UUID,
        *,
        correlation_id: UUID,
    ) -> tuple[ServiceReferralSourceEvent, ...]: ...

    def get_source_event(
        self,
        actor: Principal,
        case_id: UUID,
        source_event_id: UUID,
        *,
        correlation_id: UUID,
    ) -> ServiceReferralSourceEvent | None: ...


class M13ServiceCaseQueryAdapter:
    """Read-only adapter over M13's official ``ServiceCaseService.get_audit_referral_events``.

    Always forwards the caller's actual tenant, actor ID, and roles without elevation
    or substitution. Never inspects M13's repository, ``StoreState``, or private helpers,
    and never copies case-level ``handoff_context_asset_id`` onto historical ``SlaEvent`` rows.
    """

    def __init__(self, m13_service: Any) -> None:
        self._m13_service = m13_service

    def _build_context(self, actor: Principal) -> ActorContext:
        return ActorContext(
            tenant_id=str(actor.tenant_id),
            actor_id=str(actor.actor_id),
            roles=actor.roles,
            principal_type="staff" if actor.actor_type == "human" else "service",
            purpose="internal_audit_referral",
        )

    def _fetch_case(self, actor: Principal, case_id: UUID, *, correlation_id: UUID) -> dict[str, Any]:
        ctx = self._build_context(actor)
        try:
            query = getattr(self._m13_service, "get_audit_referral_events", None)
            if query is None:
                raise PlatformError(503, "AUDIT_SERVICE_SOURCE_UNAVAILABLE", retryable=True)
            response = query(
                ctx, str(case_id), correlation_id=str(correlation_id),
            )
        except TimeoutError as error:
            raise PlatformError(
                504,
                "AUDIT_SERVICE_SOURCE_UNAVAILABLE",
                "來源服務案件查詢逾時，維持待查且未建立轉介。",
                retryable=True,
            ) from error
        except (OSError, DependencyUnavailableError) as error:
            raise PlatformError(
                503,
                "AUDIT_SERVICE_SOURCE_UNAVAILABLE",
                "來源服務案件查詢暫時無法使用，維持待查且未建立轉介。",
                retryable=True,
            ) from error
        except NotFoundError as error:
            raise PlatformError(404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND") from error
        except ForbiddenError as error:
            raise PlatformError(403, "AUDIT_SERVICE_SOURCE_FORBIDDEN") from error
        except DomainError as error:
            raise PlatformError(
                error.status,
                "AUDIT_SERVICE_SOURCE_UNAVAILABLE",
                retryable=error.retryable or error.status in {429, 500, 502, 503, 504},
            ) from error
        data = getattr(response, "data", None)
        if not isinstance(data, dict) or not isinstance(data.get("context"), dict):
            raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
        raw_tenant = data.get("tenant_id")
        if raw_tenant is not None:
            if not isinstance(raw_tenant, str):
                raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
            if raw_tenant != str(actor.tenant_id):
                raise PlatformError(403, "AUDIT_TENANT_MISMATCH")
        return data

    def list_case_events(
        self,
        actor: Principal,
        case_id: UUID,
        *,
        correlation_id: UUID,
    ) -> tuple[ServiceReferralSourceEvent, ...]:
        data = self._fetch_case(actor, case_id, correlation_id=correlation_id)
        observed_case_version = data.get("version")
        raw_case_id = data.get("id")
        if raw_case_id != str(case_id) or type(observed_case_version) is not int or observed_case_version < 1:
            raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
        events = data["context"].get("events")
        if not isinstance(events, list):
            raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
        seen_events: dict[str, tuple[Any, ...]] = {}
        non_eligible_ids: set[str] = set()
        results: list[ServiceReferralSourceEvent] = []
        for row in events:
            if not isinstance(row, dict):
                raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
            raw_action = row.get("action")
            if not isinstance(raw_action, str) or not raw_action.strip():
                raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
            raw_event_id = row.get("id")
            if raw_action not in ELIGIBLE_ACTIONS:
                if raw_event_id is not None:
                    non_eligible_ids.add(
                        str(_require_uuid(raw_event_id, status=502, code="AUDIT_SERVICE_SOURCE_INVALID"))
                    )
                continue
            action = raw_action
            occurred_at = row.get("occurred_at")
            raw_actor_id = row.get("actor_id")
            if raw_actor_id is not None and not isinstance(raw_actor_id, str):
                raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
            raw_queue = row.get("target_queue")
            if raw_queue is not None and not isinstance(raw_queue, str):
                raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
            normalized_occurred_at = _normalize_timestamp(
                occurred_at, status=502, code="AUDIT_SERVICE_SOURCE_INVALID",
            )

            source_event_id = str(_require_uuid(raw_event_id, status=502, code="AUDIT_SERVICE_SOURCE_INVALID"))
            raw_event_version = row.get("case_version")
            if raw_event_version is not None:
                if type(raw_event_version) is not int or raw_event_version < 1 or raw_event_version > observed_case_version:
                    raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
                event_case_version: int | None = raw_event_version
            else:
                event_case_version = None

            if "restricted" not in row or not isinstance(row["restricted"], bool):
                raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
            restricted = row["restricted"]
            if restricted:
                # Never expose reason_code, evidence_asset_ids or target_queue for restricted matters.
                reason_code = None
                evidence_asset_ids: tuple[str, ...] = ()
                target_queue = None
            else:
                reason_code = _require_nonblank(
                    row.get("reason_code"),
                    limit=200,
                    status=502,
                    code="AUDIT_SERVICE_SOURCE_INVALID",
                )
                target_queue = raw_queue
                # Never copy case-level handoff_context_asset_id onto individual SlaEvent rows;
                # M13 overwrites it on every escalation and only returns it to the assigned specialist.
                if "evidence_asset_ids" in row and row["evidence_asset_ids"] is not None:
                    raw_assets = row["evidence_asset_ids"]
                    if not isinstance(raw_assets, list):
                        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
                    parsed_assets = [
                        str(_require_uuid(item, status=502, code="AUDIT_SERVICE_SOURCE_INVALID"))
                        for item in raw_assets
                    ]
                    if len(parsed_assets) != len(set(parsed_assets)):
                        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
                    evidence_asset_ids = tuple(parsed_assets)
                else:
                    evidence_asset_ids = ()

            event = ServiceReferralSourceEvent(
                case_id=str(case_id),
                case_version=event_case_version,
                source_event_id=source_event_id,
                action=action,
                reason_code=reason_code,
                occurred_at=occurred_at,
                evidence_asset_ids=evidence_asset_ids,
                restricted=restricted,
                target_queue=target_queue,
                source_event_id_origin="m13_event_id",
                observed_case_version=observed_case_version,
            )
            immutable_key = (
                event.case_id,
                event.case_version,
                event.source_event_id,
                event.source_event_id_origin,
                event.action,
                event.reason_code,
                normalized_occurred_at,
                event.evidence_asset_ids,
                event.restricted,
                None if event.restricted else event.target_queue,
            )
            if source_event_id in seen_events:
                if seen_events[source_event_id] != immutable_key:
                    raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
                continue
            seen_events[source_event_id] = immutable_key
            results.append(event)
        if seen_events.keys() & non_eligible_ids:
            raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
        return tuple(results)

    def get_source_event(
        self,
        actor: Principal,
        case_id: UUID,
        source_event_id: UUID,
        *,
        correlation_id: UUID,
    ) -> ServiceReferralSourceEvent | None:
        target = str(source_event_id)
        for item in self.list_case_events(actor, case_id, correlation_id=correlation_id):
            if item.source_event_id == target:
                return item
        return None


def _require_auditor(actor: Principal) -> None:
    if not isinstance(actor, Principal):
        raise PlatformError(403, "AUTHORIZATION_DENIED")
    if not actor.enabled:
        raise PlatformError(403, "ACTOR_DISABLED")
    if actor.actor_type != "human":
        raise PlatformError(403, "AUDIT_STAFF_REQUIRED")
    if not (AUDITOR <= actor.roles):
        raise PlatformError(403, "AUTHORIZATION_DENIED")


def _require_uuid(value: UUID | str, *, status: int = 422, code: str = "AUDIT_INVALID_REQUEST") -> UUID:
    if isinstance(value, UUID):
        if not value.int:
            raise PlatformError(status, code)
        return value
    if not isinstance(value, str) or not value.strip():
        raise PlatformError(status, code)
    try:
        parsed = UUID(value.strip())
    except ValueError as error:
        raise PlatformError(status, code) from error
    if not parsed.int:
        raise PlatformError(status, code)
    return parsed


def _require_expected_version(expected_version: int) -> int:
    if type(expected_version) is not int or expected_version < 0:
        raise PlatformError(422, "INVALID_EXPECTED_VERSION")
    return expected_version


def _require_idempotency_key(idempotency_key: str) -> str:
    if not isinstance(idempotency_key, str) or not IDEMPOTENCY_PATTERN.fullmatch(idempotency_key):
        raise PlatformError(428, "IDEMPOTENCY_KEY_REQUIRED")
    return idempotency_key


def _require_nonblank(
    value: object,
    *,
    limit: int = 2000,
    status: int = 422,
    code: str = "AUDIT_INVALID_REQUEST",
) -> str:
    if not isinstance(value, str):
        raise PlatformError(status, code)
    cleaned = value.strip()
    if not cleaned or len(cleaned) > limit:
        raise PlatformError(status, code)
    return cleaned


def _normalize_timestamp(value: object, *, status: int = 422, code: str = "AUDIT_INVALID_REQUEST") -> str:
    if not isinstance(value, str) or not value.strip():
        raise PlatformError(status, code)
    raw = value.strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise PlatformError(status, code) from error
    if parsed.tzinfo is None:
        raise PlatformError(status, code)
    try:
        utc_value = parsed.astimezone(UTC)
    except (OverflowError, ValueError) as error:
        raise PlatformError(status, code) from error
    return wire_time(utc_value)


def _normalize_source_event(
    record: ServiceReferralSourceEvent,
    *,
    expected_case_id: UUID,
    expected_event_id: UUID,
    source_error_status: int = 502,
    source_error_code: str = "AUDIT_SERVICE_SOURCE_INVALID",
) -> tuple[dict[str, Any], str]:
    if not isinstance(record, ServiceReferralSourceEvent):
        raise PlatformError(source_error_status, source_error_code)
    actual_case_id = _require_uuid(record.case_id, status=source_error_status, code=source_error_code)
    actual_event_id = _require_uuid(record.source_event_id, status=source_error_status, code=source_error_code)
    if actual_case_id != expected_case_id or actual_event_id != expected_event_id:
        raise PlatformError(409, "AUDIT_SERVICE_SOURCE_MISMATCH")
    if record.case_version is not None and (type(record.case_version) is not int or record.case_version < 1):
        raise PlatformError(source_error_status, source_error_code)
    observed = record.observed_case_version if record.observed_case_version is not None else record.case_version
    if type(observed) is not int or observed < 1:
        raise PlatformError(source_error_status, source_error_code)
    if record.case_version is not None and observed < record.case_version:
        raise PlatformError(source_error_status, source_error_code)
    if not isinstance(record.source_event_id_origin, str) or record.source_event_id_origin not in SOURCE_EVENT_ID_ORIGINS:
        raise PlatformError(source_error_status, source_error_code)
    if not isinstance(record.action, str) or record.action not in ELIGIBLE_ACTIONS:
        raise PlatformError(source_error_status, source_error_code)
    occurred_at = _normalize_timestamp(record.occurred_at, status=source_error_status, code=source_error_code)
    if not isinstance(record.restricted, bool):
        raise PlatformError(source_error_status, source_error_code)
    restricted = record.restricted
    if record.target_queue is not None and not isinstance(record.target_queue, str):
        raise PlatformError(source_error_status, source_error_code)

    if restricted:
        # Defense-in-depth redaction: never persist or echo restricted reason/evidence/queue/notes.
        reason_code: str | None = None
        evidence_ids: list[str] = []
        target_queue: str | None = None
    else:
        reason_code = _require_nonblank(
            record.reason_code,
            limit=200,
            status=source_error_status,
            code=source_error_code,
        )
        raw_assets = record.evidence_asset_ids
        if not isinstance(raw_assets, Sequence) or isinstance(raw_assets, (str, bytes)):
            raise PlatformError(source_error_status, source_error_code)
        normalized_assets = [
            str(_require_uuid(asset_id, status=source_error_status, code=source_error_code))
            for asset_id in raw_assets
        ]
        if len(normalized_assets) != len(set(normalized_assets)):
            dup_code = "AUDIT_DUPLICATE_REFERENCE" if source_error_status == 422 else source_error_code
            raise PlatformError(source_error_status, dup_code)
        evidence_ids = normalized_assets
        target_queue = record.target_queue

    # Fingerprint covers immutable event facts only — excludes query-time observed_case_version.
    # Include target_queue only when non-null so existing 9-field claimed-source digests remain valid
    # when authoritative target_queue is None, while still rejecting compliance/fraud/None changes.
    fingerprint_facts: dict[str, Any] = {
        "case_id": str(expected_case_id),
        "case_version": record.case_version,
        "source_event_id": str(expected_event_id),
        "source_event_id_origin": record.source_event_id_origin,
        "action": record.action,
        "reason_code": reason_code,
        "occurred_at": occurred_at,
        "evidence_asset_ids": evidence_ids,
        "restricted": restricted,
    }
    if target_queue is not None:
        fingerprint_facts["target_queue"] = target_queue
    stored_source = {
        **fingerprint_facts,
        "observed_case_version": observed,
    }
    return stored_source, digest(fingerprint_facts)


def _validate_claimed_source(body: dict[str, Any], *, case_uuid: UUID, event_uuid: UUID) -> str | None:
    claimed_fp: str | None = None
    if "source" in body:
        raw_source = body["source"]
        raw_assets = raw_source["evidence_asset_ids"]
        if not isinstance(raw_assets, Sequence) or isinstance(raw_assets, (str, bytes)):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        claimed_candidate = ServiceReferralSourceEvent(
            case_id=str(_require_uuid(raw_source["case_id"])),
            case_version=raw_source["case_version"],
            source_event_id=str(_require_uuid(raw_source["source_event_id"])),
            action=raw_source["action"],
            reason_code=raw_source["reason_code"],
            occurred_at=raw_source["occurred_at"],
            evidence_asset_ids=tuple(raw_assets),
            restricted=raw_source["restricted"],
            target_queue=raw_source.get("target_queue"),
            source_event_id_origin=raw_source.get("source_event_id_origin", "m13_event_id"),
            observed_case_version=raw_source.get("observed_case_version"),
        )
        _, claimed_fp = _normalize_source_event(
            claimed_candidate,
            expected_case_id=case_uuid,
            expected_event_id=event_uuid,
            source_error_status=422,
            source_error_code="AUDIT_INVALID_REQUEST",
        )
        if "source_fingerprint" in body and body["source_fingerprint"] != claimed_fp:
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
    return claimed_fp


def _sanitize_candidate(
    record: ServiceReferralSourceEvent,
    *,
    expected_case_id: UUID | None = None,
) -> dict[str, Any]:
    if not isinstance(record, ServiceReferralSourceEvent):
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    actual_case_id = _require_uuid(record.case_id, status=502, code="AUDIT_SERVICE_SOURCE_INVALID")
    if expected_case_id is not None and actual_case_id != expected_case_id:
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    if record.case_version is not None and (type(record.case_version) is not int or record.case_version < 1):
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    observed = record.observed_case_version if record.observed_case_version is not None else record.case_version
    if type(observed) is not int or observed < 1:
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    if record.case_version is not None and observed < record.case_version:
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    if not isinstance(record.source_event_id_origin, str) or record.source_event_id_origin not in SOURCE_EVENT_ID_ORIGINS:
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    if not isinstance(record.action, str) or record.action not in ELIGIBLE_ACTIONS:
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    if not isinstance(record.restricted, bool):
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    restricted = record.restricted
    if record.target_queue is not None and not isinstance(record.target_queue, str):
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    if restricted:
        reason_code: str | None = None
        evidence_asset_ids: list[str] = []
        target_queue: str | None = None
    else:
        reason_code = _require_nonblank(
            record.reason_code,
            limit=200,
            status=502,
            code="AUDIT_SERVICE_SOURCE_INVALID",
        )
        raw_assets = record.evidence_asset_ids
        if not isinstance(raw_assets, Sequence) or isinstance(raw_assets, (str, bytes)):
            raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
        evidence_asset_ids = [
            str(_require_uuid(a, status=502, code="AUDIT_SERVICE_SOURCE_INVALID"))
            for a in raw_assets
        ]
        if len(evidence_asset_ids) != len(set(evidence_asset_ids)):
            raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
        target_queue = record.target_queue
    return {
        "case_id": str(actual_case_id),
        "case_version": record.case_version,
        "observed_case_version": observed,
        "source_event_id": str(_require_uuid(record.source_event_id, status=502, code="AUDIT_SERVICE_SOURCE_INVALID")),
        "source_event_id_origin": record.source_event_id_origin,
        "action": record.action,
        "occurred_at": _normalize_timestamp(record.occurred_at, status=502, code="AUDIT_SERVICE_SOURCE_INVALID"),
        "restricted": restricted,
        "reason_code": reason_code,
        "evidence_asset_ids": evidence_asset_ids,
        "target_queue": target_queue,
        "visibility": "restricted_neutral" if restricted else "standard",
    }


def _candidate_immutable_key(candidate: dict[str, Any]) -> tuple[Any, ...]:
    restricted = bool(candidate["restricted"])
    return (
        candidate["case_id"],
        candidate["case_version"],
        candidate["source_event_id"],
        candidate["source_event_id_origin"],
        candidate["action"],
        candidate["reason_code"],
        candidate["occurred_at"],
        tuple(candidate["evidence_asset_ids"]),
        restricted,
        None if restricted else candidate["target_queue"],
    )


def _dedup_candidate_pairs(
    pairs: Sequence[tuple[dict[str, Any], ServiceReferralSourceEvent]],
) -> list[tuple[dict[str, Any], ServiceReferralSourceEvent]]:
    seen: dict[str, tuple[Any, ...]] = {}
    deduped: list[tuple[dict[str, Any], ServiceReferralSourceEvent]] = []
    for candidate, record in pairs:
        event_id = candidate["source_event_id"]
        key = _candidate_immutable_key(candidate)
        if event_id in seen:
            if seen[event_id] != key:
                raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
            continue
        seen[event_id] = key
        deduped.append((candidate, record))
    return deduped


def _dedup_candidates(candidates: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[str, tuple[Any, ...]] = {}
    deduped: list[dict[str, Any]] = []
    for candidate in candidates:
        event_id = candidate["source_event_id"]
        key = _candidate_immutable_key(candidate)
        if event_id in seen:
            if seen[event_id] != key:
                raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
            continue
        seen[event_id] = key
        deduped.append(candidate)
    return deduped


def _finding_status_from_plan(plan: dict[str, Any], finding: dict[str, Any]) -> dict[str, Any]:
    deadline_keys = ("due_on", "effective_due_on", "original_overdue", "effective_overdue")
    if all(key in finding for key in deadline_keys):
        deadline = {key: finding[key] for key in deadline_keys}
    else:
        deadline = finding_extension.summary(finding)
    reviews = finding.get("reviews", [])
    submissions = finding.get("submissions", [])
    extensions = finding.get("extensions", [])
    latest_review = reviews[-1] if reviews else None
    closed_at = latest_review["at"] if finding["state"] == "closed" and latest_review else None
    return {
        "visibility": "assigned_plan",
        "plan_id": plan["id"],
        "plan_version": plan["version"],
        "plan_state": plan["state"],
        "finding_id": finding["id"],
        "finding_state": finding["state"],
        "severity": finding["severity"],
        "due_on": deadline["due_on"],
        "effective_due_on": deadline["effective_due_on"],
        "original_overdue": deadline["original_overdue"],
        "effective_overdue": deadline["effective_overdue"],
        "submission_count": len(submissions),
        "review_count": len(reviews),
        "latest_review_decision": latest_review["decision"] if latest_review else None,
        "latest_review_at": latest_review["at"] if latest_review else None,
        "extension_count": len(extensions),
        "closed_at": closed_at,
        "policy_status": POLICY_STATUS,
    }


def _is_source_unavailable(error: BaseException) -> bool:
    if isinstance(error, (TimeoutError, OSError, DependencyUnavailableError)):
        return True
    if isinstance(error, DomainError):
        if error.status in {403, 404}:
            return False
        return error.status in {429, 500, 502, 503, 504} or error.retryable
    if isinstance(error, PlatformError):
        if error.status in {403, 404, 409, 412, 422, 428}:
            return False
        return error.status in {500, 502, 503, 504} or (error.status == 429 and error.retryable)
    return False


def _project_restricted_decision(raw: dict[str, Any], *, include_plan_links: bool) -> dict[str, Any]:
    allowed = _RESTRICTED_DECISION_ALLOWLIST + (_RESTRICTED_DECISION_PLAN_ALLOWLIST if include_plan_links else ())
    return {key: raw[key] for key in allowed if key in raw}


def _project_restricted_history(entries: Sequence[dict[str, Any]], *, include_plan_links: bool) -> list[dict[str, Any]]:
    allowed = _RESTRICTED_HISTORY_ALLOWLIST + (_RESTRICTED_HISTORY_PLAN_ALLOWLIST if include_plan_links else ())
    return [{key: entry[key] for key in allowed if key in entry} for entry in entries]


class ServiceReferralService:
    """Intake, human materiality triage, and live UC-20-C status readback for M13 referrals."""

    def __init__(
        self,
        audit_service: Any,
        source: ServiceReferralSourcePort,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.audit_service = audit_service
        self.bus = audit_service.bus
        self.store = audit_service.bus.store
        self.source = source
        self._clock = clock
        self._intake_lock = threading.RLock()
        # Leaf lock guarding _receive_key_bindings; never acquire store/bus/source while holding it.
        self._binding_lock = threading.Lock()
        self._receive_key_bindings: dict[tuple[UUID, UUID, str], tuple[str, str, str, str]] = {}
        self.commands = {
            RECEIVE: self._handle_receive,
            ACCEPT: self._handle_accept,
            REJECT: self._handle_reject,
        }
        for name, handler in self.commands.items():
            self.bus.register(HandlerSpec(
                f"m14.{name}", REFERRAL, "M14", AUDITOR, handler,
            ))
        # Intercept referral commands on this bus instance so direct CommandBus.execute
        # calls share the exact same replay, key-binding, source-conflict and live readback
        # semantics as ServiceReferralService wrappers without modifying shared bus/store.
        self._raw_bus_execute = self.bus.execute
        self.bus.execute = self._execute_on_bus

    def _now(self) -> datetime:
        return self._clock() if self._clock is not None else utc_now()

    def _timestamp(self) -> str:
        return wire_time(self._now())

    def _get_binding(self, key: tuple[UUID, UUID, str]) -> tuple[str, str, str, str] | None:
        with self._binding_lock:
            return self._receive_key_bindings.get(key)

    def _set_binding(self, key: tuple[UUID, UUID, str], value: tuple[str, str, str, str]) -> None:
        with self._binding_lock:
            self._receive_key_bindings[key] = value

    def _require_referral_command_access(self, command: Command, principal: Principal) -> None:
        if not isinstance(principal, Principal):
            raise PlatformError(403, "AUTHORIZATION_DENIED")
        if not principal.enabled:
            raise PlatformError(403, "ACTOR_DISABLED")
        if command.aggregate_type != REFERRAL:
            raise PlatformError(422, "COMMAND_AGGREGATE_MISMATCH")
        if principal.actor_type != "human":
            raise PlatformError(403, "AUDIT_STAFF_REQUIRED")
        if not (AUDITOR <= principal.roles):
            raise PlatformError(403, "AUTHORIZATION_DENIED")

    def _execute_on_bus(self, command: Command, principal: Principal) -> CommandResult:
        if command.name == f"m14.{RECEIVE}":
            return self._execute_receive_command(command, principal)
        if command.name in {f"m14.{ACCEPT}", f"m14.{REJECT}"}:
            return self._execute_triage_command(command, principal)
        return self._raw_bus_execute(command, principal)

    def _execute_receive_command(self, command: Command, principal: Principal) -> CommandResult:
        self._require_referral_command_access(command, principal)
        _require_expected_version(command.expected_version)
        _require_idempotency_key(command.idempotency_key)
        if not isinstance(command.payload, Mapping):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        body = dict(command.payload)
        if not _RECEIVE_SCHEMA.is_valid(body):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        case_uuid = _require_uuid(body["case_id"])
        event_uuid = _require_uuid(body["source_event_id"])
        expected_id = referral_id_for(principal.tenant_id, event_uuid)
        if command.aggregate_id != expected_id:
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        claimed_fp = _validate_claimed_source(body, case_uuid=case_uuid, event_uuid=event_uuid)
        # PostgreSQL locks both absent and existing receipts and the source key in
        # execute(). Never decide a durable replay from process-local state.
        if hasattr(self.store, "referral_states"):
            result = self._raw_bus_execute(command, principal)
            if result.replayed:
                saved = self.store.aggregate(principal.tenant_id, REFERRAL, result.aggregate_id)
                if saved is None:
                    raise PlatformError(503, "AUDIT_PERSISTENCE_UNAVAILABLE")
                return CommandResult(result.aggregate_id, 1,
                                     {"referral": self._view(saved.state["initial_snapshot"], principal)},
                                     result.event_ids, True)
            return result
        cmd_fp = command_fingerprint(command)
        binding_key = (principal.tenant_id, principal.actor_id, command.idempotency_key)

        with self._intake_lock:
            bound = self._get_binding(binding_key)
            if bound is not None and (
                (bound[0], bound[1]) != (str(case_uuid), str(event_uuid)) or bound[3] != cmd_fp
            ):
                raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")

            existing = self.store.aggregate(principal.tenant_id, REFERRAL, command.aggregate_id)
            if existing is None:
                if command.expected_version != 0:
                    raise PlatformError(
                        412,
                        "STALE_AGGREGATE_VERSION",
                        f"Expected {command.expected_version}; current version is 0.",
                    )
                result = self._raw_bus_execute(command, principal)
                created = self.store.aggregate(principal.tenant_id, REFERRAL, command.aggregate_id)
                if created is not None:
                    self._set_binding(
                        binding_key,
                        (str(case_uuid), str(event_uuid), created.state["source_fingerprint"], cmd_fp),
                    )
                return result

            if command.expected_version != 0:
                if command.expected_version != existing.version:
                    raise PlatformError(
                        412,
                        "STALE_AGGREGATE_VERSION",
                        f"Expected {command.expected_version}; current version is {existing.version}.",
                    )
                raise PlatformError(409, "AUDIT_REFERRAL_EXISTS")

            source_record = self._load_source_event(
                principal, case_uuid, event_uuid, correlation_id=command.correlation_id,
            )
            _, fingerprint = _normalize_source_event(
                source_record, expected_case_id=case_uuid, expected_event_id=event_uuid,
            )
            if claimed_fp is not None and claimed_fp != fingerprint:
                raise PlatformError(
                    409,
                    "AUDIT_REFERRAL_PAYLOAD_CONFLICT",
                    "提交之來源資料與權威來源事件內容不一致。",
                )
            if "source_fingerprint" in body and body["source_fingerprint"] != fingerprint:
                raise PlatformError(
                    409,
                    "AUDIT_REFERRAL_PAYLOAD_CONFLICT",
                    "提交之來源摘要與權威來源事件內容不一致。",
                )
            if existing.state.get("source_fingerprint") != fingerprint:
                raise PlatformError(
                    409,
                    "AUDIT_REFERRAL_PAYLOAD_CONFLICT",
                    "同一租戶與來源事件鍵已存在不同內容的轉介紀錄。",
                )
            if bound is not None and bound[2] != fingerprint:
                raise PlatformError(409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")

            # Verify store._receipts has no conflicting command fingerprint for this key.
            try:
                self._raw_bus_execute(command, principal)
            except PlatformError as error:
                if not (error.status == 412 and error.code == "STALE_AGGREGATE_VERSION"):
                    raise

            self._set_binding(binding_key, (str(case_uuid), str(event_uuid), fingerprint, cmd_fp))
            initial = existing.state.get("initial_snapshot") or existing.state
            return CommandResult(
                command.aggregate_id,
                initial["version"],
                {"referral": self._view(initial, principal)},
                (),
                True,
            )

    def _execute_triage_command(self, command: Command, principal: Principal) -> CommandResult:
        self._require_referral_command_access(command, principal)
        _require_expected_version(command.expected_version)
        _require_idempotency_key(command.idempotency_key)
        try:
            result = self._raw_bus_execute(command, principal)
        except PlatformError as error:
            # The bus compares versions before calling the handler, treating absence as v0.
            if error.status == 412 and error.code == "STALE_AGGREGATE_VERSION":
                agg = self.store.aggregate(principal.tenant_id, REFERRAL, command.aggregate_id)
                if agg is None or agg.state.get("tenant_id") != str(principal.tenant_id):
                    raise PlatformError(404, "AUDIT_SERVICE_REFERRAL_NOT_FOUND") from error
            raise
        if result.replayed:
            # Never return cached finding_status or unredacted snapshots on replay;
            # always re-read live UC-20-C state through _view.
            agg = self.store.aggregate(principal.tenant_id, REFERRAL, command.aggregate_id)
            if agg is not None and agg.state.get("tenant_id") == str(principal.tenant_id):
                return CommandResult(
                    result.aggregate_id,
                    result.version,
                    {"referral": self._view(agg.state, principal)},
                    result.event_ids,
                    True,
                )
        return result

    def _load_validated_case_events(
        self,
        actor: Principal,
        case_id: UUID,
        *,
        correlation_id: UUID,
    ) -> list[tuple[dict[str, Any], ServiceReferralSourceEvent]]:
        try:
            events = self.source.list_case_events(actor, case_id, correlation_id=correlation_id)
        except TimeoutError as error:
            raise PlatformError(
                504,
                "AUDIT_SERVICE_SOURCE_UNAVAILABLE",
                "來源服務案件查詢逾時，維持待查且未建立轉介。",
                retryable=True,
            ) from error
        except (OSError, DependencyUnavailableError) as error:
            raise PlatformError(
                503,
                "AUDIT_SERVICE_SOURCE_UNAVAILABLE",
                "來源服務案件查詢暫時無法使用，維持待查且未建立轉介。",
                retryable=True,
            ) from error
        except NotFoundError as error:
            raise PlatformError(404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND") from error
        except ForbiddenError as error:
            raise PlatformError(403, "AUDIT_SERVICE_SOURCE_FORBIDDEN") from error
        except DomainError as error:
            raise PlatformError(
                error.status,
                "AUDIT_SERVICE_SOURCE_UNAVAILABLE",
                retryable=error.retryable or error.status in {429, 500, 502, 503, 504},
            ) from error
        if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
            raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
        pairs = [(_sanitize_candidate(item, expected_case_id=case_id), item) for item in events]
        return _dedup_candidate_pairs(pairs)

    def _load_source_event(
        self,
        actor: Principal,
        case_id: UUID,
        source_event_id: UUID,
        *,
        correlation_id: UUID,
    ) -> ServiceReferralSourceEvent:
        target = str(source_event_id)
        for candidate, record in self._load_validated_case_events(
            actor, case_id, correlation_id=correlation_id,
        ):
            if candidate["source_event_id"] == target:
                return record
        raise PlatformError(404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND")

    def _view(
        self,
        record: dict[str, Any],
        actor: Principal,
        *,
        prefetched_plan: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw_source = dict(record["source"])
        restricted = raw_source.get("restricted") is not False
        observed_ver = raw_source.get("observed_case_version", raw_source["case_version"])
        origin = raw_source.get("source_event_id_origin", "m13_event_id")
        if restricted:
            source_view = {
                "case_id": raw_source["case_id"],
                "case_version": raw_source["case_version"],
                "observed_case_version": observed_ver,
                "source_event_id": raw_source["source_event_id"],
                "source_event_id_origin": origin,
                "action": raw_source["action"],
                "reason_code": None,
                "occurred_at": raw_source["occurred_at"],
                "evidence_asset_ids": [],
                "restricted": True,
            }
            visibility = "restricted_neutral"
            neutral_status: str | None = f"restricted_{record['state']}"
        else:
            source_view = {
                "case_id": raw_source["case_id"],
                "case_version": raw_source["case_version"],
                "observed_case_version": observed_ver,
                "source_event_id": raw_source["source_event_id"],
                "source_event_id_origin": origin,
                "action": raw_source["action"],
                "reason_code": raw_source.get("reason_code"),
                "occurred_at": raw_source["occurred_at"],
                "evidence_asset_ids": list(raw_source.get("evidence_asset_ids", ())),
                "restricted": False,
            }
            visibility = "standard"
            neutral_status = None

        finding_status: dict[str, Any] | None = None
        hide_plan_links = False
        if record["state"] == LINKED_FINDING:
            linked_plan_id = record["linked_plan_id"]
            linked_finding_id = record["linked_finding_id"]
            plan = prefetched_plan
            if plan is None:
                try:
                    plan = self.audit_service.read_plan(actor, UUID(linked_plan_id))
                except PlatformError as error:
                    if error.status == 404:
                        hide_plan_links = True
                        finding_status = {
                            "visibility": "not_assigned_to_plan",
                            "finding_state": None,
                            "policy_status": POLICY_STATUS,
                        }
                    else:
                        raise
            if plan is not None:
                finding = next(
                    (row for row in plan["findings"] if row["id"] == linked_finding_id),
                    None,
                )
                if finding is not None:
                    finding_status = _finding_status_from_plan(plan, finding)
                else:
                    finding_status = {
                        "visibility": "finding_not_found",
                        "finding_state": None,
                        "policy_status": POLICY_STATUS,
                    }

        raw_decision = record.get("decision")
        raw_history = record.get("history", ())
        if restricted:
            # Strict allowlist projection: never leak rejection_reason, materiality_rationale or free text.
            include_links = not hide_plan_links
            decision_view = (
                _project_restricted_decision(raw_decision, include_plan_links=include_links)
                if raw_decision is not None
                else None
            )
            history_view = _project_restricted_history(raw_history, include_plan_links=include_links)
        else:
            decision_view = dict(raw_decision) if raw_decision is not None else None
            history_view = [dict(entry) for entry in raw_history]
            if hide_plan_links:
                if decision_view is not None:
                    decision_view = {
                        key: value
                        for key, value in decision_view.items()
                        if key not in {"plan_id", "finding_id", "materiality_rationale"}
                    }
                history_view = [
                    {key: value for key, value in entry.items() if key not in {"plan_id", "finding_id"}}
                    for entry in history_view
                ]

        return {
            "id": record["id"],
            "tenant_id": record["tenant_id"],
            "version": record["version"],
            "state": record["state"],
            "visibility": visibility,
            "neutral_status": neutral_status,
            "source": source_view,
            "linked_plan_id": None if hide_plan_links else record.get("linked_plan_id"),
            "linked_finding_id": None if hide_plan_links else record.get("linked_finding_id"),
            "decision": decision_view,
            "finding_status": finding_status,
            "history": history_view,
            "created_at": record["created_at"],
            "created_by": record["created_by"],
            "updated_at": record["updated_at"],
            "policy_status": POLICY_STATUS,
            "policy": dict(POLICY_METADATA),
        }

    # ---- commands ----------------------------------------------------------

    def receive_referral(
        self,
        actor: Principal,
        *,
        case_id: UUID | str,
        source_event_id: UUID | str,
        idempotency_key: str,
        correlation_id: UUID | None = None,
    ) -> CommandResult:
        _require_auditor(actor)
        case_uuid = _require_uuid(case_id)
        event_uuid = _require_uuid(source_event_id)
        key = _require_idempotency_key(idempotency_key)
        corr = _require_uuid(correlation_id) if correlation_id is not None else uuid4()
        referral_id = referral_id_for(actor.tenant_id, event_uuid)
        # Keep observed_case_version out of command payload so case progression does not
        # trigger spurious IDEMPOTENCY_PAYLOAD_CONFLICT on replay.
        cmd = Command(
            f"m14.{RECEIVE}",
            REFERRAL,
            referral_id,
            0,
            key,
            {"case_id": str(case_uuid), "source_event_id": str(event_uuid)},
            corr,
        )
        return self.bus.execute(cmd, actor)

    def accept_referral(
        self,
        actor: Principal,
        referral_id: UUID | str,
        *,
        plan_id: UUID | str,
        finding_id: UUID | str,
        materiality_rationale: str,
        expected_version: int,
        idempotency_key: str,
        correlation_id: UUID | None = None,
    ) -> CommandResult:
        _require_auditor(actor)
        ref_uuid = _require_uuid(referral_id)
        plan_uuid = _require_uuid(plan_id)
        finding_uuid = _require_uuid(finding_id)
        rationale = _require_nonblank(materiality_rationale)
        version = _require_expected_version(expected_version)
        key = _require_idempotency_key(idempotency_key)
        corr = _require_uuid(correlation_id) if correlation_id is not None else uuid4()
        cmd = Command(
            f"m14.{ACCEPT}",
            REFERRAL,
            ref_uuid,
            version,
            key,
            {
                "plan_id": str(plan_uuid),
                "finding_id": str(finding_uuid),
                "materiality_rationale": rationale,
            },
            corr,
        )
        return self.bus.execute(cmd, actor)

    def reject_referral(
        self,
        actor: Principal,
        referral_id: UUID | str,
        *,
        rejection_reason: str,
        expected_version: int,
        idempotency_key: str,
        correlation_id: UUID | None = None,
    ) -> CommandResult:
        _require_auditor(actor)
        ref_uuid = _require_uuid(referral_id)
        reason = _require_nonblank(rejection_reason)
        version = _require_expected_version(expected_version)
        key = _require_idempotency_key(idempotency_key)
        corr = _require_uuid(correlation_id) if correlation_id is not None else uuid4()
        cmd = Command(
            f"m14.{REJECT}",
            REFERRAL,
            ref_uuid,
            version,
            key,
            {"rejection_reason": reason},
            corr,
        )
        return self.bus.execute(cmd, actor)

    # ---- bus handlers ------------------------------------------------------

    def _events(self, record, action):
        # Only pre-integration synthetic domain fixtures have the old catalog.
        if self.store.catalog.get(CHANGED) is None:
            return ()
        source = record["source"]
        return (PendingEvent(CHANGED, {
            "referral_id": record["id"], "case_id": source["case_id"],
            "source_event_id": source["source_event_id"],
            "source_event_id_origin": source["source_event_id_origin"],
            "state": record["state"], "action": action,
            "linked_plan_id": record["linked_plan_id"], "linked_finding_id": record["linked_finding_id"],
        }),)

    def _handle_receive(self, state: Any, cmd: Command, actor: Principal) -> HandlerResult:
        _require_auditor(actor)
        if state is not None:
            raise PlatformError(409, "AUDIT_REFERRAL_EXISTS")
        body = dict(cmd.payload)
        if not _RECEIVE_SCHEMA.is_valid(body):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        case_uuid = _require_uuid(body["case_id"])
        event_uuid = _require_uuid(body["source_event_id"])
        expected_id = referral_id_for(actor.tenant_id, event_uuid)
        if cmd.aggregate_id != expected_id:
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")

        bound = self._get_binding((actor.tenant_id, actor.actor_id, cmd.idempotency_key))
        if bound is not None and (bound[0], bound[1]) != (str(case_uuid), str(event_uuid)):
            raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")

        claimed_fp = _validate_claimed_source(body, case_uuid=case_uuid, event_uuid=event_uuid)

        # Always verify against the authoritative source port, including direct CommandBus calls.
        source_record = self._load_source_event(
            actor, case_uuid, event_uuid, correlation_id=cmd.correlation_id,
        )
        stored_source, stored_fingerprint = _normalize_source_event(
            source_record, expected_case_id=case_uuid, expected_event_id=event_uuid,
        )

        if claimed_fp is not None and claimed_fp != stored_fingerprint:
            raise PlatformError(
                409,
                "AUDIT_REFERRAL_PAYLOAD_CONFLICT",
                "提交之來源資料與權威來源事件內容不一致。",
            )
        if "source_fingerprint" in body and body["source_fingerprint"] != stored_fingerprint:
            raise PlatformError(
                409,
                "AUDIT_REFERRAL_PAYLOAD_CONFLICT",
                "提交之來源摘要與權威來源事件內容不一致。",
            )

        at = self._timestamp()
        initial_snapshot = {
            "id": str(cmd.aggregate_id),
            "tenant_id": str(actor.tenant_id),
            "version": cmd.expected_version + 1,
            "state": PENDING_TRIAGE,
            "source": stored_source,
            "source_fingerprint": stored_fingerprint,
            "linked_plan_id": None,
            "linked_finding_id": None,
            "decision": None,
            "history": [
                {
                    "event": "received",
                    "at": at,
                    "actor_id": str(actor.actor_id),
                    "state": PENDING_TRIAGE,
                    "policy_status": POLICY_STATUS,
                }
            ],
            "created_at": at,
            "created_by": str(actor.actor_id),
            "updated_at": at,
            "policy_status": POLICY_STATUS,
        }
        record = {
            **initial_snapshot,
            "initial_snapshot": copy.deepcopy(initial_snapshot),
        }
        return HandlerResult(
            record,
            self._events(record, "receive"),
            {"referral": self._view(record, actor)},
            classification="internal",
            changed_fields=(AUDIT_RECEIVED,),
        )

    def _handle_accept(self, state: Any, cmd: Command, actor: Principal) -> HandlerResult:
        _require_auditor(actor)
        if state is None:
            raise PlatformError(404, "AUDIT_SERVICE_REFERRAL_NOT_FOUND")
        if state["tenant_id"] != str(actor.tenant_id):
            raise PlatformError(404, "AUDIT_SERVICE_REFERRAL_NOT_FOUND")
        if state["state"] != PENDING_TRIAGE:
            raise PlatformError(409, "AUDIT_REFERRAL_STATE_CONFLICT")
        body = dict(cmd.payload)
        if not _ACCEPT_SCHEMA.is_valid(body):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        plan_uuid = _require_uuid(body["plan_id"])
        finding_uuid = _require_uuid(body["finding_id"])
        rationale = _require_nonblank(body["materiality_rationale"])

        # Same-tenant and plan-assignment visibility are enforced by AuditService.read_plan.
        plan = self.audit_service.read_plan(actor, plan_uuid)
        finding = next((row for row in plan["findings"] if row["id"] == str(finding_uuid)), None)
        if finding is None:
            raise PlatformError(404, "AUDIT_FINDING_NOT_FOUND")
        if finding["state"] == "closed":
            raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")

        at = self._timestamp()
        decision = {
            "outcome": LINKED_FINDING,
            "decided_by": str(actor.actor_id),
            "decided_at": at,
            "materiality_rationale": rationale,
            "plan_id": plan["id"],
            "finding_id": finding["id"],
            "policy_status": POLICY_STATUS,
        }
        updated = {
            **state,
            "version": cmd.expected_version + 1,
            "state": LINKED_FINDING,
            "linked_plan_id": plan["id"],
            "linked_finding_id": finding["id"],
            "decision": decision,
            "history": [
                *state.get("history", ()),
                {
                    "event": "linked_finding",
                    "at": at,
                    "actor_id": str(actor.actor_id),
                    "state": LINKED_FINDING,
                    "plan_id": plan["id"],
                    "finding_id": finding["id"],
                    "policy_status": POLICY_STATUS,
                },
            ],
            "updated_at": at,
        }
        return HandlerResult(
            updated,
            self._events(updated, "accept"),
            {"referral": self._view(updated, actor, prefetched_plan=plan)},
            classification="internal",
            changed_fields=(AUDIT_LINKED,),
        )

    def _handle_reject(self, state: Any, cmd: Command, actor: Principal) -> HandlerResult:
        _require_auditor(actor)
        if state is None:
            raise PlatformError(404, "AUDIT_SERVICE_REFERRAL_NOT_FOUND")
        if state["tenant_id"] != str(actor.tenant_id):
            raise PlatformError(404, "AUDIT_SERVICE_REFERRAL_NOT_FOUND")
        if state["state"] != PENDING_TRIAGE:
            raise PlatformError(409, "AUDIT_REFERRAL_STATE_CONFLICT")
        body = dict(cmd.payload)
        if not _REJECT_SCHEMA.is_valid(body):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        reason = _require_nonblank(body["rejection_reason"])

        at = self._timestamp()
        decision = {
            "outcome": REJECTED,
            "decided_by": str(actor.actor_id),
            "decided_at": at,
            "rejection_reason": reason,
            "policy_status": POLICY_STATUS,
        }
        updated = {
            **state,
            "version": cmd.expected_version + 1,
            "state": REJECTED,
            "decision": decision,
            "history": [
                *state.get("history", ()),
                {
                    "event": "rejected",
                    "at": at,
                    "actor_id": str(actor.actor_id),
                    "state": REJECTED,
                    "rejection_reason": reason,
                    "policy_status": POLICY_STATUS,
                },
            ],
            "updated_at": at,
        }
        return HandlerResult(
            updated,
            self._events(updated, "reject"),
            {"referral": self._view(updated, actor)},
            classification="internal",
            changed_fields=(AUDIT_REJECTED,),
        )

    # ---- read-only queries -------------------------------------------------

    def _tenant_referral_states(self, tenant_id: UUID) -> list[dict[str, Any]]:
        if hasattr(self.store, "referral_states"):
            return self.store.referral_states(tenant_id)
        seen: set[UUID] = set()
        records: list[dict[str, Any]] = []
        for row in self.store.audits(tenant_id):
            if row.action != f"m14.{RECEIVE}" or row.outcome != "success":
                continue
            if row.resource_id in seen:
                continue
            seen.add(row.resource_id)
            agg = self.store.aggregate(tenant_id, REFERRAL, row.resource_id)
            if agg is not None and agg.state.get("tenant_id") == str(tenant_id):
                records.append(agg.state)
        records.sort(key=lambda item: (item["created_at"], item["id"]))
        return records

    def neutral_status(self, tenant: str, case_id: str) -> dict[str, Any]:
        """Internal M13 port, invoked only after get_service_case authorizes the caller."""
        tenant_id = _require_uuid(tenant)
        case_id = str(_require_uuid(case_id))
        items = []
        status = "available"
        try:
            for row in self._tenant_referral_states(tenant_id):
                source = row["source"]
                if row["tenant_id"] != str(tenant_id) or source["case_id"] != case_id:
                    continue
                restricted = source["restricted"] is not False
                items.append({
                    "referral_id": row["id"], "source_event_id": source["source_event_id"],
                    "action": source["action"], "state": row["state"],
                    "visibility": "restricted_neutral" if restricted else "standard",
                    "neutral_status": f"restricted_{row['state']}" if restricted else None,
                    # Finer status disclosure to service staff awaits policy approval.
                    "finding_state_summary": None, "updated_at": row["updated_at"], "policy_status": POLICY_STATUS,
                })
        except PlatformError as error:
            if not _is_source_unavailable(error):
                raise
            status = "pending_verification"
        return {"case_id": case_id, "source_status": status, "no_finding_confirmed": False, "items": items}

    def read_referral(self, actor: Principal, referral_id: UUID | str) -> dict[str, Any]:
        _require_auditor(actor)
        ref_uuid = _require_uuid(referral_id)
        agg = self.store.aggregate(actor.tenant_id, REFERRAL, ref_uuid)
        if agg is None or agg.state.get("tenant_id") != str(actor.tenant_id):
            raise PlatformError(404, "AUDIT_SERVICE_REFERRAL_NOT_FOUND")
        return self._view(agg.state, actor)

    def list_referrals(
        self,
        actor: Principal,
        *,
        state: str | None = None,
        case_id: UUID | str | None = None,
    ) -> dict[str, Any]:
        _require_auditor(actor)
        if state is not None and (not isinstance(state, str) or state not in REFERRAL_STATES):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        case_filter = str(_require_uuid(case_id)) if case_id is not None else None
        items = [
            self._view(row, actor)
            for row in self._tenant_referral_states(actor.tenant_id)
            if (state is None or row["state"] == state)
            and (case_filter is None or row["source"]["case_id"] == case_filter)
        ]
        return {
            "items": items,
            "policy_status": POLICY_STATUS,
            "policy": dict(POLICY_METADATA),
        }

    def list_referrals_for_finding(
        self,
        actor: Principal,
        plan_id: UUID | str,
        finding_id: UUID | str,
    ) -> dict[str, Any]:
        _require_auditor(actor)
        plan_uuid = _require_uuid(plan_id)
        finding_uuid = _require_uuid(finding_id)
        plan = self.audit_service.read_plan(actor, plan_uuid)
        finding = next((row for row in plan["findings"] if row["id"] == str(finding_uuid)), None)
        if finding is None:
            raise PlatformError(404, "AUDIT_FINDING_NOT_FOUND")
        items = [
            self._view(row, actor, prefetched_plan=plan)
            for row in self._tenant_referral_states(actor.tenant_id)
            if row.get("linked_plan_id") == plan["id"] and row.get("linked_finding_id") == finding["id"]
        ]
        return {
            "plan_id": plan["id"],
            "finding_id": finding["id"],
            "finding_status": _finding_status_from_plan(plan, finding),
            "referrals": items,
            "policy_status": POLICY_STATUS,
            "policy": dict(POLICY_METADATA),
        }

    def inspect_case_referrals(
        self,
        actor: Principal,
        case_id: UUID | str,
        *,
        correlation_id: UUID | None = None,
    ) -> dict[str, Any]:
        _require_auditor(actor)
        case_uuid = _require_uuid(case_id)
        corr = _require_uuid(correlation_id) if correlation_id is not None else uuid4()
        existing = [
            self._view(row, actor)
            for row in self._tenant_referral_states(actor.tenant_id)
            if row["source"]["case_id"] == str(case_uuid)
        ]
        try:
            pairs = self._load_validated_case_events(actor, case_uuid, correlation_id=corr)
            # Do not offer a second intake for an already mapped historical record.
            # Keep the original ID on the immutable receipt and history.
            mapped = self.store.mapped_sources(actor.tenant_id) if hasattr(self.store, "mapped_sources") else {}
            existing_ids = {row["id"] for row in existing}
            candidates = [candidate for candidate, _ in pairs
                          if mapped.get(candidate["source_event_id"]) not in existing_ids]
        except Exception as error:
            if not _is_source_unavailable(error):
                raise
            error_code = (
                error.code
                if isinstance(error, PlatformError) and error.code == "AUDIT_SERVICE_SOURCE_INVALID"
                else "AUDIT_SERVICE_SOURCE_UNAVAILABLE"
            )
            retryable = bool(error.retryable) if isinstance(error, PlatformError) else True
            return {
                "case_id": str(case_uuid),
                "source_status": "pending_verification",
                "no_finding_confirmed": False,
                "candidates": None,
                "error_code": error_code,
                "retryable": retryable,
                "referrals": existing,
                "policy_status": POLICY_STATUS,
                "policy": dict(POLICY_METADATA),
            }
        return {
            "case_id": str(case_uuid),
            "source_status": "available",
            "no_finding_confirmed": False,
            "candidates": candidates,
            "error_code": None,
            "retryable": False,
            "referrals": existing,
            "policy_status": POLICY_STATUS,
            "policy": dict(POLICY_METADATA),
        }
