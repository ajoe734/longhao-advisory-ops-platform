"""UC-21-G17. Only payment rails and synthetic identities are fixtures."""
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
from decimal import Decimal
import json
import shutil

import pytest

from scripts import recovery_drill as drill
from scripts import recovery_finance_drill as finance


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
        "outcome": "accounting_adjusted", "journals": 1, "rejections": ["forbidden", "resource_not_found"],
    }


@pytest.mark.parametrize("point", ["submitted", "reconciliation_required"])
def test_stored_refund_key_rejects_replacement_before_query(report, point):
    assert report["refunds"][point]["changed"] == {
        "queries": ["provider-key-1"], "submissions": ["provider-key-1"],
        "outcome": "provider_idempotency_key_mismatch", "journals": 0,
        "rejections": ["forbidden", "resource_not_found"],
    }


class DuplicateApprovedRefund(AssertionError):
    pass


@pytest.mark.xfail(strict=True, raises=DuplicateApprovedRefund,
                   reason="UX5-REFUND: approved backup lost the original key and a new key paid twice")
def test_approved_restore_changed_key_must_never_pay_twice(report):
    result = report["refunds"]["approved"]["changed"]
    assert result["rejections"] == ["forbidden", "resource_not_found"]
    if result["submissions"] == ["provider-key-1", "provider-key-2"]:
        assert report["refund_duplicate_detected"]
        assert result["queries"] == result["submissions"]
        assert result["outcome"] == "accounting_adjusted" and result["journals"] == 1
        raise DuplicateApprovedRefund(result)
    assert result["submissions"] == ["provider-key-1"]
    assert not report["refund_duplicate_detected"]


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
