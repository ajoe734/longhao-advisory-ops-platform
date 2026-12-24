"""UC-05-A, B, C and D from the signed intake route to the research case.

Every case enters through ``POST /decision-events`` and moves on through the staff routes. No
test writes a draft or a decision state into a store. Stores are only read, to count effects.
The registry, member lookup, evidence and source authority are the synthetic adapters: a test
changes what the *source* answers, never the platform record of it.
Product gaps found while writing these cases are not asserted as correct here. They are
listed with a runnable reproduction in ux5-subflow-behavior.md.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[3]
for entry in (str(ROOT / "apps" / "api" / "src"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY  # noqa: E402
from longhao_platform.synthetic_seed import (  # noqa: E402
    SERVICE_CODE, Seeder, onboard_customer, publish_research, seed_configuration,
)
from longhao_platform.types import utc_now  # noqa: E402
from modules.decision.source_authority import AuthorityEvent, EventKey, SourceCondition  # noqa: E402
from modules.decision.synthetic import SyntheticMemberPortfolioLookup  # noqa: E402
from modules.pantheon_intake.domain import canonical_hash, wire_time  # noqa: E402
from modules.subscriptions.service import Selection  # noqa: E402
from qa.test_ux_v4_decision import CASES, action, event_from, identity, platform, post_event  # noqa: E402
from qa.test_ux_v4_research import publish_decision, review, upload, workspace  # noqa: E402
from tests.modules.decision.test_ux5_shared_research_support import (  # noqa: E402
    CustomResearchSeeder, _support_payload,
)

SUPERVISOR = "research-supervisor"
ANALYST_ID = str(PERSONAS_BY_KEY["analyst"].id)


# ---- Effects and commands ----------------------------------------------------


def footprint(world) -> dict[str, int]:
    inbox = world.service("M05", "delivery_decisions").repository.snapshot()
    publications = world.modules["M08"].repository.snapshot().publications
    return {
        "cases": len(inbox.cases), "audits": len(inbox.audit_events), "events": len(inbox.outbox),
        "receipts": len(inbox.receipts), "intake_keys": len(inbox.ingest_keys),
        "quarantine": len(inbox.source_quarantine),
        "candidates": len(world.modules["M05"].repository.snapshot().candidates),
        "reviews": len(world.modules["M06"].repository.snapshot().cases),
        "reports": len(world.modules["M07"].repository.snapshot().versions),
        "publications": len(publications),
    }


@contextmanager
def effects(world, **expected):
    """The block adds exactly these rows, and nothing anywhere else."""
    before = footprint(world)
    yield
    after = footprint(world)
    assert {name: after[name] - before[name] for name in after if after[name] != before[name]} == expected


def problem(response, status, code):
    assert (response.status_code, response.json().get("code")) == (status, code), response.text


def read(client, case_id, actor="analyst"):
    response = client.get(f"{CASES}/{case_id}", headers=identity(actor))
    assert response.status_code == 200, response.text
    return response


def receive(client, world, event, **options):
    with effects(world, cases=1, audits=1, events=1, intake_keys=1):
        accepted = post_event(client, event, **options)
    assert accepted.status_code == 202 and accepted.json()["status"] == "accepted", accepted.text
    return accepted.json()


def commit(client, world, record, name, actor="analyst", *, key=None, handoff=False, **fields):
    """One command, one version, one audit, one event, one receipt. A handoff adds one research case."""
    created = {"candidates": 1, "reviews": 1} if handoff else {}
    with effects(world, audits=1, events=1, receipts=1, **created):
        saved = action(client, record, name, actor=actor, key=key, **fields)
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == record.json()["version"] + 1
    assert saved.headers["idempotency-replayed"] == "false"
    return saved


def refuse(client, world, record, name, status, code, actor="analyst", **fields):
    before = read(client, record.json()["id"], SUPERVISOR).json()
    with effects(world):
        problem(action(client, record, name, actor=actor, **fields), status, code)
    assert read(client, record.json()["id"], SUPERVISOR).json() == before


def replay(client, world, record, name, key, saved, actor="analyst", **fields):
    """The original key and version still return the original receipt, whatever happened since."""
    with effects(world):
        again = action(client, record, name, actor=actor, key=key, **fields)
    assert again.status_code == 200 and again.headers["idempotency-replayed"] == "true"
    assert again.json() == saved.json()


def assign(client, world, handed):
    record = read(client, handed.json()["id"], SUPERVISOR)
    return commit(client, world, record, "assign_research", SUPERVISOR, analyst_id=ANALYST_ID)


def review_path(record):
    return f"/api/v1/review-cases/{record.json()['review_case_id']}"


def in_queue(client, event, actor="analyst"):
    page = client.get(CASES, params={"q": event["event_id"]}, headers=identity(actor))
    assert page.status_code == 200
    return page.json()


# ---- What the source answers --------------------------------------------------


def authority_of(world):
    return world.service("M05", "delivery_decisions").intake.source_authority


def source_key(world, event):
    return EventKey(world.tenant_id, **event["portfolio"], event_id=event["event_id"],
                    event_version=event["event_version"])


def confirm(world, event):
    """The source's own catalogue holds exactly this content for this event version."""
    digest = canonical_hash({name: value for name, value in event.items() if name != "payload_sha256"})
    record = AuthorityEvent(source_key(world, event), digest, utc_now() - timedelta(minutes=2))
    authority_of(world).records[record.key] = record
    return record


def notify(world, event, state):
    key = source_key(world, event)
    notice = SourceCondition(key, state, 3, utc_now() - timedelta(minutes=1))
    authority_of(world).conditions[key] = notice
    return notice


def fresh_evidence(world, label):
    asset = world.register_asset(label, content=f"合成補充來源 {uuid4()}", classification="research_confidential")
    return {"asset_id": asset.asset_id, "sha256": asset.sha256}


# ---- UC-05-A ------------------------------------------------------------------


def test_a_n01_a_new_event_becomes_one_research_case_with_a_named_analyst(platform):
    client, world = platform
    event = event_from(client, "model")
    with effects(world):
        assert post_event(client, event, signed=False).status_code == 401
    accepted = receive(client, world, event)
    case_id = accepted["decision_case_id"]

    # Step 1: the original facts and every clock are kept apart.
    (row,) = in_queue(client, event)["items"]
    assert (row["id"], row["state"], row["review_case_id"]) == (case_id, "received", None)
    record = read(client, case_id)
    detail = record.json()
    assert {name: detail["event"][name] for name in event if name != "payload_sha256"} == {
        name: event[name] for name in event if name != "payload_sha256"}
    assert detail["event"]["data_at"] < detail["event"]["decided_at"] < detail["event"]["executed_at"] < detail["received_at"]
    assert detail["received_at"] == accepted["received_at"] and detail["owner_actor_id"] is None

    # Step 2: only an authorised analyst takes the case, and a colleague cannot continue it.
    assert client.get(f"{CASES}/{case_id}", headers=identity("sales")).status_code == 403
    refuse(client, world, record, "take", 403, "DECISION_ACCESS_DENIED", "sales")
    refuse(client, world, record, "take", 403, "DECISION_ACCESS_DENIED", "analyst-reviewer")
    taken = commit(client, world, record, "take", key="a-n01-original-take")
    assert (taken.json()["state"], taken.json()["owner_actor_id"]) == ("opened", ANALYST_ID)
    refuse(client, world, taken, "supplement", 403, "DECISION_CASE_OWNER_REQUIRED", "analyst-2")
    refuse(client, world, record, "supplement", 412, "DECISION_VERSION_STALE")

    # Steps 3 and 4: one research case, one named analyst, the same event and clocks.
    handed = commit(client, world, taken, "supplement", handoff=True)
    refuse(client, world, handed, "assign_research", 403, "DECISION_SUPERVISOR_REQUIRED", analyst_id=ANALYST_ID)
    assigned = assign(client, world, handed)
    path = review_path(assigned)
    assert client.get(path, headers=identity()).json()["assignee_id"] == ANALYST_ID
    opened = workspace(client, path)
    assert opened.status_code == 200, opened.text
    decision = opened.json()["decision"]
    assert (decision["id"], decision["event_id"], decision["event_sha256"]) == (
        case_id, event["event_id"], accepted["payload_sha256"])
    assert (decision["data_at"], decision["decided_at"]) == (event["data_at"], event["decided_at"])

    # A returned draft has an explicit result and stays in the same research case.
    with effects(world, reports=1):
        uploaded = upload(client, path, opened, "合成研究初稿")
    assert uploaded.status_code == 201, uploaded.text
    (draft,) = uploaded.json()["versions"]
    with effects(world):
        returned = review(client, path, draft, "return")
    assert returned.status_code == 201, returned.text
    assert returned.json()["versions"][0]["reviews"][0]["disposition"] == "return"

    final = read(client, case_id, SUPERVISOR).json()
    assert final == assigned.json()
    assert [entry["action"] for entry in final["timeline"]] == ["receive", "take", "supplement", "assign_research"]
    replay(client, world, record, "take", "a-n01-original-take", taken)


@pytest.mark.parametrize("reason", ["model_not_listed", "model_company_mismatch", "member_company_mismatch"])
def test_a_e01_a_refused_source_creates_no_work_and_the_same_event_returns_once(platform, monkeypatch, reason):
    client, world = platform
    intake = world.service("M05", "delivery_decisions").intake
    kind = "member" if reason.startswith("member") else "model"
    event = event_from(client, kind)
    key = (world.tenant_id, event["portfolio"]["portfolio_ref"])

    with monkeypatch.context() as source:
        if reason == "model_not_listed":
            source.delitem(intake._sources, key)
        elif reason == "model_company_mismatch":
            source.setitem(intake._sources, key, replace(intake._sources[key], owner_ref="ANOTHER-COMPANY-SYN"))
        else:
            lookup = SyntheticMemberPortfolioLookup.lookup
            source.setattr(SyntheticMemberPortfolioLookup, "lookup",
                           lambda self, *args: replace(lookup(self, *args), customer_id=str(uuid4())))
        status, code = (409, "DECISION_MEMBER_BINDING_MISMATCH") if kind == "member" else (403, "DECISION_SOURCE_SCOPE")
        with effects(world, audits=1, intake_keys=1, quarantine=1):
            problem(post_event(client, event, key="a-e01-same-event"), status, code)
        # Nothing exists that anyone could take, review or sign.
        assert in_queue(client, event)["items"] == []
        (row,) = in_queue(client, event, SUPERVISOR)["source_quarantine"]
        assert (row["reason_code"], row["resolved_at"]) == (code, None)
        assert (row["portfolio_kind"], row["event_version"]) == (kind, 1)
        assert in_queue(client, event)["source_quarantine"] == []

    # The source is corrected. The original event, under its original key, opens one case.
    with effects(world, cases=1, audits=1, events=1):
        accepted = post_event(client, event, key="a-e01-same-event")
    assert accepted.status_code == 202 and accepted.json()["status"] == "accepted", accepted.text
    assert in_queue(client, event, SUPERVISOR)["source_quarantine"][0]["resolved_at"]
    taken = commit(client, world, read(client, accepted.json()["decision_case_id"]), "take")
    handed = commit(client, world, taken, "supplement", handoff=True)
    with effects(world, intake_keys=1):
        repeated = post_event(client, event)
    assert repeated.json() == {**accepted.json(), "status": "duplicate"}
    assert read(client, taken.json()["id"]).json()["review_case_id"] == handed.json()["review_case_id"]


# ---- UC-05-B ------------------------------------------------------------------


def handed_off(client, world, event):
    accepted = receive(client, world, event)
    taken = commit(client, world, read(client, accepted["decision_case_id"]), "take")
    return accepted, assign(client, world, commit(client, world, taken, "supplement", handoff=True))


def test_b_n01_a_resend_adds_no_work_and_a_different_content_is_verified_first(platform):
    client, world = platform
    event = event_from(client, "model")
    accepted, assigned = handed_off(client, world, event)
    case_id, path = accepted["decision_case_id"], review_path(assigned)
    original = confirm(world, event)

    # Same content: the original receipt, no research, no event, no version.
    with effects(world, intake_keys=1):
        repeated = post_event(client, event)
    assert repeated.status_code == 202 and repeated.headers["idempotency-replayed"] == "true"
    assert repeated.json() == {**accepted, "status": "duplicate"}
    assert read(client, case_id, SUPERVISOR).json() == assigned.json()

    # The same event number and version with other content is isolated beside the original.
    altered = {**event, "rationale": "同編號同版本，但理由不同（合成）"}
    with effects(world, audits=1, events=1, intake_keys=1):
        problem(post_event(client, altered), 409, "DECISION_HASH_CONFLICT")
    record = read(client, case_id, SUPERVISOR)
    detail = record.json()
    assert detail["event"] == assigned.json()["event"] and detail["conflict_pending"]
    (row,) = detail["conflicts"]
    assert (row["changed_fields"], row["conflicting_rationale"]) == (["rationale"], altered["rationale"])
    assert (row["query_state"], row["authority_sha256"], row["source_time"]) == (
        "digest_mismatch", original.payload_sha256, wire_time(original.source_time))
    assert row["queried_at"] and row["resolved_at"] is None

    # Research stops until a supervisor concludes. An analyst cannot conclude.
    paused = workspace(client, path)
    assert paused.json()["decision"]["conflict_pending"] and not paused.json()["allowed_upload"]
    with effects(world):
        assert upload(client, path, paused, "隔離期間的草稿").status_code == 409
    refuse(client, world, record, "retain_original", 403, "DECISION_SUPERVISOR_REQUIRED")

    kept = commit(client, world, record, "retain_original", SUPERVISOR, key="b-n01-conclusion",
                  target_payload_sha256=row["payload_sha256"], reason="來源權威與原稿摘要相符")
    (resolved,) = kept.json()["conflicts"]
    assert resolved["resolved_at"] and resolved["resolution_reason"] == "來源權威與原稿摘要相符"
    assert resolved["resolved_by"] == str(PERSONAS_BY_KEY[SUPERVISOR].id)
    assert (kept.json()["state"], kept.json()["review_case_id"]) == ("handed_off", assigned.json()["review_case_id"])
    resumed = workspace(client, path)
    assert resumed.json()["allowed_upload"]
    with effects(world, reports=1):
        assert upload(client, path, resumed, "原案續做的草稿").status_code == 201

    # The settled content cannot reopen the question, and the receipt is unchanged.
    with effects(world, intake_keys=1):
        problem(post_event(client, altered), 409, "DECISION_HASH_CONFLICT")
    assert read(client, case_id, SUPERVISOR).json() == kept.json()
    replay(client, world, record, "retain_original", "b-n01-conclusion", kept, SUPERVISOR,
           target_payload_sha256=row["payload_sha256"], reason="來源權威與原稿摘要相符")


def test_b_e01_an_unknown_answer_keeps_the_case_blocked_until_the_same_event_is_answered(platform, monkeypatch):
    client, world = platform
    event = event_from(client, "model")
    accepted, assigned = handed_off(client, world, event)
    case_id, path = accepted["decision_case_id"], review_path(assigned)
    altered = {**event, "rationale": "來源尚未回覆的內容（合成）"}
    asked = []

    def timeout(key):
        asked.append(key)
        raise TimeoutError

    def pending(version):
        record = read(client, case_id, SUPERVISOR)
        (row,) = record.json()["conflicts"]
        assert record.json()["version"] == version and record.json()["conflict_pending"]
        assert (row["query_state"], row["query_reason"], row["resolved_at"]) == (None, "DECISION_SOURCE_QUERY_UNKNOWN", None)
        assert not workspace(client, path).json()["allowed_upload"]
        return record, row["queried_at"]

    version = assigned.json()["version"]
    with monkeypatch.context() as source:
        source.setattr(authority_of(world), "lookup", timeout)
        with effects(world, audits=1, events=1, intake_keys=1):
            first = post_event(client, altered, key="b-e01-same-query")
        problem(first, 503, "DECISION_SOURCE_QUERY_UNKNOWN")
        assert first.json()["retryable"]
        _, first_time = pending(version + 1)
        # Asking again is recorded on the same case. It is never read as "does not exist".
        with effects(world, audits=1, events=1):
            problem(post_event(client, altered, key="b-e01-same-query"), 503, "DECISION_SOURCE_QUERY_UNKNOWN")
        record, second_time = pending(version + 2)
        assert second_time > first_time
        refuse(client, world, record, "retain_original", 403, "DECISION_SUPERVISOR_REQUIRED")
        # A reason typed by the supervisor does not replace the missing answer.
        with effects(world, audits=1, events=1):
            problem(action(client, record, "retain_original", actor=SUPERVISOR), 503, "DECISION_SOURCE_QUERY_UNKNOWN")
        record, _ = pending(version + 3)
    assert asked == [source_key(world, event)] * 3

    confirm(world, event)
    kept = commit(client, world, record, "retain_original", SUPERVISOR)
    assert kept.json()["conflicts"][0]["query_state"] == "digest_mismatch"
    assert (kept.json()["id"], kept.json()["review_case_id"], kept.json()["event"]) == (
        case_id, assigned.json()["review_case_id"], assigned.json()["event"])
    assert workspace(client, path).json()["allowed_upload"]


# ---- UC-05-C ------------------------------------------------------------------


def test_c_n01_the_source_supplements_and_the_same_case_reaches_research(platform, monkeypatch):
    client, world = platform
    event = event_from(client, "model")
    accepted = receive(client, world, event)
    case_id = accepted["decision_case_id"]
    record = read(client, case_id)

    # The evidence cannot be read: no one can start, and nothing is written.
    with monkeypatch.context() as source:
        source.delitem(world.assets, event["evidence"][0]["asset_id"])
        refuse(client, world, record, "take", 422, "DECISION_EVIDENCE_INVALID")
    taken = commit(client, world, record, "take")
    requested = commit(client, world, taken, "request_evidence", key="c-n01-original-request",
                       reason="請補 11 月資料期的風險假設來源")
    assert requested.json()["state"] == "needs_evidence"
    assert in_queue(client, event)["counts"]["needs_evidence"] == 1
    assert (requested.json()["timeline"][-1]["next_role"], requested.json()["timeline"][-1]["reason"]) == (
        "pantheon_adapter", "請補 11 月資料期的風險假設來源")
    refuse(client, world, requested, "supplement", 409, "DECISION_ACTION_UNAVAILABLE")

    # The source answers with a new version. Original content and clocks stay as received.
    supplied = {**event, "event_version": 2, "evidence": [*event["evidence"], fresh_evidence(world, "c-n01")]}
    answer = confirm(world, supplied)
    with effects(world, audits=1, events=1, intake_keys=1):
        problem(post_event(client, supplied), 409, "DECISION_HASH_CONFLICT")
    isolated = read(client, case_id, SUPERVISOR)
    (row,) = isolated.json()["conflicts"]
    assert (row["event_version"], row["changed_fields"], row["query_state"]) == (
        2, ["event_version", "evidence"], "confirmed")
    assert row["source_time"] == wire_time(answer.source_time) and row["received_at"] > accepted["received_at"]
    for name in ("event", "received_at", "state"):
        assert isolated.json()[name] == requested.json()[name]
    refuse(client, world, isolated, "reopen", 409, "DECISION_ACTION_UNAVAILABLE")

    kept = commit(client, world, isolated, "retain_original", SUPERVISOR, reason="補充來源已核驗，原事件仍有效")
    refuse(client, world, kept, "reopen", 403, "DECISION_CASE_OWNER_REQUIRED", "analyst-2")
    reopened = commit(client, world, read(client, case_id), "reopen", reason="重驗後仍適用")
    assert (reopened.json()["id"], reopened.json()["state"]) == (case_id, "opened")
    assigned = assign(client, world, commit(client, world, reopened, "supplement", handoff=True))
    opened = workspace(client, review_path(assigned))
    assert opened.json()["decision"]["id"] == case_id and opened.json()["allowed_upload"]
    assert [entry["action"] for entry in assigned.json()["timeline"]] == [
        "receive", "take", "request_evidence", "quarantine", "retain_original", "reopen", "supplement", "assign_research"]
    replay(client, world, taken, "request_evidence", "c-n01-original-request", requested,
           reason="請補 11 月資料期的風險假設來源")


@pytest.mark.parametrize("ending", ["expired", "withdrawn"])
def test_c_n01_a_lapsed_source_closes_the_case_and_only_a_new_event_starts_again(platform, ending):
    client, world = platform
    event = event_from(client, "model")
    taken = commit(client, world, read(client, receive(client, world, event)["decision_case_id"]), "take")
    requested = commit(client, world, taken, "request_evidence")
    notice = notify(world, event, ending)

    code = f"DECISION_SOURCE_{ending.upper()}"
    with effects(world, audits=1, events=1):
        problem(action(client, requested, "reopen"), 409, code)
    closed = read(client, taken.json()["id"], SUPERVISOR)
    block = closed.json()["source_block"]
    assert (closed.json()["state"], closed.json()["allowed_actions"]) == (f"source_{ending}", [])
    assert (block["reason_code"], block["source_time"], block["source_version"], block["resolved_at"]) == (
        code, wire_time(notice.source_time), 3, None)
    assert closed.json()["version"] == requested.json()["version"] + 1
    page = in_queue(client, event)
    assert page["counts"] == {"pending": 0, "needs_evidence": 0, "returned": 0, "quarantined": 0}

    # A source that answers normally again does not revive the closed event.
    authority_of(world).conditions.clear()
    for name in ("reopen", "supplement"):
        refuse(client, world, closed, name, 409, "DECISION_SOURCE_CLOSED", SUPERVISOR)
    with effects(world, intake_keys=1):
        assert post_event(client, event).json()["status"] == "duplicate"
    assert read(client, taken.json()["id"], SUPERVISOR).json() == closed.json()

    fresh = {**event, "event_id": str(uuid4())}
    restarted = commit(client, world, read(client, receive(client, world, fresh)["decision_case_id"]), "take")
    assert restarted.json()["id"] != closed.json()["id"]
    commit(client, world, restarted, "supplement", handoff=True)


def subscribe(world, seeder, customer, portfolio_ref):
    """The customer's own M02 subscription and LegendFlow receipt for this model."""
    state = world.modules["M02"].repository.snapshot()
    (right,) = [row for row in state.entitlements.values() if row.customer_id == customer["customer_id"]]
    application = state.contracts[world.tenant_id, right.contract_id].application_id
    features = state.contract_services[world.tenant_id, right.contract_service_id].features_snapshot
    sync = seeder.service("M02", "subscriptions")
    sync.records[world.tenant_id, application] = Selection(
        world.tenant_id, right.customer_id, application, "model_signal", str(uuid4()), (features,),
        ({"portfolio_ref": portfolio_ref, "offer_version": features["offer_version"]},), None, 1, None,
    )
    sync.legendflow.acknowledge(world.tenant_id, application, (right.id,), (portfolio_ref,))
    sync.sync[world.tenant_id, application] = {
        "state": "acknowledged", "receipt": sync.legendflow.lookup(world.tenant_id, application),
    }


def test_c_e01_a_withdrawn_source_stops_access_and_later_research_cannot_erase_it(platform):
    client, world = platform
    seeder = Seeder(client, world)
    customer = onboard_customer(seeder, seed_configuration(seeder), "member-a", "合成會員甲", "+886900008710")
    event = event_from(client, "model")
    subscribe(world, seeder, customer, event["portfolio"]["portfolio_ref"])
    accepted, assigned = handed_off(client, world, event)
    case_id, path = accepted["decision_case_id"], review_path(assigned)
    formal = publish_decision(client, world, assigned.json(), SERVICE_CODE)
    (published,) = seeder.call("service-agent", "GET", "/publications").body["items"]
    assert (published["report_version_id"], published["state"], published["recipient_count"]) == (
        formal["id"], "published", 1)
    access = f"/member/reports/{formal['id']}/access"
    seeder.call("member-a", "GET", access)
    delivered = seeder.call("service-agent", "GET", "/deliveries").body["items"]
    assert [row["customer_id"] for row in delivered] == [customer["customer_id"]]

    # Access stops with the source's answer, before anyone handles the case.
    notice = notify(world, event, "withdrawn")
    seeder.call("member-a", "GET", access, expect=(403,))

    # The notice worker makes the withdrawal part of the case. A resend afterwards changes no outcome.
    with effects(world, audits=1, events=1):
        world.tick()
    assert read(client, case_id, SUPERVISOR).json()["state"] == "source_withdrawn"
    problem(post_event(client, {**event, "event_version": 2, "rationale": "撤銷後補寫（合成）"}), 409, "DECISION_HASH_CONFLICT")
    with effects(world):
        problem(action(client, read(client, case_id, SUPERVISOR), "retain_original", actor=SUPERVISOR),
                409, "DECISION_SOURCE_WITHDRAWN")
    closed = read(client, case_id, SUPERVISOR)
    assert (closed.json()["state"], closed.json()["allowed_actions"]) == ("source_withdrawn", [])
    assert closed.json()["source_block"]["source_time"] == wire_time(notice.source_time)
    assert (closed.json()["event"], closed.json()["review_case_id"]) == (
        assigned.json()["event"], assigned.json()["review_case_id"])

    # The source answering normally, new evidence and a later report change none of that.
    authority_of(world).conditions.clear()
    fresh_evidence(world, "c-e01-later")
    for name in ("retain_original", "supplement", "reopen"):
        refuse(client, world, closed, name, 409, "DECISION_SOURCE_CLOSED", SUPERVISOR)
    assert not workspace(client, path).is_success
    seeder.call("member-a", "GET", access, expect=(403,))

    # UC-08 withdraws the original publication. Who received which version stays on record.
    publication = seeder.call("analyst", "GET", f"/publications/{published['id']}")
    body = {"reason_code": "decision_source_withdrawn", "evidence_asset_id": seeder.asset("withdrawal").asset_id,
            "notify_recipients": True, "notice_template_version": "withdraw-v1"}
    withdrawal = f"/publications/{published['id']}/withdrawal"
    seeder.call("sales", "POST", withdrawal, body, etag=publication.etag, expect=(403,))
    withdrawn = seeder.call("analyst-reviewer", "POST", withdrawal, body, etag=publication.etag).body
    assert (withdrawn["state"], withdrawn["withdrawal_reason_code"]) == ("withdrawn", "decision_source_withdrawn")
    for name in ("report_version_id", "signature_id", "audience_snapshot_id", "recipient_count", "published_at"):
        assert withdrawn[name] == published[name]
    after = seeder.call("service-agent", "GET", "/deliveries").body["items"]
    assert {row["id"] for row in delivered} <= {row["id"] for row in after}
    assert read(client, case_id, SUPERVISOR).json() == closed.json()


# ---- UC-05-D ------------------------------------------------------------------


def shared_report(client, world, **scope):
    exiting = scope.get("direction") == "short"
    seeder = CustomResearchSeeder(
        client, world, support_payload=_support_payload(utc_now(), **scope),
        report_type="exit" if exiting else "initial", recommendation_action="exit" if exiting else "entry",
    )
    return publish_research(seeder)


def opened_for(client, world, kind, actor):
    event = event_from(client, kind)
    event["instrument"] = {"market": "TWSE", "instrument_code": "2330"}
    event["after"] = [{"instrument": event["instrument"], "weight_pct": "8"}]
    accepted = receive(client, world, event)
    commit(client, world, read(client, accepted["decision_case_id"], actor), "take", actor)
    return read(client, accepted["decision_case_id"], actor)


def test_d_n01_one_report_supports_two_decisions_but_signs_neither(platform):
    client, world = platform
    report = shared_report(client, world)
    model = opened_for(client, world, "model", "analyst")
    member = opened_for(client, world, "member", "analyst")
    (match,) = model.json()["formal_research"]
    assert member.json()["formal_research"] == [match]
    assert (match["report_version_id"], match["publication_id"]) == (report["report_version_id"], report["publication_id"])
    # A member decision stays with its own team even though the report is shared.
    assert client.get(f"{CASES}/{member.json()['id']}", headers=identity("analyst-2")).status_code == 404
    refuse(client, world, model, "link_research", 403, "DECISION_ACCESS_DENIED", "sales",
           report_version_id=match["report_version_id"])

    chosen = {"report_version_id": match["report_version_id"], "reason": "方向、假設、風險與時點均支持本次決策"}
    linked = commit(client, world, model, "link_research", key="d-n01-original-link", handoff=True, **chosen)
    member_linked = commit(client, world, member, "link_research", handoff=True, **chosen)
    assert linked.json()["linked_research"] == member_linked.json()["linked_research"] == match
    assert linked.json()["review_case_id"] != member_linked.json()["review_case_id"]
    audits = world.service("M05", "delivery_decisions").repository.snapshot().audit_events
    assert [(row["decision_case_id"], row["linked_report_version_id"], row["linked_report_content_sha256"])
            for row in audits if row["action"] == "link_research"] == [
        (row.json()["id"], match["report_version_id"], match["report_content_sha256"]) for row in (linked, member_linked)]

    # The quoted signature is a reference. This decision still has nothing to sign or publish.
    assigned = assign(client, world, linked)
    opened = workspace(client, review_path(assigned)).json()
    assert opened["decision"]["linked_report_version_id"] == match["report_version_id"]
    assert opened["versions"] == [] and footprint(world)["publications"] == 1
    before = client.get(f"/api/v1/publications/{report['publication_id']}", headers=identity()).json()
    formal = publish_decision(client, world, assigned.json(), SERVICE_CODE)
    assert formal["id"] != match["report_version_id"]
    assert formal["decision_scope"]["decision_case_id"] == linked.json()["id"]
    assert client.get(f"/api/v1/publications/{report['publication_id']}", headers=identity()).json() == before
    replay(client, world, model, "link_research", "d-n01-original-link", linked, **chosen)


@pytest.mark.parametrize("unfit", [
    {"direction": "short"}, {"assumption_valid_until_offset": timedelta(minutes=-5)},
], ids=["opposite_direction", "expired_assumption"])
def test_d_e01_an_unfit_report_is_excluded_until_a_new_report_supports_the_decision(platform, unfit):
    client, world = platform
    seeder = Seeder(client, world)
    onboard_customer(seeder, seed_configuration(seeder), "member-a", "合成會員甲", "+886900008711")
    old = shared_report(client, world, **unfit)
    reading = f"/member/reports/{old['report_version_id']}/access"
    original = seeder.call("analyst", "GET", f"/publications/{old['publication_id']}").body
    content = seeder.call("member-a", "GET", reading).body["content_sha256"]

    opened = opened_for(client, world, "model", "analyst")
    assert original["state"] == "published" and opened.json()["formal_research"] == []
    refuse(client, world, opened, "link_research", 409, "DECISION_RESEARCH_UNAVAILABLE",
           report_version_id=old["report_version_id"])

    # A new report is the only candidate. The old one is still refused, and still readable.
    new = shared_report(client, world)
    current = read(client, opened.json()["id"])
    assert current.headers["etag"] == opened.headers["etag"]
    assert [row["report_version_id"] for row in current.json()["formal_research"]] == [new["report_version_id"]]
    refuse(client, world, current, "link_research", 409, "DECISION_RESEARCH_UNAVAILABLE",
           report_version_id=old["report_version_id"])
    linked = commit(client, world, current, "link_research", handoff=True, report_version_id=new["report_version_id"])
    assert linked.json()["id"] == opened.json()["id"]
    assert linked.json()["linked_research"]["report_version_id"] == new["report_version_id"]
    assert seeder.call("analyst", "GET", f"/publications/{old['publication_id']}").body == original
    assert seeder.call("member-a", "GET", reading).body["content_sha256"] == content
