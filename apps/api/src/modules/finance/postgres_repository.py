"""Payment batches and cost records in PostgreSQL, in the same transaction as payables' receipts.

Schema: database/migrations/0009_payables.sql and database/proposals/ux-v5/ledger/spending-persistence.sql.
Each command appends one revision. ``finance.payment_instruction`` and ``finance.cost_claim`` hold the two
rules the database enforces by itself: one live payment and one cost record per payable.
"""
from __future__ import annotations

from uuid import UUID

from psycopg import errors
from psycopg.types.json import Jsonb

from longhao_platform.types import AggregateRecord, Command, PlatformError, Principal
from modules.payables.postgres_repository import PostgresRepository, _insert

from .domain import BATCH, COST_KINDS, EVENTS, refuse

_CURRENT = """
    SELECT r.id, r.version, v.state FROM finance.spending_record r JOIN finance.spending_revision v
      ON (v.tenant_id, v.kind, v.record_id, v.version) = (r.tenant_id, r.kind, r.id, r.version)
    WHERE r.tenant_id=%s AND r.kind=%s
"""


class SpendingRepository(PostgresRepository):
    events = {**PostgresRepository.events, **EVENTS}
    tables = (*PostgresRepository.tables, "finance.spending_record", "finance.spending_revision",
              "finance.payment_instruction", "finance.cost_claim")

    def _lock_scopes(self, kind: str, uid: UUID) -> list[tuple[str, ...]]:
        # A batch, a budget and a cost record are each decided from the tenant's other records.
        # Taken before the first read, so a waiting command sees everything the one before it stored.
        shared = [("spending",)] if kind in EVENTS else []
        return [*shared, *super()._lock_scopes(kind, uid)]

    def _state(self, db, tenant: UUID, kind: str, uid: UUID) -> tuple[dict | None, int]:
        if kind not in EVENTS:
            return super()._state(db, tenant, kind, uid)
        row = db.execute(_CURRENT + " AND r.id=%s", (tenant, kind, uid)).fetchone()
        return (row[2], row[1]) if row else (None, 0)

    def rows(self, tenant_id: UUID, kind: str) -> list[AggregateRecord]:
        if kind not in EVENTS:
            return super().rows(tenant_id, kind)
        with self._reading(tenant_id) as db:
            found = db.execute(_CURRENT + " ORDER BY r.created_at, r.id", (tenant_id, kind)).fetchall()
        return [AggregateRecord(tenant_id, kind, uid, version, state) for uid, version, state in found]

    def _write_revision(self, db, command: Command, principal: Principal, version: int, state: dict) -> None:
        kind, tenant, uid = command.aggregate_type, principal.tenant_id, command.aggregate_id
        if kind not in EVENTS:
            super()._write_revision(db, command, principal, version, state)
            return
        if version == 1:
            _insert(db, "finance.spending_record", tenant_id=tenant, kind=kind, id=uid)
        elif db.execute("""
            UPDATE finance.spending_record SET updated_at=clock_timestamp()
            WHERE tenant_id=%s AND kind=%s AND id=%s AND version=%s
        """, (tenant, kind, uid, version - 1)).rowcount != 1:
            raise PlatformError(412, "STALE_AGGREGATE_VERSION")
        _insert(db, "finance.spending_revision", tenant_id=tenant, kind=kind, record_id=uid, version=version,
                recorded_by=principal.actor_id, operation=command.name, state=Jsonb(state))
        try:
            # The savepoint keeps the transaction usable, so the caller gets this answer and not an outage.
            with db.transaction():
                if kind == BATCH:
                    self._write_instructions(db, tenant, uid, version, state)
                elif kind in COST_KINDS and (state["status"] != "returned" or state.get("effective")):
                    db.execute("""
                        INSERT INTO finance.cost_claim (tenant_id, payable_id, kind, record_id) VALUES (%s,%s,%s,%s)
                        ON CONFLICT (tenant_id, payable_id) DO UPDATE SET kind=EXCLUDED.kind
                    """, (tenant, UUID(state["payable_id"]), kind, uid))
        except errors.UniqueViolation:
            refuse("PAYMENT_ALREADY_INSTRUCTED" if kind == BATCH else "COST_ALREADY_RECORDED")

    @staticmethod
    def _write_instructions(db, tenant: UUID, uid: UUID, version: int, state: dict) -> None:
        for item in state["items"]:
            progress = {"live": state["status"] != "returned" and item["status"] != "failed",
                        **{name: item[name] for name in ("status", "attempts", "reference", "bank_line_ref", "settled_on")}}
            if version == 1:
                _insert(db, "finance.payment_instruction", tenant_id=tenant, batch_id=uid,
                        instruction_key=UUID(item["instruction_key"]), payable_id=UUID(item["payable_id"]),
                        supplier_id=UUID(item["supplier_id"]), supplier_version=item["supplier_version"],
                        masked_account=item["masked_account"], amount=item["gross"]["amount"],
                        currency=item["gross"]["currency"], **progress)
            elif db.execute("""
                UPDATE finance.payment_instruction
                SET live=%s, status=%s, attempts=%s, reference=%s, bank_line_ref=%s, settled_on=%s
                WHERE tenant_id=%s AND batch_id=%s AND payable_id=%s AND instruction_key=%s
            """, (*progress.values(), tenant, uid, UUID(item["payable_id"]), UUID(item["instruction_key"]))).rowcount != 1:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION")
