"""UC-21-H / S21.4 — cost evidence at one fixed snapshot."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import http as platform_http
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from modules.analytics.cost_statement_port import SyntheticWorldCostStatementPort
from modules.analytics.domain import TAIPEI, CostStatement, Period
from modules.analytics.mock_facts import MockFacts
from modules.analytics.module_facts import ModuleFacts
from modules.analytics.service import AnalyticsService
from qa.test_ux_v4_analytics import PATH, QUERY, auth, index, read


FINANCE = PERSONAS_BY_KEY["finance-operator"].principal()
TENANT = str(FINANCE.tenant_id)
AS_OF = "2026-12-12T10:20:00Z"
NOW = datetime.fromisoformat(AS_OF)
ARGS = QUERY["period_start"], QUERY["period_end"], QUERY["mode"], AS_OF
PERIOD = Period.parse(*ARGS[:2], AS_OF, NOW)
METRIC = "service_cost_per_customer"
DETAIL = f"/metrics/{METRIC}/records"
GAP = "成本紀錄缺少截止前有效來源證據，無法分攤。"
COSTS = MockFacts(TENANT).economy(TENANT, PERIOD).costs
LABOR = next(c for c in COSTS if c.category == "labor")


class LocalCosts(MockFacts):
    costs = COSTS

    def economy(self, tenant, period):
        data = super().economy(tenant, period)
        return replace(data, costs=self.costs) if data.costs else data


def with_labor(*rows):
    pos = COSTS.index(LABOR)
    return (*COSTS[:pos], *rows, *COSTS[pos + 1:])


def snapshot(costs):
    facts = LocalCosts(TENANT)
    facts.costs = costs
    service = AnalyticsService(facts, facts, clock=lambda: NOW)
    return (service.economics(FINANCE, *ARGS), index(service.view(FINANCE, *ARGS))[METRIC],
            service.records(FINANCE, METRIC, *ARGS, None, 0, 20))


def assert_gap(result, gap=GAP):
    economy, metric, detail = result
    assert economy["state"] == "unavailable" and gap in economy["gaps"]
    assert economy["total_cost"] is economy["contribution"] is None
    assert economy["allocations"] == [] and set(economy["cost_totals"].values()) == {None}
    assert economy["consolidated"]["recognized"] == "5800"
    assert [row["flows"]["recognized"] for row in economy["chains"]] == ["600", "1800", "3400"]
    for row in economy["chains"]:
        assert row["total_cost"] is row["contribution"] is None
        assert set(row["costs"].values()) == {None}
    assert metric["state"] == "unavailable" and metric["groups"] == []
    assert metric["value"] is metric["numerator"] is metric["denominator"] is None
    assert metric["gaps"] == detail["gaps"] == [gap]
    assert detail["records"] == [] and detail["total"] == 0


def test_empty_labor_version():
    assert_gap(snapshot(with_labor(replace(LABOR, evidence=replace(LABOR.evidence, version="")))))


@pytest.mark.parametrize("changes", [
    {"module": " "}, {"resource": "\t"}, {"id": ""}, {"id": None},
    {"version": "  "}, {"version": None}, {"at": None},
    {"at": NOW.replace(tzinfo=None)}, {"at": NOW + timedelta(microseconds=1)},
])
def test_unproven_source_preserves_independent_ledger(changes):
    bad = replace(LABOR, evidence=replace(LABOR.evidence, **changes))
    result = snapshot(with_labor(bad))
    assert_gap(result)
    assert result[0]["consolidated"] == snapshot(COSTS)[0]["consolidated"]


def test_missing_document_cannot_introduce_a_foreign_currency():
    assert_gap(snapshot(with_labor(replace(LABOR, evidence=None, currency="USD"))))


@pytest.mark.parametrize("amount", [Decimal("170"), Decimal("0")])
def test_cutoff_same_instant_replayed_once_and_zero_is_proven(amount):
    row = replace(LABOR, amount=amount, evidence=replace(LABOR.evidence, at=NOW))
    replay = replace(row, id="reimport", evidence=replace(row.evidence, at=NOW.astimezone(TAIPEI)))
    single = snapshot(with_labor(row))
    assert snapshot(with_labor(row, replay)) == snapshot(with_labor(replay, row)) == single
    economy, metric, detail = single
    assert economy["state"] == "complete" and economy["cost_totals"]["labor"] == str(amount)
    assert economy["contribution"] == ("4999.99" if amount else "5169.99")
    assert sum(item["category"] == "labor" for item in economy["allocations"]) == 1
    assert metric["state"] == "segmented" and detail["total"] == 3
    for record in detail["records"]:
        sources = [s for s in record["sources"] if s["id"] == LABOR.evidence.id]
        assert len(sources) == int(record["group"] != "online_model")


@pytest.mark.parametrize("other", [
    replace(LABOR, id="alias", amount=Decimal("1")),
    replace(LABOR, id="alias", evidence=replace(LABOR.evidence, version="changed")),
    replace(LABOR, evidence=replace(LABOR.evidence, id="different-document")),
    replace(LABOR, evidence=replace(LABOR.evidence, at=None)),
    replace(LABOR, id="alias", evidence=replace(LABOR.evidence, version="")),
])
def test_reversing_disputed_imports_never_restores_costs(other):
    result = snapshot(with_labor(LABOR, other))
    assert snapshot(with_labor(other, LABOR)) == result
    gap = GAP if not other.evidence.at or not other.evidence.version else "同一來源識別碼出現不同金額或歸屬，待對帳。"
    assert_gap(result, gap)


def test_http_evidence_recovery_permissions_and_tenant_isolation(monkeypatch):
    class OtherTenant(SyntheticAuthenticator):
        _principals = {**SyntheticAuthenticator._principals,
                       "Bearer synthetic-foreign": replace(FINANCE, tenant_id=uuid4())}

    runtime = PlatformRuntime.bootstrap(authenticator=OtherTenant())
    world = existing_world(runtime)
    facts = LocalCosts(TENANT)
    monkeypatch.setattr(platform_http, "MockFacts", lambda tenant: facts)
    # The host wiring (http.py) injects no cost_statement_source yet -- that
    # production wiring is this card's documented, deferred gap. Exercising
    # the "module_data" mode's cost-statement behaviour through the real
    # HTTP app therefore requires the same explicit, test-only injection
    # this card requires everywhere else: construct the live ModuleFacts
    # with SyntheticWorldCostStatementPort injected, rather than relying on
    # an implicit default inside ModuleFacts itself (removed by this card).
    monkeypatch.setattr(platform_http, "ModuleFacts",
                        lambda world, store: ModuleFacts(world, store, cost_statement_source=SyntheticWorldCostStatementPort(world)))
    client = TestClient(platform_http.create_app(runtime))
    query = {**QUERY, "as_of": AS_OF}
    routes = ("/service-economics", "/metrics", DETAIL)

    def reads(mode):
        economy, overview, detail = (read(client, path, "finance-operator", **{**query, "mode": mode})
                                     for path in routes)
        assert economy["period"] == overview["period"] == detail["period"] == PERIOD.view()
        return economy, index(overview)[METRIC], detail

    def state():
        return (runtime.store.audits(), runtime.store.outbox(),
                world.modules["M14"].repository.read(lambda data: data),
                world.modules["M10"].repository.read(lambda data: data))

    before = deepcopy(state())
    baseline = reads(QUERY["mode"])
    assert baseline[0]["contribution"] == "4999.99"
    facts.costs = with_labor(replace(LABOR, evidence=replace(LABOR.evidence, version="")))
    assert_gap(reads(QUERY["mode"]))
    for route in routes:
        path = PATH + route
        assert client.get(path, params=query, headers=auth("member-a")).status_code == 403
        forged = {**auth("finance-operator"), "X-Tenant-Id": str(uuid4())}
        assert client.get(path, params=query, headers=forged).status_code == 400
        foreign = client.get(path, params=query, headers={"Authorization": "Bearer synthetic-foreign"})
        assert foreign.status_code == 200 and GAP not in foreign.text
        data = foreign.json()
        if route == DETAIL:
            assert data["records"] == []
        elif route == "/metrics":
            assert index(data)[METRIC]["groups"] == []
        else:
            assert data["entries"] == data["allocations"] == [] and data["consolidated"]["recognized"] is None

    statement = CostStatement(TENANT, PERIOD.start, PERIOD.end, NOW, "local-v1", frozenset(), facts.costs)
    world.modules["M14"].services["analytics_cost_statement"] = statement
    economy, metric, detail = reads("module_data")
    assert GAP in economy["gaps"] and economy["contribution"] is None and not economy["allocations"]
    assert metric["gaps"] == detail["gaps"] == [GAP]
    assert metric["state"] == "unavailable" and detail["records"] == []
    facts.costs = COSTS
    assert reads(QUERY["mode"]) == baseline
    assert state() == before
