"""Read-only UC-02-C step 4 projection: what still blocks a paused listing.

It judges facts the service already selected. It never resumes a listing, and
a satisfied condition is review evidence, not permission to resume.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from .domain import CatalogReview, PortfolioCatalogRecord, wire_time


_ROLE_REVIEWS = (
    ("product_review", "product_operator", "product_verified"),
    ("research_review", "research_supervisor", "research_verified"),
    ("compliance_review", "compliance_reviewer", "compliance_approved"),
)
_QUARANTINED = "latest_source_quarantined"


def _source(record: PortfolioCatalogRecord) -> dict[str, Any]:
    return {
        "record_id": record.id, "version": record.version, "snapshot_version": record.snapshot_version,
        "source_snapshot_sha256": record.source_snapshot_sha256, "listing_state": record.state,
        "received_at": wire_time(record.received_at), "integrity_codes": list(record.integrity_codes),
    }


def _last_review(record: PortfolioCatalogRecord, action: str) -> CatalogReview | None:
    return next((review for review in reversed(record.reviews) if review.action == action), None)


def _after_pause(moment: datetime, pause: CatalogReview | None) -> bool:
    return pause is not None and moment > pause.decided_at


def reopening_reviews(
    paused: PortfolioCatalogRecord, successor: PortfolioCatalogRecord,
) -> tuple[CatalogReview, CatalogReview] | None:
    """Research must cover this exact successor and follow the active pause."""
    pause = _last_review(paused, "pause")
    research = _last_review(successor, "research_verified")
    if not pause or not research or research.role != "research_supervisor" or not _after_pause(research.decided_at, pause):
        return None
    return pause, research


def project_resume_readiness(
    paused: PortfolioCatalogRecord, approval: PortfolioCatalogRecord | None,
    latest_usable: PortfolioCatalogRecord, quarantined: PortfolioCatalogRecord | None,
    service_impact: dict[str, Any], *,
    source_order: Callable[[PortfolioCatalogRecord], Any],
) -> dict[str, Any]:
    """Judge each condition as satisfied, unmet or unknown.

    ``quarantined`` is the same unresolved source that blocks listing approval.
    A late older receipt blocks recovery without replacing a newer usable case.
    """
    pause = _last_review(paused, "pause")

    newer = source_order(latest_usable) > source_order(paused)
    candidate = latest_usable
    if quarantined and (not newer or source_order(quarantined) > source_order(latest_usable)):
        candidate = quarantined
    conditions: list[dict[str, Any]] = []

    def add(
        name: str, status: str, reason: str | None, source: PortfolioCatalogRecord, *,
        role: str | None = None, review: CatalogReview | None = None, **details: Any,
    ) -> None:
        conditions.append({
            "condition": name, "status": status, "reason": reason, "source": _source(source),
            "review": review.to_api() if review else None,
            "pending_role": None if status == "satisfied" else role, "details": details,
        })

    # No stored fact says that the original restriction was lifted.
    add(
        "pause_release", "unknown", "release_not_recorded" if pause else "pause_evidence_missing", paused, review=pause,
        paused_at=wire_time(pause.decided_at) if pause else None, pause_reason_code=pause.reason_code if pause else None,
    )

    if approval is None:
        add("current_approval", "unmet", "never_approved", paused, role="compliance_reviewer")
    else:
        reason = _QUARANTINED if candidate.integrity_codes else "newer_source_revision" if newer else None
        add(
            "current_approval", "unmet" if reason else "satisfied", reason, approval, role="compliance_reviewer",
            review=_last_review(approval, "compliance_approved"),
        )

    if quarantined:
        add("source_recovery", "unmet", _QUARANTINED, quarantined, role="product_operator")
    elif _after_pause(latest_usable.received_at, pause):
        add("source_recovery", "satisfied", None, latest_usable)
    else:
        add("source_recovery", "unknown", "no_source_after_pause", latest_usable, role="product_operator")

    reviews: dict[str, CatalogReview] = {}
    refused: dict[str, tuple[str, CatalogReview | None]] = {}
    for _, _, action in _ROLE_REVIEWS:
        review = _last_review(candidate, action)
        if candidate.integrity_codes:
            refused[action] = (_QUARANTINED, None)
        elif candidate is not paused and candidate.state in {"changes_requested", "paused"}:
            # Returned or stopped itself; its earlier reviews no longer count.
            refused[action] = (f"revision_{candidate.state}", review)
        elif review is None:
            refused[action] = ("no_review_after_pause", None)
        elif not _after_pause(review.decided_at, pause):
            refused[action] = ("review_predates_pause", review)
        else:
            reviews[action] = review

    approved_level = approval.snapshot["risk_snapshot"]["risk_level"] if approval else None
    current_level = None if candidate.integrity_codes else candidate.snapshot["risk_snapshot"]["risk_level"]
    research = reviews.get("research_verified")
    risk_status, risk_reason = "satisfied", None
    if current_level is None:
        risk_status, risk_reason = "unknown", _QUARANTINED
    elif approved_level is None:
        risk_status, risk_reason = "unknown", "no_approved_baseline"
    elif current_level != approved_level:
        risk_status, risk_reason = "unmet", "risk_level_changed"
    elif not _after_pause(candidate.received_at, pause):
        risk_status, risk_reason = "unknown", "no_source_after_pause"
    add(
        "risk_level", risk_status, risk_reason, candidate, review=research,
        # Research confirms the change; compliance still decides how to handle it.
        role="compliance_reviewer" if research and risk_status == "unmet" else "research_supervisor",
        approved_snapshot_version=approval.snapshot_version if approval else None,
        approved_risk_level=approved_level, current_risk_level=current_level,
    )

    for name, role, action in _ROLE_REVIEWS:
        if action in reviews:
            add(name, "satisfied", None, candidate, review=reviews[action])
        else:
            reason, review = refused[action]
            add(name, "unmet", reason, candidate, role=role, review=review)

    known = service_impact["status"] == "known"
    add(
        "service_links", "satisfied" if known else "unknown", service_impact["reason"], paused,
        association_snapshot=service_impact["association_snapshot"],
    )

    # No approved limit or licence decision exists, so only the dates are shown.
    snapshot = candidate.snapshot
    add(
        "data_freshness", "unknown", "pending_approval", candidate,
        source_occurred_at=wire_time(candidate.source_occurred_at), risk_as_of=snapshot["risk_snapshot"]["as_of"],
        performance_as_of=snapshot["performance_snapshot"]["as_of"],
    )
    add("display_rights", "unknown", "pending_approval", candidate)

    remaining = [row for row in conditions if row["status"] != "satisfied"]
    return {
        "tenant_id": paused.tenant_id, "portfolio_ref": paused.external_portfolio_id, "paused_source": _source(paused),
        "action_source": None if candidate is paused else _source(candidate),
        "restriction_retained": bool(remaining), "open_conditions": [row["condition"] for row in remaining],
        "pending_roles": list(dict.fromkeys(row["pending_role"] for row in remaining if row["pending_role"])),
        "conditions": conditions, "service_impact": service_impact,
    }


def _parse_wire_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def restored_state_for_paused(record: PortfolioCatalogRecord) -> str | None:
    """Replay ``record.reviews`` to find the state held before the active pause.

    Post-pause ``research_verified`` confirmations never advance a paused
    workflow state, so a never-approved revision can never become ``approved``
    through resume even across multiple pause/confirm/resume cycles.
    """
    state = "pending_product"
    pre_pause_state: str | None = None
    for review in record.reviews:
        action = review.action
        if action == "product_verified" and state == "pending_product":
            state = "pending_research"
        elif action == "research_verified" and state == "pending_research":
            state = "pending_compliance"
        elif action == "compliance_approved" and state == "pending_compliance":
            state = "approved"
        elif action == "pause" and state in {"pending_product", "pending_research", "pending_compliance", "approved"}:
            pre_pause_state = state
            state = "paused"
        elif action == "resume" and state == "paused" and pre_pause_state is not None:
            state = pre_pause_state
            pre_pause_state = None
        elif action == "request_changes":
            state = "changes_requested"
            pre_pause_state = None
    return pre_pause_state if state == "paused" else None


def evaluate_resume_command(
    readiness: dict[str, Any],
    paused: PortfolioCatalogRecord,
    *,
    pause_review_id: str,
    research_review_id: str | None,
    source_recovery_evidence_ref: str | None,
    source_freshness_valid_until: datetime | None,
    data_freshness_decision_ref: str | None,
    display_rights_decision_ref: str | None,
    now: datetime,
) -> dict[str, Any]:
    """Judge whether a paused listing may resume using DEV-11's readiness output.

    Five conditions can never be satisfied while the source is unchanged, so the
    command settles them by the caller's references: ``pause_release``,
    ``source_recovery``, a ``risk_level`` without a new source, ``data_freshness``
    and ``display_rights``. The resuming compliance role stands for
    ``compliance_review``. ``product_review`` does not block: who must confirm for
    product is not approved yet.
    """
    by_condition = {row["condition"]: row for row in readiness["conditions"]}
    blockers: list[tuple[str, str]] = []

    pause_row = by_condition["pause_release"]
    if pause_row["reason"] == "pause_evidence_missing" or pause_row["review"] is None:
        blockers.append(("pause_release", "pause_evidence_missing"))
    elif pause_row["review"]["id"] != pause_review_id:
        blockers.append(("pause_release", "pause_review_mismatch"))

    source_row = by_condition["source_recovery"]
    approval_row = by_condition["current_approval"]
    if source_row["status"] == "unmet":
        blockers.append(("source_recovery", source_row["reason"]))
    if approval_row["reason"] in {"newer_source_revision", "latest_source_quarantined"}:
        blockers.append(("current_approval", approval_row["reason"]))
    if readiness["action_source"] is not None:
        blockers.append(("source_recovery", "newer_source_revision"))
    if not source_recovery_evidence_ref:
        blockers.append(("source_recovery", "source_recovery_unverified"))

    risk_row = by_condition["risk_level"]
    if risk_row["status"] == "unmet" or risk_row["reason"] == "latest_source_quarantined":
        blockers.append(("risk_level", risk_row["reason"]))

    research_row = by_condition["research_review"]
    if research_row["status"] != "satisfied":
        blockers.append(("research_review", research_row["reason"]))
    elif research_row["review"] is None or research_row["review"]["id"] != research_review_id:
        blockers.append(("research_review", "research_review_mismatch"))
    elif research_row["review"]["role"] != "research_supervisor":
        blockers.append(("research_review", "research_supervisor_required"))

    links_row = by_condition["service_links"]
    if links_row["status"] != "satisfied":
        blockers.append(("service_links", links_row["reason"]))

    # The pause takes effect immediately, but a scheduled approval still sets
    # the earliest possible resumption. Validate the evidence at that instant.
    effective_at = max(now, paused.effective_at() or now)
    freshness_details = by_condition["data_freshness"]["details"]
    if not data_freshness_decision_ref:
        blockers.append(("data_freshness", "pending_approval"))
    if source_freshness_valid_until is None:
        blockers.append(("data_freshness", "source_freshness_window_missing"))
    else:
        latest_source_time = max(
            _parse_wire_time(freshness_details["source_occurred_at"]),
            _parse_wire_time(freshness_details["risk_as_of"]),
            _parse_wire_time(freshness_details["performance_as_of"]),
        )
        if source_freshness_valid_until <= now:
            blockers.append(("data_freshness", "source_freshness_expired"))
        elif source_freshness_valid_until <= latest_source_time:
            blockers.append(("data_freshness", "source_freshness_window_invalid"))
        elif source_freshness_valid_until <= effective_at:
            blockers.append(("data_freshness", "source_freshness_not_valid_at_resume"))

    if not display_rights_decision_ref:
        blockers.append(("display_rights", "pending_approval"))

    restored_state = restored_state_for_paused(paused)
    if restored_state is None:
        blockers.append(("pause_release", "pause_evidence_missing"))
    elif approval_row["reason"] == "never_approved" and restored_state == "approved":
        blockers.append(("current_approval", "never_approved"))

    return {
        "ok": not blockers,
        "blockers": blockers,
        "effective_at": effective_at,
        "restored_state": restored_state,
        "pause_review": pause_row["review"],
        "research_review": research_row["review"],
    }
