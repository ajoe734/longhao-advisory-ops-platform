"""Run in the isolated #665 + finance.patch + ledger-inbox.diff tree. No PostgreSQL server."""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from modules.finance_control.domain import DependencyUnavailableError, InboxReceipt
from modules.finance_control.postgres_repository import _Unit
from modules.finance_control.repository import RenewalInstructionNotice, StoreState


class Statements:
    """Capture psycopg binds and return them as rows to a fresh unit of work."""

    def __init__(self):
        self.tables = {"core.inbox": [], "finance.renewal_notice": []}

    def execute(self, query, args):
        if isinstance(query, str):
            assert args[0] == tenant
            if "FROM core.outbox" in query:
                return [source] if len(args) > 1 else []
            return next(rows for table, rows in self.tables.items() if f"FROM {table} " in query)
        target, columns = query.as_string().replace('"', '').split(' (', 1)
        names = columns.split(')', 1)[0].split(',')
        assert len(set(names)) == len(names)
        row = dict(zip(names, (getattr(value, 'obj', value) for value in args), strict=True))
        self.tables[target.removeprefix('INSERT INTO ')].append(row)


tenant, contract, event, customer, service = (str(uuid4()) for _ in range(5))
now = datetime.now(timezone.utc)
receipt = InboxReceipt(tenant, "M14", "M02", event, "contract.renewal_instruction_recorded",
                       "a" * 64, contract, 1, "applied", "applied", now, 3)
source = dict(asdict(receipt), schema_version="1.0.0", aggregate_type="contract")
state = StoreState()
state.inbox[tenant, "M14", "M02", event] = receipt
state.renewal_notices[tenant, event] = RenewalInstructionNotice(
    contract, customer, (service,), "declined", now + timedelta(days=10), now, 3)
db = Statements()
_Unit(db, tenant)._flush_messages(StoreState(), state)
loaded = StoreState()
_Unit(db, tenant)._load_messages(loaded)
assert loaded.inbox == state.inbox
assert loaded.renewal_notices == state.renewal_notices, "lost renewal notice"
_Unit(db, tenant)._flush_messages(state, loaded)
assert all(len(rows) == 1 for rows in db.tables.values())
for invalid in ([], [dict(db.tables["finance.renewal_notice"][0], aggregate_version=4)]):
    db.tables["finance.renewal_notice"] = invalid
    try:
        _Unit(db, tenant)._load_messages(StoreState())
    except DependencyUnavailableError:
        continue
    raise AssertionError("inconsistent renewal notice accepted")
print("notice round trip, unchanged flush and two inconsistent reads checked")
