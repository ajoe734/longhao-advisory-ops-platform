"""S02.2: what an approval, a pause or a reopening must state before it can commit.

Parsing refuses unknown content. The ``*_details`` functions check it against the
facts read inside the command and return the evidence stored with the review.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from modules.pantheon_intake.domain import ConflictError, StaleVersionError, ValidationError

from .domain import CatalogReview, PortfolioCatalogRecord, wire_time
from .listing import DEFAULT_PAUSE_SCOPE
from .resume_readiness import reopening_reviews
from .revisions import DESCRIPTION, MATERIAL

# What each decision may fix besides its reason. Anything else is refused, not ignored.
DECISION_FIELDS = {
    "research_verified": frozenset({"change_classification"}),
    "compliance_approved": frozenset({
        "effective_at", "treatment_plan", "service_impact_sha256", "resume_scope", "resumed_service_refs",
        "excluded_service_refs",
    }),
    "pause": frozenset({"pause_scope", "service_impact_sha256"}),
}
NEW_SUBSCRIPTION_LIMITS = frozenset({"pause", "stop"})
EXISTING_SERVICE_HANDLING = frozenset({"keep_active", "manual_review", "stop_new_advice"})
APPLICATION_HANDLING = frozenset({"reassess", "hold"})
EXCLUSION_REASONS = frozenset({"contract_terminated", "member_unsubscribed", "pending_individual_review"})


def bounded_text(value: Any, field_name: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValidationError(f"{field_name} must contain 1 to {limit} characters", field_name=field_name)
    return value.strip()


def _one_of(value: Any, allowed: frozenset[str], field_name: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ValidationError(f"{field_name} must be one of {', '.join(sorted(allowed))}", field_name=field_name)
    return value


def _object(value: Any, field_name: str, required: set[str], optional: set[str] = frozenset()) -> dict[str, Any]:
    if not isinstance(value, dict) or not required <= set(value) or set(value) - required - optional:
        raise ValidationError(f"{field_name} must contain {', '.join(sorted(required))}", field_name=field_name)
    return value


def _service_ref(value: Any, field_name: str) -> str:
    try:
        parsed = UUID(value) if isinstance(value, str) else None
    except ValueError:
        parsed = None
    if parsed is None or not parsed.int:
        raise ValidationError(f"{field_name} must be a non-nil UUID", field_name=field_name)
    return str(parsed)


# ---- resume scope, shared by the resume command and by an approval that ends a pause


def parse_resume_scope(raw_scope: Any) -> dict[str, Any]:
    if not isinstance(raw_scope, dict) or set(raw_scope) != {"new_subscriptions", "existing_services", "replay_stale_signals"}:
        raise ValidationError(
            "resume_scope must contain new_subscriptions, existing_services and replay_stale_signals",
            field_name="resume_scope",
        )
    new_subscriptions = _one_of(
        raw_scope["new_subscriptions"], frozenset({"resume", "keep_paused"}), "resume_scope.new_subscriptions",
    )
    existing_services = _one_of(
        raw_scope["existing_services"], frozenset({"resume_verified", "keep_paused"}), "resume_scope.existing_services",
    )
    if type(raw_scope["replay_stale_signals"]) is not bool:
        raise ValidationError(
            "resume_scope.replay_stale_signals must be boolean", field_name="resume_scope.replay_stale_signals",
        )
    if raw_scope["replay_stale_signals"]:
        raise ValidationError(
            "stale signals must not be replayed on resume",
            code="catalog_stale_signal_replay_forbidden", field_name="resume_scope.replay_stale_signals",
        )
    return {"new_subscriptions": new_subscriptions, "existing_services": existing_services, "replay_stale_signals": False}


def parse_service_refs(body: dict[str, Any]) -> tuple[list[str], list[dict[str, str]]]:
    raw_resumed = body.get("resumed_service_refs")
    if raw_resumed is None:
        raw_resumed = []
    if not isinstance(raw_resumed, list):
        raise ValidationError("resumed_service_refs must be a list", field_name="resumed_service_refs")
    resumed = [_service_ref(ref, f"resumed_service_refs[{idx}]") for idx, ref in enumerate(raw_resumed)]
    if len(set(resumed)) != len(resumed):
        raise ValidationError("resumed_service_refs must not contain duplicates", field_name="resumed_service_refs")
    raw_excluded = body.get("excluded_service_refs")
    if raw_excluded is None:
        raw_excluded = []
    if not isinstance(raw_excluded, list):
        raise ValidationError("excluded_service_refs must be a list", field_name="excluded_service_refs")
    excluded: dict[str, str] = {}
    for idx, item in enumerate(raw_excluded):
        name = f"excluded_service_refs[{idx}]"
        if not isinstance(item, dict) or set(item) != {"service_ref", "reason"}:
            raise ValidationError("each excluded_service_refs entry must contain service_ref and reason", field_name=name)
        service_ref = _service_ref(item["service_ref"], f"{name}.service_ref")
        reason = _one_of(item["reason"], EXCLUSION_REASONS, f"{name}.reason")
        if service_ref in excluded:
            raise ValidationError(
                "excluded_service_refs must not contain duplicate service_ref values", field_name="excluded_service_refs",
            )
        excluded[service_ref] = reason
    if set(resumed) & set(excluded):
        raise ValidationError(
            "resumed_service_refs and excluded_service_refs must not overlap", field_name="resumed_service_refs",
        )
    return sorted(resumed), [{"service_ref": ref, "reason": excluded[ref]} for ref in sorted(excluded)]


def resolve_resume_scope(
    restored_state: str, service_impact: dict[str, Any], scope: dict[str, Any], resumed_refs: list[str],
    excluded_entries: list[dict[str, str]],
) -> dict[str, Any]:
    if restored_state != "approved" and (
        scope["new_subscriptions"] != "keep_paused" or scope["existing_services"] != "keep_paused"
    ):
        raise ConflictError(
            "unapproved revision cannot open subscriptions or resume active services",
            code="catalog_unapproved_scope_forbidden",
        )
    if restored_state == "approved" and scope["new_subscriptions"] == "keep_paused":
        # ``approved`` publishes the listing. No stored fact could keep it closed to new subscriptions.
        raise ConflictError(
            "an approved listing cannot be restored while new subscriptions stay paused",
            code="catalog_resume_scope_unsupported",
        )
    active_ids = {item["id"] for item in service_impact["active_services"]["items"]}
    application_ids = [item["id"] for item in service_impact["pending_applications"]["items"]]
    ended = {item["id"]: item["reason"] for item in service_impact["non_resumable_services"]["items"]}
    excluded = {item["service_ref"]: item["reason"] for item in excluded_entries}
    if scope["existing_services"] == "keep_paused" and resumed_refs:
        raise ValidationError(
            "resumed_service_refs must be empty when existing_services is keep_paused", field_name="resumed_service_refs",
        )
    if scope["existing_services"] == "resume_verified":
        if any(ref not in active_ids for ref in resumed_refs):
            raise ConflictError(
                "resumed_service_refs contains a service outside the verified active set",
                code="catalog_resume_scope_invalid",
            )
        if active_ids - (set(resumed_refs) | set(excluded)):
            raise ConflictError(
                "every verified active service must be resumed or explicitly excluded",
                code="catalog_resume_scope_incomplete",
            )
    if any(ref in ended and ended[ref] != reason for ref, reason in excluded.items()):
        raise ConflictError(
            "an exclusion reason contradicts the recorded end of that service", code="catalog_resume_scope_invalid",
        )
    known = {*active_ids, *application_ids, *ended}
    return {
        "resumed_service_refs": list(resumed_refs),
        # Ended services are listed even when nobody excluded them by hand.
        "non_resumable_services": [
            {"service_ref": ref, "reason": reason, "resumable": False, "in_service_impact": ref in known}
            for ref, reason in sorted({**ended, **excluded}.items())
        ],
        "deferred_application_refs": [ref for ref in application_ids if ref not in excluded],
        "withheld_delivery_refs": [item["id"] for item in service_impact["pending_deliveries"]["items"]],
    }


# ---- review decisions


def parse_decision(action: str, body: dict[str, Any], sha256: Any) -> dict[str, Any]:
    digest = body.get("service_impact_sha256")
    if digest is not None and (not isinstance(digest, str) or not sha256.match(digest)):
        raise ValidationError("service_impact_sha256 must be a lowercase SHA-256 hex string", field_name="service_impact_sha256")
    decision: dict[str, Any] = {
        "service_impact_sha256": digest, "effective_at": body.get("effective_at"), "treatment_plan": None,
        "resume_scope": None, "resumed": [], "excluded": [], "pause_scope": None, "change_classification": None,
    }
    if body.get("change_classification") is not None:
        decision["change_classification"] = _one_of(
            body["change_classification"], frozenset({DESCRIPTION, MATERIAL}), "change_classification",
        )
    if body.get("treatment_plan") is not None:
        plan = _object(body["treatment_plan"], "treatment_plan", {
            "existing_services", "pending_applications", "contract_basis_ref", "notification_plan_ref",
        })
        decision["treatment_plan"] = {
            "existing_services": _one_of(
                plan["existing_services"], EXISTING_SERVICE_HANDLING, "treatment_plan.existing_services"),
            "pending_applications": _one_of(
                plan["pending_applications"], APPLICATION_HANDLING, "treatment_plan.pending_applications"),
            "contract_basis_ref": bounded_text(plan["contract_basis_ref"], "treatment_plan.contract_basis_ref", 500),
            "notification_plan_ref": bounded_text(
                plan["notification_plan_ref"], "treatment_plan.notification_plan_ref", 500),
        }
    if body.get("resume_scope") is not None:
        decision["resume_scope"] = parse_resume_scope(body["resume_scope"])
        if digest is None:
            raise ValidationError("a resume scope needs the service impact it was based on", field_name="service_impact_sha256")
    decision["resumed"], decision["excluded"] = parse_service_refs(body)
    if (decision["resumed"] or decision["excluded"]) and decision["resume_scope"] is None:
        raise ValidationError("service references need a resume_scope", field_name="resume_scope")
    if body.get("pause_scope") is not None:
        scope = _object(
            body["pause_scope"], "pause_scope", {"new_subscriptions", "existing_services"},
            {"follow_up_owner", "contract_basis_ref", "notification_plan_ref"},
        )
        existing = _one_of(scope["existing_services"], EXISTING_SERVICE_HANDLING, "pause_scope.existing_services")
        parsed = {
            "new_subscriptions": _one_of(
                scope["new_subscriptions"], NEW_SUBSCRIPTION_LIMITS, "pause_scope.new_subscriptions"),
            "existing_services": existing,
        }
        for name, limit in (("follow_up_owner", 120), ("contract_basis_ref", 500), ("notification_plan_ref", 500)):
            # Stopping advice under a live contract must not be a silent change of plan.
            needed = existing == "stop_new_advice" and name != "follow_up_owner"
            if scope.get(name) is not None or needed:
                parsed[name] = bounded_text(scope.get(name), f"pause_scope.{name}", limit)
        decision["pause_scope"] = parsed
    return decision


def _verified(impact: dict[str, Any] | None, digest: str | None, current_version: int) -> dict[str, Any] | None:
    if impact is None:
        return None
    if impact["status"] != "known":
        raise ConflictError("affected services cannot be confirmed right now", code="catalog_service_impact_unknown")
    if digest is not None and digest != impact["preview_sha256"]:
        raise StaleVersionError("service impact must be checked again", current_version=current_version)
    return impact


def _refs(impact: dict[str, Any] | None, group: str) -> list[str] | None:
    return None if impact is None else [item["id"] for item in impact[group]["items"]]


def approval_details(
    decision: dict[str, Any], classification: str | None, impact: dict[str, Any] | None, now: datetime, *,
    current_version: int, scheduled_start: datetime | None,
) -> dict[str, Any]:
    stated = decision["effective_at"]
    effective_at = now
    if stated is not None:
        try:
            effective_at = datetime.fromisoformat(stated.replace("Z", "+00:00"))
        except (AttributeError, ValueError) as exc:
            raise ValidationError("effective_at must be an RFC3339 timestamp", field_name="effective_at") from exc
        if effective_at.tzinfo is None:
            raise ValidationError("effective_at must include an offset", field_name="effective_at")
        if effective_at < now:
            raise ValidationError(
                "effective_at must not be backdated", code="catalog_effective_at_in_past", field_name="effective_at",
            )
    # A successor inherits its predecessor's service decision at its own start.
    # Starting earlier would skip a scheduled reassessment or reopening.
    if scheduled_start is not None and effective_at < scheduled_start:
        raise ConflictError(
            f"effective_at cannot precede the scheduled approval at {wire_time(scheduled_start)}",
            code="catalog_effective_at_before_scheduled", field_name="effective_at",
        )
    details: dict[str, Any] = {"effective_at": wire_time(effective_at)}
    plan = decision["treatment_plan"]
    if classification != MATERIAL:
        if plan is not None:
            raise ValidationError("a treatment plan belongs to a material change", field_name="treatment_plan")
        _verified(impact, decision["service_impact_sha256"], current_version)
        return details
    impact = _verified(impact, decision["service_impact_sha256"], current_version)
    affected = sum(impact[group]["count"] for group in ("active_services", "pending_applications", "pending_deliveries"))
    if not affected:
        return details
    if plan is None or decision["service_impact_sha256"] is None:
        raise ConflictError(
            f"{affected} affected services or applications have no approved treatment plan",
            code="catalog_treatment_plan_required",
        )
    return {
        **details, "treatment_plan": plan, "service_impact_sha256": impact["preview_sha256"],
        "affected_service_refs": _refs(impact, "active_services"),
        "affected_application_refs": _refs(impact, "pending_applications"),
        "pending_delivery_refs": _refs(impact, "pending_deliveries"),
    }


def require_reopening_reviews(
    paused: PortfolioCatalogRecord, successor: PortfolioCatalogRecord,
) -> tuple[CatalogReview, CatalogReview]:
    reviews = reopening_reviews(paused, successor)
    if reviews is None:
        raise ConflictError(
            "a research supervisor must verify this revision after the pause",
            code="catalog_resume_conditions_unmet",
        )
    return reviews


def reopening_scope(
    decision: dict[str, Any], reviews: tuple[CatalogReview, CatalogReview], impact: dict[str, Any] | None,
) -> dict[str, Any]:
    """Approving a newer revision ends the pause of the old one, so it must say what reopens.

    New sales reopen with the approval. Existing services stay as the pause left
    them unless the approver names the verified ones.
    """
    pause, research = reviews
    retained = ((pause.details or {}).get("pause_scope") or DEFAULT_PAUSE_SCOPE)["existing_services"]
    base = {
        "pause_review_id": pause.id, "research_review_id": research.id, "retained_existing_services": retained,
        "service_impact_sha256": decision["service_impact_sha256"], "replay_stale_signals": False,
    }
    if decision["resume_scope"] is None:
        return {
            **base,
            "resume_scope": {"new_subscriptions": "resume", "existing_services": "keep_paused", "replay_stale_signals": False},
            "resumed_service_refs": [],
            "non_resumable_services": [
                {"service_ref": item["id"], "reason": item["reason"], "resumable": False, "in_service_impact": True}
                for item in (impact["non_resumable_services"]["items"] if impact else [])
            ],
            "deferred_application_refs": _refs(impact, "pending_applications") or [],
            "withheld_delivery_refs": _refs(impact, "pending_deliveries") or [],
        }
    return {
        **base, "resume_scope": decision["resume_scope"],
        **resolve_resume_scope("approved", impact, decision["resume_scope"], decision["resumed"], decision["excluded"]),
    }


def pause_details(
    decision: dict[str, Any], impact: dict[str, Any] | None, actor_id: str, *, current_version: int,
) -> dict[str, Any]:
    impact = _verified(impact, decision["service_impact_sha256"], current_version)
    scope = decision["pause_scope"] or DEFAULT_PAUSE_SCOPE
    return {
        "pause_scope": {name: scope[name] for name in ("new_subscriptions", "existing_services")},
        "follow_up_owner": scope.get("follow_up_owner", actor_id),
        **{name: scope[name] for name in ("contract_basis_ref", "notification_plan_ref") if name in scope},
        # An emergency pause may precede the audience check. Null says it was not checked.
        "service_impact_sha256": decision["service_impact_sha256"],
        "affected_service_refs": _refs(impact, "active_services"),
        "affected_application_refs": _refs(impact, "pending_applications"),
        "pending_delivery_refs": _refs(impact, "pending_deliveries"),
    }


def classification_details(decision: dict[str, Any], classification: str | None) -> dict[str, Any] | None:
    stated = decision["change_classification"]
    if stated is None:
        return None
    if classification is None:
        raise ValidationError("a new model has no earlier version to classify against", field_name="change_classification")
    if classification == MATERIAL and stated != MATERIAL:
        raise ConflictError(
            "recorded risk or contract fields changed; this cannot be treated as a text correction",
            code="catalog_change_classification_understated",
        )
    return {"change_classification": stated}
