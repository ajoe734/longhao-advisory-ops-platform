"""UC-11-D at the M10 command boundary. Only the upstream feed and M13 are synthetic."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from modules.crm.domain import ConflictError, ForbiddenError, StaleVersionError, new_id, wire_time
from modules.crm.repository import SqliteRepository
from modules.crm.source_policy import AnnualObligation, SourceSignal
from modules.crm.synthetic_sources import SyntheticSourceInputs
from modules.crm.ux_sources import SourceCrmService


NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
def feed(tenant_id):
    inputs = SyntheticSourceInputs(SimpleNamespace(tenant_id=tenant_id, modules={}), NOW)
    fact = AnnualObligation(tenant_id, new_id(), new_id(), new_id(), 3, new_id(), new_id(), new_id(),
                            NOW - timedelta(days=340), NOW + timedelta(days=25), NOW - timedelta(days=5))
    event = SourceSignal(new_id(), "S06", fact.customer_id, fact.due_at, "annual_review_due", "synthetic",
                         "review", "", "service_review", None, False, 0, current_contract_id=fact.contract_id,
                         current_entitlement_id=fact.entitlement_id, service_ends_at=fact.valid_until, obligation=fact)
    inputs.events = [event]
    inputs.signals = lambda tenant, source: tuple(row for row in inputs.events if row.source == source)
    inputs.calls = []
    inputs.cases = {}

    def receive(tenant, signal, at, correlation):
        inputs.calls.append(signal)
        original = signal.obligation
        key = (tenant, original.contract_id, original.obligation_id, original.cycle_id)
        case = inputs.cases.setdefault(key, new_id())
        return dict(case_id=case, version=1, event_id=signal.id, source_version=original.version,
                    obligation_id=original.obligation_id, cycle_id=original.cycle_id,
                    initial_due_at=wire_time(original.due_at))

    inputs.receive_annual_review_due = receive
    return inputs


@pytest.fixture
def crm(repository, evidence, feed):
    return SourceCrmService(repository, evidence, source_inputs=feed, clock=lambda: NOW)


def run(crm, actor, source="S06", key="annual-001", version=1):
    return crm.generate_source(actor, source, {"number": 1}, expected_version=version, key=key, correlation_id=new_id())


@pytest.mark.parametrize("order", [("S05", "S06"), ("S06", "S05")])
def test_order_replay_and_new_demand(crm, feed, actors, order):
    annual, = feed.events
    renewal = replace(annual, id=new_id(), source="S05", condition="renewable_contract", signals=1,
                      offer_code="standard", consent_purpose="renewal_contact", consent_evidence_id=new_id(),
                      consent_granted=True, obligation=None)
    feed.events += [renewal, replace(renewal, id=new_id())]
    feed.current_service_active = lambda *args: True
    supervisor = actors.supervisor()
    for source in order:
        response = run(crm, supervisor, source, "first-" + source)
        state = crm.repository.snapshot()
        replay = run(crm, supervisor, source, "first-" + source)
        assert replay.idempotency_replayed and replay.data == response.data
        assert crm.repository.snapshot() == state
        reasons = [row["reason"] for row in response.data["decisions"]]
        if source == "S05":
            assert reasons == ["assigned", "duplicate_open_opportunity"]
        else:
            assert reasons == ["annual_review_received"]
        assert run(crm, supervisor, source, "again-" + source).data["decisions"] == []
    assert len(state.opportunities) == len(state.source_assignments) == len(feed.cases) == 1
    assert next(iter(state.source_assignments.values())).source == "S05"
    assert not state.conversions
    assert not any(e.event_type == "crm.conversion_decided" for e in state.outbox.values())
    result = crm.source_cohorts(supervisor, "S06", correlation_id=new_id()).data
    assert result["cohorts"] == result["screening"] == []
    assert not crm.list_source(actors.sales(), "S06", correlation_id=new_id()).data["decisions"]

    # A different service request needs its own evidence and qualification.
    request = replace(renewal, id=new_id(), source="S07", condition="customer_service_request",
                      consent_purpose="requested_contact", offer_code="guided", consent_granted=False,
                      annual_event_id=annual.id, occurred_at=NOW)
    qualified = replace(request, id=new_id(), consent_granted=True, consent_evidence_id=new_id())
    feed.events += [request, qualified, replace(qualified, id=new_id(), customer_id=new_id())]
    rows = run(crm, supervisor, "S07", "new-request").data["decisions"]
    assert sorted(row["reason"] for row in rows) == [
        "annual_reference_mismatch", "assigned", "contact_consent_required"]
    state = crm.repository.snapshot()
    assert len(state.opportunities) == 2
    link = state.source_decisions[supervisor.tenant_id, qualified.id].signal.annual_event_id
    assert state.source_decisions[supervisor.tenant_id, link].annual_receipt["case_id"] in feed.cases.values()


@pytest.mark.parametrize("failure", ["lost", "wrong_version", "wrong_event"])
def test_pending_survives_feed_rotation_and_restart(crm, feed, actors, tmp_path, failure):
    path = tmp_path / "crm.sqlite"
    crm.repository = SqliteRepository(path)
    event, = feed.events
    actor = actors.supervisor()
    receive = feed.receive_annual_review_due
    feed.offer = feed.assignees = lambda *args: pytest.fail("read a sales dependency")

    def interrupted(*args):
        receipt = receive(*args)
        if failure == "lost":
            raise TimeoutError
        if failure == "wrong_version":
            return dict(receipt, source_version=2)
        return dict(receipt, event_id=new_id())

    feed.receive_annual_review_due = interrupted
    pending = run(crm, actor)
    assert pending.data["decisions"][0]["reason"] == "annual_review_pending"
    crm.repository = SqliteRepository(path)
    assert not crm.repository.snapshot().source_signal_receipts
    feed.events.clear()
    assert run(crm, actor).data == pending.data
    assert len(feed.calls) == 1
    assert crm.list_source(actor, "S06", correlation_id=new_id()).data["decisions"] == pending.data["decisions"]
    feed.receive_annual_review_due = receive
    assert run(crm, actor, key="retry-001").data["decisions"][0]["reason"] == "annual_review_received"
    state = SqliteRepository(path).snapshot()
    decision = state.source_decisions[actor.tenant_id, event.id]
    assert decision.signal == event and feed.calls == [event, event]
    assert list(feed.cases.values()) == [decision.annual_receipt["case_id"]]
    assert decision.annual_receipt["source_version"] == 3
    assert len(state.source_signal_receipts) == 1 and len(state.source_generations) == 2
    assert len(state.outbox) == 2 and not state.opportunities and not state.source_assignments


def test_denials_and_original_event_version(crm, actors, feed):
    actor = actors.supervisor()
    event, = feed.events
    with pytest.raises(ForbiddenError):
        run(crm, actors.sales())
    with pytest.raises(StaleVersionError):
        run(crm, actor, version=2)
    assert not feed.calls and not crm.repository.snapshot().source_generations
    fact = event.obligation
    feed.events = [replace(event, obligation=None),
                   replace(event, id=new_id(), obligation=replace(fact, tenant_id=new_id())),
                   replace(event, id=new_id(), obligation=replace(fact, valid_until=fact.due_at))]
    rows = run(crm, actor).data["decisions"]
    assert sorted(row["reason"] for row in rows) == [
        "annual_dates_require_clarification", "annual_obligation_mismatch", "annual_obligation_missing"]
    assert not feed.calls and not crm.repository.snapshot().opportunities
    feed.events = [event]
    with pytest.raises(ConflictError, match="annual event changed"):
        run(crm, actor, key="changed-event")
    feed.events = [replace(event, id=new_id())]
    run(crm, actor, key="corrected-event")
    feed.events = [replace(event, id=new_id())]
    run(crm, actor, key="same-cycle")
    assert len(feed.cases) == 1 and len(feed.calls) == 2
    feed.events = [replace(event, id=new_id(), obligation=replace(fact, cycle_id=new_id()))]
    run(crm, actor, key="next-cycle")
    assert len(feed.cases) == 2


def test_historical_sales_record_is_read_only_and_does_not_block_renewal(crm, actors, feed):
    from modules.crm.domain import Opportunity
    from modules.crm.source_policy import SourceAssignment
    from modules.crm.synthetic_sources import OFFERS

    event, = feed.events
    tenant = actors.tenant_id
    old = Opportunity(new_id(), tenant, 1, NOW, NOW, event.customer_id, "renewal",
                      OFFERS["standard"].service_code, NOW + timedelta(days=1), owner_actor_id=actors.sales_id)
    legacy = SourceAssignment("S06", 1, OFFERS["standard"], replace(event, obligation=None),
                              actors.sales_id, NOW, 21, None)
    state = crm.repository.snapshot()
    state.opportunities[tenant, old.id] = old
    state.source_assignments[tenant, old.id] = legacy
    crm.repository.replace_for_test(state)
    assert not crm.get_opportunity(actors.sales(), old.id).data["allowed_actions"]
    assert not crm.source_cohorts(actors.supervisor(), "S06", correlation_id=new_id()).data["cohorts"]
    with pytest.raises(ConflictError, match="classify"):
        crm.change_source_case(actors.sales(), old.id, {"action": "recommend"}, expected_version=1,
                               key="legacy-sale", correlation_id=new_id())
    feed.events = [replace(event, id=new_id(), source="S05", condition="renewable_contract", signals=1,
                           offer_code="standard", consent_purpose="renewal_contact", consent_evidence_id=new_id(),
                           consent_granted=True, obligation=None)]
    feed.current_service_active = lambda *args: True
    assert run(crm, actors.supervisor(), "S05").data["decisions"][0]["reason"] == "assigned"
    recovered = crm.repository.snapshot()
    assert recovered.opportunities[tenant, old.id] == old
    assert recovered.source_assignments[tenant, old.id] == legacy
