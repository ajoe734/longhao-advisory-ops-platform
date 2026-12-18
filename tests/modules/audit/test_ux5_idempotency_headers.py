"""Idempotency field lines through the mounted UC-20 HTTP commands."""
from copy import deepcopy
from dataclasses import dataclass, replace
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from modules.audit import http
from modules.audit.service import APPROVE, CREATE, PLAN
from qa.test_ux_v4_audit import (
    LEAD, OWNER, PREFIX, REVIEWER, auth, checked, denied, identity, plan_body, platform, post, schemas, source_event,
)

HEADER = "Idempotency-Key"
MIXED = "iDeMpOtEnCy-kEy"
KEY = "Ab._:1-2"
OTHER = "x" * 128


@dataclass(frozen=True)
class Operation:
    path: str
    body: dict
    actor: str | None
    versions: tuple[str, ...] = ()


@pytest.fixture
def create(platform):
    client, _ = platform
    return Operation("/plans", plan_body(client, source_event(client)), LEAD)


@pytest.fixture
def approval(platform, schemas, create):
    client, _ = platform
    plan = checked(post(client, create.path, create.body), 201, schemas, "AuditPlanDetail")
    return Operation(f"/plans/{plan['id']}/approval", {"note": "核定合成查核範圍"}, REVIEWER, ('"1"',))


@pytest.fixture(params=["create", "approval"])
def operation(request):
    return request.getfixturevalue(request.param)


def send(client, operation, *fields):
    headers = list(auth(operation.actor).items()) if operation.actor else []
    headers.extend(("If-Match", value) for value in operation.versions)
    response = client.post(PREFIX + operation.path, headers=[*headers, *fields], json=operation.body)
    # TestClient normalizes field names for ASGI. Check the original lines on the client request.
    sent = [(name.decode(), value.decode()) for name, value in response.request.headers.raw
            if name.lower() == b"idempotency-key"]
    assert sent == list(fields)
    return response


def snapshot(store):
    return deepcopy(store._aggregates), store.outbox(), store.audits(), deepcopy(store._receipts)


def reject(platform, operation, *fields, status=428, code="IDEMPOTENCY_KEY_REQUIRED"):
    client, runtime = platform
    before = snapshot(runtime.store)
    response = send(client, operation, *fields)
    after = snapshot(runtime.store)
    deltas = tuple(len(new) - len(old) for old, new in zip(before, after))
    assert (response.status_code, deltas) == (status, (0, 0, 0, 0))
    assert after == before
    denied(response, status, code)
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["Cache-Control"] == "no-store"
    assert "ETag" not in response.headers and "Idempotency-Replayed" not in response.headers
    assert KEY not in response.text and OTHER not in response.text


@pytest.mark.parametrize("second", [(HEADER, KEY), (HEADER, OTHER), (MIXED, KEY), (MIXED, OTHER)],
                         ids=["same", "different", "mixed-same", "mixed-different"])
def test_duplicates_stop_before_plan_id_and_dispatch(platform, operation, second):
    _, runtime = platform
    with patch.object(http, "uuid5", wraps=http.uuid5) as derive, \
            patch.object(runtime.commands, "execute", wraps=runtime.commands.execute) as execute:
        reject(platform, operation, (HEADER, KEY), second)
        derive.assert_not_called()
        execute.assert_not_called()


def test_missing_and_invalid_single_keys(platform, operation):
    reject(platform, operation)
    for value in ("", KEY[:7], OTHER + "x", " " + KEY, KEY + " ", KEY + "/", KEY + "," + KEY, KEY + ", " + OTHER):
        reject(platform, operation, (HEADER, value))


def test_only_a_single_key_can_replay(platform, operation, schemas):
    client, runtime = platform
    creating = operation.path == "/plans"
    key, other = (KEY, OTHER) if creating else (OTHER, KEY)
    name, action, status, version = (CREATE, "create", 201, 1) if creating else (APPROVE, "approve", 200, 2)
    actor = UUID(identity(client, operation.actor))
    before, events, audits, receipts = snapshot(runtime.store)
    first = send(client, operation, (MIXED, key))
    plan = checked(first, status, schemas, "AuditPlanDetail")
    assert first.headers["Idempotency-Replayed"] == "false"
    assert plan["version"] == version and plan["state"] == ("draft" if creating else "fieldwork")
    committed = snapshot(runtime.store)
    records, outbox, logged, saved = committed
    assert len(records) == len(before) + int(creating)
    plan_id = UUID(plan["id"])
    record = records[SYNTHETIC_TENANT_ID, PLAN, plan_id]
    assert record.version == version and record.state["state"] == plan["state"]
    event, = outbox[len(events):]
    assert event.event_type == "audit.plan_changed" and event.payload["action"] == action
    assert event.aggregate_id == plan_id and event.aggregate_version == version
    audit, = logged[len(audits):]
    assert audit.outcome == "success" and audit.resource_id == plan_id and audit.actor_id == actor
    assert audit.correlation_id == event.correlation_id == UUID(first.headers["X-Correlation-Id"])
    receipt_key, = saved.keys() - receipts.keys()
    assert receipt_key == (SYNTHETIC_TENANT_ID, actor, f"m14.{name}", key)
    assert saved[receipt_key].result.response == plan
    assert saved[receipt_key].result.event_ids == (event.event_id,)

    with patch.object(runtime.commands, "execute", wraps=runtime.commands.execute) as execute:
        for left, right in ((key, key), (key, other), (other, key), (key, ""), ("", key)):
            reject(platform, operation, (HEADER, left), (MIXED, right))
        execute.assert_not_called()

    field = "title" if creating else "note"
    changed = replace(operation, body={**operation.body, field: "不同合成內容"})
    reject(platform, changed, (HEADER, key), status=409, code="IDEMPOTENCY_PAYLOAD_CONFLICT")
    replay = send(client, operation, (HEADER, key))
    assert checked(replay, status, schemas, "AuditPlanDetail") == plan
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert snapshot(runtime.store) == committed


def test_authentication_and_role_precede_duplicates(platform, operation):
    for actor, status, code in (
        (None, 401, "AUTHENTICATION_REQUIRED"),
        ("member-a", 403, "AUTHORIZATION_DENIED"),
        ("audit-service", 403, "AUDIT_STAFF_REQUIRED"),
    ):
        reject(platform, replace(operation, actor=actor), (HEADER, KEY), (MIXED, OTHER), status=status, code=code)


def test_visibility_and_if_match_precede_duplicates(platform, approval):
    duplicate = ((HEADER, KEY), (MIXED, KEY))
    for actor in ("outside-tenant", "dual-auditor"):
        hidden = replace(approval, actor=actor, versions=())
        reject(platform, hidden, *duplicate, status=404, code="AUDIT_PLAN_NOT_FOUND")
    path = approval.path.removesuffix("/approval") + f"/findings/{uuid4()}/remediation"
    missing = Operation(path, {"summary": "合成措施", "evidence_text": "合成證據"}, OWNER)
    reject(platform, missing, *duplicate, status=404, code="AUDIT_FINDING_NOT_FOUND")
    reject(platform, replace(approval, versions=()), *duplicate, code="AUDIT_IF_MATCH_REQUIRED")
    for versions in (('"1"', '"1"'), ('W/"1"',), ('"1", "2"',)):
        reject(platform, replace(approval, versions=versions), *duplicate, status=422, code="AUDIT_ETAG_INVALID")
    stale = replace(approval, versions=('"2"',))
    reject(platform, stale, (HEADER, KEY), status=412, code="STALE_AGGREGATE_VERSION")
