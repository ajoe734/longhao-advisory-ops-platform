"""UC-20-C E02 through the registered commands. HTTP keeps its published shape."""
import json
import subprocess
import sys
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import Command, PlatformError, Principal, utc_now
from modules.audit.evidence import M14AuditEvidence, audit_schema, directory
from modules.audit.postgres_repository import PostgresRepository, Transaction
from modules.audit.service import FINDING, PLAN, REMEDIATE, REPORT, REVIEW, WORKPAPER, AuditService, digest
from qa.test_ux_v4_audit import operating_proof
from qa.test_ux_v4_audit import approve_plan, get, plan_body, platform, post, schemas, source_event  # noqa: F401
from tests.modules.audit import test_ux5_persistence_recovery as recovery
from tests.modules.audit.test_ux5_population_lock import (
    LEAD, PLAN_ID, POLICY, REVIEWER, Plan as SampledPlan, Source, selected,
)

REQUEST = "request_audit_finding_extension"
DECIDE = "decide_audit_finding_extension"
OWNER = PERSONAS_BY_KEY["audit-finance-owner"].principal()
OTHER_OWNER = PERSONAS_BY_KEY["audit-service-owner"].principal()
OUTSIDER = Principal(OWNER.actor_id, UUID(int=93), "test-cross", OWNER.roles | REVIEWER.roles)
TEXT = {"reason": "供應商延後交付", "interim_controls": "每日人工覆核", "residual_risk": "人工覆核仍可能漏件"}
cluster = recovery.cluster
RECOVERY = "tests.modules.audit.test_ux5_persistence_recovery"
MODULE = "tests.modules.audit.test_ux5_finding_extension"  # pytest imports this file without its package


def day(offset):
    return (utc_now().date() + timedelta(days=offset)).isoformat()


@pytest.fixture
def clock(monkeypatch):
    """Move only the extension rules' clock. Stored evidence is never edited."""
    def move(value):
        at = datetime.fromisoformat(value + "T08:00:00+00:00")
        monkeypatch.setattr("modules.audit.finding_extension.utc_now", lambda: at)
    return move


class Plan(SampledPlan):
    """A sealed plan whose one finding is due in ten days."""

    def __init__(self):
        super().__init__()
        for version, source_id in enumerate(selected(), 2):
            self.sample(source_id, version)
        self.seal()
        self.run(WORKPAPER, {"title": "合成底稿", "procedure": "核對控制紀錄", "conclusion": "待補佐證",
                             "sample_ids": [row["id"] for row in self.state()["samples"]]})
        self.add_finding()
        self.finding_id = self.finding()["id"]

    def add_finding(self):
        return self.run(FINDING, {
            "title": "需補核決佐證", "description": "請提供合成改善紀錄", "severity": "high", "due_on": day(10),
            "workpaper_id": self.state()["workpapers"][0]["id"], "responsible_unit": "finance",
            "owner_id": str(OWNER.actor_id),
        })

    def run(self, name, payload, actor=LEAD, version=None, key=None):
        return self.execute(name, version or self.state()["version"], payload, actor, key)

    def finding(self):
        return self.state()["findings"][0]

    def request(self, offset=20, actor=OWNER, version=None, key=None, **changes):
        return self.run(REQUEST, {"finding_id": self.finding_id, **TEXT, "requested_due_on": day(offset), **changes},
                        actor, version, key)

    def decide(self, decision="approve", actor=REVIEWER, version=None, key=None, **changes):
        return self.run(DECIDE, {"finding_id": self.finding_id, "extension_id": self.finding()["extensions"][-1]["id"],
                                 "decision": decision, "note": "已核對暫時控制", **changes}, actor, version, key)

    def remediate(self):
        from longhao_platform.synthetic_world import world_for
        asset = world_for(self.runtime).register_asset("control evidence")
        return self.run(REMEDIATE, {
            "finding_id": self.finding_id, "summary": "合成改善說明",
            "evidence_text": "已補上文件", **operating_proof(), "evidence_asset_ids": [asset.asset_id],
        }, OWNER)

    def review(self, decision):
        fields = ({"unmet_conditions": ["缺件"]} if decision == "return" else
                  {"recheck_sample_ids": [self.source.fresh_event()]})
        return self.run(REVIEW, {**fields, "finding_id": self.finding_id, "decision": decision, "note": "異人複查",
                                 "submission_sha256": self.finding()["submissions"][-1]["sha256"]}, REVIEWER)

    def read(self, actor=REVIEWER):
        return self.service.read_finding_extensions(actor, PLAN_ID, UUID(self.finding_id))

    def refused(self, status, code, call):
        before = self.effects()
        with pytest.raises(PlatformError) as error:
            call()
        assert (error.value.status, error.value.code) == (status, code)
        # A bus role refusal adds one denial entry. State, events and receipts stay put.
        state, events, _, receipts = self.effects()
        assert (state, events, receipts) == (before[0], before[1], before[3])


@pytest.mark.parametrize("state", ["open", "returned"])
def test_owner_requests_and_reviewer_approves_without_rewriting_the_original_deadline(state):
    plan = Plan()
    if state == "returned":
        plan.remediate()
        plan.review("return")
    original = plan.finding()
    assert original["state"] == state
    events, audits = plan.effects()[1:3]

    pending = plan.request().response["extension"]
    assert (pending["due_on"], pending["effective_due_on"]) == (day(10), day(10))
    row, = pending["extensions"]
    assert {key: row[key] for key in TEXT} == TEXT
    assert row["requested_due_on"] == day(20) and row["actor_id"] == str(OWNER.actor_id) and row["decision"] is None
    assert pending["pending_id"] == row["id"]

    approved = plan.decide().response["extension"]
    assert (approved["due_on"], approved["effective_due_on"], approved["pending_id"]) == (day(10), day(20), None)
    decided, = approved["extensions"]
    assert {key: value for key, value in decided.items() if key != "decision"} == {
        key: value for key, value in row.items() if key != "decision"}
    decision = decided["decision"]
    assert decision["decision"] == "approve" and decision["actor_id"] == str(REVIEWER.actor_id)
    assert datetime.fromisoformat(decision["at"]) and decision["request_sha256"] == row["sha256"]
    assert {key: value for key, value in plan.finding().items() if key != "extensions"} == original
    assert plan.read(OWNER) == plan.read(LEAD) == plan.read() == approved

    # One index event and one named audit entry per command, with no free text.
    added, logged = plan.effects()[1][len(events):], plan.effects()[2][len(audits):]
    assert [row.payload["focus_id"] for row in added] == [plan.finding_id] * 2
    assert [row.action for row in logged] == [f"m14.{REQUEST}", f"m14.{DECIDE}"]
    assert [row.redacted_changes for row in logged] == [{"extension_request": "changed"}, {"extension_decision": "changed"}]
    assert not any(text in str(added) + str(logged) for text in TEXT.values())


@pytest.mark.parametrize("changes", [
    *({key: value} for key in TEXT for value in ("", " \n", None, "字" * 2001)),
    {"requested_due_on": "20990101"}, {"requested_due_on": "2099-W01-1"}, {"requested_due_on": "2099-02-30"},
    {"requested_due_on": None}, {"due_on": "2099-01-01"}, {"finding_id": "not-a-uuid"},
], ids=lambda changes: ascii(changes)[:48])
def test_request_needs_every_field(changes):
    plan = Plan()
    plan.refused(422, "AUDIT_INVALID_REQUEST", lambda: plan.request(**changes))


@pytest.mark.parametrize("missing", [*TEXT, "requested_due_on", "finding_id"])
def test_request_cannot_omit_a_field(missing):
    plan = Plan()
    body = {"finding_id": plan.finding_id, **TEXT, "requested_due_on": day(20)}
    del body[missing]
    plan.refused(422, "AUDIT_INVALID_REQUEST", lambda: plan.run(REQUEST, body, OWNER))


@pytest.mark.parametrize("changes", [
    {"note": " "}, {"note": None}, {"decision": "close"}, {"extension_id": "x"}, {"requested_due_on": "2099-01-01"},
], ids=str)
def test_decision_needs_a_note_and_a_known_outcome(changes):
    plan = Plan()
    plan.request()
    plan.refused(422, "AUDIT_INVALID_REQUEST", lambda: plan.decide(**changes))


def test_only_the_owner_requests_and_only_the_named_reviewer_decides():
    plan = Plan()
    plan.refused(404, "AUDIT_FINDING_NOT_FOUND", lambda: plan.request(actor=OTHER_OWNER))
    for actor in (LEAD, REVIEWER):
        plan.refused(403, "AUTHORIZATION_DENIED", lambda: plan.request(actor=actor))
    # Another tenant has no such plan at any version it can claim.
    plan.refused(412, "STALE_AGGREGATE_VERSION", lambda: plan.request(actor=OUTSIDER))
    absent = {"finding_id": plan.finding_id, **TEXT, "requested_due_on": day(20)}
    plan.refused(404, "AUDIT_PLAN_NOT_FOUND", lambda: plan.execute(REQUEST, 0, absent, OUTSIDER))
    plan.request()
    decision = {"finding_id": plan.finding_id, "extension_id": plan.finding()["extensions"][0]["id"],
                "decision": "approve", "note": "越權"}
    both = OWNER.roles | REVIEWER.roles
    plan.refused(403, "AUTHORIZATION_DENIED", lambda: plan.decide(actor=OWNER))
    plan.refused(403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED", lambda: plan.decide(actor=LEAD))
    for actor in (Principal(OWNER.actor_id, OWNER.tenant_id, "test-dual-owner", both),
                  Principal(UUID(int=91), OWNER.tenant_id, "test-other-auditor", both)):
        plan.refused(404, "AUDIT_PLAN_NOT_FOUND", lambda: plan.decide(actor=actor))
    plan.refused(412, "STALE_AGGREGATE_VERSION", lambda: plan.decide(actor=OUTSIDER))
    plan.refused(404, "AUDIT_PLAN_NOT_FOUND", lambda: plan.execute(DECIDE, 0, decision, OUTSIDER))
    plan.refused(404, "AUDIT_EXTENSION_NOT_FOUND", lambda: plan.decide(extension_id=str(uuid4())))
    for actor in (OTHER_OWNER, OUTSIDER):
        with pytest.raises(PlatformError) as error:
            plan.read(actor)
        assert error.value.status == 404


def test_reviewer_who_also_owns_the_finding_cannot_decide():
    # The finding command refuses this assignment. Guard an imported plan too.
    plan = Plan()
    plan.request()
    state = plan.state()
    state["findings"][0]["owner_id"] = str(REVIEWER.actor_id)
    command = Command(f"m14.{DECIDE}", PLAN, PLAN_ID, state["version"], str(uuid4()), {
        "finding_id": plan.finding_id, "extension_id": state["findings"][0]["extensions"][0]["id"],
        "decision": "approve", "note": "自核",
    })
    with pytest.raises(PlatformError, match="AUDIT_INDEPENDENT_REVIEW_REQUIRED"):
        plan.service.commands[DECIDE](state, command, REVIEWER)


def test_late_approval_keeps_the_overdue_fact(clock):
    plan = Plan()
    clock(day(10))
    assert not plan.read()["original_overdue"]  # the due date itself is still on time
    clock(day(11))
    assert plan.read()["original_overdue"] and plan.read()["effective_overdue"]
    plan.request(20)
    clock(day(12))
    late = plan.decide().response["extension"]
    row, = late["extensions"]
    for facts in (row, row["decision"]):
        assert (facts["due_on"], facts["effective_due_on"]) == (day(10), day(10))
        assert facts["original_overdue"] and facts["effective_overdue"]
    # The new deadline is running, but the original one stays missed.
    assert late["effective_due_on"] == day(20) and not late["effective_overdue"] and late["original_overdue"]

    # A later extension still names the deadline it replaced and the first one.
    clock(day(15))
    plan.request(30)
    second = plan.decide().response["extension"]
    assert [entry["decision"]["effective_due_on"] for entry in second["extensions"]] == [day(10), day(20)]
    assert second["due_on"] == day(10) and second["effective_due_on"] == day(30) and second["original_overdue"]
    assert second["extensions"][0] == row


def test_extension_before_the_deadline_does_not_make_a_later_close_on_time(clock, monkeypatch):
    plan = Plan()
    plan.request(20)
    row, = plan.decide().response["extension"]["extensions"]
    assert not row["original_overdue"] and not row["decision"]["original_overdue"]
    plan.remediate()
    closed_at = datetime.fromisoformat(day(15) + "T08:00:00+00:00")
    monkeypatch.setattr("modules.audit.evidence.utc_now", lambda: closed_at)
    plan.review("close")
    clock(day(90))  # reading much later must not turn a closed finding overdue
    result = plan.read()
    assert result["state"] == "closed" and result["original_overdue"] and not result["effective_overdue"]


def test_pending_and_rejected_requests_leave_the_deadline_and_the_remediation_flow():
    plan = Plan()
    plan.request()
    assert plan.read()["effective_due_on"] == day(10)
    plan.remediate()
    assert plan.finding()["state"] == "submitted" and plan.read()["pending_id"]
    rejected = plan.decide("reject").response["extension"]
    assert plan.finding()["state"] == "submitted"
    assert rejected["effective_due_on"] == day(10) and rejected["pending_id"] is None
    assert rejected["extensions"][0]["decision"]["decision"] == "reject"
    plan.review("return")
    # A refusal permits a new request and stays in the history.
    plan.request(25)
    plan.remediate()
    plan.review("close")
    assert plan.finding()["state"] == "closed"
    history = plan.read()
    assert len(history["extensions"]) == 2 and history["effective_due_on"] == day(10)
    assert history["pending_id"] is None and history["extensions"][1]["decision"] is None
    # An undecided request cannot move the deadline of a closed finding.
    plan.refused(409, "AUDIT_FINDING_STATE_CONFLICT", plan.decide)


def test_new_deadline_must_be_later_and_only_one_request_waits(clock):
    plan = Plan()
    for offset in (9, 10):
        plan.refused(422, "AUDIT_EXTENSION_DUE_DATE_INVALID", lambda: plan.request(offset))
    plan.request(20)
    plan.refused(409, "AUDIT_EXTENSION_PENDING", lambda: plan.request(30))
    plan.decide()
    plan.refused(409, "AUDIT_EXTENSION_DECIDED", plan.decide)
    for offset in (15, 20):  # later than the original, not than the current deadline
        plan.refused(422, "AUDIT_EXTENSION_DUE_DATE_INVALID", lambda: plan.request(offset))
    clock(day(40))
    plan.refused(422, "AUDIT_EXTENSION_DUE_DATE_INVALID", lambda: plan.request(39))
    plan.request(41)
    clock(day(42))  # the requested date lapsed while waiting
    plan.refused(422, "AUDIT_EXTENSION_DUE_DATE_INVALID", plan.decide)
    assert plan.decide("reject").response["extension"]["effective_due_on"] == day(20)


def test_other_finding_is_independent():
    plan = Plan()
    plan.add_finding()
    plan.request()
    other = plan.state()["findings"][1]
    assert "extensions" not in other
    result = plan.request(finding_id=other["id"].upper()).response["extension"]
    assert result["finding_id"] == other["id"] and len(result["extensions"]) == 1
    # A request belongs to its finding even within one plan.
    plan.refused(404, "AUDIT_EXTENSION_NOT_FOUND", lambda: plan.decide(finding_id=other["id"]))


def test_replay_and_expected_version():
    plan = Plan()
    version = plan.state()["version"]
    first = plan.request(key="extend-once", version=version)
    decided = plan.decide(key="decide-once", version=version + 1)
    before = plan.effects()
    again = plan.request(key="extend-once", version=version)
    assert again.replayed and (again.response, again.event_ids) == (first.response, first.event_ids)
    repeat = plan.decide(key="decide-once", version=version + 1)
    assert repeat.replayed and repeat.response == decided.response
    plan.refused(409, "IDEMPOTENCY_PAYLOAD_CONFLICT", lambda: plan.request(21, key="extend-once", version=version))
    plan.refused(409, "IDEMPOTENCY_PAYLOAD_CONFLICT", lambda: plan.decide("reject", key="decide-once", version=version + 1))
    plan.refused(412, "STALE_AGGREGATE_VERSION", lambda: plan.decide("reject", version=version + 1))
    assert plan.effects() == before


def test_closed_finding_and_issued_report_are_final():
    plan = Plan()
    plan.request()
    plan.decide()
    plan.remediate()
    plan.review("close")
    plan.refused(409, "AUDIT_FINDING_STATE_CONFLICT", lambda: plan.request(30))
    plan.run(REPORT, {"note": "合成報告"})
    issued = plan.state()
    plan.refused(409, "AUDIT_FINDING_STATE_CONFLICT", lambda: plan.request(30))
    assert plan.state()["report"] == issued["report"]
    # The digest covers the retained extension history.
    report = dict(issued["report"])
    checksum = report.pop("report_sha256")
    material = {"report": report, "approval": issued["approval"], "workpapers": issued["workpapers"],
                "findings": issued["findings"]}
    assert checksum == digest(material)
    assert issued["findings"][0]["extensions"][0]["decision"]["decision"] == "approve"
    assert audit_schema("AuditPlanDetail").is_valid(plan.service.read_plan(LEAD, PLAN_ID))


def test_published_http_shapes_do_not_expose_unapproved_fields(platform, schemas):  # noqa: F811
    from tests.modules.audit.test_ux5_population_lock import synthetic_control_population

    client, runtime = platform
    source = source_event(client)
    draft = plan_body(client, source)
    with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
        path, plan = approve_plan(client, draft, "internal-auditor", schemas)

        def ok(response, name):
            assert response.status_code in (200, 201), response.text
            body = response.json()
            errors = list(audit_schema(name).iter_errors(body))
            assert not errors, errors
            return body

        plan = ok(post(client, path + "/samples", {"source_event_id": chosen["id"], "selection_reason": "合成",
                                                   "collection_minutes": 5}, version=2), "AuditPlanDetail")
    plan = ok(post(client, path + "/workpapers", {
        "title": "合成底稿", "procedure": "核對", "conclusion": "待補", "sample_ids": [plan["samples"][0]["id"]],
    }, version=3), "AuditPlanDetail")
    plan = ok(post(client, path + "/findings", {
        "title": "需補佐證", "description": "合成", "severity": "high", "due_on": day(10), "responsible_unit": "finance",
        "workpaper_id": plan["workpapers"][0]["id"], "owner_id": str(OWNER.actor_id),
    }, version=4), "AuditPlanDetail")
    finding = plan["findings"][0]

    def send(name, version, body, actor):
        return runtime.commands.execute(Command(f"m14.{name}", PLAN, UUID(plan["id"]), version, str(uuid4()), {
            "finding_id": finding["id"], **body}), actor).response["extension"]

    pending = send(REQUEST, 5, {**TEXT, "requested_due_on": day(20)}, OWNER)
    send(DECIDE, 6, {"extension_id": pending["pending_id"], "decision": "approve", "note": "合成核定"}, REVIEWER)
    for actor in ("internal-auditor", "audit-reviewer"):
        body = ok(get(client, path, actor), "AuditPlanDetail")
        assert body["version"] == 7
        assert body["findings"][0]["effective_due_on"] == day(20)
        assert len(body["findings"][0]["extensions"]) == 1
    assigned, = ok(get(client, "/workspace", "audit-finance-owner"), "AuditWorkspace")["assignments"]
    assert assigned["version"] == 7 and assigned["due_on"] == day(10) and assigned["effective_due_on"] == day(20)
    receipt = ok(post(client, f"{path}/findings/{finding['id']}/remediation",
                      {"summary": "合成改善", "evidence_text": "已補"}, "audit-finance-owner", version=7), "AuditFindingReceipt")
    review = {"decision": "return", "unmet_conditions": ["缺件"], "note": "請補件", "submission_sha256": receipt["finding"]["submissions"][0]["sha256"]}
    ok(post(client, f"{path}/findings/{finding['id']}/review", review, "audit-reviewer", version=8), "AuditPlanDetail")


@pytest.mark.parametrize("action", ["extension_request", "extension_decision"])
def test_postgres_projection_never_relabels_an_extension(action):
    # 0007 has no extension kind. After a review exists, the former fallback
    # would store that review again under the extension command.
    class Db:
        statements = []

        def execute(self, statement, parameters=()):
            self.statements.append(statement if isinstance(statement, str) else statement.as_string(None))
            return self

        def fetchone(self):
            return (8,)

    plan = Plan()
    plan.remediate()
    plan.review("return")
    state = {**plan.state(), "version": 8}
    db = Db()
    Transaction(db, OWNER.tenant_id, None).advance(state, OWNER.actor_id, action, plan.finding_id)
    assert len(db.statements) == 1 and "UPDATE internal_audit.plan" in db.statements[0]


class Host:
    """The production repository and service over the disposable hosted cluster."""

    def __init__(self, runtime, plan_id, finding_id):
        providers = runtime.config.audit_providers
        self.service = AuditService(
            runtime, M14AuditEvidence(source=providers.source), sampling_policy=POLICY,
            repository=PostgresRepository(runtime.catalog, providers), staff_directory=directory,
        )
        self.plan_id, self.finding_id = UUID(plan_id), finding_id

    def send(self, name, version, body, actor, key=None):
        return self.service.bus.execute(Command(f"m14.{name}", PLAN, self.plan_id, version, key or str(uuid4()), {
            "finding_id": self.finding_id, **body}), actor)

    def read(self, actor=REVIEWER):
        return self.service.read_finding_extensions(actor, self.plan_id, UUID(self.finding_id))


def test_postgres_extension_history_and_transactions(cluster, clock, capsys):
    root, db = cluster

    def process(module, *args):
        return json.loads(subprocess.check_output([sys.executable, "-m", module, root, *args], text=True))

    saved = process(RECOVERY, "write")
    path, finding = "/plans/" + saved["id"], saved["findings"][0]
    assert finding["due_on"] == "2099-01-01"

    def history():
        return [db.execute(f"SELECT to_jsonb(t) FROM {table} t ORDER BY to_jsonb(t)::text").fetchall() for table in (
            "internal_audit.plan", "internal_audit.record", "core.object_asset", "core.idempotency_record",
            "core.outbox", "core.audit_event")]

    with recovery.platform(root, Source()) as client:
        host = Host(client.app.state.runtime, saved["id"], finding["id"])
        clock("2099-01-05")  # already late
        body = {**TEXT, "requested_due_on": "2099-03-01"}
        records = history()[1]

        def refused(status, call):
            before = history()
            with pytest.raises(PlatformError) as error:
                call()
            assert error.value.status == status
            # A role refusal appends its denial entry. No other row may differ.
            assert history()[:-1] == before[:-1]
            return before[-1] == history()[-1]

        assert refused(503, lambda: host.send(REQUEST, 7, body, OWNER, "rollback-commit"))
        assert host.read()["extensions"] == [] and host.read()["version"] == 7
        assert refused(404, lambda: host.send(REQUEST, 0, body, OUTSIDER))
        first = host.send(REQUEST, 7, body, OWNER, "extend-once")
        again = host.send(REQUEST, 7, body, OWNER, "extend-once")
        assert again.replayed and again.response == first.response
        assert refused(409, lambda: host.send(REQUEST, 7, {**body, "reason": "改動"}, OWNER, "extend-once"))
        approve = {"extension_id": first.response["extension"]["pending_id"], "decision": "approve", "note": "合成核定"}
        assert refused(403, lambda: host.send(DECIDE, 8, approve, LEAD))
        assert not refused(403, lambda: host.send(DECIDE, 8, approve, OWNER))
        assert refused(503, lambda: host.send(DECIDE, 8, approve, REVIEWER, "rollback-commit"))
        assert host.read()["effective_due_on"] == "2099-01-01"

        def decide(key):
            try:
                return host.send(DECIDE, 8, approve, REVIEWER, key).version
            except PlatformError as error:
                return error.status

        assert sorted(recovery.parallel(decide, ["decide-A", "decide-B"])) == [9, 412]
        assert history()[1] == records  # no record is mislabelled as a finding or review
        final = host.read()
        assert (final["due_on"], final["effective_due_on"], final["version"]) == ("2099-01-01", "2099-03-01", 9)
        entry, = final["extensions"]
        assert entry["decision"]["effective_overdue"] and entry["decision"]["actor_id"] == str(REVIEWER.actor_id)
        operations = db.execute("""SELECT operation,response_status FROM core.idempotency_record
                                   WHERE operation LIKE '%extension' ORDER BY completed_at""").fetchall()
        assert operations == [(f"m14.{REQUEST}", 201), (f"m14.{DECIDE}", 200)]
        published = recovery.success(get(client, path))
        assert audit_schema("AuditPlanDetail").is_valid(published)
        assert published["findings"][0]["due_on"] == "2099-01-01"
        assert published["findings"][0]["effective_due_on"] == "2099-03-01"
        assert published["findings"][0]["extensions"] == final["extensions"]

    # New interpreters rebuild both reads from PostgreSQL and archived bytes.
    # Their real clock is before 2099, so compare the stored history itself.
    restored = process(MODULE, saved["id"], finding["id"])
    assert restored["extensions"] == final["extensions"]
    assert (restored["due_on"], restored["effective_due_on"]) == ("2099-01-01", "2099-03-01")
    assert process(RECOVERY, "read", saved["id"]) == published

    source = Source()
    with recovery.platform(root, source) as client:
        target = f"{path}/findings/{finding['id']}"
        receipt = recovery.success(post(client, target + "/remediation", {
            "summary": "合成改善", "evidence_text": "已補", **operating_proof(), "evidence_asset_ids": [recovery.proof_asset(client)],
        }, "audit-finance-owner", version=9))
        recovery.success(post(client, target + "/review", {
            "decision": "close", "recheck_sample_ids": [source.fresh_event()], "note": "異人複查", "submission_sha256": receipt["finding"]["submissions"][0]["sha256"],
        }, "audit-reviewer", version=10))
        report = recovery.success(post(client, path + "/reports", {"note": "合成報告"}, version=11))["report"]
        host = Host(client.app.state.runtime, saved["id"], finding["id"])
        assert refused(409, lambda: host.send(REQUEST, 12, {**body, "requested_due_on": "2099-04-01"}, OWNER))
        assert recovery.success(get(client, path))["report"] == report
        assert host.read()["extensions"] == final["extensions"]
    with capsys.disabled():
        print("\nAUDIT_EXTENSION_PG completed")


if __name__ == "__main__":
    with recovery.platform(sys.argv[1], Source()) as host_client:
        print(json.dumps(Host(host_client.app.state.runtime, *sys.argv[2:]).read()))
