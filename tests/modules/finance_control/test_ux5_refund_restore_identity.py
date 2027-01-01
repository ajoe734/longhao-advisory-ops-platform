"""Refund restore original-intent identity, changed-key guards and 6-row in-memory/HTTP matrix.

Covers the durable ``RefundDispatchJournal`` invariants independently of PostgreSQL so this
file stays fast and out of the PG16 cluster-target discovery list. Full PG16 restore drills
live in ``tests/modules/recovery/test_ux5_finance_restore_drill.py`` and
``tests/modules/finance_control/test_ux5_postgres_persistence.py``.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal
import sqlite3
from uuid import uuid4

import pytest

from modules.finance_control.domain import (
    ConflictError, DependencyUnavailableError, ForbiddenError, StaleVersionError, canonical_hash, wire_time,
)
from modules.finance_control.ports import RefundDispatchJournal, RefundProviderResult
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
    j1.reserve(TENANT, "ref-1", terms)
    j1.reserve(TENANT, "ref-2", terms)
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
    j2.reserve(TENANT, "ref-3", terms)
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
