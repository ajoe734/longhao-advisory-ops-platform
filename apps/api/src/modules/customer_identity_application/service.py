from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hmac
import re
from hashlib import sha256
from typing import Any, Callable
from uuid import NAMESPACE_URL, UUID, uuid5

from .domain import (
    CLOSED_APPLICATIONS,
    CONTACT_MATCH,
    EVIDENCE_REQUESTED,
    ActorContext,
    Application,
    AuditEvent,
    CompanyReturn,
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
    MergeStatement,
    NotFoundError,
    OutboxEvent,
    PreconditionRequiredError,
    StaleVersionError,
    RegistrationAttachment,
    RegistrationCheck,
    RegistrationConflict,
    RegistrationConsentVersion,
    RegistrationCorrectionRequest,
    RegistrationReview,
    SyncInvestigation,
    UnauthorizedError,
    ValidationError,
    canonical_hash,
    new_id,
    require_uuid,
    utc_now,
    wire_time,
)
from .ports import CustomerSourcePort, EvidencePort, IdentityProviderPort, SourceSnapshot, VerifiedIdentity
from .repository import CommandReceipt, Repository, Scope, StoreState


_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_SHA_RE = re.compile(r"^[a-f0-9]{64}$")
_PROVIDERS = {"legendflow", "line", "email", "phone"}
_INTENTS = {"new", "renewal", "upgrade", "reactivation"}
_REGISTRATION_SUBMISSION_STATES = {"unsubmitted", "submitted", "sync_failed"}
_REGISTRATION_STATES = {"unsubmitted", "sync_failed", "attachment_unreadable", "data_inconsistent", "validated"}
_REGISTRATION_ATTACHMENT_MEDIA_TYPES = {"application/pdf", "application/json", "text/plain", "image/jpeg", "image/png"}
_REGISTRATION_CONSENT_PURPOSES = {"privacy", "electronic_signing", "suitability_declaration"}
_REVIEW_STATES = {"awaiting_review", "recheck_required", "awaiting_correction", "doubt_unresolved", "not_accepted", "checked"}
# The automatic checks a reviewer relied on. Change it together with ``_verify``.
_RULESET = "m01-registration-checks-v1"
# The local copy is missing.
_MISSING_COPY = {"attachment_unreadable", "answer_snapshot_unreadable"}
_SOURCE_CODES = _MISSING_COPY | {"answer_sha256_mismatch", "attachment_sha256_mismatch", "attachment_size_mismatch"}
_CONFLICTS = {"registration_event_payload_mismatch", "registration_version_conflict"}
_REVIEWERS = {"cms_operator", "kyc_reviewer"}
# The only M02 correction item that concerns the website data, and the only reason the customer is given for it.
_CUSTOMER_DATA = "customer_data"
_COMPANY_RETURN = "company_return_customer_data"
# platform_admin repairs the transfer from technical metadata and never needs the answers.
_ANSWER_READERS = {"cms_operator", "cms_supervisor", "kyc_reviewer", "suitability_reviewer", "internal_auditor"}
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
                        # A conflicting link proof (sign-up or re-verification) does not prove
                        # two accounts belong to one person; leave statements empty so
                        # identity_evidence_required stays true until submitted via propose_customer_merge.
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
        statement = MergeStatement("proposal", context.actor_id, reason, None, evidence_ids, now)

        def mutate(state: StoreState) -> _Outcome:
            self._stored_customer(state, context.tenant_id, source_id)
            self._stored_customer(state, context.tenant_id, target_id)
            if state.sign_up_proofs(context.tenant_id, {source_id, target_id}).intersection(evidence_ids):
                raise ValidationError(
                    "帳號註冊時的驗證紀錄只能說明該帳號，不能作為本人驗證依據", code="sign_up_proof_not_evidence",
                    field_name="evidence_asset_ids",
                )
            if self._open_merge_exists(state, context.tenant_id, source_id, target_id):
                existing = next(
                    case for (tenant, _), case in state.merge_cases.items()
                    if tenant == context.tenant_id
                    and case.status == "proposed"
                    and {case.source_customer_id, case.target_customer_id} == {source_id, target_id}
                )
                fresh = [value for value in evidence_ids if value not in existing.evidence_asset_ids]
                if not fresh:
                    if any(replace(row, created_at=now) == statement for row in existing.statements):
                        return self._merge_outcome(existing, context, 201)
                    raise ConflictError("this evidence is already on the open case", code="evidence_already_recorded")
                if len(existing.evidence_asset_ids) + len(fresh) > 20:
                    raise ValidationError("a merge case holds up to 20 evidence items", field_name="evidence_asset_ids")
                existing.evidence_asset_ids = [*existing.evidence_asset_ids, *fresh]
                existing.statements = [*existing.statements, statement]
                existing.version += 1
                existing.updated_at = now
                return self._merge_outcome(existing, context, 201)
            case = MergeCase(
                id=new_id(),
                tenant_id=context.tenant_id,
                source_customer_id=source_id,
                target_customer_id=target_id,
                proposer_id=context.actor_id,
                evidence_asset_ids=evidence_ids,
                reason_code=reason,
                statements=[statement],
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
        reason, note = self._reason(body), self._note(body)
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        # M02 and M14 are read before the transaction, so a slow source never holds the M01 tenant lock.
        ownership = self._merge_ownership(context, merge_case_id) if body["decision"] == "approve" else {}

        def mutate(state: StoreState) -> _Outcome:
            case = self._stored_merge(state, context.tenant_id, merge_case_id)
            self._cas(case.version, expected_version)
            if case.status != "proposed":
                raise ConflictError("merge case is already decided", code="merge_case_already_decided")
            if context.actor_id in case.makers:
                raise ForbiddenError("maker cannot review the same merge case", code="maker_checker_violation")
            if body["decision"] == "approve" and case.identity_evidence_required:
                # The reviewer's own attachment does not count, or one person would decide alone.
                raise ValidationError(
                    "聯絡資料相同不足以認定本人，須先由另一位人員補入本人驗證依據", code="identity_evidence_required",
                )
            if not self.evidence.merge_allowed(context.tenant_id, (case.source_customer_id, case.target_customer_id)):
                raise ConflictError("retention or legal hold policy blocks this merge", code="merge_retention_blocked")
            case.reviewer_id = context.actor_id
            case.reviewer_evidence_asset_ids = reviewer_evidence
            case.statements = [*case.statements, MergeStatement("review", context.actor_id, reason, note, reviewer_evidence, now)]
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
                if target.status == "merged":
                    raise ConflictError("the surviving customer has already been merged", code="customer_already_merged")
                source.status = "merged"
                source.merged_into_customer_id = target.id
                source.version += 1
                source.updated_at = now
                with self._following_check(state, context.tenant_id, sides[0] | sides[1],
                                           case.id, now, correlation_id, idempotency_key):
                    state.aliases[(context.tenant_id, source.id)] = target.id
                case.status = "executed"
                case.executed_at = now
            else:
                case.status = "rejected"
                if body["decision"] == "request_changes":
                    case.reason_code = f"{EVIDENCE_REQUESTED}{reason}"[:80]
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
        return any(self._unsettled(kind, state) for kind, state in records)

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
                return self._application_outcome(state, existing, context, 201)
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
            return self._application_outcome(state, app, context, 201)

        return self._run_command(context, "create_application", idempotency_key, body, correlation_id, mutate)

    def revise_application(
        self,
        context: ActorContext,
        application_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Internal entry for M02: the customer chose new terms after the company returned the signed ones.

        The case, its customer, intent and preceding contract stay. The signature and the suitability
        assessment belonged to the old terms and end here. KYC and AML are about the person, so they
        stay. M02 checks first that the company asked for a new signature.
        """
        application_id = require_uuid(application_id, "application_id")
        self._body(body, {"package_version_id", "service_selections"}, {"package_version_id", "service_selections"})
        package_id = require_uuid(body["package_version_id"], "package_version_id")
        self._validate_service_selections(body["service_selections"])
        if context.principal_type != "customer":
            raise ForbiddenError("only the customer can change what they apply for")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            app = self._stored_application(state, context.tenant_id, application_id)
            self._authorize_customer_resource(context, app.customer_id, set())
            self._cas(app.version, expected_version)
            if app.state != "review_in_progress":
                raise ConflictError("the application was not returned to the customer", code="application_not_revisable")
            if app.customer_id in state.unresolved_identities(context.tenant_id):
                raise ConflictError("身分待釐清，完成覆核前停止新承接", code="identity_review_pending")
            if any(row.state == "draft" and row.customer_id == app.customer_id and row.package_version_id == package_id
                   and row.intent == app.intent for (tenant, _), row in state.applications.items() if tenant == context.tenant_id):
                raise ConflictError("another draft for this package is still open", code="application_draft_in_progress")
            app.package_version_id = package_id
            app.service_selections = body["service_selections"]
            app.state = "draft"
            app.customer_signature_id = app.customer_signed_at = None
            app.suitability_assessment_id, app.suitability_status = None, "pending"
            app.version += 1
            app.updated_at = now
            self._emit(
                state, event_type="application.revised", tenant_id=context.tenant_id, aggregate_type="application",
                aggregate_id=app.id, aggregate_version=app.version, correlation_id=correlation_id,
                idempotency_key=f"{idempotency_key}:application-revised",
                payload={"application_id": app.id, "customer_id": app.customer_id, "package_version_id": app.package_version_id},
                now=now,
            )
            return self._application_outcome(state, app, context, 200)

        return self._run_command(context, "revise_application", idempotency_key, {"application_id": application_id, **body}, correlation_id, mutate)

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
        note = self._note(body)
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
            app.withdrawal_note = note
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
            # A correction only serves the applications in progress. Another one still needs the answers.
            # Closing it stops the follow-up, not the question: see ``StoreState.open_doubts``.
            owners = state.linked_customers(context.tenant_id, app.customer_id)
            if not self._in_progress(state, context.tenant_id, owners):
                self._resolve_corrections(state, [
                    row for (tenant, _), row in state.correction_requests.items()
                    if tenant == context.tenant_id and row.customer_id in owners and row.resolution is None
                ], "application_withdrawn", app.id, context, now)
            return self._application_outcome(state, app, context, 200)

        return self._run_command(context, "withdraw_application", idempotency_key, {"application_id": application_id, **body}, correlation_id, mutate)

    @staticmethod
    def _in_progress(state: StoreState, tenant_id: str, customers: set[str]) -> bool:
        return any(row.state not in CLOSED_APPLICATIONS for (tenant, _), row in state.applications.items()
                   if tenant == tenant_id and row.customer_id in customers)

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

            raw_attachments = body.get("attachments", [])
            if not isinstance(raw_attachments, list) or len(raw_attachments) > 30:
                raise ValidationError("attachments must be an array up to 30 items", field_name="attachments")
            for index, item in enumerate(raw_attachments):
                self._body(item, {"asset_id", "attachment_version", "sha256", "media_type", "readable", "size_bytes"}, {"asset_id", "attachment_version", "sha256", "media_type", "readable"})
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
                size = item.get("size_bytes")
                if size is not None and (type(size) is not int or size < 1):
                    raise ValidationError("size_bytes must be a positive integer", field_name=f"attachments.{index}.size_bytes")
                attachments.append(RegistrationAttachment(
                    asset_id, attachment_version, attachment_sha, item["media_type"], item["readable"], item["readable"], size,
                ))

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
        received = LegendFlowRegistration(
            id=registration_id,
            tenant_id=context.tenant_id,
            customer_id="",  # Known once the verified identity is resolved.
            event_id=event_id,
            event_version=body["event_version"],
            submission_state=body["submission_state"],
            status=body["submission_state"],
            occurred_at=occurred_at,
            source_reason_code=reason_code,
            answers_version=answer_values[0],
            answer_snapshot_asset_id=answer_values[1],
            answer_sha256=answer_values[2],
            attachments=attachments,
            consent_versions=consents,
            version=body["event_version"],
            created_at=now,
            updated_at=now,
        )

        def mutate(state: StoreState) -> _Outcome:
            event_key = (context.tenant_id, event_id)
            seen = state.registration_events.get(event_key)
            if seen:
                prior_id, prior_hash, _ = seen
                if prior_hash != request_hash:
                    raise ConflictError("registration event_id was replayed with a different payload", code="registration_event_payload_mismatch")
                return self._receipt_again(state, context, prior_id, now)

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
            latest_key = (context.tenant_id, registration_id)
            latest_version = state.registration_latest_versions.get(latest_key, 0)
            owner_id = customer.id
            if latest_version:
                # The person may have been merged since. The receipt keeps the customer it arrived for.
                owner_id = state.registrations[(*latest_key, latest_version)].customer_id
                if state.survivor(context.tenant_id, owner_id) != customer.id:
                    raise ConflictError("registration belongs to a different customer", code="registration_customer_conflict")
            registration = replace(received, customer_id=owner_id)
            event_record = (registration_id, request_hash, received.version)
            same_version = state.registrations.get((context.tenant_id, registration_id, body["event_version"]))
            if same_version is not None:
                if self._registration_source_fingerprint(same_version) != self._registration_source_fingerprint(registration):
                    raise ConflictError("registration version was replayed with different source evidence", code="registration_version_conflict")
                state.registration_events[event_key] = event_record
                if same_version.version < latest_version:
                    return _Outcome(self._as_checked(state, same_version).to_api(), 202, "legendflow_registration", same_version.id, same_version.version)
                return self._receipt_again(state, context, registration_id, now)
            if body["event_version"] < latest_version:
                state.registration_events[event_key] = event_record
                return self._receipt_again(state, context, registration_id, now)
            if latest_version and body["event_version"] > latest_version + 1:
                raise ConflictError("registration source version has a gap", code="registration_version_gap")

            registration.status, registration.inconsistency_codes, unreadable = self._verify(state, registration)
            registration.attachments = [replace(row, readable=row.asset_id not in unreadable) for row in attachments]
            earlier = self._previous_submission(state, registration)
            owners = state.linked_customers(context.tenant_id, customer.id)
            replaced = bool(earlier and registration.submission_state == "submitted" and self._content(earlier) != self._content(registration)
                            and self._relied_on(state, registration, owners))
            with self._following_check(state, context.tenant_id, owners, self._evidence_ref(state, registration), now,
                                       correlation_id, idempotency_key, replaced=replaced):
                state.registrations[(context.tenant_id, registration_id, registration.event_version)] = registration
                state.registration_latest_versions[latest_key] = registration.event_version
            state.registration_events[event_key] = event_record
            self._close_if_verified(state, registration, registration, context, now)
            self._hand_over_investigation(state, registration, context, now)
            return _Outcome(self._as_checked(state, registration).to_api(), 202, "legendflow_registration", registration.id, registration.version)

        try:
            return self._run_command(context, "receive_legendflow_registration", idempotency_key, body, correlation_id, mutate)
        except ConflictError as exc:
            # A sender that reuses the key with the event is stopped earlier, for the same reason.
            if exc.code in _CONFLICTS | {"idempotency_conflict"}:
                self._keep_conflict(context, exc.code, received, request_hash)
            raise

    # ---- registration checks and conclusions ------------------------------

    def _verify(self, state: StoreState, registration: LegendFlowRegistration) -> tuple[str, list[str], set[str]]:
        """Check a received version against the evidence held now: state, codes and unreadable files."""
        if registration.submission_state != "submitted":
            return registration.submission_state, [], set()
        tenant, codes, unreadable = registration.tenant_id, set(), set()
        answers = str(registration.answer_snapshot_asset_id)
        if not self.evidence.exists(tenant, answers):
            codes.add("answer_snapshot_unreadable")
        if self.evidence.content_sha256(tenant, answers) not in {None, registration.answer_sha256}:
            codes.add("answer_sha256_mismatch")
        for row in registration.attachments:
            if not row.source_readable:
                codes.add("attachment_source_damaged")
                unreadable.add(row.asset_id)
            elif not self.evidence.exists(tenant, row.asset_id):
                codes.add("attachment_unreadable")
                unreadable.add(row.asset_id)
            if self.evidence.content_sha256(tenant, row.asset_id) not in {None, row.sha256}:
                codes.add("attachment_sha256_mismatch")
            if row.size_bytes is not None and self.evidence.content_size(tenant, row.asset_id) not in {None, row.size_bytes}:
                codes.add("attachment_size_mismatch")
        owners = {registration.customer_id, state.survivor(tenant, registration.customer_id)}
        for consent in registration.consent_versions:
            if not self.evidence.exists(tenant, consent.evidence_asset_id) or not any(
                self.evidence.customer_authored(tenant, consent.evidence_asset_id, owner) for owner in owners
            ):
                codes.add("consent_evidence_unverified")
        if codes & (_MISSING_COPY | {"attachment_source_damaged"}):
            return "attachment_unreadable", sorted(codes), unreadable
        return "data_inconsistent" if codes else "validated", sorted(codes), unreadable

    @staticmethod
    def _as_checked(state: StoreState, registration: LegendFlowRegistration) -> LegendFlowRegistration:
        """The received version with its latest check and the current record of its customer."""
        checks = [row for row in state.of_registration(state.registration_checks, registration)
                  if row.registration_version == registration.version]
        view = replace(registration, customer_id=state.survivor(registration.tenant_id, registration.customer_id))
        if not checks:
            return view
        return replace(view, status=checks[-1].status, inconsistency_codes=list(checks[-1].inconsistency_codes), attachments=[
            replace(row, readable=row.asset_id not in checks[-1].unreadable_asset_ids) for row in registration.attachments
        ])

    def _check_again(self, state: StoreState, context: ActorContext, registration: LegendFlowRegistration, now: datetime) -> LegendFlowRegistration:
        """Repeat the checks of a version that failed them. Only a different result is recorded."""
        before = self._as_checked(state, registration)
        if not before.inconsistency_codes:
            return before
        status, codes, unreadable = self._verify(state, registration)
        if (status, codes) == (before.status, before.inconsistency_codes):
            return before
        check = RegistrationCheck(
            id=new_id(), tenant_id=registration.tenant_id, registration_id=registration.id,
            registration_version=registration.version, status=status, inconsistency_codes=codes,
            unreadable_asset_ids=sorted(unreadable), requested_by=context.actor_id, created_at=now,
        )
        state.registration_checks[(registration.tenant_id, check.id)] = check
        return self._as_checked(state, registration)

    def _receipt_again(self, state: StoreState, context: ActorContext, registration_id: str, now: datetime) -> _Outcome:
        """A repeated delivery keeps one receipt. It also shows that a repaired original has arrived."""
        registration = self._latest_registration(state, context.tenant_id, registration_id)
        view = self._check_again(state, context, registration, now)
        self._close_if_verified(state, registration, view, context, now)
        return _Outcome(view.to_api(), 202, "legendflow_registration", view.id, view.version)

    def _close_if_verified(
        self, state: StoreState, registration: LegendFlowRegistration, view: LegendFlowRegistration, context: ActorContext, now: datetime,
    ) -> None:
        """Technical work ends once the website's own file is known, readable or not."""
        codes = set(view.inconsistency_codes)
        if view.submission_state == "submitted" and not _SOURCE_CODES & codes:
            outcome = "source_damaged" if "attachment_source_damaged" in codes else "repaired"
            self._close_investigations(state, registration, outcome, "source_version_verified", context, now)

    def _hand_over_investigation(
        self, state: StoreState, registration: LegendFlowRegistration, context: ActorContext, now: datetime,
    ) -> None:
        """Open work on an earlier version ends without a finding, and a remaining problem gets its own.

        A finding only counts for the version whose files were examined.
        """
        waiting = [row for row in state.of_registration(state.sync_investigations, registration) if row.status == "open"]
        self._close_investigations(state, registration, "superseded", "new_version_received", context, now)
        if waiting and self._in_question(state, registration):
            self._open_investigation(state, registration, waiting[-1].reason_code, waiting[-1].requested_by, now)

    @staticmethod
    def _latest_registration(state: StoreState, tenant_id: str, registration_id: str) -> LegendFlowRegistration:
        version = state.registration_latest_versions.get((tenant_id, registration_id))
        if version is None:
            raise NotFoundError("LegendFlow registration was not found")
        registration = state.registrations.get((tenant_id, registration_id, version))
        if registration is None or registration.version != version:
            raise DependencyUnavailableError("latest registration version is unavailable")
        return registration

    @staticmethod
    def _previous_submission(state: StoreState, registration: LegendFlowRegistration) -> LegendFlowRegistration | None:
        for version in range(registration.version - 1, 0, -1):
            row = state.registrations.get((registration.tenant_id, registration.id, version))
            if row is not None and row.submission_state == "submitted":
                return row
        return None

    @staticmethod
    def _content(registration: LegendFlowRegistration) -> tuple[Any, ...] | None:
        """What a conclusion depends on. A version without a submission changes nothing yet."""
        if registration.submission_state != "submitted":
            return None
        return (registration.answer_sha256, [(row.asset_id, row.sha256) for row in registration.attachments],
                [row.to_api() for row in registration.consent_versions])

    @contextmanager
    def _following_check(
        self, state: StoreState, tenant_id: str, customers: set[str], evidence_ref: str, now: datetime,
        correlation_id: str, idempotency_key: str, *, replaced: bool = False,
    ) -> Iterator[None]:
        """Applications in progress follow the check of the website data that the block may change.

        M01 never writes the M03 decision. Consumers re-read the condition after
        the event. ``replaced`` answers are also reported when only a conclusion
        or a signed contract relied on the old ones.
        """
        def followers() -> dict[str, str]:
            return {app.id: state.kyc_status(app) for (tenant, _), app in state.applications.items()
                    if tenant == tenant_id and app.customer_id in customers}

        before = followers()
        yield
        after = followers()
        for app_id in sorted(after):
            if after[app_id] != before[app_id]:
                app = state.applications[(tenant_id, app_id)]
                app.version += 1
                app.updated_at = now
        if after == before and not replaced:
            return
        customer = self._stored_customer(state, tenant_id, min(customers), resolve_alias=True)
        customer.version += 1
        customer.updated_at = now
        self._emit(
            state, event_type="customer.profile_updated", tenant_id=tenant_id, aggregate_type="customer",
            aggregate_id=customer.id, aggregate_version=customer.version, correlation_id=correlation_id,
            idempotency_key=f"{idempotency_key}:website-registration-updated",
            payload={"customer_id": customer.id, "changed_field_codes": ["website_registration"],
                     "profile_evidence_ref": evidence_ref},
            now=now,
        )

    @staticmethod
    def _relied_on(state: StoreState, registration: LegendFlowRegistration, customers: set[str]) -> bool:
        """Whether a conclusion or a KYC approval used the answers this submission replaces."""
        return any(row.conclusion == "accepted" for row in state.of_registration(state.registration_reviews, registration)) or any(
            tenant == registration.tenant_id and app.customer_id in customers and app.kyc_status == "approved"
            for (tenant, _), app in state.applications.items()
        )

    @staticmethod
    def _evidence_ref(state: StoreState, registration: LegendFlowRegistration) -> str:
        """The latest answers received here, or the receipt itself when none ever arrived."""
        earlier = CustomerIdentityApplicationService._previous_submission(state, registration)
        return registration.answer_snapshot_asset_id or (earlier and earlier.answer_snapshot_asset_id) or registration.id

    def _keep_conflict(
        self, context: ActorContext, code: str, received: LegendFlowRegistration, request_hash: str,
    ) -> None:
        """Keep what was refused, once, so the source can say which content is right."""
        def keep(state: StoreState) -> None:
            known = state.registration_events.get((context.tenant_id, received.event_id))
            if code not in _CONFLICTS and (known is None or known[1] == request_hash):
                return  # The key was reused for something else. This event itself has no conflict.
            registration = self._latest_registration(state, context.tenant_id, known[0] if known else received.id)
            rows = state.of_registration(state.registration_conflicts, registration)
            if any((row.event_id, row.request_sha256) == (received.event_id, request_hash) for row in rows):
                return
            # It contradicts the version its event was first sent for, and the one it now claims to be.
            contradicted = {known[2]} if known else set()
            claimed = state.registrations.get((context.tenant_id, registration.id, received.version))
            if claimed and received.id == registration.id and self._registration_source_fingerprint(claimed) != (
                self._registration_source_fingerprint(replace(received, customer_id=claimed.customer_id))
            ):
                contradicted.add(claimed.version)
            conflict = RegistrationConflict(
                id=new_id(), tenant_id=context.tenant_id, registration_id=registration.id,
                kept_version=max((version for version in contradicted
                                  if (context.tenant_id, registration.id, version) in state.registrations), default=None),
                event_id=received.event_id, event_version=received.version,
                code=code if code in _CONFLICTS else "registration_event_payload_mismatch", request_sha256=request_hash,
                answers_version=received.answers_version, answer_snapshot_asset_id=received.answer_snapshot_asset_id,
                answer_sha256=received.answer_sha256, created_at=received.created_at,
            )
            state.registration_conflicts[(context.tenant_id, conflict.id)] = conflict

        self.repository.atomic(keep, scope=Scope.of(context))

    @staticmethod
    def _open_conflict(state: StoreState, registration: LegendFlowRegistration) -> bool:
        """Only a contradiction of the latest version holds it. A later version settles which content
        is right, even when the refused one arrives after it. Everything refused stays on record."""
        return any(row.kept_version == registration.version
                   for row in state.of_registration(state.registration_conflicts, registration))

    @staticmethod
    def _source_damage_confirmed(state: StoreState, view: LegendFlowRegistration) -> bool:
        """The finding counts while the files still fail. The website's own original, arriving later
        and passing every check, answers it without asking the customer again."""
        return bool(_SOURCE_CODES & set(view.inconsistency_codes)) and any(
            row.status == "source_damaged" and row.registration_version == view.version
            for row in state.of_registration(state.sync_investigations, view)
        )

    def _in_question(self, state: StoreState, view: LegendFlowRegistration) -> bool:
        """The website may still hold a good original, so the customer must not be asked for it.

        Missing, different and truncated copies are all transfer problems until an
        investigation confirms that the original itself is damaged.
        """
        differs = view.status == "sync_failed" or bool(_SOURCE_CODES & set(view.inconsistency_codes))
        return differs and not self._source_damage_confirmed(state, view)

    def _with_findings(self, state: StoreState, view: LegendFlowRegistration) -> LegendFlowRegistration:
        """Readers must see a finished investigation, or they would start another one."""
        if not self._source_damage_confirmed(state, view):
            return view
        return replace(view, inconsistency_codes=[*view.inconsistency_codes, "source_damage_confirmed"])

    def _review_blockers(self, state: StoreState, registration: LegendFlowRegistration, view: LegendFlowRegistration) -> list[str]:
        """Why this version cannot be accepted. The reviewer sees the same list the command enforces."""
        found = [
            ("registration_not_submitted", view.submission_state == "unsubmitted"),
            ("source_check_required", self._in_question(state, view)),
            ("content_unresolved", bool(set(view.inconsistency_codes) - _SOURCE_CODES) or self._source_damage_confirmed(state, view)),
            ("source_conflict_open", self._open_conflict(state, registration)),
            ("correction_awaiting_new_version", state.review_state(registration) in {"awaiting_correction", "doubt_unresolved"}),
            ("identity_review_pending", view.customer_id in state.unresolved_identities(view.tenant_id)),
            ("review_already_recorded", state.version_accepted(registration)),
        ]
        return [code for code, blocked in found if blocked]

    def _item_names(self, registration: LegendFlowRegistration) -> tuple[dict[str, str], bool]:
        """What the original contains, by code and never with an answer, and whether its questions are published."""
        answers = self.evidence.answers(registration.tenant_id, str(registration.answer_snapshot_asset_id))
        names = {"answers_version": "問卷版本", **{row["question_id"]: f"題目 {row['question_id']}" for row in answers or []}}
        if registration.attachments:
            names["attachments"] = "全部附件"
        names.update({row.asset_id: f"附件 {number}（{row.media_type}）" for number, row in enumerate(registration.attachments, 1)})
        if registration.consent_versions:
            names["consents"] = "授權紀錄"
        return names, answers is not None

    def _check_items(self, registration: LegendFlowRegistration, codes: list[str], field_name: str, *, strict: bool = False) -> None:
        """Only items of the original can be questioned. An original without published structure cannot be checked.

        ``strict`` then allows only its files and sections, for a sender whose codes no operator reads first.
        """
        names, structured = self._item_names(registration)
        if not structured and not strict:
            return
        unknown = sorted(set(codes) - names.keys())
        if unknown:
            raise ValidationError(f"not in the original answers: {', '.join(unknown)}", code="item_not_in_original", field_name=field_name)

    @staticmethod
    def _codes(value: Any, field_name: str, minimum: int) -> list[str]:
        if not isinstance(value, list) or not minimum <= len(value) <= 20 or any(
            not isinstance(item, str) or not 1 <= len(item) <= 80 for item in value
        ):
            raise ValidationError(f"{field_name} must contain {minimum} to 20 field codes", field_name=field_name)
        if len(set(value)) != len(value):
            raise ValidationError(f"{field_name} cannot contain duplicates", field_name=field_name)
        return sorted(value)

    @staticmethod
    def _reason(body: dict[str, Any]) -> str:
        reason = body.get("reason_code")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 80:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        return reason

    @staticmethod
    def _note(body: dict[str, Any]) -> str | None:
        note = body.get("note")
        if note is not None and (not isinstance(note, str) or not 1 <= len(note) <= 4000):
            raise ValidationError("note must contain 1 to 4000 characters", field_name="note")
        return note

    @staticmethod
    def _resolve_corrections(
        state: StoreState, rows: list[RegistrationCorrectionRequest], resolution: str, ref: str, context: ActorContext, now: datetime,
    ) -> None:
        for row in rows:
            row.resolution, row.resolution_ref = resolution, ref
            row.resolved_by, row.resolved_at = context.actor_id, now
            row.version += 1
            row.updated_at = now
            job = state.jobs.get((row.tenant_id, state.correction_job_id(row) or ""))
            if job is not None and job.status == "pending":
                # Nothing was sent yet, and the customer no longer needs to be asked.
                job.status, job.last_error_code, job.updated_at = "completed", "correction_closed", now

    @staticmethod
    def _close_investigations(
        state: StoreState, registration: LegendFlowRegistration, status: str, reason: str, context: ActorContext, now: datetime,
    ) -> None:
        for row in state.of_registration(state.sync_investigations, registration):
            if row.status == "open":
                row.status, row.resolution_reason = status, reason
                row.resolved_by, row.resolved_at = context.actor_id, now
                row.version += 1
                row.updated_at = now

    def complete_registration_review(
        self, context: ActorContext, registration_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Record a person's conclusion on the exact version they read.

        It does not sign, collect or activate anything, and it does not replace
        the M03 decision. Whether a second reviewer is needed is not decided yet.
        """
        self._authorize_staff(context, _REVIEWERS)
        registration_id = require_uuid(registration_id, "registration_id")
        self._body(body, {"conclusion", "item_codes", "reason_code"}, {"conclusion"})
        accepted = body["conclusion"] == "accepted"
        if body["conclusion"] not in {"accepted", "not_accepted"}:
            raise ValidationError("conclusion is not supported", field_name="conclusion")
        items = self._codes(body.get("item_codes", []), "item_codes", 0 if accepted else 1)
        reason = self._reason(body) if not accepted or body.get("reason_code") is not None else None
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            registration = self._latest_registration(state, context.tenant_id, registration_id)
            self._cas(registration.version, expected_version)
            view = self._as_checked(state, registration)
            blockers = self._review_blockers(state, registration, view)
            if not accepted:
                # Doubt can be recorded before a version is accepted, but not about a file that is not the website's own.
                # A checked version is not taken back. A later doubt becomes a correction request.
                blockers = [code for code in blockers if code in {"registration_not_submitted", "review_already_recorded"}]
                blockers += ["source_check_required"] if self._in_question(state, view) else []
                self._check_items(registration, items, "item_codes")
            if blockers:
                raise ConflictError("this version cannot be concluded yet", code=blockers[0])
            review = RegistrationReview(
                id=new_id(), tenant_id=context.tenant_id, registration_id=registration.id,
                registration_version=registration.version, reviewer_id=context.actor_id, conclusion=body["conclusion"],
                item_codes=items, reason_code=reason, ruleset_version=_RULESET, created_at=now,
            )
            with self._following_check(state, context.tenant_id, state.linked_customers(context.tenant_id, view.customer_id),
                                       self._evidence_ref(state, registration), now, correlation_id, idempotency_key):
                state.registration_reviews[(context.tenant_id, review.id)] = review
                if accepted:
                    self._resolve_corrections(state, state.open_corrections(registration), "resolved", review.id, context, now)
            return _Outcome(review.to_api(), 201, "registration_review", review.id, registration.version)

        return self._run_command(context, "complete_registration_review", idempotency_key, {"registration_id": registration_id, **body}, correlation_id, mutate)

    def request_registration_sync_investigation(
        self, context: ActorContext, registration_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Hand a transfer problem to the technical owner with the source event and file identities."""
        self._authorize_staff(context, {"cms_operator"})
        registration_id = require_uuid(registration_id, "registration_id")
        self._body(body, {"reason_code"}, {"reason_code"})
        reason = self._reason(body)
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            registration = self._latest_registration(state, context.tenant_id, registration_id)
            self._cas(registration.version, expected_version)
            view = self._as_checked(state, registration)
            if view.status != "sync_failed" and not _SOURCE_CODES & set(view.inconsistency_codes):
                raise ConflictError("the received version has no transfer problem", code="source_verified")
            if self._source_damage_confirmed(state, view):
                raise ConflictError("the source file is confirmed damaged", code="source_damage_confirmed")
            if any(row.status == "open" for row in state.of_registration(state.sync_investigations, registration)):
                raise ConflictError("a sync investigation is already open", code="investigation_already_open")
            return self._investigation_outcome(self._open_investigation(state, view, reason, context.actor_id, now), context, 201)

        return self._run_command(context, "request_registration_sync_investigation", idempotency_key, {"registration_id": registration_id, **body}, correlation_id, mutate)

    def _open_investigation(
        self, state: StoreState, view: LegendFlowRegistration, reason: str, requested_by: str, now: datetime,
    ) -> SyncInvestigation:
        investigation = SyncInvestigation(
            id=new_id(), tenant_id=view.tenant_id, registration_id=view.id, registration_version=view.version,
            source_event_id=view.event_id, asset_ids=self._assets_in_question(view), reason_code=reason,
            requested_by=requested_by, created_at=now, updated_at=now,
        )
        state.sync_investigations[(view.tenant_id, investigation.id)] = investigation
        return investigation

    def _assets_in_question(self, view: LegendFlowRegistration) -> list[str]:
        def differs(asset_id: str, digest: str | None, size: int | None = None) -> bool:
            return (not self.evidence.exists(view.tenant_id, asset_id)
                    or self.evidence.content_sha256(view.tenant_id, asset_id) not in {None, digest}
                    or (size is not None and self.evidence.content_size(view.tenant_id, asset_id) not in {None, size}))

        found = [row.asset_id for row in view.attachments if differs(row.asset_id, row.sha256, row.size_bytes)]
        if view.answer_snapshot_asset_id and differs(view.answer_snapshot_asset_id, view.answer_sha256):
            found.append(view.answer_snapshot_asset_id)
        return sorted(set(found))

    def resolve_registration_sync_investigation(
        self, context: ActorContext, investigation_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Close technical work. A repair only counts when the original passes the same checks again."""
        self._authorize_staff(context, {"platform_admin"})
        investigation_id = require_uuid(investigation_id, "investigation_id")
        self._body(body, {"outcome", "reason_code"}, {"outcome", "reason_code"})
        if body["outcome"] not in {"repaired", "source_damaged"}:
            raise ValidationError("outcome is not supported", field_name="outcome")
        reason = self._reason(body)
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            investigation = state.sync_investigations.get((context.tenant_id, investigation_id))
            if investigation is None:
                raise NotFoundError("sync investigation was not found")
            self._cas(investigation.version, expected_version)
            if investigation.status != "open":
                raise ConflictError("the sync investigation is already closed", code="investigation_closed")
            registration = self._latest_registration(state, context.tenant_id, investigation.registration_id)
            view = self._check_again(state, context, registration, now)
            unverified = _SOURCE_CODES & set(view.inconsistency_codes)
            if body["outcome"] == "repaired" and (view.status == "sync_failed" or unverified):
                raise ConflictError("原件仍無法核對版本、雜湊或大小，不能解除", code="source_still_unverified")
            if body["outcome"] == "source_damaged" and (registration.version != investigation.registration_version or not unverified):
                raise ConflictError("this version has no file that can be reported as damaged", code="source_damage_not_applicable")
            self._close_investigations(state, registration, body["outcome"], reason, context, now)
            return self._investigation_outcome(investigation, context, 200)

        return self._run_command(context, "resolve_registration_sync_investigation", idempotency_key, {"investigation_id": investigation_id, **body}, correlation_id, mutate)

    def _investigation_outcome(self, row: SyncInvestigation, context: ActorContext, status: int) -> _Outcome:
        return _Outcome(row.to_api(self._investigation_actions(row, context)), status, "sync_investigation", row.id, row.version)

    def _investigation_actions(self, row: SyncInvestigation, context: ActorContext) -> list[str]:
        if row.status == "open" and self._staff(context, {"platform_admin"}):
            return ["resolve_registration_sync_investigation"]
        return []

    def get_registration_review(self, context: ActorContext, registration_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        """Everything needed to conclude on one received version, read on purpose and audited on its own."""
        self._authorize_registration_reader(context)
        registration_id = require_uuid(registration_id, "registration_id")
        correlation_id = self._correlation(correlation_id)
        reads_answers = self._staff(context, _ANSWER_READERS)
        operator = self._staff(context, {"cms_operator"})

        def query(state: StoreState) -> tuple[dict[str, Any], list[LegendFlowRegistration], set[str], datetime | None]:
            registration = self._latest_registration(state, context.tenant_id, registration_id)
            view = self._as_checked(state, registration)
            versions = [state.registrations[(context.tenant_id, registration_id, number)] for number in range(1, registration.version + 1)
                        if (context.tenant_id, registration_id, number) in state.registrations]
            blockers = self._review_blockers(state, registration, view)
            # A reviewer must know why the version cannot be accepted. Other readers do not decide it.
            decides = self._staff(context, _REVIEWERS)
            if not decides:
                blockers = [code for code in blockers if code != "correction_awaiting_new_version"]
            corrections = state.corrections(registration) if operator else []
            waiting = [row for row in corrections if row.resolution is None]
            data = {
                "registration_id": registration.id,
                "tenant_id": context.tenant_id,
                "customer_id": view.customer_id,
                "version": registration.version,
                "state": view.status,
                "inconsistency_codes": list(self._with_findings(state, view).inconsistency_codes),
                "review_state": state.review_state(registration, corrections=decides),
                "blockers": blockers,
                "allowed_actions": self._review_actions(state, registration, view, blockers, context),
                # They stop the acceptance, so every reviewer sees them.
                "doubts": [self._doubt(row) for row in state.open_doubts(registration)] if decides else [],
                "company_returns": [row.to_api() for row in state.of_registration(state.company_returns, registration)] if decides else [],
                "versions": [self._as_checked(state, row).to_api() for row in versions],
                # A conclusion quotes the answers, so it follows the same access.
                "reviews": [row.to_api() for row in state.of_registration(state.registration_reviews, registration)] if reads_answers else [],
                "checks": [row.to_api() for row in state.of_registration(state.registration_checks, registration)],
                "conflicts": [row.to_api() for row in state.of_registration(state.registration_conflicts, registration)],
                "investigations": [row.to_api(self._investigation_actions(row, context))
                                   for row in state.of_registration(state.sync_investigations, registration)],
                "corrections": [{**row.to_api(), "original_registration_version": row.original_registration_version,
                                 "note": row.internal_note} for row in corrections],
            }
            self._audit(state, context, "get_registration_review", "legendflow_registration", registration.id, registration.version, correlation_id, "succeeded")
            shown = [row for row in (registration, self._previous_submission(state, registration)) if row and row.submission_state == "submitted"]
            return data, shown, state.linked_customers(context.tenant_id, view.customer_id), waiting[0].created_at if waiting else None

        data, shown, owners, asked_at = self.repository.atomic(query, scope=Scope.of(context))
        data["answers"] = [self._answer_sheet(row, reads_answers) for row in shown]
        data["customer_messages"] = self._messages_since(context.tenant_id, owners, asked_at) if asked_at else None
        return ServiceResponse(data, etag=self._etag(data["version"]))

    @staticmethod
    def _doubt(row: RegistrationCorrectionRequest | CompanyReturn) -> dict[str, Any]:
        if isinstance(row, CompanyReturn):
            return {"correction_request_id": None, "decision_id": row.decision_id, "item_codes": list(row.item_codes),
                    "reason_code": _COMPANY_RETURN, "raised_at": wire_time(row.decided_at)}
        return {"correction_request_id": row.id, "decision_id": None, "item_codes": list(row.requested_fields),
                "reason_code": row.reason_code, "raised_at": wire_time(row.created_at)}

    def _answer_sheet(self, registration: LegendFlowRegistration, permitted: bool) -> dict[str, Any]:
        sheet = {"registration_version": registration.version, "answers_version": registration.answers_version, "items": []}
        if not permitted:
            return {**sheet, "status": "restricted"}
        asset_id = str(registration.answer_snapshot_asset_id)
        if not self.evidence.exists(registration.tenant_id, asset_id) or self.evidence.content_sha256(
            registration.tenant_id, asset_id,
        ) not in {None, registration.answer_sha256}:
            # Content that does not match the declared hash must not be read as the customer's answers.
            return {**sheet, "status": "unverified"}
        answers = self.evidence.answers(registration.tenant_id, asset_id)
        return {**sheet, "status": "unstructured"} if answers is None else {**sheet, "status": "available", "items": answers}

    def _messages_since(self, tenant_id: str, customers: set[str], since: datetime) -> dict[str, Any]:
        """Service cases opened after the request. M13 does not say which request a message answers."""
        source = self._customer_sources(tenant_id, customers, {"services"}).get("services")
        if source is None or source.status != "available" or source.items is None:
            return {"status": "unavailable", "items": []}
        return {"status": "available", "items": [
            {"case_id": row["case_id"], "state": row["state"], "category": row["category"], "opened_at": row["opened_at"]}
            for row in source.items if row.get("opened_at") and row["opened_at"] >= wire_time(since)
        ]}

    def _review_actions(
        self, state: StoreState, registration: LegendFlowRegistration, view: LegendFlowRegistration, blockers: list[str], context: ActorContext,
    ) -> list[str]:
        actions = []
        # Accepting also needs an empty blocker list. Returning the version only needs its files.
        if self._staff(context, _REVIEWERS) and view.submission_state == "submitted" and not self._in_question(state, view):
            if "review_already_recorded" not in blockers:
                actions.append("complete_registration_review")
        if self._staff(context, {"cms_operator"}):
            # With an open request this adds to it, once every earlier notification is confirmed.
            if view.status != "unsubmitted" and not self._in_question(state, view) and all(
                row.status == "sent" for row in state.open_corrections(registration)
            ):
                actions.append("request_legendflow_correction")
            if self._in_question(state, view) and not any(
                row.status == "open" for row in state.of_registration(state.sync_investigations, registration)
            ):
                actions.append("request_registration_sync_investigation")
        return sorted(actions)

    def list_legendflow_registrations(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        customer_id: str | None = None,
        has_open_correction: bool | None = None,
        review_state: str | None = None,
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
        if review_state is not None and (not isinstance(review_state, str) or review_state not in _REVIEW_STATES):
            raise ValidationError("review state filter is not supported", field_name="review_state")
        if customer_id is not None:
            customer_id = require_uuid(customer_id, "customer_id")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        correlation_id = self._correlation(correlation_id)

        scope = (
            context.tenant_id, context.actor_id, context.purpose, operator,
            state_filter, customer_id, has_open_correction, review_state, "created_at,id",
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
            rows: list[tuple[LegendFlowRegistration, bool | None, dict[str, Any]]] = []
            waiting = store.unresolved_identities(context.tenant_id)
            for (tenant, registration_id), version in store.registration_latest_versions.items():
                if tenant != context.tenant_id:
                    continue
                row = store.registrations.get((tenant, registration_id, version))
                if (
                    row is None or row.tenant_id != tenant or row.id != registration_id
                    or row.event_version != version or row.version != version
                ):
                    raise DependencyUnavailableError("latest registration version is unavailable")
                view = self._as_checked(store, row)
                if state_filter is not None and view.status != state_filter:
                    continue
                if customer_id is not None and view.customer_id != customer_id:
                    continue
                pending = bool(store.open_corrections(row)) if operator else None
                review = {
                    "review_state": store.review_state(row, corrections=operator),
                    "has_source_conflict": self._open_conflict(store, row),
                    "has_open_investigation": any(
                        item.status == "open" for item in store.of_registration(store.sync_investigations, row)
                    ),
                    "identity_review_pending": view.customer_id in waiting,
                }
                if review_state is not None and review["review_state"] != review_state:
                    continue
                if has_open_correction is None or pending == has_open_correction:
                    rows.append((view, pending, review))

            rows.sort(key=lambda item: (item[0].created_at, item[0].id))
            end = offset + limit
            next_cursor = None
            if expected_snapshot is not None or end < len(rows):
                # Receipts are append-only. An open correction can change the
                # operator's view even when the receipt version hasn't changed.
                versions = [(row.id, row.version, row.status, pending, review) for row, pending, review in rows]
                snapshot = sign("snapshot", versions)
                if expected_snapshot is not None and not hmac.compare_digest(snapshot, expected_snapshot):
                    raise ConflictError(
                        "registration list changed, restart from the first page", code="registration_list_changed",
                    )
                if end < len(rows):
                    position = f"{snapshot_at}~{end}~{snapshot}"
                    next_cursor = f"{position}~{sign('cursor', position)}"

            items = [self._registration_summary(row, pending, review) for row, pending, review in rows[offset:end]]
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
            view = self._as_checked(state, registration)
            data = self._with_findings(state, view).to_api(
                self._registration_actions(state, view, context) if not requests else [],
                self._duplicate_review_case_ids(state, view.customer_id, context),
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
        self._body(body, {"requested_fields", "reason_code", "note", "supplements_request_id"}, {"requested_fields", "reason_code"})
        requested_fields = self._codes(body["requested_fields"], "requested_fields", 1)
        reason, note = self._reason(body), self._note(body)
        supplements = body.get("supplements_request_id")
        if supplements is not None:
            supplements = require_uuid(supplements, "supplements_request_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            registration = self._latest_registration(state, context.tenant_id, registration_id)
            self._cas(registration.version, expected_version)
            view = self._as_checked(state, registration)
            if view.status == "unsubmitted":
                raise ConflictError("unsubmitted registrations cannot receive a correction request", code="registration_not_submitted")
            if self._in_question(state, view):
                raise ConflictError("來源原件尚未查明，請先轉同步調查，勿向客戶索取", code="source_check_required")
            self._check_items(registration, requested_fields, "requested_fields")
            # The idempotency lookup has already handled an exact replay.
            # Competing keys and operators must observe this check in the same
            # transaction as the request, job and successful audit.
            waiting = state.open_corrections(registration)
            if supplements is None and waiting:
                raise ConflictError("an open correction already exists", code="correction_already_open")
            if supplements is not None:
                if not any(row.id == supplements and row.supplements_request_id is None for row in waiting):
                    raise ConflictError("the original correction request is not open", code="correction_not_open")
                if any(row.status != "sent" for row in waiting):
                    raise ConflictError("the earlier notification is not confirmed yet", code="correction_notice_unconfirmed")
            correction = RegistrationCorrectionRequest(
                id=new_id(), tenant_id=context.tenant_id, registration_id=registration.id, customer_id=registration.customer_id,
                original_registration_version=registration.version,
                original_answers_version=registration.answers_version, requested_fields=requested_fields,
                reason_code=reason, requested_by=context.actor_id, created_at=now, updated_at=now,
                supplements_request_id=supplements, internal_note=note,
            )
            with self._following_check(state, context.tenant_id, state.linked_customers(context.tenant_id, view.customer_id),
                                       self._evidence_ref(state, registration), now, correlation_id, idempotency_key):
                state.correction_requests[(context.tenant_id, correction.id)] = correction
            self._notify_correction(state, correction, correlation_id, now)
            return _Outcome(correction.to_api(), 202, "registration_correction_request", correction.id, correction.version)

        return self._run_command(context, "request_legendflow_correction", idempotency_key, {"registration_id": registration_id, **body}, correlation_id, mutate)

    @staticmethod
    def _notify_correction(state: StoreState, correction: RegistrationCorrectionRequest, correlation_id: str, now: datetime) -> None:
        supplements = correction.supplements_request_id
        job = Job(
            id=new_id(), tenant_id=correction.tenant_id, kind="legendflow_correction_request",
            payload={"correction_request_id": correction.id, "registration_id": correction.registration_id, "customer_id": correction.customer_id,
                     "original_answers_version": correction.original_answers_version, "requested_fields": correction.requested_fields,
                     "reason_code": correction.reason_code, "correlation_id": correlation_id,
                     **({"supplements_request_id": supplements} if supplements else {})},
            created_at=now, updated_at=now,
        )
        state.jobs[(correction.tenant_id, job.id)] = job

    def request_correction_for_company_return(
        self, context: ActorContext, application_id: str, body: dict[str, Any], *, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Internal entry for M02: a company decision sent an application back to be corrected.

        Only the ``customer_data`` item concerns M01. Any other return changes nothing here. The
        decision identifies the command, so sending it again never asks the customer twice. The
        question stays until a new version is accepted, even when the application is cancelled.
        """
        self._authorize_company_returns(context)
        application_id = require_uuid(application_id, "application_id")
        # Free text is refused: what the customer reads must not repeat why the company decided.
        self._body(body, {"decision_id", "decided_at", "correction_items", "requested_fields"},
                   {"decision_id", "decided_at", "correction_items"})
        decision_id = require_uuid(body["decision_id"], "decision_id")
        if _CUSTOMER_DATA not in self._codes(body["correction_items"], "correction_items", 1):
            if body.get("requested_fields"):
                raise ValidationError("requested_fields only apply to customer_data", field_name="requested_fields")
            return ServiceResponse({"state": "not_applicable", "decision_id": decision_id, "application_id": application_id})
        items = self._codes(body.get("requested_fields") or [], "requested_fields", 0)
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        decided_at = min(self._parse_time(body["decided_at"], "decided_at"), now)
        if not items and self.repository.atomic(
            lambda state: self._received_before(state, context.tenant_id, application_id, decided_at), scope=Scope.of(context),
        ):
            # Only a person whose website had sent nothing by then has no item that could be named.
            raise ValidationError("name the items the customer has to correct", field_name="requested_fields")
        key = f"company-return:{decision_id}"

        def outcome(row: CompanyReturn) -> _Outcome:
            return _Outcome(self._return_view(row), 202 if row.correction_request_id is not None else 200,
                            "company_return", decision_id, None)

        def mutate(state: StoreState) -> _Outcome:
            app = self._stored_application(state, context.tenant_id, application_id)
            known = state.company_returns.get((context.tenant_id, decision_id))
            if known is not None:  # The command receipt expires. The decision does not.
                if (known.application_id, known.item_codes) != (application_id, items):
                    raise ConflictError("the decision was already recorded with other content", code="idempotency_conflict")
                return outcome(known)
            owners = state.linked_customers(context.tenant_id, app.customer_id)
            seen, held = self._returned_version(state, context.tenant_id, owners, items, decided_at)
            if held is None and not self._in_progress(state, context.tenant_id, owners):
                held = "application_closed"
            asked: RegistrationCorrectionRequest | None = None
            evidence = self._evidence_ref(state, seen) if seen else decision_id
            with self._following_check(state, context.tenant_id, owners, evidence, now, correlation_id, key):
                if seen is not None and held is None:
                    asked = self._ask_for_return(state, context, seen, items, correlation_id, now)
                row = CompanyReturn(
                    decision_id=decision_id, tenant_id=context.tenant_id, application_id=app.id, customer_id=app.customer_id,
                    item_codes=items, decided_at=decided_at, registration_id=seen and seen.id,
                    registration_version=seen and seen.version, correction_request_id=asked and asked.id,
                    held_reason=held, recorded_by=context.actor_id, created_at=now,
                )
                state.company_returns[(context.tenant_id, decision_id)] = row
            return outcome(row)

        return self._run_command(context, "request_correction_for_company_return", key,
                                 {"application_id": application_id, "decision_id": decision_id, "requested_fields": items}, correlation_id, mutate)

    @staticmethod
    def _authorize_company_returns(context: ActorContext) -> None:
        if context.principal_type != "service" or "m01:company_return" not in context.scopes:
            raise ForbiddenError("company returns are recorded by the contract service")

    @staticmethod
    def _return_view(row: CompanyReturn) -> dict[str, Any]:
        return {"state": "held" if row.correction_request_id is None else "correction_requested", **row.to_api()}

    def get_company_return(self, context: ActorContext, decision_id: str) -> ServiceResponse:
        """What M01 kept for one decision, for M02 to ask when it does not know whether its command arrived.

        It repeats the answer to that command and nothing about the customer, so only the command is audited.
        """
        self._authorize_company_returns(context)
        decision_id = require_uuid(decision_id, "decision_id")
        row = self.repository.atomic(lambda state: state.company_returns.get((context.tenant_id, decision_id)), scope=Scope.of(context))
        if row is None:
            raise NotFoundError("the company return was not recorded")
        return ServiceResponse(self._return_view(row))

    def get_company_return_items(
        self, context: ActorContext, application_id: str, *, as_of: datetime, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """The items a ``customer_data`` return decided at ``as_of`` can name. Codes and names only, never an answer.

        ``no_registration`` says the website had sent nothing, which is not the same as an unreadable list.
        """
        self._authorize_company_returns(context)
        application_id = require_uuid(application_id, "application_id")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> tuple[LegendFlowRegistration | None, set[str]]:
            app = self._stored_application(state, context.tenant_id, application_id)
            owners = state.linked_customers(context.tenant_id, app.customer_id)
            found = self._versions_at(state, context.tenant_id, owners, as_of)
            self._audit(state, context, "get_company_return_items", "application", app.id, app.version, correlation_id, "succeeded")
            return (found[0][0] if found else None), owners

        registration, owners = self.repository.atomic(query, scope=Scope.of(context))
        names = self._item_names(registration)[0] if registration else {}
        return ServiceResponse({
            "state": "available" if registration else "no_registration",
            "items": [{"code": code, "name": name} for code, name in names.items()],
            "customer_ids": sorted(owners),
        })

    def _received_before(self, state: StoreState, tenant_id: str, application_id: str, at: datetime) -> bool:
        app = self._stored_application(state, tenant_id, application_id)
        return bool(self._versions_at(state, tenant_id, state.linked_customers(tenant_id, app.customer_id), at))

    @staticmethod
    def _versions_at(
        state: StoreState, tenant_id: str, customers: set[str], at: datetime,
    ) -> list[tuple[LegendFlowRegistration, LegendFlowRegistration]]:
        """Each website account that had submitted something by ``at``: its version then and now, newest first."""
        found: list[tuple[LegendFlowRegistration, LegendFlowRegistration]] = []
        for latest in state.latest_registrations(tenant_id, customers):
            rows = [row for (tenant, registration_id, _), row in state.registrations.items()
                    if tenant == tenant_id and registration_id == latest.id and row.created_at <= at]
            if any(row.submission_state != "unsubmitted" for row in rows):
                found.append((max(rows, key=lambda row: row.version), latest))
        return sorted(found, key=lambda pair: (pair[0].created_at, pair[0].id), reverse=True)

    def _returned_version(
        self, state: StoreState, tenant_id: str, customers: set[str], items: list[str], decided_at: datetime,
    ) -> tuple[LegendFlowRegistration | None, str | None]:
        """The website version a company decision was made on, and why the customer is not asked about it now."""
        found = self._versions_at(state, tenant_id, customers, decided_at)
        if not found:
            return None, "no_registration"
        # A merged person can have several accounts. An open request for the same items comes first.
        found.sort(key=lambda pair: not set(items) <= self._asked_items(state, pair[0]))
        refused: ValidationError | None = None
        for seen, latest in found:
            held = None
            if latest.version > seen.version:
                held = "newer_version_received"
            elif seen.submission_state == "unsubmitted":
                held = "registration_not_submitted"
            elif self._in_question(state, self._as_checked(state, seen)):
                held = "source_check_required"
            try:
                self._check_items(seen, items, "requested_fields", strict=held is None)
            except ValidationError as exc:
                refused = refused or exc
                continue
            return seen, held
        assert refused is not None
        raise refused

    @staticmethod
    def _asked_items(state: StoreState, registration: LegendFlowRegistration) -> set[str]:
        """What open requests already ask about exactly this version."""
        return {item for row in state.open_corrections(registration)
                if row.original_registration_version == registration.version for item in row.requested_fields}

    def _ask_for_return(
        self, state: StoreState, context: ActorContext, registration: LegendFlowRegistration, items: list[str],
        correlation_id: str, now: datetime,
    ) -> RegistrationCorrectionRequest:
        """Join the open request when it already asks for the items, or ask only for what is missing."""
        waiting = state.open_corrections(registration)
        missing = [item for item in items if item not in self._asked_items(state, registration)]
        if not missing:
            return next(row for row in waiting if row.original_registration_version == registration.version
                        and set(items) & set(row.requested_fields))
        origin = next((row for row in waiting if row.supplements_request_id is None), None)
        correction = RegistrationCorrectionRequest(
            id=new_id(), tenant_id=context.tenant_id, registration_id=registration.id, customer_id=registration.customer_id,
            original_registration_version=registration.version, original_answers_version=registration.answers_version,
            requested_fields=missing, reason_code=_COMPANY_RETURN, requested_by=context.actor_id, created_at=now, updated_at=now,
            supplements_request_id=origin and origin.id,
        )
        state.correction_requests[(context.tenant_id, correction.id)] = correction
        self._notify_correction(state, correction, correlation_id, now)
        return correction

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
            return ServiceResponse(self._application_view(state, app, context), etag=self._etag(app.version))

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
                    "items": [self._application_view(store, item, context) for item in page],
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
            data = {
                **case.to_api(self._merge_actions(case, context)),
                "reason_code": case.reason_code,
                "evidence_asset_ids": list(case.evidence_asset_ids),
                "reviewer_evidence_asset_ids": list(case.reviewer_evidence_asset_ids),
                "identity_evidence_required": case.identity_evidence_required,
                "statements": [row.to_api() for row in case.statements],
            }
            sides = [(side, customer_id, state.linked_customers(context.tenant_id, customer_id)) for side, customer_id in (
                ("source", case.source_customer_id), ("target", case.target_customer_id),
            )]
            undecided = case.status == "proposed" or case.evidence_requested
            return ServiceResponse(data, etag=self._etag(case.version)), [
                self._recorded_impact(state, context.tenant_id, *side) for side in sides
            ] if undecided else None

        response, sides = self.repository.atomic(query, scope=Scope.of(context))
        # Read after the audited lookup, so a slow source never holds the M01 tenant lock.
        response.data["impact"] = None if sides is None else self._merge_impact(context.tenant_id, sides)
        return response

    @staticmethod
    def _recorded_impact(state: StoreState, tenant_id: str, side: str, customer_id: str, linked: set[str]) -> dict[str, Any]:
        """What M01 itself holds for one side. Consents stay with the person who gave them."""
        return {
            "side": side,
            "customer_id": customer_id,
            "linked_customer_ids": sorted(linked - {customer_id}),
            "applications": [{"application_id": row.id, "state": row.state} for (tenant, _), row in state.applications.items()
                             if tenant == tenant_id and row.customer_id in linked],
            "consents": [{"consent_id": row.id, "purpose": row.purpose, "document_version": row.document_version,
                          "granted": row.granted, "recorded_at": wire_time(row.recorded_at)}
                         for (tenant, _), row in state.consents.items() if tenant == tenant_id and row.customer_id in linked],
        }

    def _merge_impact(self, tenant_id: str, sides: list[dict[str, Any]]) -> dict[str, Any]:
        owned: list[bool | None] = []
        for side in sides:
            customers = {side["customer_id"], *side["linked_customer_ids"]}
            sources = self._customer_sources(tenant_id, customers, {"contracts", "portfolios", "finance"})
            for name, fields in (("contracts", ("contract_id", "state", "effective_at", "terminated_at")),
                                 ("portfolios", ("entitlement_id", "contract_id", "service_code", "state", "valid_until"))):
                rows = sources[name].items if name in sources and sources[name].status == "available" else None
                side[name] = None if rows is None else [{field: row.get(field) for field in fields} for row in rows]
            # The reviewer has no access to M14. This says as much as the refusal of the command does.
            finance = sources.get("finance")
            side["unsettled_money"] = None if finance is None or finance.status != "available" or finance.items is None else any(
                self._unsettled(row.get("kind"), row.get("state")) for row in finance.items
            )
            unknown = side["contracts"] is None or side["unsettled_money"] is None
            owned.append(None if unknown else side["unsettled_money"] or any(
                self._unsettled("contract", row["state"]) for row in side["contracts"]
            ))
        blockers = [code for code, blocked in (
            ("merge_impact_unavailable", None in owned),
            ("merge_ownership_unresolved", all(owned)),
            ("merge_retention_blocked", not self.evidence.merge_allowed(tenant_id, (sides[0]["customer_id"], sides[1]["customer_id"]))),
        ) if blocked]
        return {"blockers": blockers, "customers": sides}

    @staticmethod
    def _unsettled(kind: Any, state: Any) -> bool:
        return state not in _SETTLED_STATES.get(kind, set())

    def _customer_sources(self, tenant_id: str, customers: set[str], names: set[str]) -> dict[str, SourceSnapshot]:
        """One section per source for a person whose records were merged.

        A contract keeps the customer it was signed for, so every linked record
        is read. A source that is missing for one of them is missing for the person.
        """
        merged: dict[str, SourceSnapshot] = {}
        for customer_id in sorted(customers):
            try:
                snapshots = self.customer_sources.snapshots(tenant_id, customer_id)
            except DependencyUnavailableError:
                return {}
            for item in snapshots:
                if item.source not in names:
                    continue
                known = merged.get(item.source)
                if known is None or known.status == "available" and item.status != "available":
                    merged[item.source] = item if known is None else replace(item, items=None)
                elif known.status == "available" and known.items is not None and item.items is not None:
                    times = [value for value in (known.last_success_at, item.last_success_at) if value]
                    merged[item.source] = replace(known, items=[*known.items, *item.items], last_success_at=max(times, default=None))
        return merged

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
        def customer_projection(state: StoreState) -> tuple[dict[str, Any], set[str], list[dict[str, Any]], bool, dict[str, Any], bool]:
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
            waiting = state.unresolved_identities(context.tenant_id)
            linked = state.linked_customers(context.tenant_id, customer.id)
            return customer.to_api(self._customer_actions(customer, context, waiting)), linked, self._registration_rows(
                state, context, linked,
            ), state.registration_unchecked(context.tenant_id, linked), {
                "pending": customer.id in waiting,
                "case_ids": self._duplicate_review_case_ids(state, customer.id, context),
            }, state.specialist_handling(context.tenant_id, linked)

        customer, linked, registrations, unchecked, identity_review, specialist_handling = self.repository.atomic(customer_projection, scope=Scope.of(context))
        snapshots = self._customer_sources(context.tenant_id, linked, self._customer_360_sources(context))
        now = wire_time(self._clock())
        sources = []
        for item in snapshots.values():
            rows = item.items if item.status == "available" else None
            if item.source == "profile" and rows is not None:
                rows = [*registrations, *(self._profile_row(row, unchecked, now) for row in rows)]
            sources.append({
                "source": item.source,
                "source_status": item.status,
                "last_success_at": wire_time(item.last_success_at) if item.last_success_at else None,
                "items": rows,
                "error_code": item.error_code,
            })
        return {"customer": customer, "sources": sources, "identity_review": identity_review,
                "specialist_handling": specialist_handling}

    def _registration_rows(self, state: StoreState, context: ActorContext, customers: set[str]) -> list[dict[str, Any]]:
        """The conclusion that applies to each latest website version."""
        rows = [{"kind": "registration", "registration_id": None, "registration_version": None, "state": "awaiting_registration",
                 "form_version": None, "recorded_at": None}] if state.returns_without_receipt(context.tenant_id, customers) else []
        for registration in state.latest_registrations(context.tenant_id, customers):
            reviews = [row for row in state.of_registration(state.registration_reviews, registration)
                       if row.registration_version == registration.version]
            rows.append({
                "kind": "registration", "registration_id": registration.id, "registration_version": registration.version,
                "state": state.review_state(registration, corrections=self._staff(context, {"cms_operator"})),
                "form_version": registration.answers_version,
                "recorded_at": wire_time(reviews[-1].created_at) if reviews else None,
            })
        return sorted(rows, key=lambda row: row["registration_id"] or "")

    @staticmethod
    def _profile_row(row: dict[str, Any], unchecked: bool, now: str) -> dict[str, Any]:
        """M03 owns the result. M01 only marks what a new acceptance may not rely on, as in ``StoreState.kyc_status``."""
        concluded = row.get("state") in {"approved", "suitable", "conditional"}
        due_at = row.get("next_review_due_at")
        return {
            **row,
            "recheck_required": concluded and unchecked,
            "overdue": bool(concluded and due_at and due_at < now),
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
            "attachments": [row.declared() for row in registration.attachments],
            "consents": [row.to_api() for row in registration.consent_versions],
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
            return self._stored_customer(state, context.tenant_id, linked.customer_id, resolve_alias=True)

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
                    reason_code=CONTACT_MATCH,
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
            customer = self._stored_customer(state, context.tenant_id, linked.customer_id, resolve_alias=True)
            if declared_customer_id is not None and state.survivor(context.tenant_id, declared_customer_id) != customer.id:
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
        lookup_id = state.survivor(tenant_id, customer_id) if resolve_alias else customer_id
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
        if case.status == "proposed" and self._staff(context, {"cms_supervisor"}) and context.actor_id not in case.makers:
            return ["decide_customer_merge"]
        return []

    @staticmethod
    def _registration_summary(row: LegendFlowRegistration, has_open_correction: bool | None, review: dict[str, Any]) -> dict[str, Any]:
        item = {
            "id": row.id, "customer_id": row.customer_id, "version": row.version,
            "event_id": row.event_id, "event_version": row.event_version, "answers_version": row.answers_version,
            "submission_state": row.submission_state, "state": row.status,
            "occurred_at": wire_time(row.occurred_at), "created_at": wire_time(row.created_at),
            **review,
        }
        if has_open_correction is not None:
            item["has_open_correction"] = has_open_correction
        return item

    def _registration_actions(self, state: StoreState, view: LegendFlowRegistration, context: ActorContext) -> list[str]:
        if view.status != "unsubmitted" and self._staff(context, {"cms_operator"}) and not self._in_question(state, view):
            return ["request_legendflow_correction"]
        return []

    @staticmethod
    def _duplicate_review_case_ids(state: StoreState, customer_id: str, context: ActorContext) -> list[str]:
        """The case to continue for each pair without a conclusion, including one that waits for evidence."""
        if not (context.principal_type == "staff" and context.roles & {"cms_operator", "cms_supervisor"}):
            return []
        latest: dict[frozenset[str], MergeCase] = {}
        for case in state.unresolved_merges(context.tenant_id):
            pair = frozenset((case.source_customer_id, case.target_customer_id))
            known = latest.get(pair)
            if customer_id in pair and (known is None or known.status != "proposed"):
                latest[pair] = case
        return sorted(case.id for case in latest.values())

    def _customer_outcome(self, state: StoreState, customer: Customer, context: ActorContext, status: int) -> _Outcome:
        waiting = state.unresolved_identities(context.tenant_id)
        return _Outcome(customer.to_api(self._customer_actions(customer, context, waiting)), status, "customer", customer.id, customer.version)

    def _application_view(self, state: StoreState, app: Application, context: ActorContext) -> dict[str, Any]:
        return {**app.to_api(self._application_actions(app, context)), "kyc_status": state.kyc_status(app)}

    def _application_outcome(self, state: StoreState, app: Application, context: ActorContext, status: int) -> _Outcome:
        return _Outcome(self._application_view(state, app, context), status, "application", app.id, app.version)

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
