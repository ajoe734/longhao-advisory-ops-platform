"""UC-21-F capabilities through the existing test-only router and real command path."""
from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from test_ux5_vendor_http import BEGIN, CHECK, Case, Http, catalog, http, problem  # noqa: F401


def actions(api, status, *expected, who="owner"):
    lookups = api.case.provider.lookups.copy()
    view = api.read(who=who)  # Http.read also compares aggregate, receipts, audits and outbox.
    assert view["status"] == status
    assert view["allowed_actions"] == list(expected)
    assert api.case.provider.lookups == lookups
    return view


def test_initial_http_actions(http):
    view = http.read()
    assert (view["status"], view["version"]) == ("new", 0)
    assert view["allowed_actions"] == ["submit"]
    assert http.read(who="checker")["allowed_actions"] == []
    assert view == http.case.view()


def test_eligibility_does_not_probe_command_access(http, monkeypatch):
    target = http.approve()
    provider = http.case.provider
    allowed = provider.allowed

    def eligible_only(actor, uid, action):
        assert action == "eligible"
        return allowed(actor, uid, action)

    monkeypatch.setattr(provider, "allowed", eligible_only)
    assert http.read(target) is True


def test_reassessment_withdrawn_during_read_cannot_offer_duplicate_submit(http, monkeypatch):
    http.submit()
    provider = http.case.provider
    prior = provider.terms
    provider.evaluate()
    actions(http, "review_required", "submit")
    scope = provider.scope
    reads = 0

    def withdraw(*args):
        nonlocal reads
        reads += 1
        if reads == 2:
            provider.terms = prior
        return scope(*args)

    monkeypatch.setattr(provider, "scope", withdraw)
    view = actions(http, "review_required")
    assert reads >= 2
    http.reject({"action": "submit", "scope_digest": view["scope_digest"]}, 409, "VENDOR_ALREADY_SUBMITTED")
    actions(http, "review", "approve", who="checker")


def test_missing_terms_then_independent_review_and_drift(http):
    case = http.case
    case.provider.evaluate(incident=None)
    case.grant(case.owner, "approve")
    http.submit("pending")
    assert actions(http, "pending")["missing"] == ["incident"]
    actions(http, "pending", who="checker")
    case.provider.evaluate()
    assert actions(http, "review_required", "submit")["target"] is None
    http.submit()
    actions(http, "review")
    target = actions(http, "review", "approve", who="checker")["target"]
    http.act({"action": "approve", **target}, "approved", who="checker")
    actions(http, "approved", "begin_exit")
    actions(http, "approved", who="checker")
    assert http.read(target) is True
    case.provider.grants.remove((case.owner, case.uid, "begin_exit"))
    assert http.read(target) is True
    actions(http, "approved")
    http.reject(BEGIN, 403, "VENDOR_ACCESS_DENIED")
    case.grant(case.owner, "begin_exit")
    case.provider.source = replace(case.provider.source, version=2, cost="2100.00")
    case.provider.evaluate()
    assert http.read(target) is False
    # What was approved before can still exit while the wider scope waits.
    assert actions(http, "review_required", "submit", "begin_exit")["target"] is None
    actions(http, "review_required", who="checker")
    http.submit()
    assert actions(http, "review", "approve", who="checker")["target"]["revision"] == 3


@pytest.mark.parametrize("same", ["maker", "assessor", "maker_and_assessor"])
def test_all_three_participants_must_be_distinct(http, same):
    case = http.case
    if same == "maker_and_assessor":
        case.provider.evaluate(assessor_id=case.owner.actor_id)
    else:
        actor_id = case.owner.actor_id if same == "maker" else case.provider.terms.assessor_id
        checker = replace(case.checker, actor_id=actor_id)
        http.auth._principals["checker"] = checker
        case.grant(checker, "view", "approve")
    http.submit()
    target = actions(http, "review", who="checker")["target"]
    http.reject({"action": "approve", **target}, 403, "VENDOR_INDEPENDENT_APPROVAL_REQUIRED", who="checker")


@pytest.mark.parametrize("change,code", [
    ("same_version", "VENDOR_SCOPE_VERSION_CONFLICT"),
    ("reuse", "VENDOR_ASSESSMENT_REUSED"),
    ("misbound", "VENDOR_ASSESSMENT_MISMATCH"),
])
def test_drift_does_not_offer_an_invalid_resubmission(http, change, code):
    provider = http.case.provider
    http.submit()
    if change == "reuse":
        provider.terms = replace(provider.terms, data_use=False)
    else:
        provider.source = replace(provider.source, version=2 if change == "misbound" else 1, cost="1.00")
        if change == "same_version":
            provider.evaluate()
    view = actions(http, "review_required")
    actions(http, "review_required", who="checker")
    http.reject({"action": "submit", "scope_digest": view["scope_digest"]},
                412 if change == "same_version" else 409, code)


def test_tenant_case_and_current_grant_even_for_replay(http):
    case = http.case
    foreign = replace(case.owner, tenant_id=uuid4())
    http.auth._principals["foreign"] = foreign
    http.read(who="foreign", error=(403, "VENDOR_ACCESS_DENIED"))
    case.grant(foreign, "view", "submit")
    http.read(who="foreign", error=(404, "VENDOR_NOT_FOUND"))
    body = {"action": "submit", "scope_digest": actions(http, "new", "submit")["scope_digest"]}
    http.reject({**body, "allowed_actions": ["submit"]}, 422, "VENDOR_INPUT_INVALID")
    case.provider.grants.remove((case.owner, case.uid, "submit"))
    case.provider.grants.add((case.owner, uuid4(), "submit"))
    actions(http, "new")
    http.reject(body, 403, "VENDOR_ACCESS_DENIED")
    case.grant(case.owner, "submit")
    key = str(uuid4())
    original = http.act(body, "review", key=key)
    http.replay(original)
    case.provider.grants.remove((case.owner, case.uid, "submit"))
    http.reject(body, 403, "VENDOR_ACCESS_DENIED", version=0, key=key)
    actions(http, "review")


def test_unknown_exit_only_reads_original_unresolved_operations(http):
    case = http.case
    http.approve()
    http.act(BEGIN, "exiting")
    data, account = actions(http, "exiting", "check_exit")["remaining"]
    operations = [UUID(op["operation_id"]) for op in (data, account)]
    case.observe(data, "returned")
    case.provider.receipts[operations[1]] = TimeoutError()
    original = http.act(CHECK, "exiting")
    http.replay(original)
    missing, = actions(http, "exiting", "check_exit")["remaining"]
    assert missing["operation_id"] == account["operation_id"]
    assert missing["observations"][-1]["outcome"] == "unknown"
    case.provider.grants.remove((case.owner, case.uid, "check_exit"))
    actions(http, "exiting")
    http.reject(CHECK, 403, "VENDOR_ACCESS_DENIED")
    case.grant(case.owner, "check_exit")
    case.observe(account, "revoked")
    http.act(CHECK, "exited")
    http.replay(original)
    assert actions(http, "exited")["remaining"] == []
    assert case.provider.lookups == [(case.tenant, case.uid, op) for op in operations + operations[1:]]


@pytest.mark.parametrize("grant", ["view", "approve"])
def test_revocation_during_capability_read(http, monkeypatch, grant):
    http.submit()
    case = http.case
    allowed = case.provider.allowed

    def revoke(actor, uid, action):
        result = allowed(actor, uid, action)
        if action == "approve":
            case.provider.grants.discard((actor, uid, grant))
        return result

    monkeypatch.setattr(case.provider, "allowed", revoke)
    if grant == "view":
        http.read(who="checker", error=(403, "VENDOR_ACCESS_DENIED"))
    else:
        actions(http, "review", who="checker")


@pytest.mark.parametrize("action", ["submit", "approve", "begin_exit"])
def test_grant_revoked_when_assessment_is_rechecked(http, monkeypatch, action):
    case = http.case
    if action == "approve":
        http.submit()
    elif action == "begin_exit":
        http.approve()
    who = "checker" if action == "approve" else "owner"
    actor = http.auth._principals[who]
    status = {"submit": "new", "approve": "review", "begin_exit": "approved"}[action]
    actions(http, status, action, who=who)
    assessment = case.provider.assessment
    reads = 0

    def revoke(*args):
        nonlocal reads
        reads += 1
        if reads == 2:
            case.provider.grants.remove((actor, case.uid, action))
        return assessment(*args)

    monkeypatch.setattr(case.provider, "assessment", revoke)
    actions(http, status, who=who)
    assert reads >= 2


@pytest.mark.parametrize("change", ["scope", "assessment", "version"])
def test_change_during_capability_read(http, monkeypatch, change):
    case = http.case
    http.submit()
    target = http.read()["target"]
    allowed = case.provider.allowed
    changed = False

    def advance(actor, uid, action):
        nonlocal changed
        if action == "approve" and not changed:
            changed = True
            if change == "scope":
                case.provider.source = replace(case.provider.source, version=2)
            elif change == "assessment":
                case.provider.evaluate(incident=False)
            else:
                case.act("approve", **target)  # Real concurrent writer, no direct store mutation.
        return allowed(actor, uid, action)

    monkeypatch.setattr(case.provider, "allowed", advance)
    if change == "version":
        response = http.client.get(http.path, headers={"Authorization": "checker"})
        problem(response, 412, "STALE_AGGREGATE_VERSION")
        assert case.record().version == len(case.store.outbox()) == len(case.store.audits()) == 2
        actions(http, "approved", who="checker")
    elif change == "scope":
        http.read(who="checker", error=(412, "VENDOR_SCOPE_CHANGED"))
    else:
        assert actions(http, "review_required", who="checker")["target"] is None
    assert changed


def update_fixture(case, change):
    """Change synthetic inputs only. No HTTP response or aggregate is patched."""
    provider = case.provider
    if change == "renew":
        provider.source = replace(provider.source, version=2, cost="2100.00")
        provider.evaluate()
    elif change == "revoke_submit":
        provider.grants.remove((case.owner, case.uid, "submit"))
    elif change == "revoke_begin_exit":
        provider.grants.remove((case.owner, case.uid, "begin_exit"))
    elif change in ("data", "access"):
        item, = [op for op in case.record().state["obligations"] if op["kind"] == change]
        case.observe(item, "returned" if change == "data" else "revoked")
    elif change != "lookups":
        raise ValueError(change)
    return [str(operation) for _, _, operation in provider.lookups]


if __name__ == "__main__":
    # Pipe the built admin's requests through TestClient without a listening socket.
    import json
    import sys
    from pathlib import Path
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as tmp:
        case = Case(catalog.__wrapped__(Path(tmp)))
        api = Http(case)
        assessor = replace(case.checker, actor_id=case.provider.terms.assessor_id)
        api.auth._principals["assessor"] = assessor
        case.grant(assessor, "view", "approve")
        case.grant(case.owner, "approve")
        print(json.dumps({"id": str(case.uid), "actors": [
            {"key": key, "actor_id": str(actor.actor_id), "actor_type": actor.actor_type,
             "label": key, "group": "合成", "roles": sorted(actor.roles), "authorization": key}
            for key, actor in api.auth._principals.items()
        ]}))
        with api.client:
            for line in sys.stdin:
                request = json.loads(line)
                if "fixture" in request:
                    print(json.dumps(update_fixture(case, request["fixture"])))
                    continue
                reply = api.client.request(**request)
                print(json.dumps({"status": reply.status_code, "headers": dict(reply.headers), "body": reply.text}))
        assert not case.provider.external_actions
