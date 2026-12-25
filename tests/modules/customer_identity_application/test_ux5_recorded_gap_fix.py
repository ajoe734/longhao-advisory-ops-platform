"""UC-01-D-E01 (G19): no new application starts while the identity is still in question.

Business state is changed through the mounted HTTP routes. ``Desk`` and its counting helpers come
from the DEV-11 cases. The selection, the assumptions and the evidence are in ux5-recorded-gap-fix.md.
"""
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from modules.customer_identity_application.postgres_repository import _Rows, _UnitOfWork
from modules.customer_identity_application.repository import StoreState
from test_ux5_profile_subflow_behavior import (
    DONE, OPERATOR, REVIEWER, SUPERVISOR, Desk, _asset, effects, suspected,
)


HELD = "identity_review_pending"


def refused(response, status, code):
    body = response.json()
    assert (response.status_code, body.get("code")) == (status, code), (response.status_code, body.get("state"))
    return body


@pytest.fixture(scope="module")
def desk():
    return Desk()


def pair(desk):
    """A known customer, then a new website account that shares its phone number."""
    phone = f"+{next(desk.phones)}"
    old, new = desk.arrive(phone=phone), desk.arrive(phone=phone)
    return old, new, suspected(desk, new)


def apply(desk, customer, *, actor=OPERATOR, key=None, package=None, touch=None):
    return desk.send(actor, "/applications", {
        "customer_id": customer, "package_version_id": package or str(uuid4()), "intent": "new",
        "acquisition_touch_ref": touch or "synthetic:application",
        "service_selections": [{"service_code": "RESEARCH_ACCESS", "offer_version": "synthetic-v1", "quantity": 1,
                                "billing_interval": "year", "quoted_price": {"amount": "1000.00", "currency": "TWD"},
                                "tax_mapping_version": "tax-2026"}],
    }, key=key)


def held(desk, customer, **options):
    """The refusal writes one rejection audit and nothing else, and the action is not offered."""
    before = desk.customer(customer)
    with effects(desk, rejected=1):
        problem = refused(apply(desk, customer, **options), 409, HELD)
    audit = desk.repo.snapshot().audit_events[-1]
    assert (audit.action, audit.result, audit.reason_code) == ("m01.create_application", "rejected", HELD)
    assert desk.customer(customer) == before and "create_application" not in before["allowed_actions"]
    return problem


def opened(desk, customer, **options):
    """One application, one event, one success audit and one command receipt."""
    before = desk.customer(customer)
    assert "create_application" in before["allowed_actions"]
    with effects(desk, applications=1, outbox=1, **DONE):
        response = apply(desk, customer, **options)
    assert response.status_code == 201, response.text
    assert (response.json()["state"], response.json()["version"]) == ("draft", 1)
    audit = desk.repo.snapshot().audit_events[-1]
    assert (audit.action, audit.aggregate_id, audit.aggregate_version) == (
        "m01.create_application", response.json()["id"], 1)
    after = desk.customer(customer)
    assert (after["status"], after["version"]) == ("applicant", before["version"] + (before["status"] == "prospect"))
    return response.json()


def test_a_suspected_account_waits_and_the_known_customer_does_not(desk):
    old, new, case = pair(desk)
    receipts = desk.stored(old.rid), desk.stored(new.rid)
    key, package = str(uuid4()), str(uuid4())
    for _ in range(2):
        problem = held(desk, new.customer, key=key, package=package)
    # The refusal says why, and nothing about the other person or the review case.
    assert "身分待釐清" in problem["detail"]
    assert old.customer not in str(problem) and case not in str(problem)
    # A stranger who types a known phone number cannot stop the known customer.
    opened(desk, old.customer)

    with effects(desk, **DONE):
        assert desk.decide(case, "reject").json()["status"] == "rejected"
    # The refused command was never stored as done, so the same command now succeeds once.
    first = opened(desk, new.customer, key=key, package=package)
    with effects(desk):
        assert apply(desk, new.customer, key=key, package=package).json() == first
    # The two submissions were neither rewritten nor moved.
    assert (desk.stored(old.rid), desk.stored(new.rid)) == receipts


def test_asking_for_evidence_does_not_answer_the_question(desk):
    old, new, first = pair(desk)
    with effects(desk, **DONE):
        assert desk.decide(first, "request_changes").status_code == 200
    held(desk, new.customer)
    asked = desk.repo.snapshot().merge_cases[desk.tenant, first]
    # The first case is closed. Its reviewer cannot turn it into a conclusion afterwards.
    with effects(desk, rejected=1):
        refused(desk.decide(first, "approve", version=2), 409, "merge_case_already_decided")
    held(desk, new.customer)

    second = desk.merge(new.customer, old.customer)["id"]
    held(desk, new.customer)
    with effects(desk):
        refused(desk.decide(second, "reject", actor=OPERATOR), 403, "forbidden")
        refused(desk.decide(second, "reject", actor=REVIEWER), 403, "forbidden")
    with effects(desk, rejected=1):
        refused(desk.decide(second, "reject", version=9), 412, "stale_version")
    held(desk, new.customer)

    key = str(uuid4())
    with effects(desk, **DONE):
        done = desk.send(SUPERVISOR, f"/customer-merges/{second}/decision",
                         {"decision": "reject", "reason_code": "different_people"}, version=1, key=key)
    assert (done.json()["status"], done.json()["version"]) == ("rejected", 2), done.text
    opened(desk, new.customer)
    # Both cases keep their own evidence, reviewer and version.
    cases = desk.repo.snapshot().merge_cases
    assert cases[desk.tenant, first] == asked and asked.version == 2
    assert cases[desk.tenant, second].evidence_asset_ids != asked.evidence_asset_ids

    # New evidence reopens the question. The earlier conclusion is not reused for it,
    # and repeating the earlier decision does not answer the new case.
    third = desk.merge(new.customer, old.customer)["id"]
    assert third not in {first, second}
    with effects(desk):
        assert desk.send(SUPERVISOR, f"/customer-merges/{second}/decision",
                         {"decision": "reject", "reason_code": "different_people"}, version=1, key=key).json() == done.json()
    held(desk, new.customer)


def test_a_confirmed_duplicate_continues_only_on_the_surviving_customer(desk):
    old, new, case = pair(desk)
    held(desk, new.customer)
    desk.merge(new.customer, old.customer)  # The shared phone alone cannot be approved.
    with effects(desk, aliases=1, **DONE):
        assert desk.decide(case, "approve", version=2).json()["status"] == "applied"
    with effects(desk, rejected=1):
        refused(apply(desk, new.customer), 409, "customer_merged")
    opened(desk, old.customer)


def test_turning_the_pair_around_does_not_release_the_new_account(desk):
    old, new, case = pair(desk)
    assert desk.decide(case, "request_changes").status_code == 200
    reverse = desk.merge(old.customer, new.customer)["id"]
    held(desk, new.customer)
    held(desk, old.customer)
    assert desk.decide(reverse, "reject").status_code == 200
    opened(desk, new.customer)
    opened(desk, old.customer)


def test_every_pair_of_the_account_has_to_be_decided(desk):
    phone, email = f"+{next(desk.phones)}", f"{uuid4()}@example.invalid"
    desk.arrive(phone=phone), desk.arrive(email=email)
    new = desk.arrive(phone=phone, email=email)
    first, second = desk.receipt(new.rid)["duplicate_review_case_ids"]
    assert desk.decide(first, "reject").status_code == 200
    held(desk, new.customer)
    assert desk.decide(second, "reject").status_code == 200
    opened(desk, new.customer)


def test_an_earlier_application_is_kept_but_cannot_absorb_a_new_one(desk):
    old, new = desk.signup(), desk.signup()
    key, package = str(uuid4()), str(uuid4())
    draft = opened(desk, new.customer, key=key, package=package, touch="synthetic:first")
    case = desk.merge(new.customer, old.customer)["id"]
    stored = desk.repo.snapshot().applications[desk.tenant, draft["id"]]
    # A new command for the same package used to return the draft and add its marketing source.
    held(desk, new.customer, package=package, touch="synthetic:second")
    assert desk.repo.snapshot().applications[desk.tenant, draft["id"]] == stored
    # Repeating the original command still returns the original answer.
    with effects(desk):
        assert apply(desk, new.customer, key=key, package=package, touch="synthetic:first").json() == draft
    # The customer can still cancel it.
    with effects(desk, **DONE):
        done = desk.send(OPERATOR, f"/applications/{draft['id']}/withdrawal", {"reason_code": "customer_cancelled"}, version=1)
    assert done.json()["state"] == "withdrawn", done.text
    assert desk.decide(case, "reject").status_code == 200
    opened(desk, new.customer, package=package)


def test_members_and_other_roles_cannot_go_around_the_hold():
    desk = Desk()
    member = desk.onboard("member-a")
    other = desk.signup().customer
    case = desk.merge(member["customer_id"], other)["id"]
    for actor in ("sales", REVIEWER, SUPERVISOR):
        with effects(desk):
            refused(apply(desk, member["customer_id"], actor=actor), 403, "forbidden")
    held(desk, member["customer_id"], actor="member-a")

    # The member checkout uses the same command, so it stops as well and keeps no selection.
    checkout = {"plan_id": "standard_member"}
    records = desk.world.service("M02", "subscriptions").records
    before, key = dict(records), str(uuid4())
    with effects(desk, rejected=1):
        refused(desk.send("member-a", "/subscriptions/applications", checkout, key=key), 409, HELD)
    assert records == before
    assert desk.decide(case, "reject").status_code == 200
    with effects(desk, applications=1, outbox=1, **DONE):
        done = desk.send("member-a", "/subscriptions/applications", checkout, key=key)
    assert done.status_code == 201, done.text


def test_a_proposer_cannot_use_the_code_reserved_for_an_evidence_request(desk):
    old, new = desk.signup(), desk.signup()
    evidence = _asset(desk.client, new.customer, "合成本人驗證", f"合成證據 {uuid4()}")["asset_id"]
    with effects(desk):
        refused(desk.send(OPERATOR, "/customer-merges", {
            "source_customer_id": new.customer, "target_customer_id": old.customer,
            "evidence_asset_ids": [evidence], "reason_code": "request_changes:synthetic",
        }), 422, "validation_failed")


def test_postgres_rows_give_the_same_answer(desk):
    """Encodes and decodes with the PostgreSQL adapter. Only the database itself is replaced."""
    waiting = pair(desk)
    asked = pair(desk)
    assert desk.decide(asked[2], "request_changes").status_code == 200
    cleared = pair(desk)
    assert desk.decide(cleared[2], "request_changes").status_code == 200
    assert desk.decide(desk.merge(cleared[1].customer, cleared[0].customer)["id"], "reject").status_code == 200
    memory = desk.repo.snapshot()
    tables = {"customer.merge_case": [], "customer.merge_case_evidence": [], "customer.merge_case_statement": [],
              "customer.customer_alias": []}
    writer = SimpleNamespace(
        merge_cases=SimpleNamespace(changes=lambda: [(None, case) for case in memory.merge_cases.values()]),
        _insert=lambda table, row: tables[table].append({"tenant_id": desk.tenant, **row}),
    )
    _UnitOfWork._merges(writer)

    class Database:
        def execute(self, query, args):
            if "merge_case_evidence" in str(query):
                rows = [row for row in tables["customer.merge_case_evidence"] if row["merge_case_id"] == args[1]]
                return SimpleNamespace(fetchall=lambda: rows)
            if "merge_case_statement" in str(query):
                return [{field: value for field, value in row.items() if field not in {"tenant_id", "merge_case_id", "ordinal"}}
                        for row in tables["customer.merge_case_statement"] if row["merge_case_id"] == args[1]]
            return [{**row, "id": UUID(row["id"]), "proposer_id": UUID(row["proposed_by"]),
                     "reviewer_id": row["reviewed_by"]} for row in tables["customer.merge_case"]]

    database = Database()
    reader = SimpleNamespace(db=database, tenant=desk.tenant)
    stored = StoreState()
    stored.merge_cases = _Rows(database, desk.tenant, "", "id", lambda row: _UnitOfWork._merge(reader, row))
    answer = stored.unresolved_identities(desk.tenant)
    assert answer == memory.unresolved_identities(desk.tenant)
    assert {case.id: case.statements for case in stored.merge_cases.values()} == {
        case.id: case.statements for case in memory.merge_cases.values()}
    assert {waiting[1].customer, asked[1].customer} <= answer
    assert not {cleared[1].customer, waiting[0].customer, asked[0].customer} & answer
    assert stored.unresolved_identities(str(uuid4())) == set()
