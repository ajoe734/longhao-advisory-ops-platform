"""UC03 TestClient scenarios against synthetic owner projections and composed M03."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import EventCatalog
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import seed_app
from longhao_platform.synthetic_world import existing_world
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION, SERVICE_ACTIVATION
from modules.matching.domain import Listing, Offer
from qa.test_ux_v4_compliance import CompanyAuthorityFixture


MEMBER = "/api/v1/member/portfolio-matching"
METRICS = "/api/v1/portfolio-matching/metrics"
REVIEWER = "suitability-reviewer"
OTHER_TENANT = uuid4()


class TwoTenantAuthenticator(SyntheticAuthenticator):
    def authenticate(self, request):
        headers = dict(request.headers)
        authorization = headers.get("authorization", "")
        if authorization.startswith("qa-disabled "):
            headers["authorization"] = authorization.removeprefix("qa-disabled ")
            return replace(super().authenticate(replace(request, headers=headers)), enabled=False)
        if authorization.startswith("qa-other-tenant "):
            headers["authorization"] = authorization.removeprefix("qa-other-tenant ")
            principal = super().authenticate(replace(request, headers=headers))
            return replace(principal, tenant_id=OTHER_TENANT)
        return super().authenticate(request)


@pytest.fixture
def authority():
    current = CompanyAuthorityFixture()
    current.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
    return current


@pytest.fixture
def scenario(authority):
    runtime = PlatformRuntime.bootstrap(authenticator=TwoTenantAuthenticator(), company_approvals=authority)
    app = create_app(runtime)
    with TestClient(app) as client:
        readiness = client.get("/health/ready")
        assert readiness.status_code == 200 and readiness.json()["loaded_modules"] == 14
        summary = seed_app(app, runtime)
        assert not summary["failures"]
        world = existing_world(runtime)
        yield client, world, summary


@pytest.fixture(scope="module")
def schema():
    path = Path(__file__).resolve().parents[1] / "api/openapi.yaml"
    return Draft202012Validator(yaml.safe_load(path.read_text()), format_checker=FormatChecker())


def auth(persona, tenant_prefix=""):
    return {"Authorization": tenant_prefix + PERSONAS_BY_KEY[persona].authorization}


def staff_path(row):
    return f"/api/v1/customers/{row['customer_id']}/portfolio-matching"


def validated(response, schema, schema_name):
    assert response.status_code == 200, response.text
    body = response.json()
    schema.evolve(schema={"$ref": f"#/components/schemas/{schema_name}"}).validate(body)
    return body


def command(client, url, persona, view, payload, *, key=None):
    headers = auth(persona) | {"If-Match": view.headers["ETag"], "Idempotency-Key": key or str(uuid4())}
    return client.post(url, headers=headers, json=payload)


def read_assessment(client, customer):
    assessed = client.get(f"/api/v1/suitability-assessments/{customer['suitability_assessment_id']}", headers=auth(REVIEWER))
    assert assessed.status_code == 200, assessed.text
    return assessed.json()


def ready_profile(client, world, customer, *, markets=()):
    facts = read_assessment(client, customer)
    world.service("M03", "matching_inputs").set_profile_facts(
        customer["customer_id"], facts["id"], facts["version"], allowed_risks={"low", "moderate"},
        restricted_markets=markets,
    )


def catalog(summary, now):
    listings = (
        Listing("model-b", 1, "平衡模型", "TW", "moderate", now, "desc-1", "核准的通用說明乙"),
        Listing("model-a", 1, "低風險模型", "TW", "low", now, "desc-1", "核准的通用說明甲"),
        Listing("model-foreign", 1, "跨境模型", "US", "low", now, "desc-1", "通用說明"),
        Listing("model-paused", 1, "已暫停模型", "TW", "low", now, "desc-1", "通用說明", "paused"),
        Listing("model-review", 1, "待確認模型", "TW", "low", now, "desc-1", "通用說明"),
    )
    offers = tuple(
        Offer(
            portfolio_ref=row.portfolio_ref, listing_version=row.listing_version, offer_version="fixed-v1",
            package_version_id=summary["configuration"]["package_id"], service_code="RESEARCH_ACCESS",
            billing_interval="year", amount="1500.00", currency="TWD", tax_mapping_version="tax-2026",
            valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=30), service_name="模型研究訂閱",
            term_months=12, qualifications=frozenset(),
        )
        for row in listings[:4]
    )
    return listings, offers


def test_comparison_is_deterministic_and_member_projection_is_minimal(scenario, schema, authority):
    client, world, summary = scenario
    first, second = summary["customers"]
    path = staff_path(first)
    missing = client.get(path, headers=auth(REVIEWER))
    missing_body = validated(missing, schema, "PortfolioMatchingStaffView")
    assert missing_body["state"] == "needs_review" and missing_body["candidates"] == []
    clarified = command(client, path + "/evaluations", REVIEWER, missing, {"action": "request_clarification"})
    assert validated(clarified, schema, "PortfolioMatchingStaffView")["clarification_requested"]

    ready_profile(client, world, first, markets={"US"})
    listings, offers = catalog(summary, datetime.now(timezone.utc))
    world.service("M03", "matching_inputs").set_catalog(listings, offers)
    stale = client.get(MEMBER, headers=auth("member-a")).json()
    assert stale["state"] == "needs_review" and stale["candidates"] == []
    before = client.get(path, headers=auth(REVIEWER))
    evaluated = command(client, path + "/evaluations", REVIEWER, before, {"action": "evaluate"})
    staff = validated(evaluated, schema, "PortfolioMatchingStaffView")
    assert [(row["portfolio_ref"], row["state"], row["reason"]) for row in staff["candidates"]] == [
        ("model-a", "eligible", "meets_versioned_rules"), ("model-b", "eligible", "meets_versioned_rules"),
        ("model-review", "needs_review", "fixed_offer_unavailable"),
        ("model-foreign", "excluded", "market_restricted"), ("model-paused", "excluded", "listing_unavailable"),
    ]
    assert staff["history"][-1]["evaluated_at"] == missing_body["evaluated_at"]
    assert not staff["clarification_requested"]
    historical = client.get(path, headers=auth(REVIEWER), params={"evaluation_version": missing_body["evaluation_version"]})
    assert historical.json()["clarification_requested"] and historical.json()["state"] == "needs_review"

    member = validated(client.get(MEMBER, headers=auth("member-a")), schema, "PortfolioMatchingMemberView")
    assert [row["portfolio_ref"] for row in member["candidates"]] == ["model-a", "model-b"]
    assert member["candidates"][0]["description"] == "核准的通用說明甲"
    assert member["candidates"][0]["offer"]["amount"] == "1500.00"
    assert {"assessment_ref", "profile_version", "history", "customer_id"}.isdisjoint(member)
    assert "package_version_id" not in str(member) and "answers" not in str(staff)
    assert client.get(MEMBER, headers=auth("member-b")).json()["candidates"] == []
    assert client.get(path, headers=auth("member-b")).status_code == 403
    assert client.get(path, headers=auth("sales")).status_code == 403
    assert client.get(path, headers=auth(REVIEWER, "qa-disabled ")).status_code == 403
    assert client.get(MEMBER, headers=auth("member-a", "qa-disabled ")).status_code == 403
    other = auth(REVIEWER, "qa-other-tenant ")
    assert client.get(path, headers=other).status_code == 403
    approval = authority.rows[MODEL_SIGNAL_SUBSCRIPTION]
    authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = replace(approval, tenant_id=OTHER_TENANT)
    assert client.get(path, headers=other).status_code == 404
    authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = approval
    assert client.get(staff_path(second), headers=auth(REVIEWER)).json()["evaluation_version"] is None

    world.service("M03", "matching_inputs").set_catalog(reversed(listings), reversed(offers))
    world.tick()
    assert client.get(path, headers=auth(REVIEWER)).json()["evaluation_version"] == staff["evaluation_version"]
    # A material Profile change creates a new revision even if it changes no eligibility outcome.
    ready_profile(client, world, first, markets={"US", "JP"})
    world.tick()
    assert client.get(path, headers=auth(REVIEWER)).json()["evaluation_version"] == staff["evaluation_version"] + 1


@pytest.mark.parametrize("loss", ["withdrawn", "activation_only", "unavailable"])
def test_display_is_rechecked_before_reads_replays_and_handoff(scenario, authority, schema, loss):
    client, world, summary = scenario
    first, second = summary["customers"]
    path = staff_path(first)
    ready_profile(client, world, first)
    world.service("M03", "matching_inputs").set_catalog(*catalog(summary, datetime.now(timezone.utc)))
    initial = client.get(path, headers=auth(REVIEWER))

    def evaluate():
        return command(client, path + "/evaluations", REVIEWER, initial, {"action": "evaluate"}, key="staff-eval")

    assert evaluate().json()["candidates"]
    member = client.get(MEMBER, headers=auth("member-a"))

    def choice(view, action, key):
        refs = ["model-a"] if action == "select" else []
        return command(client, MEMBER + "/selection", "member-a", view, {"action": action, "portfolio_refs": refs}, key=key)

    declined = choice(member, "decline", "first-decline")
    resumed = choice(declined, "resume", "first-resume")
    assert resumed.json()["candidates"]
    selected = choice(resumed, "select", "first-select")
    handoff = selected.json()["handoff_id"]
    lookup = world.service("M03", "matching").subscription_input
    assert lookup(world.tenant_id, first["customer_id"], handoff)
    assert lookup(world.tenant_id, second["customer_id"], handoff) is None

    if loss == "withdrawn":
        authority.rows.clear()
    elif loss == "activation_only":
        authority.approve(MODEL_SIGNAL_SUBSCRIPTION, SERVICE_ACTIVATION)
    else:
        authority.unavailable = True
    # No worker tick or cache invalidation should be necessary.
    assert lookup(world.tenant_id, first["customer_id"], handoff) is None
    before = matching_snapshot(world, first)
    history = {"evaluation_version": initial.json()["evaluation_version"]}
    for response in (
        client.get(MEMBER, headers=auth("member-a")),
        client.get(path, headers=auth(REVIEWER)),
        client.get(path, headers=auth(REVIEWER), params=history),
        evaluate(),
        command(client, path + "/evaluations", REVIEWER, selected, {"action": "evaluate"}),
        choice(resumed, "select", "first-select"),
        choice(selected, "select", "new-select"),
    ):
        assert response.status_code == 403 and response.json()["code"] == "COMPANY_CAPABILITY_NOT_APPROVED"
        assert "model-a" not in response.text and handoff not in response.text

    replay = choice(declined, "resume", "first-resume")
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert matching_snapshot(world, first) == before
    released = choice(selected, "decline", "release-selection")
    reopened = choice(released, "resume", "reopen-selection")
    for response in (replay, released, reopened):
        body = validated(response, schema, "PortfolioMatchingMemberView")
        assert body["candidates"] == [] and body["handoff_id"] is None and body["state"] == "needs_review"
    assert released.json()["declined"] and not reopened.json()["declined"]
    assert choice(reopened, "select", "blocked-first").status_code == 403
    authority.unavailable = False
    authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
    assert client.get(path, headers=auth(REVIEWER), params=history).status_code == 200
    assert lookup(world.tenant_id, first["customer_id"], handoff) is None
    replacement = choice(reopened, "select", "blocked-first").json()["handoff_id"]
    assert replacement != handoff and lookup(world.tenant_id, first["customer_id"], replacement)


def matching_snapshot(world, customer):
    subject = world.tenant_id, customer["customer_id"]
    return world.modules["M03"].repository.read(lambda state: (
        state.matching_workspaces[subject],
        [a for a in state.audit_events if a.aggregate_type == "portfolio_matching" and (a.tenant_id, a.aggregate_id) == subject],
        [e for e in state.outbox.values() if e.aggregate_type == "portfolio_matching" and (e.tenant_id, e.aggregate_id) == subject],
    ))


def test_staff_and_member_actions_commit_one_correlated_event_per_receipt(scenario):
    client, world, summary = scenario
    first = summary["customers"][0]
    path = staff_path(first)

    def issue(action, *, member=False):
        actor = "member-a" if member else REVIEWER
        view = client.get(MEMBER if member else path, headers=auth(actor))
        url = MEMBER + "/selection" if member else path + "/evaluations"
        body = {"action": action}
        if member:
            body["portfolio_refs"] = ["model-a"] if action == "select" else []
        key = str(uuid4())
        previous, audits, events = matching_snapshot(world, first)
        response = command(client, url, actor, view, body, key=key)
        assert response.status_code == 200 and response.headers["Idempotency-Replayed"] == "false"
        current, after_audits, after_events = matching_snapshot(world, first)
        assert len(current.receipts) == len(previous.receipts) + 1
        assert len(current.activity) == len(previous.activity) + 1
        audit, = after_audits[len(audits):]
        event, = after_events[len(events):]
        assert audit.action == ("m03.choose_member_portfolio_matching" if member else "m03.evaluate_portfolio_matching")
        assert audit.purpose == ("member_choice" if member else "suitability_review")
        assert audit.actor_id == str(PERSONAS_BY_KEY[actor].id)
        assert audit.reason_code == action and audit.result == "succeeded"
        assert audit.correlation_id == event.correlation_id == response.headers["X-Correlation-Id"]
        assert audit.aggregate_version == event.aggregate_version == current.version == response.json()["version"]
        assert event.sequence_no == len(after_events)
        assert event.event_type == "portfolio_matching.action_recorded"
        assert event.classification == "customer_confidential"
        assert event.payload == {
            "action": action, "actor_id": audit.actor_id, "purpose": audit.purpose,
            "evaluation_version": response.json()["evaluation_version"], "rule_version": response.json()["rule_version"],
        }
        client.app.state.runtime.catalog.validate(event.envelope())
        assert event.envelope() in world.events
        replay = command(client, url, actor, view, body, key=key)
        assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == response.json()
        assert matching_snapshot(world, first) == (current, after_audits, after_events)

    issue("request_clarification")
    ready_profile(client, world, first)
    world.service("M03", "matching_inputs").set_catalog(*catalog(summary, datetime.now(timezone.utc)))
    issue("evaluate")
    issue("evaluate")  # An explicit review of the unchanged version is a separate command.
    for action in ("select", "decline", "resume"):
        issue(action, member=True)
    _, _, events = matching_snapshot(world, first)
    assert len({e.idempotency_key for e in events}) == len(events)


def test_automatic_refresh_rollback_and_competing_retries(scenario, monkeypatch):
    client, world, summary = scenario
    first = summary["customers"][0]
    ready_profile(client, world, first)
    world.service("M03", "matching_inputs").set_catalog(*catalog(summary, datetime.now(timezone.utc)))
    previous, audits, events = matching_snapshot(world, first)
    world.tick()
    refreshed = matching_snapshot(world, first)
    workspace, after_audits, after_events = refreshed
    audit, = after_audits[len(audits):]
    event, = after_events[len(events):]
    assert audit.action == "m03.refresh_portfolio_matching" and audit.purpose == "matching_refresh"
    assert event.payload["action"] == "refresh" and audit.actor_id == event.payload["actor_id"]
    assert audit.correlation_id == event.correlation_id
    assert audit.aggregate_version == event.aggregate_version == workspace.version == previous.version + 1
    world.tick()
    assert matching_snapshot(world, first) == refreshed

    member = client.get(MEMBER, headers=auth("member-a"))
    url = MEMBER + "/selection"
    body = {"action": "select", "portfolio_refs": ["model-a"]}
    key = "matching-atomic-select"
    # The real validator rejects the missing contract after the in-transaction
    # handoff and audit writes. Neither those nor the retry receipt can survive.
    with monkeypatch.context() as patch:
        patch.setattr(world.service("M03", "matching"), "catalog", EventCatalog([]))
        failed = command(client, url, "member-a", member, body, key=key)
        assert failed.status_code == 500 and failed.json()["code"] == "EVENT_CONTRACT_NOT_REGISTERED"
    assert matching_snapshot(world, first) == refreshed

    barrier = Barrier(2, timeout=10)

    def select():
        barrier.wait()
        return command(client, url, "member-a", member, body, key=key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(select) for _ in range(2)]
        results = [request.result(timeout=30) for request in requests]
    assert all(r.status_code == 200 for r in results)
    assert {r.headers["Idempotency-Replayed"] for r in results} == {"false", "true"}
    assert results[0].json() == results[1].json()
    committed = matching_snapshot(world, first)
    current, final_audits, final_events = committed
    assert current.pending_handoff == results[0].json()["handoff_id"] and len(current.handoffs) == 1
    assert len(final_audits) == len(after_audits) + 1 and len(final_events) == len(after_events) + 1
    assert command(client, url, "member-a", member, body, key="different-key").status_code == 412
    conflict = command(client, url, "member-a", member, {"action": "decline", "portfolio_refs": []}, key=key)
    assert conflict.status_code == 409 and conflict.json()["code"] == "matching_idempotency_conflict"
    assert matching_snapshot(world, first) == committed and not world.failures


def test_handoff_uses_fixed_prices_and_counts_confirmed_subscription_separately(scenario, schema):
    client, world, summary = scenario
    first, _ = summary["customers"]
    path = staff_path(first)
    ready_profile(client, world, first)
    listings, offers = catalog(summary, datetime.now(timezone.utc))
    inputs = world.service("M03", "matching_inputs")
    inputs.set_catalog(listings[:2], offers[:2])
    world.tick()
    staff = client.get(path, headers=auth(REVIEWER)).json()
    cohort = {"cohort": staff["cohort"]}
    url = MEMBER + "/selection"
    member = client.get(MEMBER, headers=auth("member-a"))
    assert command(client, url, "member-a", member, {"action": "select", "portfolio_refs": ["made-up"]}).status_code == 409
    assert command(client, url, "member-a", member, {
        "action": "select", "portfolio_refs": ["model-a"], "quoted_price": "1.00",
    }).status_code == 422
    picked = {"action": "select", "portfolio_refs": ["model-b", "model-a"]}
    selected = command(client, url, "member-a", member, picked, key="matching-selection-1")
    selection = validated(selected, schema, "PortfolioMatchingMemberView")
    handoff_id = selection["handoff_id"]
    replay = command(client, url, "member-a", member, picked, key="matching-selection-1")
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == selection
    assert command(client, url, "member-a", member, {"action": "decline", "portfolio_refs": []}).status_code == 412

    lookup = world.service("M03", "matching").subscription_input
    transfer = lookup(world.tenant_id, first["customer_id"], handoff_id)
    assert transfer["package_version_id"] == summary["configuration"]["package_id"]
    assert [row["portfolio_ref"] for row in transfer["portfolios"]] == ["model-a", "model-b"]
    assert all(item["quoted_price"] == {"amount": "1500.00", "currency": "TWD"} for item in transfer["service_selections"])
    assert lookup(str(OTHER_TENANT), first["customer_id"], handoff_id) is None
    received = validated(client.get(METRICS, headers=auth(REVIEWER), params=cohort), schema, "PortfolioMatchingMetrics")
    assert (received["matched_members"], received["evaluated_members"]) == (1, 1)
    assert (received["subscribed_portfolios"], received["recommended_portfolios"]) == (0, 2)

    inputs.set_confirmed_subscription(handoff_id, ["model-a", "model-a", "outside-handoff"])
    confirmed = client.get(METRICS, headers=auth(REVIEWER), params=cohort).json()
    assert confirmed["acceptance_rate"] == 0.5 and confirmed["match_rate"] == 1
    assert command(client, url, "member-a", selected, {"action": "decline", "portfolio_refs": []}).status_code == 409
    empty = client.get(METRICS, headers=auth(REVIEWER), params={"cohort": "2000-01/synthetic-match-v1"}).json()
    assert empty["match_rate"] is None and empty["acceptance_rate"] is None

    inputs.set_catalog((listings[0], replace(listings[1], state="paused")), offers[:2])
    assert lookup(world.tenant_id, first["customer_id"], handoff_id) is None
    assert client.get(MEMBER, headers=auth("member-a")).json()["candidates"] == []
    world.tick()
    refreshed = client.get(MEMBER, headers=auth("member-a")).json()
    assert [row["portfolio_ref"] for row in refreshed["candidates"]] == ["model-b"]
    assert client.get(METRICS, headers=auth(REVIEWER), params=cohort).json()["subscribed_portfolios"] == 1
    inputs.set_confirmed_subscription(handoff_id, ["model-b"])
    assert client.get(METRICS, headers=auth(REVIEWER), params=cohort).json()["subscribed_portfolios"] == 1


def test_decline_survives_updates_and_authoritative_suitability_denial_blocks_selection(scenario, schema):
    client, world, summary = scenario
    first, _ = summary["customers"]
    ready_profile(client, world, first)
    listings, offers = catalog(summary, datetime.now(timezone.utc))
    inputs = world.service("M03", "matching_inputs")
    inputs.set_catalog(listings[:2], offers[:2])
    world.tick()
    url = MEMBER + "/selection"
    member = client.get(MEMBER, headers=auth("member-a"))
    picked = {"action": "select", "portfolio_refs": ["model-a"]}
    selected = command(client, url, "member-a", member, picked, key="matching-declined-selection")
    assert selected.status_code == 200
    handoff_id = selected.json()["handoff_id"]
    lookup = world.service("M03", "matching").subscription_input
    assert lookup(world.tenant_id, first["customer_id"], handoff_id)
    declined = command(client, url, "member-a", selected, {"action": "decline", "portfolio_refs": []})
    assert declined.status_code == 200 and declined.json()["declined"]
    assert lookup(world.tenant_id, first["customer_id"], handoff_id) is None

    changed_listing = replace(listings[1], listing_version=2)
    changed_offer = replace(offers[1], listing_version=2, offer_version="fixed-v2", amount="1700.00")
    inputs.set_catalog((listings[0], changed_listing), (offers[0], changed_offer))
    world.tick()
    updated = client.get(MEMBER, headers=auth("member-a"))
    assert updated.json()["declined"] and updated.json()["candidates"] == []
    assert command(client, url, "member-a", updated, picked).status_code == 409
    assert command(client, url, "member-a", member, picked, key="matching-declined-selection").headers["Idempotency-Replayed"] == "true"
    assert lookup(world.tenant_id, first["customer_id"], handoff_id) is None
    resumed = command(client, url, "member-a", updated, {"action": "resume", "portfolio_refs": []})
    assert resumed.status_code == 200 and not resumed.json()["declined"]
    assert resumed.json()["candidates"][0]["offer"]["amount"] == "1700.00"

    denied_customer = summary["customers"][1]
    submission_path = f"/api/v1/kyc-submissions/{denied_customer['kyc_submission_id']}"
    submission = client.get(submission_path, headers=auth("kyc-reviewer"))
    approved = command(client, submission_path + "/decision", "kyc-reviewer", submission, {
        "decision": "approve", "identity_verification_method": "manual_document_review",
        "verification_evidence_ids": submission.json()["document_ids"], "reason_code": "evidence_confirmed",
        "next_review_due_at": "2040-01-01T00:00:00Z",
    })
    assert approved.status_code == 200, approved.text
    app = client.get(f"/api/v1/applications/{denied_customer['application_id']}", headers=auth("cms-operator"))
    assessed = command(
        client, f"/api/v1/applications/{denied_customer['application_id']}/suitability-assessments", REVIEWER, app,
        {
            "kyc_submission_id": denied_customer["kyc_submission_id"], "questionnaire_version": "m03-suitability-questionnaire-v1",
            "rule_version": "m03-suitability-rule-v1", "service_codes": ["leveraged_fx"], "decision": "not_suitable",
            "answers": [
                {"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["low"]},
                {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "1"},
            ],
            "conditions": [], "reason_code": "risk_tolerance_mismatch",
            "next_review_due_at": "2040-01-01T00:00:00Z",
        },
    )
    assert assessed.status_code == 201, assessed.text
    blocked = client.get(staff_path(denied_customer), headers=auth(REVIEWER))
    result = validated(blocked, schema, "PortfolioMatchingStaffView")
    assert result["state"] == "no_match" and result["reason"] == "suitability_denied"
    assert result["candidates"] == []
    current = client.get(MEMBER, headers=auth("member-b"))
    assert current.json()["reason"] == "no_eligible_listing"
    assert command(client, url, "member-b", current, picked).status_code == 409
    metrics = client.get(METRICS, headers=auth(REVIEWER), params={"cohort": result["cohort"]}).json()
    assert (metrics["matched_members"], metrics["evaluated_members"]) == (1, 2)
