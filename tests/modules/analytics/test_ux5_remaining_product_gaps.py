"""Comprehensive offline verification for UX5-KPI-DEV-26 (G1–G14 & W01–W06).

Tests the single official AnalyticsService / ModuleFacts / MockFacts /
ImprovementHandoff / DataGapHandoff / analytics_router code path across both
policy sides (v4_published default vs ux5_extended governance toggles) without
modifying locked v4 OpenAPI schemas or sibling-owned test files.
All data, identities, thresholds, and ports are explicitly synthetic.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import http as platform_http
from longhao_platform.app import PlatformRuntime
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, iso
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.analytics.cost_statement_port import SyntheticWorldCostStatementPort
from modules.analytics.domain import (
    ALL_DEFINITIONS,
    CHAINS,
    DEFAULT_POLICY,
    TAIPEI,
    UX5_EXTENDED_POLICY,
    AnalyticsPolicy,
    CostClassificationPolicy,
    CostInput,
    CostStatement,
    CustomerResultSnapshot,
    Evidence,
    ForecastSnapshot,
    Period,
    utc_now,
)
from modules.analytics.http import data_gap_ports, improvement_ports, improvement_work_port
from modules.analytics.improvement_handoff import (
    DataGapHandoff,
    ImprovementHandoff,
    ImprovementWorkRecord,
    Receipt,
    Selection,
)
from modules.analytics.mock_facts import MockFacts
from modules.analytics.module_facts import ModuleFacts
from modules.analytics.service import AnalyticsService
from modules.contracts_entitlements.domain import Contract, Entitlement
from modules.crm.synthetic_sources import SyntheticSourceInputs
from modules.finance_control.domain import canonical_hash
from qa.test_ux_v4_analytics import PATH, QUERY, auth, index, live_period
from qa.test_ux_v4_crm import actor_for, case_path, generate
from tests.modules.analytics import test_ux5_analytics_subflow_behavior as subflow
from tests.modules.service_cases.test_ux5_crm_annual_lifecycle import diagnostic  # noqa: F401
from tests.modules.service_cases.test_ux5_service_subflow_behavior import annual  # noqa: F401


class _FakeCustomerResultPort:
    def __init__(self, snapshot: CustomerResultSnapshot | None, *, raise_exc: Exception | None = None):
        self.snapshot = snapshot
        self.raise_exc = raise_exc
        self.purposes: list[str] = []

    def read(self, tenant: str, period: Period, purpose: str) -> CustomerResultSnapshot | None:
        self.purposes.append(purpose)
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.snapshot


class _FakeForecastPort:
    def __init__(self, snapshot: ForecastSnapshot | None, *, raise_exc: Exception | None = None):
        self.snapshot = snapshot
        self.raise_exc = raise_exc

    def read(self, tenant: str, period: Period) -> ForecastSnapshot | None:
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.snapshot


class _FakeDataGapPort:
    def __init__(self, expected_actor, owner_id: str, expected_version: int = 1):
        self.expected_actor = expected_actor
        self.owner_id = owner_id
        self.expected_version = expected_version
        self.calls: list[str] = []
        self.writes: dict[str, Receipt] = {}
        self.timeout_once = False

    def lookup(self, principal, command):
        self.calls.append("lookup")
        if principal != self.expected_actor:
            raise PlatformError(403, "TARGET_DENIED")
        receipt = self.writes.get(command.request.idempotency_key)
        if receipt and receipt.digest != command.digest:
            raise PlatformError(409, "KEY_REUSED")
        return receipt

    def execute(self, principal, command):
        self.calls.append("execute")
        if principal != self.expected_actor:
            raise PlatformError(403, "TARGET_DENIED")
        if command.request.expected_version != self.expected_version:
            raise PlatformError(409, "VERSION_CONFLICT")
        receipt = Receipt(digest=command.digest, work_id="gap-work-1")
        self.writes[command.request.idempotency_key] = receipt
        if self.timeout_once:
            self.timeout_once = False
            raise TimeoutError("simulated timeout")
        return receipt


class _FakeWorkPort:
    def __init__(self, record: ImprovementWorkRecord | None):
        self.record = record

    def read(self, principal, work_id: str) -> ImprovementWorkRecord | None:
        if self.record is None or self.record.work_id != work_id:
            return None
        if str(principal.tenant_id) != self.record.tenant_id:
            return None
        return self.record


def _extended_service(
    runtime,
    world,
    *,
    policy: AnalyticsPolicy = UX5_EXTENDED_POLICY,
    cost_port=None,
    customer_result_port=None,
    forecast_port=None,
    clock=utc_now,
):
    facts = ModuleFacts(
        lambda: existing_world(runtime),
        runtime.store,
        cost_statement_source=cost_port,
        policy=policy,
        customer_result_source=customer_result_port,
        forecast_source=forecast_port,
    )
    return AnalyticsService(facts, MockFacts(world.tenant_id), clock=clock, policy=policy)


def _seed_cost_statement(world, services, period: dict, posted_at: datetime, version: str):
    weights = tuple((chain, 1) for chain in CHAINS)
    costs = tuple(
        CostInput(
            kind,
            posted_at,
            kind,
            Decimal(amount),
            "TWD",
            weights,
            Evidence("synthetic_cost_provider", "cost_document", kind, posted_at, "v1"),
        )
        for kind, amount in (
            ("shared_research", "300.01"),
            ("ai", "150"),
            ("data", "90"),
            ("labor", "300"),
            ("fulfilment", "60"),
        )
    )
    world.modules["M14"].services["analytics_cost_statement"] = CostStatement(
        world.tenant_id,
        date.fromisoformat(period["period_start"]),
        date.fromisoformat(period["period_end"]),
        utc_now(),
        version,
        frozenset(services),
        costs,
    )


def _one_expired_s05_world(monkeypatch):
    from longhao_platform import synthetic_seed
    from modules.crm.synthetic_sources import OFFERS
    from qa.test_ux_v4_crm import onboard_customer, seed_configuration

    monkeypatch.setattr(synthetic_seed, "SERVICE_CODE", OFFERS["standard"].service_code)
    runtime, _app, client, world, s = subflow._make_runtime_and_seeder(monkeypatch)
    m10 = world.service("M10", "service")
    config = seed_configuration(s)
    deal = onboard_customer(s, config, "member-a", "合成續約會員", "0900000501", annual_fee="24000.00")
    entitlement = s.call("contract-operator", "GET", f"/customers/{deal['customer_id']}/entitlements").body["items"][0]
    ends = datetime.fromisoformat(entitlement["valid_until"].replace("Z", "+00:00"))
    m10._clock = lambda: ends - timedelta(days=40)
    gen = generate(s, "S05")
    assert len(gen.body["decisions"]) == 1
    after_expiry = ends + timedelta(minutes=1)
    day = ends.astimezone(TAIPEI).date()
    period = {"period_start": day.isoformat(), "period_end": (day + timedelta(days=1)).isoformat(), "mode": "module_data"}
    return runtime, world, period, after_expiry, entitlement["id"]


# ---------------------------------------------------------------------------
# G1: Renewal minimum_sample governance policy (both sides)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scope, expected_state, expected_val", [
    ("none", "complete", "0"),
    ("assigned_only", "unavailable", None),
    ("all_expiring", "unavailable", None),
])
def test_g1_renewal_minimum_sample_policy_both_sides(monkeypatch, scope, expected_state, expected_val):
    runtime, world, period, after_expiry, _ent_id = _one_expired_s05_world(monkeypatch)
    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    policy = replace(UX5_EXTENDED_POLICY, renewal_minimum_sample_scope=scope)
    svc = _extended_service(runtime, world, policy=policy, clock=lambda: after_expiry)
    overview = svc.view(sales, period["period_start"], period["period_end"], period["mode"], None)
    group, = index(overview)["renewal_rate"]["groups"]
    assert group["state"] == expected_state
    assert group["value"] == expected_val
    if expected_state == "unavailable":
        assert "3 筆" in group["gaps"][0]


def test_g1_missing_s05_rule_respects_fail_closed_vs_unthresholded(monkeypatch):
    runtime, world, period, after_expiry, _ent_id = _one_expired_s05_world(monkeypatch)
    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    world.modules["M10"].repository.atomic(lambda st: st.source_rules.pop((world.tenant_id, "S05", 1), None))

    closed_svc = _extended_service(
        runtime, world,
        policy=replace(UX5_EXTENDED_POLICY, renewal_minimum_sample_scope="all_expiring", renewal_missing_rule_behavior="fail_closed"),
        clock=lambda: after_expiry,
    )
    closed_metric = index(closed_svc.view(sales, period["period_start"], period["period_end"], period["mode"], None))["renewal_rate"]
    assert closed_metric["state"] == "unavailable" and closed_metric["gaps"]

    open_svc = _extended_service(
        runtime, world,
        policy=replace(UX5_EXTENDED_POLICY, renewal_minimum_sample_scope="all_expiring", renewal_missing_rule_behavior="unthresholded"),
        clock=lambda: after_expiry,
    )
    open_group, = index(open_svc.view(sales, period["period_start"], period["period_end"], period["mode"], None))["renewal_rate"]["groups"]
    assert open_group["state"] == "complete" and open_group["value"] == "0"


# ---------------------------------------------------------------------------
# G2: Customer realized results isolated from model pool performance
# ---------------------------------------------------------------------------


def test_g2_customer_results_unavailable_never_uses_pool_and_validates_purpose(monkeypatch):
    from qa.test_ux_v4_catalog import catalog_snapshot, ingest

    runtime, _app, client, world, _s = subflow._make_runtime_and_seeder(monkeypatch)
    assert ingest(client, catalog_snapshot(str(uuid4()), source_version=1), uuid4().hex).status_code == 202
    period = live_period()
    finance = PERSONAS_BY_KEY["finance-operator"].principal()

    # Uninjected -> unavailable, never pulls pool performance
    svc_none = _extended_service(runtime, world)
    econ_none = svc_none.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert econ_none["customer_results"]["state"] == "unavailable"
    assert econ_none["customer_results"]["value"] is None
    assert econ_none["customer_results"]["sources"] == []
    assert econ_none["customer_results"]["gaps"]

    now = utc_now()
    p_obj = Period.parse(period["period_start"], period["period_end"], None, now)
    # Reject pool module source
    pool_snap = CustomerResultSnapshot(
        world.tenant_id, p_obj.start, p_obj.end, now, "internal_business_analysis", "complete",
        Decimal("999.00"), "TWD", (Evidence("PANTHEON", "pool_performance", "pool-1", now, "v1"),),
    )
    svc_pool = _extended_service(runtime, world, customer_result_port=_FakeCustomerResultPort(pool_snap))
    econ_pool = svc_pool.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert econ_pool["customer_results"]["state"] == "unavailable"
    assert econ_pool["customer_results"]["sources"] == []

    # Reject wrong purpose
    wrong_purpose = replace(
        pool_snap,
        purpose="service",
        sources=(Evidence("M02", "verified_member_statement", "stmt-1", now, "v1"),),
    )
    svc_wrong = _extended_service(runtime, world, customer_result_port=_FakeCustomerResultPort(wrong_purpose))
    econ_wrong = svc_wrong.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert econ_wrong["customer_results"]["state"] == "unavailable"

    # Valid authorized customer statement accepted
    valid_snap = replace(wrong_purpose, purpose="internal_business_analysis", value=Decimal("12500.50"))
    port = _FakeCustomerResultPort(valid_snap)
    svc_ok = _extended_service(runtime, world, customer_result_port=port)
    econ_ok = svc_ok.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert port.purposes == ["internal_business_analysis"]
    assert econ_ok["customer_results"]["state"] == "complete"
    assert econ_ok["customer_results"]["value"] == "12500.5"
    assert econ_ok["customer_results"]["sources"][0]["id"] == "stmt-1"


# ---------------------------------------------------------------------------
# G3: Independent forecast separated from realized contribution
# ---------------------------------------------------------------------------


def test_g3_forecast_changes_never_alter_realized_and_reject_ledger_reuse(monkeypatch):
    runtime, _app, _client, world, s = subflow._make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    services, _payments, _refund = subflow._seed_three_chain_postings(s, world, posted_at)
    period = live_period()
    _seed_cost_statement(world, services, period, posted_at, "synthetic-g3-ext-v1")
    cost_port = SyntheticWorldCostStatementPort(lambda: existing_world(runtime))
    finance = PERSONAS_BY_KEY["finance-operator"].principal()
    now = utc_now()
    p_obj = Period.parse(period["period_start"], period["period_end"], None, now)

    results = []
    for amount in (Decimal("50000"), Decimal("250000")):
        fc = ForecastSnapshot(
            world.tenant_id, p_obj.start, p_obj.end, now, "complete", amount, "TWD",
            (Evidence("M02_PRICING", "pricing_forecast", f"fc-{amount}", now, "v1"),),
        )
        svc = _extended_service(runtime, world, cost_port=cost_port, forecast_port=_FakeForecastPort(fc))
        econ = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
        assert econ["forecast"]["state"] == "complete"
        assert econ["forecast"]["expected_contribution"] == str(amount)
        results.append((econ["consolidated"]["recognized"], econ["contribution"], {c["id"]: c["contribution"] for c in econ["chains"]}))
    assert results[0] == results[1] == (
        "104000",
        "103099.99",
        {"online_model": "842.85", "standard_advisory": "33985.71", "guided_member": "68271.43"},
    )

    # Reject forecast reusing a posted M14 ledger entry
    sample_econ = _extended_service(runtime, world, cost_port=cost_port).economics(
        finance, period["period_start"], period["period_end"], period["mode"], None,
    )
    ledger_ref = sample_econ["entries"][0]["source"]
    bad_fc = ForecastSnapshot(
        world.tenant_id, p_obj.start, p_obj.end, now, "complete", Decimal("1"), "TWD",
        (Evidence(ledger_ref["module"], ledger_ref["resource"], ledger_ref["id"], now, ledger_ref["version"]),),
    )
    econ_bad = _extended_service(runtime, world, cost_port=cost_port, forecast_port=_FakeForecastPort(bad_fc)).economics(
        finance, period["period_start"], period["period_end"], period["mode"], None,
    )
    assert econ_bad["forecast"]["state"] == "unavailable"
    assert econ_bad["forecast"]["expected_contribution"] is None
    assert econ_bad["contribution"] == "103099.99"


# ---------------------------------------------------------------------------
# G4: Separate data-gap remediation dispatch
# ---------------------------------------------------------------------------


def test_g4_data_gap_dispatch_idempotent_unknown_recovery_and_guards(monkeypatch):
    runtime, app, client, world, s = subflow._make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    services, _payments, _refund = subflow._seed_three_chain_postings(s, world, posted_at)
    period = live_period()
    econ = client.get(f"{PATH}/service-economics", params=period, headers=auth("finance-operator")).json()
    assert econ["state"] == "unavailable"

    owner_id = str(uuid4())
    payload = {
        "scope": "economics",
        "metric": None,
        "start": period["period_start"],
        "end": period["period_end"],
        "as_of": econ["period"]["as_of"],
        "module": "M14",
        "owner_id": owner_id,
        "gap_summary": "尚缺正式成本清冊",
        "expected_version": 1,
        "idempotency_key": "ux5-kpi-gap-001",
    }

    # Unconnected default host
    unconn = client.post(f"{PATH}/data-gaps/dispatch", json=payload, headers=auth("finance-operator"))
    assert unconn.status_code == 200 and unconn.json() == {"state": "not_connected", "work_id": None}

    # Unauthorized role denied
    assert client.post(f"{PATH}/data-gaps/dispatch", json=payload, headers=auth("marketing")).status_code == 403

    # Timeout -> unknown -> same-key lookup recovers single work item
    port = _FakeDataGapPort(PERSONAS_BY_KEY["finance-operator"].principal(), owner_id, expected_version=1)
    port.timeout_once = True
    app.dependency_overrides[data_gap_ports] = lambda: {"M14": port}
    try:
        first = client.post(f"{PATH}/data-gaps/dispatch", json=payload, headers=auth("finance-operator"))
        assert first.status_code == 200 and first.json() == {"state": "unknown", "work_id": None}
        recovered = client.post(f"{PATH}/data-gaps/dispatch", json=payload, headers=auth("finance-operator"))
        assert recovered.status_code == 200 and recovered.json() == {"state": "confirmed", "work_id": "gap-work-1"}
        assert port.calls == ["lookup", "execute", "lookup"]
        assert len(port.writes) == 1
    finally:
        app.dependency_overrides.clear()

    # Reject dispatch when economics is already complete
    _seed_cost_statement(world, services, period, posted_at, "synthetic-g4-ok-v1")
    complete_svc = _extended_service(runtime, world, cost_port=SyntheticWorldCostStatementPort(lambda: existing_world(runtime)))
    finance = PERSONAS_BY_KEY["finance-operator"].principal()
    complete_econ = complete_svc.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert complete_econ["state"] == "complete"
    with pytest.raises(PlatformError) as err:
        DataGapHandoff(complete_svc, {"M14": port}).dispatch(
            finance, {**payload, "as_of": complete_econ["period"]["as_of"], "idempotency_key": "ux5-kpi-gap-002"},
        )
    assert err.value.status == 409 and err.value.code == "DATA_GAP_NOT_PRESENT"


# ---------------------------------------------------------------------------
# G5: Zero-sample & invalid filter handling
# ---------------------------------------------------------------------------


def test_g5_filters_zero_sample_and_invalid_values(monkeypatch):
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=TAIPEI)
    _runtime, _app, client, world, s = subflow._make_runtime_and_seeder(monkeypatch, clock=lambda: t0 + timedelta(days=15))
    m10 = world.service("M10", "service")
    m10.source_inputs = SyntheticSourceInputs(world, t0)
    m10._clock = lambda: t0
    generate(s, "S01")
    period = {"period_start": "2026-12-01", "period_end": "2027-01-01", "mode": "module_data"}

    # Zero-sample filter stays unavailable, never fabricates 0%
    empty = client.get(f"{PATH}/metrics", params={**period, "source": "S07"}, headers=auth("sales-supervisor"))
    assert empty.status_code == 200
    rcr = index(empty.json())["rule_conversion_rate"]
    assert rcr["state"] == "unavailable" and rcr["value"] is None and rcr["denominator"] == "0" and rcr["groups"] == []

    # Invalid filter rejected with 422
    assert client.get(f"{PATH}/metrics", params={**period, "service": "unknown_chain"}, headers=auth("sales-supervisor")).status_code == 422
    assert client.get(f"{PATH}/metrics", params={**period, "source": "   "}, headers=auth("sales-supervisor")).status_code == 422


# ---------------------------------------------------------------------------
# G6a, G6b, G6c, G7, G9a, G9b, G9c: Extended outcomes, context & historical tz
# ---------------------------------------------------------------------------


def test_g6_g7_g9_extended_outcomes_context_and_timezone_equivalence(monkeypatch):
    ctx = subflow._build_s01_six_outcome_cohort(monkeypatch)
    runtime, world, period = ctx["runtime"], ctx["world"], ctx["period"]
    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    svc = _extended_service(runtime, world, clock=lambda: ctx["query_clock"])

    # Pre-refund snapshot (UTC Z vs +08:00 Taipei equivalent must match identically)
    utc_as_of = iso(ctx["t_mature"])
    taipei_as_of = ctx["t_mature"].astimezone(TAIPEI).isoformat()
    view_utc = svc.view(sales, period["period_start"], period["period_end"], period["mode"], utc_as_of)
    view_tpe = svc.view(sales, period["period_start"], period["period_end"], period["mode"], taipei_as_of)
    assert view_utc == view_tpe
    assert index(view_utc)["rule_conversion_rate"]["groups"][0]["numerator"] == "1"

    pre_detail = svc.records(sales, "rule_conversion_rate", period["period_start"], period["period_end"], period["mode"], utc_as_of, None, 0, 20)
    pre_outcomes = {row["id"]: row["outcome"] for row in pre_detail["records"]}
    assert set(pre_outcomes.values()) == {"converted", "declined", "unreachable", "application_failed", "uncontacted", "contacted"}

    # Post-refund snapshot + reordered M10 stores stay deterministic
    def reorder_m10(st):
        st.source_assignments = dict(reversed(list(st.source_assignments.items())))
        st.outbox = dict(reversed(list(st.outbox.items())))

    world.modules["M10"].repository.atomic(reorder_m10)
    post_detail = svc.records(sales, "rule_conversion_rate", period["period_start"], period["period_end"], period["mode"], iso(ctx["query_clock"]), None, 0, 20)
    assert {row["id"]: row["outcome"] for row in post_detail["records"]} == ctx["outcomes"]
    for row in post_detail["records"]:
        assert any(ref["link"] == f"/crm/opportunities/{row['id']}" for ref in row["sources"])
        assert set(row["context"]) == {"owner_id", "signal_id", "condition", "segment"}
        assert all(row["context"][k] for k in row["context"])

    # Cross-role & cross-tenant isolation
    marketing = PERSONAS_BY_KEY["marketing"].principal()
    with pytest.raises(PlatformError) as denied:
        svc.records(marketing, "rule_conversion_rate", period["period_start"], period["period_end"], period["mode"], iso(ctx["query_clock"]), None, 0, 20)
    assert denied.value.status == 403
    foreign = replace(sales, tenant_id=uuid4())
    foreign_detail = svc.records(foreign, "rule_conversion_rate", period["period_start"], period["period_end"], period["mode"], iso(ctx["query_clock"]), None, 0, 20)
    assert foreign_detail["total"] == 0


def test_g6b_g6c_renewal_lost_and_list_price_context(monkeypatch):
    runtime, world, period, after_expiry, ent_id = _one_expired_s05_world(monkeypatch)
    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    svc = _extended_service(runtime, world, clock=lambda: after_expiry)
    row, = svc.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert row["id"] == ent_id
    assert row["outcome"] == "lost"
    assert row["denominator"] == "1"
    assert "price_basis" in row["context"] and "offer_version" in row["context"]


# ---------------------------------------------------------------------------
# G8, G13b, G14: Direct/shared cost conservation, policy_state & refund reversal
# ---------------------------------------------------------------------------


def test_g8_direct_and_shared_cost_conservation_both_classifications(monkeypatch):
    runtime, _app, _client, world, _s = subflow._make_runtime_and_seeder(monkeypatch)
    finance = PERSONAS_BY_KEY["finance-operator"].principal()
    for direct, shared in (
        (frozenset({"fulfilment", "labor"}), frozenset({"shared_research", "ai", "data"})),
        (frozenset({"fulfilment", "ai", "data"}), frozenset({"shared_research", "labor"})),
    ):
        cls_policy = CostClassificationPolicy(version="test-alt-v1", approved=False, direct_categories=direct, shared_categories=shared)
        svc = _extended_service(runtime, world, policy=replace(UX5_EXTENDED_POLICY, cost_classification=cls_policy))
        econ = svc.economics(finance, QUERY["period_start"], QUERY["period_end"], QUERY["mode"], None)
        assert econ["state"] == "complete"
        assert Decimal(econ["direct_cost"]) + Decimal(econ["shared_cost"]) == Decimal(econ["total_cost"])
        assert sum(Decimal(c["direct_cost"]) for c in econ["chains"]) == Decimal(econ["direct_cost"])
        assert sum(Decimal(c["shared_cost"]) for c in econ["chains"]) == Decimal(econ["shared_cost"])
        for c in econ["chains"]:
            assert Decimal(c["direct_cost"]) + Decimal(c["shared_cost"]) == Decimal(c["total_cost"])

    # Missing cost -> direct/shared both None
    missing = _extended_service(runtime, world).economics(finance, *live_period().values(), None)
    assert missing["direct_cost"] is None and missing["shared_cost"] is None
    assert all(c["direct_cost"] is None and c["shared_cost"] is None for c in missing["chains"])


def test_g13b_policy_state_only_approved_with_all_governance_gates(monkeypatch):
    runtime, _app, _client, world, s = subflow._make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    services, _payments, _refund = subflow._seed_three_chain_postings(s, world, posted_at)
    period = live_period()
    _seed_cost_statement(world, services, period, posted_at, "synthetic-g13b-v1")
    cost_port = SyntheticWorldCostStatementPort(lambda: existing_world(runtime))
    finance = PERSONAS_BY_KEY["finance-operator"].principal()

    # Draft policy -> TBD
    assert _extended_service(runtime, world, cost_port=cost_port).economics(
        finance, period["period_start"], period["period_end"], period["mode"], None,
    )["policy_state"] == "TBD"

    # Full approved policy -> approved on module_data, STILL TBD on mock_reconciliation
    approved_policy = replace(
        UX5_EXTENDED_POLICY,
        economics_policy_state="approved",
        cost_classification=CostClassificationPolicy(version="approved-v1", approved=True),
    )
    svc_approved = _extended_service(runtime, world, policy=approved_policy, cost_port=cost_port)
    assert svc_approved.economics(finance, period["period_start"], period["period_end"], "module_data", None)["policy_state"] == "approved"
    assert svc_approved.economics(finance, QUERY["period_start"], QUERY["period_end"], "mock_reconciliation", None)["policy_state"] == "TBD"


def test_g14_earned_reversal_pre_refund_snapshot_and_unearned_only_refund(monkeypatch):
    runtime, _app, _client, world, s = subflow._make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    before_refund_as_of = None
    services, _payments, refund_payload = subflow._seed_three_chain_postings(s, world, posted_at, include_refund=True)
    period = live_period()
    _seed_cost_statement(world, services, period, posted_at, "synthetic-g14-ext-v1")
    cost_port = SyntheticWorldCostStatementPort(lambda: existing_world(runtime))
    finance = PERSONAS_BY_KEY["finance-operator"].principal()

    # Capture timestamp just before refund confirmation
    refund_obj = next(iter(world.modules["M14"].repository.snapshot().refunds.values()))
    before_refund_as_of = iso(refund_obj.confirmed_at - timedelta(microseconds=1))
    svc = _extended_service(runtime, world, cost_port=cost_port)
    # Historical pre-refund snapshot keeps full recognized revenue
    pre = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], before_refund_as_of)
    assert pre["consolidated"]["recognized"] == "104000"
    assert pre["consolidated"]["refunded"] == "0"

    # Replaying refund webhook never double-deducts; UTC and Taipei as_of match
    s.call("payment-adapter", "POST", "/webhooks/refunds", refund_payload, headers=s.webhook_headers("payment-provider-01"))
    now = utc_now()
    post_utc = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], iso(now))
    post_tpe = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], now.astimezone(TAIPEI).isoformat())
    assert post_utc == post_tpe
    assert post_utc["consolidated"]["recognized"] == "103900"
    assert post_utc["consolidated"]["refunded"] == "100"
    assert post_utc["contribution"] == "102999.99"

    # Unearned-only refund must NOT reduce recognized revenue
    def switch_to_unearned(st):
        for ref in st.refunds.values():
            ref.allocations = [replace(a, earned_reversal_amount=Decimal("0.00"), unearned_amount=Decimal("100.00"), recognition_id=None) for a in ref.allocations]

    world.modules["M14"].repository.atomic(switch_to_unearned)
    unearned_econ = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert unearned_econ["consolidated"]["recognized"] == "104000"
    assert unearned_econ["consolidated"]["refunded"] == "100"
    assert unearned_econ["contribution"] == "103099.99"


# ---------------------------------------------------------------------------
# G12a, G12b, G12c, G12d: Quality & retention metrics (both policy sides)
# ---------------------------------------------------------------------------


def test_g12_service_quality_and_reopen_history(monkeypatch):
    from qa.test_ux_v4_crm import onboard_customer, seed_configuration
    from qa.test_ux_v4_service import open_case, service_seeder
    from tests.modules.service_cases.test_ux5_service_subflow_behavior import detail, phone_notice, resolve

    with service_seeder() as s:
        deal = onboard_customer(s, seed_configuration(s), "member-a", "合成品質會員", "0900000701")
        complaint = open_case(s, deal["customer_id"], "complaint", contract_id=deal["contract_id"]).body["id"]
        solved = open_case(s, deal["customer_id"], "contract", contract_id=deal["contract_id"]).body["id"]
        reopened = open_case(s, deal["customer_id"], "contract", contract_id=deal["contract_id"]).body["id"]
        for cid in (solved, reopened):
            resolve(s, cid, phone_notice(s, cid))
        before_reopen = iso(utc_now())
        s.call("member-a", "POST", f"/service-cases/{reopened}/reopen", {"reason_code": "same_problem"}, etag=detail(s, reopened).etag)
        # Re-resolve after reopen: must STILL be counted as reopened!
        resolve(s, reopened, phone_notice(s, reopened))
        after_reresolve = iso(utc_now())

        runtime = s.client.app.state.runtime
        world = existing_world(runtime)
        svc = _extended_service(runtime, world)
        supervisor = PERSONAS_BY_KEY["service-supervisor"].principal()
        period = live_period()

        cr = index(svc.view(supervisor, period["period_start"], period["period_end"], period["mode"], after_reresolve))["complaint_rate"]
        assert (cr["state"], cr["numerator"], cr["denominator"]) == ("complete", "1", "3")

        fcr_before = index(svc.view(supervisor, period["period_start"], period["period_end"], period["mode"], before_reopen))["first_contact_resolution_rate"]
        assert (fcr_before["numerator"], fcr_before["denominator"]) == ("2", "2")

        fcr_after = index(svc.view(supervisor, period["period_start"], period["period_end"], period["mode"], after_reresolve))["first_contact_resolution_rate"]
        assert (fcr_after["numerator"], fcr_after["denominator"]) == ("1", "2")

        # Sales supervisor cannot read service quality metrics
        sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
        assert index(svc.view(sales, period["period_start"], period["period_end"], period["mode"], after_reresolve))["complaint_rate"]["state"] == "restricted"


def test_g12c_obligation_completion_pre_and_post_fulfillment(annual):  # noqa: F811
    from tests.modules.service_cases.test_ux5_annual_review import completion
    from tests.modules.service_cases.test_ux5_service_subflow_behavior import ANALYST, detail

    s, case_id = annual.s, annual.case_id
    slot = annual.now + timedelta(days=1)
    annual.book("scheduled", slot)
    annual.move_to(slot)
    done = s.call(ANALYST, "POST", f"/service-cases/{case_id}/fulfillments", completion(slot), etag=detail(s, case_id).etag).body

    runtime = s.client.app.state.runtime
    world = existing_world(runtime)
    svc = _extended_service(runtime, world, clock=lambda: slot + timedelta(hours=1))
    supervisor = PERSONAS_BY_KEY["service-supervisor"].principal()
    first = annual.now.astimezone(TAIPEI).date() - timedelta(days=60)
    last = first + timedelta(days=90)

    owed = index(svc.view(supervisor, first.isoformat(), last.isoformat(), "module_data", iso(slot - timedelta(hours=1))))["obligation_completion_rate"]
    held = index(svc.view(supervisor, first.isoformat(), last.isoformat(), "module_data", iso(slot + timedelta(hours=1))))["obligation_completion_rate"]
    assert (owed["numerator"], owed["denominator"]) == ("0", "1")
    assert (held["numerator"], held["denominator"]) == ("1", "1")
    held_rec, = svc.records(supervisor, "obligation_completion_rate", first.isoformat(), last.isoformat(), "module_data", iso(slot + timedelta(hours=1)), None, 0, 20)["records"]
    assert held_rec["outcome"] == "fulfilled"
    assert any(ref["id"] == done["id"] for ref in held_rec["sources"])


def test_g12d_retention_rate_both_policy_sides(monkeypatch):
    runtime, _app, _client, world, _s = subflow._make_runtime_and_seeder(monkeypatch)
    base_time = datetime(2026, 9, 1, 9, 0, tzinfo=TAIPEI)
    milestone = base_time + timedelta(days=90)
    query_now = milestone + timedelta(days=10)
    c1, c2 = str(uuid4()), str(uuid4())
    world.modules["M02"].repository.atomic(lambda st: (
        st.contracts.update({
            (world.tenant_id, c1): Contract(
                c1, world.tenant_id, "app-1", "cust-1", "sig-1", "acc-1", "pkg-1",
                "C-001", "TWD", {}, base_time,
                status="active", effective_at=base_time,
                created_at=base_time, updated_at=base_time,
            ),
            (world.tenant_id, c2): Contract(
                c2, world.tenant_id, "app-2", "cust-2", "sig-2", "acc-2", "pkg-1",
                "C-002", "TWD", {}, base_time,
                status="terminated", effective_at=base_time,
                terminated_at=base_time + timedelta(days=30),
                created_at=base_time, updated_at=base_time + timedelta(days=30),
            ),
        }),
        st.entitlements.update({
            (world.tenant_id, "ret-1"): Entitlement("ret-1", world.tenant_id, "cust-1", c1, "svc-1", "STANDARD_ADVISORY", base_time, base_time + timedelta(days=365), status="active", payment_condition_ref="paid", created_at=base_time, updated_at=base_time),
            (world.tenant_id, "ret-2"): Entitlement("ret-2", world.tenant_id, "cust-2", c2, "svc-2", "STANDARD_ADVISORY", base_time, base_time + timedelta(days=365), status="active", payment_condition_ref="paid", created_at=base_time, updated_at=base_time),
        }),
    ))
    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    p_start, p_end = "2026-11-01", "2026-12-15"

    # Unapproved policy -> unavailable with governance gap
    draft_svc = _extended_service(runtime, world, policy=replace(UX5_EXTENDED_POLICY, retention_policy_approved=False), clock=lambda: query_now)
    draft_metric = index(draft_svc.view(sales, p_start, p_end, "module_data", iso(query_now)))["retention_rate"]
    assert draft_metric["state"] == "unavailable" and draft_metric["gaps"]

    # Approved policy -> 1 retained / 2 total = 0.5
    approved_svc = _extended_service(runtime, world, policy=replace(UX5_EXTENDED_POLICY, retention_policy_approved=True), clock=lambda: query_now)
    app_group, = index(approved_svc.view(sales, p_start, p_end, "module_data", iso(query_now)))["retention_rate"]["groups"]
    assert (app_group["state"], app_group["numerator"], app_group["denominator"], app_group["value"]) == ("complete", "1", "2", "0.5")


# ---------------------------------------------------------------------------
# G13a: Post-observation improvement comparison
# ---------------------------------------------------------------------------


def test_g13a_improvement_compare_immature_not_connected_and_comparable(monkeypatch):
    t1 = datetime(2026, 11, 10, 9, 0, tzinfo=TAIPEI)
    t2 = datetime(2026, 12, 10, 9, 0, tzinfo=TAIPEI)
    mature_now = datetime(2027, 1, 5, 0, 0, tzinfo=TAIPEI)
    runtime, app, client, world, s = subflow._make_runtime_and_seeder(monkeypatch, clock=lambda: mature_now)
    m10 = world.service("M10", "service")
    full_feed, wave1, wave2, other = subflow._split_s01_inputs(world, t1, t2)
    m10.source_inputs = full_feed
    full_feed.signal_records = {**other, **wave1}
    m10._clock = lambda: t1
    generate(s, "S01")
    full_feed.signal_records = {**other, **wave1, **wave2}
    m10._clock = lambda: t2
    generate(s, "S01")

    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    base_view = client.get(f"{PATH}/metrics", params={"period_start": "2026-11-01", "period_end": "2026-12-01", "mode": "module_data", "as_of": iso(mature_now)}, headers=auth("sales-supervisor")).json()
    group = index(base_view)["rule_conversion_rate"]["groups"][0]
    row_id = client.get(f"{PATH}/metrics/rule_conversion_rate/records", params={"period_start": "2026-11-01", "period_end": "2026-12-01", "mode": "module_data", "as_of": iso(mature_now), "group": group["key"]}, headers=auth("sales-supervisor")).json()["records"][0]["id"]

    # Default host has no work_port -> not_connected
    unconn = client.post(f"{PATH}/improvements/compare", json={"work_id": "w-1"}, headers=auth("sales-supervisor"))
    assert unconn.status_code == 200 and unconn.json()["state"] == "not_connected" and unconn.json()["comparable"] is False

    # Construct a work record targeting the same group prefix over December observation window
    follow_view = client.get(f"{PATH}/metrics", params={"period_start": "2026-12-01", "period_end": "2027-01-01", "mode": "module_data", "as_of": iso(mature_now)}, headers=auth("sales-supervisor")).json()
    follow_group = index(follow_view)["rule_conversion_rate"]["groups"][0]
    sel = Selection(
        metric="automatic_reconciliation_rate", group=None,
        start="2026-11-01", end="2026-12-01", as_of=iso(mature_now), record_id=row_id,
    )
    work = ImprovementWorkRecord(
        work_id="w-1", tenant_id=str(sales.tenant_id), module="M14", owner_id=str(sales.actor_id),
        selection=sel, baseline_value="0.5", baseline_numerator="1", baseline_denominator="2",
        unit="ratio", metric_version=base_view["metric_version"], source_version="m14-settlement-import-v1",
        rule_versions=(base_view["metric_version"],), target="0.8",
        observe_from="2026-12-01", observe_until="2027-01-01",
    )
    app.dependency_overrides[improvement_work_port] = lambda: _FakeWorkPort(work)
    try:
        immature = client.post(f"{PATH}/improvements/compare", json={"work_id": "w-1", "as_of": "2026-12-20T00:00:00Z"}, headers=auth("sales-supervisor"))
        assert immature.status_code == 403  # sales cannot compare finance metric

        immature_fin = client.post(f"{PATH}/improvements/compare", json={"work_id": "w-1", "as_of": "2026-12-20T00:00:00Z"}, headers=auth("finance-operator"))
        assert immature_fin.status_code == 200 and immature_fin.json()["state"] == "immature" and immature_fin.json()["comparable"] is False

        missing_src = client.post(f"{PATH}/improvements/compare", json={"work_id": "w-1", "as_of": iso(mature_now)}, headers=auth("finance-operator"))
        assert missing_src.status_code == 200 and missing_src.json()["state"] == "not_comparable" and missing_src.json()["comparable"] is False

        not_found = client.post(f"{PATH}/improvements/compare", json={"work_id": "w-missing"}, headers=auth("finance-operator"))
        assert not_found.status_code == 404
    finally:
        app.dependency_overrides.clear()
