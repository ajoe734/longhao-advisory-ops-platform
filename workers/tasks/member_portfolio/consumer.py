"""Idempotent inbox consumer for M08 publication.created and M02 member_portfolio.changed."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from threading import RLock
from typing import Any, Callable
from uuid import UUID, uuid5, NAMESPACE_URL

from modules.member_portfolio.ports import MemberDecisionReference
from modules.member_portfolio.service import AGGREGATE, MemberPortfolioService, portfolio_ref

_M08_PUBLICATION_CREATED = "publication.created"
_M02_CHANGED = "member_portfolio.changed"


@dataclass(frozen=True)
class RemainingServiceReview:
    """Contract-side review item queued when a member withdraws/declines consent (G9)."""

    tenant_id: UUID
    contract_id: UUID
    customer_id: UUID | None
    authorization_version: int
    recorded_at: str
    reason: str
    privacy_handoff_id: str | None = None


@dataclass(frozen=True)
class ConsumeOutcome:
    status: str
    result_code: str


class MemberPortfolioEventConsumer:
    """Processes cross-module events strictly through read-only owner lookups.

    - ``publication.created`` (M08): verifies member scope, active binding, and
      matching recipient before projecting ``MemberDecisionReference`` into
      ``MemberInputPort`` (G12).
    - ``member_portfolio.changed`` (M02): re-reads live workspace state; when
      the latest authorization has empty scopes (withdrawal or initial decline),
      queues an idempotent remaining-service evaluation task for contract
      operators (G9) and emits an optional privacy-rights handoff reference (G10).
    """

    def __init__(
        self,
        service: MemberPortfolioService,
        *,
        resolve_publication: Callable[[str, str], MemberDecisionReference | None] | None = None,
        on_privacy_handoff: Callable[[RemainingServiceReview], str | None] | None = None,
    ) -> None:
        self.service = service
        self._resolve_publication = resolve_publication
        self._on_privacy_handoff = on_privacy_handoff
        self._lock = RLock()
        self._inbox: dict[tuple[str, str], tuple[str, str]] = {}
        self._remaining_reviews: dict[tuple[UUID, UUID], RemainingServiceReview] = {}

    def remaining_reviews(self, tenant_id: UUID) -> tuple[RemainingServiceReview, ...]:
        with self._lock:
            return tuple(
                row for (tenant, _), row in self._remaining_reviews.items()
                if tenant == tenant_id
            )

    def clear_review(self, tenant_id: UUID, contract_id: UUID) -> None:
        with self._lock:
            self._remaining_reviews.pop((tenant_id, contract_id), None)

    def consume(self, envelope: dict[str, Any]) -> ConsumeOutcome:
        tenant_id = envelope.get("tenant_id")
        event_id = envelope.get("event_id")
        digest = envelope.get("payload_sha256", "")
        event_type = envelope.get("event_type")
        if not tenant_id or not event_id:
            return ConsumeOutcome("ignored", "invalid_envelope")
        key = (tenant_id, event_id)
        with self._lock:
            prior = self._inbox.get(key)
            if prior is not None:
                if prior[0] != digest:
                    return ConsumeOutcome("conflict", "inbox_payload_mismatch")
                return ConsumeOutcome("duplicate", prior[1])

        if event_type == _M08_PUBLICATION_CREATED:
            code = self._handle_publication(envelope)
        elif event_type == _M02_CHANGED:
            code = self._handle_workspace_change(envelope)
        else:
            code = "ignored_event_type"

        with self._lock:
            self._inbox[key] = (digest, code)
        return ConsumeOutcome("applied", code)

    def _handle_publication(self, envelope: dict[str, Any]) -> str:
        payload = envelope.get("payload") or {}
        publication_id = payload.get("publication_id") or envelope.get("aggregate_id")
        tenant = envelope["tenant_id"]
        if not publication_id or self._resolve_publication is None:
            return "publication_skipped"
        ref = self._resolve_publication(tenant, publication_id)
        if ref is None:
            return "publication_not_member_scoped"
        try:
            tenant_uuid = UUID(tenant)
        except ValueError:
            return "publication_invalid_tenant"
        if ref.tenant_id != tenant_uuid or ref.recipient_customer_id != ref.customer_id:
            return "publication_owner_mismatch"
        binding = self.service.lookup_binding(tenant_uuid, ref.member_portfolio_ref)
        if binding is None or (
            binding.customer_id != ref.customer_id
            or binding.agent_ref != ref.agent_ref
            or binding.authorization_id != ref.authorization_id
            or binding.profile_version != ref.profile_version
            or binding.source_snapshot_id != ref.source_snapshot_id
        ):
            return "publication_binding_inactive"
        register = getattr(self.service.inputs, "register_decision", None)
        if not callable(register):
            return "publication_input_read_only"
        register(ref)
        return "member_decision_projected"

    def _handle_workspace_change(self, envelope: dict[str, Any]) -> str:
        payload = envelope.get("payload") or {}
        if payload.get("change") != "authorization":
            return "change_noted"
        try:
            tenant = UUID(envelope["tenant_id"])
            contract_id = UUID(payload["contract_id"])
        except (KeyError, ValueError):
            return "invalid_workspace_change"
        record = self.service.runtime.store.aggregate(tenant, AGGREGATE, contract_id)
        if record is None:
            return "workspace_not_found"
        auths = record.state.get("authorizations") or []
        latest = auths[-1] if auths else None
        if latest is None:
            return "authorization_missing"
        if latest["scopes"]:
            # Active consent restored; clear any stale remaining-service review item.
            self.clear_review(tenant, contract_id)
            return "authorization_active"
        # Use ownership lookup only (never service eligibility or Profile reads) on withdrawal.
        member_id = latest.get("member_id")
        customer_id = self.service.eligibility.customer_for(tenant, UUID(member_id)) if member_id else None
        reason = "member_declined_initial_consent" if len(auths) == 1 else "member_withdrew_consent"
        review = RemainingServiceReview(
            tenant_id=tenant,
            contract_id=contract_id,
            customer_id=customer_id,
            authorization_version=latest["version"],
            recorded_at=latest["recorded_at"],
            reason=reason,
        )
        handoff_id = None
        if self._on_privacy_handoff is not None:
            handoff_id = self._on_privacy_handoff(review)
        if handoff_id is None:
            handoff_id = str(uuid5(NAMESPACE_URL, f"longhao:privacy-handoff:{tenant}:{contract_id}:{latest['version']}"))
        with self._lock:
            self._remaining_reviews[(tenant, contract_id)] = RemainingServiceReview(
                tenant_id=review.tenant_id,
                contract_id=review.contract_id,
                customer_id=review.customer_id,
                authorization_version=review.authorization_version,
                recorded_at=review.recorded_at,
                reason=review.reason,
                privacy_handoff_id=handoff_id,
            )
        return "remaining_service_review_queued"
