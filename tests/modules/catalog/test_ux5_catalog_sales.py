"""UC-02-C new sales, signing and renewal through the composed synthetic application."""
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from longhao_platform import synthetic_seed
from longhao_platform.synthetic_seed import iso
from modules.catalog.service_impact import ServiceLink
from qa.test_ux_v4_catalog import catalog_snapshot
from qa.test_ux_v4_matching import matching_snapshot
from qa.test_ux_v4_subscriptions import APPLICATIONS, check_and_accept, pay, platform, prepare_catalog  # noqa: F401
from qa.test_ux_v5_catalog import Assembled, BASE, MODEL, STEPS, binding, copy_for_approval, pause
from tests.modules.ux5_subscription.test_ux5_subflow_behavior import RevisionCase, harness  # noqa: F401


def _prepare_catalog_checkout(platform, *, include_model=True, include_other=False):
    s, _, _, customer = platform
    prepare_catalog(platform)
    services = s.world.modules["M05"].services
    links = services["catalog_service_links"]
    links.replace(MODEL, [])
    catalog = Assembled(s.client, links, services["catalog"].repository, None, services["catalog_sync"])
    original = catalog.advance(catalog.receive())
    assert catalog.public() == {MODEL: 1}
    tenant = s.world.tenant_id
    subject = customer["customer_id"]
    matching = s.service("M03", "matching_inputs")
    inputs = matching.read(tenant, subject)
    # Bind the fixed M03 offer to the newly approved M05 listing. Keep a control model.
    matching.set_catalog(
        [replace(inputs.listings[0], portfolio_ref=MODEL, description_version="description-v1"), inputs.listings[1]],
        [replace(inputs.offers[0], portfolio_ref=MODEL), inputs.offers[1]],
    )
    s.world.tick()
    path = "/member/portfolio-matching"
    view = s.call("member-a", "GET", path)
    key = {"Idempotency-Key": f"choose-{uuid4()}"}
    refs = [MODEL] if include_model else []
    if include_other:
        refs.append(inputs.listings[1].portfolio_ref)
    request = {"action": "select", "portfolio_refs": refs}
    choice = s.call("member-a", "POST", path + "/selection", request, etag=view.etag, headers=key).body
    handoff = choice["handoff_id"]
    m03 = s.service("M03", "matching")
    assert m03.subscription_input(tenant, subject, handoff) is not None

    return catalog, original, view, key, request, handoff, inputs.listings[1].portfolio_ref


def test_sale_lookup_tracks_only_the_tenants_published_versions_without_reassessment(platform):
    s, _, _, customer = platform
    catalog, original, _, _, _, _, other = _prepare_catalog_checkout(platform)
    tenant, subject = s.world.tenant_id, customer["customer_id"]
    source = s.service("M03", "matching_inputs")
    inputs = source.read(tenant, subject)
    before = matching_snapshot(s.world, customer)
    selected = {row.portfolio_ref: (row.listing_version, row.description_version) for row in inputs.listings}
    assert set(selected) == {MODEL, other}
    assert not source.blocked_for_sale(tenant, selected)
    assert source.blocked_for_sale(tenant, {MODEL: (2, "description-v1")}) == {MODEL}

    copy = catalog.advance(copy_for_approval(catalog, original, 2), steps=STEPS[2:])
    assert source.blocked_for_sale(tenant, selected) == {MODEL}
    current = {**selected, MODEL: (1, "copy-v2")}
    assert not source.blocked_for_sale(tenant, current)
    pause(catalog, copy)
    assert source.blocked_for_sale(tenant, current) == {MODEL}
    assert not source.blocked_for_sale(str(uuid4()), current)
    assert source.read(tenant, subject) == inputs
    s.world.tick()
    assert matching_snapshot(s.world, customer) == before
    assert not catalog.events("portfolio.catalog_reassessment_required")


@pytest.mark.parametrize("change", ["pause", "description", "source", "unrelated"])
def test_checkout_checks_every_selected_version_without_reassessing(platform, change):
    s, _, _, customer = platform
    catalog, original, view, key, request, handoff, other = _prepare_catalog_checkout(
        platform, include_model=change != "unrelated", include_other=True,
    )
    before = matching_snapshot(s.world, customer)
    applications = s.world.modules["M01"].repository.snapshot().applications
    subscriptions = s.service("M02", "subscriptions")
    requests = dict(subscriptions.requests)
    if change == "description":
        updated = catalog.advance(copy_for_approval(catalog, original, 2), steps=STEPS[2:])
        assert (updated["snapshot_version"], updated["description_version"]) == (1, "copy-v2")
    elif change == "source":
        data = catalog_snapshot(str(uuid4()), source_version=2, label="平衡模型（新名稱）")
        data["client_description"] = catalog_snapshot(str(uuid4()), source_version=1)["client_description"]
        received = catalog.call("pantheon", "POST", "/api/v1/catalog/intake", json=data)
        assert received.status_code == 202
        updated = catalog.advance(received.json())
        assert updated["change_classification"] == "description_correction"
        assert (updated["snapshot_version"], updated["description_version"]) == (2, "description-v1")
    else:
        pause(catalog, original)
        assert MODEL not in catalog.public()
    assert not catalog.events("portfolio.catalog_reassessment_required")
    result = s.call("member-a", "POST", APPLICATIONS, {
        "plan_id": "model_signal", "preceding_contract_id": customer["contract_id"], "handoff_id": handoff,
    }, expect=(201, 409))
    if change == "unrelated":
        assert result.status == 201
        assert [row["portfolio_ref"] for row in result.body["portfolios"]] == [other]
    else:
        assert result.status == 409 and result.body["code"] == "match_handoff_unavailable"
        assert s.world.modules["M01"].repository.snapshot().applications == applications
        assert subscriptions.requests == requests
    # A mixed selection is indivisible. An unrelated selection can still be
    # recovered, but its saved response must no longer advertise the old version.
    replay = s.call("member-a", "POST", "/member/portfolio-matching/selection", request,
                    headers=key, etag=view.etag, expect=(200,) if change == "unrelated" else (409,))
    if change == "unrelated":
        assert replay.body["handoff_id"] == handoff
        assert [row["portfolio_ref"] for row in replay.body["candidates"]] == [other]
    else:
        assert replay.body["code"] == "matching_selection_ineligible"
    s.world.tick()
    assert matching_snapshot(s.world, customer) == before


def test_wrong_revision_pause_cannot_claim_to_stop_checkout(platform):
    s, _, _, member = platform
    catalog, live, _, _, _, handoff, other = _prepare_catalog_checkout(platform)
    draft = catalog.receive(2, risk="high")
    assert catalog.review(draft, "product-operator", "compliance_approved").status_code == 403
    scope = {"new_subscriptions": "stop", "existing_services": "keep_active"}
    impact = catalog.impact(draft, "compliance-supervisor")
    before = catalog.repository.snapshot()
    wrong = catalog.review(draft, "compliance-supervisor", "pause", pause_scope=scope,
                           service_impact_sha256=impact["preview_sha256"])
    if wrong.status_code == 409:
        assert wrong.json()["code"] == "catalog_not_controlling_revision"
        assert catalog.repository.snapshot() == before
        assert catalog.public() == {MODEL: 1}
        stopped = pause(catalog, live, **scope)
    else:
        # Exercise the original false success all the way through the member handoff.
        assert wrong.status_code == 200, wrong.text
        stopped = wrong.json()
    result = s.call("member-a", "POST", APPLICATIONS, {
        "plan_id": "model_signal", "preceding_contract_id": member["contract_id"], "handoff_id": handoff,
    }, expect=(201, 409))
    assert (result.status, result.body.get("code")) == (409, "match_handoff_unavailable")
    assert wrong.status_code == 409
    assert not catalog.public() and stopped["service_restriction"]["new_subscriptions"] == "stop"
    assert catalog.bound(stopped, "resume-readiness", "compliance-supervisor").status_code == 200
    event, = catalog.events("portfolio.catalog_paused")
    assert event["portfolio_catalog_id"] == live["id"]
    view = s.call("member-a", "GET", "/member/portfolio-matching")
    assert [row["portfolio_ref"] for row in view.body["candidates"]] == [other]


def test_catalog_pause_prevents_new_subscription_after_selection(platform):
    s, _, _, customer = platform
    tenant, subject = s.world.tenant_id, customer["customer_id"]
    m03 = s.service("M03", "matching")
    path = "/member/portfolio-matching"
    catalog, original, view, key, request, handoff, other = _prepare_catalog_checkout(platform)
    before = matching_snapshot(s.world, customer)
    pause(catalog, original)
    assert MODEL not in catalog.public()
    assert not catalog.events("portfolio.catalog_reassessment_required")
    # A withdrawal of new subscriptions must apply before the next worker tick.
    result = s.call("member-a", "POST", APPLICATIONS, {
        "plan_id": "model_signal", "preceding_contract_id": customer["contract_id"], "handoff_id": handoff,
    }, expect=(200, 201, 409))
    assert result.status == 409, result.status
    assert result.body["code"] == "match_handoff_unavailable"
    current = s.call("member-a", "GET", path)
    sales = s.call("sales", "GET", f"/customers/{subject}/available-services").body
    # A changed request must conflict even when it includes the paused model.
    for refs in ([MODEL, other], [other]):
        conflict = s.call("member-a", "POST", path + "/selection", {**request, "portfolio_refs": refs},
                          headers=key, etag=view.etag, expect=(409,))
        assert conflict.body["code"] == "matching_idempotency_conflict"
    observed = {
        "handoff_available": m03.subscription_input(tenant, subject, handoff) is not None,
        "member_handoff": current.body["handoff_id"] is not None,
        "member_candidates": [row["portfolio_ref"] for row in current.body["candidates"]],
        "sales_selection": sales["selected_portfolio_refs"],
        "sales_candidates": [row["portfolio_ref"] for row in sales["services"]],
    }
    for name, headers, etag in (("replay", key, view.etag), ("stale", None, view.etag), ("fresh", None, current.etag)):
        reply = s.call("member-a", "POST", path + "/selection", request, etag=etag,
                       headers=headers, expect=(200, 409, 412))
        observed[name] = (reply.status, reply.body.get("code"))
    s.world.tick()
    after = matching_snapshot(s.world, customer)
    observed["unchanged"] = after == before
    refreshed = s.call("member-a", "GET", path)
    control = s.call("member-a", "POST", path + "/selection", {
        "action": "select", "portfolio_refs": [other],
    }, etag=refreshed.etag, expect=(200, 409))
    observed["other"] = (control.status, control.body.get("code"))
    refusal = (409, "matching_selection_ineligible")
    assert observed == {
        "handoff_available": False, "member_handoff": False, "member_candidates": [other],
        "sales_selection": [], "sales_candidates": [other], "replay": refusal,
        "stale": refusal, "fresh": refusal, "unchanged": True, "other": (200, None),
    }
    assert m03.subscription_input(tenant, subject, control.body["handoff_id"]) is not None
    assert m03.subscription_input(tenant, subject, handoff) is None


@pytest.mark.parametrize("projection", ["removed", "unavailable", "new_description"])
def test_selection_replay_checks_the_saved_version_after_the_source_moves(platform, projection):
    s, _, _, customer = platform
    catalog, original, view, key, request, handoff, other = _prepare_catalog_checkout(platform)
    tenant, subject = s.world.tenant_id, customer["customer_id"]
    source = s.service("M03", "matching_inputs")
    inputs = source.read(tenant, subject)
    if projection == "new_description":
        catalog.advance(copy_for_approval(catalog, original, 2), steps=STEPS[2:])
        source.set_catalog([replace(inputs.listings[0], description_version="copy-v2"), inputs.listings[1]],
                           inputs.offers)
    else:
        pause(catalog, original)
        if projection == "removed":
            source.set_catalog(inputs.listings[1:], inputs.offers[1:])
        else:
            source.set_catalog(None, None)

    # An independent refresh can close the handoff before a lost response is retried.
    s.world.tick()
    before = matching_snapshot(s.world, customer)
    assert handoff in before[0].closed_handoffs
    path = "/member/portfolio-matching"
    current = s.call("member-a", "GET", path).body
    assert current["handoff_id"] is None
    candidates = {row["portfolio_ref"]: row["description_version"] for row in current["candidates"]}
    if projection == "unavailable":
        assert current["state"] == "needs_review" and not candidates
    elif projection == "removed":
        assert set(candidates) == {other}
    else:
        assert candidates[MODEL] == "copy-v2"
    replay = s.call("member-a", "POST", path + "/selection", request, etag=view.etag,
                    headers=key, expect=(200, 409))
    assert (replay.status, replay.body.get("code")) == (409, "matching_selection_ineligible")
    assert matching_snapshot(s.world, customer) == before


def test_catalog_pause_after_checkout_blocks_starting_signature(platform):
    s, _, _, customer = platform
    catalog, original, _, _, _, handoff, _ = _prepare_catalog_checkout(platform)
    checkout = {"plan_id": "model_signal", "preceding_contract_id": customer["contract_id"], "handoff_id": handoff}
    request_key = {"Idempotency-Key": f"checkout-{uuid4()}"}
    initial = s.call("member-a", "POST", APPLICATIONS, checkout, headers=request_key).body
    application = initial["application_id"]
    consent = synthetic_seed._consent(s, customer["customer_id"], "electronic_signing", "electronic signing consent")
    current = s.call("cms-operator", "GET", f"/applications/{application}")
    assert s.call("member-a", "POST", APPLICATIONS, checkout, headers=request_key).body == initial
    pause(catalog, original, new_subscriptions="stop")
    denied = s.call("member-a", "POST", f"/applications/{application}/customer-signature", {
        "package_version_id": initial["package_version_id"], "package_sha256": initial["package_sha256"],
        "electronic_signing_consent_id": consent, "return_route": "application_progress",
    }, etag=current.etag, expect=(409,))
    assert denied.body["code"] == "subscription_terms_unavailable"
    requests = dict(s.service("M02", "subscriptions").requests)
    apps = s.world.modules["M01"].repository.snapshot().applications
    s.call("sales", "POST", APPLICATIONS, checkout, headers=request_key, expect=(403,))
    conflict = s.call("member-a", "POST", APPLICATIONS, {**checkout, "handoff_id": str(uuid4())},
                      headers=request_key, expect=(409,))
    assert conflict.body["code"] == "idempotency_conflict"
    replies = [s.call("member-a", "POST", APPLICATIONS, checkout, headers=headers, expect=(201, 409))
               for headers in (request_key, None)]
    assert [(reply.status, reply.body.get("code")) for reply in replies] == [(409, "match_handoff_unavailable")] * 2
    assert s.service("M02", "subscriptions").requests == requests
    assert s.world.modules["M01"].repository.snapshot().applications == apps
    assert s.call("member-a", "GET", f"{APPLICATIONS}/{application}").body["state"] == "draft"
    assert s.call("cms-operator", "GET", f"/applications/{application}").etag == current.etag


def test_catalog_pause_preserves_active_addon_and_checks_the_next_period_again(platform):
    s, _, _, active = platform
    tenant, customer = s.world.tenant_id, active["customer_id"]
    catalog, original, _, _, _, handoff, _ = _prepare_catalog_checkout(platform)
    checkout = {"plan_id": "model_signal", "preceding_contract_id": active["contract_id"], "handoff_id": handoff}
    request_key = {"Idempotency-Key": f"checkout-{uuid4()}"}
    initial = s.call("member-a", "POST", APPLICATIONS, checkout, headers=request_key).body
    app = initial["application_id"]
    contract = check_and_accept(s, customer, initial)
    pay(s, customer, contract, app, "1200.00")
    path = f"/contracts/{contract}"
    current = s.call("contract-operator", "GET", path)
    period, = current.body["services"]
    service_id = period["contract_service_id"]
    catalog.links.replace(MODEL, [ServiceLink(tenant, MODEL, "active_service", UUID(service_id), 1)])
    state = s.world.modules["M02"].repository.snapshot()
    renewal = {
        "amendment_type": "renewal", "new_package_version_id": initial["package_version_id"],
        "service_selections": [state.contract_services[tenant, service_id].features_snapshot],
        "effective_at": period["service_period_end"],
    }
    key = {"Idempotency-Key": f"extend-{uuid4()}"}

    def renew(status):
        return s.call("contract-operator", "POST", path + "/amendments", renewal, headers=key,
                      etag=current.etag, expect=(status,)).body

    def rights():
        return s.call("contract-operator", "GET", f"/customers/{customer}/entitlements").body["items"]

    def receipt():
        return s.call("member-a", "GET", f"{APPLICATIONS}/{app}").body["legendflow"]["receipt"]

    before = rights()
    assert {row["contract_id"] for row in before if row["state"] == "active"} == {active["contract_id"], contract}
    acknowledged = receipt()
    assert acknowledged["portfolio_refs"] == [MODEL]
    history = matching_snapshot(s.world, active)
    paused = pause(catalog, original, new_subscriptions="stop", existing_services="keep_active")
    assert MODEL not in catalog.public()
    for headers in (request_key, None):
        replay = s.call("member-a", "POST", APPLICATIONS, checkout, headers=headers, expect=(201,))
        assert replay.body["application_id"] == app and replay.body["contract_state"] == "effective"
    assert renew(409)["code"] == "subscription_terms_unavailable"
    s.world.tick()
    assert s.call("contract-operator", "GET", path).etag == current.etag
    assert rights() == before and receipt() == acknowledged
    assert matching_snapshot(s.world, active) == history

    # Research confirmation and a new sales approval are not a website receipt.
    pause_id = paused["reviews"][-1]["id"]
    route = f"{BASE}/{original['id']}"
    reviewed = catalog.call("research-supervisor", "POST", route + "/resume-risk-confirmations",
                            version=paused["version"], json={
        **binding(paused), "pause_review_id": pause_id, "reason_code": "risk_checked", "evidence_ref": "synthetic://risk",
    })
    assert reviewed.status_code == 200
    checked = reviewed.json()
    resumed = catalog.call("compliance-supervisor", "POST", route + "/resumes", version=checked["version"], json={
        **binding(checked), "reason_code": "ux5_resume", "evidence_ref": "synthetic://resume",
        "pause_review_id": pause_id, "research_review_id": checked["reviews"][-1]["id"],
        "source_recovery_evidence_ref": "synthetic://recovery",
        "source_freshness_valid_until": iso(s.now + timedelta(hours=1)),
        "policy_decision_refs": {"data_freshness": "synthetic://freshness", "display_rights": "synthetic://rights"},
        "service_impact_sha256": catalog.impact(checked, "compliance-supervisor")["preview_sha256"],
        "resume_scope": {"new_subscriptions": "resume", "existing_services": "resume_verified", "replay_stale_signals": False},
        "resumed_service_refs": [service_id], "excluded_service_refs": [],
    })
    assert resumed.status_code == 200
    assert MODEL not in catalog.public()
    assert renew(409)["code"] == "subscription_terms_unavailable"
    catalog.accept(resumed.json())
    assert catalog.public() == {MODEL: 1}
    assert renew(201)["state"] == "draft"
    updated = rights()
    assert all(row in updated for row in before)
    added, = [row for row in updated if row not in before]
    assert (added["contract_id"], added["state"]) == (contract, "locked")
    assert receipt() == acknowledged


def _listed(h):
    services = h.world.modules["M05"].services
    links = services["catalog_service_links"]
    links.replace("model-a", [])
    catalog = Assembled(h.client, links, services["catalog"].repository, None, services["catalog_sync"])
    data = catalog_snapshot(str(uuid4()), source_version=1)
    data["portfolio"]["external_id"] = "model-a"
    data["client_description"]["version"] = "desc-1"
    data["risk_snapshot"]["risk_level"] = "low"
    result = catalog.call("pantheon", "POST", "/api/v1/catalog/intake", json=data)
    assert result.status_code == 202 and not result.json()["integrity_codes"]
    original = catalog.advance(result.json())
    assert catalog.public() == {"model-a": 1}
    return catalog, original


def test_reviewed_but_not_accepted(harness):
    h = harness
    catalog, original = _listed(h)
    case = RevisionCase(h, item=None)
    terms = h.service("M02", "subscriptions")
    key = h.world.tenant_id, case.id
    record = terms.records[key]
    assert terms._eligible_after_review(record)
    assert h.service("M03", "matching").subscription_input(key[0], case.customer, record.handoff_id) is None
    old = case.others()
    before = case.recorded()
    pause(catalog, original, new_subscriptions="stop", existing_services="keep_active")
    # Exercise the actual acceptance and re-signature commands even if the
    # advisory eligibility read disagrees with the final contract guard.
    eligible_after_pause = terms._eligible_after_review(record)
    assert case.accept(expect=409).body["code"] == "subscription_terms_unavailable"
    assert case.recorded() == before and not case.contracts()
    case.send(correction_items=["contract_terms"])
    h.world.tick()
    sessions = h.m02_state().sessions
    response = h.start_signature("member-a", case.customer, case.id, h.model_package_id, h.model_package_sha256, expect=(409,))
    assert response.body["code"] == "subscription_terms_unavailable"
    assert sessions == h.m02_state().sessions and case.others() == old and not case.contracts()
    assert not eligible_after_pause


def test_returned_application_can_replace_a_stopped_choice_without_losing_the_original(harness):
    catalog, original = _listed(harness)
    case = RevisionCase(harness)
    handoff = case.choose("model-a")
    before = case.m01()
    terms = harness.service("M02", "subscriptions")
    binding_key = harness.world.tenant_id, case.id
    selected = terms.records[binding_key]
    requests = dict(terms.requests)
    pause(catalog, original)

    member = harness.call("member-a", "GET", "/member/portfolio-matching").body
    assert (member["state"], member["candidates"], member["handoff_id"]) == ("no_match", [], None)
    assert case.revise(handoff, expect=409, version=before.version).body["code"] == "match_handoff_unavailable"
    assert case.m01() == before and terms.requests == requests
    assert terms.records[binding_key] == selected and binding_key not in terms.replaced

    replacement = case.choose("model-b")
    revised = case.revise(replacement, version=before.version).body
    assert [row["portfolio_ref"] for row in revised["portfolios"]] == ["model-b"]
    assert terms.replaced[binding_key] == (selected,)


def test_revised_draft_cannot_replay_stale_terms(harness):
    catalog, original = _listed(harness)
    case = RevisionCase(harness)
    handoff = case.choose("model-a")
    version = case.progress()["application_version"]
    key = f"revision-{uuid4()}"
    initial = case.revise(handoff, version=version, key=key)
    assert initial.body["state"] == "draft"
    assert case.revise(handoff, version=version, key=key).body == initial.body
    before = case.m01()
    pause(catalog, original, new_subscriptions="stop", existing_services="keep_active")
    conflict = case.revise(str(uuid4()), expect=409, version=version, key=key)
    assert conflict.body["code"] == "idempotency_conflict"
    denied = case.revise(handoff, expect=409, version=version, key=key)
    assert denied.body["code"] == "match_handoff_unavailable"
    assert case.m01() == before
