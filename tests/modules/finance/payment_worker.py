"""One separate process of test_ux5_payment_journal.py. The rail is a file, so it outlives every process.

    python payment_worker.py <folder> <attempt> <mode>

``pay``  looks, sends and prints the answer. ``look`` only looks.
``lost`` dies right after the rail took the payment. ``early`` dies right before.
``slow`` stops inside the submission, before the rail took it, until the file ``go`` appears.
"""
import json
import os
import sys
import time
from datetime import date
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "apps/api/src"), str(ROOT)]

from modules.finance.journal import NOT_EXECUTED, Order, PaymentJournal
from modules.finance.ports import PayeeAccount, PaymentResult
from modules.payables.ports import Money

TENANT, SUPPLIER = UUID(int=1), UUID(int=2)
PAID = PaymentResult(status="confirmed", reference="rail-1", bank_line_ref="bank-1", settled_on=date(2026, 4, 2))


def order(key=3, payable=4, version=1, masked="****1234"):
    return Order(TENANT, str(UUID(int=payable)), str(UUID(int=key)), PayeeAccount(
        tenant_id=TENANT, supplier_id=SUPPLIER, supplier_version=version, masked_account=masked, verified=True),
        Money(amount="1050.0000", currency="TWD"))


def journal(folder):
    return PaymentJournal(Path(folder) / "journal.sqlite3")


class FileRail:
    """Appends each accepted submission. Unlike a real rail it does not refuse a repeated key, so a repeat shows."""

    def __init__(self, folder, mode="pay"):
        self.folder, self.mode = Path(folder), mode
        self.accepted = self.folder / "accepted"

    def submissions(self):
        return self.accepted.read_text().split() if self.accepted.exists() else []

    def submit(self, tenant, key, account, amount):
        if self.mode == "early":
            os._exit(9)
        if self.mode == "slow":
            (self.folder / "sending").touch()
            deadline = time.monotonic() + 60
            while not (self.folder / "go").exists() and time.monotonic() < deadline:
                time.sleep(0.02)
        with self.accepted.open("a") as out:
            out.write(key + "\n")
        if self.mode == "lost":
            os._exit(9)
        return PAID

    def query(self, tenant, key):
        return PAID if key in self.submissions() else NOT_EXECUTED


if __name__ == "__main__":
    folder, attempt, mode = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    ready = folder / "ready"
    ready.mkdir(exist_ok=True)
    (ready / str(os.getpid())).touch()
    while not (folder / "start").exists():
        time.sleep(0.005)
    answer = journal(folder).exchange(FileRail(folder, mode), order(), attempt, send=mode != "look")
    print(json.dumps([answer.action, answer.result.status, answer.reason]))
