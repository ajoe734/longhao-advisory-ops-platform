"""UC-13 platform host. One call mounts S13.1 to S13.3 on the running platform.

Case, customer, contract and contact rules come from M10 and M02 on every request.
Company policy, plan and quote originals, decisions, capacity and delivery belong to
sources outside this repository. A missing one refuses its own steps, with no
synthetic fallback and nothing taken from the browser.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import logging
from hashlib import sha256
from types import SimpleNamespace
from typing import Protocol
from uuid import UUID, uuid5

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from longhao_platform.app import PlatformRuntime
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import CommandResult, PlatformError, Principal, Request as PlatformRequest, utc_now
from modules.crm.domain import (
    OPPORTUNITY_KIND_FROM_DB, OPPORTUNITY_OPEN_STATES, OPPORTUNITY_STATE_FROM_DB, ConflictError,
)

from .assessment_http import create_assessment_router
from .assessment_service import AssessmentAuthority, AssessmentGrant, AssessmentSource
from .commands import QuoteScope
from .composition import PricingServices, compose_pricing, subscription_progress
from .http import create_quote_router
from .plan_repository import PLAN_OPERATIONS, PlanRepository, _DECISIONS
from .plans import Plan, PlanTerms, VerifiedAvailability, VerifiedBasis, VerifiedDecision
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
    preceding_contract_id: str | None
    preceding_state: str | None
    preceding_service_end: datetime | None
    active_services: frozenset[str]
    contact_block: str | None


class CaseReader(Protocol):
    def find(self, tenant_id: str, opportunity_id: str) -> PricingCase | None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalBand:
    """Who may approve this amount under the company policy. exceeds marks a higher authority."""

    authority_ref: str
    approver: str
    exceeds: bool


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
    def fixed_terms(self, scope: QuoteScope, ref: str) -> FixedTerms | None: ...

    def current_policy(self, scope: QuoteScope, terms: FixedTerms) -> VerifiedPolicy | None: ...

    def band(self, tenant_id: str, terms: FixedTerms) -> ApprovalBand | None: ...

    def verified_review(self, actor: Principal, snapshot: QuoteVersion, ref: str) -> VerifiedReview | None: ...

    def verified_receipt(self, actor: Principal, snapshot: QuoteVersion, approval: VerifiedReview,
                         ref: str) -> VerifiedReceipt | None: ...

    def cleared_refusals(self, case: PricingCase) -> frozenset[str]:
        """Refusals the company verified as reopened by a new customer request."""
        ...

    def pending_terms(self, actor: Principal, scope: QuoteScope, snapshot: QuoteVersion | None) -> str | None: ...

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
    delivery: object | None = None
    # (tenant, customer, opportunity, quote, digest) -> the UC-04 application that took this consent.
    application_for: Callable[[str, str, str, str, str], str | None] | None = None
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
            if row is None:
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
        before = [c for c in held if c.effective_at and c.effective_at <= row.created_at
                  and (c.terminated_at is None or c.terminated_at > row.created_at)]
        named = [c for c in before if c.id == row.contract_service_id]
        contract = next(iter(named or before)) if len(named or before) == 1 else None
        live = contract is not None and contract.status == "effective"
        ends = [s.ends_at for s in services if live and s.contract_id == contract.id]
        effective = {c.id for c in held if c.status == "effective"}
        return PricingCase(
            tenant_id=tenant_id, opportunity_id=opportunity_id, customer_id=row.customer_id,
            owner_actor_id=UUID(row.owner_actor_id) if row.owner_actor_id else None,
            kind=OPPORTUNITY_KIND_FROM_DB[row.kind], state=OPPORTUNITY_STATE_FROM_DB[row.status], service_code=row.target_service_code,
            preceding_contract_id=contract.id if contract else None,
            preceding_state=contract.status if contract else None,
            preceding_service_end=max(ends, default=None),
            active_services=frozenset(s.service_code for s in services
                                      if s.contract_id in effective and s.ends_at > now),
            contact_block=block,
        )


class _QuoteAuthority:
    def __init__(self, cases: CaseReader, sources: PricingSources):
        self._cases, self._sources, self._originals = cases, sources, sources.quotes

    def scope(self, principal, operation, quote_id, opportunity_id):
        case = self._cases.find(str(principal.tenant_id), opportunity_id)
        return self.bind(case, quote_id) if case else None

    def bind(self, case: PricingCase, quote_id: UUID) -> QuoteScope | None:
        if (case.owner_actor_id is None or case.preceding_contract_id is None
                or quote_id != quote_id_for(case.tenant_id, case.opportunity_id)):
            return None
        return QuoteScope(case.tenant_id, case.opportunity_id, case.customer_id, case.preceding_contract_id,
                          case.owner_actor_id, preceding_service_end=case.preceding_service_end,
                          cleared_refusals=self._originals.cleared_refusals(case))

    def sale_rights(self, scope, terms):
        case = self._cases.find(scope.tenant_id, scope.opportunity_id)
        if case is None:
            raise ValueError("opportunity unavailable")
        return case.contact_block is None, case.active_services

    def plan(self, scope, terms):
        # The gate runs for sales, reviewers and operators. Read as the case, not as one of them.
        reader = Principal(scope.owner_actor_id, UUID(scope.tenant_id), "pricing-host", frozenset(), actor_type="service")
        with self._sources.plan_repository.read(reader, plan_id_for(scope.tenant_id, terms.service_code)) as tx:
            plan = tx.load()
        return plan, self._sources.plans.availability(plan) if plan else None

    def fixed_terms(self, scope, terms_ref):
        return self._originals.fixed_terms(scope, terms_ref)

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
        case = self._cases.find(str(actor.tenant_id), str(case_id))
        grant = self._inner.current(actor, case_id)
        if (case is None or type(grant) is not AssessmentGrant or grant.owner_actor_id != case.owner_actor_id
                or str(grant.ref.customer_id) != case.customer_id):
            return None
        return grant


class _NoAssessmentSource:
    def load(self, ref):
        raise PlatformError(503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")


class _SendQueue:
    """Remembers committed send requests until the provider confirms them."""

    def __init__(self, inner: QuoteRepository):
        self._inner, self.sent = inner, {}
        self.read = inner.read

    def write(self, principal, quote_id, apply):
        result = self._inner.write(principal, quote_id, apply)
        if (isinstance(result, CommandResult) and not result.replayed
                and result.response.get("status") == "delivery_requested"):
            self.sent[quote_id] = (principal, result.version)
        return result


class PricingHost:
    def __init__(self, cases: CaseReader, sources: PricingSources, authority: _QuoteAuthority,
                 plans: _PlanAuthority, assessments: _AssessmentAuthority, queue: _SendQueue, services: PricingServices):
        self._cases, self._sources, self._authority = cases, sources, authority
        self._plans, self._assessments, self._queue = plans, assessments, queue
        self.services = services

    def deliver(self) -> None:
        """Hand committed sends to the provider. The journal turns every repeat into a lookup."""
        for quote_id, (actor, version) in list(self._queue.sent.items()):
            try:
                with self._queue.read(actor, quote_id) as tx:
                    superseded = tx.load()[0].version != version
                outcome = None if superseded else self.services.quotes.delivery_request(actor, quote_id, version)
            except Exception as exc:  # The result stays unknown. The next run looks up the original.
                log.warning("quote delivery unresolved: %s", type(exc).__name__)
                continue
            if superseded or outcome not in (None, "unknown"):
                self._queue.sent.pop(quote_id, None)

    def quote(self, actor: Principal, case: PricingCase) -> dict:
        quote_id = quote_id_for(case.tenant_id, case.opportunity_id)
        view = {"scope": _boundary(actor, case), "quote_id": str(quote_id), "actor_type": "human",
                "allowed_actions": list(dict.fromkeys(a for r in _ACTIONS if r in actor.roles for a in _ACTIONS[r]))}
        scope = self._authority.bind(case, quote_id)
        if scope is None:
            return {"blocked": "preceding_contract_unconfirmed"}
        with self._queue.read(actor, quote_id) as tx:
            row = tx.load()
            quote, maker = row or (None, case.owner_actor_id)
            service = quote.snapshot.terms.service_code if quote else case.service_code
            refused = tx.other_refusals(case.customer_id, service, maker) - scope.cleared_refusals
        now = self._sources.clock()
        status = None
        if quote:
            q = quote.snapshot
            status = quote.status(now=now, policy=self._authority.current_policy(scope, q.terms))
            view["current"] = {"quote_id": str(quote_id), "version": quote.version, "etag": f'"{quote.version}"',
                               "number": q.number, "digest": q.digest}
            view["status"] = status
        work, terms = self._quote_work(actor, scope, quote, maker, status)
        if work:
            view["work"] = work
        if terms := terms or (quote and quote.snapshot.terms):
            policy = self._authority.current_policy(scope, terms)
            # A trial stays a trial after the policy is approved. Only a new version can be offered.
            trial = status in ("internal_simulation", "policy_unavailable") and (work or {}).get("operation") != "revise_quote"
            view["policy"] = "approved" if type(policy) is VerifiedPolicy and policy.active(now) and not trial else "pending"
            band = self._sources.quotes.band(case.tenant_id, terms)
            if "contract_operator" not in actor.roles and type(band) is ApprovalBand:
                view["band"] = {"approver": band.approver, "exceeds": band.exceeds}
        if refused:
            view["refused"] = True
        if status == "accepted" and self._sources.application_for:
            q = quote.snapshot
            view["application_id"] = self._sources.application_for(
                q.tenant_id, q.customer_id, q.opportunity_id, q.quote_id, q.digest)
        return view

    def _quote_work(self, actor, scope: QuoteScope, quote: Quote | None, maker: UUID,
                    status: str | None) -> tuple[dict | None, FixedTerms | None]:
        originals, snapshot = self._sources.quotes, quote and quote.snapshot
        if quote and "sales_supervisor" in actor.roles and maker != actor.actor_id:
            ref = originals.pending_review(actor, snapshot)
            review = self._authority.verified_review(actor, snapshot, ref) if ref else None
            if (type(review) is VerifiedReview and review.quote_digest == snapshot.digest
                    and review.actor_id == str(actor.actor_id) and review not in (quote.review, quote.withdrawal)):
                return {"operation": "decide_quote", "digest": snapshot.digest, "evidence_id": ref,
                        "action": review.action, "document": snapshot.document(),
                        **({"reason": review.reason} if review.reason else {})}, None
        if "sales" in actor.roles and actor.actor_id == scope.owner_actor_id:
            ref = originals.pending_terms(actor, scope, snapshot)
            terms = originals.fixed_terms(scope, ref) if ref else None
            if type(terms) is FixedTerms:
                number = snapshot.number + 1 if snapshot else 1
                document = customer_terms(str(quote_id_for(scope.tenant_id, scope.opportunity_id)), number, terms)
                return ({"operation": "revise_quote"} if quote else
                        {"operation": "create_quote", "opportunity_id": scope.opportunity_id}
                        ) | {"terms_ref": ref, "document": document}, terms
        if (quote and "contract_operator" in actor.roles and self._sources.delivery is not None
                and status == "awaiting_customer" and not quote.delivery_requested and not quote.receipts):
            return {"operation": "send_quote", "digest": snapshot.digest, "document": snapshot.document()}, None
        return None, None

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
        if operation is None:
            latest = plan.releases[-1] if plan else None
            if latest is None or latest.submitted_at or latest.snapshot.gaps(self._sources.clock()):
                return {}
            operation = "submit_service_plan"
        if (operation not in PLAN_OPERATIONS or originals.allowed(actor, plan_id, operation) is not True
                or (operation in _DECISIONS and "sales_supervisor" not in actor.roles)):
            return {}
        if operation == "submit_service_plan":
            return {"operation": operation, "summary": "內容、成本、容量與契約依據已齊"}
        if operation in _DECISIONS:
            evidence = originals.decision(actor, plan, ref)
            if (type(evidence) is not VerifiedDecision or evidence.action not in _DECISIONS[operation]
                    or evidence.actor_id != str(actor.actor_id)):
                return {}
            action = {"approve": "核准", "return": "退回", "suspend": "暫停新承接", "resume": "恢復承接"}[evidence.action]
            return {"operation": operation, "reference": ref,
                    "summary": action + (" · " + evidence.reason if evidence.reason else "")}
        terms, _ = self._plans.content(actor, plan_id, ref)
        fee = f"{terms.amount} {terms.currency}" if terms.amount and terms.currency else "固定費用待核定"
        return {"operation": operation, "reference": ref, "summary": f"{terms.name} · {terms.offer_version} · {fee}"}

    def assessment(self, actor: Principal, case: PricingCase) -> dict | None:
        grant = self._assessments.current(actor, UUID(case.opportunity_id))
        if grant is None or grant.principal != actor:
            return {"allowed": False}
        return {"allowed": True, "case_id": case.opportunity_id, "identity_scope": grant.identity_scope,
                "revision": grant.revision, "save": grant.save_allowed is True}


def _boundary(actor: Principal, case: PricingCase) -> str:
    text = "|".join((case.tenant_id, str(actor.actor_id), ",".join(sorted(actor.roles)), case.opportunity_id,
                     str(case.owner_actor_id)))
    return sha256(text.encode()).hexdigest()[:32]


def _workspace_router(authenticator, cases: CaseReader | None, host: PricingHost | None) -> APIRouter:
    router = APIRouter(prefix="/pricing/workspaces", tags=["M02"])

    def view(actor: Principal, opportunity_id: str) -> dict:
        case = cases.find(str(actor.tenant_id), opportunity_id)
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
                    "service_end": case.preceding_service_end.isoformat() if case.preceding_service_end else None,
                } if case.preceding_contract_id else None,
            },
            "plans": None, "assessment": None, "quote": None, "unavailable": [],
        }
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

    def progress(*args, **options):
        return world.service("M02", "subscriptions").progress(*args, **options)

    def unbound(*_):
        raise PlatformError(503, "QUOTE_APPLICATION_UNAVAILABLE")

    authority, plans = _QuoteAuthority(cases, sources), _PlanAuthority(sources.plans)
    assessments, queue = _AssessmentAuthority(cases, sources.assessment_authority), _SendQueue(sources.quote_repository)
    services = compose_pricing(
        runtime, quote_authority=authority, quote_repository=queue, assessment_authority=assessments,
        assessment_source=sources.assessment_source or _NoAssessmentSource(),
        plan_repository=sources.plan_repository, plan_authority=plans, clock=sources.clock,
        application_progress=subscription_progress(sources.application_for or unbound,
                                                   SimpleNamespace(progress=progress)),
        delivery=sources.delivery,
    )
    host = PricingHost(cases, sources, authority, plans, assessments, queue, services)
    runtime.include_router(_workspace_router(auth, cases, host))
    runtime._pricing_host = host
    if world is not None:
        world.add_worker("M02.pricing_delivery", host.deliver)
    return host
