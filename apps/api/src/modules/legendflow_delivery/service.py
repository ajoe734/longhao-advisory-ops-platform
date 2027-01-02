from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hmac
from hashlib import sha256
import re
from typing import Any, Callable
from uuid import NAMESPACE_URL, uuid5

from .domain import (
    ActorContext,
    AuditEvent,
    BINDABLE_CHANNELS,
    CHANNEL_PROVIDER_NAME,
    CHANNEL_READ_CAPABILITY,
    ChannelBinding,
    CommunicationPreference,
    ConflictError,
    Delivery,
    DeliveryAttempt,
    DeliveryReceiptRecord,
    DependencyUnavailableError,
    DispatchJob,
    DomainError,
    ForbiddenError,
    IdempotencyReceipt,
    NotFoundError,
    OutboxEvent,
    PREFERENCE_CHANNELS,
    PREFERENCE_PURPOSES,
    PreconditionRequiredError,
    PublicationProjection,
    StaleVersionError,
    UnauthorizedError,
    ValidationError,
    WebhookNonceReceipt,
    canonical_hash,
    new_id,
    require_uuid,
    resolve_delivery_permission,
    utc_now,
    wire_time,
)
from .ports import (
    ChannelProofPort,
    ChannelSendPort,
    CommonReportGrant,
    EntitlementPort,
    FakeChannelSendPort,
    HistoryAuthority,
    HistoryGrant,
    IntegrationKeyPort,
    PublicationPort,
    PublicationRecipientPort,
    PublicationSnapshot,
    ReportAccessPort,
    ReportEligibility,
    SendJournal,
    SendOutcome,
)
from .repository import InMemoryRepository, PendingSend, Repository, Scope, StoreState


_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_TIMESTAMP_RE = re.compile(r"^[0-9]{10}$")
_REASON_RE_MAX = 80
_WEBHOOK_WINDOW_SECONDS = 300
_REPORT_ACCESS_TTL_SECONDS = 120
_ACTIVE_ENTITLEMENT_STATES = {"active", "eligible"}
_DELIVERY_STATES = {"queued", "accepted", "sent", "delivered", "failed", "expired", "suppressed", "unknown"}
_RECIPIENT_NAMESPACE_ACTOR = uuid5(NAMESPACE_URL, "longhao:m09:messaging-adapter-actor")


@dataclass(frozen=True)
class ServiceResponse:
    data: dict[str, Any]
    status: int = 200
    etag: str | None = None
    idempotency_replayed: bool = False


@dataclass(kw_only=True)
class _ReportAccessAudit(AuditEvent):
    eligibility: ReportEligibility


@dataclass
class _Outcome:
    value: dict[str, Any]
    status: int
    aggregate_type: str
    aggregate_id: str | None
    aggregate_version: int | None
    error: DomainError | None = None


@dataclass(frozen=True)
class DispatchSummary:
    publication_id: str
    created: int
    suppressed: int
    skipped_existing: int


@dataclass(frozen=True)
class JobOutcome:
    job_id: str
    message_id: str
    result: str  # accepted / failed / unknown / suppressed / expired / dead_letter


@dataclass(frozen=True)
class _JobPrep:
    """Result of ``process_job``'s local-only revalidation phase.

    ``done`` is set when the job was fully resolved without needing a
    provider call (expired/withdrawn/revoked/suppressed/already-advanced);
    otherwise the remaining fields describe exactly what the caller needs to
    run the provider call outside of any repository transaction.
    """

    done: JobOutcome | None
    message_id: str | None = None
    entitlement_id: str | None = None
    channel: str | None = None
    fingerprint: str | None = None
    idempotency_key: str | None = None
    content_sha256: str | None = None
    publication_id: str | None = None
    known_reference: str | None = None
    lookup_only: bool = False
    generation: int = 0
    notice_decision: str | None = None
    message_version: int | None = None
    publication: PublicationSnapshot | None = None
    lease_until: datetime | None = None
    customer_id: str | None = None


class LegendflowDeliveryService:
    """M09 LegendFlow member feed, channel binding and delivery dispatch.

    Every state-changing operation runs inside one repository callback so
    domain state, the append-only evidence rows, the audit trail and the
    outbox entry commit atomically. Cross-module authority (entitlement,
    publication content, provider sends) is always re-checked live through
    the injected ports. Local events may veto stale authority responses.
    """

    def __init__(
        self,
        repository: Repository,
        *,
        publications: PublicationPort,
        recipients: PublicationRecipientPort,
        entitlements: EntitlementPort,
        report_access: ReportAccessPort,
        channel_proof: ChannelProofPort,
        channel_send: ChannelSendPort,
        integration_keys: IntegrationKeyPort,
        hmac_key: bytes,
        clock: Callable[[], datetime] = utc_now,
        environment: str = "test",
        history_authority: HistoryAuthority | None = None,
    ) -> None:
        if len(hmac_key) < 32:
            raise ValueError("M09 HMAC key must contain at least 32 bytes")
        adapters = (repository, publications, publications.report_eligibility, recipients, entitlements,
                    report_access, channel_proof, channel_send, integration_keys)
        self.history_authority = history_authority
        if history_authority is not None:
            adapters += (history_authority,)
        if environment not in {"test", "development"} and any(getattr(adapter, "is_fake", None) is not False for adapter in adapters):
            raise RuntimeError("fake M09 adapters are forbidden in production")
        self.repository = repository
        self.publications = publications
        self.recipients_port = recipients
        self.entitlements = entitlements
        self.report_access = report_access
        self.channel_proof = channel_proof
        self.channel_send = channel_send
        # A synthetic platform has neither a persistent queue nor a persistent provider.
        self.send_journal = SendJournal(synthetic=type(repository) is InMemoryRepository
                                        and type(channel_send) is FakeChannelSendPort)
        self.integration_keys = integration_keys
        self._hmac_key = hmac_key
        self._clock = clock

    # ---- member-facing queries and commands ------------------------------

    def get_member_feed(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._require_member(context)
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        if state_filter and state_filter not in {"published", "corrected", "withdrawn"}:
            raise ValidationError("state filter is not supported", field_name="state")
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()
        now = self._clock()

        scope = Scope(context.tenant_id, area="feed", customer_id=context.customer_id)
        candidates = self.repository.read(
            lambda state: [m for (t, _), m in state.deliveries.items()
                           if t == context.tenant_id and m.customer_id == context.customer_id
                           and not m.is_notice and m.channel == "legendflow" and m.status not in {"suppressed", "expired"}
                           and m.expires_at > now and m.created_at <= snapshot_at and (not cursor or m.id > cursor)],
            scope=scope,
        )
        authorized = {}
        for message in candidates:
            deadline = self._entitled_until(message, now)
            if deadline is not None:
                authorized[message.id] = (message, deadline)

        def query(state: StoreState) -> ServiceResponse:
            checked_at = self._clock()
            rows = sorted(
                (
                    (message_id, state.publications[(tenant, message.publication_id)])
                    for (tenant, message_id), message in state.deliveries.items()
                    if tenant == context.tenant_id
                    and message.customer_id == context.customer_id
                    and message.status not in {"suppressed", "expired"} and message.expires_at > checked_at
                    and message.channel == "legendflow"
                    and message.created_at <= snapshot_at
                    and (tenant, message.publication_id) in state.publications
                    and state.publications[tenant, message.publication_id].state != "withdrawn"
                    and not self._report_revoked(state, tenant, state.publications[tenant, message.publication_id])
                    and (not state_filter or state.publications[(tenant, message.publication_id)].state == state_filter)
                    and not self._entitlement_denial(state, tenant, message.customer_id, message.entitlement_id, checked_at)
                    and message_id in authorized and authorized[message_id][0] == message
                    and authorized[message_id][1] > checked_at
                    and (not cursor or message_id > cursor)
                ),
                key=lambda row: row[0],
            )
            page = rows[:limit]
            self._audit(state, context, "get_member_feed", "delivery", None, None, correlation_id, "succeeded")
            return ServiceResponse(
                {
                    "items": [self._feed_item(projection) for _, projection in page],
                    "next_cursor": page[-1][0] if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.atomic(query, scope=scope)

    def request_member_report_access(
        self, context: ActorContext, report_version_id: str, *, correlation_id: str | None = None
    ) -> ServiceResponse:
        report_version_id = require_uuid(report_version_id, "report_version_id")
        correlation_id = self._correlation(correlation_id)
        action = "request_member_report_access"

        scope = Scope(context.tenant_id, area="report_access", customer_id=context.customer_id)
        try:
            self._require_member(context)
            state = self.repository.read(lambda state: state, scope=scope)
            now = self._clock()
            evidence = self._report_eligibility(state, context, report_version_id, now)
            if evidence is None:
                # Do not disclose whether another member's report exists. A
                # former recipient may see the disposition of their own link.
                detail = "目前權益不足，請核對服務範圍。"
                for (tenant, _), message in state.deliveries.items():
                    if (tenant != context.tenant_id or message.customer_id != context.customer_id
                            or message.is_notice or message.rendered_asset_id != report_version_id
                            or message.status not in {"accepted", "sent", "delivered"}):
                        continue
                    projection = state.publications.get((tenant, message.publication_id))
                    if projection and projection.state == "withdrawn":
                        detail = "原版本已撤回，請查閱撤回通知。"
                    elif projection and projection.state == "corrected":
                        detail = "原版本已更正，請查閱更正通知。"
                    else:
                        # A retained receipt is a fact even before the entitlement
                        # event arrives. It never grants historical read access.
                        detail = "原交付紀錄仍保留，歷史版本須另核對閱讀權益。"
                    break
                raise ForbiddenError(detail, code="report_access_not_entitled")
            expires_at = min(now + timedelta(seconds=_REPORT_ACCESS_TTL_SECONDS),
                             evidence.valid_until, evidence.entitlement.valid_until)
            if expires_at <= self._clock():
                raise ForbiddenError("report access policy denied the request", code="report_access_not_entitled")
            grant = self.report_access.sign(
                context.tenant_id, report_version_id, evidence.entitlement.customer_id,
                expected_sha256=evidence.content_sha256, expires_at=expires_at,
            )
            if grant.content_sha256 != evidence.content_sha256:
                raise DependencyUnavailableError("report store is not available", code="report_store_unavailable")
            audit = _ReportAccessAudit(
                id=new_id(), tenant_id=context.tenant_id, actor_id=context.actor_id, purpose=context.purpose,
                action=action, aggregate_type="report_version", aggregate_id=report_version_id, aggregate_version=None,
                correlation_id=correlation_id, result="succeeded", reason_code=None, recorded_at=now, eligibility=evidence,
            )

            def record_access(latest: StoreState) -> None:
                if (expires_at <= self._clock() or
                        not self._local_access_allowed(latest, context, evidence)):
                    raise ForbiddenError("report access policy denied the request", code="report_access_not_entitled")
                latest.audit_events.append(audit)

            self.repository.atomic(record_access, scope=scope)
            return ServiceResponse({
                "report_version_id": report_version_id,
                "download_url": grant.download_url,
                "expires_at": wire_time(expires_at),
                "content_sha256": grant.content_sha256,
                "audit_access_id": audit.id,
            })

        except (ForbiddenError, DependencyUnavailableError) as exc:
            if exc.code == "persistence_unavailable":
                raise
            # Record an explicit denial separately. No ticket was returned.
            result = "denied" if isinstance(exc, ForbiddenError) else "failed"
            self.repository.atomic(lambda state: self._audit(
                state, context, action, "report_version", report_version_id, None, correlation_id, result, exc.code,
            ), scope=Scope(context.tenant_id, area="audit_only"))
            raise

    def _local_access_allowed(self, state: StoreState, context: ActorContext, evidence: ReportEligibility) -> bool:
        tenant = context.tenant_id
        publication = state.publications.get((tenant, evidence.publication_id))
        return ((tenant, evidence.report_version_id) not in state.revoked_signatures
                and not self._entitlement_denial(state, tenant, context.customer_id, evidence.entitlement.entitlement_id,
                                                 self._clock(), contract_id=evidence.contract_id)
                and (publication is None or (
                    publication.state == "published" and publication.report_version_id == evidence.report_version_id
                    and publication.signature_id == evidence.signature_id)))

    def _report_eligibility(
        self, state: StoreState, context: ActorContext, report_version_id: str, now: datetime,
    ) -> ReportEligibility | None:
        tenant = context.tenant_id
        if (tenant, report_version_id) in state.revoked_signatures:
            return None
        try:
            evidence = self.publications.report_eligibility.resolve(context, report_version_id, now)
            if not isinstance(evidence, ReportEligibility):
                return None
            right = evidence.entitlement
            if ((evidence.tenant_id, evidence.actor_id, right.customer_id, evidence.report_version_id)
                    != (tenant, context.actor_id, context.customer_id, report_version_id)):
                return None
            if evidence.scope == "member":
                if evidence.owner_customer_id != context.customer_id:
                    return None
            elif evidence.scope not in {"research", "model"} or evidence.owner_customer_id is not None:
                return None
            grant = evidence.common_grant
            if grant is None:
                if evidence.feature_code not in evidence.service_codes:
                    return None
            elif (not isinstance(grant, CommonReportGrant) or evidence.scope not in {"research", "model"}
                    or not grant.eligible_feature(evidence.feature_code)
                    or not grant.covers(tenant, report_version_id, evidence.signature_id, evidence.policy_sha256,
                                        evidence.content_sha256, now)
                    or evidence.valid_until > grant.valid_until):
                return None
            if (not isinstance(evidence.service_codes, tuple) or not evidence.service_codes or not evidence.feature_code
                    or right.state != "active" or right.valid_until <= now or evidence.valid_until <= now
                    or not right.entitlement_id or not right.decision_id or evidence.entitlement_version < 1
                    or not evidence.contract_id or not evidence.publication_id or not evidence.signature_id
                    or not re.fullmatch(r"[0-9a-f]{64}", evidence.policy_sha256)
                    or not re.fullmatch(r"[0-9a-f]{64}", evidence.content_sha256)):
                return None
            if not self._local_access_allowed(state, context, evidence):
                return None
            actual = self.report_access.content_sha256(tenant, report_version_id)
        except (DomainError, LookupError, AttributeError, TypeError, ValueError, OSError, RuntimeError):
            # Missing, malformed and unavailable authority data must disclose nothing.
            return None
        if actual != evidence.content_sha256:
            raise ForbiddenError("原版本內容驗證失敗，請聯絡客服修復連結。", code="report_access_not_entitled")
        return evidence

    def bind_member_channel(
        self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None
    ) -> ServiceResponse:
        self._require_member(context)
        self._body(body, {"channel", "verified_channel_proof_ref", "service_delivery_enabled"}, {"channel", "verified_channel_proof_ref", "service_delivery_enabled"})
        channel = body["channel"]
        if channel not in BINDABLE_CHANNELS:
            raise ValidationError("channel is not bindable", field_name="channel")
        if not isinstance(body["service_delivery_enabled"], bool):
            raise ValidationError("service_delivery_enabled must be a boolean", field_name="service_delivery_enabled")
        proof_ref = require_uuid(body["verified_channel_proof_ref"], "verified_channel_proof_ref")
        request = {"customer_id": context.customer_id, **body}
        # A verified channel proof is typically single-use at the real provider:
        # calling verify() again on a replay (or on a conflicting-body retry
        # that _run_command will reject as 409) would fail even though the
        # proof was already consumed. Only re-verify when no receipt exists
        # yet for this key, i.e. this is genuinely a brand-new request.
        if self._has_idempotency_receipt(context, "bind_member_channel", idempotency_key, area="channel"):
            proof = None
        else:
            try:
                proof = self.channel_proof.verify(channel, proof_ref)
            except (UnauthorizedError, DependencyUnavailableError) as exc:
                self._audit_failure(context, "bind_member_channel", correlation_id, exc.code)
                raise
        provider = CHANNEL_PROVIDER_NAME[channel]
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        service_delivery_enabled = body["service_delivery_enabled"]

        def mutate(state: StoreState) -> _Outcome:
            assert proof is not None  # only reached when verification above ran
            index_key = (context.tenant_id, provider, channel, proof.destination_fingerprint)
            existing_id = state.binding_index.get(index_key)
            if existing_id:
                binding = state.channel_bindings[(context.tenant_id, existing_id)]
                if binding.customer_id != context.customer_id:
                    error = ConflictError("destination is already verified for a different member", code="destination_already_bound")
                    return _Outcome({}, error.status, "channel_binding", binding.id, binding.version, error)
                # Every stored change moves the version, so a renewed proof must too.
                changed = (
                    binding.status, binding.service_delivery_enabled, binding.verified_at, binding.proof_asset_id,
                    binding.external_identity_id,
                ) != ("verified", service_delivery_enabled, proof.verified_at, proof.proof_asset_id, proof.external_identity_id)
                binding.status = "verified"
                binding.service_delivery_enabled = service_delivery_enabled
                binding.verified_at = proof.verified_at
                binding.proof_asset_id = proof.proof_asset_id
                binding.external_identity_id = proof.external_identity_id
                if changed:
                    binding.version += 1
                    binding.updated_at = now
                return _Outcome(binding.to_api([]), 201, "channel_binding", binding.id, binding.version)

            binding = ChannelBinding(
                id=new_id(),
                tenant_id=context.tenant_id,
                version=1,
                created_at=now,
                updated_at=now,
                customer_id=context.customer_id,
                channel=channel,
                provider=provider,
                destination_hmac=proof.destination_fingerprint,
                masked_destination=proof.masked_destination,
                proof_asset_id=proof.proof_asset_id,
                verified_at=proof.verified_at,
                external_identity_id=proof.external_identity_id,
                service_delivery_enabled=service_delivery_enabled,
            )
            state.channel_bindings[(context.tenant_id, binding.id)] = binding
            state.binding_index[index_key] = binding.id
            return _Outcome(binding.to_api([]), 201, "channel_binding", binding.id, binding.version)

        return self._run_command(context, "bind_member_channel", idempotency_key, request, correlation_id, mutate, area="channel")

    def set_communication_preference(
        self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None
    ) -> ServiceResponse:
        self._require_member(context)
        self._body(body, {"channel", "purpose", "enabled", "consent_id"}, {"channel", "purpose", "enabled", "consent_id"})
        channel = body["channel"]
        purpose = body["purpose"]
        if channel not in PREFERENCE_CHANNELS:
            raise ValidationError("channel is not supported", field_name="channel")
        if purpose not in PREFERENCE_PURPOSES:
            raise ValidationError("purpose is not supported", field_name="purpose")
        if not isinstance(body["enabled"], bool):
            raise ValidationError("enabled must be a boolean", field_name="enabled")
        consent_id = require_uuid(body["consent_id"], "consent_id")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        enabled = body["enabled"]

        def mutate(state: StoreState) -> _Outcome:
            consent = state.consents.get((context.tenant_id, consent_id))
            if not consent or consent["customer_id"] != context.customer_id:
                raise ValidationError("consent_id does not exist for this member", code="consent_not_found", field_name="consent_id")
            if purpose == "marketing" and enabled:
                if consent.get("purpose") != "marketing" or not consent.get("granted"):
                    raise ValidationError(
                        "marketing opt-in requires a granted marketing consent", code="consent_required_for_marketing_optin", field_name="consent_id",
                    )
                if state.suppressions.get((context.tenant_id, context.customer_id, "marketing_contact")) is True or state.suppressions.get((context.tenant_id, context.customer_id, "all_nonessential_contact")) is True:
                    raise ValidationError(
                        "marketing opt-in is blocked by an active CRM suppression", code="marketing_opt_in_blocked_by_suppression", field_name="enabled",
                    )

            index_key = (context.tenant_id, context.customer_id, channel, purpose)
            existing_id = state.preference_index.get(index_key)
            if existing_id:
                preference = state.preferences[(context.tenant_id, existing_id)]
                changed = preference.enabled != enabled or preference.consent_id != consent_id
                preference.enabled = enabled
                preference.consent_id = consent_id
                if changed:
                    preference.version += 1
                    preference.updated_at = now
                return _Outcome(preference.to_api([]), 200, "communication_preference", preference.id, preference.version)

            preference = CommunicationPreference(
                id=new_id(), tenant_id=context.tenant_id, version=1, created_at=now, updated_at=now,
                customer_id=context.customer_id, channel=channel, purpose=purpose, enabled=enabled, consent_id=consent_id,
            )
            state.preferences[(context.tenant_id, preference.id)] = preference
            state.preference_index[index_key] = preference.id
            return _Outcome(preference.to_api([]), 200, "communication_preference", preference.id, preference.version)

        return self._run_command(context, "set_communication_preference", idempotency_key, {"customer_id": context.customer_id, **body}, correlation_id, mutate, area="preference")

    # ---- staff-facing operations ----------------------------------------

    def list_deliveries(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        publication_id: str | None = None,
        customer_id: str | None = None,
        check_delivery_id: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        # The published roles retain their existing access. Other readers
        # require a scoped, server-issued grant on every page, never a URL alone.
        grant = None
        adoption = None
        covered = None
        if not self._has_role(context, {"service_agent", "delivery_operator"}):
            self._authorize_staff(context, {"sales", "delivery_supervisor"})
            if self.history_authority is None or ("delivery_supervisor" not in context.roles and not customer_id):
                raise ForbiddenError("actor is not authorized for this operation")
            if customer_id is not None:
                customer_id = require_uuid(customer_id, "customer_id")
            grant = self.history_authority.resolve(context, customer_id)
            if (not isinstance(grant, HistoryGrant) or grant.role not in context.roles
                    or grant.role not in {"sales", "delivery_supervisor"}
                    or (grant.tenant_id, grant.actor_id, grant.customer_id)
                    != (context.tenant_id, context.actor_id, customer_id)):
                raise ForbiddenError("delivery history grant mismatch")
            if grant.role == "sales" and not customer_id:
                raise ForbiddenError("assigned customer required")
            if grant.all_publications is True:
                if grant.role != "delivery_supervisor" or grant.publications:
                    raise ForbiddenError("ambiguous history scope")
            else:
                covered = {(pub, version): status for pub, version, status in grant.publications
                           if status in {"unknown", "adopted", "not_adopted"}}
                if len(covered) != len(grant.publications):
                    raise ForbiddenError("ambiguous adoption history")
                if grant.role == "sales":
                    adoption = covered
        if publication_id is not None:
            publication_id = require_uuid(publication_id, "publication_id")
        if customer_id is not None and grant is None:
            customer_id = require_uuid(customer_id, "customer_id")
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        if state_filter and state_filter not in _DELIVERY_STATES:
            raise ValidationError("state filter is not supported", field_name="state")
        correlation_id = self._correlation(correlation_id)
        snapshot_at = as_of or self._clock()

        def matches(item: Delivery) -> bool:
            return (item.created_at <= snapshot_at
                    and (not state_filter or item.status == state_filter)
                    and (check_delivery_id is None or item.id == check_delivery_id)
                    and (covered is None or (item.publication_id, item.rendered_asset_id) in covered)
                    and (adoption is None or not item.is_notice)
                    and (publication_id is None or item.publication_id == publication_id)
                    and (customer_id is None or item.customer_id == customer_id))

        scope = Scope(context.tenant_id, area="staff_list")
        checked = None
        if check_delivery_id is not None:
            self._authorize_staff(context, {"service_agent", "delivery_operator"})
            check_delivery_id = require_uuid(check_delivery_id, "check_delivery_id")
            checked = self.repository.read(
                lambda state: state.deliveries.get((context.tenant_id, check_delivery_id)), scope=scope,
            )
            if checked and not checked.is_notice and matches(checked):
                # Check the original link without issuing a member's download ticket.
                link_status = self._check_original_link(checked)

        def query(state: StoreState) -> ServiceResponse:
            if grant and grant.valid_until <= self._clock():
                raise ForbiddenError("delivery history grant expired")
            # Notices precede advice. Cursor ordering must use the same pair.
            def order(item: Delivery):
                return (not item.is_notice, item.id)

            previous = state.deliveries.get((context.tenant_id, cursor)) if cursor else None
            rows = sorted(
                (
                    item for (tenant, _), item in state.deliveries.items()
                    if tenant == context.tenant_id
                    and matches(item)
                    and (not cursor or order(item) > (order(previous) if previous else (True, cursor)))
                ),
                key=order,
            )
            page = rows[:limit]
            # Neither receipt updates nor a prior successful authorization date
            # the rejection. The matching immutable attempt records that check.
            stopped = {row.id: row.suppression_reason for row in page
                       if row.status == "suppressed" and row.suppression_reason and adoption is None}
            checks = {}
            if stopped:
                for (tenant, _), attempt in state.attempts.items():
                    if (tenant == context.tenant_id and attempt.outcome == "rejected" and attempt.finished_at
                            and attempt.error_code and stopped.get(attempt.message_id) == attempt.error_code):
                        checks[attempt.message_id] = max(attempt.finished_at, checks.get(attempt.message_id, attempt.finished_at))
            items = {}
            for message in page:
                actions = self._delivery_actions(state, message, context)
                item = message.to_api(actions)
                if adoption is not None:
                    item.update(allowed_actions=[], report_version_id=message.rendered_asset_id,
                                provider_message_ref=None, last_entitlement_decision_id=None,
                                last_error_code=None, adoption_status=adoption[message.publication_id, message.rendered_asset_id])
                    items[message.id] = item
                    continue
                projection = state.publications.get((context.tenant_id, message.publication_id))
                # S08.1 pins the unscoped service-agent advice receipt. Operators
                # also check original links directly from their delivery queue.
                if (publication_id or customer_id or check_delivery_id or grant or message.is_notice
                        or "delivery_operator" in context.roles):
                    item.update(purpose=message.purpose, report_version_id=message.rendered_asset_id,
                                link_check_available=not message.is_notice and grant is None,
                                publication_state=projection.state if projection else None,
                                correction_publication_id=projection.correction_publication_id if projection else None)
                if message.id in checks:
                    item["entitlement_checked_at"] = wire_time(checks[message.id])
                item.update(entitlement_id=message.entitlement_id,
                            entitlement_version=message.checked_entitlement_version,
                            replaces_delivery_id=message.replaces_delivery_id, receipts=[])
                if check_delivery_id and not message.is_notice:
                    item["link_checked_at"] = wire_time(self._clock())
                    if checked != message or not projection:
                        item["link_status"] = "changed"
                    elif projection.state != "published":
                        item["link_status"] = projection.state
                    elif self._report_revoked(state, context.tenant_id, projection):
                        item["link_status"] = "revoked"
                    elif self._entitlement_denial(state, context.tenant_id, message.customer_id,
                                                  message.entitlement_id, self._clock()):
                        item["link_status"] = "not_entitled"
                    elif projection.report_version_id != message.rendered_asset_id:
                        item["link_status"] = "unreadable"
                    else:
                        item["link_status"] = link_status
                if "redrive_delivery_event" in actions:
                    job = state.jobs[context.tenant_id, state.job_by_message[context.tenant_id, message.id]]
                    item["dead_letter"] = {"id": job.id, "version": job.version, "event_id": job.dead_letter_event_id}
                items[message.id] = item
            for (tenant, _), receipt in state.receipts.items():
                if adoption is None and tenant == context.tenant_id and receipt.message_id in items:
                    items[receipt.message_id]["receipts"].append({
                        "id": receipt.id, "event_id": receipt.provider_event_id, "state": receipt.receipt_type,
                        "occurred_at": wire_time(receipt.provider_occurred_at), "received_at": wire_time(receipt.received_at),
                        "asset_id": receipt.provider_receipt_asset_id, "sha256": receipt.payload_sha256,
                        "applied": receipt.applied,
                    })
            if check_delivery_id:
                row = items.get(check_delivery_id, {})
                self._audit(state, context, "list_deliveries", "delivery", check_delivery_id,
                            row.get("version"), correlation_id, "succeeded", row.get("link_status"))
            else:
                self._audit(state, context, "list_deliveries", "customer" if customer_id else "delivery",
                            customer_id, None, correlation_id, "succeeded")
            return ServiceResponse(
                {
                    "items": list(items.values()),
                    "next_cursor": page[-1].id if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.atomic(query, scope=scope)

    def _check_original_link(self, message: Delivery) -> str:
        tenant, publication = message.tenant_id, message.publication_id
        try:
            right = self.entitlements.current(tenant, message.entitlement_id)
            if (right.customer_id != message.customer_id or right.entitlement_id != message.entitlement_id
                    or right.state not in _ACTIVE_ENTITLEMENT_STATES or right.valid_until <= self._clock()
                    or not self.publications.permits(tenant, publication, message.customer_id, message.entitlement_id)):
                return "not_entitled"
            snapshot = self.publications.get(tenant, publication)
            if (snapshot.publication_id != publication or snapshot.report_version_id != message.rendered_asset_id
                    or snapshot.body_sha256 != message.rendered_sha256
                    or not self.publications.report_readable(
                        tenant, publication, message.customer_id, message.entitlement_id, self._clock())):
                return "unreadable"
            return "readable" if right.valid_until > self._clock() else "not_entitled"
        except (DomainError, LookupError, OSError, RuntimeError):
            return "unavailable"

    def receive_message_receipt(
        self,
        body: dict[str, Any],
        *,
        idempotency_key: str,
        key_id: str,
        timestamp: str,
        nonce: str,
        signature: str,
        method: str,
        path: str,
        raw_body: bytes,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        if not 8 <= len(key_id) <= 128:
            raise UnauthorizedError("integration key id is malformed", code="integration_key_id_invalid")
        if not 16 <= len(nonce) <= 128:
            raise UnauthorizedError("webhook nonce is malformed", code="webhook_nonce_invalid")
        key = self.integration_keys.resolve(key_id)
        self._verify_webhook_signature(timestamp, nonce, method, path, raw_body, signature, key.secret)
        actor_id = str(uuid5(_RECIPIENT_NAMESPACE_ACTOR, key_id))
        context = ActorContext(key.tenant_id, actor_id, frozenset({"messaging_adapter"}), principal_type="service")
        self._body(body, {"event_id", "provider_message_ref", "delivery_id", "provider_sequence", "provider_status", "provider_occurred_at", "provider_receipt_asset_id"}, {"event_id", "provider_message_ref", "delivery_id", "provider_status", "provider_occurred_at", "provider_receipt_asset_id"})
        event_id = require_uuid(body["event_id"], "event_id")
        delivery_id = require_uuid(body["delivery_id"], "delivery_id")
        receipt_asset_id = require_uuid(body["provider_receipt_asset_id"], "provider_receipt_asset_id")
        provider_message_ref = body["provider_message_ref"]
        if not isinstance(provider_message_ref, str) or not 1 <= len(provider_message_ref) <= 200:
            raise ValidationError("provider_message_ref must contain 1 to 200 characters", field_name="provider_message_ref")
        provider_sequence = body.get("provider_sequence")
        if provider_sequence is not None and (isinstance(provider_sequence, bool) or not isinstance(provider_sequence, int) or provider_sequence < 0):
            raise ValidationError("provider_sequence must be a non-negative integer or null", field_name="provider_sequence")
        provider_status = body["provider_status"]
        if provider_status not in {"accepted", "sent", "delivered", "failed", "read"}:
            raise ValidationError("provider_status is not supported", field_name="provider_status")
        occurred_at = self._parse_time(body["provider_occurred_at"], "provider_occurred_at")
        correlation_id = self._correlation(correlation_id)
        now = self._clock()

        def check_and_burn_nonce(state: StoreState) -> None:
            # Runs before _run_command's idempotency-replay short-circuit (see
            # ``before_idempotency_check``), so a reused nonce is always
            # rejected -- even when it rides along with an otherwise-valid
            # replay of the same Idempotency-Key -- and a legitimate retry
            # with a fresh nonce still burns that nonce even though the
            # operation itself just replays the cached response. The nonce is
            # only durably recorded if this whole transaction commits; a
            # request that fails validation above never wastes a single-use
            # nonce (see ``_verify_webhook_signature``).
            nonce_key = (key_id, nonce)
            if nonce_key in state.webhook_nonces:
                raise UnauthorizedError("webhook nonce was already used", code="webhook_nonce_replayed")
            state.webhook_nonces[nonce_key] = WebhookNonceReceipt(key_id=key_id, nonce=nonce, received_at=now)

        def mutate(state: StoreState) -> _Outcome:
            duplicate_id = state.receipt_index.get((context.tenant_id, key.provider, event_id))
            if duplicate_id:
                existing = state.receipts[(context.tenant_id, duplicate_id)]
                if existing.message_id != delivery_id or existing.payload_sha256 != canonical_hash(body):
                    raise ConflictError("receipt event already bound to different content", code="receipt_event_conflict")
                return _Outcome(
                    {"receipt_id": existing.id, "event_id": event_id, "status": "duplicate", "received_at": wire_time(existing.received_at), "correlation_id": correlation_id},
                    202, "delivery", delivery_id, None,
                )
            message = state.deliveries.get((context.tenant_id, delivery_id))
            if message is None:
                raise NotFoundError("delivery was not found")
            if CHANNEL_PROVIDER_NAME.get(message.channel) != key.provider:
                raise ValidationError("integration key provider does not match the delivery channel", code="receipt_provider_mismatch", field_name="key_id")
            payload_sha256 = canonical_hash(body)
            changed = message.apply_receipt(provider_status, occurred_at)
            if changed:
                self._apply_send_authorization(state, message)
            if changed or message.provider_message_ref:
                self._remember_reference(message, provider_message_ref)
            if provider_status in {"accepted", "sent", "delivered", "read"}:
                # Persist the veto before committing the receipt, even for a late confirmation.
                self.send_journal.confirm(context.tenant_id, delivery_id, message.provider_idempotency_key,
                                          provider_message_ref)
            if changed and provider_status == "failed":
                message.last_error_code = "provider_failed"
            receipt = DeliveryReceiptRecord(
                id=new_id(), tenant_id=context.tenant_id, message_id=delivery_id, provider=key.provider,
                provider_event_id=event_id, receipt_type=provider_status, provider_occurred_at=occurred_at,
                received_at=now, payload_sha256=payload_sha256, created_at=now, updated_at=now, applied=changed,
                provider_receipt_asset_id=receipt_asset_id,
            )
            state.receipts[(context.tenant_id, receipt.id)] = receipt
            state.receipt_index[(context.tenant_id, key.provider, event_id)] = receipt.id
            if changed:
                message.version += 1
                message.updated_at = now
                self._emit_status_changed(state, message, correlation_id=correlation_id, causation_id=None,
                                          now=now, receipt_id=receipt.id)
                # A confirmation can arrive after a withdrawal or correction.
                projection = state.publications.get((context.tenant_id, message.publication_id))
                if (not message.is_notice and message.status in {"sent", "delivered"} and projection
                        and projection.state in {"withdrawn", "corrected"}):
                    for decision in state.inbox.values():
                        if (decision.tenant_id == context.tenant_id and decision.producer == "M08"
                                and decision.aggregate_id == message.publication_id and decision.status == "applied"
                                and decision.event_type == "publication." + projection.state
                                and (projection.state == "corrected" or decision.result_code.endswith(":notify"))):
                            self.queue_notices(state, projection, correlation_id, decision.event_id)
                            break
            status = "accepted" if changed else "quarantined"
            return _Outcome(
                {"receipt_id": receipt.id, "event_id": event_id, "status": status, "received_at": wire_time(receipt.received_at), "correlation_id": correlation_id},
                202, "delivery", delivery_id, message.version,
            )

        return self._run_command(
            context, "receive_message_receipt", idempotency_key, {"raw": body, "key_id": key_id}, correlation_id, mutate,
            default_status=202, before_idempotency_check=check_and_burn_nonce, area="webhook",
        )

    @staticmethod
    def _valid_outcome(result: SendOutcome, key: str, known_reference: str | None = None) -> bool:
        if (not isinstance(result, SendOutcome) or result.outcome not in ("accepted", "rejected", "timeout", "unknown")
                or result.idempotency_key not in (None, key) or result.error_code == "provider_send_timeout"):
            return False
        reference = result.provider_message_id
        if reference is None:
            return result.outcome != "accepted" or bool(known_reference)
        return isinstance(reference, str) and bool(reference.strip()) and len(reference) <= 200

    def _lookup(self, tenant: str, message_id: str, channel: str, key: str, known_reference: str | None,
                *, sent_timeout: bool = False) -> SendOutcome:
        journal_available = self.send_journal.before_lookup(tenant, message_id, key)
        result = self.channel_send.lookup(channel, key)
        if not journal_available:
            return SendOutcome("unknown", error_code="send_journal_unavailable")
        if (not self._valid_outcome(result, key, known_reference)
                or (result.provider_message_id and not known_reference and not result.idempotency_key
                    and not (sent_timeout and result.outcome == "accepted"))
                or not self.send_journal.agrees(tenant, message_id, key, result)):
            # Legacy lookup can confirm a recorded send timeout without a key echo.
            # Lookup-only attempts cannot grant that exception or authorize a resend.
            return SendOutcome("unknown", error_code="provider_lookup_mismatch")
        return result

    def reconcile_delivery(
        self,
        context: ActorContext,
        delivery_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_staff(context, {"delivery_operator"})
        delivery_id = require_uuid(delivery_id, "delivery_id")
        self._body(body, {"reason_code", "last_known_provider_message_ref"}, {"reason_code"})
        reason_code = body["reason_code"]
        if not isinstance(reason_code, str) or not 1 <= len(reason_code) <= _REASON_RE_MAX:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        correlation_id = self._correlation(correlation_id)

        request = {"delivery_id": delivery_id, **body}
        # Skip the pre-CAS read and the provider network lookup whenever a
        # receipt already exists for this key: an exact-body replay just
        # needs _run_command to return the cached 202, and a conflicting
        # body needs _run_command to raise 409 -- neither path should run
        # (or re-run) the external side effect or a stale-version check.
        if not _KEY_RE.fullmatch(idempotency_key):
            raise ValidationError("Idempotency-Key must match the published contract", field_name="Idempotency-Key")
        command = (context.actor_id, "reconcile_delivery", idempotency_key)

        def fetch(state: StoreState) -> tuple[Delivery | None, bool]:
            # A single consistent read prevents seeing a winner's bumped version
            # without its receipt between two separate preflight queries.
            if (context.tenant_id, *command) in state.idempotency:
                return None, False
            message = state.deliveries.get((context.tenant_id, delivery_id))
            if message is None:
                raise NotFoundError("delivery was not found")
            self._cas(message.version, expected_version)
            sent_timeout = message.status == "unknown" and any(
                tenant == context.tenant_id and attempt.message_id == message.id
                and attempt.outcome == "unknown" and attempt.error_code == "provider_send_timeout"
                for (tenant, _), attempt in state.attempts.items()
            )
            return message, sent_timeout

        snapshot, sent_timeout = self.repository.read(fetch, scope=Scope(context.tenant_id, "reconcile", command))
        started_at = self._clock()
        try:
            outcome = None if snapshot is None else self._lookup(
                snapshot.tenant_id, snapshot.id, snapshot.channel, snapshot.provider_idempotency_key, snapshot.provider_message_ref,
                sent_timeout=sent_timeout,
            )
        except (TimeoutError, ConnectionError):
            # No provider evidence was received. Leave the version and
            # command key available for a retry against the same message.
            raise DependencyUnavailableError("provider lookup timed out", code="lookup_unavailable") from None
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            assert outcome is not None  # only reached when no idempotency receipt existed above
            message = state.deliveries.get((context.tenant_id, delivery_id))
            if message is None:
                raise NotFoundError("delivery was not found")
            self._cas(message.version, expected_version)
            attempt_outcome = {"accepted": "accepted", "rejected": "rejected", "timeout": "unknown", "unknown": "unknown"}[outcome.outcome]
            attempt = DeliveryAttempt(
                id=new_id(), tenant_id=context.tenant_id, message_id=message.id, attempt_no=message.attempt_count + 1,
                provider=CHANNEL_PROVIDER_NAME.get(message.channel, message.channel), outcome=attempt_outcome,
                started_at=started_at, created_at=now, updated_at=now, finished_at=now,
                provider_message_id=outcome.provider_message_id, error_code=outcome.error_code,
            )
            state.attempts[(context.tenant_id, attempt.id)] = attempt
            message.attempt_count += 1
            changed = False
            self._apply_send_authorization(state, message)
            self._remember_reference(message, outcome.provider_message_id)
            if outcome.outcome == "accepted":
                self.send_journal.confirm(message.tenant_id, message.id, message.provider_idempotency_key,
                                          message.provider_message_ref)
                changed = message.apply_receipt("accepted", now)
                message.last_error_code = None
            elif outcome.outcome == "rejected":
                if message.status in {"queued", "unknown"}:
                    message.status, message.last_error_code, changed = "failed", outcome.error_code, True
            message.version += 1
            message.updated_at = now
            if changed:
                self._emit_status_changed(state, message, correlation_id=correlation_id, causation_id=None, now=now)
            return _Outcome(message.to_api(self._delivery_actions(state, message, context)), 202, "delivery", message.id, message.version)

        response = self._run_command(context, "reconcile_delivery", idempotency_key, request, correlation_id,
                                     mutate, default_status=202, area="reconcile")
        return response

    def redrive_delivery_event(
        self,
        context: ActorContext,
        dead_letter_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._authorize_staff(context, {"delivery_supervisor"})
        dead_letter_id = require_uuid(dead_letter_id, "dead_letter_id")
        self._body(
            body,
            {"reason_code", "expected_event_id", "approved_by", "revalidate_entitlement", "revalidate_content_expiry"},
            {"reason_code", "expected_event_id", "approved_by", "revalidate_entitlement", "revalidate_content_expiry"},
        )
        reason_code = body["reason_code"]
        if not isinstance(reason_code, str) or not 1 <= len(reason_code) <= _REASON_RE_MAX:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        expected_event_id = require_uuid(body["expected_event_id"], "expected_event_id")
        approved_by = require_uuid(body["approved_by"], "approved_by")
        if approved_by != context.actor_id:
            raise ForbiddenError("redrive approval must belong to the authenticated supervisor")
        if body["revalidate_entitlement"] is not True or body["revalidate_content_expiry"] is not True:
            raise ValidationError("redrive must request both revalidations", field_name="revalidate_entitlement")
        correlation_id = self._correlation(correlation_id)
        tenant = context.tenant_id
        command = (context.actor_id, "redrive_delivery_event", idempotency_key)

        def preflight(state: StoreState) -> tuple[Delivery, PublicationSnapshot] | None:
            if not _KEY_RE.fullmatch(idempotency_key) or (tenant, *command) in state.idempotency:
                return None
            job = state.jobs.get((tenant, dead_letter_id))
            if (not job or job.version != expected_version or job.status != "dead_letter"
                    or job.dead_letter_event_id != expected_event_id):
                return None
            message = state.deliveries[tenant, job.message_id]
            projection = state.publications.get((tenant, message.publication_id))
            now = self._clock()
            if message.is_notice:
                return None  # revalidated under the lock against the immutable original
            if (message.status != "failed" or message.expires_at <= now
                    or not projection or projection.state != "published" or self._report_revoked(state, tenant, projection)
                    or self._entitlement_denial(state, tenant, message.customer_id, message.entitlement_id, now)):
                return None
            return message, self._publication_snapshot(projection)

        # Keep live port calls outside the tenant write lock. A report lookup can
        # outlast a grant or race a withdrawal, receipt or competing redrive.
        original, snapshot = self.repository.read(preflight, scope=Scope(tenant, "redrive", command)) or (None, None)
        deadline = None
        readable = False
        if original and snapshot:
            try:
                deadline = self._entitled_until(original, self._clock())
                if deadline is not None:
                    readable = (
                        snapshot.publication_id == original.publication_id
                        and snapshot.report_version_id == original.rendered_asset_id
                        and snapshot.body_sha256 == original.rendered_sha256
                        and snapshot.valid_until > self._clock()
                        and self.publications.get(tenant, original.publication_id) == snapshot
                        and self.publications.report_readable(
                            tenant, original.publication_id, original.customer_id, original.entitlement_id, self._clock(),
                        ) is True
                    )
                    if readable:
                        current = self._entitled_until(original, self._clock())
                        deadline = min(deadline, current) if current is not None else None
                        readable = self.publications.get(tenant, original.publication_id) == snapshot
            except (DomainError, LookupError, AttributeError, TypeError, ValueError, OSError, RuntimeError):
                readable = False

        def mutate(state: StoreState) -> _Outcome:
            job = state.jobs.get((tenant, dead_letter_id))
            if job is None:
                raise NotFoundError("dead letter job was not found")
            self._cas(job.version, expected_version)
            if job.status != "dead_letter":
                error = ConflictError("only dead-letter jobs can be redriven", code="job_not_dead_letter")
                return _Outcome({}, error.status, "dispatch_job", job.id, job.version, error)
            if job.dead_letter_event_id != expected_event_id:
                error = ConflictError("expected_event_id does not match the dead-lettered event", code="expected_event_id_mismatch")
                return _Outcome({}, error.status, "dispatch_job", job.id, job.version, error)
            message = state.deliveries[tenant, job.message_id]
            checked_at = self._clock()
            if message.expires_at <= checked_at:
                error = ConflictError("message content has expired and cannot be redriven", code="content_expired_cannot_redrive")
                return _Outcome({}, error.status, "dispatch_job", job.id, job.version, error)
            if message.status != "failed":
                raise ConflictError("only definitively failed messages may be retried", code="delivery_not_failed")
            projection = state.publications.get((tenant, message.publication_id))
            if message.is_notice:
                if not self._valid_notice(state, message):
                    raise ConflictError("notice source changed", code="notice_source_invalid")
            else:
                if (deadline is None or deadline <= checked_at or original != message
                        or self._entitlement_denial(state, tenant, message.customer_id, message.entitlement_id, checked_at)
                        or not projection or projection.state != "published"
                        or self._report_revoked(state, tenant, projection)):
                    error = ConflictError("entitlement is not currently active and cannot be redriven", code="entitlement_not_active_cannot_redrive")
                    return _Outcome({}, error.status, "dispatch_job", job.id, job.version, error)
                if (not readable or projection.valid_until <= checked_at
                        or self._publication_snapshot(projection) != snapshot):
                    error = ConflictError("original report is not readable", code="report_not_readable")
                    return _Outcome({}, error.status, "dispatch_job", job.id, job.version, error)
            job.status = "retry"
            job.next_attempt_at = checked_at
            job.lease_owner = None
            job.lease_until = None
            job.redrive_reason = reason_code
            job.redriven_by = approved_by
            job.version += 1
            job.updated_at = checked_at
            return _Outcome(
                {"receipt_id": new_id(), "event_id": expected_event_id, "status": "accepted", "received_at": wire_time(checked_at), "correlation_id": correlation_id},
                202, "dispatch_job", job.id, job.version,
            )

        return self._run_command(context, "redrive_delivery_event", idempotency_key, {"dead_letter_id": dead_letter_id, **body}, correlation_id, mutate, default_status=202, area="redrive")

    # ---- worker-facing dispatch -------------------------------------------

    def dispatch_publication(
        self, tenant_id: str, publication_id: str, *, correlation_id: str, causation_id: str | None = None
    ) -> DispatchSummary:
        """Create (idempotently) one delivery per entitled recipient/channel.

        Always creates the ``legendflow`` feed message for every recipient on
        the audience snapshot; additionally fans out to any other verified,
        service-enabled channel binding the recipient already holds.
        """
        mutate = self.prepare_dispatch(tenant_id, publication_id, correlation_id=correlation_id, causation_id=causation_id)
        return self.repository.atomic(mutate, scope=Scope(tenant_id, area="dispatch"))

    def prepare_dispatch(
        self, tenant_id: str, publication_id: str, *, correlation_id: str, causation_id: str | None = None,
        report_version_id: str | None = None, signature_id: str | None = None,
    ) -> Callable[[StoreState], DispatchSummary]:
        """Resolve external authorities before the consumer's single local commit."""
        try:
            snapshot = self.publications.get(tenant_id, publication_id)
            if (snapshot.publication_id != publication_id
                    or report_version_id is not None and snapshot.report_version_id != report_version_id
                    or signature_id is not None and snapshot.signature_id != signature_id):
                raise ConflictError("publication authority mismatch", code="publication_mismatch")
            recipient_rows = self.recipients_port.recipients(tenant_id, publication_id)
            now = self._clock()
            checks = []
            for recipient in recipient_rows:
                # Frozen exclusions have no live entitlement projection to retry.
                if not recipient.eligible:
                    checks.append((recipient, False, None, False))
                    continue
                right = self.entitlements.current(tenant_id, recipient.entitlement_id)
                entitled = (
                    right.entitlement_id == recipient.entitlement_id and right.customer_id == recipient.customer_id
                    and right.state in _ACTIVE_ENTITLEMENT_STATES and right.valid_until > now
                    and self.publications.permits(tenant_id, publication_id, recipient.customer_id, recipient.entitlement_id)
                )
                decision_id = right.decision_id
                readable = entitled and self.publications.report_readable(
                    tenant_id, publication_id, recipient.customer_id, recipient.entitlement_id, now,
                )
                checks.append((recipient, entitled, decision_id, readable))
        except OSError as exc:
            # The event consumer retries without committing any recipient or inbox receipt.
            raise DependencyUnavailableError("dispatch authority unavailable") from exc

        def mutate(state: StoreState) -> DispatchSummary:
            existing = state.publications.get((tenant_id, publication_id))
            if existing and self._publication_snapshot(existing) != snapshot:
                raise ConflictError("publication content changed", code="publication_mismatch")
            if existing is None:
                state.publications[(tenant_id, publication_id)] = PublicationProjection(
                    tenant_id=tenant_id, publication_id=snapshot.publication_id, report_version_id=snapshot.report_version_id,
                    signature_id=snapshot.signature_id, recommendation_series_id=snapshot.recommendation_series_id,
                    recommendation_version_id=snapshot.recommendation_version_id, action=snapshot.action,
                    approved_text=snapshot.approved_text, body_sha256=snapshot.body_sha256,
                    report_version_ids=list(snapshot.report_version_ids), published_at=snapshot.published_at,
                    valid_until=snapshot.valid_until, updated_at=now,
                )
            created = suppressed = skipped = 0
            original_publication_id = state.correction_links.get((tenant_id, publication_id))
            for recipient, entitled, decision_id, readable in checks:
                for channel in self._dispatch_channels(state, tenant_id, recipient.customer_id):
                    binding_id = self._binding_id_for(state, tenant_id, recipient.customer_id, channel)
                    key = f"{publication_id}:{recipient.recipient_id}:{channel}"
                    if (tenant_id, key) in state.delivery_by_idempotency_key:
                        skipped += 1
                        continue
                    denial = self._entitlement_denial(state, tenant_id, recipient.customer_id,
                                                      recipient.entitlement_id, self._clock())
                    replaces_delivery_id = (
                        self._find_replaced_delivery(state, tenant_id, original_publication_id, recipient.customer_id, channel)
                        if original_publication_id
                        else None
                    )
                    message = Delivery(
                        id=new_id(), tenant_id=tenant_id, version=1, created_at=now, updated_at=now,
                        publication_id=publication_id, recipient_id=recipient.recipient_id, customer_id=recipient.customer_id,
                        entitlement_id=recipient.entitlement_id, channel=channel, channel_binding_id=binding_id,
                        rendered_sha256=snapshot.body_sha256, rendered_asset_id=snapshot.report_version_id,
                        provider_idempotency_key=key, expires_at=snapshot.valid_until,
                        read_capability=CHANNEL_READ_CAPABILITY.get(channel, "unknown"),
                        last_authorized_at=now, checked_entitlement_version=recipient.entitlement_version, last_entitlement_decision_id=decision_id,
                        replaces_delivery_id=replaces_delivery_id,
                    )
                    state.deliveries[(tenant_id, message.id)] = message
                    state.delivery_by_idempotency_key[(tenant_id, key)] = message.id
                    unavailable = (existing is not None and existing.state != "published"
                                   or self._report_revoked(state, tenant_id, snapshot))
                    if readable and not denial and not unavailable:
                        message.status = "queued"
                        self._queue_job(state, message, now)
                        created += 1
                    else:
                        message.status = "suppressed"
                        message.suppression_reason = (
                            recipient.eligibility_reason if not recipient.eligible else
                            denial if denial else
                            "entitlement_not_active" if not entitled else "report_not_readable"
                        )
                        attempt = DeliveryAttempt(
                            id=new_id(), tenant_id=tenant_id, message_id=message.id, attempt_no=1,
                            provider=CHANNEL_PROVIDER_NAME.get(channel, channel), outcome="rejected",
                            started_at=now, finished_at=now, created_at=now, updated_at=now,
                            error_code=message.suppression_reason,
                        )
                        state.attempts[(tenant_id, attempt.id)] = attempt
                        message.attempt_count = 1
                        suppressed += 1
                    self._emit(
                        state, event_type="delivery.status_changed", tenant_id=tenant_id, aggregate_type="delivery",
                        aggregate_id=message.id, aggregate_version=1, correlation_id=correlation_id, causation_id=causation_id,
                        idempotency_key=f"dispatch:{key}", now=now,
                        payload={
                            "delivery_id": message.id, "publication_id": publication_id, "customer_id": recipient.customer_id,
                            "channel": channel, "state": message.status, "receipt_id": None, "read_at": None,
                        },
                    )
            return DispatchSummary(publication_id, created, suppressed, skipped)

        return mutate

    def lease_jobs(self, worker_id: str, tenant_id: str, limit: int = 20) -> list[DispatchJob]:
        now = self._clock()

        def lease(state: StoreState) -> list[DispatchJob]:
            selected = [
                job for (tenant, _), job in state.jobs.items()
                if tenant == tenant_id
                and job.status in {"pending", "retry", "leased"}
                and (job.next_attempt_at is None or job.next_attempt_at <= now)
                and (job.lease_until is None or job.lease_until <= now)
            ][:limit]
            for job in selected:
                job.status = "leased"
                job.lease_owner = worker_id
                job.lease_until = now + timedelta(seconds=30)
                job.updated_at = now
            return selected

        return self.repository.atomic(lease, scope=Scope(tenant_id, area="lease"))

    @staticmethod
    def _send_generation(state: StoreState, message: Delivery) -> int:
        # The attempt sequence also includes unknown lookups. Only a definitive
        # rejection can unlock a subsequent dispatch of the original key.
        if message.status != "failed":
            return 0
        return max((attempt.attempt_no for (tenant, _), attempt in state.attempts.items()
                    if tenant == message.tenant_id and attempt.message_id == message.id
                    and attempt.outcome == "rejected"), default=0)

    def process_job(
        self, worker_id: str, tenant_id: str, job_id: str, *, lease_until: datetime | None = None,
    ) -> JobOutcome:
        """Revalidate, call the provider adapter and record one attempt.

        A ``timeout``/``unknown`` outcome always queries the provider by the
        message's stable idempotency key before deciding retry/dead-letter, so
        a worker restart never produces a second logical message; a job that
        is *retrying* an already-``unknown`` message looks the result up
        first. Only a definitive rejection makes another send eligible.
        Commit the intent before sending. An expired lease with an unresolved
        intent can only look up the original provider key.

        ``lease_until`` names the exact lease the caller was given, so a
        restarted worker with the same name is still a different holder.
        """
        def prepare(state: StoreState) -> _JobPrep:
            checked_at = self._clock()
            job = state.jobs[(tenant_id, job_id)]
            if (job.lease_owner != worker_id or job.status != "leased"
                    or job.lease_until is None or job.lease_until <= checked_at):
                raise ConflictError("dispatch job lease was lost", code="worker_lease_lost")
            message = state.deliveries[(tenant_id, job.message_id)]

            if message.status not in {"queued", "unknown", "failed"}:
                # already advanced (e.g. a concurrent receipt or a duplicate
                # lease after this job's lease expired mid-flight); nothing
                # left for this worker to do.
                state.provider_pending.pop((tenant_id, job_id), None)
                job.status, job.lease_owner, job.lease_until = "sent", None, None
                job.updated_at = checked_at
                return _JobPrep(JobOutcome(job.id, message.id, message.status))

            # A stopped publication can still have reached the provider.
            # Only resolve the original key. No content or destination is needed.
            generation = self._send_generation(state, message)
            if (message.status == "unknown" or (tenant_id, job_id) in state.provider_pending
                    or self.send_journal.requires_lookup(tenant_id, message.id, message.provider_idempotency_key,
                                                         generation)):
                return _JobPrep(None, message_id=message.id, channel=message.channel,
                                idempotency_key=message.provider_idempotency_key,
                                lease_until=job.lease_until, known_reference=message.provider_message_ref, lookup_only=True)

            if message.expires_at <= checked_at:
                self._suppress(state, message, job, "content_expired", checked_at, final_job_status="cancelled")
                return _JobPrep(JobOutcome(job.id, message.id, "expired"))

            publication = state.publications.get((tenant_id, message.publication_id))
            if message.is_notice:
                if not self._valid_notice(state, message):
                    self._suppress(state, message, job, "notice_source_invalid", checked_at, final_job_status="cancelled")
                    return _JobPrep(JobOutcome(job.id, message.id, "suppressed"))
                return _JobPrep(
                    None, message_id=message.id, channel=message.channel, fingerprint=message.channel,
                    idempotency_key=message.provider_idempotency_key, content_sha256=message.rendered_sha256,
                    lease_until=job.lease_until, message_version=message.version, generation=generation,
                    notice_decision=publication.withdrawal_record_id or publication.correction_publication_id,
                )
            denial = self._entitlement_denial(state, tenant_id, message.customer_id, message.entitlement_id, checked_at)
            if publication is None or denial:
                self._suppress(state, message, job, denial or "publication_missing", checked_at, final_job_status="cancelled")
                return _JobPrep(JobOutcome(job.id, message.id, "suppressed"))
            if publication.state in {"withdrawn", "corrected"}:
                self._suppress(state, message, job, f"publication_{publication.state}", checked_at, final_job_status="cancelled")
                return _JobPrep(JobOutcome(job.id, message.id, "suppressed"))
            if self._report_revoked(state, tenant_id, publication):
                self._suppress(state, message, job, "signature_revoked", checked_at, final_job_status="cancelled")
                return _JobPrep(JobOutcome(job.id, message.id, "suppressed"))

            fingerprint = message.channel
            if message.channel != "legendflow":
                binding = message.channel_binding_id and state.channel_bindings.get((tenant_id, message.channel_binding_id))
                preference = next(
                    (
                        p for (t, _), p in state.preferences.items()
                        if t == tenant_id and p.customer_id == message.customer_id and p.channel == message.channel and p.purpose == "service"
                    ),
                    None,
                )
                allowed, reason = resolve_delivery_permission(purpose="service", binding=binding, preference=preference)
                if not allowed:
                    self._suppress(state, message, job, reason, checked_at, final_job_status="cancelled")
                    return _JobPrep(JobOutcome(job.id, message.id, "suppressed"))
                fingerprint = binding.destination_hmac if binding else message.channel

            return _JobPrep(
                None, message_id=message.id, entitlement_id=message.entitlement_id, channel=message.channel,
                publication_id=message.publication_id, message_version=message.version,
                fingerprint=fingerprint, idempotency_key=message.provider_idempotency_key,
                content_sha256=message.rendered_sha256, customer_id=message.customer_id, lease_until=job.lease_until,
                publication=self._publication_snapshot(publication),
                generation=generation,
            )

        def claim(state: StoreState) -> _JobPrep:
            # Jobs leased together expire together. While nobody has taken this
            # one over, restart its lease so a slow earlier job cannot lose it.
            job = state.jobs[(tenant_id, job_id)]
            if lease_until is not None and job.lease_until != lease_until:
                raise ConflictError("dispatch job lease was lost", code="worker_lease_lost")
            if job.status == "leased" and job.lease_owner == worker_id:
                job.lease_until = self._clock() + timedelta(seconds=30)
            return prepare(state)

        scope = Scope(tenant_id, area="process")
        prep = self.repository.atomic(claim, scope=scope)
        if prep.done is not None:
            return prep.done

        if not prep.lookup_only:
            reason = None
            unavailable = None
            if not prep.notice_decision:
                dependency = "entitlement_lookup_unavailable"
                try:
                    entitlement = self.entitlements.current(tenant_id, prep.entitlement_id)
                    dependency = "publication_lookup_unavailable"
                    if (entitlement.entitlement_id != prep.entitlement_id or entitlement.customer_id != prep.customer_id
                            or entitlement.state not in _ACTIVE_ENTITLEMENT_STATES
                            or entitlement.valid_until <= self._clock()
                            or not self.publications.permits(tenant_id, prep.publication_id, prep.customer_id, prep.entitlement_id)):
                        reason = "entitlement_revoked"
                    else:
                        snapshot = self.publications.get(tenant_id, prep.publication_id)
                        if (snapshot != prep.publication or snapshot.body_sha256 != prep.content_sha256
                                or snapshot.valid_until <= self._clock()
                                or not self.publications.report_readable(
                                    tenant_id, prep.publication_id, prep.customer_id, prep.entitlement_id, self._clock())):
                            reason = "report_not_readable"
                except (DependencyUnavailableError, OSError) as exc:
                    # A supervised resend after definitive provider rejection
                    # authorizes only the link verified at redrive. A vanished
                    # link stops that resend. Unsent jobs retain their retry key.
                    if (prep.generation and isinstance(exc, DependencyUnavailableError)
                            and exc.code == "report_digest_missing"):
                        reason = "report_not_readable"
                    elif isinstance(exc, DependencyUnavailableError) and exc.code == "decision_conflict_pending":
                        unavailable = exc.code
                    else:
                        unavailable = dependency

            def mark_sending(state: StoreState) -> JobOutcome | None:
                # A receipt or reconciliation may have won during any authority check,
                # including one that returned a denial or failed.
                current = prepare(state)
                if current.done is not None:
                    return current.done
                if current != prep:
                    raise ConflictError("dispatch job changed", code="worker_lease_lost")
                checked_at = self._clock()
                job = state.jobs[tenant_id, job_id]
                if prep.notice_decision:
                    state.provider_pending[tenant_id, job_id] = PendingSend(checked_at, prep.notice_decision)
                    return None
                if unavailable == "decision_conflict_pending":
                    # Supervisor review can outlast the technical retry budget.
                    # Release the lease without spending an attempt or starting a send.
                    job.status, job.lease_owner, job.lease_until = "retry", None, None
                    job.last_error_code, job.updated_at = unavailable, checked_at
                    job.next_attempt_at = checked_at + timedelta(seconds=30)
                    return JobOutcome(job.id, job.message_id, "unknown")
                if unavailable:
                    dead = self._fail_job(job, unavailable, checked_at)
                    if dead:
                        # No send was started. Surface exhaustion to S07.2 and the
                        # existing supervised redrive without inventing a provider attempt.
                        message = state.deliveries[tenant_id, job.message_id]
                        message.status = "failed"
                        message.last_error_code = unavailable
                        message.version += 1
                        message.updated_at = checked_at
                        self._emit_status_changed(state, message, correlation_id=new_id(), causation_id=None, now=checked_at)
                    return JobOutcome(job.id, job.message_id, "dead_letter" if dead else "unknown")
                if reason or entitlement.valid_until <= checked_at:
                    message = state.deliveries[tenant_id, job.message_id]
                    message.last_entitlement_decision_id = entitlement.decision_id
                    self._suppress(state, message, job, reason or "entitlement_revoked", checked_at, final_job_status="cancelled")
                    return JobOutcome(job.id, job.message_id, "suppressed")
                state.provider_pending[tenant_id, job_id] = PendingSend(checked_at, entitlement.decision_id)
                return None

            done = self.repository.atomic(mark_sending, scope=scope)
            if done is not None:
                return done

        # The DB intent alone may have disappeared in a restore. A repeated
        # generation can only reconcile, even if the restored row says queued.
        lookup_only = prep.lookup_only or not self.send_journal.claim(
            tenant_id, prep.message_id, prep.idempotency_key, prep.generation,
        )

        def record(state: StoreState, result: SendOutcome, started_at: datetime, finished_at: datetime,
                   *, awaiting_lookup: bool = False) -> JobOutcome:
            job = state.jobs.get((tenant_id, job_id))
            message = state.deliveries.get((tenant_id, prep.message_id))
            if (job is None or message is None or job.lease_owner != worker_id
                    or job.lease_until != prep.lease_until or job.status != "leased"):
                raise ConflictError("dispatch job lease was lost", code="worker_lease_lost")

            self._apply_send_authorization(state, message)
            if not awaiting_lookup:
                state.provider_pending.pop((tenant_id, job_id), None)
            # A rejection for another request must never unlock a resend.
            self._remember_reference(message, result.provider_message_id)
            if (not awaiting_lookup and not lookup_only
                    and result.outcome in {"timeout", "unknown"} and not result.provider_message_id):
                # The immediate lookup added no evidence to the recorded send.
                dead = self._fail_job(job, "provider_result_unknown", finished_at)
                return JobOutcome(job.id, message.id, "dead_letter" if dead else "unknown")
            message.attempt_count += 1
            attempt = DeliveryAttempt(
                id=new_id(), tenant_id=tenant_id, message_id=message.id, attempt_no=message.attempt_count,
                provider=CHANNEL_PROVIDER_NAME.get(message.channel, message.channel),
                outcome={"accepted": "accepted", "rejected": "rejected", "timeout": "unknown", "unknown": "unknown"}[result.outcome],
                started_at=started_at, finished_at=finished_at, created_at=finished_at, updated_at=finished_at,
                provider_message_id=result.provider_message_id,
                error_code=("provider_send_timeout" if awaiting_lookup and result.outcome == "timeout" and not result.error_code
                            else result.error_code),
            )
            state.attempts[(tenant_id, attempt.id)] = attempt

            if result.outcome == "accepted":
                message.apply_receipt("accepted", finished_at)
                message.last_error_code = job.last_error_code = None
                message.version += 1
                message.updated_at = finished_at
                job.status, job.lease_owner, job.lease_until = "sent", None, None
                job.updated_at = finished_at
                self._emit_status_changed(state, message, correlation_id=new_id(), causation_id=None, now=finished_at)
                return JobOutcome(job.id, message.id, "accepted")

            if result.outcome == "rejected":
                if message.status in {"queued", "unknown", "failed"}:
                    message.status = "failed"
                message.last_error_code = result.error_code
                message.version += 1
                message.updated_at = finished_at
                self._fail_job(job, result.error_code, finished_at)
                self._emit_status_changed(state, message, correlation_id=new_id(), causation_id=None, now=finished_at)
                return JobOutcome(job.id, message.id, "failed")

            # still unknown after a provider lookup: safe bounded retry on the same key.
            # Never regress a status that already advanced past "accepted".
            if message.status in {"queued", "unknown", "failed"}:
                message.status = "unknown"
                message.last_error_code = "provider_result_unknown"
            message.version += 1
            message.updated_at = finished_at
            if message.status == "unknown":
                self._emit_status_changed(state, message, correlation_id=new_id(), causation_id=None, now=finished_at)
            if awaiting_lookup:
                return JobOutcome(job.id, message.id, "unknown")
            dead = self._fail_job(job, "provider_result_unknown", finished_at)
            return JobOutcome(job.id, message.id, "dead_letter" if dead else "unknown")

        # Timestamp each provider call separately, after the authorization
        # commit and before waiting for the transaction that stores its result.
        reference = prep.known_reference
        if not lookup_only:
            send_started = self._clock()
            try:
                sent = self.channel_send.send(prep.channel, prep.fingerprint, prep.idempotency_key, prep.content_sha256)
            except (DependencyUnavailableError, TimeoutError, ConnectionError):
                sent = SendOutcome("unknown", error_code="provider_send_unavailable")
            if isinstance(sent, SendOutcome) and sent.outcome == "accepted":
                # Even malformed acceptance or a failed commit must veto resend.
                # Bind a reference only after validation and a successful commit.
                self.send_journal.confirm(tenant_id, prep.message_id, prep.idempotency_key, None)
            if not self._valid_outcome(sent, prep.idempotency_key):
                sent = SendOutcome("unknown", error_code="provider_send_mismatch")
            reference = sent.provider_message_id
            send_finished = self._clock()
            awaiting_lookup = sent.outcome in {"timeout", "unknown"}
            # Keep the lease and intent. A crash during the next round trip
            # must not lose a provider reference already returned by send().
            outcome = self.repository.atomic(
                lambda state: record(state, sent, send_started, send_finished, awaiting_lookup=awaiting_lookup),
                scope=scope,
            )
            if not awaiting_lookup:
                if sent.outcome == "accepted" and reference:
                    self.send_journal.confirm(tenant_id, prep.message_id, prep.idempotency_key, reference)
                return outcome

        lookup_started = self._clock()
        try:
            lookup = self._lookup(tenant_id, prep.message_id, prep.channel, prep.idempotency_key, reference,
                                  sent_timeout=not lookup_only and sent.outcome == "timeout" and not sent.error_code)
        except (DependencyUnavailableError, TimeoutError, ConnectionError):
            lookup = SendOutcome("unknown", error_code="provider_lookup_unavailable")
        lookup_finished = self._clock()
        if lookup.outcome == "accepted" and (not reference or lookup.provider_message_id in (None, reference)):
            self.send_journal.confirm(tenant_id, prep.message_id, prep.idempotency_key, lookup.provider_message_id or reference)
        return self.repository.atomic(lambda state: record(state, lookup, lookup_started, lookup_finished), scope=scope)

    # ---- command transaction helpers -------------------------------------

    def _has_idempotency_receipt(self, context: ActorContext, operation: str, key: str, *, area: str) -> bool:
        """True when ``key`` already has a committed receipt for ``operation``, regardless of body.

        Lets a caller skip re-running a single-use or network external side
        effect (e.g. verifying a one-time channel proof, looking up provider
        status) before handing off to :meth:`_run_command`. ``_run_command``
        alone decides what happens next -- an exact-body replay returns the
        cached response, a conflicting body raises ``409 idempotency_conflict``
        -- and neither path needs, or should re-trigger, the external call.
        """
        if not _KEY_RE.fullmatch(key):
            return False
        receipt_key = (context.tenant_id, context.actor_id, operation, key)
        scope = Scope(context.tenant_id, area=area, command=(context.actor_id, operation, key))
        return self.repository.read(lambda state: receipt_key in state.idempotency, scope=scope)

    def _run_command(
        self,
        context: ActorContext,
        operation: str,
        key: str,
        request: dict[str, Any],
        correlation_id: str,
        mutate: Callable[[StoreState], _Outcome],
        *,
        default_status: int = 200,
        before_idempotency_check: Callable[[StoreState], None] | None = None,
        area: str,
    ) -> ServiceResponse:
        if not _KEY_RE.fullmatch(key):
            raise ValidationError("Idempotency-Key must match the published contract", field_name="Idempotency-Key")
        fingerprint = canonical_hash(request)
        receipt_key = (context.tenant_id, context.actor_id, operation, key)
        scope = Scope(context.tenant_id, area=area, command=(context.actor_id, operation, key))

        def transaction(state: StoreState) -> tuple[_Outcome, bool]:
            if before_idempotency_check is not None:
                # Runs unconditionally, inside the same atomic transaction,
                # before the idempotency replay short-circuit below -- e.g.
                # webhook nonce replay detection must reject a reused nonce
                # even when the rest of the request is an idempotent replay.
                before_idempotency_check(state)
            receipt = state.idempotency.get(receipt_key)
            if receipt:
                if receipt.request_sha256 != fingerprint:
                    raise ConflictError("Idempotency-Key was already used with a different payload", code="idempotency_conflict")
                return _Outcome(receipt.response_value, receipt.response_status, "replay", None, None, receipt.error), True
            outcome = mutate(state)
            self._audit(
                state, context, operation, outcome.aggregate_type, outcome.aggregate_id, outcome.aggregate_version,
                correlation_id, "denied" if outcome.error else "succeeded",
                outcome.error.code if outcome.error else request.get("reason_code"),
            )
            state.idempotency[receipt_key] = IdempotencyReceipt(
                tenant_id=context.tenant_id, actor_id=context.actor_id, operation=operation, key=key,
                request_sha256=fingerprint, response_status=outcome.status, response_value=outcome.value,
                error=outcome.error, completed_at=self._clock(),
            )
            return outcome, False

        try:
            outcome, replayed = self.repository.atomic(transaction, scope=scope)
        except DependencyUnavailableError:
            # A lost commit acknowledgement is ambiguous. Never start another
            # transaction to record a failure for that same command.
            raise
        except DomainError as exc:
            self._audit_failure(context, operation, correlation_id, exc.code)
            raise
        if outcome.error:
            raise outcome.error
        etag = self._etag(outcome.aggregate_version) if outcome.aggregate_version else None
        status = outcome.status or default_status
        return ServiceResponse(outcome.value, status, etag, replayed)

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

    def _emit_status_changed(
        self, state: StoreState, message: Delivery, *, correlation_id: str, causation_id: str | None,
        now: datetime, receipt_id: str | None = None,
    ) -> None:
        # Outbox keys are unique per tenant and producer. An HTTP command
        # key can be reused by a different actor or integration in that tenant.
        self._emit(
            state, event_type="delivery.status_changed", tenant_id=message.tenant_id, aggregate_type="delivery",
            aggregate_id=message.id, aggregate_version=message.version, correlation_id=correlation_id, causation_id=causation_id,
            idempotency_key=f"status-changed:{message.id}:{message.version}", now=now,
            payload={
                "delivery_id": message.id, "publication_id": message.publication_id, "customer_id": message.customer_id,
                "channel": message.channel, "state": message.status, "receipt_id": receipt_id,
                "read_at": wire_time(message.read_at) if message.read_at else None,
            },
        )

    def _suppress(self, state: StoreState, message: Delivery, job: DispatchJob, reason: str, now: datetime, *, final_job_status: str) -> None:
        if message.status not in {"delivered", "expired", "suppressed"}:
            message.status = "expired" if reason == "content_expired" else "suppressed"
            message.suppression_reason = reason
        message.version += 1
        message.updated_at = now
        attempt = DeliveryAttempt(
            id=new_id(), tenant_id=message.tenant_id, message_id=message.id, attempt_no=message.attempt_count + 1,
            provider=CHANNEL_PROVIDER_NAME.get(message.channel, message.channel), outcome="rejected",
            started_at=now, finished_at=now, created_at=now, updated_at=now, error_code=reason,
        )
        state.attempts[(message.tenant_id, attempt.id)] = attempt
        message.attempt_count += 1
        job.status, job.lease_owner, job.lease_until = final_job_status, None, None
        job.updated_at = now
        self._emit_status_changed(state, message, correlation_id=new_id(), causation_id=None, now=now)

    def _fail_job(self, job: DispatchJob, error_code: str, now: datetime, *, max_attempts: int = 5) -> bool:
        job.attempt_count += 1
        job.last_error_code = error_code
        job.lease_owner = None
        job.lease_until = None
        if job.attempt_count >= max_attempts:
            job.status = "dead_letter"
            job.dead_letter_event_id = new_id()
            job.updated_at = now
            return True
        job.status = "retry"
        job.next_attempt_at = now + timedelta(seconds=min(300, 2 ** job.attempt_count))
        job.updated_at = now
        return False

    # ---- authorization, validation and mapping ---------------------------

    def _require_member(self, context: ActorContext) -> None:
        if context.principal_type != "customer" or not context.customer_id or "member" not in context.roles:
            raise ForbiddenError("operation requires a verified member session", code="member_session_required")

    def _authorize_staff(self, context: ActorContext, roles: set[str]) -> None:
        if context.principal_type != "staff" or context.roles.isdisjoint(roles):
            raise ForbiddenError("actor is not authorized for this operation")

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
    def _apply_send_authorization(state: StoreState, message: Delivery) -> None:
        """Carry the send-time decision into the result, even when a different process resolves it."""
        job_id = state.job_by_message.get((message.tenant_id, message.id))
        pending = state.provider_pending.get((message.tenant_id, job_id))
        if pending is not None and not message.is_notice:
            message.last_authorized_at = pending.authorized_at
            message.last_entitlement_decision_id = pending.decision_id

    @staticmethod
    def _remember_reference(message: Delivery, reference: str | None) -> None:
        if not reference:
            return
        if message.provider_message_ref and message.provider_message_ref != reference:
            raise ConflictError("provider reference changed", code="receipt_reference_mismatch")
        message.provider_message_ref = reference

    @staticmethod
    def _report_revoked(state: StoreState, tenant_id: str, publication: PublicationProjection | PublicationSnapshot) -> bool:
        return any((tenant_id, report) in state.revoked_signatures
                   for report in (publication.report_version_id, *publication.report_version_ids))

    @staticmethod
    def _entitlement_denial(state: StoreState, tenant_id: str, customer_id: str, entitlement_id: str,
                            now: datetime, *, contract_id: str | None = None) -> str | None:
        """Local events can veto a stale positive response, never authorize access."""
        right = state.entitlements.get((tenant_id, entitlement_id))
        if right is not None:
            if (right.customer_id != customer_id or contract_id is not None and right.contract_id != contract_id
                    or right.state not in _ACTIVE_ENTITLEMENT_STATES or right.valid_until <= now):
                return "entitlement_not_active"
            contract_id = right.contract_id
        if contract_id is not None and (tenant_id, customer_id, contract_id) in state.terminated_customers:
            return "contract_terminated"
        return None

    def _entitled_until(self, message: Delivery, now: datetime) -> datetime | None:
        tenant_id = message.tenant_id
        try:
            status = self.entitlements.current(tenant_id, message.entitlement_id)
            if (status.entitlement_id == message.entitlement_id and status.customer_id == message.customer_id
                    and status.state in _ACTIVE_ENTITLEMENT_STATES and status.valid_until > now
                    and self.publications.permits(tenant_id, message.publication_id, message.customer_id, message.entitlement_id)):
                return status.valid_until
        except DependencyUnavailableError:
            return None
        return None

    @staticmethod
    def _publication_snapshot(projection: PublicationProjection) -> PublicationSnapshot:
        """Rebuild the original authority contract, including ordered supporting reports."""
        return PublicationSnapshot(
            publication_id=projection.publication_id, report_version_id=projection.report_version_id,
            signature_id=projection.signature_id, recommendation_series_id=projection.recommendation_series_id,
            recommendation_version_id=projection.recommendation_version_id, action=projection.action,
            approved_text=projection.approved_text, body_sha256=projection.body_sha256,
            report_version_ids=tuple(projection.report_version_ids),
            published_at=projection.published_at, valid_until=projection.valid_until,
        )

    @staticmethod
    def _feed_item(projection: PublicationProjection) -> dict[str, Any]:
        return {
            "publication_id": projection.publication_id,
            "recommendation_series_id": projection.recommendation_series_id,
            "recommendation_version_id": projection.recommendation_version_id,
            "action": projection.action,
            "approved_text": projection.approved_text,
            "body_sha256": projection.body_sha256,
            "report_version_ids": list(projection.report_version_ids),
            "published_at": wire_time(projection.published_at),
            "valid_until": wire_time(projection.valid_until),
            "state": projection.state,
            "correction_publication_id": projection.correction_publication_id,
        }

    def _delivery_actions(self, state: StoreState, message: Delivery, context: ActorContext) -> list[str]:
        actions: list[str] = []
        if self._has_role(context, {"delivery_operator"}) and message.status in {"unknown", "queued", "accepted", "failed"}:
            actions.append("reconcile_delivery")
        if (self._has_role(context, {"delivery_supervisor"}) and message.status == "failed"
                and message.expires_at > self._clock()):
            job_id = state.job_by_message.get((message.tenant_id, message.id))
            job = state.jobs.get((message.tenant_id, job_id)) if job_id else None
            if job is not None and job.status == "dead_letter":
                actions.append("redrive_delivery_event")
        return sorted(set(actions))

    @staticmethod
    def _has_role(context: ActorContext, roles: set[str]) -> bool:
        return context.principal_type == "staff" and bool(context.roles & roles)

    @staticmethod
    def _dispatch_channels(state: StoreState, tenant_id: str, customer_id: str) -> list[str]:
        """``legendflow`` is always a destination; other channels require an
        active, service-enabled binding with the matching preference."""
        channels = ["legendflow"]
        for (tenant, _), binding in state.channel_bindings.items():
            if tenant != tenant_id or binding.customer_id != customer_id or binding.channel not in {"line", "sms", "email"}:
                continue
            preference = next(
                (p for (t, _), p in state.preferences.items() if t == tenant_id and p.customer_id == customer_id and p.channel == binding.channel and p.purpose == "service"),
                None,
            )
            allowed, _reason = resolve_delivery_permission(purpose="service", binding=binding, preference=preference)
            if allowed:
                channels.append(binding.channel)
        return channels

    @staticmethod
    def _binding_id_for(state: StoreState, tenant_id: str, customer_id: str, channel: str) -> str | None:
        if channel == "legendflow":
            return None
        for (tenant, _), binding in state.channel_bindings.items():
            if tenant == tenant_id and binding.customer_id == customer_id and binding.channel == channel:
                return binding.id
        return None

    @staticmethod
    def _find_replaced_delivery(state: StoreState, tenant_id: str, original_publication_id: str | None, customer_id: str, channel: str) -> str | None:
        if not original_publication_id:
            return None
        for (tenant, _), message in state.deliveries.items():
            if tenant == tenant_id and not message.is_notice and message.publication_id == original_publication_id and message.customer_id == customer_id and message.channel == channel:
                return message.id
        return None

    def link_correction_deliveries(self, state: StoreState, tenant_id: str, original_publication_id: str, replacement_publication_id: str) -> int:
        """Backfill ``replaces_delivery_id`` when the correction event arrives
        after the replacement publication has already been dispatched."""
        originals = {
            (message.customer_id, message.channel): message.id
            for (tenant, _), message in state.deliveries.items()
            if tenant == tenant_id and not message.is_notice and message.publication_id == original_publication_id
        }
        now = self._clock()
        linked = 0
        for (tenant, _), message in state.deliveries.items():
            if tenant != tenant_id or message.is_notice or message.publication_id != replacement_publication_id:
                continue
            original_id = originals.get((message.customer_id, message.channel))
            if original_id is not None and message.replaces_delivery_id != original_id:
                message.replaces_delivery_id = original_id
                message.version += 1
                message.updated_at = now
                linked += 1
        return linked

    @staticmethod
    def _notice_digest(original: Delivery, publication: PublicationProjection) -> str:
        # No investment advice, report body, contact data or replacement link.
        return canonical_hash({
            "kind": publication.state, "original": original.id,
            "decision": publication.withdrawal_record_id or publication.correction_publication_id,
            "report_version_id": publication.report_version_id,
        })

    def _valid_notice(self, state: StoreState, message: Delivery) -> bool:
        tenant = message.tenant_id
        original = state.deliveries.get((tenant, message.replaces_delivery_id))
        publication = state.publications.get((tenant, message.publication_id))
        return bool(
            original and publication and original.purpose == "service"
            and original.status in {"sent", "delivered"} and message.channel == "legendflow"
            and (original.publication_id, original.customer_id, original.recipient_id, original.entitlement_id)
            == (message.publication_id, message.customer_id, message.recipient_id, message.entitlement_id)
            and publication.state in {"withdrawn", "corrected"}
            and (publication.withdrawal_record_id or publication.correction_publication_id)
            and message.purpose == publication.state + "_notice"
            and message.rendered_sha256 == self._notice_digest(original, publication)
        )

    def queue_notices(self, state: StoreState, publication: PublicationProjection,
                      correlation_id: str, event_id: str) -> None:
        """One necessary in-account notice per affected recipient, including former members."""
        tenant = publication.tenant_id
        now = self._clock()
        for original in list(state.deliveries.values()):
            if (original.tenant_id != tenant or original.publication_id != publication.publication_id
                    or original.purpose != "service" or original.status not in {"sent", "delivered"}):
                continue
            purpose = publication.state + "_notice"
            key = f"{purpose}:{original.publication_id}:{original.recipient_id}"
            if (tenant, key) in state.delivery_by_idempotency_key:
                continue
            notice = Delivery(
                id=new_id(), tenant_id=tenant, version=1, created_at=now, updated_at=now,
                publication_id=original.publication_id, recipient_id=original.recipient_id,
                customer_id=original.customer_id, entitlement_id=original.entitlement_id,
                channel="legendflow", purpose=purpose, replaces_delivery_id=original.id,
                rendered_sha256=self._notice_digest(original, publication),
                rendered_asset_id=publication.report_version_id, provider_idempotency_key=key,
                expires_at=datetime.max.replace(tzinfo=timezone.utc),
                last_entitlement_decision_id=original.last_entitlement_decision_id,
            )
            state.deliveries[tenant, notice.id] = notice
            state.delivery_by_idempotency_key[tenant, key] = notice.id
            self._queue_job(state, notice, now)
            self._emit_status_changed(state, notice, correlation_id=correlation_id, causation_id=event_id, now=now)

    def _queue_job(self, state: StoreState, message: Delivery, now: datetime) -> None:
        tenant = message.tenant_id
        self.send_journal.reserve(tenant, message.id, message.provider_idempotency_key)
        job = DispatchJob(id=new_id(), tenant_id=tenant, version=1, created_at=now, updated_at=now,
                          message_id=message.id, status="pending")
        state.jobs[tenant, job.id] = job
        state.job_by_message[tenant, message.id] = job.id

    def resume_held(self, state: StoreState, tenant: str, entitlement_id: str,
                    correlation_id: str, event_id: str) -> None:
        """Requeue only unsent temporary holds. A worker still checks live authority."""
        right = state.entitlements[tenant, entitlement_id]
        now = self._clock()
        if self._entitlement_denial(state, tenant, right.customer_id, entitlement_id, now):
            return
        for (owner, _), message in state.deliveries.items():
            if (owner != tenant or message.customer_id != right.customer_id or message.is_notice
                    or message.entitlement_id != entitlement_id or message.status != "suppressed"
                    or message.suppression_reason not in {"entitlement_not_active", "entitlement_revoked"}
                    or message.attempt_count != 1 or message.expires_at <= now or message.provider_message_ref):
                continue
            projection = state.publications.get((tenant, message.publication_id))
            if not projection or projection.state != "published" or self._report_revoked(state, tenant, projection):
                continue
            job_id = state.job_by_message.get((tenant, message.id))
            if job_id:
                job = state.jobs[tenant, job_id]
                if job.status != "cancelled" or (tenant, job_id) in state.provider_pending:
                    continue
                job.status, job.updated_at, job.next_attempt_at = "pending", now, now
                job.version += 1
            else:
                self._queue_job(state, message, now)
            message.status, message.suppression_reason, message.updated_at = "queued", None, now
            message.version += 1
            self._emit_status_changed(state, message, correlation_id=correlation_id, causation_id=event_id, now=now)

    def cancel_queued_deliveries(self, state: StoreState, tenant_id: str, publication_id: str, reason: str) -> int:
        """Cancel any delivery that has not yet reached the provider for ``publication_id``.

        Unresolved sends keep their lookup job. The publication's withdrawal
        prevents any subsequent send even if lookup confirms a failure.
        """
        now = self._clock()
        cancelled = 0
        for (tenant, _), message in state.deliveries.items():
            if tenant != tenant_id or message.publication_id != publication_id or message.status not in {"queued", "failed"}:
                continue
            job_id = state.job_by_message.get((tenant_id, message.id))
            job = state.jobs.get((tenant_id, job_id)) if job_id else None
            if job is None or job.status not in {"pending", "retry", "leased"} or (tenant_id, job.id) in state.provider_pending:
                continue
            if self.send_journal.requires_lookup(tenant_id, message.id, message.provider_idempotency_key,
                                                 self._send_generation(state, message)):
                continue
            self._suppress(state, message, job, reason, now, final_job_status="cancelled")
            cancelled += 1
        return cancelled

    def _verify_webhook_signature(self, timestamp: str, nonce: str, method: str, path: str, raw_body: bytes, signature: str, secret: bytes) -> None:
        """Pure HMAC/timestamp check; never burns the nonce.

        The nonce is only recorded once inside the same transaction that
        commits the business write (see ``receive_message_receipt``), so a
        request that fails body/idempotency validation never permanently
        wastes a single-use nonce.
        """
        if not _TIMESTAMP_RE.fullmatch(timestamp):
            raise UnauthorizedError("webhook timestamp is malformed", code="webhook_timestamp_invalid")
        skew = abs(int(self._clock().timestamp()) - int(timestamp))
        if skew > _WEBHOOK_WINDOW_SECONDS:
            raise UnauthorizedError("webhook timestamp is outside the allowed window", code="webhook_timestamp_expired")
        material = f"{timestamp}\n{nonce}\n{method.upper()}\n{path}\n{sha256(raw_body).hexdigest()}".encode("utf-8")
        expected = hmac.new(secret, material, sha256).hexdigest()
        if not hmac.compare_digest(expected, signature.strip().lower()):
            raise UnauthorizedError("webhook signature is invalid", code="webhook_signature_invalid")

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
                action=action, aggregate_type=aggregate_type, aggregate_id=aggregate_id, aggregate_version=aggregate_version,
                correlation_id=correlation_id, result=result, reason_code=reason_code, recorded_at=self._clock(),
            )
        )

    def _audit_failure(self, context: ActorContext, action: str, correlation_id: str | None, code: str, *, result: str = "failed") -> None:
        def record(state: StoreState) -> None:
            self._audit(state, context, action, "delivery", None, None, correlation_id or new_id(), result, code)

        self.repository.atomic(record, scope=Scope(context.tenant_id, area="audit_only"))
