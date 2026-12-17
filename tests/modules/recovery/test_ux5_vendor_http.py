"""UC-21-F via TestClient, with the DEV-8 core, synthetic ports and test catalog."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import EventCatalog, PlatformConfig
from longhao_platform.http import create_app
from modules.recovery.vendor import AGGREGATE, COMMAND, EVENT
from modules.recovery.vendor_http import create_vendor_router
from test_ux5_vendor_governance import Case, catalog  # noqa: F401


TARGET = {"revision": 1, "digest": "a" * 64}
BEGIN = {"action": "begin_exit"}
CHECK = {"action": "check_exit"}


def problem(reply, status, code):
    assert reply.status_code == status, reply.text
    assert reply.headers["cache-control"] == "no-store"
    assert reply.headers["content-type"] == "application/problem+json"
    assert "etag" not in reply.headers and "idempotency-replayed" not in reply.headers
    body = reply.json()
    assert body["status"] == status and body["code"] == code
    assert body["correlation_id"] == reply.headers["x-correlation-id"]
    assert set(body) == {"type", "title", "code", "status", "detail", "correlation_id", "retryable"}
    if status in (401, 403, 404):
        assert body["detail"] == ""


class Http:
    def __init__(self, case):
        self.case = case
        self.path = f"/api/v1/operations/vendor-engagements/{case.uid}"
        self.auth = SyntheticAuthenticator()
        self.auth._principals = {"owner": case.owner, "checker": case.checker}
        # Use platform correlation and problem handling without a synthetic world or its workers.
        runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=self.auth,
                                            discover_modules=False)
        app = create_app(runtime)
        app.include_router(create_vendor_router(runtime.authenticator, case.core), prefix="/api/v1")
        self.client = TestClient(app)

    def snapshot(self):
        # The reference store exposes no public receipt reader. Inspect only after requests finish.
        store = self.case.store
        return deepcopy(store._aggregates), deepcopy(store._receipts), store.outbox(), store.audits()

    def read(self, target=None, *, who="owner", error=None):
        before = self.snapshot()
        path = self.path if target is None else self.path + "/eligible"
        reply = self.client.get(path, params=target, headers={"Authorization": who})
        assert self.snapshot() == before
        if error:
            problem(reply, *error)
            return
        assert reply.status_code == 200, reply.text
        assert reply.headers["cache-control"] == "no-store"
        value = reply.json()
        if target is None:
            assert reply.headers["etag"] == f'"{value["version"]}"'
            return value
        assert set(value) == {"eligible"} and "etag" not in reply.headers
        return value["eligible"]

    def post(self, body, *, who="owner", version=None, key=None, headers=None):
        if version is None:
            row = self.case.record()
            version = row.version if row else 0
        fields = {"Authorization": who, "If-Match": f'"{version}"', "Content-Type": "application/json",
                  "Idempotency-Key": key or f"vendor:{uuid4()}", **(headers or {})}
        data = {"content": body} if isinstance(body, bytes) else {"json": body}
        return self.client.post(self.path + "/actions", **data,
                                headers={k: v for k, v in fields.items() if v is not None})

    def reject(self, body, status, code, **options):
        before = self.snapshot()
        reply = self.post(body, **options)
        problem(reply, status, code)
        after = self.snapshot()
        assert before[:3] == after[:3]
        if status == 403:
            assert before[3] == after[3][:-1]
            audit = after[3][-1]
            actor = self.auth._principals[reply.request.headers["authorization"]]
            assert audit.actor_id == actor.actor_id and audit.tenant_id == actor.tenant_id
            assert audit.resource_id == self.case.uid and audit.action == COMMAND
            assert audit.outcome == "denied" and audit.redacted_changes == {code: "changed"}
            assert audit.correlation_id == UUID(reply.headers["x-correlation-id"])
        else:
            assert before[3] == after[3]

    def committed(self, reply, action, status):
        case = self.case
        actor = self.auth._principals[reply.request.headers["authorization"]]
        key = reply.request.headers["idempotency-key"]
        version = int(reply.request.headers["if-match"][1:-1]) + 1
        summary = {"action": action, "status": status}
        assert reply.status_code == 200, reply.text
        assert reply.json() == {"engagement_id": str(case.uid), "version": version, **summary}
        assert reply.headers["etag"] == f'"{version}"'
        assert reply.headers["cache-control"] == "no-store"
        assert reply.headers["idempotency-replayed"] == "false"
        row = case.record()
        _, receipts, events, audits = self.snapshot()
        assert row.version == len(row.state["history"]) == len(receipts) == len(events) == version
        assert sum(a.outcome == "success" for a in audits) == version
        audit, event = audits[-1], events[-1]
        receipt = receipts[case.tenant, actor.actor_id, COMMAND, key].result
        assert receipt.aggregate_id == event.aggregate_id == audit.resource_id == case.uid
        assert receipt.version == event.aggregate_version == event.sequence_no == version
        assert not receipt.replayed and receipt.event_ids == (event.event_id,)
        assert receipt.response == event.payload == summary and row.state["status"] == status
        assert event.event_type == EVENT and event.idempotency_key == f"{key}:1"
        assert event.aggregate_type == audit.resource_type == AGGREGATE
        assert event.tenant_id == audit.tenant_id == actor.tenant_id == case.tenant
        assert audit.actor_id == actor.actor_id and audit.action == COMMAND and audit.outcome == "success"
        assert audit.redacted_changes == {action: "changed", "status": "changed"}
        last = row.state["history"][-1]
        assert last["actor_id"] == str(actor.actor_id) and last["version"] == version
        assert UUID(last["correlation_id"]) == event.correlation_id == audit.correlation_id == UUID(
            reply.headers["x-correlation-id"])
        assert last["correlation_id"] != reply.request.headers.get("x-correlation-id")

    def act(self, body, status, *, who="owner", key=None):
        reply = self.post(body, who=who, key=key, headers={"X-Correlation-Id": str(uuid4())})
        self.committed(reply, body["action"], status)
        return reply

    def replay(self, original):
        before = self.snapshot()
        lookups = self.case.provider.lookups.copy()
        reply = self.client.send(original.request)
        assert reply.status_code == 200 and reply.json() == original.json()
        assert reply.headers["etag"] == original.headers["etag"]
        assert reply.headers["idempotency-replayed"] == "true" and reply.headers["cache-control"] == "no-store"
        assert reply.headers["x-correlation-id"] != original.headers["x-correlation-id"]
        assert self.snapshot() == before and self.case.provider.lookups == lookups

    def submit(self, status="review", **options):
        return self.act({"action": "submit", "scope_digest": self.read()["scope_digest"]}, status, **options)

    def approve(self):
        self.submit()
        target = self.read()["target"]
        assert self.read(target) is False
        self.act({"action": "approve", **target}, "approved", who="checker")
        assert self.read(target) is True
        return target


@pytest.fixture
def http(catalog):  # noqa: F811
    api = Http(Case(catalog))
    with api.client:
        yield api
    assert not api.case.provider.external_actions


def test_vendor_entry_points(http):
    initial = http.read()
    assert initial["status"] == "new" and initial["version"] == 0
    assert initial["scope"] == http.case.provider.source.material()
    assert http.read(TARGET) is False
    http.submit()


def test_terms_and_independent_approval_then_drift_and_renewal(http):
    case = http.case
    case.provider.evaluate(incident=None)
    http.submit("pending")
    first = http.read()
    assert first["missing"] == ["incident"] and http.read(first["target"]) is False
    http.reject({"action": "approve", **first["target"]}, 409, "VENDOR_TERMS_INSUFFICIENT", who="checker")
    case.provider.evaluate()
    http.reject({"action": "approve", **first["target"]}, 412, "VENDOR_REVIEW_REQUIRED", who="checker")
    http.submit()
    second = http.read()["target"]
    approval = {"action": "approve", **second}
    assessor = replace(case.checker, actor_id=case.provider.terms.assessor_id)
    http.auth._principals["assessor"] = assessor
    for who in ("owner", "assessor"):
        case.grant(http.auth._principals[who], "approve")
        http.reject(approval, 403, "VENDOR_INDEPENDENT_APPROVAL_REQUIRED", who=who)
    approved = http.act(approval, "approved", who="checker")
    assert http.read(second) is True
    case.provider.source = replace(case.provider.source, version=2, cost="2500.00", access_scope=("demo_export",))
    case.provider.evaluate()
    drift = http.read()
    assert drift["status"] == "review_required" and drift["target"] is None
    http.replay(approved)
    assert http.read(second) is False
    http.submit()
    third = http.read()["target"]
    http.reject(approval, 409, "VENDOR_TARGET_MISMATCH", who="checker")
    http.act({"action": "approve", **third}, "approved", who="checker")
    assert http.read(third) is True and http.read(second) is False
    assert http.read({**third, "digest": "0" * 64}) is False
    revisions = case.record().state["revisions"]
    assert revisions[0]["assessment"] == first["assessment"]
    assert [r["target"] for r in revisions] == [first["target"], second, third]
    assert revisions[1]["approval"]["actor_id"] == str(case.checker.actor_id)
    http.act(BEGIN, "exiting")
    obligations = http.read()["remaining"]
    assert [o["digest"] for o in obligations] == [second["digest"]] * 2 + [third["digest"]] * 2
    assert len({o["operation_id"] for o in obligations}) == 4


def test_exit_checks_only_original_unresolved_operations_until_proved(http):
    case = http.case
    target = http.approve()
    http.reject(CHECK, 409, "VENDOR_EXIT_NOT_PENDING")
    begin = http.act(BEGIN, "exiting")
    assert http.read(target) is False
    data, account = http.read()["remaining"]
    ops = [UUID(i["operation_id"]) for i in (data, account)]
    http.replay(begin)
    http.reject(BEGIN, 409, "VENDOR_EXIT_LOCKED")
    http.reject({**CHECK, "operation_id": str(ops[0])}, 422, "VENDOR_INPUT_INVALID")
    assert case.provider.lookups == []
    case.provider.receipts[ops[1]] = TimeoutError()
    unknown = http.act(CHECK, "exiting")
    assert [i["observations"][-1]["outcome"] for i in http.read()["remaining"]] == ["unknown", "unknown"]
    http.replay(unknown)
    case.observe(data, "returned")
    case.observe(account, "payment_stopped")
    http.act(CHECK, "exiting")
    pending, = http.read()["remaining"]
    assert pending["operation_id"] == str(ops[1]) and pending["evidence_id"] is None
    case.observe(account, "revoked", evidence_id=None)
    http.reject(CHECK, 409, "VENDOR_EVIDENCE_INVALID")
    assert http.read()["status"] == "exiting"
    case.observe(account, "revoked")
    done = http.act(CHECK, "exited")
    http.replay(unknown)
    http.replay(done)
    http.reject(CHECK, 409, "VENDOR_EXIT_LOCKED")
    result = http.read()
    assert result["status"] == "exited" and result["remaining"] == [] and http.read(target) is False
    assert [i["operation_id"] for i in result["obligations"]] == list(map(str, ops))
    assert [i["evidence_id"] for i in result["obligations"]] == [
        str(case.provider.receipts[op].evidence_id) for op in ops]
    assert [[o["outcome"] for o in i["observations"]] for i in result["obligations"]] == [
        ["unknown", "returned"], ["unknown", "payment_stopped", "revoked"]]
    assert case.provider.lookups == [(case.tenant, case.uid, op) for op in ops * 2 + [ops[1]] * 2]


def test_authentication_before_parsing_and_no_client_tenant(http):
    before = http.snapshot()
    for path in (http.path, http.path + "/eligible"):
        problem(http.client.get(path), 401, "AUTHENTICATION_REQUIRED")
        problem(http.client.get(path, headers=[("Authorization", "owner"), ("authorization", "checker")]),
                401, "AUTHENTICATION_REQUIRED")
    problem(http.client.post(http.path + "/actions", content=b"{"), 401, "AUTHENTICATION_REQUIRED")
    http.reject(CHECK, 401, "AUTHENTICATION_REQUIRED", who="unknown")
    http.reject(CHECK, 400, "UNTRUSTED_TENANT_HEADER", headers={"X-Tenant-Id": str(uuid4())})
    assert http.snapshot() == before


@pytest.mark.parametrize("change", [None, {"roles": frozenset()}, {"enabled": False}, {"actor_type": "service"}])
def test_native_grant_and_active_human_required(http, change):
    case = http.case
    if change is None:
        case.core.access = None
    else:
        actor = replace(case.owner, **change)
        http.auth._principals["owner"] = actor
        case.grant(actor, "view", "eligible", "submit")
    for target in (None, TARGET):
        http.read(target, error=(403, "VENDOR_ACCESS_DENIED"))
    http.reject({"action": "submit", "scope_digest": case.provider.source.digest}, 403, "VENDOR_ACCESS_DENIED")


def test_read_grants_are_independent_and_scoped_to_case(http):
    case = http.case
    target = http.approve()
    assert http.read(who="checker")["status"] == "approved"
    http.read(target, who="checker", error=(403, "VENDOR_ACCESS_DENIED"))
    case.provider.grants.remove((case.owner, case.uid, "view"))
    http.read(error=(403, "VENDOR_ACCESS_DENIED"))
    assert http.read(target) is True
    http.path = http.path.replace(str(case.uid), str(uuid4()))
    before = http.snapshot()
    http.read(target, error=(403, "VENDOR_ACCESS_DENIED"))
    assert http.snapshot() == before


def test_replay_rechecks_grant_and_tenant_even_with_same_actor_and_key(http):
    case = http.case
    key = str(uuid4())
    body = {"action": "submit", "scope_digest": case.provider.source.digest}
    original = http.act(body, "review", key=key)
    http.replay(original)
    case.provider.grants.remove((case.owner, case.uid, "submit"))
    http.reject(body, 403, "VENDOR_ACCESS_DENIED", version=0, key=key)
    assert http.read()["status"] == "review"
    outsider = replace(case.owner, tenant_id=uuid4())
    http.auth._principals["foreign"] = outsider
    http.reject(body, 403, "VENDOR_ACCESS_DENIED", who="foreign", version=0, key=key)
    case.grant(outsider, "submit", "view", "eligible")
    http.reject(body, 404, "VENDOR_NOT_FOUND", who="foreign", version=0, key=key)
    for target in (None, http.read()["target"]):
        http.read(target, who="foreign", error=(404, "VENDOR_NOT_FOUND"))
    assert case.store.aggregate(outsider.tenant_id, AGGREGATE, case.uid) is None
    case.grant(case.owner, "submit")
    http.replay(original)


def test_same_key_changed_content_or_cas_and_stale_new_key(http):
    key = "A.z_3:-9"
    original = http.submit(key=key)
    body = {"action": "submit", "scope_digest": http.case.provider.source.digest}
    for other in (BEGIN, {**body, "scope_digest": "0" * 64}):
        http.reject(other, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT", version=0, key=key)
    http.reject(body, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT", version=1, key=key)
    http.reject(body, 412, "STALE_AGGREGATE_VERSION", version=0)
    http.reject({**body, "scope_digest": "0" * 64}, 412, "VENDOR_SCOPE_CHANGED")
    http.replay(original)


@pytest.mark.parametrize("field", ["operation_id", "tenant_id", "engagement_id"])
def test_misbound_second_observation_rolls_back_first(http, field):
    case = http.case
    http.approve()
    http.act(BEGIN, "exiting")
    data, account = http.read()["remaining"]
    case.observe(data, "deleted")
    case.observe(account, "revoked", **{field: uuid4()})
    key = str(uuid4())
    http.reject(CHECK, 409, "VENDOR_RECEIPT_MISMATCH", key=key)
    assert http.read()["remaining"] == [data, account]
    case.observe(account, "revoked")
    http.act(CHECK, "exited", key=key)
    assert case.provider.lookups == [
        (case.tenant, case.uid, UUID(i["operation_id"])) for i in (data, account) * 2]


def test_revoked_during_exit_lookup_stops_before_next_and_blocks_replay(http, monkeypatch):
    case = http.case
    http.approve()
    http.act(BEGIN, "exiting")
    data, account = http.read()["remaining"]
    case.observe(data, "deleted")
    case.observe(account, "revoked")
    source = case.provider
    lookup = source.lookup
    key = str(uuid4())

    def revoke(*args):
        source.grants.remove((case.owner, case.uid, "check_exit"))
        return lookup(*args)

    with monkeypatch.context() as patch:
        patch.setattr(source, "lookup", revoke)
        http.reject(CHECK, 403, "VENDOR_ACCESS_DENIED", key=key)
    assert source.lookups == [(case.tenant, case.uid, UUID(data["operation_id"]))]
    assert http.read()["remaining"] == [data, account]
    case.grant(case.owner, "check_exit")
    http.act(CHECK, "exited", key=key)
    source.grants.remove((case.owner, case.uid, "check_exit"))
    http.reject(CHECK, 403, "VENDOR_ACCESS_DENIED", key=key, version=3)
    assert len(source.lookups) == 3


@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_exit_checks_commit_one_version(http, same_key):
    case = http.case
    http.approve()
    http.act(BEGIN, "exiting")
    items = http.read()["remaining"]
    barrier = Barrier(2)
    key = str(uuid4())

    def check(request_key):
        # Separate ASGI portals share one governance service and atomic store.
        with TestClient(http.client.app) as client:
            barrier.wait(timeout=5)
            return client.post(http.path + "/actions", json=CHECK, headers={
                "Authorization": "owner", "If-Match": '"3"', "Idempotency-Key": request_key,
            })

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(check, (key, key if same_key else str(uuid4()))))
    committed, = [r for r in replies if r.headers.get("idempotency-replayed") == "false"]
    http.committed(committed, "check_exit", "exiting")
    other, = [r for r in replies if r is not committed]
    if same_key:
        assert other.status_code == 200 and other.json() == committed.json()
        assert other.headers["idempotency-replayed"] == "true"
    else:
        problem(other, 412, "STALE_AGGREGATE_VERSION")
    assert case.provider.lookups == [(case.tenant, case.uid, UUID(i["operation_id"])) for i in items]


@pytest.mark.parametrize("initial", [True, False])
def test_unregistered_event_rolls_back_and_does_not_consume_key(http, initial):
    case = http.case
    if initial:
        body, status = {"action": "submit", "scope_digest": http.read()["scope_digest"]}, "review"
    else:
        http.approve()
        http.act(BEGIN, "exiting")
        body, status = CHECK, "exiting"
    proposal = case.store.catalog
    case.store.catalog = EventCatalog.load(PlatformConfig().event_registry_path)
    key = "x" * 128
    http.reject(body, 500, "EVENT_CONTRACT_NOT_REGISTERED", key=key)
    case.store.catalog = proposal
    http.act(body, status, key=key)


@pytest.mark.parametrize("invalid", ["not-a-uuid", "a" * 32, "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA",
                                     "{aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa}"])
def test_canonical_uuid_on_all_routes(http, invalid):
    http.path = http.path.replace(str(http.case.uid), invalid)
    for target in (None, TARGET):
        http.read(target, error=(422, "VENDOR_ID_INVALID"))
    http.reject(BEGIN, 422, "VENDOR_ID_INVALID")


@pytest.mark.parametrize("query", [
    {}, {"revision": 1}, {"digest": TARGET["digest"]}, {**TARGET, "extra": 1},
    {**TARGET, "revision": ["1", "1"]}, {**TARGET, "digest": ["0" * 64, "a" * 64]},
    *[{**TARGET, "revision": value} for value in ("0", "01", "-1", "1.0", " 1", "１", "1" * 19)],
    *[{**TARGET, "digest": value} for value in ("A" * 64, "a" * 63, "z" * 64, "a" * 64 + "\n")],
])
def test_eligible_requires_one_exact_target(http, query):
    http.read(query, error=(422, "VENDOR_INPUT_INVALID"))


@pytest.mark.parametrize("name", ["If-Match", "Idempotency-Key"])
def test_required_preconditions(http, name):
    http.reject(CHECK, 428, "VENDOR_PRECONDITION_REQUIRED", headers={name: None})


@pytest.mark.parametrize("name,value", [
    *[("If-Match", value) for value in ('0', '*', 'W/"1"', '""', '"-1"', '"01"', '"1", "2"', '"1" ',
                                        '"1234567890123456789"')],
    *[("Idempotency-Key", value) for value in ("", "short", "x" * 129, "bad key!", "a/b12345", "12345678,abcdefgh")],
])
def test_strict_preconditions(http, name, value):
    http.reject(CHECK, 422, "VENDOR_PRECONDITION_INVALID", headers={name: value})


@pytest.mark.parametrize("name", ["Authorization", "Idempotency-Key", "If-Match"])
def test_duplicate_headers_never_choose_a_value(http, name):
    headers = {"Authorization": "owner", "If-Match": '"0"', "Idempotency-Key": "vendor:1"}
    pairs = [*headers.items(), (name.lower(), headers[name])]
    before = http.snapshot()
    reply = http.client.post(http.path + "/actions", headers=pairs, json={
        "action": "submit", "scope_digest": http.case.provider.source.digest,
    })
    if name == "Authorization":
        problem(reply, 401, "AUTHENTICATION_REQUIRED")
    else:
        problem(reply, 422, "VENDOR_PRECONDITION_INVALID")
    assert http.snapshot() == before


@pytest.mark.parametrize("body", [
    b"", b"{", b"\xff", b"null", b"[]", b'["action", "submit"]', b'{"action":"check_exit"}' + b" " * 1024,
    b'{"action":"begin_exit","action":"check_exit"}', br'{"action":"check_exit","\u0061ction":"check_exit"}',
    b'{"action":"approve","revision":1,"revision":2,"digest":"' + b"a" * 64 + b'"}',
    {}, {"action": None}, {"action": ["submit"]}, {"action": "revoke"}, {"action": "submit"},
    {"action": "submit", "scope_digest": None}, {"action": "submit", "scope_digest": "F" * 64},
    {"action": "approve", "revision": 1}, {"action": "approve", "digest": "a" * 64},
    {"action": "approve", "revision": 1, "digest": "a" * 63},
    *[{"action": "approve", **TARGET, "revision": v} for v in (None, True, "1", 1.0, 0, -1, 10**18)],
    {**BEGIN, "revision": None}, {**CHECK, "operation_id": None},
])
def test_exact_command_object_no_coercion_truncation_or_duplicates(http, body):
    http.reject(body, 422, "VENDOR_INPUT_INVALID")
    assert not http.case.provider.lookups


@pytest.mark.parametrize("field", [
    "scope", "tenant_id", "actor_id", "roles", "terms", "assessment", "maker", "approval", "status",
    "eligible", "operation_id", "evidence_id", "observations", "outcome", "revoked", "correlation_id",
])
def test_client_cannot_inject_facts_into_valid_commands(http, field):
    submit = {"action": "submit", "scope_digest": http.read()["scope_digest"]}
    http.reject({**submit, field: True}, 422, "VENDOR_INPUT_INVALID")
    http.act(submit, "review")
    approval = {"action": "approve", **http.read()["target"]}
    http.reject({**approval, field: True}, 422, "VENDOR_INPUT_INVALID", who="checker")
    http.act(approval, "approved", who="checker")
    http.reject({**BEGIN, field: True}, 422, "VENDOR_INPUT_INVALID")
    http.act(BEGIN, "exiting")
    http.reject({**CHECK, field: True}, 422, "VENDOR_INPUT_INVALID")
    assert http.case.provider.lookups == []


def test_no_extra_query_parameters_or_alternative_body_format(http):
    before = http.snapshot()
    headers = {"Authorization": "owner", "If-Match": '"0"', "Idempotency-Key": str(uuid4())}
    submit = {"action": "submit", "scope_digest": http.case.provider.source.digest}
    for reply in (http.client.get(http.path + "?eligible=true", headers=headers),
                  http.client.post(http.path + "/actions?approved=true", json=submit, headers=headers)):
        problem(reply, 422, "VENDOR_INPUT_INVALID")
    http.reject(submit, 422, "VENDOR_INPUT_INVALID", headers={"Content-Type": "text/plain"})
    assert http.snapshot() == before
