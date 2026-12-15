"""UC-21-H / S21.4: the real M14 analytics read model, not a UI-side assumption.

AnalyticsWorkbench.tsx trusts that pinning as_of/mode/metric_version on a follow-up call
reproduces the parent snapshot, and that an "unavailable" cost state never coexists with a
real contribution number. Both are backend contracts, not frontend inventions; this module
proves them against the real AnalyticsService/MockFacts path (python -m pytest -q
tests/modules/analytics), independently of the jsdom-mocked UI probes in
ux5-snapshot-consistency.test.mjs.
"""
from dataclasses import replace
from datetime import timedelta

from qa.test_ux_v4_analytics import PATH, QUERY, auth, frozen_mock, index, read  # noqa: F401 (frozen_mock fixture)
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY


def test_same_as_of_replays_identical_drill_records_and_matches_summary_source_version(frozen_mock):
    client = frozen_mock
    overview = read(client, "/metrics", "finance-operator", **QUERY)
    metric = index(overview)["automatic_reconciliation_rate"]
    query = {**QUERY, "as_of": overview["period"]["as_of"]}
    first = read(client, "/metrics/automatic_reconciliation_rate/records", "finance-operator", **query)
    second = read(client, "/metrics/automatic_reconciliation_rate/records", "finance-operator", **query)
    assert first == second, "the same pinned as_of must replay byte-identical records"
    assert first["period"] == overview["period"]
    assert first["mode"] == overview["mode"] == QUERY["mode"]
    assert first["metric_version"] == overview["metric_version"]
    assert first["metric"] == "automatic_reconciliation_rate"
    assert first["source_version"] == metric["source_version"]


def test_missing_one_cost_category_nulls_contribution_everywhere_but_keeps_recognized_revenue():
    from modules.analytics.mock_facts import START, MockFacts
    from modules.analytics.service import AnalyticsService

    class MissingLabor(MockFacts):
        def economy(self, tenant, period):
            data = super().economy(tenant, period)
            return replace(data, costs=tuple(cost for cost in data.costs if cost.category != "labor"))

    principal = PERSONAS_BY_KEY["finance-operator"].principal()
    facts = MissingLabor(str(principal.tenant_id))
    result = AnalyticsService(facts, facts, clock=lambda: START + timedelta(days=31)).economics(
        principal, QUERY["period_start"], QUERY["period_end"], QUERY["mode"], None)

    assert result["gaps"], "a short allocation must be surfaced as a gap, not silently zeroed"
    assert result["state"] == "unavailable"
    assert result["total_cost"] is None and result["contribution"] is None
    assert all(chain["total_cost"] is None and chain["contribution"] is None for chain in result["chains"])
    assert all(all(amount is None for amount in chain["costs"].values()) for chain in result["chains"])
    # Recognized revenue is independently sourced from the ledger, not the cost allocation, so
    # a missing cost category must not blank out income the platform already has solid evidence for.
    assert result["consolidated"]["recognized"] == "5800"
    assert all(chain["flows"]["recognized"] is not None for chain in result["chains"])
