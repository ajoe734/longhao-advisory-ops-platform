"""Linked reviews of a decided case (UC-17-D). The decided case and its history are never rewritten."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .domain import SYSTEM_ACTOR_ID, AmlCaseAction, AmlCaseFile, ConflictError, new_id, wire_time
from .repository import StoreState


RESOLVED_STATES = {"cleared", "rejected", "closed"}


def active_case(state: StoreState, tenant_id: str, application_id: str, customer_id: str) -> AmlCaseFile | None:
    return next((
        case for (tenant, _), case in state.cases.items()
        if tenant == tenant_id and case.application_id == application_id and case.customer_id == customer_id
        and case.state not in RESOLVED_STATES
    ), None)


def standing_decision_case(state: StoreState, tenant_id: str, application_id: str) -> str | None:
    """The case of the latest supervisor decision. Automatic results name no case and returns decide nothing."""
    rows = (state.clearances[(tenant_id, ref)]
            for ref in reversed(state.clearance_by_application.get((tenant_id, application_id), [])))
    return next((row.case_id for row in rows if row.case_id and row.decision in {"approved", "denied"}), None)


def review_is_due(state: StoreState, case: AmlCaseFile, now: datetime) -> bool:
    """The recorded date has passed on the case whose decision stands, and no review is open.

    A later decision replaces the earlier one together with its date, whenever that later case was opened.
    """
    due = case.next_review_due_at
    return (
        due is not None and due <= now and case.state in RESOLVED_STATES
        and standing_decision_case(state, case.tenant_id, case.application_id) in {None, case.id}
        and active_case(state, case.tenant_id, case.application_id, case.customer_id) is None
    )


def open_related_review(
    state: StoreState, original: AmlCaseFile, *, actor_id: str, reason_code: str, note_asset_id: str,
    evidence_ids: list[str], now: datetime,
) -> AmlCaseFile:
    """Open a new case bound to a decided one. The standing business status is not touched."""
    if original.state not in RESOLVED_STATES:
        raise ConflictError("case is not decided yet", code="case_not_decided")
    if active_case(state, original.tenant_id, original.application_id, original.customer_id):
        raise ConflictError("a review is already open for this relationship", code="review_already_open")
    review = AmlCaseFile(
        id=new_id(), tenant_id=original.tenant_id, version=1, created_at=now, updated_at=now,
        customer_id=original.customer_id, application_id=original.application_id, screening_ids=[], opened_at=now,
        risk_level=original.risk_level, restricted_evidence_ids=sorted({note_asset_id, *evidence_ids}),
    )
    if actor_id != SYSTEM_ACTOR_ID:
        review.maker_actor_ids.add(actor_id)
    action = AmlCaseAction(
        id=new_id(), tenant_id=original.tenant_id, version=1, created_at=now, updated_at=now, case_id=review.id,
        actor_id=actor_id, action_code="open_related_review", reason_code=reason_code,
        restricted_note_asset_id=note_asset_id, occurred_at=now, restricted_evidence_ids=list(evidence_ids),
        related_case_id=original.id,
    )
    state.cases[(review.tenant_id, review.id)] = review
    state.case_actions[(review.tenant_id, action.id)] = action
    return review


def original_decision(state: StoreState, case: AmlCaseFile) -> dict[str, Any] | None:
    """The decision this case reviews: named when opened, or the denial standing at that time."""
    original_id = next((
        row.related_case_id for row in state.case_actions.values() if row.case_id == case.id and row.related_case_id
    ), None)
    if original_id is None:
        for ref in state.clearance_by_application.get((case.tenant_id, case.application_id), []):
            clearance = state.clearances[(case.tenant_id, ref)]
            if clearance.decided_at > case.opened_at:
                break
            if clearance.decision == "denied" and clearance.case_id != case.id:
                original_id = clearance.case_id
            elif clearance.decision == "approved" and clearance.case_id is not None:
                original_id = None  # A supervisor already released that denial.
    if original_id is None:
        return None
    decided = max((
        row for row in state.case_actions.values()
        if row.case_id == original_id and row.action_code in {"decision_approve", "decision_deny"}
    ), key=lambda row: row.occurred_at, default=None)
    return {
        "case_id": original_id,
        "decision": decided.action_code.removeprefix("decision_") if decided else None,
        "reason_code": decided.reason_code if decided else None,
        "decided_at": wire_time(decided.occurred_at) if decided else None,
        "restriction_scope": list(decided.restriction_scope) if decided else [],
        "release_conditions": list(decided.release_conditions) if decided else [],
    }
