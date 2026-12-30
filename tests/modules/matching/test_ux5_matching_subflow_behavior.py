"""UC-03-A to C through the assembled application: the cases no earlier matching test covers.

Business state only changes through HTTP requests and the background worker. The store is read, never
written. The customer answers, model catalog, company approval and identities are synthetic sources.
UX5-UC-03-A-N01 and A-E02 are already covered, see the table in ux5-matching-subflow-behavior.md.
"""
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
import json
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.synthetic_seed import _consent, iso
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION
from modules.contracts_entitlements.domain import wire_time
from modules.kyc_suitability.domain import ActorContext
from modules.matching.work_items import MATCHING_SOURCE
from qa.test_ux_v4_matching import MEMBER, METRICS, REVIEWER, auth, catalog, matching_snapshot, staff_path
from qa.test_ux_v4_profile import _asset, _registration
from qa.test_ux_v4_subscriptions import APPLICATIONS, model_checkout, platform, prepare_catalog, sign


RESEARCH = "RESEARCH_ACCESS"
HIGH_RISK = "leveraged_fx"  # The synthetic questionnaire rule only denies this kind of service.
RECORDED = "portfolio_matching.action_recorded"


class Desk:
    """One member with an effective research contract, and the staff who assess suitability."""

    def __init__(self, platform):
        self.seeder, self.authority, self.configuration, self.active = platform
        self.client, self.world, self.now = self.seeder.client, self.seeder.world, self.seeder.now
        self.customer = self.active["customer_id"]
        self.path = staff_path(self.active)
        self.matching = self.seeder.service("M03", "matching")
        self.inputs = self.seeder.service("M03", "matching_inputs")
        self.assessment = self.active["suitability_assessment_id"]

    def read(self, url, actor=REVIEWER, **params):
        response = self.client.get(url, headers=auth(actor), params=params)
        assert response.status_code == 200, response.text
        return response.json()

    def staff(self, run=None):
        return self.read(self.path, **({} if run is None else {"evaluation_version": run}))

    def case(self, run=None):
        """S03.2: Profile times, website corrections and recorded judgements."""
        return self.read(self.path + "/clarification", **({} if run is None else {"evaluation_version": run}))

    def judge(self, action, reason="合成專業判斷理由", *, version=None, actor=REVIEWER, key=None, **extra):
        return self.send(self.path + "/clarification", {"action": action, "reason": reason, **extra},
                         version=version or self.staff()["version"], actor=actor, key=key)

    def member(self):
        return self.read(MEMBER, "member-a")

    def send(self, url, body, *, version=None, actor=REVIEWER, key=None):
        headers = auth(actor) | {"Idempotency-Key": key or str(uuid4())}
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return self.client.post(url, headers=headers, json=body)

    def terminate_active_contract(self):
        """Attach the customer's notice for these terms and this contract."""
        contract_id = self.active["contract_id"]
        url = f"/api/v1/contracts/{contract_id}"
        at = wire_time(self.now)
        terms = {"requested_at": at, "effective_at": at, "reason_code": "synthetic_termination",
                 "refund_evaluation_required": False}
        notice = {"purpose": "contract_termination", "contract_id": contract_id, **terms}
        source = self.seeder.asset(
            f"synthetic termination {uuid4()}", customer_id=self.customer, classification="customer_confidential",
            content=json.dumps(notice, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        )
        return self.send(url + "/termination", {**terms, "customer_request_evidence_id": source.asset_id},
                         version=self.read(url, "contract-operator")["version"], actor="contract-operator")

    def command(self, body, **options):
        return self.send(self.path + "/evaluations", body, version=self.staff()["version"], **options)

    def select(self, *refs, version=None, key=None):
        return self.send(MEMBER + "/selection", {"action": "select", "portfolio_refs": list(refs)},
                         version=version or self.member()["version"], actor="member-a", key=key)

    def checkout(self, handoff):
        return self.send("/api/v1" + APPLICATIONS, {
            "plan_id": "model_signal", "handoff_id": handoff, "preceding_contract_id": self.active["contract_id"],
        }, actor="member-a")

    def assess(self, services, decision="suitable", risk="medium", answers=(), days=180, application=None, kyc=None):
        """The reviewer records new customer answers. The questionnaire rule decides, not the reviewer."""
        url = f"/api/v1/applications/{application or self.active['application_id']}"
        body = {
            "kyc_submission_id": kyc or self.active["kyc_submission_id"], "service_codes": services, "decision": decision,
            "questionnaire_version": "m03-suitability-questionnaire-v1", "rule_version": "m03-suitability-rule-v1",
            "answers": [{"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": [risk]},
                        {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"},
                        *answers],
            "conditions": [], "reason_code": "synthetic_review", "next_review_due_at": iso(self.now + timedelta(days=days)),
        }
        response = self.send(url + "/suitability-assessments", body, version=self.read(url, "cms-operator")["version"])
        if response.status_code == 412:
            # The synthetic relay leaves M03 one application version behind once the company has accepted.
            response = self.send(url + "/suitability-assessments", body, version=response.json()["current_version"])
        assert response.status_code == 201, response.text
        self.assessment = response.json()["id"]
        return response.json()

    def deny(self, *services, deliver=True):
        """An authorizer denies what the rule allows. No synthetic identity holds both roles, so this calls M03 itself."""
        context = ActorContext(self.world.tenant_id, str(uuid4()), frozenset({"suitability_reviewer", "suitability_authorizer"}))
        version = self.seeder.service("M03", "applications").get_signed_application(
            self.world.tenant_id, self.active["application_id"]).version
        saved = self.seeder.service("M03", "service").assess_suitability(context, self.active["application_id"], {
            "kyc_submission_id": self.active["kyc_submission_id"], "service_codes": list(services), "decision": "not_suitable",
            "questionnaire_version": "m03-suitability-questionnaire-v1", "rule_version": "m03-suitability-rule-v1",
            "answers": [{"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["medium"]}],
            "conditions": [], "reason_code": "synthetic_override", "next_review_due_at": iso(self.now + timedelta(days=180)),
        }, expected_version=version, idempotency_key=str(uuid4()))
        self.assessment = saved.data["id"]
        if deliver:
            self.world.tick()

    def refresh_kyc(self, *, delivered=True):
        """A scheduled KYC refresh. The worker approves the same submission again; the last assessment falls due."""
        customer = self.read(f"/api/v1/customers/{self.customer}", "cms-operator")
        response = self.send(f"/api/v1/customers/{self.customer}/due-diligence-refreshes", {
            "trigger": "scheduled", "reason_code": "periodic_refresh", "form_version": "m03-kyc-form-v1",
            "due_at": iso(self.now + timedelta(days=30))}, version=customer["version"], actor="kyc-reviewer")
        assert response.status_code == 201, response.text
        assert self.read(f"/api/v1/suitability-assessments/{self.assessment}")["state"] == "reassessment_due"
        if not delivered:
            return
        self.world.tick()
        assert self.world.service("M02", "service").kyc.current(
            self.world.tenant_id, self.active["application_id"]).decision == "approved"

    def suitability(self):
        """What M02 reads for the whole application."""
        return self.world.service("M02", "service").suitability.current(self.world.tenant_id, self.active["application_id"])

    def facts(self, *, risks=("low", "moderate"), markets=("US",)):
        """The synthetic Profile source states the risk and market limits for the current assessment."""
        row = self.read(f"/api/v1/suitability-assessments/{self.assessment}")
        self.inputs.set_profile_facts(self.customer, row["id"], row["version"],
                                      allowed_risks=risks, restricted_markets=markets)

    def offer(self, *refs, **requirements):
        """Publish these models of the shared synthetic catalog, sold under the approved research package."""
        listings, offers = catalog({"configuration": self.configuration}, self.now)
        self.inputs.set_catalog([replace(row, **requirements) for row in listings if row.portfolio_ref in refs],
                                [row for row in offers if row.portfolio_ref in refs])

    def revise(self, ref, **changes):
        """The catalog owner publishes the next version of one listing, with the same offer."""
        current = self.inputs.read(self.world.tenant_id, self.customer)
        self.inputs.set_catalog(*(
            [replace(row, listing_version=row.listing_version + 1, **extra) if row.portfolio_ref == ref else row
             for row in rows]
            for rows, extra in ((current.listings, changes), (current.offers, {}))
        ))

    def register(self, receipt, version, tag):
        """The website sends one version of the member's registration with new answers."""
        proof, = [row.asset_id for row in self.world.assets.values() if row.label == "member-a legendflow identity proof"]
        response = self.send("/api/v1/webhooks/legendflow/registrations", _registration(
            receipt, version, "submitted", proof_ref=proof, customer_id=self.customer,
            answer=_asset(self.client, self.customer, f"合成問卷{tag}", f"合成答案{tag}"),
            attachment=_asset(self.client, self.customer, f"合成附件{tag}", f"合成附件{tag}")), actor="legendflow-adapter")
        assert response.status_code == 202, response.text
        return response.json()["version"]

    def ask(self, receipt, version, *fields):
        """The UC-01 command of the customer data operator. Matching has no second way to ask."""
        return self.send(f"/api/v1/legendflow/registrations/{receipt}/correction-requests", {
            "requested_fields": list(fields), "reason_code": "請回網站更正合成項目"}, version=version, actor="cms-operator")

    def work(self, actor):
        """What the shared workbench shows this person for UC-03."""
        return [row for row in self.read("/api/v1/work-items", actor)["items"] if row["source"] == "適合度釐清"]

    def counts(self, cohort):
        body = self.read(METRICS, cohort=cohort)
        return body["matched_members"], body["evaluated_members"]

    def saved(self):
        return matching_snapshot(self.world, self.active)

    def services(self):
        """The member's own view of what is still active, contract by contract."""
        rows = self.read(f"/api/v1/customers/{self.customer}/entitlements", "member-a")["items"]
        return {(row["contract_id"], row["service_code"]): row["state"] for row in rows}

    def recheck(self):
        """The entitlement service checks the original contract against its current conditions."""
        url = f"/api/v1/contracts/{self.active['contract_id']}"
        contract = self.read(url, "contract-operator")
        assert contract["state"] == "effective"
        response = self.send(url + "/entitlement-evaluations", {
            "cause_event_id": str(uuid4()), "policy_version": "synthetic-recheck-v1",
        }, version=contract["version"], actor="entitlement-service")
        assert response.status_code == 202, response.text

    def business(self):
        """What a new sale, or a stopped contract or service, would change."""
        contracts = self.world.modules["M02"].repository.read(lambda state: {
            key: row.status for part in (state.contracts, state.entitlements) for key, row in part.items()})
        return self.world.modules["M01"].repository.read(lambda state: set(state.applications)), contracts


@pytest.fixture
def desk(platform):
    """Display approved, but no catalog has arrived and the Profile limits are not authorized yet."""
    platform[1].approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
    return Desk(platform)


@pytest.fixture
def subscribable(platform):
    """model-a and model-b can also be subscribed to, on top of the existing contract."""
    prepare_catalog(platform)
    return Desk(platform)


def rows(view):
    return {row["portfolio_ref"]: (row["state"], row["reason"]) for row in view["candidates"]}


CONCLUSION = ("evaluated_at", "rule_version", "state", "reason", "candidates", "assessment_ref", "profile_version")


def assert_unchanged(desk, *evaluations):
    for old in evaluations:
        again = desk.staff(old["evaluation_version"])
        # Only the live sale overlay is absent from a historical evaluation.
        expected = {name: old[name] for name in CONCLUSION}
        expected["candidates"] = [
            {key: value for key, value in row.items() if key != "sale_status"} for row in old["candidates"]
        ]
        assert {name: again[name] for name in CONCLUSION} == expected


def refused(response, status, code):
    assert (response.status_code, response.json()["code"]) == (status, code), response.text


# ---- UC-03-A ----------------------------------------------------------------


def test_a_e01_a_pause_during_evaluation_keeps_the_other_model_and_voids_the_old_choice(subscribable, monkeypatch):
    desk = subscribable
    chosen = desk.select("model-a")
    old = chosen.json()["handoff_id"]
    assert desk.matching.subscription_input(desk.world.tenant_id, desk.customer, old)
    desk.facts(markets=("US", "JP"))
    stale = desk.staff()
    assert stale["stale"]
    read, pending = desk.inputs.read, [True]

    def paused_after_the_read(*subject):
        found = read(*subject)
        if pending:
            pending.clear()
            desk.revise("model-a", state="paused")
        return found

    monkeypatch.setattr(desk.inputs, "read", paused_after_the_read)
    evaluated = desk.send(desk.path + "/evaluations", {"action": "evaluate"}, version=stale["version"])
    monkeypatch.undo()
    assert evaluated.status_code == 200 and rows(evaluated.json())["model-a"][0] == "eligible"

    assert {row["portfolio_ref"]: row["sale_status"] for row in evaluated.json()["candidates"]
            if row["state"] == "eligible"} == {"model-a": "unavailable", "model-b": "available"}

    # The result was out of date once it was saved. The next run reads the catalog again.
    current = desk.staff()
    assert current["evaluation_version"] == evaluated.json()["evaluation_version"] + 1
    assert rows(current)["model-a"] == ("excluded", "listing_unavailable")
    assert rows(current)["model-b"] == ("eligible", "meets_versioned_rules")
    assert [row["portfolio_ref"] for row in desk.member()["candidates"]] == ["model-b"]
    assert_unchanged(desk, evaluated.json())

    before, saved = desk.business(), desk.saved()
    refused(desk.checkout(old), 409, "match_handoff_unavailable")
    refused(desk.select("model-a", version=chosen.json()["version"]), 412, "matching_version_conflict")
    refused(desk.select("model-a"), 409, "matching_selection_ineligible")
    assert desk.business() == before and desk.saved() == saved

    version = desk.member()["version"]
    renewed = desk.select("model-b", version=version, key="choose-model-b")
    assert renewed.status_code == 200 and renewed.json()["handoff_id"] != old
    saved = desk.saved()
    assert saved[1][-1].aggregate_version == renewed.json()["version"] == version + 1
    replay = desk.select("model-b", version=version, key="choose-model-b")
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == renewed.json()
    assert desk.saved() == saved
    created = desk.checkout(renewed.json()["handoff_id"])
    assert created.status_code == 201, created.text
    assert [row["portfolio_ref"] for row in created.json()["portfolios"]] == ["model-b"]
    assert created.json()["evaluation_version"] == current["evaluation_version"]


def horizon(months=None, liquidity=None, preferred=None):
    return [{"question_id": name, "answer_type": kind, field: value} for name, kind, field, value in (
        ("investment_horizon_months", "number", "number_value", months),
        ("liquidity_need", "choice", "choice_codes", liquidity and [liquidity]),
        ("preferred_risk", "choice", "choice_codes", preferred and [preferred]),
    ) if value]


def test_a_n01_a_short_horizon_or_unmet_liquidity_changes_the_conclusion(desk):
    """The catalog owner states the requirement. The customer states the horizon. No threshold is assumed."""
    desk.offer("model-a", min_horizon_months=6, liquidity_needs=frozenset({"low", "medium"}))
    desk.facts()
    desk.world.tick()
    unanswered = desk.staff()
    assert rows(unanswered) == {"model-a": ("needs_review", "horizon_not_provided")}
    assert desk.member()["candidates"] == []
    for answers, expected in (
        (horizon("12", None), ("needs_review", "liquidity_not_provided")),
        (horizon("5.9", "low"), ("excluded", "horizon_too_short")),
        (horizon("12", "high"), ("excluded", "liquidity_mismatch")),
        (horizon("6", "low"), ("eligible", "meets_versioned_rules")),
    ):
        desk.assess([RESEARCH], answers=answers)
        desk.facts()
        desk.world.tick()
        assert rows(desk.staff()) == {"model-a": expected}
    assert_unchanged(desk, unanswered)


def test_a_n01_eligible_models_follow_the_stated_preference_but_never_skip_a_requirement(desk):
    desk.offer("model-a", "model-b", "model-foreign")
    desk.facts()
    desk.world.tick()
    assert [row["portfolio_ref"] for row in desk.member()["candidates"]] == ["model-a", "model-b"]
    desk.assess([RESEARCH], answers=horizon(preferred="moderate"))
    desk.facts()
    desk.world.tick()
    assert [row["portfolio_ref"] for row in desk.member()["candidates"]] == ["model-b", "model-a"]
    # Preferring a risk outside the limits brings nothing back.
    desk.facts(risks=("low",))
    desk.world.tick()
    assert [row["portfolio_ref"] for row in desk.member()["candidates"]] == ["model-a"]
    assert rows(desk.staff())["model-b"] == ("excluded", "risk_outside_profile")


def test_a_n01_sales_reads_the_available_services_without_any_reason(desk):
    url = f"/api/v1/customers/{desk.customer}/available-services"
    desk.offer("model-a", "model-b", "model-foreign")
    desk.facts()
    desk.world.tick()
    assert desk.staff()["state"] == "eligible"
    body = desk.read(url, "sales")
    assert body["state"] == "available" and body["selected_portfolio_refs"] == []
    assert [row["portfolio_ref"] for row in body["services"]] == ["model-a", "model-b"]
    assert not any(word in str(body) for word in ("model-foreign", "restricted", "risk", "reason", desk.assessment))
    chosen = desk.select("model-a")
    assert chosen.status_code == 200 and desk.read(url, "sales")["selected_portfolio_refs"] == ["model-a"]
    desk.facts(risks=())
    desk.world.tick()
    assert desk.read(url, "sales")["state"] == "pending" and desk.read(url, "sales")["services"] == []
    for actor in ("member-a", REVIEWER, "cms-operator"):
        refused(desk.client.get(url, headers=auth(actor)), 403, "matching_sales_required")
    refused(desk.client.get(url.replace(desk.customer, str(uuid4())), headers=auth("sales")), 404, "matching_subject_not_found")
    # Reading the services gives sales no other view and no command.
    refused(desk.client.get(desk.path + "/clarification", headers=auth("sales")), 403, "matching_staff_required")


def instants(value):
    """Every time in a response, whatever field carries it."""
    if isinstance(value, dict):
        return set().union(*map(instants, value.values()))
    if isinstance(value, list):
        return set().union(*map(instants, value))
    try:
        found = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return set()
    return {found} if found.tzinfo else set()


def test_a_n01_the_reviewer_sees_the_saved_deadline(desk):
    desk.offer("model-a")
    desk.facts()
    desk.world.tick()
    workspace, _, _ = desk.saved()
    deadline = workspace.runs[-1].decision.profile_valid_until
    assert deadline is not None
    assert deadline in instants(desk.case()["profile_valid_until"])


def test_a_n01_the_reviewer_sees_when_the_profile_changed(desk):
    row = desk.assess([RESEARCH])
    desk.offer("model-a")
    desk.facts()
    desk.world.tick()
    kyc = desk.read(f"/api/v1/kyc-submissions/{desk.active['kyc_submission_id']}", "kyc-reviewer")
    first = desk.case()
    assert instants(first["profile_updated_at"]) == {max(instants([row["assessed_at"], kyc["reviewed_at"]]))}
    # An earlier evaluation keeps the times of the Profile it used.
    desk.assess([RESEARCH], days=90)
    desk.facts()
    desk.world.tick()
    latest = desk.case()
    assert latest["profile_updated_at"] > first["profile_updated_at"]
    assert latest["profile_valid_until"] < first["profile_valid_until"]
    old = desk.case(first["evaluation_version"])
    assert [old[name] for name in ("profile_updated_at", "profile_valid_until")] == [
        first[name] for name in ("profile_updated_at", "profile_valid_until")]
    assert old["allowed_actions"] == [] and old["progress"] is None


# ---- UC-03-B ----------------------------------------------------------------


def no_match(desk):
    """Every model on sale is excluded, each for a different reason."""
    desk.offer("model-b", "model-foreign", "model-paused")
    desk.facts(risks=("low",))
    desk.world.tick()
    view = desk.staff()
    assert (view["state"], view["reason"], view["stale"]) == ("no_match", "no_eligible_listing", False)
    return view


@pytest.mark.parametrize("action", ["evaluate", "request_clarification", "confirm_no_match"])
def test_original_receipt_after_assessment_change_never_writes_to_new_case(desk, action):
    first = no_match(desk)
    version = first["version"]
    original_run = first["evaluation_version"]
    key = "portfolio-matching:" + str(uuid4())
    url = desk.path + ("/clarification" if action == "confirm_no_match" else "/evaluations")
    body = {"action": action}
    if action == "confirm_no_match":
        body["reason"] = "限原評估的合成判斷"
    if action == "evaluate":
        # A newer M03 assessment exists, but the worker hasn't refreshed matching yet.
        desk.deny(RESEARCH, deliver=False)
        old = desk.staff()
        assert old["stale"] and old["assessment_ref"] == first["assessment_ref"] and old["version"] == version
    before, audits, events = desk.saved()
    issued = desk.send(url, body, version=version, key=key)
    assert issued.status_code == 200 and issued.headers["Idempotency-Replayed"] == "false"
    after, written, emitted = desk.saved()
    assert len(after.receipts) == len(before.receipts) + 1
    assert len(after.activity) == len(before.activity) + 1
    assert len(after.runs) == len(before.runs) + (action == "evaluate")
    assert len(after.clarifications) == len(before.clarifications) + (action == "request_clarification")
    assert len(after.judgements) == len(before.judgements) + (action == "confirm_no_match")
    assert len(written) == len(audits) + 1 and len(emitted) == len(events) + 1
    assert written[-1].correlation_id == emitted[-1].correlation_id == issued.headers["X-Correlation-Id"]
    if action != "evaluate":
        desk.deny(RESEARCH)
    latest = desk.staff()
    assert latest["assessment_ref"] == desk.assessment != first["assessment_ref"]
    assert latest["evaluation_version"] == original_run + 1 and latest["version"] > version
    assert not latest["clarification_requested"]
    assert_unchanged(desk, first)
    committed = desk.saved()
    # A lost response can be checked only by the original reviewer and original command.
    assert desk.send(url, body, version=version, key=key, actor="sales").status_code == 403
    replay = desk.send(url, body, version=version, key=key)
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == issued.json()
    # A command that never arrived has no receipt. Its original version cannot write to B.
    refused(desk.send(url, body, version=version), 412, "matching_version_conflict")
    assert desk.saved() == committed and desk.staff() == latest
    assert_unchanged(desk, first)


def test_b_n01_no_match_stays_until_the_facts_change_and_a_correction_is_no_guarantee(desk):
    before = desk.business()
    first = no_match(desk)
    assert rows(first) == {
        "model-b": ("excluded", "risk_outside_profile"), "model-foreign": ("excluded", "market_restricted"),
        "model-paused": ("excluded", "listing_unavailable"),
    }
    member = desk.member()
    assert (member["state"], member["candidates"], member["handoff_id"]) == ("no_match", [], None)
    refused(desk.select("model-b"), 409, "matching_selection_ineligible")
    assert desk.counts(first["cohort"]) == (0, 1)

    # Running it again is recorded, but the same facts give no new result.
    _, audits, events = desk.saved()
    repeated = desk.command({"action": "evaluate"}, key="same-facts")
    assert repeated.status_code == 200 and repeated.json()["evaluation_version"] == first["evaluation_version"]
    workspace, after, recorded = desk.saved()
    assert (len(after), len(recorded)) == (len(audits) + 1, len(events) + 1)
    assert after[-1].actor_id == desk.seeder.actor(REVIEWER) and after[-1].reason_code == "evaluate"
    assert desk.staff()["evaluation_version"] == len(workspace.runs) == first["evaluation_version"]

    # The customer corrects an answer on the website. The first correction does not help.
    original = desk.read(f"/api/v1/suitability-assessments/{desk.assessment}")
    desk.assess([RESEARCH], risk="low")
    desk.facts(risks=("low",), markets=("US", "JP"))
    desk.world.tick()
    second = desk.staff()
    assert second["state"] == "no_match" and second["evaluation_version"] > first["evaluation_version"]
    desk.assess([RESEARCH])
    desk.facts()
    desk.world.tick()
    third = desk.staff()
    assert third["state"] == "eligible" and rows(third)["model-b"] == ("eligible", "meets_versioned_rules")
    assert len({view["assessment_ref"] for view in (first, second, third)}) == 3
    assert_unchanged(desk, first, second)
    assert desk.read(f"/api/v1/suitability-assessments/{original['id']}") == original
    assert desk.counts(first["cohort"]) == (1, 1)
    # Neither the No Match nor the later match is a sale.
    assert desk.business() == before


def test_b_e01_nobody_can_force_a_match_and_only_an_approved_change_leads_to_a_new_result(desk):
    first = no_match(desk)
    before, saved = desk.business(), desk.saved()
    for actor in ("sales", "sales-supervisor", "product-operator", "cms-supervisor", "suitability-authorizer", "member-a"):
        refused(desk.command({"action": "evaluate"}, actor=actor), 403, "matching_staff_required")
    for body in ({"action": "approve"}, {"action": "force_eligible", "portfolio_ref": "model-b"},
                 {"action": "evaluate", "state": "eligible"}, {"action": "evaluate", "allowed_risks": ["moderate"]}):
        refused(desk.command(body), 422, "matching_invalid_action")
    refused(desk.select("model-b"), 409, "matching_selection_ineligible")
    assert desk.saved() == saved and desk.business() == before and desk.staff() == first

    # The catalog owner approves a lower risk for the next version of the same model.
    desk.revise("model-b", risk_level="low")
    before_change = desk.staff()
    assert before_change["stale"] and before_change["reason"] == "evaluation_stale"
    evaluated = desk.command({"action": "evaluate"})
    assert evaluated.status_code == 200 and evaluated.json()["state"] == "eligible"
    assert evaluated.json()["evaluation_version"] == first["evaluation_version"] + 1
    row, = [row for row in evaluated.json()["candidates"] if row["portfolio_ref"] == "model-b"]
    assert (row["state"], row["listing_version"], row["risk_level"]) == ("eligible", 2, "low")
    assert_unchanged(desk, first)


def test_b_e02_a_failed_source_is_not_a_no_match_and_recovery_evaluates_again(desk):
    desk.facts()
    desk.world.tick()
    failed = desk.staff()
    assert (failed["state"], failed["reason"], failed["candidates"]) == ("needs_review", "source_unavailable", [])
    member = desk.member()
    assert member["state"] == "needs_review" and member["candidates"] == []
    refused(desk.select("model-a"), 409, "matching_selection_ineligible")
    # An evaluation that could not be made is in neither side of the rate.
    assert desk.counts(failed["cohort"]) == (0, 0)

    # Data arrives and nothing suits the customer. This is a different, valid answer.
    desk.offer("model-paused")
    evaluated = desk.command({"action": "evaluate"})
    assert evaluated.status_code == 200
    unsuitable = desk.staff()
    assert (unsuitable["state"], unsuitable["reason"]) == ("no_match", "no_eligible_listing")
    assert rows(unsuitable) == {"model-paused": ("excluded", "listing_unavailable")}
    assert desk.member()["state"] == "no_match" and desk.counts(failed["cohort"]) == (0, 1)

    # The source fails again. The earlier No Match does not stand in for the current answer.
    desk.inputs.set_catalog(None, None)
    assert desk.staff()["stale"] and desk.member()["state"] == "needs_review"
    desk.world.tick()
    again = desk.staff()
    assert (again["state"], again["reason"]) == ("needs_review", "source_unavailable")
    assert not again["stale"] and again["history"][0]["evaluation_version"] == again["evaluation_version"]
    assert [run["state"] for run in again["history"][:2]] == ["needs_review", "no_match"]

    desk.offer("model-a", "model-paused")
    assert desk.staff()["stale"]
    recovered = desk.command({"action": "evaluate"}, key="after-recovery")
    assert recovered.status_code == 200 and recovered.json()["state"] == "eligible"
    assert desk.counts(failed["cohort"]) == (1, 1)
    assert_unchanged(desk, failed, unsuitable, again)
    _, audits, _ = desk.saved()
    assert audits[-1].correlation_id == recovered.headers["X-Correlation-Id"]
    assert audits[-1].aggregate_version == recovered.json()["version"]


def test_b_n01_gap_a_disputed_no_match_can_be_clarified(desk):
    first = no_match(desk)
    response = desk.command({"action": "request_clarification"})
    assert desk.staff()["evaluation_version"] == first["evaluation_version"]
    assert response.status_code == 200, response.json().get("code")


def recorded(desk, action, view, **extra):
    """The judgement is accepted once and can be read again. The rule result and the business are untouched."""
    before, (_, audits, events) = desk.business(), desk.saved()
    version = desk.staff()["version"]
    response = desk.judge(action, version=version, key=f"judge-{action}", **extra)
    assert response.status_code == 200, response.text
    current = desk.staff()
    assert (current["evaluation_version"], rows(current)) == (view["evaluation_version"], rows(view))
    assert_unchanged_run(desk, view)
    row = desk.case()["judgements"][0]
    assert (row["action"], row["reason"], row["actor_id"]) == (action, "合成專業判斷理由", desk.seeder.actor(REVIEWER))
    _, audits_after, events_after = saved = desk.saved()
    audit, = audits_after[len(audits):]
    event, = events_after[len(events):]
    assert (audit.reason_code, audit.aggregate_version) == (action, version + 1) == (action, current["version"])
    assert event.payload["action"] == action and "合成專業判斷理由" not in str(event.payload)
    replay = desk.judge(action, version=version, key=f"judge-{action}", **extra)
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == response.json()
    assert desk.saved() == saved and desk.business() == before
    refused(desk.judge(action, version=version, key="another-key", **extra), 412, "matching_version_conflict")
    return response.json()


def assert_unchanged_run(desk, view):
    """The stored run itself, which a later judgement must never rewrite."""
    run = desk.saved()[0].runs[view["evaluation_version"] - 1]
    assert (run.decision.state, run.decision.reason) == (view["state"], view["reason"])


def test_b_n01_the_reviewer_can_confirm_that_nothing_is_suitable(desk):
    view = no_match(desk)
    assert desk.case()["progress"] == "clarifiable"
    assert recorded(desk, "confirm_no_match", view)["progress"] == "no_match_confirmed"
    assert desk.staff()["state"] == "no_match" and desk.member()["candidates"] == []
    # New facts start again. The confirmation stays with the evaluation it judged.
    desk.facts()
    desk.world.tick()
    case = desk.case()
    assert desk.staff()["state"] == "eligible" and case["progress"] is None
    assert [row["evaluation_version"] for row in case["judgements"]] == [view["evaluation_version"]]


def test_b_n01_a_judgement_is_refused_when_it_does_not_fit_or_is_not_authorized(desk):
    desk.offer("model-a")
    desk.facts()
    desk.world.tick()
    assert desk.staff()["state"] == "eligible" and "confirm_no_match" not in desk.case()["allowed_actions"]
    saved = desk.saved()
    for action in ("confirm_no_match", "report_source_failure", "explain", "request_correction"):
        refused(desk.judge(action), 409, "matching_judgement_unavailable")
    no_match(desk)
    saved = desk.saved()
    for actor in ("sales", "sales-supervisor", "product-operator", "cms-operator", "suitability-authorizer", "member-a"):
        refused(desk.judge("confirm_no_match", actor=actor), 403, "matching_staff_required")
    for reason in ("", "   ", "長" * 1001, None, 7):
        refused(desk.judge("confirm_no_match", reason), 422, "matching_invalid_judgement")
    refused(desk.judge("confirm_no_match", state="eligible"), 422, "matching_invalid_judgement")
    for action in ("approve", "force_eligible", "evaluate", None, ["explain"]):
        refused(desk.judge(action), 422, "matching_invalid_action")
    assert desk.saved() == saved
    desk.facts()
    refused(desk.judge("confirm_no_match"), 409, "matching_clarification_unavailable")
    assert desk.saved()[0].judgements == []


def test_b_n01_an_explanation_cannot_lift_a_requirement(desk):
    view = no_match(desk)
    assert recorded(desk, "explain", view)["progress"] == "rule_conflict"
    evaluated = desk.command({"action": "evaluate"})
    assert evaluated.json()["state"] == "no_match" and evaluated.json()["evaluation_version"] == view["evaluation_version"]
    refused(desk.select("model-b"), 409, "matching_selection_ineligible")


def test_b_n01_a_requested_correction_reaches_the_operator_then_the_customer_then_the_reviewer(desk, monkeypatch):
    view = no_match(desk)
    assert desk.case()["website_corrections"] == [] and desk.work("cms-operator") == []
    assert recorded(desk, "request_correction", view)["progress"] == "correction_pending"
    # Nobody has asked the customer yet. The operator who can do so sees the case and the reason.
    item, = desk.work("cms-operator")
    assert item["open_path"] == f"/customers/{desk.customer}?registrations"
    assert "合成專業判斷理由" in item["reason"] and "問卷版本" in item["next_step"]
    for actor in (REVIEWER, "contract-operator", "sales", "kyc-reviewer"):
        assert desk.work(actor) == []

    receipt = str(uuid4())
    version = desk.register(receipt, 1, "甲")
    # A request about another matter asks nothing about this evaluation.
    asked = desk.ask(receipt, version, "attachments")
    assert asked.status_code == 202, asked.text
    case = desk.case()
    assert case["progress"] == "correction_pending" and case["website_corrections"][0]["related"] is False
    assert "請先查原要求" in desk.work("cms-operator")[0]["next_step"]

    receipt = str(uuid4())
    asked = desk.ask(receipt, desk.register(receipt, 1, "乙"), "answers_version")
    assert asked.status_code == 202, asked.text
    case = desk.case()
    correction = case["website_corrections"][0]
    assert (correction["id"], correction["related"], correction["last_reply_at"]) == (asked.json()["id"], True, None)
    assert case["progress"] == "waiting_customer" and "合成答案" not in str(case)
    assert desk.work("cms-operator") == desk.work(REVIEWER) == []

    # The reply comes back to the same case. It is not used until the reviewer assesses the new answers.
    desk.register(receipt, 2, "丙")
    desk.world.tick()
    case = desk.case()
    assert case["progress"] == "customer_replied" and case["website_corrections"][0]["last_reply_at"]
    assert desk.staff()["evaluation_version"] == view["evaluation_version"]
    item, = desk.work(REVIEWER)
    assert item["open_path"] == f"/suitability/assessments/{desk.assessment}" and desk.work("cms-operator") == []
    desk.assess([RESEARCH], risk="low")
    desk.facts(risks=("low",))
    desk.world.tick()
    assert desk.staff()["state"] == "no_match" and desk.case()["progress"] == "clarifiable"
    assert desk.work(REVIEWER) == desk.work("cms-operator") == []

    # An unavailable correction source is unknown, not an empty list.
    def timeout(*subject):
        raise TimeoutError("synthetic")

    monkeypatch.setattr(desk.inputs, "website_corrections", timeout)
    case = desk.case()
    assert case["website_corrections"] is None and case["profile_valid_until"]
    assert desk.judge("request_correction").json()["progress"] == "correction_unverified"
    assert "先到本戶收件確認" in desk.work("cms-operator")[0]["next_step"]


def test_the_reply_opens_the_receipts_when_there_is_no_assessment_page():
    row = {"kind": "reply", "customer_id": "c-1", "evaluation_version": 1}
    paths = [item.open_path for item in MATCHING_SOURCE.project(
        {"tenant_id": "t-1", "items": [row | {"assessment_ref": "a-1"}, row | {"assessment_ref": None}]})]
    assert paths == ["/suitability/assessments/a-1", "/customers/c-1?registrations"]


def test_b_n01_only_a_related_open_correction_waits_for_the_customer(desk):
    no_match(desk)
    receipt = str(uuid4())
    version = desk.register(receipt, 1, "甲")
    assert desk.ask(receipt, version, "identity_document").status_code == 202
    assert desk.case()["progress"] == "clarifiable"
    receipt = str(uuid4())
    # The operator may also ask first. No judgement is needed for the case to wait.
    assert desk.ask(receipt, desk.register(receipt, 1, "乙"), "identity_document", "risk_tolerance").status_code == 202
    assert desk.case()["progress"] == "waiting_customer"


def test_b_n01_a_requested_correction_survives_a_catalog_change_but_not_a_later_judgement(desk):
    first = no_match(desk)
    assert desk.judge("request_correction").status_code == 200
    desk.revise("model-b", description="新版合成說明")
    desk.world.tick()
    assert desk.staff()["evaluation_version"] == first["evaluation_version"] + 1
    assert desk.case()["progress"] == "correction_pending" and len(desk.work("cms-operator")) == 1
    assert desk.judge("confirm_no_match").json()["progress"] == "no_match_confirmed"
    assert desk.work("cms-operator") == []
    desk.revise("model-b", description="再新版合成說明")
    desk.world.tick()
    assert desk.case()["progress"] == "clarifiable" and desk.work("cms-operator") == []


def test_b_n01_the_reviewer_sees_the_answer_next_to_the_requirement_it_failed(desk):
    """Three months may be a typing error or the truth. The code alone cannot tell the reviewer which."""
    desk.offer("model-a", min_horizon_months=12, liquidity_needs=frozenset({"medium", "low"}))
    desk.facts()
    desk.assess([RESEARCH], answers=horizon("3", "high", "low"))
    desk.facts()
    desk.world.tick()
    first = desk.staff()
    assert rows(first) == {"model-a": ("excluded", "horizon_too_short")}
    before = desk.case()
    assert before["requirements"] == [
        {"portfolio_ref": "model-a", "min_horizon_months": 12, "liquidity_needs": ["low", "medium"]}]
    answers = before["customer_profile"]
    assert {name: answers[name] for name in answers if name != "assessed_at"} == {
        "risk_tolerance": "medium", "horizon_months": 3, "liquidity_need": "high", "preferred_risk": "low",
        "allowed_risks": ["low", "moderate"], "restricted_markets": ["US"], "denied_services": None}

    # The customer corrects the answer and the catalog owner changes the requirement. The old run keeps both.
    desk.revise("model-a", min_horizon_months=6)
    desk.assess([RESEARCH], answers=horizon("24", "low"))
    desk.facts(markets=())
    desk.world.tick()
    current = desk.case()
    assert (current["customer_profile"]["horizon_months"], current["requirements"][0]["min_horizon_months"]) == (24, 6)
    assert current["customer_profile"]["preferred_risk"] is None and current["customer_profile"]["restricted_markets"] == []
    old = desk.case(first["evaluation_version"])
    assert old["customer_profile"] == answers and old["requirements"] == before["requirements"]
    # Neither the member's list nor the sales view carries the answers or the requirement.
    for body in (desk.member(), desk.read(f"/api/v1/customers/{desk.customer}/available-services", "sales")):
        assert not any(word in str(body) for word in ("horizon", "liquidity", "tolerance", "customer_profile"))


def test_b_e01_a_rule_review_can_be_proposed_without_changing_the_result(desk):
    view = no_match(desk)
    assert recorded(desk, "propose_rule_review", view)["progress"] == "clarifiable"
    refused(desk.select("model-b"), 409, "matching_selection_ineligible")


def test_b_e02_gap_a_source_timeout_is_reported_as_unavailable(desk, monkeypatch):
    desk.offer("model-a")
    desk.facts()
    desk.world.tick()
    assert desk.staff()["state"] == "eligible"

    def timeout(*subject):
        raise TimeoutError("synthetic source timeout")

    monkeypatch.setattr(desk.inputs, "read", timeout)
    response = TestClient(desk.client.app, raise_server_exceptions=False).get(desk.path, headers=auth(REVIEWER))
    assert response.status_code == 503, response.status_code


def test_b_e02_a_no_match_caused_by_a_failed_sync_leaves_the_denominator(desk):
    desk.facts()
    desk.inputs.set_catalog((), ())  # A failed sync first looked like an empty catalog.
    desk.world.tick()
    wrong = desk.staff()
    assert wrong["state"] == "no_match" and desk.counts(wrong["cohort"]) == (0, 1)
    assert recorded(desk, "report_source_failure", wrong)["progress"] == "source_failed"
    shown, member = desk.staff(), desk.member()
    assert (shown["state"], shown["reason"]) == ("needs_review", "source_unavailable")
    assert not shown["stale"] and shown["history"][0]["evaluation_version"] == shown["evaluation_version"]
    assert shown["history"][0]["state"] == "no_match"
    assert (member["state"], member["candidates"]) == ("needs_review", [])
    assert desk.counts(wrong["cohort"]) == (0, 0)
    assert desk.case()["allowed_actions"] == []
    # The background worker sees the same data and must not bring the No Match back.
    desk.world.tick()
    assert desk.staff() == shown

    # The source confirms that the catalog really is empty. Only an explicit evaluation counts again.
    confirmed = desk.command({"action": "evaluate"})
    assert confirmed.json()["state"] == "no_match"
    assert confirmed.json()["evaluation_version"] == wrong["evaluation_version"] + 1
    assert desk.counts(wrong["cohort"]) == (0, 1)
    assert_unchanged_run(desk, wrong)
    desk.offer("model-a")
    desk.world.tick()
    assert desk.staff()["state"] == "eligible" and desk.counts(wrong["cohort"]) == (1, 1)


def test_b_n01_the_statistics_explain_why_nothing_matched(desk):
    view = no_match(desk)
    body = desk.read(METRICS, cohort=view["cohort"])
    assert body["evaluated_members"] == 1 and body["matched_members"] == 0
    assert body["no_match_reasons"] == [
        {"reason": reason, "members": 1} for reason in sorted({reason for _, reason in rows(view).values()})]
    desk.facts()
    desk.world.tick()
    assert desk.staff()["state"] == "eligible"
    assert desk.read(METRICS, cohort=view["cohort"])["no_match_reasons"] == []


# ---- UC-03-C ----------------------------------------------------------------


def test_c_n01_a_model_risk_change_only_affects_that_model_and_keeps_the_history(subscribable):
    desk = subscribable
    old = desk.staff()
    chosen = desk.select("model-b").json()
    before = desk.business()
    active = desk.services()
    assert active == {(desk.active["contract_id"], RESEARCH): "active"}
    _, audits, events = desk.saved()

    desk.revise("model-b", risk_level="high")
    desk.world.tick()
    current = desk.staff()
    assert current["evaluation_version"] == old["evaluation_version"] + 1 and not current["stale"]
    changed = {ref for ref, row in rows(current).items() if row != rows(old)[ref]}
    assert changed == {"model-b"} and rows(current)["model-b"] == ("excluded", "risk_outside_profile")
    assert_unchanged(desk, old)
    saved = desk.saved()
    audit, = saved[1][len(audits):]
    event, = saved[2][len(events):]
    assert (audit.reason_code, audit.aggregate_version) == ("refresh", current["version"])
    assert event.payload["evaluation_version"] == current["evaluation_version"]
    desk.world.tick()
    assert desk.saved() == saved

    # The old choice starts nothing new. The running service goes on.
    assert desk.member()["handoff_id"] is None
    refused(desk.checkout(chosen["handoff_id"]), 409, "match_handoff_unavailable")
    assert desk.business() == before and desk.services() == active
    created = desk.checkout(desk.select("model-a").json()["handoff_id"])
    assert created.status_code == 201, created.text
    assert created.json()["evaluation_version"] == current["evaluation_version"]
    assert created.json()["application_id"] not in before[0]
    assert desk.business()[1] == before[1] and desk.services() == active


def test_c_e01_an_overdue_profile_pauses_new_choices_but_not_the_running_service(subscribable):
    desk = subscribable
    old = desk.staff()
    handoff = desk.select("model-a").json()["handoff_id"]
    before, active = desk.business(), desk.services()
    due = desk.saved()[0].runs[-1].decision.profile_valid_until

    desk.matching.clock = lambda: due
    assert desk.staff()["stale"]
    desk.world.tick()
    overdue = desk.staff()
    assert (overdue["state"], overdue["reason"]) == ("needs_review", "profile_expired_or_incomplete")
    member = desk.member()
    assert (member["state"], member["candidates"], member["handoff_id"]) == ("needs_review", [], None)
    refused(desk.select("model-a"), 409, "matching_selection_ineligible")
    refused(desk.checkout(handoff), 409, "match_handoff_unavailable")
    # The member can still read which service continues.
    assert desk.business() == before
    assert desk.services() == active == {(desk.active["contract_id"], RESEARCH): "active"}
    assert_unchanged(desk, old)

    # New answers restore the match, never the old choice.
    desk.assess([RESEARCH, MODEL_SIGNAL_SUBSCRIPTION], days=300)
    desk.facts()
    current = desk.inputs.read(desk.world.tenant_id, desk.customer)
    desk.inputs.set_catalog([replace(row, risk_as_of=due) for row in current.listings],
                            [replace(row, valid_until=due + timedelta(days=30)) for row in current.offers])
    desk.world.tick()
    recovered = desk.staff()
    assert recovered["state"] == "eligible" and recovered["assessment_ref"] == desk.assessment
    assert desk.member()["handoff_id"] is None
    refused(desk.checkout(handoff), 409, "match_handoff_unavailable")
    assert_unchanged(desk, old, overdue)


def review_kyc(desk, application, signature):
    """The member files KYC for a second application and the reviewer approves it."""
    s = desk.seeder
    current = s.call("cms-operator", "GET", f"/applications/{application}")
    filed = s.call("member-a", "POST", f"/applications/{application}/kyc-submissions",
                   {"form_version": "m03-kyc-form-v1", "customer_signature_id": signature}, etag=current.etag)
    url = f"/kyc-submissions/{filed.body['id']}"
    identity = s.asset(f"identity document {application}", content="synthetic identity document",
                       customer_id=desk.customer, classification="customer_confidential")
    upload = s.call("member-a", "POST", url + "/document-uploads", {
        "document_type": "identity_front", "filename_extension": "png", "media_type": "image/png",
        "size_bytes": 20480, "sha256": identity.sha256,
    }, etag=filed.etag)
    s.world.tick()  # The document scan marks the upload clean.
    submitted = s.call("member-a", "POST", url + "/submit", {
        "form_version": "m03-kyc-form-v1", "document_ids": [upload.body["asset_id"]],
        "declaration_consent_id": _consent(s, desk.customer, "suitability_declaration", f"kyc {application}"),
        "answers": [{"question_id": "occupation", "answer_type": "text", "text_value": "工程師"},
                    {"question_id": "identity_basis", "answer_type": "choice", "choice_codes": ["national_id"]}],
    }, etag=upload.etag)
    s.call("kyc-reviewer", "POST", url + "/decision", {
        "decision": "approve", "identity_verification_method": "manual_document_review",
        "verification_evidence_ids": [upload.body["asset_id"]], "reason_code": "evidence_confirmed",
        "next_review_due_at": iso(desk.now + timedelta(days=365)),
    }, etag=submitted.etag)
    return filed.body["id"]


def test_c_e02_an_unsuitable_upgrade_is_refused_and_the_original_service_continues(platform):
    upgrade = model_checkout(platform, ["model-b"])
    desk = Desk(platform)
    application = upgrade["application_id"]
    signature = sign(desk.seeder, desk.customer, upgrade)
    kyc = review_kyc(desk, application, signature)
    original = desk.read(f"/api/v1/suitability-assessments/{desk.assessment}")
    before, active, eligible = desk.business(), desk.services(), desk.staff()
    assert upgrade["preceding_contract_id"] == desk.active["contract_id"] and eligible["state"] == "eligible"

    denied = desk.assess([MODEL_SIGNAL_SUBSCRIPTION, HIGH_RISK], "not_suitable", "low", application=application, kyc=kyc)
    current = desk.staff()
    assert (current["state"], current["reason"]) == ("no_match", "suitability_denied")
    assert current["assessment_ref"] == denied["id"] and current["candidates"] == []
    refused(desk.select("model-b"), 409, "matching_selection_ineligible")
    # The original answers, contract and service are judged on their own.
    desk.recheck()
    assert desk.read(f"/api/v1/suitability-assessments/{original['id']}") == original
    assert desk.business() == before and desk.services() == active
    assert active == {(desk.active["contract_id"], RESEARCH): "active"}
    assert_unchanged(desk, eligible)

    # Without new facts, asking again gives the same denial.
    repeated = desk.command({"action": "evaluate"})
    assert repeated.status_code == 200 and repeated.json()["evaluation_version"] == current["evaluation_version"]


def reevaluated(desk):
    """The risk of model-b changes, so the second evaluation differs from the first."""
    old = desk.staff()
    desk.revise("model-b", risk_level="high")
    desk.world.tick()
    return old, desk.staff()


def impact(desk, old, new, **options):
    return desk.client.get(desk.path + "/contract-impact", headers=auth(options.get("actor", REVIEWER)), params={
        "previous_version": old["evaluation_version"], "current_version": new["evaluation_version"]})


def test_c_n01_the_contract_source_is_connected(subscribable):
    desk = subscribable
    old, new = reevaluated(desk)
    body = impact(desk, old, new).json()
    assert [row["portfolio_ref"] for row in body["portfolios"] if row["changed"]] == ["model-b"]
    assert (body["status"], body["reason"]) == ("known", None)
    # The original contract sells research only. No model result says anything about it.
    contract, = body["other_contracts"]["items"]
    assert (contract["id"], contract["status"], contract["service_codes"], contract["follow_up"]) == (
        desk.active["contract_id"], "effective", [RESEARCH], "own_terms_review")
    assert all(body[name]["count"] == 0 for name in (
        "affected_contracts", "unaffected_contracts", "ended_contracts", "upgrade_requests"))


def test_c_n01_an_open_upgrade_is_reported_apart_from_the_original_contract(platform):
    upgrade = model_checkout(platform, ["model-b"])
    desk = Desk(platform)
    body = impact(desk, *reevaluated(desk)).json()
    requested, = body["upgrade_requests"]["items"]
    assert (requested["id"], requested["preceding_contract_id"]) == (upgrade["application_id"], desk.active["contract_id"])
    assert requested["portfolios"][0]["follow_up"] == "upgrade_not_supported"
    assert [row["id"] for row in body["other_contracts"]["items"]] == [desk.active["contract_id"]]


def test_c_n01_a_handling_can_be_proposed_and_changes_no_contract(subscribable, monkeypatch):
    desk = subscribable
    contract = {"contract_id": desk.active["contract_id"], "handling": "continue"}
    _, view = reevaluated(desk)
    active = desk.services()
    recorded(desk, "propose_service_handling", view, **contract)
    row = desk.case()["judgements"][0]
    assert (row["contract_id"], row["handling"]) == (desk.active["contract_id"], "continue")
    assert desk.services() == active
    # The contract operator receives the proposal with its reason, and nobody else does.
    item, = desk.work("contract-operator")
    assert item["open_path"] == f"/contracts/{desk.active['contract_id']}" and "續行原服務" in item["title"]
    assert "合成專業判斷理由" in item["reason"] and "較新評估" not in item["reason"]
    for actor in (REVIEWER, "cms-operator", "sales", "company-acceptor"):
        assert desk.work(actor) == []

    saved = desk.saved()
    refused(desk.judge("propose_service_handling", **{**contract, "contract_id": str(uuid4())}),
            409, "matching_contract_not_in_force")
    for bad in ({"handling": "sell"}, {"handling": None}, {"contract_id": "x"}, {"contract_id": None}):
        refused(desk.judge("propose_service_handling", **{**contract, **bad}), 422, "matching_invalid_judgement")

    def timeout(request):
        raise TimeoutError("synthetic")

    version = view["version"]
    monkeypatch.setattr(desk.matching.contract_links, "read", timeout)
    refused(desk.judge("propose_service_handling", **contract), 503, "matching_contract_unverified")
    # The first command already succeeded. Its receipt does not need the contract source.
    replay = desk.judge("propose_service_handling", version=version, key="judge-propose_service_handling", **contract)
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert desk.saved() == saved


def test_c_n01_a_terminated_contract_cannot_be_continued(subscribable):
    desk = subscribable
    reevaluated(desk)
    ended = desk.terminate_active_contract()
    assert ended.status_code == 200, ended.text
    refused(desk.judge("propose_service_handling", contract_id=desk.active["contract_id"], handling="continue"),
            409, "matching_contract_not_in_force")


def test_c_n01_a_denial_for_another_service_leaves_the_running_one_active(desk):
    running = {(desk.active["contract_id"], RESEARCH): "active"}
    assert desk.services() == running
    desk.assess([HIGH_RISK], "not_suitable", "low")
    desk.recheck()
    assert desk.services() == running
    # Assessed together, the rule still denies only the upgrade.
    desk.assess([RESEARCH, HIGH_RISK], "not_suitable", "low")
    desk.world.tick()
    assert desk.services() == running
    desk.recheck()
    assert desk.services() == running
    assert desk.case()["customer_profile"]["denied_services"] == [HIGH_RISK]


@pytest.mark.parametrize("services, decision, risk", [
    ([HIGH_RISK], "not_suitable", "low"),
    ([RESEARCH, HIGH_RISK], "not_suitable", "low"),
    ([HIGH_RISK], "suitable", "medium"),
])
def test_c_n01_assessing_an_upgrade_after_a_kyc_refresh_leaves_the_running_service_active(desk, services, decision, risk):
    """The refresh makes the running service due for reassessment. Only its own assessment may change it."""
    running, gate = {(desk.active["contract_id"], RESEARCH): "active"}, desk.suitability()
    assert gate.state == "suitable"
    desk.refresh_kyc()
    desk.recheck()
    after_refresh = desk.suitability()
    assert desk.services() == running
    assert after_refresh.reassessment_due_services == frozenset({RESEARCH.lower()})
    assert (after_refresh.assessment_id, after_refresh.state, after_refresh.denied_services) == (
        gate.assessment_id, gate.state, gate.denied_services,
    )
    desk.assess(services, decision, risk)
    desk.world.tick()
    desk.recheck()
    assert (desk.services(), desk.suitability()) == (running, after_refresh)
    # Its own assessment still does.
    desk.assess([RESEARCH])
    desk.world.tick()
    desk.recheck()
    assert desk.services() == running
    assert (desk.suitability().state, desk.suitability().assessment_id) == ("suitable", desk.assessment)
    assert desk.suitability().reassessment_due_services == frozenset()
    desk.deny(RESEARCH)
    assert (desk.suitability().state, set(desk.services().values())) == ("not_suitable", {"suspended"})


def test_c_n01_a_kyc_refresh_before_the_assessment_is_delivered_leaves_the_running_service_active(desk, monkeypatch):
    with monkeypatch.context() as held:
        held.setattr(desk.world, "relay", lambda **_: 0)
        desk.assess([RESEARCH])
        desk.refresh_kyc(delivered=False)
        assert desk.suitability().assessment_id != desk.assessment
    desk.world.tick()
    desk.recheck()
    assert (desk.suitability().state, desk.suitability().assessment_id) == ("suitable", desk.assessment)
    assert set(desk.services().values()) == {"active"}


@pytest.mark.parametrize("services", [[RESEARCH], [RESEARCH, HIGH_RISK]])
def test_c_n01_a_denial_that_no_rule_ties_to_a_service_stops_every_service_it_covers(desk, services):
    """The assessment has one decision and the rule explains none of it, so it counts for all its services."""
    desk.deny(*services)
    assert set(desk.services().values()) == {"suspended"}
    assert desk.case()["customer_profile"]["denied_services"] is None


def test_c_n01_gap_a_service_resumes_once_the_customer_is_suitable_again(desk):
    desk.deny(RESEARCH)
    assert set(desk.services().values()) == {"suspended"}
    desk.assess([RESEARCH])
    desk.recheck()
    services = desk.services()
    assert set(services.values()) == {"active"}, services


def test_c_e01_gap_the_member_is_told_when_the_profile_is_overdue(subscribable):
    desk = subscribable
    seen = {event["event_id"] for event in desk.world.events}
    desk.matching.clock = lambda: desk.now + timedelta(days=200)
    desk.world.tick()
    assert desk.staff()["reason"] == "profile_expired_or_incomplete"
    kinds = Counter(event["event_type"] for event in desk.world.events if event["event_id"] not in seen)
    assert kinds[RECORDED] == 1
    assert kinds["portfolio_matching.overdue_notice_recorded"] >= 1

    member_notices = desk.read(MEMBER + "/overdue-notices", "member-a")["notices"]
    staff_notices = desk.read(desk.path + "/overdue-notices")["notices"]
    assert len(member_notices) == 1 and len(staff_notices) == 1
    notice = member_notices[0]
    assert notice["state"] == "sent"
    assert notice["suspended_scope"] == "new_matching_recommendations"
    assert notice["continuing_services_known"] is True
    assert notice["continuing_services"] == [RESEARCH]
    assert notice["policy_status"] == "TBD"
    assert staff_notices[0]["continuing_contract_ids"] == [desk.active["contract_id"]]

    provider = desk.world.service("M03", "overdue_notice_provider")
    assert len(provider.sent) == 1
    # Repeating the tick for the same overdue deadline must not send a duplicate notice.
    desk.world.tick()
    assert len(desk.read(MEMBER + "/overdue-notices", "member-a")["notices"]) == 1
    assert len(provider.sent) == 1


def test_c_e01_the_statistics_show_an_overdue_reassessment(subscribable):
    desk = subscribable
    cohort = desk.staff()["cohort"]
    names = ("due_reassessments", "completed_reassessments", "overdue_reassessments", "reassessment_rate")

    def figures():
        body = desk.read(METRICS, cohort=cohort)
        return tuple(body[name] for name in names)

    assert figures() == (0, 0, 0, None)
    due = desk.saved()[0].runs[-1].decision.profile_valid_until
    desk.matching.clock = lambda: due + timedelta(days=1)
    desk.world.tick()
    assert desk.staff()["reason"] == "profile_expired_or_incomplete"
    # An expired Profile is not a new valid conclusion.
    assert figures() == (1, 0, 1, 0)
    desk.assess([RESEARCH, MODEL_SIGNAL_SUBSCRIPTION], days=300)
    desk.facts()
    desk.world.tick()
    assert desk.staff()["state"] != "no_match"


def test_c_e01_a_reassessment_before_the_deadline_counts_as_completed(subscribable):
    desk = subscribable
    cohort = desk.staff()["cohort"]
    due = desk.saved()[0].runs[-1].decision.profile_valid_until
    desk.assess([RESEARCH, MODEL_SIGNAL_SUBSCRIPTION], days=300)
    desk.facts()
    desk.world.tick()
    assert desk.staff()["state"] == "eligible"
    desk.matching.clock = lambda: due
    body = desk.read(METRICS, cohort=cohort)
    assert (body["due_reassessments"], body["completed_reassessments"], body["overdue_reassessments"],
            body["reassessment_rate"]) == (1, 1, 0, 1)
