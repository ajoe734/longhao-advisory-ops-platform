"""UC-14 S14.2. Everything needed to continue one problem without asking the customer again.

Owner modules keep the authority: this only reads their current word and shows it beside
what the case itself recorded.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from .domain import (
    ActorContext, CASE_CATEGORIES, CASE_PRIORITIES, ConflictError, DependencyUnavailableError, DomainError, ForbiddenError,
    PreconditionRequiredError, ResearchRequest, ServiceCase, SlaEvent, ValidationError, new_id, require_text, require_uuid,
    wire_time,
)
from .fulfillment import FulfillmentRecord, INVESTMENT
from .ports import OwnedFact, WorkSession
from .repository import StoreState
from .results import Outcome, ServiceResponse

ENDED = {"resolved", "closed"}
SETTLED_PAYMENTS = {"paid", "failed", "refunded"}
BROKEN_DELIVERIES = {"failed", "expired", "suppressed", "unknown"}


def track_delivery(case: ServiceCase, state: str, at: datetime, read_at: datetime | None) -> bool:
    """Follow the delivery the case started from. The moment it affected the customer never moves.

    Arriving once proves nothing about the reported problem. It has recovered when the customer
    opened it afterwards, or when it arrived after having failed.
    """
    if case.delivery_affected_at is None or at < case.delivery_affected_at:
        return False
    reopened = read_at is not None and read_at >= case.delivery_affected_at
    if state in BROKEN_DELIVERIES:
        case.delivery_recovered_at = None
    elif case.delivery_recovered_at is None and (reopened or (state == "delivered" and case.delivery_state in BROKEN_DELIVERIES)):
        case.delivery_recovered_at = read_at if reopened else at
    case.delivery_state = state
    return True


class CaseContinuityCommands:
    """Mixed into ServiceCaseService, which supplies authorization, ports and transactions."""

    # ---- commands ----------------------------------------------------------

    def save_case_progress(
        self, context: ActorContext, case_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Keep the facts found and the next step. Saving never closes the case or moves a promise."""
        correlation_id = self._correlation(correlation_id)
        self._check_access(context, "save_case_progress", correlation_id,
                           lambda: self._authorize_case_staff_principal(context), aggregate_id=self._safe_uuid(case_id))
        case_id = require_uuid(case_id, "case_id")
        self._body(body, {"note", "next_step", "next_step_due_at", "category", "priority", "contract_id", "payment_id"},
                   {"note", "next_step"})
        note, next_step = require_text(body["note"], "note", 4000), require_text(body["next_step"], "next_step", 400)
        due_at = self._parse_time(body["next_step_due_at"], "next_step_due_at") if body.get("next_step_due_at") else None
        category, priority = body.get("category"), body.get("priority")
        if category is not None and (not isinstance(category, str) or category not in CASE_CATEGORIES):
            raise ValidationError("category is not supported", field_name="category")
        if priority is not None and (not isinstance(priority, str) or priority not in CASE_PRIORITIES):
            raise ValidationError("priority is not supported", field_name="priority")
        contract_id = require_uuid(body["contract_id"], "contract_id") if body.get("contract_id") else None
        payment_id = require_uuid(body["payment_id"], "payment_id") if body.get("payment_id") else None

        def authorize(state: StoreState) -> None:
            case = self._case_visible_to_staff(state, context, case_id)
            if case is None or not self._can_save_progress(context, case):
                raise ForbiddenError("only the current handler can save progress", code="case_not_assigned_to_actor")

        def mutate(state: StoreState) -> Outcome:
            now = self._clock()
            case = self._open_case_at(state, context, case_id, expected_version)
            self._add_original(case, "contract", contract_id)
            self._add_original(case, "payment", payment_id)
            if category and category != case.category:
                self._reclassify(state, context, case, category)
            if priority:
                case.priority = priority
            self._record_event(state, case, context, "progress", "progress_saved", now, note=note,
                               next_step=next_step, next_step_due_at=due_at)
            self._touch(case, now)
            return self._case_outcome(case, context, 200, state)

        return self._run_command(context, "save_case_progress", idempotency_key, {"case_id": case_id, **body},
                                 correlation_id, mutate, authorize=authorize, aggregate_id=case_id)

    def return_service_case(
        self, context: ActorContext, case_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """S14.3. A reviewer names what is missing. The handler must answer it before closing."""
        correlation_id = self._correlation(correlation_id)
        self._check_access(context, "return_service_case", correlation_id,
                           lambda: self._authorize_service_supervisor(context), aggregate_id=self._safe_uuid(case_id))
        case_id = require_uuid(case_id, "case_id")
        self._body(body, {"reason_code", "note"}, {"reason_code", "note"})
        reason, note = require_text(body["reason_code"], "reason_code", 80), require_text(body["note"], "note", 4000)

        def mutate(state: StoreState) -> Outcome:
            now = self._clock()
            case = self._open_case_at(state, context, case_id, expected_version)
            self._record_event(state, case, context, "returned", reason, now, note=note)
            case.status = "assigned" if case.assignee_id else "triaged"
            self._touch(case, now)
            return self._case_outcome(case, context, 200, state)

        return self._run_command(context, "return_service_case", idempotency_key, {"case_id": case_id, **body},
                                 correlation_id, mutate, aggregate_id=case_id)

    def link_original_case(
        self, context: ActorContext, case_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Staff confirm a second report belongs to the first. Its own words and arrival time are kept."""
        correlation_id = self._correlation(correlation_id)
        self._check_access(context, "link_original_case", correlation_id,
                           lambda: self._authorize_service_agent(context), aggregate_id=self._safe_uuid(case_id))
        case_id = require_uuid(case_id, "case_id")
        self._body(body, {"original_case_id", "reason_code"}, {"original_case_id", "reason_code"})
        original_id = require_uuid(body["original_case_id"], "original_case_id")
        reason = require_text(body["reason_code"], "reason_code", 80)

        def mutate(state: StoreState) -> Outcome:
            now = self._clock()
            case = self._open_case_at(state, context, case_id, expected_version)
            original = self._stored_case(state, context.tenant_id, original_id)
            if (not case.customer_id or original.customer_id != case.customer_id or original.joined_to_case_id
                    or (original.created_at, original.id) >= (case.created_at, case.id) or case.annual_review
                    or (case.category in {"complaint", "refund"} and original.category != case.category)):
                raise ConflictError("the earlier case must be the same customer's original problem", code="original_case_mismatch")
            if original.status in ENDED:
                raise ConflictError("reopen the original case first", code="original_case_ended")
            # Joining closes this record, so it cannot be used to walk away from its own open work.
            untouched = not self._known_refund(case) and not self._handoffs(state, case, "finance")
            pending = (None if untouched else self._refund_block(state, case)) or self._task_block(state, case)
            if pending is not None:
                raise pending
            case.joined_to_case_id = original.id
            case.status = "closed"
            self._record_event(state, case, context, "joined", reason, now)
            self._touch(case, now)
            # Reports already joined to this one follow it, so the original case lists every one of them.
            for row in state.cases.values():
                if row.tenant_id == case.tenant_id and row.joined_to_case_id == case.id:
                    row.joined_to_case_id = original.id
                    self._record_event(state, row, context, "joined", reason, now)
                    self._touch(row, now)
            return self._case_outcome(case, context, 200, state)

        return self._run_command(context, "link_original_case", idempotency_key, {"case_id": case_id, **body},
                                 correlation_id, mutate, aggregate_id=case_id)

    def request_case_research(
        self, context: ActorContext, case_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """UC-06/07 must publish the advice. Until then the case cannot be closed as answered."""
        correlation_id = self._correlation(correlation_id)
        self._check_access(context, "request_case_research", correlation_id,
                           lambda: self._authorize_case_staff_principal(context), aggregate_id=self._safe_uuid(case_id))
        case_id = require_uuid(case_id, "case_id")
        self._body(body, {"question", "scope"}, {"question", "scope"})
        question, scope = require_text(body["question"], "question", 2000), require_text(body["scope"], "scope", 1000)

        def authorize(state: StoreState) -> None:
            case = self._case_visible_to_staff(state, context, case_id)
            if case is None or not self._is_assigned_adviser(context, case):
                raise ForbiddenError("only the assigned qualified adviser can ask for research", code="case_research_not_authorized")

        def mutate(state: StoreState) -> Outcome:
            now = self._clock()
            case = self._open_case_at(state, context, case_id, expected_version)
            if case.research_request and case.research_request.state == "pending":
                raise ConflictError("research is already requested", code="research_already_requested")
            case.research_request = ResearchRequest(question, scope, context.actor_id, now, case.publication_id)
            self._record_event(state, case, context, "research_requested", "new_advice_requested", now)
            self._touch(case, now)
            return self._case_outcome(case, context, 200, state)

        return self._run_command(context, "request_case_research", idempotency_key, {"case_id": case_id, **body},
                                 correlation_id, mutate, authorize=authorize, aggregate_id=case_id)

    def correct_fulfillment_time(
        self, context: ActorContext, case_id: str, fulfillment_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """The performer replaces their own minutes with a reason. The first entry stays readable."""
        correlation_id = self._correlation(correlation_id)
        self._check_access(context, "correct_fulfillment_time", correlation_id,
                           lambda: self._authorize_case_staff_principal(context), aggregate_id=self._safe_uuid(case_id))
        case_id = require_uuid(case_id, "case_id")
        fulfillment_id = require_uuid(fulfillment_id, "fulfillment_id")
        self._body(body, {"minutes_spent", "reason"}, {"minutes_spent", "reason"})
        minutes, reason = self._minutes(body["minutes_spent"]), require_text(body["reason"], "reason", 400)

        def authorize(state: StoreState) -> None:
            case = self._case_visible_to_staff(state, context, case_id)
            row = state.fulfillments.get((context.tenant_id, fulfillment_id))
            if case is None or row is None or row.case_id != case_id or row.actor_id != context.actor_id:
                raise ForbiddenError("only the performer can correct their own time", code="case_fulfillment_not_authorized")

        def mutate(state: StoreState) -> Outcome:
            now = self._clock()
            case = self._stored_case(state, context.tenant_id, case_id)
            self._cas(case.version, expected_version)
            row = state.fulfillments[context.tenant_id, fulfillment_id]
            if self._superseded(state, row):
                raise ConflictError("this entry was already corrected", code="fulfillment_superseded")
            if minutes == row.minutes_spent:
                raise ValidationError("the corrected time must differ", field_name="minutes_spent")
            record = FulfillmentRecord(
                new_id(), row.tenant_id, row.case_id, row.contract_id, row.contract_service_id, row.entitlement_id,
                row.actor_id, row.occurred_at, now, minutes, row.outcome, row.outcome_summary, row.publication_id,
                row.report_version_id, work_source_id=row.work_source_id,
                source_minutes=row.source_minutes if row.source_minutes is not None else row.minutes_spent,
                correction_reason=reason, corrects_id=row.id,
            )
            state.fulfillments[context.tenant_id, record.id] = record
            self._touch(case, now)
            return Outcome(record.to_api(self._fulfillment_actions(state, record, context)), 201, "service_fulfillment", record.id, record.version)

        request = {"case_id": case_id, "fulfillment_id": fulfillment_id, **body}
        return self._run_command(context, "correct_fulfillment_time", idempotency_key, request, correlation_id, mutate,
                                 authorize=authorize, aggregate_id=case_id)

    # ---- rules shared with the other commands -------------------------------

    @staticmethod
    def _superseded(state: StoreState, record: FulfillmentRecord) -> bool:
        return any(tenant == record.tenant_id and other.corrects_id == record.id
                   for (tenant, _), other in state.fulfillments.items())

    def _add_original(self, case: ServiceCase, kind: str, reference: str | None) -> None:
        """Add the contract or payment the customer did not name. One already on the case never changes."""
        recorded = getattr(case, f"{kind}_id")
        if not reference or reference == recorded:
            return
        fact = self._owner_fact(lambda: self.sources and getattr(self.sources, kind)(case.tenant_id, reference))
        if recorded or not case.customer_id or not fact or fact.customer_id != case.customer_id:
            raise ConflictError(f"the original {kind} does not belong to this case", code=f"{kind}_reference_mismatch")
        setattr(case, f"{kind}_id", reference)

    def _open_case_at(self, state: StoreState, context: ActorContext, case_id: str, expected_version: int | None) -> ServiceCase:
        case = self._stored_case(state, context.tenant_id, case_id)
        self._cas(case.version, expected_version)
        if case.status in ENDED:
            raise ConflictError("reopen the case first", code="case_already_closed")
        return case

    @staticmethod
    def _touch(case: ServiceCase, now: datetime) -> None:
        case.version += 1
        case.updated_at = now

    @staticmethod
    def _record_event(
        state: StoreState, case: ServiceCase, context: ActorContext, action: str, reason_code: str, now: datetime, **extra: Any,
    ) -> SlaEvent:
        event = SlaEvent(id=new_id(), tenant_id=case.tenant_id, case_id=case.id, action=action, occurred_at=now,
                         actor_id=context.actor_id, reason_code=reason_code, round_id=case.round_id, **extra)
        state.sla_events[case.tenant_id, event.id] = event
        return event

    def _reclassify(self, state: StoreState, context: ActorContext, case: ServiceCase, category: str) -> None:
        """A new category can need another kind of handler. It can never drop an independent review."""
        required = self._required_qualification(case)
        if case.annual_review:
            raise ConflictError("the contract obligation fixes this category", code="annual_obligation_required")
        if required and not self._is_assigned_specialist(context, case):
            raise ForbiddenError("only the assigned specialist can reclassify this case", code="case_reclassification_not_authorized")
        # A refund or repair still has to be confirmed. Calling it something else does not answer it.
        if case.category in {"refund", "technical"}:
            pending = self._refund_block(state, case) or self._task_block(state, case)
            if pending is not None:
                raise pending
        case.category = category
        if self._required_qualification(case) == required:
            return
        self._set_case_assignee(case, None, None, state, initiating_actor=context.actor_id)
        case.escalated_queue = case.escalated_due_at = case.escalation_evidence_asset_id = None
        case.status = "triaged"

    def _can_save_progress(self, context: ActorContext, case: ServiceCase) -> bool:
        if case.assignee_id is not None:
            return case.assignee_id == context.actor_id
        return self._is_service_agent(context)

    def _refund_block(self, state: StoreState, case: ServiceCase) -> DomainError | None:
        try:
            self._refund_result(state, case)
        except DomainError as error:
            if error.code.startswith(("refund_", "payment_")):
                return error
            return ConflictError("original refund not yet confirmed", code="refund_outcome_pending")
        return None

    def _task_block(self, state: StoreState, case: ServiceCase, *, decided: bool = False) -> DomainError | None:
        """The unfinished work that keeps a case open. ``decided``: the customer called the request off."""
        pending = self._unknown_technical_result_block(state, case)
        if pending:
            return pending
        if not decided and case.research_request and case.research_request.state == "pending":
            return ConflictError("the requested research is not published yet", code="research_pending")
        steps = [row.action for row in self._case_events(state, case) if row.action in {"returned", "progress"}]
        if steps and steps[-1] == "returned":
            return ConflictError("answer the reviewer's point first", code="returned_work_pending")
        return None

    def _customer_decided(self, state: StoreState, case: ServiceCase, codes: tuple[str, ...]) -> bool:
        for code in codes:
            try:
                self._validate_claim(state, case, code, None, None, self._clock())
                return True
            except ValidationError:
                continue
        return False

    @staticmethod
    def _case_events(state: StoreState, case: ServiceCase) -> list[SlaEvent]:
        rows = [row for (tenant, _), row in state.sla_events.items() if tenant == case.tenant_id and row.case_id == case.id]
        return sorted(rows, key=lambda row: row.occurred_at)

    def _known_refund(self, case: ServiceCase) -> str | None:
        """The linked refund, or the one finance already opened for this case."""
        if case.linked_refund_id or self.sources is None:
            return case.linked_refund_id
        fact = self._owner_fact(lambda: self.sources.case_refund(case.tenant_id, case.id))
        return fact.id if fact else None

    @staticmethod
    def _owner_fact(read: Callable[[], Any]) -> Any:
        try:
            return read()
        except OSError as exc:
            raise DependencyUnavailableError("the owning record is unavailable") from exc

    def _publication_usable(self, tenant_id: str, customer_id: str | None, publication_id: str) -> bool:
        if not customer_id:
            return False
        if self.service_evidence is None:
            raise DependencyUnavailableError("publication evidence is unavailable")
        return self.service_evidence.published_report(tenant_id, customer_id, publication_id, self._clock()) is not None

    def _require_usable(self, tenant_id: str, customer_id: str | None, publication_ids: list[str]) -> None:
        for publication_id in publication_ids:
            if not self._publication_usable(tenant_id, customer_id, publication_id):
                raise ConflictError("this research is withdrawn, replaced, expired or not published to the customer",
                                    code="publication_not_usable")

    def _answers_request(self, case: ServiceCase, publication_id: str) -> bool:
        if self.sources is None:
            raise DependencyUnavailableError("publication evidence is unavailable")
        fact = self._owner_fact(lambda: self.sources.publication(case.tenant_id, publication_id, self._clock()))
        return bool(fact and fact.published_at and fact.published_at > case.research_request.requested_at)

    @staticmethod
    def _answer_request(case: ServiceCase, publication_id: str, now: datetime) -> None:
        case.research_request.publication_id = publication_id
        case.research_request.answered_at = now
        case.publication_id = publication_id
        case.replacement_publication_id = None

    def _sessions(self, case: ServiceCase) -> tuple[WorkSession, ...]:
        if self.work_times is None:
            return ()
        return self._owner_fact(lambda: self.work_times.sessions(case.tenant_id, case.id))

    # ---- readback --------------------------------------------------------------

    def _case_context(self, state: StoreState, case: ServiceCase, context: ActorContext) -> dict[str, Any]:
        events = self._case_events(state, case)
        progress = next((row for row in reversed(events) if row.action == "progress"), None)
        # An adviser needs the contract and research, not the customer's payments.
        sees_money = self._is_service_staff(context) or self._required_qualification(case) != INVESTMENT
        activity = state.activities.get((case.tenant_id, case.activity_id)) if case.activity_id else None
        return {
            "description": case.description,
            "original_content_asset_id": case.original_content_asset_id,
            "events": [row.to_api() for row in events],
            "resolutions": [
                row.to_api() for row in sorted(
                    (row for (tenant, _), row in state.case_resolutions.items()
                     if tenant == case.tenant_id and row.case_id == case.id), key=lambda row: row.resolved_at)
            ],
            "progress": progress.to_api() if progress else None,
            "contract": self._contract_context(case),
            "payment": self._payment_context(case) if sees_money else None,
            "refund": self._refund_context(case) if sees_money else None,
            "delivery": self._delivery_context(case),
            "research": self._research_context(case),
            "related_cases": self._related_cases(state, case) if self._is_service_staff(context) else [],
            "work_sessions": self._session_context(state, case, context),
            "activity": {
                "id": activity.id, "title": activity.title, "scheduled_at": wire_time(activity.scheduled_at),
                "state": activity.status,
            } if activity else None,
        }

    def _read_fact(self, reference: str | None, read: Callable[[Any], OwnedFact | None], customer_id: str | None) -> dict | None:
        """A record of another customer is never described, and an outage is not the same as absence."""
        if not reference or not customer_id:
            return None
        try:
            fact = read(self.sources) if self.sources else None
        except OSError:
            fact = None
        if fact is None or fact.customer_id != customer_id:
            return {"id": reference, "state": "unavailable", "ended_at": None}
        return {"id": fact.id, "state": fact.state, "ended_at": wire_time(fact.ended_at) if fact.ended_at else None}

    def _contract_context(self, case: ServiceCase) -> dict | None:
        return self._read_fact(case.contract_id, lambda port: port.contract(case.tenant_id, case.contract_id), case.customer_id)

    def _payment_context(self, case: ServiceCase) -> dict | None:
        found = self._read_fact(case.payment_id, lambda port: port.payment(case.tenant_id, case.payment_id), case.customer_id)
        return found and {"id": found["id"], "state": found["state"]}

    def _refund_context(self, case: ServiceCase) -> dict | None:
        try:
            refund_id = self._known_refund(case)
            if refund_id is None:
                return None
            result = self.refund_outcomes.lookup(case.tenant_id, refund_id) if self.refund_outcomes else None
        except (OSError, DependencyUnavailableError):
            return {"id": case.linked_refund_id, "state": "unavailable"}
        return {"id": refund_id, "state": (result and result.status) or "unavailable"}

    def _delivery_context(self, case: ServiceCase) -> dict | None:
        found = self._read_fact(
            case.delivery_id, lambda port: port.delivery(case.tenant_id, case.customer_id, delivery_id=case.delivery_id),
            case.customer_id)
        return found and {
            "id": found["id"], "state": case.delivery_state if found["state"] == "unavailable" else found["state"],
            "affected_at": wire_time(case.delivery_affected_at),
            "recovered_at": wire_time(case.delivery_recovered_at) if case.delivery_recovered_at else None,
        }

    def _research_context(self, case: ServiceCase) -> dict | None:
        request = case.research_request
        if not case.customer_id or not (case.publication_id or request):
            return None
        value: dict[str, Any] = {
            "publication_id": case.publication_id, "state": None, "title": None, "report_version_id": None,
            "valid_until": None, "withdrawal_reason": None, "review_case_id": None,
            "replacement_publication_id": case.replacement_publication_id, "request": request.to_api() if request else None,
        }
        if not case.publication_id:
            return value
        try:
            fact = self.sources and self.sources.publication(case.tenant_id, case.publication_id, self._clock())
        except OSError:
            fact = None
        if not fact:
            return {**value, "state": "unavailable"}
        return {
            **value, "state": fact.state, "title": fact.title, "report_version_id": fact.report_version_id,
            "valid_until": wire_time(fact.valid_until), "withdrawal_reason": fact.withdrawal_reason,
            "review_case_id": fact.review_case_id,
            "replacement_publication_id": fact.replacement_publication_id or case.replacement_publication_id,
        }

    @staticmethod
    def _related_cases(state: StoreState, case: ServiceCase) -> list[dict[str, Any]]:
        """Only a confirmed customer is compared, so different people are never suggested as one."""
        if not case.customer_id:
            return []
        found = []
        for (tenant, _), row in state.cases.items():
            if tenant != case.tenant_id or row.customer_id != case.customer_id or row.id == case.id:
                continue
            if row.id == case.joined_to_case_id:
                relation = "original"
            elif row.joined_to_case_id == case.id:
                relation = "joined"
            elif (case.joined_to_case_id or row.joined_to_case_id or row.category != case.category
                  or case.annual_review or row.annual_review):
                continue
            else:
                relation = "possible_duplicate"
            found.append((relation == "possible_duplicate", row, relation))
        found.sort(key=lambda item: (item[0], -item[1].created_at.timestamp(), item[1].id))
        # Suggestions are capped at 20. A confirmed report is always listed.
        confirmed = sum(not suggested for suggested, _, _ in found)
        return [
            {"id": row.id, "case_number": row.case_number, "relation": relation, "subject": row.subject, "state": row.status,
             "intake_channel": row.intake_channel, "created_at": wire_time(row.created_at)}
            for _, row, relation in found[:max(confirmed, 20)]
        ]

    def _session_context(self, state: StoreState, case: ServiceCase, context: ActorContext) -> list[dict[str, Any]] | None:
        try:
            sessions = self._sessions(case)
        except DependencyUnavailableError:
            return None  # The time source cannot be read, which is not the same as no work.
        recorded = {row.work_source_id for (tenant, _), row in state.fulfillments.items() if tenant == case.tenant_id}
        return [
            {"source_id": row.source_id, "performed_by": row.actor_id, "occurred_at": wire_time(row.occurred_at),
             "minutes": row.minutes, "recorded": row.source_id in recorded}
            for row in sorted(sessions, key=lambda row: (row.occurred_at, row.source_id))
            if row.actor_id == context.actor_id or self._is_service_staff(context)
        ]
