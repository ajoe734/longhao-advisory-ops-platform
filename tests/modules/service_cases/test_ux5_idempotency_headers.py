"""UC-14 command headers through the in-process M13 HTTP adapter."""
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from starlette.datastructures import Headers

from modules.service_cases.http import M13Controller, create_fastapi_router
from tests.modules.service_cases.conftest import case_body
from tests.modules.service_cases.test_ux5_json_request_contract import assert_problem


CASES = "/api/v1/service-cases"
KEY = "header-key-A"
OTHER = "header-key-B"


def client_for(m13, principal):
    app = FastAPI()
    app.include_router(create_fastapi_router(m13["service"], lambda request: principal), prefix="/api/v1")
    return TestClient(app, headers={"X-Correlation-Id": str(uuid4())})


def assert_bad_key(response):
    assert response.status_code == 422
    problem = assert_problem(response, 422, "validation_failed")
    assert [error["field"] for error in problem["field_errors"]] == ["Idempotency-Key"]
    assert KEY not in response.text and OTHER not in response.text


def assert_unchanged(m13, before):
    after = m13["repository"].snapshot()
    assert after.idempotency == before.idempotency
    assert after.response_receipts == before.response_receipts
    assert after.audit_events == before.audit_events
    assert after.outbox == before.outbox
    assert after == before


@pytest.mark.parametrize("keys", [
    (KEY, KEY), (KEY, OTHER), (OTHER, KEY), (KEY, ""), ("", KEY), (KEY, OTHER, KEY),
    (), ("",), ("x" * 7,), ("x" * 129,), ("bad key name",), (f"{KEY},{OTHER}",),
])
def test_create_requires_exactly_one_valid_key(m13, agent, keys):
    before = m13["repository"].snapshot()
    headers = [("Idempotency-Key", key) for key in keys]
    with client_for(m13, agent) as client:
        response = client.post(CASES, json=case_body(), headers=headers)
    assert response.request.headers.get_list("idempotency-key") == list(keys)
    assert_bad_key(response)
    assert_unchanged(m13, before)


@pytest.mark.parametrize("headers", [
    {"Idempotency-Key": KEY, "IDEMPOTENCY-KEY": OTHER},
    Headers(raw=[(b"idempotency-key", KEY.encode()), (b"Idempotency-Key", OTHER.encode())]),
])
def test_controller_counts_case_variants_before_normalizing(m13, agent, headers):
    before = m13["repository"].snapshot()
    result = M13Controller(m13["service"]).handle(
        "create_service_case", agent, body=case_body(), headers=headers,
    )
    assert result.status == 422 and result.body["code"] == "validation_failed"
    assert result.body["field_errors"][0]["field"] == "Idempotency-Key"
    assert_unchanged(m13, before)


@pytest.mark.parametrize("first,second", [(KEY, KEY), (KEY, OTHER), (OTHER, KEY)])
def test_duplicate_cannot_create_or_replay_an_existing_receipt(m13, agent, first, second):
    with client_for(m13, agent) as client:
        created = client.post(CASES, json=case_body(), headers={"Idempotency-Key": KEY})
        assert created.status_code == 201 and created.headers["Idempotency-Replayed"] == "false"
        before = m13["repository"].snapshot()
        assert len(before.cases) == len(before.idempotency) == len(before.audit_events) == len(before.outbox) == 1
        headers = [("idempotency-key", first), ("IdEmPoTeNcY-KeY", second)]
        for body in (case_body(), case_body(subject="changed")):
            assert_bad_key(client.post(CASES, json=body, headers=headers))
            assert_unchanged(m13, before)
        replay = client.post(CASES, json=case_body(), headers={"IDEMPOTENCY-KEY": KEY})
        assert replay.status_code == 201 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == created.json() and replay.headers["ETag"] == created.headers["ETag"] == '"1"'
        assert_unchanged(m13, before)
