"""UC-20-C E02 deadline extensions through the mounted UC-20 HTTP routes."""
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.types import Principal, utc_now
from modules.audit.evidence import audit_schema
from qa.test_ux_v4_audit import (
    LEAD, OTHER_OWNER, OWNER, PREFIX, REVIEWER, ExtendedSyntheticAuth, approve_plan, auth, checked, denied, get,
    identity, plan_body, platform, post, schemas, source_event,  # noqa: F401
)
from tests.modules.audit import test_ux5_persistence_recovery as recovery
from tests.modules.audit.test_ux5_idempotency_headers import deltas, snapshot
from tests.modules.audit.test_ux5_population_lock import Source

REQUEST = "m14.request_audit_finding_extension"
DECIDE = "m14.decide_audit_finding_extension"
OWNER_AUDITOR = "owner-auditor"  # the responsible person, who also holds the auditor role
TEXT = {"reason": "供應商延後交付", "interim_controls": "每日人工覆核", "residual_risk": "人工覆核仍可能漏件"}
APPROVE = {"decision": "approve", "note": "已核對暫時控制"}
cluster = recovery.cluster


def day(offset):
    return (utc_now().date() + timedelta(days=offset)).isoformat()


@pytest.fixture
def clock(monkeypatch):
    """Move only the extension rules' clock. Stored evidence is never edited."""
    def move(offset):
        at = datetime.fromisoformat(day(offset) + "T08:00:00+00:00")
        monkeypatch.setattr("modules.audit.finding_extension.utc_now", lambda: at)
    return move


@dataclass
class Case:
    """A plan at version 5 whose one finding is due in ten days."""
    client: TestClient
    runtime: object
    plan: str
    finding: str
    published: dict

    @property
    def path(self):
        return f"{self.plan}/findings/{self.finding}/extensions"

    def body(self, offset=20, **changes):
        return {**TEXT, "requested_due_on": day(offset), **changes}

    def request(self, offset=20, actor=OWNER, version=5, key=None, **changes):
        return post(self.client, self.path, self.body(offset, **changes), actor, version=version, key=key)

    def decide(self, extension, actor=REVIEWER, version=6, key=None, **changes):
        return post(self.client, f"{self.path}/{extension}/decision", {**APPROVE, **changes}, actor,
                    version=version, key=key)

    def pending(self):
        return extension_of(self.request(), 201, 6)["pending_id"]

    def send(self, path, actor, raw, *fields):
        headers = [*auth(actor).items(), ("Content-Type", "application/json"), *fields]
        return self.client.post(PREFIX + path, headers=headers, content=raw)


def extension_of(response, status, version, replayed=False):
    assert response.status_code == status, response.text
    assert response.headers["ETag"] == f'"{version}"'
    assert response.headers["Idempotency-Replayed"] == str(replayed).lower()
    body = response.json()
    assert body.keys() == {"extension"} and body["extension"]["version"] == version
    return body["extension"]


@pytest.fixture
def case(platform, schemas):  # noqa: F811
    from tests.modules.audit.test_ux5_population_lock import synthetic_control_population

    client, runtime = platform
    source = source_event(client)
    draft = plan_body(client, source)
    with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
        path, _ = approve_plan(client, draft, LEAD, schemas)
        plan = checked(post(client, path + "/samples", {
            "source_event_id": chosen["id"], "selection_reason": "合成選樣", "collection_minutes": 5,
        }, version=2), 201, schemas, "AuditPlanDetail")
    plan = checked(post(client, path + "/workpapers", {
        "title": "合成底稿", "procedure": "核對控制紀錄", "conclusion": "待補佐證",
        "sample_ids": [plan["samples"][0]["id"]],
    }, version=3), 201, schemas, "AuditPlanDetail")
    plan = checked(post(client, path + "/findings", {
        "title": "需補核決佐證", "description": "請提供合成改善紀錄", "severity": "high", "due_on": day(10),
        "workpaper_id": plan["workpapers"][0]["id"], "responsible_unit": "finance",
        "owner_id": identity(client, OWNER),
    }, version=4), 201, schemas, "AuditPlanDetail")
    authenticate = runtime.authenticator.authenticate

    def with_owner_auditor(request):
        if request.headers.get("authorization") == f"Bearer synthetic-{OWNER_AUDITOR}":
            owner = PERSONAS_BY_KEY[OWNER].principal()
            return Principal(owner.actor_id, owner.tenant_id, "test-owner-auditor", owner.roles | {"internal_auditor"})
        return authenticate(request)

    with patch.object(runtime.authenticator, "authenticate", with_owner_auditor):
        yield Case(client, runtime, path, plan["findings"][0]["id"], plan)


def refused(case, call, status, code, *, recorded=None):
    """No state, event or receipt. An access refusal adds exactly one denial entry."""
    before = snapshot(case.runtime.store)
    response = call()
    after = snapshot(case.runtime.store)
    denied(response, status, code)
    assert response.headers["content-type"] == "application/problem+json"
    assert "ETag" not in response.headers and "Idempotency-Replayed" not in response.headers
    assert (after[0], after[1], after[3]) == (before[0], before[1], before[3])
    added = after[2][len(before[2]):]
    assert after[2][:len(before[2])] == before[2]
    if recorded is None:
        assert not added
        return
    entry, = added
    assert (entry.action, entry.outcome, entry.redacted_changes) == (recorded, "denied", {code: "changed"})
    assert entry.resource_type == "audit_plan" and str(entry.resource_id) == case.plan.removeprefix("/plans/")
    assert entry.correlation_id == UUID(response.headers["X-Correlation-Id"])


def test_owner_requests_and_named_reviewer_approves(case, schemas):  # noqa: F811
    before = snapshot(case.runtime.store)
    pending = extension_of(case.request(), 201, 6)
    row, = pending["extensions"]
    assert {key: row[key] for key in TEXT} == TEXT and row["requested_due_on"] == day(20)
    assert row["actor_id"] == identity(case.client, OWNER) and row["decision"] is None
    assert (pending["pending_id"], pending["finding_id"]) == (row["id"], case.finding)
    assert (pending["due_on"], pending["effective_due_on"]) == (day(10), day(10))

    approved = extension_of(case.decide(row["id"]), 200, 7)
    assert (approved["due_on"], approved["effective_due_on"], approved["pending_id"]) == (day(10), day(20), None)
    decided, = approved["extensions"]
    decision = decided.pop("decision")
    row.pop("decision")
    assert decided == row
    assert {key: decision[key] for key in APPROVE} == APPROVE
    assert decision["actor_id"] == identity(case.client, REVIEWER) and decision["request_sha256"] == row["sha256"]
    # The policy is undecided. The response must say so and give no limit.
    assert approved["policy_status"] == "TBD"

    after = snapshot(case.runtime.store)
    assert deltas(before, after) == (0, 2, 2, 2)
    assert [entry.action for entry in after[2][-2:]] == [REQUEST, DECIDE]
    assert not any(text in str(after[1]) + str(after[2]) for text in [*TEXT.values(), APPROVE["note"]])
    # The published plan keeps its original deadline and exposes extension history.
    detail = checked(get(case.client, case.plan), 200, schemas, "AuditPlanDetail")
    assert detail["version"] == 7
    assert detail["findings"][0]["id"] == case.finding
    assert detail["findings"][0]["due_on"] == day(10)
    assert detail["findings"][0]["effective_due_on"] == day(20)
    assert detail["findings"][0]["extensions"] == [{**decided, "decision": decision}]


def test_both_sides_read_the_same_history(case):
    empty = checked(get(case.client, case.path, REVIEWER), 200, {})
    assert (empty["version"], empty["extensions"], empty["pending_id"]) == (5, [], None)
    pending = extension_of(case.request(), 201, 6)
    before = snapshot(case.runtime.store)
    for actor in (OWNER, REVIEWER, LEAD):
        response = get(case.client, case.path, actor)
        assert checked(response, 200, {}) == pending and response.headers["ETag"] == '"6"'
    for actor, status, code in (
        (OTHER_OWNER, 404, "AUDIT_FINDING_NOT_FOUND"), ("dual-auditor", 404, "AUDIT_FINDING_NOT_FOUND"),
        ("outside-tenant", 404, "AUDIT_PLAN_NOT_FOUND"), ("member-a", 403, "AUTHORIZATION_DENIED"),
        ("audit-service", 403, "AUDIT_STAFF_REQUIRED"),
    ):
        denied(get(case.client, case.path, actor), status, code)
    assert case.client.get(PREFIX + case.path).status_code == 401
    assert snapshot(case.runtime.store) == before


def test_rejection_keeps_the_deadline_and_allows_a_new_request(case):
    rejected = extension_of(case.decide(case.pending(), decision="reject"), 200, 7)
    assert rejected["effective_due_on"] == day(10) and rejected["pending_id"] is None
    assert rejected["extensions"][0]["decision"]["decision"] == "reject"
    again = extension_of(case.request(25, version=7), 201, 8)
    assert len(again["extensions"]) == 2 and again["extensions"][0] == rejected["extensions"][0]


def test_late_approval_keeps_the_overdue_fact(case, clock):
    clock(11)
    extension = case.pending()
    clock(12)
    late = extension_of(case.decide(extension), 200, 7)
    row, = late["extensions"]
    for facts in (row, row["decision"]):
        assert (facts["due_on"], facts["effective_due_on"]) == (day(10), day(10))
        assert facts["original_overdue"] and facts["effective_overdue"]
    assert (late["due_on"], late["effective_due_on"]) == (day(10), day(20))
    assert late["original_overdue"] and not late["effective_overdue"]
    assert get(case.client, case.path, OWNER).json() == late


def test_access_refusals_leave_a_denial_entry(case):
    for actor, status, code in (
        (OTHER_OWNER, 404, "AUDIT_FINDING_NOT_FOUND"),
        ("outside-tenant", 404, "AUDIT_PLAN_NOT_FOUND"),
        (LEAD, 403, "AUTHORIZATION_DENIED"), (REVIEWER, 403, "AUTHORIZATION_DENIED"),
        ("member-a", 403, "AUTHORIZATION_DENIED"),
    ):
        refused(case, lambda: case.request(actor=actor), status, code, recorded=REQUEST)
    extension = case.pending()
    for actor, status, code in (
        (OWNER, 403, "AUTHORIZATION_DENIED"),  # no self approval
        (OWNER_AUDITOR, 404, "AUDIT_PLAN_NOT_FOUND"),  # nor with the auditor role added
        (LEAD, 403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED"),
        ("dual-auditor", 404, "AUDIT_PLAN_NOT_FOUND"),
        ("outside-tenant", 404, "AUDIT_PLAN_NOT_FOUND"),
        (OTHER_OWNER, 403, "AUTHORIZATION_DENIED"), ("member-a", 403, "AUTHORIZATION_DENIED"),
        ("audit-service", 403, "AUDIT_STAFF_REQUIRED"),
    ):
        refused(case, lambda: case.decide(extension, actor), status, code, recorded=DECIDE)
    assert case.client.post(PREFIX + case.path, json=case.body()).status_code == 401
    assert extension_of(case.decide(extension), 200, 7)["effective_due_on"] == day(20)


def test_denial_belongs_to_the_callers_tenant_and_holds_no_text(case):
    own = PERSONAS_BY_KEY[OWNER].principal().tenant_id
    before = len(case.runtime.store.audits(own))
    denied(case.request(actor="outside-tenant"), 404, "AUDIT_PLAN_NOT_FOUND")
    assert len(case.runtime.store.audits(own)) == before
    entry, = case.runtime.store.audits(UUID(int=93))
    assert entry.actor_id == UUID(int=92) and not any(text in str(entry) for text in TEXT.values())


def test_existing_commands_keep_their_roles_and_records(case):
    remediation = f"{case.plan}/findings/{case.finding}/remediation"
    edit = {"summary": "合成改善", "evidence_text": "已補"}
    review = {"decision": "close", "note": "自行結案", "submission_sha256": "a" * 64}
    for path, body, actor, status, code in (
        (remediation, edit, REVIEWER, 403, "AUTHORIZATION_DENIED"),
        (remediation, edit, OTHER_OWNER, 404, "AUDIT_FINDING_NOT_FOUND"),
        (remediation, edit, "outside-tenant", 404, "AUDIT_PLAN_NOT_FOUND"),
        (remediation.replace("remediation", "review"), review, OWNER, 403, "AUTHORIZATION_DENIED"),
    ):
        refused(case, lambda: post(case.client, path, body, actor, version=5), status, code)


@pytest.fixture(params=["request", "decision"])
def command(request, case):
    """Path, actor, version and a valid body of each new command."""
    if request.param == "request":
        return case, case.path, OWNER, 5, case.body()
    return case, f"{case.path}/{case.pending()}/decision", REVIEWER, 6, dict(APPROVE)


def test_headers_are_checked_before_any_effect(command):
    case, path, actor, version, body = command
    raw = json.dumps(body)
    key = ("Idempotency-Key", str(uuid4()))
    match = ("If-Match", f'"{version}"')
    for fields, status, code in (
        ([key], 428, "AUDIT_IF_MATCH_REQUIRED"),
        ([key, ("If-Match", str(version))], 422, "AUDIT_ETAG_INVALID"),
        ([key, ("If-Match", f'W/"{version}"')], 422, "AUDIT_ETAG_INVALID"),
        ([key, ("If-Match", "*")], 422, "AUDIT_ETAG_INVALID"),
        ([key, match, match], 422, "AUDIT_ETAG_INVALID"),
        ([key, ("If-Match", f'"{version - 1}"')], 412, "STALE_AGGREGATE_VERSION"),
        ([key, ("If-Match", f'"{version + 1}"')], 412, "STALE_AGGREGATE_VERSION"),
        ([match], 428, "IDEMPOTENCY_KEY_REQUIRED"),
        ([match, key, key], 428, "IDEMPOTENCY_KEY_REQUIRED"),
        ([match, key, ("Idempotency-Key", str(uuid4()))], 428, "IDEMPOTENCY_KEY_REQUIRED"),
        ([match, ("Idempotency-Key", "short")], 428, "IDEMPOTENCY_KEY_REQUIRED"),
    ):
        refused(case, lambda: case.send(path, actor, raw, *fields), status, code)
    # None of the refusals used up the key.
    assert case.send(path, actor, raw, key, match).headers["Idempotency-Replayed"] == "false"


def test_body_is_strict_before_any_effect(command):
    case, path, actor, version, body = command
    fields = ("Idempotency-Key", str(uuid4())), ("If-Match", f'"{version}"')
    raw = json.dumps(body)
    duplicates = [raw[:-1] + "," + json.dumps({name: value})[1:] for name, value in body.items()]
    duplicates.append(raw[:-1] + "," + json.dumps({next(iter(body)): "改動"})[1:])
    for value in (*duplicates, "", "{", b'{"note":"\xff"}'):
        refused(case, lambda: case.send(path, actor, value, *fields), 400, "AUDIT_INVALID_JSON")

    bad = [[], None, *({key: value for key, value in body.items() if key != name} for name in body)]
    bad += [{**body, name: value} for name in body for value in (None, 1, "", "字" * 2001)]
    # Path identifiers and server facts are not caller fields.
    bad += [{**body, name: value} for name, value in (
        ("finding_id", case.finding), ("extension_id", str(uuid4())), ("due_on", day(30)),
        ("effective_due_on", day(30)), ("actor_id", str(uuid4())), ("tenant_id", str(uuid4())), ("extra", "x"),
    )]
    if "decision" in body:
        bad += [{**body, "decision": value} for value in ("close", "Approve")]
    else:
        bad += [{**body, "requested_due_on": value} for value in ("20990101", "2099-02-30", "2099-W01-1", day(20) + " ")]
    for value in bad:
        refused(case, lambda: case.send(path, actor, json.dumps(value), *fields), 422, "AUDIT_INVALID_REQUEST")
    text = "note" if "note" in body else "interim_controls"
    refused(case, lambda: case.send(path, actor, json.dumps({**body, text: " \n"}), *fields), 422, "AUDIT_REQUIRED_TEXT")
    assert case.send(path, actor, raw, *fields).headers["Idempotency-Replayed"] == "false"


def test_same_key_returns_the_original_receipt_once(case):
    before = snapshot(case.runtime.store)
    first = case.request(key="extend-once")
    pending = extension_of(first, 201, 6)
    second = case.decide(pending["pending_id"], key="decide-once")
    approved = extension_of(second, 200, 7)
    committed = snapshot(case.runtime.store)
    assert deltas(before, committed) == (0, 2, 2, 2)
    # Replays return the receipt of their own version, not the current state.
    assert extension_of(case.request(key="extend-once"), 201, 6, replayed=True) == pending
    assert extension_of(case.decide(pending["pending_id"], key="decide-once"), 200, 7, replayed=True) == approved
    # Uppercase path identifiers name the same finding and extension.
    upper = f"{case.plan}/findings/{case.finding.upper()}/extensions/{pending['pending_id'].upper()}/decision"
    replay = post(case.client, upper, APPROVE, REVIEWER, version=6, key="decide-once")
    assert extension_of(replay, 200, 7, replayed=True) == approved
    assert snapshot(case.runtime.store) == committed
    for call in (lambda: case.request(21, key="extend-once"),
                 lambda: case.decide(pending["pending_id"], key="decide-once", decision="reject")):
        refused(case, call, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT")


def test_service_rules_reach_the_caller(case):
    refused(case, lambda: case.request(10), 422, "AUDIT_EXTENSION_DUE_DATE_INVALID")
    refused(case, lambda: case.decide(uuid4(), version=5), 404, "AUDIT_EXTENSION_NOT_FOUND")
    extension = case.pending()
    refused(case, lambda: case.request(30, version=6), 409, "AUDIT_EXTENSION_PENDING")
    extension_of(case.decide(extension), 200, 7)
    refused(case, lambda: case.decide(extension, version=7), 409, "AUDIT_EXTENSION_DECIDED")
    remediation = f"{case.plan}/findings/{case.finding}/remediation"
    assert post(case.client, remediation, {"summary": "合成改善", "evidence_text": "已補"}, OWNER, version=7).status_code == 200
    refused(case, lambda: case.request(30, version=8), 409, "AUDIT_FINDING_STATE_CONFLICT")


def test_unavailable_without_a_provider():
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test", synthetic_providers=False), authenticator=ExtendedSyntheticAuth(),
    )
    path = f"/plans/{uuid4()}/findings/{uuid4()}/extensions"
    with TestClient(create_app(runtime)) as client:
        denied(post(client, path, TEXT, OWNER, version=1), 503, "AUDIT_PROVIDER_UNAVAILABLE")
        denied(post(client, f"{path}/{uuid4()}/decision", APPROVE, REVIEWER, version=1), 503, "AUDIT_PROVIDER_UNAVAILABLE")
        denied(post(client, path, TEXT, "member-a", version=1), 403, "AUTHORIZATION_DENIED")


def test_postgres_http_extension(cluster, capsys):
    root, db = cluster
    with recovery.platform(root, Source()) as client:
        saved = recovery.write_plan(client)
        finding = saved["findings"][0]
        path = f"/plans/{saved['id']}/findings/{finding['id']}/extensions"
        body = {**TEXT, "requested_due_on": "2099-03-01"}

        def rows():
            return [db.execute(f"SELECT to_jsonb(t) FROM {table} t ORDER BY to_jsonb(t)::text").fetchall() for table in (
                "internal_audit.plan", "internal_audit.record", "core.object_asset", "core.idempotency_record",
                "core.outbox")]

        def denials():
            return db.execute("""SELECT action,redacted_changes FROM core.audit_event
                                 WHERE outcome='denied' ORDER BY created_at""").fetchall()

        def unauthorized(target, value, actor, version, status, code, action):
            before, logged = rows(), denials()
            denied(post(client, target, value, actor, version=version), status, code)
            assert rows() == before and denials() == [*logged, (action, {code: "changed"})]

        # An audit entry references core.actor. A caller missing there cannot be
        # recorded, so the refusal itself fails closed and writes nothing.
        before = rows(), denials()
        for actor in (OTHER_OWNER, "outside-tenant"):
            denied(post(client, path, body, actor, version=7), 503, "AUDIT_PERSISTENCE_UNAVAILABLE")
        assert (rows(), denials()) == before
        for tenant, actor in ((SYNTHETIC_TENANT_ID, PERSONAS_BY_KEY[OTHER_OWNER].id), (UUID(int=93), UUID(int=92))):
            db.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                          VALUES (%s,%s,'synthetic-refused','human','synthetic')""", (tenant, actor))
        unauthorized(path, body, OTHER_OWNER, 7, 404, "AUDIT_FINDING_NOT_FOUND", REQUEST)
        unauthorized(path, body, "outside-tenant", 7, 404, "AUDIT_PLAN_NOT_FOUND", REQUEST)
        unauthorized(path, body, REVIEWER, 7, 403, "AUTHORIZATION_DENIED", REQUEST)
        before = rows()
        denied(post(client, path, body, OWNER, version=7, key="rollback-commit"), 503, "AUDIT_PERSISTENCE_UNAVAILABLE")
        denied(post(client, path, body, OWNER, version=6), 412, "STALE_AGGREGATE_VERSION")
        assert rows() == before
        pending = extension_of(post(client, path, body, OWNER, version=7, key="extend-once"), 201, 8)
        committed = rows()
        replay = post(client, path, body, OWNER, version=7, key="extend-once")
        assert extension_of(replay, 201, 8, replayed=True) == pending and rows() == committed
        decision = f"{path}/{pending['pending_id']}/decision"
        unauthorized(decision, APPROVE, OWNER, 8, 403, "AUTHORIZATION_DENIED", DECIDE)
        unauthorized(decision, APPROVE, LEAD, 8, 403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED", DECIDE)
        approved = extension_of(post(client, decision, APPROVE, REVIEWER, version=8), 200, 9)
        assert (approved["due_on"], approved["effective_due_on"]) == ("2099-01-01", "2099-03-01")
    # A new composition reads the same history back from PostgreSQL.
    with recovery.platform(root, Source()) as client:
        assert recovery.success(get(client, path, OWNER)) == approved
        published = recovery.success(get(client, f"/plans/{saved['id']}"))
        assert audit_schema("AuditPlanDetail").is_valid(published)
        assert published["findings"][0]["id"] == finding["id"]
        assert published["findings"][0]["due_on"] == "2099-01-01"
        assert published["findings"][0]["effective_due_on"] == "2099-03-01"
        assert published["findings"][0]["extensions"] == approved["extensions"]
    with capsys.disabled():
        print("\nAUDIT_EXTENSION_HTTP_PG completed")
