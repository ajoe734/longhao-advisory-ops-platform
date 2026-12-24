"""UC-21-D HTTP tests using DEV-9's real core, store, validator and synthetic ports."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from longhao_platform.app import SyntheticAuthenticator
from longhao_platform.contracts import EventCatalog, PlatformConfig
from longhao_platform.types import PlatformError
from modules.recovery.security_incident import AGGREGATE
from modules.recovery.security_incident_http import create_security_incident_router
from test_ux5_security_incident import Case, catalog  # noqa: F401  (DEV-9 fixture)


class Http:
    def __init__(self, case):
        self.case = case
        self.path = f"/api/v1/operations/security-incidents/{case.uid}"
        self.auth = SyntheticAuthenticator()
        self.auth._principals = {"owner": case.owner, "checker": case.checker, "verifier": case.verifier}
        app = FastAPI()

        @app.middleware("http")
        async def correlate(request, call_next):
            request.state.correlation_id = str(uuid4())
            response = await call_next(request)
            response.headers["X-Correlation-Id"] = request.state.correlation_id
            return response

        @app.exception_handler(PlatformError)
        async def problem(request, exc):
            return JSONResponse({"title": exc.code, "status": exc.status, "detail": exc.detail},
                                status_code=exc.status, media_type="application/problem+json")

        app.include_router(create_security_incident_router(self.auth, case.core), prefix="/api/v1")
        self.client = TestClient(app)

    @property
    def operation(self):
        return str(self.case.source.facts.notices[0].operation_id)

    def get(self, who="owner", suffix=""):
        return self.client.get(self.path + suffix, headers={"Authorization": who})

    def post(self, who, body, *, version=None, key=None, headers=None):
        if version is None:
            row = self.case.row()
            version = row.version if row else 0
        fields = {"Authorization": who, "If-Match": f'"{version}"',
                  "Idempotency-Key": key or f"incident:{uuid4()}", **(headers or {})}
        return self.client.post(self.path + "/actions", json=body,
                                headers={k: v for k, v in fields.items() if v is not None})

    def reject(self, who, body, status, code, **options):
        row, audits, events = self.case.snapshot()
        reply = self.post(who, body, **options)
        assert reply.status_code == status, reply.text
        assert reply.json()["title"] == code
        after, actual, outbox = self.case.snapshot()
        assert after == row and outbox == events
        if status == 403:
            assert actual[:-1] == audits and actual[-1].outcome == "denied"
        else:
            assert actual == audits
        return reply

    def read(self, who="owner", suffix=""):
        before = self.case.read_snapshot()
        reply = self.get(who, suffix)
        assert self.case.read_snapshot() == before
        assert reply.status_code == 200, reply.text
        assert reply.headers["cache-control"] == "no-store"
        value = reply.json()
        if "version" in value:
            assert reply.headers["etag"] == f'"{value["version"]}"'
        return value

    def act(self, action, who="owner", **fields):
        version = self.read(who)["version"]
        supplied = str(uuid4())
        reply = self.post(who, {"action": action, **fields}, version=version,
                          headers={"X-Correlation-Id": supplied})
        assert reply.status_code == 200, reply.text
        assert reply.json() == {"incident_id": str(self.case.uid), "action": action, "version": version + 1}
        assert reply.headers["etag"] == f'"{version + 1}"'
        assert reply.headers["idempotency-replayed"] == "false"
        assert reply.headers["x-correlation-id"] != supplied
        row, audits, events = self.case.snapshot()
        audit, event = audits[-1], events[-1]
        assert row.version == event.aggregate_version == event.sequence_no == version + 1
        assert audit.actor_id == self.auth._principals[who].actor_id and audit.outcome == "success"
        assert audit.tenant_id == event.tenant_id == self.case.tenant
        assert audit.resource_id == event.aggregate_id == self.case.uid
        assert audit.correlation_id == event.correlation_id == UUID(reply.headers["x-correlation-id"])
        assert audit.redacted_changes == {action: "changed"} and event.payload == {"action": action}
        return reply

    def controls(self):
        self.act("assess", digest=self.read(suffix="/investigation")["digest"])
        for action, outcome in (("contain", "contained"), ("preserve", "preserved")):
            self.case.stage(action, outcome)
            self.act(action)


@pytest.fixture
def http(catalog):  # noqa: F811
    test = Http(Case(catalog))
    yield test
    assert test.case.source.external_calls == []


def test_authentication_precedes_input_and_all_reads(http):
    before = http.case.snapshot()
    for suffix in ("", "/investigation", f"/notices/{http.operation}"):
        assert http.client.get(http.path + suffix).status_code == 401
    assert http.client.post(http.path + "/actions", content=b"{").status_code == 401
    http.reject("unknown", {"action": "contain"}, 401, "AUTHENTICATION_REQUIRED")
    http.reject("owner", {"action": "contain"}, 400, "UNTRUSTED_TENANT_HEADER",
                headers={"X-Tenant-Id": str(uuid4())})
    assert http.case.snapshot() == before


def test_foreign_tenant_cannot_use_same_case_and_actor(http):
    case = http.case
    case.controls()
    outsider = replace(case.owner, tenant_id=uuid4())
    http.auth._principals["foreign"] = outsider
    http.reject("foreign", {"action": "verify"}, 403, "INCIDENT_ACCESS_DENIED")
    case.grant(outsider, "view", "investigation", "notice", "verify")
    for suffix in ("", "/investigation", f"/notices/{http.operation}"):
        reply = http.get("foreign", suffix)
        assert reply.status_code == 404 and reply.json()["title"] == "INCIDENT_NOT_FOUND"
    http.reject("foreign", {"action": "verify"}, 404, "INCIDENT_NOT_FOUND")
    assert case.store.aggregate(outsider.tenant_id, AGGREGATE, case.uid) is None


def test_workbench_get_projects_current_grants_without_prefetch(http):
    case = http.case
    case.approve()
    case.prove("verify", "passed")
    view = http.read()
    actions = ["assess", "contain", "investigation", "lookup", "preserve", "verify"]
    assert view == {
        "version": 5, "impact": "known", "contained": True, "preserved": True, "approval": "approved",
        "deadline": "specified", "repair": "passed", "notification": "unknown", "complete": False,
        "allowed_actions": actions,
    }
    case.source.grants.clear()
    case.grant(case.owner, "view")
    assert http.read() == {**view, "allowed_actions": []}
    assert case.source.lookups == []


def test_permission_errors_never_grant_or_expose_details(http, monkeypatch):
    case = http.case
    case.approve()
    source = case.source
    case.grant(case.owner, "notice")
    allowed = source.allowed
    notice, = source.facts.notices

    def faulty(actor, uid, action):
        if action == "investigation":
            raise PlatformError(403, "restricted", str(source.facts.investigation_id))
        if action == "notice":
            raise TimeoutError(notice.content_sha256)
        if action in ("lookup", "verify"):
            return 1 if action == "lookup" else "true"
        return allowed(actor, uid, action)

    before = case.read_snapshot()
    monkeypatch.setattr(source, "allowed", faulty)
    general = http.get()
    assert general.status_code == 200
    assert general.json()["allowed_actions"] == ["assess", "contain", "preserve"]
    for suffix in ("/investigation", f"/notices/{http.operation}"):
        denied = http.get(suffix=suffix)
        assert denied.status_code == 403 and denied.json()["title"] == "INCIDENT_ACCESS_DENIED"
        for secret in (str(source.facts.investigation_id), notice.content_sha256, source.facts.digest):
            assert secret not in general.text + denied.text
    assert case.read_snapshot() == before


def test_view_authority_failure_denies_entire_projection(http, monkeypatch):
    case = http.case
    before = case.read_snapshot()
    checks = []

    def unavailable(actor, uid, action):
        checks.append(action)
        raise RuntimeError(case.source.facts.digest)

    monkeypatch.setattr(case.source, "allowed", unavailable)
    reply = http.get()
    assert reply.status_code == 403
    assert checks == ["view"]
    assert reply.json() == {"title": "INCIDENT_ACCESS_DENIED", "status": 403, "detail": ""}
    assert case.read_snapshot() == before


@pytest.mark.parametrize("revoked", ["view", "investigation", "lookup"])
def test_revoke_while_projecting_permissions(http, monkeypatch, revoked):
    case = http.case
    allowed = case.source.allowed
    initial = http.read()
    before = case.read_snapshot()

    def revoke(actor, uid, action):
        result = allowed(actor, uid, action)
        if action == "lookup":
            case.source.grants.discard((actor, uid, revoked))
        return result

    monkeypatch.setattr(case.source, "allowed", revoke)
    if revoked == "view":
        reply = http.get()
        assert reply.status_code == 403 and reply.json()["title"] == "INCIDENT_ACCESS_DENIED"
        assert "allowed_actions" not in reply.json()
    else:
        initial["allowed_actions"].remove(revoked)
        assert http.read() == initial
    assert case.read_snapshot() == before


@pytest.mark.parametrize("probe", [1, 2])
@pytest.mark.parametrize("change", ["material", "version"])
def test_change_during_permission_check(http, monkeypatch, probe, change):
    case = http.case
    allowed = case.source.allowed
    checks = 0
    expected = case.read_snapshot()

    def advance(actor, uid, action):
        nonlocal checks, expected
        if action == "lookup":
            checks += 1
            if checks == probe:
                if change == "version":
                    case.act("assess")  # Interleave one real successful command.
                    expected = case.read_snapshot()
                else:
                    case.source.facts = replace(case.source.facts, revision=2)
        return allowed(actor, uid, action)

    monkeypatch.setattr(case.source, "allowed", advance)
    reply = http.get()
    assert checks >= probe
    assert reply.status_code == 412
    assert reply.json()["title"] == ("STALE_AGGREGATE_VERSION" if change == "version" else "INCIDENT_MATERIAL_CHANGED")
    assert "allowed_actions" not in reply.json() and "etag" not in reply.headers
    assert case.read_snapshot() == expected


@pytest.mark.parametrize("permission", ["view", "investigation", "notice", "lookup"])
def test_revocation_during_aggregate_recheck(http, monkeypatch, permission):
    case = http.case
    case.approve()
    case.grant(case.owner, "notice")
    suffix = {"investigation": "/investigation", "notice": f"/notices/{http.operation}"}.get(permission, "")
    initial = http.read(suffix=suffix)
    before = case.read_snapshot()
    aggregate = case.store.aggregate
    reads = 0

    def revoke_on_recheck(*args):
        nonlocal reads
        row = aggregate(*args)
        reads += 1
        if reads == 2:
            case.source.grants.remove((case.owner, case.uid, permission))
        return row

    monkeypatch.setattr(case.store, "aggregate", revoke_on_recheck)
    if permission == "lookup":
        initial["allowed_actions"].remove("lookup")
        assert http.read() == initial
    else:
        reply = http.get(suffix=suffix)
        assert reply.status_code == 403
        assert reply.json() == {"title": "INCIDENT_ACCESS_DENIED", "status": 403, "detail": ""}
        assert "etag" not in reply.headers
    assert case.read_snapshot() == before


def test_version_change_during_final_view_authorization(http, monkeypatch):
    case = http.case
    allowed = case.source.allowed
    checks = 0
    final = expected = None

    def advance(actor, uid, action):
        nonlocal checks, expected
        if action == "view":
            checks += 1
            if checks == final:
                case.act("assess")
                expected = case.read_snapshot()
        return allowed(actor, uid, action)

    monkeypatch.setattr(case.source, "allowed", advance)
    # Locate the last view check with an identical GET, without fixing a call count.
    assert http.read()["version"] == 0
    final, checks = checks, 0
    reply = http.get()
    assert expected is not None and checks == final
    assert reply.status_code == 412 and reply.json()["title"] == "STALE_AGGREGATE_VERSION"
    assert "allowed_actions" not in reply.json() and "etag" not in reply.headers
    assert case.read_snapshot() == expected


def test_investigation_not_disclosed_to_viewer_or_notice_reader(http):
    case = http.case
    case.approve()
    notice = f"/notices/{http.operation}"
    before = case.snapshot()
    general = http.get("checker")
    assert general.status_code == 200
    assert set(general.json()) == {"version", "impact", "contained", "preserved", "approval",
                                  "deadline", "repair", "notification", "complete", "allowed_actions"}
    assert general.json()["allowed_actions"] == ["approve"]
    denied = http.get("checker", "/investigation")
    assert denied.status_code == http.get("checker", notice).status_code == 403
    case.grant(case.checker, "notice")
    assert http.read("checker") == {**general.json(), "allowed_actions": ["approve", "notice"]}
    package = http.get("checker", notice)
    facts = case.source.facts
    assert package.json() == {"content_sha256": facts.notices[0].content_sha256}
    assert http.get("checker", "/investigation").status_code == 403
    for secret in (facts.digest, str(facts.investigation_id), str(facts.notices[0].audience_id),
                   facts.groups[0], facts.data_classes[0], str(case.approval.evidence_id)):
        assert secret not in general.text + denied.text + package.text
    assert http.get("owner", "/investigation").json() == case.core.investigation(case.owner, case.uid)
    assert http.get("owner", notice).status_code == 403
    assert case.snapshot() == before and case.source.lookups == []


@pytest.mark.parametrize("header", ["If-Match", "Idempotency-Key"])
def test_missing_precondition(http, header):
    http.reject("owner", {"action": "assess", "digest": http.case.source.facts.digest},
                428, "INCIDENT_PRECONDITION_REQUIRED", headers={header: None})


def test_cannot_self_report_approval_or_replace_the_approver(http):
    case = http.case
    case.controls()
    body = {"action": "approve", "digest": case.source.facts.digest}
    http.reject("checker", {**body, "approved": True}, 422, "INCIDENT_INPUT_INVALID")
    http.reject("checker", body, 409, "INCIDENT_EVIDENCE_INVALID")
    case.grant(case.owner, "approve")
    case.stage("approve", "approved", actor_id=case.owner.actor_id)
    http.reject("owner", body, 403, "INCIDENT_INDEPENDENT_APPROVAL_REQUIRED")


def test_http_journey_preserves_unknown_impact_and_separates_repair_from_delivery(http):
    case = http.case
    source = case.source
    source.facts = replace(source.facts, unresolved=("groups",))
    case.grant(case.checker, "investigation", "notice")
    assert http.read()["version"] == 0
    http.controls()
    early = http.read("checker", "/investigation")
    assert early["material"]["groups"] and early["material"]["unresolved"] == ["groups"]
    assert early["impact"] == "unknown" and early["contained"] and early["preserved"]
    assert early["deadline"] == "pending_approval" and not early["complete"]
    http.reject("checker", {"action": "approve", "digest": early["digest"]}, 409, "INCIDENT_IMPACT_UNKNOWN")
    operation = early["material"]["notices"][0]["operation_id"]
    notice = f"/notices/{operation}"
    assert http.get("checker", notice).status_code == 409
    http.reject("owner", {"action": "lookup", "operation_id": operation}, 409, "INCIDENT_APPROVAL_REQUIRED")
    assert source.lookups == []

    source.facts = replace(source.facts, revision=2, unresolved=())
    http.controls()
    target = http.read("checker", "/investigation")
    assert target["impact"] == "known" and target["digest"] != early["digest"]
    assert target["revisions"][0] == early["revisions"][0]
    case.approval = case.stage("approve", "approved")
    http.act("approve", "checker", digest=target["digest"])
    assert http.read("checker", notice) == {"content_sha256": source.facts.notices[0].content_sha256}
    assert http.read()["deadline"] == "specified"
    for outcome in ("failed", "passed"):
        case.stage("verify", outcome)
        http.act("verify", "verifier")
        view = http.read()
        assert view["repair"] == outcome and view["notification"] == "unknown" and not view["complete"]

    for outcome in ("unknown", "sent", "delivered"):
        if outcome != "unknown":
            case.receipt(outcome)
        http.act("lookup", operation_id=operation)
        view = http.read()
        assert view["repair"] == "passed" and view["notification"] == outcome
        assert view["complete"] is (outcome == "delivered")
    detail = http.read(suffix="/investigation")
    history = detail["revisions"][-1]["history"]
    assert [item["outcome"] for item in history[-5:]] == ["failed", "passed", "unknown", "sent", "delivered"]
    assert [item["operation_id"] for item in history[-3:]] == [operation] * 3
    assert source.lookups == [(case.tenant, case.uid, UUID(operation))] * 3
    assert detail["version"] == len(case.store.audits()) == len(case.store.outbox()) == 12


def test_absent_contract_rolls_back_state_history_audit_outbox_and_key(http, catalog):
    case = http.case
    official = EventCatalog.load(PlatformConfig(environment="test").event_registry_path)
    for action, body in (("assess", {"digest": case.source.facts.digest}), ("contain", {})):
        if action == "contain":
            case.stage(action, "contained")
        key = f"retry:{uuid4()}"
        case.store.catalog = official
        http.reject("owner", {"action": action, **body}, 500, "EVENT_CONTRACT_NOT_REGISTERED", key=key)
        case.store.catalog = catalog
        reply = http.post("owner", {"action": action, **body}, key=key)
        assert reply.status_code == 200 and reply.headers["idempotency-replayed"] == "false"
        assert reply.json()["version"] == len(case.store.audits()) == len(case.store.outbox())
    assert [item["action"] for item in case.history()] == ["assess", "contain"]
    assert http.read()["version"] == 2


@pytest.mark.parametrize("fields", [
    {}, {"action": None}, {"action": ["contain"]}, {"action": "send"}, {"action": "resend"},
    {"action": "disable_account"}, {"action": "restore"}, {"action": "close"}, {"action": "view"},
    {"action": "approve"}, {"action": "assess", "digest": None}, {"action": "approve", "digest": 123},
    {"action": "assess", "digest": "A" * 64}, {"action": "lookup"}, {"action": "lookup", "operation_id": None},
    {"action": "lookup", "operation_id": "bogus"}, {"action": "lookup", "operation_id": str(uuid4()), "digest": None},
    {"action": "contain", "digest": None}, {"action": "preserve", "operation_id": None},
    {"action": "verify", "outcome": "passed"}, {"action": "contain", "role": "admin"},
    {"action": "contain", "roles": []}, {"action": "contain", "tenant_id": str(uuid4())},
    {"action": "contain", "actor_id": str(uuid4())}, {"action": "contain", "verified": True},
    {"action": "contain", "expected_version": 0}, {"action": "contain", "extra": None},
    {"action": "lookup", "operation_id": str(uuid4()), "receipt": {"outcome": "delivered"}},
])
def test_only_exact_action_fields_are_accepted(http, fields):
    http.reject("owner", fields, 422, "INCIDENT_INPUT_INVALID")
    assert http.case.source.lookups == []


@pytest.mark.parametrize("body", [
    b'{', b'\xff', b'null', b'[]', b'{"action":"send","action":"contain"}',
    b'{"action":"contain"}' + b' ' * 1024,
])
def test_json_is_bounded_unambiguous_and_never_echoed(http, body):
    http.case.act("assess")
    http.case.stage("contain", "contained")
    before = http.case.snapshot()
    headers = {"Authorization": "owner", "If-Match": '"1"', "Idempotency-Key": "json-test"}
    reply = http.client.post(http.path + "/actions", content=body, headers=headers)
    assert reply.status_code == 422 and reply.json()["title"] == "INCIDENT_INPUT_INVALID"
    assert "send" not in reply.text and "contain" not in reply.text
    assert http.case.snapshot() == before


@pytest.mark.parametrize("header", [
    {"If-Match": "0"}, {"If-Match": 'W/"0"'}, {"If-Match": '"01"'}, {"If-Match": '"-1"'},
    {"If-Match": '"1234567890123456789"'}, {"If-Match": "*"}, {"Idempotency-Key": "x" * 129},
    {"Idempotency-Key": "short"}, {"Idempotency-Key": "bad key!"},
])
def test_invalid_preconditions(http, header):
    http.reject("owner", {"action": "assess", "digest": http.case.source.facts.digest},
                422, "INCIDENT_PRECONDITION_INVALID", headers=header)


def test_duplicate_credentials_and_preconditions_do_not_choose_a_value(http):
    headers = [("Authorization", "owner"), ("If-Match", '"0"'), ("Idempotency-Key", "incident:original")]
    before = http.case.snapshot()
    for duplicate, status in [(("Authorization", "checker"), 401), (("If-Match", '"1"'), 422),
                              (("Idempotency-Key", "incident:other"), 422)]:
        reply = http.client.post(http.path + "/actions", headers=[*headers, duplicate],
                                 json={"action": "assess", "digest": http.case.source.facts.digest})
        assert reply.status_code == status
    assert http.case.snapshot() == before


def test_invalid_identifiers_and_case_scope(http):
    bad_id = "/api/v1/operations/security-incidents/not-a-uuid"
    headers = {"Authorization": "owner"}
    before = http.case.snapshot()
    assert http.client.get(bad_id).status_code == 401
    assert http.client.get(bad_id, headers=headers).status_code == 422
    assert http.client.post(bad_id + "/actions", headers=headers).status_code == 422
    assert http.get(suffix="/notices/bad").status_code == 422
    http.path = f"/api/v1/operations/security-incidents/{uuid4()}"
    assert http.get().status_code == http.get(suffix="/investigation").status_code == 403
    assert http.case.snapshot() == before
    http.reject("owner", {"action": "assess", "digest": http.case.source.facts.digest},
                403, "INCIDENT_ACCESS_DENIED")
    assert http.case.store.audits()[-1].resource_id != http.case.uid


@pytest.mark.parametrize("changes", [
    {"enabled": False}, {"actor_type": "service"}, {"roles": frozenset()},
])
def test_grant_and_role_headers_cannot_override_principal_checks(http, changes):
    actor = replace(http.case.owner, **changes)
    http.auth._principals["restricted"] = actor
    http.case.grant(actor, "view", "assess")
    assert http.get("restricted").status_code == 403
    http.reject("restricted", {"action": "assess", "digest": http.case.source.facts.digest},
                403, "INCIDENT_ACCESS_DENIED", headers={"X-Roles": "compliance_reviewer"})
    http.reject("checker", {"action": "assess", "digest": http.case.source.facts.digest},
                403, "INCIDENT_ACCESS_DENIED", headers={"X-Actor-Id": str(http.case.owner.actor_id)})


def test_original_timeout_replay_and_revocation(http):
    case = http.case
    case.approve()
    source = case.source
    operation = UUID(http.operation)
    body = {"action": "lookup", "operation_id": str(operation)}
    request = {"key": "original:lost-response", "version": 4}
    source.receipts[operation] = TimeoutError()
    first = http.post("owner", body, **request)
    assert first.status_code == 200 and first.headers["idempotency-replayed"] == "false"
    assert first.json() == {"action": "lookup", "version": 5, "incident_id": str(case.uid)}
    assert http.read()["notification"] == "unknown"
    case.receipt("delivered")
    http.act("lookup", operation_id=str(operation))
    before = case.snapshot()
    retry = http.post("owner", body, **request)
    assert retry.json() == first.json() and retry.headers["idempotency-replayed"] == "true"
    assert retry.headers["etag"] == first.headers["etag"] == '"5"'
    assert http.read()["notification"] == "delivered" and http.read()["version"] == 6
    assert case.snapshot() == before
    http.reject("owner", {**body, "operation_id": str(uuid4())}, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT", **request)
    http.reject("owner", body, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT", key=request["key"], version=6)
    http.reject("owner", body, 412, "STALE_AGGREGATE_VERSION", version=4)
    case.grant(case.owner, "notice")
    assert http.get(suffix=f"/notices/{operation}").status_code == 200
    source.grants.clear()
    for suffix in ("", "/investigation", f"/notices/{operation}"):
        assert http.get(suffix=suffix).status_code == 403
    http.reject("owner", body, 403, "INCIDENT_ACCESS_DENIED", **request)
    http.reject("owner", body, 403, "INCIDENT_ACCESS_DENIED")
    assert source.lookups == [(case.tenant, case.uid, operation)] * 2


def test_projected_action_cannot_authorize_a_command_or_its_replay(http):
    case = http.case
    case.approve()
    view = http.read()
    assert "lookup" in view["allowed_actions"]
    body = {"action": "lookup", "operation_id": http.operation}
    request = {"key": "lookup:original", "version": view["version"]}
    grant = (case.owner, case.uid, "lookup")
    case.source.grants.remove(grant)
    assert "lookup" not in http.read()["allowed_actions"]
    http.reject("owner", {**body, "allowed_actions": view["allowed_actions"]}, 422, "INCIDENT_INPUT_INVALID", **request)
    http.reject("owner", body, 403, "INCIDENT_ACCESS_DENIED", **request)
    assert case.source.lookups == []

    case.source.grants.add(grant)
    first = http.post("owner", body, **request)
    assert first.status_code == 200 and first.headers["idempotency-replayed"] == "false"
    assert first.headers["etag"] == '"5"'
    case.source.grants.remove(grant)
    http.reject("owner", body, 403, "INCIDENT_ACCESS_DENIED", **request)
    case.source.grants.add(grant)
    before = case.read_snapshot()
    retry = http.post("owner", body, **request)
    assert retry.json() == first.json() and retry.headers["idempotency-replayed"] == "true"
    http.reject("owner", body, 412, "STALE_AGGREGATE_VERSION", version=view["version"])
    http.reject("owner", {"action": "verify"}, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT", **request)
    assert case.read_snapshot() == before
    assert case.source.lookups == [(case.tenant, case.uid, UUID(http.operation))]


def test_only_approved_original_is_read_and_receipt_must_match(http):
    case = http.case
    case.approve()
    case.grant(case.checker, "notice")
    wrong = str(uuid4())
    response = http.get("checker", f"/notices/{wrong}")
    assert response.status_code == 409 and response.json()["title"] == "INCIDENT_OPERATION_MISMATCH"
    http.reject("owner", {"action": "lookup", "operation_id": wrong}, 409, "INCIDENT_OPERATION_MISMATCH")
    assert case.source.lookups == []
    case.receipt(operation_id=UUID(wrong))
    http.reject("owner", {"action": "lookup", "operation_id": http.operation}, 409, "INCIDENT_RECEIPT_INVALID")
    assert case.source.lookups == [(case.tenant, case.uid, UUID(http.operation))]
    assert http.read()["notification"] == "unknown"


@pytest.mark.parametrize("drift", ["material", "withdrawn"])
def test_current_material_and_approval_required_after_success(http, drift):
    case = http.case
    source = case.source
    case.approve()
    case.grant(case.checker, "notice")
    case.stage("verify", "passed")
    http.act("verify", "verifier")
    case.receipt()
    operation = http.operation
    http.act("lookup", operation_id=operation)
    assert http.read()["complete"]
    assert http.get("checker", f"/notices/{operation}").status_code == 200
    before = case.snapshot()
    if drift == "material":
        previous = source.facts.digest
        source.facts = replace(source.facts, revision=2, policy_version="demo-2")
        http.reject("owner", {"action": "assess", "digest": previous}, 412, "INCIDENT_MATERIAL_CHANGED")
        status, code = 412, "INCIDENT_MATERIAL_CHANGED"
    else:
        del source.proofs["approve", 3]
        status, code = 409, "INCIDENT_APPROVAL_REQUIRED"
    current = http.read()
    assert current["approval"] == "stale" and not current["complete"]
    assert current["version"] == 6 and current["notification"] == "pending_approval"
    assert http.get("checker", f"/notices/{operation}").status_code == 409
    http.reject("owner", {"action": "lookup", "operation_id": operation}, status, code)
    http.reject("owner", {"action": "verify"}, status, code)
    assert case.snapshot() == before
    assert source.lookups == [(case.tenant, case.uid, UUID(operation))]


def test_revocation_during_receipt_read_only_records_denial(http, monkeypatch):
    case = http.case
    case.approve()
    case.receipt()
    source = case.source
    lookup = source.lookup

    def revoke(tenant, uid, operation):
        source.grants.remove((case.owner, uid, "lookup"))
        return lookup(tenant, uid, operation)

    monkeypatch.setattr(source, "lookup", revoke)
    http.reject("owner", {"action": "lookup", "operation_id": http.operation}, 403, "INCIDENT_ACCESS_DENIED")
    assert source.lookups == [(case.tenant, case.uid, UUID(http.operation))]
    assert http.read()["notification"] == "unknown"


@pytest.mark.parametrize("same_key", [True, False])
def test_racing_http_requests_commit_once(http, same_key):
    case = http.case
    case.approve()
    case.receipt()
    body = {"action": "lookup", "operation_id": http.operation}
    start = Barrier(2)

    def submit(key):
        start.wait(timeout=10)
        return http.post("owner", body, version=4, key=key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, ["race:first", "race:first" if same_key else "race:other"]))
    if same_key:
        assert {result.status_code for result in results} == {200}
        assert {result.headers["idempotency-replayed"] for result in results} == {"true", "false"}
        assert results[0].json() == results[1].json()
    else:
        winner, stale = sorted(results, key=lambda r: r.status_code)
        assert winner.status_code == 200 and stale.status_code == 412
        assert stale.json()["title"] == "STALE_AGGREGATE_VERSION"
    assert case.row().version == len(case.history()) == len(case.store.audits()) == len(case.store.outbox()) == 5
    assert case.source.lookups == [(case.tenant, case.uid, UUID(http.operation))]


def test_notice_and_lookup_follow_the_selected_original_only(http):
    case = http.case
    source = case.source
    first, = source.facts.notices
    second = replace(first, operation_id=uuid4(), audience_id=uuid4(), content_sha256="c" * 64)
    source.facts = replace(source.facts, notices=(first, second))
    case.approve()
    source.grants.remove((case.checker, case.uid, "view"))
    case.grant(case.checker, "notice")
    assert http.get("checker").status_code == http.get("checker", "/investigation").status_code == 403
    assert http.read("checker", f"/notices/{second.operation_id}") == {"content_sha256": second.content_sha256}
    assert source.lookups == []
    case.receipt(index=1)
    http.act("lookup", operation_id=str(second.operation_id))
    assert source.lookups == [(case.tenant, case.uid, second.operation_id)]
    assert http.read()["notification"] == "partial"
    assert case.history()[-1]["operation_id"] == str(second.operation_id)


def test_receipt_is_bound_to_tenant_and_actor_even_for_identical_input(http):
    case = http.case
    body = {"action": "assess", "digest": case.source.facts.digest}
    request = {"key": "same-request", "version": 0}
    assert http.post("owner", body, **request).status_code == 200
    peer = replace(case.owner, actor_id=uuid4())
    other = replace(case.owner, tenant_id=uuid4())
    http.auth._principals.update(peer=peer, other=other)
    case.grant(peer, "assess")
    case.grant(other, "assess")
    http.reject("peer", body, 412, "STALE_AGGREGATE_VERSION", **request)
    http.reject("other", body, 404, "INCIDENT_NOT_FOUND", **request)
    case.source.facts = replace(case.source.facts, tenant_id=other.tenant_id)
    http.reject("other", body, 412, "INCIDENT_MATERIAL_CHANGED", **request)
    result = http.post("other", {**body, "digest": case.source.facts.digest}, **request)
    assert result.status_code == 200 and result.headers["idempotency-replayed"] == "false"
    for tenant in (case.tenant, other.tenant_id):
        assert case.store.aggregate(tenant, AGGREGATE, case.uid).version == 1
        assert len(case.store.audits(tenant)) == len(case.store.outbox(tenant)) == 1
