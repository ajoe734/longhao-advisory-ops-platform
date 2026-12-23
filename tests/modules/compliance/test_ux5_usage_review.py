"""S18.2 actual-use comparison through ComplianceService.execute, the command bus and the synthetic store."""
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.bus import CommandBus
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Command, PlatformError, Principal
from modules.compliance import policy
from modules.compliance.http import SyntheticEvidencePort
from modules.compliance.service import CREATE, DECIDE, MATERIAL, REVISE, SUBMIT, USE, ComplianceService
from modules.compliance.usage_review import (
    CLOSE, RECHECK, TAKEDOWN, Publication, TakedownReceipt, UsageReadback,
)
from qa.test_ux_v4_compliance import checked, problem, read, schemas, use as http_use, write
from tests.modules.compliance.test_ux5_postgres_recovery import cluster, config, counts, engine, server

APPROVED = "合成活動說明。過往模擬績效不代表未來表現。"
REWRITTEN = "合成活動說明。保證獲利。"


def person(number, *roles, tenant=TENANT):
    return Principal(UUID(int=number), tenant, f"synthetic-{number}", frozenset(roles))


MAKER = person(1401, "marketing")
RECORDER = person(1402, "marketing")
REVIEWER = person(1403, "compliance_reviewer")
EXECUTOR = person(1404, "compliance_supervisor")
CHANNEL_OWNER = person(1405, "compliance_reviewer")
AUDITOR = person(1406, "internal_auditor")
OUTSIDER = person(1407, "marketing", "compliance_reviewer", "compliance_supervisor", tenant=UUID(int=1499))


class ChannelSource:
    """Server-side stand-in for the channel read-back. Callers cannot supply its pages."""

    def __init__(self):
        self.pages = {}
        self.results = {}
        self.reads = []
        self.lookups = []

    def read_usage(self, tenant_id, material_id, placement_ref, evidence):
        self.reads.append((tenant_id, material_id, placement_ref, evidence["asset_id"]))
        page = self.pages.get(placement_ref)
        if isinstance(page, Exception):
            raise page
        return page

    def takedown_result(self, tenant_id, request):
        self.lookups.append(dict(request))
        result = self.results.get(request["placement_ref"])
        if isinstance(result, Exception):
            raise result
        return result(tenant_id, request) if result else None


def stopped(**overrides):
    def result(tenant_id, request):
        return replace(TakedownReceipt(
            tenant_id, UUID(request["request_id"]), request["channel"], request["placement_ref"],
            "synthetic-stop-1", "stopped", datetime.now(timezone.utc)), **overrides)
    return result


class Desk:
    def __init__(self, settings=None, maker=MAKER, reviewer=REVIEWER):
        self.runtime = PlatformRuntime.bootstrap(settings or PlatformConfig(environment="test"))
        self.maker, self.reviewer = maker, reviewer
        self.store = self.runtime.store
        self.world = existing_world(self.runtime)
        self.app = create_app(self.runtime)
        # The mounted HTTP service keeps the original bus. Both use one store.
        self.runtime.commands = CommandBus(self.store)
        self.service = ComplianceService(self.runtime, SyntheticEvidencePort(self.world))
        self.reset()

    def reset(self):
        # Assigned after construction so the reproduction also runs on the previous service.
        self.source = self.service.usage_source = ChannelSource()

    def asset(self, content=None):
        return self.world.register_asset(f"合成附件 {uuid4()}", content=content or f"合成依據 {uuid4()}").asset_id

    def run(self, name, view, payload, actor, *, key=None, version=None):
        version = view["version"] if version is None else version
        return self.service.execute(
            Command(f"m14.{name}", MATERIAL, UUID(view["id"]), version, key or str(uuid4()), payload), actor)

    def draft(self, content=APPROVED, **scope):
        return {"title": "合成活動", "purpose": "advertisement", "audience": "prospects", "channel": "website",
                "service_scope": "existing_services", "source_ref": "campaign:synthetic-ux5",
                "content_asset_id": self.asset(content), **scope}

    def approve(self, view):
        target = {key: view["versions"][-1][key] for key in ("revision", "revision_sha256")}
        view = self.run(SUBMIT, view, target, self.maker).response
        return self.run(DECIDE, view, {**target, "decision": "approve", "reason": "合成核准",
                                       "evidence_asset_id": self.asset()}, self.reviewer).response

    def approved(self, content=APPROVED, **scope):
        new = {"id": str(uuid4()), "version": 0}
        return self.approve(self.run(CREATE, new, self.draft(content, **scope), self.maker).response)

    def use_body(self, view, **overrides):
        row = view["versions"][view["effective_revision"] - 1]
        body = {**{key: row[key] for key in ("revision", "revision_sha256", "purpose", "audience", "channel")},
                "placement_ref": "home-banner", "cost_twd_cents": 2400, "opportunities": 8, "conversions": 2,
                **overrides}
        body.setdefault("evidence_asset_id", self.asset())
        return body

    def publish(self, view, *pages, placement="home-banner", **readback):
        self.source.pages[placement] = replace(
            UsageReadback(TENANT, UUID(view["id"]), "synthetic-readback-1", tuple(pages)), **readback)

    def deviate(self, *pages):
        view = self.approved()
        # Captured after this approval, whenever the caller described the pages.
        now = datetime.now(timezone.utc)
        self.publish(view, *(replace(item, observed_at=now) for item in pages or (page(content=REWRITTEN),)))
        return self.run(USE, view, self.use_body(view), RECORDER).response

    def takedown(self, view, target, actor=EXECUTOR, **kwargs):
        return self.run(TAKEDOWN, view, {**ids(view, target), "reason": "合成止用原因"}, actor, **kwargs)

    def recheck(self, view, target, actor=EXECUTOR, **kwargs):
        return self.run(RECHECK, view, ids(view, target), actor, **kwargs)

    def close(self, view, actor=REVIEWER, **kwargs):
        body = {"case_id": case(view)["id"], "reason": "合成複驗結論", "evidence_asset_id": self.asset()}
        return self.run(CLOSE, view, body, actor, **kwargs)

    def usage(self, view, actor=AUDITOR):
        return self.service.material_usage(actor, UUID(view["id"]))


def page(channel="website", placement="home-banner", audience="prospects", purpose="advertisement",
         content=APPROVED, age=timedelta()):
    return Publication(channel, placement, audience, purpose, content, datetime.now(timezone.utc) - age)


def case(view):
    return view["usage_review"]["deviations"][-1]


def ids(view, target):
    return {"case_id": case(view)["id"], "target_id": target["id"]}


def refused(code, status, action, *args, **kwargs):
    with pytest.raises(PlatformError) as caught:
        action(*args, **kwargs)
    assert (caught.value.status, caught.value.code) == (status, code)


@pytest.fixture(scope="module")
def shared_desk():
    return Desk()


@pytest.fixture
def desk(shared_desk):
    """Every case creates its own materials, so one runtime serves them all."""
    shared_desk.reset()
    return shared_desk


def test_rewritten_content_with_the_approved_digest_is_not_a_qualified_use(desk):
    view = desk.approved()
    body = desk.use_body(view, evidence_asset_id=desk.asset(REWRITTEN))
    assert body["revision_sha256"] == view["versions"][0]["revision_sha256"]
    desk.publish(view, page(content=REWRITTEN))
    result = desk.run(USE, view, body, RECORDER).response
    assert result["uses"] == [] and result["metrics_by_source"] == []
    review = result["usage_review"]
    assert review["matched_metrics_by_source"] == [] and review["new_use_blocked"]
    opened = case(result)
    assert {key: opened["use"][key] for key in body if key != "evidence_asset_id"} == {
        key: value for key, value in body.items() if key != "evidence_asset_id"}
    assert opened["use"]["evidence"]["asset_id"] == body["evidence_asset_id"]
    assert opened["use"]["actor_id"] == str(RECORDER.actor_id)
    assert opened["observations"][0]["content"] == REWRITTEN
    assert opened["observations"][0]["differences"] == ["content"]
    assert opened["approval"]["decision"] == view["versions"][0]["decisions"][0]
    assert desk.usage(result) == review
    # The fact is audited. No event reports it as a use.
    assert desk.store.audits()[-1].redacted_changes == {"usage_deviation": "changed"}
    assert [event.payload["action"] for event in desk.store.outbox() if event.aggregate_id == UUID(view["id"])] == [
        "create", "submit", "approve"]


@pytest.mark.parametrize("field,value", [("channel", "social"), ("audience", "public"), ("purpose", "event")])
@pytest.mark.parametrize("declared", ["approved", "actual"])
def test_scope_deviation_keeps_the_use_as_a_case(desk, field, value, declared):
    view = desk.approved()
    desk.publish(view, page(**{field: value}))
    body = desk.use_body(view, **({field: value} if declared == "actual" else {}))
    result = desk.run(USE, view, body, RECORDER).response
    assert result["uses"] == result["metrics_by_source"] == []
    assert case(result)["use"][field] == body[field]
    assert [item["differences"] for item in case(result)["targets"]] == [[field]]


def test_declared_scope_outside_the_approval_is_not_a_match(desk):
    view = desk.approved()
    body = desk.use_body(view, audience="members")
    for pages in ((page(),), ()):
        desk.publish(view, *pages)
        refused("COMPLIANCE_USE_OUTSIDE_APPROVED_SCOPE", 422, desk.run, USE, view, body, RECORDER)
    desk.service.usage_source = None
    refused("COMPLIANCE_USE_OUTSIDE_APPROVED_SCOPE", 422, desk.run, USE, view, body, RECORDER)


def test_only_the_sources_own_content_makes_a_match(desk):
    view = desk.approved()
    body = desk.use_body(view)
    for field in ("content_sha256", "content_status", "publications"):
        refused("COMPLIANCE_INVALID_REQUEST", 422, desk.run, USE, view, {**body, field: "0" * 64}, RECORDER)
    desk.publish(view, page())
    result = desk.run(USE, view, body, RECORDER).response
    [use] = result["usage_review"]["uses"]
    assert use["content_status"] == "matched" and use["match"]["readback_reference"] == "synthetic-readback-1"
    assert result["usage_review"]["matched_metrics_by_source"] == result["metrics_by_source"]
    assert result["metrics_by_source"][0]["conversions"] == 2 and not result["usage_review"]["new_use_blocked"]
    assert desk.source.reads == [(TENANT, UUID(view["id"]), "home-banner", body["evidence_asset_id"])]


@pytest.mark.parametrize("pages", [
    None, (), (page(age=timedelta(days=1)),), (page(content=REWRITTEN, age=timedelta(days=1)),),
    (page(placement="other-page"),),
], ids=["nothing", "activity-receipt-only", "before-approval", "older-copy", "other-placement"])
def test_receipt_without_current_content_stays_unverified(desk, pages):
    view = desk.approved()
    if pages is not None:
        desk.publish(view, *pages)
    result = desk.run(USE, view, desk.use_body(view), RECORDER).response
    assert "usage_review" not in result and len(result["uses"]) == 1
    review = desk.usage(result)
    assert [use["content_status"] for use in review["uses"]] == ["content_unverified"]
    assert review["matched_metrics_by_source"] == review["deviations"] == []
    assert not review["new_use_blocked"]
    assert set(review["policy_status"].values()) == {"TBD"}


def test_source_failure_records_nothing_and_the_original_key_can_retry(desk):
    view = desk.approved()
    body, key = desk.use_body(view), str(uuid4())
    before = desk.store.audits(), desk.store.outbox()
    desk.source.pages["home-banner"] = RuntimeError("synthetic outage")
    refused("COMPLIANCE_USAGE_SOURCE_UNAVAILABLE", 503, desk.run, USE, view, body, RECORDER, key=key)
    for bad in ({"tenant_id": UUID(int=9)}, {"material_id": UUID(int=9)}, {"reference": " "},
                {"publications": (page(content=" "),)}, {"publications": (page(age=timedelta(hours=-1)),)},
                {"publications": (replace(page(), observed_at=datetime.now()),)}):
        desk.publish(view, page(), **bad)
        refused("COMPLIANCE_USAGE_SOURCE_INVALID", 503, desk.run, USE, view, body, RECORDER, key=key)
    assert (desk.store.audits(), desk.store.outbox()) == before
    desk.publish(view, page())
    result = desk.run(USE, view, body, RECORDER, key=key)
    assert not result.replayed and len(result.response["uses"]) == 1


def test_each_channel_is_tracked_and_blocks_new_use_until_closed(desk):
    view = desk.deviate(
        page(), page("social", "synthetic-post", content=REWRITTEN), page("email", "synthetic-mail"),
        page("social", "synthetic-post", audience="public"), page("print", "synthetic-flyer", content=REWRITTEN))
    targets = {item["channel"]: item for item in case(view)["targets"]}
    # The matching home page needs no takedown. Repeated sightings share one entry.
    assert set(targets) == {"social", "email", "print"}
    assert targets["social"]["differences"] == ["content", "audience", "channel"]
    assert case(view)["takedown_summary"] == {
        "pending": [item["id"] for item in case(view)["targets"]], "stopped": [], "unknown": []}

    view = desk.takedown(view, targets["social"]).response
    view = desk.takedown(view, targets["email"]).response
    desk.source.results["synthetic-post"] = stopped()
    view = desk.recheck(view, targets["social"]).response
    assert case(view)["takedown_summary"] == {
        "pending": [targets["print"]["id"]], "stopped": [targets["social"]["id"]], "unknown": [targets["email"]["id"]]}
    refused("COMPLIANCE_TAKEDOWN_INCOMPLETE", 409, desk.close, view)
    view = desk.takedown(view, targets["print"]).response
    desk.source.results["synthetic-flyer"] = stopped()
    view = desk.recheck(view, targets["print"]).response
    refused("COMPLIANCE_TAKEDOWN_INCOMPLETE", 409, desk.close, view)

    desk.source.pages.clear()
    refused("COMPLIANCE_USAGE_DEVIATION_OPEN", 409, desk.run, USE, view, desk.use_body(view), RECORDER)
    assert USE not in desk.service.material(MAKER, UUID(view["id"]))["allowed_actions"]
    other = desk.approved()
    assert len(desk.run(USE, other, desk.use_body(other), RECORDER).response["uses"]) == 1
    # A new approved revision of the same material does not lift the block.
    view = desk.approve(desk.run(REVISE, view, desk.draft("合成更正稿"), MAKER).response)
    assert view["effective_revision"] == 2
    refused("COMPLIANCE_USAGE_DEVIATION_OPEN", 409, desk.run, USE, view, desk.use_body(view), RECORDER)

    view = {**view, "usage_review": desk.usage(view)}
    desk.source.results["synthetic-mail"] = stopped()
    view = desk.recheck(view, targets["email"]).response
    view = desk.close(view).response
    assert case(view)["state"] == "closed" and not view["usage_review"]["new_use_blocked"]
    assert USE in desk.service.material(MAKER, UUID(view["id"]))["allowed_actions"]
    assert len(desk.run(USE, view, desk.use_body(view), RECORDER).response["uses"]) == 1


def test_unknown_result_is_looked_up_by_the_original_request_only(desk):
    view = desk.deviate()
    [target] = case(view)["targets"]
    refused("COMPLIANCE_TAKEDOWN_NOT_REQUESTED", 409, desk.recheck, view, target)
    view = desk.takedown(view, target).response
    original = case(view)["targets"][0]["takedown"]
    refused("COMPLIANCE_TAKEDOWN_ALREADY_REQUESTED", 409, desk.takedown, view, target)
    assert desk.source.lookups == []

    for result, reference in ((None, None), (stopped(outcome="unknown", stopped_at=None), "synthetic-stop-1")):
        desk.source.results["home-banner"] = result
        view = desk.recheck(view, target).response
        current = case(view)["targets"][0]
        assert current["status"] == "unknown" and current["takedown"]["receipt"] is None
        assert (current["takedown"]["lookups"][-1]["outcome"], current["takedown"]["lookups"][-1]["reference"]) == (
            "unknown", reference)
        refused("COMPLIANCE_TAKEDOWN_INCOMPLETE", 409, desk.close, view)

    before = desk.usage(view), desk.store.outbox()
    desk.source.results["home-banner"] = RuntimeError("synthetic outage")
    refused("COMPLIANCE_USAGE_SOURCE_UNAVAILABLE", 503, desk.recheck, view, target)
    now = datetime.now(timezone.utc)
    for bad in ({"tenant_id": UUID(int=9)}, {"request_id": UUID(int=9)}, {"channel": "email"},
                {"placement_ref": "other-page"}, {"reference": ""}, {"outcome": "sent"}, {"stopped_at": None},
                {"stopped_at": now + timedelta(hours=1)}, {"stopped_at": now - timedelta(days=1)},
                {"executed_by": "someone"}):
        desk.source.results["home-banner"] = stopped(**bad)
        refused("COMPLIANCE_USAGE_SOURCE_INVALID", 503, desk.recheck, view, target)
    assert (desk.usage(view), desk.store.outbox()) == before

    desk.source.results["home-banner"] = stopped()
    view = desk.recheck(view, target).response
    final = case(view)["targets"][0]
    assert final["status"] == "stopped" and final["takedown"]["receipt"]["reference"] == "synthetic-stop-1"
    assert {key: final["takedown"][key] for key in ("request_id", "requested_by", "requested_at", "reason")} == {
        key: original[key] for key in ("request_id", "requested_by", "requested_at", "reason")}
    assert {item["request_id"] for item in desk.source.lookups} == {original["request_id"]}
    refused("COMPLIANCE_TAKEDOWN_ALREADY_CONFIRMED", 409, desk.recheck, view, target)


def test_reviewer_must_be_independent_of_maker_recorder_and_executors(desk):
    view = desk.deviate()
    [target] = case(view)["targets"]
    view = desk.takedown(view, target).response
    desk.source.results["home-banner"] = stopped(executed_by=CHANNEL_OWNER.actor_id)
    view = desk.recheck(view, target).response
    refused("AUTHORIZATION_DENIED", 403, desk.close, view, MAKER)
    refused("AUTHORIZATION_DENIED", 403, desk.close, view, AUDITOR)
    # The same people stay excluded when they also hold a reviewing role.
    for actor in (replace(MAKER, roles=MAKER.roles | REVIEWER.roles),
                  replace(RECORDER, roles=RECORDER.roles | REVIEWER.roles), EXECUTOR, CHANNEL_OWNER):
        refused("COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED", 403, desk.close, view, actor)
        denial = desk.store.audits()[-1]
        assert (denial.actor_id, denial.outcome) == (actor.actor_id, "denied")
    assert case({"usage_review": desk.usage(view)})["state"] == "open"
    body = {"case_id": case(view)["id"], "reason": "合成複驗結論",
            "evidence_asset_id": case(view)["use"]["evidence"]["asset_id"]}
    refused("COMPLIANCE_REVIEW_EVIDENCE_REUSED", 409, desk.run, CLOSE, view, body, REVIEWER)
    closed = desk.close(view).response
    assert case(closed)["closure"]["actor_id"] == str(REVIEWER.actor_id)
    refused("COMPLIANCE_DEVIATION_CLOSED", 409, desk.close, closed)


def test_withdrawal_and_new_approval_leave_history_unchanged(desk):
    view = desk.approved()
    desk.publish(view, page())
    view = desk.run(USE, view, desk.use_body(view), RECORDER).response
    desk.publish(view, page(content=REWRITTEN))
    evidence = desk.use_body(view)
    view = desk.run(USE, view, evidence, RECORDER).response
    before = copy.deepcopy(view)
    assert len(before["uses"]) == 1 and before["metrics_by_source"][0]["uses"] == 1
    row = {key: view["versions"][0][key] for key in ("revision", "revision_sha256")}
    view = desk.run(DECIDE, view, {**row, "decision": "withdraw", "reason": "合成撤回",
                                   "evidence_asset_id": desk.asset()}, EXECUTOR).response
    view = desk.approve(desk.run(REVISE, view, desk.draft("合成更正稿"), MAKER).response)
    assert view["effective_revision"] == 2 and view["versions"][0]["state"] == "withdrawn"
    assert view["versions"][0]["decisions"][0] == before["versions"][0]["decisions"][0]
    review = desk.usage(view)
    assert review["deviations"] == before["usage_review"]["deviations"]
    assert review["uses"] == before["usage_review"]["uses"]
    assert (view["uses"], view["metrics_by_source"]) == (before["uses"], before["metrics_by_source"])

    view = {**view, "usage_review": review}
    [target] = case(view)["targets"]
    view = desk.takedown(view, target).response
    desk.source.results["home-banner"] = stopped()
    view = desk.close(desk.recheck(view, target).response).response
    for key in ("id", "use", "approval", "observations", "opened_at"):
        assert case(view)[key] == case(before)[key]
    assert view["metrics_by_source"] == before["metrics_by_source"]
    reused = desk.use_body(view, evidence_asset_id=evidence["evidence_asset_id"])
    refused("COMPLIANCE_USE_EVIDENCE_REUSED", 409, desk.run, USE, view, reused, RECORDER)


def test_replay_versions_and_tenants_for_every_command(desk):
    view = desk.approved()
    desk.publish(view, page(content=REWRITTEN))
    desk.source.results["home-banner"] = stopped()

    def step(name, view, body, actor):
        key = str(uuid4())
        refused("STALE_AGGREGATE_VERSION", 412, desk.run, name, view, body, actor, version=view["version"] - 1)
        refused("COMPLIANCE_MATERIAL_NOT_FOUND", 404, desk.run, name, view, body, OUTSIDER)
        first = desk.run(name, view, body, actor, key=key)
        calls = len(desk.source.reads), len(desk.source.lookups)
        rows = desk.store.audits(), desk.store.outbox()
        again = desk.run(name, view, body, actor, key=key)
        assert again.replayed and replace(again, replayed=False) == first
        changed = {**body, "placement_ref": "changed"} if name == USE else {**body, "case_id": str(uuid4())}
        refused("IDEMPOTENCY_PAYLOAD_CONFLICT", 409, desk.run, name, view, changed, actor, key=key)
        assert (len(desk.source.reads), len(desk.source.lookups)) == calls
        assert (desk.store.audits(), desk.store.outbox()) == rows
        return first.response

    view = step(USE, view, desk.use_body(view), RECORDER)
    target = case(view)["targets"][0]
    refused("COMPLIANCE_DEVIATION_NOT_FOUND", 404, desk.run, RECHECK, view,
            {**ids(view, target), "case_id": str(uuid4())}, EXECUTOR)
    refused("COMPLIANCE_TAKEDOWN_TARGET_NOT_FOUND", 404, desk.recheck, view, {"id": str(uuid4())})
    refused("COMPLIANCE_INVALID_REQUEST", 422, desk.run, TAKEDOWN, view, ids(view, target), EXECUTOR)
    view = step(TAKEDOWN, view, {**ids(view, target), "reason": "合成止用原因"}, EXECUTOR)
    view = step(RECHECK, view, ids(view, target), EXECUTOR)
    view = step(CLOSE, view, {"case_id": case(view)["id"], "reason": "合成複驗結論",
                              "evidence_asset_id": desk.asset()}, REVIEWER)
    refused("COMPLIANCE_MATERIAL_NOT_FOUND", 404, desk.usage, view, OUTSIDER)
    refused("AUTHORIZATION_DENIED", 403, desk.usage, view, person(1408, "sales"))


def test_mounted_http_keeps_the_published_contract_and_honours_the_block(desk, schemas):
    with TestClient(desk.app) as client:
        view = desk.approved()
        path = "/materials/" + view["id"]
        # No source is mounted yet, so an uploaded copy stays an unverified receipt.
        body = desk.use_body(view, evidence_asset_id=desk.asset(REWRITTEN))
        view = checked(write(client, path + "/uses", body, version=view["version"]), 201, schemas, "ComplianceMaterial")
        assert [use["content_status"] for use in desk.usage(view)["uses"]] == ["content_unverified"]
        desk.publish(view, page(content=REWRITTEN))
        view = desk.run(USE, view, desk.use_body(view), RECORDER).response
        shown = checked(read(client, path), 200, schemas, "ComplianceMaterial")
        assert len(shown["uses"]) == 1 and "record_compliance_material_use" not in shown["allowed_actions"]
        problem(write(client, path + "/uses", http_use(client, view["versions"][0]), version=view["version"]),
                409, "COMPLIANCE_USAGE_DEVIATION_OPEN")
        lookup = client.post("/api/v1/compliance/command-receipts:lookup", json={
            "operation": TAKEDOWN, "aggregate_id": view["id"], "expected_version": 1,
            "idempotency_key": str(uuid4()), "payload": {"reason": "合成"},
        }, headers={"Authorization": PERSONAS_BY_KEY["compliance-reviewer"].authorization})
        assert lookup.json() == {"kind": "unknown"}


def refuses_review_storage(service, view, actor):
    body = {"case_id": str(uuid4()), "target_id": str(uuid4()), "reason": "合成原因",
            "evidence_asset_id": str(uuid4())}
    for name, fields in ((TAKEDOWN, ("case_id", "target_id", "reason")), (RECHECK, ("case_id", "target_id")),
                         (CLOSE, ("case_id", "reason", "evidence_asset_id"))):
        command = Command(f"m14.{name}", MATERIAL, UUID(view["id"]), view["version"], str(uuid4()),
                          {field: body[field] for field in fields})
        refused("COMPLIANCE_USAGE_REVIEW_PERSISTENCE_UNAVAILABLE", 503, service.execute, command, actor)


def test_postgres_mode_refuses_reviews_before_connecting(desk, tmp_path, monkeypatch):
    view = desk.approved()
    state = desk.store.aggregate(TENANT, MATERIAL, UUID(view["id"])).state
    durable = Desk(config(tmp_path))
    refuses_review_storage(durable.service, view, REVIEWER)
    # Only the policy read is replaced here. The hosted case below uses the real transaction.
    monkeypatch.setattr(durable.service, "_policy", lambda actor: policy.baseline())
    for content in (REWRITTEN, APPROVED):
        durable.publish(view, page(content=content))
        command = Command(f"m14.{USE}", MATERIAL, UUID(view["id"]), view["version"], str(uuid4()),
                          durable.use_body(view))
        refused("COMPLIANCE_USAGE_REVIEW_PERSISTENCE_UNAVAILABLE", 503,
                durable.service._use, copy.deepcopy(state), command, RECORDER)


def test_postgres_refusal_leaves_no_rows_and_keeps_unverified_uses(cluster):
    root, db = cluster
    marketing, reviewer = (PERSONAS_BY_KEY[key].principal() for key in ("marketing", "compliance-reviewer"))
    desk = Desk(config(root), maker=marketing, reviewer=reviewer)
    view = desk.approved()
    saved = counts(db)
    refuses_review_storage(desk.service, view, reviewer)
    for content in (REWRITTEN, APPROVED):
        desk.publish(view, page(content=content))
        refused("COMPLIANCE_USAGE_REVIEW_PERSISTENCE_UNAVAILABLE", 503,
                desk.run, USE, view, desk.use_body(view), marketing)
    assert counts(db) == saved
    material = desk.service.material(marketing, UUID(view["id"]))
    assert material["version"] == view["version"] and material["uses"] == []
    desk.publish(view)
    view = desk.run(USE, view, desk.use_body(view), marketing).response
    assert counts(db) == tuple(count + 1 for count in saved)
    review = desk.usage(view, marketing)
    assert [use["content_status"] for use in review["uses"]] == ["content_unverified"]
    assert review["deviations"] == []
