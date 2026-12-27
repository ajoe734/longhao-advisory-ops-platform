"""UX5-LEDGER G17: separate operating system processes share one payment journal and pay once.

payment_worker.py is the other process. It uses the production journal and a rail that is a plain file.
These cases prove one host with one volume. They say nothing about a network file system or a real bank.
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from payment_worker import PAID, TENANT, FileRail, journal, order  # noqa: E402

from longhao_platform.types import PlatformError  # noqa: E402
from modules.finance.journal import NOT_EXECUTED, UNKNOWN, PaymentJournal  # noqa: E402

WORKER = Path(__file__).with_name("payment_worker.py")


@pytest.fixture
def folder(tmp_path):
    journal(tmp_path).reserve(order())
    return tmp_path


def spawn(folder, attempt, mode, *key):
    return subprocess.Popen([sys.executable, str(WORKER), str(folder), str(attempt), mode, *map(str, key)], stdout=subprocess.PIPE, text=True)


def finish(process, code=0):
    out, _ = process.communicate(timeout=120)
    assert process.returncode == code, out
    return json.loads(out) if code == 0 else None


def run(folder, attempt, mode, code=0):
    (folder / "start").touch()
    return finish(spawn(folder, attempt, mode), code)


def wait_for(condition):
    deadline = time.monotonic() + 90
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_processes_that_release_the_same_payment_at_once_send_it_once(folder):
    workers = [spawn(folder, 1, "pay") for _ in range(6)]
    wait_for(lambda: (folder / "ready").exists() and len(list((folder / "ready").iterdir())) == 6)
    (folder / "start").touch()
    answers = [finish(worker) for worker in workers]
    assert FileRail(folder).submissions() == [order().key]
    assert [action for action, _, _ in answers].count("submit") == 1
    assert {status for _, status, _ in answers} <= {"confirmed", "not_executed"}
    assert run(folder, 1, "pay") == ["inquiry", "confirmed", None]
    assert len(FileRail(folder).submissions()) == 1


def test_processes_that_reserve_different_keys_for_one_payable_send_one_of_them(tmp_path):
    """Six applications on diverged copies of the store, each with its own key for the same payable."""
    workers = [spawn(tmp_path, 1, "claim", key) for key in range(10, 16)]
    wait_for(lambda: (tmp_path / "ready").exists() and len(list((tmp_path / "ready").iterdir())) == 6)
    (tmp_path / "start").touch()
    answers = [finish(worker) for worker in workers]
    [paid] = FileRail(tmp_path).submissions()
    assert [row[1] for row in answers if row[0] == "submit"] == ["confirmed"]
    # The others were refused with the key that is taken, or reserved in time and then only looked.
    assert {tuple(row) for row in answers if row[0] != "submit"} <= {
        ("refused", "PAYMENT_ALREADY_INSTRUCTED", paid), ("inquiry", "not_executed", None)}
    assert [entry.key for entry in PaymentJournal.holding(journal(tmp_path).entries(TENANT, order().payable_id))] == [paid]


def test_a_process_killed_after_the_rail_took_the_payment_leaves_a_lookup(folder):
    run(folder, 1, "lost", code=9)
    # Neither a replay of the release nor an authorized resubmission sends it again.
    assert run(folder, 1, "pay") == ["inquiry", "confirmed", None]
    assert run(folder, 2, "pay") == ["inquiry", "confirmed", None]
    assert len(FileRail(folder).submissions()) == 1


def test_a_process_killed_before_the_rail_took_it_needs_a_new_authorization(folder):
    run(folder, 1, "early", code=9)
    assert not journal(folder).sending(TENANT, order().payable_id), "the lock of a dead sender is free"
    assert run(folder, 1, "pay") == ["inquiry", "not_executed", None]
    assert run(folder, 1, "pay") == ["inquiry", "not_executed", None]
    assert not FileRail(folder).submissions()
    assert run(folder, 2, "pay") == ["submit", "confirmed", None]
    assert len(FileRail(folder).submissions()) == 1


def test_not_executed_from_a_lookup_beside_a_running_submission_settles_nothing(folder):
    (folder / "start").touch()
    sender = spawn(folder, 1, "slow")
    wait_for((folder / "sending").exists)
    assert journal(folder).sending(TENANT, order().payable_id)
    assert run(folder, 1, "look") == ["inquiry", "not_executed", None]
    [entry] = journal(folder).entries(TENANT, order().payable_id)
    assert (entry.state, entry.sent, entry.attempt) == ("unknown", True, 1)
    # A second authorization waits for the first sender, gives up and only looks.
    assert run(folder, 2, "pay")[0] == "inquiry" and not FileRail(folder).submissions()
    (folder / "go").touch()
    assert finish(sender) == ["submit", "confirmed", None]
    assert len(FileRail(folder).submissions()) == 1


@pytest.mark.skipif(os.name == "nt", reason="SIGKILL")
def test_a_killed_sender_frees_its_lock_but_not_its_attempt(folder):
    (folder / "start").touch()
    sender = spawn(folder, 1, "slow")
    wait_for((folder / "sending").exists)
    sender.send_signal(signal.SIGKILL)
    finish(sender, -signal.SIGKILL)
    assert not journal(folder).sending(TENANT, order().payable_id)
    assert run(folder, 1, "pay") == ["inquiry", "not_executed", None]
    assert run(folder, 2, "pay") == ["submit", "confirmed", None]


# ---- rules of one entry -------------------------------------------------------------------


def test_only_the_recorded_terms_are_sent(folder):
    book, rail = journal(folder), FileRail(folder)
    for other in (order(version=2), order(masked="****7799")):
        assert book.reserve(other) is False
        answer = book.exchange(rail, other, 1, send=True)
        assert (answer.action, answer.result, answer.reason) == ("inquiry", UNKNOWN, "payment_terms_mismatch")
    assert book.exchange(rail, order(key=9), 1, send=True).reason == "payment_history_missing"
    assert not rail.submissions()
    assert book.exchange(rail, order(), 1, send=True).result == PAID


def test_a_second_key_waits_until_the_first_one_failed(folder):
    book, rail = journal(folder), FileRail(folder)
    # Both keys were authorized before either was sent, as two diverged copies of the store could do.
    book.reserve(order(key=5))
    assert book.exchange(rail, order(), 1, send=True).action == "submit"
    with pytest.raises(PlatformError, match="PAYMENT_ALREADY_INSTRUCTED"):
        book.reserve(order(key=5))
    answer = book.exchange(rail, order(key=5), 1, send=True)
    assert (answer.action, answer.result) == ("inquiry", NOT_EXECUTED)
    assert rail.submissions() == [order().key]


def test_an_authorization_older_than_the_rails_denial_sends_nothing(folder):
    """The resubmission was approved while the first answer was still open. The denial has to come first."""
    book, rail = journal(folder), FileRail(folder)
    accept, rail.submit = rail.submit, lambda *args: UNKNOWN
    assert book.exchange(rail, order(), 1, send=True).action == "submit"
    rail.submit = accept
    answer = book.exchange(rail, order(), 2, send=True)
    assert (answer.action, answer.result) == ("inquiry", NOT_EXECUTED) and not rail.submissions()
    assert book.exchange(rail, order(), 3, send=True).result == PAID


def test_the_attempt_is_on_disk_before_the_rail_hears_of_it(folder):
    seen = []

    class Watching(FileRail):
        def submit(self, *args):
            with sqlite3.connect(folder / "journal.sqlite3") as db:
                seen.extend(db.execute("SELECT state, sent, attempt FROM instruction"))
            return super().submit(*args)

    journal(folder).exchange(Watching(folder), order(), 1, send=True)
    assert seen == [("unknown", 1, 1)]


def test_a_payment_reported_after_a_definite_failure_is_held_for_a_person(folder):
    book, rail = journal(folder), FileRail(folder)
    rail.submit = lambda *args: PAID.model_copy(update={"status": "failed", "bank_line_ref": None, "settled_on": None})
    assert book.exchange(rail, order(), 1, send=True).result.status == "failed"
    rail.query = lambda *args: PAID
    answer = book.exchange(rail, order(), 1, send=False)
    assert (answer.result, answer.reason) == (UNKNOWN, "payment_evidence_conflict")
    # From now on the payable is taken again, so no other key can be paid beside it.
    with pytest.raises(PlatformError, match="PAYMENT_ALREADY_INSTRUCTED"):
        book.reserve(order(key=5))
