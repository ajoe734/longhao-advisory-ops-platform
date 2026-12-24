"""UC-21-H / S21.4: one cost statement must support both summary and drill-down."""
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.analytics.cost_statement_port import SyntheticWorldCostStatementPort
from modules.analytics.domain import CostStatement, Period
from modules.analytics.mock_facts import VERSION, MockFacts
from modules.analytics.module_facts import ModuleFacts
from modules.analytics.service import CATEGORIES, AnalyticsService
from qa.test_ux_v4_analytics import QUERY, index


METRIC = "service_cost_per_customer"
FINANCE = PERSONAS_BY_KEY["finance-operator"].principal()
TENANT = str(FINANCE.tenant_id)
CUTOFF = datetime.fromisoformat("2026-12-12T10:20:00.123456Z")
PERIOD = Period.parse(QUERY["period_start"], QUERY["period_end"], None, CUTOFF)
MISSING = "五類必要成本尚未完整歸集。"


class LocalCosts(MockFacts):
    """Vary only this reader's cost inputs, including the replayed research document."""

    def __init__(self):
        super().__init__(TENANT)
        self.costs = super().economy(TENANT, PERIOD).costs

    def economy(self, tenant, period):
        return replace(super().economy(tenant, period), costs=self.costs)


def snapshot(service, mode=QUERY["mode"], version=VERSION):
    args = QUERY["period_start"], QUERY["period_end"], mode, PERIOD.view()["as_of"]
    overview = service.view(FINANCE, *args)
    metric = index(overview)[METRIC]
    detail = service.records(FINANCE, METRIC, *args, None, 0, 20)
    economics = service.economics(FINANCE, *args)
    assert overview["period"] == detail["period"] == economics["period"] == PERIOD.view()
    assert overview["mode"] == detail["mode"] == economics["mode"] == mode
    assert overview["metric_version"] == detail["metric_version"] == economics["metric_version"]
    assert detail["metric"] == METRIC
    assert metric["source_version"] == detail["source_version"] == version
    assert metric["gaps"] == detail["gaps"]
    return metric, detail, economics


def assert_unavailable(metric, detail, gap):
    assert metric["state"] == "unavailable" and metric["gaps"] == [gap]
    assert metric["value"] is metric["numerator"] is metric["denominator"] is None
    assert metric["groups"] == [] and metric["observations"] == 0
    assert detail["records"] == [] and detail["total"] == 0 and detail["next_offset"] is None


@pytest.mark.parametrize("missing", CATEGORIES)
def test_missing_category_withholds_all_chains_until_restored_at_same_snapshot(missing):
    facts = LocalCosts()
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    complete = facts.costs
    before = snapshot(service)
    assert before[0]["state"] == "segmented"

    facts.costs = tuple(cost for cost in complete if cost.category != missing)
    metric, detail, economics = snapshot(service)
    assert_unavailable(metric, detail, MISSING)
    assert economics["state"] == "unavailable" and economics["gaps"] == [MISSING]
    assert economics["total_cost"] is None and economics["contribution"] is None
    assert economics["consolidated"]["recognized"] == "5800"
    assert {chain["id"]: chain["flows"]["recognized"] for chain in economics["chains"]} == {
        "online_model": "600", "standard_advisory": "1800", "guided_member": "3400",
    }

    # A group selected before the gap cannot expose a subtotal through a stale drill request.
    with pytest.raises(PlatformError, match="ANALYTICS_GROUP_NOT_FOUND") as error:
        service.records(FINANCE, METRIC, QUERY["period_start"], QUERY["period_end"], QUERY["mode"],
                        detail["period"]["as_of"], "guided_member", 0, 20)
    assert error.value.status == 404

    facts.costs = complete
    assert snapshot(service) == before


def test_labor_after_the_cutoff_does_not_complete_the_statement():
    facts = LocalCosts()
    later = CUTOFF + timedelta(microseconds=1)
    facts.costs = tuple(replace(cost, at=later, evidence=replace(cost.evidence, at=later))
                        if cost.category == "labor" else cost for cost in facts.costs)
    metric, detail, _ = snapshot(AnalyticsService(facts, facts, clock=lambda: CUTOFF))
    assert_unavailable(metric, detail, MISSING)


@pytest.mark.parametrize("labor, total, standard, guided", [
    ("170", "800.01", "238.33", "156.665"),
    ("0", "630.01", "153.33", "114.165"),
])
def test_complete_statement_keeps_explicit_zero_labor_evidence(labor, total, standard, guided):
    facts = LocalCosts()
    facts.costs = tuple(replace(cost, amount=Decimal(labor)) if cost.category == "labor" else cost
                        for cost in facts.costs)
    metric, detail, economics = snapshot(AnalyticsService(facts, facts, clock=lambda: CUTOFF))
    assert economics["state"] == "complete" and economics["total_cost"] == total
    assert economics["cost_totals"]["labor"] == labor
    assert metric["state"] == "segmented" and metric["gaps"] == []
    groups = {group["key"]: group for group in metric["groups"]}
    assert {key: row["value"] for key, row in groups.items()} == {
        "online_model": "124.175", "standard_advisory": standard, "guided_member": guided,
    }
    assert detail["total"] == len(detail["records"]) == 3
    assert {row["group"] for row in detail["records"]} == groups.keys()
    for row in detail["records"]:
        group = groups[row["group"]]
        assert group["state"] == "complete" and group["gaps"] == []
        assert row["state"] == "observed"
        assert (row["numerator"], row["denominator"]) == (group["numerator"], group["denominator"])
        if row["group"] != "online_model":
            assert any(source["id"] == "labor-log-1" for source in row["sources"])


def test_module_facts_rejects_missing_labor_before_reconciling_service_members():
    runtime = PlatformRuntime.bootstrap()
    world = existing_world(runtime)
    mock = MockFacts(TENANT)
    costs = tuple(cost for cost in mock.economy(TENANT, PERIOD).costs if cost.category != "labor")
    statement = CostStatement(TENANT, PERIOD.start, PERIOD.end, CUTOFF, "local-m14-v1", frozenset(), costs)
    world.modules["M14"].services["analytics_cost_statement"] = statement
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=SyntheticWorldCostStatementPort(lambda: world))
    service = AnalyticsService(facts, mock, clock=lambda: CUTOFF)
    metric, detail, economics = snapshot(service, "module_data", statement.version)
    assert_unavailable(metric, detail, "期間成本來源不完整或相互衝突。")
    assert economics["state"] == "unavailable" and MISSING in economics["gaps"]
