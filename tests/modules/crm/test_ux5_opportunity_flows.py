"""UC-11-A to F at the M10 command boundary.

The rules, transactions, permissions and receipts are the product's. The upstream
signal feed and the facts other modules own (contract, payment, assessment, capacity)
are replaced by the ``Feed`` below. The composed routes run in qa/test_ux_v5_opportunity.py.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from modules.crm.domain import (
    ConflictError, DependencyUnavailableError, ForbiddenError, StaleVersionError, ValidationError, new_id, wire_time,
)
from modules.crm.repository import SqliteRepository
from modules.crm.source_policy import (
    SOURCE_CONDITIONS, Capacity, DataItem, DataUse, DemandEvidence, RenewalFacts, SourceSignal,
)
from modules.crm.synthetic_sources import OFFERS, SyntheticSourceInputs
from modules.crm.ux_sources import SourceCrmService

NOW = datetime(2026, 12, 1, 2, tzinfo=timezone.utc)
OFFER = {"S01": "online", "S02": "online", "S03": "standard", "S04": "guided", "S05": "standard", "S07": "standard"}
PRIOR = {"S03": "online", "S04": "standard", "S05": "standard"}


class Feed(SyntheticSourceInputs):
    def __init__(self, tenant_id):
        super().__init__(SimpleNamespace(tenant_id=tenant_id, modules={}), NOW)
        self.rows, self.renewals, self.held, self.items, self.readings = [], {}, {}, {}, {}
        self.uses, self.opened, self.down = None, {}, False

    def signals(self, tenant_id, source):
        if self.down:
            raise DependencyUnavailableError("feed unavailable")
        return tuple(row for row in self.rows if row.source == source)

    def current_service_active(self, tenant_id, signal, at):
        return True

    def renewal(self, tenant_id, contract_id, entitlement_id, at):
        return self.renewals.get(contract_id)

    def held_entitlement(self, tenant_id, customer_id, service_code, at):
        return self.held.get((customer_id, service_code))

    def data_items(self, tenant_id, signal, offer, at):
        return self.items.get(signal.customer_id, (
            DataItem("suitability_assessment", "確認投資屬性", "valid"),
            DataItem("target_service_assessment", "確認目標服務", "valid", required=False)))

    def capacity(self, tenant_id, offer, at):
        return self.readings.get(offer.service_code, Capacity("available"))

    def data_uses(self, tenant_id, source, at):
        return super().data_uses(tenant_id, source, at) if self.uses is None else self.uses

    def open_service_case(self, tenant_id, opportunity_id, signal, reason, at, correlation_id):
        if self.down:
            raise DependencyUnavailableError("service desk unavailable")
        return self.opened.setdefault(opportunity_id, new_id())


class Desk:
    """Short commands for one tenant. Each one goes through the public service method."""

    def __init__(self, repository, evidence, actors):
        self.actors, self.evidence, self.now = actors, evidence, NOW
        self.feed = Feed(actors.tenant_id)
        self.service = SourceCrmService(repository, evidence, source_inputs=self.feed, clock=lambda: self.now)
        self.service.source_inputs.assignees = lambda tenant, at: (actors.sales_id,)

    def signal(self, source, customer=None, **changes):
        condition, _, purpose = SOURCE_CONDITIONS[source]
        row = SourceSignal(new_id(), source, customer or new_id(), self.now, condition, "合成客群", "合成來源", OFFER[source],
                           purpose, new_id(), True, 2, PRIOR.get(source))
        if source in PRIOR:
            row = replace(row, current_contract_id=new_id(), current_entitlement_id=new_id())
        if source in {"S03", "S04"}:
            row = replace(row, demand=DemandEvidence(new_id(), "question", "合成提問：希望每月說明研究", self.now))
        if source == "S05":
            row = replace(row, service_ends_at=self.now + timedelta(days=30))
        row = replace(row, **changes)
        if source == "S05":
            self.feed.renewals.setdefault(row.current_contract_id, RenewalFacts(row.service_ends_at, "manual"))
        self.feed.rows.append(row)
        return row

    def generate(self, source, key=None, actor=None, number=1, version=1):
        return self.service.generate_source(actor or self.actors.supervisor(), source, {"number": number}, expected_version=version,
                                            key=key or f"generate-{new_id()}", correlation_id=new_id()).data["decisions"]

    def opened(self, source, **changes):
        signal = self.signal(source, **changes)
        row = next(row for row in self.generate(source) if row["signal_id"] == signal.id)
        assert row["reason"] == "assigned", row["reason"]
        return signal, row["opportunity_id"]

    def case(self, opportunity, actor=None):
        return self.service.get_source_case(actor or self.actors.sales(), opportunity, correlation_id=new_id()).data

    def act(self, opportunity, action, *, version=None, key=None, actor=None, **body):
        version = version or self.state.opportunities[self.actors.tenant_id, opportunity].version
        return self.service.change_source_case(actor or self.actors.sales(), opportunity, {"action": action, **body},
                                               expected_version=version, key=key or f"case-{new_id()}", correlation_id=new_id())

    def refused(self, code, opportunity, action, error=ConflictError, **body):
        before = self.facts()
        with pytest.raises(error) as caught:
            self.act(opportunity, action, **body)
        assert caught.value.code == code
        assert self.facts() == before

    def contact(self, opportunity, outcome="interested", **body):
        fields = {"next_step": "合成下一步", "contacted_at": wire_time(self.now), "channel": "phone"}
        if outcome == "interested":
            fields["need_summary"] = "合成客戶表示希望每月說明研究"
        return self.act(opportunity, "record_outcome", outcome=outcome, **{**fields, **body}).data

    def rule(self, source, action, *, version, actor=None, number=2, **body):
        return self.service.change_source_rule(actor or self.actors.supervisor(), source, {"action": action, "number": number, **body},
                                               expected_version=version, key=f"rule-{new_id()}", correlation_id=new_id()).data

    @property
    def state(self):
        return self.service.repository.snapshot()

    def facts(self):
        state = self.state
        return (state.opportunities, state.source_assignments, state.source_decisions, state.work_items, state.source_rules, state.outbox)

    def complaint(self, customer, *, solved=False, case_id=None):
        case_id = case_id or new_id()
        tenant = self.actors.tenant_id

        def change(state):
            if solved:
                self.service.record_support_case_resolved(state, tenant, case_id, self.now, new_id())
            else:
                self.service.record_support_case_opened(state, tenant, case_id, customer, "complaint", "normal", self.now, new_id())

        self.service.repository.atomic(change)
        return case_id

    def todos(self, customer):
        rows = self.service.list_crm_worklists(self.actors.supervisor(), state_filter=None, cursor=None, limit=200, as_of=self.now).data["items"]
        return [row for row in rows if row["customer_id"] == customer]


@pytest.fixture
def desk(repository, evidence, actors):
    return Desk(repository, evidence, actors)


SETTINGS = {"maturity_days": 7, "minimum_sample": 3, "minimum_signals": 1, "observation_window_days": 30, "contact_cooldown_days": 5}


def manual(desk, customer, kind="new_subscription", service="RESEARCH_ACCESS"):
    return desk.service.create_opportunity(desk.actors.sales(), {
        "customer_id": customer, "type": kind, "service_code": service, "reason_code": "attended_event",
        "owner_id": desk.actors.sales_id, "due_at": wire_time(desk.now + timedelta(days=1)),
    }, idempotency_key=f"manual-{new_id()}")


def follow_up(desk, opportunity, action="call", version=1):
    return desk.service.set_next_action(desk.actors.sales(), opportunity, {
        "owner_id": desk.actors.sales_id, "action_type": action, "due_at": wire_time(desk.now + timedelta(days=1)),
        "reason_code": "follow_up",
    }, expected_version=version, idempotency_key=f"next-{new_id()}")


# ---- UC-11-A -----------------------------------------------------------------


def test_a_e01_attendance_alone_never_becomes_sales_work(desk):
    attended = desk.signal("S02", consent_granted=False, consent_evidence_id=None)
    row, = desk.generate("S02")
    assert (row["reason"], row["opportunity_id"], row["handler"]) == ("contact_consent_required", None, "marketing")
    with pytest.raises(ConflictError) as refused:
        manual(desk, attended.customer_id)
    assert refused.value.code == "contact_consent_required"
    assert not desk.state.opportunities and not desk.state.work_items
    # A request months later is its own event for its own service. The attendance record does not change.
    desk.signal("S07", attended.customer_id)
    later, = desk.generate("S07")
    assert later["reason"] == "assigned"
    assert desk.service.list_source(desk.actors.supervisor(), "S02", correlation_id=new_id()).data["decisions"] == [row]
    with pytest.raises(ConflictError):
        manual(desk, attended.customer_id, service="GUIDED_ADVISORY")


def test_a_e01_unknown_customers_need_a_basis_and_service_contact_stays_open(desk):
    customer, tenant = new_id(), desk.actors.tenant_id
    with pytest.raises(ConflictError):
        manual(desk, customer)
    consent = new_id()
    desk.service.repository.atomic(lambda state: desk.service.record_consent_changed(
        state, tenant, customer, consent, "marketing", True, correlation_id=new_id()))
    made = manual(desk, customer).data["id"]
    desk.service.repository.atomic(lambda state: state.consents[tenant, consent].update(granted=False))
    with pytest.raises(ConflictError) as refused:
        follow_up(desk, made)
    assert refused.value.code == "contact_consent_required"
    assert follow_up(desk, made, "resolve_issue").status == 201


@pytest.mark.parametrize("order", [("S01", "S02"), ("S02", "S01")])
def test_a_e02_a_second_source_joins_the_open_case(desk, order):
    customer = new_id()
    first = desk.signal(order[0], customer, occurred_at=NOW - timedelta(days=3))
    original, = desk.generate(order[0])
    second = desk.signal(order[1], customer)
    row, = desk.generate(order[1])
    assert (row["reason"], row["opportunity_id"]) == ("duplicate_open_opportunity", None)
    assert row["linked_opportunity_id"] == original["opportunity_id"]
    case = desk.case(original["opportunity_id"])
    assert [(item["signal_id"], item["occurred_at"], item["original"]) for item in case["sources"]] == [
        (first.id, wire_time(first.occurred_at), True), (second.id, wire_time(second.occurred_at), False)]
    assert case["source"] == order[0] and case["opportunity"]["version"] == 2
    assert desk.generate(order[1]) == [] and len(desk.case(original["opportunity_id"])["sources"]) == 2
    assert len(desk.state.opportunities) == 1


def test_a_generation_replays_the_same_command_and_rejects_the_wrong_person_or_version(desk):
    desk.signal("S01")
    for actor in (desk.actors.sales(), desk.actors.marketing(), desk.actors.service_agent()):
        with pytest.raises(ForbiddenError):
            desk.generate("S01", actor=actor)
    with pytest.raises(StaleVersionError):
        desk.generate("S01", version=9)
    first = desk.generate("S01", key="same-command-1")
    state = desk.facts()
    assert desk.generate("S01", key="same-command-1") == first and desk.facts() == state


def test_unavailable_feed_is_not_an_empty_list(desk):
    desk.signal("S01")
    done = desk.generate("S01")
    desk.feed.down = True
    view = desk.service.list_source(desk.actors.supervisor(), "S01", correlation_id=new_id()).data
    assert (view["feed_state"], view["preview"], view["decisions"]) == ("unavailable", [], done)
    before = desk.facts()
    with pytest.raises(DependencyUnavailableError):
        desk.generate("S01")
    assert desk.facts() == before
    desk.feed.down = False
    assert desk.service.list_source(desk.actors.supervisor(), "S01", correlation_id=new_id()).data["feed_state"] == "ready"


# ---- UC-11-B -----------------------------------------------------------------


def test_b_e01_reading_is_not_a_need_and_new_evidence_is_evaluated_again(desk):
    read_only = desk.signal("S03", signals=50, demand=None)
    row, = desk.generate("S03")
    assert (row["reason"], row["handler"], row["demand"]) == ("demand_confirmation_required", "marketing", None)
    assert {check["code"]: check["passed"] for check in row["checks"]}["signal_count"] is True
    asked = desk.signal("S03", read_only.customer_id)
    later, = desk.generate("S03")
    assert later["reason"] == "assigned" and later["demand"]["evidence_id"] == asked.demand.id
    kept = desk.service.list_source(desk.actors.supervisor(), "S03", correlation_id=new_id()).data["decisions"]
    assert row in kept and len(kept) == 2


def test_b_e01_an_old_question_is_outside_the_observation_window(desk):
    old = DemandEvidence(new_id(), "question", "合成舊提問", NOW - timedelta(days=91))
    desk.signal("S03", demand=old)
    desk.signal("S03", demand=replace(old, recorded_at=NOW - timedelta(days=89)))
    assert sorted(row["reason"] for row in desk.generate("S03")) == ["assigned", "demand_confirmation_required"]


def test_b_e02_a_solved_complaint_needs_the_customer_to_ask_again(desk):
    signal, opportunity = desk.opened("S03")
    desk.contact(opportunity)
    complaint = desk.complaint(signal.customer_id)
    paused = desk.case(opportunity)
    assert paused["outreach_exclusion"] == "service_restricted" and paused["allowed_actions"] == ["close_failed"]
    assert [(row["id"], row["open"]) for row in paused["service_cases"]] == [(complaint, True)]
    desk.refused("service_restricted", opportunity, "recommend")
    desk.now += timedelta(hours=1)
    desk.complaint(signal.customer_id, solved=True, case_id=complaint)
    waiting = desk.case(opportunity)
    assert waiting["outreach_exclusion"] == "need_reconfirmation_required"
    assert waiting["allowed_actions"] == ["close_failed", "record_outcome"]
    desk.refused("need_reconfirmation_required", opportunity, "recommend")
    desk.now += timedelta(hours=1)
    # Reaching the customer is not enough. Only a confirmed need restores the case.
    assert "recommend" not in desk.contact(opportunity, "contacted")["allowed_actions"]
    resumed = desk.contact(opportunity)
    assert resumed["outreach_exclusion"] is None and "recommend" in resumed["allowed_actions"]
    assert desk.act(opportunity, "recommend").data["recommended_at"] and len(desk.state.opportunities) == 1


def test_b_n01_the_need_comes_before_the_assessment_and_the_offer(desk):
    _, opportunity = desk.opened("S03")
    fresh = desk.case(opportunity)
    assert fresh["need_confirmed"] is False and fresh["offer_blockers"] == ["need_confirmation_required"]
    for action in ("request_assessment", "recommend"):
        desk.refused("need_confirmation_required", opportunity, action)
    asked = desk.contact(opportunity)
    assert asked["need_summary"] == "合成客戶表示希望每月說明研究" and asked["contacts"][0]["channel"] == "phone"
    assert desk.act(opportunity, "request_assessment").data["opportunity"]["state"] == "qualified"
    desk.refused("assessment_already_requested", opportunity, "request_assessment")
    offered = desk.act(opportunity, "recommend").data
    assert offered["opportunity"]["state"] == "proposal"
    desk.refused("already_recommended", opportunity, "recommend")


def test_contact_results_carry_their_own_facts(desk):
    _, opportunity = desk.opened("S03")
    facts = {"next_step": "合成下一步", "contacted_at": wire_time(NOW), "channel": "phone"}
    for body in (
        {"outcome": "contacted", "next_step": "只開啟頁面"},
        {"outcome": "interested", **facts},
        {"outcome": "deferred", "next_step": "再約"},
        {"outcome": "deferred", "next_step": "再約", "next_step_due_at": wire_time(NOW - timedelta(days=1))},
        {"outcome": "contacted", **facts, "contacted_at": wire_time(NOW + timedelta(days=1))},
        {"outcome": "contacted", "next_step": "x", "channel": "phone"},
        {"outcome": "contacted", **facts, "channel": "telepathy"},
        {"outcome": "declined", **facts},
    ):
        desk.refused("validation_failed", opportunity, "record_outcome", ValidationError, **body)
    due = NOW + timedelta(days=9)
    waiting = desk.act(opportunity, "record_outcome", outcome="deferred", next_step="客戶約定年後再談",
                       next_step_due_at=wire_time(due)).data
    todo, = desk.todos(waiting["opportunity"]["customer_id"])
    assert (todo["opportunity_id"], todo["due_at"]) == (opportunity, wire_time(due))
    later = due + timedelta(days=5)
    desk.act(opportunity, "record_outcome", outcome="deferred", next_step="客戶改期", next_step_due_at=wire_time(later))
    todo, = desk.todos(waiting["opportunity"]["customer_id"])
    assert todo["due_at"] == wire_time(later) and len(desk.case(opportunity)["contacts"]) == 2


def test_b_e03_a_refusal_ends_this_case_and_a_new_question_starts_another(desk):
    signal, opportunity = desk.opened("S03")
    closed = desk.act(opportunity, "close_failed", outcome="declined", key="decline-once").data
    assert closed["opportunity"]["state"] == "lost" and closed["original_service_active"] is True
    desk.now += timedelta(days=1)
    desk.signal("S03", signal.customer_id)
    again, = desk.generate("S03")
    assert again["reason"] == "assigned" and again["opportunity_id"] != opportunity
    assert follow_up(desk, again["opportunity_id"]).data["state"] == "open"  # The closed case's to-do does not swallow it.
    desk.now += timedelta(days=30)
    cohort, = desk.service.source_cohorts(desk.actors.supervisor(), "S03", correlation_id=new_id()).data["cohorts"]
    assert (cohort["assigned"], cohort["denominator"]) == (2, 2)


def test_cooldown_holds_a_push_but_not_the_customers_own_new_question(desk):
    # The call was about another service, so it answers nothing the customer asked about this one.
    other, opportunity = desk.opened("S07", offer_code="guided")
    desk.contact(opportunity, "contacted")
    desk.now += timedelta(days=2)
    asked = DemandEvidence(new_id(), "question", "合成提問", NOW - timedelta(days=1))
    held = desk.signal("S03", other.customer_id, demand=asked)
    row, = desk.generate("S03")
    assert (row["reason"], row["waiting"]) == ("contact_cooldown", True)
    assert desk.generate("S03") == []  # Nothing changed, so nothing is written again.
    desk.now += timedelta(days=6)
    later, = desk.generate("S03")
    assert (later["signal_id"], later["reason"]) == (held.id, "assigned")
    assert [entry["reason"] for entry in later["history"]] == ["contact_cooldown"]
    # Asked again right after a contact, it does not wait.
    contacted = desk.opened("S07", offer_code="guided")
    desk.contact(contacted[1], "contacted")
    desk.now += timedelta(hours=1)
    desk.signal("S03", contacted[0].customer_id)
    assert desk.generate("S03")[0]["reason"] == "assigned"


@pytest.mark.parametrize("source", ["S03", "S04", "S07"])
@pytest.mark.parametrize("outcome", ["declined", "unsuitable", "no_new_service_need"])
def test_b_e03_what_was_said_before_the_refusal_never_opens_another_case(desk, source, outcome):
    signal, opportunity = desk.opened(source)
    desk.act(opportunity, "close_failed", outcome=outcome)
    version = desk.state.opportunities[desk.actors.tenant_id, opportunity].version
    for days in (1, 40):  # Within the cooldown and long after it.
        desk.now = NOW + timedelta(days=days)
        desk.signal(source, signal.customer_id, demand=signal.demand, occurred_at=desk.now if signal.demand else NOW)
        row, = desk.generate(source)
        assert (row["reason"], row["waiting"], row["opportunity_id"]) == ("need_already_answered", False, None)
        assert row["linked_opportunity_id"] == row["prior_opportunity"]["opportunity_id"] == opportunity
        assert row["prior_opportunity"]["outcome"] == outcome
    # A feed that repeats the same record with a newer time is still the same question.
    if signal.demand:
        desk.signal(source, signal.customer_id, demand=replace(signal.demand, recorded_at=desk.now))
        assert desk.generate(source)[0]["reason"] == "need_already_answered"
    assert len(desk.state.opportunities) == 1
    assert desk.state.opportunities[desk.actors.tenant_id, opportunity].version == version  # The finished case is not republished.
    assert len(desk.case(opportunity)["sources"]) == (4 if signal.demand else 3)


def test_b_e03_a_wait_does_not_outlive_the_refusal(desk):
    signal, opportunity = desk.opened("S04")
    desk.act(opportunity, "close_failed", outcome="declined")
    desk.now += timedelta(days=1)
    desk.feed.readings["GUIDED_ADVISORY"] = Capacity("unknown")
    desk.feed.items[signal.customer_id] = (DataItem("suitability_assessment", "確認投資屬性", "missing"),)
    desk.signal("S04", signal.customer_id, demand=signal.demand)
    row, = desk.generate("S04")
    assert (row["reason"], row["waiting"]) == ("need_already_answered", False)  # Nobody is asked for data or capacity.


def test_s11_2_a_new_request_after_the_refusal_names_the_case_it_continues(desk):
    signal, first = desk.opened("S03")
    assert desk.case(first)["prior_opportunity"] is None
    desk.now += timedelta(hours=1)
    desk.act(first, "close_failed", outcome="declined")
    closed = {"opportunity_id": first, "source": "S03", "owner_id": desk.actors.sales_id, "outcome": "declined",
              "closed_at": wire_time(desk.now)}
    desk.now += timedelta(days=1)
    desk.signal("S03", signal.customer_id)
    preview, = desk.service.list_source(desk.actors.supervisor(), "S03", correlation_id=new_id()).data["preview"]
    assert (preview["reason"], preview["prior_opportunity"]) == ("eligible", closed)
    row, = desk.generate("S03")
    assert (row["reason"], row["prior_opportunity"], row["linked_opportunity_id"]) == ("assigned", closed, None)
    second = row["opportunity_id"]
    assert desk.case(second)["prior_opportunity"] == closed
    # A third cycle continues from the second one, whatever source brings it.
    withdrawn = desk.now + timedelta(hours=1)
    desk.now += timedelta(hours=3)
    desk.act(second, "close_failed", outcome="withdrawn", withdrawn_at=wire_time(withdrawn))
    desk.signal("S07", signal.customer_id, occurred_at=withdrawn + timedelta(hours=1))  # Asked again before it was filed.
    third, = desk.generate("S07")
    assert third["reason"] == "assigned"
    assert (third["prior_opportunity"]["opportunity_id"], third["prior_opportunity"]["outcome"],
            third["prior_opportunity"]["closed_at"]) == (second, "withdrawn", wire_time(withdrawn))


@pytest.mark.parametrize("classification, reason", [("service_request", "need_already_answered"), ("source_corrected", "assigned")])
def test_e_e02_a_misfiled_question_stays_with_service_and_a_corrected_source_may_return(desk, classification, reason):
    signal, opportunity = desk.opened("S03")
    desk.act(opportunity, "reclassify", actor=desk.actors.supervisor(), classification=classification, reason="合成更正")
    desk.now += timedelta(days=1)
    desk.signal("S03", signal.customer_id, demand=signal.demand)
    row, = desk.generate("S03")
    assert (row["reason"], row["prior_opportunity"]["opportunity_id"], row["prior_opportunity"]["outcome"]) == (
        reason, opportunity, "misclassified")


@pytest.mark.parametrize("source", ["S01", "S02", "S03", "S04", "S07"])
def test_s11_2_a_right_gained_after_the_assignment_stops_the_assessment_too(desk, source):
    signal, opportunity = desk.opened(source)
    desk.contact(opportunity)
    assert "request_assessment" in desk.case(opportunity)["allowed_actions"]
    desk.feed.held[signal.customer_id, OFFERS[OFFER[source]].service_code] = new_id()
    case = desk.case(opportunity)
    assert case["assessment_blockers"] == ["already_entitled"] and case["offer_blockers"][0] == "already_entitled"
    assert not {"request_assessment", "recommend"} & set(case["allowed_actions"])
    desk.refused("already_entitled", opportunity, "request_assessment")
    desk.refused("already_entitled", opportunity, "recommend")
    desk.feed.held.clear()
    assert desk.act(opportunity, "request_assessment").data["opportunity"]["state"] == "qualified"


def test_a_step5_a_lead_needs_the_customers_words_or_a_recorded_need(desk):
    _, opportunity = desk.opened("S01")
    fresh = desk.case(opportunity)
    assert (fresh["need_confirmed"], fresh["demand"], fresh["need_summary"], fresh["contacts"]) == (False, None, None, [])
    assert not {"request_assessment", "recommend"} & set(fresh["allowed_actions"])
    for action in ("request_assessment", "recommend"):
        desk.refused("need_confirmation_required", opportunity, action)
    assert "recommend" not in desk.contact(opportunity, "contacted")["allowed_actions"]  # A call alone is not a need.
    assert desk.contact(opportunity)["need_confirmed"] is True
    assert desk.act(opportunity, "recommend").data["recommended_at"]
    # A lead that quotes the customer already says what is needed. An unhappy remark does not.
    _, quoted = desk.opened("S01", demand=DemandEvidence(new_id(), "request", "合成留言：想訂閱線上研究", NOW))
    assert desk.case(quoted)["need_confirmed"] is True and desk.act(quoted, "recommend").data["recommended_at"]
    _, unhappy = desk.opened("S01", demand=DemandEvidence(new_id(), "dissatisfaction", "合成留言：等太久", NOW))
    desk.refused("need_confirmation_required", unhappy, "recommend")
    # S07 is the customer's own identified request, so it opens confirmed.
    _, asked = desk.opened("S07")
    assert desk.case(asked)["need_confirmed"] is True


# ---- UC-11-C -----------------------------------------------------------------


@pytest.mark.parametrize("reading, reason", [
    (Capacity("full", (NOW + timedelta(days=30)).date()), "capacity_insufficient"), (Capacity("unknown"), "capacity_unknown")])
def test_c_e01_without_capacity_nobody_is_assigned_until_it_returns(desk, reading, reason):
    desk.feed.readings["GUIDED_ADVISORY"] = reading
    signal = desk.signal("S04")
    row, = desk.generate("S04")
    assert (row["reason"], row["handler"], row["waiting"]) == (reason, "service_supervisor", True)
    assert row["capacity"] == reading.wire() and not desk.state.opportunities
    desk.feed.readings.clear()
    desk.now += timedelta(days=1)
    back, = desk.generate("S04")
    assert (back["signal_id"], back["reason"]) == (signal.id, "assigned") and back["history"][0]["reason"] == reason


def test_c_e01_capacity_lost_after_assignment_waits_on_the_same_case(desk):
    _, opportunity = desk.opened("S04")
    desk.contact(opportunity)
    desk.refused("capacity_available", opportunity, "record_outcome", outcome="waitlisted", next_step="等候容量")
    desk.feed.readings["GUIDED_ADVISORY"] = Capacity("full", (NOW + timedelta(days=30)).date())
    full = desk.case(opportunity)
    assert full["capacity"]["next_available_on"] == "2026-12-31" and full["offer_blockers"] == ["capacity_insufficient"]
    desk.refused("capacity_insufficient", opportunity, "recommend")
    waiting = desk.act(opportunity, "record_outcome", outcome="waitlisted", next_step="等候容量").data
    assert waiting["outcome"] == "waitlisted" and waiting["opportunity"]["state"] == "open"
    desk.feed.readings.clear()
    assert desk.act(opportunity, "recommend").data["recommended_at"] and len(desk.state.opportunities) == 1


def test_c_e02_fee_potential_alone_ends_s04_and_opens_nothing_else(desk):
    signal, opportunity = desk.opened("S04")
    desk.contact(opportunity, "contacted", need_summary="客戶確認沒有新增服務需求")
    assert "recommend" not in desk.case(opportunity)["allowed_actions"]
    closed = desk.act(opportunity, "close_failed", outcome="no_new_service_need").data
    assert closed["failure_reason"] == "no_new_service_need" and closed["original_service_active"] is True
    for source in ("S03", "S04", "S05", "S07"):
        assert desk.generate(source) == []
    assert len(desk.state.opportunities) == 1 and not desk.state.conversions
    # A renewal of the same contract is a separate event with its own evidence.
    desk.signal("S05", signal.customer_id, current_contract_id=signal.current_contract_id)
    assert desk.generate("S05")[0]["reason"] == "assigned"


@pytest.mark.parametrize("status, reason", [("missing", "data_required"), ("expired", "data_required"), ("unsuitable", "not_suitable")])
def test_c_e03_missing_data_is_not_a_failed_assessment(desk, status, reason):
    signal = desk.signal("S04")
    desk.feed.items[signal.customer_id] = (DataItem("suitability_assessment", "確認投資屬性", status),)
    row, = desk.generate("S04")
    assert (row["reason"], row["waiting"]) == (reason, reason == "data_required")
    assert (row["data_items"][0]["item"], row["data_items"][0]["purpose"], row["data_items"][0]["status"]) == (
        "suitability_assessment", "確認投資屬性", status)
    desk.feed.items.clear()
    assert [item["reason"] for item in desk.generate("S04")] == (["assigned"] if reason == "data_required" else [])


@pytest.mark.parametrize("offer, status, reason", [
    ("guided", "missing", "data_required"), ("guided", "expired", "data_required"), ("guided", "unsuitable", "not_suitable"),
    ("standard", "expired", "data_required"), ("standard", "unsuitable", "not_suitable"),
])
def test_e_step4_a_request_is_taken_up_and_quoted_only_with_a_usable_assessment(desk, offer, status, reason):
    signal = desk.signal("S07", offer_code=offer)
    desk.feed.items[signal.customer_id] = (DataItem("suitability_assessment", "確認投資屬性", status),)
    row, = desk.generate("S07")
    assert row["reason"] == "assigned"  # The customer asked, so someone answers.
    case = desk.case(row["opportunity_id"])
    assert case["offer_blockers"] == [reason, "target_assessment_required"] and case["data_items"][0]["status"] == status
    assert "request_assessment" in case["allowed_actions"] and "recommend" not in case["allowed_actions"]
    desk.refused(reason, row["opportunity_id"], "recommend")
    desk.act(row["opportunity_id"], "request_assessment")
    del desk.feed.items[signal.customer_id]  # The customer completed it and it is valid.
    assert desk.act(row["opportunity_id"], "recommend").data["recommended_at"]


@pytest.mark.parametrize("source, offer", [("S03", "standard"), ("S04", "guided"), ("S07", "standard"), ("S07", "guided")])
def test_a_member_is_assessed_for_the_offered_service_before_its_quote(desk, source, offer):
    signal = desk.signal(source, offer_code=offer)
    items = (DataItem("suitability_assessment", "確認投資屬性", "valid"),
             DataItem("target_service_assessment", "確認目標服務", "missing", required=False))
    desk.feed.items[signal.customer_id] = items
    row, = desk.generate(source)
    assert row["reason"] == "assigned"  # The assessment follows a confirmed need. It does not hold the assignment.
    desk.contact(row["opportunity_id"])
    assert desk.case(row["opportunity_id"])["offer_blockers"] == ["target_assessment_required"]
    desk.refused("target_assessment_required", row["opportunity_id"], "recommend")
    desk.feed.items[signal.customer_id] = items[:1]  # A source that says nothing about it is not an answer.
    desk.refused("target_assessment_required", row["opportunity_id"], "recommend")
    desk.act(row["opportunity_id"], "request_assessment")
    desk.feed.items[signal.customer_id] = (items[0], replace(items[1], status="valid"))
    assert desk.act(row["opportunity_id"], "recommend").data["recommended_at"]


def test_e_step4_a_first_subscription_is_assessed_in_its_own_application(desk):
    signal = desk.signal("S07")
    desk.feed.items[signal.customer_id] = (DataItem("suitability_assessment", "確認投資屬性", "missing"),)
    row, = desk.generate("S07")
    assert desk.case(row["opportunity_id"])["data_items"] == []
    assert desk.act(row["opportunity_id"], "recommend").data["recommended_at"]


# ---- UC-11-D -----------------------------------------------------------------


def test_d_e01_a_contradicted_end_date_pauses_until_the_contract_agrees(desk):
    contract, entitlement = new_id(), new_id()
    desk.feed.renewals[contract] = RenewalFacts(NOW + timedelta(days=365), "manual")
    signal = desk.signal("S05", current_contract_id=contract, current_entitlement_id=entitlement, service_ends_at=NOW + timedelta(days=20))
    row, = desk.generate("S05")
    assert (row["reason"], row["handler"], row["opportunity_id"]) == ("contract_dates_conflict", "contract_operations", None)
    assert row["renewal"]["ends_at"] == wire_time(NOW + timedelta(days=365))
    desk.feed.renewals[contract] = RenewalFacts(signal.service_ends_at, "manual")
    fixed, = desk.generate("S05")
    assert (fixed["signal_id"], fixed["reason"]) == (signal.id, "assigned")


def test_d_e01_a_correction_stays_on_the_case_it_changes(desk):
    signal, opportunity = desk.opened("S05")
    real = NOW + timedelta(days=365)
    desk.feed.renewals[signal.current_contract_id] = RenewalFacts(real, "manual")
    assert desk.case(opportunity)["outreach_exclusion"] == "contract_dates_conflict"
    desk.refused("contract_dates_conflict", opportunity, "record_outcome", outcome="unreachable", next_step="再撥")
    corrected = desk.signal("S05", signal.customer_id, current_contract_id=signal.current_contract_id,
                            current_entitlement_id=signal.current_entitlement_id, service_ends_at=real)
    row, = desk.generate("S05")
    assert (row["reason"], row["linked_opportunity_id"]) == ("outside_renewal_window", opportunity)
    case = desk.case(opportunity)
    change, = case["date_corrections"]
    assert (change["signal_id"], change["before"], change["after"], change["reason"]) == (
        corrected.id, wire_time(signal.service_ends_at), wire_time(real), "outside_renewal_window")
    assert case["outreach_exclusion"] == "outside_renewal_window"
    closed = desk.act(opportunity, "reclassify", actor=desk.actors.supervisor(), classification="source_corrected",
                      reason="契約到期日更正").data
    assert closed["reclassified"]["service_case_id"] is None and not desk.feed.opened


@pytest.mark.parametrize("limit", ["no_consent", "complaint", "unreadable_contract"])
def test_d_e01_a_date_the_contract_does_not_confirm_never_corrects_the_case(desk, limit):
    signal, opportunity = desk.opened("S05")
    before = desk.case(opportunity)
    changes = {"consent_granted": False, "consent_evidence_id": None} if limit == "no_consent" else {}
    if limit == "complaint":
        desk.complaint(signal.customer_id)
    if limit == "unreadable_contract":
        desk.feed.renewals[signal.current_contract_id] = None
    desk.signal("S05", signal.customer_id, current_contract_id=signal.current_contract_id,
                current_entitlement_id=signal.current_entitlement_id, service_ends_at=NOW + timedelta(days=300), **changes)
    row, = desk.generate("S05")
    if limit != "unreadable_contract":
        # Sales may not call, and contract operations still has to settle the date.
        assert (row["reason"], row["handler"], row["waiting"]) == ("contract_dates_conflict", "contract_operations", True)
    case = desk.case(opportunity)
    assert case["date_corrections"] == [] and case["outreach_exclusion"] != "contract_dates_conflict"
    assert case["opportunity"]["version"] == before["opportunity"]["version"]


def contracted(desk, signal):
    """The same contract as M10 learned it from contract.effective."""
    desk.service.repository.atomic(lambda state: desk.service.record_contract_effective(
        state, desk.actors.tenant_id, signal.current_contract_id, signal.customer_id, NOW - timedelta(days=330), signal.service_ends_at))


def test_d_e02_a_declined_renewal_is_not_offered_again_this_period(desk):
    signal, opportunity = desk.opened("S05", service_ends_at=NOW + timedelta(days=40))
    contracted(desk, signal)
    desk.act(opportunity, "close_failed", outcome="declined")
    for days in (11, 20, 39):
        desk.now = NOW + timedelta(days=days)
        desk.service.sweep_worklists(desk.actors.tenant_id)
    assert not desk.todos(signal.customer_id)
    # The next period, and a contract nobody has asked about yet, still get their reminder.
    renewed = replace(signal, service_ends_at=signal.service_ends_at + timedelta(days=365))
    contracted(desk, renewed)
    desk.now = renewed.service_ends_at - timedelta(days=10)
    desk.service.sweep_worklists(desk.actors.tenant_id)
    todo, = desk.todos(signal.customer_id)
    assert (todo["action_type"], todo["state"]) == ("renewal_offer", "open")


def test_d_n01_an_open_renewal_case_replaces_the_unowned_reminder(desk):
    signal = desk.signal("S05", service_ends_at=NOW + timedelta(days=20))
    contracted(desk, signal)
    desk.service.sweep_worklists(desk.actors.tenant_id)
    assert [row["state"] for row in desk.todos(signal.customer_id)] == ["open"]
    desk.generate("S05")
    desk.service.sweep_worklists(desk.actors.tenant_id)
    assert [row["state"] for row in desk.todos(signal.customer_id)] == ["completed"]


def again(desk, signal, **changes):
    """Another S05 event for the same contract."""
    same = {name: getattr(signal, name) for name in ("current_contract_id", "current_entitlement_id", "service_ends_at")}
    event = desk.signal("S05", signal.customer_id, **{**same, **changes})
    row, = [row for row in desk.generate("S05") if row["signal_id"] == event.id]
    return row


def settle(desk, opportunity, outcome):
    if outcome == "converted":  # The approved claim itself is covered by test_crm_uat.py.
        desk.service.repository.atomic(lambda state: vars(state.opportunities[desk.actors.tenant_id, opportunity]).update(
            status="converted", converted_at=desk.now))
    else:
        desk.act(opportunity, "close_failed", outcome=outcome, **({"withdrawn_at": wire_time(desk.now)} if outcome == "withdrawn" else {}))


@pytest.mark.parametrize("outcome, reason", [
    ("declined", "renewal_period_closed"), ("unsuitable", "renewal_period_closed"), ("no_new_service_need", "renewal_period_closed"),
    ("withdrawn", "renewal_period_closed"), ("application_failed", "renewal_period_closed"), ("converted", "already_renewed")])
def test_d_step1_a_settled_period_opens_no_second_case(desk, outcome, reason):
    signal, opportunity = desk.opened("S05")
    settle(desk, opportunity, outcome)
    before = desk.state
    desk.now += timedelta(days=1)
    row = again(desk, signal)
    assert (row["reason"], row["waiting"], row["handler"], row["opportunity_id"]) == (reason, False, None, None)
    assert row["linked_opportunity_id"] == opportunity and row["prior_opportunity"]["outcome"] == outcome
    assert desk.state.opportunities == before.opportunities  # Neither reopened nor given a new version.
    assert {item["signal_id"] for item in desk.case(opportunity)["sources"]} == {signal.id, row["signal_id"]}


def test_d_step1_a_refusal_during_the_payment_lookup_still_counts(desk):
    signal, opportunity = desk.opened("S05")
    known = desk.feed.renewals[signal.current_contract_id]
    desk.feed.renewals[signal.current_contract_id] = replace(known, payment="unknown", payment_id=new_id())
    waiting = again(desk, signal)
    assert (waiting["reason"], waiting["waiting"]) == ("payment_result_unknown", True)
    desk.act(opportunity, "close_failed", outcome="declined")
    desk.feed.renewals[signal.current_contract_id] = replace(known, payment="settled")
    row, = desk.generate("S05")
    assert (row["signal_id"], row["reason"], row["linked_opportunity_id"]) == (waiting["signal_id"], "paid_pending_activation", opportunity)
    assert "renewal_period_closed" in [check["reason"] for check in row["checks"]]
    assert row["handler"] == "contract_operations" and row["waiting"]
    assert len(desk.state.opportunities) == 1


@pytest.mark.parametrize("kind", ["dissatisfaction", "cancellation"])
@pytest.mark.parametrize("mode", ["manual", "automatic"])
def test_d_step1_a_complaint_after_the_refusal_goes_to_service(desk, kind, mode):
    signal, opportunity = desk.opened("S05")
    desk.act(opportunity, "close_failed", outcome="declined")
    desk.feed.renewals[signal.current_contract_id] = replace(desk.feed.renewals[signal.current_contract_id], mode=mode)
    desk.now += timedelta(days=1)
    said = DemandEvidence(new_id(), kind, "合成客戶表示", desk.now)
    row = again(desk, signal, demand=said)
    assert (row["reason"], row["handler"], row["linked_opportunity_id"]) == ("renewal_closed_service_issue", "service", opportunity)
    # One said before the refusal was part of that answer.
    earlier = again(desk, signal, demand=replace(said, id=new_id(), recorded_at=NOW - timedelta(hours=1)))
    assert (earlier["reason"], earlier["handler"]) == ("renewal_period_closed", None)
    assert len(desk.state.opportunities) == 1


def test_d_step1_only_the_customers_own_later_request_starts_a_new_cycle(desk):
    signal, opportunity = desk.opened("S05")
    desk.now += timedelta(hours=1)
    desk.act(opportunity, "close_failed", outcome="declined")
    said = DemandEvidence(new_id(), "request", "合成客戶改變主意，想續約", NOW)
    assert again(desk, signal, demand=said)["reason"] == "renewal_period_closed"  # Said before the refusal.
    desk.now += timedelta(days=1)
    row = again(desk, signal, demand=replace(said, id=new_id(), recorded_at=desk.now))
    assert (row["reason"], row["prior_opportunity"]["opportunity_id"]) == ("assigned", opportunity)
    # The new cycle now holds the period, and once it is renewed nothing reopens it.
    assert again(desk, signal)["linked_opportunity_id"] == row["opportunity_id"]
    settle(desk, row["opportunity_id"], "converted")
    desk.now += timedelta(days=1)
    last = again(desk, signal, demand=replace(said, id=new_id(), recorded_at=desk.now))
    assert (last["reason"], last["linked_opportunity_id"]) == ("already_renewed", row["opportunity_id"])


@pytest.mark.parametrize("classification", ["service_request", "source_corrected"])
def test_d_step1_a_misfiled_case_leaves_the_period_unanswered(desk, classification):
    said = DemandEvidence(new_id(), "dissatisfaction", "合成客戶表示不滿", NOW)
    signal, opportunity = desk.opened("S05", demand=said)
    desk.act(opportunity, "reclassify", actor=desk.actors.supervisor(), classification=classification, reason="合成更正")
    desk.now += timedelta(days=1)
    known = desk.feed.renewals[signal.current_contract_id]
    desk.feed.renewals[signal.current_contract_id] = replace(known, mode="automatic")
    repeated = again(desk, signal, demand=said)
    # Service has the remark already. A case that rested on wrong data answered nobody.
    assert repeated["reason"] == ("automatic_renewal" if classification == "service_request" else "assigned")
    if classification == "service_request":
        desk.feed.renewals[signal.current_contract_id] = known
        row = again(desk, signal)
        assert (row["reason"], row["prior_opportunity"]["outcome"]) == ("assigned", "misclassified")


def test_d_step1_a_corrected_date_is_the_same_period_and_the_next_one_is_not(desk):
    signal, opportunity = desk.opened("S05")
    desk.act(opportunity, "close_failed", outcome="declined")
    desk.now += timedelta(days=1)
    moved = signal.service_ends_at + timedelta(days=5)
    desk.feed.renewals[signal.current_contract_id] = RenewalFacts(moved, "manual")
    row = again(desk, signal, service_ends_at=moved)
    assert (row["reason"], row["linked_opportunity_id"]) == ("renewal_period_closed", opportunity)
    following = signal.service_ends_at + timedelta(days=365)
    desk.now = following - timedelta(days=20)
    desk.feed.renewals[signal.current_contract_id] = RenewalFacts(following, "manual")
    row = again(desk, signal, service_ends_at=following)
    assert (row["reason"], row["prior_opportunity"]["opportunity_id"]) == ("assigned", opportunity)


def test_d_step1_an_open_case_for_the_service_takes_the_event_before_the_finished_one(desk):
    signal, opportunity = desk.opened("S05")
    desk.act(opportunity, "close_failed", outcome="declined")
    asked = desk.signal("S07", signal.customer_id, occurred_at=desk.now + timedelta(hours=1))
    desk.now += timedelta(days=1)
    current = next(row for row in desk.generate("S07") if row["signal_id"] == asked.id)
    assert current["reason"] == "assigned"
    row = again(desk, signal)
    assert (row["reason"], row["linked_opportunity_id"]) == ("duplicate_open_opportunity", current["opportunity_id"])
    assert row["prior_opportunity"]["opportunity_id"] == opportunity and len(desk.state.opportunities) == 2


def test_d_step1_refusing_one_service_leaves_the_others_of_the_contract(desk):
    signal, opportunity = desk.opened("S05")
    desk.act(opportunity, "close_failed", outcome="declined")
    row = again(desk, signal, offer_code="online", current_service="online", current_entitlement_id=new_id())
    assert (row["reason"], row["prior_opportunity"]) == ("assigned", None)


def test_d_step1_a_contract_already_renewed_opens_nothing_and_needs_no_offer(desk):
    signal, opportunity = desk.opened("S05")
    known = desk.feed.renewals[signal.current_contract_id]
    successor = new_id()
    desk.feed.renewals[signal.current_contract_id] = replace(known, successor_contract_id=successor)
    case = desk.case(opportunity)
    assert case["renewal"]["successor_contract_id"] == successor
    assert case["assessment_blockers"] == ["already_renewed", "need_confirmation_required"]
    desk.refused("already_renewed", opportunity, "record_outcome", outcome="contacted", next_step="確認")
    desk.refused("already_renewed", opportunity, "recommend")
    # Nobody had opened a case for this one.
    fresh = desk.signal("S05", service_ends_at=NOW + timedelta(days=20))
    contracted(desk, fresh)
    desk.feed.renewals[fresh.current_contract_id] = RenewalFacts(fresh.service_ends_at, "manual", successor_contract_id=successor)
    row, = desk.generate("S05")
    assert (row["reason"], row["handler"], row["opportunity_id"], row["linked_opportunity_id"]) == ("already_renewed", None, None, None)
    desk.service.sweep_worklists(desk.actors.tenant_id)
    assert not desk.todos(fresh.customer_id)
    unhappy = again(desk, fresh, demand=DemandEvidence(new_id(), "dissatisfaction", "合成客戶表示不滿", desk.now))
    assert (unhappy["reason"], unhappy["handler"]) == ("renewal_closed_service_issue", "service")


def test_d_e01_a_corrected_event_stays_on_its_case_when_it_is_evaluated_again(desk):
    signal, opportunity = desk.opened("S05")
    real = NOW + timedelta(days=35)
    known = RenewalFacts(real, "manual", "unknown", new_id())
    desk.feed.renewals[signal.current_contract_id] = known
    first = again(desk, signal, service_ends_at=real)
    joined = desk.case(opportunity)
    assert (first["reason"], first["linked_opportunity_id"], len(joined["sources"])) == ("payment_result_unknown", opportunity, 2)
    desk.feed.renewals[signal.current_contract_id] = replace(known, payment="failed")
    row, = desk.generate("S05")
    assert (row["signal_id"], row["reason"], row["linked_opportunity_id"]) == (first["signal_id"], "payment_obstacle", opportunity)
    kept = desk.case(opportunity)
    assert len(kept["sources"]) == 2 and len(kept["date_corrections"]) == 1
    assert kept["opportunity"]["version"] == joined["opportunity"]["version"]  # It was already there.


# ---- UC-11-E -----------------------------------------------------------------


def test_e_e02_a_supervisor_who_owns_the_case_cannot_reclassify_it(desk):
    _, opportunity = desk.opened("S07")
    both = replace(desk.actors.sales(), roles=frozenset({"sales", "sales_supervisor"}))
    assert "reclassify" not in desk.case(opportunity, both)["allowed_actions"]
    body = {"classification": "source_corrected", "reason": "合成更正"}
    desk.refused("forbidden", opportunity, "reclassify", ForbiddenError, actor=both, **body)
    assert desk.act(opportunity, "reclassify", actor=desk.actors.supervisor(), **body).data["reclassified"]


def test_e_e01_a_right_already_held_goes_to_service(desk):
    signal = desk.signal("S07")
    entitlement = new_id()
    desk.feed.held[signal.customer_id, "STANDARD_ADVISORY"] = entitlement
    row, = desk.generate("S07")
    assert (row["reason"], row["handler"], row["existing_entitlement_id"]) == ("already_entitled", "service", entitlement)
    desk.signal("S07", signal.customer_id, offer_code="guided")
    assert desk.generate("S07")[0]["reason"] == "assigned"  # A different service is a real request.
    desk.feed.held.clear()
    desk.signal("S07", signal.customer_id)
    assert desk.generate("S07")[0]["reason"] == "assigned"


def test_e_e02_only_a_supervisor_reclassifies_and_the_source_stays(desk):
    signal, opportunity = desk.opened("S07")
    follow_up(desk, opportunity)
    body = {"classification": "service_request", "reason": "客戶問的是登入問題"}
    desk.refused("forbidden", opportunity, "reclassify", ForbiddenError, **body)
    supervisor = desk.actors.supervisor()
    assert desk.case(opportunity, supervisor)["allowed_actions"] == ["reclassify"]
    desk.feed.down = True
    desk.refused("dependency_unavailable", opportunity, "reclassify", DependencyUnavailableError, actor=supervisor, **body)
    desk.feed.down = False
    moved = desk.act(opportunity, "reclassify", actor=supervisor, version=2, key="reclassify-once", **body)
    again = desk.act(opportunity, "reclassify", actor=supervisor, version=2, key="reclassify-once", **body)
    assert again.idempotency_replayed and again.data == moved.data and len(desk.feed.opened) == 1
    record = moved.data["reclassified"]
    assert (record["actor_id"], record["reason"], record["service_case_id"]) == (
        supervisor.actor_id, "客戶問的是登入問題", desk.feed.opened[opportunity])
    assert [row["state"] for row in desk.todos(signal.customer_id)] == ["completed"]
    desk.refused("opportunity_terminal", opportunity, "reclassify", actor=supervisor, **body)
    desk.now += timedelta(days=8)
    view = desk.service.list_source(supervisor, "S07", correlation_id=new_id()).data
    assert view["decisions"][0]["signal_id"] == signal.id
    cohort, = desk.service.source_cohorts(supervisor, "S07", correlation_id=new_id()).data["cohorts"]
    assert (cohort["assigned"], cohort["denominator"], cohort["immature"], cohort["misclassified"]) == (1, 0, 0, 1)


def test_e_e03_a_withdrawal_ends_only_that_request_and_keeps_its_time(desk):
    signal, opportunity = desk.opened("S07")
    follow_up(desk, opportunity)
    desk.signal("S07", signal.customer_id, offer_code="guided")
    other = desk.generate("S07")[0]["opportunity_id"]
    follow_up(desk, other)
    asked = NOW - timedelta(minutes=5)
    desk.refused("validation_failed", opportunity, "close_failed", ValidationError, outcome="withdrawn")
    desk.refused("validation_failed", opportunity, "close_failed", ValidationError, outcome="declined", withdrawn_at=wire_time(asked))
    closed = desk.act(opportunity, "close_failed", outcome="withdrawn", withdrawn_at=wire_time(asked)).data
    assert (closed["withdrawn_at"], closed["opportunity"]["state"]) == (wire_time(asked), "lost")
    desk.refused("opportunity_terminal", opportunity, "close_failed", outcome="withdrawn", withdrawn_at=wire_time(NOW))
    assert desk.case(opportunity)["withdrawn_at"] == wire_time(asked)
    assert {row["opportunity_id"]: row["state"] for row in desk.todos(signal.customer_id)} == {opportunity: "completed", other: "open"}
    with pytest.raises(ConflictError):
        manual(desk, signal.customer_id, service="STANDARD_ADVISORY")


# ---- UC-11-F -----------------------------------------------------------------


@pytest.mark.parametrize("facts, demand, reason", [
    (("automatic", "none"), None, "automatic_renewal"),
    (("automatic", "settled"), None, "automatic_renewal"),
    (("automatic", "unknown"), None, "payment_result_unknown"),
    (("automatic", "failed"), None, "payment_obstacle"),
    (("automatic", "none"), "cancellation", "assigned"),
    (("automatic", "none"), "dissatisfaction", "assigned"),
    (("manual", "unknown"), None, "payment_result_unknown"),
    (("manual", "none"), None, "assigned"),
])
def test_f_only_a_renewal_that_needs_a_person_reaches_sales(desk, facts, demand, reason):
    contract, ends = new_id(), NOW + timedelta(days=20)
    desk.feed.renewals[contract] = RenewalFacts(ends, *facts)
    signal = desk.signal("S05", current_contract_id=contract, service_ends_at=ends,
                         demand=DemandEvidence(new_id(), demand, "合成客戶表示", NOW) if demand else None)
    contracted(desk, signal)
    row, = desk.generate("S05")
    assert row["reason"] == reason and row["renewal"]["payment"] == facts[1]
    assert row["handler"] == ("finance" if reason.startswith("payment") else None)
    if facts[0] == "automatic":
        desk.service.sweep_worklists(desk.actors.tenant_id)
        assert not desk.todos(signal.customer_id)


@pytest.mark.parametrize("payment, reason", [("unknown", "payment_result_unknown"), ("failed", "payment_obstacle")])
@pytest.mark.parametrize("limit", ["no_consent", "complaint"])
def test_f_e01_finance_gets_the_payment_even_when_sales_may_not_call(desk, payment, reason, limit):
    contract, ends = new_id(), NOW + timedelta(days=20)
    changes = {"consent_granted": False, "consent_evidence_id": None} if limit == "no_consent" else {}
    desk.feed.renewals[contract] = RenewalFacts(ends, "automatic", payment, new_id())
    signal = desk.signal("S05", current_contract_id=contract, service_ends_at=ends, **changes)
    if limit == "complaint":
        desk.complaint(signal.customer_id)
    row, = desk.generate("S05")
    assert (row["reason"], row["handler"], row["waiting"]) == (reason, "finance", True)
    assert row["renewal"]["payment_id"] and not desk.state.opportunities
    # Every other failed condition stays readable, and it decides once the payment is settled.
    blocked = "contact_consent_required" if limit == "no_consent" else "service_restricted"
    assert blocked in [check["reason"] for check in row["checks"]]
    desk.feed.renewals[contract] = replace(desk.feed.renewals[contract], payment="settled")
    again, = desk.generate("S05")
    assert (again["signal_id"], again["reason"], again["opportunity_id"]) == (signal.id, blocked, None)
    assert [item["reason"] for item in again["history"]] == [reason]


def test_f_e01_an_unknown_payment_pauses_the_open_case_and_returns_to_it(desk):
    signal, opportunity = desk.opened("S05")
    desk.contact(opportunity)
    known = desk.feed.renewals[signal.current_contract_id]
    desk.feed.renewals[signal.current_contract_id] = replace(known, payment="unknown", payment_id=new_id())
    paused = desk.case(opportunity)
    assert paused["outreach_exclusion"] == "payment_result_unknown" and paused["renewal"]["payment_id"]
    desk.refused("payment_result_unknown", opportunity, "recommend")
    desk.feed.renewals[signal.current_contract_id] = known
    assert desk.act(opportunity, "recommend").data["recommended_at"]


def test_f_e02_a_failed_payment_promises_neither_a_retry_nor_a_grace_period(desk):
    customer = new_id()
    desk.service.repository.atomic(lambda state: desk.service.record_payment_failed(
        state, desk.actors.tenant_id, new_id(), customer, "payment_not_authorized", desk.now))
    todo, = desk.todos(customer)
    assert (todo["action_type"], todo["reason_codes"]) == ("resolve_issue", ["payment_not_authorized", "payment_policy_pending"])


# ---- S11.3 -------------------------------------------------------------------


def test_rule_needs_a_trial_a_passed_sample_and_another_supervisor(desk, actors):
    signals = [desk.signal("S01") for _ in range(2)]
    checker = replace(actors.supervisor(), actor_id=new_id())
    effective = wire_time(NOW + timedelta(days=1))
    draft = desk.rule("S01", "draft", version=1, settings=SETTINGS, effective_from=effective)
    assert draft["undecided_parameters"] == [] and not desk.state.opportunities
    with pytest.raises(ConflictError) as early:
        desk.rule("S01", "submit", version=1, note="抽樣", sample=[{"signal_id": signals[0].id, "finding": "valid"}])
    assert early.value.code == "simulation_required"
    trial = desk.rule("S01", "simulate", version=1)
    assert {row["signal_id"] for row in trial["simulation"]["candidates"]} == {row.id for row in signals}
    assert not desk.state.opportunities and not desk.state.work_items
    with pytest.raises(ConflictError) as unsampled:
        desk.rule("S01", "approve", version=2, actor=checker)
    assert unsampled.value.code == "sample_review_required"
    with pytest.raises(ValidationError):
        desk.rule("S01", "submit", version=2, note="抽樣", sample=[{"signal_id": new_id(), "finding": "valid"}])
    failed = desk.rule("S01", "submit", version=2, note="人工核對兩筆", sample=[
        {"signal_id": signals[0].id, "finding": "misjudged", "reason": "客戶只索取簡章"}, {"signal_id": signals[1].id, "finding": "valid"}])
    assert failed["status"] == "sample_failed"
    assert (failed["sample_review"]["rows"][0]["customer_id"], failed["sample_review"]["rows"][0]["reason"]) == (
        signals[0].customer_id, "客戶只索取簡章")
    with pytest.raises(ConflictError):
        desk.rule("S01", "approve", version=3, actor=checker)
    with pytest.raises(ForbiddenError):
        desk.rule("S01", "revise", version=3, actor=checker, settings=SETTINGS, effective_from=effective)
    revised = desk.rule("S01", "revise", version=3, settings=SETTINGS, effective_from=effective)
    assert (revised["status"], revised["simulation"], revised["sample_review"]) == ("draft", None, None)
    desk.rule("S01", "simulate", version=4)
    desk.rule("S01", "submit", version=5, note="重新核對", sample=[{"signal_id": signals[0].id, "finding": "valid"}])
    with pytest.raises(ForbiddenError):
        desk.rule("S01", "approve", version=6)
    assert desk.rule("S01", "approve", version=6, actor=checker)["status"] == "approved"
    view = desk.service.list_source(actors.supervisor(), "S01", correlation_id=new_id()).data
    assert view["active_rule"] == 1  # Not yet in effect.


def test_undecided_parameters_can_be_tried_out_but_never_dispatch(desk, actors, monkeypatch):
    signal = desk.signal("S01")
    undecided = {key: value for key, value in SETTINGS.items() if key != "contact_cooldown_days"}
    desk.rule("S01", "draft", version=1, settings=undecided, effective_from=wire_time(NOW + timedelta(days=1)))
    trial = desk.rule("S01", "simulate", version=1)
    assert trial["undecided_parameters"] == ["contact_cooldown_days"] and trial["simulation"]["sample"] == 1
    desk.rule("S01", "submit", version=2, note="抽樣", sample=[{"signal_id": signal.id, "finding": "valid"}])
    with pytest.raises(ConflictError) as refused:
        desk.rule("S01", "approve", version=3, actor=replace(actors.supervisor(), actor_id=new_id()))
    assert refused.value.code == "policy_parameters_pending"
    # The same holds when the configured first version carries an undecided value.
    initial = desk.feed.initial_rule
    monkeypatch.setattr(desk.feed, "initial_rule", lambda tenant, source: replace(
        initial(tenant, source), settings=replace(initial(tenant, source).settings, observation_window_days=None)))
    desk.service.repository.atomic(lambda state: state.source_rules.pop((actors.tenant_id, "S01", 1)))
    view = desk.service.list_source(actors.supervisor(), "S01", correlation_id=new_id()).data
    assert (view["assignable"], view["blockers"], len(view["preview"])) == (False, ["policy_parameters_pending"], 1)
    with pytest.raises(ConflictError):
        desk.generate("S01")
    assert not desk.state.opportunities


def test_an_event_of_an_undecided_version_ends_there_after_a_later_approval(desk, actors, monkeypatch):
    initial = desk.feed.initial_rule
    monkeypatch.setattr(desk.feed, "initial_rule", lambda tenant, source: replace(
        initial(tenant, source), settings=replace(initial(tenant, source).settings, observation_window_days=None)))
    early, unfit = desk.signal("S01"), desk.signal("S01", consent_granted=False, consent_evidence_id=None)
    effective = NOW + timedelta(days=1)
    desk.rule("S01", "draft", version=1, settings=SETTINGS, effective_from=wire_time(effective))
    desk.rule("S01", "simulate", version=1)
    desk.rule("S01", "submit", version=2, note="抽樣", sample=[{"signal_id": early.id, "finding": "valid"}])
    desk.rule("S01", "approve", version=3, actor=replace(actors.supervisor(), actor_id=new_id()))
    desk.now = effective + timedelta(days=1)
    late = desk.signal("S01")
    view = desk.service.list_source(actors.supervisor(), "S01", correlation_id=new_id()).data
    expected = {early.id: (1, "rule_version_undecided"), unfit.id: (1, "contact_consent_required")}
    assert view["assignable"] is True
    assert {row["signal_id"]: (row["rule_number"], row["reason"]) for row in view["preview"]} == {**expected, late.id: (2, "eligible")}
    rows = {row["signal_id"]: row for row in desk.generate("S01", number=2, version=4)}
    assert {key: (row["rule_number"], row["reason"]) for key, row in rows.items()} == {**expected, late.id: (2, "assigned")}
    held = rows[early.id]
    # Nobody can complete the old version any more, so the event waits for no one.
    assert (held["waiting"], held["handler"], held["opportunity_id"]) == (False, None, None)
    assert [row.customer_id for row in desk.state.opportunities.values()] == [late.customer_id]
    assert desk.generate("S01", number=2, version=4) == []
    # The way on is the customer's next event, which the approved version judges.
    returned = desk.signal("S01", early.customer_id)
    row, = desk.generate("S01", number=2, version=4)
    assert (row["signal_id"], row["rule_number"], row["reason"]) == (returned.id, 2, "assigned")


def test_a_field_without_approved_use_stops_the_trial_until_it_is_removed(desk, actors):
    desk.signal("S03")
    fields = ["contact_basis", "service_entitlement", "service_demand"]
    body = {"settings": SETTINGS, "effective_from": wire_time(NOW + timedelta(days=1))}
    with pytest.raises(ValidationError) as profit_only:
        desk.rule("S03", "draft", version=1, **body, data_fields=["contact_basis", "portfolio_profit"])
    assert profit_only.value.code == "required_field_missing"
    desk.rule("S03", "draft", version=1, **body, data_fields=[*fields, "portfolio_profit"])
    with pytest.raises(ConflictError) as refused:
        desk.rule("S03", "simulate", version=1)
    assert refused.value.code == "data_use_not_approved"
    denied = next(row for row in desk.service.list_source(actors.supervisor(), "S03", correlation_id=new_id()).data["data_uses"] if not row["approved"])
    assert denied["field"] == "portfolio_profit" and denied["reason"]
    desk.rule("S03", "revise", version=1, **body, data_fields=fields)
    assert desk.rule("S03", "simulate", version=2)["status"] == "simulated"
    desk.feed.uses = (DataUse("contact_basis", "marketing", False, "synthetic-2", "用途已撤回"),)
    with pytest.raises(ConflictError) as withdrawn:
        desk.generate("S03")
    assert withdrawn.value.code == "data_use_not_approved" and not desk.state.opportunities


def test_a_value_of_the_wrong_type_is_refused_and_changes_nothing(desk):
    signal, opportunity = desk.opened("S03")
    for value in (["phone"], {"phone": 1}, 1):
        desk.refused("validation_failed", opportunity, "record_outcome", error=ValidationError, outcome="contacted",
                     next_step="再聯絡", contacted_at=wire_time(NOW), channel=value)
        desk.refused("validation_failed", opportunity, "reclassify", error=ValidationError, actor=desk.actors.supervisor(),
                     classification=value, reason="更正")
    desk.rule("S03", "draft", version=1, settings=SETTINGS, effective_from=wire_time(NOW + timedelta(days=1)))
    desk.rule("S03", "simulate", version=1)
    before = desk.facts()
    for value in ([signal.id], {"id": signal.id}, 1):
        with pytest.raises(ValidationError):
            desk.rule("S03", "submit", version=2, note="抽樣", sample=[{"signal_id": value, "finding": "valid"}])
    assert desk.facts() == before


def test_waiting_history_and_case_facts_survive_a_restart(desk, evidence, actors, tmp_path):
    desk.service.repository = SqliteRepository(tmp_path / "crm.sqlite")
    desk.feed.readings["GUIDED_ADVISORY"] = Capacity("unknown")
    desk.signal("S04")
    desk.generate("S04")
    desk.service = SourceCrmService(SqliteRepository(tmp_path / "crm.sqlite"), evidence, source_inputs=desk.feed, clock=lambda: desk.now)
    desk.feed.rows.clear()  # The upstream feed has rotated. The stored event is evaluated again.
    desk.feed.readings.clear()
    row, = desk.generate("S04")
    assert row["reason"] == "assigned" and row["history"][0]["reason"] == "capacity_unknown"
    desk.contact(row["opportunity_id"])
    reopened = SourceCrmService(SqliteRepository(tmp_path / "crm.sqlite"), evidence, source_inputs=desk.feed, clock=lambda: desk.now)
    case = reopened.get_source_case(actors.sales(), row["opportunity_id"], correlation_id=new_id()).data
    assert case["need_confirmed"] is True and len(case["contacts"]) == 1
    assert OFFERS["guided"].service_code == case["offer"]["service_code"]


def test_d_step1_late_payment_closes_the_reminder_only_once(desk):
    signal = desk.signal("S05", service_ends_at=NOW + timedelta(days=5))
    contracted(desk, signal)
    tenant = desk.actors.tenant_id
    assert desk.service.sweep_worklists(tenant).created == 1
    desk.now = signal.service_ends_at + timedelta(hours=1)
    desk.feed.renewals[signal.current_contract_id] = RenewalFacts(
        signal.service_ends_at, "manual", "settled", new_id(), signal.current_contract_id)
    assert desk.service.sweep_worklists(tenant).updated == 1
    item, = desk.todos(signal.customer_id)
    assert item["state"] == "completed"
    assert desk.service.sweep_worklists(tenant).updated == 0
    assert desk.todos(signal.customer_id) == [item]


@pytest.mark.parametrize("change,reason", [
    ("failed", "payment_obstacle"), ("expiry", "outside_renewal_window"),
    ("automatic", "automatic_renewal"), ("inactive", "prior_service_inactive"),
])
def test_f_recheck_assigned_renewal_before_outreach(desk, change, reason):
    signal, opportunity = desk.opened("S05")
    desk.contact(opportunity)
    original = desk.feed.renewals[signal.current_contract_id]
    if change == "expiry":
        desk.now = signal.service_ends_at
    elif change == "inactive":
        desk.feed.current_service_active = lambda tenant, signal, at: False
    else:
        update = {"mode": change} if change == "automatic" else {"payment": change, "payment_id": new_id()}
        desk.feed.renewals[signal.current_contract_id] = replace(original, **update)
    assert desk.case(opportunity)["outreach_exclusion"] == reason
    desk.refused(reason, opportunity, "recommend")
    desk.refused(reason, opportunity, "record_outcome", outcome="contacted", next_step="確認")
    if change == "failed":
        desk.feed.renewals[signal.current_contract_id] = original
        assert desk.act(opportunity, "recommend").data["recommended_at"]


@pytest.mark.parametrize("change", ["failed", "unknown", "expiry", "terminated"])
def test_f_retire_unowned_reminder_once(desk, change):
    signal = desk.signal("S05", service_ends_at=NOW + timedelta(days=5))
    contracted(desk, signal)
    tenant = desk.actors.tenant_id
    assert desk.service.sweep_worklists(tenant).created == 1
    if change == "expiry":
        desk.now = signal.service_ends_at
    elif change == "terminated":
        desk.service.repository.atomic(lambda state: desk.service.record_contract_terminated(
            state, tenant, signal.current_contract_id, signal.customer_id, desk.now))
    else:
        desk.feed.renewals[signal.current_contract_id] = RenewalFacts(
            signal.service_ends_at, "manual", change, new_id())
    desk.service.sweep_worklists(tenant)
    item, = desk.todos(signal.customer_id)
    assert item["state"] == "completed"
    assert desk.service.sweep_worklists(tenant).updated == 0
    assert desk.todos(signal.customer_id) == [item]


def test_f_registered_termination_overrides_retention_and_manual_reminders(desk):
    signal = desk.signal("S05", service_ends_at=NOW + timedelta(days=14),
                         demand=DemandEvidence(new_id(), "cancellation", "合成取消要求", NOW))
    contracted(desk, signal)
    desk.feed.renewals[signal.current_contract_id] = RenewalFacts(
        signal.service_ends_at, "manual", termination_registered=True)
    desk.service.sweep_worklists(desk.actors.tenant_id)
    assert not desk.todos(signal.customer_id)
    row, = desk.generate("S05")
    assert (row["reason"], row["handler"]) == ("non_renewal_registered", "contract_operations")
    assert not desk.state.opportunities


def test_f_retention_requires_fresh_interest_before_an_offer(desk):
    signal = desk.signal("S05", demand=DemandEvidence(new_id(), "dissatisfaction", "合成服務不滿", NOW))
    desk.feed.renewals[signal.current_contract_id] = RenewalFacts(signal.service_ends_at, "automatic")
    decision, = desk.generate("S05")
    opportunity = decision["opportunity_id"]
    desk.refused("need_confirmation_required", opportunity, "recommend")
    desk.contact(opportunity)
    assert desk.act(opportunity, "recommend").data["recommended_at"]
    desk.feed.renewals[signal.current_contract_id] = RenewalFacts(
        signal.service_ends_at, "automatic", termination_registered=True)
    assert desk.case(opportunity)["outreach_exclusion"] == "non_renewal_registered"


def test_f_finance_hold_prevents_reconfirmation_after_complaint(desk):
    signal, opportunity = desk.opened("S05")
    complaint = desk.complaint(signal.customer_id)
    desk.now += timedelta(hours=1)
    desk.complaint(signal.customer_id, solved=True, case_id=complaint)
    desk.feed.renewals[signal.current_contract_id] = RenewalFacts(signal.service_ends_at, "manual", "unknown", new_id())
    assert desk.case(opportunity)["allowed_actions"] == ["close_failed"]
    desk.refused("payment_result_unknown", opportunity, "record_outcome", outcome="contacted", next_step="確認")


def test_h1_payment_hold_recovers_on_the_original_signal_and_open_case(desk):
    signal, opportunity = desk.opened("S05")
    contract = signal.current_contract_id
    paid = replace(desk.feed.renewals[contract], payment="settled", payment_id=new_id())
    desk.feed.renewals[contract] = paid
    row = again(desk, signal)
    assert row["reason"] == "paid_pending_activation" and row["waiting"]
    assert desk.case(opportunity)["outreach_exclusion"] == "paid_pending_activation"
    desk.now = paid.ends_at
    desk.feed.renewals[contract] = replace(paid, successor_contract_id=contract)
    resolved, = desk.generate("S05")
    assert (resolved["signal_id"], resolved["reason"], resolved["waiting"]) == (row["signal_id"], "already_renewed", False)
    assert desk.case(opportunity)["outreach_exclusion"] == "already_renewed"
    assert len(desk.state.opportunities) == 1 and not desk.generate("S05")


def test_g19_live_review_and_approval_still_reserve_effective_time(desk, actors):
    signal = desk.signal("S01")
    desk.rule("S01", "draft", version=1, settings=SETTINGS, effective_from=wire_time(NOW + timedelta(days=10)))
    desk.rule("S01", "simulate", version=1)
    desk.rule("S01", "submit", version=2, note="確認", sample=[{"signal_id": signal.id, "finding": "valid"}])
    for revision in (3, 4):
        before = desk.state.source_rules
        with pytest.raises(ValidationError):
            desk.rule("S01", "draft", version=revision, number=3, settings=SETTINGS,
                      effective_from=wire_time(NOW + timedelta(days=1)))
        assert desk.state.source_rules == before
        if revision == 3:
            desk.rule("S01", "approve", version=3, actor=replace(actors.supervisor(), actor_id=new_id()))


def _guarded(desk, actor, version, send):
    from modules.crm.domain import DomainError

    def stored():
        snapshot = desk.state
        return {k: v for k, v in vars(snapshot).items() if k not in {"audit_events"}}

    before = stored()
    key = new_id()
    for who, expected, error in ((desk.actors.marketing(), version, ForbiddenError),
                                 (actor, version + 1, StaleVersionError),
                                 (replace(actor, tenant_id=new_id()), version, DomainError)):
        with pytest.raises(error):
            send(who, expected, key)
        assert stored() == before
    result = send(actor, version, key)
    after = stored()
    replay = send(actor, version, key)
    assert replay.idempotency_replayed and replay.data == result.data
    assert after == stored() and before != after
    return result.data


def test_g01_g04_preview_capacity_and_remaining_queue(desk, actors):
    desk.service = desk.service.attribution_preview()
    people = (actors.sales_id, actors.sales_id_2)
    desk.feed.assignees = lambda tenant, at: people
    for i in range(6):
        desk.signal("S01", segment=str(i % 2))
    page = desk.service.list_source(actors.supervisor(), "S01", correlation_id=new_id()).data
    assert sum(row["proposed"] for row in page["workloads"]) == 6
    assert all(row["owner_id"] in people for row in page["preview"])
    assert not desk.state.source_decisions
    body = {"number": 1, "capacity": {people[0]: 1, people[1]: 2}}
    result = _guarded(desk, actors.supervisor(), 1, lambda actor, version, key:
                      desk.service.generate_source(actor, "S01", body, expected_version=version, key=key, correlation_id=new_id()))
    assert sorted(row["owner_id"] for row in result["decisions"]) == sorted([people[0], people[1], people[1]])
    assert len(result["pending_signal_ids"]) == 3
    assert {row["signal_id"] for row in desk.generate("S01")} == set(result["pending_signal_ids"])
    assert not desk.generate("S01") and len(desk.state.source_assignments) == 6


def _case_write(desk, identifier, actor, version, **body):
    return _guarded(desk, actor, version, lambda who, expected, key:
                    desk.service.change_source_case(who, identifier, body, expected_version=expected,
                                                    key=key, correlation_id=new_id()))


def test_g02_g05_transfer_and_correct_without_rewriting_history(desk, actors):
    desk.service = desk.service.attribution_preview()
    signal, case = desk.opened("S01")
    desk.feed.assignees = lambda tenant, at: (actors.sales_id, actors.sales_id_2)
    follow_up(desk, case)
    desk.now += timedelta(days=8)

    def batch():
        return desk.service.source_cohorts(actors.supervisor(), "S01", correlation_id=new_id()).data["cohorts"][0]

    original = batch()
    desk.refused("validation_failed", case, "transfer", ValidationError, actor=actors.supervisor(),
                 owner_id=actors.sales_id_2, reason=None)
    transfer = _case_write(desk, case, actors.supervisor(), 2, action="transfer", owner_id=actors.sales_id_2, reason="交接")
    assert transfer["original_owner_id"] == actors.sales_id
    assert transfer["opportunity"]["owner_id"] == actors.sales_id_2
    assert transfer["transfers"][0]["from"] == actors.sales_id
    assert batch() == original
    assert desk.todos(signal.customer_id)[0]["owner_id"] == actors.sales_id_2
    with pytest.raises(ForbiddenError):
        desk.case(case)
    assert desk.case(case, actors.sales_2())["original_owner_id"] == actors.sales_id
    corrected = _case_write(desk, case, actors.supervisor(), 3, action="reclassify",
                            classification="confirmed_duplicate", reason="同一筆申請重複匯入")
    assert corrected["reclassified"]["reason"] == "同一筆申請重複匯入"
    assert (batch()["original_denominator"], batch()["denominator"], batch()["assigned"]) == (1, 0, 1)


def test_g08_g09_missed_calls_and_unapproved_promise(desk, actors):
    public = desk.service
    desk.service = desk.service.attribution_preview()
    _, case = desk.opened("S01")
    for version in range(1, 4):
        row = _case_write(desk, case, actors.sales(), version, action="record_outcome",
                          outcome="unreachable", next_step="再聯絡")
    assert (row["contact_attempts"], row["attempt_limit"], row["attempt_cooldown_days"]) == (3, None, None)
    assert row["attempt_policy"] == "TBD" and row["outcome"] == "unreachable"
    asset = new_id()
    desk.evidence.register(actors.tenant_id, asset)
    body = {"activity_type": "meeting", "occurred_at": wire_time(desk.now), "activity_evidence_asset_id": asset,
            "customer_response_evidence_id": asset, "needs_summary": "超出報價的承諾", "next_action": "覆核",
            "next_action_due_at": wire_time(desk.now), "outcome": "proposal_requested", "promise_review": "compliance"}
    with pytest.raises(ValidationError):
        public.record_sales_activity(actors.sales(), case, body, expected_version=4, idempotency_key=new_id())
    result = _guarded(desk, actors.sales(), 4, lambda who, expected, key: desk.service.record_sales_activity(
        who, case, body, expected_version=expected, idempotency_key=key))
    assert result["review_role"] == "TBD" and result["review_state"] == "pending"
    assert not result["qualifies_for_attribution"] and result["renewed_consent_required"]
    desk.refused("promise_review_pending", case, "recommend")
    activity = public.get_source_case(actors.sales(), case, correlation_id=new_id()).data["activities"][0]
    assert {"promise_review", "review_state", "review_role", "renewed_consent_required"}.isdisjoint(activity)


def test_g17_g20_stop_preserves_the_batch_and_trial(desk, actors):
    public = desk.service
    desk.service = desk.service.attribution_preview()
    desk.signal("S01")
    desk.generate("S01")
    before = desk.state.source_assignments

    def change(number, version, **fields):
        return _guarded(desk, actors.supervisor(), version, lambda who, expected, key:
                        desk.service.change_source_rule(who, "S01", {"number": number, **fields},
                                                        expected_version=expected, key=key, correlation_id=new_id()))

    assert change(1, 1, action="stop", reason="誤派")["stop"]["actor_id"] == actors.supervisor_id
    desk.signal("S01", signals=1)
    with pytest.raises(ConflictError, match="stopped"):
        desk.generate("S01", version=2)
    assert before == desk.state.source_assignments
    draft = change(2, 2, action="draft", settings={**SETTINGS, "minimum_signals": 2},
                   effective_from=wire_time(desk.now + timedelta(days=1)), hypothesis="減少誤派")
    assert draft["hypothesis"] == "減少誤派"
    trial = change(2, 1, action="simulate")
    assert trial["simulation"]["examples"]
    page = public.list_source(actors.supervisor(), "S01", correlation_id=new_id()).data
    assert "workloads" not in page and not page["assignable"]
    assert all({"hypothesis", "stop"}.isdisjoint(rule) for rule in page["rules"])
    assert all("examples" not in (rule["simulation"] or {}) for rule in page["rules"])
    assert before == desk.state.source_assignments


def test_g24_open_complaint_restricts_manual_sales(desk, actors):
    signal, _ = desk.opened("S01")
    case = new_id()
    desk.service.repository.atomic(lambda state: desk.service.record_support_case_opened(
        state, actors.tenant_id, case, signal.customer_id, "complaint", "high", desk.now, new_id()))
    before = desk.facts()
    with pytest.raises(ConflictError, match="restricted"):
        manual(desk, signal.customer_id, service="other")
    assert before == desk.facts()
    desk.complaint(signal.customer_id, solved=True, case_id=case)
    assert manual(desk, signal.customer_id, service="other").status == 201


def test_g24_existing_manual_case_cannot_contact_during_complaint(desk, actors):
    customer = desk.opened("S01")[0].customer_id
    opportunity = manual(desk, customer, service="other").data["id"]
    case, asset, key = new_id(), new_id(), new_id()
    desk.evidence.register(actors.tenant_id, asset)
    desk.service.repository.atomic(lambda state: desk.service.record_support_case_opened(
        state, actors.tenant_id, case, customer, "complaint", "high", desk.now, new_id()))

    def contact():
        return desk.service.record_sales_activity(actors.sales(), opportunity, {
            "activity_type": "completed_call", "occurred_at": wire_time(desk.now), "activity_evidence_asset_id": asset,
            "needs_summary": "合成需求", "next_action": "再聯絡", "next_action_due_at": wire_time(desk.now),
            "outcome": "contacted"}, expected_version=1, idempotency_key=key)

    before = desk.facts()
    with pytest.raises(ConflictError, match="restricted"):
        contact()
    assert before == desk.facts() and not desk.state.activities
    desk.complaint(customer, solved=True, case_id=case)
    assert contact().status == 201 and contact().idempotency_replayed
    assert len(desk.state.activities) == 1


def test_g26_current_receipt_is_tenant_bound_and_create_replays(desk, actors):
    desk.service = desk.service.attribution_preview()
    customer = desk.signal("S01").customer_id
    assignment, entry, key = new_id(), new_id(), new_id()
    desk.service.repository.atomic(lambda state: desk.service.record_ownership_assignment_changed(
        state, actors.tenant_id, customer, actors.sales_id, "active", desk.now,
        assignment_id=assignment, effective_at=desk.now))
    desk.feed.current_claim = lambda tenant, client, at: (
        (actors.sales_id, assignment, entry) if (tenant, client) == (actors.tenant_id, customer) else None)

    def create(actor):
        return desk.service.create_opportunity(actor, {
            "customer_id": customer, "type": "reactivation", "service_code": "RESEARCH_ACCESS",
            "owner_id": actors.sales_id, "due_at": wire_time(desk.now), "source_pool_entry_id": entry,
            "reason_code": "pool_redevelopment"}, idempotency_key=key)

    before = desk.facts()
    with pytest.raises(ForbiddenError):
        create(actors.marketing())
    with pytest.raises(ConflictError, match="current pool claim"):
        create(replace(actors.sales(), tenant_id=new_id()))
    assert desk.facts() == before
    result = create(actors.sales())
    assert result.data["claim_assignment_id"] == assignment and result.data["source_pool_entry_id"] == entry
    after = desk.facts()
    replay = create(actors.sales())
    assert replay.idempotency_replayed and replay.data == result.data and desk.facts() == after


@pytest.mark.parametrize("operation", ["list_opportunities", "list_crm_worklists", "create", "assign", "todo"])
def test_g03_departure_blocks_lists_and_manual_assignment(desk, actors, operation):
    customer = desk.opened("S01")[0].customer_id
    opportunity = manual(desk, customer, service="other").data["id"]
    effective = desk.now + timedelta(hours=1)
    desk.feed.departed = lambda tenant, actor, at: (
        tenant == actors.tenant_id and actor == actors.sales_id and at >= effective)
    query = dict(state_filter=None, cursor=None, limit=10, as_of=desk.now)
    assert desk.service.list_opportunities(actors.sales(), **query).status == 200
    desk.now = effective
    before = desk.facts()
    with pytest.raises(ForbiddenError if operation in {"create", "list_opportunities", "list_crm_worklists"} else ConflictError) as rejected:
        if operation == "create":
            manual(desk, customer, service="third")
        elif operation == "assign":
            desk.service.create_opportunity(actors.sales_2(), {
                "customer_id": customer, "type": "new_subscription", "service_code": "third",
                "reason_code": "attended_event", "owner_id": actors.sales_id, "due_at": wire_time(desk.now),
            }, idempotency_key=new_id())
        elif operation == "todo":
            desk.service.set_next_action(actors.supervisor(), opportunity, {
                "owner_id": actors.sales_id, "action_type": "call", "due_at": wire_time(desk.now),
                "reason_code": "follow_up"}, expected_version=1, idempotency_key=new_id())
        else:
            getattr(desk.service, operation)(actors.sales(), **query)
    assert rejected.value.code == ("owner_departed" if operation in {"assign", "todo"} else "forbidden")
    assert before == desk.facts()
    assert desk.service.list_opportunities(actors.supervisor(), **query).status == 200


def test_g02_g10_successor_cannot_backdate_influence_before_transfer(desk, actors):
    desk.service = desk.service.attribution_preview()
    _, case = desk.opened("S01")
    desk.feed.assignees = lambda tenant, at: (actors.sales_id, actors.sales_id_2)
    desk.contact(case)
    desk.act(case, "recommend")
    desk.now += timedelta(hours=1)
    desk.act(case, "transfer", actor=actors.supervisor(), owner_id=actors.sales_id_2, reason="交接")
    asset = new_id()
    desk.evidence.register(actors.tenant_id, asset)

    def meeting(when):
        return desk.service.record_sales_activity(actors.sales_2(), case, {
            "activity_type": "meeting", "occurred_at": wire_time(when), "activity_evidence_asset_id": asset,
            "customer_response_evidence_id": asset, "needs_summary": "合成需求", "next_action": "確認",
            "next_action_due_at": wire_time(desk.now + timedelta(days=1)), "outcome": "proposal_requested",
        }, expected_version=desk.state.opportunities[actors.tenant_id, case].version, idempotency_key=new_id()).data["id"]

    early = meeting(desk.now - timedelta(minutes=1))
    valid = meeting(desk.now)
    desk.now += timedelta(hours=1)
    refs = {"contract_id": new_id(), "application_id": new_id(), "finance_transaction_ref": new_id()}
    desk.feed.conversion_matches = lambda tenant, assignment, row, at: (
        tenant == actors.tenant_id and row.contract_service_id == refs["contract_id"]
        and row.application_id == refs["application_id"] and row.finance_transaction_ref == refs["finance_transaction_ref"])
    claim = _guarded(desk, actors.sales_2(), 6, lambda actor, version, key: desk.service.claim_conversion(
        actor, case, {**refs, "sales_activity_ids": [early, valid], "conversion_type": "new_subscription",
                      "claimed_salesperson_id": actors.sales_id_2, "reason_code": "closed"},
        expected_version=version, idempotency_key=key))

    def decide(actor, version, key, activity=valid):
        return desk.service.decide_conversion(actor, claim["id"], {
            "decision": "approve", "reason_code": "review", "approved_salesperson_id": actors.sales_id_2,
            "qualifying_activity_ids": [activity], "causality_evidence_asset_id": asset,
        }, expected_version=version, idempotency_key=key)

    before = desk.state
    with pytest.raises(ValidationError) as error:
        decide(actors.supervisor(), 1, new_id(), early)
    assert error.value.code == "evidence_insufficient"
    after = desk.state
    assert replace(after, audit_events=before.audit_events) == before
    assert _guarded(desk, actors.supervisor(), 1, decide)["approved_salesperson_id"] == actors.sales_id_2


def test_published_contract_rejects_proposal_writes_and_projects_shared_receipts(desk, actors):
    from modules.crm.http import M10Controller

    _, case = desk.opened("S01")
    public = M10Controller(desk.service)
    preview = desk.service.attribution_preview()
    supervisor = actors.supervisor()
    before = desk.facts()
    for operation, body in (
        ("change_crm_source_rule", {"action": "stop", "number": 1, "reason": "暫停"}),
        ("generate_crm_source", {"number": 1, "capacity": {actors.sales_id: 0}}),
        ("change_crm_source_case", {"action": "transfer", "owner_id": actors.sales_id_2, "reason": "交接"}),
        ("change_crm_source_case", {"action": "reclassify", "classification": "confirmed_duplicate", "reason": "重複"}),
    ):
        response = public.handle(operation, supervisor, body=body, path={"opportunity_id": case, "source_code": "S01"},
                                 headers={"If-Match": '"1"', "Idempotency-Key": new_id()})
        assert response.status == 422, response.body
        assert desk.facts() == before
    body = {"action": "record_outcome", "outcome": "unreachable", "next_step": "再聯絡"}
    key = new_id()
    def submit(service):
        return service.change_source_case(actors.sales(), case, body, expected_version=1, key=key, correlation_id=new_id())
    assert submit(preview).data["contact_attempts"] == 1
    replay = submit(desk.service)
    assert replay.idempotency_replayed and "contact_attempts" not in replay.data
    assert submit(preview).data["contact_attempts"] == 1
    report = desk.service.source_cohorts(supervisor, "S01", correlation_id=new_id()).data
    assert "comparison_limits" not in report
    cohort = report["cohorts"][0]
    for row in (cohort, cohort["salespeople"][0]):
        assert {"original_denominator", "refund_adjustments", "net_successes"}.isdisjoint(row)
