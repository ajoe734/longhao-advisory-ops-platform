"""UC-20-B: access to an archived sample depends on the current M14 reader."""
from dataclasses import replace
from uuid import UUID

import pytest

from longhao_platform.types import PlatformError
from modules.audit.service import APPROVE, PLAN
from qa.test_ux_v4_audit import (
    LEAD, REVIEWER, approve_plan, checked, denied, get, platform, post, schemas,
)
from tests.modules.audit.test_ux5_population_lock import (
    PERIOD, PLAN_ID, POLICY, LEAD as LEAD_USER, REVIEWER as REVIEWER_USER, Plan, Source, selected,
)


def failed_reader(monkeypatch, source, status):
    read = source.list_audit_events

    def fail(*args, **kwargs):
        # The failed receipt deliberately carries a valid page including the original.
        return replace(read(*args, **kwargs), status=status)

    monkeypatch.setattr(source, "list_audit_events", fail)


@pytest.fixture
def sampled(platform, schemas, monkeypatch):
    client, runtime = platform
    audit = runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
    source = Source()
    monkeypatch.setattr(audit.evidence, "service", source)
    monkeypatch.setattr(audit, "sampling_policy", POLICY)
    path, _ = approve_plan(client, {
        **PERIOD, "title": "合成稽核", "kind": "project", "objective": "核對封存證據",
        "reviewer_id": str(REVIEWER_USER.actor_id),
    }, LEAD, schemas)
    body = {"source_event_id": selected()[0], "selection_reason": "核對原件", "collection_minutes": 5}
    detail = checked(post(client, path + "/samples", body, version=2), 201, schemas, "AuditPlanDetail")
    sample, = detail["samples"]
    return client, source, path, sample


def test_http_revoked_reader_blocks_previously_readable_sample(sampled, monkeypatch):
    client, source, path, sample = sampled
    url = f"{path}/samples/{sample['id']}/evidence"
    original = get(client, url, REVIEWER)
    assert original.status_code == 200 and original.json()["source_sha256"] == sample["source_sha256"]
    failed_reader(monkeypatch, source, 403)
    denied(get(client, path + "/source-events", REVIEWER), 403, "AUDIT_EVIDENCE_UNAVAILABLE")
    denied(get(client, url, REVIEWER), 403, "AUDIT_EVIDENCE_UNAVAILABLE")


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
