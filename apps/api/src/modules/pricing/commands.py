"""UC-13 fixed quote command boundary. Only references cross the request boundary."""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import logging
import re
from typing import Protocol
from uuid import UUID, uuid4

from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import Command, CommandResult, PlatformError, Principal, utc_now

from .assessment_service import AssessmentService
from .plans import Plan, PlanBlocked, VerifiedAvailability, _AMOUNT
from .quotes import (
    AcceptedQuote, FixedTerms, PlanEvidence, Quote, QuoteVersion, VerifiedPolicy, VerifiedReceipt,
    VerifiedReview, _service_date, assess_period_conflict,
)
from .repository import QuoteReader, QuoteRepository, QuoteTransaction


log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class QuoteScope:
    tenant_id: str
    opportunity_id: str
    customer_id: str
    preceding_contract_id: str
    owner_actor_id: UUID
    preceding_service_end: date | datetime | None = None
    cleared_refusals: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if type(self.cleared_refusals) is not frozenset or any(
                type(ref) is not str or not ref or ref.strip() != ref for ref in self.cleared_refusals):
            raise ValueError("invalid refusal clearance")
        object.__setattr__(self, "preceding_service_end", _service_date(self.preceding_service_end))


def same_case(snapshot: QuoteVersion, scope: QuoteScope, quote_id: UUID) -> bool:
    """A stored version belongs to the case as M10 and M02 state it now."""
    return ((snapshot.quote_id, snapshot.tenant_id, snapshot.opportunity_id, snapshot.customer_id,
             snapshot.preceding_contract_id)
            == (str(quote_id), scope.tenant_id, scope.opportunity_id, scope.customer_id, scope.preceding_contract_id))


class QuoteAuthority(Protocol):
    """Server-only reads. Fail closed if an original or live permission cannot be verified."""

    def scope(self, principal: Principal, operation: str, quote_id: UUID,
              opportunity_id: str) -> QuoteScope | None:
        """Check current assignment, purpose, operation grant and customer/contract relationship."""
        ...

    def sale_rights(self, scope: QuoteScope, terms: FixedTerms) -> tuple[bool, frozenset[str]]:
        """Live CRM contact permission and current contract service codes for the bound customer."""
        ...

    def fixed_terms(self, scope: QuoteScope, terms_ref: str) -> FixedTerms | None:
        """Resolve an immutable, reviewed customer document for this opportunity.

        Refuse an original filed for another customer, opportunity, contract or service.
        """
        ...

    def current_policy(self, scope: QuoteScope, terms: FixedTerms) -> VerifiedPolicy | None:
        """Return the applicable company policy, or None for an unapproved offer."""
        ...

    def plan(self, scope: QuoteScope, terms: FixedTerms) -> tuple[Plan | None, VerifiedAvailability | None]:
        """Resolve the tenant's plan by service and offer version, with a current capacity reading."""
        ...

    def verified_review(self, principal: Principal, snapshot: QuoteVersion,
                        evidence_id: str) -> VerifiedReview | None:
        """Verify the human original, effective authority, price band and capacity for this snapshot."""
        ...

    def verified_receipt(self, principal: Principal, snapshot: QuoteVersion, approval: VerifiedReview,
                         evidence_id: str) -> VerifiedReceipt | None:
        """Verify provider provenance, recipient, delivery document, outcome and time."""
        ...


_FIELDS = {
    "send_quote": {"digest"},
    "create_quote": {"opportunity_id", "terms_ref"},
    "revise_quote": {"terms_ref"},
    "decide_quote": {"evidence_id"},
    "receive_quote_receipt": {"evidence_id"},
}
_ROLES = {
    "send_quote": {"contract_operator"},
    "create_quote": {"sales"},
    "revise_quote": {"sales"},
    "decide_quote": {"sales_supervisor"},
    "receive_quote_receipt": {"legendflow_adapter"},
    "read_quote": {"sales", "sales_supervisor"},
    "preview_quote": {"contract_operator"},
    "check_accepted_quote": {"contract_operator"},
}


def _authorize(actor: Principal, operation: str) -> None:
    kind = "service" if operation == "receive_quote_receipt" else "human"
    if (not isinstance(actor, Principal) or actor.enabled is not True or actor.actor_type != kind
            or not isinstance(actor.tenant_id, UUID) or not isinstance(actor.actor_id, UUID)
            or actor.roles.isdisjoint(_ROLES[operation])):
        raise PlatformError(403, "QUOTE_ACCESS_DENIED")


def _validate(cmd: Command) -> Command:
    if type(cmd.name) is not str or cmd.name not in _FIELDS:
        raise PlatformError(404, "COMMAND_NOT_REGISTERED")
    if (cmd.aggregate_type != "fixed_quote" or not isinstance(cmd.aggregate_id, UUID)
            or not isinstance(cmd.correlation_id, UUID)
            or (cmd.causation_id is not None and not isinstance(cmd.causation_id, UUID))
            or type(cmd.expected_version) is not int or not 0 <= cmd.expected_version < 2**31
            or not isinstance(cmd.payload, Mapping)):
        raise PlatformError(422, "INVALID_QUOTE_COMMAND")
    if type(cmd.idempotency_key) is not str or not IDEMPOTENCY_PATTERN.fullmatch(cmd.idempotency_key):
        raise PlatformError(428, "IDEMPOTENCY_KEY_REQUIRED")
    payload = dict(cmd.payload)
    if payload.keys() != _FIELDS[cmd.name] or any(
        type(value) is not str or not value or value.strip() != value for value in payload.values()
    ):
        raise PlatformError(422, "INVALID_QUOTE_REFERENCES")
    return replace(cmd, payload=payload)


_UUID_PATTERN = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_SIGNATURE_STATES = frozenset({"pending", "unknown", "verified", "failed", "expired"})
_CHECK_STATES = frozenset({"pending", "passed", "failed"})
_COMPANY_ACCEPTANCE_STATES = frozenset({"pending", "changes_requested", "accepted", "rejected"})
_PAYMENT_STATES = frozenset({"pending", "received", "confirmed", "not_required", "refund_review", "refunded"})
_CLOSED_APPLICATIONS = frozenset({"withdrawn", "rejected"})
_SERVICE_TERMS = ("service_code", "offer_version", "billing_interval", "tax_mapping_version")


def _is_uuid(value: object) -> bool:
    return type(value) is str and re.fullmatch(_UUID_PATTERN, value) is not None


def _fixed_amount_matches(actual: object, expected: str) -> bool:
    """Compare Money.amount against FixedTerms.amount under the 6-decimal string contract."""
    if type(actual) is not str or not re.fullmatch(_AMOUNT, actual):
        return False
    parsed = Decimal(actual)
    return parsed.is_finite() and parsed == Decimal(expected)


class QuoteDelivery(Protocol):
    """Only 'sent' proves receipt. None means no record found, 'unknown' means inconclusive.

    Neither permits another send. After a crash the original call may still be in flight.
    Operations must reconcile the digest with the provider and obtain a verified receipt
    or arrange a fenced cancellation with the provider and the platform owner. This port
    has no cancellation authority. Until reconciliation the reservation stays locked.
    """

    def send_once(self, key: str, customer: str, document: dict) -> str | None: ...

    def lookup(self, key: str) -> str | None: ...


class QuoteCommands:
    def __init__(self, repository: QuoteRepository, authority: QuoteAuthority,
                 *, clock: Callable[[], datetime] = utc_now, application_progress=None, delivery: QuoteDelivery | None = None,
                 assessments: AssessmentService | None = None):
        self._progress = application_progress
        self._assessments = assessments
        self._delivery = delivery
        self._repository = repository
        self._authority = authority
        self._clock = clock

    def _scope(self, actor: Principal, operation: str, quote_id: UUID, opportunity_id: str,
               snapshot: QuoteVersion | None) -> QuoteScope:
        binding = self._authority.scope(actor, operation, quote_id, opportunity_id)
        if (type(binding) is not QuoteScope or binding.tenant_id != str(actor.tenant_id)
                or binding.opportunity_id != opportunity_id):
            raise PlatformError(404, "QUOTE_NOT_FOUND")
        if snapshot and not same_case(snapshot, binding, quote_id):
            raise PlatformError(404, "QUOTE_NOT_FOUND")
        own_only = operation in ("create_quote", "revise_quote") or (
            operation == "read_quote" and "sales_supervisor" not in actor.roles
        )
        if own_only and actor.actor_id != binding.owner_actor_id:
            raise PlatformError(403, "QUOTE_ACCESS_DENIED")
        return binding

    def execute(self, command: Command, principal: Principal) -> CommandResult:
        cmd = _validate(command)
        _authorize(principal, cmd.name)
        # Tenant + key is unique across pricing commands. Bind the actor and operation
        # as well as the original version and references, never the tracing metadata.
        fingerprint = sha256(json.dumps({
            "actor": str(principal.actor_id), "name": cmd.name, "aggregate_type": cmd.aggregate_type,
            "aggregate_id": str(cmd.aggregate_id), "expected_version": cmd.expected_version, "payload": cmd.payload,
        }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

        def apply(tx: QuoteTransaction) -> CommandResult:
            row = tx.load()
            if row is None and cmd.name != "create_quote":
                raise PlatformError(404, "QUOTE_NOT_FOUND")
            current, maker = row if row else (None, principal.actor_id)
            snapshot = current.snapshot if current else None
            opportunity = snapshot.opportunity_id if snapshot else cmd.payload["opportunity_id"]
            scope = self._scope(principal, cmd.name, cmd.aggregate_id, opportunity, snapshot)
            if replay := tx.replay(cmd, fingerprint):
                return replay
            if (cmd.expected_version != (current.version if current else 0)
                    or (current and cmd.name == "create_quote")):
                raise PlatformError(412, "STALE_AGGREGATE_VERSION")
            if cmd.name == "decide_quote" and principal.actor_id == maker:
                raise PlatformError(403, "QUOTE_MAKER_CANNOT_REVIEW")
            if cmd.name == "revise_quote":
                maker = principal.actor_id
            try:
                if cmd.name == "revise_quote" and (
                        hold := self.change_hold(current, "revise_quote", tx.journal)):
                    raise PlatformError(409, "QUOTE_CHANGE_BLOCKED", hold)
                quote, status = self._apply(cmd, principal, scope, current, tx.journal)
                if cmd.name in ("create_quote", "revise_quote", "send_quote") or (
                        cmd.name == "decide_quote" and status in ("awaiting_customer", "scheduled")):
                    self._check_refusals(tx, scope, quote.snapshot.terms)
                    if cmd.name in ("decide_quote", "send_quote"):
                        self._check_need(scope, quote)
            except PlanBlocked as exc:
                raise PlatformError(409, "QUOTE_PLAN_BLOCKED", str(exc)) from exc
            except ValueError as exc:
                raise PlatformError(409, "QUOTE_DECISION_INVALID") from exc
            return tx.save(cmd, fingerprint, quote, maker, status)

        try:
            return self._repository.write(principal, cmd.aggregate_id, apply)
        except PlatformError as exc:
            if cmd.name == "receive_quote_receipt" and exc.code in ("QUOTE_DECISION_INVALID", "QUOTE_RECEIPT_UNVERIFIED", "QUOTE_APPROVAL_REQUIRED"):
                if self._clarify(cmd, principal):
                    raise PlatformError(409, "QUOTE_DECISION_INVALID") from exc
            raise

    @staticmethod
    def _check_refusals(tx: QuoteReader, scope: QuoteScope, terms: FixedTerms) -> None:
        # A refusal binds everyone, including whoever made that offer. Only a verified new
        # customer request or contact basis clears it.
        if tx.refusals(scope.customer_id, terms.service_code) - scope.cleared_refusals:
            raise PlanBlocked("contact_restricted")

    def _relies_on(self, actor: Principal, scope: QuoteScope) -> str | None:
        """The assessed need and source new terms rest on. No amount is taken from an assessment."""
        if self._assessments is None:
            return None
        with self._assessment_source():
            state, basis = self._assessments.reliance(actor, UUID(scope.opportunity_id))
        if state == "changed":
            raise PlanBlocked("need_changed")
        return basis

    def _check_need(self, scope: QuoteScope, quote: Quote) -> None:
        """A version drafted for an earlier need is never sold. A new version has to rest on the current one."""
        if quote.assessment is None or self._assessments is None:
            return
        # Reviewers and operators cannot read assessments. Read as the case, not as one of them.
        owner = Principal(scope.owner_actor_id, UUID(scope.tenant_id), "pricing-host", frozenset({"sales"}),
                          actor_type="service")
        with self._assessment_source():
            holds = self._assessments.holds(owner, UUID(scope.opportunity_id), quote.assessment)
        if not holds:
            raise PlanBlocked("need_changed")

    @staticmethod
    @contextmanager
    def _assessment_source() -> Iterator[None]:
        try:
            yield
        except PlatformError as exc:
            if exc.status == 412:  # The source moved while it was being read.
                raise PlanBlocked("need_changed") from exc
            raise PlatformError(503, "QUOTE_AUTHORITY_UNAVAILABLE", "source_unavailable", retryable=True) from exc

    def change_hold(self, quote: Quote, operation: str, journal) -> str | None:
        """Why this version cannot be revised or withdrawn yet. UC-04 still rechecks when it takes the consent."""
        application = self.application(quote.snapshot) if quote.consented else {}
        return self.change_block(quote, operation, self.delivery_state(quote, journal), application, self._clock())

    @staticmethod
    def change_block(quote: Quote, operation: str, delivery: str | None, application: dict, now: datetime) -> str | None:
        if quote.reply_unknown(now):
            return "reply_unknown"
        # Expiry can end consent. It cannot resolve an outstanding provider reservation.
        if delivery == "unconfirmed":
            return "delivery_unknown"
        if not quote.consented:
            return None
        impact = application.get("contract_impact", "verify_before_action")
        if impact == "contract_review":
            return "contract_exists"
        if impact == "verify_before_action":
            return "application_unknown"
        if operation != "revise_quote":
            return None  # Withdrawing the offer leaves the original application to UC-04.
        if impact == "application_review":
            return "application_open"  # New terms would orphan it.
        # An accepted version goes back to its own case. Only withdrawal, expiry or a closed application ends it.
        return "accepted_open" if impact == "no_application" and quote.answerable(now) else None

    def sale_block(self, quote: Quote, scope: QuoteScope) -> str | None:
        """Why this version cannot be sold now, or None. It never changes what the customer answered."""
        terms = quote.snapshot.terms
        try:
            plan = self._authority.plan(scope, terms)
            self._gate(scope, terms, self._clock(), plan)
            if not quote.delivery_requested and not quote.receipts:
                self._check_need(scope, quote)
        except PlanBlocked as exc:
            return exc.code
        except PlatformError as exc:
            return exc.detail or "source_unavailable"
        return None

    def _clarify(self, cmd, actor):
        # The refused write rolled back. Recheck identity, head and the exact archived
        # approval before preserving an original outside the live consent stream.
        def preserve(tx):
            row = tx.load()
            if not row or row[0].version != cmd.expected_version:
                return
            current = row[0]
            self._scope(actor, cmd.name, cmd.aggregate_id, current.snapshot.opportunity_id, current.snapshot)
            ref = cmd.payload["evidence_id"]
            seen = set()
            for version in range(1, current.version + 1):
                old = tx.load(version)[0]
                if not old.review or old.review.action != "approve" or old.snapshot.digest in seen:
                    continue
                seen.add(old.snapshot.digest)
                if (not current.withdrawal and old.snapshot.number == current.snapshot.number
                        and self._clock() < old.snapshot.terms.valid_until):
                    continue
                receipt = self._authority.verified_receipt(actor, old.snapshot, old.review, ref)
                if (type(receipt) is VerifiedReceipt and receipt.evidence_id == ref and receipt.outcome == "accepted"
                        and receipt.tenant_id == old.snapshot.tenant_id and receipt.customer_id == old.snapshot.customer_id
                        and receipt.quote_digest == old.snapshot.digest and receipt.approval_id == old.review.evidence_id):
                    if any(item["receipt"]["evidence_id"] == ref for item in tx.journal.entries("clarification")):
                        return True
                    tx.bind_receipt(ref, old.snapshot.digest)
                    tx.journal.append("clarification", cmd.idempotency_key, None,
                                      {"receipt": json.loads(json.dumps(asdict(receipt), default=str)),
                                       "version": version, "head": current.version}, self._clock(), cmd.correlation_id)
                    return True
        return self._repository.write(actor, cmd.aggregate_id, preserve)

    @staticmethod
    def clarifications(tx: QuoteReader, quote: Quote) -> list[dict]:
        """Consents that answered another or an ended version, each with the document the customer saw.

        They stay outside the live consent and never advance the quote.
        """
        rows = []
        for item in tx.journal.entries("clarification"):
            if item["head"] > quote.version:
                continue
            answered, head = tx.load(item["version"])[0].snapshot, tx.load(item["head"])[0]
            rows.append({
                "version": item["version"], "evidence_id": item["receipt"]["evidence_id"],
                "at": datetime.fromisoformat(item["receipt"]["occurred_at"]).isoformat(),
                "reason": "superseded" if answered.number != head.snapshot.number
                else "withdrawn" if head.withdrawal else "expired",
                "document": answered.document(),
            })
        return rows

    def delivery_request(self, actor, quote_id, version, *, recover=False):
        """Consume a committed outbox request. A reserved one is only looked up, whatever happened to it since."""
        _authorize(actor, "send_quote")
        if not isinstance(quote_id, UUID) or type(version) is not int:
            raise PlatformError(422, "INVALID_QUOTE_REFERENCE")

        def reserve(tx):
            row = tx.load()
            if not row:
                raise PlatformError(404, "QUOTE_NOT_FOUND")
            quote = row[0]
            scope = self._scope(actor, "send_quote", quote_id, quote.snapshot.opportunity_id, quote.snapshot)
            key = quote.snapshot.digest
            if self._delivery is not None:
                for item in tx.journal.entries("delivery"):
                    if item["version"] == version or (quote.version == version and item["digest"] == key):
                        return item["digest"], None, None
            if not quote.delivery_requested or quote.version != version or self._delivery is None:
                raise PlatformError(409, "QUOTE_DELIVERY_UNAVAILABLE")
            if recover:
                return key, None, None
            terms = quote.snapshot.terms
            plan = self._authority.plan(scope, terms)
            policy, now = self._policy_and_time(scope, terms)
            try:
                self._gate(scope, terms, now, plan)
                self._check_refusals(tx, scope, terms)
                self._check_need(scope, quote)
                # An unknown reply does not prove a hand-over. The missing reservation proves there was none.
                if quote.status(now=now, policy=policy) not in ("awaiting_customer", "unknown"):
                    raise ValueError("quote is not available for delivery")
                document = quote.snapshot.document()
            except ValueError as exc:
                raise PlatformError(409, "QUOTE_DELIVERY_UNAVAILABLE") from exc
            tx.journal.append("delivery", "send:" + key, None, {"digest": key, "version": version},
                              now, cmd_id)
            return key, scope.customer_id, document

        cmd_id = uuid4()
        key, customer, document = self._repository.write(actor, quote_id, reserve)
        outcome = self._delivery.lookup(key) if document is None else self._delivery.send_once(key, customer, document)
        if outcome != "sent":
            return None if outcome is None else "unknown"

        def confirm(tx):
            if not any(item["digest"] == key and "outcome" in item for item in tx.journal.entries("delivery")):
                tx.journal.append("delivery", "sent:" + key, None, {"digest": key, "version": version, "outcome": outcome},
                                  self._clock(), cmd_id)

        self._repository.write(actor, quote_id, confirm)
        return outcome

    def deliver_pending(self, tenant_id: UUID) -> None:
        """Hand every committed send to the provider. Any process may call this again after a restart.

        The committed command is the authority to send, so its sender is only recorded here. Case, contract,
        need, policy, capacity and contact rules are all read again before the first hand-over. A document
        that was handed over is looked up by its own digest until the provider confirms it.
        """
        for quote_id, version, sender in self._repository.pending_sends(tenant_id):
            actor = Principal(sender, tenant_id, "pricing-delivery", frozenset({"contract_operator"}))
            try:
                self.delivery_request(actor, quote_id, version)
            except Exception as exc:  # The result stays unknown. The next run looks up the original.
                log.warning("quote delivery unresolved: %s", type(exc).__name__)

    @staticmethod
    def delivery_state(quote: Quote, journal) -> str | None:
        if not quote.delivery_requested:
            return None
        entries = [item for item in journal.entries("delivery") if item["digest"] == quote.snapshot.digest]
        # A receipt about this version also proves the hand-over, even if the reply to the send itself was lost.
        if any("outcome" in item for item in entries) or any(r.outcome != "unknown" for r in quote.receipts):
            return "confirmed"
        return "unconfirmed" if entries else "queued"

    def application(self, snapshot):
        if self._progress is None:
            return {}
        # Without application_id nobody is sent to an application that was not verified in this same read.
        unavailable = {"application_conditions": ["unknown"], "contract_impact": "verify_before_action"}
        try:
            result = self._progress(snapshot)
            if result is None:
                return {"application_conditions": ["application"], "contract_impact": "no_application"}
            if not isinstance(result, Mapping):
                return unavailable
            # A package can cover more than one price. The current application
            # must still match the charge the customer accepted for each interval.
            terms = snapshot.terms
            total, services = result["fixed_total"], result["service_selections"]
            # A quote is one service at one price. Another line, quantity or unit price is another deal,
            # even when the total happens to agree.
            if type(services) not in (list, tuple) or len(services) != 1:
                return unavailable
            [line] = services
            price = line["quoted_price"]
            if (not isinstance(total, Mapping) or not _is_uuid(result["application_id"])
                    or any(line[name] != getattr(terms, name) for name in _SERVICE_TERMS)
                    or type(line["quantity"]) is not int or line["quantity"] != 1
                    or price["currency"] != terms.currency
                    or not _fixed_amount_matches(price["amount"], terms.amount)
                    or type(result["preceding_contract_id"]) is not str
                    or result["preceding_contract_id"] != snapshot.preceding_contract_id
                    or type(result["package_version_id"]) is not str
                    or result["package_version_id"] != terms.package_version_id
                    or type(result["billing_interval"]) is not str
                    or result["billing_interval"] != terms.billing_interval
                    or type(total["currency"]) is not str
                    or total["currency"] != terms.currency
                    or not _fixed_amount_matches(total["amount"], terms.amount)):
                return unavailable
            signature = result["customer_signature"]
            check_map = result["checks"]
            payment = result["payment"]
            company = result["company_acceptance"]
            contract_state = result["contract_state"]
            contract_id = result["contract_id"]
            if (not isinstance(signature, Mapping)
                    or type(signature["state"]) is not str
                    or signature["state"] not in _SIGNATURE_STATES
                    or not isinstance(check_map, Mapping)
                    or any(type(check_map[k]) is not str or check_map[k] not in _CHECK_STATES
                           for k in ("kyc", "suitability", "business_clearance"))
                    or type(company) is not str
                    or company not in _COMPANY_ACCEPTANCE_STATES
                    or not isinstance(payment, Mapping)
                    or type(payment["state"]) is not str
                    or payment["state"] not in _PAYMENT_STATES
                    or (contract_id is None) != (contract_state is None)
                    or (contract_id is not None and (
                        not _is_uuid(contract_id)
                        or type(contract_state) is not str
                        or not contract_state
                        or contract_state.strip() != contract_state
                        or len(contract_state) > 80
                    ))):
                return unavailable
            checks = {"signature": signature["state"] == "verified",
                      **{k: check_map[k] == "passed" for k in ("kyc", "suitability", "business_clearance")},
                      "company": company == "accepted",
                      "payment": payment["state"] in ("confirmed", "not_required"),
                      "contract": contract_state == "effective" and contract_id is not None}
            if contract_id is None and result.get("state") in _CLOSED_APPLICATIONS:
                return {"application_conditions": ["application"], "contract_impact": "application_closed",
                        "application_id": result["application_id"]}
            return {"application_conditions": [key for key, met in checks.items() if not met],
                    "contract_impact": "contract_review" if contract_id is not None else "application_review",
                    "application_id": result["application_id"]}
        except (KeyError, TypeError, ValueError, InvalidOperation, PlatformError, OSError):
            return unavailable

    def details(self, principal: Principal, quote_id: UUID, version: int | None = None) -> tuple[Quote, dict]:
        with self._read(principal, quote_id, "read_quote", version) as (quote, scope, tx, _maker):
            application = self.application(quote.snapshot) if quote.consented else {}
            policy, now = self._policy_and_time(scope, quote.snapshot.terms)
            details = {"status": quote.status(now=now, policy=policy), "changes": list(quote.changes),
                       "delivery_requested": quote.delivery_requested,
                       "clarifications": [{"version": item["version"], "evidence_id": item["receipt"]["evidence_id"]}
                                          for item in tx.journal.entries("clarification") if item["head"] <= quote.version]}
            if quote.changes:
                for previous in range(quote.version - 1, 0, -1):
                    older = tx.load(previous)[0].snapshot
                    if older.number < quote.snapshot.number:
                        details["diff"] = [
                            {"field": name, "before": str(getattr(older.terms, name)),
                             "after": str(getattr(quote.snapshot.terms, name))}
                            for name in quote.changes
                        ]
                        break
            if quote.consented:
                details.update(application)
                if not quote.withdrawal:
                    details.pop("contract_impact", None)
            rejected = [r for r in quote.receipts if r.outcome == "rejected"]
            if rejected:
                details["customer_reason"] = rejected[-1].customer_reason
            return quote, details

    def _policy_and_time(self, scope: QuoteScope, terms: FixedTerms) -> tuple[VerifiedPolicy | None, datetime]:
        # Sample the clock after resolving originals so a slow lookup cannot extend validity.
        return self._authority.current_policy(scope, terms), self._clock()

    def _gate(self, scope: QuoteScope, terms: FixedTerms, now: datetime,
              source: tuple[Plan | None, VerifiedAvailability | None]) -> PlanEvidence:
        """Every step that sells must pass: drafting, approving, previewing and handing over to UC-04.

        Returns, withdrawals, receipts and history do not sell. They keep working while a plan is stopped.
        """
        try:
            if type(source) is not tuple:
                raise ValueError("plan source unavailable")
            plan, availability = source
            if plan is None:
                raise PlanBlocked("not_found")
            if type(plan) is not Plan:
                raise ValueError("verified plan required")
            if plan.releases[0].snapshot.tenant_id != scope.tenant_id:
                raise PlanBlocked("not_found")
            offer = plan.offer(terms, now=now, availability=availability)
            rights = self._authority.sale_rights(scope, terms)
            if type(rights) is not tuple or len(rights) != 2:
                raise ValueError("sale authority unavailable")
            allowed, active = rights
            if (type(allowed) is not bool or type(active) is not frozenset
                    or any(type(code) is not str or not code or code.strip() != code for code in active)):
                raise ValueError("invalid sale rights")
            if not allowed:
                raise PlanBlocked("contact_restricted")
            if terms.relationship == "parallel" and terms.service_code in active:
                raise PlanBlocked("existing_service")
        except ValueError as exc:
            if isinstance(exc, PlanBlocked) and exc.code != "source_unavailable":
                raise
            raise PlatformError(503, "QUOTE_AUTHORITY_UNAVAILABLE", "source_unavailable", retryable=True) from exc
        # offer.fee_matches never authorizes a price. That needs VerifiedPolicy and a review of this snapshot.
        return PlanEvidence(plan_digest=offer.release.snapshot.digest, plan_version=offer.plan_version,
                            reading_id=offer.availability.evidence_id)

    def _apply(self, cmd: Command, actor: Principal, scope: QuoteScope, current: Quote | None,
               journal) -> tuple[Quote, str]:
        if current is None or cmd.name == "revise_quote":
            terms = self._authority.fixed_terms(scope, cmd.payload["terms_ref"])
            if type(terms) is not FixedTerms:
                raise PlatformError(422, "QUOTE_TERMS_UNAVAILABLE")
            basis = self._relies_on(actor, scope)
            plan = self._authority.plan(scope, terms)
            policy, now = self._policy_and_time(scope, terms)
            if current is None:
                snapshot = QuoteVersion(
                    tenant_id=str(actor.tenant_id), quote_id=str(cmd.aggregate_id), opportunity_id=scope.opportunity_id,
                    customer_id=scope.customer_id, preceding_contract_id=scope.preceding_contract_id, number=1,
                    terms=terms, policy=policy, created_at=now,
                )
                quote = Quote(snapshot=snapshot, version=1, updated_at=now)
            else:
                quote = current.revise(terms=terms, policy=policy, now=now, expected_version=cmd.expected_version)
            quote = replace(
                quote, plan=self._gate(scope, terms, now, plan), assessment=basis,
                period_conflict=assess_period_conflict(terms, scope.preceding_service_end),
            )
        elif cmd.name == "send_quote":
            if self._delivery is None:
                raise PlatformError(503, "QUOTE_DELIVERY_UNAVAILABLE")
            if current.delivery_requested or current.receipts or cmd.payload["digest"] != current.snapshot.digest:
                raise PlatformError(409, "QUOTE_DELIVERY_CONFLICT")
            terms = current.snapshot.terms
            plan = self._authority.plan(scope, terms)
            policy, now = self._policy_and_time(scope, terms)
            current.customer_preview(now=now, policy=policy)
            quote = replace(current, version=current.version + 1, updated_at=now, delivery_requested=True,
                            plan=self._gate(scope, terms, now, plan))
            return quote, "delivery_requested"
        elif cmd.name == "decide_quote":
            ref = cmd.payload["evidence_id"]
            review = self._authority.verified_review(actor, current.snapshot, ref)
            if (type(review) is not VerifiedReview or review.actor_id != str(actor.actor_id)
                    or review.evidence_id != ref):
                raise PlatformError(403, "QUOTE_REVIEW_UNVERIFIED")
            if review.action == "withdraw" and review != current.withdrawal and (
                    hold := self.change_hold(current, "withdraw_quote", journal)):
                raise PlatformError(409, "QUOTE_CHANGE_BLOCKED", hold)
            terms = current.snapshot.terms
            approving = review.action == "approve"
            plan = self._authority.plan(scope, terms) if approving else None
            policy, now = self._policy_and_time(scope, terms)
            quote = current.decide(review, policy=policy, now=now, expected_version=cmd.expected_version)
            if approving:
                quote = replace(
                    quote, plan=self._gate(scope, terms, now, plan),
                    period_conflict=assess_period_conflict(terms, scope.preceding_service_end),
                )
        else:
            if not current.review:
                raise PlatformError(409, "QUOTE_APPROVAL_REQUIRED")
            ref = cmd.payload["evidence_id"]
            receipt = self._authority.verified_receipt(actor, current.snapshot, current.review, ref)
            if type(receipt) is not VerifiedReceipt or receipt.evidence_id != ref:
                raise PlatformError(403, "QUOTE_RECEIPT_UNVERIFIED")
            policy, now = self._policy_and_time(scope, current.snapshot.terms)
            quote = current.receive(receipt, policy=policy, now=now, expected_version=cmd.expected_version)
        return quote, quote.status(now=now, policy=policy)

    @contextmanager
    def _read(self, principal: Principal, quote_id: UUID, operation: str,
              version: int | None = None) -> Iterator[tuple[Quote, QuoteScope, QuoteReader, UUID]]:
        _authorize(principal, operation)
        if not isinstance(quote_id, UUID) or (version is not None and (type(version) is not int or not 1 <= version < 2**31)):
            raise PlatformError(422, "INVALID_QUOTE_REFERENCE")
        with self._repository.read(principal, quote_id) as tx:
            row = tx.load(version)
            if not row:
                raise PlatformError(404, "QUOTE_NOT_FOUND")
            quote = row[0]
            scope = self._scope(principal, operation, quote_id, quote.snapshot.opportunity_id, quote.snapshot)
            if operation == "read_quote" and quote.period_conflict is None and quote.snapshot.terms.relationship != "parallel":
                quote = replace(quote, period_conflict=assess_period_conflict(quote.snapshot.terms,
                                                                             scope.preceding_service_end))
            yield quote, scope, tx, row[1]

    def get(self, principal: Principal, quote_id: UUID, *, version: int | None = None) -> Quote:
        """Internal history by aggregate version. Never use an archived result as consent."""
        with self._read(principal, quote_id, "read_quote", version) as (quote, _, _tx, _maker):
            return quote

    def preview(self, principal: Principal, quote_id: UUID) -> dict:
        with self._read(principal, quote_id, "preview_quote") as (quote, scope, tx, _maker):
            terms = quote.snapshot.terms
            plan = self._authority.plan(scope, terms)
            policy, now = self._policy_and_time(scope, terms)
            try:
                document = quote.customer_preview(now=now, policy=policy)
                self._gate(scope, terms, now, plan)
                self._check_refusals(tx, scope, terms)
                self._check_need(scope, quote)
                return {"customer_id": scope.customer_id, **document}
            except PlanBlocked as exc:
                raise PlatformError(409, "QUOTE_PREVIEW_UNAVAILABLE", str(exc)) from exc
            except ValueError as exc:
                raise PlatformError(409, "QUOTE_PREVIEW_UNAVAILABLE") from exc

    def accepted_for_application(self, principal: Principal, quote_id: UUID,
                                 *, expected_version: int) -> AcceptedQuote | None:
        """Current evidence only. UC-04 must recheck in its eventual consumption transaction.

        QUOTE_PLAN_BLOCKED means the customer accepted, but the plan cannot take the business now.
        """
        with self._read(principal, quote_id, "check_accepted_quote") as (quote, scope, tx, _maker):
            terms = quote.snapshot.terms
            plan = self._authority.plan(scope, terms)
            policy, now = self._policy_and_time(scope, terms)
            try:
                accepted = quote.accepted_for_application(expected_version=expected_version, now=now, policy=policy)
                if accepted:
                    self._gate(scope, terms, now, plan)
                    self._check_refusals(tx, scope, terms)
                return accepted
            except PlanBlocked as exc:
                raise PlatformError(409, "QUOTE_PLAN_BLOCKED", str(exc)) from exc
            except ValueError as exc:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION") from exc

    def acceptance(self, principal: Principal, quote_id: UUID, *, expected_version: int) -> dict:
        """What an operator needs to continue: the answer, then what still stops it. They are never merged.

        The slow lookups come first. One reading of policy and clock after them decides the whole reply,
        so a consent that has just lapsed is never handed over.
        """
        with self._read(principal, quote_id, "check_accepted_quote") as (quote, scope, tx, _maker):
            if quote.version != expected_version:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION")
            terms = quote.snapshot.terms
            application = self.application(quote.snapshot) if quote.consented else {}
            established = application.get("contract_impact") == "contract_review"
            plan = self._authority.plan(scope, terms) if quote.consented and not established else None
            policy, now = self._policy_and_time(scope, terms)
            try:
                status = quote.status(now=now, policy=policy)
                if status != "accepted":
                    return {"accepted": False, "status": status}
                if established:
                    return {"accepted": True, "status": status, **application}
                self._gate(scope, terms, now, plan)
                self._check_refusals(tx, scope, terms)
            except PlanBlocked as exc:
                return {"accepted": True, "status": status, "blocked": str(exc), **application}
            except ValueError as exc:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION") from exc
        return {"accepted": True, "status": status, **application}
