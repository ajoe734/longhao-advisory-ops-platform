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
from modules.analytics.domain import TAIPEI, CostStatement, Period
from modules.analytics.mock_facts import MockFacts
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
