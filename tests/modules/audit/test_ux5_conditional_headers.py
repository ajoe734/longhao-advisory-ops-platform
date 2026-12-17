"""UC-20 conditional commands through the composed audit HTTP routes."""
from copy import deepcopy
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from modules.audit.service import APPROVE, PLAN
from qa.test_ux_v4_audit import (
    LEAD, PREFIX, REVIEWER, auth, checked, denied, plan_body, platform, post, schemas, source_event,
)

APPROVAL = {"note": "核定合成唯讀查核範圍"}


@pytest.fixture
def draft(platform, schemas):
    client, runtime = platform
    created = post(client, "/plans", plan_body(client, source_event(client)))
    plan = checked(created, 201, schemas, "AuditPlanDetail")
    assert plan["state"] == "draft" and plan["version"] == 1
    return client, runtime.store, plan


def approve(client, plan_id, versions, *, actor=REVIEWER, key=None):
    # Keep separate field lines distinct from a single comma-separated value.
    headers = list(auth(actor).items()) if actor else []
    headers.append(("Idempotency-Key", key or str(uuid4())))
    headers.extend(("If-Match", value) for value in versions)
    response = client.post(f"{PREFIX}/plans/{plan_id}/approval", headers=headers, json=APPROVAL)
    assert response.request.headers.get_list("If-Match") == list(versions)
    return response


def business_state(store, plan):
    record = store.aggregate(SYNTHETIC_TENANT_ID, PLAN, UUID(plan["id"]))
    assert record is not None
    return record, store.outbox(), deepcopy(store._receipts)


def assert_rejected(draft, versions, status, code, *, actor=REVIEWER, key=None):
    client, store, plan = draft
    before = business_state(store, plan)
    audits = store.audits()
    response = approve(client, plan["id"], versions, actor=actor, key=key)
    denied(response, status, code)
    assert response.headers["Cache-Control"] == "no-store"
    assert "ETag" not in response.headers and "Idempotency-Replayed" not in response.headers
    assert business_state(store, plan) == before
    assert store.audits() == audits
    return response


@pytest.mark.parametrize("versions", [
    ('"1"', '"2"'),
    ('"2"', '"1"'),
    ('"1"', '"1"'),
    ('"1", "2"',),
    ('"2", "1"',),
    ('"1","1"',),
])
def test_ambiguous_if_match_never_selects_a_version(draft, versions):
    assert_rejected(draft, versions, 422, "AUDIT_ETAG_INVALID")


@pytest.mark.parametrize("versions,status,code", [
    ((), 428, "AUDIT_IF_MATCH_REQUIRED"),
    (("",), 422, "AUDIT_ETAG_INVALID"),
    (('W/"1"',), 422, "AUDIT_ETAG_INVALID"),
    (("*",), 422, "AUDIT_ETAG_INVALID"),
    (('"2"',), 412, "STALE_AGGREGATE_VERSION"),
])
def test_single_or_missing_if_match_keeps_existing_errors(draft, versions, status, code):
    assert_rejected(draft, versions, status, code)


@pytest.mark.parametrize("actor,status,code", [
    (None, 401, "AUTHENTICATION_REQUIRED"),
    ("member-a", 403, "AUTHORIZATION_DENIED"),
    ("audit-service", 403, "AUDIT_STAFF_REQUIRED"),
    ("dual-auditor", 404, "AUDIT_PLAN_NOT_FOUND"),
    ("outside-tenant", 404, "AUDIT_PLAN_NOT_FOUND"),
])
def test_access_precedes_ambiguous_if_match(draft, actor, status, code):
    client, _, plan = draft
    versions = ('"1"', '"2"')
    response = assert_rejected(draft, versions, status, code, actor=actor)
    missing = approve(client, uuid4(), versions, actor=actor)
    denied(missing, status, code)
    for value in (plan["id"], plan["title"], plan["scope_sha256"], plan["reviewer_id"]):
        assert value not in response.text
    assert response.json() == {**missing.json(), "correlation_id": response.headers["X-Correlation-Id"]}


def test_self_approval_still_records_only_the_denial(draft):
    client, store, plan = draft
    before = business_state(store, plan)
    audits = store.audits()
    response = approve(client, plan["id"], ('"1"',), actor=LEAD)
    denied(response, 403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED")
    assert business_state(store, plan) == before
    denial, = store.audits()[len(audits):]
    assert denial.outcome == "denied" and denial.action == f"m14.{APPROVE}"
    assert denial.resource_id == UUID(plan["id"]) and denial.actor_id == UUID(plan["lead_id"])
    assert denial.correlation_id == UUID(response.headers["X-Correlation-Id"])
    assert response.json()["code"] in denial.redacted_changes


def test_single_strong_version_commits_once_and_replays_only_with_valid_headers(draft, schemas):
    client, store, plan = draft
    key = str(uuid4())
    assert_rejected(draft, ('"1"', '"2"'), 422, "AUDIT_ETAG_INVALID", key=key)
    _, events, receipts = business_state(store, plan)
    audits = store.audits()
    path = f"/plans/{plan['id']}/approval"
    first = post(client, path, APPROVAL, REVIEWER, version=1, key=key)
    approved = checked(first, 200, schemas, "AuditPlanDetail")
    assert first.headers["Idempotency-Replayed"] == "false"
    assert approved["state"] == "fieldwork" and approved["version"] == 2
    committed = business_state(store, plan)
    record, outbox, saved = committed
    assert record.version == 2 and record.state["approval"] == approved["approval"]
    event, = outbox[len(events):]
    assert event.event_type == "audit.plan_changed" and event.aggregate_version == 2
    assert event.aggregate_id == UUID(plan["id"]) and event.payload["action"] == "approve"
    receipt_key, = saved.keys() - receipts.keys()
    assert receipt_key == (SYNTHETIC_TENANT_ID, UUID(plan["reviewer_id"]), f"m14.{APPROVE}", key)
    assert saved[receipt_key].result.event_ids == (event.event_id,)
    assert saved[receipt_key].result.response == approved
    after = store.audits()
    audit, = after[len(audits):]
    assert audit.outcome == "success" and audit.correlation_id == event.correlation_id

    # Even an existing receipt must not turn an ambiguous request into a replay.
    assert_rejected(draft, ('"1"', '"1"'), 422, "AUDIT_ETAG_INVALID", key=key)
    replay = post(client, path, APPROVAL, REVIEWER, version=1, key=key)
    assert checked(replay, 200, schemas, "AuditPlanDetail") == approved
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert business_state(store, plan) == committed
    assert store.audits() == after
