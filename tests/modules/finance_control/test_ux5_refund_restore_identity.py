"""Refund restore original-intent identity, changed-key guards and 6-row in-memory/HTTP matrix.

Covers the durable ``RefundDispatchJournal`` invariants independently of PostgreSQL so this
file stays fast and out of the PG16 cluster-target discovery list. Full PG16 restore drills
live in ``tests/modules/recovery/test_ux5_finance_restore_drill.py`` and
``tests/modules/finance_control/test_ux5_postgres_persistence.py``.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
import shutil
import sqlite3
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from modules.finance_control.domain import (
    ConflictError, DependencyUnavailableError, ForbiddenError, StaleVersionError, canonical_hash, wire_time,
)
from modules.finance_control.ports import RefundDispatchJournal, RefundEligibility, RefundProviderResult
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
    terms = canonical_hash(["pay-1", "40", "TWD"])
    j1 = RefundDispatchJournal(path=path)
    for uid in ("ref-1", "ref-2", "ref-3"):
        j1.note(TENANT, uid, terms)
        j1.reserve(TENANT, uid, terms)
    # Re-reserving never clears an existing binding or hold.
    j1.claim_for_submit(TENANT, "ref-1", terms, "prov-key-1")
    j1.reserve(TENANT, "ref-1", canonical_hash(["pay-1", "99", "TWD"]))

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
        j2.claim_for_submit(TENANT, "ref-2", canonical_hash(["pay-1", "50", "TWD"]), "prov-key-2")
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
    terms = canonical_hash(["pay-1", "40", "TWD"])
    journal.note(TENANT, "ref-1", terms)
    generation, sealed = journal._read_mark()
    assert sealed == journal.path.stat().st_ctime_ns
    journal._write_mark(generation + (stopped == "before the commit"), None)
    journal.note(TENANT, "ref-2", terms)
    assert not any(row.held for row in journal.same_terms(TENANT, terms).values())
    # The mark is complete again, so a copy is still recognized.
    shutil.copytree(journal.path.parent, tmp_path / "copy")
    copy = RefundDispatchJournal(path=tmp_path / "copy" / journal.path.name)
    assert all(row.held for row in copy.same_terms(TENANT, terms).values())
    copy.note(TENANT, "ref-3", terms)
    assert [row.held for row in copy.same_terms(TENANT, terms).values()] == [True, True, False]


def test_many_processes_share_one_journal_without_distrusting_it(tmp_path):
    path, terms = tmp_path / "refund-dispatch.sqlite3", canonical_hash(["pay-1", "40", "TWD"])
    script = f"""
import sys
sys.path[:0] = {sys.path!r}
from modules.finance_control.ports import RefundDispatchJournal
from pathlib import Path
for number in range(15):
    RefundDispatchJournal(path=Path({str(path)!r})).note({TENANT!r}, f"{{sys.argv[1]}}-{{number}}", {terms!r})
"""
    running = [subprocess.Popen([sys.executable, "-c", script, name]) for name in "abcd"]
    assert [process.wait(timeout=120) for process in running] == [0] * 4
    rows = RefundDispatchJournal(path=path).same_terms(TENANT, terms)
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
    for refund in (second, first):
        assert _code(_exec, s, refund["id"], payment["id"], "provider-a",
                     refund["version"]) == "refund_reconciliation_required"
    assert s.provider.submit_calls == ["provider-a"] and not s.state.journals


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
    # A callback names its refund and its amount itself.
    assert s.call("receive_refund_webhook", PSP, {
        "event_id": str(uuid4()), "refund_id": second["id"], "provider_refund_ref": "receipt-shared", "status": "confirmed",
        "amount": second["approved_amount"], "provider_occurred_at": wire_time(NOW), "evidence_asset_id": ASSET})["status"] == "accepted"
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


def pay(s, refund, key, status="not_submitted"):
    version = s.state.refunds[TENANT, refund["id"]].version
    try:
        return _exec(s, refund["id"], refund["original_payment_id"], key, version, status=status)["state"]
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
            journal._write_mark(journal._generation(db), journal._changed_at())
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
        s.service.refund_journal.note(TENANT, str(uuid4()), "other")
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
    other.service.refund_journal._memory_mark = (other.service.refund_journal._generation(other.service.refund_journal._memory), 0)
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
