"""UX5-PEOPLE / UC-21-A. Real People HTTP handlers and SQLite, synthetic tenant policy only."""
from dataclasses import asdict, replace
from datetime import timedelta
import json
import sqlite3
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.people.policy import AccessPolicy, AccessRule
from modules.people.repository import SQLitePeopleRepository
from qa.test_ux_v4_people import CHECKER, HR, OtherTenant, approved, iso, people, staff

SALES = AccessRule("sales", "customer_followup", "customer_confidential", str(uuid4()), 3600, delegable=True)
DELIVERY = AccessRule("delivery_operator", "delivery_check", "internal", str(uuid4()), 1800)
OTHER = replace(SALES, resource=str(uuid4()))
POLICY = AccessPolicy("synthetic-scope-1", (SALES, DELIVERY, OTHER))
SUBJECT, PROXY = "analyst", "analyst-2"
MAKER = "hr-maker-checker"
DECISION = {"decision": "approve", "reason": "合成異人核准"}


@pytest.fixture
def scoped(people, tmp_path):
    runtime, seed = people
    runtime.people.repository = SQLitePeopleRepository(tmp_path / "scoped.sqlite3")
    runtime.people.clock = lambda: seed.now
    runtime.people.access_policies = {seed.world.tenant_id: POLICY}
    return runtime.people, seed


def command(seed, rule=SALES, *, delegator=None):
    details = {"role": rule.role, "purpose": rule.purpose, "classification": rule.classification,
               "resource_id": rule.resource, "valid_until": iso(seed.now + timedelta(seconds=rule.max_seconds))}
    if delegator:
        details["delegator_id"] = seed.actor(delegator)
    return {"kind": "delegate" if delegator else "grant", "policy_version": POLICY.version,
            "effective_at": iso(seed.now), "details": details, "reason": "合成限時授權",
            "evidence_id": seed.asset("synthetic scope").asset_id}


def path(seed, subject=SUBJECT):
    return f"/staff/{seed.actor(subject)}/changes"


def write(seed, actor, route, body, *, revision=1, key=None, status=201):
    headers = {"Authorization": PERSONAS_BY_KEY[actor].authorization, "Idempotency-Key": key or str(uuid4())}
    if revision is not None:
        headers["If-Match"] = f'"{revision}"'
    response = seed.client.post("/api/v1/people" + route, headers=headers, json=body)
    assert response.status_code == status, response.text
    return response


def snapshot(service, seed):
    with sqlite3.connect(service.repository.path) as db:
        events = db.execute("SELECT event_type, body FROM people_command ORDER BY sequence").fetchall()
    return service.repository.read(seed.world.tenant_id), [(kind, json.loads(row)) for kind, row in events]


def active(seed, subject=SUBJECT):
    return staff(seed, subject, subject).body["effective_access"]


def approve(seed, body, subject=SUBJECT, revision=1):
    proposal = write(seed, HR, path(seed, subject), body, revision=revision).json()
    return write(seed, CHECKER, f"/changes/{proposal['id']}/decision", DECISION, status=200).json()


@pytest.mark.parametrize("rule", [SALES, DELIVERY])
def test_exact_grant_independent_decision_receipts_and_expiry(scoped, rule):
    service, seed = scoped
    view = staff(seed, HR, SUBJECT).body
    assert view["policy"]["access_rules"] == [asdict(item) for item in POLICY.rules]
    assert view["policy"]["status"] == "TBD"
    assert "access_rules" not in staff(seed, SUBJECT, SUBJECT).body["policy"]
    body = command(seed, rule)
    key = str(uuid4())
    route = path(seed)
    write(seed, MAKER, route, body, revision=None, status=428)
    write(seed, MAKER, route, body, revision=2, status=412)
    assert snapshot(service, seed)[1] == []
    original = write(seed, MAKER, route, body, key=key)
    row = original.json()
    assert row["state"] == "requested" and row["policy_version"] == POLICY.version
    assert row["details"] == body["details"] and active(seed) == []
    assert staff(seed, CHECKER, SUBJECT).body["history"] == [row]
    replay = write(seed, MAKER, route, body, key=key)
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == row
    write(seed, MAKER, route, {**body, "details": {**body["details"], "resource_id": OTHER.resource}},
          key=key, status=409)
    write(seed, MAKER, route, body, status=412)
    decision = f"/changes/{row['id']}/decision"
    before = snapshot(service, seed)
    assert write(seed, MAKER, decision, DECISION, status=403).json()["code"] == "PEOPLE_MAKER_CHECKER"
    write(seed, CHECKER, decision, DECISION, revision=None, status=428)
    write(seed, CHECKER, decision, DECISION, revision=2, status=412)
    foreign = seed.client.post("/api/v1/people" + decision, json=DECISION, headers={
        "Authorization": "Bearer synthetic-other-hr-supervisor", "Idempotency-Key": key, "If-Match": '"1"',
    })
    assert foreign.status_code == 404
    assert service.repository.read(str(OtherTenant.tenant)).changes == {}
    assert snapshot(service, seed) == before

    saved = write(seed, CHECKER, decision, DECISION, key=key, status=200).json()
    assert saved["state"] == "approved" and saved["checker_id"] == seed.actor(CHECKER)
    assert saved["policy_version"] == POLICY.version and saved["details"] == body["details"]
    service.repository = SQLitePeopleRepository(service.repository.path)  # reopen the committed projection
    assert active(seed) == [row["id"]]
    assert write(seed, CHECKER, decision, DECISION, key=key, status=200).json() == saved
    write(seed, CHECKER, decision, DECISION, status=412)
    assert snapshot(service, seed)[1] == [("people.change_requested", row), ("people.change_approved", saved)]
    principal = PERSONAS_BY_KEY[SUBJECT].principal()
    scope = {"role": rule.role, "purpose": rule.purpose, "classification": rule.classification,
             "resource_id": rule.resource}
    assert service.has_scoped_grant(principal, **scope)
    for mismatch in ({"resource_id": OTHER.resource}, {"purpose": "other"}, {"classification": "aml_restricted"},
                     {"role": "analyst_signer"}):
        assert not service.has_scoped_grant(principal, **{**scope, **mismatch})
    assert not service.has_scoped_grant(replace(principal, tenant_id=OtherTenant.tenant), **scope)
    assert service.access_principal(principal).roles == {"analyst"}
    assert not service.recovery_access(principal).signer_resources
    assert not staff(seed, HR, SUBJECT).body["staff"]["qualification_required"]
    assert service.signing_denial(seed.world.tenant_id, seed.actor(SUBJECT), rule.resource, (), None,
                                  "analyst_report", "research_confidential", seed.now) == "PEOPLE_ROLE_OUT_OF_SCOPE"
    service.clock = lambda: seed.now + timedelta(seconds=rule.max_seconds)
    assert active(seed) == []
    assert not service.has_scoped_grant(principal, **scope)


def test_unconfigured_or_mixed_scope_is_closed_without_writes(scoped):
    service, seed = scoped
    body = command(seed)
    before = snapshot(service, seed)
    for override in ({"role": "platform_admin"}, {"role": DELIVERY.role}, {"purpose": DELIVERY.purpose},
                     {"classification": DELIVERY.classification}, {"resource_id": DELIVERY.resource},
                     {"resource_id": None}, {"resource_id": str(uuid4())},
                     {"valid_until": iso(seed.now + timedelta(hours=1, microseconds=1))},
                     {"valid_until": iso(seed.now)}):
        write(seed, HR, path(seed), {**body, "details": {**body["details"], **override}}, status=422)
    write(seed, HR, path(seed), command(seed, DELIVERY, delegator="delivery-operator"), status=422)
    write(seed, HR, path(seed), command(seed, delegator=SUBJECT), status=422)
    expired = {**body, "effective_at": iso(seed.now - timedelta(minutes=1)),
               "details": {**body["details"], "valid_until": iso(seed.now - timedelta(seconds=1))}}
    write(seed, HR, path(seed), expired, status=422)
    for version in ("unknown", None):
        stale = dict(body)
        if version:
            stale["policy_version"] = version
        else:
            del stale["policy_version"]
        write(seed, HR, path(seed), stale, status=409)
    service.access_policies.clear()
    view = staff(seed, HR, SUBJECT).body
    assert not {"grant", "delegate"}.intersection(view["allowed_changes"])
    assert view["policy"]["access_rules"] == []
    write(seed, HR, path(seed), {**body, "policy_version": view["policy"]["version"]}, status=422)
    assert snapshot(service, seed) == before


def test_policy_change_invalidates_pending_and_live_without_rewriting_receipts(scoped):
    service, seed = scoped
    live = approve(seed, command(seed))
    proposal = command(seed, DELIVERY)
    key = str(uuid4())
    pending = write(seed, HR, path(seed), proposal, revision=3, key=key).json()
    saved = snapshot(service, seed)
    assert active(seed) == [live["id"]]
    # Even a misconfigured same-version policy cannot keep a removed rule alive.
    service.access_policies[seed.world.tenant_id] = replace(POLICY, rules=(OTHER,))
    assert active(seed) == []
    route = f"/changes/{pending['id']}/decision"
    write(seed, CHECKER, route, DECISION, status=409)
    service.access_policies[seed.world.tenant_id] = replace(POLICY, version="synthetic-scope-2")
    assert active(seed) == []
    assert write(seed, CHECKER, route, DECISION, status=409).json()["code"] == "PEOPLE_POLICY_CHANGED"
    assert write(seed, HR, path(seed), proposal, revision=3, key=key).json() == pending
    assert snapshot(service, seed) == saved
    assert staff(seed, HR, SUBJECT).body["history"] == [live, pending]
    returned = write(seed, CHECKER, route, {**DECISION, "decision": "return"}, status=200).json()
    assert returned["policy_version"] == POLICY.version and returned["state"] == "returned"


def test_approval_cannot_start_at_expiry_or_by_the_beneficiary(scoped):
    service, seed = scoped
    row = write(seed, HR, path(seed, CHECKER), command(seed)).json()
    route = f"/changes/{row['id']}/decision"
    before = snapshot(service, seed)
    assert write(seed, CHECKER, route, DECISION, status=403).json()["code"] == "PEOPLE_MAKER_CHECKER"
    service.clock = lambda: seed.now + timedelta(hours=1)
    assert write(seed, MAKER, route, DECISION, status=409).json()["code"] == "PEOPLE_EXPIRED_BEFORE_APPROVAL"
    assert snapshot(service, seed) == before


def test_default_tenant_never_grants_synthetic_business_or_unknown_report(people):
    runtime, seed = people
    body = command(seed)
    del body["policy_version"]
    write(seed, HR, path(seed), body, status=422)
    body["details"].update(role="analyst_signer", purpose="analyst_report", classification="research_confidential")
    write(seed, HR, path(seed), body, status=422)
    del body["details"]["resource_id"]  # Missing input is not explicit tenant scope.
    write(seed, HR, path(seed), body, status=422)
    assert snapshot(runtime.people, seed)[1] == []
    for invalid in ({"role": "unknown"}, {"purpose": ""}, {"resource": "*"}, {"max_seconds": 0}):
        with pytest.raises(ValueError):
            replace(SALES, **invalid)


def test_delegate_requires_live_matching_direct_scope_and_cannot_revive(scoped):
    service, seed = scoped
    grant = command(seed)
    grant["details"]["valid_until"] = iso(seed.now + timedelta(minutes=30))
    source = approve(seed, grant)
    for rule in (SALES, OTHER):
        different = command(seed, rule, delegator=SUBJECT)
        if rule == OTHER:
            different["details"]["valid_until"] = grant["details"]["valid_until"]
        proposal = write(seed, HR, path(seed, PROXY), different, revision=1 if rule == SALES else 2).json()
        denied = write(seed, CHECKER, f"/changes/{proposal['id']}/decision", DECISION, status=409)
        assert denied.json()["code"] == "PEOPLE_DELEGATOR_UNAUTHORIZED"
    valid = command(seed, delegator=SUBJECT)
    valid["details"]["valid_until"] = grant["details"]["valid_until"]
    proxy = approve(seed, valid, PROXY, revision=3)
    assert active(seed) == [source["id"]] and active(seed, PROXY) == [proxy["id"]]
    issued = PERSONAS_BY_KEY[PROXY].principal()
    scope = {"role": SALES.role, "purpose": SALES.purpose, "classification": SALES.classification,
             "resource_id": SALES.resource}
    assert service.has_scoped_grant(issued, **scope)
    approved(seed, "revoke", {"role": SALES.role}, subject=SUBJECT)
    assert active(seed) == active(seed, PROXY) == []
    assert not service.has_scoped_grant(issued, **scope)
    renewed = approve(seed, grant, revision=5)
    assert active(seed) == [renewed["id"]] and active(seed, PROXY) == []
    service.clock = lambda: seed.now + timedelta(minutes=30)
    assert active(seed) == []


def test_failed_journal_insert_rolls_back_scope_and_revision(scoped):
    service, seed = scoped
    row = write(seed, HR, path(seed), command(seed)).json()
    before = snapshot(service, seed)
    # Inject an insert failure after the real repository has written its projection.
    with sqlite3.connect(service.repository.path) as db:
        db.execute("""CREATE TRIGGER fail_receipt BEFORE INSERT ON people_command
                      BEGIN SELECT RAISE(ABORT, 'synthetic journal failure'); END""")
    route = f"/changes/{row['id']}/decision"
    key = str(uuid4())
    with pytest.raises(sqlite3.IntegrityError, match="synthetic journal failure"):
        write(seed, CHECKER, route, DECISION, key=key, status=200)
    assert snapshot(service, seed) == before and active(seed) == []
    with sqlite3.connect(service.repository.path) as db:
        db.execute("DROP TRIGGER fail_receipt")
    write(seed, CHECKER, route, DECISION, key=key, status=200)
    assert active(seed) == [row["id"]] and len(snapshot(service, seed)[1]) == 2
