"""Manual-only additions to #97's already seeded synthetic Workbench."""
from datetime import timedelta
from decimal import Decimal
import json
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from longhao_platform.synthetic_seed import Seeder, TAX_CODE, TAX_MAPPING_VERSION, iso
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import utc_now
from modules.analytics.domain import CHAINS, CostInput, CostStatement, Evidence
from modules.finance_control.domain import canonical_hash
from modules.subscriptions.service import PLANS
from qa.test_ux_v4_decision import action, sample_case
from qa.test_ux_v4_research import publish_decision

from inspect_receipt import require


def pending_signature(s):
    """Stop the pinned QA flow immediately before the fake provider callback."""
    client = s.client
    taken = action(client, sample_case(client, "member"), "take")
    received = action(client, taken, "supplement")
    assigned = action(client, received, "assign_research", actor="research-supervisor",
                      analyst_id=s.actor("analyst"))
    require(assigned.status_code == 200, "member assignment failed")
    decision = assigned.json()
    post = client.post

    class Deferred(Exception):
        pass

    def defer(url, **kwargs):
        if url == "/api/v1/webhooks/analyst-signatures":
            raise Deferred(kwargs["json"])
        return post(url, **kwargs)

    with patch.object(client, "post", defer):
        try:
            publish_decision(client, s.world, decision, "SYNTHETIC_RESEARCH")
        except Deferred as stopped:
            body = stopped.args[0]
        else:
            raise ValueError("missing deferred signature")

    uid, ref = body["signature_request_id"], body["provider_session_ref"]
    provider = s.service("M07", "signature_provider")
    require(provider.is_fake, "synthetic signatures required")
    lookup = provider.lookup
    # Establish an actual unknown and its timeline through the recovery command.
    route = "/operations/recovery/" + uid
    current = s.call("compliance-reviewer", "GET", route + "?kind=signature")
    with patch.object(provider, "lookup", side_effect=TimeoutError) as timeout:
        unknown = s.call("compliance-reviewer", "POST", route + "/actions?kind=signature",
                         {"action": "query_original"}, etag=current.etag)
        timeout.assert_called_once_with(ref)
        require(unknown.body["state"] == "unknown", "signature not unknown")

    # Same synthetic grant source as test_member_research_grant_revoked_during_lookup.
    # Never replace the recovery handler, its authorization checks or HTTP response.
    grants = client.app.state.runtime.decision_inbox.intake._member_research_grants
    pair = s.world.tenant_id, decision["event"]["portfolio"]["portfolio_ref"]
    grant = s.actor("compliance-reviewer")
    require(grant in grants[pair], "missing synthetic compliance grant")

    def revoke_during_lookup(reference):
        result = lookup(reference)
        if reference == ref:
            grants[pair] = grants[pair] - {grant}
        return result

    provider.lookup = revoke_during_lookup
    return {"signature": uid, "version": body["report_version_id"]}


def midnight(s):
    """Split #97's three chains across Taipei midnight, away from Workbench payments."""
    world = s.world
    finance = world.modules["M14"]
    before = (utc_now() - timedelta(days=3)).replace(hour=15, minute=59, second=59, microsecond=0)
    after = before + timedelta(seconds=1)
    start = before.date()
    second = after.astimezone(ZoneInfo("Asia/Taipei")).date()
    end = second + timedelta(days=1)
    service_start, service_end = start.isoformat(), end.isoformat()
    payments = []

    def project(name, aggregate, payload):
        path = Path.cwd() / "events" / "examples" / (name + ".v1.json")
        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope.update(tenant_id=world.tenant_id, event_id=str(uuid4()), aggregate_id=aggregate,
                        correlation_id=str(uuid4()), idempotency_key=str(uuid4()), occurred_at=iso(s.now),
                        emitted_at=iso(s.now), payload=payload, payload_sha256=canonical_hash(payload))
        require(finance.consumer.consume(envelope).status == "applied", "M02 projection failed")

    services = []
    for plan, untaxed, tax in (("model_signal", "1142.86", "57.14"), ("standard_member", "34285.71", "1714.29"),
                               ("dedicated_member", "68571.43", "3428.57")):
        s = Seeder(s.client, world, now=before if plan == "model_signal" else after)
        customer, contract, application, service = [str(uuid4()) for _ in range(4)]
        services.append(service)
        project("application.company_decided", application, {
            "application_id": application, "acceptance_id": str(uuid4()), "decision": "accept", "contract_id": contract})
        project("contract.effective", contract, {
            "contract_id": contract, "customer_id": customer, "effective_at": iso(s.now), "service_starts_at": iso(s.now),
            "service_ends_at": iso(s.now + timedelta(days=30))})
        # Same effective instant for standard and dedicated. Only the latter
        # starts its schedule on the new Taipei date, still tomorrow in UTC.
        schedule = second.isoformat() if plan == "dedicated_member" else service_start
        terms = PLANS[plan].selection()
        invoice = s.call("finance-operator", "POST", "/finance/invoices", {
            "customer_id": customer, "contract_id": contract, "invoice_date": service_start, "due_date": service_end,
            "invoice_type": "service", "lines": [{
                "contract_service_id": service, "service_code": terms["service_code"], "quantity": 1,
                "service_period_start": schedule, "service_period_end": service_end,
                "untaxed_service_amount": {"amount": untaxed, "currency": "TWD"},
                "tax_amount": {"amount": tax, "currency": "TWD"}, "tax_code": TAX_CODE,
                "tax_mapping_version": TAX_MAPPING_VERSION}]}).body
        intent = s.call("finance-operator", "POST", "/finance/payment-intents", {
            "application_id": application, "invoice_id": invoice["id"], "amount": terms["quoted_price"],
            "method": "card", "return_route": "application_progress"}).body
        receipt = s.call("payment-adapter", "POST", "/webhooks/payments", {
            "event_id": str(uuid4()), "provider_transaction_ref": "synthetic-" + intent["id"],
            "payment_intent_id": intent["id"], "status": "paid", "amount": terms["quoted_price"],
            "provider_occurred_at": iso(s.now), "evidence_asset_id": s.asset("合成入款 " + service).asset_id,
        }, headers=s.webhook_headers("payment-provider-01"))

        require(receipt.body["status"] == "accepted", "payment not accepted")
        payments.append({"at": iso(s.now), "id": intent["id"]})

    def calculate(cutoff, dry):
        return s.call("finance-operator", "POST", "/finance/revenue-runs", {
            "period_start": service_start, "period_end": service_end,
            "recognition_policy_version": "service_period_straight_line_v1",
            "cutoff_at": iso(cutoff), "dry_run": dry})

    runs = []
    for cutoff in (before, after, after + timedelta(hours=8)):
        trial = calculate(cutoff, True).body
        runs.append({"cutoff": iso(cutoff), "id": trial["id"], "count": trial["entry_count"],
                     "total": trial["recognized_untaxed_total"]["amount"]})
    run = calculate(utc_now(), False)
    s.call("finance-checker", "POST", f"/finance/revenue-runs/{run.body['id']}/approval", {
        "decision": "approve", "calculation_manifest_sha256": run.body["calculation_manifest_sha256"],
        "reason_code": "schedule_reconciled", "review_evidence_id": s.asset("合成三鏈收入核對").asset_id,
    }, etag=run.etag)

    weights = tuple((chain, 1) for chain in CHAINS)
    costs = tuple(CostInput(kind, after, kind, Decimal(amount), "TWD", weights,
                            Evidence("synthetic_cost_provider", "cost_document", kind, after, "v1"))
                  for kind, amount in (("shared_research", "300.01"), ("ai", "150"), ("data", "90"),
                                       ("labor", "300"), ("fulfilment", "60")))
    finance.services["analytics_cost_statement"] = CostStatement(
        world.tenant_id, start, end, utc_now(), "synthetic-v1", frozenset(services), costs)
    return {"dates": [service_start, second.isoformat(), service_end],
            "payments": payments, "trials": runs, "approved": run.body["id"]}


def prepare(app, records=None):
    runtime = app.state.runtime
    require(runtime.config.environment == "test" and runtime.config.synthetic_providers, "test only")
    with TestClient(app) as client:
        s = Seeder(client, existing_world(runtime))
        data = {"X6": pending_signature(s), "midnight": midnight(s)}
        if records is not None:
            from manual_scenarios import extend
            extend(s, records)
        return data
