"""CRM source intake, rule lifecycle and comparable mature cohorts."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from .domain import (
    ActorContext, ConflictError, DependencyUnavailableError, ForbiddenError,
    NotFoundError, OPPORTUNITY_OPEN_STATES, Opportunity, ValidationError, new_id, require_uuid, wire_time,
)
from .repository import StoreState
from .service import CrmService, ServiceResponse, _Outcome
from .source_policy import (
    SOURCE_CONDITIONS, RuleSettings, SourceAssignment, SourceDecision, SourceGeneration, SourceInputs, SourceRule,
    cohort_key, cohort_month,
)

SUPERVISOR = {"sales_supervisor"}
CASE_ROLES = {"sales", "sales_supervisor"}
FAILURES = {"declined", "unsuitable", "application_failed"}
CONTACT_OUTCOMES = {"contacted", "unreachable", "interested", "deferred", "applying"}
UPGRADE_FROM = {"S03": "online", "S04": "standard"}


class SourceCrmService(CrmService):
    def list_source(self, context: ActorContext, source: str, *, correlation_id: str) -> ServiceResponse:
        operation = "get_crm_source"
        self._authorize(context, CASE_ROLES, operation=operation, correlation_id=correlation_id)
        source = self._source(source)
        provider = self._source_provider()
        now = self._clock()
        tenant = context.tenant_id
        supervisor = "sales_supervisor" in context.roles

        def read(state: StoreState) -> dict[str, Any]:
            active = self._active_rule(state, tenant, source, now)
            rules = self._source_rules(state, tenant, source)
            decisions = self._source_rows(state, tenant, source)
            preview = []
            if supervisor and active:
                preview = [self._decision_wire(state, tenant, row) for row in self._preview(state, tenant, source, now)]
            visible = [self._decision_wire(state, tenant, row) for row in decisions
                       if supervisor or (row.opportunity_id is not None
                           and state.source_assignments[(tenant, row.opportunity_id)].owner_id == context.actor_id)]
            return {
                "source": source, "as_of": wire_time(now), "policy_state": "TBD",
                "configuration": "synthetic" if getattr(provider, "is_fake", False) else "configured",
                "active_rule": active.number if active else None,
                "rules": [rule.wire() for rule in rules], "preview": preview, "decisions": visible,
                "allowed_actions": (["draft", "simulate", "approve", "return", "generate"] if supervisor else []),
            }

        return ServiceResponse(self.repository.read(read))

    def change_source_rule(
        self, context: ActorContext, source: str, body: dict[str, Any], *,
        expected_version: int | None, key: str, correlation_id: str,
    ) -> ServiceResponse:
        operation = "change_crm_source_rule"
        self._authorize(context, SUPERVISOR, operation=operation, correlation_id=correlation_id)
        source = self._source(source)
        self._body(body, {"action", "number", "settings", "effective_from"}, {"action", "number"})
        action = body["action"]
        if not isinstance(action, str) or action not in {"draft", "simulate", "approve", "return"}:
            raise ValidationError("unknown rule action", field_name="action")
        number = self._integer(body["number"], "number", 1, 2147483647)
        if action == "draft":
            self._body(body, {"action", "number", "settings", "effective_from"}, {"action", "number", "settings", "effective_from"})
            raw = body["settings"]
            fields = {"maturity_days", "minimum_sample", "minimum_signals"}
            self._body(raw, fields | {"renewal_window_days"}, fields)
            window = raw.get("renewal_window_days")
            if (window is not None) != (source == "S05"):
                raise ValidationError("renewal_window_days applies to S05 and is required for that source")
            settings = RuleSettings(
                self._integer(raw["maturity_days"], "maturity_days", 1, 3650),
                self._integer(raw["minimum_sample"], "minimum_sample", 1, 100000),
                self._integer(raw["minimum_signals"], "minimum_signals", 0, 100000),
                self._integer(window, "renewal_window_days", 1, 3650) if window is not None else None,
            )
            effective = self._parse_time(body["effective_from"], "effective_from")
        else:
            self._body(body, {"action", "number"}, {"action", "number"})
        tenant = context.tenant_id
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            self._snapshot_initial_rule(state, tenant, source)
            rules = self._source_rules(state, tenant, source)
            storage_key = (tenant, source, number)
            if action == "draft":
                latest = rules[-1] if rules else None
                self._cas(latest.revision if latest else 1, expected_version)
                if number != (latest.number + 1 if latest else 1):
                    raise ConflictError("draft requires the next rule number", code="rule_number_conflict")
                if effective <= now or any(r.effective_from >= effective for r in rules):
                    raise ValidationError("effective_from must follow the latest version and current time")
                if latest and latest.status not in {"approved", "returned"}:
                    raise ConflictError("the current draft must complete review", code="draft_pending")
                rule = SourceRule(source, number, settings, effective, maker_id=context.actor_id, status="draft")
                state.source_rules[storage_key] = rule
            else:
                rule = state.source_rules.get(storage_key)
                if rule is None:
                    raise NotFoundError("source rule draft was not found")
                self._cas(rule.revision, expected_version)
                if rule.status in {"approved", "returned"}:
                    raise ConflictError("approved rules are immutable", code="rule_frozen")
                if action == "simulate":
                    if rule.maker_id != context.actor_id:
                        raise ForbiddenError("only the maker may simulate this draft")
                    baseline = self._active_rule(state, tenant, source, now)
                    rows = self._pending(state, tenant, source, now)
                    replay = not rows
                    if replay:
                        rows = [row.signal for row in self._source_rows(state, tenant, source)]
                    baseline_counts = self._simulation_counts(state, tenant, rows, baseline, now, replay=replay)
                    draft_counts = self._simulation_counts(state, tenant, rows, rule, now, replay=replay)
                    rule.simulation = {
                        "at": wire_time(now), "sample": len(rows), "baseline_number": baseline.number if baseline else None,
                        "baseline": baseline_counts, "draft": draft_counts,
                    }
                    rule.status = "simulated"
                else:
                    if rule.maker_id == context.actor_id:
                        raise ForbiddenError("a different supervisor must approve", code="maker_checker_violation")
                    if action == "return":
                        rule.status = "returned"
                        rule.checker_id = context.actor_id
                        rule.revision += 1
                        self._emit_source_rule_changed(state, tenant, rule, correlation_id)
                        return _Outcome(rule.wire(), 200, "crm_source_rule", source, rule.revision)
                    if rule.status != "simulated" or not rule.simulation or not rule.simulation["sample"]:
                        raise ConflictError("a simulation with candidate evidence is required", code="simulation_required")
                    if rule.effective_from <= now:
                        raise ConflictError("the approval window passed", code="rule_effective_time_passed")
                    rule.status = "approved"
                    rule.checker_id = context.actor_id
                rule.revision += 1
            self._emit_source_rule_changed(state, tenant, rule, correlation_id)
            return _Outcome(rule.wire(), 200, "crm_source_rule", source, rule.revision)

        return self._run_command(context, operation, key, {"source": source, **body}, correlation_id, mutate)

    def generate_source(
        self, context: ActorContext, source: str, body: dict[str, Any], *,
        expected_version: int | None, key: str, correlation_id: str,
    ) -> ServiceResponse:
        operation = "generate_crm_source"
        self._authorize(context, SUPERVISOR, operation=operation, correlation_id=correlation_id)
        source = self._source(source)
        self._body(body, {"number"}, {"number"})
        number = self._integer(body["number"], "number", 1, 2147483647)
        provider = self._source_provider()
        tenant = context.tenant_id
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            self._snapshot_initial_rule(state, tenant, source)
            rule = self._active_rule(state, tenant, source, now)
            if not rule or rule.number != number:
                raise ConflictError("reload the effective rule before generating", code="active_rule_changed")
            self._cas(rule.revision, expected_version)
            generation_id = new_id()
            decisions = []
            source_event_ids = []
            assigned_count = 0
            assignees = () if source == "S06" else sorted(set(provider.assignees(tenant, now)))
            counts = Counter((a.cohort, a.owner_id) for (t, _), a in state.source_assignments.items()
                             if source != "S06" and t == tenant and a.source == source)
            for signal in self._pending(state, tenant, source, now):
                applicable = self._active_rule(state, tenant, source, signal.occurred_at)
                if applicable is None:
                    continue
                decision = self._evaluate(state, tenant, signal, applicable, now)
                if source == "S06":
                    # After a lost response, recover the original M13 receipt even
                    # after expiry. M13 still checks validity for any new case.
                    existing = state.source_decisions.get((tenant, signal.id))
                    if decision.reason == "annual_review_due" or (existing and existing.retry_annual):
                        decision = self._relay_annual(tenant, decision, now, correlation_id)
                    decision = replace(decision, generation_id=generation_id)
                elif decision.reason == "eligible":
                    if not assignees:
                        raise ConflictError("no eligible salesperson is available", code="no_assignee")
                    offer = decision.offer
                    group = cohort_key(source, offer, applicable.number, now, signal)
                    actor = min(assignees, key=lambda person: (counts[(group, person)], person))
                    counts[(group, actor)] += 1
                    opportunity = self._assign(state, tenant, signal, applicable, offer, actor, now, correlation_id)
                    decision = SourceDecision(signal, applicable.number, now, "assigned", offer, opportunity.id, generation_id)
                    assigned_count += 1
                else:
                    decision = replace(decision, generation_id=generation_id)
                state.source_decisions[(tenant, signal.id)] = decision
                if not decision.retry_annual:
                    state.source_signal_receipts[(tenant, source, signal.id)] = generation_id
                source_event_ids.append(signal.id)
                decisions.append(self._decision_wire(state, tenant, decision))
            generation = SourceGeneration(
                id=generation_id, tenant_id=tenant, source=source, rule_number=rule.number,
                rule_revision=rule.revision, generated_at=now, source_event_ids=tuple(source_event_ids),
                assigned_count=assigned_count, excluded_count=len(source_event_ids) - assigned_count,
            )
            state.source_generations[(tenant, generation.id)] = generation
            self._emit_source_generation_recorded(state, generation, correlation_id)
            return _Outcome({"decisions": decisions}, 201, "crm_source", source, rule.revision)

        return self._run_command(context, operation, key, {"source": source, **body}, correlation_id, mutate)

    def get_source_case(self, context: ActorContext, opportunity_id: str, *, correlation_id: str) -> ServiceResponse:
        self._authorize(context, CASE_ROLES, operation="get_crm_source_case", correlation_id=correlation_id)
        opportunity_id = require_uuid(opportunity_id, "opportunity_id")

        def read(state: StoreState) -> dict[str, Any]:
            opportunity, assignment = self._case(state, context, opportunity_id)
            return self._source_case(state, context, opportunity, assignment, self._clock())

        result = self.repository.read(read)
        return ServiceResponse(result, etag=self._etag(result["opportunity"]["version"]))

    def change_source_case(
        self, context: ActorContext, opportunity_id: str, body: dict[str, Any], *,
        expected_version: int | None, key: str, correlation_id: str,
    ) -> ServiceResponse:
        operation = "change_crm_source_case"
        self._authorize(context, {"sales"}, operation=operation, correlation_id=correlation_id)
        opportunity_id = require_uuid(opportunity_id, "opportunity_id")
        self._body(body, {"action", "outcome", "next_step"}, {"action"})
        action = body["action"]
        if not isinstance(action, str) or action not in {"recommend", "record_outcome", "close_failed"}:
            raise ValidationError("unknown case action", field_name="action")
        outcome = body.get("outcome")
        next_step = None
        if action == "recommend":
            self._body(body, {"action"}, {"action"})
        elif action == "record_outcome":
            self._body(body, {"action", "outcome", "next_step"}, {"action", "outcome", "next_step"})
            next_step = self._text(body["next_step"], "next_step", 500).strip()
            if not isinstance(outcome, str) or outcome not in CONTACT_OUTCOMES or not next_step:
                raise ValidationError("a contact outcome and next step are required")
        else:
            self._body(body, {"action", "outcome"}, {"action", "outcome"})
            if not isinstance(outcome, str) or outcome not in FAILURES:
                raise ValidationError("select the reason for closing")
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            opportunity, assignment = self._case(state, context, opportunity_id)
            self._cas(opportunity.version, expected_version)
            if assignment.source == "S06":
                raise ConflictError("classify the original annual review", code="annual_review_unclassified")
            if opportunity.status not in OPPORTUNITY_OPEN_STATES:
                raise ConflictError("the opportunity is already closed", code="opportunity_terminal")
            if action == "close_failed":
                if any(row.tenant_id == context.tenant_id and row.opportunity_id == opportunity.id
                       and row.decision_status in {"proposed", "under_review", "disputed"}
                       for row in state.conversions.values()):
                    raise ConflictError("resolve the pending conversion claim first", code="conversion_pending")
                opportunity.status = "lost"
                opportunity.loss_reason_code = outcome
                assignment.failed_at = now
                assignment.failure_reason = outcome
                assignment.outcome = outcome
                assignment.next_step = None
                for item in state.work_items.values():
                    if item.tenant_id == context.tenant_id and item.opportunity_id == opportunity.id:
                        self._complete_work_item(item, now)
            else:
                self._require_outreach(state, opportunity, now)
                if action == "recommend":
                    if self._source_provider().offer(context.tenant_id, assignment.offer.code, now) != assignment.offer:
                        raise ConflictError("the assigned offer is no longer approved", code="offer_unavailable")
                    if assignment.recommended_at:
                        raise ConflictError("the offer is already recorded", code="already_recommended")
                    assignment.recommended_at = now
                    opportunity.status = "proposed"
                else:
                    assignment.outcome = outcome
                    assignment.next_step = next_step
            opportunity.version += 1
            opportunity.updated_at = now
            self._emit_opportunity_changed(state, opportunity, correlation_id)
            return _Outcome(self._source_case(state, context, opportunity, assignment, now), 200,
                            "opportunity", opportunity.id, opportunity.version)

        return self._run_command(context, operation, key, {"opportunity_id": opportunity_id, **body}, correlation_id, mutate)

    def source_cohorts(self, context: ActorContext, source: str, *, correlation_id: str) -> ServiceResponse:
        self._authorize(context, {"sales_supervisor", "marketing"}, operation="get_crm_source_cohorts", correlation_id=correlation_id)
        self._source_provider()
        source = self._source(source)
        now = self._clock()
        tenant = context.tenant_id
        supervisor = "sales_supervisor" in context.roles

        def read(state: StoreState) -> dict[str, Any]:
            groups = defaultdict(list)
            versions = {rule.number: rule for rule in self._source_rules(state, tenant, source)}
            for assignments_key, assignment in state.source_assignments.items():
                row_tenant, opportunity_id = assignments_key
                if source != "S06" and row_tenant == tenant and assignment.source == source:
                    groups[assignment.cohort].append((opportunity_id, assignment))
            exclusions = Counter()
            for row in self._source_rows(state, tenant, source):
                if source == "S06":
                    continue
                month = cohort_month(row.evaluated_at)
                offer = f"{row.offer.code}@{row.offer.version}" if row.offer else row.signal.offer_code
                exclusions[(row.rule_number, offer, month, row.signal.segment, row.signal.campaign, row.reason)] += 1
            cohorts = []
            for (_, offer, number, month, segment, campaign), rows in sorted(groups.items()):
                floor = versions[number].settings.minimum_sample
                by_owner = defaultdict(list)
                for row in rows:
                    by_owner[row[1].owner_id].append(row)
                result = self._kpi(state, tenant, rows, now, floor)
                cohorts.append({
                    "offer": offer, "rule_number": number, "month": month, "segment": segment, "campaign": campaign,
                    "maturity_days": versions[number].settings.maturity_days, **result,
                    "salespeople": [{"owner_id": owner, **self._kpi(state, tenant, owner_rows, now, floor)}
                                    for owner, owner_rows in sorted(by_owner.items())] if supervisor else [],
                    "opportunity_ids": [item[0] for item in rows] if supervisor else [],
                })
            screening = defaultdict(Counter)
            for (*group, reason), count in sorted(exclusions.items()):
                screening[tuple(group)][reason] += count
            summaries = []
            for (number, offer, month, segment, campaign), counts in screening.items():
                total = sum(counts.values())
                excluded = total - counts["assigned"]
                summaries.append({
                    "rule_number": number, "offer": offer, "month": month, "segment": segment, "campaign": campaign,
                    "sample": total, "excluded": excluded, "exclusion_rate": excluded / total,
                    "reasons": [{"reason": reason, "count": count} for reason, count in counts.items() if reason != "assigned"],
                })
            comparisons = self._compare_versions(cohorts) if supervisor else []
            return {
                "source": source, "as_of": wire_time(now), "cohorts": cohorts, "screening": summaries,
                "comparisons": comparisons,
                "data_state": "synthetic" if getattr(self._source_provider(), "is_fake", False) else "configured",
            }

        return ServiceResponse(self.repository.read(read))

    @staticmethod
    def _compare_versions(cohorts):
        groups = defaultdict(list)
        for cohort in cohorts:
            groups[tuple(cohort[key] for key in ("offer", "month", "segment", "campaign"))].append(cohort)
        comparisons = []
        for (offer, month, segment, campaign), versions in groups.items():
            for baseline, current in zip(versions, versions[1:]):
                if baseline["maturity_days"] != current["maturity_days"]:
                    continue
                before = {row["owner_id"]: row["success_rate"] for row in baseline["salespeople"]}
                after = {row["owner_id"]: row["success_rate"] for row in current["salespeople"]}
                if len(before) < 2 or before.keys() != after.keys() or None in (*before.values(), *after.values()):
                    continue
                comparisons.append({
                    "offer": offer, "month": month, "segment": segment, "campaign": campaign,
                    "baseline_number": baseline["rule_number"], "current_number": current["rule_number"],
                    "review_required": all(after[owner] < rate for owner, rate in before.items()),
                })
        return comparisons

    @staticmethod
    def _kpi(state, tenant, rows, now, floor):
        mature = [(identifier, a) for identifier, a in rows if a.mature_at <= now]
        mature_ids = {identifier for identifier, _ in mature}
        deadline = {identifier: assignment.mature_at for identifier, assignment in mature}
        wins = sum(
            row.tenant_id == tenant and row.decision_status == "approved"
            and row.opportunity_id in mature_ids and row.decision_at <= deadline[row.opportunity_id]
            for row in state.conversions.values()
        )
        demand = {a.opportunity_id for a in state.activities.values()
                  if a.tenant_id == tenant and a.opportunity_id in mature_ids and a.two_way
                  and a.created_at <= deadline[a.opportunity_id]
                  and a.outcome_code in {"needs_identified", "proposal_requested"}}
        count = len(mature)
        assigned = [a.assigned_at for _, a in rows]
        return {
            "assigned": len(rows), "sample": count, "denominator": count, "immature": len(rows) - count,
            "successes": wins, "valid_demand": len(demand), "minimum_sample": floor,
            "success_rate": wins / count if count >= floor else None,
            "demand_rate": len(demand) / count if count >= floor else None,
            "assigned_from": wire_time(min(assigned)), "assigned_through": wire_time(max(assigned)),
            "data_completeness": "sufficient" if count >= floor else "insufficient_sample",
        }

    def _source_case(self, state, context, opportunity, assignment, now):
        signal = assignment.signal
        tenant = context.tenant_id
        blocked = self._outreach_exclusion(state, tenant, signal, now)
        actions = []
        if (assignment.source != "S06" and "sales" in context.roles
                and opportunity.owner_actor_id == context.actor_id and opportunity.status in OPPORTUNITY_OPEN_STATES):
            actions.append("close_failed")
            if not blocked:
                actions.append("record_outcome")
                if not assignment.recommended_at and self._source_provider().offer(tenant, assignment.offer.code, now) == assignment.offer:
                    actions.append("recommend")
        related = [row for row in state.conversions.values()
                   if row.tenant_id == tenant and row.opportunity_id == opportunity.id]
        conversion = max(related, key=lambda row: (row.decision_status == "approved", row.created_at), default=None)
        approved = conversion if conversion and conversion.decision_status == "approved" else None
        activities = sorted(
            (row for row in state.activities.values()
             if row.tenant_id == tenant and row.opportunity_id == opportunity.id),
            key=lambda row: (row.occurred_at, row.id), reverse=True,
        )
        legacy_actions = self._opportunity_actions(opportunity, context, state)
        if not assignment.recommended_at:
            legacy_actions = [item for item in legacy_actions if item != "claim_conversion"]
        if blocked:
            legacy_actions = [item for item in legacy_actions if item != "record_sales_activity"]
        ownership = state.ownership.get((tenant, opportunity.customer_id))
        return {
            "opportunity": opportunity.to_api(legacy_actions),
            "source": assignment.source, "rule_number": assignment.rule_number,
            "condition": signal.condition, "segment": signal.segment, "consent_purpose": signal.consent_purpose,
            "consent_evidence_id": signal.consent_evidence_id, "outreach_exclusion": blocked,
            "assigned_at": wire_time(assignment.assigned_at), "mature_at": wire_time(assignment.mature_at),
            "offer": assignment.offer.wire(), "recommended_at": wire_time(assignment.recommended_at) if assignment.recommended_at else None,
            "current_service": signal.current_service, "current_contract_id": signal.current_contract_id,
            "current_entitlement_id": signal.current_entitlement_id,
            "original_service_active": self._source_provider().current_service_active(tenant, signal, now) if signal.current_service else None,
            "failure_reason": assignment.failure_reason, "outcome": assignment.outcome,
            "next_step": assignment.next_step, "maintenance_owner_id": assignment.maintenance_owner_id,
            "current_maintenance_owner_id": ownership.salesperson_id if ownership else None,
            "facilitator_id": approved.sales_actor_id if approved else None,
            "commission_recipient_id": self._source_provider().commission_recipient(tenant, approved.id) if approved else None,
            "conversion": self._conversion_outcome(conversion, context, 200).value if conversion else None,
            "activities": [row.to_api([]) for row in activities],
            "conversion_progress": self._source_provider().conversion_progress(tenant, assignment, conversion, now),
            "allowed_actions": actions,
        }

    def _source_provider(self) -> SourceInputs:
        if self.source_inputs is None:
            raise DependencyUnavailableError("CRM source inputs and approved policy are unavailable")
        return self.source_inputs

    @staticmethod
    def _source(value):
        if value not in SOURCE_CONDITIONS:
            raise NotFoundError("CRM source was not found")
        return value

    @staticmethod
    def _integer(value, field, minimum, maximum):
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValidationError(f"{field} must be an integer from {minimum} to {maximum}", field_name=field)
        return value

    def _source_rules(self, state, tenant, source):
        initial = self._source_provider().initial_rule(tenant, source)
        rules = [rule for (t, s, _), rule in state.source_rules.items() if (t, s) == (tenant, source)]
        if initial is not None and (tenant, source, initial.number) not in state.source_rules:
            rules.append(initial)
        return sorted(rules, key=lambda row: row.number)

    def _snapshot_initial_rule(self, state, tenant, source):
        """Persist the provider's bootstrap version before using it in a command.

        Source inputs may be reconfigured after an initial rollout.  A command
        must therefore copy version 1 into the owned M10 store before it can
        create a later version or a cohort fact; recovery never reconstructs a
        historical rule from today's provider configuration.
        """
        initial = self._source_provider().initial_rule(tenant, source)
        if initial is not None:
            state.source_rules.setdefault((tenant, source, initial.number), replace(initial))

    def _active_rule(self, state: StoreState, tenant: str, source: str, now: datetime) -> SourceRule | None:
        rules = [rule for rule in self._source_rules(state, tenant, source)
                 if rule.status == "approved" and rule.effective_from <= now]
        return rules[-1] if rules else None

    @staticmethod
    def _source_rows(state, tenant, source):
        return [row for (t, _), row in state.source_decisions.items() if t == tenant and row.signal.source == source]

    def _pending(self, state, tenant, source, now):
        # Retain the exact event across upstream feed rotation and lost responses.
        pending = {row.signal.id: row.signal for row in self._source_rows(state, tenant, source)
                   if row.retry_annual}
        for row in self._source_provider().signals(tenant, source):
            if row.source != source or row.occurred_at > now:
                continue
            existing = state.source_decisions.get((tenant, row.id))
            original = existing.signal if existing else pending.get(row.id)
            if source == "S06" and original and original != row:
                raise ConflictError("annual event changed", code="annual_event_conflict")
            if not existing and (tenant, source, row.id) not in state.source_signal_receipts:
                pending.setdefault(row.id, row)
        return sorted(pending.values(), key=lambda row: (row.occurred_at, row.id))

    def _relay_annual(self, tenant, decision, now, correlation_id):
        signal = decision.signal
        fact = signal.obligation
        try:
            receive = getattr(self._source_provider(), "receive_annual_review_due", None)
            if receive is None:
                raise DependencyUnavailableError("annual review adapter unavailable")
            receipt = receive(tenant, signal, now, correlation_id)
        except ConflictError as exc:
            return replace(decision, reason=exc.code)
        except (DependencyUnavailableError, TimeoutError, ConnectionError):
            return replace(decision, reason="annual_review_pending")

        try:
            if (not isinstance(receipt, dict) or receipt.get("event_id") != signal.id
                    or receipt.get("obligation_id") != fact.obligation_id or receipt.get("cycle_id") != fact.cycle_id
                    or type(receipt.get("source_version")) is not int or receipt["source_version"] != fact.version
                    or type(receipt.get("version")) is not int or receipt["version"] < 1):
                raise DependencyUnavailableError("unconfirmed annual review")
            require_uuid(receipt.get("case_id"), "case_id")
            initial = datetime.fromisoformat(receipt.get("initial_due_at", ""))
            if initial.utcoffset() is None:
                raise DependencyUnavailableError("unconfirmed initial due date")
        except (DependencyUnavailableError, ValidationError, ValueError, TypeError):
            return replace(decision, reason="annual_review_pending")
        fields = ("case_id", "version", "event_id", "obligation_id", "cycle_id", "source_version", "initial_due_at")
        return replace(decision, reason="annual_review_received", annual_receipt={k: receipt[k] for k in fields})

    @staticmethod
    def _annual_reason(tenant, signal, now):
        fact = signal.obligation
        if signal.condition != "annual_review_due" or not fact:
            return "annual_obligation_missing"
        if (fact.tenant_id != tenant or fact.customer_id != signal.customer_id
                or fact.contract_id != signal.current_contract_id or fact.entitlement_id != signal.current_entitlement_id
                or type(fact.version) is not int or fact.version < 1):
            return "annual_obligation_mismatch"
        try:
            for name in ("contract_id", "contract_service_id", "customer_id", "entitlement_id", "obligation_id", "cycle_id"):
                require_uuid(getattr(fact, name), name)
            require_uuid(signal.id, "event_id")
        except ValidationError:
            return "annual_obligation_mismatch"
        if (any(not isinstance(t, datetime) or t.utcoffset() is None
                for t in (fact.valid_from, fact.valid_until, fact.due_at))
                or not fact.valid_from <= fact.due_at < fact.valid_until or signal.occurred_at != fact.due_at):
            return "annual_dates_require_clarification"
        if not fact.due_at <= now < fact.valid_until:
            return "contract_service_unavailable"
        return "annual_review_due"

    def _preview(self, state, tenant, source, now):
        selected = set()
        for signal in self._pending(state, tenant, source, now):
            rule = self._active_rule(state, tenant, source, signal.occurred_at)
            if rule is not None:
                yield self._evaluate(state, tenant, signal, rule, now, selected=selected)

    def _simulation_counts(self, state, tenant, rows, rule, now, *, replay):
        if rule is None:
            return []
        selected = set()
        reasons = Counter(self._evaluate(state, tenant, row, rule, now, selected=selected, replay=replay).reason for row in rows)
        return [{"reason": reason, "count": count} for reason, count in sorted(reasons.items())]

    def _evaluate(self, state, tenant, signal, rule, now, *, selected=None, replay=False):
        source = signal.source
        if source == "S06":
            return SourceDecision(signal, rule.number, now, self._annual_reason(tenant, signal, now))
        if signal.annual_event_id is not None:
            annual = state.source_decisions.get((tenant, signal.annual_event_id))
            if (source not in {"S05", "S07"} or not annual or not annual.annual_receipt
                    or annual.signal.customer_id != signal.customer_id
                    or annual.signal.current_contract_id != signal.current_contract_id
                    or annual.signal.current_entitlement_id != signal.current_entitlement_id
                    or annual.signal.occurred_at > signal.occurred_at):
                return SourceDecision(signal, rule.number, now, "annual_reference_mismatch")
        condition = SOURCE_CONDITIONS[source][0]
        offer = self._source_provider().offer(tenant, signal.offer_code, now)
        if signal.condition != condition:
            reason = "source_condition_missing"
        elif (blocked := self._outreach_exclusion(state, tenant, signal, now)) is not None:
            reason = blocked
        elif signal.signals < rule.settings.minimum_signals:
            reason = "threshold_not_met"
        elif source in UPGRADE_FROM and signal.current_service != UPGRADE_FROM[source]:
            reason = "prior_service_mismatch"
        elif source in {"S03", "S04", "S05"} and not self._source_provider().current_service_active(tenant, signal, now):
            reason = "prior_service_inactive"
        elif source == "S05" and (not signal.service_ends_at or not
                now < signal.service_ends_at <= now + timedelta(days=rule.settings.renewal_window_days)):
            reason = "outside_renewal_window"
        elif not offer or offer.status != "approved":
            reason = "offer_unavailable"
        elif (selected is not None and (signal.customer_id, offer.service_code) in selected) or (
            self._unclosed_target(state, tenant, signal.customer_id, offer.service_code,
                                  omit_source=signal.source if replay else None)
        ):
            reason = "duplicate_open_opportunity"
        else:
            reason = "eligible"
            if selected is not None:
                selected.add((signal.customer_id, offer.service_code))
        return SourceDecision(signal, rule.number, now, reason, offer)

    @staticmethod
    def _unclosed_target(state, tenant, customer, service_code, *, omit_source=None):
        for item in state.opportunities.values():
            if (item.tenant_id != tenant or item.customer_id != customer or item.target_service_code != service_code
                    or item.status not in OPPORTUNITY_OPEN_STATES):
                continue
            assignment = state.source_assignments.get((tenant, item.id))
            if assignment and assignment.source == "S06":
                continue
            if not omit_source or not assignment or assignment.source != omit_source:
                return True
        return False

    def _assign(self, state, tenant, signal, rule, offer, actor, now, correlation_id):
        _, kind, _ = SOURCE_CONDITIONS[signal.source]
        opportunity = Opportunity(new_id(), tenant, 1, now, now, signal.customer_id, kind, offer.service_code,
                                  now + timedelta(days=rule.settings.maturity_days), owner_actor_id=actor,
                                  contract_service_id=signal.current_contract_id, open_reason_code=signal.condition)
        ownership = state.ownership.get((tenant, signal.customer_id))
        state.opportunities[(tenant, opportunity.id)] = opportunity
        state.source_assignments[(tenant, opportunity.id)] = SourceAssignment(
            signal.source, rule.number, offer, signal, actor, now, rule.settings.maturity_days,
            ownership.salesperson_id if ownership else None,
        )
        self._emit_opportunity_changed(state, opportunity, correlation_id)
        return opportunity

    def _case(self, state, context, identifier):
        opportunity = self._stored_opportunity(state, context.tenant_id, identifier)
        assignment = state.source_assignments.get((context.tenant_id, identifier))
        if assignment is None:
            raise NotFoundError("CRM source opportunity was not found")
        self._authorize_opportunity_owner(context, opportunity)
        return opportunity, assignment

    @staticmethod
    def _decision_wire(state, tenant, row):
        assignment = state.source_assignments.get((tenant, row.opportunity_id))
        opportunity = state.opportunities.get((tenant, row.opportunity_id))
        return {
            "signal_id": row.signal.id, "customer_id": row.signal.customer_id, "segment": row.signal.segment,
            "source": row.signal.source, "condition": row.signal.condition, "consent_purpose": row.signal.consent_purpose,
            "consent_evidence_id": row.signal.consent_evidence_id, "rule_number": row.rule_number,
            "evaluated_at": wire_time(row.evaluated_at), "reason": row.reason,
            "offer": row.offer.wire() if row.offer else None, "opportunity_id": row.opportunity_id,
            "owner_id": assignment.owner_id if assignment else None,
            "assigned_at": wire_time(assignment.assigned_at) if assignment else None,
            "mature_at": wire_time(assignment.mature_at) if assignment else None,
            "outcome": "converted" if opportunity and opportunity.status == "converted" else assignment.outcome if assignment else None,
        }

    @staticmethod
    def _source_rule_id(tenant_id: str, source: str, number: int) -> str:
        return str(uuid5(NAMESPACE_URL, f"https://longhao.example.invalid/m10/source-rule/{tenant_id}/{source}/{number}"))

    def _emit_source_rule_changed(self, state, tenant: str, rule: SourceRule, correlation_id: str) -> None:
        identifier = self._source_rule_id(tenant, rule.source, rule.number)
        self._emit(
            state, event_type="crm.source_rule_changed", tenant_id=tenant, aggregate_type="crm_source_rule",
            aggregate_id=identifier, aggregate_version=rule.revision, correlation_id=correlation_id,
            idempotency_key=f"source-rule:{rule.source}:{rule.number}:v{rule.revision}", classification="internal",
            payload={
                "crm_source_rule_id": identifier, "source": rule.source, "rule_number": rule.number,
                "revision": rule.revision, "status": rule.status, "effective_from": wire_time(rule.effective_from),
            },
        )

    def _emit_source_generation_recorded(self, state, generation: SourceGeneration, correlation_id: str) -> None:
        self._emit(
            state, event_type="crm.source_generation_recorded", tenant_id=generation.tenant_id,
            aggregate_type="crm_source_generation", aggregate_id=generation.id, aggregate_version=1,
            correlation_id=correlation_id, idempotency_key=f"source-generation:{generation.id}", classification="internal",
            payload={
                "crm_source_generation_id": generation.id, "source": generation.source,
                "rule_number": generation.rule_number, "rule_revision": generation.rule_revision,
                "source_event_count": len(generation.source_event_ids), "assigned_count": generation.assigned_count,
                "excluded_count": generation.excluded_count, "generated_at": wire_time(generation.generated_at),
            },
        )
