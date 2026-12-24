"""UC-03-A to C through the assembled application: the cases no earlier matching test covers.

Business state only changes through HTTP requests and the background worker. The store is read, never
written. The customer answers, model catalog, company approval and identities are synthetic sources.
UX5-UC-03-A-N01 and A-E02 are already covered, see the table in ux5-matching-subflow-behavior.md.

A ``product_gap`` test states what the design requires and fails today. Only ``SpecGap`` counts as that
gap, so a broken setup or an unexpected pass fails the suite.
"""
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.synthetic_seed import _consent, iso
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION
from qa.test_ux_v4_matching import MEMBER, METRICS, REVIEWER, auth, catalog, matching_snapshot, staff_path
from qa.test_ux_v4_profile import _asset, _registration
from qa.test_ux_v4_subscriptions import APPLICATIONS, model_checkout, platform, prepare_catalog, sign


RESEARCH = "RESEARCH_ACCESS"
HIGH_RISK = "leveraged_fx"  # The synthetic questionnaire rule only denies this kind of service.
RECORDED = "portfolio_matching.action_recorded"


class SpecGap(AssertionError):
    """The product does not yet do what the design requires."""


def product_gap(number, reason):
    return pytest.mark.xfail(strict=True, raises=SpecGap, reason=f"{number} {reason}")


def required(met, actual):
    if not met:
        raise SpecGap(actual)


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

    def member(self):
        return self.read(MEMBER, "member-a")

    def send(self, url, body, *, version=None, actor=REVIEWER, key=None):
        headers = auth(actor) | {"Idempotency-Key": key or str(uuid4())}
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return self.client.post(url, headers=headers, json=body)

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

    def facts(self, *, risks=("low", "moderate"), markets=("US",)):
        """The synthetic Profile source states the risk and market limits for the current assessment."""
        row = self.read(f"/api/v1/suitability-assessments/{self.assessment}")
        self.inputs.set_profile_facts(self.customer, row["id"], row["version"],
                                      allowed_risks=risks, restricted_markets=markets)

    def offer(self, *refs):
        """Publish these models of the shared synthetic catalog, sold under the approved research package."""
        listings, offers = catalog({"configuration": self.configuration}, self.now)
        self.inputs.set_catalog([row for row in listings if row.portfolio_ref in refs],
                                [row for row in offers if row.portfolio_ref in refs])

    def revise(self, ref, **changes):
        """The catalog owner publishes the next version of one listing, with the same offer."""
        current = self.inputs.read(self.world.tenant_id, self.customer)
        self.inputs.set_catalog(*(
            [replace(row, listing_version=row.listing_version + 1, **extra) if row.portfolio_ref == ref else row
             for row in rows]
            for rows, extra in ((current.listings, changes), (current.offers, {}))
        ))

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
        assert {name: again[name] for name in CONCLUSION} == {name: old[name] for name in CONCLUSION}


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


@product_gap("G1", "投資期限與流動需求沒有參與判斷")
def test_a_n01_gap_a_short_horizon_changes_the_conclusion(desk):
    desk.offer("model-a", "model-b")
    desk.facts()
    desk.world.tick()
    before = desk.staff()
    assert before["state"] == "eligible"
    desk.assess([RESEARCH], answers=[
        {"question_id": "investment_horizon_months", "answer_type": "number", "number_value": "3"},
        {"question_id": "liquidity_need", "answer_type": "choice", "choice_codes": ["high"]},
    ])
    desk.facts()
    desk.world.tick()
    after = desk.staff()
    assert after["assessment_ref"] == desk.assessment
    required(rows(after) != rows(before), rows(after))


@product_gap("G2", "合資格組合沒有依客戶偏好排序")
def test_a_n01_gap_eligible_models_follow_the_stated_preference(desk):
    desk.offer("model-a", "model-b")
    desk.assess([RESEARCH], answers=[
        {"question_id": "preferred_risk", "answer_type": "choice", "choice_codes": ["moderate"]}])
    desk.facts()
    desk.world.tick()
    order = [row["portfolio_ref"] for row in desk.member()["candidates"]]
    assert sorted(order) == ["model-a", "model-b"]
    required(order == ["model-b", "model-a"], order)


@product_gap("G3", "業務看不到客戶可用服務與中性限制")
def test_a_n01_gap_sales_can_read_the_available_services(desk):
    desk.offer("model-a", "model-b")
    desk.facts()
    desk.world.tick()
    assert desk.staff()["state"] == "eligible"
    urls = (desk.path, f"/api/v1/customers/{desk.customer}/360", f"/api/v1/customers/{desk.customer}")
    seen = {url.rsplit("/", 1)[-1]: desk.client.get(url, headers=auth("sales")) for url in urls}
    required(any(row.status_code == 200 and "model-a" in row.text for row in seen.values()),
             {name: row.status_code for name, row in seen.items()})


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


@product_gap("G4", "已保存的資料有效期限沒有提供給審查人")
def test_a_n01_gap_the_reviewer_sees_the_saved_deadline(desk):
    desk.offer("model-a")
    desk.facts()
    desk.world.tick()
    workspace, _, _ = desk.saved()
    deadline = workspace.runs[-1].decision.profile_valid_until
    assert deadline is not None
    view = desk.staff()
    required(deadline in instants(view), sorted(view))


@product_gap("G5", "Profile 更新時點沒有提供給審查人")
def test_a_n01_gap_the_reviewer_sees_when_the_profile_changed(desk):
    row = desk.assess([RESEARCH])
    desk.offer("model-a")
    desk.facts()
    desk.world.tick()
    kyc = desk.read(f"/api/v1/kyc-submissions/{desk.active['kyc_submission_id']}", "kyc-reviewer")
    changed = instants([row["assessed_at"], kyc["reviewed_at"], kyc["submitted_at"]])
    assert changed
    view = desk.staff()
    required(changed & instants(view), sorted(view))


# ---- UC-03-B ----------------------------------------------------------------


def no_match(desk):
    """Every model on sale is excluded, each for a different reason."""
    desk.offer("model-b", "model-foreign", "model-paused")
    desk.facts(risks=("low",))
    desk.world.tick()
    view = desk.staff()
    assert (view["state"], view["reason"], view["stale"]) == ("no_match", "no_eligible_listing", False)
    return view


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

    desk.offer("model-a", "model-paused")
    recovered = desk.command({"action": "evaluate"}, key="after-recovery")
    assert recovered.status_code == 200 and recovered.json()["state"] == "eligible"
    assert desk.counts(failed["cohort"]) == (1, 1)
    assert_unchanged(desk, failed, unsuitable, again)
    _, audits, _ = desk.saved()
    assert audits[-1].correlation_id == recovered.headers["X-Correlation-Id"]
    assert audits[-1].aggregate_version == recovered.json()["version"]


@product_gap("G6", "有效的無匹配結果不能開啟釐清")
def test_b_n01_gap_a_disputed_no_match_can_be_clarified(desk):
    first = no_match(desk)
    response = desk.command({"action": "request_clarification"})
    assert desk.staff()["evaluation_version"] == first["evaluation_version"]
    required(response.status_code == 200, response.json().get("code"))


def recorded(desk, body, view):
    """The command is accepted, its reason can be read again, and the rule result is untouched."""
    response = desk.command({**body, "reason": "合成專業判斷理由"})
    current = desk.staff()
    assert (current["state"], rows(current)) == (view["state"], rows(view))
    required(response.status_code == 200 and "合成專業判斷理由" in str(current), response.json().get("code"))


@product_gap("G7", "不能保存與讀回專業判斷結論")
def test_b_n01_gap_the_reviewer_can_confirm_that_nothing_is_suitable(desk):
    recorded(desk, {"action": "confirm_no_match"}, no_match(desk))


@product_gap("G8", "評估看不到客戶在網站的更正案")
def test_b_n01_gap_the_open_website_correction_is_shown(desk):
    view = no_match(desk)
    proof, = [row.asset_id for row in desk.world.assets.values() if row.label == "member-a legendflow identity proof"]
    receipt = str(uuid4())
    event = _registration(receipt, 1, "submitted", proof_ref=proof, customer_id=desk.customer,
                          answer=_asset(desk.client, desk.customer, "合成問卷", "合成原始答案"),
                          attachment=_asset(desk.client, desk.customer, "合成附件", "合成原始附件"))
    delivered = desk.send("/api/v1/webhooks/legendflow/registrations", event, actor="legendflow-adapter")
    assert delivered.status_code == 202, delivered.text
    asked = desk.send(f"/api/v1/legendflow/registrations/{receipt}/correction-requests", {
        "requested_fields": ["risk_tolerance"], "reason_code": "請回網站更正合成項目",
    }, version=delivered.json()["version"], actor="cms-operator")
    assert asked.status_code == 202, asked.text
    current = desk.staff()
    assert current["evaluation_version"] == view["evaluation_version"]
    required(asked.json()["id"] in str(current), sorted(current))


@product_gap("G9", "沒有提出產品或規則檢討需求的入口")
def test_b_e01_gap_a_rule_review_can_be_proposed_without_changing_the_result(desk):
    recorded(desk, {"action": "propose_rule_review"}, no_match(desk))


@product_gap("G10", "資料來源逾時時回未處理的 500，不是契約中的 503")
def test_b_e02_gap_a_source_timeout_is_reported_as_unavailable(desk, monkeypatch):
    desk.offer("model-a")
    desk.facts()
    desk.world.tick()
    assert desk.staff()["state"] == "eligible"

    def timeout(*subject):
        raise TimeoutError("synthetic source timeout")

    monkeypatch.setattr(desk.inputs, "read", timeout)
    response = TestClient(desk.client.app, raise_server_exceptions=False).get(desk.path, headers=auth(REVIEWER))
    required(response.status_code == 503, response.status_code)


@product_gap("G11", "確認為同步失敗後，原無匹配仍留在有效評估分母")
def test_b_e02_gap_a_no_match_caused_by_a_failed_sync_leaves_the_denominator(desk):
    desk.facts()
    desk.inputs.set_catalog((), ())  # A failed sync first looked like an empty catalog.
    desk.world.tick()
    wrong = desk.staff()
    assert wrong["state"] == "no_match" and desk.counts(wrong["cohort"]) == (0, 1)
    desk.inputs.set_catalog(None, None)
    desk.world.tick()
    assert desk.staff()["reason"] == "source_unavailable"
    counts = desk.counts(wrong["cohort"])
    required(counts == (0, 0), counts)


@product_gap("G12", "統計沒有無匹配原因分布")
def test_b_n01_gap_the_statistics_explain_why_nothing_matched(desk):
    view = no_match(desk)
    body = desk.read(METRICS, cohort=view["cohort"])
    assert body["evaluated_members"] == 1 and body["matched_members"] == 0
    required(any(reason in str(body) for _, reason in [(None, view["reason"]), *rows(view).values()]), sorted(body))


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


@product_gap("G13", "正式組裝沒有契約關聯來源，影響一律未知")
def test_c_n01_gap_the_contract_source_is_connected(subscribable):
    desk = subscribable
    old = desk.staff()
    desk.revise("model-b", risk_level="high")
    desk.world.tick()
    impact = desk.read(desk.path + "/contract-impact", previous_version=old["evaluation_version"],
                       current_version=desk.staff()["evaluation_version"])
    assert [row["portfolio_ref"] for row in impact["portfolios"] if row["changed"]] == ["model-b"]
    required(impact["reason"] != "unavailable", (impact["status"], impact["reason"]))


@product_gap("G14", "不能保存續行、限縮或契約調整的建議")
def test_c_n01_gap_a_handling_can_be_proposed_for_an_affected_service(subscribable):
    desk = subscribable
    desk.revise("model-b", risk_level="high")
    desk.world.tick()
    recorded(desk, {"action": "propose_service_handling", "contract_id": desk.active["contract_id"],
                    "handling": "continue"}, desk.staff())


@product_gap("G15", "只評估另一項高風險服務，也會暫停原有服務")
def test_c_n01_gap_a_denial_for_another_service_leaves_the_running_one_active(desk):
    assert desk.services() == {(desk.active["contract_id"], RESEARCH): "active"}
    desk.assess([HIGH_RISK], "not_suitable", "low")
    services = desk.services()
    required(set(services.values()) == {"active"}, services)


@product_gap("G16", "適合度恢復後，原服務沒有恢復途徑")
def test_c_n01_gap_a_service_resumes_once_the_customer_is_suitable_again(desk):
    desk.assess([RESEARCH, HIGH_RISK], "not_suitable", "low")
    assert set(desk.services().values()) == {"suspended"}
    desk.assess([RESEARCH])
    desk.recheck()
    services = desk.services()
    required(set(services.values()) == {"active"}, services)


@product_gap("G17", "資料逾期沒有通知客戶仍有哪些服務")
def test_c_e01_gap_the_member_is_told_when_the_profile_is_overdue(subscribable):
    desk = subscribable
    seen = {event["event_id"] for event in desk.world.events}
    desk.matching.clock = lambda: desk.now + timedelta(days=200)
    desk.world.tick()
    assert desk.staff()["reason"] == "profile_expired_or_incomplete"
    kinds = Counter(event["event_type"] for event in desk.world.events if event["event_id"] not in seen)
    assert kinds[RECORDED] == 1
    required(set(kinds) - {RECORDED}, dict(kinds))


@product_gap("G18", "統計看不出到期應重評與逾期件數")
def test_c_e01_gap_the_statistics_show_an_overdue_reassessment(subscribable):
    desk = subscribable
    cohort = desk.staff()["cohort"]

    def figures():
        return {name: value for name, value in desk.read(METRICS, cohort=cohort).items() if name != "as_of"}

    before = figures()
    desk.matching.clock = lambda: desk.now + timedelta(days=200)
    desk.world.tick()
    assert desk.staff()["reason"] == "profile_expired_or_incomplete"
    required(figures() != before, figures())
