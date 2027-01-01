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

import pytest

from scripts import recovery_drill as drill
from scripts import recovery_finance_drill as finance
from tests.modules.finance_control import test_ux5_postgres_persistence as control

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
