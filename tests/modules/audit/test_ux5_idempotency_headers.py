"""Idempotency field lines through the mounted UC-20 HTTP commands."""
from copy import deepcopy
from dataclasses import dataclass
from unittest.mock import patch

import pytest

from modules.audit import http
from modules.audit.service import APPROVE, CREATE
from qa.test_ux_v4_audit import (
    LEAD, PREFIX, REVIEWER, auth, checked, denied, plan_body, platform, post, schemas, source_event,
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


@pytest.fixture(params=[CREATE, APPROVE])
def operation(request, platform, schemas):
    client, _ = platform
    draft = plan_body(client, source_event(client))
    if request.param == CREATE:
        return Operation("/plans", draft, LEAD)
    plan = checked(post(client, "/plans", draft), 201, schemas, "AuditPlanDetail")
    return Operation(f"/plans/{plan['id']}/approval", {"note": "核定合成查核範圍"}, REVIEWER, ('"1"',))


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
    assert response.headers["Cache-Control"] == "no-store"
    assert "ETag" not in response.headers and "Idempotency-Replayed" not in response.headers


@pytest.mark.parametrize("second", [(HEADER, KEY), (HEADER, OTHER), (MIXED, KEY), (MIXED, OTHER)],
                         ids=["same", "different", "mixed-same", "mixed-different"])
def test_duplicates_stop_before_plan_id_and_dispatch(platform, operation, second):
    _, runtime = platform
    with patch.object(http, "uuid5", wraps=http.uuid5) as derive, \
            patch.object(runtime.commands, "execute", wraps=runtime.commands.execute) as execute:
        reject(platform, operation, (HEADER, KEY), second)
        derive.assert_not_called()
        execute.assert_not_called()
