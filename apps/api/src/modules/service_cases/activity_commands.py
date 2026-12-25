"""UC-14-E commands. S14.1 lists the activity and S14.3 records who came and who may be contacted."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import re
from typing import Any

from .activities import ATTENDANCE, FOLLOW_UP, ActivityParticipant, AttendanceRevision, ServiceActivity
from .domain import (
    ActorContext, ConflictError, DependencyUnavailableError, NotFoundError, ValidationError, new_id, require_text, require_uuid,
)
from .repository import Scope, StoreState
from .results import Outcome, ServiceResponse


class ServiceActivityCommands:
    """Mixed into ServiceCaseService, which supplies authorization, evidence ports and transactions."""

    def create_service_activity(
        self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(context, "create_service_activity", correlation_id,
                           lambda: self._authorize_service_agent(context), aggregate_type="service_activity")
        names = {"title", "scheduled_at", "publication_id", "budget", "participants"}
        self._body(body, names, names)
        title = require_text(body["title"], "title", 200)
        scheduled_at = self._parse_time(body["scheduled_at"], "scheduled_at")
        publication_id = require_uuid(body["publication_id"], "publication_id")
        amount, currency = self._budget(body["budget"])
        rows = body["participants"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
            raise ValidationError("participants must contain 1 to 500 members", field_name="participants")
        invited = []
        for row in rows:
            self._body(row, {"customer_id", "contract_id", "contract_service_id"}, {"customer_id", "contract_id"})
            invited.append((
                require_uuid(row["customer_id"], "customer_id"), require_uuid(row["contract_id"], "contract_id"),
                require_uuid(row["contract_service_id"], "contract_service_id") if row.get("contract_service_id") else None,
            ))
        if len({customer for customer, _, _ in invited}) != len(invited):
            raise ValidationError("a member can only be listed once", field_name="participants")

        def mutate(state: StoreState) -> Outcome:
            now = self._clock()
            if self.service_evidence is None:
                raise DependencyUnavailableError("contract and publication evidence is unavailable")
            participants, versions = [], set()
            for customer_id, contract_id, service_id in invited:
                service = self.service_evidence.contracted_service(
                    context.tenant_id, customer_id, contract_id, scheduled_at, service_id)
                if service is None:
                    raise ConflictError("every participant needs an active contract service on that day",
                                        code="activity_participant_not_entitled")
                participants.append(ActivityParticipant(
                    customer_id, contract_id, service.contract_service_id, service.entitlement_id))
                versions.add(self.service_evidence.published_report(context.tenant_id, customer_id, publication_id, now))
            if len(versions) != 1 or None in versions:
                raise ConflictError("the activity needs research published to every participant", code="publication_not_usable")
            activity = ServiceActivity(
                new_id(), context.tenant_id, 1, now, now, "planned", title, scheduled_at, publication_id, versions.pop(),
                context.actor_id, amount, currency, participants,
            )
            state.activities[context.tenant_id, activity.id] = activity
            return self._activity_outcome(activity, context, 201)

        return self._run_command(context, "create_service_activity", idempotency_key, body, correlation_id, mutate,
                                 aggregate_type="service_activity")

    def list_service_activities(
        self, context: ActorContext, *, cursor: str | None = None, limit: int = 50, as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_service_staff(context)
        offset = self._page_offset(cursor, limit)
        as_of = as_of or self._clock()
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            rows = sorted(
                (row for (tenant, _), row in state.activities.items() if tenant == context.tenant_id and row.created_at <= as_of),
                key=lambda row: (row.scheduled_at, row.id), reverse=True,
            )
            self._audit(state, context, "list_service_activities", "service_activity", None, None, correlation_id, "succeeded")
            return ServiceResponse(self._page_value(
                [row.to_api(self._activity_actions(row, context)) for row in rows[offset:offset + limit]],
                offset, limit, len(rows), as_of,
            ))

        return self.repository.atomic(query, scope=Scope(context.tenant_id))

    def record_activity_attendance(
        self, context: ActorContext, activity_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(context, "record_activity_attendance", correlation_id, lambda: self._authorize_service_agent(context),
                           aggregate_type="service_activity", aggregate_id=self._safe_uuid(activity_id))
        activity_id = require_uuid(activity_id, "activity_id")
        required = {"customer_id", "attendance", "follow_up", "evidence_asset_id", "reason"}
        self._body(body, required | {"contact_consent_id"}, required)
        customer_id = require_uuid(body["customer_id"], "customer_id")
        attendance, follow_up = body["attendance"], body["follow_up"]
        for name, allowed in (("attendance", ATTENDANCE), ("follow_up", FOLLOW_UP)):
            if not isinstance(body[name], str) or body[name] not in allowed:
                raise ValidationError(f"{name} is not supported", field_name=name)
        evidence_id = require_uuid(body["evidence_asset_id"], "evidence_asset_id")
        reason = require_text(body["reason"], "reason", 400)
        consent_id = require_uuid(body["contact_consent_id"], "contact_consent_id") if body.get("contact_consent_id") else None
        if consent_id and follow_up != "granted":
            raise ValidationError("consent only supports a granted follow-up", field_name="contact_consent_id")

        def mutate(state: StoreState) -> Outcome:
            now = self._clock()
            activity = self._stored_activity(state, context.tenant_id, activity_id)
            self._cas(activity.version, expected_version)
            if activity.status == "cancelled":
                raise ConflictError("the activity was cancelled", code="activity_cancelled")
            participant = activity.participant(customer_id)
            if participant is None:
                raise ValidationError("this member is not on the activity list", code="activity_participant_unknown",
                                      field_name="customer_id")
            if attendance != "unknown" and now < activity.scheduled_at:
                raise ConflictError("the activity has not started", code="activity_not_started")
            if not self.object_assets.exists(context.tenant_id, evidence_id):
                raise ValidationError("evidence_asset_id does not exist", code="evidence_not_found", field_name="evidence_asset_id")
            if follow_up == "granted" and (
                self.service_evidence is None or not consent_id
                or not self.service_evidence.contact_consent(context.tenant_id, customer_id, consent_id)
            ):
                raise ConflictError("a granted follow-up needs the member's current consent", code="service_contact_consent_required")
            participant.revisions.append(AttendanceRevision(
                attendance, follow_up, reason, evidence_id, consent_id, context.actor_id, now))
            activity.version += 1
            activity.updated_at = now
            return self._activity_outcome(activity, context, 200)

        return self._run_command(
            context, "record_activity_attendance", idempotency_key, {"activity_id": activity_id, **body}, correlation_id, mutate,
            aggregate_type="service_activity", aggregate_id=activity_id)

    def cancel_service_activity(
        self, context: ActorContext, activity_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        self._check_access(context, "cancel_service_activity", correlation_id, lambda: self._authorize_service_agent(context),
                           aggregate_type="service_activity", aggregate_id=self._safe_uuid(activity_id))
        activity_id = require_uuid(activity_id, "activity_id")
        self._body(body, {"reason"}, {"reason"})
        reason = require_text(body["reason"], "reason", 400)

        def mutate(state: StoreState) -> Outcome:
            activity = self._stored_activity(state, context.tenant_id, activity_id)
            self._cas(activity.version, expected_version)
            if activity.status == "cancelled":
                raise ConflictError("the activity was cancelled", code="activity_cancelled")
            if activity.count("attended"):
                raise ConflictError("members already attended this activity", code="activity_already_attended")
            activity.status, activity.cancel_reason = "cancelled", reason
            activity.version += 1
            activity.updated_at = self._clock()
            return self._activity_outcome(activity, context, 200)

        return self._run_command(
            context, "cancel_service_activity", idempotency_key, {"activity_id": activity_id, **body}, correlation_id, mutate,
            aggregate_type="service_activity", aggregate_id=activity_id)

    def _follow_up_activity(
        self, state: StoreState, tenant_id: str, activity_id: str, customer_id: str | None, consent_id: str | None,
    ) -> None:
        """An invitation is not attendance, and attendance is not permission to be contacted."""
        activity = state.activities.get((tenant_id, activity_id))
        participant = activity and activity.participant(customer_id)
        if not participant or activity.status == "cancelled" or participant.attendance != "attended":
            raise ConflictError("confirmed attendance is required", code="activity_attendance_unconfirmed")
        if participant.follow_up != "granted" or participant.contact_consent_id != consent_id:
            raise ConflictError("the member has not agreed to be contacted", code="service_contact_consent_required")

    def _budget(self, value: object) -> tuple[Decimal, str]:
        self._body(value, {"amount", "currency"}, {"amount", "currency"})
        try:
            amount = Decimal(value["amount"]) if isinstance(value["amount"], str) else None
        except InvalidOperation:
            amount = None
        if amount is None or not amount.is_finite() or not 0 <= amount < 10**14 or amount.as_tuple().exponent < -6:
            raise ValidationError("budget amount must be a decimal string", field_name="budget")
        if not isinstance(value["currency"], str) or not re.fullmatch("[A-Z]{3}", value["currency"]):
            raise ValidationError("budget currency must be an ISO code", field_name="budget")
        return amount, value["currency"]

    @staticmethod
    def _stored_activity(state: StoreState, tenant_id: str, activity_id: str) -> ServiceActivity:
        activity = state.activities.get((tenant_id, activity_id))
        if activity is None:
            raise NotFoundError("resource was not found")
        return activity

    def _activity_actions(self, activity: ServiceActivity, context: ActorContext) -> list[str]:
        if activity.status == "cancelled" or not self._is_service_agent(context):
            return []
        return ["record_activity_attendance", *([] if activity.count("attended") else ["cancel_service_activity"])]

    def _activity_outcome(self, activity: ServiceActivity, context: ActorContext, status: int) -> Outcome:
        return Outcome(activity.to_api(self._activity_actions(activity, context)), status, "service_activity",
                       activity.id, activity.version)
