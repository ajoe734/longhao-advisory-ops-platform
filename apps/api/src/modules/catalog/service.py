from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import re
from typing import Any, Callable
from uuid import UUID

from modules.pantheon_intake.domain import (
    ActorContext,
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    NotFoundError,
    PreconditionRequiredError,
    StaleVersionError,
    ValidationError,
)

from .domain import (
    PUBLIC_CATALOG_STATES,
    CatalogAuditEvent,
    CatalogIdempotencyReceipt,
    CatalogOutboxEvent,
    CatalogReview,
    PortfolioCatalogRecord,
    canonical_hash,
    new_id,
    utc_now,
    wire_time,
)
from .decisions import (
    DECISION_FIELDS,
    approval_details,
    bounded_text,
    classification_details,
    parse_decision,
    parse_resume_scope,
    parse_service_refs,
    pause_details,
    reopening_scope,
    require_reopening_reviews,
    resolve_resume_scope,
)
from .external_sync import SYNC_ACTIONS, CatalogSyncPort, CatalogSyncRequest, usable_receipt
from .listing import (
    baseline_of,
    can_restrict,
    change_of,
    compare,
    customer_record,
    deciding_revision,
    latest_approval,
    listing_decision,
    paused_holder,
    published_record,
    scheduled_after,
    source_change,
    source_order,
    staff_facts,
    sync_receipt,
    unresolved_quarantine,
)
from .identity import IMPACT_SCOPE, STAFF_ROLES as _STAFF_READ_ROLES
from .repository import CatalogRepository, CatalogStore
from .resume_readiness import evaluate_resume_command, project_resume_readiness, reopening_reviews
from .revisions import MATERIAL, ROUTINE, missing_evidence
from .service_impact import ServiceImpactRequest, ServiceLinkPort, ServiceLinkSnapshot, project_service_impact


_ROLE_FOR_ACTION = {
    "product_verified": "product_operator",
    "research_verified": "research_supervisor",
    "compliance_approved": "compliance_reviewer",
}
_ALLOWED_ACTIONS = frozenset({"product_verified", "research_verified", "compliance_approved", "request_changes", "pause"})
_REVIEW_ROLE_PRIORITY = (
    "compliance_supervisor",
    "compliance_reviewer",
    "research_supervisor",
    "product_operator",
)
_RISK_LEVELS = frozenset({"low", "moderate", "high", "very_high"})
_PAUSE_ROLES = frozenset({"product_operator", "compliance_reviewer", "compliance_supervisor"})
_RESUME_ROLES = frozenset({"compliance_reviewer", "compliance_supervisor"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PENDING_STATES = frozenset({"pending_product", "pending_research", "pending_compliance"})
_FORWARD_ACTIONS = frozenset(_ROLE_FOR_ACTION)
_REVIEW_FIELDS = frozenset({"action", "reason_code", "evidence_ref", "note"})


def _needs_recheck(rows: list[PortfolioCatalogRecord], record: PortfolioCatalogRecord) -> bool:
    """A pause can intervene while a draft is waiting for compliance."""
    if record.state != "pending_compliance":
        return False
    current = latest_approval(rows)
    return current is not None and current.state == "paused" and reopening_reviews(current, record) is None


@dataclass(frozen=True)
class ServiceResponse:
    data: dict[str, Any]
    status: int = 200
    etag: str | None = None
    idempotency_replayed: bool = False


class PortfolioCatalogService:
    """Controls the listing lifecycle without owning or mutating Pantheon facts."""

    def __init__(
        self, repository: CatalogRepository, *, clock: Callable[[], datetime] = utc_now,
        environment: str = "test", service_links: ServiceLinkPort | None = None,
        external_sync: CatalogSyncPort | None = None,
    ) -> None:
        if environment == "production" and getattr(repository, "is_fake", False):
            raise RuntimeError("fake portfolio catalogue repository is forbidden in production")
        if environment == "production" and getattr(service_links, "is_fake", False):
            raise RuntimeError("fake service links are forbidden in production")
        if environment == "production" and getattr(external_sync, "is_fake", False):
            raise RuntimeError("fake catalogue sync is forbidden in production")
        self.repository = repository
        self._clock = clock
        self._service_links = service_links
        self._external_sync = external_sync

    # --------------------------------------------------------------- commands
    def ingest_snapshot(
        self, context: ActorContext, body: dict[str, Any], *, idempotency_key: str, correlation_id: str | None = None
    ) -> ServiceResponse:
        self._require_integration(context, "ingest_portfolio_catalog_snapshot")
        if not idempotency_key:
            raise ValidationError("Idempotency-Key is required", field_name="Idempotency-Key")
        normalized = self._normalise_snapshot(body)
        fingerprint = canonical_hash(normalized)
        key = (context.tenant_id, context.actor_id, "ingest_portfolio_catalog_snapshot", idempotency_key)
        correlation_id = correlation_id or new_id()

        def command(state: CatalogStore) -> ServiceResponse:
            replay = self._replay(state, key, fingerprint)
            if replay is not None:
                return replay
            event_key = (context.tenant_id, normalized["external_event_id"])
            existing_id = state.external_event_ids.get(event_key)
            if existing_id:
                if state.external_event_hashes[event_key] != fingerprint:
                    raise ConflictError("Pantheon external_event_id was replayed with different content", code="catalog_event_payload_mismatch")
                record = state.records[(context.tenant_id, existing_id)]
                response = self._staff_response(state, record, context)
                receipt = CatalogIdempotencyReceipt(fingerprint, response, 202, f'"{record.version}"')
                state.idempotency[key] = receipt
                return ServiceResponse(response, 202, receipt.etag)

            lineage_key = (context.tenant_id, normalized["portfolio"]["external_id"])
            prior_ids = state.lineage.get(lineage_key, [])
            prior_records = [state.records[(context.tenant_id, row_id)] for row_id in prior_ids]
            snapshot_version = normalized["external_version"]
            if any(row.snapshot_version == snapshot_version for row in prior_records):
                # The SQL proposal has the same unique source-version fence. A
                # different event ID must not create two candidates for one
                # Pantheon revision and make their review order ambiguous.
                raise ConflictError(
                    "Pantheon source version was already received for this portfolio",
                    code="catalog_source_version_replayed",
                )
            integrity_codes = self._integrity_codes(normalized)
            integrity_codes.extend(self._source_order_codes(prior_records, normalized))
            integrity_codes = sorted(set(integrity_codes))
            retained = not integrity_codes and self._is_routine(prior_records, normalized)
            record = PortfolioCatalogRecord(
                id=new_id(), tenant_id=context.tenant_id, external_event_id=normalized["external_event_id"],
                external_portfolio_id=normalized["portfolio"]["external_id"], snapshot_version=snapshot_version,
                source_occurred_at=normalized["source_occurred_at"], received_at=self._clock(), snapshot=normalized,
                source_snapshot_sha256=fingerprint, integrity_codes=tuple(integrity_codes),
                state="quarantined" if integrity_codes else "snapshot_retained" if retained else "pending_product",
            )
            state.records[(context.tenant_id, record.id)] = record
            state.external_event_ids[event_key] = record.id
            state.external_event_hashes[event_key] = fingerprint
            state.lineage.setdefault(lineage_key, []).append(record.id)
            event_type = "portfolio.catalog_quarantined" if integrity_codes else "portfolio.catalog_snapshot_received"
            self._append_audit(state, context, "catalog.ingest_snapshot", record.id, "quarantined" if integrity_codes else "accepted", None)
            self._append_event(state, record, event_type, {
                "portfolio_catalog_id": record.id,
                "portfolio_ref": record.external_portfolio_id,
                "snapshot_version": record.snapshot_version,
                "integrity_codes": integrity_codes,
            }, idempotency_key, correlation_id)
            response = self._staff_response(state, record, context)
            state.idempotency[key] = CatalogIdempotencyReceipt(fingerprint, response, 202, f'"{record.version}"')
            return ServiceResponse(response, 202, f'"{record.version}"')

        return self.repository.atomic(command)

    def review(
        self, context: ActorContext, record_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        self._require_staff(context, "review_portfolio_catalog")
        if expected_version is None:
            raise PreconditionRequiredError("If-Match is required", field_name="If-Match")
        if not idempotency_key:
            raise ValidationError("Idempotency-Key is required", field_name="Idempotency-Key")
        action = body.get("action")
        if not isinstance(action, str) or action not in _ALLOWED_ACTIONS:
            raise ValidationError("catalog review action is not supported", field_name="action")
        if set(body) - _REVIEW_FIELDS - DECISION_FIELDS.get(action, frozenset()):
            raise ValidationError("review body contains unsupported fields", field_name="body")
        reason = body.get("reason_code")
        evidence = body.get("evidence_ref")
        if not isinstance(reason, str) or not reason.strip():
            raise ValidationError("reason_code is required", field_name="reason_code")
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValidationError("evidence_ref is required", field_name="evidence_ref")
        decision = parse_decision(action, body, _SHA256_RE)
        fingerprint = canonical_hash(body)
        key = (context.tenant_id, context.actor_id, f"review_portfolio_catalog:{record_id}", idempotency_key)
        correlation_id = correlation_id or new_id()

        def selected(state: CatalogStore) -> tuple[PortfolioCatalogRecord, list[PortfolioCatalogRecord]]:
            record = self._record(state, context.tenant_id, record_id)
            if record.version != expected_version:
                raise StaleVersionError("catalog listing has changed", current_version=record.version)
            return record, self._lineage_records(state, record)

        def check_source(record: PortfolioCatalogRecord, rows: list[PortfolioCatalogRecord]) -> None:
            blocker = source_change(rows, record)
            if blocker is None:
                return
            if blocker.integrity_codes:
                raise ConflictError("latest catalog source is quarantined", code="catalog_snapshot_quarantined")
            raise ConflictError(
                "the source changed after this revision entered review; compare the newer revision first",
                code="catalog_source_changed",
            )

        def needs_impact(
            state: CatalogStore,
        ) -> tuple[ServiceResponse | None, tuple[PortfolioCatalogRecord, list[PortfolioCatalogRecord]] | None]:
            replay = self._replay(state, key, fingerprint)
            if replay is not None:
                return replay, None
            record, rows = selected(state)
            wanted = decision["service_impact_sha256"] is not None
            if (action == "compliance_approved" and record.state == "pending_compliance"
                    and _ROLE_FOR_ACTION[action] in context.roles):
                check_source(record, rows)
                wanted = wanted or change_of(rows, record)[0] == MATERIAL
            return None, (record, rows) if wanted else None

        # Only a decision about affected services reads them. The lookup stays outside the
        # catalog lock, and the lineage must be unchanged when the decision commits.
        before = impact = None
        if action in {"compliance_approved", "pause"}:
            replay, before = self.repository.read(needs_impact)
            if replay is not None:
                return replay
        if before is not None:
            self._require_service_impact(context, "review_portfolio_catalog")
            request = self._impact_request(context, *before)
            links = self._read_service_links(context, "review_portfolio_catalog", request)
            impact = project_service_impact(request, links, self._clock())

        def command(state: CatalogStore) -> ServiceResponse:
            replay = self._replay(state, key, fingerprint)
            if replay is not None:
                return replay
            record, rows = selected(state)
            if before is not None and (record, rows) != before:
                raise StaleVersionError("catalog source or listing has changed", current_version=record.version)
            next_state, event_type = self._transition(context, record, action, recheck=_needs_recheck(rows, record))
            # A return of an approval also withdraws sales. Returning a draft
            # only sends the draft back for correction. Check under the write
            # lock even when an emergency pause carries no impact digest.
            if action == "pause" or (action == "request_changes" and record.state == "approved"):
                if not can_restrict(rows, record):
                    if scheduled_after(rows, record, self._clock()) is not None:
                        raise ConflictError(
                            "a newer approved revision is scheduled; pause that revision to stop the model",
                            code="catalog_newer_revision_scheduled",
                        )
                    raise ConflictError(
                        "this revision cannot restrict the model; check the latest approval",
                        code="catalog_not_controlling_revision",
                    )
            if action in _FORWARD_ACTIONS:
                check_source(record, rows)
            missing = missing_evidence(record.snapshot) if action in _FORWARD_ACTIONS else []
            if missing:
                # Intake quarantines these. This also stops a revision stored before that rule.
                raise ConflictError(
                    f"the source has not supplied {', '.join(missing)}", code="catalog_source_evidence_incomplete",
                )
            now = self._clock()
            change = change_of(rows, record)
            details = reopened = None
            if action == "compliance_approved":
                current = latest_approval(rows)
                if current and source_order(current) > source_order(record):
                    raise ConflictError("a newer Pantheon revision already reached approval", code="catalog_source_version_stale")
                # A pause can invalidate both the research and the original impact preview.
                # Resolve the review requirement before asking staff to refresh the audience.
                reviews = (require_reopening_reviews(current, record)
                           if current is not None and current.state == "paused" else None)
                details = approval_details(
                    decision, change[0], impact, now, current_version=record.version,
                    # Pausing or returning an approval stops sales now but preserves its start time.
                    scheduled_start=current.effective_at() if current else None,
                )
                if reviews is not None:
                    reopened = reopening_scope(decision, reviews, impact)
                    details["resume"] = reopened
                elif decision["resume_scope"] is not None:
                    raise ConflictError("this model has no pause to end", code="catalog_listing_not_paused")
            elif action == "pause":
                details = pause_details(decision, impact, context.actor_id, current_version=record.version)
            elif action == "research_verified":
                details = classification_details(decision, change[0])
            baseline = baseline_of(rows, record)
            record.state = next_state
            record.version += 1
            record.updated_at = now
            role = _ROLE_FOR_ACTION.get(action) or self._pause_or_changes_role(context, action)
            review = CatalogReview(
                id=new_id(), actor_id=context.actor_id, role=role, action=action, reason_code=reason.strip(),
                evidence_ref=evidence.strip(), decided_at=record.updated_at,
                note=body.get("note") if isinstance(body.get("note"), str) else None, details=details,
            )
            record.reviews.append(review)
            self._append_audit(state, context, f"catalog.{action}", record.id, "accepted", reason.strip())
            facts = {
                "portfolio_catalog_id": record.id,
                "portfolio_ref": record.external_portfolio_id,
                "snapshot_version": record.snapshot_version,
            }
            listing = {**facts, "listing_state": record.state, "reason_code": reason.strip()}
            decided = {}
            if action == "compliance_approved":
                decided = {"review_id": review.id, "effective_at": details["effective_at"]}
            elif action == "pause":
                decided = {
                    "review_id": review.id, "pause_scope": details["pause_scope"],
                    "affected_service_refs": details["affected_service_refs"],
                }
            self._append_event(state, record, event_type, {**listing, **decided}, idempotency_key, correlation_id)
            if reopened is not None:
                self._append_event(state, record, "portfolio.catalog_resumed", {
                    **listing, "source_snapshot_sha256": record.source_snapshot_sha256,
                    "resume_review_id": review.id, "effective_at": details["effective_at"], **reopened,
                }, idempotency_key, correlation_id)
            plan = (details or {}).get("treatment_plan")
            if plan is not None:
                # Only customers proven to be affected are named. A text correction never gets here.
                self._append_event(state, record, "portfolio.catalog_reassessment_required", {
                    **facts,
                    "review_id": review.id,
                    "changed_fields": change[1],
                    "previous_risk_level": baseline.snapshot["risk_snapshot"]["risk_level"],
                    "risk_level": record.snapshot["risk_snapshot"]["risk_level"],
                    "effective_at": details["effective_at"],
                    "existing_services": plan["existing_services"],
                    "pending_applications": plan["pending_applications"],
                    "service_impact_sha256": details["service_impact_sha256"],
                    "affected_service_refs": details["affected_service_refs"],
                    "affected_application_refs": details["affected_application_refs"],
                }, idempotency_key, correlation_id)
            response = self._staff_response(state, record, context)
            state.idempotency[key] = CatalogIdempotencyReceipt(fingerprint, response, 200, f'"{record.version}"')
            return ServiceResponse(response, 200, f'"{record.version}"')

        return self.repository.atomic(command)

    def revise_description(
        self, context: ActorContext, record_id: str, body: dict[str, Any], *, expected_version: int | None,
        idempotency_key: str, correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Open a new client description for the same source snapshot. The pool is never rebuilt."""
        operation = "revise_portfolio_catalog_description"
        if context.principal_type != "staff" or "product_operator" not in context.roles:
            self._deny(context, operation)
        expected_version = self._require_expected_version(expected_version)
        idempotency_key = self._require_idempotency_key(idempotency_key)
        if not isinstance(body, dict) or set(body) - {"client_description", "reason_code", "evidence_ref"}:
            raise ValidationError("description body contains unsupported fields", field_name="body")
        reason = bounded_text(body.get("reason_code"), "reason_code", 80)
        evidence = bounded_text(body.get("evidence_ref"), "evidence_ref", 500)
        limits = {"version": 80, "risk_disclosure_version": 80, "text": 12000}
        description = body.get("client_description")
        if not isinstance(description, dict) or set(description) != set(limits):
            raise ValidationError(
                "client_description must contain version, risk_disclosure_version and text", field_name="client_description",
            )
        description = {
            name: bounded_text(description[name], f"client_description.{name}", limit) for name, limit in limits.items()
        }
        fingerprint = canonical_hash({"expected_version": expected_version, "body": body})
        key = (context.tenant_id, context.actor_id, f"{operation}:{record_id}", idempotency_key)
        correlation_id = correlation_id or new_id()

        def command(state: CatalogStore) -> ServiceResponse:
            replay = self._replay(state, key, fingerprint)
            if replay is not None:
                return replay
            base = self._record(state, context.tenant_id, record_id)
            if base.version != expected_version:
                raise StaleVersionError("catalog listing has changed", current_version=base.version)
            if base.state == "quarantined":
                raise ConflictError(
                    "quarantined Pantheon snapshot needs corrected source evidence", code="catalog_snapshot_quarantined",
                )
            rows = self._lineage_records(state, base)
            usable = [row for row in rows if not row.integrity_codes]
            if base.id not in {self._latest_usable(rows).id, max(usable, key=source_order).id}:
                raise ConflictError("a newer revision of this model exists", code="catalog_source_version_stale")
            current = {name: base.snapshot["client_description"][name] for name in limits}
            if description == current:
                raise ValidationError("the new description is identical to the current one", field_name="client_description")
            if any(row.snapshot["client_description"]["version"] == description["version"] for row in usable):
                raise ConflictError("this description version already names another text", code="catalog_description_version_reused")
            snapshot = deepcopy(base.snapshot)
            snapshot["client_description"].update(description)
            now = self._clock()
            record = PortfolioCatalogRecord(
                id=new_id(), tenant_id=base.tenant_id, external_event_id=base.external_event_id,
                external_portfolio_id=base.external_portfolio_id, snapshot_version=base.snapshot_version,
                source_occurred_at=base.source_occurred_at, received_at=now, snapshot=snapshot,
                source_snapshot_sha256=canonical_hash(snapshot), integrity_codes=(), state="pending_product",
                created_at=now, updated_at=now, description_revision=1 + max(
                    row.description_revision for row in rows if row.snapshot_version == base.snapshot_version
                ),
            )
            state.records[(record.tenant_id, record.id)] = record
            state.lineage[(record.tenant_id, record.external_portfolio_id)].append(record.id)
            self._append_audit(state, context, "catalog.revise_description", record.id, "accepted", reason)
            self._append_event(state, record, "portfolio.catalog_description_revised", {
                "portfolio_catalog_id": record.id,
                "portfolio_ref": record.external_portfolio_id,
                "snapshot_version": record.snapshot_version,
                "description_revision": record.description_revision,
                "base_portfolio_catalog_id": base.id,
                "reason_code": reason,
                "evidence_ref": evidence,
            }, idempotency_key, correlation_id)
            response = self._staff_response(state, record, context)
            state.idempotency[key] = CatalogIdempotencyReceipt(fingerprint, response, 201, f'"{record.version}"')
            return ServiceResponse(response, 201, f'"{record.version}"')

        return self.repository.atomic(command)

    def check_external_sync(
        self, context: ActorContext, record_id: str, *, expected_version: int | None, idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Look up the original delivery of the current listing decision and keep a definite receipt.

        An unknown answer writes nothing and never sends the approval again.
        """
        operation = "check_portfolio_catalog_sync"
        self._require_staff(context, operation)
        expected_version = self._require_expected_version(expected_version)
        idempotency_key = self._require_idempotency_key(idempotency_key)
        fingerprint = canonical_hash({"expected_version": expected_version})
        key = (context.tenant_id, context.actor_id, f"{operation}:{record_id}", idempotency_key)
        correlation_id = correlation_id or new_id()

        def selected(state: CatalogStore) -> tuple[ServiceResponse | None, PortfolioCatalogRecord]:
            replay = self._replay(state, key, fingerprint)
            record = self._record(state, context.tenant_id, record_id)
            if replay is None and record.version != expected_version:
                raise StaleVersionError("catalog listing has changed", current_version=record.version)
            return replay, record

        def answer(state: CatalogStore, row: PortfolioCatalogRecord, result: str, reason: str | None) -> ServiceResponse:
            body = {**self._staff_response(state, row, context), "sync_check": {"result": result, "reason": reason}}
            return ServiceResponse(body, 200, f'"{row.version}"')

        replay, record = self.repository.read(selected)
        if replay is not None:
            return replay
        decided = listing_decision(record)
        if decided is None:
            raise ConflictError("this revision was never listed", code="catalog_sync_not_applicable")
        if sync_receipt(record) == "accepted":
            return self.repository.read(lambda state: answer(state, record, "accepted", None))
        request = CatalogSyncRequest(
            context, record.id, record.external_portfolio_id, record.snapshot_version, record.description_revision,
            record.source_snapshot_sha256, "published" if record.state in PUBLIC_CATALOG_STATES else "withdrawn", decided.id,
        )
        receipt, reason = None, "not_connected"
        if self._external_sync is not None:
            try:
                receipt = self._external_sync.read(request)
                reason = usable_receipt(request, receipt, decided.decided_at, self._clock())
            except ForbiddenError:
                self._deny(context, operation)
            except (DependencyUnavailableError, TimeoutError, ConnectionError):
                reason = "unavailable"
        if reason is not None:
            return self.repository.read(lambda state: answer(state, selected(state)[1], "unknown", reason))

        def command(state: CatalogStore) -> ServiceResponse:
            replay, row = selected(state)
            if replay is not None:
                return replay
            row.version += 1
            row.updated_at = self._clock()
            row.reviews.append(CatalogReview(
                id=new_id(), actor_id=context.actor_id,
                role=next(role for role in _REVIEW_ROLE_PRIORITY if role in context.roles),
                action=SYNC_ACTIONS[receipt.result], reason_code=f"external_catalog_{receipt.result}",
                evidence_ref=receipt.receipt_ref.strip(), decided_at=row.updated_at,
                details={"sync_key": decided.id, "target": request.target, "recorded_at": wire_time(receipt.recorded_at)},
            ))
            self._append_audit(state, context, "catalog.check_external_sync", row.id, "accepted", receipt.result)
            self._append_event(state, row, "portfolio.catalog_sync_recorded", {
                "portfolio_catalog_id": row.id,
                "portfolio_ref": row.external_portfolio_id,
                "snapshot_version": row.snapshot_version,
                "sync_key": decided.id,
                "target": request.target,
                "result": receipt.result,
                "receipt_ref": receipt.receipt_ref.strip(),
            }, idempotency_key, correlation_id)
            response = answer(state, row, receipt.result, None)
            state.idempotency[key] = CatalogIdempotencyReceipt(fingerprint, response.data, 200, response.etag)
            return response

        return self.repository.atomic(command)

    def confirm_resume_risk(
        self, context: ActorContext, record_id: str, body: dict[str, Any], *,
        expected_version: int | None, expected_portfolio_ref: str,
        expected_source_snapshot_sha256: str, idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Record a research supervisor's post-pause risk confirmation without changing state."""
        operation = "confirm_resume_risk"
        if context.principal_type != "staff" or "research_supervisor" not in context.roles:
            self._deny(context, operation)
        expected_version = self._require_expected_version(expected_version)
        idempotency_key = self._require_idempotency_key(idempotency_key)
        normalized = self._parse_confirm_resume_risk_body(body)
        fingerprint = canonical_hash({
            "expected_version": expected_version,
            "expected_portfolio_ref": expected_portfolio_ref,
            "expected_source_snapshot_sha256": expected_source_snapshot_sha256,
            "body": normalized,
        })
        key = (context.tenant_id, context.actor_id, f"confirm_resume_risk:{record_id}", idempotency_key)
        correlation_id = correlation_id or new_id()

        def command(state: CatalogStore) -> ServiceResponse:
            replay = self._replay(state, key, fingerprint)
            if replay is not None:
                return replay
            record, rows = self._select_paused_holder(
                state, context.tenant_id, record_id, expected_version,
                expected_portfolio_ref, expected_source_snapshot_sha256,
            )
            now = self._clock()
            # DEV-11 judges the source. Service links are not needed to confirm a risk.
            readiness = self._compute_resume_readiness(
                self._impact_request(context, record, rows), record, rows, None, now,
            )
            conditions = {row["condition"]: row for row in readiness["conditions"]}
            pause = conditions["pause_release"]["review"]
            if pause is None or pause["id"] != normalized["pause_review_id"]:
                raise ConflictError(
                    "pause review reference does not match the active pause",
                    code="catalog_pause_review_mismatch",
                )
            if conditions["source_recovery"]["status"] == "unmet":
                raise ConflictError("latest catalog source is quarantined", code="catalog_snapshot_quarantined")
            if readiness["action_source"] is not None:
                raise ConflictError("a newer catalog source revision exists", code="catalog_source_version_stale")

            record.version += 1
            record.updated_at = now
            record.reviews.append(CatalogReview(
                id=new_id(), actor_id=context.actor_id, role="research_supervisor", action="research_verified",
                reason_code=normalized["reason_code"], evidence_ref=normalized["evidence_ref"],
                decided_at=now, note=normalized["note"],
            ))
            self._append_audit(state, context, "catalog.confirm_resume_risk", record.id, "accepted", normalized["reason_code"])
            self._append_event(state, record, "portfolio.catalog_research_verified", {
                "portfolio_catalog_id": record.id,
                "portfolio_ref": record.external_portfolio_id,
                "snapshot_version": record.snapshot_version,
                "listing_state": record.state,
                "reason_code": normalized["reason_code"],
            }, idempotency_key, correlation_id)
            response = self._staff_response(state, record, context)
            state.idempotency[key] = CatalogIdempotencyReceipt(fingerprint, response, 200, f'"{record.version}"')
            return ServiceResponse(response, 200, f'"{record.version}"')

        return self.repository.atomic(command)

    def resume(
        self, context: ActorContext, record_id: str, body: dict[str, Any], *,
        expected_version: int | None, expected_portfolio_ref: str,
        expected_source_snapshot_sha256: str, idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Conditionally resume a paused listing using DEV-11's readiness judgement."""
        operation = "resume_portfolio_catalog"
        self._require_resume(context, operation)
        expected_version = self._require_expected_version(expected_version)
        idempotency_key = self._require_idempotency_key(idempotency_key)
        parsed = self._parse_resume_body(body)
        fingerprint = canonical_hash({
            "expected_version": expected_version,
            "expected_portfolio_ref": expected_portfolio_ref,
            "expected_source_snapshot_sha256": expected_source_snapshot_sha256,
            "body": parsed["canonical"],
        })
        key = (context.tenant_id, context.actor_id, f"resume_portfolio_catalog:{record_id}", idempotency_key)
        correlation_id = correlation_id or new_id()

        def check_state(
            state: CatalogStore,
        ) -> tuple[ServiceResponse | None, tuple[PortfolioCatalogRecord, list[PortfolioCatalogRecord]] | None]:
            replay = self._replay(state, key, fingerprint)
            if replay is not None:
                return replay, None
            selected = self._select_paused_holder(
                state, context.tenant_id, record_id, expected_version,
                expected_portfolio_ref, expected_source_snapshot_sha256,
            )
            return None, selected

        # Check 1: verify version/source/holder before releasing the repository lock.
        replay, before = self.repository.read(check_state)
        if replay is not None:
            return replay
        assert before is not None
        impact_request = self._impact_request(context, *before)

        # External lookup happens strictly outside the catalog repository lock.
        snapshot = self._read_service_links(context, operation, impact_request)

        # Check 2: verify nothing in this model's lineage changed during lookup.
        replay, after = self.repository.read(check_state)
        if replay is not None:
            return replay
        if after != before:
            raise StaleVersionError("catalog source or listing has changed", current_version=impact_request.version)

        def command(state: CatalogStore) -> ServiceResponse:
            replay_inner = self._replay(state, key, fingerprint)
            if replay_inner is not None:
                return replay_inner
            # Check 3: re-verify version, source hash and lineage inside the atomic commit.
            current_before = self._select_paused_holder(
                state, context.tenant_id, record_id, expected_version,
                expected_portfolio_ref, expected_source_snapshot_sha256,
            )
            if current_before != before:
                raise StaleVersionError(
                    "catalog source or listing has changed", current_version=current_before[0].version,
                )
            record, rows = current_before
            now = self._clock()
            readiness = self._compute_resume_readiness(impact_request, record, rows, snapshot, now)
            verdict = evaluate_resume_command(
                readiness, record,
                pause_review_id=parsed["pause_review_id"],
                research_review_id=parsed["research_review_id"],
                source_recovery_evidence_ref=parsed["source_recovery_evidence_ref"],
                source_freshness_valid_until=parsed["source_freshness_valid_until"],
                data_freshness_decision_ref=parsed["policy_decision_refs"]["data_freshness"],
                display_rights_decision_ref=parsed["policy_decision_refs"]["display_rights"],
                now=now,
            )
            if not verdict["ok"]:
                failed = ", ".join(f"{name}:{reason}" for name, reason in verdict["blockers"])
                raise ConflictError(
                    f"paused listing does not satisfy resume conditions ({failed})",
                    code="catalog_resume_conditions_unmet",
                )
            service_impact = readiness["service_impact"]
            if parsed["service_impact_sha256"] != service_impact["preview_sha256"]:
                raise StaleVersionError("service impact must be checked again", current_version=record.version)
            restored_state = verdict["restored_state"]
            scope_result = resolve_resume_scope(
                restored_state, service_impact, parsed["resume_scope"], parsed["resumed_service_refs"],
                parsed["excluded_service_refs"],
            )

            record.state = restored_state
            record.version += 1
            record.updated_at = now
            resume_review = CatalogReview(
                id=new_id(), actor_id=context.actor_id, role=self._resume_role(context), action="resume",
                reason_code=parsed["reason_code"], evidence_ref=parsed["evidence_ref"],
                decided_at=now, note=parsed["note"],
            )
            record.reviews.append(resume_review)
            resume_summary = {
                "restored_state": restored_state,
                "pause_review_id": parsed["pause_review_id"],
                "research_review_id": parsed["research_review_id"],
                "resume_review_id": resume_review.id,
                "source_recovery_evidence_ref": parsed["source_recovery_evidence_ref"],
                "source_freshness_valid_until": wire_time(parsed["source_freshness_valid_until"]),
                "policy_decision_refs": dict(parsed["policy_decision_refs"]),
                "service_impact_sha256": service_impact["preview_sha256"],
                "resume_scope": dict(parsed["resume_scope"]),
                "resumed_service_refs": scope_result["resumed_service_refs"],
                "non_resumable_services": scope_result["non_resumable_services"],
                "deferred_application_refs": scope_result["deferred_application_refs"],
                "withheld_delivery_refs": scope_result["withheld_delivery_refs"],
                "replay_stale_signals": False,
            }
            resume_review.details = {name: value for name, value in resume_summary.items() if name != "resume_review_id"}
            self._append_audit(state, context, "catalog.resume", record.id, "accepted", parsed["reason_code"])
            self._append_event(state, record, "portfolio.catalog_resumed", {
                "portfolio_catalog_id": record.id,
                "portfolio_ref": record.external_portfolio_id,
                "snapshot_version": record.snapshot_version,
                "source_snapshot_sha256": record.source_snapshot_sha256,
                "listing_state": record.state,
                "reason_code": parsed["reason_code"],
                "pause_review_id": parsed["pause_review_id"],
                "research_review_id": parsed["research_review_id"],
                "resume_review_id": resume_review.id,
                "effective_at": wire_time(verdict["effective_at"]),
                "service_impact_sha256": service_impact["preview_sha256"],
                "resume_scope": dict(parsed["resume_scope"]),
                "resumed_service_refs": scope_result["resumed_service_refs"],
                "non_resumable_services": scope_result["non_resumable_services"],
                "deferred_application_refs": scope_result["deferred_application_refs"],
                "withheld_delivery_refs": scope_result["withheld_delivery_refs"],
                "replay_stale_signals": False,
            }, idempotency_key, correlation_id)
            response = {**self._staff_response(state, record, context), "resume_summary": resume_summary}
            state.idempotency[key] = CatalogIdempotencyReceipt(fingerprint, response, 200, f'"{record.version}"')
            return ServiceResponse(response, 200, f'"{record.version}"')

        return self.repository.atomic(command)

    # ------------------------------------------------------------------ reads
    def list_staff(self, context: ActorContext) -> ServiceResponse:
        self._require_staff(context, "list_portfolio_catalog")
        def read(state: CatalogStore) -> ServiceResponse:
            records = [row for (tenant, _), row in state.records.items() if tenant == context.tenant_id]
            records.sort(key=lambda row: (row.external_portfolio_id, *source_order(row)), reverse=True)
            return ServiceResponse({"items": [self._staff_response(state, row, context) for row in records], "next_cursor": None, "as_of": self._time(), "total_estimate": len(records)})
        return self.repository.read(read)

    def get_staff(self, context: ActorContext, record_id: str) -> ServiceResponse:
        self._require_staff(context, "get_portfolio_catalog")
        return self.repository.read(lambda state: ServiceResponse(self._staff_response(state, self._record(state, context.tenant_id, record_id), context), etag=f'"{self._record(state, context.tenant_id, record_id).version}"'))

    def preview_service_impact(
        self, context: ActorContext, record_id: str, *, expected_version: int,
        expected_portfolio_ref: str, expected_source_snapshot_sha256: str,
        expected_preview_sha256: str | None = None,
    ) -> ServiceResponse:
        """Read the selected revision again on both sides of the service-link lookup."""
        operation = "preview_service_impact"
        self._require_service_impact(context, operation)

        def current(state: CatalogStore) -> ServiceImpactRequest:
            record = self._record(state, context.tenant_id, record_id)
            if record.state == "quarantined":
                raise ConflictError("catalog source is quarantined", code="catalog_snapshot_quarantined")
            rows = self._lineage_records(state, record)
            # A draft needs a treatment preview. A scheduled approval can
            # stop sales even while an earlier listing is still in effect.
            assessable = {row.id for row in (
                self._latest_usable(rows), deciding_revision(rows, self._clock()), latest_approval(rows),
            ) if row is not None}
            if record.id not in assessable or not self._is_selected(
                record, expected_version, expected_portfolio_ref, expected_source_snapshot_sha256,
            ):
                raise StaleVersionError("catalog source or listing has changed", current_version=record.version)
            return self._impact_request(context, record, rows)

        request = self.repository.read(current)
        # Do not hold the catalog lock across a provider call or reuse an old audience.
        snapshot = self._read_service_links(context, operation, request)
        if self.repository.read(current) != request:
            raise StaleVersionError("published listing has changed", current_version=request.version)
        data = project_service_impact(request, snapshot, self._clock())
        if expected_preview_sha256 is not None and data["preview_sha256"] != expected_preview_sha256:
            raise StaleVersionError("service impact must be checked again", current_version=request.version)
        return ServiceResponse(data)

    def check_resume_readiness(
        self, context: ActorContext, record_id: str, *, expected_version: int,
        expected_portfolio_ref: str, expected_source_snapshot_sha256: str,
    ) -> ServiceResponse:
        """List what still blocks the paused listing. This never resumes anything."""
        operation = "check_resume_readiness"
        self._require_service_impact(context, operation)

        def current(state: CatalogStore) -> tuple[PortfolioCatalogRecord, list[PortfolioCatalogRecord]]:
            return self._select_paused_holder(
                state, context.tenant_id, record_id, expected_version,
                expected_portfolio_ref, expected_source_snapshot_sha256,
            )

        before = self.repository.read(current)
        request = self._impact_request(context, *before)
        snapshot = self._read_service_links(context, operation, request)
        # A receipt or review on any revision of this model can change the answer.
        if self.repository.read(current) != before:
            raise StaleVersionError("catalog source or listing has changed", current_version=request.version)
        record, rows = before
        now = self._clock()
        data = self._compute_resume_readiness(request, record, rows, snapshot, now)
        return ServiceResponse({**data, "as_of": wire_time(now)})

    def history(self, context: ActorContext, record_id: str) -> ServiceResponse:
        self._require_staff(context, "get_portfolio_catalog_history")
        def read(state: CatalogStore) -> ServiceResponse:
            record = self._record(state, context.tenant_id, record_id)
            ids = state.lineage[(context.tenant_id, record.external_portfolio_id)]
            rows = [state.records[(context.tenant_id, row_id)] for row_id in ids]
            rows.sort(key=source_order, reverse=True)
            return ServiceResponse({"items": [self._staff_response(state, row, context) for row in rows], "next_cursor": None, "as_of": self._time(), "total_estimate": len(rows)})
        return self.repository.read(read)

    def list_public(self, context: ActorContext) -> ServiceResponse:
        if context.principal_type != "customer" or "member" not in context.roles:
            self._deny(context, "list_member_portfolio_catalog")
        def read(state: CatalogStore) -> ServiceResponse:
            latest_approved: list[PortfolioCatalogRecord] = []
            now = self._clock()
            for (tenant, _portfolio), ids in state.lineage.items():
                if tenant != context.tenant_id:
                    continue
                rows = [state.records[(tenant, row_id)] for row_id in ids]
                visible = customer_record(rows, now)
                if visible is not None:
                    latest_approved.append(visible)
            latest_approved.sort(key=lambda row: row.snapshot["portfolio"]["display_name"])
            return ServiceResponse({"items": [row.to_public_api() for row in latest_approved], "next_cursor": None, "as_of": self._time(), "total_estimate": len(latest_approved)})
        return self.repository.read(read)

    def blocked_for_sale(self, tenant_id: str, versions: dict[str, tuple[int, str]]) -> frozenset[str]:
        """Check a handoff against one snapshot of the member catalogue.

        Only M05-owned models are constrained here. Other providers still have
        to pass the matching service's own offer and eligibility checks.
        """
        def read(state: CatalogStore) -> frozenset[str]:
            now = self._clock()
            blocked = set()
            for model, version in versions.items():
                ids = state.lineage.get((tenant_id, model))
                if ids is None:
                    continue
                visible = customer_record([state.records[tenant_id, key] for key in ids], now)
                if visible is None or (
                    visible.snapshot_version, visible.snapshot["client_description"]["version"]
                ) != version:
                    blocked.add(model)
            return frozenset(blocked)

        return self.repository.read(read)

    # -------------------------------------------------------------- internals
    def _normalise_snapshot(self, body: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ValidationError("catalog intake body must be an object", field_name="body")
        allowed = {"external_event_id", "external_version", "source_occurred_at", "legal_entity", "pool", "agent", "portfolio", "risk_snapshot", "performance_snapshot", "client_description", "display_rights"}
        extra = set(body) - allowed
        if extra:
            raise ValidationError(f"catalog intake has unsupported fields: {', '.join(sorted(extra))}", field_name="body")
        for field in ("external_event_id", "external_version", "source_occurred_at", "legal_entity", "pool", "agent", "portfolio", "risk_snapshot", "performance_snapshot", "client_description"):
            if field not in body:
                raise ValidationError(f"{field} is required", field_name=field)
        try:
            external_event_id = str(UUID(str(body["external_event_id"])))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValidationError("external_event_id must be a UUID", field_name="external_event_id") from exc
        external_version = body["external_version"]
        if type(external_version) is not int or external_version < 1:
            raise ValidationError("external_version must be a positive integer", field_name="external_version")
        source_occurred_at = self._parse_time(body["source_occurred_at"], "source_occurred_at")
        legal_entity = self._entity(body["legal_entity"], "legal_entity", ("external_id", "legal_name", "jurisdiction"))
        pool = self._entity(body["pool"], "pool", ("external_id", "capital_owner", "member_assets_included"))
        agent = self._entity(body["agent"], "agent", ("external_id",))
        portfolio = self._entity(body["portfolio"], "portfolio", ("external_id", "display_name", "strategy_category", "market", "portfolio_kind"))
        risk = self._entity(body["risk_snapshot"], "risk_snapshot", ("as_of", "risk_level"))
        performance = self._entity(body["performance_snapshot"], "performance_snapshot", ("as_of", "period_start", "period_end", "return_bps", "verified"))
        description = self._entity(body["client_description"], "client_description", ("version", "risk_disclosure_version", "text"))
        risk["as_of"] = wire_time(self._parse_time(risk["as_of"], "risk_snapshot.as_of"))
        performance["as_of"] = wire_time(self._parse_time(performance["as_of"], "performance_snapshot.as_of"))
        performance["period_start"] = wire_time(self._parse_time(performance["period_start"], "performance_snapshot.period_start"))
        performance["period_end"] = wire_time(self._parse_time(performance["period_end"], "performance_snapshot.period_end"))
        if type(performance["return_bps"]) is not int or not -1_000_000 <= performance["return_bps"] <= 1_000_000:
            raise ValidationError("performance_snapshot.return_bps is outside the signed integer contract", field_name="performance_snapshot.return_bps")
        if type(performance["verified"]) is not bool:
            raise ValidationError("performance_snapshot.verified must be boolean", field_name="performance_snapshot.verified")
        for field, limit in (("fee_basis", 240), ("trade_evidence_ref", 500)):
            if performance.get(field) is not None:
                performance[field] = bounded_text(performance[field], f"performance_snapshot.{field}", limit)
        if type(pool["member_assets_included"]) is not bool:
            raise ValidationError("pool.member_assets_included must be boolean", field_name="pool.member_assets_included")
        if not isinstance(risk["risk_level"], str) or risk["risk_level"] not in _RISK_LEVELS:
            raise ValidationError("risk_snapshot.risk_level is not supported", field_name="risk_snapshot.risk_level")
        for entity_name, entity, fields in (
            ("legal_entity", legal_entity, {"external_id": 256, "legal_name": 240, "jurisdiction": 80}),
            ("pool", pool, {"external_id": 256, "capital_owner": 120}),
            ("agent", agent, {"external_id": 256}),
            ("portfolio", portfolio, {"external_id": 256, "display_name": 240, "strategy_category": 120, "market": 120}),
            ("client_description", description, {"version": 80, "risk_disclosure_version": 80, "text": 12000}),
        ):
            for field, limit in fields.items():
                text = entity[field]
                if not isinstance(text, str) or not text.strip() or len(text) > limit:
                    field_name = f"{entity_name}.{field}"
                    raise ValidationError(f"{field_name} must contain 1 to {limit} characters", field_name=field_name)
        if portfolio["portfolio_kind"] != "model":
            raise ValidationError("catalogue accepts model portfolios only; member portfolios use the member workspace", code="portfolio_kind_not_model", field_name="portfolio.portfolio_kind")
        snapshot = {
            "external_event_id": external_event_id, "external_version": external_version, "source_occurred_at": source_occurred_at,
            "legal_entity": legal_entity, "pool": pool, "agent": agent, "portfolio": portfolio,
            "risk_snapshot": risk, "performance_snapshot": performance, "client_description": description,
        }
        if body.get("display_rights") is not None:
            snapshot["display_rights"] = self._display_rights(body["display_rights"])
        return snapshot

    @staticmethod
    def _display_rights(value: Any) -> dict[str, Any]:
        """Evidence that this company may show the source. The catalogue records it and never infers it."""
        if not isinstance(value, dict) or set(value) - {"evidence_ref", "source_ref"}:
            raise ValidationError("display_rights must contain evidence_ref and source_ref", field_name="display_rights")
        source_ref = value.get("source_ref")
        if not PortfolioCatalogService._is_pantheon_ref(source_ref):
            raise ValidationError("display_rights.source_ref must reference Pantheon", field_name="display_rights.source_ref")
        return {
            "evidence_ref": bounded_text(value.get("evidence_ref"), "display_rights.evidence_ref", 500),
            "source_ref": dict(source_ref),
        }

    @staticmethod
    def _is_pantheon_ref(source_ref: Any) -> bool:
        return (
            isinstance(source_ref, dict)
            and source_ref.get("system") == "pantheon"
            and all(isinstance(source_ref.get(name), str) and source_ref[name].strip() for name in ("external_id", "kind"))
        )

    @staticmethod
    def _entity(value: Any, field: str, required: tuple[str, ...]) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValidationError(f"{field} must be an object", field_name=field)
        missing = [name for name in required if name not in value]
        if missing:
            raise ValidationError(f"{field} is missing {', '.join(missing)}", field_name=field)
        return dict(value)

    @staticmethod
    def _parse_time(value: Any, field: str) -> datetime:
        if not isinstance(value, str):
            raise ValidationError(f"{field} must be an RFC3339 timestamp", field_name=field)
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValidationError(f"{field} must be an RFC3339 timestamp", field_name=field) from exc
        if parsed.tzinfo is None:
            raise ValidationError(f"{field} must include an offset", field_name=field)
        return parsed

    @staticmethod
    def _integrity_codes(snapshot: dict[str, Any]) -> list[str]:
        codes: list[str] = []
        for name in ("legal_entity", "pool", "agent", "portfolio", "risk_snapshot", "performance_snapshot"):
            if not PortfolioCatalogService._is_pantheon_ref(snapshot[name].get("source_ref")):
                codes.append(f"missing_or_invalid_{name}_source")
        performance = snapshot["performance_snapshot"]
        if performance.get("verified") is not True:
            codes.append("performance_not_verified")
        codes.extend(f"missing_{name}" for name in missing_evidence(snapshot))
        pool = snapshot["pool"]
        if pool.get("capital_owner") != "pantheon_investment_company" or pool.get("member_assets_included") is not False:
            codes.append("model_member_funds_mixed")
        risk_as_of = datetime.fromisoformat(snapshot["risk_snapshot"]["as_of"].replace("Z", "+00:00"))
        performance_as_of = datetime.fromisoformat(performance["as_of"].replace("Z", "+00:00"))
        period_start = datetime.fromisoformat(performance["period_start"].replace("Z", "+00:00"))
        period_end = datetime.fromisoformat(performance["period_end"].replace("Z", "+00:00"))
        if performance_as_of < risk_as_of:
            codes.append("performance_time_before_risk_snapshot")
        if period_start > period_end or period_end > performance_as_of:
            codes.append("performance_period_invalid")
        if max(risk_as_of, performance_as_of) > snapshot["source_occurred_at"]:
            codes.append("metric_time_after_source_snapshot")
        return sorted(set(codes))

    @staticmethod
    def _source_order_codes(prior_records: list[PortfolioCatalogRecord], snapshot: dict[str, Any]) -> list[str]:
        """Retain a late source receipt, but fence it from review/publication.

        Pantheon supplies both the monotonically increasing source revision and
        the time at which it occurred. Arrival order is only an audit fact and
        must not decide which client listing is current.
        """
        latest = max(
            (record for record in prior_records if not record.integrity_codes),
            key=source_order,
            default=None,
        )
        if latest is None:
            return []
        version = snapshot["external_version"]
        occurred_at = snapshot["source_occurred_at"]
        if version < latest.snapshot_version:
            return ["source_version_stale"]
        if version > latest.snapshot_version and occurred_at < latest.source_occurred_at:
            return ["source_occurred_at_stale"]
        return []

    def _transition(
        self, context: ActorContext, record: PortfolioCatalogRecord, action: str, *, recheck: bool,
    ) -> tuple[str, str]:
        if record.state == "quarantined":
            raise ConflictError("quarantined Pantheon snapshot cannot be reviewed; submit a corrected source snapshot", code="catalog_snapshot_quarantined")
        if action == "request_changes":
            if context.roles.isdisjoint(_STAFF_READ_ROLES):
                self._deny(context, action)
            if record.state not in {"pending_product", "pending_research", "pending_compliance", "approved"}:
                raise ConflictError("portfolio listing cannot be returned from its current state", code="catalog_state_transition_invalid")
            return "changes_requested", "portfolio.catalog_changes_requested"
        if action == "pause":
            if context.roles.isdisjoint(_PAUSE_ROLES):
                self._deny(context, action)
            if record.state not in {"approved", "pending_product", "pending_research", "pending_compliance"}:
                raise ConflictError("portfolio listing cannot be paused from its current state", code="catalog_state_transition_invalid")
            return "paused", "portfolio.catalog_paused"
        needed_role = _ROLE_FOR_ACTION[action]
        if needed_role not in context.roles:
            self._deny(context, action)
        required_state = {
            "product_verified": "pending_product",
            "research_verified": "pending_research",
            "compliance_approved": "pending_compliance",
        }[action]
        if record.state != required_state and not (action == "research_verified" and recheck):
            raise ConflictError("catalog review is out of order", code="catalog_review_out_of_order")
        return {
            "product_verified": ("pending_research", "portfolio.catalog_product_verified"),
            "research_verified": ("pending_compliance", "portfolio.catalog_research_verified"),
            "compliance_approved": ("approved", "portfolio.catalog_approved"),
        }[action]

    @staticmethod
    def _pause_or_changes_role(context: ActorContext, action: str) -> str:
        # Persist the effective authorized role deterministically.  Set
        # iteration made multi-role review evidence non-reproducible and also
        # mislabelled a compliance supervisor's pause as product work.
        allowed = _PAUSE_ROLES if action == "pause" else _STAFF_READ_ROLES
        return next(role for role in _REVIEW_ROLE_PRIORITY if role in allowed and role in context.roles)

    @staticmethod
    def _resume_role(context: ActorContext) -> str:
        return next(role for role in _REVIEW_ROLE_PRIORITY if role in _RESUME_ROLES and role in context.roles)

    def _select_paused_holder(
        self, state: CatalogStore, tenant_id: str, record_id: str,
        expected_version: int, expected_portfolio_ref: str, expected_source_snapshot_sha256: str,
    ) -> tuple[PortfolioCatalogRecord, list[PortfolioCatalogRecord]]:
        record = self._record(state, tenant_id, record_id)
        if not self._is_selected(record, expected_version, expected_portfolio_ref, expected_source_snapshot_sha256):
            raise StaleVersionError("catalog source or listing has changed", current_version=record.version)
        if record.state != "paused":
            raise ConflictError("portfolio listing is not paused", code="catalog_listing_not_paused")
        rows = self._lineage_records(state, record)
        holder = paused_holder(rows)
        if holder is None or holder.id != record.id:
            raise StaleVersionError("another revision now decides this listing", current_version=record.version)
        return record, rows

    def _compute_resume_readiness(
        self, request: ServiceImpactRequest, record: PortfolioCatalogRecord,
        rows: list[PortfolioCatalogRecord], snapshot: ServiceLinkSnapshot | None, now: datetime,
    ) -> dict[str, Any]:
        usable = self._latest_usable(rows)
        return project_resume_readiness(
            record, latest_approval(rows), usable, unresolved_quarantine(rows),
            project_service_impact(request, snapshot, now), source_order=source_order,
        )

    @staticmethod
    def _require_expected_version(expected_version: int | None) -> int:
        if expected_version is None:
            raise PreconditionRequiredError("If-Match is required", field_name="If-Match")
        if type(expected_version) is not int or expected_version < 1:
            raise ValidationError("If-Match must be a positive integer", field_name="If-Match")
        return expected_version

    @staticmethod
    def _require_idempotency_key(idempotency_key: str) -> str:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValidationError("Idempotency-Key is required", field_name="Idempotency-Key")
        return idempotency_key

    @staticmethod
    def _optional_non_empty_str(value: Any, field_name: str) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValidationError(f"{field_name} must be a string", field_name=field_name)
        stripped = value.strip()
        return stripped or None

    @staticmethod
    def _required_non_empty_str(value: Any, field_name: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValidationError(f"{field_name} is required", field_name=field_name)
        return value.strip()

    def _parse_confirm_resume_risk_body(self, body: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ValidationError("confirm_resume_risk body must be an object", field_name="body")
        allowed = {"pause_review_id", "reason_code", "evidence_ref", "note"}
        if set(body) - allowed:
            raise ValidationError("confirm_resume_risk body contains unsupported fields", field_name="body")
        note = body.get("note")
        if note is not None and not isinstance(note, str):
            raise ValidationError("note must be a string", field_name="note")
        return {
            "pause_review_id": self._required_non_empty_str(body.get("pause_review_id"), "pause_review_id"),
            "reason_code": self._required_non_empty_str(body.get("reason_code"), "reason_code"),
            "evidence_ref": self._required_non_empty_str(body.get("evidence_ref"), "evidence_ref"),
            "note": note,
        }

    def _parse_resume_body(self, body: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ValidationError("resume body must be an object", field_name="body")
        allowed = {
            "reason_code", "evidence_ref", "pause_review_id", "research_review_id",
            "source_recovery_evidence_ref", "source_freshness_valid_until", "policy_decision_refs",
            "service_impact_sha256", "resume_scope", "resumed_service_refs", "excluded_service_refs", "note",
        }
        if set(body) - allowed:
            raise ValidationError("resume body contains unsupported fields", field_name="body")
        reason_code = self._required_non_empty_str(body.get("reason_code"), "reason_code")
        evidence_ref = self._required_non_empty_str(body.get("evidence_ref"), "evidence_ref")
        pause_review_id = self._required_non_empty_str(body.get("pause_review_id"), "pause_review_id")
        research_review_id = self._optional_non_empty_str(body.get("research_review_id"), "research_review_id")
        source_recovery_evidence_ref = self._optional_non_empty_str(
            body.get("source_recovery_evidence_ref"), "source_recovery_evidence_ref",
        )
        raw_freshness = body.get("source_freshness_valid_until")
        source_freshness_valid_until = (
            None if raw_freshness is None else self._parse_time(raw_freshness, "source_freshness_valid_until")
        )
        service_impact_sha256 = self._optional_non_empty_str(
            body.get("service_impact_sha256"), "service_impact_sha256",
        )
        if service_impact_sha256 is not None and not _SHA256_RE.match(service_impact_sha256):
            raise ValidationError(
                "service_impact_sha256 must be a lowercase SHA-256 hex string",
                field_name="service_impact_sha256",
            )
        raw_policy = body.get("policy_decision_refs")
        if raw_policy is None:
            raw_policy = {}
        if not isinstance(raw_policy, dict) or set(raw_policy) - {"data_freshness", "display_rights"}:
            raise ValidationError(
                "policy_decision_refs must be an object with data_freshness and/or display_rights",
                field_name="policy_decision_refs",
            )
        policy_decision_refs = {
            "data_freshness": self._optional_non_empty_str(
                raw_policy.get("data_freshness"), "policy_decision_refs.data_freshness",
            ),
            "display_rights": self._optional_non_empty_str(
                raw_policy.get("display_rights"), "policy_decision_refs.display_rights",
            ),
        }
        resume_scope = parse_resume_scope(body.get("resume_scope"))
        resumed_service_refs, excluded_service_refs = parse_service_refs(body)
        note = body.get("note")
        if note is not None and not isinstance(note, str):
            raise ValidationError("note must be a string", field_name="note")
        freshness_wire = wire_time(source_freshness_valid_until) if source_freshness_valid_until else None
        canonical = {
            "reason_code": reason_code,
            "evidence_ref": evidence_ref,
            "pause_review_id": pause_review_id,
            "research_review_id": research_review_id,
            "source_recovery_evidence_ref": source_recovery_evidence_ref,
            "source_freshness_valid_until": freshness_wire,
            "policy_decision_refs": policy_decision_refs,
            "service_impact_sha256": service_impact_sha256,
            "resume_scope": resume_scope,
            "resumed_service_refs": resumed_service_refs,
            "excluded_service_refs": excluded_service_refs,
            "note": note,
        }
        return {**canonical, "source_freshness_valid_until": source_freshness_valid_until, "canonical": canonical}

    @staticmethod
    def _lineage_records(state: CatalogStore, record: PortfolioCatalogRecord) -> list[PortfolioCatalogRecord]:
        ids = state.lineage.get((record.tenant_id, record.external_portfolio_id), [])
        return [state.records[(record.tenant_id, row_id)] for row_id in ids]

    @staticmethod
    def _latest_usable(rows: list[PortfolioCatalogRecord]) -> PortfolioCatalogRecord:
        # A retained metrics receipt is evidence only. It never becomes the revision under decision.
        return max(
            (row for row in rows if not row.integrity_codes and row.state != "snapshot_retained"), key=source_order,
        )

    @classmethod
    def _is_routine(cls, prior_records: list[PortfolioCatalogRecord], snapshot: dict[str, Any]) -> bool:
        """A receipt that only moves dates, metrics or receipt references needs no new review.

        It must follow a revision that is live or already under review. A paused or
        returned one needs a decision, so its next receipt opens a case.
        """
        if not any(not row.integrity_codes for row in prior_records):
            return False
        if unresolved_quarantine(prior_records):
            return False
        current = cls._latest_usable(prior_records)
        return (current.state in PUBLIC_CATALOG_STATES or current.state in _PENDING_STATES) and (
            compare(prior_records, current, snapshot)[0] == ROUTINE
        )

    @staticmethod
    def _is_selected(record: PortfolioCatalogRecord, version: int, portfolio_ref: str, source_sha256: str) -> bool:
        return (
            type(version) is int
            and record.version == version
            and record.external_portfolio_id == portfolio_ref
            and record.source_snapshot_sha256 == source_sha256
        )

    def _impact_request(
        self, context: ActorContext, record: PortfolioCatalogRecord, rows: list[PortfolioCatalogRecord],
    ) -> ServiceImpactRequest:
        published = published_record(rows, self._clock())
        return ServiceImpactRequest(
            context, record.id, record.external_portfolio_id, record.version, record.snapshot_version,
            record.source_snapshot_sha256, published.snapshot_version if published else None,
        )

    def _read_service_links(
        self, context: ActorContext, operation: str, request: ServiceImpactRequest,
    ) -> ServiceLinkSnapshot | None:
        try:
            return self._service_links.read(request) if self._service_links is not None else None
        except ForbiddenError:
            self._deny(context, operation)
        except (DependencyUnavailableError, TimeoutError, ConnectionError):
            return None

    def _staff_response(self, state: CatalogStore, record: PortfolioCatalogRecord, context: ActorContext) -> dict[str, Any]:
        rows, now = self._lineage_records(state, record), self._clock()
        published = published_record(rows, now)
        actions = self._allowed_actions(context, record, recheck=_needs_recheck(rows, record),
                                        restrict=can_restrict(rows, record))
        blocker = source_change(rows, record) if record.state in _PENDING_STATES else None
        if blocker or missing_evidence(record.snapshot):
            actions = [action for action in actions if action not in _FORWARD_ACTIONS]
        if not blocker and record.state in {"pending_product", "pending_research", "paused"}:
            # A text draft may still be edited and checked, but cannot be approved.
            blocker = unresolved_quarantine(rows)
        return record.to_staff_api(
            allowed_actions=actions,
            published_listing_version=published.snapshot_version if published else None,
            facts=staff_facts(
                rows, record, now, sync_connected=self._external_sync is not None, source_blocker=blocker,
            ),
        )

    @staticmethod
    def _allowed_actions(
        context: ActorContext, record: PortfolioCatalogRecord, *, recheck: bool, restrict: bool,
    ) -> list[str]:
        if record.state in {"quarantined", "snapshot_retained"}:
            return []
        actions: list[str] = []
        if record.state == "pending_product" and "product_operator" in context.roles:
            actions.append("product_verified")
        if (record.state == "pending_research" or recheck) and "research_supervisor" in context.roles:
            actions.append("research_verified")
        if record.state == "pending_compliance" and not recheck and "compliance_reviewer" in context.roles:
            actions.append("compliance_approved")
        if record.state in _PENDING_STATES or (record.state == "approved" and restrict):
            if not context.roles.isdisjoint(_STAFF_READ_ROLES):
                actions.append("request_changes")
            if restrict and not context.roles.isdisjoint(_PAUSE_ROLES):
                actions.append("pause")
        return actions

    @staticmethod
    def _record(state: CatalogStore, tenant_id: str, record_id: str) -> PortfolioCatalogRecord:
        record = state.records.get((tenant_id, record_id))
        if record is None:
            raise NotFoundError("catalogue portfolio was not found")
        return record

    @staticmethod
    def _replay(state: CatalogStore, key: tuple[str, str, str, str], fingerprint: str) -> ServiceResponse | None:
        receipt = state.idempotency.get(key)
        if receipt is None:
            return None
        if receipt.payload_sha256 != fingerprint:
            raise ConflictError("idempotency key was reused with different content", code="idempotency_payload_mismatch")
        return ServiceResponse(dict(receipt.response), receipt.status, receipt.etag, True)

    def _require_integration(self, context: ActorContext, operation: str) -> None:
        if context.principal_type != "integration" or "pantheon_adapter" not in context.roles:
            self._deny(context, operation)

    def _require_staff(self, context: ActorContext, operation: str) -> None:
        if context.principal_type != "staff" or context.roles.isdisjoint(_STAFF_READ_ROLES):
            self._deny(context, operation)

    def _require_service_impact(self, context: ActorContext, operation: str) -> None:
        self._require_staff(context, operation)
        # Local port precondition only. Existing catalog roles alone cannot grant
        # access to service records, and a string is not a set of exact grants.
        if not isinstance(context.scopes, frozenset) or IMPACT_SCOPE not in context.scopes:
            self._deny(context, operation)

    def _require_resume(self, context: ActorContext, operation: str) -> None:
        if (
            context.principal_type != "staff"
            or context.roles.isdisjoint(_RESUME_ROLES)
            or not isinstance(context.scopes, frozenset)
            or IMPACT_SCOPE not in context.scopes
        ):
            self._deny(context, operation)

    def _deny(self, context: ActorContext, operation: str) -> None:
        self.repository.atomic(lambda state: self._append_audit(state, context, f"catalog.{operation}", None, "denied", "forbidden"))
        raise ForbiddenError("principal is not allowed to access the portfolio catalogue")

    def _append_audit(self, state: CatalogStore, context: ActorContext, action: str, aggregate_id: str | None, result: str, reason_code: str | None) -> None:
        state.audit_events.append(CatalogAuditEvent(new_id(), context.tenant_id, context.actor_id, action, aggregate_id, result, reason_code, self._clock()))

    def _append_event(self, state: CatalogStore, record: PortfolioCatalogRecord, event_type: str, payload: dict[str, Any], idempotency_key: str, correlation_id: str) -> None:
        sequence = max((event.sequence_no for event in state.outbox.values() if event.tenant_id == record.tenant_id and event.aggregate_id == record.id), default=0) + 1
        event = CatalogOutboxEvent(new_id(), record.tenant_id, event_type, record.id, record.version, sequence, payload, idempotency_key, correlation_id, self._clock(), self._clock())
        state.outbox[(record.tenant_id, event.event_id)] = event

    def _time(self) -> str:
        return wire_time(self._clock())
