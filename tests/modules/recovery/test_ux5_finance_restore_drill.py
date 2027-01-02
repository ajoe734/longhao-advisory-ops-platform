"""UC-21-G17. Only payment rails and synthetic identities are fixtures."""
from contextlib import redirect_stdout
from copy import deepcopy
from dataclasses import replace
from inspect import unwrap
from io import StringIO
from decimal import Decimal
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
from uuid import uuid4

import pytest

from scripts import recovery_drill as drill
from scripts import recovery_finance_drill as finance
from tests.modules.finance_control import test_ux5_postgres_persistence as control
from tests.modules.finance_control import test_ux5_refund_restore_identity as identity

BOOKED = {"journals": 1, "debit": "40", "credit": "40"}
NOTHING = {"journals": 0, "debit": "0", "credit": "0"}


@pytest.fixture(scope="module")
def report():
    with redirect_stdout(StringIO()) as output:
        assert drill.main(["--source", "finance"]) == 0
    return json.loads(output.getvalue())


def test_real_archive_balances_and_payment_replays(report):
    assert report["before"] == report["restored"]
    assert set(report["backup"]["sha256"]) == {"finance.dump", "balances.json"}
    counts = report["restored"]["counts"]
    assert counts["payment_instruction"] == counts["refund"] == counts["journal"] == 1
    assert counts["journal_line"] >= 2
    amounts = report["restored"]["amounts"]["journal_line"]
    assert Decimal(amounts["debit"]) == Decimal(amounts["credit"]) == 40
    payments = report["supplier"]
    key = payments["after_result"]["instruction"]
    for point in ("before_release", "after_result", "lookup_only"):
        assert payments[point] == {"instruction": key, "submissions": [key], "replayed": point == "after_result",
                                   "status": "unknown" if point == "lookup_only" else "paid"}


@pytest.mark.parametrize("point", ["approved", "submitted", "reconciliation_required"])
def test_original_refund_key_only_inquires_after_restore(report, point):
    assert report["refunds"][point]["same"] == {
        "queries": ["provider-key-1", "provider-key-1"], "submissions": ["provider-key-1"],
        "outcome": "accounting_adjusted", **BOOKED, "rejections": ["forbidden", "resource_not_found"],
    }


@pytest.mark.parametrize("point", ["submitted", "reconciliation_required"])
def test_stored_refund_key_rejects_replacement_before_query(report, point):
    assert report["refunds"][point]["changed"] == {
        "queries": ["provider-key-1"], "submissions": ["provider-key-1"],
        "outcome": "provider_idempotency_key_mismatch", **NOTHING,
        "rejections": ["forbidden", "resource_not_found"],
    }


def test_approved_restore_changed_key_must_never_pay_twice(report):
    result = report["refunds"]["approved"]["changed"]
    assert result == {
        "queries": ["provider-key-1"],
        "submissions": ["provider-key-1"],
        "outcome": "provider_idempotency_key_mismatch",
        **NOTHING,
        "rejections": ["forbidden", "resource_not_found"],
    }
    assert not report["refund_duplicate_detected"]


def test_approved_restore_without_journal_blocks_changed_key_and_recovers_original(report):
    result = report["refund_unproven_history"]
    assert result == {
        "changed_outcome": "refund_reconciliation_required",
        "changed_queries": ["provider-key-1", "provider-key-2"],
        "changed_submissions": ["provider-key-1"],
        "changed_posted": NOTHING,
        "recovered_outcome": "accounting_adjusted",
        "recovered_queries": ["provider-key-1", "provider-key-2", "provider-key-1"],
        "recovered_submissions": ["provider-key-1"],
        "recovered_posted": BOOKED,
    }


@pytest.fixture(scope="module")
def archive():
    with finance._cluster() as (cluster, _):
        yield cluster, finance._backup(cluster, "supplemented", "faults")


@pytest.mark.parametrize(("fault", "reason"), [
    ("missing-db", "missing:finance.dump"), ("corrupt-db", "corrupt:finance.dump"),
    ("missing-evidence", "missing:balances.json"), ("corrupt-evidence", "corrupt:balances.json"),
    ("incompatible-version", "incompatible_version"), ("restore-failed", "pg_restore_schema_conflict"),
])
def test_fault_never_leaves_a_target(archive, tmp_path, fault, reason):
    cluster, original = archive
    copy = replace(original, folder=tmp_path / "copy")
    shutil.copytree(original.folder, copy.folder)
    with cluster.connect("postgres", autocommit=True) as db:
        def databases():
            return db.execute("SELECT datname FROM pg_database ORDER BY datname").fetchall()

        before = databases()
        with pytest.raises(drill.DrillError) as caught:
            finance._restore(cluster, copy, fault)
        assert str(caught.value) == reason
        assert databases() == before


def test_cli_fails_closed_without_pg_tools(monkeypatch, capsys):
    monkeypatch.setattr(finance.ledger, "binaries", lambda: None)
    assert drill.main(["--source", "finance", "--fault", "restore-failed"]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "postgres_tools_required"


# ---- restores that also take back, lose or mix up the journal ------------------------------------


APPROVE = {"decision": "approve", "reason_code": "ok", "evidence_asset_ids": [control.ASSET]}
REASON = "refund_reconciliation_required"


@pytest.fixture(scope="module")
def payouts():
    """Refunds of 40 and 10 on two payments. Both keys reached the rail after every backup."""
    with finance._cluster() as (cluster, _):
        desk = unwrap(control.desk)(unwrap(finance.ledger.pg)(cluster))
        desk.service.refund_provider = desk.provider = provider = finance.Provider()
        refunds, drafts, images = [], [], {}
        for ref, amount in (("psp-a", "40"), ("psp-b", "10")):
            draft = desk.draft(*desk.paid([(1, "100", "5")], "TWD", ref), [(0, None, amount, "0", "0")])
            drafts.append(draft)
            refunds.append(desk.call("request_refund", control.OPERATOR, draft))

        def backup(label):
            volume = Path(cluster.root) / "longhao"
            volume.mkdir(exist_ok=True)
            shutil.copytree(volume, Path(cluster.root) / f"volume_{label}" / "longhao")
            images[label] = finance._backup(cluster, desk.pg.name, label)

        backup("approval_pending")
        refunds = [desk.call("approve_refund", control.REVIEWER, row["id"], APPROVE, expected_version=row["version"])
                   for row in refunds]
        backup("approved")
        for row, key, receipt in zip(refunds, (finance.ORIGINAL, finance.CHANGED), ("receipt-a", "receipt-b"), strict=True):
            provider.register(key, "timeout")
            finance._execute(desk, desk.state.refunds[control.TENANT, row["id"]], key)
            provider.register(key, finance.ledger.RefundProviderResult("confirmed", receipt, control.NOW))
        provider.register("provider-key-3", finance.ledger.RefundProviderResult("confirmed", "receipt-c", control.NOW))
        yield SimpleNamespace(cluster=cluster, images=images, refunds=refunds, draft=drafts[0], provider=provider)


@pytest.fixture
def restore(payouts, tmp_path, monkeypatch):
    def run(point, journal):
        """``journal``: kept as it is now, old as of the same backup, or lost."""
        name, _ = finance._restore(payouts.cluster, payouts.images[point])
        if journal != "lost":
            source = Path(payouts.cluster.root) / (f"volume_{point}" if journal == "old" else ".") / "longhao"
            shutil.copytree(source, tmp_path / "longhao")
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
        desk = control.Durable(SimpleNamespace(cluster=payouts.cluster, name=name, admin=None))
        desk.service.refund_provider = desk.provider = deepcopy(payouts.provider)
        return desk

    return run


def _row(desk, refund):
    return desk.state.refunds[control.TENANT, refund["id"]]


def _refused(action, *args, **kwargs):
    with pytest.raises(control.ConflictError) as error:
        action(*args, **kwargs)
    return error.value.code


@pytest.mark.parametrize(("journal", "reason"), [("kept", "provider_idempotency_key_mismatch"), ("lost", REASON)])
def test_a_restored_approval_still_occupies_its_amount(payouts, restore, journal, reason):
    desk, first = restore("approved", journal), payouts.refunds[0]

    def ask(command):
        return _refused(desk.call, command, control.OPERATOR, payouts.draft)

    assert ask("preview_refund") == ask("request_refund") == "refund_result_pending"
    assert _refused(finance._execute, desk, _row(desk, first), "provider-key-3") == reason
    desk.restart()
    assert _refused(desk.call, "request_refund", control.OPERATOR, payouts.draft) == "refund_result_pending"
    assert desk.provider.submit_calls == [finance.ORIGINAL, finance.CHANGED]
    assert finance._posted(payouts.cluster, desk.pg.name) == NOTHING

    assert finance._execute(desk, _row(desk, first), finance.ORIGINAL)["state"] == "accounting_adjusted"
    again = desk.call("request_refund", control.OPERATOR, payouts.draft)
    assert again["state"] == "approval_pending" and finance._posted(payouts.cluster, desk.pg.name) == BOOKED


@pytest.mark.parametrize(("point", "lookup_only"), [("approved", "0"), ("approval_pending", "0"), ("approval_pending", "1")])
def test_a_journal_from_the_same_backup_is_no_proof_of_a_first_payout(payouts, restore, monkeypatch, point, lookup_only):
    desk, first = restore(point, "old"), payouts.refunds[0]
    monkeypatch.setenv("LONGHAO_REFUND_LOOKUP_ONLY", lookup_only)
    if point == "approval_pending":
        desk.call("approve_refund", control.REVIEWER, first["id"], APPROVE, expected_version=_row(desk, first).version)
        assert desk.service.refund_journal.inspect(control.TENANT, first["id"]).held
    monkeypatch.delenv("LONGHAO_REFUND_LOOKUP_ONLY")
    desk.restart()
    for _ in range(2):
        assert _refused(finance._execute, desk, _row(desk, first), "provider-key-3") == REASON
    assert desk.provider.submit_calls == [finance.ORIGINAL, finance.CHANGED]
    assert finance._posted(payouts.cluster, desk.pg.name) == NOTHING
    assert finance._execute(desk, _row(desk, first), finance.ORIGINAL)["state"] == "accounting_adjusted"
    assert finance._posted(payouts.cluster, desk.pg.name) == BOOKED


@pytest.mark.parametrize("lookup_only", ["0", "1"])
def test_a_receipt_of_another_refund_is_not_booked_after_the_journal_is_lost(payouts, restore, monkeypatch, lookup_only):
    desk, (first, second) = restore("approved", "lost"), payouts.refunds
    monkeypatch.setenv("LONGHAO_REFUND_LOOKUP_ONLY", lookup_only)
    assert _refused(finance._execute, desk, _row(desk, first), finance.CHANGED) == REASON
    assert (_row(desk, first).status, _row(desk, first).provider_idempotency_key) == ("approved", None)
    assert finance._posted(payouts.cluster, desk.pg.name) == NOTHING
    for refund, key, receipt in ((first, finance.ORIGINAL, "receipt-a"), (second, finance.CHANGED, "receipt-b")):
        assert finance._execute(desk, _row(desk, refund), key)["state"] == "accounting_adjusted"
        assert _row(desk, refund).provider_refund_ref == receipt
    assert desk.provider.submit_calls == [finance.ORIGINAL, finance.CHANGED]
    assert finance._posted(payouts.cluster, desk.pg.name) == {"journals": 2, "debit": "50", "credit": "50"}


# ---- a withdrawn key and a rejected refund, second review --------------------------------------------


@pytest.fixture(scope="module")
def withdrawals():
    """Each refund is backed up, with its journal, before its key reached the rail without an answer."""
    with finance._cluster() as (cluster, _):
        desk = unwrap(control.desk)(unwrap(finance.ledger.pg)(cluster))
        desk.service.refund_provider = desk.provider = provider = finance.Provider()
        volume, images, drafts = Path(cluster.root) / "longhao", {}, {}

        def backup(label):
            shutil.copytree(volume, Path(cluster.root) / f"volume_{label}" / "longhao")
            images[label] = finance._backup(cluster, desk.pg.name, label)

        draft = desk.draft(*desk.paid([(1, "100", "5")], "TWD", "psp-noted"), [(0, None, "40", "0", "0")])
        store = finance._backup(cluster, desk.pg.name, "before_request")
        noted, drafts["noted"] = desk.call("request_refund", control.OPERATOR, draft), draft
        backup("noted")
        images["noted"] = store
        refund, drafts["withdrawn"] = identity.withdrawn(desk)
        backup("withdrawn")
        for row, key, status in ((noted, "provider-noted", "not_submitted"), (refund, "provider-a", "confirmed_absent")):
            provider.register(key, "timeout")
            assert identity.decide(desk, row) == "approved"
            assert identity.pay(desk, row, key, status) == "reconciliation_required"
        provider.register("provider-a", finance.ledger.RefundProviderResult("confirmed", "receipt-a", control.NOW))
        provider.register("provider-b", finance.ledger.RefundProviderResult("confirmed", "receipt-b", control.NOW))
        yield SimpleNamespace(cluster=cluster, images=images, drafts=drafts, refund=refund, provider=provider)


@pytest.fixture
def restore_both(withdrawals, tmp_path, monkeypatch):
    def run(point, noticed_by):
        name, _ = finance._restore(withdrawals.cluster, withdrawals.images[point])
        shutil.copytree(Path(withdrawals.cluster.root) / f"volume_{point}" / "longhao", tmp_path / "longhao")
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
        desk = control.Durable(SimpleNamespace(cluster=withdrawals.cluster, name=name, admin=None))
        desk.service.refund_provider = desk.provider = deepcopy(withdrawals.provider)
        desk.keys = 1000  # the restored store remembers the command keys used before the backup
        journal = desk.service.refund_journal
        if noticed_by == "lookup_only":
            identity.restore_journal(desk, journal.path.read_bytes(), noticed_by)
        desk.restart()
        return desk

    return run


@pytest.mark.parametrize("first", ["request again", "reject"])
@pytest.mark.parametrize("noticed_by", ["mark", "lookup_only"])
def test_a_withdrawn_key_restored_with_its_journal_still_occupies_the_amount(withdrawals, restore_both, noticed_by, first):
    desk, refund, draft = restore_both("withdrawn", noticed_by), withdrawals.refund, withdrawals.drafts["withdrawn"]
    sent = list(desk.provider.submit_calls)
    if first == "reject":
        assert identity.decide(desk, refund, identity.REJECT) == "refund_result_pending"
    assert identity.ask(desk, draft, "preview_refund") == identity.ask(desk, draft) == "refund_result_pending"
    assert identity.decide(desk, refund) == "approved"
    desk.restart()
    assert identity.pay(desk, refund, "provider-b") == "provider_idempotency_key_mismatch"
    assert finance._posted(withdrawals.cluster, desk.pg.name) == NOTHING
    assert identity.pay(desk, refund, "provider-a") == "accounting_adjusted"
    assert identity.ask(desk, draft)["state"] == "approval_pending"
    assert desk.provider.submit_calls == sent == ["provider-noted", "provider-a"]
    assert finance._posted(withdrawals.cluster, desk.pg.name) == BOOKED


@pytest.mark.parametrize("noticed_by", ["mark", "lookup_only"])
def test_a_refund_only_the_restored_journal_remembers_still_occupies_the_amount(withdrawals, restore_both, noticed_by):
    desk, draft = restore_both("noted", noticed_by), withdrawals.drafts["noted"]
    assert not desk.state.refunds
    assert identity.ask(desk, draft, "preview_refund") == identity.ask(desk, draft) == "refund_result_pending"
    assert desk.provider.submit_calls == ["provider-noted", "provider-a"]
    assert finance._posted(withdrawals.cluster, desk.pg.name) == NOTHING


@pytest.mark.parametrize("before", ["never sent", "withdrawn"])
@pytest.mark.parametrize("decision", ["reject", "request_changes"])
@pytest.mark.parametrize("journal", ["lost", "lookup_only", "moved"])
def test_a_rejected_refund_keeps_its_amount_free(withdrawals, restore_both, tmp_path, monkeypatch, journal, decision, before):
    desk = restore_both("noted", "mark")
    desk.provider = desk.service.refund_provider = finance.Provider()
    if before == "withdrawn":
        refund, draft = identity.withdrawn(desk)
    else:
        draft = desk.draft(*desk.paid([(1, "100", "5")], "TWD", "psp-never-sent"), [(0, None, "40", "0", "0")])
        refund = identity.ask(desk, draft)
    assert identity.decide(desk, refund, {"decision": decision, "reason_code": "no"}) == "rejected"
    if journal == "lookup_only":
        identity.lookup_only_once(desk)
    else:
        if journal == "moved":
            shutil.copytree(tmp_path / "longhao", tmp_path / "elsewhere" / "longhao")
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "elsewhere"))
    desk.restart()
    again = identity.ask(desk, draft)
    assert again != "refund_result_pending"
    desk.provider.register("provider-b", finance.ledger.RefundProviderResult("confirmed", "receipt-b", control.NOW))
    assert identity.decide(desk, again) == "approved"
    assert identity.pay(desk, again, "provider-b") == "accounting_adjusted"
    assert desk.provider.submit_calls == ["provider-b"]
    assert finance._posted(withdrawals.cluster, desk.pg.name) == BOOKED


# ---- third review: copies of the journal from any moment, lost payouts, mixed-up refunds, a dispute ----


@pytest.fixture(scope="module")
def two_payouts():
    """One payment of 105, two refunds of 40 sent as provider-a and provider-b. The backups know none, or the first approval."""
    with finance._cluster() as (cluster, _):
        desk = unwrap(control.desk)(unwrap(finance.ledger.pg)(cluster))
        desk.service.refund_provider = desk.provider = provider = finance.Provider()
        journal, copies, images = desk.service.refund_journal, Path(cluster.root) / "copies", {}
        invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-two-payouts")
        neighbour = desk.draft(*desk.paid([(1, "100", "5")], "TWD", "psp-neighbour"), [(0, None, "10", "0", "0")])

        def draft(desk, amount):
            return desk.draft(invoice, payment, [(0, None, amount, "0", "0")])

        images["paid"] = finance._backup(cluster, desk.pg.name, "paid")
        first = identity.ask(desk, draft(desk, "40"))
        assert identity.decide(desk, first) == "approved"
        images["approved"] = finance._backup(cluster, desk.pg.name, "approved")
        identity.logical_copy(journal.path, copies / "dump" / "longhao" / journal.path.name)
        for name in ("note", "claim"):
            (copies / name).mkdir()
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(journal, "note", identity.copied_around_a_commit(journal, "note", copies / "note"))
            identity.ask(desk, neighbour)
            patch.undo()
            patch.setattr(journal, "claim_for_submit", identity.copied_around_a_commit(journal, "claim_for_submit", copies / "claim"))
            provider.register("provider-a", "timeout")
            assert identity.pay(desk, first, "provider-a") == "reconciliation_required"
        for key in "abc":
            provider.register(f"provider-{key}", finance.ledger.RefundProviderResult("confirmed", f"receipt-{key}", control.NOW))
        assert identity.pay(desk, first, "provider-a") == "accounting_adjusted"
        second = identity.ask(desk, draft(desk, "40"))
        assert (identity.decide(desk, second), identity.pay(desk, second, "provider-b")) == ("approved", "accounting_adjusted")
        journals = {"kept": journal.path.parent, "dump": copies / "dump" / "longhao", "before the claim is committed": copies / "claim/before",
                    "after another commit": copies / "note/after"}
        yield SimpleNamespace(cluster=cluster, images=images, journals=journals, first=first, draft=draft, provider=provider)


@pytest.fixture
def restore_one(two_payouts, tmp_path, monkeypatch):
    def run(point, journal):
        name, _ = finance._restore(two_payouts.cluster, two_payouts.images[point])
        if journal == "dump":  # imported into a new file, not copied as one
            identity.logical_copy(next(two_payouts.journals["dump"].iterdir()), tmp_path / "longhao" / "refund-dispatch.sqlite3")
        elif journal != "lost":
            shutil.copytree(two_payouts.journals[journal], tmp_path / "longhao")
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
        desk = control.Durable(SimpleNamespace(cluster=two_payouts.cluster, name=name, admin=None))
        desk.service.refund_provider = desk.provider = deepcopy(two_payouts.provider)
        desk.keys = 1000
        return desk.restart()

    return run


@pytest.mark.parametrize("copy", identity.DOUBTFUL)
def test_a_journal_copied_at_any_moment_is_no_proof_after_a_restore(two_payouts, restore_one, copy):
    desk, first = restore_one("approved", copy), two_payouts.first
    for _ in range(2):
        assert identity.pay(desk, first, "provider-c") == REASON
        desk.restart()
    assert desk.provider.submit_calls == ["provider-a", "provider-b"]
    assert finance._posted(two_payouts.cluster, desk.pg.name) == NOTHING
    assert identity.pay(desk, first, "provider-a") == "accounting_adjusted"
    assert desk.provider.submit_calls == ["provider-a", "provider-b"]
    assert finance._posted(two_payouts.cluster, desk.pg.name) == BOOKED


def test_payouts_the_restored_store_lost_still_reduce_what_can_be_refunded(two_payouts, restore_one):
    desk = restore_one("paid", "kept")
    assert not desk.state.refunds
    for amount in ("90", "65", "26"):
        draft = two_payouts.draft(desk, amount)
        assert identity.ask(desk, draft, "preview_refund") == identity.ask(desk, draft) == identity.EXCEEDS
    draft = two_payouts.draft(desk, "25")
    assert identity.ask(desk, draft, "preview_refund")["available_payment_amount"]["amount"] == "25"
    refund = identity.ask(desk, draft)
    assert (identity.decide(desk, refund), identity.pay(desk, refund, "provider-c")) == ("approved", "accounting_adjusted")
    desk.restart()
    assert identity.ask(desk, two_payouts.draft(desk, "1")) == identity.EXCEEDS
    assert desk.provider.submit_calls == ["provider-a", "provider-b", "provider-c"]
    assert finance._posted(two_payouts.cluster, desk.pg.name) == {"journals": 1, "debit": "25", "credit": "25"}


@pytest.mark.parametrize("answer", ["confirmed", "failed"])
def test_the_transfer_of_a_lost_refund_never_settles_the_restored_one(two_payouts, restore_one, monkeypatch, answer):
    desk, first = restore_one("approved", "lost"), two_payouts.first
    if answer == "failed":
        desk.provider.register("provider-b", finance.ledger.RefundProviderResult("failed", None, control.NOW))
    monkeypatch.setenv("LONGHAO_REFUND_LOOKUP_ONLY", "1")
    assert identity.pay(desk, first, "provider-b") == REASON
    row = _row(desk, first)
    assert (row.status, row.provider_idempotency_key) == ("approved", None)
    monkeypatch.delenv("LONGHAO_REFUND_LOOKUP_ONLY")
    desk.restart()
    assert identity.ask(desk, two_payouts.draft(desk, "40")) == "refund_result_pending"
    assert identity.pay(desk, first, "provider-c") == REASON
    assert finance._posted(two_payouts.cluster, desk.pg.name) == NOTHING
    assert identity.pay(desk, first, "provider-a") == "accounting_adjusted"
    assert _row(desk, first).provider_refund_ref == "receipt-a"
    assert desk.provider.submit_calls == ["provider-a", "provider-b"]
    assert finance._posted(two_payouts.cluster, desk.pg.name) == BOOKED


@pytest.mark.parametrize("entry", ["query", "callback"])
@pytest.mark.parametrize("journal", ["kept", "lost"])
def test_a_dispute_before_the_first_lookup_does_not_hide_the_payout(two_payouts, restore_one, journal, entry):
    desk, first = restore_one("approved", journal), two_payouts.first
    assert identity.dispute(desk, first) == "accepted"
    desk.restart()
    assert identity.pay(desk, first, "provider-c") in identity.REFUSED
    assert finance._posted(two_payouts.cluster, desk.pg.name) == NOTHING
    if entry == "callback" and journal == "kept":
        assert identity.confirm(desk, first, "receipt-a") == "accepted"
    else:
        if entry == "callback":  # only the journal can tell that the approval was already paid out
            assert identity.confirm(desk, first, "receipt-a") == "quarantined"
        assert identity.pay(desk, first, "provider-a") == "accounting_adjusted"
    desk.restart()
    assert identity.pay(desk, first, "provider-a") == "refund_not_executable"
    row = _row(desk, first)
    assert (row.status, row.provider_idempotency_key, row.provider_refund_ref) == ("accounting_adjusted", "provider-a", "receipt-a")
    assert desk.state.payments[control.TENANT, row.original_payment_id].status == "disputed"
    assert desk.provider.submit_calls == ["provider-a", "provider-b"]
    assert finance._posted(two_payouts.cluster, desk.pg.name) == BOOKED


# ---- fourth review: a payout without a receipt, a payer no longer eligible ------------------------------


@pytest.fixture(scope="module")
def unnumbered():
    """One refund of 40, confirmed as provider-a without a receipt. The backups know the request, or the approval."""
    with finance._cluster() as (cluster, _):
        desk = unwrap(control.desk)(unwrap(finance.ledger.pg)(cluster))
        desk.service.refund_provider = desk.provider = provider = finance.Provider()
        draft, images = desk.draft(*desk.paid([(1, "100", "5")], "TWD", "psp-unnumbered"), [(0, None, "40", "0", "0")]), {}
        refund = identity.ask(desk, draft)
        images["approval_pending"] = finance._backup(cluster, desk.pg.name, "approval_pending")
        assert identity.decide(desk, refund) == "approved"
        images["approved"] = finance._backup(cluster, desk.pg.name, "approved")
        provider.register("provider-a", finance.ledger.RefundProviderResult("confirmed", None, control.NOW))
        provider.register("provider-b", finance.ledger.RefundProviderResult("confirmed", "receipt-b", control.NOW))
        assert identity.pay(desk, refund, "provider-a") == "accounting_adjusted"
        yield SimpleNamespace(cluster=cluster, images=images, journals={"kept": desk.service.refund_journal.path.parent},
                              first=refund, draft=draft, provider=provider)


@pytest.fixture
def restore_unnumbered(unnumbered, tmp_path, monkeypatch):
    return unwrap(restore_one)(unnumbered, tmp_path, monkeypatch)


@pytest.mark.parametrize("later", ["query", "callback", "query without a receipt"])
@pytest.mark.parametrize("journal", ["kept", "lost"])
def test_a_payout_confirmed_without_a_receipt_is_booked_once_after_a_restore(unnumbered, restore_unnumbered, journal, later):
    desk, first = restore_unnumbered("approved", journal), unnumbered.first
    receipt = None if later == "query without a receipt" else "receipt-a"
    desk.provider.register("provider-a", finance.ledger.RefundProviderResult("confirmed", receipt, control.NOW))
    assert identity.pay(desk, first, "provider-b") in identity.REFUSED
    if later == "callback" and journal == "kept":
        assert identity.confirm(desk, first, receipt) == "accepted"
    else:
        assert identity.pay(desk, first, "provider-a") == "accounting_adjusted"
    desk.restart()
    assert identity.pay(desk, first, "provider-a") == "refund_not_executable"
    assert identity.confirm(desk, first, "receipt-a") == "quarantined"
    assert _row(desk, first).provider_refund_ref == receipt
    assert desk.provider.submit_calls == ["provider-a"]
    assert finance._posted(unnumbered.cluster, desk.pg.name) == BOOKED


@pytest.mark.parametrize("entry", ["query", "callback"])
@pytest.mark.parametrize("journal", ["kept", "lost"])
@pytest.mark.parametrize("payer", ["denied", "expired"])
def test_a_payer_no_longer_eligible_does_not_hide_the_payout_of_a_restored_request(
        unnumbered, restore_unnumbered, payer, journal, entry):
    desk, first = restore_unnumbered("approval_pending", journal), unnumbered.first
    desk.provider.register("provider-a", finance.ledger.RefundProviderResult("confirmed", "receipt-a", control.NOW))

    def restart():
        desk.restart()
        identity.payer_is(desk, payer)

    restart()
    assert identity.decide(desk, first, identity.REJECT) == "refund_result_pending"
    assert identity.ask(desk, unnumbered.draft) == "refund_result_pending"
    assert identity.decide(desk, first) == "approved"
    restart()
    assert (_row(desk, first).approved_by, _row(desk, first).approved_amount) == (control.REVIEWER.actor_id, None)
    assert identity.pay(desk, first, "provider-b") in identity.REFUSED
    assert finance._posted(unnumbered.cluster, desk.pg.name) == NOTHING
    if entry == "callback" and journal == "kept":
        assert identity.confirm(desk, first, "receipt-a") == "accepted"
    else:
        assert identity.pay(desk, first, "provider-a") == "accounting_adjusted"
    restart()
    assert identity.pay(desk, first, "provider-a") == "refund_not_executable"
    assert (_row(desk, first).provider_refund_ref, _row(desk, first).approved_amount) == ("receipt-a", Decimal("40"))
    assert desk.provider.submit_calls == ["provider-a"]
    assert finance._posted(unnumbered.cluster, desk.pg.name) == BOOKED


# ---- fifth review: the cases of the identity suite, each restore being a real dump into an empty database ----


class Rewound(control.Durable):
    """``rewind`` restores the store alone. The journal and the provider stay as they are."""

    def save(self):
        return finance._backup(self.pg.cluster, self.pg.name, uuid4().hex)

    def rewind(self, image):
        name, _ = finance._restore(self.pg.cluster, image)
        self.pg = SimpleNamespace(cluster=self.pg.cluster, name=name, admin=None)
        self.dsn = f"host={self.pg.cluster.root} port=5432 user=fixture_m14 dbname={name}"
        return self.restart(crash=True)


@pytest.fixture(scope="module")
def server():
    with finance._cluster() as (cluster, _):
        yield cluster


@pytest.fixture
def desk(server, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return Rewound(unwrap(control.desk)(unwrap(finance.ledger.pg)(server)).pg)


@pytest.fixture
def booked(desk):
    """What the last restored database really holds, read by a role that is not the module."""
    yield lambda: finance._posted(desk.pg.cluster, desk.pg.name)


@pytest.mark.parametrize("status", ["failed", "pending", "confirmed"])
@pytest.mark.parametrize("point", identity.POINTS)
def test_a_callback_that_names_other_terms_changes_nothing_after_a_restore(desk, booked, point, status):
    identity.check_a_callback_that_names_other_terms(desk, point, status)
    assert booked() == BOOKED


@pytest.mark.parametrize("point", identity.POINTS)
def test_a_matching_failure_still_frees_the_amount_after_a_restore(desk, booked, point):
    identity.check_a_matching_failure(desk, point)
    assert booked() == BOOKED


@pytest.mark.parametrize("settled", [False, True])
@pytest.mark.parametrize("second_was", ["never sent", "confirmed without a receipt"])
def test_a_callback_cannot_book_the_receipt_of_another_refund_after_a_restore(desk, booked, second_was, settled):
    identity.check_a_receipt_of_another_refund(desk, second_was, settled)
    assert booked() == {"journals": 2, "debit": "80", "credit": "80"}


@pytest.mark.parametrize("answer", ["confirmed", "unknown"])
@pytest.mark.parametrize("point", ["paid", "approval_pending", "approved"])
def test_the_last_charge_of_a_duplicate_stays_after_a_restore(desk, booked, answer, point):
    identity.check_the_last_charge_stays(desk, answer, point)
    assert booked() == NOTHING


def test_another_charge_that_really_stays_still_allows_the_return_after_a_restore(desk, booked):
    identity.check_a_third_charge_allows_another_return(desk)
    assert booked() == {"journals": 1, "debit": "105", "credit": "105"}


def test_an_interrupted_command_keeps_its_key_after_a_restore(desk, booked):
    identity.check_a_command_key_after_an_interruption(desk, True)
    assert booked() == {"journals": 2, "debit": "80", "credit": "80"}


@pytest.mark.parametrize("decision", ["reject", "approve"])
@pytest.mark.parametrize("approval", ["lookup", "restored", "submitted"])
def test_an_attested_key_goes_back_to_its_reviewer_once_lookup_only_mode_ends(desk, booked, approval, decision):
    identity.check_an_attested_key_after_the_mode(desk, approval, decision)
    assert booked() == BOOKED


def test_an_unknown_result_stays_a_lookup_after_lookup_only_mode(desk, booked):
    identity.check_an_unknown_result_after_the_mode(desk)
    assert booked() == NOTHING
