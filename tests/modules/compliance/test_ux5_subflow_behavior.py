"""UC-18-A, B and C through the mounted HTTP routes: normal, returned and recovered.

UC-18-A and B use the DEV-16 composition, in memory and on a disposable PostgreSQL. UC-18-C
starts from an empty policy board, so it uses a new in-memory application for every case.
The gaps found while writing these cases, and where each was closed, are listed in
ux5-subflow-behavior.md.
"""
from contextlib import contextmanager
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID as TENANT
from modules.compliance.policy import DOCUMENTS
from modules.compliance.service import (
    ACTIVATE, CREATE, DECIDE, POLICY_DECIDE, PROPOSE, REVISE, SUBMIT, SUPPLEMENT, USE,
)
from modules.compliance.usage_review import CLOSE, FILE, RECHECK, TAKEDOWN
from qa.test_ux_v4_compliance import (
    AUDITOR, MARKETING, REVIEWER, SUPERVISOR, asset, draft, problem, read, target, use, write,
)
from tests.modules.compliance.test_ux5_policy_applicability import SCOPE, versions
from tests.modules.compliance.test_ux5_postgres_recovery import counts, lookup
from tests.modules.compliance.test_ux5_usage_review import APPROVED, REWRITTEN, facts, page, stopped
from tests.modules.compliance.test_ux5_usage_review_http import (
    BOTH, PLACEMENT, ROUTES, application, mounted, site,
)
from tests.modules.compliance.test_ux5_usage_review_postgres import cluster

COLLEAGUE = "colleague"  # A second person with the marketing role only.
UNSUPPORTED = "合成宣傳稿。pool 年化報酬 18%，即客戶實際績效。"
SUPPORTED = "合成宣傳稿。模擬 pool 績效，非客戶實際績效，不代表未來表現。"


@pytest.fixture
def desk():
    with mounted() as value:
        yield value


@contextmanager
def effects(site, commands, *, denied=0):
    """Each command keeps one success audit and one receipt. A refusal keeps neither."""
    def seen():
        if site.db:
            revisions, receipts, audits, outbox = counts(site.db)
            assert revisions == receipts
        else:
            audits, outbox, receipts = map(len, site.written())
        return audits, receipts, outbox, site.denied()

    before = seen()
    yield
    added = tuple(now - then for now, then in zip(seen(), before))
    assert added == (commands, commands, commands, denied)


def commit(site, path, body, actor, version, *, status=200):
    key = str(uuid4())
    with effects(site, 1):
        response = write(site.client, path, body, actor, version=version, key=key)
    assert response.status_code == status, response.text
    assert response.headers["Idempotency-Replayed"] == "false"
    saved = response.json()
    assert saved["version"] == (version or 0) + 1
    return saved, key


def refuse(site, path, body, actor, version, status, code, *, denied=0):
    calls = len(site.source.reads), len(site.source.lookups)
    with effects(site, 0, denied=denied):
        problem(write(site.client, path, body, actor, version=version), status, code)
    assert (len(site.source.reads), len(site.source.lookups)) == calls


def original(site, operation, uid, version, body, actor, saved, key):
    """The receipt still returns the first result, whatever happened to the object since."""
    with effects(site, 0):
        found = lookup(site.client, dict(operation=operation, aggregate_id=str(uid), expected_version=version,
                                         idempotency_key=key, payload=body), actor)
    assert found["kind"] == "accepted" and found["result"] == {**saved, "allowed_actions": []}


def material(site, content=APPROVED, **scope):
    return {**draft(site.client, content), "purpose": "advertisement", "channel": "website", **scope}


def ruling(site, row, action, reason, actor=REVIEWER, **selector):
    return {**target(row), **selector, "decision": action, "reason": reason,
            "evidence_asset_id": asset(site.client, f"合成決定依據 {uuid4()}", actor)["asset_id"]}


def submit(site, view, row):
    return commit(site, f"/materials/{view['id']}/submissions", target(row), MARKETING, view["version"])[0]


def approve(site, view, row, reason="合成核准指定範圍"):
    return commit(site, f"/materials/{view['id']}/decisions", ruling(site, row, "approve", reason),
                  REVIEWER, view["version"])[0]


def usage(site, view, row, actor=MARKETING, *, deviates=False, **overrides):
    body = use(site.client, row, **overrides)
    saved, key = commit(site, f"/materials/{view['id']}/uses", body, actor, view["version"], status=201)
    assert bool(saved["uses"] == view["uses"]) == deviates
    return saved, (view["version"], body, actor, saved, key)


def reviewed(site, name, review, body, actor):
    saved, _ = commit(site, f"/materials/{review['material_id']}{ROUTES[name]}", body, actor, review["version"])
    assert facts(saved) == site.review(review["material_id"])
    return facts(saved)


def filed(site, review):
    """The people's judgement, not a rule of the company. That rule is still to be approved."""
    body = {"subject_id": review["deviations"][-1]["id"], "requirement": "not_required", "basis": "合成申報判斷",
            "receipt_asset_id": None}
    return reviewed(site, FILE, review, body, REVIEWER)


# ---- UC-18-A ----------------------------------------------------------------


def test_a_n01_only_the_approved_version_is_used_and_its_evidence_returns(site):
    body = material(site)
    view, created = commit(site, "/materials", body, MARKETING, None, status=201)
    path, row = "/materials/" + view["id"], view["versions"][0]
    assert (row["content"], row["source_ref"], row["channel"]) == (APPROVED, body["source_ref"], "website")
    refuse(site, path + "/uses", use(site.client, row), MARKETING, 1, 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    refuse(site, path + "/versions", material(site), COLLEAGUE, 1, 403, "COMPLIANCE_MATERIAL_OWNER_REQUIRED", denied=1)
    first = view
    view = submit(site, view, row)
    for actor in (MARKETING, AUDITOR):
        refuse(site, path + "/decisions", ruling(site, row, "approve", "合成越權核准"), actor, 2,
               403, "AUTHORIZATION_DENIED")
    view = approve(site, view, row)
    assert view["effective_revision"] == 1 and view["versions"][0]["content"] == APPROVED

    # Another authorized marketer uses it, and the channel shows exactly the approved text.
    site.publish(view, page(placement=PLACEMENT))
    view, sent = usage(site, view, row, COLLEAGUE)
    [used] = site.review(view["id"])["uses"]
    assert used["content_status"] == "matched" and used["match"]["observations"][0]["content"] == APPROVED
    assert target(used) == target(row) and used["evidence"]["asset_id"] == sent[1]["evidence_asset_id"]
    assert used["approval_evidence"] == view["versions"][0]["decisions"][0]["evidence"]
    original(site, CREATE, view["id"], 0, body, MARKETING, first, created)
    original(site, USE, view["id"], *sent)


def test_a_n01_the_maker_cannot_approve_even_with_a_reviewing_role(site):
    view, _ = commit(site, "/materials", material(site), BOTH, None, status=201)
    path, row = "/materials/" + view["id"], view["versions"][0]
    view, _ = commit(site, path + "/submissions", target(row), BOTH, 1)
    refuse(site, path + "/decisions", ruling(site, row, "approve", "合成自核", BOTH), BOTH, 2,
           403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED", denied=1)
    shown = read(site.client, path, REVIEWER).json()
    assert shown["versions"] == view["versions"] and shown["effective_revision"] is None


def test_a_e01_an_unsupported_claim_is_returned_and_only_a_new_version_can_pass(site):
    view, _ = commit(site, "/materials", material(site, UNSUPPORTED, source_ref="pool:synthetic-unverified"),
                     MARKETING, None, status=201)
    path, row = "/materials/" + view["id"], view["versions"][0]
    view = submit(site, view, row)
    reason = "「年化報酬 18%，即客戶實際績效」沒有可信來源，且把 pool 績效寫成客戶績效。"
    ruled = ruling(site, row, "return", reason)
    returned, key = commit(site, path + "/decisions", ruled, REVIEWER, 2)
    failed = returned["versions"][0]
    assert (failed["state"], failed["decisions"][0]["reason"]) == ("returned", reason)
    assert returned["effective_revision"] is failed["effective_at"] is None
    # The returned text can be neither used, sent again nor approved after all.
    refuse(site, path + "/uses", use(site.client, row), MARKETING, 3, 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    refuse(site, path + "/submissions", target(row), MARKETING, 3, 409, "COMPLIANCE_DRAFT_REQUIRED")
    refuse(site, path + "/decisions", ruling(site, row, "approve", "合成改判"), REVIEWER, 3,
           409, "COMPLIANCE_SUBMITTED_VERSION_REQUIRED")
    refuse(site, path + "/versions", material(site, SUPPORTED), REVIEWER, 3, 403, "AUTHORIZATION_DENIED")

    revision = material(site, SUPPORTED, source_ref="research:synthetic-pool-2026")
    view, revised = commit(site, path + "/versions", revision, MARKETING, 3, status=201)
    second, fixed = view, view["versions"][1]
    assert view["versions"][0] == failed and (failed["content"], fixed["content"]) == (UNSUPPORTED, SUPPORTED)
    assert (fixed["revision"], fixed["state"], fixed["decisions"]) == (2, "draft", [])
    assert fixed["source_ref"] != failed["source_ref"] and fixed["revision_sha256"] != failed["revision_sha256"]
    view = approve(site, submit(site, view, fixed), fixed)
    assert view["effective_revision"] == 2 and view["versions"][0] == failed
    refuse(site, path + "/uses", use(site.client, row), MARKETING, 6, 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    original(site, DECIDE, view["id"], 2, ruled, REVIEWER, returned, key)
    original(site, REVISE, view["id"], 3, revision, MARKETING, second, revised)


def test_a_e02_another_channel_needs_its_own_version_and_approval(site):
    view = site.approved()
    path, web = "/materials/" + view["id"], view["versions"][0]
    site.publish(view, page(placement=PLACEMENT))
    view, sent = usage(site, view, web)
    site.source.pages.clear()

    def email_refused(row, version, status, code):
        reads = len(site.source.reads)
        with effects(site, 0):
            response = write(site.client, path + "/uses", use(site.client, row, channel="email"), version=version)
        problem(response, status, code)
        return len(site.source.reads) - reads

    # The source is asked once, because an actual email would have to become a deviation.
    assert email_refused(web, 4, 422, "COMPLIANCE_USE_OUTSIDE_APPROVED_SCOPE") == 1
    view, _ = commit(site, path + "/versions", material(site, channel="email"), MARKETING, 4, status=201)
    email = view["versions"][1]
    # Identical text for another channel is a new draft. It inherits no approval.
    assert email["content"] == web["content"] and email["revision_sha256"] != web["revision_sha256"]
    assert (email["state"], email["decisions"], email["effective_at"]) == ("draft", [], None)
    assert view["effective_revision"] == 1
    assert email_refused(email, 5, 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED") == 0
    refuse(site, path + "/decisions", ruling(site, email, "approve", "合成越權變更"), MARKETING, 5,
           403, "AUTHORIZATION_DENIED")
    view = submit(site, view, email)
    assert email_refused(email, 6, 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED") == 0
    view = approve(site, view, email, "合成重新確認通路適用性")
    [old], [new] = (row["decisions"] for row in view["versions"])
    assert old == web["decisions"][0] and new["reason"] == "合成重新確認通路適用性"
    assert new["evidence"] != old["evidence"] and new["at"] > old["at"]

    site.publish(view, page("email", PLACEMENT))
    view, _ = usage(site, view, email)
    assert [(row["channel"], row["revision"], row["content_status"]) for row in site.review(view["id"])["uses"]] == [
        ("website", 1, "matched"), ("email", 2, "matched")]
    refuse(site, path + "/uses", use(site.client, web), MARKETING, 8, 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    original(site, USE, view["id"], *sent)


# ---- UC-18-B ----------------------------------------------------------------


def test_b_n01_matching_uses_keep_snapshot_source_and_cost_only(site):
    view = site.approved()
    path, row = "/materials/" + view["id"], view["versions"][0]
    places, sent = (PLACEMENT, "https://synthetic.invalid/campaign"), []
    refuse(site, path + "/uses", use(site.client, row), AUDITOR, 3, 403, "AUTHORIZATION_DENIED")
    for place, cost, leads, won in zip(places, (2400, 600), (8, 0), (2, 0)):
        site.publish(view, page(placement=place))
        site.source.pages[place] = site.source.pages[PLACEMENT]
        # commit() allows exactly one event, so attendance creates no opportunity or contact.
        view, one = usage(
            site, view, row, placement_ref=place, cost_twd_cents=cost, opportunities=leads, conversions=won)
        sent.append(one)
    refuse(site, path + "/uses", sent[0][1], MARKETING, 5, 409, "COMPLIANCE_USE_EVIDENCE_REUSED")

    review = site.review(view["id"])
    assert review["deviations"] == [] and not review["new_use_blocked"]
    for entry, place in zip(review["uses"], places):
        assert (entry["placement_ref"], entry["content_status"]) == (place, "matched")
        [snapshot] = entry["match"]["observations"]
        assert snapshot["placement_ref"] == place and snapshot["content_sha256"] == row["content_evidence"]["sha256"]
        assert target(entry) == target(row) and entry["source_ref"] == row["source_ref"]
    [total] = view["metrics_by_source"]
    assert review["matched_metrics_by_source"] == [total]
    assert (total["uses"], total["cost_twd_cents"], total["opportunities"], total["conversions"]) == (2, 3000, 8, 2)
    assert (total["conversion_rate_bps"], total["cost_per_conversion_twd_cents"]) == (2500, 1500)
    for one in sent:
        original(site, USE, view["id"], *one)


def test_b_e01_a_rewritten_page_is_stopped_and_only_a_new_approval_goes_live(site):
    view = site.approved()
    path, row = "/materials/" + view["id"], view["versions"][0]
    site.publish(view, page(placement=PLACEMENT))
    view, good = usage(site, view, row)
    site.publish(view, page(placement=PLACEMENT, content=REWRITTEN, audience="public"))
    view, bad = usage(site, view, row, deviates=True)
    opened = site.review(view["id"])
    [case] = opened["deviations"]
    [seen], [stop] = case["observations"], case["targets"]
    assert (seen["content"], seen["audience"], seen["differences"]) == (REWRITTEN, "public", ["content", "audience"])
    assert case["approval"]["audience"] == "prospects" and target(case["approval"]) == target(row)
    assert opened["new_use_blocked"] and view["uses"] == good[3]["uses"]
    refuse(site, path + "/uses", use(site.client, row), MARKETING, 5, 409, "COMPLIANCE_USAGE_DEVIATION_OPEN")

    ids = {"case_id": case["id"], "target_id": stop["id"]}
    order = {**ids, "reason": "合成擅改內容"}
    for actor in ("sales", AUDITOR):
        refuse(site, path + ROUTES[TAKEDOWN], order, actor, 5, 403, "AUTHORIZATION_DENIED")
    review = reviewed(site, TAKEDOWN, opened, order, SUPERVISOR)
    site.source.results[PLACEMENT] = stopped()
    review = reviewed(site, RECHECK, review, ids, SUPERVISOR)
    assert review["deviations"][0]["targets"][0]["status"] == "stopped" and len(site.source.lookups) == 1

    # The correction is a new revision. Its approval alone does not reopen the channel.
    view, _ = commit(site, path + "/versions", material(site, "合成更正稿"), MARKETING, 7, status=201)
    fixed = view["versions"][1]
    view = approve(site, submit(site, view, fixed), fixed)
    refuse(site, path + "/uses", use(site.client, fixed), MARKETING, 10, 409, "COMPLIANCE_USAGE_DEVIATION_OPEN")
    closing = {"case_id": case["id"], "reason": "合成複驗已止用",
               "evidence_asset_id": asset(site.client, f"合成複驗 {uuid4()}", REVIEWER)["asset_id"]}
    refuse(site, path + ROUTES[CLOSE], closing, SUPERVISOR, 10, 403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED", denied=1)
    refuse(site, path + ROUTES[CLOSE], closing, REVIEWER, 10, 409, "COMPLIANCE_FILING_INCOMPLETE")
    reviewed(site, CLOSE, filed(site, site.review(view["id"])), closing, REVIEWER)
    refuse(site, path + "/uses", use(site.client, row), MARKETING, 12, 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    site.publish(view, page(placement=PLACEMENT, content="合成更正稿"))
    view, _ = usage(site, {**view, "version": 12}, fixed)

    final = site.review(view["id"])
    assert [(item["revision"], item["content_status"]) for item in final["uses"]] == [
        (1, "matched"), (1, "deviated"), (2, "matched")]
    assert final["uses"][:2] == opened["uses"]
    for key in ("id", "opened_at", "use", "approval", "observations", "readback_reference"):
        assert final["deviations"][0][key] == case[key]
    assert view["versions"][0] == {**row, "state": "superseded"}
    original(site, USE, view["id"], *good)
    original(site, USE, view["id"], *bad)


def test_b_e02_a_missing_takedown_receipt_keeps_the_review_unfinished(site):
    view = site.approved()
    path, row = "/materials/" + view["id"], view["versions"][0]
    site.publish(view, page(placement=PLACEMENT, content=REWRITTEN),
                 page("social", "synthetic-post", content=REWRITTEN))
    view, _ = usage(site, view, row, deviates=True)
    review = site.review(view["id"])
    [case] = review["deviations"]
    ids = {item["channel"]: {"case_id": case["id"], "target_id": item["id"]} for item in case["targets"]}
    web, social = ids["website"]["target_id"], ids["social"]["target_id"]
    for channel in ids:
        review = reviewed(site, TAKEDOWN, review, {**ids[channel], "reason": "合成逐通路止用"}, SUPERVISOR)
    requests = {item["id"]: item["takedown"]["request_id"] for item in review["deviations"][0]["targets"]}

    # One channel confirms. The other has no receipt, then an inconclusive one.
    site.source.results[PLACEMENT] = stopped()
    review = reviewed(site, RECHECK, review, ids["website"], SUPERVISOR)
    closing = {"case_id": case["id"], "reason": "合成複驗結論",
               "evidence_asset_id": asset(site.client, f"合成複驗 {uuid4()}", REVIEWER)["asset_id"]}
    for result in (None, stopped(outcome="unknown", stopped_at=None)):
        site.source.results["synthetic-post"] = result
        review = reviewed(site, RECHECK, review, ids["social"], SUPERVISOR)
        assert review["deviations"][0]["takedown_summary"] == {"pending": [], "stopped": [web], "unknown": [social]}
        refuse(site, path + ROUTES[CLOSE], closing, REVIEWER, review["version"], 409, "COMPLIANCE_TAKEDOWN_INCOMPLETE")
    refuse(site, path + ROUTES[TAKEDOWN], {**ids["social"], "reason": "合成重送"}, SUPERVISOR, review["version"],
           409, "COMPLIANCE_TAKEDOWN_ALREADY_REQUESTED")
    refuse(site, path + "/uses", use(site.client, row), MARKETING, review["version"],
           409, "COMPLIANCE_USAGE_DEVIATION_OPEN")
    assert site.review(view["id"]) == review and review["deviations"][0]["state"] == "open"

    # Every look-up asked about the original request. Reliable evidence then allows an independent closure.
    site.source.results["synthetic-post"] = stopped()
    review = reviewed(site, RECHECK, review, ids["social"], SUPERVISOR)
    assert [item["request_id"] for item in site.source.lookups] == [requests[web], *[requests[social]] * 3]
    social_target = next(item for item in review["deviations"][0]["targets"] if item["id"] == social)
    assert [item["outcome"] for item in social_target["takedown"]["lookups"]] == ["unknown", "unknown", "stopped"]
    refuse(site, path + ROUTES[CLOSE], closing, SUPERVISOR, review["version"],
           403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED", denied=1)
    review = reviewed(site, CLOSE, filed(site, review), closing, REVIEWER)
    assert review["deviations"][0]["state"] == "closed" and review["deviations"][0]["use"] == case["use"]


# ---- UC-18-C ----------------------------------------------------------------


TRANSITION = {"existing_contracts": "合成過渡：舊契約沿用原版至期滿。", "in_flight_cases": "合成過渡：在途案件依送件時版本。"}


def policy(site, document, impact="合成影響：舊契約沿用原版至期滿，在途案件依送件時版本。", actor=REVIEWER, *,
           transition=TRANSITION):
    files = {name: asset(site.client, f"{document} {name} {uuid4()}", actor)["asset_id"]
             for name in ("document_asset_id", "training_asset_id", "filing_receipt_asset_id")}
    return {"service_scope": SCOPE, "document": document, "change_summary": f"合成修訂 {document}",
            "applicability": "合成新訂閱", "system_impact": impact, "filing_note": "合成送件紀錄", **files,
            **({"transition": transition} if transition else {})}


def propose(site, board, body, actor=REVIEWER):
    return commit(site, "/policies/versions", body, actor, board["version"], status=201)


def judged(site, board, document, action, reason="合成核定"):
    row = versions(board, document)[-1]
    body = ruling(site, row, action, reason, SUPERVISOR, service_scope=SCOPE, document=document)
    return *commit(site, "/policies/decisions", body, SUPERVISOR, board["version"]), body


def board_of(site):
    return read(site.client, "/policies", REVIEWER).json()


def enacted(site, documents):
    board = board_of(site)
    for document in documents:
        board = judged(site, propose(site, board, policy(site, document))[0], document, "approve")[0]
    return board


def new_service_material(site):
    view, _ = commit(site, "/materials", material(site, service_scope=SCOPE), MARKETING, None, status=201)
    [row] = view["versions"]
    return approve(site, submit(site, view, row), row), row


def cited(view):
    return {ref["document"]: ref["revision"] for ref in view["uses"][-1]["policy_versions"]}


def gates_closed(site):
    gates = read(site.client, "/service-gates", "entitlement-service").json()["items"]
    return [(gate["company_status"], gate["customer_display_allowed"], gate["service_activation_allowed"])
            for gate in gates] == [("TBD", False, False)] * 2


def test_c_n01_a_new_contract_version_applies_later_and_never_rewrites_history(desk):
    board = enacted(desk, DOCUMENTS)
    view, row = new_service_material(desk)
    view, before = usage(desk, view, row)
    assert cited(view) == dict.fromkeys(DOCUMENTS, 1)
    [first] = versions(board)
    body = policy(desk, "contract")
    refuse(desk, "/policies/versions", body, MARKETING, board["version"], 403, "AUTHORIZATION_DENIED")
    proposed_board, key = propose(desk, board, body)
    assert versions(proposed_board)[0] == first and versions(proposed_board)[1]["effective_at"] is None
    view, _ = usage(desk, view, row)
    assert cited(view)["contract"] == 1  # A submitted version is not yet applied.
    submitted = versions(proposed_board)[1]
    ruled = ruling(desk, submitted, "approve", "合成越權核定", service_scope=SCOPE, document="contract")
    refuse(desk, "/policies/decisions", ruled, REVIEWER, proposed_board["version"], 403, "AUTHORIZATION_DENIED")
    board, approved_key, approval = judged(desk, proposed_board, "contract", "approve")
    old, current = versions(board)
    assert old == {**first, "state": "superseded"} and current["state"] == "approved" and current["effective_at"]

    # The policy change wrote only the board. Earlier uses keep the versions they were made under.
    shown = read(desk.client, "/materials/" + view["id"]).json()
    assert shown == view
    view, _ = usage(desk, view, row)
    assert cited(view) == {**dict.fromkeys(DOCUMENTS, 1), "contract": 2} and view["uses"][:-1] == shown["uses"]
    assert all(not line["versions"] for line in board["lines"] if line["service_scope"] != SCOPE)
    assert gates_closed(desk)  # A simulated approval is not the company's.
    original(desk, USE, view["id"], *before)
    original(desk, PROPOSE, TENANT, proposed_board["version"] - 2, body, REVIEWER, proposed_board, key)
    original(desk, POLICY_DECIDE, TENANT, board["version"] - 2, approval, SUPERVISOR, board, approved_key)


def test_c_e01_an_assessment_missing_old_contracts_is_returned_and_supplemented(desk):
    board = enacted(desk, DOCUMENTS)
    view, row = new_service_material(desk)
    [first] = versions(board)
    omitted, complete = "合成影響：只列新訂閱。", "合成影響：舊契約沿用 v1 至期滿，在途案件依送件時版本。"
    board, _ = propose(desk, board, policy(desk, "contract", omitted, transition=None))
    gap = {"service_scope": SCOPE, "document": "contract", "revision": 2, "responsible_role": "contract_supervisor",
           "code": "transition"}
    assert board["open_items"] == [gap]
    early = ruling(desk, versions(board)[1], "approve", "合成漏列仍核定", SUPERVISOR, service_scope=SCOPE, document="contract")
    refuse(desk, "/policies/decisions", early, SUPERVISOR, board["version"], 409, "COMPLIANCE_POLICY_TRANSITION_REQUIRED")
    reason = "未列既有契約與在途案件的過渡規則。"
    returned_board, key, ruled = judged(desk, board, "contract", "return", reason)
    old, returned = versions(returned_board)
    assert old == first and (returned["state"], returned["effective_at"]) == ("returned", None)
    assert returned["decision"]["reason"] == reason and returned["system_impact"] == omitted
    late = ruling(desk, returned, "approve", "合成改判", SUPERVISOR, service_scope=SCOPE, document="contract")
    refuse(desk, "/policies/decisions", late, SUPERVISOR, returned_board["version"],
           409, "COMPLIANCE_SUBMITTED_VERSION_REQUIRED")
    view, _ = usage(desk, view, row)
    assert cited(view)["contract"] == 1

    # The supplement joins the same document line, so the omission and its correction stay comparable.
    board, _ = propose(desk, returned_board, policy(desk, "contract", complete, BOTH), BOTH)
    assert versions(board)[:2] == [old, returned] and versions(board)[2]["system_impact"] == complete
    assert versions(board)[2]["transition"] == TRANSITION and board["open_items"] == []
    own = ruling(desk, versions(board)[2], "approve", "合成自核", BOTH, service_scope=SCOPE, document="contract")
    refuse(desk, "/policies/decisions", own, BOTH, board["version"],
           403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED", denied=1)
    board = judged(desk, board, "contract", "approve")[0]
    assert [item["state"] for item in versions(board)] == ["superseded", "returned", "approved"]
    assert versions(board)[1] == returned
    view, _ = usage(desk, view, row)
    assert cited(view)["contract"] == 3
    original(desk, POLICY_DECIDE, TENANT, returned_board["version"] - 2, ruled, SUPERVISOR, returned_board, key)


def test_c_e02_missing_training_or_approval_keeps_the_new_rules_unapplied(desk):
    *ready, last = DOCUMENTS
    board = enacted(desk, ready)
    view, row = new_service_material(desk)
    path = "/materials/" + view["id"]

    def waiting():
        refuse(desk, path + "/uses", use(desk.client, row), MARKETING, 3, 409, "COMPLIANCE_POLICY_REVIEW_REQUIRED")
        assert USE not in read(desk.client, path).json()["allowed_actions"] and gates_closed(desk)

    waiting()
    body = policy(desk, last)
    incomplete = {key: value for key, value in body.items() if key != "training_asset_id"}
    for changed, code in ((incomplete, "COMPLIANCE_INVALID_REQUEST"),
                          ({**body, "training_asset_id": str(uuid4())}, "COMPLIANCE_EVIDENCE_UNAVAILABLE")):
        refuse(desk, "/policies/versions", changed, REVIEWER, board["version"], 422, code)
    assert board_of(desk)["lines"] == board["lines"]

    board, _ = propose(desk, board, policy(desk, last, actor=BOTH), BOTH)
    waiting()  # Submitted.
    own = ruling(desk, versions(board, last)[0], "approve", "合成例外繞過", BOTH, service_scope=SCOPE, document=last)
    refuse(desk, "/policies/decisions", own, BOTH, board["version"],
           403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED", denied=1)
    board = judged(desk, board, last, "return", "合成訓練尚未完成")[0]
    waiting()  # Returned.
    board, _ = propose(desk, board, body)
    [entry] = [item for item in versions(board, last) if item["state"] == "submitted"]
    assert entry["training_evidence"]["asset_id"] == body["training_asset_id"] and entry["effective_at"] is None
    waiting()
    board = judged(desk, board, last, "return", "合成改為先核定後補訓練")[0]
    board, _ = propose(desk, board, {**policy(desk, last), "training_asset_id": None})

    # Approved but not in force: the board names what is missing and who owes it.
    pending, decided, approval = judged(desk, board, last, "approve")
    entry = versions(pending, last)[2]
    assert (entry["state"], entry["effective_at"], entry["training_evidence"]) == ("pending_effective", None, None)
    assert [(item["code"], item["responsible_role"]) for item in pending["open_items"]] == [
        ("training_evidence", "compliance_reviewer")]
    waiting()
    selector = {"service_scope": SCOPE, "document": last, **target(entry)}

    def activation(actor):
        return {**selector, "reason": "合成生效查核",
                "evidence_asset_id": asset(desk.client, f"合成生效查核 {uuid4()}", actor)["asset_id"]}

    refuse(desk, "/policies/activations", activation(SUPERVISOR), SUPERVISOR, pending["version"],
           409, "COMPLIANCE_POLICY_PREREQUISITE_MISSING")
    supplement = {**selector, "training_asset_id": asset(desk.client, f"合成訓練 {uuid4()}", REVIEWER)["asset_id"],
                  "filing_receipt_asset_id": None, "note": "合成訓練補件"}
    refuse(desk, "/policies/supplements", supplement, MARKETING, pending["version"], 403, "AUTHORIZATION_DENIED")
    supplied, added = commit(desk, "/policies/supplements", supplement, REVIEWER, pending["version"])
    assert versions(supplied, last)[2]["training_evidence"] is None and supplied["open_items"] == []
    waiting()  # Complete, but nobody independent has confirmed it yet.
    refuse(desk, "/policies/activations", activation(REVIEWER), REVIEWER, supplied["version"],
           403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED", denied=1)
    confirmed = activation(SUPERVISOR)
    active, activated = commit(desk, "/policies/activations", confirmed, SUPERVISOR, supplied["version"])
    entry = versions(active, last)[2]
    assert entry["state"] == "approved" and entry["effective_at"] == entry["activation"]["at"] > entry["decision"]["at"]
    view, _ = usage(desk, view, row)
    assert cited(view) == {**dict.fromkeys(ready, 1), last: 3}
    assert gates_closed(desk)
    for operation, before, body, actor, saved, key in (
        (POLICY_DECIDE, board, approval, SUPERVISOR, pending, decided),
        (SUPPLEMENT, pending, supplement, REVIEWER, supplied, added),
        (ACTIVATE, supplied, confirmed, SUPERVISOR, active, activated),
    ):
        original(desk, operation, TENANT, before["version"] - 1, body, actor, saved, key)
