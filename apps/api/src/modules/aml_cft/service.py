from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Callable

from . import filing, reviews
from .domain import (
    ActorContext,
    AmlCaseAction,
    AmlCaseFile,
    AmlCaseReadGrant,
    AmlDeclaration,
    AmlScreening,
    AuditEvent,
    BusinessClearance,
    ConflictError,
    DependencyUnavailableError,
    DomainError,
    FilingRevision,
    ForbiddenError,
    IdempotencyReceipt,
    Job,
    NO_FILING,
    NotFoundError,
    OutboxEvent,
    PreconditionRequiredError,
    RefundPaymentEligibility,
    StaleVersionError,
    SYSTEM_ACTOR_ID,
    UnauthorizedError,
    ValidationError,
    canonical_hash,
    case_changed_payload,
    new_id,
    require_uuid,
    utc_now,
    wire_time,
)
from .ports import ApplicationAccessPort, EvidencePort, FilingProviderPort, OriginalPaymentPort, ScreeningProviderPort
from .repository import Repository, Scope, StoreState


_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_SHA_RE = re.compile(r"^[a-f0-9]{64}$")
_WEBHOOK_TIMESTAMP_RE = re.compile(r"^[0-9]{10}$")
_WEBHOOK_SKEW_SECONDS = 300
_SCOPE_VALUES = {"sanctions", "terrorist_financing", "pep", "adverse_media"}
_ACTION_VALUES = {
    "request_edd", "request_information", "escalate", "record_investigation", "record_filing_reference",
    "open_related_review", "close_case",
}
# Synthetic codes from the S17.2 design. The approved lists are pending (BIZ-AML-01).
_REQUEST_ITEMS = {
    "identity_document", "payer_relationship", "source_of_funds", "payment_account_ownership",
    "business_relationship_purpose", "other_document",
}
_RECOMMENDATIONS = {"exclude_match", "enhanced_review", "restrict", "maintain", "unable_to_complete"}
_RESTRICTION_SCOPES = {"new_relationship", "payment_refund", "service_delivery"}
_CASE_VIEWS = {"new_match", "data_conflict", "payment_exception", "review_due", "awaiting_supervisor"}
_FILING_VIEWS = {
    "awaiting_decision": {"undecided", "draft"}, "awaiting_submission": {"approved"}, "awaiting_receipt": {"pending"},
    "correction": {"returned", "correction_required"}, "monitoring": {"accepted", "no_filing"},
}
_EXCEPTION_RESULTS = {"possible_match", "confirmed_match", "identity_conflict", "edd_required"}
_AML_ROLES = {"aml_officer", "aml_supervisor"}
_FINANCE_ROLES = {"finance_operator", "finance_checker"}
_REFUND_ELIGIBILITY_STAFF_ROLES = _FINANCE_ROLES
_REFUND_ELIGIBILITY_SERVICE_ROLES = {"refund_service"}
_STATUS_ROLES = _AML_ROLES | _FINANCE_ROLES | {
    "sales", "sales_supervisor", "cms_operator", "cms_supervisor", "service_agent", "service_supervisor",
    "analyst", "analyst_reviewer", "analyst_signer", "research_supervisor", "platform_admin", "internal_auditor",
    "contract_operator", "contract_supervisor", "company_acceptor", "kyc_reviewer", "suitability_reviewer",
    "suitability_authorizer", "compliance_reviewer", "compliance_supervisor",
}
_PAYMENT_REFERRAL_POLICY = "synthetic-payment-referral-v1"  # TBD pending approval
_DECISION_VALUES = {"approve", "deny", "request_information"}
_RISK_VALUES = {"low", "standard", "high"}
_CASE_RESOLVED = reviews.RESOLVED_STATES
# A "clear" screening result must never auto-approve while any case for the
# same application/customer is still unresolved or was rejected without a
# later supervisor release (see _blocking_case_for).
_CASE_BLOCKS_AUTO_CLEAR = {"open", "under_review", "escalated", "rejected", "closed"}

# Deterministic synthetic system actor used for automated screening/outcome
# projections (clear or error results) that are not an individual officer's
# decision. No real human identity is ever used here.
_SYSTEM_ACTOR_ID = SYSTEM_ACTOR_ID

_CLEAR_VALIDITY = timedelta(days=180)
_PENDING_VALIDITY = timedelta(days=1)
_INFORMATION_VALIDITY = timedelta(days=7)
_DENIED_VALIDITY = timedelta(days=365)
_APPROVE_VALIDITY_DEFAULT = timedelta(days=180)


def _no_filing_decisions(state: StoreState, case: AmlCaseFile) -> list[AmlCaseAction]:
    return sorted(
        (row for row in state.case_actions.values()
         if row.tenant_id == case.tenant_id and row.case_id == case.id and row.action_code == NO_FILING),
        key=lambda row: row.case_version,
    )


@dataclass(frozen=True)
class ServiceResponse:
    data: dict[str, Any]
    status: int = 200
    etag: str | None = None
    idempotency_replayed: bool = False


@dataclass
class _Outcome:
    value: dict[str, Any]
    status: int
    aggregate_type: str
    aggregate_id: str | None
    aggregate_version: int | None
    error: DomainError | None = None
    # (event_type, aggregate_id, aggregate_version, payload) - the version is the
    # *event's own target aggregate* version, which is not always the command's
    # primary aggregate (e.g. a business_clearance.changed event emitted from a
    # screening or case command carries the clearance's own version).
    events: tuple[tuple[str, str, int, dict[str, Any]], ...] = ()
    audit_action: str | None = None


class AmlCftService:
    """M04 AML/CFT command/query application service.

    Restricted case content (list hits, filing rationale, investigation notes)
    never crosses into the general-purpose outbox or response payloads; only
    the minimal ``business_clearance.changed`` safe summary and the AML-only
    ``aml.case_changed`` projection leave this module's restricted boundary.
    """

    def __init__(
        self,
        repository: Repository,
        screening_provider: ScreeningProviderPort,
        evidence: EvidencePort,
        application_access: ApplicationAccessPort,
        *,
        original_payments: OriginalPaymentPort | None = None,
        filing_provider: FilingProviderPort | None = None,
        clock: Callable[[], datetime] = utc_now,
        environment: str = "test",
    ) -> None:
        if environment not in {"test", "development"} and any(
            adapter is not None and getattr(adapter, "is_fake", True)
            for adapter in (repository, screening_provider, evidence, application_access, original_payments, filing_provider)
        ):
            raise RuntimeError("fake M04 adapters are forbidden in production")
        if environment == "production":
            from .postgres_repository import PostgresRepository

            if not isinstance(repository, PostgresRepository) or repository.uses_test_archive:
                raise RuntimeError("production M04 requires persistent restricted storage")
        if filing_provider is not None and (environment == "production" or not filing_provider.is_fake):
            raise RuntimeError("M04 filing channel pending policy and provider approval")
        self.repository = repository
        self.screening_provider = screening_provider
        self.evidence = evidence
        self.application_access = application_access
        self.original_payments = original_payments
        self.filing_provider = filing_provider
        self._clock = clock

    # ---- commands ---------------------------------------------------------

    def submit_aml_declaration(
        self,
        context: ActorContext,
        application_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        application_id = require_uuid(application_id, "application_id")
        self._body(
            body,
            {"form_version", "declaration_consent_id", "restricted_answer_asset_id", "restricted_document_ids", "customer_signature_id"},
            {"form_version", "declaration_consent_id", "restricted_answer_asset_id", "restricted_document_ids", "customer_signature_id"},
        )
        if not isinstance(body["form_version"], str) or not 1 <= len(body["form_version"]) <= 80:
            raise ValidationError("form_version must contain 1 to 80 characters", field_name="form_version")
        declaration_consent_id = require_uuid(body["declaration_consent_id"], "declaration_consent_id")
        restricted_answer_asset_id = require_uuid(body["restricted_answer_asset_id"], "restricted_answer_asset_id")
        customer_signature_id = require_uuid(body["customer_signature_id"], "customer_signature_id")
        document_ids = body["restricted_document_ids"]
        if not isinstance(document_ids, list) or len(document_ids) > 30:
            raise ValidationError("restricted_document_ids must contain 0 to 30 items", field_name="restricted_document_ids")
        document_ids = [require_uuid(value, "restricted_document_ids") for value in document_ids]
        # Role eligibility must be resolved before any application-existence
        # lookup: otherwise an unauthorized staff/service actor could still
        # learn whether an arbitrary application_id exists from the 403 vs 404
        # outcome, independent of their access to it (an existence oracle).
        if context.principal_type != "customer" and not self._staff(context, {"aml_officer"}):
            self._audit_failure(context, "submit_aml_declaration", correlation_id, "forbidden")
            raise ForbiddenError("actor cannot submit this AML declaration")
        # Ownership must be resolved before any evidence-existence lookup:
        # otherwise an actor who does not own the application could still
        # learn whether an arbitrary evidence UUID exists in the tenant from
        # the error returned, independent of their access.
        customer_id = self.application_access.customer_for(context.tenant_id, application_id)
        if customer_id is None:
            raise NotFoundError("application was not found")
        self._authorize_declaration(context, customer_id, action="submit_aml_declaration", correlation_id=correlation_id)
        if not self.evidence.exists(context.tenant_id, restricted_answer_asset_id):
            raise ValidationError("restricted_answer_asset_id does not exist", code="evidence_not_found", field_name="restricted_answer_asset_id")
        if any(not self.evidence.exists(context.tenant_id, value) for value in document_ids):
            raise ValidationError("restricted document evidence does not exist", code="evidence_not_found", field_name="restricted_document_ids")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            existing_id = state.declaration_by_application.get((context.tenant_id, application_id))
            existing = state.declarations.get((context.tenant_id, existing_id)) if existing_id else None
            if existing is None:
                declaration_id = new_id()
                state_label = "received" if document_ids else "requires_information"
                declaration = AmlDeclaration(
                    id=declaration_id,
                    tenant_id=context.tenant_id,
                    version=1,
                    created_at=now,
                    updated_at=now,
                    application_id=application_id,
                    customer_id=customer_id,
                    form_version=body["form_version"],
                    declaration_consent_id=declaration_consent_id,
                    restricted_answer_asset_id=restricted_answer_asset_id,
                    restricted_document_ids=document_ids,
                    customer_signature_id=customer_signature_id,
                    received_at=now,
                    state=state_label,
                )
                state.declarations[(context.tenant_id, declaration_id)] = declaration
                state.declaration_by_application[(context.tenant_id, application_id)] = declaration_id
            else:
                self._cas(existing.version, expected_version)
                existing.form_version = body["form_version"]
                existing.declaration_consent_id = declaration_consent_id
                existing.restricted_answer_asset_id = restricted_answer_asset_id
                existing.restricted_document_ids = document_ids
                existing.customer_signature_id = customer_signature_id
                existing.received_at = now
                existing.state = "received" if document_ids else "requires_information"
                existing.version += 1
                existing.updated_at = now
                declaration = existing
            return _Outcome(declaration.to_api([]), 201, "aml_declaration", declaration.id, declaration.version)

        return self._run_command(context, "submit_aml_declaration", idempotency_key, {"application_id": application_id, **body}, correlation_id, mutate)

    def start_aml_screening(
        self,
        context: ActorContext,
        body: dict[str, Any],
        *,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_staff(context, {"aml_officer"}, action="start_aml_screening", correlation_id=correlation_id)
        self._body(
            body,
            {"application_id", "customer_id", "kyc_submission_id", "screening_policy_version", "scope", "restricted_identity_asset_id", "reason_code"},
            {"application_id", "customer_id", "kyc_submission_id", "screening_policy_version", "scope", "restricted_identity_asset_id", "reason_code"},
        )
        application_id = require_uuid(body["application_id"], "application_id")
        customer_id = require_uuid(body["customer_id"], "customer_id")
        kyc_submission_id = require_uuid(body["kyc_submission_id"], "kyc_submission_id")
        restricted_identity_asset_id = require_uuid(body["restricted_identity_asset_id"], "restricted_identity_asset_id")
        if not isinstance(body["screening_policy_version"], str) or not 1 <= len(body["screening_policy_version"]) <= 80:
            raise ValidationError("screening_policy_version must contain 1 to 80 characters", field_name="screening_policy_version")
        scope = body["scope"]
        if not isinstance(scope, list) or not 1 <= len(scope) <= 4 or any(value not in _SCOPE_VALUES for value in scope):
            raise ValidationError("scope must contain 1 to 4 supported screening scopes", field_name="scope")
        if not isinstance(body["reason_code"], str) or not 1 <= len(body["reason_code"]) <= 80:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        if not self.evidence.exists(context.tenant_id, restricted_identity_asset_id):
            raise ValidationError("restricted_identity_asset_id does not exist", code="evidence_not_found", field_name="restricted_identity_asset_id")
        known_customer_id = self.application_access.customer_for(context.tenant_id, application_id)
        if known_customer_id is not None and known_customer_id != customer_id:
            raise ValidationError("customer_id does not match application", field_name="customer_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        request_sha256 = canonical_hash(
            {"application_id": application_id, "customer_id": customer_id, "kyc_submission_id": kyc_submission_id, "scope": sorted(scope)}
        )

        def mutate(state: StoreState) -> _Outcome:
            screening_id = new_id()
            screening = AmlScreening(
                id=screening_id,
                tenant_id=context.tenant_id,
                version=1,
                created_at=now,
                updated_at=now,
                application_id=application_id,
                customer_id=customer_id,
                submission_id=kyc_submission_id,
                provider="",
                provider_request_id="",
                provider_ref="",
                policy_version=body["screening_policy_version"],
                scope=list(scope),
                request_sha256=request_sha256,
                reason_code=body["reason_code"],
                restricted_identity_asset_id=restricted_identity_asset_id,
                state="pending",
            )
            state.screenings[(context.tenant_id, screening_id)] = screening
            job = Job(
                id=new_id(),
                tenant_id=context.tenant_id,
                kind="dispatch_aml_screening",
                payload={"screening_id": screening_id, "scope": list(scope), "request_sha256": request_sha256},
                created_at=now,
                updated_at=now,
            )
            state.jobs[(context.tenant_id, job.id)] = job
            return _Outcome(screening.to_api([]), 202, "aml_screening", screening_id, 1)

        return self._run_command(context, "start_aml_screening", idempotency_key, body, correlation_id, mutate)

    def receive_aml_screening(
        self,
        context: ActorContext,
        body: dict[str, Any],
        *,
        idempotency_key: str,
        webhook_timestamp: str | None = None,
        webhook_nonce: str | None = None,
        integration_key_id: str | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_service(context, {"aml_adapter"}, action="receive_aml_screening", correlation_id=correlation_id)
        self._authorize_webhook(webhook_timestamp, webhook_nonce, integration_key_id)
        self._body(
            body,
            {"event_id", "screening_id", "provider_ref", "list_version", "screened_at", "result", "restricted_result_asset_id", "result_sha256"},
            {"event_id", "screening_id", "provider_ref", "list_version", "screened_at", "result", "restricted_result_asset_id", "result_sha256"},
        )
        event_id = require_uuid(body["event_id"], "event_id")
        screening_id = require_uuid(body["screening_id"], "screening_id")
        restricted_result_asset_id = require_uuid(body["restricted_result_asset_id"], "restricted_result_asset_id")
        if not isinstance(body["result"], str) or body["result"] not in _EXCEPTION_RESULTS | {"clear", "error"}:
            raise ValidationError("result is not supported", field_name="result")
        if not _SHA_RE.fullmatch(str(body["result_sha256"])):
            raise ValidationError("result_sha256 must be lowercase SHA-256", field_name="result_sha256")
        if not isinstance(body["provider_ref"], str) or not 1 <= len(body["provider_ref"]) <= 160:
            raise ValidationError("provider_ref must contain 1 to 160 characters", field_name="provider_ref")
        if not isinstance(body["list_version"], str) or not 1 <= len(body["list_version"]) <= 160:
            raise ValidationError("list_version must contain 1 to 160 characters", field_name="list_version")
        screened_at = self._parse_time(body["screened_at"], "screened_at")
        if not self.evidence.exists(context.tenant_id, restricted_result_asset_id):
            raise ValidationError("restricted_result_asset_id does not exist", code="evidence_not_found", field_name="restricted_result_asset_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            screening = state.screenings.get((context.tenant_id, screening_id))
            if screening is None:
                raise NotFoundError("screening was not found")
            if screening.state != "pending":
                return _Outcome(
                    {"receipt_id": new_id(), "event_id": event_id, "status": "duplicate", "received_at": wire_time(now), "correlation_id": correlation_id},
                    202, "aml_screening", screening.id, screening.version,
                )
            screening.list_version = body["list_version"]
            screening.provider_ref = body["provider_ref"]
            screening.screened_at = screened_at
            screening.result_asset_id = restricted_result_asset_id
            screening.state = body["result"]
            screening.version += 1
            screening.updated_at = now

            events: list[tuple[str, str, int, dict[str, Any]]] = []
            current = self._latest_clearance(state, context.tenant_id, screening.application_id)
            if current is not None and current.decision == "denied" and screening.state in {"clear", "error"}:
                # Only a new supervisor decision may change a denied relationship.
                # Keep the check itself, without superseding that decision.
                screening.manual_required = screening.state == "error"
            elif screening.state == "clear":
                blocking_case = self._blocking_case_for(state, context.tenant_id, screening.application_id, screening.customer_id)
                clearance: BusinessClearance | None = None
                if blocking_case is not None:
                    # A prior possible/confirmed match (or unreleased rejection)
                    # for this application/customer still stands: a later clean
                    # screening must never silently re-approve over it.
                    screening.expires_at = None
                    clearance = self._append_clearance(
                        state, context.tenant_id, screening.application_id, screening.customer_id,
                        decision="pending", policy_version=screening.policy_version, decided_by=_SYSTEM_ACTOR_ID,
                        decided_at=now, valid_until=now + _PENDING_VALIDITY, safe_reason_code="case_pending_review", case_id=blocking_case.id,
                    )
                elif (newer_failed := self._newer_failed_screening_for(state, screening)) is not None:
                    # A newer screening for this application failed (provider
                    # error or timeout): an older check's late "clear" must
                    # never supersede that failure or auto-approve over it.
                    screening.expires_at = None
                    if current is None or (current.decision == "approved" and current.decided_at < newer_failed.created_at):
                        clearance = self._append_clearance(
                            state, context.tenant_id, screening.application_id, screening.customer_id,
                            decision="pending", policy_version=screening.policy_version, decided_by=_SYSTEM_ACTOR_ID,
                            decided_at=now, valid_until=now + _PENDING_VALIDITY, safe_reason_code="manual_required", case_id=None,
                        )
                elif screened_at + _CLEAR_VALIDITY <= now:
                    # A "clear" result whose validity window (screened_at + validity)
                    # is already behind wall-clock now (e.g. a late/backfilled
                    # screened_at) must never be stored or published as an
                    # approval; it requires manual review, not a retroactive grant.
                    screening.expires_at = screened_at + _CLEAR_VALIDITY
                    screening.manual_required = True
                    clearance = self._append_clearance(
                        state, context.tenant_id, screening.application_id, screening.customer_id,
                        decision="expired", policy_version=screening.policy_version, decided_by=_SYSTEM_ACTOR_ID,
                        decided_at=now, valid_until=screening.expires_at, safe_reason_code="screening_result_expired", case_id=None,
                    )
                else:
                    screening.expires_at = screened_at + _CLEAR_VALIDITY
                    clearance = self._append_clearance(
                        state, context.tenant_id, screening.application_id, screening.customer_id,
                        decision="approved", policy_version=screening.policy_version, decided_by=_SYSTEM_ACTOR_ID,
                        decided_at=now, valid_until=screening.expires_at, safe_reason_code="screening_clear", case_id=None,
                    )
                if clearance is not None:
                    events.append(("business_clearance.changed", clearance.id, clearance.version, self._clearance_event_payload(clearance)))
            elif screening.state in _EXCEPTION_RESULTS:
                case = self._open_or_attach_case(state, context, screening, restricted_result_asset_id, now)
                clearance = self._append_clearance(
                    state, context.tenant_id, screening.application_id, screening.customer_id,
                    decision="pending", policy_version=screening.policy_version, decided_by=_SYSTEM_ACTOR_ID,
                    decided_at=now, valid_until=now + _PENDING_VALIDITY, safe_reason_code="review_required", case_id=case.id,
                )
                events.append(("aml.case_changed", case.id, case.version, case_changed_payload(case)))
                events.append(("business_clearance.changed", clearance.id, clearance.version, self._clearance_event_payload(clearance)))
            else:  # error
                screening.manual_required = True
                clearance = self._append_clearance(
                    state, context.tenant_id, screening.application_id, screening.customer_id,
                    decision="pending", policy_version=screening.policy_version, decided_by=_SYSTEM_ACTOR_ID,
                    decided_at=now, valid_until=now + _PENDING_VALIDITY, safe_reason_code="manual_required", case_id=None,
                )
                events.append(("business_clearance.changed", clearance.id, clearance.version, self._clearance_event_payload(clearance)))

            receipt = {"receipt_id": new_id(), "event_id": event_id, "status": "accepted", "received_at": wire_time(now), "correlation_id": correlation_id}
            return _Outcome(receipt, 202, "aml_screening", screening.id, screening.version, events=tuple(events))

        return self._run_command(context, "receive_aml_screening", idempotency_key, body, correlation_id, mutate)

    def add_aml_case_action(
        self,
        context: ActorContext,
        aml_case_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_staff(context, {"aml_officer"}, action="add_aml_case_action", correlation_id=correlation_id)
        aml_case_id = require_uuid(aml_case_id, "aml_case_id")
        self._body(
            body,
            {"action", "reason_code", "restricted_note_asset_id", "restricted_evidence_ids", "due_at",
             "requested_items", "recommendation", "restriction_scope"},
            {"action", "reason_code", "restricted_note_asset_id"},
        )
        if body["action"] not in _ACTION_VALUES:
            raise ValidationError("action is not supported", field_name="action")
        if not isinstance(body["reason_code"], str) or not 1 <= len(body["reason_code"]) <= 80:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        restricted_note_asset_id = require_uuid(body["restricted_note_asset_id"], "restricted_note_asset_id")
        if not self.evidence.exists(context.tenant_id, restricted_note_asset_id):
            raise ValidationError("restricted_note_asset_id does not exist", code="evidence_not_found", field_name="restricted_note_asset_id")
        evidence_ids = body.get("restricted_evidence_ids", [])
        if not isinstance(evidence_ids, list) or len(evidence_ids) > 30:
            raise ValidationError("restricted_evidence_ids must contain 0 to 30 items", field_name="restricted_evidence_ids")
        evidence_ids = [require_uuid(value, "restricted_evidence_ids") for value in evidence_ids]
        if any(not self.evidence.exists(context.tenant_id, value) for value in evidence_ids):
            raise ValidationError("restricted evidence does not exist", code="evidence_not_found", field_name="restricted_evidence_ids")
        due_at = self._parse_time(body["due_at"], "due_at") if body.get("due_at") else None
        requested_items = self._codes(body, "requested_items", _REQUEST_ITEMS)
        if requested_items and body["action"] not in {"request_edd", "request_information"}:
            raise ValidationError("requested_items only apply to an information request", field_name="requested_items")
        recommendation = body.get("recommendation")
        if recommendation is not None and (
            body["action"] != "escalate" or not isinstance(recommendation, str) or recommendation not in _RECOMMENDATIONS
        ):
            raise ValidationError("recommendation is not supported", field_name="recommendation")
        restriction_scope = self._codes(body, "restriction_scope", _RESTRICTION_SCOPES)
        if restriction_scope and recommendation != "restrict":
            raise ValidationError("restriction_scope requires a restrict recommendation", field_name="restriction_scope")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        if body["action"] == "close_case" and (due_at is None or due_at <= now):
            raise ValidationError("closing requires the next review date", field_name="due_at")

        def mutate(state: StoreState) -> _Outcome:
            case = self._stored_case(state, context.tenant_id, aml_case_id)
            self._cas(case.version, expected_version)
            if body["action"] == "open_related_review":
                review = reviews.open_related_review(
                    state, case, actor_id=context.actor_id, reason_code=body["reason_code"],
                    note_asset_id=restricted_note_asset_id, evidence_ids=evidence_ids, now=now,
                )
                return _Outcome(
                    review.to_api(self._case_actions(review, context)), 200, "aml_case", review.id, review.version,
                    events=(("aml.case_changed", review.id, review.version, case_changed_payload(review)),),
                )
            if body["action"] == "close_case":
                self._require_closable(state, case)
            elif case.state in _CASE_RESOLVED:
                raise ConflictError("case is already resolved", code="case_already_resolved")
            action = AmlCaseAction(
                id=new_id(), tenant_id=context.tenant_id, version=1, created_at=now, updated_at=now,
                case_id=case.id, actor_id=context.actor_id, action_code=body["action"], reason_code=body["reason_code"],
                restricted_note_asset_id=restricted_note_asset_id, occurred_at=now, restricted_evidence_ids=evidence_ids, due_at=due_at,
                requested_items=requested_items, recommendation=recommendation, restriction_scope=restriction_scope,
            )
            state.case_actions[(context.tenant_id, action.id)] = action
            case.maker_actor_ids.add(context.actor_id)
            case.restricted_evidence_ids = sorted(set(case.restricted_evidence_ids) | set(evidence_ids) | {restricted_note_asset_id})
            events: list[tuple[str, str, int, dict[str, Any]]] = []
            if body["action"] == "close_case":
                case.state = "closed"
                case.next_review_due_at = due_at
            elif body["action"] == "escalate":
                case.state = "escalated"
            elif body["action"] == "record_investigation" and case.state == "open":
                case.state = "under_review"
            elif body["action"] in {"request_edd", "request_information"}:
                case.state = "under_review"
                case.next_review_due_at = due_at or (now + _INFORMATION_VALIDITY)
                clearance = self._standing_denial(state, case)
                if clearance is None:
                    clearance = self._append_clearance(
                        state, context.tenant_id, case.application_id, case.customer_id,
                        decision="pending", policy_version=self._case_policy_version(state, case), decided_by=context.actor_id,
                        decided_at=now, valid_until=case.next_review_due_at, safe_reason_code="information_requested", case_id=case.id,
                    )
                    events.append(("business_clearance.changed", clearance.id, clearance.version, self._clearance_event_payload(clearance)))
                if requested_items:
                    # Neutral codes only: never the case, the match or the reason. Each request is its
                    # own aggregate, so gate consumers still see every clearance sequence number.
                    events.append(("application.information_requested", action.id, action.version, {
                        "information_request_id": action.id, "clearance_id": clearance.id, "application_id": case.application_id,
                        "requested_items": requested_items, "due_at": wire_time(case.next_review_due_at),
                    }))
            case.version += 1
            case.updated_at = now
            events.append(("aml.case_changed", case.id, case.version, case_changed_payload(case)))
            return _Outcome(case.to_api(self._case_actions(case, context)), 200, "aml_case", case.id, case.version, events=tuple(events))

        return self._run_command(
            context, "add_aml_case_action", idempotency_key, {"aml_case_id": aml_case_id, **body}, correlation_id, mutate,
            closing_case_id=aml_case_id if body["action"] == "close_case" else None,
        )

    @staticmethod
    def _require_closable(state: StoreState, case: AmlCaseFile) -> None:
        """S17.3: closing needs the relationship decision, plus an accepted receipt or a decision not to file."""
        if case.state == "closed":
            raise ConflictError("case is already closed", code="case_already_resolved")
        if case.state not in _CASE_RESOLVED:
            raise ConflictError("case is not decided yet", code="case_not_decided")
        history = state.filings.get((case.tenant_id, case.id), [])
        if history and history[-1].state == "accepted":
            return
        if filing.standing_no_filing(history, _no_filing_decisions(state, case)) is None:
            raise ConflictError(
                "no accepted receipt and no current decision not to file",
                code="filing_unresolved" if history else "filing_undecided",
            )

    def command_aml_filing(
        self, context: ActorContext, aml_case_id: str, body: dict[str, Any], *,
        expected_version: int | None, idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Internal S17.3 command. Replaying the original submit is the only recovery path."""
        operation = "command_aml_filing"
        correlation_id = self._correlation(correlation_id)
        self._authorize_staff(context, _AML_ROLES, action=operation, correlation_id=correlation_id)
        body = deepcopy(body)
        action = filing.action_for(body)
        roles = {"aml_supervisor"} if action in {"approve", "return", "no_filing"} else {"aml_officer"}
        self._authorize_staff(context, roles, action=operation, correlation_id=correlation_id)
        context = replace(context, actor_id=require_uuid(context.actor_id, "actor_id"))
        case_id = require_uuid(aml_case_id, "aml_case_id")
        if expected_version is not None and type(expected_version) is not int:
            raise ValidationError("invalid expected version")
        if not isinstance(idempotency_key, str) or not _KEY_RE.fullmatch(idempotency_key):
            raise ValidationError("invalid Idempotency-Key")
        # Scope the key across all filing actions. Only an opaque value reaches the case event.
        key = canonical_hash([operation, context.tenant_id, context.actor_id, idempotency_key])
        request = {"case_id": case_id, "expected_version": expected_version, "body": body}
        scope = (context.tenant_id, case_id)

        def mutate(state: StoreState) -> _Outcome:
            case = self._stored_case(state, *scope)
            self._cas(case.version, expected_version)
            history = state.filings.setdefault(scope, [])
            if action == "no_filing":
                decision = filing.decline(
                    history, _no_filing_decisions(state, case), case, context.actor_id, body, self._clock(), self.evidence,
                )
                state.case_actions[(context.tenant_id, decision.id)] = decision
                return self._filing_outcome(case, filing.no_filing_summary(decision), "decide_no_aml_filing")
            revision = filing.advance(
                history, case, context.actor_id, body, self._clock(), self.evidence, self.filing_provider,
            )
            return self._filing_outcome(case, filing.summary(revision), f"{action}_aml_filing")

        # Commit the immutable intent, audit, outbox and command receipt before any remote call.
        result = self._run_command(context, operation, key, request, correlation_id, mutate, filing_case_id=case_id)
        if action != "submit":
            return replace(result, etag=self._etag(result.data["version"]))

        # Never resolve a historical replay against a newer correction.
        index = result.data["revision"] - 1
        original = self.repository.read(
            lambda state: state.filings[scope][index], scope=Scope(context.tenant_id, "filing", case_id),
        )
        if original.receipt:
            return ServiceResponse(filing.summary(original), 200, self._etag(original.case_version), True)
        receipt = filing.contact_provider(self.filing_provider, original, lookup_only=result.idempotency_replayed)
        if receipt is None:
            return replace(result, etag=self._etag(result.data["version"]))

        def record(state: StoreState) -> _Outcome:
            case = self._stored_case(state, *scope)
            history = state.filings[scope]
            if history[-1] != original:
                raise ConflictError("filing intent changed", code="filing_intent_changed")
            receipt_key = (context.tenant_id, receipt.provider, receipt.receipt_id)
            if receipt_key in state.filing_receipts:
                raise ConflictError("receipt already recorded", code="duplicate_filing_receipt")
            state.filing_receipts[receipt_key] = receipt.submission_id
            history[index] = replace(original, case_version=case.version + 1, receipt=receipt, received_at=self._clock())
            return self._filing_outcome(case, filing.summary(history[index]), "record_aml_filing_receipt")

        # Race-safe even when lookup and the original response arrive simultaneously.
        record_key = canonical_hash(["record_aml_filing_receipt", context.tenant_id, receipt.submission_id])
        confirmed = self._run_command(
            context, "record_aml_filing_receipt", record_key, asdict(receipt), correlation_id, record,
            filing_case_id=case_id,
        )
        return replace(
            confirmed, etag=self._etag(confirmed.data["version"]),
            idempotency_replayed=result.idempotency_replayed or confirmed.idempotency_replayed,
        )

    def _filing_outcome(self, case: AmlCaseFile, summary: dict[str, Any], action: str) -> _Outcome:
        case.version = summary["version"]
        case.updated_at = self._clock()
        return _Outcome(
            summary, 202 if summary["state"] == "pending" else 200, "aml_case", case.id, case.version,
            events=(("aml.case_changed", case.id, case.version, case_changed_payload(case)),),
            audit_action=action,
        )

    def get_aml_filing(
        self, context: ActorContext, aml_case_id: str, *, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Dedicated restricted read. Do not expand generic case, audit-grant or clearance views."""
        operation = "get_aml_filing"
        correlation_id = self._correlation(correlation_id)
        self._authorize_staff(context, _AML_ROLES, action=operation, correlation_id=correlation_id)
        case_id = require_uuid(aml_case_id, "aml_case_id")

        def query(state: StoreState) -> ServiceResponse:
            case = self._stored_case(state, context.tenant_id, case_id)
            history = state.filings.get((context.tenant_id, case_id), [])
            decisions = [filing.no_filing_summary(row) for row in _no_filing_decisions(state, case)]
            self._audit(state, context, operation, "aml_case", case_id, case.version, correlation_id, "succeeded")
            return ServiceResponse(
                {
                    "version": case.version, "revisions": [filing.detail(row) for row in history],
                    **({"no_filing_decisions": decisions} if decisions else {}),
                },
                etag=self._etag(case.version),
            )

        try:
            return self.repository.atomic(query, scope=Scope(context.tenant_id, "filing", case_id))
        except DomainError as exc:
            self._audit_failure(context, operation, correlation_id, exc.code)
            raise

    def decide_aml_case(
        self,
        context: ActorContext,
        aml_case_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_staff(context, {"aml_supervisor"}, action="decide_aml_case", correlation_id=correlation_id)
        aml_case_id = require_uuid(aml_case_id, "aml_case_id")
        self._body(
            body,
            {"decision", "risk_level", "reason_code", "restricted_evidence_ids", "independent_reviewer_id", "expires_at",
             "requested_items", "restriction_scope", "release_conditions"},
            {"decision", "risk_level", "reason_code", "restricted_evidence_ids"},
        )
        if body["decision"] not in _DECISION_VALUES:
            raise ValidationError("decision is not supported", field_name="decision")
        if body["risk_level"] not in _RISK_VALUES:
            raise ValidationError("risk_level is not supported", field_name="risk_level")
        if not isinstance(body["reason_code"], str) or not 1 <= len(body["reason_code"]) <= 80:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        evidence_ids = body["restricted_evidence_ids"]
        if not isinstance(evidence_ids, list) or not 1 <= len(evidence_ids) <= 50:
            raise ValidationError("restricted_evidence_ids must contain 1 to 50 items", field_name="restricted_evidence_ids")
        evidence_ids = [require_uuid(value, "restricted_evidence_ids") for value in evidence_ids]
        if any(not self.evidence.exists(context.tenant_id, value) for value in evidence_ids):
            raise ValidationError("restricted evidence does not exist", code="evidence_not_found", field_name="restricted_evidence_ids")
        independent_reviewer_id = body.get("independent_reviewer_id")
        if independent_reviewer_id is not None:
            independent_reviewer_id = require_uuid(independent_reviewer_id, "independent_reviewer_id")
            if independent_reviewer_id == context.actor_id:
                raise ValidationError("independent_reviewer_id must differ from the deciding actor", field_name="independent_reviewer_id")
        expires_at = self._parse_time(body["expires_at"], "expires_at") if body.get("expires_at") else None
        requested_items = self._codes(body, "requested_items", _REQUEST_ITEMS)
        if requested_items and body["decision"] != "request_information":
            raise ValidationError("requested_items only apply to a return", field_name="requested_items")
        restriction_scope = self._codes(body, "restriction_scope", _RESTRICTION_SCOPES)
        release_conditions = body.get("release_conditions", [])
        if not isinstance(release_conditions, list) or len(release_conditions) > 10 or any(
            not isinstance(text, str) or not text.strip() or len(text) > 200 for text in release_conditions
        ):
            raise ValidationError("release_conditions must contain 0 to 10 texts of 1 to 200 characters", field_name="release_conditions")
        if (restriction_scope or release_conditions) and body["decision"] != "deny":
            raise ValidationError("restriction details only apply to a restriction", field_name="restriction_scope")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            case = self._stored_case(state, context.tenant_id, aml_case_id)
            self._cas(case.version, expected_version)
            if case.state in _CASE_RESOLVED:
                raise ConflictError("case is already decided", code="case_already_decided")
            if context.actor_id in case.maker_actor_ids:
                raise ForbiddenError("the case maker cannot also decide this case", code="maker_checker_violation")
            case.risk_level = body["risk_level"]
            case.restricted_evidence_ids = sorted(set(case.restricted_evidence_ids) | set(evidence_ids))
            decision = body["decision"]
            if decision == "approve":
                case.state = "cleared"
                clearance_decision, safe_reason, default_validity, action_code = "approved", "case_cleared", _APPROVE_VALIDITY_DEFAULT, "decision_approve"
            elif decision == "deny":
                case.state = "rejected"
                clearance_decision, safe_reason, default_validity, action_code = "denied", "case_rejected", _DENIED_VALIDITY, "decision_deny"
            else:
                case.state = "under_review"
                clearance_decision, safe_reason, default_validity, action_code = "pending", "information_requested", _INFORMATION_VALIDITY, "decision_request_information"
            if decision == "request_information":
                case.next_review_due_at = expires_at or (now + default_validity)
            else:
                case.next_review_due_at = None
            valid_until = expires_at or (now + default_validity)
            if valid_until <= now:
                raise ValidationError("expires_at must be in the future", field_name="expires_at")
            standing = self._standing_denial(state, case) if decision == "request_information" else None
            clearance = standing or self._append_clearance(
                state, context.tenant_id, case.application_id, case.customer_id,
                decision=clearance_decision, policy_version=self._case_policy_version(state, case), decided_by=context.actor_id,
                decided_at=now, valid_until=valid_until, safe_reason_code=safe_reason, case_id=case.id,
            )
            # The checker's decision is itself a case action (maker/checker
            # trail), distinct from the maker's add_aml_case_action entries.
            action = AmlCaseAction(
                id=new_id(), tenant_id=context.tenant_id, version=1, created_at=now, updated_at=now,
                case_id=case.id, actor_id=context.actor_id, action_code=action_code, reason_code=body["reason_code"],
                restricted_note_asset_id=evidence_ids[0], occurred_at=now, restricted_evidence_ids=evidence_ids,
                independent_reviewer_id=independent_reviewer_id, requested_items=requested_items,
                restriction_scope=restriction_scope, release_conditions=release_conditions,
            )
            state.case_actions[(context.tenant_id, action.id)] = action
            case.version += 1
            case.updated_at = now
            events = [("aml.case_changed", case.id, case.version, case_changed_payload(case))]
            if standing is None:
                events.append(("business_clearance.changed", clearance.id, clearance.version, self._clearance_event_payload(clearance)))
            return _Outcome(clearance.to_api([], as_of=now), 200, "aml_case", case.id, case.version, events=tuple(events))

        return self._run_command(context, "decide_aml_case", idempotency_key, {"aml_case_id": aml_case_id, **body}, correlation_id, mutate)

    def refer_third_party_payment(
        self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        operation = "refer_third_party_payment"
        self._authorize_staff(context, _FINANCE_ROLES, action=operation, correlation_id=correlation_id)
        self._body(body, {"original_payment_id"}, {"original_payment_id"})
        payment_id = require_uuid(body["original_payment_id"], "original_payment_id")
        correlation_id = self._correlation(correlation_id)

        def mutate(state: StoreState) -> _Outcome:
            receipt = {"status": "received"}
            link_key = (context.tenant_id, payment_id)
            if link_key in state.case_id_by_payment:
                return _Outcome(receipt, 202, "payment_referral", None, None)
            if self.original_payments is None:
                raise DependencyUnavailableError("Original payment lookup is unavailable")
            payment = self.original_payments.confirmed_payment(context.tenant_id, payment_id)
            if payment is None or self.application_access.customer_for(context.tenant_id, payment.application_id) != payment.customer_id:
                raise NotFoundError("Confirmed payment with a matching application was not found")
            now = self._clock()
            case = self._active_case(state, context.tenant_id, payment.application_id, payment.customer_id)
            if case is None:
                case = AmlCaseFile(
                    id=new_id(), tenant_id=context.tenant_id, version=1, created_at=now, updated_at=now,
                    customer_id=payment.customer_id, application_id=payment.application_id, screening_ids=[], opened_at=now,
                )
                state.cases[(context.tenant_id, case.id)] = case
            else:
                case.version += 1
                case.updated_at = now
            case.payment_refs[payment_id] = _PAYMENT_REFERRAL_POLICY
            state.case_id_by_payment[link_key] = case.id
            clearance = self._append_clearance(
                state, context.tenant_id, case.application_id, case.customer_id,
                decision="pending", policy_version=_PAYMENT_REFERRAL_POLICY, decided_by=_SYSTEM_ACTOR_ID,
                decided_at=now, valid_until=now + _PENDING_VALIDITY, safe_reason_code="review_required", case_id=case.id,
            )
            events = (
                ("aml.case_changed", case.id, case.version, case_changed_payload(case)),
                ("business_clearance.changed", clearance.id, clearance.version, self._clearance_event_payload(clearance)),
            )
            return _Outcome(receipt, 202, "aml_case", case.id, None, events=events)

        return self._run_command(context, operation, idempotency_key, {"original_payment_id": payment_id}, correlation_id, mutate)

    # ---- queries ------------------------------------------------------------

    def list_aml_check_statuses(
        self, context: ActorContext, *, application_id: str | None = None, cursor: str | None = None,
        limit: int = 50, correlation_id: str | None = None,
    ) -> ServiceResponse:
        operation = "list_aml_check_statuses"
        self._authorize_staff(context, _STATUS_ROLES, action=operation, correlation_id=correlation_id)
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        if application_id is not None:
            application_id = require_uuid(application_id, "application_id")
        if cursor is not None:
            cursor = require_uuid(cursor, "cursor")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def query(state: StoreState) -> ServiceResponse:
            ids = sorted(
                ref for ref in self.application_access.application_ids(context.tenant_id)
                if (application_id is None or ref == application_id) and (cursor is None or ref > cursor)
            )
            items = []
            for ref in ids[:limit]:
                clearance = self._latest_clearance(state, context.tenant_id, ref)
                status = clearance.decision if clearance else "pending"
                if status in {"pending", "expired"} or (status == "approved" and clearance.valid_until <= now):
                    status = "pending"
                items.append({"application_id": ref, "status": status})
            self._audit(state, context, operation, "application", application_id, None, correlation_id, "succeeded")
            return ServiceResponse({
                "items": items,
                "next_cursor": items[-1]["application_id"] if len(ids) > limit else None,
                "allowed_actions": ["refer_third_party_payment"] if self._staff(context, _FINANCE_ROLES) else [],
            })

        return self.repository.atomic(query, scope=Scope(context.tenant_id, "clearance"))

    def refund_payment_eligibility(
        self,
        context: ActorContext,
        original_payment_id: str,
        *,
        expected_clearance_version: int | None = None,
        expected_clearance_id: str | None = None,
        correlation_id: str | None = None,
    ) -> RefundPaymentEligibility:
        """Internal read-only neutral payment eligibility check for refund gates.

        Safe to call at both ``approve_refund`` and ``execute_refund``. Never
        writes state, audit or outbox rows, never leaks restricted AML data,
        canonicalizes ``tenant_id`` and ``original_payment_id`` to lowercase
        hyphenated UUIDs before port/repository lookups, and treats indeterminate,
        expired, pending, denied or version-changed states as ineligible
        (``eligible=False``). Samples ``checked_at`` after external port lookups
        and repository read when evaluating expiry so clearances expiring
        in-flight are never treated as approved.
        """
        is_allowed = self._staff(context, _REFUND_ELIGIBILITY_STAFF_ROLES) or (
            context.principal_type == "service" and bool(context.roles & _REFUND_ELIGIBILITY_SERVICE_ROLES)
        )
        if not is_allowed:
            raise ForbiddenError("actor is not allowed to query refund payment eligibility")
        tenant_id = require_uuid(context.tenant_id, "tenant_id")
        original_payment_id = require_uuid(original_payment_id, "original_payment_id")
        if expected_clearance_version is not None and (
            type(expected_clearance_version) is not int or expected_clearance_version < 1
        ):
            raise ValidationError(
                "expected_clearance_version must be a positive integer",
                field_name="expected_clearance_version",
            )
        if expected_clearance_id is not None:
            expected_clearance_id = require_uuid(expected_clearance_id, "expected_clearance_id")
        if correlation_id is not None:
            require_uuid(correlation_id, "X-Correlation-Id")
        def indeterminate(checked_at: datetime | None = None) -> RefundPaymentEligibility:
            return RefundPaymentEligibility(
                tenant_id=tenant_id,
                original_payment_id=original_payment_id,
                linkage="indeterminate",
                status="indeterminate",
                eligible=False,
                checked_at=self._clock() if checked_at is None else checked_at,
                version_changed=False,
                policy_status="TBD",
            )

        if self.original_payments is None:
            return indeterminate()
        try:
            payment = self.original_payments.confirmed_payment(tenant_id, original_payment_id)
        except (DependencyUnavailableError, OSError, RuntimeError):
            return indeterminate()
        if payment is None:
            return indeterminate()
        try:
            payment_application_id = require_uuid(payment.application_id, "application_id")
            payment_customer_id = require_uuid(payment.customer_id, "customer_id")
        except ValidationError:
            return indeterminate()
        try:
            owner_customer = self.application_access.customer_for(tenant_id, payment_application_id)
        except (DependencyUnavailableError, OSError, RuntimeError):
            return indeterminate()
        if owner_customer is None:
            return indeterminate()
        try:
            owner_customer = require_uuid(owner_customer, "customer_id")
        except ValidationError:
            return indeterminate()
        if owner_customer != payment_customer_id:
            return indeterminate()

        def query(state: StoreState) -> RefundPaymentEligibility:
            case_id = state.case_id_by_payment.get((tenant_id, original_payment_id))
            if case_id is None:
                checked_at = self._clock()
                if expected_clearance_version is not None or expected_clearance_id is not None:
                    return RefundPaymentEligibility(
                        tenant_id=tenant_id,
                        original_payment_id=original_payment_id,
                        linkage="unlinked",
                        status="version_changed",
                        eligible=False,
                        checked_at=checked_at,
                        version_changed=True,
                        policy_status="TBD",
                    )
                return RefundPaymentEligibility(
                    tenant_id=tenant_id,
                    original_payment_id=original_payment_id,
                    linkage="unlinked",
                    status="not_linked",
                    eligible=True,
                    checked_at=checked_at,
                    version_changed=False,
                    policy_status="TBD",
                )
            case = state.cases.get((tenant_id, case_id))
            if case is None or case.application_id != payment_application_id or case.customer_id != payment_customer_id:
                return indeterminate()
            clearance = self._latest_clearance(state, tenant_id, case.application_id)
            checked_at = self._clock()
            if clearance is None:
                version_changed = expected_clearance_version is not None or expected_clearance_id is not None
                return RefundPaymentEligibility(
                    tenant_id=tenant_id,
                    original_payment_id=original_payment_id,
                    linkage="linked",
                    status="pending",
                    eligible=False,
                    checked_at=checked_at,
                    version_changed=version_changed,
                    policy_status="TBD",
                )
            effective = clearance.decision
            if effective == "approved" and clearance.valid_until <= checked_at:
                effective = "expired"
            if effective == "approved" and case.state not in _CASE_RESOLVED:
                effective = "pending"
            if effective not in {"pending", "approved", "denied", "expired"}:
                return indeterminate(checked_at)
            version_changed = (
                (expected_clearance_version is not None and clearance.version != expected_clearance_version)
                or (expected_clearance_id is not None and clearance.id != expected_clearance_id)
            )
            if effective == "approved":
                status = "version_changed" if version_changed else "approved"
                eligible = not version_changed
            else:
                status = effective
                eligible = False
            return RefundPaymentEligibility(
                tenant_id=tenant_id,
                original_payment_id=original_payment_id,
                linkage="linked",
                status=status,
                eligible=eligible,
                clearance_id=clearance.id,
                clearance_version=clearance.version,
                decided_at=clearance.decided_at,
                expires_at=clearance.valid_until,
                checked_at=checked_at,
                version_changed=version_changed,
                policy_status="TBD",
            )

        try:
            return self.repository.read(
                query,
                scope=Scope(tenant_id, "payment_eligibility", payment_id=original_payment_id),
            )
        except (DependencyUnavailableError, OSError):
            return indeterminate()

    def _case_detail(self, state: StoreState, case: AmlCaseFile, context: ActorContext) -> dict[str, Any]:
        screenings = [state.screenings[(case.tenant_id, ref)] for ref in case.screening_ids]
        actions = sorted(
            # Whether to file is shown by the dedicated filing read only. An audit grant opens this view.
            (row for (tenant, _), row in state.case_actions.items()
             if tenant == case.tenant_id and row.case_id == case.id and row.action_code != NO_FILING),
            key=lambda row: row.occurred_at,
        )
        # A time-boxed audit grant covers this case only, never the original one.
        related = {} if self._is_scoped_auditor(context) else {
            "original_decision": reviews.original_decision(state, case),
            "neutral_status": self._neutral_status(state, case),
            "customer_submission": self._customer_submission(state, case),
        }
        return {
            **case.to_api(self._case_actions(case, context)),
            **related,
            "triggers": self._triggers(state, case),
            "available_case_actions": self._available_case_actions(case, context),
            "policy_status": "TBD",
            "evidence_previews": [
                {"asset_id": ref, "text": preview}
                for ref in case.restricted_evidence_ids
                if (preview := self.evidence.restricted_preview(case.tenant_id, ref))
            ],
            "screenings": [
                {
                    "id": row.id, "provider": row.provider, "list_version": row.list_version, "result": row.state,
                    "policy_version": row.policy_version, "screened_at": wire_time(row.screened_at),
                    "result_asset_id": row.result_asset_id, "trigger": row.reason_code,
                    "requested_at": wire_time(row.created_at), "identity_asset_id": row.restricted_identity_asset_id or None,
                    "identity_preview": self._preview(case.tenant_id, row.restricted_identity_asset_id),
                    "result_preview": self._preview(case.tenant_id, row.result_asset_id),
                }
                for row in screenings if row.screened_at is not None
            ],
            "third_party_payments": [
                {"original_payment_id": ref, "policy_version": version} for ref, version in case.payment_refs.items()
            ],
            "actions": [
                {
                    "id": row.id, "actor_id": row.actor_id, "action": row.action_code, "reason_code": row.reason_code,
                    "occurred_at": wire_time(row.occurred_at), "note_asset_id": row.restricted_note_asset_id,
                    "due_at": wire_time(row.due_at) if row.due_at else None, "requested_items": row.requested_items,
                    "recommendation": row.recommendation, "restriction_scope": row.restriction_scope,
                    "release_conditions": row.release_conditions, "related_case_id": row.related_case_id,
                }
                for row in actions
            ],
        }

    def _preview(self, tenant_id: str, asset_id: str | None) -> str | None:
        return self.evidence.restricted_preview(tenant_id, asset_id) if asset_id else None

    def _customer_submission(self, state: StoreState, case: AmlCaseFile) -> dict[str, Any] | None:
        """The customer's latest own filing, to check against the open request. Showing it adopts nothing."""
        ref = state.declaration_by_application.get((case.tenant_id, case.application_id))
        if ref is None:
            return None
        row = state.declarations[(case.tenant_id, ref)]
        return {
            "version": row.version, "state": row.state, "received_at": wire_time(row.received_at),
            "documents": [
                {"asset_id": asset_id, "text": self._preview(case.tenant_id, asset_id)}
                for asset_id in dict.fromkeys([row.restricted_answer_asset_id, *row.restricted_document_ids])
            ],
        }

    def _neutral_status(self, state: StoreState, case: AmlCaseFile) -> dict[str, Any] | None:
        """What the business sees, and whether that decision has left this module yet."""
        clearance = self._latest_clearance(state, case.tenant_id, case.application_id)
        if clearance is None:
            return None
        event = next((
            row for row in state.outbox.values()
            if row.event_type == "business_clearance.changed" and row.aggregate_id == clearance.id
        ), None)
        delivery = {"published": "published", "dead_letter": "failed"}.get(event.status, "pending") if event else "not_recorded"
        current = clearance.to_api([], as_of=self._clock())
        return {**{key: current[key] for key in ("version", "decision", "decided_at", "expires_at")}, "delivery": delivery}

    @staticmethod
    def _triggers(state: StoreState, case: AmlCaseFile) -> list[str]:
        if not case.screening_ids and not case.payment_refs:
            return ["related_review"]  # Only a linked review starts without a check or a payment.
        rows = (state.screenings.get((case.tenant_id, ref)) for ref in case.screening_ids)
        results = {row.state for row in rows if row}
        return [name for name, found in (
            ("new_match", results & {"possible_match", "confirmed_match"}),
            ("data_conflict", "identity_conflict" in results),
            ("enhanced_review", "edd_required" in results),
            ("payment_exception", case.payment_refs),
        ) if found]

    def _in_view(self, state: StoreState, case: AmlCaseFile, view: str, now: datetime) -> bool:
        if view == "review_due":
            if case.state in _CASE_RESOLVED:
                return reviews.review_is_due(state, case, now)
            return case.next_review_due_at is not None and case.next_review_due_at <= now
        if view == "awaiting_supervisor":
            return case.state == "escalated"
        return case.state not in _CASE_RESOLVED and view in self._triggers(state, case)

    def list_aml_cases(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        reference: str | None = None,
        view: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        is_full_access = self._staff(context, {"aml_officer", "aml_supervisor"})
        if not is_full_access and not self._is_scoped_auditor(context):
            self._audit_failure(context, "list_aml_cases", correlation_id, "forbidden")
            raise ForbiddenError("staff role is not allowed for this operation")
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        if state_filter and state_filter not in {"open", "under_review", "escalated", "cleared", "rejected", "closed"}:
            raise ValidationError("state filter is not supported", field_name="state")
        if view is not None and view not in _CASE_VIEWS:
            raise ValidationError("view is not supported", field_name="view")
        correlation_id = self._correlation(correlation_id)
        if reference is not None:
            reference = require_uuid(reference, "reference")
        snapshot_at = as_of or self._clock()

        def query(state: StoreState) -> ServiceResponse:
            # internal_auditor never gets blanket case visibility: the
            # listing is scoped to only the case_ids they hold an active,
            # time-boxed grant for (REQ-M04-010), not the full queue.
            granted_case_ids: set[str] | None = None
            if not is_full_access:
                now = self._clock()
                granted_case_ids = {
                    row.case_id for (tenant, _), row in state.read_grants.items()
                    if tenant == context.tenant_id and row.auditor_actor_id == context.actor_id and row.expires_at > now
                }
            rows = sorted(
                (
                    item for (tenant, _), item in state.cases.items()
                    if tenant == context.tenant_id
                    and item.opened_at <= snapshot_at
                    and (not state_filter or item.state == state_filter)
                    and (reference is None or reference in {item.id, item.application_id} or reference in item.payment_refs)
                    and (view is None or self._in_view(state, item, view, snapshot_at))
                    and (not cursor or item.id > cursor)
                    and (granted_case_ids is None or item.id in granted_case_ids)
                ),
                key=lambda item: item.id,
            )
            page = rows[:limit]
            self._audit(state, context, "list_aml_cases", "aml_case", None, None, correlation_id, "succeeded")
            return ServiceResponse(
                {
                    "items": [
                        {**item.to_api(self._case_actions(item, context)), "triggers": self._triggers(state, item)} for item in page
                    ],
                    "next_cursor": page[-1].id if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.atomic(query, scope=Scope(context.tenant_id, "cases"))

    def list_aml_screenings(
        self, context: ActorContext, *, application_id: str | None = None, cursor: str | None = None,
        limit: int = 50, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Checks that have no answer yet, or one application's complete check history.

        Clean checks never form a queue of their own: they are only listed when
        an officer looks up that application.
        """
        operation = "list_aml_screenings"
        self._authorize_staff(context, _AML_ROLES, action=operation, correlation_id=correlation_id)
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        if application_id is not None:
            application_id = require_uuid(application_id, "application_id")
        if cursor is not None:
            cursor = require_uuid(cursor, "cursor")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            rows = sorted(
                (row for (tenant, _), row in state.screenings.items() if tenant == context.tenant_id),
                key=lambda row: (row.created_at, row.id), reverse=True,
            )
            latest: dict[str, str] = {}
            for row in rows:
                latest.setdefault(row.application_id, row.id)
            if application_id is None:
                rows = [row for row in rows if latest[row.application_id] == row.id
                        and (row.state in {"pending", "error"} or row.manual_required)]
            else:
                rows = [row for row in rows if row.application_id == application_id]
            if cursor is not None:
                position = next((index for index, row in enumerate(rows) if row.id == cursor), None)
                if position is None:
                    raise ValidationError("cursor is no longer available", field_name="cursor")
                rows = rows[position + 1:]
            jobs = {job.payload["screening_id"]: job for (tenant, _), job in state.jobs.items() if tenant == context.tenant_id}
            self._audit(state, context, operation, "aml_screening", None, None, correlation_id, "succeeded")
            page = rows[:limit]
            return ServiceResponse({
                "items": [self._screening_row(row, jobs.get(row.id), latest[row.application_id] == row.id, context) for row in page],
                "next_cursor": page[-1].id if len(rows) > limit else None,
            })

        return self.repository.atomic(query, scope=Scope(context.tenant_id, "cases"))

    def _screening_row(self, row: AmlScreening, job: Job | None, is_latest: bool, context: ActorContext) -> dict[str, Any]:
        unfinished = row.state in {"pending", "error"} or row.manual_required
        # While the original request is still being sent there is nothing to start again.
        sending = row.state == "pending" and job is not None and job.status in {"pending", "retry", "leased"}
        can_retry = is_latest and unfinished and not sending and self._staff(context, {"aml_officer"})
        return {
            **row.to_api(["start_aml_screening"] if can_retry else []),
            "kyc_submission_id": row.submission_id, "scope": list(row.scope), "reason_code": row.reason_code,
            "restricted_identity_asset_id": row.restricted_identity_asset_id or None,
            "manual_required": row.manual_required,
            "dispatch_state": job.status if job else None, "dispatch_error_code": job.last_error_code if job else None,
        }

    def list_aml_filings(
        self, context: ActorContext, *, view: str | None = None, cursor: str | None = None,
        limit: int = 50, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """S17.3 work list. Filing progress stays out of the generic case list and audit grants.

        A decided case without any draft is listed until it closes: a supervisor still has to say whether to file.
        """
        operation = "list_aml_filings"
        self._authorize_staff(context, _AML_ROLES, action=operation, correlation_id=correlation_id)
        if view is not None and view not in _FILING_VIEWS:
            raise ValidationError("view is not supported", field_name="view")
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        if cursor is not None:
            cursor = require_uuid(cursor, "cursor")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            current = dict(state.filing_states)
            for key, case in state.cases.items():
                history = state.filings.get(key, [])
                if history:
                    current[key] = (history[-1].document.revision, history[-1].state)
                if filing.standing_no_filing(history, _no_filing_decisions(state, case)):
                    current[key] = (len(history), "no_filing")
                if case.state in {"cleared", "rejected"}:
                    current.setdefault(key, (0, "undecided"))
                elif current.get(key, (1, ""))[0] == 0:
                    del current[key]
            rows = sorted(
                (case_id, revision, filing_state) for (tenant, case_id), (revision, filing_state) in current.items()
                if tenant == context.tenant_id and (cursor is None or case_id > cursor)
                and (view is None or filing_state in _FILING_VIEWS[view])
            )
            items = []
            for case_id, revision, filing_state in rows[:limit]:
                case = self._stored_case(state, context.tenant_id, case_id)
                items.append({
                    "case_id": case.id, "application_id": case.application_id, "case_state": case.state,
                    "case_version": case.version, "revision": revision or None, "state": filing_state,
                    "updated_at": wire_time(case.updated_at),
                    "next_review_due_at": wire_time(case.next_review_due_at) if case.next_review_due_at else None,
                })
            self._audit(state, context, operation, "aml_case", None, None, correlation_id, "succeeded")
            return ServiceResponse({"items": items, "next_cursor": items[-1]["case_id"] if len(rows) > limit else None})

        return self.repository.atomic(query, scope=Scope(context.tenant_id, "filing"))

    def get_aml_case(self, context: ActorContext, aml_case_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        aml_case_id = require_uuid(aml_case_id, "aml_case_id")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            # Authorize using only the case_id, before the case lookup: an
            # unauthorized actor must get the same Forbidden either way,
            # never a different error depending on whether the case
            # actually exists (UAT-M04-003 / SA-SD §12 existence oracle).
            self._authorize_case_read(state, context, aml_case_id)
            case = self._stored_case(state, context.tenant_id, aml_case_id)
            self._audit(state, context, "get_aml_case", "aml_case", case.id, case.version, correlation_id, "succeeded")
            return ServiceResponse(self._case_detail(state, case, context), etag=self._etag(case.version))

        try:
            if not self._staff(context, _AML_ROLES) and not self._is_scoped_auditor(context):
                raise ForbiddenError("actor cannot read this AML case")
            auditor = None if self._staff(context, _AML_ROLES) else context.actor_id
            return self.repository.atomic(query, scope=Scope(context.tenant_id, "cases", aml_case_id, auditor_id=auditor))
        except DomainError as exc:
            self._audit_failure(context, "get_aml_case", correlation_id, exc.code, aml_case_id)
            raise

    def get_business_clearance(self, context: ActorContext, application_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize_staff(context, {"company_acceptor"}, action="get_business_clearance", correlation_id=correlation_id)
        application_id = require_uuid(application_id, "application_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def query(state: StoreState) -> ServiceResponse:
            clearance = self._latest_clearance(state, context.tenant_id, application_id)
            self._audit(state, context, "get_business_clearance", "business_clearance", clearance.id if clearance else None, clearance.version if clearance else None, correlation_id, "succeeded")
            if clearance is None:
                synthetic = BusinessClearance(
                    id=new_id(), tenant_id=context.tenant_id, version=1, created_at=now, updated_at=now,
                    application_id=application_id, customer_id=self.application_access.customer_for(context.tenant_id, application_id) or application_id,
                    decision="pending", policy_version="awaiting_screening-v1", decided_by=_SYSTEM_ACTOR_ID,
                    decided_at=now, valid_until=now + _PENDING_VALIDITY, safe_reason_code="awaiting_screening",
                )
                synthetic.decided_at = None  # type: ignore[assignment]
                return ServiceResponse(self._nullable_clearance_payload(synthetic, now))
            return ServiceResponse(clearance.to_api([], as_of=now), etag=self._etag(clearance.version))

        return self.repository.atomic(query, scope=Scope(context.tenant_id, "clearance"))

    # ---- internal administrative capability (not yet a public route) -----

    def grant_case_read(
        self,
        context: ActorContext,
        case_id: str,
        auditor_actor_id: str,
        *,
        reason_code: str,
        expires_at: datetime,
    ) -> AmlCaseReadGrant:
        """Fail-closed internal grant pending shared API/event registration.

        Internal audit access to a specific restricted case must be explicitly
        time-boxed; it is never derived from the aml_officer/aml_supervisor role.
        """
        self._authorize_staff(context, {"aml_supervisor"})
        case_id = require_uuid(case_id, "case_id")
        auditor_actor_id = require_uuid(auditor_actor_id, "auditor_actor_id")
        if not reason_code.strip():
            raise ValidationError("reason_code is required", field_name="reason_code")
        now = self._clock()
        if expires_at <= now:
            raise ValidationError("expires_at must be in the future", field_name="expires_at")
        grant = AmlCaseReadGrant(
            id=new_id(), tenant_id=context.tenant_id, case_id=case_id, auditor_actor_id=auditor_actor_id,
            granted_by=context.actor_id, reason_code=reason_code[:80], created_at=now, expires_at=expires_at,
        )

        def save(state: StoreState) -> AmlCaseReadGrant:
            self._stored_case(state, context.tenant_id, case_id)
            state.read_grants[(context.tenant_id, grant.id)] = grant
            return grant

        return self.repository.atomic(save, scope=Scope(context.tenant_id, "cases", case_id))

    def apply_legal_hold(self, context: ActorContext, case_id: str, *, reason_code: str) -> AmlCaseFile:
        """Fail-closed internal retention capability pending shared core.legal_hold API."""
        self._authorize_staff(context, {"aml_supervisor"})
        case_id = require_uuid(case_id, "case_id")
        if not reason_code.strip():
            raise ValidationError("reason_code is required", field_name="reason_code")

        def apply(state: StoreState) -> AmlCaseFile:
            case = self._stored_case(state, context.tenant_id, case_id)
            case.legal_hold = True
            case.legal_hold_reason_code = reason_code[:80]
            case.updated_at = self._clock()
            return case

        return self.repository.atomic(apply, scope=Scope(context.tenant_id, "cases", case_id))

    # ---- command transaction helpers --------------------------------------

    def _run_command(
        self,
        context: ActorContext,
        operation: str,
        key: str,
        request: dict[str, Any],
        correlation_id: str,
        mutate: Callable[[StoreState], _Outcome],
        *, filing_case_id: str | None = None, closing_case_id: str | None = None,
    ) -> ServiceResponse:
        if not _KEY_RE.fullmatch(key):
            raise ValidationError("Idempotency-Key must match the published contract", field_name="Idempotency-Key")
        fingerprint = canonical_hash(request)
        receipt_key = (context.tenant_id, context.actor_id, operation, key)

        def transaction(state: StoreState) -> tuple[_Outcome, bool]:
            receipt = state.idempotency.get(receipt_key)
            if receipt:
                if receipt.request_sha256 != fingerprint:
                    raise ConflictError("Idempotency-Key was already used with a different payload", code="idempotency_conflict")
                return _Outcome(receipt.response_value, receipt.response_status, "replay", None, None, receipt.error), True
            outcome = mutate(state)
            self._audit(
                state, context, outcome.audit_action or operation, outcome.aggregate_type, outcome.aggregate_id, outcome.aggregate_version,
                correlation_id, outcome.error.code if outcome.error else "succeeded", outcome.error.code if outcome.error else None,
            )
            if not outcome.error:
                for event_type, aggregate_id, aggregate_version, payload in outcome.events:
                    self._emit(
                        state, event_type=event_type, tenant_id=context.tenant_id, aggregate_id=aggregate_id,
                        aggregate_version=aggregate_version, correlation_id=correlation_id,
                        idempotency_key=f"{key}:{event_type}:{aggregate_id}", payload=payload, now=self._clock(),
                    )
            state.idempotency[receipt_key] = IdempotencyReceipt(
                tenant_id=context.tenant_id, actor_id=context.actor_id, operation=operation, key=key,
                request_sha256=fingerprint, response_status=outcome.status, response_value=outcome.value,
                error=outcome.error, completed_at=self._clock(),
            )
            return outcome, False

        try:
            area = {
                "submit_aml_declaration": "declarations",
                "start_aml_screening": "start",
            }.get(operation, "domain")
            scope = Scope(context.tenant_id, "filing" if filing_case_id else area,
                          filing_case_id or closing_case_id, (context.actor_id, operation, key))
            outcome, replayed = self.repository.atomic(transaction, scope=scope)
        except DomainError as exc:
            self._audit_failure(context, operation, correlation_id, exc.code)
            raise
        if outcome.error:
            raise outcome.error
        etag = self._etag(outcome.aggregate_version) if outcome.aggregate_version else None
        return ServiceResponse(outcome.value, outcome.status, etag, replayed)

    @staticmethod
    def _emit(
        state: StoreState, *, event_type: str, tenant_id: str, aggregate_id: str, aggregate_version: int,
        correlation_id: str, idempotency_key: str, payload: dict[str, Any], now: datetime,
    ) -> None:
        aggregate_type = {
            "aml.case_changed": "aml_case", "application.information_requested": "information_request",
        }.get(event_type, "business_clearance")
        classification = "aml_restricted" if event_type == "aml.case_changed" else "customer_confidential"
        sequence = 1 + max(
            (event.sequence_no for (tenant, _), event in state.outbox.items() if tenant == tenant_id and event.aggregate_type == aggregate_type and event.aggregate_id == aggregate_id),
            default=0,
        )
        event = OutboxEvent(
            event_id=new_id(), event_type=event_type, tenant_id=tenant_id, aggregate_type=aggregate_type,
            aggregate_id=aggregate_id, aggregate_version=aggregate_version, sequence_no=sequence,
            correlation_id=correlation_id, causation_id=None, idempotency_key=idempotency_key,
            classification=classification, payload=payload, occurred_at=now, emitted_at=now,
        )
        state.outbox[(tenant_id, event.event_id)] = event

    # ---- aggregate helpers --------------------------------------------------

    def _append_clearance(
        self, state: StoreState, tenant_id: str, application_id: str, customer_id: str, *,
        decision: str, policy_version: str, decided_by: str, decided_at: datetime, valid_until: datetime,
        safe_reason_code: str, case_id: str | None,
    ) -> BusinessClearance:
        clearance = BusinessClearance(
            id=new_id(), tenant_id=tenant_id, version=1 + len(state.clearance_by_application.get((tenant_id, application_id), [])),
            created_at=decided_at, updated_at=decided_at, application_id=application_id, customer_id=customer_id,
            decision=decision, policy_version=policy_version, decided_by=decided_by, decided_at=decided_at,
            valid_until=valid_until, safe_reason_code=safe_reason_code, case_id=case_id,
        )
        state.clearances[(tenant_id, clearance.id)] = clearance
        state.clearance_by_application.setdefault((tenant_id, application_id), []).append(clearance.id)
        return clearance

    @staticmethod
    def _latest_clearance(state: StoreState, tenant_id: str, application_id: str) -> BusinessClearance | None:
        ids = state.clearance_by_application.get((tenant_id, application_id))
        if not ids:
            return None
        return state.clearances[(tenant_id, ids[-1])]

    def _standing_denial(self, state: StoreState, case: AmlCaseFile) -> BusinessClearance | None:
        """Asking for evidence never lifts the restriction under review; only a new decision does."""
        current = self._latest_clearance(state, case.tenant_id, case.application_id)
        return current if current is not None and current.decision == "denied" else None

    @staticmethod
    def _clearance_event_payload(clearance: BusinessClearance) -> dict[str, Any]:
        return {
            "clearance_id": clearance.id,
            "application_id": clearance.application_id,
            "decision": clearance.decision,
            "expires_at": wire_time(clearance.valid_until) if clearance.valid_until else None,
        }

    @staticmethod
    def _nullable_clearance_payload(clearance: BusinessClearance, now: datetime) -> dict[str, Any]:
        return {
            "id": clearance.id,
            "tenant_id": clearance.tenant_id,
            "version": clearance.version,
            "created_at": wire_time(clearance.created_at),
            "updated_at": wire_time(clearance.updated_at),
            "allowed_actions": [],
            "application_id": clearance.application_id,
            "customer_id": clearance.customer_id,
            "decision": "pending",
            "decided_at": None,
            "expires_at": None,
            "policy_version": clearance.policy_version,
        }

    @staticmethod
    def _blocking_case_for(state: StoreState, tenant_id: str, application_id: str, customer_id: str) -> AmlCaseFile | None:
        # Read the append-only decisions in order: a supervisor release (an
        # approval bound to a case) covers every denial made before it. A
        # rejected case without that evidence keeps blocking.
        # A case closed after its own release does not block either.
        denied: set[str | None] = set()
        released: set[str | None] = set()
        for ref in state.clearance_by_application.get((tenant_id, application_id), []):
            clearance = state.clearances[(tenant_id, ref)]
            if clearance.decision == "denied":
                denied.add(clearance.case_id)
            elif clearance.decision == "approved" and clearance.case_id is not None:
                released |= denied | {clearance.case_id}
        return next(
            (
                case for (tenant, _), case in state.cases.items()
                if tenant == tenant_id
                and case.application_id == application_id
                and case.customer_id == customer_id
                and case.state in _CASE_BLOCKS_AUTO_CLEAR
                and case.id not in released
            ),
            None,
        )

    @staticmethod
    def _newer_failed_screening_for(state: StoreState, screening: AmlScreening) -> AmlScreening | None:
        seen_current = False
        latest: AmlScreening | None = None
        for (tenant, _), other in state.screenings.items():
            if tenant != screening.tenant_id:
                continue
            if other.id == screening.id:
                seen_current = True
                continue
            if other.application_id != screening.application_id or other.customer_id != screening.customer_id:
                continue
            if other.state != "error":
                continue
            if other.created_at > screening.created_at or (
                other.created_at == screening.created_at and seen_current
            ):
                if latest is None or other.created_at >= latest.created_at:
                    latest = other
        return latest

    @staticmethod
    def _active_case(state: StoreState, tenant_id: str, application_id: str, customer_id: str) -> AmlCaseFile | None:
        return reviews.active_case(state, tenant_id, application_id, customer_id)

    def _open_or_attach_case(
        self, state: StoreState, context: ActorContext, screening: AmlScreening, restricted_evidence_id: str, now: datetime,
    ) -> AmlCaseFile:
        existing = self._active_case(state, context.tenant_id, screening.application_id, screening.customer_id)
        if existing:
            if screening.id not in existing.screening_ids:
                existing.screening_ids.append(screening.id)
            if restricted_evidence_id not in existing.restricted_evidence_ids:
                existing.restricted_evidence_ids.append(restricted_evidence_id)
            existing.version += 1
            existing.updated_at = now
            screening.case_id = existing.id
            return existing
        case = AmlCaseFile(
            id=new_id(), tenant_id=context.tenant_id, version=1, created_at=now, updated_at=now,
            customer_id=screening.customer_id, application_id=screening.application_id,
            screening_ids=[screening.id], opened_at=now, state="open", risk_level="standard",
            restricted_evidence_ids=[restricted_evidence_id],
        )
        state.cases[(context.tenant_id, case.id)] = case
        screening.case_id = case.id
        return case

    @staticmethod
    def _case_policy_version(state: StoreState, case: AmlCaseFile) -> str:
        for screening_id in reversed(case.screening_ids):
            screening = state.screenings.get((case.tenant_id, screening_id))
            if screening:
                return screening.policy_version
        if case.payment_refs:
            return next(reversed(case.payment_refs.values()))
        return "case-decision-v1"

    # ---- authorization and validation --------------------------------------

    def _authorize_declaration(self, context: ActorContext, customer_id: str, *, action: str, correlation_id: str | None) -> None:
        # Caller already rejected any principal that is neither a customer nor
        # aml_officer staff; only the customer-ownership check remains here.
        if context.principal_type == "customer" and context.customer_id != customer_id:
            self._audit_failure(context, action, correlation_id, "resource_not_found")
            raise NotFoundError("application was not found")

    def _authorize_staff(self, context: ActorContext, roles: set[str], *, action: str | None = None, correlation_id: str | None = None) -> None:
        if self._staff(context, roles):
            return
        if action:
            self._audit_failure(context, action, correlation_id, "forbidden")
        raise ForbiddenError("staff role is not allowed for this operation")

    def _authorize_service(self, context: ActorContext, roles: set[str], *, action: str | None = None, correlation_id: str | None = None) -> None:
        if context.principal_type == "service" and bool(context.roles & roles):
            return
        if action:
            self._audit_failure(context, action, correlation_id, "forbidden")
        raise ForbiddenError("integration adapter role is not allowed for this operation")

    def _authorize_case_read(self, state: StoreState, context: ActorContext, case_id: str) -> None:
        if self._staff(context, {"aml_officer", "aml_supervisor"}):
            return
        if self._is_scoped_auditor(context):
            now = self._clock()
            grant = next(
                (
                    row for (tenant, _), row in state.read_grants.items()
                    if tenant == context.tenant_id and row.case_id == case_id
                    and row.auditor_actor_id == context.actor_id and row.expires_at > now
                ),
                None,
            )
            if grant:
                return
        raise ForbiddenError("actor cannot read this AML case")

    def _is_scoped_auditor(self, context: ActorContext) -> bool:
        return self._staff(context, {"internal_auditor"}) and "platform_admin" not in context.roles

    def _authorize_webhook(self, webhook_timestamp: str | None, webhook_nonce: str | None, integration_key_id: str | None) -> None:
        if not isinstance(webhook_timestamp, str) or not _WEBHOOK_TIMESTAMP_RE.fullmatch(webhook_timestamp):
            raise UnauthorizedError("X-Webhook-Timestamp must be a signed 10-digit Unix timestamp", code="webhook_signature_invalid")
        signed_at = datetime.fromtimestamp(int(webhook_timestamp), tz=timezone.utc)
        if abs((self._clock() - signed_at).total_seconds()) > _WEBHOOK_SKEW_SECONDS:
            raise UnauthorizedError("X-Webhook-Timestamp is outside the allowed clock skew", code="webhook_signature_expired")
        if not isinstance(webhook_nonce, str) or not 16 <= len(webhook_nonce) <= 128:
            raise UnauthorizedError("X-Webhook-Nonce must contain 16 to 128 characters", code="webhook_signature_invalid")
        if not isinstance(integration_key_id, str) or not 8 <= len(integration_key_id) <= 128:
            raise UnauthorizedError("X-Integration-Key-Id must contain 8 to 128 characters", code="webhook_signature_invalid")

    @staticmethod
    def _staff(context: ActorContext, roles: set[str]) -> bool:
        return context.principal_type == "staff" and bool(context.roles & roles)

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
    def _codes(body: dict[str, Any], name: str, supported: set[str]) -> list[str]:
        values = body.get(name, [])
        if not isinstance(values, list) or any(not isinstance(value, str) or value not in supported for value in values):
            raise ValidationError(f"{name} contains an unsupported value", field_name=name)
        if len(set(values)) != len(values):
            raise ValidationError(f"{name} must not repeat a value", field_name=name)
        return list(values)

    @staticmethod
    def _cas(current: int, expected: int | None) -> None:
        if expected is None:
            raise PreconditionRequiredError("If-Match is required")
        if current != expected:
            raise StaleVersionError("resource version has changed", current_version=current)

    @staticmethod
    def _parse_time(value: str, field_name: str) -> datetime:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError
            return parsed.astimezone(timezone.utc)
        except (ValueError, AttributeError) as exc:
            raise ValidationError(f"{field_name} must be an RFC3339 timestamp", field_name=field_name) from exc

    @staticmethod
    def _correlation(value: str | None) -> str:
        return require_uuid(value, "X-Correlation-Id") if value else new_id()

    @staticmethod
    def _etag(version: int) -> str:
        return f'"{version}"'

    @staticmethod
    def _stored_case(state: StoreState, tenant_id: str, case_id: str) -> AmlCaseFile:
        case = state.cases.get((tenant_id, case_id))
        if not case:
            raise NotFoundError("AML case was not found")
        return case

    def _case_actions(self, case: AmlCaseFile, context: ActorContext) -> list[str]:
        # The relationship decision ends investigation, not the filing: it has its
        # own lifecycle. On an open case the two actions below also cover filing.
        resolved = case.state in _CASE_RESOLVED
        actions: list[str] = []
        if self._staff(context, {"aml_officer"}):
            actions.append("command_aml_filing" if resolved else "add_aml_case_action")
        if self._staff(context, {"aml_supervisor"}) and context.actor_id not in case.maker_actor_ids:
            actions.append("command_aml_filing" if resolved else "decide_aml_case")
        return sorted(set(actions))

    def _available_case_actions(self, case: AmlCaseFile, context: ActorContext) -> list[str]:
        """Which add_aml_case_action values this officer may use on the case as it stands."""
        if not self._staff(context, {"aml_officer"}):
            return []
        if case.state not in _CASE_RESOLVED:
            return ["record_investigation", "request_edd", "request_information", "escalate"]
        return ["open_related_review"] + (["close_case"] if case.state != "closed" else [])

    def _audit(
        self, state: StoreState, context: ActorContext, action: str, aggregate_type: str, aggregate_id: str | None,
        aggregate_version: int | None, correlation_id: str, result: str, reason_code: str | None = None,
    ) -> None:
        state.audit_events.append(
            AuditEvent(
                id=new_id(), tenant_id=context.tenant_id, actor_id=context.actor_id, purpose=context.purpose,
                action=f"m04.{action}", aggregate_type=aggregate_type, aggregate_id=aggregate_id,
                aggregate_version=aggregate_version, correlation_id=correlation_id, result=result,
                reason_code=reason_code, recorded_at=self._clock(),
            )
        )

    def _audit_failure(self, context: ActorContext, action: str, correlation_id: str | None, reason_code: str, aggregate_id: str | None = None) -> None:
        correlation = self._correlation(correlation_id)

        def record(state: StoreState) -> None:
            self._audit(state, context, action, "security" if aggregate_id is None else "aml_case", aggregate_id, None, correlation, "rejected", reason_code)

        self.repository.atomic(record, scope=Scope(context.tenant_id, "audit"))
