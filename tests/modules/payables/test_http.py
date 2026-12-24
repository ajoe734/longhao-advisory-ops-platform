"""UC-15-C through the platform FastAPI app. No HTTP server, bank or external traffic."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import EventCatalog, PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.payables.composition import compose_payables
from test_commands import CHECKER, MAKER, TENANT, Case, proposal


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
def case(tmp_path):
    return Case(proposal(tmp_path))


@pytest.fixture
def client(case):
    with TestClient(create_app(case.runtime)) as http:
        yield http


def test_real_router_and_historical_replay(case, client):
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
        assert read(client, case).json() == result.json()
        replies.append(result.json())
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


def test_central_registry_fails_closed_and_missing_port_stops(tmp_path):
    config = PlatformConfig(environment="test")
    case = Case(config)
    with TestClient(create_app(case.runtime)) as client:
        problem(write(client, case, 0), 500, "EVENT_CONTRACT_NOT_REGISTERED")
        problem(read(client, case), 404, "PAYABLE_NOT_FOUND")
        assert case.counts() == (0, 0, 0, 0)
        case.store.catalog = EventCatalog.load(proposal(tmp_path).event_registry_path)
        assert write(client, case, 0).headers["idempotency-replayed"] == "false"
        assert case.counts() == (1, 1, 1, 1)
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    compose_payables(runtime, source=None)
    with TestClient(create_app(runtime)) as client:
        problem(write(client, case, 0), 503, "PAYABLE_SOURCE_UNAVAILABLE")
    assert not runtime.store.outbox() and not runtime.store._receipts


def test_approval_schema_rollback_and_original_key_recovery(tmp_path):
    case = Case(proposal(tmp_path, reject_approval=True))
    with TestClient(create_app(case.runtime)) as client:
        for step in range(3):
            assert write(client, case, step).is_success
        before = case.snapshot()
        problem(write(client, case, 3), 500, "EVENT_SCHEMA_VALIDATION_FAILED")
        assert case.snapshot() == before
        assert read(client, case).json()["status"] == "submitted"
        case.store.catalog = EventCatalog.load(proposal(tmp_path).event_registry_path)
        approved = write(client, case, 3)
        assert approved.headers["idempotency-replayed"] == "false" and approved.json()["status"] == "approved"
        assert case.counts() == (1, 4, 4, 4)


def test_default_bootstrap_has_just_one_m14_and_no_payable_route():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    assert [m.status for m in runtime.module_statuses if m.module_id == "M14"] == ["loaded"]
    with TestClient(create_app(runtime)) as client:
        assert client.get(f"{ROOT}/{uuid4()}", headers={"Authorization": OPERATOR}).status_code == 404
