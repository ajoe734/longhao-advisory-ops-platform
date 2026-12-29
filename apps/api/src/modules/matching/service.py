"""UC03 evaluation, member choice, and read-only subscription handoff."""
from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from longhao_platform.contracts import EventCatalog
from longhao_platform.types import PlatformError
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION, ServiceCapabilityGate
from modules.kyc_suitability.domain import (
    ActorContext, AuditEvent, DependencyUnavailableError, ForbiddenError, OutboxEvent, new_id, utc_now, wire_time,
)
from modules.kyc_suitability.repository import Repository

from .domain import MatchingInputs
from .overdue_notice import (
    OVERDUE_POLICY_STATUS,
    OVERDUE_SUSPENDED_SCOPE,
    OVERDUE_TEMPLATE_VERSION,
    OverdueNotice,
    emit_overdue_notice_event,
)
from .rules import RISK_ORDER, RULE_VERSION, Decision, evaluate
from .service_impact import (
    ContractImpactRequest, ContractLinkPort, compare_portfolios, contract_in_force, project_contract_impact, valid_version,
)

_SYSTEM_ACTOR_ID = "00000000-0000-0000-0000-000000000001"
_OPERATIONS = {
    "staff": ("m03.evaluate_portfolio_matching", "suitability_review"),
    "judgement": ("m03.record_portfolio_matching_judgement", "suitability_review"),
    "member": ("m03.choose_member_portfolio_matching", "member_choice"),
    "worker": ("m03.refresh_portfolio_matching", "matching_refresh"),
}
# What a reviewer may record in S03.2. None of them changes a rule result.
JUDGEMENTS = frozenset({
    "explain", "request_correction", "confirm_no_match", "report_source_failure", "propose_rule_review",
    "propose_service_handling",
})
HANDLINGS = frozenset({"continue", "restrict_new_advice", "contract_adjustment"})
_SOURCE_UNAVAILABLE_ERRORS = (DependencyUnavailableError, TimeoutError, ConnectionError)


@dataclass(frozen=True)
class Run:
    version: int
    decision: Decision
    evaluated_at: datetime

    @property
    def cohort(self):
        return f"{self.evaluated_at:%Y-%m}/{self.decision.rule_version}"


@dataclass(frozen=True)
class Handoff:
    id: str
    run: Run
    portfolio_refs: tuple[str, ...]

    def to_subscription_input(self, customer_id):
        rows = [self.run.decision.eligible[ref] for ref in self.portfolio_refs]
        return {
            "handoff_id": self.id, "customer_id": customer_id, "evaluation_version": self.run.version,
            "portfolios": [
                {"portfolio_ref": row.listing.portfolio_ref, "listing_version": row.listing.listing_version,
                 "description_version": row.listing.description_version, "offer_version": row.offer.offer_version}
                for row in rows
            ],
            "package_version_id": rows[0].offer.package_version_id,
            "service_selections": [
                {"service_code": row.offer.service_code, "offer_version": row.offer.offer_version, "quantity": 1,
                 "billing_interval": row.offer.billing_interval,
                 "quoted_price": {"amount": row.offer.amount, "currency": row.offer.currency},
                 "tax_mapping_version": row.offer.tax_mapping_version}
                for row in rows
            ],
        }


@dataclass(frozen=True)
class Judgement:
    evaluation_version: int
    action: str
    reason: str
    actor_id: str
    recorded_at: datetime
    contract_id: str | None = None
    handling: str | None = None

    def to_api(self):
        return {
            "evaluation_version": self.evaluation_version, "action": self.action, "reason": self.reason,
            "actor_id": self.actor_id, "recorded_at": wire_time(self.recorded_at),
            "contract_id": self.contract_id, "handling": self.handling,
        }


@dataclass
class Workspace:
    version: int = 1
    runs: list[Run] = field(default_factory=list)
    declined: bool = False
    pending_handoff: str | None = None
    handoffs: dict[str, Handoff] = field(default_factory=dict)
    closed_handoffs: dict[str, frozenset[str]] = field(default_factory=dict)
    clarifications: list[tuple[int, str, datetime]] = field(default_factory=list)
    receipts: dict[tuple[str, str, str], tuple[tuple, dict]] = field(default_factory=dict)
    activity: list[tuple[int, str, str, datetime]] = field(default_factory=list)
    judgements: list[Judgement] = field(default_factory=list)
    overdue_notices: list[OverdueNotice] = field(default_factory=list)

    def eligible_at(self, version: int | None):
        """Resolve the receipt's evaluation, even when newer runs exist."""
        if version is None or not 1 <= version <= len(self.runs):
            return {}
        return self.runs[version - 1].decision.eligible

    def source_failed(self, run: Run) -> bool:
        """A reviewer established that this result came from missing data, so it is not a valid evaluation."""
        return any(row.evaluation_version == run.version and row.action == "report_source_failure"
                   for row in self.judgements)

    def conclusion(self, run: Run) -> Decision:
        """The saved decision, unless its evidence was withdrawn. The original stays in ``run``."""
        if not self.source_failed(run):
            return run.decision
        return Decision("needs_review", "source_unavailable", run.decision.assessment_ref, run.decision.profile_version, (),
                        rule_version=run.decision.rule_version)


class MatchingService:
    def __init__(
        self, repository: Repository, sources: MatchingInputs, *, service_capabilities: ServiceCapabilityGate,
        catalog: EventCatalog, clock=utc_now, contract_links: ContractLinkPort | None = None,
    ):
        self.repository = repository
        self.sources = sources
        self.service_capabilities = service_capabilities
        self.catalog = catalog
        self.clock = clock
        self.contract_links = contract_links

    def _check_display(self, tenant_id, *, required=True):
        allowed = self.service_capabilities.permits(tenant_id, MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
        if required and not allowed:
            raise PlatformError(403, "COMPANY_CAPABILITY_NOT_APPROVED", "目前無法展示模型組合。")
        return allowed

    def _read_source(self, subject):
        try:
            return self.sources.read(*subject)
        except _SOURCE_UNAVAILABLE_ERRORS:
            raise PlatformError(
                503, "matching_source_unavailable", "匹配資料來源暫時無法讀取，請稍後重試。", retryable=True,
            ) from None

    def _read_subscribed(self, tenant_id, handoff_id):
        try:
            return self.sources.subscribed_portfolios(tenant_id, handoff_id)
        except _SOURCE_UNAVAILABLE_ERRORS:
            raise PlatformError(
                503, "matching_source_unavailable", "訂閱確認來源暫時無法讀取，請稍後重試。", retryable=True,
            ) from None

    def _inputs(self, subject):
        inputs = self._read_source(subject)
        if not inputs.exists:
            raise PlatformError(404, "matching_subject_not_found", "找不到客戶。")
        return inputs

    def get(self, subject, *, member=False, run_version=None):
        self._check_display(subject[0])
        inputs = self._read_source(subject) if member else self._inputs(subject)
        if not inputs.exists:
            return self._pending(member)
        workspace = self.repository.for_tenant(subject[0]).read(lambda state: state.matching_workspaces.get(subject))
        if workspace is None:
            if run_version is not None:
                raise PlatformError(404, "matching_evaluation_not_found", "找不到該次評估。")
            return self._pending(member)
        view = self._view(workspace, evaluate(inputs, self.clock()), member=member, run_version=run_version)
        if member:
            return self._sale_view(workspace, view, self._blocked_for_sale(subject[0], inputs))
        if run_version is not None:
            return view
        return self._staff_sale_view(subject, view, workspace.eligible_at(view["evaluation_version"]), inputs)

    def contract_impact(self, context: ActorContext, customer_id, *, previous_version, current_version):
        """Compare two committed evaluations and the contracts they reach. Never writes or ends a contract."""
        # No route guards this read yet, so repeat the staff rule of the matching routes here.
        if context.principal_type != "staff" or "suitability_reviewer" not in context.roles:
            raise PlatformError(403, "matching_staff_required", "需要適合度審查人員權限。")
        if not valid_version(previous_version) or not valid_version(current_version) or previous_version >= current_version:
            raise PlatformError(422, "matching_invalid_version", "請依先後指定兩個評估版本。")
        subject = (context.tenant_id, customer_id)
        self._check_display(subject[0])
        inputs = self._inputs(subject)
        workspace = self.repository.for_tenant(subject[0]).read(lambda state: state.matching_workspaces.get(subject))
        runs = {} if workspace is None else {run.version: run for run in workspace.runs}
        if previous_version not in runs or current_version not in runs:
            raise PlatformError(404, "matching_evaluation_not_found", "找不到該次評估。")
        previous, current = runs[previous_version], runs[current_version]
        before, after = workspace.conclusion(previous), workspace.conclusion(current)

        request = ContractImpactRequest(context, customer_id, previous_version, current_version)
        snapshot = self._read_contracts(request)
        # Approval can be withdrawn while the provider answers.
        self._check_display(subject[0])
        now = self.clock()
        return {
            "customer_id": customer_id,
            "previous": self._evaluation_basis(previous, before), "current": self._evaluation_basis(current, after),
            "is_latest": current is workspace.runs[-1],
            "stale": workspace.runs[-1].decision != evaluate(inputs, now),
            "portfolios": compare_portfolios(before, after),
            **project_contract_impact(request, before, after, snapshot, now),
        }

    def _read_contracts(self, request):
        """The provider call stays outside any repository transaction."""
        try:
            return self.contract_links.read(request) if self.contract_links is not None else None
        except ForbiddenError:
            raise PlatformError(403, "matching_contract_access_denied", "無法讀取客戶契約關聯。") from None
        except _SOURCE_UNAVAILABLE_ERRORS:
            return None

    @staticmethod
    def _evaluation_basis(run, decision):
        return {
            "evaluation_version": run.version, "evaluated_at": wire_time(run.evaluated_at),
            "state": decision.state, "reason": decision.reason, "rule_version": decision.rule_version,
            "assessment_ref": decision.assessment_ref, "profile_version": decision.profile_version,
        }

    def staff_command(self, subject, actor_id, key, expected, action, *, correlation_id):
        def act(workspace, live, now):
            if action == "request_clarification":
                # A No Match can rest on a wrong fact. Opening a clarification never changes the conclusion.
                can_clarify = live.state != "eligible" or any(row.state == "needs_review" for row in live.candidates)
                if not can_clarify or not workspace.runs or workspace.runs[-1].decision != live:
                    raise PlatformError(409, "matching_clarification_unavailable", "重新整理匹配結果後再送出釐清。")
                run = workspace.runs[-1]
                if not any(item[0] == run.version for item in workspace.clarifications):
                    workspace.version += 1
                    workspace.clarifications.append((run.version, actor_id, now))
                return
            # The same data can turn out to be right after all. Then the withdrawn result needs a new one.
            self._update(subject[0], workspace, live, now, renew=bool(workspace.runs) and workspace.source_failed(workspace.runs[-1]))

        return self._command(subject, actor_id, key, expected, "staff", (action,), act, correlation_id)

    def clarification(self, subject, *, run_version=None):
        """S03.2: what the reviewer needs to judge one evaluation. Never evaluates or writes."""
        self._check_display(subject[0])
        inputs = self._inputs(subject)
        workspace = self.repository.for_tenant(subject[0]).read(lambda state: state.matching_workspaces.get(subject))
        if workspace is None or not workspace.runs:
            if run_version is not None:
                raise PlatformError(404, "matching_evaluation_not_found", "找不到該次評估。")
            workspace = Workspace()
        return self._clarification_view(subject, workspace, evaluate(inputs, self.clock()), run_version)

    def record_judgement(self, context: ActorContext, customer_id, key, expected, action, reason, *,
                         contract_id=None, handling=None, correlation_id):
        subject = (context.tenant_id, customer_id)
        payload = (action, reason, contract_id, handling)
        proven = None
        if action == "propose_service_handling":
            self._check_display(subject[0])
            workspace = self.repository.for_tenant(subject[0]).read(lambda state: state.matching_workspaces.get(subject))
            # A replay returns its receipt even while the contract source is down.
            if workspace is None or (context.actor_id, "judgement", key) not in workspace.receipts:
                proven = self._contract_basis(context, customer_id, workspace, contract_id)

        def act(workspace, live, now):
            if not workspace.runs or workspace.runs[-1].decision != live:
                raise PlatformError(409, "matching_clarification_unavailable", "重新整理匹配結果後再送出釐清。")
            run = workspace.runs[-1]
            if action not in self._allowed_judgements(workspace, live):
                raise PlatformError(409, "matching_judgement_unavailable", "目前的評估結果不適用此項判斷。")
            if action == "propose_service_handling" and proven != run.version:
                raise PlatformError(409, "matching_clarification_unavailable", "重新整理匹配結果後再送出釐清。")
            workspace.version += 1
            workspace.judgements.append(Judgement(run.version, action, reason, context.actor_id, now, contract_id, handling))

        return self._command(subject, context.actor_id, key, expected, "judgement", payload, act, correlation_id)

    def _contract_basis(self, context, customer_id, workspace, contract_id):
        """Prove the contract is this customer's and still in force. Return the evaluation it was read for."""
        version = workspace.runs[-1].version if workspace is not None and workspace.runs else 0
        if version < 2:
            raise PlatformError(409, "matching_judgement_unavailable", "重評後才能提出既有服務的處理建議。")
        request = ContractImpactRequest(context, customer_id, version - 1, version)
        in_force = contract_in_force(request, self._read_contracts(request), contract_id, self.clock())
        if in_force is None:
            raise PlatformError(503, "matching_contract_unverified", "暫時無法核對客戶契約，請稍後重試。", retryable=True)
        if not in_force:
            raise PlatformError(409, "matching_contract_not_in_force", "找不到這位客戶仍有效的契約。")
        return version

    @staticmethod
    def _allowed_judgements(workspace, live):
        """What fits the latest evaluation. A stale result must be evaluated again first."""
        if not workspace.runs or workspace.runs[-1].decision != live or workspace.source_failed(workspace.runs[-1]):
            return []
        allowed = {"propose_rule_review"}
        if live.state != "eligible" or any(row.state == "needs_review" for row in live.candidates):
            allowed |= {"explain", "request_correction"}
        if live.state == "no_match":
            allowed |= {"confirm_no_match", "report_source_failure"}
        if len(workspace.runs) > 1:
            allowed.add("propose_service_handling")
        return sorted(allowed)

    def _website_corrections(self, subject):
        """None means unknown. An outage here must not hide the rest of the case."""
        read = getattr(self.sources, "website_corrections", None)
        try:
            return None if read is None else read(*subject)
        except _SOURCE_UNAVAILABLE_ERRORS:
            return None

    def _clarification_view(self, subject, workspace, live, run_version=None):
        current = workspace.runs[-1] if workspace.runs else None
        run = current if run_version is None else next((row for row in workspace.runs if row.version == run_version), None)
        if run_version is not None and run is None:
            raise PlatformError(404, "matching_evaluation_not_found", "找不到該次評估。")
        corrections = self._website_corrections(subject)
        latest = run is current
        return {
            "customer_id": subject[1], "version": workspace.version,
            "evaluation_version": run.version if run else None,
            "stale": current is not None and current.decision != live,
            "profile_updated_at": self._time(run and run.decision.profile and run.decision.profile.updated_at),
            "profile_valid_until": self._time(run and run.decision.profile_valid_until),
            "customer_profile": self._customer_profile(run and run.decision.profile),
            # Kept with each listing as evaluated, so a historical run shows what the model required then.
            "requirements": [
                {"portfolio_ref": row.listing.portfolio_ref, "min_horizon_months": row.listing.min_horizon_months,
                 "liquidity_needs": None if row.listing.liquidity_needs is None else sorted(row.listing.liquidity_needs)}
                for row in (run.decision.candidates if run else ())
            ],
            "progress": self._progress(workspace, run, live, corrections) if run and latest else None,
            "website_corrections": None if corrections is None else [
                {"id": row.reference, "status": row.status, "requested_fields": list(row.requested_fields),
                 "requested_at": wire_time(row.requested_at), "last_reply_at": self._time(row.last_reply_at),
                 "related": row.related}
                for row in corrections[:20]
            ],
            "judgements": [row.to_api() for row in reversed(workspace.judgements[-100:])],
            "allowed_actions": self._allowed_judgements(workspace, live) if latest else [],
        }

    @staticmethod
    def _time(value):
        return wire_time(value) if value else None

    @staticmethod
    def _progress(workspace, run, live, corrections):
        """Where the latest evaluation stands in S03.2. New facts start again from the new result."""
        if run.decision != live:
            return None
        if workspace.source_failed(run):
            return "source_failed"
        if live.state == "eligible" and not any(row.state == "needs_review" for row in live.candidates):
            return None
        last = MatchingService._standing_judgement(workspace, run)
        related = [row for row in corrections or () if row.related]
        # A reply counts until an assessment made after it has used the new answers.
        assessed_at = run.decision.profile and run.decision.profile.assessed_at
        replied_at = max((row.last_reply_at for row in related if row.last_reply_at
                          and (assessed_at is None or row.last_reply_at > assessed_at)), default=None)
        replied = replied_at is not None and (last is None or last.recorded_at < replied_at)
        if last is not None and last.action == "confirm_no_match" and not replied:
            return "no_match_confirmed"
        if any(row.last_reply_at is None for row in related):
            return "waiting_customer"
        if replied:
            return "customer_replied"
        if last is not None and last.action == "request_correction":
            # Only M01 can ask the customer. Until it has, nobody is waiting for a reply.
            return "correction_unverified" if corrections is None else "correction_pending"
        # The explanation is on record, yet the same requirement still blocks. The rule result stands.
        return "rule_conflict" if last is not None else "clarifiable"

    @staticmethod
    def _standing_judgement(workspace, run):
        """The last judgement that still applies. A requested correction outlives a catalog change, not new answers."""
        same_answers = {row.version for row in workspace.runs
                        if row.decision.assessment_ref == run.decision.assessment_ref}
        last = next((row for row in reversed(workspace.judgements) if row.evaluation_version in same_answers
                     and row.action in {"explain", "request_correction", "confirm_no_match"}), None)
        if last is None or last.evaluation_version == run.version or last.action == "request_correction":
            return last
        return None

    def work_items(self, context: ActorContext):
        """Cases waiting for the caller's role, for the shared workbench. The case itself stays the only record."""
        self._check_display(context.tenant_id)
        workspaces = self.repository.for_tenant(context.tenant_id).read(lambda state: {
            customer: workspace for (tenant, customer), workspace in state.matching_workspaces.items()
            if tenant == context.tenant_id and workspace.judgements
        })
        items = []
        for customer, workspace in sorted(workspaces.items()):
            run = workspace.runs[-1]
            if "contract_operator" in context.roles:
                proposals = {row.contract_id: row for row in workspace.judgements if row.action == "propose_service_handling"}
                items += [{"kind": "service_handling", "customer_id": customer, "contract_id": row.contract_id,
                           "handling": row.handling, "reason": row.reason, "evaluation_version": row.evaluation_version,
                           "superseded": row.evaluation_version != run.version} for row in proposals.values()]
            if context.roles.isdisjoint({"cms_operator", "suitability_reviewer"}):
                continue
            corrections = self._website_corrections((context.tenant_id, customer))
            progress = self._progress(workspace, run, run.decision, corrections)
            asked = self._standing_judgement(workspace, run)
            if "cms_operator" in context.roles and progress in {"correction_pending", "correction_unverified"}:
                items.append({"kind": "correction", "customer_id": customer, "reason": asked.reason,
                              "evaluation_version": asked.evaluation_version, "verified": corrections is not None,
                              "other_requests": bool(corrections)})
            if "suitability_reviewer" in context.roles and progress == "customer_replied":
                items.append({"kind": "reply", "customer_id": customer, "evaluation_version": run.version,
                              "assessment_ref": run.decision.assessment_ref})
        return {"tenant_id": context.tenant_id, "items": items}

    @staticmethod
    def _candidate_versions(view):
        return {row["portfolio_ref"]: (row["listing_version"], row["description_version"])
                for row in view["candidates"]}

    def _staff_sale_view(self, subject, view, evaluated, inputs=None):
        """Annotate returned versions only. A pause never changes a run or its receipt."""
        if not any(row["state"] == "eligible" for row in view["candidates"]):
            return view
        versions = self._candidate_versions(view)
        check = getattr(self.sources, "blocked_for_sale", None)
        try:
            # POST has already committed. Re-read the catalogue in case it moved
            # during evaluation, and compare a replay against its original versions.
            if inputs is None:
                inputs = self.sources.read(*subject)
            blocked = check(subject[0], versions) if check is not None else None
        except _SOURCE_UNAVAILABLE_ERRORS:
            blocked = None

        # Preserve multiplicity. Conflicting listings or two active prices cannot
        # prove an old offer is still available, even when one version matches.
        listings, offers = {}, {}
        complete = inputs is not None and inputs.exists and inputs.listings is not None and inputs.offers is not None
        if blocked is not None and complete:
            for item in inputs.listings:
                listings.setdefault(item.portfolio_ref, []).append(item)
            now = self.clock()
            for offer in inputs.offers:
                if offer.valid_from <= now < offer.valid_until:
                    offers.setdefault((offer.portfolio_ref, offer.listing_version), []).append(offer)

        def status(row):
            ref = row["portfolio_ref"]
            if blocked is None:
                return "unknown"
            if ref in blocked:
                return "unavailable"
            current = listings.get(ref, ())
            active = offers.get((ref, row["listing_version"]), ())
            if not complete or len(current) > 1 or len(active) > 1:
                return "unknown"
            if not current or current[0].state != "approved" or not active:
                return "unavailable"
            if versions[ref] != (current[0].listing_version, current[0].description_version):
                return "unavailable"
            if active[0].offer_version != row["offer"]["offer_version"]:
                return "unavailable"
            # A reused version can mask different terms, including the contract
            # package which the staff response does not expose.
            original = evaluated.get(ref)
            if original is None or current[0] != original.listing or active[0] != original.offer:
                return "unknown"
            return "available"

        return dict(view, candidates=[
            dict(row, sale_status=status(row)) if row["state"] == "eligible" else row
            for row in view["candidates"]
        ])

    def _blocked_for_sale(self, tenant_id, inputs, saved=None):
        # Sale restrictions are read on demand, outside the assessment digest.
        check = getattr(self.sources, "blocked_for_sale", None)
        if check is None:
            return frozenset()  # No catalogue bound to this provider.
        # Use the versions the customer saw on replay. M05 checks only its
        # own models so other providers keep their original receipt rules.
        if saved is not None:
            versions = self._candidate_versions(saved)
        else:
            versions = {row.portfolio_ref: (row.listing_version, row.description_version)
                        for row in inputs.listings or ()}
        try:
            return check(tenant_id, versions)
        except _SOURCE_UNAVAILABLE_ERRORS:
            raise PlatformError(
                503, "matching_source_unavailable", "可售版本暫時無法讀取，請稍後重試。", retryable=True,
            ) from None

    @staticmethod
    def _sale_view(workspace, view, blocked):
        """Filter both current and replayed responses without rewriting a stored receipt."""
        if not blocked:
            return view
        rows = [row for row in view["candidates"] if row["portfolio_ref"] not in blocked]
        result = dict(view, candidates=rows)
        if view["candidates"] and not rows:
            result.update(state="no_match", reason="no_eligible_listing")
        key = view["handoff_id"]
        if key and not blocked.isdisjoint(workspace.handoffs[key].portfolio_refs):
            result["handoff_id"] = None
        return result

    def available_services(self, subject):
        """Sales sees what the member may choose and a neutral state. Never a reason or an answer."""
        self._check_display(subject[0])
        inputs = self._inputs(subject)
        workspace = self.repository.for_tenant(subject[0]).read(lambda state: state.matching_workspaces.get(subject))
        view = self._pending(True) if workspace is None else self._view(workspace, evaluate(inputs, self.clock()), member=True)
        view = self._sale_view(workspace, view, self._blocked_for_sale(subject[0], inputs))
        handoff = workspace.handoffs[view["handoff_id"]] if view["handoff_id"] else None
        return {
            "customer_id": subject[1], "evaluated_at": view["evaluated_at"], "declined": view["declined"],
            "state": {"eligible": "available", "no_match": "none"}.get(view["state"], "pending"),
            "services": [
                {name: row[name] for name in ("portfolio_ref", "listing_version", "name", "description", "offer")}
                for row in view["candidates"]
            ],
            "selected_portfolio_refs": list(handoff.portfolio_refs) if handoff else [],
        }

    def member_command(self, subject, actor_id, key, expected, action, refs, *, correlation_id):
        refs = tuple(sorted(refs))

        def act(workspace, live, now, blocked):
            if not workspace.runs:
                raise PlatformError(409, "matching_not_started", "尚無可處理的匹配結果。")
            if workspace.pending_handoff and self._read_subscribed(subject[0], workspace.pending_handoff):
                raise PlatformError(409, "matching_already_subscribed", "訂閱已成立，請使用既有契約流程。")
            if action == "decline":
                if not workspace.declined:
                    workspace.declined = True
                    self._close_handoff(subject[0], workspace)
                    workspace.version += 1
                return
            if action == "resume":
                if workspace.declined:
                    workspace.declined = False
                    workspace.version += 1
                return
            if workspace.declined or workspace.runs[-1].decision != live:
                raise PlatformError(409, "matching_selection_blocked", "本次匹配已放棄或有資料更新。")
            eligible = live.eligible
            if not refs or not set(refs) <= eligible.keys():
                raise PlatformError(409, "matching_selection_ineligible", "只能選擇目前符合資格的模型組合。")
            packages = {eligible[ref].offer.package_version_id for ref in refs}
            if len(packages) != 1:
                raise PlatformError(409, "matching_incompatible_offers", "所選組合須使用同一核准契約文件包。")
            if workspace.pending_handoff:
                handoff = workspace.handoffs[workspace.pending_handoff]
                if handoff.portfolio_refs == refs:
                    return
                if blocked.isdisjoint(handoff.portfolio_refs):
                    raise PlatformError(409, "matching_handoff_pending", "請先結束已選擇的交接，再重新選擇。")
                self._close_handoff(subject[0], workspace)
            handoff = Handoff(str(uuid4()), workspace.runs[-1], refs)
            workspace.handoffs[handoff.id] = handoff
            workspace.pending_handoff = handoff.id
            workspace.version += 1

        return self._command(subject, actor_id, key, expected, "member", (action, refs), act, correlation_id)

    def subscription_input(self, tenant_id, customer_id, handoff_id):
        """UC04 owner reads exact eligible selections and fixed prices at its own acceptance boundary."""
        if not handoff_id or not self._check_display(tenant_id, required=False):
            return None
        subject = (tenant_id, customer_id)
        try:
            inputs = self._read_source(subject)
        except PlatformError as exc:
            if exc.code == "matching_source_unavailable":
                return None
            raise
        workspace = self.repository.for_tenant(subject[0]).read(lambda state: state.matching_workspaces.get(subject))
        if not inputs.exists or workspace is None or workspace.pending_handoff != handoff_id or workspace.declined:
            return None
        handoff = workspace.handoffs[handoff_id]
        if (not self._blocked_for_sale(subject[0], inputs).isdisjoint(handoff.portfolio_refs)
                or handoff.run.decision != evaluate(inputs, self.clock())):
            return None
        return handoff.to_subscription_input(customer_id)

    def refresh_tracked(self, assessed_subjects=(), *, tenant_id=None):
        """Handle completed assessments, material changes and expiry without operator override."""
        store = self.repository.for_tenant(tenant_id)
        subjects = store.read(lambda state: set(state.matching_workspaces))
        unavailable = None
        for subject in sorted(subjects | set(assessed_subjects)):
            if tenant_id is not None and subject[0] != tenant_id:
                raise PlatformError(403, "MATCHING_TENANT_MISMATCH")
            try:
                current = store.read(lambda state: state.matching_workspaces.get(subject))
                inputs = self._read_source(subject)
                if current is None and not inputs.exists:
                    continue
                now = self.clock()
                live = evaluate(inputs, now)
                needs_notice = self._is_overdue(live, now) and not (
                    current and any(row.profile_valid_until == live.profile_valid_until for row in current.overdue_notices)
                )
                if current and current.runs and current.runs[-1].decision == live and not needs_notice:
                    continue
                continuing = self._read_continuing_services(subject) if needs_notice else None

                def update(state):
                    observed = self._read_source(subject)
                    now = self.clock()
                    fresh_live = evaluate(observed, now)
                    workspace = state.matching_workspaces.setdefault(subject, Workspace())
                    changed = self._update(subject[0], workspace, fresh_live, now)
                    if changed:
                        self._record(state, subject, workspace, "worker", _SYSTEM_ACTOR_ID, "refresh", new_id(), now)
                    if needs_notice and self._is_overdue(fresh_live, now) and fresh_live.profile_valid_until == live.profile_valid_until:
                        self._queue_overdue_notice(state, subject, workspace, fresh_live, now, continuing)

                store.atomic(update)
            except PlatformError as exc:
                if exc.code != "matching_source_unavailable":
                    raise
                if unavailable is None:
                    unavailable = exc
        if unavailable is not None:
            raise unavailable

    def metrics(self, tenant_id, cohort=None):
        now = self.clock()
        cohort = cohort or f"{now:%Y-%m}/{RULE_VERSION}"
        workspaces = self.repository.for_tenant(tenant_id).read(lambda state: {
            customer: workspace for (tenant, customer), workspace in state.matching_workspaces.items() if tenant == tenant_id
        })
        evaluated, matched, recommended, subscribed = set(), set(), set(), set()
        unmatched: dict[str, set] = {}
        due, reassessed, overdue = set(), set(), set()
        for customer, workspace in workspaces.items():
            valid = [run for run in workspace.runs if run.decision.valid_evaluation and not workspace.source_failed(run)]
            counted = [run for run in valid if run.cohort == cohort]
            if counted and counted[-1].decision.state == "no_match":
                decision = counted[-1].decision
                for reason in {row.reason for row in decision.candidates} or {decision.reason}:
                    unmatched.setdefault(reason, set()).add(customer)
            for deadline in {run.decision.profile_valid_until for run in counted}:
                if deadline is None or deadline > now:
                    continue
                renewed = [run for run in valid if (run.decision.profile_valid_until or deadline) > deadline]
                due.add((customer, deadline))
                if any(run.evaluated_at <= deadline for run in renewed):
                    reassessed.add((customer, deadline))
                elif not renewed:
                    overdue.add((customer, deadline))
            for run in counted:
                evaluated.add(customer)
                if run.decision.eligible:
                    matched.add(customer)
                    recommended.update((customer, ref) for ref in run.decision.eligible)
            for handoff in workspace.handoffs.values():
                if handoff.run.cohort != cohort:
                    continue
                confirmed = workspace.closed_handoffs.get(handoff.id)
                if confirmed is None and workspace.pending_handoff == handoff.id:
                    confirmed = self._read_subscribed(tenant_id, handoff.id)
                subscribed.update((customer, ref) for ref in (confirmed or frozenset()) & set(handoff.portfolio_refs))
        accepted = len(subscribed & recommended)
        return {
            "cohort": cohort, "as_of": wire_time(now),
            "evaluated_members": len(evaluated), "matched_members": len(matched),
            "recommended_portfolios": len(recommended), "subscribed_portfolios": accepted,
            "match_rate": len(matched) / len(evaluated) if evaluated else None,
            "acceptance_rate": accepted / len(recommended) if recommended else None,
            "no_match_reasons": [{"reason": reason, "members": len(members)} for reason, members in sorted(unmatched.items())],
            "due_reassessments": len(due), "completed_reassessments": len(reassessed), "overdue_reassessments": len(overdue),
            "reassessment_rate": len(reassessed) / len(due) if due else None,
        }

    def _command(self, subject, actor_id, key, expected, mode, payload, act, correlation_id):
        receipt = (actor_id, mode, key)

        def run(state):
            # Receipts can contain approved descriptions, prices and a handoff ID.
            # A previous success is never authority to disclose them again.
            exit_action = mode == "member" and payload[0] in {"decline", "resume"}
            display = self._check_display(subject[0], required=not exit_action)
            inputs = self._inputs(subject)
            workspace = state.matching_workspaces.setdefault(subject, Workspace())
            saved = workspace.receipts.get(receipt)
            if saved is not None and saved[0] != payload:
                raise PlatformError(409, "matching_idempotency_conflict", "此重試鍵已用於其他操作。")
            blocked = frozenset()
            if mode == "member" and display:
                blocked = self._blocked_for_sale(subject[0], inputs, saved[1] if saved is not None else None)
            if mode == "member" and payload[0] == "select" and not blocked.isdisjoint(payload[1]):
                raise PlatformError(409, "matching_selection_ineligible", "該模型目前無法新訂閱，請重新選擇。")
            if saved is not None:
                response = saved[1]
                if mode == "member":
                    response = self._sale_view(workspace, response, blocked)
                evaluated = workspace.eligible_at(response["evaluation_version"]) if mode == "staff" else None
                return response if display else self._exit_view(response), True, evaluated
            if workspace.version != expected:
                raise PlatformError(412, "matching_version_conflict", "匹配版本已更新，請重新載入。")
            now = self.clock()
            live = evaluate(inputs, now)
            if mode == "member":
                act(workspace, live, now, blocked)
            else:
                act(workspace, live, now)
            self._record(state, subject, workspace, mode, actor_id, payload[0], correlation_id, now)
            response = (self._clarification_view(subject, workspace, live) if mode == "judgement"
                        else self._view(workspace, live, member=mode == "member"))
            if mode == "member":
                response = self._sale_view(workspace, response, blocked)
            if not display:
                response = self._exit_view(response)
            workspace.receipts[receipt] = (payload, response)
            return response, False, live.eligible if mode == "staff" else None

        response, replayed, evaluated = self.repository.for_tenant(subject[0]).atomic(run)
        if mode == "staff":
            response = self._staff_sale_view(subject, response, evaluated)
        return response, replayed

    def _record(self, state, subject, workspace, mode, actor_id, action, correlation_id, now):
        """Record one accepted command or material automatic re-evaluation in the caller's transaction."""
        tenant_id, customer_id = subject
        operation, purpose = _OPERATIONS[mode]
        current = workspace.runs[-1]
        workspace.activity.append((workspace.version, actor_id, action, now))
        # A new command can confirm an unchanged evaluation. Sequence actions
        # independently of CAS versions, using the tenant/customer activity log.
        sequence = len(workspace.activity)
        state.audit_events.append(AuditEvent(
            id=new_id(), tenant_id=tenant_id, actor_id=actor_id, purpose=purpose, action=operation,
            aggregate_type="portfolio_matching", aggregate_id=customer_id, aggregate_version=workspace.version,
            correlation_id=correlation_id, result="succeeded", reason_code=action, recorded_at=now,
        ))
        event = OutboxEvent(
            event_id=new_id(), event_type="portfolio_matching.action_recorded", tenant_id=tenant_id,
            aggregate_type="portfolio_matching", aggregate_id=customer_id, aggregate_version=workspace.version,
            sequence_no=sequence, correlation_id=correlation_id, causation_id=None,
            idempotency_key=f"portfolio_matching:{customer_id}:{sequence}", classification="customer_confidential",
            payload={
                "action": action, "actor_id": actor_id, "purpose": purpose,
                "evaluation_version": current.version, "rule_version": current.decision.rule_version,
            },
            occurred_at=now, emitted_at=now,
        )
        self.catalog.validate(event.envelope())
        state.outbox[(tenant_id, event.event_id)] = event

    def _exit_view(self, response):
        return self._pending(member=True) | {"version": response["version"], "declined": response["declined"]}

    def _close_handoff(self, tenant_id, workspace):
        handoff_id = workspace.pending_handoff
        if handoff_id is not None:
            workspace.closed_handoffs[handoff_id] = self._read_subscribed(tenant_id, handoff_id)
            workspace.pending_handoff = None

    def overdue_notices(self, subject, *, member=False):
        self._check_display(subject[0])
        if member:
            self._read_source(subject)
        else:
            self._inputs(subject)
        workspace = self.repository.for_tenant(subject[0]).read(lambda state: state.matching_workspaces.get(subject))
        items = list(reversed(workspace.overdue_notices[-50:])) if workspace is not None else []
        if member:
            return {"notices": [row.to_member_api() for row in items]}
        return {"customer_id": subject[1], "notices": [row.to_staff_api() for row in items]}

    @staticmethod
    def _is_overdue(decision: Decision, now: datetime) -> bool:
        return (
            decision.reason == "profile_expired_or_incomplete"
            and decision.profile_valid_until is not None
            and decision.profile_valid_until <= now
        )

    def _read_continuing_services(self, subject):
        read = getattr(self.sources, "continuing_services", None)
        if read is None:
            return None
        try:
            result = read(*subject)
        except _SOURCE_UNAVAILABLE_ERRORS:
            return None
        if result is None:
            return None
        services, contract_ids = result
        return tuple(sorted(set(services))), tuple(sorted(set(contract_ids)))

    def _queue_overdue_notice(self, state, subject, workspace, decision, now, continuing) -> None:
        if any(row.profile_valid_until == decision.profile_valid_until for row in workspace.overdue_notices):
            return
        if not workspace.runs:
            return
        notice = OverdueNotice(
            notice_id=new_id(),
            evaluation_version=workspace.runs[-1].version,
            profile_valid_until=decision.profile_valid_until,
            suspended_scope=OVERDUE_SUSPENDED_SCOPE,
            continuing_services=continuing[0] if continuing is not None else (),
            continuing_contract_ids=continuing[1] if continuing is not None else (),
            continuing_services_known=continuing is not None,
            template_version=OVERDUE_TEMPLATE_VERSION,
            policy_status=OVERDUE_POLICY_STATUS,
            state="queued",
            idempotency_key=f"overdue_notice:{subject[1]}:{wire_time(decision.profile_valid_until)}",
            attempts=0,
            provider_receipt_ref=None,
            last_error_code=None,
            created_at=now,
            sent_at=None,
            updated_at=now,
        )
        workspace.overdue_notices.append(notice)
        emit_overdue_notice_event(
            state, self.catalog, subject[0], subject[1], workspace, notice,
            actor_id=_SYSTEM_ACTOR_ID, correlation_id=new_id(), now=now,
        )

    def _update(self, tenant_id, workspace, decision, now, *, renew=False) -> bool:
        if workspace.runs and workspace.runs[-1].decision == decision and not renew:
            return False
        workspace.version += 1
        workspace.runs.append(Run(len(workspace.runs) + 1, decision, now))
        self._close_handoff(tenant_id, workspace)
        return True

    @staticmethod
    def _customer_profile(profile):
        """The customer's own answers next to the approved limits, as this evaluation used them."""
        if profile is None:
            return None
        return {
            "assessed_at": MatchingService._time(profile.assessed_at), "risk_tolerance": profile.risk_tolerance,
            "horizon_months": profile.horizon_months, "liquidity_need": profile.liquidity_need,
            "preferred_risk": profile.preferred_risk,
            "allowed_risks": sorted(profile.allowed_risks, key=lambda risk: (RISK_ORDER.get(risk, len(RISK_ORDER)), risk)),
            "restricted_markets": sorted(profile.restricted_markets),
            "denied_services": None if profile.denied_services is None else sorted(profile.denied_services),
        }

    @staticmethod
    def _pending(member):
        result = {
            "version": 1, "evaluation_version": None, "evaluated_at": None, "rule_version": None,
            "state": "needs_review", "reason": "evaluation_pending", "declined": False, "handoff_id": None,
            "candidates": [],
        }
        if not member:
            result.update(assessment_ref=None, profile_version=None, cohort=None, stale=False, clarification_requested=False, history=[])
        return result

    def _view(self, workspace, live, *, member, run_version=None):
        if not workspace.runs:
            return self._pending(member)
        current = workspace.runs[-1]
        run = current if run_version is None else next((row for row in workspace.runs if row.version == run_version), None)
        if run is None:
            raise PlatformError(404, "matching_evaluation_not_found", "找不到該次評估。")
        stale = current.decision != live
        decision = run.decision
        shown = workspace.conclusion(current) if run is current else decision
        safe_state = "needs_review" if stale else shown.state
        reason = "evaluation_stale" if stale else shown.reason
        rows = decision.candidates
        if member:
            rows = () if stale or workspace.declined else tuple(decision.eligible.values())
            if reason not in {"eligible_listings", "evaluation_stale"}:
                reason = "no_eligible_listing" if safe_state == "no_match" else "evaluation_pending"
        result = {
            "version": workspace.version, "evaluation_version": run.version,
            "evaluated_at": wire_time(run.evaluated_at), "rule_version": decision.rule_version,
            "state": safe_state if member or run is current else decision.state,
            "reason": reason if member or run is current else decision.reason,
            "declined": workspace.declined, "handoff_id": workspace.pending_handoff if not stale else None,
            "candidates": [row.to_api() for row in rows],
        }
        if not member:
            result.update(
                assessment_ref=decision.assessment_ref, profile_version=decision.profile_version,
                cohort=run.cohort, stale=stale, clarification_requested=any(item[0] == run.version for item in workspace.clarifications),
                history=[
                    {"evaluation_version": old.version, "evaluated_at": wire_time(old.evaluated_at),
                     "state": old.decision.state, "rule_version": old.decision.rule_version}
                    for old in reversed(workspace.runs[-20:])
                ],
            )
        return result
