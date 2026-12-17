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
