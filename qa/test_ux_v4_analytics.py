"""UC-12/15/21: Frame 21 through the composed application and published reads."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import cache
from hashlib import sha256
from pathlib import Path
import hmac
import json
from uuid import uuid4

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, iso, seed_app
from longhao_platform.synthetic_world import existing_world
from modules.analytics.domain import DEFINITIONS, TAIPEI, utc_now
from modules.legendflow_delivery.domain import CHANNEL_PROVIDER_NAME
from modules.legendflow_delivery.ports import IntegrationKey
from qa.test_ux_v4_research import platform as research_platform
from qa.test_ux_v4_recovery import platform as recovery_platform
from qa.test_ux_v4_service import scenario as fulfillment_scenario, schemas as fulfillment_schemas
from qa.test_ux_v4_crm import crm as crm_scenario
from qa.test_ux_v4_subscriptions import platform as subscription_platform


QUERY = {"period_start": "2026-12-01", "period_end": "2027-01-01", "mode": "mock_reconciliation"}
PATH = "/api/v1/analytics"


def auth(persona: str):
    return {"Authorization": PERSONAS_BY_KEY[persona].authorization}


@cache
def response_contract():
    spec = yaml.safe_load((Path(__file__).parents[1] / "api/openapi.yaml").read_text())
    return Draft202012Validator(spec, format_checker=FormatChecker())


def read(client, route, persona, **params):
    response = client.get(PATH + route, params=params, headers=auth(persona))
    assert response.status_code == 200, response.text
    data = response.json()
    name = {"/metrics": "AnalyticsOverview", "/service-economics": "AnalyticsEconomics"}.get(route, "AnalyticsRecordResult")
    response_contract().evolve(schema={"$ref": f"#/components/schemas/{name}"}).validate(data)
    return data


@pytest.fixture(scope="module")
def frozen_mock():
    runtime = PlatformRuntime.bootstrap()
    client = TestClient(create_app(runtime))
    return client


@pytest.fixture
def module_world():
    runtime = PlatformRuntime.bootstrap()
    app = create_app(runtime)
    summary = seed_app(app, runtime)
    assert summary["failures"] == []
    return runtime, TestClient(app), summary


def index(data):
    return {row["id"]: row for row in data["metrics"]}


def test_all_thirteen_have_period_formula_source_version_and_authorized_reference(frozen_mock):
    client = frozen_mock
    by_role = {
        "suitability-reviewer": {"eligible_match_rate", "recommendation_acceptance_rate"},
        "research-supervisor": {"signal_processing_time", "research_basis_completeness"},
        "delivery-operator": {"valid_delivery_rate", "unknown_resolution_time"},
        "sales-supervisor": {"same_source_upgrade_rate", "rule_conversion_rate", "renewal_rate"},
        "finance-operator": {"automatic_reconciliation_rate", "refund_completion_time", "service_cost_per_customer"},
        "internal-auditor": {"audit_evidence_time"},
    }
    covered = set()
    for actor, expected in by_role.items():
        overview = read(client, "/metrics", actor, **QUERY)
        assert len(overview["metrics"]) == len(DEFINITIONS) == 13
        assert overview["period"]["start"] == QUERY["period_start"]
        assert overview["period"]["end"] == QUERY["period_end"]
        assert overview["period"]["timezone"] == "Asia/Taipei"
        for identifier in expected:
            metric = index(overview)[identifier]
            assert metric["source"] and metric["formula"] and metric["denominator_label"] and metric["source_version"]
            assert metric["can_drill"]
            query = {**QUERY, "as_of": overview["period"]["as_of"]}
            if metric["groups"]:
                query["group"] = metric["groups"][0]["key"]
            detail = read(client, f"/metrics/{identifier}/records", actor, **query)
            assert detail["period"] == overview["period"]
            assert detail["records"] and all(ref["module"] == "MOCK" for row in detail["records"] for ref in row["sources"])
            assert detail["source_version"] == metric["source_version"]
            covered.add(identifier)
    assert len(covered) == 13


def test_grouped_cohorts_and_duration_keep_unmatched_or_pending_separate(frozen_mock):
    client = frozen_mock
    source = index(read(client, "/metrics", "sales-supervisor", **QUERY))["same_source_upgrade_rate"]
    assert source["state"] == "segmented" and source["value"] is None
    assert [(group["value"], group["denominator"]) for group in source["groups"]] == [("0.5", "2"), ("1", "1")]
    refund = index(read(client, "/metrics", "finance-operator", **QUERY))["refund_completion_time"]
    assert (refund["state"], refund["value"], refund["denominator"], refund["pending"]) == ("partial", "45", "1", 1)
    full = read(client, "/metrics/refund_completion_time/records", "finance-operator", **QUERY)
    assert any(ref["resource"] == "refund_approval" for ref in full["records"][0]["sources"])
    assert full["records"][1]["denominator"] == "0"
    first = read(client, "/metrics/refund_completion_time/records", "finance-operator", **QUERY, limit=1)
    second = read(client, "/metrics/refund_completion_time/records", "finance-operator", **QUERY, limit=1, offset=first["next_offset"])
    assert first["records"][0]["id"] != second["records"][0]["id"] and second["next_offset"] is None


def test_three_service_chains_conserve_one_replayed_shared_research_cost(frozen_mock):
    data = read(frozen_mock, "/service-economics", "finance-operator", **QUERY)
    assert data["policy_state"] == "TBD" and data["state"] == "complete" and data["close_state"] == "mock_closed"
    assert data["consolidated"]["collected"] == "10200"
    assert data["consolidated"]["recognized"] == "5800"
    assert data["consolidated"]["prepaid"] == "4100"
    assert data["consolidated"]["settled"] == "9990" and data["consolidated"]["psp_fee"] == "210"
    assert len(data["allocations"]) == 5
    shared, = [item for item in data["allocations"] if item["category"] == "shared_research"]
    assert shared["source_cost"] == "300.01"
    assert sum(Decimal(item["amount"]) for item in shared["shares"]) == Decimal("300.01")
    costs = sum(Decimal(chain["total_cost"]) for chain in data["chains"])
    contribution = sum(Decimal(chain["contribution"]) for chain in data["chains"])
    assert costs == Decimal(data["total_cost"]) == Decimal("800.01")
    assert contribution == Decimal(data["contribution"]) == Decimal("4999.99")
    assert data["cost_totals"]["shared_research"] == "300.01"
    for chain in data["chains"]:
        assert Decimal(chain["flows"]["recognized"]) - Decimal(chain["total_cost"]) == Decimal(chain["contribution"])
    absent = read(frozen_mock, "/service-economics", "finance-operator",
                  period_start="2025-01-01", period_end="2025-02-01", mode="mock_reconciliation")
    assert absent["state"] == "unavailable" and absent["consolidated"]["collected"] is None


def test_metric_access_is_limited_by_actor_and_tenant(frozen_mock):
    client = frozen_mock
    marketing = index(read(client, "/metrics", "marketing", **QUERY))
    assert marketing["same_source_upgrade_rate"]["can_drill"] is False
    assert marketing["refund_completion_time"]["state"] == "restricted"
    assert client.get(PATH + "/metrics/refund_completion_time/records", params=QUERY, headers=auth("marketing")).status_code == 403
    assert client.get(PATH + "/metrics/same_source_upgrade_rate/records", params=QUERY, headers=auth("marketing")).status_code == 403
    assert client.get(PATH + "/service-economics", params=QUERY, headers=auth("internal-auditor")).status_code == 403
    assert client.get(PATH + "/metrics", params=QUERY, headers=auth("member-a")).status_code == 403
    assert client.get(PATH + "/metrics", params=QUERY, headers={**auth("finance-operator"), "X-Tenant-Id": str(uuid4())}).status_code == 400

    class OtherTenant(SyntheticAuthenticator):
        _principals = {**SyntheticAuthenticator._principals,
                       "Bearer synthetic-other-finance": replace(PERSONAS_BY_KEY["finance-operator"].principal(), tenant_id=uuid4())}

    other = TestClient(create_app(PlatformRuntime.bootstrap(authenticator=OtherTenant())))
    headers = {"Authorization": "Bearer synthetic-other-finance"}
    foreign = other.get(PATH + "/metrics/refund_completion_time/records", params=QUERY, headers=headers)
    assert foreign.status_code == 200 and foreign.json()["records"] == []
    assert other.get(PATH + "/service-economics", params=QUERY, headers=headers).json()["consolidated"]["collected"] is None


def live_period():
    today = utc_now().astimezone(TAIPEI).date()
    return {"period_start": (today - timedelta(days=2)).isoformat(),
            "period_end": (today + timedelta(days=2)).isoformat(), "mode": "module_data"}


def test_uses_real_m14_batches_and_refund_evidence_without_guessing_costs(module_world):
    runtime, client, summary = module_world
    seeder = Seeder(client, existing_world(runtime))
    refund_id = summary["finance"]["refund_id"]
    request = seeder.call("finance-operator", "GET", f"/finance/refunds/{refund_id}")
    approve = seeder.call("finance-checker", "POST", f"/finance/refunds/{refund_id}/approval",
                          {"decision": "approve", "reason_code": "synthetic_reconciliation"}, etag=request.etag)
    seeder.call("refund-service", "POST", f"/finance/refunds/{refund_id}/execution", {
        "approval_record_id": refund_id, "original_payment_id": request.body["original_payment_id"],
        "provider_idempotency_key": "synthetic-kpi-refund-execution", "last_provider_status": "not_submitted",
    }, etag=approve.etag, expect=(503,))
    receipt = seeder.call("payment-adapter", "POST", "/webhooks/refunds", {
        "event_id": str(uuid4()), "refund_id": refund_id, "provider_refund_ref": "synthetic-kpi-paid-back",
        "status": "confirmed", "amount": request.body["requested_amount"], "provider_occurred_at": iso(utc_now()),
        "evidence_asset_id": seeder.asset("synthetic refund confirmation for KPI").asset_id,
    }, headers=seeder.webhook_headers("payment-provider-01"))
    assert receipt.body["status"] == "accepted"
    info = read(client, "/metrics", "finance-operator", **live_period())
    metrics = index(info)
    reconciliation = metrics["automatic_reconciliation_rate"]
    assert (reconciliation["value"], reconciliation["denominator"]) == ("0.5", "2")
    batch, = read(client, "/metrics/automatic_reconciliation_rate/records", "finance-operator", **live_period())["records"]
    assert batch["id"] == summary["finance"]["settlement_import_id"]
    refunds = read(client, "/metrics/refund_completion_time/records", "finance-operator", **live_period())["records"]
    approved = next(row for row in refunds if row["id"] == summary["finance"]["refund_id"])
    assert [ref["resource"] for ref in approved["sources"]] == ["refund_request", "refund_approval", "finance.refund_confirmed"]
    economics = read(client, "/service-economics", "finance-operator", **live_period())
    assert Decimal(economics["consolidated"]["collected"]) > 0
    assert Decimal(economics["consolidated"]["recognized"]) > 0
    assert economics["consolidated"]["settled"] is None
    assert economics["state"] == "unavailable" and economics["contribution"] is None
    assert all(chain["contribution"] is None for chain in economics["chains"])


def test_live_delivery_denominator_and_incomplete_crm_support_are_real(module_world):
    _runtime, client, _summary = module_world
    delivery = index(read(client, "/metrics", "delivery-operator", **live_period()))["valid_delivery_rate"]
    # The default synthetic provider acknowledged receipt of the request;
    # there is no successful delivered receipt in the seed.
    assert (delivery["state"], delivery["numerator"], delivery["denominator"], delivery["pending"]) == ("partial", "0", "1", 1)
    recipients = read(client, "/metrics/valid_delivery_rate/records", "delivery-operator", **live_period())["records"]
    assert {ref["module"] for ref in recipients[0]["sources"]} == {"M08", "M09"}
    crm = index(read(client, "/metrics", "sales-supervisor", **live_period()))["rule_conversion_rate"]
    assert crm["state"] == "unavailable" and crm["denominator"] is None and crm["observations"] >= 1
    source_rows = read(client, "/metrics/rule_conversion_rate/records", "sales-supervisor", **live_period())["records"]
    assert all(row["state"] == "diagnostic" for row in source_rows) and source_rows[0]["sources"][0]["module"] == "M10"
    support = index(read(client, "/metrics", "service-supervisor", **live_period()))["service_cost_per_customer"]
    assert support["value"] is None and support["observations"] >= 1
    assert read(client, "/metrics/service_cost_per_customer/records", "service-supervisor", **live_period())["records"]
    assert read(client, "/metrics/service_cost_per_customer/records", "finance-operator", **live_period())["records"] == []


def test_live_m09_delivered_receipt_counts_once_and_can_be_traced(module_world):
    runtime, client, _summary = module_world
    world = existing_world(runtime)
    s = Seeder(client, world)
    listed = s.call("delivery-operator", "GET", "/deliveries").body["items"]
    message = next(row for row in listed if row["provider_message_ref"])
    key_id = "synthetic-kpi-delivery-key"
    secret = b"local-only-synthetic-kpi-delivery-secret"
    s.service("M09", "integration_keys").register(IntegrationKey(
        key_id, world.tenant_id, secret, CHANNEL_PROVIDER_NAME[message["channel"]],
    ))
    before = read(client, "/metrics", "delivery-operator", **live_period())
    path = "/api/v1/webhooks/message-receipts"
    occurred = utc_now()
    event = str(uuid4())
    body = json.dumps({
        "event_id": event, "provider_message_ref": message["provider_message_ref"], "delivery_id": message["id"],
        "provider_sequence": 1, "provider_status": "delivered", "provider_occurred_at": iso(occurred),
        "provider_receipt_asset_id": s.asset("M09 synthetic delivered receipt").asset_id,
    }).encode()

    for attempt in range(2):
        timestamp, nonce = str(int(occurred.timestamp())), uuid4().hex
        material = "\n".join((timestamp, nonce, "POST", path, sha256(body).hexdigest())).encode()
        response = client.post(path, content=body, headers={
            "Content-Type": "application/json", "X-Integration-Key-Id": key_id,
            "X-Webhook-Timestamp": timestamp, "X-Webhook-Nonce": nonce,
            "X-Webhook-Signature": hmac.new(secret, material, sha256).hexdigest(),
            "Idempotency-Key": f"synthetic-kpi-delivered-{attempt}",
        })
        assert response.status_code == 202, response.text

    result = index(read(client, "/metrics", "delivery-operator", **live_period()))["valid_delivery_rate"]
    assert (result["value"], result["numerator"], result["denominator"], result["pending"]) == ("1", "1", "1", 0)
    query = {**live_period(), "as_of": before["period"]["as_of"]}
    assert index(read(client, "/metrics", "delivery-operator", **query))["valid_delivery_rate"]["numerator"] == "0"
    recipient, = read(client, "/metrics/valid_delivery_rate/records", "delivery-operator", **live_period())["records"]
    assert [source["resource"] for source in recipient["sources"]] == [
        "audience_recipient", "delivery_entitlement_check", "delivery", "delivery_attempt", "delivery_receipt",
    ]


@pytest.mark.parametrize("change", ["alias", "conflicting_amount", "missing_recognition", "outside_period"])
def test_source_identity_and_period_control_three_chain_totals(change):
    from modules.analytics.mock_facts import MockFacts, START
    from modules.analytics.service import AnalyticsService

    class Replay(MockFacts):
        def economy(self, tenant, period):
            data = super().economy(tenant, period)
            study = data.costs[0]
            if change == "missing_recognition":
                return replace(data, ledger=tuple(row for row in data.ledger
                               if (row.kind, row.chain) != ("recognized", "guided_member")))
            replay = replace(study, id="second-import")
            if change == "conflicting_amount":
                replay = replace(replay, amount=Decimal("1"))
            if change == "outside_period":
                replay = replace(study, at=START - timedelta(days=10), amount=Decimal("1"))
            return replace(data, costs=(*data.costs, replay))

    principal = PERSONAS_BY_KEY["finance-operator"].principal()
    facts = Replay(str(principal.tenant_id))
    result = AnalyticsService(facts, facts, clock=lambda: START + timedelta(days=31)).economics(
        principal, QUERY["period_start"], QUERY["period_end"], QUERY["mode"], None)
    if change in {"conflicting_amount", "missing_recognition"}:
        assert result["state"] == "unavailable" and result["contribution"] is None and result["gaps"]
    else:
        assert result["cost_totals"]["shared_research"] == "300.01"
        assert result["contribution"] == "4999.99"


def test_m10_generation_uses_assigned_cohort_and_maturity_cutoff():
    runtime = PlatformRuntime.bootstrap()
    client = TestClient(create_app(runtime))
    world = existing_world(runtime)
    seeder = Seeder(client, world)
    crm = world.service("M10", "service")
    assigned = utc_now() - timedelta(days=12)
    crm._clock = lambda: assigned
    from modules.crm.synthetic_sources import SyntheticSourceInputs
    crm.source_inputs = SyntheticSourceInputs(world, assigned)
    for code in ("S01", "S02"):
        seeder.call("sales-supervisor", "POST", f"/crm/sources/{code}/generations",
                    {"number": 1}, etag='"1"')
    query = {"period_start": assigned.astimezone(TAIPEI).date().isoformat(),
             "period_end": (assigned.astimezone(TAIPEI).date() + timedelta(days=1)).isoformat()}
    route = "/metrics/rule_conversion_rate/records"
    assert len(crm.repository.snapshot().source_assignments) == 7
    early = index(read(client, "/metrics", "marketing", **query,
                       as_of=iso(assigned + timedelta(days=6))))["rule_conversion_rate"]
    assert early["pending"] == 7 and early["value"] is None
    result = index(read(client, "/metrics", "sales-supervisor", **query))["rule_conversion_rate"]
    first, second = result["groups"]
    assert first["key"].startswith("S01") and (first["denominator"], first["value"]) == ("6", "0")
    assert second["key"].startswith("S02") and second["value"] is None and second["gaps"]
    assert client.get(PATH + route, params=query, headers=auth("marketing")).status_code == 403
    rows = read(client, route, "sales-supervisor", **query, group=first["key"])["records"]
    assert len(rows) == 6 and all(row["sources"][0]["resource"] == "source_generation" for row in rows)
    assert read(client, route, "sales-supervisor", **live_period())["records"] == []


def test_audit_pack_must_be_sealed_and_assigned():
    from qa.test_ux_v4_audit import plan_body, post, source_event
    from tests.modules.audit.test_ux5_population_lock import synthetic_control_population

    class ExtraAuditors(SyntheticAuthenticator):
        lead = PERSONAS_BY_KEY["internal-auditor"].principal()
        _principals = {**SyntheticAuthenticator._principals,
                       "Bearer synthetic-unassigned": replace(lead, actor_id=uuid4()),
                       "Bearer synthetic-foreign": replace(lead, tenant_id=uuid4())}

    client = TestClient(create_app(PlatformRuntime.bootstrap(authenticator=ExtraAuditors())))
    source = source_event(client)
    draft = plan_body(client, source)
    with synthetic_control_population(client, draft, source) as chosen:
        plan = post(client, "/plans", draft).json()
        path = "/plans/" + plan["id"]
        assert post(client, path + "/approval", {"note": "核對合成範圍"}, "audit-reviewer", version=1).status_code == 200
        assert post(client, path + "/samples", {"source_event_id": chosen["id"], "selection_reason": "合成選樣",
                                                "collection_minutes": 32}, version=2).status_code == 201
        route = "/metrics/audit_evidence_time/records"
        pending = read(client, route, "internal-auditor", **live_period())
        assert pending["records"][0]["state"] == "pending"
        assert post(client, path + "/evidence-pack", {"note": "已封存合成證據"}, version=3).status_code == 200
    row, = read(client, route, "audit-reviewer", **live_period())["records"]
    assert row["id"] == plan["id"] and row["denominator"] == "1"
    assert [ref["resource"] for ref in row["sources"]] == ["audit_plan", "evidence_pack"]
    assert read(client, route, "internal-auditor", **live_period(), as_of=pending["period"]["as_of"])["records"] == pending["records"]
    assert client.get(PATH + route, headers=auth("audit-finance-owner")).status_code == 403
    for outsider in ("unassigned", "foreign"):
        denied = client.get(PATH + route, params=live_period(), headers={"Authorization": "Bearer synthetic-" + outsider})
        assert denied.status_code == 200 and denied.json()["total"] == 0 and plan["id"] not in denied.text


def test_unknown_repeated_lookup_counts_one_episode(monkeypatch):
    from qa.test_ux_v4_recovery import _dispatch_timeout, act, get

    runtime = PlatformRuntime.bootstrap()
    client = TestClient(create_app(runtime))
    world = existing_world(runtime)
    message, adapter, sends, _ = _dispatch_timeout(world, monkeypatch)
    operator = "delivery-operator"
    first = act(client, "delivery", get(client, "delivery", message.id, operator), operator)
    assert first.json()["state"] == "unknown"
    route = "/metrics/unknown_resolution_time/records"
    pending = read(client, route, operator, **live_period())
    assert pending["total"] == 1 and pending["records"][0]["state"] == "pending"
    adapter.seed_accepted(message.provider_idempotency_key, "kpi-original")
    assert act(client, "delivery", first, operator).json()["state"] == "succeeded"
    result, = read(client, route, operator, **live_period())["records"]
    assert result["denominator"] == "1" and result["sources"][-1]["resource"] == "reconciled_attempt"
    assert read(client, route, operator, **live_period(), as_of=pending["period"]["as_of"])["records"] == pending["records"]
    assert client.get(PATH + route, headers=auth("platform-admin")).status_code == 403
    assert sends == [message.provider_idempotency_key]


@pytest.mark.parametrize("hour, minute, second", [(15, 59, 59), (16, 0, 0)], ids=["155959Z", "160000Z"])
def test_module_three_chain_postings_reconcile_to_one_cost_statement(hour, minute, second):
    """M02 events and cost documents are synthetic. M14 consumes, bills, receives and posts."""
    from longhao_platform.synthetic_seed import TAX_CODE, TAX_MAPPING_VERSION
    from modules.finance_control.domain import canonical_hash
    from modules.subscriptions.service import PLANS

    runtime = PlatformRuntime.bootstrap()
    client = TestClient(create_app(runtime))
    world = existing_world(runtime)
    # Both sides of Taipei midnight must precede the real posting clock.
    yesterday = utc_now() - timedelta(days=1)
    s = Seeder(client, world, now=yesterday.replace(hour=hour, minute=minute, second=second, microsecond=0))
    finance = world.modules["M14"]
    s.service("M14", "tax_mappings").approve(world.tenant_id, TAX_CODE, TAX_MAPPING_VERSION)
    # Cover M14's UTC start date and the full effective Taipei day for analytics.
    service_start = s.now.date().isoformat()
    service_end = (s.now.astimezone(TAIPEI).date() + timedelta(days=1)).isoformat()

    def project(name, aggregate, payload):
        path = Path(__file__).parents[1] / "events" / "examples" / (name + ".v1.json")
        envelope = json.loads(path.read_text())
        envelope.update(tenant_id=world.tenant_id, event_id=str(uuid4()), aggregate_id=aggregate,
                        correlation_id=str(uuid4()), idempotency_key=str(uuid4()), occurred_at=iso(s.now),
                        emitted_at=iso(s.now), payload=payload, payload_sha256=canonical_hash(payload))
        assert finance.consumer.consume(envelope).status == "applied"

    services = []
    cutoff = iso(utc_now())
    for plan, untaxed, tax in (("model_signal", "1142.86", "57.14"), ("standard_member", "34285.71", "1714.29"),
                               ("dedicated_member", "68571.43", "3428.57")):
        customer, contract, application, service = [str(uuid4()) for _ in range(4)]
        services.append(service)
        project("application.company_decided", application, {
            "application_id": application, "acceptance_id": str(uuid4()), "decision": "accept", "contract_id": contract})
        project("contract.effective", contract, {
            "contract_id": contract, "customer_id": customer, "effective_at": iso(s.now), "service_starts_at": iso(s.now),
            "service_ends_at": iso(s.now + timedelta(days=30))})
        terms = PLANS[plan].selection()
        invoice = s.call("finance-operator", "POST", "/finance/invoices", {
            "customer_id": customer, "contract_id": contract, "invoice_date": service_start, "due_date": service_end,
            "invoice_type": "service", "lines": [{
                "contract_service_id": service, "service_code": terms["service_code"], "quantity": 1,
                "service_period_start": service_start, "service_period_end": service_end,
                "untaxed_service_amount": {"amount": untaxed, "currency": "TWD"},
                "tax_amount": {"amount": tax, "currency": "TWD"}, "tax_code": TAX_CODE,
                "tax_mapping_version": TAX_MAPPING_VERSION}]}).body
        intent = s.call("finance-operator", "POST", "/finance/payment-intents", {
            "application_id": application, "invoice_id": invoice["id"], "amount": terms["quoted_price"],
            "method": "card", "return_route": "application_progress"}).body
        s.call("payment-adapter", "POST", "/webhooks/payments", {
            "event_id": str(uuid4()), "provider_transaction_ref": "synthetic-" + intent["id"],
            "payment_intent_id": intent["id"], "status": "paid", "amount": terms["quoted_price"],
            "provider_occurred_at": iso(s.now), "evidence_asset_id": s.asset("合成入款 " + service).asset_id,
        }, headers=s.webhook_headers("payment-provider-01"))

    run = s.call("finance-operator", "POST", "/finance/revenue-runs", {
        "period_start": service_start, "period_end": service_end, "recognition_policy_version": "service_period_straight_line_v1",
        "cutoff_at": iso(utc_now()), "dry_run": False})
    s.call("finance-checker", "POST", f"/finance/revenue-runs/{run.body['id']}/approval", {
        "decision": "approve", "calculation_manifest_sha256": run.body["calculation_manifest_sha256"],
        "reason_code": "schedule_reconciled", "review_evidence_id": s.asset("合成三鏈收入核對").asset_id,
    }, etag=run.etag)
    query = live_period()
    prior = read(client, "/service-economics", "finance-operator", **query, as_of=cutoff)
    assert not prior["entries"] and prior["consolidated"]["collected"] is None
    before = read(client, "/service-economics", "finance-operator", **query)
    assert before["consolidated"]["recognized"] == "104000" and before["contribution"] is None
    assert [row["flows"]["collected"] for row in before["chains"]] == ["1200", "36000", "72000"]

    from modules.analytics.cost_statement_port import SyntheticWorldCostStatementPort
    from modules.analytics.domain import CHAINS, CostInput, CostStatement, Evidence
    from modules.analytics.module_facts import ModuleFacts
    from modules.analytics.service import AnalyticsService

    weights = tuple((chain, 1) for chain in CHAINS)
    costs = tuple(CostInput(kind, s.now, kind, Decimal(amount), "TWD", weights,
                            Evidence("synthetic_cost_provider", "cost_document", kind, s.now, "v1"))
                  for kind, amount in (("shared_research", "300.01"), ("ai", "150"), ("data", "90"),
                                       ("labor", "300"), ("fulfilment", "60")))
    statement = CostStatement(world.tenant_id, date.fromisoformat(query["period_start"]),
                              date.fromisoformat(query["period_end"]), utc_now(), "synthetic-v1",
                              frozenset(services), (*costs, replace(costs[0], id="study-replay")))
    finance.services["analytics_cost_statement"] = statement
    # http.py's host wiring injects no CostStatementPort yet -- a documented,
    # deferred gap (see cost_statement_port.py). Exercise the explicit
    # injection contract this card requires directly: a fresh ModuleFacts
    # per read, matching the live, read-each-time wiring the HTTP route
    # would have if a provider were wired, rather than reusing one instance
    # whose per-snapshot cache would mask the later mutations below.
    finance_principal = PERSONAS_BY_KEY["finance-operator"].principal()

    def live(mode=query["mode"]):
        facts = ModuleFacts(lambda: existing_world(runtime), runtime.store,
                            cost_statement_source=SyntheticWorldCostStatementPort(lambda: existing_world(runtime)))
        return AnalyticsService(facts, None, clock=utc_now)

    def economics(as_of=None):
        return live().economics(finance_principal, query["period_start"], query["period_end"], query["mode"], as_of)

    result = economics()
    assert result["state"] == "complete", result["gaps"]
    assert result["consolidated"]["collected"] == "109200"
    assert result["total_cost"] == "900.01" and result["contribution"] == "103099.99"
    assert [row["contribution"] for row in result["chains"]] == ["842.85", "33985.71", "68271.43"]
    assert len(result["allocations"]) == 5 and all(row["source"]["module"] == "M14" for row in result["entries"])
    units = index(live().view(finance_principal, query["period_start"], query["period_end"],
                              query["mode"], None))["service_cost_per_customer"]
    assert {row["key"]: row["value"] for row in units["groups"]} == dict(zip(CHAINS, ("300.01", "300", "300")))
    assert economics(before["period"]["as_of"])["contribution"] is None
    for invalid in (replace(statement, tenant=str(uuid4())), replace(statement, active_service_ids=frozenset(services[:2])),
                    replace(statement, end=statement.end + timedelta(days=1))):
        finance.services["analytics_cost_statement"] = invalid
        assert economics()["contribution"] is None



def test_matching_receipt_and_cutoff(subscription_platform):
    from qa.test_ux_v4_subscriptions import check_and_accept, model_checkout, pay

    s, _, _, active = subscription_platform
    initial = model_checkout(subscription_platform, ["model-a", "model-b"])
    reviewer = "suitability-reviewer"
    before = read(s.client, "/metrics", reviewer, **live_period())
    assert index(before)["eligible_match_rate"]["value"] == "1"
    route = "/metrics/recommendation_acceptance_rate/records"
    assert s.client.get(PATH + route, headers=auth("research-supervisor")).status_code == 403
    contract = check_and_accept(s, active["customer_id"], initial)
    s.world.tick()
    pay(s, active["customer_id"], contract, initial["application_id"], "2400.00")
    rows = read(s.client, route, reviewer, **live_period())["records"]
    assert sum(int(row["numerator"]) for row in rows) == 2
    assert all(row["sources"][-1]["resource"] == "subscription_receipt" for row in rows if row["numerator"] == "1")
    old = read(s.client, route, reviewer, **live_period(), as_of=before["period"]["as_of"])["records"]
    assert old and all(row["numerator"] == "0" for row in old)



def test_decision_kpis_require_signed_publication(research_platform):
    from qa.test_ux_v4_research import test_research_scope_rebuilds_a_formal_signed_and_auto_published_bundle

    client, _ = research_platform
    role = "research-supervisor"
    before = read(client, "/metrics", role, **live_period())
    assert index(before)["signal_processing_time"]["pending"] >= 1
    assert index(before)["research_basis_completeness"]["value"] is None
    test_research_scope_rebuilds_a_formal_signed_and_auto_published_bundle(research_platform)
    after = index(read(client, "/metrics", role, **live_period()))
    assert after["signal_processing_time"]["denominator"] == "1"
    assert after["research_basis_completeness"]["value"] == "1"
    path = "/metrics/research_basis_completeness/records"
    row, = read(client, path, role, **live_period())["records"]
    assert [ref["module"] for ref in row["sources"]] == ["M05", "M07", "M08"]
    assert not read(client, path, role, **live_period(), as_of=before["period"]["as_of"])["records"]


def test_fulfillment_is_evidence_without_inventing_labor_rate(fulfillment_scenario, fulfillment_schemas):
    from qa.test_ux_v4_service import test_qualified_analyst_and_published_standard_member_fulfillment

    test_qualified_analyst_and_published_standard_member_fulfillment(fulfillment_scenario, fulfillment_schemas)
    s, _ = fulfillment_scenario
    path = "/metrics/service_cost_per_customer/records"
    data = read(s.client, path, "service-supervisor", **live_period())
    assert data["gaps"]
    logged, = [row for row in data["records"] if row["sources"][0]["resource"] == "service_fulfillment"]
    assert logged["state"] == "diagnostic" and logged["denominator"] == "0"
    assert read(s.client, path, "finance-checker", **live_period())["records"] == []


def test_renewal_requires_expiry_and_not_just_assignment(crm_scenario, monkeypatch):
    from qa.test_ux_v4_crm import test_standard_upgrade_renewal_and_annual_review_apply_separate_source_rules
    from modules.analytics.service import AnalyticsService
    from modules.analytics.module_facts import ModuleFacts

    test_standard_upgrade_renewal_and_annual_review_apply_separate_source_rules(crm_scenario, monkeypatch)
    runtime, _, s, _ = crm_scenario
    entitlement, = s.world.modules["M02"].repository.snapshot().entitlements.values()
    expires = entitlement.valid_until
    day = expires.astimezone(TAIPEI).date()
    facts = ModuleFacts(lambda: existing_world(runtime), runtime.store)
    def view(at):
        return index(AnalyticsService(facts, facts, clock=lambda: at).view(
            PERSONAS_BY_KEY["sales-supervisor"].principal(), day.isoformat(), (day + timedelta(days=1)).isoformat(),
            "module_data"))["renewal_rate"]

    assert view(expires - timedelta(minutes=1))["state"] == "unavailable"
    group, = view(expires + timedelta(minutes=1))["groups"]
    assert (group["value"], group["denominator"]) == ("0", "1")


@pytest.mark.parametrize("kind,actor,other", [
    ("signature", "analyst-reviewer", "finance-operator"),
    ("refund", "finance-operator", "analyst-reviewer"),
])
def test_recovery_callback_is_required_for_unknown_duration(recovery_platform, monkeypatch, kind, actor, other):
    from qa import test_ux_v4_recovery as recovery

    scenario = (recovery.test_unknown_signature_looks_up_single_authorized_original_and_waits_for_verified_callback
                if kind == "signature" else recovery.test_refund_timeout_queries_same_key_without_resubmitting_and_accounts_once)
    scenario(recovery_platform, monkeypatch)
    client, _ = recovery_platform
    path = "/metrics/unknown_resolution_time/records"
    row, = read(client, path, actor, **live_period())["records"]
    assert row["denominator"] == "1" and row["sources"][-1]["resource"] == kind + "_callback"
    past = read(client, path, actor, **live_period(), as_of=row["sources"][0]["at"])
    assert past["records"][0]["state"] == "pending" and past["records"][0]["denominator"] == "0"
    assert read(client, path, other, **live_period())["records"] == []
