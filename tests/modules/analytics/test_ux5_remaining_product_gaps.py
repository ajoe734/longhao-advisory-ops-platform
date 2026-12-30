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
    Dataset,
    EconomyInput,
    Evidence,
    ForecastSnapshot,
    LedgerRow,
    Period,
    Sample,
    utc_now,
    wire,
)
from modules.analytics.http import analytics_router, data_gap_ports, improvement_ports, improvement_work_port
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
from modules.contracts_entitlements.domain import Contract, Entitlement, EntitlementDecision
from modules.contracts_entitlements.domain import OutboxEvent as M02OutboxEvent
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

    # Valid authorized customer statement accepted (preserves currency TWD and USD)
    valid_snap = replace(wrong_purpose, purpose="internal_business_analysis", value=Decimal("12500.50"))
    port = _FakeCustomerResultPort(valid_snap)
    svc_ok = _extended_service(runtime, world, customer_result_port=port)
    econ_ok = svc_ok.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert port.purposes == ["internal_business_analysis"]
    assert econ_ok["customer_results"]["state"] == "complete"
    assert econ_ok["customer_results"]["value"] == "12500.5"
    assert econ_ok["customer_results"]["currency"] == "TWD"
    assert econ_ok["customer_results"]["sources"][0]["id"] == "stmt-1"

    # Reject customer_self_report and unverified sources (even with valid USD currency)
    self_report = replace(
        valid_snap, value=Decimal("55"), currency="USD",
        sources=(Evidence("M02", "customer_self_report", "self", now, "1"),),
    )
    econ_self = _extended_service(runtime, world, customer_result_port=_FakeCustomerResultPort(self_report)).economics(
        finance, period["period_start"], period["period_end"], period["mode"], None,
    )
    assert econ_self["customer_results"]["state"] == "unavailable"
    assert econ_self["customer_results"]["value"] is None
    assert econ_self["customer_results"]["currency"] is None
    assert econ_self["customer_results"]["sources"] == []

    # Reject missing/invalid currency
    bad_ccy = replace(valid_snap, currency="tw")
    econ_bad_ccy = _extended_service(runtime, world, customer_result_port=_FakeCustomerResultPort(bad_ccy)).economics(
        finance, period["period_start"], period["period_end"], period["mode"], None,
    )
    assert econ_bad_ccy["customer_results"]["state"] == "unavailable"
    assert econ_bad_ccy["customer_results"]["currency"] is None

    # Verified USD customer statement preserves USD (never coerced to TWD)
    usd_ok = replace(valid_snap, value=Decimal("55"), currency="USD")
    econ_usd = _extended_service(runtime, world, customer_result_port=_FakeCustomerResultPort(usd_ok)).economics(
        finance, period["period_start"], period["period_end"], period["mode"], None,
    )
    assert econ_usd["customer_results"]["state"] == "complete"
    assert econ_usd["customer_results"]["value"] == "55"
    assert econ_usd["customer_results"]["currency"] == "USD"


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
        assert econ["forecast"]["currency"] == "TWD"
        results.append((econ["consolidated"]["recognized"], econ["contribution"], {c["id"]: c["contribution"] for c in econ["chains"]}))
    assert results[0] == results[1] == (
        "104000",
        "103099.99",
        {"online_model": "842.85", "standard_advisory": "33985.71", "guided_member": "68271.43"},
    )

    # Forecast in USD preserves currency; invalid currency rejected
    fc_usd = ForecastSnapshot(
        world.tenant_id, p_obj.start, p_obj.end, now, "complete", Decimal("88"), "USD",
        (Evidence("M02_PRICING", "pricing_forecast", "fc-usd", now, "v1"),),
    )
    econ_fc_usd = _extended_service(runtime, world, cost_port=cost_port, forecast_port=_FakeForecastPort(fc_usd)).economics(
        finance, period["period_start"], period["period_end"], period["mode"], None,
    )
    assert econ_fc_usd["forecast"]["state"] == "complete"
    assert econ_fc_usd["forecast"]["currency"] == "USD"
    econ_fc_bad = _extended_service(
        runtime, world, cost_port=cost_port, forecast_port=_FakeForecastPort(replace(fc_usd, currency="invalid")),
    ).economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert econ_fc_bad["forecast"]["state"] == "unavailable"
    assert econ_fc_bad["forecast"]["currency"] is None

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
    unconn = client.post(f"{PATH}/data-gaps/dispatch", json=payload, headers={**auth("finance-operator"), "Idempotency-Key": payload["idempotency_key"], "If-Match": f'"{payload["expected_version"]}"'})
    assert unconn.status_code == 200 and unconn.json() == {"state": "not_connected", "work_id": None}

    # Unauthorized role denied
    assert client.post(f"{PATH}/data-gaps/dispatch", json=payload, headers={**auth("marketing"), "Idempotency-Key": payload["idempotency_key"], "If-Match": f'"{payload["expected_version"]}"'}).status_code == 403

    # Timeout -> unknown -> same-key lookup recovers single work item
    port = _FakeDataGapPort(PERSONAS_BY_KEY["finance-operator"].principal(), owner_id, expected_version=1)
    port.timeout_once = True
    app.dependency_overrides[data_gap_ports] = lambda: {"M14": port}
    try:
        first = client.post(f"{PATH}/data-gaps/dispatch", json=payload, headers={**auth("finance-operator"), "Idempotency-Key": payload["idempotency_key"], "If-Match": f'"{payload["expected_version"]}"'})
        assert first.status_code == 200 and first.json() == {"state": "unknown", "work_id": None}
        recovered = client.post(f"{PATH}/data-gaps/dispatch", json=payload,
                                headers={**auth("finance-operator"), "Idempotency-Key": payload["idempotency_key"], "If-Match": f'"{payload["expected_version"]}"', "Analytics-Lookup-Only": "true"})
        assert recovered.status_code == 200 and recovered.json() == {"state": "confirmed", "work_id": "gap-work-1"}
        assert port.calls == ["lookup", "execute", "lookup"]
        miss = {**payload, "idempotency_key": "ux5-kpi-gap-missing"}
        for request in (miss, payload):
            lookup = client.post(f"{PATH}/data-gaps/dispatch", json=request, headers={
                **auth("finance-operator"), "Idempotency-Key": request["idempotency_key"], "If-Match": f'"{request["expected_version"]}"', "Analytics-Lookup-Only": "true",
            })
            assert lookup.status_code == 200
            assert lookup.json()["state"] == ("unknown" if request is miss else "confirmed")
        assert port.calls == ["lookup", "execute", "lookup", "lookup", "lookup"]
        assert len(port.writes) == 1
    finally:
        app.dependency_overrides.clear()

    # Recovery MUST succeed even AFTER the gap is closed (economics complete)!
    _seed_cost_statement(world, services, period, posted_at, "synthetic-g4-ok-v1")
    complete_svc = _extended_service(runtime, world, cost_port=SyntheticWorldCostStatementPort(lambda: existing_world(runtime)))
    finance = PERSONAS_BY_KEY["finance-operator"].principal()
    complete_econ = complete_svc.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert complete_econ["state"] == "complete"
    recovered_after_fix = DataGapHandoff(complete_svc, {"M14": port}).dispatch(
        finance, {**payload, "idempotency_key": "ux5-kpi-gap-001"}, lookup_only=True,
    )
    assert recovered_after_fix.state == "confirmed" and recovered_after_fix.work_id == "gap-work-1"
    assert port.calls == ["lookup", "execute", "lookup", "lookup", "lookup", "lookup"]

    # Unauthorized role denied before port lookup even for an existing key
    with pytest.raises(PlatformError) as denied_err:
        DataGapHandoff(complete_svc, {"M14": port}).dispatch(
            PERSONAS_BY_KEY["marketing"].principal(), {**payload, "idempotency_key": "ux5-kpi-gap-001"},
        )
    assert denied_err.value.status == 403

    # New key when economics is already complete is rejected with 409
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
        if row["outcome"] == "refunded":
            assert any(ref["resource"] == "reversed_conversion" for ref in row["sources"])
            assert any(ref["resource"] == "conversion_reversal_event" for ref in row["sources"])

    # Verify interested/deferred/applying/unsuitable are preserved and future outcomes respect as_of
    opp_ids = [row["id"] for row in post_detail["records"] if row["outcome"] == "uncontacted"]
    if opp_ids:
        target_opp = opp_ids[0]
        def mutate_outcomes(st):
            a = st.source_assignments[(world.tenant_id, target_opp)]
            opp = st.opportunities[(world.tenant_id, target_opp)]
            a.outcome = "interested"
            opp.updated_at = ctx["query_clock"] + timedelta(minutes=1)
        world.modules["M10"].repository.atomic(mutate_outcomes)
        before_cut = svc.records(sales, "rule_conversion_rate", period["period_start"], period["period_end"], period["mode"], iso(ctx["query_clock"]), None, 0, 20)
        assert next(r for r in before_cut["records"] if r["id"] == target_opp)["outcome"] == "uncontacted"
        after_clock = ctx["query_clock"] + timedelta(minutes=5)
        svc_after = _extended_service(runtime, world, clock=lambda: after_clock)
        for crm_outcome in ("interested", "deferred", "applying", "unsuitable"):
            world.modules["M10"].repository.atomic(lambda st, o=crm_outcome: setattr(st.source_assignments[(world.tenant_id, target_opp)], "outcome", o))
            res_o = svc_after.records(sales, "rule_conversion_rate", period["period_start"], period["period_end"], period["mode"], iso(after_clock), None, 0, 20)
            assert next(r for r in res_o["records"] if r["id"] == target_opp)["outcome"] == crm_outcome

    # Cross-role & cross-tenant isolation
    marketing = PERSONAS_BY_KEY["marketing"].principal()
    with pytest.raises(PlatformError) as denied:
        svc.records(marketing, "rule_conversion_rate", period["period_start"], period["period_end"], period["mode"], iso(ctx["query_clock"]), None, 0, 20)
    assert denied.value.status == 403
    foreign = replace(sales, tenant_id=uuid4())
    foreign_detail = svc.records(foreign, "rule_conversion_rate", period["period_start"], period["period_end"], period["mode"], iso(ctx["query_clock"]), None, 0, 20)
    assert foreign_detail["total"] == 0


def test_g6b_g6c_renewal_lost_and_list_price_context(monkeypatch):
    from modules.crm.domain import ClaimRecord, Conversion
    from modules.crm.synthetic_sources import OFFERS

    runtime, world, period, after_expiry, ent_id = _one_expired_s05_world(monkeypatch)
    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    svc = _extended_service(runtime, world, clock=lambda: after_expiry)
    row, = svc.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert row["id"] == ent_id
    assert row["outcome"] == "lost"
    assert row["denominator"] == "1"
    assert "price_basis" in row["context"] and "offer_version" in row["context"]
    rule, = [ref for ref in row["sources"] if ref["resource"] == "source_rule"]
    preview = ImprovementHandoff(svc).preview(sales, dict(
        metric="renewal_rate", group=row["group"], record_id=ent_id, source="S05", rule_version=rule["version"],
        start=period["period_start"], end=period["period_end"], as_of=iso(after_expiry),
    ))
    assert preview.rule_versions == (rule["version"],)

    # Attach a synthetic approved renewal conversion and verify list-price / discounted / missing actual price
    from modules.contracts_entitlements.domain import ContractService
    from modules.finance_control.domain import Invoice, InvoiceLine, Payment, OutboxEvent as M14OutboxEvent

    s05_dec = next(
        d for (t, _), d in world.modules["M10"].repository.snapshot().source_decisions.items()
        if t == world.tenant_id and d.signal.source == "S05"
    )
    list_amount = Decimal(OFFERS["standard"].amount)
    pay_id = str(uuid4())
    inv_id = str(uuid4())
    ev_pay_id = str(uuid4())
    cs_id = str(uuid4())
    app_id = str(uuid4())
    contract_id_new = str(uuid4())
    win_id = str(uuid4())
    decided_at = s05_dec.evaluated_at + timedelta(days=1)

    def add_renewal_win(st):
        opp_id = s05_dec.opportunity_id or str(uuid4())
        if s05_dec.opportunity_id is None:
            key = (world.tenant_id, s05_dec.signal.id)
            st.source_decisions[key] = replace(s05_dec, opportunity_id=opp_id)
        st.conversions[(world.tenant_id, win_id)] = Conversion(
            id=win_id, tenant_id=world.tenant_id, version=2,
            created_at=decided_at, updated_at=decided_at,
            customer_id=s05_dec.signal.customer_id, opportunity_id=opp_id,
            contract_service_id=cs_id, application_id=app_id,
            conversion_kind="renewal", finance_transaction_ref=pay_id,
            claimed_salesperson_id=str(sales.actor_id),
            claim_history=(ClaimRecord(str(sales.actor_id), ("act-1",), decided_at, "renewal"),),
            evidence_activity_ids=("act-1",), decision_status="approved",
            sales_actor_id=str(sales.actor_id), decided_by=str(sales.actor_id), decision_at=decided_at,
        )
    world.modules["M10"].repository.atomic(add_renewal_win)

    # 1. Missing actual price -> MUST NOT assert renewed_at_list_price
    r_missing, = svc.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert r_missing["outcome"] == "renewed"
    assert r_missing["context"]["price_basis"] == "actual_price_missing"
    assert r_missing["context"]["actual_price_amount"] is None
    assert not any(ref["module"] == "M14" for ref in r_missing["sources"])

    # 2. Quoted price ONLY on M02 ContractService (no confirmed M14 payment) -> MUST stay missing!
    world.modules["M02"].repository.atomic(lambda st: (
        st.contracts.update({
            (world.tenant_id, contract_id_new): Contract(
                contract_id_new, world.tenant_id, app_id, s05_dec.signal.customer_id, "sig-r", "acc-r", "pkg-r",
                "C-REN-1", "TWD", {}, decided_at, version=2, status="effective", effective_at=decided_at,
                created_at=decided_at, updated_at=decided_at,
            ),
        }),
        st.contract_services.update({
            (world.tenant_id, cs_id): ContractService(
                id=cs_id, tenant_id=world.tenant_id, contract_id=contract_id_new,
                service_code="STANDARD_ADVISORY", service_chain_id="standard_advisory",
                starts_at=decided_at, ends_at=decided_at + timedelta(days=365),
                untaxed_contract_amount=str(int(list_amount)), tax_profile_ref="tax-2026",
                features_snapshot={"quoted_price": {"amount": str(int(list_amount)), "currency": "TWD"}},
                created_at=decided_at, updated_at=decided_at,
            ),
        }),
    ))
    r_quote_only, = svc.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert r_quote_only["outcome"] == "renewed"
    assert r_quote_only["context"]["price_basis"] == "actual_price_missing"
    assert r_quote_only["context"]["actual_price_amount"] is None
    assert not any(ref["module"] == "M14" for ref in r_quote_only["sources"])

    def seed_m14_payment(*, customer_id, application_id, invoice_service_id, amount, created_at, confirmed_at):
        def _apply(st):
            st.invoices[(world.tenant_id, inv_id)] = Invoice(
                id=inv_id, tenant_id=world.tenant_id, customer_id=customer_id,
                contract_id=contract_id_new, invoice_number="INV-REN-1",
                invoice_date=decided_at.date(), due_date=decided_at.date(),
                invoice_type="standard", currency="TWD",
                lines=[InvoiceLine(
                    id=f"line-{inv_id}", line_no=1, contract_service_id=invoice_service_id,
                    service_code="STANDARD_ADVISORY", service_period_start=decided_at.date(),
                    service_period_end=(decided_at + timedelta(days=365)).date(), quantity=1,
                    untaxed_amount=amount, tax_amount=Decimal("0"), tax_code="taxable", tax_mapping_version="tax-2026",
                )],
                status="paid", paid_amount=amount, version=1, created_at=created_at, updated_at=created_at,
            )
            st.payments[(world.tenant_id, pay_id)] = Payment(
                id=pay_id, tenant_id=world.tenant_id, customer_id=customer_id,
                application_id=application_id, invoice_id=inv_id, amount=amount, currency="TWD",
                method="card", return_route="/return", provider="mock_psp",
                provider_transaction_id=f"tx-{pay_id}", checkout_url="https://example.invalid/pay",
                expires_at=decided_at + timedelta(hours=1), status="paid", paid_at=decided_at,
                version=2, created_at=created_at, updated_at=created_at,
            )
            st.outbox.pop((world.tenant_id, ev_pay_id), None)
            if confirmed_at is not None:
                st.outbox[(world.tenant_id, ev_pay_id)] = M14OutboxEvent(
                    event_id=ev_pay_id, event_type="finance.payment_confirmed", tenant_id=world.tenant_id,
                    aggregate_type="payment", aggregate_id=pay_id, aggregate_version=2, sequence_no=1,
                    correlation_id=str(uuid4()), causation_id=None, idempotency_key=ev_pay_id,
                    classification="customer_confidential",
                    payload={"payment_id": pay_id, "application_id": application_id, "invoice_id": inv_id,
                             "confirmed_at": iso(decided_at)},
                    occurred_at=confirmed_at, emitted_at=confirmed_at,
                )
        world.modules["M14"].repository.atomic(_apply)

    # 3. Wrong customer -> MUST NOT disclose other customer's amount!
    seed_m14_payment(customer_id="other-customer", application_id=app_id, invoice_service_id=cs_id,
                     amount=list_amount, created_at=decided_at, confirmed_at=decided_at)
    r_wrong_cust, = svc.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert r_wrong_cust["outcome"] == "renewed"
    assert r_wrong_cust["context"]["actual_price_amount"] is None
    assert r_wrong_cust["context"]["price_basis"] == "actual_price_unverified"
    assert not any(ref["module"] == "M14" for ref in r_wrong_cust["sources"])

    # 4. Wrong application / wrong invoice contract service -> MUST NOT disclose amount!
    seed_m14_payment(customer_id=s05_dec.signal.customer_id, application_id="other-app", invoice_service_id=cs_id,
                     amount=list_amount, created_at=decided_at, confirmed_at=decided_at)
    r_wrong_app, = svc.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert r_wrong_app["outcome"] == "renewed" and r_wrong_app["context"]["actual_price_amount"] is None
    assert r_wrong_app["context"]["price_basis"] == "actual_price_unverified"

    seed_m14_payment(customer_id=s05_dec.signal.customer_id, application_id=app_id, invoice_service_id="other-cs",
                     amount=list_amount, created_at=decided_at, confirmed_at=decided_at)
    r_wrong_svc, = svc.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert r_wrong_svc["outcome"] == "renewed" and r_wrong_svc["context"]["actual_price_amount"] is None
    assert r_wrong_svc["context"]["price_basis"] == "actual_price_unverified"

    # 5. Late creation / unconfirmed (backdated paid_at, created after cutoff, no confirmation event) -> MUST NOT disclose!
    late_at = after_expiry + timedelta(days=1)
    seed_m14_payment(customer_id=s05_dec.signal.customer_id, application_id=app_id, invoice_service_id=cs_id,
                     amount=list_amount, created_at=late_at, confirmed_at=None)
    r_late, = svc.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert r_late["outcome"] == "renewed"
    assert r_late["context"]["actual_price_amount"] is None
    assert r_late["context"]["price_basis"] == "actual_price_missing"
    assert not any(ref["module"] == "M14" for ref in r_late["sources"])

    # Late confirmation event (created before cutoff, event after cutoff) -> MUST NOT disclose!
    seed_m14_payment(customer_id=s05_dec.signal.customer_id, application_id=app_id, invoice_service_id=cs_id,
                     amount=list_amount, created_at=decided_at, confirmed_at=late_at)
    r_late_ev, = svc.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert r_late_ev["outcome"] == "renewed" and r_late_ev["context"]["actual_price_amount"] is None
    assert not any(ref["module"] == "M14" for ref in r_late_ev["sources"])

    # 6. Valid confirmed payment at list price -> renewed_at_list_price + traceable M14 sources!
    seed_m14_payment(customer_id=s05_dec.signal.customer_id, application_id=app_id, invoice_service_id=cs_id,
                     amount=list_amount, created_at=decided_at, confirmed_at=decided_at)
    r_list, = svc.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert r_list["outcome"] == "renewed_at_list_price"
    assert r_list["context"]["actual_price_amount"] == str(int(list_amount))
    assert any(ref["module"] == "M14" and ref["resource"] == "confirmed_payment" and ref["id"] == pay_id for ref in r_list["sources"])
    assert any(ref["module"] == "M14" and ref["resource"] == "finance.payment_confirmed" and ref["id"] == ev_pay_id for ref in r_list["sources"])

    # 7. Inject discounted actual price -> renewed_discounted with M14 sources
    seed_m14_payment(customer_id=s05_dec.signal.customer_id, application_id=app_id, invoice_service_id=cs_id,
                     amount=list_amount - Decimal("1000"), created_at=decided_at, confirmed_at=decided_at)
    r_disc, = svc.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert r_disc["outcome"] == "renewed_discounted"
    assert r_disc["context"]["actual_price_amount"] == str(int(list_amount - Decimal("1000")))

    # 8. Unconfigured list-price basis -> MUST NOT assert renewed_at_list_price even at matching price
    seed_m14_payment(customer_id=s05_dec.signal.customer_id, application_id=app_id, invoice_service_id=cs_id,
                     amount=list_amount, created_at=decided_at, confirmed_at=decided_at)
    svc_none_basis = _extended_service(
        runtime, world,
        policy=replace(UX5_EXTENDED_POLICY, renewal_list_price_reference="none"),
        clock=lambda: after_expiry,
    )
    r_none_basis, = svc_none_basis.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], None, None, 0, 20)["records"]
    assert r_none_basis["outcome"] == "renewed"
    assert r_none_basis["context"]["price_basis"] == "unconfigured"

    # 9. Historical pre-refund vs post-refund reversal evidence
    from modules.crm.domain import Opportunity, OutboxEvent as M10OutboxEvent
    seed_m14_payment(customer_id=s05_dec.signal.customer_id, application_id=app_id, invoice_service_id=cs_id,
                     amount=list_amount - Decimal("1000"), created_at=decided_at, confirmed_at=decided_at)
    rev_at = after_expiry + timedelta(hours=1)
    opp_id_used = world.modules["M10"].repository.snapshot().conversions[(world.tenant_id, win_id)].opportunity_id
    def reverse_renewal(st):
        conv = st.conversions[(world.tenant_id, win_id)]
        conv.decision_status = "reversed"
        conv.version = 3
        conv.updated_at = rev_at
        st.conversion_by_contract_service[(world.tenant_id, cs_id)] = win_id
        st.opportunities.setdefault(
            (world.tenant_id, opp_id_used),
            Opportunity(
                id=opp_id_used, tenant_id=world.tenant_id, version=2,
                created_at=decided_at - timedelta(days=1), updated_at=decided_at,
                customer_id=s05_dec.signal.customer_id, kind="renewal",
                target_service_code="STANDARD_ADVISORY", due_at=after_expiry,
                status="converted", converted_at=decided_at,
            ),
        )
        opp_obj = st.opportunities[(world.tenant_id, opp_id_used)]
        opp_obj.kind = "renewal"
        opp_obj.status = "converted"
        opp_obj.converted_at = decided_at
        ev_app_id, ev_rev_id = str(uuid4()), str(uuid4())
        st.outbox[(world.tenant_id, ev_app_id)] = M10OutboxEvent(
            event_id=ev_app_id, event_type="crm.conversion_decided", tenant_id=world.tenant_id,
            aggregate_type="conversion", aggregate_id=win_id, aggregate_version=2, sequence_no=1,
            correlation_id=str(uuid4()), causation_id=None, idempotency_key=ev_app_id,
            classification="customer_confidential",
            payload={"conversion_id": win_id, "contract_id": cs_id, "decision": "approved"},
            occurred_at=decided_at, emitted_at=decided_at,
        )
        st.outbox[(world.tenant_id, ev_rev_id)] = M10OutboxEvent(
            event_id=ev_rev_id, event_type="crm.conversion_decided", tenant_id=world.tenant_id,
            aggregate_type="conversion", aggregate_id=win_id, aggregate_version=3, sequence_no=2,
            correlation_id=str(uuid4()), causation_id=None, idempotency_key=ev_rev_id,
            classification="customer_confidential",
            payload={"conversion_id": win_id, "contract_id": cs_id, "decision": "reversed"},
            occurred_at=rev_at, emitted_at=rev_at,
        )
    world.modules["M10"].repository.atomic(reverse_renewal)
    svc_post_rev = _extended_service(runtime, world, clock=lambda: rev_at + timedelta(minutes=10))
    pre_rev_row, = svc_post_rev.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], iso(after_expiry), None, 0, 20)["records"]
    assert pre_rev_row["numerator"] == "1" and pre_rev_row["outcome"] == "renewed_discounted"
    post_rev_row, = svc_post_rev.records(sales, "renewal_rate", period["period_start"], period["period_end"], period["mode"], iso(rev_at + timedelta(minutes=5)), None, 0, 20)["records"]
    assert post_rev_row["numerator"] == "0" and post_rev_row["outcome"] == "refunded"
    assert any(ref["resource"] == "reversed_conversion" for ref in post_rev_row["sources"])
    assert any(ref["resource"] == "conversion_reversal_event" for ref in post_rev_row["sources"])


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
        before_recs = {r["id"]: r for r in svc.records(supervisor, "first_contact_resolution_rate", period["period_start"], period["period_end"], period["mode"], before_reopen, None, 0, 20)["records"]}
        assert before_recs[reopened]["outcome"] == "first_contact_resolved"
        assert before_recs[reopened]["context"]["case_state"] == "resolved"
        before_ver = next(ref["version"] for ref in before_recs[reopened]["sources"] if ref["resource"] == "service_case")

        fcr_after = index(svc.view(supervisor, period["period_start"], period["period_end"], period["mode"], after_reresolve))["first_contact_resolution_rate"]
        assert (fcr_after["numerator"], fcr_after["denominator"]) == ("1", "2")
        after_recs = {r["id"]: r for r in svc.records(supervisor, "first_contact_resolution_rate", period["period_start"], period["period_end"], period["mode"], after_reresolve, None, 0, 20)["records"]}
        assert after_recs[reopened]["outcome"] == "reopened"
        after_ver = next(ref["version"] for ref in after_recs[reopened]["sources"] if ref["resource"] == "service_case")
        assert int(after_ver) > int(before_ver)

        # Complaints view at before_reopen also preserves earlier status/version
        comp_before = {r["id"]: r for r in svc.records(supervisor, "complaint_rate", period["period_start"], period["period_end"], period["mode"], before_reopen, None, 0, 20)["records"]}
        assert comp_before[reopened]["context"]["case_state"] == "resolved"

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
    # First record follow_up_required — MUST remain owed (0/1)!
    follow_up_body = {**completion(slot), "outcome": "follow_up_required"}
    fu = s.call(ANALYST, "POST", f"/service-cases/{case_id}/fulfillments", follow_up_body, etag=detail(s, case_id).etag).body
    after_fu = slot + timedelta(minutes=30)
    annual.move_to(after_fu)
    # Then record review_completed — NOW fulfilled (1/1) citing completion record!
    done = s.call(ANALYST, "POST", f"/service-cases/{case_id}/fulfillments", completion(after_fu), etag=detail(s, case_id).etag).body

    runtime = s.client.app.state.runtime
    world = existing_world(runtime)
    svc = _extended_service(runtime, world, clock=lambda: after_fu + timedelta(hours=1))
    supervisor = PERSONAS_BY_KEY["service-supervisor"].principal()
    first = annual.now.astimezone(TAIPEI).date() - timedelta(days=60)
    last = first + timedelta(days=90)

    owed = index(svc.view(supervisor, first.isoformat(), last.isoformat(), "module_data", iso(slot - timedelta(hours=1))))["obligation_completion_rate"]
    after_fu_metric = index(svc.view(supervisor, first.isoformat(), last.isoformat(), "module_data", iso(slot + timedelta(minutes=10))))["obligation_completion_rate"]
    after_fu_rec, = svc.records(supervisor, "obligation_completion_rate", first.isoformat(), last.isoformat(), "module_data", iso(slot + timedelta(minutes=10)), None, 0, 20)["records"]
    held = index(svc.view(supervisor, first.isoformat(), last.isoformat(), "module_data", iso(after_fu + timedelta(hours=1))))["obligation_completion_rate"]
    assert (owed["numerator"], owed["denominator"]) == ("0", "1")
    assert (after_fu_metric["numerator"], after_fu_metric["denominator"]) == ("0", "1")
    assert after_fu_rec["outcome"] == "owed"
    assert not any(ref["id"] == fu["id"] for ref in after_fu_rec["sources"])
    assert (held["numerator"], held["denominator"]) == ("1", "1")
    held_rec, = svc.records(supervisor, "obligation_completion_rate", first.isoformat(), last.isoformat(), "module_data", iso(after_fu + timedelta(hours=1)), None, 0, 20)["records"]
    assert held_rec["outcome"] == "fulfilled"
    assert any(ref["id"] == done["id"] for ref in held_rec["sources"])
    assert not any(ref["id"] == fu["id"] for ref in held_rec["sources"])


def test_g12d_retention_rate_both_policy_sides(monkeypatch):
    from modules.contracts_entitlements.domain import wire_time

    runtime, _app, _client, world, _s = subflow._make_runtime_and_seeder(monkeypatch)
    base_time = datetime(2026, 9, 1, 9, 0, tzinfo=TAIPEI)
    term_time = base_time + timedelta(days=30)
    milestone = base_time + timedelta(days=90)
    query_now = milestone + timedelta(days=10)
    c1, c2 = str(uuid4()), str(uuid4())
    d1, d2, d2_rev = str(uuid4()), str(uuid4()), str(uuid4())
    e1_until = base_time + timedelta(days=365)

    def mk_event(eid, ent_id, cid, cust_id, state_name, dec_id, seq, ver, at):
        return M02OutboxEvent(
            event_id=eid, event_type="entitlement.changed", tenant_id=world.tenant_id,
            aggregate_type="entitlement", aggregate_id=ent_id, aggregate_version=ver,
            sequence_no=seq, correlation_id=str(uuid4()), causation_id=None,
            idempotency_key=eid, classification="internal",
            payload={"entitlement_id": ent_id, "customer_id": cust_id, "contract_id": cid,
                     "state": state_name, "decision_id": dec_id, "valid_until": wire_time(e1_until)},
            occurred_at=at, emitted_at=at,
        )

    # First verify fail-closed: paid + locked + missing contract MUST NOT count as retained!
    world.modules["M02"].repository.atomic(lambda st: st.entitlements.update({
        (world.tenant_id, "ret-locked"): Entitlement(
            "ret-locked", world.tenant_id, "cust-x", "missing-c", "svc-x", "STANDARD_ADVISORY",
            base_time, e1_until, status="locked", payment_condition_ref="paid",
            version=1, created_at=base_time, updated_at=base_time,
        ),
    }))
    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    p_start, p_end = "2026-11-01", "2026-12-15"
    bad_svc = _extended_service(runtime, world, policy=replace(UX5_EXTENDED_POLICY, retention_policy_approved=True), clock=lambda: query_now)
    bad_metric = index(bad_svc.view(sales, p_start, p_end, "module_data", iso(query_now)))["retention_rate"]
    assert bad_metric["state"] == "unavailable" and bad_metric["gaps"]

    # Replace with properly activated entitlements, contracts, decisions and outbox events
    world.modules["M02"].repository.atomic(lambda st: (
        st.entitlements.clear(),
        st.contracts.update({
            (world.tenant_id, c1): Contract(
                c1, world.tenant_id, "app-1", "cust-1", "sig-1", "acc-1", "pkg-1",
                "C-001", "TWD", {}, base_time,
                version=2, status="effective", effective_at=base_time,
                created_at=base_time, updated_at=base_time,
            ),
            (world.tenant_id, c2): Contract(
                c2, world.tenant_id, "app-2", "cust-2", "sig-2", "acc-2", "pkg-1",
                "C-002", "TWD", {}, base_time,
                version=3, status="terminated", effective_at=base_time,
                terminated_at=term_time,
                created_at=base_time, updated_at=term_time,
            ),
        }),
        st.entitlements.update({
            (world.tenant_id, "ret-1"): Entitlement(
                "ret-1", world.tenant_id, "cust-1", c1, "svc-1", "STANDARD_ADVISORY",
                base_time, e1_until, status="active", payment_condition_ref="paid",
                last_decision_id=d1, version=2, created_at=base_time, updated_at=base_time,
            ),
            (world.tenant_id, "ret-2"): Entitlement(
                "ret-2", world.tenant_id, "cust-2", c2, "svc-2", "STANDARD_ADVISORY",
                base_time, e1_until, status="revoked", payment_condition_ref="paid",
                last_decision_id=d2_rev, version=3, created_at=base_time, updated_at=term_time,
            ),
        }),
        st.entitlement_decisions.update({
            (world.tenant_id, d1): EntitlementDecision(d1, world.tenant_id, c1, "grant", "v1", [], ["ret-1"], base_time, created_at=base_time),
            (world.tenant_id, d2): EntitlementDecision(d2, world.tenant_id, c2, "grant", "v1", [], ["ret-2"], base_time, created_at=base_time),
            (world.tenant_id, d2_rev): EntitlementDecision(d2_rev, world.tenant_id, c2, "revoke", "v1", [], ["ret-2"], term_time, created_at=term_time),
        }),
        st.outbox.update({
            (world.tenant_id, "ev-ret-1"): mk_event("ev-ret-1", "ret-1", c1, "cust-1", "active", d1, 1, 2, base_time),
            (world.tenant_id, "ev-ret-2a"): mk_event("ev-ret-2a", "ret-2", c2, "cust-2", "active", d2, 1, 2, base_time),
            (world.tenant_id, "ev-ret-2b"): mk_event("ev-ret-2b", "ret-2", c2, "cust-2", "revoked", d2_rev, 2, 3, term_time),
        }),
    ))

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
    unconn = client.post(f"{PATH}/improvements/compare", json={"work_id": "w-1"}, headers={**auth("sales-supervisor"), "Idempotency-Key": "compare-work-01"})
    assert unconn.status_code == 200 and unconn.json()["state"] == "not_connected" and unconn.json()["comparable"] is False

    # Construct a work record targeting the same group prefix over December observation window
    follow_view = client.get(f"{PATH}/metrics", params={"period_start": "2026-12-01", "period_end": "2027-01-01", "mode": "module_data", "as_of": iso(mature_now)}, headers=auth("sales-supervisor")).json()
    follow_group = index(follow_view)["rule_conversion_rate"]["groups"][0]
    sel = Selection(
        metric="automatic_reconciliation_rate", group=None,
        start="2026-11-01", end="2026-12-01", as_of="2026-12-01T00:00:00Z", record_id=row_id,
    )
    work = ImprovementWorkRecord(
        work_id="w-1", tenant_id=str(sales.tenant_id), module="M14", owner_id=str(sales.actor_id),
        selection=sel, baseline_value="0.5", baseline_numerator="1", baseline_denominator="2",
        unit="ratio", metric_version=base_view["metric_version"], source_version="m14-settlement-import-v1",
        rule_versions=(base_view["metric_version"],), target="0.8",
        observe_from="2026-12-02", observe_until="2027-01-01",
    )
    app.dependency_overrides[improvement_work_port] = lambda: _FakeWorkPort(work)
    try:
        immature = client.post(f"{PATH}/improvements/compare", json={"work_id": "w-1", "as_of": "2026-12-20T00:00:00Z"}, headers={**auth("sales-supervisor"), "Idempotency-Key": "compare-work-01"})
        assert immature.status_code == 403  # sales cannot compare finance metric

        immature_fin = client.post(f"{PATH}/improvements/compare", json={"work_id": "w-1", "as_of": "2026-12-20T00:00:00Z"}, headers={**auth("finance-operator"), "Idempotency-Key": "compare-work-01"})
        assert immature_fin.status_code == 200 and immature_fin.json()["state"] == "immature" and immature_fin.json()["comparable"] is False

        missing_src = client.post(f"{PATH}/improvements/compare", json={"work_id": "w-1", "as_of": iso(mature_now)}, headers={**auth("finance-operator"), "Idempotency-Key": "compare-work-01"})
        assert missing_src.status_code == 200 and missing_src.json()["state"] == "not_comparable" and missing_src.json()["comparable"] is False

        not_found = client.post(f"{PATH}/improvements/compare", json={"work_id": "w-missing"}, headers={**auth("finance-operator"), "Idempotency-Key": "compare-work-01"})
        assert not_found.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_g13a_complaint_rate_direction_tamper_guards_and_policy_version():
    """F1: inverse direction (complaint_rate), tampered work guards, and policy version isolation."""
    from longhao_platform.types import Principal

    tid, aid = uuid4(), uuid4()
    sup = Principal(aid, tid, "sup", frozenset({"service_supervisor"}))
    now = datetime(2026, 5, 1, 0, 0, tzinfo=UTC)

    class _ComplaintFacts:
        def __init__(self, march_num: int, source_ver: str = "m13-service-cases-v1"):
            self.march_num = march_num
            self.source_ver = source_ver

        def metric(self, tenant, mid, period, principal):
            if mid != "complaint_rate":
                return Dataset("empty")
            num = 1 if period.start.month == 1 else self.march_num
            rows = tuple(
                Sample(
                    f"c-{period.start.month}-{i}",
                    datetime(2026, period.start.month, 10, tzinfo=UTC),
                    Decimal(1 if i < num else 0),
                    Decimal(1),
                    (Evidence("M13", "service_case", f"c-{period.start.month}-{i}", datetime(2026, period.start.month, 10, tzinfo=UTC), "1"),),
                )
                for i in range(5)
            )
            return Dataset(self.source_ver, rows)

        def economy(self, tenant, period):
            raise NotImplementedError

    svc = AnalyticsService(_ComplaintFacts(4), _ComplaintFacts(4), clock=lambda: now, policy=UX5_EXTENDED_POLICY)
    mv = UX5_EXTENDED_POLICY.metric_version()
    assert mv != "ux4-kpi-v2"
    sel = Selection(metric="complaint_rate", group=None, start="2026-01-01", end="2026-02-01", as_of="2026-02-01T00:00:00Z", record_id="c-1-0")
    work = ImprovementWorkRecord(
        population_digest=ImprovementHandoff(svc).preview(sup, sel.model_dump()).population_digest,
        work_id="w-comp", tenant_id=str(tid), module="M13", owner_id=str(aid), selection=sel,
        baseline_value="0.2", baseline_numerator="1", baseline_denominator="5", unit="ratio",
        metric_version=mv, source_version="m13-service-cases-v1", rule_versions=(mv,),
        target="0.1", observe_from="2026-03-01", observe_until="2026-04-01",
    )

    # Worse complaint_rate (0.2 -> 0.8 vs target 0.1) MUST report target_met=False!
    worse = ImprovementHandoff(svc, work_port=_FakeWorkPort(work)).compare(sup, {"work_id": "w-comp", "as_of": "2026-05-01T00:00:00Z"})
    assert worse.baseline.quality[0].value == "0.2" and worse.followup.quality[0].value == "0.8"
    assert worse.comparable is True and worse.delta == "0.6" and worse.target_met is False

    # Improved complaint_rate (0.2 -> 0 vs target 0.1) MUST report target_met=True!
    svc_good = AnalyticsService(_ComplaintFacts(0), _ComplaintFacts(0), clock=lambda: now, policy=UX5_EXTENDED_POLICY)
    better = ImprovementHandoff(svc_good, work_port=_FakeWorkPort(work)).compare(sup, {"work_id": "w-comp", "as_of": "2026-05-01T00:00:00Z"})
    assert better.comparable is True and better.delta == "-0.2" and better.target_met is True

    # Tampered baseline_value, source_version, rule_versions, unit, or changed policy version MUST be not_comparable
    for label, patch in (
        ("baseline_value", {"baseline_value": "0.9"}),
        ("baseline_numerator", {"baseline_numerator": "2"}),
        ("baseline_denominator", {"baseline_denominator": "10"}),
        ("source_version", {"source_version": "obsolete"}),
        ("rule_versions", {"rule_versions": ("obsolete",)}),
        ("metric_version", {"metric_version": "ux4-kpi-v2"}),
        ("unit", {"unit": "minutes"}),
    ):
        bad = work.model_copy(update=patch)
        res = ImprovementHandoff(svc, work_port=_FakeWorkPort(bad)).compare(sup, {"work_id": "w-comp", "as_of": "2026-05-01T00:00:00Z"})
        assert res.state == "not_comparable" and res.comparable is False, label

    # Changing AnalyticsPolicy.version produces a distinct metric_version and blocks cross-policy comparison
    alt_policy = replace(UX5_EXTENDED_POLICY, version="ux5-analytics-policy-v2")
    assert alt_policy.metric_version() != mv
    svc_alt = AnalyticsService(_ComplaintFacts(0), _ComplaintFacts(0), clock=lambda: now, policy=alt_policy)
    res_alt = ImprovementHandoff(svc_alt, work_port=_FakeWorkPort(work)).compare(sup, {"work_id": "w-comp", "as_of": "2026-05-01T00:00:00Z"})
    assert res_alt.state == "not_comparable" and res_alt.comparable is False


def test_g13a_s05_decision_revision_is_distinct_from_later_generation():
    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    expiry = datetime(2026, 12, 15, tzinfo=UTC)
    decision = expiry - timedelta(days=7)
    group = "standard／2026-12／S05@1"
    selection = dict(metric="renewal_rate", group=group, start="2026-12-01", end="2027-01-01",
                     as_of="2027-01-02T00:00:00Z", record_id="ent", rule_version="S05@1.3")
    refs = (
        Evidence("M02", "expiring_entitlement", "ent", expiry, "1"),
        Evidence("M10", "source_generation", "run", decision + timedelta(days=1), "2"),
        Evidence("M10", "source_decision", "event", decision, "1"),
        Evidence("M10", "source_rule", "S05@1", decision, "S05@1.3"),
    )

    class Facts:
        evidence = refs

        def metric(self, tenant, mid, period, principal):
            if mid != "renewal_rate":
                return Dataset("empty")
            return Dataset("m10-s05", (Sample("ent", expiry, Decimal(0), Decimal(1), self.evidence,
                                              group, rule_version="S05@1.3"),))

    facts = Facts()
    handoff = ImprovementHandoff(AnalyticsService(
        facts, None, clock=lambda: datetime(2027, 1, 3, tzinfo=UTC), policy=UX5_EXTENDED_POLICY,
    ))
    snapshot = handoff.preview(sales, selection)
    assert snapshot.rule_versions == ("S05@1.3",)
    assert snapshot.evidence[1].version == "2"
    for index, change in [(0, {"id": "other"}), (2, {"version": "2"}), (3, {"id": "S05@2"}),
                          (3, {"version": "S05@1.4"}), (3, {"at": expiry + timedelta(seconds=1)})]:
        facts.evidence = (*refs[:index], replace(refs[index], **change), *refs[index + 1:])
        with pytest.raises(PlatformError) as denied:
            handoff.preview(sales, selection)
        assert denied.value.status == 409


def test_g13a_m10_cross_month_group_pairing_and_ambiguous_guard():
    """F1: M10 cohorts include month in cohort_key; compare pairs by comparable dimensions without mixing."""
    from longhao_platform.types import Principal

    tid, aid = uuid4(), uuid4()
    sales = Principal(aid, tid, "sales", frozenset({"sales_supervisor"}))
    now = datetime(2027, 3, 1, 0, 0, tzinfo=UTC)
    nov_key = "S01／online@v1／1／2026-11／seg／cmp"
    jan_key = "S01／online@v1／1／2027-01／seg／cmp"

    class _M10Facts:
        def __init__(self, ambiguous: bool = False):
            self.ambiguous = ambiguous

        def metric(self, tenant, mid, period, principal):
            if mid != "rule_conversion_rate":
                return Dataset("empty")
            if period.start.month == 11:
                rows = (
                    Sample("n1", datetime(2026, 11, 10, tzinfo=UTC), Decimal(0), Decimal(1),
                           (Evidence("M10", "source_generation", "g1", datetime(2026, 11, 10, tzinfo=UTC), "S01@1.1"),), nov_key),
                    Sample("n2", datetime(2026, 11, 11, tzinfo=UTC), Decimal(1), Decimal(1),
                           (Evidence("M10", "source_generation", "g1", datetime(2026, 11, 11, tzinfo=UTC), "S01@1.1"),), nov_key),
                )
            else:
                rows = [
                    Sample("d1", datetime(2027, 1, 10, tzinfo=UTC), Decimal(1), Decimal(1),
                           (Evidence("M10", "source_generation", "g2", datetime(2027, 1, 10, tzinfo=UTC), "S01@1.1"),), jan_key),
                    Sample("d2", datetime(2027, 1, 11, tzinfo=UTC), Decimal(1), Decimal(1),
                           (Evidence("M10", "source_generation", "g2", datetime(2027, 1, 11, tzinfo=UTC), "S01@1.1"),), jan_key),
                ]
                if self.ambiguous:
                    other_key = "S01／online@v1／1／2027-02／seg／cmp"
                    rows.append(Sample("j1", datetime(2027, 2, 5, tzinfo=UTC), Decimal(0), Decimal(1),
                                       (Evidence("M10", "source_generation", "g3", datetime(2027, 2, 5, tzinfo=UTC), "S01@1.1"),), other_key))
            return Dataset("m10-source-generation-v1", tuple(rows))

        def economy(self, tenant, period):
            raise NotImplementedError

    mv = UX5_EXTENDED_POLICY.metric_version()
    ok_svc = AnalyticsService(_M10Facts(False), _M10Facts(False), clock=lambda: now, policy=UX5_EXTENDED_POLICY)
    sel = Selection(metric="rule_conversion_rate", group=nov_key, start="2026-11-01", end="2026-12-01", as_of="2026-12-01T00:00:00Z", record_id="n1")
    work = ImprovementWorkRecord(
        population_digest=ImprovementHandoff(ok_svc).preview(sales, sel.model_dump()).population_digest,
        work_id="w-m10", tenant_id=str(tid), module="M10", owner_id=str(aid), selection=sel,
        baseline_value="0.5", baseline_numerator="1", baseline_denominator="2", unit="ratio",
        metric_version=mv, source_version="m10-source-generation-v1", rule_versions=("S01@1.1",),
        target="0.8", observe_from="2027-01-01", observe_until="2027-02-01",
    )
    ok = ImprovementHandoff(ok_svc, work_port=_FakeWorkPort(work)).compare(sales, {"work_id": "w-m10", "as_of": "2027-02-01T00:00:00Z"})
    assert ok.state == "comparable" and ok.comparable is True and ok.delta == "0.5" and ok.target_met is True
    assert ok.model_dump()["baseline"]["record_ids"] == ("n1", "n2")
    assert ok.followup.record_ids == ("d1", "d2")
    assert ok.followup.rule_versions == work.rule_versions and ok.selection == sel
    assert ok.baseline.accounting is None and ok.contribution_delta is None
    assert ok.baseline.population_digest == work.population_digest != ok.followup.population_digest
    for digest in (None, ok.followup.population_digest):
        wrong = work.model_copy(update={"population_digest": digest})
        blocked = ImprovementHandoff(ok_svc, work_port=_FakeWorkPort(wrong)).compare(sales, {"work_id": "w-m10"})
        assert not blocked.comparable and blocked.target_met is None and blocked.baseline is None

    class Drift(_M10Facts):
        def metric(self, tenant, mid, period, principal):
            data = super().metric(tenant, mid, period, principal)
            if not data.samples:
                return data
            first, second = data.samples
            if drift == "swap" and period.start.month == 11:
                second = replace(second, id="other")
            if drift == "overlap" and period.start.month == 1:
                second = replace(second, id="n2")
            if drift == "version" and period.start.month == 1:
                return replace(data, version="other")
            if period.start.month == 1:
                if drift == "month":
                    second = replace(second, group=nov_key)
                    first = replace(first, group=nov_key)
                if drift in ("generation", "rule"):
                    second = replace(second, evidence=(replace(second.evidence[0], **(
                        {"at": datetime(2026, 11, 11, tzinfo=UTC)} if drift == "generation" else {"version": "S01@1.2"}
                    )),))
            return replace(data, samples=(first, second))

    for drift in ("swap", "overlap", "version", "generation", "rule", "month"):
        changed = AnalyticsService(Drift(), None, clock=lambda: now, policy=UX5_EXTENDED_POLICY)
        blocked = ImprovementHandoff(changed, work_port=_FakeWorkPort(work)).compare(sales, {"work_id": "w-m10"})
        assert not blocked.comparable and blocked.target_met is None, drift
    filtered = sel.model_copy(update={"source": "S01", "rule_version": "S01@1.1"})
    for bad in (work.model_copy(update={"population_digest": None}), work.model_copy(update={"selection": filtered})):
        blocked = ImprovementHandoff(ok_svc, work_port=_FakeWorkPort(bad)).compare(sales, {"work_id": work.work_id})
        assert not blocked.comparable and blocked.target_met is None
    bound = ImprovementHandoff(ok_svc).preview(sales, filtered.model_dump())
    filtered_work = work.model_copy(update={"selection": filtered, "population_digest": bound.population_digest})
    compared = ImprovementHandoff(ok_svc, work_port=_FakeWorkPort(filtered_work)).compare(sales, {"work_id": work.work_id})
    assert compared.comparable and compared.selection == filtered
    assert compared.baseline.population_digest != ok.baseline.population_digest

    # Same Taipei day between snapshot as_of (2026-12-01) and observe_from (2026-12-01) MUST be not_comparable!
    same_day_work = work.model_copy(update={"observe_from": "2026-12-01", "observe_until": "2027-01-01"})
    same_day = ImprovementHandoff(ok_svc, work_port=_FakeWorkPort(same_day_work)).compare(sales, {"work_id": "w-m10", "as_of": "2027-02-01T00:00:00Z"})
    assert same_day.state == "not_comparable" and same_day.comparable is False and same_day.target_met is None

    # Two distinct months in observation window matching same comparable dims -> refuse mixing!
    amb_work = work.model_copy(update={"observe_until": "2027-03-01"})
    amb_svc = AnalyticsService(_M10Facts(True), _M10Facts(True), clock=lambda: now, policy=UX5_EXTENDED_POLICY)
    amb = ImprovementHandoff(amb_svc, work_port=_FakeWorkPort(amb_work)).compare(sales, {"work_id": "w-m10", "as_of": "2027-03-01T00:00:00Z"})
    assert amb.state == "not_comparable" and amb.comparable is False


def test_g11_submit_lookup_first_and_idempotency_key_header_alignment():
    """F4/F6: UX5_EXTENDED_POLICY recovers accepted submit even after preview changes and enforces Idempotency-Key header."""
    from fastapi import FastAPI
    from longhao_platform.types import Principal

    tid, aid = uuid4(), uuid4()
    sup = Principal(aid, tid, "sup", frozenset({"service_supervisor"}))
    now = datetime(2026, 5, 1, 0, 0, tzinfo=UTC)

    class _MutableFacts:
        def __init__(self):
            self.ver = "m13-service-cases-v1"

        def metric(self, tenant, mid, period, principal):
            if mid != "complaint_rate":
                return Dataset("empty")
            return Dataset(self.ver, (Sample("c1", datetime(2026, 1, 10, tzinfo=UTC), Decimal(0), Decimal(1),
                (Evidence("M13", "service_case", "c1", datetime(2026, 1, 10, tzinfo=UTC), "1"),)),))

        def economy(self, tenant, period):
            raise NotImplementedError

    facts = _MutableFacts()
    svc = AnalyticsService(facts, facts, clock=lambda: now, policy=UX5_EXTENDED_POLICY)
    handoff = ImprovementHandoff(svc)
    sel = {"metric": "complaint_rate", "group": None, "start": "2026-01-01", "end": "2026-02-01", "as_of": "2026-02-01T00:00:00Z", "record_id": "c1"}
    snap = handoff.preview(sup, sel)
    writes = {}
    calls = []

    class _Port:
        def lookup(self, p, cmd):
            calls.append("lookup")
            return writes.get(cmd.request.idempotency_key)

        def execute(self, p, cmd):
            calls.append("execute")
            r = Receipt(digest=cmd.digest, work_id="m13-w1")
            writes[cmd.request.idempotency_key] = r
            raise TimeoutError("lost")

    payload = {
        "selection": sel, "fingerprint": snap.fingerprint, "module": "M13", "owner_id": str(aid),
        "problem": "客訴", "measure": "改善", "target": "0.1", "observe_from": "2026-03-01", "observe_until": "2026-04-01",
        "expected_version": 0, "idempotency_key": "ux5-ext-sub-01",
    }
    first = ImprovementHandoff(svc, {"M13": _Port()}).submit(sup, payload)
    assert first.state == "unknown"
    # Mutate source version AFTER initial timed-out write; replay MUST still recover receipt!
    facts.ver = "m13-service-cases-v2"
    recovered = ImprovementHandoff(svc, {"M13": _Port()}).submit(sup, payload, lookup_only=True)
    assert recovered.state == "confirmed" and recovered.work_id == "m13-w1"
    assert calls == ["lookup", "execute", "lookup"]

    # HTTP Idempotency-Key enforcement under UX5_EXTENDED_POLICY
    app = FastAPI()
    @app.exception_handler(PlatformError)
    async def _err(_req, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=exc.status, content={"code": exc.code, "detail": exc.detail})
    app.include_router(analytics_router(svc, lambda: sup), prefix="/api/v1")
    app.dependency_overrides[improvement_ports] = lambda: {"M13": _Port()}
    with TestClient(app) as c:
        # Missing header -> 422
        assert c.post("/api/v1/analytics/improvements/preview", json=sel).status_code == 422
        # Missing If-Match -> 428
        assert c.post("/api/v1/analytics/improvements/submit", json=payload, headers={"Idempotency-Key": "ux5-ext-sub-01"}).status_code == 428
        # Mismatched If-Match vs expected_version -> 422
        assert c.post("/api/v1/analytics/improvements/submit", json=payload, headers={"Idempotency-Key": "ux5-ext-sub-01", "If-Match": '"99"'}).status_code == 422
        # Mismatched header vs body -> 422
        assert c.post("/api/v1/analytics/improvements/submit", json=payload, headers={"Idempotency-Key": "different-key-1", "If-Match": '"0"'}).status_code == 422
        # Matching header + body recovers confirmed receipt
        ok = c.post("/api/v1/analytics/improvements/submit", json=payload, headers={"Idempotency-Key": "ux5-ext-sub-01", "If-Match": '"0"'})
        assert ok.status_code == 200 and ok.json() == {"state": "confirmed", "work_id": "m13-w1"}
        # Header-only without body idempotency_key succeeds too
        no_body_key = {k: v for k, v in payload.items() if k != "idempotency_key"}
        ok2 = c.post("/api/v1/analytics/improvements/submit", json=no_body_key, headers={"Idempotency-Key": "ux5-ext-sub-01", "If-Match": '"0"'})
        assert ok2.status_code == 200 and ok2.json() == {"state": "confirmed", "work_id": "m13-w1"}


# ---------------------------------------------------------------------------
# PR #632 Second Review Regressions (F1, F3, F4, F5)
# ---------------------------------------------------------------------------


def test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering(monkeypatch):
    """F1: Multiple official change_crm_source_case commands preserve prior as_of snapshots and ordering invariance."""
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=TAIPEI)
    t_int = t0 + timedelta(minutes=10)
    t_mid = t0 + timedelta(minutes=15)
    t_def = t0 + timedelta(minutes=20)
    t_after_def = t0 + timedelta(minutes=25)
    t_close = t0 + timedelta(minutes=30)
    now = t0 + timedelta(minutes=40)
    runtime, _app, _client, world, s = subflow._make_runtime_and_seeder(monkeypatch, clock=lambda: now)
    m10 = world.service("M10", "service")
    m10.source_inputs = SyntheticSourceInputs(world, t0)
    m10._clock = lambda: t0
    gen = generate(s, "S01")
    row0 = gen.body["decisions"][0]
    path = case_path(row0)
    owner = actor_for(s, row0)
    opp_id = row0["opportunity_id"]
    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    svc = _extended_service(runtime, world, clock=lambda: now)

    def outcome_at(at: datetime) -> str:
        res = svc.records(sales, "rule_conversion_rate", "2026-12-01", "2027-01-01", "module_data", iso(at), None, 0, 20)
        return next(r for r in res["records"] if r["id"] == opp_id)["outcome"]

    # 1. 09:10 interested
    m10._clock = lambda: t_int
    r1 = s.call(owner, "POST", path, {
        "action": "record_outcome",
        "outcome": "interested",
        "contacted_at": iso(t_int),
        "channel": "phone",
        "need_summary": "合成客戶詢問研究方案內容",
        "next_step": "call back",
    }, etag=s.call(owner, "GET", path).etag)
    assert r1.status == 200
    assert outcome_at(t0 + timedelta(minutes=5)) == "uncontacted"
    assert outcome_at(t_mid) == "interested"

    # 2. 09:20 deferred -> 09:15 snapshot MUST STILL be interested!
    m10._clock = lambda: t_def
    r2 = s.call(owner, "POST", path, {
        "action": "record_outcome",
        "outcome": "deferred",
        "next_step": "next week",
        "next_step_due_at": iso(t_def + timedelta(days=7)),
    }, etag=s.call(owner, "GET", path).etag)
    assert r2.status == 200
    assert outcome_at(t_mid) == "interested"
    assert outcome_at(t_after_def) == "deferred"

    # 3. 09:30 close_failed(declined) -> prior snapshots stay exact!
    m10._clock = lambda: t_close
    r3 = s.call(owner, "POST", path, {"action": "close_failed", "outcome": "declined"},
                etag=s.call(owner, "GET", path).etag)
    assert r3.status == 200
    assert outcome_at(t_mid) == "interested"
    assert outcome_at(t_after_def) == "deferred"
    assert outcome_at(t_close + timedelta(minutes=5)) == "declined"

    # 4. Reversing idempotency store order yields identical historical snapshots
    world.modules["M10"].repository.atomic(
        lambda st: setattr(st, "idempotency", dict(reversed(list(st.idempotency.items()))))
    )
    assert outcome_at(t_mid) == "interested"
    assert outcome_at(t_after_def) == "deferred"
    assert outcome_at(t_close + timedelta(minutes=5)) == "declined"


def test_g12d_retention_start_and_half_open_end_boundaries():
    """F3: Retention requires active contract & entitlement at valid_from and uses half-open valid_until > milestone."""
    from modules.contracts_entitlements.domain import wire_time

    base = datetime(2026, 9, 1, 9, 0, tzinfo=TAIPEI)
    milestone = base + timedelta(days=90)  # 2026-11-30 09:00 +08:00
    cutoff = base + timedelta(days=100)    # 2026-12-10 09:00 +08:00
    tid = str(uuid4())
    period = Period.parse("2026-11-01", "2026-12-15", iso(cutoff), cutoff)
    policy = replace(UX5_EXTENDED_POLICY, retention_policy_approved=True)

    def run_case(effective_at: datetime, activated_at: datetime, valid_until: datetime):
        cid, eid, did, evid = str(uuid4()), str(uuid4()), str(uuid4()), str(uuid4())
        state = SimpleNamespace(
            contracts={(tid, cid): Contract(
                cid, tid, "app", "cust", "sig", "acc", "pkg", "C1", "TWD", {}, base,
                version=2, status="effective", effective_at=effective_at,
                created_at=base, updated_at=effective_at,
            )},
            entitlements={(tid, eid): Entitlement(
                eid, tid, "cust", cid, "svc", "STANDARD_ADVISORY", base, valid_until,
                status="active", payment_condition_ref="paid", last_decision_id=did,
                version=2, created_at=base, updated_at=activated_at,
            )},
            entitlement_decisions={(tid, did): EntitlementDecision(
                did, tid, cid, "grant", "v1", [], [eid], activated_at, created_at=activated_at,
            )},
            outbox={(tid, evid): M02OutboxEvent(
                event_id=evid, event_type="entitlement.changed", tenant_id=tid,
                aggregate_type="entitlement", aggregate_id=eid, aggregate_version=2, sequence_no=1,
                correlation_id=str(uuid4()), causation_id=None, idempotency_key=evid,
                classification="internal",
                payload={"entitlement_id": eid, "customer_id": "cust", "contract_id": cid,
                         "state": "active", "decision_id": did, "valid_until": wire_time(valid_until)},
                occurred_at=activated_at, emitted_at=activated_at,
            )},
        )
        return ModuleFacts._retention(state, tid, period, policy)

    # Boundary 1: activated only at milestone (11/30 09:00) -> NOT active at start -> unavailable gap!
    late_start = run_case(milestone, milestone, datetime(2026, 12, 1, 9, 0, tzinfo=TAIPEI))
    assert late_start.samples == () and late_start.gaps

    # Boundary 2: active at start, valid_until EXACTLY equals milestone (11/30 09:00) -> half-open churned (0/1)!
    exact_end = run_case(base, base, milestone)
    assert not exact_end.gaps
    assert [(s.outcome, str(s.numerator), str(s.denominator)) for s in exact_end.samples] == [("churned", "0", "1")]

    # Control: active at start, valid_until after milestone (12/01 09:00) -> retained (1/1)!
    normal = run_case(base, base, datetime(2026, 12, 1, 9, 0, tzinfo=TAIPEI))
    assert not normal.gaps
    assert [(s.outcome, str(s.numerator), str(s.denominator)) for s in normal.samples] == [("retained", "1", "1")]


def test_g4_g5_data_gap_dispatch_group_and_filter_context():
    """F4/F5: DataGapHandoff validates group/filter gaps and supports lookup-first recovery across version bumps."""
    from longhao_platform.types import Principal

    tid, aid = uuid4(), uuid4()
    sales = Principal(aid, tid, "sales", frozenset({"sales_supervisor"}))
    now = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
    s01_key = "S01／o@1／1／2026-12／seg／cmp"
    s02_key = "S02／o@1／1／2026-12／seg／cmp"

    class SegFacts:
        def metric(self, tenant, mid, period, principal):
            if mid != "rule_conversion_rate":
                return Dataset("empty")
            t_ev = datetime(2026, 12, 10, 1, 0, tzinfo=UTC)
            return Dataset("m10-source-generation-v1", (
                Sample("o1", t_ev, Decimal(1), Decimal(1), (Evidence("M10", "source_generation", "g1", t_ev, "S01@1.1"),), s01_key, minimum_sample=2, source_code="S01"),
                Sample("o2", t_ev, Decimal(0), Decimal(1), (Evidence("M10", "source_generation", "g1", t_ev, "S01@1.1"),), s01_key, minimum_sample=2, source_code="S01"),
                Sample("o3", t_ev, Decimal(0), Decimal(1), (Evidence("M10", "source_generation", "g2", t_ev, "S02@1.1"),), s02_key, minimum_sample=2, source_code="S02"),
            ))

        def economy(self, tenant, period):
            raise NotImplementedError

    svc = AnalyticsService(SegFacts(), SegFacts(), clock=lambda: now, policy=UX5_EXTENDED_POLICY)
    port = _FakeDataGapPort(sales, str(aid), expected_version=1)
    handoff = DataGapHandoff(svc, {"M10": port})
    base = {
        "scope": "metric", "metric": "rule_conversion_rate",
        "start": "2026-12-01", "end": "2027-01-01", "as_of": iso(now),
        "module": "M10", "owner_id": str(aid), "gap_summary": "補 S02 樣本",
        "expected_version": 1,
    }

    # Aggregate visibility alone never grants detail-based dispatch or receipt access.
    for lookup_only in (False, True):
        with pytest.raises(PlatformError) as denied:
            handoff.dispatch(replace(sales, roles=frozenset({"marketing"})),
                             {**base, "group": s02_key, "idempotency_key": "f4-s02-grp-01"},
                             lookup_only=lookup_only)
        assert denied.value.status == 403
        assert not port.calls

    # Group with gap (S02) succeeds, including timeout + version bump 1->2 recovery!
    port.timeout_once = True
    first = handoff.dispatch(sales, {**base, "group": s02_key, "idempotency_key": "f4-s02-grp-01"})
    assert first.state == "unknown"
    port.expected_version = 2
    recovered = handoff.dispatch(sales, {**base, "group": s02_key, "idempotency_key": "f4-s02-grp-01"})
    assert recovered.state == "confirmed" and recovered.work_id == "gap-work-1"

    # New key with stale expected_version=1 MUST fail with 409 VERSION_CONFLICT (never creates with old version)
    with pytest.raises(PlatformError) as stale_err:
        handoff.dispatch(sales, {**base, "group": s02_key, "idempotency_key": "f4-s02-grp-02"})
    assert stale_err.value.status == 409 and stale_err.value.code == "VERSION_CONFLICT"

    # Source-filtered S02 succeeds, unfiltered metric citing S02 gap succeeds
    res_s02 = handoff.dispatch(sales, {**base, "expected_version": 2, "source": "S02", "idempotency_key": "f4-s02-src-01"})
    assert res_s02.state == "confirmed"
    res_top = handoff.dispatch(sales, {**base, "expected_version": 2, "idempotency_key": "f4-top-01"})
    assert res_top.state == "confirmed"

    # Complete group S01 / source S01 rejected with 409 DATA_GAP_NOT_PRESENT
    for bad in ({"group": s01_key, "idempotency_key": "f4-s01-grp-01"}, {"source": "S01", "idempotency_key": "f4-s01-src-01"}):
        with pytest.raises(PlatformError) as err:
            handoff.dispatch(sales, {**base, "expected_version": 2, **bad})
        assert err.value.status == 409 and err.value.code == "DATA_GAP_NOT_PRESENT"

    # Economics scope rejects metric/group/dimension filters with 422
    with pytest.raises(PlatformError) as econ_err:
        handoff.dispatch(sales, {
            **base, "scope": "economics", "metric": None, "source": "S01", "expected_version": 2,
            "idempotency_key": "f4-econ-bad-01",
        })
    assert econ_err.value.status == 422 and econ_err.value.code == "DATA_GAP_INVALID"


# ---------------------------------------------------------------------------
# PR #632 Third Review Regressions (G6c/G9, G10/G13a)
# ---------------------------------------------------------------------------


def test_g6c_g9_renewal_price_full_invoice_reconciliation_and_topup_snapshots(monkeypatch):
    """PR #632 R3-1: Confirm full invoice settlement at as_of; never infer discount from partial/multi/overpayment."""
    from modules.contracts_entitlements.domain import ContractService
    from modules.crm.domain import ClaimRecord, Conversion
    from modules.crm.synthetic_sources import OFFERS
    from modules.finance_control.domain import Invoice, InvoiceLine, OutboxEvent as M14OutboxEvent, Payment

    runtime, world, period, after_expiry, _ent_id = _one_expired_s05_world(monkeypatch)
    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    s05_dec = next(
        d for (t, _), d in world.modules["M10"].repository.snapshot().source_decisions.items()
        if t == world.tenant_id and d.signal.source == "S05"
    )
    list_amount = Decimal(OFFERS["standard"].amount)  # 24000
    decided_at = s05_dec.evaluated_at + timedelta(days=1)
    t1 = after_expiry + timedelta(hours=1)
    t2 = t1 + timedelta(hours=2)
    t3 = t2 + timedelta(hours=2)
    query_clock = t3 + timedelta(hours=2)
    svc = _extended_service(runtime, world, clock=lambda: query_clock)

    cs_id, app_id, contract_id_new, win_id = str(uuid4()), str(uuid4()), str(uuid4()), str(uuid4())
    inv_id, inv2_id = str(uuid4()), str(uuid4())
    pay1_id, pay2_id, pay3_id = str(uuid4()), str(uuid4()), str(uuid4())
    ev1_id, ev2_id, ev3_id = str(uuid4()), str(uuid4()), str(uuid4())

    def seed_crm_and_m02(st_m10, st_m02):
        opp_id = s05_dec.opportunity_id or str(uuid4())
        if s05_dec.opportunity_id is None:
            st_m10.source_decisions[(world.tenant_id, s05_dec.signal.id)] = replace(s05_dec, opportunity_id=opp_id)
        st_m10.conversions[(world.tenant_id, win_id)] = Conversion(
            id=win_id, tenant_id=world.tenant_id, version=2,
            created_at=decided_at, updated_at=decided_at,
            customer_id=s05_dec.signal.customer_id, opportunity_id=opp_id,
            contract_service_id=cs_id, application_id=app_id,
            conversion_kind="renewal", finance_transaction_ref=pay1_id,
            claimed_salesperson_id=str(sales.actor_id),
            claim_history=(ClaimRecord(str(sales.actor_id), ("act-1",), decided_at, "renewal"),),
            evidence_activity_ids=("act-1",), decision_status="approved",
            sales_actor_id=str(sales.actor_id), decided_by=str(sales.actor_id), decision_at=decided_at,
        )
        st_m02.contracts[(world.tenant_id, contract_id_new)] = Contract(
            contract_id_new, world.tenant_id, app_id, s05_dec.signal.customer_id, "sig-r3", "acc-r3", "pkg-r3",
            "C-REN-R3", "TWD", {}, decided_at, version=2, status="effective", effective_at=decided_at,
            created_at=decided_at, updated_at=decided_at,
        )
        st_m02.contract_services[(world.tenant_id, cs_id)] = ContractService(
            id=cs_id, tenant_id=world.tenant_id, contract_id=contract_id_new,
            service_code="STANDARD_ADVISORY", service_chain_id="standard_advisory",
            starts_at=decided_at, ends_at=decided_at + timedelta(days=365),
            untaxed_contract_amount=str(int(list_amount)), tax_profile_ref="tax-2026",
            features_snapshot={"quoted_price": {"amount": str(int(list_amount)), "currency": "TWD"}},
            created_at=decided_at, updated_at=decided_at,
        )

    world.modules["M10"].repository.atomic(lambda st: world.modules["M02"].repository.atomic(lambda st2: seed_crm_and_m02(st, st2)))

    def mk_invoice(iid, untaxed, paid_amount, status, *, tax=Decimal("0"), service_id=cs_id, num="INV-R3-1"):
        return Invoice(
            id=iid, tenant_id=world.tenant_id, customer_id=s05_dec.signal.customer_id,
            contract_id=contract_id_new, invoice_number=num,
            invoice_date=decided_at.date(), due_date=decided_at.date(),
            invoice_type="service", currency="TWD",
            lines=[InvoiceLine(
                id=f"line-{iid}", line_no=1, contract_service_id=service_id,
                service_code="STANDARD_ADVISORY", service_period_start=decided_at.date(),
                service_period_end=(decided_at + timedelta(days=365)).date(), quantity=1,
                untaxed_amount=untaxed, tax_amount=tax, tax_code="taxable", tax_mapping_version="tax-2026",
            )],
            status=status, paid_amount=paid_amount, version=1, created_at=decided_at, updated_at=decided_at,
        )

    def mk_payment(pid, iid, amount, paid_at, *, app=app_id):
        return Payment(
            id=pid, tenant_id=world.tenant_id, customer_id=s05_dec.signal.customer_id,
            application_id=app, invoice_id=iid, amount=amount, currency="TWD",
            method="card", return_route="/return", provider="mock_psp",
            provider_transaction_id=f"tx-{pid}", checkout_url="https://example.invalid/pay",
            expires_at=paid_at + timedelta(hours=1), status="paid", paid_at=paid_at,
            version=2, created_at=paid_at, updated_at=paid_at,
        )

    def mk_ev(eid, pid, iid, occurred_at, *, app=app_id):
        return M14OutboxEvent(
            event_id=eid, event_type="finance.payment_confirmed", tenant_id=world.tenant_id,
            aggregate_type="payment", aggregate_id=pid, aggregate_version=2, sequence_no=1,
            correlation_id=str(uuid4()), causation_id=None, idempotency_key=eid,
            classification="customer_confidential",
            payload={"payment_id": pid, "application_id": app, "invoice_id": iid, "confirmed_at": iso(occurred_at)},
            occurred_at=occurred_at, emitted_at=occurred_at,
        )

    def read_row(as_of: datetime | None = None):
        row, = svc.records(
            sales, "renewal_rate", period["period_start"], period["period_end"],
            period["mode"], iso(as_of) if as_of else None, None, 0, 20,
        )["records"]
        return row

    def reset_m14(invoices, payments, events):
        def _apply(st):
            st.invoices.clear()
            st.payments.clear()
            st.outbox.clear()
            for inv in invoices:
                st.invoices[(world.tenant_id, inv.id)] = inv
            for p in payments:
                st.payments[(world.tenant_id, p.id)] = p
            for ev in events:
                st.outbox[(world.tenant_id, ev.event_id)] = ev
        world.modules["M14"].repository.atomic(_apply)

    def assert_unverified(row):
        assert row["outcome"] == "renewed"
        assert row["context"]["actual_price_amount"] is None
        assert row["context"]["actual_price_currency"] is None
        assert row["context"]["price_basis"] == "actual_price_unverified"
        assert not any(ref["module"] == "M14" for ref in row["sources"])

    # 1. Partial payment (Codex2 exact probe): Invoice issued 24000, paid 23000 -> MUST stay renewed, no M14 sources
    reset_m14(
        [mk_invoice(inv_id, list_amount, Decimal("23000"), "issued")],
        [mk_payment(pay1_id, inv_id, Decimal("23000"), t1)],
        [mk_ev(ev1_id, pay1_id, inv_id, t1)],
    )
    assert_unverified(read_row())

    # 2. Subsequent top-up payment (23000 at t1 + 1000 at t2 = 24000): pre-top-up vs post-top-up snapshots
    reset_m14(
        [mk_invoice(inv_id, list_amount, list_amount, "paid")],
        [mk_payment(pay1_id, inv_id, Decimal("23000"), t1), mk_payment(pay2_id, inv_id, Decimal("1000"), t2)],
        [mk_ev(ev1_id, pay1_id, inv_id, t1), mk_ev(ev2_id, pay2_id, inv_id, t2)],
    )
    pre_topup = read_row(t1 + timedelta(minutes=30))
    assert_unverified(pre_topup)

    post_topup = read_row(t2 + timedelta(minutes=30))
    assert post_topup["outcome"] == "renewed_at_list_price"
    assert post_topup["context"]["actual_price_amount"] == "24000"
    assert post_topup["context"]["actual_price_currency"] == "TWD"
    assert post_topup["context"]["price_basis"] == "offer_amount"
    m14_refs = {(r["resource"], r["id"]) for r in post_topup["sources"] if r["module"] == "M14"}
    assert {
        ("invoice", inv_id),
        ("confirmed_payment", pay1_id),
        ("confirmed_payment", pay2_id),
        ("finance.payment_confirmed", ev1_id),
        ("finance.payment_confirmed", ev2_id),
    } <= m14_refs

    # Reversing payments and outbox order produces identical pre/post snapshots
    world.modules["M14"].repository.atomic(lambda st: (
        setattr(st, "payments", dict(reversed(list(st.payments.items())))),
        setattr(st, "outbox", dict(reversed(list(st.outbox.items())))),
    ))
    assert read_row(t1 + timedelta(minutes=30)) == pre_topup
    assert read_row(t2 + timedelta(minutes=30)) == post_topup

    # 3a. Multi-payment overpayment (23000 + 1000 + 500 = 24500 > 24000)
    reset_m14(
        [mk_invoice(inv_id, list_amount, Decimal("24500"), "paid")],
        [
            mk_payment(pay1_id, inv_id, Decimal("23000"), t1),
            mk_payment(pay2_id, inv_id, Decimal("1000"), t2),
            mk_payment(pay3_id, inv_id, Decimal("500"), t3),
        ],
        [
            mk_ev(ev1_id, pay1_id, inv_id, t1),
            mk_ev(ev2_id, pay2_id, inv_id, t2),
            mk_ev(ev3_id, pay3_id, inv_id, t3),
        ],
    )
    assert read_row(t2 + timedelta(minutes=30))["outcome"] == "renewed_at_list_price"
    assert_unverified(read_row(t3 + timedelta(minutes=30)))

    # 3b. Single-payment overpayment (invoice 24000, payment 25000)
    reset_m14(
        [mk_invoice(inv_id, list_amount, Decimal("25000"), "paid")],
        [mk_payment(pay1_id, inv_id, Decimal("25000"), t1)],
        [mk_ev(ev1_id, pay1_id, inv_id, t1)],
    )
    assert_unverified(read_row())

    # 4a. Multi-payment still partial (12000 + 11000 = 23000 < 24000)
    reset_m14(
        [mk_invoice(inv_id, list_amount, Decimal("23000"), "issued")],
        [mk_payment(pay1_id, inv_id, Decimal("12000"), t1), mk_payment(pay2_id, inv_id, Decimal("11000"), t2)],
        [mk_ev(ev1_id, pay1_id, inv_id, t1), mk_ev(ev2_id, pay2_id, inv_id, t2)],
    )
    assert_unverified(read_row())

    # 4b. Multi-payment with mismatched application_id on second payment
    reset_m14(
        [mk_invoice(inv_id, list_amount, list_amount, "paid")],
        [mk_payment(pay1_id, inv_id, Decimal("23000"), t1), mk_payment(pay2_id, inv_id, Decimal("1000"), t2, app="other-app")],
        [mk_ev(ev1_id, pay1_id, inv_id, t1), mk_ev(ev2_id, pay2_id, inv_id, t2, app="other-app")],
    )
    assert_unverified(read_row())

    # 4c. Multi-payment where second payment lacks finance.payment_confirmed event
    reset_m14(
        [mk_invoice(inv_id, list_amount, list_amount, "paid")],
        [mk_payment(pay1_id, inv_id, Decimal("23000"), t1), mk_payment(pay2_id, inv_id, Decimal("1000"), t2)],
        [mk_ev(ev1_id, pay1_id, inv_id, t1)],
    )
    assert_unverified(read_row())

    # 4d. Payment with invoice_id=None
    reset_m14(
        [],
        [mk_payment(pay1_id, None, list_amount, t1)],
        [mk_ev(ev1_id, pay1_id, None, t1)],
    )
    assert_unverified(read_row())

    # 4e. Two non-void invoices covering the same contract_service_id
    reset_m14(
        [
            mk_invoice(inv_id, list_amount, list_amount, "paid", num="INV-R3-1"),
            mk_invoice(inv2_id, Decimal("1000"), Decimal("0"), "issued", num="INV-R3-2"),
        ],
        [mk_payment(pay1_id, inv_id, list_amount, t1)],
        [mk_ev(ev1_id, pay1_id, inv_id, t1)],
    )
    assert_unverified(read_row())

    # 4f. Non-zero tax invoice (untaxed=24000, tax=1200, total=25200, paid=25200)
    reset_m14(
        [mk_invoice(inv_id, list_amount, Decimal("25200"), "paid", tax=Decimal("1200"))],
        [mk_payment(pay1_id, inv_id, Decimal("25200"), t1)],
        [mk_ev(ev1_id, pay1_id, inv_id, t1)],
    )
    assert_unverified(read_row())

    # 5. Paid-in-full true discount preserved (untaxed=23000, tax=0, paid=23000)
    reset_m14(
        [mk_invoice(inv_id, Decimal("23000"), Decimal("23000"), "paid")],
        [mk_payment(pay1_id, inv_id, Decimal("23000"), t1)],
        [mk_ev(ev1_id, pay1_id, inv_id, t1)],
    )
    r_disc = read_row()
    assert r_disc["outcome"] == "renewed_discounted"
    assert r_disc["context"]["actual_price_amount"] == "23000"
    assert r_disc["context"]["actual_price_currency"] == "TWD"
    assert r_disc["context"]["price_basis"] == "offer_amount"
    assert any(ref["module"] == "M14" and ref["resource"] == "invoice" and ref["id"] == inv_id for ref in r_disc["sources"])
    assert any(ref["module"] == "M14" and ref["resource"] == "confirmed_payment" and ref["id"] == pay1_id for ref in r_disc["sources"])


def test_g10_g13a_submit_observe_window_366_limit_and_recovery():
    """PR #632 R3-3: Reject new proposals with observe window > 366 days before write, preserve original-key recovery."""
    from longhao_platform.types import Principal
    from modules.analytics.improvement_handoff import Request, _digest

    tid, aid = uuid4(), uuid4()
    sup = Principal(aid, tid, "sup", frozenset({"service_supervisor"}))
    fin = Principal(aid, tid, "fin", frozenset({"finance_operator"}))
    now = datetime(2027, 4, 5, 0, 0, tzinfo=UTC)

    class _MutableFacts:
        def __init__(self, metric_id: str, ver: str, module: str, resource: str, rec_id: str):
            self.metric_id = metric_id
            self.ver = ver
            self.module = module
            self.resource = resource
            self.rec_id = rec_id

        def metric(self, tenant, mid, period, principal):
            if mid != self.metric_id:
                return Dataset("empty")
            return Dataset(self.ver, (Sample(
                self.rec_id, datetime(2026, 1, 10, tzinfo=UTC), Decimal(0), Decimal(1),
                (Evidence(self.module, self.resource, self.rec_id, datetime(2026, 1, 10, tzinfo=UTC), "1"),),
            ),))

        def economy(self, tenant, period):
            raise NotImplementedError

    cases = (
        (UX5_EXTENDED_POLICY, sup, "complaint_rate", "M13", "service_case", "c1", "m13-service-cases-v1"),
        (DEFAULT_POLICY, fin, "automatic_reconciliation_rate", "M14", "settlement_import", "si-1", "m14-settlement-import-v1"),
    )

    for policy, actor, metric_id, module, resource, rec_id, ver in cases:
        sel = {
            "metric": metric_id, "group": None,
            "start": "2026-01-01", "end": "2026-02-01",
            "as_of": "2026-02-01T00:00:00Z", "record_id": rec_id,
        }
        facts = _MutableFacts(metric_id, ver, module, resource, rec_id)
        svc = AnalyticsService(facts, facts, clock=lambda: now, policy=policy)
        snap = ImprovementHandoff(svc).preview(actor, sel)
        calls: list[str] = []
        writes: dict[str, Receipt] = {}

        class _Port:
            def lookup(self, _p, cmd):
                calls.append("lookup")
                return writes.get(cmd.request.idempotency_key)

            def execute(self, _p, cmd):
                calls.append("execute")
                r = Receipt(digest=cmd.digest, work_id=f"{module}-366-ok")
                writes[cmd.request.idempotency_key] = r
                return r

        def make_payload(observe_until: str, key: str):
            return {
                "selection": sel, "fingerprint": snap.fingerprint, "module": module, "owner_id": str(aid),
                "problem": "客訴", "measure": "改善", "target": "0.1",
                "observe_from": "2026-03-01", "observe_until": observe_until,
                "expected_version": 0, "idempotency_key": key,
            }

        handoff = ImprovementHandoff(svc, {module: _Port()})

        # Exact 366 days (2026-03-01 -> 2027-03-02): allowed and Period.parse accepts it
        ok_366 = handoff.submit(actor, make_payload("2027-03-02", "obs-366-ok"))
        assert ok_366.state == "confirmed" and ok_366.work_id == f"{module}-366-ok"
        assert Period.parse("2026-03-01", "2027-03-02", "2027-03-05T00:00:00Z", now).start == date(2026, 3, 1)

        # compare() does not raise 422 on 366-day window
        work_366 = ImprovementWorkRecord(
            work_id=f"{module}-366-ok", tenant_id=str(tid), module=module, owner_id=str(aid),
            selection=Selection.model_validate(sel),
            baseline_value="0", baseline_numerator="0", baseline_denominator="1",
            unit="ratio", metric_version=policy.metric_version(), source_version=ver,
            rule_versions=(policy.metric_version(),), target="0.1",
            observe_from="2026-03-01", observe_until="2027-03-02",
        )
        cmp_res = ImprovementHandoff(svc, work_port=_FakeWorkPort(work_366)).compare(
            actor, {"work_id": f"{module}-366-ok", "as_of": "2027-03-05T00:00:00Z"},
        )
        assert cmp_res.state in {"not_comparable", "comparable"}

        # 367 days and 396 days (Codex2 probe 2027-04-01): rejected 422 with zero execute writes
        for until_day, key in (("2027-03-03", "obs-367-bad"), ("2027-04-01", "obs-396-bad")):
            calls.clear()
            with pytest.raises(PlatformError) as err:
                handoff.submit(actor, make_payload(until_day, key))
            assert err.value.status == 422 and err.value.code == "IMPROVEMENT_INVALID"
            assert "execute" not in calls
            assert key not in writes

            # Unconnected port also rejects 422 rather than returning not_connected
            with pytest.raises(PlatformError) as unconn_err:
                ImprovementHandoff(svc).submit(actor, make_payload(until_day, f"{key}-u"))
            assert unconn_err.value.status == 422 and unconn_err.value.code == "IMPROVEMENT_INVALID"

        # Original-key lookup recovery preserved for a pre-existing >366-day receipt
        legacy_payload = make_payload("2027-04-01", "obs-legacy-396")
        legacy_digest = _digest(Request.model_validate(legacy_payload).model_dump())
        writes["obs-legacy-396"] = Receipt(digest=legacy_digest, work_id="legacy-w1")
        if policy is UX5_EXTENDED_POLICY:
            facts.ver = f"{ver}-mutated"
        calls.clear()
        recovered = handoff.submit(actor, legacy_payload, lookup_only=True)
        assert recovered.state == "confirmed" and recovered.work_id == "legacy-w1"
        assert calls == ["lookup"]


# ---------------------------------------------------------------------------
# PR #632 Fourth Review Regressions (G6c/G9, G13a)
# ---------------------------------------------------------------------------


def test_g6c_g9_renewal_price_late_dispute_refund_and_late_payment_confirmation(monkeypatch):
    """PR #632 R4-1: Reconstruct renewal price from cutoff-known evidence without retroactive rewrite."""
    from modules.contracts_entitlements.domain import ContractService
    from modules.crm.domain import ClaimRecord, Conversion
    from modules.crm.synthetic_sources import OFFERS
    from modules.finance_control.domain import (
        Invoice,
        InvoiceLine,
        OutboxEvent as M14OutboxEvent,
        Payment,
        Refund,
        RefundAllocation,
    )

    runtime, world, period, after_expiry, _ent_id = _one_expired_s05_world(monkeypatch)
    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    s05_dec = next(
        d for (t, _), d in world.modules["M10"].repository.snapshot().source_decisions.items()
        if t == world.tenant_id and d.signal.source == "S05"
    )
    list_amount = Decimal(OFFERS["standard"].amount)  # 24000
    decided_at = s05_dec.evaluated_at + timedelta(days=1)
    t1 = after_expiry + timedelta(hours=1)
    t2 = t1 + timedelta(hours=2)
    t3 = t2 + timedelta(hours=2)
    query_clock = t3 + timedelta(hours=2)
    svc = _extended_service(runtime, world, clock=lambda: query_clock)

    cs_id, app_id, contract_id_new, win_id = str(uuid4()), str(uuid4()), str(uuid4()), str(uuid4())
    inv_id = str(uuid4())
    pay1_id, pay2_id, pay3_id = str(uuid4()), str(uuid4()), str(uuid4())
    ev1_id, ev2_id, ev3_id = str(uuid4()), str(uuid4()), str(uuid4())

    def seed_crm_and_m02(st_m10, st_m02):
        opp_id = s05_dec.opportunity_id or str(uuid4())
        if s05_dec.opportunity_id is None:
            st_m10.source_decisions[(world.tenant_id, s05_dec.signal.id)] = replace(s05_dec, opportunity_id=opp_id)
        st_m10.conversions[(world.tenant_id, win_id)] = Conversion(
            id=win_id, tenant_id=world.tenant_id, version=2,
            created_at=decided_at, updated_at=decided_at,
            customer_id=s05_dec.signal.customer_id, opportunity_id=opp_id,
            contract_service_id=cs_id, application_id=app_id,
            conversion_kind="renewal", finance_transaction_ref=pay1_id,
            claimed_salesperson_id=str(sales.actor_id),
            claim_history=(ClaimRecord(str(sales.actor_id), ("act-1",), decided_at, "renewal"),),
            evidence_activity_ids=("act-1",), decision_status="approved",
            sales_actor_id=str(sales.actor_id), decided_by=str(sales.actor_id), decision_at=decided_at,
        )
        st_m02.contracts[(world.tenant_id, contract_id_new)] = Contract(
            contract_id_new, world.tenant_id, app_id, s05_dec.signal.customer_id, "sig-r4", "acc-r4", "pkg-r4",
            "C-REN-R4", "TWD", {}, decided_at, version=2, status="effective", effective_at=decided_at,
            created_at=decided_at, updated_at=decided_at,
        )
        st_m02.contract_services[(world.tenant_id, cs_id)] = ContractService(
            id=cs_id, tenant_id=world.tenant_id, contract_id=contract_id_new,
            service_code="STANDARD_ADVISORY", service_chain_id="standard_advisory",
            starts_at=decided_at, ends_at=decided_at + timedelta(days=365),
            untaxed_contract_amount=str(int(list_amount)), tax_profile_ref="tax-2026",
            features_snapshot={"quoted_price": {"amount": str(int(list_amount)), "currency": "TWD"}},
            created_at=decided_at, updated_at=decided_at,
        )

    world.modules["M10"].repository.atomic(
        lambda st: world.modules["M02"].repository.atomic(lambda st2: seed_crm_and_m02(st, st2))
    )

    def mk_invoice(paid_amount, status="paid"):
        return Invoice(
            id=inv_id, tenant_id=world.tenant_id, customer_id=s05_dec.signal.customer_id,
            contract_id=contract_id_new, invoice_number="INV-R4-1",
            invoice_date=decided_at.date(), due_date=decided_at.date(),
            invoice_type="service", currency="TWD",
            lines=[InvoiceLine(
                id=f"line-{inv_id}", line_no=1, contract_service_id=cs_id,
                service_code="STANDARD_ADVISORY", service_period_start=decided_at.date(),
                service_period_end=(decided_at + timedelta(days=365)).date(), quantity=1,
                untaxed_amount=list_amount, tax_amount=Decimal("0"), tax_code="taxable", tax_mapping_version="tax-2026",
            )],
            status=status, paid_amount=paid_amount, version=1, created_at=decided_at, updated_at=decided_at,
        )

    def mk_payment(pid, amount, paid_at, *, created_at=None, updated_at=None):
        return Payment(
            id=pid, tenant_id=world.tenant_id, customer_id=s05_dec.signal.customer_id,
            application_id=app_id, invoice_id=inv_id, amount=amount, currency="TWD",
            method="card", return_route="/return", provider="mock_psp",
            provider_transaction_id=f"tx-{pid}", checkout_url="https://example.invalid/pay",
            expires_at=paid_at + timedelta(hours=1), status="paid", paid_at=paid_at,
            version=2, created_at=created_at or paid_at, updated_at=updated_at or paid_at,
        )

    def mk_ev(eid, pid, occurred_at):
        return M14OutboxEvent(
            event_id=eid, event_type="finance.payment_confirmed", tenant_id=world.tenant_id,
            aggregate_type="payment", aggregate_id=pid, aggregate_version=2, sequence_no=1,
            correlation_id=str(uuid4()), causation_id=None, idempotency_key=eid,
            classification="customer_confidential",
            payload={"payment_id": pid, "application_id": app_id, "invoice_id": inv_id, "confirmed_at": iso(occurred_at)},
            occurred_at=occurred_at, emitted_at=occurred_at,
        )

    def read_row(as_of: datetime | None = None, *, tz=UTC):
        as_of_str = None
        if as_of is not None:
            as_of_str = iso(as_of) if tz is UTC else as_of.astimezone(tz).isoformat()
        row, = svc.records(
            sales, "renewal_rate", period["period_start"], period["period_end"],
            period["mode"], as_of_str, None, 0, 20,
        )["records"]
        return row

    def reset_m14(invoices, payments, events):
        def _apply(st):
            st.invoices.clear()
            st.payments.clear()
            st.outbox.clear()
            st.refunds.clear()
            for inv in invoices:
                st.invoices[(world.tenant_id, inv.id)] = inv
            for p in payments:
                st.payments[(world.tenant_id, p.id)] = p
            for ev in events:
                st.outbox[(world.tenant_id, ev.event_id)] = ev
        world.modules["M14"].repository.atomic(_apply)

    def assert_unverified(row):
        assert row["outcome"] == "renewed"
        assert row["context"]["actual_price_amount"] is None
        assert row["context"]["actual_price_currency"] is None
        assert row["context"]["price_basis"] == "actual_price_unverified"
        assert not any(ref["module"] == "M14" for ref in row["sources"])

    # Establish #2 base: 23000 at t1 + 1000 at t2 = 24000
    def seed_base():
        reset_m14(
            [mk_invoice(list_amount, "paid")],
            [mk_payment(pay1_id, Decimal("23000"), t1), mk_payment(pay2_id, Decimal("1000"), t2)],
            [mk_ev(ev1_id, pay1_id, t1), mk_ev(ev2_id, pay2_id, t2)],
        )

    seed_base()
    post_topup = read_row(t2 + timedelta(minutes=30))
    assert post_topup["outcome"] == "renewed_at_list_price"
    assert post_topup["context"]["actual_price_amount"] == "24000"
    assert any(
        r["module"] == "M14" and r["resource"] == "confirmed_payment" and r["id"] == pay2_id and r["version"] == "2"
        for r in post_topup["sources"]
    )

    # Subcase A: Subsequent dispute on pay2 at t3 MUST preserve t2+30min snapshot; t3 onward unverified
    def apply_dispute(st):
        pay2 = st.payments[(world.tenant_id, pay2_id)]
        pay2.version += 1
        pay2.updated_at = t3
        pay2.status = "disputed"

    world.modules["M14"].repository.atomic(apply_dispute)
    assert read_row(t2 + timedelta(minutes=30)) == post_topup
    assert read_row(t2 + timedelta(minutes=30), tz=TAIPEI) == post_topup
    assert_unverified(read_row(t3))
    assert_unverified(read_row(t3 + timedelta(minutes=30)))
    assert_unverified(read_row(t3 + timedelta(minutes=30), tz=TAIPEI))
    world.modules["M14"].repository.atomic(lambda st: (
        setattr(st, "payments", dict(reversed(list(st.payments.items())))),
        setattr(st, "outbox", dict(reversed(list(st.outbox.items())))),
        setattr(st, "invoices", dict(reversed(list(st.invoices.items())))),
    ))
    assert read_row(t2 + timedelta(minutes=30)) == post_topup
    assert_unverified(read_row(t3 + timedelta(minutes=30)))

    # Subcase B: Late-arriving refund at t3 with backdated confirmed_at=t2+15min MUST preserve t2+30min snapshot
    seed_base()
    ref_id, ref_ev_id = str(uuid4()), str(uuid4())

    def apply_refund(st):
        pay2 = st.payments[(world.tenant_id, pay2_id)]
        pay2.version += 1
        pay2.updated_at = t3
        pay2.status = "refunded"
        st.refunds[(world.tenant_id, ref_id)] = Refund(
            id=ref_id, tenant_id=world.tenant_id, customer_id=s05_dec.signal.customer_id,
            contract_id=contract_id_new, original_payment_id=pay2_id, reason_code="customer_request",
            requested_amount=Decimal("1000"), approved_amount=Decimal("1000"), currency="TWD",
            allocations=[RefundAllocation(f"line-{inv_id}", Decimal("1000"), Decimal("0"), Decimal("0"), "TWD")],
            calculation_policy_version="v1", customer_request_evidence_id=str(uuid4()),
            idempotency_key=f"ref-{ref_id[:8]}", prepared_by=str(sales.actor_id),
            status="accounting_adjusted", confirmed_at=t2 + timedelta(minutes=15),
            version=2, created_at=t2 + timedelta(minutes=10), updated_at=t3,
        )
        st.outbox[(world.tenant_id, ref_ev_id)] = M14OutboxEvent(
            event_id=ref_ev_id, event_type="finance.refund_confirmed", tenant_id=world.tenant_id,
            aggregate_type="refund", aggregate_id=ref_id, aggregate_version=2, sequence_no=1,
            correlation_id=str(uuid4()), causation_id=None, idempotency_key=ref_ev_id,
            classification="customer_confidential",
            payload={
                "refund_id": ref_id,
                "contract_id": contract_id_new,
                "original_payment_id": pay2_id,
                "confirmed_at": iso(t2 + timedelta(minutes=15)),
            },
            occurred_at=t3, emitted_at=t3,
        )

    world.modules["M14"].repository.atomic(apply_refund)
    assert read_row(t2 + timedelta(minutes=30)) == post_topup
    assert read_row(t2 + timedelta(minutes=30), tz=TAIPEI) == post_topup
    assert_unverified(read_row(t3))
    assert_unverified(read_row(t3 + timedelta(minutes=30)))
    assert_unverified(read_row(t3 + timedelta(minutes=30), tz=TAIPEI))
    world.modules["M14"].repository.atomic(lambda st: (
        setattr(st, "payments", dict(reversed(list(st.payments.items())))),
        setattr(st, "outbox", dict(reversed(list(st.outbox.items())))),
        setattr(st, "refunds", dict(reversed(list(st.refunds.items())))),
        setattr(st, "invoices", dict(reversed(list(st.invoices.items())))),
    ))
    assert read_row(t2 + timedelta(minutes=30)) == post_topup
    assert_unverified(read_row(t3 + timedelta(minutes=30)))

    # Subcase C1: Late-arriving overpayment confirmation (paid_at=t2+15min, event occurred_at=t3)
    reset_m14(
        [mk_invoice(Decimal("24500"), "paid")],
        [
            mk_payment(pay1_id, Decimal("23000"), t1),
            mk_payment(pay2_id, Decimal("1000"), t2),
            mk_payment(pay3_id, Decimal("500"), t2 + timedelta(minutes=15),
                       created_at=t2 + timedelta(minutes=10), updated_at=t3),
        ],
        [
            mk_ev(ev1_id, pay1_id, t1),
            mk_ev(ev2_id, pay2_id, t2),
            mk_ev(ev3_id, pay3_id, t3),
        ],
    )
    assert read_row(t2 + timedelta(minutes=30)) == post_topup
    assert read_row(t2 + timedelta(minutes=30), tz=TAIPEI) == post_topup
    assert_unverified(read_row(t3))
    assert_unverified(read_row(t3 + timedelta(minutes=30)))
    world.modules["M14"].repository.atomic(lambda st: (
        setattr(st, "payments", dict(reversed(list(st.payments.items())))),
        setattr(st, "outbox", dict(reversed(list(st.outbox.items())))),
        setattr(st, "invoices", dict(reversed(list(st.invoices.items())))),
    ))
    assert read_row(t2 + timedelta(minutes=30)) == post_topup
    assert_unverified(read_row(t3 + timedelta(minutes=30)))

    # Subcase C2: Late-arriving confirmation of pay2 top-up itself (paid_at=t2+15min, event occurred_at=t3)
    reset_m14(
        [mk_invoice(list_amount, "paid")],
        [
            mk_payment(pay1_id, Decimal("23000"), t1),
            mk_payment(pay2_id, Decimal("1000"), t2 + timedelta(minutes=15),
                       created_at=t2, updated_at=t3),
        ],
        [
            mk_ev(ev1_id, pay1_id, t1),
            mk_ev(ev2_id, pay2_id, t3),
        ],
    )
    assert_unverified(read_row(t2 + timedelta(minutes=30)))
    settled_late_utc = read_row(t3 + timedelta(minutes=30))
    settled_late_tpe = read_row(t3 + timedelta(minutes=30), tz=TAIPEI)
    assert settled_late_utc == settled_late_tpe
    assert settled_late_utc["outcome"] == "renewed_at_list_price"
    assert settled_late_utc["context"]["actual_price_amount"] == "24000"


def test_g13a_compare_target_cancelled_and_wrong_work_id_guards():
    """PR #632 R4-2 & R4-3: Validate target & cancelled status and reject mismatched work_id/tenant before reading."""
    from longhao_platform.types import Principal
    from modules.analytics.domain import EconomyInput, LedgerRow

    tid, aid = uuid4(), uuid4()
    sup = Principal(aid, tid, "sup", frozenset({"service_supervisor"}))
    sales = Principal(aid, tid, "sales", frozenset({"sales_supervisor"}))
    fin = Principal(aid, tid, "fin", frozenset({"finance_operator"}))
    now = datetime(2026, 5, 1, 0, 0, tzinfo=UTC)
    approved_policy = replace(
        UX5_EXTENDED_POLICY,
        economics_policy_state="approved",
        cost_classification=CostClassificationPolicy(version="approved-v1", approved=True),
    )
    mv = approved_policy.metric_version()
    m10_jan_key = "S01／online@v1／1／2026-01／seg／cmp"
    m10_mar_key = "S01／online@v1／1／2026-03／seg／cmp"

    class _RawWorkPort:
        def __init__(self, record):
            self.record = record

        def read(self, _principal, _work_id):
            return self.record

    class _MultiFacts:
        policy_approved = True

        def __init__(self, complaint_mar_num: int = 4):
            self.complaint_mar_num = complaint_mar_num

        def metric(self, _tenant, mid, period, _principal):
            at = datetime(2026, period.start.month, 10, tzinfo=UTC)
            if mid == "complaint_rate":
                num = 1 if period.start.month == 1 else self.complaint_mar_num
                rows = tuple(
                    Sample(
                        f"c-{period.start.month}-{i}", at,
                        Decimal(1 if i < num else 0), Decimal(1),
                        (Evidence("M13", "service_case", f"c-{period.start.month}-{i}", at, "1"),),
                    )
                    for i in range(5)
                )
                return Dataset("m13-service-cases-v1", rows)
            if mid == "rule_conversion_rate":
                if period.start.month == 1:
                    return Dataset("m10-source-generation-v1", (
                        Sample("m1", at, Decimal(1), Decimal(1), (Evidence("M10", "source_generation", "g1", at, "S01@1.1"),), m10_jan_key),
                        Sample("m2", at, Decimal(0), Decimal(1), (Evidence("M10", "source_generation", "g1", at, "S01@1.1"),), m10_jan_key),
                    ))
                return Dataset("m10-source-generation-v1", (
                    Sample("m3", at, Decimal(1), Decimal(1), (Evidence("M10", "source_generation", "g2", at, "S01@1.1"),), m10_mar_key),
                    Sample("m4", at, Decimal(1), Decimal(1), (Evidence("M10", "source_generation", "g2", at, "S01@1.1"),), m10_mar_key),
                ))
            if mid == "service_cost_per_customer":
                amt = Decimal("1000") if period.start.month == 1 else Decimal("750")
                return Dataset("cost-v1", (
                    Sample(
                        "standard_advisory", at, amt, Decimal(1),
                        (Evidence("M14", "active_contract_service", "svc-1", at, "cost-v1"),),
                        "standard_advisory", service_chain="standard_advisory",
                    ),
                ))
            return Dataset("empty")

        def economy(self, _tenant, period):
            at = datetime(2026, period.start.month, 10, tzinfo=UTC)
            ev = Evidence("M14", "posted_revenue", f"rev-{period.start.month}", at, "1")
            ledger = tuple(
                LedgerRow("recognized", f"r-{period.start.month}-{chain}", at, Decimal("2000"), "TWD", replace(ev, id=f"{ev.id}-{chain}"), chain)
                for chain in CHAINS
            )
            weights = (("online_model", 1), ("standard_advisory", 1), ("guided_member", 1))
            costs = tuple(
                CostInput(f"{cat}-{period.start.month}", at, cat, Decimal("600" if period.start.month == 1 else "450"), "TWD", weights,
                          replace(ev, resource="cost", id=f"cost-{period.start.month}-{cat}"))
                for cat in ("shared_research", "ai", "data", "labor", "fulfilment")
            )
            return EconomyInput(ledger, costs, (), frozenset({"recognized"}), "synthetic_cost_statement", statement_version="cost-v1")

    svc_bad = AnalyticsService(_MultiFacts(4), _MultiFacts(4), clock=lambda: now, policy=approved_policy)
    svc_good = AnalyticsService(_MultiFacts(0), _MultiFacts(0), clock=lambda: now, policy=approved_policy)
    sel_comp = Selection(
        metric="complaint_rate", group=None,
        start="2026-01-01", end="2026-02-01", as_of="2026-02-01T00:00:00Z", record_id="c-1-0",
    )
    work_comp = ImprovementWorkRecord(
        population_digest=ImprovementHandoff(svc_bad).preview(sup, sel_comp.model_dump()).population_digest,
        work_id="w-comp", tenant_id=str(tid), module="M13", owner_id=str(aid), selection=sel_comp,
        baseline_value="0.2", baseline_numerator="1", baseline_denominator="5", unit="ratio",
        metric_version=mv, source_version="m13-service-cases-v1", rule_versions=(mv,),
        target="0.1", observe_from="2026-03-01", observe_until="2026-04-01",
    )

    # Finding 2a: invalid ratio targets (including target="2") rejected as not_comparable
    for bad_target in ("2", "1.000001", "-0.1", "+0.1", "0.1234567", "1e-1", "NaN", " 0.1"):
        tampered = ImprovementWorkRecord.model_validate({**work_comp.model_dump(), "target": bad_target})
        res = ImprovementHandoff(svc_bad, work_port=_RawWorkPort(tampered)).compare(
            sup, {"work_id": "w-comp", "as_of": "2026-05-01T00:00:00Z"},
        )
        assert res.state == "not_comparable" and res.comparable is False, bad_target
        assert res.target_met is None and res.followup_value is None and res.delta is None, bad_target

    # Valid ratio targets preserved on lower direction (complaint_rate)
    for svc_use, target, expected_met in (
        (svc_bad, "0.1", False),
        (svc_good, "0.1", True),
        (svc_bad, "1", True),
        (svc_good, "0", True),
    ):
        w = ImprovementWorkRecord.model_validate({**work_comp.model_dump(), "target": target})
        res = ImprovementHandoff(svc_use, work_port=_RawWorkPort(w)).compare(
            sup, {"work_id": "w-comp", "as_of": "2026-05-01T00:00:00Z"},
        )
        assert res.state == "comparable" and res.comparable is True and res.target_met is expected_met

    # Valid & invalid ratio targets on higher direction (rule_conversion_rate)
    sel_m10 = Selection(
        metric="rule_conversion_rate", group=m10_jan_key,
        start="2026-01-01", end="2026-02-01", as_of="2026-02-01T00:00:00Z", record_id="m1",
    )
    work_m10 = ImprovementWorkRecord(
        population_digest=ImprovementHandoff(svc_bad).preview(sales, sel_m10.model_dump()).population_digest,
        work_id="w-m10", tenant_id=str(tid), module="M10", owner_id=str(aid), selection=sel_m10,
        baseline_value="0.5", baseline_numerator="1", baseline_denominator="2", unit="ratio",
        metric_version=mv, source_version="m10-source-generation-v1", rule_versions=("S01@1.1",),
        target="0.8", observe_from="2026-03-01", observe_until="2026-04-01",
    )
    ok_m10 = ImprovementHandoff(svc_bad, work_port=_RawWorkPort(work_m10)).compare(
        sales, {"work_id": "w-m10", "as_of": "2026-05-01T00:00:00Z"},
    )
    assert ok_m10.state == "comparable" and ok_m10.comparable is True and ok_m10.target_met is True
    bad_m10 = ImprovementWorkRecord.model_validate({**work_m10.model_dump(), "target": "1.5"})
    res_bad_m10 = ImprovementHandoff(svc_bad, work_port=_RawWorkPort(bad_m10)).compare(
        sales, {"work_id": "w-m10", "as_of": "2026-05-01T00:00:00Z"},
    )
    assert res_bad_m10.state == "not_comparable" and res_bad_m10.comparable is False and res_bad_m10.target_met is None

    # Non-ratio metric (TWD): target > 1 allowed; negative/invalid rejected
    sel_cost = Selection(
        metric="service_cost_per_customer", group="standard_advisory",
        start="2026-01-01", end="2026-02-01", as_of="2026-02-01T00:00:00Z", record_id="standard_advisory",
    )
    work_cost = ImprovementWorkRecord(
        population_digest=ImprovementHandoff(svc_bad).preview(fin, sel_cost.model_dump()).population_digest,
        work_id="w-cost", tenant_id=str(tid), module="M13", owner_id=str(aid), selection=sel_cost,
        baseline_value="1000", baseline_numerator="1000", baseline_denominator="1", unit="TWD",
        metric_version=mv, source_version="cost-v1", rule_versions=(mv,),
        target="800", observe_from="2026-03-01", observe_until="2026-04-01",
    )
    ok_cost = ImprovementHandoff(svc_bad, work_port=_RawWorkPort(work_cost)).compare(
        fin, {"work_id": "w-cost", "as_of": "2026-05-01T00:00:00Z"},
    )
    assert ok_cost.baseline.accounting.recognized == "6000"
    assert ok_cost.baseline.accounting.evidence_digest != ok_cost.followup.accounting.evidence_digest
    assert ok_cost.contribution_delta is None and ok_cost.followup.accounting.refunded is None
    assert ok_cost.state == "comparable" and ok_cost.comparable is True and ok_cost.target_met is True
    class StatementFacts(_MultiFacts):
        def economy(self, tenant, period):
            inputs = super().economy(tenant, period)
            if period.start.month == 3 and fault == "cost":
                return replace(inputs, costs=inputs.costs[:-1])
            if period.start.month == 3 and fault == "version":
                return replace(inputs, statement_version="other")
            if period.start.month == 3 and fault in ("reused", "wrong_period", "post_as_of_evidence"):
                row, *rest = inputs.ledger
                if fault == "reused":
                    patched = replace(row, evidence=replace(row.evidence, id=f"rev-1-{row.chain}"))
                elif fault == "wrong_period":
                    # Business time out of observation period (March -> January) must fail.
                    patched = replace(row, at=datetime(2026, 1, 10, tzinfo=UTC))
                else:
                    # Evidence recorded after compare as_of (2026-05-01T00:00:00Z) must fail.
                    patched = replace(row, evidence=replace(row.evidence, at=datetime(2026, 5, 2, tzinfo=UTC)))
                inputs = replace(inputs, ledger=(patched, *rest))
            if period.start.month == 3 and fault == "share":
                cost, *rest = inputs.costs
                inputs = replace(inputs, costs=(replace(cost, amount=Decimal("900")), *rest))
            return replace(inputs, complete_ledger_kinds=frozenset({"recognized", "refunded", "commission_paid"}))

    for fault in ("none", "cost", "version", "reused", "wrong_period", "post_as_of_evidence", "share"):
        svc = AnalyticsService(StatementFacts(), None, clock=lambda: now, policy=approved_policy)
        result = ImprovementHandoff(svc, work_port=_RawWorkPort(work_cost)).compare(fin, {"work_id": "w-cost"})
        if fault == "none":
            assert result.contribution_delta == "750" and result.followup.accounting.refunded == "0"
            assert result.baseline.accounting.direct_cost == "1200"
            assert result.baseline.accounting.shared_cost == "1800"
            assert result.followup.accounting.commission_paid == "0"
        else:
            assert not result.comparable and result.target_met is None and result.contribution_delta is None
    for bad_cost_target in ("-10", "800.1234567", "8e2"):
        wc = ImprovementWorkRecord.model_validate({**work_cost.model_dump(), "target": bad_cost_target})
        rc = ImprovementHandoff(svc_bad, work_port=_RawWorkPort(wc)).compare(
            fin, {"work_id": "w-cost", "as_of": "2026-05-01T00:00:00Z"},
        )
        assert rc.state == "not_comparable" and rc.comparable is False and rc.target_met is None, bad_cost_target

    # Finding 2b: cancelled work cannot claim improvement success/failure (mature or immature)
    cancelled = ImprovementWorkRecord.model_validate({**work_comp.model_dump(), "status": "cancelled"})
    for as_of_val in ("2026-05-01T00:00:00Z", "2026-03-15T00:00:00Z"):
        rc = ImprovementHandoff(svc_bad, work_port=_RawWorkPort(cancelled)).compare(
            sup, {"work_id": "w-comp", "as_of": as_of_val},
        )
        assert rc.state == "not_comparable" and rc.comparable is False
        assert rc.target_met is None and rc.followup_value is None and rc.delta is None
    for st_name in ("open", "in_progress", "completed"):
        ws = ImprovementWorkRecord.model_validate({**work_comp.model_dump(), "status": st_name})
        r_mat = ImprovementHandoff(svc_bad, work_port=_RawWorkPort(ws)).compare(
            sup, {"work_id": "w-comp", "as_of": "2026-05-01T00:00:00Z"},
        )
        assert r_mat.state == "comparable" and r_mat.comparable is True
        r_imm = ImprovementHandoff(svc_bad, work_port=_RawWorkPort(ws)).compare(
            sup, {"work_id": "w-comp", "as_of": "2026-03-15T00:00:00Z"},
        )
        assert r_imm.state == "immature" and r_imm.comparable is False

    # Finding 3: mismatched work_id or foreign tenant_id rejected with 404 before reading any field
    wrong_id = ImprovementWorkRecord.model_validate({**work_comp.model_dump(), "work_id": "wrong", "target": "0.33"})
    foreign_tenant = ImprovementWorkRecord.model_validate({**work_comp.model_dump(), "tenant_id": str(uuid4()), "target": "0.33"})
    for bad_record in (wrong_id, foreign_tenant):
        for as_of_val in ("2026-05-01T00:00:00Z", "2026-03-15T00:00:00Z"):
            with pytest.raises(PlatformError) as err:
                ImprovementHandoff(svc_bad, work_port=_RawWorkPort(bad_record)).compare(
                    sup, {"work_id": "w-comp", "as_of": as_of_val},
                )
            assert err.value.status == 404 and err.value.code == "IMPROVEMENT_WORK_NOT_FOUND"


# ---------------------------------------------------------------------------
# PR #632 Fifth-Round Review Regressions (Codex2 findings 1–3)
# ---------------------------------------------------------------------------


def test_g14_g9_economics_and_refund_records_no_drift_across_late_webhook(monkeypatch):
    """PR #632 R5-1: Same as_of economics and refund_completion_time stay identical across late webhook."""
    import time as _time
    from modules.finance_control.domain import Refund, RefundAllocation

    runtime, _app, _client, world, s = subflow._make_runtime_and_seeder(monkeypatch)
    period = live_period()
    finance = PERSONAS_BY_KEY["finance-operator"].principal()
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    cost_port = SyntheticWorldCostStatementPort(lambda: existing_world(runtime))
    svc = _extended_service(runtime, world, cost_port=cost_port)

    captured: dict = {}
    orig_call = s.call

    def intercept_call(persona, method, path, *args, **kwargs):
        if method == "POST" and path == "/webhooks/refunds" and "cut_dt" not in captured:
            # Payload already has provider_occurred_at filled; capture cutoff right before webhook runs.
            cut_dt = utc_now()
            cut_utc = iso(cut_dt)
            cut_tpe = cut_dt.astimezone(TAIPEI).isoformat()
            captured["cut_dt"] = cut_dt
            captured["cut_utc"] = cut_utc
            captured["cut_tpe"] = cut_tpe
            captured["pre_econ"] = svc.economics(
                finance, period["period_start"], period["period_end"], period["mode"], cut_utc,
            )
            captured["pre_refund_records"] = svc.records(
                finance, "refund_completion_time",
                period["period_start"], period["period_end"], period["mode"], cut_utc, None, 0, 100,
            )
            # Ensure webhook processing timestamp is strictly after cut_dt.
            _time.sleep(0.005)
        return orig_call(persona, method, path, *args, **kwargs)

    monkeypatch.setattr(s, "call", intercept_call)
    services, _payments, refund_payload = subflow._seed_three_chain_postings(
        s, world, posted_at, include_refund=True,
    )
    monkeypatch.setattr(s, "call", orig_call)
    assert "cut_dt" in captured
    assert refund_payload is not None

    # Seed costs AFTER pre-refund capture? Wait — we also want contribution checked cleanly across replay,
    # so compare exact dict equality against pre_econ/pre_refund_records BEFORE seeding costs first.
    cut_utc = captured["cut_utc"]
    cut_tpe = captured["cut_tpe"]
    pre_econ = captured["pre_econ"]
    pre_ref = captured["pre_refund_records"]
    assert pre_ref["gaps"] == []
    assert len(pre_ref["records"]) == 1
    assert pre_ref["records"][0]["state"] == "pending"

    post_at_cut_econ_utc = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], cut_utc)
    post_at_cut_econ_tpe = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], cut_tpe)
    assert post_at_cut_econ_utc == pre_econ
    assert post_at_cut_econ_tpe == pre_econ

    post_at_cut_ref_utc = svc.records(
        finance, "refund_completion_time", period["period_start"], period["period_end"], period["mode"], cut_utc, None, 0, 100,
    )
    post_at_cut_ref_tpe = svc.records(
        finance, "refund_completion_time", period["period_start"], period["period_end"], period["mode"], cut_tpe, None, 0, 100,
    )
    assert post_at_cut_ref_utc == pre_ref
    assert post_at_cut_ref_tpe == pre_ref

    # Reversing store iteration order must leave the historical cutoff snapshot byte-for-byte identical
    def reverse_m14(st):
        st.payments = dict(reversed(list(st.payments.items())))
        st.refunds = dict(reversed(list(st.refunds.items())))
        st.outbox = dict(reversed(list(st.outbox.items())))
        st.audit_events = list(reversed(st.audit_events))

    world.modules["M14"].repository.atomic(reverse_m14)
    assert svc.economics(finance, period["period_start"], period["period_end"], period["mode"], cut_utc) == pre_econ
    assert svc.records(
        finance, "refund_completion_time", period["period_start"], period["period_end"], period["mode"], cut_utc, None, 0, 100,
    ) == pre_ref

    # Post-webhook view reverses revenue ONCE; UTC and Taipei match identically
    post_dt = utc_now()
    post_utc = iso(post_dt)
    post_tpe = post_dt.astimezone(TAIPEI).isoformat()
    post_econ_utc = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc)
    post_econ_tpe = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_tpe)
    assert post_econ_utc == post_econ_tpe
    assert post_econ_utc["consolidated"]["refunded"] == "100"
    assert post_econ_utc["consolidated"]["recognized"] == "103900"
    std_collected = [e for e in post_econ_utc["entries"] if e["kind"] == "collected" and e["chain"] == "standard_advisory"]
    assert len(std_collected) == 1 and std_collected[0]["source"]["version"] == "2"
    ref_ev = next(
        ev for (t, _), ev in world.modules["M14"].repository.snapshot().outbox.items()
        if t == world.tenant_id and ev.event_type == "finance.refund_confirmed"
    )
    refunded_entries = [e for e in post_econ_utc["entries"] if e["kind"] == "refunded"]
    rev_entries = [
        e for e in post_econ_utc["entries"]
        if e["kind"] == "recognized" and e["source"]["resource"] == "confirmed_refund_earned_reversal"
    ]
    assert len(refunded_entries) == 1 and refunded_entries[0]["source"]["version"] == str(ref_ev.aggregate_version)
    assert len(rev_entries) == 1 and rev_entries[0]["source"]["version"] == str(ref_ev.aggregate_version)

    post_ref_utc = svc.records(
        finance, "refund_completion_time", period["period_start"], period["period_end"], period["mode"], post_utc, None, 0, 100,
    )
    post_ref_tpe = svc.records(
        finance, "refund_completion_time", period["period_start"], period["period_end"], period["mode"], post_tpe, None, 0, 100,
    )
    assert post_ref_utc == post_ref_tpe
    assert post_ref_utc["gaps"] == []
    assert post_ref_utc["records"][0]["state"] == "observed"
    assert post_ref_utc["records"][0]["denominator"] == "1"
    assert [src["resource"] for src in post_ref_utc["records"][0]["sources"]] == [
        "refund_request", "refund_approval", "finance.refund_confirmed",
    ]

    # Webhook replay (exact duplicate and quarantined duplicate with new event_id) must not alter cut or post
    dup = orig_call("payment-adapter", "POST", "/webhooks/refunds", refund_payload, headers=s.webhook_headers("payment-provider-01"))
    assert dup.body["status"] == "duplicate"
    quarantined = orig_call(
        "payment-adapter", "POST", "/webhooks/refunds",
        {**refund_payload, "event_id": str(uuid4())},
        headers=s.webhook_headers("payment-provider-01"),
    )
    assert quarantined.body["status"] == "quarantined"
    assert svc.economics(finance, period["period_start"], period["period_end"], period["mode"], cut_utc) == pre_econ
    assert svc.records(
        finance, "refund_completion_time", period["period_start"], period["period_end"], period["mode"], cut_utc, None, 0, 100,
    ) == pre_ref
    replay_econ = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc)
    assert replay_econ == post_econ_utc

    # Negative integrity check: a confirmed refund whose outbox event is genuinely missing MUST still report a gap
    missing_ev_ref_id = str(uuid4())

    def add_orphan_confirmed_refund(st):
        st.refunds[(world.tenant_id, missing_ev_ref_id)] = Refund(
            id=missing_ev_ref_id, tenant_id=world.tenant_id, customer_id=str(uuid4()),
            contract_id=str(uuid4()), original_payment_id=str(uuid4()),
            reason_code="synthetic_missing_event", requested_amount=Decimal("50"),
            approved_amount=Decimal("50"), currency="TWD",
            allocations=[RefundAllocation(str(uuid4()), Decimal("50"), Decimal("0"), Decimal("0"), "TWD")],
            calculation_policy_version="v1", customer_request_evidence_id=str(uuid4()),
            idempotency_key=f"orphan-{missing_ev_ref_id[:8]}", prepared_by=str(finance.actor_id),
            status="confirmed", confirmed_at=posted_at + timedelta(minutes=5),
            version=3, created_at=posted_at, updated_at=posted_at + timedelta(minutes=5),
        )

    world.modules["M14"].repository.atomic(add_orphan_confirmed_refund)
    orphan_check = svc.records(
        finance, "refund_completion_time", period["period_start"], period["period_end"], period["mode"], post_utc, None, 0, 100,
    )
    assert "退款完成時間或外部確認事件待核對。" in orphan_check["gaps"]
    orphan_row = next(r for r in orphan_check["records"] if r["id"] == missing_ev_ref_id)
    assert orphan_row["state"] == "pending"


def test_g2_g3_non_finite_and_unserializable_external_numbers_isolated(monkeypatch):
    """PR #632 R5-2: NaN/Infinity/huge Decimal isolate to unavailable without crashing economics."""
    from modules.analytics.domain import EconomyInput, LedgerRow

    runtime, _app, _client, world, s = subflow._make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    services, _payments, _refund = subflow._seed_three_chain_postings(s, world, posted_at)
    period = live_period()
    _seed_cost_statement(world, services, period, posted_at, "synthetic-r5-2-v1")
    cost_port = SyntheticWorldCostStatementPort(lambda: existing_world(runtime))
    finance = PERSONAS_BY_KEY["finance-operator"].principal()
    now = utc_now()
    p_obj = Period.parse(period["period_start"], period["period_end"], None, now)

    valid_cr = CustomerResultSnapshot(
        world.tenant_id, p_obj.start, p_obj.end, now, "internal_business_analysis", "complete",
        Decimal("12500.50"), "TWD", (Evidence("M02", "verified_member_statement", "stmt-ok", now, "v1"),),
    )
    valid_fc = ForecastSnapshot(
        world.tenant_id, p_obj.start, p_obj.end, now, "complete",
        Decimal("50000"), "TWD", (Evidence("M02_PRICING", "pricing_forecast", "fc-ok", now, "v1"),),
    )

    bad_values = (
        Decimal("NaN"), Decimal("-NaN"), Decimal("sNaN"),
        Decimal("Infinity"), Decimal("-Infinity"),
        Decimal("1E+35"), Decimal("-1E+35"), Decimal("1E+22"),
    )
    for bad_val in bad_values:
        # Bad customer result isolates only customer_results
        svc_bad_cr = _extended_service(
            runtime, world, cost_port=cost_port,
            customer_result_port=_FakeCustomerResultPort(replace(valid_cr, value=bad_val)),
            forecast_port=_FakeForecastPort(valid_fc),
        )
        econ_cr = svc_bad_cr.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
        assert econ_cr["state"] == "complete"
        assert econ_cr["consolidated"]["recognized"] == "104000"
        assert econ_cr["contribution"] == "103099.99"
        assert econ_cr["customer_results"]["state"] == "unavailable"
        assert econ_cr["customer_results"]["value"] is None
        assert econ_cr["customer_results"]["currency"] is None
        assert econ_cr["customer_results"]["sources"] == []
        assert econ_cr["customer_results"]["gaps"]
        assert econ_cr["forecast"]["state"] == "complete"
        assert econ_cr["forecast"]["expected_contribution"] == "50000"
        assert econ_cr["forecast"]["currency"] == "TWD"

        # Bad forecast isolates only forecast
        svc_bad_fc = _extended_service(
            runtime, world, cost_port=cost_port,
            customer_result_port=_FakeCustomerResultPort(valid_cr),
            forecast_port=_FakeForecastPort(replace(valid_fc, expected_contribution=bad_val)),
        )
        econ_fc = svc_bad_fc.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
        assert econ_fc["state"] == "complete"
        assert econ_fc["consolidated"]["recognized"] == "104000"
        assert econ_fc["contribution"] == "103099.99"
        assert econ_fc["forecast"]["state"] == "unavailable"
        assert econ_fc["forecast"]["expected_contribution"] is None
        assert econ_fc["forecast"]["currency"] is None
        assert econ_fc["forecast"]["sources"] == []
        assert econ_fc["forecast"]["gaps"]
        assert econ_fc["customer_results"]["state"] == "complete"
        assert econ_fc["customer_results"]["value"] == "12500.5"
        assert econ_fc["customer_results"]["currency"] == "TWD"

    # Valid zero, negative zero, and negative amounts succeed on both sides
    for raw, expected_wire in (
        (Decimal("0"), "0"),
        (Decimal("-0.00"), "0"),
        (Decimal("-12.50"), "-12.5"),
    ):
        svc_edge = _extended_service(
            runtime, world, cost_port=cost_port,
            customer_result_port=_FakeCustomerResultPort(replace(valid_cr, value=raw)),
            forecast_port=_FakeForecastPort(replace(valid_fc, expected_contribution=raw)),
        )
        econ_edge = svc_edge.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
        assert econ_edge["customer_results"]["state"] == "complete"
        assert econ_edge["customer_results"]["value"] == expected_wire
        assert econ_edge["customer_results"]["currency"] == "TWD"
        assert econ_edge["forecast"]["state"] == "complete"
        assert econ_edge["forecast"]["expected_contribution"] == expected_wire
        assert econ_edge["forecast"]["currency"] == "TWD"

    # Defense-in-depth directly through AnalyticsService.economics bypassing ModuleFacts
    class _DirectFacts:
        def metric(self, _tenant, _mid, _period, _principal):
            return Dataset("empty")

        def economy(self, tenant, period_arg):
            ledger = tuple(
                LedgerRow(
                    "recognized", f"r-{chain}", posted_at, Decimal("1000"), "TWD",
                    Evidence("M14", "posted_revenue", f"r-direct-{chain}", posted_at, "1"), chain,
                )
                for chain in CHAINS
            )
            weights = tuple((chain, 1) for chain in CHAINS)
            costs = tuple(
                CostInput(
                    cat, posted_at, cat, Decimal("10"), "TWD", weights,
                    Evidence("M14", "cost_doc", f"c-direct-{cat}", posted_at, "1"),
                )
                for cat in ("shared_research", "ai", "data", "labor", "fulfilment")
            )
            bad_cr = CustomerResultSnapshot(
                tenant, period_arg.start, period_arg.end, period_arg.as_of, "internal_business_analysis", "complete",
                Decimal("NaN"), "TWD", (Evidence("M02", "verified_member_statement", "s-nan", period_arg.as_of, "1"),),
            )
            bad_fc = ForecastSnapshot(
                tenant, period_arg.start, period_arg.end, period_arg.as_of, "complete",
                Decimal("Infinity"), "TWD", (Evidence("M02_PRICING", "pricing_forecast", "f-inf", period_arg.as_of, "1"),),
            )
            return EconomyInput(ledger, costs, (), frozenset({"recognized"}), "synthetic", bad_cr, bad_fc)

    direct_svc = AnalyticsService(_DirectFacts(), _DirectFacts(), clock=lambda: now, policy=UX5_EXTENDED_POLICY)
    direct_econ = direct_svc.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert direct_econ["state"] == "complete" and direct_econ["contribution"] == "2950"
    assert direct_econ["customer_results"]["state"] == "unavailable"
    assert direct_econ["customer_results"]["value"] is None
    assert direct_econ["customer_results"]["gaps"]
    assert direct_econ["forecast"]["state"] == "unavailable"
    assert direct_econ["forecast"]["expected_contribution"] is None
    assert direct_econ["forecast"]["gaps"]


def test_g2_g4_e02_customer_results_gap_dispatch_and_closure(monkeypatch):
    """PR #632 R5-3: E02 missing authorized customer_results is dispatchable even when economics is complete."""
    runtime, _app, _client, world, s = subflow._make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    services, _payments, _refund = subflow._seed_three_chain_postings(s, world, posted_at)
    period = live_period()
    _seed_cost_statement(world, services, period, posted_at, "synthetic-r5-3-v1")
    cost_port = SyntheticWorldCostStatementPort(lambda: existing_world(runtime))
    finance = PERSONAS_BY_KEY["finance-operator"].principal()
    svc = _extended_service(runtime, world, cost_port=cost_port)

    econ = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert econ["state"] == "complete" and econ["gaps"] == []
    assert econ["contribution"] == "103099.99"
    assert econ["customer_results"]["state"] == "unavailable" and econ["customer_results"]["gaps"]
    assert econ["forecast"]["state"] == "unavailable" and econ["forecast"]["gaps"]

    owner_id = str(uuid4())
    cr_payload = {
        "scope": "customer_results",
        "metric": None,
        "start": period["period_start"],
        "end": period["period_end"],
        "as_of": econ["period"]["as_of"],
        "module": "M02",
        "owner_id": owner_id,
        "gap_summary": "缺授權客戶實績",
        "expected_version": 1,
        "idempotency_key": "ux5-kpi-e02-cr-001",
    }

    # Unconnected default returns not_connected (NOT 409)
    unconn = DataGapHandoff(svc).dispatch(finance, cr_payload)
    assert unconn.state == "not_connected" and unconn.work_id is None

    # Timeout -> unknown -> same-key lookup recovers single work item
    port = _FakeDataGapPort(finance, owner_id, expected_version=1)
    port.timeout_once = True
    first = DataGapHandoff(svc, {"M02": port}).dispatch(finance, cr_payload)
    assert first.state == "unknown" and first.work_id is None
    recovered = DataGapHandoff(svc, {"M02": port}).dispatch(finance, cr_payload)
    assert recovered.state == "confirmed" and recovered.work_id == "gap-work-1"
    assert port.calls == ["lookup", "execute", "lookup"]
    assert len(port.writes) == 1

    # Unauthorized roles denied before port lookup even for existing key
    for denied_key in ("marketing", "sales-supervisor"):
        with pytest.raises(PlatformError) as err:
            DataGapHandoff(svc, {"M02": port}).dispatch(PERSONAS_BY_KEY[denied_key].principal(), cr_payload)
        assert err.value.status == 403
    assert port.calls == ["lookup", "execute", "lookup"]

    # Extra metric/filter fields rejected with 422
    for extra_key, extra_val in (
        ("metric", "renewal_rate"), ("group", "g1"), ("source", "S01"),
        ("service", "standard_advisory"), ("rule_version", "S01@1.1"),
    ):
        with pytest.raises(PlatformError) as bad:
            DataGapHandoff(svc, {"M02": port}).dispatch(
                finance, {**cr_payload, extra_key: extra_val, "idempotency_key": f"bad-{extra_key}"},
            )
        assert bad.value.status == 422 and bad.value.code == "DATA_GAP_INVALID"

    # Realized financials remain untouched and complete
    econ_check = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], econ["period"]["as_of"])
    assert econ_check["state"] == "complete" and econ_check["contribution"] == "103099.99"

    # Inject valid authorized customer_results (leave forecast unavailable!)
    now = datetime.fromisoformat(econ["period"]["as_of"].replace("Z", "+00:00"))
    p_obj = Period.parse(period["period_start"], period["period_end"], econ["period"]["as_of"], now)
    valid_cr = CustomerResultSnapshot(
        world.tenant_id, p_obj.start, p_obj.end, now, "internal_business_analysis", "complete",
        Decimal("12500.50"), "TWD", (Evidence("M02", "verified_member_statement", "stmt-e02", now, "v1"),),
    )
    svc_filled = _extended_service(runtime, world, cost_port=cost_port, customer_result_port=_FakeCustomerResultPort(valid_cr))
    econ_filled = svc_filled.economics(finance, period["period_start"], period["period_end"], period["mode"], econ["period"]["as_of"])
    assert econ_filled["customer_results"]["state"] == "complete" and econ_filled["customer_results"]["gaps"] == []
    assert econ_filled["forecast"]["state"] == "unavailable"

    # Existing key still recovers confirmed after gap is closed
    replayed = DataGapHandoff(svc_filled, {"M02": port}).dispatch(finance, cr_payload)
    assert replayed.state == "confirmed" and replayed.work_id == "gap-work-1"

    # New key for customer_results is rejected with 409 even though forecast is still unavailable
    with pytest.raises(PlatformError) as closed_err:
        DataGapHandoff(svc_filled, {"M02": port}).dispatch(
            finance, {**cr_payload, "idempotency_key": "ux5-kpi-e02-cr-002"},
        )
    assert closed_err.value.status == 409 and closed_err.value.code == "DATA_GAP_NOT_PRESENT"

    # Forecast scope is independently dispatchable while unavailable, and rejected once filled
    fc_payload = {
        **cr_payload,
        "scope": "forecast",
        "gap_summary": "缺獨立預測來源",
        "idempotency_key": "ux5-kpi-e02-fc-001",
    }
    fc_res = DataGapHandoff(svc_filled, {"M02": port}).dispatch(finance, fc_payload)
    assert fc_res.state == "confirmed"
    valid_fc = ForecastSnapshot(
        world.tenant_id, p_obj.start, p_obj.end, now, "complete",
        Decimal("80000"), "TWD", (Evidence("M02_PRICING", "pricing_forecast", "fc-e02", now, "v1"),),
    )
    svc_both = _extended_service(
        runtime, world, cost_port=cost_port,
        customer_result_port=_FakeCustomerResultPort(valid_cr),
        forecast_port=_FakeForecastPort(valid_fc),
    )
    with pytest.raises(PlatformError) as fc_closed:
        DataGapHandoff(svc_both, {"M02": port}).dispatch(
            finance, {**fc_payload, "idempotency_key": "ux5-kpi-e02-fc-002"},
        )
    assert fc_closed.value.status == 409 and fc_closed.value.code == "DATA_GAP_NOT_PRESENT"

    # Top-level economics scope stays 409 when economics itself is complete
    with pytest.raises(PlatformError) as econ_closed:
        DataGapHandoff(svc_filled, {"M02": port}).dispatch(
            finance, {**cr_payload, "scope": "economics", "idempotency_key": "ux5-kpi-e02-econ-001"},
        )
    assert econ_closed.value.status == 409 and econ_closed.value.code == "DATA_GAP_NOT_PRESENT"


# ---------------------------------------------------------------------------
# PR #632 Sixth-Round Review Regressions (G9/G14 missing confirmation events)
# ---------------------------------------------------------------------------


def test_g14_g9_missing_confirmation_events_withhold_affected_flows_and_recover(monkeypatch):
    """PR #632 R6: Missing finance.refund_confirmed or finance.payment_confirmed must fail closed."""
    runtime, _app, _client, world, s = subflow._make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    services, _payments, _refund_payload = subflow._seed_three_chain_postings(
        s, world, posted_at, include_refund=True,
    )
    period = live_period()
    _seed_cost_statement(world, services, period, posted_at, "synthetic-r6-missing-ev-v1")
    cost_port = SyntheticWorldCostStatementPort(lambda: existing_world(runtime))
    finance = PERSONAS_BY_KEY["finance-operator"].principal()
    svc = _extended_service(runtime, world, cost_port=cost_port)

    post_dt = utc_now()
    post_utc = iso(post_dt)
    post_tpe = post_dt.astimezone(TAIPEI).isoformat()

    def chain_map(econ_dict):
        return {row["id"]: row for row in econ_dict["chains"]}

    econ_orig = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc)
    assert econ_orig["state"] == "complete"
    assert econ_orig["gaps"] == []
    assert econ_orig["consolidated"]["collected"] == "109200"
    assert econ_orig["consolidated"]["refunded"] == "100"
    assert econ_orig["consolidated"]["recognized"] == "103900"
    assert econ_orig["contribution"] == "102999.99"
    orig_chains = chain_map(econ_orig)
    assert orig_chains["standard_advisory"]["flows"]["recognized"] == "34185.71"
    assert orig_chains["standard_advisory"]["flows"]["refunded"] == "100"

    original_outbox = dict(world.modules["M14"].repository.snapshot().outbox)
    refund_obj = next(iter(world.modules["M14"].repository.snapshot().refunds.values()))

    # Case A: typ = finance.refund_confirmed genuinely missing
    world.modules["M14"].repository.atomic(lambda st: setattr(
        st, "outbox", {k: v for k, v in original_outbox.items() if v.event_type != "finance.refund_confirmed"},
    ))
    no_ref_utc = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc)
    no_ref_tpe = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_tpe)
    assert no_ref_utc == no_ref_tpe
    assert no_ref_utc["state"] == "unavailable"
    assert any("退款" in g and "確認事件" in g for g in no_ref_utc["gaps"])
    assert "五類必要成本尚未完整歸集。" not in no_ref_utc["gaps"]
    assert no_ref_utc["consolidated"]["refunded"] is None
    assert no_ref_utc["consolidated"]["recognized"] is None
    assert no_ref_utc["contribution"] is None
    assert no_ref_utc["total_cost"] is None
    assert no_ref_utc["direct_cost"] is None
    assert no_ref_utc["shared_cost"] is None
    assert no_ref_utc["consolidated"]["collected"] == "109200"
    assert no_ref_utc["consolidated"]["receivable"] == "109200"
    no_ref_chains = chain_map(no_ref_utc)
    assert no_ref_chains["standard_advisory"]["flows"]["refunded"] is None
    assert no_ref_chains["standard_advisory"]["flows"]["recognized"] is None
    assert no_ref_chains["standard_advisory"]["flows"]["collected"] == "36000"
    assert no_ref_chains["standard_advisory"]["flows"]["receivable"] == "36000"
    assert no_ref_chains["standard_advisory"]["contribution"] is None
    assert no_ref_chains["online_model"]["flows"]["refunded"] == "0"
    assert no_ref_chains["online_model"]["flows"]["recognized"] == "1142.86"
    assert no_ref_chains["online_model"]["flows"]["collected"] == "1200"
    assert no_ref_chains["online_model"]["flows"]["receivable"] == "1200"
    assert no_ref_chains["online_model"]["contribution"] is None
    assert no_ref_chains["guided_member"]["flows"]["refunded"] == "0"
    assert no_ref_chains["guided_member"]["flows"]["recognized"] == "68571.43"
    assert no_ref_chains["guided_member"]["flows"]["collected"] == "72000"
    assert no_ref_chains["guided_member"]["flows"]["receivable"] == "72000"
    assert no_ref_chains["guided_member"]["contribution"] is None
    assert not any(
        e["kind"] == "refunded" or e["source"]["resource"] == "confirmed_refund_earned_reversal"
        for e in no_ref_utc["entries"]
    )
    assert len(no_ref_utc["allocations"]) == 5
    ref_records = svc.records(
        finance, "refund_completion_time",
        period["period_start"], period["period_end"], period["mode"], post_utc, None, 0, 100,
    )
    assert "退款完成時間或外部確認事件待核對。" in ref_records["gaps"]
    assert any(r["id"] == refund_obj.id and r["state"] == "pending" for r in ref_records["records"])

    # Restore -> full recovery matches baseline exactly
    world.modules["M14"].repository.atomic(lambda st: setattr(st, "outbox", dict(original_outbox)))
    assert svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc) == econ_orig

    # Case B: typ = finance.payment_confirmed genuinely missing for all 3 payments
    world.modules["M14"].repository.atomic(lambda st: setattr(
        st, "outbox", {k: v for k, v in original_outbox.items() if v.event_type != "finance.payment_confirmed"},
    ))
    no_pay_utc = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc)
    no_pay_tpe = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_tpe)
    assert no_pay_utc == no_pay_tpe
    assert no_pay_utc["state"] == "unavailable"
    assert any("收款" in g and "確認事件" in g for g in no_pay_utc["gaps"])
    assert "五類必要成本尚未完整歸集。" not in no_pay_utc["gaps"]
    assert no_pay_utc["consolidated"]["collected"] is None
    assert no_pay_utc["contribution"] is None
    assert no_pay_utc["total_cost"] is None
    assert no_pay_utc["consolidated"]["receivable"] == "109200"
    assert no_pay_utc["consolidated"]["recognized"] == "103900"
    assert no_pay_utc["consolidated"]["refunded"] == "100"
    no_pay_chains = chain_map(no_pay_utc)
    for cid in CHAINS:
        assert no_pay_chains[cid]["flows"]["collected"] is None
        assert no_pay_chains[cid]["contribution"] is None
        assert no_pay_chains[cid]["flows"]["receivable"] == orig_chains[cid]["flows"]["receivable"]
        assert no_pay_chains[cid]["flows"]["recognized"] == orig_chains[cid]["flows"]["recognized"]
        assert no_pay_chains[cid]["flows"]["refunded"] == orig_chains[cid]["flows"]["refunded"]
    assert not any(e["kind"] == "collected" for e in no_pay_utc["entries"])
    assert len(no_pay_utc["allocations"]) == 5

    # Restore -> full recovery
    world.modules["M14"].repository.atomic(lambda st: setattr(st, "outbox", dict(original_outbox)))
    assert svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc) == econ_orig

    # Case C: single-chain missing finance.payment_confirmed (standard_advisory only)
    std_pay_id = refund_obj.original_payment_id
    world.modules["M14"].repository.atomic(lambda st: setattr(
        st, "outbox", {
            k: v for k, v in original_outbox.items()
            if not (v.event_type == "finance.payment_confirmed" and v.aggregate_id == std_pay_id)
        },
    ))
    one_pay_gap = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc)
    assert one_pay_gap["state"] == "unavailable"
    assert one_pay_gap["consolidated"]["collected"] is None
    assert one_pay_gap["contribution"] is None
    one_pay_chains = chain_map(one_pay_gap)
    assert one_pay_chains["standard_advisory"]["flows"]["collected"] is None
    assert one_pay_chains["online_model"]["flows"]["collected"] == "1200"
    assert one_pay_chains["guided_member"]["flows"]["collected"] == "72000"

    # Restore -> full recovery
    world.modules["M14"].repository.atomic(lambda st: setattr(st, "outbox", dict(original_outbox)))
    assert svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc) == econ_orig

    # Case D: unearned-only refund missing finance.refund_confirmed keeps recognized provable
    def switch_to_unearned(st):
        for ref in st.refunds.values():
            ref.allocations = [
                replace(a, earned_reversal_amount=Decimal("0.00"), unearned_amount=Decimal("100.00"), recognition_id=None)
                for a in ref.allocations
            ]

    world.modules["M14"].repository.atomic(lambda st: (
        switch_to_unearned(st),
        setattr(st, "outbox", {k: v for k, v in original_outbox.items() if v.event_type != "finance.refund_confirmed"}),
    ))
    unearned_gap = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc)
    assert unearned_gap["state"] == "unavailable"
    assert unearned_gap["contribution"] is None
    assert unearned_gap["consolidated"]["refunded"] is None
    assert unearned_gap["consolidated"]["recognized"] == "104000"
    unearned_gap_chains = chain_map(unearned_gap)
    assert unearned_gap_chains["standard_advisory"]["flows"]["refunded"] is None
    assert unearned_gap_chains["standard_advisory"]["flows"]["recognized"] == "34285.71"
    assert unearned_gap_chains["online_model"]["flows"]["refunded"] == "0"
    assert unearned_gap_chains["guided_member"]["flows"]["refunded"] == "0"

    # Restore outbox -> unearned-only refund complete
    world.modules["M14"].repository.atomic(lambda st: setattr(st, "outbox", dict(original_outbox)))
    unearned_ok = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc)
    assert unearned_ok["state"] == "complete"
    assert unearned_ok["consolidated"]["refunded"] == "100"
    assert unearned_ok["consolidated"]["recognized"] == "104000"
    assert unearned_ok["contribution"] == "103099.99"


def test_g14_g9_late_payment_and_refund_webhooks_no_drift_and_replay_idempotent(monkeypatch):
    """PR #632 R6: Late-arriving payment and refund confirmations cause zero drift and replay idempotently."""
    import time as _time

    runtime, _app, _client, world, s = subflow._make_runtime_and_seeder(monkeypatch)
    period = live_period()
    finance = PERSONAS_BY_KEY["finance-operator"].principal()
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    cost_port = SyntheticWorldCostStatementPort(lambda: existing_world(runtime))
    svc = _extended_service(runtime, world, cost_port=cost_port)

    captured: dict = {"pay_calls": 0}
    orig_call = s.call

    def intercept_call(persona, method, path, *args, **kwargs):
        if method == "POST" and path == "/webhooks/payments":
            captured["pay_calls"] += 1
            if captured["pay_calls"] == 3 and "pay_cut_utc" not in captured:
                cut_dt = utc_now()
                captured["pay_cut_utc"] = iso(cut_dt)
                captured["pay_cut_tpe"] = cut_dt.astimezone(TAIPEI).isoformat()
                captured["pre_pay_econ"] = svc.economics(
                    finance, period["period_start"], period["period_end"], period["mode"], captured["pay_cut_utc"],
                )
                _time.sleep(0.005)
        elif method == "POST" and path == "/webhooks/refunds" and "ref_cut_utc" not in captured:
            cut_dt = utc_now()
            captured["ref_cut_utc"] = iso(cut_dt)
            captured["ref_cut_tpe"] = cut_dt.astimezone(TAIPEI).isoformat()
            captured["pre_ref_econ"] = svc.economics(
                finance, period["period_start"], period["period_end"], period["mode"], captured["ref_cut_utc"],
            )
            _time.sleep(0.005)
        return orig_call(persona, method, path, *args, **kwargs)

    monkeypatch.setattr(s, "call", intercept_call)
    services, payment_payloads, refund_payload = subflow._seed_three_chain_postings(
        s, world, posted_at, include_refund=True,
    )
    monkeypatch.setattr(s, "call", orig_call)
    assert len(payment_payloads) == 3 and refund_payload is not None
    assert "pay_cut_utc" in captured and "ref_cut_utc" in captured

    pay_cut_utc, pay_cut_tpe = captured["pay_cut_utc"], captured["pay_cut_tpe"]
    ref_cut_utc, ref_cut_tpe = captured["ref_cut_utc"], captured["ref_cut_tpe"]
    pre_pay_econ = captured["pre_pay_econ"]
    pre_ref_econ = captured["pre_ref_econ"]
    assert not any("確認事件" in g for g in pre_pay_econ["gaps"])
    assert not any("確認事件" in g for g in pre_ref_econ["gaps"])
    assert pre_pay_econ["consolidated"]["collected"] == "37200"
    assert pre_ref_econ["consolidated"]["collected"] == "109200"
    assert pre_ref_econ["consolidated"]["refunded"] == "0"
    assert pre_ref_econ["consolidated"]["recognized"] == "104000"

    def assert_snapshots_unchanged():
        assert svc.economics(finance, period["period_start"], period["period_end"], period["mode"], pay_cut_utc) == pre_pay_econ
        assert svc.economics(finance, period["period_start"], period["period_end"], period["mode"], pay_cut_tpe) == pre_pay_econ
        assert svc.economics(finance, period["period_start"], period["period_end"], period["mode"], ref_cut_utc) == pre_ref_econ
        assert svc.economics(finance, period["period_start"], period["period_end"], period["mode"], ref_cut_tpe) == pre_ref_econ

    assert_snapshots_unchanged()

    # Reversing M14 store iteration order must leave historical cutoffs byte-for-byte identical
    def reverse_m14(st):
        st.payments = dict(reversed(list(st.payments.items())))
        st.refunds = dict(reversed(list(st.refunds.items())))
        st.outbox = dict(reversed(list(st.outbox.items())))
        st.audit_events = list(reversed(st.audit_events))

    world.modules["M14"].repository.atomic(reverse_m14)
    assert_snapshots_unchanged()

    post_dt = utc_now()
    post_utc, post_tpe = iso(post_dt), post_dt.astimezone(TAIPEI).isoformat()
    post_econ_utc = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc)
    post_econ_tpe = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_tpe)
    assert post_econ_utc == post_econ_tpe
    assert not any("確認事件" in g for g in post_econ_utc["gaps"])
    assert post_econ_utc["consolidated"]["collected"] == "109200"
    assert post_econ_utc["consolidated"]["refunded"] == "100"
    assert post_econ_utc["consolidated"]["recognized"] == "103900"

    # Replay payment webhook (exact duplicate & new event_id duplicate) and refund webhook (exact & quarantined)
    third_pay = payment_payloads[2]
    assert orig_call("payment-adapter", "POST", "/webhooks/payments", third_pay,
                     headers=s.webhook_headers("payment-provider-01")).body["status"] == "duplicate"
    assert orig_call("payment-adapter", "POST", "/webhooks/payments", {**third_pay, "event_id": str(uuid4())},
                     headers=s.webhook_headers("payment-provider-01")).body["status"] == "duplicate"
    assert orig_call("payment-adapter", "POST", "/webhooks/refunds", refund_payload,
                     headers=s.webhook_headers("payment-provider-01")).body["status"] == "duplicate"
    assert orig_call("payment-adapter", "POST", "/webhooks/refunds", {**refund_payload, "event_id": str(uuid4())},
                     headers=s.webhook_headers("payment-provider-01")).body["status"] == "quarantined"

    assert_snapshots_unchanged()
    assert svc.economics(finance, period["period_start"], period["period_end"], period["mode"], post_utc) == post_econ_utc


# ---------------------------------------------------------------------------
# PR #632 Seventh-Round Review Regressions (Codex2 findings 1–2)
# ---------------------------------------------------------------------------


def test_g10_g11_g13_service_cost_finance_role_revocation_and_recovery():
    """PR #632 R7-1: service_cost_per_customer requires FINANCE roles at preview/submit/compare."""
    from longhao_platform.types import Principal
    from tests.modules.analytics.test_ux5_improvement_handoff import Facts, SyntheticTarget

    AT = datetime(2026, 1, 2, tzinfo=UTC)
    NOW = datetime(2026, 4, 1, tzinfo=UTC)
    chain = "standard_advisory"
    tid, aid = uuid4(), uuid4()
    owner_id = str(uuid4())
    finance = Principal(aid, tid, "synthetic", frozenset({"finance_checker"}))
    revoked = replace(finance, roles=frozenset({"service_supervisor"}))
    other_fin = replace(finance, tenant_id=uuid4())

    def _cost_facts():
        f = Facts()
        f.metric_id = "service_cost_per_customer"
        f.dataset = Dataset(
            "statement-v1",
            (Sample(
                chain, AT, Decimal(300), Decimal(2),
                (Evidence("M14", "active_contract_service", "contract-service", AT, "statement-v1"),
                 Evidence("M13", "cost", "item", AT, "3")),
                chain, detail_roles=frozenset({"finance_checker"}),
            ),),
        )
        return f

    # 1. Codex2 exact minimal repro on UX5_EXTENDED_POLICY: role revocation must block preview/submit/compare
    facts = _cost_facts()
    service = AnalyticsService(facts, None, clock=lambda: NOW, policy=UX5_EXTENDED_POLICY)
    target = SyntheticTarget(finance, owner_id)
    adapter = ImprovementHandoff(service, {"M13": target})
    selection = dict(
        metric="service_cost_per_customer", group=chain,
        start="2026-01-01", end="2026-02-01",
        as_of="2026-02-01T00:00:00Z", record_id=chain,
    )
    source = adapter.preview(finance, selection)
    assert (source.value, source.unit, source.source_version) == ("150", "TWD", "statement-v1")
    payload = dict(
        selection=selection, fingerprint=source.fingerprint, module="M13", owner_id=owner_id,
        problem="每戶成本偏高", measure="檢視流程", target="120",
        observe_from="2026-02-02", observe_until="2026-03-01",
        expected_version=3, idempotency_key="r7-cost-01",
    )
    first = adapter.submit(finance, payload)
    assert first.state == "confirmed" and first.work_id == "work-1"
    assert [c[0] for c in target.calls] == ["lookup", "execute"]

    # Same actor/tenant, role revoked to service_supervisor only (target still allows M13 actor)
    target.actor = revoked
    with pytest.raises(PlatformError) as prev_err:
        adapter.preview(revoked, selection)
    assert prev_err.value.status == 403 and prev_err.value.code == "IMPROVEMENT_SOURCE_DENIED"
    with pytest.raises(PlatformError) as sub_err:
        adapter.submit(revoked, payload)
    assert sub_err.value.status == 403 and sub_err.value.code == "IMPROVEMENT_SOURCE_DENIED"
    # No lookup call allowed after revocation
    assert [c[0] for c in target.calls] == ["lookup", "execute"]

    # compare() must not leak baseline_value/target on immature, mature, or cancelled branches
    work = ImprovementWorkRecord(
        work_id="work-1", tenant_id=str(tid), module="M13", owner_id=owner_id,
        selection=source.selection,
        baseline_value=source.value, baseline_numerator=source.numerator,
        baseline_denominator=source.denominator, unit=source.unit,
        metric_version=source.metric_version, source_version=source.source_version,
        rule_versions=source.rule_versions, target="120",
        observe_from="2026-02-02", observe_until="2026-03-01",
    )
    cancelled_work = work.model_copy(update={"status": "cancelled"})
    for rec in (work, cancelled_work):
        cmp_adapter = ImprovementHandoff(service, {"M13": target}, work_port=_FakeWorkPort(rec))
        for as_of_val in ("2026-02-15T00:00:00Z", "2026-03-10T00:00:00Z"):
            with pytest.raises(PlatformError) as cmp_err:
                cmp_adapter.compare(revoked, {"work_id": "work-1", "as_of": as_of_val})
            assert cmp_err.value.status == 403 and cmp_err.value.code == "IMPROVEMENT_SOURCE_DENIED"

    # Authorized finance gets immature response; cross-tenant finance gets 404
    cmp_ok = ImprovementHandoff(service, {"M13": target}, work_port=_FakeWorkPort(work))
    imm = cmp_ok.compare(finance, {"work_id": "work-1", "as_of": "2026-02-15T00:00:00Z"})
    assert imm.state == "immature" and imm.comparable is False
    assert imm.baseline_value == "150" and imm.target == "120"
    for as_of_val in ("2026-02-15T00:00:00Z", "2026-03-10T00:00:00Z"):
        with pytest.raises(PlatformError) as cross_err:
            cmp_ok.compare(other_fin, {"work_id": "work-1", "as_of": as_of_val})
        assert cross_err.value.status == 404 and cross_err.value.code == "IMPROVEMENT_WORK_NOT_FOUND"

    # 2. Authorized finance unknown recovery, source change rejection, and cross-tenant rejection
    class _TenantScopedReceiptPort:
        def __init__(self, actor, owner):
            self.actor = actor
            self.owner = owner
            self.calls = []
            self.writes = {}
            self.timeout = False

        def lookup(self, principal, command):
            self.calls.append(("lookup", principal, command))
            receipt = self.writes.get((str(principal.tenant_id), command.request.idempotency_key))
            if receipt and receipt.digest != command.digest:
                raise PlatformError(409, "KEY_REUSED")
            return receipt

        def execute(self, principal, command):
            self.calls.append(("execute", principal, command))
            self.writes[(str(principal.tenant_id), command.request.idempotency_key)] = Receipt(
                digest=command.digest, work_id="work-1",
            )
            if self.timeout:
                raise TimeoutError
            return self.writes[(str(principal.tenant_id), command.request.idempotency_key)]

    for policy, lookup_only in (
        (UX5_EXTENDED_POLICY, False),
        (DEFAULT_POLICY, True),
        (UX5_EXTENDED_POLICY, True),
    ):
        f_case = _cost_facts()
        svc_case = AnalyticsService(f_case, None, clock=lambda: NOW, policy=policy)
        snap = ImprovementHandoff(svc_case).preview(finance, selection)
        p_case = {**payload, "fingerprint": snap.fingerprint, "idempotency_key": f"r7-rec-{policy.contract_profile}-{int(lookup_only)}"}
        port = SyntheticTarget(finance, owner_id)
        port.timeout = True
        h_case = ImprovementHandoff(svc_case, {"M13": port})

        # Step 1: initial timeout -> unknown
        res1 = h_case.submit(finance, p_case)
        assert res1.state == "unknown" and res1.work_id is None
        calls_before_revoke = len(port.calls)

        # Step 2: source changes after initial accepted write
        f_case.dataset = replace(f_case.dataset, version="statement-v2")

        # Step 3: revoked service_supervisor cannot lookup
        port.actor = revoked
        with pytest.raises(PlatformError) as rev_err:
            h_case.submit(revoked, p_case)
        assert rev_err.value.status == 403 and rev_err.value.code == "IMPROVEMENT_SOURCE_DENIED"
        assert len(port.calls) == calls_before_revoke

        # Step 4: authorized finance recovers confirmed receipt with only 1 execute total
        port.actor = finance
        res2 = h_case.submit(finance, p_case, lookup_only=lookup_only)
        assert res2.state == "confirmed" and res2.work_id == "work-1"
        assert [c[0] for c in port.calls].count("execute") == 1

        # Step 5: new key after statement-v2 rejected with 409 IMPROVEMENT_SOURCE_CHANGED
        with pytest.raises(PlatformError) as stale_err:
            h_case.submit(finance, {**p_case, "idempotency_key": f"{p_case['idempotency_key']}-new"})
        assert stale_err.value.status == 409 and stale_err.value.code == "IMPROVEMENT_SOURCE_CHANGED"
        assert [c[0] for c in port.calls].count("execute") == 1

        # Step 6a: cross-tenant finance rejected by target -> 403 TARGET_DENIED, no second write
        with pytest.raises(PlatformError) as xt_err:
            h_case.submit(other_fin, p_case, lookup_only=lookup_only)
        assert xt_err.value.status == 403 and xt_err.value.code == "TARGET_DENIED"
        assert len(port.writes) == 1

        # Step 6b: tenant-scoped port returning None for foreign tenant -> 409 IMPROVEMENT_SOURCE_CHANGED, no execute
        tport = _TenantScopedReceiptPort(finance, owner_id)
        tport.timeout = True
        f_t = _cost_facts()
        svc_t = AnalyticsService(f_t, None, clock=lambda: NOW, policy=policy)
        snap_t = ImprovementHandoff(svc_t).preview(finance, selection)
        p_t = {**payload, "fingerprint": snap_t.fingerprint, "idempotency_key": f"r7-ten-{policy.contract_profile}-{int(lookup_only)}"}
        h_t = ImprovementHandoff(svc_t, {"M13": tport})
        assert h_t.submit(finance, p_t).state == "unknown"
        exec_count = [c[0] for c in tport.calls].count("execute")
        assert exec_count == 1
        with pytest.raises(PlatformError) as xt2_err:
            h_t.submit(other_fin, p_t)
        assert xt2_err.value.status == 409 and xt2_err.value.code == "IMPROVEMENT_SOURCE_CHANGED"
        assert [c[0] for c in tport.calls].count("execute") == 1


def test_g13a_compare_rejects_inverted_baseline_as_of_and_taipei_boundaries():
    """PR #632 R7-2: compare rejects baseline as_of on/after observe_from (Taipei) with UTC equivalence."""
    from longhao_platform.types import Principal

    tid, aid = uuid4(), uuid4()
    sup = Principal(aid, tid, "sup", frozenset({"service_supervisor"}))
    now = datetime(2026, 5, 1, 0, 0, tzinfo=UTC)

    class _ComplaintFacts:
        def metric(self, _tenant, mid, period, _principal):
            if mid != "complaint_rate":
                return Dataset("empty")
            num = 1 if period.start.month == 1 else 0
            rows = tuple(
                Sample(
                    f"c-{period.start.month}-{i}",
                    datetime(2026, period.start.month, 10, tzinfo=UTC),
                    Decimal(1 if i < num else 0),
                    Decimal(1),
                    (Evidence("M13", "service_case", f"c-{period.start.month}-{i}", datetime(2026, period.start.month, 10, tzinfo=UTC), "1"),),
                )
                for i in range(5)
            )
            return Dataset("m13-service-cases-v1", rows)

        def economy(self, _tenant, _period):
            raise NotImplementedError

    svc_good = AnalyticsService(_ComplaintFacts(), _ComplaintFacts(), clock=lambda: now, policy=UX5_EXTENDED_POLICY)
    mv = UX5_EXTENDED_POLICY.metric_version()
    sel = Selection(
        metric="complaint_rate", group=None,
        start="2026-01-01", end="2026-02-01",
        as_of="2026-02-01T00:00:00Z", record_id="c-1-0",
    )
    work = ImprovementWorkRecord(
        population_digest=ImprovementHandoff(svc_good).preview(sup, sel.model_dump()).population_digest,
        work_id="w-comp", tenant_id=str(tid), module="M13", owner_id=str(aid), selection=sel,
        baseline_value="0.2", baseline_numerator="1", baseline_denominator="5", unit="ratio",
        metric_version=mv, source_version="m13-service-cases-v1", rule_versions=(mv,),
        target="0.1", observe_from="2026-03-01", observe_until="2026-04-01",
    )

    def _cmp(baseline_as_of: str, compare_as_of: str):
        w = work.model_copy(update={"selection": sel.model_copy(update={"as_of": baseline_as_of})})
        if baseline_as_of in ("2026-02-28T23:59:59+08:00", "2026-02-28T15:59:59Z"):
            original = ImprovementHandoff(svc_good).preview(sup, {**sel.model_dump(), "as_of": "2026-02-28T15:59:59Z"})
            w = w.model_copy(update={"population_digest": original.population_digest})
        return ImprovementHandoff(svc_good, work_port=_FakeWorkPort(w)).compare(
            sup, {"work_id": "w-comp", "as_of": compare_as_of},
        )

    # Codex2 exact minimal repro: baseline as_of after observation ended (2026-04-05)
    after_end = _cmp("2026-04-05T00:00:00Z", "2026-05-01T00:00:00Z")
    assert after_end.state == "not_comparable" and after_end.comparable is False
    assert after_end.target_met is None and after_end.followup_value is None and after_end.delta is None

    # Also rejected before observation ends (immature branch must not hide inverted timeline)
    after_end_imm = _cmp("2026-04-05T00:00:00Z", "2026-03-15T00:00:00Z")
    assert after_end_imm.state == "not_comparable" and after_end_imm.comparable is False
    assert after_end_imm.target_met is None

    # Mid-observation snapshot (2026-03-15)
    mid_obs = _cmp("2026-03-15T00:00:00Z", "2026-05-01T00:00:00Z")
    assert mid_obs.state == "not_comparable" and mid_obs.comparable is False
    assert mid_obs.target_met is None and mid_obs.followup_value is None and mid_obs.delta is None

    # Taipei boundary: same Taipei day as observe_from (2026-03-01) rejected; UTC equivalent identical
    tpe_bad = _cmp("2026-03-01T00:00:00+08:00", "2026-05-01T00:00:00Z")
    utc_bad = _cmp("2026-02-28T16:00:00Z", "2026-05-01T00:00:00Z")
    assert tpe_bad == utc_bad
    assert tpe_bad.state == "not_comparable" and tpe_bad.comparable is False
    assert tpe_bad.target_met is None and tpe_bad.followup_value is None and tpe_bad.delta is None

    # Taipei boundary: last second before observe_from (2026-02-28 23:59:59+08:00) valid; UTC equivalent identical
    tpe_ok = _cmp("2026-02-28T23:59:59+08:00", "2026-05-01T00:00:00Z")
    utc_ok = _cmp("2026-02-28T15:59:59Z", "2026-05-01T00:00:00Z")
    assert tpe_ok == utc_ok
    assert tpe_ok.state == "comparable" and tpe_ok.comparable is True
    assert tpe_ok.delta == "-0.2" and tpe_ok.target_met is True


# ---------------------------------------------------------------------------
# PR #632 R8: G12c obligation correction history & G9/G12a M13 case state cutoff
# ---------------------------------------------------------------------------


def _make_m13_annual_env():
    """Build real M13 ServiceCaseService + InMemoryRepository + synthetic ports
    mirroring tests/modules/service_cases/test_ux5_annual_review.py::assigned.
    """
    from modules.service_cases.automation import LocalDraftingAssistant
    from modules.service_cases.domain import ActorContext, wire_time
    from modules.service_cases.fulfillment import COMPLAINT, INVESTMENT, QualifiedHandler
    from modules.service_cases.ports import (
        FakeChannelBindings,
        FakeContactEvidence,
        FakeIntegrationKeys,
        FakeKnowledgeBase,
        FakeObjectAssetStore,
        FakeSuppressionRequests,
        FakeTechnicalResults,
    )
    from modules.service_cases.repository import InMemoryRepository
    from modules.service_cases.service import ServiceCaseService
    from modules.service_cases.synthetic_fulfillment import FakeServiceQualifications
    from tests.modules.service_cases.conftest import (
        AGENT,
        AGENT_TWO,
        CHANNEL_BINDING,
        CONSENT_EVIDENCE,
        CONTEXT_EVIDENCE,
        CUSTOMER_ID,
        INTERACTION_CONTENT_ASSET,
        KNOWLEDGE_SOURCE_REF,
        KNOWLEDGE_VERSION,
        MESSAGING_ADAPTER,
        NOTICE_EVIDENCE,
        NOW,
        ORIGINAL_CONTENT_ASSET,
        RECEIPT_EVIDENCE,
        REOPEN_EVIDENCE,
        SUPERVISOR,
        TENANT,
        WEBHOOK_PROVIDER,
        WEBHOOK_SECRET,
        FixedClock,
    )
    from tests.modules.service_cases.test_ux5_annual_review import (
        Availability,
        Obligations,
        analyst_context,
        event,
        handoff,
        new_fact,
        receive,
        register,
        relay,
    )
    from tests.modules.service_cases.test_ux5_service_costs import Contracts

    repo = InMemoryRepository()
    assets = FakeObjectAssetStore()
    for asset_id in (
        ORIGINAL_CONTENT_ASSET, INTERACTION_CONTENT_ASSET, NOTICE_EVIDENCE, CONTEXT_EVIDENCE,
        CONSENT_EVIDENCE, RECEIPT_EVIDENCE, REOPEN_EVIDENCE,
    ):
        assets.add(TENANT, asset_id)
    kb = FakeKnowledgeBase()
    kb.approve(TENANT, KNOWLEDGE_VERSION, KNOWLEDGE_SOURCE_REF)
    bindings = FakeChannelBindings()
    bindings.add(TENANT, CHANNEL_BINDING, CUSTOMER_ID, "email")
    suppression = FakeSuppressionRequests()
    technical = FakeTechnicalResults()
    contacts = FakeContactEvidence()
    assistant = LocalDraftingAssistant()
    keys = FakeIntegrationKeys()
    keys.add(TENANT, WEBHOOK_PROVIDER, WEBHOOK_SECRET)
    clock = FixedClock(NOW)

    svc_m13 = ServiceCaseService(
        repo, assets, kb, bindings, suppression, assistant, keys,
        clock=clock, technical_results=technical, contact_evidence=contacts,
        no_response_after=timedelta(0),
    )
    svc_m13.annual_review_source = Obligations()
    svc_m13.service_evidence = Contracts()
    fact = new_fact()
    register(svc_m13, fact)

    agent = ActorContext(TENANT, AGENT, frozenset({"service_agent"}), principal_type="staff")
    agent_two = ActorContext(TENANT, AGENT_TWO, frozenset({"service_agent"}), principal_type="staff")
    sup_actor = ActorContext(TENANT, SUPERVISOR, frozenset({"service_supervisor"}), principal_type="staff")
    msg_adapter = ActorContext(TENANT, MESSAGING_ADAPTER, frozenset({"service_messaging_adapter"}), principal_type="service")

    caller, body = relay(), event(fact)
    case_id = receive(svc_m13, caller, body).data["case_id"]
    analyst = analyst_context()
    svc_m13.qualifications = FakeServiceQualifications()
    svc_m13.qualifications.register(TENANT, QualifiedHandler(
        analyst.actor_id, "合成顧問", INVESTMENT, "synthetic-credential", NOW + timedelta(days=4),
    ))
    svc_m13.qualifications.register(TENANT, QualifiedHandler(
        SUPERVISOR, "合成客訴主管", COMPLAINT, "synthetic-complaint-credential", NOW + timedelta(days=4),
    ))
    svc_m13.review_availability = Availability()
    for hour in (1, 2):
        svc_m13.review_availability.slots.add((TENANT, case_id, analyst.actor_id, NOW + timedelta(hours=hour)))
    assert handoff(svc_m13, agent, case_id, analyst).data["version"] == 2

    m13_bundle = {
        "service": svc_m13,
        "repository": repo,
        "assets": assets,
        "knowledge_base": kb,
        "channel_bindings": bindings,
        "suppression": suppression,
        "assistant": assistant,
        "integration_keys": keys,
        "clock": clock,
    }
    world = SimpleNamespace(modules={"M13": svc_m13}, tenant_id=TENANT)
    facts = ModuleFacts(lambda: world, policy=UX5_EXTENDED_POLICY)
    analytics = AnalyticsService(facts, None, clock=clock, policy=UX5_EXTENDED_POLICY)
    from longhao_platform.types import Principal
    sup_principal = Principal(UUID(SUPERVISOR), UUID(TENANT), "sup", frozenset({"service_supervisor"}))
    return SimpleNamespace(
        m13=m13_bundle,
        s=svc_m13,
        repo=repo,
        clock=clock,
        fact=fact,
        caller=caller,
        body=body,
        case_id=case_id,
        agent=agent,
        agent_two=agent_two,
        sup_actor=sup_actor,
        msg_adapter=msg_adapter,
        analyst=analyst,
        analytics=analytics,
        sup=sup_principal,
        NOW=NOW,
        TENANT=TENANT,
        wire_time=wire_time,
    )


def _reverse_m13_state(repo):
    from copy import deepcopy
    st = deepcopy(repo.snapshot())
    st.inbox = dict(reversed(list(st.inbox.items())))
    st.cases = dict(reversed(list(st.cases.items())))
    st.audit_events = list(reversed(st.audit_events))
    st.idempotency = dict(reversed(list(st.idempotency.items())))
    st.outbox = dict(reversed(list(st.outbox.items())))
    st.sla_events = dict(reversed(list(st.sla_events.items())))
    st.fulfillments = dict(reversed(list(st.fulfillments.items())))
    st.case_resolutions = dict(reversed(list(st.case_resolutions.items())))
    st.interactions = dict(reversed(list(st.interactions.items())))
    st.response_dispatches = dict(reversed(list(st.response_dispatches.items())))
    for case in st.cases.values():
        if case.annual_review is not None:
            case.annual_review.corrections = list(reversed(case.annual_review.corrections))
    repo.replace_for_test(st)


def test_g12c_obligation_correction_preserves_historical_snapshots_and_gaps():
    """PR #632 R8-1: obligation_completion_rate selects the due_at active at as_of from M13 inbox."""
    from copy import deepcopy
    from tests.modules.service_cases.test_ux5_annual_review import change, completion, event, receive, register

    env = _make_m13_annual_env()
    s, f, caller, case_id, agent, analyst = env.s, env.fact, env.caller, env.case_id, env.agent, env.analyst
    svc, sup, clock, NOW = env.analytics, env.sup, env.clock, env.NOW

    def _query(start: str, end: str, as_of: str):
        recs = svc.records(sup, "obligation_completion_rate", start, end, "module_data", as_of, None, 0, 100)
        view_m = index(svc.view(sup, start, end, "module_data", as_of))["obligation_completion_rate"]
        # Denominator & drill consistency when not unavailable with source gaps
        if not recs["gaps"]:
            assert view_m["observations"] == recs["total"]
            assert view_m["denominator"] == str(recs["total"])
            if recs["total"] == 0:
                assert view_m["state"] == "unavailable"
                assert view_m["numerator"] is None
        else:
            assert view_m["state"] == "unavailable"
            assert view_m["denominator"] is None
        return recs, view_m

    d21, d22, d23, d24 = "2026-11-21", "2026-11-22", "2026-11-23", "2026-11-24"
    t0 = NOW
    t5 = NOW + timedelta(seconds=300)
    t10 = NOW + timedelta(seconds=600)
    t20 = NOW + timedelta(seconds=1200)
    t30 = NOW + timedelta(seconds=1800)

    # Baseline at NOW (v2, due_at = 2026-11-22)
    base_22, base_v22 = _query(d22, d23, t0.isoformat())
    base_23, base_v23 = _query(d23, d24, t0.isoformat())
    assert (base_22["total"], base_23["total"]) == (1, 0)
    assert base_22["gaps"] == [] and base_23["gaps"] == []
    assert next(r["version"] for r in base_22["records"][0]["sources"] if r["resource"] == "service_case") == "2"
    assert not any(r["resource"] == "annual_review_correction" for r in base_22["records"][0]["sources"])

    # Step 1: advance(300) -> schedule (v3)
    clock.advance(300)
    assert change(s, agent, case_id, 2, "scheduled", appointment_at=env.wire_time(NOW + timedelta(hours=1))).data["version"] == 3

    # Step 2: advance(300) -> correction v4 moves due_at to NOW (2026-11-23)
    clock.advance(300)
    new_v4 = replace(f, due_at=NOW, version=4, correction_reason="corrected")
    register(s, new_v4)
    ev_v4 = event(new_v4)
    resp_v4 = receive(s, caller, ev_v4, "corrected-event", 4)
    assert resp_v4.status == 200 and resp_v4.data["version"] == 4

    # Historical snapshot at NOW MUST stay (1, 0), byte-for-byte identical, UTC == Taipei
    r22_utc, _ = _query(d22, d23, t0.isoformat())
    r23_utc, _ = _query(d23, d24, t0.isoformat())
    r22_tpe, _ = _query(d22, d23, t0.astimezone(TAIPEI).isoformat())
    r23_tpe, _ = _query(d23, d24, t0.astimezone(TAIPEI).isoformat())
    assert (r22_utc["total"], r23_utc["total"]) == (1, 0)
    assert r22_utc == base_22 and r23_utc == base_23
    assert r22_tpe == base_22 and r23_tpe == base_23
    assert r22_utc["gaps"] == [] and r23_utc["gaps"] == []
    assert next(r["version"] for r in r22_utc["records"][0]["sources"] if r["resource"] == "service_case") == "2"

    # At NOW + 5m: still (1, 0), service_case v3, no correction yet
    r22_t5, _ = _query(d22, d23, t5.isoformat())
    r23_t5, _ = _query(d23, d24, t5.isoformat())
    assert (r22_t5["total"], r23_t5["total"]) == (1, 0)
    assert next(r["version"] for r in r22_t5["records"][0]["sources"] if r["resource"] == "service_case") == "3"
    assert not any(r["resource"] == "annual_review_correction" for r in r22_t5["records"][0]["sources"])

    # At NOW + 10m: correction v4 is effective -> (0, 1), UTC == Taipei, carries correction ref v4
    r22_t10, _ = _query(d22, d23, t10.isoformat())
    r23_t10, _ = _query(d23, d24, t10.isoformat())
    r22_t10_tpe, _ = _query(d22, d23, t10.astimezone(TAIPEI).isoformat())
    r23_t10_tpe, _ = _query(d23, d24, t10.astimezone(TAIPEI).isoformat())
    assert (r22_t10["total"], r23_t10["total"]) == (0, 1)
    assert r22_t10 == r22_t10_tpe and r23_t10 == r23_t10_tpe
    assert r22_t10["gaps"] == [] and r23_t10["gaps"] == []
    corr_refs = [r for r in r23_t10["records"][0]["sources"] if r["resource"] == "annual_review_correction"]
    assert len(corr_refs) == 1 and corr_refs[0]["id"] == ev_v4["event_id"] and corr_refs[0]["version"] == "4"
    assert next(r["version"] for r in r23_t10["records"][0]["sources"] if r["resource"] == "service_case") == "4"

    # Step 3: multiple corrections — v5 moves to 11/21 (already due), v6 moves back to 11/22
    clock.advance(600)
    new_v5 = replace(f, due_at=NOW - timedelta(days=2), version=5, correction_reason="earlier")
    register(s, new_v5)
    ev_v5 = event(new_v5)
    assert receive(s, caller, ev_v5, "corrected-event-v5", 5).status == 200

    clock.advance(600)
    new_v6 = replace(f, due_at=NOW - timedelta(days=1), version=6, correction_reason="restored")
    register(s, new_v6)
    ev_v6 = event(new_v6)
    assert receive(s, caller, ev_v6, "corrected-event-v6", 6).status == 200

    def _triple(at_dt):
        return tuple(_query(a, b, at_dt.isoformat())[0]["total"] for a, b in ((d21, d22), (d22, d23), (d23, d24)))

    assert _triple(t0) == (0, 1, 0)
    assert _triple(t10) == (0, 0, 1)
    assert _triple(t20) == (1, 0, 0)
    assert _triple(t30) == (0, 1, 0)
    assert _triple(t20.astimezone(TAIPEI)) == (1, 0, 0)
    assert _triple(t30.astimezone(TAIPEI)) == (0, 1, 0)

    # Fulfill after v6 (appointment at NOW + 1h)
    clock.advance(2000)
    t_done = clock()
    done = s.record_service_fulfillment(
        analyst, case_id, completion(t_done), expected_version=6, idempotency_key="review-done-v6",
    )
    assert done.status == 201
    pre_done_rec, pre_done_view = _query(d22, d23, t30.isoformat())
    post_done_rec, post_done_view = _query(d22, d23, t_done.isoformat())
    assert (pre_done_view["numerator"], pre_done_view["denominator"]) == ("0", "1")
    assert pre_done_rec["records"][0]["outcome"] == "owed"
    assert (post_done_view["numerator"], post_done_view["denominator"]) == ("1", "1")
    assert post_done_rec["records"][0]["outcome"] == "fulfilled"

    # Reordering invariance across reversed store dicts/lists and corrections list
    before_reorder = {
        at.isoformat(): tuple(_query(a, b, at.isoformat()) for a, b in ((d21, d22), (d22, d23), (d23, d24)))
        for at in (t0, t10, t20, t30, t_done)
    }
    _reverse_m13_state(env.repo)
    after_reorder = {
        at.isoformat(): tuple(_query(a, b, at.isoformat()) for a, b in ((d21, d22), (d22, d23), (d23, d24)))
        for at in (t0, t10, t20, t30, t_done)
    }
    assert after_reorder == before_reorder

    # Missing / corrupt inbox proof MUST fail closed with gaps on affected periods only
    valid_state = deepcopy(env.repo.snapshot())

    # Case A: missing correction v4 inbox receipt
    s_missing = deepcopy(valid_state)
    del s_missing.inbox[(env.TENANT, "M13", "M02", ev_v4["event_id"])]
    env.repo.replace_for_test(s_missing)
    for at in (t0, t10):
        for a, b in ((d22, d23), (d23, d24)):
            rec_g, view_g = _query(a, b, at.isoformat())
            assert rec_g["gaps"] and rec_g["total"] == 0
            assert view_g["state"] == "unavailable" and view_g["denominator"] is None
    unrelated_rec, unrelated_view = _query("2026-11-26", "2026-11-27", t10.isoformat())
    assert unrelated_rec["gaps"] == [] and unrelated_rec["total"] == 0
    assert unrelated_view["denominator"] == "0"

    # Case B: corrupt inbox receipts (applied_at=None, result_code, sequence_no, non-monotonic applied_at)
    for mutator in (
        lambda st: st.inbox.__setitem__(
            (env.TENANT, "M13", "M02", ev_v4["event_id"]),
            replace(st.inbox[(env.TENANT, "M13", "M02", ev_v4["event_id"])], applied_at=None),
        ),
        lambda st: st.inbox.__setitem__(
            (env.TENANT, "M13", "M02", ev_v4["event_id"]),
            replace(st.inbox[(env.TENANT, "M13", "M02", ev_v4["event_id"])], result_code="existing"),
        ),
        lambda st: st.inbox.__setitem__(
            (env.TENANT, "M13", "M02", ev_v4["event_id"]),
            replace(st.inbox[(env.TENANT, "M13", "M02", ev_v4["event_id"])], sequence_no=99),
        ),
        lambda st: st.inbox.__setitem__(
            (env.TENANT, "M13", "M02", ev_v5["event_id"]),
            replace(st.inbox[(env.TENANT, "M13", "M02", ev_v5["event_id"])], applied_at=t5),
        ),
        lambda st: setattr(st.cases[(env.TENANT, case_id)].annual_review, "corrections", [("bad-entry",)]),
        lambda st: (
            setattr(st.cases[(env.TENANT, case_id)].annual_review, "original", None),
            setattr(st.cases[(env.TENANT, case_id)].annual_review, "corrections", []),
        ),
    ):
        bad = deepcopy(valid_state)
        mutator(bad)
        env.repo.replace_for_test(bad)
        rec_b, view_b = _query(d22, d23, t10.isoformat())
        assert rec_b["gaps"] and rec_b["total"] == 0
        assert view_b["state"] == "unavailable" and view_b["denominator"] is None


def test_g9_g12a_m13_case_state_history_escalation_review_and_unknown_guard():
    """PR #632 R8-2: _m13_case_at_cutoff restores assigned/waiting_internal/waiting_customer and never guesses."""
    from copy import deepcopy
    from modules.service_cases.domain import AuditEvent
    from tests.modules.service_cases.conftest import (
        CONTEXT_EVIDENCE,
        CUSTOMER_ID,
        NOTICE_EVIDENCE,
        RECEIPT_EVIDENCE,
        REOPEN_EVIDENCE,
        SUPERVISOR,
        case_body,
        create_case,
        log_outbound_notice,
    )
    from tests.modules.service_cases.test_ux5_annual_review import change, completion
    from tests.modules.service_cases.test_ux5_closure_evidence import _reported

    env = _make_m13_annual_env()
    s, case_id, agent, agent_two, msg_adapter, analyst = (
        env.s, env.case_id, env.agent, env.agent_two, env.msg_adapter, env.analyst,
    )
    svc, sup, clock, NOW = env.analytics, env.sup, env.clock, env.NOW
    d23, d24 = "2026-11-23", "2026-11-24"

    def _case_rec(metric_id: str, cid: str, at_dt):
        recs = svc.records(sup, metric_id, d23, d24, "module_data", at_dt.isoformat(), None, 0, 100)["records"]
        return next(r for r in recs if r["id"] == cid)

    def _case_ver_state(rec):
        ver = next(ref["version"] for ref in rec["sources"] if ref["resource"] == "service_case")
        return ver, rec["context"]["case_state"]

    # 1. Exact Codex2 minimal repro: assigned -> update_annual_review("scheduled")
    t0 = NOW
    assert _case_ver_state(_case_rec("complaint_rate", case_id, t0)) == ("2", "assigned")

    clock.advance(300)
    t5 = clock()
    sched = change(s, agent, case_id, 2, "scheduled", appointment_at=env.wire_time(NOW + timedelta(hours=1)))
    assert sched.data["version"] == 3 and sched.data["case_state"] == "assigned"

    # Re-read at NOW (UTC and Taipei equivalent): MUST remain ("2", "assigned"), NOT "new"
    assert _case_ver_state(_case_rec("complaint_rate", case_id, t0)) == ("2", "assigned")
    assert _case_ver_state(_case_rec("complaint_rate", case_id, t0.astimezone(TAIPEI))) == ("2", "assigned")

    # 2. Full annual review lifecycle: invite dispatch (v4) -> no_response (v5) -> rescheduled (v6) -> fulfillment (v7)
    _reported(env.m13, agent, agent_two, msg_adapter, s.get_service_case(agent, case_id).data, "invite")
    # _reported produces delivered receipt at t5; case version should be 4 (send_service_response bumps version without audit)
    case_after_invite = s.get_service_case(agent, case_id).data
    invite_ver = str(case_after_invite["version"])
    assert invite_ver == "4"

    s.no_response_after = timedelta(minutes=5)
    clock.advance(300)
    t10 = clock()
    unanswered = change(s, agent, case_id, 4, "no_response", notice_id=RECEIPT_EVIDENCE)
    assert unanswered.data["version"] == 5 and unanswered.data["case_state"] == "waiting_customer"

    clock.advance(300)
    t15 = clock()
    revised = change(s, agent, case_id, 5, "rescheduled", appointment_at=env.wire_time(NOW + timedelta(hours=2)), reason="備選時段")
    assert revised.data["version"] == 6 and revised.data["case_state"] == "assigned"

    clock.advance(7200)
    t_done = clock()
    done = s.record_service_fulfillment(analyst, case_id, completion(t_done), expected_version=6, idempotency_key="review-done-lc")
    assert done.status == 201 and s.get_service_case(agent, case_id).data["version"] == 7

    for at_dt, expected in (
        (t0, ("2", "assigned")),
        (t5, ("4", "assigned")),
        (t10, ("5", "waiting_customer")),
        (t15, ("6", "assigned")),
        (t_done, ("7", "assigned")),
    ):
        assert _case_ver_state(_case_rec("complaint_rate", case_id, at_dt)) == expected
        assert _case_ver_state(_case_rec("complaint_rate", case_id, at_dt.astimezone(TAIPEI))) == expected

    # Clearing update_annual_review idempotency receipts still recovers waiting_customer via annual_review.history
    snapshot_full = deepcopy(env.repo.snapshot())
    st_no_review_receipt = deepcopy(snapshot_full)
    st_no_review_receipt.idempotency = {
        k: v for k, v in st_no_review_receipt.idempotency.items() if v.operation != "update_annual_review"
    }
    env.repo.replace_for_test(st_no_review_receipt)
    assert _case_ver_state(_case_rec("complaint_rate", case_id, t10)) == ("5", "waiting_customer")
    assert _case_ver_state(_case_rec("complaint_rate", case_id, t15)) == ("6", "assigned")
    env.repo.replace_for_test(snapshot_full)

    # 3. Escalate WITHOUT assignee -> waiting_internal, then assign_service_case (specialist vs general)
    # 3a. Specialist case (complaint): waiting_internal -> assign -> assigned
    clock.value = NOW
    spec_id = create_case(s, agent, "spec-open-001", category="complaint").data["id"]
    s.escalate_service_case(agent, spec_id, {
        "target_queue": "service_supervisor", "reason_code": "complaint_review",
        "due_at": env.wire_time(NOW + timedelta(days=1)), "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=1, idempotency_key="spec-esc-001")
    clock.advance(300)
    s.assign_service_case(env.sup_actor, spec_id, {
        "assignee_id": SUPERVISOR, "reason_code": "assign_complaint",
    }, expected_version=2, idempotency_key="spec-asg-001")
    assert _case_ver_state(_case_rec("complaint_rate", spec_id, t0)) == ("2", "waiting_internal")
    assert _case_ver_state(_case_rec("complaint_rate", spec_id, t5)) == ("3", "assigned")

    # 3b. General case (billing): waiting_internal -> assign (MUST stay waiting_internal!) -> notice -> resolved
    clock.value = NOW
    gen_id = create_case(s, agent, "gen-open-001", category="billing").data["id"]
    s.escalate_service_case(agent, gen_id, {
        "target_queue": "finance", "reason_code": "invoice_copy_only",
        "due_at": env.wire_time(NOW + timedelta(days=1)), "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=1, idempotency_key="gen-esc-001")
    clock.advance(300)
    gen_asg = s.assign_service_case(env.sup_actor, gen_id, {
        "assignee_id": env.agent_two.actor_id, "reason_code": "assign_general",
    }, expected_version=2, idempotency_key="gen-asg-001")
    assert gen_asg.data["state"] == "waiting_internal"
    clock.advance(300)
    next_v = log_outbound_notice(env.m13, agent, gen_id, 3, "gen-res")
    s.resolve_service_case(agent, gen_id, {
        "resolution_code": "fixed", "resolution_summary": "完成核對",
        "customer_notice_evidence_id": NOTICE_EVIDENCE,
    }, expected_version=next_v, idempotency_key="gen-resolve-001")
    assert _case_ver_state(_case_rec("complaint_rate", gen_id, t0)) == ("2", "waiting_internal")
    assert _case_ver_state(_case_rec("complaint_rate", gen_id, t5)) == ("3", "waiting_internal")
    assert _case_ver_state(_case_rec("complaint_rate", gen_id, t10)) == ("5", "resolved")

    # 4. Resolve -> reopen -> re-resolve regression (complaint_rate + first_contact_resolution_rate)
    clock.value = NOW
    rr_id = create_case(s, agent, "rr-open-001", category="contract").data["id"]
    v_rr = log_outbound_notice(env.m13, agent, rr_id, 1, "rr-first")
    s.resolve_service_case(agent, rr_id, {
        "resolution_code": "fixed", "resolution_summary": "首次解決",
        "customer_notice_evidence_id": NOTICE_EVIDENCE,
    }, expected_version=v_rr, idempotency_key="rr-res-001")
    clock.advance(300)
    s.reopen_service_case(agent, rr_id, {"reason_code": "same_problem"}, expected_version=3, idempotency_key="rr-reopen-001")
    clock.advance(300)
    v_rr2 = log_outbound_notice(env.m13, agent, rr_id, 4, "rr-second", asset=REOPEN_EVIDENCE)
    s.resolve_service_case(agent, rr_id, {
        "resolution_code": "fixed", "resolution_summary": "再次解決",
        "customer_notice_evidence_id": REOPEN_EVIDENCE,
    }, expected_version=v_rr2, idempotency_key="rr-res-002")

    assert _case_ver_state(_case_rec("complaint_rate", rr_id, t0)) == ("3", "resolved")
    fcr_0 = _case_rec("first_contact_resolution_rate", rr_id, t0)
    assert _case_ver_state(fcr_0) == ("3", "resolved") and fcr_0["outcome"] == "first_contact_resolved"

    assert _case_ver_state(_case_rec("complaint_rate", rr_id, t5)) == ("4", "reopened")
    fcr_5 = _case_rec("first_contact_resolution_rate", rr_id, t5)
    assert _case_ver_state(fcr_5) == ("4", "reopened") and fcr_5["outcome"] == "reopened"

    assert _case_ver_state(_case_rec("complaint_rate", rr_id, t10)) == ("6", "resolved")
    fcr_10 = _case_rec("first_contact_resolution_rate", rr_id, t10)
    assert _case_ver_state(fcr_10) == ("6", "resolved") and fcr_10["outcome"] == "reopened"

    # Reorder invariance check before destructive unknown-guard probes
    before_reorder = (
        _case_rec("complaint_rate", case_id, t0),
        _case_rec("complaint_rate", case_id, t5),
        _case_rec("complaint_rate", case_id, t10),
        _case_rec("complaint_rate", spec_id, t0),
        _case_rec("complaint_rate", gen_id, t5),
        _case_rec("first_contact_resolution_rate", rr_id, t5),
    )
    _reverse_m13_state(env.repo)
    after_reorder = (
        _case_rec("complaint_rate", case_id, t0),
        _case_rec("complaint_rate", case_id, t5),
        _case_rec("complaint_rate", case_id, t10),
        _case_rec("complaint_rate", spec_id, t0),
        _case_rec("complaint_rate", gen_id, t5),
        _case_rec("first_contact_resolution_rate", rr_id, t5),
    )
    assert after_reorder == before_reorder

    # 5. Unverifiable state MUST return None (never guess new/assigned/waiting_internal)
    saved = deepcopy(env.repo.snapshot())

    # 5a. Delete escalate_service_case idempotency receipt on specialist case
    st_no_esc = deepcopy(saved)
    st_no_esc.idempotency = {
        k: v for k, v in st_no_esc.idempotency.items()
        if not (v.operation == "escalate_service_case" and v.response_value.get("id") == spec_id)
    }
    env.repo.replace_for_test(st_no_esc)
    assert _case_ver_state(_case_rec("complaint_rate", spec_id, t0)) == ("2", None)
    assert _case_ver_state(_case_rec("complaint_rate", spec_id, t5)) == ("3", "assigned")

    # 5b. Delete BOTH update_annual_review idempotency receipts AND annual_review.history
    st_no_rev = deepcopy(saved)
    st_no_rev.idempotency = {
        k: v for k, v in st_no_rev.idempotency.items()
        if not (v.operation == "update_annual_review" and v.response_value.get("case_id") == case_id)
    }
    st_no_rev.cases[(env.TENANT, case_id)].annual_review.history = []
    env.repo.replace_for_test(st_no_rev)
    assert _case_ver_state(_case_rec("complaint_rate", case_id, t5))[1] is None
    assert _case_ver_state(_case_rec("complaint_rate", case_id, t10))[1] is None

    # 5c. Unaccounted version gap: read-only audit sees v3 at NOW when only v1 is accounted for
    st_gap = deepcopy(saved)
    clock.value = NOW
    gap_id = create_case(s, agent, "gap-open-001", category="contract").data["id"]
    gap_case = s.repository.snapshot().cases[(env.TENANT, gap_id)]
    gap_case.version = 4
    gap_case.updated_at = t10
    st_gap.cases[(env.TENANT, gap_id)] = gap_case
    st_gap.audit_events.append(AuditEvent(
        id=str(uuid4()), tenant_id=env.TENANT, actor_id=SUPERVISOR, purpose="operations",
        action="m13.get_service_case", aggregate_type="service_case", aggregate_id=gap_id,
        aggregate_version=3, correlation_id=str(uuid4()), result="succeeded", reason_code=None,
        recorded_at=t0,
    ))
    env.repo.replace_for_test(st_gap)
    assert _case_ver_state(_case_rec("complaint_rate", gap_id, t0)) == ("3", None)

    # 6. Duplicate receive_annual_review_due relay after schedule must not leak future version into NOW
    from tests.modules.service_cases.test_ux5_annual_review import receive
    dup_env = _make_m13_annual_env()
    dup_t0 = dup_env.NOW
    dup_svc, dup_sup = dup_env.analytics, dup_env.sup

    def _dup_ver_state(at_dt):
        recs = dup_svc.records(dup_sup, "complaint_rate", d23, d24, "module_data", at_dt.isoformat(), None, 0, 100)["records"]
        rec = next(r for r in recs if r["id"] == dup_env.case_id)
        return _case_ver_state(rec)

    assert _dup_ver_state(dup_t0) == ("2", "assigned")
    dup_env.clock.advance(300)
    assert change(dup_env.s, dup_env.agent, dup_env.case_id, 2, "scheduled", appointment_at=dup_env.wire_time(dup_t0 + timedelta(hours=1))).data["version"] == 3
    dup_env.clock.advance(300)
    dup_resp = receive(dup_env.s, dup_env.caller, dup_env.body, "dup-relay-after-schedule")
    assert dup_resp.status == 200 and dup_resp.data["version"] == 3
    dup_env.clock.advance(300)
    assert change(dup_env.s, dup_env.agent, dup_env.case_id, 3, "rescheduled", appointment_at=dup_env.wire_time(dup_t0 + timedelta(hours=2)), reason="later").data["version"] == 4
    assert _dup_ver_state(dup_t0) == ("2", "assigned")
    assert _dup_ver_state(dup_t0.astimezone(TAIPEI)) == ("2", "assigned")


def test_g12c_obligation_correction_bidirectional_tamper_corrupt_and_isolation():
    """PR #632 R9-1: bidirectional M13 correction checks, digest tamper, corrupt shapes, and tenant/case isolation."""
    from copy import deepcopy
    from modules.service_cases.domain import IdempotencyReceipt, InboxReceipt, canonical_hash
    from tests.modules.service_cases.conftest import OTHER_TENANT
    from tests.modules.service_cases.test_ux5_annual_review import event, receive, register

    d22, d23, d24, d26, d27 = "2026-11-22", "2026-11-23", "2026-11-24", "2026-11-26", "2026-11-27"

    def _query(svc, sup, start: str, end: str, as_of: str):
        recs = svc.records(sup, "obligation_completion_rate", start, end, "module_data", as_of, None, 0, 100)
        view_m = index(svc.view(sup, start, end, "module_data", as_of))["obligation_completion_rate"]
        if not recs["gaps"]:
            assert view_m["observations"] == recs["total"]
            assert view_m["denominator"] == str(recs["total"])
        else:
            assert view_m["state"] == "unavailable"
            assert view_m["denominator"] is None
        return recs, view_m

    # 1. Exact Codex2 minimal repro: emptied corrections list while inbox/idempotency/audit remain
    e = _make_m13_annual_env()
    e.clock.advance(300)
    f = replace(e.fact, due_at=e.NOW, version=4, correction_reason="corrected")
    register(e.s, f)
    ev = event(f)
    resp = receive(e.s, e.caller, ev, "corrected-event", 4)
    assert resp.status == 200 and resp.data["version"] == 3
    as_of_dt = e.clock()
    as_of_utc = as_of_dt.isoformat()
    as_of_tpe = as_of_dt.astimezone(TAIPEI).isoformat()

    base22, base_v22 = _query(e.analytics, e.sup, d22, d23, as_of_utc)
    base23, base_v23 = _query(e.analytics, e.sup, d23, d24, as_of_utc)
    assert (base22["total"], base23["total"]) == (0, 1)
    assert base22["gaps"] == [] and base23["gaps"] == []
    assert base_v23["state"] == "complete" and base_v23["denominator"] == "1"
    assert _query(e.analytics, e.sup, d22, d23, as_of_tpe) == (base22, base_v22)
    assert _query(e.analytics, e.sup, d23, d24, as_of_tpe) == (base23, base_v23)

    valid_state = deepcopy(e.repo.snapshot())

    # Empty corrections only
    st_empty = deepcopy(valid_state)
    st_empty.cases[(e.TENANT, e.case_id)].annual_review.corrections = []
    e.repo.replace_for_test(st_empty)
    for as_of in (as_of_utc, as_of_tpe):
        for a, b in ((d22, d23), (d23, d24)):
            rec_g, view_g = _query(e.analytics, e.sup, a, b, as_of)
            assert rec_g["gaps"] and rec_g["total"] == 0
            assert view_g["state"] == "unavailable" and view_g["denominator"] is None
    unrel_rec, unrel_view = _query(e.analytics, e.sup, d26, d27, as_of_utc)
    assert unrel_rec["gaps"] == [] and unrel_rec["total"] == 0 and unrel_view["denominator"] == "0"

    # Also fail closed if idempotency is deleted while inbox remains corrected
    st_inbox_only = deepcopy(valid_state)
    st_inbox_only.cases[(e.TENANT, e.case_id)].annual_review.corrections = []
    st_inbox_only.idempotency = {}
    e.repo.replace_for_test(st_inbox_only)
    for a, b in ((d22, d23), (d23, d24)):
        rec_g, view_g = _query(e.analytics, e.sup, a, b, as_of_utc)
        assert rec_g["gaps"] and rec_g["total"] == 0
        assert view_g["state"] == "unavailable" and view_g["denominator"] is None

    # 2. Tampered due_at in corrections back to e.fact.due_at while event/inbox/idempotency stay
    st_tamper = deepcopy(valid_state)
    st_tamper.cases[(e.TENANT, e.case_id)].annual_review.corrections = [
        (ev["event_id"], replace(f, due_at=e.fact.due_at)),
    ]
    e.repo.replace_for_test(st_tamper)
    for a, b in ((d22, d23), (d23, d24)):
        rec_t, view_t = _query(e.analytics, e.sup, a, b, as_of_utc)
        assert rec_t["gaps"] and rec_t["total"] == 0
        assert view_t["state"] == "unavailable" and view_t["denominator"] is None

    # 3. Corrupt structures MUST NOT raise AttributeError / TypeError / ValueError
    for mutator in (
        lambda st: setattr(st.cases[(e.TENANT, e.case_id)].annual_review, "corrections", [(ev["event_id"], {})]),
        lambda st: setattr(st.cases[(e.TENANT, e.case_id)].annual_review, "corrections", "bad"),
        lambda st: setattr(st.cases[(e.TENANT, e.case_id)].annual_review, "corrections", None),
        lambda st: setattr(st.cases[(e.TENANT, e.case_id)].annual_review, "corrections", [None]),
        lambda st: setattr(st.cases[(e.TENANT, e.case_id)], "annual_review", {}),
    ):
        st_bad = deepcopy(valid_state)
        mutator(st_bad)
        e.repo.replace_for_test(st_bad)
        for a, b in ((d22, d23), (d23, d24)):
            rec_b, view_b = _query(e.analytics, e.sup, a, b, as_of_utc)
            assert rec_b["gaps"] and rec_b["total"] == 0
            assert view_b["state"] == "unavailable" and view_b["denominator"] is None

    # 4. Legitimate existing / replay / equivalent timezone MUST NOT falsely fail
    e.repo.replace_for_test(valid_state)
    assert receive(e.s, e.caller, e.body, "replay-orig", 3).status == 200
    assert receive(e.s, e.caller, ev, "replay-corr", 4).status == 200
    existing_ev = event(f)
    assert receive(e.s, e.caller, existing_ev, "existing-v4", 4).status == 200
    assert e.repo.snapshot().inbox[(e.TENANT, "M13", "M02", existing_ev["event_id"])].result_code == "existing"

    r22_ok, v22_ok = _query(e.analytics, e.sup, d22, d23, as_of_utc)
    r23_ok, v23_ok = _query(e.analytics, e.sup, d23, d24, as_of_utc)
    assert (r22_ok["total"], r23_ok["total"]) == (0, 1)
    assert r22_ok["gaps"] == [] and r23_ok["gaps"] == []
    assert v22_ok["denominator"] == "0" and v23_ok["denominator"] == "1"

    # Reordering invariance
    _reverse_m13_state(e.repo)
    assert _query(e.analytics, e.sup, d22, d23, as_of_utc) == (r22_ok, v22_ok)
    assert _query(e.analytics, e.sup, d23, d24, as_of_utc) == (r23_ok, v23_ok)

    # Equivalent timezone (Taipei +08:00 formatted due_at on receive) before and after correction
    et = _make_m13_annual_env()
    t0_et = et.NOW
    assert _query(et.analytics, et.sup, d22, d23, t0_et.isoformat())[0]["total"] == 1
    assert _query(et.analytics, et.sup, d22, d23, t0_et.astimezone(TAIPEI).isoformat())[0]["total"] == 1
    et.clock.advance(300)
    t5_et = et.clock()
    ft = replace(et.fact, due_at=et.NOW, version=4, correction_reason="tpe-tz")
    register(et.s, ft)
    ev_tpe = {
        "contract_id": ft.contract_id,
        "obligation_id": ft.obligation_id,
        "cycle_id": ft.cycle_id,
        "due_at": ft.due_at.astimezone(TAIPEI).isoformat(),
        "event_id": str(uuid4()),
    }
    assert receive(et.s, et.caller, ev_tpe, "corrected-tpe", 4).status == 200
    for as_of in (t0_et.isoformat(), t0_et.astimezone(TAIPEI).isoformat()):
        a22, _ = _query(et.analytics, et.sup, d22, d23, as_of)
        a23, _ = _query(et.analytics, et.sup, d23, d24, as_of)
        assert (a22["total"], a23["total"]) == (1, 0) and a22["gaps"] == [] and a23["gaps"] == []
    for as_of in (t5_et.isoformat(), t5_et.astimezone(TAIPEI).isoformat()):
        b22, _ = _query(et.analytics, et.sup, d22, d23, as_of)
        b23, _ = _query(et.analytics, et.sup, d23, d24, as_of)
        assert (b22["total"], b23["total"]) == (0, 1) and b22["gaps"] == [] and b23["gaps"] == []

    # 5a. Same-tenant other case sharing obligation_id (different cycle_id): isolated in valid & tampered states
    es = _make_m13_annual_env()
    f2_orig = replace(es.fact, cycle_id=str(uuid4()), due_at=es.NOW - timedelta(days=2), version=3)
    register(es.s, f2_orig)
    case2_id = receive(es.s, es.caller, event(f2_orig), "cycle2-open", 3).data["case_id"]
    es.clock.advance(300)
    f2_corr = replace(f2_orig, due_at=es.NOW, version=4, correction_reason="cycle2-corrected")
    register(es.s, f2_corr)
    ev2_corr = event(f2_corr)
    assert receive(es.s, es.caller, ev2_corr, "cycle2-corr", 4).status == 200
    es_as_of = es.clock().isoformat()
    c1_rec, c1_view = _query(es.analytics, es.sup, d22, d23, es_as_of)
    assert c1_rec["gaps"] == [] and c1_rec["total"] == 1 and c1_rec["records"][0]["id"] == es.case_id
    assert c1_view["state"] == "complete" and c1_view["denominator"] == "1"

    # Emptying case 2's corrections fails case 2 closed (11/23 unavailable) and conservatively guards 11/22
    # because the unrecorded correction on case 2 applied at 11/23 could have moved its due_at into 11/22,
    # while unrelated 11/26..11/27 remains unaffected. Also prove case 1 itself passes bidirectional check.
    from modules.analytics.module_facts import _inspect_annual_review_corrections
    st_c2_empty = deepcopy(es.repo.snapshot())
    st_c2_empty.cases[(es.TENANT, case2_id)].annual_review.corrections = []
    es.repo.replace_for_test(st_c2_empty)
    assert _inspect_annual_review_corrections(st_c2_empty, es.TENANT, st_c2_empty.cases[(es.TENANT, es.case_id)]) == ([], False, None)
    assert _inspect_annual_review_corrections(st_c2_empty, es.TENANT, st_c2_empty.cases[(es.TENANT, case2_id)])[0] is None
    c2_rec_after, c2_view_after = _query(es.analytics, es.sup, d23, d24, es_as_of)
    assert c2_rec_after["gaps"] and c2_rec_after["total"] == 0 and c2_view_after["state"] == "unavailable"
    c1_rec_after, c1_view_after = _query(es.analytics, es.sup, d22, d23, es_as_of)
    assert c1_rec_after["gaps"] and c1_view_after["state"] == "unavailable"
    c_unrel_after, c_unrel_view_after = _query(es.analytics, es.sup, d26, d27, es_as_of)
    assert c_unrel_after["gaps"] == [] and c_unrel_after["total"] == 0 and c_unrel_view_after["denominator"] == "0"

    # 5b. Cross-tenant isolation: OTHER_TENANT corrected inbox + idempotency sharing obligation_id/case_id
    st_other_tenant = deepcopy(valid_state)
    fake_ev_id = str(uuid4())
    fake_req = {
        "contract_id": e.fact.contract_id,
        "obligation_id": e.fact.obligation_id,
        "cycle_id": e.fact.cycle_id,
        "due_at": e.wire_time(e.NOW - timedelta(days=2)),
        "event_id": fake_ev_id,
        "source_version": 5,
    }
    fake_digest = canonical_hash(fake_req)
    st_other_tenant.inbox[(OTHER_TENANT, "M13", "M02", fake_ev_id)] = InboxReceipt(
        OTHER_TENANT, "M13", "M02", fake_ev_id, "contract.annual_review_due",
        fake_digest, e.fact.obligation_id, 5, "applied", "corrected", as_of_dt,
    )
    st_other_tenant.idempotency[(OTHER_TENANT, str(uuid4()), "receive_annual_review_due", "other-t-corr")] = IdempotencyReceipt(
        OTHER_TENANT, str(uuid4()), "receive_annual_review_due", "other-t-corr",
        fake_digest, 200,
        {
            "case_id": e.case_id, "event_id": fake_ev_id,
            "obligation_id": e.fact.obligation_id, "cycle_id": e.fact.cycle_id,
            "source_version": 5, "initial_due_at": e.wire_time(e.fact.due_at), "version": 5,
        },
        None, as_of_dt,
    )
    e.repo.replace_for_test(st_other_tenant)
    assert _query(e.analytics, e.sup, d22, d23, as_of_utc) == (base22, base_v22)
    assert _query(e.analytics, e.sup, d23, d24, as_of_utc) == (base23, base_v23)


def test_g12b_fcr_reopen_history_fallback_fail_closed_reorder_and_tenant_isolation():
    """PR #632 R9-2: FCR preserves reopened across missing SLA reopened event, fails closed on missing history, reorder/tenant isolated."""
    from copy import deepcopy
    from modules.service_cases.domain import AuditEvent, IdempotencyReceipt, SlaEvent
    from tests.modules.service_cases.conftest import (
        NOTICE_EVIDENCE,
        OTHER_TENANT,
        REOPEN_EVIDENCE,
        create_case,
        log_outbound_notice,
    )

    env = _make_m13_annual_env()
    s, agent, svc, sup, clock, NOW = env.s, env.agent, env.analytics, env.sup, env.clock, env.NOW
    d23, d24 = "2026-11-23", "2026-11-24"
    t0 = NOW
    t5 = NOW + timedelta(seconds=300)
    t10 = NOW + timedelta(seconds=600)

    rr_id = create_case(s, agent, "rr-fcr-001", category="contract").data["id"]
    v_rr = log_outbound_notice(env.m13, agent, rr_id, 1, "rr-fcr-first")
    s.resolve_service_case(agent, rr_id, {
        "resolution_code": "fixed", "resolution_summary": "首次解決",
        "customer_notice_evidence_id": NOTICE_EVIDENCE,
    }, expected_version=v_rr, idempotency_key="rr-fcr-res-001")
    clock.advance(300)
    s.reopen_service_case(agent, rr_id, {"reason_code": "same_problem"}, expected_version=3, idempotency_key="rr-fcr-reopen-001")
    clock.advance(300)
    v_rr2 = log_outbound_notice(env.m13, agent, rr_id, 4, "rr-fcr-second", asset=REOPEN_EVIDENCE)
    s.resolve_service_case(agent, rr_id, {
        "resolution_code": "fixed", "resolution_summary": "再次解決",
        "customer_notice_evidence_id": REOPEN_EVIDENCE,
    }, expected_version=v_rr2, idempotency_key="rr-fcr-res-002")

    def _fcr(at_dt):
        recs = svc.records(sup, "first_contact_resolution_rate", d23, d24, "module_data", at_dt.isoformat(), None, 0, 100)
        view_m = index(svc.view(sup, d23, d24, "module_data", at_dt.isoformat()))["first_contact_resolution_rate"]
        return recs, view_m

    def _rr_outcome(recs):
        return next(r for r in recs["records"] if r["id"] == rr_id)["outcome"]

    full_snapshot = deepcopy(env.repo.snapshot())

    # Full history baseline
    for at_dt, exp_out, exp_num in (
        (t0, "first_contact_resolved", "1"),
        (t5, "reopened", "0"),
        (t10, "reopened", "0"),
    ):
        recs, view_m = _fcr(at_dt)
        assert recs["gaps"] == [] and _rr_outcome(recs) == exp_out
        assert (view_m["state"], view_m["numerator"], view_m["denominator"]) == ("complete", exp_num, "1")

    # 1. Exact Codex2 repro: delete ONLY action == "reopened" sla_events for rr_id
    st_no_sla = deepcopy(full_snapshot)
    st_no_sla.sla_events = {
        k: v for k, v in st_no_sla.sla_events.items()
        if not (v.case_id == rr_id and v.action == "reopened")
    }
    env.repo.replace_for_test(st_no_sla)
    for at_dt, exp_out, exp_num in (
        (t0, "first_contact_resolved", "1"),
        (t5, "reopened", "0"),
        (t10, "reopened", "0"),
    ):
        for tz_dt in (at_dt, at_dt.astimezone(TAIPEI)):
            recs, view_m = _fcr(tz_dt)
            assert recs["gaps"] == [] and _rr_outcome(recs) == exp_out
            assert (view_m["state"], view_m["numerator"], view_m["denominator"]) == ("complete", exp_num, "1")

    # Reorder invariance on both missing-SLA snapshot and full snapshot
    before_no_sla = tuple(_fcr(at_dt) for at_dt in (t0, t5, t10))
    _reverse_m13_state(env.repo)
    assert tuple(_fcr(at_dt) for at_dt in (t0, t5, t10)) == before_no_sla

    env.repo.replace_for_test(full_snapshot)
    before_full = tuple(_fcr(at_dt) for at_dt in (t0, t5, t10))
    _reverse_m13_state(env.repo)
    assert tuple(_fcr(at_dt) for at_dt in (t0, t5, t10)) == before_full

    # 2a. Audit-only reopen recovery (delete SLA reopened + idempotency reopen)
    st_audit_only = deepcopy(full_snapshot)
    st_audit_only.sla_events = {
        k: v for k, v in st_audit_only.sla_events.items()
        if not (v.case_id == rr_id and v.action == "reopened")
    }
    st_audit_only.idempotency = {
        k: v for k, v in st_audit_only.idempotency.items()
        if not (v.operation == "reopen_service_case" and v.response_value.get("id") == rr_id)
    }
    env.repo.replace_for_test(st_audit_only)
    for at_dt, exp_out, exp_num in (
        (t0, "first_contact_resolved", "1"),
        (t5, "reopened", "0"),
        (t10, "reopened", "0"),
    ):
        recs, view_m = _fcr(at_dt)
        assert recs["gaps"] == [] and _rr_outcome(recs) == exp_out
        assert (view_m["state"], view_m["numerator"], view_m["denominator"]) == ("complete", exp_num, "1")

    # 2b. Receipt-only reopen recovery (delete SLA reopened + audit reopen)
    st_receipt_only = deepcopy(full_snapshot)
    st_receipt_only.sla_events = {
        k: v for k, v in st_receipt_only.sla_events.items()
        if not (v.case_id == rr_id and v.action == "reopened")
    }
    st_receipt_only.audit_events = [
        ev for ev in st_receipt_only.audit_events
        if not (ev.aggregate_id == rr_id and ev.action in {"m13.reopen_service_case", "reopen_service_case"})
    ]
    env.repo.replace_for_test(st_receipt_only)
    for at_dt, exp_out, exp_num in (
        (t0, "first_contact_resolved", "1"),
        (t5, "reopened", "0"),
        (t10, "reopened", "0"),
    ):
        recs, view_m = _fcr(at_dt)
        assert recs["gaps"] == [] and _rr_outcome(recs) == exp_out
        assert (view_m["state"], view_m["numerator"], view_m["denominator"]) == ("complete", exp_num, "1")

    # 3. Insufficient reopen history (delete SLA reopened + audit reopen + idempotency reopen) -> fail closed
    st_no_reopen_proof = deepcopy(full_snapshot)
    st_no_reopen_proof.sla_events = {
        k: v for k, v in st_no_reopen_proof.sla_events.items()
        if not (v.case_id == rr_id and v.action == "reopened")
    }
    st_no_reopen_proof.audit_events = [
        ev for ev in st_no_reopen_proof.audit_events
        if not (ev.aggregate_id == rr_id and ev.action in {"m13.reopen_service_case", "reopen_service_case"})
    ]
    st_no_reopen_proof.idempotency = {
        k: v for k, v in st_no_reopen_proof.idempotency.items()
        if not (v.operation == "reopen_service_case" and v.response_value.get("id") == rr_id)
    }
    env.repo.replace_for_test(st_no_reopen_proof)
    for at_dt in (t0, t5):
        recs, view_m = _fcr(at_dt)
        assert recs["gaps"] and recs["total"] == 0
        assert view_m["state"] == "unavailable" and view_m["numerator"] is None and view_m["denominator"] is None
    recs_10, view_10 = _fcr(t10)
    assert recs_10["gaps"] == [] and _rr_outcome(recs_10) == "reopened"
    assert (view_10["state"], view_10["numerator"], view_10["denominator"]) == ("complete", "0", "1")

    # 3b. Also drop 1st resolution (leaving only 1 resolution + round_id != None) -> MUST fail closed with gap
    st_single_res = deepcopy(st_no_reopen_proof)
    st_single_res.case_resolutions = {
        k: v for k, v in st_single_res.case_resolutions.items()
        if not (v.case_id == rr_id and v.resolved_at == t0)
    }
    st_single_res.sla_events = {
        k: v for k, v in st_single_res.sla_events.items()
        if not (v.case_id == rr_id and v.action in {"met", "breached"} and v.occurred_at == t0)
    }
    st_single_res.outbox = {
        k: v for k, v in st_single_res.outbox.items()
        if not (v.aggregate_id == rr_id and v.event_type == "support.case_resolved" and v.aggregate_version == 3)
    }
    st_single_res.audit_events = [
        ev for ev in st_single_res.audit_events
        if not (ev.aggregate_id == rr_id and ev.action == "m13.resolve_service_case" and ev.aggregate_version == 3)
    ]
    st_single_res.idempotency = {
        k: v for k, v in st_single_res.idempotency.items()
        if not (v.operation == "resolve_service_case" and v.response_value.get("id") == rr_id and v.response_value.get("version") == 3)
    }
    env.repo.replace_for_test(st_single_res)
    recs_sr_round, view_sr_round = _fcr(t10)
    # With post-reopen round_id interaction still present, case remains reopened (never first_contact_resolved)
    assert recs_sr_round["gaps"] == [] and _rr_outcome(recs_sr_round) == "reopened"
    assert (view_sr_round["state"], view_sr_round["numerator"], view_sr_round["denominator"]) == ("complete", "0", "1")

    # Dropping post-reopen round_id artifacts too leaves only 1 resolution + round_id != None -> MUST fail closed with gap
    st_single_res_no_round = deepcopy(st_single_res)
    st_single_res_no_round.interactions = {
        k: v for k, v in st_single_res_no_round.interactions.items()
        if not (v.case_id == rr_id and v.round_id)
    }
    st_single_res_no_round.response_dispatches = {
        k: v for k, v in st_single_res_no_round.response_dispatches.items()
        if not (v.case_id == rr_id and v.round_id)
    }
    env.repo.replace_for_test(st_single_res_no_round)
    recs_sr, view_sr = _fcr(t10)
    assert recs_sr["gaps"] and recs_sr["total"] == 0
    assert view_sr["state"] == "unavailable" and view_sr["numerator"] is None and view_sr["denominator"] is None

    # 4. Cross-tenant isolation: clean first-contact-resolved case unaffected by OTHER_TENANT reopen artifacts
    env_clean = _make_m13_annual_env()
    env_clean.clock.value = NOW
    clean_id = create_case(env_clean.s, env_clean.agent, "clean-fcr-001", category="contract").data["id"]
    v_clean = log_outbound_notice(env_clean.m13, env_clean.agent, clean_id, 1, "clean-fcr-notice")
    env_clean.s.resolve_service_case(env_clean.agent, clean_id, {
        "resolution_code": "fixed", "resolution_summary": "一次解決",
        "customer_notice_evidence_id": NOTICE_EVIDENCE,
    }, expected_version=v_clean, idempotency_key="clean-fcr-res-001")
    st_x = deepcopy(env_clean.repo.snapshot())
    x_sla_id = str(uuid4())
    st_x.sla_events[(OTHER_TENANT, x_sla_id)] = SlaEvent(
        id=x_sla_id, tenant_id=OTHER_TENANT, case_id=clean_id, action="reopened",
        occurred_at=t0, actor_id=str(uuid4()), reason_code="other_tenant_reopen",
    )
    st_x.audit_events.append(AuditEvent(
        id=str(uuid4()), tenant_id=OTHER_TENANT, actor_id=str(uuid4()), purpose="operations",
        action="m13.reopen_service_case", aggregate_type="service_case", aggregate_id=clean_id,
        aggregate_version=4, correlation_id=str(uuid4()), result="succeeded", reason_code=None, recorded_at=t0,
    ))
    other_actor = str(uuid4())
    st_x.idempotency[(OTHER_TENANT, other_actor, "reopen_service_case", "other-reopen-key")] = IdempotencyReceipt(
        OTHER_TENANT, other_actor, "reopen_service_case", "other-reopen-key",
        "0" * 64, 200,
        {"id": clean_id, "tenant_id": OTHER_TENANT, "version": 4, "state": "reopened", "updated_at": env_clean.wire_time(t0)},
        None, t0,
    )
    env_clean.repo.replace_for_test(st_x)
    env_clean.clock.value = t10
    c_recs = env_clean.analytics.records(env_clean.sup, "first_contact_resolution_rate", d23, d24, "module_data", t10.isoformat(), None, 0, 100)
    c_view = index(env_clean.analytics.view(env_clean.sup, d23, d24, "module_data", t10.isoformat()))["first_contact_resolution_rate"]
    assert c_recs["gaps"] == [] and c_recs["total"] == 1
    assert next(r for r in c_recs["records"] if r["id"] == clean_id)["outcome"] == "first_contact_resolved"
    assert (c_view["state"], c_view["numerator"], c_view["denominator"]) == ("complete", "1", "1")


def test_g12b_fcr_multi_round_reopen_alignment_and_missing_initial_resolution():
    """PR #632 R10-1: Align multi-round FCR reopen/resolutions and fail closed when initial resolution is missing."""
    from copy import deepcopy
    from modules.service_cases.domain import AuditEvent, IdempotencyReceipt, SlaEvent
    from tests.modules.service_cases.conftest import (
        NOTICE_EVIDENCE,
        OTHER_TENANT,
        REOPEN_EVIDENCE,
        create_case,
        log_outbound_notice,
    )

    env = _make_m13_annual_env()
    s, agent, svc, sup, clock, NOW = env.s, env.agent, env.analytics, env.sup, env.clock, env.NOW
    d23, d24, d26, d27 = "2026-11-23", "2026-11-24", "2026-11-26", "2026-11-27"
    t0 = NOW
    t5 = NOW + timedelta(seconds=300)
    t10 = NOW + timedelta(seconds=600)
    t15 = NOW + timedelta(seconds=900)

    # Round 1: open -> notice -> resolve #1 at t0 (v3) -> reopen #1 at t5 (v4)
    rr_id = create_case(s, agent, "rr-r10-fcr-001", category="contract").data["id"]
    v_rr = log_outbound_notice(env.m13, agent, rr_id, 1, "rr-r10-first")
    assert s.resolve_service_case(agent, rr_id, {
        "resolution_code": "fixed", "resolution_summary": "首次解決",
        "customer_notice_evidence_id": NOTICE_EVIDENCE,
    }, expected_version=v_rr, idempotency_key="rr-r10-res-001").status == 200
    clock.advance(300)
    assert s.reopen_service_case(
        agent, rr_id, {"reason_code": "same_problem"}, expected_version=3, idempotency_key="rr-r10-reopen-001",
    ).status == 200
    two_round_snapshot = deepcopy(env.repo.snapshot())

    # Round 2: notice -> resolve #2 at t10 (v6) -> reopen #2 at t15 (v7)
    clock.advance(300)
    v_rr2 = log_outbound_notice(env.m13, agent, rr_id, 4, "rr-r10-second", asset=REOPEN_EVIDENCE)
    assert s.resolve_service_case(agent, rr_id, {
        "resolution_code": "fixed", "resolution_summary": "再次解決",
        "customer_notice_evidence_id": REOPEN_EVIDENCE,
    }, expected_version=v_rr2, idempotency_key="rr-r10-res-002").status == 200
    clock.advance(300)
    r2_reopen = s.reopen_service_case(
        agent, rr_id, {"reason_code": "same_problem"}, expected_version=6, idempotency_key="rr-r10-reopen-002",
    )
    assert r2_reopen.status == 200 and r2_reopen.data["version"] == 7
    three_round_snapshot = deepcopy(env.repo.snapshot())

    def _fcr(at_dt, start=d23, end=d24):
        recs = svc.records(sup, "first_contact_resolution_rate", start, end, "module_data", at_dt.isoformat(), None, 0, 100)
        view_m = index(svc.view(sup, start, end, "module_data", at_dt.isoformat()))["first_contact_resolution_rate"]
        return recs, view_m

    def _rr_outcome(recs):
        return next(r for r in recs["records"] if r["id"] == rr_id)["outcome"]

    # Full 3-round baseline (UTC & Taipei + reorder invariance)
    for at_dt, exp_out, exp_num in (
        (t0, "first_contact_resolved", "1"),
        (t5, "reopened", "0"),
        (t10, "reopened", "0"),
        (t15, "reopened", "0"),
    ):
        for tz_dt in (at_dt, at_dt.astimezone(TAIPEI)):
            recs, view_m = _fcr(tz_dt)
            assert recs["gaps"] == [] and _rr_outcome(recs) == exp_out
            assert (view_m["state"], view_m["numerator"], view_m["denominator"]) == ("complete", exp_num, "1")
    before_full = tuple(_fcr(dt) for dt in (t0, t5, t10, t15))
    _reverse_m13_state(env.repo)
    assert tuple(_fcr(dt) for dt in (t0, t5, t10, t15)) == before_full

    # Finding 1A: delete ONLY t5 reopen's SLA, audit, and idempotency; keep t15 reopen intact.
    st_no_t5_reopen = deepcopy(three_round_snapshot)
    st_no_t5_reopen.sla_events = {
        k: v for k, v in st_no_t5_reopen.sla_events.items()
        if not (v.case_id == rr_id and v.action == "reopened" and v.occurred_at == t5)
    }
    st_no_t5_reopen.audit_events = [
        ev for ev in st_no_t5_reopen.audit_events
        if not (ev.aggregate_id == rr_id and ev.action in {"m13.reopen_service_case", "reopen_service_case"} and ev.aggregate_version == 4)
    ]
    st_no_t5_reopen.idempotency = {
        k: v for k, v in st_no_t5_reopen.idempotency.items()
        if not (v.operation == "reopen_service_case" and v.response_value.get("id") == rr_id and v.response_value.get("version") == 4)
    }
    env.repo.replace_for_test(st_no_t5_reopen)
    for at_dt in (t0, t5):
        for tz_dt in (at_dt, at_dt.astimezone(TAIPEI)):
            recs, view_m = _fcr(tz_dt)
            assert recs["gaps"] and recs["total"] == 0, (at_dt, recs, view_m)
            assert view_m["state"] == "unavailable" and view_m["numerator"] is None and view_m["denominator"] is None
    for at_dt in (t10, t15):
        recs, view_m = _fcr(at_dt)
        assert recs["gaps"] == [] and _rr_outcome(recs) == "reopened"
        assert (view_m["state"], view_m["numerator"], view_m["denominator"]) == ("complete", "0", "1")
    before_gap = tuple(_fcr(dt) for dt in (t0, t5, t10, t15))
    _reverse_m13_state(env.repo)
    assert tuple(_fcr(dt) for dt in (t0, t5, t10, t15)) == before_gap

    # Positive multi-round check: delete BOTH t5 and t15 SLA reopened events (keep audit & idempotency)
    st_no_sla_both = deepcopy(three_round_snapshot)
    st_no_sla_both.sla_events = {
        k: v for k, v in st_no_sla_both.sla_events.items()
        if not (v.case_id == rr_id and v.action == "reopened")
    }
    env.repo.replace_for_test(st_no_sla_both)
    for at_dt, exp_out, exp_num in (
        (t0, "first_contact_resolved", "1"),
        (t5, "reopened", "0"),
        (t10, "reopened", "0"),
        (t15, "reopened", "0"),
    ):
        recs, view_m = _fcr(at_dt)
        assert recs["gaps"] == [] and _rr_outcome(recs) == exp_out
        assert (view_m["state"], view_m["numerator"], view_m["denominator"]) == ("complete", exp_num, "1")

    # Finding 1B: delete ONLY t0's 5 resolution records while keeping reopen(s) intact
    def _drop_t0_resolutions(snap):
        st = deepcopy(snap)
        st.case_resolutions = {
            k: v for k, v in st.case_resolutions.items()
            if not (v.case_id == rr_id and v.resolved_at == t0)
        }
        st.sla_events = {
            k: v for k, v in st.sla_events.items()
            if not (v.case_id == rr_id and v.action in {"met", "breached"} and v.occurred_at == t0)
        }
        st.outbox = {
            k: v for k, v in st.outbox.items()
            if not (v.aggregate_id == rr_id and v.event_type == "support.case_resolved" and v.aggregate_version == 3)
        }
        st.audit_events = [
            ev for ev in st.audit_events
            if not (ev.aggregate_id == rr_id and ev.action in {"m13.resolve_service_case", "resolve_service_case"} and ev.aggregate_version == 3)
        ]
        st.idempotency = {
            k: v for k, v in st.idempotency.items()
            if not (v.operation == "resolve_service_case" and v.response_value.get("id") == rr_id and v.response_value.get("version") == 3)
        }
        return st

    for snap in (two_round_snapshot, three_round_snapshot):
        env.repo.replace_for_test(_drop_t0_resolutions(snap))
        for at_dt in (t0, t5, t10):
            for tz_dt in (at_dt, at_dt.astimezone(TAIPEI)):
                recs, view_m = _fcr(tz_dt)
                assert recs["gaps"] and recs["total"] == 0, (at_dt, recs, view_m)
                assert view_m["state"] == "unavailable" and view_m["numerator"] is None and view_m["denominator"] is None
        unrel_rec, unrel_view = _fcr(t10, start=d26, end=d27)
        assert unrel_rec["gaps"] == [] and unrel_rec["total"] == 0 and unrel_view["denominator"] == "0"

    # Cross-tenant isolation: OTHER_TENANT multi-round/corrupt reopen/resolution records do not affect TENANT
    env_clean = _make_m13_annual_env()
    env_clean.clock.value = NOW
    clean_id = create_case(env_clean.s, env_clean.agent, "clean-r10-fcr-001", category="contract").data["id"]
    v_clean = log_outbound_notice(env_clean.m13, env_clean.agent, clean_id, 1, "clean-r10-notice")
    assert env_clean.s.resolve_service_case(env_clean.agent, clean_id, {
        "resolution_code": "fixed", "resolution_summary": "一次解決",
        "customer_notice_evidence_id": NOTICE_EVIDENCE,
    }, expected_version=v_clean, idempotency_key="clean-r10-res-001").status == 200
    st_x = deepcopy(env_clean.repo.snapshot())
    for off, ver in ((300, 4), (900, 7)):
        ts_x = t0 + timedelta(seconds=off)
        x_sla_id = str(uuid4())
        st_x.sla_events[(OTHER_TENANT, x_sla_id)] = SlaEvent(
            id=x_sla_id, tenant_id=OTHER_TENANT, case_id=clean_id, action="reopened",
            occurred_at=ts_x, actor_id=str(uuid4()), reason_code="other_tenant_reopen",
            round_id=x_sla_id,
        )
        st_x.audit_events.append(AuditEvent(
            id=str(uuid4()), tenant_id=OTHER_TENANT, actor_id=str(uuid4()), purpose="operations",
            action="m13.reopen_service_case", aggregate_type="service_case", aggregate_id=clean_id,
            aggregate_version=ver, correlation_id=str(uuid4()), result="succeeded", reason_code=None, recorded_at=ts_x,
        ))
        other_actor = str(uuid4())
        st_x.idempotency[(OTHER_TENANT, other_actor, "reopen_service_case", f"other-r10-{ver}")] = IdempotencyReceipt(
            OTHER_TENANT, other_actor, "reopen_service_case", f"other-r10-{ver}",
            "0" * 64, 200,
            {"id": clean_id, "tenant_id": OTHER_TENANT, "version": ver, "state": "reopened", "updated_at": env_clean.wire_time(ts_x)},
            None, ts_x,
        )
    env_clean.repo.replace_for_test(st_x)
    env_clean.clock.value = t15
    c_recs = env_clean.analytics.records(env_clean.sup, "first_contact_resolution_rate", d23, d24, "module_data", t15.isoformat(), None, 0, 100)
    c_view = index(env_clean.analytics.view(env_clean.sup, d23, d24, "module_data", t15.isoformat()))["first_contact_resolution_rate"]
    assert c_recs["gaps"] == [] and c_recs["total"] == 1
    assert next(r for r in c_recs["records"] if r["id"] == clean_id)["outcome"] == "first_contact_resolved"
    assert (c_view["state"], c_view["numerator"], c_view["denominator"]) == ("complete", "1", "1")


def test_g12c_obligation_correction_timeline_missing_review_and_fractional_seconds():
    """PR #632 R10-2,3,4: correction version-timeline cross-check, missing annual_review guard, and equivalent fractional RFC3339."""
    from copy import deepcopy
    from modules.service_cases.domain import AuditEvent, IdempotencyReceipt, InboxReceipt, canonical_hash
    from tests.modules.service_cases.conftest import OTHER_TENANT, create_case
    from tests.modules.service_cases.test_ux5_annual_review import change, event, receive, register

    d22, d23, d24, d26, d27 = "2026-11-22", "2026-11-23", "2026-11-24", "2026-11-26", "2026-11-27"

    def _query(svc, sup, start: str, end: str, as_of: str):
        recs = svc.records(sup, "obligation_completion_rate", start, end, "module_data", as_of, None, 0, 100)
        view_m = index(svc.view(sup, start, end, "module_data", as_of))["obligation_completion_rate"]
        if not recs["gaps"]:
            assert view_m["observations"] == recs["total"]
            assert view_m["denominator"] == str(recs["total"])
        else:
            assert view_m["state"] == "unavailable"
            assert view_m["denominator"] is None
        return recs, view_m

    # --- Finding 2: tampered correction inbox.applied_at earlier than prior version ---
    env = _make_m13_annual_env()
    t0 = env.NOW
    t60 = t0 + timedelta(seconds=60)
    t120 = t0 + timedelta(seconds=120)
    t240 = t0 + timedelta(seconds=240)
    t300 = t0 + timedelta(seconds=300)
    t360 = t0 + timedelta(seconds=360)

    env.clock.advance(180)
    sched = change(env.s, env.agent, env.case_id, 2, "scheduled", appointment_at=env.wire_time(t0 + timedelta(hours=1)))
    assert sched.status == 200 and sched.data["version"] == 3

    env.clock.advance(120)  # t+300s
    f_v4 = replace(env.fact, due_at=t0, version=4, correction_reason="corrected")
    register(env.s, f_v4)
    ev_v4 = event(f_v4)
    resp_v4 = receive(env.s, env.caller, ev_v4, "r10-corr-v4", 4)
    assert resp_v4.status == 200 and resp_v4.data["version"] == 4
    base_state = deepcopy(env.repo.snapshot())

    # Baseline at t+120s: (1, 0), gaps=[]; at t+300s: (0, 1), gaps=[]
    for tz_dt in (t120, t120.astimezone(TAIPEI)):
        b22, bv22 = _query(env.analytics, env.sup, d22, d23, tz_dt.isoformat())
        b23, bv23 = _query(env.analytics, env.sup, d23, d24, tz_dt.isoformat())
        assert (b22["total"], b23["total"]) == (1, 0) and b22["gaps"] == [] and b23["gaps"] == []
        assert bv22["state"] == "complete" and bv22["denominator"] == "1"
    b22_300, _ = _query(env.analytics, env.sup, d22, d23, t300.isoformat())
    b23_300, _ = _query(env.analytics, env.sup, d23, d24, t300.isoformat())
    assert (b22_300["total"], b23_300["total"]) == (0, 1) and b22_300["gaps"] == [] and b23_300["gaps"] == []

    # Tamper ONLY correction inbox.applied_at -> t+60s (earlier than v3 schedule at t+180s)
    st_early_corr = deepcopy(base_state)
    ik = (env.TENANT, "M13", "M02", ev_v4["event_id"])
    st_early_corr.inbox[ik] = replace(st_early_corr.inbox[ik], applied_at=t60)
    env.repo.replace_for_test(st_early_corr)
    for at_dt in (t120, t300):
        for tz_dt in (at_dt, at_dt.astimezone(TAIPEI)):
            for a, b in ((d22, d23), (d23, d24)):
                rec_g, view_g = _query(env.analytics, env.sup, a, b, tz_dt.isoformat())
                assert rec_g["gaps"] and rec_g["total"] == 0, (at_dt, a, b, rec_g, view_g)
                assert view_g["state"] == "unavailable" and view_g["denominator"] is None
    unrel_r, unrel_v = _query(env.analytics, env.sup, d26, d27, t120.isoformat())
    assert unrel_r["gaps"] == [] and unrel_r["total"] == 0 and unrel_v["denominator"] == "0"

    # Also test when a later v5 reschedule runs at t+420s (v_corr=4 < case.version=5)
    t294 = t0 + timedelta(seconds=294)
    t295 = t0 + timedelta(seconds=295)
    t299 = t0 + timedelta(seconds=299)
    t299_us = t0 + timedelta(seconds=299, microseconds=999999)
    t420 = t0 + timedelta(seconds=420)

    env.repo.replace_for_test(deepcopy(base_state))
    env.clock.advance(120)  # t+420s
    resched = change(
        env.s, env.agent, env.case_id, 4, "rescheduled",
        appointment_at=env.wire_time(t0 + timedelta(hours=2)), reason="調整時段",
    )
    assert resched.status == 200 and resched.data["version"] == 5
    resched_state = deepcopy(env.repo.snapshot())

    # Unmodified resched_state baseline: t299 -> (1, 0), t300 -> (0, 1)
    for tz_dt in (t299, t299.astimezone(TAIPEI)):
        rb22, _ = _query(env.analytics, env.sup, d22, d23, tz_dt.isoformat())
        rb23, _ = _query(env.analytics, env.sup, d23, d24, tz_dt.isoformat())
        assert (rb22["total"], rb23["total"]) == (1, 0) and rb22["gaps"] == [] and rb23["gaps"] == []
    rb22_300, _ = _query(env.analytics, env.sup, d22, d23, t300.isoformat())
    rb23_300, _ = _query(env.analytics, env.sup, d23, d24, t300.isoformat())
    assert (rb22_300["total"], rb23_300["total"]) == (0, 1) and rb22_300["gaps"] == [] and rb23_300["gaps"] == []

    # Hard violations (t60 < v3 +180s, t360 > audit +300s) fail closed across all cutoffs
    for bad_ts in (t60, t360):
        st_bad_ts = deepcopy(resched_state)
        st_bad_ts.inbox[ik] = replace(st_bad_ts.inbox[ik], applied_at=bad_ts)
        env.repo.replace_for_test(st_bad_ts)
        for at_dt in (t120, t299, t300):
            for a, b in ((d22, d23), (d23, d24)):
                rec_g, view_g = _query(env.analytics, env.sup, a, b, at_dt.isoformat())
                assert rec_g["gaps"] and rec_g["total"] == 0, (bad_ts, at_dt, a, b, rec_g, view_g)
                assert view_g["state"] == "unavailable" and view_g["denominator"] is None
        ur_h, uv_h = _query(env.analytics, env.sup, d26, d27, t299.isoformat())
        assert ur_h["gaps"] == [] and ur_h["total"] == 0 and uv_h["denominator"] == "0"

    # R10 follow-up Finding 1: backdating inbox.applied_at within (v3, t_aud) must NEVER rewrite history
    for bad_ts in (t299, t295, t294, t240, t299_us):
        st_bad_ts = deepcopy(resched_state)
        st_bad_ts.inbox[ik] = replace(st_bad_ts.inbox[ik], applied_at=bad_ts)
        env.repo.replace_for_test(st_bad_ts)
        gap_cutoffs = (bad_ts,) if bad_ts > t299 else (bad_ts, t299)
        for at_dt in gap_cutoffs:
            for tz_dt in (at_dt, at_dt.astimezone(TAIPEI)):
                for a, b in ((d22, d23), (d23, d24)):
                    rec_g, view_g = _query(env.analytics, env.sup, a, b, tz_dt.isoformat())
                    assert rec_g["gaps"] and rec_g["total"] == 0, (bad_ts, tz_dt, a, b, rec_g, view_g)
                    assert view_g["state"] == "unavailable" and view_g["denominator"] is None
        if bad_ts > t299:
            pre_t299_22, _ = _query(env.analytics, env.sup, d22, d23, t299.isoformat())
            pre_t299_23, _ = _query(env.analytics, env.sup, d23, d24, t299.isoformat())
            assert (pre_t299_22["total"], pre_t299_23["total"]) == (1, 0) and pre_t299_22["gaps"] == [] and pre_t299_23["gaps"] == []
        ur_b, uv_b = _query(env.analytics, env.sup, d26, d27, t299.isoformat())
        assert ur_b["gaps"] == [] and ur_b["total"] == 0 and uv_b["denominator"] == "0"
        pre22, _ = _query(env.analytics, env.sup, d22, d23, t120.isoformat())
        pre23, _ = _query(env.analytics, env.sup, d23, d24, t120.isoformat())
        assert (pre22["total"], pre23["total"]) == (1, 0) and pre22["gaps"] == [] and pre23["gaps"] == []
        post22, _ = _query(env.analytics, env.sup, d22, d23, t300.isoformat())
        post23, _ = _query(env.analytics, env.sup, d23, d24, t300.isoformat())
        assert (post22["total"], post23["total"]) == (0, 1) and post22["gaps"] == [] and post23["gaps"] == []
        if bad_ts == t299:
            before_t299_rev = (
                _query(env.analytics, env.sup, d22, d23, t299.isoformat()),
                _query(env.analytics, env.sup, d23, d24, t299.isoformat()),
            )
            _reverse_m13_state(env.repo)
            assert (
                _query(env.analytics, env.sup, d22, d23, t299.isoformat()),
                _query(env.analytics, env.sup, d23, d24, t299.isoformat()),
            ) == before_t299_rev

    # R10 follow-up Finding 1 stronger counterexample: f_v4.due_at = t300 with applied_at backdated to t299 (< due_at)
    env2 = _make_m13_annual_env()
    env2.clock.advance(180)
    assert change(env2.s, env2.agent, env2.case_id, 2, "scheduled", appointment_at=env2.wire_time(t0 + timedelta(hours=1))).status == 200
    env2.clock.advance(120)  # t+300s
    f_due300 = replace(env2.fact, due_at=t300, version=4, correction_reason="due-at-300")
    register(env2.s, f_due300)
    ev_due300 = event(f_due300)
    assert receive(env2.s, env2.caller, ev_due300, "r10-due300-v4", 4).status == 200
    env2.clock.advance(120)  # t+420s
    assert change(
        env2.s, env2.agent, env2.case_id, 4, "rescheduled",
        appointment_at=env2.wire_time(t0 + timedelta(hours=2)), reason="調整時段",
    ).status == 200
    env2_base = deepcopy(env2.repo.snapshot())
    for tz_dt in (t299, t299.astimezone(TAIPEI)):
        e2_22, _ = _query(env2.analytics, env2.sup, d22, d23, tz_dt.isoformat())
        e2_23, _ = _query(env2.analytics, env2.sup, d23, d24, tz_dt.isoformat())
        assert (e2_22["total"], e2_23["total"]) == (1, 0) and e2_22["gaps"] == [] and e2_23["gaps"] == []
    e2_22_300, _ = _query(env2.analytics, env2.sup, d22, d23, t300.isoformat())
    e2_23_300, _ = _query(env2.analytics, env2.sup, d23, d24, t300.isoformat())
    assert (e2_22_300["total"], e2_23_300["total"]) == (0, 1) and e2_22_300["gaps"] == [] and e2_23_300["gaps"] == []

    ik2 = (env2.TENANT, "M13", "M02", ev_due300["event_id"])
    for bad_bound_ts in (t299, f_due300.valid_until):
        st_bound = deepcopy(env2_base)
        st_bound.inbox[ik2] = replace(st_bound.inbox[ik2], applied_at=bad_bound_ts)
        env2.repo.replace_for_test(st_bound)
        for at_dt in (t120, t299, t300, t420):
            for tz_dt in (at_dt, at_dt.astimezone(TAIPEI)):
                for a, b in ((d22, d23), (d23, d24)):
                    rec_g, view_g = _query(env2.analytics, env2.sup, a, b, tz_dt.isoformat())
                    assert rec_g["gaps"] and rec_g["total"] == 0, (bad_bound_ts, tz_dt, a, b, rec_g, view_g)
                    assert view_g["state"] == "unavailable" and view_g["denominator"] is None
        ur_e2, uv_e2 = _query(env2.analytics, env2.sup, d26, d27, t299.isoformat())
        assert ur_e2["gaps"] == [] and ur_e2["total"] == 0 and uv_e2["denominator"] == "0"

    # Legitimate replay after schedule AND after reschedule MUST stay valid
    env.repo.replace_for_test(deepcopy(base_state))
    env.clock.advance(300)  # t+600s
    assert receive(env.s, env.caller, ev_v4, "replay-v4-after-sched", 4).status == 200
    env.clock.advance(300)  # t+900s
    assert change(
        env.s, env.agent, env.case_id, 4, "rescheduled",
        appointment_at=env.wire_time(t0 + timedelta(hours=2)), reason="再調整",
    ).status == 200
    env.clock.advance(300)  # t+1200s
    assert receive(env.s, env.caller, ev_v4, "replay-v4-after-resched", 4).status == 200
    for tz_dt in (t120, t120.astimezone(TAIPEI)):
        assert _query(env.analytics, env.sup, d22, d23, tz_dt.isoformat())[0]["total"] == 1
        assert _query(env.analytics, env.sup, d23, d24, tz_dt.isoformat())[0]["total"] == 0
        assert _query(env.analytics, env.sup, d23, d24, tz_dt.isoformat())[0]["gaps"] == []
    for at_dt in (t300, t0 + timedelta(seconds=900)):
        for tz_dt in (at_dt, at_dt.astimezone(TAIPEI)):
            assert _query(env.analytics, env.sup, d22, d23, tz_dt.isoformat())[0]["total"] == 0
            r23_ok, v23_ok = _query(env.analytics, env.sup, d23, d24, tz_dt.isoformat())
            assert r23_ok["total"] == 1 and r23_ok["gaps"] == [] and v23_ok["state"] == "complete"
    before_replay_rev = (
        _query(env.analytics, env.sup, d22, d23, t120.isoformat()),
        _query(env.analytics, env.sup, d23, d24, t300.isoformat()),
    )
    _reverse_m13_state(env.repo)
    assert (
        _query(env.analytics, env.sup, d22, d23, t120.isoformat()),
        _query(env.analytics, env.sup, d23, d24, t300.isoformat()),
    ) == before_replay_rev

    # R10 follow-up Finding 2: legitimate slow audit (+6s after mutate) MUST NOT be rejected
    es_delay = _make_m13_annual_env()
    t0_d = es_delay.NOW
    d_299 = t0_d + timedelta(seconds=299)
    d_300 = t0_d + timedelta(seconds=300)
    d_305 = t0_d + timedelta(seconds=305)
    d_306 = t0_d + timedelta(seconds=306)
    d_500 = t0_d + timedelta(seconds=500)
    orig_delay_clock = es_delay.s._clock
    delay_iter = iter((d_300, d_306, d_306))
    es_delay.s._clock = lambda: next(delay_iter)
    f_delay = replace(es_delay.fact, due_at=t0_d, version=4, correction_reason="delay")
    register(es_delay.s, f_delay)
    ev_delay = event(f_delay)
    resp_delay = receive(es_delay.s, es_delay.caller, ev_delay, "delayed-corr-v4", 4)
    es_delay.s._clock = orig_delay_clock
    assert resp_delay.status == 200
    es_delay.clock.advance(500)

    delay_snap = deepcopy(es_delay.repo.snapshot())
    delay_case = delay_snap.cases[(es_delay.TENANT, es_delay.case_id)]
    delay_inbox = delay_snap.inbox[(es_delay.TENANT, "M13", "M02", ev_delay["event_id"])]
    delay_audit = next(
        ev for ev in delay_snap.audit_events
        if ev.aggregate_id == es_delay.case_id and ev.action == "m13.receive_annual_review_due" and ev.aggregate_version == 3
    )
    assert delay_case.updated_at == delay_inbox.applied_at == d_300
    assert delay_audit.recorded_at == d_306

    for tz_dt in (d_299, d_299.astimezone(TAIPEI)):
        rd22, _ = _query(es_delay.analytics, es_delay.sup, d22, d23, tz_dt.isoformat())
        rd23, _ = _query(es_delay.analytics, es_delay.sup, d23, d24, tz_dt.isoformat())
        assert (rd22["total"], rd23["total"]) == (1, 0) and rd22["gaps"] == [] and rd23["gaps"] == []
    for at_dt in (d_300, d_500):
        for tz_dt in (at_dt, at_dt.astimezone(TAIPEI)):
            rd22_p, _ = _query(es_delay.analytics, es_delay.sup, d22, d23, tz_dt.isoformat())
            rd23_p, vd23_p = _query(es_delay.analytics, es_delay.sup, d23, d24, tz_dt.isoformat())
            assert (rd22_p["total"], rd23_p["total"]) == (0, 1) and rd22_p["gaps"] == [] and rd23_p["gaps"] == []
            assert vd23_p["state"] == "complete" and vd23_p["denominator"] == "1"
    ur_d, uv_d = _query(es_delay.analytics, es_delay.sup, d26, d27, d_500.isoformat())
    assert ur_d["gaps"] == [] and ur_d["total"] == 0 and uv_d["denominator"] == "0"

    before_delay_rev = (
        _query(es_delay.analytics, es_delay.sup, d23, d24, d_299.isoformat()),
        _query(es_delay.analytics, es_delay.sup, d23, d24, d_500.isoformat()),
    )
    _reverse_m13_state(es_delay.repo)
    assert (
        _query(es_delay.analytics, es_delay.sup, d23, d24, d_299.isoformat()),
        _query(es_delay.analytics, es_delay.sup, d23, d24, d_500.isoformat()),
    ) == before_delay_rev

    # Cross-tenant isolation on slow-audit case
    st_delay_xt = deepcopy(delay_snap)
    st_delay_xt.audit_events.append(AuditEvent(
        id=str(uuid4()), tenant_id=OTHER_TENANT, actor_id=str(uuid4()), purpose="operations",
        action="m13.receive_annual_review_due", aggregate_type="service_case", aggregate_id=es_delay.case_id,
        aggregate_version=4, correlation_id=str(uuid4()), result="succeeded", reason_code=None, recorded_at=d_299,
    ))
    xt_ev_id = str(uuid4())
    xt_req = {
        "contract_id": f_delay.contract_id, "obligation_id": f_delay.obligation_id,
        "cycle_id": f_delay.cycle_id, "due_at": es_delay.wire_time(t0_d),
        "event_id": xt_ev_id, "source_version": 4,
    }
    xt_dig = canonical_hash(xt_req)
    st_delay_xt.inbox[(OTHER_TENANT, "M13", "M02", xt_ev_id)] = InboxReceipt(
        OTHER_TENANT, "M13", "M02", xt_ev_id, "contract.annual_review_due",
        xt_dig, f_delay.obligation_id, 4, "applied", "corrected", d_299,
    )
    st_delay_xt.idempotency[(OTHER_TENANT, str(uuid4()), "receive_annual_review_due", "xt-delay-corr")] = IdempotencyReceipt(
        OTHER_TENANT, str(uuid4()), "receive_annual_review_due", "xt-delay-corr",
        xt_dig, 200,
        {
            "case_id": es_delay.case_id, "event_id": xt_ev_id,
            "obligation_id": f_delay.obligation_id, "cycle_id": f_delay.cycle_id,
            "source_version": 4, "initial_due_at": es_delay.wire_time(es_delay.fact.due_at), "version": 4,
        },
        None, d_299,
    )
    es_delay.repo.replace_for_test(st_delay_xt)
    rd22_xt, _ = _query(es_delay.analytics, es_delay.sup, d22, d23, d_500.isoformat())
    rd23_xt, _ = _query(es_delay.analytics, es_delay.sup, d23, d24, d_500.isoformat())
    assert (rd22_xt["total"], rd23_xt["total"]) == (0, 1) and rd22_xt["gaps"] == [] and rd23_xt["gaps"] == []

    # After a later schedule overwrites case.updated_at, [d_300, d_306) lacks a second mutating timestamp -> fail closed
    es_delay.repo.replace_for_test(deepcopy(delay_snap))
    es_delay.clock.value = t0_d + timedelta(seconds=420)
    assert change(
        es_delay.s, es_delay.agent, es_delay.case_id, 3, "scheduled",
        appointment_at=es_delay.wire_time(t0_d + timedelta(hours=1)),
    ).status == 200
    es_delay.clock.value = d_500
    assert _query(es_delay.analytics, es_delay.sup, d22, d23, d_299.isoformat())[0]["total"] == 1
    assert _query(es_delay.analytics, es_delay.sup, d23, d24, d_299.isoformat())[0]["gaps"] == []
    for amb_dt in (d_300, d_305):
        for a, b in ((d22, d23), (d23, d24)):
            ra, va = _query(es_delay.analytics, es_delay.sup, a, b, amb_dt.isoformat())
            assert ra["gaps"] and ra["total"] == 0, (amb_dt, a, b, ra, va)
            assert va["state"] == "unavailable" and va["denominator"] is None
        ura, uva = _query(es_delay.analytics, es_delay.sup, d26, d27, amb_dt.isoformat())
        assert ura["gaps"] == [] and ura["total"] == 0 and uva["denominator"] == "0"
    for ok_dt in (d_306, d_500):
        ro22, _ = _query(es_delay.analytics, es_delay.sup, d22, d23, ok_dt.isoformat())
        ro23, vo23 = _query(es_delay.analytics, es_delay.sup, d23, d24, ok_dt.isoformat())
        assert (ro22["total"], ro23["total"]) == (0, 1) and ro22["gaps"] == [] and ro23["gaps"] == []
        assert vo23["state"] == "complete" and vo23["denominator"] == "1"

    # Stepping clock (+1s per call so inbox.applied_at < audit.recorded_at < idempotency.completed_at) & Taipei clock
    es = _make_m13_annual_env()
    t0_es = es.NOW
    orig_clock = es.s._clock
    step_state = {"dt": t0_es.astimezone(TAIPEI) + timedelta(seconds=300)}

    def _stepping_clock():
        cur = step_state["dt"]
        step_state["dt"] = cur + timedelta(seconds=1)
        return cur

    es.s._clock = _stepping_clock
    f_step = replace(es.fact, due_at=t0_es, version=4, correction_reason="stepping-clock")
    register(es.s, f_step)
    ev_step = event(f_step)
    assert receive(es.s, es.caller, ev_step, "step-corr-v4", 4).status == 200
    es.s._clock = orig_clock
    es.clock.value = step_state["dt"] + timedelta(seconds=60)
    applied_step = es.repo.snapshot().inbox[(es.TENANT, "M13", "M02", ev_step["event_id"])].applied_at
    audit_step = next(
        ev.recorded_at for ev in es.repo.snapshot().audit_events
        if ev.aggregate_id == es.case_id and ev.action == "m13.receive_annual_review_due" and ev.aggregate_version == 3
    )
    assert _query(es.analytics, es.sup, d22, d23, (applied_step - timedelta(seconds=10)).isoformat())[0]["total"] == 1
    assert _query(es.analytics, es.sup, d23, d24, (applied_step - timedelta(seconds=10)).isoformat())[0]["gaps"] == []
    r23_step, v23_step = _query(es.analytics, es.sup, d23, d24, (applied_step + timedelta(seconds=10)).astimezone(TAIPEI).isoformat())
    assert r23_step["gaps"] == [] and r23_step["total"] == 1 and v23_step["state"] == "complete"
    # After a later schedule overwrites case.updated_at, [applied_step, audit_step) fails closed
    assert change(
        es.s, es.agent, es.case_id, 3, "scheduled",
        appointment_at=es.wire_time(t0_es + timedelta(hours=1)),
    ).status == 200
    assert _query(es.analytics, es.sup, d22, d23, (applied_step - timedelta(seconds=10)).isoformat())[0]["total"] == 1
    assert _query(es.analytics, es.sup, d23, d24, (applied_step - timedelta(seconds=10)).isoformat())[0]["gaps"] == []
    for a, b in ((d22, d23), (d23, d24)):
        rs_amb, vs_amb = _query(es.analytics, es.sup, a, b, applied_step.isoformat())
        assert rs_amb["gaps"] and rs_amb["total"] == 0 and vs_amb["state"] == "unavailable" and vs_amb["denominator"] is None
    for ok_s in (audit_step, applied_step + timedelta(seconds=10)):
        rs22, _ = _query(es.analytics, es.sup, d22, d23, ok_s.isoformat())
        rs23, vs23 = _query(es.analytics, es.sup, d23, d24, ok_s.isoformat())
        assert (rs22["total"], rs23["total"]) == (0, 1) and rs22["gaps"] == [] and rs23["gaps"] == []
        assert vs23["state"] == "complete" and vs23["denominator"] == "1"

    # Cross-tenant isolation on Finding 2
    st_xt2 = deepcopy(base_state)
    st_xt2.audit_events.append(AuditEvent(
        id=str(uuid4()), tenant_id=OTHER_TENANT, actor_id=str(uuid4()), purpose="operations",
        action="m13.receive_annual_review_due", aggregate_type="service_case", aggregate_id=env.case_id,
        aggregate_version=4, correlation_id=str(uuid4()), result="succeeded", reason_code=None, recorded_at=t60,
    ))
    env.repo.replace_for_test(st_xt2)
    assert _query(env.analytics, env.sup, d22, d23, t120.isoformat())[0]["total"] == 1
    assert _query(env.analytics, env.sup, d23, d24, t300.isoformat())[0]["total"] == 1
    assert _query(env.analytics, env.sup, d23, d24, t300.isoformat())[0]["gaps"] == []

    # --- Finding 3: case.annual_review = None while annual_review_cases / receipts prove obligation ---
    st_missing_rev = deepcopy(base_state)
    st_missing_rev.cases[(env.TENANT, env.case_id)].annual_review = None
    env.repo.replace_for_test(st_missing_rev)
    for at_dt in (t0, t300):
        for tz_dt in (at_dt, at_dt.astimezone(TAIPEI)):
            for a, b in ((d22, d23), (d23, d24)):
                rec_g, view_g = _query(env.analytics, env.sup, a, b, tz_dt.isoformat())
                assert rec_g["gaps"] and rec_g["total"] == 0, (at_dt, a, b, rec_g, view_g)
                assert view_g["state"] == "unavailable" and view_g["denominator"] is None
    unrel_m3, unrel_vm3 = _query(env.analytics, env.sup, d26, d27, t300.isoformat())
    assert unrel_m3["gaps"] == [] and unrel_m3["total"] == 0 and unrel_vm3["denominator"] == "0"
    before_m3_rev = _query(env.analytics, env.sup, d23, d24, t300.isoformat())
    _reverse_m13_state(env.repo)
    assert _query(env.analytics, env.sup, d23, d24, t300.isoformat()) == before_m3_rev

    # Even if annual_review_cases index is also cleared (only receipts/audit/inbox remain)
    st_no_idx = deepcopy(st_missing_rev)
    st_no_idx.annual_review_cases.clear()
    env.repo.replace_for_test(st_no_idx)
    rec_ni, view_ni = _query(env.analytics, env.sup, d23, d24, t300.isoformat())
    assert rec_ni["gaps"] and rec_ni["total"] == 0 and view_ni["state"] == "unavailable" and view_ni["denominator"] is None

    # Ordinary case (annual_review=None, no obligation index/receipts) MUST NOT trigger gap
    env_ord = _make_m13_annual_env()
    env_ord.clock.value = env_ord.NOW
    ord_id = create_case(env_ord.s, env_ord.agent, "ordinary-contract-001", category="contract").data["id"]
    ord_r22, ord_v22 = _query(env_ord.analytics, env_ord.sup, d22, d23, env_ord.NOW.isoformat())
    ord_r23, ord_v23 = _query(env_ord.analytics, env_ord.sup, d23, d24, env_ord.NOW.isoformat())
    assert ord_r22["gaps"] == [] and ord_r22["total"] == 1 and ord_v22["state"] == "complete"
    assert ord_r23["gaps"] == [] and ord_r23["total"] == 0 and ord_v23["denominator"] == "0"

    # Cross-tenant isolation on Finding 3: OTHER_TENANT index/receipt pointing to ord_id must not affect TENANT
    st_xt3 = deepcopy(env_ord.repo.snapshot())
    st_xt3.annual_review_cases[(OTHER_TENANT, str(uuid4()), str(uuid4()), str(uuid4()))] = ord_id
    xt3_actor = str(uuid4())
    st_xt3.idempotency[(OTHER_TENANT, xt3_actor, "receive_annual_review_due", "xt3-key")] = IdempotencyReceipt(
        OTHER_TENANT, xt3_actor, "receive_annual_review_due", "xt3-key",
        "0" * 64, 201,
        {
            "case_id": ord_id, "event_id": str(uuid4()),
            "obligation_id": str(uuid4()), "cycle_id": str(uuid4()),
            "source_version": 1, "initial_due_at": env_ord.wire_time(env_ord.NOW), "version": 1,
        },
        None, env_ord.NOW,
    )
    env_ord.repo.replace_for_test(st_xt3)
    assert _query(env_ord.analytics, env_ord.sup, d23, d24, env_ord.NOW.isoformat()) == (ord_r23, ord_v23)

    # --- Finding 4: equivalent RFC3339 fractional-second precisions + microsecond tamper rejection ---
    zero_us_variants = (
        "2026-11-23T01:02:03.0Z",
        "2026-11-23T01:02:03.00Z",
        "2026-11-23T01:02:03.000Z",
        "2026-11-23T01:02:03.0000Z",
        "2026-11-23T01:02:03.00000Z",
        "2026-11-23T01:02:03.000000Z",
        "2026-11-23T01:02:03.000000000Z",
        "2026-11-23T01:02:03Z",
        "2026-11-23T09:02:03.0+08:00",
        "2026-11-23T09:02:03.00000+08:00",
    )
    target_zero = datetime(2026, 11, 23, 1, 2, 3, 0, tzinfo=UTC)
    for idx_v, due_wire in enumerate(zero_us_variants):
        ef = _make_m13_annual_env()
        ef.clock.advance(300)
        t5_ef = ef.clock()
        ff = replace(ef.fact, due_at=target_zero, version=4, correction_reason="frac-zero")
        register(ef.s, ff)
        evf = event(ff)
        evf["due_at"] = due_wire
        resp_f = receive(ef.s, ef.caller, evf, f"frac-zero-{idx_v}", 4)
        assert resp_f.status == 200, due_wire
        r23_f, v23_f = _query(ef.analytics, ef.sup, d23, d24, t5_ef.isoformat())
        assert r23_f["gaps"] == [] and r23_f["total"] == 1, (due_wire, r23_f)
        assert v23_f["state"] == "complete" and v23_f["denominator"] == "1", (due_wire, v23_f)
        if due_wire in {"2026-11-23T01:02:03.0Z", "2026-11-23T09:02:03.00000+08:00"}:
            assert _query(ef.analytics, ef.sup, d23, d24, t5_ef.astimezone(TAIPEI).isoformat()) == (r23_f, v23_f)
            _reverse_m13_state(ef.repo)
            assert _query(ef.analytics, ef.sup, d23, d24, t5_ef.isoformat()) == (r23_f, v23_f)
        if due_wire == "2026-11-23T01:02:03.0Z":
            # Microsecond tamper (+1us) MUST still be rejected
            st_tamper_us = deepcopy(ef.repo.snapshot())
            st_tamper_us.cases[(ef.TENANT, ef.case_id)].annual_review.corrections = [
                (evf["event_id"], replace(ff, due_at=target_zero.replace(microsecond=1))),
            ]
            ef.repo.replace_for_test(st_tamper_us)
            rt, vt = _query(ef.analytics, ef.sup, d23, d24, t5_ef.isoformat())
            assert rt["gaps"] and rt["total"] == 0 and vt["state"] == "unavailable" and vt["denominator"] is None

    # Non-zero fractional seconds (.12Z, .1200Z, .120000000Z) + tamper (.123456Z -> .123457Z)
    target_nz = datetime(2026, 11, 23, 1, 2, 3, 120000, tzinfo=UTC)
    for idx_v, due_wire in enumerate((
        "2026-11-23T01:02:03.12Z",
        "2026-11-23T01:02:03.1200Z",
        "2026-11-23T01:02:03.120000000Z",
    )):
        ef = _make_m13_annual_env()
        ef.clock.advance(300)
        t5_ef = ef.clock()
        ff = replace(ef.fact, due_at=target_nz, version=4, correction_reason="frac-nz")
        register(ef.s, ff)
        evf = event(ff)
        evf["due_at"] = due_wire
        assert receive(ef.s, ef.caller, evf, f"frac-nz-{idx_v}", 4).status == 200
        r23_f, v23_f = _query(ef.analytics, ef.sup, d23, d24, t5_ef.isoformat())
        assert r23_f["gaps"] == [] and r23_f["total"] == 1 and v23_f["state"] == "complete" and v23_f["denominator"] == "1"

    ef_us = _make_m13_annual_env()
    ef_us.clock.advance(300)
    t5_us = ef_us.clock()
    target_us = datetime(2026, 11, 23, 1, 2, 3, 123456, tzinfo=UTC)
    ff_us = replace(ef_us.fact, due_at=target_us, version=4, correction_reason="frac-us")
    register(ef_us.s, ff_us)
    ev_us = event(ff_us)
    ev_us["due_at"] = "2026-11-23T01:02:03.123456Z"
    assert receive(ef_us.s, ef_us.caller, ev_us, "frac-us-ok", 4).status == 200
    r23_us, v23_us = _query(ef_us.analytics, ef_us.sup, d23, d24, t5_us.isoformat())
    assert r23_us["gaps"] == [] and r23_us["total"] == 1 and v23_us["state"] == "complete"
    st_tamper_us2 = deepcopy(ef_us.repo.snapshot())
    st_tamper_us2.cases[(ef_us.TENANT, ef_us.case_id)].annual_review.corrections = [
        (ev_us["event_id"], replace(ff_us, due_at=target_us.replace(microsecond=123457))),
    ]
    ef_us.repo.replace_for_test(st_tamper_us2)
    rt2, vt2 = _query(ef_us.analytics, ef_us.sup, d23, d24, t5_us.isoformat())
    assert rt2["gaps"] and rt2["total"] == 0 and vt2["state"] == "unavailable" and vt2["denominator"] is None


def test_g12c_obligation_term_change_missing_corrections_and_bounds():
    """PR #632 R10 (b47f3699): unknown_due must not use original.valid_from/valid_until as cross-version bounds."""
    from copy import deepcopy
    from modules.analytics.module_facts import OBLIGATION_CORRECTION_GAP
    from modules.service_cases.annual_review import AnnualReview
    from modules.service_cases.domain import IdempotencyReceipt, InboxReceipt, canonical_hash
    from tests.modules.service_cases.conftest import CUSTOMER_ID, OTHER_TENANT
    from tests.modules.service_cases.test_ux5_annual_review import event, new_fact, receive, register

    def _query(svc, sup, start: str, end: str, as_of: str):
        recs = svc.records(sup, "obligation_completion_rate", start, end, "module_data", as_of, None, 0, 100)
        view_m = index(svc.view(sup, start, end, "module_data", as_of))["obligation_completion_rate"]
        if not recs["gaps"]:
            assert view_m["observations"] == recs["total"]
            assert view_m["denominator"] == str(recs["total"])
        else:
            assert view_m["state"] == "unavailable"
            assert view_m["denominator"] is None
        return recs, view_m

    # --- Case 1: Moved-earlier valid_from & due_at (Codex2 exact repro), single & mixed ---
    e = _make_m13_annual_env()
    e.clock.advance(300)
    f = replace(
        e.fact,
        valid_from=e.NOW - timedelta(days=340),
        due_at=e.NOW - timedelta(days=320),
        version=4,
        correction_reason="term corrected",
    )
    register(e.s, f)
    resp = receive(e.s, e.caller, event(f), "term-correction-4", 4)
    assert resp.status == 200
    as_of_dt = e.clock()
    as_of_utc = as_of_dt.isoformat()
    as_of_tpe = as_of_dt.astimezone(TAIPEI).isoformat()
    d_early_s, d_early_e = "2026-01-07", "2026-01-08"
    d_fut_s, d_fut_e = "2026-11-26", "2026-11-27"

    for as_of in (as_of_utc, as_of_tpe):
        r, v = _query(e.analytics, e.sup, d_early_s, d_early_e, as_of)
        assert r["total"] == 1 and r["gaps"] == []
        assert v["state"] == "complete" and v["denominator"] == "1"

    single_valid = deepcopy(e.repo.snapshot())

    # Single cleared corrections (with idempotency intact)
    st_clear = deepcopy(single_valid)
    st_clear.cases[(e.TENANT, e.case_id)].annual_review.corrections.clear()
    e.repo.replace_for_test(st_clear)
    for as_of in (as_of_utc, as_of_tpe):
        r, v = _query(e.analytics, e.sup, d_early_s, d_early_e, as_of)
        assert r["total"] == 0 and r["gaps"] == [OBLIGATION_CORRECTION_GAP]
        assert v["state"] == "unavailable" and v["denominator"] is None

    # Reorder invariance on cleared corrections
    before_rev = (
        _query(e.analytics, e.sup, d_early_s, d_early_e, as_of_utc),
        _query(e.analytics, e.sup, d_early_s, d_early_e, as_of_tpe),
    )
    _reverse_m13_state(e.repo)
    assert (
        _query(e.analytics, e.sup, d_early_s, d_early_e, as_of_utc),
        _query(e.analytics, e.sup, d_early_s, d_early_e, as_of_tpe),
    ) == before_rev

    # Unrelated future period at as_of and after advancing clock past 2026-11-28
    rf, vf = _query(e.analytics, e.sup, d_fut_s, d_fut_e, as_of_utc)
    assert rf["total"] == 0 and rf["gaps"] == [] and vf["denominator"] == "0"
    e.clock.advance(5 * 86400)
    rf2, vf2 = _query(e.analytics, e.sup, d_fut_s, d_fut_e, (e.NOW + timedelta(days=5)).isoformat())
    assert rf2["total"] == 0 and rf2["gaps"] == [] and vf2["denominator"] == "0"
    e.clock.value = as_of_dt

    # Inbox-only variant (corrections + idempotency cleared)
    st_inbox_only = deepcopy(single_valid)
    st_inbox_only.cases[(e.TENANT, e.case_id)].annual_review.corrections.clear()
    st_inbox_only.idempotency.clear()
    e.repo.replace_for_test(st_inbox_only)
    for as_of in (as_of_utc, as_of_tpe):
        r, v = _query(e.analytics, e.sup, d_early_s, d_early_e, as_of)
        assert r["total"] == 0 and r["gaps"] == [OBLIGATION_CORRECTION_GAP]
        assert v["state"] == "unavailable" and v["denominator"] is None

    # Mixed case: healthy second obligation + cleared term-changed first obligation
    e.repo.replace_for_test(deepcopy(single_valid))
    f_other = replace(new_fact(), valid_from=f.valid_from, due_at=f.due_at)
    register(e.s, f_other)
    assert receive(e.s, e.caller, event(f_other), "other-open-3", 3).status == 201
    mixed_valid = deepcopy(e.repo.snapshot())
    for as_of in (as_of_utc, as_of_tpe):
        r, v = _query(e.analytics, e.sup, d_early_s, d_early_e, as_of)
        assert r["total"] == 2 and r["gaps"] == []
        assert v["state"] == "complete" and v["denominator"] == "2"

    st_mixed_clear = deepcopy(mixed_valid)
    st_mixed_clear.cases[(e.TENANT, e.case_id)].annual_review.corrections.clear()
    e.repo.replace_for_test(st_mixed_clear)
    for as_of in (as_of_utc, as_of_tpe):
        r, v = _query(e.analytics, e.sup, d_early_s, d_early_e, as_of)
        assert r["total"] == 1 and r["gaps"] == [OBLIGATION_CORRECTION_GAP]
        assert v["state"] == "unavailable" and v["denominator"] is None
    rfm, vfm = _query(e.analytics, e.sup, d_fut_s, d_fut_e, as_of_utc)
    assert rfm["total"] == 0 and rfm["gaps"] == [] and vfm["denominator"] == "0"

    # --- Case 2: Extended valid_until & due_at > original.valid_until, single, mixed & multi-correction ---
    e_ext = _make_m13_annual_env()
    e_ext.clock.advance(45 * 86400)  # 2027-01-07T01:02:03Z, past orig.valid_until (2026-12-23)
    f_ext = replace(
        e_ext.fact,
        valid_until=e_ext.NOW + timedelta(days=120),
        due_at=e_ext.NOW + timedelta(days=40),  # 2027-01-02T01:02:03Z
        version=4,
        correction_reason="term extended",
    )
    register(e_ext.s, f_ext)
    assert receive(e_ext.s, e_ext.caller, event(f_ext), "term-ext-4", 4).status == 200
    ext_dt = e_ext.clock()
    ext_utc = ext_dt.isoformat()
    ext_tpe = ext_dt.astimezone(TAIPEI).isoformat()
    d_ext_s, d_ext_e = "2027-01-02", "2027-01-03"
    d_ext_fut_s, d_ext_fut_e = "2027-01-10", "2027-01-11"

    for as_of in (ext_utc, ext_tpe):
        r, v = _query(e_ext.analytics, e_ext.sup, d_ext_s, d_ext_e, as_of)
        assert r["total"] == 1 and r["gaps"] == []
        assert v["state"] == "complete" and v["denominator"] == "1"

    ext_valid = deepcopy(e_ext.repo.snapshot())
    for clear_idem in (False, True):
        st_ext = deepcopy(ext_valid)
        st_ext.cases[(e_ext.TENANT, e_ext.case_id)].annual_review.corrections.clear()
        if clear_idem:
            st_ext.idempotency.clear()
        e_ext.repo.replace_for_test(st_ext)
        for as_of in (ext_utc, ext_tpe):
            r, v = _query(e_ext.analytics, e_ext.sup, d_ext_s, d_ext_e, as_of)
            assert r["total"] == 0 and r["gaps"] == [OBLIGATION_CORRECTION_GAP]
            assert v["state"] == "unavailable" and v["denominator"] is None
        before_ext_rev = _query(e_ext.analytics, e_ext.sup, d_ext_s, d_ext_e, ext_utc)
        _reverse_m13_state(e_ext.repo)
        assert _query(e_ext.analytics, e_ext.sup, d_ext_s, d_ext_e, ext_utc) == before_ext_rev
        rf_e, vf_e = _query(e_ext.analytics, e_ext.sup, d_ext_fut_s, d_ext_fut_e, ext_utc)
        assert rf_e["total"] == 0 and rf_e["gaps"] == [] and vf_e["denominator"] == "0"
        e_ext.clock.value = datetime(2027, 1, 20, 1, 2, 3, tzinfo=UTC)
        rf_e2, vf_e2 = _query(e_ext.analytics, e_ext.sup, d_ext_fut_s, d_ext_fut_e, e_ext.clock().isoformat())
        assert rf_e2["total"] == 0 and rf_e2["gaps"] == [] and vf_e2["denominator"] == "0"
        e_ext.clock.value = ext_dt

    # Mixed extended case
    e_ext.repo.replace_for_test(deepcopy(ext_valid))
    f_other_ext = replace(new_fact(), valid_until=f_ext.valid_until, due_at=f_ext.due_at)
    register(e_ext.s, f_other_ext)
    assert receive(e_ext.s, e_ext.caller, event(f_other_ext), "other-ext-open-3", 3).status == 201
    for as_of in (ext_utc, ext_tpe):
        r, v = _query(e_ext.analytics, e_ext.sup, d_ext_s, d_ext_e, as_of)
        assert r["total"] == 2 and r["gaps"] == []
        assert v["state"] == "complete" and v["denominator"] == "2"
    st_ext_mix = deepcopy(e_ext.repo.snapshot())
    st_ext_mix.cases[(e_ext.TENANT, e_ext.case_id)].annual_review.corrections.clear()
    e_ext.repo.replace_for_test(st_ext_mix)
    for as_of in (ext_utc, ext_tpe):
        r, v = _query(e_ext.analytics, e_ext.sup, d_ext_s, d_ext_e, as_of)
        assert r["total"] == 1 and r["gaps"] == [OBLIGATION_CORRECTION_GAP]
        assert v["state"] == "unavailable" and v["denominator"] is None

    # Multi-correction missing list with idempotency cleared & reorder invariance
    e_mc = _make_m13_annual_env()
    e_mc.clock.advance(35 * 86400)
    f_mc4 = replace(
        e_mc.fact,
        valid_until=e_mc.NOW + timedelta(days=90),
        due_at=e_mc.NOW + timedelta(days=34),
        version=4,
        correction_reason="term ext v4",
    )
    register(e_mc.s, f_mc4)
    assert receive(e_mc.s, e_mc.caller, event(f_mc4), "mc-ext-4", 4).status == 200
    e_mc.clock.advance(10 * 86400)
    f_mc5 = replace(
        e_mc.fact,
        valid_until=e_mc.NOW + timedelta(days=120),
        due_at=e_mc.NOW + timedelta(days=40),
        version=5,
        correction_reason="term ext v5",
    )
    register(e_mc.s, f_mc5)
    assert receive(e_mc.s, e_mc.caller, event(f_mc5), "mc-ext-5", 5).status == 200
    mc_utc = e_mc.clock().isoformat()
    st_mc = deepcopy(e_mc.repo.snapshot())
    st_mc.cases[(e_mc.TENANT, e_mc.case_id)].annual_review.corrections.clear()
    st_mc.idempotency.clear()
    e_mc.repo.replace_for_test(st_mc)
    r_mc, v_mc = _query(e_mc.analytics, e_mc.sup, d_ext_s, d_ext_e, mc_utc)
    assert r_mc["total"] == 0 and r_mc["gaps"] == [OBLIGATION_CORRECTION_GAP]
    assert v_mc["state"] == "unavailable" and v_mc["denominator"] is None
    _reverse_m13_state(e_mc.repo)
    assert _query(e_mc.analytics, e_mc.sup, d_ext_s, d_ext_e, mc_utc) == (r_mc, v_mc)
    rf_mc, vf_mc = _query(e_mc.analytics, e_mc.sup, d_ext_fut_s, d_ext_fut_e, mc_utc)
    assert rf_mc["total"] == 0 and rf_mc["gaps"] == [] and vf_mc["denominator"] == "0"

    # --- Case 3: Cross-tenant isolation ---
    e_xt = _make_m13_annual_env()
    f_xt_early = replace(
        new_fact(),
        valid_from=e_xt.NOW - timedelta(days=340),
        due_at=e_xt.NOW - timedelta(days=320),
        version=3,
    )
    f_xt_ext = replace(
        new_fact(),
        valid_until=e_xt.NOW + timedelta(days=120),
        due_at=e_xt.NOW + timedelta(days=40),
        version=3,
    )
    register(e_xt.s, f_xt_early)
    assert receive(e_xt.s, e_xt.caller, event(f_xt_early), "xt-own-early", 3).status == 201
    e_xt.clock.advance(45 * 86400)
    register(e_xt.s, f_xt_ext)
    assert receive(e_xt.s, e_xt.caller, event(f_xt_ext), "xt-own-ext", 3).status == 201
    xt_dt = e_xt.clock()
    xt_utc = xt_dt.isoformat()
    xt_tpe = xt_dt.astimezone(TAIPEI).isoformat()

    st_xt = deepcopy(e_xt.repo.snapshot())
    other_cid = str(uuid4())
    other_orig = replace(new_fact(tenant=OTHER_TENANT), valid_from=e_xt.fact.valid_from, valid_until=e_xt.fact.valid_until, due_at=e_xt.fact.due_at)
    other_corr_ev = str(uuid4())
    other_corr_req = {
        "contract_id": other_orig.contract_id,
        "obligation_id": other_orig.obligation_id,
        "cycle_id": other_orig.cycle_id,
        "due_at": e_xt.wire_time(f_xt_early.due_at),
        "event_id": other_corr_ev,
        "source_version": 4,
    }
    other_digest = canonical_hash(other_corr_req)
    other_case = replace(
        st_xt.cases[(e_xt.TENANT, e_xt.case_id)],
        id=other_cid,
        tenant_id=OTHER_TENANT,
        customer_id=CUSTOMER_ID,
        subject="other-tenant-term-corr",
        description="synthetic",
        status="new",
        assignee_id=None,
        contract_id=other_orig.contract_id,
        contract_service_id=other_orig.contract_service_id,
        service_origin="annual_review",
        version=2,
        created_at=e_xt.NOW,
        updated_at=xt_dt,
        annual_review=AnnualReview(other_orig, str(uuid4()), corrections=[]),
    )
    st_xt.cases[(OTHER_TENANT, other_cid)] = other_case
    st_xt.inbox[(OTHER_TENANT, "M13", "M02", other_corr_ev)] = InboxReceipt(
        OTHER_TENANT, "M13", "M02", other_corr_ev, "contract.annual_review_due",
        other_digest, other_orig.obligation_id, 4, "applied", "corrected", xt_dt,
    )
    st_xt.idempotency[(OTHER_TENANT, str(uuid4()), "receive_annual_review_due", "other-term-corr")] = IdempotencyReceipt(
        OTHER_TENANT, str(uuid4()), "receive_annual_review_due", "other-term-corr",
        other_digest, 200,
        {
            "case_id": other_cid, "event_id": other_corr_ev,
            "obligation_id": other_orig.obligation_id, "cycle_id": other_orig.cycle_id,
            "source_version": 4, "initial_due_at": e_xt.wire_time(other_orig.due_at), "version": 2,
        },
        None, xt_dt,
    )
    e_xt.repo.replace_for_test(st_xt)
    for start, end in ((d_early_s, d_early_e), (d_ext_s, d_ext_e)):
        for as_of in (xt_utc, xt_tpe):
            r, v = _query(e_xt.analytics, e_xt.sup, start, end, as_of)
            assert r["total"] == 1 and r["gaps"] == []
            assert v["state"] == "complete" and v["denominator"] == "1"

    # --- Case 4: Preserve legitimate term-changed correction with slow audit (+6s) ---
    e_slow = _make_m13_annual_env()
    t0_s = e_slow.NOW
    s_299 = t0_s + timedelta(seconds=299)
    s_300 = t0_s + timedelta(seconds=300)
    s_306 = t0_s + timedelta(seconds=306)
    s_500 = t0_s + timedelta(seconds=500)
    orig_s_clock = e_slow.s._clock
    slow_iter = iter((s_300, s_306, s_306))
    e_slow.s._clock = lambda: next(slow_iter)
    f_slow = replace(
        e_slow.fact,
        valid_from=t0_s - timedelta(days=340),
        due_at=t0_s - timedelta(days=320),
        version=4,
        correction_reason="term corrected slow audit",
    )
    register(e_slow.s, f_slow)
    assert receive(e_slow.s, e_slow.caller, event(f_slow), "term-corr-slow-4", 4).status == 200
    e_slow.s._clock = orig_s_clock
    e_slow.clock.value = s_500

    for tz_dt in (s_299, s_299.astimezone(TAIPEI)):
        re_pre, _ = _query(e_slow.analytics, e_slow.sup, d_early_s, d_early_e, tz_dt.isoformat())
        ro_pre, vo_pre = _query(e_slow.analytics, e_slow.sup, "2026-11-22", "2026-11-23", tz_dt.isoformat())
        assert re_pre["total"] == 0 and re_pre["gaps"] == []
        assert ro_pre["total"] == 1 and ro_pre["gaps"] == [] and vo_pre["state"] == "complete"
    for at_dt in (s_300, s_500):
        for tz_dt in (at_dt, at_dt.astimezone(TAIPEI)):
            re_ok, ve_ok = _query(e_slow.analytics, e_slow.sup, d_early_s, d_early_e, tz_dt.isoformat())
            ro_ok, _ = _query(e_slow.analytics, e_slow.sup, "2026-11-22", "2026-11-23", tz_dt.isoformat())
            assert re_ok["total"] == 1 and re_ok["gaps"] == [] and ve_ok["state"] == "complete" and ve_ok["denominator"] == "1"
            assert ro_ok["total"] == 0 and ro_ok["gaps"] == []


def test_g12c_obligation_equivalent_timezone_offsets_and_tamper_rejection():
    """PR #632 R11 (cad953d1): all legal RFC3339 offsets (DST fractional, arbitrary minute, extreme) must verify."""
    from copy import deepcopy
    from datetime import timezone
    from zoneinfo import ZoneInfo
    from modules.analytics.module_facts import OBLIGATION_CORRECTION_GAP
    from modules.service_cases.annual_review import AnnualReview
    from modules.service_cases.domain import IdempotencyReceipt, InboxReceipt, canonical_hash
    from modules.service_cases.fulfillment import FulfillmentRecord
    from tests.modules.service_cases.conftest import CUSTOMER_ID, OTHER_TENANT
    from tests.modules.service_cases.test_ux5_annual_review import event, new_fact, receive, register

    def _query(svc, sup, start: str, end: str, as_of: str):
        recs = svc.records(sup, "obligation_completion_rate", start, end, "module_data", as_of, None, 0, 100)
        view_m = index(svc.view(sup, start, end, "module_data", as_of))["obligation_completion_rate"]
        if not recs["gaps"]:
            assert view_m["observations"] == recs["total"]
            assert view_m["denominator"] == str(recs["total"])
        else:
            assert view_m["state"] == "unavailable"
            assert view_m["denominator"] is None
        return recs, view_m

    # 1. Two-season Codex2 matrix + additional DST fractional & extreme RFC3339 offsets + separators
    zones = (
        "UTC",
        "Asia/Taipei",
        "Pacific/Chatham",
        "America/St_Johns",
        "Australia/Lord_Howe",
        "Australia/Adelaide",
        "Asia/Tehran",
        "Asia/Kathmandu",
        "Pacific/Kiritimati",
    )
    extra_offsets = (
        timezone(timedelta(hours=5, minutes=17)),
        timezone(timedelta(hours=23, minutes=59)),
        timezone(timedelta(hours=-23, minutes=-59)),
    )
    for month in (11, 7):
        start, end = f"2026-{month:02}-23", f"2026-{month:02}-24"
        for zone in zones:
            tz = ZoneInfo(zone)
            e = _make_m13_annual_env()
            e.clock.advance(300)
            f = replace(e.fact, due_at=e.NOW.replace(month=month), version=4, correction_reason="correct date")
            register(e.s, f)
            ev = event(f)
            ev["due_at"] = f.due_at.astimezone(tz).isoformat()
            r = receive(e.s, e.caller, ev, "term-correction-4", 4)
            assert r.status == 200, (month, zone, ev["due_at"])
            for as_of_dt in (e.clock(), e.clock().astimezone(TAIPEI), e.clock().astimezone(tz)):
                rec, m = _query(e.analytics, e.sup, start, end, as_of_dt.isoformat())
                assert (rec["total"], rec["gaps"], m["state"], m["denominator"]) == (1, [], "complete", "1"), (
                    month, zone, ev["due_at"], as_of_dt.isoformat(), rec, m,
                )
            if zone in ("Pacific/Chatham", "America/St_Johns"):
                snap_ok = (
                    _query(e.analytics, e.sup, start, end, e.clock().isoformat()),
                    _query(e.analytics, e.sup, start, end, e.clock().astimezone(TAIPEI).isoformat()),
                )
                _reverse_m13_state(e.repo)
                assert (
                    _query(e.analytics, e.sup, start, end, e.clock().isoformat()),
                    _query(e.analytics, e.sup, start, end, e.clock().astimezone(TAIPEI).isoformat()),
                ) == snap_ok

        for tz in extra_offsets:
            for sep in ("T", " ", "t"):
                e = _make_m13_annual_env()
                e.clock.advance(300)
                f = replace(e.fact, due_at=e.NOW.replace(month=month), version=4, correction_reason="offset sep")
                register(e.s, f)
                ev = event(f)
                ev["due_at"] = f.due_at.astimezone(tz).isoformat(sep=sep)
                r = receive(e.s, e.caller, ev, "term-offset-4", 4)
                assert r.status == 200, (month, tz, sep, ev["due_at"])
                rec, m = _query(e.analytics, e.sup, start, end, e.clock().isoformat())
                assert (rec["total"], rec["gaps"], m["state"], m["denominator"]) == (1, [], "complete", "1"), (
                    month, tz, sep, ev["due_at"], rec, m,
                )

    # 2. Original (opened, 201) -> Correction (corrected, 200) -> Replay (existing, 200, new & same event_id)
    for month, open_zone, corr_zone, replay_tz in (
        (11, "Pacific/Chatham", "America/St_Johns", timezone(timedelta(hours=5, minutes=17))),
        (7, "America/St_Johns", "Pacific/Chatham", ZoneInfo("Pacific/Chatham")),
    ):
        e = _make_m13_annual_env()
        orig_due = e.NOW.replace(month=month)
        corr_due = orig_due - timedelta(days=2)
        orig_start, orig_end = f"2026-{month:02}-23", f"2026-{month:02}-24"
        corr_day = corr_due.astimezone(TAIPEI).date()
        corr_start, corr_end = corr_day.isoformat(), (corr_day + timedelta(days=1)).isoformat()

        f_open = replace(new_fact(), valid_from=orig_due - timedelta(days=30), due_at=orig_due, valid_until=e.NOW + timedelta(days=30), version=3)
        register(e.s, f_open)
        ev_open = event(f_open)
        ev_open["due_at"] = orig_due.astimezone(ZoneInfo(open_zone)).isoformat()
        r_open = receive(e.s, e.caller, ev_open, f"open-tz-{month}", 3)
        assert r_open.status == 201
        t_open = e.clock()
        rec_o, m_o = _query(e.analytics, e.sup, orig_start, orig_end, t_open.isoformat())
        assert (rec_o["total"], rec_o["gaps"], m_o["state"], m_o["denominator"]) == (1, [], "complete", "1")

        # Apply correction in another equivalent offset
        e.clock.advance(300)
        t_corr = e.clock()
        f_corr = replace(f_open, due_at=corr_due, version=4, correction_reason="shift due")
        register(e.s, f_corr)
        ev_corr = event(f_corr)
        ev_corr["due_at"] = corr_due.astimezone(ZoneInfo(corr_zone)).isoformat()
        assert receive(e.s, e.caller, ev_corr, f"corr-tz-{month}", 4).status == 200

        # Pre-correction snapshot keeps original due date; post-correction moves to corrected due date
        assert _query(e.analytics, e.sup, orig_start, orig_end, t_open.isoformat())[0]["total"] == 1
        assert _query(e.analytics, e.sup, orig_start, orig_end, t_open.isoformat())[0]["gaps"] == []
        assert _query(e.analytics, e.sup, corr_start, corr_end, t_corr.isoformat())[0]["total"] == 1
        assert _query(e.analytics, e.sup, corr_start, corr_end, t_corr.isoformat())[0]["gaps"] == []

        # Replay (existing, 200) with NEW event_id in different valid offset
        e.clock.advance(120)
        ev_replay_new = event(f_corr)
        ev_replay_new["due_at"] = corr_due.astimezone(replay_tz).isoformat()
        assert receive(e.s, e.caller, ev_replay_new, f"replay-new-{month}", 4).status == 200

        # Replay (existing, 200) with SAME event_id + new idempotency key
        e.clock.advance(120)
        assert receive(e.s, e.caller, ev_corr, f"replay-same-{month}", 4).status == 200

        t_after = e.clock()
        for as_of_dt in (t_after, t_after.astimezone(TAIPEI)):
            rec_r, m_r = _query(e.analytics, e.sup, corr_start, corr_end, as_of_dt.isoformat())
            assert (rec_r["total"], rec_r["gaps"], m_r["state"], m_r["denominator"]) == (1, [], "complete", "1")
        snap_before_rev = _query(e.analytics, e.sup, corr_start, corr_end, t_after.isoformat())
        _reverse_m13_state(e.repo)
        assert _query(e.analytics, e.sup, corr_start, corr_end, t_after.isoformat()) == snap_before_rev

        # Replay tamper rejection (request_sha256/payload_sha256 mismatch on existing receipt)
        st_bad_replay = deepcopy(e.repo.snapshot())
        bad_dt = corr_due + timedelta(microseconds=1)
        bad_req = {**ev_replay_new, "due_at": bad_dt.astimezone(replay_tz).isoformat(), "source_version": 4}
        bad_dig = canonical_hash(bad_req)
        r_key = (e.TENANT, "M13", "M02", ev_replay_new["event_id"])
        st_bad_replay.inbox[r_key] = replace(st_bad_replay.inbox[r_key], payload_sha256=bad_dig)
        for ik, irec in list(st_bad_replay.idempotency.items()):
            if irec.operation == "receive_annual_review_due" and irec.response_value.get("event_id") == ev_replay_new["event_id"]:
                st_bad_replay.idempotency[ik] = replace(irec, request_sha256=bad_dig)
        e.repo.replace_for_test(st_bad_replay)
        rec_br, m_br = _query(e.analytics, e.sup, corr_start, corr_end, t_after.isoformat())
        assert rec_br["gaps"] == [OBLIGATION_CORRECTION_GAP] and rec_br["total"] == 0
        assert m_br["state"] == "unavailable" and m_br["denominator"] is None

    # 3. Mixed denominator in both Nov (+13:45) and Jul (-02:30): complete -> fulfilled -> tamper one
    for month, frac_zone in ((11, "Pacific/Chatham"), (7, "America/St_Johns")):
        start, end = f"2026-{month:02}-23", f"2026-{month:02}-24"
        e = _make_m13_annual_env()
        e.clock.advance(300)
        due = e.NOW.replace(month=month)
        f1 = replace(e.fact, due_at=due, version=4, correction_reason="utc corr")
        register(e.s, f1)
        ev1 = event(f1)
        ev1["due_at"] = due.astimezone(ZoneInfo("Asia/Taipei")).isoformat()
        assert receive(e.s, e.caller, ev1, f"mix-one-{month}", 4).status == 200

        f2 = replace(new_fact(), valid_from=due - timedelta(days=30), due_at=due, valid_until=e.NOW + timedelta(days=30), version=3)
        register(e.s, f2)
        ev2 = event(f2)
        ev2["due_at"] = due.astimezone(ZoneInfo(frac_zone)).isoformat()
        r2 = receive(e.s, e.caller, ev2, f"mix-two-{month}", 3)
        assert r2.status == 201
        c2_id = r2.data["case_id"]
        t_mix = e.clock()

        for as_of_dt in (t_mix, t_mix.astimezone(TAIPEI)):
            rec_m, m_m = _query(e.analytics, e.sup, start, end, as_of_dt.isoformat())
            assert (rec_m["total"], rec_m["gaps"], m_m["state"], m_m["denominator"]) == (2, [], "complete", "2")

        # Fulfill case 2 (the fractional-offset obligation)
        st_ful = deepcopy(e.repo.snapshot())
        ful_id = str(uuid4())
        st_ful.fulfillments[(e.TENANT, ful_id)] = FulfillmentRecord(
            id=ful_id, tenant_id=e.TENANT, case_id=c2_id,
            contract_id=f2.contract_id, contract_service_id=f2.contract_service_id,
            entitlement_id=f2.entitlement_id, actor_id=e.analyst.actor_id,
            occurred_at=t_mix, recorded_at=t_mix, minutes_spent=30,
            outcome="review_completed", outcome_summary="合成完成",
            publication_id=None, report_version_id=None, version=1,
        )
        e.repo.replace_for_test(st_ful)
        for as_of_dt in (t_mix, t_mix.astimezone(TAIPEI)):
            rec_f, m_f = _query(e.analytics, e.sup, start, end, as_of_dt.isoformat())
            assert (rec_f["total"], rec_f["gaps"], m_f["state"], m_f["numerator"], m_f["denominator"]) == (
                2, [], "complete", "1", "2",
            )

        snap_mixed = deepcopy(e.repo.snapshot())
        _reverse_m13_state(e.repo)
        rec_fr, m_fr = _query(e.analytics, e.sup, start, end, t_mix.isoformat())
        assert (rec_fr["total"], rec_fr["gaps"], m_fr["state"], m_fr["numerator"], m_fr["denominator"]) == (
            2, [], "complete", "1", "2",
        )

        # Tamper case 1 correction by +1us -> total drops to 1, gaps=[OBLIGATION_CORRECTION_GAP], unavailable/None
        st_tm = deepcopy(snap_mixed)
        st_tm.cases[(e.TENANT, e.case_id)].annual_review.corrections = [
            (ev1["event_id"], replace(f1, due_at=due + timedelta(microseconds=1))),
        ]
        e.repo.replace_for_test(st_tm)
        for as_of_dt in (t_mix, t_mix.astimezone(TAIPEI)):
            rec_tm, m_tm = _query(e.analytics, e.sup, start, end, as_of_dt.isoformat())
            assert rec_tm["total"] == 1 and rec_tm["gaps"] == [OBLIGATION_CORRECTION_GAP]
            assert m_tm["state"] == "unavailable" and m_tm["denominator"] is None

    # 4. Non-zero microseconds with +13:45 / -02:30 (pass) & off-by +/-1us/+1s/+1m/+1h + uppercase digest (reject)
    for month, zone, wire_due, target_dt in (
        (11, "Pacific/Chatham", "2026-11-23T14:47:03.123456+13:45", datetime(2026, 11, 23, 1, 2, 3, 123456, tzinfo=UTC)),
        (11, "Pacific/Chatham", "2026-11-23T14:47:03.12+13:45", datetime(2026, 11, 23, 1, 2, 3, 120000, tzinfo=UTC)),
        (7, "America/St_Johns", "2026-07-22T22:32:03.120000000-02:30", datetime(2026, 7, 23, 1, 2, 3, 120000, tzinfo=UTC)),
    ):
        start, end = f"2026-{month:02}-23", f"2026-{month:02}-24"
        e = _make_m13_annual_env()
        e.clock.advance(300)
        f = replace(e.fact, due_at=target_dt, version=4, correction_reason="frac tz")
        register(e.s, f)
        ev = event(f)
        ev["due_at"] = wire_due
        assert receive(e.s, e.caller, ev, "frac-tz-ok", 4).status == 200
        rec, m = _query(e.analytics, e.sup, start, end, e.clock().isoformat())
        assert (rec["total"], rec["gaps"], m["state"], m["denominator"]) == (1, [], "complete", "1"), (wire_due, rec, m)

        base_st = deepcopy(e.repo.snapshot())
        for delta in (
            timedelta(microseconds=1),
            timedelta(microseconds=-1),
            timedelta(seconds=1),
            timedelta(minutes=1),
            timedelta(hours=1),
        ):
            st_bad = deepcopy(base_st)
            st_bad.cases[(e.TENANT, e.case_id)].annual_review.corrections = [
                (ev["event_id"], replace(f, due_at=target_dt + delta)),
            ]
            e.repo.replace_for_test(st_bad)
            rb, mb = _query(e.analytics, e.sup, start, end, e.clock().isoformat())
            assert rb["total"] == 0 and rb["gaps"] == [OBLIGATION_CORRECTION_GAP], (wire_due, delta, rb)
            assert mb["state"] == "unavailable" and mb["denominator"] is None

        # Uppercase hex digest must be rejected
        st_upper = deepcopy(base_st)
        ik = (e.TENANT, "M13", "M02", ev["event_id"])
        st_upper.inbox[ik] = replace(st_upper.inbox[ik], payload_sha256=st_upper.inbox[ik].payload_sha256.upper())
        e.repo.replace_for_test(st_upper)
        ru, mu = _query(e.analytics, e.sup, start, end, e.clock().isoformat())
        assert ru["total"] == 0 and ru["gaps"] == [OBLIGATION_CORRECTION_GAP]
        assert mu["state"] == "unavailable" and mu["denominator"] is None

    # Tampered original due_at with +13:45 offset must fail closed
    e_orig = _make_m13_annual_env()
    orig_due = e_orig.NOW.replace(month=11)
    f_o = replace(new_fact(), valid_from=orig_due - timedelta(days=30), due_at=orig_due, valid_until=orig_due + timedelta(days=30), version=3)
    register(e_orig.s, f_o)
    ev_o = event(f_o)
    ev_o["due_at"] = orig_due.astimezone(ZoneInfo("Pacific/Chatham")).isoformat()
    ro = receive(e_orig.s, e_orig.caller, ev_o, "orig-chatham-3", 3)
    assert ro.status == 201
    st_ot = deepcopy(e_orig.repo.snapshot())
    st_ot.cases[(e_orig.TENANT, ro.data["case_id"])].annual_review = replace(
        st_ot.cases[(e_orig.TENANT, ro.data["case_id"])].annual_review,
        original=replace(f_o, due_at=orig_due + timedelta(seconds=1)),
    )
    e_orig.repo.replace_for_test(st_ot)
    r_ot, m_ot = _query(e_orig.analytics, e_orig.sup, "2026-11-23", "2026-11-24", e_orig.clock().isoformat())
    assert r_ot["total"] == 0 and r_ot["gaps"] == [OBLIGATION_CORRECTION_GAP]
    assert m_ot["state"] == "unavailable" and m_ot["denominator"] is None

    # 5. Cross-tenant isolation + same-tenant Direction 2B other_case with +13:45 correction
    e_dir = _make_m13_annual_env()
    e_dir.clock.advance(300)
    t_dir = e_dir.clock()
    st_dir = deepcopy(e_dir.repo.snapshot())
    own_orig = e_dir.fact

    # Same-tenant other_case sharing obligation_id (different contract_id/cycle_id) with +13:45 correction
    other_cid = str(uuid4())
    other_orig = replace(own_orig, contract_id=str(uuid4()), cycle_id=str(uuid4()))
    other_corr_fact = replace(other_orig, version=4, correction_reason="other case chatham")
    other_corr_ev = str(uuid4())
    other_corr_req = {
        "contract_id": other_corr_fact.contract_id,
        "obligation_id": other_corr_fact.obligation_id,
        "cycle_id": other_corr_fact.cycle_id,
        "due_at": other_corr_fact.due_at.astimezone(ZoneInfo("Pacific/Chatham")).isoformat(),
        "event_id": other_corr_ev,
        "source_version": 4,
    }
    other_dig = canonical_hash(other_corr_req)
    st_dir.cases[(e_dir.TENANT, other_cid)] = replace(
        st_dir.cases[(e_dir.TENANT, e_dir.case_id)],
        id=other_cid,
        contract_id=other_orig.contract_id,
        subject="same-tenant-shared-ob-id",
        annual_review=AnnualReview(other_orig, str(uuid4()), corrections=[(other_corr_ev, other_corr_fact)]),
        version=2,
        updated_at=t_dir,
    )
    st_dir.inbox[(e_dir.TENANT, "M13", "M02", other_corr_ev)] = InboxReceipt(
        e_dir.TENANT, "M13", "M02", other_corr_ev, "contract.annual_review_due",
        other_dig, other_orig.obligation_id, 4, "applied", "corrected", t_dir,
    )
    # Cross-tenant tampered receipt with same obligation_id using -02:30 must NOT pollute TENANT
    xt_ev = str(uuid4())
    st_dir.inbox[(OTHER_TENANT, "M13", "M02", xt_ev)] = InboxReceipt(
        OTHER_TENANT, "M13", "M02", xt_ev, "contract.annual_review_due",
        "f" * 64, own_orig.obligation_id, 4, "applied", "corrected", t_dir,
    )
    e_dir.repo.replace_for_test(st_dir)
    # Verify case 1 (own_orig) is NOT falsely flagged by same-tenant other_case or OTHER_TENANT receipt.
    # (other_case has no opened receipt for its own orig, so query total==1/complete by giving other_case a valid opened receipt)
    st_dir2 = deepcopy(e_dir.repo.snapshot())
    o_open_ev = st_dir2.cases[(e_dir.TENANT, other_cid)].annual_review.event_id
    o_open_req = {
        "contract_id": other_orig.contract_id,
        "obligation_id": other_orig.obligation_id,
        "cycle_id": other_orig.cycle_id,
        "due_at": other_orig.due_at.astimezone(ZoneInfo("Pacific/Chatham")).isoformat(),
        "event_id": o_open_ev,
        "source_version": other_orig.version,
    }
    o_open_dig = canonical_hash(o_open_req)
    st_dir2.inbox[(e_dir.TENANT, "M13", "M02", o_open_ev)] = InboxReceipt(
        e_dir.TENANT, "M13", "M02", o_open_ev, "contract.annual_review_due",
        o_open_dig, other_orig.obligation_id, other_orig.version, "applied", "opened", e_dir.NOW,
    )
    st_dir2.idempotency[(e_dir.TENANT, str(uuid4()), "receive_annual_review_due", "other-case-corr-4")] = IdempotencyReceipt(
        e_dir.TENANT, str(uuid4()), "receive_annual_review_due", "other-case-corr-4",
        other_dig, 200,
        {
            "case_id": other_cid, "event_id": other_corr_ev,
            "obligation_id": other_orig.obligation_id, "cycle_id": other_orig.cycle_id,
            "source_version": 4, "initial_due_at": e_dir.wire_time(other_orig.due_at), "version": 2,
        },
        None, t_dir,
    )
    e_dir.repo.replace_for_test(st_dir2)
    rec_d, m_d = _query(e_dir.analytics, e_dir.sup, "2026-11-22", "2026-11-23", t_dir.isoformat())
    assert (rec_d["total"], rec_d["gaps"], m_d["state"], m_d["denominator"]) == (2, [], "complete", "2")
    # Also test Direction 2B fallback (without idempotency receipt on other_case)
    st_dir3 = deepcopy(st_dir2)
    st_dir3.idempotency = {
        k: v for k, v in st_dir3.idempotency.items() if v.response_value.get("event_id") != other_corr_ev
    }
    e_dir.repo.replace_for_test(st_dir3)
    from modules.analytics.module_facts import _inspect_annual_review_corrections
    assert _inspect_annual_review_corrections(
        st_dir3, e_dir.TENANT, st_dir3.cases[(e_dir.TENANT, e_dir.case_id)],
    ) == ([], False, None)


def test_g12a_g12b_historical_case_category_reclassification_and_missing_proof():
    """PR #632 follow-up: later M13 reclassification must not rewrite prior complaint_rate or FCR category."""
    from copy import deepcopy
    from modules.service_cases.domain import AuditEvent, IdempotencyReceipt
    from tests.modules.service_cases.conftest import NOTICE_EVIDENCE, OTHER_TENANT, create_case, log_outbound_notice

    e = _make_m13_annual_env()
    cid = create_case(e.s, e.agent, "category-billing-issue", category="billing").data["id"]
    version = log_outbound_notice(e.m13, e.agent, cid, 1, "category-first-notice")
    e.s.resolve_service_case(e.agent, cid, {
        "resolution_code": "fixed", "resolution_summary": "合成帳務說明",
        "customer_notice_evidence_id": NOTICE_EVIDENCE,
    }, expected_version=version, idempotency_key="category-resolve-01")

    def read(metric, at):
        period = ("2026-11-23", "2026-11-24", "module_data", at.isoformat())
        overview = index(e.analytics.view(e.sup, *period))[metric]
        records = e.analytics.records(e.sup, metric, *period, None, 0, 100)["records"]
        return overview, next(r for r in records if r["id"] == cid)

    original = read("complaint_rate", e.NOW)
    first = read("first_contact_resolution_rate", e.NOW)
    assert original[0]["numerator"] == "0" and original[0]["denominator"] == "2"
    assert original[1]["context"]["category"] == "billing" and original[1]["sources"][0]["version"] == "3"
    assert first[0]["numerator"] == "1" and first[1]["context"]["category"] == "billing"

    e.clock.advance(60)
    e.s.reopen_service_case(e.agent, cid, {"reason_code": "same_problem"},
                            expected_version=3, idempotency_key="category-reopen-01")
    e.clock.advance(60)
    t_reclass = e.clock()
    if hasattr(e.s, "save_case_progress"):
        e.s.save_case_progress(e.agent, cid, {
            "note": "合成客戶表示不服處置", "next_step": "轉獨立處理", "category": "complaint",
        }, expected_version=4, idempotency_key="category-change-01")
    else:
        # Older M13 lacks save_case_progress. Model only the later source snapshot.
        state = deepcopy(e.repo.snapshot())
        current = state.cases[(e.TENANT, cid)]
        current.category, current.version, current.updated_at = "complaint", 5, t_reclass
        e.repo.replace_for_test(state)

    # Current cutoff reflects complaint (1/2); historical NOW preserves billing (0/2) and FCR billing!
    assert read("complaint_rate", t_reclass)[0]["numerator"] == "1"
    assert read("complaint_rate", t_reclass)[1]["context"]["category"] == "complaint"
    assert read("complaint_rate", e.NOW) == original
    assert read("complaint_rate", e.NOW.astimezone(TAIPEI)) == original
    assert read("first_contact_resolution_rate", e.NOW) == first
    assert read("first_contact_resolution_rate", e.NOW.astimezone(TAIPEI)) == first

    base_reclass = deepcopy(e.repo.snapshot())
    _reverse_m13_state(e.repo)
    assert read("complaint_rate", e.NOW) == original
    assert read("first_contact_resolution_rate", e.NOW) == first
    e.repo.replace_for_test(base_reclass)

    # Synthetic save_case_progress receipt at v5 + later v6 mutation after cutoff
    st_prog = deepcopy(base_reclass)
    t_v6 = t_reclass + timedelta(seconds=60)
    cur_prog = st_prog.cases[(e.TENANT, cid)]
    cur_prog.version, cur_prog.updated_at = 6, t_v6
    st_prog.idempotency[(e.TENANT, e.agent.actor_id, "save_case_progress", "syn-prog-5")] = IdempotencyReceipt(
        e.TENANT, e.agent.actor_id, "save_case_progress", "syn-prog-5",
        "1" * 64, 200,
        {
            "id": cid, "tenant_id": e.TENANT, "version": 5, "state": "reopened",
            "category": "complaint", "updated_at": e.wire_time(t_reclass),
        },
        None, t_reclass,
    )
    e.repo.replace_for_test(st_prog)
    assert read("complaint_rate", t_reclass)[0]["numerator"] == "1"
    assert read("complaint_rate", t_reclass)[1]["context"]["category"] == "complaint"
    assert read("complaint_rate", e.NOW) == original

    from modules.analytics.module_facts import CASE_CATEGORY_GAP

    # Damaged historical classification #1: resolve receipt category=None
    st_dmg1 = deepcopy(base_reclass)
    for key, receipt in list(st_dmg1.idempotency.items()):
        if receipt.operation == "resolve_service_case" and receipt.response_value.get("id") == cid:
            st_dmg1.idempotency[key] = replace(receipt, response_value={**receipt.response_value, "category": None})
    e.repo.replace_for_test(st_dmg1)
    overview, diagnostic = read("complaint_rate", e.NOW)
    assert overview["state"] == "unavailable" and overview["numerator"] is None
    assert overview["gaps"] == [CASE_CATEGORY_GAP]
    assert diagnostic["state"] == "diagnostic" and diagnostic["outcome"] is None
    assert diagnostic["context"]["category"] is None
    assert read("first_contact_resolution_rate", e.NOW)[1]["context"]["category"] is None

    # Damaged historical classification #2: audited save_case_progress WITHOUT receipt at v2 <= cutoff
    st_dmg2 = deepcopy(base_reclass)
    st_dmg2.audit_events.append(AuditEvent(
        id=str(uuid4()), tenant_id=e.TENANT, actor_id=e.agent.actor_id, purpose="operations",
        action="m13.save_case_progress", aggregate_type="service_case", aggregate_id=cid,
        aggregate_version=2, correlation_id=str(uuid4()), result="succeeded", reason_code=None,
        recorded_at=e.NOW,
    ))
    st_dmg2.idempotency = {
        k: v for k, v in st_dmg2.idempotency.items()
        if not (v.operation == "resolve_service_case" and v.response_value.get("id") == cid)
    }
    e.repo.replace_for_test(st_dmg2)
    ov2, dg2 = read("complaint_rate", e.NOW)
    assert ov2["state"] == "unavailable" and ov2["gaps"] == [CASE_CATEGORY_GAP]
    assert dg2["state"] == "diagnostic" and dg2["context"]["category"] is None

    # Damaged historical classification #3: conflicting v1 idempotency vs outbox category
    e_c = _make_m13_annual_env()
    c_id2 = create_case(e_c.s, e_c.agent, "conflict-cat-case", category="billing").data["id"]
    e_c.clock.advance(60)
    st_cf = deepcopy(e_c.repo.snapshot())
    cur_cf = st_cf.cases[(e_c.TENANT, c_id2)]
    cur_cf.category, cur_cf.version, cur_cf.updated_at = "complaint", 2, e_c.clock()
    for ok, oev in list(st_cf.outbox.items()):
        if oev.aggregate_id == c_id2 and oev.event_type == "support.case_opened":
            st_cf.outbox[ok] = replace(oev, payload={**oev.payload, "category": "complaint"})
    e_c.repo.replace_for_test(st_cf)
    p_cf = ("2026-11-23", "2026-11-24", "module_data", e_c.NOW.isoformat())
    ov_cf = index(e_c.analytics.view(e_c.sup, *p_cf))["complaint_rate"]
    dg_cf = next(r for r in e_c.analytics.records(e_c.sup, "complaint_rate", *p_cf, None, 0, 100)["records"] if r["id"] == c_id2)
    assert ov_cf["state"] == "unavailable" and ov_cf["gaps"] == [CASE_CATEGORY_GAP]
    assert dg_cf["state"] == "diagnostic" and dg_cf["context"]["category"] is None

    # Outbox fallback when v1 create_service_case receipt is removed (no reclassification)
    st_ob = deepcopy(e_c.repo.snapshot())
    st_ob.idempotency = {
        k: v for k, v in st_ob.idempotency.items()
        if not (v.operation == "create_service_case" and v.response_value.get("id") == c_id2)
    }
    for ok, oev in list(st_ob.outbox.items()):
        if oev.aggregate_id == c_id2 and oev.event_type == "support.case_opened":
            st_ob.outbox[ok] = replace(oev, payload={**oev.payload, "category": "billing"})
    e_c.repo.replace_for_test(st_ob)
    ov_ob = index(e_c.analytics.view(e_c.sup, *p_cf))["complaint_rate"]
    rc_ob = next(r for r in e_c.analytics.records(e_c.sup, "complaint_rate", *p_cf, None, 0, 100)["records"] if r["id"] == c_id2)
    assert ov_ob["state"] == "complete" and ov_ob["numerator"] == "0" and ov_ob["gaps"] == []
    assert rc_ob["context"]["category"] == "billing"

    # Cross-tenant isolation: OTHER_TENANT receipts/outbox/audit with same cid must not pollute TENANT
    st_xt = deepcopy(base_reclass)
    st_xt.idempotency[(OTHER_TENANT, str(uuid4()), "save_case_progress", "xt-prog")] = IdempotencyReceipt(
        OTHER_TENANT, str(uuid4()), "save_case_progress", "xt-prog",
        "9" * 64, 200,
        {"id": cid, "tenant_id": OTHER_TENANT, "version": 3, "state": "resolved", "category": "complaint", "updated_at": e.wire_time(e.NOW)},
        None, e.NOW,
    )
    st_xt.audit_events.append(AuditEvent(
        id=str(uuid4()), tenant_id=OTHER_TENANT, actor_id=str(uuid4()), purpose="operations",
        action="m13.save_case_progress", aggregate_type="service_case", aggregate_id=cid,
        aggregate_version=3, correlation_id=str(uuid4()), result="succeeded", reason_code=None,
        recorded_at=e.NOW,
    ))
    e.repo.replace_for_test(st_xt)
    assert read("complaint_rate", e.NOW) == original
    assert read("first_contact_resolution_rate", e.NOW) == first


def test_g12c_obligation_receipt_port_raw_canonical_and_tamper_guards():
    """PR #632 R12 (9e8ecfaf): verify unrecoverable M13 UUID casing and >9-digit fractional seconds via receipt port."""
    from copy import deepcopy
    from uuid import UUID
    from zoneinfo import ZoneInfo
    from modules.analytics.domain import (
        ANNUAL_REVIEW_CANONICAL_DIGEST_V1,
        AnnualReviewReceiptEvidence,
        canonical_annual_review_digest_v1,
    )
    from modules.analytics.module_facts import (
        OBLIGATION_CORRECTION_GAP,
        _inspect_annual_review_corrections,
        _m13_case_at_cutoff,
    )
    from modules.service_cases.annual_review import AnnualReview
    from modules.service_cases.domain import IdempotencyReceipt, InboxReceipt, canonical_hash
    from modules.service_cases.fulfillment import FulfillmentRecord
    from tests.modules.service_cases.conftest import OTHER_TENANT
    from tests.modules.service_cases.test_ux5_annual_review import event, new_fact, receive, register

    class _SyntheticAnnualReviewReceiptPort:
        def __init__(self, *, raise_exc: Exception | None = None):
            self.records: dict[tuple[str, str, str], AnnualReviewReceiptEvidence] = {}
            self.raise_exc = raise_exc

        def read(self, tenant: str, event_id: str, raw_payload_sha256: str) -> AnnualReviewReceiptEvidence | None:
            if self.raise_exc is not None:
                raise self.raise_exc
            return self.records.get((tenant, event_id, raw_payload_sha256))

        def record_receive(
            self,
            env,
            raw_body: dict,
            expected_version: int,
            *,
            mode: str,
            idempotency_key: str,
            recorded_at: datetime | None = None,
            source_version: str = "m13-receipt-provider-v1",
        ):
            r = receive(env.s, env.caller, raw_body, idempotency_key, expected_version)
            assert r.status in (200, 201), (raw_body, r.status, r.data)
            norm_event_id = str(UUID(raw_body["event_id"]))
            raw_request = {**raw_body, "source_version": expected_version}
            raw_sha = canonical_hash(raw_request)
            due_dt = datetime.fromisoformat(raw_body["due_at"].replace("Z", "+00:00"))
            canon_sha = canonical_annual_review_digest_v1(
                event_id=norm_event_id,
                contract_id=raw_body["contract_id"],
                obligation_id=raw_body["obligation_id"],
                cycle_id=raw_body["cycle_id"],
                due_at=due_dt,
                source_version=expected_version,
            )
            ts = recorded_at if recorded_at is not None else env.clock()
            ev_obj = AnnualReviewReceiptEvidence(
                tenant=env.TENANT,
                event_id=norm_event_id,
                recorded_at=ts,
                source_version=source_version,
                raw_payload_sha256=raw_sha,
                raw_request=raw_request if mode in ("raw", "both") else None,
                canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1 if mode in ("canonical", "both") else None,
                canonical_sha256=canon_sha if mode in ("canonical", "both") else None,
            )
            self.records[(env.TENANT, norm_event_id, raw_sha)] = ev_obj
            return r, norm_event_id, raw_sha, raw_request, canon_sha

    def _with_receipt_port(e, port):
        world = SimpleNamespace(modules={"M13": e.s}, tenant_id=e.TENANT)
        facts = ModuleFacts(lambda: world, policy=UX5_EXTENDED_POLICY, annual_review_receipt_source=port)
        return AnalyticsService(facts, None, clock=e.clock, policy=UX5_EXTENDED_POLICY)

    def _query(svc, sup, start: str, end: str, as_of: str):
        recs = svc.records(sup, "obligation_completion_rate", start, end, "module_data", as_of, None, 0, 100)
        view_m = index(svc.view(sup, start, end, "module_data", as_of))["obligation_completion_rate"]
        if not recs["gaps"]:
            assert view_m["observations"] == recs["total"]
            assert view_m["denominator"] == str(recs["total"])
        else:
            assert view_m["state"] == "unavailable"
            assert view_m["denominator"] is None
        return recs, view_m

    # 1. Codex2 7-row regression matrix + combined row 8 across raw/canonical/both modes
    uid = "abcdefab-1234-4abc-8def-abcdefabcdef"
    matrix = [
        ("lower_event_id", lambda ev: {**ev, "event_id": uid}),
        ("upper_event_id", lambda ev: {**ev, "event_id": uid.upper()}),
        ("mixed_event_id", lambda ev: {**ev, "event_id": "A" + uid[1:]}),
        ("10_digit_frac", lambda ev: {**ev, "event_id": uid, "due_at": "2026-11-23T01:02:03.0000000000Z"}),
        ("upper_contract_id", lambda ev: {**ev, "event_id": uid, "contract_id": ev["contract_id"].upper()}),
        ("upper_cycle_id", lambda ev: {**ev, "event_id": uid, "cycle_id": ev["cycle_id"].upper()}),
        ("upper_obligation_id", lambda ev: {**ev, "event_id": uid, "obligation_id": ev["obligation_id"].upper()}),
        (
            "combined_non_canonical",
            lambda ev: {
                "event_id": "A" + uid[1:],
                "contract_id": ev["contract_id"].upper(),
                "obligation_id": "{" + ev["obligation_id"].upper() + "}",
                "cycle_id": ev["cycle_id"].replace("-", ""),
                "due_at": "2026-11-23T14:47:03.000000000000+13:45",
            },
        ),
    ]
    for label, transform in matrix:
        e = _make_m13_annual_env()
        e.clock.advance(300)
        f = replace(e.fact, due_at=e.NOW, version=4, correction_reason="correct date")
        register(e.s, f)
        ev = transform(event(f))
        port_raw = _SyntheticAnnualReviewReceiptPort()
        port_canon = _SyntheticAnnualReviewReceiptPort()
        port_both = _SyntheticAnnualReviewReceiptPort()
        r, norm_eid, raw_sha, raw_req, canon_sha = port_raw.record_receive(
            e, ev, 4, mode="raw", idempotency_key="term-correction-4",
        )
        assert r.status == 200 and r.data["event_id"] == uid, (label, r.status, r.data)
        port_canon.records[(e.TENANT, norm_eid, raw_sha)] = AnnualReviewReceiptEvidence(
            tenant=e.TENANT, event_id=norm_eid, recorded_at=e.clock(),
            source_version="m13-receipt-provider-v1", raw_payload_sha256=raw_sha,
            canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256=canon_sha,
        )
        port_both.records[(e.TENANT, norm_eid, raw_sha)] = AnnualReviewReceiptEvidence(
            tenant=e.TENANT, event_id=norm_eid, recorded_at=e.clock(),
            source_version="m13-receipt-provider-v1", raw_payload_sha256=raw_sha,
            raw_request=raw_req,
            canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256=canon_sha,
        )
        # Without receipt port: only row 1 passes; rows 2-8 fail closed.
        rec_np, vm_np = _query(e.analytics, e.sup, "2026-11-23", "2026-11-24", e.clock().isoformat())
        if label == "lower_event_id":
            assert (rec_np["total"], rec_np["gaps"], vm_np["state"], vm_np["denominator"]) == (1, [], "complete", "1")
        else:
            assert (rec_np["total"], rec_np["gaps"], vm_np["state"], vm_np["denominator"]) == (
                0, [OBLIGATION_CORRECTION_GAP], "unavailable", None,
            ), (label, rec_np, vm_np)

        # With receipt port in raw, canonical, and both modes: all 8 pass in UTC/Taipei and after store reverse.
        for mode_name, port in (("raw", port_raw), ("canonical", port_canon), ("both", port_both)):
            svc = _with_receipt_port(e, port)
            for as_of_dt in (e.clock(), e.clock().astimezone(TAIPEI)):
                rec_ok, vm_ok = _query(svc, e.sup, "2026-11-23", "2026-11-24", as_of_dt.isoformat())
                assert (rec_ok["total"], rec_ok["gaps"], vm_ok["state"], vm_ok["denominator"]) == (
                    1, [], "complete", "1",
                ), (label, mode_name, as_of_dt.isoformat(), rec_ok, vm_ok)
        _reverse_m13_state(e.repo)
        for mode_name, port in (("raw", port_raw), ("canonical", port_canon), ("both", port_both)):
            svc = _with_receipt_port(e, port)
            rec_rev, vm_rev = _query(svc, e.sup, "2026-11-23", "2026-11-24", e.clock().isoformat())
            assert (rec_rev["total"], rec_rev["gaps"], vm_rev["state"], vm_rev["denominator"]) == (
                1, [], "complete", "1",
            ), (label, mode_name, rec_rev, vm_rev)

    # 2. Full lifecycle (open -> correction -> replay new/same event_id -> pre/post cutoffs -> mixed denom)
    for mode, open_zone, corr_frac_suffix in (
        ("raw", "America/St_Johns", "0000000000Z"),
        ("canonical", "Pacific/Chatham", "000000000000Z"),
    ):
        e = _make_m13_annual_env()
        port = _SyntheticAnnualReviewReceiptPort()
        svc = _with_receipt_port(e, port)
        orig_due = e.NOW
        corr_due = orig_due - timedelta(days=2)
        orig_day = orig_due.astimezone(TAIPEI).date()
        corr_day = corr_due.astimezone(TAIPEI).date()
        orig_s, orig_e = orig_day.isoformat(), (orig_day + timedelta(days=1)).isoformat()
        corr_s, corr_e = corr_day.isoformat(), (corr_day + timedelta(days=1)).isoformat()

        f_open = replace(
            new_fact(),
            valid_from=orig_due - timedelta(days=30),
            due_at=orig_due,
            valid_until=e.NOW + timedelta(days=30),
            version=3,
        )
        register(e.s, f_open)
        ev_open_base = event(f_open)
        open_dt_local = orig_due.astimezone(ZoneInfo(open_zone))
        open_due_wire = open_dt_local.replace(microsecond=0).isoformat(timespec="seconds")
        open_due_wire = open_due_wire[:-6] + ".0000000000" + open_due_wire[-6:]
        ev_open = {
            "event_id": "A" + ev_open_base["event_id"][1:].upper(),
            "contract_id": ev_open_base["contract_id"].upper(),
            "obligation_id": ev_open_base["obligation_id"],
            "cycle_id": ev_open_base["cycle_id"],
            "due_at": open_due_wire,
        }
        r_open, _, _, _, _ = port.record_receive(e, ev_open, 3, mode=mode, idempotency_key=f"lc-open-{mode}")
        assert r_open.status == 201
        lc_cid = r_open.data["case_id"]
        t_open = e.clock()

        # Without port, open case fails closed; with port, open case is complete.
        assert _query(e.analytics, e.sup, orig_s, orig_e, t_open.isoformat())[0]["gaps"] == [OBLIGATION_CORRECTION_GAP]
        assert _query(svc, e.sup, orig_s, orig_e, t_open.isoformat())[0]["total"] == 1

        # Correction with uppercase obligation_id, mixed event_id, and >=10 fractional digits
        e.clock.advance(300)
        t_corr = e.clock()
        f_corr = replace(f_open, due_at=corr_due, version=4, correction_reason="shift due")
        register(e.s, f_corr)
        ev_corr_base = event(f_corr)
        corr_utc_sec = corr_due.astimezone(UTC).replace(microsecond=0, tzinfo=None).isoformat(timespec="seconds")
        ev_corr = {
            "event_id": "B" + ev_corr_base["event_id"][1:].upper(),
            "contract_id": ev_corr_base["contract_id"],
            "obligation_id": ev_corr_base["obligation_id"].upper(),
            "cycle_id": ev_corr_base["cycle_id"],
            "due_at": f"{corr_utc_sec}.{corr_frac_suffix}",
        }
        port.record_receive(e, ev_corr, 4, mode=mode, idempotency_key=f"lc-corr-{mode}")

        # Pre-cutoff snapshot keeps original day despite later correction evidence recorded_at=t_corr > t_open
        for as_of_dt in (t_open, t_open.astimezone(TAIPEI)):
            ro, vo = _query(svc, e.sup, orig_s, orig_e, as_of_dt.isoformat())
            rc, vc = _query(svc, e.sup, corr_s, corr_e, as_of_dt.isoformat())
            assert (ro["total"], ro["gaps"], vo["state"], vo["denominator"]) == (1, [], "complete", "1")
            assert (rc["total"], rc["gaps"], vc["state"], vc["denominator"]) == (0, [], "unavailable", "0")

        # Post-cutoff snapshot moves to corrected day and _m13_case_at_cutoff reconstructs version consistently
        for as_of_dt in (t_corr, t_corr.astimezone(TAIPEI)):
            rc, vc = _query(svc, e.sup, corr_s, corr_e, as_of_dt.isoformat())
            ro, _ = _query(svc, e.sup, orig_s, orig_e, as_of_dt.isoformat())
            assert (rc["total"], rc["gaps"], vc["state"], vc["denominator"]) == (1, [], "complete", "1")
            assert (ro["total"], ro["gaps"]) == (0, [])
        st_lc = e.repo.snapshot()
        assert _m13_case_at_cutoff(
            st_lc, e.TENANT, st_lc.cases[(e.TENANT, lc_cid)], t_open, receipt_source=port,
        ) == (1, "new", "contract")
        assert _m13_case_at_cutoff(
            st_lc, e.TENANT, st_lc.cases[(e.TENANT, lc_cid)], t_corr, receipt_source=port,
        ) == (2, "new", "contract")

        # Replay (existing, 200) with NEW uppercase event_id + 10-digit fractional due_at
        e.clock.advance(120)
        ev_replay_new = {
            "event_id": str(uuid4()).upper(),
            "contract_id": ev_corr_base["contract_id"],
            "obligation_id": ev_corr_base["obligation_id"],
            "cycle_id": ev_corr_base["cycle_id"],
            "due_at": f"{corr_utc_sec}.0000000000Z",
        }
        r_rep_new, rep_norm_eid, rep_raw_sha, _, _ = port.record_receive(
            e, ev_replay_new, 4, mode=mode, idempotency_key=f"lc-replay-new-{mode}",
        )
        assert r_rep_new.status == 200

        # Replay (existing, 200) with SAME event_id + new idempotency key
        e.clock.advance(120)
        r_rep_same = receive(e.s, e.caller, ev_corr, f"lc-replay-same-{mode}", 4)
        assert r_rep_same.status == 200
        t_after = e.clock()

        for as_of_dt in (t_open, t_open.astimezone(TAIPEI)):
            assert _query(svc, e.sup, orig_s, orig_e, as_of_dt.isoformat())[0]["total"] == 1
        for as_of_dt in (t_corr, t_after, t_after.astimezone(TAIPEI)):
            rr, vr = _query(svc, e.sup, corr_s, corr_e, as_of_dt.isoformat())
            assert (rr["total"], rr["gaps"], vr["state"], vr["denominator"]) == (1, [], "complete", "1")
        snap_before_rev = _query(svc, e.sup, corr_s, corr_e, t_after.isoformat())
        _reverse_m13_state(e.repo)
        assert _query(svc, e.sup, corr_s, corr_e, t_after.isoformat()) == snap_before_rev

        # Missing provider evidence for uppercase existing replay -> fail closed
        port_missing_replay = _SyntheticAnnualReviewReceiptPort()
        port_missing_replay.records = {
            k: v for k, v in port.records.items() if k != (e.TENANT, rep_norm_eid, rep_raw_sha)
        }
        rm, vm = _query(_with_receipt_port(e, port_missing_replay), e.sup, corr_s, corr_e, t_after.isoformat())
        assert (rm["total"], rm["gaps"], vm["state"], vm["denominator"]) == (
            0, [OBLIGATION_CORRECTION_GAP], "unavailable", None,
        )

        # Tampered existing replay digest -> fail closed
        st_tamper_rep = deepcopy(e.repo.snapshot())
        rkey = (e.TENANT, "M13", "M02", rep_norm_eid)
        bad_dig = "c" * 64
        st_tamper_rep.inbox[rkey] = replace(st_tamper_rep.inbox[rkey], payload_sha256=bad_dig)
        for ik, irec in list(st_tamper_rep.idempotency.items()):
            if irec.operation == "receive_annual_review_due" and irec.response_value.get("event_id") == rep_norm_eid:
                st_tamper_rep.idempotency[ik] = replace(irec, request_sha256=bad_dig)
        e.repo.replace_for_test(st_tamper_rep)
        rt, vt = _query(svc, e.sup, corr_s, corr_e, t_after.isoformat())
        assert (rt["total"], rt["gaps"], vt["state"], vt["denominator"]) == (
            0, [OBLIGATION_CORRECTION_GAP], "unavailable", None,
        )

    # Mixed denominator: canonical + uppercase UUID case, fulfilled 1/2, then remove uppercase evidence
    e_mix = _make_m13_annual_env()
    port_mix = _SyntheticAnnualReviewReceiptPort()
    svc_mix = _with_receipt_port(e_mix, port_mix)
    e_mix.clock.advance(300)
    f_u = replace(new_fact(), valid_from=e_mix.NOW - timedelta(days=30), due_at=e_mix.NOW, valid_until=e_mix.NOW + timedelta(days=30), version=3)
    register(e_mix.s, f_u)
    ev_u_base = event(f_u)
    ev_u = {**ev_u_base, "event_id": ev_u_base["event_id"].upper(), "contract_id": ev_u_base["contract_id"].upper()}
    r_u, u_eid, u_sha, _, _ = port_mix.record_receive(e_mix, ev_u, 3, mode="both", idempotency_key="mix-upper-3")
    c_u = r_u.data["case_id"]
    t_mix = e_mix.clock()
    st_mf = deepcopy(e_mix.repo.snapshot())
    fid = str(uuid4())
    st_mf.fulfillments[(e_mix.TENANT, fid)] = FulfillmentRecord(
        id=fid, tenant_id=e_mix.TENANT, case_id=c_u,
        contract_id=f_u.contract_id, contract_service_id=f_u.contract_service_id,
        entitlement_id=f_u.entitlement_id, actor_id=e_mix.analyst.actor_id,
        occurred_at=t_mix, recorded_at=t_mix, minutes_spent=30,
        outcome="review_completed", outcome_summary="合成完成",
        publication_id=None, report_version_id=None, version=1,
    )
    e_mix.repo.replace_for_test(st_mf)
    rm, vm = _query(svc_mix, e_mix.sup, "2026-11-23", "2026-11-24", t_mix.isoformat())
    assert (rm["total"], rm["gaps"], vm["state"], vm["numerator"], vm["denominator"]) == (1, [], "complete", "1", "1")
    rm_all, vm_all = _query(svc_mix, e_mix.sup, "2026-11-22", "2026-11-24", t_mix.isoformat())
    assert (rm_all["total"], rm_all["gaps"], vm_all["state"], vm_all["numerator"], vm_all["denominator"]) == (2, [], "complete", "1", "2")
    del port_mix.records[(e_mix.TENANT, u_eid, u_sha)]
    rm_drop, vm_drop = _query(svc_mix, e_mix.sup, "2026-11-22", "2026-11-24", t_mix.isoformat())
    assert rm_drop["total"] == 1 and rm_drop["gaps"] == [OBLIGATION_CORRECTION_GAP]
    assert vm_drop["state"] == "unavailable" and vm_drop["denominator"] is None

    # 3. Cross-tenant isolation + same-tenant Direction 2B via receipt port
    e_xt = _make_m13_annual_env()
    port_bad_tenant = _SyntheticAnnualReviewReceiptPort()
    orig_ev = e_xt.repo.snapshot().cases[(e_xt.TENANT, e_xt.case_id)].annual_review.event_id
    orig_sha = e_xt.repo.snapshot().inbox[(e_xt.TENANT, "M13", "M02", orig_ev)].payload_sha256
    orig_raw = {
        "event_id": orig_ev, "contract_id": e_xt.fact.contract_id,
        "obligation_id": e_xt.fact.obligation_id, "cycle_id": e_xt.fact.cycle_id,
        "due_at": e_xt.wire_time(e_xt.fact.due_at), "source_version": e_xt.fact.version,
    }
    # Returning wrong tenant evidence for canonical lowercase event must fail closed (never fall back!).
    port_bad_tenant.records[(e_xt.TENANT, orig_ev, orig_sha)] = AnnualReviewReceiptEvidence(
        tenant=OTHER_TENANT, event_id=orig_ev, recorded_at=e_xt.NOW,
        source_version="v1", raw_payload_sha256=orig_sha, raw_request=orig_raw,
    )
    r_bt, v_bt = _query(_with_receipt_port(e_xt, port_bad_tenant), e_xt.sup, "2026-11-22", "2026-11-23", e_xt.clock().isoformat())
    assert (r_bt["total"], r_bt["gaps"], v_bt["state"], v_bt["denominator"]) == (
        0, [OBLIGATION_CORRECTION_GAP], "unavailable", None,
    )

    # Same-tenant Direction 2B other_case (uppercase event_id, no idempotency receipt) + OTHER_TENANT tamper noise
    st_d2b = deepcopy(e_xt.repo.snapshot())
    other_cid = str(uuid4())
    other_orig = replace(e_xt.fact, contract_id=str(uuid4()), cycle_id=str(uuid4()))
    other_corr_fact = replace(other_orig, version=4, correction_reason="other case upper")
    other_corr_uid = str(uuid4())
    other_corr_req = {
        "event_id": other_corr_uid.upper(),
        "contract_id": other_corr_fact.contract_id.upper(),
        "obligation_id": other_corr_fact.obligation_id,
        "cycle_id": other_corr_fact.cycle_id,
        "due_at": "2026-11-22T01:02:03.0000000000Z",
        "source_version": 4,
    }
    other_corr_sha = canonical_hash(other_corr_req)
    st_d2b.cases[(e_xt.TENANT, other_cid)] = replace(
        st_d2b.cases[(e_xt.TENANT, e_xt.case_id)],
        id=other_cid,
        contract_id=other_orig.contract_id,
        subject="d2b-upper",
        annual_review=AnnualReview(other_orig, str(uuid4()), corrections=[(other_corr_uid, other_corr_fact)]),
        version=2,
        updated_at=e_xt.NOW + timedelta(seconds=300),
    )
    st_d2b.inbox[(e_xt.TENANT, "M13", "M02", other_corr_uid)] = InboxReceipt(
        e_xt.TENANT, "M13", "M02", other_corr_uid, "contract.annual_review_due",
        other_corr_sha, other_orig.obligation_id, 4, "applied", "corrected", e_xt.NOW + timedelta(seconds=300),
    )
    xt_noise_ev = str(uuid4())
    st_d2b.inbox[(OTHER_TENANT, "M13", "M02", xt_noise_ev)] = InboxReceipt(
        OTHER_TENANT, "M13", "M02", xt_noise_ev, "contract.annual_review_due",
        "e" * 64, e_xt.fact.obligation_id, 4, "applied", "corrected", e_xt.NOW + timedelta(seconds=300),
    )
    e_xt.repo.replace_for_test(st_d2b)
    port_d2b = _SyntheticAnnualReviewReceiptPort()
    port_d2b.records[(e_xt.TENANT, other_corr_uid, other_corr_sha)] = AnnualReviewReceiptEvidence(
        tenant=e_xt.TENANT, event_id=other_corr_uid, recorded_at=e_xt.NOW + timedelta(seconds=300),
        source_version="v1", raw_payload_sha256=other_corr_sha, raw_request=other_corr_req,
    )
    port_d2b.records[(OTHER_TENANT, xt_noise_ev, "e" * 64)] = AnnualReviewReceiptEvidence(
        tenant=OTHER_TENANT, event_id=xt_noise_ev, recorded_at=e_xt.NOW + timedelta(seconds=300),
        source_version="v1", raw_payload_sha256="f" * 64, raw_request=None,
    )
    # Without provider evidence for other_case's uppercase event_id -> case 1 cannot prove exclusion.
    assert _inspect_annual_review_corrections(
        st_d2b, e_xt.TENANT, st_d2b.cases[(e_xt.TENANT, e_xt.case_id)],
    )[0] is None
    # With provider evidence for other_case's uppercase event_id -> case 1 passes cleanly.
    assert _inspect_annual_review_corrections(
        st_d2b, e_xt.TENANT, st_d2b.cases[(e_xt.TENANT, e_xt.case_id)], receipt_source=port_d2b,
    ) == ([], False, None)

    # 4. Tamper, malformed evidence, post-cutoff evidence, and raising port (all fail closed)
    e_t = _make_m13_annual_env()
    e_t.clock.advance(300)
    t_corr = e_t.clock()
    f_t = replace(e_t.fact, due_at=e_t.NOW, version=4, correction_reason="tamper base")
    register(e_t.s, f_t)
    ev_t = {**event(f_t), "event_id": uid.upper(), "due_at": "2026-11-23T01:02:03.0000000000Z"}
    port_t = _SyntheticAnnualReviewReceiptPort()
    _, t_eid, t_sha, t_raw, t_canon = port_t.record_receive(
        e_t, ev_t, 4, mode="both", idempotency_key="tamper-base-4",
    )
    base_st_t = deepcopy(e_t.repo.snapshot())

    def _assert_fails_closed(port_obj, label: str, *, as_of_dt: datetime | None = None):
        cutoff = as_of_dt if as_of_dt is not None else t_corr
        rk, vk = _query(_with_receipt_port(e_t, port_obj), e_t.sup, "2026-11-23", "2026-11-24", cutoff.isoformat())
        assert (rk["total"], rk["gaps"], vk["state"], vk["denominator"]) == (
            0, [OBLIGATION_CORRECTION_GAP], "unavailable", None,
        ), (label, rk, vk)

    # Sanity green baseline
    assert _query(_with_receipt_port(e_t, port_t), e_t.sup, "2026-11-23", "2026-11-24", t_corr.isoformat())[0]["total"] == 1

    # Tampered correction due_at +1us in both raw and canonical modes
    for mode_t in ("raw", "canonical"):
        st_bad_due = deepcopy(base_st_t)
        st_bad_due.cases[(e_t.TENANT, e_t.case_id)].annual_review.corrections = [
            (t_eid, replace(f_t, due_at=e_t.NOW + timedelta(microseconds=1))),
        ]
        e_t.repo.replace_for_test(st_bad_due)
        pm = _SyntheticAnnualReviewReceiptPort()
        pm.records[(e_t.TENANT, t_eid, t_sha)] = AnnualReviewReceiptEvidence(
            tenant=e_t.TENANT, event_id=t_eid, recorded_at=t_corr,
            source_version="v1", raw_payload_sha256=t_sha,
            raw_request=t_raw if mode_t == "raw" else None,
            canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1 if mode_t == "canonical" else None,
            canonical_sha256=t_canon if mode_t == "canonical" else None,
        )
        _assert_fails_closed(pm, f"tampered_due_plus_1us_{mode_t}")
    e_t.repo.replace_for_test(base_st_t)

    # Malformed / tampered evidence variants
    bad_evidences = [
        ("raw_extra_key", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v1", t_sha, raw_request={**t_raw, "extra": "x"},
        )),
        ("raw_bool_version", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v1", t_sha, raw_request={**t_raw, "source_version": True},
        )),
        ("raw_modified_due", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v1", t_sha, raw_request={**t_raw, "due_at": "2026-11-23T01:02:04Z"},
        )),
        ("sub_us_7_digits", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v1", t_sha, raw_request={**t_raw, "due_at": "2026-11-23T01:02:03.0000001Z"},
        )),
        ("sub_us_10_digits", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v1", t_sha, raw_request={**t_raw, "due_at": "2026-11-23T01:02:03.0000000001Z"},
        )),
        ("bad_canon_sha", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v1", t_sha,
            canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256="0" * 64,
        )),
        ("unknown_canon_ver", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v1", t_sha,
            canonical_version="m13-annual-review-canonical-v999", canonical_sha256=t_canon,
        )),
        ("both_bad_raw", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v1", t_sha,
            raw_request={**t_raw, "extra": "x"},
            canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256=t_canon,
        )),
        ("both_bad_canon", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v1", t_sha,
            raw_request=t_raw,
            canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256="0" * 64,
        )),
        ("neither_proof", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v1", t_sha,
        )),
        ("blank_source_version", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "   ", t_sha, raw_request=t_raw,
        )),
        ("tbd_source_version", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "TBD", t_sha, raw_request=t_raw,
        )),
        ("overlong_source_version", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v" * 161, t_sha, raw_request=t_raw,
        )),
        ("naive_recorded_at", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr.replace(tzinfo=None), "v1", t_sha, raw_request=t_raw,
        )),
        ("mismatched_raw_payload_sha", lambda: AnnualReviewReceiptEvidence(
            e_t.TENANT, t_eid, t_corr, "v1", "1" * 64, raw_request=t_raw,
        )),
    ]
    for label, make_ev in bad_evidences:
        pm = _SyntheticAnnualReviewReceiptPort()
        pm.records[(e_t.TENANT, t_eid, t_sha)] = make_ev()
        _assert_fails_closed(pm, label)

    # Uppercase M13 inbox.payload_sha256 rejected even when receipt port has evidence
    st_up = deepcopy(base_st_t)
    up_key = (e_t.TENANT, "M13", "M02", t_eid)
    st_up.inbox[up_key] = replace(st_up.inbox[up_key], payload_sha256=st_up.inbox[up_key].payload_sha256.upper())
    e_t.repo.replace_for_test(st_up)
    _assert_fails_closed(port_t, "uppercase_inbox_digest")
    e_t.repo.replace_for_test(base_st_t)

    # Raising port fails closed even for canonical lowercase UUIDs
    _assert_fails_closed(_SyntheticAnnualReviewReceiptPort(raise_exc=RuntimeError("m13 receipt source timeout")), "raising_port")

    # Post-cutoff evidence.recorded_at > as_of on a pre-cutoff receipt fails closed at t_open and passes at t_open+60s
    e_post = _make_m13_annual_env()
    t_open_p = e_post.NOW
    t_ev_late = t_open_p + timedelta(seconds=60)
    e_post.clock.value = t_ev_late
    orig_p_ev = e_post.repo.snapshot().cases[(e_post.TENANT, e_post.case_id)].annual_review.event_id
    orig_p_sha = e_post.repo.snapshot().inbox[(e_post.TENANT, "M13", "M02", orig_p_ev)].payload_sha256
    orig_p_raw = {
        "event_id": orig_p_ev, "contract_id": e_post.fact.contract_id,
        "obligation_id": e_post.fact.obligation_id, "cycle_id": e_post.fact.cycle_id,
        "due_at": e_post.wire_time(e_post.fact.due_at), "source_version": e_post.fact.version,
    }
    port_late = _SyntheticAnnualReviewReceiptPort()
    port_late.records[(e_post.TENANT, orig_p_ev, orig_p_sha)] = AnnualReviewReceiptEvidence(
        tenant=e_post.TENANT, event_id=orig_p_ev, recorded_at=t_ev_late,
        source_version="v1", raw_payload_sha256=orig_p_sha, raw_request=orig_p_raw,
    )
    svc_late = _with_receipt_port(e_post, port_late)
    rl_pre, vl_pre = _query(svc_late, e_post.sup, "2026-11-22", "2026-11-23", t_open_p.isoformat())
    assert (rl_pre["total"], rl_pre["gaps"], vl_pre["state"], vl_pre["denominator"]) == (
        0, [OBLIGATION_CORRECTION_GAP], "unavailable", None,
    )
    rl_ok, vl_ok = _query(svc_late, e_post.sup, "2026-11-22", "2026-11-23", t_ev_late.isoformat())
    assert (rl_ok["total"], rl_ok["gaps"], vl_ok["state"], vl_ok["denominator"]) == (1, [], "complete", "1")


def test_g12c_obligation_receipt_consistency_hex_and_overflow_guards():
    """PR #632 R12 (40ab0a0a): enforce same-event digest consistency, strict [0-9a-f]{64}, and overflow-safe time parsing."""
    from copy import deepcopy
    from datetime import timezone
    from uuid import UUID
    from zoneinfo import ZoneInfo
    from modules.analytics.domain import (
        ANNUAL_REVIEW_CANONICAL_DIGEST_V1,
        AnnualReviewReceiptEvidence,
        canonical_annual_review_digest_v1,
    )
    from modules.analytics.module_facts import (
        OBLIGATION_CORRECTION_GAP,
        _inspect_annual_review_corrections,
    )
    from modules.service_cases.annual_review import AnnualReview
    from modules.service_cases.domain import InboxReceipt, canonical_hash
    from tests.modules.service_cases.test_ux5_annual_review import event, new_fact, receive, register

    class _SyntheticAnnualReviewReceiptPort:
        def __init__(self):
            self.records: dict[tuple[str, str, str], AnnualReviewReceiptEvidence] = {}

        def read(self, tenant: str, event_id: str, raw_payload_sha256: str) -> AnnualReviewReceiptEvidence | None:
            return self.records.get((tenant, event_id, raw_payload_sha256))

        def put(self, env, norm_eid: str, raw_sha: str, ev_obj: AnnualReviewReceiptEvidence) -> None:
            self.records[(env.TENANT, norm_eid, raw_sha)] = ev_obj

    def _with_receipt_port(e, port):
        world = SimpleNamespace(modules={"M13": e.s}, tenant_id=e.TENANT)
        facts = ModuleFacts(lambda: world, policy=UX5_EXTENDED_POLICY, annual_review_receipt_source=port)
        return AnalyticsService(facts, None, clock=e.clock, policy=UX5_EXTENDED_POLICY)

    def _query(svc, sup, start: str, end: str, as_of: str):
        recs = svc.records(sup, "obligation_completion_rate", start, end, "module_data", as_of, None, 0, 100)
        view_m = index(svc.view(sup, start, end, "module_data", as_of))["obligation_completion_rate"]
        if not recs["gaps"]:
            assert view_m["observations"] == recs["total"]
            assert view_m["denominator"] == str(recs["total"])
        else:
            assert view_m["state"] == "unavailable"
            assert view_m["denominator"] is None
        return recs, view_m

    def _assert_gap(svc, env, start: str, end: str, as_of_dt: datetime, label: str):
        for dt in (as_of_dt, as_of_dt.astimezone(TAIPEI)):
            rk, vk = _query(svc, env.sup, start, end, dt.isoformat())
            assert (rk["total"], rk["gaps"], vk["state"], vk["denominator"]) == (
                0, [OBLIGATION_CORRECTION_GAP], "unavailable", None,
            ), (label, dt.isoformat(), rk, vk)

    def _setup_upper_correction():
        e = _make_m13_annual_env()
        e.clock.advance(300)
        f = replace(e.fact, due_at=e.NOW, version=4, correction_reason="correct date")
        register(e.s, f)
        ev = event(f)
        ev["event_id"] = "ABCDEFAB-1234-4ABC-8DEF-ABCDEFABCDEF"
        eid = ev["event_id"].lower()
        r = receive(e.s, e.caller, ev, "term-correction-4", 4)
        assert r.status == 200
        raw_req = {**ev, "source_version": 4}
        orig_sha = canonical_hash(raw_req)
        canon_sha = canonical_annual_review_digest_v1(
            event_id=eid, contract_id=f.contract_id, obligation_id=f.obligation_id,
            cycle_id=f.cycle_id, due_at=f.due_at, source_version=4,
        )
        return e, f, ev, eid, raw_req, orig_sha, canon_sha

    # 1a. Codex2 exact repro: correction inbox digest mutated to lowercase-event canonical_hash
    # while idem retains original uppercase digest; port returns None for mutated digest.
    e1a, _, ev1a, eid1a, _, orig_sha1a, canon_sha1a = _setup_upper_correction()
    port1a = _SyntheticAnnualReviewReceiptPort()
    port1a.put(e1a, eid1a, orig_sha1a, AnnualReviewReceiptEvidence(
        tenant=e1a.TENANT, event_id=eid1a, recorded_at=e1a.clock(),
        source_version="v1", raw_payload_sha256=orig_sha1a,
        canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256=canon_sha1a,
    ))
    svc1a = _with_receipt_port(e1a, port1a)
    rec_ok, vm_ok = _query(svc1a, e1a.sup, "2026-11-23", "2026-11-24", e1a.clock().isoformat())
    assert (rec_ok["total"], rec_ok["gaps"], vm_ok["state"], vm_ok["denominator"]) == (1, [], "complete", "1")
    s1a = deepcopy(e1a.repo.snapshot())
    k1a = (e1a.TENANT, "M13", "M02", eid1a)
    s1a.inbox[k1a] = replace(
        s1a.inbox[k1a], payload_sha256=canonical_hash({**ev1a, "event_id": eid1a, "source_version": 4}),
    )
    e1a.repo.replace_for_test(s1a)
    _assert_gap(svc1a, e1a, "2026-11-23", "2026-11-24", e1a.clock(), "1a_corr_inbox_mismatch_port")
    _reverse_m13_state(e1a.repo)
    _assert_gap(svc1a, e1a, "2026-11-23", "2026-11-24", e1a.clock(), "1a_corr_inbox_mismatch_port_reversed")

    # 1b. Canonical lowercase correction: mutate ONLY inbox or ONLY idem to equivalent +08:00 digest.
    # Must fail closed both when receipt_source is uninjected (None) and when port returns None.
    for target_side in ("inbox", "idem"):
        e1b = _make_m13_annual_env()
        e1b.clock.advance(300)
        f1b = replace(e1b.fact, due_at=e1b.NOW, version=4, correction_reason="correct date")
        register(e1b.s, f1b)
        ev1b = {**event(f1b), "due_at": e1b.NOW.astimezone(UTC).isoformat().replace("+00:00", "Z")}
        eid1b = ev1b["event_id"]
        assert receive(e1b.s, e1b.caller, ev1b, "term-corr-lower-4", 4).status == 200
        alt_due_tpe = e1b.NOW.astimezone(TAIPEI).isoformat()
        alt_sha1b = canonical_hash({**ev1b, "due_at": alt_due_tpe, "source_version": 4})
        s1b = deepcopy(e1b.repo.snapshot())
        if target_side == "inbox":
            k1b = (e1b.TENANT, "M13", "M02", eid1b)
            s1b.inbox[k1b] = replace(s1b.inbox[k1b], payload_sha256=alt_sha1b)
        else:
            for ik, irec in list(s1b.idempotency.items()):
                if irec.operation == "receive_annual_review_due" and irec.response_value.get("event_id") == eid1b:
                    s1b.idempotency[ik] = replace(irec, request_sha256=alt_sha1b)
        e1b.repo.replace_for_test(s1b)
        _assert_gap(e1b.analytics, e1b, "2026-11-23", "2026-11-24", e1b.clock(), f"1b_{target_side}_uninjected")
        _assert_gap(
            _with_receipt_port(e1b, _SyntheticAnnualReviewReceiptPort()),
            e1b, "2026-11-23", "2026-11-24", e1b.clock(), f"1b_{target_side}_empty_port",
        )

    # 1c. Opening orig_event_id mismatch: uninjected (+08:00 vs Z) AND uppercase with port (lower vs upper)
    e1c_u = _make_m13_annual_env()
    s1c_u = deepcopy(e1c_u.repo.snapshot())
    orig_ev_u = s1c_u.cases[(e1c_u.TENANT, e1c_u.case_id)].annual_review.event_id
    orig_alt_sha = canonical_hash({
        "event_id": orig_ev_u,
        "contract_id": e1c_u.fact.contract_id,
        "obligation_id": e1c_u.fact.obligation_id,
        "cycle_id": e1c_u.fact.cycle_id,
        "due_at": e1c_u.fact.due_at.astimezone(TAIPEI).isoformat(),
        "source_version": e1c_u.fact.version,
    })
    ko_u = (e1c_u.TENANT, "M13", "M02", orig_ev_u)
    assert s1c_u.inbox[ko_u].payload_sha256 != orig_alt_sha
    s1c_u.inbox[ko_u] = replace(s1c_u.inbox[ko_u], payload_sha256=orig_alt_sha)
    e1c_u.repo.replace_for_test(s1c_u)
    _assert_gap(e1c_u.analytics, e1c_u, "2026-11-22", "2026-11-23", e1c_u.clock(), "1c_open_mismatch_uninjected")

    e1c_p = _make_m13_annual_env()
    f_open_p = replace(
        new_fact(),
        valid_from=e1c_p.NOW - timedelta(days=30),
        due_at=e1c_p.NOW,
        valid_until=e1c_p.NOW + timedelta(days=30),
        version=3,
    )
    register(e1c_p.s, f_open_p)
    ev_open_p = event(f_open_p)
    ev_open_p["event_id"] = ev_open_p["event_id"].upper()
    norm_open_eid = str(UUID(ev_open_p["event_id"]))
    assert receive(e1c_p.s, e1c_p.caller, ev_open_p, "open-upper-3", 3).status == 201
    open_orig_sha = canonical_hash({**ev_open_p, "source_version": 3})
    open_canon_sha = canonical_annual_review_digest_v1(
        event_id=norm_open_eid, contract_id=f_open_p.contract_id, obligation_id=f_open_p.obligation_id,
        cycle_id=f_open_p.cycle_id, due_at=f_open_p.due_at, source_version=3,
    )
    port1c = _SyntheticAnnualReviewReceiptPort()
    port1c.put(e1c_p, norm_open_eid, open_orig_sha, AnnualReviewReceiptEvidence(
        tenant=e1c_p.TENANT, event_id=norm_open_eid, recorded_at=e1c_p.clock(),
        source_version="v1", raw_payload_sha256=open_orig_sha,
        canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256=open_canon_sha,
    ))
    svc1c = _with_receipt_port(e1c_p, port1c)
    assert _query(svc1c, e1c_p.sup, "2026-11-23", "2026-11-24", e1c_p.clock().isoformat())[0]["total"] == 1
    s1c_p = deepcopy(e1c_p.repo.snapshot())
    ko_p = (e1c_p.TENANT, "M13", "M02", norm_open_eid)
    s1c_p.inbox[ko_p] = replace(
        s1c_p.inbox[ko_p], payload_sha256=canonical_hash({**ev_open_p, "event_id": norm_open_eid, "source_version": 3}),
    )
    e1c_p.repo.replace_for_test(s1c_p)
    _assert_gap(svc1c, e1c_p, "2026-11-23", "2026-11-24", e1c_p.clock(), "1c_open_mismatch_port")

    # 1d. Same-event replay with a second idempotency key (opening & correction) + missing inbox with disagreeing idems
    e1d_o = _make_m13_annual_env()
    orig_ev_1d = e1d_o.repo.snapshot().cases[(e1d_o.TENANT, e1d_o.case_id)].annual_review.event_id
    ev_replay_o = {
        "event_id": orig_ev_1d, "contract_id": e1d_o.fact.contract_id,
        "obligation_id": e1d_o.fact.obligation_id, "cycle_id": e1d_o.fact.cycle_id,
        "due_at": e1d_o.wire_time(e1d_o.fact.due_at),
    }
    assert receive(e1d_o.s, e1d_o.caller, ev_replay_o, "open-replay-2", e1d_o.fact.version).status == 200
    alt_open_sha = canonical_hash({**ev_replay_o, "due_at": e1d_o.fact.due_at.astimezone(TAIPEI).isoformat(), "source_version": e1d_o.fact.version})
    s1d_o = deepcopy(e1d_o.repo.snapshot())
    open_keys = [
        ik for ik, irec in s1d_o.idempotency.items()
        if irec.operation == "receive_annual_review_due" and irec.response_value.get("event_id") == orig_ev_1d
    ]
    assert len(open_keys) == 2
    s1d_o.idempotency[open_keys[1]] = replace(s1d_o.idempotency[open_keys[1]], request_sha256=alt_open_sha)
    e1d_o.repo.replace_for_test(s1d_o)
    _assert_gap(e1d_o.analytics, e1d_o, "2026-11-22", "2026-11-23", e1d_o.clock(), "1d_open_two_idem_mismatch")
    s1d_o_no_inbox = deepcopy(s1d_o)
    s1d_o_no_inbox.inbox.pop((e1d_o.TENANT, "M13", "M02", orig_ev_1d))
    e1d_o.repo.replace_for_test(s1d_o_no_inbox)
    _assert_gap(e1d_o.analytics, e1d_o, "2026-11-22", "2026-11-23", e1d_o.clock(), "1d_open_no_inbox_two_idem_mismatch")

    e1d_c, _, ev1d_c, eid1d_c, _, orig_sha1d, canon_sha1d = _setup_upper_correction()
    assert receive(e1d_c.s, e1d_c.caller, ev1d_c, "corr-replay-2", 4).status == 200
    port1d = _SyntheticAnnualReviewReceiptPort()
    port1d.put(e1d_c, eid1d_c, orig_sha1d, AnnualReviewReceiptEvidence(
        tenant=e1d_c.TENANT, event_id=eid1d_c, recorded_at=e1d_c.clock(),
        source_version="v1", raw_payload_sha256=orig_sha1d,
        canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256=canon_sha1d,
    ))
    s1d_c = deepcopy(e1d_c.repo.snapshot())
    corr_keys = [
        ik for ik, irec in s1d_c.idempotency.items()
        if irec.operation == "receive_annual_review_due" and irec.response_value.get("event_id") == eid1d_c
    ]
    assert len(corr_keys) == 2
    s1d_c.idempotency[corr_keys[1]] = replace(
        s1d_c.idempotency[corr_keys[1]],
        request_sha256=canonical_hash({**ev1d_c, "event_id": eid1d_c, "source_version": 4}),
    )
    e1d_c.repo.replace_for_test(s1d_c)
    _assert_gap(_with_receipt_port(e1d_c, port1d), e1d_c, "2026-11-23", "2026-11-24", e1d_c.clock(), "1d_corr_two_idem_mismatch")
    s1d_c_no_inbox = deepcopy(s1d_c)
    s1d_c_no_inbox.inbox.pop((e1d_c.TENANT, "M13", "M02", eid1d_c))
    e1d_c.repo.replace_for_test(s1d_c_no_inbox)
    _assert_gap(_with_receipt_port(e1d_c, port1d), e1d_c, "2026-11-23", "2026-11-24", e1d_c.clock(), "1d_corr_no_inbox_two_idem_mismatch")

    # 1e. Existing replay with conflicting second idem receipt + Direction 2B other_case conflicting r_idem
    e1e, f1e, ev1e, eid1e, _, orig_sha1e, canon_sha1e = _setup_upper_correction()
    ex_ev = {**ev1e, "event_id": str(uuid4()), "due_at": e1e.NOW.astimezone(UTC).isoformat().replace("+00:00", "Z")}
    ex_eid = ex_ev["event_id"]
    assert receive(e1e.s, e1e.caller, ex_ev, "existing-rep-1", 4).status == 200
    assert receive(e1e.s, e1e.caller, ex_ev, "existing-rep-2", 4).status == 200
    port1e = _SyntheticAnnualReviewReceiptPort()
    port1e.put(e1e, eid1e, orig_sha1e, AnnualReviewReceiptEvidence(
        tenant=e1e.TENANT, event_id=eid1e, recorded_at=e1e.clock(),
        source_version="v1", raw_payload_sha256=orig_sha1e,
        canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256=canon_sha1e,
    ))
    svc1e = _with_receipt_port(e1e, port1e)
    assert _query(svc1e, e1e.sup, "2026-11-23", "2026-11-24", e1e.clock().isoformat())[0]["total"] == 1
    s1e = deepcopy(e1e.repo.snapshot())
    ex_keys = [
        ik for ik, irec in s1e.idempotency.items()
        if irec.operation == "receive_annual_review_due" and irec.response_value.get("event_id") == ex_eid
    ]
    assert len(ex_keys) == 2
    s1e.idempotency[ex_keys[1]] = replace(
        s1e.idempotency[ex_keys[1]],
        request_sha256=canonical_hash({**ex_ev, "due_at": e1e.NOW.astimezone(TAIPEI).isoformat(), "source_version": 4}),
    )
    e1e.repo.replace_for_test(s1e)
    _assert_gap(svc1e, e1e, "2026-11-23", "2026-11-24", e1e.clock(), "1e_existing_two_idem_mismatch")

    # Direction 2B other_case: inbox digest matches one idem receipt, second idem receipt conflicts
    e_d2b = _make_m13_annual_env()
    s_d2b = deepcopy(e_d2b.repo.snapshot())
    other_cid = str(uuid4())
    other_orig = replace(e_d2b.fact, contract_id=str(uuid4()), cycle_id=str(uuid4()))
    other_corr_fact = replace(other_orig, version=4, correction_reason="other d2b")
    other_corr_eid = str(uuid4())
    other_corr_req = {
        "event_id": other_corr_eid,
        "contract_id": other_corr_fact.contract_id,
        "obligation_id": other_corr_fact.obligation_id,
        "cycle_id": other_corr_fact.cycle_id,
        "due_at": other_corr_fact.due_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "source_version": 4,
    }
    other_sha = canonical_hash(other_corr_req)
    other_alt_sha = canonical_hash({**other_corr_req, "due_at": other_corr_fact.due_at.astimezone(TAIPEI).isoformat()})
    s_d2b.cases[(e_d2b.TENANT, other_cid)] = replace(
        s_d2b.cases[(e_d2b.TENANT, e_d2b.case_id)],
        id=other_cid,
        contract_id=other_orig.contract_id,
        subject="d2b-conflict",
        annual_review=AnnualReview(other_orig, str(uuid4()), corrections=[(other_corr_eid, other_corr_fact)]),
        version=2,
        updated_at=e_d2b.NOW + timedelta(seconds=300),
    )
    s_d2b.inbox[(e_d2b.TENANT, "M13", "M02", other_corr_eid)] = InboxReceipt(
        e_d2b.TENANT, "M13", "M02", other_corr_eid, "contract.annual_review_due",
        other_sha, other_orig.obligation_id, 4, "applied", "corrected", e_d2b.NOW + timedelta(seconds=300),
    )
    # Copy an existing successful receive_annual_review_due receipt as template for conflicting r_idem
    tmpl_rec = next(
        irec for irec in s_d2b.idempotency.values() if irec.operation == "receive_annual_review_due"
    )
    other_val = {
        "case_id": other_cid, "event_id": other_corr_eid, "obligation_id": other_orig.obligation_id,
        "cycle_id": other_orig.cycle_id, "source_version": 4, "version": 2,
    }
    s_d2b.idempotency[(e_d2b.TENANT, e_d2b.caller.actor_id, "receive_annual_review_due", "d2b-idem-1")] = replace(
        tmpl_rec, key="d2b-idem-1", request_sha256=other_sha, response_status=200,
        response_value=other_val, completed_at=e_d2b.NOW + timedelta(seconds=300),
    )
    s_d2b.idempotency[(e_d2b.TENANT, e_d2b.caller.actor_id, "receive_annual_review_due", "d2b-idem-2")] = replace(
        tmpl_rec, key="d2b-idem-2", request_sha256=other_alt_sha, response_status=200,
        response_value=other_val, completed_at=e_d2b.NOW + timedelta(seconds=305),
    )
    assert _inspect_annual_review_corrections(
        s_d2b, e_d2b.TENANT, s_d2b.cases[(e_d2b.TENANT, e_d2b.case_id)],
    )[0] is None

    # 1f. Positive control: distinct events on the same case (canonical open not in port,
    # uppercase correction in port + same-event replay, distinct canonical existing replay not in port)
    e1f, f1f, ev1f, eid1f, _, orig_sha1f, canon_sha1f = _setup_upper_correction()
    assert receive(e1f.s, e1f.caller, ev1f, "pos-corr-replay-2", 4).status == 200
    ev1f_ex = {**ev1f, "event_id": str(uuid4()), "due_at": e1f.NOW.astimezone(UTC).isoformat().replace("+00:00", "Z")}
    assert receive(e1f.s, e1f.caller, ev1f_ex, "pos-existing-replay", 4).status == 200
    port1f = _SyntheticAnnualReviewReceiptPort()
    port1f.put(e1f, eid1f, orig_sha1f, AnnualReviewReceiptEvidence(
        tenant=e1f.TENANT, event_id=eid1f, recorded_at=e1f.NOW + timedelta(seconds=300),
        source_version="v1", raw_payload_sha256=orig_sha1f,
        canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256=canon_sha1f,
    ))
    svc1f = _with_receipt_port(e1f, port1f)
    for dt in (e1f.NOW, e1f.NOW.astimezone(TAIPEI)):
        rp, vp = _query(svc1f, e1f.sup, "2026-11-22", "2026-11-23", dt.isoformat())
        assert (rp["total"], rp["gaps"], vp["state"], vp["denominator"]) == (1, [], "complete", "1")
    for dt in (e1f.clock(), e1f.clock().astimezone(TAIPEI)):
        rc, vc = _query(svc1f, e1f.sup, "2026-11-23", "2026-11-24", dt.isoformat())
        assert (rc["total"], rc["gaps"], vc["state"], vc["denominator"]) == (1, [], "complete", "1")
    _reverse_m13_state(e1f.repo)
    rc_rev, vc_rev = _query(svc1f, e1f.sup, "2026-11-23", "2026-11-24", e1f.clock().isoformat())
    assert (rc_rev["total"], rc_rev["gaps"], vc_rev["state"], vc_rev["denominator"]) == (1, [], "complete", "1")

    # 2a. Codex2 exact repro: inbox digest with whitespace + synthetic port returning matching raw_payload_sha256
    for label, bad_dig in (("spaces64", " " * 64), ("ab31_spaces", "ab" * 31 + "  ")):
        e2a, _, _, eid2a, _, orig_sha2a, canon_sha2a = _setup_upper_correction()
        s2a = deepcopy(e2a.repo.snapshot())
        k2a = (e2a.TENANT, "M13", "M02", eid2a)
        s2a.inbox[k2a] = replace(s2a.inbox[k2a], payload_sha256=bad_dig)
        e2a.repo.replace_for_test(s2a)
        p2a = _SyntheticAnnualReviewReceiptPort()
        for sha_k in (orig_sha2a, bad_dig):
            p2a.put(e2a, eid2a, sha_k, AnnualReviewReceiptEvidence(
                tenant=e2a.TENANT, event_id=eid2a, recorded_at=e2a.clock(),
                source_version="v1", raw_payload_sha256=sha_k,
                canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256=canon_sha2a,
            ))
        _assert_gap(_with_receipt_port(e2a, p2a), e2a, "2026-11-23", "2026-11-24", e2a.clock(), f"2a_{label}")

    # 2b. Both inbox and idem mutually consistent AND malformed (with port AND uninjected)
    e2b_base, _, _, eid2b, _, orig_sha2b, canon_sha2b = _setup_upper_correction()
    base_s2b = deepcopy(e2b_base.repo.snapshot())
    for label, bad_dig in (
        ("spaces64", " " * 64),
        ("ab31_spaces", "ab" * 31 + "  "),
        ("ab31_tab_nl", "ab" * 31 + "\t\n"),
        ("uppercase_hex", orig_sha2b.upper()),
        ("non_hex_g", "g" * 64),
    ):
        s2b = deepcopy(base_s2b)
        k2b = (e2b_base.TENANT, "M13", "M02", eid2b)
        s2b.inbox[k2b] = replace(s2b.inbox[k2b], payload_sha256=bad_dig)
        for ik, irec in list(s2b.idempotency.items()):
            if irec.operation == "receive_annual_review_due" and irec.response_value.get("event_id") == eid2b:
                s2b.idempotency[ik] = replace(irec, request_sha256=bad_dig)
        e2b_base.repo.replace_for_test(s2b)
        p2b = _SyntheticAnnualReviewReceiptPort()
        p2b.put(e2b_base, eid2b, bad_dig, AnnualReviewReceiptEvidence(
            tenant=e2b_base.TENANT, event_id=eid2b, recorded_at=e2b_base.clock(),
            source_version="v1", raw_payload_sha256=bad_dig,
            canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256=canon_sha2b,
        ))
        _assert_gap(_with_receipt_port(e2b_base, p2b), e2b_base, "2026-11-23", "2026-11-24", e2b_base.clock(), f"2b_port_{label}")
        _assert_gap(e2b_base.analytics, e2b_base, "2026-11-23", "2026-11-24", e2b_base.clock(), f"2b_uninjected_{label}")

    # 2c. Valid receipts with whitespace-corrupted evidence.canonical_sha256
    e2c, _, _, eid2c, _, orig_sha2c, _ = _setup_upper_correction()
    p2c = _SyntheticAnnualReviewReceiptPort()
    p2c.put(e2c, eid2c, orig_sha2c, AnnualReviewReceiptEvidence(
        tenant=e2c.TENANT, event_id=eid2c, recorded_at=e2c.clock(),
        source_version="v1", raw_payload_sha256=orig_sha2c,
        canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256="ab" * 31 + "  ",
    ))
    _assert_gap(_with_receipt_port(e2c, p2c), e2c, "2026-11-23", "2026-11-24", e2c.clock(), "2c_bad_canon_sha_ws")

    # 3a. Codex2 exact repro: overflowing raw_request["due_at"] must fail closed, never raise OverflowError
    for label, bad_due in (
        ("min_overflow", "0001-01-01T00:00:00+08:00"),
        ("max_overflow", "9999-12-31T23:59:59-08:00"),
    ):
        e3a, _, _, eid3a, raw_req3a, orig_sha3a, _ = _setup_upper_correction()
        p3a = _SyntheticAnnualReviewReceiptPort()
        p3a.put(e3a, eid3a, orig_sha3a, AnnualReviewReceiptEvidence(
            tenant=e3a.TENANT, event_id=eid3a, recorded_at=e3a.clock(),
            source_version="v1", raw_payload_sha256=orig_sha3a,
            raw_request={**raw_req3a, "due_at": bad_due},
        ))
        _assert_gap(_with_receipt_port(e3a, p3a), e3a, "2026-11-23", "2026-11-24", e3a.clock(), f"3a_{label}")

    # 3b. Overflowing evidence.recorded_at must fail closed, never raise OverflowError
    for label, bad_rec_at in (
        ("min_recorded_at", datetime(1, 1, 1, 0, 0, 0, tzinfo=TAIPEI)),
        ("max_recorded_at", datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone(timedelta(hours=-8)))),
    ):
        e3b, _, _, eid3b, raw_req3b, orig_sha3b, canon_sha3b = _setup_upper_correction()
        p3b = _SyntheticAnnualReviewReceiptPort()
        p3b.put(e3b, eid3b, orig_sha3b, AnnualReviewReceiptEvidence(
            tenant=e3b.TENANT, event_id=eid3b, recorded_at=bad_rec_at,
            source_version="v1", raw_payload_sha256=orig_sha3b,
            raw_request=raw_req3b,
            canonical_version=ANNUAL_REVIEW_CANONICAL_DIGEST_V1, canonical_sha256=canon_sha3b,
        ))
        _assert_gap(_with_receipt_port(e3b, p3b), e3b, "2026-11-23", "2026-11-24", e3b.clock(), f"3b_{label}")

    # 3c. Positive control: valid non-UTC timezone offsets (+13:45 / -02:30) and pre/post cutoff snapshots
    for tz_name in ("Pacific/Chatham", "America/St_Johns"):
        e3c = _make_m13_annual_env()
        t_open = e3c.NOW
        e3c.clock.advance(300)
        t_corr = e3c.clock()
        f3c = replace(e3c.fact, due_at=e3c.NOW, version=4, correction_reason="valid non-utc tz")
        register(e3c.s, f3c)
        ev3c_base = event(f3c)
        due_local = e3c.NOW.astimezone(ZoneInfo(tz_name)).isoformat()
        ev3c = {**ev3c_base, "event_id": ev3c_base["event_id"].upper(), "due_at": due_local}
        eid3c = str(UUID(ev3c["event_id"]))
        assert receive(e3c.s, e3c.caller, ev3c, f"valid-tz-{tz_name.replace('/', '-').replace('_', '-').lower()}", 4).status == 200
        raw3c = {**ev3c, "source_version": 4}
        sha3c = canonical_hash(raw3c)
        p3c = _SyntheticAnnualReviewReceiptPort()
        p3c.put(e3c, eid3c, sha3c, AnnualReviewReceiptEvidence(
            tenant=e3c.TENANT, event_id=eid3c, recorded_at=t_corr,
            source_version="v1", raw_payload_sha256=sha3c, raw_request=raw3c,
        ))
        svc3c = _with_receipt_port(e3c, p3c)
        for dt in (t_open, t_open.astimezone(TAIPEI)):
            ro, vo = _query(svc3c, e3c.sup, "2026-11-22", "2026-11-23", dt.isoformat())
            rc, vc = _query(svc3c, e3c.sup, "2026-11-23", "2026-11-24", dt.isoformat())
            assert (ro["total"], ro["gaps"], vo["state"], vo["denominator"]) == (1, [], "complete", "1")
            assert (rc["total"], rc["gaps"], vc["state"], vc["denominator"]) == (0, [], "unavailable", "0")
        for dt in (t_corr, t_corr.astimezone(TAIPEI)):
            ro, _ = _query(svc3c, e3c.sup, "2026-11-22", "2026-11-23", dt.isoformat())
            rc, vc = _query(svc3c, e3c.sup, "2026-11-23", "2026-11-24", dt.isoformat())
            assert (ro["total"], ro["gaps"]) == (0, [])
            assert (rc["total"], rc["gaps"], vc["state"], vc["denominator"]) == (1, [], "complete", "1")
        _reverse_m13_state(e3c.repo)
        rc_rev, vc_rev = _query(svc3c, e3c.sup, "2026-11-23", "2026-11-24", t_corr.isoformat())
        assert (rc_rev["total"], rc_rev["gaps"], vc_rev["state"], vc_rev["denominator"]) == (1, [], "complete", "1")


def test_ux5_kpi_dev27_service_cost_fulfillment_corrections_and_case_version_cutoff():
    """UX5-KPI-DEV-27 Item 2: _service_cost applies corrects_id only up to as_of and restores case version."""
    from copy import deepcopy
    from modules.analytics.module_facts import MISSING
    from modules.service_cases.fulfillment import FulfillmentRecord
    from tests.modules.service_cases.conftest import OTHER_TENANT, create_case

    e = _make_m13_annual_env()
    sup_cost_actor = replace(e.sup_actor, scopes=frozenset({"service_cost:read"}))
    t0 = e.NOW
    cid = create_case(e.s, e.agent, "svc-cost-corr-001", category="billing").data["id"]
    day_s, day_e = "2026-11-23", "2026-11-24"

    def _cost_snap(at: datetime):
        overview = index(e.analytics.view(e.sup, day_s, day_e, "module_data", at.isoformat()))["service_cost_per_customer"]
        detail = e.analytics.records(e.sup, "service_cost_per_customer", day_s, day_e, "module_data", at.isoformat(), None, 0, 100)
        return overview, detail

    def _case_and_work(detail: dict, target_case_id: str, target_work_ids: set[str]):
        case_rows = [r for r in detail["records"] if r["id"] == target_case_id and r["sources"][0]["resource"] == "service_case"]
        work_rows = [r for r in detail["records"] if r["id"] in target_work_ids and r["sources"][0]["resource"] == "service_fulfillment"]
        return case_rows, work_rows

    # t0: case opened at v1, no fulfillment yet
    snap_t0 = _cost_snap(t0)

    # t1: record initial fulfillment (18 min, case v2)
    e.clock.advance(60)
    t1 = e.clock()
    f1 = e.s.record_service_fulfillment(
        e.agent, cid,
        {
            "occurred_at": e.wire_time(t1),
            "minutes_spent": 18,
            "outcome": "request_addressed",
            "outcome_summary": "合成初次工時紀錄",
        },
        expected_version=1,
        idempotency_key="dev27-fulfill-01",
    ).data
    assert e.s.get_service_case(e.agent, cid).data["version"] == 2
    snap_t1 = _cost_snap(t1)

    # t2: first official correction (18 -> 15 min, case v3)
    e.clock.advance(60)
    t2 = e.clock()
    f2 = e.s.correct_fulfillment_time(
        e.agent, cid, f1["id"],
        {"minutes_spent": 15, "reason": "扣除等候時間第一次更正"},
        expected_version=2,
        idempotency_key="dev27-corr-01",
    ).data
    assert f2["corrects_id"] == f1["id"]
    assert e.s.get_service_case(e.agent, cid).data["version"] == 3
    snap_t2 = _cost_snap(t2)

    # t3: second official correction (15 -> 14 min, case v4)
    e.clock.advance(60)
    t3 = e.clock()
    f3 = e.s.correct_fulfillment_time(
        e.agent, cid, f2["id"],
        {"minutes_spent": 14, "reason": "扣除等候時間第二次更正"},
        expected_version=3,
        idempotency_key="dev27-corr-02",
    ).data
    assert f3["corrects_id"] == f2["id"]
    assert e.s.get_service_case(e.agent, cid).data["version"] == 4
    snap_t3 = _cost_snap(t3)

    ids = [f1["id"], f2["id"], f3["id"]]
    id_set = set(ids)

    # Traceability: all three entries stay readable in M13, while get_service_costs counts only latest f3.
    history = e.s.list_service_fulfillments(e.agent, cid).data["items"]
    assert [row["id"] for row in history] == ids
    assert [row["minutes_spent"] for row in history] == [18, 15, 14]
    class _NoFinanceCosts:
        def lookup(self, _tenant_id, _targets):
            return None
    e.s.finance_costs = _NoFinanceCosts()
    cost = e.s.get_service_costs(sup_cost_actor, cid).data
    assert [item["fulfillment_id"] for item in cost["items"]] == [f3["id"]]
    assert cost["status"] == "unknown" and cost["total"] is None

    # Verify every cutoff (UTC + Taipei equivalent + just-before-next-correction)
    expectations = [
        (t0, [], "1", snap_t0),
        (t1 - timedelta(microseconds=1), [], "1", None),
        (t1, [f1["id"]], "2", snap_t1),
        (t2 - timedelta(microseconds=1), [f1["id"]], "2", None),
        (t2, [f2["id"]], "3", snap_t2),
        (t3 - timedelta(microseconds=1), [f2["id"]], "3", None),
        (t3, [f3["id"]], "4", snap_t3),
    ]
    for at, expected_work, expected_ver, live_snap in expectations:
        for query_at in (at, at.astimezone(TAIPEI)):
            overview, detail = _cost_snap(query_at)
            assert overview["state"] == "unavailable" and overview["value"] is None
            assert MISSING["service_cost_per_customer"] in overview["gaps"]
            assert MISSING["service_cost_per_customer"] in detail["gaps"]
            case_rows, work_rows = _case_and_work(detail, cid, id_set)
            assert len(case_rows) == 1
            assert case_rows[0]["sources"][0]["version"] == expected_ver
            assert case_rows[0]["state"] == "diagnostic" and case_rows[0]["denominator"] == "0"
            assert [r["id"] for r in work_rows] == expected_work
            assert all(r["state"] == "diagnostic" and r["denominator"] == "0" for r in work_rows)
            if live_snap is not None:
                assert overview == live_snap[0]
                assert detail == live_snap[1]

    # Reversed store order preserves every historical snapshot identically.
    base_state = deepcopy(e.repo.snapshot())
    _reverse_m13_state(e.repo)
    for at, expected_work, expected_ver, live_snap in ((t0, [], "1", snap_t0), (t1, [f1["id"]], "2", snap_t1), (t2, [f2["id"]], "3", snap_t2), (t3, [f3["id"]], "4", snap_t3)):
        ov, detail = _cost_snap(at)
        case_rows, work_rows = _case_and_work(detail, cid, id_set)
        assert case_rows[0]["sources"][0]["version"] == expected_ver
        assert [r["id"] for r in work_rows] == expected_work
        assert ov == live_snap[0]
        assert detail == live_snap[1]

    # Cross-case and cross-tenant corrections pointing at f1 must not hide f1 or pollute TENANT.
    other_cid = create_case(e.s, e.agent, "svc-cost-other-001", category="billing").data["id"]
    st_iso = deepcopy(e.repo.snapshot())
    other_case_corr_id = str(uuid4())
    other_tenant_corr_id = str(uuid4())
    st_iso.fulfillments[(e.TENANT, other_case_corr_id)] = FulfillmentRecord(
        id=other_case_corr_id, tenant_id=e.TENANT, case_id=other_cid,
        contract_id=None, contract_service_id=None, entitlement_id=None,
        actor_id=e.agent.actor_id, occurred_at=t1, recorded_at=t1,
        minutes_spent=10, outcome="request_addressed", outcome_summary="他案噪音",
        publication_id=None, report_version_id=None, corrects_id=f1["id"], version=1,
    )
    st_iso.fulfillments[(OTHER_TENANT, other_tenant_corr_id)] = FulfillmentRecord(
        id=other_tenant_corr_id, tenant_id=OTHER_TENANT, case_id=cid,
        contract_id=None, contract_service_id=None, entitlement_id=None,
        actor_id=e.agent.actor_id, occurred_at=t1, recorded_at=t1,
        minutes_spent=10, outcome="request_addressed", outcome_summary="異租戶噪音",
        publication_id=None, report_version_id=None, corrects_id=f1["id"], version=1,
    )
    e.repo.replace_for_test(st_iso)
    _ov_iso, detail_iso = _cost_snap(t1)
    case_rows_iso, work_rows_iso = _case_and_work(detail_iso, cid, id_set | {other_tenant_corr_id})
    assert case_rows_iso[0]["sources"][0]["version"] == "2"
    assert [r["id"] for r in work_rows_iso] == [f1["id"]]

    # Unprovable historical case version must fail closed with gap (never guess or leak post-cutoff version).
    from modules.analytics.module_facts import CASE_VERSION_GAP
    st_gap = deepcopy(base_state)
    st_gap.cases[(e.TENANT, cid)].version = 6
    st_gap.cases[(e.TENANT, cid)].updated_at = t3 + timedelta(minutes=5)
    e.repo.replace_for_test(st_gap)
    ov_gap, detail_gap = _cost_snap(t1)
    case_rows_gap, _ = _case_and_work(detail_gap, cid, id_set)
    assert case_rows_gap == []
    assert CASE_VERSION_GAP in ov_gap["gaps"]
    assert CASE_VERSION_GAP in detail_gap["gaps"]
    assert ov_gap["state"] == "unavailable" and ov_gap["value"] is None


def test_ux5_kpi_dev27_save_case_progress_reclassification_and_continuity_ops():
    """UX5-KPI-DEV-27 Item 3: live official save_case_progress reclassification keeps prior complaint_rate intact."""
    from tests.modules.service_cases.conftest import NOTICE_EVIDENCE, create_case, log_outbound_notice

    def _read_case_metric(e, metric: str, at: datetime, cid: str):
        args = ("2026-11-23", "2026-11-24", "module_data", at.isoformat())
        overview = index(e.analytics.view(e.sup, *args))[metric]
        detail = e.analytics.records(e.sup, metric, *args, None, 0, 100)
        row = next(r for r in detail["records"] if r["id"] == cid)
        ver = next(ref["version"] for ref in row["sources"] if ref["resource"] == "service_case")
        return overview, row["context"]["category"], row["context"]["case_state"], ver

    # Path A: direct post-cutoff save_case_progress reclassification (billing -> complaint)
    e_a = _make_m13_annual_env()
    t0 = e_a.NOW
    cid_a = create_case(e_a.s, e_a.agent, "dev27-cat-a", category="billing").data["id"]
    before_a = _read_case_metric(e_a, "complaint_rate", t0, cid_a)
    assert (before_a[0]["numerator"], before_a[0]["denominator"], before_a[1], before_a[3]) == ("0", "2", "billing", "1")

    e_a.clock.advance(120)
    t1 = e_a.clock()
    changed_a = e_a.s.save_case_progress(
        e_a.agent, cid_a,
        {"note": "合成客戶表示不服處置", "next_step": "轉獨立處理", "category": "complaint"},
        expected_version=1, idempotency_key="dev27-reclass-a1",
    ).data
    assert changed_a["category"] == "complaint" and changed_a["version"] == 2
    after_a = _read_case_metric(e_a, "complaint_rate", t1, cid_a)
    assert (after_a[0]["numerator"], after_a[0]["denominator"], after_a[1], after_a[3]) == ("1", "2", "complaint", "2")
    assert _read_case_metric(e_a, "complaint_rate", t0, cid_a) == before_a
    assert _read_case_metric(e_a, "complaint_rate", t0.astimezone(TAIPEI), cid_a) == before_a
    _reverse_m13_state(e_a.repo)
    assert _read_case_metric(e_a, "complaint_rate", t0, cid_a) == before_a
    assert _read_case_metric(e_a, "complaint_rate", t1, cid_a) == after_a

    # Path B: continuity op (return_service_case) + multi-step reclassification (billing -> complaint -> billing)
    e_b = _make_m13_annual_env()
    bt0 = e_b.NOW
    cid_b = create_case(e_b.s, e_b.agent, "dev27-cat-b", category="billing").data["id"]
    e_b.clock.advance(60)
    bt1 = e_b.clock()
    ret = e_b.s.return_service_case(
        e_b.sup_actor, cid_b, {"reason_code": "need_detail", "note": "補查帳務"},
        expected_version=1, idempotency_key="dev27-return-b1",
    ).data
    assert ret["version"] == 2 and ret["category"] == "billing" and ret["state"] == "triaged"

    e_b.clock.advance(60)
    bt2 = e_b.clock()
    up = e_b.s.save_case_progress(
        e_b.agent, cid_b,
        {"note": "轉客訴審查", "next_step": "獨立處理", "category": "complaint"},
        expected_version=2, idempotency_key="dev27-reclass-b2",
    ).data
    assert up["version"] == 3 and up["category"] == "complaint"

    e_b.clock.advance(60)
    bt3_esc = e_b.clock()
    from tests.modules.service_cases.conftest import CONTEXT_EVIDENCE
    esc = e_b.s.escalate_service_case(
        e_b.agent, cid_b,
        {
            "target_queue": "service_supervisor", "reason_code": "complaint_review",
            "due_at": e_b.wire_time(bt3_esc + timedelta(days=1)),
            "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
        },
        expected_version=3, idempotency_key="dev27-escalate-b3",
    ).data
    assert esc["version"] == 4 and esc["state"] == "waiting_internal"

    e_b.clock.advance(60)
    bt3 = e_b.clock()
    asg = e_b.s.assign_service_case(
        e_b.sup_actor, cid_b, {"assignee_id": e_b.sup_actor.actor_id, "reason_code": "complaint_owner"},
        expected_version=4, idempotency_key="dev27-assign-b4",
    ).data
    assert asg["version"] == 5 and asg["state"] == "assigned"

    e_b.clock.advance(60)
    bt4 = e_b.clock()
    back = e_b.s.save_case_progress(
        e_b.sup_actor, cid_b,
        {"note": "確認仍屬帳務問題", "next_step": "退回帳務處理", "category": "billing"},
        expected_version=5, idempotency_key="dev27-reclass-b5",
    ).data
    assert back["version"] == 6 and back["category"] == "billing"

    b_expected = [
        (bt0, "0", "billing", "new", "1"),
        (bt1, "0", "billing", "triaged", "2"),
        (bt2, "1", "complaint", "triaged", "3"),
        (bt3_esc, "1", "complaint", "waiting_internal", "4"),
        (bt3, "1", "complaint", "assigned", "5"),
        (bt4, "0", "billing", "triaged", "6"),
    ]
    for at, num, cat, st, ver in b_expected:
        for query_at in (at, at.astimezone(TAIPEI)):
            ov, got_cat, got_st, got_ver = _read_case_metric(e_b, "complaint_rate", query_at, cid_b)
            assert (ov["numerator"], ov["denominator"], got_cat, got_st, got_ver) == (num, "2", cat, st, ver)
    _reverse_m13_state(e_b.repo)
    for at, num, cat, st, ver in b_expected:
        ov, got_cat, got_st, got_ver = _read_case_metric(e_b, "complaint_rate", at, cid_b)
        assert (ov["numerator"], ov["denominator"], got_cat, got_st, got_ver) == (num, "2", cat, st, ver)

    # Path C: resolve -> reopen -> official save_case_progress(complaint) keeps both complaint_rate and FCR intact
    e_c = _make_m13_annual_env()
    ct0 = e_c.NOW
    cid_c = create_case(e_c.s, e_c.agent, "dev27-cat-c", category="billing").data["id"]
    ver_c = log_outbound_notice(e_c.m13, e_c.agent, cid_c, 1, "dev27-c-notice")
    e_c.s.resolve_service_case(e_c.agent, cid_c, {
        "resolution_code": "fixed", "resolution_summary": "合成帳務說明",
        "customer_notice_evidence_id": NOTICE_EVIDENCE,
    }, expected_version=ver_c, idempotency_key="dev27-c-resolve")
    c_before = _read_case_metric(e_c, "complaint_rate", ct0, cid_c)
    f_before = _read_case_metric(e_c, "first_contact_resolution_rate", ct0, cid_c)
    assert (c_before[0]["numerator"], c_before[1], c_before[3]) == ("0", "billing", "3")
    assert (f_before[0]["numerator"], f_before[1], f_before[3]) == ("1", "billing", "3")

    e_c.clock.advance(60)
    e_c.s.reopen_service_case(e_c.agent, cid_c, {"reason_code": "same_problem"}, expected_version=3, idempotency_key="dev27-c-reopen")
    e_c.clock.advance(60)
    ct_re = e_c.clock()
    e_c.s.save_case_progress(
        e_c.agent, cid_c,
        {"note": "合成客戶不服", "next_step": "轉獨立處理", "category": "complaint"},
        expected_version=4, idempotency_key="dev27-c-reclass",
    )
    assert _read_case_metric(e_c, "complaint_rate", ct_re, cid_c)[0]["numerator"] == "1"
    assert _read_case_metric(e_c, "complaint_rate", ct0, cid_c) == c_before
    assert _read_case_metric(e_c, "first_contact_resolution_rate", ct0, cid_c) == f_before


def test_ux5_kpi_dev27_p1_m13_receipt_sla_contradiction_missing_and_continuity_ops():
    """PR #684 Codex2 R1 P1: cross-check receipts vs SLA events and distinguish write vs audit time."""
    from copy import deepcopy
    from modules.analytics.module_facts import CASE_CATEGORY_GAP, CASE_VERSION_GAP
    from tests.modules.service_cases.conftest import (
        CONTEXT_EVIDENCE,
        INTERACTION_CONTENT_ASSET,
        create_case,
    )

    day_s, day_e = "2026-11-23", "2026-11-24"

    def _query(e, cid: str, at: datetime):
        cost_ov = index(e.analytics.view(e.sup, day_s, day_e, "module_data", at.isoformat()))["service_cost_per_customer"]
        cost_rec = e.analytics.records(e.sup, "service_cost_per_customer", day_s, day_e, "module_data", at.isoformat(), None, 0, 100)
        comp_ov = index(e.analytics.view(e.sup, day_s, day_e, "module_data", at.isoformat()))["complaint_rate"]
        comp_rec = e.analytics.records(e.sup, "complaint_rate", day_s, day_e, "module_data", at.isoformat(), None, 0, 100)
        cost_rows = [r for r in cost_rec["records"] if r["id"] == cid and r["sources"][0]["resource"] == "service_case"]
        comp_row = next(r for r in comp_rec["records"] if r["id"] == cid)
        cost_ver = cost_rows[0]["sources"][0]["version"] if cost_rows else None
        comp_ver = next(ref["version"] for ref in comp_row["sources"] if ref["resource"] == "service_case")
        return {
            "cost_ver": cost_ver,
            "cost_rows": cost_rows,
            "cost_ov_gaps": cost_ov["gaps"],
            "cost_rec_gaps": cost_rec["gaps"],
            "comp_ver": comp_ver,
            "comp_cat": comp_row["context"]["category"],
            "comp_state": comp_row["context"]["case_state"],
            "comp_row_state": comp_row["state"],
            "comp_outcome": comp_row["outcome"],
            "comp_ov_gaps": comp_ov["gaps"],
            "comp_rec_gaps": comp_rec["gaps"],
        }

    def _tick_from(base: datetime):
        state = [base]

        def _tick():
            val = state[0]
            state[0] = val + timedelta(microseconds=1)
            return val

        return _tick, state

    def _tamper_receipt_updated_at(snap, op: str, cid: str, new_ts: datetime, wire_time_fn):
        st = deepcopy(snap)
        found = 0
        for k, rec in list(st.idempotency.items()):
            if rec.operation == op and rec.response_value.get("id") == cid:
                st.idempotency[k] = replace(rec, response_value={**rec.response_value, "updated_at": wire_time_fn(new_ts)})
                found += 1
        assert found == 1
        return st

    def _drop_receipt(snap, op: str, cid: str):
        st = deepcopy(snap)
        before = len(st.idempotency)
        st.idempotency = {
            k: v for k, v in st.idempotency.items()
            if not (v.operation == op and v.response_value.get("id") == cid)
        }
        assert len(st.idempotency) == before - 1
        return st

    def _drop_sla(snap, cid: str, action: str):
        st = deepcopy(snap)
        before = len(st.sla_events)
        st.sla_events = {
            k: v for k, v in st.sla_events.items()
            if not (v.case_id == cid and v.action == action)
        }
        assert len(st.sla_events) == before - 1
        return st

    # 1. Exact Codex2 P1 counterexamples A and B (save_case_progress with ticking clock).
    e = _make_m13_annual_env()
    cid = create_case(e.s, e.agent, "dev27-p1-billing-v1", category="billing").data["id"]

    e.clock.advance(60)
    t_prog = e.clock()
    tick_fn, tick_box = _tick_from(t_prog)
    e.s._clock = tick_fn
    r2 = e.s.save_case_progress(
        e.agent, cid,
        {"category": "complaint", "note": "轉客訴", "next_step": "獨立審查"},
        expected_version=1, idempotency_key="dev27-p1-progress-v2",
    )
    assert r2.data["version"] == 2

    e.clock.advance(60)
    t_ret = e.clock()
    tick_box[0] = t_ret
    r3 = e.s.return_service_case(
        e.sup_actor, cid,
        {"reason_code": "need_info", "note": "補件"},
        expected_version=2, idempotency_key="dev27-p1-return-v3",
    )
    assert r3.data["version"] == 3
    intact = deepcopy(e.repo.snapshot())

    # Confirm ticking clock produced SLA progress at T and audit at T+1us.
    prog_sla = [ev for ev in intact.sla_events.values() if ev.case_id == cid and ev.action == "progress"]
    prog_aud = [ev for ev in intact.audit_events if ev.aggregate_id == cid and ev.action == "m13.save_case_progress"]
    assert len(prog_sla) == 1 and prog_sla[0].occurred_at == t_prog
    assert len(prog_aud) == 1 and prog_aud[0].recorded_at == t_prog + timedelta(microseconds=1)

    # 1a. Intact control (UTC, Taipei, reversed order).
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(intact))
        if rev:
            _reverse_m13_state(e.repo)
        for q_at in (t_prog - timedelta(seconds=1), (t_prog - timedelta(seconds=1)).astimezone(TAIPEI)):
            got = _query(e, cid, q_at)
            assert got["cost_ver"] == "1" and CASE_VERSION_GAP not in got["cost_ov_gaps"]
            assert got["comp_ver"] == "1" and got["comp_cat"] == "billing"
            assert got["comp_row_state"] == "observed" and got["comp_ov_gaps"] == []
        for q_at in (t_prog, t_prog.astimezone(TAIPEI)):
            got = _query(e, cid, q_at)
            assert got["cost_ver"] == "2" and CASE_VERSION_GAP not in got["cost_ov_gaps"]
            assert got["comp_ver"] == "2" and got["comp_cat"] == "complaint"
            assert got["comp_row_state"] == "observed" and got["comp_ov_gaps"] == []

    # 1b. Counterexample A: tamper ONLY v2 receipt updated_at -> T-1s (keep audit, completed_at, SLA).
    st_a = _tamper_receipt_updated_at(intact, "save_case_progress", cid, t_prog - timedelta(seconds=1), e.wire_time)
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(st_a))
        if rev:
            _reverse_m13_state(e.repo)
        for q_at in (t_prog - timedelta(seconds=1), (t_prog - timedelta(seconds=1)).astimezone(TAIPEI), t_prog):
            got = _query(e, cid, q_at)
            assert got["cost_rows"] == [] and got["cost_ver"] is None
            assert CASE_VERSION_GAP in got["cost_ov_gaps"] and CASE_VERSION_GAP in got["cost_rec_gaps"]
            assert got["comp_row_state"] == "diagnostic" and got["comp_cat"] is None
            assert got["comp_state"] is None and got["comp_outcome"] is None
            assert got["comp_ov_gaps"] == [CASE_CATEGORY_GAP] and got["comp_rec_gaps"] == [CASE_CATEGORY_GAP]

    # 1c. Counterexample B: remove ONLY save_case_progress receipt (keep SLA at T, audit at T+1us).
    st_b = _drop_receipt(intact, "save_case_progress", cid)
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(st_b))
        if rev:
            _reverse_m13_state(e.repo)
        for q_at in (t_prog, t_prog.astimezone(TAIPEI)):
            got = _query(e, cid, q_at)
            assert got["cost_ver"] == "2" and CASE_VERSION_GAP not in got["cost_ov_gaps"]
            assert got["comp_ver"] == "2" and got["comp_row_state"] == "diagnostic"
            assert got["comp_cat"] is None and got["comp_state"] is None
            assert got["comp_ov_gaps"] == [CASE_CATEGORY_GAP] and got["comp_rec_gaps"] == [CASE_CATEGORY_GAP]
        got_pre = _query(e, cid, t_prog - timedelta(seconds=1))
        assert got_pre["cost_ver"] == "1" and CASE_VERSION_GAP not in got_pre["cost_ov_gaps"]
        assert got_pre["comp_ver"] == "1" and got_pre["comp_cat"] == "billing"
        assert got_pre["comp_row_state"] == "observed" and got_pre["comp_ov_gaps"] == []

    # 1d. Counterexample B-audit-only: remove BOTH receipt and SLA progress (audit only at T+1us).
    st_b_aud = _drop_sla(st_b, cid, "progress")
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(st_b_aud))
        if rev:
            _reverse_m13_state(e.repo)
        got_t = _query(e, cid, t_prog)
        assert got_t["cost_rows"] == [] and CASE_VERSION_GAP in got_t["cost_ov_gaps"]
        assert got_t["comp_row_state"] == "diagnostic" and got_t["comp_cat"] is None
        assert got_t["comp_ov_gaps"] == [CASE_CATEGORY_GAP]
        got_aud = _query(e, cid, t_prog + timedelta(microseconds=1))
        assert got_aud["cost_ver"] == "2" and CASE_VERSION_GAP not in got_aud["cost_ov_gaps"]
        assert got_aud["comp_row_state"] == "diagnostic" and got_aud["comp_cat"] is None
        assert got_aud["comp_ov_gaps"] == [CASE_CATEGORY_GAP]

    # 2. Continuity op: returned (return_service_case) with ticking clock.
    e_r = _make_m13_annual_env()
    cid_r = create_case(e_r.s, e_r.agent, "dev27-p1-ret-v1", category="billing").data["id"]
    e_r.clock.advance(60)
    t_r2 = e_r.clock()
    r_tick, r_box = _tick_from(t_r2)
    e_r.s._clock = r_tick
    assert e_r.s.return_service_case(
        e_r.sup_actor, cid_r, {"reason_code": "missing_doc", "note": "補查帳務"},
        expected_version=1, idempotency_key="dev27-p1-ret-v2",
    ).data["version"] == 2
    e_r.clock.advance(60)
    r_box[0] = e_r.clock()
    assert e_r.s.return_service_case(
        e_r.sup_actor, cid_r, {"reason_code": "still_missing", "note": "再次退回"},
        expected_version=2, idempotency_key="dev27-p1-ret-v3",
    ).data["version"] == 3
    snap_r = deepcopy(e_r.repo.snapshot())

    # Intact returned control (including reversed order).
    for rev in (False, True):
        e_r.repo.replace_for_test(deepcopy(snap_r))
        if rev:
            _reverse_m13_state(e_r.repo)
        got_pre = _query(e_r, cid_r, t_r2 - timedelta(seconds=1))
        assert (got_pre["cost_ver"], got_pre["comp_ver"], got_pre["comp_cat"], got_pre["comp_state"]) == ("1", "1", "billing", "new")
        got_at = _query(e_r, cid_r, t_r2)
        assert (got_at["cost_ver"], got_at["comp_ver"], got_at["comp_cat"], got_at["comp_state"]) == ("2", "2", "billing", "triaged")

    # Tampered v2 return_service_case receipt updated_at -> T-1s (two return_service_case receipts exist).
    st_r_tamp = deepcopy(snap_r)
    for k, rec in list(st_r_tamp.idempotency.items()):
        if (rec.operation == "return_service_case" and rec.response_value.get("id") == cid_r
                and rec.response_value.get("version") == 2):
            st_r_tamp.idempotency[k] = replace(
                rec, response_value={**rec.response_value, "updated_at": e_r.wire_time(t_r2 - timedelta(seconds=1))},
            )
    for rev in (False, True):
        e_r.repo.replace_for_test(deepcopy(st_r_tamp))
        if rev:
            _reverse_m13_state(e_r.repo)
        got_bad = _query(e_r, cid_r, t_r2 - timedelta(seconds=1))
        assert got_bad["cost_rows"] == [] and CASE_VERSION_GAP in got_bad["cost_ov_gaps"]
        assert got_bad["comp_row_state"] == "diagnostic" and got_bad["comp_cat"] is None
        assert got_bad["comp_ov_gaps"] == [CASE_CATEGORY_GAP]

    # Missing v2 return_service_case receipt (SLA returned at T, audit at T+1us).
    st_r_drop = deepcopy(snap_r)
    st_r_drop.idempotency = {
        k: v for k, v in st_r_drop.idempotency.items()
        if not (v.operation == "return_service_case" and v.response_value.get("id") == cid_r and v.response_value.get("version") == 2)
    }
    for rev in (False, True):
        e_r.repo.replace_for_test(deepcopy(st_r_drop))
        if rev:
            _reverse_m13_state(e_r.repo)
        got_r = _query(e_r, cid_r, t_r2)
        assert got_r["cost_ver"] == "2" and CASE_VERSION_GAP not in got_r["cost_ov_gaps"]
        assert got_r["comp_ver"] == "2" and got_r["comp_cat"] == "billing" and got_r["comp_state"] is None
        assert got_r["comp_ov_gaps"] == []

    # Missing v2 receipt AND SLA returned (audit-only at T+1us).
    st_r_aud = deepcopy(st_r_drop)
    earliest_ret_key = min(
        (k for k, ev in st_r_aud.sla_events.items() if ev.case_id == cid_r and ev.action == "returned"),
        key=lambda k: st_r_aud.sla_events[k].occurred_at,
    )
    del st_r_aud.sla_events[earliest_ret_key]
    e_r.repo.replace_for_test(st_r_aud)
    got_r_aud = _query(e_r, cid_r, t_r2)
    assert got_r_aud["cost_rows"] == [] and CASE_VERSION_GAP in got_r_aud["cost_ov_gaps"]

    # 3. Continuity op: joined (link_original_case) + cascaded joined with ticking clock.
    e_j = _make_m13_annual_env()
    orig_j = create_case(e_j.s, e_j.agent, "dev27-p1-orig", category="billing").data["id"]
    e_j.clock.advance(10)
    dup_j = create_case(e_j.s, e_j.agent, "dev27-p1-dup", category="billing").data["id"]
    e_j.clock.advance(50)
    t_j2 = e_j.clock()
    j_tick, j_box = _tick_from(t_j2)
    e_j.s._clock = j_tick
    assert e_j.s.link_original_case(
        e_j.agent, dup_j, {"original_case_id": orig_j, "reason_code": "duplicate_report"},
        expected_version=1, idempotency_key="dev27-p1-join-v2",
    ).data["version"] == 2
    e_j.clock.advance(60)
    t_j3 = e_j.clock()
    j_box[0] = t_j3
    assert e_j.s.add_case_interaction(
        e_j.agent, dup_j,
        {
            "channel": "email", "direction": "inbound",
            "occurred_at": e_j.wire_time(t_j3),
            "content_asset_id": INTERACTION_CONTENT_ASSET,
            "summary": "客戶補充說明",
        },
        expected_version=2, idempotency_key="dev27-p1-join-int-v3",
    ).status == 201
    snap_j = deepcopy(e_j.repo.snapshot())

    for rev in (False, True):
        e_j.repo.replace_for_test(deepcopy(snap_j))
        if rev:
            _reverse_m13_state(e_j.repo)
        got_pre = _query(e_j, dup_j, t_j2 - timedelta(seconds=1))
        assert (got_pre["cost_ver"], got_pre["comp_ver"], got_pre["comp_cat"], got_pre["comp_state"]) == ("1", "1", "billing", "new")
        got_at = _query(e_j, dup_j, t_j2)
        assert (got_at["cost_ver"], got_at["comp_ver"], got_at["comp_cat"], got_at["comp_state"]) == ("2", "2", "billing", "closed")

    st_j_tamp = _tamper_receipt_updated_at(snap_j, "link_original_case", dup_j, t_j2 - timedelta(seconds=1), e_j.wire_time)
    for rev in (False, True):
        e_j.repo.replace_for_test(deepcopy(st_j_tamp))
        if rev:
            _reverse_m13_state(e_j.repo)
        got_bad = _query(e_j, dup_j, t_j2 - timedelta(seconds=1))
        assert got_bad["cost_rows"] == [] and CASE_VERSION_GAP in got_bad["cost_ov_gaps"]
        assert got_bad["comp_row_state"] == "diagnostic" and got_bad["comp_cat"] is None
        assert got_bad["comp_ov_gaps"] == [CASE_CATEGORY_GAP]

    st_j_drop = _drop_receipt(snap_j, "link_original_case", dup_j)
    for rev in (False, True):
        e_j.repo.replace_for_test(deepcopy(st_j_drop))
        if rev:
            _reverse_m13_state(e_j.repo)
        got_j = _query(e_j, dup_j, t_j2)
        assert got_j["cost_ver"] == "2" and CASE_VERSION_GAP not in got_j["cost_ov_gaps"]
        assert got_j["comp_ver"] == "2" and got_j["comp_cat"] == "billing" and got_j["comp_state"] == "closed"
        assert got_j["comp_ov_gaps"] == []

    st_j_aud = _drop_sla(st_j_drop, dup_j, "joined")
    e_j.repo.replace_for_test(st_j_aud)
    got_j_aud = _query(e_j, dup_j, t_j2)
    assert got_j_aud["cost_rows"] == [] and CASE_VERSION_GAP in got_j_aud["cost_ov_gaps"]

    # Cascaded joined: dup2 -> dup1 at T, then dup1 -> orig at T+60s bumps dup2 to v3 via SLA joined only.
    e_jc = _make_m13_annual_env()
    c_orig = create_case(e_jc.s, e_jc.agent, "dev27-p1-c-orig", category="billing").data["id"]
    e_jc.clock.advance(10)
    c_dup1 = create_case(e_jc.s, e_jc.agent, "dev27-p1-c-dup1", category="billing").data["id"]
    e_jc.clock.advance(10)
    c_dup2 = create_case(e_jc.s, e_jc.agent, "dev27-p1-c-dup2", category="billing").data["id"]
    e_jc.clock.advance(40)
    t_jc1 = e_jc.clock()
    jc_tick, jc_box = _tick_from(t_jc1)
    e_jc.s._clock = jc_tick
    assert e_jc.s.link_original_case(
        e_jc.agent, c_dup2, {"original_case_id": c_dup1, "reason_code": "dup_2_to_1"},
        expected_version=1, idempotency_key="dev27-p1-cjoin-1",
    ).data["version"] == 2
    e_jc.clock.advance(60)
    t_jc2 = e_jc.clock()
    jc_box[0] = t_jc2
    assert e_jc.s.link_original_case(
        e_jc.agent, c_dup1, {"original_case_id": c_orig, "reason_code": "dup_1_to_orig"},
        expected_version=1, idempotency_key="dev27-p1-cjoin-2",
    ).data["version"] == 2
    assert e_jc.s.get_service_case(e_jc.agent, c_dup2).data["version"] == 3
    snap_jc = deepcopy(e_jc.repo.snapshot())
    for rev in (False, True):
        e_jc.repo.replace_for_test(deepcopy(snap_jc))
        if rev:
            _reverse_m13_state(e_jc.repo)
        g0 = _query(e_jc, c_dup2, t_jc1 - timedelta(seconds=1))
        g1 = _query(e_jc, c_dup2, t_jc1)
        g2 = _query(e_jc, c_dup2, t_jc2)
        assert (g0["cost_ver"], g0["comp_ver"], g0["comp_cat"], g0["comp_state"]) == ("1", "1", "billing", "new")
        assert (g1["cost_ver"], g1["comp_ver"], g1["comp_cat"], g1["comp_state"]) == ("2", "2", "billing", "closed")
        assert (g2["cost_ver"], g2["comp_ver"], g2["comp_cat"], g2["comp_state"]) == ("3", "3", "billing", "closed")

    # 4. Continuity op: research_requested (request_case_research) with ticking clock.
    e_q = _make_m13_annual_env()
    cid_q = create_case(e_q.s, e_q.agent, "dev27-p1-rq", category="research_question").data["id"]
    e_q.clock.advance(10)
    assert e_q.s.escalate_service_case(
        e_q.agent, cid_q,
        {
            "target_queue": "analyst", "target_actor_id": e_q.analyst.actor_id,
            "reason_code": "needs_advice", "due_at": e_q.wire_time(e_q.clock() + timedelta(days=1)),
            "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
        },
        expected_version=1, idempotency_key="dev27-p1-rq-esc-v2",
    ).data["version"] == 2
    e_q.clock.advance(50)
    t_q3 = e_q.clock()
    q_tick, q_box = _tick_from(t_q3)
    e_q.s._clock = q_tick
    rq_resp = e_q.s.request_case_research(
        e_q.analyst, cid_q,
        {"question": "合成研究問題", "scope": "基本面"},
        expected_version=2, idempotency_key="dev27-p1-rq-req-v3",
    ).data
    assert rq_resp["version"] == 3
    # Authorize reads qualifications using _clock before mutate reads now, so anchor on the actual write timestamp.
    t_q3 = datetime.fromisoformat(rq_resp["updated_at"].replace("Z", "+00:00"))
    e_q.clock.advance(60)
    q_box[0] = e_q.clock()
    assert e_q.s.return_service_case(
        e_q.sup_actor, cid_q, {"reason_code": "need_detail", "note": "補件"},
        expected_version=3, idempotency_key="dev27-p1-rq-ret-v4",
    ).data["version"] == 4
    snap_q = deepcopy(e_q.repo.snapshot())
    rq_sla = [ev for ev in snap_q.sla_events.values() if ev.case_id == cid_q and ev.action == "research_requested"]
    rq_aud = [ev for ev in snap_q.audit_events if ev.aggregate_id == cid_q and ev.action == "m13.request_case_research"]
    assert len(rq_sla) == 1 and rq_sla[0].occurred_at == t_q3
    assert len(rq_aud) == 1 and rq_aud[0].recorded_at > t_q3

    for rev in (False, True):
        e_q.repo.replace_for_test(deepcopy(snap_q))
        if rev:
            _reverse_m13_state(e_q.repo)
        got_pre = _query(e_q, cid_q, t_q3 - timedelta(seconds=1))
        assert (got_pre["cost_ver"], got_pre["comp_ver"], got_pre["comp_cat"], got_pre["comp_state"]) == ("2", "2", "research_question", "assigned")
        got_pre_us = _query(e_q, cid_q, t_q3 - timedelta(microseconds=1))
        assert (got_pre_us["cost_ver"], got_pre_us["comp_ver"], got_pre_us["comp_cat"], got_pre_us["comp_state"]) == ("2", "2", "research_question", "assigned")
        got_at = _query(e_q, cid_q, t_q3)
        assert (got_at["cost_ver"], got_at["comp_ver"], got_at["comp_cat"], got_at["comp_state"]) == ("3", "3", "research_question", "assigned")

    st_q_tamp = _tamper_receipt_updated_at(snap_q, "request_case_research", cid_q, t_q3 - timedelta(seconds=1), e_q.wire_time)
    for rev in (False, True):
        e_q.repo.replace_for_test(deepcopy(st_q_tamp))
        if rev:
            _reverse_m13_state(e_q.repo)
        got_bad = _query(e_q, cid_q, t_q3 - timedelta(seconds=1))
        assert got_bad["cost_rows"] == [] and CASE_VERSION_GAP in got_bad["cost_ov_gaps"]
        assert got_bad["comp_row_state"] == "diagnostic" and got_bad["comp_cat"] is None
        assert got_bad["comp_ov_gaps"] == [CASE_CATEGORY_GAP]

    st_q_drop = _drop_receipt(snap_q, "request_case_research", cid_q)
    for rev in (False, True):
        e_q.repo.replace_for_test(deepcopy(st_q_drop))
        if rev:
            _reverse_m13_state(e_q.repo)
        got_q = _query(e_q, cid_q, t_q3)
        assert got_q["cost_ver"] == "3" and CASE_VERSION_GAP not in got_q["cost_ov_gaps"]
        assert got_q["comp_ver"] == "3" and got_q["comp_cat"] == "research_question" and got_q["comp_state"] == "assigned"
        assert got_q["comp_ov_gaps"] == []

    st_q_aud = _drop_sla(st_q_drop, cid_q, "research_requested")
    e_q.repo.replace_for_test(st_q_aud)
    got_q_aud = _query(e_q, cid_q, t_q3)
    assert got_q_aud["cost_rows"] == [] and CASE_VERSION_GAP in got_q_aud["cost_ov_gaps"]


def test_ux5_kpi_dev27_p1_fulfillment_receipt_cross_check_and_cutoff():
    """PR #684 Codex2 R2 P1: cross-check fulfillments against official receipts without completed_at substitution."""
    from copy import deepcopy
    from modules.analytics.module_facts import CASE_VERSION_GAP
    from tests.modules.service_cases.conftest import OTHER_TENANT, create_case

    day_s, day_e = "2026-11-23", "2026-11-24"

    def _cost_snap(env, at: datetime, target_cid: str, work_ids: set[str]):
        ov = index(env.analytics.view(env.sup, day_s, day_e, "module_data", at.isoformat()))["service_cost_per_customer"]
        det = env.analytics.records(env.sup, "service_cost_per_customer", day_s, day_e, "module_data", at.isoformat(), None, 0, 100)
        case_rows = [r for r in det["records"] if r["id"] == target_cid and r["sources"][0]["resource"] == "service_case"]
        work_rows = [r for r in det["records"] if r["id"] in work_ids and r["sources"][0]["resource"] == "service_fulfillment"]
        return ov, det, case_rows, work_rows

    def _tick_from(start: datetime):
        box = [start]

        def _tick():
            val = box[0]
            box[0] = val + timedelta(microseconds=1)
            return val

        return _tick, box

    e = _make_m13_annual_env()
    t0 = e.NOW
    cid = create_case(e.s, e.agent, "dev27-r2-fulf-001", category="billing").data["id"]

    # Ticking clock: completed_at and audit.recorded_at are strictly later than write recorded_at.
    e.clock.advance(60)
    t1_base = e.clock()
    tick_fn, tick_box = _tick_from(t1_base)
    e.s._clock = tick_fn
    f1 = e.s.record_service_fulfillment(
        e.agent, cid,
        {
            "occurred_at": e.wire_time(t1_base),
            "minutes_spent": 18,
            "outcome": "request_addressed",
            "outcome_summary": "合成初次工時紀錄",
        },
        expected_version=1,
        idempotency_key="dev27-r2-fulf-01",
    ).data
    t1 = datetime.fromisoformat(f1["recorded_at"].replace("Z", "+00:00"))

    e.clock.advance(60)
    tick_box[0] = e.clock()
    f2 = e.s.correct_fulfillment_time(
        e.agent, cid, f1["id"],
        {"minutes_spent": 15, "reason": "第一次更正"},
        expected_version=2,
        idempotency_key="dev27-r2-corr-01",
    ).data
    t2 = datetime.fromisoformat(f2["recorded_at"].replace("Z", "+00:00"))

    e.clock.advance(60)
    tick_box[0] = e.clock()
    f3 = e.s.correct_fulfillment_time(
        e.agent, cid, f2["id"],
        {"minutes_spent": 14, "reason": "第二次更正"},
        expected_version=3,
        idempotency_key="dev27-r2-corr-02",
    ).data
    t3 = datetime.fromisoformat(f3["recorded_at"].replace("Z", "+00:00"))

    base_state = deepcopy(e.repo.snapshot())
    id_set = {f1["id"], f2["id"], f3["id"]}

    # Verify ticking clock produced completed_at > recorded_at and audit.recorded_at > recorded_at.
    for fid, rec_ts in ((f1["id"], t1), (f2["id"], t2), (f3["id"], t3)):
        r_recs = [
            rec for rec in base_state.idempotency.values()
            if rec.operation in {"record_service_fulfillment", "correct_fulfillment_time"}
            and rec.response_value.get("id") == fid
        ]
        assert len(r_recs) == 1 and r_recs[0].completed_at > rec_ts
        a_recs = [
            ev for ev in base_state.audit_events
            if ev.aggregate_type == "service_fulfillment" and ev.aggregate_id == fid
        ]
        assert len(a_recs) == 1 and a_recs[0].recorded_at > rec_ts

    # 1. Intact control (UTC, Taipei, reversed order).
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(base_state))
        if rev:
            _reverse_m13_state(e.repo)
        for at, exp_ver, exp_work in (
            (t0, "1", []),
            (t1, "2", [f1["id"]]),
            (t2, "3", [f2["id"]]),
            (t3, "4", [f3["id"]]),
        ):
            for q_at in (at, at.astimezone(TAIPEI)):
                ov, det, case_rows, work_rows = _cost_snap(e, q_at, cid, id_set)
                assert CASE_VERSION_GAP not in ov["gaps"] and CASE_VERSION_GAP not in det["gaps"]
                assert [r["sources"][0]["version"] for r in case_rows] == [exp_ver]
                assert [r["id"] for r in work_rows] == exp_work

    # 2. Codex2 exact probe: tamper ONLY f2.recorded_at -> t1 (keep receipt recorded_at=t2).
    st_f2_store = deepcopy(base_state)
    st_f2_store.fulfillments[(e.TENANT, f2["id"])] = replace(st_f2_store.fulfillments[(e.TENANT, f2["id"])], recorded_at=t1)
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(st_f2_store))
        if rev:
            _reverse_m13_state(e.repo)
        for at in (t1, t2, t3):
            for q_at in (at, at.astimezone(TAIPEI)):
                ov, det, case_rows, work_rows = _cost_snap(e, q_at, cid, id_set)
                assert case_rows == [] and work_rows == []
                assert CASE_VERSION_GAP in ov["gaps"] and CASE_VERSION_GAP in det["gaps"]

    # 3. Reverse tamper on f2: receipt recorded_at -> t1 (store stays t2); completed_at < recorded_at; missing f2 receipt.
    st_f2_rec = deepcopy(base_state)
    for k, rec in list(st_f2_rec.idempotency.items()):
        if rec.operation == "correct_fulfillment_time" and rec.response_value.get("id") == f2["id"]:
            st_f2_rec.idempotency[k] = replace(rec, response_value={**rec.response_value, "recorded_at": e.wire_time(t1)})

    st_f2_comp = deepcopy(base_state)
    for k, rec in list(st_f2_comp.idempotency.items()):
        if rec.operation == "correct_fulfillment_time" and rec.response_value.get("id") == f2["id"]:
            st_f2_comp.idempotency[k] = replace(rec, completed_at=t2 - timedelta(microseconds=1))

    st_f2_miss = deepcopy(base_state)
    st_f2_miss.idempotency = {
        k: v for k, v in st_f2_miss.idempotency.items()
        if not (v.operation == "correct_fulfillment_time" and v.response_value.get("id") == f2["id"])
    }

    for bad_state in (st_f2_rec, st_f2_comp, st_f2_miss):
        for rev in (False, True):
            e.repo.replace_for_test(deepcopy(bad_state))
            if rev:
                _reverse_m13_state(e.repo)
            for at in (t1, t2, t3):
                ov, det, case_rows, work_rows = _cost_snap(e, at, cid, id_set)
                assert case_rows == [] and work_rows == []
                assert CASE_VERSION_GAP in ov["gaps"] and CASE_VERSION_GAP in det["gaps"]

    # 4. Initial fulfillment f1 tamper (store -> t0, receipt -> t0, and missing receipt).
    st_f1_store = deepcopy(base_state)
    st_f1_store.fulfillments[(e.TENANT, f1["id"])] = replace(st_f1_store.fulfillments[(e.TENANT, f1["id"])], recorded_at=t0)

    st_f1_rec = deepcopy(base_state)
    for k, rec in list(st_f1_rec.idempotency.items()):
        if rec.operation == "record_service_fulfillment" and rec.response_value.get("id") == f1["id"]:
            st_f1_rec.idempotency[k] = replace(rec, response_value={**rec.response_value, "recorded_at": e.wire_time(t0)})

    st_f1_miss = deepcopy(base_state)
    st_f1_miss.idempotency = {
        k: v for k, v in st_f1_miss.idempotency.items()
        if not (v.operation == "record_service_fulfillment" and v.response_value.get("id") == f1["id"])
    }

    for bad_state in (st_f1_store, st_f1_rec, st_f1_miss):
        for rev in (False, True):
            e.repo.replace_for_test(deepcopy(bad_state))
            if rev:
                _reverse_m13_state(e.repo)
            for at in (t0, t1):
                ov, det, case_rows, work_rows = _cost_snap(e, at, cid, id_set)
                assert case_rows == [] and work_rows == []
                assert CASE_VERSION_GAP in ov["gaps"] and CASE_VERSION_GAP in det["gaps"]

    # 5. Same-case independent fulfillment g1 stays visible when only f2 is tampered;
    #    cross-tenant OTHER_TENANT fulfillment/receipt with same id must not affect TENANT.
    e_ind = _make_m13_annual_env()
    cid_ind = create_case(e_ind.s, e_ind.agent, "dev27-r2-ind-001", category="billing").data["id"]
    e_ind.clock.advance(60)
    ti1 = e_ind.clock()
    ga = e_ind.s.record_service_fulfillment(
        e_ind.agent, cid_ind,
        {"occurred_at": e_ind.wire_time(ti1), "minutes_spent": 10, "outcome": "request_addressed", "outcome_summary": "A"},
        expected_version=1, idempotency_key="dev27-r2-ind-a",
    ).data
    e_ind.clock.advance(60)
    ti2 = e_ind.clock()
    gb = e_ind.s.record_service_fulfillment(
        e_ind.agent, cid_ind,
        {"occurred_at": e_ind.wire_time(ti2), "minutes_spent": 12, "outcome": "request_addressed", "outcome_summary": "B"},
        expected_version=2, idempotency_key="dev27-r2-ind-b",
    ).data
    e_ind.clock.advance(60)
    ti3 = e_ind.clock()
    ga2 = e_ind.s.correct_fulfillment_time(
        e_ind.agent, cid_ind, ga["id"],
        {"minutes_spent": 8, "reason": "更正 A"},
        expected_version=3, idempotency_key="dev27-r2-ind-a2",
    ).data
    st_ind = deepcopy(e_ind.repo.snapshot())
    st_ind.fulfillments[(e_ind.TENANT, ga2["id"])] = replace(st_ind.fulfillments[(e_ind.TENANT, ga2["id"])], recorded_at=ti1)
    ind_ids = {ga["id"], gb["id"], ga2["id"]}
    for rev in (False, True):
        e_ind.repo.replace_for_test(deepcopy(st_ind))
        if rev:
            _reverse_m13_state(e_ind.repo)
        ov_i, det_i, case_rows_i, work_rows_i = _cost_snap(e_ind, ti2, cid_ind, ind_ids)
        assert case_rows_i == [] and CASE_VERSION_GAP in ov_i["gaps"] and CASE_VERSION_GAP in det_i["gaps"]
        assert [r["id"] for r in work_rows_i] == [gb["id"]]

    st_xt = deepcopy(base_state)
    st_xt.fulfillments[(OTHER_TENANT, f2["id"])] = replace(
        st_xt.fulfillments[(e.TENANT, f2["id"])], tenant_id=OTHER_TENANT, recorded_at=t1,
    )
    e.repo.replace_for_test(st_xt)
    ov_xt, det_xt, case_rows_xt, work_rows_xt = _cost_snap(e, t1, cid, id_set)
    assert CASE_VERSION_GAP not in ov_xt["gaps"] and CASE_VERSION_GAP not in det_xt["gaps"]
    assert [r["sources"][0]["version"] for r in case_rows_xt] == ["2"]
    assert [r["id"] for r in work_rows_xt] == [f1["id"]]


def test_ux5_kpi_dev27_p1_unlocated_reclassification_version_and_provable_controls():
    """PR #684 Codex2 R2 P1: fail closed with CASE_CATEGORY_GAP when an unlocated version may cross cutoff."""
    from copy import deepcopy
    from modules.analytics.module_facts import CASE_CATEGORY_GAP, CASE_VERSION_GAP
    from tests.modules.service_cases.conftest import create_case

    day_s, day_e = "2026-11-23", "2026-11-24"

    def _query(e, cid: str, at: datetime):
        cost_ov = index(e.analytics.view(e.sup, day_s, day_e, "module_data", at.isoformat()))["service_cost_per_customer"]
        cost_rec = e.analytics.records(e.sup, "service_cost_per_customer", day_s, day_e, "module_data", at.isoformat(), None, 0, 100)
        comp_ov = index(e.analytics.view(e.sup, day_s, day_e, "module_data", at.isoformat()))["complaint_rate"]
        comp_rec = e.analytics.records(e.sup, "complaint_rate", day_s, day_e, "module_data", at.isoformat(), None, 0, 100)
        cost_rows = [r for r in cost_rec["records"] if r["id"] == cid and r["sources"][0]["resource"] == "service_case"]
        comp_row = next(r for r in comp_rec["records"] if r["id"] == cid)
        return {
            "cost_ver": cost_rows[0]["sources"][0]["version"] if cost_rows else None,
            "cost_ov_gaps": cost_ov["gaps"],
            "cost_rec_gaps": cost_rec["gaps"],
            "comp_ov": (comp_ov["state"], comp_ov["numerator"], comp_ov["denominator"], comp_ov["gaps"]),
            "comp_rec_gaps": comp_rec["gaps"],
            "comp_row": (
                comp_row["state"], comp_row["outcome"], comp_row["denominator"],
                comp_row["context"]["category"], comp_row["context"]["case_state"],
                comp_row["sources"][0]["version"],
            ),
        }

    def _tick_from(start: datetime):
        box = [start]

        def _tick():
            val = box[0]
            box[0] = val + timedelta(microseconds=1)
            return val

        return _tick, box

    def _drop_v2_all(snap, op: str, cid: str, sla_action: str, audit_action: str, ver: int = 2):
        st = deepcopy(snap)
        st.idempotency = {
            k: v for k, v in st.idempotency.items()
            if not (v.operation == op and v.response_value.get("id") == cid and v.response_value.get("version") == ver)
        }
        if sla_action:
            st.sla_events = {
                k: v for k, v in st.sla_events.items()
                if not (v.case_id == cid and v.action == sla_action)
            }
        st.audit_events = [
            ev for ev in st.audit_events
            if not (ev.aggregate_id == cid and ev.action == audit_action and ev.aggregate_version == ver)
        ]
        return st

    # 1. Codex2 exact probe: v1 (billing) -> v2 (save_case_progress -> complaint, ALL evidence removed) -> v3 (returned).
    e = _make_m13_annual_env()
    cid = create_case(e.s, e.agent, "dev27-r2-cat-001", category="billing").data["id"]
    e.clock.advance(60)
    t_prog = e.clock()
    tick_fn, tick_box = _tick_from(t_prog)
    e.s._clock = tick_fn
    assert e.s.save_case_progress(
        e.agent, cid,
        {"category": "complaint", "note": "轉客訴", "next_step": "獨立審查"},
        expected_version=1, idempotency_key="dev27-r2-cat-v2",
    ).data["version"] == 2
    e.clock.advance(60)
    tick_box[0] = e.clock()
    assert e.s.return_service_case(
        e.sup_actor, cid,
        {"reason_code": "need_info", "note": "補件"},
        expected_version=2, idempotency_key="dev27-r2-cat-v3",
    ).data["version"] == 3
    intact = deepcopy(e.repo.snapshot())
    missing_v2 = _drop_v2_all(intact, "save_case_progress", cid, "progress", "m13.save_case_progress", ver=2)

    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(intact))
        if rev:
            _reverse_m13_state(e.repo)
        g_ok = _query(e, cid, t_prog)
        assert g_ok["cost_ver"] == "2" and CASE_VERSION_GAP not in g_ok["cost_ov_gaps"]
        assert g_ok["comp_ov"] == ("complete", "1", "2", []) and g_ok["comp_rec_gaps"] == []
        assert g_ok["comp_row"] == ("observed", "complaint", "1", "complaint", "triaged", "2")

        e.repo.replace_for_test(deepcopy(missing_v2))
        if rev:
            _reverse_m13_state(e.repo)
        for q_at in (t_prog, t_prog.astimezone(TAIPEI), t_prog - timedelta(seconds=1)):
            g_bad = _query(e, cid, q_at)
            assert g_bad["cost_ver"] is None
            assert CASE_VERSION_GAP in g_bad["cost_ov_gaps"] and CASE_VERSION_GAP in g_bad["cost_rec_gaps"]
            assert g_bad["comp_ov"] == ("unavailable", None, None, [CASE_CATEGORY_GAP])
            assert g_bad["comp_rec_gaps"] == [CASE_CATEGORY_GAP]
            assert g_bad["comp_row"] == ("diagnostic", None, "0", None, None, "1")

    # 2. Unlocated v2 followed by non-versioned v3 (add_case_interaction at t3 > cutoff, 3 not in ver_info).
    from tests.modules.service_cases.conftest import INTERACTION_CONTENT_ASSET
    e_nv = _make_m13_annual_env()
    cid_nv = create_case(e_nv.s, e_nv.agent, "dev27-r2-nv-001", category="billing").data["id"]
    e_nv.clock.advance(60)
    t_nv2 = e_nv.clock()
    assert e_nv.s.save_case_progress(
        e_nv.agent, cid_nv,
        {"category": "complaint", "note": "轉客訴", "next_step": "獨立審查"},
        expected_version=1, idempotency_key="dev27-r2-nv-v2",
    ).data["version"] == 2
    e_nv.clock.advance(60)
    t_nv3 = e_nv.clock()
    assert e_nv.s.add_case_interaction(
        e_nv.agent, cid_nv,
        {
            "channel": "email", "direction": "inbound",
            "occurred_at": e_nv.wire_time(t_nv3),
            "content_asset_id": INTERACTION_CONTENT_ASSET,
            "summary": "客戶補充說明",
        },
        expected_version=2, idempotency_key="dev27-r2-nv-v3",
    ).status == 201
    st_nv_miss = _drop_v2_all(e_nv.repo.snapshot(), "save_case_progress", cid_nv, "progress", "m13.save_case_progress", ver=2)
    for rev in (False, True):
        e_nv.repo.replace_for_test(deepcopy(st_nv_miss))
        if rev:
            _reverse_m13_state(e_nv.repo)
        g_nv = _query(e_nv, cid_nv, t_nv2)
        assert g_nv["cost_ver"] is None and CASE_VERSION_GAP in g_nv["cost_ov_gaps"]
        assert g_nv["comp_ov"] == ("unavailable", None, None, [CASE_CATEGORY_GAP])
        assert g_nv["comp_rec_gaps"] == [CASE_CATEGORY_GAP]
        assert g_nv["comp_row"] == ("diagnostic", None, "0", None, None, "1")

    # 3a. Provable control A: missing v2 strictly BEFORE proven pre-cutoff v3 (save_case_progress -> complaint at t2, v4 post).
    e_a = _make_m13_annual_env()
    cid_a = create_case(e_a.s, e_a.agent, "dev27-r2-ctrl-a", category="billing").data["id"]
    e_a.clock.advance(60)
    t_a1 = e_a.clock()
    assert e_a.s.return_service_case(
        e_a.sup_actor, cid_a, {"reason_code": "need_info", "note": "v2"},
        expected_version=1, idempotency_key="dev27-r2-a-v2",
    ).data["version"] == 2
    e_a.clock.advance(60)
    t_a2 = e_a.clock()
    assert e_a.s.save_case_progress(
        e_a.agent, cid_a, {"category": "complaint", "note": "v3", "next_step": "review"},
        expected_version=2, idempotency_key="dev27-r2-a-v3",
    ).data["version"] == 3
    e_a.clock.advance(60)
    assert e_a.s.return_service_case(
        e_a.sup_actor, cid_a, {"reason_code": "more_info", "note": "v4"},
        expected_version=3, idempotency_key="dev27-r2-a-v4",
    ).data["version"] == 4
    # Remove only the v2 SLA event (earliest returned) while leaving v4 returned intact.
    st_a_miss = deepcopy(e_a.repo.snapshot())
    st_a_miss.idempotency = {
        k: v for k, v in st_a_miss.idempotency.items()
        if not (v.operation == "return_service_case" and v.response_value.get("id") == cid_a and v.response_value.get("version") == 2)
    }
    st_a_miss.audit_events = [
        ev for ev in st_a_miss.audit_events
        if not (ev.aggregate_id == cid_a and ev.action == "m13.return_service_case" and ev.aggregate_version == 2)
    ]
    earliest_ret = min(
        (k for k, ev in st_a_miss.sla_events.items() if ev.case_id == cid_a and ev.action == "returned"),
        key=lambda k: st_a_miss.sla_events[k].occurred_at,
    )
    del st_a_miss.sla_events[earliest_ret]
    for rev in (False, True):
        e_a.repo.replace_for_test(deepcopy(st_a_miss))
        if rev:
            _reverse_m13_state(e_a.repo)
        for q_at in (t_a2, t_a2.astimezone(TAIPEI)):
            ga_ok = _query(e_a, cid_a, q_at)
            assert ga_ok["comp_ov"] == ("complete", "1", "2", []) and ga_ok["comp_rec_gaps"] == []
            assert ga_ok["comp_row"] == ("observed", "complaint", "1", "complaint", "triaged", "3")
        ga_pre = _query(e_a, cid_a, t_a1)
        assert ga_pre["comp_ov"] == ("unavailable", None, None, [CASE_CATEGORY_GAP])
        assert ga_pre["comp_row"] == ("diagnostic", None, "0", None, None, "1")

    # 3b. Provable control B: missing v3 strictly AFTER proven post-cutoff v2 (return_service_case at t1, v4 post).
    e_b = _make_m13_annual_env()
    t_b0 = e_b.NOW
    cid_b = create_case(e_b.s, e_b.agent, "dev27-r2-ctrl-b", category="billing").data["id"]
    e_b.clock.advance(60)
    t_b1 = e_b.clock()
    assert e_b.s.return_service_case(
        e_b.sup_actor, cid_b, {"reason_code": "need_info", "note": "v2"},
        expected_version=1, idempotency_key="dev27-r2-b-v2",
    ).data["version"] == 2
    e_b.clock.advance(60)
    t_b2 = e_b.clock()
    assert e_b.s.save_case_progress(
        e_b.agent, cid_b, {"category": "complaint", "note": "v3", "next_step": "review"},
        expected_version=2, idempotency_key="dev27-r2-b-v3",
    ).data["version"] == 3
    e_b.clock.advance(60)
    assert e_b.s.return_service_case(
        e_b.sup_actor, cid_b, {"reason_code": "more_info", "note": "v4"},
        expected_version=3, idempotency_key="dev27-r2-b-v4",
    ).data["version"] == 4
    st_b_miss = _drop_v2_all(e_b.repo.snapshot(), "save_case_progress", cid_b, "progress", "m13.save_case_progress", ver=3)
    for rev in (False, True):
        e_b.repo.replace_for_test(deepcopy(st_b_miss))
        if rev:
            _reverse_m13_state(e_b.repo)
        for q_at in (t_b0, t_b0.astimezone(TAIPEI)):
            gb_ok = _query(e_b, cid_b, q_at)
            assert gb_ok["comp_ov"] == ("complete", "0", "2", []) and gb_ok["comp_rec_gaps"] == []
            assert gb_ok["comp_row"] == ("observed", "non_complaint", "1", "billing", "new", "1")
        gb_mid = _query(e_b, cid_b, t_b2)
        assert gb_mid["comp_ov"] == ("unavailable", None, None, [CASE_CATEGORY_GAP])
        assert gb_mid["comp_row"] == ("diagnostic", None, "0", None, None, "2")

    # 3c. Provable control C: audit-only category-safe v2 (return_service_case at T+1us, v3 post) preserves billing at T.
    e_c = _make_m13_annual_env()
    cid_c = create_case(e_c.s, e_c.agent, "dev27-r2-ctrl-c", category="billing").data["id"]
    e_c.clock.advance(60)
    t_c2 = e_c.clock()
    c_tick, c_box = _tick_from(t_c2)
    e_c.s._clock = c_tick
    assert e_c.s.return_service_case(
        e_c.sup_actor, cid_c, {"reason_code": "need_info", "note": "v2"},
        expected_version=1, idempotency_key="dev27-r2-c-v2",
    ).data["version"] == 2
    e_c.clock.advance(60)
    c_box[0] = e_c.clock()
    assert e_c.s.return_service_case(
        e_c.sup_actor, cid_c, {"reason_code": "more_info", "note": "v3"},
        expected_version=2, idempotency_key="dev27-r2-c-v3",
    ).data["version"] == 3
    st_c_aud = deepcopy(e_c.repo.snapshot())
    st_c_aud.idempotency = {
        k: v for k, v in st_c_aud.idempotency.items()
        if not (v.operation == "return_service_case" and v.response_value.get("id") == cid_c and v.response_value.get("version") == 2)
    }
    earliest_c_ret = min(
        (k for k, ev in st_c_aud.sla_events.items() if ev.case_id == cid_c and ev.action == "returned"),
        key=lambda k: st_c_aud.sla_events[k].occurred_at,
    )
    del st_c_aud.sla_events[earliest_c_ret]
    for rev in (False, True):
        e_c.repo.replace_for_test(deepcopy(st_c_aud))
        if rev:
            _reverse_m13_state(e_c.repo)
        for q_at in (t_c2, t_c2.astimezone(TAIPEI)):
            gc = _query(e_c, cid_c, q_at)
            assert gc["cost_ver"] is None and CASE_VERSION_GAP in gc["cost_ov_gaps"]
            assert gc["comp_ov"] == ("complete", "0", "2", []) and gc["comp_rec_gaps"] == []
            assert gc["comp_row"] == ("observed", "non_complaint", "1", "billing", "new", "1")


def test_ux5_kpi_dev27_p1_fulfillment_broken_and_retargeted_chain_exclusion():
    """PR #684 Codex2 R3 P1: broken/retargeted fulfillment links exclude the full affected chain via receipt edges."""
    from copy import deepcopy
    from modules.analytics.module_facts import CASE_VERSION_GAP
    from tests.modules.service_cases.conftest import OTHER_TENANT, create_case

    day_s, day_e = "2026-11-23", "2026-11-24"

    def _cost_snap(env, at: datetime, target_cid: str, work_ids: set[str]):
        ov = index(env.analytics.view(env.sup, day_s, day_e, "module_data", at.isoformat()))["service_cost_per_customer"]
        det = env.analytics.records(env.sup, "service_cost_per_customer", day_s, day_e, "module_data", at.isoformat(), None, 0, 100)
        case_rows = [r for r in det["records"] if r["id"] == target_cid and r["sources"][0]["resource"] == "service_case"]
        work_rows = [r for r in det["records"] if r["id"] in work_ids and r["sources"][0]["resource"] == "service_fulfillment"]
        return ov, det, case_rows, work_rows

    def _tick_from(start: datetime):
        box = [start]

        def _tick():
            val = box[0]
            box[0] = val + timedelta(microseconds=1)
            return val

        return _tick, box

    e = _make_m13_annual_env()
    t0 = e.NOW
    cid = create_case(e.s, e.agent, "dev27-r3-chain-001", category="billing").data["id"]

    # Official ticking clock: f1 -> f2 -> f3 plus two independent normal fulfillments g1 and h1.
    e.clock.advance(60)
    t1_base = e.clock()
    tick_fn, tick_box = _tick_from(t1_base)
    e.s._clock = tick_fn
    f1 = e.s.record_service_fulfillment(
        e.agent, cid,
        {"occurred_at": e.wire_time(t1_base), "minutes_spent": 18, "outcome": "request_addressed", "outcome_summary": "f1"},
        expected_version=1, idempotency_key="dev27-r3-chain-f1",
    ).data
    t1 = datetime.fromisoformat(f1["recorded_at"].replace("Z", "+00:00"))

    e.clock.advance(60)
    tg_base = e.clock()
    tick_box[0] = tg_base
    g1 = e.s.record_service_fulfillment(
        e.agent, cid,
        {"occurred_at": e.wire_time(tg_base), "minutes_spent": 10, "outcome": "request_addressed", "outcome_summary": "g1"},
        expected_version=2, idempotency_key="dev27-r3-chain-g1",
    ).data
    tg = datetime.fromisoformat(g1["recorded_at"].replace("Z", "+00:00"))

    e.clock.advance(60)
    th_base = e.clock()
    tick_box[0] = th_base
    h1 = e.s.record_service_fulfillment(
        e.agent, cid,
        {"occurred_at": e.wire_time(th_base), "minutes_spent": 11, "outcome": "request_addressed", "outcome_summary": "h1"},
        expected_version=3, idempotency_key="dev27-r3-chain-h1",
    ).data
    th = datetime.fromisoformat(h1["recorded_at"].replace("Z", "+00:00"))

    e.clock.advance(60)
    tick_box[0] = e.clock()
    f2 = e.s.correct_fulfillment_time(
        e.agent, cid, f1["id"],
        {"minutes_spent": 15, "reason": "第一次更正"},
        expected_version=4, idempotency_key="dev27-r3-chain-f2",
    ).data
    t2 = datetime.fromisoformat(f2["recorded_at"].replace("Z", "+00:00"))

    e.clock.advance(60)
    tick_box[0] = e.clock()
    f3 = e.s.correct_fulfillment_time(
        e.agent, cid, f2["id"],
        {"minutes_spent": 14, "reason": "第二次更正"},
        expected_version=5, idempotency_key="dev27-r3-chain-f3",
    ).data
    t3 = datetime.fromisoformat(f3["recorded_at"].replace("Z", "+00:00"))

    base_state = deepcopy(e.repo.snapshot())
    chain_ids = {f1["id"], f2["id"], f3["id"]}
    all_ids = chain_ids | {g1["id"], h1["id"]}

    # 1. Intact control (UTC, Taipei, forward + reversed order).
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(base_state))
        if rev:
            _reverse_m13_state(e.repo)
        for at, exp_ver, exp_work in (
            (t0, "1", set()),
            (t1, "2", {f1["id"]}),
            (tg, "3", {f1["id"], g1["id"]}),
            (th, "4", {f1["id"], g1["id"], h1["id"]}),
            (t2, "5", {f2["id"], g1["id"], h1["id"]}),
            (t3, "6", {f3["id"], g1["id"], h1["id"]}),
        ):
            for q_at in (at, at.astimezone(TAIPEI)):
                ov, det, case_rows, work_rows = _cost_snap(e, q_at, cid, all_ids)
                assert CASE_VERSION_GAP not in ov["gaps"] and CASE_VERSION_GAP not in det["gaps"]
                assert [r["sources"][0]["version"] for r in case_rows] == [exp_ver]
                assert {r["id"] for r in work_rows} == exp_work

    # 2. Broken link on f2 or f3 (store corrects_id=None, receipt intact): entire chain excluded, g1 & h1 survive.
    for target_id in (f2["id"], f3["id"]):
        st_break = deepcopy(base_state)
        st_break.fulfillments[(e.TENANT, target_id)] = replace(
            st_break.fulfillments[(e.TENANT, target_id)], corrects_id=None,
        )
        for rev in (False, True):
            e.repo.replace_for_test(deepcopy(st_break))
            if rev:
                _reverse_m13_state(e.repo)
            for at, exp_ind in (
                (t1, set()),
                (t2, {g1["id"], h1["id"]}),
                (t3, {g1["id"], h1["id"]}),
            ):
                for q_at in (at, at.astimezone(TAIPEI)):
                    ov, det, case_rows, work_rows = _cost_snap(e, q_at, cid, all_ids)
                    assert case_rows == []
                    assert CASE_VERSION_GAP in ov["gaps"] and CASE_VERSION_GAP in det["gaps"]
                    got_ids = {r["id"] for r in work_rows}
                    assert got_ids.isdisjoint(chain_ids)
                    assert got_ids == exp_ind

    # 3. Retargeted store link (f2.corrects_id -> g1, receipt still points to f1):
    #    {f1, f2, f3, g1} all excluded with CASE_VERSION_GAP, unrelated h1 stays visible.
    st_retarget_store = deepcopy(base_state)
    st_retarget_store.fulfillments[(e.TENANT, f2["id"])] = replace(
        st_retarget_store.fulfillments[(e.TENANT, f2["id"])], corrects_id=g1["id"],
    )
    # 4. Retargeted receipt link (f2 receipt corrects_id -> g1, store still points to f1).
    st_retarget_rec = deepcopy(base_state)
    for k, rec in list(st_retarget_rec.idempotency.items()):
        if rec.operation == "correct_fulfillment_time" and rec.response_value.get("id") == f2["id"]:
            st_retarget_rec.idempotency[k] = replace(
                rec, response_value={**rec.response_value, "corrects_id": g1["id"]},
            )
    for st_bad in (st_retarget_store, st_retarget_rec):
        for rev in (False, True):
            e.repo.replace_for_test(deepcopy(st_bad))
            if rev:
                _reverse_m13_state(e.repo)
            for at, exp_ind in (
                (t1, set()),
                (t2, {h1["id"]}),
                (t3, {h1["id"]}),
            ):
                for q_at in (at, at.astimezone(TAIPEI)):
                    ov, det, case_rows, work_rows = _cost_snap(e, q_at, cid, all_ids)
                    assert case_rows == []
                    assert CASE_VERSION_GAP in ov["gaps"] and CASE_VERSION_GAP in det["gaps"]
                    assert {r["id"] for r in work_rows} == exp_ind

    # 5. Orphan deleted row (remove f2 row from store, keep f2 receipt pointing to f1).
    st_orphan = deepcopy(base_state)
    del st_orphan.fulfillments[(e.TENANT, f2["id"])]
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(st_orphan))
        if rev:
            _reverse_m13_state(e.repo)
        for at, exp_ind in (
            (t1, set()),
            (t2, {g1["id"], h1["id"]}),
            (t3, {g1["id"], h1["id"]}),
        ):
            ov, det, case_rows, work_rows = _cost_snap(e, at, cid, all_ids)
            assert case_rows == []
            assert CASE_VERSION_GAP in ov["gaps"] and CASE_VERSION_GAP in det["gaps"]
            assert {r["id"] for r in work_rows} == exp_ind

    # 6. Cross-tenant isolation: broken and retargeted OTHER_TENANT fulfillments/receipts with same IDs do not affect TENANT.
    st_xt = deepcopy(base_state)
    st_xt.fulfillments[(OTHER_TENANT, f2["id"])] = replace(
        st_xt.fulfillments[(e.TENANT, f2["id"])], tenant_id=OTHER_TENANT, corrects_id=None,
    )
    st_xt.fulfillments[(OTHER_TENANT, f3["id"])] = replace(
        st_xt.fulfillments[(e.TENANT, f3["id"])], tenant_id=OTHER_TENANT, corrects_id=g1["id"],
    )
    for k, rec in list(st_xt.idempotency.items()):
        if rec.operation == "correct_fulfillment_time" and rec.response_value.get("id") == f2["id"]:
            xt_key = (OTHER_TENANT, *k[1:]) if isinstance(k, tuple) else f"xt-{k}"
            st_xt.idempotency[xt_key] = replace(
                rec, tenant_id=OTHER_TENANT, response_value={**rec.response_value, "corrects_id": g1["id"]},
            )
    e.repo.replace_for_test(st_xt)
    for at, exp_ver, exp_work in (
        (t1, "2", {f1["id"]}),
        (t2, "5", {f2["id"], g1["id"], h1["id"]}),
        (t3, "6", {f3["id"], g1["id"], h1["id"]}),
    ):
        ov, det, case_rows, work_rows = _cost_snap(e, at, cid, all_ids)
        assert CASE_VERSION_GAP not in ov["gaps"] and CASE_VERSION_GAP not in det["gaps"]
        assert [r["sources"][0]["version"] for r in case_rows] == [exp_ver]
        assert {r["id"] for r in work_rows} == exp_work


def test_ux5_kpi_dev27_p1_updated_at_contradiction_and_late_audit_controls():
    """PR #684 Codex2 R3 P1: never trust current case when updated_at<=cutoff contradicts authoritative writes."""
    from copy import deepcopy
    from modules.analytics.module_facts import CASE_CATEGORY_GAP, CASE_VERSION_GAP
    from tests.modules.service_cases.conftest import INTERACTION_CONTENT_ASSET, OTHER_TENANT, create_case

    day_s, day_e = "2026-11-23", "2026-11-24"

    def _query(env, cid: str, at: datetime):
        cost_ov = index(env.analytics.view(env.sup, day_s, day_e, "module_data", at.isoformat()))["service_cost_per_customer"]
        cost_rec = env.analytics.records(env.sup, "service_cost_per_customer", day_s, day_e, "module_data", at.isoformat(), None, 0, 100)
        comp_ov = index(env.analytics.view(env.sup, day_s, day_e, "module_data", at.isoformat()))["complaint_rate"]
        comp_rec = env.analytics.records(env.sup, "complaint_rate", day_s, day_e, "module_data", at.isoformat(), None, 0, 100)
        cost_rows = [r for r in cost_rec["records"] if r["id"] == cid and r["sources"][0]["resource"] == "service_case"]
        comp_row = next(r for r in comp_rec["records"] if r["id"] == cid)
        return {
            "cost_ver": cost_rows[0]["sources"][0]["version"] if cost_rows else None,
            "cost_ov_gaps": cost_ov["gaps"],
            "cost_rec_gaps": cost_rec["gaps"],
            "comp_ov": (comp_ov["state"], comp_ov["numerator"], comp_ov["denominator"], comp_ov["gaps"]),
            "comp_rec_gaps": comp_rec["gaps"],
            "comp_row": (
                comp_row["state"], comp_row["outcome"], comp_row["denominator"],
                comp_row["context"]["category"], comp_row["context"]["case_state"],
                comp_row["sources"][0]["version"],
            ),
        }

    def _tick_from(start: datetime):
        box = [start]

        def _tick():
            val = box[0]
            box[0] = val + timedelta(microseconds=1)
            return val

        return _tick, box

    def _assert_fail_closed(got: dict):
        assert got["cost_ver"] is None
        assert CASE_VERSION_GAP in got["cost_ov_gaps"] and CASE_VERSION_GAP in got["cost_rec_gaps"]
        assert got["comp_ov"] == ("unavailable", None, None, [CASE_CATEGORY_GAP])
        assert got["comp_rec_gaps"] == [CASE_CATEGORY_GAP]
        assert got["comp_row"] == ("diagnostic", None, "0", None, None, "1")

    # Official v1 (billing, t0) -> v2 (save_case_progress complaint, t_prog) -> v3 (return_service_case, t_ret)
    e = _make_m13_annual_env()
    t0 = e.NOW
    cid = create_case(e.s, e.agent, "dev27-r3-upd-001", category="billing").data["id"]
    e.clock.advance(60)
    t_prog = e.clock()
    tick_fn, tick_box = _tick_from(t_prog)
    e.s._clock = tick_fn
    assert e.s.save_case_progress(
        e.agent, cid,
        {"category": "complaint", "note": "轉客訴", "next_step": "獨立審查"},
        expected_version=1, idempotency_key="dev27-r3-upd-v2",
    ).data["version"] == 2
    e.clock.advance(60)
    tick_box[0] = e.clock()
    r3 = e.s.return_service_case(
        e.sup_actor, cid,
        {"reason_code": "need_info", "note": "補件"},
        expected_version=2, idempotency_key="dev27-r3-upd-v3",
    ).data
    assert r3["version"] == 3
    t_ret = datetime.fromisoformat(r3["updated_at"].replace("Z", "+00:00"))
    intact = deepcopy(e.repo.snapshot())
    # Advance the analytics wall clock so t_ret+10s and t_ret+30s are valid past snapshot cutoffs.
    e.clock.advance(60)

    # Confirm ticking clock produced late audit.recorded_at and completed_at strictly after t_ret.
    v3_rec = next(
        rec for rec in intact.idempotency.values()
        if rec.operation == "return_service_case" and rec.response_value.get("id") == cid
    )
    v3_aud = next(
        ev for ev in intact.audit_events
        if ev.aggregate_id == cid and ev.action == "m13.return_service_case" and ev.aggregate_version == 3
    )
    assert v3_rec.completed_at > t_ret and v3_aud.recorded_at > t_ret

    at = t_prog - timedelta(seconds=1)

    # 1. Positive controls (UTC, Taipei, forward + reversed order): intact at `at`, `updated_at == cutoff`, and later.
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(intact))
        if rev:
            _reverse_m13_state(e.repo)
        for q_at in (at, at.astimezone(TAIPEI)):
            g_pre = _query(e, cid, q_at)
            assert g_pre["cost_ver"] == "1" and CASE_VERSION_GAP not in g_pre["cost_ov_gaps"]
            assert g_pre["comp_ov"] == ("complete", "0", "2", []) and g_pre["comp_rec_gaps"] == []
            assert g_pre["comp_row"] == ("observed", "non_complaint", "1", "billing", "new", "1")
        for q_at in (t_ret, t_ret.astimezone(TAIPEI), t_ret + timedelta(seconds=30)):
            g_cur = _query(e, cid, q_at)
            assert g_cur["cost_ver"] == "3" and CASE_VERSION_GAP not in g_cur["cost_ov_gaps"]
            assert g_cur["comp_ov"] == ("complete", "1", "2", []) and g_cur["comp_rec_gaps"] == []
            assert g_cur["comp_row"] == ("observed", "complaint", "1", "complaint", "triaged", "3")

    # 2. Exact Codex2 R3 probe: tamper ONLY case.updated_at -> at = t_prog - 1s.
    st_back = deepcopy(intact)
    st_back.cases[(e.TENANT, cid)] = replace(st_back.cases[(e.TENANT, cid)], updated_at=at)

    # 3. Same backward tamper with receipts dropped (only SLA events remain at t_prog, t_ret).
    st_back_sla = deepcopy(st_back)
    st_back_sla.idempotency = {
        k: v for k, v in st_back_sla.idempotency.items()
        if not (v.operation in {"save_case_progress", "return_service_case"} and v.response_value.get("id") == cid)
    }

    # 4. Forward tamper: case.updated_at -> t_ret + 10s.
    t_fwd = t_ret + timedelta(seconds=10)
    st_fwd = deepcopy(intact)
    st_fwd.cases[(e.TENANT, cid)] = replace(st_fwd.cases[(e.TENANT, cid)], updated_at=t_fwd)

    # 5. Tamper BOTH version=1 and updated_at=t0.
    st_v1 = deepcopy(intact)
    st_v1.cases[(e.TENANT, cid)] = replace(st_v1.cases[(e.TENANT, cid)], version=1, updated_at=t0)

    for bad_state, cutoffs in (
        (st_back, (at, at.astimezone(TAIPEI))),
        (st_back_sla, (at,)),
        (st_fwd, (t_fwd,)),
        (st_v1, (t0,)),
    ):
        for rev in (False, True):
            e.repo.replace_for_test(deepcopy(bad_state))
            if rev:
                _reverse_m13_state(e.repo)
            for q_at in cutoffs:
                _assert_fail_closed(_query(e, cid, q_at))

    # 6. Non-versioned store contradiction (interaction created_at > tampered updated_at).
    e_int = _make_m13_annual_env()
    cid_int = create_case(e_int.s, e_int.agent, "dev27-r3-upd-int", category="billing").data["id"]
    e_int.clock.advance(60)
    assert e_int.s.save_case_progress(
        e_int.agent, cid_int, {"category": "complaint", "note": "轉客訴", "next_step": "審查"},
        expected_version=1, idempotency_key="dev27-r3-int-v2",
    ).data["version"] == 2
    e_int.clock.advance(60)
    t_int = e_int.clock()
    assert e_int.s.add_case_interaction(
        e_int.agent, cid_int,
        {
            "channel": "email", "direction": "inbound",
            "occurred_at": e_int.wire_time(t_int),
            "content_asset_id": INTERACTION_CONTENT_ASSET,
            "summary": "客戶補充說明",
        },
        expected_version=2, idempotency_key="dev27-r3-int-v3",
    ).status == 201
    st_int_bad = deepcopy(e_int.repo.snapshot())
    at_int = t_int - timedelta(seconds=1)
    st_int_bad.cases[(e_int.TENANT, cid_int)] = replace(st_int_bad.cases[(e_int.TENANT, cid_int)], updated_at=at_int)
    for rev in (False, True):
        e_int.repo.replace_for_test(deepcopy(st_int_bad))
        if rev:
            _reverse_m13_state(e_int.repo)
        _assert_fail_closed(_query(e_int, cid_int, at_int))

    # 7. Fulfillment timestamp contradiction (fulfillment recorded_at > tampered updated_at).
    e_ful = _make_m13_annual_env()
    cid_ful = create_case(e_ful.s, e_ful.agent, "dev27-r3-upd-ful", category="billing").data["id"]
    e_ful.clock.advance(60)
    t_f = e_ful.clock()
    e_ful.s.record_service_fulfillment(
        e_ful.agent, cid_ful,
        {"occurred_at": e_ful.wire_time(t_f), "minutes_spent": 12, "outcome": "request_addressed", "outcome_summary": "ok"},
        expected_version=1, idempotency_key="dev27-r3-ful-v2",
    )
    st_ful_bad = deepcopy(e_ful.repo.snapshot())
    at_ful = t_f - timedelta(seconds=1)
    st_ful_bad.cases[(e_ful.TENANT, cid_ful)] = replace(st_ful_bad.cases[(e_ful.TENANT, cid_ful)], updated_at=at_ful)
    for rev in (False, True):
        e_ful.repo.replace_for_test(deepcopy(st_ful_bad))
        if rev:
            _reverse_m13_state(e_ful.repo)
        _assert_fail_closed(_query(e_ful, cid_ful, at_ful))

    # 8. Cross-tenant isolation: OTHER_TENANT tampered case & receipts with same cid do not pollute TENANT.
    st_xt = deepcopy(intact)
    st_xt.cases[(OTHER_TENANT, cid)] = replace(st_xt.cases[(e.TENANT, cid)], tenant_id=OTHER_TENANT, updated_at=at)
    for k, rec in list(st_xt.idempotency.items()):
        if rec.operation in {"save_case_progress", "return_service_case"} and rec.response_value.get("id") == cid:
            xt_key = (OTHER_TENANT, *k[1:]) if isinstance(k, tuple) else f"xt-{k}"
            st_xt.idempotency[xt_key] = replace(
                rec, tenant_id=OTHER_TENANT, response_value={**rec.response_value, "tenant_id": OTHER_TENANT},
            )
    e.repo.replace_for_test(st_xt)
    g_xt_pre = _query(e, cid, at)
    assert g_xt_pre["cost_ver"] == "1" and CASE_VERSION_GAP not in g_xt_pre["cost_ov_gaps"]
    assert g_xt_pre["comp_ov"] == ("complete", "0", "2", [])
    assert g_xt_pre["comp_row"] == ("observed", "non_complaint", "1", "billing", "new", "1")
    g_xt_cur = _query(e, cid, t_ret)
    assert g_xt_cur["cost_ver"] == "3" and CASE_VERSION_GAP not in g_xt_cur["cost_ov_gaps"]
    assert g_xt_cur["comp_ov"] == ("complete", "1", "2", [])
    assert g_xt_cur["comp_row"] == ("observed", "complaint", "1", "complaint", "triaged", "3")


def test_ux5_kpi_dev27_p1_interaction_and_dispatch_receipt_cross_check():
    """PR #684 Codex2 R4 P1: cross-check interactions and response_dispatches against official receipts/outbox/audit."""
    from copy import deepcopy
    from dataclasses import replace
    from datetime import timedelta
    from modules.analytics.module_facts import CASE_CATEGORY_GAP, CASE_VERSION_GAP
    from tests.modules.service_cases.conftest import (
        CHANNEL_BINDING,
        INTERACTION_CONTENT_ASSET,
        OTHER_TENANT,
        RECEIPT_EVIDENCE,
        create_case,
        draft_body,
        receive_receipt,
    )
    from tests.modules.service_cases.test_ux5_closure_evidence import (
        _draft_content_sha,
        _worker_send,
    )

    def _query(env, cid, as_of_dt):
        as_of = as_of_dt.isoformat()
        ov = index(env.analytics.view(env.sup, "2026-11-23", "2026-11-24", "module_data", as_of))
        cost_k = ov["service_cost_per_customer"]
        cost_rec = env.analytics.records(env.sup, "service_cost_per_customer", "2026-11-23", "2026-11-24", "module_data", as_of, None, 0, 100)
        cost_case_rows = [r for r in cost_rec["records"] if r["id"] == cid]
        cost_ver = (
            next(ref["version"] for ref in cost_case_rows[0]["sources"] if ref["resource"] == "service_case")
            if cost_case_rows else None
        )
        comp_k = ov["complaint_rate"]
        comp_rec = env.analytics.records(env.sup, "complaint_rate", "2026-11-23", "2026-11-24", "module_data", as_of, None, 0, 100)
        comp_row = next(r for r in comp_rec["records"] if r["id"] == cid)
        comp_ver = next(ref["version"] for ref in comp_row["sources"] if ref["resource"] == "service_case")
        return {
            "cost_ver": cost_ver,
            "cost_ov_gaps": list(cost_k["gaps"]),
            "cost_rec_gaps": list(cost_rec["gaps"]),
            "comp_ov": (comp_k["state"], comp_k["numerator"], comp_k["denominator"], list(comp_k["gaps"])),
            "comp_rec_gaps": list(comp_rec["gaps"]),
            "comp_row": (
                comp_row["state"], comp_row["outcome"], comp_row["denominator"],
                comp_row["context"]["category"], comp_row["context"]["case_state"], comp_ver,
            ),
        }

    def _assert_cost_gap_billing_kept(g):
        assert g["cost_ver"] is None
        assert CASE_VERSION_GAP in g["cost_ov_gaps"] and CASE_VERSION_GAP in g["cost_rec_gaps"]
        assert g["comp_ov"] == ("complete", "0", "2", [])
        assert g["comp_rec_gaps"] == []
        assert g["comp_row"] == ("observed", "non_complaint", "1", "billing", "new", "1")

    def _assert_cost_and_cat_gap(g):
        assert g["cost_ver"] is None
        assert CASE_VERSION_GAP in g["cost_ov_gaps"] and CASE_VERSION_GAP in g["cost_rec_gaps"]
        assert g["comp_ov"] == ("unavailable", None, None, [CASE_CATEGORY_GAP])
        assert g["comp_rec_gaps"] == [CASE_CATEGORY_GAP]
        assert g["comp_row"] == ("diagnostic", None, "0", None, None, "1")

    # ---- Part A: CaseInteraction (add_case_interaction, 201) ----
    e = _make_m13_annual_env()
    cid = create_case(e.s, e.agent, "dev27-r4-int", category="billing").data["id"]
    e.clock.advance(30)
    at = e.clock()
    e.clock.advance(30)
    t2 = e.clock()
    int_body = {
        "channel": "email", "direction": "inbound",
        "occurred_at": e.wire_time(at),
        "content_asset_id": INTERACTION_CONTENT_ASSET,
        "summary": "客戶補充",
        "external_message_id": "dev27-r4-msg-1",
    }
    res_int = e.s.add_case_interaction(
        e.agent, cid, int_body, expected_version=1, idempotency_key="dev27-r4-int-v2",
    )
    assert res_int.status == 201
    iid = res_int.data["id"]
    e.clock.advance(60)
    t3 = e.clock()
    assert e.s.save_case_progress(
        e.agent, cid, {"category": "complaint", "note": "轉客訴", "next_step": "審查"},
        expected_version=2, idempotency_key="dev27-r4-int-v3",
    ).data["version"] == 3
    intact = deepcopy(e.repo.snapshot())

    # Intact controls at at (pre-cutoff v1) and t2 (cutoff equality v2).
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(intact))
        if rev:
            _reverse_m13_state(e.repo)
        for q_at in (at, at.astimezone(TAIPEI)):
            g1 = _query(e, cid, q_at)
            assert g1["cost_ver"] == "1" and CASE_VERSION_GAP not in g1["cost_ov_gaps"]
            assert g1["comp_ov"] == ("complete", "0", "2", [])
            assert g1["comp_row"] == ("observed", "non_complaint", "1", "billing", "new", "1")
        for q_at in (t2, t2.astimezone(TAIPEI)):
            g2 = _query(e, cid, q_at)
            assert g2["cost_ver"] == "2" and CASE_VERSION_GAP not in g2["cost_ov_gaps"]
            assert g2["comp_ov"] == ("complete", "0", "2", [])
            assert g2["comp_row"] == ("observed", "non_complaint", "1", "billing", "new", "2")

    # A1. Exact Codex2 R4 repro: only interaction.created_at tampered earlier to at.
    st_i_early = deepcopy(intact)
    st_i_early.interactions[(e.TENANT, iid)] = replace(st_i_early.interactions[(e.TENANT, iid)], created_at=at)

    # A2. Both created_at and updated_at on interaction tampered to at.
    st_i_both = deepcopy(intact)
    st_i_both.interactions[(e.TENANT, iid)] = replace(
        st_i_both.interactions[(e.TENANT, iid)], created_at=at, updated_at=at,
    )

    # A3. Receipt response_value.created_at tampered earlier to at.
    st_i_rec = deepcopy(intact)
    for k, rec in list(st_i_rec.idempotency.items()):
        if rec.operation == "add_case_interaction" and rec.response_value.get("id") == iid:
            st_i_rec.idempotency[k] = replace(rec, response_value={**rec.response_value, "created_at": e.wire_time(at)})

    # A4. Receipt completed_at < interaction.created_at.
    st_i_comp = deepcopy(intact)
    for k, rec in list(st_i_comp.idempotency.items()):
        if rec.operation == "add_case_interaction" and rec.response_value.get("id") == iid:
            st_i_comp.idempotency[k] = replace(rec, completed_at=t2 - timedelta(seconds=1))

    # A5. Audit recorded_at < interaction.created_at.
    st_i_aud = deepcopy(intact)
    st_i_aud.audit_events = [
        replace(ev, recorded_at=t2 - timedelta(seconds=1))
        if ev.aggregate_type == "case_interaction" and ev.aggregate_id == iid else ev
        for ev in st_i_aud.audit_events
    ]

    # A6. Orphan receipt (CaseInteraction row deleted).
    st_i_orphan = deepcopy(intact)
    del st_i_orphan.interactions[(e.TENANT, iid)]

    for bad_state in (st_i_early, st_i_both):
        for rev in (False, True):
            e.repo.replace_for_test(deepcopy(bad_state))
            if rev:
                _reverse_m13_state(e.repo)
            for q_at in (at, at.astimezone(TAIPEI)):
                _assert_cost_gap_billing_kept(_query(e, cid, q_at))

    for bad_state in (st_i_rec, st_i_comp, st_i_aud, st_i_orphan):
        for rev in (False, True):
            e.repo.replace_for_test(deepcopy(bad_state))
            if rev:
                _reverse_m13_state(e.repo)
            for q_at in (at, at.astimezone(TAIPEI)):
                _assert_cost_and_cat_gap(_query(e, cid, q_at))

    # A7. Interaction receipt deleted AND created_at tampered -> missing slot fails closed for category too.
    st_i_no_rec = deepcopy(st_i_early)
    st_i_no_rec.idempotency = {
        k: v for k, v in st_i_no_rec.idempotency.items()
        if not (v.operation == "add_case_interaction" and v.response_value.get("id") == iid)
    }
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(st_i_no_rec))
        if rev:
            _reverse_m13_state(e.repo)
        for q_at in (at, at.astimezone(TAIPEI)):
            _assert_cost_and_cat_gap(_query(e, cid, q_at))

    # A8. Missing v2 save_case_progress + tampered v3 interaction at updated_at must STILL emit CASE_CATEGORY_GAP.
    e_miss = _make_m13_annual_env()
    cid_m = create_case(e_miss.s, e_miss.agent, "dev27-r4-miss-v2", category="billing").data["id"]
    e_miss.clock.advance(30)
    at_m = e_miss.clock()
    e_miss.clock.advance(30)
    assert e_miss.s.save_case_progress(
        e_miss.agent, cid_m, {"category": "complaint", "note": "轉客訴", "next_step": "審查"},
        expected_version=1, idempotency_key="dev27-r4-miss-prog",
    ).data["version"] == 2
    e_miss.clock.advance(60)
    res_m_int = e_miss.s.add_case_interaction(
        e_miss.agent, cid_m,
        {
            "channel": "email", "direction": "inbound",
            "occurred_at": e_miss.wire_time(at_m),
            "content_asset_id": INTERACTION_CONTENT_ASSET,
            "summary": "晚到互動",
        },
        expected_version=2, idempotency_key="dev27-r4-miss-int",
    )
    iid_m = res_m_int.data["id"]
    st_m_bad = deepcopy(e_miss.repo.snapshot())
    st_m_bad.interactions[(e_miss.TENANT, iid_m)] = replace(st_m_bad.interactions[(e_miss.TENANT, iid_m)], created_at=at_m)
    st_m_bad.idempotency = {
        k: v for k, v in st_m_bad.idempotency.items()
        if not (v.operation == "save_case_progress" and v.response_value.get("id") == cid_m)
    }
    st_m_bad.sla_events = {
        k: v for k, v in st_m_bad.sla_events.items()
        if not (v.case_id == cid_m and v.action == "progress")
    }
    st_m_bad.audit_events = [
        ev for ev in st_m_bad.audit_events
        if not (ev.aggregate_id == cid_m and ev.action == "m13.save_case_progress" and ev.aggregate_version == 2)
    ]
    for rev in (False, True):
        e_miss.repo.replace_for_test(deepcopy(st_m_bad))
        if rev:
            _reverse_m13_state(e_miss.repo)
        _assert_cost_and_cat_gap(_query(e_miss, cid_m, at_m))

    # A9. Positive control: legitimate late completed_at & audit.recorded_at (after case.updated_at).
    st_i_late = deepcopy(intact)
    t_late = t3 + timedelta(seconds=120)
    for k, rec in list(st_i_late.idempotency.items()):
        if rec.operation == "add_case_interaction" and rec.response_value.get("id") == iid:
            st_i_late.idempotency[k] = replace(rec, completed_at=t_late)
    st_i_late.audit_events = [
        replace(ev, recorded_at=t_late)
        if ev.aggregate_type == "case_interaction" and ev.aggregate_id == iid else ev
        for ev in st_i_late.audit_events
    ]
    e.clock.value = t_late
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(st_i_late))
        if rev:
            _reverse_m13_state(e.repo)
        assert _query(e, cid, t2 - timedelta(seconds=1))["cost_ver"] == "1"
        g_l2 = _query(e, cid, t2)
        assert g_l2["cost_ver"] == "2" and CASE_VERSION_GAP not in g_l2["cost_ov_gaps"]
        assert g_l2["comp_row"] == ("observed", "non_complaint", "1", "billing", "new", "2")
    e.clock.value = t3

    # A10. Positive control: legitimate external_message_id dedup re-submission with new idempotency key.
    e.repo.replace_for_test(deepcopy(intact))
    e.clock.advance(60)
    res_dup = e.s.add_case_interaction(
        e.agent, cid, int_body, expected_version=3, idempotency_key="dev27-r4-int-dup",
    )
    assert res_dup.status == 201 and res_dup.data["id"] == iid
    st_i_dup = deepcopy(e.repo.snapshot())
    assert sum(1 for r in st_i_dup.idempotency.values() if r.operation == "add_case_interaction" and r.response_value.get("id") == iid) == 2
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(st_i_dup))
        if rev:
            _reverse_m13_state(e.repo)
        for q_at, exp_v in ((t2 - timedelta(seconds=1), "1"), (t2, "2"), (t3, "3")):
            for tz_at in (q_at, q_at.astimezone(TAIPEI)):
                gd = _query(e, cid, tz_at)
                assert gd["cost_ver"] == exp_v and CASE_VERSION_GAP not in gd["cost_ov_gaps"]

    # ---- Part B: ResponseDispatch (send_service_response, 202 + v1 queued outbox) ----
    ed = _make_m13_annual_env()
    cid_d = create_case(ed.s, ed.agent, "dev27-r4-disp", category="billing").data["id"]
    ed.clock.advance(30)
    at_d = ed.clock()
    ed.clock.advance(30)
    t2_d = ed.clock()
    draft = ed.s.draft_service_response(
        ed.agent, cid_d, draft_body(), expected_version=1, idempotency_key="dev27-r4-draft",
    ).data
    sha = _draft_content_sha(ed.m13, draft)
    approval = ed.s.approve_service_response_draft(
        ed.agent_two, draft["id"],
        {
            "draft_content_sha256": sha, "decision": "approve", "approval_mode": "human_reviewed",
            "template_version": "manual", "policy_version": "policy-v1", "reason_code": "ok_to_send",
            "publication_reference_ids": [], "valid_until": "2027-01-01T00:00:00Z",
        },
        expected_version=1, idempotency_key="dev27-r4-approve",
    ).data
    send_body = {
        "draft_id": draft["id"], "draft_content_sha256": approval["draft_content_sha256"],
        "channel_binding_id": CHANNEL_BINDING, "channel": "email", "approval_mode": "human_reviewed",
        "approval_id": approval["id"], "template_version": "manual", "publication_reference_ids": [],
        "valid_until": "2027-01-01T00:00:00Z",
    }
    sent_res = ed.s.send_service_response(
        ed.agent, cid_d, send_body, expected_version=1, idempotency_key="dev27-r4-send",
    )
    assert sent_res.status == 202
    did = sent_res.data["id"]
    _, attempt = _worker_send(ed.m13, did)
    assert attempt is not None
    assert receive_receipt(
        ed.m13, ed.msg_adapter,
        {
            "event_id": str(uuid4()), "response_id": did, "provider_message_ref": attempt.provider_request_id,
            "provider_status": "delivered", "provider_occurred_at": ed.wire_time(ed.clock()),
            "provider_receipt_asset_id": RECEIPT_EVIDENCE,
        },
        idempotency_key="dev27-r4-disp-rcpt",
    ).data["status"] == "accepted"
    assert ed.repo.snapshot().response_dispatches[(ed.TENANT, did)].version == 3
    ed.clock.advance(60)
    t3_d = ed.clock()
    assert ed.s.save_case_progress(
        ed.agent, cid_d, {"category": "complaint", "note": "轉客訴", "next_step": "審查"},
        expected_version=2, idempotency_key="dev27-r4-disp-prog",
    ).data["version"] == 3
    intact_d = deepcopy(ed.repo.snapshot())

    # Intact controls for response dispatch at at_d (v1) and t2_d (v2 cutoff equality).
    for rev in (False, True):
        ed.repo.replace_for_test(deepcopy(intact_d))
        if rev:
            _reverse_m13_state(ed.repo)
        for q_at in (at_d, at_d.astimezone(TAIPEI)):
            g1 = _query(ed, cid_d, q_at)
            assert g1["cost_ver"] == "1" and CASE_VERSION_GAP not in g1["cost_ov_gaps"]
            assert g1["comp_row"] == ("observed", "non_complaint", "1", "billing", "new", "1")
        for q_at in (t2_d, t2_d.astimezone(TAIPEI)):
            g2 = _query(ed, cid_d, q_at)
            assert g2["cost_ver"] == "2" and CASE_VERSION_GAP not in g2["cost_ov_gaps"]
            assert g2["comp_row"] == ("observed", "non_complaint", "1", "billing", "new", "2")

    # B1. Only dispatch.created_at tampered earlier to at_d.
    st_d_early = deepcopy(intact_d)
    st_d_early.response_dispatches[(ed.TENANT, did)] = replace(
        st_d_early.response_dispatches[(ed.TENANT, did)], created_at=at_d,
    )

    # B2. v1 queued outbox occurred_at tampered earlier to at_d.
    st_d_ob_ts = deepcopy(intact_d)
    for k, ev in list(st_d_ob_ts.outbox.items()):
        if ev.aggregate_type == "service_response" and ev.aggregate_id == did and ev.aggregate_version == 1:
            st_d_ob_ts.outbox[k] = replace(ev, occurred_at=at_d)

    # B3. v1 queued outbox deleted.
    st_d_ob_del = deepcopy(intact_d)
    st_d_ob_del.outbox = {
        k: v for k, v in st_d_ob_del.outbox.items()
        if not (v.aggregate_type == "service_response" and v.aggregate_id == did and v.aggregate_version == 1)
    }

    # B4. 202 receipt created_at tampered earlier to at_d.
    st_d_rec_ts = deepcopy(intact_d)
    for k, rec in list(st_d_rec_ts.idempotency.items()):
        if rec.operation == "send_service_response" and rec.response_value.get("id") == did:
            st_d_rec_ts.idempotency[k] = replace(rec, response_value={**rec.response_value, "created_at": ed.wire_time(at_d)})

    # B5. 202 receipt deleted.
    st_d_rec_del = deepcopy(intact_d)
    st_d_rec_del.idempotency = {
        k: v for k, v in st_d_rec_del.idempotency.items()
        if not (v.operation == "send_service_response" and v.response_value.get("id") == did)
    }

    # B6. Orphan receipt/outbox (ResponseDispatch row deleted).
    st_d_orphan = deepcopy(intact_d)
    del st_d_orphan.response_dispatches[(ed.TENANT, did)]

    for rev in (False, True):
        ed.repo.replace_for_test(deepcopy(st_d_early))
        if rev:
            _reverse_m13_state(ed.repo)
        for q_at in (at_d, at_d.astimezone(TAIPEI)):
            _assert_cost_gap_billing_kept(_query(ed, cid_d, q_at))

    for bad_state in (st_d_ob_ts, st_d_ob_del, st_d_rec_ts, st_d_rec_del, st_d_orphan):
        for rev in (False, True):
            ed.repo.replace_for_test(deepcopy(bad_state))
            if rev:
                _reverse_m13_state(ed.repo)
            for q_at in (at_d, at_d.astimezone(TAIPEI)):
                _assert_cost_and_cat_gap(_query(ed, cid_d, q_at))

    # B7. Positive control: legitimate late completed_at & audit.recorded_at.
    st_d_late = deepcopy(intact_d)
    t_late_d = t3_d + timedelta(seconds=120)
    for k, rec in list(st_d_late.idempotency.items()):
        if rec.operation == "send_service_response" and rec.response_value.get("id") == did:
            st_d_late.idempotency[k] = replace(rec, completed_at=t_late_d)
    st_d_late.audit_events = [
        replace(ev, recorded_at=t_late_d)
        if ev.aggregate_type == "service_response" and ev.aggregate_id == did else ev
        for ev in st_d_late.audit_events
    ]
    ed.clock.value = t_late_d
    for rev in (False, True):
        ed.repo.replace_for_test(deepcopy(st_d_late))
        if rev:
            _reverse_m13_state(ed.repo)
        g_dl = _query(ed, cid_d, t2_d)
        assert g_dl["cost_ver"] == "2" and CASE_VERSION_GAP not in g_dl["cost_ov_gaps"]
    ed.clock.value = t3_d

    # B8. Positive control: legitimate prior_dispatch dedup re-submission with new idempotency key.
    ed.repo.replace_for_test(deepcopy(intact_d))
    ed.clock.advance(60)
    sent_dup = ed.s.send_service_response(
        ed.agent, cid_d, send_body, expected_version=3, idempotency_key="dev27-r4-send-dup",
    )
    assert sent_dup.status == 202 and sent_dup.data["id"] == did and sent_dup.data["version"] == 3
    st_d_dup = deepcopy(ed.repo.snapshot())
    assert sum(1 for r in st_d_dup.idempotency.values() if r.operation == "send_service_response" and r.response_value.get("id") == did) == 2
    for rev in (False, True):
        ed.repo.replace_for_test(deepcopy(st_d_dup))
        if rev:
            _reverse_m13_state(ed.repo)
        for q_at, exp_v in ((t2_d - timedelta(seconds=1), "1"), (t2_d, "2"), (t3_d, "3")):
            for tz_at in (q_at, q_at.astimezone(TAIPEI)):
                gd = _query(ed, cid_d, tz_at)
                assert gd["cost_ver"] == exp_v and CASE_VERSION_GAP not in gd["cost_ov_gaps"]

    # ---- Part C: Cross-tenant isolation ----
    st_xt_i = deepcopy(intact)
    st_xt_i.interactions[(OTHER_TENANT, iid)] = replace(
        st_xt_i.interactions[(e.TENANT, iid)], tenant_id=OTHER_TENANT, created_at=at,
    )
    for k, rec in list(st_xt_i.idempotency.items()):
        if rec.operation == "add_case_interaction" and rec.response_value.get("id") == iid:
            xt_k = (OTHER_TENANT, *k[1:]) if isinstance(k, tuple) else f"xt-{k}"
            st_xt_i.idempotency[xt_k] = replace(
                rec, tenant_id=OTHER_TENANT, response_value={**rec.response_value, "tenant_id": OTHER_TENANT},
            )
    for rev in (False, True):
        e.repo.replace_for_test(deepcopy(st_xt_i))
        if rev:
            _reverse_m13_state(e.repo)
        for q_at, exp_v in ((at, "1"), (t2, "2"), (t3, "3")):
            gx = _query(e, cid, q_at)
            assert gx["cost_ver"] == exp_v and CASE_VERSION_GAP not in gx["cost_ov_gaps"]

    st_xt_d = deepcopy(intact_d)
    st_xt_d.response_dispatches[(OTHER_TENANT, did)] = replace(
        st_xt_d.response_dispatches[(ed.TENANT, did)], tenant_id=OTHER_TENANT, created_at=at_d,
    )
    for k, ev in list(st_xt_d.outbox.items()):
        if ev.aggregate_type == "service_response" and ev.aggregate_id == did:
            xt_ok = (OTHER_TENANT, k[1]) if isinstance(k, tuple) else f"xt-{k}"
            st_xt_d.outbox[xt_ok] = replace(ev, tenant_id=OTHER_TENANT, occurred_at=at_d)
    for rev in (False, True):
        ed.repo.replace_for_test(deepcopy(st_xt_d))
        if rev:
            _reverse_m13_state(ed.repo)
        for q_at, exp_v in ((at_d, "1"), (t2_d, "2"), (t3_d, "3")):
            gx = _query(ed, cid_d, q_at)
            assert gx["cost_ver"] == exp_v and CASE_VERSION_GAP not in gx["cost_ov_gaps"]


# ---------------------------------------------------------------------------
# Claude Round-1 Review Regressions (F1, F5, M10 post-as_of refund no-drift)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("shift", [0, -12, 22])
def test_f1_accounting_evidence_outside_period_before_as_of_is_comparable(shift):
    """F1: Business time selects period membership; evidence time only must be <= as_of."""
    fin = PERSONAS_BY_KEY["finance-operator"].principal()

    class _Facts:
        def metric(self, t, mid, p, pr):
            if mid != "automatic_reconciliation_rate":
                return Dataset("empty")
            at = datetime(2026, p.start.month, 10, tzinfo=UTC)
            ident = f"imp-{p.start.month}"
            return Dataset("m14-settlement-import-v1", (
                Sample(ident, at, Decimal(1), Decimal(1), (Evidence("M14", "settlement_import", ident, at, "1"),)),
            ))

        def economy(self, t, p):
            at = datetime(2026, p.start.month, 10, tzinfo=UTC)
            m = p.start.month
            rec = lambda c: LedgerRow("recognized", f"r{m}{c}", at, Decimal(100), "TWD",
                                      Evidence("M14", "posted_revenue", f"r{m}{c}", at, "1"), c)
            # Same shape as ModuleFacts._ledger: business time = invoice_date, evidence time = invoice.created_at
            inv = LedgerRow("receivable", f"i{m}", at, Decimal(100), "TWD",
                            Evidence("M14", "invoice", f"i{m}", at + timedelta(days=shift), "1"), "online_model")
            return EconomyInput(
                (*map(rec, CHAINS), inv), (),
                ("尚缺同期間成本及有效服務戶清冊。",),
                frozenset({"recognized", "receivable", "refunded", "collected"}), None,
            )

    svc = AnalyticsService(_Facts(), None, clock=lambda: datetime(2026, 6, 1, tzinfo=UTC), policy=UX5_EXTENDED_POLICY)
    sel = Selection(metric="automatic_reconciliation_rate", group=None, start="2026-01-01", end="2026-02-01",
                    as_of="2026-02-05T00:00:00Z", record_id="imp-1")
    snap = ImprovementHandoff(svc).preview(fin, sel.model_dump())
    work = ImprovementWorkRecord(
        work_id="w-f1-shift", tenant_id=str(fin.tenant_id), module="M14", owner_id=str(fin.actor_id),
        selection=sel, population_digest=snap.population_digest,
        baseline_value=snap.value, baseline_numerator=snap.numerator, baseline_denominator=snap.denominator,
        unit=snap.unit, metric_version=snap.metric_version, source_version=snap.source_version,
        rule_versions=snap.rule_versions, target="0.5", observe_from="2026-03-01", observe_until="2026-04-01",
    )
    econ = svc.economics(fin, "2026-01-01", "2026-02-01", "module_data", "2026-02-05T00:00:00Z")
    assert econ["consolidated"]["receivable"] == "100"
    res = ImprovementHandoff(svc, work_port=_FakeWorkPort(work)).compare(
        fin, {"work_id": "w-f1-shift", "as_of": "2026-05-01T00:00:00Z"},
    )
    assert res.state == "comparable" and res.comparable is True and res.reasons == ()


@pytest.mark.parametrize("case", ["control", "late_cost_evidence", "per_period_statement_version", "bad_business_at", "post_as_of_ref"])
def test_f1_f5_cost_evidence_timing_and_statement_version_semantics(case):
    """F1/F5: Late cost evidence (<= as_of) is comparable; per-period statement_version withholds delta; bad business_at/ref_at rejected."""
    fin = PERSONAS_BY_KEY["finance-operator"].principal()
    pol = replace(
        UX5_EXTENDED_POLICY,
        economics_policy_state="approved",
        cost_classification=CostClassificationPolicy(version="a1", approved=True),
    )

    class _Facts:
        policy_approved = True

        def ver(self, p):
            return f"stmt-{p.start:%Y-%m}" if case == "per_period_statement_version" else "stmt"

        def metric(self, t, mid, p, pr):
            at = datetime(2026, p.start.month, 10, tzinfo=UTC)
            m = p.start.month
            if mid == "automatic_reconciliation_rate":
                return Dataset("m14-settlement-import-v1", (
                    Sample(f"i{m}", at, Decimal(1), Decimal(1), (Evidence("M14", "settlement_import", f"i{m}", at, "1"),)),
                ))
            if mid == "service_cost_per_customer":
                return Dataset(self.ver(p), gaps=("x",))
            return Dataset("empty")

        def economy(self, t, p):
            at = datetime(2026, p.start.month, 10, tzinfo=UTC)
            m = p.start.month
            late = 24 if case == "late_cost_evidence" else 0
            ledger = tuple(
                LedgerRow("recognized", f"r{m}{c}", at, Decimal(1000), "TWD",
                          Evidence("M14", "posted_revenue", f"r{m}{c}", at, "1"), c)
                for c in CHAINS
            )
            costs = tuple(
                CostInput(f"{k}{m}", at, k, Decimal(30), "TWD", tuple((c, 1) for c in CHAINS),
                          Evidence("M14", "cost", f"{k}{m}", at + timedelta(days=late), "1"))
                for k in ("shared_research", "ai", "data", "labor", "fulfilment")
            )
            return EconomyInput(ledger, costs, (), frozenset({"recognized", "refunded", "commission_paid"}),
                                None, statement_version=self.ver(p))

    svc = AnalyticsService(_Facts(), None, clock=lambda: datetime(2026, 6, 1, tzinfo=UTC), policy=pol)
    if case in ("bad_business_at", "post_as_of_ref"):
        orig_snapshot = svc.economics_snapshot

        def _tampered(principal, start, end, mode, as_of):
            econ, ver, btimes = orig_snapshot(principal, start, end, mode, as_of)
            if start == "2026-03-01":
                if case == "bad_business_at":
                    btimes = (datetime(2026, 1, 10, tzinfo=UTC), *btimes[1:])
                else:
                    e0 = {**econ["entries"][0], "source": {**econ["entries"][0]["source"], "at": "2026-05-02T00:00:00Z"}}
                    econ = {**econ, "entries": [e0, *econ["entries"][1:]]}
            return econ, ver, btimes

        svc.economics_snapshot = _tampered

    sel = Selection(metric="automatic_reconciliation_rate", group=None, start="2026-01-01", end="2026-02-01",
                    as_of="2026-02-10T00:00:00Z", record_id="i1")
    snap = ImprovementHandoff(svc).preview(fin, sel.model_dump())
    work = ImprovementWorkRecord(
        work_id="w-f1-f5", tenant_id=str(fin.tenant_id), module="M14", owner_id=str(fin.actor_id),
        selection=sel, population_digest=snap.population_digest,
        baseline_value=snap.value, baseline_numerator=snap.numerator, baseline_denominator=snap.denominator,
        unit=snap.unit, metric_version=snap.metric_version, source_version=snap.source_version,
        rule_versions=snap.rule_versions, target="0.5", observe_from="2026-03-01", observe_until="2026-04-01",
    )
    econ = svc.economics(fin, "2026-01-01", "2026-02-01", "module_data", "2026-02-10T00:00:00Z")
    assert econ["state"] == "complete" and econ["contribution"] == "2850"
    res = ImprovementHandoff(svc, work_port=_FakeWorkPort(work)).compare(
        fin, {"work_id": "w-f1-f5", "as_of": "2026-05-01T00:00:00Z"},
    )
    if case in ("bad_business_at", "post_as_of_ref"):
        assert res.state == "not_comparable" and res.comparable is False and res.contribution_delta is None
    elif case == "per_period_statement_version":
        # Distinct cross-period methodology versions intentionally withhold contribution_delta.
        assert res.state == "comparable" and res.comparable is True and res.contribution_delta is None
    else:
        assert res.state == "comparable" and res.comparable is True and res.contribution_delta == "0"


def test_f1_real_invoice_api_future_invoice_date_accepted_in_economics_and_compare(monkeypatch):
    """F1: Real invoice API sets invoice_date in a later month than created_at; economics and compare stay consistent."""
    import copy
    import tests.modules.analytics.test_ux5_analytics_subflow_behavior as b
    from qa.test_ux_v4_crm import onboard_customer, seed_configuration

    fin = PERSONAS_BY_KEY["finance-operator"].principal()
    runtime, _app, _client, world, s = b._make_runtime_and_seeder(monkeypatch)
    orig = s.call

    def _call(actor, method, path, body=None, **k):
        if isinstance(body, dict) and "invoice_date" in body:
            d = date.fromisoformat(body["invoice_date"])
            body = {**body, "invoice_date": (d + timedelta(days=40)).isoformat(), "due_date": (d + timedelta(days=60)).isoformat()}
        return orig(actor, method, path, body, **k)

    monkeypatch.setattr(s, "call", _call)
    config = seed_configuration(s)
    onboard_customer(s, config, "member-a", "x", "0900000501", annual_fee="24000.00")
    invoices = list(world.modules["M14"].repository.read(copy.deepcopy).invoices.values())
    assert len(invoices) >= 1
    inv = invoices[0]
    start = inv.invoice_date.replace(day=1)
    end = (start + timedelta(days=32)).replace(day=1)
    assert inv.created_at.astimezone(TAIPEI).date() < start

    later = utc_now() + timedelta(days=200)
    svc = _extended_service(runtime, world, clock=lambda: later)
    econ = svc.economics(fin, start.isoformat(), end.isoformat(), "module_data", None)
    assert econ["consolidated"]["receivable"] == "24000"
    assert any(x["kind"] == "receivable" and x["amount"] == "24000" for x in econ["entries"])
    # Wrap real ModuleFacts economy with a deterministic finance metric so compare exercises _period_evidence
    # against the real invoice row whose source.at (created_at) precedes the invoice_date period.
    real_facts = svc.adapters["module_data"]

    class _WrappedFacts:
        def metric(self, t, mid, p, pr):
            if mid != "automatic_reconciliation_rate":
                return real_facts.metric(t, mid, p, pr)
            at = datetime.combine(p.start, datetime.min.time(), tzinfo=TAIPEI) + timedelta(days=1)
            ident = f"imp-{p.start:%Y-%m}"
            return Dataset("m14-settlement-import-v1", (
                Sample(ident, at, Decimal(1), Decimal(1), (Evidence("M14", "settlement_import", ident, at, "1"),)),
            ))

        def economy(self, t, p):
            return real_facts.economy(t, p)

    obs_start = (end + timedelta(days=32)).replace(day=1)
    obs_end = (obs_start + timedelta(days=32)).replace(day=1)
    base_as_of = wire(datetime.combine(end, datetime.min.time(), tzinfo=TAIPEI) + timedelta(hours=1))
    cmp_as_of = wire(datetime.combine(obs_end, datetime.min.time(), tzinfo=TAIPEI) + timedelta(days=1))
    wrapped = AnalyticsService(_WrappedFacts(), None, clock=lambda: later, policy=UX5_EXTENDED_POLICY)
    sel = Selection(metric="automatic_reconciliation_rate", group=None, start=start.isoformat(), end=end.isoformat(),
                    as_of=base_as_of, record_id=f"imp-{start:%Y-%m}")
    snap = ImprovementHandoff(wrapped).preview(fin, sel.model_dump())
    work = ImprovementWorkRecord(
        work_id="w-real-inv", tenant_id=str(fin.tenant_id), module="M14", owner_id=str(fin.actor_id),
        selection=sel, population_digest=snap.population_digest,
        baseline_value=snap.value, baseline_numerator=snap.numerator, baseline_denominator=snap.denominator,
        unit=snap.unit, metric_version=snap.metric_version, source_version=snap.source_version,
        rule_versions=snap.rule_versions, target="0.5",
        observe_from=obs_start.isoformat(), observe_until=obs_end.isoformat(),
    )
    res = ImprovementHandoff(wrapped, work_port=_FakeWorkPort(work)).compare(
        fin, {"work_id": "w-real-inv", "as_of": cmp_as_of},
    )
    assert res.state == "comparable" and res.comparable is True and res.reasons == ()


def test_m10_refund_after_as_of_preserves_original_baseline_digest(monkeypatch):
    """Approved behavior preserved: ordinary M10 refund after as_of never mutates baseline population_digest."""
    import inspect
    import tests.modules.analytics.test_ux5_analytics_subflow_behavior as b

    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()

    def _snap(ctx, as_of, start, end, metric="rule_conversion_rate"):
        svc = _extended_service(ctx["runtime"], ctx["world"], clock=lambda: as_of + timedelta(days=40))
        g = [m for m in svc.view(sales, start, end, "module_data", wire(as_of))["metrics"] if m["id"] == metric][0]
        out = {}
        for grp in g["groups"]:
            rec = svc.records(sales, metric, start, end, "module_data", wire(as_of), grp["key"], 0, 100)
            if grp["state"] != "complete":
                out[grp["key"]] = (grp["state"], grp["gaps"], rec)
                continue
            s = ImprovementHandoff(svc).preview(sales, dict(
                metric=metric, group=grp["key"], start=start, end=end,
                as_of=wire(as_of), record_id=rec["records"][0]["id"],
            ))
            out[grp["key"]] = (s.population_digest, s.value, rec)
        return out

    src = inspect.getsource(b._build_s01_six_outcome_cohort)
    mark = "    m10._clock = lambda: t_refund\n"
    assert src.count(mark) == 1
    src = src.replace(mark, "    HOOK(locals())\n" + mark)
    got = {}

    def _hook(loc):
        day = loc["t_assign"].astimezone(b.TAIPEI).date()
        args = (loc["t_mature"] + timedelta(minutes=5), day.isoformat(), (day + timedelta(days=1)).isoformat())
        got["args"] = args
        got["before"] = _snap(loc, *args)

    ns = dict(vars(b))
    ns["HOOK"] = _hook
    exec(src, ns)
    ctx = ns["_build_s01_six_outcome_cohort"](monkeypatch)
    after = _snap(ctx, *got["args"])
    assert got["before"]
    for key, before_val in got["before"].items():
        assert after[key] == before_val, key
