"""UX5-OPS acceptance: UC-21-D, E, F and G through the ordinary product entry.

create_app builds the same application the admin shell uses, with the official event registry and
the development world's synthetic cases. Nothing is injected at the ports. Every 200 response is
checked against api/openapi.yaml. UC-21-C is in tests/modules/recovery/test_ux5_resolution.py.
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import run
from longhao_platform.synthetic_world import existing_world
from modules.recovery import vendor as vendor_module
from modules.recovery.drill_ports import Targets

ROOT = Path(__file__).resolve().parents[1]
BASE = "/api/v1/operations/"
HANDLER, REVIEWER, SUPERVISOR = "platform-admin", "compliance-reviewer", "compliance-supervisor"
OWNER, SERVICE = "cms-operator", "service-agent"
CONTRACT, CONTRACT_SUPERVISOR = "contract-operator", "contract-supervisor"
VERIFIER, OUTSIDER = "finance-checker", "sales"
LISTS = {
    "security-incidents": ((HANDLER, REVIEWER, SUPERVISOR), "INCIDENT_ACCESS_DENIED"),
    "privacy-requests": ((OWNER, REVIEWER, SUPERVISOR), "PRIVACY_ACCESS_DENIED"),
    "vendor-engagements": ((CONTRACT, CONTRACT_SUPERVISOR), "VENDOR_ACCESS_DENIED"),
    "recovery-drills": ((HANDLER, SUPERVISOR, VERIFIER, "internal-auditor"), "DRILL_ACCESS_DENIED"),
}


@pytest.fixture(scope="module")
def contract():
    spec = yaml.load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"), Loader=yaml.CSafeLoader)
    by_operation = {operation["operationId"]: operation for methods in spec["paths"].values()
                    for operation in methods.values()}

    def check(operation: str, body: dict) -> None:
        schema = by_operation[operation]["responses"]["200"]["content"]["application/json"]["schema"]
        Draft202012Validator({**schema, "components": spec["components"]}).validate(body)

    return check


class Desk:
    """Changes are POSTs, results are read back with GET, and every write is counted."""

    def __init__(self, client, runtime, contract):
        self.client, self.runtime, self.contract = client, runtime, contract

    def auth(self, who):
        return {"Authorization": PERSONAS_BY_KEY[who].authorization}

    def get(self, path, who, operation=None):
        response = self.client.get(BASE + path, headers=self.auth(who))
        if operation:
            assert response.status_code == 200, response.text
            self.contract(operation, response.json())
        return response

    def written(self):
        outcomes = [row.outcome for row in self.runtime.store.audits()]
        return len(self.runtime.store._receipts), outcomes.count("success"), len(self.runtime.store.outbox()), outcomes.count("denied")

    def send(self, case, who, action, *, version=None, key=None, **fields):
        if version is None:
            version = case.read().json().get("version", 0)
        return self.client.post(BASE + case.path + "/actions", json={"action": action, **fields}, headers={
            **self.auth(who), "If-Match": f'"{version}"', "Idempotency-Key": key or f"ops:{uuid4()}"})


class Item:
    """One case on one of the four workbenches."""

    def __init__(self, desk, kind, uid, noun, reader):
        self.desk, self.path, self.noun, self.reader = desk, f"{kind}/{uid}", noun, reader

    def read(self, who=None):
        return self.desk.get(self.path, who or self.reader)

    def view(self, who=None):
        return self.desk.get(self.path, who or self.reader, "get_" + self.noun).json()

    def act(self, who, action, **fields):
        before = self.desk.written()
        response = self.desk.send(self, who, action, **fields)
        assert response.status_code == 200, (action, response.text)
        self.desk.contract("act_on_" + self.noun, response.json())
        assert [now - then for now, then in zip(self.desk.written(), before)] == [1, 1, 1, 0]
        return self.view()

    def refuse(self, who, action, status, code, **fields):
        """A refused command writes nothing, except one denial for an authority decision."""
        before = self.desk.written()
        response = self.desk.send(self, who, action, **fields)
        assert (response.status_code, response.json().get("code")) == (status, code), response.text
        assert [now - then for now, then in zip(self.desk.written(), before)] == [0, 0, 0, int(status == 403)]


@pytest.fixture
def desk(monkeypatch, contract):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    ticks = []
    existing_world(runtime).add_worker("ops-probe", lambda: ticks.append(True))
    with TestClient(create_app(runtime)) as client:
        yield Desk(client, runtime, contract)
    # UC-21 commands never drive another module's sender or expiry worker.
    assert not ticks


def rows(desk, kind, who, operation):
    return desk.get(kind, who, operation).json()["items"]


@pytest.mark.parametrize("kind", LISTS)
def test_each_queue_opens_for_its_duties_and_is_denied_to_others(desk, kind):
    readers, denial = LISTS[kind]
    before = desk.written()
    for who in readers:
        assert desk.get(kind, who).status_code == 200
    for who in (OUTSIDER, "member-a"):
        response = desk.get(kind, who)
        assert (response.status_code, response.json()["code"]) == (403, denial)
        assert "items" not in response.json()
    assert desk.client.get(BASE + kind).status_code == 401
    assert desk.get(kind + "?state=all", readers[0]).status_code == 422
    assert desk.written() == before


def incident(desk, origin):
    row = next(row for row in rows(desk, "security-incidents", HANDLER, "list_security_incidents") if row["origin"] == origin)
    return Item(desk, "security-incidents", row["incident_id"], "security_incident", HANDLER)


def investigation(case, who=HANDLER):
    return case.desk.get(case.path + "/investigation", who, "get_security_incident_investigation").json()


def secure(case):
    case.act(HANDLER, "assess", digest=investigation(case)["digest"])
    case.act(HANDLER, "contain")
    return case.act(HANDLER, "preserve")


def test_incident_contains_first_then_completes_each_axis_on_its_own_evidence(desk):
    case = incident(desk, "monitor")
    view = secure(case)
    # The scope is still open. Known and unknown parts are separate and nothing can be approved.
    material = investigation(case)["revisions"][0]["material"]
    assert material["systems"] and material["groups"] == [] and material["unresolved"] == ["groups"]
    assert view["impact"] == "unknown" and not view["complete"]

    # New evidence widens it. The earlier containment stays visible while the new part is pending.
    assert (view["contained"], view["containment"]) == (False, "earlier_scope")
    case.refuse(SUPERVISOR, "approve", 412, "INCIDENT_MATERIAL_CHANGED", digest=investigation(case)["digest"])
    view = secure(case)
    assert (view["impact"], view["containment"], view["approval"]) == ("known", "current", "pending")
    detail = investigation(case, SUPERVISOR)
    assert [row["material"]["revision"] for row in detail["revisions"]] == [1, 2]
    case.refuse(HANDLER, "approve", 403, "INCIDENT_ACCESS_DENIED", digest=detail["digest"])
    view = case.act(SUPERVISOR, "approve", digest=detail["digest"])
    assert (view["approval"], view["deadline"], view["notification"], view["complete"]) == ("approved", "specified", "unknown", False)

    case.refuse(HANDLER, "verify", 403, "INCIDENT_ACCESS_DENIED")
    view = case.act(REVIEWER, "verify")
    assert view["repair"] == "passed" and not view["complete"]
    first, second = (notice["operation_id"] for notice in detail["material"]["notices"])
    assert case.act(REVIEWER, "lookup", operation_id=first)["notification"] == "unknown"
    assert case.act(REVIEWER, "lookup", operation_id=first)["notification"] == "partial"
    assert not case.act(REVIEWER, "lookup", operation_id=first)["complete"]
    for _ in range(3):
        view = case.act(REVIEWER, "lookup", operation_id=second)
    assert view["notification"] == "delivered" and view["complete"]
    assert len(investigation(case)["revisions"][0]["history"]) == 3  # The first judgement is still there.


def test_failed_repair_stays_on_record_until_a_new_verification_passes(desk):
    case = incident(desk, "staff")
    secure(case)
    case.act(SUPERVISOR, "approve", digest=investigation(case, SUPERVISOR)["digest"])
    assert case.act(REVIEWER, "verify")["repair"] == "failed"
    assert case.act(REVIEWER, "verify")["repair"] == "passed"
    history = investigation(case)["revisions"][-1]["history"]
    assert [row["outcome"] for row in history if row["action"] == "verify"] == ["failed", "passed"]
    # Only the approved content hash leaves the investigation, and only for its own duty.
    operation = investigation(case)["material"]["notices"][0]["operation_id"]
    path = f"{case.path}/notices/{operation}"
    assert set(desk.get(path, "service-supervisor", "get_security_incident_approved_notice").json()) == {"content_sha256"}
    for who in ("service-supervisor", SERVICE):
        assert desk.get(case.path + "/investigation", who).status_code == 403


def privacy(desk, kind):
    row = next(row for row in rows(desk, "privacy-requests", OWNER, "list_privacy_requests") if row["kind"] == kind)
    assert (row["status"], row["version"], row["allowed_actions"]) == ("new", 0, ["receive"])
    return Item(desk, "privacy-requests", row["request_id"], "privacy_request", OWNER), row


def service_case(case):
    return case.desk.get(case.path + "/case", SERVICE, "get_privacy_request_case_view").json()


def approve(case):
    case.act(REVIEWER, "assess")
    return case.act(SUPERVISOR, "approve", **case.view(SUPERVISOR)["target"])


def settle(case):
    """Look up every open original until the data work is confirmed. Returns how many lookups it took."""
    lookups = 0
    while case.view()["status"] == "processing":
        operation = next(row for row in case.view()["operations"] if row["status"] != "confirmed")
        case.act(OWNER, "lookup", operation_id=operation["operation_id"])
        lookups += 1
    return lookups


def answer(case):
    case.act(OWNER, "reply")
    while case.view()["status"] == "reply_pending":
        case.act(OWNER, "lookup", operation_id=case.view()["operations"][-1]["operation_id"])
    return case.view()


def test_correction_waits_for_identity_then_adds_a_version_and_keeps_the_advice(desk):
    case, row = privacy(desk, "correct")
    view = case.act(OWNER, "receive")
    assert (view["status"], view["missing"]) == ("needs_supplement", ["identity"])
    # Service staff can say what is missing, and nothing else.
    assert service_case(case) == {"status": "needs_supplement", "received_at": row["received_at"],
                                  "missing": ["identity"], "customer_result": None}
    case.refuse(REVIEWER, "assess", 409, "PRIVACY_ASSESSMENT_UNAVAILABLE")
    assert not case.view()["operations"]

    view = case.act(OWNER, "refresh")
    assert (view["status"], view["received_at"]) == ("ready", row["received_at"])
    case.act(REVIEWER, "assess")
    case.refuse(REVIEWER, "approve", 403, "PRIVACY_ACCESS_DENIED", **case.view()["target"])
    case.act(SUPERVISOR, "approve", **case.view()["target"])
    case.act(OWNER, "process")
    settle(case)
    operation, = case.view()["operations"]
    assert operation["kind"] == "append_version"
    assert operation["observations"][-1]["new_version_id"] != operation["version_id"]
    assert {item["category"]: item["action"] for item in case.view()["decisions"]} == {
        "advice": "retain", "contact": "append_version"}
    assert service_case(case)["customer_result"] is None
    assert answer(case)["status"] == "responded"
    assert service_case(case)["customer_result"]["outcome"] == "limited"


def test_deletion_lists_what_is_kept_and_never_claims_more_than_a_preview(desk):
    case, _ = privacy(desk, "delete")
    case.act(OWNER, "receive")
    approve(case)
    case.act(OWNER, "process")
    case.refuse(OWNER, "reply", 409, "PRIVACY_WORK_PENDING")
    assert settle(case) == 3  # The outside copy is unknown on the first look.
    decisions = {item["category"]: (item["action"], item["reason"]) for item in case.view()["decisions"]}
    assert decisions == {"contact": ("deletion_preview", "schedule_pending"),
                         "contract": ("retain", "preservation_required"), "financial": ("retain", "limited")}
    answer(case)
    assert service_case(case)["customer_result"]["outcome"] == "limited"
    case.refuse(OWNER, "process", 409, "PRIVACY_ALREADY_PROCESSED")


def test_a_returned_reply_is_corrected_and_approved_again_without_repeating_the_work(desk):
    case, row = privacy(desk, "access")
    case.act(OWNER, "receive")
    approve(case)
    case.act(OWNER, "process")
    settle(case)
    assert answer(case)["status"] == "returned"
    approve(case)
    view = answer(case)
    assert view["status"] == "responded" and view["received_at"] == row["received_at"]
    assert [item["kind"] for item in view["operations"]] == ["prepare_access", "secure_reply", "secure_reply"]
    assert [item["status"] for item in view["operations"]] == ["confirmed", "returned", "delivered"]


def test_stopping_use_also_asks_the_services_to_reassess(desk):
    case, _ = privacy(desk, "stop_use")
    case.act(OWNER, "receive")
    approve(case)
    case.act(OWNER, "process")
    assert {row["kind"] for row in case.view()["operations"]} == {"stop_use", "reassess_services", "check_copy"}


def engagement(desk, purpose):
    row = next(row for row in rows(desk, "vendor-engagements", CONTRACT, "list_vendor_engagements") if row["purpose"] == purpose)
    return Item(desk, "vendor-engagements", row["engagement_id"], "vendor_engagement", CONTRACT)


def eligible(case):
    target = case.view()["target"] or {"revision": 1, "digest": "0" * 64}
    path = f"{case.path}/eligible?revision={target['revision']}&digest={target['digest']}"
    return case.desk.get(path, CONTRACT, "get_vendor_eligibility").json()["eligible"]


def onboard(case):
    while case.view()["status"] != "review":
        case.act(CONTRACT, "submit", scope_digest=case.view()["scope_digest"])
    return case.act(CONTRACT_SUPERVISOR, "approve", **case.view()["target"])


def test_insufficient_terms_block_access_and_the_first_assessment_stays_readable(desk):
    case = engagement(desk, "合成客服通話轉錄")
    view = case.act(CONTRACT, "submit", scope_digest=case.view()["scope_digest"])
    # The vendor answers with a complete assessment, so the case returns for another submission.
    assert view["proposals"][0]["missing"] == ["exit"] and view["status"] == "review_required"
    assert not eligible(case)
    case.refuse(CONTRACT_SUPERVISOR, "approve", 412, "VENDOR_REVIEW_REQUIRED", **view["proposals"][0]["target"])
    case.act(CONTRACT, "submit", scope_digest=view["scope_digest"])
    case.refuse(CONTRACT, "approve", 403, "VENDOR_ACCESS_DENIED", **case.view()["target"])
    view = case.act(CONTRACT_SUPERVISOR, "approve", **case.view()["target"])
    assert eligible(case)
    assert [(row["missing"], bool(row["approval"])) for row in view["proposals"]] == [(["exit"], False), ([], True)]


def test_an_ended_contract_loses_access_and_can_still_exit(desk, monkeypatch):
    case = engagement(desk, "合成研究報告翻譯")
    view = onboard(case)
    assert view["scope"]["valid_until"] and not view["expired"] and eligible(case)
    now = vendor_module.utc_now
    monkeypatch.setattr(vendor_module, "utc_now", lambda: now() + timedelta(days=31))
    view = case.view()
    assert (view["status"], view["expired"], view["allowed_actions"]) == ("review_required", True, ["begin_exit"])
    assert not eligible(case)
    case.refuse(CONTRACT, "submit", 409, "VENDOR_TERM_EXPIRED", scope_digest=view["scope_digest"])
    assert case.act(CONTRACT, "begin_exit")["status"] == "exiting"


def test_an_unproven_exit_goes_to_an_incident_and_stopping_payment_proves_nothing(desk):
    case = engagement(desk, "合成文件儲存")
    onboard(case)
    case.act(CONTRACT, "begin_exit")
    assert not eligible(case)
    case.refuse(CONTRACT, "escalate", 409, "VENDOR_EXIT_NOT_CHECKED")
    view = case.act(CONTRACT, "check_exit")
    assert view["status"] == "exiting"
    assert {row["observations"][-1]["outcome"] for row in view["remaining"]} == {"payment_stopped"}
    before = len(rows(desk, "security-incidents", HANDLER, "list_security_incidents"))

    view = case.act(CONTRACT, "escalate")
    assert view["status"] == "exiting" and view["allowed_actions"] == ["check_exit"]
    assert view["escalation"]["operation_ids"] == [row["operation_id"] for row in view["remaining"]]
    found = rows(desk, "security-incidents", HANDLER, "list_security_incidents")
    assert len(found) == before + 1
    row, = [row for row in found if row["incident_id"] == view["escalation"]["incident_id"]]
    assert (row["origin"], row["impact"]) == ("vendor", "unknown")
    case.refuse(CONTRACT, "escalate", 409, "VENDOR_ALREADY_ESCALATED")

    view = case.act(CONTRACT, "check_exit")
    assert view["status"] == "exited" and not view["remaining"]
    assert len({row["evidence_id"] for row in view["obligations"]}) == len(view["obligations"]) == 3
    assert view["escalation"]  # How it was resolved stays on the case.


def effects(desk):
    world = existing_world(desk.runtime)
    return (tuple(world.service("M14", "refund_provider").submit_calls),
            len(world.service("M09", "channel_send")._results), len(world.service("M07", "signature_provider")._sessions))


def rehearse(case, point):
    case.act(HANDLER, "request", point_id=point["point_id"])
    attempt = case.view()["attempts"][-1]
    case.act(SUPERVISOR, "approve", attempt=attempt["attempt"], digest=attempt["digest"])
    return case.act(HANDLER, "run")


def test_drill_keeps_the_damaged_attempt_and_passes_on_another_point_without_external_work(monkeypatch, contract):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        desk = Desk(client, runtime, contract)
        run(client, existing_world(runtime))  # Reports, signatures, deliveries and money to restore.
        case = Item(desk, "recovery-drills", uuid4(), "recovery_drill", HANDLER)
        board = desk.get("recovery-drills", HANDLER, "list_recovery_drills").json()
        damaged, sound = board["points"]
        assert board["targets"] is None and board["items"] == []
        before = effects(desk)

        case.act(HANDLER, "request", point_id=damaged["point_id"])
        attempt = case.view()["attempts"][0]
        target = {"attempt": 1, "digest": attempt["digest"]}
        case.refuse(HANDLER, "approve", 403, "DRILL_ACCESS_DENIED", **target)
        case.refuse(HANDLER, "run", 409, "DRILL_ACTION_UNAVAILABLE")
        case.refuse(SUPERVISOR, "approve", 409, "DRILL_TARGET_MISMATCH", attempt=1, digest="0" * 64)
        assert case.act(SUPERVISOR, "return", reason="scope_unclear", **target)["status"] == "returned"

        failed = rehearse(case, damaged)
        report = failed["attempts"][-1]["report"]
        assert failed["status"] == "failed" and not report["passed"]
        assert [row["code"] for row in report["checks"] if not row["passed"]] == ["batch_integrity"]
        assert report["batch_sha256"] == damaged["batch_sha256"] and report["loss_window_seconds"] >= 0
        case.refuse(VERIFIER, "verify", 409, "DRILL_ACTION_UNAVAILABLE", accepted=True)

        passed = rehearse(case, sound)
        report = passed["attempts"][-1]["report"]
        assert passed["status"] == "verifying" and report["passed"] and report["external_effects"] == 0
        checks = {row["code"]: row["actual"] for row in report["checks"]}
        assert int(checks["record_counts"]) > 0 and checks["payments_paid"] != "0"
        assert float(checks["journal_balance"]) == 0
        for who in (HANDLER, SUPERVISOR):
            case.refuse(who, "verify", 403, "DRILL_ACCESS_DENIED", accepted=True)
        view = case.act(VERIFIER, "verify", accepted=True)
        assert view["status"] == "verified"
        assert view["attempts"][-1]["target_result"] == "target_not_approved"  # Never shown as met.
        assert [row["report"] and row["report"]["passed"] for row in view["attempts"]] == [None, False, True]
        assert effects(desk) == before


def test_a_replayed_run_reads_the_original_report(desk):
    case = Item(desk, "recovery-drills", uuid4(), "recovery_drill", HANDLER)
    point = desk.get("recovery-drills", HANDLER).json()["points"][1]
    case.act(HANDLER, "request", point_id=point["point_id"])
    attempt = case.view()["attempts"][0]
    case.act(SUPERVISOR, "approve", attempt=1, digest=attempt["digest"])
    version, key = case.view()["version"], "drill-run-0001"
    first = desk.send(case, HANDLER, "run", version=version, key=key)
    report, before = case.view()["attempts"][0]["report"], desk.written()
    again = desk.send(case, HANDLER, "run", version=version, key=key)
    assert again.headers["idempotency-replayed"] == "true" and again.json() == first.json()
    assert case.view()["attempts"][0]["report"] == report and desk.written() == before
    stale = desk.send(case, VERIFIER, "verify", version=version, accepted=True)
    assert stale.status_code == 412
    assert case.act(VERIFIER, "verify", accepted=False)["status"] == "failed"
    assert case.view()["allowed_actions"] == ["request"]


@pytest.mark.parametrize("seconds,result", [(3600, "met"), (None, "missed")])
def test_an_approved_target_is_compared_with_the_measured_time(desk, monkeypatch, seconds, result):
    source = desk.runtime._recovery_services.drills.source
    point = desk.get("recovery-drills", HANDLER).json()["points"][1]
    # Test values only. OPS-01 has not approved a target.
    source._approved_targets = Targets("TEST-ONLY", seconds or 1, seconds or 1)
    if seconds is None:
        from modules.recovery import synthetic_drill
        now = synthetic_drill.utc_now
        batch = source._batches[UUID(point["point_id"])]
        source._batches[UUID(point["point_id"])] = (
            batch[0].__class__(**{**vars(batch[0]), "taken_at": now() - timedelta(minutes=5)}), *batch[1:])
    case = Item(desk, "recovery-drills", uuid4(), "recovery_drill", HANDLER)
    assert rehearse(case, point)["attempts"][0]["target_result"] == result


@pytest.mark.parametrize("change", ["targets", "point"])
@pytest.mark.parametrize("step", ["return", "request"])
def test_an_approved_drill_whose_plan_changed_continues_in_the_same_case(desk, change, step):
    case = Item(desk, "recovery-drills", uuid4(), "recovery_drill", HANDLER)
    source = desk.runtime._recovery_services.drills.source
    other, point = desk.get("recovery-drills", HANDLER).json()["points"]
    case.act(HANDLER, "request", point_id=point["point_id"])
    target = {"attempt": 1, "digest": case.view()["attempts"][0]["digest"]}
    approved = case.act(SUPERVISOR, "approve", **target)
    assert approved["allowed_actions"] == ["run"]
    # An unchanged approval still leaves only the approved drill to run.
    case.refuse(HANDLER, "request", 409, "DRILL_ACTION_UNAVAILABLE", point_id=point["point_id"])
    case.refuse(SUPERVISOR, "return", 409, "DRILL_ACTION_UNAVAILABLE", reason="scope_unclear", **target)

    if change == "targets":
        source._approved_targets = Targets("TEST-ONLY", 3600, 3600)  # OPS-01 has not approved a target.
    else:
        del source._batches[UUID(point["point_id"])]
        point = other
    stale = case.view()
    assert (stale["status"], stale["allowed_actions"]) == ("approved", ["request"])
    assert case.view(SUPERVISOR)["allowed_actions"] == ["return"]
    assert (approved["plan_change"], stale["plan_change"]) == (None, change)
    assert case.view(VERIFIER)["allowed_actions"] == []
    case.refuse(HANDLER, "run", *((412, "DRILL_PLAN_CHANGED") if change == "targets" else (404, "DRILL_POINT_NOT_FOUND")))
    case.refuse(HANDLER, "return", 403, "DRILL_ACCESS_DENIED", reason="plan_changed", **target)

    if step == "return":
        returned = case.act(SUPERVISOR, "return", reason="plan_changed", **target)
        assert (returned["status"], returned["plan_change"]) == ("returned", None)
    view = case.act(HANDLER, "request", point_id=point["point_id"])
    first, second = view["attempts"]
    assert (view["status"], view["plan_change"]) == ("review", None)
    # The first approval stays on record and does not approve the new request.
    assert first["approval"] == approved["attempts"][0]["approval"] and first["report"] is None
    assert (first["returned"] or {}).get("reason") == ("plan_changed" if step == "return" else None)
    assert second["approval"] is None and second["digest"] != first["digest"]
    case.refuse(HANDLER, "run", 409, "DRILL_ACTION_UNAVAILABLE")
    if change == "targets":
        case.refuse(SUPERVISOR, "return", 409, "DRILL_PLAN_UNCHANGED", reason="plan_changed", attempt=2, digest=second["digest"])
        case.act(SUPERVISOR, "approve", attempt=2, digest=second["digest"])
        assert case.act(HANDLER, "run")["attempts"][-1]["target_result"] == "met"
        assert case.act(VERIFIER, "verify", accepted=True)["status"] == "verified"


def test_a_plan_that_changes_before_approval_says_why_it_cannot_be_approved(desk):
    case = Item(desk, "recovery-drills", uuid4(), "recovery_drill", HANDLER)
    point = desk.get("recovery-drills", HANDLER).json()["points"][1]
    case.act(HANDLER, "request", point_id=point["point_id"])
    target = {"attempt": 1, "digest": case.view()["attempts"][0]["digest"]}
    desk.runtime._recovery_services.drills.source._approved_targets = Targets("TEST-ONLY", 60, 60)
    assert case.view(SUPERVISOR)["plan_change"] == "targets"
    assert case.view(SUPERVISOR)["allowed_actions"] == ["return"]
    case.refuse(SUPERVISOR, "approve", 412, "DRILL_PLAN_CHANGED", **target)
    assert case.act(SUPERVISOR, "return", reason="plan_changed", **target)["allowed_actions"] == ["request"]


def test_a_non_synthetic_runtime_keeps_every_workbench_closed():
    from modules.recovery.http import create_router
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=False))
    runtime.include_router(create_router(runtime, None))
    with TestClient(create_app(runtime)) as client:
        for kind, (readers, denial) in LISTS.items():
            headers = {"Authorization": PERSONAS_BY_KEY[readers[0]].authorization}
            response = client.get(BASE + kind, headers=headers)
            assert response.status_code in (403, 503) and "items" not in response.json(), kind
            response = client.get(f"{BASE}{kind}/{uuid4()}", headers=headers)
            assert (response.status_code, response.json()["code"]) == (403, denial)


def test_expired_contract_gets_one_separate_review_without_replaying_the_reply(desk, monkeypatch):
    from datetime import timedelta
    from modules.recovery import synthetic

    case, parent = privacy(desk, "delete")
    source = desk.runtime._recovery_services.privacy.originals
    deadline = synthetic.utc_now() - timedelta(minutes=1)
    source.contract_until = deadline
    monkeypatch.setattr(synthetic, "utc_now", lambda: deadline - timedelta(seconds=1))
    case.act(OWNER, "receive")
    approve(case)
    case.act(OWNER, "process")
    settle(case)
    original = answer(case)

    def followups():
        return [r for r in rows(desk, "privacy-requests", OWNER, "list_privacy_requests")
                if r["kind"] == "delete" and r["request_id"] != parent["request_id"]]

    assert not followups()
    monkeypatch.setattr(synthetic, "utc_now", lambda: deadline)
    row, = followups()
    review = Item(desk, "privacy-requests", row["request_id"], "privacy_request", OWNER)
    review.act(OWNER, "receive")
    approve(review)
    preview = review.act(OWNER, "process")
    operation, = preview["operations"]
    contract = next(i for i in original["decisions"] if i["category"] == "contract")
    assert (operation["version_id"], operation["kind"]) == (contract["version_id"], "deletion_preview")
    assert settle(review) == 1
    answer(review)
    assert case.view() == original
    assert [r["request_id"] for r in followups()] == [row["request_id"]]
