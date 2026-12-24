from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hmac
import re
from hashlib import sha256
from typing import Any, Callable
from uuid import NAMESPACE_URL, UUID, uuid5

from .domain import (
    EVIDENCE_REQUESTED,
    ActorContext,
    Application,
    AuditEvent,
    ConflictError,
    Consent,
    Customer,
    DependencyUnavailableError,
    DomainError,
    ExternalIdentity,
    ForbiddenError,
    Job,
    LegendFlowRegistration,
    MergeCase,
    NotFoundError,
    OutboxEvent,
    PreconditionRequiredError,
    StaleVersionError,
    RegistrationAttachment,
    RegistrationConsentVersion,
    RegistrationCorrectionRequest,
    UnauthorizedError,
    ValidationError,
    canonical_hash,
    new_id,
    require_uuid,
    utc_now,
    wire_time,
)
from .ports import CustomerSourcePort, EvidencePort, IdentityProviderPort, VerifiedIdentity
from .repository import CommandReceipt, Repository, Scope, StoreState


_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_SHA_RE = re.compile(r"^[a-f0-9]{64}$")
_PROVIDERS = {"legendflow", "line", "email", "phone"}
_INTENTS = {"new", "renewal", "upgrade", "reactivation"}
_REGISTRATION_SUBMISSION_STATES = {"unsubmitted", "submitted", "sync_failed"}
_REGISTRATION_STATES = {"unsubmitted", "sync_failed", "attachment_unreadable", "data_inconsistent", "validated"}
_REGISTRATION_ATTACHMENT_MEDIA_TYPES = {"application/pdf", "application/json", "text/plain", "image/jpeg", "image/png"}
_REGISTRATION_CONSENT_PURPOSES = {"privacy", "electronic_signing", "suitability_declaration"}
_CUSTOMER_360_SOURCE_ROLES = {
    "contracts": {"cms_operator", "cms_supervisor", "contract_operator", "contract_supervisor", "company_acceptor", "finance_operator", "finance_checker", "internal_auditor"},
    "profile": {"cms_operator", "cms_supervisor", "kyc_reviewer", "suitability_reviewer", "internal_auditor"},
    "portfolios": {"cms_operator", "cms_supervisor", "contract_operator", "contract_supervisor", "company_acceptor", "internal_auditor"},
    "signals": {"cms_operator", "cms_supervisor", "internal_auditor"},
    "opportunities": {"cms_operator", "cms_supervisor", "internal_auditor"},
    "services": {"cms_operator", "cms_supervisor", "internal_auditor"},
    "finance": {"finance_operator", "finance_checker", "internal_auditor"},
}
# Only these outcomes leave nothing to assign. Any other kind or state, including one added later, stops a merge.
_SETTLED_STATES = {
    "contract": {"expired", "terminated"},
    "payment": {"failed", "refunded"},
    "refund": {"confirmed", "accounting_adjusted", "closed", "rejected"},
}
_CONSENT_PURPOSES = {
    "privacy",
    "electronic_signing",
    "marketing",
    "service_notification",
    "aml_declaration",
    "suitability_declaration",
}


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


class CustomerIdentityApplicationService:
    """M01 command/query application service.

    Every state-changing operation is executed through one repository callback,
    making domain state, audit, outbox and the idempotency receipt atomic. The
    external identity proof is verified before that transaction and is never
    persisted as a raw token.
    """

    def __init__(
        self,
        repository: Repository,
        identity_provider: IdentityProviderPort,
        evidence: EvidencePort,
        customer_sources: CustomerSourcePort,
        *,
        hmac_key: bytes,
        clock: Callable[[], datetime] = utc_now,
        environment: str = "test",
    ) -> None:
        if not isinstance(hmac_key, bytes) or len(hmac_key) < 32:
            raise ValueError("M01 HMAC key must contain at least 32 bytes")
        if environment not in {"development", "test"} or not repository.synthetic_only:
            from .postgres_repository import PostgresRepository

            if type(repository) is not PostgresRepository or any(
                getattr(adapter, "is_fake", None) is not False
                for adapter in (repository, repository.protection, identity_provider, evidence, customer_sources)
            ):
                raise RuntimeError("fake M01 adapters are forbidden in production")
        self.repository = repository
        self.identity_provider = identity_provider
        self.evidence = evidence
        self.customer_sources = customer_sources
        self._hmac_key = hmac_key
        self._clock = clock

    # ---- public commands -------------------------------------------------

    def create_customer(
        self,
        context: ActorContext,
        body: dict[str, Any],
        *,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_create_customer(context)
        self._body(body, {"external_system", "verified_identity_proof_ref", "display_name", "marketing_source_ref"}, {"external_system", "verified_identity_proof_ref"})
        if body["external_system"] not in {"legendflow", "manual"}:
            raise ValidationError("external_system is not supported", field_name="external_system")
        if body["external_system"] == "manual" and not self._staff(context, {"cms_operator"}):
            raise ForbiddenError("manual customer creation requires cms_operator", code="manual_creation_forbidden")
        marketing_source_ref = body.get("marketing_source_ref")
        if marketing_source_ref is not None and (
            not isinstance(marketing_source_ref, str) or len(marketing_source_ref) > 160
        ):
            raise ValidationError(
                "marketing_source_ref must be a string of at most 160 characters", field_name="marketing_source_ref"
            )
        proof_ref = require_uuid(body["verified_identity_proof_ref"], "verified_identity_proof_ref")
        identity = self._verify_identity(context, proof_ref, correlation_id)
        if identity.provider not in _PROVIDERS:
            raise ValidationError("verified identity provider is not supported", field_name="verified_identity_proof_ref")
        now = self._clock()
        if identity.expires_at <= now:
            self._audit_failure(context, "create_customer", correlation_id, "identity_proof_expired")
            raise UnauthorizedError("identity proof has expired", code="identity_proof_expired")
        display_name = str(body.get("display_name") or identity.display_name or "未命名客戶")
        if len(display_name) > 100:
            raise ValidationError("display_name exceeds 100 characters", field_name="display_name")
        correlation_id = self._correlation(correlation_id)

        def mutate(state: StoreState) -> _Outcome:
            customer = self._find_or_create_customer_from_verified_identity(
                state,
                context=context,
                identity=identity,
                proof_ref=proof_ref,
                display_name=display_name,
                marketing_source_ref=marketing_source_ref,
                now=now,
                correlation_id=correlation_id,
                idempotency_key=idempotency_key,
            )
            return self._customer_outcome(state, customer, context, 201)

        return self._run_command(context, "create_customer", idempotency_key, body, correlation_id, mutate)

    def update_customer(
        self,
        context: ActorContext,
        customer_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        customer_id = require_uuid(customer_id, "customer_id")
        self._authorize_customer_resource(context, customer_id, {"cms_operator", "service_agent"})
        self._body(body, {"display_name", "preferred_locale", "contact_update_proof_ref"}, set(), min_properties=1)
        if "display_name" in body and (not isinstance(body["display_name"], str) or len(body["display_name"]) > 100):
            raise ValidationError("display_name must be a string up to 100 characters", field_name="display_name")
        if "preferred_locale" in body and body["preferred_locale"] not in {"zh-TW", "en"}:
            raise ValidationError("preferred_locale is not supported", field_name="preferred_locale")
        proof_ref = body.get("contact_update_proof_ref")
        if proof_ref is not None:
            proof_ref = require_uuid(proof_ref, "contact_update_proof_ref")
            if not self.evidence.exists(context.tenant_id, proof_ref):
                raise ValidationError("contact update proof does not exist", code="evidence_not_found", field_name="contact_update_proof_ref")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            customer = self._stored_customer(state, context.tenant_id, customer_id)
            self._cas(customer.version, expected_version)
            if customer.status == "merged":
                raise ConflictError("merged customer must be updated through the surviving customer", code="customer_merged")
            changed: list[str] = []
            if "display_name" in body and body["display_name"] != customer.display_name:
                customer.display_name = body["display_name"]
                changed.append("display_name")
            if "preferred_locale" in body and body["preferred_locale"] != customer.preferred_locale:
                customer.preferred_locale = body["preferred_locale"]
                changed.append("contact_channel")
            if proof_ref is not None:
                changed.append("identity_evidence")
            if changed:
                customer.version += 1
                customer.updated_at = now
                self._emit(
                    state,
                    event_type="customer.profile_updated",
                    tenant_id=context.tenant_id,
                    aggregate_type="customer",
                    aggregate_id=customer.id,
                    aggregate_version=customer.version,
                    correlation_id=correlation_id,
                    idempotency_key=f"{idempotency_key}:profile-updated",
                    payload={
                        "customer_id": customer.id,
                        "changed_field_codes": sorted(set(changed)),
                        "profile_evidence_ref": proof_ref or correlation_id,
                    },
                    now=now,
                )
            return self._customer_outcome(state, customer, context, 200)

        return self._run_command(context, "update_customer", idempotency_key, {"customer_id": customer_id, **body}, correlation_id, mutate)

    def link_external_identity(
        self,
        context: ActorContext,
        customer_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        customer_id = require_uuid(customer_id, "customer_id")
        self._authorize_customer_resource(context, customer_id, {"cms_operator"})
        self._body(body, {"provider", "verified_proof_ref", "proof_expires_at"}, {"provider", "verified_proof_ref"})
        if body["provider"] not in _PROVIDERS:
            raise ValidationError("provider is not supported", field_name="provider")
        proof_ref = require_uuid(body["verified_proof_ref"], "verified_proof_ref")
        identity = self._verify_identity(context, proof_ref, correlation_id)
        if identity.provider != body["provider"]:
            self._audit_failure(context, "link_external_identity", correlation_id, "identity_provider_mismatch")
            raise UnauthorizedError("proof provider does not match the request", code="identity_provider_mismatch")
        now = self._clock()
        requested_expiry = self._parse_time(body.get("proof_expires_at"), "proof_expires_at") if body.get("proof_expires_at") else identity.expires_at
        if min(identity.expires_at, requested_expiry) <= now:
            raise UnauthorizedError("identity proof has expired", code="identity_proof_expired")
        subject_hmac = self._hmac(f"{identity.provider}:{identity.subject}")
        correlation_id = self._correlation(correlation_id)

        def mutate(state: StoreState) -> _Outcome:
            customer = self._stored_customer(state, context.tenant_id, customer_id)
            self._cas(customer.version, expected_version)
            existing_id = state.identity_index.get((context.tenant_id, identity.provider, subject_hmac))
            if existing_id:
                existing = state.identities[(context.tenant_id, existing_id)]
                if existing.customer_id == customer_id:
                    if existing.status != "verified":
                        error = ConflictError("revoked identity cannot be silently relinked", code="identity_revoked")
                        return _Outcome({}, error.status, "customer", customer_id, customer.version, error)
                    return _Outcome(existing.to_api([]), 201, "customer", customer_id, customer.version)
                if not self._open_merge_exists(state, context.tenant_id, customer_id, existing.customer_id):
                    merge_case = MergeCase(
                        id=new_id(),
                        tenant_id=context.tenant_id,
                        source_customer_id=customer_id,
                        target_customer_id=existing.customer_id,
                        proposer_id=context.actor_id,
                        evidence_asset_ids=[proof_ref],
                        reason_code="external_subject_conflict",
                        created_at=now,
                        updated_at=now,
                    )
                    state.merge_cases[(context.tenant_id, merge_case.id)] = merge_case
                error = ConflictError("external subject is already linked; a restricted merge review was created", code="identity_link_conflict")
                return _Outcome({}, error.status, "customer", customer_id, customer.version, error)
            linked = ExternalIdentity(
                id=new_id(),
                tenant_id=context.tenant_id,
                customer_id=customer_id,
                provider=identity.provider,
                subject_hash=subject_hmac,
                verified_at=identity.verified_at,
                proof_ref=proof_ref,
                created_at=now,
                updated_at=now,
            )
            state.assurance_levels[(context.tenant_id, linked.id)] = identity.assurance_level
            state.identities[(context.tenant_id, linked.id)] = linked
            state.identity_index[(context.tenant_id, identity.provider, subject_hmac)] = linked.id
            customer.version += 1
            customer.updated_at = now
            self._emit(
                state,
                event_type="customer.identity_linked",
                tenant_id=context.tenant_id,
                aggregate_type="customer",
                aggregate_id=customer_id,
                aggregate_version=customer.version,
                correlation_id=correlation_id,
                idempotency_key=f"{idempotency_key}:identity-linked",
                payload={"customer_id": customer_id, "identity_id": linked.id, "provider": linked.provider},
                now=now,
            )
            return _Outcome(linked.to_api([]), 201, "customer", customer_id, customer.version)

        return self._run_command(context, "link_external_identity", idempotency_key, {"customer_id": customer_id, **body}, correlation_id, mutate)

    def revoke_external_identity(
        self,
        context: ActorContext,
        customer_id: str,
        identity_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Fail-closed internal correction command pending shared API/event registration.

        The verified link is retained as revoked evidence; subject indexes and
        historical transactions are never deleted or reassigned.
        """
        self._authorize_staff(context, {"cms_supervisor"})
        customer_id = require_uuid(customer_id, "customer_id")
        identity_id = require_uuid(identity_id, "identity_id")
        self._body(body, {"reason_code", "evidence_asset_ids"}, {"reason_code", "evidence_asset_ids"})
        evidence_ids = body["evidence_asset_ids"]
        if not isinstance(evidence_ids, list) or not 1 <= len(evidence_ids) <= 20:
            raise ValidationError("evidence_asset_ids must contain 1 to 20 items", field_name="evidence_asset_ids")
        evidence_ids = [require_uuid(value, "evidence_asset_ids") for value in evidence_ids]
        if any(not self.evidence.exists(context.tenant_id, value) for value in evidence_ids):
            raise ValidationError("identity correction evidence does not exist", code="evidence_not_found", field_name="evidence_asset_ids")
        if not isinstance(body["reason_code"], str) or not 1 <= len(body["reason_code"]) <= 80:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            customer = self._stored_customer(state, context.tenant_id, customer_id)
            self._cas(customer.version, expected_version)
            identity = state.identities.get((context.tenant_id, identity_id))
            if not identity or identity.customer_id != customer_id:
                raise NotFoundError("identity link was not found")
            if identity.status == "revoked":
                return _Outcome(identity.to_api([]), 200, "customer", customer_id, customer.version)
            identity.status = "revoked"
            identity.version += 1
            identity.updated_at = now
            customer.version += 1
            customer.updated_at = now
            # No event is invented here: API/event stewards must register the
            # proposed customer.identity_revoked contract before publication.
            return _Outcome(identity.to_api([]), 200, "customer", customer_id, customer.version)

        request = {"customer_id": customer_id, "identity_id": identity_id, **body}
        return self._run_command(context, "revoke_external_identity", idempotency_key, request, correlation_id, mutate)

    def propose_customer_merge(
        self,
        context: ActorContext,
        body: dict[str, Any],
        *,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_staff(context, {"cms_operator"})
        self._body(body, {"source_customer_id", "target_customer_id", "evidence_asset_ids", "reason_code"}, {"source_customer_id", "target_customer_id", "evidence_asset_ids", "reason_code"})
        source_id = require_uuid(body["source_customer_id"], "source_customer_id")
        target_id = require_uuid(body["target_customer_id"], "target_customer_id")
        if source_id == target_id:
            raise ValidationError("source and target customer must differ", field_name="target_customer_id")
        evidence_ids = body["evidence_asset_ids"]
        if not isinstance(evidence_ids, list) or not 1 <= len(evidence_ids) <= 20:
            raise ValidationError("evidence_asset_ids must contain 1 to 20 items", field_name="evidence_asset_ids")
        evidence_ids = [require_uuid(value, "evidence_asset_ids") for value in evidence_ids]
        if any(not self.evidence.exists(context.tenant_id, value) for value in evidence_ids):
            raise ValidationError("merge evidence does not exist", code="evidence_not_found", field_name="evidence_asset_ids")
        reason = str(body["reason_code"])
        if not reason or len(reason) > 80:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        if reason.startswith(EVIDENCE_REQUESTED):
            raise ValidationError("reason_code is reserved for merge reviews", field_name="reason_code")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            self._stored_customer(state, context.tenant_id, source_id)
            self._stored_customer(state, context.tenant_id, target_id)
            if self._open_merge_exists(state, context.tenant_id, source_id, target_id):
                existing = next(
                    case for (tenant, _), case in state.merge_cases.items()
                    if tenant == context.tenant_id
                    and case.status == "proposed"
                    and {case.source_customer_id, case.target_customer_id} == {source_id, target_id}
                )
                return self._merge_outcome(existing, context, 201)
            case = MergeCase(
                id=new_id(),
                tenant_id=context.tenant_id,
                source_customer_id=source_id,
                target_customer_id=target_id,
                proposer_id=context.actor_id,
                evidence_asset_ids=evidence_ids,
                reason_code=reason,
                created_at=now,
                updated_at=now,
            )
            state.merge_cases[(context.tenant_id, case.id)] = case
            return self._merge_outcome(case, context, 201)

        return self._run_command(context, "propose_customer_merge", idempotency_key, body, correlation_id, mutate)

    def decide_customer_merge(
        self,
        context: ActorContext,
        merge_case_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_staff(context, {"cms_supervisor"})
        merge_case_id = require_uuid(merge_case_id, "merge_case_id")
        self._body(body, {"decision", "reason_code", "note", "evidence_asset_ids"}, {"decision", "reason_code"})
        if body["decision"] not in {"approve", "reject", "request_changes"}:
            raise ValidationError("decision is not supported", field_name="decision")
        reviewer_evidence = body.get("evidence_asset_ids", [])
        if not isinstance(reviewer_evidence, list) or len(reviewer_evidence) > 30:
            raise ValidationError("evidence_asset_ids must be an array up to 30 items", field_name="evidence_asset_ids")
        reviewer_evidence = [require_uuid(value, "evidence_asset_ids") for value in reviewer_evidence]
        if any(not self.evidence.exists(context.tenant_id, value) for value in reviewer_evidence):
            raise ValidationError("review evidence does not exist", code="evidence_not_found", field_name="evidence_asset_ids")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        # M02 and M14 are read before the transaction, so a slow source never holds the M01 tenant lock.
        ownership = self._merge_ownership(context, merge_case_id) if body["decision"] == "approve" else {}

        def mutate(state: StoreState) -> _Outcome:
            case = self._stored_merge(state, context.tenant_id, merge_case_id)
            self._cas(case.version, expected_version)
            if case.status != "proposed":
                raise ConflictError("merge case is already decided", code="merge_case_already_decided")
            if case.proposer_id == context.actor_id:
                raise ForbiddenError("maker cannot review the same merge case", code="maker_checker_violation")
            if not self.evidence.merge_allowed(context.tenant_id, (case.source_customer_id, case.target_customer_id)):
                raise ConflictError("retention or legal hold policy blocks this merge", code="merge_retention_blocked")
            case.reviewer_id = context.actor_id
            case.reviewer_evidence_asset_ids = reviewer_evidence
            case.decided_at = now
            case.updated_at = now
            case.version += 1
            if body["decision"] == "approve":
                source = self._stored_customer(state, context.tenant_id, case.source_customer_id)
                target = self._stored_customer(state, context.tenant_id, case.target_customer_id)
                if source.status == "merged":
                    raise ConflictError("source customer has already been merged", code="customer_already_merged")
                sides = [state.linked_customers(context.tenant_id, customer.id) for customer in (source, target)]
                # A record linked after the sources were read has not been checked either.
                if any(ownership.get(member) is None for side in sides for member in side):
                    raise DependencyUnavailableError("目前無法確認兩邊的契約與款項，請稍後重試", code="merge_impact_unavailable")
                if all(any(ownership[member] for member in side) for side in sides):
                    raise ConflictError("兩邊都有未了結的契約或款項，請先由契約與財務人員完成歸屬", code="merge_ownership_unresolved")
                source.status = "merged"
                source.merged_into_customer_id = target.id
                source.version += 1
                source.updated_at = now
                state.aliases[(context.tenant_id, source.id)] = target.id
                case.status = "executed"
                case.executed_at = now
            else:
                case.status = "rejected"
                if body["decision"] == "request_changes":
                    case.reason_code = f"{EVIDENCE_REQUESTED}{body['reason_code']}"[:80]
            return self._merge_outcome(case, context, 200)

        return self._run_command(context, "decide_customer_merge", idempotency_key, {"merge_case_id": merge_case_id, **body}, correlation_id, mutate)

    def _merge_ownership(self, context: ActorContext, merge_case_id: str) -> dict[str, bool | None]:
        """Whether each customer behind the case owns an unsettled contract or money. None means unknown."""
        def members(state: StoreState) -> set[str]:
            case = state.merge_cases.get((context.tenant_id, merge_case_id))
            if case is None or case.status != "proposed":
                return set()
            return (state.linked_customers(context.tenant_id, case.source_customer_id)
                    | state.linked_customers(context.tenant_id, case.target_customer_id))

        customers = self.repository.atomic(members, scope=Scope.of(context))
        return {customer: self._owns_unsettled(context.tenant_id, customer) for customer in customers}

    def _owns_unsettled(self, tenant_id: str, customer_id: str) -> bool | None:
        try:
            sources = {item.source: item for item in self.customer_sources.snapshots(tenant_id, customer_id)}
        except DependencyUnavailableError:
            return None
        needed = [sources.get("contracts"), sources.get("finance")]
        if any(item is None or item.status != "available" or item.items is None for item in needed):
            return None
        contracts, finance = (item.items for item in needed)
        records = [("contract", row.get("state")) for row in contracts]
        records += [(row.get("kind"), row.get("state")) for row in finance]
        return any(state not in _SETTLED_STATES.get(kind, set()) for kind, state in records)

    def create_application(
        self,
        context: ActorContext,
        body: dict[str, Any],
        *,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._body(body, {"customer_id", "package_version_id", "service_selections", "acquisition_touch_ref", "intent", "preceding_contract_id"}, {"customer_id", "package_version_id", "service_selections", "intent"})
        customer_id = require_uuid(body["customer_id"], "customer_id")
        self._authorize_customer_resource(context, customer_id, {"cms_operator"})
        package_id = require_uuid(body["package_version_id"], "package_version_id")
        if body["intent"] not in _INTENTS:
            raise ValidationError("intent is not supported", field_name="intent")
        preceding_contract_id = body.get("preceding_contract_id")
        if preceding_contract_id is not None:
            preceding_contract_id = require_uuid(preceding_contract_id, "preceding_contract_id")
        self._validate_service_selections(body["service_selections"])
        touch = body.get("acquisition_touch_ref")
        if touch is not None and (not isinstance(touch, str) or len(touch) > 160):
            raise ValidationError("acquisition_touch_ref exceeds 160 characters", field_name="acquisition_touch_ref")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            customer = self._stored_customer(state, context.tenant_id, customer_id)
            if customer.status == "merged":
                raise ConflictError("applications must use the surviving customer", code="customer_merged")
            if customer.id in state.unresolved_identities(context.tenant_id):
                raise ConflictError("身分待釐清，完成覆核前停止新承接", code="identity_review_pending")
            existing = next(
                (
                    app for (tenant, _), app in state.applications.items()
                    if tenant == context.tenant_id
                    and app.customer_id == customer_id
                    and app.package_version_id == package_id
                    and app.intent == body["intent"]
                    and app.state == "draft"
                ),
                None,
            )
            if existing:
                if touch and touch not in existing.acquisition_touches:
                    existing.acquisition_touches.append(touch)
                if touch and touch not in customer.acquisition_touches:
                    customer.acquisition_touches.append(touch)
                return self._application_outcome(existing, context, 201)
            app = Application(
                id=new_id(),
                tenant_id=context.tenant_id,
                customer_id=customer_id,
                package_version_id=package_id,
                service_selections=body["service_selections"],
                intent=body["intent"],
                preceding_contract_id=preceding_contract_id,
                original_acquisition_touch_ref=touch,
                acquisition_touches=[touch] if touch else [],
                created_at=now,
                updated_at=now,
            )
            state.applications[(context.tenant_id, app.id)] = app
            if customer.status == "prospect":
                customer.status = "applicant"
                customer.version += 1
                customer.updated_at = now
            if touch:
                customer.acquisition_touches.append(touch)
            self._emit(
                state,
                event_type="application.created",
                tenant_id=context.tenant_id,
                aggregate_type="application",
                aggregate_id=app.id,
                aggregate_version=app.version,
                correlation_id=correlation_id,
                idempotency_key=f"{idempotency_key}:application-created",
                payload={
                    "application_id": app.id,
                    "customer_id": app.customer_id,
                    "package_version_id": app.package_version_id,
                    "intent": app.intent,
                },
                now=now,
            )
            return self._application_outcome(app, context, 201)

        return self._run_command(context, "create_application", idempotency_key, body, correlation_id, mutate)

    def withdraw_application(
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
        self._body(body, {"reason_code", "note", "evidence_asset_ids"}, {"reason_code"})
        reason = str(body["reason_code"])
        if not reason or len(reason) > 80:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            app = self._stored_application(state, context.tenant_id, application_id)
            self._authorize_customer_resource(context, app.customer_id, {"cms_operator"})
            self._cas(app.version, expected_version)
            if app.state in {"accepted", "rejected", "withdrawn"}:
                raise ConflictError("application can no longer be withdrawn", code="application_terminal")
            app.state = "withdrawn"
            app.withdrawal_reason_code = reason
            app.withdrawn_at = now
            app.version += 1
            app.updated_at = now
            if app.payment_status in {"pending", "authorized", "paid"}:
                job = Job(
                    id=new_id(),
                    tenant_id=context.tenant_id,
                    kind="withdrawal_finance_review",
                    payload={"application_id": app.id, "payment_status": app.payment_status, "reason_code": reason},
                    created_at=now,
                    updated_at=now,
                )
                state.jobs[(context.tenant_id, job.id)] = job
            return self._application_outcome(app, context, 200)

        return self._run_command(context, "withdraw_application", idempotency_key, {"application_id": application_id, **body}, correlation_id, mutate)

    def record_consent(
        self,
        context: ActorContext,
        customer_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        customer_id = require_uuid(customer_id, "customer_id")
        self._authorize_customer_resource(context, customer_id, {"cms_operator"})
        self._body(body, {"purpose", "document_version", "document_sha256", "granted", "evidence_asset_id"}, {"purpose", "document_version", "document_sha256", "granted", "evidence_asset_id"})
        if body["purpose"] not in _CONSENT_PURPOSES:
            raise ValidationError("consent purpose is not supported", field_name="purpose")
        if not isinstance(body["granted"], bool):
            raise ValidationError("granted must be boolean", field_name="granted")
        if not _SHA_RE.fullmatch(str(body["document_sha256"])):
            raise ValidationError("document_sha256 must be lowercase SHA-256", field_name="document_sha256")
        if not isinstance(body["document_version"], str) or len(body["document_version"]) > 80:
            raise ValidationError("document_version exceeds 80 characters", field_name="document_version")
        evidence_asset_id = require_uuid(body["evidence_asset_id"], "evidence_asset_id")
        if not self.evidence.exists(context.tenant_id, evidence_asset_id):
            raise ValidationError("consent evidence does not exist", code="evidence_not_found", field_name="evidence_asset_id")
        if not self.evidence.customer_authored(context.tenant_id, evidence_asset_id, customer_id):
            self._audit_failure(context, "record_consent", correlation_id, "customer_consent_evidence_required", customer_id)
            raise ForbiddenError("staff-assisted entry cannot impersonate customer consent", code="customer_consent_evidence_required")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            customer = self._stored_customer(state, context.tenant_id, customer_id)
            self._cas(customer.version, expected_version)
            consent = Consent(
                id=new_id(),
                tenant_id=context.tenant_id,
                customer_id=customer_id,
                purpose=body["purpose"],
                document_version=body["document_version"],
                document_sha256=body["document_sha256"],
                granted=body["granted"],
                evidence_asset_id=evidence_asset_id,
                recorded_at=now,
                channel="customer_authenticated" if context.principal_type == "customer" else "verified_assisted",
                created_at=now,
                updated_at=now,
            )
            state.consents[(context.tenant_id, consent.id)] = consent
            customer.version += 1
            customer.updated_at = now
            self._emit(
                state,
                event_type="customer.consent_changed",
                tenant_id=context.tenant_id,
                aggregate_type="customer",
                aggregate_id=customer_id,
                aggregate_version=customer.version,
                correlation_id=correlation_id,
                idempotency_key=f"{idempotency_key}:consent-changed",
                payload={
                    "customer_id": customer_id,
                    "consent_id": consent.id,
                    "purpose": consent.purpose,
                    "granted": consent.granted,
                },
                now=now,
            )
            return _Outcome(consent.to_api(), 201, "customer", customer_id, customer.version)

        return self._run_command(context, "record_consent", idempotency_key, {"customer_id": customer_id, **body}, correlation_id, mutate)

    def receive_legendflow_registration(
        self,
        context: ActorContext,
        body: dict[str, Any],
        *,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Persist a replayable, source-versioned LegendFlow registration event.

        This is an integration ingress, so a verified adapter identity may write
        it.  It intentionally does *not* translate provider metadata into a
        staff approval or alter an earlier answer snapshot.  The four distinct
        non-success conditions remain queryable rather than becoming an empty
        profile: unsubmitted, sync failure, unreadable attachment and content
        inconsistency.
        """
        self._authorize_legendflow_adapter(context)
        self._body(
            body,
            {
                "event_id", "registration_id", "customer_id", "verified_identity_proof_ref", "event_version",
                "submission_state", "occurred_at", "reason_code", "answers_version", "answer_snapshot_asset_id",
                "answer_sha256", "attachments", "consents",
            },
            {"event_id", "registration_id", "verified_identity_proof_ref", "event_version", "submission_state", "occurred_at"},
        )
        event_id = require_uuid(body["event_id"], "event_id")
        registration_id = require_uuid(body["registration_id"], "registration_id")
        declared_customer_id = require_uuid(body["customer_id"], "customer_id") if body.get("customer_id") is not None else None
        proof_ref = require_uuid(body["verified_identity_proof_ref"], "verified_identity_proof_ref")
        identity = self._verify_identity(context, proof_ref, correlation_id)
        if identity.provider != "legendflow":
            raise UnauthorizedError("LegendFlow registration requires a verified LegendFlow identity", code="identity_provider_mismatch")
        if identity.expires_at <= self._clock():
            raise UnauthorizedError("identity proof has expired", code="identity_proof_expired")
        if not isinstance(body["event_version"], int) or body["event_version"] < 1:
            raise ValidationError("event_version must be a positive integer", field_name="event_version")
        if body["submission_state"] not in _REGISTRATION_SUBMISSION_STATES:
            raise ValidationError("submission_state is not supported", field_name="submission_state")
        occurred_at = self._parse_time(body["occurred_at"], "occurred_at")
        reason_code = body.get("reason_code")
        if reason_code is not None and (not isinstance(reason_code, str) or not 1 <= len(reason_code) <= 80):
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")

        answer_values: tuple[str | None, str | None, str | None] = (None, None, None)
        attachments: list[RegistrationAttachment] = []
        consents: list[RegistrationConsentVersion] = []
        inconsistency_codes: list[str] = []
        if body["submission_state"] == "submitted":
            required = {"answers_version", "answer_snapshot_asset_id", "answer_sha256"}
            missing = required - set(body)
            if missing:
                raise ValidationError(f"missing fields: {', '.join(sorted(missing))}", field_name=sorted(missing)[0])
            answers_version = body["answers_version"]
            answer_asset_id = require_uuid(body["answer_snapshot_asset_id"], "answer_snapshot_asset_id")
            answer_sha256 = str(body["answer_sha256"])
            if not isinstance(answers_version, str) or not 1 <= len(answers_version) <= 80:
                raise ValidationError("answers_version must contain 1 to 80 characters", field_name="answers_version")
            if not _SHA_RE.fullmatch(answer_sha256):
                raise ValidationError("answer_sha256 must be lowercase SHA-256", field_name="answer_sha256")
            answer_values = (answers_version, answer_asset_id, answer_sha256)
            if not self.evidence.exists(context.tenant_id, answer_asset_id):
                inconsistency_codes.append("answer_snapshot_unreadable")
            known_answer_sha = self.evidence.content_sha256(context.tenant_id, answer_asset_id)
            if known_answer_sha is not None and known_answer_sha != answer_sha256:
                inconsistency_codes.append("answer_sha256_mismatch")

            raw_attachments = body.get("attachments", [])
            if not isinstance(raw_attachments, list) or len(raw_attachments) > 30:
                raise ValidationError("attachments must be an array up to 30 items", field_name="attachments")
            for index, item in enumerate(raw_attachments):
                self._body(item, {"asset_id", "attachment_version", "sha256", "media_type", "readable"}, {"asset_id", "attachment_version", "sha256", "media_type", "readable"})
                asset_id = require_uuid(item["asset_id"], f"attachments.{index}.asset_id")
                attachment_version = item["attachment_version"]
                if not isinstance(attachment_version, int) or attachment_version < 1:
                    raise ValidationError("attachment_version must be a positive integer", field_name=f"attachments.{index}.attachment_version")
                attachment_sha = str(item["sha256"])
                if not _SHA_RE.fullmatch(attachment_sha):
                    raise ValidationError("attachment sha256 must be lowercase SHA-256", field_name=f"attachments.{index}.sha256")
                if item["media_type"] not in _REGISTRATION_ATTACHMENT_MEDIA_TYPES:
                    raise ValidationError("attachment media_type is not supported", field_name=f"attachments.{index}.media_type")
                if not isinstance(item["readable"], bool):
                    raise ValidationError("attachment readable must be boolean", field_name=f"attachments.{index}.readable")
                readable = item["readable"] and self.evidence.exists(context.tenant_id, asset_id)
                if not readable:
                    inconsistency_codes.append("attachment_unreadable")
                known_attachment_sha = self.evidence.content_sha256(context.tenant_id, asset_id)
                if known_attachment_sha is not None and known_attachment_sha != attachment_sha:
                    inconsistency_codes.append("attachment_sha256_mismatch")
                attachments.append(RegistrationAttachment(asset_id, attachment_version, attachment_sha, item["media_type"], readable))

            raw_consents = body.get("consents", [])
            if not isinstance(raw_consents, list) or len(raw_consents) > 10:
                raise ValidationError("consents must be an array up to 10 items", field_name="consents")
            for index, item in enumerate(raw_consents):
                self._body(item, {"purpose", "document_version", "document_sha256", "granted", "evidence_asset_id"}, {"purpose", "document_version", "document_sha256", "granted", "evidence_asset_id"})
                evidence_asset_id = require_uuid(item["evidence_asset_id"], f"consents.{index}.evidence_asset_id")
                if item["purpose"] not in _REGISTRATION_CONSENT_PURPOSES:
                    raise ValidationError("registration consent purpose is not supported", field_name=f"consents.{index}.purpose")
                if not isinstance(item["document_version"], str) or not 1 <= len(item["document_version"]) <= 80:
                    raise ValidationError("document_version must contain 1 to 80 characters", field_name=f"consents.{index}.document_version")
                if not _SHA_RE.fullmatch(str(item["document_sha256"])):
                    raise ValidationError("document_sha256 must be lowercase SHA-256", field_name=f"consents.{index}.document_sha256")
                if not isinstance(item["granted"], bool):
                    raise ValidationError("granted must be boolean", field_name=f"consents.{index}.granted")
                consents.append(RegistrationConsentVersion(item["purpose"], item["document_version"], item["document_sha256"], item["granted"], evidence_asset_id))

        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        request_hash = canonical_hash(body)
        def mutate(state: StoreState) -> _Outcome:
            event_key = (context.tenant_id, event_id)
            seen = state.registration_events.get(event_key)
            if seen:
                prior_id, prior_hash = seen
                if prior_hash != request_hash:
                    raise ConflictError("registration event_id was replayed with a different payload", code="registration_event_payload_mismatch")
                prior_version = state.registration_latest_versions[(context.tenant_id, prior_id)]
                prior = state.registrations[(context.tenant_id, prior_id, prior_version)]
                return _Outcome(prior.to_api(), 202, "legendflow_registration", prior.id, prior.version)

            customer = self._registration_customer(
                state,
                context=context,
                identity=identity,
                proof_ref=proof_ref,
                declared_customer_id=declared_customer_id,
                now=now,
                correlation_id=correlation_id,
                idempotency_key=idempotency_key,
            )
            customer_id = customer.id
            effective_inconsistency_codes = list(inconsistency_codes)
            for consent in consents:
                if not self.evidence.exists(context.tenant_id, consent.evidence_asset_id) or not self.evidence.customer_authored(
                    context.tenant_id, consent.evidence_asset_id, customer_id,
                ):
                    effective_inconsistency_codes.append("consent_evidence_unverified")
            source_fingerprint = canonical_hash({
                "customer_id": customer_id,
                "event_version": body["event_version"],
                "submission_state": body["submission_state"],
                "reason_code": reason_code,
                "answers_version": answer_values[0],
                "answer_snapshot_asset_id": answer_values[1],
                "answer_sha256": answer_values[2],
                "attachments": [row.to_api() for row in attachments],
                "consents": [row.to_api() for row in consents],
                "inconsistency_codes": sorted(set(effective_inconsistency_codes)),
            })

            latest_key = (context.tenant_id, registration_id)
            latest_version = state.registration_latest_versions.get(latest_key, 0)
            if latest_version and state.registrations[(*latest_key, latest_version)].customer_id != customer_id:
                raise ConflictError("registration belongs to a different customer", code="registration_customer_conflict")
            same_version = state.registrations.get((context.tenant_id, registration_id, body["event_version"]))
            if same_version is not None:
                if self._registration_source_fingerprint(same_version) != source_fingerprint:
                    raise ConflictError("registration version was replayed with different source evidence", code="registration_version_conflict")
                state.registration_events[event_key] = (registration_id, request_hash)
                return _Outcome(same_version.to_api(), 202, "legendflow_registration", same_version.id, same_version.version)
            if body["event_version"] < latest_version:
                state.registration_events[event_key] = (registration_id, request_hash)
                latest = state.registrations[(context.tenant_id, registration_id, latest_version)]
                return _Outcome(latest.to_api(), 202, "legendflow_registration", latest.id, latest.version)
            if latest_version and body["event_version"] > latest_version + 1:
                raise ConflictError("registration source version has a gap", code="registration_version_gap")

            if body["submission_state"] == "unsubmitted":
                status = "unsubmitted"
            elif body["submission_state"] == "sync_failed":
                status = "sync_failed"
            elif "attachment_unreadable" in effective_inconsistency_codes or "answer_snapshot_unreadable" in effective_inconsistency_codes:
                status = "attachment_unreadable"
            elif effective_inconsistency_codes:
                status = "data_inconsistent"
            else:
                status = "validated"
            registration = LegendFlowRegistration(
                id=registration_id,
                tenant_id=context.tenant_id,
                customer_id=customer_id,
                event_id=event_id,
                event_version=body["event_version"],
                submission_state=body["submission_state"],
                status=status,
                occurred_at=occurred_at,
                source_reason_code=reason_code,
                answers_version=answer_values[0],
                answer_snapshot_asset_id=answer_values[1],
                answer_sha256=answer_values[2],
                attachments=attachments,
                consent_versions=consents,
                inconsistency_codes=sorted(set(effective_inconsistency_codes)),
                version=body["event_version"],
                created_at=now,
                updated_at=now,
            )
            state.registrations[(context.tenant_id, registration_id, registration.event_version)] = registration
            state.registration_latest_versions[latest_key] = registration.event_version
            state.registration_events[event_key] = (registration_id, request_hash)
            return _Outcome(registration.to_api(), 202, "legendflow_registration", registration.id, registration.version)

        return self._run_command(context, "receive_legendflow_registration", idempotency_key, body, correlation_id, mutate)

    def list_legendflow_registrations(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        customer_id: str | None = None,
        has_open_correction: bool | None = None,
        cursor: str | None = None,
        limit: int = 50,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """List latest source receipts. No source state implies a human review.

        A continuation must see the same ordered versions and visible correction
        flags as page one. On conflict discard the earlier pages and start over.
        """
        self._authorize_registration_reader(context)
        operator = self._staff(context, {"cms_operator"})
        if has_open_correction is not None and not operator:
            raise ForbiddenError("only registration operators can filter on corrections")
        if has_open_correction is not None and not isinstance(has_open_correction, bool):
            raise ValidationError("expected a boolean", field_name="has_open_correction")
        if state_filter is not None and (not isinstance(state_filter, str) or state_filter not in _REGISTRATION_STATES):
            raise ValidationError("state filter is not supported", field_name="state")
        if customer_id is not None:
            customer_id = require_uuid(customer_id, "customer_id")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        correlation_id = self._correlation(correlation_id)

        scope = (
            context.tenant_id, context.actor_id, context.purpose, operator,
            state_filter, customer_id, has_open_correction, "created_at,id",
        )

        def sign(part: str, value: Any) -> str:
            return self._hmac(f"m01.registration-list.v1:{part}:" + canonical_hash((scope, value)))

        offset = 0
        as_of = None
        expected_snapshot = None
        if cursor is not None:
            if not isinstance(cursor, str) or len(cursor) > 1024 or not cursor.isascii():
                raise ValidationError("invalid registration cursor", field_name="cursor")
            position, _, signature = cursor.rpartition("~")
            if not hmac.compare_digest(signature, sign("cursor", position)):
                raise ValidationError("invalid registration cursor", field_name="cursor")
            as_of, start, expected_snapshot = position.split("~")
            offset = int(start)

        def query(store: StoreState) -> ServiceResponse:
            snapshot_at = as_of or wire_time(self._clock())
            rows: list[tuple[LegendFlowRegistration, bool | None]] = []
            for (tenant, registration_id), version in store.registration_latest_versions.items():
                if tenant != context.tenant_id:
                    continue
                row = store.registrations.get((tenant, registration_id, version))
                if (
                    row is None or row.tenant_id != tenant or row.id != registration_id
                    or row.event_version != version or row.version != version
                ):
                    raise DependencyUnavailableError("latest registration version is unavailable")
                if state_filter is not None and row.status != state_filter:
                    continue
                if customer_id is not None and row.customer_id != customer_id:
                    continue
                pending = bool(store.open_corrections(row)) if operator else None
                if has_open_correction is None or pending == has_open_correction:
                    rows.append((row, pending))

            rows.sort(key=lambda pair: (pair[0].created_at, pair[0].id))
            end = offset + limit
            next_cursor = None
            if expected_snapshot is not None or end < len(rows):
                # Receipts are append-only. An open correction can change the
                # operator's view even when the receipt version hasn't changed.
                versions = [(row.id, row.version, pending) for row, pending in rows]
                snapshot = sign("snapshot", versions)
                if expected_snapshot is not None and not hmac.compare_digest(snapshot, expected_snapshot):
                    raise ConflictError(
                        "registration list changed, restart from the first page", code="registration_list_changed",
                    )
                if end < len(rows):
                    position = f"{snapshot_at}~{end}~{snapshot}"
                    next_cursor = f"{position}~{sign('cursor', position)}"

            items = [self._registration_summary(row, pending) for row, pending in rows[offset:end]]
            self._audit(
                store, context, "list_legendflow_registrations", "legendflow_registration",
                None, None, correlation_id, "succeeded",
            )
            return ServiceResponse({"items": items, "next_cursor": next_cursor, "as_of": snapshot_at})

        return self.repository.atomic(query, scope=Scope.of(context))

    def get_legendflow_registration(
        self, context: ActorContext, registration_id: str, *,
        correlation_id: str | None = None, include_open_corrections: bool = False,
    ) -> ServiceResponse:
        self._authorize_registration_reader(context)
        registration_id = require_uuid(registration_id, "registration_id")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            version = state.registration_latest_versions.get((context.tenant_id, registration_id))
            if version is None:
                raise NotFoundError("LegendFlow registration was not found")
            registration = state.registrations[(context.tenant_id, registration_id, version)]
            operator = self._staff(context, {"cms_operator"})
            requests = state.open_corrections(registration) if operator else []
            data = registration.to_api(
                self._registration_actions(registration, context) if not requests else [],
                self._registration_duplicate_review_case_ids(state, registration, context),
            )
            if operator and include_open_corrections:
                data["open_corrections"] = [
                    {
                        "request": row.to_api(),
                        "original_registration_version": row.original_registration_version,
                        "job_id": state.correction_job_id(row),
                    }
                    for row in requests
                ]
            self._audit(state, context, "get_legendflow_registration", "legendflow_registration", registration.id, registration.version, correlation_id, "succeeded")
            return ServiceResponse(data, etag=self._etag(registration.version))

        return self.repository.atomic(query, scope=Scope.of(context))

    def request_legendflow_correction(
        self,
        context: ActorContext,
        registration_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_staff(context, {"cms_operator"})
        registration_id = require_uuid(registration_id, "registration_id")
        self._body(body, {"requested_fields", "reason_code", "note"}, {"requested_fields", "reason_code"})
        requested_fields = body["requested_fields"]
        if not isinstance(requested_fields, list) or not 1 <= len(requested_fields) <= 20 or any(not isinstance(value, str) or not 1 <= len(value) <= 80 for value in requested_fields):
            raise ValidationError("requested_fields must contain 1 to 20 field codes", field_name="requested_fields")
        if len(set(requested_fields)) != len(requested_fields):
            raise ValidationError("requested_fields cannot contain duplicates", field_name="requested_fields")
        if not isinstance(body["reason_code"], str) or not 1 <= len(body["reason_code"]) <= 80:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            version = state.registration_latest_versions.get((context.tenant_id, registration_id))
            if version is None:
                raise NotFoundError("LegendFlow registration was not found")
            registration = state.registrations[(context.tenant_id, registration_id, version)]
            self._cas(registration.version, expected_version)
            if registration.status == "unsubmitted":
                raise ConflictError("unsubmitted registrations cannot receive a correction request", code="registration_not_submitted")
            # The idempotency lookup has already handled an exact replay.
            # Competing keys and operators must observe this check in the same
            # transaction as the request, job and successful audit.
            if state.open_corrections(registration):
                raise ConflictError("an open correction already exists", code="correction_already_open")
            correction = RegistrationCorrectionRequest(
                id=new_id(), tenant_id=context.tenant_id, registration_id=registration.id, customer_id=registration.customer_id,
                original_registration_version=registration.version,
                original_answers_version=registration.answers_version, requested_fields=sorted(requested_fields),
                reason_code=body["reason_code"], requested_by=context.actor_id, created_at=now, updated_at=now,
            )
            state.correction_requests[(context.tenant_id, correction.id)] = correction
            job = Job(
                id=new_id(), tenant_id=context.tenant_id, kind="legendflow_correction_request",
                payload={"correction_request_id": correction.id, "registration_id": registration.id, "customer_id": registration.customer_id,
                         "original_answers_version": registration.answers_version, "requested_fields": correction.requested_fields,
                         "reason_code": correction.reason_code, "correlation_id": correlation_id},
                created_at=now, updated_at=now,
            )
            state.jobs[(context.tenant_id, job.id)] = job
            return _Outcome(correction.to_api(), 202, "registration_correction_request", correction.id, correction.version)

        return self._run_command(context, "request_legendflow_correction", idempotency_key, {"registration_id": registration_id, **body}, correlation_id, mutate)

    # ---- public queries --------------------------------------------------

    def get_customer(self, context: ActorContext, customer_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        customer_id = require_uuid(customer_id, "customer_id")
        correlation_id = self._correlation(correlation_id)
        try:
            self._authorize_customer_resource(context, customer_id, {"cms_operator", "sales", "service_agent"})
        except DomainError as exc:
            self._audit_failure(context, "get_customer", correlation_id, exc.code, customer_id)
            raise

        def query(state: StoreState) -> ServiceResponse:
            customer = self._stored_customer(state, context.tenant_id, customer_id, resolve_alias=True)
            self._audit(state, context, "get_customer", "customer", customer.id, customer.version, correlation_id, "succeeded")
            waiting = state.unresolved_identities(context.tenant_id)
            return ServiceResponse(customer.to_api(self._customer_actions(customer, context, waiting)), etag=self._etag(customer.version))

        return self.repository.atomic(query, scope=Scope.of(context))

    def list_customers(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_staff(context, {"cms_operator", "sales", "service_agent"})
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        if state_filter == "blocked":
            state_filter = "restricted"
        if state_filter and state_filter not in {"prospect", "applicant", "active", "inactive", "restricted", "merged"}:
            raise ValidationError("state filter is not supported", field_name="state")
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()

        def query(store: StoreState) -> ServiceResponse:
            rows = sorted(
                (
                    item for (tenant, _), item in store.customers.items()
                    if tenant == context.tenant_id
                    and item.created_at <= snapshot_at
                    and (not state_filter or item.status == state_filter)
                    and (not cursor or item.id > cursor)
                ),
                key=lambda item: item.id,
            )
            page = rows[:limit]
            waiting = store.unresolved_identities(context.tenant_id)
            next_cursor = page[-1].id if len(rows) > limit else None
            self._audit(store, context, "list_customers", "customer", None, None, correlation_id, "succeeded")
            return ServiceResponse(
                {
                    "items": [item.to_api(self._customer_actions(item, context, waiting)) for item in page],
                    "next_cursor": next_cursor,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.atomic(query, scope=Scope.of(context))

    def get_application(self, context: ActorContext, application_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        application_id = require_uuid(application_id, "application_id")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            app = self._stored_application(state, context.tenant_id, application_id)
            self._authorize_customer_resource(context, app.customer_id, {"cms_operator"})
            self._audit(state, context, "get_application", "application", app.id, app.version, correlation_id, "succeeded")
            return ServiceResponse(app.to_api(self._application_actions(app, context)), etag=self._etag(app.version))

        try:
            return self.repository.atomic(query, scope=Scope.of(context))
        except DomainError as exc:
            self._audit_failure(context, "get_application", correlation_id, exc.code, application_id)
            if isinstance(exc, ForbiddenError):
                raise NotFoundError("application was not found") from None
            raise

    def list_applications(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        customer_id: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """List the staff application queue without widening M01 read roles."""
        self._authorize_staff(context, {"cms_operator"})
        if state_filter is not None and state_filter not in {
            "draft", "customer_signed", "due_diligence_pending", "review_in_progress",
            "accepted", "rejected", "withdrawn",
        }:
            raise ValidationError("state filter is not supported", field_name="state")
        if customer_id is not None:
            customer_id = require_uuid(customer_id, "customer_id")
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()

        def query(store: StoreState) -> ServiceResponse:
            rows = sorted(
                (
                    item for (tenant, _), item in store.applications.items()
                    if tenant == context.tenant_id
                    and item.created_at <= snapshot_at
                    and (state_filter is None or item.state == state_filter)
                    and (customer_id is None or item.customer_id == customer_id)
                    and (not cursor or item.id > cursor)
                ),
                key=lambda item: item.id,
            )
            page = rows[:limit]
            self._audit(store, context, "list_applications", "application", None, None, correlation_id, "succeeded")
            return ServiceResponse(
                {
                    "items": [item.to_api(self._application_actions(item, context)) for item in page],
                    "next_cursor": page[-1].id if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.atomic(query, scope=Scope.of(context))

    def list_customer_merges(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_staff(context, {"cms_supervisor"})
        if state_filter == "applied":
            state_filter = "executed"
        if state_filter and state_filter not in {"proposed", "approved", "rejected", "executed", "cancelled"}:
            raise ValidationError("state filter is not supported", field_name="state")
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()

        def query(store: StoreState) -> ServiceResponse:
            rows = sorted(
                (
                    item for (tenant, _), item in store.merge_cases.items()
                    if tenant == context.tenant_id
                    and item.created_at <= snapshot_at
                    and (not state_filter or item.status == state_filter)
                    and (not cursor or item.id > cursor)
                ),
                key=lambda item: item.id,
            )
            page = rows[:limit]
            self._audit(store, context, "list_customer_merges", "merge_case", None, None, correlation_id, "succeeded")
            return ServiceResponse(
                {
                    "items": [item.to_api(self._merge_actions(item, context)) for item in page],
                    "next_cursor": page[-1].id if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.atomic(query, scope=Scope.of(context))

    def get_customer_merge(self, context: ActorContext, merge_case_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize_staff(context, {"cms_operator", "cms_supervisor"})
        merge_case_id = require_uuid(merge_case_id, "merge_case_id")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            case = self._stored_merge(state, context.tenant_id, merge_case_id)
            self._audit(state, context, "get_customer_merge", "merge_case", case.id, case.version, correlation_id, "succeeded")
            return ServiceResponse(case.to_api(self._merge_actions(case, context)), etag=self._etag(case.version))

        return self.repository.atomic(query, scope=Scope.of(context))

    def get_customer_360(self, context: ActorContext, customer_id: str, *, correlation_id: str | None = None) -> dict[str, Any]:
        """Internal UI projection preserving degraded-vs-empty source semantics."""
        self._authorize_customer_360(context, customer_id)
        customer_id = require_uuid(customer_id, "customer_id")
        correlation_id = self._correlation(correlation_id)

        # Do not delegate to ``get_customer`` here.  Its deliberately narrower
        # customer-card policy permits only CMS, sales, and service staff,
        # whereas this joined projection has its own published, purpose-bound
        # reader list (for example KYC and finance reviewers).  Reusing the
        # ordinary reader would silently turn every one of those legitimate
        # Customer 360 reads into a 403.
        def customer_projection(state: StoreState) -> dict[str, Any]:
            customer = self._stored_customer(state, context.tenant_id, customer_id, resolve_alias=True)
            self._audit(
                state,
                context,
                "get_customer_360",
                "customer",
                customer.id,
                customer.version,
                correlation_id,
                "succeeded",
            )
            return customer.to_api(self._customer_actions(customer, context, state.unresolved_identities(context.tenant_id)))

        customer = self.repository.atomic(customer_projection, scope=Scope.of(context))
        customer_id = customer["id"]
        allowed_sources = self._customer_360_sources(context)
        snapshots = [
            item for item in self.customer_sources.snapshots(context.tenant_id, customer_id)
            if item.source in allowed_sources
        ]
        return {
            "customer": customer,
            "sources": [
                {
                    "source": item.source,
                    "source_status": item.status,
                    "last_success_at": wire_time(item.last_success_at) if item.last_success_at else None,
                    "items": item.items if item.status == "available" else None,
                    "error_code": item.error_code,
                }
                for item in snapshots
            ],
        }

    # ---- command transaction helpers ------------------------------------

    def _run_command(
        self,
        context: ActorContext,
        operation: str,
        key: str,
        request: dict[str, Any],
        correlation_id: str,
        mutate: Callable[[StoreState], _Outcome],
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
                return _Outcome(
                    receipt.response_value,
                    receipt.response_status,
                    "replay",
                    None,
                    receipt.aggregate_version,
                    receipt.error,
                ), True
            outcome = mutate(state)
            self._audit(
                state,
                context,
                operation,
                outcome.aggregate_type,
                outcome.aggregate_id,
                outcome.aggregate_version,
                correlation_id,
                outcome.error.code if outcome.error else "succeeded",
                outcome.error.code if outcome.error else None,
            )
            state.idempotency[receipt_key] = CommandReceipt(
                aggregate_version=outcome.aggregate_version,
                tenant_id=context.tenant_id,
                actor_id=context.actor_id,
                operation=operation,
                key=key,
                request_sha256=fingerprint,
                response_status=outcome.status,
                response_value=outcome.value,
                error=outcome.error,
                completed_at=self._clock(),
            )
            return outcome, False

        try:
            outcome, replayed = self.repository.atomic(transaction, scope=Scope.of(context))
        except DependencyUnavailableError:
            # A failed persistence transaction must not commit a separate
            # rejection audit (and a second database call may fail as well).
            raise
        except DomainError as exc:
            self._audit_failure(context, operation, correlation_id, exc.code)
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
        sequence = state.next_sequence(tenant_id, aggregate_type, aggregate_id)
        # core.outbox uniqueness is producer-wide. Different actors/operations
        # may legitimately use the same HTTP key on different mutations.
        event_key = canonical_hash((event_type, aggregate_id, aggregate_version, idempotency_key))
        event = OutboxEvent(
            event_id=new_id(),
            event_type=event_type,
            tenant_id=tenant_id,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            aggregate_version=aggregate_version,
            sequence_no=sequence,
            correlation_id=correlation_id,
            causation_id=causation_id,
            idempotency_key=event_key,
            classification="customer_confidential",
            payload=payload,
            occurred_at=now,
            emitted_at=now,
        )
        state.outbox[(tenant_id, event.event_id)] = event

    # ---- authorization, mapping and validation --------------------------

    def _authorize_create_customer(self, context: ActorContext) -> None:
        if context.principal_type == "customer":
            return
        if self._staff(context, {"cms_operator"}):
            return
        if context.principal_type == "service" and "m01:create_customer" in context.scopes:
            return
        raise ForbiddenError("actor cannot create customers")

    @staticmethod
    def _authorize_legendflow_adapter(context: ActorContext) -> None:
        if context.principal_type == "service" and "legendflow_adapter" in context.roles:
            return
        raise ForbiddenError("LegendFlow registration ingress requires the LegendFlow adapter identity")

    def _authorize_registration_reader(self, context: ActorContext) -> None:
        self._authorize_staff(context, {"cms_operator", "cms_supervisor", "kyc_reviewer", "suitability_reviewer", "internal_auditor", "platform_admin"})

    def _authorize_customer_360(self, context: ActorContext, customer_id: str) -> None:
        """Protect the joined sensitive profile from ordinary CRM reads.

        M01's basic customer card can be read by sales/service roles, but the
        joined 360 includes KYC/profile and financial state.  Customer sessions
        are never allowed to select another customer; this admin projection is
        intentionally staff-only.
        """
        require_uuid(customer_id, "customer_id")
        self._authorize_staff(
            context,
            {
                "cms_operator", "cms_supervisor", "kyc_reviewer", "suitability_reviewer", "contract_operator",
                "contract_supervisor", "company_acceptor", "finance_operator", "finance_checker", "internal_auditor", "platform_admin",
            },
        )

    @staticmethod
    def _customer_360_sources(context: ActorContext) -> set[str]:
        """Return only the purpose-scoped sections that this role may receive.

        Authorizing the envelope is not authorization to every joined record.
        The response intentionally omits unapproved sections instead of sending
        redacted-but-identifiable rows, so a direct API request cannot become a
        side channel for KYC, contract, service, or finance details.
        """
        return {
            source for source, roles in _CUSTOMER_360_SOURCE_ROLES.items()
            if context.roles & roles
        }

    @staticmethod
    def _registration_source_fingerprint(registration: LegendFlowRegistration) -> str:
        return canonical_hash({
            "customer_id": registration.customer_id,
            "event_version": registration.event_version,
            "submission_state": registration.submission_state,
            "reason_code": registration.source_reason_code,
            "answers_version": registration.answers_version,
            "answer_snapshot_asset_id": registration.answer_snapshot_asset_id,
            "answer_sha256": registration.answer_sha256,
            "attachments": [row.to_api() for row in registration.attachments],
            "consents": [row.to_api() for row in registration.consent_versions],
            "inconsistency_codes": sorted(registration.inconsistency_codes),
        })

    def _authorize_staff(self, context: ActorContext, roles: set[str]) -> None:
        if self._staff(context, roles):
            return
        raise ForbiddenError("staff role is not allowed for this operation")

    def _authorize_customer_resource(self, context: ActorContext, customer_id: str, staff_roles: set[str]) -> None:
        if context.principal_type == "customer":
            if context.customer_id == customer_id:
                return
            # A not-found shaped response prevents customer record enumeration.
            raise NotFoundError("resource was not found")
        if self._staff(context, staff_roles):
            return
        if context.principal_type == "service" and "m01:*" in context.scopes:
            return
        raise ForbiddenError("actor cannot access this customer")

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

    def _verify_identity(self, context: ActorContext, proof_ref: str, correlation_id: str | None) -> VerifiedIdentity:
        try:
            return self.identity_provider.verify(proof_ref)
        except (UnauthorizedError, DependencyUnavailableError) as exc:
            self._audit_failure(context, "verify_external_identity", correlation_id, exc.code)
            raise

    def _validate_service_selections(self, selections: Any) -> None:
        if not isinstance(selections, list) or not 1 <= len(selections) <= 10:
            raise ValidationError("service_selections must contain 1 to 10 items", field_name="service_selections")
        required = {"service_code", "offer_version", "quantity", "billing_interval", "quoted_price", "tax_mapping_version"}
        for index, item in enumerate(selections):
            self._body(item, required, required)
            if item["billing_interval"] not in {"month", "year", "one_time"}:
                raise ValidationError("billing_interval is not supported", field_name=f"service_selections.{index}.billing_interval")
            if not isinstance(item["quantity"], int) or not 1 <= item["quantity"] <= 100:
                raise ValidationError("quantity must be between 1 and 100", field_name=f"service_selections.{index}.quantity")
            price = item["quoted_price"]
            if not isinstance(price, dict) or set(price) != {"currency", "amount"}:
                raise ValidationError("quoted_price must contain currency and amount", field_name=f"service_selections.{index}.quoted_price")
            if not re.fullmatch(r"[A-Z]{3}", str(price["currency"])) or not re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]{1,6})?", str(price["amount"])):
                raise ValidationError("quoted_price has an invalid currency or decimal amount", field_name=f"service_selections.{index}.quoted_price")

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

    def _hmac(self, value: str) -> str:
        return hmac.new(self._hmac_key, value.strip().casefold().encode("utf-8"), sha256).hexdigest()

    def _contact_hmacs(self, identity: VerifiedIdentity) -> dict[str, str]:
        values: dict[str, str] = {}
        if identity.email:
            values[self._hmac(f"email:{identity.email.strip().casefold()}")] = "email"
        if identity.phone:
            normalized = re.sub(r"[^0-9+]", "", identity.phone)
            values[self._hmac(f"phone:{normalized}")] = "phone"
        return values

    def _find_or_create_customer_from_verified_identity(
        self,
        state: StoreState,
        *,
        context: ActorContext,
        identity: VerifiedIdentity,
        proof_ref: str,
        display_name: str,
        marketing_source_ref: str | None,
        now: datetime,
        correlation_id: str,
        idempotency_key: str,
    ) -> Customer:
        """Use M01's verified-identity creation/deduplication path atomically.

        Both the normal M01 command and the trusted LegendFlow ingress call this
        helper.  A contact match *only* opens a maker/checker merge case; it can
        never silently merge customers or reassign existing histories.
        """
        subject_hmac = self._hmac(f"{identity.provider}:{identity.subject}")
        existing_id = state.identity_index.get((context.tenant_id, identity.provider, subject_hmac))
        if existing_id:
            linked = state.identities[(context.tenant_id, existing_id)]
            if linked.status != "verified":
                raise ConflictError("revoked identity requires an authorized correction review", code="identity_revoked")
            return self._stored_customer(state, context.tenant_id, linked.customer_id)

        contacts = self._contact_hmacs(identity)
        customer_id = new_id()
        attribution_id = self._attribution_id(context.tenant_id, marketing_source_ref) if marketing_source_ref else None
        customer = Customer(
            id=customer_id,
            tenant_id=context.tenant_id,
            version=1,
            created_at=now,
            updated_at=now,
            status="prospect",
            display_name=display_name,
            masked_email=self._mask_email(identity.email),
            masked_phone=self._mask_phone(identity.phone),
            original_marketing_attribution_id=attribution_id,
            original_marketing_source_ref=marketing_source_ref,
            contact_lookup_hmacs=set(contacts),
            acquisition_touches=[marketing_source_ref] if marketing_source_ref else [],
        )
        state.customers[(context.tenant_id, customer_id)] = customer

        external_identity = ExternalIdentity(
            id=new_id(),
            tenant_id=context.tenant_id,
            customer_id=customer_id,
            provider=identity.provider,
            subject_hash=subject_hmac,
            verified_at=identity.verified_at,
            proof_ref=proof_ref,
            created_at=now,
            updated_at=now,
        )
        state.assurance_levels[(context.tenant_id, external_identity.id)] = identity.assurance_level
        state.identities[(context.tenant_id, external_identity.id)] = external_identity
        state.identity_index[(context.tenant_id, identity.provider, subject_hmac)] = external_identity.id

        possible_matches: set[str] = set()
        for contact_hash, kind in contacts.items():
            state.contact_types[(context.tenant_id, contact_hash)] = kind
            possible_matches.update(state.contact_index.get((context.tenant_id, contact_hash), set()))
            state.contact_index.setdefault((context.tenant_id, contact_hash), set()).add(customer_id)
        possible_matches.discard(customer_id)
        for possible_customer_id in sorted(possible_matches):
            if not self._open_merge_exists(state, context.tenant_id, customer_id, possible_customer_id):
                merge_case = MergeCase(
                    id=new_id(),
                    tenant_id=context.tenant_id,
                    source_customer_id=customer_id,
                    target_customer_id=possible_customer_id,
                    proposer_id=context.actor_id,
                    evidence_asset_ids=[proof_ref],
                    reason_code="verified_contact_match_requires_review",
                    created_at=now,
                    updated_at=now,
                )
                state.merge_cases[(context.tenant_id, merge_case.id)] = merge_case

        self._emit(
            state,
            event_type="customer.created",
            tenant_id=context.tenant_id,
            aggregate_type="customer",
            aggregate_id=customer_id,
            aggregate_version=1,
            correlation_id=correlation_id,
            idempotency_key=f"{idempotency_key}:customer-created",
            payload={"customer_id": customer_id, "marketing_attribution_id": attribution_id},
            now=now,
        )
        self._emit(
            state,
            event_type="customer.identity_linked",
            tenant_id=context.tenant_id,
            aggregate_type="customer",
            aggregate_id=customer_id,
            aggregate_version=1,
            correlation_id=correlation_id,
            idempotency_key=f"{idempotency_key}:identity-linked",
            payload={"customer_id": customer_id, "identity_id": external_identity.id, "provider": identity.provider},
            now=now,
        )
        return customer

    def _registration_customer(
        self,
        state: StoreState,
        *,
        context: ActorContext,
        identity: VerifiedIdentity,
        proof_ref: str,
        declared_customer_id: str | None,
        now: datetime,
        correlation_id: str,
        idempotency_key: str,
    ) -> Customer:
        """Resolve the authoritative customer from a verified LegendFlow proof.

        An adapter must not use a submitted ``customer_id`` to attach an unknown
        external subject to an arbitrary existing customer.  It either resolves
        the subject's established M01 link, or creates a new master and raises a
        human review case for possible duplicate contact data.
        """
        subject_hmac = self._hmac(f"{identity.provider}:{identity.subject}")
        existing_id = state.identity_index.get((context.tenant_id, identity.provider, subject_hmac))
        if existing_id:
            linked = state.identities[(context.tenant_id, existing_id)]
            if linked.status != "verified":
                raise ConflictError("revoked identity requires an authorized correction review", code="identity_revoked")
            customer = self._stored_customer(state, context.tenant_id, linked.customer_id)
            if declared_customer_id is not None and declared_customer_id != customer.id:
                raise ConflictError(
                    "registration customer_id does not match the verified external identity",
                    code="registration_identity_customer_mismatch",
                )
            return customer
        if declared_customer_id is not None:
            raise ConflictError(
                "an unknown verified external identity cannot be attached to a declared customer",
                code="registration_identity_not_linked",
            )
        return self._find_or_create_customer_from_verified_identity(
            state,
            context=context,
            identity=identity,
            proof_ref=proof_ref,
            display_name=identity.display_name or "未命名客戶",
            marketing_source_ref=None,
            now=now,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
        )

    @staticmethod
    def _mask_email(value: str | None) -> str | None:
        if not value or "@" not in value:
            return None
        local, domain = value.split("@", 1)
        return f"{local[:1]}***@{domain}"

    @staticmethod
    def _mask_phone(value: str | None) -> str | None:
        if not value:
            return None
        digits = re.sub(r"\D", "", value)
        return f"***{digits[-4:]}" if digits else None

    @staticmethod
    def _attribution_id(tenant_id: str, reference: str) -> str:
        return str(uuid5(NAMESPACE_URL, f"longhao:{tenant_id}:attribution:{reference}"))

    @staticmethod
    def _correlation(value: str | None) -> str:
        return require_uuid(value, "X-Correlation-Id") if value else new_id()

    @staticmethod
    def _etag(version: int) -> str:
        return f'"{version}"'

    @staticmethod
    def _stored_customer(state: StoreState, tenant_id: str, customer_id: str, resolve_alias: bool = False) -> Customer:
        lookup_id = state.aliases.get((tenant_id, customer_id), customer_id) if resolve_alias else customer_id
        customer = state.customers.get((tenant_id, lookup_id))
        if not customer:
            raise NotFoundError("customer was not found")
        return customer

    @staticmethod
    def _stored_application(state: StoreState, tenant_id: str, application_id: str) -> Application:
        app = state.applications.get((tenant_id, application_id))
        if not app:
            raise NotFoundError("application was not found")
        return app

    @staticmethod
    def _stored_merge(state: StoreState, tenant_id: str, case_id: str) -> MergeCase:
        case = state.merge_cases.get((tenant_id, case_id))
        if not case:
            raise NotFoundError("merge case was not found")
        return case

    @staticmethod
    def _open_merge_exists(state: StoreState, tenant_id: str, first: str, second: str) -> bool:
        return any(
            tenant == tenant_id and case.status == "proposed" and {case.source_customer_id, case.target_customer_id} == {first, second}
            for (tenant, _), case in state.merge_cases.items()
        )

    def _customer_actions(self, customer: Customer, context: ActorContext, waiting: set[str]) -> list[str]:
        if customer.status == "merged":
            return []
        actions: list[str] = []
        if context.principal_type == "customer" and context.customer_id == customer.id:
            actions.extend(["update_customer", "link_external_identity", "create_application", "record_consent"])
        if self._staff(context, {"cms_operator"}):
            actions.extend(["update_customer", "link_external_identity", "create_application", "propose_customer_merge"])
        if self._staff(context, {"service_agent"}):
            actions.append("update_customer")
        if customer.id in waiting:
            actions = [action for action in actions if action != "create_application"]
        return sorted(set(actions))

    def _application_actions(self, app: Application, context: ActorContext) -> list[str]:
        return ["withdraw_application"] if app.state not in {"accepted", "rejected", "withdrawn"} else []

    def _merge_actions(self, case: MergeCase, context: ActorContext) -> list[str]:
        if case.status == "proposed" and self._staff(context, {"cms_supervisor"}) and case.proposer_id != context.actor_id:
            return ["decide_customer_merge"]
        return []

    @staticmethod
    def _registration_summary(row: LegendFlowRegistration, has_open_correction: bool | None) -> dict[str, Any]:
        item = {
            "id": row.id, "customer_id": row.customer_id, "version": row.version,
            "event_id": row.event_id, "event_version": row.event_version, "answers_version": row.answers_version,
            "submission_state": row.submission_state, "state": row.status,
            "occurred_at": wire_time(row.occurred_at), "created_at": wire_time(row.created_at),
        }
        if has_open_correction is not None:
            item["has_open_correction"] = has_open_correction
        return item

    def _registration_actions(self, registration: LegendFlowRegistration, context: ActorContext) -> list[str]:
        if registration.status != "unsubmitted" and self._staff(context, {"cms_operator"}):
            return ["request_legendflow_correction"]
        return []

    @staticmethod
    def _registration_duplicate_review_case_ids(
        state: StoreState,
        registration: LegendFlowRegistration,
        context: ActorContext,
    ) -> list[str]:
        if not (context.principal_type == "staff" and context.roles & {"cms_operator", "cms_supervisor"}):
            return []
        return sorted(
            case.id
            for (tenant_id, _), case in state.merge_cases.items()
            if tenant_id == context.tenant_id
            and case.status == "proposed"
            and registration.customer_id in {case.source_customer_id, case.target_customer_id}
        )

    def _customer_outcome(self, state: StoreState, customer: Customer, context: ActorContext, status: int) -> _Outcome:
        waiting = state.unresolved_identities(context.tenant_id)
        return _Outcome(customer.to_api(self._customer_actions(customer, context, waiting)), status, "customer", customer.id, customer.version)

    def _application_outcome(self, app: Application, context: ActorContext, status: int) -> _Outcome:
        return _Outcome(app.to_api(self._application_actions(app, context)), status, "application", app.id, app.version)

    def _merge_outcome(self, case: MergeCase, context: ActorContext, status: int) -> _Outcome:
        return _Outcome(case.to_api(self._merge_actions(case, context)), status, "merge_case", case.id, case.version)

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
                id=new_id(),
                tenant_id=context.tenant_id,
                actor_id=context.actor_id,
                purpose=context.purpose,
                action=f"m01.{action}",
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                aggregate_version=aggregate_version,
                correlation_id=correlation_id,
                result=result,
                reason_code=reason_code,
                recorded_at=self._clock(),
            )
        )

    def _audit_failure(
        self,
        context: ActorContext,
        action: str,
        correlation_id: str | None,
        reason_code: str,
        aggregate_id: str | None = None,
    ) -> None:
        correlation = self._correlation(correlation_id)

        def record(state: StoreState) -> None:
            self._audit(state, context, action, "security" if aggregate_id is None else "customer", aggregate_id, None, correlation, "rejected", reason_code)

        self.repository.atomic(record, scope=Scope.of(context))
