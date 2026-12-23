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


def project_resume_readiness(
    paused: PortfolioCatalogRecord, approval: PortfolioCatalogRecord | None,
    latest_usable: PortfolioCatalogRecord, latest_received: PortfolioCatalogRecord,
    newer_quarantine: PortfolioCatalogRecord | None, service_impact: dict[str, Any], *,
    source_order: Callable[[PortfolioCatalogRecord], Any],
) -> dict[str, Any]:
    """Judge each condition as satisfied, unmet or unknown.

    ``approval`` is the latest approved revision, ``latest_usable`` the newest
    unquarantined one and ``latest_received`` the last receipt of this model.
    ``newer_quarantine`` is the newest quarantined revision above ``latest_usable``.
    """
    pause = _last_review(paused, "pause")
    paused_at = pause.decided_at if pause else None

    def after_pause(moment: datetime) -> bool:
        return paused_at is not None and moment > paused_at

    newer = source_order(latest_usable) > source_order(paused)
    # A newer quarantined revision stays open whatever arrives after it. An older
    # one only counts as the last receipt, and not if it was known before the pause.
    quarantined = newer_quarantine
    if quarantined is None and latest_received.integrity_codes and (
        paused_at is None or latest_received.received_at >= paused_at
    ):
        quarantined = latest_received
    # The revision staff must work on; the paused one when nothing replaced it.
    candidate = newer_quarantine or (quarantined if quarantined and not newer else latest_usable)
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
    elif after_pause(latest_usable.received_at):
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
        elif not after_pause(review.decided_at):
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
    elif not after_pause(candidate.received_at):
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
