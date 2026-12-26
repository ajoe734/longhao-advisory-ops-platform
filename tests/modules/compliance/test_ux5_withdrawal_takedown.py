"""UC-18-B E02 (G5): withdrawing an approval opens tracked work for every placement still live.

Everything runs through the mounted HTTP routes, in memory and on a disposable PostgreSQL. The
channel, attachments and people are synthetic. Nothing here contacts a real channel, and no
filing rule, deadline or retention period is assumed.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from modules.compliance.service import DECIDE, USE
from modules.compliance.usage_review import (
    CLOSE, ESCALATE, FILE, RECHECK, TAKEDOWN, VERIFY,
)
from qa.test_ux_v4_compliance import (
    AUDITOR, MARKETING, REVIEWER, SUPERVISOR, asset, checked, problem, read, schemas, target, use, write,
)
from tests.modules.compliance.test_ux5_postgres_recovery import lookup
from tests.modules.compliance.test_ux5_subflow_behavior import approve, commit, effects, material, original, refuse, ruling, submit
from tests.modules.compliance.test_ux5_usage_review import APPROVED, REWRITTEN, facts, page, stopped
from tests.modules.compliance.test_ux5_usage_review_http import (
    BOTH, OUTSIDER, PLACEMENT, ROUTES, application, site,
)
from tests.modules.compliance.test_ux5_usage_review_postgres import cluster

POST, MAIL = "synthetic-post", "synthetic-mail"
PATHS = {**ROUTES, VERIFY: "/usage-review/takedown-verifications", ESCALATE: "/usage-review/escalations"}


def used(site, view, place, *pages, actor=MARKETING):
    row = view["versions"][view["effective_revision"] - 1]
    site.publish(view, *pages)
    site.source.pages[place] = site.source.pages.pop(PLACEMENT)
    return commit(site, f"/materials/{view['id']}/uses", use(site.client, row, placement_ref=place), actor,
                  view["version"], status=201)[0]


def withdraw(site, view, actor=SUPERVISOR):
    row = view["versions"][view["effective_revision"] - 1]
    body = ruling(site, row, "withdraw", "合成撤回原因", actor)
    saved, key = commit(site, f"/materials/{view['id']}/decisions", body, actor, view["version"])
    return saved, (view["version"], body, actor, saved, key)


def live(site):
    """One page the channel confirmed and one use without any read-back. Neither is known to be gone."""
    view = site.approved()
    view = used(site, view, "home-banner", page(placement="home-banner"))
    return used(site, view, POST)


def step(site, name, review, body, actor):
    saved, key = commit(site, f"/materials/{review['material_id']}{PATHS[name]}", body, actor, review["version"])
    assert facts(saved) == site.review(review["material_id"])
    return facts(saved), (review["version"], body, actor, saved, key)


def places(case):
    return {item["placement_ref"]: item for item in case["targets"]}


def statuses(case):
    return {place: item["status"] for place, item in places(case).items()}


def test_withdrawing_lists_every_live_placement_without_claiming_it_stopped(site, schemas):
    view = live(site)
    before = site.review(view["id"])
    row = view["versions"][0]
    withdrawn, sent = withdraw(site, view)
    assert withdrawn["effective_revision"] is None and withdrawn["versions"][0]["state"] == "withdrawn"
    assert withdrawn["uses"] == view["uses"] and withdrawn["metrics_by_source"] == view["metrics_by_source"]

    shown = checked(read(site.client, f"/materials/{view['id']}/usage-review", SUPERVISOR), 200, schemas,
                    "ComplianceUsageReview")
    [case] = shown["deviations"]
    assert (case["kind"], case["state"], case["use"], case["closure"]) == ("withdrawal", "open", None, None)
    assert case["withdrawal"] == withdrawn["versions"][0]["decisions"][1]
    assert target(case["approval"]) == target(row) and case["opened_at"] == case["withdrawal"]["at"]
    assert statuses(case) == {"home-banner": "pending", POST: "pending"}
    assert case["takedown_summary"]["stopped"] == case["takedown_summary"]["unknown"] == []
    for item, entry in zip(case["targets"], before["uses"]):
        assert (item["use_ids"], item["revisions"], item["takedown"]) == ([entry["id"]], [1], None)
        assert item["differences"] == ["approval_withdrawn"]
    # The withdrawal asked no channel anything, and the earlier facts are as they were.
    assert site.source.lookups == [] and shown["uses"] == before["uses"] and shown["new_use_blocked"]

    # A replay is the same withdrawal. It opens no second case.
    version, body, actor, saved, key = sent
    with effects(site, 0):
        again = write(site.client, f"/materials/{view['id']}/decisions", body, actor, version=version, key=key)
    assert again.json() == saved and again.headers["Idempotency-Replayed"] == "true"
    assert site.review(view["id"]) == facts(shown)
    original(site, DECIDE, view["id"], *sent)
    refuse(site, f"/materials/{view['id']}/uses", use(site.client, row), MARKETING, withdrawn["version"],
           409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")


def test_each_channel_answers_for_itself_and_an_unknown_one_is_checked_by_hand(site):
    view, _ = withdraw(site, live(site))
    path, review = "/materials/" + view["id"], site.review(view["id"])
    [opened] = review["deviations"]
    ids = {place: {"case_id": opened["id"], "target_id": item["id"]} for place, item in places(opened).items()}
    receipts = []

    def run(name, body, actor):
        nonlocal review
        review, sent = step(site, name, review, body, actor)
        receipts.append((name, sent))
        return review["deviations"][0]

    def closing():
        return {"case_id": opened["id"], "reason": "合成複驗結論",
                "evidence_asset_id": asset(site.client, f"合成複驗 {uuid4()}", REVIEWER)["asset_id"]}

    refuse(site, path + PATHS[RECHECK], ids[POST], SUPERVISOR, review["version"], 409, "COMPLIANCE_TAKEDOWN_NOT_REQUESTED")
    case = run(TAKEDOWN, {**ids["home-banner"], "reason": "合成逐通路撤回"}, SUPERVISOR)
    # Asking is not stopping, and asking one channel says nothing about the other.
    assert statuses(case) == {"home-banner": "unknown", POST: "pending"}
    case = run(TAKEDOWN, {**ids[POST], "reason": "合成逐通路撤回"}, SUPERVISOR)
    requested = {place: item["takedown"]["request_id"] for place, item in places(case).items()}
    site.source.results["home-banner"] = stopped()
    case = run(RECHECK, ids["home-banner"], SUPERVISOR)
    case = run(RECHECK, ids[POST], MARKETING)
    assert statuses(case) == {"home-banner": "stopped", POST: "unknown"}
    refuse(site, path + PATHS[TAKEDOWN], {**ids[POST], "reason": "合成重送"}, SUPERVISOR, review["version"],
           409, "COMPLIANCE_TAKEDOWN_ALREADY_REQUESTED")
    refuse(site, path + PATHS[CLOSE], closing(), REVIEWER, review["version"], 409, "COMPLIANCE_TAKEDOWN_INCOMPLETE")

    # An outage is not an answer. The same request is asked about again afterwards.
    site.source.results[POST] = RuntimeError("synthetic outage")
    with effects(site, 0):
        problem(site.send(RECHECK, view["id"], ids[POST], SUPERVISOR, review["version"]),
                503, "COMPLIANCE_USAGE_SOURCE_UNAVAILABLE")
    site.source.results[POST] = stopped(outcome="unknown", stopped_at=None)
    case = run(RECHECK, ids[POST], SUPERVISOR)
    assert [item["outcome"] for item in places(case)[POST]["takedown"]["lookups"]] == ["unknown", "unknown"]
    assert [item["request_id"] for item in site.source.lookups] == [requested["home-banner"], *[requested[POST]] * 3]

    case = run(ESCALATE, {"case_id": opened["id"], "reason": "合成回執不足"}, REVIEWER)
    assert case["state"] == "open" and case["escalation"]["incident_ref"] is None
    # The person who asked for the stop cannot also vouch for it.
    proof = {**ids[POST], "stopped_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
             "reason": "合成人工核驗", "evidence_asset_id": asset(site.client, f"合成核驗 {uuid4()}", REVIEWER)["asset_id"]}
    refuse(site, path + PATHS[VERIFY], proof, SUPERVISOR, review["version"],
           403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED", denied=1)
    early = (datetime.fromisoformat(places(case)[POST]["last_observed_at"]) - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
    refuse(site, path + PATHS[VERIFY], {**proof, "stopped_at": early}, REVIEWER, review["version"],
           422, "COMPLIANCE_TAKEDOWN_TIME_INVALID")
    case = run(VERIFY, proof, REVIEWER)
    receipt = places(case)[POST]["takedown"]["receipt"]
    assert statuses(case) == {"home-banner": "stopped", POST: "stopped"}
    assert receipt["evidence"]["asset_id"] == proof["evidence_asset_id"] and receipt["verified_by"]
    assert len(places(case)[POST]["takedown"]["lookups"]) == 2

    refuse(site, path + PATHS[CLOSE], closing(), BOTH, review["version"], 409, "COMPLIANCE_FILING_INCOMPLETE")
    case = run(FILE, {"subject_id": opened["id"], "requirement": "not_required", "basis": "合成申報判斷",
                      "receipt_asset_id": None}, REVIEWER)
    refuse(site, path + PATHS[CLOSE], closing(), REVIEWER, review["version"],
           403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED", denied=1)
    case = run(CLOSE, closing(), BOTH)
    assert case["state"] == "closed" and not review["new_use_blocked"]
    for key in ("id", "opened_at", "withdrawal", "approval"):
        assert case[key] == opened[key]
    # Every command can still be found by its own key after the case closed.
    for name, sent in receipts:
        original(site, name, view["id"], *sent)


def test_stopped_and_already_tracked_placements_are_not_asked_again(site):
    unused = site.approved()
    withdrawn, _ = withdraw(site, unused)
    review = site.review(unused["id"])
    assert review["deviations"] == [] and not review["new_use_blocked"] and withdrawn["effective_revision"] is None

    # The rewritten page is stopped and closed. The other placement carried on.
    view, review = site.deviate()
    site.step(CLOSE, site.take_down(review), REVIEWER)
    view = read(site.client, "/materials/" + view["id"]).json()
    view = used(site, view, MAIL, page(placement=MAIL))
    closed = site.review(view["id"])["deviations"]
    view, _ = withdraw(site, view)
    first, second = site.review(view["id"])["deviations"]
    assert [first] == closed and list(places(second)) == [MAIL]

    # An open case keeps its own request. The withdrawal adds only what nobody follows yet.
    view = used(site, site.approved(), MAIL, page(placement=MAIL))
    row = view["versions"][0]
    site.publish(view, page(placement=PLACEMENT, content=REWRITTEN))
    view, _ = commit(site, f"/materials/{view['id']}/uses", use(site.client, row), MARKETING, view["version"], status=201)
    view, _ = withdraw(site, view)
    deviation, withdrawal = site.review(view["id"])["deviations"]
    assert (deviation["kind"], list(places(deviation))) == ("deviation", [PLACEMENT])
    assert (withdrawal["kind"], list(places(withdrawal))) == ("withdrawal", [MAIL])


def test_a_later_approval_also_answers_for_pages_of_the_version_it_replaced(site):
    view = used(site, site.approved(), "home-banner", page(placement="home-banner"))
    path = "/materials/" + view["id"]
    view, _ = commit(site, path + "/versions", material(site, "合成第二版"), MARKETING, view["version"], status=201)
    second = view["versions"][1]
    view = approve(site, submit(site, view, second), second)
    view = used(site, view, "home-banner", page(placement="home-banner", content="合成第二版"))
    view = used(site, view, MAIL, page(placement=MAIL, content="合成第二版"))
    refuse(site, path + "/decisions", ruling(site, view["versions"][0], "withdraw", "合成舊版撤回", SUPERVISOR), SUPERVISOR,
           view["version"], 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    view, _ = withdraw(site, view)
    [case] = site.review(view["id"])["deviations"]
    assert {place: item["revisions"] for place, item in places(case).items()} == {"home-banner": [1, 2], MAIL: [2]}

    # A corrected version can be approved meanwhile, but reaches no channel until the stop is finished.
    view, _ = commit(site, path + "/versions", material(site, "合成第三版"), MARKETING, view["version"], status=201)
    third = view["versions"][2]
    view = approve(site, submit(site, view, third), third)
    assert USE not in view["allowed_actions"]
    refuse(site, path + "/uses", use(site.client, third), MARKETING, view["version"], 409, "COMPLIANCE_USAGE_DEVIATION_OPEN")


def test_stale_versions_and_people_without_the_role_change_nothing(site):
    view = live(site)
    path, row = "/materials/" + view["id"], view["versions"][0]
    decision = ruling(site, row, "withdraw", "合成越權撤回", SUPERVISOR)
    for actor in (MARKETING, AUDITOR):
        refuse(site, path + "/decisions", decision, actor, view["version"], 403, "AUTHORIZATION_DENIED")
    refuse(site, path + "/decisions", decision, REVIEWER, view["version"], 403, "AUTHORIZATION_DENIED", denied=1)
    refuse(site, path + "/decisions", decision, SUPERVISOR, view["version"] - 1, 412, "STALE_AGGREGATE_VERSION")
    assert site.review(view["id"])["deviations"] == []

    view, _ = withdraw(site, view)
    review = site.review(view["id"])
    [case] = review["deviations"]
    order = {"case_id": case["id"], "target_id": case["targets"][0]["id"], "reason": "合成逐通路撤回"}
    refuse(site, path + PATHS[TAKEDOWN], order, AUDITOR, review["version"], 403, "AUTHORIZATION_DENIED")
    refuse(site, path + PATHS[TAKEDOWN], order, OUTSIDER, review["version"], 404, "COMPLIANCE_MATERIAL_NOT_FOUND")
    refuse(site, path + PATHS[TAKEDOWN], order, SUPERVISOR, review["version"] - 1, 412, "STALE_AGGREGATE_VERSION")
    assert site.review(view["id"]) == review
    assert site.offered(view["id"], AUDITOR) == set()
    assert site.offered(view["id"], MARKETING) == {TAKEDOWN}
    assert {TAKEDOWN, FILE} <= site.offered(view["id"], REVIEWER) and CLOSE not in site.offered(view["id"], REVIEWER)

    # Two people asked from the same version. The later one must read again and finds the first request.
    review, sent = step(site, TAKEDOWN, review, order, SUPERVISOR)
    refuse(site, path + PATHS[TAKEDOWN], {**order, "reason": "合成同時送出"}, MARKETING, review["version"] - 1,
           412, "STALE_AGGREGATE_VERSION")
    refuse(site, path + PATHS[TAKEDOWN], {**order, "reason": "合成同時送出"}, MARKETING, review["version"],
           409, "COMPLIANCE_TAKEDOWN_ALREADY_REQUESTED")
    version, body, _actor, _saved, key = sent
    proof = dict(operation=TAKEDOWN, aggregate_id=view["id"], expected_version=version, idempotency_key=key, payload=body)
    assert lookup(site.client, proof, MARKETING) == {"kind": "unknown"}
