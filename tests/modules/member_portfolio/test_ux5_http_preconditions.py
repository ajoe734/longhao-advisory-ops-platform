"""UC-09/10 preconditions on M02's three registered workspace commands."""
from copy import deepcopy
from uuid import UUID, uuid4

import pytest

from modules.member_portfolio.service import (
    AGGREGATE, ANALYSIS, BIND_SOURCE, EVENT, POLICY_SHA256, POLICY_VERSION,
    REPORT_ADOPTION, REPORTING, SET_AUTHORIZATION,
)
from qa import test_ux_v4_member_portfolio as qa
from qa.test_ux_v4_member_portfolio import scenario  # noqa: F401


def prepare_command(s, entry, operation):
    route = qa.workspace(entry)
    if operation == SET_AUTHORIZATION:
        return qa.MEMBER, f"{route}/authorization", {
            "scopes": [ANALYSIS, REPORTING], "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256,
        }

    consent = qa.consent(s, route, s.call(qa.MEMBER, "GET", route).etag)
    source = qa.source_for(s, entry)
    if operation == BIND_SOURCE:
        return qa.SUPERVISOR, f"{route}/portfolio", {
            "source_snapshot_id": str(source.id), "advisor_id": s.actor(qa.ADVISOR),
        }

    qa.bind(s, route, consent.etag, source)
    ref = s.call(qa.MEMBER, "GET", route).body["member_portfolio_ref"]
    decision = qa.decision_for(s, qa.get_binding(s, ref))
    return qa.MEMBER, f"{route}/decisions/{decision.id}/adoption-reports", {"adoption": "adopted"}


@pytest.mark.parametrize("operation,history", [
    (SET_AUTHORIZATION, "authorization_history"),
    (BIND_SOURCE, "source_history"),
    (REPORT_ADOPTION, "adoption_reports"),
])
def test_workspace_requires_one_strong_if_match(scenario, operation, history):
    s, runtime, _, entry = scenario
    actor, path, body = prepare_command(s, entry, operation)
    route = qa.workspace(entry)
    tenant, contract = UUID(s.world.tenant_id), UUID(entry["contract_id"])
    store = runtime.store
    key = str(uuid4())

    def snapshot():
        view = s.call(qa.MEMBER, "GET", route)
        record = store.aggregate(tenant, AGGREGATE, contract)
        return view, record, deepcopy(store._receipts), store.audits(), store.outbox()

    def post(*tags, persona=actor, request_key=key, other_tenant=False):
        # Keep separate field lines distinct from a folded value on the wire.
        headers = list(qa.auth(persona, other_tenant=other_tenant).items()) if persona else []
        headers.append(("Idempotency-Key", request_key))
        headers.extend(("If-Match" if i == 0 else "if-match", tag) for i, tag in enumerate(tags))
        response = s.client.post("/api/v1" + path, headers=headers, json=body)
        assert response.request.headers.get_list("If-Match") == list(tags)
        return response

    def reject(tags, status, code, **kwargs):
        before = snapshot()
        response = post(*tags, **kwargs)
        assert response.status_code == status, tags
        assert response.json()["code"] == code, tags
        assert "ETag" not in response.headers and "Idempotency-Replayed" not in response.headers
        assert snapshot() == before, tags

    initial, record, receipts, audits, events = snapshot()
    tag, version = initial.etag, initial.body["version"]
    assert tag == f'"{version}"'
    assert version == (record.version if record else 0) + 1
    other = '"999999999999999"'
    for invalid in (
        (tag, other), (other, tag), (tag, tag), (tag, ""), ("*", tag), (tag, "*"),
        (f"{tag}, {other}",), (f"{tag},{tag}",), (f"W/{tag}",), ("*",), ("",),
        (str(version),), ('"0"',), ('"01"',), ('"1234567890123456"',),
    ):
        reject(invalid, 422, "ETAG_INVALID")
    reject((), 428, "PRECONDITION_REQUIRED")
    reject((other,), 412, "STALE_AGGREGATE_VERSION")
    reject((tag, other), 401, "AUTHENTICATION_REQUIRED", persona=None)
    reject((tag,), 403, "MEMBER_ACTION_FORBIDDEN", persona=qa.ADVISOR)

    # Reuse the rejected key. Only this valid command may create a receipt.
    first = post(tag)
    assert first.status_code == 200 and first.headers["Idempotency-Replayed"] == "false"
    committed = snapshot()
    view, record, saved, new_audits, new_events = committed
    assert first.headers["ETag"] == view.etag == f'"{version + 1}"'
    assert first.json()["version"] == view.body["version"] == version + 1
    assert record.version + 1 == view.body["version"]
    assert len(view.body[history]) == len(initial.body[history]) + 1
    audit, = new_audits[len(audits):]
    event, = new_events[len(events):]
    assert audit.action == operation and audit.outcome == "success"
    assert event.event_type == EVENT and event.aggregate_version == record.version
    assert audit.resource_id == event.aggregate_id == contract
    receipt_key, = saved.keys() - receipts.keys()
    assert receipt_key == (tenant, UUID(s.actor(actor)), operation, key)
    assert saved[receipt_key].result.event_ids == (event.event_id,)

    reject((tag, tag), 422, "ETAG_INVALID")
    # The other tenant has no company approval, even with the original actor and key.
    reject((tag,), 403, "COMPANY_CAPABILITY_NOT_APPROVED", other_tenant=True)
    reject((tag,), 412, "STALE_AGGREGATE_VERSION", request_key=str(uuid4()))
    reject((view.etag,), 409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    replay = post(tag)
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == first.json() and replay.headers["ETag"] == view.etag
    assert snapshot() == committed
