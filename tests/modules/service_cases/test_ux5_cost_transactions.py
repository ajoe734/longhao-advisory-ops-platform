"""UC-14 cost history and source consistency across M13 transactions."""
from dataclasses import replace
from decimal import Decimal

import pytest

from modules.service_cases.domain import ConflictError, DependencyUnavailableError, ForbiddenError, NotFoundError
from modules.service_cases.repository import InMemoryRepository
from modules.service_cases.service import ServiceCaseService
from tests.modules.service_cases.conftest import CUSTOMER_ID_TWO, OTHER_TENANT
from tests.modules.service_cases.test_ux5_service_costs import Finance, RATE, activity, reader, record, service


def new_service(m13):
    """Share only the repository and ordinary adapters, with an independent finance lookup."""
    return ServiceCaseService(
        m13["repository"], m13["assets"], m13["knowledge_base"], m13["channel_bindings"],
        m13["suppression"], m13["assistant"], m13["integration_keys"],
        finance_costs=Finance(), clock=m13["clock"],
    )


def test_recreated_service_rebuilds_offline_and_interleaves_revisions(m13, service, agent, reader):
    row = record(service, agent, at=RATE.valid_from)
    case = row["case_id"]
    pool = activity(row)
    service.finance_costs.activities = (pool,)
    before = service.repository.snapshot()
    old = service.get_service_costs(reader, case).data
    assert old["total"] == "178.76"

    other = new_service(m13)
    finance = other.finance_costs
    finance.offline = True
    assert other.get_service_costs(reader, case, revision=old["revision"]).data == old
    assert not finance.calls
    with pytest.raises(DependencyUnavailableError):
        other.get_service_costs(reader, case)

    finance.offline = False
    finance.version = 2
    finance.rates = (replace(RATE, version=2, per_minute=Decimal(3)),)
    finance.activities = (replace(pool, version=2, amount=Decimal(50)),)
    current = other.get_service_costs(reader, case).data
    assert current["total"] == "155" and current["revision"] != old["revision"]
    assert service.get_service_costs(reader, case, revision=current["revision"]).data == current
    assert other.get_service_costs(reader, case, revision=old["revision"]).data == old
    with pytest.raises(ConflictError):
        service.get_service_costs(reader, case)
    assert other.get_service_costs(reader, case).data == current

    after = service.repository.snapshot()
    assert after == replace(
        before, audit_events=after.audit_events, cost_snapshots=after.cost_snapshots,
        cost_source_heads=after.cost_source_heads, cost_finance_versions=after.cost_finance_versions,
        cost_memberships=after.cost_memberships,
    )
    assert set(after.cost_snapshots) == {
        (reader.tenant_id, case, result["revision"]) for result in (old, current)
    }
    assert after.cost_source_heads and after.cost_memberships
    assert after.cost_finance_versions == {reader.tenant_id: 2}
    reads = after.audit_events[len(before.audit_events):]
    assert all(event.action == "m13.get_service_costs" for event in reads)
    assert [event.result for event in reads] == [
        "succeeded", "succeeded", "rejected", "succeeded", "succeeded", "succeeded", "rejected", "succeeded",
    ]


def abort_cost_read(service, reader, case, monkeypatch):
    before = service.repository.snapshot()
    audit = service._audit

    def abort_after_audit(state, *args):
        audit(state, *args)
        assert state.audit_events[-1].action == "m13.get_service_costs"
        assert state.audit_events[-1].result == "succeeded"
        raise RuntimeError("audit write aborted")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_audit", abort_after_audit)
        with pytest.raises(RuntimeError, match="audit write aborted"):
            service.get_service_costs(reader, case)
    assert service.repository.snapshot() == before


def test_first_read_cannot_expose_an_unaudited_revision(m13, service, agent, reader, monkeypatch):
    row = record(service, agent, at=RATE.valid_from)
    case = row["case_id"]
    service.finance_costs.activities = (activity(row),)
    # Obtain the exact digest through a successful read of the same inputs in
    # an isolated repository. The repository under test has no committed read.
    reference = new_service({**m13, "repository": InMemoryRepository()})
    reference.repository.replace_for_test(service.repository.snapshot())
    reference.finance_costs.activities = service.finance_costs.activities
    expected = reference.get_service_costs(reader, case).data
    revision = expected["revision"]

    abort_cost_read(service, reader, case, monkeypatch)
    other = new_service(m13)
    for instance in (service, other):
        with pytest.raises(NotFoundError):
            instance.get_service_costs(reader, case, revision=revision)
    assert service.get_service_costs(reader, case).data == expected
    assert other.get_service_costs(reader, case, revision=revision).data == expected
    assert not other.finance_costs.calls


def test_audit_exception_rolls_back_cost_sources_and_allows_corrected_retry(service, agent, reader, monkeypatch):
    row = record(service, agent, at=RATE.valid_from)
    case = row["case_id"]
    finance = service.finance_costs
    pool = activity(row)
    finance.activities = (pool,)
    old = service.get_service_costs(reader, case).data
    finance.version = 2
    finance.activities = (replace(pool, version=2, amount=Decimal(50)),)
    finance.rates = (replace(RATE, version=2, per_minute=Decimal(3)),)
    abort_cost_read(service, reader, case, monkeypatch)

    # A failed read cannot advance the tenant version or pin a price for the retry.
    finance.version = 1
    finance.activities, finance.rates = (pool,), (RATE,)
    assert service.get_service_costs(reader, case).data == old
    finance.version = 2
    finance.activities = (replace(pool, version=2, amount=Decimal(40)),)
    finance.rates = (replace(RATE, version=2, per_minute=Decimal(4)),)
    assert service.get_service_costs(reader, case).data["total"] == "180"


@pytest.mark.parametrize("change", [
    "rate_content", "expense_content", "rate_rollback", "expense_rollback", "finance_rollback",
    "roster_omitted", "roster_added", "performer_rate", "snapshot_completeness",
])
def test_another_instance_cannot_replace_shared_sources(m13, service, agent, reader, change):
    a = record(service, agent, at=RATE.valid_from)
    b = record(service, agent, CUSTOMER_ID_TWO, at=RATE.valid_from)
    other = new_service(m13)
    rate = replace(RATE, version=2)
    pool = replace(activity(a, b, share_labor=True), version=2)
    first = service.finance_costs
    first.version, first.rates = 2, (rate,)
    first.activities = () if change == "roster_added" else (pool,)
    service.get_service_costs(reader, a["case_id"])

    second = other.finance_costs
    second.version = 2
    second.rates, second.activities = (rate,), (pool,)
    if change in {"rate_content", "expense_content", "rate_rollback", "expense_rollback"}:
        second.version = 3
    if change == "rate_content":
        second.rates = (replace(rate, per_minute=Decimal(9)),)
    elif change == "expense_content":
        second.activities = (replace(pool, amount=Decimal(90)),)
    elif change == "rate_rollback":
        second.rates = (RATE,)
    elif change == "expense_rollback":
        second.activities = (replace(pool, version=1),)
    elif change == "finance_rollback":
        second.version = 1
    elif change == "roster_omitted":
        second.activities = ()
    elif change == "performer_rate":
        second.rates = (replace(rate, source_id="rate-B"),)
    elif change == "snapshot_completeness":
        second.complete = False

    case = a["case_id"] if change == "snapshot_completeness" else b["case_id"]
    before = service.repository.snapshot()
    with pytest.raises(ConflictError) as conflict:
        other.get_service_costs(reader, case)
    assert conflict.value.code == "cost_source_conflict"
    after = service.repository.snapshot()
    assert after.audit_events[-1].reason_code == "cost_source_conflict"
    assert replace(after, audit_events=after.audit_events[:-1]) == before
    second.complete = True
    second.version, second.rates, second.activities = first.version, first.rates, first.activities
    result = other.get_service_costs(reader, case).data
    assert result["total"] == ("78.75" if change == "roster_added" else "89.38")


def test_new_instance_rechecks_scope_and_tenant_before_current_or_historical_reads(m13, service, agent, reader):
    local = record(service, agent, at=RATE.valid_from)
    foreign = record(service, replace(agent, tenant_id=OTHER_TENANT), at=RATE.valid_from)
    service.finance_costs.version = 2
    original = service.get_service_costs(reader, local["case_id"]).data
    other = new_service(m13)
    revoked = replace(reader, scopes=frozenset())
    foreign_reader = replace(reader, tenant_id=OTHER_TENANT)
    for revision in (None, original["revision"]):
        with pytest.raises(ForbiddenError):
            other.get_service_costs(revoked, local["case_id"], revision=revision)
        with pytest.raises(NotFoundError):
            other.get_service_costs(foreign_reader, local["case_id"], revision=revision)
    with pytest.raises(NotFoundError):
        other.get_service_costs(foreign_reader, foreign["case_id"], revision=original["revision"])
    assert not other.finance_costs.calls
    other.finance_costs.rates = (replace(RATE, per_minute=Decimal(1)),)
    external = other.get_service_costs(foreign_reader, foreign["case_id"]).data
    assert external["total"] == "35" and external["finance_version"] == 1
    assert service.get_service_costs(foreign_reader, foreign["case_id"], revision=external["revision"]).data == external
    assert other.get_service_costs(reader, local["case_id"], revision=original["revision"]).data == original
