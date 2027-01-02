"""M11 command/query application service.

Every state-changing operation runs through one repository callback, so domain
state, audit, outbox and the idempotency receipt commit atomically — the same
discipline as modules/customer_identity_application/service.py (M01) and
modules/crm/service.py (M10). ``ownership.assignment`` rows always keep the
customer's timeline gap-free: at most one row per customer has ``valid_until is
None`` at any time, and it is either a ``sales`` row (a real maintenance owner) or
a ``company_pool`` row (available for redevelopment). Only ``sales`` rows are ever
rendered as a ``MaintenanceAssignment`` API resource.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
from typing import Any, Callable

from .domain import (
    ASSIGNMENT_STATES,
    Assignment,
    AuditEvent,
    ActorContext,
    ClaimEvidence,
    ConflictError,
    DEFAULT_POLICY_CODE,
    DependencyUnavailableError,
    DomainError,
    EmployeeDeparture,
    ForbiddenError,
    IdempotencyReceipt,
    NotFoundError,
    OutboxEvent,
    POOL_ENTRY_STATES,
    PolicyVersion,
    PoolEntry,
    PoolEvaluation,
    PreconditionRequiredError,
    StaleVersionError,
    UnauthorizedError,
    ValidationError,
    canonical_hash,
    is_policy_effective,
    new_id,
    require_uuid,
    select_effective_policy,
    utc_now,
    wire_time,
)
from .ports import EvidencePort, RestrictionPort, RestrictionStatus, evaluate_restriction
from .repository import InMemoryRepository, StoreState


_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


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


class OwnershipPoolService:
    def __init__(
        self,
        repository: InMemoryRepository,
        evidence: EvidencePort,
        restriction: RestrictionPort,
        *,
        clock: Callable[[], datetime] = utc_now,
        environment: str = "test",
    ) -> None:
        if environment == "production" and any(
            getattr(adapter, "is_fake", False) for adapter in (repository, evidence, restriction)
        ):
            raise RuntimeError("fake M11 adapters are forbidden in production")
        self.repository = repository
        self.evidence = evidence
        self.restriction = restriction
        self._clock = clock

    # ---- company-pool policy administration -------------------------------
    # ``propose_policy_version`` and ``approve_policy_version`` pre-date the
    # public M11 policy lifecycle operations.  Keep these as the single source
    # of the version/SoD transition rules: the published command adapters below
    # only validate the wire body and then call them.

    def create_company_pool_policy(
        self,
        context: ActorContext,
        body: dict[str, Any],
        *,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Create a draft version of the single company-pool lapse policy."""
        correlation_id = self._correlation(correlation_id)
        try:
            self._authorize_staff(context, {"sales_supervisor"})
            self._body(body, {"lapse_days", "departure_immediate"}, {"lapse_days", "departure_immediate"})
            lapse_days = body["lapse_days"]
            departure_immediate = body["departure_immediate"]
            if not isinstance(lapse_days, int) or isinstance(lapse_days, bool) or lapse_days <= 0:
                raise ValidationError("lapse_days must be a positive integer", field_name="lapse_days")
            if not isinstance(departure_immediate, bool):
                raise ValidationError("departure_immediate must be a boolean", field_name="departure_immediate")
        except DomainError as exc:
            self._audit_failure(context, "create_company_pool_policy", correlation_id, exc.code)
            raise
        return self.propose_policy_version(
            context,
            policy_code=DEFAULT_POLICY_CODE,
            lapse_days=lapse_days,
            departure_immediate=departure_immediate,
            idempotency_key=idempotency_key,
            correlation_id=correlation_id,
        )

    def propose_policy_version(
        self,
        context: ActorContext,
        *,
        policy_code: str = DEFAULT_POLICY_CODE,
        lapse_days: int = 7,
        departure_immediate: bool = True,
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        try:
            self._authorize_staff(context, {"sales_supervisor"})
            if not isinstance(policy_code, str) or not 1 <= len(policy_code) <= 80:
                raise ValidationError("policy_code must contain 1 to 80 characters", field_name="policy_code")
            if not isinstance(lapse_days, int) or isinstance(lapse_days, bool) or lapse_days <= 0:
                raise ValidationError("lapse_days must be a positive integer", field_name="lapse_days")
            if not isinstance(departure_immediate, bool):
                raise ValidationError("departure_immediate must be a boolean", field_name="departure_immediate")
        except DomainError as exc:
            if idempotency_key is not None:
                self._audit_failure(context, "create_company_pool_policy", correlation_id, exc.code)
            raise
        now = self._clock()

        def create(state: StoreState) -> PolicyVersion:
            self._reject_departed_actor(state, context, now)
            existing_versions = [
                policy.policy_version for (tenant, _), policy in state.policies.items()
                if tenant == context.tenant_id and policy.policy_code == policy_code
            ]
            policy = PolicyVersion(
                id=new_id(),
                tenant_id=context.tenant_id,
                created_at=now,
                updated_at=now,
                policy_code=policy_code,
                policy_version=max(existing_versions, default=0) + 1,
                proposed_by=context.actor_id,
                lapse_days=lapse_days,
                departure_immediate=departure_immediate,
            )
            state.policies[(context.tenant_id, policy.id)] = policy
            state.policy_by_code[(context.tenant_id, policy.wire_code)] = policy.id
            return policy

        if idempotency_key is None:
            policy = self.repository.atomic(create)
            return ServiceResponse(self._policy_api(policy, context), 201, self._etag(policy.version))

        def mutate(state: StoreState) -> _Outcome:
            return self._policy_outcome(create(state), context, 201)

        return self._run_command(
            context,
            "create_company_pool_policy",
            idempotency_key,
            {"policy_code": policy_code, "lapse_days": lapse_days, "departure_immediate": departure_immediate},
            correlation_id,
            mutate,
        )

    def approve_company_pool_policy(
        self,
        context: ActorContext,
        policy_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Approve a draft with the existing separate-supervisor rule."""
        correlation_id = self._correlation(correlation_id)
        try:
            self._authorize_staff(context, {"sales_supervisor"})
            self._body(body, {"decision"}, {"decision"})
            if body["decision"] != "approve":
                raise ValidationError("decision must be approve", field_name="decision")
        except DomainError as exc:
            self._audit_failure(context, "approve_company_pool_policy", correlation_id, exc.code)
            raise
        return self.approve_policy_version(
            context,
            policy_id,
            expected_version=expected_version,
            idempotency_key=idempotency_key,
            correlation_id=correlation_id,
        )

    def approve_policy_version(
        self,
        context: ActorContext,
        policy_id: str,
        *,
        expected_version: int | None,
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        try:
            self._authorize_staff(context, {"sales_supervisor"})
            policy_id = require_uuid(policy_id, "policy_id")
        except DomainError as exc:
            if idempotency_key is not None:
                self._audit_failure(context, "approve_company_pool_policy", correlation_id, exc.code)
            raise
        now = self._clock()

        def approve(state: StoreState) -> PolicyVersion:
            self._reject_departed_actor(state, context, now)
            policy = state.policies.get((context.tenant_id, policy_id))
            if not policy:
                raise NotFoundError("policy version was not found")
            self._cas(policy.version, expected_version)
            if policy.approval_status != "draft":
                raise ConflictError("only a draft policy can be approved", code="policy_not_draft")
            if policy.proposed_by == context.actor_id:
                raise ForbiddenError("approver must differ from proposer", code="approval_requires_separate_actor")
            policy.approval_status = "approved"
            policy.approved_by = context.actor_id
            policy.approved_at = now
            policy.updated_at = now
            policy.version += 1
            return policy

        if idempotency_key is None:
            policy = self.repository.atomic(approve)
            return ServiceResponse(self._policy_api(policy, context), 200, self._etag(policy.version))

        def mutate(state: StoreState) -> _Outcome:
            return self._policy_outcome(approve(state), context, 200)

        return self._run_command(
            context,
            "approve_company_pool_policy",
            idempotency_key,
            {"policy_id": policy_id, "decision": "approve"},
            correlation_id,
            mutate,
        )

    def get_current_company_pool_policy(
        self,
        context: ActorContext,
        *,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Return the highest approved company-pool version in this tenant."""
        correlation_id = self._correlation(correlation_id)
        try:
            self._authorize_staff(context, {"sales_supervisor"})
        except DomainError as exc:
            self._audit_failure(context, "get_current_company_pool_policy", correlation_id, exc.code)
            raise

        def query(state: StoreState) -> ServiceResponse:
            policy = select_effective_policy(state.policies.values(), context.tenant_id, self._clock())
            if policy is None:
                raise NotFoundError("no approved company pool policy was found", code="current_policy_not_found")
            self._audit(
                state,
                context,
                "get_current_company_pool_policy",
                "company_pool_policy",
                policy.id,
                policy.version,
                correlation_id,
                "succeeded",
            )
            return ServiceResponse(self._policy_api(policy, context), 200, self._etag(policy.version))

        try:
            return self.repository.atomic(query)
        except DomainError as exc:
            self._audit_failure(context, "get_current_company_pool_policy", correlation_id, exc.code)
            raise

    def _policy_api(self, policy: PolicyVersion, context: ActorContext) -> dict[str, Any]:
        return {
            "id": policy.id,
            "tenant_id": policy.tenant_id,
            "version": policy.version,
            "created_at": wire_time(policy.created_at),
            "updated_at": wire_time(policy.updated_at),
            "allowed_actions": self._policy_actions(policy, context),
            "policy_code": policy.policy_code,
            "policy_version": policy.wire_code,
            "approval_status": policy.approval_status,
            "lapse_basis": policy.lapse_basis,
            "lapse_days": policy.lapse_days,
            "departure_immediate": policy.departure_immediate,
            "proposed_by": policy.proposed_by,
            "approved_by": policy.approved_by,
            "approved_at": wire_time(policy.approved_at) if policy.approved_at else None,
        }

    # ---- published commands -----------------------------------------------

    def list_company_pool(
        self,
        context: ActorContext,
        *,
        state_filter: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        try:
            self._authorize_staff(context, {"sales", "sales_supervisor"})
            if not 1 <= limit <= 200:
                raise ValidationError("limit must be between 1 and 200", field_name="limit")
            if state_filter and state_filter not in POOL_ENTRY_STATES:
                raise ValidationError("state filter is not supported", field_name="state")
        except DomainError as exc:
            self._audit_failure(context, "list_company_pool", correlation_id, exc.code)
            raise
        snapshot_at = as_of or self._clock()

        def query(store: StoreState) -> ServiceResponse:
            rows = sorted(
                (
                    item for (tenant, _), item in store.pool_entries.items()
                    if tenant == context.tenant_id
                    and item.created_at <= snapshot_at
                    and (not state_filter or self._pool_entry_live_state(store, context, item) == state_filter)
                    and (not cursor or item.id > cursor)
                ),
                key=lambda item: item.id,
            )
            page = rows[:limit]
            self._audit(store, context, "list_company_pool", "pool_entry", None, None, correlation_id, "succeeded")
            return ServiceResponse(
                {
                    "items": [self._pool_entry_api(store, item, context) for item in page],
                    "next_cursor": page[-1].id if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.atomic(query)

    def get_ownership_history(
        self,
        context: ActorContext,
        customer_id: str,
        *,
        state_filter: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
        as_of: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        try:
            self._authorize_staff(context, {"sales", "sales_supervisor"})
            customer_id = require_uuid(customer_id, "customer_id")
            if not 1 <= limit <= 200:
                raise ValidationError("limit must be between 1 and 200", field_name="limit")
            if state_filter and state_filter not in ASSIGNMENT_STATES:
                raise ValidationError("state filter is not supported", field_name="state")
        except DomainError as exc:
            self._audit_failure(context, "get_ownership_history", correlation_id, exc.code)
            raise
        snapshot_at = as_of or self._clock()

        def query(store: StoreState) -> ServiceResponse:
            rows = sorted(
                (
                    item for (tenant, _), item in store.assignments.items()
                    if tenant == context.tenant_id
                    and item.customer_id == customer_id
                    and item.owner_type == "sales"
                    and item.created_at <= snapshot_at
                    and (not state_filter or item.wire_state == state_filter)
                    and (not cursor or item.id > cursor)
                ),
                key=lambda item: item.id,
            )
            page = rows[:limit]
            self._audit(store, context, "get_ownership_history", "customer", customer_id, None, correlation_id, "succeeded")
            return ServiceResponse(
                {
                    "items": [item.to_api(self._assignment_actions(item, context)) for item in page],
                    "next_cursor": page[-1].id if len(rows) > limit else None,
                    "as_of": wire_time(snapshot_at),
                    "total_estimate": len(rows),
                }
            )

        return self.repository.atomic(query)

    def assign_maintenance_owner(
        self,
        context: ActorContext,
        customer_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        try:
            customer_id = require_uuid(customer_id, "customer_id")
            self._authorize_staff(context, {"sales_supervisor"})
            self._body(body, {"salesperson_id", "effective_from", "reason_code", "previous_assignment_id", "handoff_evidence_asset_id"}, {"salesperson_id", "effective_from", "reason_code"})
            salesperson_id = require_uuid(body["salesperson_id"], "salesperson_id")
            effective_from = self._parse_time(body["effective_from"], "effective_from")
            reason_code = self._reason_code(body["reason_code"])
            previous_assignment_id = require_uuid(body["previous_assignment_id"], "previous_assignment_id") if body.get("previous_assignment_id") else None
            handoff_evidence_asset_id = require_uuid(body["handoff_evidence_asset_id"], "handoff_evidence_asset_id") if body.get("handoff_evidence_asset_id") else None
            if handoff_evidence_asset_id and not self.evidence.exists(context.tenant_id, handoff_evidence_asset_id):
                raise ValidationError("handoff evidence does not exist", code="evidence_not_found", field_name="handoff_evidence_asset_id")
        except DomainError as exc:
            self._audit_failure(context, "assign_maintenance_owner", correlation_id, exc.code)
            raise
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            self._reject_departed_actor(state, context, now)
            if self._employee_departed(state, context.tenant_id, salesperson_id, now):
                raise ValidationError("salesperson has departed and cannot receive new assignments", code="salesperson_departed", field_name="salesperson_id")
            current_id = state.current_assignment.get((context.tenant_id, customer_id))
            current = state.assignments.get((context.tenant_id, current_id)) if current_id else None
            # No prior assignment ever existing is represented as the virtual
            # pre-creation version 1 (every real Assignment row is minted at
            # version 1, never 0 — see domain.py::Assignment.version), not 0:
            # the shared If-Match parameter's wire pattern
            # (api/openapi.yaml #/components/parameters/IfMatch) requires a
            # positive integer, so "0" can never be sent by a compliant
            # client. Treating the absent case as 0 made a customer's very
            # first assignment permanently unreachable over HTTP.
            self._cas(current.version if current else 1, expected_version)
            if previous_assignment_id and (not current or current.id != previous_assignment_id):
                raise ValidationError("previous_assignment_id does not match the current assignment", field_name="previous_assignment_id")
            policy = (
                select_effective_policy(state.policies.values(), context.tenant_id, effective_from)
                or select_effective_policy(state.policies.values(), context.tenant_id, now)
            )
            if policy is None:
                # Preserve existing contract setup where a sales-only manual assignment
                # is created before any lapse policy is approved (no PoolEntry is opened).
                configured = [
                    candidate for (tenant, _), candidate in state.policies.items()
                    if tenant == context.tenant_id and candidate.policy_code == DEFAULT_POLICY_CODE
                ]
                if not configured:
                    raise ValidationError("no company pool policy has been configured", code="pool_policy_not_configured")
                policy = max(configured, key=lambda candidate: candidate.policy_version)
            if current:
                self._close_interval(current, effective_from, "superseded", now)
                self._close_dangling_pool_entry(state, context.tenant_id, current.id, salesperson_id, effective_from)
                self._emit_assignment_changed(state, context, current, correlation_id, now)

            assignment = Assignment(
                id=new_id(),
                tenant_id=context.tenant_id,
                created_at=now,
                updated_at=now,
                customer_id=customer_id,
                owner_type="sales",
                owner_actor_id=salesperson_id,
                valid_from=effective_from,
                reason_code=reason_code,
                policy_version_id=policy.id,
                assigned_by=context.actor_id,
                predecessor_id=current.id if current else None,
            )
            state.assignments[(context.tenant_id, assignment.id)] = assignment
            state.current_assignment[(context.tenant_id, customer_id)] = assignment.id
            self._emit_assignment_changed(state, context, assignment, correlation_id, now)
            return self._assignment_outcome(assignment, context, 201)

        return self._run_command(context, "assign_maintenance_owner", idempotency_key, {"customer_id": customer_id, **body}, correlation_id, mutate)

    def _claim_fields(self, body: dict[str, Any], actor_id: str) -> tuple[str, datetime, str]:
        fields = {"salesperson_id", "first_contact_due_at", "reason_code"}
        self._body(body, fields, fields)
        salesperson_id = require_uuid(body["salesperson_id"], "salesperson_id")
        if salesperson_id != actor_id:
            raise ForbiddenError("sales staff can only claim for themselves", code="claim_requires_self")
        due = self._parse_time(body["first_contact_due_at"], "first_contact_due_at")
        return salesperson_id, due, self._reason_code(body["reason_code"])

    def claim_pool_customer(
        self,
        context: ActorContext,
        pool_entry_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
        raw_body: bytes | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        try:
            pool_entry_id = require_uuid(pool_entry_id, "pool_entry_id")
            self._authorize_staff(context, {"sales"})
            salesperson_id, first_contact_due_at, reason_code = self._claim_fields(body, context.actor_id)
            # Only the receiving adapter can supply these bytes. Never recreate
            # them from the parsed payload, even on an idempotent POST replay.
            evidence = ClaimEvidence(pool_entry_id, expected_version, raw_body)
            if raw_body is not None and evidence.parsed_body() != body:
                raise ValidationError("claim bytes do not match the request body")
        except DomainError as exc:
            self._audit_failure(context, "claim_pool_customer", correlation_id, exc.code)
            raise
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            self._reject_departed_actor(state, context, now)
            entry = self._stored_pool_entry(state, context.tenant_id, pool_entry_id)
            self._cas(entry.version, expected_version)
            # Re-check live availability at claim time, not just at the point
            # the entry was opened: a customer can become restricted, or start
            # a new paid service, after already sitting in the pool as
            # "available". Reuses the same not-available code/message
            # vocabulary as a genuinely claimed entry so the rejection never
            # distinguishes "someone else already claimed it" from
            # "compliance restricted" to the caller.
            live_state, restriction = self._pool_entry_availability(state, context.tenant_id, entry)
            if restriction == "unknown":
                raise DependencyUnavailableError(
                    "restriction status is currently unavailable",
                    code="restriction_unavailable",
                )
            if live_state != "available":
                raise ConflictError("pool entry is not available (suppressed)", code="pool_entry_not_available")
            predecessor = self._pool_entry_is_current_open(state, context.tenant_id, entry)
            if predecessor is None:
                raise ConflictError("pool entry is not available (suppressed)", code="pool_entry_not_available")
            claim_at = now if now > predecessor.valid_from else predecessor.valid_from + timedelta(microseconds=1)
            self._close_interval(predecessor, claim_at, "superseded", now)

            assignment = Assignment(
                id=new_id(),
                tenant_id=context.tenant_id,
                created_at=now,
                updated_at=now,
                customer_id=entry.customer_id,
                owner_type="sales",
                owner_actor_id=salesperson_id,
                valid_from=claim_at,
                reason_code=reason_code,
                policy_version_id=entry.policy_version_id,
                assigned_by=context.actor_id,
                predecessor_id=predecessor.id,
                source_pool_entry_id=entry.id,
            )
            state.assignments[(context.tenant_id, assignment.id)] = assignment
            state.current_assignment[(context.tenant_id, entry.customer_id)] = assignment.id

            entry.state = "claimed"
            entry.suppressed_reason = None
            entry.claimed_by = salesperson_id
            entry.claimed_at = now
            entry.first_contact_due_at = first_contact_due_at
            entry.updated_at = now
            entry.version += 1

            self._emit_assignment_changed(state, context, assignment, correlation_id, now)
            return self._assignment_outcome(assignment, context, 201)

        return self._run_command(
            context, "claim_pool_customer", idempotency_key, {"pool_entry_id": pool_entry_id, **body},
            correlation_id, mutate, claim_evidence=evidence,
        )

    def lookup_claim_receipt(
        self,
        context: ActorContext | None,
        pool_entry_id: str,
        *,
        customer_id: str,
        idempotency_key: str,
        expected_version: int,
        raw_body_sha256: str,
    ) -> ServiceResponse:
        """Confirm a committed claim without ever dispatching a command.

        The caller supplies comparison values only. Absence, insufficient proof,
        another principal's receipt and inaccessible objects look alike.
        """
        if context is None:
            raise UnauthorizedError("an authenticated actor context is required")
        self._authorize_staff(context, {"sales"})
        unknown = ServiceResponse({"kind": "unknown"})

        def query(state: StoreState) -> ServiceResponse:
            self._reject_departed_actor(state, context, self._clock())
            if not isinstance(idempotency_key, str) or not _KEY_RE.fullmatch(idempotency_key):
                return unknown
            receipt = state.claim_receipt(context, idempotency_key)
            if not receipt or not receipt.completed_at or receipt.error or receipt.response_status != 201:
                return unknown
            evidence = receipt.claim_evidence
            if (
                evidence is None or evidence.pool_entry_id != pool_entry_id
                or type(expected_version) is not int or expected_version < 1
                or type(evidence.expected_version) is not int or evidence.expected_version != expected_version
                or not isinstance(evidence.raw_body, bytes)
                or sha256(evidence.raw_body).hexdigest() != raw_body_sha256
            ):
                return unknown
            body = evidence.parsed_body()
            if body is None:
                return unknown
            try:
                self._claim_fields(body, receipt.actor_id)
                fingerprint = canonical_hash({"pool_entry_id": evidence.pool_entry_id, **body})
            except (DomainError, UnicodeError):
                return unknown
            if fingerprint != receipt.request_sha256:
                return unknown
            assignment = receipt.response_value
            if (
                not isinstance(assignment, dict) or assignment.get("customer_id") != customer_id
                or assignment.get("reason_code") != body["reason_code"]
                or assignment.get("commission_entitlement_granted") is not False
            ):
                return unknown
            if not self._can_read_claim(state, context, evidence.pool_entry_id, assignment):
                return unknown

            return ServiceResponse({
                "kind": "accepted",
                "status": receipt.response_status,
                "command": {
                    "tenant_id": receipt.tenant_id, "actor_id": receipt.actor_id,
                    "operation": receipt.operation, "key": receipt.key,
                    "customer_id": assignment["customer_id"], "pool_entry_id": evidence.pool_entry_id,
                    "version": evidence.expected_version, "ifMatch": self._etag(evidence.expected_version),
                    "dueAt": body["first_contact_due_at"], "body": evidence.raw_body.decode("utf-8"),
                },
                # Historical actions are not a current authorization grant.
                "assignment": {**assignment, "allowed_actions": []},
            })

        return self.repository.read(query)

    def _can_read_claim(
        self, state: StoreState, context: ActorContext, entry_id: str, result: dict[str, Any],
    ) -> bool:
        # Current ownership gates access only. It is never evidence of which
        # command succeeded, even if a later assignment has the same owner.
        tenant = context.tenant_id
        entry = state.pool_entries.get((tenant, entry_id))
        if (
            not entry or entry.tenant_id != tenant or entry.id != entry_id
            or entry.state != "claimed" or entry.claimed_by != context.actor_id
            or result.get("tenant_id") != tenant or result.get("customer_id") != entry.customer_id
            or result.get("salesperson_id") != context.actor_id or result.get("source_pool_entry_id") != entry.id
        ):
            return False
        current_id = state.current_assignment.get((tenant, entry.customer_id))
        current = state.assignments.get((tenant, current_id)) if current_id else None
        return (
            current is not None and current.tenant_id == tenant and current.customer_id == entry.customer_id
            and current.id == current_id == result.get("id") and current.source_pool_entry_id == entry.id
            and current.owner_type == "sales" and current.owner_actor_id == context.actor_id
            and current.valid_until is None and current.valid_from <= self._clock()
            and evaluate_restriction(self.restriction, tenant, entry.customer_id) == "clear"
        )

    def release_maintenance_owner(
        self,
        context: ActorContext,
        assignment_id: str,
        body: dict[str, Any],
        *,
        expected_version: int | None,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        try:
            assignment_id = require_uuid(assignment_id, "assignment_id")
            self._authorize_staff(context, {"sales_supervisor"})
            self._body(body, {"reason_code", "note", "evidence_asset_ids"}, {"reason_code"})
            reason_code = self._reason_code(body["reason_code"])
            note = self._note(body.get("note"))
            evidence_asset_ids = self._evidence_ids(context.tenant_id, body.get("evidence_asset_ids"))
        except DomainError as exc:
            self._audit_failure(context, "release_maintenance_owner", correlation_id, exc.code)
            raise
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            self._reject_departed_actor(state, context, now)
            assignment = self._stored_assignment(state, context.tenant_id, assignment_id)
            self._cas(assignment.version, expected_version)
            if assignment.owner_type != "sales":
                raise ValidationError("only a sales-owned assignment can be released", code="not_sales_owned")
            if assignment.valid_until is not None:
                raise ConflictError("assignment has already ended", code="assignment_already_ended")
            policy = self._require_effective_policy(state, context.tenant_id, now)

            self._close_interval(assignment, now, "released", now)
            self._emit_assignment_changed(state, context, assignment, correlation_id, now)

            entry = self._open_pool_entry(
                state, context, assignment, policy, "manual_release", now,
                evaluation_snapshot={"reason_code": reason_code, "note": note, "evidence_asset_ids": evidence_asset_ids},
                correlation_id=correlation_id,
            )
            return self._pool_entry_outcome(state, entry, context, 201)

        return self._run_command(context, "release_maintenance_owner", idempotency_key, {"assignment_id": assignment_id, **body}, correlation_id, mutate)

    def record_employee_departure(
        self,
        context: ActorContext,
        body: dict[str, Any],
        *,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        try:
            self._authorize_staff(context, {"hr_operator"})
            self._body(body, {"employee_id", "effective_at", "hr_evidence_asset_id", "reason_code"}, {"employee_id", "effective_at", "hr_evidence_asset_id", "reason_code"})
            employee_id = require_uuid(body["employee_id"], "employee_id")
            effective_at = self._parse_time(body["effective_at"], "effective_at")
            hr_evidence_asset_id = require_uuid(body["hr_evidence_asset_id"], "hr_evidence_asset_id")
            if not self.evidence.exists(context.tenant_id, hr_evidence_asset_id):
                raise ValidationError("HR departure evidence does not exist", code="evidence_not_found", field_name="hr_evidence_asset_id")
            reason_code = self._reason_code(body["reason_code"])
        except DomainError as exc:
            self._audit_failure(context, "record_employee_departure", correlation_id, exc.code)
            raise
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            affected = [
                assignment for (tenant, _), assignment in state.assignments.items()
                if tenant == context.tenant_id
                and assignment.owner_type == "sales"
                and assignment.owner_actor_id == employee_id
                and assignment.valid_until is None
            ]
            pool_entries_created = 0
            for assignment in sorted(affected, key=lambda item: item.id):
                # valid_until is always strictly greater than valid_from (at least +1us,
                # lossless in PostgreSQL timestamptz) so retroactive, simultaneous, or
                # future-dated assignments still revoke access without creating an inverted
                # or empty interval. Immutable valid_from stays intact and authoritative HR
                # effective_at is preserved on the receipt, event, and snapshot.
                close_at = (
                    effective_at
                    if effective_at > assignment.valid_from
                    else max(now, assignment.valid_from + timedelta(microseconds=1))
                )
                policy = (
                    select_effective_policy(state.policies.values(), context.tenant_id, close_at)
                    or select_effective_policy(state.policies.values(), context.tenant_id, now)
                )
                self._close_interval(assignment, close_at, "departure", now)
                self._emit_assignment_changed(state, context, assignment, correlation_id, now)
                if policy is not None:
                    self._open_pool_entry(
                        state, context, assignment, policy, "employee_departure", close_at,
                        evaluation_snapshot={
                            "departed_employee_id": employee_id,
                            "reason_code": reason_code,
                            "departure_effective_at": wire_time(effective_at),
                        },
                        correlation_id=correlation_id,
                    )
                    pool_entries_created += 1
                elif state.current_assignment.get((context.tenant_id, assignment.customer_id)) == assignment.id:
                    # No approved effective policy exists (e.g., draft-only). Close and
                    # revoke access immediately without citing a draft policy or leaving
                    # current_assignment pointing at the closed row.
                    del state.current_assignment[(context.tenant_id, assignment.customer_id)]

            departure_event = self._emit(
                state,
                event_type="ownership.employee_departed",
                aggregate_type="employee",
                aggregate_id=employee_id,
                aggregate_version=1,
                correlation_id=correlation_id,
                idempotency_key=f"{idempotency_key}:employee-departed",
                payload={"employee_id": employee_id, "departure_id": "", "effective_at": wire_time(effective_at)},
                now=now,
                tenant_id=context.tenant_id,
            )
            departure = EmployeeDeparture(
                id=new_id(),
                tenant_id=context.tenant_id,
                employee_id=employee_id,
                effective_at=effective_at,
                hr_evidence_asset_id=hr_evidence_asset_id,
                reason_code=reason_code,
                recorded_at=now,
                assignments_closed=len(affected),
                pool_entries_created=pool_entries_created,
                access_revocation_event_id=departure_event.event_id,
            )
            departure_event.payload["departure_id"] = departure.id
            state.departures[(context.tenant_id, departure.id)] = departure
            return _Outcome(departure.to_api(), 202, "employee", employee_id, 1)

        return self._run_command(context, "record_employee_departure", idempotency_key, body, correlation_id, mutate)

    def evaluate_company_pool(
        self,
        context: ActorContext,
        body: dict[str, Any],
        *,
        idempotency_key: str,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        correlation_id = self._correlation(correlation_id)
        now = self._clock()
        try:
            supervisor = self._staff(context, {"sales_supervisor"})
            if not supervisor:
                self._authorize_service(context, {"ownership_service"})
            self._body(body, {"as_of", "policy_version", "dry_run", "customer_ids"}, {"as_of", "policy_version", "dry_run"})
            as_of = self._parse_time(body["as_of"], "as_of")
            policy_version = str(body["policy_version"])
            if not isinstance(body["dry_run"], bool):
                raise ValidationError("dry_run must be a boolean", field_name="dry_run")
            dry_run = body["dry_run"]
            if not dry_run and as_of > now:
                raise ValidationError(
                    "live evaluation cannot use a future as_of timestamp",
                    code="future_as_of_not_allowed",
                    field_name="as_of",
                )
            customer_ids = body.get("customer_ids")
            if customer_ids is not None:
                if not isinstance(customer_ids, list) or len(customer_ids) > 1000:
                    raise ValidationError("customer_ids must contain at most 1000 items", field_name="customer_ids")
                customer_ids = [require_uuid(value, "customer_ids") for value in customer_ids]
            if supervisor and not dry_run and not customer_ids:
                # Only the scheduled sweep covers everyone. A person confirms the customers they reviewed.
                raise ValidationError("name the customers to return to the company", field_name="customer_ids")
        except DomainError as exc:
            self._audit_failure(context, "evaluate_company_pool", correlation_id, exc.code)
            raise

        def mutate(state: StoreState) -> _Outcome:
            policy_id = state.policy_by_code.get((context.tenant_id, policy_version))
            policy = state.policies.get((context.tenant_id, policy_id)) if policy_id else None
            if not policy:
                raise NotFoundError("policy version was not found")
            effective_now = is_policy_effective(policy, now)
            effective_at_as_of = is_policy_effective(policy, as_of)
            if not dry_run:
                if not (effective_now and effective_at_as_of):
                    raise ValidationError(
                        "live evaluation requires an approved policy effective at both as_of and now",
                        code="policy_not_approved",
                        field_name="policy_version",
                    )
                current_at_now = select_effective_policy(
                    state.policies.values(), context.tenant_id, now, policy_code=policy.policy_code
                )
                current_at_as_of = select_effective_policy(
                    state.policies.values(), context.tenant_id, as_of, policy_code=policy.policy_code
                )
                if (
                    current_at_now is None
                    or current_at_as_of is None
                    or policy.id != current_at_now.id
                    or policy.id != current_at_as_of.id
                ):
                    raise ValidationError(
                        "live evaluation must use the current effective approved policy version",
                        code="policy_version_superseded",
                        field_name="policy_version",
                    )
            rule_status = "approved" if effective_now else "proposed"

            targets = customer_ids
            if targets is None:
                targets = sorted({
                    assignment.customer_id for (tenant, _), assignment in state.assignments.items()
                    if tenant == context.tenant_id and assignment.owner_type == "sales" and assignment.valid_until is None
                })

            evaluated, transitions = self._plan_pool_evaluation(state, context.tenant_id, targets, as_of, policy)
            if not dry_run:
                for assignment, outcome, lapse_started_at in transitions:
                    # MaintenanceAssignment.state has no dedicated "lapsed" value;
                    # "released" is the closest fit (the relationship ended, just
                    # automatically rather than by a supervisor's manual release).
                    # The real reason survives as PoolEntry.entry_reason below. The
                    # transition timestamp is as_of — what the eligibility check
                    # above actually validated against ownership.guard_pool_entry()'s
                    # lapse_days window — not the sweep job's real wall-clock "now",
                    # which may run later than the evaluation's reference point.
                    self._close_interval(assignment, as_of, "released", now)
                    self._emit_assignment_changed(state, context, assignment, correlation_id, now)
                    self._open_pool_entry(
                        state, context, assignment, policy, "paid_service_lapse", as_of,
                        evaluation_snapshot=outcome,
                        correlation_id=correlation_id,
                        all_paid_services_ended_at=lapse_started_at,
                    )

            evaluation = PoolEvaluation(
                id=new_id(),
                tenant_id=context.tenant_id,
                policy_version_id=policy.id,
                policy_version=policy_version,
                dry_run=dry_run,
                rule_status=rule_status,
                as_of=as_of,
                created_at=now,
                evaluated=evaluated,
            )
            state.evaluations[(context.tenant_id, evaluation.id)] = evaluation
            # No explicit self._audit() here: _run_command's transaction()
            # wrapper already writes exactly one audit row per call using this
            # same aggregate_type/aggregate_id/aggregate_version once mutate()
            # returns. Auditing here too produced two rows per evaluation.
            return _Outcome(evaluation.to_api(), 202, "pool_evaluation", evaluation.id, 1)

        return self._run_command(context, "evaluate_company_pool", idempotency_key, body, correlation_id, mutate)

    def get_pool_evaluation(
        self,
        context: ActorContext,
        evaluation_id: str,
        *,
        correlation_id: str | None = None,
    ) -> ServiceResponse:
        """Read one pool evaluation including traceable neutral candidate reasons.

        See database/proposals/ux-v5/attribution/pool-evaluation-contract.md.
        """
        correlation_id = self._correlation(correlation_id)
        try:
            if not (
                self._staff(context, {"sales_supervisor"})
                or (context.principal_type == "service" and "ownership_service" in context.roles)
            ):
                raise ForbiddenError("actor is not allowed to read pool evaluations")
            evaluation_id = require_uuid(evaluation_id, "evaluation_id")
        except DomainError as exc:
            self._audit_failure(context, "get_pool_evaluation", correlation_id, exc.code)
            raise

        def query(state: StoreState) -> ServiceResponse:
            evaluation = state.evaluations.get((context.tenant_id, evaluation_id))
            if not evaluation:
                raise NotFoundError("pool evaluation was not found")
            self._audit(
                state, context, "get_pool_evaluation", "pool_evaluation", evaluation.id, 1, correlation_id, "succeeded"
            )
            return ServiceResponse(evaluation.to_api(), 200)

        try:
            return self.repository.atomic(query)
        except DomainError as exc:
            self._audit_failure(context, "get_pool_evaluation", correlation_id, exc.code)
            raise

    # ---- lapse evaluation ---------------------------------------------------

    @staticmethod
    def _active_sales_assignment(state: StoreState, tenant_id: str, customer_id: str) -> Assignment | None:
        assignment_id = state.current_assignment.get((tenant_id, customer_id))
        assignment = state.assignments.get((tenant_id, assignment_id)) if assignment_id else None
        if assignment and assignment.owner_type == "sales" and assignment.valid_until is None:
            return assignment
        return None

    def _plan_pool_evaluation(
        self,
        state: StoreState,
        tenant_id: str,
        targets: list[str],
        as_of: datetime,
        policy: PolicyVersion,
    ) -> tuple[list[dict[str, Any]], list[tuple[Assignment, dict[str, Any], datetime]]]:
        evaluated: list[dict[str, Any]] = []
        transitions: list[tuple[Assignment, dict[str, Any], datetime]] = []
        planned_customers: set[str] = set()
        for customer_id in targets:
            outcome = self._evaluate_customer(state, tenant_id, customer_id, as_of, policy)
            evaluated.append(outcome)
            if outcome["outcome"] == "eligible" and customer_id not in planned_customers:
                assignment = self._active_sales_assignment(state, tenant_id, customer_id)
                if assignment is not None:
                    # Enforce the exact same strict interval check for preview and live
                    # before mutating any row so a mixed batch never diverges or partially writes.
                    if as_of <= assignment.valid_from:
                        raise ValidationError(
                            "as_of must be after every eligible assignment's valid_from",
                            code="invalid_interval_order",
                            field_name="as_of",
                        )
                    lapse_started_at = self._parse_time(outcome["lapse_started_at"], "lapse_started_at")
                    transitions.append((assignment, outcome, lapse_started_at))
                    planned_customers.add(customer_id)
        return evaluated, transitions

    @staticmethod
    def _paid_service_coverage(state: StoreState, tenant_id: str, customer_id: str, at: datetime) -> tuple[datetime | None, bool]:
        """Latest end across every known paid service (None if none is known), and
        whether any service is still in force at ``at``."""
        ends_at = max(
            (
                window.effective_end() for (tenant, _), window in state.contracts.items()
                if tenant == tenant_id and window.customer_id == customer_id
            ),
            default=None,
        )
        return ends_at, ends_at is not None and ends_at > at

    def _evaluate_customer(self, state: StoreState, tenant_id: str, customer_id: str, as_of: datetime, policy: PolicyVersion) -> dict[str, Any]:
        ends_at, active = self._paid_service_coverage(state, tenant_id, customer_id, as_of)
        if ends_at is None:
            return {"customer_id": customer_id, "outcome": "not_applicable", "reason": "no_known_paid_service"}
        lapse_started_at = None if active else ends_at
        # Restriction status is checked before — and independently of — the lapse
        # window so a restricted or unverifiable customer is never classified as
        # eligible by lapse timing alone (REQ-M11-009, UC-12-F-E03).
        restriction = evaluate_restriction(self.restriction, tenant_id, customer_id)
        if restriction != "clear":
            result: dict[str, Any] = {
                "customer_id": customer_id,
                "outcome": "blocked",
                "reason": "compliance_hold" if restriction == "restricted" else "restriction_status_unknown",
                "all_paid_services_lapsed": not active,
            }
            if lapse_started_at is not None:
                result["lapse_started_at"] = wire_time(lapse_started_at)
            return result
        if active:
            return {"customer_id": customer_id, "outcome": "ineligible", "reason": "active_paid_service_present", "all_paid_services_lapsed": False}
        if as_of - lapse_started_at < timedelta(days=policy.lapse_days):
            return {
                "customer_id": customer_id, "outcome": "ineligible", "reason": "lapse_window_not_elapsed",
                "all_paid_services_lapsed": True, "lapse_started_at": wire_time(lapse_started_at),
            }
        return {
            "customer_id": customer_id, "outcome": "eligible", "reason": "all_paid_services_lapsed",
            "all_paid_services_lapsed": True, "lapse_started_at": wire_time(lapse_started_at),
        }

    # ---- shared pool-entry / assignment transitions -------------------------

    def _open_pool_entry(
        self,
        state: StoreState,
        context: ActorContext,
        predecessor: Assignment,
        policy: PolicyVersion,
        entry_reason: str,
        entered_at: datetime,
        *,
        evaluation_snapshot: dict[str, Any],
        correlation_id: str,
        all_paid_services_ended_at: datetime | None = None,
    ) -> PoolEntry:
        now = self._clock()
        successor = Assignment(
            id=new_id(),
            tenant_id=context.tenant_id,
            created_at=now,
            updated_at=now,
            customer_id=predecessor.customer_id,
            owner_type="company_pool",
            valid_from=entered_at,
            reason_code=entry_reason,
            policy_version_id=policy.id,
            assigned_by=context.actor_id,
            predecessor_id=predecessor.id,
        )
        state.assignments[(context.tenant_id, successor.id)] = successor
        state.current_assignment[(context.tenant_id, predecessor.customer_id)] = successor.id
        self._emit_assignment_changed(state, context, successor, correlation_id, now)

        restriction = evaluate_restriction(self.restriction, context.tenant_id, predecessor.customer_id)
        suppressed_reason = (
            None if restriction == "clear"
            else ("compliance_hold" if restriction == "restricted" else "restriction_status_unknown")
        )
        entry = PoolEntry(
            id=new_id(),
            tenant_id=context.tenant_id,
            created_at=now,
            updated_at=now,
            customer_id=predecessor.customer_id,
            assignment_id=successor.id,
            entry_reason=entry_reason,
            policy_version_id=policy.id,
            policy_version=policy.wire_code,
            entered_at=entered_at,
            evaluation_snapshot=evaluation_snapshot,
            all_paid_services_ended_at=all_paid_services_ended_at,
            state="available" if restriction == "clear" else "suppressed",
            suppressed_reason=suppressed_reason,
        )
        state.pool_entries[(context.tenant_id, entry.id)] = entry
        state.pool_entry_by_assignment[(context.tenant_id, successor.id)] = entry.id
        self._emit(
            state,
            event_type="ownership.pool_entered",
            aggregate_type="pool_entry",
            aggregate_id=entry.id,
            aggregate_version=1,
            correlation_id=correlation_id,
            idempotency_key=f"pool-entered:{entry.id}",
            payload={
                "pool_entry_id": entry.id,
                "customer_id": entry.customer_id,
                "entry_reason": entry.entry_reason,
                "policy_version": entry.policy_version,
            },
            now=now,
            tenant_id=context.tenant_id,
        )
        return entry

    def _close_interval(self, assignment: Assignment, valid_until: datetime, end_state: str, now: datetime) -> None:
        """Close one ``ownership.assignment`` interval, enforcing ``valid_until > valid_from``.

        The shared migration's baseline CHECK (``database/migrations/0001_domains.sql``)
        already enforces this at the DB layer; the in-memory fake repository does not
        replicate CHECK constraints, so every closing call site routes through here
        instead of setting ``valid_until``/``end_state`` directly, both to stay
        consistent with the DB invariant in tests and to always set ``end_state``
        (``ownership.assignment.end_state`` is NOT NULL whenever ``valid_until`` is
        set — see ``database/proposals/M11/001_...sql``'s ``assignment_end_state_check``).
        """
        if valid_until <= assignment.valid_from:
            raise ValidationError(
                "effective time must be after the interval's valid_from",
                code="invalid_interval_order", field_name="effective_from",
            )
        assignment.valid_until = valid_until
        assignment.end_state = end_state
        assignment.updated_at = now
        assignment.version += 1

    @staticmethod
    def _employee_departed(state: StoreState, tenant_id: str, employee_id: str, now: datetime) -> bool:
        return any(
            departure.effective_at <= now
            for (tenant, _), departure in state.departures.items()
            if tenant == tenant_id and departure.employee_id == employee_id
        )

    def _reject_departed_actor(self, state: StoreState, context: ActorContext, now: datetime) -> None:
        if self._employee_departed(state, context.tenant_id, context.actor_id, now):
            raise ForbiddenError("actor has departed and may not perform ownership operations", code="actor_departed")

    def _pool_entry_is_current_open(self, state: StoreState, tenant_id: str, entry: PoolEntry) -> Assignment | None:
        assignment = state.assignments.get((tenant_id, entry.assignment_id))
        if (
            assignment is None
            or assignment.owner_type != "company_pool"
            or assignment.valid_until is not None
            or state.current_assignment.get((tenant_id, entry.customer_id)) != entry.assignment_id
        ):
            return None
        return assignment

    def _pool_entry_availability(
        self, state: StoreState, tenant_id: str, entry: PoolEntry
    ) -> tuple[str, RestrictionStatus | None]:
        if entry.state == "claimed":
            return "claimed", None
        assignment = self._pool_entry_is_current_open(state, tenant_id, entry)
        if assignment is None:
            return "suppressed", None
        now = self._clock()
        if now < entry.entered_at or now < assignment.valid_from:
            return "suppressed", None
        restriction = evaluate_restriction(self.restriction, tenant_id, entry.customer_id)
        if restriction != "clear":
            return "suppressed", restriction
        # Only a lapse entry rests on every paid service having ended. A departure,
        # a manual release or a self-service customer may still have one in force.
        if entry.entry_reason == "paid_service_lapse":
            _, active = self._paid_service_coverage(state, tenant_id, entry.customer_id, now)
            if active:
                return "suppressed", restriction
        return "available", restriction

    def _pool_entry_live_state(self, state: StoreState, context: ActorContext, entry: PoolEntry) -> str:
        live_state, _ = self._pool_entry_availability(state, context.tenant_id, entry)
        return live_state

    def _pool_entry_api(self, state: StoreState, entry: PoolEntry, context: ActorContext) -> dict[str, Any]:
        live_state, restriction = self._pool_entry_availability(state, context.tenant_id, entry)
        data = entry.to_api(self._pool_entry_actions(entry, context, live_state=live_state))
        data["state"] = live_state
        now = self._clock()
        ends_at, active = self._paid_service_coverage(state, context.tenant_id, entry.customer_id, now)
        data["coverage"] = {
            "active": active, "ends_at": wire_time(ends_at) if ends_at else None,
            "services": [{"contract_id": row.contract_id, "starts_at": wire_time(row.service_starts_at),
                          "ends_at": wire_time(row.effective_end()), "active": row.service_starts_at <= now < row.effective_end()}
                         for row in sorted(state.contracts.values(), key=lambda row: (row.service_starts_at, row.contract_id))
                         if row.tenant_id == context.tenant_id and row.customer_id == entry.customer_id],
        }
        # The hold is neutral on purpose: no case, reason or kind of restriction.
        data["hold"] = None if live_state != "suppressed" else (
            "restricted" if restriction == "restricted" else "unverified" if restriction == "unknown"
            else "service_active" if restriction == "clear" else "not_current")
        return data

    def _close_dangling_pool_entry(self, state: StoreState, tenant_id: str, assignment_id: str, claimed_by: str, claimed_at: datetime) -> None:
        entry_id = state.pool_entry_by_assignment.get((tenant_id, assignment_id))
        if not entry_id:
            return
        entry = state.pool_entries[(tenant_id, entry_id)]
        if entry.state != "claimed":
            entry.state = "claimed"
            entry.suppressed_reason = None
            entry.claimed_by = claimed_by
            entry.claimed_at = claimed_at
            entry.updated_at = claimed_at
            entry.version += 1

    def _require_effective_policy(self, state: StoreState, tenant_id: str, at: datetime) -> PolicyVersion:
        policy = select_effective_policy(state.policies.values(), tenant_id, at)
        if policy is not None:
            return policy
        has_any = any(
            tenant == tenant_id and candidate.policy_code == DEFAULT_POLICY_CODE
            for (tenant, _), candidate in state.policies.items()
        )
        if has_any:
            raise ValidationError(
                "no approved company pool policy is effective at this time",
                code="pool_policy_not_approved",
            )
        raise ValidationError("no company pool policy has been configured", code="pool_policy_not_configured")

    # ---- command transaction helpers ---------------------------------------

    def _run_command(
        self,
        context: ActorContext,
        operation: str,
        key: str,
        request: dict[str, Any],
        correlation_id: str,
        mutate: Callable[[StoreState], _Outcome],
        *,
        claim_evidence: ClaimEvidence | None = None,
    ) -> ServiceResponse:
        if not _KEY_RE.fullmatch(key):
            self._audit_failure(context, operation, correlation_id, "validation_failed")
            raise ValidationError("Idempotency-Key must match the published contract", field_name="Idempotency-Key")
        fingerprint = canonical_hash(request)
        receipt_key = (context.tenant_id, context.actor_id, operation, key)

        def transaction(state: StoreState) -> tuple[_Outcome, bool]:
            receipt = state.idempotency.get(receipt_key)
            if receipt:
                if receipt.request_sha256 != fingerprint:
                    raise ConflictError("Idempotency-Key was already used with a different payload", code="idempotency_conflict")
                return _Outcome(receipt.response_value, receipt.response_status, "replay", None, receipt.aggregate_version, receipt.error), True
            outcome = mutate(state)
            self._audit(
                state, context, operation, outcome.aggregate_type, outcome.aggregate_id, outcome.aggregate_version,
                correlation_id, outcome.error.code if outcome.error else "succeeded", outcome.error.code if outcome.error else None,
            )
            state.idempotency[receipt_key] = IdempotencyReceipt(
                tenant_id=context.tenant_id,
                actor_id=context.actor_id,
                operation=operation,
                key=key,
                request_sha256=fingerprint,
                response_status=outcome.status,
                response_value=outcome.value,
                error=outcome.error,
                completed_at=self._clock(),
                aggregate_version=outcome.aggregate_version,
                claim_evidence=claim_evidence,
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

    def _emit_assignment_changed(self, state: StoreState, context: ActorContext, assignment: Assignment, correlation_id: str, now: datetime) -> None:
        self._emit(
            state,
            event_type="ownership.assignment_changed",
            aggregate_type="maintenance_assignment",
            aggregate_id=assignment.id,
            aggregate_version=assignment.version,
            correlation_id=correlation_id,
            idempotency_key=f"assignment-changed:{assignment.id}:{assignment.version}",
            payload={
                "assignment_id": assignment.id,
                "customer_id": assignment.customer_id,
                "salesperson_id": assignment.owner_actor_id,
                "effective_at": wire_time(assignment.valid_until or assignment.valid_from),
                "state": assignment.wire_state,
            },
            now=now,
            tenant_id=context.tenant_id,
        )

    def _emit(
        self,
        state: StoreState,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        aggregate_version: int,
        correlation_id: str,
        idempotency_key: str,
        payload: dict[str, Any],
        now: datetime,
        tenant_id: str,
        causation_id: str | None = None,
    ) -> OutboxEvent:
        sequence = 1 + max(
            (
                event.sequence_no for (tenant, _), event in state.outbox.items()
                if tenant == tenant_id and event.aggregate_type == aggregate_type and event.aggregate_id == aggregate_id
            ),
            default=0,
        )
        classification = "internal" if event_type == "ownership.employee_departed" else "customer_confidential"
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
            idempotency_key=idempotency_key,
            classification=classification,
            payload=payload,
            occurred_at=now,
            emitted_at=now,
        )
        state.outbox[(tenant_id, event.event_id)] = event
        return event

    # ---- authorization, mapping and validation -----------------------------

    def _authorize_staff(self, context: ActorContext, roles: set[str]) -> None:
        if self._staff(context, roles):
            return
        raise ForbiddenError("staff role is not allowed for this operation")

    def _authorize_service(self, context: ActorContext, roles: set[str]) -> None:
        if context.principal_type == "service" and bool(context.roles & roles):
            return
        raise ForbiddenError("service identity is not allowed for this operation")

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

    @staticmethod
    def _reason_code(value: Any) -> str:
        if not isinstance(value, str) or not 1 <= len(value) <= 80:
            raise ValidationError("reason_code must contain 1 to 80 characters", field_name="reason_code")
        return value

    @staticmethod
    def _note(value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or len(value) > 4000:
            raise ValidationError("note must be a string up to 4000 characters", field_name="note")
        return value

    def _evidence_ids(self, tenant_id: str, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list) or len(value) > 30:
            raise ValidationError("evidence_asset_ids must contain at most 30 items", field_name="evidence_asset_ids")
        ids = [require_uuid(item, "evidence_asset_ids") for item in value]
        if any(not self.evidence.exists(tenant_id, item) for item in ids):
            raise ValidationError("evidence asset does not exist", code="evidence_not_found", field_name="evidence_asset_ids")
        return ids

    @staticmethod
    def _cas(current: int, expected: int | None) -> None:
        if expected is None:
            raise PreconditionRequiredError("If-Match is required")
        if current != expected:
            raise StaleVersionError("resource version has changed", current_version=current)

    @staticmethod
    def _parse_time(value: Any, field_name: str) -> datetime:
        if not isinstance(value, str):
            raise ValidationError(f"{field_name} must be an RFC3339 timestamp", field_name=field_name)
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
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
    def _stored_assignment(state: StoreState, tenant_id: str, assignment_id: str) -> Assignment:
        assignment = state.assignments.get((tenant_id, assignment_id))
        if not assignment:
            raise NotFoundError("assignment was not found")
        return assignment

    @staticmethod
    def _stored_pool_entry(state: StoreState, tenant_id: str, pool_entry_id: str) -> PoolEntry:
        entry = state.pool_entries.get((tenant_id, pool_entry_id))
        if not entry:
            raise NotFoundError("pool entry was not found")
        return entry

    def _pool_entry_actions(self, entry: PoolEntry, context: ActorContext, *, live_state: str | None = None) -> list[str]:
        state = entry.state if live_state is None else live_state
        if state == "available" and self._staff(context, {"sales"}):
            return ["claim_pool_customer"]
        return []

    def _policy_actions(self, policy: PolicyVersion, context: ActorContext) -> list[str]:
        if (
            policy.approval_status == "draft"
            and self._staff(context, {"sales_supervisor"})
            and policy.proposed_by != context.actor_id
        ):
            return ["approve_company_pool_policy"]
        return []

    def _assignment_actions(self, assignment: Assignment, context: ActorContext) -> list[str]:
        if assignment.wire_state == "active" and self._staff(context, {"sales_supervisor"}):
            return ["release_maintenance_owner", "assign_maintenance_owner"]
        return []

    def _assignment_outcome(self, assignment: Assignment, context: ActorContext, status: int) -> _Outcome:
        return _Outcome(assignment.to_api(self._assignment_actions(assignment, context)), status, "maintenance_assignment", assignment.id, assignment.version)

    def _pool_entry_outcome(self, state: StoreState, entry: PoolEntry, context: ActorContext, status: int) -> _Outcome:
        return _Outcome(self._pool_entry_api(state, entry, context), status, "pool_entry", entry.id, entry.version)

    def _policy_outcome(self, policy: PolicyVersion, context: ActorContext, status: int) -> _Outcome:
        return _Outcome(self._policy_api(policy, context), status, "company_pool_policy", policy.id, policy.version)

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
                action=f"m11.{action}",
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                aggregate_version=aggregate_version,
                correlation_id=correlation_id,
                result=result,
                reason_code=reason_code,
                recorded_at=self._clock(),
            )
        )

    def _audit_failure(self, context: ActorContext, action: str, correlation_id: str | None, reason_code: str) -> None:
        correlation = self._correlation(correlation_id)

        def record(state: StoreState) -> None:
            self._audit(state, context, action, "security", None, None, correlation, "rejected", reason_code)

        self.repository.atomic(record)
