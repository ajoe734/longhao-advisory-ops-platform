"""UC-20 conditional commands through the composed audit HTTP routes."""
from copy import deepcopy
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from modules.audit.service import PLAN
from qa.test_ux_v4_audit import (
    PREFIX, REVIEWER, auth, checked, denied, plan_body, platform, post, schemas, source_event,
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


@pytest.mark.parametrize("versions", [
    ('"1"', '"2"'),
    ('"2"', '"1"'),
    ('"1"', '"1"'),
    ('"1", "2"',),
    ('"2", "1"',),
    ('"1","1"',),
])
def test_ambiguous_if_match_never_selects_a_version(draft, versions):
    client, store, plan = draft
    before = business_state(store, plan)
    audits = store.audits()
    response = approve(client, plan["id"], versions)
    denied(response, 422, "AUDIT_ETAG_INVALID")
    assert business_state(store, plan) == before
    assert store.audits() == audits
