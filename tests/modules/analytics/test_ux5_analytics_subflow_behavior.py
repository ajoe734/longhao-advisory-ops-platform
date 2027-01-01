"""UC-21-H subflow behavior verification and gap register via official entrypoints.

Covers UC-21-H N01 (steps 1-5), E01 and E02 against the assembled FastAPI app
and official AnalyticsService / ImprovementHandoff / ModuleFacts entrypoints.
Business state changes go exclusively through HTTP commands, signed webhooks,
and official service methods; module stores are only read to confirm zero
unintended writes. All identities, customers, payments, costs, thresholds and
observation periods are explicitly synthetic.

A ``product_gap`` test states what UC-21-H requires and fails today. Only
``SpecGap`` counts as a recorded gap, so broken fixtures or unexpected passes
fail the suite. Each one holds a single requirement and checks values, not just
names. Where UC-21-H fixes no field name, the test uses a provisional one that
ux5-analytics-subflow-behavior.md lists; rename it here once the contract is
approved. Gaps with no request contract to call are recorded only in that file.
Existing assertions already proven in qa/test_ux_v4_analytics.py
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
from types import SimpleNamespace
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
from modules.crm.synthetic_sources import WINDOWS, SyntheticSourceInputs
from modules.finance_control.domain import canonical_hash
from modules.subscriptions.service import PLANS
from qa.test_ux_v4_analytics import PATH, QUERY, auth, index, live_period, read, response_contract
from qa.test_ux_v4_crm import actor_for, case_path, generate, submit_sample
from tests.modules.service_cases.test_ux5_crm_annual_lifecycle import diagnostic  # noqa: F401
from tests.modules.service_cases.test_ux5_service_subflow_behavior import annual  # noqa: F401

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
        s.service("M04", "applications").register(
            world.tenant_id, standard_ref["application_id"], standard_ref["customer_id"])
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


def _service_with_synthetic_costs(runtime, world, services, period: dict, posted_at: datetime, version: str):
    """AnalyticsService reading one complete synthetic cost statement (900.01 TWD) through the explicit port."""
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
    facts = ModuleFacts(
        lambda: existing_world(runtime),
        runtime.store,
        cost_statement_source=SyntheticWorldCostStatementPort(lambda: existing_world(runtime)),
    )
    return AnalyticsService(facts, MockFacts(world.tenant_id), clock=utc_now)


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
    gen_s02 = generate(s, "S02")
    decisions_s02 = [row for row in gen_s02.body["decisions"] if row["reason"] == "assigned"]
    assert len(decisions_s02) == 1
    case_s02 = s.call(actor_for(s, decisions_s02[0]), "GET", case_path(decisions_s02[0]))
    s.call(
        actor_for(s, decisions_s02[0]),
        "POST",
        case_path(decisions_s02[0]),
        {"action": "close_failed", "outcome": "declined"},
        etag=case_s02.etag,
    )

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

    # S02 has maturity_days=10 and minimum_sample=3: immature (8 < 10) and below threshold (1 < 3) at mid_as_of
    s02_mid = groups[s02_key]
    assert s02_mid["state"] == "unavailable"
    assert s02_mid["value"] is None
    assert (s02_mid["observations"], s02_mid["pending"]) == (1, 1)
    assert s02_mid["gaps"] == ["成熟有效樣本未達規則門檻 3 筆。"]

    # Below-threshold cohort retains its failed opportunity and blocks baseline lock
    s02_mid_records = read(
        client,
        "/metrics/rule_conversion_rate/records",
        "sales-supervisor",
        **period,
        as_of=iso(mid_as_of),
        group=s02_key,
    )
    assert s02_mid_records["total"] == 1
    assert s02_mid_records["records"][0]["id"] == decisions_s02[0]["opportunity_id"]
    assert s02_mid_records["records"][0]["state"] == "pending"
    assert s02_mid_records["records"][0]["denominator"] == "0"
    assert any(
        ref["resource"] == "source_generation" and ref["version"] == "S02@1.1"
        for ref in s02_mid_records["records"][0]["sources"]
    )
    s02_preview = client.post(
        f"{PATH}/improvements/preview",
        json={
            "metric": "rule_conversion_rate",
            "group": s02_key,
            "start": period["period_start"],
            "end": period["period_end"],
            "as_of": mid_overview["period"]["as_of"],
            "record_id": decisions_s02[0]["opportunity_id"],
        },
        headers=auth("sales-supervisor"),
    )
    assert s02_preview.status_code == 409
    assert s02_preview.json()["code"] == "IMPROVEMENT_SOURCE_CHANGED"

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

    # No capability ranking fields or rate-sorted leaderboard ordering
    forbidden_rank_tokens = ("rank", "ranking", "leaderboard", "ability", "score", "tier", "salesperson_rank")
    for key in (
        *mid_metric.keys(),
        *(k for g in mid_metric["groups"] for k in g.keys()),
        *(k for r in mid_records["records"] for k in r.keys()),
    ):
        assert not any(tok in key.lower() for tok in forbidden_rank_tokens), key
    assert [g["key"] for g in mid_metric["groups"]] == sorted(groups.keys())

    # At mature_as_of: same cohort and rule version mature completely; declined and unreachable remain
    full_overview = read(client, "/metrics", "sales-supervisor", **period, as_of=iso(mature_as_of))
    full_metric = index(full_overview)["rule_conversion_rate"]
    full_groups = {g["key"]: g for g in full_metric["groups"]}
    for key in (k for g in full_metric["groups"] for k in g.keys()):
        assert not any(tok in key.lower() for tok in forbidden_rank_tokens), key
    s01_full = full_groups[s01_key]
    assert s01_full["state"] == "complete"
    assert (s01_full["observations"], s01_full["pending"], s01_full["denominator"], s01_full["value"]) == (6, 0, "6", "0")

    s02_full = full_groups[s02_key]
    assert s02_full["state"] == "unavailable"
    assert (s02_full["observations"], s02_full["pending"]) == (1, 0)
    assert s02_full["value"] is None
    assert s02_full["gaps"] == ["成熟有效樣本未達規則門檻 3 筆。"]
    s02_full_records = read(
        client,
        "/metrics/rule_conversion_rate/records",
        "sales-supervisor",
        **period,
        as_of=iso(mature_as_of),
        group=s02_key,
    )
    assert s02_full_records["total"] == 1
    assert s02_full_records["records"][0]["id"] == decisions_s02[0]["opportunity_id"]
    assert s02_full_records["records"][0]["state"] == "observed"
    assert s02_full_records["records"][0]["denominator"] == "1"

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


def _one_expired_entitlement(monkeypatch):
    """One synthetic standard entitlement judged renewable by S05 that expired without a renewal."""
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
    day = ends.astimezone(TAIPEI).date()
    period = {
        "period_start": day.isoformat(),
        "period_end": (day + timedelta(days=1)).isoformat(),
        "mode": "module_data",
    }
    return TestClient(platform_http.create_app(_runtime)), period, entitlement["id"]


@product_gap(
    "G1",
    "DEFAULT_POLICY keeps renewal_minimum_sample_scope='none' to preserve locked qa/test_ux_v4_analytics.py and SUBSCRIPTION-owned test_ux5_renewal_cohort_conflicts.py; configurable fix is implemented and verified under AnalyticsPolicy",
)
def test_gap_g1_e01_renewal_rate_ignores_s05_minimum_sample_threshold(monkeypatch):
    """UC-21-H E01: renewal_rate must withhold ratio when sample < S05 minimum_sample (3)."""
    client, period, _entitlement_id = _one_expired_entitlement(monkeypatch)
    overview = read(client, "/metrics", "sales-supervisor", **period)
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
    services, payment_payloads, refund_payload = _seed_three_chain_postings(s, world, posted_at, include_refund=False)
    assert refund_payload is None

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
    assert before_econ["consolidated"]["refunded"] == "0"
    assert all(entry["source"]["module"] == "M14" for entry in before_econ["entries"])
    before_as_of = before_econ["period"]["as_of"]

    before_overview = read(client, "/metrics", "finance-operator", **live_q, as_of=before_as_of)
    before_unit = index(before_overview)["service_cost_per_customer"]
    assert before_unit["state"] == "unavailable"
    assert before_unit["value"] is None
    assert before_unit["groups"] == []
    assert before_unit["gaps"]

    # Replay payment webhooks: revenue may never double-count
    for body in (*payment_payloads,):
        s.call(
            "payment-adapter",
            "POST",
            "/webhooks/payments",
            body,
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

    def m14_snapshot():
        return (
            deepcopy(runtime.store.audits()),
            deepcopy(runtime.store.outbox()),
            world.modules["M14"].repository.read(deepcopy),
        )

    before_m14 = m14_snapshot()

    after_econ = svc.economics(finance, live_q["period_start"], live_q["period_end"], live_q["mode"], None)
    assert after_econ["state"] == "complete", after_econ["gaps"]
    assert after_econ["close_state"] == "synthetic_cost_statement"
    assert after_econ["consolidated"]["collected"] == "109200"
    assert after_econ["consolidated"]["recognized"] == "104000"
    assert after_econ["consolidated"]["refunded"] == "0"
    assert after_econ["total_cost"] == "900.01"
    assert after_econ["contribution"] == "103099.99"
    assert len(after_econ["allocations"]) == 5

    # Summary metric updates after the new cost statement arrives
    after_overview = svc.view(
        finance,
        live_q["period_start"],
        live_q["period_end"],
        live_q["mode"],
        after_econ["period"]["as_of"],
    )
    after_unit = index(after_overview)["service_cost_per_customer"]
    assert after_unit["state"] == "segmented"
    assert after_unit["source_version"] == "synthetic-e02-v1"
    assert after_unit["gaps"] == []
    assert {g["key"]: (g["state"], g["value"], g["denominator"]) for g in after_unit["groups"]} == {
        "online_model": ("complete", "300.01", "1"),
        "standard_advisory": ("complete", "300", "1"),
        "guided_member": ("complete", "300", "1"),
    }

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

    # All analytics reads leave M14 repository, audit and outbox untouched
    assert m14_snapshot() == before_m14


@product_gap(
    "G2",
    "DEFAULT_POLICY uses v4_published (locked api/openapi.yaml additionalProperties:false); customer_results is implemented on the single path under UX5_EXTENDED_POLICY and remaining-contracts.patch",
)
def test_gap_g2_e02_unknown_customer_results_are_stated_and_never_filled_from_pool_performance(monkeypatch):
    """UC-21-H step 2 & E02: with no authorized customer result, say so and never show pool performance instead."""
    from qa.test_ux_v4_catalog import catalog_snapshot, ingest

    _runtime, _app, client, _world, _s = _make_runtime_and_seeder(monkeypatch)
    # A verified model pool return exists, so substituting it is possible and must not happen.
    pool = ingest(client, catalog_snapshot(str(uuid4()), source_version=1), uuid4().hex)
    assert pool.status_code == 202, pool.text

    econ = read(client, "/service-economics", "finance-operator", **live_period())
    # Provisional contract: customer_results = {state, value, gaps, sources}
    result = econ.get("customer_results")
    required(
        isinstance(result, dict)
        and result.get("state") == "unavailable"
        and result.get("value", "absent") is None
        and bool(result.get("gaps"))
        and all(isinstance(gap, str) and gap.strip() for gap in result["gaps"])
        and result.get("sources") == [],
        {"customer_results": result, "econ_keys": sorted(econ)},
    )


@product_gap(
    "G3",
    "DEFAULT_POLICY uses v4_published (locked api/openapi.yaml additionalProperties:false); forecast is implemented on the single path under UX5_EXTENDED_POLICY and remaining-contracts.patch",
)
def test_gap_g3_n01_step2_forecast_is_separate_and_never_changes_realized_contribution(monkeypatch):
    """UC-21-H step 2 & section 5: a forecast has its own state and source and leaves realized figures alone."""
    runtime, _app, _client, world, s = _make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    services, _payments, _refund = _seed_three_chain_postings(s, world, posted_at)
    period = live_period()
    svc = _service_with_synthetic_costs(runtime, world, services, period, posted_at, "synthetic-g3-v1")
    finance = PERSONAS_BY_KEY["finance-operator"].principal()
    econ = svc.economics(finance, period["period_start"], period["period_end"], period["mode"], None)
    assert econ["state"] == "complete", econ["gaps"]

    realized = {
        "recognized": econ["consolidated"]["recognized"],
        "contribution": econ["contribution"],
        "chains": {chain["id"]: chain["contribution"] for chain in econ["chains"]},
    }
    # Provisional contract: forecast = {state, expected_contribution, gaps, sources}
    forecast = econ.get("forecast")
    stated = False
    if isinstance(forecast, dict) and forecast.get("state") == "unavailable":
        stated = forecast.get("expected_contribution", "absent") is None and bool(forecast.get("gaps"))
    elif isinstance(forecast, dict) and forecast.get("state") == "complete":
        posted = {(entry["source"]["resource"], entry["source"]["id"]) for entry in econ["entries"]}
        refs = [(ref.get("resource"), ref.get("id")) for ref in forecast.get("sources") or ()]
        stated = (
            isinstance(forecast.get("expected_contribution"), str)
            and bool(refs)
            and all(all(ref) for ref in refs)
            and posted.isdisjoint(refs)
        )
    required(
        stated
        and realized == {
            "recognized": "104000",
            "contribution": "103099.99",
            "chains": {"online_model": "842.85", "standard_advisory": "33985.71", "guided_member": "68271.43"},
        },
        {"forecast": forecast, "realized": realized, "econ_keys": sorted(econ)},
    )


def test_gap_g14_e02_confirmed_earned_refund_reversal_not_deducted_from_recognized_or_contribution(monkeypatch):
    """UC-21-H E02 & §5: confirmed earned refund reversal must reduce net recognized revenue and contribution."""
    runtime, _app, _client, world, s = _make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    services, _payments, refund_payload = _seed_three_chain_postings(s, world, posted_at, include_refund=True)
    assert refund_payload is not None

    # Replay the confirmed refund webhook once: refunded total must never double-count
    s.call(
        "payment-adapter",
        "POST",
        "/webhooks/refunds",
        refund_payload,
        headers=s.webhook_headers("payment-provider-01"),
    )

    today = utc_now().astimezone(TAIPEI).date()
    live_q = {
        "period_start": (today - timedelta(days=2)).isoformat(),
        "period_end": (today + timedelta(days=2)).isoformat(),
        "mode": "module_data",
    }
    svc = _service_with_synthetic_costs(runtime, world, services, live_q, posted_at, "synthetic-g14-v1")
    finance = PERSONAS_BY_KEY["finance-operator"].principal()
    after_econ = svc.economics(finance, live_q["period_start"], live_q["period_end"], live_q["mode"], None)
    assert after_econ["state"] == "complete", after_econ["gaps"]
    assert after_econ["consolidated"]["refunded"] == "100"
    assert after_econ["total_cost"] == "900.01"

    std_chain = next(c for c in after_econ["chains"] if c["id"] == "standard_advisory")
    required(
        after_econ["contribution"] == "102999.99" and std_chain["contribution"] == "33885.71",
        {
            "consolidated_recognized": after_econ["consolidated"]["recognized"],
            "consolidated_refunded": after_econ["consolidated"]["refunded"],
            "consolidated_contribution": after_econ["contribution"],
            "standard_advisory_recognized": std_chain["flows"]["recognized"],
            "standard_advisory_contribution": std_chain["contribution"],
        },
    )


# ---------------------------------------------------------------------------
# N01 Steps 1-3: Full population cohort, itemized economics, drill-down
# ---------------------------------------------------------------------------


def _build_s01_six_outcome_cohort(monkeypatch):
    """Create a synthetic S01 cohort covering success->refund, declined, unreachable, failed, uncontacted, contacted."""
    from modules.crm.synthetic_sources import OFFERS
    from modules.customer_identity_application.ports import VerifiedIdentity
    from qa.test_ux_v4_crm import onboard_customer, seed_configuration

    t_assign = utc_now() - timedelta(minutes=10)
    t_mature = t_assign + timedelta(days=8)
    t_refund = t_mature + timedelta(hours=1)
    query_clock = t_refund + timedelta(minutes=5)

    runtime, app, client, world, s = _make_runtime_and_seeder(monkeypatch, clock=lambda: query_clock)
    m10 = world.service("M10", "service")
    m10.source_inputs = SyntheticSourceInputs(world, t_assign)
    m10._clock = lambda: t_assign

    config = seed_configuration(s)
    member = "member-a"
    display = "合成漏斗會員"
    proof = s.asset("synthetic identity proof for analytics cohort")
    s.service("M01", "identity_provider").register(
        proof.asset_id,
        VerifiedIdentity(
            "legendflow",
            f"synthetic:{member}",
            "https://legendflow.example.invalid",
            "longhao-ops",
            s.now,
            s.now + timedelta(days=30),
            "aal2",
            display,
            "member-a@example.invalid",
            None,
        )
    )
    customer = s.call(
        "cms-operator",
        "POST",
        "/customers",
        {
            "external_system": "legendflow",
            "verified_identity_proof_ref": proof.asset_id,
            "display_name": display,
        },
    ).body["id"]
    first_signal = sorted(
        (sig for sig in m10.source_inputs.signal_records.values() if sig.source == "S01"),
        key=lambda sig: sig.id,
    )[0]
    m10.source_inputs.signal_records[first_signal.id] = replace(first_signal, customer_id=customer)

    decisions = generate(s, "S01").body["decisions"]
    assert len(decisions) == 6
    by_customer = {row["customer_id"]: row for row in decisions}
    opp_success = by_customer[customer]
    others = [row for row in decisions if row["customer_id"] != customer]
    opp_declined, opp_unreachable, opp_app_failed, opp_uncontacted, opp_contacted = others

    # Opp 0: full official onboarding + conversion claim + supervisor approval
    m10._clock = lambda: utc_now()
    seller = actor_for(s, opp_success)
    path0 = case_path(opp_success)
    opp0_url = path0.removesuffix("/source-case")
    # A lead carries no stated need. Nothing is offered until sales records what the customer said.
    fresh = s.call(seller, "GET", path0)
    unasked = s.call(seller, "POST", path0, {"action": "recommend"}, etag=fresh.etag, expect=(409,))
    assert unasked.body["code"] == "need_confirmation_required"
    needed = s.call(seller, "POST", path0, {
        "action": "record_outcome", "outcome": "interested", "need_summary": "合成研究訂閱需求", "next_step": "提出固定報價",
        "contacted_at": iso(utc_now()), "channel": "phone"}, etag=fresh.etag)
    recommended = s.call(seller, "POST", path0, {"action": "recommend"}, etag=needed.etag)
    activity_at = utc_now()
    activity = s.call(
        seller,
        "POST",
        f"{opp0_url}/activities",
        {
            "activity_type": "meeting",
            "occurred_at": iso(activity_at),
            "activity_evidence_asset_id": s.asset("CRM cohort meeting").asset_id,
            "customer_response_evidence_id": s.asset("CRM cohort reply").asset_id,
            "needs_summary": "合成研究訂閱需求",
            "next_action": "客戶自行申辦",
            "next_action_due_at": iso(activity_at + timedelta(days=1)),
            "outcome": "proposal_requested",
        },
        etag=recommended.etag,
    )
    s.now = utc_now()
    converted = onboard_customer(s, config, member, display, "0900000601", annual_fee=OFFERS["online"].amount)
    claim = s.call(
        seller,
        "POST",
        f"{opp0_url}/conversion-claims",
        {
            "application_id": converted["application_id"],
            "contract_id": converted["contract_service_id"],
            "finance_transaction_ref": converted["payment_id"],
            "sales_activity_ids": [activity.body["id"]],
            "conversion_type": "new_subscription",
            "claimed_salesperson_id": s.actor(seller),
            "reason_code": "synthetic_converted",
        },
        etag=activity.etag,
    )
    approval = s.call(
        "sales-supervisor",
        "POST",
        f"/crm/conversions/{claim.body['id']}/decision",
        {
            "decision": "approve",
            "reason_code": "verified_fixed_offer",
            "approved_salesperson_id": s.actor(seller),
            "causality_evidence_asset_id": s.asset("CRM cohort causality").asset_id,
        },
        etag=claim.etag,
    )
    assert approval.body["state"] == "approved"

    # Opp 1: declined (close_failed)
    c1 = s.call(actor_for(s, opp_declined), "GET", case_path(opp_declined))
    s.call(actor_for(s, opp_declined), "POST", case_path(opp_declined), {"action": "close_failed", "outcome": "declined"}, etag=c1.etag)

    # Opp 2: unreachable (record_outcome)
    c2 = s.call(actor_for(s, opp_unreachable), "GET", case_path(opp_unreachable))
    s.call(
        actor_for(s, opp_unreachable),
        "POST",
        case_path(opp_unreachable),
        {"action": "record_outcome", "outcome": "unreachable", "next_step": "二次聯繫"},
        etag=c2.etag,
    )

    # Opp 3: application_failed (close_failed / churn)
    c3 = s.call(actor_for(s, opp_app_failed), "GET", case_path(opp_app_failed))
    s.call(
        actor_for(s, opp_app_failed),
        "POST",
        case_path(opp_app_failed),
        {"action": "close_failed", "outcome": "application_failed"},
        etag=c3.etag,
    )

    # Opp 4: untouched (uncontacted)
    # Opp 5: contacted, no conversion
    c5 = s.call(actor_for(s, opp_contacted), "GET", case_path(opp_contacted))
    contact = {"action": "record_outcome", "outcome": "contacted", "next_step": "追蹤評估"}
    # S11.2: a contact without its time and channel is not a contact.
    untimed = s.call(actor_for(s, opp_contacted), "POST", case_path(opp_contacted), contact, etag=c5.etag, expect=(422,))
    assert [error["field"] for error in untimed.body["field_errors"]] == ["contacted_at"]
    s.call(
        actor_for(s, opp_contacted),
        "POST",
        case_path(opp_contacted),
        {**contact, "contacted_at": iso(utc_now()), "channel": "phone"},
        etag=c5.etag,
    )

    # Reverse the approved conversion via official M10 consumer events after maturity
    def consume_m10(name: str, aggregate: str, payload: dict, at: datetime) -> None:
        path = REPO_ROOT / "events" / "examples" / f"{name}.v1.json"
        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope.update(
            tenant_id=world.tenant_id,
            event_id=str(uuid4()),
            aggregate_id=aggregate,
            correlation_id=str(uuid4()),
            idempotency_key=str(uuid4()),
            occurred_at=iso(at),
            emitted_at=iso(at),
            payload=payload,
            payload_sha256=canonical_hash(payload),
        )
        assert world.modules["M10"].consumer.consume(envelope).status == "applied"

    m10._clock = lambda: t_refund
    consume_m10(
        "contract.service_ended",
        converted["contract_service_id"],
        {
            "contract_service_id": converted["contract_service_id"],
            "contract_id": converted["contract_id"],
            "customer_id": customer,
            "ended_at": iso(t_refund - timedelta(minutes=5)),
        },
        t_refund - timedelta(minutes=5),
    )
    consume_m10(
        "finance.refund_confirmed",
        str(uuid4()),
        {
            "refund_id": str(uuid4()),
            "contract_id": converted["contract_id"],
            "original_payment_id": converted["payment_id"],
            "allocation_snapshot_id": str(uuid4()),
            "confirmed_at": iso(t_refund),
        },
        t_refund,
    )

    assign_day = t_assign.astimezone(TAIPEI).date()
    period = {
        "period_start": assign_day.isoformat(),
        "period_end": (assign_day + timedelta(days=1)).isoformat(),
        "mode": "module_data",
    }
    return {
        "runtime": runtime,
        "app": app,
        "client": client,
        "world": world,
        "seeder": s,
        "decisions": decisions,
        "opp_ids": {row["opportunity_id"] for row in decisions},
        "outcomes": {
            opp_success["opportunity_id"]: "refunded",
            opp_declined["opportunity_id"]: "declined",
            opp_unreachable["opportunity_id"]: "unreachable",
            opp_app_failed["opportunity_id"]: "application_failed",
            opp_uncontacted["opportunity_id"]: "uncontacted",
            opp_contacted["opportunity_id"]: "contacted",
        },
        "period": period,
        "t_assign": t_assign,
        "t_mature": t_mature,
        "t_refund": t_refund,
        "query_clock": query_clock,
    }


def test_n01_step1_full_population_keeps_success_refused_uncontacted_unreachable_churn_and_refund_in_denominator(
    monkeypatch,
):
    """UC-21-H N01 step 1: all 6 outcomes remain in the mature cohort denominator after refund reversal."""
    ctx = _build_s01_six_outcome_cohort(monkeypatch)
    client, period = ctx["client"], ctx["period"]
    as_of = iso(ctx["query_clock"])

    overview = read(client, "/metrics", "sales-supervisor", **period, as_of=as_of)
    metric = index(overview)["rule_conversion_rate"]
    assert metric["source_version"] == "m10-source-generation-v1"
    group, = metric["groups"]
    assert group["key"].startswith("S01／")
    assert (group["state"], group["observations"], group["pending"], group["denominator"], group["numerator"]) == (
        "complete",
        6,
        0,
        "6",
        "0",
    )

    detail = read(
        client,
        "/metrics/rule_conversion_rate/records",
        "sales-supervisor",
        **period,
        as_of=as_of,
        group=group["key"],
    )
    assert detail["period"] == overview["period"]
    assert detail["source_version"] == metric["source_version"]
    assert detail["total"] == 6
    assert {row["id"] for row in detail["records"]} == ctx["opp_ids"]
    assert all(row["denominator"] == "1" for row in detail["records"])
    assert all(
        {ref["resource"] for ref in row["sources"]} >= {"source_generation", "source_assignment"}
        for row in detail["records"]
    )

    # Authorization boundaries on step 1 / step 3
    marketing_overview = read(client, "/metrics", "marketing", **period, as_of=as_of)
    assert index(marketing_overview)["rule_conversion_rate"]["can_drill"] is False
    assert (
        client.get(f"{PATH}/metrics/rule_conversion_rate/records", params={**period, "as_of": as_of}, headers=auth("marketing")).status_code
        == 403
    )
    assert client.get(f"{PATH}/metrics", params=period, headers=auth("member-a")).status_code == 403
    assert client.get(f"{PATH}/metrics", params=period).status_code == 401
    assert (
        client.get(f"{PATH}/metrics", params=period, headers={**auth("sales-supervisor"), "X-Tenant-Id": str(uuid4())}).status_code
        == 400
    )


@pytest.mark.parametrize("name", ["source", "service", "rule_version"])
def test_gap_g5_n01_step1_metrics_query_filters_before_reading(monkeypatch, name):
    """UC-21-H N01 step 1: each filter returns exactly its own groups, with their figures unchanged."""
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=TAIPEI)
    t1 = t0 + timedelta(days=2)
    _runtime, _app, client, world, s = _make_runtime_and_seeder(monkeypatch, clock=lambda: t0 + timedelta(days=15))
    m10 = world.service("M10", "service")
    m10.source_inputs = SyntheticSourceInputs(world, t0)
    m10._clock = lambda: t0
    for source in ("S01", "S02", "S07"):  # S01 and S02 sell the online service, S07 the standard one
        generate(s, source)

    # A second approved S01 rule version assigns one later lead in the same month.
    rules = "/crm/sources/S01/rules"
    draft = s.call(
        "sales-supervisor",
        "POST",
        rules,
        {
            "action": "draft",
            "number": 2,
            "settings": {"maturity_days": 7, "minimum_sample": 1, "minimum_signals": 1, **WINDOWS},
            "effective_from": iso(t0 + timedelta(days=1)),
        },
        etag='"1"',
    )
    simulated = s.call("sales-supervisor", "POST", rules, {"action": "simulate", "number": 2}, etag=draft.etag)
    approve = {"action": "approve", "number": 2}
    # S11.3: the maker checks a sample of the trial before another supervisor may approve.
    unsampled = s.call("sales-supervisor-2", "POST", rules, approve, etag=simulated.etag, expect=(409,))
    assert unsampled.body["code"] == "sample_review_required"
    s.call("sales-supervisor-2", "POST", rules, approve, etag=submit_sample(s, "S01", simulated).etag)
    first = next(sig for sig in m10.source_inputs.signal_records.values() if sig.source == "S01")
    later = replace(first, id=str(uuid4()), customer_id=str(uuid4()), occurred_at=t1, consent_evidence_id=str(uuid4()))
    m10.source_inputs.signal_records[later.id] = later
    m10._clock = lambda: t1
    assert [row["rule_number"] for row in generate(s, "S01").body["decisions"]] == [2]

    period = {"period_start": "2026-12-01", "period_end": "2027-01-01", "mode": "module_data"}

    def groups(**filters):
        return index(read(client, "/metrics", "sales-supervisor", **period, **filters))["rule_conversion_rate"]["groups"]

    # The unfiltered query proves that every filter has something to keep and something to drop.
    everything = groups()
    assert [group["key"].split("／")[:3] for group in everything] == [
        ["S01", "online@offer-2026.11", "1"],
        ["S01", "online@offer-2026.11", "2"],
        ["S02", "online@offer-2026.11", "1"],
        ["S07", "standard@ux4-crm-synthetic-v1", "1"],
    ]
    row, = read(
        client, "/metrics/rule_conversion_rate/records", "sales-supervisor", **period, group=everything[1]["key"],
    )["records"]
    second_rule, = {ref["version"] for ref in row["sources"] if ref["resource"] == "source_generation"}

    # Provisional parameter names. The service value is the published service chain id.
    value, expected = {
        "source": ("S01", everything[:2]),
        "service": ("standard_advisory", everything[3:]),
        "rule_version": (second_rule, everything[1:2]),
    }[name]
    kept = groups(**{name: value})
    required(kept == expected, {"filter": {name: value}, "kept": [group["key"] for group in kept]})


@product_gap(
    "G6a",
    "DEFAULT_POLICY uses v4_published (locked api/openapi.yaml additionalProperties:false); record outcome is implemented on the single path under UX5_EXTENDED_POLICY and remaining-contracts.patch",
)
def test_gap_g6_n01_step1_each_assigned_record_states_its_own_outcome(monkeypatch):
    """UC-21-H N01 step 1: refund, refusal, no answer, failed application, no contact and contact stay apart."""
    ctx = _build_s01_six_outcome_cohort(monkeypatch)
    client, period = ctx["client"], ctx["period"]
    detail = read(
        client, "/metrics/rule_conversion_rate/records", "sales-supervisor", **period, as_of=iso(ctx["query_clock"]),
    )
    # Provisional field and labels; naming the outcome must not move a record out of the denominator.
    shown = {row["id"]: (row.get("outcome"), row["numerator"], row["denominator"]) for row in detail["records"]}
    required(
        shown == {key: (label, "0", "1") for key, label in ctx["outcomes"].items()},
        {"shown": sorted(shown.values(), key=str), "record_keys": sorted(detail["records"][0])},
    )


@product_gap(
    "G6b",
    "DEFAULT_POLICY uses v4_published (locked api/openapi.yaml additionalProperties:false); renewal lost outcome is implemented on the single path under UX5_EXTENDED_POLICY and remaining-contracts.patch",
)
def test_gap_g6_n01_step1_expired_service_without_renewal_is_stated_as_lost(monkeypatch):
    """UC-21-H N01 step 1: an expiry with no renewal is listed as lost and stays in the denominator."""
    client, period, entitlement_id = _one_expired_entitlement(monkeypatch)
    row, = read(client, "/metrics/renewal_rate/records", "sales-supervisor", **period)["records"]
    assert row["id"] == entitlement_id
    # Provisional field and label, as in G6a.
    required(
        (row.get("outcome"), row["numerator"], row["denominator"]) == ("lost", "0", "1"),
        {"outcome": row.get("outcome"), "numerator": row["numerator"], "denominator": row["denominator"],
         "record_keys": sorted(row)},
    )


def test_gap_g7_n01_step1_assigned_cohort_historical_snapshot_loses_pre_refund_approval(monkeypatch):
    """UC-21-H N01 step 1: the approved conversion shows before the refund reversal and not after it."""
    ctx = _build_s01_six_outcome_cohort(monkeypatch)
    client, period = ctx["client"], ctx["period"]
    shown = {}
    for moment, as_of in (("before_refund", ctx["t_mature"]), ("after_refund", ctx["query_clock"])):
        overview = read(client, "/metrics", "sales-supervisor", **period, as_of=iso(as_of))
        group, = index(overview)["rule_conversion_rate"]["groups"]
        shown[moment] = (group["numerator"], group["denominator"], group["state"])
    required(shown == {"before_refund": ("1", "6", "complete"), "after_refund": ("0", "6", "complete")}, shown)


def test_n01_step2_and_step3_drill_down_cross_checks_cases_costs_and_isolation(monkeypatch):
    """UC-21-H N01 steps 2-3: cross-role drill-down separates cases, diagnostic fulfillment, and finance without writes."""
    runtime, _app, client, world, s = _make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    _services, _payments, refund_payload = _seed_three_chain_postings(s, world, posted_at, include_refund=True)
    assert refund_payload is not None
    # Replay the confirmed refund webhook once before read-only checks to confirm no double-counting
    s.call(
        "payment-adapter",
        "POST",
        "/webhooks/refunds",
        refund_payload,
        headers=s.webhook_headers("payment-provider-01"),
    )
    m10 = world.service("M10", "service")
    m10.source_inputs = SyntheticSourceInputs(world, posted_at)
    m10._clock = lambda: posted_at
    generate(s, "S01")

    today = utc_now().astimezone(TAIPEI).date()
    live_q = {
        "period_start": (today - timedelta(days=2)).isoformat(),
        "period_end": (today + timedelta(days=2)).isoformat(),
        "mode": "module_data",
    }

    def snapshot_stores():
        return (
            deepcopy(runtime.store.audits()),
            deepcopy(runtime.store.outbox()),
            {key: world.modules[key].repository.read(deepcopy) for key in ("M10", "M13", "M14")},
        )

    before = snapshot_stores()

    # Finance sees itemized flows & gaps, cannot drill CRM rule records
    econ = read(client, "/service-economics", "finance-operator", **live_q)
    assert econ["consolidated"]["receivable"] is not None
    assert econ["consolidated"]["collected"] == "109200"
    assert Decimal(econ["consolidated"]["recognized"]) > 0
    assert econ["consolidated"]["refunded"] == "100"
    assert econ["state"] == "unavailable" and econ["contribution"] is None and econ["gaps"]
    assert client.get(f"{PATH}/metrics/rule_conversion_rate/records", params=live_q, headers=auth("finance-operator")).status_code == 403

    # Service supervisor sees cost gap without economics access
    svc_overview = read(client, "/metrics", "service-supervisor", **live_q, as_of=econ["period"]["as_of"])
    svc_metric = index(svc_overview)["service_cost_per_customer"]
    assert svc_metric["state"] == "unavailable" and svc_metric["gaps"]
    assert client.get(f"{PATH}/service-economics", params=live_q, headers=auth("service-supervisor")).status_code == 403

    # Sales supervisor drills into cohort cases matching summary envelope and source version
    sales_overview = read(client, "/metrics", "sales-supervisor", **live_q, as_of=econ["period"]["as_of"])
    sales_metric = index(sales_overview)["rule_conversion_rate"]
    s01_group = sales_metric["groups"][0]
    drill = read(
        client,
        "/metrics/rule_conversion_rate/records",
        "sales-supervisor",
        **live_q,
        as_of=econ["period"]["as_of"],
        group=s01_group["key"],
    )
    assert drill["period"] == sales_overview["period"] == econ["period"]
    assert drill["metric_version"] == sales_overview["metric_version"] == econ["metric_version"]
    assert drill["source_version"] == sales_metric["source_version"]
    assert drill["total"] == 6

    # All reads/drills produce zero writes
    assert snapshot_stores() == before


@product_gap(
    "G8",
    "DEFAULT_POLICY uses v4_published (locked api/openapi.yaml additionalProperties:false); direct_cost/shared_cost split is implemented under UX5_EXTENDED_POLICY and remaining-contracts.patch",
)
def test_gap_g8_n01_step2_direct_and_shared_cost_add_up_to_total_cost(monkeypatch):
    """UC-21-H N01 step 2: direct and shared cost are listed apart and always add up to total cost."""
    _runtime, _app, client, _world, _s = _make_runtime_and_seeder(monkeypatch)
    econ = read(client, "/service-economics", "finance-operator", **QUERY)
    missing = read(client, "/service-economics", "finance-operator", **live_period())
    assert econ["state"] == "complete" and missing["state"] == "unavailable"

    # Provisional names. Only what UC-21-H itself names is classified here: shared research is shared
    # and fulfilment is direct. How AI, data and labor split is an open policy question.
    names = ("direct_cost", "shared_cost")
    rows = [(econ, econ["cost_totals"]), *((chain, chain["costs"]) for chain in econ["chains"])]
    split = [tuple(row.get(name) for name in names) for row, _ in rows]
    balanced = all(isinstance(value, str) for pair in split for value in pair) and all(
        Decimal(direct) + Decimal(shared) == Decimal(row["total_cost"])
        and Decimal(direct) >= Decimal(costs["fulfilment"])
        and Decimal(shared) >= Decimal(costs["shared_research"])
        for (row, costs), (direct, shared) in zip(rows, split, strict=True)
    ) and all(
        sum(Decimal(pair[i]) for pair in split[1:]) == Decimal(split[0][i]) for i in range(2)
    )
    unknown = all(row.get(name, "absent") is None for row in (missing, *missing["chains"]) for name in names)
    required(balanced and unknown, {"split": split, "unknown_when_cost_missing": unknown, "econ_keys": sorted(econ)})


def _assigned_drill(monkeypatch):
    """S01 and S07 assignments with their M10 decisions, so owners and demand differ between records."""
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=TAIPEI)
    _runtime, _app, client, world, s = _make_runtime_and_seeder(monkeypatch, clock=lambda: t0 + timedelta(days=15))
    m10 = world.service("M10", "service")
    m10.source_inputs = SyntheticSourceInputs(world, t0)
    m10._clock = lambda: t0
    decisions = {
        row["opportunity_id"]: row
        for source in ("S01", "S07")
        for row in generate(s, source).body["decisions"]
        if row["reason"] == "assigned"
    }
    drill = read(
        client,
        "/metrics/rule_conversion_rate/records",
        "sales-supervisor",
        period_start="2026-12-01",
        period_end="2027-01-01",
        mode="module_data",
    )
    assert {row["id"] for row in drill["records"]} == set(decisions) and len(decisions) == 8
    return drill["records"], decisions


def test_gap_g9_n01_step3_each_assigned_record_links_to_its_own_case(monkeypatch):
    """UC-21-H N01 step 3: every assigned record opens its own opportunity."""
    records, _decisions = _assigned_drill(monkeypatch)
    links = {row["id"]: [ref["link"] for ref in row["sources"] if ref["link"]] for row in records}
    # The route already used by the legacy opportunity records in ModuleFacts._crm.
    required(
        all(f"/crm/opportunities/{key}" in found for key, found in links.items()),
        {"records": len(links), "links": sorted(link for found in links.values() for link in found)},
    )


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param(("owner_id",), id="assignment",
                     marks=product_gap("G9b", "DEFAULT_POLICY uses v4_published (locked api/openapi.yaml additionalProperties:false); record context.owner_id is implemented under UX5_EXTENDED_POLICY and remaining-contracts.patch")),
        pytest.param(("signal_id", "condition", "segment"), id="demand",
                     marks=product_gap("G9c", "DEFAULT_POLICY uses v4_published (locked api/openapi.yaml additionalProperties:false); record context demand fields are implemented under UX5_EXTENDED_POLICY and remaining-contracts.patch")),
    ],
)
def test_gap_g9_n01_step3_assigned_records_carry_the_facts_to_check_first(monkeypatch, fields):
    """UC-21-H N01 step 3: assignment and demand are checked before anyone judges sales ability."""
    records, decisions = _assigned_drill(monkeypatch)
    expected = {key: tuple(row[name] for name in fields) for key, row in decisions.items()}
    assert len(set(expected.values())) > 1
    # Provisional contract: record["context"], holding M10's own decision values under M10's names.
    shown = {row["id"]: tuple((row.get("context") or {}).get(name) for name in fields) for row in records}
    required(shown == expected, {"fields": fields, "shown": sorted(set(shown.values()), key=str),
                                 "record_keys": sorted(records[0])})


# ---------------------------------------------------------------------------
# N01 Steps 4-5: Delegated improvement handoff & post-maturity comparison
# ---------------------------------------------------------------------------


class _SyntheticImprovementPort:
    """In-memory synthetic CommandPort enforcing authorization, version, and idempotency."""

    def __init__(self, expected_actor, owner_id: str, expected_version: int = 3):
        self.expected_actor = expected_actor
        self.owner_id = owner_id
        self.expected_version = expected_version
        self.calls: list[str] = []
        self.writes: dict[str, object] = {}

    def lookup(self, principal, command):
        from longhao_platform.types import PlatformError

        self.calls.append("lookup")
        if principal != self.expected_actor or command.request.owner_id != self.owner_id:
            raise PlatformError(403, "TARGET_DENIED")
        receipt = self.writes.get(command.request.idempotency_key)
        if receipt and receipt.digest != command.digest:
            raise PlatformError(409, "KEY_REUSED")
        return receipt

    def execute(self, principal, command):
        from longhao_platform.types import PlatformError
        from modules.analytics.improvement_handoff import Receipt

        self.calls.append("execute")
        if principal != self.expected_actor:
            raise PlatformError(403, "TARGET_DENIED")
        if command.request.expected_version != self.expected_version:
            raise PlatformError(409, "VERSION_CONFLICT")
        key = command.request.idempotency_key
        assert key not in self.writes
        receipt = Receipt(digest=command.digest, work_id="m10-improvement-1")
        self.writes[key] = receipt
        return receipt


def _setup_mature_s01_cohort(monkeypatch):
    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=TAIPEI)
    query_clock = t0 + timedelta(days=15)
    runtime, app, client, world, s = _make_runtime_and_seeder(monkeypatch, clock=lambda: query_clock)
    m10 = world.service("M10", "service")
    m10.source_inputs = SyntheticSourceInputs(world, t0)
    m10._clock = lambda: t0
    generate(s, "S01")
    period = {"period_start": "2026-12-01", "period_end": "2027-01-01", "mode": "module_data"}
    as_of = iso(query_clock)
    overview = read(client, "/metrics", "sales-supervisor", **period, as_of=as_of)
    group = index(overview)["rule_conversion_rate"]["groups"][0]
    drill = read(
        client,
        "/metrics/rule_conversion_rate/records",
        "sales-supervisor",
        **period,
        as_of=as_of,
        group=group["key"],
    )
    selection = {
        "metric": "rule_conversion_rate",
        "group": group["key"],
        "start": period["period_start"],
        "end": period["period_end"],
        "as_of": overview["period"]["as_of"],
        "record_id": drill["records"][0]["id"],
    }
    return runtime, app, client, world, s, m10, selection, query_clock


def test_n01_step4_real_module_facts_improvement_handoff_delegates_idempotently_and_rejects_unauthorized_or_stale(
    monkeypatch,
):
    """UC-21-H N01 step 4: real ModuleFacts cohort delegates idempotently and rejects denied or stale commands."""
    from modules.analytics.http import improvement_ports

    _runtime, app, client, world, s, m10, selection, query_clock = _setup_mature_s01_cohort(monkeypatch)
    preview_resp = client.post(
        f"{PATH}/improvements/preview",
        json=selection,
        headers=auth("sales-supervisor"),
    )
    assert preview_resp.status_code == 200, preview_resp.text
    snap = preview_resp.json()
    assert snap["source_version"] == "m10-source-generation-v1"
    assert snap["rule_versions"] == ["S01@1.1"]
    assert snap["evidence"] and all("link" not in ref for ref in snap["evidence"])

    owner_id = str(uuid4())
    payload = {
        "selection": selection,
        "fingerprint": snap["fingerprint"],
        "module": "M10",
        "owner_id": owner_id,
        "problem": "規則轉換率待檢視",
        "measure": "檢視來源分派規則與觀察期",
        "target": "0.5",
        "observe_from": "2027-01-01",
        "observe_until": "2027-02-01",
        "expected_version": 3,
        "idempotency_key": "ux5-kpi-step4-001",
    }

    # With no target port at all the answer is not_connected. The host's own wiring is G11a.
    app.dependency_overrides[improvement_ports] = lambda: {}
    unconnected = client.post(f"{PATH}/improvements/submit", json=payload, headers=auth("sales-supervisor"))
    assert unconnected.status_code == 200
    assert unconnected.json() == {"state": "not_connected", "work_id": None}

    # Connected synthetic target port: delegates once and deduplicates identical replay
    port = _SyntheticImprovementPort(PERSONAS_BY_KEY["sales-supervisor"].principal(), owner_id, expected_version=3)
    app.dependency_overrides[improvement_ports] = lambda: {"M10": port}
    try:
        first = client.post(f"{PATH}/improvements/submit", json=payload, headers=auth("sales-supervisor"))
        assert first.status_code == 200, first.text
        assert first.json() == {"state": "confirmed", "work_id": "m10-improvement-1"}

        replay = client.post(f"{PATH}/improvements/submit", json=payload, headers=auth("sales-supervisor"))
        assert replay.status_code == 200, replay.text
        assert replay.json() == first.json()
        assert port.calls == ["lookup", "execute", "lookup"]
        assert len(port.writes) == 1

        # Negative 1: unauthorized roles denied before touching target port
        calls_before = list(port.calls)
        for denied_actor in ("marketing", "finance-operator"):
            assert (
                client.post(f"{PATH}/improvements/preview", json=selection, headers=auth(denied_actor)).status_code
                == 403
            )
            denied = client.post(f"{PATH}/improvements/submit", json=payload, headers=auth(denied_actor))
            assert denied.status_code == 403 and denied.json()["code"] == "IMPROVEMENT_SOURCE_DENIED"
        assert port.calls == calls_before

        # Negative 2: stale expected_version rejected by target without write
        stale_ver = client.post(
            f"{PATH}/improvements/submit",
            json={**payload, "expected_version": 99, "idempotency_key": "ux5-kpi-step4-002"},
            headers=auth("sales-supervisor"),
        )
        assert stale_ver.status_code == 409 and stale_ver.json()["code"] == "VERSION_CONFLICT"
        assert len(port.writes) == 1

        # Negative 3: stale ETag on M10 rule update rejected with 412
        draft = s.call(
            "sales-supervisor",
            "POST",
            "/crm/sources/S01/rules",
            {
                "action": "draft",
                "number": 2,
                "settings": {"maturity_days": 7, "minimum_sample": 3, "minimum_signals": 1},
                "effective_from": iso(query_clock + timedelta(days=1)),
            },
            etag='"1"',
        )
        s.call(
            "sales-supervisor",
            "POST",
            "/crm/sources/S01/rules",
            {"action": "simulate", "number": 2},
            etag='"999"',
            expect=(412,),
        )
        assert draft.body["status"] == "draft"

        # Negative 4: source cohort changes after preview -> stale fingerprint rejected before target port
        extra_feed = SyntheticSourceInputs(world, datetime(2026, 12, 10, 9, 5, tzinfo=TAIPEI))
        base_sig = next(sig for sig in extra_feed.signal_records.values() if sig.source == "S01")
        new_sig = replace(
            base_sig,
            id=str(uuid4()),
            customer_id=str(uuid4()),
            occurred_at=datetime(2026, 12, 10, 9, 5, tzinfo=TAIPEI),
            consent_evidence_id=str(uuid4()),
        )
        m10.source_inputs.signal_records[new_sig.id] = new_sig
        m10._clock = lambda: datetime(2026, 12, 10, 9, 5, tzinfo=TAIPEI)
        generate(s, "S01")

        calls_before_stale = list(port.calls)
        stale_fp = client.post(
            f"{PATH}/improvements/submit",
            json={**payload, "idempotency_key": "ux5-kpi-step4-003"},
            headers=auth("sales-supervisor"),
        )
        assert stale_fp.status_code == 409 and stale_fp.json()["code"] == "IMPROVEMENT_SOURCE_CHANGED"
        assert port.calls == calls_before_stale
    finally:
        app.dependency_overrides.clear()


def _reconciled_settlement(monkeypatch):
    """A real settlement import: one line matches a confirmed payment and one does not."""
    from modules.finance_control.ports import SettlementLine

    _runtime, app, client, world, s = _make_runtime_and_seeder(monkeypatch)
    posted_at = (utc_now() - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    _services, payments, _refund = _seed_three_chain_postings(s, world, posted_at)
    lines = [
        SettlementLine(payments[0]["provider_transaction_ref"], Decimal("1200"), Decimal("24"), Decimal("1176"), "TWD", "line-1"),
        SettlementLine("synthetic-unmatched", Decimal("100"), Decimal("2"), Decimal("98"), "TWD", "line-2"),
    ]
    statement = s.asset("合成結算對帳單")
    s.service("M14", "statements").register(world.tenant_id, statement.asset_id, statement.sha256, lines)
    s.call(
        "finance-operator",
        "POST",
        "/finance/settlement-imports",
        {
            "provider": "synthetic_payment_provider",
            "batch_ref": "synthetic-kpi-g10",
            "settlement_date": posted_at.date().isoformat(),
            "statement_asset_id": statement.asset_id,
            "statement_sha256": statement.sha256,
            "declared_gross": {"amount": "1300.00", "currency": "TWD"},
            "declared_fee": {"amount": "26.00", "currency": "TWD"},
            "declared_net": {"amount": "1274.00", "currency": "TWD"},
            "declared_count": 2,
            "format_version": "settlement-csv-v1",
        },
    )
    return app, client, ("0.5", "1", "2")


def _published_research(monkeypatch):
    """One decision whose signed research was really published."""
    from qa.test_ux_v4_research import decision_handoff, publish_decision

    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    _runtime, app, client, world, _s = _make_runtime_and_seeder(monkeypatch)
    publish_decision(client, world, decision_handoff(client), "SYNTHETIC_RESEARCH")
    return app, client, ("1", "1", "1")


@pytest.mark.parametrize(
    "prepare, actor, metric_id, module",
    [
        pytest.param(_published_research, "research-supervisor", "research_basis_completeness", "M06", id="research"),
        pytest.param(_reconciled_settlement, "finance-operator", "automatic_reconciliation_rate", "M14", id="reconciliation"),
    ],
)
def test_gap_g10_n01_step4_improvement_reaches_the_owner_of_each_source(monkeypatch, prepare, actor, metric_id, module):
    """UC-21-H N01 step 4: a complete research or reconciliation figure can be handed over once, as shown."""
    from modules.analytics.http import improvement_ports

    app, client, figures = prepare(monkeypatch)
    period = live_period()
    overview = read(client, "/metrics", actor, **period)
    metric = index(overview)[metric_id]
    as_of = overview["period"]["as_of"]
    row = read(client, f"/metrics/{metric_id}/records", actor, **period, as_of=as_of)["records"][0]
    assert (metric["state"], metric["groups"], metric["can_drill"]) == ("complete", [], True)
    assert (metric["value"], metric["numerator"], metric["denominator"]) == figures

    # Neither metric has groups, so the selection names the whole metric with a null group (provisional).
    selection = {
        "metric": metric_id,
        "group": None,
        "start": period["period_start"],
        "end": period["period_end"],
        "as_of": as_of,
        "record_id": row["id"],
    }
    preview = client.post(f"{PATH}/improvements/preview", json=selection, headers=auth(actor))
    snap = preview.json()
    required(
        preview.status_code == 200
        and (snap["value"], snap["numerator"], snap["denominator"]) == figures
        and snap["source_version"] == metric["source_version"]
        and [ref["id"] for ref in snap["evidence"]] == [ref["id"] for ref in row["sources"]],
        {"step": "preview", "status": preview.status_code, "code": snap.get("code")},
    )

    owner = PERSONAS_BY_KEY[actor].principal()
    port = _SyntheticImprovementPort(owner, str(owner.actor_id), expected_version=1)
    app.dependency_overrides[improvement_ports] = lambda: {module: port}
    payload = {
        "selection": selection,
        "fingerprint": snap["fingerprint"],
        "module": module,
        "owner_id": str(owner.actor_id),
        "problem": "合成改善問題",
        "measure": "合成改善措施",
        "target": "1",
        "observe_from": period["period_end"],
        "observe_until": (date.fromisoformat(period["period_end"]) + timedelta(days=30)).isoformat(),
        "expected_version": 1,
        "idempotency_key": f"ux5-kpi-g10-{module}",
    }
    answers = [client.post(f"{PATH}/improvements/submit", json=payload, headers=auth(actor)) for _ in range(2)]
    required(
        all(answer.status_code == 200 and answer.json()["state"] == "confirmed" for answer in answers)
        and port.calls == ["lookup", "execute", "lookup"],
        {"step": "submit", "answers": [(answer.status_code, answer.json()) for answer in answers], "calls": port.calls},
    )


@product_gap(
    "G11a",
    "default host keeps improvement_ports() empty until M10/M13 durable CommandPorts are wired; preserves locked test_ux5_improvement_handoff_http.py::test_submit_without_target",
)
def test_gap_g11_n01_step4_default_host_delivers_the_improvement_once(monkeypatch):
    """UC-21-H N01 step 4: the host as shipped reaches M10, and a replay returns the same work."""
    _runtime, _app, client, _world, s, _m10, selection, _clock = _setup_mature_s01_cohort(monkeypatch)
    snap = client.post(f"{PATH}/improvements/preview", json=selection, headers=auth("sales-supervisor")).json()
    rule, = (row for row in s.call("sales-supervisor", "GET", "/crm/sources/S01").body["rules"] if row["number"] == 1)
    payload = {
        "selection": selection,
        "fingerprint": snap["fingerprint"],
        "module": "M10",
        # An existing supervisor: CommandPort must refuse an assignee the target tenant does not know.
        "owner_id": str(PERSONAS_BY_KEY["sales-supervisor"].principal().actor_id),
        "problem": "預設宿主接線檢查",
        "measure": "檢視目標模組接線",
        "target": "0.5",
        "observe_from": "2027-01-01",
        "observe_until": "2027-02-01",
        "expected_version": rule["revision"],
        "idempotency_key": "ux5-kpi-g11-001",
    }
    first, replay = (
        client.post(f"{PATH}/improvements/submit", json=payload, headers=auth("sales-supervisor")) for _ in range(2)
    )
    answer = first.json()
    required(
        first.status_code == 200
        and answer.get("state") == "confirmed"
        and bool(answer.get("work_id"))
        and replay.json() == answer,
        {"status": first.status_code, "answer": answer, "replay": replay.json()},
    )


@product_gap(
    "G11b",
    "api/openapi.yaml is owned by contract steward; full OpenAPI delta is staged in database/proposals/ux-v5/analytics/remaining-contracts.patch",
)
def test_gap_g11_n01_step4_improvement_routes_are_published_in_openapi(monkeypatch):
    """UC-21-H N01 step 4: each served improvement route has a published operation, body and response."""
    _runtime, app, _client, _world, _s = _make_runtime_and_seeder(monkeypatch)
    served = {
        path.removeprefix("/api/v1"): item["post"]["operationId"]
        for path, item in app.openapi()["paths"].items()
        if path.startswith(f"{PATH}/improvements/") and "post" in item
    }
    assert {"/analytics/improvements/preview", "/analytics/improvements/submit"} <= set(served)
    published = response_contract().schema["paths"]

    def described(path, operation_id):
        operation = published.get(path, {}).get("post", {})
        answer = operation.get("responses", {}).get("200", {})
        return (
            operation.get("operationId") == operation_id
            and bool(operation.get("requestBody"))
            and bool(answer.get("content", {}).get("application/json", {}).get("schema"))
        )

    unpublished = sorted(path for path, operation_id in served.items() if not described(path, operation_id))
    required(not unpublished, {"unpublished": unpublished})


def test_n01_step5_post_maturity_two_period_like_for_like_comparison_at_shared_as_of(monkeypatch):
    """UC-21-H N01 step 5: baseline and post-improvement periods compare at one shared as_of without bleed."""
    p1_at = datetime(2026, 11, 10, 9, 0, tzinfo=TAIPEI)
    p2_at = datetime(2026, 12, 10, 9, 0, tzinfo=TAIPEI)
    shared_clock = datetime(2027, 1, 5, 0, 0, tzinfo=TAIPEI)

    _runtime, _app, client, world, s = _make_runtime_and_seeder(monkeypatch, clock=lambda: shared_clock)
    m10 = world.service("M10", "service")
    full_feed, wave1, wave2, other = _split_s01_inputs(world, p1_at, p2_at)
    m10.source_inputs = full_feed

    # P1 (November baseline): 3 assigned leads
    full_feed.signal_records = {**other, **wave1}
    m10._clock = lambda: p1_at
    generate(s, "S01")

    p1 = {"period_start": "2026-11-01", "period_end": "2026-12-01", "mode": "module_data"}
    p2 = {"period_start": "2026-12-01", "period_end": "2027-01-01", "mode": "module_data"}
    shared_as_of = iso(shared_clock)

    baseline_before_p2 = read(client, "/metrics", "sales-supervisor", **p1, as_of=shared_as_of)

    # P2 (December post-improvement): 3 new leads in separate period
    full_feed.signal_records = {**other, **wave1, **wave2}
    m10._clock = lambda: p2_at
    generate(s, "S01")

    baseline_after_p2 = read(client, "/metrics", "sales-supervisor", **p1, as_of=shared_as_of)
    followup_p2 = read(client, "/metrics", "sales-supervisor", **p2, as_of=shared_as_of)

    assert baseline_after_p2 == baseline_before_p2
    assert baseline_after_p2["period"]["as_of"] == followup_p2["period"]["as_of"]
    assert baseline_after_p2["period"]["timezone"] == followup_p2["period"]["timezone"] == "Asia/Taipei"
    assert baseline_after_p2["metric_version"] == followup_p2["metric_version"]

    m1 = index(baseline_after_p2)["rule_conversion_rate"]
    m2 = index(followup_p2)["rule_conversion_rate"]
    assert m1["source_version"] == m2["source_version"] == "m10-source-generation-v1"
    assert (m1["groups"][0]["denominator"], m1["groups"][0]["pending"]) == ("3", 0)
    assert (m2["groups"][0]["denominator"], m2["groups"][0]["pending"]) == ("3", 0)
    assert m1["groups"][0]["key"] != m2["groups"][0]["key"]

    # Separate periods keep synthetic mock economics isolated without cross-period bleed
    econ_p1 = read(client, "/service-economics", "finance-operator", period_start="2026-11-01", period_end="2026-12-01", mode="mock_reconciliation", as_of=shared_as_of)
    econ_p2 = read(client, "/service-economics", "finance-operator", period_start="2026-12-01", period_end="2027-01-01", mode="mock_reconciliation", as_of=shared_as_of)
    assert econ_p1["state"] == "unavailable" and econ_p1["consolidated"]["recognized"] is None
    assert econ_p2["state"] == "complete" and econ_p2["consolidated"]["recognized"] == "5800"
    assert econ_p1["period"]["as_of"] == econ_p2["period"]["as_of"]


@pytest.fixture(scope="module")
def service_quality():
    """Three M13 cases: an open complaint, one resolved at first contact, one resolved and then reopened."""
    from qa.test_ux_v4_crm import onboard_customer, seed_configuration
    from qa.test_ux_v4_service import open_case, service_seeder
    from tests.modules.service_cases.test_ux5_service_subflow_behavior import detail, phone_notice, resolve

    with service_seeder() as s:
        deal = onboard_customer(s, seed_configuration(s), "member-a", "合成品質會員", "0900000701")

        def opened(category):
            return open_case(s, deal["customer_id"], category, contract_id=deal["contract_id"]).body["id"]

        complaint, solved, reopened = opened("complaint"), opened("contract"), opened("contract")
        for case_id in (solved, reopened):
            resolve(s, case_id, phone_notice(s, case_id))
        again = s.call(
            "member-a", "POST", f"/service-cases/{reopened}/reopen", {"reason_code": "same_problem"},
            etag=detail(s, reopened).etag,
        )
        assert again.body["state"] == "reopened"
        assert not s.world.failures
        yield SimpleNamespace(client=s.client, complaint=complaint, solved=solved, reopened=reopened)


# Provisional metric names and denominators; docs section 4.1 lists what still needs approval.
QUALITY = {
    "complaint_rate": lambda cases: {cases.complaint: "1", cases.solved: "0", cases.reopened: "0"},
    "first_contact_resolution_rate": lambda cases: {cases.solved: "1", cases.reopened: "0"},
}


def _by_case(records) -> dict[str, str]:
    """Numerator of each counted record, keyed by the one versioned M13 case it cites."""
    counted = {}
    for row in records:
        cases = {ref["id"] for ref in row["sources"]
                 if ref["module"] == "M13" and ref["resource"] == "service_case" and ref["version"]}
        key = cases.pop() if len(cases) == 1 and row["denominator"] == "1" else f"uncounted:{row['id']}"
        counted[key] = row["numerator"]
    return counted


@pytest.mark.parametrize(
    "metric_id",
    [
        pytest.param("complaint_rate", marks=product_gap("G12a", "DEFAULT_POLICY uses v4_published (locked 13-metric OpenAPI enum); complaint_rate is implemented under UX5_EXTENDED_POLICY and remaining-contracts.patch")),
        pytest.param("first_contact_resolution_rate",
                     marks=product_gap("G12b", "DEFAULT_POLICY uses v4_published (locked 13-metric OpenAPI enum); first_contact_resolution_rate is implemented under UX5_EXTENDED_POLICY and remaining-contracts.patch")),
    ],
)
def test_gap_g12_n01_step5_service_quality_counts_every_case_from_m13(service_quality, metric_id):
    """UC-21-H N01 step 5 & W06: quality is counted from M13 cases, and bad outcomes stay in the denominator."""
    overview = read(service_quality.client, "/metrics", "service-supervisor", **live_period())
    metrics = index(overview)
    expected = QUALITY[metric_id](service_quality)
    shown, counted = None, None
    if metric_id in metrics:
        metric = metrics[metric_id]
        shown = (metric["state"], metric["numerator"], metric["denominator"])
        counted = _by_case(read(
            service_quality.client, f"/metrics/{metric_id}/records", "service-supervisor",
            **live_period(), as_of=overview["period"]["as_of"],
        )["records"])
    required(
        shown == ("complete", "1", str(len(expected))) and counted == expected,
        {"metric": metric_id, "shown": shown, "counted": counted, "metric_ids": sorted(metrics)},
    )


@product_gap(
    "G12c",
    "DEFAULT_POLICY uses v4_published (locked 13-metric OpenAPI enum); obligation_completion_rate is implemented under UX5_EXTENDED_POLICY and remaining-contracts.patch",
)
def test_gap_g12_n01_step5_obligation_counts_before_and_after_it_is_fulfilled(annual):  # noqa: F811
    """UC-21-H N01 step 5 & W06: an owed annual review is in the denominator before it is done, and done only once held."""
    from tests.modules.service_cases.test_ux5_annual_review import completion
    from tests.modules.service_cases.test_ux5_service_subflow_behavior import ANALYST, detail

    s, case_id = annual.s, annual.case_id
    slot = annual.now + timedelta(days=1)
    annual.book("scheduled", slot)
    annual.move_to(slot)
    done = s.call(
        ANALYST, "POST", f"/service-cases/{case_id}/fulfillments", completion(slot), etag=detail(s, case_id).etag,
    ).body

    runtime = s.client.app.state.runtime
    facts = ModuleFacts(lambda: existing_world(runtime), runtime.store)
    svc = AnalyticsService(facts, facts, clock=lambda: slot + timedelta(hours=1))
    supervisor = PERSONAS_BY_KEY["service-supervisor"].principal()
    first = annual.now.astimezone(TAIPEI).date() - timedelta(days=60)
    args = first.isoformat(), (first + timedelta(days=90)).isoformat(), "module_data"

    # Provisional metric name and denominator, as above.
    metric_id = "obligation_completion_rate"

    def at(moment):
        metric = index(svc.view(supervisor, *args, iso(moment))).get(metric_id)
        if metric is None:
            return None
        records = svc.records(supervisor, metric_id, *args, iso(moment), None, 0, 100)["records"]
        cited = {ref["id"] for row in records for ref in row["sources"] if ref["module"] == "M13" and ref["version"]}
        return metric["numerator"], metric["denominator"], case_id in cited, done["id"] in cited

    shown = {"owed": at(slot - timedelta(hours=1)), "held": at(slot + timedelta(hours=1))}
    required(
        shown == {"owed": ("0", "1", True, False), "held": ("1", "1", True, True)},
        {"metric": metric_id, "shown": shown},
    )
