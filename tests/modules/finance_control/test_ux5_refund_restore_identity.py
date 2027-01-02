"""Refund restore original-intent identity, changed-key guards and 6-row in-memory/HTTP matrix.

Covers the durable ``RefundDispatchJournal`` invariants independently of PostgreSQL so this
file stays fast and out of the PG16 cluster-target discovery list. Full PG16 restore drills
live in ``tests/modules/recovery/test_ux5_finance_restore_drill.py`` and
``tests/modules/finance_control/test_ux5_postgres_persistence.py``.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import shutil
import sqlite3
import subprocess
import sys
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest

from modules.finance_control.domain import (
    ConflictError, DependencyUnavailableError, ForbiddenError, StaleVersionError, money_to_api, wire_time,
)
from modules.finance_control.ports import RefundDispatchJournal, RefundEligibility, RefundProviderResult, RefundTerms
from tests.diagnostics.test_ux5_finance_control_persistence import (
    ASSET, NOW, OPERATOR, PAYER, PSP, REVIEWER, TENANT, Scenario,
)


def _approved(s: Scenario, amount: str = "40"):
    invoice, payment = s.paid([(1, "100", "5")], "TWD", f"psp-{uuid4().hex[:8]}")
    refund = s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, amount, "0", "0")]))
    approved = s.call("approve_refund", REVIEWER, refund["id"], {
        "decision": "approve", "reason_code": "ok", "evidence_asset_ids": [ASSET],
    }, expected_version=refund["version"])
    return invoice, payment, approved


def _exec(s: Scenario, refund_id: str, payment_id: str, key: str, version: int, *, status: str = "not_submitted",
          idem: str | None = None, actor=PAYER):
    return s.call("execute_refund", actor, refund_id, {
        "approval_record_id": refund_id, "original_payment_id": payment_id,
        "provider_idempotency_key": key, "last_provider_status": status,
    }, expected_version=version, key=idem)


def test_dispatch_journal_disk_persistence_conflict_and_hold(tmp_path, monkeypatch):
    path = tmp_path / "refund-dispatch.sqlite3"
    terms = RefundTerms("pay-1", Decimal("40"), "TWD")
    j1 = RefundDispatchJournal(path=path)
    for uid in ("ref-1", "ref-2", "ref-3"):
        j1.note(TENANT, uid, terms)
        j1.reserve(TENANT, uid, terms)
    # Re-reserving never clears an existing binding or hold.
    j1.claim_for_submit(TENANT, "ref-1", terms, "prov-key-1")
    j1.reserve(TENANT, "ref-1", terms._replace(amount=Decimal("99")))

    j2 = RefundDispatchJournal(path=path)
    rec = j2.inspect(TENANT, "ref-1")
    assert rec is not None and rec.provider_key == "prov-key-1" and rec.sent is True and rec.held is False
    assert j2.owner_of_key(TENANT, "prov-key-1") == "ref-1"

    with pytest.raises(ConflictError) as mismatch:
        j2.claim_for_submit(TENANT, "ref-1", terms, "prov-key-2")
    assert mismatch.value.code == "provider_idempotency_key_mismatch"

    with pytest.raises(ConflictError) as taken:
        j2.claim_for_submit(TENANT, "ref-2", terms, "prov-key-1")
    assert taken.value.code == "provider_idempotency_key_mismatch"

    with pytest.raises(ConflictError) as bad_terms:
        j2.claim_for_submit(TENANT, "ref-2", terms._replace(amount=Decimal("50")), "prov-key-2")
    assert bad_terms.value.code == "refund_reconciliation_required"
    assert j2.inspect(TENANT, "ref-2").held is True

    # Lookup-only mode persists held=1 even after env flag is cleared.
    monkeypatch.setenv("LONGHAO_REFUND_LOOKUP_ONLY", "1")
    with pytest.raises(ConflictError) as held:
        j2.claim_for_submit(TENANT, "ref-3", terms, "prov-key-3")
    assert held.value.code == "refund_reconciliation_required"
    monkeypatch.delenv("LONGHAO_REFUND_LOOKUP_ONLY", raising=False)
    assert j2.inspect(TENANT, "ref-3").held is True
    with pytest.raises(ConflictError) as still_held:
        j2.claim_for_submit(TENANT, "ref-3", terms, "prov-key-3")
    assert still_held.value.code == "refund_reconciliation_required"


def test_journal_unavailability_fails_closed_without_submitting(tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("synthetic blocker", encoding="utf-8")
    s = Scenario()
    _, payment, approved = _approved(s)
    s.service.refund_journal = RefundDispatchJournal(path=blocker / "refund-dispatch.sqlite3")

    with pytest.raises(DependencyUnavailableError) as err:
        _exec(s, approved["id"], payment["id"], "prov-unavailable", approved["version"])
    assert err.value.code == "refund_journal_unavailable"
    assert s.provider.submit_calls == []
    assert not s.state.journals


@pytest.mark.parametrize("point", ["approved", "submitted", "reconciliation_required"])
@pytest.mark.parametrize("mode", ["same", "changed"])
def test_six_row_restore_matrix_in_memory(point, mode):
    s = Scenario()
    _, payment, approved = _approved(s)
    orig, changed = "prov-matrix-1", "prov-matrix-2"
    snapshots = {"approved": deepcopy(s.state)}

    s.provider.register(orig, "timeout")
    orig_submit = s.provider.submit

    def capture_submitted(key, amount, currency, ref):
        res = orig_submit(key, amount, currency, ref)
        snapshots["submitted"] = deepcopy(s.state)
        return res

    s.provider.submit = capture_submitted
    recon = _exec(s, approved["id"], payment["id"], orig, approved["version"])
    assert recon["state"] == "reconciliation_required"
    snapshots["reconciliation_required"] = deepcopy(s.state)
    s.provider.submit = orig_submit
    s.provider.register(orig, RefundProviderResult("confirmed", "psp-orig", NOW))
    s.provider.register(changed, RefundProviderResult("confirmed", "psp-dup", NOW))

    # Restore only business state; the durable dispatch journal survives outside it.
    s.repository.replace_for_test(snapshots[point])
    row = s.state.refunds[TENANT, approved["id"]]
    key = orig if mode == "same" else changed
    if mode == "same":
        res = _exec(s, row.id, payment["id"], key, row.version)
        assert res["state"] == "accounting_adjusted"
        assert s.provider.submit_calls == [orig]
        assert s.provider.query_calls == [orig, orig]
        assert len(s.state.journals) == 1
        journal = next(iter(s.state.journals.values()))
        assert journal.debit_total == journal.credit_total == Decimal("40")
    else:
        with pytest.raises(ConflictError) as err:
            _exec(s, row.id, payment["id"], key, row.version)
        assert err.value.code == "provider_idempotency_key_mismatch"
        assert s.provider.submit_calls == [orig]
        assert s.provider.query_calls == [orig]
        assert not s.state.journals


def test_approved_restore_with_intact_journal_handles_inconclusive_vs_not_submitted():
    s = Scenario()
    _, payment, approved = _approved(s)
    orig = "prov-intact-orig"
    snapshot = deepcopy(s.state)

    # First attempt leaves the key bound in the journal while DB rolls back to approved.
    def drop_network(*args):
        raise ConnectionError("synthetic drop")

    orig_submit = s.provider.submit
    s.provider.submit = drop_network
    with pytest.raises(DependencyUnavailableError):
        _exec(s, approved["id"], payment["id"], orig, approved["version"])
    s.provider.submit = orig_submit
    s.repository.replace_for_test(snapshot)

    # Missing lookup is inconclusive -> stays reconciliation_required, zero submits.
    held = _exec(s, approved["id"], payment["id"], orig, approved["version"])
    assert held["state"] == "reconciliation_required"
    assert s.provider.submit_calls == []
    assert not s.state.journals

    # Explicit provider attestation of non-submission on a fresh approved restore allows single submit of orig.
    s2 = Scenario()
    _, payment2, approved2 = _approved(s2)
    orig2 = "prov-intact-orig-2"
    snapshot2 = deepcopy(s2.state)
    orig_submit2 = s2.provider.submit
    s2.provider.submit = drop_network
    with pytest.raises(DependencyUnavailableError):
        _exec(s2, approved2["id"], payment2["id"], orig2, approved2["version"])
    s2.provider.submit = orig_submit2
    s2.repository.replace_for_test(snapshot2)
    s2.provider.confirm_not_submitted(orig2)
    s2.provider.register(orig2, RefundProviderResult("confirmed", "psp-ok-2", NOW))
    settled = _exec(s2, approved2["id"], payment2["id"], orig2, approved2["version"], status="confirmed_absent")
    assert settled["state"] == "accounting_adjusted"
    assert s2.provider.submit_calls == [orig2]
    assert len(s2.state.journals) == 1


def test_concurrent_execute_and_idempotency_replay_and_conflict():
    s = Scenario()
    _, payment, approved = _approved(s)
    s.provider.register("prov-conc-1", RefundProviderResult("confirmed", "psp-1", NOW))
    s.provider.register("prov-conc-2", RefundProviderResult("confirmed", "psp-2", NOW))

    def call_one(prov_key, idem_key):
        try:
            return s.service.execute_refund(PAYER, approved["id"], {
                "approval_record_id": approved["id"], "original_payment_id": payment["id"],
                "provider_idempotency_key": prov_key, "last_provider_status": "not_submitted",
            }, expected_version=approved["version"], idempotency_key=idem_key)
        except (ConflictError, StaleVersionError) as exc:
            return exc

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(lambda pair: call_one(*pair), [
            ("prov-conc-1", "cmd-conc-1"),
            ("prov-conc-1", "cmd-conc-2"),
            ("prov-conc-2", "cmd-conc-3"),
        ]))
    ok = [r for r in results if not isinstance(r, Exception)]
    assert len(ok) == 1 and ok[0].data["state"] == "accounting_adjusted"
    assert len(s.provider.submit_calls) == 1 and len(s.state.journals) == 1

    winning_key = s.provider.submit_calls[0]
    winning_cmd = f"cmd-conc-{results.index(ok[0]) + 1}"
    q_before = len(s.provider.query_calls)
    replay = s.service.execute_refund(PAYER, approved["id"], {
        "approval_record_id": approved["id"], "original_payment_id": payment["id"],
        "provider_idempotency_key": winning_key, "last_provider_status": "not_submitted",
    }, expected_version=approved["version"], idempotency_key=winning_cmd)
    assert replay.idempotency_replayed is True and replay.data == ok[0].data
    assert len(s.provider.query_calls) == q_before

    with pytest.raises(ConflictError) as idem_err:
        s.service.execute_refund(PAYER, approved["id"], {
            "approval_record_id": approved["id"], "original_payment_id": payment["id"],
            "provider_idempotency_key": "prov-conc-other", "last_provider_status": "not_submitted",
        }, expected_version=approved["version"], idempotency_key=winning_cmd)
    assert idem_err.value.code == "idempotency_conflict"


def test_explicit_failure_and_dispute_and_sod_regressions():
    s = Scenario()
    invoice, payment, approved = _approved(s)
    # Maker/checker/executor separation.
    with pytest.raises(ForbiddenError):
        _exec(s, approved["id"], payment["id"], "prov-sod-key", approved["version"], actor=REVIEWER)

    # Explicit failed result does not post a journal and keeps no double payout.
    s.provider.register("prov-fail-key", RefundProviderResult("failed", None, NOW))
    failed = _exec(s, approved["id"], payment["id"], "prov-fail-key", approved["version"])
    assert failed["state"] == "failed" and not s.state.journals
    assert s.provider.submit_calls == ["prov-fail-key"]

    # Dispute blocks approval/execution on another approved refund of a separate payment.
    invoice2, payment2, approved2 = _approved(s)
    s.call("receive_payment_webhook", PSP, {
        "event_id": str(uuid4()), "payment_intent_id": payment2["id"], "status": "disputed",
        "provider_transaction_ref": s.state.payments[TENANT, payment2["id"]].provider_transaction_id,
        "amount": invoice2["total_amount"], "provider_occurred_at": wire_time(NOW), "evidence_asset_id": ASSET,
    })
    with pytest.raises(ConflictError) as blocked:
        _exec(s, approved2["id"], payment2["id"], "prov-disputed-key", approved2["version"])
    assert blocked.value.code == "payment_not_refundable"
    assert "prov-disputed-key" not in s.provider.submit_calls


def test_a_crash_around_the_approval_commit_never_strands_or_releases_the_refund(monkeypatch):
    """The journal notes the approval before the store commits it, whichever of the two fails."""
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-approval-crash")
    refund = s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    decision = {"decision": "approve", "reason_code": "ok", "evidence_asset_ids": [ASSET]}

    def unavailable(*args, **kwargs):
        raise DependencyUnavailableError("refund dispatch journal unavailable", code="refund_journal_unavailable")

    with monkeypatch.context() as broken:
        broken.setattr(s.service.refund_journal, "reserve", unavailable)
        with pytest.raises(DependencyUnavailableError):
            s.call("approve_refund", REVIEWER, refund["id"], decision, expected_version=refund["version"], key="approve-crash")
    assert s.state.refunds[TENANT, refund["id"]].status == "approval_pending"

    approved = s.call("approve_refund", REVIEWER, refund["id"], decision, expected_version=refund["version"],
                      key="approve-crash")
    s.provider.register("prov-after-crash", RefundProviderResult("confirmed", "psp-ok", NOW))
    settled = _exec(s, refund["id"], payment["id"], "prov-after-crash", approved["version"])
    assert settled["state"] == "accounting_adjusted"
    assert s.provider.submit_calls == ["prov-after-crash"] and len(s.state.journals) == 1


@pytest.mark.parametrize("journal", ["unclaimed", "lost"])
def test_a_stored_key_the_provider_never_received_can_be_sent_once_more(monkeypatch, journal):
    """The store kept the original key, so the provider's word about that key is proof enough."""
    s = Scenario()
    _, payment, approved = _approved(s)
    key = "prov-stored-key"

    def crash(*args, **kwargs):
        raise DependencyUnavailableError("refund dispatch journal unavailable", code="refund_journal_unavailable")

    with monkeypatch.context() as broken:
        broken.setattr(s.service.refund_journal, "claim_for_submit", crash)
        with pytest.raises(DependencyUnavailableError):
            _exec(s, approved["id"], payment["id"], key, approved["version"])
    row = s.state.refunds[TENANT, approved["id"]]
    assert (row.status, row.provider_idempotency_key) == ("submitted", key) and s.provider.submit_calls == []
    if journal == "lost":
        s.service.refund_journal = RefundDispatchJournal(synthetic=True)

    with pytest.raises(ConflictError) as changed:
        _exec(s, row.id, payment["id"], "prov-other-key", row.version, status="confirmed_absent")
    assert changed.value.code == "provider_idempotency_key_mismatch"

    s.provider.confirm_not_submitted(key)
    s.provider.register(key, RefundProviderResult("confirmed", "psp-ok", NOW))
    settled = _exec(s, row.id, payment["id"], key, row.version, status="confirmed_absent")
    assert settled["state"] == "accounting_adjusted"
    assert s.provider.submit_calls == [key] and len(s.state.journals) == 1
    assert s.service.refund_journal.inspect(TENANT, row.id).provider_key == key


def test_a_stored_key_stays_unsent_in_lookup_only_mode(monkeypatch):
    s = Scenario()
    _, payment, approved = _approved(s)
    key = "prov-lookup-only"
    s.provider.submit, submit = lambda *args: (_ for _ in ()).throw(ConnectionError("synthetic drop")), s.provider.submit
    with pytest.raises(DependencyUnavailableError):
        _exec(s, approved["id"], payment["id"], key, approved["version"])
    s.provider.submit = submit
    s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    monkeypatch.setenv("LONGHAO_REFUND_LOOKUP_ONLY", "1")
    s.provider.confirm_not_submitted(key)
    row = s.state.refunds[TENANT, approved["id"]]
    assert _exec(s, row.id, payment["id"], key, row.version, status="confirmed_absent")["state"] == "reconciliation_required"
    assert s.provider.submit_calls == [] and not s.state.journals


def test_a_restore_to_before_the_approval_keeps_the_original_key():
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-before-approval")
    refund = s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    pending = deepcopy(s.state)
    decision = {"decision": "approve", "reason_code": "ok", "evidence_asset_ids": [ASSET]}
    approved = s.call("approve_refund", REVIEWER, refund["id"], decision, expected_version=refund["version"])
    s.provider.register("prov-first", "timeout")
    _exec(s, refund["id"], payment["id"], "prov-first", approved["version"])

    s.repository.replace_for_test(pending)
    again = s.call("approve_refund", REVIEWER, refund["id"], decision, expected_version=refund["version"])
    with pytest.raises(ConflictError) as denied:
        _exec(s, refund["id"], payment["id"], "prov-second", again["version"])
    assert denied.value.code == "provider_idempotency_key_mismatch"
    assert s.provider.submit_calls == s.provider.query_calls == ["prov-first"]


def test_a_new_approval_carries_the_stored_key_into_a_lost_journal():
    """Otherwise a second restore, to before the key was stored, would look like a first payment."""
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-reapproved")
    refund = s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    never_sent = deepcopy(s.state)
    state = s.state
    state.refunds[TENANT, refund["id"]].provider_idempotency_key = "prov-first"
    s.repository.replace_for_test(state)
    s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    decision = {"decision": "approve", "reason_code": "ok", "evidence_asset_ids": [ASSET]}
    s.call("approve_refund", REVIEWER, refund["id"], decision, expected_version=refund["version"])

    s.repository.replace_for_test(never_sent)
    again = s.call("approve_refund", REVIEWER, refund["id"], decision, expected_version=refund["version"])
    with pytest.raises(ConflictError) as denied:
        _exec(s, refund["id"], payment["id"], "prov-second", again["version"])
    assert denied.value.code == "provider_idempotency_key_mismatch"
    assert s.provider.submit_calls == []


# ---- first independent review of 43efdc34: five ways the guard could be walked around ----------


APPROVE = {"decision": "approve", "reason_code": "ok", "evidence_asset_ids": [ASSET]}


def _confirmed(ref):
    return RefundProviderResult("confirmed", ref, NOW)


def _code(action, *args, **kwargs):
    with pytest.raises((ConflictError, DependencyUnavailableError)) as refused:
        action(*args, **kwargs)
    return refused.value.code


def _posted(s):
    """Debit and credit per entry. Every entry of these scenarios is a refund."""
    return [(row.debit_total, row.credit_total) for row in s.state.journals.values()]


def _on_disk(s, tmp_path):
    s.service.refund_journal = RefundDispatchJournal(path=tmp_path / "volume" / "refund-dispatch.sqlite3")
    return s.service.refund_journal


@pytest.mark.parametrize("journal", ["kept", "lost"])
def test_a_restored_refund_still_occupies_its_amount(journal):
    s = Scenario()
    invoice, payment, approved = _approved(s)
    draft = s.draft(invoice, payment, [(0, None, "40", "0", "0")])
    snapshot = deepcopy(s.state)
    s.provider.register("provider-a", "timeout")
    s.provider.register("provider-b", _confirmed("psp-b"))
    _exec(s, approved["id"], payment["id"], "provider-a", approved["version"])
    assert _code(s.call, "request_refund", OPERATOR, draft) == "refund_result_pending"

    s.repository.replace_for_test(snapshot)
    if journal == "lost":
        s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    # The trial, the request and the payout all respect it, also before anyone retried the original.
    assert _code(s.call, "preview_refund", OPERATOR, draft) == "refund_result_pending"
    assert _code(s.call, "request_refund", OPERATOR, draft) == "refund_result_pending"
    assert _code(_exec, s, approved["id"], payment["id"], "provider-b", approved["version"]) == (
        "provider_idempotency_key_mismatch" if journal == "kept" else "refund_reconciliation_required")
    assert _code(s.call, "request_refund", OPERATOR, draft) == "refund_result_pending"
    assert s.provider.submit_calls == ["provider-a"] and not s.state.journals

    # Another amount is another refund. It is not stopped.
    other = s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, "25", "0", "0")]))
    s.provider.register("provider-other", _confirmed("psp-other"))
    again = s.call("approve_refund", REVIEWER, other["id"], APPROVE, expected_version=other["version"])
    assert _exec(s, other["id"], payment["id"], "provider-other", again["version"])["state"] == "accounting_adjusted"

    # The original answer ends the hold, and the same amount may be asked for once more.
    s.provider.register("provider-a", _confirmed("psp-a"))
    assert _exec(s, approved["id"], payment["id"], "provider-a", approved["version"])["state"] == "accounting_adjusted"
    second = s.call("request_refund", OPERATOR, draft)
    again = s.call("approve_refund", REVIEWER, second["id"], APPROVE, expected_version=second["version"])
    assert _exec(s, second["id"], payment["id"], "provider-b", again["version"])["state"] == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-a", "provider-other", "provider-b"]
    assert sorted(_posted(s)) == [(25, 25), (40, 40), (40, 40)]


def test_a_payout_whose_refund_the_restore_removed_still_blocks_its_amount():
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-before-request")
    draft, before = s.draft(invoice, payment, [(0, None, "40", "0", "0")]), deepcopy(s.state)
    refund = s.call("request_refund", OPERATOR, draft)
    approved = s.call("approve_refund", REVIEWER, refund["id"], APPROVE, expected_version=refund["version"])
    s.provider.register("provider-a", "timeout")
    _exec(s, refund["id"], payment["id"], "provider-a", approved["version"])
    s.repository.replace_for_test(before)
    assert _code(s.call, "request_refund", OPERATOR, draft) == "refund_result_pending"
    s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, "30", "0", "0")]))


@pytest.mark.parametrize("restored", [False, True])
def test_an_approved_sibling_of_the_same_amount_waits_for_the_first_answer(restored):
    s = Scenario()
    invoice, payment, first = _approved(s)
    second = s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    second = s.call("approve_refund", REVIEWER, second["id"], APPROVE, expected_version=second["version"])
    snapshot = deepcopy(s.state)
    s.provider.register("provider-a", "timeout")
    s.provider.register("provider-b", _confirmed("psp-b"))
    held = _exec(s, first["id"], payment["id"], "provider-a", first["version"])
    if restored:
        s.repository.replace_for_test(snapshot)
        held = first
    assert _code(_exec, s, second["id"], payment["id"], "provider-b", second["version"]) == "refund_result_pending"
    assert s.state.refunds[TENANT, second["id"]].provider_idempotency_key is None
    assert s.provider.submit_calls == ["provider-a"]

    s.provider.register("provider-a", _confirmed("psp-a"))
    assert _exec(s, first["id"], payment["id"], "provider-a", held["version"])["state"] == "accounting_adjusted"
    assert _exec(s, second["id"], payment["id"], "provider-b", second["version"])["state"] == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-a", "provider-b"] and _posted(s) == [(40, 40), (40, 40)]


def test_a_refund_that_may_have_been_sent_cannot_be_rejected_after_a_restore():
    """A rejected refund frees its amount, so a rejection must not hide a transfer."""
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-rejected")
    draft = s.draft(invoice, payment, [(0, None, "40", "0", "0")])
    refund = s.call("request_refund", OPERATOR, draft)
    pending = deepcopy(s.state)
    approved = s.call("approve_refund", REVIEWER, refund["id"], APPROVE, expected_version=refund["version"])
    s.provider.register("provider-a", "timeout")
    _exec(s, refund["id"], payment["id"], "provider-a", approved["version"])
    s.repository.replace_for_test(pending)
    assert _code(s.call, "approve_refund", REVIEWER, refund["id"], {"decision": "reject", "reason_code": "no"},
                 expected_version=refund["version"]) == "refund_result_pending"
    assert _code(s.call, "request_refund", OPERATOR, draft) == "refund_result_pending"
    # A refund that was never sent is rejected as before, and its amount is free again.
    other = s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, "50", "0", "0")]))
    assert s.call("approve_refund", REVIEWER, other["id"], {"decision": "reject", "reason_code": "no"},
                  expected_version=other["version"])["state"] == "rejected"
    s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, "50", "0", "0")]))


@pytest.mark.parametrize("copy", ["file", "volume", "moved", "memory"])
def test_a_journal_restored_to_before_the_payout_is_no_proof_of_a_first_payout(tmp_path, copy):
    s = Scenario()
    journal = s.service.refund_journal if copy == "memory" else _on_disk(s, tmp_path)
    _, payment, approved = _approved(s)
    store = deepcopy(s.state)
    if copy == "memory":
        image = journal._memory.serialize()
    elif copy == "file":
        image = journal.path.read_bytes()
    else:
        shutil.copytree(journal.path.parent, tmp_path / "backup")
    s.provider.register("provider-a", "timeout")
    s.provider.register("provider-b", _confirmed("psp-b"))
    _exec(s, approved["id"], payment["id"], "provider-a", approved["version"])

    s.repository.replace_for_test(store)
    if copy == "memory":
        journal._memory.deserialize(image)
    elif copy == "file":
        journal.path.write_bytes(image)
    elif copy == "volume":
        shutil.rmtree(journal.path.parent)
        shutil.copytree(tmp_path / "backup", journal.path.parent)
    else:
        s.service.refund_journal = RefundDispatchJournal(path=tmp_path / "backup" / journal.path.name)
    for _ in range(2):
        assert _code(_exec, s, approved["id"], payment["id"], "provider-b",
                     approved["version"]) == "refund_reconciliation_required"
    assert s.provider.submit_calls == ["provider-a"] and not s.state.journals

    # Refunds asked for after the restore are paid as usual, and the original is still found.
    _, later, next_refund = _approved(s, "10")
    assert _exec(s, next_refund["id"], later["id"], "provider-b", next_refund["version"])["state"] == "accounting_adjusted"
    s.provider.register("provider-a", _confirmed("psp-a"))
    assert _exec(s, approved["id"], payment["id"], "provider-a", approved["version"])["state"] == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-a", "provider-b"] and sorted(_posted(s)) == [(10, 10), (40, 40)]


@pytest.mark.parametrize("stopped", ["before the commit", "after the commit"])
def test_a_process_that_stops_around_a_journal_commit_does_not_look_like_a_restore(tmp_path, stopped):
    journal = RefundDispatchJournal(path=tmp_path / "volume" / "refund-dispatch.sqlite3")
    terms = RefundTerms("pay-1", Decimal("40"), "TWD")
    journal.note(TENANT, "ref-1", terms)
    script = f"""
import os, sqlite3, sys
sys.path[:0] = {sys.path!r}
from decimal import Decimal
from modules.finance_control.ports import RefundDispatchJournal, RefundTerms
from pathlib import Path
connect, commits = sqlite3.connect, []
class Stopping(sqlite3.Connection):
    def execute(self, statement, *args):
        commits.extend([None] * (statement == "COMMIT"))
        if {stopped == "before the commit"} and len(commits) == 2:
            os._exit(9)
        result = super().execute(statement, *args)
        if len(commits) == 2:
            os._exit(9)
        return result
sqlite3.connect = lambda *args, **kwargs: connect(*args, **kwargs, factory=Stopping)
RefundDispatchJournal(path=Path({str(journal.path)!r})).note({TENANT!r}, "ref-stopped", {terms!r})
"""
    assert subprocess.run([sys.executable, "-c", script], timeout=120).returncode == 9
    shutil.copytree(journal.path.parent, tmp_path / "as it stopped")
    journal.note(TENANT, "ref-2", terms)
    rows = journal.of_payment(TENANT, "pay-1")
    assert set(rows) == {"ref-1", "ref-2"} | ({"ref-stopped"} if stopped == "after the commit" else set())
    assert not any(row.held for row in rows.values())
    # A copy of either moment is recognized all the same.
    stopped_copy = RefundDispatchJournal(path=tmp_path / "as it stopped" / journal.path.name)
    assert all(row.held for row in stopped_copy.of_payment(TENANT, "pay-1").values())
    shutil.copytree(journal.path.parent, tmp_path / "copy")
    copy = RefundDispatchJournal(path=tmp_path / "copy" / journal.path.name)
    assert all(row.held for row in copy.of_payment(TENANT, "pay-1").values())
    copy.note(TENANT, "ref-3", terms)
    assert [uid for uid, row in copy.of_payment(TENANT, "pay-1").items() if not row.held] == ["ref-3"]


def test_many_processes_share_one_journal_without_distrusting_it(tmp_path):
    path, terms = tmp_path / "refund-dispatch.sqlite3", RefundTerms("pay-1", Decimal("40"), "TWD")
    script = f"""
import sys
sys.path[:0] = {sys.path!r}
from decimal import Decimal
from modules.finance_control.ports import RefundDispatchJournal, RefundTerms
from pathlib import Path
for number in range(15):
    RefundDispatchJournal(path=Path({str(path)!r})).note({TENANT!r}, f"{{sys.argv[1]}}-{{number}}", {terms!r})
"""
    running = [subprocess.Popen([sys.executable, "-c", script, name]) for name in "abcd"]
    assert [process.wait(timeout=120) for process in running] == [0] * 4
    rows = RefundDispatchJournal(path=path).of_payment(TENANT, "pay-1")
    assert len(rows) == 60 and not any(row.held for row in rows.values())


@pytest.mark.parametrize("approved_during", [True, False])
@pytest.mark.parametrize("journal", ["old", "lost"])
def test_lookup_only_mode_marks_everything_it_finds_as_unproven(monkeypatch, journal, approved_during):
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-lookup-window")
    refund = s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    pending = deepcopy(s.state)
    approved = s.call("approve_refund", REVIEWER, refund["id"], APPROVE, expected_version=refund["version"])
    image = s.service.refund_journal._memory.serialize()
    s.provider.register("provider-a", "timeout")
    s.provider.register("provider-b", _confirmed("psp-b"))
    _exec(s, refund["id"], payment["id"], "provider-a", approved["version"])

    s.repository.replace_for_test(pending)
    s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    if journal == "old":
        s.service.refund_journal._memory.deserialize(image)

    def approve():
        return s.call("approve_refund", REVIEWER, refund["id"], APPROVE, expected_version=refund["version"])

    monkeypatch.setenv("LONGHAO_REFUND_LOOKUP_ONLY", "1")
    if approved_during:
        again = approve()
        assert s.service.refund_journal.inspect(TENANT, refund["id"]).held
    else:
        s.service.refund_journal.inspect(TENANT, refund["id"])
    monkeypatch.delenv("LONGHAO_REFUND_LOOKUP_ONLY")
    if not approved_during:
        again = approve()
    assert _code(_exec, s, refund["id"], payment["id"], "provider-b", again["version"]) == "refund_reconciliation_required"
    assert s.provider.submit_calls == ["provider-a"] and not s.state.journals


@pytest.mark.parametrize("lookup_only", ["0", "1"])
def test_a_receipt_of_another_refund_is_never_booked(monkeypatch, lookup_only):
    s = Scenario()
    _, first_payment, first = _approved(s, "40")
    _, second_payment, second = _approved(s, "10")
    store = deepcopy(s.state)
    s.provider.register("provider-a", _confirmed("receipt-a"))
    s.provider.register("provider-b", _confirmed("receipt-b"))
    _exec(s, first["id"], first_payment["id"], "provider-a", first["version"])
    _exec(s, second["id"], second_payment["id"], "provider-b", second["version"])

    s.repository.replace_for_test(store)
    s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    monkeypatch.setenv("LONGHAO_REFUND_LOOKUP_ONLY", lookup_only)
    assert _code(_exec, s, first["id"], first_payment["id"], "provider-b",
                 first["version"]) == "refund_reconciliation_required"
    kept = s.state.refunds[TENANT, first["id"]]
    assert (kept.status, kept.provider_idempotency_key) == ("approved", None) and not s.state.journals

    # Each original key still finds its own refund.
    for refund, payment, key, receipt in ((first, first_payment, "provider-a", "receipt-a"),
                                          (second, second_payment, "provider-b", "receipt-b")):
        assert _exec(s, refund["id"], payment["id"], key, refund["version"])["state"] == "accounting_adjusted"
        assert s.state.refunds[TENANT, refund["id"]].provider_refund_ref == receipt
    assert s.provider.submit_calls == ["provider-a", "provider-b"] and sorted(_posted(s)) == [(10, 10), (40, 40)]


def test_an_answer_that_does_not_name_its_transfer_proves_nothing_without_the_journal(monkeypatch):
    s = Scenario()
    _, payment, approved = _approved(s)
    store = deepcopy(s.state)
    s.provider.register("provider-a", _confirmed("receipt-a"))
    _exec(s, approved["id"], payment["id"], "provider-a", approved["version"])
    s.repository.replace_for_test(store)
    journal, s.service.refund_journal = s.service.refund_journal, RefundDispatchJournal(synthetic=True)
    monkeypatch.setattr(s.provider, "query", lambda key: _confirmed("receipt-a"))
    assert _code(_exec, s, approved["id"], payment["id"], "provider-a", approved["version"]) == "refund_reconciliation_required"
    assert not s.state.journals
    # With the journal the same answer belongs to the key this system sent.
    s.service.refund_journal = journal
    assert _exec(s, approved["id"], payment["id"], "provider-a", approved["version"])["state"] == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


def test_two_unkeyed_refunds_of_one_amount_cannot_share_a_found_transfer():
    s = Scenario()
    invoice, payment, first = _approved(s)
    second = s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    second = s.call("approve_refund", REVIEWER, second["id"], APPROVE, expected_version=second["version"])
    store = deepcopy(s.state)
    s.provider.register("provider-a", _confirmed("receipt-a"))
    _exec(s, first["id"], payment["id"], "provider-a", first["version"])
    s.repository.replace_for_test(store)
    s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    assert _code(_exec, s, second["id"], payment["id"], "provider-a", second["version"]) == "refund_reconciliation_required"
    assert not s.state.journals
    # The provider names the refund it was sent for.
    assert _exec(s, first["id"], payment["id"], "provider-a", first["version"])["state"] == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("point", ["approved", "submitted"])
def test_a_changed_receipt_for_a_known_payout_is_not_booked(monkeypatch, point):
    s = Scenario()
    _, payment, approved = _approved(s)
    store = {"approved": deepcopy(s.state)}
    s.provider.register("provider-a", _confirmed("receipt-1"))
    submit = s.provider.submit

    def sent(*args):
        store["submitted"] = deepcopy(s.state)
        return submit(*args)

    monkeypatch.setattr(s.provider, "submit", sent)
    _exec(s, approved["id"], payment["id"], "provider-a", approved["version"])
    s.repository.replace_for_test(store[point])
    row = s.state.refunds[TENANT, approved["id"]]
    for changed in (_confirmed("receipt-2"), RefundProviderResult("failed", None, NOW)):
        s.provider.register("provider-a", changed)
        held = _exec(s, row.id, payment["id"], "provider-a", row.version)
        assert held["state"] == "reconciliation_required" and not s.state.journals
        row = s.state.refunds[TENANT, approved["id"]]

    def callback(ref):
        return s.call("receive_refund_webhook", PSP, {
            "event_id": str(uuid4()), "refund_id": row.id, "provider_refund_ref": ref, "status": "confirmed",
            "amount": approved["approved_amount"], "provider_occurred_at": wire_time(NOW), "evidence_asset_id": ASSET})

    assert callback("receipt-2")["status"] == "quarantined" and not s.state.journals
    assert callback("receipt-1")["status"] == "accepted"
    assert s.state.refunds[TENANT, row.id].provider_refund_ref == "receipt-1"
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("storage", ["memory", "disk"])
def test_nobody_looks_up_or_sends_a_refund_while_another_command_is_sending_it(tmp_path, monkeypatch, storage):
    s = Scenario()
    if storage == "disk":
        _on_disk(s, tmp_path)
    _, payment, approved = _approved(s)
    s.provider.register("provider-a", _confirmed("psp-a"))
    submit, overlap = s.provider.submit, []

    def delayed(*args):
        # The request is on its way. The provider truthfully says it has not arrived.
        monkeypatch.setattr(s.provider, "submit", submit)
        s.provider.confirm_not_submitted("provider-a")
        row = s.state.refunds[TENANT, approved["id"]]
        assert row.status == "submitted"
        if storage == "disk":
            s.service.refund_journal = RefundDispatchJournal(path=s.service.refund_journal.path)
        overlap.append(_code(_exec, s, row.id, payment["id"], "provider-a", row.version, status="confirmed_absent"))
        return submit(*args)

    monkeypatch.setattr(s.provider, "submit", delayed)
    assert _exec(s, approved["id"], payment["id"], "provider-a", approved["version"])["state"] == "accounting_adjusted"
    assert overlap == ["refund_result_pending"]
    assert s.provider.submit_calls == s.provider.query_calls == ["provider-a"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("entry", ["execute", "callback", "execute, journal gone since the submission"])
def test_a_confirmation_the_journal_missed_is_added_by_the_replay(monkeypatch, entry):
    entry, gone = entry.partition(",")[0], "," in entry
    s = Scenario()
    _, payment, approved = _approved(s)
    s.provider.register("provider-a", _confirmed("psp-a") if entry == "execute" else "timeout")
    event = str(uuid4())

    def command(key="confirm-once"):
        if entry == "execute":
            return _exec(s, approved["id"], payment["id"], "provider-a", approved["version"], idem=key)
        return s.call("receive_refund_webhook", PSP, {
            "event_id": event, "refund_id": approved["id"], "provider_refund_ref": "psp-a", "status": "confirmed",
            "amount": approved["approved_amount"], "provider_occurred_at": wire_time(NOW), "evidence_asset_id": ASSET}, key=key)

    if entry == "callback":
        _exec(s, approved["id"], payment["id"], "provider-a", approved["version"])

    def unavailable(*args, **kwargs):
        raise DependencyUnavailableError("refund dispatch journal unavailable", code="refund_journal_unavailable")

    with monkeypatch.context() as broken:
        if gone:
            submit = s.provider.submit
            broken.setattr(s.provider, "submit", lambda *args: (
                broken.setattr(s.service.refund_journal, "_transaction", unavailable), submit(*args))[1])
        else:
            broken.setattr(s.service.refund_journal, "record_known", unavailable)
        for _ in range(2):
            assert _code(command) == "refund_journal_unavailable"
    assert s.state.refunds[TENANT, approved["id"]].status == "accounting_adjusted"
    queries = list(s.provider.query_calls)
    command()
    entry_row = s.service.refund_journal.inspect(TENANT, approved["id"])
    assert (entry_row.provider_key, entry_row.provider_refund_ref, entry_row.held) == ("provider-a", "psp-a", True)
    if entry == "callback":
        assert command("another-delivery")["status"] == "duplicate"
    assert s.provider.query_calls == queries and s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


def test_a_confirmation_the_store_lost_is_looked_up_and_booked_once(monkeypatch):
    s = Scenario()
    _, payment, approved = _approved(s)
    s.provider.register("provider-a", _confirmed("psp-a"))
    atomic, calls = s.repository.atomic, []

    def broken(callback):
        calls.append(None)
        if len(calls) == 2:  # the key was stored, its result is not
            raise DependencyUnavailableError("store unavailable", code="persistence_unavailable")
        return atomic(callback)

    with monkeypatch.context() as patch:
        patch.setattr(s.repository, "atomic", broken)
        assert _code(_exec, s, approved["id"], payment["id"], "provider-a", approved["version"]) == "persistence_unavailable"
    row = s.state.refunds[TENANT, approved["id"]]
    assert row.status == "submitted" and not s.state.journals
    assert _exec(s, row.id, payment["id"], "provider-a", row.version)["state"] == "accounting_adjusted"
    assert s.service.refund_journal.inspect(TENANT, row.id).provider_refund_ref == "psp-a"
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


def test_a_receipt_already_booked_for_another_refund_is_not_taken_from_the_provider():
    s = Scenario()
    _, first_payment, first = _approved(s)
    _, second_payment, second = _approved(s)
    for key in ("provider-a", "provider-b"):
        s.provider.register(key, _confirmed("receipt-shared"))
    assert _exec(s, first["id"], first_payment["id"], "provider-a", first["version"])["state"] == "accounting_adjusted"
    held = _exec(s, second["id"], second_payment["id"], "provider-b", second["version"])
    assert held["state"] == "reconciliation_required" and _posted(s) == [(40, 40)]
    # A callback names its refund itself, and still cannot use the receipt of another one.
    assert confirm(s, second, "receipt-shared") == "quarantined" and _posted(s) == [(40, 40)]
    assert confirm(s, second, "receipt-b") == "accepted"
    assert s.provider.submit_calls == ["provider-a", "provider-b"] and _posted(s) == [(40, 40), (40, 40)]


# ---- second independent review, of 1aa2c4e7: a withdrawn key and a rejected refund --------------


REJECT = {"decision": "reject", "reason_code": "no"}


def ask_again(s):
    """A newer decision about the payer reaches the refund, so its approval no longer counts."""
    decided = s.service._clock() + timedelta(seconds=1)
    s.service.refund_eligibility = SimpleNamespace(is_fake=True, refund_payment_eligibility=lambda context, payment_id: (
        RefundEligibility(context.tenant_id, payment_id, True, decided, decided + timedelta(days=1))))
    s.service._clock = lambda: decided + timedelta(seconds=1)


def withdrawn(s, ref="psp-withdrawn"):
    """The request was lost on its way. The provider attests that, and the refund goes back to its reviewer."""
    invoice, payment = s.paid([(1, "100", "5")], "TWD", ref)
    draft = s.draft(invoice, payment, [(0, None, "40", "0", "0")])
    refund = s.call("request_refund", OPERATOR, draft)
    s.call("approve_refund", REVIEWER, refund["id"], APPROVE, expected_version=refund["version"])

    def lost(*args):
        raise ConnectionError("synthetic drop")

    with pytest.MonkeyPatch.context() as broken:
        broken.setattr(s.provider, "submit", lost)
        assert pay(s, refund, "provider-a") == "refund_provider_unavailable"
    s.provider.confirm_not_submitted("provider-a")
    ask_again(s)
    assert pay(s, refund, "provider-a", status="confirmed_absent") == "refund_reapproval_required"
    row = s.state.refunds[TENANT, refund["id"]]
    assert (row.status, row.provider_idempotency_key) == ("approval_pending", "provider-a")
    assert s.provider.submit_calls == []
    return refund, draft


def decide(s, refund, decision=APPROVE):
    """The new state, or the code of the refusal."""
    version = s.state.refunds[TENANT, refund["id"]].version
    try:
        return s.call("approve_refund", REVIEWER, refund["id"], decision, expected_version=version)["state"]
    except ConflictError as refused:
        return refused.code


def pay(s, refund, key, status="not_submitted", command=None):
    version = s.state.refunds[TENANT, refund["id"]].version
    try:
        return _exec(s, refund["id"], refund["original_payment_id"], key, version, status=status, idem=command)["state"]
    except (ConflictError, DependencyUnavailableError) as refused:
        return refused.code


def ask(s, draft, command="request_refund"):
    try:
        return s.call(command, OPERATOR, draft)
    except ConflictError as refused:
        return refused.code


def lookup_only_once(s):
    with pytest.MonkeyPatch.context() as mode:
        mode.setenv("LONGHAO_REFUND_LOOKUP_ONLY", "1")
        s.service.refund_journal.inspect(TENANT, str(uuid4()))


def _image(journal):
    return journal._memory.serialize() if journal._memory is not None else journal.path.read_bytes()


def restore_journal(s, image, noticed_by):
    """``lookup_only`` stands for a snapshot of the whole device, whose mark still fits."""
    journal = s.service.refund_journal
    if journal._memory is not None:
        journal._memory.deserialize(image)
    else:
        journal.path.write_bytes(image)
    if noticed_by == "lookup_only":
        with sqlite3.connect(":memory:") as db:
            db.deserialize(image)
            journal._write_mark(journal._generation(db), journal._identity(journal.path))
        lookup_only_once(s)


@pytest.mark.parametrize("first", ["request again", "reject"])
@pytest.mark.parametrize("noticed_by", ["mark", "lookup_only"])
@pytest.mark.parametrize("storage", ["memory", "disk"])
def test_a_withdrawn_key_may_have_been_sent_once_the_journal_was_restored(tmp_path, storage, noticed_by, first):
    s = Scenario()
    if storage == "disk":
        _on_disk(s, tmp_path)
    refund, draft = withdrawn(s)
    store, image = deepcopy(s.state), _image(s.service.refund_journal)
    s.provider.register("provider-a", "timeout")
    s.provider.register("provider-b", _confirmed("psp-b"))
    assert (decide(s, refund), pay(s, refund, "provider-a", "confirmed_absent")) == ("approved", "reconciliation_required")

    s.repository.replace_for_test(store)
    restore_journal(s, image, noticed_by)
    if first == "reject":
        assert decide(s, refund, REJECT) == "refund_result_pending"
    assert ask(s, draft, "preview_refund") == ask(s, draft) == "refund_result_pending"
    assert decide(s, refund) == "approved"
    assert pay(s, refund, "provider-b") == "provider_idempotency_key_mismatch"
    assert s.provider.submit_calls == ["provider-a"] and not s.state.journals

    # The original key finds the transfer, and the amount is free again.
    s.provider.register("provider-a", _confirmed("psp-a"))
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    assert ask(s, draft)["state"] == "approval_pending"
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("journal", ["restored", "lookup_only", "older", "lost"])
@pytest.mark.parametrize("approved_during", [False, True])
def test_a_withdrawn_key_that_never_arrived_can_still_be_sent_or_rejected(monkeypatch, journal, approved_during):
    """The provider's word about the original key settles it, whatever became of the journal."""
    s = Scenario()
    noted, note = [], s.service.refund_journal.note
    monkeypatch.setattr(s.service.refund_journal, "note", lambda *args: (note(*args), noted.append(_image(s.service.refund_journal))))
    refund, draft = withdrawn(s)
    monkeypatch.undo()
    if journal == "restored":
        decide(s, refund)
        image = _image(s.service.refund_journal)
        s.service.refund_journal.note(TENANT, str(uuid4()), RefundTerms(str(uuid4()), Decimal("1"), "TWD"))
        restore_journal(s, image, "mark")
    elif journal == "older":
        restore_journal(s, noted[0], "mark")
    elif journal == "lost":
        s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    else:
        lookup_only_once(s)

    def approve():
        with pytest.MonkeyPatch.context() as mode:
            mode.setenv("LONGHAO_REFUND_LOOKUP_ONLY", "1" if approved_during else "0")
            assert decide(s, refund) in {"approved", "refund_not_pending"}

    approve()
    # Another newer decision. The attested key goes back to the reviewer, who may reject this time.
    ask_again(s)
    assert pay(s, refund, "provider-a", "confirmed_absent") == "refund_reapproval_required"
    store, image = deepcopy(s.state), _image(s.service.refund_journal)
    approve()
    s.provider.register("provider-a", _confirmed("psp-a"))
    assert pay(s, refund, "provider-a", "confirmed_absent") == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]

    other = Scenario()
    other.repository.replace_for_test(store)
    other.service.refund_journal._memory.deserialize(image)
    other.service.refund_journal._memory_mark = (other.service.refund_journal._generation(other.service.refund_journal._memory), "memory")
    assert decide(other, refund, REJECT) == "rejected"
    again = ask(other, draft)
    other.provider.register("provider-b", _confirmed("psp-b"))
    assert (decide(other, again), pay(other, again, "provider-b")) == ("approved", "accounting_adjusted")
    assert other.provider.submit_calls == ["provider-b"] and _posted(other) == [(40, 40)]


@pytest.mark.parametrize("decision", ["reject", "request_changes"])
@pytest.mark.parametrize("before", ["never sent", "withdrawn"])
@pytest.mark.parametrize("journal", ["kept", "lost", "lookup_only", "moved"])
def test_a_rejected_refund_keeps_its_amount_free_whatever_becomes_of_the_journal(tmp_path, journal, before, decision):
    s = Scenario()
    _on_disk(s, tmp_path)
    if before == "withdrawn":
        refund, draft = withdrawn(s)
    else:
        invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-never-sent")
        draft = s.draft(invoice, payment, [(0, None, "40", "0", "0")])
        refund = ask(s, draft)
    assert decide(s, refund, {"decision": decision, "reason_code": "no"}) == "rejected"
    if journal == "lost":
        s.service.refund_journal = RefundDispatchJournal(path=tmp_path / "new" / "refund-dispatch.sqlite3")
    elif journal == "moved":
        shutil.copytree(tmp_path / "volume", tmp_path / "moved")
        s.service.refund_journal = RefundDispatchJournal(path=tmp_path / "moved" / "refund-dispatch.sqlite3")
    elif journal == "lookup_only":
        lookup_only_once(s)
    again = ask(s, draft)
    assert again != "refund_result_pending"
    s.provider.register("provider-b", _confirmed("psp-b"))
    assert (decide(s, again), pay(s, again, "provider-b")) == ("approved", "accounting_adjusted")
    assert s.provider.submit_calls == ["provider-b"] and _posted(s) == [(40, 40)]


def test_a_rejected_refund_the_journal_knows_as_sent_still_occupies_its_amount():
    s = Scenario()
    withdraw, sent = s.service.refund_journal.withdraw, []
    s.service.refund_journal.withdraw = lambda *args: (sent.append(_image(s.service.refund_journal)), withdraw(*args))
    refund, draft = withdrawn(s)
    assert decide(s, refund, REJECT) == "rejected"
    restore_journal(s, sent[0], "mark")
    assert ask(s, draft) == "refund_result_pending"


@pytest.mark.parametrize("noticed_by", ["mark", "lookup_only"])
@pytest.mark.parametrize("point", ["noted", "withdrawn"])
def test_a_refund_only_a_restored_journal_remembers_still_occupies_its_amount(point, noticed_by):
    """The store went back to before the request, the journal to before the payout."""
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-only-noted")
    draft, before = s.draft(invoice, payment, [(0, None, "40", "0", "0")]), deepcopy(s.state)
    if point == "withdrawn":
        s.paid = lambda *args: (invoice, payment)
        refund, _ = withdrawn(s)
    else:
        refund = ask(s, draft)
    image = _image(s.service.refund_journal)
    s.provider.register("provider-a", "timeout")
    status = "confirmed_absent" if point == "withdrawn" else "not_submitted"
    assert (decide(s, refund), pay(s, refund, "provider-a", status)) == ("approved", "reconciliation_required")
    s.repository.replace_for_test(before)
    restore_journal(s, image, noticed_by)
    assert ask(s, draft, "preview_refund") == ask(s, draft) == "refund_result_pending"
    assert s.provider.submit_calls == ["provider-a"] and not s.state.journals
    assert ask(s, s.draft(invoice, payment, [(0, None, "30", "0", "0")]))["state"] == "approval_pending"


def test_a_refund_that_was_noted_but_never_stored_leaves_its_amount_free():
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-unstored")
    draft, before = s.draft(invoice, payment, [(0, None, "40", "0", "0")]), deepcopy(s.state)
    ask(s, draft)
    s.repository.replace_for_test(before)
    assert ask(s, draft)["state"] == "approval_pending"


# ---- third independent review, of b642a720: six more ways around the guard ----------------------------


EXCEEDS = "refund_amount_exceeds_payment"
REFUSED = {"payment_not_refundable", "provider_idempotency_key_mismatch", "refund_reconciliation_required"}


def copied_around_a_commit(journal, method, folder, number=1):
    """Copy the volume right before and right after a commit of ``method``, wherever its process could have stopped.

    Each command commits twice. The first only finds the journal in order, the second writes.
    """
    connect, run, commits = sqlite3.connect, getattr(journal, method), []

    class Watched(sqlite3.Connection):
        def execute(self, statement, *args):
            if statement != "COMMIT":
                return super().execute(statement, *args)
            commits.append(None)
            wanted = len(commits) == number + 1
            if wanted:
                shutil.copytree(journal.path.parent, folder / "before")
            result = super().execute(statement, *args)
            if wanted:
                shutil.copytree(journal.path.parent, folder / "after")
            return result

    def watched(*args, **kwargs):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(sqlite3, "connect", lambda *a, **k: connect(*a, **k, factory=Watched))
            return run(*args, **kwargs)

    return watched


def logical_copy(path, target):
    """A text dump keeps every row. It drops the file's own counters and everything beside the file."""
    target.parent.mkdir(parents=True)
    with sqlite3.connect(path) as source, sqlite3.connect(target) as copy:
        copy.executescript("\n".join(source.iterdump()))


def doubtful_journal(s, tmp_path, copy, prepare):
    """Pay with provider-a and return an approved backup's store, next to a journal copied before that payout."""
    journal, backup = _on_disk(s, tmp_path), tmp_path / "backup"
    backup.mkdir()
    refund, draft = prepare()
    if copy == "after another commit":
        invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-neighbour")
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(journal, "note", copied_around_a_commit(journal, "note", backup))
            ask(s, s.draft(invoice, payment, [(0, None, "10", "0", "0")]))
    elif copy == "dump":
        logical_copy(journal.path, backup / "after" / journal.path.name)
    s.provider.register("provider-a", "timeout")
    with pytest.MonkeyPatch.context() as patch:
        if copy == "before the claim is committed":
            patch.setattr(journal, "claim_for_submit", copied_around_a_commit(journal, "claim_for_submit", backup))
        assert pay(s, refund, "provider-a") == "reconciliation_required"
    s.provider.register("provider-a", _confirmed("receipt-a"))
    s.provider.register("provider-b", _confirmed("receipt-b"))
    folder = backup / ("before" if copy == "before the claim is committed" else "after")
    assert (folder / journal.path.name).exists()
    return refund, draft, folder / journal.path.name


DOUBTFUL = ["dump", "before the claim is committed", "after another commit"]


@pytest.mark.parametrize("copy", DOUBTFUL)
def test_a_journal_copied_at_any_moment_is_no_proof_of_a_first_payout(tmp_path, copy):
    s, store = Scenario(), []

    def prepare():
        invoice, payment, approved = _approved(s)
        store.append(deepcopy(s.state))
        return approved, s.draft(invoice, payment, [(0, None, "40", "0", "0")])

    refund, draft, path = doubtful_journal(s, tmp_path, copy, prepare)
    s.repository.replace_for_test(store[0])
    s.service.refund_journal = RefundDispatchJournal(path=path)
    for _ in range(2):
        assert pay(s, refund, "provider-b") == "refund_reconciliation_required"
    assert ask(s, draft) == "refund_result_pending"
    assert s.provider.submit_calls == ["provider-a"] and not s.state.journals
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]
    # What is asked for from now on is a first payout like any other.
    _, _, later = _approved(s, "10")
    assert pay(s, later, "provider-b") == "accounting_adjusted"


def _unrecorded_payout(s, amount="40"):
    """The store is as it was after the payment and before the request. The journal knows of the payout."""
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-unrecorded")
    before = deepcopy(s.state)

    def draft(value):
        return s.draft(invoice, payment, [(0, None, value, "0", "0")])

    refund = ask(s, draft(amount))
    s.provider.register("provider-a", _confirmed("receipt-a"))
    s.provider.register("provider-b", _confirmed("receipt-b"))
    assert (decide(s, refund), pay(s, refund, "provider-a")) == ("approved", "accounting_adjusted")
    s.repository.replace_for_test(before)
    return draft


def test_a_payout_the_store_lost_still_reduces_what_can_be_refunded():
    s = Scenario()
    draft = _unrecorded_payout(s)
    assert ask(s, draft("90"), "preview_refund") == ask(s, draft("90")) == ask(s, draft("65.01")) == EXCEEDS
    assert ask(s, draft("30"), "preview_refund")["available_payment_amount"]["amount"] == "65"
    refund = ask(s, draft("30"))
    assert (decide(s, refund), pay(s, refund, "provider-b")) == ("approved", "accounting_adjusted")
    # The refund the store holds is counted once, not again from the journal.
    assert ask(s, draft("36")) == EXCEEDS
    assert ask(s, draft("35"))["state"] == "approval_pending"
    assert s.provider.submit_calls == ["provider-a", "provider-b"] and _posted(s) == [(30, 30)]


@pytest.mark.parametrize("noticed_by", ["mark", "lookup_only"])
def test_a_doubtful_refund_the_store_lost_also_reduces_what_can_be_refunded(noticed_by):
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-doubtful")
    before = deepcopy(s.state)
    refund = ask(s, s.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    image = _image(s.service.refund_journal)
    s.provider.register("provider-a", _confirmed("receipt-a"))
    assert (decide(s, refund), pay(s, refund, "provider-a")) == ("approved", "accounting_adjusted")
    s.repository.replace_for_test(before)
    restore_journal(s, image, noticed_by)
    assert ask(s, s.draft(invoice, payment, [(0, None, "90", "0", "0")])) == EXCEEDS
    assert ask(s, s.draft(invoice, payment, [(0, None, "65", "0", "0")]))["state"] == "approval_pending"


def test_a_restored_approval_is_not_paid_beyond_the_payment():
    """90 was approved, sent back and rejected. Then 40 was paid. The backup only knows the approved 90."""
    s = Scenario()
    invoice, payment, large = _approved(s, "90")
    store = deepcopy(s.state)
    ask_again(s)
    assert pay(s, large, "provider-b") == "refund_reapproval_required"
    assert decide(s, large, REJECT) == "rejected"
    small = ask(s, s.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    s.provider.register("provider-a", _confirmed("receipt-a"))
    s.provider.register("provider-b", _confirmed("receipt-b"))
    assert (decide(s, small), pay(s, small, "provider-a")) == ("approved", "accounting_adjusted")

    s.repository.replace_for_test(store)
    s.service.refund_eligibility = Scenario().service.refund_eligibility
    assert pay(s, large, "provider-b") == EXCEEDS
    assert s.provider.submit_calls == ["provider-a"] and not s.state.journals


@pytest.mark.parametrize("answer", ["confirmed", "failed"])
def test_the_transfer_of_a_lost_refund_never_settles_another_of_the_same_terms(monkeypatch, answer):
    s = Scenario()
    invoice, payment, first = _approved(s)
    store, draft = deepcopy(s.state), s.draft(invoice, payment, [(0, None, "40", "0", "0")])
    s.provider.register("provider-a", _confirmed("receipt-a"))
    s.provider.register("provider-b", _confirmed("receipt-b") if answer == "confirmed" else RefundProviderResult("failed", None, NOW))
    s.provider.register("provider-c", _confirmed("receipt-c"))
    assert pay(s, first, "provider-a") == "accounting_adjusted"
    second = ask(s, draft)
    assert (decide(s, second), pay(s, second, "provider-b")) == (
        "approved", "accounting_adjusted" if answer == "confirmed" else "failed")

    s.repository.replace_for_test(store)
    s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    monkeypatch.setenv("LONGHAO_REFUND_LOOKUP_ONLY", "1")
    assert pay(s, first, "provider-b") == "refund_reconciliation_required"
    row = s.state.refunds[TENANT, first["id"]]
    assert (row.status, row.provider_idempotency_key) == ("approved", None) and not s.state.journals
    monkeypatch.delenv("LONGHAO_REFUND_LOOKUP_ONLY")
    assert ask(s, draft) == "refund_result_pending"
    assert pay(s, first, "provider-c") == "refund_reconciliation_required"
    # The first refund's own transfer is still found.
    assert pay(s, first, "provider-a") == "accounting_adjusted"
    assert s.state.refunds[TENANT, first["id"]].provider_refund_ref == "receipt-a"
    assert s.provider.submit_calls == ["provider-a", "provider-b"] and _posted(s) == [(40, 40)]


def test_a_provider_that_only_repeats_the_terms_does_not_identify_a_refund(monkeypatch):
    """Without the refund's own reference the answer could belong to another refund of this payment."""
    s = Scenario()
    _, payment, refund = _approved(s)
    store = deepcopy(s.state)
    s.provider.register("provider-a", _confirmed("receipt-a"))
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    s.repository.replace_for_test(store)
    s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    query = s.provider.query
    for said in (None, payment["id"]):
        with monkeypatch.context() as patch:
            patch.setattr(s.provider, "query", lambda key: replace(query(key), reference=said))
            assert pay(s, refund, "provider-a") == "refund_reconciliation_required"
    assert not s.state.journals
    assert pay(s, refund, "provider-a") == "accounting_adjusted"


def _shared_receipt(s):
    refunds = [_approved(s)[2] for _ in range(2)]
    for key in ("provider-a", "provider-b"):
        s.provider.register(key, _confirmed("receipt-shared"))
    return refunds


def test_a_receipt_is_booked_once_although_the_journal_was_gone_after_the_submission(monkeypatch):
    s = Scenario()
    first, second = _shared_receipt(s)
    assert pay(s, first, "provider-a") == "accounting_adjusted"
    submit = s.provider.submit

    def unavailable(*args, **kwargs):
        raise DependencyUnavailableError("refund dispatch journal unavailable", code="refund_journal_unavailable")

    def command():
        return _exec(s, second["id"], second["original_payment_id"], "provider-b", second["version"], idem="shared-once")

    with monkeypatch.context() as broken:
        broken.setattr(s.provider, "submit", lambda *args: (
            broken.setattr(s.service.refund_journal, "_transaction", unavailable), submit(*args))[1])
        assert _code(command) == "refund_journal_unavailable"
    assert command()["state"] == "reconciliation_required" and _posted(s) == [(40, 40)]
    assert s.service.refund_journal.inspect(TENANT, second["id"]).provider_refund_ref is None
    assert pay(s, second, "provider-b") == "reconciliation_required" and _posted(s) == [(40, 40)]
    # Its own receipt settles it.
    s.provider.register("provider-b", _confirmed("receipt-b"))
    assert pay(s, second, "provider-b") == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-a", "provider-b"] and _posted(s) == [(40, 40), (40, 40)]


def test_a_receipt_only_the_journal_remembers_is_not_booked_during_an_outage(monkeypatch):
    """The store lost the refund that owns the receipt, and the journal stops right after the submission."""
    s = Scenario()
    _, _, second = _approved(s)
    before = deepcopy(s.state)
    _, _, first = _approved(s)
    for key in ("provider-a", "provider-b"):
        s.provider.register(key, _confirmed("receipt-shared"))
    assert pay(s, first, "provider-a") == "accounting_adjusted"
    s.repository.replace_for_test(before)
    submit = s.provider.submit

    def unavailable(*args, **kwargs):
        raise DependencyUnavailableError("refund dispatch journal unavailable", code="refund_journal_unavailable")

    with monkeypatch.context() as broken:
        broken.setattr(s.provider, "submit", lambda *args: (
            broken.setattr(s.service.refund_journal, "_transaction", unavailable), submit(*args))[1])
        assert pay(s, second, "provider-b") == "refund_journal_unavailable"
    assert s.state.refunds[TENANT, second["id"]].status == "reconciliation_required" and not s.state.journals


def together_at_the_last_step(monkeypatch, *services):
    """Hold both commands between their last check and their final transaction."""
    gate = Barrier(2, timeout=60)
    for service in services:
        def finish(context, operation, *args, run=service._run_command, **kwargs):
            if operation == "execute_refund":
                gate.wait()
            return run(context, operation, *args, **kwargs)
        monkeypatch.setattr(service, "_run_command", finish)


@pytest.mark.parametrize("looked_up", [False, True])
def test_two_commands_with_one_receipt_book_it_once(monkeypatch, looked_up):
    s = Scenario()
    refunds = _shared_receipt(s)
    if looked_up:
        for refund, key in zip(refunds, ("provider-a", "provider-b"), strict=True):
            s.provider.register(key, "timeout")
            assert pay(s, refund, key) == "reconciliation_required"
            s.provider.register(key, _confirmed("receipt-shared"))
    with monkeypatch.context() as patch:
        together_at_the_last_step(patch, s.service)
        with ThreadPoolExecutor(2) as pool:
            states = list(pool.map(lambda pair: pay(s, *pair), zip(refunds, ("provider-a", "provider-b"), strict=True)))
    assert sorted(states) == ["accounting_adjusted", "reconciliation_required"] and _posted(s) == [(40, 40)]
    assert sorted(s.provider.submit_calls) == ["provider-a", "provider-b"]


def stored_but_never_sent(s):
    """The store kept the original key. The request was lost on its way, and then the journal as well."""
    invoice, payment, refund = _approved(s)

    def lost(*args):
        raise ConnectionError("synthetic drop")

    with pytest.MonkeyPatch.context() as broken:
        broken.setattr(s.provider, "submit", lost)
        assert pay(s, refund, "provider-a") == "refund_provider_unavailable"
    return refund, s.draft(invoice, payment, [(0, None, "40", "0", "0")])


def sent_back_without_a_journal(s, refund):
    s.provider.confirm_not_submitted("provider-a")
    ask_again(s)
    assert pay(s, refund, "provider-a", "confirmed_absent") == "refund_reapproval_required"


@pytest.mark.parametrize("decision", ["reject", "request_changes", "approve"])
def test_an_attested_key_can_be_decided_on_although_the_journal_was_lost(decision):
    s = Scenario()
    refund, draft = stored_but_never_sent(s)
    s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    sent_back_without_a_journal(s, refund)
    s.provider.register("provider-a", _confirmed("receipt-a"))
    s.provider.register("provider-b", _confirmed("receipt-b"))
    if decision == "approve":
        assert decide(s, refund) == "approved"
        assert pay(s, refund, "provider-b") == "provider_idempotency_key_mismatch"
        assert pay(s, refund, "provider-a", "confirmed_absent") == "accounting_adjusted"
        assert s.provider.submit_calls == ["provider-a"]
    else:
        assert decide(s, refund, {"decision": decision, "reason_code": "no"}) == "rejected"
        again = ask(s, draft)
        assert (decide(s, again), pay(s, again, "provider-b")) == ("approved", "accounting_adjusted")
        assert s.provider.submit_calls == ["provider-b"]
    assert _posted(s) == [(40, 40)]


def test_a_stored_key_without_the_providers_word_cannot_be_rejected_when_the_journal_was_lost():
    s = Scenario()
    refund, draft = stored_but_never_sent(s)
    s.repository.atomic(lambda state: setattr(state.refunds[TENANT, refund["id"]], "status", "approval_pending"))
    s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    for decision in ("reject", "request_changes"):
        assert decide(s, refund, {"decision": decision, "reason_code": "no"}) == "refund_result_pending"
    assert ask(s, draft) == "refund_result_pending" and s.provider.submit_calls == []


def dispute(s, refund):
    payment = s.state.payments[TENANT, refund["original_payment_id"]]
    return s.call("receive_payment_webhook", PSP, {
        "event_id": str(uuid4()), "payment_intent_id": payment.id, "status": "disputed",
        "provider_transaction_ref": payment.provider_transaction_id, "amount": money_to_api(payment.amount, payment.currency),
        "provider_occurred_at": wire_time(NOW), "evidence_asset_id": ASSET})["status"]


def confirm(s, refund, ref, **changes):
    return s.call("receive_refund_webhook", PSP, {
        "event_id": str(uuid4()), "refund_id": refund["id"], "provider_refund_ref": ref, "status": "confirmed",
        "amount": refund["requested_amount"], "provider_occurred_at": wire_time(NOW), "evidence_asset_id": ASSET, **changes})["status"]


@pytest.mark.parametrize("journal", ["kept", "lost"])
def test_a_dispute_after_a_restore_does_not_hide_the_payout_that_was_made(journal):
    s = Scenario()
    _, _, refund = _approved(s)
    store = deepcopy(s.state)
    s.provider.register("provider-a", _confirmed("receipt-a"))
    s.provider.register("provider-b", _confirmed("receipt-b"))
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    s.repository.replace_for_test(store)
    if journal == "lost":
        s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    assert dispute(s, refund) == "accepted"
    assert pay(s, refund, "provider-b") in REFUSED and not s.state.journals
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    assert pay(s, refund, "provider-a") == "refund_not_executable"
    assert confirm(s, refund, "receipt-a") == "quarantined"
    assert s.state.payments[TENANT, refund["original_payment_id"]].status == "disputed"
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("disputed", [False, True])
def test_a_callback_settles_the_payout_the_restored_approval_forgot(disputed):
    s = Scenario()
    _, _, refund = _approved(s)
    store = deepcopy(s.state)
    s.provider.register("provider-a", "timeout")
    assert confirm(s, refund, "receipt-a") == "quarantined"  # nothing was sent yet
    assert pay(s, refund, "provider-a") == "reconciliation_required"
    s.repository.replace_for_test(store)
    if disputed:
        assert dispute(s, refund) == "accepted"
    wrong = {"amount": money_to_api(Decimal("39"), "TWD")}
    assert confirm(s, refund, "receipt-a", **wrong) == "quarantined"
    row = s.state.refunds[TENANT, refund["id"]]
    assert (row.status, row.provider_idempotency_key, row.version) == ("approved", None, refund["version"])
    assert (confirm(s, refund, "receipt-a"), confirm(s, refund, "receipt-a")) == ("accepted", "quarantined")
    row = s.state.refunds[TENANT, refund["id"]]
    assert (row.status, row.provider_idempotency_key, row.provider_refund_ref) == ("accounting_adjusted", "provider-a", "receipt-a")
    assert s.state.payments[TENANT, refund["original_payment_id"]].status == ("disputed" if disputed else "paid")
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("attested", [False, True])
def test_a_disputed_payment_gets_no_new_payout_after_a_restore(attested):
    """The original key never arrived. The dispute came first, so it is not sent now."""
    s = Scenario()
    _, _, refund = _approved(s)
    store = deepcopy(s.state)

    def lost(*args):
        raise ConnectionError("synthetic drop")

    with pytest.MonkeyPatch.context() as broken:
        broken.setattr(s.provider, "submit", lost)
        assert pay(s, refund, "provider-a") == "refund_provider_unavailable"
    s.repository.replace_for_test(store)
    assert dispute(s, refund) == "accepted"
    if attested:
        s.provider.confirm_not_submitted("provider-a")
    for _ in range(2):
        pay(s, refund, "provider-a", "confirmed_absent")
    assert pay(s, refund, "provider-b") in REFUSED
    assert s.provider.submit_calls == [] and not s.state.journals


@pytest.mark.parametrize("journal", ["kept", "lost"])
def test_a_dispute_after_a_restore_to_before_the_approval_does_not_hide_the_payout_either(journal):
    """It cannot be rejected, because it may have been sent. So it has to be approvable, or nobody can look it up."""
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-before-approval-disputed")
    refund = ask(s, s.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    store = deepcopy(s.state)
    s.provider.register("provider-a", _confirmed("receipt-a"))
    s.provider.register("provider-b", _confirmed("receipt-b"))
    assert (decide(s, refund), pay(s, refund, "provider-a")) == ("approved", "accounting_adjusted")
    s.repository.replace_for_test(store)
    if journal == "lost":
        s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    assert dispute(s, refund) == "accepted"
    assert decide(s, refund, REJECT) == "refund_result_pending"
    assert decide(s, refund) == "approved"
    assert pay(s, refund, "provider-b") in REFUSED and not s.state.journals
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    assert s.state.payments[TENANT, payment["id"]].status == "disputed"
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


def test_a_refund_that_was_never_sent_is_not_approved_during_a_dispute():
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "psp-never-sent-disputed")
    refund = ask(s, s.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    assert dispute(s, refund) == "accepted"
    assert decide(s, refund) == "payment_not_refundable"
    assert decide(s, refund, REJECT) == "rejected"


# ---- fourth review, of f9ef3de7: a payout without a receipt, a payer no longer eligible, a mistaken key ----


def stored_journal(s, tmp_path, storage):
    return _on_disk(s, tmp_path) if storage == "disk" else s.service.refund_journal


@pytest.mark.parametrize("later", ["query", "callback", "query without a receipt"])
@pytest.mark.parametrize("storage", ["memory", "disk"])
def test_a_payout_confirmed_without_a_receipt_is_booked_once_after_a_restore(tmp_path, storage, later):
    s = Scenario()
    journal = stored_journal(s, tmp_path, storage)
    invoice, payment, refund = _approved(s)
    store = deepcopy(s.state)
    s.provider.register("provider-a", _confirmed(None))
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    booked, entry = s.state.refunds[TENANT, refund["id"]].provider_refund_ref, journal.inspect(TENANT, refund["id"])

    s.repository.replace_for_test(store)
    receipt = None if later == "query without a receipt" else "receipt-a"
    s.provider.register("provider-a", _confirmed(receipt))
    assert pay(s, refund, "provider-b") == "provider_idempotency_key_mismatch"
    if later == "callback":
        assert confirm(s, refund, "receipt-a") == "accepted"
    else:
        assert pay(s, refund, "provider-a") == "accounting_adjusted"
    assert pay(s, refund, "provider-a") == "refund_not_executable"
    assert confirm(s, refund, "receipt-a") == "quarantined"
    assert s.state.refunds[TENANT, refund["id"]].provider_refund_ref == receipt
    assert journal.inspect(TENANT, refund["id"]).provider_refund_ref == receipt
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]
    # Nothing ever stood in for the receipt the provider had not given.
    assert booked is None and (entry.provider_key, entry.sent, entry.held, entry.provider_refund_ref) == ("provider-a", True, True, None)


def test_a_receipt_the_provider_gave_later_is_fixed_and_belongs_to_one_refund():
    s = Scenario()
    _, _, refund = _approved(s)
    _, _, other = _approved(s)
    store = deepcopy(s.state)
    s.provider.register("provider-a", _confirmed(None))
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    s.repository.replace_for_test(store)
    s.provider.register("provider-a", _confirmed("receipt-a"))
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    s.provider.register("provider-b", _confirmed("receipt-a"))
    assert pay(s, other, "provider-b") == "reconciliation_required" and _posted(s) == [(40, 40)]
    s.repository.replace_for_test(store)
    s.provider.register("provider-a", _confirmed("receipt-changed"))
    assert pay(s, refund, "provider-a") == "reconciliation_required"
    assert confirm(s, refund, "receipt-changed") == "quarantined" and not s.state.journals
    assert confirm(s, refund, "receipt-a") == "accepted" and _posted(s) == [(40, 40)]
    assert s.provider.submit_calls == ["provider-a", "provider-b"]


def test_a_payout_confirmed_without_a_receipt_cannot_fail_after_a_restore():
    """Otherwise its amount would be free for a second payout."""
    s = Scenario()
    invoice, payment, refund = _approved(s)
    store = deepcopy(s.state)
    s.provider.register("provider-a", _confirmed(None))
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    s.repository.replace_for_test(store)
    s.provider.register("provider-a", RefundProviderResult("failed", None, NOW))
    assert confirm(s, refund, "receipt-a", status="failed") == "quarantined"
    assert pay(s, refund, "provider-a") == "reconciliation_required"
    assert ask(s, s.draft(invoice, payment, [(0, None, "40", "0", "0")])) == "refund_result_pending"
    assert s.provider.submit_calls == ["provider-a"] and not s.state.journals


def payer_is(s, state):
    """``denied`` and ``expired`` are two ways of being no longer eligible. ``cleared`` has no dated decision."""
    now = s.service._clock()
    answers = {"denied": (False,), "expired": (True, now - timedelta(days=1), now), "cleared": (True,)}

    def answer(context, payment_id):
        if state == "outage":
            raise RuntimeError("synthetic outage")
        return RefundEligibility(context.tenant_id, payment_id, *answers[state])

    s.service.refund_eligibility = SimpleNamespace(is_fake=True, refund_payment_eligibility=answer)


def _pending(s, ref="psp-pending"):
    invoice, payment = s.paid([(1, "100", "5")], "TWD", ref)
    draft = s.draft(invoice, payment, [(0, None, "40", "0", "0")])
    refund = ask(s, draft)
    for key in "ab":
        s.provider.register(f"provider-{key}", _confirmed(f"receipt-{key}"))
    return refund, draft, deepcopy(s.state)


@pytest.mark.parametrize("storage", ["memory", "disk"])
@pytest.mark.parametrize("journal", ["kept", "lost"])
@pytest.mark.parametrize("payer", ["denied", "expired"])
def test_a_payer_no_longer_eligible_does_not_hide_the_payout_of_a_restored_request(tmp_path, payer, journal, storage):
    s = Scenario()
    stored_journal(s, tmp_path, storage)
    refund, draft, store = _pending(s)
    assert (decide(s, refund), pay(s, refund, "provider-a")) == ("approved", "accounting_adjusted")
    s.repository.replace_for_test(store)
    if journal == "lost":
        s.service.refund_journal = RefundDispatchJournal(synthetic=True)
        stored_journal(s, tmp_path / "new", storage)
    payer_is(s, payer)
    assert decide(s, refund, REJECT) == ask(s, draft) == "refund_result_pending"
    assert decide(s, refund) == "approved"
    row = s.state.refunds[TENANT, refund["id"]]
    assert (row.approved_by, row.approved_amount) == (REVIEWER.actor_id, None)
    assert pay(s, refund, "provider-b") in REFUSED and not s.state.journals
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    assert pay(s, refund, "provider-a") == "refund_not_executable"
    row = s.state.refunds[TENANT, refund["id"]]
    assert (row.provider_refund_ref, row.approved_amount) == ("receipt-a", Decimal("40"))
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


def test_a_callback_settles_a_restored_request_once_it_may_be_looked_up():
    s = Scenario()
    refund, _, store = _pending(s)
    assert (decide(s, refund), pay(s, refund, "provider-a")) == ("approved", "accounting_adjusted")
    s.repository.replace_for_test(store)
    payer_is(s, "denied")
    assert confirm(s, refund, "receipt-a") == "quarantined"  # the entry would have no approver
    assert decide(s, refund) == "approved"
    assert (confirm(s, refund, "receipt-a"), confirm(s, refund, "receipt-a")) == ("accepted", "quarantined")
    assert s.state.refunds[TENANT, refund["id"]].approved_amount == Decimal("40")
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("decision", ["reject", "approve"])
@pytest.mark.parametrize("why", ["denied", "disputed"])
def test_an_approval_to_look_up_never_pays_even_when_the_payer_is_cleared_again(why, decision):
    """The original key never arrived. Sending it now needs an approval given while the payer was eligible."""
    s = Scenario()
    refund, draft, store = _pending(s)
    assert decide(s, refund) == "approved"

    def lost(*args):
        raise ConnectionError("synthetic drop")

    with pytest.MonkeyPatch.context() as broken:
        broken.setattr(s.provider, "submit", lost)
        assert pay(s, refund, "provider-a") == "refund_provider_unavailable"
    s.repository.replace_for_test(store)
    status = s.state.payments[TENANT, refund["original_payment_id"]].status
    if why == "denied":
        payer_is(s, "denied")
    else:
        assert dispute(s, refund) == "accepted"
    assert decide(s, refund) == "approved"
    payer_is(s, "cleared")
    s.repository.atomic(lambda state: setattr(state.payments[TENANT, refund["original_payment_id"]], "status", status))
    s.provider.confirm_not_submitted("provider-a")
    assert pay(s, refund, "provider-b") == "provider_idempotency_key_mismatch"
    assert pay(s, refund, "provider-a", "confirmed_absent") == "refund_reapproval_required"
    assert s.provider.submit_calls == [] and not s.state.journals
    if decision == "reject":
        assert decide(s, refund, REJECT) == "rejected"
        assert ask(s, draft)["state"] == "approval_pending"
        return
    payer_is(s, "denied")
    assert decide(s, refund) == "payment_not_refundable"  # now it is known that nothing was sent
    payer_is(s, "cleared")
    assert decide(s, refund) == "approved"
    assert pay(s, refund, "provider-a", "confirmed_absent") == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("journal", ["kept", "lost"])
def test_an_eligibility_outage_is_no_reason_to_approve_only_a_lookup(journal):
    s = Scenario()
    refund, _, store = _pending(s)
    assert (decide(s, refund), pay(s, refund, "provider-a")) == ("approved", "accounting_adjusted")
    s.repository.replace_for_test(store)
    if journal == "lost":
        s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    payer_is(s, "outage")
    assert _code(decide, s, refund) == "refund_eligibility_unavailable"
    assert s.state.refunds[TENANT, refund["id"]].status == "approval_pending"


@pytest.mark.parametrize("payer", ["denied", "expired"])
def test_a_refund_that_was_never_sent_is_not_approved_for_an_ineligible_payer(payer):
    s = Scenario()
    refund, _, _ = _pending(s)
    payer_is(s, payer)
    assert decide(s, refund) == "payment_not_refundable"
    assert s.state.refunds[TENANT, refund["id"]].status == "approval_pending"
    assert decide(s, refund, REJECT) == "rejected" and s.provider.submit_calls == []


@pytest.mark.parametrize("answer", ["confirmed", "unknown", "failed"])
@pytest.mark.parametrize("storage", ["memory", "disk"])
def test_a_key_of_another_transfer_does_not_block_the_first_payout(tmp_path, storage, answer):
    s = Scenario()
    journal = stored_journal(s, tmp_path, storage)
    _, _, refund = _approved(s)
    s.provider.register("foreign-key", RefundProviderResult(answer, "receipt-foreign" if answer == "confirmed" else None, NOW))
    s.provider.submit("foreign-key", Decimal("40"), "TWD", "another system")
    for _ in range(2):
        assert pay(s, refund, "foreign-key") == "refund_reconciliation_required"
    entry = journal.inspect(TENANT, refund["id"])
    assert (entry.provider_key, entry.sent, entry.held) == (None, False, False)
    s.provider.register("provider-a", _confirmed("receipt-a"))
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    assert s.provider.submit_calls == ["foreign-key", "provider-a"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("doubt", ["the journal is lost", "the provider names this refund"])
def test_a_refused_key_still_blocks_a_refund_that_may_have_been_sent(doubt):
    s = Scenario()
    _, payment, refund = _approved(s)
    lost = doubt == "the journal is lost"
    if lost:
        s.service.refund_journal = RefundDispatchJournal(synthetic=True)
    s.provider.register("foreign-key", _confirmed("receipt-foreign"))
    s.provider.submit("foreign-key", Decimal("39"), "TWD", "another system" if lost else f"{payment['id']}/{refund['id']}")
    assert pay(s, refund, "foreign-key") == "refund_reconciliation_required"
    assert s.service.refund_journal.inspect(TENANT, refund["id"]).held
    assert pay(s, refund, "provider-a") == "refund_reconciliation_required"
    assert s.provider.submit_calls == ["foreign-key"] and not s.state.journals


# ---- fifth review, of d26b5603: callbacks that do not fit, both charges of a duplicate, one command key
# ---- for two refunds, and an attested key after lookup-only mode. Each ``check`` also runs on restored PostgreSQL dumps.


POINTS = ["approved", "submitted", "reconciliation_required"]


class Rewindable(Scenario):
    """``save`` and ``rewind`` back up and restore the store alone. The journal and the provider stay as they are."""

    def save(self):
        return deepcopy(self.state)

    def rewind(self, image):
        self.repository.replace_for_test(image)


@pytest.fixture(params=["memory", "disk"])
def desk(request, tmp_path):
    s = Rewindable()
    stored_journal(s, tmp_path, request.param)
    return s


def _stored(s, refund):
    row = s.state.refunds[TENANT, refund["id"]]
    return row.status, row.provider_idempotency_key


def _register(s, *keys):
    for key in keys:
        s.provider.register(f"provider-{key}", _confirmed(f"receipt-{key}"))


def _dropped(s, refund, key, command=None):
    """The request is lost on its way. The store and the journal have noted the key."""
    def lost(*args):
        raise ConnectionError("synthetic drop")

    with pytest.MonkeyPatch.context() as broken:
        broken.setattr(s.provider, "submit", lost)
        assert pay(s, refund, key, command=command) == "refund_provider_unavailable"


def _timed_out(s, point):
    """A reached the provider without an answer. The store is as it was at ``point``."""
    invoice, payment, refund = _approved(s)
    images, submit = {"approved": s.save()}, s.provider.submit
    s.provider.register("provider-a", "timeout")

    def accepted(*args):
        images["submitted"] = s.save()
        return submit(*args)

    with pytest.MonkeyPatch.context() as watched:
        watched.setattr(s.provider, "submit", accepted)
        assert pay(s, refund, "provider-a") == "reconciliation_required"
    images["reconciliation_required"] = s.save()
    s.rewind(images[point])
    _register(s, "a", "b")
    return refund, s.draft(invoice, payment, [(0, None, "40", "0", "0")])


def check_a_callback_that_names_other_terms(s, point, status):
    refund, draft = _timed_out(s, point)
    before = s.state.refunds[TENANT, refund["id"]]
    assert before.status == point
    for amount, currency in (("10", "TWD"), ("40", "USD"), ("10", "USD")):
        assert confirm(s, refund, "receipt-a", status=status, amount=money_to_api(Decimal(amount), currency)) == "quarantined"
    after = s.state.refunds[TENANT, refund["id"]]
    assert (after.status, after.provider_idempotency_key, after.version) == (point, before.provider_idempotency_key, before.version)
    assert ask(s, draft) == "refund_result_pending" and not s.state.journals
    assert pay(s, refund, "provider-a") == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-a"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("status", ["failed", "pending", "confirmed"])
@pytest.mark.parametrize("point", POINTS)
def test_a_callback_that_names_other_terms_changes_nothing(desk, point, status):
    check_a_callback_that_names_other_terms(desk, point, status)


def check_a_matching_failure(s, point):
    refund, draft = _timed_out(s, point)
    s.provider.register("provider-a", RefundProviderResult("failed", None, NOW))
    assert confirm(s, refund, "receipt-a", status="pending") == "accepted"
    assert ask(s, draft) == "refund_result_pending"
    assert confirm(s, refund, "receipt-a", status="failed") == "accepted"
    assert _stored(s, refund) == ("failed", "provider-a")
    again = ask(s, draft)
    assert (decide(s, again), pay(s, again, "provider-b")) == ("approved", "accounting_adjusted")
    assert s.provider.submit_calls == ["provider-a", "provider-b"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("point", POINTS)
def test_a_matching_failure_still_frees_the_amount(desk, point):
    check_a_matching_failure(desk, point)


def check_a_receipt_of_another_refund(s, second_was, booked):
    """``booked``: the restored store already has the first payout again, or only the journal remembers its receipt."""
    first, second = (_approved(s)[2] for _ in range(2))
    store = s.save()
    _register(s, "a", "b")
    assert pay(s, first, "provider-a") == "accounting_adjusted"
    if second_was == "never sent":
        _dropped(s, second, "provider-b")
        s.provider.confirm_not_submitted("provider-b")
    else:
        s.provider.register("provider-b", _confirmed(None))
        assert pay(s, second, "provider-b") == "accounting_adjusted"
    s.rewind(store)
    if booked:
        assert pay(s, first, "provider-a") == "accounting_adjusted"
    for status in ("confirmed", "failed", "pending"):
        assert confirm(s, second, "receipt-a", status=status) == "quarantined"
    assert _stored(s, second) == ("approved", None) and len(s.state.journals) == int(booked)
    if not booked:
        assert pay(s, first, "provider-a") == "accounting_adjusted"
    sent = list(s.provider.submit_calls)
    if second_was == "never sent":
        assert sent == ["provider-a"]
        assert pay(s, second, "provider-b", "confirmed_absent") == "accounting_adjusted"
        assert s.provider.submit_calls == ["provider-a", "provider-b"]
    else:
        # Its own receipt settles it, and repeating the event does nothing.
        event = str(uuid4())
        assert [confirm(s, second, "receipt-b", event_id=event) for _ in range(2)] == ["accepted", "duplicate"]
        assert s.provider.submit_calls == sent == ["provider-a", "provider-b"]
    assert [s.state.refunds[TENANT, row["id"]].provider_refund_ref for row in (first, second)] == ["receipt-a", "receipt-b"]
    assert _posted(s) == [(40, 40), (40, 40)]


@pytest.mark.parametrize("booked", [False, True])
@pytest.mark.parametrize("second_was", ["never sent", "confirmed without a receipt"])
def test_a_callback_cannot_book_the_receipt_of_another_refund(desk, second_was, booked):
    check_a_receipt_of_another_refund(desk, second_was, booked)


def charged(s, times=2):
    """One invoice of 105, captured more than once."""
    from tests.diagnostics.test_ux5_opportunity_subflow_exceptions import historical_checkout

    invoice, first = s.paid([(1, "100", "5")], "TWD", "psp-charge-1")
    payments = [first]
    for number in range(2, times + 1):
        payments.append(historical_checkout(getattr(s, "tenant", s.repository), TENANT, first["id"]))
        assert s.call("receive_payment_webhook", PSP, {
            "event_id": str(uuid4()), "provider_transaction_ref": f"psp-charge-{number}", "payment_intent_id": payments[-1]["id"],
            "status": "paid", "amount": invoice["total_amount"], "provider_occurred_at": wire_time(NOW),
            "evidence_asset_id": ASSET})["status"] == "accepted"
    return [s.draft(invoice, payment, [(0, None, "100", "0", "5")]) | {"reason_code": "duplicate_charge"} for payment in payments]


UNVERIFIED = "duplicate_payment_unverified"


def check_the_last_charge_stays(s, answer, point):
    """``point``: what the store knows of the second refund when the payout of the first one is lost."""
    first, second = charged(s)
    _register(s, "a", "b")
    other, image = None, s.save()
    if point != "paid":
        other = ask(s, second)
        image = s.save()
        if point == "approved":
            assert decide(s, other) == "approved"
            image = s.save()
            ask_again(s)
            assert pay(s, other, "provider-b") == "refund_reapproval_required"
        assert decide(s, other, REJECT) == "rejected"
    returned = s.request(*s.reserve(first))
    if answer == "unknown":
        s.provider.register("provider-a", "timeout")
    assert (decide(s, returned), pay(s, returned, "provider-a")) == (
        "approved", "reconciliation_required" if answer == "unknown" else "accounting_adjusted")
    assert ask(s, second) == UNVERIFIED

    s.rewind(image)
    payer_is(s, "cleared")
    if point == "paid":
        assert ask(s, first) == EXCEEDS
        assert _code(s.reserve, second) == ask(s, second) == UNVERIFIED
    elif point == "approval_pending":
        assert decide(s, other) == UNVERIFIED
    else:
        assert pay(s, other, "provider-b") == UNVERIFIED
        assert _stored(s, other) == ("approved", None)
    assert s.provider.submit_calls == ["provider-a"] and not s.state.journals


@pytest.mark.parametrize("answer", ["confirmed", "unknown"])
@pytest.mark.parametrize("point", ["paid", "approval_pending", "approved"])
def test_the_last_charge_of_a_duplicate_stays_after_a_restore(desk, answer, point):
    check_the_last_charge_stays(desk, answer, point)


def check_a_third_charge_allows_another_return(s):
    first, second, third = charged(s, 3)
    _register(s, "a", "b")
    image, returned = s.save(), ask(s, first)
    assert (decide(s, returned), pay(s, returned, "provider-a")) == ("approved", "accounting_adjusted")
    s.rewind(image)
    again = s.request(*s.reserve(second))
    assert (decide(s, again), pay(s, again, "provider-b")) == ("approved", "accounting_adjusted")
    assert ask(s, third) == UNVERIFIED
    assert s.provider.submit_calls == ["provider-a", "provider-b"] and _posted(s) == [(105, 105)]


def test_another_charge_that_really_stays_still_allows_the_return(desk):
    check_a_third_charge_allows_another_return(desk)


def test_a_doubtful_refund_of_the_other_charge_is_no_retained_payment(desk):
    """The journal was restored as well. It knows the first refund only as unsent, so it cannot rule the payout out."""
    first, second = charged(desk)
    _register(desk, "a", "b")
    image, returned = desk.save(), ask(desk, first)
    journal = _image(desk.service.refund_journal)
    assert (decide(desk, returned), pay(desk, returned, "provider-a")) == ("approved", "accounting_adjusted")
    desk.rewind(image)
    restore_journal(desk, journal, "lookup_only")
    assert ask(desk, second) == UNVERIFIED and desk.provider.submit_calls == ["provider-a"]


def check_one_command_key_in_two_commands(s, services):
    """Both have looked up their own refund before either of them sends."""
    refunds, keys = [_approved(s)[2] for _ in range(2)], ("provider-a", "provider-b")
    _register(s, "a", "b")
    gate, query = Barrier(2, timeout=60), s.provider.query

    def looked_up(key):
        answer = query(key)
        gate.wait()
        return answer

    def command(service, refund, key):
        try:
            return service.execute_refund(PAYER, refund["id"], {
                "approval_record_id": refund["id"], "original_payment_id": refund["original_payment_id"],
                "provider_idempotency_key": key, "last_provider_status": "not_submitted",
            }, expected_version=refund["version"], idempotency_key="command-shared").data["state"]
        except ConflictError as refused:
            return refused.code

    with pytest.MonkeyPatch.context() as patch, ThreadPoolExecutor(2) as pool:
        patch.setattr(s.provider, "query", looked_up)
        states = list(pool.map(command, services, refunds, keys))
    assert sorted(states) == ["accounting_adjusted", "idempotency_conflict"]
    won, lost = (states.index(state) for state in sorted(states))
    assert s.provider.submit_calls == [keys[won]] and _posted(s) == [(40, 40)]
    assert _stored(s, refunds[lost]) == ("approved", None)
    assert [command(s.service, refund, key) for refund, key in zip(refunds, keys, strict=True)] == states
    assert pay(s, refunds[lost], keys[lost]) == "accounting_adjusted"
    assert s.provider.submit_calls == [keys[won], keys[lost]] and _posted(s) == [(40, 40), (40, 40)]


def test_one_command_key_pays_one_of_two_concurrent_refunds(desk):
    check_one_command_key_in_two_commands(desk, [desk.service] * 2)


def check_a_command_key_after_an_interruption(s, restored):
    first, second = (_approved(s)[2] for _ in range(2))
    store = s.save()
    _register(s, "a", "b")
    submit = s.provider.submit

    def cut_off(*args):
        submit(*args)
        raise ConnectionError("synthetic drop after the provider accepted")

    with pytest.MonkeyPatch.context() as broken:
        broken.setattr(s.provider, "submit", cut_off)
        assert pay(s, first, "provider-a", command="command-shared") == "refund_provider_unavailable"
    if restored:
        s.rewind(store)
    queries = list(s.provider.query_calls)
    for _ in range(2):
        assert pay(s, second, "provider-b", command="command-shared") == "idempotency_conflict"
    assert s.provider.query_calls == queries and _stored(s, second) == ("approved", None)
    # The same request goes on under its own key, and its replay repeats the result.
    assert [pay(s, first, "provider-a", command="command-shared") for _ in range(2)] == ["accounting_adjusted"] * 2
    assert s.provider.query_calls == [*queries, "provider-a"]
    assert pay(s, second, "provider-b", command="command-other") == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-a", "provider-b"] and _posted(s) == [(40, 40), (40, 40)]


@pytest.mark.parametrize("restored", [False, True])
def test_an_interrupted_command_keeps_its_key(desk, restored):
    check_a_command_key_after_an_interruption(desk, restored)


def test_a_refused_command_that_changed_nothing_leaves_its_key_free(desk):
    _, _, refund = _approved(desk)
    _register(desk, "a")
    desk.provider.register("foreign-key", _confirmed("receipt-foreign"))
    desk.provider.submit("foreign-key", Decimal("40"), "TWD", "another system")
    assert pay(desk, refund, "foreign-key", command="command-corrected") == "refund_reconciliation_required"
    assert pay(desk, refund, "provider-a", command="command-corrected") == "accounting_adjusted"


def check_an_attested_key_after_the_mode(s, approval, decision):
    """``approval``: only to look up, to pay but restored, or to pay and still known to be submitted."""
    refund, draft, pending = _pending(s)
    if approval == "lookup":
        pending = s.save()
    assert decide(s, refund) == "approved"
    approved = s.save()
    _dropped(s, refund, "provider-a")
    s.provider.confirm_not_submitted("provider-a")
    if approval != "submitted":
        s.rewind(pending if approval == "lookup" else approved)

    with pytest.MonkeyPatch.context() as mode:
        mode.setenv("LONGHAO_REFUND_LOOKUP_ONLY", "1")
        if approval == "lookup":
            payer_is(s, "denied")
            assert decide(s, refund) == "approved"
            assert s.state.refunds[TENANT, refund["id"]].approved_amount is None
        for _ in range(2):
            pay(s, refund, "provider-a", "confirmed_absent")
            assert _stored(s, refund) == ("reconciliation_required", "provider-a")
    assert s.provider.submit_calls == [] and not s.state.journals

    payer_is(s, "cleared")
    assert ask(s, draft) == "refund_result_pending"
    assert pay(s, refund, "provider-b") == "provider_idempotency_key_mismatch"
    assert pay(s, refund, "provider-a", "confirmed_absent") == "refund_reapproval_required"
    row = s.state.refunds[TENANT, refund["id"]]
    assert (row.status, row.approved_by, row.approved_amount) == ("approval_pending", None, None)
    if decision == "reject":
        assert decide(s, refund, REJECT) == "rejected"
        again = ask(s, draft)
        assert (decide(s, again), pay(s, again, "provider-b")) == ("approved", "accounting_adjusted")
    else:
        payer_is(s, "denied")
        assert decide(s, refund) == "payment_not_refundable"
        payer_is(s, "cleared")
        with pytest.raises(ForbiddenError):
            s.call("approve_refund", replace(REVIEWER, actor_id=OPERATOR.actor_id), refund["id"], APPROVE,
                   expected_version=s.state.refunds[TENANT, refund["id"]].version)
        assert decide(s, refund) == "approved"
        assert pay(s, refund, "provider-a", "confirmed_absent") == "accounting_adjusted"
    assert s.provider.submit_calls == ["provider-b" if decision == "reject" else "provider-a"] and _posted(s) == [(40, 40)]


@pytest.mark.parametrize("decision", ["reject", "approve"])
@pytest.mark.parametrize("approval", ["lookup", "restored", "submitted"])
def test_an_attested_key_goes_back_to_its_reviewer_once_lookup_only_mode_ends(desk, approval, decision):
    check_an_attested_key_after_the_mode(desk, approval, decision)


def check_an_unknown_result_after_the_mode(s):
    """No answer is not a proof, in the mode or after it. The provider's word about the key is."""
    refund, draft, pending = _pending(s)
    assert decide(s, refund) == "approved"
    _dropped(s, refund, "provider-a")
    s.rewind(pending)
    payer_is(s, "denied")
    with pytest.MonkeyPatch.context() as mode:
        mode.setenv("LONGHAO_REFUND_LOOKUP_ONLY", "1")
        assert decide(s, refund) == "approved"
        pay(s, refund, "provider-a", "confirmed_absent")
    payer_is(s, "cleared")
    for _ in range(2):
        assert pay(s, refund, "provider-a", "confirmed_absent") == "reconciliation_required"
    assert decide(s, refund, REJECT) == "refund_not_pending" and ask(s, draft) == "refund_result_pending"
    assert s.provider.submit_calls == []
    s.provider.confirm_not_submitted("provider-a")
    assert pay(s, refund, "provider-a", "confirmed_absent") == "refund_reapproval_required"
    assert decide(s, refund, REJECT) == "rejected" and s.provider.submit_calls == [] and not s.state.journals


def test_an_unknown_result_stays_a_lookup_after_lookup_only_mode(desk):
    check_an_unknown_result_after_the_mode(desk)


def test_a_confirmation_during_the_lookup_comes_before_the_way_back(desk, monkeypatch):
    refund, _, pending = _pending(desk)
    assert decide(desk, refund) == "approved"
    _dropped(desk, refund, "provider-a")
    desk.rewind(pending)
    payer_is(desk, "denied")
    assert decide(desk, refund) == "approved"
    assert pay(desk, refund, "provider-a") == "payment_not_refundable"
    desk.provider.confirm_not_submitted("provider-a")
    query = desk.provider.query

    def confirmed_meanwhile(key):
        assert confirm(desk, refund, "receipt-a") == "accepted"
        return query(key)

    monkeypatch.setattr(desk.provider, "query", confirmed_meanwhile)
    with pytest.raises(StaleVersionError):
        pay(desk, refund, "provider-a", "confirmed_absent")
    entry = desk.service.refund_journal.inspect(TENANT, refund["id"])
    assert (entry.sent, entry.held, entry.provider_refund_ref) == (True, True, "receipt-a")
    assert _stored(desk, refund) == ("accounting_adjusted", "provider-a") and _posted(desk) == [(40, 40)]
