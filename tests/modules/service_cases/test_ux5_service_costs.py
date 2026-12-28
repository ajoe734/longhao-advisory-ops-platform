"""UC-14 cost evidence uses the real M13 commands and read authorization."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from modules.service_cases.costs import CostEvidence
from modules.service_cases.domain import ConflictError, DependencyUnavailableError, ForbiddenError, NotFoundError, wire_time
from modules.service_cases.fulfillment import ContractServiceReference
from modules.service_cases.ports import ActivityCost, AllocationWeight, FinanceCosts, LaborRate
from tests.modules.service_cases.conftest import (
    AGENT, CUSTOMER_ID, CUSTOMER_ID_TWO, NOW, OTHER_TENANT, TENANT, create_case,
)


class Contracts:
    is_fake = True

    def __init__(self):
        self.services = {}

    def contracted_service(self, tenant_id, customer_id, contract_id, at, contract_service_id=None):
        return self.services.get((tenant_id, customer_id, contract_id, contract_service_id))


def record(service, actor, customer=CUSTOMER_ID, *, minutes=35, at=NOW):
    contract, line, entitlement = (str(uuid4()) for _ in range(3))
    service.service_evidence.services[actor.tenant_id, customer, contract, line] = ContractServiceReference(
        line, entitlement,
    )
    case = create_case(
        service, actor, f"case-{line}", customer_id=customer, category="contract",
        service_origin="annual_review", contract_id=contract, contract_service_id=line,
    ).data
    return service.record_service_fulfillment(
        actor, case["id"], {
            "occurred_at": wire_time(at), "minutes_spent": minutes, "outcome": "review_completed",
            "outcome_summary": "private notes",
        }, expected_version=case["version"], idempotency_key=f"work-{line}",
    ).data


RATE = LaborRate("rate-A", 1, AGENT, NOW - timedelta(days=1), NOW, Decimal("2.25"), True)


class Finance:
    is_fake = True

    def __init__(self):
        self.calls = []
        self.version = 1
        self.rates = (RATE,)
        self.activities = ()
        self.complete = True
        self.offline = False

    def lookup(self, tenant_id, targets):
        self.calls.append((tenant_id, targets))
        if self.offline:
            raise TimeoutError()
        return FinanceCosts(tenant_id, self.version, targets, "TWD", self.rates, self.activities, self.complete)


@pytest.fixture
def service(m13):
    service = m13["service"]
    service.service_evidence = Contracts()
    service.finance_costs = Finance()
    return service


@pytest.fixture
def reader(supervisor):
    return replace(supervisor, scopes=frozenset({"service_cost:read"}))


def activity(*records, amount="100.01", share_labor=False):
    return ActivityCost(
        "event-A", "expense-A", 1, "attendance-v1", Decimal(amount),
        tuple(AllocationWeight(row["id"], 1, 1) for row in records), share_labor, True,
    )


def test_actual_labor_uses_performer_work_time_and_service_line(service, agent, reader):
    # The approved rate expired between the work and its recording.
    row = record(service, agent, at=RATE.valid_from)
    result = service.get_service_costs(reader, row["case_id"]).data
    assert result["status"] == "actual" and result["currency"] == "TWD"
    assert result["customer_id"] == CUSTOMER_ID
    assert Decimal(result["total"]) == Decimal("78.75")
    item, = result["items"]
    assert item["fulfillment_id"] == row["id"] and item["version"] == 1
    for key in ("contract_id", "contract_service_id", "entitlement_id", "performed_by", "occurred_at", "minutes_spent"):
        assert item[key] == row[key]
    assert item["rate"] == {
        "source_id": RATE.source_id, "version": 1, "per_minute": "2.25",
        "valid_from": wire_time(RATE.valid_from), "valid_until": wire_time(RATE.valid_until),
    }
    assert Decimal(item["labor"]) == Decimal("78.75") and item["allocations"] == []
    assert "private notes" not in repr(result) + repr(service.finance_costs.calls)


def test_two_customers_never_receive_the_full_activity_or_shared_hour_twice(service, agent, reader):
    first, second = (
        record(service, agent, customer, at=RATE.valid_from, minutes=60)
        for customer in (CUSTOMER_ID, CUSTOMER_ID_TWO)
    )
    pool = activity(first, second, share_labor=True)
    service.finance_costs.activities = (pool, pool)
    results = [service.get_service_costs(reader, row["case_id"]).data for row in (first, second)]
    assert sum(Decimal(r["total"]) for r in results) == Decimal("235.01")
    for result, other in zip(results, (second, first)):
        item, = result["items"]
        assert Decimal(item["labor"]) == Decimal("67.50")
        allocation, = item["allocations"]
        assert Decimal(allocation["share"]) == Decimal("50.005")
        assert allocation["weight"] == 1 and allocation["denominator"] == 2
        assert allocation["activity_id"] == pool.activity_id and allocation["source_id"] == pool.source_id
        assert allocation["version"] == 1 and allocation["policy_version"] == pool.policy_version
        assert other["id"] not in repr(result) and other["contract_id"] not in repr(result)


@pytest.mark.parametrize("rates", [
    (), (replace(RATE, approved=False),), (replace(RATE, per_minute=None),),
    (replace(RATE, actor_id=str(uuid4())),), (replace(RATE, valid_from=NOW + timedelta(days=1),
                                                        valid_until=NOW + timedelta(days=2)),),
])
def test_missing_or_unapproved_price_is_unknown(service, agent, reader, rates):
    row = record(service, agent, at=RATE.valid_from)
    service.finance_costs.rates = rates
    data = service.get_service_costs(reader, row["case_id"]).data
    assert data["status"] == "unknown" and "missing_approved_rate" in data["gaps"]
    assert data["total"] is None and data["items"][0]["labor"] is None


def test_half_open_boundary_and_explicit_zero(service, agent, reader):
    row = record(service, agent, at=RATE.valid_until)
    finance = service.finance_costs
    assert service.get_service_costs(reader, row["case_id"]).data["total"] is None
    finance.version += 1
    finance.rates += (replace(RATE, source_id="zero", valid_from=NOW, valid_until=NOW + timedelta(days=1),
                              per_minute=Decimal(0)),)
    result = service.get_service_costs(reader, row["case_id"]).data
    assert result["status"] == "actual" and result["total"] == "0"


@pytest.mark.parametrize("rates", [
    (RATE, replace(RATE, version=2)), (RATE, replace(RATE, per_minute=Decimal(10))),
    (RATE, replace(RATE, source_id="overlap")), (replace(RATE, version=True),),
    (replace(RATE, per_minute=0.01),), (replace(RATE, per_minute=Decimal("-1")),),
    (replace(RATE, per_minute=Decimal("0.0000001")),), (replace(RATE, per_minute=Decimal("NaN")),),
    (replace(RATE, valid_until=NOW.replace(tzinfo=None)),),
])
def test_conflicting_or_invalid_rates_cannot_be_selected(service, agent, reader, rates):
    row = record(service, agent, at=RATE.valid_from)
    service.finance_costs.rates = rates
    with pytest.raises(ConflictError) as error:
        service.get_service_costs(reader, row["case_id"])
    assert error.value.code == "cost_source_conflict"


@pytest.mark.parametrize("problem", ["denominator", "weights", "policy", "approval", "amount", "incomplete"])
def test_missing_activity_basis_cannot_be_billed_in_full(service, agent, reader, problem):
    row = record(service, agent, at=RATE.valid_from)
    pool = activity(row, share_labor=True)
    finance = service.finance_costs
    overrides = {
        "denominator": {"weights": (replace(pool.weights[0], weight=0),)},
        "weights": {"weights": ()}, "policy": {"policy_version": ""},
        "approval": {"approved": False}, "amount": {"amount": None}, "incomplete": {},
    }
    finance.activities = (replace(pool, **overrides[problem]),)
    finance.complete = problem != "incomplete"
    result = service.get_service_costs(reader, row["case_id"]).data
    assert result["status"] == "unknown" and result["total"] is None
    if problem in ("denominator", "weights"):
        assert "zero_denominator" in result["gaps"]
    if problem != "incomplete":
        assert "incomplete_allocation" in result["gaps"]


def test_distribution_conserves_six_decimal_units_even_with_reordered_duplicate_inputs(service, agent, reader):
    rows = [record(service, agent, str(uuid4()), at=RATE.valid_from) for _ in range(3)]
    pool = activity(*rows, amount="2.000001")
    a, b, c = pool.weights
    pool = replace(pool, weights=(b, a, replace(c, weight=2), a))
    finance = service.finance_costs
    finance.rates = (RATE, RATE)
    finance.activities = (pool, replace(pool, weights=tuple(reversed(pool.weights))))
    results = [service.get_service_costs(reader, row["case_id"]).data for row in rows]
    shares = [Decimal(result["items"][0]["allocations"][0]["share"]) for result in results]
    assert shares == [Decimal("0.5"), Decimal("0.5"), Decimal("1.000001")]
    assert sum(Decimal(result["total"]) for result in results) == Decimal("238.250001")


@pytest.mark.parametrize("problem", ["version", "work", "duplicate", "expense", "activity", "labor", "negative"])
def test_conflicting_shared_sources_fail_closed(service, agent, reader, problem):
    a = record(service, agent, at=RATE.valid_from)
    b = record(service, agent, CUSTOMER_ID_TWO, at=RATE.valid_from, minutes=17)
    pool = activity(a, b)
    x, y = pool.weights
    service.finance_costs.activities = {
        "version": (pool, replace(pool, version=2)),
        "work": (replace(pool, weights=(x, replace(y, version=2))),),
        "duplicate": (replace(pool, weights=(x, y, replace(y, weight=2))),),
        "expense": (pool, replace(pool, activity_id="other")),
        "activity": (pool, replace(pool, source_id="other")),
        "labor": (replace(pool, share_labor=True),),
        "negative": (replace(pool, weights=(x, replace(y, weight=-1))),),
    }[problem]
    with pytest.raises(ConflictError):
        service.get_service_costs(reader, a["case_id"])


def test_same_expense_version_cannot_shrink_to_one_member_on_next_case(service, agent, reader):
    a, b = (record(service, agent, customer, at=RATE.valid_from) for customer in (CUSTOMER_ID, CUSTOMER_ID_TWO))
    finance = service.finance_costs
    pool = activity(a, b)
    finance.activities = (pool,)
    original = service.get_service_costs(reader, a["case_id"]).data
    finance.activities = (activity(b),)
    with pytest.raises(ConflictError):
        service.get_service_costs(reader, b["case_id"])
    finance.activities = (pool,)
    other = service.get_service_costs(reader, b["case_id"]).data
    assert sum(Decimal(result["total"]) for result in (original, other)) == Decimal("257.51")


def test_same_rate_version_cannot_be_repriced_between_lookups(service, agent, reader):
    row = record(service, agent, at=RATE.valid_from)
    first = service.get_service_costs(reader, row["case_id"]).data
    finance = service.finance_costs
    finance.version += 1
    finance.rates = (replace(RATE, per_minute=Decimal("100")),)
    with pytest.raises(ConflictError):
        service.get_service_costs(reader, row["case_id"])
    finance.rates = (RATE,)
    finance.version -= 1
    assert service.get_service_costs(reader, row["case_id"]).data == first


def test_rebuild_original_evidence_after_repricing_and_added_fulfillment(service, agent, reader):
    row = record(service, agent, at=RATE.valid_from)
    case_id = row["case_id"]
    finance = service.finance_costs
    pool = activity(row)
    finance.activities = (pool,)
    before = service.repository.snapshot()
    old = service.get_service_costs(reader, case_id).data
    assert service.get_service_costs(reader, case_id).data == old
    assert old["total"] == "178.76"
    finance.version = 2
    finance.rates = (replace(RATE, version=2, per_minute=Decimal("3")),)
    finance.activities = (replace(pool, version=2, policy_version="attendance-v2", amount=Decimal(50)),)
    updated = service.get_service_costs(reader, case_id).data
    assert updated["total"] == "155" and updated["finance_version"] == 2
    assert old["revision"] != updated["revision"]
    assert updated["items"][0]["rate"]["version"] == 2
    assert updated["items"][0]["allocations"][0]["policy_version"] == "attendance-v2"
    after = service.repository.snapshot()
    assert before.fulfillments == after.fulfillments and before.cases == after.cases
    assert before.idempotency == after.idempotency and before.outbox == after.outbox
    assert [event.action for event in after.audit_events[len(before.audit_events):]] == ["m13.get_service_costs"] * 3

    service.record_service_fulfillment(
        agent, case_id, {"occurred_at": wire_time(NOW - timedelta(minutes=1)), "minutes_spent": 10,
                         "outcome": "review_completed", "outcome_summary": "additional work"},
        expected_version=2, idempotency_key="another-fulfillment",
    )
    assert service.get_service_costs(reader, case_id).data["total"] == "185"
    finance.offline = True
    for earlier in (old, updated):
        assert service.get_service_costs(reader, case_id, revision=earlier["revision"]).data == earlier
    with pytest.raises(DependencyUnavailableError):
        service.get_service_costs(reader, case_id)
    finance.offline = False
    finance.version = 1
    with pytest.raises(ConflictError):
        service.get_service_costs(reader, case_id)


def test_replay_of_original_command_does_not_add_time_or_cost(service, agent, reader):
    work = record(service, agent, at=RATE.valid_from)
    original = service.get_service_costs(reader, work["case_id"]).data
    body = {key: work[key] for key in ("occurred_at", "minutes_spent", "outcome", "outcome_summary")}
    key = f"work-{work['contract_service_id']}"
    replay = service.record_service_fulfillment(
        agent, work["case_id"], body, expected_version=1, idempotency_key=key,
    )
    assert replay.idempotency_replayed and replay.data == work
    with pytest.raises(ConflictError):
        service.record_service_fulfillment(
            agent, work["case_id"], {**body, "minutes_spent": 70}, expected_version=1, idempotency_key=key,
        )
    assert service.get_service_costs(reader, work["case_id"]).data == original
    state = service.repository.snapshot()
    events = [event for event in state.outbox.values() if event.event_type == "support.service_fulfilled"]
    assert len(state.fulfillments) == len(events) == 1
    assert events[0].aggregate_version == original["items"][0]["version"]
    assert set(events[0].payload) == {"fulfillment_id", "case_id", "contract_service_id", "minutes_spent", "outcome"}
    assert service.list_service_fulfillments(agent, work["case_id"]).data["items"] == [work]
    assert "version" not in work and "rate" not in work and "cost" not in work


def test_current_and_historical_reads_reauthorize_before_lookup(service, agent, supervisor, reader):
    row = record(service, agent, at=RATE.valid_from)
    case_id = row["case_id"]
    other = record(service, agent, CUSTOMER_ID_TWO, at=RATE.valid_from)
    revision = service.get_service_costs(reader, case_id).data["revision"]
    for denied in (
        supervisor, replace(agent, scopes=reader.scopes), replace(reader, roles=frozenset({"finance_operator"})),
        replace(reader, roles=frozenset({"platform_admin"})), replace(reader, roles=frozenset({"analyst"})),
        replace(reader, principal_type="service"), replace(reader, principal_type="customer", customer_id=CUSTOMER_ID),
    ):
        for requested in (None, revision):
            with pytest.raises(ForbiddenError):
                service.get_service_costs(denied, case_id, revision=requested)
    for requested in (None, revision):
        with pytest.raises(NotFoundError):
            service.get_service_costs(replace(reader, tenant_id=OTHER_TENANT), case_id, revision=requested)
    with pytest.raises(NotFoundError):
        service.get_service_costs(reader, other["case_id"], revision=revision)
    with pytest.raises(NotFoundError):
        service.get_service_costs(reader, case_id, revision="0" * 64)
    assert len(service.finance_costs.calls) == 1
    audit = service.repository.snapshot().audit_events
    assert audit[-1].result == "rejected" and audit[-1].aggregate_id is None
    assert "78.75" not in repr(audit)


def test_tenant_and_target_echo_required_and_foreign_member_cannot_dilute_denominator(service, reader, agent):
    local = record(service, agent, at=RATE.valid_from)
    foreign = record(service, replace(agent, tenant_id=OTHER_TENANT), at=RATE.valid_from)
    finance = service.finance_costs
    finance.activities = (activity(local, foreign),)
    with pytest.raises(ConflictError):
        service.get_service_costs(reader, local["case_id"])
    finance.activities = ()
    lookup = finance.lookup
    finance.lookup = lambda *args: replace(lookup(*args), tenant_id=OTHER_TENANT)
    with pytest.raises(ConflictError):
        service.get_service_costs(reader, local["case_id"])
    finance.lookup = lambda tenant, refs: replace(lookup(tenant, refs), targets=(replace(refs[0], version=2),))
    with pytest.raises(ConflictError):
        service.get_service_costs(reader, local["case_id"])
    finance.lookup = lookup
    assert service.get_service_costs(reader, local["case_id"]).data["total"] == "78.75"
    finance.rates = (replace(RATE, per_minute=Decimal(1)),)
    assert service.get_service_costs(replace(reader, tenant_id=OTHER_TENANT), foreign["case_id"]).data["total"] == "35"


def test_offline_retry_and_authoritative_absence_do_not_fall_back_to_cached_costs(service, reader, agent):
    row = record(service, agent, at=RATE.valid_from)
    finance = service.finance_costs
    case_id = row["case_id"]
    service.finance_costs = None
    with pytest.raises(DependencyUnavailableError):
        service.get_service_costs(reader, case_id)
    service.finance_costs = finance
    finance.offline = True
    with pytest.raises(DependencyUnavailableError) as outage:
        service.get_service_costs(reader, case_id)
    assert outage.value.status == 503 and outage.value.retryable
    finance.offline = False
    result = service.get_service_costs(reader, case_id).data
    assert result["total"] == "78.75" and finance.calls[0] == finance.calls[1]
    lookup = finance.lookup
    finance.lookup = lambda *args: None
    missing = service.get_service_costs(reader, case_id).data
    assert missing["total"] is None and missing["status"] == "unknown"
    finance.lookup = lookup
    assert service.get_service_costs(reader, case_id).data == result
    assert len(service.repository.snapshot().fulfillments) == 1


def test_no_work_or_partial_evidence_never_returns_a_zero_total(service, reader, agent):
    empty = create_case(service, agent, "empty-work-list").data
    result = service.get_service_costs(reader, empty["id"]).data
    assert result["total"] is None and result["gaps"] == ["no_fulfillment"]
    assert not service.finance_costs.calls
    row = record(service, agent, at=RATE.valid_from)
    service.record_service_fulfillment(
        agent, row["case_id"], {"occurred_at": wire_time(NOW), "minutes_spent": 13,
                              "outcome": "review_completed", "outcome_summary": "uncosted work"},
        expected_version=2, idempotency_key="partial-rate",
    )
    data = service.get_service_costs(reader, row["case_id"]).data
    assert data["total"] is None and data["status"] == "unknown"
    assert {item["labor"] for item in data["items"]} == {"78.75", None}


@pytest.mark.parametrize("change", ["omit", "replace", "other_rate", "new_rate_version"])
def test_one_finance_revision_cannot_change_shared_labor_between_customers(service, agent, reader, change):
    a, b = (record(service, agent, customer, at=RATE.valid_from) for customer in (CUSTOMER_ID, CUSTOMER_ID_TWO))
    pool = activity(a, b, share_labor=True)
    finance = service.finance_costs
    finance.activities = (pool,)
    service.get_service_costs(reader, a["case_id"])
    if change == "omit":
        finance.activities = ()
    elif change == "replace":
        finance.activities = (replace(activity(b, share_labor=True), version=2),)
    elif change == "other_rate":
        finance.rates = (replace(RATE, source_id="rate-B", per_minute=Decimal(9)),)
    else:
        finance.rates = (replace(RATE, version=2, per_minute=Decimal(9)),)
    with pytest.raises(ConflictError):
        service.get_service_costs(reader, b["case_id"])


def test_numerically_equivalent_prices_and_reordered_basis_are_replay(service, agent, reader):
    first, second = (record(service, agent, customer, at=RATE.valid_from) for customer in (CUSTOMER_ID, CUSTOMER_ID_TWO))
    finance = service.finance_costs
    pool = activity(first, second)
    finance.activities = (pool,)
    original = service.get_service_costs(reader, first["case_id"]).data
    finance.rates = (replace(RATE, per_minute=Decimal("2.2500")),)
    finance.activities = (replace(pool, amount=Decimal("100.010000"), weights=tuple(reversed(pool.weights))),)
    assert service.get_service_costs(reader, first["case_id"]).data == original


def test_identical_work_resubmitted_with_a_new_key_cannot_double_labor(service, agent, reader):
    first = record(service, agent, at=RATE.valid_from)
    body = {key: first[key] for key in ("occurred_at", "minutes_spent", "outcome", "outcome_summary")}
    second = service.record_service_fulfillment(
        agent, first["case_id"], body, expected_version=2, idempotency_key="another-key",
    ).data
    assert first["id"] != second["id"]
    data = service.get_service_costs(reader, first["case_id"]).data
    assert data["total"] is None and "ambiguous_work_time" in data["gaps"]
    assert all(row["labor"] is None for row in data["items"])


def test_two_performers_have_separate_time_sources_and_rates(service, agent, agent_two, reader):
    first = record(service, agent, at=RATE.valid_from)
    body = {key: first[key] for key in ("occurred_at", "minutes_spent", "outcome", "outcome_summary")}
    service.record_service_fulfillment(
        agent_two, first["case_id"], body, expected_version=2, idempotency_key="second-performer",
    )
    service.finance_costs.rates += (replace(RATE, actor_id=agent_two.actor_id, source_id="rate-B",
                                            per_minute=Decimal(1)),)
    data = service.get_service_costs(reader, first["case_id"]).data
    assert data["total"] == "113.75"
    assert {item["performed_by"]: item["labor"] for item in data["items"]} == {
        AGENT: "78.75", agent_two.actor_id: "35",
    }


def test_administrative_work_may_predate_the_contract_but_never_name_another(service, agent, reader):
    """Billing work is stored without a contract until staff link one, and the stored entry never changes."""
    done = record(service, agent, at=NOW - timedelta(hours=1))
    state = service.repository.snapshot()
    case, row = state.cases[TENANT, done["case_id"]], state.fulfillments[TENANT, done["id"]]
    case.contract_service_id = None
    administrative = replace(row, contract_service_id=None, entitlement_id=None)

    def costs(entry, contract_id):
        case.contract_id = contract_id
        return CostEvidence(state).query(case, [entry], service.finance_costs, None)

    linked = row.contract_id
    for entry, contract_id in (
        (administrative, linked), (replace(administrative, contract_id=None), linked), (replace(administrative, contract_id=None), None),
    ):
        assert (costs(entry, contract_id)["status"], costs(entry, contract_id)["total"]) == ("actual", "78.75")
    for entry, contract_id in (
        (administrative, str(uuid4())), (administrative, None),  # Another contract, or one the case never had.
        (replace(row, contract_id=None), linked), (replace(row, contract_id=None), None),  # Contract work without its contract.
        (row, str(uuid4())), (replace(administrative, entitlement_id=row.entitlement_id), linked),
    ):
        with pytest.raises(ConflictError) as refused:
            costs(entry, contract_id)
        assert refused.value.code == "cost_source_conflict"


def test_a_cost_revision_read_before_the_contract_was_linked_stays_readable(service, agent, reader):
    case = create_case(service, agent, "case-late-contract", customer_id=CUSTOMER_ID, category="billing").data
    service.record_service_fulfillment(agent, case["id"], {
        "occurred_at": wire_time(NOW - timedelta(hours=1)), "minutes_spent": 35, "outcome": "request_addressed",
        "outcome_summary": "private notes",
    }, expected_version=case["version"], idempotency_key="work-late-contract")
    first = service.get_service_costs(reader, case["id"]).data
    assert (first["status"], first["total"]) == ("actual", "78.75")
    service.repository.atomic(lambda state: setattr(state.cases[TENANT, case["id"]], "contract_id", str(uuid4())))
    assert service.get_service_costs(reader, case["id"], revision=first["revision"]).data == first
    assert service.get_service_costs(reader, case["id"]).data == first
