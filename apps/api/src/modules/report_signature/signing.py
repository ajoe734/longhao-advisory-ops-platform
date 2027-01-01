"""S07.1 batches and the S07.2 view of one signature, on the existing M07 commands.

A batch is a frozen list of exact packages. Each package still gets its own signature request, so one
changed or failed item never carries another. Nothing here signs, verifies or publishes by itself.
"""
from __future__ import annotations

import inspect
from datetime import datetime
from typing import Any, Callable
from uuid import NAMESPACE_URL, uuid5

from .domain import (
    ActorContext, ConflictError, DependencyUnavailableError, DomainError, NotFoundError, PreconditionRequiredError,
    ReportVersion, SignatureRequest, ValidationError, canonical_hash, require_uuid, wire_time,
)
from .repository import StoreState
from .service import _KEY_RE, _SHA_RE, ReportSignatureService, ServiceResponse, _CommandReceipt

QUERY = "query_original_signature"
REVERIFY = "reverify_analyst_signature"
BATCH = "request_signing_batch"
BATCH_RESERVATION = "reserve_signing_batch"
MAX_ITEMS = 20
_ITEM_FIELDS = {"report_version_id", "version", "report_content_sha256", "bundle_manifest_sha256", "required_review_ids"}
# Why a decision stays out of this batch. "not_reviewed" is the signer's own choice, the rest is also checked by the server.
EXCLUSIONS = {
    "not_reviewed", "content_changed", "review_incomplete", "source_changed", "expired", "not_applicable",
    "insufficient_data", "signature_pending", "not_eligible", "research_blocked",
}
_ESTABLISHED = {"signed", "verified", "completed"}
_NOT_ESTABLISHED = {"failed", "rejected", "cancelled"}


class SigningBatchChanged(ConflictError):
    """Nothing was signed. The signer reads the changed items again and confirms a new list."""

    code = "signing_batch_changed"

    def __init__(self, items: list[dict[str, str]]) -> None:
        super().__init__("some items changed after they were confirmed", code=self.code)
        self.items = items


OBSERVATION = "signature_provider_observation"


def observe(
    state: StoreState, request: SignatureRequest, actor_id: str, source: str, result: str, now: datetime,
    *, callback: dict[str, Any] | None = None,
) -> None:
    """Persist provider facts alongside command receipts. Audit history alone is not loaded on restart."""
    key = f"{source}:{request.id}:{request.version}"
    value = {"source": source, "provider_state": result, "observed_at": wire_time(now)}
    if callback is not None:
        # Retain the evidence references for reconciliation, never the provider's subject or redirect URL.
        value.update({field: callback[field] for field in (
            "event_id", "provider_session_ref", "report_content_sha256", "bundle_manifest_sha256",
            "signed_asset_id", "verification_evidence_asset_id", "signed_file_sha256", "signed_at",
            "certificate_chain_asset_id", "trusted_timestamp_asset_id",
        ) if field in callback})
    state.idempotency[request.tenant_id, actor_id, OBSERVATION, key] = _CommandReceipt(
        aggregate_id=request.id, tenant_id=request.tenant_id, actor_id=actor_id, operation=OBSERVATION,
        key=key, request_sha256=canonical_hash(value), response_status=200, response_value=value,
        error=None, completed_at=now, aggregate_version=request.version,
    )


def _facts(state: StoreState, request: SignatureRequest) -> set[str]:
    facts = set()
    for row in state.idempotency.values():
        if (not isinstance(row, _CommandReceipt) or row.tenant_id != request.tenant_id
                or row.aggregate_id != request.id or row.operation not in {QUERY, OBSERVATION}):
            continue
        value = row.response_value
        if ref := value.get("provider_session_ref"):
            # A callback cannot bind the session. Only a request-specific provider lookup can do so.
            if request.provider_transaction_id is None:
                if value["provider_state"] == "verified":
                    facts.add("unbound_success")
                continue
            if request.provider_transaction_id != ref:
                if value["provider_state"] == "verified":
                    facts.add("payload_mismatch")
                continue
            version = state.versions[request.tenant_id, request.report_version_id]
            if (value["report_content_sha256"] != version.report_content_sha256
                    or value["bundle_manifest_sha256"] != request.bundle_sha256
                    or request.bundle_sha256 != version.bundle_manifest_sha256):
                facts.add("payload_mismatch")
        if (value["provider_state"] != "not_found" or value.get("result") != "unknown"
                or request.manual_review_flagged_at is not None):
            facts.add(value["provider_state"])
    return facts


def may_reverify(state: StoreState, request: SignatureRequest, body: dict[str, Any], receipt: _CommandReceipt) -> bool:
    """Only a new, established lookup can unlock an identical quarantined success."""
    return (
        request.status == "pending" and request.manual_review_flagged_at is None
        and body["verification_result"] == "verified" and request.provider_transaction_id == body["provider_session_ref"]
        and not contradicted(state, request)
        and any(
            isinstance(row, _CommandReceipt) and row.tenant_id == request.tenant_id
            and row.aggregate_id == request.id and row.operation == QUERY
            and row.response_value["result"] == "established" and row.aggregate_version == request.version > receipt.aggregate_version
            for row in state.idempotency.values()
        )
    )


def late_success(request: SignatureRequest, result: str | None) -> bool:
    """A lookup started on a pending request and came back after another writer closed it."""
    return request.status in {"failed", "expired"} and result in _ESTABLISHED


def established(state: StoreState, request: SignatureRequest) -> bool:
    return bool(_facts(state, request) & _ESTABLISHED)


def denied_by_provider(state: StoreState, request: SignatureRequest) -> bool:
    return bool(_facts(state, request) & (_NOT_ESTABLISHED | {"not_found"}))


def contradicted(state: StoreState, request: SignatureRequest) -> bool:
    facts = _facts(state, request)
    return "payload_mismatch" in facts or bool(facts & (_ESTABLISHED | {"unbound_success"})) and (
        denied_by_provider(state, request)
        or (request.status in {"failed", "expired"} and request.manual_review_flagged_at is not None)
    )


def unresolved_conflict(state: StoreState, version: ReportVersion) -> bool:
    return any(row.tenant_id == version.tenant_id and row.report_version_id == version.id
               and row.manual_review_flagged_at is not None and contradicted(state, row)
               for row in state.signature_requests.values())


def batch_request_id(batch_id: str, number: int) -> str:
    """The id an item's request is stored under. A request sent any other way never has it."""
    return str(uuid5(NAMESPACE_URL, f"longhao:signing-batch-item:{batch_id}:{number}"))


class SigningDesk:
    def __init__(self, service: ReportSignatureService) -> None:
        self.service = service

    # ---- the original request -------------------------------------------

    def query_original(
        self, context: ActorContext, report_version_id: str, signature_request_id: str, *, idempotency_key: str, correlation_id: str | None = None,
        recheck: Callable[[], Any] | None = None,
    ) -> ServiceResponse:
        """Ask the provider about the one request already sent. This never opens a second session.

        UC-21 passes `recheck` to repeat its duty check after the provider answered and before
        anything is stored. It may also trace a request that already failed, and an answer that
        changes nothing stays in its own history.
        """
        service = self.service
        service._authorize_staff(context, {"analyst_signer", "compliance_reviewer"})
        report_version_id = require_uuid(report_version_id, "report_version_id")
        if not _KEY_RE.fullmatch(idempotency_key):
            raise PreconditionRequiredError("Idempotency-Key must match the published contract", code="idempotency_key_required")
        correlation_id = service._correlation(correlation_id)
        signature_request_id = require_uuid(signature_request_id, "signature_request_id")
        fingerprint = canonical_hash({"report_version_id": report_version_id, "signature_request_id": signature_request_id})
        receipt_key = (context.tenant_id, context.actor_id, QUERY, idempotency_key)

        def target(state: StoreState) -> SignatureRequest:
            request = state.signature_requests.get((context.tenant_id, signature_request_id))
            if (not request or request.report_version_id != report_version_id
                    or request.signer_id != context.actor_id and "compliance_reviewer" not in context.roles):
                raise NotFoundError("signature request was not found")
            service._check_access(state, context, "recover_signature", {
                "signature_request_id": signature_request_id, "report_version_id": report_version_id})
            return request

        def replay(state: StoreState) -> ServiceResponse | None:
            receipt = state.idempotency.get(receipt_key)
            if receipt is None:
                return None
            if receipt.request_sha256 != fingerprint:
                raise ConflictError("Idempotency-Key was already used with a different payload", code="idempotency_conflict")
            return ServiceResponse(receipt.response_value, receipt.response_status, None, True)

        original, prior, known_refs = service.repository.read(lambda state: (
            target(state), replay(state),
            {row.provider_transaction_id for (tenant, _), row in state.signature_requests.items()
             if tenant == context.tenant_id and row.provider_transaction_id is not None and row.report_version_id == report_version_id},
        ))
        if prior is not None:
            return prior
        traceable = {"pending"} if recheck is None else {"pending", "failed"}
        if original.status not in traceable:
            raise ConflictError("the original request already has a result", code="signature_already_settled")
        known_refs.discard(original.provider_transaction_id)
        found, handle = self._ask_provider(original, known_refs)
        if recheck is not None:
            recheck()

        def record(state: StoreState) -> ServiceResponse:
            again = replay(state)
            if again is not None:
                return again
            request, now = target(state), service._clock()
            if request.status not in traceable and not late_success(request, found):
                raise ConflictError("the original request already has a result", code="signature_already_settled")
            used_refs = {
                row.provider_transaction_id for (tenant, _), row in state.signature_requests.items()
                if tenant == context.tenant_id and row.id != request.id and row.provider_transaction_id is not None
            }
            local_found, local_handle = found, handle
            # A lookup racing an unfinished create cannot establish absence. Even
            # after expiry, require a fresh lookup after the call has returned.
            if (local_found == "not_found" and original.provider_transaction_id is None
                    and (original.version != request.version or "create_inconclusive" not in _facts(state, request))):
                local_found, local_handle = "unavailable", None
            if local_handle is not None and (
                local_handle.provider_transaction_id in used_refs
                or request.provider_transaction_id not in {None, local_handle.provider_transaction_id}
            ):
                local_found, local_handle = "unavailable", None
                if request.status != "pending":
                    raise ConflictError("the original request already has a result", code="signature_already_settled")
            version = service._stored_version(state, context.tenant_id, report_version_id)
            if local_handle is not None and request.provider_transaction_id is None:
                request.provider, request.provider_transaction_id = local_handle.provider, local_handle.provider_transaction_id
                request.redirect_url, request.expires_at = local_handle.redirect_url, local_handle.expires_at
            overdue = request.manual_review_flagged_at is not None or request.expires_at <= now
            was_established = established(state, request) or "unbound_success" in _facts(state, request)
            already_contradicted = contradicted(state, request)
            if (late_success(request, local_found) or already_contradicted
                    or (was_established and local_found in (_NOT_ESTABLISHED | {"not_found"}))
                    or (local_found in _ESTABLISHED and denied_by_provider(state, request))):
                result = "unknown"
                audit_reason = "provider_receipt_conflict"
                request.manual_review_flagged_at = request.manual_review_flagged_at or now
                request.version += 1
                request.updated_at = now
            else:
                if local_found in _ESTABLISHED:
                    result = "established"
                elif local_found in _NOT_ESTABLISHED:
                    result = "cancelled" if local_found == "cancelled" else "failed"
                elif local_found == "not_found" and overdue:
                    result = "not_found"  # The provider has no such session, so nothing was signed.
                else:
                    result = "waiting" if local_found == "pending" else "unknown"
                audit_reason = result
                if request.status == "failed":
                    pass  # The same failure again. The version may already carry a newer request.
                elif result in {"failed", "cancelled", "not_found"}:
                    service._reopen_for_retry(request, version, now)
                elif result == "established" or (
                    result != "unknown" and (request.manual_review_flagged_at is not None or request != original)
                ):
                    # A successful lookup is a new observation even when the session was already bound.
                    # Its version permits one recheck, consumed by the next callback transition.
                    # A person has now traced the original, so the provider's own evidence may settle it.
                    request.manual_review_flagged_at = None
                    request.version += 1
                    request.updated_at = now
            value = {
                "signature_request_id": request.id, "report_version_id": report_version_id, "result": result,
                "provider_state": local_found, "queried_at": wire_time(now), "queried_by": context.actor_id,
            }
            service._record_audit(state, context, QUERY, "signature_request", request.id, request.version,
                                  correlation_id, "succeeded", audit_reason)
            if (recheck is not None and request == original
                    and local_found not in _ESTABLISHED | _NOT_ESTABLISHED | {"not_found"}):
                return ServiceResponse(value)
            state.idempotency[receipt_key] = _CommandReceipt(
                aggregate_id=request.id, tenant_id=context.tenant_id, actor_id=context.actor_id, operation=QUERY,
                key=idempotency_key, request_sha256=fingerprint, response_status=200, response_value=value,
                error=None, completed_at=now, aggregate_version=request.version,
            )
            return ServiceResponse(value)

        return service.repository.atomic(record)

    def _ask_provider(self, request: SignatureRequest, known_refs: set[str] | None = None) -> tuple[str, Any]:
        provider = self.service.signature_provider
        try:
            handle = None
            reference = request.provider_transaction_id
            if reference is None:
                finder = getattr(provider, "find_session", None)
                if finder is None:
                    return "unavailable", None
                params = inspect.signature(finder).parameters
                if "signature_request_id" not in params and not any(
                    p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
                ):
                    return "unavailable", None
                handle = finder(
                    signature_request_id=request.id,
                    report_version_id=request.report_version_id,
                    bundle_sha256=request.bundle_sha256,
                )
                if handle is None:
                    return "not_found", None
                if known_refs and handle.provider_transaction_id in known_refs:
                    return "unavailable", None
                reference = handle.provider_transaction_id
            return provider.lookup(reference), handle
        except (DependencyUnavailableError, OSError):
            return "unavailable", None

    @staticmethod
    def _requests(state: StoreState, tenant_id: str, report_version_id: str) -> list[SignatureRequest]:
        return sorted((row for (tenant, _), row in state.signature_requests.items()
                       if tenant == tenant_id and row.report_version_id == report_version_id),
                      key=lambda row: (row.requested_at, row.id))

    # ---- S07.2 -----------------------------------------------------------

    def signature_status(self, context: ActorContext, report_version_id: str) -> dict[str, Any]:
        """The evidence on record. A state here is never set by hand."""
        service = self.service
        service._authorize_staff(context, {"analyst", "analyst_signer", "analyst_reviewer", "compliance_reviewer"})
        report_version_id = require_uuid(report_version_id, "report_version_id")
        correlation_id = service._correlation(None)

        def read(state: StoreState) -> dict[str, Any]:
            requests = self._requests(state, context.tenant_id, report_version_id)
            self._check_outcome_access(state, context, report_version_id, requests)
            version = service._stored_version(state, context.tenant_id, report_version_id)
            report = service._stored_report(state, context.tenant_id, version.report_id)
            service._audit(state, context, "get_signing_outcome", "report_version", version.id, version.version, correlation_id, "succeeded")
            signature = state.signatures.get((context.tenant_id, version.signature_id)) if version.signature_id else None
            revoked = next((row for (tenant, _), row in state.revocations.items()
                            if tenant == context.tenant_id and signature and row.signature_id == signature.id), None)
            attempts = [self._attempt(state, row) for row in requests]
            latest = attempts[-1] if attempts else None
            current = "revoked" if revoked else "verified" if signature else latest["state"] if latest else "not_requested"
            if not signature and unresolved_conflict(state, version):
                current = "mismatch"
            return {
                "state": current, "attempts": attempts,
                "evidence": {
                    "signature_id": signature.id, "signer_id": signature.signer_id, "signed_at": wire_time(signature.signed_at),
                    "verified_at": wire_time(signature.verified_at), "content_sha256": signature.content_sha256,
                    "bundle_sha256": signature.bundle_sha256, "signed_file_sha256": signature.signed_file_sha256,
                    "matches_report": (signature.content_sha256, signature.bundle_sha256)
                    == (version.report_content_sha256, version.bundle_manifest_sha256),
                } if signature else None,
                "revoked_at": wire_time(revoked.effective_at) if revoked else None,
                "can_query": bool(latest and latest["state"] in {"waiting", "unknown", "established"}
                                  and (requests[-1].signer_id == context.actor_id and "analyst_signer" in context.roles
                                       or "compliance_reviewer" in context.roles)),
                "can_retry": bool(latest and current in {"failed", "cancelled", "not_found", "expired"}
                                  and version.status == "ready_to_sign" and version.valid_until > service._clock()
                                  and report.current_version_id == version.id
                                  and "analyst_signer" in context.roles),
            }

        try:
            return service.repository.atomic(read)
        except DomainError as exc:
            service._audit_failure(context, "get_signing_outcome", correlation_id, exc.code, report_version_id)
            raise

    def _check_outcome_access(
        self, state: StoreState, context: ActorContext, report_version_id: str, requests: list[SignatureRequest],
    ) -> None:
        """Whoever reads the version, or the signer of the latest request when the version is closed to them."""
        try:
            self.service._check_access(state, context, "get_report_version", {"report_version_id": report_version_id})
        except NotFoundError:
            if not requests or requests[-1].signer_id != context.actor_id:
                raise
            self.service._check_access(state, context, "recover_signature", {
                "signature_request_id": requests[-1].id, "report_version_id": report_version_id})

    def _attempt(self, state: StoreState, request: SignatureRequest) -> dict[str, Any]:
        receipts = sorted((
            (row.response_value.get("queried_at") or row.response_value["received_at"], row.operation, row.response_value)
            for row in state.idempotency.values() if isinstance(row, _CommandReceipt) and row.tenant_id == request.tenant_id
            and row.aggregate_id == request.id and row.operation in {QUERY, "receive_analyst_signature", REVERIFY}
            and row.response_value.get("status") != "duplicate"
        ), key=lambda row: row[0])
        queries = [value for _, operation, value in receipts if operation == QUERY]
        last = receipts[-1] if receipts else None
        is_contradicted = contradicted(state, request)
        reason = next((
            row.reason_code for row in reversed(state.audit_events)
            if row.tenant_id == request.tenant_id and row.aggregate_id == request.id and (
                (row.action == "m07.receive_analyst_signature" and row.reason_code)
                or (row.action == f"m07.{QUERY}" and row.reason_code == "provider_receipt_conflict")
            )
        ), None)
        if is_contradicted:
            shown = "mismatch"
            reason = "provider_receipt_conflict"
        elif request.status in {"verified", "expired"}:
            shown = request.status
        elif request.status == "failed":
            shown = last[2]["result"] if last and last[1] == QUERY else (
                "mismatch" if request.manual_review_flagged_at is not None and last and last[2]["status"] == "quarantined" else "failed")
        elif established(state, request):
            shown = "established"
        elif request.manual_review_flagged_at is not None or request.expires_at <= self.service._clock():
            shown = "unknown"
        else:
            shown = "waiting"
        return {
            "signature_request_id": request.id, "state": shown, "signer_id": request.signer_id,
            "requested_at": wire_time(request.requested_at), "expires_at": wire_time(request.expires_at),
            "bundle_sha256": request.bundle_sha256, "provider_ref": request.provider_transaction_id, "reason_code": reason,
            "receipts": [{
                "kind": "query" if operation == QUERY else "callback", "at": at,
                "result": (
                    "conflict"
                    if operation == QUERY and value.get("result") == "unknown"
                    and value.get("provider_state") in (_NOT_ESTABLISHED | {"not_found"})
                    else value["result"] if operation == QUERY else value["status"]
                ),
            } for at, operation, value in receipts],
            "last_queried_at": queries[-1]["queried_at"] if queries else None,
        }

    # ---- batches ---------------------------------------------------------

    def candidates(self, context: ActorContext, report_version_id: str) -> list[dict[str, Any]]:
        """Decisions already formed on the same research text. Later ones are never added by themselves."""
        service = self.service
        service._authorize_staff(context, {"analyst_signer"})
        report_version_id = require_uuid(report_version_id, "report_version_id")

        def read(state: StoreState) -> list[tuple[ReportVersion, str, str | None]]:
            service._check_access(state, context, "get_report_version", {"report_version_id": report_version_id})
            base = service._stored_version(state, context.tenant_id, report_version_id)
            rows = []
            for (tenant, _), version in state.versions.items():
                if (tenant != context.tenant_id or version.report_content_sha256 != base.report_content_sha256
                        or version.research_intake_only or version.status in {"signed", "superseded", "withdrawn"}
                        or service._stored_report(state, tenant, version.report_id).current_version_id != version.id):
                    continue
                try:
                    service._check_access(state, context, "get_report_version", {"report_version_id": version.id})
                except NotFoundError:
                    continue  # Not readable by this signer (e.g. sent or draft member report).
                try:
                    service._check_access(state, context, "request_analyst_signature", {"report_version_id": version.id})
                    blocked = self._blocked(state, context, version)
                except NotFoundError:
                    continue  # Not this signer's research. Its existence is not disclosed.
                except ConflictError:
                    blocked = "research_blocked"
                rows.append((version, state.reports[tenant, version.report_id].title, blocked))
            return sorted(rows, key=lambda row: (row[0].id != report_version_id, row[0].created_at, row[0].id))

        return [{
            **version.to_api([]), "title": title, "blocked_reason": blocked,
            "recommendation_actions": list(service.recommendation_actions(version.tenant_id, version.recommendation_version_ids))
            if service.recommendation_actions else [],
        } for version, title, blocked in service.with_recommendations(lambda: service.repository.read(read))]

    def _blocked(self, state: StoreState, context: ActorContext, version: ReportVersion) -> str | None:
        if (context.tenant_id, version.source_candidate_id) in state.superseded_candidates:
            return "source_changed"
        if version.status == "signature_pending" or unresolved_conflict(state, version):
            return "signature_pending"
        if version.status != "ready_to_sign":
            return "review_incomplete"
        if version.valid_until <= self.service._clock():
            return "expired"
        return None

    def request_batch(
        self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        service = self.service
        service._authorize_staff(context, {"analyst_signer"})
        fields = {"items", "exclusions", "credential_id", "signing_intent_confirmed"}
        service._body(body, fields, fields)
        if not _KEY_RE.fullmatch(idempotency_key):
            raise PreconditionRequiredError("Idempotency-Key must match the published contract", code="idempotency_key_required")
        correlation_id = service._correlation(correlation_id)
        fingerprint = canonical_hash(body)
        receipt_key = (context.tenant_id, context.actor_id, BATCH, idempotency_key)
        batch_id = str(uuid5(NAMESPACE_URL, f"longhao:signing-batch:{context.tenant_id}:{context.actor_id}:{idempotency_key}"))

        reserved_key = (context.tenant_id, context.actor_id, BATCH_RESERVATION, idempotency_key)

        def lookup(state: StoreState) -> dict[str, Any] | None:
            receipt = state.idempotency.get(receipt_key) or state.idempotency.get(reserved_key)
            if receipt is None:
                return None
            if receipt.request_sha256 != fingerprint:
                raise ConflictError("Idempotency-Key was already used with a different payload", code="idempotency_conflict")
            value = receipt.response_value
            for row in [*value["items"], *value["exclusions"]]:
                try:
                    service._check_access(state, context, "request_analyst_signature", {"report_version_id": row["report_version_id"]})
                except ConflictError:
                    # A current business stop prevents new signing, not reading a prior receipt.
                    continue
            if receipt.operation == BATCH_RESERVATION:
                raise ConflictError("query the original signing batch", code="signing_batch_pending")
            if "state" not in value["items"][0]:
                # Legacy records lack the original POST response. Only GET can show current status.
                raise ConflictError("query the original signing batch", code="signing_batch_receipt_unavailable")
            return value

        try:
            prior = service.with_recommendations(lambda: service.repository.read(lookup))
        except DomainError as exc:
            service._audit_failure(context, BATCH, correlation_id, exc.code)
            raise
        if prior is not None:
            return ServiceResponse(prior, 202, None, True)
        if body["signing_intent_confirmed"] is not True:
            raise ValidationError("signing_intent_confirmed must be true", field_name="signing_intent_confirmed")
        credential_id = require_uuid(body["credential_id"], "credential_id")
        items, exclusions = self._items(body["items"]), self._exclusions(body["exclusions"])
        chosen = [item["report_version_id"] for item in items]
        excluded = [item["report_version_id"] for item in exclusions]
        if len(set(chosen + excluded)) != len(chosen + excluded):
            raise ValidationError("an item appears more than once", code="signing_batch_duplicate_item", field_name="items")
        if len({item["report_content_sha256"] for item in items}) != 1:
            raise ValidationError("a batch covers decisions on one research text", code="signing_batch_mixed_research", field_name="items")

        def freeze(state: StoreState) -> dict[str, Any] | None:
            prior = lookup(state)
            if prior is not None:
                return prior
            changed = []
            for item in items:
                try:
                    service._check_access(state, context, "request_analyst_signature", {"report_version_id": item["report_version_id"]})
                    version = service._confirmed_version(
                        state, context, item["report_version_id"], item["version"], item["report_content_sha256"],
                        item["bundle_manifest_sha256"], item["required_review_ids"], credential_id)
                    if version.valid_until <= service._clock():
                        raise ConflictError("the report has expired", code="expired")
                except DomainError as exc:
                    changed.append({"report_version_id": item["report_version_id"], "code": exc.code})
            for item in exclusions:
                try:  # The same rule as the list the signer chose from. A stopped item may still be left out.
                    service._check_access(state, context, "request_analyst_signature", {"report_version_id": item["report_version_id"]})
                except ConflictError:
                    continue
            if changed:
                raise SigningBatchChanged(changed)
            now = service._clock()
            value = {"id": batch_id, "signer_id": context.actor_id, "confirmed_at": wire_time(now),
                     "items": items, "exclusions": exclusions}
            service._record_audit(state, context, BATCH, "signing_batch", batch_id, 1, correlation_id, "succeeded", None)
            state.idempotency[reserved_key] = _CommandReceipt(
                aggregate_id=batch_id, tenant_id=context.tenant_id, actor_id=context.actor_id, operation=BATCH_RESERVATION,
                key=idempotency_key, request_sha256=fingerprint, response_status=202, response_value=value,
                error=None, completed_at=now, aggregate_version=1,
            )
            return None

        service._verify_qualification(context, credential_id, correlation_id)
        try:
            prior = service.with_recommendations(lambda: service.repository.atomic(freeze))
        except DomainError as exc:
            service._audit_failure(context, BATCH, correlation_id, exc.code)
            raise
        if prior is not None:
            return ServiceResponse(prior, 202, None, True)

        for number, item in enumerate(items, 1):
            try:
                service.request_analyst_signature(context, item["report_version_id"], {
                    **{name: item[name] for name in ("report_content_sha256", "bundle_manifest_sha256", "required_review_ids")},
                    "credential_id": credential_id, "signing_intent_confirmed": True,
                }, expected_version=item["version"], idempotency_key=f"{batch_id}.{number}", correlation_id=correlation_id,
                    signature_request_id=batch_request_id(batch_id, number))
            except DomainError:
                continue  # Shown on its own item. The others go on.

        value = self.batch(context, batch_id)

        def complete(state: StoreState) -> None:
            reservation = state.idempotency[reserved_key]
            state.idempotency[receipt_key] = _CommandReceipt(
                aggregate_id=batch_id, tenant_id=context.tenant_id, actor_id=context.actor_id, operation=BATCH,
                key=idempotency_key, request_sha256=reservation.request_sha256, response_status=202, response_value=value,
                error=None, completed_at=service._clock(), aggregate_version=1,
            )

        service.repository.atomic(complete)
        return ServiceResponse(value, 202)

    def batch(self, context: ActorContext, batch_id: str) -> dict[str, Any]:
        """The frozen list with what became of each item."""
        service = self.service
        service._authorize_staff(context, {"analyst_signer", "compliance_reviewer"})
        batch_id = require_uuid(batch_id, "signing_batch_id")

        def read(state: StoreState) -> dict[str, Any]:
            receipt = next((row for row in state.idempotency.values()
                            if row.tenant_id == context.tenant_id and row.operation in {BATCH, BATCH_RESERVATION}
                            and row.response_value["id"] == batch_id), None)
            if receipt is None or receipt.actor_id != context.actor_id and "compliance_reviewer" not in context.roles:
                raise NotFoundError("signing batch was not found")
            items = []
            for number, item in enumerate(receipt.response_value["items"], 1):
                version = service._stored_version(state, context.tenant_id, item["report_version_id"])
                own = state.signature_requests.get((context.tenant_id, batch_request_id(batch_id, number)))
                items.append({**item, "title": service._stored_report(state, context.tenant_id, version.report_id).title,
                              "decision_scope": version.decision_scope,
                              "state": self._attempt(state, own)["state"] if own else "not_sent"})
            return {**receipt.response_value, "items": items}

        return service.repository.read(read)

    def batch_by_key(self, context: ActorContext, idempotency_key: str) -> dict[str, Any]:
        """Find the original after a lost response. Not found means nothing was confirmed under this key."""
        if not _KEY_RE.fullmatch(idempotency_key or ""):
            raise ValidationError("request_key must match the published contract", field_name="request_key")
        return self.batch(context, str(uuid5(
            NAMESPACE_URL, f"longhao:signing-batch:{context.tenant_id}:{context.actor_id}:{idempotency_key}")))

    @staticmethod
    def _items(value: Any) -> list[dict[str, Any]]:
        if not isinstance(value, list) or not 1 <= len(value) <= MAX_ITEMS:
            raise ValidationError(f"items must contain 1 to {MAX_ITEMS} entries", field_name="items")
        items = []
        for item in value:
            if not isinstance(item, dict) or set(item) != _ITEM_FIELDS:
                raise ValidationError("an item has missing or unsupported fields", field_name="items")
            reviews = item["required_review_ids"]
            if (type(item["version"]) is not int or item["version"] < 1 or not isinstance(reviews, list) or not 1 <= len(reviews) <= 10
                    or not all(isinstance(item[name], str) and _SHA_RE.fullmatch(item[name])
                               for name in ("report_content_sha256", "bundle_manifest_sha256"))):
                raise ValidationError("an item does not name an exact package", field_name="items")
            items.append({
                "report_version_id": require_uuid(item["report_version_id"], "report_version_id"), "version": item["version"],
                "report_content_sha256": item["report_content_sha256"], "bundle_manifest_sha256": item["bundle_manifest_sha256"],
                "required_review_ids": sorted(require_uuid(key, "required_review_ids") for key in reviews),
            })
        return items

    @staticmethod
    def _exclusions(value: Any) -> list[dict[str, str]]:
        if not isinstance(value, list) or len(value) > MAX_ITEMS or not all(
            isinstance(item, dict) and set(item) == {"report_version_id", "reason_code"} and item["reason_code"] in EXCLUSIONS
            for item in value
        ):
            raise ValidationError("each exclusion needs an item and a supported reason", field_name="exclusions")
        return [{"report_version_id": require_uuid(item["report_version_id"], "report_version_id"),
                 "reason_code": item["reason_code"]} for item in value]
