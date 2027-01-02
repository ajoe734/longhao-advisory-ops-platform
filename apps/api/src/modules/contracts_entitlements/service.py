from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
import re
from typing import Any, Callable, Iterable

from modules.compliance.gate import (
    CUSTOMER_DISPLAY, SERVICE_ACTIVATION, Permission, ServiceCapabilityGate, capability_for_service_code,
)

from .domain import (
    CONDITION_SUSPENSION,
    AcceptanceDecision,
    ActorContext,
    AmendmentRecord,
    ApplicationSnapshot,
    AuditEvent,
    CompanyAcceptance,
    ConflictError,
    Contract,
    ContractService,
    CustomerSignature,
    DomainError,
    Entitlement,
    EntitlementDecision,
    ForbiddenError,
    IdempotencyReceipt,
    Job,
    KycStatus,
    NotFoundError,
    OutboxEvent,
    PackageVersion,
    PreconditionRequiredError,
    RenewalInstruction,
    SignatureSession,
    StaleVersionError,
    SuitabilityStatus,
    ValidationError,
    canonical_hash,
    new_id,
    require_sha256,
    require_uuid,
    utc_now,
    wire_time,
)
from .ports import (
    ApplicationSourcePort,
    ClearancePort,
    EvidencePort,
    KycPort,
    PaymentPort,
    RegistrationItemsPort,
    SignatureProviderPort,
    SuitabilityPort,
)
from .repository import InMemoryRepository, StoreState


_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
# Retain support for equivalent explicit offsets from existing callers, but
# never silently truncate a timestamp when verifying a notice or consent.
_TERMS_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:[0-5]\d)", re.ASCII)
_PENDING_STATES = {"pending_company_acceptance"}
_AMENDMENT_TYPES = {"upgrade", "renewal", "scope_change"}
# Terms the customer must confirm again; staff cannot change them on their own.
_CORRECTION_ITEMS = {"customer_data", "customer_signature", "suitability", "contract_terms", "service_capacity", "start_date"}
# Returned for one of these, the application needs a new customer signature.
_RESIGN_ITEMS = {"customer_signature", "contract_terms"}
# Tells M01 about a decision that questioned the customer's own data.
COMPANY_RETURN = "company_return_correction"
_RETURN_ROUTES = {"application_progress", "member_contracts"}
_MEDIA_TYPES = {"application/pdf", "application/json", "text/plain", "image/jpeg", "image/png"}
_DOC_CLASSIFICATIONS = {"internal", "customer_confidential", "aml_restricted", "research_confidential"}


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


class ContractsEntitlementsService:
    """M02 command/query application service.

    Every state-changing operation runs through one repository callback so that
    domain state, audit, outbox and the idempotency receipt commit atomically.
    Gate state (KYC/suitability/AML/payment) is never trusted from a cached
    event projection; it is re-read from its owning module's port at decision
    time, matching the "consumer不能以收到事件當已獲授權" rule in the SA doc.
    """

    def __init__(
        self,
        repository: InMemoryRepository,
        applications: ApplicationSourcePort,
        kyc: KycPort,
        suitability: SuitabilityPort,
        clearance: ClearancePort,
        payments: PaymentPort,
        signature_provider: SignatureProviderPort,
        evidence: EvidencePort,
        registration_items: RegistrationItemsPort,
        *,
        clock: Callable[[], datetime] = utc_now,
        environment: str = "test",
        service_capabilities: ServiceCapabilityGate | None = None,
    ) -> None:
        if environment == "production" and any(
            getattr(adapter, "is_fake", False)
            for adapter in (repository, applications, kyc, suitability, clearance, payments, signature_provider, evidence, registration_items)
        ):
            raise RuntimeError("fake M02 adapters are forbidden in production")
        self.acceptance_directory: Callable[[str], Iterable[ActorContext]] = lambda tenant: ()
        self.repository = repository
        self.applications = applications
        self.kyc = kyc
        self.suitability = suitability
        self.clearance = clearance
        self.payments = payments
        self.signature_provider = signature_provider
        self.evidence = evidence
        self.registration_items = registration_items
        self._clock = clock
        self.renewal_review_clear: Callable[[Contract], bool] | None = None
        self.subscription_terms_guard: Callable[[Any, str, str], bool] | None = None
        self.subscription_renewal_guard: Callable[[Contract, list[dict]], bool] | None = None
        # The service window the customer accepted in a fixed quote. Refuses once that quote no longer stands.
        self.subscription_agreed_period: Callable[[str, str], tuple[date, date] | None] | None = None
        self.service_capabilities = service_capabilities or ServiceCapabilityGate()

    def _capabilities_available(self, tenant_id: str, codes: Iterable[str], permission: Permission) -> bool:
        capabilities = {capability_for_service_code(code) for code in codes} - {None}
        return all(self.service_capabilities.permits(tenant_id, capability, permission) for capability in capabilities)

    def _require_activation(self, tenant_id: str, service_codes: Iterable[str]) -> None:
        if not self._capabilities_available(tenant_id, service_codes, SERVICE_ACTIVATION):
            raise ConflictError("company approval for this service capability is unavailable",
                                code="company_capability_not_approved")

    # ---- contract packages ------------------------------------------------

    def create_contract_package(self, context, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize_staff(context, {"contract_operator"})
        self._body(body, {"package_code", "version_label", "documents", "service_codes", "effective_from", "acceptance_terms_version"},
                   {"package_code", "version_label", "documents", "service_codes", "effective_from", "acceptance_terms_version"})
        if not isinstance(body["package_code"], str) or not 1 <= len(body["package_code"]) <= 80:
            raise ValidationError("package_code must contain 1 to 80 characters", field_name="package_code")
        if not isinstance(body["version_label"], str) or not 1 <= len(body["version_label"]) <= 40:
            raise ValidationError("version_label must contain 1 to 40 characters", field_name="version_label")
        documents = self._validate_documents(body["documents"])
        service_codes = body["service_codes"]
        if not isinstance(service_codes, list) or not 1 <= len(service_codes) <= 20 or any(not isinstance(v, str) or len(v) > 80 for v in service_codes):
            raise ValidationError("service_codes must contain 1 to 20 short strings", field_name="service_codes")
        effective_from = self._parse_time(body["effective_from"], "effective_from")
        terms_version = str(body["acceptance_terms_version"])
        if not 1 <= len(terms_version) <= 80:
            raise ValidationError("acceptance_terms_version must contain 1 to 80 characters", field_name="acceptance_terms_version")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            sequence_key = (context.tenant_id, body["package_code"])
            sequence_no = state.package_sequence.get(sequence_key, 0) + 1
            state.package_sequence[sequence_key] = sequence_no
            package = PackageVersion(
                id=new_id(), tenant_id=context.tenant_id, package_code=body["package_code"],
                version_label=body["version_label"], sequence_no=sequence_no, documents=documents,
                service_codes=service_codes, effective_from=effective_from, acceptance_terms_version=terms_version,
                proposed_by=context.actor_id, package_sha256=canonical_hash(documents), created_at=now, updated_at=now,
            )
            state.packages[(context.tenant_id, package.id)] = package
            return self._package_outcome(package, context, 201)

        return self._run_command(context, "create_contract_package", idempotency_key, body, correlation_id, mutate)

    def approve_contract_package(
        self, context, package_version_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        package_version_id = require_uuid(package_version_id, "package_version_id")
        self._authorize_staff(context, {"compliance_reviewer"})
        self._body(body, {"decision", "reason_code", "note", "evidence_asset_ids"}, {"decision", "reason_code"})
        if body["decision"] not in {"approve", "reject", "request_changes"}:
            raise ValidationError("decision is not supported", field_name="decision")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            package = self._stored_package(state, context.tenant_id, package_version_id)
            self._cas(package.version, expected_version)
            if body["decision"] != "approve":
                return self._package_outcome(package, context, 200)
            if package.state != "draft":
                raise ConflictError("only a draft package can be approved", code="package_not_draft")
            if package.proposed_by == context.actor_id:
                raise ForbiddenError("the proposer cannot approve their own package", code="segregation_conflict")
            package.state = "approved"
            package.approved_by = context.actor_id
            package.approved_at = now
            package.version += 1
            package.updated_at = now
            return self._package_outcome(package, context, 200)

        return self._run_command(context, "approve_contract_package", idempotency_key, {"package_version_id": package_version_id, **body}, correlation_id, mutate)

    def get_contract_package(self, context, package_version_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        package_version_id = require_uuid(package_version_id, "package_version_id")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            package = self._stored_package(state, context.tenant_id, package_version_id)
            if context.principal_type == "customer" and (
                package.state != "approved"
                or not self._capabilities_available(context.tenant_id, package.service_codes, CUSTOMER_DISPLAY)
            ):
                raise NotFoundError("package was not found")
            if context.principal_type == "staff" and not context.roles & {"contract_operator", "compliance_reviewer"}:
                raise ForbiddenError("actor cannot read contract packages")
            self._audit(state, context, "get_contract_package", "contract_package", package.id, package.version, correlation_id, "succeeded")
            return ServiceResponse(package.to_api(self._package_actions(package, context)), etag=self._etag(package.version))

        return self.repository.atomic(query)

    # ---- customer signature ------------------------------------------------

    def create_customer_signature(
        self, context, application_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        application_id = require_uuid(application_id, "application_id")
        self._body(body, {"package_version_id", "package_sha256", "electronic_signing_consent_id", "return_route"},
                   {"package_version_id", "package_sha256", "electronic_signing_consent_id", "return_route"})
        package_version_id = require_uuid(body["package_version_id"], "package_version_id")
        package_sha256 = require_sha256(body["package_sha256"], "package_sha256")
        consent_id = require_uuid(body["electronic_signing_consent_id"], "electronic_signing_consent_id")
        if body["return_route"] not in _RETURN_ROUTES:
            raise ValidationError("return_route is not supported", field_name="return_route")
        application = self.applications.get(context.tenant_id, application_id)
        self._authorize_customer_resource(context, application.customer_id, {"contract_operator"})
        self._cas(application.version, expected_version)
        if application.state != "draft" and not self.signature_returned(context.tenant_id, application_id):
            raise ConflictError("application is not awaiting a customer signature", code="application_not_signable")
        package = self._find_package(context.tenant_id, package_version_id)
        if package is None or package.tenant_id != context.tenant_id:
            raise NotFoundError("contract package was not found")
        if package.state != "approved":
            raise ValidationError("only an approved package may be signed", code="package_not_approved")
        service_codes = (*package.service_codes, *(item["service_code"] for item in application.service_selections))
        if not self._capabilities_available(context.tenant_id, service_codes, CUSTOMER_DISPLAY):
            raise NotFoundError("package was not found")
        if self.subscription_terms_guard and not self.subscription_terms_guard(application, package_version_id, "customer_display"):
            raise ConflictError("subscription terms cannot be verified", code="subscription_terms_unavailable")
        if package.package_sha256 != package_sha256:
            raise ValidationError("package_sha256 does not match the approved package", code="package_hash_mismatch", field_name="package_sha256")
        if not self.evidence.exists(context.tenant_id, consent_id):
            raise ValidationError("electronic signing consent evidence does not exist", code="evidence_not_found", field_name="electronic_signing_consent_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        # The provider session must not be (re)created for an idempotent replay: only
        # call out when no receipt for this exact key/payload exists yet.
        existing_receipt = self._existing_receipt(context, "create_customer_signature", idempotency_key)
        if existing_receipt is None:
            self._settle_previous_signature(context, application_id, correlation_id, now)
        draft = (
            self.signature_provider.create_session(context.tenant_id, application_id, package_version_id)
            if existing_receipt is None else None
        )

        def mutate(state: StoreState) -> _Outcome:
            session = SignatureSession(
                id=new_id(), tenant_id=context.tenant_id, application_id=application_id, package_version_id=package_version_id,
                customer_id=application.customer_id, package_sha256=package_sha256, electronic_signing_consent_id=consent_id,
                return_route=body["return_route"], provider_session_ref=draft.provider_session_ref, redirect_url=draft.redirect_url,
                expires_at=draft.expires_at, signs_again=application.state != "draft", created_at=now, updated_at=now,
            )
            state.sessions[(context.tenant_id, session.id)] = session
            state.session_by_ref[draft.provider_session_ref] = (context.tenant_id, session.id)
            return _Outcome(session.to_api([]), 202, "signature_session", session.id, session.version)

        return self._run_command(context, "create_customer_signature", idempotency_key, {"application_id": application_id, **body}, correlation_id, mutate)

    @staticmethod
    def _returned_signatures(state: StoreState, tenant_id: str) -> set[str]:
        """Signatures the company sent back to be signed again. A later return for something else does not revive one."""
        return {row.customer_signature_id for (tenant, _), row in state.acceptance_decisions.items()
                if tenant == tenant_id and not _RESIGN_ITEMS.isdisjoint(row.evidence_snapshot.get("correction_items", ()))}

    def signature_returned(self, tenant_id: str, application_id: str) -> bool:
        """The one rule for signing again and for choosing other terms on the same application."""
        application = self.applications.get(tenant_id, application_id)
        return application.state == "review_in_progress" and application.customer_signature_id in self.repository.read(
            lambda state: self._returned_signatures(state, tenant_id))

    def _latest_session(self, tenant_id: str, application_id: str) -> SignatureSession | None:
        """The signing request that still matters: an open one, or the last one for the current terms.

        One the company returned, or that only signed terms the customer has since replaced, no longer counts.
        """
        application = self.applications.get(tenant_id, application_id)

        def latest(state: StoreState) -> SignatureSession | None:
            rows = [row for (tenant, _), row in state.sessions.items() if tenant == tenant_id and row.application_id == application_id]
            returned = {state.signatures[(tenant_id, ref)].session_id for ref in self._returned_signatures(state, tenant_id)}
            since = max((row.created_at for row in rows if row.id in returned), default=None)
            effective = state.signatures.get((tenant_id, state.signatures_by_application.get((tenant_id, application_id), "")))
            return max((row for row in rows if row.status == "pending" or (
                not row.replaced_in(application) and (since is None or row.created_at > since)
                and (row.status != "verified" or (effective is not None and row.id == effective.session_id))
            )), key=lambda row: (row.created_at, row.id), default=None)

        return self.repository.read(latest)

    def _provider_signature_state(self, session: SignatureSession) -> str | None:
        try:
            result = self.signature_provider.lookup(session.provider_session_ref)
            return result if result in ("pending", "signed", "failed", "expired") else None
        except Exception:
            return None

    def _settle_previous_signature(self, context, application_id: str, correlation_id: str, now: datetime) -> None:
        """A second signing request is allowed only after the provider confirms the first one ended unsigned."""
        session = self._latest_session(context.tenant_id, application_id)
        if session is None or session.status != "pending":
            return
        result = self._provider_signature_state(session)
        if result == "pending":
            raise ConflictError("the current signing session is still open", code="signature_in_progress")
        if result not in {"failed", "expired"}:
            raise ConflictError("the result of the previous signing session is not known yet", code="signature_result_unknown")

        def close(state: StoreState) -> None:
            stored = state.sessions[(context.tenant_id, session.id)]
            if stored.status != "pending":
                return
            stored.status = result
            stored.version += 1
            stored.updated_at = now
            self._audit(state, context, "settle_customer_signature", "signature_session", stored.id, stored.version, correlation_id, "succeeded", f"provider_{result}")

        self.repository.atomic(close)

    def signature_state(self, tenant_id: str, application_id: str, *, now: datetime | None = None) -> str:
        return self._session_state(self._latest_session(tenant_id, application_id), now or self._clock())

    @staticmethod
    def _session_state(session: SignatureSession | None, now: datetime) -> str:
        """Our recorded state only; an open session past its expiry has no confirmed result."""
        if session is None:
            return "not_started"
        if session.status == "pending" and session.expires_at <= now:
            return "unknown"
        return session.status

    def get_customer_signature(self, context, application_id: str, *, correlation_id: str | None = None) -> ServiceResponse:
        """Look up the original signing request. It never creates or closes a session."""
        application_id = require_uuid(application_id, "application_id")
        application = self.applications.get(context.tenant_id, application_id)
        self._authorize_customer_resource(context, application.customer_id, {"contract_operator", "company_acceptor"})
        correlation_id = self._correlation(correlation_id)
        session = self._latest_session(context.tenant_id, application_id)
        now = self._clock()
        state = self._session_state(session, now)
        provider_state = self._provider_signature_state(session) if session else None
        if session and session.status == "pending" and provider_state != "pending":
            # Read only. A provider's "signed" still requires a verified callback.
            # The create command rechecks an unsigned result before replacing a session.
            state = provider_state if provider_state in {"failed", "expired"} else "unknown"
        self.repository.atomic(lambda store: self._audit(
            store, context, "get_customer_signature", "signature_session", session.id if session else None,
            session.version if session else None, correlation_id, "succeeded"))
        return ServiceResponse({
            "application_id": application_id, "state": state, "session": session.to_api([]) if session else None,
            "provider_state": provider_state, "checked_at": wire_time(now),
        })

    def receive_customer_signature(self, context, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        if context.principal_type != "service" or "signature_adapter" not in context.roles:
            raise ForbiddenError("only the signature adapter identity may receive signature callbacks")
        self._body(
            body,
            {"event_id", "provider_session_ref", "application_id", "package_version_id", "document_sha256",
             "signed_asset_id", "signed_file_sha256", "provider_signed_at", "verification_evidence_asset_id", "result"},
            {"event_id", "provider_session_ref", "application_id", "package_version_id", "document_sha256", "result"},
        )
        event_id = require_uuid(body["event_id"], "event_id")
        application_id = require_uuid(body["application_id"], "application_id")
        package_version_id = require_uuid(body["package_version_id"], "package_version_id")
        document_sha256 = require_sha256(body["document_sha256"], "document_sha256")
        if body["result"] not in {"signed", "failed", "expired"}:
            raise ValidationError("result is not supported", field_name="result")
        if body["result"] == "signed":
            for field_name in ("signed_asset_id", "signed_file_sha256", "provider_signed_at", "verification_evidence_asset_id"):
                if field_name not in body:
                    raise ValidationError(f"{field_name} is required when result=signed", field_name=field_name)
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            session_key = state.session_by_ref.get(body["provider_session_ref"])
            if session_key is None or session_key[0] != context.tenant_id:
                raise NotFoundError("signature session was not found")
            session = state.sessions[session_key]
            if session.application_id != application_id or session.package_version_id != package_version_id:
                raise ValidationError("callback does not match the originating session", code="signature_session_mismatch")
            if session.status != "pending":
                return _Outcome(self._receipt(event_id, "duplicate", correlation_id), 202, "signature_session", session.id, session.version)
            if body["result"] != "signed":
                session.status = "failed" if body["result"] == "failed" else "expired"
                session.version += 1
                session.updated_at = now
                return _Outcome(self._receipt(event_id, "accepted", correlation_id), 202, "signature_session", session.id, session.version)
            package = state.packages.get((context.tenant_id, package_version_id))
            if package is None or package.state == "retired" or package.package_sha256 != document_sha256:
                session.status = "failed"
                session.version += 1
                session.updated_at = now
                error = ValidationError("signed document does not match the current approved package", code="package_hash_mismatch")
                return _Outcome({}, error.status, "signature_session", session.id, session.version, error=error)
            signed_file_sha256 = require_sha256(body["signed_file_sha256"], "signed_file_sha256")
            signed_asset_id = require_uuid(body["signed_asset_id"], "signed_asset_id")
            verification_evidence_asset_id = require_uuid(body["verification_evidence_asset_id"], "verification_evidence_asset_id")
            provider_signed_at = self._parse_time(body["provider_signed_at"], "provider_signed_at")
            provider_tx_key = (context.tenant_id, "legendflow_esign", event_id)
            existing_tx = state.provider_tx_index.get(provider_tx_key)
            if existing_tx is not None and existing_tx != session.id:
                raise ConflictError("provider transaction id was already used by another signature", code="duplicate_provider_transaction")
            signature = CustomerSignature(
                id=new_id(), tenant_id=context.tenant_id, application_id=application_id, package_version_id=package_version_id,
                customer_id=session.customer_id, session_id=session.id, content_sha256=document_sha256,
                signed_file_sha256=signed_file_sha256, signed_asset_id=signed_asset_id, provider="legendflow_esign",
                provider_transaction_id=event_id, assurance_level="aal2", customer_signed_at=provider_signed_at,
                evidence_asset_id=verification_evidence_asset_id, created_at=now,
            )
            state.signatures[(context.tenant_id, signature.id)] = signature
            state.provider_tx_index[provider_tx_key] = session.id
            session.status = "verified"
            session.version += 1
            session.updated_at = now
            if session.replaced_in(self.applications.get(context.tenant_id, application_id)):
                # The customer chose other terms meanwhile. This stays as evidence and signs nothing.
                self._audit(state, context, "receive_customer_signature", "customer_signature", signature.id, 1, correlation_id,
                            "succeeded", "earlier_terms_signed")
                return _Outcome(self._receipt(event_id, "accepted", correlation_id), 202, "signature_session", session.id, session.version)
            state.signatures_by_application[(context.tenant_id, application_id)] = signature.id
            self._emit(
                state, event_type="application.customer_signed", tenant_id=context.tenant_id, aggregate_type="application",
                aggregate_id=application_id, aggregate_version=1, correlation_id=correlation_id,
                payload={
                    "application_id": application_id, "customer_signature_id": signature.id,
                    "package_version_id": package_version_id, "document_sha256": document_sha256,
                    "customer_signed_at": wire_time(provider_signed_at),
                },
                now=now,
            )
            return _Outcome(self._receipt(event_id, "accepted", correlation_id), 202, "signature_session", session.id, session.version)

        return self._run_command(context, "receive_customer_signature", idempotency_key, body, correlation_id, mutate)

    # ---- company acceptance -------------------------------------------------

    def transfer_company_acceptance(self, context, application_id: str, body: dict, *, expected_version: int | None,
                                    idempotency_key: str, correlation_id: str | None = None) -> ServiceResponse:
        self._authorize_staff(context, {"contract_operator"})
        finance = {"finance_operator", "finance_checker"}
        if context.roles & finance:
            raise ForbiddenError("finance cannot transfer company acceptance")
        if set(body) != {"transfer_id"}:
            raise ValidationError("only transfer_id is allowed", field_name="transfer_id")
        transfer_id = require_uuid(body["transfer_id"], "transfer_id")
        application_id = require_uuid(application_id, "application_id")
        tenant = context.tenant_id
        correlation_id = self._correlation(correlation_id)

        def mutate(state: StoreState) -> _Outcome:
            application = self.applications.get(tenant, application_id)
            self._cas(application.version, expected_version)
            key = tenant, application_id, application.version
            if (application.state not in {"customer_signed", "due_diligence_pending", "review_in_progress"}
                    or not application.customer_signature_id or (tenant, application_id) in state.contract_by_application
                    or any(owner == tenant and row.application_id == application_id and row.decision in {"accept", "reject"}
                           for (owner, _), row in state.acceptance_decisions.items())):
                raise ConflictError("application cannot be transferred", code="application_terminal")
            if key in state.acceptance_transfers or any(
                    owner == tenant and row["transfer_id"] == transfer_id
                    for (owner, _, _), row in state.acceptance_transfers.items()):
                raise ConflictError("transfer already recorded", code="already_transferred")
            package = state.packages.get((tenant, application.package_version_id))
            if not package:
                raise NotFoundError("contract package was not found")
            excluded = {package.proposed_by, package.approved_by, context.actor_id}
            assignee = next((person.actor_id for person in self.acceptance_directory(tenant)
                             if person.tenant_id == tenant and person.principal_type == "staff"
                             and "company_acceptor" in person.roles and not person.roles & finance
                             and person.actor_id not in excluded), None)
            if not assignee:
                raise ForbiddenError("no independent company acceptor", code="no_eligible_acceptor")
            transfer = {"transfer_id": transfer_id, "application_id": application_id, "application_version": application.version,
                        "assignee_id": assignee, "transferred_by": context.actor_id}
            state.acceptance_transfers[key] = transfer
            # M01 and M10 require a contiguous signature/decision stream. Routing has its own identity.
            self._emit(state, event_type="application.acceptance_transferred", tenant_id=tenant, aggregate_type="acceptance_transfer",
                       aggregate_id=transfer_id, aggregate_version=1, correlation_id=correlation_id,
                       payload=transfer, now=self._clock())
            return _Outcome(transfer, 200, "application", application_id, application.version)

        return self._run_command(context, "transfer_company_acceptance", idempotency_key,
                                 {"application_id": application_id, "version": expected_version, "transfer_id": transfer_id},
                                 correlation_id, mutate)

    def get_company_acceptance_review(self, context, application_id: str, *, transfer_id: str | None = None,
                                      correlation_id: str | None = None) -> ServiceResponse:
        """The exact version, evidence and gate records a company decision has to name."""
        application_id = require_uuid(application_id, "application_id")
        self._authorize_staff(context, {"company_acceptor", "contract_operator"})
        if transfer_id is not None:
            transfer_id = require_uuid(transfer_id, "transfer_id")
        tenant = context.tenant_id
        application = self.applications.get(tenant, application_id)
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        kyc = self.kyc_condition(tenant, application_id)
        suitability = self.suitability.current(tenant, application_id)
        clearance = self.clearance.current(tenant, application_id)
        received = self.payments.received_refs(tenant, application_id)
        payment = self.payments.condition_ref(tenant, application_id) or (received[-1] if received else None)
        returnable: dict[str, Any] = {}
        if "company_acceptor" in context.roles:  # Only the person who decides has to name them.
            items = self.registration_items.at(tenant, application_id, now)
            returnable["registration_items"] = {
                "state": "unknown" if items is None else "available" if items.names else "no_registration",
                "items": [{"code": code, "name": name} for code, name in (items.names if items else {}).items()],
            }

        def query(state: StoreState) -> ServiceResponse:
            decisions = sorted((row for (owner, _), row in state.acceptance_decisions.items()
                                if owner == tenant and row.application_id == application_id),
                               key=lambda row: (row.decided_at, row.id), reverse=True)
            accepted = next((row for row in decisions if row.decision == "accept"), None)
            jobs = {job.payload["decision_id"]: job for (owner, _), job in state.jobs.items() if owner == tenant and job.kind == COMPANY_RETURN}
            asked = next((jobs[row.id] for row in decisions if row.id in jobs), None)
            transfer = state.acceptance_transfers.get((tenant, application_id, application.version))
            if transfer_id is not None:
                transfer = next((row for (owner, app, _), row in state.acceptance_transfers.items()
                                 if owner == tenant and app == application_id and row["transfer_id"] == transfer_id), None)
            self._audit(state, context, "get_company_acceptance_review", "application", application_id, application.version,
                        correlation_id, "succeeded")
            return ServiceResponse({
                "id": application_id, "tenant_id": tenant, "version": application.version, "customer_id": application.customer_id,
                "package_version_id": application.package_version_id, "state": application.state,
                "customer_signature_id": application.customer_signature_id,
                "kyc_status": kyc.decision if kyc and kyc.decision in {"approved", "rejected", "refresh_required"} else "pending",
                "kyc_submission_id": kyc.submission_id if kyc else None,
                "suitability_status": suitability.acceptance_status() if suitability else "pending",
                "suitability_assessment_id": suitability.assessment_id if suitability else None,
                "business_clearance": "pending" if clearance is None else
                                      "expired" if clearance.expires_at and clearance.expires_at <= now else clearance.decision,
                "business_clearance_id": clearance.clearance_id if clearance else None,
                "payment_status": "paid" if payment else "pending", "payment_id": payment,
                "company_accepted_at": wire_time(accepted.decided_at) if accepted else None,
                "contract_id": state.contract_by_application.get((tenant, application_id)),
                "transfer": transfer,
                "decisions": [row.to_api([]) for row in decisions[:20]],
                "customer_data_return": None if asked is None else {
                    "decision_id": asked.payload["decision_id"],
                    "state": asked.result["state"] if asked.result else "failed" if asked.status == "dead_letter" else "pending",
                    "held_reason": asked.result["held_reason"] if asked.result else None,
                },
                **returnable,
            }, etag=self._etag(application.version))

        return self.repository.atomic(query)

    def decide_company_acceptance(
        self, context, application_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        application_id = require_uuid(application_id, "application_id")
        self._authorize_staff(context, {"company_acceptor"})
        allowed = {"decision", "kyc_submission_id", "suitability_assessment_id", "business_clearance_id", "package_version_id",
                   "customer_signature_id", "intended_effective_at", "reason_code", "company_signature_evidence_asset_id", "payment_condition_version",
                   "correction_items", "requested_fields", "service_capacity", "start_consent_evidence_id"}
        self._body(body, allowed, {"decision", "package_version_id", "customer_signature_id", "reason_code"})
        if body["decision"] not in {"accept", "reject", "request_changes"}:
            raise ValidationError("decision is not supported", field_name="decision")
        package_version_id = require_uuid(body["package_version_id"], "package_version_id")
        customer_signature_id = require_uuid(body["customer_signature_id"], "customer_signature_id")
        reason_code = body["reason_code"]
        if not isinstance(reason_code, str) or not reason_code.strip() or len(reason_code) > 80:
            raise ValidationError("請填寫具體決定理由，最多 80 字。", field_name="reason_code")
        if body["decision"] == "accept":
            for field_name in ("kyc_submission_id", "suitability_assessment_id", "business_clearance_id", "intended_effective_at", "payment_condition_version"):
                if field_name not in body:
                    raise ValidationError(f"{field_name} is required when decision=accept", field_name=field_name)
        now = self._clock()
        # A replay is answered from its receipt, even when the items can no longer be read.
        replay = self._existing_receipt(context, "decide_company_acceptance", idempotency_key) is not None
        terms = {} if replay else self._decision_terms(context.tenant_id, application_id, body, now)
        application = self.applications.get(context.tenant_id, application_id)
        self._cas(application.version, expected_version)
        package = self._find_package(context.tenant_id, package_version_id)
        if package is None:
            raise NotFoundError("contract package was not found")
        if package.state != "approved":
            raise ValidationError("only an approved package may be used for company acceptance", code="package_not_approved")
        if context.actor_id in {package.proposed_by, package.approved_by}:
            raise ForbiddenError("the package drafter or approver cannot also decide company acceptance", code="segregation_conflict")
        correlation_id = self._correlation(correlation_id)
        linked = self._linked_customers(application, now)
        # The quote is read from M10 and M02 records, so ask before this command holds the M02 state.
        agreed = (self.subscription_agreed_period(context.tenant_id, application_id)
                  if self.subscription_agreed_period and body["decision"] == "accept" and not replay else None)

        def mutate(state: StoreState) -> _Outcome:
            signature = state.signatures.get((context.tenant_id, customer_signature_id))
            if signature is None or signature.application_id != application_id:
                raise NotFoundError("customer signature was not found")
            if signature.package_version_id != package_version_id:
                raise ValidationError("customer signature does not match the referenced package version", code="package_version_mismatch")
            if signature.id != application.customer_signature_id:
                raise ConflictError("the application is not signed with this signature any more", code="customer_signature_superseded")

            # A local decision can precede M01's projection. Check it in the
            # same transaction as the new decision, after receipt replay.
            if state.contract_by_application.get((context.tenant_id, application_id)) is not None:
                raise ConflictError("a contract already exists for this application", code="contract_already_exists")
            if application.state in {"accepted", "rejected", "withdrawn"} or any(
                owner == context.tenant_id and row.application_id == application_id and row.decision == "reject"
                for (owner, _), row in state.acceptance_decisions.items()
            ):
                raise ConflictError("application can no longer be decided", code="application_terminal")

            if body["decision"] != "accept":
                decision = AcceptanceDecision(
                    id=new_id(), tenant_id=context.tenant_id, application_id=application_id, customer_signature_id=customer_signature_id,
                    decision=body["decision"], decided_by=context.actor_id, decided_at=now, safe_reason_code=reason_code,
                    evidence_snapshot={"evidence_asset_ids": [customer_signature_id], **terms}, created_at=now,
                )
                state.acceptance_decisions[(context.tenant_id, decision.id)] = decision
                if body["decision"] == "reject":
                    self._review_received_payments(state, context.tenant_id, application_id, reason_code, now)
                if "requested_fields" in terms:
                    # Kept with the decision so M01 can always be asked again about the same one.
                    job = Job(id=new_id(), tenant_id=context.tenant_id, kind=COMPANY_RETURN,
                              payload={"application_id": application_id, "decision_id": decision.id, "decided_at": wire_time(now),
                                       "correction_items": terms["correction_items"], "requested_fields": terms["requested_fields"]},
                              created_at=now, updated_at=now)
                    state.jobs[(context.tenant_id, job.id)] = job
                self._emit(
                    state, event_type="application.company_decided", tenant_id=context.tenant_id, aggregate_type="application",
                    aggregate_id=application_id, aggregate_version=1, correlation_id=correlation_id,
                    payload={"application_id": application_id, "acceptance_id": decision.id, "decision": body["decision"], "contract_id": None},
                    now=now,
                )
                return _Outcome(decision.to_api([]), 200, "acceptance_decision", decision.id, 1)

            self._require_activation(
                context.tenant_id, (*package.service_codes, *(item["service_code"] for item in application.service_selections)),
            )
            intended_effective_at = self._terms_time(body["intended_effective_at"], "intended_effective_at")
            consent = [terms["start_consent_evidence_id"]] if "start_consent_evidence_id" in terms else []
            if consent:
                if intended_effective_at <= now:
                    raise ValidationError("a later start must be in the future", field_name="intended_effective_at")
                terms["consent_document_sha256"] = self._verify_consent(
                    context.tenant_id, application.customer_id, "start_consent_evidence_id", consent[0], "later_start",
                    {"application_id": application_id, "customer_signature_id": customer_signature_id,
                     "package_version_id": package_version_id, "intended_effective_at": wire_time(intended_effective_at),
                     "payment_condition_version": body["payment_condition_version"]},
                )
            kyc = self._kyc_held(state, application, linked)
            if kyc is None or kyc.decision != "approved":
                raise ValidationError("KYC has not been approved", code="gate_not_satisfied")
            if kyc.submission_id != str(body["kyc_submission_id"]):
                raise StaleVersionError("a newer KYC submission supersedes this reference", code="stale_assessment")
            suitability = self.suitability.current(context.tenant_id, application_id)
            if suitability is None or not suitability.ready_for_acceptance():
                raise ValidationError(self._suitability_refusal(suitability, application), code="gate_not_satisfied")
            if suitability.assessment_id != str(body["suitability_assessment_id"]):
                raise StaleVersionError("a newer suitability assessment supersedes this reference", code="stale_assessment")
            clearance = self.clearance.current(context.tenant_id, application_id)
            if clearance is None or clearance.decision != "approved" or (clearance.expires_at and clearance.expires_at <= now):
                raise ValidationError("business clearance is not satisfied", code="gate_not_satisfied")
            if clearance.clearance_id != str(body["business_clearance_id"]):
                raise StaleVersionError("a newer business clearance supersedes this reference", code="stale_assessment")

            if self.subscription_terms_guard and not self.subscription_terms_guard(application, package_version_id, "service_activation"):
                raise ConflictError("subscription terms cannot be verified", code="subscription_terms_unavailable")
            if customer_signature_id in self._returned_signatures(state, context.tenant_id):
                raise ConflictError("the customer has to sign again after this signature was returned", code="customer_signature_superseded")
            # Contract windows are compared by UTC date everywhere, as the quote compared it with the current contract.
            if agreed and not consent and intended_effective_at.date() != agreed[0]:
                raise ConflictError(f"客戶同意的服務起日是 {agreed[0]}。請選該日上午 8:00（臺北）起 24 小時內的時間，或先取得客戶對新起日的同意。",
                                    code="agreed_start_mismatch")
            decision = AcceptanceDecision(
                id=new_id(), tenant_id=context.tenant_id, application_id=application_id, customer_signature_id=customer_signature_id,
                decision="accept", decided_by=context.actor_id, decided_at=now, safe_reason_code=reason_code,
                evidence_snapshot={**terms, "evidence_asset_ids": [customer_signature_id, *consent],
                                   "intended_effective_at": wire_time(intended_effective_at)},
                created_at=now,
            )
            state.acceptance_decisions[(context.tenant_id, decision.id)] = decision
            acceptance = CompanyAcceptance(
                id=new_id(), tenant_id=context.tenant_id, decision_id=decision.id, application_id=application_id,
                customer_signature_id=customer_signature_id, kyc_submission_id=kyc.submission_id,
                suitability_assessment_id=suitability.assessment_id, aml_clearance_id=clearance.clearance_id,
                accepted_by=context.actor_id, accepted_at=now,
                conditions_snapshot={"kyc_version": kyc.version, "suitability_version": suitability.version, "clearance_version": clearance.version},
                intended_effective_at=intended_effective_at, payment_condition_version=str(body["payment_condition_version"]),
                created_at=now, updated_at=now,
            )
            state.company_acceptances[(context.tenant_id, acceptance.id)] = acceptance
            service_windows: list[dict[str, Any]] = []
            contract = Contract(
                id=new_id(), tenant_id=context.tenant_id, application_id=application_id, customer_id=application.customer_id,
                customer_signature_id=customer_signature_id, company_acceptance_id=acceptance.id, package_version_id=package_version_id,
                contract_number=f"LHA-{now.year}-{new_id()[:8].upper()}", currency=self._currency(application.service_selections),
                terms_snapshot={"service_windows": service_windows}, intended_effective_at=intended_effective_at,
                preceding_contract_id=application.preceding_contract_id, service_selections=list(application.service_selections),
                created_at=now, updated_at=now,
            )
            chain_id = new_id()
            for selection in application.service_selections:
                starts_at = intended_effective_at
                ends_at = starts_at + (agreed[1] - agreed[0]) if agreed else self._billing_period_end(starts_at, selection["billing_interval"])
                contract_service = ContractService(
                    id=new_id(), tenant_id=context.tenant_id, contract_id=contract.id, service_code=selection["service_code"],
                    service_chain_id=chain_id, starts_at=starts_at, ends_at=ends_at,
                    untaxed_contract_amount=selection["quoted_price"]["amount"], tax_profile_ref=selection["tax_mapping_version"],
                    features_snapshot=selection, auto_renew=False, created_at=now, updated_at=now,
                )
                state.contract_services[(context.tenant_id, contract_service.id)] = contract_service
                entitlement = Entitlement(
                    id=new_id(), tenant_id=context.tenant_id, customer_id=application.customer_id, contract_id=contract.id,
                    contract_service_id=contract_service.id, feature_code=selection["service_code"], valid_from=starts_at,
                    valid_until=ends_at, status="locked", created_at=now, updated_at=now,
                )
                state.entitlements[(context.tenant_id, entitlement.id)] = entitlement
                state.entitlement_by_service_feature[(context.tenant_id, contract_service.id, entitlement.feature_code)] = entitlement.id
                service_windows.append({"starts_at": wire_time(starts_at), "ends_at": wire_time(ends_at)})
            decision.contract_id = contract.id
            state.contracts[(context.tenant_id, contract.id)] = contract
            state.contract_by_application[(context.tenant_id, application_id)] = contract.id
            self._emit(
                state, event_type="application.company_decided", tenant_id=context.tenant_id, aggregate_type="application",
                aggregate_id=application_id, aggregate_version=1, correlation_id=correlation_id,
                payload={"application_id": application_id, "acceptance_id": decision.id, "decision": "accept", "contract_id": contract.id},
                now=now,
            )
            return _Outcome(decision.to_api([]), 200, "acceptance_decision", decision.id, 1)

        return self._run_command(context, "decide_company_acceptance", idempotency_key, {"application_id": application_id, **body}, correlation_id, mutate)

    @staticmethod
    def _unrecorded_returns(state: StoreState, tenant_id: str) -> set[str]:
        """Customers whose own data the company questioned while M01 has not confirmed that it knows."""
        waiting = {job.payload["decision_id"] for (tenant, _), job in state.jobs.items()
                   if tenant == tenant_id and job.kind == COMPANY_RETURN and job.status != "done"}
        return {state.signatures[(tenant_id, state.acceptance_decisions[(tenant_id, ref)].customer_signature_id)].customer_id for ref in waiting}

    def return_unrecorded(self, tenant_id: str, application_id: str) -> bool:
        return self.repository.read(lambda state: any(
            tenant == tenant_id and job.kind == COMPANY_RETURN and job.status != "done" and job.payload["application_id"] == application_id
            for (tenant, _), job in state.jobs.items()))

    def _linked_customers(self, application: ApplicationSnapshot, now: datetime) -> frozenset[str] | None:
        """The applicant's merged records, read only while a return waits for M01. None means it could not be read."""
        if not self.repository.read(lambda state: self._unrecorded_returns(state, application.tenant_id)):
            return None
        items = self.registration_items.at(application.tenant_id, application.id, now)
        return items and items.customer_ids

    def _kyc_held(self, state: StoreState, application: ApplicationSnapshot, linked: frozenset[str] | None) -> KycStatus | None:
        """The KYC condition of a new acceptance. M01 holds an approval back for a question it knows about.
        Until it does, the same person's approval cannot count here either."""
        kyc = self.kyc.current(application.tenant_id, application.id)
        waiting = self._unrecorded_returns(state, application.tenant_id)
        if kyc is None or kyc.decision != "approved" or not waiting or (linked is not None and waiting.isdisjoint(linked)):
            return kyc
        return replace(kyc, decision="refresh_required")

    def kyc_condition(self, tenant_id: str, application_id: str) -> KycStatus | None:
        application = self.applications.get(tenant_id, application_id)
        linked = self._linked_customers(application, self._clock())
        return self.repository.read(lambda state: self._kyc_held(state, application, linked))

    def _verify_consent(self, tenant_id: str, customer_id: str, field: str, evidence_id: str,
                        purpose: str, terms: dict[str, Any]) -> str:
        """Bind the source owner and the precise, affirmative document to this command."""
        digest = canonical_hash({"purpose": purpose, "granted": True, **terms})
        if not self.evidence.exists(tenant_id, evidence_id):
            raise ValidationError("customer consent evidence does not exist", code="evidence_not_found", field_name=field)
        if not self.evidence.confirms(tenant_id, evidence_id, customer_id, digest):
            raise ValidationError("客戶同意證據與本次申辦或契約條件不符，未儲存。請核對本人同意的版本與日期。", code="customer_consent_mismatch", field_name=field)
        return digest

    def _decision_terms(self, tenant_id: str, application_id: str, body: dict[str, Any], now: datetime) -> dict[str, Any]:
        """What has to be corrected, or the capacity and agreed start an acceptance relies on."""
        items, capacity, consent = body.get("correction_items"), body.get("service_capacity"), body.get("start_consent_evidence_id")
        if body["decision"] == "request_changes":
            if (not isinstance(items, list) or not items or not all(isinstance(item, str) for item in items)
                    or len(set(items)) != len(items) or not _CORRECTION_ITEMS.issuperset(items)):
                raise ValidationError("request_changes must name what has to be corrected", field_name="correction_items")
        elif items is not None:
            raise ValidationError("correction_items only apply to request_changes", field_name="correction_items")
        fields, no_items_reason = body.get("requested_fields"), None
        if "customer_data" in (items or ()):
            no_items_reason = self._check_requested_fields(tenant_id, application_id, fields, now)
        elif fields is not None:
            raise ValidationError("requested_fields only apply to customer_data", field_name="requested_fields")
        if body["decision"] != "accept" and (capacity is not None or consent is not None):
            raise ValidationError("service capacity and start consent only apply to an acceptance", field_name="service_capacity")
        if capacity not in {None, "confirmed", "later_start"}:
            raise ValidationError("service_capacity is not supported", field_name="service_capacity")
        if (capacity == "later_start") != (consent is not None):
            raise ValidationError("a later start needs the customer's own consent evidence", code="customer_consent_required",
                                  field_name="start_consent_evidence_id")
        if consent is not None:
            consent = require_uuid(consent, "start_consent_evidence_id")
        return {key: value for key, value in (("correction_items", items), ("requested_fields", fields), ("no_items_reason", no_items_reason),
                                              ("service_capacity", capacity), ("start_consent_evidence_id", consent)) if value is not None}

    def _check_requested_fields(self, tenant_id: str, application_id: str, fields: Any, now: datetime) -> str | None:
        """The customer can only be asked about items M01 lists at this moment. Returns why none can be named."""
        if (not isinstance(fields, list) or len(fields) > 20 or len({str(item) for item in fields}) != len(fields)
                or not all(isinstance(item, str) and 1 <= len(item) <= 80 for item in fields)):
            raise ValidationError("customer_data must name up to 20 different items to correct", field_name="requested_fields")
        items = self.registration_items.at(tenant_id, application_id, now)
        if items is None:
            raise ValidationError("the items that can be corrected are not known now", code="registration_items_unknown",
                                  field_name="requested_fields")
        if items.names and not fields:
            raise ValidationError("customer_data must name the items to correct", field_name="requested_fields")
        unknown = sorted(set(fields) - items.names.keys())
        if unknown:
            raise ValidationError(f"not in the original answers: {', '.join(unknown)}", code="item_not_in_original", field_name="requested_fields")
        return None if items.names else "no_registration"

    def _review_received_payments(self, state: StoreState, tenant_id: str, application_id: str, reason_code: str, now: datetime) -> None:
        """Queue one review per application holding the original payments; never a second receivable."""
        received = self.payments.received_refs(tenant_id, application_id)
        condition = self.payments.condition_ref(tenant_id, application_id)
        payment_ids = list(dict.fromkeys([*received, *([condition] if condition else [])]))
        reviewed = {ref for (tenant, _), job in state.jobs.items()
                    if tenant == tenant_id and job.kind == "refund_review" and job.payload.get("application_id") == application_id
                    for ref in job.payload.get("payment_ids", ())}
        payment_ids = [ref for ref in payment_ids if ref not in reviewed]
        if payment_ids:
            job = Job(id=new_id(), tenant_id=tenant_id, kind="refund_review",
                      payload={"application_id": application_id, "reason_code": reason_code, "payment_ids": payment_ids},
                      created_at=now, updated_at=now)
            state.jobs[(tenant_id, job.id)] = job

    def review_late_payment(self, tenant_id: str, application_id: str) -> None:
        """A payment confirmed after the company declined still needs a refund review."""
        now = self._clock()

        def mutate(state: StoreState) -> None:
            decision = max((row for (tenant, _), row in state.acceptance_decisions.items()
                            if tenant == tenant_id and row.application_id == application_id),
                           key=lambda row: (row.decided_at, row.id), default=None)
            if decision is not None and decision.decision == "reject":
                self._review_received_payments(state, tenant_id, application_id, decision.safe_reason_code, now)

        self.repository.atomic(mutate)

    # ---- contracts and amendments ------------------------------------------

    def _contract_view(self, state: StoreState, contract: Contract, context) -> dict[str, Any]:
        tenant = contract.tenant_id
        signature = state.signatures[tenant, contract.customer_signature_id]
        acceptance = state.company_acceptances[tenant, contract.company_acceptance_id]
        view = contract.to_api(self._contract_actions(contract, context), customer_signed_at=signature.customer_signed_at,
                               company_accepted_at=acceptance.accepted_at)
        # The signed snapshot remains the original agreement. Later periods extend
        # the agreed end, while termination_effective_at is a separate cutoff.
        latest = max((row.ends_at for (owner, _), row in state.contract_services.items()
                      if owner == tenant and row.contract_id == contract.id), default=None)
        if latest:
            view["service_ends_at"] = wire_time(latest)
        return view

    def get_contract(self, context, contract_id: str, *, correlation_id: str | None = None,
                     change_operation: str | None = None, change_key: str | None = None) -> ServiceResponse:
        contract_id = require_uuid(contract_id, "contract_id")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> tuple[ServiceResponse, Contract, datetime]:
            contract = self._stored_contract(state, context.tenant_id, contract_id)
            self._authorize_customer_resource(context, contract.customer_id, {"contract_operator"})
            view = {}
            if change_operation is not None or change_key is not None:
                self._authorize_staff(context, {"contract_operator"})
                if change_operation not in {"create_contract_amendment", "terminate_contract", "record_renewal_instruction"} or not _KEY_RE.fullmatch(change_key or ""):
                    raise ValidationError("provide the original contract change operation and key together")
                # Check the receipt and the current contract in one read. Absence is
                # inconclusive, never evidence that it is safe to write again.
                identity = (context.tenant_id, context.actor_id, change_operation, change_key)
                receipt = state.idempotency.get(identity)
                amendment = change_operation == "create_contract_amendment"
                if (receipt and not receipt.error and receipt.response_status == (201 if amendment else 200)
                        and (receipt.tenant_id, receipt.actor_id, receipt.operation, receipt.key) == identity
                        and receipt.aggregate_version and receipt.aggregate_version <= contract.version
                        and receipt.response_value.get("contract_id" if amendment else "id") == contract_id
                        and receipt.response_value.get("tenant_id") == context.tenant_id
                        and receipt.response_value.get("customer_id") == contract.customer_id):
                    view["change_receipt"] = {
                        "operation": receipt.operation, "key": receipt.key, "actor_id": receipt.actor_id,
                        "contract_version": receipt.aggregate_version, "request_sha256": receipt.request_sha256,
                    }
            now = self._clock()
            contract = contract.for_read(now)
            self._audit(state, context, "get_contract", "contract", contract.id, contract.version, correlation_id, "succeeded")
            detail = self._contract_detail(state, contract, context, now)
            return ServiceResponse({**detail, **view}, etag=self._etag(contract.version)), contract, now

        response, contract, now = self.repository.atomic(query)
        # The response is detached from the store. Consult external reviewers and
        # the catalog after releasing the snapshot lock. The command checks again.
        actions = response.data["allowed_actions"]
        if "record_renewal_instruction" not in actions:
            return response
        cleared = self._renewal_review_ready(contract, now)
        if not cleared:
            actions.remove("record_renewal_instruction")
        candidates = [s for s in response.data["services"] if s["can_authorize_renewal"]]
        if candidates and not (cleared and self._renewal_offer_available(contract)):
            for row in candidates:
                row["can_authorize_renewal"] = False
        return response

    def _renewal_review_ready(self, contract: Contract, now: datetime) -> bool:
        try:
            return (self._application_gates_satisfied(contract.tenant_id, contract.application_id, now)
                    and self.renewal_review_clear is not None and self.renewal_review_clear(contract) is True)
        except (DomainError, OSError):
            return False

    def _renewal_offer_available(self, contract: Contract) -> bool:
        # Only authorization requires a positive sale decision. A verified
        # refusal must still be possible during a catalog outage.
        guard = self.subscription_renewal_guard
        try:
            return guard is not None and guard(contract, contract.service_selections) is True
        except (DomainError, OSError):
            return False

    @staticmethod
    def _renewal_terms_match(contract: Contract, period: list[ContractService]) -> bool:
        return (sorted(canonical_hash(s.features_snapshot) for s in period)
                == sorted(map(canonical_hash, contract.service_selections)))

    @staticmethod
    def _latest_period(contract: Contract, services: list[ContractService], now: datetime) -> list[ContractService]:
        # A package may share one chain ID across several services. Match
        # the leaves to the original set, never just the last service row.
        superseded = {s.predecessor_service_id for s in services}
        current = [s for s in services if s.id not in superseded]
        initial = [s for s in services if s.predecessor_service_id is None]
        by_id = {s.id: s for s in services}
        for s in services:
            if s.predecessor_service_id is None:
                continue
            parent = by_id.get(s.predecessor_service_id)
            if not parent or (parent.ends_at, parent.service_chain_id, parent.service_code) != (
                    s.starts_at, s.service_chain_id, s.service_code):
                return []
        if (contract.status not in {"accepted", "effective"} or contract.termination_effective_at
                or not current or any(s.ends_at <= now or s.starts_at >= s.ends_at for s in current)
                or len({(s.starts_at, s.ends_at) for s in current}) != 1
                or sorted((s.service_chain_id, s.service_code) for s in initial)
                != sorted((s.service_chain_id, s.service_code) for s in current)
                or sorted(s.service_code for s in current) != sorted(s["service_code"] for s in contract.service_selections)
                or any(s.features_snapshot.get("billing_interval") not in {"year", "month"} for s in current)):
            return []
        return sorted(current, key=lambda s: s.id)

    def _can_authorize_renewal(self, state, contract, period, now):
        if not period or any(s.auto_renew for s in period):
            return False
        if not self._capabilities_available(contract.tenant_id, [s.service_code for s in period], SERVICE_ACTIVATION):
            return False
        try:
            if any(self.payment_ref(state, contract, s) is not None for s in period):
                return False
            if any(s.predecessor_service_id is None for s in period) and self.payments.received_refs(
                    contract.tenant_id, contract.application_id):
                return False
        except (DomainError, OSError):
            # Unknown payment status blocks opt-in. Keep the contract readable for refusal.
            return False
        package = state.packages.get((contract.tenant_id, contract.package_version_id))
        if package is None or package.state != "approved" or package.effective_from > now:
            return False
        entitlements = [state.entitlements.get((contract.tenant_id, state.entitlement_by_service_feature.get(
            (contract.tenant_id, s.id, s.service_code)))) for s in period]
        return all(e is not None and e.status == "locked" and not e.payment_condition_ref
                   and not e.restriction_codes for e in entitlements)

    def _contract_detail(self, state, contract, context, now, *, receipt=False):
        services = sorted(
            (s for (tenant, _), s in state.contract_services.items()
             if tenant == contract.tenant_id and s.contract_id == contract.id),
            key=lambda s: (s.starts_at, s.ends_at, s.id),
        )
        statuses = {e.contract_service_id: e.for_read(contract, now).status
                    for (tenant, _), e in state.entitlements.items()
                    if tenant == contract.tenant_id and e.contract_id == contract.id}
        view = self._contract_view(state, contract, context)
        can_authorize = set()
        # A replayable receipt confirms the saved instruction. Only a fresh
        # contract read may offer an action for the next instruction.
        if (not receipt and context.principal_type == "staff" and "contract_operator" in context.roles
                and self.renewal_review_clear is not None):
            current = self._latest_period(contract, services, now)
            if current:
                view["allowed_actions"].append("record_renewal_instruction")
                if (self._renewal_terms_match(contract, current)
                        and self._can_authorize_renewal(state, contract, current, now)):
                    can_authorize = {s.id for s in current}
        view["services"] = []
        for s in services:
            row = s.to_api(currency=contract.currency, status=statuses.get(s.id, "locked"))
            # Stand-alone billing readers may have no renewal adapter. Keep
            # their original projection unless there is an instruction to show.
            if self.renewal_review_clear is not None or s.renewal_instruction is not None or s.auto_renew:
                row.update(auto_renew=s.auto_renew, renewal_instruction=s.renewal_instruction,
                           can_authorize_renewal=s.id in can_authorize)
            view["services"].append(row)
        return view

    def record_renewal_instruction(
        self, context, contract_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """File the customer's original notice. Never buy a period, charge or end service."""
        self._authorize_staff(context, {"contract_operator"})
        contract_id = require_uuid(contract_id, "contract_id")
        fields = {"decision", "contract_service_ids", "requested_at", "customer_request_evidence_id"}
        self._body(body, fields, fields)
        decision = body["decision"]
        if decision not in ("declined", "authorized"):
            raise ValidationError("invalid renewal decision", field_name="decision")
        ids = body["contract_service_ids"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 20:
            raise ValidationError("provide the entire service period", field_name="contract_service_ids")
        ids = sorted(require_uuid(item, "contract_service_ids") for item in ids)
        if len(set(ids)) != len(ids):
            raise ValidationError("duplicate period", field_name="contract_service_ids")
        evidence_id = require_uuid(body["customer_request_evidence_id"], "customer_request_evidence_id")
        requested_at = self._terms_time(body["requested_at"], "requested_at")
        correlation_id = self._correlation(correlation_id)
        tenant = context.tenant_id

        def mutate(state: StoreState) -> _Outcome:
            now = self._clock()
            contract = self._stored_contract(state, tenant, contract_id)
            self._cas(contract.version, expected_version)
            services = [s for (owner, _), s in state.contract_services.items()
                        if owner == tenant and s.contract_id == contract_id]
            period = self._latest_period(contract, services, now)
            if [s.id for s in period] != ids:
                raise ConflictError("請重新核對契約與完整服務期。", code="renewal_period_mismatch")
            if not self._renewal_review_ready(contract, now):
                raise ConflictError("請先交專責人員核對。", code="renewal_specialist_required")
            if all(s.renewal_instruction == decision for s in period):
                raise ConflictError("本期已有相同意願紀錄。", code="renewal_instruction_unchanged")
            if decision == "authorized":
                if not self._renewal_terms_match(contract, period):
                    raise ConflictError("本期與原約條件不同，請重新核對。", code="subscription_terms_unavailable")
                if not self._can_authorize_renewal(state, contract, period, now):
                    raise ConflictError("本期已付款或無法確認授權條件。", code="renewal_authorization_unavailable")
                self._require_activation(tenant, [s.service_code for s in period])
                if not self._renewal_offer_available(contract):
                    raise ConflictError("需重新核對核定方案。", code="subscription_terms_unavailable")

            # This binds the *decision* to the original notice. A termination
            # document or purchase consent must not authorize this operation.
            digest = canonical_hash({
                "purpose": "renewal_instruction", "tenant_id": tenant, "contract_id": contract_id,
                "customer_id": contract.customer_id, "contract_version": contract.version,
                "package_version_id": contract.package_version_id, "decision": decision,
                "requested_at": wire_time(requested_at), "currency": contract.currency,
                "services": [{"contract_service_id": s.id, "service_chain_id": s.service_chain_id,
                              "starts_at": wire_time(s.starts_at), "ends_at": wire_time(s.ends_at),
                              "service_code": s.service_code, "amount": s.untaxed_contract_amount,
                              "terms": s.features_snapshot} for s in period],
            })
            # A fresh filing version does not establish when the customer
            # made the decision. Do not backdate over a later instruction.
            prior_requests = (r.requested_at for (owner, _), r in state.renewal_instructions.items()
                              if owner == tenant and r.contract_id == contract_id
                              and r.contract_service_ids == tuple(ids))
            earliest = max(prior_requests, default=max(s.created_at for s in period))
            if (not earliest <= requested_at <= now
                    or (tenant, evidence_id) in state.renewal_instructions
                    or not self.evidence.exists(tenant, evidence_id)
                    or not self.evidence.confirms(tenant, evidence_id, contract.customer_id, digest)):
                raise ValidationError("請核對客戶本人、本期服務與意願原件。", code="renewal_notice_mismatch",
                                      field_name="customer_request_evidence_id")
            for service in period:
                service.auto_renew = decision == "authorized"
                service.renewal_instruction = decision
                service.version += 1
                service.updated_at = now
            contract.version += 1
            contract.updated_at = now
            state.renewal_instructions[tenant, evidence_id] = RenewalInstruction(
                tenant, contract_id, contract.version, tuple(ids), decision, requested_at, now,
                context.actor_id, evidence_id, digest)
            self._emit(state, event_type="contract.renewal_instruction_recorded", tenant_id=tenant,
                       aggregate_type="contract", aggregate_id=contract_id, aggregate_version=contract.version,
                       correlation_id=correlation_id,
                       idempotency_key=f"renewal-instruction:{contract_id}:{contract.version}",
                       now=now, payload={
                           "contract_id": contract_id, "customer_id": contract.customer_id,
                           "contract_service_ids": ids, "decision": decision,
                           "service_ends_at": wire_time(period[0].ends_at), "recorded_at": wire_time(now),
                       })
            detail = self._contract_detail(state, contract, context, now, receipt=True)
            return _Outcome(detail, 200, "contract", contract_id, contract.version)

        return self._run_command(context, "record_renewal_instruction", idempotency_key,
                                 {"contract_id": contract_id, **body}, correlation_id, mutate)

    def create_contract_amendment(
        self, context, contract_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        contract_id = require_uuid(contract_id, "contract_id")
        self._body(body, {"amendment_type", "new_package_version_id", "service_selections", "effective_at", "opportunity_id",
                          "customer_consent_evidence_id"},
                   {"amendment_type", "new_package_version_id", "service_selections", "effective_at"})
        if body["amendment_type"] not in _AMENDMENT_TYPES:
            raise ValidationError("amendment_type is not supported", field_name="amendment_type")
        new_package_version_id = require_uuid(body["new_package_version_id"], "new_package_version_id")
        self._validate_service_selections(body["service_selections"])
        effective_at = self._terms_time(body["effective_at"], "effective_at")
        consent_id = body.get("customer_consent_evidence_id")
        if consent_id is not None:
            consent_id = require_uuid(consent_id, "customer_consent_evidence_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            contract = self._stored_contract(state, context.tenant_id, contract_id)
            self._authorize_customer_resource(context, contract.customer_id, {"contract_operator"})
            self._cas(contract.version, expected_version)
            if contract.status not in {"accepted", "effective"}:
                raise ConflictError("contract is not open for amendment", code="contract_not_amendable")
            if contract.termination_effective_at is not None:
                raise ConflictError("contract already has a registered termination", code="contract_termination_registered")
            new_package = state.packages.get((context.tenant_id, new_package_version_id))
            if new_package is None:
                raise NotFoundError("contract package was not found")
            if new_package.state != "approved":
                raise ValidationError("only an approved package may be used for an amendment", code="package_not_approved")
            self._require_activation(
                context.tenant_id, (*new_package.service_codes, *(item["service_code"] for item in body["service_selections"])),
            )
            new_service_ids: list[str] = []
            rows = [row for (tenant, _), row in state.contract_services.items()
                    if tenant == context.tenant_id and row.contract_id == contract_id]
            succeeded = {row.predecessor_service_id for row in rows}
            open_periods = sorted((row for row in rows if row.id not in succeeded), key=lambda row: (row.ends_at, row.id))
            extensions = []
            for selection in body["service_selections"]:
                matches = [row for row in open_periods if row.service_code == selection["service_code"]]
                predecessor = next((row for row in matches if row.features_snapshot.get("offer_version") == selection["offer_version"]),
                                   matches[0] if matches else None)
                if predecessor is None:
                    raise NotFoundError("no existing contract service matches this amendment")
                open_periods.remove(predecessor)
                if selection["billing_interval"] not in {"month", "year"}:
                    raise ValidationError("amendments require a recurring billing_interval", field_name="service_selections.billing_interval")
                self._require_adjacent_period(predecessor, effective_at)
                if (context.principal_type != "customer" and not consent_id
                        and (predecessor.features_snapshot != selection or predecessor.renewal_instruction == "declined")):
                    raise ConflictError("changed terms need the customer's own confirmation", code="customer_consent_required")
                extensions.append((predecessor, selection))

            # Every amendment type creates service periods through this command. Verify all
            # terms before creating any period, including member requests and staff with consent.
            selections = body["service_selections"]
            consent_digest = None
            if consent_id:
                terms = {"contract_id": contract_id, "amendment_type": body["amendment_type"],
                         "new_package_version_id": new_package_version_id, "effective_at": wire_time(effective_at),
                         "service_selections": selections}
                declined = {p.id for p, _ in extensions if p.renewal_instruction == "declined"}
                if declined:
                    # Consent issued before a refusal is no longer sufficient
                    # even if the plan, period and amount have not changed.
                    withdrawal = max(
                        (r for (tenant, _), r in state.renewal_instructions.items()
                         if tenant == context.tenant_id and r.contract_id == contract_id
                         and r.decision == "declined" and declined.issubset(r.contract_service_ids)),
                        key=lambda r: r.contract_version, default=None,
                    )
                    if withdrawal is None:
                        raise ConflictError("請核對本期不續約原件。", code="customer_consent_required")
                    terms.update(contract_version=contract.version, after_nonrenewal=withdrawal.evidence_id)
                consent_digest = self._verify_consent(
                    context.tenant_id, contract.customer_id, "customer_consent_evidence_id", consent_id,
                    "contract_amendment", terms,
                )
            guard = self.subscription_renewal_guard
            if (new_package_version_id != contract.package_version_id or new_package.effective_from > now
                    or not (guard(contract, selections) if guard else selections == contract.service_selections)):
                raise ConflictError("續約條件與目前核定方案不符或無法確認，未儲存。請重新核對方案與固定費用。", code="subscription_terms_unavailable")
            for predecessor, selection in extensions:
                starts_at = predecessor.ends_at
                ends_at = self._billing_period_end(starts_at, selection["billing_interval"])
                new_service = ContractService(
                    id=new_id(), tenant_id=context.tenant_id, contract_id=contract_id, service_code=selection["service_code"],
                    service_chain_id=predecessor.service_chain_id, predecessor_service_id=predecessor.id, starts_at=starts_at,
                    ends_at=ends_at, untaxed_contract_amount=selection["quoted_price"]["amount"], tax_profile_ref=selection["tax_mapping_version"],
                    features_snapshot=selection, auto_renew=False, created_at=now, updated_at=now,
                )
                state.contract_services[(context.tenant_id, new_service.id)] = new_service
                entitlement = Entitlement(
                    id=new_id(), tenant_id=context.tenant_id, customer_id=contract.customer_id, contract_id=contract_id,
                    contract_service_id=new_service.id, feature_code=new_service.service_code, valid_from=starts_at,
                    valid_until=ends_at, status="locked", created_at=now, updated_at=now,
                )
                state.entitlements[(context.tenant_id, entitlement.id)] = entitlement
                state.entitlement_by_service_feature[(context.tenant_id, new_service.id, entitlement.feature_code)] = entitlement.id
                new_service_ids.append(new_service.id)
            contract.version += 1
            contract.updated_at = now
            record = AmendmentRecord(
                id=new_id(), tenant_id=context.tenant_id, customer_id=contract.customer_id, package_version_id=new_package_version_id,
                contract_id=contract_id, new_contract_service_ids=new_service_ids, created_at=now, updated_at=now,
                customer_consent_evidence_id=consent_id, consent_document_sha256=consent_digest,
            )
            state.amendments[(context.tenant_id, record.id)] = record
            return _Outcome(record.to_api(), 201, "contract", contract_id, contract.version)

        return self._run_command(context, "create_contract_amendment", idempotency_key, {"contract_id": contract_id, **body}, correlation_id, mutate)

    @staticmethod
    def _require_adjacent_period(predecessor: ContractService, effective_at: datetime) -> None:
        """A new period must start when the current one ends; the date is never moved for the caller."""
        difference = effective_at - predecessor.ends_at
        if not difference:
            return
        days = f"{abs(difference) / timedelta(days=1):g}"
        current = f"current period ends at {wire_time(predecessor.ends_at)}, requested start {wire_time(effective_at)}"
        if difference < timedelta(0):
            raise ConflictError(f"{current}: {days} days overlap and would be charged twice", code="service_period_overlap", field_name="effective_at")
        raise ConflictError(f"{current}: {days} days without service", code="service_period_gap", field_name="effective_at")

    def terminate_contract(
        self, context, contract_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        contract_id = require_uuid(contract_id, "contract_id")
        self._authorize_staff(context, {"contract_operator"})
        self._body(body, {"requested_at", "effective_at", "reason_code", "customer_request_evidence_id", "refund_evaluation_required"},
                   {"requested_at", "effective_at", "reason_code", "customer_request_evidence_id", "refund_evaluation_required"})
        reason_code = body["reason_code"]
        if not isinstance(reason_code, str) or not reason_code.strip() or len(reason_code) > 80:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        evidence_id = require_uuid(body["customer_request_evidence_id"], "customer_request_evidence_id")
        if not isinstance(body["refund_evaluation_required"], bool):
            raise ValidationError("refund_evaluation_required must be boolean", field_name="refund_evaluation_required")
        effective_at = self._terms_time(body["effective_at"], "effective_at")
        requested_at = self._terms_time(body["requested_at"], "requested_at")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            contract = self._stored_contract(state, context.tenant_id, contract_id)
            self._cas(contract.version, expected_version)
            # A notice is distinct from consent to a new purchase. Bind the source
            # owner and the exact accepted terms before scheduling or ending service.
            digest = canonical_hash({
                "purpose": "contract_termination", "contract_id": contract.id,
                "requested_at": wire_time(requested_at), "effective_at": wire_time(effective_at),
                "reason_code": reason_code, "refund_evaluation_required": body["refund_evaluation_required"],
            })
            if not self.evidence.exists(contract.tenant_id, evidence_id):
                raise ValidationError("termination evidence does not exist", code="evidence_not_found", field_name="customer_request_evidence_id")
            if not self.evidence.confirms(contract.tenant_id, evidence_id, contract.customer_id, digest):
                raise ValidationError("終止通知與本人、指定契約或受理內容不符，未儲存。請核對原通知。",
                                      code="termination_notice_mismatch", field_name="customer_request_evidence_id")
            if contract.status == "terminated":
                return _Outcome(self._contract_view(state, contract, context), 200, "contract", contract.id, contract.version)
            if contract.termination_effective_at is not None:
                raise ConflictError("a termination is already registered for this contract", code="termination_already_registered")
            contract.termination_evidence_id = evidence_id
            contract.termination_document_sha256 = digest
            contract.termination_requested_at = requested_at
            contract.termination_effective_at = effective_at
            contract.termination_reason_code = reason_code
            contract.termination_refund_evaluation = body["refund_evaluation_required"]
            if effective_at <= now:
                self._land_termination(state, contract, correlation_id, now)
            else:
                # Service continues until the agreed date; DueTerminationWorker lands it then.
                contract.version += 1
                contract.updated_at = now
                self._limit_scheduled_rights(state, contract, effective_at, correlation_id, now)
            return _Outcome(self._contract_view(state, contract, context), 200, "contract", contract.id, contract.version)

        return self._run_command(context, "terminate_contract", idempotency_key, {"contract_id": contract_id, **body}, correlation_id, mutate)

    def _limit_scheduled_rights(self, state: StoreState, contract: Contract, cutoff: datetime, correlation_id: str, now: datetime) -> None:
        # Delivery and publication recheck the half-open entitlement interval directly.
        # Keep the agreed service periods intact for billing. Periods starting at or
        # after cutoff cannot activate (evaluate_entitlements checks termination_due).
        tenant = contract.tenant_id
        affected = [
            row for (owner, _), row in state.entitlements.items()
            if owner == tenant and row.contract_id == contract.id and row.status not in {"revoked", "expired"}
            and row.valid_from < cutoff < row.valid_until
        ]
        if not affected:
            return
        decision = EntitlementDecision(
            id=new_id(), tenant_id=tenant, contract_id=contract.id, decision="keep",
            policy_version="manual_termination", condition_snapshots=[{
                "gate": "service_period", "result": "pending", "record_id": contract.id,
                "record_version": contract.version, "evaluated_at": wire_time(now),
            }],
            entitlement_ids=[row.id for row in affected], decided_at=now, created_at=now,
        )
        state.entitlement_decisions[tenant, decision.id] = decision
        for row in affected:
            row.valid_until = cutoff
            row.version += 1
            row.updated_at = now
            row.last_decision_id = decision.id
            self._emit(
                state, event_type="entitlement.changed", tenant_id=tenant, aggregate_type="entitlement",
                aggregate_id=row.id, aggregate_version=row.version, correlation_id=correlation_id,
                idempotency_key=f"scheduled-cutoff:{row.id}:{row.version}",
                payload={"entitlement_id": row.id, "customer_id": row.customer_id, "contract_id": contract.id,
                         "state": row.status, "decision_id": decision.id, "valid_until": wire_time(cutoff)}, now=now,
            )

    def _land_termination(self, state: StoreState, contract: Contract, correlation_id: str, now: datetime) -> None:
        tenant_id = contract.tenant_id
        contract.status = "terminated"
        contract.terminated_at = contract.termination_effective_at
        contract.obligations_ended_at = contract.termination_effective_at
        contract.version += 1
        contract.updated_at = now
        decision_id = new_id()
        revoked_entitlement_ids: list[str] = []
        for (tenant, _), service_row in state.contract_services.items():
            if tenant != tenant_id or service_row.contract_id != contract.id:
                continue
            already_ended = False
            for (etenant, _), entitlement in state.entitlements.items():
                if etenant != tenant_id or entitlement.contract_service_id != service_row.id:
                    continue
                if entitlement.status == "expired":
                    already_ended = True
                if entitlement.status == "revoked":
                    continue
                entitlement.status = "revoked"
                entitlement.version += 1
                entitlement.updated_at = now
                entitlement.last_decision_id = decision_id
                revoked_entitlement_ids.append(entitlement.id)
                self._emit(
                    state, event_type="entitlement.changed", tenant_id=tenant_id, aggregate_type="entitlement",
                    aggregate_id=entitlement.id, aggregate_version=entitlement.version, correlation_id=correlation_id,
                    payload={"entitlement_id": entitlement.id, "customer_id": entitlement.customer_id, "contract_id": contract.id,
                             "state": "revoked", "decision_id": decision_id, "valid_until": wire_time(entitlement.valid_until)},
                    now=now,
                )
            if already_ended:
                continue  # Preserve the revocation history without ending this period twice.
            self._emit(
                state, event_type="contract.service_ended", tenant_id=tenant_id, aggregate_type="contract_service",
                aggregate_id=service_row.id, aggregate_version=1, correlation_id=correlation_id,
                payload={"contract_service_id": service_row.id, "contract_id": contract.id, "customer_id": contract.customer_id, "ended_at": wire_time(min(service_row.ends_at, contract.termination_effective_at))},
                now=now,
            )
        if revoked_entitlement_ids:
            decision = EntitlementDecision(
                id=decision_id, tenant_id=tenant_id, contract_id=contract.id, decision="revoke",
                policy_version="manual_termination", condition_snapshots=[{
                    "gate": "contract_terminated", "result": "fail", "record_id": contract.id, "record_version": contract.version, "evaluated_at": wire_time(now),
                }],
                entitlement_ids=revoked_entitlement_ids, decided_at=now, created_at=now,
            )
            state.entitlement_decisions[(tenant_id, decision.id)] = decision
        self._emit(
            state, event_type="contract.terminated", tenant_id=tenant_id, aggregate_type="contract",
            aggregate_id=contract.id, aggregate_version=contract.version, correlation_id=correlation_id,
            payload={"contract_id": contract.id, "customer_id": contract.customer_id, "terminated_at": wire_time(contract.termination_effective_at),
                     "refund_evaluation_required": contract.termination_refund_evaluation},
            now=now,
        )
        if contract.termination_refund_evaluation:
            job = Job(id=new_id(), tenant_id=tenant_id, kind="refund_review",
                      payload={"contract_id": contract.id, "reason_code": contract.termination_reason_code}, created_at=now, updated_at=now)
            state.jobs[(tenant_id, job.id)] = job

    def complete_due_termination(self, context, contract_id: str, *, expected_version: int, idempotency_key: str) -> ServiceResponse:
        """Land a registered termination whose agreed date has arrived. Not exposed over HTTP."""
        contract_id = require_uuid(contract_id, "contract_id")
        if context.principal_type != "service" or "entitlement_service" not in context.roles:
            raise ForbiddenError("only the entitlement service identity may complete a termination")
        correlation_id = self._correlation(None)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            contract = self._stored_contract(state, context.tenant_id, contract_id)
            self._cas(contract.version, expected_version)
            if contract.status == "terminated" or not contract.termination_due(now):
                raise ConflictError("no termination is due for this contract", code="termination_not_due")
            self._land_termination(state, contract, correlation_id, now)
            return _Outcome({"contract_id": contract_id, "state": contract.status}, 200, "contract", contract.id, contract.version)

        return self._run_command(context, "complete_due_termination", idempotency_key, {"contract_id": contract_id}, correlation_id, mutate)

    # ---- entitlements -------------------------------------------------------

    def list_customer_entitlements(
        self, context, customer_id: str, *, state_filter: str | None = None, cursor: str | None = None, limit: int = 50,
        as_of: datetime | None = None, correlation_id: str | None = None,
    ) -> ServiceResponse:
        customer_id = require_uuid(customer_id, "customer_id")
        self._authorize_customer_resource(context, customer_id, {"contract_operator"})
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        if state_filter and state_filter not in {"locked", "eligible", "active", "suspended", "expired", "revoked"}:
            raise ValidationError("state filter is not supported", field_name="state")
        correlation_id = self._correlation(correlation_id)

        def query(state: StoreState) -> ServiceResponse:
            now = self._clock()
            snapshot_at = as_of or now
            permissions: dict[tuple[str, Permission], bool] = {}

            def permitted(feature_code: str, permission: Permission) -> bool:
                key = (feature_code, permission)
                if key not in permissions:
                    permissions[key] = self._capabilities_available(context.tenant_id, (feature_code,), permission)
                return permissions[key]

            rows = []
            for (tenant, _), row in state.entitlements.items():
                if tenant != context.tenant_id or row.customer_id != customer_id or row.created_at > snapshot_at or (cursor and row.id <= cursor):
                    continue
                if context.principal_type == "customer" and not permitted(row.feature_code, CUSTOMER_DISPLAY):
                    continue
                # as_of bounds page membership, never the current authorization check.
                row = row.for_read(self._stored_contract(state, tenant, row.contract_id), now)
                if row.status in {"eligible", "active"} and not permitted(row.feature_code, SERVICE_ACTIVATION):
                    # Project the current company gate for reads. The evaluation
                    # command owns durable state transitions and outbox events.
                    row = replace(row, status="locked")
                if not state_filter or row.status == state_filter:
                    rows.append(row)
            rows.sort(key=lambda row: row.id)
            page = rows[:limit]
            self._audit(state, context, "list_customer_entitlements", "entitlement", None, None, correlation_id, "succeeded")
            return ServiceResponse({
                "items": [row.to_api(self._entitlement_actions(row, context)) for row in page],
                "next_cursor": page[-1].id if len(rows) > limit else None,
                "as_of": wire_time(snapshot_at),
                "total_estimate": len(rows),
            })

        return self.repository.atomic(query)

    def evaluate_entitlements(
        self, context, contract_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        contract_id = require_uuid(contract_id, "contract_id")
        if context.principal_type != "service" or "entitlement_service" not in context.roles:
            raise ForbiddenError("only the entitlement service identity may evaluate entitlements")
        self._body(body, {"cause_event_id", "policy_version", "evaluation_at"}, {"cause_event_id", "policy_version"})
        cause_event_id = require_uuid(body["cause_event_id"], "cause_event_id")
        policy_version = str(body["policy_version"])
        if not 1 <= len(policy_version) <= 80:
            raise ValidationError("policy_version must contain 1 to 80 characters", field_name="policy_version")
        explicit_now = self._parse_time(body["evaluation_at"], "evaluation_at") if body.get("evaluation_at") else None
        correlation_id = self._correlation(correlation_id)
        now = explicit_now or self._clock()

        def mutate(state: StoreState) -> _Outcome:
            contract = self._stored_contract(state, context.tenant_id, contract_id)
            self._cas(contract.version, expected_version)
            acceptance = state.company_acceptances[(context.tenant_id, contract.company_acceptance_id)]
            if now < acceptance.accepted_at:
                raise ValidationError(
                    "evaluation_at must not precede the company acceptance", field_name="evaluation_at", code="effective_before_acceptance",
                )
            gates_ok = self._application_gates_satisfied(context.tenant_id, contract.application_id, now)
            suitability = self.suitability.current(context.tenant_id, contract.application_id)
            services = [row for (tenant, _), row in state.contract_services.items() if tenant == context.tenant_id and row.contract_id == contract_id]
            touched_ids: list[str] = []
            snapshots: list[dict[str, Any]] = []
            priority = {"grant": 5, "revoke": 4, "suspend": 3, "expire": 2, "deny": 1, "keep": 0}
            overall = "keep"
            went_active = False
            decision_id = new_id()
            capability_decisions = {}
            for service_row in services:
                entitlement_id = state.entitlement_by_service_feature.get((context.tenant_id, service_row.id, service_row.service_code))
                entitlement = state.entitlements[(context.tenant_id, entitlement_id)]
                payment_ref = self.payment_ref(state, contract, service_row)
                target = self._compute_target(
                    entitlement, service_row, now, "terminated" if contract.termination_due(now) else contract.status,
                    payment_ref, gates_ok and suitability is not None and suitability.allows(service_row.service_code),
                )
                capability = capability_for_service_code(service_row.service_code)
                approved, approval = True, None
                if capability is not None:
                    if capability not in capability_decisions:
                        capability_decisions[capability] = self.service_capabilities.decision(
                            context.tenant_id, capability, SERVICE_ACTIVATION,
                        )
                    approved, approval = capability_decisions[capability]
                    if not approved and target in {"eligible", "active"}:
                        target = "locked"
                word = "deny" if not approved and target == "locked" else self._transition_word(entitlement.status, target, payment_ref)
                if priority[word] > priority[overall]:
                    overall = word
                if target != entitlement.status:
                    entitlement.status = target
                    if target == "suspended":
                        entitlement.restriction_codes = sorted({*entitlement.restriction_codes, CONDITION_SUSPENSION})
                    else:
                        entitlement.restriction_codes = [code for code in entitlement.restriction_codes if code != CONDITION_SUSPENSION]
                    entitlement.version += 1
                    entitlement.updated_at = now
                    if target == "active":
                        entitlement.payment_condition_ref = payment_ref
                        went_active = True
                    touched_ids.append(entitlement.id)
                    self._emit(
                        state, event_type="entitlement.changed", tenant_id=context.tenant_id, aggregate_type="entitlement",
                        aggregate_id=entitlement.id, aggregate_version=entitlement.version, correlation_id=correlation_id,
                        payload={"entitlement_id": entitlement.id, "customer_id": entitlement.customer_id, "contract_id": contract_id,
                                 "state": target, "decision_id": decision_id, "valid_until": wire_time(entitlement.valid_until)},
                        now=now, causation_id=cause_event_id,
                    )
                    if target == "expired":
                        self._emit(
                            state, event_type="contract.service_ended", tenant_id=context.tenant_id, aggregate_type="contract_service",
                            aggregate_id=service_row.id, aggregate_version=1, correlation_id=correlation_id,
                            payload={"contract_service_id": service_row.id, "contract_id": contract_id, "customer_id": contract.customer_id, "ended_at": wire_time(service_row.ends_at)},
                            now=now, causation_id=cause_event_id,
                        )
                snapshot = {
                    "gate": "service_period", "result": "pass" if target == "active" else "pending" if target in {"eligible", "locked"} else "fail",
                    "record_id": service_row.id, "record_version": service_row.version, "evaluated_at": wire_time(now),
                }
                if capability is not None:
                    snapshot["company_capability"] = {
                        "service_scope": capability, "allowed": approved,
                        "approval_id": str(approval.id) if approval else None,
                        "evidence_sha256": approval.evidence_sha256 if approval else None,
                    }
                snapshots.append(snapshot)
            if went_active and contract.status == "accepted":
                contract.status = "effective"
                contract.effective_at = now
                contract.version += 1
                contract.updated_at = now
                self._emit(
                    state, event_type="contract.effective", tenant_id=context.tenant_id, aggregate_type="contract",
                    aggregate_id=contract_id, aggregate_version=contract.version, correlation_id=correlation_id,
                    payload={"contract_id": contract_id, "customer_id": contract.customer_id, "effective_at": wire_time(now),
                             "service_starts_at": wire_time(min(row.starts_at for row in services)) if services else wire_time(now),
                             "service_ends_at": wire_time(max(row.ends_at for row in services)) if services else wire_time(now)},
                    now=now, causation_id=cause_event_id,
                )
            all_entitlement_ids = [state.entitlement_by_service_feature[(context.tenant_id, row.id, row.service_code)] for row in services]
            decision = EntitlementDecision(
                id=decision_id, tenant_id=context.tenant_id, contract_id=contract_id, decision=overall, policy_version=policy_version,
                condition_snapshots=snapshots or [{"gate": "contract_effective", "result": "pending", "record_id": contract_id, "record_version": contract.version, "evaluated_at": wire_time(now)}],
                entitlement_ids=all_entitlement_ids, decided_at=now, created_at=now,
            )
            state.entitlement_decisions[(context.tenant_id, decision.id)] = decision
            for eid in all_entitlement_ids:
                state.entitlements[(context.tenant_id, eid)].last_decision_id = decision.id
            return _Outcome(decision.to_api([]), 202, "entitlement_decision", decision.id, 1)

        return self._run_command(context, "evaluate_entitlements", idempotency_key, {"contract_id": contract_id, **body}, correlation_id, mutate)

    def payment_ref(self, state: StoreState, contract: Contract, period: ContractService) -> str | None:
        """What satisfies the payment condition of one period, or None while it is still unmet."""
        acceptance = state.company_acceptances[(contract.tenant_id, contract.company_acceptance_id)]
        version = acceptance.payment_condition_version
        if not self.payments.required(contract.tenant_id, version):
            return f"not-required:{version}"
        if period.predecessor_service_id is None:
            return self.payments.condition_ref(contract.tenant_id, contract.application_id)
        return self.payments.period_ref(contract.tenant_id, period.id)

    def suspend_entitlement(
        self, context, entitlement_id: str, body: dict[str, Any], *, expected_version: int | None, idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        entitlement_id = require_uuid(entitlement_id, "entitlement_id")
        self._authorize_staff(context, {"contract_supervisor"})
        self._body(body, {"reason_code", "evidence_ref", "until", "customer_notice_template_version"}, {"reason_code", "evidence_ref"})
        reason_code = str(body["reason_code"])
        if not 1 <= len(reason_code) <= 80:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        if reason_code == CONDITION_SUSPENSION:
            raise ValidationError("reason_code is reserved for automatic suspensions", field_name="reason_code")
        evidence_ref = require_uuid(body["evidence_ref"], "evidence_ref")
        if not self.evidence.exists(context.tenant_id, evidence_ref):
            raise ValidationError("suspension evidence does not exist", code="evidence_not_found", field_name="evidence_ref")
        until = self._parse_time(body["until"], "until") if body.get("until") else None
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            entitlement = self._stored_entitlement(state, context.tenant_id, entitlement_id)
            self._cas(entitlement.version, expected_version)
            contract = self._stored_contract(state, context.tenant_id, entitlement.contract_id)
            if entitlement.for_read(contract, now).status in {"expired", "revoked"}:
                raise ConflictError("a terminal entitlement cannot be suspended", code="entitlement_terminal")
            if entitlement.status == "suspended" and reason_code in entitlement.restriction_codes:
                return _Outcome(entitlement.to_api(self._entitlement_actions(entitlement, context)), 200, "entitlement", entitlement.id, entitlement.version)
            entitlement.status = "suspended"
            entitlement.restriction_codes = sorted(set(entitlement.restriction_codes) | {reason_code})
            entitlement.version += 1
            entitlement.updated_at = now
            decision = EntitlementDecision(
                id=new_id(), tenant_id=context.tenant_id, contract_id=entitlement.contract_id, decision="suspend",
                policy_version="manual_supervisor_action", condition_snapshots=[{
                    "gate": "service_period", "result": "fail", "record_id": evidence_ref, "record_version": 1, "evaluated_at": wire_time(now),
                }],
                entitlement_ids=[entitlement.id], decided_at=now, created_at=now,
            )
            state.entitlement_decisions[(context.tenant_id, decision.id)] = decision
            entitlement.last_decision_id = decision.id
            self._emit(
                state, event_type="entitlement.changed", tenant_id=context.tenant_id, aggregate_type="entitlement",
                aggregate_id=entitlement.id, aggregate_version=entitlement.version, correlation_id=correlation_id,
                payload={"entitlement_id": entitlement.id, "customer_id": entitlement.customer_id, "contract_id": entitlement.contract_id,
                         "state": "suspended", "decision_id": decision.id, "valid_until": wire_time(until or entitlement.valid_until)},
                now=now,
            )
            return _Outcome(entitlement.to_api(self._entitlement_actions(entitlement, context)), 200, "entitlement", entitlement.id, entitlement.version)

        return self._run_command(context, "suspend_entitlement", idempotency_key, {"entitlement_id": entitlement_id, **body}, correlation_id, mutate)

    # ---- command transaction helpers ---------------------------------------

    def _existing_receipt(self, context, operation: str, key: str) -> IdempotencyReceipt | None:
        receipt_key = (context.tenant_id, context.actor_id, operation, key)
        return self.repository.read(lambda state: state.idempotency.get(receipt_key))

    def _run_command(self, context, operation: str, key: str, request: dict[str, Any], correlation_id: str, mutate: Callable[[StoreState], _Outcome]) -> ServiceResponse:
        if not _KEY_RE.fullmatch(key):
            raise ValidationError("Idempotency-Key must match the published contract", field_name="Idempotency-Key")
        fingerprint = canonical_hash(request)
        receipt_key = (context.tenant_id, context.actor_id, operation, key)

        def transaction(state: StoreState) -> tuple[_Outcome, bool]:
            receipt = state.idempotency.get(receipt_key)
            if receipt:
                if receipt.request_sha256 != fingerprint:
                    raise ConflictError("Idempotency-Key was already used with a different payload", code="idempotency_conflict")
                return _Outcome(receipt.response_value, receipt.response_status, "replay", None,
                                receipt.aggregate_version if operation in {"record_renewal_instruction", "transfer_company_acceptance"} else None,
                                receipt.error), True
            outcome = mutate(state)
            self._audit(state, context, operation, outcome.aggregate_type, outcome.aggregate_id, outcome.aggregate_version, correlation_id,
                        outcome.error.code if outcome.error else "succeeded", outcome.error.code if outcome.error else None)
            state.idempotency[receipt_key] = IdempotencyReceipt(
                tenant_id=context.tenant_id, actor_id=context.actor_id, operation=operation, key=key, request_sha256=fingerprint,
                response_status=outcome.status, response_value=outcome.value, error=outcome.error, completed_at=self._clock(),
                aggregate_version=outcome.aggregate_version,
            )
            return outcome, False

        try:
            outcome, replayed = self.repository.atomic(transaction)
        except DomainError as exc:
            self._audit_failure(context, operation, correlation_id, exc.code)
            raise
        if outcome.error:
            raise outcome.error
        etag = self._etag(outcome.aggregate_version) if outcome.aggregate_version else None
        return ServiceResponse(outcome.value, outcome.status, etag, replayed)

    def _emit(self, state: StoreState, *, event_type: str, tenant_id: str, aggregate_type: str, aggregate_id: str, aggregate_version: int,
              correlation_id: str, payload: dict[str, Any], now: datetime, causation_id: str | None = None,
              idempotency_key: str | None = None) -> None:
        sequence = 1 + max(
            (event.sequence_no for (tenant, _), event in state.outbox.items()
             if tenant == tenant_id and event.aggregate_type == aggregate_type and event.aggregate_id == aggregate_id),
            default=0,
        )
        # core.outbox keys are unique per tenant and producer. A request key
        # can recur across actors/operations and may already be 128 characters.
        if idempotency_key is None:
            idempotency_key = f"m02:{aggregate_type}:{aggregate_id}:{sequence}"
        event = OutboxEvent(
            event_id=new_id(), event_type=event_type, tenant_id=tenant_id, aggregate_type=aggregate_type, aggregate_id=aggregate_id,
            aggregate_version=aggregate_version, sequence_no=sequence, correlation_id=correlation_id, causation_id=causation_id,
            idempotency_key=idempotency_key, classification="customer_confidential", payload=payload, occurred_at=now, emitted_at=now,
        )
        state.outbox[(tenant_id, event.event_id)] = event

    # ---- audit --------------------------------------------------------------

    def _audit(
        self, state: StoreState, context, action: str, aggregate_type: str, aggregate_id: str | None,
        aggregate_version: int | None, correlation_id: str, result: str, reason_code: str | None = None,
    ) -> None:
        state.audit_events.append(
            AuditEvent(
                id=new_id(), tenant_id=context.tenant_id, actor_id=context.actor_id, purpose=context.purpose,
                action=f"m02.{action}", aggregate_type=aggregate_type, aggregate_id=aggregate_id,
                aggregate_version=aggregate_version, correlation_id=correlation_id, result=result,
                reason_code=reason_code, recorded_at=self._clock(),
            )
        )

    def _audit_failure(self, context, action: str, correlation_id: str | None, reason_code: str, aggregate_id: str | None = None) -> None:
        correlation = self._correlation(correlation_id)

        def record(state: StoreState) -> None:
            self._audit(state, context, action, "security" if aggregate_id is None else "contract", aggregate_id, None, correlation, "rejected", reason_code)

        self.repository.atomic(record)

    # ---- authorization and mapping helpers ---------------------------------

    def _authorize_staff(self, context, roles: set[str]) -> None:
        if context.principal_type == "staff" and context.roles & roles:
            return
        raise ForbiddenError("staff role is not allowed for this operation")

    def _authorize_customer_resource(self, context, customer_id: str, staff_roles: set[str]) -> None:
        if context.principal_type == "customer":
            if context.customer_id == customer_id:
                return
            raise NotFoundError("resource was not found")
        if context.principal_type == "staff" and context.roles & staff_roles:
            return
        if context.principal_type == "service" and "m02:*" in context.scopes:
            return
        raise ForbiddenError("actor cannot access this resource")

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
    def _validate_documents(documents: Any) -> list[dict[str, Any]]:
        if not isinstance(documents, list) or not 1 <= len(documents) <= 20:
            raise ValidationError("documents must contain 1 to 20 items", field_name="documents")
        required = {"asset_id", "sha256", "media_type", "classification", "scan_status"}
        cleaned = []
        for index, doc in enumerate(documents):
            if not isinstance(doc, dict) or set(doc) != required:
                raise ValidationError("document references must match the published shape", field_name=f"documents.{index}")
            require_uuid(doc["asset_id"], f"documents.{index}.asset_id")
            require_sha256(doc["sha256"], f"documents.{index}.sha256")
            if doc["media_type"] not in _MEDIA_TYPES:
                raise ValidationError("media_type is not supported", field_name=f"documents.{index}.media_type")
            if doc["classification"] not in _DOC_CLASSIFICATIONS:
                raise ValidationError("classification is not supported", field_name=f"documents.{index}.classification")
            if doc["scan_status"] != "clean":
                raise ValidationError("documents must be scanned clean before packaging", code="document_not_clean", field_name=f"documents.{index}.scan_status")
            cleaned.append(doc)
        return cleaned

    @staticmethod
    def _validate_service_selections(selections: Any) -> None:
        if not isinstance(selections, list) or not 1 <= len(selections) <= 10:
            raise ValidationError("service_selections must contain 1 to 10 items", field_name="service_selections")
        required = {"service_code", "offer_version", "quantity", "billing_interval", "quoted_price", "tax_mapping_version"}
        for index, item in enumerate(selections):
            if not isinstance(item, dict) or set(item) != required:
                raise ValidationError("service selections must match the published shape", field_name=f"service_selections.{index}")
            if item["billing_interval"] not in {"month", "year", "one_time"}:
                raise ValidationError("billing_interval is not supported", field_name=f"service_selections.{index}.billing_interval")
            if type(item["quantity"]) is not int or not 1 <= item["quantity"] <= 100:
                raise ValidationError("quantity must be between 1 and 100", field_name=f"service_selections.{index}.quantity")
            price = item["quoted_price"]
            if not isinstance(price, dict) or set(price) != {"currency", "amount"}:
                raise ValidationError("quoted_price must contain currency and amount", field_name=f"service_selections.{index}.quoted_price")
            if not re.fullmatch(r"[A-Z]{3}", str(price["currency"])) or not re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]{1,6})?", str(price["amount"])):
                raise ValidationError("quoted_price has an invalid currency or decimal amount", field_name=f"service_selections.{index}.quoted_price")

    @staticmethod
    def _currency(selections: tuple[dict[str, Any], ...] | list[dict[str, Any]]) -> str:
        return str(selections[0]["quoted_price"]["currency"]) if selections else "TWD"

    @staticmethod
    def _billing_period_end(starts_at: datetime, billing_interval: str) -> datetime:
        if billing_interval == "year":
            return starts_at + timedelta(days=365)
        if billing_interval == "month":
            return starts_at + timedelta(days=30)
        return starts_at + timedelta(days=1)

    @staticmethod
    def _suitability_refusal(suitability: SuitabilityStatus | None, application: ApplicationSnapshot) -> str:
        """Name the services behind the refusal. Unassessed or due services are not reported as denied."""
        def sold(codes) -> str:
            return ", ".join(
                row["service_code"] for row in application.service_selections
                if row["service_code"].strip().lower() in (codes or ())
            )

        parts = [] if suitability is None else [
            f"{reason}: {names}" for reason, names in (
                ("not suitable", sold(suitability.denied_services)),
                ("not assessed", sold(suitability.unassessed_services)),
                ("reassessment due", sold(suitability.reassessment_due_services)),
            ) if names
        ]
        return "suitability assessment is not satisfied" + (f" ({'; '.join(parts)})" if parts else "")

    def _gates_satisfied(self, tenant_id: str, application_id: str, now: datetime) -> bool:
        """Whether the whole application may be served: no service it sells is denied."""
        suitability = self.suitability.current(tenant_id, application_id)
        return (suitability is not None and suitability.state in {"suitable", "conditional"}
                and self._application_gates_satisfied(tenant_id, application_id, now))

    def _application_gates_satisfied(self, tenant_id: str, application_id: str, now: datetime) -> bool:
        """Re-read KYC/AML live; a cached event projection is never trusted here. Suitability is per service."""
        kyc = self.kyc.current(tenant_id, application_id)
        if kyc is None or kyc.decision != "approved":
            return False
        clearance = self.clearance.current(tenant_id, application_id)
        if clearance is None or clearance.decision != "approved":
            return False
        if clearance.expires_at and clearance.expires_at <= now:
            return False
        return True

    @staticmethod
    def _compute_target(
        entitlement: Entitlement, service: ContractService, now: datetime, contract_status: str, payment_ref: str | None, gates_ok: bool,
    ) -> str:
        if entitlement.status in {"revoked", "expired"}:
            return entitlement.status
        if contract_status == "terminated":
            return "revoked"
        if now >= service.ends_at:
            return "expired"
        if entitlement.held or not gates_ok:
            return "suspended"
        if now < service.starts_at:
            return "eligible" if contract_status in {"accepted", "effective"} else "locked"
        if contract_status not in {"accepted", "effective"}:
            return entitlement.status
        if payment_ref is None:
            return "eligible"
        return "active"

    @staticmethod
    def _transition_word(old: str, new: str, payment_ref: str | None) -> str:
        if new == old:
            if new == "suspended":
                return "deny"
            if new in {"locked", "eligible"} and payment_ref is None:
                return "deny"
            return "keep"
        if new == "active":
            return "grant"
        if new == "revoked":
            return "revoke"
        if new == "suspended":
            return "suspend"
        if new == "expired":
            return "expire"
        return "keep"

    @staticmethod
    def _cas(current: int, expected: int | None) -> None:
        if expected is None:
            raise PreconditionRequiredError("If-Match is required")
        if current != expected:
            raise StaleVersionError("resource version has changed", current_version=current)

    def _terms_time(self, value: str, field_name: str) -> datetime:
        if not isinstance(value, str) or not _TERMS_TIME.fullmatch(value):
            raise ValidationError("請核對原件日期、時間與時區，小數秒最多六位。", field_name=field_name)
        return self._parse_time(value, field_name)

    @staticmethod
    def _parse_time(value: str, field_name: str) -> datetime:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError
            return parsed.astimezone(timezone.utc)
        except (ValueError, AttributeError, OverflowError) as exc:
            raise ValidationError(f"{field_name} must be an RFC3339 timestamp", field_name=field_name) from exc

    @staticmethod
    def _correlation(value: str | None) -> str:
        return require_uuid(value, "X-Correlation-Id") if value else new_id()

    @staticmethod
    def _etag(version: int) -> str:
        return f'"{version}"'

    @staticmethod
    def _receipt(event_id: str, status: str, correlation_id: str) -> dict[str, Any]:
        return {"receipt_id": new_id(), "event_id": event_id, "status": status, "received_at": wire_time(utc_now()), "correlation_id": correlation_id}

    def _find_package(self, tenant_id: str, package_version_id: str) -> PackageVersion | None:
        return self.repository.read(lambda state: state.packages.get((tenant_id, package_version_id)))

    def _stored_package(self, state: StoreState, tenant_id: str, package_version_id: str) -> PackageVersion:
        package = state.packages.get((tenant_id, package_version_id))
        if not package:
            raise NotFoundError("contract package was not found")
        return package

    def _stored_contract(self, state: StoreState, tenant_id: str, contract_id: str) -> Contract:
        contract = state.contracts.get((tenant_id, contract_id))
        if not contract:
            raise NotFoundError("contract was not found")
        return contract

    def _stored_entitlement(self, state: StoreState, tenant_id: str, entitlement_id: str) -> Entitlement:
        entitlement = state.entitlements.get((tenant_id, entitlement_id))
        if not entitlement:
            raise NotFoundError("entitlement was not found")
        return entitlement

    def _package_outcome(self, package: PackageVersion, context, status: int) -> _Outcome:
        return _Outcome(package.to_api(self._package_actions(package, context)), status, "contract_package", package.id, package.version)

    def _package_actions(self, package: PackageVersion, context) -> list[str]:
        if package.state == "draft" and context.principal_type == "staff" and "compliance_reviewer" in context.roles and context.actor_id != package.proposed_by:
            return ["approve_contract_package"]
        if package.state == "approved" and (
            context.principal_type == "customer"
            or (context.principal_type == "staff" and "contract_operator" in context.roles)
        ):
            return ["create_customer_signature"]
        return []

    def _contract_actions(self, contract: Contract, context) -> list[str]:
        if contract.status in {"terminated", "expired"} or contract.termination_effective_at is not None:
            return []
        actions = []
        if context.principal_type == "staff" and "contract_operator" in context.roles:
            actions.extend(["create_contract_amendment", "terminate_contract"])
        elif context.principal_type == "customer" and context.customer_id == contract.customer_id:
            actions.append("create_contract_amendment")
        return sorted(actions)

    def _entitlement_actions(self, entitlement: Entitlement, context) -> list[str]:
        if entitlement.status in {"active", "eligible"} and context.principal_type == "staff" and "contract_supervisor" in context.roles:
            return ["suspend_entitlement"]
        return []
