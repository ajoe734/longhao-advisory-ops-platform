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
from .rules import RULE_VERSION, Decision, evaluate
from .service_impact import (
    ContractImpactRequest, ContractLinkPort, compare_portfolios, project_contract_impact, valid_version,
)

_SYSTEM_ACTOR_ID = "00000000-0000-0000-0000-000000000001"
_OPERATIONS = {
    "staff": ("m03.evaluate_portfolio_matching", "suitability_review"),
    "member": ("m03.choose_member_portfolio_matching", "member_choice"),
    "worker": ("m03.refresh_portfolio_matching", "matching_refresh"),
}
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
        return self._view(workspace, evaluate(inputs, self.clock()), member=member, run_version=run_version)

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

        request = ContractImpactRequest(context, customer_id, previous_version, current_version)
        # The provider call stays outside any repository transaction.
        try:
            snapshot = self.contract_links.read(request) if self.contract_links is not None else None
        except ForbiddenError:
            raise PlatformError(403, "matching_contract_access_denied", "無法讀取客戶契約關聯。") from None
        except _SOURCE_UNAVAILABLE_ERRORS:
            snapshot = None
        # Approval can be withdrawn while the provider answers.
        self._check_display(subject[0])
        now = self.clock()
        return {
            "customer_id": customer_id,
            "previous": self._evaluation_basis(previous), "current": self._evaluation_basis(current),
            "is_latest": current is workspace.runs[-1],
            "stale": workspace.runs[-1].decision != evaluate(inputs, now),
            "portfolios": compare_portfolios(previous.decision, current.decision),
            **project_contract_impact(request, previous.decision, current.decision, snapshot, now),
        }

    @staticmethod
    def _evaluation_basis(run):
        decision = run.decision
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
            self._update(subject[0], workspace, live, now)

        return self._command(subject, actor_id, key, expected, "staff", (action,), act, correlation_id)

    def member_command(self, subject, actor_id, key, expected, action, refs, *, correlation_id):
        refs = tuple(sorted(refs))

        def act(workspace, live, now):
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
                raise PlatformError(409, "matching_handoff_pending", "請先結束已選擇的交接，再重新選擇。")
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
        if handoff.run.decision != evaluate(inputs, self.clock()):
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
                if current and current.runs and current.runs[-1].decision == live:
                    continue

                def update(state):
                    observed = self._read_source(subject)
                    now = self.clock()
                    workspace = state.matching_workspaces.setdefault(subject, Workspace())
                    if self._update(subject[0], workspace, evaluate(observed, now), now):
                        self._record(state, subject, workspace, "worker", _SYSTEM_ACTOR_ID, "refresh", new_id(), now)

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
        for customer, workspace in workspaces.items():
            for run in workspace.runs:
                if run.cohort != cohort or not run.decision.valid_evaluation:
                    continue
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
            if receipt in workspace.receipts:
                previous, response = workspace.receipts[receipt]
                if previous != payload:
                    raise PlatformError(409, "matching_idempotency_conflict", "此重試鍵已用於其他操作。")
                return response if display else self._exit_view(response), True
            if workspace.version != expected:
                raise PlatformError(412, "matching_version_conflict", "匹配版本已更新，請重新載入。")
            now = self.clock()
            live = evaluate(inputs, now)
            act(workspace, live, now)
            self._record(state, subject, workspace, mode, actor_id, payload[0], correlation_id, now)
            response = self._view(workspace, live, member=mode == "member")
            if not display:
                response = self._exit_view(response)
            workspace.receipts[receipt] = (payload, response)
            return response, False

        return self.repository.for_tenant(subject[0]).atomic(run)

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

    def _update(self, tenant_id, workspace, decision, now) -> bool:
        if workspace.runs and workspace.runs[-1].decision == decision:
            return False
        workspace.version += 1
        workspace.runs.append(Run(len(workspace.runs) + 1, decision, now))
        self._close_handoff(tenant_id, workspace)
        return True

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
        safe_state = "needs_review" if stale else decision.state
        reason = "evaluation_stale" if stale else decision.reason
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
