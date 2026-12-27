from __future__ import annotations

from collections.abc import MutableMapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from threading import RLock
from typing import Any, Callable, Protocol, TypeVar

from .domain import (
    CLOSED_APPLICATIONS,
    ActorContext,
    Application,
    AuditEvent,
    CompanyReturn,
    Consent,
    Customer,
    ExternalIdentity,
    IdempotencyReceipt,
    InboxReceipt,
    Job,
    LegendFlowRegistration,
    MergeCase,
    OutboxEvent,
    RegistrationCheck,
    RegistrationConflict,
    RegistrationCorrectionRequest,
    RegistrationReview,
    SyncInvestigation,
)


@dataclass(frozen=True)
class Scope:
    tenant_id: str
    actor_id: str
    actor_type: str = "service"

    @classmethod
    def of(cls, context: ActorContext) -> Scope:
        return cls(context.tenant_id, context.actor_id, "service" if context.principal_type == "service" else "human")


@dataclass
class CommandReceipt(IdempotencyReceipt):
    aggregate_version: int | None = None


@dataclass
class ReceivedEvent(InboxReceipt):
    aggregate_type: str = ""
    schema_version: str = "1.0.0"


@dataclass
class StoreState:
    # Proof metadata needed for new rows, not exposed on the wire.
    assurance_levels: MutableMapping[tuple[str, str], str] = field(default_factory=dict)
    contact_types: MutableMapping[tuple[str, str], str] = field(default_factory=dict)
    customers: MutableMapping[tuple[str, str], Customer] = field(default_factory=dict)
    identities: MutableMapping[tuple[str, str], ExternalIdentity] = field(default_factory=dict)
    identity_index: MutableMapping[tuple[str, str, str], str] = field(default_factory=dict)
    contact_index: MutableMapping[tuple[str, str], set[str]] = field(default_factory=dict)
    applications: MutableMapping[tuple[str, str], Application] = field(default_factory=dict)
    consents: MutableMapping[tuple[str, str], Consent] = field(default_factory=dict)
    registrations: MutableMapping[tuple[str, str, int], LegendFlowRegistration] = field(default_factory=dict)
    # Registration, request hash and the source version the event was first sent for.
    registration_events: MutableMapping[tuple[str, str], tuple[str, str, int]] = field(default_factory=dict)
    registration_latest_versions: MutableMapping[tuple[str, str], int] = field(default_factory=dict)
    correction_requests: MutableMapping[tuple[str, str], RegistrationCorrectionRequest] = field(default_factory=dict)
    # By M02 decision.
    company_returns: MutableMapping[tuple[str, str], CompanyReturn] = field(default_factory=dict)
    registration_reviews: MutableMapping[tuple[str, str], RegistrationReview] = field(default_factory=dict)
    registration_checks: MutableMapping[tuple[str, str], RegistrationCheck] = field(default_factory=dict)
    registration_conflicts: MutableMapping[tuple[str, str], RegistrationConflict] = field(default_factory=dict)
    sync_investigations: MutableMapping[tuple[str, str], SyncInvestigation] = field(default_factory=dict)
    merge_cases: MutableMapping[tuple[str, str], MergeCase] = field(default_factory=dict)
    # An explicit attempt to link to the other side also holds that customer.
    # Retain the original case, including a review that already requested evidence.
    link_holds: MutableMapping[tuple[str, str], str] = field(default_factory=dict)
    aliases: MutableMapping[tuple[str, str], str] = field(default_factory=dict)
    audit_events: list[AuditEvent] = field(default_factory=list)
    outbox: MutableMapping[tuple[str, str], OutboxEvent] = field(default_factory=dict)
    inbox: MutableMapping[tuple[str, str, str, str], InboxReceipt] = field(default_factory=dict)
    idempotency: MutableMapping[tuple[str, str, str, str], CommandReceipt] = field(default_factory=dict)
    jobs: MutableMapping[tuple[str, str], Job] = field(default_factory=dict)
    automation_runs: MutableMapping[tuple[str, str], Any] = field(default_factory=dict)
    automation_reviews: MutableMapping[tuple[str, str], Any] = field(default_factory=dict)

    def due_events(self, scope: Scope | None, now: datetime, limit: int) -> list[OutboxEvent]:
        return sorted((
            event for event in self.outbox.values()
            if (scope is None or event.tenant_id == scope.tenant_id)
            and event.status in {"pending", "retry", "leased"}
            and (event.next_attempt_at is None or event.next_attempt_at <= now)
            and (event.lease_until is None or event.lease_until <= now)
        ), key=lambda event: (event.emitted_at, event.sequence_no, event.event_id))[:limit]

    def next_sequence(self, tenant_id: str, aggregate_type: str, aggregate_id: str) -> int:
        return 1 + max((
            event.sequence_no for (tenant, _), event in self.outbox.items()
            if tenant == tenant_id and event.aggregate_type == aggregate_type and event.aggregate_id == aggregate_id
        ), default=0)

    def corrections(self, registration: LegendFlowRegistration) -> list[RegistrationCorrectionRequest]:
        return sorted(
            (row for (tenant, _), row in self.correction_requests.items()
             if tenant == row.tenant_id == registration.tenant_id
             and row.registration_id == registration.id and row.customer_id == registration.customer_id),
            key=lambda row: (row.created_at, row.id),
        )

    def open_corrections(self, registration: LegendFlowRegistration) -> list[RegistrationCorrectionRequest]:
        # Every notification state, including sent, is still open until a
        # conclusion or a cancelled application resolves it.
        return [row for row in self.corrections(registration) if row.resolution is None]

    def of_registration(self, rows: MutableMapping[tuple[str, str], Any], registration: LegendFlowRegistration) -> list[Any]:
        """Appended records of one registration, oldest first."""
        return sorted(
            (row for (tenant, _), row in rows.items()
             if tenant == registration.tenant_id and row.registration_id == registration.id),
            key=lambda row: row.created_at,
        )

    def open_doubts(self, registration: LegendFlowRegistration) -> list[RegistrationCorrectionRequest | CompanyReturn]:
        """Questions about this version that nobody is asking the customer about.

        Cancelling an application ends the follow-up, and a company return can come
        when nobody may be asked. Only a new version answers either of them.
        """
        return [
            *(row for row in self.corrections(registration) if row.resolution == "application_withdrawn"
              and (row.original_registration_version or registration.version) >= registration.version),
            *(row for row in self.of_registration(self.company_returns, registration)
              if row.correction_request_id is None and row.registration_version >= registration.version),
        ]

    def returns_without_receipt(self, tenant_id: str, customers: set[str]) -> list[CompanyReturn]:
        """Company returns made before the website sent anything for this person.

        They hold until a person accepts something the website sent afterwards.
        """
        waiting = [row for (tenant, _), row in self.company_returns.items()
                   if tenant == tenant_id and row.customer_id in customers and row.registration_id is None]
        if not waiting:
            return []
        accepted = [
            self.registrations[(tenant_id, review.registration_id, review.registration_version)].created_at
            for registration in self.latest_registrations(tenant_id, customers)
            for review in self.of_registration(self.registration_reviews, registration) if review.conclusion == "accepted"
        ]
        return [row for row in waiting if not any(received > row.decided_at for received in accepted)]

    def version_accepted(self, registration: LegendFlowRegistration) -> bool:
        """A person accepted exactly this version. That is not taken back, see ``open_doubts`` for what came later."""
        return any(row.conclusion == "accepted" and row.registration_version == registration.version
                   for row in self.of_registration(self.registration_reviews, registration))

    def review_state(self, registration: LegendFlowRegistration, corrections: bool = True) -> str:
        """Where the latest version stands. Readers who may not see corrections must not infer one from this."""
        if corrections and any((row.original_registration_version or registration.version) >= registration.version
                               for row in self.open_corrections(registration)):
            return "awaiting_correction"
        doubted = bool(self.open_doubts(registration))
        if corrections and doubted:
            return "doubt_unresolved"
        if self.version_accepted(registration) and not doubted:
            return "checked"
        reviews = self.of_registration(self.registration_reviews, registration)
        if [row.conclusion for row in reviews if row.registration_version == registration.version][-1:] == ["not_accepted"]:
            return "not_accepted"
        return "recheck_required" if any(row.conclusion == "accepted" for row in reviews) else "awaiting_review"

    def latest_registrations(self, tenant_id: str, customers: set[str]) -> list[LegendFlowRegistration]:
        latest: dict[str, LegendFlowRegistration] = {}
        for (tenant, registration_id, version), row in self.registrations.items():
            if tenant == tenant_id and row.customer_id in customers and (
                registration_id not in latest or version > latest[registration_id].version
            ):
                latest[registration_id] = row
        return list(latest.values())

    def registration_unchecked(self, tenant_id: str, customers: set[str]) -> bool:
        """The one rule for a new acceptance: nothing about this person's website data is still open.

        The latest version of everything the website sent must be accepted, without a later
        question. An account that never got past registration on the website has sent nothing yet.
        """
        return bool(self.returns_without_receipt(tenant_id, customers)) or any(
            self.review_state(latest) != "checked" and any(
                row.submission_state != "unsubmitted" for (tenant, registration_id, _), row in self.registrations.items()
                if tenant == tenant_id and registration_id == latest.id
            )
            for latest in self.latest_registrations(tenant_id, customers)
        )

    def kyc_status(self, app: Application) -> str:
        """The KYC condition a company acceptance may rely on. Readers outside M01 must use this one.

        ``app.kyc_status`` keeps what M03 decided. It does not count while the
        website data waits for a check, whichever of the two came first.
        """
        if app.kyc_status == "approved" and app.state not in CLOSED_APPLICATIONS and self.registration_unchecked(
            app.tenant_id, self.linked_customers(app.tenant_id, app.customer_id),
        ):
            return "refresh_required"
        return app.kyc_status

    def specialist_handling(self, tenant_id: str, customers: set[str]) -> bool:
        """Whether the responsible unit has answered for an application without releasing it.

        Only this yes or no leaves M01. Without a ``business_clearance_id`` the unit has not
        answered yet, so the default ``pending`` says nothing about the application.
        """
        return any(
            app.business_clearance_id is not None and app.business_clearance != "approved"
            and app.state not in {"rejected", "withdrawn"}
            for (tenant, _), app in self.applications.items() if tenant == tenant_id and app.customer_id in customers
        )

    def survivor(self, tenant_id: str, customer_id: str) -> str:
        """The current record of a person. Stored rows keep the customer they were received for."""
        len(self.aliases)  # Loads them once. A list resolves a customer for every row.
        seen = {customer_id}
        while (following := self.aliases.get((tenant_id, customer_id))) is not None and following not in seen:
            seen.add(following)
            customer_id = following
        return customer_id

    def linked_customers(self, tenant_id: str, customer_id: str) -> set[str]:
        """Every customer record already merged with this one, in either direction, including itself."""
        links = [(alias, survivor) for (tenant, alias), survivor in self.aliases.items() if tenant == tenant_id]
        linked, size = {customer_id}, 0
        while len(linked) > size:
            size = len(linked)
            linked.update(member for link in links if linked.intersection(link) for member in link)
        return linked

    def sign_up_proofs(self, tenant_id: str) -> frozenset[str]:
        """Include revoked, merged and unrelated accounts. No account proof proves a pair."""
        return frozenset(row.proof_ref for (tenant, _), row in self.identities.items() if tenant == tenant_id)

    def unresolved_identities(self, tenant_id: str) -> set[str]:
        """A contact match alone holds only the new account. An explicit link
        conflict also holds the requested customer, even on an existing case."""
        cases = self.unresolved_merges(tenant_id)
        waiting = {case.source_customer_id for case in cases}
        held = {case_id for tenant, case_id in self.link_holds if tenant == tenant_id}
        waiting.update(case.target_customer_id for case in cases if case.id in held)
        return waiting

    def pending_pairs(self, tenant_id: str) -> dict[frozenset[str], MergeCase]:
        """Use the same case for the drawer, links and supplements in either direction."""
        latest = {}
        for case in self.unresolved_merges(tenant_id):
            pair = frozenset((case.source_customer_id, case.target_customer_id))
            known = latest.get(pair)
            if known is None or (case.status == "proposed", case.updated_at) > (known.status == "proposed", known.updated_at):
                latest[pair] = case
        return latest

    def unresolved_merges(self, tenant_id: str) -> list[MergeCase]:
        """Cases without a conclusion. A request for evidence closes its case, but only a
        later decision on the same two customers settles them."""
        cases = [case for (tenant, _), case in self.merge_cases.items() if tenant == tenant_id]
        concluded: dict[frozenset[str], datetime] = {}
        for case in cases:
            if case.decided_at is not None and not case.evidence_requested:
                pair = frozenset((case.source_customer_id, case.target_customer_id))
                concluded[pair] = max(case.decided_at, concluded.get(pair, case.decided_at))
        waiting = []
        for case in cases:
            settled = concluded.get(frozenset((case.source_customer_id, case.target_customer_id)))
            if case.status == "proposed" or (
                case.evidence_requested and (settled is None or settled < case.decided_at)
            ):
                waiting.append(case)
        return waiting

    def correction_job_id(self, request: RegistrationCorrectionRequest) -> str | None:
        matches = [
            job.id for (tenant, _), job in self.jobs.items()
            if tenant == job.tenant_id == request.tenant_id and job.kind == "legendflow_correction_request"
            and job.payload.get("correction_request_id") == request.id
            and job.payload.get("registration_id") == request.registration_id
            and job.payload.get("customer_id") == request.customer_id
        ]
        return matches[0] if len(matches) == 1 else None


T = TypeVar("T")


class Repository(Protocol):
    is_fake: bool
    synthetic_only: bool

    def atomic(self, callback: Callable[[StoreState], T], *, scope: Scope | None) -> T: ...


def check_worker(repository: Repository, scope: Scope | None, *ports: Any) -> None:
    if not repository.is_fake and (scope is None or scope.actor_type != "service"):
        raise RuntimeError("M01 persistent workers require a tenant and service actor")
    if not repository.synthetic_only and any(getattr(port, "is_fake", None) is not False for port in ports):
        raise RuntimeError("M01 configured workers require trusted adapters")


class InMemoryRepository:
    """Copy-on-write transaction adapter used by module and UAT tests.

    The callback's state, audit, outbox, inbox and idempotency changes become
    visible together. An exception rolls the complete transaction back.
    """

    is_fake = True
    synthetic_only = True

    def __init__(self) -> None:
        self._state = StoreState()
        self._lock = RLock()

    def atomic(self, callback: Callable[[StoreState], T], *, scope: Scope | None = None) -> T:
        with self._lock:
            working = deepcopy(self._state)
            result = callback(working)
            self._state = working
            return deepcopy(result)

    def read(self, callback: Callable[[StoreState], T]) -> T:
        with self._lock:
            return deepcopy(callback(self._state))

    def snapshot(self) -> StoreState:
        return self.read(lambda state: state)

    def replace_for_test(self, state: StoreState) -> None:
        with self._lock:
            self._state = deepcopy(state)
