"""UX5-LEDGER G17: the business store goes back in time, the payment rail and the payment journal do not.

Everything runs through the mounted HTTP routes. The store is the in-memory one, so a "restore" here swaps its
contents. test_ux5_spending_postgres.py repeats the restore points on a real database copy, and
test_ux5_payment_journal.py covers separate processes.
"""
import copy
import json
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from longhao_platform.store import InMemoryAtomicStore
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import PlatformError
from modules.finance.ports import FakePaymentRail, PaymentResult
from qa.test_ux_v5_ledger import CHECKER, MAKER, PAID, desk, ok, refused  # noqa: F401

FIELDS = ("_aggregates", "_receipts", "_outbox", "_inbox", "_audits")


def backup(store):
    assert isinstance(store, InMemoryAtomicStore)
    with store._lock:
        return copy.deepcopy({name: getattr(store, name) for name in FIELDS})


def restore(store, snapshot):
    assert isinstance(store, InMemoryAtomicStore)
    with store._lock:
        for name in FIELDS:
            setattr(store, name, copy.deepcopy(snapshot[name]))


@pytest.mark.parametrize("point", ["after_result", "before_approval", "before_batch"])
def test_supplier_approval_after_store_rollback_never_submits_twice(desk, point, monkeypatch):
    """Replay with identical operation keys, body, tenant, principal, and payable."""
    store, rail = desk.runtime.store, desk.rail
    assert isinstance(rail, FakePaymentRail)
    inquiries = []
    query = rail.query

    def observe_query(tenant_id, key):
        inquiries.append(key)
        return query(tenant_id, key)

    monkeypatch.setattr(rail, "query", observe_query)
    payable = desk.approved()
    desk.answers(payable, PAID)
    batch_key, release_key = str(uuid4()), str(uuid4())
    body = {"payable_ids": [payable["payable_id"]], "planned_payment_date": "2026-04-01"}
    decision = {"decision": "approve", "reason_code": "synthetic_review"}
    snapshots = {"before_batch": backup(store)}
    batch = ok(desk.post("payment-batches", body, key=batch_key), 201)
    snapshots["before_approval"] = backup(store)
    paid = ok(desk.step("payment-batches", batch, "approval", decision, key=release_key))
    snapshots["after_result"] = backup(store)
    original_key = paid["items"][0]["instruction_key"]
    assert paid["status"] == "paid" and rail.submissions == [original_key]
    assert (desk.tenant, original_key) in rail.received
    restore(store, snapshots[point])
    assert backup(store) == snapshots[point]
    assert desk.rail is rail and len(rail.received) == len(rail.submissions) == 1
    create = desk.post("payment-batches", body, key=batch_key)
    assert create.status_code == 201 and create.json()["id"] == batch["id"]
    assert (create.headers.get("idempotency-replayed") == "true") == (point != "before_batch")
    again = desk.step("payment-batches", create.json(), "approval", decision, key=release_key)
    assert again.status_code in (200, 409)
    view = desk.get("payment-batches/" + batch["id"])
    assert view["items"][0]["payable_id"] == payable["payable_id"]
    print("G17-OBS", json.dumps({
        "point": point, "create_http": create.status_code, "release_http": again.status_code,
        "release_replayed": again.headers.get("idempotency-replayed"), "status": view["status"],
        "same_batch": view["id"] == paid["id"],
        "same_instruction": view["items"][0]["instruction_key"] == original_key,
        "submissions": len(rail.submissions), "unique_instructions_submitted": len(set(rail.submissions)),
        "queries": len(inquiries), "external_instructions": len(rail.received),
    }, sort_keys=True), flush=True)
    assert len(rail.submissions) == 1, "The original payment was accepted before restore"
    assert set(rail.received) == {(desk.tenant, original_key)}
    assert view["items"][0]["instruction_key"] == original_key
    assert view["status"] == "paid"


def test_rebatch_from_an_older_copy_even_with_fresh_command_ids(desk):
    payable = desk.approved()
    desk.answers(payable, PAID)
    old = backup(desk.runtime.store)
    paid = desk.release(payable)
    restore(desk.runtime.store, old)
    found = desk.release(payable)
    assert paid["id"] != found["id"]
    assert desk.rail.submissions == [paid["items"][0]["instruction_key"]]
    assert found["items"][0]["instruction_key"] == paid["items"][0]["instruction_key"]
    assert found["items"][0]["checks"][-1]["action"] == "inquiry"
    assert found["status"] == "paid"


@pytest.mark.parametrize("answer", [TimeoutError("lost"), PaymentResult(status="unknown"),
                                    PaymentResult(status="confirmed", reference="no-bank")])
def test_restored_approval_with_lost_or_ambiguous_result_must_inquire(desk, answer):
    payable = desk.approved()
    desk.answers(payable, answer)
    batch = ok(desk.batch(payable), 201)
    old = backup(desk.runtime.store)
    assert ok(desk.decide("payment-batches", batch))["status"] == "unknown"
    restore(desk.runtime.store, old)
    held = ok(desk.decide("payment-batches", batch))
    assert held["status"] == "unknown" and len(desk.rail.submissions) == 1
    desk.answers(payable, PAID)
    assert ok(desk.step("payment-batches", held, "inquiry"))["status"] == "paid"
    assert len(desk.rail.submissions) == 1


def test_paid_first_attempt_and_a_new_payable_in_one_rebuilt_batch(desk):
    first, second = desk.approved(), desk.approved("500.00")
    desk.answers(first, PAID)
    desk.answers(second, PAID.model_copy(update={"reference": "rail-2", "bank_line_ref": "bank-2"}))
    old = backup(desk.runtime.store)
    desk.release(first)
    restore(desk.runtime.store, old)
    found = desk.release(first, second)
    assert found["status"] == "paid"
    assert list(desk.rail.submissions) == [i["instruction_key"] for i in found["items"]]
    assert [i["checks"][-1]["action"] for i in found["items"]] == ["inquiry", "submit"]
    assert [i["bank_line_ref"] for i in found["items"]] == ["bank-1", "bank-2"]


def spending(desk):
    return desk.world.modules["M14"].services["spending"]


def lose_journal(desk):
    """The journal file is gone, as before the upgrade or after a restore of the wrong volume."""
    spending(desk).journal.path.unlink()


def reasons(batch):
    return [check["reason_code"] for check in batch["items"][0]["checks"]]


def resend(desk, batch, payable):
    return desk.step("payment-batches", batch, "resubmission", {
        "payable_id": payable["payable_id"], "reason_code": "checked", "evidence_asset_id": desk.proof()})


def test_changed_account_shows_the_account_that_was_really_paid(desk):
    payable = desk.approved()
    desk.answers(payable, PAID)
    old = backup(desk.runtime.store)
    desk.release(payable)
    restore(desk.runtime.store, old)
    desk.account(UUID(payable["voucher"]["supplier_id"]), 2, masked="****7799")
    # The old bank line stays with the old account. The new account is neither paid nor shown as paid.
    batch = ok(desk.batch(payable), 201)
    assert (batch["items"][0]["masked_account"], batch["items"][0]["supplier_version"]) == ("****1234", 1)
    found = ok(desk.decide("payment-batches", batch))
    assert (found["status"], found["items"][0]["bank_line_ref"]) == ("paid", "bank-1")
    assert found["items"][0]["checks"][-1]["action"] == "inquiry" and len(desk.rail.submissions) == 1


def test_replaying_an_already_paid_explicit_resend_is_lookup_only(desk):
    payable = desk.approved()
    desk.answers(payable, PaymentResult(status="not_executed"))
    denied = desk.release(payable)
    body = {"payable_id": payable["payable_id"], "reason_code": "rail_no_action", "evidence_asset_id": desk.proof()}
    old = backup(desk.runtime.store)
    desk.answers(payable, PAID)
    paid = ok(desk.step("payment-batches", denied, "resubmission", body))
    assert paid["status"] == "paid" and len(desk.rail.submissions) == 2
    restore(desk.runtime.store, old)
    found = ok(desk.step("payment-batches", denied, "resubmission", body))
    assert found["status"] == "paid" and len(desk.rail.submissions) == 2
    assert found["items"][0]["checks"][-1]["action"] == "inquiry"


def test_post_restore_before_approval_cannot_repeat_a_nonexecution_without_proof(desk):
    payable = desk.approved()
    desk.answers(payable, PaymentResult(status="not_executed"))
    batch = ok(desk.batch(payable), 201)
    old = backup(desk.runtime.store)
    assert ok(desk.decide("payment-batches", batch))["status"] == "repair_required"
    restore(desk.runtime.store, old)
    found = ok(desk.decide("payment-batches", batch))
    assert found["status"] == "repair_required"
    assert len(desk.rail.submissions) == 1


def test_return_and_failed_release_both_permit_new_distinct_instruction(desk):
    payable = desk.approved()
    first = ok(desk.batch(payable), 201)
    ok(desk.decide("payment-batches", first, "return"))
    desk.answers(payable, PaymentResult(status="failed", reference="rejected"))
    failed = desk.release(payable)
    assert failed["status"] == "repair_required"
    desk.answers(payable, PAID)
    paid = desk.release(payable)
    assert paid["status"] == "paid"
    assert len({x["items"][0]["instruction_key"] for x in (first, failed, paid)}) == 3
    assert len(desk.rail.submissions) == 2


def test_an_overtaking_inquiry_cannot_authorize_a_second_transfer(desk, monkeypatch):
    payable = desk.approved()
    batch = ok(desk.batch(payable), 201)
    service = desk.world.modules["M14"].services["spending"]
    original = desk.rail.submit
    observed = []
    racing = False
    proof = desk.proof()
    uid = UUID(batch["id"])

    def delayed_submit(*args):
        nonlocal racing
        if not racing:
            racing = True
            inquiry = service.execute(PERSONAS_BY_KEY[MAKER].principal(), "query_payment_batch", {}, uid=uid,
                                      expected_version=batch["version"] + 1, key=str(uuid4()))
            assert inquiry.response["items"][0]["status"] == "not_executed"
            try:
                retried = service.execute(PERSONAS_BY_KEY[CHECKER].principal(), "resend_supplier_payment", {
                    "payable_id": payable["payable_id"], "evidence_asset_id": proof, "reason_code": "checked"},
                    uid=uid, expected_version=inquiry.version, key=str(uuid4()))
            except PlatformError as exc:
                observed.append(exc.code)
            else:
                observed.append(retried.response["status"])
        return original(*args)

    desk.answers(payable, PAID)
    monkeypatch.setattr(desk.rail, "submit", delayed_submit)
    done = ok(desk.decide("payment-batches", batch))
    assert len(desk.rail.submissions) == 1
    assert observed == ["PAYMENT_RESEND_BLOCKED"]
    assert done["status"] == "paid" and done["items"][0]["attempts"] == 1


@pytest.mark.parametrize("broken", ["timeout", "malformed", "uncertain", "contradiction"])
def test_unverified_preflight_cannot_issue_payment_or_authorize_resubmit(desk, monkeypatch, broken):
    payable = desk.approved()
    desk.answers(payable, PAID)

    def check(*args):
        if broken == "timeout":
            raise TimeoutError("synthetic")
        if broken == "malformed":
            return {}
        if broken == "contradiction":
            return PaymentResult(status="not_executed", reference="present", bank_line_ref="line")
        return PaymentResult(status="unknown")

    monkeypatch.setattr(desk.rail, "query", check)
    held = desk.release(payable)
    assert held["status"] == "unknown" and not desk.rail.submissions
    refused(desk.step("payment-batches", held, "resubmission", {
        "payable_id": payable["payable_id"], "reason_code": "check", "evidence_asset_id": desk.proof()}),
        409, "PAYMENT_RESEND_BLOCKED")
    assert not desk.rail.submissions


def test_lookup_only_no_submissions_even_with_resend_evidence(desk):
    service = spending(desk)
    service.journal.lookup_only = True
    payable = desk.approved()
    desk.answers(payable, PAID)
    held = desk.release(payable)
    assert held["status"] == "repair_required" and not desk.rail.submissions
    assert reasons(held) == ["payment_lookup_only"]
    assert refused(resend(desk, held, payable), 409, "PAYMENT_RESEND_BLOCKED")["detail"] == "payment_lookup_only"
    assert not desk.rail.submissions
    unchanged = desk.get("payment-batches/" + held["id"])
    assert unchanged == held and unchanged["items"][0]["attempts"] == 1
    service.journal.lookup_only = False
    paid = ok(desk.step("payment-batches", held, "resubmission", {
        "payable_id": payable["payable_id"], "reason_code": "seen", "evidence_asset_id": desk.proof()}))
    assert paid["status"] == "paid" and desk.rail.submissions == [held["items"][0]["instruction_key"]]


def test_lost_history_disallows_a_second_transfer_with_restore_barrier(desk):
    payable = desk.approved()
    desk.answers(payable, PAID)
    snap = backup(desk.runtime.store)
    desk.release(payable)
    restore(desk.runtime.store, snap)
    spending(desk).journal.lookup_only = True
    lose_journal(desk)
    held = desk.release(payable)
    assert held["status"] == "unknown" and len(desk.rail.submissions) == 1
    assert ok(desk.step("payment-batches", held, "inquiry"))["status"] == "unknown"
    assert len(desk.rail.submissions) == 1


def test_completed_outside_payment_is_not_resent_if_an_earlier_inquiry_overtook_it(desk, monkeypatch):
    payable = desk.approved()
    batch = ok(desk.batch(payable), 201)
    service = desk.world.modules["M14"].services["spending"]
    original = desk.rail.submit
    uid = UUID(batch["id"])

    def lost_reply(*args):
        query = service.execute(PERSONAS_BY_KEY[MAKER].principal(), "query_payment_batch", {}, uid=uid,
                                expected_version=batch["version"] + 1, key=str(uuid4()))
        assert query.response["items"][0]["status"] == "not_executed"
        original(*args)
        raise RuntimeError("synthetic lost commit")

    desk.answers(payable, PAID)
    with monkeypatch.context() as fault:
        fault.setattr(desk.rail, "submit", lost_reply)
        with pytest.raises(RuntimeError, match="synthetic lost commit"):
            desk.decide("payment-batches", batch)
    held = desk.get("payment-batches/" + batch["id"])
    assert len(desk.rail.submissions) == 1
    result = ok(desk.step("payment-batches", held, "resubmission", {
        "payable_id": payable["payable_id"], "reason_code": "independent_check", "evidence_asset_id": desk.proof()}))
    assert len(desk.rail.submissions) == 1
    assert result["status"] == "paid"
    assert result["items"][0]["checks"][-1]["action"] == "inquiry"


@pytest.mark.parametrize("conflict", [
    PaymentResult(status="failed", reference="rejected"),
    PaymentResult(status="not_executed"),
    PAID.model_copy(update={"bank_line_ref": "different-line"}),
], ids=["failed", "not-executed", "changed-line"])
def test_settled_payment_cannot_be_reopened_by_contradictory_lookup(desk, conflict, monkeypatch):
    payable = desk.approved()
    desk.answers(payable, PAID)
    snap = backup(desk.runtime.store)
    paid = desk.release(payable)
    restore(desk.runtime.store, snap)
    with monkeypatch.context() as wrong:
        wrong.setattr(desk.rail, "query", lambda *args: conflict)
        held = desk.release(payable)
    assert reasons(held) == ["payment_evidence_conflict"]
    if held["items"][0]["status"] == "failed":
        desk.release(payable)
    elif held["items"][0]["status"] == "not_executed":
        resend(desk, held, payable)
    assert desk.rail.submissions == [paid["items"][0]["instruction_key"]]
    assert held["status"] == "unknown" and held["items"][0]["bank_line_ref"] is None
    refused(desk.batch(payable), 409, "PAYMENT_ALREADY_INSTRUCTED")
    reconciled = ok(desk.step("payment-batches", held, "inquiry"))
    assert reconciled["status"] == "paid"
    assert reconciled["items"][0]["bank_line_ref"] == PAID.bank_line_ref
    assert len(desk.rail.submissions) == 1


@pytest.mark.parametrize("lookup_only", [True, False])
def test_missing_binding_cannot_match_old_bank_line_to_changed_account(desk, lookup_only):
    payable = desk.approved()
    desk.answers(payable, PAID)
    snap = backup(desk.runtime.store)
    desk.release(payable)
    restore(desk.runtime.store, snap)
    desk.account(UUID(payable["voucher"]["supplier_id"]), 2, masked="****7799")
    lose_journal(desk)
    spending(desk).journal.lookup_only = lookup_only
    held = desk.release(payable)
    assert held["status"] == "unknown" and held["items"][0]["bank_line_ref"] is None
    for answer in (PAID, PaymentResult(status="not_executed"), PaymentResult(status="failed")):
        desk.answers(payable, answer)
        held = ok(desk.step("payment-batches", held, "inquiry"))
        assert held["status"] == "unknown" and held["items"][0]["bank_line_ref"] is None
    assert len(desk.rail.submissions) == 1


# ---- more than one instruction in the lost history --------------------------------------


def test_an_older_batch_cannot_be_released_beside_the_payment_that_replaced_it(desk):
    payable = desk.approved()
    desk.answers(payable, PAID)
    old = ok(desk.batch(payable), 201)
    snap = backup(desk.runtime.store)
    ok(desk.decide("payment-batches", old, "return"))
    paid = desk.release(payable)
    restore(desk.runtime.store, snap)
    # The first batch waits for its release again, although its replacement was paid.
    assert refused(desk.decide("payment-batches", old), 409, "PAYMENT_ALREADY_INSTRUCTED")["detail"] == \
        paid["items"][0]["instruction_key"]
    assert desk.get("payment-batches/" + old["id"])["status"] == "review_pending"
    ok(desk.decide("payment-batches", old, "return"))
    found = desk.release(payable)
    assert found["status"] == "paid" and found["items"][0]["instruction_key"] == paid["items"][0]["instruction_key"]
    assert len(desk.rail.submissions) == 1


def test_a_definite_failure_lost_in_a_restore_still_gets_a_new_key(desk):
    payable = desk.approved()
    snap = backup(desk.runtime.store)
    desk.answers(payable, PaymentResult(status="failed", reference="rejected"))
    failed = desk.release(payable)
    restore(desk.runtime.store, snap)
    desk.answers(payable, PAID)
    paid = desk.release(payable)
    assert paid["status"] == "paid"
    assert desk.rail.submissions == [failed["items"][0]["instruction_key"], paid["items"][0]["instruction_key"]]
    assert len(set(desk.rail.submissions)) == 2
    # The next restore finds the second payment, not the failed first one.
    restore(desk.runtime.store, snap)
    found = desk.release(payable)
    assert found["status"] == "paid" and found["items"][0]["instruction_key"] == paid["items"][0]["instruction_key"]
    assert len(desk.rail.submissions) == 2


def test_an_inquiry_after_not_executed_still_finds_the_payment(desk, monkeypatch):
    """The rail said "not executed" too early. Looking again needs no resubmission."""
    payable = desk.approved()
    desk.answers(payable, PAID)
    with monkeypatch.context() as early:
        early.setattr(desk.rail, "submit", lambda *args: PaymentResult(status="not_executed"))
        held = desk.release(payable)
    assert held["items"][0]["status"] == "not_executed"
    monkeypatch.setattr(desk.rail, "query", lambda *args: PAID)
    found = ok(desk.step("payment-batches", held, "inquiry", actor=MAKER))
    assert found["status"] == "paid" and not desk.rail.submissions


def test_a_resubmission_looks_before_it_sends(desk, monkeypatch):
    payable = desk.approved()
    with monkeypatch.context() as early:
        early.setattr(desk.rail, "submit", lambda *args: PaymentResult(status="not_executed"))
        held = desk.release(payable)
    monkeypatch.setattr(desk.rail, "query", lambda *args: PAID)
    found = ok(resend(desk, held, payable))
    assert found["status"] == "paid" and found["items"][0]["checks"][-1]["action"] == "inquiry"
    assert not desk.rail.submissions


# ---- history older than the journal, and its approved takeover ----------------------------


def legacy(desk, payable, status="unknown"):
    """A batch released before the journal existed: a random key in the store and nothing in the journal."""
    batch, key = desk.release(payable), str(uuid4())
    [record] = [row for row in desk.runtime.store._aggregates.values() if str(row.aggregate_id) == batch["id"]]
    [item] = record.state["items"]
    original, item["instruction_key"] = item["instruction_key"], key
    if (desk.tenant, original) in desk.rail.received:
        desk.rail.received[desk.tenant, key] = desk.rail.received.pop((desk.tenant, original))
    desk.rail.submissions[-1] = key
    lose_journal(desk)
    assert item["status"] == status
    return desk.get("payment-batches/" + batch["id"])


def line(batch, **changes):
    [item] = batch["items"]
    return {"payable_id": item["payable_id"], "instruction_key": item["instruction_key"], "status": "unknown", "terms": {
        "supplier_id": item["supplier_id"], "supplier_version": item["supplier_version"],
        "masked_account": item["masked_account"], "amount": item["gross"]}, **changes}


def adopt(desk, *lines, digest=None):
    raw = json.dumps(lines).encode()
    spending(desk).adopt_history(desk.tenant, raw, digest or sha256(raw).hexdigest())


def test_an_unrecorded_old_key_stops_every_payment_until_its_history_is_adopted(desk):
    first, second = desk.approved(), desk.approved(month=2)
    old = legacy(desk, first)
    key = old["items"][0]["instruction_key"]
    desk.answers(first, PAID)
    desk.answers(second, PAID.model_copy(update={"reference": "rail-2", "bank_line_ref": "bank-2"}))
    held = ok(desk.step("payment-batches", old, "inquiry"))
    assert held["status"] == "unknown" and reasons(held)[-1] == "payment_history_missing"
    other = desk.release(second)
    assert other["status"] == "repair_required" and reasons(other) == ["payment_history_missing"]
    assert refused(resend(desk, other, second), 409, "PAYMENT_RESEND_BLOCKED")["detail"] == "payment_history_missing"
    assert desk.rail.submissions == [key] and set(spending(desk).unrecorded(desk.tenant)) == {key}

    spending(desk).journal.lookup_only = True
    adopt(desk, line(held))
    spending(desk).journal.lookup_only = False
    assert not spending(desk).unrecorded(desk.tenant)
    found = ok(desk.step("payment-batches", held, "inquiry"))
    assert (found["status"], found["items"][0]["bank_line_ref"]) == ("paid", "bank-1")
    assert ok(resend(desk, other, second))["status"] == "paid"
    assert desk.rail.submissions == [key, other["items"][0]["instruction_key"]]


def test_an_adopted_key_is_never_sent_again(desk):
    payable = desk.approved()
    old = legacy(desk, payable)
    spending(desk).journal.lookup_only = True
    adopt(desk, line(old))
    spending(desk).journal.lookup_only = False
    desk.answers(payable, PaymentResult(status="not_executed"))
    held = ok(desk.step("payment-batches", old, "inquiry"))
    assert held["items"][0]["status"] == "not_executed"
    desk.answers(payable, PAID)
    refusal = ok(resend(desk, held, payable))
    assert refusal["status"] == "repair_required" and reasons(refusal)[-1] == "payment_lookup_only"
    assert len(desk.rail.submissions) == 1


def test_an_old_payment_missing_from_the_store_is_found_by_its_adopted_key(desk):
    """The store went back before the old batch. Only the inventory still knows its random key."""
    payable = desk.approved()
    snap = backup(desk.runtime.store)
    old = legacy(desk, payable)
    restore(desk.runtime.store, snap)
    desk.answers(payable, PAID)
    spending(desk).journal.lookup_only = True
    adopt(desk, line(old))
    spending(desk).journal.lookup_only = False
    found = desk.release(payable)
    assert found["status"] == "paid" and found["items"][0]["instruction_key"] == old["items"][0]["instruction_key"]
    assert len(desk.rail.submissions) == 1


def test_an_unknown_payee_is_never_guessed(desk):
    payable = desk.approved()
    old = legacy(desk, payable)
    desk.answers(payable, PAID)
    spending(desk).journal.lookup_only = True
    adopt(desk, line(old, terms=None))
    spending(desk).journal.lookup_only = False
    held = ok(desk.step("payment-batches", old, "inquiry"))
    assert held["status"] == "unknown" and held["items"][0]["bank_line_ref"] is None
    assert reasons(held)[-1] == "payment_terms_mismatch"
    assert len(desk.rail.submissions) == 1


def test_an_inventory_is_refused_unless_it_is_complete_consistent_and_approved(desk):
    payable = desk.approved()
    old = legacy(desk, payable)
    journal, good = spending(desk).journal, line(old)
    with pytest.raises(PlatformError, match="PAYMENT_HISTORY_OFFLINE_ONLY"):
        adopt(desk, good)
    journal.lookup_only = True
    other_account = {**good, "terms": {**good["terms"], "masked_account": "****7799"}}
    for lines, digest, code in (
            ([good], "0" * 64, "PAYMENT_HISTORY_NOT_APPROVED"),
            ([], None, "PAYMENT_HISTORY_INCOMPLETE"),
            ([good, good], None, "PAYMENT_HISTORY_INVALID"),
            ([{**good, "note": "x"}], None, "PAYMENT_HISTORY_INVALID"),
            ([other_account], None, "PAYMENT_HISTORY_CONTRADICTS"),
            ([{**good, "payable_id": str(uuid4())}], None, "PAYMENT_HISTORY_CONTRADICTS"),
            ([{**good, "status": "failed"}], None, "PAYMENT_HISTORY_CONTRADICTS")):
        with pytest.raises(PlatformError, match=code):
            adopt(desk, *lines, digest=digest)
        assert set(spending(desk).unrecorded(desk.tenant)) == {good["instruction_key"]}
    adopt(desk, good)
    adopt(desk, good)
    assert not spending(desk).unrecorded(desk.tenant)


def test_a_quarantined_answer_is_released_by_its_approved_terms(desk):
    payable = desk.approved()
    snap = backup(desk.runtime.store)
    desk.answers(payable, PAID)
    desk.release(payable)
    restore(desk.runtime.store, snap)
    lose_journal(desk)
    held = desk.release(payable)
    assert held["status"] == "unknown" and reasons(held) == ["payment_terms_unproven"]
    spending(desk).journal.lookup_only = True
    adopt(desk, line(held))
    found = ok(desk.step("payment-batches", held, "inquiry"))
    assert found["status"] == "paid" and len(desk.rail.submissions) == 1


# ---- the journal itself fails ---------------------------------------------------------------


def test_without_a_journal_nothing_is_authorized_or_sent(desk):
    payable = desk.approved()
    desk.answers(payable, PAID)
    batch = ok(desk.batch(payable), 201)
    journal, before = spending(desk).journal, desk.snapshot()
    path, journal.path = journal.path, journal.path.parent
    refused(desk.decide("payment-batches", batch), 503, "PAYMENT_JOURNAL_UNAVAILABLE")
    assert desk.snapshot() == before and not desk.rail.submissions
    journal.path = path
    assert ok(desk.decide("payment-batches", batch))["status"] == "paid"


def test_an_answer_the_journal_could_not_keep_is_looked_up_again(desk, monkeypatch):
    payable = desk.approved()
    desk.answers(payable, PAID)
    journal, submit = spending(desk).journal, desk.rail.submit
    path = journal.path

    def accepted_then_disk_gone(*args):
        journal.path = path.parent
        return submit(*args)

    with monkeypatch.context() as fault:
        fault.setattr(desk.rail, "submit", accepted_then_disk_gone)
        held = desk.release(payable)
    assert held["status"] == "unknown" and reasons(held) == ["payment_journal_unavailable"]
    journal.path = path
    assert ok(desk.step("payment-batches", held, "inquiry"))["status"] == "paid"
    assert len(desk.rail.submissions) == 1
