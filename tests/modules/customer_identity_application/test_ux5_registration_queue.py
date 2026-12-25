"""UX5-PROFILE W01 checks through M01's registration ingress and read service."""
from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from conftest import NOW, PROOF_A, PROOF_C, TENANT
from modules.customer_identity_application.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, ForbiddenError, ValidationError, wire_time,
)
from workers.tasks.customer_identity_application.tasks import (
    LegendFlowCorrectionWorker, LocalLegendFlowCorrectionAdapter,
)


OTHER_TENANT = str(UUID(int=100))
FIRST, SECOND, THIRD = (str(UUID(int=n)) for n in (1, 2, 3))


def receive(m01, registration_id, version=1, *, tenant=TENANT, proof=PROOF_A, state="submitted", **fields):
    adapter = ActorContext(tenant, str(uuid4()), frozenset({"legendflow_adapter"}), principal_type="service")
    body = {
        "event_id": str(uuid4()), "registration_id": registration_id, "event_version": version,
        "verified_identity_proof_ref": proof, "submission_state": state, "occurred_at": NOW.isoformat(),
    }
    if state == "submitted":
        body.update(answers_version="Q-1", answer_snapshot_asset_id=proof, answer_sha256="a" * 64)
    response = m01["service"].receive_legendflow_registration(
        adapter, {**body, **fields}, idempotency_key=str(uuid4()),
    )
    assert response.status == 202
    return response.data


def test_list_discovers_latest_receipts_without_knowing_an_id(m01, operator):
    service = m01["service"]
    second = receive(m01, SECOND, proof=PROOF_C)
    receive(m01, FIRST, state="unsubmitted")
    latest = receive(m01, FIRST, 2)
    foreign = receive(m01, FIRST, tenant=OTHER_TENANT, state="sync_failed")
    receive(m01, THIRD, tenant=OTHER_TENANT, state="unsubmitted")

    detail = service.get_legendflow_registration(operator, FIRST)
    assert detail.data["event_id"] == latest["event_id"] and detail.etag == '"2"'
    assert "items" not in detail.data
    page = service.list_legendflow_registrations(operator).data
    assert [(row["id"], row["version"], row["event_id"]) for row in page["items"]] == [
        (FIRST, 2, latest["event_id"]), (SECOND, 1, second["event_id"]),
    ]
    assert page["next_cursor"] is None
    other = service.list_legendflow_registrations(replace(operator, tenant_id=OTHER_TENANT)).data
    assert [row["id"] for row in other["items"]] == [FIRST, THIRD]
    assert other["items"][0]["event_id"] == foreign["event_id"]
    assert service.list_legendflow_registrations(operator, state_filter="unsubmitted").data["items"] == []
    assert service.list_legendflow_registrations(operator, customer_id=foreign["customer_id"]).data == {
        "items": [], "next_cursor": None, "as_of": wire_time(NOW),
    }


def test_empty_and_populated_reads_commit_only_one_audit_each(m01, operator):
    read = m01["service"].list_legendflow_registrations
    repo = m01["repository"]
    assert read(operator).data == {"items": [], "next_cursor": None, "as_of": wire_time(NOW)}
    [empty_read] = repo.snapshot().audit_events
    assert empty_read.action == "m01.list_legendflow_registrations"
    customer = receive(m01, FIRST, state="unsubmitted")["customer_id"]
    m01["evidence"].add(TENANT, PROOF_C, customer)
    receipt = receive(
        m01, FIRST, 2, reason_code="source-only",
        attachments=[{"asset_id": PROOF_C, "attachment_version": 1, "sha256": "b" * 64,
                      "media_type": "application/pdf", "readable": True}],
        consents=[{"purpose": "privacy", "document_version": "D-1", "document_sha256": "c" * 64,
                   "granted": True, "evidence_asset_id": PROOF_C}],
    )
    assert receipt["state"] == "validated" and receipt["attachments"] and receipt["consents"]
    before = repo.snapshot()
    correlation = str(uuid4())
    result = read(operator, correlation_id=correlation).data
    assert result["items"] == [{
        "id": FIRST, "customer_id": customer, "version": 2,
        "event_id": receipt["event_id"], "event_version": 2, "answers_version": "Q-1",
        "submission_state": "submitted", "state": "validated", "has_open_correction": False,
        "review_state": "awaiting_review", "has_source_conflict": False, "has_open_investigation": False,
        "identity_review_pending": False,
        "occurred_at": receipt["occurred_at"], "created_at": receipt["created_at"],
    }]
    after = repo.snapshot()
    audit = after.audit_events.pop()
    assert after == before
    assert (audit.action, audit.result, audit.aggregate_type) == (
        "m01.list_legendflow_registrations", "succeeded", "legendflow_registration",
    )
    assert audit.aggregate_id is audit.aggregate_version is None
    assert (audit.tenant_id, audit.actor_id, audit.purpose, audit.correlation_id) == (
        TENANT, operator.actor_id, operator.purpose, correlation,
    )


def test_source_exceptions_are_distinct_and_filtered_after_latest_selection(m01, operator):
    read = m01["service"].list_legendflow_registrations
    receive(m01, FIRST, state="unsubmitted")
    receive(m01, SECOND, state="sync_failed")
    receive(m01, THIRD, attachments=[{
        "asset_id": PROOF_C, "attachment_version": 1, "sha256": "d" * 64,
        "media_type": "application/pdf", "readable": False,
    }])
    fourth = str(UUID(int=4))
    m01["evidence"].add(TENANT, PROOF_C, sha256="b" * 64)
    inconsistent = receive(m01, fourth, proof=PROOF_C)
    expected = [(FIRST, "unsubmitted"), (SECOND, "sync_failed"),
                (THIRD, "attachment_unreadable"), (fourth, "data_inconsistent")]
    before = m01["repository"].snapshot()
    assert [(r["id"], r["state"]) for r in read(operator).data["items"]] == expected
    for rid, state in expected:
        [item] = read(operator, state_filter=state).data["items"]
        assert item["id"] == rid and item["state"] == state
    assert read(operator, state_filter="sync_failed", customer_id=inconsistent["customer_id"]).data["items"] == []
    after = m01["repository"].snapshot()
    assert replace(after, audit_events=before.audit_events) == before


def test_only_indexed_versions_can_appear_and_missing_source_is_not_empty(m01, operator):
    service = m01["service"]
    repo = m01["repository"]
    receive(m01, FIRST)
    receive(m01, FIRST, 2)
    receive(m01, SECOND)
    state = repo.snapshot()
    # Simulate an unindexed receipt and a broken pointer without changing the service.
    del state.registration_latest_versions[TENANT, SECOND]
    repo.replace_for_test(state)
    [item] = service.list_legendflow_registrations(operator).data["items"]
    assert (item["id"], item["version"]) == (FIRST, 2)
    del state.registrations[TENANT, FIRST, 2]
    repo.replace_for_test(state)
    with pytest.raises(DependencyUnavailableError):
        service.list_legendflow_registrations(operator)
    assert repo.snapshot() == state


def test_mislinked_latest_row_never_returns_another_tenants_receipt(m01, operator):
    receive(m01, FIRST)
    receive(m01, FIRST, tenant=OTHER_TENANT, state="sync_failed")
    repo = m01["repository"]
    state = repo.snapshot()
    foreign = state.registrations[OTHER_TENANT, FIRST, 1]
    state.registrations[TENANT, FIRST, 1] = foreign
    repo.replace_for_test(state)
    with pytest.raises(DependencyUnavailableError) as error:
        m01["service"].list_legendflow_registrations(operator)
    assert foreign.event_id not in error.value.detail and error.value.current_version is None
    assert repo.snapshot() == state


@pytest.mark.parametrize("principal,role", [
    ("staff", "sales"), ("staff", "service_agent"), ("staff", "contract_operator"),
    ("customer", "cms_operator"), ("service", "cms_operator"), ("service", "legendflow_adapter"),
])
def test_read_authorization_precedes_filters_and_paging(m01, operator, principal, role):
    receive(m01, FIRST)
    actor = replace(operator, principal_type=principal, roles=frozenset({role}), scopes=frozenset({"m01:*"}))
    read = m01["service"].list_legendflow_registrations
    for filters in ({}, {"cursor": "bad", "state_filter": "bad", "limit": 0}):
        with pytest.raises(ForbiddenError) as error:
            read(actor, **filters)
        assert error.value.current_version is None and FIRST not in error.value.detail


@pytest.mark.parametrize("filters,field", [
    ({"state_filter": ""}, "state"), ({"state_filter": "approved"}, "state"),
    ({"customer_id": "invalid"}, "customer_id"), ({"has_open_correction": "false"}, "has_open_correction"),
    ({"limit": 0}, "limit"), ({"limit": 201}, "limit"), ({"limit": True}, "limit"),
    ({"limit": 1.5}, "limit"), ({"cursor": ""}, "cursor"), ({"cursor": "偽造"}, "cursor"),
])
def test_invalid_filters_and_bounds_do_not_fall_back_to_all(m01, operator, filters, field):
    with pytest.raises(ValidationError) as error:
        m01["service"].list_legendflow_registrations(operator, **filters)
    assert error.value.field_name == field


def correct(service, operator, registration_id):
    return service.request_legendflow_correction(
        operator, registration_id, {"requested_fields": ["answers_version"], "reason_code": "synthetic reason"},
        expected_version=1, idempotency_key=str(uuid4()),
    ).data


def test_open_request_stays_on_its_original_version_after_send_and_resubmission(m01, operator):
    service = m01["service"]
    read = service.list_legendflow_registrations
    repo = m01["repository"]
    receive(m01, FIRST)
    receive(m01, SECOND)
    receive(m01, FIRST, tenant=OTHER_TENANT, state="sync_failed")
    original = correct(service, operator, FIRST)
    [pending] = read(operator, has_open_correction=True).data["items"]
    assert pending["has_open_correction"] and pending["version"] == 1
    worker = LegendFlowCorrectionWorker(repo, LocalLegendFlowCorrectionAdapter())
    assert worker.run_once("synthetic-worker").processed == 1
    # The provider can reuse the questionnaire label on a new source event.
    receive(m01, FIRST, 2)
    before = repo.snapshot()
    [latest] = read(operator, has_open_correction=True, state_filter="validated").data["items"]
    assert (latest["id"], latest["version"], latest["answers_version"]) == (FIRST, 2, "Q-1")
    assert latest["has_open_correction"] is True
    assert original["id"] not in str(latest) and original["reason_code"] not in str(latest)
    [other] = read(operator, has_open_correction=False).data["items"]
    assert other["id"] == SECOND
    assert read(replace(operator, tenant_id=OTHER_TENANT), has_open_correction=True).data["items"] == []
    after = repo.snapshot()
    assert replace(after, audit_events=before.audit_events) == before
    detail = service.get_legendflow_registration(operator, FIRST, include_open_corrections=True).data
    [correction] = detail["open_corrections"]
    assert correction["original_registration_version"] == 1
    assert correction["request"]["id"] == original["id"] and correction["request"]["state"] == "sent"
    assert detail["allowed_actions"] == []


@pytest.mark.parametrize("role", [
    "cms_supervisor", "kyc_reviewer", "suitability_reviewer", "internal_auditor", "platform_admin",
])
def test_other_readers_cannot_infer_corrections_from_items_filters_or_cursors(m01, operator, role):
    service = m01["service"]
    read = service.list_legendflow_registrations
    reader = replace(operator, roles=frozenset({role}))
    receive(m01, FIRST)
    receive(m01, SECOND)
    before = read(reader, limit=1).data
    operator_page = read(operator, limit=1).data
    correct(service, operator, FIRST)
    assert "has_open_correction" not in before["items"][0]
    assert read(reader, limit=1).data == before
    assert read(reader, cursor=before["next_cursor"]).data["items"][0]["id"] == SECOND
    for flag in (True, False):
        with pytest.raises(ForbiddenError):
            read(reader, has_open_correction=flag)
    with pytest.raises(ValidationError):
        read(reader, cursor=operator_page["next_cursor"])
    with pytest.raises(ConflictError) as error:
        read(operator, cursor=operator_page["next_cursor"])
    assert error.value.code == "registration_list_changed"


def test_stable_filtered_pages_use_receipt_time_then_id_and_ignore_unrelated_changes(m01, operator):
    read = m01["service"].list_legendflow_registrations
    customer = receive(m01, THIRD)["customer_id"]
    receive(m01, SECOND)
    m01["clock"].advance(5)
    receive(m01, FIRST)
    excluded = str(UUID(int=4))
    receive(m01, excluded, proof=PROOF_C)
    receive(m01, str(UUID(int=5)), state="sync_failed")
    filters = {"customer_id": customer, "state_filter": "validated", "has_open_correction": False}
    first = read(operator, limit=1, **filters).data
    assert first["next_cursor"] and first["as_of"] == wire_time(m01["clock"]())
    m01["clock"].advance(10)
    receive(m01, SECOND, tenant=OTHER_TENANT, state="unsubmitted")
    receive(m01, excluded, 2, proof=PROOF_C)
    second = read(operator, limit=1, cursor=first["next_cursor"], **filters).data
    assert second == read(operator, limit=1, cursor=first["next_cursor"], **filters).data
    third = read(operator, limit=200, cursor=second["next_cursor"], **filters).data
    assert third["next_cursor"] is None and first["as_of"] == second["as_of"] == third["as_of"]
    combined = first["items"] + second["items"] + third["items"]
    assert [row["id"] for row in combined] == [SECOND, THIRD, FIRST]
    assert combined == read(operator, **filters).data["items"]


def test_cursor_is_bound_to_reader_tenant_filters_and_original_position(m01, operator):
    read = m01["service"].list_legendflow_registrations
    customer = receive(m01, FIRST)["customer_id"]
    receive(m01, SECOND)
    cursor = read(operator, limit=1).data["next_cursor"]
    changed = cursor[:-1] + ("0" if cursor[-1] != "0" else "1")
    before = m01["repository"].snapshot()
    for actor, token, filters in [
        (operator, changed, {}), (operator, cursor[:-1], {}),
        (replace(operator, tenant_id=OTHER_TENANT), cursor, {}),
        (replace(operator, actor_id=str(uuid4())), cursor, {}),
        (replace(operator, purpose="other"), cursor, {}),
        (operator, cursor, {"customer_id": customer}),
        (operator, cursor, {"state_filter": "validated"}),
        (operator, cursor, {"has_open_correction": False}),
    ]:
        with pytest.raises(ValidationError) as error:
            read(actor, cursor=token, **filters)
        assert error.value.field_name == "cursor" and error.value.current_version is None
    with pytest.raises(ForbiddenError):
        read(replace(operator, roles=frozenset()), cursor=cursor)
    assert m01["repository"].snapshot() == before


@pytest.mark.parametrize("changed,version,state,expected", [
    (FIRST, 2, "submitted", [(FIRST, 2), (SECOND, 1)]),
    (SECOND, 2, "submitted", [(FIRST, 1), (SECOND, 2)]),
    (SECOND, 2, "sync_failed", [(FIRST, 1)]),
    (THIRD, 1, "submitted", [(FIRST, 1), (SECOND, 1), (THIRD, 1)]),
])
def test_changed_result_requires_restart_even_with_identical_timestamps(m01, operator, changed, version, state, expected):
    read = m01["service"].list_legendflow_registrations
    receive(m01, FIRST)
    receive(m01, SECOND)
    first = read(operator, state_filter="validated", limit=1).data
    receive(m01, changed, version, state=state)
    with pytest.raises(ConflictError) as error:
        read(operator, state_filter="validated", cursor=first["next_cursor"])
    assert error.value.code == "registration_list_changed"
    refreshed = read(operator, state_filter="validated").data
    assert [(item["id"], item["version"]) for item in refreshed["items"]] == expected
