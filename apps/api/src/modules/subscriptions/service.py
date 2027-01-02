"""UC04/13 composition for fixed terms and the existing M01/M02 application."""
from __future__ import annotations

from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import re
from threading import RLock
from typing import Protocol
from uuid import UUID

from longhao_platform.types import PlatformError, Principal, utc_now
from modules.contracts_entitlements.domain import ActorContext as ContractActor
from modules.contracts_entitlements.domain import ConflictError, Contract, ContractService, canonical_hash, wire_time
from modules.customer_identity_application.domain import ActorContext
from modules.matching.domain import Inputs
from modules.matching.rules import evaluate

from .checkpoint import Checkpoint


@dataclass(frozen=True)
class Plan:
    id: str
    title: str
    scope: str
    service_code: str
    amount: str
    interval: str
    capacity: int
    capability: str | None = None
    shared_model_ref: str | None = None

    def selection(self) -> dict:
        return {
            "service_code": self.service_code, "offer_version": f"ux4-fixed-{self.id}-1", "quantity": 1,
            "billing_interval": self.interval, "quoted_price": {"amount": self.amount, "currency": "TWD"},
            "tax_mapping_version": "tax-2026",
        }


# Explicit demo offer terms. Company v25 product scope and price approval remain TBD.
PLANS = {
    row.id: row for row in (
        Plan("model_signal", "模型訊號訂閱", "按所選合資格模型提供訊號", "model_signal_subscription",
             "1200.00", "month", 10, "model_signal_subscription"),
        Plan("standard_member", "標準會員", "共用模型訊號與標準會員服務", "RESEARCH_ACCESS",
             "36000.00", "year", 1, shared_model_ref="synthetic-shared-model"),
        Plan("dedicated_member", "親帶會員", "依契約建立會員專屬組合", "dedicated_member_portfolio",
             "72000.00", "year", 1, "dedicated_member_portfolio"),
    )
}
# Synthetic polling plan for an unknown activation. The formal interval remains TBD.
RECHECK_INTERVAL = timedelta(minutes=15)
SETTLED_REFUND_STATES = frozenset({"confirmed", "accounting_adjusted", "rejected"})
# Every blocker belongs to one work view, so no open case is left without someone to act next.
WORK_VIEWS = {
    "customer_signature": "customer", "correction": "customer", "signature_result": "external", "payment": "external", "refund": "external",
    "kyc": "review", "suitability": "review", "business_clearance": "review", "entitlement": "review",
    "company_acceptance": "company", "service_start": "upcoming", "activation": "technical", "website": "technical", None: "settled",
}


RESTRICTED_CODES = {plan.capability for plan in PLANS.values() if plan.capability}
# How the accepted quote relates to the current contract, as the M01 intent.
QUOTE_INTENTS = {"next_term": "renewal", "replace": "upgrade", "parallel": "new"}


def one_charge(terms) -> bool:
    """A contract service has one amount for its whole window, so the quoted window has to be one billing period."""
    months = {"month": 1, "year": 12}.get(terms.billing_interval)
    if months is None:
        return True
    start, end = terms.service_start, terms.service_end
    return (end.year - start.year) * 12 + end.month - start.month == months and (
        end.day == start.day or (end.day < start.day and (end + timedelta(days=1)).day == 1))


class QuotePort(Protocol):
    """UC-13 quotes, read from their own records. Every read checks the case and its owner again."""

    def get(self, principal: Principal, quote_id: UUID): ...

    def accepted_for_application(self, principal: Principal, quote_id: UUID, *, expected_version: int): ...


class MatchingPort(Protocol):
    def subscription_input(self, tenant_id: str, customer_id: str, handoff_id: str) -> dict | None: ...


@dataclass(frozen=True)
class Selection:
    tenant_id: str
    customer_id: str
    application_id: str
    plan_id: str
    package_version_id: str
    selections: tuple[dict, ...]
    portfolios: tuple[dict, ...]
    handoff_id: str | None
    evaluation_version: int | None
    preceding_contract_id: str | None
    # The one accepted quote these terms come from. None means the public fixed plan.
    quote: dict | None = None

    @property
    def total(self) -> Decimal:
        return sum((Decimal(row["quoted_price"]["amount"]) * row["quantity"] for row in self.selections), Decimal(0))

    @property
    def currency(self) -> str:
        return self.selections[0]["quoted_price"]["currency"]


# Sorted entitlement IDs identify one activation period within an application.
ActivationKey = tuple[str, str, tuple[str, ...]]


def activation_retry_digest(application_id: str, reason: str, event_ref: str | None) -> str:
    return canonical_hash({"application_id": application_id, "reason_code": reason, "event_ref": event_ref})


@dataclass(frozen=True)
class ActivationSnapshot:
    """A future termination can shorten rights without changing the event key."""
    contract: Contract | None
    active: tuple[str, ...]
    right_versions: tuple[tuple[str, int], ...]


def activation_ref(application_id: str, entitlement_ids: tuple[str, ...]) -> str:
    return f"legendflow-activation:{application_id}:{canonical_hash(entitlement_ids)}"


class SyntheticLegendFlow:
    """Idempotent fake. An unknown send can later be found by its original key."""

    def __init__(self) -> None:
        self.receipts: dict[ActivationKey, dict] = {}
        self.submissions: list[ActivationKey] = []
        self.not_executed: dict[ActivationKey, str] = {}
        self.mode = "acknowledged"

    def lookup(self, tenant_id: str, application_id: str, entitlement_ids: tuple[str, ...] | None = None) -> dict | None:
        if entitlement_ids is None:
            # Older single-period delivery fixtures have no period argument. Never guess across periods.
            keys = {k for k in (*self.receipts, *self.submissions) if k[:2] == (tenant_id, application_id)}
            return self.receipts.get(keys.pop()) if len(keys) == 1 else None
        return self.receipts.get((tenant_id, application_id, entitlement_ids))

    def not_executed_ref(self, tenant_id: str, application_id: str, entitlement_ids: tuple[str, ...]) -> str | None:
        """A missing receipt alone is never evidence of non-execution."""
        return self.not_executed.get((tenant_id, application_id, entitlement_ids))

    def submit(self, tenant_id: str, application_id: str, entitlement_ids: tuple[str, ...],
               portfolio_refs: tuple[str, ...]) -> dict | None:
        key = (tenant_id, application_id, entitlement_ids)
        if key not in self.submissions or self.not_executed.pop(key, None):
            if key not in self.submissions:
                self.submissions.append(key)
            if self.mode == "acknowledged":
                self.acknowledge(tenant_id, application_id, entitlement_ids, portfolio_refs)
        return self.lookup(*key)

    def acknowledge(self, tenant_id: str, application_id: str, entitlement_ids: tuple[str, ...],
                    portfolio_refs: tuple[str, ...]) -> None:
        self.receipts.setdefault((tenant_id, application_id, entitlement_ids), {
            "application_id": application_id, "receipt_ref": f"synthetic-legendflow:{application_id}:{canonical_hash(entitlement_ids)}",
            "entitlement_ids": list(entitlement_ids), "portfolio_refs": list(portfolio_refs), "received_at": wire_time(utc_now()), "adapter": "synthetic",
        })


class Subscriptions:
    def __init__(self, world, runtime, legendflow: SyntheticLegendFlow, *, checkpoint_path: str | None = None) -> None:
        self.world = world
        self.runtime = runtime
        self.legendflow = legendflow
        self.matching: MatchingPort | None = None
        self.quotes: QuotePort | None = None
        self.records: dict[tuple[str, str], Selection] = {}
        # What the customer chose before each revision, oldest first.
        self.replaced: dict[tuple[str, str], tuple[Selection, ...]] = {}
        self.requests: dict[tuple[str, str, str, str], tuple[tuple, str]] = {}
        self.handoffs: dict[tuple[str, str, str], str] = {}
        self.activations: dict[ActivationKey, dict] = {}
        # Current row for publication/analytics readers, referencing the same period record.
        self.sync: dict[tuple[str, str], dict] = {}
        self.sync_retries: dict[tuple[str, str, str], tuple[ActivationKey, str | None]] = {}
        self.consumed_non_execution: set[tuple[str, str, str]] = set()
        self._lock = RLock()
        self._checkpoint = Checkpoint(checkpoint_path, world.tenant_id, self) if checkpoint_path else None

    def _transaction(self):
        return self._checkpoint.transaction(self) if self._checkpoint else nullcontext()

    def _reserve_send(self):
        if self._checkpoint:
            self._checkpoint.save(self)

    def _read(self, module: str, read):
        binding = self.world.modules.get(module)
        return binding.repository.read(read) if binding else None

    def _permits(self, tenant: str, plan: Plan, permission: str) -> bool:
        if plan.capability is None:
            return True
        gate = getattr(self.runtime, "service_capabilities", None)
        try:
            return gate is not None and gate.permits(tenant, plan.capability, permission) is True
        except Exception:
            return False

    def package(self, tenant: str, plan: Plan, identifier: str | None = None):
        now = utc_now()
        def find(state):
            eligible = [row for (owner, _), row in state.packages.items()
                        if owner == tenant and row.state == "approved" and plan.service_code in row.service_codes
                        and row.effective_from <= now and (identifier is None or row.id == identifier)]
            return max(eligible, key=lambda row: (row.effective_from, row.created_at, row.id), default=None)
        return self._read("M02", find)

    def catalog(self, tenant: str, *, staff: bool) -> dict:
        items = []
        for plan in PLANS.values():
            visible = self._permits(tenant, plan, "customer_display")
            enabled = self._permits(tenant, plan, "service_activation")
            package = self.package(tenant, plan) if visible or staff else None
            items.append({
                "plan_id": plan.id, "title": plan.title if visible or staff else None,
                "service_scope": plan.scope if visible or staff else None, "fixed_price": plan.selection()["quoted_price"] if visible or staff else None,
                "billing_interval": plan.interval if visible or staff else None, "capacity": plan.capacity if visible or staff else None,
                "package_version_id": package.id if package else None, "shared_model_ref": plan.shared_model_ref if visible else None,
                "policy_status": "TBD", "pricing_mode": "fixed", "simulation": True,
                "customer_display_allowed": visible, "service_activation_allowed": enabled,
                "available": visible and enabled and package is not None,
            })
        return {"items": items}

    def _terms(self, tenant: str, customer: str, plan: Plan, handoff: str | None):
        if not self._permits(tenant, plan, "customer_display") or not self._permits(tenant, plan, "service_activation"):
            raise PlatformError(409, "company_capability_not_approved", "此服務尚未獲得對客顯示與啟用核定。")
        if plan.id != "model_signal":
            if handoff:
                raise PlatformError(422, "unexpected_match_handoff", "該方案不使用模型匹配交接。")
            package = self.package(tenant, plan)
            if package is None:
                raise PlatformError(409, "subscription_package_unavailable", "無可用的核准契約包。")
            return package.id, (plan.selection(),), (), None

        if handoff is None:
            raise PlatformError(422, "match_handoff_required", "請先在模型匹配畫面確認一個或多個模型。")
        matching = self.matching or self.world.service("M03", "matching")
        match = matching.subscription_input(tenant, customer, handoff) if matching else None
        if not match or match["handoff_id"] != handoff or match["customer_id"] != customer:
            raise PlatformError(409, "match_handoff_unavailable", "模型選擇已變更、失效或尚未同步。")
        portfolios, selections = match["portfolios"], match["service_selections"]
        refs = {row["portfolio_ref"] for row in portfolios}
        if not (1 <= len(refs) == len(portfolios) == len(selections) <= plan.capacity
                and self.package(tenant, plan, match["package_version_id"])):
            raise PlatformError(409, "match_terms_unavailable", "模型容量或契約包與目前核准方案不符。")
        fixed = plan.selection()
        for model, selection in zip(portfolios, selections, strict=True):
            if (selection["offer_version"] != model["offer_version"]
                    or any(selection.get(field) != fixed[field] for field in ("service_code", "quantity", "billing_interval", "tax_mapping_version"))
                    or selection["quoted_price"]["currency"] != fixed["quoted_price"]["currency"]
                    or Decimal(selection["quoted_price"]["amount"]) != Decimal(plan.amount)):
                raise PlatformError(409, "match_terms_unavailable", "模型交接的固定方案版本或價格不一致。")
        return match["package_version_id"], tuple(selections), tuple(portfolios), match["evaluation_version"]

    @staticmethod
    def _quote_reader(tenant: str, actor: str) -> Principal:
        # The quote module checks the case itself. This identity only says for whom and for which tenant.
        return Principal(UUID(actor), UUID(tenant), "subscription-quote", frozenset({"contract_operator", "sales_supervisor"}))

    def _accepted_quote(self, tenant: str, customer: str, actor: str, plan: Plan, preceding: str | None,
                        handoff: str | None, reference: tuple[str, int]):
        """The company-approved version this customer accepted. The request names it and never its price."""
        quote_id, number = reference
        if self.quotes is None:
            raise PlatformError(503, "accepted_quote_unavailable", "目前無法查證報價，請稍後再試。", retryable=True)
        reader = self._quote_reader(tenant, actor)
        try:
            current = self.quotes.get(reader, UUID(quote_id))
            if current.snapshot.customer_id != customer:
                raise PlatformError(404, "QUOTE_NOT_FOUND")
            # The customer knows the version printed on the document, not the record version behind it.
            accepted = self.quotes.accepted_for_application(reader, UUID(quote_id), expected_version=current.version)
        except PlatformError as error:
            if error.status == 404:
                raise PlatformError(404, "accepted_quote_not_found", "找不到這份報價。") from error
            if error.status >= 500:
                raise PlatformError(503, "accepted_quote_unavailable", "目前無法查證報價，請稍後再試。", retryable=True) from error
            # Why the company cannot take it now stays inside. The customer is told who to ask.
            raise PlatformError(409, "accepted_quote_not_open", "此報價目前無法接續申辦，請與服務人員確認。") from error
        if accepted is None or accepted.snapshot.number != number:
            raise PlatformError(409, "accepted_quote_not_open", "此報價目前無法接續申辦，請與服務人員確認。")
        snapshot, terms = accepted.snapshot, accepted.snapshot.terms
        if handoff or plan.id == "model_signal":
            # M03 prices each model itself, so a quoted amount could not pass its review.
            raise PlatformError(409, "quoted_plan_unsupported", "模型訊號方案依模型匹配計價，目前不能以個別報價申辦。")
        if terms.service_code != plan.service_code or snapshot.preceding_contract_id != preceding:
            raise PlatformError(409, "accepted_quote_mismatch", "申辦的方案或原契約與已同意的報價不同。")
        if not one_charge(terms):
            raise PlatformError(409, "quoted_period_unsupported", "報價期間與計費週期不同，尚無法建立一致的契約，請與服務人員確認。")
        if not self._permits(tenant, plan, "customer_display") or not self._permits(tenant, plan, "service_activation"):
            raise PlatformError(409, "company_capability_not_approved", "此服務尚未獲得對客顯示與啟用核定。")
        if self.package(tenant, plan, terms.package_version_id) is None:
            raise PlatformError(409, "subscription_package_unavailable", "無可用的核准契約包。")
        selection = {
            "service_code": terms.service_code, "offer_version": terms.offer_version, "quantity": 1,
            "billing_interval": terms.billing_interval, "quoted_price": {"amount": terms.amount, "currency": terms.currency},
            "tax_mapping_version": terms.tax_mapping_version,
        }
        bound = {"id": snapshot.quote_id, "number": snapshot.number, "digest": snapshot.digest,
                 "opportunity_id": snapshot.opportunity_id, "consent_id": accepted.consent.evidence_id,
                 "relationship": terms.relationship, "service_start": terms.service_start.isoformat(),
                 "service_end": terms.service_end.isoformat()}
        return terms.package_version_id, (selection,), bound

    def _quote_holds(self, record: Selection) -> bool:
        """The consent still stands. It may expire once the case is open, but not be withdrawn or replaced."""
        if record.quote is None:
            return True
        if self.quotes is None:
            return False
        try:
            current = self.quotes.get(self._quote_reader(record.tenant_id, record.customer_id), UUID(record.quote["id"]))
        except PlatformError:
            return False
        return (current.snapshot.digest == record.quote["digest"] and current.consented and current.withdrawal is None
                and all(row.outcome != "rejected" for row in current.receipts))

    def application_for(self, tenant: str, customer: str, opportunity: str, quote_id: str, digest: str) -> str | None:
        """The application that took this exact consent. S13.3 only links to this one."""
        return next((app_id for (owner, app_id), row in tuple(self._reader().records.items())
                     if owner == tenant and row.customer_id == customer and row.quote
                     and (row.quote["opportunity_id"], row.quote["id"], row.quote["digest"])
                     == (opportunity, quote_id, digest)), None)

    def agreed_period(self, tenant: str, application_id: str) -> tuple[date, date] | None:
        """The service window in the quote the customer accepted, or None for the public plans."""
        record = self.binding(tenant, application_id)
        if record is None or record.quote is None:
            return None
        if not self._quote_holds(record):
            raise ConflictError("subscription terms cannot be verified", code="subscription_terms_unavailable")
        return date.fromisoformat(record.quote["service_start"]), date.fromisoformat(record.quote["service_end"])

    def _sale_inputs(self, record: Selection) -> Inputs | None:
        source = self.world.service("M03", "matching_inputs")
        if source is None:
            return None
        # After review the matching handoff can be closed. Check the fixed
        # versions in the application even when a newer description is visible.
        check = getattr(source, "blocked_for_sale", None)
        if check is not None and record.handoff_id:
            versions = {row["portfolio_ref"]: (row["listing_version"], row["description_version"])
                        for row in record.portfolios}
            if not versions or len(versions) != len(record.portfolios) or check(record.tenant_id, versions):
                return None
        return source.read(record.tenant_id, record.customer_id)

    def _check_draft_replay(self, record: Selection) -> None:
        # A replay returns the current application. Only an unsigned model draft
        # is still a checkout, even when the request originally created it.
        if not record.handoff_id:
            return
        app = self._read("M01", lambda state: state.applications.get((record.tenant_id, record.application_id)))
        if app and app.state == "draft" and self._sale_inputs(record) is None:
            raise PlatformError(409, "match_handoff_unavailable", "模型選擇已變更、失效或尚未同步。")

    def create(self, tenant: str, customer: str, actor: str, *, plan_id: str, handoff: str | None,
               preceding: str | None, key: str, correlation: str,
               accepted_quote: tuple[str, int] | None = None) -> tuple[str, bool]:
        choice = (plan_id, handoff, preceding)
        fingerprint = (*choice, *(accepted_quote or ()))
        request_key = (tenant, actor, customer, key)
        with self._lock, self._transaction():
            previous = self.requests.get(request_key)
            if previous:
                if previous[0] != fingerprint:
                    raise PlatformError(409, "idempotency_conflict", "此重送識別碼已用於不同的申辦。")
                self._check_draft_replay(self.records[(tenant, previous[1])])
                return previous[1], True
            if handoff and (tenant, customer, handoff) in self.handoffs:
                app_id = self.handoffs[(tenant, customer, handoff)]
                record = self.records[(tenant, app_id)]
                if (record.plan_id, record.preceding_contract_id) != (plan_id, preceding):
                    raise PlatformError(409, "match_handoff_already_used", "此模型選擇已用於另一項申辦。")
                self._check_draft_replay(record)
                self.requests[request_key] = (fingerprint, app_id)
                return app_id, True
            if preceding:
                contract = self._read("M02", lambda state: state.contracts.get((tenant, preceding)))
                if contract is None or contract.customer_id != customer or contract.status != "effective":
                    raise PlatformError(404, "preceding_contract_unavailable", "找不到可升級的現有契約。")
            quote = None
            if accepted_quote:
                taken = next((app for (owner, app), row in self.records.items() if owner == tenant and row.customer_id == customer
                              and row.quote and (row.quote["id"], row.quote["number"]) == accepted_quote), None)
                if taken:
                    # One consent opens one case. Asking again returns that case, even after it has closed.
                    record = self.records[(tenant, taken)]
                    if (record.plan_id, record.handoff_id, record.preceding_contract_id) != choice:
                        raise PlatformError(409, "accepted_quote_already_used", "此報價已用於另一項申辦。")
                    self.requests[request_key] = (fingerprint, taken)
                    return taken, True
                package, selections, quote = self._accepted_quote(
                    tenant, customer, actor, PLANS[plan_id], preceding, handoff, accepted_quote)
                portfolios, evaluation = (), None
            else:
                package, selections, portfolios, evaluation = self._terms(tenant, customer, PLANS[plan_id], handoff)
            stable_key = "subscription:" + sha256(repr((tenant, customer, fingerprint, key)).encode()).hexdigest()
            m01 = self.world.service("M01", "service")
            result = m01.create_application(
                ActorContext(tenant, actor, frozenset(), principal_type="customer", customer_id=customer), {
                    "customer_id": customer, "package_version_id": package, "service_selections": list(selections),
                    "intent": QUOTE_INTENTS[quote["relationship"]] if quote else "upgrade" if preceding else "new",
                    "preceding_contract_id": preceding,
                }, idempotency_key=stable_key, correlation_id=correlation,
            )
            app_id = result.data["id"]
            bound = self.records.get((tenant, app_id))
            if bound:
                if (bound.plan_id, bound.handoff_id, bound.preceding_contract_id) != choice or bound.quote != quote:
                    raise PlatformError(409, "subscription_draft_in_progress", "請先結束既有草稿，再建立其他申辦。")
            else:
                application = self._read("M01", lambda state: state.applications[(tenant, app_id)])
                if tuple(application.service_selections) != selections or application.preceding_contract_id != preceding:
                    raise PlatformError(409, "subscription_draft_in_progress", "請先結束既有草稿，再建立其他申辦。")
                bound = Selection(tenant, customer, app_id, plan_id, package, deepcopy(selections),
                                  deepcopy(portfolios), handoff, evaluation, preceding, quote)
                self.records[(tenant, app_id)] = bound
            self.requests[request_key] = (fingerprint, app_id)
            if handoff:
                self.handoffs[(tenant, customer, handoff)] = app_id
            return app_id, False

    def revise(self, tenant: str, customer: str, actor: str, application_id: str, *, plan_id: str, handoff: str | None,
               expected_version: int | None, key: str, correlation: str) -> bool:
        """New terms on the same application after the company returned the signed ones. The customer signs again."""
        fingerprint = ("revise", application_id, plan_id, handoff)
        request_key = (tenant, actor, customer, key)
        with self._lock, self._transaction():
            previous = self.requests.get(request_key)
            if previous:
                if previous[0] != fingerprint:
                    raise PlatformError(409, "idempotency_conflict", "此重送識別碼已用於不同的申辦。")
                self._check_draft_replay(self.records[(tenant, application_id)])
                return True
            record = self.records.get((tenant, application_id))
            if record is None or record.customer_id != customer:
                raise PlatformError(404, "subscription_not_found", "找不到訂閱申辦。")
            if not self.world.service("M02", "service").signature_returned(tenant, application_id):
                raise PlatformError(409, "application_not_revisable", "公司沒有要求重新簽署，此申辦目前不可變更方案。")
            if handoff and self.handoffs.get((tenant, customer, handoff), application_id) != application_id:
                raise PlatformError(409, "match_handoff_already_used", "此模型選擇已用於另一項申辦。")
            if record.quote:
                # The accepted conditions can be signed again. Any other condition needs a new quote and a new consent.
                if (plan_id, handoff) != (record.plan_id, None):
                    raise PlatformError(409, "quoted_terms_fixed", "此申辦依已同意的報價辦理，變更方案需先取得新報價。")
                if not self._quote_holds(record):
                    raise PlatformError(409, "accepted_quote_not_open", "此報價目前無法接續申辦，請與服務人員確認。")
                package, selections, portfolios, evaluation = record.package_version_id, record.selections, (), None
            else:
                # The price and the models come from the company's current terms, never from the customer.
                package, selections, portfolios, evaluation = self._terms(tenant, customer, PLANS[plan_id], handoff)
            self.world.service("M01", "service").revise_application(
                ActorContext(tenant, actor, frozenset(), principal_type="customer", customer_id=customer), application_id,
                {"package_version_id": package, "service_selections": list(selections)}, expected_version=expected_version,
                idempotency_key="revision:" + sha256(repr((request_key, fingerprint)).encode()).hexdigest(), correlation_id=correlation,
            )
            self.replaced[(tenant, application_id)] = (*self.replaced.get((tenant, application_id), ()), record)
            self.records[(tenant, application_id)] = replace(
                record, plan_id=plan_id, package_version_id=package, selections=deepcopy(selections),
                portfolios=deepcopy(portfolios), handoff_id=handoff, evaluation_version=evaluation)
            if handoff:
                self.handoffs[(tenant, customer, handoff)] = application_id
            self.requests[request_key] = (fingerprint, application_id)
            return False

    def _eligible_after_review(self, record: Selection) -> bool:
        # A fresh M03 assessment closes the pre-signature handoff. Re-evaluate
        # the signed set against that assessment without changing any terms.
        suitability = self.world.service("M02", "service").suitability.current(record.tenant_id, record.application_id)
        inputs = self._sale_inputs(record) if suitability else None
        if not inputs:
            return False
        decision = evaluate(inputs, utc_now())
        if decision.assessment_ref != suitability.assessment_id:
            return False
        for row, selected in zip(record.portfolios, record.selections, strict=True):
            candidate = decision.eligible.get(row["portfolio_ref"])
            if not candidate or not candidate.offer:
                return False
            offer = candidate.offer
            if (candidate.listing.listing_version != row["listing_version"]
                    or candidate.listing.description_version != row["description_version"]
                    or offer.package_version_id != record.package_version_id or offer.term_months != 1
                    or offer.currency != selected["quoted_price"]["currency"]
                    or offer.amount != selected["quoted_price"]["amount"]
                    or any(getattr(offer, key) != selected[key] for key in
                           ("offer_version", "service_code", "tax_mapping_version", "billing_interval"))):
                return False
        return True

    def renewal_review_clear(self, contract: Contract) -> bool:
        """Only disclose a yes/no decision. Missing source data must not approve a sale."""
        def read(state):
            return not any(case.customer_id == contract.customer_id and case.category == "complaint"
                           and case.status != "closed" and case.contract_id in (None, contract.id)
                           for (tenant, _), case in state.cases.items() if tenant == contract.tenant_id)
        return self._read("M13", read) is True

    def guard_renewal(self, contract: Contract, selections: list[dict]) -> bool:
        """Recheck the company's fixed offer. A customer consent cannot authorize a price."""
        tenant = contract.tenant_id
        record = self.binding(tenant, contract.application_id)
        if record is None:
            # Legacy contracts have no catalog binding. Only their accepted terms can be extended.
            return selections == contract.service_selections
        plan = PLANS[record.plan_id]
        if (contract.customer_id != record.customer_id or contract.package_version_id != record.package_version_id
                or not self._permits(tenant, plan, "customer_display")
                or not self._permits(tenant, plan, "service_activation")
                or not self.package(tenant, plan, contract.package_version_id)):
            return False
        fixed = plan.selection()
        if not record.handoff_id:
            return selections == [fixed]
        # The original handoff has closed. Verify each model against its current M03 offer
        # and the fixed plan, including quantity, tax mapping, currency and billing interval.
        if len(selections) != len(record.portfolios) or len(selections) > plan.capacity:
            return False
        if any(row != {**fixed, "offer_version": model["offer_version"]}
               for model, row in zip(record.portfolios, selections, strict=True)):
            return False
        return self._eligible_after_review(replace(record, selections=tuple(selections)))

    def guard_terms(self, app, package_id: str, permission: str) -> bool:
        """Used by the existing M02 signing and company acceptance handlers."""
        record = self.binding(app.tenant_id, app.id)
        if record is None:
            # Preserve the pre-UC04 annual demo package used by compliance.
            # Its fixed terms cannot be used to quote arbitrary model offers.
            if any(row["service_code"].strip().lower() in RESTRICTED_CODES for row in app.service_selections):
                package = self._read("M02", lambda state: state.packages.get((app.tenant_id, package_id)))
                legacy = dict(PLANS["standard_member"].selection(), service_code="MODEL_SIGNAL_SUBSCRIPTION",
                              offer_version="offer-2026.11")
                return (package is not None and package_id == app.package_version_id
                        and package.package_code == "ADVISORY-STD" and package.version_label == "2026.11"
                        and legacy["service_code"] in package.service_codes and app.service_selections == (legacy,))
            return all(not row["offer_version"].startswith("ux4-fixed-") for row in app.service_selections)
        plan = PLANS[record.plan_id]
        live = self._read("M01", lambda state: state.applications.get((app.tenant_id, app.id)))
        if live is None or live.version != app.version or live.state in {"withdrawn", "rejected"}:
            return False
        # The acceptance checks the quote in agreed_period, before it holds the M02 state.
        if permission == "customer_display" and not self._quote_holds(record):
            return False
        if permission == "service_activation" and record.handoff_id and not self._eligible_after_review(record):
            return False
        if permission == "customer_display" and record.handoff_id:
            matching = self.matching or self.world.service("M03", "matching")
            current = matching.subscription_input(app.tenant_id, app.customer_id, record.handoff_id) if matching else None
            if current is None:
                # Signed once and reviewed since, which closed the handoff. The same terms may be signed again.
                if not app.customer_signature_id or not self._eligible_after_review(record):
                    return False
            elif (tuple(current["portfolios"]) != record.portfolios
                    or tuple(current["service_selections"]) != record.selections
                    or current["package_version_id"] != record.package_version_id):
                return False
        return (record.package_version_id == package_id == app.package_version_id and record.customer_id == app.customer_id
                and record.selections == app.service_selections and app.state not in {"withdrawn", "rejected"}
                and self._permits(app.tenant_id, plan, permission))

    def _reader(self):
        return self._checkpoint.snapshot(self) if self._checkpoint else self

    def binding(self, tenant: str, application_id: str) -> Selection | None:
        """Use committed terms even when another instance created or revised the application."""
        return self._reader().records.get((tenant, application_id))

    def progress(self, tenant: str, application_id: str, *, customer: str | None = None) -> dict:
        return self._reader()._progress(tenant, application_id, customer=customer)

    def _progress(self, tenant: str, application_id: str, *, customer: str | None = None) -> dict:
        record = self.records.get((tenant, application_id))
        if record is None or (customer is not None and record.customer_id != customer):
            raise PlatformError(404, "subscription_not_found", "找不到訂閱申辦。")
        app = self._read("M01", lambda state: state.applications.get((tenant, application_id)))
        if app is None:
            raise PlatformError(404, "subscription_not_found", "找不到訂閱申辦。")
        contract, entitlements = self._contract_status(record)
        contracts = self._customer_contracts(record)
        decision = self._read("M02", lambda state: max(
            (row for (owner, _), row in state.acceptance_decisions.items()
             if owner == tenant and row.application_id == application_id),
            key=lambda row: (row.decided_at, row.id), default=None,
        ))
        m02 = self.world.service("M02", "service")
        now = utc_now()
        covered = entitlements
        service_period = None
        if contract is not None:
            contract = contract.for_read(now)
            # The case shows the service window. Keep the uncut renewal periods in
            # the contract detail for accounting, including ones that never start.
            covered = tuple(row for row in entitlements if not contract.termination_due(row.valid_from))
            if covered:
                end = max(row.valid_until for row in covered)
                if contract.termination_effective_at is not None:
                    end = min(end, contract.termination_effective_at)
                service_period = {"starts_at": wire_time(min(row.valid_from for row in covered)), "ends_at": wire_time(end)}
        # All selections in this subscription renew together. A prepared period
        # does not replace the current price or payment until its agreed start.
        started = max((row.valid_from for row in covered if row.valid_from <= now), default=None)
        renewal = ()
        if contract and started is not None and started > contract.intended_effective_at:
            renewal = self._read("M02", lambda state: tuple(
                state.contract_services[tenant, row.contract_service_id] for row in covered if row.valid_from == started))
        terms = replace(record, selections=tuple(row.features_snapshot for row in renewal)) if renewal else record
        payment = self._payment(record, contract, renewal)
        period, active = self._period_and_active_ids(record, contract, covered)
        entitlement_state = self._entitlement_state(app, contract, covered, active)
        # A termination before the first start stops activation immediately,
        # while the contract and the refund still follow their own timelines.
        stopped = bool(entitlements and not covered) or entitlement_state in {"revoked", "expired", "closed"}
        resign = contract is None and m02.signature_returned(tenant, application_id)
        signing = m02.signature_state(tenant, application_id, now=now)
        # During a second attempt M01 still holds the signature the company returned.
        # Do not attribute that evidence or its timestamp to the replacement session.
        signed = app.customer_signature_id is not None and (not resign or signing == "not_started")
        plan = PLANS[record.plan_id]
        can_display = customer is None or self._permits(tenant, plan, "customer_display")
        package = self.package(tenant, plan, record.package_version_id) if can_display else None
        sync = self._period_sync(record, period)
        receipt = sync.get("receipt")
        if period and not active:
            # The customer can still inspect this period's redacted proof. A withdrawn
            # activation permission must not show availability or offer recovery.
            sync = {}
        if stopped:
            # Keep the stopped event reference for staff, never its historical availability.
            sync = self.sync.get((tenant, application_id), {})
        if receipt and not can_display:
            receipt = {**receipt, "portfolio_refs": []}
        suitability = m02.suitability.current(tenant, application_id)
        if contract is None and suitability is not None:
            # Before acceptance use the same decision as S04.2. A refresh alone
            # does not suspend services the company has already accepted.
            suitability = replace(suitability, state=suitability.acceptance_status())
        result = {
            "application_id": app.id, "state": app.state, "application_version": app.version,
            "relation": "parallel" if record.quote and record.quote["relationship"] == "parallel" else
                        "upgrade" if record.preceding_contract_id else
                        "parallel" if any(row["created_at"] < app.created_at for row in contracts) else "new",
            "plan_title": plan.title if can_display else None,
            "billing_interval": terms.selections[0]["billing_interval"] if can_display else None,
            "service_period": service_period,
            "other_contracts": [{key: value for key, value in row.items() if key != "created_at"} for row in contracts],
            "company_decision": {
                "decision": decision.decision, "decided_at": wire_time(decision.decided_at),
                "correction_items": list(decision.evidence_snapshot.get("correction_items", ())),
                "reason_code": decision.safe_reason_code if customer is None else None,
            } if decision else None,
            "plan_id": plan.id, "policy_status": "TBD", "package_version_id": record.package_version_id,
            "package_sha256": package.package_sha256 if package else None,
            "fixed_total": {"amount": format(terms.total, "f"), "currency": terms.currency} if can_display else None,
            "portfolios": list(record.portfolios) if can_display else [],
            "shared_model_ref": plan.shared_model_ref if can_display else None,
            "preceding_contract_id": record.preceding_contract_id, "handoff_id": record.handoff_id,
            "evaluation_version": record.evaluation_version,
            "customer_signature": {"state": "verified" if signed else {"not_started": "pending"}.get(signing, signing),
                                   "id": app.customer_signature_id if signed else None,
                                   "at": wire_time(app.customer_signed_at) if signed and app.customer_signed_at else None},
            "checks": {
                "kyc": self._check(m02.kyc_condition(tenant, application_id), "decision", {"approved"}),
                "suitability": self._check(suitability, "state", {"suitable", "conditional"}),
                "business_clearance": self._check(m02.clearance.current(tenant, application_id), "decision", {"approved"}, now=now),
            },
            # A return of the signed terms ends once the customer has changed or signed them again.
            "company_acceptance": "accepted" if contract else "pending" if decision is None or (
                                      decision.decision == "request_changes" and decision.customer_signature_id != app.customer_signature_id
                                  ) else {"reject": "rejected", "request_changes": "changes_requested"}[decision.decision],
            "contract_id": contract.id if contract else None, "contract_state": contract.status if contract else None,
            "effective_at": wire_time(contract.effective_at) if contract and contract.effective_at else None,
            "termination_effective_at": wire_time(contract.termination_effective_at)
                                        if contract and contract.termination_effective_at else None,
            "payment": payment,
            "refund": self._refund(tenant, contract),
            "entitlement": {"state": entitlement_state, "active_ids": list(active)},
            "legendflow": self._activation(application_id, sync, receipt, entitlement_state, staff=customer is None, stopped=stopped),
            "can_revise": customer is not None and resign,
            "can_withdraw": customer is not None and app.state not in {"accepted", "withdrawn", "rejected"},
        }
        # M01 says when the website data of this person has been checked again.
        unchecked = m02.return_unrecorded(tenant, application_id) or self._read("M01", lambda state: state.registration_unchecked(
            tenant, state.linked_customers(tenant, app.customer_id)))
        return {**result, "waiting_on": self._waiting_on(result, unchecked, stopped=stopped)}

    @staticmethod
    def _waiting_on(progress: dict, data_unchecked: bool, *, stopped: bool) -> str | None:
        """The one condition that holds the case now, or None when nothing is left to do."""
        entitlement, payment = progress["entitlement"]["state"], progress["payment"]["state"]
        if entitlement == "closed":
            return "refund" if payment == "refund_review" else None
        if stopped:
            refund = progress["refund"]
            return "refund" if refund and refund["state"] not in SETTLED_REFUND_STATES else None
        signature = progress["customer_signature"]["state"]
        if signature != "verified":
            return "signature_result" if signature == "unknown" else "customer_signature"
        if progress["contract_id"] is None:
            if progress["company_acceptance"] == "changes_requested" and (
                    data_unchecked or progress["company_decision"]["correction_items"] != ["customer_data"]):
                return "correction"
            return next((name for name in ("kyc", "suitability", "business_clearance") if progress["checks"][name] != "passed"),
                        "company_acceptance")
        if entitlement == "suspended":
            return "entitlement"
        if payment in {"pending", "received"}:
            return "payment"
        if entitlement == "eligible":
            return "service_start"
        if entitlement != "active":
            return "activation"
        return None if progress["legendflow"]["state"] == "acknowledged" else "website"

    def applications(self, tenant: str, *, view: str | None, limit: int, cursor: str | None) -> dict:
        return self._reader()._applications(tenant, view=view, limit=limit, cursor=cursor)

    def _applications(self, tenant: str, *, view: str | None, limit: int, cursor: str | None) -> dict:
        """Cases by who has to act next. Counts cover every case, not only this page."""
        rows = []
        for (owner, app_id), record in tuple(self.records.items()):
            app = self._read("M01", lambda state: state.applications.get((owner, app_id)))
            if owner != tenant or app is None:
                continue
            progress = self._progress(tenant, app_id)
            waiting_on, work_view = progress["waiting_on"], WORK_VIEWS[progress["waiting_on"]]
            if waiting_on == "correction":
                items = set(progress["company_decision"]["correction_items"])
                if items <= {"service_capacity", "suitability"}:  # Nothing here is for the customer to correct.
                    work_view = "company" if "service_capacity" in items else "review"
            rows.append({
                **{key: progress[key] for key in ("application_id", "application_version", "state", "plan_title", "relation", "waiting_on",
                                                  "service_period")},
                "customer_id": record.customer_id, "view": work_view,
                "created_at": wire_time(app.created_at), "updated_at": wire_time(app.updated_at),
            })
        def place(row):
            return row["created_at"], row["application_id"]

        rows.sort(key=place)
        counts = {name: sum(row["view"] == name for row in rows) for name in dict.fromkeys(WORK_VIEWS.values())}
        selected = [row for row in rows if view is None or row["view"] == view]
        if cursor is not None:
            # The case may have left this view since the last page, so resume from its place in the whole list.
            last = next((row for row in rows if row["application_id"] == cursor), None)
            if last is None:
                raise PlatformError(422, "invalid_cursor", "分頁位置無效，請重新載入清單。")
            selected = [row for row in selected if place(row) > place(last)]
        page = selected[:limit]
        return {"items": page, "counts": counts, "as_of": wire_time(utc_now()),
                "next_cursor": page[-1]["application_id"] if len(selected) > limit else None}

    def _customer_contracts(self, record: Selection) -> list[dict]:
        """The customer's other contracts that still grant, or will grant, a service."""
        now = utc_now()

        def query(state):
            rows = []
            for (owner, _), contract in state.contracts.items():
                if (owner != record.tenant_id or contract.customer_id != record.customer_id
                        or contract.application_id == record.application_id or contract.termination_due(now)):
                    continue
                granted = [row for (tenant, _), row in state.entitlements.items() if tenant == owner and row.contract_id == contract.id
                           and row.for_read(contract, now).status in {"active", "eligible"} and now < row.valid_until]
                if granted:
                    rows.append({"contract_id": contract.id, "state": contract.status, "created_at": contract.created_at,
                                 "service_codes": sorted({row.feature_code for row in granted}),
                                 "ends_at": wire_time(max(row.valid_until for row in granted))})
            return sorted(rows, key=lambda row: (row["created_at"], row["contract_id"]))
        return self._read("M02", query)

    @staticmethod
    def _entitlement_state(app, contract, entitlements, active) -> str:
        now = utc_now()
        if active:
            return "active"
        if app.state in {"withdrawn", "rejected"}:
            return "closed"
        if contract and (contract.status == "terminated" or contract.termination_due(now)):
            return "revoked"
        current = [row for row in entitlements if row.status not in {"revoked", "expired"} and now < row.valid_until]
        if entitlements and not current:
            return "revoked" if any(row.status == "revoked" for row in entitlements) else "expired"
        states = {row.status for row in current}
        if "suspended" in states:
            return "suspended"
        if states == {"eligible"} and all(now < row.valid_from for row in current):
            return "eligible"
        return "locked"

    def _initial_periods(self, contract: Contract) -> dict[str, ContractService]:
        return self._read("M02", lambda state: {
            row.id: row for (owner, _), row in state.contract_services.items()
            if owner == contract.tenant_id and row.contract_id == contract.id and row.predecessor_service_id is None})

    def _pending_payment(self, contract: Contract, periods: dict[str, ContractService], *, require_all: bool) -> str | None:
        """Only a unique transaction for these terms can be offered for a finance lookup."""
        tenant = contract.tenant_id

        def query(state):
            reference = None
            for (owner, _), payment in state.payments.items():
                if (owner != tenant or payment.application_id != contract.application_id
                        or payment.status not in {"pending", "authorized"}):
                    continue
                invoice = state.invoices.get((tenant, payment.invoice_id))
                covered = self._invoice_periods(contract, periods, payment, invoice)
                if not covered or (require_all and set(covered) != periods.keys()):
                    continue
                if reference is not None:
                    return None
                reference = payment.id
            return reference

        return self._read("M14", query)

    def _payment(self, record: Selection, contract: Contract | None, renewal: tuple[ContractService, ...]) -> dict:
        """Report a receipt only for the period it covers, including after termination."""
        tenant, app_id = record.tenant_id, record.application_id
        payments = self.world.service("M02", "payments")
        if contract and renewal:
            refs = {payments.period_ref(tenant, row.id) for row in renewal}
            if None not in refs:
                # A single payment ID must never stand in for separate invoices.
                return {"state": "confirmed", "id": next(iter(refs)) if len(refs) == 1 else None}
            version = self._read("M02", lambda state: state.company_acceptances[
                tenant, contract.company_acceptance_id].payment_condition_version)
            if not payments.required(tenant, version):
                return {"state": "not_required", "id": None}
            periods = {row.id: row for row in renewal if not payments.period_ref(tenant, row.id)}
            return {"state": "pending", "id": self._pending_payment(contract, periods, require_all=False)}
        condition = payments.condition_ref(tenant, app_id)
        received = payments.received_refs(tenant, app_id)
        original = condition or (received[-1] if received else None)
        app = self._read("M01", lambda state: state.applications.get((tenant, app_id)))
        if original and contract is None and app.state in {"rejected", "withdrawn"}:
            from modules.finance_control.traceability import refunded_on_payment

            def returned(state):
                row = state.payments.get((tenant, original))
                return row is not None and refunded_on_payment(state, row) >= row.amount
            return {"state": "refunded" if self._read("M14", returned) else "refund_review", "id": original}
        if condition:
            return {"state": "confirmed", "id": condition}
        if contract:
            version = self._read("M02", lambda state: state.company_acceptances[(tenant, contract.company_acceptance_id)].payment_condition_version)
            if not payments.required(tenant, version):
                return {"state": "not_required", "id": None}
            if not original:
                first = self._initial_periods(contract)
                reference = self._pending_payment(contract, first, require_all=True) if len(first) == len(record.selections) else None
                return {"state": "pending", "id": reference}
        return {"state": "received" if original else "pending", "id": original}

    def _refund(self, tenant: str, contract) -> dict | None:
        """The cash side of a termination. It never changes the contract's own end date."""
        if contract is None:
            return None
        # A refund already settled before this notice cannot discharge its
        # evaluation. Keep open cases visible even if submitted before notice.
        notice = contract.termination_requested_at
        refund = self._read("M14", lambda state: max(
            (row for (owner, _), row in state.refunds.items()
             if owner == tenant and row.contract_id == contract.id
             and not (notice and row.status in SETTLED_REFUND_STATES
                      and row.updated_at < notice)),
            # The overview has one link. A newer settled partial refund must
            # not hide an outstanding case or move the application to settled.
            key=lambda row: (row.status not in SETTLED_REFUND_STATES, row.created_at, row.id),
            default=None))
        if refund is None:
            if contract.termination_effective_at is None or not contract.termination_refund_evaluation:
                return None
            return {"state": "review_pending", "id": None, "confirmed_at": None}
        return {"state": refund.status, "id": refund.id, "confirmed_at": wire_time(refund.confirmed_at) if refund.confirmed_at else None}

    @staticmethod
    def _activation(application_id: str, sync: dict, receipt: dict | None, entitlement_state: str, *, staff: bool, stopped: bool) -> dict:
        state = "stopped" if stopped else sync.get("state", "pending")
        result = {"state": state, "receipt": receipt}
        if staff:
            def at(field):
                return wire_time(sync[field]) if sync.get(field) else None
            result.update(
                event_ref=activation_ref(application_id, sync["command"][0]) if sync else None,
                submitted_at=at("submitted_at"), last_checked_at=at("last_checked_at"),
                next_check_at=at("next_check_at") if state in {"pending", "unknown"} and entitlement_state == "active" else None,
                escalation_required_at=at("escalation_required_at"), backfilled_at=at("backfilled_at"),
                retried_at=at("retried_at"),
            )
        return result

    @staticmethod
    def _check(row, field: str, passed: set[str], *, now=None) -> str:
        if row is None:
            return "pending"
        value = getattr(row, field)
        if now is not None and row.expires_at and row.expires_at <= now:
            return "failed"
        if value in passed:
            return "passed"
        return "failed" if value in {"rejected", "not_suitable", "declined", "denied", "blocked", "restricted"} else "pending"

    def _contract_status(self, record: Selection):
        def query(state):
            tenant = record.tenant_id
            contract_id = state.contract_by_application.get((tenant, record.application_id))
            if not contract_id:
                return None, ()
            rows = tuple(value for (owner, _), value in state.entitlements.items()
                         if owner == tenant and value.contract_id == contract_id)
            return state.contracts[(tenant, contract_id)], rows
        return self._read("M02", query)

    def _active_ids(self, record: Selection, contract, entitlements) -> tuple[str, ...]:
        return self._period_and_active_ids(record, contract, entitlements)[1]

    def _activation_snapshot(self, record: Selection) -> ActivationSnapshot:
        contract, rights = self._contract_status(record)
        active = self._active_ids(record, contract, rights)
        versions = tuple(sorted((row.id, row.version) for row in rights if row.id in active))
        return ActivationSnapshot(contract, active, versions)

    def _period_and_active_ids(self, record: Selection, contract, entitlements) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Identify the paid, current rights separately from permission to activate them."""
        now = utc_now()
        if (not contract or contract.status != "effective" or contract.termination_due(now)
                or not self.world.service("M02", "service")._gates_satisfied(record.tenant_id, record.application_id, now)):
            return (), ()
        m02 = self.world.service("M02", "service")
        met = self._read("M02", lambda state: {
            row.id: m02.payment_ref(state, contract, state.contract_services[(record.tenant_id, row.contract_service_id)])
            for row in entitlements})
        period = tuple(sorted(row.id for row in entitlements if row.status == "active" and met[row.id] is not None
                              and row.payment_condition_ref == met[row.id] and row.valid_from <= now < row.valid_until))
        if len(period) != len(record.selections):
            return (), ()
        allowed = self._permits(record.tenant_id, PLANS[record.plan_id], "service_activation")
        return period, period if allowed else ()

    @staticmethod
    def _matches_receipt(record: Selection, receipt: dict | None, active: tuple[str, ...], portfolios: tuple[str, ...]) -> bool:
        # The receipt is returned verbatim to the member. Validate the closed
        # SubscriptionLegendFlowReceipt shape before it can establish availability.
        if not active or not isinstance(receipt, dict) or receipt.keys() != {
            "application_id", "entitlement_ids", "portfolio_refs", "adapter", "receipt_ref", "received_at",
        }:
            return False
        ref, at = receipt["receipt_ref"], receipt["received_at"]
        if (receipt["application_id"] != record.application_id or receipt["entitlement_ids"] != list(active)
                or receipt["portfolio_refs"] != list(portfolios) or receipt["adapter"] != "synthetic"
                or not isinstance(ref, str) or not ref.strip() or len(ref) > 160
                or not isinstance(at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", at)):
            return False
        try:
            datetime.fromisoformat(at)
        except ValueError:
            return False
        return True

    def _period_sync(self, record: Selection, active: tuple[str, ...]) -> dict:
        """Progress, automatic polling and operator recovery resolve the exact same command."""
        sync = self.activations.get((record.tenant_id, record.application_id, active))
        portfolios = self._portfolio_refs(record)
        if not active or not sync or sync["command"] != (active, portfolios):
            return {}
        if sync["state"] == "acknowledged" and not self._matches_receipt(record, sync.get("receipt"), active, portfolios):
            return {**sync, "state": "unknown", "receipt": None}
        return sync

    def _persist_activation(self, repository, scope, version):
        try:
            return repository.save(scope, self.activations[scope], version)
        except Exception:
            # Never report a local receipt after losing a competing commit.
            self.activations.pop(scope, None)
            self.sync.pop(scope[:2], None)
            raise

    def sync_active(self, *, repository=None) -> None:
        """Use the worker repository only for automatic activation, never alongside SQLite."""
        if repository is not None and self._checkpoint:
            raise ValueError("multiple activation stores")
        with self._lock, self._transaction():
            for key, record in tuple(self.records.items()):
                tenant, app_id = key
                snapshot = self._activation_snapshot(record)
                active = snapshot.active
                if not active:
                    continue
                scope = (tenant, app_id, active)
                if repository is not None:
                    version, stored = repository.load(scope)
                    if stored and stored["command"][1] != self._portfolio_refs(record):
                        raise PlatformError(409, "activation_event_changed", "開通內容已變更，請核對原紀錄。")
                    if stored:
                        self.activations[scope] = deepcopy(stored)
                    else:
                        self.activations.pop(scope, None)
                previous = self._period_sync(record, active)
                if previous:
                    self.sync[key] = previous
                    if previous["state"] == "acknowledged":
                        continue
                else:
                    self.sync.pop(key, None)
                portfolios = self._portfolio_refs(record)
                try:
                    receipt = self.legendflow.lookup(*scope)
                    checked_at = utc_now()
                except Exception:
                    # An outage is not a negative lookup. Keep the last answered
                    # check and schedule follow-up even before the first send.
                    receipt, checked_at = None, None
                # Both initial and recovery lookups can cross a period boundary.
                # A late receipt must not mark an expired selection as subscribed.
                if self._activation_snapshot(record) != snapshot:
                    continue
                now = utc_now()
                backfilled_at = now
                if not previous:
                    previous = self.activations[scope] = self.sync[key] = {
                        "state": "pending", "next_check_at": now + RECHECK_INTERVAL,
                        "command": (active, portfolios),
                    }
                if checked_at is not None:
                    previous["last_checked_at"] = checked_at
                if previous["state"] == "pending" and checked_at is not None:
                    previous["state"] = "unknown"
                    if receipt is None:
                        previous["submitted_at"] = now
                        previous["next_check_at"] = now + RECHECK_INTERVAL
                        if repository is None:
                            self._reserve_send()
                        else:
                            version = self._persist_activation(repository, scope, version)
                            stored = deepcopy(previous)
                        try:
                            receipt = self.legendflow.submit(*scope, portfolios)
                        except Exception:
                            receipt = None  # A lost response is queried under this same period key.
                        backfilled_at = None
                confirmed = self._confirm(record, receipt, snapshot, portfolios, backfilled_at,
                                          notify=repository is None)
                if not confirmed and now >= previous["next_check_at"]:
                    # Only a scheduled check moves the plan; extra polls must not postpone the escalation.
                    previous.setdefault("escalation_required_at", now)
                    previous["next_check_at"] = now + RECHECK_INTERVAL
                if repository is not None:
                    if self.activations[scope] != stored:
                        self._persist_activation(repository, scope, version)
                    if confirmed:
                        self._notify_confirmation(record)

    @staticmethod
    def _portfolio_refs(record: Selection) -> tuple[str, ...]:
        shared = PLANS[record.plan_id].shared_model_ref
        return (shared,) if shared else tuple(sorted(row["portfolio_ref"] for row in record.portfolios))

    def _confirm(self, record: Selection, receipt: dict | None, snapshot: ActivationSnapshot,
                 portfolios: tuple[str, ...], backfilled_at, *, notify=True) -> bool:
        active = snapshot.active
        if not self._matches_receipt(record, receipt, active, portfolios):
            return False
        # A provider may also return the receipt directly from a slow submission.
        if backfilled_at is None and self._activation_snapshot(record) != snapshot:
            return False
        self._record_confirmation(record, active, receipt, backfilled_at, notify=notify)
        return True

    def _record_confirmation(self, record: Selection, active: tuple[str, ...], receipt: dict, backfilled_at, *, notify=True) -> None:
        key = (record.tenant_id, record.application_id)
        sync = self.activations[(*key, active)]
        self.activations[(*key, active)] = self.sync[key] = {
            **sync, "state": "acknowledged", "receipt": deepcopy(receipt), "backfilled_at": backfilled_at,
        }
        if notify:
            self._notify_confirmation(record)

    def _notify_confirmation(self, record: Selection) -> None:
        match_inputs = self.world.service("M03", "matching_inputs")
        if match_inputs and record.handoff_id:
            match_inputs.set_confirmed_subscription(record.handoff_id, [row["portfolio_ref"] for row in record.portfolios])

    def retry_activation(self, context: ContractActor, application_id: str, *, reason: str, key: str, correlation: str,
                         event_ref: str | None = None) -> bool:
        """Resend the original activation once the provider confirms it never ran and the service is still valid."""
        if context.principal_type != "staff" or "contract_operator" not in context.roles:
            raise PlatformError(403, "subscription_access_denied", "此身分無權恢復網站開通。")
        tenant = context.tenant_id
        request_key = (tenant, context.actor_id, key)
        digest = activation_retry_digest(application_id, reason, event_ref)
        with self._lock, self._transaction():
            replayed = self.sync_retries.get(request_key)
            if replayed is not None:
                if replayed[1] != digest:
                    raise PlatformError(409, "idempotency_conflict", "無法確認與原開通命令相同，請查詢原結果。")
                return True
            record = self.records.get((tenant, application_id))
            if record is None:
                raise PlatformError(404, "subscription_not_found", "找不到訂閱申辦。")
            snapshot = self._activation_snapshot(record)
            contract, active, portfolios = snapshot.contract, snapshot.active, self._portfolio_refs(record)
            if not active or not contract:
                raise PlatformError(409, "activation_not_recoverable", "契約或權益已失效，不可恢復原開通。")
            if event_ref is not None and event_ref != activation_ref(application_id, active):
                raise PlatformError(409, "activation_event_changed", "本期開通事件已變更，請重新查詢並核對當期權益。")
            scope = (tenant, application_id, active)
            sync = self._period_sync(record, active)
            if not sync or sync["state"] == "pending":
                raise PlatformError(409, "activation_not_submitted", "本期尚未送出開通，沒有可恢復的原事件。")
            if sync["state"] == "acknowledged":
                raise PlatformError(409, "activation_already_confirmed", "網站已確認開通，不需要重送。")
            try:
                receipt = self.legendflow.lookup(*scope)
                evidence = self.legendflow.not_executed_ref(*scope) if receipt is None else None
            except Exception as error:
                raise PlatformError(503, "activation_source_unavailable", "原開通事件暫時無法查詢，尚未重送。", retryable=True) from error
            # Revalidate after the provider call, before either backfill or resend.
            if self._activation_snapshot(record) != snapshot:
                raise PlatformError(409, "activation_not_recoverable", "查詢期間契約或權益已變更，請重新載入本期開通結果。")
            now = utc_now()
            # Validate before committing the audit. If that transaction rolls back,
            # the worker and M03 must still see the original unanswered event.
            if receipt is None:
                if (not isinstance(evidence, str) or not 1 <= len(evidence) <= 256
                        or evidence.strip() != evidence or not evidence.isprintable()
                        or (tenant, application_id, evidence) in self.consumed_non_execution):
                    sync["last_checked_at"] = now
                    raise PlatformError(409, "activation_result_unknown", "來源尚未確認原開通未執行，請等待查明後再恢復。")
                self._audit_retry(context, contract, correlation, "resent", reason)
                self.consumed_non_execution.add((tenant, application_id, evidence))
                sync.update(last_checked_at=now, retried_at=now, not_executed_ref=evidence, next_check_at=now + RECHECK_INTERVAL)
                self.sync_retries[request_key] = (scope, digest)
                self._reserve_send()
                try:
                    receipt = self.legendflow.submit(tenant, application_id, active, portfolios)
                except Exception:
                    receipt = None  # The resend itself is now the unknown result; the original key still applies.
                self._confirm(record, receipt, snapshot, portfolios, None)
            else:
                if not self._matches_receipt(record, receipt, active, portfolios):
                    sync["last_checked_at"] = now
                    raise PlatformError(409, "activation_result_unknown", "回執與本期權益不符，請查明原開通結果。")
                self._audit_retry(context, contract, correlation, "receipt_backfilled", reason)
                sync["last_checked_at"] = now
                self._record_confirmation(record, active, receipt, now)
            self.sync_retries[request_key] = (scope, digest)
            return False

    def _audit_retry(self, context, contract, correlation: str, result: str, reason: str) -> None:
        m02 = self.world.service("M02", "service")
        m02.repository.atomic(lambda state: m02._audit(
            state, context, "retry_subscription_activation", "contract", contract.id, contract.version, correlation, result, reason))

    @staticmethod
    def _invoice_periods(contract: Contract, periods: dict[str, ContractService], payment, invoice) -> tuple[str, ...]:
        """Each invoice line must identify one agreed service, period and price."""
        if (invoice is None or payment.application_id != contract.application_id
                or payment.customer_id != contract.customer_id or invoice.customer_id != contract.customer_id
                or invoice.contract_id != contract.id or payment.amount != invoice.total_amount
                or payment.currency != invoice.currency or invoice.currency != contract.currency):
            return ()
        covered = []
        for line in invoice.lines:
            period = periods.get(line.contract_service_id)
            if (period is None or period.id in covered or line.service_code != period.service_code
                    or line.service_period_start != period.starts_at.date() or line.service_period_end != period.ends_at.date()
                    or line.tax_mapping_version != period.tax_profile_ref or line.quantity != period.features_snapshot["quantity"]
                    or line.untaxed_amount + line.tax_amount != Decimal(period.untaxed_contract_amount) * line.quantity):
                return ()
            covered.append(period.id)
        return tuple(covered)

    def renewed_periods_paid(self, tenant: str, app_id: str, payment_id: str) -> tuple[str, ...]:
        """Renewed periods this payment covers. Every invoice line must match one renewed period and its price."""
        contract = self._read("M02", lambda state: state.contracts.get(
            (tenant, state.contract_by_application.get((tenant, app_id)))))
        if contract is None:
            return ()
        periods = self._read("M02", lambda state: {
            row.id: row for (owner, _), row in state.contract_services.items()
            if owner == tenant and row.contract_id == contract.id and row.predecessor_service_id is not None})

        def query(state):
            payment = state.payments.get((tenant, payment_id))
            if payment is None or payment.status != "paid":
                return ()
            return self._invoice_periods(contract, periods, payment, state.invoices.get((tenant, payment.invoice_id)))
        return self._read("M14", query) or ()

    def matches_payment(self, tenant: str, app_id: str, payment_id: str) -> bool:
        record = self.binding(tenant, app_id)
        if record is None:
            return True
        contract, entitlements = self._contract_status(record)
        if contract is None or contract.customer_id != record.customer_id or contract.application_id != app_id:
            return False
        # The original invoice must cover every initial selection, even if a renewal is already on file.
        first = self._initial_periods(contract)
        if len(first) != len(record.selections) or not first.keys() <= {row.contract_service_id for row in entitlements}:
            return False

        def query(state):
            payment = state.payments.get((tenant, payment_id))
            if not payment or payment.status != "paid" or payment.currency != record.currency or payment.amount != record.total:
                return False
            invoice = state.invoices.get((tenant, payment.invoice_id))
            covered = self._invoice_periods(contract, first, payment, invoice)
            return (bool(covered) and set(covered) == first.keys()
                    and all(row.quantity == 1 for row in invoice.lines)
                    and sorted(row.untaxed_amount + row.tax_amount for row in invoice.lines)
                    == sorted(Decimal(row["quoted_price"]["amount"]) for row in record.selections))
        return self._read("M14", query) is True
