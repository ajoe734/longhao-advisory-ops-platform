"""G17 / UC-03-C-E01: overdue suitability reassessment notices, recovery, isolation, and persistence."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json

import pytest

from modules.compliance.gate import MODEL_SIGNAL_SUBSCRIPTION
from modules.kyc_suitability.domain import DependencyUnavailableError
from modules.kyc_suitability.postgres_repository import _encode, _unpack, _validate
from modules.matching.overdue_notice import (
    MAX_DISPATCH_ATTEMPTS,
    OVERDUE_NOTICE_EVENT,
    OVERDUE_POLICY_STATUS,
    OVERDUE_SUSPENDED_SCOPE,
    OVERDUE_TEMPLATE_VERSION,
    OverdueNotice,
)
from modules.matching.service import Workspace
from qa.test_ux_v4_matching import MEMBER, OTHER_TENANT, REVIEWER, auth
from qa.test_ux_v4_subscriptions import platform  # noqa: F401
from tests.modules.matching.test_ux5_matching_subflow_behavior import (
    RESEARCH,
    Desk,
    prepare_catalog,
)


@pytest.fixture
def overdue_desk(platform):
    prepare_catalog(platform)
    desk = Desk(platform)
    desk.notifier = desk.world.service("M03", "overdue_notice_provider")
    desk.worker = desk.world.service("M03", "overdue_notice_worker")
    return desk


def _make_overdue(desk, *, days=200, dispatch=True):
    subjects = {(desk.world.tenant_id, desk.customer)}
    desk.matching.clock = lambda: desk.now + timedelta(days=days)
    desk.matching.refresh_tracked(subjects)
    due = desk.read(desk.path + "/overdue-notices")["notices"][0]["profile_valid_until"]
    if dispatch:
        desk.worker.run_once(desk.world.tenant_id)
    return due


def test_overdue_notice_dispatches_with_continuing_services_and_tbd_policy(overdue_desk):
    desk = overdue_desk
    seen = {event["event_id"] for event in desk.world.events}
    due = _make_overdue(desk)

    assert len(desk.notifier.sent) == 1
    sent = desk.notifier.sent[0]
    assert sent["suspended_scope"] == OVERDUE_SUSPENDED_SCOPE
    assert sent["continuing_services"] == [RESEARCH]
    assert sent["continuing_services_known"] is True
    assert sent["template_version"] == OVERDUE_TEMPLATE_VERSION
    assert sent["policy_status"] == OVERDUE_POLICY_STATUS

    staff = desk.read(desk.path + "/overdue-notices")["notices"]
    member = desk.read(MEMBER + "/overdue-notices", "member-a")["notices"]
    assert len(staff) == 1 and len(member) == 1
    assert staff[0]["state"] == "sent" and staff[0]["profile_valid_until"] == due
    assert staff[0]["continuing_contract_ids"] == [desk.active["contract_id"]]
    assert staff[0]["provider_receipt_ref"] == sent["receipt_ref"]
    assert "continuing_contract_ids" not in member[0]
    assert "idempotency_key" not in member[0]

    desk.world.relay()
    emitted = [e for e in desk.world.events if e["event_id"] not in seen and e["event_type"] == OVERDUE_NOTICE_EVENT]
    assert {e["payload"]["state"] for e in emitted} == {"queued", "sent"}
    assert all(e["payload"]["policy_status"] == "TBD" for e in emitted)


def test_overdue_notice_never_sends_duplicates_across_ticks_or_re_evaluations(overdue_desk):
    desk = overdue_desk
    _make_overdue(desk)
    assert len(desk.notifier.sent) == 1

    desk.world.tick()
    desk.world.tick()
    desk.matching.refresh_tracked({(desk.world.tenant_id, desk.customer)})
    desk.worker.run_once(desk.world.tenant_id)
    assert len(desk.notifier.sent) == 1
    assert len(desk.read(desk.path + "/overdue-notices")["notices"]) == 1


def test_renewed_deadline_queues_fresh_notice_when_next_deadline_expires(overdue_desk):
    desk = overdue_desk
    first_due = _make_overdue(desk, days=200)
    assert len(desk.notifier.sent) == 1

    desk.assess([RESEARCH], days=300)
    desk.facts()
    desk.world.tick()
    second_due = _make_overdue(desk, days=320)
    assert second_due != first_due
    assert len(desk.notifier.sent) == 2
    assert len(desk.read(desk.path + "/overdue-notices")["notices"]) == 2


def test_unknown_outcome_looks_up_and_adopts_receipt_without_resending(overdue_desk):
    desk = overdue_desk
    _make_overdue(desk, dispatch=False)
    desk.notifier.record_before_timeout = True
    desk.notifier.next_send_error = TimeoutError("lost response")
    desk.worker.run_once(desk.world.tenant_id)

    mid = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert mid["state"] == "unknown" and mid["attempts"] == 1
    assert len(desk.notifier.sent) == 1
    receipt = desk.notifier.sent[0]["receipt_ref"]

    desk.worker.run_once(desk.world.tenant_id)
    done = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert done["state"] == "sent" and done["provider_receipt_ref"] == receipt
    assert done["attempts"] == 1 and len(desk.notifier.sent) == 1


def test_unknown_outcome_not_found_retries_with_same_idempotency_key(overdue_desk):
    desk = overdue_desk
    _make_overdue(desk, dispatch=False)
    desk.notifier.next_send_error = TimeoutError("dropped before provider")
    desk.worker.run_once(desk.world.tenant_id)

    mid = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert mid["state"] == "unknown" and len(desk.notifier.sent) == 0

    desk.worker.run_once(desk.world.tenant_id)
    done = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert done["state"] == "sent" and done["attempts"] == 2
    assert len(desk.notifier.sent) == 1
    assert desk.notifier.sent[0]["idempotency_key"] == done["idempotency_key"]


def test_retryable_error_schedules_retry_and_exhausts_max_attempts(overdue_desk):
    desk = overdue_desk
    _make_overdue(desk, dispatch=False)
    for attempt in range(1, MAX_DISPATCH_ATTEMPTS + 1):
        desk.notifier.next_send_error = DependencyUnavailableError("sms gateway down", code="sms_down")
        desk.worker.run_once(desk.world.tenant_id)
        row = desk.read(desk.path + "/overdue-notices")["notices"][0]
        assert row["attempts"] == attempt
        assert row["last_error_code"] == "sms_down"
        assert row["state"] == ("failed" if attempt == MAX_DISPATCH_ATTEMPTS else "queued")
    assert len(desk.notifier.sent) == 0
    desk.worker.run_once(desk.world.tenant_id)
    assert desk.read(desk.path + "/overdue-notices")["notices"][0]["attempts"] == MAX_DISPATCH_ATTEMPTS


def test_recovered_profile_before_dispatch_supersedes_without_sending(overdue_desk):
    desk = overdue_desk
    _make_overdue(desk, dispatch=False)
    desk.matching.clock = lambda: desk.now
    desk.assess([RESEARCH], days=300)
    desk.facts()
    desk.worker.run_once(desk.world.tenant_id)

    row = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert row["state"] == "superseded"
    assert len(desk.notifier.sent) == 0


def test_unknown_outcome_already_sent_adopts_receipt_even_if_profile_recovered(overdue_desk):
    desk = overdue_desk
    _make_overdue(desk, dispatch=False)
    desk.notifier.record_before_timeout = True
    desk.notifier.next_send_error = TimeoutError("lost response")
    desk.worker.run_once(desk.world.tenant_id)

    mid = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert mid["state"] == "unknown" and len(desk.notifier.sent) == 1
    receipt = desk.notifier.sent[0]["receipt_ref"]

    desk.matching.clock = lambda: desk.now
    desk.assess([RESEARCH], days=300)
    desk.facts()
    desk.worker.run_once(desk.world.tenant_id)

    done = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert done["state"] == "sent"
    assert done["provider_receipt_ref"] == receipt
    assert len(desk.notifier.sent) == 1


def test_unknown_outcome_not_sent_supersedes_when_profile_recovered(overdue_desk):
    desk = overdue_desk
    _make_overdue(desk, dispatch=False)
    desk.notifier.next_send_error = TimeoutError("dropped before provider")
    desk.worker.run_once(desk.world.tenant_id)

    mid = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert mid["state"] == "unknown" and len(desk.notifier.sent) == 0

    desk.matching.clock = lambda: desk.now
    desk.assess([RESEARCH], days=300)
    desk.facts()
    desk.worker.run_once(desk.world.tenant_id)

    done = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert done["state"] == "superseded"
    assert len(desk.notifier.sent) == 0


def test_continuing_services_unavailable_marks_scope_unknown(overdue_desk, monkeypatch):
    desk = overdue_desk

    def unavailable(tenant_id, customer_id):
        raise DependencyUnavailableError("m02 down", code="m02_down")

    monkeypatch.setattr(desk.inputs, "continuing_services", unavailable)
    _make_overdue(desk)
    row = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert row["state"] == "sent"
    assert row["continuing_services_known"] is False
    assert row["continuing_services"] == []
    assert row["continuing_contract_ids"] == []


def test_overdue_notice_routes_enforce_role_tenant_and_capability_isolation(overdue_desk):
    desk = overdue_desk
    _make_overdue(desk)

    staff_url = desk.path + "/overdue-notices"
    member_url = MEMBER + "/overdue-notices"
    for persona in ("sales", "kyc-reviewer", "cms-operator", "member-a"):
        assert desk.client.get(staff_url, headers=auth(persona)).status_code == 403
    for persona in ("sales", "kyc-reviewer", "cms-operator", REVIEWER):
        assert desk.client.get(member_url, headers=auth(persona)).status_code == 403

    approval = desk.authority.rows[MODEL_SIGNAL_SUBSCRIPTION]
    try:
        desk.authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = replace(approval, tenant_id=OTHER_TENANT)
        assert desk.client.get(staff_url, headers=auth(REVIEWER, "qa-other-tenant ")).status_code == 404
        assert desk.client.get(staff_url, headers=auth(REVIEWER)).json()["code"] == "COMPANY_CAPABILITY_NOT_APPROVED"
        assert desk.client.get(member_url, headers=auth("member-a")).json()["code"] == "COMPANY_CAPABILITY_NOT_APPROVED"
    finally:
        desk.authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = approval
    assert desk.client.get(staff_url, headers=auth(REVIEWER, "qa-disabled ")).status_code == 403
    assert desk.client.get(member_url, headers=auth("member-a", "qa-disabled ")).status_code == 403


def test_postgres_serialization_round_trip_and_pre_g17_backward_compatibility():
    tenant = "10000000-0000-0000-0000-000000000001"
    customer = "20000000-0000-0000-0000-000000000001"
    stamp = datetime(2026, 12, 26, 1, 2, 3, tzinfo=timezone.utc)
    notice = OverdueNotice(
        notice_id="30000000-0000-0000-0000-000000000001",
        evaluation_version=1,
        profile_valid_until=stamp,
        suspended_scope=OVERDUE_SUSPENDED_SCOPE,
        continuing_services=(RESEARCH,),
        continuing_contract_ids=("40000000-0000-0000-0000-000000000001",),
        continuing_services_known=True,
        template_version=OVERDUE_TEMPLATE_VERSION,
        policy_status=OVERDUE_POLICY_STATUS,
        state="sent",
        idempotency_key=f"overdue_notice:{customer}:2026-12-26T01:02:03Z",
        attempts=1,
        provider_receipt_ref="synthetic-receipt-1",
        last_error_code=None,
        created_at=stamp,
        sent_at=stamp,
        updated_at=stamp,
    )
    from modules.matching.rules import Decision

    run_decision = Decision("needs_review", "profile_expired_or_incomplete", None, None, (), profile_valid_until=stamp)
    from modules.matching.service import Run

    ws = Workspace(version=2, runs=[Run(1, run_decision, stamp)], overdue_notices=[notice])
    key = (tenant, customer)
    raw = _encode(key, ws)
    loaded_key, loaded_ws = _unpack(json.loads(raw))
    _validate(tenant, "matching_workspaces", loaded_key, loaded_ws)
    assert loaded_ws.overdue_notices == [notice]
    assert _encode(loaded_key, loaded_ws) == raw

    # Pre-G17 serialized Workspace omitted overdue_notices; decoding and re-encoding must keep exact bytes.
    legacy = Workspace(version=1)
    legacy_raw = _encode(key, legacy)
    assert b"overdue_notices" not in legacy_raw
    dec_key, dec_ws = _unpack(json.loads(legacy_raw))
    _validate(tenant, "matching_workspaces", dec_key, dec_ws)
    assert dec_ws.overdue_notices == []
    assert _encode(dec_key, dec_ws) == legacy_raw


def test_queued_notice_crash_after_provider_send_looks_up_and_adopts_without_resending(overdue_desk, monkeypatch):
    desk = overdue_desk
    _make_overdue(desk, dispatch=False)

    real_update = desk.worker._update

    def crash_after_send(*args, **kwargs):
        raise RuntimeError("simulated crash before local persistence")

    monkeypatch.setattr(desk.worker, "_update", crash_after_send)
    with pytest.raises(RuntimeError, match="simulated crash"):
        desk.worker.run_once(desk.world.tenant_id)

    mid = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert mid["state"] == "queued" and mid["attempts"] == 0
    assert len(desk.notifier.sent) == 1
    receipt = desk.notifier.sent[0]["receipt_ref"]

    monkeypatch.setattr(desk.worker, "_update", real_update)

    def fail_if_called(*args, **kwargs):
        raise AssertionError("send must not be called again when lookup finds an existing receipt")

    monkeypatch.setattr(desk.notifier, "send", fail_if_called)
    processed = desk.worker.run_once(desk.world.tenant_id)
    assert processed == 1

    done = desk.read(desk.path + "/overdue-notices")["notices"][0]
    assert done["state"] == "sent"
    assert done["provider_receipt_ref"] == receipt
    assert done["attempts"] == 1
    assert len(desk.notifier.sent) == 1
