"""UC-01-D-E02 (G23): two customers with their own contracts or money are not merged in one step.

Business state is changed through the mounted HTTP routes. ``Desk`` and its counting helpers come
from the DEV-11 cases, the refund steps from the M14 cases. Cases that need a source outage or a
state the synthetic world cannot reach replace only the M02/M14 reader. The selection, the
assumptions and the evidence are in ux5-followup-gap-fix.md.
"""
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from modules.customer_identity_application.domain import ActorContext, DependencyUnavailableError
from modules.customer_identity_application.http import M01Controller
from modules.customer_identity_application.ports import FakeCustomerSources, SourceSnapshot
from modules.customer_identity_application.postgres_repository import _Rows
from modules.customer_identity_application.repository import StoreState
from tests.modules.contracts_entitlements.termination import notice_content
from qa.test_ux_v4_finance import approve_and_send, confirmed_callback, refund_body, send_callback
from test_ux5_profile_subflow_behavior import (
    DONE, OPERATOR, REVIEWER, SUPERVISOR, Desk, _asset, auth, effects,
)


BLOCKED, UNKNOWN = "merge_ownership_unresolved", "merge_impact_unavailable"
APPROVE = {"decision": "approve", "reason_code": "same_person_verified"}


def refused(response, status, code):
    body = response.json()
    assert (response.status_code, body.get("code")) == (status, code), (response.status_code, body.get("status"))
    return body


@pytest.fixture(scope="module")
def desk():
    """For customers without contracts. Cases with contracts bootstrap their own application."""
    return Desk()


def review(desk, case, *, actor=SUPERVISOR, version=1, key=None, **body):
    return desk.send(actor, f"/customer-merges/{case}/decision", body or APPROVE, version=version, key=key)


def records(desk, *members):
    """What each customer owns, read through the routes and from the stores that own it."""
    views = [(desk.sources(row["customer_id"]), desk.read("contract-operator", f"/contracts/{row['contract_id']}"))
             for row in members]
    state = desk.repo.snapshot()
    return views, state.customers, state.registrations, state.applications, state.identities, state.aliases


def held(desk, case, code=BLOCKED, status=409, **options):
    """The refusal leaves the case open at the same version, and moves nothing."""
    before = desk.read(SUPERVISOR, f"/customer-merges/{case}")
    stored = desk.repo.snapshot().merge_cases[desk.tenant, case]
    # Like every other M01 outage, an unavailable source writes no refusal of its own.
    with effects(desk, **({"rejected": 1} if status == 409 else {})):
        problem = refused(review(desk, case, **options), status, code)
    if status == 409:
        audit = desk.repo.snapshot().audit_events[-1]
        assert (audit.action, audit.result, audit.reason_code) == ("m01.decide_customer_merge", "rejected", code)
    assert desk.repo.snapshot().merge_cases[desk.tenant, case] == stored
    assert desk.read(SUPERVISOR, f"/customer-merges/{case}") == before
    assert (before["status"], before["version"], before["allowed_actions"]) == ("proposed", 1, ["decide_customer_merge"])
    return problem


def merged(desk, case, **options):
    """One alias, one success audit and one command receipt."""
    with effects(desk, aliases=1, **DONE):
        done = review(desk, case, **options)
    assert (done.status_code, done.json().get("status"), done.json().get("version")) == (200, "applied", 2), done.text
    audit = desk.repo.snapshot().audit_events[-1]
    assert (audit.action, audit.aggregate_id, audit.aggregate_version) == ("m01.decide_customer_merge", case, 2)
    return done.json()


def terminate(desk, member):
    path = f"/contracts/{member['contract_id']}"
    now = datetime.now(timezone.utc).isoformat()
    body = {"requested_at": now, "effective_at": now, "reason_code": "duplicate_customer", "refund_evaluation_required": True}
    notice = notice_content(member["contract_id"], body)
    body["customer_request_evidence_id"] = _asset(desk.client, member["customer_id"], f"合成終止申請 {uuid4()}", notice)["asset_id"]
    done = desk.send("contract-operator", path + "/termination", body, version=desk.read("contract-operator", path)["version"])
    assert (done.status_code, done.json()["state"]) == (200, "terminated"), done.text


def test_contracts_and_money_on_both_sides_stop_the_merge():
    desk = Desk()
    old, new = desk.onboard("member-a"), desk.onboard("member-b")
    case = desk.merge(new["customer_id"], old["customer_id"])["id"]
    before, key = records(desk, old, new), str(uuid4())
    for actor in (OPERATOR, REVIEWER, "finance-checker", "member-a"):
        with effects(desk):
            refused(review(desk, case, actor=actor), 403, "forbidden")
    with effects(desk, rejected=1):
        refused(review(desk, case, version=9), 412, "stale_version")
    # The same command stays refused. The refusal is not stored as its result.
    for _ in range(2):
        problem = held(desk, case, key=key)
    # The reviewer may not read M14. The refusal says what to settle, not whose it is or how much.
    assert "歸屬" in problem["detail"]
    assert not any(str(value) in str(problem) for row in (old, new) for value in row.values())
    assert records(desk, old, new) == before

    # Different people can still be told apart, once, and both keep what they own.
    reject = {"decision": "reject", "reason_code": "different_people"}
    with effects(desk, **DONE):
        done = review(desk, case, key=str(uuid4()), **reject)
    assert (done.json()["status"], done.json()["version"]) == ("rejected", 2), done.text
    assert records(desk, old, new) == before


def test_the_same_case_is_merged_after_one_side_is_settled():
    """The contract and finance staff settle one side with their own commands. No override exists in M01."""
    desk = Desk()
    old, new = desk.onboard("member-a"), desk.onboard("member-b")
    case, key = desk.merge(new["customer_id"], old["customer_id"])["id"], str(uuid4())
    held(desk, case, key=key)
    terminate(desk, new)
    # The contract has ended, but the money received for it is still kept under the new customer.
    held(desk, case, key=key)
    _, refund, _ = approve_and_send(desk.seeder, refund_body(desk.seeder, new, 36000, unearned="34285.71", tax="1714.29"))
    held(desk, case, key=key)
    send_callback(desk.seeder, confirmed_callback(desk.seeder, refund, 36000)[0])
    before = records(desk, old, new)
    assert {row["state"] for row in before[0][1][0]["finance"]} <= {"refunded", "confirmed", "accounting_adjusted"}

    first = merged(desk, case, key=key)
    with effects(desk):
        assert review(desk, case, key=key).json() == first
    with effects(desk, rejected=1):
        refused(review(desk, case, version=2), 409, "merge_case_already_decided")
    # The old ID leads to the surviving customer. What was signed and paid is not renumbered.
    assert desk.customer(new["customer_id"])["id"] == old["customer_id"]
    after = records(desk, old, new)
    assert [contract for _, contract in after[0]] == [contract for _, contract in before[0]]
    # Both IDs now show the whole person: every contract and payment of the two records.
    shown = {row["contract_id"] for row in after[0][0][0]["contracts"]}
    assert shown == {old["contract_id"], new["contract_id"]} and after[0][0][0] == after[0][1][0]
    assert len(after[0][0][0]["finance"]) == len(before[0][0][0]["finance"]) + len(before[0][1][0]["finance"])
    assert after[0][1][1]["customer_id"] == new["customer_id"]
    assert after[2:5] == before[2:5]


def test_an_earlier_merge_does_not_hide_a_contract():
    desk = Desk()
    old, new = desk.onboard("member-a"), desk.onboard("member-b")
    empty, other = desk.signup().customer, desk.signup().customer
    # Only one side owns anything, so these two are ordinary duplicates.
    merged(desk, desk.merge(new["customer_id"], empty)["id"])
    merged(desk, desk.merge(other, old["customer_id"])["id"])
    # Neither the surviving record nor the merged one owns a contract itself. The people behind them do.
    held(desk, desk.merge(empty, old["customer_id"])["id"])
    held(desk, desk.merge(empty, other)["id"])


def test_the_mounted_application_reads_contracts_and_money_itself():
    """No source is replaced here. ``create_app`` alone decides whether an ordinary merge can finish."""
    desk = Desk()
    old, new, case = pair(desk)
    for customer in (old, new):
        view = {row["source"]: row for row in desk.read("internal-auditor", f"/customers/{customer}/360")["sources"]}
        assert [(view[name]["source_status"], view[name]["items"]) for name in ("contracts", "finance")] == [
            ("available", [])] * 2
    merged(desk, case)
    # The answer comes from M02 and M14: without either module the next merge is held.
    for module in ("M02", "M14"):
        _, _, case = pair(desk)
        binding = desk.world.modules.pop(module)
        held(desk, case, UNKNOWN, 503)
        desk.world.modules[module] = binding
        merged(desk, case)


@pytest.fixture
def sources(desk, monkeypatch):
    """Replaces what M02 and M14 report. Unset customers own nothing."""
    class Sources(FakeCustomerSources):
        reads = 0

        def snapshots(self, tenant_id, customer_id):
            self.reads += 1
            return super().snapshots(tenant_id, customer_id) or report()

    fake = Sources()
    monkeypatch.setattr(desk.world.service("M01", "service"), "customer_sources", fake)
    return fake


def report(contracts=(), finance=()):
    return [SourceSnapshot("contracts", "available", None, [{"contract_id": str(uuid4()), "state": state} for state in contracts]),
            SourceSnapshot("finance", "available", None, [{"kind": kind, "state": state} for kind, state in finance])]


def pair(desk):
    old, new = desk.signup().customer, desk.signup().customer
    return old, new, desk.merge(new, old)["id"]


@pytest.mark.parametrize("kind, state, settled", [
    *(("contract", state, False) for state in ("pending_company_acceptance", "accepted", "effective", "suspended")),
    *(("contract", state, True) for state in ("expired", "terminated")),
    *(("payment", state, False) for state in ("pending", "authorized", "paid", "disputed")),
    *(("payment", state, True) for state in ("failed", "refunded")),
    *(("refund", state, False) for state in ("approval_pending", "approved", "submitted", "failed", "reconciliation_required")),
    *(("refund", state, True) for state in ("confirmed", "accounting_adjusted", "closed", "rejected")),
    ("contract", "a_state_added_later", False), ("a_record_added_later", "paid", False),
])
def test_only_settled_records_leave_a_side_free(desk, sources, kind, state, settled):
    old, new, case = pair(desk)
    # Contracts on one side and money on the other are two owners as well.
    sources.set(desk.tenant, old, report(contracts=["effective"]))
    sources.set(desk.tenant, new, report(contracts=[state]) if kind == "contract" else report(finance=[(kind, state)]))
    (merged if settled else held)(desk, case)


def outage(*_):
    raise DependencyUnavailableError("synthetic outage")


@pytest.mark.parametrize("answer", [
    [],
    report()[:1],
    report()[1:],
    [SourceSnapshot("contracts", "degraded", None, None, "PROFILE_SOURCE_UNAVAILABLE"), report()[1]],
    [report()[0], SourceSnapshot("finance", "stale", None, [], "PROFILE_SOURCE_STALE")],
    outage,
], ids=["nothing", "no-finance", "no-contracts", "contracts-degraded", "finance-stale", "timeout"])
def test_an_unknown_impact_is_not_an_empty_one(desk, sources, monkeypatch, answer):
    _, _, case = pair(desk)
    key, working = str(uuid4()), sources.snapshots
    monkeypatch.setattr(sources, "snapshots", answer if callable(answer) else lambda *_: answer)
    problem = held(desk, case, UNKNOWN, 503, key=key)
    assert problem["retryable"] is True
    # Once the source answers, the same command is accepted once. Its replay needs no source.
    monkeypatch.setattr(sources, "snapshots", working)
    first = merged(desk, case, key=key)
    monkeypatch.setattr(sources, "snapshots", outage)
    with effects(desk):
        assert review(desk, case, key=key).json() == first


def test_the_outage_is_not_reported_as_an_identity_provider_failure(desk, sources, monkeypatch):
    _, _, case = pair(desk)
    monkeypatch.setattr(sources, "snapshots", outage)
    actor = desk.runtime.base_authenticator._principals[auth(SUPERVISOR)["Authorization"]]
    controller = M01Controller(desk.world.service("M01", "service"))
    context = ActorContext(desk.tenant, str(actor.actor_id), actor.roles, principal_type="staff")
    result = controller.handle("decide_customer_merge", context, body=APPROVE, path={"merge_case_id": case},
                               headers={"Idempotency-Key": str(uuid4()), "If-Match": '"1"'})
    assert (result.status, result.body["code"]) == (503, UNKNOWN)
    assert controller.telemetry.snapshot().dependency_failures == {"customer_sources": 1}


@pytest.mark.parametrize("decision", ["reject", "request_changes"])
def test_other_decisions_do_not_depend_on_the_sources(desk, sources, monkeypatch, decision):
    _, _, case = pair(desk)
    monkeypatch.setattr(sources, "snapshots", outage)
    with effects(desk, **DONE):
        done = review(desk, case, decision=decision, reason_code="synthetic_review").json()
    assert done["status"] == {"reject": "rejected", "request_changes": "evidence_requested"}[decision]


def test_a_merge_finished_during_the_check_is_checked_too(desk, sources, monkeypatch):
    old, new, case = pair(desk)
    late = desk.signup().customer
    other = desk.merge(late, new)["id"]
    sources.set(desk.tenant, old, report(contracts=["effective"]))
    sources.set(desk.tenant, late, report(contracts=["effective"]))
    working, pending = sources.snapshots, [other]

    def interrupted(*args):
        if pending:
            merged(desk, pending.pop())
        return working(*args)

    monkeypatch.setattr(sources, "snapshots", interrupted)
    # The late customer joined this side after the check began, so nobody has looked at it yet.
    refused(review(desk, case), 503, UNKNOWN)
    assert not pending and desk.customer(new)["status"] == "prospect"
    held(desk, case)


def test_postgres_rows_follow_the_same_links():
    """Decodes alias rows with the PostgreSQL adapter. Only the database itself is replaced."""
    tenant, (a, b, c, d, e) = str(uuid4()), (str(uuid4()) for _ in range(5))
    rows = [{"tenant_id": UUID(tenant), "alias_customer_id": UUID(alias), "surviving_customer_id": UUID(survivor)}
            for alias, survivor in ((a, b), (b, c), (d, e))]
    database = SimpleNamespace(execute=lambda query, args: rows)
    stored = StoreState()
    stored.aliases = _Rows(database, tenant, "", "alias_customer_id", lambda row: row["surviving_customer_id"])
    for customer in (a, b, c):
        assert stored.linked_customers(tenant, customer) == {a, b, c}
    assert stored.linked_customers(tenant, d) == {d, e}
    assert stored.linked_customers(str(uuid4()), a) == {a}
