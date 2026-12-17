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
from decimal import Decimal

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


def test_one_pending_sample_marks_only_its_own_group_partial_not_a_sibling_group_with_the_same_ratio():
    """AnalyticsWorkbench.tsx's MetricRows must disclose a group's own completeness instead of
    trusting a bare ratio: a parent can be "segmented" (no gaps at the top) while one of its groups
    still carries a pending sample. Confirms the real AnalyticsService.view()/summarize() path can
    produce exactly that shape — S03 "partial" (2 observed/1 pending) landing on the identical 100%
    ratio as S04 "complete" (1 observed/0 pending) — so the UI fix is backed by a real backend state,
    not a UI-invented one.
    """
    from modules.analytics.domain import ZERO
    from modules.analytics.mock_facts import START, MockFacts
    from modules.analytics.service import AnalyticsService

    class PendingSecondSample(MockFacts):
        def metric(self, tenant, identifier, period, principal):
            dataset = super().metric(tenant, identifier, period, principal)
            if identifier != "same_source_upgrade_rate":
                return dataset
            samples = list(dataset.samples)
            samples[1] = replace(samples[1], numerator=ZERO, denominator=ZERO, state="pending")
            return replace(dataset, samples=tuple(samples))

    principal = PERSONAS_BY_KEY["sales-supervisor"].principal()
    facts = PendingSecondSample(str(principal.tenant_id))
    service = AnalyticsService(facts, facts, clock=lambda: START + timedelta(days=31))
    overview = service.view(principal, QUERY["period_start"], QUERY["period_end"], QUERY["mode"], None)
    metric = index(overview)["same_source_upgrade_rate"]
    assert metric["state"] == "segmented" and metric["value"] is None
    groups = {group["key"]: group for group in metric["groups"]}
    s03 = groups["S03／standard-v1／rule-2／成熟12月"]
    s04 = groups["S04／guided-v1／rule-3／成熟12月"]
    assert (s03["state"], s03["value"], s03["denominator"]) == ("partial", "1", "1")
    assert (s03["observations"], s03["pending"]) == (2, 1)
    assert (s04["state"], s04["value"], s04["denominator"]) == ("complete", "1", "1")
    assert (s04["observations"], s04["pending"]) == (1, 0)


def test_missing_labor_cost_category_is_invisible_to_the_service_cost_per_customer_groups():
    """Pins a real backend-contract asymmetry: the economics() endpoint treats a missing cost
    category as a global gap (state "unavailable", which AnalyticsWorkbench.tsx already hides
    contribution/total/chain cost for), but the "service_cost_per_customer" metric's own per-chain
    Sample rows (MockFacts.metric()) are built straight from whatever cost pieces currently exist
    and never check category completeness, so its groups keep reporting state "complete" with a
    lower, not a flagged-incomplete, number -- this asymmetry is unchanged here and would need
    mock_facts.py/service.py to fix at the source.

    AnalyticsWorkbench.tsx now resolves the user-visible symptom without touching the backend: it
    cross-checks this same-snapshot economics() response's `allocations` list (which this test
    confirms omits "labor") against the metric's TWD-unit groups, and masks a "complete" group's
    number whenever a required cost category never got allocated (see `groupCompleteness()` and
    the two "...masks those groups' numbers too" / "...does not mask..." cases in
    ux5-snapshot-consistency.test.mjs). This test documents why that cross-check is necessary --
    the metric()-level state alone cannot catch it -- not that the asymmetry itself is fixed.
    """
    from modules.analytics.mock_facts import START, MockFacts
    from modules.analytics.service import AnalyticsService

    class MissingLabor(MockFacts):
        def economy(self, tenant, period):
            data = super().economy(tenant, period)
            return replace(data, costs=tuple(cost for cost in data.costs if cost.category != "labor"))

    principal = PERSONAS_BY_KEY["finance-operator"].principal()
    facts = MissingLabor(str(principal.tenant_id))
    service = AnalyticsService(facts, facts, clock=lambda: START + timedelta(days=31))

    economics = service.economics(principal, QUERY["period_start"], QUERY["period_end"], QUERY["mode"], None)
    assert economics["state"] == "unavailable" and "五類必要成本尚未完整歸集。" in economics["gaps"]

    overview = service.view(principal, QUERY["period_start"], QUERY["period_end"], QUERY["mode"], None)
    metric = index(overview)["service_cost_per_customer"]
    assert metric["state"] == "segmented", "the metric view has no gap of its own, so it still segments cleanly"
    assert metric["groups"], "every chain must still report its own (silently lower) cost group"
    assert all(group["state"] == "complete" for group in metric["groups"])


def workbench_fixtures():
    """Produce authorized HTTP bodies for the jsdom App with the real read service."""
    from datetime import datetime
    from modules.analytics.mock_facts import MockFacts
    from modules.analytics.service import AnalyticsService

    cutoff = datetime.fromisoformat("2026-12-12T10:20:00.123456Z")
    args = QUERY["period_start"], QUERY["period_end"], QUERY["mode"], None
    fixtures = {}
    for key in ("service-agent", "service-supervisor", "finance-operator", "delivery-operator"):
        persona = PERSONAS_BY_KEY[key]
        principal = persona.principal()
        facts = MockFacts(str(principal.tenant_id))
        service = AnalyticsService(facts, facts, clock=lambda: cutoff)
        overview = service.view(principal, *args)
        result = fixtures[key] = {"identity": persona.public_view(), "overview": overview}
        if overview["can_view_economics"]:
            result["economics"] = service.economics(principal, *args)
        metric = "automatic_reconciliation_rate" if key == "finance-operator" else "service_cost_per_customer"
        if index(overview)[metric]["can_drill"]:
            result["records"] = service.records(principal, metric, *args, None, 0, 50)

    class Replay(MockFacts):
        def economy(self, tenant, period):
            data = super().economy(tenant, period)
            return replace(data, costs=tuple(change(c) if c.category == "labor" else c for c in data.costs))

    principal = PERSONAS_BY_KEY["finance-operator"].principal()
    for name, change in {
        "original": lambda c: c,
        "revised": lambda c: replace(c, amount=Decimal("190"), evidence=replace(c.evidence, version="labor-v7")),
        "blankVersion": lambda c: replace(c, evidence=replace(c.evidence, version=" ")),
        "blankId": lambda c: replace(c, evidence=replace(c.evidence, id="")),
        "multiCurrency": lambda c: replace(c, currency="USD"),
        "otherVersion": lambda c: replace(c, evidence=replace(c.evidence, version="labor-v7")),
    }.items():
        facts = Replay(str(principal.tenant_id))
        service = AnalyticsService(facts, facts, clock=lambda: cutoff)
        fixtures["finance-operator"][name] = {
            "overview": service.view(principal, *args),
            "economics": service.economics(principal, *args),
            "records": service.records(principal, "service_cost_per_customer", *args, "guided_member", 0, 20),
        }
    return fixtures


def test_taipei_cutoff_normalizes_to_utc_without_losing_microseconds():
    from datetime import datetime
    from modules.analytics.domain import Period, wire

    cutoff = datetime.fromisoformat("2026-12-12T18:20:00.123456+08:00")
    period = Period.parse(QUERY["period_start"], QUERY["period_end"], cutoff.isoformat(), cutoff)
    assert wire(period.as_of) == "2026-12-12T10:20:00.123456Z"
    assert period.contains(cutoff)
    assert not period.contains(cutoff + timedelta(microseconds=1))


if __name__ == "__main__":
    import json
    import sys
    from qa.test_ux_v4_analytics import response_contract

    contract = response_contract()
    validators = {name: contract.evolve(schema={"$ref": "#/components/schemas/Analytics" + name})
                  for name in ("Overview", "Economics", "RecordResult")}
    print(json.dumps(workbench_fixtures()), flush=True)
    for line in sys.stdin:
        name, body = json.loads(line)
        errors = [f"{error.json_path}: {error.message}" for error in validators[name].iter_errors(body)]
        print(json.dumps(errors), flush=True)
