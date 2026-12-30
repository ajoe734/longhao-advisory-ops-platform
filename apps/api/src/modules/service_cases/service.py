from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import re
from typing import Any, Callable
from uuid import UUID

from .annual_review import AnnualReview, AnnualReviewSource, ReviewAvailability, ReviewStep, verified_obligation
from .domain import (
    APPROVAL_MODES,
    ActorContext,
    AuditEvent,
    CASE_CATEGORIES,
    CASE_PRIORITIES,
    CASE_STATES,
    CaseInteraction,
    CaseResolution,
    ConflictError,
    DependencyUnavailableError,
    DISPATCH_CHANNELS,
    DomainError,
    ESCALATION_QUEUES,
    ForbiddenError,
    IdempotencyReceipt,
    InboxReceipt,
    INTAKE_CHANNELS,
    INTERACTION_DIRECTIONS,
    Job,
    NotFoundError,
    OutboxEvent,
    PreconditionRequiredError,
    RECEIPT_PROVIDER_STATUSES,
    ResponseApproval,
    ResponseDispatch,
    ResponseDraft,
    ResponseReceipt,
    ServiceCase,
    SlaEvent,
    StaleVersionError,
    ValidationError,
    _DISPATCH_RANK,
    canonical_hash,
    new_id,
    require_text,
    require_uuid,
    utc_now,
    wire_time,
)
from .fulfillment import (
    ADVISORY_ORIGINS, COMPLAINT, INVESTMENT, OUTCOMES, FulfillmentRecord, QualifiedHandler,
    ServiceEvidencePort, ServiceQualificationPort,
)
from .activity_commands import ServiceActivityCommands
from .automation import DraftingAssistantPort
from .case_context import CaseContinuityCommands, ENDED, SETTLED_PAYMENTS
from .costs import CostEvidence
from .ports import (
    ChannelBindingPort, IntegrationKeyPort, KnowledgeBasePort, ObjectAssetPort, RefundOutcomePort, SuppressionRequestPort,
    TechnicalResultPort, ContactEvidencePort, FinanceCostPort, CaseSourcePort, OwnedFact, WorkSession, WorkTimePort, verified_refund,
)
from .repository import Repository, Scope, StoreState
from .results import Notice, Outcome as _Outcome, ServiceResponse
from .schedule import ServiceScheduleQueries


_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_SHA_RE = re.compile(r"^[a-f0-9]{64}$")
_WEBHOOK_TS_RE = re.compile(r"^[0-9]{10}$")
_WEBHOOK_NONCE_RE = re.compile(r"^.{16,128}$")
_WEBHOOK_TIMESTAMP_SKEW_SECONDS = 300
_WEBHOOK_RECEIPT_PATH = "/webhooks/service-response-receipts"

SLA_POLICY_VERSION = "m13-sla-v1"
_FIRST_RESPONSE_HOURS = {"urgent": 1, "high": 4, "normal": 24}
_RESOLUTION_HOURS = {"urgent": 24, "high": 72, "normal": 168}

_SERVICE_AGENT = {"service_agent"}
_SERVICE_SUPERVISOR = {"service_supervisor"}
_SERVICE_STAFF = _SERVICE_AGENT | _SERVICE_SUPERVISOR
_SPECIALISTS = {"analyst", "compliance_reviewer"}
_CASE_READERS = _SERVICE_STAFF | _SPECIALISTS
_RESPONSE_SENDERS = {"service_agent", "service_supervisor", "service_response_service"}
_RESPONSE_READERS = {"service_agent", "service_supervisor"}
_APPROVERS = {"service_agent", "service_supervisor", "service_response_service"}
_MESSAGING_ADAPTER = {"service_messaging_adapter"}
# low-risk template approval bypasses human maker-checker review, so it is
# restricted to the controlled policy service, never a human agent/supervisor
# (docs/modules/M13-service_cases.md §4: "low-risk template由受控policy service記錄").
_LOW_RISK_TEMPLATE_APPROVERS = {"service_response_service"}
# investment judgment is already hard-blocked above; complaints, refunds and
# research questions must still go through an authorized human/system workflow
# per docs/modules/M13-service_cases.md §4, as must any case already routed to
# the compliance (AML) queue.
_LOW_RISK_TEMPLATE_BLOCKED_CATEGORIES = {"complaint", "refund", "research_question"}
_CUSTOMER_VISIBLE_DISPATCH_STATES = {"sent", "delivered"}


def _text_sha256(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


class ServiceCaseService(CaseContinuityCommands, ServiceScheduleQueries, ServiceActivityCommands):
    """M13 command/query application service for cross-channel service cases.

    Every state-changing operation runs inside one repository callback so
    domain state, audit, outbox and the idempotency receipt commit atomically.
    External sends (messaging provider, M10 suppression) are only enqueued
    here; a worker performs the network call after the transaction commits.
    """

    def __init__(
        self,
        repository: Repository,
        object_assets: ObjectAssetPort,
        knowledge_base: KnowledgeBasePort,
        channel_bindings: ChannelBindingPort,
        suppression: SuppressionRequestPort,
        assistant: DraftingAssistantPort,
        integration_keys: IntegrationKeyPort,
        *,
        qualifications: ServiceQualificationPort | None = None,
        service_evidence: ServiceEvidencePort | None = None,
        finance_costs: FinanceCostPort | None = None,
        annual_review_source: AnnualReviewSource | None = None,
        review_availability: ReviewAvailability | None = None,
        refund_outcomes: RefundOutcomePort | None = None,
        technical_results: TechnicalResultPort | None = None,
        contact_evidence: ContactEvidencePort | None = None,
        no_response_after: timedelta | None = None,
        non_refund_reasons: frozenset[str] = frozenset({"invoice_copy_only"}),
        payment_inquiry_reasons: frozenset[str] = frozenset({"payment_outcome_inquiry"}),
        sources: CaseSourcePort | None = None,
        work_times: WorkTimePort | None = None,
        clock: Callable[[], datetime] = utc_now,
        environment: str = "test",
    ) -> None:
        if environment == "production" and any(
            getattr(adapter, "is_fake", False)
            for adapter in (
                repository, object_assets, knowledge_base, channel_bindings, suppression, assistant, integration_keys,
                qualifications, service_evidence, annual_review_source, review_availability, finance_costs, refund_outcomes, technical_results, contact_evidence,
                sources, work_times,
            )
        ):
            raise RuntimeError("fake M13 adapters are forbidden in production")
        self.repository = repository
        self.object_assets = object_assets
        self.knowledge_base = knowledge_base
        self.channel_bindings = channel_bindings
        self.suppression = suppression
        self.assistant = assistant
        self.integration_keys = integration_keys
        self.qualifications = qualifications
        self.service_evidence = service_evidence
        self.finance_costs = finance_costs
        self.annual_review_source = annual_review_source
        self.review_availability = review_availability
        self._synthetic = environment in {"development", "test"}
        self.refund_outcomes = refund_outcomes
        self.technical_results = technical_results
        self.contact_evidence = contact_evidence
        if no_response_after is not None and no_response_after < timedelta(0):
            raise ValueError("negative observation window")
        self.no_response_after = no_response_after
        self.non_refund_reasons = non_refund_reasons
        self.payment_inquiry_reasons = payment_inquiry_reasons
        self.sources = sources
        self.work_times = work_times
        self._clock = clock

    # ---- case commands ---------------------------------------------------

    def create_service_case(
        self,
        context: ActorContext,
        body: dict[str, Any],
        *,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(context, "create_service_case", correlation_id, lambda: self._authorize_case_create(context))
        self._body(
            body,
            {"customer_id", "intake_channel", "category", "subject", "description", "original_content_asset_id",
             "contract_id", "publication_id", "payment_id", "priority", "service_origin", "contact_consent_id", "contract_service_id",
             "delivery_id", "activity_id"},
            {"intake_channel", "category", "subject", "description", "priority"},
        )
        intake_channel = body["intake_channel"]
        if intake_channel not in INTAKE_CHANNELS:
            raise ValidationError("intake_channel is not supported", field_name="intake_channel")
        category = body["category"]
        if category not in CASE_CATEGORIES:
            raise ValidationError("category is not supported", field_name="category")
        priority = body["priority"]
        if priority not in CASE_PRIORITIES:
            raise ValidationError("priority is not supported", field_name="priority")
        subject = body["subject"]
        if not isinstance(subject, str) or not 1 <= len(subject) <= 200:
            raise ValidationError("subject must be 1 to 200 characters", field_name="subject")
        description = body["description"]
        if not isinstance(description, str) or not 1 <= len(description) <= 12000:
            raise ValidationError("description must be 1 to 12000 characters", field_name="description")

        raw_customer_id = body.get("customer_id")
        if context.principal_type == "customer":
            requested_customer_id = require_uuid(raw_customer_id, "customer_id") if raw_customer_id is not None else None
            customer_id = context.customer_id
        else:
            requested_customer_id = None
            customer_id = require_uuid(raw_customer_id, "customer_id") if raw_customer_id is not None else None

        original_content_asset_id = body.get("original_content_asset_id")
        if original_content_asset_id is not None:
            original_content_asset_id = require_uuid(original_content_asset_id, "original_content_asset_id")
        contract_id = require_uuid(body["contract_id"], "contract_id") if body.get("contract_id") else None
        publication_id = require_uuid(body["publication_id"], "publication_id") if body.get("publication_id") else None
        payment_id = require_uuid(body["payment_id"], "payment_id") if body.get("payment_id") else None
        service_id = require_uuid(body["contract_service_id"], "contract_service_id") if body.get("contract_service_id") else None
        origin = body.get("service_origin")
        contact_consent = require_uuid(body["contact_consent_id"], "contact_consent_id") if body.get("contact_consent_id") else None
        delivery_id = require_uuid(body["delivery_id"], "delivery_id") if body.get("delivery_id") else None
        activity_id = require_uuid(body["activity_id"], "activity_id") if body.get("activity_id") else None
        if activity_id and origin != "consented_event_followup":
            raise ValidationError("an activity is only used for event follow-up", field_name="activity_id")
        if origin is not None and (
            not isinstance(origin, str) or origin not in ADVISORY_ORIGINS or category not in {"contract", "research_question", "other"}
        ):
            raise ValidationError("service_origin is incompatible with the category", field_name="service_origin")
        if contact_consent and origin != "consented_event_followup":
            raise ValidationError("contact consent is only used for event follow-up", field_name="contact_consent_id")
        involves_contract = origin in {"contract_service", "annual_review"} or service_id or (origin == "professional_request" and contract_id)
        now = self._clock()

        def authorize(_state: StoreState) -> None:
            if context.principal_type == "customer" and requested_customer_id is not None and requested_customer_id != context.customer_id:
                raise ForbiddenError("customer cannot open a case for another customer", code="customer_mismatch")
            if origin and context.principal_type == "customer" and (origin != "professional_request" or category != "research_question"):
                raise ForbiddenError("customer may only open their own professional request")
            if involves_contract and origin == "annual_review" and context.principal_type != "staff":
                raise ForbiddenError("manual intake requires a staff principal")

        def mutate(state: StoreState) -> _Outcome:
            if original_content_asset_id is not None and not self.object_assets.exists(context.tenant_id, original_content_asset_id):
                raise ValidationError("original_content_asset_id does not exist", code="evidence_not_found", field_name="original_content_asset_id")
            effective_service_id = service_id
            if involves_contract:
                service = self.service_evidence.contracted_service(
                    context.tenant_id, customer_id, contract_id, self._clock(), service_id,
                ) if self.service_evidence and customer_id and contract_id else None
                if not service:
                    raise ConflictError("active service for this customer and contract is required", code="contract_service_unavailable")
                if origin == "annual_review":
                    # The public intake has no authoritative obligation/cycle. Keep
                    # UX4's unclassified manual control only in isolated fake setups.
                    if (self.annual_review_source is not None or not self._synthetic
                            or not getattr(self.service_evidence, "is_fake", False)):
                        raise ConflictError("use the contract obligation intake", code="annual_obligation_required")
                    effective_service_id = service.contract_service_id
            if activity_id:
                self._follow_up_activity(state, context.tenant_id, activity_id, customer_id, contact_consent)
            if origin == "consented_event_followup" and (
                self.service_evidence is None or not customer_id or not contact_consent
                or not self.service_evidence.contact_consent(context.tenant_id, customer_id, contact_consent)
            ):
                raise ConflictError("verified current contact consent is required", code="service_contact_consent_required")
            if origin == "consented_event_followup" and not activity_id:
                raise ConflictError("confirmed attendance is required", code="activity_attendance_unconfirmed")
            delivery = self._original_delivery(context.tenant_id, customer_id, delivery_id, publication_id, category)
            if origin == "annual_review":
                for (tenant, _), existing in state.cases.items():
                    if (tenant == context.tenant_id and existing.service_origin == origin
                            and existing.contract_id == contract_id and existing.customer_id == customer_id
                            and existing.contract_service_id in {None, effective_service_id}):
                        return self._case_outcome(existing, context, 200, state)
            case = self._open_case(
                state, context, now, correlation_id, idempotency_key, customer_id=customer_id,
                intake_channel=intake_channel, category=category, subject=subject, description=description,
                priority=priority, contract_id=contract_id, publication_id=publication_id, payment_id=payment_id,
                original_content_asset_id=original_content_asset_id, origin=origin, contact_consent=contact_consent,
                service_id=effective_service_id,
            )
            case.activity_id = activity_id
            if delivery:
                case.delivery_id, case.delivery_state, case.delivery_affected_at = delivery.id, delivery.state, now
            return self._case_outcome(case, context, 201, state)

        return self._run_command(context, "create_service_case", idempotency_key, body, correlation_id, mutate, authorize=authorize)

    def _original_delivery(
        self, tenant_id: str, customer_id: str | None, delivery_id: str | None, publication_id: str | None, category: str,
    ) -> OwnedFact | None:
        """The delivery the customer already has, so staff do not ask for it or send another one."""
        if not delivery_id and not (category == "access" and publication_id):
            return None
        found = None
        if customer_id and self.sources:
            try:
                found = self.sources.delivery(
                    tenant_id, customer_id, **({"delivery_id": delivery_id} if delivery_id else {"publication_id": publication_id}))
            except OSError as exc:
                if delivery_id:
                    raise DependencyUnavailableError("the delivery record is unavailable") from exc
        if delivery_id and (found is None or found.customer_id != customer_id):
            raise ValidationError("this delivery does not belong to the customer", code="delivery_not_found", field_name="delivery_id")
        return found

    def _open_case(
        self, state: StoreState, context: ActorContext, now: datetime, correlation_id: str, idempotency_key: str,
        *, customer_id: str | None, intake_channel: str, category: str, subject: str, description: str,
        priority: str, contract_id: str | None, service_id: str | None, origin: str | None,
        publication_id: str | None = None, payment_id: str | None = None, original_content_asset_id: str | None = None,
        contact_consent: str | None = None, annual_review: AnnualReview | None = None,
    ) -> ServiceCase:
        case_id = new_id()
        case_number = self._unique_case_number(state, context.tenant_id)
        first_due = now + timedelta(hours=_FIRST_RESPONSE_HOURS[priority])
        resolution_due = now + timedelta(hours=_RESOLUTION_HOURS[priority])
        case = ServiceCase(
            id=case_id,
            tenant_id=context.tenant_id,
            case_number=case_number,
            version=1,
            created_at=now,
            updated_at=now,
            status="new",
            customer_id=customer_id,
            intake_channel=intake_channel,
            category=category,
            subject=subject,
            description=description,
            priority=priority,
            sla_policy_version=SLA_POLICY_VERSION,
            first_response_due_at=first_due,
            resolution_due_at=resolution_due,
            contract_id=contract_id,
            publication_id=publication_id,
            payment_id=payment_id,
            original_content_asset_id=original_content_asset_id, service_origin=origin,
            contact_consent_id=contact_consent, opening_actor_id=context.actor_id, contract_service_id=service_id,
            annual_review=annual_review,
        )
        state.cases[(context.tenant_id, case_id)] = case
        state.case_number_index[(context.tenant_id, case_number)] = case_id
        sla_event_id = new_id()
        state.sla_events[(context.tenant_id, sla_event_id)] = SlaEvent(
            id=sla_event_id, tenant_id=context.tenant_id, case_id=case_id, action="started",
            occurred_at=now, actor_id=context.actor_id, reason_code="case_opened",
        )
        self._emit(
            state, event_type="support.case_opened", tenant_id=context.tenant_id,
            aggregate_type="service_case", aggregate_id=case_id, aggregate_version=1,
            correlation_id=correlation_id, idempotency_key=f"{idempotency_key}:case-opened",
            payload={"case_id": case_id, "customer_id": customer_id, "category": category, "priority": priority},
            now=now, causation_id=annual_review.event_id if annual_review else None,
        )
        return case

    def receive_annual_review_due(
        self, context: ActorContext, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Internal M02 event, also accepted when relayed unchanged by M10."""
        correlation_id = self._correlation(correlation_id)
        self._check_access(context, "receive_annual_review_due", correlation_id, lambda: self._authorize_annual_review_ingest(context))
        names = {"event_id", "contract_id", "obligation_id", "cycle_id", "due_at"}
        self._body(body, names, names)
        event_id = require_uuid(body["event_id"], "event_id")
        key = (context.tenant_id, require_uuid(body["contract_id"], "contract_id"),
               require_uuid(body["obligation_id"], "obligation_id"), require_uuid(body["cycle_id"], "cycle_id"))
        due_at = self._parse_time(body["due_at"], "due_at")
        if expected_version is None:
            raise PreconditionRequiredError("the annual obligation version is required")
        if type(expected_version) is not int or expected_version < 1:
            raise ValidationError("invalid annual obligation version")
        request = {**body, "source_version": expected_version}
        target: list[tuple[str, str | None]] = [("service_case", None)]

        def mutate(state: StoreState) -> _Outcome:
            now = self._clock()
            inbox_key = (context.tenant_id, "M13", "M02", event_id)
            seen = state.inbox.get(inbox_key)
            digest = canonical_hash(request)
            case_id = state.annual_review_cases.get(key)
            if case_id is not None:
                target[0] = ("service_case", case_id)
            result_code = "existing" if case_id else "opened"
            if seen:
                if seen.payload_sha256 != digest or not case_id:
                    raise ConflictError("event identity conflict", code="inbox_payload_mismatch")
            else:
                fact = verified_obligation(self.annual_review_source, self.service_evidence, key, now)
                self._cas(fact.version, expected_version)
                if fact.due_at != due_at:
                    raise ConflictError("clarify the due date with M02", code="annual_dates_require_clarification")
                if case_id:
                    existing = self._stored_case(state, context.tenant_id, case_id)
                    if not existing.annual_review:
                        raise ConflictError("reconcile the original obligation", code="annual_obligation_changed")
                    if existing.annual_review.reconcile(event_id, fact):
                        existing.version += 1
                        existing.updated_at = now
                        result_code = "corrected"
                else:
                    if any(
                        tenant == context.tenant_id and row.service_origin == "annual_review"
                        and row.annual_review is None and row.contract_id == fact.contract_id
                        and row.contract_service_id in {None, fact.contract_service_id}
                        for (tenant, _), row in state.cases.items()
                    ):
                        raise ConflictError("classify the historical review first", code="annual_review_unclassified")
                    opened = self._open_case(
                        state, context, now, correlation_id, f"annual-{event_id}", customer_id=fact.customer_id,
                        intake_channel="web", category="contract", subject="契約年度回顧", description="契約年度回顧義務到期",
                        priority="normal", contract_id=fact.contract_id, service_id=fact.contract_service_id,
                        origin="annual_review", annual_review=AnnualReview(fact, event_id),
                    )
                    state.annual_review_cases[key] = opened.id
                    target[0] = ("service_case", opened.id)
                state.inbox[inbox_key] = InboxReceipt(
                    context.tenant_id, "M13", "M02", event_id, "contract.annual_review_due", digest,
                    fact.obligation_id, fact.version, "applied", result_code, now,
                )
            case = self._stored_case(state, context.tenant_id, state.annual_review_cases[key])
            if not case.annual_review or case.annual_review.original.key != key:
                raise ConflictError("review index mismatch", code="annual_obligation_mismatch")
            # A relay gets a stable link, never the staff timeline or cost evidence.
            value = {"case_id": case.id, "event_id": event_id, "obligation_id": key[2], "cycle_id": key[3],
                     "source_version": expected_version, "initial_due_at": wire_time(case.annual_review.original.due_at),
                     "version": case.version}
            return _Outcome(value, 200 if case_id else 201, "service_case", case.id, case.version)

        return self._run_command(
            context, "receive_annual_review_due", idempotency_key, request, correlation_id, mutate,
            rejection_target=lambda: target[0],
        )

    def get_annual_review(
        self, context: ActorContext, case_id: str, *, correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_case_staff_principal(context)
        case_id = require_uuid(case_id, "case_id")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            case = self._stored_case(state, context.tenant_id, case_id)
            if not case.annual_review or not self._can_read_case_as_staff(context, case):
                raise NotFoundError("resource was not found")
            self._audit(state, context, "get_annual_review", "service_case", case.id, case.version, correlation_id, "succeeded")
            return ServiceResponse(case.annual_review.to_api(case), 200, self._etag(case.version))

        return self.repository.atomic(query, scope=Scope(context.tenant_id))

    def update_annual_review(
        self, context: ActorContext, case_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Record a slot or a verified unanswered invitation, never a completion."""
        correlation_id = self._correlation(correlation_id)

        def check_access() -> None:
            self._authorize_case_staff_principal(context)
            self._authorize_staff(context, _SERVICE_STAFF)

        self._check_access(context, "update_annual_review", correlation_id, check_access, aggregate_id=self._safe_uuid(case_id))
        case_id = require_uuid(case_id, "case_id")
        self._body(body, {"action", "appointment_at", "reason", "notice_id"}, {"action"})
        action = body["action"]
        if action not in ("scheduled", "rescheduled", "no_response"):
            raise ValidationError("invalid review action", field_name="action")
        fields = {"action", "notice_id"} if action == "no_response" else {"action", "appointment_at"}
        if action == "rescheduled":
            fields.add("reason")
        self._body(body, fields, fields)
        reason = body.get("reason")
        if action == "rescheduled" and (not isinstance(reason, str) or not reason.strip() or len(reason) > 200):
            raise ValidationError("rescheduling requires a reason", field_name="reason")
        if expected_version is None:
            raise PreconditionRequiredError("If-Match is required")
        if type(expected_version) is not int or expected_version < 1:
            raise ValidationError("invalid case version")

        def mutate(state: StoreState) -> _Outcome:
            case = self._stored_case(state, context.tenant_id, case_id)
            review = case.annual_review
            if not review:
                raise NotFoundError("resource was not found")
            self._cas(case.version, expected_version)
            now = self._clock()
            if case.status in {"resolved", "closed"} or review.status == "completed":
                raise ConflictError("review ended", code="annual_review_ended")
            self._verify_current_review(review, now)
            last = review.history[-1] if review.history else None
            if action == "no_response":
                if not last or last.action not in {"scheduled", "rescheduled"}:
                    raise ConflictError("a current invitation is required", code="annual_invitation_required")
                notice_id = require_uuid(body["notice_id"], "notice_id")
                notice = next((n for n in self._case_notices(state, case)
                               if n.asset_id == notice_id and n.occurred_at >= last.recorded_at), None)
                if any(step.notice_id == notice_id for step in review.history):
                    raise ConflictError("invitation already used", code="customer_notice_stale")
                self._validate_claim(state, case, "customer_no_response", None, notice, now)
                step = ReviewStep(action, context.actor_id, now, case.assignee_id, last.appointment_at, notice_id=notice_id)
                case.status = "waiting_customer"
            else:
                slot = self._parse_time(body["appointment_at"], "appointment_at")
                if slot <= now or slot >= review.current.valid_until:
                    raise ValidationError("appointment outside the remaining term", field_name="appointment_at")
                # Another adviser may take over the time already agreed with the customer.
                same = last and slot == last.appointment_at and last.assignee_id == case.assignee_id
                if (action == "scheduled") != (last is None) or same:
                    raise ConflictError("check the existing appointment", code="annual_appointment_conflict")
                self._check_review_slot(state, case, slot)
                step = ReviewStep(action, context.actor_id, now, case.assignee_id, slot, reason)
                case.status = "assigned"
            review.history.append(step)
            case.updated_at = now
            case.version += 1
            return _Outcome(review.to_api(case), 200, "service_case", case.id, case.version)

        request = {"case_id": case_id, "version": expected_version, **body}
        return self._run_command(context, "update_annual_review", idempotency_key, request, correlation_id, mutate, aggregate_id=case_id)

    def _verify_current_review(self, review: AnnualReview, now: datetime) -> None:
        fact = verified_obligation(self.annual_review_source, self.service_evidence, review.original.key, now)
        if fact != review.current:
            raise ConflictError("reconcile the original obligation", code="annual_obligation_changed")

    def list_service_cases(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        work_queue: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_case_staff_principal(context)
        if work_queue is not None and work_queue not in {"advisory", "support"}:
            raise ValidationError("queue is not a recognised work queue", field_name="queue")
        if state_filter is not None and state_filter not in CASE_STATES:
            raise ValidationError("state is not a recognised case state", field_name="state")
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        offset = 0
        if cursor is not None:
            try:
                offset = int(cursor)
                assert offset >= 0
            except (ValueError, AssertionError) as exc:
                raise ValidationError("cursor is invalid", field_name="cursor") from exc
        as_of = as_of or self._clock()
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> _Outcome:
            matches = [
                case for (tenant, _), case in state.cases.items()
                if tenant == context.tenant_id and case.created_at <= as_of and (state_filter is None or case.status == state_filter)
                and (work_queue is None or case.work_queue == work_queue)
                and self._can_read_case_as_staff(context, case)
            ]
            matches.sort(key=lambda case: (case.first_response_due_at, case.created_at, case.id))
            page = matches[offset:offset + limit]
            next_cursor = str(offset + limit) if offset + limit < len(matches) else None
            value = {
                "items": [case.to_api(self._case_actions(case, context, state)) for case in page],
                "next_cursor": next_cursor,
                "as_of": wire_time(as_of),
                "total_estimate": len(matches),
            }
            self._audit(state, context, "list_service_cases", "service_case", None, None, correlation_id, "succeeded")
            return _Outcome(value, 200, "service_case", None, None)

        outcome = self.repository.atomic(query, scope=Scope(context.tenant_id))
        return ServiceResponse(outcome.value, outcome.status)

    def get_service_case(self, context: ActorContext, case_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        case_id = require_uuid(case_id, "case_id")
        self._authorize_case_staff_principal(context)
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            case = self._stored_case(state, context.tenant_id, case_id)
            if not self._can_read_case_as_staff(context, case):
                raise NotFoundError("resource was not found")
            self._audit(state, context, "get_service_case", "service_case", case.id, case.version, correlation_id, "succeeded")
            block, notice = self._closure_state(state, case, context)
            value = case.to_api(self._case_actions(case, context, state, (block, notice)))
            value["context"] = self._case_context(state, case, context)
            capability = self._required_qualification(case)
            if self._is_assigned_specialist(context, case):
                value["handoff_context_asset_id"] = case.escalation_evidence_asset_id
            if capability and self._authorized(context, _SERVICE_STAFF) and case.status not in {"resolved", "closed"}:
                value["eligible_handlers"] = [
                    {"actor_id": handler.actor_id, "label": handler.label}
                    for handler in self._qualified_options(case, capability, state, initiating_actor=context.actor_id)
                ]
            return ServiceResponse(value, 200, self._etag(case.version), closure_block=block, notice=notice)

        return self.repository.atomic(query, scope=Scope(context.tenant_id))

    def list_case_interactions(
        self,
        context: ActorContext,
        case_id: str,
        *,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """List a case's cross-channel interactions in deterministic time order.

        Staff receive the evidence-bearing record.  Customers receive only their
        own case's non-internal interaction projection, never asset references,
        staff identifiers or internal publication links.
        """
        case_id = require_uuid(case_id, "case_id")
        offset = self._page_offset(cursor, limit)
        as_of = as_of or self._clock()
        correlation_id = self._correlation(correlation_id)
        # Authorize non-customer principals before the case lookup.  Otherwise
        # an unauthorized caller can distinguish an existing case (403 after
        # authorization) from an absent case (404 from _stored_case).
        self._authorize_case_timeline_principal(context)

        def query(state: StoreState) -> _Outcome:
            case = self._stored_case(state, context.tenant_id, case_id)
            self._authorize_case_timeline_reader(context, case)
            use_safe_projection = self._safe_timeline_projection(context)
            interactions = [
                interaction for (tenant, _), interaction in state.interactions.items()
                if tenant == context.tenant_id
                and interaction.case_id == case.id
                and interaction.created_at <= as_of
                and (
                    not use_safe_projection or interaction.direction != "internal"
                )
            ]
            interactions.sort(key=lambda interaction: (interaction.occurred_at, interaction.id))
            page = interactions[offset:offset + limit]
            if use_safe_projection:
                items = [interaction.to_customer_timeline_api() for interaction in page]
            else:
                items = [interaction.to_api(self._interaction_actions(context)) for interaction in page]
            value = self._page_value(items, offset, limit, len(interactions), as_of)
            self._audit(state, context, "list_case_interactions", "service_case", case.id, case.version, correlation_id, "succeeded")
            return _Outcome(value, 200, "service_case", case.id, case.version)

        outcome = self.repository.atomic(query, scope=Scope(context.tenant_id))
        return ServiceResponse(outcome.value, outcome.status)

    def list_case_responses(
        self,
        context: ActorContext,
        case_id: str,
        *,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """List drafts, approvals and dispatches as one case response timeline.

        A draft or approval is not customer-facing content.  The customer view is
        therefore restricted to the customer's own dispatches after a provider
        reports sent/delivered, and intentionally excludes all workflow evidence.
        """
        case_id = require_uuid(case_id, "case_id")
        offset = self._page_offset(cursor, limit)
        as_of = as_of or self._clock()
        correlation_id = self._correlation(correlation_id)
        # Keep the same pre-lookup gate as the interaction timeline so either
        # endpoint has an identical non-customer existence-oracle boundary.
        self._authorize_case_timeline_principal(context)

        def query(state: StoreState) -> _Outcome:
            case = self._stored_case(state, context.tenant_id, case_id)
            self._authorize_case_timeline_reader(context, case)
            if self._safe_timeline_projection(context):
                drafts_by_id = {
                    draft.id: draft
                    for (tenant, _), draft in state.response_drafts.items()
                    if tenant == context.tenant_id and draft.case_id == case.id
                }
                dispatches = [
                    dispatch for (tenant, _), dispatch in state.response_dispatches.items()
                    if tenant == context.tenant_id
                    and dispatch.case_id == case.id
                    and dispatch.customer_id == case.customer_id
                    and dispatch.customer_visible_at() <= as_of
                    and dispatch.status in _CUSTOMER_VISIBLE_DISPATCH_STATES
                ]
                dispatches.sort(key=lambda dispatch: (dispatch.customer_visible_at(), dispatch.id))
                page = dispatches[offset:offset + limit]
                value = self._page_value(
                    [
                        dispatch.to_customer_timeline_api(
                            drafts_by_id[dispatch.draft_id].text or "",
                        )
                        for dispatch in page
                    ],
                    offset,
                    limit,
                    len(dispatches),
                    as_of,
                )
            else:
                timeline: list[tuple[datetime, str, dict[str, Any]]] = []
                drafts_by_id = {
                    draft.id: draft
                    for (tenant, _), draft in state.response_drafts.items()
                    if tenant == context.tenant_id and draft.case_id == case.id and draft.created_at <= as_of
                }
                for draft in drafts_by_id.values():
                    timeline.append((
                        draft.created_at,
                        draft.id,
                        {
                            "id": draft.id,
                            "record_type": "draft",
                            "occurred_at": wire_time(draft.created_at),
                            "channel": None,
                            "draft": draft.to_api(self._draft_actions(draft, context)),
                            "approval": None,
                            "response": None,
                        },
                    ))
                for (tenant, _), approval in state.response_approvals.items():
                    draft = drafts_by_id.get(approval.draft_id)
                    if tenant != context.tenant_id or draft is None or approval.approved_at > as_of:
                        continue
                    timeline.append((
                        approval.approved_at,
                        approval.id,
                        {
                            "id": approval.id,
                            "record_type": "approval",
                            "occurred_at": wire_time(approval.approved_at),
                            "channel": None,
                            "draft": None,
                            "approval": approval.to_api([]),
                            "response": None,
                        },
                    ))
                for (tenant, _), dispatch in state.response_dispatches.items():
                    if tenant != context.tenant_id or dispatch.case_id != case.id or dispatch.created_at > as_of:
                        continue
                    timeline.append((
                        dispatch.created_at,
                        dispatch.id,
                        {
                            "id": dispatch.id,
                            "record_type": "response",
                            "occurred_at": wire_time(dispatch.created_at),
                            "channel": dispatch.channel,
                            "draft": None,
                            "approval": None,
                            "response": dispatch.to_api(self._dispatch_actions(dispatch, context)),
                        },
                    ))
                timeline.sort(key=lambda entry: (entry[0], entry[1]))
                page = timeline[offset:offset + limit]
                value = self._page_value([entry[2] for entry in page], offset, limit, len(timeline), as_of)
            self._audit(state, context, "list_case_responses", "service_case", case.id, case.version, correlation_id, "succeeded")
            return _Outcome(value, 200, "service_case", case.id, case.version)

        outcome = self.repository.atomic(query, scope=Scope(context.tenant_id))
        return ServiceResponse(outcome.value, outcome.status)

    def _fulfillment_rows(
        self, state: StoreState, context: ActorContext, case_id: str, as_of: datetime,
    ) -> tuple[ServiceCase, list[FulfillmentRecord]]:
        case = self._stored_case(state, context.tenant_id, case_id)
        if case.tenant_id != context.tenant_id or case.id != case_id or not self._can_read_case_as_staff(context, case):
            raise NotFoundError("resource was not found")
        rows = [
            row for (tenant, _), row in state.fulfillments.items()
            if tenant == context.tenant_id == row.tenant_id and row.case_id == case.id and row.recorded_at <= as_of
        ]
        return case, rows

    def get_service_costs(
        self, context: ActorContext, case_id: str, *, revision: str | None = None, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Internal S14.3 query. The public fulfillment page never carries rates."""
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            case, rows = self._fulfillment_rows(state, context, case_id, self._clock())
            data = CostEvidence(state).query(case, rows, self.finance_costs, revision)
            self._audit(state, context, "get_service_costs", "service_case", case.id, case.version, correlation_id, "succeeded")
            return ServiceResponse(data)

        try:
            self._authorize_case_staff_principal(context)
            self._authorize_staff(context, _SERVICE_SUPERVISOR)
            if "service_cost:read" not in context.scopes:
                raise ForbiddenError("service cost permission is required")
            case_id = require_uuid(case_id, "case_id")
            return self.repository.atomic(query, scope=Scope(context.tenant_id))
        except DomainError as exc:
            self._record_rejection(context, "get_service_costs", correlation_id, exc.code, aggregate_id=None)
            raise

    def list_service_fulfillments(
        self, context: ActorContext, case_id: str, *, cursor: str | None = None,
        limit: int = 50, as_of: datetime | None = None, correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_case_staff_principal(context)
        case_id = require_uuid(case_id, "case_id")
        offset = self._page_offset(cursor, limit)
        as_of = as_of or self._clock()
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            case, rows = self._fulfillment_rows(state, context, case_id, as_of)
            rows.sort(key=lambda row: (row.occurred_at, row.recorded_at, row.id))
            replaced = {row.corrects_id: row.id for row in rows}
            self._audit(state, context, "list_service_fulfillments", "service_case", case.id, case.version, correlation_id, "succeeded")
            return ServiceResponse(self._page_value(
                [row.to_api(self._fulfillment_actions(state, row, context), replaced.get(row.id)) for row in rows[offset:offset + limit]],
                offset, limit, len(rows), as_of,
            ))

        return self.repository.atomic(query, scope=Scope(context.tenant_id))

    def record_service_fulfillment(
        self, context: ActorContext, case_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(
            context, "record_service_fulfillment", correlation_id,
            lambda: self._authorize_case_staff_principal(context),
            aggregate_id=self._safe_uuid(case_id),
        )
        case_id = require_uuid(case_id, "case_id")
        required = {"occurred_at", "minutes_spent", "outcome", "outcome_summary"}
        self._body(body, required | {"publication_id", "contract_service_id", "work_source_id", "time_correction_reason"}, required)
        minutes = self._minutes(body["minutes_spent"])
        source_id = require_text(body["work_source_id"], "work_source_id", 200) if body.get("work_source_id") else None
        correction = (require_text(body["time_correction_reason"], "time_correction_reason", 400)
                      if body.get("time_correction_reason") else None)
        outcome = body["outcome"]
        if not isinstance(outcome, str) or outcome not in OUTCOMES:
            raise ValidationError("outcome is unsupported", field_name="outcome")
        summary = body["outcome_summary"]
        if not isinstance(summary, str) or not summary.strip() or len(summary) > 2000:
            raise ValidationError("outcome_summary must contain 1 to 2000 characters", field_name="outcome_summary")
        at = self._parse_time(body["occurred_at"], "occurred_at")
        now = self._clock()
        if at > now:
            raise ValidationError("actual work cannot be recorded in the future", field_name="occurred_at")
        publication_id = require_uuid(body["publication_id"], "publication_id") if body.get("publication_id") else None
        service_id = require_uuid(body["contract_service_id"], "contract_service_id") if body.get("contract_service_id") else None

        def authorize(state: StoreState) -> None:
            case = self._case_visible_to_staff(state, context, case_id)
            if case is None or not self._can_record_fulfillment(context, case):
                raise ForbiddenError("actor cannot record work for this case", code="case_fulfillment_not_authorized")

        def mutate(state: StoreState) -> _Outcome:
            case = self._stored_case(state, context.tenant_id, case_id)
            self._cas(case.version, expected_version)
            review = case.annual_review
            if review:
                if not self._review_ready(case) or at < review.history[-1].appointment_at:
                    raise ConflictError("review requires an active appointment", code="annual_review_not_scheduled")
                self._verify_current_review(review, now)
            session = self._work_session(state, context, case, source_id, minutes, at, correction) if source_id else None
            administrative = case.work_queue == "support"
            if administrative and outcome == "review_completed":
                raise ValidationError("this outcome needs a contract service", field_name="outcome")
            if self.service_evidence is None and not (administrative and publication_id is None):
                raise DependencyUnavailableError("contract and publication evidence is unavailable")
            contract_service_id = case.contract_service_id or service_id
            if case.contract_service_id and service_id and service_id != case.contract_service_id:
                raise ConflictError("service line differs from the case reference", code="contract_service_mismatch")
            # Billing, login and complaint work is paid for by the case, not by the customer's contract service.
            service = None if administrative else self.service_evidence.contracted_service(
                context.tenant_id, case.customer_id, case.contract_id, at, contract_service_id,
            )
            if service is None and not administrative:
                raise ConflictError("active service for this customer and contract is required", code="contract_service_unavailable")
            if review and (service.contract_service_id != review.original.contract_service_id
                           or service.entitlement_id != review.original.entitlement_id):
                raise ConflictError("review entitlement changed", code="annual_obligation_mismatch")
            if outcome == "research_explained":
                if not self._is_assigned_specialist(context, case) or self._required_qualification(case) != INVESTMENT:
                    raise ForbiddenError("research explanation requires the assigned qualified analyst")
                if publication_id is None:
                    raise ValidationError("research explanation requires approved research", field_name="publication_id")
            report_version_id = None
            if publication_id:
                report_version_id = self.service_evidence.published_report(context.tenant_id, case.customer_id, publication_id, at)
                if report_version_id is None:
                    raise ValidationError("publication must be approved and available to this customer", field_name="publication_id")
            answers = bool(publication_id and case.research_request and case.research_request.state == "pending"
                           and self._answers_request(case, publication_id))
            if (outcome == "research_explained" and case.research_request
                    and case.research_request.state == "pending" and not answers):
                raise ConflictError("the requested research is not published yet", code="research_pending")
            record = FulfillmentRecord(
                new_id(), context.tenant_id, case.id, case.contract_id, service.contract_service_id if service else None,
                service.entitlement_id if service else None,
                context.actor_id, at, now, minutes, outcome, summary, publication_id, report_version_id,
                work_source_id=source_id, source_minutes=session.minutes if session else None,
                correction_reason=correction if session else None,
            )
            state.fulfillments[(context.tenant_id, record.id)] = record
            if review and outcome == "review_completed":
                review.history.append(ReviewStep(
                    "completed", context.actor_id, now, case.assignee_id,
                    review.history[-1].appointment_at, fulfillment_id=record.id,
                ))
            if answers:
                self._answer_request(case, publication_id, now)
            case.version += 1
            case.updated_at = now
            if administrative:
                return _Outcome(record.to_api(self._fulfillment_actions(state, record, context)), 201, "service_fulfillment", record.id, record.version)
            self._emit(
                state, event_type="support.service_fulfilled", tenant_id=context.tenant_id, aggregate_type="service_fulfillment",
                aggregate_id=record.id, aggregate_version=record.version, correlation_id=correlation_id,
                idempotency_key=f"{idempotency_key}:fulfilled", now=now, payload={
                    "fulfillment_id": record.id, "case_id": case.id, "contract_service_id": service.contract_service_id,
                    "minutes_spent": minutes, "outcome": outcome,
                },
            )
            return _Outcome(record.to_api(self._fulfillment_actions(state, record, context)), 201, "service_fulfillment", record.id, record.version)

        return self._run_command(context, "record_service_fulfillment", idempotency_key,
                                 {"case_id": case_id, **body}, correlation_id, mutate, authorize=authorize, aggregate_id=case_id)

    @staticmethod
    def _minutes(value: object) -> int:
        if type(value) is not int or not 1 <= value <= 1440:
            raise ValidationError("minutes_spent must be between 1 and 1440", field_name="minutes_spent")
        return value

    def _work_session(
        self, state: StoreState, context: ActorContext, case: ServiceCase, source_id: str, minutes: int, at: datetime,
        correction: str | None,
    ) -> WorkSession:
        """The call or meeting record supplies the time. Any difference needs the performer's reason."""
        session = next((row for row in self._sessions(case)
                        if row.source_id == source_id and row.actor_id == context.actor_id), None)
        if session is None:
            raise ValidationError("no such work record for this performer", code="work_source_unknown", field_name="work_source_id")
        if any(tenant == case.tenant_id and row.work_source_id == source_id for (tenant, _), row in state.fulfillments.items()):
            raise ConflictError("this work record was already counted", code="work_time_already_recorded")
        if (minutes, at) != (session.minutes, session.occurred_at) and not correction:
            raise ValidationError("explain why the time differs from its record", code="time_correction_reason_required",
                                  field_name="time_correction_reason")
        return session

    @staticmethod
    def _review_ready(case: ServiceCase) -> bool:
        review = case.annual_review
        return review is None or (
            case.status == "assigned" and review.status in {"scheduled", "rescheduled"}
            and review.history[-1].assignee_id == case.assignee_id
        )

    def _can_record_fulfillment(self, context: ActorContext, case: ServiceCase) -> bool:
        if context.principal_type != "staff" or not case.customer_id or case.joined_to_case_id:
            return False
        if case.work_queue == "advisory" and not case.contract_id:
            return False
        if self._required_qualification(case):
            return self._is_assigned_specialist(context, case)
        return self._authorized(context, _SERVICE_AGENT) and case.assignee_id in {None, context.actor_id}

    def add_case_interaction(
        self,
        context: ActorContext,
        case_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(
            context, "add_case_interaction", correlation_id,
            lambda: self._authorize_case_actor_principal(context, _SERVICE_AGENT),
            aggregate_id=self._safe_uuid(case_id),
        )
        case_id = require_uuid(case_id, "case_id")
        self._body(
            body,
            {"channel", "direction", "occurred_at", "content_asset_id", "summary", "publication_reference_ids",
             "recording_consent_evidence_id", "external_message_id"},
            {"channel", "direction", "occurred_at", "content_asset_id", "summary"},
        )
        channel = body["channel"]
        if channel not in INTAKE_CHANNELS:
            raise ValidationError("channel is not supported", field_name="channel")
        direction = body["direction"]
        if direction not in INTERACTION_DIRECTIONS:
            raise ValidationError("direction is not supported", field_name="direction")
        external_message_id = body.get("external_message_id")
        if external_message_id is not None and (
            context.principal_type != "staff" or direction != "inbound"
            or not isinstance(external_message_id, str) or not 1 <= len(external_message_id) <= 200
        ):
            raise ValidationError("external_message_id requires a staff-verified inbound interaction", field_name="external_message_id")
        message_key = (context.tenant_id, channel, external_message_id) if external_message_id is not None else None
        fingerprint = canonical_hash({"case_id": case_id, **body})
        occurred_at = self._parse_time(body["occurred_at"], "occurred_at")
        content_asset_id = require_uuid(body["content_asset_id"], "content_asset_id")
        summary = body["summary"]
        if not isinstance(summary, str) or not 1 <= len(summary) <= 4000:
            raise ValidationError("summary must be 1 to 4000 characters", field_name="summary")
        references = body.get("publication_reference_ids", [])
        if not isinstance(references, list) or len(references) > 20:
            raise ValidationError("publication_reference_ids must contain at most 20 items", field_name="publication_reference_ids")
        references = [require_uuid(value, "publication_reference_ids") for value in references]
        consent_ref = body.get("recording_consent_evidence_id")
        if channel in {"phone", "onsite"} and not consent_ref:
            raise ValidationError("recording_consent_evidence_id is required for phone or onsite interactions", field_name="recording_consent_evidence_id")
        if consent_ref is not None:
            consent_ref = require_uuid(consent_ref, "recording_consent_evidence_id")
        now = self._clock()

        def authorize(_state: StoreState) -> None:
            if context.principal_type == "customer" and direction != "inbound":
                raise ForbiddenError("a customer may only record inbound interactions", code="customer_direction_forbidden")

        def mutate(state: StoreState) -> _Outcome:
            if not self.object_assets.exists(context.tenant_id, content_asset_id):
                raise ValidationError("content_asset_id does not exist", code="evidence_not_found", field_name="content_asset_id")
            if consent_ref is not None and not self.object_assets.exists(context.tenant_id, consent_ref):
                raise ValidationError("recording_consent_evidence_id does not exist", code="evidence_not_found", field_name="recording_consent_evidence_id")
            case = self._stored_case(state, context.tenant_id, case_id)
            self._authorize_case_actor(context, case, _SERVICE_AGENT)
            if message_key and (previous := state.inbound_messages.get(message_key)):
                interaction_id, previous_fingerprint = previous
                if fingerprint != previous_fingerprint:
                    raise ConflictError("inbound message already belongs to a recorded interaction", code="inbound_message_conflict")
                interaction = state.interactions[(context.tenant_id, interaction_id)]
                return _Outcome(interaction.to_api([]), 201, "case_interaction", interaction.id, interaction.version)
            self._cas(case.version, expected_version)
            interaction = CaseInteraction(
                id=new_id(), tenant_id=context.tenant_id, case_id=case_id, version=1,
                created_at=now, updated_at=now, channel=channel, direction=direction,
                occurred_at=occurred_at, recorded_by=context.actor_id, content_asset_id=content_asset_id,
                summary=summary, publication_reference_ids=references, recording_consent_ref=consent_ref,
                external_message_id=external_message_id, round_id=case.round_id,
            )
            state.interactions[(context.tenant_id, interaction.id)] = interaction
            if message_key:
                state.inbound_messages[message_key] = (interaction.id, fingerprint)
            case.version += 1
            case.updated_at = now
            return _Outcome(
                interaction.to_api(self._interaction_actions(context)), 201, "case_interaction", interaction.id, interaction.version,
            )

        return self._run_command(
            context, "add_case_interaction", idempotency_key, {"case_id": case_id, **body}, correlation_id, mutate,
            authorize=authorize, aggregate_id=case_id,
        )

    def assign_service_case(
        self,
        context: ActorContext,
        case_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(
            context, "assign_service_case", correlation_id,
            lambda: self._authorize_staff(context, _SERVICE_SUPERVISOR),
            aggregate_id=self._safe_uuid(case_id),
        )
        case_id = require_uuid(case_id, "case_id")
        self._body(body, {"assignee_id", "reason_code", "effective_at"}, {"assignee_id", "reason_code"})
        assignee_id = require_uuid(body["assignee_id"], "assignee_id")
        reason_code = body["reason_code"]
        if not isinstance(reason_code, str) or not 1 <= len(reason_code) <= 80:
            raise ValidationError("reason_code must be 1 to 80 characters", field_name="reason_code")
        if body.get("effective_at") is not None:
            self._parse_time(body["effective_at"], "effective_at")
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            case = self._stored_case(state, context.tenant_id, case_id)
            self._cas(case.version, expected_version)
            if case.status == "closed":
                raise ConflictError("closed cases cannot be reassigned", code="case_closed")
            capability = self._required_qualification(case)
            if capability and case.status == "resolved":
                raise ConflictError("resolved specialist cases must be reopened before reassignment", code="case_already_closed")
            if capability and not self._handoff_queue_matches(case, case.escalated_queue):
                raise ConflictError("route the case to its specialist queue before assigning it", code="specialist_queue_required")
            self._set_case_assignee(case, assignee_id, capability, state, initiating_actor=case.handoff_actor_id)
            self._record_event(state, case, context, "assigned", reason_code, now)
            if capability or case.status in {"new", "triaged"}:
                case.status = "assigned"
            case.version += 1
            case.updated_at = now
            return self._case_outcome(case, context, 200, state)

        return self._run_command(context, "assign_service_case", idempotency_key, {"case_id": case_id, **body}, correlation_id, mutate, aggregate_id=case_id)

    def escalate_service_case(
        self,
        context: ActorContext,
        case_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(
            context, "escalate_service_case", correlation_id,
            lambda: self._authorize_staff(context, _SERVICE_AGENT),
            aggregate_id=self._safe_uuid(case_id),
        )
        case_id = require_uuid(case_id, "case_id")
        self._body(body, {"target_queue", "reason_code", "due_at", "minimum_necessary_context_asset_id", "target_actor_id"},
                   {"target_queue", "reason_code", "due_at", "minimum_necessary_context_asset_id"})
        target_actor_id = require_uuid(body["target_actor_id"], "target_actor_id") if body.get("target_actor_id") else None
        target_queue = body["target_queue"]
        if target_queue not in ESCALATION_QUEUES:
            raise ValidationError("target_queue is not supported", field_name="target_queue")
        reason_code = body["reason_code"]
        if not isinstance(reason_code, str) or not reason_code.strip() or len(reason_code) > 80:
            raise ValidationError("reason_code must be 1 to 80 characters", field_name="reason_code")
        due_at = self._parse_time(body["due_at"], "due_at")
        context_asset_id = require_uuid(body["minimum_necessary_context_asset_id"], "minimum_necessary_context_asset_id")
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            if not self.object_assets.exists(context.tenant_id, context_asset_id):
                raise ValidationError("minimum_necessary_context_asset_id does not exist", code="evidence_not_found", field_name="minimum_necessary_context_asset_id")
            case = self._stored_case(state, context.tenant_id, case_id)
            self._cas(case.version, expected_version)
            if case.status in {"resolved", "closed"}:
                raise ConflictError("resolved or closed cases cannot be escalated", code="case_already_closed")
            capability = self._required_qualification(case)
            if capability and not self._handoff_queue_matches(case, target_queue):
                # The existing restricted compliance escalation also accepts
                # cases with a possible investment issue for independent handling.
                if target_queue != "compliance" or target_actor_id is not None:
                    raise ValidationError("target queue is incompatible with the case", field_name="target_queue")
            if not capability and target_actor_id is not None:
                raise ValidationError("use the assignment command for general queues", field_name="target_actor_id")
            case.escalated_queue = target_queue
            case.escalated_due_at = due_at
            case.escalation_evidence_asset_id = context_asset_id
            case.handoff_actor_id = context.actor_id
            if capability:
                self._set_case_assignee(case, target_actor_id, capability, state, initiating_actor=context.actor_id)
            case.status = "assigned" if target_actor_id is not None else "waiting_internal"
            case.version += 1
            case.updated_at = now
            sla_event_id = new_id()
            state.sla_events[(context.tenant_id, sla_event_id)] = SlaEvent(
                id=sla_event_id, tenant_id=context.tenant_id, case_id=case_id, action="escalated",
                occurred_at=now, actor_id=context.actor_id, reason_code=reason_code,
                target_queue=target_queue, round_id=case.round_id,
                # A complaint review is ordinary work. Any other compliance referral may be a restricted matter.
                restricted=target_queue == "compliance" and case.category != "complaint",
            )
            if case.category == "complaint" and target_queue in {"service_supervisor", "compliance"} and case.customer_id:
                job_id = new_id()
                state.jobs[(context.tenant_id, job_id)] = Job(
                    id=job_id, tenant_id=context.tenant_id, kind="request_suppression",
                    payload={"customer_id": case.customer_id, "scope": "marketing", "reason_code": "major_complaint_escalation"},
                )
            self._emit(
                state, event_type="support.case_escalated", tenant_id=context.tenant_id,
                aggregate_type="service_case", aggregate_id=case_id, aggregate_version=case.version,
                correlation_id=correlation_id, idempotency_key=f"{idempotency_key}:case-escalated",
                payload={"case_id": case_id, "target_queue": target_queue, "due_at": wire_time(due_at)},
                now=now,
            )
            return self._case_outcome(case, context, 200, state)

        return self._run_command(context, "escalate_service_case", idempotency_key, {"case_id": case_id, **body}, correlation_id, mutate, aggregate_id=case_id)

    def draft_service_response(
        self,
        context: ActorContext,
        case_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(
            context, "draft_service_response", correlation_id,
            lambda: self._authorize_case_staff_principal(context),
            aggregate_id=self._safe_uuid(case_id),
        )
        case_id = require_uuid(case_id, "case_id")
        self._body(body, {"knowledge_version", "approved_source_refs", "intent", "requested_tone", "model_policy_version",
                          "text", "publication_id", "contains_new_advice"},
                   {"knowledge_version", "approved_source_refs", "intent", "requested_tone", "model_policy_version"})
        knowledge_version = body["knowledge_version"]
        if not isinstance(knowledge_version, str) or not 1 <= len(knowledge_version) <= 80:
            raise ValidationError("knowledge_version must be 1 to 80 characters", field_name="knowledge_version")
        refs = body["approved_source_refs"]
        if not isinstance(refs, list) or not 1 <= len(refs) <= 30:
            raise ValidationError("approved_source_refs must contain 1 to 30 items", field_name="approved_source_refs")
        refs = [require_uuid(value, "approved_source_refs") for value in refs]
        intent = body["intent"]
        if intent not in {"status", "procedure", "approved_report_explanation", "billing_explanation"}:
            raise ValidationError("intent is not supported", field_name="intent")
        if body["requested_tone"] not in {"professional", "concise"}:
            raise ValidationError("requested_tone is not supported", field_name="requested_tone")
        model_policy_version = body["model_policy_version"]
        if not isinstance(model_policy_version, str) or not 1 <= len(model_policy_version) <= 80:
            raise ValidationError("model_policy_version must be 1 to 80 characters", field_name="model_policy_version")
        text = require_text(body["text"], "text", 8000) if body.get("text") is not None else None
        publication_id = require_uuid(body["publication_id"], "publication_id") if body.get("publication_id") else None
        new_advice = body.get("contains_new_advice", False)
        if type(new_advice) is not bool:
            raise ValidationError("contains_new_advice must be true or false", field_name="contains_new_advice")
        if text is None and (publication_id or new_advice):
            raise ValidationError("these fields describe a written reply", field_name="text")
        now = self._clock()

        def authorize(state: StoreState) -> None:
            if text is None and self._is_service_agent(context):
                return  # Any agent can ask for a standard reply. The sources are checked before the case is looked up.
            case = self._case_visible_to_staff(state, context, case_id)
            if case is None or not self._can_draft(context, case, written=text is not None):
                raise ForbiddenError("this reply needs its assigned handler", code="case_draft_not_authorized")

        def mutate(state: StoreState) -> _Outcome:
            for ref in refs:
                if not self.knowledge_base.approved(context.tenant_id, knowledge_version, ref):
                    raise ValidationError("approved_source_refs must reference approved knowledge", code="source_ref_not_approved", field_name="approved_source_refs")
            case = self._stored_case(state, context.tenant_id, case_id)
            self._cas(case.version, expected_version)
            draft_id = new_id()
            if publication_id:
                self._require_usable(context.tenant_id, case.customer_id, [publication_id])
            if text is not None and case.escalated_queue != "compliance":
                if self._required_qualification(case) == INVESTMENT and not publication_id and not new_advice:
                    raise ValidationError("explain research from its formal version", field_name="publication_id")
                draft = ResponseDraft(
                    id=draft_id, tenant_id=context.tenant_id, case_id=case_id, version=1, created_at=now, updated_at=now,
                    status="requires_human" if new_advice else "drafted", created_by=context.actor_id,
                    knowledge_version=knowledge_version, model_version="manual", prompt_version="manual", source_refs=refs,
                    text=text, content_asset_id=self.object_assets.store(context.tenant_id, text), content_sha256=_text_sha256(text),
                    contains_new_investment_judgment=new_advice, publication_id=publication_id,
                )
            elif case.escalated_queue == "compliance":
                draft = ResponseDraft(
                    id=draft_id, tenant_id=context.tenant_id, case_id=case_id, version=1,
                    created_at=now, updated_at=now, status="blocked", created_by=context.actor_id,
                    knowledge_version=knowledge_version, model_version="manual", prompt_version="manual",
                    source_refs=refs,
                )
            else:
                result = self.assistant.draft({
                    "category": case.category, "intent": intent, "requested_tone": body["requested_tone"],
                    "knowledge_version": knowledge_version, "approved_source_refs": refs,
                })
                if result.requires_human or not result.text:
                    # baseline 0001_domains.sql CHECK requires content_asset_id
                    # whenever status is 'requires_human'; store an internal
                    # evidence marker (never shown as draft text) so the row
                    # stays valid without implying a usable draft exists.
                    placeholder = "requires_human: automation declined to draft a response for this case"
                    placeholder_asset_id = self.object_assets.store(context.tenant_id, placeholder)
                    draft = ResponseDraft(
                        id=draft_id, tenant_id=context.tenant_id, case_id=case_id, version=1,
                        created_at=now, updated_at=now, status="requires_human", created_by=context.actor_id,
                        knowledge_version=knowledge_version, model_version=self.assistant.model_version,
                        prompt_version=self.assistant.prompt_version, source_refs=refs,
                        content_asset_id=placeholder_asset_id, content_sha256=_text_sha256(placeholder),
                        contains_new_investment_judgment=result.contains_new_investment_judgment,
                    )
                else:
                    content_asset_id = self.object_assets.store(context.tenant_id, result.text)
                    draft = ResponseDraft(
                        id=draft_id, tenant_id=context.tenant_id, case_id=case_id, version=1,
                        created_at=now, updated_at=now, status="drafted", created_by=context.actor_id,
                        knowledge_version=knowledge_version, model_version=self.assistant.model_version,
                        prompt_version=self.assistant.prompt_version, source_refs=refs,
                        text=result.text, content_asset_id=content_asset_id, content_sha256=_text_sha256(result.text),
                        contains_new_investment_judgment=result.contains_new_investment_judgment,
                    )
            state.response_drafts[(context.tenant_id, draft_id)] = draft
            return _Outcome(draft.to_api(self._draft_actions(draft, context)), 202, "response_draft", draft.id, draft.version)

        return self._run_command(context, "draft_service_response", idempotency_key, {"case_id": case_id, **body}, correlation_id, mutate,
                                 authorize=authorize, aggregate_id=case_id)

    def resolve_service_case(
        self,
        context: ActorContext,
        case_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(
            context, "resolve_service_case", correlation_id,
            lambda: self._authorize_case_staff_principal(context),
            aggregate_id=self._safe_uuid(case_id),
        )
        case_id = require_uuid(case_id, "case_id")
        self._body(body, {"resolution_code", "resolution_summary", "customer_notice_evidence_id", "linked_refund_id", "follow_up_due_at"},
                   {"resolution_code", "resolution_summary", "customer_notice_evidence_id"})
        resolution_code = body["resolution_code"]
        if not isinstance(resolution_code, str) or not resolution_code.strip() or len(resolution_code) > 80:
            raise ValidationError("resolution_code must be 1 to 80 characters", field_name="resolution_code")
        resolution_code = resolution_code.strip()
        resolution_summary = body["resolution_summary"]
        notice_evidence_id = require_uuid(body["customer_notice_evidence_id"], "customer_notice_evidence_id")
        linked_refund_id = require_uuid(body["linked_refund_id"], "linked_refund_id") if body.get("linked_refund_id") else None
        follow_up_due_at = self._parse_time(body["follow_up_due_at"], "follow_up_due_at") if body.get("follow_up_due_at") else None
        now = self._clock()

        def authorize(state: StoreState) -> None:
            case = self._case_visible_to_staff(state, context, case_id)
            if case is None or not self._can_resolve_case(context, case):
                raise ForbiddenError("case requires its assigned specialist or authorized service agent", code="case_resolution_not_authorized")
            if expected_version is None:
                raise PreconditionRequiredError("If-Match is required")

        def mutate(state: StoreState) -> _Outcome:
            case = self._stored_case(state, context.tenant_id, case_id)
            self._cas(case.version, expected_version)
            if not isinstance(resolution_summary, str) or not resolution_summary.strip() or len(resolution_summary) > 4000:
                raise ValidationError("resolution_summary must be 1 to 4000 characters", field_name="resolution_summary")
            if not self.object_assets.exists(context.tenant_id, notice_evidence_id):
                raise ValidationError("customer_notice_evidence_id does not exist", code="evidence_not_found", field_name="customer_notice_evidence_id")
            if case.status == "closed":
                raise ConflictError("closed cases must be reopened before resolving again", code="case_closed")
            if case.status == "resolved":
                raise ConflictError("case is already resolved", code="case_already_resolved")
            if case.annual_review:
                if case.annual_review.status != "completed" and resolution_code != "customer_rejected":
                    raise ConflictError("annual review is still pending", code="annual_review_pending")
                if case.annual_review.status == "completed" and resolution_code in {
                    "customer_rejected", "customer_no_response", "withdrawn",
                }:
                    raise ConflictError("annual review already completed", code="annual_review_ended")
            refund_status = self._refund_result(state, case, linked_refund_id)
            block = self._task_block(state, case, decided=resolution_code in {"customer_rejected", "withdrawn"})
            if block is not None:
                raise block
            notices = self._case_notices(state, case)
            notice = next((row for row in notices if row.asset_id == notice_evidence_id), None)
            self._validate_claim(state, case, resolution_code, refund_status, notice, now)
            if notice is None:
                if notice_evidence_id in self._used_notices(state, case):
                    raise ConflictError("previous round notice", code="customer_notice_stale")
                raise ConflictError("no verified current notice", code="customer_notice_mismatch")
            effective_refund_id = linked_refund_id or self._known_refund(case)
            resolution = CaseResolution(
                id=new_id(), tenant_id=context.tenant_id, case_id=case_id, resolution_code=resolution_code,
                resolution_summary=resolution_summary.strip(), customer_notice_evidence_id=notice_evidence_id,
                resolved_by=context.actor_id, resolved_at=now, linked_refund_id=effective_refund_id,
                follow_up_due_at=follow_up_due_at,
            )
            state.case_resolutions[(context.tenant_id, resolution.id)] = resolution
            if case.annual_review and case.annual_review.status != "completed":
                case.annual_review.history.append(ReviewStep(
                    "declined", context.actor_id, now, case.assignee_id, notice_id=notice_evidence_id,
                ))
            case.status = "resolved"
            case.resolved_at = now
            case.resolution_code = resolution_code
            if effective_refund_id:
                case.linked_refund_id = effective_refund_id
            case.version += 1
            case.updated_at = now
            breached = bool(case.resolution_due_at and now > case.resolution_due_at)
            sla_event_id = new_id()
            state.sla_events[(context.tenant_id, sla_event_id)] = SlaEvent(
                id=sla_event_id, tenant_id=context.tenant_id, case_id=case_id,
                action="breached" if breached else "met", occurred_at=now,
                actor_id=context.actor_id, reason_code=resolution_code,
            )
            self._emit(
                state, event_type="support.case_resolved", tenant_id=context.tenant_id,
                aggregate_type="service_case", aggregate_id=case_id, aggregate_version=case.version,
                correlation_id=correlation_id, idempotency_key=f"{idempotency_key}:case-resolved",
                payload={"case_id": case_id, "customer_id": case.customer_id, "resolution_record_id": resolution.id},
                now=now,
            )
            return self._case_outcome(case, context, 200, state)

        return self._run_command(context, "resolve_service_case", idempotency_key, {"case_id": case_id, **body}, correlation_id, mutate, authorize=authorize, aggregate_id=case_id)

    def reopen_service_case(
        self,
        context: ActorContext,
        case_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(
            context, "reopen_service_case", correlation_id,
            lambda: self._authorize_case_actor_principal(context, _SERVICE_AGENT),
            aggregate_id=self._safe_uuid(case_id),
        )
        case_id = require_uuid(case_id, "case_id")
        self._body(body, {"reason_code", "note", "evidence_asset_ids"}, {"reason_code"})
        reason_code = body["reason_code"]
        if not isinstance(reason_code, str) or not reason_code.strip() or len(reason_code) > 80:
            raise ValidationError("reason_code must be 1 to 80 characters", field_name="reason_code")
        note = body.get("note")
        if note is not None and (not isinstance(note, str) or len(note) > 4000):
            raise ValidationError("note must be at most 4000 characters", field_name="note")
        evidence_ids = body.get("evidence_asset_ids", [])
        if not isinstance(evidence_ids, list) or len(evidence_ids) > 30:
            raise ValidationError("evidence_asset_ids must contain at most 30 items", field_name="evidence_asset_ids")
        evidence_ids = [require_uuid(value, "evidence_asset_ids") for value in evidence_ids]
        now = self._clock()

        def authorize(state: StoreState) -> None:
            case = self._stored_case(state, context.tenant_id, case_id)
            self._authorize_case_actor(context, case, _SERVICE_AGENT)
            if expected_version is None:
                raise PreconditionRequiredError("If-Match is required")

        def mutate(state: StoreState) -> _Outcome:
            case = self._stored_case(state, context.tenant_id, case_id)
            self._cas(case.version, expected_version)
            for asset_id in evidence_ids:
                if not self.object_assets.exists(context.tenant_id, asset_id):
                    raise ValidationError("evidence_asset_ids references an asset that does not exist", code="evidence_not_found", field_name="evidence_asset_ids")
            if case.status not in {"resolved", "closed"}:
                raise ConflictError("only resolved or closed cases can be reopened", code="case_not_resolved_or_closed")
            if case.joined_to_case_id:
                raise ConflictError("continue in the original case", code="case_joined_to_original")
            case.status = "reopened"
            case.version += 1
            case.updated_at = now
            sla_event_id = new_id()
            state.sla_events[(context.tenant_id, sla_event_id)] = SlaEvent(
                id=sla_event_id, tenant_id=context.tenant_id, case_id=case_id, action="reopened",
                occurred_at=now, actor_id=context.actor_id, reason_code=reason_code,
                note=note, evidence_asset_ids=evidence_ids, round_id=sla_event_id,
            )
            case.round_id = sla_event_id
            return self._case_outcome(case, context, 200, state)

        return self._run_command(context, "reopen_service_case", idempotency_key, {"case_id": case_id, **body}, correlation_id, mutate, authorize=authorize, aggregate_id=case_id)

    @staticmethod
    def _require_references(draft: ResponseDraft, references: list[str]) -> None:
        if draft.publication_id and draft.publication_id not in references:
            raise ConflictError("the reply must cite the research it rests on", code="approval_mismatch")

    # ---- response draft / dispatch commands ------------------------------

    def get_service_response_draft(self, context: ActorContext, draft_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        draft_id = require_uuid(draft_id, "draft_id")
        self._authorize_case_staff_principal(context)
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> _Outcome:
            draft = self._stored_draft(state, context.tenant_id, draft_id)
            if not self._authorized(context, _SERVICE_STAFF) and draft.created_by != context.actor_id:
                raise NotFoundError("response draft was not found")
            self._audit(state, context, "get_service_response_draft", "response_draft", draft.id, draft.version, correlation_id, "succeeded")
            return _Outcome(draft.to_api(self._draft_actions(draft, context)), 200, "response_draft", draft.id, draft.version)

        outcome = self.repository.atomic(query, scope=Scope(context.tenant_id))
        return ServiceResponse(outcome.value, outcome.status, self._etag(outcome.aggregate_version))

    def approve_service_response_draft(
        self,
        context: ActorContext,
        draft_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(
            context, "approve_service_response_draft", correlation_id,
            lambda: self._authorize_staff(context, _APPROVERS),
            aggregate_type="response_draft", aggregate_id=self._safe_uuid(draft_id),
        )
        draft_id = require_uuid(draft_id, "draft_id")
        self._body(
            body,
            {"draft_content_sha256", "decision", "approval_mode", "template_version", "policy_version", "reason_code", "publication_reference_ids", "valid_until"},
            {"draft_content_sha256", "decision", "approval_mode", "template_version", "policy_version", "reason_code", "publication_reference_ids", "valid_until"},
        )
        sha = body["draft_content_sha256"]
        if not _SHA_RE.fullmatch(sha):
            raise ValidationError("draft_content_sha256 must be a lowercase sha-256 hex digest", field_name="draft_content_sha256")
        decision = body["decision"]
        if decision not in {"approve", "reject"}:
            raise ValidationError("decision is not supported", field_name="decision")
        approval_mode = body["approval_mode"]
        if approval_mode not in APPROVAL_MODES:
            raise ValidationError("approval_mode is not supported", field_name="approval_mode")
        template_version = body["template_version"]
        if not isinstance(template_version, str) or not 1 <= len(template_version) <= 80:
            raise ValidationError("template_version must be 1 to 80 characters", field_name="template_version")
        policy_version = body["policy_version"]
        if not isinstance(policy_version, str) or not 1 <= len(policy_version) <= 80:
            raise ValidationError("policy_version must be 1 to 80 characters", field_name="policy_version")
        reason_code = body["reason_code"]
        if not isinstance(reason_code, str) or not 1 <= len(reason_code) <= 80:
            raise ValidationError("reason_code must be 1 to 80 characters", field_name="reason_code")
        references = body["publication_reference_ids"]
        if not isinstance(references, list) or len(references) > 20:
            raise ValidationError("publication_reference_ids must contain at most 20 items", field_name="publication_reference_ids")
        references = [require_uuid(value, "publication_reference_ids") for value in references]
        valid_until = self._parse_time(body["valid_until"], "valid_until")
        now = self._clock()
        if valid_until <= now:
            raise ValidationError("valid_until must be in the future", field_name="valid_until")
        target: list[tuple[str, str | None]] = [("response_draft", draft_id)]

        def mutate(state: StoreState) -> _Outcome:
            draft = self._stored_draft(state, context.tenant_id, draft_id)
            target[0] = ("service_case", draft.case_id)
            self._cas(draft.version, expected_version)
            if decision == "approve" and draft.status != "drafted":
                raise ConflictError("only a drafted response can be approved for sending", code="draft_not_ready")
            if draft.content_sha256 != sha:
                raise ConflictError("draft_content_sha256 does not match the current draft", code="draft_content_mismatch")
            if decision == "approve" and draft.contains_new_investment_judgment:
                raise ForbiddenError("a draft containing new investment judgment cannot be approved", code="new_investment_judgment_blocked")
            if decision == "approve":
                customer_id = self._stored_case(state, context.tenant_id, draft.case_id).customer_id
                self._require_references(draft, references)
                self._require_usable(context.tenant_id, customer_id, references)
            if approval_mode == "human_reviewed":
                if decision == "approve" and context.actor_id == draft.created_by:
                    raise ForbiddenError("the approver must differ from the drafter", code="maker_checker_violation")
            else:
                if decision == "approve" and not self._authorized(context, _LOW_RISK_TEMPLATE_APPROVERS):
                    raise ForbiddenError(
                        "approved_low_risk_template may only be recorded by the controlled policy service",
                        code="low_risk_template_requires_policy_service",
                    )
                case = self._stored_case(state, context.tenant_id, draft.case_id)
                if decision == "approve" and (
                    case.category in _LOW_RISK_TEMPLATE_BLOCKED_CATEGORIES or case.escalated_queue == "compliance"
                ):
                    raise ForbiddenError(
                        "approved_low_risk_template cannot authorize this case category",
                        code="low_risk_template_category_blocked",
                    )
            evidence_record = canonical_hash({
                "draft_id": draft_id, "decision": decision, "reviewer_id": context.actor_id,
                "approved_at": wire_time(now), "draft_content_sha256": sha,
            })
            evidence_asset_id = self.object_assets.store(context.tenant_id, evidence_record)
            approval = ResponseApproval(
                id=new_id(), tenant_id=context.tenant_id, draft_id=draft_id, version=1,
                created_at=now, updated_at=now, draft_content_sha256=sha, decision=decision,
                approval_mode=approval_mode, reviewer_id=context.actor_id, template_version=template_version,
                policy_version=policy_version, evidence_asset_id=evidence_asset_id, approved_at=now, valid_until=valid_until,
            )
            state.response_approvals[(context.tenant_id, approval.id)] = approval
            draft.version += 1
            draft.updated_at = now
            return _Outcome(approval.to_api([]), 201, "response_approval", approval.id, approval.version)

        return self._run_command(
            context, "approve_service_response_draft", idempotency_key, {"draft_id": draft_id, **body}, correlation_id, mutate,
            rejection_target=lambda: target[0],
        )

    def send_service_response(
        self,
        context: ActorContext,
        case_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(
            context, "send_service_response", correlation_id,
            lambda: self._authorize_staff(context, _RESPONSE_SENDERS),
            aggregate_id=self._safe_uuid(case_id),
        )
        case_id = require_uuid(case_id, "case_id")
        self._body(
            body,
            {"draft_id", "draft_content_sha256", "channel_binding_id", "channel", "approval_mode", "approval_id",
             "template_version", "publication_reference_ids", "valid_until"},
            {"draft_id", "draft_content_sha256", "channel_binding_id", "channel", "approval_mode", "approval_id",
             "template_version", "publication_reference_ids", "valid_until"},
        )
        draft_id = require_uuid(body["draft_id"], "draft_id")
        sha = body["draft_content_sha256"]
        if not _SHA_RE.fullmatch(sha):
            raise ValidationError("draft_content_sha256 must be a lowercase sha-256 hex digest", field_name="draft_content_sha256")
        channel_binding_id = require_uuid(body["channel_binding_id"], "channel_binding_id")
        channel = body["channel"]
        if channel not in DISPATCH_CHANNELS:
            raise ValidationError("channel is not supported", field_name="channel")
        approval_mode = body["approval_mode"]
        if approval_mode not in APPROVAL_MODES:
            raise ValidationError("approval_mode is not supported", field_name="approval_mode")
        approval_id = require_uuid(body["approval_id"], "approval_id")
        template_version = body["template_version"]
        if not isinstance(template_version, str) or not 1 <= len(template_version) <= 80:
            raise ValidationError("template_version must be 1 to 80 characters", field_name="template_version")
        references = body["publication_reference_ids"]
        if not isinstance(references, list) or len(references) > 20:
            raise ValidationError("publication_reference_ids must contain at most 20 items", field_name="publication_reference_ids")
        references = [require_uuid(value, "publication_reference_ids") for value in references]
        valid_until = self._parse_time(body["valid_until"], "valid_until")
        now = self._clock()
        if valid_until <= now:
            raise ValidationError("valid_until must be in the future", field_name="valid_until")

        def mutate(state: StoreState) -> _Outcome:
            case = self._stored_case(state, context.tenant_id, case_id)
            self._cas(case.version, expected_version)
            if not case.customer_id:
                raise ConflictError("an unlinked case cannot send a verified channel response", code="case_not_linked_to_customer")
            draft = self._stored_draft(state, context.tenant_id, draft_id)
            if draft.case_id != case_id:
                raise ValidationError("draft_id does not belong to this case", field_name="draft_id")
            if draft.contains_new_investment_judgment:
                raise ForbiddenError("a draft containing new investment judgment cannot be sent", code="new_investment_judgment_blocked")
            if draft.status != "drafted":
                raise ConflictError("draft is not ready to send", code="draft_not_ready")
            if draft.content_sha256 != sha:
                raise ConflictError("draft_content_sha256 does not match the current draft", code="draft_content_mismatch")
            approval = state.response_approvals.get((context.tenant_id, approval_id))
            if not approval or approval.draft_id != draft_id:
                raise NotFoundError("approval was not found for this draft")
            latest_approval = next((
                row for (tenant, _), row in reversed(state.response_approvals.items())
                if tenant == context.tenant_id and row.draft_id == draft_id
            ), None)
            if (latest_approval is not approval or approval.decision != "approve"
                    or approval.draft_content_sha256 != sha or approval.approval_mode != approval_mode):
                raise ConflictError("approval does not authorize this exact draft content", code="approval_mismatch")
            if now > approval.valid_until:
                raise ConflictError("approval has expired", code="approval_expired")
            self._require_references(draft, references)
            if not self.channel_bindings.verified(context.tenant_id, case.customer_id, channel_binding_id, channel):
                raise ValidationError("channel_binding_id is not a verified binding for this channel", code="channel_binding_not_verified", field_name="channel_binding_id")
            prior_dispatch = next((
                row for (tenant, _), row in state.response_dispatches.items()
                if tenant == context.tenant_id and row.case_id == case.id and row.draft_id == draft_id
                and row.approval_id == approval_id and row.channel_binding_id == channel_binding_id
            ), None)
            if prior_dispatch is not None:
                return _Outcome(prior_dispatch.to_api([]), 202, "service_response", prior_dispatch.id, prior_dispatch.version)
            if case.status in {"resolved", "closed"}:
                raise ConflictError("case must be open to send a new response", code="case_already_closed")
            # Research can be withdrawn between approval and sending.
            self._require_usable(context.tenant_id, case.customer_id, references)
            dispatch = ResponseDispatch(
                id=new_id(), tenant_id=context.tenant_id, case_id=case_id, customer_id=case.customer_id,
                draft_id=draft_id, version=1, created_at=now, updated_at=now, status="queued",
                content_sha256=sha, channel_binding_id=channel_binding_id, channel=channel,
                approval_id=approval_id, approval_mode=approval_mode, idempotency_key=idempotency_key,
                requested_by=context.actor_id, valid_until=valid_until, publication_reference_ids=references,
                round_id=case.round_id,
            )
            state.response_dispatches[(context.tenant_id, dispatch.id)] = dispatch
            if (draft.publication_id and case.research_request and case.research_request.state == "pending"
                    and self._answers_request(case, draft.publication_id)):
                self._answer_request(case, draft.publication_id, now)
            case.version += 1
            case.updated_at = now
            self._emit(
                state, event_type="support.response_status_changed", tenant_id=context.tenant_id,
                aggregate_type="service_response", aggregate_id=dispatch.id, aggregate_version=1,
                correlation_id=correlation_id, idempotency_key=f"{idempotency_key}:response-queued",
                payload={"response_id": dispatch.id, "case_id": case_id, "state": "queued", "receipt_id": None},
                now=now,
            )
            return _Outcome(dispatch.to_api(self._dispatch_actions(dispatch, context)), 202, "service_response", dispatch.id, dispatch.version)

        return self._run_command(context, "send_service_response", idempotency_key, {"case_id": case_id, **body}, correlation_id, mutate, aggregate_id=case_id)

    def get_service_response(self, context: ActorContext, response_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        response_id = require_uuid(response_id, "response_id")
        self._authorize_staff(context, _RESPONSE_READERS)
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> _Outcome:
            dispatch = self._stored_dispatch(state, context.tenant_id, response_id)
            self._audit(state, context, "get_service_response", "service_response", dispatch.id, dispatch.version, correlation_id, "succeeded")
            return _Outcome(dispatch.to_api(self._dispatch_actions(dispatch, context)), 200, "service_response", dispatch.id, dispatch.version)

        outcome = self.repository.atomic(query, scope=Scope(context.tenant_id))
        return ServiceResponse(outcome.value, outcome.status, self._etag(outcome.aggregate_version))

    def receive_service_response_receipt(
        self,
        context: ActorContext,
        body: dict[str, Any],
        *,
        provider: str,
        idempotency_key: str,
        webhook_timestamp: str = "",
        webhook_nonce: str = "",
        signature: str = "",
        raw_body: bytes = b"",
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(
            context, "receive_service_response_receipt", correlation_id,
            lambda: self._authorize_staff(context, _MESSAGING_ADAPTER),
            aggregate_type="service_response", aggregate_id=self._safe_uuid(body.get("response_id")),
        )
        self._body(
            body,
            {"event_id", "response_id", "provider_message_ref", "provider_status", "provider_occurred_at", "provider_receipt_asset_id"},
            {"event_id", "response_id", "provider_message_ref", "provider_status", "provider_occurred_at", "provider_receipt_asset_id"},
        )
        event_id = require_uuid(body["event_id"], "event_id")
        response_id = require_uuid(body["response_id"], "response_id")
        provider_message_ref = body["provider_message_ref"]
        if not isinstance(provider_message_ref, str) or not 1 <= len(provider_message_ref) <= 200:
            raise ValidationError("provider_message_ref must be 1 to 200 characters", field_name="provider_message_ref")
        provider_status = body["provider_status"]
        if provider_status not in RECEIPT_PROVIDER_STATUSES:
            raise ValidationError("provider_status is not supported", field_name="provider_status")
        provider_occurred_at = self._parse_time(body["provider_occurred_at"], "provider_occurred_at")
        receipt_asset_id = require_uuid(body["provider_receipt_asset_id"], "provider_receipt_asset_id")
        if not self.object_assets.exists(context.tenant_id, receipt_asset_id):
            raise ValidationError("provider_receipt_asset_id does not exist", code="evidence_not_found", field_name="provider_receipt_asset_id")
        if not provider:
            raise ValidationError("Integration-Key-Id header is required", field_name="Integration-Key-Id")
        if not _KEY_RE.fullmatch(idempotency_key):
            raise ValidationError("Idempotency-Key must match the published contract", field_name="Idempotency-Key")
        if not _WEBHOOK_TS_RE.fullmatch(webhook_timestamp):
            raise ValidationError("X-Webhook-Timestamp must be unix seconds", field_name="X-Webhook-Timestamp")
        if not _WEBHOOK_NONCE_RE.fullmatch(webhook_nonce):
            raise ValidationError("X-Webhook-Nonce must be 16 to 128 characters", field_name="X-Webhook-Nonce")
        now = self._clock()
        if abs(int(now.timestamp()) - int(webhook_timestamp)) > _WEBHOOK_TIMESTAMP_SKEW_SECONDS:
            raise ValidationError("X-Webhook-Timestamp is outside the allowed skew", field_name="X-Webhook-Timestamp")
        secret = self.integration_keys.secret(context.tenant_id, provider)
        if not secret:
            raise ForbiddenError("Integration-Key-Id is not registered", code="integration_key_unknown")
        expected_signature = self._webhook_signature(secret, webhook_timestamp, webhook_nonce, raw_body)
        if not hmac.compare_digest(expected_signature, signature or ""):
            raise ForbiddenError("X-Webhook-Signature is invalid", code="webhook_signature_invalid")
        payload_sha256 = canonical_hash({
            "event_id": event_id, "response_id": response_id, "provider_message_ref": provider_message_ref,
            "provider_status": provider_status, "provider_occurred_at": wire_time(provider_occurred_at),
            "provider_receipt_asset_id": receipt_asset_id,
        })

        def mutate(state: StoreState) -> tuple[dict[str, Any], int]:
            nonce_key = (context.tenant_id, provider, webhook_nonce)
            if nonce_key in state.webhook_nonces:
                raise ConflictError("X-Webhook-Nonce was already used", code="webhook_nonce_replayed")
            state.webhook_nonces[nonce_key] = now
            receipt_id = new_id()
            existing_id = next(
                (rid for (tenant, pv, eid), rid in self._receipt_index(state).items() if tenant == context.tenant_id and pv == provider and eid == event_id),
                None,
            )
            if existing_id:
                existing = state.response_receipts[(context.tenant_id, existing_id)]
                status = "duplicate" if existing.payload_sha256 == payload_sha256 else "quarantined"
                self._audit(state, context, "receive_service_response_receipt", "service_response_receipt", existing_id, None, correlation_id, status)
                return self._callback_receipt(existing_id, event_id, status, now, correlation_id), 202
            dispatch = state.response_dispatches.get((context.tenant_id, response_id))
            if not dispatch:
                self._audit(state, context, "receive_service_response_receipt", "service_response_receipt", receipt_id, None, correlation_id, "quarantined")
                return self._callback_receipt(receipt_id, event_id, "quarantined", now, correlation_id), 202
            receipt = ResponseReceipt(
                id=receipt_id, tenant_id=context.tenant_id, response_id=response_id, provider=provider,
                event_id=event_id, provider_message_ref=provider_message_ref, provider_status=provider_status,
                provider_occurred_at=provider_occurred_at, received_at=now, provider_receipt_asset_id=receipt_asset_id,
                payload_sha256=payload_sha256,
            )
            state.response_receipts[(context.tenant_id, receipt.id)] = receipt
            # Keep quarantined receipts immutable. A future attempt cannot validate them retroactively.
            attempt = next((
                row for (tenant, _), row in state.response_attempts.items()
                if tenant == context.tenant_id and row.response_id == response_id
                and row.provider_request_id == provider_message_ref and row.outcome in {"accepted", "unknown"}
            ), None)
            if (attempt is None or provider_occurred_at < dispatch.created_at or provider_occurred_at > now
                    or (dispatch.provider_message_ref and dispatch.provider_message_ref != provider_message_ref)):
                self._audit(state, context, "receive_service_response_receipt", "service_response_receipt", receipt.id, None, correlation_id, "quarantined")
                return self._callback_receipt(receipt.id, event_id, "quarantined", now, correlation_id), 202
            receipt.matched_attempt_id = attempt.id
            self._apply_receipt(dispatch, provider_status, provider_occurred_at)
            dispatch.last_error_code = None
            dispatch.version += 1
            dispatch.updated_at = now
            self._emit(
                state, event_type="support.response_status_changed", tenant_id=context.tenant_id,
                aggregate_type="service_response", aggregate_id=dispatch.id, aggregate_version=dispatch.version,
                correlation_id=correlation_id, idempotency_key=f"{idempotency_key}:receipt-{event_id}",
                payload={"response_id": dispatch.id, "case_id": dispatch.case_id, "state": dispatch.status, "receipt_id": receipt.id},
                now=now,
            )
            self._audit(state, context, "receive_service_response_receipt", "service_response_receipt", receipt.id, None, correlation_id, "accepted")
            return self._callback_receipt(receipt.id, event_id, "accepted", now, correlation_id), 202

        value, status = self.repository.atomic(mutate, scope=Scope(context.tenant_id))
        return ServiceResponse(value, status)

    # ---- run-command / outcome helpers ------------------------------------

    def _run_command(
        self,
        context: ActorContext,
        operation: str,
        key: str,
        request: dict[str, Any],
        correlation_id: str,
        mutate: Callable[[StoreState], _Outcome],
        *,
        authorize: Callable[[StoreState], None] | None = None,
        aggregate_type: str = "service_case",
        aggregate_id: str | None = None,
        rejection_target: Callable[[], tuple[str, str | None]] | None = None,
    ) -> ServiceResponse:
        if not _KEY_RE.fullmatch(key):
            raise ValidationError("Idempotency-Key must match the published contract", field_name="Idempotency-Key")
        fingerprint = canonical_hash(request)
        receipt_key = (context.tenant_id, context.actor_id, operation, key)

        def transaction(state: StoreState) -> tuple[_Outcome, bool]:
            if authorize is not None:
                authorize(state)
            receipt = state.idempotency.get(receipt_key)
            if receipt:
                if receipt.request_sha256 != fingerprint:
                    raise ConflictError("Idempotency-Key was already used with a different payload", code="idempotency_conflict")
                return _Outcome(receipt.response_value, receipt.response_status, "replay", None, receipt.response_value.get("version"), receipt.error), True
            outcome = mutate(state)
            self._audit(
                state, context, operation, outcome.aggregate_type, outcome.aggregate_id, outcome.aggregate_version,
                correlation_id, outcome.error.code if outcome.error else "succeeded", outcome.error.code if outcome.error else None,
            )
            state.idempotency[receipt_key] = IdempotencyReceipt(
                tenant_id=context.tenant_id, actor_id=context.actor_id, operation=operation, key=key,
                request_sha256=fingerprint, response_status=outcome.status, response_value=outcome.value,
                error=outcome.error, completed_at=self._clock(),
            )
            return outcome, False

        try:
            outcome, replayed = self.repository.atomic(transaction, scope=Scope(context.tenant_id))
        except DomainError as exc:
            target_type, target_id = rejection_target() if rejection_target is not None else (aggregate_type, aggregate_id)
            self._record_rejection(
                context, operation, correlation_id, exc.code,
                aggregate_type=target_type, aggregate_id=target_id,
            )
            raise
        if outcome.error:
            raise outcome.error
        etag = self._etag(outcome.aggregate_version) if outcome.aggregate_version else None
        return ServiceResponse(outcome.value, outcome.status, etag, replayed)

    def _emit(
        self,
        state: StoreState,
        *,
        event_type: str,
        tenant_id: str,
        aggregate_type: str,
        aggregate_id: str,
        aggregate_version: int,
        correlation_id: str,
        idempotency_key: str,
        payload: dict[str, Any],
        now: datetime,
        causation_id: str | None = None,
    ) -> None:
        sequence = 1 + max(
            (
                event.sequence_no for (tenant, _), event in state.outbox.items()
                if tenant == tenant_id and event.aggregate_type == aggregate_type and event.aggregate_id == aggregate_id
            ),
            default=0,
        )
        event = OutboxEvent(
            event_id=new_id(), event_type=event_type, tenant_id=tenant_id, aggregate_type=aggregate_type,
            aggregate_id=aggregate_id, aggregate_version=aggregate_version, sequence_no=sequence,
            correlation_id=correlation_id, causation_id=causation_id, idempotency_key=idempotency_key,
            classification="customer_confidential", payload=payload, occurred_at=now, emitted_at=now,
        )
        state.outbox[(tenant_id, event.event_id)] = event

    # ---- authorization, mapping and validation ----------------------------

    @staticmethod
    def _authorized(context: ActorContext, roles: set[str]) -> bool:
        return bool(context.roles & roles)

    def _authorize_staff(self, context: ActorContext, roles: set[str]) -> None:
        if self._authorized(context, roles):
            return
        raise ForbiddenError("actor is not authorized for this operation")

    def _authorize_case_create(self, context: ActorContext) -> None:
        if context.principal_type == "customer":
            return
        if self._authorized(context, _SERVICE_AGENT):
            return
        raise ForbiddenError("actor cannot create service cases")

    def _authorize_case_actor_principal(self, context: ActorContext, staff_roles: set[str]) -> None:
        if context.principal_type == "customer" or self._authorized(context, staff_roles):
            return
        raise ForbiddenError("actor cannot access this case")

    def _authorize_annual_review_ingest(self, context: ActorContext) -> None:
        if context.principal_type != "service" or "annual_review:ingest" not in context.scopes:
            raise ForbiddenError("annual review ingestion requires a scoped service principal")

    def _authorize_case_actor(self, context: ActorContext, case: ServiceCase, staff_roles: set[str]) -> None:
        if context.principal_type == "customer":
            if context.customer_id == case.customer_id and case.customer_id is not None:
                return
            # A not-found shaped response prevents service case enumeration.
            raise NotFoundError("resource was not found")
        if self._authorized(context, staff_roles):
            return
        raise ForbiddenError("actor cannot access this case")

    def _authorize_case_timeline_reader(self, context: ActorContext, case: ServiceCase) -> None:
        self._authorize_case_timeline_principal(context)
        if context.principal_type == "customer":
            self._authorize_case_actor(context, case, set())
        elif not self._can_read_case_as_staff(context, case):
            raise NotFoundError("resource was not found")

    def _safe_timeline_projection(self, context: ActorContext) -> bool:
        return context.principal_type == "customer" or not self._authorized(context, _SERVICE_STAFF)

    def _authorize_case_timeline_principal(self, context: ActorContext) -> None:
        """Reject non-readers before a case lookup can reveal its existence.

        Customer authorization remains resource-bound: after a lookup it uses a
        NotFound-shaped result for another, unlinked, cross-tenant, or missing
        case.  Staff timeline readers are allowed to continue to that lookup.
        """
        if context.principal_type == "customer":
            return
        self._authorize_case_staff_principal(context)

    def _authorize_case_staff_principal(self, context: ActorContext) -> None:
        if context.principal_type != "staff" or not self._authorized(context, _CASE_READERS):
            raise ForbiddenError("actor cannot read this service workspace")

    @staticmethod
    def _required_qualification(case: ServiceCase) -> str | None:
        if case.category == "research_question" or case.annual_review:
            return INVESTMENT
        if case.category == "complaint":
            return COMPLAINT
        return None

    @staticmethod
    def _handoff_queue_matches(case: ServiceCase, queue: str | None) -> bool:
        if case.category == "research_question" or case.annual_review:
            return queue == "analyst"
        if case.category == "complaint":
            return queue in {"service_supervisor", "compliance"}
        return True

    def _qualified_handlers(self, tenant_id: str, capability: str) -> tuple[QualifiedHandler, ...]:
        return self.qualifications.handlers(tenant_id, capability, self._clock()) if self.qualifications else ()

    def _qualified_options(
        self, case: ServiceCase, capability: str, state: StoreState, *, initiating_actor: str | None,
    ) -> tuple[QualifiedHandler, ...]:
        excluded = set()
        if capability == COMPLAINT:
            excluded = {
                case.opening_actor_id, case.maintenance_owner_id, case.handoff_actor_id, initiating_actor,
                case.assignee_id, *case.prior_assignees,
            }
            excluded.update(
                row.recorded_by for (tenant, _), row in state.interactions.items()
                if tenant == case.tenant_id and row.case_id == case.id
            )
        return tuple(row for row in self._qualified_handlers(case.tenant_id, capability) if row.actor_id not in excluded)

    def _set_case_assignee(
        self, case: ServiceCase, actor_id: str | None, capability: str | None, state: StoreState, *, initiating_actor: str | None,
    ) -> None:
        qualified = None
        if capability and actor_id:
            qualified = next((
                row for row in self._qualified_options(case, capability, state, initiating_actor=initiating_actor)
                if row.actor_id == actor_id
            ), None)
            if qualified is None:
                raise ForbiddenError("assignee lacks qualification or independence", code="case_assignee_not_eligible")
        if case.assignee_id and case.assignee_id != actor_id:
            case.prior_assignees.add(case.assignee_id)
        case.assignee_id = actor_id
        case.handoff_credential_ref = qualified.credential_ref if qualified else None

    def _is_assigned_specialist(self, context: ActorContext, case: ServiceCase) -> bool:
        capability = self._required_qualification(case)
        if (
            capability is None or not case.handoff_credential_ref or case.assignee_id != context.actor_id
            or not self._handoff_queue_matches(case, case.escalated_queue)
        ):
            return False
        roles = {"analyst"} if capability == INVESTMENT else {"compliance_reviewer", "service_supervisor"}
        return self._authorized(context, roles) and any(
            row.actor_id == context.actor_id for row in self._qualified_handlers(context.tenant_id, capability)
        )

    def _can_read_case_as_staff(self, context: ActorContext, case: ServiceCase) -> bool:
        return context.principal_type == "staff" and (
            self._authorized(context, _SERVICE_STAFF) or self._is_assigned_specialist(context, case)
        )

    def _case_visible_to_staff(self, state: StoreState, context: ActorContext, case_id: str) -> ServiceCase | None:
        """Only service staff, who read every case, may learn that an id is missing.

        Specialists get None for a missing case and for one they cannot read,
        so the caller's refusal is the same for both.
        """
        if self._authorized(context, _SERVICE_STAFF):
            return self._stored_case(state, context.tenant_id, case_id)
        case = state.cases.get((context.tenant_id, case_id))
        return case if case and self._can_read_case_as_staff(context, case) else None

    def _is_service_agent(self, context: ActorContext) -> bool:
        return self._authorized(context, _SERVICE_AGENT)

    def _is_service_staff(self, context: ActorContext) -> bool:
        return context.principal_type == "staff" and self._authorized(context, _SERVICE_STAFF)

    def _authorize_service_agent(self, context: ActorContext) -> None:
        self._authorize_staff(context, _SERVICE_AGENT)

    def _authorize_service_supervisor(self, context: ActorContext) -> None:
        self._authorize_staff(context, _SERVICE_SUPERVISOR)

    def _authorize_service_staff(self, context: ActorContext) -> None:
        self._authorize_staff(context, _SERVICE_STAFF)

    def _is_assigned_adviser(self, context: ActorContext, case: ServiceCase) -> bool:
        return self._required_qualification(case) == INVESTMENT and self._is_assigned_specialist(context, case)

    def _can_draft(self, context: ActorContext, case: ServiceCase, *, written: bool) -> bool:
        """Staff can ask for a standard reply. Professional or independent wording belongs to its handler."""
        if written and self._required_qualification(case):
            return self._is_assigned_specialist(context, case)
        return self._is_service_agent(context) or self._is_assigned_specialist(context, case)

    def _can_resolve_case(self, context: ActorContext, case: ServiceCase) -> bool:
        if context.principal_type != "staff":
            return False
        if self._required_qualification(case):
            return self._is_assigned_specialist(context, case)
        return self._authorized(context, _SERVICE_AGENT)

    def _refund_result(
        self, state: StoreState, case: ServiceCase, candidate_refund_id: str | None = None,
    ) -> str | None:
        refund_id = candidate_refund_id or self._known_refund(case)
        if refund_id:
            return verified_refund(self.refund_outcomes, case, refund_id)
        reasons = {event.reason_code for event in self._handoffs(state, case, "finance") if event.round_id == case.round_id}
        reasons -= self.non_refund_reasons
        if case.category == "refund" or reasons - self.payment_inquiry_reasons:
            raise ConflictError("original refund not yet confirmed", code="refund_outcome_pending")
        if reasons:
            # The question was what happened to the original payment. No refund will ever answer it.
            fact = self.sources and case.payment_id and self._owner_fact(
                lambda: self.sources.payment(case.tenant_id, case.payment_id))
            if not fact or fact.customer_id != case.customer_id or fact.state not in SETTLED_PAYMENTS:
                raise ConflictError("original payment not yet confirmed", code="payment_outcome_pending")
        return None

    def _closure_state(
        self, state: StoreState, case: ServiceCase, context: ActorContext,
    ) -> tuple[str | None, Notice | None]:
        if case.status in ENDED or not self._can_resolve_case(context, case):
            return None, None
        decided = self._customer_decided(state, case, ("customer_rejected", "withdrawn"))
        pending = self._refund_block(state, case) or self._task_block(state, case, decided=decided)
        if pending:
            return pending.code, None
        if case.annual_review and case.annual_review.status != "completed":
            if not self._customer_decided(state, case, ("customer_rejected",)):
                return "annual_review_pending", None
        notices = self._case_notices(state, case)
        return (None, notices[0]) if notices else ("notice_required", None)

    @staticmethod
    def _handoffs(state: StoreState, case: ServiceCase, queue: str) -> list[SlaEvent]:
        # Before target_queue was stored separately, reason_code carried the queue.
        return [
            event for (tenant, _), event in state.sla_events.items()
            if tenant == case.tenant_id and event.case_id == case.id and event.action == "escalated"
            and (event.target_queue or event.reason_code) == queue
        ]

    def _unknown_technical_result_block(self, state: StoreState, case: ServiceCase) -> DomainError | None:
        dispatches = self._case_response_dispatches(state, case.tenant_id, case.id)
        if any(row.status == "unknown" or row.last_error_code == "provider_unknown" for row in dispatches):
            return ConflictError("confirm the original response outcome", code="response_outcome_unknown")
        technical = self._handoffs(state, case, "technical")
        obligations = [event.id for event in technical if event.round_id == case.round_id]
        # A recurrence goes back to the technical owner even when the original
        # category was access. The prior repair cannot confirm the new round.
        if not obligations and (case.category == "technical" or technical):
            obligations = [case.round_id or case.id]
        for obligation_id in obligations:
            try:
                result = self.technical_results and self.technical_results.status(
                    case.tenant_id, case.id, obligation_id,
                )
            except (OSError, DependencyUnavailableError):
                result = None
            if result != "completed":
                return ConflictError("technical repair not yet confirmed", code="technical_result_pending")
        return None

    def _contact_result(self, interaction: CaseInteraction) -> str | None:
        if self.contact_evidence is None:
            return None
        try:
            return self.contact_evidence.result(
                interaction.tenant_id, interaction.case_id, interaction.id, interaction.content_asset_id,
            )
        except (DependencyUnavailableError, OSError):
            return None

    @staticmethod
    def _used_notices(state: StoreState, case: ServiceCase) -> set[str]:
        return {
            row.customer_notice_evidence_id for (tenant, _), row in state.case_resolutions.items()
            if tenant == case.tenant_id and row.case_id == case.id
        }

    def _case_notices(self, state: StoreState, case: ServiceCase) -> list[Notice]:
        """Only matched channel receipts or independently verified offline contacts."""
        used = self._used_notices(state, case)
        notices = []
        now = self._clock()
        start = state.sla_events[case.tenant_id, case.round_id].occurred_at if case.round_id else case.created_at
        if case.annual_review:
            used.update(step.notice_id for step in case.annual_review.history if step.notice_id)
            if case.annual_review.history:
                start = max(start, case.annual_review.history[-1].recorded_at)
        for (tenant, _), row in state.interactions.items():
            if tenant != case.tenant_id or row.case_id != case.id or row.direction != "outbound":
                continue
            if row.round_id != case.round_id:
                used.add(row.content_asset_id)
            elif (row.channel in {"phone", "onsite"} and row.recording_consent_ref and not row.ai_draft
                  and start <= row.occurred_at <= now and self._contact_result(row) == "notified"):
                notices.append(Notice(row.content_asset_id, "offline", row.occurred_at))
        for (tenant, _), receipt in state.response_receipts.items():
            if tenant != case.tenant_id or not receipt.matched_attempt_id:
                continue
            dispatch = state.response_dispatches.get((tenant, receipt.response_id))
            if not dispatch or dispatch.case_id != case.id or dispatch.customer_id != case.customer_id:
                continue
            if dispatch.round_id != case.round_id:
                used.add(receipt.provider_receipt_asset_id)
                continue
            if case.annual_review and dispatch.created_at < start:
                continue
            if not dispatch.created_at <= receipt.provider_occurred_at <= now:
                continue
            if dispatch.status not in {"sent", "delivered"} or receipt.provider_status not in {"sent", "delivered", "read"}:
                continue
            notices.append(Notice(receipt.provider_receipt_asset_id, receipt.provider_status, receipt.provider_occurred_at))
        return sorted(
            (row for row in notices if row.asset_id not in used and self.object_assets.exists(case.tenant_id, row.asset_id)),
            key=lambda row: (row.occurred_at, row.state in {"delivered", "read"}), reverse=True,
        )

    def _validate_claim(
        self, state: StoreState, case: ServiceCase, code: str, refund_status: str | None,
        notice: Notice | None, now: datetime,
    ) -> None:
        if (code == "refund_rejected") != (refund_status == "rejected"):
            raise ValidationError("refund rejection does not match finance", code="refund_rejected_unsupported",
                                  field_name="resolution_code")
        if code not in {"customer_no_response", "customer_rejected", "withdrawn"}:
            return
        replies = [
            row for (tenant, _), row in state.interactions.items()
            if tenant == case.tenant_id and row.case_id == case.id and row.round_id == case.round_id
            and row.direction == "inbound"
        ]
        if code == "customer_no_response":
            if (notice is None or notice.state not in {"delivered", "read"} or self.no_response_after is None
                    or now - notice.occurred_at < self.no_response_after
                    or any(row.occurred_at >= notice.occurred_at for row in replies)):
                raise ValidationError("delivery and unanswered observation window required",
                                      code="customer_no_response_unsupported", field_name="resolution_code")
            return
        latest = max((row.occurred_at for row in replies), default=None)
        if (latest is None or latest > now or any(
            self._contact_result(row) != code for row in replies if row.occurred_at == latest
        )):
            raise ValidationError("explicit customer decision required", code=f"{code}_unsupported",
                                  field_name="resolution_code")

    @staticmethod
    def _case_response_dispatches(state: StoreState, tenant_id: str, case_id: str) -> list[ResponseDispatch]:
        return [row for (tenant, _), row in state.response_dispatches.items() if tenant == tenant_id and row.case_id == case_id]

    @staticmethod
    def _page_offset(cursor: str | None, limit: int) -> int:
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        if cursor is None:
            return 0
        try:
            offset = int(cursor)
            assert offset >= 0
            return offset
        except (TypeError, ValueError, AssertionError) as exc:
            raise ValidationError("cursor is invalid", field_name="cursor") from exc

    @staticmethod
    def _page_value(items: list[dict[str, Any]], offset: int, limit: int, total: int, as_of: datetime) -> dict[str, Any]:
        return {
            "items": items,
            "next_cursor": str(offset + limit) if offset + limit < total else None,
            "as_of": wire_time(as_of),
            "total_estimate": total,
        }

    @staticmethod
    def _body(body: dict[str, Any], allowed: set[str], required: set[str], min_properties: int = 0) -> None:
        if not isinstance(body, dict):
            raise ValidationError("request body must be an object")
        extra = set(body) - allowed
        missing = required - set(body)
        if extra:
            raise ValidationError(f"unsupported fields: {', '.join(sorted(extra))}", field_name=sorted(extra)[0])
        if missing:
            raise ValidationError(f"missing fields: {', '.join(sorted(missing))}", field_name=sorted(missing)[0])
        if len(body) < min_properties:
            raise ValidationError("request body has too few properties")

    @staticmethod
    def _cas(current: int, expected: int | None) -> None:
        if expected is None:
            raise PreconditionRequiredError("If-Match is required")
        if current != expected:
            raise StaleVersionError("resource version has changed", current_version=current)

    @staticmethod
    def _parse_time(value: str, field_name: str) -> datetime:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError
            return parsed.astimezone(timezone.utc)
        except (ValueError, AttributeError) as exc:
            raise ValidationError(f"{field_name} must be an RFC3339 timestamp", field_name=field_name) from exc

    @staticmethod
    def _correlation(value: str | None) -> str:
        return require_uuid(value, "X-Correlation-Id") if value else new_id()

    @staticmethod
    def _webhook_signature(secret: bytes, timestamp: str, nonce: str, raw_body: bytes) -> str:
        body_hash = sha256(raw_body).hexdigest()
        message = f"{timestamp}\n{nonce}\nPOST\n{_WEBHOOK_RECEIPT_PATH}\n{body_hash}".encode("utf-8")
        return hmac.new(secret, message, sha256).hexdigest()

    @staticmethod
    def _etag(version: int | None) -> str | None:
        return f'"{version}"' if version else None

    @staticmethod
    def _unique_case_number(state: StoreState, tenant_id: str) -> str:
        while True:
            candidate = f"SC-{new_id()[:8].upper()}"
            if (tenant_id, candidate) not in state.case_number_index:
                return candidate

    @staticmethod
    def _safe_uuid(value: str | None) -> str | None:
        if not value:
            return None
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError):
            return None

    @staticmethod
    def _stored_case(state: StoreState, tenant_id: str, case_id: str) -> ServiceCase:
        case = state.cases.get((tenant_id, case_id))
        if not case:
            raise NotFoundError("resource was not found")
        return case

    @staticmethod
    def _stored_draft(state: StoreState, tenant_id: str, draft_id: str) -> ResponseDraft:
        draft = state.response_drafts.get((tenant_id, draft_id))
        if not draft:
            raise NotFoundError("response draft was not found")
        return draft

    @staticmethod
    def _stored_dispatch(state: StoreState, tenant_id: str, response_id: str) -> ResponseDispatch:
        dispatch = state.response_dispatches.get((tenant_id, response_id))
        if not dispatch:
            raise NotFoundError("service response was not found")
        return dispatch

    @staticmethod
    def _receipt_index(state: StoreState) -> dict[tuple[str, str, str], str]:
        return {
            (receipt.tenant_id, receipt.provider, receipt.event_id): rid
            for (_, rid), receipt in state.response_receipts.items()
        }

    @staticmethod
    def _apply_receipt(dispatch: ResponseDispatch, provider_status: str, occurred_at: datetime) -> None:
        if provider_status == "read":
            dispatch.read_at = dispatch.read_at or occurred_at
            if _DISPATCH_RANK.get(dispatch.status, -1) < _DISPATCH_RANK["delivered"]:
                dispatch.status = "delivered"
                dispatch.delivered_at = dispatch.delivered_at or occurred_at
            return
        if provider_status == "failed":
            if dispatch.status not in {"delivered"}:
                dispatch.status = "failed"
            return
        new_rank = _DISPATCH_RANK.get(provider_status)
        if new_rank is None:
            return
        if new_rank > _DISPATCH_RANK.get(dispatch.status, -1):
            dispatch.status = provider_status
            if provider_status == "accepted":
                dispatch.accepted_at = dispatch.accepted_at or occurred_at
            elif provider_status == "sent":
                dispatch.sent_at = dispatch.sent_at or occurred_at
            elif provider_status == "delivered":
                dispatch.delivered_at = dispatch.delivered_at or occurred_at

    def _callback_receipt(self, receipt_id: str, event_id: str, status: str, now: datetime, correlation_id: str) -> dict[str, Any]:
        return {
            "receipt_id": receipt_id,
            "event_id": event_id,
            "status": status,
            "received_at": wire_time(now),
            "correlation_id": correlation_id,
        }

    def _case_actions(
        self, case: ServiceCase, context: ActorContext, state: StoreState,
        closure: tuple[str | None, Notice | None] | None = None,
    ) -> list[str]:
        actions: list[str] = []
        open_case = case.status not in ENDED
        is_owner_customer = context.principal_type == "customer" and context.customer_id == case.customer_id and case.customer_id is not None
        if is_owner_customer:
            actions.append("add_case_interaction")
        if self._authorized(context, _SERVICE_AGENT):
            if open_case:
                actions.extend(["add_case_interaction", "escalate_service_case", "draft_service_response"])
                if case.customer_id and not case.annual_review:
                    actions.append("link_original_case")
        if open_case and context.principal_type == "staff":
            if self._can_save_progress(context, case):
                actions.append("save_case_progress")
            if self._can_draft(context, case, written=True):
                actions.append("draft_service_response")
            if self._is_assigned_adviser(context, case) and not (
                    case.research_request and case.research_request.state == "pending"):
                actions.append("request_case_research")
            if self._authorized(context, _SERVICE_SUPERVISOR):
                actions.append("return_service_case")
            if case.annual_review and case.annual_review.status != "completed" and self._authorized(context, _SERVICE_STAFF):
                actions.append("update_annual_review")
        _, notice = closure or self._closure_state(state, case, context)
        if notice is not None:
            actions.append("resolve_service_case")
        if self._can_record_fulfillment(context, case) and self._review_ready(case):
            actions.append("record_service_fulfillment")
        if self._authorized(context, _RESPONSE_SENDERS) and case.customer_id and case.status not in {"resolved", "closed"}:
            actions.append("send_service_response")
        if self._authorized(context, _SERVICE_SUPERVISOR) and case.status != "closed":
            if not (case.status == "resolved" and self._required_qualification(case)):
                actions.append("assign_service_case")
        if not open_case and not case.joined_to_case_id and (is_owner_customer or self._authorized(context, _SERVICE_AGENT)):
            actions.append("reopen_service_case")
        return sorted(set(actions))

    def _interaction_actions(self, context: ActorContext) -> list[str]:
        return []

    def _draft_actions(self, draft: ResponseDraft, context: ActorContext) -> list[str]:
        if draft.status != "drafted" or draft.contains_new_investment_judgment:
            return []
        if not self._authorized(context, _APPROVERS):
            return []
        if context.actor_id == draft.created_by and not self._authorized(context, _LOW_RISK_TEMPLATE_APPROVERS):
            return []
        return ["approve_service_response_draft"]

    def _fulfillment_actions(self, state: StoreState, record: FulfillmentRecord, context: ActorContext) -> list[str]:
        """Each entry belongs to its performer, so a permission on the case could not say whose may be corrected."""
        if record.actor_id != context.actor_id or self._superseded(state, record):
            return []
        return ["correct_fulfillment_time"]

    def _dispatch_actions(self, dispatch: ResponseDispatch, context: ActorContext) -> list[str]:
        return []

    def _case_outcome(self, case: ServiceCase, context: ActorContext, status: int, state: StoreState) -> _Outcome:
        return _Outcome(case.to_api(self._case_actions(case, context, state)), status, "service_case", case.id, case.version)

    def _audit(
        self,
        state: StoreState,
        context: ActorContext,
        action: str,
        aggregate_type: str,
        aggregate_id: str | None,
        aggregate_version: int | None,
        correlation_id: str,
        result: str,
        reason_code: str | None = None,
    ) -> None:
        state.audit_events.append(
            AuditEvent(
                id=new_id(), tenant_id=context.tenant_id, actor_id=context.actor_id, purpose=context.purpose,
                action=f"m13.{action}", aggregate_type=aggregate_type, aggregate_id=aggregate_id,
                aggregate_version=aggregate_version, correlation_id=correlation_id, result=result,
                reason_code=reason_code, recorded_at=self._clock(),
            )
        )

    def _check_access(
        self,
        context: ActorContext,
        operation: str,
        correlation_id: str,
        check: Callable[[], None],
        *,
        aggregate_type: str = "service_case",
        aggregate_id: str | None = None,
    ) -> None:
        try:
            check()
        except DomainError as exc:
            self._record_rejection(
                context, operation, correlation_id, exc.code,
                aggregate_type=aggregate_type, aggregate_id=aggregate_id,
            )
            raise

    def _record_rejection(
        self,
        context: ActorContext,
        action: str,
        correlation_id: str | None,
        reason_code: str,
        *,
        aggregate_type: str = "service_case",
        aggregate_id: str | None = None,
    ) -> None:
        correlation = self._correlation(correlation_id)

        def record(state: StoreState) -> None:
            self._audit(
                state, context, action, aggregate_type, aggregate_id,
                None, correlation, "rejected", reason_code,
            )

        self.repository.atomic(record, scope=Scope(context.tenant_id))
