from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any, Callable
from uuid import UUID, uuid4


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def wire_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def canonical_hash(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return sha256(encoded.encode("utf-8")).hexdigest()


def new_id() -> str:
    return str(uuid4())


def require_uuid(value: str, field_name: str) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValidationError(f"{field_name} must be a UUID", field_name=field_name) from exc


@dataclass(frozen=True)
class ActorContext:
    tenant_id: str
    actor_id: str
    roles: frozenset[str]
    scopes: frozenset[str] = frozenset()
    principal_type: str = "staff"
    customer_id: str | None = None
    purpose: str = "operations"

    def __post_init__(self) -> None:
        require_uuid(self.tenant_id, "tenant_id")
        require_uuid(self.actor_id, "actor_id")
        if self.customer_id is not None:
            require_uuid(self.customer_id, "customer_id")
        if self.principal_type not in {"customer", "staff", "service"}:
            raise ValidationError("unsupported principal_type", field_name="principal_type")


class DomainError(Exception):
    status = 422
    code = "domain_error"
    retryable = False

    def __init__(
        self,
        detail: str,
        *,
        code: str | None = None,
        current_version: int | None = None,
        field_name: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.code = code or self.code
        self.current_version = current_version
        self.field_name = field_name


class ValidationError(DomainError):
    status = 422
    code = "validation_failed"


class UnauthorizedError(DomainError):
    status = 401
    code = "authentication_required"


class ForbiddenError(DomainError):
    status = 403
    code = "forbidden"


class NotFoundError(DomainError):
    status = 404
    code = "resource_not_found"


class ConflictError(DomainError):
    status = 409
    code = "conflict"


class StaleVersionError(DomainError):
    status = 412
    code = "stale_version"


class PreconditionRequiredError(DomainError):
    status = 428
    code = "precondition_required"


class DependencyUnavailableError(DomainError):
    status = 503
    code = "dependency_unavailable"
    retryable = True


@dataclass
class Customer:
    id: str
    tenant_id: str
    version: int
    created_at: datetime
    updated_at: datetime
    status: str
    display_name: str
    masked_email: str | None = None
    masked_phone: str | None = None
    maintenance_owner_id: str | None = None
    original_marketing_attribution_id: str | None = None
    original_marketing_source_ref: str | None = None
    merged_into_customer_id: str | None = None
    preferred_locale: str = "zh-TW"
    contact_lookup_hmacs: set[str] = field(default_factory=set)
    acquisition_touches: list[str] = field(default_factory=list)

    def to_api(self, allowed_actions: list[str]) -> dict[str, Any]:
        status = "blocked" if self.status == "restricted" else self.status
        return {
            "id": self.id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "created_at": wire_time(self.created_at),
            "updated_at": wire_time(self.updated_at),
            "allowed_actions": allowed_actions,
            "status": status,
            "display_name": self.display_name,
            "masked_email": self.masked_email,
            "masked_phone": self.masked_phone,
            "maintenance_owner_id": self.maintenance_owner_id,
            "original_marketing_attribution_id": self.original_marketing_attribution_id,
            "merged_into_customer_id": self.merged_into_customer_id,
        }


@dataclass
class ExternalIdentity:
    id: str
    tenant_id: str
    customer_id: str
    provider: str
    subject_hash: str
    verified_at: datetime
    proof_ref: str
    version: int = 1
    status: str = "verified"
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def to_api(self, allowed_actions: list[str]) -> dict[str, Any]:
        return {
            "id": self.id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "created_at": wire_time(self.created_at),
            "updated_at": wire_time(self.updated_at),
            "allowed_actions": allowed_actions,
            "customer_id": self.customer_id,
            "provider": self.provider,
            "subject_hash": self.subject_hash,
            "verified_at": wire_time(self.verified_at),
            "status": self.status,
        }


@dataclass
class Application:
    id: str
    tenant_id: str
    customer_id: str
    package_version_id: str
    service_selections: list[dict[str, Any]]
    intent: str
    preceding_contract_id: str | None
    original_acquisition_touch_ref: str | None
    version: int = 1
    state: str = "draft"
    customer_signed_at: datetime | None = None
    company_accepted_at: datetime | None = None
    customer_signature_id: str | None = None
    kyc_submission_id: str | None = None
    suitability_assessment_id: str | None = None
    business_clearance_id: str | None = None
    kyc_status: str = "not_started"
    suitability_status: str = "pending"
    business_clearance: str = "pending"
    payment_status: str = "not_required"
    contract_id: str | None = None
    withdrawal_reason_code: str | None = None
    withdrawal_note: str | None = None
    withdrawn_at: datetime | None = None
    acquisition_touches: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def to_api(self, allowed_actions: list[str]) -> dict[str, Any]:
        return {
            "id": self.id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "created_at": wire_time(self.created_at),
            "updated_at": wire_time(self.updated_at),
            "allowed_actions": allowed_actions,
            "customer_id": self.customer_id,
            "package_version_id": self.package_version_id,
            "state": self.state,
            "customer_signed_at": wire_time(self.customer_signed_at) if self.customer_signed_at else None,
            "company_accepted_at": wire_time(self.company_accepted_at) if self.company_accepted_at else None,
            "customer_signature_id": self.customer_signature_id,
            "kyc_submission_id": self.kyc_submission_id,
            "suitability_assessment_id": self.suitability_assessment_id,
            "business_clearance_id": self.business_clearance_id,
            "kyc_status": self.kyc_status,
            "suitability_status": self.suitability_status,
            "business_clearance": self.business_clearance,
            "payment_status": self.payment_status,
            "contract_id": self.contract_id,
            "withdrawn_at": wire_time(self.withdrawn_at) if self.withdrawn_at else None,
            "withdrawal_reason_code": self.withdrawal_reason_code,
            "withdrawal_note": self.withdrawal_note,
        }


@dataclass
class Consent:
    id: str
    tenant_id: str
    customer_id: str
    purpose: str
    document_version: str
    document_sha256: str
    granted: bool
    evidence_asset_id: str
    recorded_at: datetime
    channel: str
    version: int = 1
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def to_api(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "created_at": wire_time(self.created_at),
            "updated_at": wire_time(self.updated_at),
            "allowed_actions": [],
            "customer_id": self.customer_id,
            "purpose": self.purpose,
            "document_version": self.document_version,
            "document_sha256": self.document_sha256,
            "granted": self.granted,
            "recorded_at": wire_time(self.recorded_at),
            "evidence_asset_id": self.evidence_asset_id,
        }


@dataclass(frozen=True)
class RegistrationAttachment:
    """A versioned attachment reference received from LegendFlow.

    The platform retains metadata and the evidence reference, never a mutable
    copy of the customer-supplied document.  ``readable`` is the result of the
    isolated-object-store access check performed by the adapter, not a claim
    inferred from a filename.

    ``source_readable`` keeps what the website reported about its own file, so a
    copy that never arrived here is not mistaken for a file the customer must
    replace.
    """

    asset_id: str
    attachment_version: int
    sha256: str
    media_type: str
    readable: bool
    source_readable: bool = True
    size_bytes: int | None = None

    def to_api(self) -> dict[str, Any]:
        data = {
            "asset_id": self.asset_id,
            "attachment_version": self.attachment_version,
            "sha256": self.sha256,
            "media_type": self.media_type,
            "state": "readable" if self.readable else "unreadable",
        }
        # LegendFlow versions sent before the size was published do not declare one.
        if self.size_bytes is not None:
            data["size_bytes"] = self.size_bytes
        return data

    def declared(self) -> dict[str, Any]:
        """Only what the website sent. The local check result can change without a new version."""
        return {**self.to_api(), "state": "readable" if self.source_readable else "unreadable"}


@dataclass(frozen=True)
class RegistrationConsentVersion:
    """Immutable LegendFlow authorization evidence associated with a replay."""

    purpose: str
    document_version: str
    document_sha256: str
    granted: bool
    evidence_asset_id: str

    def to_api(self) -> dict[str, Any]:
        return {
            "purpose": self.purpose,
            "document_version": self.document_version,
            "document_sha256": self.document_sha256,
            "granted": self.granted,
            "evidence_asset_id": self.evidence_asset_id,
        }


@dataclass
class LegendFlowRegistration:
    """Append-only provider replay state for a customer registration version.

    ``answer_snapshot_asset_id`` points at the original customer-authored
    version.  A correction request can never replace it; it only asks the
    website to submit a subsequent source version.
    """

    id: str
    tenant_id: str
    customer_id: str
    event_id: str
    event_version: int
    submission_state: str
    status: str
    occurred_at: datetime
    source_reason_code: str | None = None
    answers_version: str | None = None
    answer_snapshot_asset_id: str | None = None
    answer_sha256: str | None = None
    attachments: list[RegistrationAttachment] = field(default_factory=list)
    consent_versions: list[RegistrationConsentVersion] = field(default_factory=list)
    inconsistency_codes: list[str] = field(default_factory=list)
    version: int = 1
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def to_api(
        self,
        allowed_actions: list[str] | None = None,
        duplicate_review_case_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "id": self.id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "created_at": wire_time(self.created_at),
            "updated_at": wire_time(self.updated_at),
            "allowed_actions": allowed_actions or [],
            "customer_id": self.customer_id,
            "event_id": self.event_id,
            "event_version": self.event_version,
            "submission_state": self.submission_state,
            "state": self.status,
            "occurred_at": wire_time(self.occurred_at),
            "reason_code": self.source_reason_code,
            "answers_version": self.answers_version,
            "answer_snapshot_asset_id": self.answer_snapshot_asset_id,
            "answer_sha256": self.answer_sha256,
            "attachments": [row.to_api() for row in self.attachments],
            "consents": [row.to_api() for row in self.consent_versions],
            "inconsistency_codes": list(self.inconsistency_codes),
            "duplicate_review_case_ids": duplicate_review_case_ids or [],
        }


@dataclass
class RegistrationCorrectionRequest:
    id: str
    tenant_id: str
    registration_id: str
    customer_id: str
    original_answers_version: str | None
    requested_fields: list[str]
    reason_code: str
    requested_by: str
    status: str = "queued"
    provider_reference: str | None = None
    version: int = 1
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    # Independent of the request's own worker-updated version and the
    # questionnaire label, which may be reused by later registrations.
    original_registration_version: int | None = None
    # A clearer instruction for the same open case. The original stays as it was sent.
    supplements_request_id: str | None = None
    # Never part of the notification job.
    internal_note: str | None = None
    # ``status`` only describes the notification. The case is open until this is set.
    resolution: str | None = None
    resolution_ref: str | None = None
    resolved_by: str | None = None
    resolved_at: datetime | None = None

    def to_api(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "created_at": wire_time(self.created_at),
            "updated_at": wire_time(self.updated_at),
            "allowed_actions": [],
            "registration_id": self.registration_id,
            "customer_id": self.customer_id,
            "original_answers_version": self.original_answers_version,
            "requested_fields": list(self.requested_fields),
            "reason_code": self.reason_code,
            "state": self.status,
            "provider_reference": self.provider_reference,
            "supplements_request_id": self.supplements_request_id,
            "resolution": self.resolution,
            "resolved_at": wire_time(self.resolved_at) if self.resolved_at else None,
        }


@dataclass(frozen=True)
class RegistrationReview:
    """One person's conclusion on one received version. It never moves to a later version."""

    id: str
    tenant_id: str
    registration_id: str
    registration_version: int
    reviewer_id: str
    conclusion: str
    item_codes: list[str]
    reason_code: str | None
    ruleset_version: str
    created_at: datetime

    def to_api(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "registration_id": self.registration_id,
            "registration_version": self.registration_version,
            "reviewer_id": self.reviewer_id,
            "conclusion": self.conclusion,
            "item_codes": list(self.item_codes),
            "reason_code": self.reason_code,
            "ruleset_version": self.ruleset_version,
            "reviewed_at": wire_time(self.created_at),
        }


@dataclass(frozen=True)
class CompanyReturn:
    """A company decision that sent an application back because of the customer's own data.

    The decision stays in M02. This keeps which application and items it named, so the question
    outlives the application. ``registration_version`` is the version the decision was made on.
    """

    decision_id: str
    tenant_id: str
    application_id: str
    customer_id: str
    item_codes: list[str]
    decided_at: datetime
    # None when the website had sent nothing for this person yet.
    registration_id: str | None
    registration_version: int | None
    # The request that asks the customer. None while nobody is asked, and then held_reason says why.
    correction_request_id: str | None
    held_reason: str | None
    recorded_by: str
    created_at: datetime

    def to_api(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "application_id": self.application_id,
            "item_codes": list(self.item_codes),
            "decided_at": wire_time(self.decided_at),
            "registration_id": self.registration_id,
            "registration_version": self.registration_version,
            "correction_request_id": self.correction_request_id,
            "held_reason": self.held_reason,
        }


@dataclass(frozen=True)
class RegistrationCheck:
    """A later automatic check of a received version. The received version itself is not rewritten."""

    id: str
    tenant_id: str
    registration_id: str
    registration_version: int
    status: str
    inconsistency_codes: list[str]
    unreadable_asset_ids: list[str]
    requested_by: str
    created_at: datetime

    def to_api(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "registration_version": self.registration_version,
            "state": self.status,
            "inconsistency_codes": list(self.inconsistency_codes),
            "checked_at": wire_time(self.created_at),
        }


@dataclass(frozen=True)
class RegistrationConflict:
    """What the website sent under an event or version that already had other content."""

    id: str
    tenant_id: str
    registration_id: str
    # The kept version it contradicts. None when it only differs from a late notification that was not kept.
    kept_version: int | None
    event_id: str
    event_version: int
    code: str
    request_sha256: str
    answers_version: str | None
    answer_snapshot_asset_id: str | None
    answer_sha256: str | None
    created_at: datetime

    def to_api(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kept_version": self.kept_version,
            "event_id": self.event_id,
            "event_version": self.event_version,
            "code": self.code,
            "answers_version": self.answers_version,
            "answer_snapshot_asset_id": self.answer_snapshot_asset_id,
            "answer_sha256": self.answer_sha256,
            "received_at": wire_time(self.created_at),
        }


@dataclass
class SyncInvestigation:
    """Technical work on one received version. It cites the source event and never carries answers."""

    id: str
    tenant_id: str
    registration_id: str
    registration_version: int
    source_event_id: str
    asset_ids: list[str]
    reason_code: str
    requested_by: str
    status: str = "open"
    resolution_reason: str | None = None
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    version: int = 1
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def to_api(self, allowed_actions: list[str]) -> dict[str, Any]:
        return {
            "id": self.id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "created_at": wire_time(self.created_at),
            "updated_at": wire_time(self.updated_at),
            "allowed_actions": allowed_actions,
            "registration_id": self.registration_id,
            "registration_version": self.registration_version,
            "source_event_id": self.source_event_id,
            "asset_ids": list(self.asset_ids),
            "reason_code": self.reason_code,
            "requested_by": self.requested_by,
            "state": self.status,
            "resolution_reason": self.resolution_reason,
            "resolved_by": self.resolved_by,
            "resolved_at": wire_time(self.resolved_at) if self.resolved_at else None,
        }


# Nothing can be accepted on these any more, so a later change of the website data does not reach them.
CLOSED_APPLICATIONS = {"accepted", "rejected", "withdrawn"}
# M01 opened this case itself because two accounts share a phone or an email.
CONTACT_MATCH = "verified_contact_match_requires_review"
# Stored reason of a review that asked for more evidence. Proposers cannot use this prefix.
EVIDENCE_REQUESTED = "request_changes:"


@dataclass(frozen=True)
class MergeEvidencePolicy:
    """Account assertions can identify a single account, never a pair of customers."""

    linked_proofs: frozenset[str]
    issued_for_account: Callable[[str], bool]

    def require_available_link(self, proof_ref: str, *, subject_linked: bool) -> None:
        # A fresh account assertion may establish a new link, but cannot transfer
        # an existing subject or reuse another account's recorded proof.
        if subject_linked or proof_ref in self.linked_proofs:
            raise ConflictError("external subject is already linked", code="identity_link_conflict")

    def accepts(self, assets: list[str]) -> bool:
        # Reject the entire submission, including mixed lists. A new assertion for an
        # existing subject may never have been saved as an external_identity.
        return self.linked_proofs.isdisjoint(assets) and all(
            self.issued_for_account(asset) is False for asset in assets
        )

    def validate(self, assets: list[str]) -> None:
        if not self.accepts(assets):
            raise ValidationError(
                "帳號註冊時的驗證紀錄只能說明該帳號，不能作為本人驗證依據",
                code="sign_up_proof_not_evidence", field_name="evidence_asset_ids",
            )


@dataclass(frozen=True)
class MergeStatement:
    """What one person said about a proposed pair, with the evidence they gave. It is never rewritten."""

    role: str  # proposal or review
    actor_id: str
    reason_code: str
    note: str | None
    evidence_asset_ids: list[str]
    created_at: datetime

    def to_api(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "actor_id": self.actor_id,
            "reason_code": self.reason_code,
            "note": self.note,
            "evidence_asset_ids": list(self.evidence_asset_ids),
            "recorded_at": wire_time(self.created_at),
        }


@dataclass
class MergeCase:
    id: str
    tenant_id: str
    source_customer_id: str
    target_customer_id: str
    proposer_id: str
    evidence_asset_ids: list[str]
    reason_code: str
    version: int = 1
    status: str = "proposed"
    reviewer_id: str | None = None
    reviewer_evidence_asset_ids: list[str] = field(default_factory=list)
    statements: list[MergeStatement] = field(default_factory=list)
    decided_at: datetime | None = None
    executed_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    @property
    def evidence_requested(self) -> bool:
        """The review ended by asking for identity evidence, so the pair has no conclusion yet."""
        return self.status == "rejected" and self.reason_code.startswith(EVIDENCE_REQUESTED)

    @property
    def makers(self) -> set[str]:
        """Everyone who submitted evidence for the proposal, not only the first proposer."""
        return {self.proposer_id, *(row.actor_id for row in self.statements if row.role == "proposal")}

    def proposal_evidence(self, policy: MergeEvidencePolicy) -> set[str]:
        # Recheck old statements too. Earlier link conflicts wrote a proposal containing
        # just an account proof. Changing the reason or adding a review must never qualify it.
        return {asset for row in self.statements if row.role == "proposal" and policy.accepts(row.evidence_asset_ids)
                for asset in row.evidence_asset_ids}

    def identity_evidence_required(self, policy: MergeEvidencePolicy) -> bool:
        return not self.proposal_evidence(policy)

    @property
    def api_status(self) -> str:
        if self.evidence_requested:
            return "evidence_requested"
        return "applied" if self.status == "executed" else self.status

    def to_api(self, allowed_actions: list[str]) -> dict[str, Any]:
        return {
            "id": self.id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "created_at": wire_time(self.created_at),
            "updated_at": wire_time(self.updated_at),
            "allowed_actions": allowed_actions,
            "source_customer_id": self.source_customer_id,
            "target_customer_id": self.target_customer_id,
            "status": self.api_status,
            "proposer_id": self.proposer_id,
            "reviewer_id": self.reviewer_id,
        }


@dataclass
class AuditEvent:
    id: str
    tenant_id: str
    actor_id: str
    purpose: str
    action: str
    aggregate_type: str
    aggregate_id: str | None
    aggregate_version: int | None
    correlation_id: str
    result: str
    reason_code: str | None
    recorded_at: datetime = field(default_factory=utc_now)


@dataclass
class OutboxEvent:
    event_id: str
    event_type: str
    tenant_id: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    sequence_no: int
    correlation_id: str
    causation_id: str | None
    idempotency_key: str
    classification: str
    payload: dict[str, Any]
    occurred_at: datetime
    emitted_at: datetime
    status: str = "pending"
    attempt_count: int = 0
    lease_owner: str | None = None
    lease_until: datetime | None = None
    next_attempt_at: datetime | None = None
    last_error_code: str | None = None

    @property
    def payload_sha256(self) -> str:
        return canonical_hash(self.payload)

    def envelope(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "schema_version": "1.0.0",
            "tenant_id": self.tenant_id,
            "producer": "M01",
            "aggregate_type": self.aggregate_type,
            "aggregate_id": self.aggregate_id,
            "aggregate_version": self.aggregate_version,
            "sequence_no": self.sequence_no,
            "occurred_at": wire_time(self.occurred_at),
            "emitted_at": wire_time(self.emitted_at),
            "correlation_id": self.correlation_id,
            "causation_id": self.causation_id,
            "idempotency_key": self.idempotency_key,
            "classification": self.classification,
            "payload_sha256": self.payload_sha256,
            "payload": self.payload,
        }


@dataclass
class InboxReceipt:
    tenant_id: str
    consumer: str
    producer: str
    event_id: str
    event_type: str
    payload_sha256: str
    aggregate_id: str
    aggregate_version: int
    sequence_no: int
    status: str
    result_code: str
    applied_at: datetime | None


@dataclass
class IdempotencyReceipt:
    tenant_id: str
    actor_id: str
    operation: str
    key: str
    request_sha256: str
    response_status: int
    response_value: Any
    error: DomainError | None
    completed_at: datetime


@dataclass
class Job:
    id: str
    tenant_id: str
    kind: str
    payload: dict[str, Any]
    status: str = "pending"
    attempt_count: int = 0
    max_attempts: int = 5
    lease_owner: str | None = None
    lease_until: datetime | None = None
    next_attempt_at: datetime | None = None
    last_error_code: str | None = None
    redrive_reason: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
