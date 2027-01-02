"""CRM source intake, rule lifecycle and comparable mature cohorts."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from .domain import (
    WORK_ITEM_OPEN_DB_STATUSES, ActorContext, ConflictError, DependencyUnavailableError, ForbiddenError,
    NotFoundError, OPPORTUNITY_KIND_FROM_DB, OPPORTUNITY_OPEN_STATES, OPPORTUNITY_STATE_FROM_DB, Opportunity, ValidationError, new_id, require_uuid, wire_time,
)
from .repository import StoreState
from .service import CrmService, ServiceResponse, _Outcome
from .source_policy import (
    DEMAND_KINDS, GUIDED_SERVICE, JOINING_REASONS, REASON_HANDLERS, REQUEST_SOURCES, RETENTION_KINDS, SOURCE_CONDITIONS, SOURCE_FIELDS,
    TARGET_ASSESSMENT, UPGRADE_SOURCES,
    ContactRecord, DateCorrection, Reclassification, RenewalFacts, RuleSettings, SourceAssignment, SourceDecision, SourceGeneration,
    SourceInputs, SourceRule, SourceSignal, cohort_key, cohort_month, same_day,
)

SUPERVISOR = {"sales_supervisor"}
CASE_ROLES = {"sales", "sales_supervisor"}
FAILURES = {"declined", "unsuitable", "application_failed", "no_new_service_need", "withdrawn"}
CONTACT_OUTCOMES = {"contacted", "unreachable", "interested", "deferred", "applying", "waitlisted"}
CONTACT_CHANNELS = {"phone", "message", "email", "meeting"}
CLASSIFICATIONS = {"service_request", "source_corrected", "confirmed_duplicate"}
SAMPLE_FINDINGS = {"valid", "misjudged", "data_missing"}
UPGRADE_FROM = {"S03": "online", "S04": "standard"}
RULE_ACTIONS = {"stop", "draft", "revise", "simulate", "submit", "approve", "return"}
#: The latest rule may be followed by a new number only once its review has ended.
RULE_CLOSED = {"approved", "returned"}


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
            preview, loads, feed_state = [], [], "ready"
            if supervisor and active:
                try:
                    people, counts = self._allocation(state, tenant, source, now)
                    proposed = defaultdict(Counter)
                    for row in self._preview(state, tenant, source, now):
                        item = self._decision_wire(state, tenant, row)
                        if row.reason == "eligible" and people:
                            actor = self._choose(people, counts, row, now)
                            item["owner_id"] = actor
                            proposed[actor][row.signal.segment] += 1
                        preview.append(item)
                    for actor in people:
                        current = Counter(a.signal.segment for (t, key), a in state.source_assignments.items()
                                          if t == tenant and a.source == source and state.opportunities[t, key].owner_actor_id == actor
                                          and state.opportunities[t, key].status in OPPORTUNITY_OPEN_STATES)
                        loads.append({"owner_id": actor, "open": sum(current.values()), "segments": dict(current),
                                      "proposed": sum(proposed[actor].values()), "proposed_segments": dict(proposed[actor])})
                except (DependencyUnavailableError, TimeoutError, ConnectionError):
                    # Rules and earlier results stay readable. The candidate count is unknown, not zero.
                    preview, loads, feed_state = [], [], "unavailable"
            visible = [self._decision_wire(state, tenant, row) for row in decisions
                       if supervisor or self._owned(state, tenant, row, context.actor_id)]
            owners = {row["current_owner_id"] for row in visible if row["opportunity_state"] not in {None, "converted", "lost"}} - {None}
            return {
                "source": source, "as_of": wire_time(now), "policy_state": "TBD",
                "configuration": "synthetic" if getattr(provider, "is_fake", False) else "configured",
                "active_rule": active.number if active else None, "feed_state": feed_state,
                "assignable": bool(active) and not self._rule_blockers(tenant, active, now),
                "blockers": self._rule_blockers(tenant, active, now) if active else ["rule_not_approved"],
                "rules": [{**rule.wire(), "first_batch_at": self._first_batch_at(state, tenant, rule)} for rule in rules],
                "data_uses": [row.wire() for row in provider.data_uses(tenant, source, now)] if supervisor else [],
                "preview": preview, "workloads": loads, "decisions": visible,
                # Their open cases wait for a transfer. Access already ended with the departure.
                "unavailable_owner_ids": sorted(owner for owner in owners if provider.departed(tenant, owner, now)),
                "allowed_actions": (["draft", "revise", "simulate", "submit", "approve", "return", "stop", "generate"] if supervisor else []),
            }

        return ServiceResponse(self.repository.read(read))

    @staticmethod
    def _owned(state, tenant, row, actor_id):
        identifier = row.opportunity_id or row.linked_opportunity_id
        case = state.opportunities.get((tenant, identifier))
        return case is not None and case.owner_actor_id == actor_id

    def _rule_blockers(self, tenant, rule, now) -> list[str]:
        """Why this version may only be tried out. Undecided parameters never dispatch work."""
        if rule.stop:
            return ["dispatch_stopped"]
        blockers = ["policy_parameters_pending"] if rule.settings.undecided else []
        uses = {row.field: row for row in self._source_provider().data_uses(tenant, rule.source, now)}
        if any(name not in uses or not uses[name].approved for name in rule.fields):
            blockers.append("data_use_not_approved")
        return blockers

    def _rule_hold(self, tenant, rule, now) -> str | None:
        """An event keeps the version of its own time. A later approved version does not clear an earlier one.

        An earlier version never gets its missing values, so its events end here. A data use can still be approved.
        """
        if rule.settings.undecided:
            return "rule_version_undecided"
        return next(iter(self._rule_blockers(tenant, rule, now)), None)

    def _first_batch_at(self, state, tenant, rule):
        times = [row.evaluated_at for row in self._source_rows(state, tenant, rule.source) if row.rule_number == rule.number]
        return wire_time(min(times)) if times else None

    def change_source_rule(
        self, context: ActorContext, source: str, body: dict[str, Any], *,
        expected_version: int | None, key: str, correlation_id: str,
    ) -> ServiceResponse:
        operation = "change_crm_source_rule"
        self._authorize(context, SUPERVISOR, operation=operation, correlation_id=correlation_id)
        source = self._source(source)
        action = body.get("action") if isinstance(body, dict) else None
        if not isinstance(action, str) or action not in RULE_ACTIONS:
            raise ValidationError("unknown rule action", field_name="action")
        writes = action in {"draft", "revise"}
        required = {"action", "number"} | (
            {"settings", "effective_from"} if writes else {"note", "sample"} if action == "submit"
            else {"reason"} if action == "return" else set())
        optional = {"data_fields", "hypothesis"} if writes else {"reason"} if action == "stop" else set()
        self._body(body, required | optional, required)
        hypothesis = None
        if writes and "hypothesis" in body:
            hypothesis = self._text(body["hypothesis"], "hypothesis", 500).strip()
            if not hypothesis:
                raise ValidationError("describe the rule hypothesis")
        number = self._integer(body["number"], "number", 1, 2147483647)
        if writes:
            settings = self._settings(body["settings"], source)
            effective = self._parse_time(body["effective_from"], "effective_from")
            data_fields = self._data_fields(body.get("data_fields"), source)
        elif action == "submit":
            note = self._text(body["note"], "note", 500).strip()
            sample = self._sample(body["sample"])
            if not note:
                raise ValidationError("describe how the sample was checked", field_name="note")
        elif action == "return":
            return_reason = self._text(body["reason"], "reason", 500).strip()
            if not return_reason:
                raise ValidationError("a reason is required", field_name="reason")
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
                if effective <= now or any(r.effective_from >= effective for r in rules if r.status != "returned"):
                    raise ValidationError("effective_from must follow the latest version and current time")
                if latest and latest.status not in RULE_CLOSED:
                    raise ConflictError("the current draft must complete review", code="draft_pending")
                rule = SourceRule(source, number, settings, effective, maker_id=context.actor_id, status="draft",
                                  data_fields=data_fields, hypothesis=hypothesis)
                state.source_rules[storage_key] = rule
            else:
                rule = state.source_rules.get(storage_key)
                if rule is None:
                    raise NotFoundError("source rule draft was not found")
                self._cas(rule.revision, expected_version)
                if action == "stop":
                    if rule != self._active_rule(state, tenant, source, now) or rule.stop:
                        raise ConflictError("choose the active rule", code="active_rule_changed")
                    reason = self._text(body.get("reason", "dispatch_stopped"), "reason", 500).strip()
                    if not reason:
                        raise ValidationError("a stop reason is required")
                    rule.stop = {"reason": reason, "actor_id": context.actor_id, "at": wire_time(now)}
                    rule.revision += 1
                    self._emit_source_rule_changed(state, tenant, rule, correlation_id)
                    return _Outcome(rule.wire(), 200, "crm_source_rule", source, rule.revision)
                if rule.status in RULE_CLOSED:
                    raise ConflictError("approved rules are immutable", code="rule_frozen")
                if action in {"revise", "simulate", "submit"}:
                    if rule.maker_id != context.actor_id:
                        raise ForbiddenError("only the maker may work on this draft")
                    if rule.status == "submitted":
                        raise ConflictError("the submitted version is under review", code="rule_under_review")
                elif rule.maker_id == context.actor_id:
                    raise ForbiddenError("a different supervisor must approve", code="maker_checker_violation")
                if action == "revise":
                    if effective <= now or any(r.effective_from >= effective for r in rules if r.status != "returned" and r.number != number):
                        raise ValidationError("effective_from must follow the latest version and current time")
                    rule.settings, rule.effective_from, rule.data_fields = settings, effective, data_fields
                    rule.hypothesis = hypothesis
                    # Neither the trial nor its sample describes the edited conditions.
                    rule.status, rule.simulation, rule.sample_review = "draft", None, None
                elif action == "simulate":
                    if "data_use_not_approved" in self._rule_blockers(tenant, rule, now):
                        raise ConflictError("a data field is not approved for this purpose", code="data_use_not_approved")
                    rule.simulation = self._simulate(state, tenant, source, rule, now)
                    rule.sample_review = None
                    rule.status = "simulated"
                elif action == "submit":
                    if rule.status != "simulated":
                        raise ConflictError("try out this version before review", code="simulation_required")
                    candidates = {row["signal_id"]: row for row in rule.simulation["candidates"]}
                    if any(row["signal_id"] not in candidates for row in sample):
                        raise ValidationError("the sample must come from this trial", field_name="sample")
                    rule.sample_review = {
                        "at": wire_time(now), "actor_id": context.actor_id, "note": note,
                        "rows": [{**row, "customer_id": candidates[row["signal_id"]]["customer_id"]} for row in sample],
                    }
                    # The tolerated share of misjudged customers is not decided, so any of them stops the version.
                    rule.status = "sample_failed" if any(row["finding"] == "misjudged" for row in sample) else "submitted"
                elif action == "return":
                    rule.status = "returned"
                    rule.checker_id = context.actor_id
                    rule.return_reason = return_reason
                else:
                    if not rule.simulation or not rule.simulation["sample"]:
                        raise ConflictError("a simulation with candidate evidence is required", code="simulation_required")
                    if rule.status != "submitted":
                        raise ConflictError("a passed sample review is required", code="sample_review_required")
                    if blockers := self._rule_blockers(tenant, rule, now):
                        raise ConflictError("this version may only be tried out", code=blockers[0])
                    if rule.effective_from <= now:
                        raise ConflictError("the approval window passed", code="rule_effective_time_passed")
                    rule.status = "approved"
                    rule.checker_id = context.actor_id
                rule.revision += 1
            self._emit_source_rule_changed(state, tenant, rule, correlation_id)
            return _Outcome(rule.wire(), 200, "crm_source_rule", source, rule.revision)

        return self._run_command(context, operation, key, {"source": source, **body}, correlation_id, mutate)

    def _settings(self, raw: Any, source: str) -> RuleSettings:
        fields = {"maturity_days", "minimum_sample", "minimum_signals"}
        windows = ("observation_window_days", "contact_cooldown_days")
        self._body(raw, fields | {"renewal_window_days", *windows}, fields)
        window = raw.get("renewal_window_days")
        if (window is not None) != (source == "S05"):
            raise ValidationError("renewal_window_days applies to S05 and is required for that source")
        return RuleSettings(
            self._integer(raw["maturity_days"], "maturity_days", 1, 3650),
            self._integer(raw["minimum_sample"], "minimum_sample", 1, 100000),
            self._integer(raw["minimum_signals"], "minimum_signals", 0, 100000),
            self._integer(window, "renewal_window_days", 1, 3650) if window is not None else None,
            *(None if raw.get(name) is None else self._integer(raw[name], name, 1, 3650) for name in windows),
        )

    @staticmethod
    def _data_fields(value: Any, source: str) -> tuple[str, ...]:
        required = SOURCE_FIELDS[source]
        if value is None:
            return required
        if (not isinstance(value, list) or len(value) > 20 or len(set(map(str, value))) != len(value)
                or any(not isinstance(name, str) or not 1 <= len(name) <= 80 for name in value)):
            raise ValidationError("data_fields must be distinct field names", field_name="data_fields")
        if missing := [name for name in required if name not in value]:
            raise ValidationError(f"this source must read {missing[0]}", field_name="data_fields", code="required_field_missing")
        return tuple(value)

    def _sample(self, rows: Any) -> list[dict[str, Any]]:
        if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
            raise ValidationError("sample must contain 1 to 200 candidates", field_name="sample")
        result = []
        for row in rows:
            self._body(row, {"signal_id", "finding", "reason"}, {"signal_id", "finding"})
            if not isinstance(row["signal_id"], str):
                raise ValidationError("signal_id must be text", field_name="sample")
            if not isinstance(row["finding"], str) or row["finding"] not in SAMPLE_FINDINGS:
                raise ValidationError("unknown sample finding", field_name="sample")
            reason = self._text(row["reason"], "reason", 500).strip() if row.get("reason") is not None else None
            if row["finding"] != "valid" and not reason:
                raise ValidationError("explain each misjudged or incomplete candidate", field_name="sample")
            result.append({"signal_id": row["signal_id"], "finding": row["finding"], "reason": reason})
        if len({row["signal_id"] for row in result}) != len(result):
            raise ValidationError("sample candidates must be distinct", field_name="sample")
        return result

    def _simulate(self, state, tenant, source, rule, now) -> dict[str, Any]:
        """A trial for review only. It assigns nobody and contacts nobody."""
        baseline = self._active_rule(state, tenant, source, now)
        rows = self._pending(state, tenant, source, now)
        replay = not rows
        if replay:
            rows = [row.signal for row in self._source_rows(state, tenant, source)]

        def evaluate(version):
            selected = set()
            return [self._evaluate(state, tenant, row, version, now, selected=selected, replay=replay) for row in rows]

        def counts(decisions):
            return [{"reason": reason, "count": count} for reason, count in sorted(Counter(row.reason for row in decisions).items())]

        draft = evaluate(rule)
        prior = evaluate(baseline) if baseline else []
        return {
            "at": wire_time(now), "sample": len(rows), "baseline_number": baseline.number if baseline else None,
            "baseline": counts(prior), "draft": counts(draft),
            "examples": [{"signal_id": after.signal.id, "before": before.reason, "after": after.reason}
                         for before, after in zip(prior, draft) if before.reason != after.reason],
            "candidates": [{"signal_id": row.signal.id, "customer_id": row.signal.customer_id, "reason": row.reason} for row in draft],
        }

    def _allocation(self, state, tenant, source, now):
        people = () if source == "S06" else sorted(set(self._source_provider().assignees(tenant, now)))
        counts = Counter((a.cohort, a.owner_id) for (t, _), a in state.source_assignments.items()
                         if source != "S06" and t == tenant and a.source == source)
        return people, counts

    @staticmethod
    def _choose(people, counts, decision, now):
        signal = decision.signal
        group = cohort_key(signal.source, decision.offer, decision.rule_number, now, signal)
        actor = min(people, key=lambda person: (counts[group, person], person))
        counts[group, actor] += 1
        return actor

    def generate_source(
        self, context: ActorContext, source: str, body: dict[str, Any], *,
        expected_version: int | None, key: str, correlation_id: str,
    ) -> ServiceResponse:
        operation = "generate_crm_source"
        self._authorize(context, SUPERVISOR, operation=operation, correlation_id=correlation_id)
        source = self._source(source)
        self._body(body, {"number", "capacity"}, {"number"})
        limits = body.get("capacity")
        if "capacity" in body:
            if not isinstance(limits, dict) or source == "S06":
                raise ValidationError("provide per-person capacity for sales batches")
            limits = {require_uuid(k, "owner_id"): self._integer(v, "capacity", 0, 2147483647) for k, v in limits.items()}
        number = self._integer(body["number"], "number", 1, 2147483647)
        provider = self._source_provider()
        tenant = context.tenant_id
        now = self._clock()

        def mutate(state: StoreState) -> _Outcome:
            self._snapshot_initial_rule(state, tenant, source)
            rule = self._active_rule(state, tenant, source, now)
            if not rule or rule.number != number:
                raise ConflictError("reload the effective rule before generating", code="active_rule_changed")
            if rule.stop:
                raise ConflictError("new assignments stopped", code="dispatch_stopped")
            self._cas(rule.revision, expected_version)
            if blockers := self._rule_blockers(tenant, rule, now):
                raise ConflictError("this version may only be tried out", code=blockers[0])
            generation_id = new_id()
            decisions = []
            source_event_ids = []
            assigned_count = 0
            assignees, counts = self._allocation(state, tenant, source, now)
            if limits is not None and limits.keys() - set(assignees):
                raise ValidationError("capacity must name eligible salespeople")
            pending = []
            for signal in self._pending(state, tenant, source, now):
                applicable = self._active_rule(state, tenant, source, signal.occurred_at)
                if applicable is None:
                    continue
                decision = self._evaluate(state, tenant, signal, applicable, now, hold=self._rule_hold(tenant, applicable, now))
                existing = state.source_decisions.get((tenant, signal.id))
                if (existing and source != "S06" and decision.reason == existing.reason
                        and decision.renewal_snapshot == existing.renewal_snapshot
                        and decision.renewal_routes == existing.renewal_routes):
                    continue  # Still waiting for the same fact. Keep the first result and its time.
                if source == "S06":
                    # After a lost response, recover the original M13 receipt even
                    # after expiry. M13 still checks validity for any new case.
                    if decision.reason == "annual_review_due" or (existing and existing.retry_annual):
                        decision = self._relay_annual(tenant, decision, now, correlation_id)
                    decision = replace(decision, generation_id=generation_id)
                elif decision.reason == "eligible":
                    if not assignees:
                        raise ConflictError("no eligible salesperson is available", code="no_assignee")
                    offer = decision.offer
                    available = [person for person in assignees if limits is None or limits.get(person, 0)]
                    if not available:
                        pending.append(signal.id)
                        continue
                    actor = self._choose(available, counts, decision, now)
                    if limits is not None:
                        limits[actor] -= 1
                    opportunity = self._assign(state, tenant, signal, applicable, offer, actor, now, correlation_id)
                    decision = replace(decision, reason="assigned", opportunity_id=opportunity.id, generation_id=generation_id)
                    assigned_count += 1
                else:
                    decision = replace(decision, generation_id=generation_id)
                    decision = self._attach_source(state, tenant, decision, existing, now, correlation_id)
                if existing and source != "S06":
                    decision = replace(decision, history=(
                        *existing.history, (existing.evaluated_at, existing.rule_number, existing.reason)))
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
            return _Outcome({"decisions": decisions, **({"pending_signal_ids": pending} if limits is not None else {})}, 201, "crm_source", source, rule.revision)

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
        action = body.get("action") if isinstance(body, dict) else None
        # The assignee cannot take their own case out of the denominator.
        roles = SUPERVISOR if action in ("reclassify", "reject_correction", "transfer") else CASE_ROLES if action == "request_correction" else {"sales"}
        self._authorize(context, roles, operation=operation, correlation_id=correlation_id)
        opportunity_id = require_uuid(opportunity_id, "opportunity_id")
        now = self._clock()
        command = self._case_command(body, now)

        def mutate(state: StoreState) -> _Outcome:
            opportunity, assignment = self._case(state, context, opportunity_id)
            asked = assignment.correction if assignment.correction and assignment.correction["state"] == "pending" else None
            if action in {"reclassify", "reject_correction"} and context.actor_id in {
                    assignment.owner_id, opportunity.owner_actor_id, asked["requested_by"] if asked else None}:
                raise ForbiddenError("another supervisor must reclassify this case")
            self._cas(opportunity.version, expected_version)
            if assignment.source == "S06":
                raise ConflictError("classify the original annual review", code="annual_review_unclassified")
            if opportunity.status not in OPPORTUNITY_OPEN_STATES:
                raise ConflictError("the opportunity is already closed", code="opportunity_terminal")
            if action == "transfer":
                target = require_uuid(command["owner_id"], "owner_id")
                if target not in self._source_provider().assignees(context.tenant_id, now) or target == opportunity.owner_actor_id:
                    raise ConflictError("choose a different eligible salesperson", code="invalid_transferee")
                if context.actor_id in {target, opportunity.owner_actor_id}:
                    raise ForbiddenError("a separate supervisor must authorize the transfer")
                assignment.transfers += ({"from": opportunity.owner_actor_id, "to": target, "reason": command["reason"],
                                          "actor_id": context.actor_id, "at": wire_time(now)},)
                opportunity.owner_actor_id = target
                opportunity.owner_since = now
                for item in state.work_items.values():
                    if item.tenant_id == context.tenant_id and item.opportunity_id == opportunity.id and item.status in WORK_ITEM_OPEN_DB_STATUSES:
                        item.owner_actor_id = target
                        item.version += 1
                        item.updated_at = now
            elif action == "request_correction":
                if asked:
                    raise ConflictError("this correction is waiting for review", code="correction_pending")
                # The case stays open and counted until an independent supervisor agrees.
                assignment.correction = {
                    "classification": command["classification"], "reason": command["reason"], "state": "pending",
                    "requested_by": context.actor_id, "requested_at": wire_time(now),
                    "reviewed_by": None, "reviewed_at": None, "review_reason": None,
                }
            elif action == "reject_correction":
                if not asked:
                    raise ConflictError("no correction is waiting for review", code="correction_not_pending")
                assignment.correction = {**asked, "state": "rejected", "reviewed_by": context.actor_id,
                                         "reviewed_at": wire_time(now), "review_reason": command["reason"]}
            elif action in {"close_failed", "reclassify"}:
                if asked and action == "close_failed":
                    raise ConflictError("this correction is waiting for review", code="correction_pending")
                if asked:
                    assignment.correction = {**asked, "state": "approved", "reviewed_by": context.actor_id,
                                             "reviewed_at": wire_time(now), "review_reason": command["reason"]}
                self._close_case(state, context, opportunity, assignment, command, now, correlation_id)
            elif action == "record_outcome":
                self._record_contact(state, context, opportunity, assignment, command, now)
            else:
                done = assignment.recommended_at if action == "recommend" else assignment.assessment_requested_at
                if done:
                    raise ConflictError("this step is already recorded",
                                        code="already_recommended" if action == "recommend" else "assessment_already_requested")
                blockers = self._step_blockers(state, opportunity, assignment, action, now)
                if blockers:
                    raise ConflictError("this step is not available yet", code=blockers[0])
                if action == "recommend":
                    assignment.recommended_at = now
                    opportunity.status = "proposed"
                else:
                    assignment.assessment_requested_at = now
                    opportunity.status = "qualifying"
            opportunity.version += 1
            opportunity.updated_at = now
            self._emit_opportunity_changed(state, opportunity, correlation_id)
            return _Outcome(self._source_case(state, context, opportunity, assignment, now), 200,
                            "opportunity", opportunity.id, opportunity.version)

        return self._run_command(context, operation, key, {"opportunity_id": opportunity_id, **body}, correlation_id, mutate)

    def _case_command(self, body: dict[str, Any], now: datetime) -> dict[str, Any]:
        """Validate the request itself. Rules that need the stored case run inside the transaction."""
        shapes = {
            "recommend": (set(), set()),
            "request_assessment": (set(), set()),
            "record_outcome": ({"outcome", "next_step"}, {"contacted_at", "channel", "need_summary", "next_step_due_at"}),
            "close_failed": ({"outcome"}, {"withdrawn_at"}),
            "transfer": ({"owner_id", "reason"}, set()),
            "reclassify": ({"classification", "reason"}, set()),
            "request_correction": ({"classification", "reason"}, set()),
            "reject_correction": ({"reason"}, set()),
        }
        action = body.get("action") if isinstance(body, dict) else None
        if not isinstance(action, str) or action not in shapes:
            raise ValidationError("unknown case action", field_name="action")
        required, optional = shapes[action]
        self._body(body, {"action"} | required | optional, {"action"} | required)
        command = {name: body.get(name) for name in required | optional}
        for name, limit in (("next_step", 500), ("need_summary", 500), ("reason", 500)):
            if name in required or command.get(name) is not None:
                command[name] = self._text(command[name], name, limit).strip()
                if not command[name]:
                    raise ValidationError(f"{name} is required", field_name=name)
        for name in ("contacted_at", "next_step_due_at", "withdrawn_at"):
            if command.get(name) is not None:
                command[name] = self._parse_time(command[name], name)
        outcome = command.get("outcome")
        if action == "record_outcome":
            if not isinstance(outcome, str) or outcome not in CONTACT_OUTCOMES:
                raise ValidationError("a contact outcome and next step are required")
            if command["channel"] is not None and (
                    not isinstance(command["channel"], str) or command["channel"] not in CONTACT_CHANNELS):
                raise ValidationError("channel is not supported", field_name="channel")
            if (command["channel"] is None) != (command["contacted_at"] is None):
                raise ValidationError("record the contact time together with its channel", field_name="contacted_at")
            if command["contacted_at"] and command["contacted_at"] > now:
                raise ValidationError("a contact cannot be in the future", field_name="contacted_at")
        elif action == "close_failed":
            if not isinstance(outcome, str) or outcome not in FAILURES:
                raise ValidationError("select the reason for closing")
            if (outcome == "withdrawn") != (command["withdrawn_at"] is not None):
                raise ValidationError("a withdrawal carries the time the customer withdrew", field_name="withdrawn_at")
            if command["withdrawn_at"] and command["withdrawn_at"] > now:
                raise ValidationError("a withdrawal cannot be in the future", field_name="withdrawn_at")
        elif action in {"reclassify", "request_correction"} and (
                not isinstance(command["classification"], str) or command["classification"] not in CLASSIFICATIONS):
            raise ValidationError("unknown classification", field_name="classification")
        return command

    def _record_contact(self, state, context, opportunity, assignment, command, now):
        outcome = command["outcome"]
        if self._promise_pending(state, opportunity):
            raise ConflictError("review pending", code="promise_review_pending")
        excluded = self._outreach_exclusion(state, context.tenant_id, assignment.signal, now, assignment)
        # Asking whether the need remains is the only way out of this pause.
        if excluded and excluded != "need_reconfirmation_required":
            raise ConflictError("sales outreach is blocked", code=excluded)
        if outcome in {"contacted", "interested"} and command["contacted_at"] is None:
            raise ValidationError("only a real contact counts, with its time and channel", field_name="contacted_at")
        if outcome == "interested" and command["need_summary"] is None:
            raise ValidationError("write down what the customer asked for", field_name="need_summary")
        due = command["next_step_due_at"]
        if due and due <= now:
            raise ValidationError("the next contact must be in the future", field_name="next_step_due_at")
        if outcome == "deferred" and due is None:
            raise ValidationError("agree on the next contact time first", field_name="next_step_due_at")
        if outcome == "waitlisted" and self._capacity_reason(context.tenant_id, assignment.offer, now) is None:
            raise ConflictError("the service has capacity now", code="capacity_available")
        assignment.contacts = (*assignment.contacts, ContactRecord(
            now, context.actor_id, outcome, command["next_step"], command["contacted_at"], command["channel"],
            command["need_summary"], due))
        assignment.outcome = outcome
        assignment.next_step = command["next_step"]
        assignment.next_step_due_at = due
        if outcome == "interested":
            assignment.need_summary = command["need_summary"]
            assignment.need_confirmed_at = now
        if due:
            item = self._upsert_work_item(
                state, context.tenant_id, customer_id=opportunity.customer_id, opportunity_id=opportunity.id,
                worklist=self._worklist_for_kind(opportunity.kind), cycle=opportunity.id, next_action=command["next_step"],
                due_at=due, reason_codes=[outcome], evidence_refs=[], owner_actor_id=opportunity.owner_actor_id,
                suggestion_origin="human", now=now,
            )
            item.due_at = due  # A newly agreed time replaces the earlier one.

    def _close_case(self, state, context, opportunity, assignment, command, now, correlation_id):
        tenant = context.tenant_id
        if any(row.tenant_id == tenant and row.opportunity_id == opportunity.id
               and row.decision_status in {"proposed", "under_review", "disputed"}
               for row in state.conversions.values()):
            raise ConflictError("resolve the pending conversion claim first", code="conversion_pending")
        reason = command.get("outcome") or "misclassified"
        if "classification" in command:
            case_id = None
            if command["classification"] == "service_request":
                case_id = self._source_provider().open_service_case(
                    tenant, opportunity.id, assignment.signal, command["reason"], now, correlation_id)
            assignment.reclassified = Reclassification(command["classification"], command["reason"], context.actor_id, now, case_id)
        elif reason == "withdrawn":
            assignment.withdrawn_at = command["withdrawn_at"]
        self._record_loss(state, opportunity, assignment, reason, now)

    def _need_confirmed(self, state, opportunity, assignment):
        demand = assignment.signal.demand
        written = assignment.source == "S01" and demand is not None and demand.kind in DEMAND_KINDS
        return (assignment.source in REQUEST_SOURCES or written or assignment.need_confirmed_at is not None or any(
            row.tenant_id == opportunity.tenant_id and row.opportunity_id == opportunity.id and row.two_way
            and row.outcome_code in {"needs_identified", "proposal_requested"} for row in state.activities.values()))

    def _step_blockers(self, state, opportunity, assignment, action, now) -> list[str]:
        """What still stands between this case and an assessment request or the fixed offer."""
        tenant, signal, offer = opportunity.tenant_id, assignment.signal, assignment.offer
        provider = self._source_provider()
        if self._promise_pending(state, opportunity):
            return ["promise_review_pending"]
        blockers = [self._outreach_exclusion(state, tenant, signal, now, assignment)]
        # A service the customer already has is delivered, not assessed or quoted again. Only a renewal is about that service.
        if signal.source != "S05":
            blockers.append("already_entitled" if provider.held_entitlement(
                tenant, signal.customer_id, offer.service_code, now) else None)
        blockers.append(None if self._need_confirmed(state, opportunity, assignment) else "need_confirmation_required")
        if action == "recommend":
            blockers.append(None if provider.offer(tenant, signal.offer_code, now) == offer else "offer_unavailable")
            if signal.source != "S05":
                items = self._data_items(tenant, signal, offer, now)
                blockers.append(self._data_reason(items))
                if items is not None and not any(row.item == TARGET_ASSESSMENT and row.status == "valid" for row in items):
                    blockers.append("target_assessment_required")
                blockers.append(self._capacity_reason(tenant, offer, now))
        return [reason for reason in blockers if reason]

    def _data_items(self, tenant, signal, offer, now):
        """Customer data this offer depends on. ``None`` for a first subscription, assessed in its own application."""
        if signal.source == "S05":
            return None
        items = self._source_provider().data_items(tenant, signal, offer, now)
        if signal.source in UPGRADE_SOURCES or offer.service_code == GUIDED_SERVICE:
            return items
        return items if any(row.required and row.status != "missing" for row in items) else None

    @staticmethod
    def _data_reason(items) -> str | None:
        if items is None:
            return None
        required = [row.status for row in items if row.required]
        if "unsuitable" in required:
            return "not_suitable"
        return None if required and set(required) == {"valid"} else "data_required"

    def _capacity_reason(self, tenant, offer, now) -> str | None:
        return {"available": None, "full": "capacity_insufficient"}.get(
            self._source_provider().capacity(tenant, offer, now).status, "capacity_unknown")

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
                    **self._outcomes(state, tenant, rows, now, supervisor),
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
                "comparison_limits": self._comparison_limits(cohorts) if supervisor else [],
                "data_state": "synthetic" if getattr(self._source_provider(), "is_fake", False) else "configured",
            }

        return ServiceResponse(self.repository.read(read))

    def _outcomes(self, state, tenant, rows, now, supervisor):
        """Everyone of the batch once, by what happened. A closed task is never counted as a sale."""
        provider = self._source_provider()
        ruled = {row.opportunity_id: row for row in state.conversions.values()
                 if row.tenant_id == tenant and row.decision_status in {"approved", "reversed"}}
        cases = []
        for identifier, assignment in rows:
            opportunity = state.opportunities[tenant, identifier]
            kept = provider.current_service_active(tenant, assignment.signal, now) if assignment.signal.current_service else None
            conversion = ruled.get(identifier)
            if assignment.reclassified:
                outcome = "reclassified"
            elif conversion:
                outcome = "refunded" if conversion.decision_status == "reversed" else f"converted_{OPPORTUNITY_KIND_FROM_DB[opportunity.kind]}"
            elif kept is False:
                outcome = "churned"
            elif opportunity.status in OPPORTUNITY_OPEN_STATES:
                outcome = "uncontacted" if not assignment.contacts else "unreachable" if all(
                    row.outcome == "unreachable" for row in assignment.contacts) else "in_progress"
            else:
                outcome = "declined_service_kept" if assignment.failure_reason == "declined" and kept else assignment.failure_reason or "closed"
            cases.append({"opportunity_id": identifier, "owner_id": assignment.owner_id,
                          "outcome": outcome, "original_service_active": kept, "mature": assignment.mature_at <= now})
        counts = Counter(row["outcome"] for row in cases)
        conversions = tuple(ruled[identifier] for identifier, _ in rows if identifier in ruled)
        realized = provider.realized(tenant, conversions) if supervisor and hasattr(provider, "realized") else None
        return {
            "outcomes": [{"outcome": name, "count": counts[name]} for name in sorted(counts)],
            # No source reports a retained customer who moved to a lower price.
            "unreported_outcomes": ["price_reduced_retention"],
            "cases": cases if supervisor else [], "realized": realized,
            "matures_through": wire_time(max(assignment.mature_at for _, assignment in rows)),
        }

    @staticmethod
    def _comparison_limits(cohorts):
        by_version = defaultdict(list)
        for row in cohorts:
            by_version[row["rule_number"]].append(row)
        versions = sorted(by_version)
        limits = []
        for old, new in zip(versions, versions[1:]):
            for before in by_version[old]:
                for after in by_version[new]:
                    if before["month"] != after["month"]:
                        continue
                    changes = [key for key in ("offer", "segment", "campaign", "maturity_days") if before[key] != after[key]]
                    if changes:
                        limits.append({"baseline_number": old, "current_number": new, "month": before["month"],
                                       "reason": "multiple_changes", "direct_attribution": False, "changed": changes,
                                       "before": {k: before[k] for k in changes}, "after": {k: after[k] for k in changes}})
        return limits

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

    def _kpi(self, state, tenant, rows, now, floor):
        misfiled = sum(a.reclassified is not None for _, a in rows)
        mature = [(identifier, a) for identifier, a in rows if a.mature_at <= now and a.reclassified is None]
        mature_ids = {identifier for identifier, _ in mature}
        deadline = {identifier: assignment.mature_at for identifier, assignment in mature}
        results = Counter(
            row.decision_status for row in state.conversions.values()
            if row.tenant_id == tenant and row.decision_status in {"approved", "reversed"}
            and row.opportunity_id in mature_ids and row.decision_at <= deadline[row.opportunity_id]
        )
        wins = sum(results.values())
        demand = {a.opportunity_id for a in state.activities.values()
                  if a.tenant_id == tenant and a.opportunity_id in mature_ids and a.two_way
                  and a.created_at <= deadline[a.opportunity_id]
                  and a.outcome_code in {"needs_identified", "proposal_requested"}}
        count = len(mature)
        assigned = [a.assigned_at for _, a in rows]
        return {
            "original_denominator": sum(a.mature_at <= now for _, a in rows),
            "refund_adjustments": results["reversed"], "net_successes": results["approved"],
            "assigned": len(rows), "sample": count, "denominator": count, "immature": len(rows) - misfiled - count,
            "misclassified": misfiled,
            "successes": wins, "valid_demand": len(demand), "minimum_sample": floor,
            "success_rate": wins / count if count >= floor else None,
            "demand_rate": len(demand) / count if count >= floor else None,
            "assigned_from": wire_time(min(assigned)), "assigned_through": wire_time(max(assigned)),
            "data_completeness": "sufficient" if count >= floor else "insufficient_sample",
        }

    def _source_case(self, state, context, opportunity, assignment, now):
        signal = assignment.signal
        tenant = context.tenant_id
        provider = self._source_provider()
        is_open = opportunity.status in OPPORTUNITY_OPEN_STATES and assignment.source != "S06"
        blocked = ("promise_review_pending" if self._promise_pending(state, opportunity)
                   else self._outreach_exclusion(state, tenant, signal, now, assignment))
        blockers = {step: self._step_blockers(state, opportunity, assignment, step, now) if is_open else []
                    for step in ("request_assessment", "recommend")}
        actions, transferees = [], []
        if is_open and "sales" in context.roles and opportunity.owner_actor_id == context.actor_id:
            actions.append("close_failed")
            if blocked in {None, "need_reconfirmation_required"}:
                actions.append("record_outcome")
            if not blockers["request_assessment"] and not assignment.assessment_requested_at and not assignment.recommended_at:
                actions.append("request_assessment")
            if not blockers["recommend"] and not assignment.recommended_at:
                actions.append("recommend")
        if is_open and "sales_supervisor" in context.roles and context.actor_id not in {assignment.owner_id, opportunity.owner_actor_id}:
            actions.append("reclassify")
            transferees = sorted(set(provider.assignees(tenant, now)) - {opportunity.owner_actor_id, context.actor_id})
            if transferees:
                actions.append("transfer")
        asked = bool(assignment.correction and assignment.correction["state"] == "pending")
        if asked:
            actions = [action for action in actions if action not in {"close_failed", "reclassify"}]
            if is_open and "sales_supervisor" in context.roles and context.actor_id not in {
                    assignment.owner_id, opportunity.owner_actor_id, assignment.correction["requested_by"]}:
                actions += ["reclassify", "reject_correction"]
        elif is_open and ("sales_supervisor" in context.roles or opportunity.owner_actor_id == context.actor_id):
            actions.append("request_correction")
        related = [row for row in state.conversions.values()
                   if row.tenant_id == tenant and row.opportunity_id == opportunity.id]
        conversion = max(related, key=lambda row: (row.decision_status in {"approved", "reversed"}, row.created_at), default=None)
        approved = conversion if conversion and conversion.decision_status in {"approved", "reversed"} else None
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
        opened_by = state.source_decisions.get((tenant, signal.id))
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
            "conversion": (conversion.original_decision or self._conversion_outcome(conversion, context, 200).value) if conversion else None,
            "refund_adjustment": ({"refund_id": conversion.refund_id, "conversion_id": conversion.id,
                                   "at": wire_time(conversion.updated_at), "state": "reversed"}
                                  if conversion and conversion.decision_status == "reversed" else None),
            "activities": [row.to_api([]) for row in activities],
            "sources": self._case_sources(state, tenant, opportunity.id, assignment),
            "prior_opportunity": self._prior_wire(state, tenant, opened_by.prior_opportunity_id if opened_by else None),
            "demand": signal.demand.wire() if signal.demand else None,
            "need_summary": assignment.need_summary,
            "need_confirmed": self._need_confirmed(state, opportunity, assignment),
            "need_confirmed_at": wire_time(assignment.need_confirmed_at) if assignment.need_confirmed_at else None,
            "correction": assignment.correction, "transferees": transferees,
            "owner_available": not provider.departed(tenant, opportunity.owner_actor_id, now) if opportunity.owner_actor_id else None,
            "open_work": [{"id": row.id, "next_action": row.next_action, "due_at": wire_time(row.due_at), "owner_id": row.owner_actor_id}
                          for row in sorted(state.work_items.values(), key=lambda row: (row.due_at, row.id))
                          if row.tenant_id == tenant and row.opportunity_id == opportunity.id and row.status in WORK_ITEM_OPEN_DB_STATUSES],
            "original_owner_id": assignment.owner_id, "transfers": list(assignment.transfers),
            "contact_attempts": sum(row.outcome == "unreachable" for row in assignment.contacts),
            "attempt_limit": None, "attempt_cooldown_days": None, "attempt_policy": "TBD",
            "contacts": [row.wire() for row in reversed(assignment.contacts)],
            "next_step_due_at": wire_time(assignment.next_step_due_at) if assignment.next_step_due_at else None,
            "assessment_requested_at": wire_time(assignment.assessment_requested_at) if assignment.assessment_requested_at else None,
            "assessment_blockers": blockers["request_assessment"], "offer_blockers": blockers["recommend"],
            "restricted_since": self._restricted_since(state, tenant, signal.customer_id, now) if blocked else None,
            "service_cases": [
                {"id": row.case_id, "category": row.category, "priority": row.priority, "open": row.open,
                 "resolved_at": wire_time(row.resolved_at) if row.resolved_at else None}
                for row in state.support_cases.values() if row.tenant_id == tenant and row.customer_id == signal.customer_id
            ],
            **self._live_facts(tenant, signal, assignment.offer, now)[0],
            "date_corrections": [row.wire() for row in assignment.corrections],
            "withdrawn_at": wire_time(assignment.withdrawn_at) if assignment.withdrawn_at else None,
            "reclassified": assignment.reclassified.wire() if assignment.reclassified else None,
            "conversion_progress": self._source_provider().conversion_progress(tenant, assignment, conversion, now),
            "allowed_actions": actions,
        }

    def _live_facts(self, tenant, signal, offer, now) -> tuple[dict[str, Any], RenewalFacts | None]:
        """Keep the public snapshot and the internal M02 notice from the same read."""
        provider = self._source_provider()
        renewal = provider.renewal(tenant, signal.current_contract_id, signal.current_entitlement_id, now) if signal.source == "S05" else None
        return {
            "data_items": [row.wire() for row in self._data_items(tenant, signal, offer, now) or ()] if offer else [],
            "capacity": provider.capacity(tenant, offer, now).wire() if offer and signal.source != "S05" else None,
            "renewal": renewal.wire() if renewal else None,
            "existing_entitlement_id": provider.held_entitlement(tenant, signal.customer_id, offer.service_code, now)
            if offer and signal.source != "S05" else None,
        }, renewal

    @staticmethod
    def _restricted_since(state, tenant, customer, now):
        times = [row.valid_from for row in state.suppressions.values()
                 if row.tenant_id == tenant and row.customer_id == customer and row.active(now)]
        return wire_time(min(times)) if times else None

    @staticmethod
    def _case_sources(state, tenant, opportunity_id, assignment):
        """Every event that brought this customer here, each with its own time."""
        rows = [row for (owner, _), row in state.source_decisions.items()
                if owner == tenant and opportunity_id in (row.opportunity_id, row.linked_opportunity_id)]
        return [{
            "signal_id": row.signal.id, "source": row.signal.source, "condition": row.signal.condition,
            "occurred_at": wire_time(row.signal.occurred_at), "recorded_at": wire_time(row.evaluated_at),
            "campaign": row.signal.campaign, "consent_purpose": row.signal.consent_purpose,
            "original": row.signal.id == assignment.signal.id,
        } for row in sorted(rows, key=lambda row: (row.signal.occurred_at, row.signal.id))]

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

    def _renewal_changed(self, tenant, row, now):
        # A fixed entitlement event can outlive the feed. Payment and activation
        # progress independently of the customer's permission to receive offers.
        signal = row.signal
        if signal.source != "S05" or row.opportunity_id or not row.renewal_snapshot:
            return False
        current = self._source_provider().renewal(
            tenant, signal.current_contract_id, signal.current_entitlement_id, now)
        if not current:
            return False
        # A mode edit alone must not reopen an old service request for sales.
        snapshot = row.renewal_snapshot
        if (current.payment != snapshot["payment"] or current.payment_id != snapshot["payment_id"]
                or current.successor_contract_id != snapshot["successor_contract_id"]):
            return True
        # Term start and registered termination can change the result without
        # changing any field of the public renewal snapshot.
        previous = dict(row.checks)
        return any(previous.get(code) != reason
                   for code, reason in self._renewal_fact_checks(signal, current, now))

    def _pending(self, state, tenant, source, now):
        # Retain the exact event across upstream feed rotation and lost responses.
        pending = {row.signal.id: row.signal for row in self._source_rows(state, tenant, source)
                   if row.waiting or self._renewal_changed(tenant, row, now)}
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
        active = self._active_rule(state, tenant, source, now)
        for signal in self._pending(state, tenant, source, now):
            rule = self._active_rule(state, tenant, source, signal.occurred_at)
            if rule is not None:
                # A blocked active version is shown as a trial list. Its own blockers stop the dispatch.
                hold = self._rule_hold(tenant, rule, now) if rule.number != active.number else None
                yield self._evaluate(state, tenant, signal, rule, now, selected=selected, hold=hold)

    def _evaluate(self, state, tenant, signal, rule, now, *, selected=None, replay=False, hold=None):
        """Check every condition of the rule. The first one that fails is the reason shown."""
        source = signal.source
        if source == "S06":
            return SourceDecision(signal, rule.number, now, self._annual_reason(tenant, signal, now))
        provider = self._source_provider()
        settings = rule.settings
        checks: list[tuple[str, str | None]] = []

        def check(code, failed, reason):
            checks.append((code, reason if failed else None))

        check("source_condition", signal.condition != SOURCE_CONDITIONS[source][0], "source_condition_missing")
        if signal.annual_event_id is not None:
            check("annual_reference", not self._annual_reference(state, tenant, signal), "annual_reference_mismatch")
        offer = provider.offer(tenant, signal.offer_code, now)
        facts, renewal = self._live_facts(tenant, signal, offer, now)
        limits = self._contact_limit_reason(state, tenant, signal, now)
        if source == "S05":
            # Contract operations and finance act on these whether or not sales may contact the customer.
            checks.extend(self._renewal_fact_checks(signal, renewal, now))
            if renewal and renewal.renewal_instruction == "declined" and limits in {"outreach_suppressed", "service_restricted"}:
                checks.insert(-1, ("renewal_service_hold", limits))
        checks.append(("contact_basis", self._contact_basis_reason(state, tenant, signal)))
        checks.append(("contact_limits", limits))
        check("suitability", not signal.eligible or (source in UPGRADE_SOURCES and not self._upgrade_suitability(
            state, tenant, signal.customer_id, "upgrade")[0]), "not_suitable")
        if source in UPGRADE_FROM:
            check("prior_service", signal.current_service != UPGRADE_FROM[source], "prior_service_mismatch")
        if source in UPGRADE_SOURCES or source == "S05":
            check("prior_service_active", not provider.current_service_active(tenant, signal, now), "prior_service_inactive")
        if source in UPGRADE_SOURCES:
            check("demand", not self._demand_usable(signal, settings), "demand_confirmation_required")
        check("signal_count", signal.signals < settings.minimum_signals, "threshold_not_met")
        omitted = source if replay else None
        prior, answered = self._finished_target(state, tenant, signal, offer.service_code, omit_source=omitted) if offer else (None, None)
        unclosed = self._unclosed_target(state, tenant, signal.customer_id, offer.service_code, omit_source=omitted) if offer else None
        linked = answered
        if source == "S05":
            linked, ended = self._renewal_ended(state, tenant, signal, offer, facts["renewal"], now, replay)
            if unclosed:
                ended = None  # Someone is working on this service now, so the event joins that case.
            self._renewal_checks(check, signal, settings, facts["renewal"], ended, answered, now)
        check("offer", not offer or offer.status != "approved", "offer_unavailable")
        if offer:
            if source != "S05":
                check("existing_entitlement", facts["existing_entitlement_id"] is not None, "already_entitled")
                check("new_need", answered is not None, "need_already_answered")
            # Capacity, data readiness and cooldown gate new assignments only.
            if unclosed:
                check("duplicate", True, "duplicate_open_opportunity")
            if source in UPGRADE_SOURCES:
                checks.append(("customer_data", self._data_reason(self._data_items(tenant, signal, offer, now))))
                checks.append(("capacity", self._capacity_reason(tenant, offer, now)))
            if source in {"S01", "S02", "S03", "S04"} and settings.contact_cooldown_days is not None:
                check("contact_cooldown", self._cooling_down(state, tenant, signal, settings, now), "contact_cooldown")
            target = (signal.customer_id, offer.service_code)
            if not unclosed:
                check("duplicate", selected is not None and target in selected, "duplicate_open_opportunity")
        if hold:
            check("rule_approval", True, hold)
        reason = next((failed for _, failed in checks if failed), "eligible")
        if reason == "eligible" and selected is not None:
            selected.add((signal.customer_id, offer.service_code))
        if reason == "duplicate_open_opportunity":
            linked = unclosed
        return SourceDecision(signal, rule.number, now, reason, offer, checks=tuple(checks), facts=facts,
                              linked_opportunity_id=linked if reason in JOINING_REASONS else None, prior_opportunity_id=prior)

    @staticmethod
    def _annual_reference(state, tenant, signal):
        annual = state.source_decisions.get((tenant, signal.annual_event_id))
        return bool(signal.source in {"S05", "S07"} and annual and annual.annual_receipt
                    and annual.signal.customer_id == signal.customer_id
                    and annual.signal.current_contract_id == signal.current_contract_id
                    and annual.signal.current_entitlement_id == signal.current_entitlement_id
                    and annual.signal.occurred_at <= signal.occurred_at)

    @staticmethod
    def _demand_usable(signal: SourceSignal, settings: RuleSettings) -> bool:
        demand = signal.demand
        if demand is None or demand.kind not in DEMAND_KINDS or demand.recorded_at > signal.occurred_at:
            return False
        window = settings.observation_window_days
        return window is None or demand.recorded_at >= signal.occurred_at - timedelta(days=window)

    @staticmethod
    def _renewal_fact_checks(signal, facts, now):
        conflict = facts and not same_day(signal.service_ends_at, facts.ends_at)
        stopping = facts and facts.termination_registered
        payment = facts.payment_blocker if facts else None
        if facts and not stopping and not payment:
            retention = bool(signal.demand and signal.demand.kind in RETENTION_KINDS)
            if facts.payment == "settled":
                route = facts.settled_route(now, retention=retention)
                # Normal renewals still go through the usual contact and mode checks.
                if route != "automatic_renewal":
                    payment = route
            elif facts.successor_contract_id:
                payment = "renewal_closed_service_issue" if retention else "already_renewed"
            elif facts.mode == "automatic" and now >= facts.ends_at:
                payment = "prior_service_inactive"
        return (
            ("contract_dates", "contract_dates_conflict" if conflict else None),
            ("renewal_payment", payment),
            ("renewal_notice", facts.notice_blocker if facts else None),
        )

    @staticmethod
    def _renewal_checks(check, signal, settings, facts, ended, answered, now):
        check("renewal_window", not signal.service_ends_at or not
              now < signal.service_ends_at <= now + timedelta(days=settings.renewal_window_days), "outside_renewal_window")
        check("renewal_period", ended is not None, ended)
        # A complaint already taken up by a finished case is not a new wish to leave.
        leaving = signal.demand is not None and signal.demand.kind in RETENTION_KINDS and answered is None
        check("renewal_mode", facts is not None and facts["mode"] == "automatic" and not leaving, "automatic_renewal")

    def _renewal_ended(self, state, tenant, signal, offer, facts, now, replay):
        """The S05 case of this contract period, and why the period opens no further one.

        Only the customer's own later request to talk about the renewal starts another cycle. A later complaint
        or cancellation goes to service: the sales question of this period is already settled.
        """
        case = None if replay else self._renewal_case(
            state, tenant, signal.current_contract_id, signal.service_ends_at, now, offer.service_code if offer else None)
        opportunity = state.opportunities[tenant, case] if case else None
        if opportunity and opportunity.status in OPPORTUNITY_OPEN_STATES:
            return case, None  # The open case takes the event.
        renewed = facts is not None and facts["successor_contract_id"] is not None
        if not opportunity and not renewed:
            return None, None
        kind = signal.demand.kind if signal.demand and not (
            opportunity and self._answered_by(state, tenant, signal, opportunity)) else None
        if kind in RETENTION_KINDS:
            return case, "renewal_closed_service_issue"
        if renewed or opportunity.status == "converted":
            return case, "already_renewed"
        return case, None if kind in DEMAND_KINDS else "renewal_period_closed"

    @staticmethod
    def _closed_at(state, opportunity) -> datetime:
        """When this goal ended. A withdrawal counts from the time the customer withdrew."""
        assignment = state.source_assignments.get((opportunity.tenant_id, opportunity.id))
        if opportunity.status == "converted" or assignment is None:
            return opportunity.converted_at or opportunity.updated_at
        return assignment.withdrawn_at or assignment.failed_at or opportunity.updated_at

    def _answered_by(self, state, tenant, signal, opportunity) -> bool:
        """Whether this finished case already dealt with what the customer said in this event."""
        assignment = state.source_assignments.get((tenant, opportunity.id))
        if assignment and assignment.reclassified and assignment.reclassified.classification == "source_corrected":
            return False  # The case rested on wrong data, so nobody answered the customer.
        ended = self._closed_at(state, opportunity)
        if signal.said_at <= (max(ended, assignment.signal.said_at) if assignment else ended):
            return True
        return signal.demand is not None and any(
            owner == tenant and opportunity.id in (row.opportunity_id, row.linked_opportunity_id)
            and row.signal.demand and row.signal.demand.id == signal.demand.id
            for (owner, _), row in state.source_decisions.items())

    def _finished_target(self, state, tenant, signal, service_code, *, omit_source=None):
        """The latest finished case for this customer and service, and the one that already answered this event."""
        rows = []
        for item in state.opportunities.values():
            assignment = state.source_assignments.get((tenant, item.id))
            if (item.tenant_id == tenant and item.customer_id == signal.customer_id and item.target_service_code == service_code
                    and item.status in {"lost", "converted"}
                    and not (assignment and assignment.source in {"S06", omit_source})):
                rows.append(item)
        rows.sort(key=lambda item: (self._closed_at(state, item), item.id), reverse=True)
        return (rows[0].id if rows else None,
                next((item.id for item in rows if self._answered_by(state, tenant, signal, item)), None))

    def _prior_wire(self, state, tenant, identifier):
        """The finished case a new cycle continues from. Reading it in full keeps its own permission."""
        if identifier is None:
            return None
        opportunity = state.opportunities[tenant, identifier]
        assignment = state.source_assignments.get((tenant, identifier))
        return {
            "opportunity_id": identifier, "source": assignment.source if assignment else None, "owner_id": opportunity.owner_actor_id,
            "outcome": "converted" if opportunity.status == "converted" else opportunity.loss_reason_code or "lost",
            "closed_at": wire_time(self._closed_at(state, opportunity)),
        }

    @staticmethod
    def _cooling_down(state, tenant, signal, settings, now):
        times = [row.occurred_at for row in state.activities.values() if row.tenant_id == tenant and row.customer_id == signal.customer_id]
        times += [contact.contacted_at or contact.recorded_at for (owner, _), row in state.source_assignments.items()
                  if owner == tenant and row.signal.customer_id == signal.customer_id for contact in row.contacts]
        if not times or max(times) <= now - timedelta(days=settings.contact_cooldown_days):
            return False
        # A question the customer raised after the last contact is theirs, not another push.
        return signal.demand is None or signal.demand.recorded_at <= max(times)

    @staticmethod
    def _unclosed_target(state, tenant, customer, service_code, *, omit_source=None) -> str | None:
        for item in state.opportunities.values():
            if (item.tenant_id != tenant or item.customer_id != customer or item.target_service_code != service_code
                    or item.status not in OPPORTUNITY_OPEN_STATES):
                continue
            assignment = state.source_assignments.get((tenant, item.id))
            if assignment and assignment.source == "S06":
                continue
            if not omit_source or not assignment or assignment.source != omit_source:
                return item.id
        return None

    def _attach_source(self, state, tenant, decision, existing, now, correlation_id):
        """Add this event to the case it belongs to. The case keeps its owner and its first source.

        An event evaluated again stays on the case it was added to. A finished case is not reopened or republished.
        """
        signal = decision.signal
        kept = existing.linked_opportunity_id if existing else None
        identifier = decision.linked_opportunity_id or kept
        changed = identifier != kept
        # A different end date corrects the open S05 case, once the contract itself agrees with it.
        agreed = bool((decision.facts or {}).get("renewal")) and ("contract_dates", None) in decision.checks
        if signal.source == "S05" and agreed and signal.service_ends_at:
            for (owner, key), row in state.source_assignments.items():
                if (owner == tenant and row.source == "S05" and row.signal.current_entitlement_id == signal.current_entitlement_id
                        and row.signal.customer_id == signal.customer_id and state.opportunities[(tenant, key)].status in OPPORTUNITY_OPEN_STATES
                        and not same_day(row.service_ends_at, signal.service_ends_at)):
                    row.corrections = (*row.corrections, DateCorrection(
                        signal.id, row.service_ends_at, signal.service_ends_at, decision.reason, now))
                    identifier, changed = key, True
        opportunity = state.opportunities[(tenant, identifier)] if changed else None
        if opportunity and opportunity.status in OPPORTUNITY_OPEN_STATES:
            opportunity.version += 1
            opportunity.updated_at = now
            self._emit_opportunity_changed(state, opportunity, correlation_id)
        return replace(decision, linked_opportunity_id=identifier)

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
        if signal.source == "S05" and signal.service_ends_at:
            # The case replaces the unowned reminder for the same contract period.
            self._close_work_item(state, tenant, signal.customer_id, "renewal",
                                  self._renewal_cycle(signal.current_contract_id, signal.service_ends_at))
        self._emit_opportunity_changed(state, opportunity, correlation_id)
        return opportunity

    def _case(self, state, context, identifier):
        opportunity = self._stored_opportunity(state, context.tenant_id, identifier)
        assignment = state.source_assignments.get((context.tenant_id, identifier))
        if assignment is None:
            raise NotFoundError("CRM source opportunity was not found")
        self._authorize_opportunity_owner(context, opportunity)
        return opportunity, assignment

    def _decision_wire(self, state, tenant, row):
        assignment = state.source_assignments.get((tenant, row.opportunity_id))
        opportunity = state.opportunities.get((tenant, row.opportunity_id))
        signal, facts = row.signal, row.facts or {}
        return {
            "signal_id": row.signal.id, "customer_id": row.signal.customer_id, "segment": row.signal.segment,
            "source": row.signal.source, "condition": row.signal.condition, "consent_purpose": row.signal.consent_purpose,
            "consent_evidence_id": row.signal.consent_evidence_id, "rule_number": row.rule_number,
            "evaluated_at": wire_time(row.evaluated_at), "reason": row.reason,
            "offer": row.offer.wire() if row.offer else None, "opportunity_id": row.opportunity_id,
            "owner_id": assignment.owner_id if assignment else None,
            "current_owner_id": opportunity.owner_actor_id if opportunity else None,
            "maintenance_owner_id": assignment.maintenance_owner_id if assignment else None,
            "correction_state": assignment.correction["state"] if assignment and assignment.correction else None,
            "assigned_at": wire_time(assignment.assigned_at) if assignment else None,
            "mature_at": wire_time(assignment.mature_at) if assignment else None,
            "outcome": "converted" if opportunity and opportunity.status == "converted" else assignment.outcome if assignment else None,
            "opportunity_state": OPPORTUNITY_STATE_FROM_DB[opportunity.status] if opportunity else None,
            "next_step_due_at": wire_time(assignment.next_step_due_at) if assignment and assignment.next_step_due_at else None,
            "occurred_at": wire_time(signal.occurred_at), "campaign": signal.campaign,
            "current_service": signal.current_service, "current_contract_id": signal.current_contract_id,
            "demand": signal.demand.wire() if signal.demand else None,
            "checks": [{"code": code, "passed": failed is None, "reason": failed} for code, failed in row.checks],
            "waiting": row.waiting, "handler": REASON_HANDLERS.get(row.reason),
            "linked_opportunity_id": row.linked_opportunity_id,
            "prior_opportunity": self._prior_wire(state, tenant, row.prior_opportunity_id),
            "data_items": facts.get("data_items", []), "capacity": facts.get("capacity"), "renewal": facts.get("renewal"),
            "existing_entitlement_id": facts.get("existing_entitlement_id"),
            "history": [{"evaluated_at": wire_time(at), "rule_number": number, "reason": reason} for at, number, reason in row.history],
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
