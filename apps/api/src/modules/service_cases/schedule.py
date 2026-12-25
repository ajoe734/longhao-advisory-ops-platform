"""UC-14 S14.1. Which contract duties are due, who can do them and whether the list is complete."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .annual_review import AnnualReview
from .domain import ActorContext, ConflictError, DependencyUnavailableError, ForbiddenError, ServiceCase, ValidationError, wire_time
from .fulfillment import INVESTMENT
from .repository import Scope, StoreState
from .results import ServiceResponse

VIEWS = {"open", "unscheduled", "waiting_customer", "blocked", "ended"}
BOOKED = {"scheduled", "rescheduled"}


def booked_step(review: AnnualReview):
    """The agreed time still in force, if the customer has not left it unanswered."""
    last = review.history[-1] if review.history else None
    return last if last and last.action in BOOKED else None


class ServiceScheduleQueries:
    """Mixed into ServiceCaseService, which supplies authorization, ports and transactions."""

    def list_service_schedule(
        self, context: ActorContext, *, view: str | None = None, cursor: str | None = None, limit: int = 50,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_case_staff_principal(context)
        view = view or "open"
        if view not in VIEWS:
            raise ValidationError("view is not supported", field_name="view")
        offset = self._page_offset(cursor, limit)
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            now = self._clock()
            rows = []
            for (tenant, _), case in state.cases.items():
                if tenant != context.tenant_id or not case.annual_review or not self._can_read_case_as_staff(context, case):
                    continue
                row = self._schedule_row(state, case, now)
                if view in row["views"]:
                    rows.append(row)
            rows.sort(key=lambda row: (row["due_at"], row["case_id"]))
            source_state, missing = self._schedule_source(state, context, now)
            self._audit(state, context, "list_service_schedule", "service_case", None, None, correlation_id, "succeeded")
            return ServiceResponse({
                **self._page_value(rows[offset:offset + limit], offset, limit, len(rows), now),
                "source_state": source_state, "missing_obligations": missing,
            })

        return self.repository.atomic(query, scope=Scope(context.tenant_id))

    def _schedule_source(self, state: StoreState, context: ActorContext, now: datetime) -> tuple[str, int | None]:
        """An empty list only means no work when the source answered and every due duty has its case."""
        try:
            if self.annual_review_source is None:
                raise OSError("annual review source is not configured")
            due = self.annual_review_source.due(context.tenant_id, now)
        except OSError:
            return "unavailable", None
        missing = len({tuple(key) for key in due} - state.annual_review_cases.keys())
        return ("incomplete" if missing else "complete"), missing

    def _schedule_row(self, state: StoreState, case: ServiceCase, now: datetime) -> dict[str, Any]:
        review = case.annual_review
        last = review.history[-1] if review.history else None
        ended = case.status in {"resolved", "closed"} or review.status == "completed"
        qualified = self._qualified_until(case) if case.assignee_id else None
        capacity, slots = ("closed", []) if ended else self._capacity(state, case, qualified, now)
        booked = booked_step(review)
        if ended:
            views = ["ended"]
        else:
            # A visit agreed with someone who no longer handles the case has to be taken over first.
            unscheduled = review.status != "no_response" and (not booked or booked.assignee_id != case.assignee_id)
            blocked = capacity == "unqualified" or (not booked and capacity in {"exceeded", "unavailable"})
            views = ["open", *(name for name, true in (
                ("unscheduled", unscheduled), ("waiting_customer", review.status == "no_response"), ("blocked", blocked),
            ) if true)]
        return {
            "case_id": case.id, "version": case.version, "case_state": case.status, "customer_id": case.customer_id,
            "contract_id": case.contract_id, "obligation_id": review.original.obligation_id, "cycle_id": review.original.cycle_id,
            "purpose": case.subject, "views": views, "review_status": review.status,
            "initial_due_at": wire_time(review.original.due_at), "due_at": wire_time(review.current.due_at),
            "service_ends_at": wire_time(review.current.valid_until),
            "appointment_at": wire_time(booked.appointment_at) if booked else None,
            "last_reason": last.reason if last else None,
            "assignee_id": case.assignee_id, "assignee_qualified": None if case.assignee_id is None else qualified is not None,
            "capacity": capacity, "open_slots": [wire_time(at) for at in slots],
            "entitlement": {
                "id": review.original.entitlement_id,
                "used_count": sum(
                    row.outcome == "review_completed" for (tenant, _), row in state.fulfillments.items()
                    if tenant == case.tenant_id and row.entitlement_id == review.original.entitlement_id
                    and row.corrects_id is None
                ),
            },
            "publication_id": case.publication_id,
        }

    def _qualified_until(self, case: ServiceCase) -> datetime | None:
        return next((
            row.valid_until for row in self._qualified_handlers(case.tenant_id, INVESTMENT)
            if row.actor_id == case.assignee_id and row.credential_ref == case.handoff_credential_ref
        ), None)

    def _capacity(
        self, state: StoreState, case: ServiceCase, qualified_until: datetime | None, now: datetime,
    ) -> tuple[str, list[datetime]]:
        if not case.assignee_id:
            return "unassigned", []
        if qualified_until is None:
            return "unqualified", []
        if self.review_availability is None:
            return "unavailable", []
        until = min(case.annual_review.current.valid_until, qualified_until)
        try:
            slots = self.review_availability.open_slots(case.tenant_id, case.id, case.assignee_id, now, until)
        except OSError:
            return "unavailable", []
        slots = [at for at in sorted(slots) if now < at < until and not self._adviser_booked(state, case, at)][:20]
        return ("open" if slots else "exceeded"), slots

    @staticmethod
    def _adviser_booked(state: StoreState, case: ServiceCase, slot: datetime) -> bool:
        """One adviser cannot be promised to two customers at the same time."""
        for (tenant, _), other in state.cases.items():
            if tenant != case.tenant_id or other.id == case.id or other.status in {"resolved", "closed"} or not other.annual_review:
                continue
            step = booked_step(other.annual_review)
            if step and step.assignee_id == case.assignee_id == other.assignee_id and step.appointment_at == slot:
                return True
        return False

    def _check_review_slot(self, state: StoreState, case: ServiceCase, slot: datetime) -> None:
        qualified_until = self._qualified_until(case) if case.assignee_id and case.escalated_queue == "analyst" else None
        if qualified_until is None or qualified_until <= slot:
            raise ForbiddenError("a qualified assigned analyst is required", code="case_assignee_not_eligible")
        if not self.review_availability:
            raise DependencyUnavailableError("review availability is unavailable")
        try:
            available = self.review_availability.available(case.tenant_id, case.id, case.assignee_id, slot)
        except OSError as exc:
            raise DependencyUnavailableError("review availability is unavailable") from exc
        if available is not True or self._adviser_booked(state, case, slot):
            raise ConflictError("review slot unavailable", code="annual_slot_unavailable")
