"""M02 activation worker storage. No connection is held across a provider call."""
from __future__ import annotations

import json
from contextlib import contextmanager

from longhao_platform.types import PlatformError
from modules.contracts_entitlements.domain import canonical_hash


class PostgresActivationRepository:
    """connect() returns a fresh psycopg connection using the worker login."""

    def __init__(self, connect, tenant_id: str):
        self.tenant_id = tenant_id
        self.connect = connect

    @contextmanager
    def _transaction(self, tenant):
        if tenant != self.tenant_id:
            raise PlatformError(403, "subscription_access_denied", "不可跨租戶查詢或更新開通紀錄。")
        with self.connect() as db, db.transaction():
            db.execute("SET LOCAL search_path = pg_catalog")
            db.execute("SET LOCAL ROLE longhao_m02")
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
            yield db

    def load(self, scope):
        tenant, application, rights = scope
        with self._transaction(tenant) as db:
            row = db.execute("""
                SELECT s.version, s.state, s.portfolio_refs, s.first_submitted_at, s.last_checked_at,
                       s.next_check_at, s.escalation_required_at, s.backfilled_at, s.receipt_payload,
                       r.retried_at, r.not_executed_ref
                  FROM contract.subscription_activation_sync s
                  LEFT JOIN LATERAL (
                      SELECT x.retried_at, x.not_executed_ref
                        FROM contract.subscription_activation_retry x
                       WHERE x.tenant_id = s.tenant_id AND x.application_id = s.application_id
                         AND x.sync_idempotency_key = s.sync_idempotency_key AND x.result = 'resent'
                       ORDER BY x.retried_at DESC, x.created_at DESC LIMIT 1
                  ) r ON true
                 WHERE s.tenant_id = %s AND s.application_id = %s AND s.entitlement_ids = %s::jsonb
            """, (tenant, application, json.dumps(rights))).fetchone()
        if row is None:
            return 0, {}
        fields = ("submitted_at", "last_checked_at", "next_check_at", "escalation_required_at",
                  "backfilled_at", "receipt", "retried_at", "not_executed_ref")
        sync = {key: value for key, value in zip(fields, row[3:], strict=True) if value is not None}
        return row[0], dict(sync, state=row[1], command=(rights, tuple(row[2])))

    def save(self, scope, sync, version):
        with self._transaction(scope[0]) as db:
            return self.save_in_transaction(db, scope, sync, version)

    @staticmethod
    def save_in_transaction(db, scope, sync, version):
        """Also usable in the transaction recording an operator's retry receipt."""
        tenant, application, rights = scope
        active, portfolios = sync["command"]
        if active != rights:
            raise ValueError("activation scope changed")
        receipt = sync.get("receipt")
        answer = (receipt["receipt_ref"], receipt["received_at"], receipt["adapter"],
                  json.dumps(receipt)) if receipt else (None,) * 4
        values = (sync["state"], sync.get("submitted_at"), sync.get("last_checked_at"),
                  sync["next_check_at"], sync.get("escalation_required_at"), sync.get("backfilled_at"), *answer)
        identity = (tenant, application, json.dumps(rights), json.dumps(portfolios))
        if version == 0:
            # Concurrent reservations can collide on either the deterministic key
            # or the unique entitlement set. Both must lose before submission.
            row = db.execute("""
                INSERT INTO contract.subscription_activation_sync
                    (tenant_id, application_id, entitlement_ids, portfolio_refs, sync_idempotency_key,
                     submission_count, state, first_submitted_at, last_checked_at, next_check_at,
                     escalation_required_at, backfilled_at, receipt_ref, receipt_received_at,
                     adapter_name, receipt_payload)
                VALUES (%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                ON CONFLICT DO NOTHING RETURNING version
            """, (*identity, "sync-" + canonical_hash(scope), int(values[1] is not None), *values)).fetchone()
        else:
            row = db.execute("""
                UPDATE contract.subscription_activation_sync
                   SET state = %s, first_submitted_at = %s, last_checked_at = %s, next_check_at = %s,
                       escalation_required_at = %s, backfilled_at = %s, receipt_ref = %s,
                       receipt_received_at = %s, adapter_name = %s, receipt_payload = %s::jsonb,
                       lookup_count = lookup_count + (last_checked_at IS DISTINCT FROM %s)::int
                 WHERE tenant_id = %s AND application_id = %s AND entitlement_ids = %s::jsonb
                   AND portfolio_refs = %s::jsonb AND version = %s RETURNING version
            """, (*values, sync.get("last_checked_at"), *identity, version)).fetchone()
        if not row:
            raise PlatformError(409, "activation_version_conflict", "開通紀錄已更新，請重新查詢。", retryable=True)
        return row[0]
