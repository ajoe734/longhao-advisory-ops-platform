"""Which revision of a model is live, what a revision changes, and what still limits the model.

Every function reads one model's lineage. None of them writes, and none of them
infers a customer-visible listing from an approval alone.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .domain import PUBLIC_CATALOG_STATES, CatalogReview, PortfolioCatalogRecord, wire_time
from .external_sync import SYNC_RESULTS
from .revisions import MATERIAL, classify

Rows = list[PortfolioCatalogRecord]

# A pause that names no scope stops new sales and leaves existing services to a person.
DEFAULT_PAUSE_SCOPE = {"new_subscriptions": "pause", "existing_services": "manual_review"}
_LISTING_DECISIONS = frozenset({"compliance_approved", "resume", "pause", "request_changes"})


def source_order(record: PortfolioCatalogRecord) -> tuple[int, datetime, int]:
    """The signed Pantheon revision order, then staff text revisions. Never local receipt order."""
    return record.snapshot_version, record.source_occurred_at, record.description_revision


def approvals(rows: Rows) -> Rows:
    # A pending revision can be returned independently from the live listing.
    # Once approved, a revision is the supersession boundary even if staff
    # later pause or return it.
    return sorted(
        (row for row in rows if row.state in PUBLIC_CATALOG_STATES
         or any(review.action == "compliance_approved" for review in row.reviews)),
        key=source_order, reverse=True,
    )


def latest_approval(rows: Rows) -> PortfolioCatalogRecord | None:
    return next(iter(approvals(rows)), None)


def paused_holder(rows: Rows) -> PortfolioCatalogRecord | None:
    """The latest approval controls a pause. Before first listing use the newest paused case."""
    approval = latest_approval(rows)
    if approval:
        return approval if approval.state == "paused" else None
    return max((row for row in rows if row.state == "paused"), key=source_order, default=None)


def can_restrict(rows: Rows, record: PortfolioCatalogRecord) -> bool:
    """Only the newest approval can withdraw the model, even before its start or receipt."""
    approval = latest_approval(rows)
    if approval is not None:
        return record.id == approval.id
    # Before first approval a pause holds the review only. It must still be
    # the case that paused_holder will select for the subsequent checks.
    holder = paused_holder(rows)
    return holder is None or source_order(record) >= source_order(holder)


def is_scheduled(record: PortfolioCatalogRecord, now: datetime) -> bool:
    effective_at = record.effective_at()
    return record.state in PUBLIC_CATALOG_STATES and effective_at is not None and effective_at > now


def _scheduled_pause(row: PortfolioCatalogRecord, now: datetime) -> CatalogReview | None:
    """A direct resume is scheduled with the listing. Its pause took effect immediately."""
    if not is_scheduled(row, now):
        return None
    decision = listing_decision(row)
    if decision and decision.action == "resume":
        return next((review for review in reversed(row.reviews) if review.action == "pause"), None)
    return None


def deciding_revision(rows: Rows, now: datetime) -> PortfolioCatalogRecord | None:
    """The revision controlling the model, including an active pause pending a scheduled resume."""
    return next((row for row in approvals(rows) if not is_scheduled(row, now) or _scheduled_pause(row, now)), None)


def published_record(rows: Rows, now: datetime) -> PortfolioCatalogRecord | None:
    row = deciding_revision(rows, now)
    return row if row and row.state in PUBLIC_CATALOG_STATES and not is_scheduled(row, now) else None


def customer_record(rows: Rows, now: datetime) -> PortfolioCatalogRecord | None:
    """The revision customers may see. A stopped revision never falls back to an older one."""
    for row in approvals(rows):
        if not is_scheduled(row, now):
            if row.state not in PUBLIC_CATALOG_STATES:
                return None
            if sync_receipt(row) == "accepted":
                return row
        # A normal update may leave its predecessor visible. A pause withdrew
        # the model, so an older receipt cannot establish a new opening.
        decision = listing_decision(row)
        if decision and decision.action == "resume":
            return None
    return None


def scheduled_after(rows: Rows, record: PortfolioCatalogRecord, now: datetime) -> PortfolioCatalogRecord | None:
    """An approval waiting to replace ``record`` while ``record`` is still live."""
    current = published_record(rows, now)
    newest = latest_approval(rows)
    return newest if current is not None and current.id == record.id and newest is not current else None


# ---- external catalogue


def _decision_index(record: PortfolioCatalogRecord) -> int | None:
    if not any(review.action == "compliance_approved" for review in record.reviews):
        return None
    return max(index for index, review in enumerate(record.reviews) if review.action in _LISTING_DECISIONS)


def listing_decision(record: PortfolioCatalogRecord) -> CatalogReview | None:
    """The decision the external catalogue has to reflect. Never-listed revisions have none."""
    index = _decision_index(record)
    return None if index is None else record.reviews[index]


def sync_receipt(record: PortfolioCatalogRecord) -> str | None:
    """Outcome recorded for the current decision. A receipt for an earlier one proves nothing."""
    index = _decision_index(record)
    if index is None:
        return None
    return next((SYNC_RESULTS[row.action] for row in reversed(record.reviews[index:]) if row.action in SYNC_RESULTS), None)


# ---- changes


def _received(rows: Rows, record: PortfolioCatalogRecord) -> dict[str, Any] | None:
    if record.description_revision == 1:
        return None
    return next(row.snapshot for row in rows
                if row.snapshot_version == record.snapshot_version and row.description_revision == 1)


def compare(rows: Rows, base: PortfolioCatalogRecord, snapshot: dict[str, Any]) -> tuple[str, list[str]]:
    return classify(base.snapshot, snapshot, received=_received(rows, base))


def baseline_of(rows: Rows, record: PortfolioCatalogRecord) -> PortfolioCatalogRecord | None:
    return next((row for row in approvals(rows) if source_order(row) < source_order(record)), None)


def change_of(rows: Rows, record: PortfolioCatalogRecord) -> tuple[str | None, list[str]]:
    """Classification against the approval this revision would replace. None for a new model."""
    base = baseline_of(rows, record)
    if base is None:
        return None, []
    classification, fields = compare(rows, base, record.snapshot)
    if any((review.details or {}).get("change_classification") == MATERIAL for review in record.reviews):
        classification = MATERIAL
    return classification, fields


def reassessment_revision(
    rows: Rows, assigned: set[tuple[str, str]], now: datetime,
) -> PortfolioCatalogRecord | None:
    """Follow an assigned approval through corrections only while its batch is unresolved."""
    history = approvals(rows)
    # Source order also breaks ties between approvals with the same start.
    for index, row in enumerate(history):
        if any((row.id, review.id) in assigned and review.action == "compliance_approved" for review in row.reviews):
            break
    else:
        return None

    for successor in reversed(history[:index]):
        # Another source snapshot or a material revision needs its own
        # assignment, even when it had no affected services and no event.
        if successor.snapshot_version != row.snapshot_version or change_of(rows, successor)[0] == MATERIAL:
            break
        approval = next((r for r in successor.reviews if r.action == "compliance_approved"), None)
        start = successor.effective_at()
        if not approval or not start or start > now:
            break
        # Only a correction approved for the same launch, or one reopening
        # a stopped version, belongs to this batch. A late receipt can still
        # settle the selected decision without admitting later copy edits.
        if row.state in PUBLIC_CATALOG_STATES:
            if start != row.effective_at() or approval.decided_at >= start:
                break
        row = successor
    return row


def unresolved_quarantine(rows: Rows) -> PortfolioCatalogRecord | None:
    """Only a source receipt can resolve a quarantine. Staff text is never a receipt."""
    receipts = [row for row in rows if row.description_revision == 1]
    latest = max(receipts, key=source_order)
    if latest.integrity_codes:
        return latest
    # Even an older fenced receipt needs investigation if it arrived after
    # the pause and the supplier has not sent a usable snapshot since.
    last = receipts[-1]
    if last.integrity_codes and (holder := paused_holder(rows)):
        pause = next((r for r in reversed(holder.reviews) if r.action == "pause"), None)
        if pause is None or last.received_at >= pause.decided_at:
            return last
    return None


def source_change(rows: Rows, record: PortfolioCatalogRecord) -> PortfolioCatalogRecord | None:
    """Source evidence blocking the next decision on this revision.

    A daily metrics receipt or newer supplier text does not. A material source
    change does, and so does a staff rewrite of the text under review.
    """
    if record.state == "pending_compliance":
        blocked = unresolved_quarantine(rows)
        if blocked:
            return blocked
    newer = sorted(
        (row for row in rows if not row.integrity_codes and source_order(row) > source_order(record)),
        key=source_order, reverse=True,
    )
    if newer and compare(rows, record, newer[0].snapshot)[0] == MATERIAL:
        return newer[0]
    # A repair after quarantine needs its own review even if the model
    # was never paused and the supplier restored the original wording.
    if newer and (paused_holder(rows) or any(
        row.integrity_codes and source_order(row) > source_order(record) for row in rows
    )):
        replacement = next((row for row in newer if row.state != "snapshot_retained"), None)
        if replacement:
            return replacement
    return next((row for row in newer if row.description_revision > 1), None)


# ---- limits on the model


def _existing_services(history: Rows, through: datetime) -> tuple[str, str | None]:
    """Walk back to the decision that actually set the existing-service scope."""
    for row in history:
        reviews = row.reviews
        if is_scheduled(row, through):
            pause = _scheduled_pause(row, through)
            reviews = [pause] if pause else []
        for review in reversed(reviews):
            if review.decided_at > through:
                continue  # later edits to a superseded listing do not affect its successor
            details = review.details or {}
            if review.action == "pause":
                scope = details.get("pause_scope") or DEFAULT_PAUSE_SCOPE
                return scope["existing_services"], details.get("follow_up_owner")
            if review.action == "request_changes":
                return "manual_review", None
            if review.action == "resume" and (details.get("resume_scope") or {}).get("existing_services") == "resume_verified":
                return "keep_active", None
            if review.action == "compliance_approved":
                resumed = details.get("resume")
                plan = details.get("treatment_plan")
                # keep_paused retains both the pause scope and its owner. An
                # explicit plan governs the services released for reassessment.
                if not resumed or resumed["resume_scope"]["existing_services"] != "keep_paused":
                    if plan:
                        return plan["existing_services"], None
                    if resumed:
                        return "keep_active", None
                # A text approval carries the prior decision forward. Stop at
                # approval so pre-listing workflow pauses cannot become limits.
                through = row.effective_at() or review.decided_at
                break
    # Only an initial listing with no prior service decision starts unrestricted.
    return "keep_active", None


def service_restriction(rows: Rows, now: datetime) -> dict[str, Any] | None:
    """New sales follow the live listing. Existing services follow their last explicit decision."""
    history = approvals(rows)
    holder = deciding_revision(rows, now)
    if holder is None:
        return None
    decision = _scheduled_pause(holder, now) or listing_decision(holder)
    new = "open"
    if decision and decision.action == "pause":
        new = ((decision.details or {}).get("pause_scope") or DEFAULT_PAUSE_SCOPE)["new_subscriptions"]
    elif decision and decision.action == "request_changes":
        new = "stop"
    existing, owner = _existing_services(history, now)
    return {
        "new_subscriptions": new, "existing_services": existing, "snapshot_version": holder.snapshot_version,
        "review_id": decision.id if decision else None, "follow_up_owner": owner,
    }


def staff_facts(
    rows: Rows, record: PortfolioCatalogRecord, now: datetime, *, sync_connected: bool,
    source_blocker: PortfolioCatalogRecord | None,
) -> dict[str, Any]:
    """Optional contract fields. None means nobody recorded the fact, and the field is left out."""
    base = baseline_of(rows, record)
    classification, fields = change_of(rows, record)
    published = published_record(rows, now)
    listed = listing_decision(record) is not None
    receipt = sync_receipt(record)
    visible = customer_record(rows, now)
    return {
        "change_classification": classification,
        "changed_fields": fields if classification else None,
        "baseline": {
            "record_id": base.id, "snapshot_version": base.snapshot_version,
            "description_revision": base.description_revision,
            "risk_level": base.snapshot["risk_snapshot"]["risk_level"],
        } if base else None,
        "source_change": {
            "record_id": source_blocker.id, "snapshot_version": source_blocker.snapshot_version,
            "description_revision": source_blocker.description_revision, "received_at": wire_time(source_blocker.received_at),
        } if source_blocker else None,
        "published_record_id": published.id if published else None,
        "service_restriction": service_restriction(rows, now),
        "external_sync_status": (receipt or ("pending" if sync_connected else "not_connected")) if listed else None,
        # Only a receipt proves this. Without a connected catalogue the claim stays false.
        "customer_visible": bool(visible and visible.id == record.id) if listed else None,
    }
