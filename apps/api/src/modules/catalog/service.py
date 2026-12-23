from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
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
from .repository import CatalogRepository, CatalogStore
from .resume_readiness import project_resume_readiness
from .service_impact import ServiceImpactRequest, ServiceLinkPort, ServiceLinkSnapshot, project_service_impact


_STAFF_READ_ROLES = frozenset({"product_operator", "research_supervisor", "compliance_reviewer", "compliance_supervisor"})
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
    ) -> None:
        if environment == "production" and getattr(repository, "is_fake", False):
            raise RuntimeError("fake portfolio catalogue repository is forbidden in production")
        if environment == "production" and getattr(service_links, "is_fake", False):
            raise RuntimeError("fake service links are forbidden in production")
        self.repository = repository
        self._clock = clock
        self._service_links = service_links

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
            record = PortfolioCatalogRecord(
                id=new_id(), tenant_id=context.tenant_id, external_event_id=normalized["external_event_id"],
                external_portfolio_id=normalized["portfolio"]["external_id"], snapshot_version=snapshot_version,
                source_occurred_at=normalized["source_occurred_at"], received_at=self._clock(), snapshot=normalized,
                source_snapshot_sha256=fingerprint, integrity_codes=tuple(integrity_codes),
                state="quarantined" if integrity_codes else "pending_product",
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
        if set(body) - {"action", "reason_code", "evidence_ref", "note"}:
            raise ValidationError("review body contains unsupported fields", field_name="body")
        action = body.get("action")
        if not isinstance(action, str) or action not in _ALLOWED_ACTIONS:
            raise ValidationError("catalog review action is not supported", field_name="action")
        reason = body.get("reason_code")
        evidence = body.get("evidence_ref")
        if not isinstance(reason, str) or not reason.strip():
            raise ValidationError("reason_code is required", field_name="reason_code")
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValidationError("evidence_ref is required", field_name="evidence_ref")
        fingerprint = canonical_hash(body)
        key = (context.tenant_id, context.actor_id, f"review_portfolio_catalog:{record_id}", idempotency_key)
        correlation_id = correlation_id or new_id()

        def command(state: CatalogStore) -> ServiceResponse:
            replay = self._replay(state, key, fingerprint)
            if replay is not None:
                return replay
            record = self._record(state, context.tenant_id, record_id)
            if record.version != expected_version:
                raise StaleVersionError("catalog listing has changed", current_version=record.version)
            next_state, event_type = self._transition(context, record, action)
            if action == "compliance_approved":
                current = self._latest_approval(self._lineage_records(state, record))
                if current and current.snapshot_version > record.snapshot_version:
                    raise ConflictError("a newer Pantheon revision already reached approval", code="catalog_source_version_stale")
            record.state = next_state
            record.version += 1
            record.updated_at = self._clock()
            role = _ROLE_FOR_ACTION.get(action) or self._pause_or_changes_role(context, action)
            record.reviews.append(CatalogReview(
                id=new_id(), actor_id=context.actor_id, role=role, action=action, reason_code=reason.strip(),
                evidence_ref=evidence.strip(), decided_at=record.updated_at,
                note=body.get("note") if isinstance(body.get("note"), str) else None,
            ))
            self._append_audit(state, context, f"catalog.{action}", record.id, "accepted", reason.strip())
            self._append_event(state, record, event_type, {
                "portfolio_catalog_id": record.id,
                "portfolio_ref": record.external_portfolio_id,
                "snapshot_version": record.snapshot_version,
                "listing_state": record.state,
                "reason_code": reason.strip(),
            }, idempotency_key, correlation_id)
            response = self._staff_response(state, record, context)
            state.idempotency[key] = CatalogIdempotencyReceipt(fingerprint, response, 200, f'"{record.version}"')
            return ServiceResponse(response, 200, f'"{record.version}"')

        return self.repository.atomic(command)

    # ------------------------------------------------------------------ reads
    def list_staff(self, context: ActorContext) -> ServiceResponse:
        self._require_staff(context, "list_portfolio_catalog")
        def read(state: CatalogStore) -> ServiceResponse:
            records = [row for (tenant, _), row in state.records.items() if tenant == context.tenant_id]
            records.sort(key=lambda row: (row.external_portfolio_id, *self._source_order(row)), reverse=True)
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
            if self._latest_usable(rows).id != record.id or not self._is_selected(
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
            record = self._record(state, context.tenant_id, record_id)
            if not self._is_selected(record, expected_version, expected_portfolio_ref, expected_source_snapshot_sha256):
                raise StaleVersionError("catalog source or listing has changed", current_version=record.version)
            if record.state != "paused":
                raise ConflictError("portfolio listing is not paused", code="catalog_listing_not_paused")
            rows = self._lineage_records(state, record)
            # The latest approval decides whether the model is listed, so its
            # pause is the one to resolve. A model that was never approved is
            # held by its newest paused revision.
            holder = self._latest_approval(rows) or max(
                (row for row in rows if row.state == "paused"), key=self._source_order,
            )
            if holder.id != record.id:
                raise StaleVersionError("another revision now decides this listing", current_version=record.version)
            return record, rows

        before = self.repository.read(current)
        request = self._impact_request(context, *before)
        snapshot = self._read_service_links(context, operation, request)
        # A receipt or review on any revision of this model can change the answer.
        if self.repository.read(current) != before:
            raise StaleVersionError("catalog source or listing has changed", current_version=request.version)
        record, rows = before
        now = self._clock()
        usable = self._latest_usable(rows)
        newer_quarantine = max(
            (row for row in rows if row.integrity_codes and self._source_order(row) > self._source_order(usable)),
            key=self._source_order, default=None,
        )
        # Lineage keeps receipt order; _source_order decides which revision is newer.
        data = project_resume_readiness(
            record, self._latest_approval(rows), usable, rows[-1], newer_quarantine,
            project_service_impact(request, snapshot, now), source_order=self._source_order,
        )
        return ServiceResponse({**data, "as_of": wire_time(now)})

    def history(self, context: ActorContext, record_id: str) -> ServiceResponse:
        self._require_staff(context, "get_portfolio_catalog_history")
        def read(state: CatalogStore) -> ServiceResponse:
            record = self._record(state, context.tenant_id, record_id)
            ids = state.lineage[(context.tenant_id, record.external_portfolio_id)]
            rows = [state.records[(context.tenant_id, row_id)] for row_id in ids]
            rows.sort(key=self._source_order, reverse=True)
            return ServiceResponse({"items": [self._staff_response(state, row, context) for row in rows], "next_cursor": None, "as_of": self._time(), "total_estimate": len(rows)})
        return self.repository.read(read)

    def list_public(self, context: ActorContext) -> ServiceResponse:
        if context.principal_type != "customer" or "member" not in context.roles:
            self._deny(context, "list_member_portfolio_catalog")
        def read(state: CatalogStore) -> ServiceResponse:
            latest_approved: list[PortfolioCatalogRecord] = []
            for (tenant, _portfolio), ids in state.lineage.items():
                if tenant != context.tenant_id:
                    continue
                rows = [state.records[(tenant, row_id)] for row_id in ids]
                published = self._published_record(rows)
                if published is not None:
                    latest_approved.append(published)
            latest_approved.sort(key=lambda row: row.snapshot["portfolio"]["display_name"])
            return ServiceResponse({"items": [row.to_public_api() for row in latest_approved], "next_cursor": None, "as_of": self._time(), "total_estimate": len(latest_approved)})
        return self.repository.read(read)

    # -------------------------------------------------------------- internals
    def _normalise_snapshot(self, body: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ValidationError("catalog intake body must be an object", field_name="body")
        allowed = {"external_event_id", "external_version", "source_occurred_at", "legal_entity", "pool", "agent", "portfolio", "risk_snapshot", "performance_snapshot", "client_description"}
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
        return {
            "external_event_id": external_event_id, "external_version": external_version, "source_occurred_at": source_occurred_at,
            "legal_entity": legal_entity, "pool": pool, "agent": agent, "portfolio": portfolio,
            "risk_snapshot": risk, "performance_snapshot": performance, "client_description": description,
        }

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
            source_ref = snapshot[name].get("source_ref")
            if (
                not isinstance(source_ref, dict)
                or source_ref.get("system") != "pantheon"
                or not isinstance(source_ref.get("external_id"), str)
                or not source_ref["external_id"].strip()
                or not isinstance(source_ref.get("kind"), str)
                or not source_ref["kind"].strip()
            ):
                codes.append(f"missing_or_invalid_{name}_source")
        performance = snapshot["performance_snapshot"]
        if performance.get("verified") is not True:
            codes.append("performance_not_verified")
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
    def _source_order(record: PortfolioCatalogRecord) -> tuple[int, datetime]:
        """The signed Pantheon revision order, never local receipt order."""
        return (record.snapshot_version, record.source_occurred_at)

    @staticmethod
    def _source_order_codes(prior_records: list[PortfolioCatalogRecord], snapshot: dict[str, Any]) -> list[str]:
        """Retain a late source receipt, but fence it from review/publication.

        Pantheon supplies both the monotonically increasing source revision and
        the time at which it occurred. Arrival order is only an audit fact and
        must not decide which client listing is current.
        """
        latest = max(
            (record for record in prior_records if not record.integrity_codes),
            key=PortfolioCatalogService._source_order,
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

    def _transition(self, context: ActorContext, record: PortfolioCatalogRecord, action: str) -> tuple[str, str]:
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
        if record.state != required_state:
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
    def _lineage_records(state: CatalogStore, record: PortfolioCatalogRecord) -> list[PortfolioCatalogRecord]:
        ids = state.lineage.get((record.tenant_id, record.external_portfolio_id), [])
        return [state.records[(record.tenant_id, row_id)] for row_id in ids]

    @classmethod
    def _latest_usable(cls, rows: list[PortfolioCatalogRecord]) -> PortfolioCatalogRecord:
        return max((row for row in rows if not row.integrity_codes), key=cls._source_order)

    @staticmethod
    def _is_selected(record: PortfolioCatalogRecord, version: int, portfolio_ref: str, source_sha256: str) -> bool:
        return (
            type(version) is int
            and record.version == version
            and record.external_portfolio_id == portfolio_ref
            and record.source_snapshot_sha256 == source_sha256
        )

    @classmethod
    def _latest_approval(cls, rows: list[PortfolioCatalogRecord]) -> PortfolioCatalogRecord | None:
        # A pending revision can be returned independently from the live
        # listing. Once approved, a revision is the supersession boundary
        # even if staff later pause or return it.
        return max(
            (row for row in rows if row.state in PUBLIC_CATALOG_STATES
             or any(review.action == "compliance_approved" for review in row.reviews)),
            key=cls._source_order,
            default=None,
        )

    @classmethod
    def _published_record(cls, rows: list[PortfolioCatalogRecord]) -> PortfolioCatalogRecord | None:
        latest = cls._latest_approval(rows)
        return latest if latest and latest.state in PUBLIC_CATALOG_STATES else None

    def _impact_request(
        self, context: ActorContext, record: PortfolioCatalogRecord, rows: list[PortfolioCatalogRecord],
    ) -> ServiceImpactRequest:
        published = self._published_record(rows)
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
        published = self._published_record(self._lineage_records(state, record))
        return record.to_staff_api(
            allowed_actions=self._allowed_actions(context, record),
            published_listing_version=published.snapshot_version if published else None,
        )

    @staticmethod
    def _allowed_actions(context: ActorContext, record: PortfolioCatalogRecord) -> list[str]:
        if record.state == "quarantined":
            return []
        actions: list[str] = []
        if record.state == "pending_product" and "product_operator" in context.roles:
            actions.append("product_verified")
        if record.state == "pending_research" and "research_supervisor" in context.roles:
            actions.append("research_verified")
        if record.state == "pending_compliance" and "compliance_reviewer" in context.roles:
            actions.append("compliance_approved")
        if record.state in {"pending_product", "pending_research", "pending_compliance", "approved"} and not context.roles.isdisjoint(_STAFF_READ_ROLES):
            actions.append("request_changes")
        if record.state in {"pending_product", "pending_research", "pending_compliance", "approved"} and not context.roles.isdisjoint(_PAUSE_ROLES):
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
        if not isinstance(context.scopes, frozenset) or "catalog:service_impact:read" not in context.scopes:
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
        return self._clock().astimezone().isoformat(timespec="microseconds").replace("+00:00", "Z")
