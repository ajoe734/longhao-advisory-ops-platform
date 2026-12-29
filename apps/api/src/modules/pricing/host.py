"""UC-13 platform host. One call mounts S13.1 to S13.3 on the running platform.

Case, customer, contract and contact rules come from M10 and M02 on every request.
Company policy, plan and quote originals, decisions, capacity and delivery belong to
sources outside this repository. A missing one refuses its own steps, with no
synthetic fallback and nothing taken from the browser.
"""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from datetime import datetime
import logging
from hashlib import sha256
from typing import Protocol
from uuid import UUID, uuid5

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from longhao_platform.app import PlatformRuntime
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest, utc_now
from modules.crm.domain import (
    OPPORTUNITY_KIND_FROM_DB, OPPORTUNITY_OPEN_STATES, OPPORTUNITY_STATE_FROM_DB, ConflictError,
)

from .assessment_http import create_assessment_router
from .assessment_service import AssessmentAuthority, AssessmentGrant, AssessmentSource
from .commands import QuoteDelivery, QuoteScope, same_case
from .composition import PricingServices, compose_pricing, subscription_progress
from .http import create_quote_router
from .plan_repository import PLAN_OPERATIONS, PlanRepository, _DECISIONS
from .plans import Plan, PlanBlocked, PlanTerms, VerifiedAvailability, VerifiedBasis, VerifiedDecision
from .quotes import FixedTerms, Quote, QuoteVersion, VerifiedPolicy, VerifiedReceipt, VerifiedReview, customer_terms
from .repository import QuoteRepository


log = logging.getLogger(__name__)
_IDS = UUID("5d0b1f0a-6c39-5b0e-9a51-0d6c2f3e1713")
_ACTIONS = {
    "sales": ("read_quote", "create_quote", "revise_quote"),
    "sales_supervisor": ("read_quote", "decide_quote"),
    "contract_operator": ("preview_quote", "send_quote", "check_accepted_quote"),
}


def quote_id_for(tenant_id: str, opportunity_id: str) -> UUID:
    """One quote per opportunity. A second proposal is a new version, never a parallel quote."""
    return uuid5(_IDS, f"quote:{tenant_id}:{opportunity_id}")


def plan_id_for(tenant_id: str, service_code: str) -> UUID:
    """Every version of a plan keeps its service code, so the code finds the plan."""
    return uuid5(_IDS, f"plan:{tenant_id}:{service_code}")


@dataclass(frozen=True, slots=True, kw_only=True)
class PricingCase:
    """What M10 and M02 say now about one opportunity."""

    tenant_id: str
    opportunity_id: str
    customer_id: str
    owner_actor_id: UUID | None
    kind: str
    state: str
    service_code: str
    named_contract_id: str | None  # The contract M10 states. It is never replaced by another one.
    preceding_contract_id: str | None
    preceding_state: str | None
    preceding_services: frozenset[str]
    # The window of the service this case is about, not of the whole contract. None when it is unclear.
    preceding_service_start: datetime | None
    preceding_service_end: datetime | None
    active_services: frozenset[str]
    contact_block: str | None

    @property
    def quote_kind(self) -> str:
        """The need M10 recorded decides this. A price change cannot be presented as an added service."""
        return "next_term" if self.service_code in self.preceding_services else "new_service"

    @property
    def unbound(self) -> str | None:
        """Why no quote can be tied to this case."""
        if self.owner_actor_id is None:
            return "owner_unassigned"
        if self.named_contract_id not in (None, self.preceding_contract_id):
            return "preceding_contract_mismatch"
        return "preceding_contract_unconfirmed" if self.preceding_contract_id is None else None


class CaseReader(Protocol):
    def find(self, tenant_id: str, opportunity_id: str) -> PricingCase | None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalBand:
    """Who may approve this amount under the company policy. exceeds marks a higher authority."""

    authority_ref: str
    approver: str
    exceeds: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class TermsOriginal:
    """Fixed conditions with the case the company filed them for."""

    tenant_id: str
    customer_id: str
    opportunity_id: str
    preceding_contract_id: str
    terms: FixedTerms


class ApplicationReader(Protocol):
    """UC-04 reads. UX5-SUBSCRIPTION keeps every write, including the single use of a consent."""

    def progress(self, tenant_id: str, application_id: str, *, customer: str) -> dict: ...

    def records(self, tenant_id: str, application_id: str) -> tuple[dict, dict]:
        """The application in M01, with its application_version, and the selection M02 priced.

        Both give the stored tenant_id, application_id, customer_id, package_version_id,
        preceding_contract_id and complete service_selections. Never echo a lookup key as proof.
        """
        ...


class PlanOriginals(Protocol):
    def allowed(self, actor: Principal, plan_id: UUID, operation: str) -> bool: ...

    def content(self, actor: Principal, plan_id: UUID, ref: str) -> tuple[PlanTerms, tuple[VerifiedBasis, ...]]: ...

    def decision(self, actor: Principal, plan: Plan, ref: str) -> VerifiedDecision | None: ...

    def availability(self, plan: Plan) -> VerifiedAvailability | None:
        """The current reading for the version on sale, or None when it cannot be confirmed."""
        ...

    def pending(self, actor: Principal, plan_id: UUID, service_code: str, plan: Plan | None) -> tuple[str, str] | None:
        """The next original waiting for this person, as (operation, reference)."""
        ...


class QuoteOriginals(Protocol):
    def fixed_terms(self, scope: QuoteScope, ref: str) -> TermsOriginal | None: ...

    def current_policy(self, scope: QuoteScope, terms: FixedTerms) -> VerifiedPolicy | None: ...

    def band(self, tenant_id: str, terms: FixedTerms) -> ApprovalBand | None: ...

    def verified_review(self, actor: Principal, snapshot: QuoteVersion, ref: str) -> VerifiedReview | None: ...

    def verified_receipt(self, actor: Principal, snapshot: QuoteVersion, approval: VerifiedReview,
                         ref: str) -> VerifiedReceipt | None: ...

    def cleared_refusals(self, case: PricingCase) -> frozenset[str]:
        """Refusals the company verified as reopened by a new customer request."""
        ...

    def pending_terms(self, actor: Principal, scope: QuoteScope, snapshot: QuoteVersion | None) -> tuple[str, ...]:
        """Every reviewed original this salesperson may choose from now, such as the old price and a proposal."""
        ...

    def pending_review(self, actor: Principal, snapshot: QuoteVersion) -> str | None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class PricingSources:
    """Supplied once by the trusted process that starts the platform."""

    quote_repository: QuoteRepository | None = None
    plan_repository: PlanRepository | None = None
    quotes: QuoteOriginals | None = None
    plans: PlanOriginals | None = None
    assessment_authority: AssessmentAuthority | None = None
    assessment_source: AssessmentSource | None = None
    delivery: QuoteDelivery | None = None
    # (tenant, customer, opportunity, quote, digest) -> the UC-04 application that took this consent.
    application_for: Callable[[str, str, str, str, str], str | None] | None = None
    applications: ApplicationReader | None = None
    cases: CaseReader | None = None
    clock: Callable[[], datetime] = utc_now


class WorldCases:
    """Reads the M10 and M02 modules this runtime already hosts."""

    def __init__(self, world, clock: Callable[[], datetime]):
        self._world, self._clock = world, clock

    def find(self, tenant_id: str, opportunity_id: str) -> PricingCase | None:
        crm = self._world.service("M10", "service")

        def opportunity(state):
            row = state.opportunities.get((tenant_id, opportunity_id))
            if row is None or (row.tenant_id, row.id) != (tenant_id, opportunity_id):
                return None
            if row.status not in OPPORTUNITY_OPEN_STATES:
                return row, "opportunity_terminal"
            # The checks M10 runs before set_next_action. It has no public query for them,
            # and asking its own rules beats copying them.
            now = crm._clock()
            try:
                crm._require_outreach(state, row, now)
            except ConflictError as exc:
                return row, exc.code
            blocked, _ = crm._sales_push_blocked(state, tenant_id, row.customer_id, now)
            return row, "outreach_suppressed" if blocked else None

        found = self._world.modules["M10"].repository.read(opportunity)
        if found is None:
            return None
        row, block = found
        now = self._clock()

        def agreements(state):
            held = [c for c in state.contracts.values() if (c.tenant_id, c.customer_id) == (tenant_id, row.customer_id)]
            services = [s for s in state.contract_services.values() if s.tenant_id == tenant_id]
            return held, services

        held, services = self._world.modules["M02"].repository.read(agreements)
        # Bind the contract in force when the opportunity was opened. A contract that takes
        # effect later, such as the one this quote leads to, must not rebind the quote.
        # Its identity stays readable after it ends. preceding_state says if it can still be sold on.
        before = [c for c in held if c.effective_at and c.effective_at <= row.created_at
                  and (c.terminated_at is None or c.terminated_at > row.created_at)]
        if row.contract_service_id is not None:
            before = [c for c in before if c.id == row.contract_service_id]
        contract = before[0] if len(before) == 1 else None
        code = row.target_service_code
        own = [s for s in services if contract and s.contract_id == contract.id]
        # A new service follows on the contract's only service. With several, only a person can say which one.
        about = [s for s in own if s.service_code == code] or (own if len({s.service_code for s in own}) == 1 else [])
        start, end = min((s.starts_at for s in about), default=None), max((s.ends_at for s in about), default=None)
        state = contract and ("terminated" if contract.termination_due(now) else contract.status)
        if end and contract.termination_effective_at:
            end = min(end, contract.termination_effective_at)
        effective = {c.id for c in held if c.status == "effective" and not c.termination_due(now)}
        return PricingCase(
            tenant_id=tenant_id, opportunity_id=opportunity_id, customer_id=row.customer_id,
            owner_actor_id=UUID(row.owner_actor_id) if row.owner_actor_id else None,
            kind=OPPORTUNITY_KIND_FROM_DB[row.kind], state=OPPORTUNITY_STATE_FROM_DB[row.status], service_code=code,
            named_contract_id=row.contract_service_id, preceding_contract_id=contract.id if contract else None,
            preceding_state=state, preceding_services=frozenset(s.service_code for s in own),
            preceding_service_start=start, preceding_service_end=end if state == "effective" else None,
            # A service that has not started yet is already sold.
            active_services=frozenset(s.service_code for s in services
                                      if s.contract_id in effective and s.ends_at > now),
            contact_block=block,
        )


class WorldApplications:
    """Reads the UC-04 application this runtime already hosts."""

    def __init__(self, world):
        self._world = world

    def progress(self, tenant_id, application_id, *, customer):
        return self._world.service("M02", "subscriptions").progress(tenant_id, application_id, customer=customer)

    def records(self, tenant_id, application_id):
        def terms(row, stored_id, lines):
            return {"application_id": stored_id,
                    **{name: getattr(row, name) for name in ("tenant_id", "customer_id", "package_version_id",
                                                             "preceding_contract_id")},
                    "service_selections": deepcopy(list(lines))}

        def applied(state):
            row = state.applications[tenant_id, application_id]
            return {**terms(row, row.id, row.service_selections), "application_version": row.version}

        selected = self._world.service("M02", "subscriptions").records[tenant_id, application_id]
        return self._world.modules["M01"].repository.read(applied), terms(
            selected, selected.application_id, selected.selections)


def _find(cases: CaseReader, tenant_id: str, opportunity_id: str) -> PricingCase | None:
    case = cases.find(tenant_id, opportunity_id)
    return case if case and (case.tenant_id, case.opportunity_id) == (tenant_id, opportunity_id) else None


class _QuoteAuthority:
    def __init__(self, cases: CaseReader, sources: PricingSources):
        self._cases, self._sources, self._originals = cases, sources, sources.quotes

    def find(self, tenant_id: str, opportunity_id: str) -> PricingCase | None:
        return _find(self._cases, tenant_id, opportunity_id)

    def scope(self, principal, operation, quote_id, opportunity_id):
        case = self.find(str(principal.tenant_id), opportunity_id)
        return self.bind(case, quote_id) if case else None

    def bind(self, case: PricingCase, quote_id: UUID) -> QuoteScope | None:
        """Who and what the quote belongs to. History stays readable, so this never asks if it can be sold."""
        if case.unbound or quote_id != quote_id_for(case.tenant_id, case.opportunity_id):
            return None
        return QuoteScope(case.tenant_id, case.opportunity_id, case.customer_id, case.preceding_contract_id,
                          case.owner_actor_id, preceding_service_end=case.preceding_service_end,
                          cleared_refusals=self._originals.cleared_refusals(case))

    def _current(self, scope: QuoteScope) -> PricingCase:
        case = self.find(scope.tenant_id, scope.opportunity_id)
        if (case is None or case.unbound
                or (case.customer_id, case.preceding_contract_id) != (scope.customer_id, scope.preceding_contract_id)):
            raise ValueError("opportunity unavailable")
        return case

    @staticmethod
    def _check_need(case: PricingCase, terms: FixedTerms) -> None:
        if terms.service_code != case.service_code:
            raise PlanBlocked("terms_mismatch", "service_code")
        if terms.service_code in case.active_services - case.preceding_services:
            raise PlanBlocked("existing_service")  # Another contract holds it. This case names the wrong one.
        if terms.relationship == "next_term" and case.quote_kind != "next_term":
            raise PlanBlocked("terms_mismatch", "relationship")

    def sale_rights(self, scope, terms):
        case = self._current(scope)
        self._check_need(case, terms)
        if case.preceding_state != "effective":
            raise PlanBlocked("contract_not_effective")
        if case.contact_block == "opportunity_terminal":
            raise PlanBlocked("opportunity_terminal")
        return case.contact_block is None, case.active_services

    def plan(self, scope, terms):
        # The gate runs for sales, reviewers and operators. Read as the case, not as one of them.
        reader = Principal(scope.owner_actor_id, UUID(scope.tenant_id), "pricing-host", frozenset(), actor_type="service")
        with self._sources.plan_repository.read(reader, plan_id_for(scope.tenant_id, terms.service_code)) as tx:
            plan = tx.load()
        return plan, self._sources.plans.availability(plan) if plan else None

    def fixed_terms(self, scope, terms_ref):
        original = self._originals.fixed_terms(scope, terms_ref)
        if original is None:
            return None
        if (type(original) is not TermsOriginal or type(original.terms) is not FixedTerms
                or (original.tenant_id, original.customer_id, original.opportunity_id, original.preceding_contract_id)
                != (scope.tenant_id, scope.customer_id, scope.opportunity_id, scope.preceding_contract_id)):
            raise PlatformError(409, "QUOTE_TERMS_MISMATCH")
        try:
            self._check_need(self._current(scope), original.terms)
        except ValueError as exc:
            raise PlatformError(409, "QUOTE_TERMS_MISMATCH") from exc
        return original.terms

    def current_policy(self, scope, terms):
        return self._originals.current_policy(scope, terms)

    def verified_review(self, principal, snapshot, evidence_id):
        review = self._originals.verified_review(principal, snapshot, evidence_id)
        if type(review) is VerifiedReview and review.action == "approve":
            band = self._originals.band(snapshot.tenant_id, snapshot.terms)
            if type(band) is not ApprovalBand or band.authority_ref != review.authority_ref:
                return None
        return review

    def verified_receipt(self, principal, snapshot, approval, evidence_id):
        return self._originals.verified_receipt(principal, snapshot, approval, evidence_id)


class _PlanAuthority:
    def __init__(self, originals: PlanOriginals):
        self._originals = originals
        self.allowed, self.decision, self.availability = originals.allowed, originals.decision, originals.availability

    def content(self, actor, plan_id, ref):
        terms, bases = self._originals.content(actor, plan_id, ref)
        if plan_id_for(str(actor.tenant_id), terms.service_code) != plan_id:
            raise PlatformError(409, "PLAN_SERVICE_MISMATCH")
        return terms, bases


class _AssessmentAuthority:
    """The purpose grant must name the customer and owner that M10 has now."""

    def __init__(self, cases: CaseReader, inner: AssessmentAuthority | None):
        self._cases, self._inner = cases, inner

    def current(self, actor, case_id):
        if self._inner is None:
            raise PlatformError(503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")
        case = _find(self._cases, str(actor.tenant_id), str(case_id))
        grant = self._inner.current(actor, case_id)
        if (case is None or type(grant) is not AssessmentGrant or grant.owner_actor_id != case.owner_actor_id
                or str(grant.ref.customer_id) != case.customer_id):
            return None
        return grant


class _NoAssessmentSource:
    def load(self, ref):
        raise PlatformError(503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")


class PricingHost:
    def __init__(self, sources: PricingSources, authority: _QuoteAuthority, plans: _PlanAuthority,
                 assessments: _AssessmentAuthority, services: PricingServices):
        self._sources, self._authority, self._plans, self._assessments = sources, authority, plans, assessments
        self.services = services

    def deliver(self, tenant_id: UUID) -> None:
        """Hand this tenant's committed sends to the provider. Safe to call again from a new process."""
        if self._sources.delivery is not None:
            self.services.quotes.deliver_pending(tenant_id)

    def quote(self, actor: Principal, case: PricingCase) -> dict:
        if case.unbound:
            return {"blocked": case.unbound}
        quote_id = quote_id_for(case.tenant_id, case.opportunity_id)
        scope = self._authority.bind(case, quote_id)
        view = {"scope": _boundary(actor, case), "quote_id": str(quote_id), "actor_type": "human",
                "allowed_actions": list(dict.fromkeys(a for r in _ACTIONS if r in actor.roles for a in _ACTIONS[r]))}
        if "contract_operator" in actor.roles:
            view["customer_id"] = scope.customer_id
        commands = self.services.quotes
        with self._sources.quote_repository.read(actor, quote_id) as tx:
            quote, maker = tx.load() or (None, case.owner_actor_id)
            if quote and not same_case(quote.snapshot, scope, quote_id):
                # The commands refuse this quote too. Show no document, application or step of the other case.
                return {"blocked": "quote_binding_mismatch"}
            refused = tx.refusals(case.customer_id, case.service_code) - scope.cleared_refusals
            delivery = commands.delivery_state(quote, tx.journal) if quote else None
            clarifications = commands.clarifications(tx, quote) if quote else []
        holds = {}
        status = None
        if quote:
            q = quote.snapshot
            # Read the slow source first, so the status below is never older than what is linked.
            application = commands.application(q) if quote.consented else {}
            policy, now = self._authority.current_policy(scope, q.terms), self._sources.clock()
            status = quote.status(now=now, policy=policy)
            if actor.roles & {"sales", "sales_supervisor"}:
                holds = {name: commands.change_block(quote, name, delivery, application, now)
                         for name in ("revise_quote", "withdraw_quote")}
            view |= {"current": {"quote_id": str(quote_id), "version": quote.version, "etag": f'"{quote.version}"',
                                 "number": q.number, "digest": q.digest}, "status": status,
                     "standing": self._standing(scope, quote, status, delivery, clarifications, application)}
            # A trial stays a trial after the policy is approved. Only a new version can be offered.
            view |= self._limits(actor, scope, q.terms, policy if policy == q.policy else None, now)
            if quote.consented:
                view["contract_impact"] = application.get("contract_impact", "verify_before_action")
                if "application_id" in application:
                    view["application_id"] = application["application_id"]
        if refused and view.get("contract_impact") != "contract_review":
            view["refused"] = True
        if "sales" in actor.roles and actor.actor_id == scope.owner_actor_id:
            if hold := holds.get("revise_quote"):
                view["hold"] = hold
            if quote and quote.review and quote.review.action == "return":
                view["returned"] = {"reason": quote.review.reason, "fields": list(quote.review.fields)}
            view["options"] = [] if hold or refused else self._options(actor, scope, case, quote)
        if work := self._quote_work(actor, quote, maker, status, refused, holds.get("withdraw_quote")):
            view["work"] = work
        return view

    def _limits(self, actor, scope: QuoteScope, terms: FixedTerms, policy: VerifiedPolicy | None, now: datetime) -> dict:
        approved = type(policy) is VerifiedPolicy and policy.active(now)
        band = self._sources.quotes.band(scope.tenant_id, terms)
        shown = actor.roles & {"sales", "sales_supervisor"} and type(band) is ApprovalBand
        return {"policy": "approved" if approved else "pending",
                **({"band": {"approver": band.approver, "exceeds": band.exceeds}} if shown else {})}

    def _standing(self, scope: QuoteScope, quote: Quote, status: str, delivery: str | None,
                  clarifications: list[dict], application: dict) -> dict:
        """What every role may know about this version. No internal reason, band, cost or forecast."""
        terms = quote.snapshot.terms
        selling = application.get("contract_impact") != "contract_review" and status in ("pending_approval", "scheduled", "awaiting_customer", "accepted", "unknown")
        return {
            "document": quote.snapshot.document(), "delivery": delivery,
            "valid_from": terms.valid_from.isoformat(), "valid_until": terms.valid_until.isoformat(),
            "receipts": [{"outcome": r.outcome, "at": r.occurred_at.isoformat()} for r in quote.receipts],
            "customer_reason": next((r.customer_reason for r in reversed(quote.receipts)
                                     if r.outcome == "rejected"), None),
            "blocked": self.services.quotes.sale_block(quote, scope) if selling else None,
            "clarifications": clarifications,
        }

    def _options(self, actor, scope: QuoteScope, case: PricingCase, quote: Quote | None) -> list[dict]:
        """The originals this case may be quoted from. The company filed each one, none comes from a trial."""
        snapshot, options = quote and quote.snapshot, []
        for ref in self._sources.quotes.pending_terms(actor, scope, snapshot):
            try:
                terms = self._authority.fixed_terms(scope, ref)
            except PlatformError as exc:
                log.warning("pricing original refused: %s", exc.code)
                options.append({"kind": case.quote_kind, "refused": "terms_mismatch"})
                continue
            if terms is None:
                continue
            work = {"operation": "revise_quote"} if quote else {
                "operation": "create_quote", "opportunity_id": scope.opportunity_id}
            document = customer_terms(str(quote_id_for(scope.tenant_id, scope.opportunity_id)),
                                      snapshot.number + 1 if snapshot else 1, terms)
            if quote and quote.review and quote.review.action == "return":
                unchanged = [name for name in quote.review.fields
                             if getattr(snapshot.terms, name) == getattr(terms, name)]
                if unchanged or terms == snapshot.terms:
                    options.append({"kind": case.quote_kind, "unchanged": unchanged, "document": document})
                    continue
            options.append({
                "kind": case.quote_kind, "work": {**work, "terms_ref": ref, "document": document},
                "diff": [{"field": name, "before": str(getattr(snapshot.terms, name)), "after": str(value)}
                         for name, value in asdict(terms).items() if getattr(snapshot.terms, name) != value]
                        if snapshot else [],
                **self._limits(actor, scope, terms, self._authority.current_policy(scope, terms), self._sources.clock()),
            })
        return options

    def _quote_work(self, actor, quote: Quote | None, maker: UUID, status: str | None,
                    refused: set[str], hold: str | None) -> dict | None:
        """The one decision or hand-over waiting for a supervisor or an operator."""
        if quote is None:
            return None
        snapshot = quote.snapshot
        if "sales_supervisor" in actor.roles and maker != actor.actor_id:
            ref = self._sources.quotes.pending_review(actor, snapshot)
            review = self._authority.verified_review(actor, snapshot, ref) if ref else None
            if (type(review) is VerifiedReview and review.quote_digest == snapshot.digest
                    and review.actor_id == str(actor.actor_id) and review not in (quote.review, quote.withdrawal)
                    and not (review.action == "approve" and refused)):
                return {"operation": "decide_quote", "digest": snapshot.digest, "evidence_id": ref,
                        "action": review.action, "document": snapshot.document(),
                        **({"reason": review.reason} if review.reason else {}),
                        **({"fields": list(review.fields)} if review.fields else {}),
                        **({"hold": hold} if hold and review.action == "withdraw" else {})}
        if ("contract_operator" in actor.roles and self._sources.delivery is not None and not refused
                and status == "awaiting_customer" and not quote.delivery_requested and not quote.receipts):
            return {"operation": "send_quote", "digest": snapshot.digest, "document": snapshot.document()}
        return None

    def plans(self, actor: Principal, case: PricingCase) -> list[dict]:
        originals, rows = self._sources.plans, []
        for code in dict.fromkeys((case.service_code, *sorted(case.active_services))):
            plan_id = plan_id_for(case.tenant_id, code)
            if originals.allowed(actor, plan_id, "read_service_plan") is not True:
                continue
            with self._sources.plan_repository.read(actor, plan_id) as tx:
                plan = tx.load()
            row = {"scope": _boundary(actor, case), "id": str(plan_id), "service_code": code,
                   "version": plan.version if plan else 0, "summary": "目前沒有待處理的方案原件"}
            rows.append(row | self._plan_work(actor, plan_id, code, plan))
        return rows

    def _plan_work(self, actor, plan_id: UUID, code: str, plan: Plan | None) -> dict:
        originals = self._sources.plans
        operation, ref = originals.pending(actor, plan_id, code, plan) or (None, None)
        latest = plan.releases[-1] if plan else None
        if operation is None:
            if latest is None or latest.submitted_at or latest.snapshot.gaps(self._sources.clock()):
                return {}
            operation = "submit_service_plan"
        if (operation not in PLAN_OPERATIONS or (latest is None and operation != "create_service_plan")
                or originals.allowed(actor, plan_id, operation) is not True
                or (operation in _DECISIONS and "sales_supervisor" not in actor.roles)):
            return {}
        if operation == "submit_service_plan":
            return {"operation": operation, "summary": "內容、成本、容量與契約依據已齊",
                    "target": _target(latest.snapshot.number, latest.snapshot.terms, latest.snapshot.digest)}
        if operation in _DECISIONS:
            evidence = originals.decision(actor, plan, ref)
            if (type(evidence) is not VerifiedDecision or evidence.action not in _DECISIONS[operation]
                    or evidence.actor_id != str(actor.actor_id)):
                return {}
            # The original names one version by digest. That one is acted on, not the newest draft.
            named = next((r.snapshot for r in plan.releases if r.snapshot.digest == evidence.version_digest), None)
            if named is None:
                return {}
            action = {"approve": "核准", "return": "退回", "suspend": "暫停新承接", "resume": "恢復承接"}[evidence.action]
            return {"operation": operation, "reference": ref, "target": _target(named.number, named.terms, named.digest),
                    "summary": action + (" · " + evidence.reason if evidence.reason else "")}
        terms, _ = self._plans.content(actor, plan_id, ref)
        fee = f"{terms.amount} {terms.currency}" if terms.amount and terms.currency else "固定費用待核定"
        number = latest.snapshot.number + (operation == "revise_service_plan") if latest else 1
        return {"operation": operation, "reference": ref, "summary": f"{terms.name} · {terms.offer_version} · {fee}",
                "target": _target(number, terms)}

    def assessment(self, actor: Principal, case: PricingCase) -> dict | None:
        grant = self._assessments.current(actor, UUID(case.opportunity_id))
        if grant is None or grant.principal != actor:
            return {"allowed": False}
        # The commands ask the same question, so a page opened earlier cannot get around it.
        reliance, _ = self.services.assessments.reliance(actor, UUID(case.opportunity_id))
        return {"allowed": True, "case_id": case.opportunity_id, "identity_scope": grant.identity_scope,
                "revision": grant.revision, "save": grant.save_allowed is True,
                "stale": reliance == "changed", "need_only": reliance == "need_only"}


def _target(number: int, terms: PlanTerms, digest: str | None = None) -> dict:
    """The version and conditions one plan step acts on, for the person to confirm."""
    return {"number": number, "digest": digest, "name": terms.name, "offer_version": terms.offer_version,
            "amount": terms.amount, "currency": terms.currency,
            **{name: at.isoformat() if (at := getattr(terms, name)) else None for name in ("effective_from", "valid_until")}}


def _boundary(actor: Principal, case: PricingCase) -> str:
    text = "|".join((case.tenant_id, str(actor.actor_id), ",".join(sorted(actor.roles)), case.opportunity_id,
                     str(case.owner_actor_id)))
    return sha256(text.encode()).hexdigest()[:32]


def _workspace_router(authenticator, cases: CaseReader | None, host: PricingHost | None) -> APIRouter:
    router = APIRouter(prefix="/pricing/workspaces", tags=["M02"])

    def view(actor: Principal, opportunity_id: str) -> dict:
        case = _find(cases, str(actor.tenant_id), opportunity_id)
        sales_only = actor.roles.isdisjoint({"sales_supervisor", "contract_operator"})
        if case is None or (sales_only and case.owner_actor_id != actor.actor_id):
            raise PlatformError(404, "PRICING_CASE_NOT_FOUND")
        body = {
            "opportunity_id": case.opportunity_id,
            "case": {
                "kind": case.kind, "state": case.state, "service_code": case.service_code,
                "contact_block": case.contact_block, "active_services": sorted(case.active_services),
                "preceding_contract": {
                    "id": case.preceding_contract_id, "state": case.preceding_state,
                    "service_start": case.preceding_service_start.isoformat() if case.preceding_service_start else None,
                    "service_end": case.preceding_service_end.isoformat() if case.preceding_service_end else None,
                } if case.preceding_contract_id else None,
                "quote_kind": case.quote_kind,
            },
            "plans": None, "assessment": None, "quote": None, "unavailable": [],
        }
        if case.owner_actor_id != actor.actor_id and "sales" in actor.roles:
            actor = replace(actor, roles=actor.roles - {"sales"})
        internal = not actor.roles.isdisjoint({"sales", "sales_supervisor"})
        for name in ("plans", "assessment", "quote") if internal else ("quote",):
            try:
                if host is None:
                    raise PlatformError(503, "PRICING_SOURCES_UNAVAILABLE")
                body[name] = getattr(host, name)(actor, case)
            except Exception as exc:  # One failed source must not hide the others or leak its details.
                log.warning("pricing %s unavailable: %s", name, type(exc).__name__)
                body["unavailable"].append(name)
        return body

    @router.get("/{opportunity_id}", operation_id="read_pricing_workspace")
    async def read(request: Request, opportunity_id: str):
        if len(request.headers.getlist("authorization")) != 1:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        identity = PlatformRequest(request.method, request.url.path, dict(request.headers))
        actor = await run_in_threadpool(authenticator.authenticate, identity)
        if not actor.enabled or actor.actor_type != "human" or actor.roles.isdisjoint(_ACTIONS):
            raise PlatformError(403, "PRICING_ACCESS_DENIED")
        try:
            valid = str(UUID(opportunity_id)) == opportunity_id
        except ValueError:
            valid = False
        if not valid or request.query_params or await request.body():
            raise PlatformError(422, "INVALID_PRICING_REFERENCE")
        if cases is None:
            raise PlatformError(503, "PRICING_CASE_UNAVAILABLE")
        return JSONResponse(await run_in_threadpool(view, actor, opportunity_id), headers={"Cache-Control": "no-store"})

    return router


def install_pricing(runtime: PlatformRuntime, sources: PricingSources | None = None) -> PricingHost | None:
    """Call after module discovery and before create_app reads runtime.routers.

    Without company sources the routes exist and answer 503, and the workspace
    still shows the original opportunity and contract. Routes a trusted host
    composed earlier are kept.
    """
    if hasattr(runtime, "_pricing_router") or any(
            str(getattr(router, "prefix", "")).startswith("/pricing/") for router in runtime.routers):
        return getattr(runtime, "_pricing_host", None)
    sources = sources or PricingSources()
    world = existing_world(runtime)
    cases = sources.cases or (WorldCases(world, sources.clock)
                              if world is not None and {"M02", "M10"} <= world.modules.keys() else None)
    auth = runtime.authenticator
    if cases is None or None in (sources.quote_repository, sources.plan_repository, sources.quotes, sources.plans):
        for router in (create_quote_router(auth, None), create_assessment_router(auth, None),
                       _workspace_router(auth, cases, None)):
            runtime.include_router(router)
        return None

    def unbound(*_):
        raise PlatformError(503, "QUOTE_APPLICATION_UNAVAILABLE")

    applications = sources.applications or (
        WorldApplications(world) if world is not None and {"M01", "M02"} <= world.modules.keys() else None)
    # Without either source the application is reported as unknown. It never reads as "no application yet".
    linked = sources.application_for if applications else None
    authority, plans = _QuoteAuthority(cases, sources), _PlanAuthority(sources.plans)
    assessments = _AssessmentAuthority(cases, sources.assessment_authority)
    services = compose_pricing(
        runtime, quote_authority=authority, quote_repository=sources.quote_repository, assessment_authority=assessments,
        assessment_source=sources.assessment_source or _NoAssessmentSource(),
        plan_repository=sources.plan_repository, plan_authority=plans, clock=sources.clock,
        application_progress=subscription_progress(linked or unbound, applications),
        delivery=sources.delivery,
    )
    host = PricingHost(sources, authority, plans, assessments, services)
    runtime.include_router(_workspace_router(auth, cases, host))
    runtime._pricing_host = host
    if world is not None:
        world.add_worker("M02.pricing_delivery", lambda: host.deliver(UUID(world.tenant_id)))
    return host
