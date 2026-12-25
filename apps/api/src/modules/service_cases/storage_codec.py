"""JSON-safe encode/decode for the M13 values PostgresRepository stores as jsonb.

Every pair round-trips to an identical dataclass. Decimal amounts are
exchanged as exact-digit strings (``format(value, "f")``/``Decimal(text)``),
never float, so UC-14 money is never rounded by a JSON number parser.
datetimes are exchanged as explicit UTC, microsecond-precision RFC3339 text
and rejected if they arrive without a timezone. Every encoded blob carries a
``schema_version``; decoding a value this module does not recognize raises
``UnsupportedStorageVersion`` instead of guessing a compatible shape.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from .annual_review import AnnualReview, AnnualReviewObligation, ReviewStep
from .activities import ActivityParticipant, AttendanceRevision
from .domain import (
    ConflictError,
    DependencyUnavailableError,
    DomainError,
    ForbiddenError,
    NotFoundError,
    PreconditionRequiredError,
    ResearchRequest,
    StaleVersionError,
    UnauthorizedError,
    ValidationError,
)
from .fulfillment import FulfillmentRef
from .ports import ActivityCost, AllocationWeight, FinanceCosts, LaborRate

SCHEMA_VERSION = "1"


class UnsupportedStorageVersion(DependencyUnavailableError):
    code = "storage_schema_unsupported"


def encode_time(value: datetime) -> str:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("value must be a timezone-aware datetime")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def decode_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError) as exc:
        raise ValueError("stored time is not a valid RFC3339 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError("stored time is missing a timezone")
    return parsed.astimezone(timezone.utc)


def encode_decimal(value: Decimal | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("value must be a finite Decimal")
    return format(value, "f")


def decode_decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("stored amount is not a valid decimal") from exc


def encode_labor_rate(rate: LaborRate) -> dict[str, Any]:
    return {
        "source_id": rate.source_id, "version": rate.version, "actor_id": rate.actor_id,
        "valid_from": encode_time(rate.valid_from), "valid_until": encode_time(rate.valid_until),
        "per_minute": encode_decimal(rate.per_minute), "approved": rate.approved,
    }


def decode_labor_rate(data: dict[str, Any]) -> LaborRate:
    return LaborRate(
        source_id=data["source_id"], version=data["version"], actor_id=data["actor_id"],
        valid_from=decode_time(data["valid_from"]), valid_until=decode_time(data["valid_until"]),
        per_minute=decode_decimal(data["per_minute"]), approved=data["approved"],
    )


def encode_allocation_weight(weight: AllocationWeight) -> dict[str, Any]:
    return {"fulfillment_id": weight.fulfillment_id, "version": weight.version, "weight": weight.weight}


def decode_allocation_weight(data: dict[str, Any]) -> AllocationWeight:
    return AllocationWeight(fulfillment_id=data["fulfillment_id"], version=data["version"], weight=data["weight"])


def encode_activity_cost(pool: ActivityCost) -> dict[str, Any]:
    return {
        "activity_id": pool.activity_id, "source_id": pool.source_id, "version": pool.version,
        "policy_version": pool.policy_version, "amount": encode_decimal(pool.amount),
        "weights": [encode_allocation_weight(weight) for weight in pool.weights],
        "share_labor": pool.share_labor, "approved": pool.approved,
        "budget": encode_decimal(pool.budget), "estimate": encode_decimal(pool.estimate),
    }


def decode_activity_cost(data: dict[str, Any]) -> ActivityCost:
    return ActivityCost(
        activity_id=data["activity_id"], source_id=data["source_id"], version=data["version"],
        policy_version=data["policy_version"], amount=decode_decimal(data["amount"]),
        weights=tuple(decode_allocation_weight(weight) for weight in data["weights"]),
        share_labor=data["share_labor"], approved=data["approved"],
        budget=decode_decimal(data.get("budget")), estimate=decode_decimal(data.get("estimate")),
    )


def encode_finance_costs(facts: FinanceCosts) -> dict[str, Any]:
    """Encode one UC-14 cost snapshot. Every amount is an exact decimal string."""
    return {
        "schema_version": SCHEMA_VERSION, "tenant_id": facts.tenant_id, "version": facts.version,
        "targets": [
            {
                "fulfillment_id": target.fulfillment_id, "version": target.version,
                "contract_service_id": target.contract_service_id, "actor_id": target.actor_id,
                "occurred_at": encode_time(target.occurred_at),
            }
            for target in facts.targets
        ],
        "currency": facts.currency,
        "rates": [encode_labor_rate(rate) for rate in facts.rates],
        "activities": [encode_activity_cost(pool) for pool in facts.activities],
        "complete": facts.complete,
    }


def decode_finance_costs(data: dict[str, Any]) -> FinanceCosts:
    if data.get("schema_version") != SCHEMA_VERSION:
        raise UnsupportedStorageVersion(f"unsupported cost snapshot schema_version {data.get('schema_version')!r}")
    return FinanceCosts(
        tenant_id=data["tenant_id"], version=data["version"],
        targets=tuple(
            FulfillmentRef(
                target["fulfillment_id"], target["version"], target["contract_service_id"],
                target["actor_id"], decode_time(target["occurred_at"]),
            )
            for target in data["targets"]
        ),
        currency=data["currency"], rates=tuple(decode_labor_rate(rate) for rate in data["rates"]),
        activities=tuple(decode_activity_cost(pool) for pool in data["activities"]), complete=data["complete"],
    )


def encode_review_step(step: ReviewStep) -> dict[str, Any]:
    return {
        "action": step.action, "actor_id": step.actor_id, "recorded_at": encode_time(step.recorded_at),
        "assignee_id": step.assignee_id,
        "appointment_at": encode_time(step.appointment_at) if step.appointment_at else None,
        "reason": step.reason, "notice_id": step.notice_id, "fulfillment_id": step.fulfillment_id,
    }


def decode_review_step(data: dict[str, Any]) -> ReviewStep:
    return ReviewStep(
        action=data["action"], actor_id=data["actor_id"], recorded_at=decode_time(data["recorded_at"]),
        assignee_id=data["assignee_id"],
        appointment_at=decode_time(data["appointment_at"]) if data["appointment_at"] else None,
        reason=data["reason"], notice_id=data["notice_id"], fulfillment_id=data["fulfillment_id"],
    )


def encode_obligation(obligation: AnnualReviewObligation) -> dict[str, Any]:
    return {
        "tenant_id": obligation.tenant_id, "contract_id": obligation.contract_id,
        "obligation_id": obligation.obligation_id, "cycle_id": obligation.cycle_id, "version": obligation.version,
        "customer_id": obligation.customer_id, "contract_service_id": obligation.contract_service_id,
        "entitlement_id": obligation.entitlement_id, "valid_from": encode_time(obligation.valid_from),
        "valid_until": encode_time(obligation.valid_until), "due_at": encode_time(obligation.due_at),
        "correction_reason": obligation.correction_reason,
    }


def decode_obligation(data: dict[str, Any]) -> AnnualReviewObligation:
    return AnnualReviewObligation(
        tenant_id=data["tenant_id"], contract_id=data["contract_id"], obligation_id=data["obligation_id"],
        cycle_id=data["cycle_id"], version=data["version"], customer_id=data["customer_id"],
        contract_service_id=data["contract_service_id"], entitlement_id=data["entitlement_id"],
        valid_from=decode_time(data["valid_from"]), valid_until=decode_time(data["valid_until"]),
        due_at=decode_time(data["due_at"]), correction_reason=data["correction_reason"],
    )


def encode_annual_review(review: AnnualReview | None) -> dict[str, Any] | None:
    if review is None:
        return None
    return {
        "schema_version": SCHEMA_VERSION,
        "original": encode_obligation(review.original), "event_id": review.event_id,
        "history": [encode_review_step(step) for step in review.history],
        "corrections": [[event_id, encode_obligation(obligation)] for event_id, obligation in review.corrections],
    }


def decode_annual_review(data: dict[str, Any] | None) -> AnnualReview | None:
    if data is None:
        return None
    if data.get("schema_version") != SCHEMA_VERSION:
        raise UnsupportedStorageVersion(f"unsupported annual review schema_version {data.get('schema_version')!r}")
    return AnnualReview(
        original=decode_obligation(data["original"]), event_id=data["event_id"],
        history=[decode_review_step(step) for step in data["history"]],
        corrections=[(event_id, decode_obligation(obligation)) for event_id, obligation in data["corrections"]],
    )


def encode_research_request(request: ResearchRequest | None) -> dict[str, Any] | None:
    if request is None:
        return None
    return {
        "schema_version": SCHEMA_VERSION, "question": request.question, "scope": request.scope,
        "requested_by": request.requested_by, "requested_at": encode_time(request.requested_at),
        "previous_publication_id": request.previous_publication_id, "publication_id": request.publication_id,
        "answered_at": encode_time(request.answered_at) if request.answered_at else None,
    }


def decode_research_request(data: dict[str, Any] | None) -> ResearchRequest | None:
    if data is None:
        return None
    if data.get("schema_version") != SCHEMA_VERSION:
        raise UnsupportedStorageVersion(f"unsupported research request schema_version {data.get('schema_version')!r}")
    return ResearchRequest(
        question=data["question"], scope=data["scope"], requested_by=data["requested_by"],
        requested_at=decode_time(data["requested_at"]), previous_publication_id=data["previous_publication_id"],
        publication_id=data["publication_id"],
        answered_at=decode_time(data["answered_at"]) if data["answered_at"] else None,
    )


def encode_participants(rows: list[ActivityParticipant]) -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "participants": [
        {
            "customer_id": row.customer_id, "contract_id": row.contract_id,
            "contract_service_id": row.contract_service_id, "entitlement_id": row.entitlement_id,
            "revisions": [
                {
                    "attendance": step.attendance, "follow_up": step.follow_up, "reason": step.reason,
                    "evidence_asset_id": step.evidence_asset_id, "contact_consent_id": step.contact_consent_id,
                    "recorded_by": step.recorded_by, "recorded_at": encode_time(step.recorded_at),
                }
                for step in row.revisions
            ],
        }
        for row in rows
    ]}


def decode_participants(data: dict[str, Any]) -> list[ActivityParticipant]:
    if data.get("schema_version") != SCHEMA_VERSION:
        raise UnsupportedStorageVersion(f"unsupported participants schema_version {data.get('schema_version')!r}")
    return [
        ActivityParticipant(
            row["customer_id"], row["contract_id"], row["contract_service_id"], row["entitlement_id"],
            [AttendanceRevision(**{**step, "recorded_at": decode_time(step["recorded_at"])}) for step in row["revisions"]],
        )
        for row in data["participants"]
    ]


_ERROR_TYPES: dict[str, type[DomainError]] = {
    cls.__name__: cls for cls in (
        ValidationError, UnauthorizedError, ForbiddenError, NotFoundError,
        ConflictError, StaleVersionError, PreconditionRequiredError, DependencyUnavailableError,
    )
}


def encode_error(error: DomainError | None) -> dict[str, Any] | None:
    """Encode an ``_Outcome.error`` captured by an idempotent command, never a raised-and-propagated one."""
    if error is None:
        return None
    return {
        "type": type(error).__name__, "code": error.code, "detail": error.detail,
        "current_version": error.current_version, "field_name": error.field_name,
    }


def decode_error(data: dict[str, Any] | None) -> DomainError | None:
    if data is None:
        return None
    cls = _ERROR_TYPES.get(data.get("type"))
    if cls is None:
        raise UnsupportedStorageVersion(f"unsupported idempotency error type {data.get('type')!r}")
    return cls(data["detail"], code=data["code"], current_version=data["current_version"], field_name=data["field_name"])
