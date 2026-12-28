"""UC-15-C through the platform FastAPI app. No HTTP server, bank or external traffic."""
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.payables.composition import compose_payables
from modules.payables.domain import AGGREGATE, APPROVE, CREATE, EVENT, SUBMIT, VERIFY
from test_commands import CHECKER, MAKER, TENANT, Case, corrupt_event


ROOT = "/api/v1/finance/payables"
OPERATOR = PERSONAS_BY_KEY["finance-operator"].authorization
REVIEWER = PERSONAS_BY_KEY["finance-checker"].authorization
STEPS = ("", "/verification", "/submission", "/approval")


def headers(token, version, key):
    return {"Authorization": token, "If-Match": f'"{version}"', "Idempotency-Key": key}


def write(client, case, step, *, token=None, version=None, key=None, body=None):
    auth = token or (REVIEWER if step == 3 else OPERATOR)
    path = ROOT if not step else f"{ROOT}/{case.uid}{STEPS[step]}"
    data = (case.claim, case.proof, {}, {})[step] if body is None else body
    return client.post(path, json=data, headers=headers(auth, step if version is None else version,
                                                      key or f"original-{step}"))


def read(client, case, token=REVIEWER):
    return client.get(f"{ROOT}/{case.uid}", headers={"Authorization": token})


def problem(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["code"] == code
    assert response.json()["correlation_id"] == response.headers["x-correlation-id"]
    assert response.headers["content-type"] == "application/problem+json"
    assert "etag" not in response.headers and "idempotency-replayed" not in response.headers


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")


@pytest.fixture
def case():
    return Case(PlatformConfig(environment="test"))


@pytest.fixture
def client(case):
    with TestClient(create_app(case.runtime)) as http:
        yield http


@pytest.fixture(scope="module")
def spec():
    return yaml.safe_load((Path(__file__).resolve().parents[3] / "api/openapi.yaml").read_text())


def check_wire(spec, reply, uid, operation_id):
    request = reply.request
    path = request.url.path.removeprefix("/api/v1").replace(str(uid), "{payable_id}")
    operation = spec["paths"][path][request.method.lower()]
    assert operation["operationId"] == operation_id

    def validate(schema, value):
        validator = Draft202012Validator({**schema, "components": spec["components"]}, format_checker=FormatChecker())
        validator.validate(value)

    for parameter in operation["parameters"]:
        if "$ref" in parameter:
            header = spec["components"]["parameters"][parameter["$ref"].split("/")[-1]]
            if header["required"]:
                validate(header["schema"], request.headers[header["name"]])
    if request.method == "POST":
        validate(operation["requestBody"]["content"]["application/json"]["schema"], json.loads(request.content))
    response = operation["responses"][str(reply.status_code)]
    validate(response["content"]["application/json"]["schema"], reply.json())
    for name, header in response["headers"].items():
        value = reply.headers[name]
        validate(header["schema"], json.loads(value) if name == "Idempotency-Replayed" else value)


def test_real_router_and_historical_replay(case, client, spec):
    replies = []
    for step, status in enumerate(("draft", "verified", "submitted", "approved")):
        result = write(client, case, step)
        assert result.status_code == (200 if step else 201), result.text
        assert result.headers["etag"] == f'"{step+1}"'
        assert result.headers["idempotency-replayed"] == "false"
        assert UUID(result.headers["x-correlation-id"]) == case.store.outbox()[-1].correlation_id
        assert result.json()["status"] == status and result.json()["version"] == step+1
        assert result.json()["payment_status"] == "not_initiated"
        assert UUID(result.json()["payable_id"]) == case.uid
        version = step + 1
        actor = CHECKER if step == 3 else MAKER
        command = (CREATE, VERIFY, SUBMIT, APPROVE)[step]
        check_wire(spec, result, case.uid, command.removeprefix("m14."))
        data = result.json()
        assert data["simulation_only"] is True
        assert case.counts() == (1, version, version, version)
        row = case.store.aggregate(TENANT, AGGREGATE, case.uid)
        derived = {"cost_status": "pending", "payment_batch_id": None, "similar_payable_ids": []}
        assert row.version == version
        assert data == {**row.state, **derived, "payable_id": str(case.uid), "version": version}
        key = f"original-{step}"
        receipt = case.store._receipts[TENANT, actor.actor_id, command, key].result
        audit, event = case.store.audits()[-1], case.store.outbox()[-1]
        assert receipt.aggregate_id == case.uid and receipt.version == version and not receipt.replayed
        assert {**receipt.response, **derived} == data and receipt.event_ids == (event.event_id,)
        assert (audit.tenant_id, audit.actor_id, audit.action) == (TENANT, actor.actor_id, command)
        assert (audit.resource_type, audit.resource_id, audit.correlation_id) == (AGGREGATE, case.uid, event.correlation_id)
        assert (audit.outcome, audit.classification) == ("success", "financial")
        assert (event.tenant_id, event.aggregate_type, event.aggregate_id) == (TENANT, AGGREGATE, case.uid)
        assert (event.aggregate_version, event.sequence_no, event.idempotency_key) == (version, version, key + ":1")
        assert (event.producer, event.event_type, event.schema_version, event.classification) == (
            "M14", EVENT, "1.0.0", "internal")
        assert event.payload == {"status": status, "voucher_version": 7, "acceptance_version": 2 if step else None,
                                 "simulation_only": True}
        before = case.snapshot()
        current = read(client, case)
        check_wire(spec, current, case.uid, "get_payable")
        assert current.json() == data and current.headers["etag"] == result.headers["etag"]
        assert case.snapshot() == before
        replies.append(data)
    assert case.counts() == (1, 4, 4, 4)
    before = case.snapshot()
    case.source.offline = True
    for step, original in enumerate(replies):
        replay = write(client, case, step)
        assert replay.json() == original and replay.headers["idempotency-replayed"] == "true"
        assert replay.headers["etag"] == f'"{step+1}"'
    problem(write(client, case, 0, body={**case.claim, "purpose": "不同用途"}), 409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    problem(write(client, case, 3, version=4, key="another-approval"), 409, "PAYABLE_STATE_CONFLICT")
    current = read(client, case, OPERATOR)
    assert current.json() == replies[-1] and current.headers["cache-control"] == "no-store"
    assert current.headers["etag"] == '"4"' and len(case.source.calls) == 4
    assert case.snapshot() == before


def test_missing_evidence_recovery_and_no_implicit_policy(case, client):
    source = case.source
    voucher, acceptance, policy = source.voucher, source.acceptance, source.policy
    source.voucher = None
    problem(write(client, case, 0), 404, "PAYABLE_VOUCHER_NOT_FOUND")
    assert case.counts() == (0, 0, 0, 0)
    source.voucher = voucher
    assert write(client, case, 0).status_code == 201
    source.acceptance = None
    problem(write(client, case, 1), 404, "PAYABLE_ACCEPTANCE_NOT_FOUND")
    problem(write(client, case, 2, version=1), 409, "PAYABLE_STATE_CONFLICT")
    source.acceptance = acceptance.model_copy(update={"accepted": False})
    problem(write(client, case, 1), 409, "PAYABLE_NOT_ACCEPTED")
    assert read(client, case).json()["status"] == "draft"
    source.acceptance = acceptance
    assert write(client, case, 1).status_code == 200
    original = case.snapshot()
    source.voucher = None
    problem(write(client, case, 2), 404, "PAYABLE_VOUCHER_NOT_FOUND")
    source.voucher = voucher
    source.acceptance = acceptance.model_copy(update={"accepted": False})
    problem(write(client, case, 2), 409, "PAYABLE_NOT_ACCEPTED")
    source.acceptance = acceptance
    source.offline = True
    failure = write(client, case, 2)
    problem(failure, 503, "PAYABLE_SOURCE_UNAVAILABLE")
    assert failure.json()["retryable"] is True
    source.offline = False
    source.policy = None
    problem(write(client, case, 2), 409, "PAYABLE_POLICY_REQUIRED")
    assert case.snapshot() == original
    source.policy = policy
    assert write(client, case, 2).json()["status"] == "submitted"
    source.policy = None
    problem(write(client, case, 3), 409, "PAYABLE_POLICY_REQUIRED")
    source.policy = policy
    source.acceptance = acceptance.model_copy(update={"version": 3})
    problem(write(client, case, 3), 412, "PAYABLE_ACCEPTANCE_CHANGED")
    assert case.counts() == (1, 3, 3, 3)
    new_proof = {**case.proof, "acceptance_version": 3}
    verified = write(client, case, 1, version=3, body=new_proof, key="verify-again")
    assert verified.json()["previous_reviews"][-1]["acceptance"]["version"] == 2
    assert write(client, case, 2, version=4, key="submit-again").status_code == 200
    result = write(client, case, 3, version=5).json()
    assert result["acceptance"]["version"] == 3 and result["payment_status"] == "not_initiated"
    assert case.counts() == (1, 6, 6, 6)


def test_current_identity_before_receipt_and_tenant_isolation(case, client, monkeypatch):
    principals = case.runtime.base_authenticator._principals
    for step in range(3):
        assert write(client, case, step).is_success
    problem(write(client, case, 3, token=OPERATOR), 403, "PAYABLE_ACCESS_DENIED")
    monkeypatch.setitem(principals, OPERATOR, replace(MAKER, roles=MAKER.roles | CHECKER.roles))
    problem(write(client, case, 3, token=OPERATOR), 403, "PAYABLE_SELF_APPROVAL")
    monkeypatch.setitem(principals, OPERATOR, replace(MAKER, actor_id=uuid4()))
    problem(write(client, case, 1), 403, "PAYABLE_MAKER_REQUIRED")
    assert write(client, case, 3).status_code == 200
    for changes in ({"enabled": False}, {"actor_type": "service"}, {"roles": frozenset({"platform_admin"})}):
        monkeypatch.setitem(principals, REVIEWER, replace(CHECKER, **changes))
        problem(read(client, case), 403, "PAYABLE_ACCESS_DENIED")
        problem(write(client, case, 3), 403, "PAYABLE_ACCESS_DENIED")
    other = uuid4()
    monkeypatch.setitem(principals, REVIEWER, replace(CHECKER, tenant_id=other))
    problem(read(client, case), 404, "PAYABLE_NOT_FOUND")
    problem(write(client, case, 3), 404, "PAYABLE_NOT_FOUND")
    monkeypatch.setitem(principals, OPERATOR, replace(MAKER, tenant_id=other))
    problem(write(client, case, 0), 404, "PAYABLE_VOUCHER_NOT_FOUND")
    assert case.source.calls[-1][0] == other and not case.store.outbox(other)
    assert len(case.store.outbox(TENANT)) == len(case.store._receipts) == 4


def test_spoofing_headers_and_write_shape(case, client):
    valid = headers(OPERATOR, 0, "original-0")
    problem(client.post(ROOT, json=case.claim), 401, "AUTHENTICATION_REQUIRED")
    problem(client.post(ROOT, json=case.claim, headers={**valid, "X-Tenant-Id": str(TENANT)}),
            400, "UNTRUSTED_TENANT_HEADER")
    problem(client.post(ROOT, json=case.claim, headers=[*valid.items(), ("authorization", REVIEWER)]),
            401, "AUTHENTICATION_REQUIRED")
    for name in ("If-Match", "Idempotency-Key"):
        partial = {k: v for k, v in valid.items() if k != name}
        problem(client.post(ROOT, json=case.claim, headers=partial), 428, "PAYABLE_PRECONDITION_REQUIRED")
        problem(client.post(ROOT, json=case.claim, headers=[*valid.items(), (name, valid[name])]),
                422, "PAYABLE_PRECONDITION_INVALID")
    for tag in ('W/"0"', '*', '0', '"00"'):
        problem(client.post(ROOT, json=case.claim, headers={**valid, "If-Match": tag}),
                422, "PAYABLE_PRECONDITION_INVALID")
    problem(write(client, case, 0, version=1), 422, "PAYABLE_CREATE_INVALID")
    for change in ({"voucher_version": True}, {"voucher_version": "7"}, {"purpose": " "},
                   {"tenant_id": str(TENANT)}, {"actor_id": str(CHECKER.actor_id)}, {"amount": "1.00"},
                   {"accepted": True}, {"payment_status": "paid"}, {"policy": {"approved": True}}):
        problem(write(client, case, 0, body={**case.claim, **change}), 422, "PAYABLE_INPUT_INVALID")
    for bad in (b'[]', b'{"purpose":"A","purpose":"B"}', b'{' + b' ' * 4096 + b'}'):
        problem(client.post(ROOT, content=bad, headers={**valid, "Content-Type": "application/json"}),
                422, "PAYABLE_INPUT_INVALID")
    assert case.counts() == (0, 0, 0, 0) and not case.source.calls
    assert write(client, case, 0).status_code == 201
    problem(write(client, case, 1, body={**case.proof, "accepted": True}), 422, "PAYABLE_INPUT_INVALID")
    assert write(client, case, 1).status_code == 200
    problem(write(client, case, 2, version=1), 412, "STALE_AGGREGATE_VERSION")
    assert write(client, case, 2).status_code == 200
    problem(write(client, case, 3, body={"paid": True}), 422, "PAYABLE_INPUT_INVALID")
    assert case.counts() == (1, 3, 3, 3)


@pytest.mark.parametrize("step,same_key", [(0, True), (0, False), (3, False)])
def test_http_competition(case, client, step, same_key):
    for prior in range(step):
        assert write(client, case, prior).is_success
    barrier = Barrier(2)

    def attempt(index):
        with TestClient(client.app) as other:
            barrier.wait(timeout=5)
            return write(other, case, step, key=f"competing-{0 if same_key else index}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(attempt, (1, 2)))
    if same_key:
        assert all(reply.status_code == 201 for reply in replies)
        assert replies[0].json() == replies[1].json()
        assert sorted(reply.headers["idempotency-replayed"] for reply in replies) == ["false", "true"]
    else:
        success, conflict = sorted(replies, key=lambda r: r.status_code)
        assert success.status_code == (200 if step else 201)
        if step:
            problem(conflict, 412, "STALE_AGGREGATE_VERSION")
        else:
            problem(conflict, 409, "PAYABLE_DUPLICATE_VOUCHER")
            assert conflict.json()["detail"] == str(case.uid)
    assert case.counts() == (1, step+1, step+1, step+1)
    assert read(client, case).json()["version"] == step+1


@pytest.mark.parametrize("step", range(4))
def test_missing_contract_rolls_back_and_releases_key(case, client, step, monkeypatch):
    for prior in range(step):
        assert write(client, case, prior).is_success
    before = case.snapshot()
    with monkeypatch.context() as fault:
        fault.delitem(case.store.catalog._definitions, EVENT)
        problem(write(client, case, step), 500, "EVENT_CONTRACT_NOT_REGISTERED")
    assert case.snapshot() == before
    if not step:
        problem(read(client, case), 404, "PAYABLE_NOT_FOUND")
    retry = write(client, case, step)
    assert retry.is_success and retry.headers["idempotency-replayed"] == "false"
    assert case.counts() == (1, step+1, step+1, step+1)


def test_missing_port_stops(case):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    compose_payables(runtime, source=None)
    with TestClient(create_app(runtime)) as client:
        problem(write(client, case, 0), 503, "PAYABLE_SOURCE_UNAVAILABLE")
    assert not runtime.store.outbox() and not runtime.store._receipts


def test_approval_schema_rollback_and_original_key_recovery(case, client, monkeypatch):
    for step in range(3):
        assert write(client, case, step).is_success
    before = case.snapshot()
    with monkeypatch.context() as fault:
        fault.setattr("modules.payables.service.PendingEvent", corrupt_event)
        problem(write(client, case, 3), 500, "EVENT_SCHEMA_VALIDATION_FAILED")
    assert case.snapshot() == before
    assert read(client, case).json()["status"] == "submitted"
    approved = write(client, case, 3)
    assert approved.headers["idempotency-replayed"] == "false" and approved.json()["status"] == "approved"
    assert case.counts() == (1, 4, 4, 4)


def test_default_bootstrap_mounts_payables_once_inside_m14():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    assert [m.status for m in runtime.module_statuses if m.module_id == "M14"] == ["loaded"]
    app = create_app(runtime)
    assert set(app.openapi()["paths"][f"{ROOT}/{{payable_id}}"]) == {"get"}
    with TestClient(app) as client:
        problem(client.get(f"{ROOT}/{uuid4()}", headers={"Authorization": OPERATOR}), 404, "PAYABLE_NOT_FOUND")
