"""UC-21-H / S21.4: the cost statement is read through an explicit, injected port.

Before this card, `ModuleFacts._statement` only ever read
`world.modules["M14"].services["analytics_cost_statement"]` -- an implicit,
magic-string lookup into SyntheticWorld's internals. There was no seam for a
caller to inject a different read-only source without reaching into that
dict. These tests exercise the explicit `CostStatementPort` contract added in
`cost_statement_port.py`: an injected source is used instead of (and takes
priority over) the SyntheticWorld registry, a failing or mismatched source
never falls back to it, and the tenant/period/as_of/version gate applies
uniformly regardless of which source supplied the candidate.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from modules.analytics.cost_statement_port import SyntheticWorldCostStatementPort, matches
from modules.analytics.domain import CostStatement, Period
from modules.analytics.module_facts import ModuleFacts
from modules.analytics.service import AnalyticsService
from qa.test_ux_v4_analytics import QUERY, index


METRIC = "service_cost_per_customer"
FINANCE = PERSONAS_BY_KEY["finance-operator"].principal()
TENANT = str(FINANCE.tenant_id)
CUTOFF = datetime.fromisoformat("2026-12-12T10:20:00.123456Z")
PERIOD = Period.parse(QUERY["period_start"], QUERY["period_end"], None, CUTOFF)
ARGS = QUERY["period_start"], QUERY["period_end"], "module_data", PERIOD.view()["as_of"]
CATEGORY_GAP = "期間成本來源不完整或相互衝突。"
M13_GAP = "尚缺完整成本清冊及可核對的同期有效服務戶。"


def bare_statement(**changes):
    """The minimal statement that clears the tenant/period/cutoff/version gate.

    Its empty category set still fails `_unit_cost`'s completeness check, so
    a successful read is distinguishable from no statement at all by gap text
    alone (CATEGORY_GAP vs M13_GAP), without seeding invoices or service members.
    """
    base = CostStatement(TENANT, PERIOD.start, PERIOD.end, CUTOFF, "explicit-port-v1", frozenset(), ())
    return replace(base, **changes)


class FakePort:
    """A read-only source that never touches SyntheticWorld -- only this object."""

    def __init__(self, result=None, *, raises=None):
        self.result = result
        self.raises = raises
        self.calls = 0

    def read(self, tenant, period):
        self.calls += 1
        if self.raises is not None:
            raise self.raises
        return self.result


def bootstrap():
    runtime = PlatformRuntime.bootstrap()
    return runtime, existing_world(runtime)


def metric_for(facts):
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    return index(service.view(FINANCE, *ARGS))[METRIC]


def assert_unknown(facts):
    metric = metric_for(facts)
    assert metric["source_version"] == "m13-fulfillment-v1"
    assert metric["gaps"] == [M13_GAP]
    assert metric["state"] == "unavailable"
    assert metric["value"] is metric["numerator"] is metric["denominator"] is None


def test_default_source_is_the_synthetic_world_adapter():
    runtime, world = bootstrap()
    facts = ModuleFacts(lambda: world, runtime.store)
    assert isinstance(facts.cost_statement_source, SyntheticWorldCostStatementPort)


def test_explicit_port_is_read_even_when_the_world_registry_disagrees():
    runtime, world = bootstrap()
    world.modules["M14"].services["analytics_cost_statement"] = bare_statement(version="world-registry-v1")
    port = FakePort(bare_statement(version="explicit-port-v1"))
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    metric = metric_for(facts)
    assert metric["source_version"] == "explicit-port-v1"
    assert metric["gaps"] == [CATEGORY_GAP]
    assert port.calls >= 1


def test_source_failure_keeps_cost_unknown_and_never_falls_back_to_world_registry():
    runtime, world = bootstrap()
    world.modules["M14"].services["analytics_cost_statement"] = bare_statement()
    port = FakePort(raises=ConnectionError("authoritative M14 provider unreachable"))
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    assert_unknown(facts)
    assert port.calls >= 1


@pytest.mark.parametrize("candidate", [
    lambda: bare_statement(tenant=str(uuid4())),
    lambda: bare_statement(start=PERIOD.start + timedelta(days=1)),
    lambda: bare_statement(end=PERIOD.end + timedelta(days=1)),
    lambda: bare_statement(recorded_at=CUTOFF + timedelta(microseconds=1)),
    lambda: bare_statement(version=""),
    lambda: None,
], ids=["wrong-tenant", "wrong-start", "wrong-end", "later-than-as-of", "missing-version", "no-source"])
def test_mismatched_or_missing_candidate_keeps_cost_unknown(candidate):
    runtime, world = bootstrap()
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=FakePort(candidate()))
    assert_unknown(facts)


def test_summary_and_drilldown_share_the_injected_sources_version_at_one_snapshot():
    runtime, world = bootstrap()
    port = FakePort(bare_statement(version="explicit-port-v1"))
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    overview = index(service.view(FINANCE, *ARGS))[METRIC]
    detail = service.records(FINANCE, METRIC, *ARGS, None, 0, 20)
    assert overview["source_version"] == detail["source_version"] == "explicit-port-v1"
    assert overview["gaps"] == detail["gaps"] == [CATEGORY_GAP]
    # Re-reading the same snapshot is idempotent: no duplicated cost, no new candidate.
    again = index(service.view(FINANCE, *ARGS))[METRIC]
    assert again == overview


@pytest.mark.parametrize("candidate, ok", [
    (lambda: bare_statement(), True),
    (lambda: bare_statement(tenant=str(uuid4())), False),
    (lambda: bare_statement(start=PERIOD.start + timedelta(days=1)), False),
    (lambda: bare_statement(end=PERIOD.end + timedelta(days=1)), False),
    (lambda: bare_statement(recorded_at=CUTOFF + timedelta(microseconds=1)), False),
    (lambda: bare_statement(version=""), False),
    (lambda: None, False),
])
def test_matches_is_the_single_tenant_period_cutoff_version_gate(candidate, ok):
    assert matches(candidate(), TENANT, PERIOD) is ok
