"""UC-18-A, B and C through the mounted HTTP routes: normal, returned and recovered.

UC-18-A, B and document role changes use the DEV-16 composition in memory and on a disposable
PostgreSQL. Other UC-18-C cases use a new in-memory application for an empty policy board.
The gaps found while writing these cases, and where each was closed, are listed in
ux5-subflow-behavior.md. Dates are examples of what an applicant might declare. No filing rule,
deadline or retention period of the company is assumed, and nothing contacts a real channel.
"""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID as TENANT
from modules.compliance import service, usage_review
from modules.compliance.policy import DOCUMENTS
from modules.compliance.service import (
    ACTIVATE, CREATE, DECIDE, POLICY_DECIDE, PROPOSE, REVISE, SUBMIT, SUPPLEMENT, USE,
)
from modules.compliance.usage_review import CLOSE, ESCALATE, FILE, RECHECK, TAKEDOWN, VERIFY
from qa.test_ux_v4_compliance import (
    AUDITOR, MARKETING, REVIEWER, SUPERVISOR, asset, checked, draft, platform, policy_assessment, problem, read,
    schemas, target, use, write,
)
from tests.modules.compliance.test_ux5_policy_applicability import SCOPE, versions
from tests.modules.compliance.test_ux5_postgres_recovery import counts, lookup
from tests.modules.compliance.test_ux5_usage_review import APPROVED, REWRITTEN, facts, page, stopped
from tests.modules.compliance.test_ux5_usage_review_http import (
    BOTH, OUTSIDER, PLACEMENT, ROUTES, Issuer, Site, application, mounted, site,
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
           transition=TRANSITION, assessed=True):
    files = {name: asset(site.client, f"{document} {name} {uuid4()}", actor)["asset_id"]
             for name in ("document_asset_id", "training_asset_id", "filing_receipt_asset_id")}
    return {"service_scope": SCOPE, "document": document, "change_summary": f"合成修訂 {document}",
            "applicability": "合成新訂閱", "system_impact": impact, "filing_note": "合成送件紀錄", **files,
            **(policy_assessment() if assessed else {}), **({"transition": transition} if transition else {})}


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


def test_c_e02_missing_training_or_approval_keeps_the_new_rules_unapplied(desk, monkeypatch, subtests):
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

    # Independence must still be provable in both the current board and the original receipt.
    approver = entry["activation"]["actor_id"]
    current = desk.store._aggregates[TENANT, service.POLICY, TENANT].state
    receipt = desk.store._receipts[TENANT, UUID(approver), f"m14.{ACTIVATE}", activated]
    proof = dict(operation=ACTIVATE, aggregate_id=str(TENANT), expected_version=supplied["version"] - 1,
                 idempotency_key=activated, payload=confirmed)
    for source, state in (("current", current), ("receipt", receipt.result.response)):
        supplement = versions(state, last)[-1]["supplements"][0]
        for actor_id in (approver, None):
            with subtests.test(source=source, actor_id=actor_id), monkeypatch.context() as change, effects(desk, 0):
                change.setitem(supplement, "actor_id", actor_id)
                assert lookup(desk.client, proof, SUPERVISOR) == {"kind": "unknown"}
    original(desk, ACTIVATE, TENANT, supplied["version"] - 1, confirmed, SUPERVISOR, active, activated)


# ---- Terms that travel with one revision ------------------------------------

NOW = datetime.now(timezone.utc)


def stamp(at):
    return at.isoformat().replace("+00:00", "Z")


def submitted(desk, **terms):
    view, _ = commit(desk, "/materials", material(desk, **terms), MARKETING, None, status=201)
    [row] = view["versions"]
    return submit(desk, view, row), row


def claim(text, basis, source):
    return {"text": text, "kind": "performance", "performance_basis": basis, "source_ref": source, "data_as_of": "2026-11-30"}


def test_a_pool_result_cannot_come_back_as_the_customers_own(desk):
    pool = claim("合成 pool 年化報酬", "pool", "research:synthetic-pool")
    refuse(desk, "/materials", material(desk, claims=[{**pool, "performance_basis": None}]), MARKETING, None,
           422, "COMPLIANCE_CLAIM_BASIS_INVALID")
    view, row = submitted(desk, claims=[pool, claim("合成無來源績效", "model", None)], disclosure="合成揭露")
    path = f"/materials/{view['id']}"
    assert view["claim_gaps"] == [{"claim_index": 1, "code": "source_missing"}]
    refuse(desk, path + "/decisions", ruling(desk, row, "approve", "合成核准"), REVIEWER, 2, 409, "COMPLIANCE_CLAIM_UNSUPPORTED")
    finding = {"claim_index": 1, "location": "第 2 段", "category": "missing_evidence", "comment": "合成修正要求"}
    refuse(desk, path + "/decisions", {**ruling(desk, row, "return", "合成退修"), "findings": [{**finding, "claim_index": 2}]},
           REVIEWER, 2, 422, "COMPLIANCE_FINDING_CLAIM_NOT_FOUND")
    view, _ = commit(desk, path + "/decisions", {**ruling(desk, row, "return", "合成退修"), "findings": [finding]}, REVIEWER, 2)
    assert view["versions"][0]["decisions"][0]["findings"] == [finding]

    renamed = {**pool, "performance_basis": "customer_actual"}
    view, _ = commit(desk, path + "/versions", material(desk, claims=[renamed]), MARKETING, 3, status=201)
    second = view["versions"][1]
    view = submit(desk, view, second)
    assert view["claim_gaps"] == [{"claim_index": 0, "code": "performance_basis_changed"}]
    refuse(desk, path + "/decisions", ruling(desk, second, "approve", "合成核准"), REVIEWER, 5, 409, "COMPLIANCE_CLAIM_UNSUPPORTED")
    assert view["effective_revision"] is None and view["versions"][0]["claims"][0] == pool


def test_same_revision_cannot_label_one_source_as_model_and_customer(desk):
    model = claim("模型報酬", "model", "research:synthetic-model")
    customer = claim("客戶實績", "customer_actual", model["source_ref"])
    view, row = submitted(desk, claims=[customer, model])
    path = f"/materials/{view['id']}/decisions"
    refuse(desk, path, ruling(desk, row, "approve", "同一數據"), REVIEWER, 2, 409, "COMPLIANCE_CLAIM_UNSUPPORTED")
    assert view["claim_gaps"] == [{"claim_index": 0, "code": "performance_basis_changed"}]
    clean, row = submitted(desk, claims=[{**customer, "source_ref": "research:synthetic-account"}, model])
    assert approve(desk, clean, row)["effective_revision"] == 1


def test_an_expired_approval_covers_no_new_use_and_is_not_inherited(desk, monkeypatch):
    period = {"valid_from": stamp(NOW - timedelta(days=1)), "valid_until": stamp(NOW + timedelta(days=30))}
    refuse(desk, "/materials", material(desk, valid_from=period["valid_until"], valid_until=period["valid_from"]), MARKETING,
           None, 422, "COMPLIANCE_VALIDITY_PERIOD_INVALID")
    partial = material(desk, **period)
    del partial["valid_until"]
    refuse(desk, "/materials", partial, MARKETING, None,
           422, "COMPLIANCE_VALIDITY_PERIOD_INVALID")
    view, row = submitted(desk, **period)
    view = approve(desk, view, row)
    path = f"/materials/{view['id']}"
    assert view["approval_period"] == "in_period"
    view, _ = usage(desk, view, row, placement_ref="within-period")

    later = NOW + timedelta(days=31)
    monkeypatch.setattr(service, "utc_now", lambda: later)
    shown = read(desk.client, path).json()
    assert shown["approval_period"] == "expired" and USE not in shown["allowed_actions"] and shown["uses"] == view["uses"]
    [listed] = [item for item in read(desk.client, "/materials").json()["items"] if item["id"] == view["id"]]
    assert listed["approval_period"] == "expired"
    refuse_late(desk, path, row, view["version"])
    # Asking again with the same dates cannot extend anything. New dates need their own approval.
    view, _ = commit(desk, path + "/versions", material(desk, **period), MARKETING, view["version"], status=201)
    view = submit(desk, view, view["versions"][1])
    refuse(desk, path + "/decisions", ruling(desk, view["versions"][1], "approve", "合成延用"), REVIEWER,
           view["version"], 409, "COMPLIANCE_APPROVAL_EXPIRED")


def test_undated_draft_can_only_be_revised_and_preserves_its_original_receipt(desk):
    body = material(desk)
    del body["valid_from"], body["valid_until"]
    first, key = commit(desk, "/materials", body, MARKETING, None, status=201)
    path = f"/materials/{first['id']}"
    [row] = first["versions"]
    refuse(desk, path + "/submissions", target(row), MARKETING, 1, 409, "COMPLIANCE_APPROVAL_UNDECLARED")
    assert first["allowed_actions"] == [REVISE]
    revised, _ = commit(desk, path + "/versions", material(desk), MARKETING, 1, status=201)
    assert revised["versions"][0] == {**row, "state": "superseded"}
    second = revised["versions"][1]
    approved = approve(desk, submit(desk, revised, second), second)
    assert approved["effective_revision"] == 2 and USE not in approved["allowed_actions"]
    assert USE in read(desk.client, path, MARKETING).json()["allowed_actions"]
    original(desk, CREATE, first["id"], 0, body, MARKETING, first, key)


def test_approval_includes_both_declared_instants_only(desk, monkeypatch):
    start, end = NOW + timedelta(days=1), NOW + timedelta(days=2)
    view, row = submitted(desk, valid_from=stamp(start), valid_until=stamp(end))
    view = approve(desk, view, row)
    path = f"/materials/{view['id']}"
    tick = timedelta(microseconds=1)
    for at, status in ((start - tick, "not_started"), (start, "in_period"),
                       (end, "in_period"), (end + tick, "expired")):
        monkeypatch.setattr(service, "utc_now", lambda: at)
        shown = read(desk.client, path).json()
        assert shown["approval_period"] == status
        assert (USE in shown["allowed_actions"]) == (status == "in_period")
        if status == "in_period":
            view, _ = usage(desk, view, row)
        else:
            with effects(desk, 0):
                problem(write(desk.client, path + "/uses", use(desk.client, row), version=view["version"]),
                        409, f"COMPLIANCE_APPROVAL_{status.upper()}")


def refuse_late(desk, path, row, version):
    # The channel is asked once, because a page still live after expiry would be a deviation.
    problem(write(desk.client, path + "/uses", use(desk.client, row), version=version), 409, "COMPLIANCE_APPROVAL_EXPIRED")
    assert read(desk.client, path).json()["version"] == version


def test_an_event_keeps_qualified_speakers_and_only_real_consent(desk, monkeypatch):
    view = desk.approved()
    path, row = f"/materials/{view['id']}", view["versions"][0]
    later = datetime.now(timezone.utc) + timedelta(hours=3)
    monkeypatch.setattr(service, "utc_now", lambda: later)
    held = {"held_at": stamp(later - timedelta(hours=2)), "ended_at": stamp(later - timedelta(hours=1)), "attendees": 40,
            "speakers": [{"name": "合成講者", "qualification_ref": "synthetic-qualification", "qualification_valid_until": None}],
            "consent_refs": ["contact-a", "contact-b"],
            "consent_evidence_asset_id": asset(desk.client, f"合成同意 {uuid4()}")["asset_id"]}
    expired = [{**held["speakers"][0], "qualification_valid_until": "2020-01-01"}]
    for change, status, code in (
        ({"speakers": expired}, 409, "COMPLIANCE_SPEAKER_NOT_QUALIFIED"),
        ({"ended_at": stamp(later - timedelta(hours=3))}, 422, "COMPLIANCE_ACTIVITY_TIME_INVALID"),
        ({"held_at": stamp(later - timedelta(days=2))}, 409, "COMPLIANCE_ACTIVITY_OUTSIDE_APPROVAL"),
        ({"attendees": 1}, 422, "COMPLIANCE_CONSENT_COUNT_INVALID"),
        ({"consent_evidence_asset_id": None}, 422, "COMPLIANCE_CONSENT_EVIDENCE_REQUIRED"),
    ):
        refuse(desk, path + "/uses", use(desk.client, row, activity={**held, **change}), MARKETING, 3, status, code)

    view, _ = usage(desk, view, row, placement_ref="event-1", activity=held, cost_twd_cents=900, opportunities=0, conversions=0)
    again = {**held, "consent_refs": ["contact-b", "contact-c"],
             "consent_evidence_asset_id": asset(desk.client, f"合成同意 {uuid4()}")["asset_id"]}
    view, _ = usage(desk, view, row, placement_ref="event-2", activity=again, cost_twd_cents=300, opportunities=0, conversions=0)
    [total] = view["metrics_by_source"]
    # Eighty people attended, three agreed to be contacted, and none of them is an opportunity yet.
    assert (total["consented_contacts"], total["cost_per_consented_contact_twd_cents"], total["opportunities"]) == (3, 400, 0)
    assert view["uses"][0]["consent_evidence"]["asset_id"] == held["consent_evidence_asset_id"]


def test_consent_refs_stay_unique_after_trimming_and_keep_internal_spaces(site, schemas):
    view, row = submitted(site, purpose="event", channel="event")
    approved = approve(site, view, row)
    path = f"/materials/{view['id']}"
    at = stamp(datetime.now(timezone.utc))
    activity = {
        "held_at": at, "ended_at": at, "attendees": 2,
        "speakers": [{"name": "合成講者", "qualification_ref": "synthetic", "qualification_valid_until": None}],
        "consent_evidence_asset_id": asset(site.client, f"合成同意 {uuid4()}")["asset_id"],
        "consent_refs": ["contact A", " contact A "],
    }
    body = use(site.client, row, activity=activity)
    refuse(site, path + "/uses", body, MARKETING, approved["version"], 422, "COMPLIANCE_INVALID_REQUEST")

    # Fix only the second reference. The original evidence and version must still be usable.
    body["activity"]["consent_refs"][1] = " contactA "
    saved, key = commit(site, path + "/uses", body, MARKETING, approved["version"], status=201)
    shown = checked(read(site.client, path), 200, schemas, "ComplianceMaterial")
    [record] = shown["uses"]
    assert record["activity"]["consent_refs"] == ["contact A", "contactA"]
    assert shown["metrics_by_source"][0]["consented_contacts"] == 2
    original(site, USE, view["id"], approved["version"], body, MARKETING, saved, key)


def test_an_event_without_its_speakers_is_recorded_but_not_confirmed(desk, monkeypatch):
    view, row = submitted(desk, purpose="event", channel="event")
    view = approve(desk, view, row)
    path = f"/materials/{view['id']}"
    later = datetime.now(timezone.utc) + timedelta(hours=3)
    for module in (service, usage_review):
        monkeypatch.setattr(module, "utc_now", lambda: later)
    held = {"held_at": stamp(later - timedelta(hours=2)), "ended_at": stamp(later - timedelta(hours=1)), "attendees": 0,
            "speakers": [{"name": "合成講者", "qualification_ref": "synthetic-qualification", "qualification_valid_until": None}],
            "consent_refs": [], "consent_evidence_asset_id": None}
    desk.publish(view, page(placement=PLACEMENT, channel="event", purpose="event"))
    for extra in ({}, {"activity": held}):
        view, _ = usage(desk, view, row, **extra)
    review = desk.review(view["id"])
    for item in review["uses"]:
        filing = {"subject_id": item["id"], "requirement": "not_required", "basis": "合成逐案判斷", "receipt_asset_id": None}
        review, _ = commit(desk, path + "/usage-review/filings", filing, REVIEWER, review["version"])

    def confirmation(item):
        return {"use_id": item["id"], "reason": "合成確認",
                "evidence_asset_id": asset(desk.client, f"合成確認 {uuid4()}", REVIEWER)["asset_id"]}

    bare, full = review["uses"]
    assert (bare["content_status"], full["content_status"]) == ("matched", "matched")
    offered = read(desk.client, path + "/usage-review", REVIEWER).json()["allowed_actions"]
    assert [item["subject_id"] for item in offered if item["action"] == usage_review.CONFIRM] == [full["id"]]
    refuse(desk, path + "/usage-review/confirmations", confirmation(bare), REVIEWER, review["version"],
           409, "COMPLIANCE_ACTIVITY_EVIDENCE_MISSING")
    review, _ = commit(desk, path + "/usage-review/confirmations", confirmation(full), REVIEWER, review["version"])
    assert [item["confirmation"] is None for item in review["uses"]] == [True, False]


def test_a_page_still_live_after_expiry_becomes_tracked_work(desk, monkeypatch):
    view, row = submitted(desk, valid_from=stamp(NOW - timedelta(days=1)), valid_until=stamp(NOW + timedelta(days=1)))
    view = approve(desk, view, row)
    view, _ = usage(desk, view, row)
    used_id = view["uses"][0]["id"]
    # Two days later the channel still shows the approved text.
    monkeypatch.setattr(usage_review, "utc_now", lambda: NOW + timedelta(days=3))
    desk.publish(view, page(placement=PLACEMENT, age=-timedelta(days=2)))
    review, _ = commit(desk, f"/materials/{view['id']}/usage-review/use-checks", {"use_id": used_id}, MARKETING, view["version"])
    [case] = review["deviations"]
    assert case["use"]["id"] == used_id and case["targets"][0]["differences"] == ["period"] and review["new_use_blocked"]


def test_unverified_recheck_retains_prior_capture_without_allowing_confirmation(desk):
    view = desk.approved()
    desk.publish(view, page(placement=PLACEMENT))
    view, sent = usage(desk, view, view["versions"][0])
    path = f"/materials/{view['id']}/usage-review"
    [entry] = desk.review(view["id"])["uses"]
    assert entry["content_status"] == "matched"
    filing = {"subject_id": entry["id"], "requirement": "not_required", "basis": "合成判斷", "receipt_asset_id": None}
    review, _ = commit(desk, path + "/filings", filing, REVIEWER, view["version"])
    desk.source.pages.clear()
    body = {"use_id": entry["id"]}
    unknown, _ = commit(desk, path + "/use-checks", body, REVIEWER, review["version"])
    [shown] = unknown["uses"]
    assert shown["content_status"] == "content_unverified" and shown["match"] == entry["match"]
    assert not unknown["matched_metrics_by_source"] and usage_review.CONFIRM not in desk.offered(view["id"], REVIEWER)
    decision = {**body, "reason": "合成比對", "evidence_asset_id": asset(desk.client, "合成確認", REVIEWER)["asset_id"]}
    refuse(desk, path + "/confirmations", decision, REVIEWER, unknown["version"], 409,
           "COMPLIANCE_USAGE_CONTENT_UNVERIFIED")
    desk.publish(view, page(placement=PLACEMENT))
    verified, _ = commit(desk, path + "/use-checks", body, REVIEWER, unknown["version"])
    assert [check["status"] for check in verified["uses"][0]["checks"]] == ["content_unverified", "matched"]
    assert verified["matched_metrics_by_source"] and usage_review.CONFIRM in desk.offered(view["id"], REVIEWER)
    confirmed, _ = commit(desk, path + "/confirmations", decision, REVIEWER, verified["version"])
    assert confirmed["uses"][0]["confirmation"]["reason"] == decision["reason"]
    original(desk, USE, view["id"], *sent)


SOURCE = {"type": "product_decision", "ref": "decision-synthetic"}
IMPACTS = [{"area": area, "affected": area == "contract", "reference": "UC-18", "detail": "合成逐項判斷"}
           for area in ("policy", "contract", "disclosure", "permission", "rule", "training")]


@pytest.mark.parametrize("returned_first", [False, True], ids=["new", "resubmitted"])
def test_f2_omitting_the_entire_assessment_never_permits_approval(desk, schemas, returned_first):
    owner = "contract-supervisor"
    board = board_of(desk)
    bare = policy(desk, "contract", actor=owner, transition=None, assessed=False)
    impacts = [f"impact:{item['area']}" for item in IMPACTS]

    def reject_approval(submitted, code):
        row = versions(submitted)[-1]
        decision = ruling(desk, row, "approve", "合成核定", SUPERVISOR, service_scope=SCOPE, document="contract")
        refuse(desk, "/policies/decisions", decision, SUPERVISOR, submitted["version"], 409, code)
        assert board_of(desk)["lines"] == submitted["lines"] and gates_closed(desk)

    if returned_first:
        first, _ = propose(desk, board, {**bare, "change_source": SOURCE, "applies": True}, owner)
        assert [item["code"] for item in first["open_items"]] == impacts
        reject_approval(first, "COMPLIANCE_POLICY_IMPACT_INCOMPLETE")
        board = judged(desk, first, "contract", "return", "請補六類影響")[0]

    submitted, key = propose(desk, board, bare, owner)
    reject_approval(submitted, "COMPLIANCE_CHANGE_SOURCE_REQUIRED")
    visible = checked(read(desk.client, "/policies", SUPERVISOR), 200, schemas, "CompliancePolicyBoard")
    assert POLICY_DECIDE in visible["allowed_actions"] and ACTIVATE not in visible["allowed_actions"]
    assert visible["open_items"] == submitted["open_items"] == [
        {"service_scope": SCOPE, "document": "contract", "revision": len(versions(submitted)),
         "code": code, "responsible_role": "contract_supervisor"} for code in ["change_source", *impacts]]
    returned, return_key, body = judged(desk, submitted, "contract", "return", "請補來源與六類影響")
    corrected, _ = propose(desk, returned, {**bare, "change_source": SOURCE, "applies": True, "impacts": IMPACTS}, owner)
    final = judged(desk, corrected, "contract", "approve")[0]
    *history, current = versions(final)
    assert history == versions(returned) and all(row["state"] == "returned" and not row["effective_at"] for row in history)
    assert current["state"] == "approved" and current["effective_at"] and not final["open_items"]
    original(desk, PROPOSE, TENANT, board["version"] - 1, bare, owner, submitted, key)
    original(desk, POLICY_DECIDE, TENANT, submitted["version"] - 1, body, SUPERVISOR, returned, return_key)


@pytest.mark.parametrize("assessment,code", [
    ({}, "COMPLIANCE_CHANGE_SOURCE_REQUIRED"),
    ({"change_source": SOURCE, "impacts": IMPACTS[:-1]}, "COMPLIANCE_POLICY_IMPACT_INCOMPLETE"),
])
def test_f2_incomplete_legacy_pending_version_cannot_activate(desk, schemas, assessment, code):
    body = {**policy(desk, "contract", assessed=False), **assessment}
    submitted, key = propose(desk, board_of(desk), body)
    # Model the prior release's pending state in the memory store. Keep the submitted
    # fields and digest intact, with all prerequisite attachments available.
    row = versions(desk.store._aggregates[TENANT, service.POLICY, TENANT].state)[0]
    row["state"] = "pending_effective"
    evidence = asset(desk.client, "合成舊版核定依據", SUPERVISOR)
    row["decision"] = {"decision": "approve", "reason": "合成舊版核定", "at": row["created_at"],
                       "actor_id": str(Issuer._principals[f"Bearer synthetic-{SUPERVISOR}"].actor_id),
                       "evidence": {name: evidence[name] for name in ("asset_id", "label", "sha256")}}
    board = checked(read(desk.client, "/policies", SUPERVISOR), 200, schemas, "CompliancePolicyBoard")
    assert ACTIVATE not in board["allowed_actions"]
    assert board["open_items"] == submitted["open_items"]
    confirm = {"service_scope": SCOPE, "document": "contract", **target(row), "reason": "合成生效查核",
               "evidence_asset_id": asset(desk.client, "合成生效查核依據", SUPERVISOR)["asset_id"]}
    refuse(desk, "/policies/activations", confirm, SUPERVISOR, board["version"], 409, code)
    assert board_of(desk)["lines"] == board["lines"]
    replacement, _ = propose(desk, board, policy(desk, "contract"))
    previous, current = versions(judged(desk, replacement, "contract", "approve")[0])
    assert previous["state"] == "superseded" and previous["effective_at"] is None
    assert current["state"] == "approved" and current["effective_at"]
    original(desk, PROPOSE, TENANT, 0, body, REVIEWER, submitted, key)


def test_a_change_that_does_not_apply_keeps_its_reason_and_the_version_in_force(desk):
    board = enacted(desk, ("contract",))
    [first] = versions(board)
    body = {**policy(desk, "contract", transition=None, assessed=False), "applies": False,
            "applicability": "合成決策只調整未提供的服務，現行契約不受影響。"}
    refuse(desk, "/policies/versions", body, REVIEWER, board["version"], 422, "COMPLIANCE_CHANGE_SOURCE_REQUIRED")
    board, _ = propose(desk, board, {**body, "change_source": SOURCE})
    assert board["open_items"] == []
    board = judged(desk, board, "contract", "approve", "合成確認不適用")[0]
    kept, ruled = versions(board)
    assert kept == first and (ruled["state"], ruled["effective_at"], ruled["applicability"]) == (
        "not_applicable", None, body["applicability"])
    assert ruled["change_source"] == SOURCE and ruled["decision"]["reason"] == "合成確認不適用"


def test_structured_assessment_cannot_drop_its_source_to_skip_impacts(desk, monkeypatch):
    body = policy(desk, "contract", assessed=False)
    for extra in ({"impacts": IMPACTS[:1]}, {"applies": True}, {"effective_from": stamp(NOW)}):
        refuse(desk, "/policies/versions", {**body, **extra}, REVIEWER, 1, 422, "COMPLIANCE_CHANGE_SOURCE_REQUIRED")

    # Seed a previously accepted incomplete submission. All decisions use the current checks.
    old = {**body, "impacts": IMPACTS[:1]}
    with monkeypatch.context() as before:
        before.setattr(service.policy, "missing_change_source", lambda row: False)
        submitted, key = propose(desk, board_of(desk), old)
    row = versions(submitted)[0]
    decision = ruling(desk, row, "approve", "合成核定", SUPERVISOR, service_scope=SCOPE, document="contract")
    refuse(desk, "/policies/decisions", decision, SUPERVISOR, submitted["version"], 409, "COMPLIANCE_CHANGE_SOURCE_REQUIRED")
    board = judged(desk, submitted, "contract", "return")[0]
    board, _ = propose(desk, board, {**body, "change_source": SOURCE, "impacts": IMPACTS})
    final = judged(desk, board, "contract", "approve")[0]
    assert [item["state"] for item in versions(final)] == ["returned", "approved"]
    assert final["open_items"] == []
    original(desk, PROPOSE, TENANT, 0, old, REVIEWER, submitted, key)


def test_named_impacts_and_the_effective_date_both_hold_a_version_back(desk, monkeypatch):
    start = NOW + timedelta(days=10)
    body = {**policy(desk, "contract"), "change_source": SOURCE, "effective_from": stamp(start)}
    board, _ = propose(desk, board_of(desk), {**body, "impacts": IMPACTS[:-1]})
    assert [(item["code"], item["responsible_role"]) for item in board["open_items"]] == [
        ("impact:training", "contract_supervisor"), ("effective_from", "compliance_supervisor")]
    row = versions(board)[0]
    refuse(desk, "/policies/decisions", ruling(desk, row, "approve", "合成核定", SUPERVISOR, service_scope=SCOPE, document="contract"),
           SUPERVISOR, board["version"], 409, "COMPLIANCE_POLICY_IMPACT_INCOMPLETE")
    board = judged(desk, board, "contract", "return")[0]
    board, _ = propose(desk, board, {**body, "impacts": IMPACTS})
    board = judged(desk, board, "contract", "approve")[0]
    waiting = versions(board)[1]
    assert waiting["state"] == "pending_effective" and [item["code"] for item in board["open_items"]] == ["effective_from"]
    confirm = {"service_scope": SCOPE, "document": "contract", **target(waiting), "reason": "合成生效查核",
               "evidence_asset_id": asset(desk.client, f"合成生效查核 {uuid4()}", SUPERVISOR)["asset_id"]}
    refuse(desk, "/policies/activations", confirm, SUPERVISOR, board["version"], 409, "COMPLIANCE_POLICY_NOT_YET_DUE")
    monkeypatch.setattr(service, "utc_now", lambda: start)
    board, _ = commit(desk, "/policies/activations", confirm, SUPERVISOR, board["version"])
    assert versions(board)[1]["state"] == "approved" and board["open_items"] == []


@pytest.mark.parametrize("document,allowed", [("contract", True), ("disclosure", False)])
def test_a_responsible_role_prepares_only_its_own_document(desk, schemas, document, allowed):
    owner = "contract-supervisor"
    board = checked(read(desk.client, "/policies", owner), 200, schemas, "CompliancePolicyBoard")
    assert board["owned_documents"] == ["contract"]
    body = policy(desk, document, actor=owner)
    if allowed:
        board, _ = propose(desk, board, body, owner)
        assert versions(board, document)[0]["state"] == "submitted"
    else:
        refuse(desk, "/policies/versions", body, owner, 1, 403, "COMPLIANCE_POLICY_DOCUMENT_ROLE_REQUIRED", denied=1)
    problem(read(desk.client, "/materials", owner), 403, "AUTHORIZATION_DENIED")


def test_document_role_change_precedes_replay_lookup_and_version_checks(site, monkeypatch, subtests):
    # Use the same tenant and actor (also installed by the PostgreSQL fixture) throughout.
    marker = "Bearer synthetic-colleague"
    dual = replace(Issuer._principals[marker], roles=frozenset({"compliance_reviewer", "contract_supervisor"}))
    monkeypatch.setitem(Issuer._principals, marker, dual)
    document = "business_plan_v25"
    body = policy(site, document, actor=COLLEAGUE)
    training = body["training_asset_id"]
    body["training_asset_id"] = None
    submitted, proposed = propose(site, board_of(site), body, COLLEAGUE)
    pending, _, _ = judged(site, submitted, document, "approve")
    row = versions(pending, document)[-1]
    assert row["state"] == "pending_effective"
    supplement = {**target(row), "service_scope": SCOPE, "document": document, "note": "合成訓練補件",
                  "training_asset_id": training, "filing_receipt_asset_id": None}
    supplied, added = commit(site, "/policies/supplements", supplement, COLLEAGUE, pending["version"])
    commands = (
        (PROPOSE, "/policies/versions", body, proposed, submitted, 201),
        (SUPPLEMENT, "/policies/supplements", supplement, added, supplied, 200),
    )

    monkeypatch.setitem(Issuer._principals, marker, replace(dual, roles=frozenset({"contract_supervisor"})))
    assert read(site.client, "/policies", COLLEAGUE).json()["owned_documents"] == ["contract"]
    code = "COMPLIANCE_POLICY_DOCUMENT_ROLE_REQUIRED"
    reader = service.ComplianceService(site.client.app.state.runtime, None, register_handlers=False)
    for op, path, payload, key, saved, _ in commands:
        version = saved["version"] - 1  # The HTTP board version starts at 1.
        proof = dict(operation=op, aggregate_id=str(TENANT), expected_version=version - 1,
                     idempotency_key=key, payload=payload)
        with subtests.test(op=op, action="lookup"), effects(site, 0):
            assert lookup(site.client, proof, COLLEAGUE, status=403)["code"] == code
        # Direct callers don't have the HTTP route's schema validation.
        with effects(site, 0):
            for invalid in (None, {}, {"document": []}, {"document": "unlisted"}):
                malformed = {**proof, "payload": invalid}
                assert reader.lookup_command_receipt(Issuer._principals[marker], **malformed) == {"kind": "unknown"}
        for action, match, request_key in (("replay", version, key), ("stale", version, None),
                                           ("current", supplied["version"], None)):
            with subtests.test(op=op, action=action), effects(site, 0, denied=1):
                response = write(site.client, path, payload, COLLEAGUE, version=match, key=request_key)
                problem(response, 403, code)
                assert "Idempotency-Replayed" not in response.headers

    # Restoring responsibility recovers the original results without another write.
    monkeypatch.setitem(Issuer._principals, marker, dual)
    for op, path, payload, key, saved, status in commands:
        version = saved["version"] - 1
        with effects(site, 0):
            response = write(site.client, path, payload, COLLEAGUE, version=version, key=key)
            assert response.status_code == status and response.headers["Idempotency-Replayed"] == "true"
            assert response.json() == saved
        original(site, op, TENANT, version - 1, payload, COLLEAGUE, saved, key)
    assert board_of(site)["lines"] == supplied["lines"]


# ---- UC-18-B E02: withdrawing an approval that is still in use ---------------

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


def test_stop_receipt_belongs_to_one_request_even_when_materials_share_a_placement(platform):
    client, runtime = platform
    desk = Site(client, runtime.compliance_usage_source)

    def request_stop():
        approved = desk.approved()
        view, _ = usage(desk, approved, approved["versions"][0], placement_ref=POST)
        withdraw(desk, view)
        review = desk.review(view["id"])
        return desk.step(TAKEDOWN, review, MARKETING)

    def declare(**extra):
        return client.post("/internal/platform/world/compliance-channel",
                           headers={"Authorization": "Bearer synthetic-platform-admin"},
                           json={"kind": "takedown", "channel": "website", "placement_ref": POST,
                                 "outcome": "stopped", **extra})

    def stop_target(review):
        return places(review["deviations"][0])[POST]

    first, second = request_stop(), request_stop()
    first_id = stop_target(first)["takedown"]["request_id"]
    assert first_id != stop_target(second)["takedown"]["request_id"]
    unbound = declare()
    second = desk.step(RECHECK, second, MARKETING)
    assert stop_target(second)["status"] == "unknown"
    problem(unbound, 422, "SYNTHETIC_CHANNEL_FACT_INVALID")
    assert declare(request_id=first_id).status_code == 201
    first = desk.step(RECHECK, first, MARKETING)
    assert stop_target(first)["status"] == "stopped"
    second = desk.step(RECHECK, second, MARKETING)
    assert stop_target(second)["status"] == "unknown"
    assert stop_target(second)["takedown"]["receipt"] is None
    assert second["new_use_blocked"]


@pytest.fixture(params=["synthetic", "independent"])
def handoff_site(request):
    from fastapi.testclient import TestClient

    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from modules.compliance.channel import SyntheticChannel
    from qa.test_ux_v4_compliance import TestAuthenticator

    reader = SyntheticChannel(TENANT) if request.param == "independent" else None
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=TestAuthenticator(),
                                        compliance_handoffs=reader)
    with TestClient(create_app(runtime)) as client:
        yield Site(client, runtime.compliance_usage_source), reader


def test_activity_allocation_and_incident_acceptance_never_rewrite_receipts(handoff_site, monkeypatch, schemas):
    desk, reader = handoff_site
    client = desk.client
    view, row = submitted(desk, purpose="event", channel="event")
    approved = approve(desk, view, row)
    at = stamp(datetime.now(timezone.utc))
    session = {"held_at": at, "ended_at": at, "attendees": 2, "consent_refs": [], "consent_evidence_asset_id": None,
               "speakers": [{"name": "合成講者", "qualification_ref": "synthetic", "qualification_valid_until": None}]}
    used_view, sent = usage(desk, approved, row, activity=session, cost_twd_cents=900, opportunities=0, conversions=0)
    uid = view["id"]
    path = f"/materials/{uid}/usage-review"
    [actual] = used_view["uses"]
    withdrawn, _ = withdraw(desk, used_view)
    review = desk.review(uid)
    [case] = review["deviations"]
    review, _ = step(desk, FILE, review, {"subject_id": case["id"], "requirement": "required",
                                         "basis": "合成逐案判斷", "receipt_asset_id": None}, REVIEWER)
    review, transfer = step(desk, ESCALATE, review, {"case_id": case["id"], "reason": "合成缺回執"}, REVIEWER)
    escalation = review["deviations"][0]["escalation"]
    assert escalation["incident_ref"] is None and "expense" not in review["uses"][0]
    assert review["version"] == withdrawn["version"] + 2

    def declare(body, actor="platform-admin"):
        return client.post("/internal/platform/world/compliance-channel", json=body,
                           headers={"Authorization": f"Bearer synthetic-{actor}"}).status_code

    incident = dict(kind="incident_accepted", material_id=uid, escalation_id=escalation["id"], incident_id=str(uuid4()))
    allocation = dict(kind="activity_expense", material_id=uid, use_id=actual["id"], source_ref=actual["source_ref"],
                      voucher_id=str(uuid4()), allocation_version=2, amount_twd_cents=750)
    for body in (incident, allocation):
        assert declare(body, MARKETING) == 403
        assert declare({**body, "material_id": str(uuid4())}) == 201
    assert desk.review(uid) == review
    assert declare(incident) == declare(allocation) == 201
    assert declare({**incident, "incident_id": str(uuid4())}) == 409
    assert declare({**allocation, "allocation_version": 1}) == 409
    if reader is not None:
        # Even the platform administrator's channel declarations cannot fill a missing projection.
        assert desk.review(uid) == review
        incident = {**incident, "incident_id": str(uuid4())}
        allocation = {**allocation, "amount_twd_cents": 735}
        reader.declare(TENANT, incident)
        reader.declare(TENANT, allocation)
    else:
        reader = desk.source
    with effects(desk, 0):
        shown = facts(checked(read(client, path, AUDITOR), 200, schemas, "ComplianceUsageReview"))
        assert shown["version"] == review["version"] and shown["new_use_blocked"]
        [opened] = shown["deviations"]
        assert opened["state"] == "open" and opened["escalation"]["incident_ref"] == incident["incident_id"]
        assert shown["uses"][0]["cost_twd_cents"] == 900
        assert shown["uses"][0]["expense"] == {key: allocation[key] for key in (
            "voucher_id", "allocation_version", "amount_twd_cents")}
        assert read(client, path, "other-tenant").status_code == 404
    original(desk, USE, uid, *sent)
    original(desk, ESCALATE, uid, *transfer)
    # A broken projection cannot turn a different tenant's spending into ours.
    expense = reader.activity_expense(TENANT, UUID(uid), UUID(actual["id"]))
    accepted = reader.accepted_incident(TENANT, UUID(uid), UUID(escalation["id"]))
    for name, record in (
        ("activity_expense", replace(expense, tenant_id=uuid4())),
        ("activity_expense", replace(expense, source_ref="another-source")),
        ("activity_expense", replace(expense, use_id=uuid4())),
        ("accepted_incident", replace(accepted, escalation_id=uuid4())),
        ("accepted_incident", replace(accepted, accepted_at=NOW - timedelta(days=1))),
    ):
        with monkeypatch.context() as scoped:
            scoped.setattr(reader, name, lambda *args: record)
            problem(read(client, path), 503, "COMPLIANCE_HANDOFF_UNAVAILABLE")

    def unavailable(*args):
        raise OSError("projection unavailable")

    for name in ("activity_expense", "accepted_incident"):
        with monkeypatch.context() as scoped, effects(desk, 0):
            scoped.setattr(reader, name, unavailable)
            problem(read(client, path), 503, "COMPLIANCE_HANDOFF_UNAVAILABLE")
            problem(read(client, path, "other-tenant"), 404, "COMPLIANCE_MATERIAL_NOT_FOUND")
    assert desk.review(uid) == shown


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
