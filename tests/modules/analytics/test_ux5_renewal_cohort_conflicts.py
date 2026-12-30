"""UC-21 renewal snapshots through the module repositories and authorized service."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from pathlib import Path
from runpy import run_path
import sys
from uuid import UUID

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.analytics.domain import TAIPEI
from modules.analytics.improvement_handoff import ImprovementHandoff
from modules.analytics.module_facts import ModuleFacts
from modules.analytics.service import AnalyticsService
from modules.contracts_entitlements.domain import Contract, ContractService, Entitlement
from modules.contracts_entitlements.repository import InMemoryRepository as Entitlements
from modules.crm.domain import ActorContext, Conversion, new_id
from modules.crm.ports import FakeEvidencePort
from modules.crm.repository import InMemoryRepository as CRM
from modules.crm.source_policy import SourceDecision, SourceGeneration, SourceSignal
from modules.crm.synthetic_sources import SyntheticSourceInputs
from modules.crm.ux_sources import SourceCrmService

ACTOR = PERSONAS_BY_KEY["sales-supervisor"].principal()
TENANT = str(ACTOR.tenant_id)
AT = datetime(2026, 1, 8, tzinfo=UTC)
EXPIRY = AT + timedelta(days=1)
TICK = timedelta(microseconds=1)
ITEM = Entitlement("entry", TENANT, "customer", "contract", "service", "standard", AT, EXPIRY,
                   status="active", payment_condition_ref="paid", created_at=AT, updated_at=AT)


def decision(key, item=ITEM, at=AT, **changes):
    signal = SourceSignal(key, "S05", item.customer_id, AT, "renewable_contract", "existing", "campaign",
                          "standard", "renewal", "consent", True, 2, "standard", item.contract_id,
                          item.id, item.valid_until)
    return SourceDecision(replace(signal, **changes), 1, at, "unassigned", generation_id="run-" + key)


def seed(state, row, tenant=TENANT):
    key = row.signal.id
    state.source_decisions[tenant, key] = row
    state.source_signal_receipts[tenant, "S05", key] = row.generation_id
    state.source_generations[tenant, row.generation_id] = SourceGeneration(
        row.generation_id, tenant, "S05", row.rule_number, 1, row.evaluated_at, (key,), 0, 1)


def snapshot(*rows, items=(ITEM,), setup=None, cutoff=EXPIRY, repository=None):
    contracts, crm = Entitlements(), repository or CRM()
    contracts.atomic(lambda state: state.entitlements.update({(item.tenant_id, item.id): item for item in items}))

    def populate(state):
        for row in rows:
            seed(state, row)
        if setup:
            setup(state)

    crm.atomic(populate)
    service = analytics(contracts, crm)
    query = ("2026-01-01", "2026-02-01", "module_data", cutoff.isoformat())
    view = service.view(ACTOR, *query)
    metric = next(row for row in view["metrics"] if row["id"] == "renewal_rate")
    return metric, service.records(ACTOR, "renewal_rate", *query, None, 0, 100)


def analytics(contracts, crm):
    world = SimpleNamespace(tenant_id=TENANT, modules={
        "M02": SimpleNamespace(repository=contracts), "M10": SimpleNamespace(repository=crm)})
    return AnalyticsService(ModuleFacts(lambda: world), None, clock=lambda: EXPIRY + timedelta(days=1))


@pytest.mark.parametrize("at", [AT, AT.astimezone(TAIPEI), AT + TICK])
def test_conflict(at):
    yes, no = decision("yes"), decision("no", at=at, eligible=False)
    metric, detail = snapshot(yes, no)
    reverse, records = snapshot(no, yes)
    assert (detail["total"], detail["gaps"]) == (records["total"], records["gaps"])
    assert (metric, detail) == (reverse, records)
    assert metric["state"] == "unavailable" and metric["value"] is None
    assert metric["gaps"] == detail["gaps"] and "衝突" in detail["gaps"][0]
    row, = detail["records"]
    assert row["state"] == "diagnostic" and row["denominator"] == "0"
    assert {ref["id"] for ref in row["sources"]} >= {"entry", "run-yes", "run-no"}


def test_replay_and_distinct_entitlements_in_same_group():
    other = replace(ITEM, id="second", contract_id="second-contract")
    rows = (decision("original"), decision("replay", at=AT.astimezone(TAIPEI),
                                           service_ends_at=EXPIRY.astimezone(TAIPEI)),
            decision("another", other))
    metric, detail = snapshot(*rows, items=(ITEM, other))
    assert (metric, detail) == snapshot(*reversed(rows), items=(other, ITEM))
    group, = metric["groups"]
    assert (group["value"], group["denominator"], group["gaps"]) == ("0", "2", [])
    assert [row["id"] for row in detail["records"]] == ["entry", "second"]
    assert {ref["id"] for ref in detail["records"][0]["sources"]} >= {"run-original", "run-replay"}


def test_same_run_conflict_preserves_both_decisions_and_blocks_other_groups():
    other = replace(ITEM, id="second", contract_id="second-contract")

    def shared_run(state):
        run = state.source_generations[TENANT, "run-a"]
        state.source_generations[TENANT, run.id] = replace(run, source_event_ids=("a", "b"), excluded_count=2)

    restricted = replace(decision("b", service_restricted=True), generation_id="run-a")
    metric, detail = snapshot(decision("a"), restricted, decision("c", other),
                              items=(ITEM, other), setup=shared_run)
    assert metric["gaps"] and all(group["value"] is None for group in metric["groups"])
    diagnostic, valid = detail["records"]
    assert diagnostic["state"] == "diagnostic" and valid["denominator"] == "1"
    assert sorted(ref["id"] for ref in diagnostic["sources"]) == ["a", "b", "entry", "run-a"]


def test_cutoff_and_tenant_isolation():
    yes = decision("yes", at=EXPIRY)
    late = decision("late", at=EXPIRY + TICK, eligible=False)

    def foreign(state):
        seed(state, decision("foreign", eligible=False), tenant="other")

    expected = snapshot(yes)
    assert snapshot(yes, late, setup=foreign) == expected == snapshot(late, yes)
    assert snapshot(yes, late, cutoff=EXPIRY + TICK) == snapshot(yes, cutoff=EXPIRY + TICK)
    assert expected[0]["groups"][0]["denominator"] == "1"
    assert snapshot(yes, cutoff=EXPIRY - TICK)[1]["total"] == 0


@pytest.mark.parametrize("changes", [dict(eligible=False), dict(service_restricted=True)])
def test_no_eligible_expiry(changes):
    metric, detail = snapshot(decision("excluded", **changes))
    assert metric["state"] == "unavailable" and metric["denominator"] == "0"
    assert metric["groups"] == [] and detail["total"] == 0 and not detail["gaps"]


@pytest.mark.parametrize("changes", [
    dict(current_contract_id="wrong"), dict(customer_id="wrong"), dict(current_entitlement_id="wrong"),
    dict(service_ends_at=EXPIRY + TICK), dict(condition="wrong"),
])
def test_missing_match(changes):
    metric, detail = snapshot(decision("bad", **changes))
    assert metric["gaps"] == detail["gaps"] and detail["gaps"]
    assert metric["denominator"] is None and detail["total"] == 0


@pytest.mark.parametrize("field,value", [
    ("tenant_id", "foreign"), ("source", "S04"), ("id", "wrong"),
    ("source_event_ids", ()), ("generated_at", AT + TICK),
])
def test_bad_generation_cannot_hide_behind_valid_decision(field, value):
    def corrupt(state):
        key = TENANT, "run-bad"
        state.source_generations[key] = replace(state.source_generations[key], **{field: value})

    yes, bad = decision("yes"), decision("bad", eligible=False)
    metric, detail = snapshot(yes, bad, setup=corrupt)
    assert (metric, detail) == snapshot(bad, yes, setup=corrupt)
    assert metric["state"] == "unavailable" and metric["gaps"] == detail["gaps"]
    assert metric["groups"][0]["value"] is None
    assert "run-bad" not in {ref["id"] for ref in detail["records"][0]["sources"]}


@pytest.mark.parametrize("at,expected", [(AT - TICK, "0"), (EXPIRY, "1"), (EXPIRY + TICK, "0")])
def test_approved_renewal_window(at, expected):
    def converted(state):
        win = Conversion("win", TENANT, 1, at, at, "customer", "opp", "service", "application",
                         "renewal", "transaction", "salesperson", (), (), "approved", decision_at=at)
        state.conversions[TENANT, win.id] = win

    row = replace(decision("yes"), opportunity_id="opp", reason="assigned")
    metric, detail = snapshot(row, setup=converted)
    group, = metric["groups"]
    assert (group["value"], group["denominator"]) == (expected, "1")
    record, = detail["records"]
    assert record["numerator"] == expected
    assert any(ref["id"] == "win" for ref in record["sources"]) == (expected == "1")


def generated_batch(*, switch_rule=False, replay=True, split_at=None, before_second=None):
    item = replace(ITEM, feature_code="STANDARD_ADVISORY")
    contracts, crm = Entitlements(), CRM()
    contract = Contract(item.contract_id, TENANT, "app", item.customer_id, "signature", "acceptance",
                        "package", "number", "TWD", {}, AT, status="effective", effective_at=AT)

    def populate(state):
        state.entitlements[TENANT, item.id] = item
        state.contracts[TENANT, contract.id] = contract
        # The renewal source needs the actual service period behind this entitlement.
        state.contract_services[TENANT, item.contract_service_id] = ContractService(
            item.contract_service_id, TENANT, contract.id, item.feature_code, "chain",
            item.valid_from, item.valid_until, "12000.00", "synthetic-tax", {},
            created_at=AT, updated_at=AT,
        )

    contracts.atomic(populate)
    world = SimpleNamespace(tenant_id=TENANT, modules={"M02": SimpleNamespace(repository=contracts)})
    feed = SyntheticSourceInputs(world, AT)
    original, = feed.signals(TENANT, "S05")
    if replay and split_at is None:
        feed.signal_records["replay"] = replace(original, id="replay", occurred_at=AT + TICK if switch_rule else AT)
    if switch_rule:
        rule = replace(feed.initial_rule(TENANT, "S05"), number=2, effective_from=AT + TICK)
        crm.atomic(lambda state: state.source_rules.update({(TENANT, "S05", 2): rule}))

    def generate(at, key):
        service = SourceCrmService(crm, FakeEvidencePort(), source_inputs=feed, clock=lambda: at)
        service.generate_source(ActorContext(TENANT, str(ACTOR.actor_id), ACTOR.roles), "S05",
                                {"number": 2 if switch_rule else 1}, expected_version=1,
                                key=key, correlation_id=new_id())

    generate(AT + 2 * TICK, "generate-renewal")
    if split_at is not None:
        if before_second:
            crm.atomic(before_second)
        feed.signal_records["replay"] = replace(original, id="replay")
        generate(split_at, "generate-again")
        assert len(crm.snapshot().source_generations) == 2
    state = crm.snapshot()
    assert len(state.source_assignments) == 1
    if not before_second:
        assert len(state.opportunities) == 1
    if split_at and split_at > EXPIRY:
        assert state.source_decisions[TENANT, "replay"].reason == "prior_service_inactive"
        return item, crm
    assert [row.reason for row in state.source_decisions.values()] == (
        ["assigned", "duplicate_open_opportunity"] if replay else ["assigned"])
    return item, crm


def approve(state, opportunity_id):
    win = Conversion("win", TENANT, 1, EXPIRY, EXPIRY, ITEM.customer_id, opportunity_id, "service", "application",
                     "renewal", "transaction", "salesperson", (), (), "approved", decision_at=EXPIRY)
    state.conversions[TENANT, win.id] = win


def reverse_decisions(state):
    state.source_decisions = dict(reversed(state.source_decisions.items()))


@pytest.mark.parametrize("approved", [False, True])
@pytest.mark.parametrize("split_at", [None, AT + 2 * TICK, AT + 3 * TICK])
def test_generated_replay(approved, split_at):
    def convert(state):
        if approved:
            opportunity, = state.opportunities.values()
            approve(state, opportunity.id)
            opportunity.status = "converted"
            opportunity.converted_at = opportunity.updated_at = EXPIRY

    item, single = generated_batch(replay=False)
    baseline, _ = snapshot(items=(item,), repository=single, setup=convert)
    item, crm = generated_batch(split_at=split_at)
    metric, detail = snapshot(items=(item,), repository=crm, setup=convert)
    assert (metric, detail) == snapshot(items=(item,), repository=crm, setup=reverse_decisions)
    assert metric == baseline
    group, = metric["groups"]
    assert (group["value"], group["denominator"]) == (str(int(approved)), "1")
    record, = detail["records"]
    refs = record["sources"]
    assert {ref["id"] for ref in refs if ref["resource"] == "source_decision"} == {
        key for _, key in crm.snapshot().source_decisions}
    assert {ref["id"] for ref in refs if ref["resource"] == "source_generation"} == {
        key for _, key in crm.snapshot().source_generations}
    assert sum(ref["resource"] == "approved_renewal" for ref in refs) == int(approved)


def test_generated_rule_switch():
    item, crm = generated_batch(switch_rule=True)
    metric, detail = snapshot(items=(item,), repository=crm)
    assert (metric, detail) == snapshot(items=(item,), repository=crm, setup=reverse_decisions)
    assert metric["gaps"] and metric["denominator"] is None
    record, = detail["records"]
    refs = record["sources"]
    assert sorted(ref["version"] for ref in refs if ref["resource"] == "source_decision") == ["1", "2"]
    run, = crm.snapshot().source_generations.values()
    assert [(ref["id"], ref["version"]) for ref in refs if ref["resource"] == "source_generation"] == [
        (run.id, "2")]


def test_expiry_units():
    other = replace(ITEM, id="second", contract_id="second-contract")
    assigned = replace(decision("a"), reason="assigned", opportunity_id="opp")
    metric, detail = snapshot(assigned, decision("b", other), items=(ITEM, other),
                              setup=lambda state: approve(state, "opp"))
    group, = metric["groups"]
    assert (group["numerator"], group["denominator"], detail["total"]) == ("1", "2", 2)
    assert metric["formula"] == "有效續約件數 ÷ 全部可續約到期件數"
    assert metric["denominator_label"] == "全部可續約到期件數"


@pytest.mark.parametrize("change", ["opportunity", "offer", "rule", "consent", "reason", "restricted", "eligible"])
def test_unverified_replay_is_conflict(change):
    original = replace(decision("a", consent_purpose="renewal_contact"), reason="assigned", opportunity_id="opp")
    duplicate = replace(original, signal=replace(original.signal, id="b"),
                        reason="duplicate_open_opportunity", opportunity_id=None)
    if change == "opportunity":
        duplicate = replace(duplicate, opportunity_id="other", reason="assigned")
    elif change == "rule":
        duplicate = replace(duplicate, rule_number=2)
    elif change == "reason":
        duplicate = replace(duplicate, reason="unassigned")
    else:
        changes = {"offer": dict(offer_code="other"), "consent": dict(consent_granted=False),
                   "restricted": dict(service_restricted=True), "eligible": dict(eligible=False)}
        duplicate = replace(duplicate, signal=replace(duplicate.signal, **changes[change]))

    def batch(state):
        key = TENANT, original.generation_id
        state.source_generations[key] = replace(state.source_generations[key], source_event_ids=("a", "b"),
                                                rule_number=1, assigned_count=1)
        approve(state, "opp")

    metric, detail = snapshot(original, duplicate, setup=batch)
    assert (metric, detail) == snapshot(duplicate, original, setup=batch)
    assert metric["denominator"] is None and "衝突" in metric["gaps"][0]
    assert detail["records"][0]["state"] == "diagnostic"


def test_event_rule_can_precede_generation_rule():
    item, crm = generated_batch(switch_rule=True, replay=False)
    metric, detail = snapshot(items=(item,), repository=crm)
    group, = metric["groups"]
    assert group["key"].endswith("S05@1") and group["denominator"] == "1"
    record, = detail["records"]
    assert {ref["resource"]: ref["version"] for ref in record["sources"] if ref["module"] == "M10"} == {
        "source_generation": "2", "source_decision": "1"}
    contracts = Entitlements()
    contracts.atomic(lambda state: state.entitlements.update({(TENANT, item.id): item}))
    selection = dict(metric="renewal_rate", group=group["key"], record_id=item.id,
                     start="2026-01-01", end="2026-02-01", as_of=detail["period"]["as_of"])
    preview = ImprovementHandoff(analytics(contracts, crm)).preview(ACTOR, selection)
    assert preview.rule_versions == ("2",)
    assert [ref.version for ref in preview.evidence if ref.resource == "source_decision"] == ["1"]


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_split_assignment_boundary(delta):
    item, crm = generated_batch(split_at=AT + (2 + delta) * TICK)
    metric, detail = snapshot(items=(item,), repository=crm)
    assert (metric, detail) == snapshot(items=(item,), repository=crm, setup=reverse_decisions)
    if delta < 0:
        assert metric["state"] == "unavailable" and "衝突" in detail["gaps"][0]
    else:
        assert metric["groups"][0]["denominator"] == "1"


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_split_original_approval_window(delta):
    item, crm = generated_batch(split_at=AT + 4 * TICK)

    def add_approval(state):
        opportunity, = state.opportunities.values()
        approve(state, opportunity.id)
        state.conversions[TENANT, "win"].decision_at = opportunity.created_at + delta * TICK

    metric, detail = snapshot(items=(item,), repository=crm, setup=add_approval)
    group, = metric["groups"]
    assert (group["numerator"], group["denominator"]) == (str(int(delta >= 0)), "1")
    assert (metric, detail) == snapshot(items=(item,), repository=crm, setup=reverse_decisions)


@pytest.mark.parametrize("change", [
    "missing", "source", "event", "rule", "offer", "assigned_at", "foreign", "contract", "target",
    "unknown_close", "ambiguous", "replacement",
])
def test_split_requires_unique_original_target(change):
    def replace_target(state):
        original, = state.opportunities.values()
        other = replace(original, id="other", kind="upgrade", contract_service_id="another")
        state.opportunities[TENANT, other.id] = other
        if change == "replacement":
            original.status = "lost"
            original.updated_at = state.source_assignments[TENANT, original.id].failed_at = AT + 3 * TICK

    item, crm = generated_batch(split_at=AT + 4 * TICK,
                                before_second=replace_target if change in {"replacement", "ambiguous"} else None)

    def damage(state):
        key, = state.source_assignments
        link = state.source_assignments[key]
        opportunity = state.opportunities[key]
        if change == "missing":
            del state.source_assignments[key]
        elif change == "source":
            link.source = "S04"
        elif change == "event":
            link.signal = replace(link.signal, id="replay")
        elif change == "rule":
            link.rule_number += 1
        elif change == "offer":
            link.offer = replace(link.offer, version="other")
        elif change == "assigned_at":
            link.assigned_at += TICK
        elif change == "foreign":
            opportunity.tenant_id = "other"
        elif change == "contract":
            opportunity.contract_service_id = "other"
        elif change == "target":
            opportunity.target_service_code = "other"
        elif change == "unknown_close":
            opportunity.status = "converted"

    metric, detail = snapshot(items=(item,), repository=crm, setup=damage)
    assert (metric, detail) == snapshot(items=(item,), repository=crm, setup=reverse_decisions)
    assert metric["state"] == "unavailable" and "衝突" in detail["gaps"][0]
    assert detail["records"][0]["state"] == "diagnostic"


def test_split_isolation_and_other_expiry():
    item, crm = generated_batch(split_at=EXPIRY - TICK)
    other = replace(item, id="second", contract_id="another")
    expected = snapshot(decision("second-event", other), items=(item, other), repository=crm)
    assert expected[0]["groups"][0]["denominator"] == "2"

    def unrelated(state):
        original, = state.opportunities.values()
        state.opportunities["foreign", original.id] = replace(original, tenant_id="foreign")
        state.opportunities[TENANT, "later"] = replace(original, id="later", created_at=EXPIRY + TICK)
        reverse_decisions(state)

    assert snapshot(items=(other, item), repository=crm, setup=unrelated) == expected


def test_generated_after_expiry_does_not_change_snapshot():
    item, crm = generated_batch(split_at=EXPIRY + TICK)
    actual = snapshot(items=(item,), repository=crm)

    def remove_late(state):
        late = state.source_decisions.pop((TENANT, "replay"))
        del state.source_generations[TENANT, late.generation_id]
        del state.source_signal_receipts[TENANT, "S05", "replay"]

    assert actual == snapshot(items=(item,), repository=crm, setup=remove_late)


def test_split_cancelled_upgrade_never_competed():
    def cancelled(state):
        original, = state.opportunities.values()
        state.opportunities[TENANT, "cancelled"] = replace(
            original, id="cancelled", kind="upgrade", status="cancelled", contract_service_id="other")

    item, crm = generated_batch(split_at=AT + 3 * TICK, before_second=cancelled)
    metric, _ = snapshot(items=(item,), repository=crm)
    assert metric["groups"][0]["denominator"] == "1"


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_split_closure_must_follow_replay(delta):
    replay_at = AT + 4 * TICK
    item, crm = generated_batch(split_at=replay_at)

    def close(state):
        original, = state.opportunities.values()
        original.status = "converted"
        original.updated_at = original.converted_at = replay_at + delta * TICK

    metric, detail = snapshot(items=(item,), repository=crm, setup=close)
    assert (metric, detail) == snapshot(items=(item,), repository=crm, setup=reverse_decisions)
    if delta > 0:
        assert metric["groups"][0]["denominator"] == "1"
    else:
        assert "衝突" in metric["gaps"][0]


def refunded_batch(refund_at, *, version=2):
    item, crm = generated_batch(split_at=AT + 3 * TICK)
    now = EXPIRY
    service = SourceCrmService(crm, FakeEvidencePort(), clock=lambda: now)

    def converted(state):
        opportunity, = state.opportunities.values()
        opportunity.status = "converted"
        opportunity.converted_at = opportunity.updated_at = now
        approve(state, opportunity.id)
        win = state.conversions[TENANT, "win"]
        win.version = version
        state.conversion_by_contract_service[TENANT, win.contract_service_id] = win.id
        service._emit_conversion_decided(state, win, "approved", None, new_id(), new_id())

    crm.atomic(converted)
    before = snapshot(items=(item,), repository=crm, cutoff=refund_at - TICK)
    now = refund_at
    assert crm.atomic(lambda state: service.reverse_conversion_for_refund(
        state, TENANT, "service", now, new_id())) == "conversions_reversed:1"
    return item, crm, before


@pytest.mark.parametrize("version", [2, 4])
def test_refund_preserves_approval_snapshot(version):
    refund_at = EXPIRY + TICK
    item, crm, before = refunded_batch(refund_at, version=version)
    assert before[0]["groups"][0]["numerator"] == "1"
    assert [ref["version"] for ref in before[1]["records"][0]["sources"]
            if ref["resource"] == "approved_renewal"] == [str(version)]
    for setup in (None, reverse_decisions):
        assert snapshot(items=(item,), repository=crm, setup=setup, cutoff=refund_at - TICK) == before


@pytest.mark.parametrize("refund_at", [EXPIRY, EXPIRY + TICK])
@pytest.mark.parametrize("delta", [0, 1])
def test_refund_effective_at_boundary(refund_at, delta):
    item, crm, _ = refunded_batch(refund_at)
    for setup in (None, reverse_decisions):
        metric, detail = snapshot(items=(item,), repository=crm, setup=setup, cutoff=refund_at + delta * TICK)
        group, = metric["groups"]
        assert (group["numerator"], group["denominator"], metric["gaps"]) == ("0", "1", [])
        assert not any(ref["resource"] == "approved_renewal" for ref in detail["records"][0]["sources"])


@pytest.mark.parametrize("fault", ["approved", "reversed", "version", "service", "time", "opportunity"])
def test_refund_unverified_history(fault):
    item, crm, _ = refunded_batch(EXPIRY + TICK)

    def corrupt(state):
        for key, event in list(state.outbox.items()):
            if event.event_type != "crm.conversion_decided":
                continue
            if event.payload["decision"] == fault:
                del state.outbox[key]
                state.outbox["other", event.event_id] = replace(event, tenant_id="other")
            elif event.payload["decision"] == "approved":
                if fault == "version":
                    state.outbox[key] = replace(event, aggregate_version=1)
                elif fault == "service":
                    event.payload["contract_id"] = "another"
                elif fault == "time":
                    state.outbox[key] = replace(event, occurred_at=EXPIRY - TICK)
        if fault == "opportunity":
            opportunity, = state.opportunities.values()
            opportunity.converted_at += TICK

    metric, detail = snapshot(items=(item,), repository=crm, setup=corrupt)
    assert metric["gaps"] and metric["gaps"] == detail["gaps"] and metric["groups"][0]["value"] is None
    assert not any(ref["resource"] == "approved_renewal" for ref in detail["records"][0]["sources"])


def test_refund_delayed_emit_and_foreign_collision():
    item, crm, before = refunded_batch(EXPIRY + 3 * TICK)

    def delayed(state):
        for event in list(state.outbox.values()):
            if event.event_type == "crm.conversion_decided":
                event.occurred_at += TICK
                event.emitted_at += TICK
                state.outbox["other", event.event_id] = replace(event, tenant_id="other")
        win = state.conversions[TENANT, "win"]
        state.conversions["other", win.id] = replace(win, tenant_id="other", decision_status="approved")

    assert snapshot(items=(item,), repository=crm, setup=delayed, cutoff=EXPIRY + 2 * TICK) == before
    assert snapshot(items=(item,), repository=crm, cutoff=EXPIRY + 3 * TICK)[0]["groups"][0]["numerator"] == "0"


@pytest.fixture
def expiry_history(monkeypatch):
    # Load the sibling module's synthetic providers without registering its
    # conftest globally or retaining its import path changes.
    monkeypatch.setattr(sys, "path", sys.path.copy())
    z = SimpleNamespace(**run_path(str(Path(__file__).parents[1] / "contracts_entitlements/conftest.py")))
    m = z.m02.__wrapped__()
    tenant, application = z.TENANT, z.APPLICATION_A
    actor = replace(ACTOR, tenant_id=UUID(tenant))
    package, digest = z.create_approved_package(m)
    z.register_application(m, application, z.CUSTOMER_ACTOR, package["id"],
                           selections=[z.service_selection("STANDARD_ADVISORY", billing_interval="month")])
    _, _, signature = z.sign_application(m, application, package, digest)
    gates = dict(kyc_id=new_id(), suitability_id=new_id(), clearance_id=new_id())
    z.set_gates(m, application, **gates)
    contract = z.accept_application(m, application, package, signature, **gates).data["contract_id"]
    m["payments"].set_condition(tenant, application, "paid")
    clock, repo, crm = m["clock"], m["repository"], CRM()

    def evaluate(version):
        m["service"].evaluate_entitlements(
            z.entitlement_service_ctx(), contract, dict(cause_event_id=new_id(), policy_version="v1"),
            expected_version=version, idempotency_key=f"evaluate-{version}")

    evaluate(1)
    world = SimpleNamespace(tenant_id=tenant, modules={
        "M02": SimpleNamespace(repository=repo), "M10": SimpleNamespace(repository=crm)})
    feed = SyntheticSourceInputs(world, z.NOW)
    signal, = feed.signals(tenant, "S05")
    expiry = signal.service_ends_at
    source = SourceCrmService(crm, FakeEvidencePort(), source_inputs=feed, clock=clock)
    service = AnalyticsService(ModuleFacts(lambda: world), None, clock=clock)

    def generate(key):
        source.generate_source(ActorContext(tenant, str(actor.actor_id), actor.roles), "S05", {"number": 1},
                               expected_version=1, key=key, correlation_id=new_id())

    def read(at):
        query = ("2026-12-01", "2027-01-01", "module_data", at.isoformat())
        metric = next(row for row in service.view(actor, *query)["metrics"] if row["id"] == "renewal_rate")
        detail = service.records(actor, "renewal_rate", *query, None, 0, 10)
        fingerprint = None
        if not metric["gaps"] and metric["groups"]:
            selection = dict(metric="renewal_rate", group=metric["groups"][0]["key"],
                             record_id=signal.current_entitlement_id, start=query[0], end=query[1], as_of=detail["period"]["as_of"])
            fingerprint = ImprovementHandoff(service).preview(actor, selection).fingerprint
        return metric, detail, fingerprint

    def exercise(split=False, approved=False):
        if split:
            generate("generate-first")
            clock.advance(microseconds=1)
        feed.signal_records["replay"] = replace(signal, id="replay")
        generate("generate-replay")
        if approved:
            opportunity, = crm.snapshot().opportunities.values()
            win = Conversion("win", tenant, 2, expiry, expiry, signal.customer_id, opportunity.id, "service",
                             "application", "renewal", "transaction", "salesperson", (), (), "approved",
                             decision_at=expiry)
            crm.atomic(lambda state: state.conversions.update({(tenant, win.id): win}))
        clock.value = expiry
        before = read(expiry)
        clock.advance(microseconds=1)
        evaluate(2)
        assert read(expiry) == before
        expired = read(clock())
        clock.advance(microseconds=1)
        now = z.wire_time(clock())
        terms = dict(requested_at=now, effective_at=now, reason_code="customer_withdrawal",
                     refund_evaluation_required=True)
        evidence = new_id()
        m["evidence"].add(
            tenant, evidence, customer_id=z.CUSTOMER_ACTOR,
            document_sha256=z.canonical_hash({"purpose": "contract_termination", "contract_id": contract, **terms}),
        )
        m["service"].terminate_contract(
            z.operator_ctx(), contract, {**terms, "customer_request_evidence_id": evidence},
            expected_version=2, idempotency_key="terminate-contract")
        clock.advance(microseconds=1)
        return before, expired

    return exercise, read, repo, crm, expiry


@pytest.mark.parametrize("split,approved", [(False, False), (True, False), (True, True)])
def test_m02_expiry_history(expiry_history, split, approved):
    exercise, read, repo, crm, expiry = expiry_history
    before, expired = exercise(split, approved)

    def reorder(state):
        state.outbox = dict(reversed(state.outbox.items()))
        for event in list(state.outbox.values()):
            state.outbox["foreign", event.event_id] = replace(event, tenant_id="foreign")

    repo.atomic(reorder)
    crm.atomic(reverse_decisions)
    for delta, version in enumerate(("2", "3", "4", "4")):
        result = read(expiry + delta * TICK)
        metric, detail, fingerprint = result
        group, = metric["groups"]
        assert (group["numerator"], group["denominator"], metric["gaps"]) == (str(int(approved)), "1", [])
        assert fingerprint
        assert [r["version"] for r in detail["records"][0]["sources"]
                if r["resource"] == "expiring_entitlement"] == [version]
        if delta < 2:
            assert result == (before, expired)[delta]


@pytest.mark.parametrize("fault", ["foreign", "middle", "latest", "contract", "time", "duplicate", "decision",
                                   "sequence", "customer", "valid_until", "state"])
def test_m02_unverified_history(expiry_history, fault):
    exercise, read, repo, _, expiry = expiry_history
    exercise()

    def corrupt(state):
        for key, event in list(state.outbox.items()):
            if event.event_type != "entitlement.changed":
                continue
            if event.aggregate_version == {"middle": 3, "latest": 4}.get(fault, 2):
                if fault in ("foreign", "middle", "latest"):
                    del state.outbox[key]
                    state.outbox["foreign", event.event_id] = replace(event, tenant_id="foreign")
                elif fault in ("contract", "customer"):
                    event.payload[f"{fault}_id"] = "other"
                elif fault == "valid_until":
                    event.payload["valid_until"] = (expiry + TICK).isoformat()
                elif fault == "sequence":
                    state.outbox[key] = replace(event, sequence_no=2)
                elif fault == "state":
                    event.payload["state"] = "expired"
                elif fault == "time":
                    state.outbox[key] = replace(event, occurred_at=expiry + TICK)
                elif fault == "duplicate":
                    state.outbox[key[0], "duplicate"] = replace(event, event_id="duplicate")
                else:
                    del state.entitlement_decisions[key[0], event.payload["decision_id"]]

    repo.atomic(corrupt)
    metric, detail, _ = read(expiry)
    assert metric["gaps"] and metric["gaps"] == detail["gaps"]
    assert metric["groups"][0]["value"] is None
    row, = detail["records"]
    assert row["denominator"] == "1"
    assert all(r["module"] != "M02" for r in row["sources"])
    assert sum(r["resource"] == "source_decision" for r in row["sources"]) == 2
