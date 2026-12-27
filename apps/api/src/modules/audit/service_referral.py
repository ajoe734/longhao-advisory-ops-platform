"""UC-14-D step 6 -> UC-20-B/C service-case major-deficiency referral intake, triage and readback.

This module intentionally does NOT modify ``service_cases``, ``audit/service.py``,
HTTP routes, OpenAPI, event registry, migrations, or admin UI. It keeps only three
referral triage states (``pending_triage``, ``linked_finding``, ``rejected``) and
reads remediation, extension, independent review and closure status live from the
existing UC-20-C finding via ``AuditService.read_plan``.

Policy values (what constitutes a material deficiency, remediation deadlines,
and governance reporting schedules) are NOT approved and stay marked ``TBD``.
No unregistered outbox events are emitted from runtime handlers.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID, uuid4, uuid5

from jsonschema import Draft202012Validator

from longhao_platform.bus import HandlerSpec
from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import (
    Command,
    CommandResult,
    HandlerResult,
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

# Fixed audit changed_fields tokens — never put free text, reasons or restricted content here.
AUDIT_RECEIVED = "service_referral_received"
AUDIT_LINKED = "service_referral_linked"
AUDIT_REJECTED = "service_referral_rejected"

POLICY_STATUS = "TBD"
POLICY_METADATA: dict[str, str] = {
    "policy_status": POLICY_STATUS,
    "materiality_criteria": POLICY_STATUS,
    "remediation_deadline_policy": POLICY_STATUS,
    "governance_reporting_schedule": POLICY_STATUS,
}

_REFERRAL_NAMESPACE = UUID("8b7d4c62-5d2c-5c4c-9f2a-4c1b7e8d9a31")
_M13_EVENT_NAMESPACE = UUID("31d6b7c4-7f4e-5a8b-8a92-92d4e8c7f102")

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
        "source": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "case_id": _UUID_SCHEMA,
                "case_version": {"type": "integer", "minimum": 1},
                "source_event_id": _UUID_SCHEMA,
                "action": {"type": "string", "enum": sorted(ELIGIBLE_ACTIONS)},
                "reason_code": {"anyOf": [{"type": "string", "minLength": 1, "maxLength": 200}, {"type": "null"}]},
                "occurred_at": {"type": "string", "minLength": 1, "maxLength": 64},
                "evidence_asset_ids": {"type": "array", "items": _UUID_SCHEMA},
                "restricted": {"type": "boolean"},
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
    "required": ["source", "source_fingerprint"],
})


def referral_id_for(tenant_id: UUID, source_event_id: UUID) -> UUID:
    """Deterministic aggregate ID enforcing uniqueness per (tenant_id, source_event_id)."""
    return uuid5(_REFERRAL_NAMESPACE, f"{tenant_id}:{source_event_id}")


def derive_m13_event_id(
    tenant_id: UUID | str,
    case_id: UUID | str,
    action: str,
    occurred_at: str,
    actor_id: str,
    target_queue: str | None,
    ordinal: int,
) -> str:
    """Temporary deterministic shim until M13 exposes ``SlaEvent.id`` on ``get_service_case``."""
    return str(uuid5(
        _M13_EVENT_NAMESPACE,
        f"{tenant_id}:{case_id}:{action}:{occurred_at}:{actor_id}:{target_queue or ''}:{ordinal}",
    ))


@dataclass(frozen=True, slots=True)
class ServiceReferralSourceEvent:
    """Minimal read-only projection supplied by the source port."""

    case_id: str
    case_version: int
    source_event_id: str
    action: str
    reason_code: str | None
    occurred_at: str
    evidence_asset_ids: tuple[str, ...] = ()
    restricted: bool = False
    target_queue: str | None = None
    source_event_id_origin: str = "m13_event_id"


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


def m13_staff_read_context(
    roles: frozenset[str] = frozenset({"service_supervisor"}),
) -> Callable[[Principal], ActorContext]:
    """Build an M13 ActorContext bound to the caller's tenant and actor ID."""
    fixed_roles = frozenset(roles)

    def _factory(actor: Principal) -> ActorContext:
        return ActorContext(
            tenant_id=str(actor.tenant_id),
            actor_id=str(actor.actor_id),
            roles=fixed_roles,
            principal_type="staff" if actor.actor_type == "human" else "service",
            purpose="internal_audit_referral",
        )

    return _factory


class M13ServiceCaseQueryAdapter:
    """Read-only adapter over M13's official ``ServiceCaseService.get_service_case``.

    Never inspects M13's repository, ``StoreState``, or private helpers.
    """

    def __init__(
        self,
        m13_service: Any,
        *,
        context_factory: Callable[[Principal], ActorContext] | None = None,
    ) -> None:
        self._m13_service = m13_service
        self._context_factory = context_factory

    def _build_context(self, actor: Principal) -> ActorContext:
        if self._context_factory is not None:
            ctx = self._context_factory(actor)
        else:
            ctx = ActorContext(
                tenant_id=str(actor.tenant_id),
                actor_id=str(actor.actor_id),
                roles=actor.roles,
                principal_type="staff" if actor.actor_type == "human" else "service",
                purpose="internal_audit_referral",
            )
        if ctx.tenant_id != str(actor.tenant_id):
            raise PlatformError(403, "AUDIT_TENANT_MISMATCH")
        return ctx

    def _fetch_case(self, actor: Principal, case_id: UUID, *, correlation_id: UUID) -> dict[str, Any]:
        ctx = self._build_context(actor)
        try:
            response = self._m13_service.get_service_case(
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
                retryable=error.retryable,
            ) from error
        data = getattr(response, "data", None)
        if not isinstance(data, dict) or not isinstance(data.get("context"), dict):
            raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
        return data

    def list_case_events(
        self,
        actor: Principal,
        case_id: UUID,
        *,
        correlation_id: UUID,
    ) -> tuple[ServiceReferralSourceEvent, ...]:
        data = self._fetch_case(actor, case_id, correlation_id=correlation_id)
        case_version = data.get("version")
        raw_case_id = data.get("id")
        if raw_case_id != str(case_id) or type(case_version) is not int or case_version < 1:
            raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
        events = data["context"].get("events")
        if not isinstance(events, list):
            raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
        handoff_asset_id = data.get("handoff_context_asset_id")
        seen_ordinals: dict[tuple[str, str, str, str | None], int] = {}
        results: list[ServiceReferralSourceEvent] = []
        for row in events:
            if not isinstance(row, dict):
                raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
            action = row.get("action")
            if action not in ELIGIBLE_ACTIONS:
                continue
            occurred_at = row.get("occurred_at")
            actor_id = str(row.get("actor_id") or "")
            raw_queue = row.get("target_queue")
            if not isinstance(occurred_at, str) or not occurred_at.strip():
                raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
            sig = (action, occurred_at, actor_id, raw_queue if isinstance(raw_queue, str) else None)
            ordinal = seen_ordinals.get(sig, 0)
            seen_ordinals[sig] = ordinal + 1

            raw_event_id = row.get("id")
            if raw_event_id is not None:
                source_event_id = str(_require_uuid(raw_event_id, status=502, code="AUDIT_SERVICE_SOURCE_INVALID"))
                origin = "m13_event_id"
            else:
                source_event_id = derive_m13_event_id(
                    actor.tenant_id, case_id, action, occurred_at, actor_id, sig[3], ordinal,
                )
                origin = "derived_query_shim"

            restricted = bool(row.get("restricted"))
            if restricted:
                # Never expose reason_code, evidence_asset_ids or target_queue for restricted matters.
                reason_code = None
                evidence_asset_ids: tuple[str, ...] = ()
                target_queue = None
            else:
                reason_code = row.get("reason_code")
                target_queue = sig[3]
                if "evidence_asset_ids" in row and isinstance(row["evidence_asset_ids"], list):
                    evidence_asset_ids = tuple(str(item) for item in row["evidence_asset_ids"])
                elif action == "escalated" and isinstance(handoff_asset_id, str) and handoff_asset_id.strip():
                    evidence_asset_ids = (handoff_asset_id.strip(),)
                else:
                    evidence_asset_ids = ()

            results.append(ServiceReferralSourceEvent(
                case_id=str(case_id),
                case_version=case_version,
                source_event_id=source_event_id,
                action=action,
                reason_code=reason_code,
                occurred_at=occurred_at,
                evidence_asset_ids=evidence_asset_ids,
                restricted=restricted,
                target_queue=target_queue,
                source_event_id_origin=origin,
            ))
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


def _require_nonblank(value: object, *, limit: int = 2000) -> str:
    if not isinstance(value, str):
        raise PlatformError(422, "AUDIT_INVALID_REQUEST")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > limit:
        raise PlatformError(422, "AUDIT_INVALID_REQUEST")
    return cleaned


def _normalize_timestamp(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PlatformError(422, "AUDIT_INVALID_REQUEST")
    raw = value.strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise PlatformError(422, "AUDIT_INVALID_REQUEST") from error
    if parsed.tzinfo is None:
        raise PlatformError(422, "AUDIT_INVALID_REQUEST")
    return wire_time(parsed.astimezone(UTC))


def _normalize_source_event(
    record: ServiceReferralSourceEvent,
    *,
    expected_case_id: UUID,
    expected_event_id: UUID,
) -> tuple[dict[str, Any], str]:
    if not isinstance(record, ServiceReferralSourceEvent):
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    actual_case_id = _require_uuid(record.case_id, status=502, code="AUDIT_SERVICE_SOURCE_INVALID")
    actual_event_id = _require_uuid(record.source_event_id, status=502, code="AUDIT_SERVICE_SOURCE_INVALID")
    if actual_case_id != expected_case_id or actual_event_id != expected_event_id:
        raise PlatformError(409, "AUDIT_SERVICE_SOURCE_MISMATCH")
    if type(record.case_version) is not int or record.case_version < 1:
        raise PlatformError(422, "AUDIT_INVALID_REQUEST")
    if record.action not in ELIGIBLE_ACTIONS:
        raise PlatformError(422, "AUDIT_INVALID_REQUEST")
    occurred_at = _normalize_timestamp(record.occurred_at)
    restricted = bool(record.restricted)

    if restricted:
        # Defense-in-depth redaction: never persist or echo restricted reason/evidence/notes.
        reason_code: str | None = None
        evidence_ids: list[str] = []
    else:
        reason_code = _require_nonblank(record.reason_code, limit=200)
        raw_assets = record.evidence_asset_ids
        if not isinstance(raw_assets, Sequence) or isinstance(raw_assets, (str, bytes)):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        normalized_assets = [str(_require_uuid(asset_id)) for asset_id in raw_assets]
        if len(normalized_assets) != len(set(normalized_assets)):
            raise PlatformError(422, "AUDIT_DUPLICATE_REFERENCE")
        evidence_ids = normalized_assets

    facts = {
        "case_id": str(expected_case_id),
        "case_version": record.case_version,
        "source_event_id": str(expected_event_id),
        "action": record.action,
        "reason_code": reason_code,
        "occurred_at": occurred_at,
        "evidence_asset_ids": evidence_ids,
        "restricted": restricted,
    }
    return facts, digest(facts)


def _sanitize_candidate(record: ServiceReferralSourceEvent) -> dict[str, Any]:
    if not isinstance(record, ServiceReferralSourceEvent):
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    if type(record.case_version) is not int or record.case_version < 1:
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    if record.action not in ELIGIBLE_ACTIONS:
        raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")
    restricted = bool(record.restricted)
    return {
        "case_id": str(_require_uuid(record.case_id, status=502, code="AUDIT_SERVICE_SOURCE_INVALID")),
        "case_version": record.case_version,
        "source_event_id": str(_require_uuid(record.source_event_id, status=502, code="AUDIT_SERVICE_SOURCE_INVALID")),
        "action": record.action,
        "occurred_at": _normalize_timestamp(record.occurred_at),
        "restricted": restricted,
        "reason_code": None if restricted else record.reason_code,
        "evidence_asset_ids": [] if restricted else [str(_require_uuid(a, status=502, code="AUDIT_SERVICE_SOURCE_INVALID")) for a in record.evidence_asset_ids],
        "target_queue": None if restricted else record.target_queue,
        "visibility": "restricted_neutral" if restricted else "standard",
        "source_event_id_origin": record.source_event_id_origin,
    }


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
    if isinstance(error, PlatformError):
        return error.status in {429, 503, 504} and error.retryable
    return False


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
        self.commands = {
            RECEIVE: self._handle_receive,
            ACCEPT: self._handle_accept,
            REJECT: self._handle_reject,
        }
        for name, handler in self.commands.items():
            self.bus.register(HandlerSpec(
                f"m14.{name}", REFERRAL, "M14", AUDITOR, handler,
            ))

    def _now(self) -> datetime:
        return self._clock() if self._clock is not None else utc_now()

    def _timestamp(self) -> str:
        return wire_time(self._now())

    def _load_source_event(
        self,
        actor: Principal,
        case_id: UUID,
        source_event_id: UUID,
        *,
        correlation_id: UUID,
    ) -> ServiceReferralSourceEvent:
        try:
            record = self.source.get_source_event(
                actor, case_id, source_event_id, correlation_id=correlation_id,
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
        if record is None:
            raise PlatformError(404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND")
        return record

    def _view(
        self,
        record: dict[str, Any],
        actor: Principal,
        *,
        prefetched_plan: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw_source = dict(record["source"])
        restricted = bool(raw_source.get("restricted"))
        if restricted:
            source_view = {
                "case_id": raw_source["case_id"],
                "case_version": raw_source["case_version"],
                "source_event_id": raw_source["source_event_id"],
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
                "source_event_id": raw_source["source_event_id"],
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

        decision_view = dict(record["decision"]) if record.get("decision") is not None else None
        history_view = [dict(entry) for entry in record.get("history", ())]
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

        source_record = self._load_source_event(actor, case_uuid, event_uuid, correlation_id=corr)
        source_facts, fingerprint = _normalize_source_event(
            source_record, expected_case_id=case_uuid, expected_event_id=event_uuid,
        )

        referral_id = referral_id_for(actor.tenant_id, event_uuid)
        cmd = Command(
            f"m14.{RECEIVE}",
            REFERRAL,
            referral_id,
            0,
            key,
            {"source": source_facts, "source_fingerprint": fingerprint},
            corr,
        )

        with self._intake_lock:
            existing = self.store.aggregate(actor.tenant_id, REFERRAL, referral_id)
            if existing is not None:
                if existing.state.get("source_fingerprint") != fingerprint:
                    raise PlatformError(
                        409,
                        "AUDIT_REFERRAL_PAYLOAD_CONFLICT",
                        "同一租戶與來源事件鍵已存在不同內容的轉介紀錄。",
                    )
                try:
                    return self.bus.execute(cmd, actor)
                except PlatformError as error:
                    if error.status == 412 and error.code == "STALE_AGGREGATE_VERSION":
                        # Same (tenant_id, source_event_id) and identical source facts sent with
                        # a new idempotency key or another auditor: return the existing referral.
                        return CommandResult(
                            referral_id,
                            existing.version,
                            {"referral": self._view(existing.state, actor)},
                            (),
                            True,
                        )
                    raise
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

    def _handle_receive(self, state: Any, cmd: Command, actor: Principal) -> HandlerResult:
        _require_auditor(actor)
        if state is not None:
            raise PlatformError(409, "AUDIT_REFERRAL_EXISTS")
        body = dict(cmd.payload)
        if not _RECEIVE_SCHEMA.is_valid(body):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        source = body["source"]
        if digest(source) != body["source_fingerprint"]:
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        case_uuid = _require_uuid(source["case_id"])
        event_uuid = _require_uuid(source["source_event_id"])
        expected_id = referral_id_for(actor.tenant_id, event_uuid)
        if cmd.aggregate_id != expected_id:
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        # Reuse full source validation and restricted redaction even on direct CommandBus calls.
        raw_assets = source["evidence_asset_ids"]
        if not isinstance(raw_assets, Sequence) or isinstance(raw_assets, (str, bytes)):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        candidate = ServiceReferralSourceEvent(
            case_id=str(case_uuid),
            case_version=source["case_version"],
            source_event_id=str(event_uuid),
            action=source["action"],
            reason_code=source["reason_code"],
            occurred_at=source["occurred_at"],
            evidence_asset_ids=tuple(raw_assets),
            restricted=bool(source["restricted"]),
        )
        stored_source, stored_fingerprint = _normalize_source_event(
            candidate, expected_case_id=case_uuid, expected_event_id=event_uuid,
        )
        at = self._timestamp()
        record = {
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
        # No outbox event emitted until audit.service_referral_changed is registered in events/registry.json.
        return HandlerResult(
            record,
            (),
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
            (),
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
            (),
            {"referral": self._view(updated, actor)},
            classification="internal",
            changed_fields=(AUDIT_REJECTED,),
        )

    # ---- read-only queries -------------------------------------------------

    def _tenant_referral_states(self, tenant_id: UUID) -> list[dict[str, Any]]:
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
        if state is not None and state not in REFERRAL_STATES:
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
            events = self.source.list_case_events(actor, case_uuid, correlation_id=corr)
        except Exception as error:
            if not _is_source_unavailable(error):
                raise
            return {
                "case_id": str(case_uuid),
                "source_status": "pending_verification",
                "no_finding_confirmed": False,
                "candidates": None,
                "error_code": "AUDIT_SERVICE_SOURCE_UNAVAILABLE",
                "retryable": True,
                "referrals": existing,
                "policy_status": POLICY_STATUS,
                "policy": dict(POLICY_METADATA),
            }
        return {
            "case_id": str(case_uuid),
            "source_status": "available",
            "no_finding_confirmed": False,
            "candidates": [_sanitize_candidate(item) for item in events],
            "error_code": None,
            "retryable": False,
            "referrals": existing,
            "policy_status": POLICY_STATUS,
            "policy": dict(POLICY_METADATA),
        }
