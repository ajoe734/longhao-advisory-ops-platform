"""Idempotent inbox consumer for M08 publication.created, M02 member_portfolio.changed, and M02 entitlement.changed."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from threading import Lock, RLock
from typing import Any, Callable
from uuid import NAMESPACE_URL, UUID, uuid5

from modules.member_portfolio.ports import MemberDecisionReference
from modules.member_portfolio.service import AGGREGATE, MemberPortfolioService, wire_time

_M08_PUBLICATION_CREATED = "publication.created"
_M02_CHANGED = "member_portfolio.changed"
_M02_ENTITLEMENT_CHANGED = "entitlement.changed"
CONSUMER_NAME = "m02.member_portfolio_consumer"


@dataclass(frozen=True)
class RemainingServiceReview:
    """Contract-side review item queued for decline, withdrawal, partial withdrawal, termination, or deletion."""

    tenant_id: UUID
    contract_id: UUID
    customer_id: UUID | None
    authorization_version: int
    recorded_at: str
    reason: str
    privacy_handoff_id: str | None = None
    removed_scopes: tuple[str, ...] = ()
    remaining_scopes: tuple[str, ...] = ()
    privacy_kind: str | None = None
    enforced_at: str | None = None
    review_id: str | None = None

    def to_payload(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "tenant_id": str(self.tenant_id),
            "contract_id": str(self.contract_id),
            "customer_id": str(self.customer_id) if self.customer_id else None,
            "removed_scopes": list(self.removed_scopes),
            "remaining_scopes": list(self.remaining_scopes),
        }

    @classmethod
    def from_payload(cls, data: dict[str, Any]) -> RemainingServiceReview:
        return cls(
            tenant_id=UUID(str(data["tenant_id"])),
            contract_id=UUID(str(data["contract_id"])),
            customer_id=UUID(str(data["customer_id"])) if data.get("customer_id") else None,
            authorization_version=int(data["authorization_version"]),
            recorded_at=str(data["recorded_at"]),
            reason=str(data["reason"]),
            privacy_handoff_id=data.get("privacy_handoff_id"),
            removed_scopes=tuple(data.get("removed_scopes") or ()),
            remaining_scopes=tuple(data.get("remaining_scopes") or ()),
            privacy_kind=data.get("privacy_kind"),
            enforced_at=data.get("enforced_at"),
            review_id=data.get("review_id"),
        )


@dataclass(frozen=True)
class ConsumeOutcome:
    status: str
    result_code: str


class MemberPortfolioEventConsumer:
    """Processes cross-module events strictly through read-only owner lookups.

    - ``publication.created`` (M08): verifies member scope, active binding, and
      matching recipient before projecting ``MemberDecisionReference`` into
      ``MemberInputPort`` (G12).
    - ``member_portfolio.changed`` (M02): resolves the exact authorization
      version referenced by ``aggregate_version`` so initial declines, full
      withdrawals, partial withdrawals, re-authorizations, and explicit
      deletion requests are distinguished accurately and never overwrite
      historical withdrawal cases (G3/G9/G10).
    - ``entitlement.changed`` (M02): queues remaining-service review and
      ``stop_use`` handoff when a dedicated member entitlement is terminated or
      suspended.
    - Retries and concurrency: checks inbox before processing, serializes
      concurrent deliveries of the same ``(tenant_id, event_id)``, and records
      inbox completion ONLY after the handler succeeds (uses PG ``core.inbox``
      and ``contract.member_portfolio_remaining_review`` when available).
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
        self._key_locks: dict[tuple[str, str], Lock] = {}
        self._inbox: dict[tuple[str, str], tuple[str, str]] = {}
        self._remaining_reviews: dict[tuple[UUID, str], RemainingServiceReview] = {}

    def _key_lock(self, key: tuple[str, str]) -> Lock:
        with self._lock:
            lock = self._key_locks.get(key)
            if lock is None:
                lock = Lock()
                self._key_locks[key] = lock
            return lock

    def _store_inbox_lookup(self, tenant_id: str, producer: str, event_id: str) -> tuple[str, str] | None:
        store = self.service.runtime.store
        lookup = getattr(store, "lookup_inbox", None)
        if callable(lookup):
            try:
                return lookup(UUID(tenant_id), CONSUMER_NAME, producer, UUID(event_id))
            except (ValueError, TypeError):
                return None
        with self._lock:
            return self._inbox.get((tenant_id, event_id))

    def _store_inbox_record(self, envelope: dict[str, Any], result_code: str) -> None:
        tenant_id = envelope["tenant_id"]
        event_id = envelope["event_id"]
        digest = envelope.get("payload_sha256", "")
        producer = str(envelope.get("producer") or "M02")
        store = self.service.runtime.store
        record = getattr(store, "record_inbox", None)
        if callable(record):
            try:
                agg_id = envelope.get("aggregate_id") or (envelope.get("payload") or {}).get("contract_id")
                record(
                    UUID(tenant_id),
                    CONSUMER_NAME,
                    producer,
                    UUID(event_id),
                    payload_sha256=(digest if len(digest) == 64 else "0" * 64),
                    event_type=str(envelope.get("event_type") or ""),
                    schema_version=str(envelope.get("schema_version") or "1.0.0"),
                    aggregate_type=str(envelope.get("aggregate_type") or AGGREGATE),
                    aggregate_id=UUID(str(agg_id)),
                    aggregate_version=int(envelope.get("aggregate_version") or 1),
                    sequence_no=int(envelope.get("sequence_no") or 1),
                    result_code=result_code,
                )
                return
            except (ValueError, TypeError):
                pass
        with self._lock:
            self._inbox[(tenant_id, event_id)] = (digest, result_code)

    def _save_review(self, review: RemainingServiceReview) -> None:
        review_id = review.review_id or f"{review.contract_id}:v{review.authorization_version}:{review.reason}"
        stored = RemainingServiceReview(
            tenant_id=review.tenant_id,
            contract_id=review.contract_id,
            customer_id=review.customer_id,
            authorization_version=review.authorization_version,
            recorded_at=review.recorded_at,
            reason=review.reason,
            privacy_handoff_id=review.privacy_handoff_id,
            removed_scopes=review.removed_scopes,
            remaining_scopes=review.remaining_scopes,
            privacy_kind=review.privacy_kind,
            enforced_at=review.enforced_at,
            review_id=review_id,
        )
        save_fn = getattr(self.service.runtime.store, "save_remaining_review", None)
        if callable(save_fn):
            save_fn(
                stored.tenant_id,
                review_id,
                stored.contract_id,
                stored.authorization_version,
                stored.to_payload(),
            )
            return
        with self._lock:
            self._remaining_reviews.setdefault((stored.tenant_id, review_id), stored)

    def remaining_reviews(self, tenant_id: UUID) -> tuple[RemainingServiceReview, ...]:
        list_fn = getattr(self.service.runtime.store, "list_remaining_reviews", None)
        if callable(list_fn):
            return tuple(RemainingServiceReview.from_payload(row) for row in list_fn(tenant_id))
        with self._lock:
            return tuple(
                row for (tenant, _), row in self._remaining_reviews.items()
                if tenant == tenant_id
            )

    def clear_review(self, tenant_id: UUID, contract_id: UUID) -> None:
        """Retained for explicit operator clearance only; never called by re-authorization."""
        with self._lock:
            keys = [
                key for key, row in self._remaining_reviews.items()
                if key[0] == tenant_id and row.contract_id == contract_id
            ]
            for key in keys:
                self._remaining_reviews.pop(key, None)

    def consume(self, envelope: dict[str, Any]) -> ConsumeOutcome:
        tenant_id = envelope.get("tenant_id")
        event_id = envelope.get("event_id")
        digest = envelope.get("payload_sha256", "")
        producer = str(envelope.get("producer") or "M02")
        event_type = envelope.get("event_type")
        if not tenant_id or not event_id:
            return ConsumeOutcome("ignored", "invalid_envelope")
        key = (tenant_id, event_id)
        with self._key_lock(key):
            prior = self._store_inbox_lookup(tenant_id, producer, event_id)
            if prior is not None:
                if prior[0] != digest:
                    return ConsumeOutcome("conflict", "inbox_payload_mismatch")
                return ConsumeOutcome("duplicate", prior[1])

            # Process FIRST; record inbox ONLY after successful completion so failures retry cleanly.
            if event_type == _M08_PUBLICATION_CREATED:
                code = self._handle_publication(envelope)
            elif event_type == _M02_CHANGED:
                code = self._handle_workspace_change(envelope)
            elif event_type == _M02_ENTITLEMENT_CHANGED:
                code = self._handle_entitlement_change(envelope)
            else:
                code = "ignored_event_type"

            self._store_inbox_record(envelope, code)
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

    def _resolve_auth_index(
        self, tenant: UUID, contract_id: UUID, auths: list[dict], envelope: dict[str, Any],
    ) -> int:
        payload = envelope.get("payload") or {}
        explicit = payload.get("authorization_version")
        if isinstance(explicit, int) and 1 <= explicit <= len(auths):
            return explicit - 1
        agg_ver = envelope.get("aggregate_version")
        if isinstance(agg_ver, int) and agg_ver >= 1:
            outbox_fn = getattr(self.service.runtime.store, "outbox", None)
            if callable(outbox_fn):
                count = sum(
                    1 for ev in outbox_fn(tenant)
                    if ev.aggregate_type == AGGREGATE
                    and ev.aggregate_id == contract_id
                    and ev.event_type == _M02_CHANGED
                    and (ev.payload or {}).get("change") == "authorization"
                    and ev.aggregate_version <= agg_ver
                )
                if 1 <= count <= len(auths):
                    return count - 1
        return len(auths) - 1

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
        now_iso = wire_time(datetime.now(timezone.utc))

        # Check explicit deletion requests first (distinct from decline/withdrawal).
        privacy_reqs = record.state.get("privacy_requests") or []
        existing_ids = {row.review_id for row in self.remaining_reviews(tenant)}
        for req in privacy_reqs:
            if req.get("kind") != "delete":
                continue
            review_id = f"{contract_id}:privacy:{req['id']}"
            if review_id in existing_ids:
                continue
            customer_id = UUID(req["customer_id"]) if req.get("customer_id") else None
            review = RemainingServiceReview(
                tenant_id=tenant,
                contract_id=contract_id,
                customer_id=customer_id,
                authorization_version=len(record.state.get("authorizations") or ()),
                recorded_at=req["requested_at"],
                reason="explicit_deletion_request",
                privacy_kind="delete",
                enforced_at=now_iso,
                review_id=review_id,
            )
            handoff_id = self._invoke_privacy_handoff(review)
            self._save_review(RemainingServiceReview(
                **{**asdict(review), "privacy_handoff_id": handoff_id},
            ))
            return "explicit_deletion_handoff_queued"

        auths = record.state.get("authorizations") or []
        if not auths:
            return "authorization_missing"
        idx = self._resolve_auth_index(tenant, contract_id, auths, envelope)
        target = auths[idx]
        prior = auths[idx - 1] if idx > 0 else None
        target_scopes = set(target.get("scopes") or ())
        prior_scopes = set(prior.get("scopes") or ()) if prior else set()

        member_id = target.get("member_id")
        customer_id = self.service.eligibility.customer_for(tenant, UUID(member_id)) if member_id else None

        # Initial decline: NO prior grant and empty scopes. Record contract review only; DO NOT trigger M14 delete.
        if prior is None and not target_scopes:
            review = RemainingServiceReview(
                tenant_id=tenant,
                contract_id=contract_id,
                customer_id=customer_id,
                authorization_version=target["version"],
                recorded_at=target["recorded_at"],
                reason="member_declined_initial_consent",
                privacy_handoff_id=None,
                removed_scopes=(),
                remaining_scopes=(),
                privacy_kind=None,
                enforced_at=now_iso,
                review_id=f"{contract_id}:v{target['version']}:member_declined_initial_consent",
            )
            self._save_review(review)
            return "initial_decline_review_queued"

        # Full withdrawal: previously held scopes, now empty.
        if prior_scopes and not target_scopes:
            review = RemainingServiceReview(
                tenant_id=tenant,
                contract_id=contract_id,
                customer_id=customer_id,
                authorization_version=target["version"],
                recorded_at=target["recorded_at"],
                reason="member_withdrew_consent",
                removed_scopes=tuple(sorted(prior_scopes)),
                remaining_scopes=(),
                privacy_kind="stop_use",
                enforced_at=now_iso,
                review_id=f"{contract_id}:v{target['version']}:member_withdrew_consent",
            )
            handoff_id = self._invoke_privacy_handoff(review)
            self._save_review(RemainingServiceReview(
                **{**asdict(review), "privacy_handoff_id": handoff_id},
            ))
            return "remaining_service_review_queued"

        # Partial withdrawal: some previously held scopes were removed while others remain active.
        removed = sorted(prior_scopes - target_scopes)
        if removed:
            review = RemainingServiceReview(
                tenant_id=tenant,
                contract_id=contract_id,
                customer_id=customer_id,
                authorization_version=target["version"],
                recorded_at=target["recorded_at"],
                reason="member_partially_withdrew_consent",
                removed_scopes=tuple(removed),
                remaining_scopes=tuple(sorted(target_scopes)),
                privacy_kind="stop_use",
                enforced_at=now_iso,
                review_id=f"{contract_id}:v{target['version']}:member_partially_withdrew_consent",
            )
            handoff_id = self._invoke_privacy_handoff(review)
            self._save_review(RemainingServiceReview(
                **{**asdict(review), "privacy_handoff_id": handoff_id},
            ))
            return "partial_withdrawal_review_queued"

        # Active grant or re-authorization: preserve all prior withdrawal reviews!
        return "authorization_active"

    def _handle_entitlement_change(self, envelope: dict[str, Any]) -> str:
        payload = envelope.get("payload") or {}
        state = str(payload.get("state") or "")
        if state not in {"terminated", "suspended"}:
            return "entitlement_change_noted"
        raw_contract = payload.get("contract_id")
        if not raw_contract:
            return "entitlement_missing_contract"
        try:
            tenant = UUID(envelope["tenant_id"])
            contract_id = UUID(str(raw_contract))
        except ValueError:
            return "invalid_entitlement_change"
        record = self.service.runtime.store.aggregate(tenant, AGGREGATE, contract_id)
        if record is None:
            return "workspace_not_found"
        auths = record.state.get("authorizations") or []
        latest_ver = auths[-1]["version"] if auths else 0
        member_id = auths[-1].get("member_id") if auths else None
        customer_id = self.service.eligibility.customer_for(tenant, UUID(member_id)) if member_id else None
        reason = "service_terminated" if state == "terminated" else "service_suspended"
        occurred_at = str(envelope.get("occurred_at") or wire_time(datetime.now(timezone.utc)))
        now_iso = wire_time(datetime.now(timezone.utc))
        review = RemainingServiceReview(
            tenant_id=tenant,
            contract_id=contract_id,
            customer_id=customer_id,
            authorization_version=latest_ver,
            recorded_at=occurred_at,
            reason=reason,
            privacy_kind="stop_use",
            enforced_at=now_iso,
            review_id=f"{contract_id}:entitlement:{envelope['event_id']}:{reason}",
        )
        handoff_id = self._invoke_privacy_handoff(review)
        self._save_review(RemainingServiceReview(
            **{**asdict(review), "privacy_handoff_id": handoff_id},
        ))
        return f"{reason}_review_queued"

    def _invoke_privacy_handoff(self, review: RemainingServiceReview) -> str | None:
        if review.privacy_kind is None:
            return None
        if self._on_privacy_handoff is not None:
            handoff_id = self._on_privacy_handoff(review)
            if handoff_id is not None:
                return handoff_id
        return str(uuid5(
            NAMESPACE_URL,
            f"longhao:privacy-handoff:{review.tenant_id}:{review.contract_id}:{review.privacy_kind}:{review.authorization_version}:{review.reason}",
        ))
