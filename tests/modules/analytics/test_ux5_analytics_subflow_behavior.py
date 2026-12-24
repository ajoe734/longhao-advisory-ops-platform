"""UC-21-H subflow behavior verification and gap register via official entrypoints.

Covers UC-21-H N01 (steps 1-5), E01 and E02 against the assembled FastAPI app
and official AnalyticsService / ImprovementHandoff / ModuleFacts entrypoints.
Business state changes go exclusively through HTTP commands, signed webhooks,
and official service methods; module stores are only read to confirm zero
unintended writes. All identities, customers, payments, costs, thresholds and
observation periods are explicitly synthetic.

A ``product_gap`` test states what UC-21-H requires and fails today. Only
``SpecGap`` counts as a recorded gap, so broken fixtures or unexpected passes
fail the suite. Existing assertions already proven in qa/test_ux_v4_analytics.py
and tests/modules/analytics/ are cited in ux5-analytics-subflow-behavior.md
rather than duplicated here.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import http as platform_http
from longhao_platform.app import PlatformRuntime
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import TAX_CODE, TAX_MAPPING_VERSION, Seeder, iso, latest_event
from longhao_platform.synthetic_world import existing_world
from modules.analytics.cost_statement_port import SyntheticWorldCostStatementPort
from modules.analytics.domain import CHAINS, CostInput, CostStatement, Evidence, TAIPEI, utc_now
from modules.analytics.mock_facts import MockFacts
from modules.analytics.module_facts import ModuleFacts
from modules.analytics.service import AnalyticsService
from modules.crm.synthetic_sources import SyntheticSourceInputs
from modules.finance_control.domain import canonical_hash
from modules.subscriptions.service import PLANS
from qa.test_ux_v4_analytics import PATH, QUERY, auth, index, read
from qa.test_ux_v4_crm import actor_for, case_path, generate

REPO_ROOT = Path(__file__).resolve().parents[3]


class SpecGap(AssertionError):
    """The product does not yet satisfy UC-21-H."""


def product_gap(gap_id: str, reason: str):
    return pytest.mark.xfail(strict=True, raises=SpecGap, reason=f"{gap_id} {reason}")


def required(met: bool, actual) -> None:
    if not met:
        raise SpecGap(repr(actual))


def _make_runtime_and_seeder(monkeypatch, *, clock=None):
    runtime = PlatformRuntime.bootstrap()
    world = existing_world(runtime)
    if clock is not None:
        monkeypatch.setattr(
            platform_http,
            "AnalyticsService",
            lambda live, mock: AnalyticsService(live, mock, clock=clock),
        )
    app = platform_http.create_app(runtime)
    client = TestClient(app)
    return runtime, app, client, world, Seeder(client, world)


def _split_s01_inputs(world, wave1_at: datetime, wave2_at: datetime):
    """Build two synthetic S01 signal waves in the same Taipei month."""
    full_feed = SyntheticSourceInputs(world, wave1_at)
    s01_signals = sorted(
        (sig for sig in full_feed.signal_records.values() if sig.source == "S01"),
        key=lambda sig: sig.id,
    )
    assert len(s01_signals) == 6
    wave1 = {
        sig.id: replace(sig, occurred_at=wave1_at - timedelta(minutes=idx + 1))
        for idx, sig in enumerate(s01_signals[:3])
    }
    wave2 = {
        sig.id: replace(sig, occurred_at=wave2_at - timedelta(minutes=idx + 1))
        for idx, sig in enumerate(s01_signals[3:])
    }
    other = {
        sig.id: sig
        for sig in full_feed.signal_records.values()
        if sig.source != "S01"
    }
    return full_feed, wave1, wave2, other


def _seed_three_chain_postings(s: Seeder, world, posted_at: datetime, *, include_refund: bool = False):
    """Seed synthetic M02 events, M14 invoices, confirmed payments, revenue run and optional refund."""
    finance = world.modules["M14"]
    s.service("M14", "tax_mappings").approve(world.tenant_id, TAX_CODE, TAX_MAPPING_VERSION)
    service_start = posted_at.date().isoformat()
    service_end = (posted_at.astimezone(TAIPEI).date() + timedelta(days=1)).isoformat()

    def project(name: str, aggregate: str, payload: dict) -> None:
        path = REPO_ROOT / "events" / "examples" / f"{name}.v1.json"
        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope.update(
            tenant_id=world.tenant_id,
            event_id=str(uuid4()),
            aggregate_id=aggregate,
            correlation_id=str(uuid4()),
            idempotency_key=str(uuid4()),
            occurred_at=iso(posted_at),
            emitted_at=iso(posted_at),
            payload=payload,
            payload_sha256=canonical_hash(payload),
        )
        assert finance.consumer.consume(envelope).status == "applied"

    services: list[str] = []
    payment_payloads: list[dict] = []
    standard_ref: dict | None = None
    for plan, untaxed, tax in (
        ("model_signal", "1142.86", "57.14"),
        ("standard_member", "34285.71", "1714.29"),
        ("dedicated_member", "68571.43", "3428.57"),
    ):
        customer, contract, application, service = (str(uuid4()) for _ in range(4))
        services.append(service)
        project(
            "application.company_decided",
            application,
            {
                "application_id": application,
                "acceptance_id": str(uuid4()),
                "decision": "accept",
                "contract_id": contract,
            },
        )
        project(
            "contract.effective",
            contract,
            {
                "contract_id": contract,
                "customer_id": customer,
                "effective_at": iso(posted_at),
                "service_starts_at": iso(posted_at),
                "service_ends_at": iso(posted_at + timedelta(days=30)),
            },
        )
        terms = PLANS[plan].selection()
        invoice = s.call(
            "finance-operator",
            "POST",
            "/finance/invoices",
            {
                "customer_id": customer,
                "contract_id": contract,
                "invoice_date": service_start,
                "due_date": service_end,
                "invoice_type": "service",
                "lines": [
                    {
                        "contract_service_id": service,
                        "service_code": terms["service_code"],
                        "quantity": 1,
                        "service_period_start": service_start,
                        "service_period_end": service_end,
                        "untaxed_service_amount": {"amount": untaxed, "currency": "TWD"},
                        "tax_amount": {"amount": tax, "currency": "TWD"},
                        "tax_code": TAX_CODE,
                        "tax_mapping_version": TAX_MAPPING_VERSION,
                    }
                ],
            },
        ).body
        intent = s.call(
            "finance-operator",
            "POST",
            "/finance/payment-intents",
            {
                "application_id": application,
                "invoice_id": invoice["id"],
                "amount": terms["quoted_price"],
                "method": "card",
                "return_route": "application_progress",
            },
        ).body
        pay_body = {
            "event_id": str(uuid4()),
            "provider_transaction_ref": f"synthetic-{intent['id']}",
            "payment_intent_id": intent["id"],
            "status": "paid",
            "amount": terms["quoted_price"],
            "provider_occurred_at": iso(posted_at),
            "evidence_asset_id": s.asset(f"合成入款 {service}").asset_id,
        }
        payment_resp = s.call(
            "payment-adapter",
            "POST",
            "/webhooks/payments",
            pay_body,
            headers=s.webhook_headers("payment-provider-01"),
        )
        payment_payloads.append(pay_body)
        if plan == "standard_member":
            payment_id = latest_event(world, "finance.payment_confirmed", application_id=application)["payload"]["payment_id"]
            standard_ref = {
                "customer_id": customer,
                "contract_id": contract,
                "application_id": application,
                "service_id": service,
                "invoice_id": invoice["id"],
                "invoice_line_id": invoice["lines"][0]["invoice_line_id"],
                "payment_id": payment_id,
            }

    run = s.call(
        "finance-operator",
        "POST",
        "/finance/revenue-runs",
        {
            "period_start": service_start,
            "period_end": service_end,
            "recognition_policy_version": "service_period_straight_line_v1",
            "cutoff_at": iso(utc_now()),
            "dry_run": False,
        },
    )
    s.call(
        "finance-checker",
        "POST",
        f"/finance/revenue-runs/{run.body['id']}/approval",
        {
            "decision": "approve",
            "calculation_manifest_sha256": run.body["calculation_manifest_sha256"],
            "reason_code": "schedule_reconciled",
            "review_evidence_id": s.asset("合成三鏈收入核對").asset_id,
        },
        etag=run.etag,
    )

    refund_payload = None
    if include_refund:
        assert standard_ref is not None
        project(
            "contract.terminated",
            standard_ref["contract_id"],
            {
                "contract_id": standard_ref["contract_id"],
                "customer_id": standard_ref["customer_id"],
                "terminated_at": iso(posted_at + timedelta(minutes=30)),
                "refund_evaluation_required": True,
            },
        )
        trace = s.call("finance-operator", "GET", f"/finance/payments/{standard_ref['payment_id']}/trace").body
        recognition_id = trace["recognitions"][0]["recognition_id"]
        refund_body = {
            "customer_id": standard_ref["customer_id"],
            "contract_id": standard_ref["contract_id"],
            "original_payment_id": standard_ref["payment_id"],
            "reason_code": "synthetic_kpi_e02_refund",
            "requested_amount": {"amount": "100.00", "currency": "TWD"},
            "calculation_policy_version": "synthetic-kpi-e02-policy",
            "customer_request_evidence_id": s.asset("合成退款申請 E02").asset_id,
            "allocations": [
                {
                    "invoice_line_ref": standard_ref["invoice_line_id"],
                    "recognition_id": recognition_id,
                    "unearned_amount": {"amount": "0.00", "currency": "TWD"},
                    "earned_reversal_amount": {"amount": "100.00", "currency": "TWD"},
                    "tax_adjustment_amount": {"amount": "0.00", "currency": "TWD"},
                }
            ],
        }
        preview = s.call("finance-operator", "POST", "/finance/refunds/preview", refund_body).body
        refund_req = s.call(
            "finance-operator",
            "POST",
            "/finance/refunds",
            {**refund_body, "preview_sha256": preview["preview_sha256"]},
        )
        refund_id = refund_req.body["id"]
        approved = s.call(
            "finance-checker",
            "POST",
            f"/finance/refunds/{refund_id}/approval",
            {
                "decision": "approve",
                "reason_code": "synthetic_reconciliation",
                "evidence_asset_ids": [s.asset(f"合成退款核准 E02 {refund_id}").asset_id],
            },
            etag=refund_req.etag,
        )
        s.call(
            "refund-service",
            "POST",
            f"/finance/refunds/{refund_id}/execution",
            {
                "approval_record_id": refund_id,
                "original_payment_id": standard_ref["payment_id"],
                "provider_idempotency_key": f"synthetic-kpi-e02-refund-{refund_id}",
                "last_provider_status": "not_submitted",
            },
            etag=approved.etag,
            expect=(503,),
        )
        refund_payload = {
            "event_id": str(uuid4()),
            "refund_id": refund_id,
            "provider_refund_ref": f"synthetic-kpi-e02-{refund_id}",
            "status": "confirmed",
            "amount": {"amount": "100.00", "currency": "TWD"},
            "provider_occurred_at": iso(utc_now()),
            "evidence_asset_id": s.asset("合成退款確認 E02").asset_id,
        }
        receipt = s.call(
            "payment-adapter",
            "POST",
            "/webhooks/refunds",
            refund_payload,
            headers=s.webhook_headers("payment-provider-01"),
        )
        assert receipt.body["status"] == "accepted"

    return services, payment_payloads, refund_payload


# ---------------------------------------------------------------------------
# E01: Immature denominator / insufficient sample
# ---------------------------------------------------------------------------


def test_e01_partial_maturity_is_observation_only_and_retains_full_cohort_until_mature(monkeypatch):
    """UC-21-H E01: partial maturity stays observation-only, blocks preview baseline, and retains failures."""
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=TAIPEI)
    t1 = t0 + timedelta(days=4)
    mid_as_of = t0 + timedelta(days=8)     # wave 1 mature (8 >= 7), wave 2 immature (4 < 7)
    mature_as_of = t1 + timedelta(days=8)  # all 6 mature (12 >= 7, 8 >= 7)

    _runtime, _app, client, world, s = _make_runtime_and_seeder(monkeypatch, clock=lambda: mature_as_of)
    crm = world.service("M10", "service")
    full_feed, wave1, wave2, other = _split_s01_inputs(world, t0, t1)

    # Wave 1: 3 S01 leads + non-S01 feeds (S02 produces 1 assigned < minimum_sample=3)
    crm.source_inputs = full_feed
    full_feed.signal_records = {**other, **wave1}
    crm._clock = lambda: t0
    gen1 = generate(s, "S01")
    decisions1 = gen1.body["decisions"]
    assert len(decisions1) == 3
    generate(s, "S02")

    # Record a refusal and an unreachable outcome on wave 1 through official HTTP
    case0 = s.call(actor_for(s, decisions1[0]), "GET", case_path(decisions1[0]))
    s.call(
        actor_for(s, decisions1[0]),
        "POST",
        case_path(decisions1[0]),
        {"action": "close_failed", "outcome": "declined"},
        etag=case0.etag,
    )
    case1 = s.call(actor_for(s, decisions1[1]), "GET", case_path(decisions1[1]))
    s.call(
        actor_for(s, decisions1[1]),
        "POST",
        case_path(decisions1[1]),
        {"action": "record_outcome", "outcome": "unreachable", "next_step": "再聯絡"},
        etag=case1.etag,
    )

    # Wave 2: 3 more S01 leads in the same Taipei month/segment/campaign/offer/rule
    full_feed.signal_records = {**other, **wave1, **wave2}
    crm._clock = lambda: t1
    gen2 = generate(s, "S01")
    decisions2 = gen2.body["decisions"]
    assert len(decisions2) == 3

    period = {"period_start": "2026-12-01", "period_end": "2027-01-01", "mode": "module_data"}

    # At mid_as_of: S01 group is partial (3 mature >= floor 3, 3 pending); S02 is unavailable (< floor 3)
    mid_overview = read(client, "/metrics", "sales-supervisor", **period, as_of=iso(mid_as_of))
    mid_metric = index(mid_overview)["rule_conversion_rate"]
    groups = {g["key"]: g for g in mid_metric["groups"]}
    s01_key = next(k for k in groups if k.startswith("S01／"))
    s02_key = next(k for k in groups if k.startswith("S02／"))

    s01_mid = groups[s01_key]
    assert s01_mid["state"] == "partial"
    assert (s01_mid["observations"], s01_mid["pending"], s01_mid["denominator"]) == (6, 3, "3")
    assert s01_mid["gaps"] == []

    s02_mid = groups[s02_key]
    assert s02_mid["state"] == "unavailable"
    assert s02_mid["value"] is None
    assert s02_mid["gaps"] == ["成熟有效樣本未達規則門檻 3 筆。"]

    # Partial (observation-only) cohort cannot be locked as an improvement baseline
    mid_records = read(
        client,
        "/metrics/rule_conversion_rate/records",
        "sales-supervisor",
        **period,
        as_of=iso(mid_as_of),
        group=s01_key,
    )
    assert mid_records["total"] == 6
    preview = client.post(
        f"{PATH}/improvements/preview",
        json={
            "metric": "rule_conversion_rate",
            "group": s01_key,
            "start": period["period_start"],
            "end": period["period_end"],
            "as_of": mid_overview["period"]["as_of"],
            "record_id": mid_records["records"][0]["id"],
        },
        headers=auth("sales-supervisor"),
    )
    assert preview.status_code == 409
    assert preview.json()["code"] == "IMPROVEMENT_SOURCE_CHANGED"

    # At mature_as_of: same cohort and rule version mature completely; declined and unreachable remain
    full_overview = read(client, "/metrics", "sales-supervisor", **period, as_of=iso(mature_as_of))
    s01_full = {g["key"]: g for g in index(full_overview)["rule_conversion_rate"]["groups"]}[s01_key]
    assert s01_full["state"] == "complete"
    assert (s01_full["observations"], s01_full["pending"], s01_full["denominator"], s01_full["value"]) == (6, 0, "6", "0")

    full_records = read(
        client,
        "/metrics/rule_conversion_rate/records",
        "sales-supervisor",
        **period,
        as_of=iso(mature_as_of),
        group=s01_key,
    )
    assert full_records["source_version"] == "m10-source-generation-v1"
    all_opp_ids = {row["opportunity_id"] for row in (*decisions1, *decisions2)}
    assert {row["id"] for row in full_records["records"]} == all_opp_ids
    assert all(row["denominator"] == "1" for row in full_records["records"])
    assert all(
        any(ref["resource"] == "source_generation" and ref["version"] == "S01@1.1" for ref in row["sources"])
        for row in full_records["records"]
    )


@product_gap("G1", "ModuleFacts._renewal never sets Sample.minimum_sample from S05 rule settings")
def test_gap_g1_e01_renewal_rate_ignores_s05_minimum_sample_threshold(monkeypatch):
    """UC-21-H E01: renewal_rate must withhold ratio when sample < S05 minimum_sample (3)."""
    from longhao_platform import synthetic_seed
    from modules.crm.synthetic_sources import OFFERS
    from qa.test_ux_v4_crm import onboard_customer, seed_configuration

    monkeypatch.setattr(synthetic_seed, "SERVICE_CODE", OFFERS["standard"].service_code)
    _runtime, _app, client, world, s = _make_runtime_and_seeder(monkeypatch)
    m10 = world.service("M10", "service")
    config = seed_configuration(s)
    deal = onboard_customer(s, config, "member-a", "合成續約會員", "0900000501", annual_fee="24000.00")
    entitlement = s.call("contract-operator", "GET", f"/customers/{deal['customer_id']}/entitlements").body["items"][0]
    ends = datetime.fromisoformat(entitlement["valid_until"].replace("Z", "+00:00"))
    m10._clock = lambda: ends - timedelta(days=40)
    gen = generate(s, "S05")
    assert len(gen.body["decisions"]) == 1

    # S05 rule default synthetic minimum_sample is 3, yet only 1 entitlement expires
    rule = next(r for r in s.call("sales-supervisor", "GET", "/crm/sources/S05").body["rules"] if r["number"] == 1)
    assert rule["settings"]["minimum_sample"] == 3

    after_expiry = ends + timedelta(minutes=1)
    monkeypatch.setattr(
        platform_http,
        "AnalyticsService",
        lambda live, mock: AnalyticsService(live, mock, clock=lambda: after_expiry),
    )
    app = platform_http.create_app(_runtime)
    day = ends.astimezone(TAIPEI).date()
    overview = read(
        TestClient(app),
        "/metrics",
        "sales-supervisor",
        period_start=day.isoformat(),
        period_end=(day + timedelta(days=1)).isoformat(),
        mode="module_data",
    )
    metric = index(overview)["renewal_rate"]
    group, = metric["groups"]
    required(
        group["state"] == "unavailable" and group["value"] is None and bool(group["gaps"]),
        (group["state"], group["value"], group["denominator"], group["gaps"]),
    )


# ---------------------------------------------------------------------------
# E02: Missing official cost or customer realized performance
# ---------------------------------------------------------------------------


def test_e02_missing_official_cost_shows_unavailable_without_mock_fallback_and_recovers_without_double_count(monkeypatch):
    """UC-21-H E02: missing cost stays unavailable without mock fallback; recovery counts once."""
    runtime, _app, client, world, s = _make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    services, payment_payloads, refund_payload = _seed_three_chain_postings(s, world, posted_at, include_refund=True)
    assert refund_payload is not None

    today = utc_now().astimezone(TAIPEI).date()
    live_q = {
        "period_start": (today - timedelta(days=2)).isoformat(),
        "period_end": (today + timedelta(days=2)).isoformat(),
        "mode": "module_data",
    }

    # mock_reconciliation is explicitly test-only (MOCK sources, mock_closed)
    mock_econ = read(client, "/service-economics", "finance-operator", **QUERY)
    assert mock_econ["state"] == "complete" and mock_econ["close_state"] == "mock_closed"
    assert all(entry["source"]["module"] == "MOCK" for entry in mock_econ["entries"])

    # Default host app has no injected CostStatementPort: module_data stays unavailable, never fills 0 or mocks
    before_econ = read(client, "/service-economics", "finance-operator", **live_q)
    assert before_econ["state"] == "unavailable"
    assert before_econ["total_cost"] is None and before_econ["contribution"] is None
    assert before_econ["gaps"]
    assert before_econ["consolidated"]["collected"] == "109200"
    assert before_econ["consolidated"]["recognized"] == "104000"
    assert before_econ["consolidated"]["refunded"] == "100"
    assert all(entry["source"]["module"] == "M14" for entry in before_econ["entries"])
    before_as_of = before_econ["period"]["as_of"]

    # Replay payment & refund webhooks: neither revenue nor refund may double-count
    for body in (*payment_payloads,):
        s.call(
            "payment-adapter",
            "POST",
            "/webhooks/payments",
            body,
            headers=s.webhook_headers("payment-provider-01"),
        )
    s.call(
        "payment-adapter",
        "POST",
        "/webhooks/refunds",
        refund_payload,
        headers=s.webhook_headers("payment-provider-01"),
    )

    # Supply a synthetic cost statement (with a replayed shared_research doc) via explicit port
    statement_at = utc_now()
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
        date.fromisoformat(live_q["period_start"]),
        date.fromisoformat(live_q["period_end"]),
        statement_at,
        "synthetic-e02-v1",
        frozenset(services),
        (*costs, replace(costs[0], id="study-replay")),
    )
    facts = ModuleFacts(
        lambda: existing_world(runtime),
        runtime.store,
        cost_statement_source=SyntheticWorldCostStatementPort(lambda: existing_world(runtime)),
    )
    svc = AnalyticsService(facts, MockFacts(world.tenant_id), clock=utc_now)
    finance = PERSONAS_BY_KEY["finance-operator"].principal()

    after_econ = svc.economics(finance, live_q["period_start"], live_q["period_end"], live_q["mode"], None)
    assert after_econ["state"] == "complete", after_econ["gaps"]
    assert after_econ["close_state"] == "synthetic_cost_statement"
    assert after_econ["consolidated"]["collected"] == "109200"
    assert after_econ["consolidated"]["recognized"] == "104000"
    assert after_econ["consolidated"]["refunded"] == "100"
    assert after_econ["total_cost"] == "900.01"
    assert after_econ["contribution"] == "103099.99"
    assert len(after_econ["allocations"]) == 5

    # Per-customer cost records cite the new statement version and source IDs
    unit_records = svc.records(
        finance,
        "service_cost_per_customer",
        live_q["period_start"],
        live_q["period_end"],
        live_q["mode"],
        after_econ["period"]["as_of"],
        None,
        0,
        20,
    )
    assert unit_records["source_version"] == "synthetic-e02-v1"
    assert unit_records["total"] == 3

    # Historical snapshot prior to cost statement arrival remains unavailable
    historic = svc.economics(finance, live_q["period_start"], live_q["period_end"], live_q["mode"], before_as_of)
    assert historic["state"] == "unavailable" and historic["contribution"] is None


@product_gap("G2", "analytics read model has no customer realized investment performance or credibility fields")
def test_gap_g2_e02_customer_realized_performance_and_credibility_absent_from_analytics(monkeypatch):
    """UC-21-H E02: analytics must expose customer realized result credibility separate from pool performance."""
    _runtime, _app, client, _world, _s = _make_runtime_and_seeder(monkeypatch)
    overview = read(client, "/metrics", "sales-supervisor", **QUERY)
    econ = read(client, "/service-economics", "finance-operator", **QUERY)
    metric_ids = sorted(row["id"] for row in overview["metrics"])
    econ_keys = sorted(econ.keys())
    has_customer_result = any(
        any(tok in name for tok in ("realized_return", "customer_performance", "investment_result", "credibility"))
        for name in (*metric_ids, *econ_keys)
    )
    required(has_customer_result, {"metric_ids": metric_ids, "econ_keys": econ_keys})


@product_gap("G3", "AnalyticsEconomics has no forecast/expected contribution fields separate from realized figures")
def test_gap_g3_e02_expected_forecast_and_realized_contribution_not_separated(monkeypatch):
    """UC-21-H step 2 & E02: expected/forecast contribution must be distinct from realized revenue/contribution."""
    _runtime, _app, client, _world, _s = _make_runtime_and_seeder(monkeypatch)
    econ = read(client, "/service-economics", "finance-operator", **QUERY)
    top_keys = sorted(econ.keys())
    chain_keys = sorted(econ["chains"][0].keys())
    has_forecast = any(
        any(tok in key for tok in ("expected", "forecast", "projected", "predicted"))
        for key in (*top_keys, *chain_keys)
    )
    required(has_forecast, {"top_keys": top_keys, "chain_keys": chain_keys})


@product_gap("G4", "ImprovementHandoff blocks unavailable data gaps and does not allow M14 owner dispatch")
def test_gap_g4_e02_data_gap_cannot_dispatch_owner_via_improvement_handoff(monkeypatch):
    """UC-21-H E02: missing cost data gap must allow dispatching a data owner to supply authoritative source."""
    _runtime, _app, client, world, s = _make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    _seed_three_chain_postings(s, world, posted_at, include_refund=False)

    today = utc_now().astimezone(TAIPEI).date()
    live_q = {
        "period_start": (today - timedelta(days=2)).isoformat(),
        "period_end": (today + timedelta(days=2)).isoformat(),
        "mode": "module_data",
    }
    overview = read(client, "/metrics", "finance-operator", **live_q)
    metric = index(overview)["service_cost_per_customer"]
    assert metric["state"] == "unavailable" and metric["gaps"]

    resp = client.post(
        f"{PATH}/improvements/preview",
        json={
            "metric": "service_cost_per_customer",
            "group": "standard_advisory",
            "start": live_q["period_start"],
            "end": live_q["period_end"],
            "as_of": overview["period"]["as_of"],
            "record_id": "standard_advisory",
        },
        headers=auth("finance-operator"),
    )
    required(resp.status_code == 200, (resp.status_code, resp.json().get("code"), metric["gaps"]))
