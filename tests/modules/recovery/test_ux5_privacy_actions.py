"""UC-21-E capabilities through DEV-5's isolated router and the real command store."""
from dataclasses import replace
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from test_ux5_privacy_http import http  # noqa: F401
from test_ux5_privacy_requests import catalog  # noqa: F401


def snapshot(api):
    # Include denial audits as well as successful writes and all receipt reads.
    return api.s.record(), api.s.store.audits(), api.s.store.outbox(), tuple(api.s.source.calls)


def read(api, who, *, suffix="", status=200):
    before = snapshot(api)
    response = api.get(who, suffix)
    assert snapshot(api) == before
    assert response.status_code == status, response.text
    if not suffix and status == 200:
        assert response.headers["etag"] == f'"{before[0].version}"'
        assert response.json()["version"] == before[0].version
    return response.json()


def actions(api, who, *expected):
    view = read(api, who)
    assert view["allowed_actions"] == list(expected)
    return view


def test_incomplete_intake_exposes_only_scoped_refresh(http):
    original = http.s.source.original
    http.s.change(verified_subject_id=None, scope_evidence=None)
    http.act("owner", "receive")
    view = actions(http, "owner", "refresh")
    assert view["missing"] == ["identity", "scope"]
    actions(http, "maker")
    actions(http, "checker")
    http.s.source.original = original
    actions(http, "maker")  # The aggregate still needs an explicit refresh.
    http.act("owner", "refresh")
    assert actions(http, "maker", "assess")["received_at"] == view["received_at"]


def test_each_action_needs_its_own_grant_even_on_replay(http, monkeypatch):
    http.approve()
    source = http.s.source
    allowed = source.allowed
    revoked = set()

    def scoped(actor, uid, action):
        assert actor == http.s.owner and uid == http.uid
        return allowed(actor, uid, action) and action not in revoked

    monkeypatch.setattr(source, "allowed", scoped)
    version = actions(http, "owner", "refresh", "process")["version"]
    body = {"action": "process"}
    http.reject("owner", {**body, "allowed_actions": ["process"]}, 422, "PRIVACY_INPUT_INVALID")
    revoked.add("process")
    actions(http, "owner", "refresh")
    http.reject("owner", body, 403, "PRIVACY_ACCESS_DENIED", version=version)
    revoked.clear()
    revoked.add("refresh")
    actions(http, "owner", "process")
    key = f"process:{uuid4()}"
    first = http.post("owner", body, key=key, version=version)
    assert first.status_code == 200 and first.headers["idempotency-replayed"] == "false"
    assert "allowed_actions" not in first.json()
    actions(http, "owner", "lookup")
    revoked.update({"process", "lookup"})
    actions(http, "owner")
    http.reject("owner", body, 403, "PRIVACY_ACCESS_DENIED", version=version, key=key)
    revoked.remove("process")
    before = snapshot(http)
    replay = http.post("owner", body, key=key, version=version)
    assert replay.headers["idempotency-replayed"] == "true" and replay.json() == first.json()
    assert snapshot(http) == before
    actions(http, "owner")  # Retrieving the original result grants no new operation.


def test_view_revoked_during_action_checks_discloses_nothing(http, monkeypatch):
    http.act("owner", "receive")
    source = http.s.source
    allowed = source.allowed

    def revoke(actor, uid, action):
        if action == "refresh":
            source.granted.clear()
        return allowed(actor, uid, action)

    monkeypatch.setattr(source, "allowed", revoke)
    denied = read(http, "owner", status=403)
    assert denied == {"title": "PRIVACY_ACCESS_DENIED", "status": 403}


def test_tenant_subject_and_role_are_rechecked_on_get(http):
    http.approve()
    actions(http, "owner", "refresh", "process")
    other = replace(http.s.owner, tenant_id=uuid4())
    http.auth._principals["token-other"] = other
    read(http, "other", status=403)
    http.s.source.granted.add((other.tenant_id, other.actor_id, http.uid))
    read(http, "other", status=404)
    http.auth._principals["token-owner"] = replace(http.s.owner, roles=http.s.checker.roles)
    actions(http, "owner")
    http.auth._principals["token-owner"] = replace(http.s.owner, enabled=False)
    read(http, "owner", status=403)
    http.s.change(subject_id=uuid4())
    read(http, "checker", status=404)
    read(http, "service", suffix="/case", status=404)


def test_same_person_and_stale_target_cannot_approve(http):
    http.auth._principals["token-both"] = http.s.actor("compliance_reviewer", "compliance_supervisor")
    http.act("owner", "receive")
    http.act("both", "assess")
    old = actions(http, "checker", "approve")
    actions(http, "both", "assess")
    approve = {"action": "approve", **old["target"]}
    http.reject("both", approve, 403, "PRIVACY_INDEPENDENT_APPROVAL_REQUIRED")
    http.s.change(channel_id=uuid4())
    actions(http, "checker")
    http.reject("checker", approve, 412, "PRIVACY_SOURCE_CHANGED", version=old["version"])
    http.act("maker", "assess")
    new = actions(http, "both", "assess", "approve")
    assert new["target"]["revision"] == old["target"]["revision"] + 1
    http.reject("checker", approve, 412, "STALE_AGGREGATE_VERSION", version=old["version"])
    http.reject("checker", approve, 409, "PRIVACY_TARGET_MISMATCH")
    http.act("both", "approve", **new["target"])
    actions(http, "checker")
    actions(http, "owner", "refresh", "process")


@pytest.mark.parametrize("change,code", [
    ({"identity_evidence": None}, "PRIVACY_SUPPLEMENT_REQUIRED"),
    ({"channel_id": None}, "PRIVACY_SUPPLEMENT_REQUIRED"),
    ({"reply_sha256": None}, "PRIVACY_REPLY_INCOMPLETE"),
    ({"correction_sha256": None}, "PRIVACY_CORRECTION_INCOMPLETE"),
    ({"retention": "unknown"}, "PRIVACY_POLICY_UNKNOWN"),
    ({"copy_ids": None}, "PRIVACY_COPY_SCOPE_UNKNOWN"),
])
def test_missing_material_blocks_reassessment_and_dispatch(http, change, code):
    http.s.change(kind="correct", correction_sha256="e" * 64)
    http.approve()
    version = actions(http, "owner", "refresh", "process")["version"]
    if "retention" in change or "copy_ids" in change:
        http.s.change(scope=(replace(http.s.source.item, **change),))
    else:
        http.s.change(**change)
    actions(http, "owner", "refresh")
    actions(http, "maker")
    http.reject("owner", {"action": "process"}, 409, code, version=version)
    http.reject("maker", {"action": "assess"}, 409, code)


def test_source_drift_before_processing_and_reply_needs_fresh_approval(http):
    http.approve()
    version = actions(http, "owner", "refresh", "process")["version"]
    http.s.change(scope=(replace(http.s.source.item, version_id=uuid4()),))
    actions(http, "owner", "refresh")
    http.reject("owner", {"action": "process"}, 412, "PRIVACY_SOURCE_CHANGED", version=version)
    actions(http, "maker", "assess")
    http.act("maker", "assess")
    http.act("checker", "approve", **http.target())
    http.act("owner", "process")
    http.lookup(http.operations()[0])
    reply = actions(http, "owner", "reply")
    http.s.change(reply_sha256="d" * 64)
    actions(http, "owner")
    http.reject("owner", {"action": "reply"}, 412, "PRIVACY_SOURCE_CHANGED", version=reply["version"])
    actions(http, "maker", "assess")
    http.s.change(scope=(http.s.source.item,))
    actions(http, "maker")
    http.reject("maker", {"action": "assess"}, 409, "PRIVACY_PROCESSED_SCOPE_CHANGED")


def test_pending_copy_and_reply_only_offer_lookup_without_observing_receipts(http):
    http.s.change(scope=(replace(http.s.source.item, copy_ids=(uuid4(),)),))
    http.approve()
    http.act("owner", "process")
    work, copy = actions(http, "owner", "lookup")["operations"]
    http.lookup(work)
    http.lookup(copy, "failed")
    actions(http, "maker")
    actions(http, "checker")
    version = actions(http, "owner", "lookup")["version"]
    http.reject("owner", {"action": "lookup", "operation_id": work["operation_id"]},
                409, "PRIVACY_LOOKUP_UNAVAILABLE")
    key = f"lookup:{uuid4()}"
    lookup = {"action": "lookup", "operation_id": copy["operation_id"]}
    http.s.source.receipts[UUID(copy["operation_id"])] = TimeoutError()
    first = http.post("owner", lookup, key=key, version=version)
    assert first.status_code == 200 and first.json()["status"] == "processing"
    with (patch.object(http.s.bus, "execute", wraps=http.s.bus.execute) as execute,
          patch.object(http.s.source, "read", wraps=http.s.source.read) as source):
        view = actions(http, "owner", "lookup")
        assert view["operations"][-1]["status"] == "unknown"
        source.assert_called_once_with(http.s.tenant, http.uid)
        execute.assert_not_called()
    http.lookup(copy)
    actions(http, "owner", "reply")
    before = snapshot(http)
    replay = http.post("owner", lookup, key=key, version=version)
    assert replay.headers["idempotency-replayed"] == "true" and replay.json() == first.json()
    assert snapshot(http) == before
    assert actions(http, "owner", "reply")["status"] == "reply_ready"
    http.act("owner", "reply")
    reply = actions(http, "owner", "lookup")["operations"][-1]
    for status in ("unknown", "sent"):
        http.lookup(reply, status)
        assert actions(http, "owner", "lookup")["status"] == "reply_pending"
        actions(http, "maker")
        http.reject("owner", {"action": "reply"}, 409, "PRIVACY_RECEIPT_PENDING")
    http.lookup(reply, "delivered")
    assert actions(http, "owner")["status"] == "responded"
    actions(http, "maker")
    assert http.s.source.calls == [(http.s.tenant, http.uid, UUID(op["operation_id"]))
                                   for op in (work, copy, copy, copy, reply, reply, reply)]


def test_returned_reply_requires_a_changed_package_without_reprocessing(http):
    old = http.approve()
    http.act("owner", "process")
    http.lookup(http.operations()[0])
    http.act("owner", "reply")
    returned = http.operations()[-1]
    http.lookup(returned, "returned")
    actions(http, "owner")
    actions(http, "maker")
    http.s.change(channel_id=uuid4())
    actions(http, "maker", "assess")
    http.act("maker", "assess")
    actions(http, "owner")
    current = actions(http, "checker", "approve")["target"]
    http.reject("checker", {"action": "approve", **old}, 409, "PRIVACY_TARGET_MISMATCH")
    http.act("checker", "approve", **current)
    actions(http, "owner", "reply")
    http.act("owner", "reply")
    ops = actions(http, "owner", "lookup")["operations"]
    assert [op["kind"] for op in ops] == ["prepare_access", "secure_reply", "secure_reply"]
    assert ops[-1]["target"] == current
    http.reject("owner", {"action": "lookup", "operation_id": returned["operation_id"]},
                409, "PRIVACY_LOOKUP_UNAVAILABLE")


def test_service_projection_has_no_capabilities_or_investigation_data(http):
    restricted = replace(http.s.source.item, category="restricted", retention="hold", basis_id=uuid4())
    http.s.change(scope=(restricted,))
    http.approve()
    read(http, "service", status=403)
    received_at = actions(http, "owner", "refresh", "process")["received_at"]
    http.act("owner", "process")
    assert actions(http, "owner", "reply")["operations"] == []
    http.act("owner", "reply")
    assert read(http, "service", suffix="/case") == {
        "status": "reply_pending", "received_at": received_at, "missing": [], "customer_result": None,
    }
    http.lookup(http.operations()[-1], "delivered")
    assert read(http, "service", suffix="/case") == {
        "status": "responded", "received_at": received_at, "missing": [], "customer_result": {"outcome": "limited", "items": []},
    }
