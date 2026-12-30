"""UC-11/12/13 through the composed FastAPI app and synthetic upstream ports."""
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import (
    Seeder, iso, onboard_customer, seed_app, seed_configuration,
)
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Principal
from modules.crm.synthetic_sources import OFFERS, WINDOWS, SyntheticSourceInputs, synthetic_id
from modules.customer_identity_application.ports import VerifiedIdentity


@pytest.fixture
def crm():
    runtime = PlatformRuntime.bootstrap()
    app = create_app(runtime)
    world = existing_world(runtime)
    return runtime, app, Seeder(TestClient(app), world), world.service("M10", "service")


def call(s, actor, method, path, body=None, etag=None, expect=(200, 201), key=None):
    return s.call(actor, method, path, body, etag=etag, expect=expect,
                  headers={"Idempotency-Key": key} if key else None)


def generate(s, source, actor="sales-supervisor", key=None):
    path = f"/crm/sources/{source}"
    data = call(s, actor, "GET", path).body
    rule = next(row for row in data["rules"] if row["number"] == data["active_rule"])
    return call(s, actor, "POST", path + "/generations", {"number": rule["number"]},
                f'"{rule["revision"]}"', key=key)


def case_path(row):
    return f"/crm/opportunities/{row['opportunity_id']}/source-case"


def actor_for(s, row):
    owner = call(s, "sales-supervisor", "GET", case_path(row)).body["opportunity"]["owner_id"]
    return "sales" if owner == s.actor("sales") else "sales-2"


def submit_sample(s, source, trial, actor="sales-supervisor"):
    """The maker checks the trial's candidates by hand and sends the version to review."""
    rows = [{"signal_id": row["signal_id"], "finding": "valid"} for row in trial.body["simulation"]["candidates"]]
    return call(s, actor, "POST", f"/crm/sources/{source}/rules", {
        "action": "submit", "number": trial.body["number"], "note": "合成逐筆人工核對", "sample": rows}, trial.etag)


def confirm_need(s, seller, path, etag):
    """The customer answered a call and said what they need."""
    return call(s, seller, "POST", path, {
        "action": "record_outcome", "outcome": "interested", "need_summary": "合成客戶希望每月說明研究",
        "contacted_at": iso(datetime.now(timezone.utc)), "channel": "phone", "next_step": "送需求評估"}, etag)


def reassess(s, member, *service_codes):
    """The suitability reviewer assesses the member for these services on the member's own application.

    M02 rechecks the member's rights on the new result. That records a new check and changes nothing the member has.
    """
    def rights():
        rows = call(s, "contract-operator", "GET", f"/customers/{member['customer_id']}/entitlements").body["items"]
        return [{key: value for key, value in row.items() if key not in {"version", "updated_at", "last_decision_id"}} for row in rows]

    before = rights()
    path = f"/applications/{member['application_id']}/suitability-assessments"
    body = {"kyc_submission_id": member["kyc_submission_id"], "questionnaire_version": "m03-suitability-questionnaire-v1",
            "rule_version": "m03-suitability-rule-v1", "service_codes": list(service_codes), "decision": "suitable",
            "answers": [{"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["medium"]},
                        {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"}],
            "conditions": [], "reason_code": "rule_pass", "next_review_due_at": iso(datetime.now(timezone.utc) + timedelta(days=180))}
    # M03 keeps its own application version and names it when another one is sent.
    stale = call(s, "suitability-reviewer", "POST", path, body, '"99"', expect=(412,))
    result = call(s, "suitability-reviewer", "POST", path, body, f'"{stale.body["current_version"]}"', expect=(201,))
    assert rights() == before
    return result


def test_source_scopes_consent_and_duplicate_fair_assignment(crm):
    runtime, _app, s, m10 = crm
    source = "/crm/sources/S01"
    assert s.client.get(f"/api/v1{source}").status_code == 401
    for persona in ("service-agent", "aml-officer", "platform-admin", "member-a"):
        call(s, persona, "GET", source, expect=(403,))
    call(s, "sales", "POST", source + "/generations", {"number": 1}, '"1"', expect=(403,))
    call(s, "sales-supervisor", "POST", source + "/generations", {"number": 1}, expect=(428,))
    preview = call(s, "sales-supervisor", "GET", source).body
    assert preview["policy_state"] == "TBD" and preview["configuration"] == "synthetic"
    assert len(preview["preview"]) == 6 and not preview["decisions"]
    assert m10.repository.snapshot().opportunities == {}

    run = generate(s, "S01", key="ux4-batch-1")
    replay = generate(s, "S01", key="ux4-batch-1")
    assert replay.body == run.body and replay.etag == run.etag == '"1"'
    assert generate(s, "S01").body["decisions"] == []
    decisions = run.body["decisions"]
    assignments = Counter(actor_for(s, row) for row in decisions)
    assert assignments == {"sales": 3, "sales-2": 3}
    for persona in assignments:
        own = call(s, persona, "GET", source).body
        assert own["preview"] == [] and own["allowed_actions"] == []
        assert len(own["decisions"]) == 3

    s02 = generate(s, "S02").body["decisions"]
    assert Counter(row["reason"] for row in s02) == {
        "assigned": 1, "duplicate_open_opportunity": 1, "contact_consent_required": 1,
    }
    s07 = generate(s, "S07").body["decisions"]
    assert Counter(row["reason"] for row in s07) == {"assigned": 2, "source_condition_missing": 1}
    denied_owner = "sales-2" if actor_for(s, decisions[0]) == "sales" else "sales"
    call(s, denied_owner, "GET", case_path(decisions[0]), expect=(403,))
    call(s, denied_owner, "POST", case_path(decisions[0]), {"action": "recommend"}, '"1"', expect=(403,))
    other = Principal(uuid4(), uuid4(), "other-tenant@synthetic.invalid", frozenset({"sales_supervisor"}))
    original = runtime.authenticator

    class OtherTenant:
        def authenticate(self, request):
            return other if request.headers.get("authorization") == "Bearer other-synthetic-tenant" else original.authenticate(request)

    runtime.authenticator = OtherTenant()
    assert s.client.get("/api/v1" + case_path(decisions[0]), headers={"Authorization": "Bearer other-synthetic-tenant"}).status_code == 404
    state = m10.repository.snapshot()
    assert not state.conversions
    # UC-11-A step 4: the second source joins the open case, so that case has a second version.
    # Every version is announced exactly once.
    joined, = [row for row in s02 if row["reason"] == "duplicate_open_opportunity"]
    kept, = [row for row in decisions if row["customer_id"] == joined["customer_id"]]
    assert joined["opportunity_id"] is None and joined["linked_opportunity_id"] == kept["opportunity_id"]
    announced = Counter((event.aggregate_id, event.aggregate_version)
                        for event in state.outbox.values() if event.event_type == "crm.opportunity_changed")
    opened = {identifier for _tenant, identifier in state.opportunities}
    assert len(opened) == 9 and announced == Counter([*((identifier, 1) for identifier in opened), (kept["opportunity_id"], 2)])
    assert len([event for event in state.outbox.values() if event.event_type == "crm.source_generation_recorded"]) == 4
    assert any(row.action == "m10.generate_crm_source" and row.result == "succeeded" for row in state.audit_events)


def test_public_api_restart_preserves_source_history_and_rejects_duplicate_replay(tmp_path, monkeypatch):
    """R1 recovery regression: a new app runtime must reload M10 source facts.

    This intentionally crosses the actual FastAPI composition boundary twice;
    it does not copy a ``StoreState`` into a fresh repository.  The only
    shared recovery dependency is the opt-in synthetic durable M10 adapter,
    which stands in for the owned PostgreSQL projection proposal.
    """
    state_path = tmp_path / "m10-source-recovery.sqlite3"
    monkeypatch.setenv("LONGHAO_M10_STATE_PATH", str(state_path))
    frozen_now = datetime(2030, 1, 15, tzinfo=timezone.utc)

    runtime_one = PlatformRuntime.bootstrap()
    app_one = create_app(runtime_one)
    world_one = existing_world(runtime_one)
    first = Seeder(TestClient(app_one), world_one)
    service_one = world_one.service("M10", "service")
    service_one.source_inputs = SyntheticSourceInputs(world_one, frozen_now)
    service_one._clock = lambda: frozen_now

    source = "/crm/sources/S01"
    first_batch = generate(first, "S01", key="ux4-recovery-first-run")
    assert len(first_batch.body["decisions"]) == 6
    rule_one = call(first, "sales-supervisor", "GET", source).body["rules"][0]
    draft = call(first, "sales-supervisor", "POST", source + "/rules", {
        "action": "draft", "number": 2,
        "settings": {"maturity_days": 7, "minimum_sample": 3, "minimum_signals": 1, **WINDOWS},
        "effective_from": iso(frozen_now + timedelta(days=1)),
    }, f'"{rule_one["revision"]}"')
    simulated = call(first, "sales-supervisor", "POST", source + "/rules", {"action": "simulate", "number": 2}, draft.etag)
    approved = call(first, "sales-supervisor-2", "POST", source + "/rules", {"action": "approve", "number": 2},
                    submit_sample(first, "S01", simulated).etag)
    assert approved.body["status"] == "approved"

    recovered_at = frozen_now + timedelta(days=10)
    service_one._clock = lambda: recovered_at
    source_before = call(first, "sales-supervisor", "GET", source).body
    cohorts_before = call(first, "sales-supervisor", "GET", source + "/cohorts").body
    opportunity_count = len(service_one.repository.snapshot().opportunities)
    assert source_before["active_rule"] == 2
    assert len(source_before["decisions"]) == 6

    # A process/runtime restart creates entirely new module services and a
    # fresh SyntheticWorld.  It may only read the stored M10 source facts.
    runtime_two = PlatformRuntime.bootstrap()
    app_two = create_app(runtime_two)
    world_two = existing_world(runtime_two)
    second = Seeder(TestClient(app_two), world_two)
    service_two = world_two.service("M10", "service")
    # Replay the same upstream events, including their original timestamps.
    service_two.source_inputs = SyntheticSourceInputs(world_two, frozen_now)
    service_two._clock = lambda: recovered_at

    source_after = call(second, "sales-supervisor", "GET", source).body
    cohorts_after = call(second, "sales-supervisor", "GET", source + "/cohorts").body
    assert source_after["rules"] == source_before["rules"]
    assert source_after["decisions"] == source_before["decisions"]
    assert cohorts_after == cohorts_before
    replay = generate(second, "S01", key="ux4-recovery-replay")
    assert replay.body == {"decisions": []}
    recovered_state = service_two.repository.snapshot()
    assert len(recovered_state.opportunities) == opportunity_count
    assert len(recovered_state.source_signal_receipts) == 6
    assert {event.event_type for event in recovered_state.outbox.values()} >= {
        "crm.source_rule_changed", "crm.source_generation_recorded",
    }


@pytest.mark.parametrize(("now", "expected_cohorts"), [
    # Two days later the second batch is assigned at 23:59 or 00:00 in Taipei.
    pytest.param(
        datetime(2026, 12, 29, 15, 59, tzinfo=timezone.utc),
        [(1, "2026-12", 7, 0), (2, "2026-12", 1, None)],
        id="same-month",
    ),
    pytest.param(
        datetime(2026, 12, 29, 16, 0, tzinfo=timezone.utc),
        [(1, "2026-12", 6, 0), (1, "2027-01", 1, None), (2, "2027-01", 1, None)],
        id="taipei-new-year",
    ),
])
def test_rule_simulation_independent_approval_and_historic_cohorts(crm, now, expected_cohorts):
    _runtime, _app, s, m10 = crm
    m10.source_inputs = SyntheticSourceInputs(s.world, now)
    m10._clock = lambda: now
    first = generate(s, "S01").body["decisions"][0]
    source = "/crm/sources/S01"
    rules = source + "/rules"
    first_kpi, = call(s, "sales-supervisor", "GET", source + "/cohorts").body["cohorts"]
    assert (first_kpi["rule_number"], first_kpi["month"]) == (1, "2026-12")
    assert first_kpi["assigned"] == 6 and first_kpi["immature"] == 6
    assert first_kpi["denominator"] == 0 and first_kpi["success_rate"] is None
    settings = {"maturity_days": 10, "minimum_signals": 2, "minimum_sample": 2, **WINDOWS}
    draft = call(s, "sales-supervisor", "POST", rules,
                 {"action": "draft", "number": 2, "settings": settings, "effective_from": iso(now + timedelta(days=1))}, '"1"')
    no_sim = call(s, "sales-supervisor-2", "POST", rules, {"action": "approve", "number": 2}, draft.etag, expect=(409,))
    assert no_sim.body["code"] == "simulation_required"
    simulation = call(s, "sales-supervisor", "POST", rules, {"action": "simulate", "number": 2}, draft.etag)
    assert simulation.body["simulation"]["sample"] == 6
    assert simulation.body["simulation"]["draft"] == [{"reason": "threshold_not_met", "count": 6}]
    same_maker = call(s, "sales-supervisor", "POST", rules, {"action": "approve", "number": 2}, simulation.etag, expect=(403,))
    assert same_maker.body["code"] == "maker_checker_violation"
    call(s, "sales-supervisor-2", "POST", rules, {"action": "approve", "number": 2}, draft.etag, expect=(412,))
    unsampled = call(s, "sales-supervisor-2", "POST", rules, {"action": "approve", "number": 2}, simulation.etag, expect=(409,))
    assert unsampled.body["code"] == "sample_review_required"
    submitted = submit_sample(s, "S01", simulation)
    assert submitted.body["status"] == "submitted" and submitted.body["simulation"] == simulation.body["simulation"]
    same_maker = call(s, "sales-supervisor", "POST", rules, {"action": "approve", "number": 2}, submitted.etag, expect=(403,))
    assert same_maker.body["code"] == "maker_checker_violation"
    call(s, "sales-supervisor-2", "POST", rules, {"action": "approve", "number": 2}, simulation.etag, expect=(412,))
    call(s, "sales-supervisor-2", "POST", rules, {"action": "approve", "number": 2}, submitted.etag)
    assert call(s, "sales-supervisor", "GET", source).body["active_rule"] == 1

    old = next(iter(m10.source_inputs.signal_records.values()))
    for name, occurred_at, signals in [
        ("late-old", now + timedelta(hours=1), 1),
        ("excluded-new", now + timedelta(days=1, minutes=1), 1),
        ("accepted-new", now + timedelta(days=1, minutes=2), 2),
    ]:
        identifier = synthetic_id(f"test/{name}")
        m10.source_inputs.signal_records[identifier] = replace(
            old, id=identifier, customer_id=synthetic_id(f"tests/customer/{name}"), occurred_at=occurred_at, signals=signals,
        )
    now += timedelta(days=2)
    call(s, "sales-supervisor", "POST", source + "/generations", {"number": 1}, '"1"', expect=(409,))
    rows = generate(s, "S01").body["decisions"]
    assert [(row["rule_number"], row["reason"]) for row in rows] == [
        (1, "assigned"), (2, "threshold_not_met"), (2, "assigned"),
    ]
    assert call(s, "sales-supervisor", "GET", case_path(first)).body["rule_number"] == 1
    now += timedelta(days=10)
    report = call(s, "sales-supervisor", "GET", source + "/cohorts").body
    # A late signal retains its original rule but belongs to its assignment month.
    assert [(r["rule_number"], r["month"], r["denominator"], r["success_rate"])
            for r in report["cohorts"]] == expected_cohorts
    assert any(r["rule_number"] == 2 and r["exclusion_rate"] == 0.5 for r in report["screening"])
    marketing = call(s, "marketing", "GET", source + "/cohorts").body
    assert len(marketing["cohorts"]) == len(expected_cohorts)
    assert all(r["opportunity_ids"] == r["salespeople"] == [] for r in marketing["cohorts"])
    call(s, "marketing", "GET", source, expect=(403,))


def test_failed_upgrade_preserves_original_contract_and_entitlement(crm):
    runtime, app, s, m10 = crm
    summary = seed_app(app, runtime)
    assert not summary["failures"]
    original = summary["customers"][0]
    account = original["customer_id"]
    contract_path = f"/contracts/{original['contract_id']}"
    entitlements = f"/customers/{account}/entitlements"
    contract = call(s, "contract-operator", "GET", contract_path).body
    before = call(s, "contract-operator", "GET", entitlements).body["items"]
    assert contract["state"] == "effective" and [row["state"] for row in before] == ["active"]
    decisions = generate(s, "S03").body["decisions"]
    row = next(row for row in decisions if row["customer_id"] == account and row["reason"] == "assigned")
    seller = actor_for(s, row)
    path = case_path(row)
    detail = call(s, seller, "GET", path)
    assert detail.body["original_service_active"] is True
    assert detail.body["offer"]["amount"] == "24000.00"
    call(s, seller, "POST", path, {"action": "recommend", "amount": "1.00"}, detail.etag, expect=(422,))
    # UC-11-B step 4: the offer follows a need the customer confirmed.
    unasked = call(s, seller, "POST", path, {"action": "recommend"}, detail.etag, expect=(409,))
    assert unasked.body["code"] == "need_confirmation_required"
    needed = confirm_need(s, seller, path, detail.etag)
    # UC-11-B step 4 and S11.2: an assessment for the current service does not cover the new one.
    unassessed = call(s, seller, "POST", path, {"action": "recommend"}, needed.etag, expect=(409,))
    assert unassessed.body["code"] == "target_assessment_required"
    reassess(s, original, "RESEARCH_ACCESS", "STANDARD_ADVISORY")
    before = call(s, "contract-operator", "GET", entitlements).body["items"]
    recommended = call(s, seller, "POST", path, {"action": "recommend"}, needed.etag, key="ux4-recommend")
    assert recommended.body["recommended_at"] and recommended.body["commission_recipient_id"] is None
    assert call(s, seller, "POST", path, {"action": "recommend"}, needed.etag, key="ux4-recommend").etag == recommended.etag
    contacted = call(s, seller, "POST", path, {"action": "record_outcome", "outcome": "applying", "next_step": "查付款結果"}, recommended.etag)
    assert contacted.body["outcome"] == "applying" and contacted.body["next_step"] == "查付款結果"
    activity = call(s, seller, "POST", path.removesuffix("/source-case") + "/activities", {
        "activity_type": "meeting", "occurred_at": iso(datetime.now(timezone.utc)),
        "activity_evidence_asset_id": s.asset("Upgrade meeting").asset_id,
        "customer_response_evidence_id": s.asset("Upgrade reply").asset_id, "needs_summary": "合成升級需求",
        "next_action": "確認申辦結果", "next_action_due_at": iso(s.now + timedelta(days=1)), "outcome": "proposal_requested",
    }, contacted.etag)
    # A failed *new* upgrade application and payment are driven through their public contracts.
    offer = OFFERS["standard"]
    evidence = s.asset("synthetic upgrade package")
    new_package = call(s, "contract-operator", "POST", "/contract-packages", {
        "package_code": "SYNTHETIC-STANDARD", "version_label": "ux4-test",
        "effective_from": iso(s.now - timedelta(days=1)), "acceptance_terms_version": "synthetic-ux4",
        "service_codes": [offer.service_code],
        "documents": [{"asset_id": evidence.asset_id, "sha256": evidence.sha256, "media_type": "application/pdf",
                       "classification": "internal", "scan_status": "clean"}],
    })
    package = call(s, "compliance-reviewer", "POST", f"/contract-packages/{new_package.body['id']}/approval",
                   {"decision": "approve", "reason_code": "synthetic_terms_verified"}, new_package.etag)
    application = call(s, "member-a", "POST", "/applications", {
        "customer_id": account, "package_version_id": package.body["id"], "intent": "upgrade",
        "preceding_contract_id": original["contract_id"],
        "service_selections": [{"service_code": offer.service_code, "offer_version": offer.version,
                                "quantity": 1, "billing_interval": offer.billing_interval,
                                "quoted_price": {"amount": offer.amount, "currency": offer.currency},
                                "tax_mapping_version": "tax-2026"}],
    })
    amount = {"amount": offer.amount, "currency": offer.currency}
    intent = call(s, "finance-operator", "POST", "/finance/payment-intents", {
        "application_id": application.body["id"], "amount": amount, "method": "card", "return_route": "application_progress",
    })
    s.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()), "provider_transaction_ref": f"failed-{intent.body['id']}", "payment_intent_id": intent.body["id"],
        "status": "failed", "amount": amount, "provider_occurred_at": iso(datetime.now(timezone.utc)),
        "evidence_asset_id": s.asset("synthetic failed upgrade payment").asset_id,
    }, headers=s.webhook_headers("payment-provider-01"))
    call(s, seller, "POST", path, {"action": "close_failed", "outcome": "application_failed"}, detail.etag, expect=(412,))
    claim_request = {
        "application_id": application.body["id"], "contract_id": original["contract_service_id"],
        "finance_transaction_ref": intent.body["id"], "sales_activity_ids": [activity.body["id"]],
        "conversion_type": "upgrade", "claimed_salesperson_id": s.actor(seller), "reason_code": "synthetic_failed_payment",
    }
    claim_path = path.removesuffix("/source-case") + "/conversion-claims"
    original_line = call(s, seller, "POST", claim_path, claim_request, activity.etag, expect=(409,))
    assert original_line.body["code"] == "conversion_lineage_mismatch"
    claim = call(s, seller, "POST", claim_path, {**claim_request, "contract_id": str(uuid4())}, activity.etag)
    review_path = f"/crm/conversions/{claim.body['id']}/decision"
    review_body = {"reason_code": "synthetic_transaction_check", "approved_salesperson_id": s.actor(seller),
                   "causality_evidence_asset_id": s.asset("Failed transaction verification").asset_id}
    denied = call(s, "sales-supervisor", "POST", review_path, {"decision": "approve", **review_body}, claim.etag, expect=(409,))
    assert denied.body["code"] == "source_conversion_not_effective"
    fresh = call(s, seller, "GET", path)
    assert fresh.body["conversion_progress"] == {"accepted": False, "paid": False, "active": False}
    call(s, seller, "POST", path, {"action": "close_failed", "outcome": "application_failed"}, fresh.etag, expect=(409,))
    call(s, "sales-supervisor", "POST", review_path, {"decision": "reject", **review_body}, claim.etag)
    closed = call(s, seller, "POST", path, {"action": "close_failed", "outcome": "application_failed"}, fresh.etag)
    assert closed.body["opportunity"]["state"] == "lost" and closed.body["original_service_active"] is True
    assert closed.body["facilitator_id"] is closed.body["commission_recipient_id"] is None
    assert call(s, "contract-operator", "GET", contract_path).body == contract
    assert call(s, "contract-operator", "GET", entitlements).body["items"] == before
    conversion = m10.repository.snapshot().conversions[(s.world.tenant_id, claim.body["id"])]
    assert conversion.decision_status == "rejected" and conversion.sales_actor_id is None
    assert not any(stage["stage"] == "churn" and stage["count"] for stage in call(s, "marketing", "GET", "/crm/funnel-metrics").body["items"])


def test_verified_conversion_uses_the_fixed_offer_and_existing_m10_m12_path(crm):
    _runtime, _app, s, m10 = crm
    config = seed_configuration(s)
    member = "member-a"
    display = "合成 CRM 會員"
    proof = s.asset("CRM synthetic identity")
    s.service("M01", "identity_provider").register(proof.asset_id, VerifiedIdentity(
        "legendflow", f"synthetic:{member}", "https://legendflow.example.invalid", "longhao-ops",
        s.now, s.now + timedelta(days=30), "aal2", display, "member-a@example.invalid", None,
    ))
    customer = call(s, "cms-operator", "POST", "/customers", {
        "external_system": "legendflow", "verified_identity_proof_ref": proof.asset_id, "display_name": display,
    }).body["id"]
    signal = next(iter(m10.source_inputs.signal_records.values()))
    m10.source_inputs.signal_records[signal.id] = replace(signal, customer_id=customer)
    decision = next(row for row in generate(s, "S01").body["decisions"] if row["customer_id"] == customer)
    seller = actor_for(s, decision)
    path = case_path(decision)
    opportunity = path.removesuffix("/source-case")
    before = call(s, seller, "GET", path)
    # The lead left contact details only. The need is recorded before anything is offered.
    unasked = call(s, seller, "POST", path, {"action": "recommend"}, before.etag, expect=(409,))
    assert unasked.body["code"] == "need_confirmation_required"
    needed = confirm_need(s, seller, path, before.etag)
    recommended = call(s, seller, "POST", path, {"action": "recommend"}, needed.etag)
    now = datetime.now(timezone.utc)
    activity = call(s, seller, "POST", opportunity + "/activities", {
        "activity_type": "meeting", "occurred_at": iso(now), "activity_evidence_asset_id": s.asset("CRM meeting").asset_id,
        "customer_response_evidence_id": s.asset("CRM reply").asset_id, "needs_summary": "合成研究訂閱需求",
        "next_action": "客戶自行申辦", "next_action_due_at": iso(now + timedelta(days=1)), "outcome": "proposal_requested",
    }, recommended.etag)
    s.now = datetime.now(timezone.utc)
    converted = onboard_customer(s, config, member, display, "0900000001", annual_fee=OFFERS["online"].amount)
    assert converted["customer_id"] == customer
    claim = call(s, seller, "POST", opportunity + "/conversion-claims", {
        "application_id": converted["application_id"], "contract_id": converted["contract_service_id"],
        "finance_transaction_ref": converted["payment_id"], "sales_activity_ids": [activity.body["id"]],
        "conversion_type": "new_subscription", "claimed_salesperson_id": s.actor(seller), "reason_code": "synthetic_converted",
    }, activity.etag)
    review = call(s, "sales-supervisor", "POST", f"/crm/conversions/{claim.body['id']}/decision", {
        "decision": "approve", "reason_code": "verified_fixed_offer", "approved_salesperson_id": s.actor(seller),
        "causality_evidence_asset_id": s.asset("CRM causality").asset_id,
    }, claim.etag)
    assert review.body["state"] == "approved"
    case = call(s, "sales-supervisor", "GET", path).body
    assert case["conversion_progress"] == {"accepted": True, "paid": True, "active": True}
    assert case["facilitator_id"] == s.actor(seller)
    assert case["maintenance_owner_id"] is None and case["commission_recipient_id"] is None
    assert any(row.event_type == "crm.conversion_decided" and row.payload["decision"] == "approved"
               for row in m10.repository.snapshot().outbox.values())
    assigned_at = datetime.fromisoformat(decision["assigned_at"].replace("Z", "+00:00"))
    m10._clock = lambda: assigned_at + timedelta(days=8)
    cohort = call(s, "sales-supervisor", "GET", "/crm/sources/S01/cohorts").body["cohorts"][0]
    assert (cohort["sample"], cohort["successes"], cohort["valid_demand"], cohort["success_rate"]) == (6, 1, 1, 1 / 6)


def test_standard_upgrade_renewal_and_annual_review_apply_separate_source_rules(crm, monkeypatch):
    from longhao_platform import synthetic_seed
    from modules.crm.source_policy import SOURCE_CONDITIONS

    _runtime, _app, s, m10 = crm
    monkeypatch.setattr(synthetic_seed, "SERVICE_CODE", OFFERS["standard"].service_code)
    config = seed_configuration(s)
    original = onboard_customer(s, config, "member-a", "合成標準會員", "0900000002", annual_fee="24000.00")
    assert original["stage"] == "effective"
    customer = original["customer_id"]
    initial = call(s, "contract-operator", "GET", f"/customers/{customer}/entitlements").body["items"][0]
    ends = datetime.fromisoformat(initial["valid_until"].replace("Z", "+00:00"))

    for source, (condition, _, purpose) in SOURCE_CONDITIONS.items():
        active = call(s, "sales-supervisor", "GET", f"/crm/sources/{source}").body["rules"][0]
        assert active["condition"] == condition and active["consent_purpose"] == purpose
        assert active["settings"]["maturity_days"] > 0
    assert not generate(s, "S05").body["decisions"]
    assert not generate(s, "S06").body["decisions"]
    guided = generate(s, "S04").body["decisions"][0]
    assert guided["reason"] == "assigned" and guided["offer"]["code"] == "guided"

    m10._clock = lambda: ends - timedelta(days=40)
    renewal = generate(s, "S05").body["decisions"][0]
    assert renewal["reason"] == "assigned" and renewal["offer"]["code"] == "standard"
    m10._clock = lambda: ends - timedelta(days=20)
    annual = generate(s, "S06").body["decisions"][0]
    stored = m10.repository.snapshot().source_decisions[s.world.tenant_id, annual["signal_id"]]
    assert stored.signal.obligation.contract_service_id == original["contract_service_id"]
    if hasattr(s.service("M13", "service"), "receive_annual_review_due"):
        assert annual["reason"] == "annual_review_received"
        cases = call(s, "service-supervisor", "GET", f"/service-cases?queue=advisory&as_of={iso(m10._clock())}").body["items"]
        assert [case["id"] for case in cases] == [stored.annual_receipt["case_id"]]
    else:
        assert annual["reason"] == "annual_review_pending" and stored.annual_receipt is None
    assert annual["opportunity_id"] is annual["owner_id"] is annual["offer"] is None
    assert not generate(s, "S05").body["decisions"]
    assert annual["consent_evidence_id"] != renewal["consent_evidence_id"]
    seller = actor_for(s, renewal)
    current = call(s, seller, "GET", case_path(renewal))
    assert current.body["current_service"] == "standard"


def test_revoked_consent_blocks_outreach_on_existing_assignment(crm):
    runtime, app, s, _m10 = crm
    original = seed_app(app, runtime)["customers"][0]
    account = original["customer_id"]
    row = next(row for row in generate(s, "S03").body["decisions"] if row["customer_id"] == account)
    seller = actor_for(s, row)
    reassess(s, original, "RESEARCH_ACCESS", "STANDARD_ADVISORY")
    fresh = call(s, seller, "GET", case_path(row))
    assert fresh.body["offer_blockers"] == ["need_confirmation_required"]
    current = confirm_need(s, seller, case_path(row), fresh.etag)
    assert "recommend" in current.body["allowed_actions"]
    customer = call(s, "cms-operator", "GET", f"/customers/{account}")
    proof = s.asset("synthetic opt-out", customer_id=account)
    call(s, "member-a", "POST", f"/customers/{account}/consents", {
        "purpose": "marketing", "document_version": "synthetic-opt-out", "document_sha256": proof.sha256,
        "evidence_asset_id": proof.asset_id, "granted": False,
    }, customer.etag)
    denied = call(s, seller, "POST", case_path(row), {"action": "recommend"}, current.etag, expect=(409,))
    assert denied.body["code"] == "outreach_suppressed"
    refreshed = call(s, seller, "GET", case_path(row))
    assert refreshed.body["allowed_actions"] == ["close_failed"]
