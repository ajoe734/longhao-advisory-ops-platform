"""UC-19/21. Reuse the issued identity across the exact effective instant."""
from contextlib import contextmanager
from datetime import timedelta
import sqlite3
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import latest_event
from longhao_platform.types import PlatformError, Request
from modules.report_signature.ports import QualifiedCredential
from qa.test_ux_v4_people import (
    SIGNER, approved, change_work, decide, frozen_report, iso, people, propose,
    request_signature, signing_ready, staff, work,
)
from qa.test_ux_v4_recovery import QUEUE, act, auth, get, signature_list

SUPERVISOR = "research-supervisor"
PROXY = "analyst-2"
ROLE = "analyst_signer"
TICK = timedelta(microseconds=1)


def identity_request(persona):
    return Request("GET", "/api/v1/people/work-items", {
        "authorization": PERSONAS_BY_KEY[persona].authorization,
    })


def at(runtime, seed, instant):
    runtime.people.clock = lambda: instant
    seed.service("M07", "service")._clock = runtime.people.clock


def scope(version, end):
    return {"role": ROLE, "purpose": "analyst_report", "classification": "research_confidential",
            "resource_id": version, "valid_until": iso(end)}


def qualified_proxy(seed, **limits):
    credential = str(uuid4())
    actor = seed.actor(PROXY)
    seed.service("M07", "qualifications").register(seed.world.tenant_id, actor, credential, QualifiedCredential(
        credential, actor, "analyst_report", seed.now + timedelta(days=30), f"subject:{actor}",
    ))
    signing_ready(seed, credential, subject=PROXY, **limits)
    return credential


@contextmanager
def no_business_change(runtime, seed, version):
    def snapshot():
        with sqlite3.connect(runtime.people.repository.path) as db:
            receipts = db.execute("SELECT count(*) FROM people_command").fetchone()
        m07 = seed.world.modules["M07"].repository.snapshot()
        # A rejected request may append an audit event. It must not create a
        # session, receipt, signature, outbox event or advance either projection.
        return (runtime.people.repository.read(seed.world.tenant_id), receipts,
                m07.versions, m07.signature_requests, m07.signatures, m07.idempotency, m07.outbox,
                dict(seed.service("M07", "signature_provider")._sessions))

    before = snapshot()
    yield
    assert snapshot() == before
    for event in ("report.signature_verified", "publication.created"):
        assert latest_event(seed.world, event, report_version_id=version) is None


def test_only_the_signature_post_resolves_a_signing_resource(people):
    runtime, seed = people
    version = str(uuid4())
    path = f"/api/v1/report-versions/{version}/signature"
    headers = identity_request(SIGNER).headers
    authenticate = runtime.authenticator.authenticate
    ordinary = authenticate(identity_request(SIGNER))
    assert ordinary.roles == {"analyst"}
    for method, route in (
        ("GET", path), ("PUT", path), ("DELETE", path), ("POST", path + "/"),
        ("POST", path + "s"), ("POST", "/other" + path), ("POST", path + "/actions"),
        ("POST", path.replace(version, "not-a-uuid")), ("POST", path.replace(version, "")),
        ("POST", path.replace(version, f"other/{version}")), ("POST", "/api/v1/webhooks/analyst-signatures"),
    ):
        assert authenticate(Request(method, route, headers, body={"report_version_id": version})) == ordinary
    invalid = seed.client.post(path.replace(version, "not-a-uuid"), headers=auth(SIGNER), json={})
    assert invalid.status_code == 422
    # M07 normalizes all of these UUID spellings before matching the receipt.
    for identifier in (version, version.upper(), UUID(version).hex):
        with pytest.raises(PlatformError) as denied:
            authenticate(Request("POST", path.replace(version, identifier), headers))
        assert (denied.value.status, denied.value.code) == (403, "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING")


@pytest.mark.parametrize(("limit", "code"), [
    ("credential_until", "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"),
    ("training_until", "PEOPLE_TRAINING_EXPIRED_OR_MISSING"),
    ("review_until", "PEOPLE_ACCESS_REVIEW_EXPIRED"),
])
def test_existing_identity_loses_only_the_affected_role_at_expiry(people, limit, code):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"], **{limit: end})
    token = identity_request(SIGNER)
    issued = runtime.base_authenticator.authenticate(token)
    at(runtime, seed, end - TICK)
    assert runtime.authenticator.authenticate(token).roles == {"analyst", ROLE}
    assert ROLE in runtime.people.access_principal(issued, signing_resource=version).roles
    assert work(seed, SIGNER, version)["allowed_actions"] == ["recuse"]
    assert seed.actor(SIGNER) in {p["staff_id"] for p in work(seed, SUPERVISOR, version)["eligible_assignees"]}

    at(runtime, seed, end)
    with no_business_change(runtime, seed, version):
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == code
        assert seed.call(SIGNER, "GET", "/people/work-items").body["items"] == []
        assert seed.actor(SIGNER) not in {p["staff_id"] for p in work(seed, SUPERVISOR, version)["eligible_assignees"]}
        resolved = runtime.authenticator.authenticate(token)
        assert resolved.enabled and resolved.roles == {"analyst"}
        with pytest.raises(PlatformError) as rejected:
            runtime.people.access_principal(issued, signing_resource=version)
        assert (rejected.value.status, rejected.value.code) == (403, code)
        assert staff(seed).body["staff"]["roles"] == ["analyst"]
        change_work(seed, SIGNER, version, 1, "recuse", expected=(403,))
        change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER, expected=(409,))

    # Renew just the missing prerequisite. No role edits or new login.
    renewed = iso(end + timedelta(days=1))
    kind, details = {
        "credential_until": ("qualification", {"credential_id": content["credential_id"], "valid_until": renewed}),
        "training_until": ("training", {"course_code": "analyst_report", "valid_until": renewed}),
        "review_until": ("review", {"review_due_at": renewed}),
    }[limit]
    approved(seed, kind, details)
    assert ROLE in runtime.authenticator.authenticate(token).roles
    assert work(seed, SIGNER, version)["signing_block"] is None


def test_delegation_cannot_authorize_a_different_report_or_longer_period(people):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    other, other_content, etag = frozen_report(seed, instrument="0050", title="合成另一份報告")
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"])
    approved(seed, "grant", scope(version, end))
    credential = qualified_proxy(seed)
    delegation = {**scope(version, end), "delegator_id": seed.actor(SIGNER)}
    for override in ({"resource_id": other}, {"resource_id": None}, {"valid_until": iso(end + TICK)}):
        proposal = propose(seed, "delegate", {**delegation, **override}, subject=PROXY)
        with no_business_change(runtime, seed, other):
            assert decide(seed, proposal, expect=(409,)).body["code"] == "PEOPLE_DELEGATOR_UNAUTHORIZED"

    approved(seed, "delegate", delegation, subject=PROXY)
    at(runtime, seed, end - TICK)
    assert work(seed, PROXY, version)["signing_block"] is None
    assert [row["report_version_id"] for row in seed.call(PROXY, "GET", "/people/work-items").body["items"]] == [version]
    with no_business_change(runtime, seed, other):
        denied = request_signature(seed, other, {**other_content, "credential_id": credential}, etag,
                                   actor=PROXY, expected=(403,))
        assert denied.body["code"] == "PEOPLE_ROLE_OUT_OF_SCOPE"
        change_work(seed, SUPERVISOR, other, 1, "assign", PROXY, expected=(409,))
        change_work(seed, PROXY, other, 1, "recuse", expected=(403,))
    change_work(seed, PROXY, version, 1, "recuse")


@pytest.mark.parametrize("cause", [
    "grant", "delegate", "departure", "revoke", "origin_training", "proxy_qualification",
])
def test_existing_assignment_does_not_extend_authority(people, cause):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    later = end + timedelta(hours=1)
    signing_ready(seed, content["credential_id"], training_until=end if cause == "origin_training" else later)
    grant = scope(version, end if cause == "grant" else later)
    approved(seed, "grant", grant)
    credential = qualified_proxy(seed, credential_until=end if cause == "proxy_qualification" else later)
    approved(seed, "delegate", {**grant, "delegator_id": seed.actor(SIGNER),
                               "valid_until": iso(end if cause in {"grant", "delegate"} else later)}, subject=PROXY)
    if cause in {"departure", "revoke"}:
        approved(seed, cause, {} if cause == "departure" else {"role": ROLE}, effective=end)

    token = identity_request(PROXY)
    origin = identity_request(SIGNER)
    at(runtime, seed, end - TICK)
    assert ROLE in runtime.authenticator.authenticate(token).roles
    assert ROLE in runtime.authenticator.authenticate(origin).roles
    change_work(seed, SUPERVISOR, version, 1, "assign", PROXY)
    assert work(seed, PROXY, version)["allowed_actions"] == ["recuse"]

    at(runtime, seed, end)
    with no_business_change(runtime, seed, version):
        assert runtime.authenticator.authenticate(token).roles == {"analyst"}
        assert (ROLE in runtime.authenticator.authenticate(origin).roles) == (cause in {"delegate", "proxy_qualification"})
        assert seed.call(PROXY, "GET", "/people/work-items").body["items"] == []
        change_work(seed, PROXY, version, 2, "recuse", expected=(403,))
        request_signature(seed, version, {**content, "credential_id": credential}, etag, actor=PROXY, expected=(403,))
        assert work(seed, SUPERVISOR, version)["assignee_id"] == seed.actor(PROXY)


def test_regrant_does_not_revive_an_old_delegation(people):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    grant = scope(version, end + timedelta(hours=1))
    signing_ready(seed, content["credential_id"])
    approved(seed, "grant", grant)
    qualified_proxy(seed)
    delegation = {**grant, "delegator_id": seed.actor(SIGNER)}
    approved(seed, "delegate", delegation, subject=PROXY)
    approved(seed, "revoke", {"role": ROLE}, effective=end)
    token = identity_request(PROXY)
    at(runtime, seed, end - TICK)
    assert ROLE in runtime.authenticator.authenticate(token).roles
    at(runtime, seed, end)
    assert ROLE not in runtime.authenticator.authenticate(token).roles
    at(runtime, seed, end + TICK)
    approved(seed, "grant", grant)
    assert ROLE in runtime.authenticator.authenticate(identity_request(SIGNER)).roles
    assert ROLE not in runtime.authenticator.authenticate(token).roles
    at(runtime, seed, end + 2 * TICK)
    approved(seed, "delegate", delegation, subject=PROXY)
    assert work(seed, PROXY, version)["signing_block"] is None


def test_one_clock_tick_preserves_decision_order_not_proposal_order(people):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    grant = scope(version, seed.now + timedelta(hours=1))
    signing_ready(seed, content["credential_id"])
    approved(seed, "grant", grant)
    qualified_proxy(seed)
    delegation = {**grant, "delegator_id": seed.actor(SIGNER)}
    token = identity_request(PROXY)
    # A request can precede the revocation even when its approval follows it.
    pending = propose(seed, "grant", grant)
    at(runtime, seed, seed.now + timedelta(minutes=1))
    approved(seed, "delegate", delegation, subject=PROXY)
    assert ROLE in runtime.authenticator.authenticate(token).roles
    approved(seed, "revoke", {"role": ROLE})
    assert ROLE not in runtime.authenticator.authenticate(token).roles
    decide(seed, pending)
    assert ROLE in runtime.authenticator.authenticate(identity_request(SIGNER)).roles
    assert ROLE not in runtime.authenticator.authenticate(token).roles
    with no_business_change(runtime, seed, version):
        change_work(seed, PROXY, version, 1, "recuse", expected=(403,))
    approved(seed, "delegate", delegation, subject=PROXY)
    assert work(seed, PROXY, version)["signing_block"] is None


def test_departing_supervisor_cannot_keep_using_a_resolved_principal(people):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    end = seed.now + timedelta(minutes=5)
    approved(seed, "departure", {}, subject=SUPERVISOR, effective=end)
    token = identity_request(SUPERVISOR)
    at(runtime, seed, end - TICK)
    supervisor = runtime.authenticator.authenticate(token)
    assert runtime.people.list_work(supervisor).body["items"][0]["allowed_actions"] == ["assign"]
    body = {"action": "assign", "assignee_id": seed.actor(SIGNER), "reason": "合成改派",
            "evidence_id": seed.asset("synthetic assignment").asset_id}
    key = f"assignment:{uuid4()}"
    receipt = runtime.people.change_work(supervisor, version, body, 1, key)
    assert receipt.revision == 2

    at(runtime, seed, end)
    with no_business_change(runtime, seed, version):
        assert not runtime.authenticator.authenticate(token).enabled
        seed.call(SUPERVISOR, "GET", "/people/work-items", expect=(403,))
        with pytest.raises(PlatformError) as rejected:
            runtime.people.change_work(supervisor, version, body, 1, key)
        assert rejected.value.status == 403
        with pytest.raises(PlatformError) as rejected:
            runtime.people.list_work(supervisor)
        assert rejected.value.status == 403
        assert work(seed, SIGNER, version)["assignee_id"] == seed.actor(SIGNER)


def test_departure_during_research_read_prevents_assignment(people, monkeypatch):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    end = seed.now + timedelta(minutes=5)
    approved(seed, "departure", {}, subject=SUPERVISOR, effective=end)
    at(runtime, seed, end - TICK)
    read = runtime.people.research.list_for_tenant

    def cross_boundary(tenant):
        rows = read(tenant)
        at(runtime, seed, end)
        return rows

    monkeypatch.setattr(runtime.people.research, "list_for_tenant", cross_boundary)
    with no_business_change(runtime, seed, version):
        change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER, expected=(403,))
        assert runtime.people.clock() == end


def test_departure_precedes_handover_and_successor_uses_own_credential(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"])
    credential = qualified_proxy(seed)
    approved(seed, "grant", scope(version, end + timedelta(hours=1)), subject=PROXY, effective=end)
    approved(seed, "departure", {}, effective=end)
    token = identity_request(SIGNER)
    successor = identity_request(PROXY)

    at(runtime, seed, end - TICK)
    assert ROLE in runtime.authenticator.authenticate(token).roles
    assert ROLE not in runtime.authenticator.authenticate(successor).roles
    prior = change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)
    assert work(seed, SIGNER, version)["signing_block"] is None

    at(runtime, seed, end)
    with no_business_change(runtime, seed, version):
        departed = runtime.authenticator.authenticate(token)
        assert not departed.enabled and not departed.roles
        for path in ("/people/staff", "/people/work-items"):
            seed.call(SIGNER, "GET", path, expect=(403,))
        change_work(seed, SIGNER, version, 2, "recuse", expected=(403,))
        request_signature(seed, version, content, etag, expected=(403,))
        assert work(seed, SUPERVISOR, version)["history"] == prior.body["history"]

    assert ROLE in runtime.authenticator.authenticate(successor).roles
    handover = change_work(seed, SUPERVISOR, version, 2, "assign", PROXY)
    first, second = handover.body["history"]
    assert [first] == prior.body["history"]
    assert second["previous_assignee_id"] == seed.actor(SIGNER)
    assert second["assignee_id"] == seed.actor(PROXY)
    with no_business_change(runtime, seed, version):
        request_signature(seed, version, content, etag, actor=PROXY, expected=(403,))
        request_signature(seed, version, content, etag, expected=(403,))
    result = request_signature(seed, version, {**content, "credential_id": credential}, etag, actor=PROXY)
    pending = seed.world.modules["M07"].repository.snapshot().signature_requests[seed.world.tenant_id, result.body["id"]]
    assert pending.signer_id == seed.actor(PROXY) and pending.credential_id == credential
    assert pending.status == "pending"
    assert latest_event(seed.world, "publication.created", report_version_id=version) is None


def test_unrelated_live_grant_does_not_keep_expired_receipt_visible(people):
    runtime, seed = people
    version, _, _ = frozen_report(seed)
    other, _, _ = frozen_report(seed, instrument="0050", title="合成仍有效報告")
    end = seed.now + timedelta(minutes=5)
    qualified_proxy(seed)
    approved(seed, "grant", scope(version, end), subject=PROXY)
    approved(seed, "grant", scope(other, end + timedelta(hours=1)), subject=PROXY)
    at(runtime, seed, end - TICK)
    path = f"/people/work-items/{version}/actions"
    body = {"action": "recuse", "reason": "合成迴避", "evidence_id": seed.asset("synthetic recusal").asset_id}
    key = {"Idempotency-Key": f"recusal:{uuid4()}"}
    receipt = seed.call(PROXY, "POST", path, body, etag='"1"', headers=key)
    assert receipt.body["revision"] == 2
    assert seed.call(PROXY, "POST", path, body, etag='"1"', headers=key).body == receipt.body

    at(runtime, seed, end)
    assert ROLE in runtime.authenticator.authenticate(identity_request(PROXY)).roles
    with no_business_change(runtime, seed, version):
        issued = runtime.base_authenticator.authenticate(identity_request(PROXY))
        assert ROLE in runtime.people.access_principal(issued, signing_resource=other).roles
        with pytest.raises(PlatformError) as rejected:
            runtime.people.access_principal(issued, signing_resource=version)
        assert (rejected.value.status, rejected.value.code) == (403, "PEOPLE_ROLE_OUT_OF_SCOPE")
        seed.call(PROXY, "POST", path, body, etag='"1"', headers=key, expect=(403,))
        assert [row["report_version_id"] for row in seed.call(PROXY, "GET", "/people/work-items").body["items"]] == [other]
    change_work(seed, PROXY, other, 1, "recuse")


def test_unrelated_live_grant_does_not_keep_signature_receipt_visible(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    other, _, _ = frozen_report(seed, instrument="0050", title="合成另案授權")
    end = seed.now + timedelta(minutes=5)
    credential = qualified_proxy(seed)
    approved(seed, "grant", scope(version, end), subject=PROXY)
    approved(seed, "grant", scope(other, end + timedelta(hours=1)), subject=PROXY)
    path = f"/report-versions/{version}/signature"
    body = {**content, "credential_id": credential}
    key = {"Idempotency-Key": f"signature:{uuid4()}"}
    at(runtime, seed, end - TICK)
    pending = seed.call(PROXY, "POST", path, body, etag=etag, headers=key, expect=(202,))
    with no_business_change(runtime, seed, version):
        assert seed.call(PROXY, "POST", path, body, etag=etag, headers=key, expect=(202,)).body == pending.body
        at(runtime, seed, end)
        assert work(seed, PROXY, other)["signing_block"] is None
        denied = seed.call(PROXY, "POST", path, body, etag=etag, headers=key, expect=(403,))
        assert denied.body["code"] == "PEOPLE_ROLE_OUT_OF_SCOPE"
        for equivalent in (version.upper(), UUID(version).hex):
            denied = seed.call(PROXY, "POST", path.replace(version, equivalent), body, etag=etag,
                               headers=key, expect=(403,))
            assert denied.body["code"] == "PEOPLE_ROLE_OUT_OF_SCOPE"


@contextmanager
def no_recovery_change(runtime, seed, version, uid):
    tenant, resource = UUID(seed.world.tenant_id), UUID(uid)
    store = runtime.store

    def snapshot():
        return (store.aggregate(tenant, "provider_recovery", resource),
                [row for row in store.outbox(tenant) if row.aggregate_id == resource],
                [row for row in store.audits(tenant) if row.resource_id == resource and row.outcome == "success"],
                set(store._receipts))

    before = snapshot()
    with no_business_change(runtime, seed, version):
        yield
    assert before == snapshot()


@pytest.mark.parametrize("store", ["people", "recovery"])
def test_departure_while_waiting_for_command_receipt(people, monkeypatch, store):
    runtime, seed = people
    version, body, etag = frozen_report(seed)
    signing_ready(seed, body["credential_id"])
    uid = request_signature(seed, version, body, etag).body["id"]
    end = seed.now + timedelta(minutes=5)
    approved(seed, "departure", {}, effective=end)
    at(runtime, seed, end - TICK)
    key = f"receipt:{uuid4()}"
    if store == "people":
        repository, method = runtime.people.repository, "command"
        path = f"/api/v1/people/work-items/{version}/actions"
        recusal = {"action": "recuse", "reason": "合成迴避", "evidence_id": seed.asset("recusal").asset_id}

        def submit():
            return seed.client.post(path, json=recusal, headers={
                **auth(SIGNER), "If-Match": '"1"', "Idempotency-Key": key,
            })
    else:
        repository, method = runtime.store, "execute"
        pending = get(seed.client, "signature", uid, SIGNER)

        def submit():
            return act(seed.client, "signature", pending, SIGNER, key=key)

    first = submit()
    assert first.status_code == 200
    read = getattr(repository, method)

    def wait_for_receipt(*args, **kwargs):
        # Model waiting on the writer lock. The real store must return the
        # original receipt, skipping the command handler on a matching key.
        at(runtime, seed, end)
        result = read(*args, **kwargs)
        assert result.replayed
        return result

    with no_recovery_change(runtime, seed, version, uid):
        assert submit().json() == first.json()
        monkeypatch.setattr(repository, method, wait_for_receipt)
        denied = submit()
        assert runtime.people.clock() == end
        assert denied.status_code == 403
        assert "history" not in denied.json() and "timeline" not in denied.json()


def test_original_signer_can_investigate_without_a_new_signing_review(people, monkeypatch):
    runtime, seed = people
    version, body, etag = frozen_report(seed)
    signing_ready(seed, body["credential_id"])
    uid = request_signature(seed, version, body, etag).body["id"]
    for actor in (PROXY, SIGNER):
        approved(seed, "transfer", {"roles": [ROLE]}, subject=actor)
        assert not runtime.authenticator.authenticate(identity_request(actor)).roles

    client = seed.client
    provider = seed.service("M07", "signature_provider")
    lookup, calls = provider.lookup, []

    def counted(ref):
        calls.append(ref)
        return lookup(ref)

    monkeypatch.setattr(provider, "lookup", counted)
    with no_recovery_change(runtime, seed, version, uid):
        assert signature_list(client, uid, PROXY) == []
        assert get(client, "signature", uid, PROXY).status_code == 404
        assert request_signature(seed, version, body, etag, expected=(403,)).body["code"] == "PEOPLE_ACCESS_REVIEW_MISSING"
        pending = get(client, "signature", uid, SIGNER)
        assert pending.status_code == 200 and pending.json()["allowed_actions"] == ["query_original"]
        assert act(client, "signature", pending, PROXY).status_code == 404
        assert client.get(QUEUE, params={"kind": "refund"}, headers=auth(SIGNER)).status_code == 403
        rows = client.get(QUEUE, headers=auth(SIGNER)).json()["items"]
        assert [row["id"] for row in rows] == [uid]
        assert calls == []

    key = f"original:{uuid4()}"
    with no_business_change(runtime, seed, version):
        queried = act(client, "signature", pending, SIGNER, key=key)
        assert queried.status_code == 200 and queried.headers["Idempotency-Replayed"] == "false"
        assert queried.json()["timeline"][0]["actor_role"] == ROLE
        assert queried.json()["allowed_actions"] == ["query_original", "handoff"]
    with no_recovery_change(runtime, seed, version, uid):
        replay = act(client, "signature", pending, SIGNER, key=key)
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == queried.json()
        assert calls == [pending.json()["provider_ref"]]
        assert not runtime.authenticator.authenticate(identity_request(SIGNER)).roles
    tenant, resource = UUID(seed.world.tenant_id), UUID(uid)
    assert runtime.store.aggregate(tenant, "provider_recovery", resource).version == 1
    assert len([row for row in runtime.store.outbox(tenant) if row.aggregate_id == resource]) == 1

    # The command bus can return a receipt without entering the handler.
    # Advance the HR clock while reading the actual M07 original for that replay.
    end = seed.now + timedelta(minutes=5)
    approved(seed, "departure", {}, effective=end)
    at(runtime, seed, end - TICK)
    service = seed.service("M07", "service")
    read = service.authorize_signature_recovery

    def leave_during_read(*args, **kwargs):
        rows = read(*args, **kwargs)
        at(runtime, seed, end)
        return rows

    monkeypatch.setattr(service, "authorize_signature_recovery", leave_during_read)
    with no_recovery_change(runtime, seed, version, uid):
        denied = act(client, "signature", pending, SIGNER, key=key)
        assert runtime.people.clock() == end
        assert denied.status_code == 403 and "timeline" not in denied.text
        assert calls == [pending.json()["provider_ref"]]


@pytest.mark.parametrize("cause", ["departure", "transfer", "revoke", "scope_expiry", "training_expiry"])
def test_signature_recovery_rechecks_authority_during_lookup_and_before_replay(people, monkeypatch, cause):
    runtime, seed = people
    version, body, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, body["credential_id"], training_until=end if cause == "training_expiry" else None)
    if cause == "scope_expiry":
        other, _, _ = frozen_report(seed, instrument="0050", title="合成另一筆授權")
        approved(seed, "grant", scope(version, end))
        approved(seed, "grant", scope(other, end + timedelta(hours=1)))
    elif cause != "training_expiry":
        details = {"departure": {}, "transfer": {"roles": ["analyst_reviewer"]}, "revoke": {"role": ROLE}}
        approved(seed, cause, details[cause], effective=end)

    at(runtime, seed, end - TICK)
    uid = request_signature(seed, version, body, etag).body["id"]
    client = seed.client
    pending = get(client, "signature", uid, SIGNER)
    ref = pending.json()["provider_ref"]
    provider = seed.service("M07", "signature_provider")
    lookup, calls = provider.lookup, []

    def cross_boundary(reference):
        result = lookup(reference)
        calls.append(reference)
        if len(calls) == 2:
            at(runtime, seed, end)
        return result

    monkeypatch.setattr(provider, "lookup", cross_boundary)
    key = f"original:{uuid4()}"
    first = act(client, "signature", pending, SIGNER, key=key)
    assert first.status_code == 200
    with no_recovery_change(runtime, seed, version, uid):
        assert act(client, "signature", pending, SIGNER, key=key).headers["Idempotency-Replayed"] == "true"
        assert calls == [ref]
    if cause == "training_expiry":
        with no_business_change(runtime, seed, version):
            checked = act(client, "signature", first, SIGNER)
            assert checked.status_code == 200 and len(checked.json()["timeline"]) == 2
            assert ROLE not in runtime.authenticator.authenticate(identity_request(SIGNER)).roles
            assert request_signature(seed, version, body, etag, expected=(403,)).body["code"] == "PEOPLE_TRAINING_EXPIRED_OR_MISSING"
        assert calls == [ref, ref]
        return

    with no_recovery_change(runtime, seed, version, uid):
        attempted = act(client, "signature", first, SIGNER)
        assert runtime.people.clock() == end
        replay = act(client, "signature", pending, SIGNER, key=key)
        for response in (attempted, replay):
            assert response.status_code == (404 if cause == "scope_expiry" else 403)
            assert "timeline" not in response.text and "last_lookup" not in response.text
        assert calls == [ref, ref]
        detail = get(client, "signature", uid, SIGNER)
        if cause == "transfer":
            assert detail.json()["allowed_actions"] == [] and len(detail.json()["timeline"]) == 1
        elif cause == "scope_expiry":
            assert work(seed, SIGNER, other)["signing_block"] is None
            assert signature_list(client, uid, SIGNER) == [] and detail.status_code == 404
        else:
            assert detail.status_code == 403
