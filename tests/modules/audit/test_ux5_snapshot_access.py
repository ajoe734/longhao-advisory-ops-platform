"""UC-20-B: access to an archived sample depends on the current M14 reader."""
from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest

from qa.test_ux_v4_audit import PLAN_DETAILS

from longhao_platform.types import PlatformError
from modules.audit.service import APPROVE, PLAN
from modules.finance_control.domain import ActorContext, ForbiddenError
from qa.test_ux_v4_audit import (
    LEAD, REVIEWER, approve_plan, checked, denied, get, plan_body, platform, post, schemas, source_event,
)
from tests.modules.audit.test_ux5_population_lock import (
    ORIGINALS, OTHER, PERIOD, PLAN_ID, POLICY, TENANT, LEAD as LEAD_USER, REVIEWER as REVIEWER_USER,
    Plan, Source, selected,
)


def failed_reader(monkeypatch, source, status):
    read = source.list_audit_events

    def fail(*args, **kwargs):
        # The failed receipt deliberately carries a valid page including the original.
        return replace(read(*args, **kwargs), status=status)

    monkeypatch.setattr(source, "list_audit_events", fail)


def effects(runtime, plan_id):
    store = runtime.store
    plan = store.aggregate(LEAD_USER.tenant_id, PLAN, UUID(plan_id))
    return plan, store.outbox(), store.audits(), len(store._receipts)


@pytest.fixture
def sampled(platform, schemas, monkeypatch):
    client, runtime = platform
    audit = runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
    source = Source()
    monkeypatch.setattr(audit.evidence, "service", source)
    monkeypatch.setattr(audit, "sampling_policy", POLICY)
    path, _ = approve_plan(client, {
        **PERIOD, "title": "合成稽核", "kind": "project", "objective": "核對封存證據",
        **PLAN_DETAILS, "reviewer_id": str(REVIEWER_USER.actor_id),
    }, LEAD, schemas)
    body = {"source_event_id": selected()[0], "selection_reason": "核對原件", "collection_minutes": 5}
    detail = checked(post(client, path + "/samples", body, version=2), 201, schemas, "AuditPlanDetail")
    sample, = detail["samples"]
    before = effects(runtime, detail["id"])
    source.calls.clear()
    yield client, source, path, sample
    assert effects(runtime, detail["id"]) == before


def assert_private(response, sample):
    assert response.headers["Cache-Control"] == "no-store"
    for value in (sample["id"], sample["source_sha256"], sample["captured_at"], sample["source"]["id"],
                  ORIGINALS[0]["actor_id"], ORIGINALS[0]["correlation_id"], ORIGINALS[0]["after_sha256"]):
        assert value not in response.text


@pytest.mark.parametrize("status", [403, 503])
def test_http_revoked_reader_blocks_previously_readable_sample(sampled, monkeypatch, status):
    client, source, path, sample = sampled
    url = f"{path}/samples/{sample['id']}/evidence"
    original = get(client, url, REVIEWER)
    assert original.status_code == 200 and original.json()["source_sha256"] == sample["source_sha256"]
    failed_reader(monkeypatch, source, status)
    denied(get(client, path + "/source-events", REVIEWER), status, "AUDIT_EVIDENCE_UNAVAILABLE")
    response = get(client, url, REVIEWER)
    denied(response, status, "AUDIT_EVIDENCE_UNAVAILABLE")
    assert_private(response, sample)
    assert response.json()["retryable"] is (status == 503)
    assert source.calls[-1][-1] == response.headers["X-Correlation-Id"]


def test_http_current_reader_and_trace_get_only_the_original_version(sampled, schemas, monkeypatch):
    client, source, path, sample = sampled
    url = f"{path}/samples/{sample['id']}/evidence"
    reader = Mock(wraps=source.list_audit_events)
    monkeypatch.setattr(source, "list_audit_events", reader)
    source.rows[0].update(version=2, after_sha256="b" * 64, evidence_asset_ids=[str(uuid4())])
    for actor, user in ((REVIEWER, REVIEWER_USER), (LEAD, LEAD_USER)):
        response = get(client, url, actor)
        snapshot = checked(response, 200, schemas, "AuditSourceSnapshot")
        assert snapshot == {
            **ORIGINALS[0], "source_sha256": sample["source_sha256"], "captured_at": sample["captured_at"],
        }
        assert reader.call_args.args == (ActorContext(TENANT, str(user.actor_id), user.roles, purpose="internal_audit"),)
        assert reader.call_args.kwargs["correlation_id"] == response.headers["X-Correlation-Id"]
        assert snapshot["correlation_id"] != response.headers["X-Correlation-Id"]


def test_http_composed_m14_records_access_separately_from_the_archived_event(platform, schemas):
    from tests.modules.audit.test_ux5_population_lock import synthetic_control_population

    client, runtime = platform
    event = source_event(client)
    draft = plan_body(client, event)
    with synthetic_control_population(client, draft, event, selected_outcome="success") as chosen:
        path, _ = approve_plan(client, draft, LEAD, schemas)
        body = {"source_event_id": chosen["id"], "selection_reason": "合成調閱", "collection_minutes": 1}
        detail = checked(post(client, path + "/samples", body, version=2), 201, schemas, "AuditPlanDetail")
    sample, = detail["samples"]
    before = effects(runtime, detail["id"])
    response = get(client, f"{path}/samples/{sample['id']}/evidence", REVIEWER)
    snapshot = checked(response, 200, schemas, "AuditSourceSnapshot")
    assert snapshot["correlation_id"] == event["correlation_id"]
    assert snapshot["source_sha256"] == sample["source_sha256"]
    assert snapshot["evidence_asset_ids"] == event["evidence_asset_ids"]
    events = get(client, "/events", REVIEWER, limit=200).json()["items"]
    access, = [row for row in events if row["correlation_id"] == response.headers["X-Correlation-Id"]]
    assert access["actor_id"] == str(REVIEWER_USER.actor_id)
    assert access["action"] == "m14.list_audit_events" and access["outcome"] == "success"
    assert effects(runtime, detail["id"]) == before


@pytest.mark.parametrize("actor", ["platform-admin", "outside-tenant"])
def test_http_plan_isolation_precedes_source_access(sampled, actor):
    client, source, path, sample = sampled
    response = get(client, f"{path}/samples/{sample['id']}/evidence", actor)
    denied(response, 404, "AUDIT_PLAN_NOT_FOUND")
    assert_private(response, sample)
    assert not source.calls


@pytest.mark.parametrize("change", [
    {"classification": "aml_restricted"}, {"action": "restricted"}, {"tenant_id": str(UUID(int=99))},
    OTHER, {"occurred_at": "2025-02-01T00:00:00Z"}, None,
])
def test_http_other_visible_events_cannot_authorize_the_original(sampled, change):
    client, source, path, sample = sampled
    if change is None:
        source.rows.pop(0)
    else:
        source.rows[0].update(change)
    response = get(client, f"{path}/samples/{sample['id']}/evidence", REVIEWER)
    denied(response, 404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE")
    assert_private(response, sample)
    assert source.calls


def test_service_revoked_reader_blocks_saved_sample(monkeypatch):
    plan = Plan()
    plan.sample(selected()[0])
    sample, = plan.state()["samples"]
    failed_reader(monkeypatch, plan.source, 403)
    before = plan.effects()
    with pytest.raises(PlatformError, match="AUDIT_EVIDENCE_UNAVAILABLE") as listing:
        plan.service.list_sources(REVIEWER_USER, PLAN_ID, None, 50, "synthetic")
    assert listing.value.status == 403
    with pytest.raises(PlatformError, match="AUDIT_EVIDENCE_UNAVAILABLE") as read:
        plan.service.read_evidence(REVIEWER_USER, PLAN_ID, UUID(sample["id"]))
    assert read.value.status == 403
    assert plan.effects() == before


@pytest.fixture
def locked():
    plan = Plan()
    for version, source_id in enumerate(selected(), 2):
        plan.sample(source_id, version)
    plan.seal()
    before = plan.effects()
    plan.source.calls.clear()
    yield plan, plan.state()["samples"][-1]
    assert plan.effects() == before


def test_service_later_page_update_does_not_rebuild_the_pack(locked):
    plan, sample = locked
    assert sample["source"]["id"] == plan.source.rows[-1]["id"]
    plan.source.rows[-1].update(version=2, action="m14.updated", after_sha256="c" * 64)
    plan.source.proof["complete"] = False
    correlation = str(uuid4())
    result = plan.service.read_evidence(REVIEWER_USER, PLAN_ID, UUID(sample["id"]), correlation)
    assert result == {
        **sample["snapshot"], "source_sha256": sample["source_sha256"], "captured_at": sample["captured_at"],
    }
    assert len(plan.source.calls) == 3
    assert all(call[2:] == (datetime.fromisoformat(plan.state()["approval"]["at"]), correlation)
               for call in plan.source.calls)


@pytest.mark.parametrize(("fault", "status"), [
    ("forbidden", 403), ("offline", 503), ("missing_provider", 503), ("repeat", 409),
])
def test_service_no_fallback_on_failed_or_invalid_read(locked, monkeypatch, fault, status):
    plan, sample = locked
    if fault == "missing_provider":
        monkeypatch.setattr(plan.service.evidence, "service", None)
    elif fault == "forbidden":
        monkeypatch.setattr(plan.source, "list_audit_events", Mock(side_effect=ForbiddenError(sample["source_sha256"])))
    else:
        plan.source.fault = fault
    with pytest.raises(PlatformError) as exc:
        plan.service.read_evidence(REVIEWER_USER, PLAN_ID, UUID(sample["id"]))
    assert exc.value.status == status and exc.value.retryable is (status == 503)
    assert exc.value.detail == ""


@pytest.mark.parametrize("actor", [
    replace(REVIEWER_USER, actor_id=uuid4()), replace(REVIEWER_USER, tenant_id=uuid4()),
    replace(REVIEWER_USER, actor_type="service"), replace(REVIEWER_USER, enabled=False),
    replace(REVIEWER_USER, roles=frozenset()),
])
def test_service_only_assigned_auditors_reach_m14(locked, actor):
    plan, sample = locked
    with pytest.raises(PlatformError, match="AUDIT_PLAN_NOT_FOUND") as exc:
        plan.service.read_evidence(actor, PLAN_ID, UUID(sample["id"]))
    assert exc.value.status == 404 and not plan.source.calls
