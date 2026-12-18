"""Raw JSON through the mounted UC-20 commands, including receipt replays."""
import json
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from modules.audit.service import PLAN
from qa.test_ux_v4_audit import (
    LEAD, PREFIX, REVIEWER, auth, checked, denied, get, plan_body, platform, post, schemas, source_event,
)
from tests.modules.audit.test_ux5_idempotency_headers import deltas, snapshot


@pytest.fixture
def approval_path(platform, schemas):
    client, _ = platform
    draft = post(client, "/plans", plan_body(client, source_event(client)))
    plan = checked(draft, 201, schemas, "AuditPlanDetail")
    return f"/plans/{plan['id']}/approval"


def headers(actor, version=None):
    fields = {"Content-Type": "application/json", "Idempotency-Key": str(uuid4())}
    if actor:
        fields.update(auth(actor))
    if version is not None:
        fields["If-Match"] = f'"{version}"'
    return fields


def reject(platform, path, fields, raw, status=400, code="AUDIT_INVALID_JSON"):
    client, runtime = platform
    before = snapshot(runtime.store)
    with patch.object(runtime.commands, "execute", wraps=runtime.commands.execute) as execute:
        response = client.post(PREFIX + path, headers=fields, content=raw)
    after = snapshot(runtime.store)
    assert (response.status_code, execute.call_count, deltas(before, after)) == (status, 0, (0, 0, 0, 0))
    assert after == before
    denied(response, status, code)
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["Cache-Control"] == "no-store"
    assert "ETag" not in response.headers and "Idempotency-Replayed" not in response.headers


def commit_and_replay(platform, schemas, path, fields, raw, duplicate, *, status, version):
    client, runtime = platform
    before = snapshot(runtime.store)
    response = client.post(PREFIX + path, headers=fields, content=raw)
    plan = checked(response, status, schemas, "AuditPlanDetail")
    assert response.headers["Idempotency-Replayed"] == "false"
    assert plan["version"] == version
    committed = snapshot(runtime.store)
    assert deltas(before, committed) == (int(version == 1), 1, 1, 1)
    records, events, audits, receipts = committed
    plan_id = UUID(plan["id"])
    assert records[SYNTHETIC_TENANT_ID, PLAN, plan_id].version == version
    assert events[-1].aggregate_id == audits[-1].resource_id == plan_id
    assert events[-1].aggregate_version == version
    receipt_key, = receipts.keys() - before[3].keys()
    assert receipt_key[-1] == fields["Idempotency-Key"]
    assert receipts[receipt_key].result.response == plan
    assert receipts[receipt_key].result.event_ids == (events[-1].event_id,)

    # Even if the last value matches the stored payload, this must not replay.
    reject(platform, path, fields, duplicate)
    replay = client.post(PREFIX + path, headers=fields, content=raw)
    assert checked(replay, status, schemas, "AuditPlanDetail") == plan
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert snapshot(runtime.store) == committed
    return plan


@pytest.mark.parametrize("duplicate", [
    '{"note":"first","note":"last"}',
    '{"note":"last","note":"last"}',
    r'{"note":"first","no\u0074e":"last"}',
], ids=["different", "same", "escaped"])
def test_duplicate_note(platform, schemas, approval_path, duplicate):
    client, _ = platform
    fields = headers(REVIEWER, 1)
    reject(platform, approval_path, fields, duplicate)
    plan = commit_and_replay(platform, schemas, approval_path, fields, '{"note":"last"}', duplicate,
                             status=200, version=2)
    assert plan["state"] == "fieldwork" and plan["approval"]["note"] == "last"
    assert get(client, f"/plans/{plan['id']}", REVIEWER).json() == plan


@pytest.mark.parametrize("same", [True, False], ids=["same", "different"])
def test_member_names_are_local_to_each_scope(platform, schemas, same):
    client, _ = platform
    body = plan_body(client, source_event(client))
    second = plan_body(client, source_event(client))["scopes"][0]
    body["scopes"].append(second)
    raw = json.dumps(body)
    member = f'"aggregate_id": "{second["aggregate_id"]}"'
    extra = member if same else f'"aggregate_id": "{uuid4()}"'
    duplicate = raw.replace(member, f"{extra}, {member}")
    fields = headers(LEAD)
    reject(platform, "/plans", fields, duplicate)
    plan = commit_and_replay(platform, schemas, "/plans", fields, raw, duplicate, status=201, version=1)
    assert plan["state"] == "draft" and plan["scopes"] == body["scopes"]
    assert get(client, f"/plans/{plan['id']}").json() == plan
