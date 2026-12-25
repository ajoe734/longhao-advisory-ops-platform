"""PostgreSQL unit of work for the UC-05 Decision Inbox.

Mirrors the ``atomic``/``read``/``snapshot``/``has_event`` contract defined by
``InMemoryDecisionRepository``/``SQLiteDecisionRepository`` in ``.repository``
exactly, so ``DecisionInbox`` and the existing HTTP router in ``.http`` need
no change to use it. Bound to one tenant at construction time, matching this
module's existing single-tenant-per-mount composition (``synthetic.py``'s
``register``, ``http.create_router``'s ``tenant_id`` argument). Every call
opens, role-checks and tears down its own connection -- there is no shared
connection, no process-local cache, and no SQLite/in-memory fallback on any
failure; a connection or role/schema problem always raises.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from typing import Any, Callable, TypeVar
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from longhao_platform.types import PlatformError
from modules.pantheon_intake.domain import canonical_hash, wire_time

from .repository import DecisionStore, _case_from_json, _case_to_json, _parse_time

T = TypeVar("T")

# Match the OpenAPI operation IDs used by the shared receipt ledger.
_INGEST_OPERATION = "ingest_decision_event"
_ACTION_OPERATION = "act_on_decision_case"


class DecisionPersistenceUnavailable(PlatformError):
    """Raised instead of leaking driver diagnostics (DSNs, SQL, row values)."""

    def __init__(self) -> None:
        super().__init__(503, "DECISION_PERSISTENCE_UNAVAILABLE", "決策資料暫時無法存取，請稍後重試。", retryable=True)


def _require(ok: Any) -> None:
    if not ok:
        raise DecisionPersistenceUnavailable()


def _uuid_str(value: Any) -> str | None:
    return str(value) if value is not None else None


class PostgresDecisionRepository:
    """No shared connection, process cache, or SQLite/in-memory fallback."""

    is_fake = False

    def __init__(self, dsn: str, tenant_id: str, *, receipt_retention: timedelta) -> None:
        if not isinstance(receipt_retention, timedelta) or receipt_retention <= timedelta():
            raise RuntimeError("UC-05 requires a positive receipt retention interval")
        self._receipt_retention = receipt_retention
        if not isinstance(dsn, str) or not dsn.strip():
            raise RuntimeError("UC-05 PostgreSQL repository requires a DSN")
        try:
            tenant = str(UUID(str(tenant_id)))
        except (TypeError, ValueError):
            raise RuntimeError("UC-05 PostgreSQL repository requires a tenant UUID") from None
        self._dsn = dsn
        self.tenant_id = tenant
        try:
            with self._connection(write=False) as db:
                db.execute("SELECT state, version FROM research.decision_case LIMIT 0")
                db.execute("SELECT state FROM research.decision_source_quarantine LIMIT 0")
                db.execute("SELECT response FROM research.decision_action_response LIMIT 0")
                db.execute("SELECT redacted_response FROM core.idempotency_record LIMIT 0")
        except DecisionPersistenceUnavailable:
            raise RuntimeError("UC-05 PostgreSQL role, schema or connection unavailable") from None

    @contextmanager
    def _connection(self, *, write: bool):
        try:
            with psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5) as db:
                # Readers must see one snapshot across all tables. Writers
                # need a new snapshot after waiting for the tenant lock.
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED" if write else
                           "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL TIME ZONE 'UTC'")
                db.execute("SET LOCAL lock_timeout = '10s'")
                roles = db.execute(
                    "SELECT rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
                    "FROM pg_roles WHERE rolname IN (session_user, 'longhao_m05')"
                ).fetchall()
                _require(len(roles) == 2 and all(
                    not (role["rolsuper"] or role["rolbypassrls"] or role["rolcreatedb"] or role["rolcreaterole"])
                    for role in roles
                ))
                db.execute("SET LOCAL ROLE longhao_m05")
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant_id,))
                self._check_schema(db)
                _require(db.execute("SELECT 1 FROM core.tenant WHERE id=%s", (self.tenant_id,)).fetchone())
                yield db
        except (psycopg.Error, OSError):
            # Driver diagnostics can contain DSNs, SQL arguments and row values.
            raise DecisionPersistenceUnavailable() from None

    @staticmethod
    def _check_schema(db) -> None:
        tables = [
            "research.decision_case", "research.decision_source_quarantine", "research.decision_action_response",
            "core.outbox", "core.audit_event", "core.idempotency_record",
        ]
        row = db.execute(
            "SELECT count(*) AS n FROM pg_class c WHERE oid = ANY(%s::regclass[]) "
            "AND relrowsecurity AND relforcerowsecurity AND row_security_active(oid) "
            "AND has_table_privilege(oid, 'INSERT') "
            # core.audit_event is insert-only for a business module by platform
            # design (database/migrations/0004_database_roles.sql only grants
            # INSERT on it to longhao_tenant_access); this module never reads
            # its own audit trail back through this repository.
            "AND (oid = 'core.audit_event'::regclass OR has_table_privilege(oid, 'SELECT')) "
            "AND NOT pg_has_role(session_user, relowner, 'MEMBER')",
            (tables,),
        ).fetchone()
        _require(row is not None and row["n"] == len(tables))
        writable = db.execute(
            "SELECT has_table_privilege('research.decision_case', 'UPDATE') "
            "AND has_table_privilege('research.decision_source_quarantine', 'UPDATE') "
            "AND NOT pg_has_role(session_user, datdba, 'MEMBER') AS ok "
            "FROM pg_database WHERE datname = current_database()"
        ).fetchone()
        _require(writable is not None and writable["ok"])

    def atomic(self, callback: Callable[[DecisionStore], T]) -> T:
        with self._connection(write=True) as db:
            # Serialize every writer for this tenant, even one whose key or
            # case does not exist yet (first ingest, first conflict). READ
            # COMMITTED takes a fresh snapshot after the lock wait, so the
            # load below can never race a writer that committed first.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('decision:' || %s, 0))", (self.tenant_id,))
            store = self._load(db)
            baseline = deepcopy(store)
            result = callback(store)
            self._write(db, baseline, store)
        return deepcopy(result)

    def read(self, callback: Callable[[DecisionStore], T]) -> T:
        with self._connection(write=False) as db:
            return deepcopy(callback(self._load(db)))

    def snapshot(self) -> DecisionStore:
        return self.read(lambda store: store)

    def has_event(self, tenant_id: str, event_id: str) -> bool:
        _require(tenant_id == self.tenant_id)
        with self._connection(write=False) as db:
            return db.execute(
                "SELECT 1 FROM research.decision_case WHERE tenant_id=%s AND event_id=%s",
                (tenant_id, event_id),
            ).fetchone() is not None

    def _load(self, db) -> DecisionStore:
        # Importing the case class here avoids a module-import cycle with the
        # service that owns its behavior (matches SQLiteDecisionRepository).
        from .service import DecisionCase

        store = DecisionStore()
        for row in db.execute(
            "SELECT state FROM research.decision_case WHERE tenant_id=%s ORDER BY created_at, id", (self.tenant_id,),
        ):
            case = _case_from_json(row["state"], DecisionCase)
            store.cases[case.id] = case
            store.events[(self.tenant_id, case.event["event_id"])] = case
        for row in db.execute(
            "SELECT state FROM research.decision_source_quarantine WHERE tenant_id=%s ORDER BY created_at, event_id",
            (self.tenant_id,),
        ):
            value = row["state"]
            store.source_quarantine[(self.tenant_id, value["event_id"], value["payload_sha256"])] = value
        for row in db.execute(
            "SELECT actor_id, idempotency_key, request_sha256, redacted_response, completed_at FROM core.idempotency_record "
            "WHERE tenant_id=%s AND operation=%s",
            (self.tenant_id, _INGEST_OPERATION),
        ):
            store.ingest_keys[(self.tenant_id, str(row["actor_id"]), row["idempotency_key"])] = (
                row["redacted_response"]["event_id"], row["request_sha256"], wire_time(row["completed_at"]),
            )
        for row in db.execute(
            "SELECT r.actor_id, r.idempotency_key, r.request_sha256, r.redacted_response, a.response "
            "FROM core.idempotency_record r LEFT JOIN research.decision_action_response a "
            "ON (a.tenant_id, a.receipt_id, a.actor_id, a.request_sha256) = "
            "(r.tenant_id, r.id, r.actor_id, r.request_sha256) WHERE r.tenant_id=%s AND r.operation=%s",
            (self.tenant_id, _ACTION_OPERATION),
        ):
            response = row["response"]
            _require(response and row["redacted_response"] == {
                "decision_case_id": response["id"], "version": response["version"],
            })
            store.receipts[(self.tenant_id, str(row["actor_id"]), row["idempotency_key"])] = (
                row["request_sha256"], response,
            )
        # core.audit_event is insert-only for this module (see _check_schema);
        # `store.audit_events` therefore starts empty on every load and is
        # used purely as this transaction's own scratch list of new rows to
        # insert in `_write` -- never as a durable cache of audit history.
        for row in db.execute(
            "SELECT event_id, event_type, schema_version, aggregate_type, aggregate_id, aggregate_version, "
            "sequence_no, idempotency_key, classification, payload_sha256, payload, correlation_id, "
            "causation_id, occurred_at, emitted_at FROM core.outbox WHERE tenant_id=%s AND producer='M05' "
            "AND aggregate_type='decision_case' AND event_type='decision.case_changed'",
            (self.tenant_id,),
        ):
            event_id = str(row["event_id"])
            store.outbox[event_id] = {
                "event_id": event_id, "event_type": row["event_type"], "schema_version": row["schema_version"],
                "tenant_id": self.tenant_id, "producer": "M05", "aggregate_type": row["aggregate_type"],
                "aggregate_id": str(row["aggregate_id"]), "aggregate_version": row["aggregate_version"],
                "sequence_no": row["sequence_no"], "correlation_id": str(row["correlation_id"]),
                "causation_id": _uuid_str(row["causation_id"]), "idempotency_key": row["idempotency_key"],
                "classification": row["classification"], "payload_sha256": row["payload_sha256"],
                "payload": row["payload"], "occurred_at": wire_time(row["occurred_at"]),
                "emitted_at": wire_time(row["emitted_at"]),
            }
        return store

    def _write(self, db, baseline: DecisionStore, store: DecisionStore) -> None:
        for case in store.cases.values():
            old = baseline.cases.get(case.id)
            if old is None:
                db.execute(
                    "INSERT INTO research.decision_case (tenant_id, id, event_id, payload_sha256, version, state) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    (
                        self.tenant_id, case.id, case.event["event_id"], case.event["payload_sha256"], case.version,
                        Jsonb(_case_to_json(case)),
                    ),
                )
            elif case.version != old.version:
                result = db.execute(
                    "UPDATE research.decision_case SET state=%s, payload_sha256=%s, version=%s, updated_at=clock_timestamp() "
                    "WHERE tenant_id=%s AND id=%s AND version=%s",
                    (Jsonb(_case_to_json(case)), case.event["payload_sha256"], case.version, self.tenant_id, case.id,
                     old.version),
                )
                _require(result.rowcount == 1)
        for key, row in store.source_quarantine.items():
            tenant, event_id, digest = key
            old = baseline.source_quarantine.get(key)
            if old is None:
                db.execute(
                    "INSERT INTO research.decision_source_quarantine (tenant_id, event_id, payload_sha256, state) "
                    "VALUES (%s, %s, %s, %s)",
                    (tenant, event_id, digest, Jsonb(row)),
                )
            elif row != old:
                result = db.execute(
                    "UPDATE research.decision_source_quarantine SET state=%s, updated_at=clock_timestamp() "
                    "WHERE tenant_id=%s AND event_id=%s AND payload_sha256=%s",
                    (Jsonb(row), tenant, event_id, digest),
                )
                _require(result.rowcount == 1)
        for key, value in store.ingest_keys.items():
            if key in baseline.ingest_keys:
                continue
            tenant, actor, idempotency_key = key
            event_id, digest, _received_at = value
            db.execute(
                "INSERT INTO core.idempotency_record "
                "(tenant_id, actor_id, operation, idempotency_key, request_sha256, redacted_response, "
                "completed_at, expires_at) VALUES (%s, %s, %s, %s, %s, %s, clock_timestamp(), clock_timestamp() + %s)",
                (tenant, actor, _INGEST_OPERATION, idempotency_key, digest, Jsonb({"event_id": event_id}),
                 self._receipt_retention),
            )
        for key, value in store.receipts.items():
            if key in baseline.receipts:
                continue
            tenant, actor, idempotency_key = key
            fingerprint, response = value
            locator = {"decision_case_id": response["id"], "version": response["version"]}
            receipt = db.execute(
                "INSERT INTO core.idempotency_record "
                "(tenant_id, actor_id, operation, idempotency_key, request_sha256, redacted_response, "
                "response_status, completed_at, expires_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, 200, clock_timestamp(), clock_timestamp() + %s) RETURNING id",
                (tenant, actor, _ACTION_OPERATION, idempotency_key, fingerprint, Jsonb(locator), self._receipt_retention),
            ).fetchone()
            db.execute(
                "INSERT INTO research.decision_action_response "
                "(tenant_id, receipt_id, actor_id, request_sha256, response) VALUES (%s, %s, %s, %s, %s)",
                (tenant, receipt["id"], actor, fingerprint, Jsonb(response)),
            )
        for audit in store.audit_events[len(baseline.audit_events):]:
            reason_code = audit.get("reason_code")
            resource_id = audit.get("decision_case_id") or audit["id"]
            redacted = {key: value for key, value in audit.items() if key not in {
                "id", "tenant_id", "action", "actor_id", "correlation_id", "recorded_at",
            }}
            db.execute(
                "INSERT INTO core.audit_event "
                "(tenant_id, id, actor_id, action, resource_type, resource_id, correlation_id, outcome, "
                "classification, redacted_changes, occurred_at, event_hash) "
                "VALUES (%s, %s, %s, %s, 'decision_case', %s, %s, %s, 'internal', %s, %s, %s)",
                (
                    audit["tenant_id"], audit["id"], audit["actor_id"], audit["action"], resource_id,
                    audit["correlation_id"], "denied" if reason_code else "success", Jsonb(redacted),
                    _parse_time(audit["recorded_at"]), canonical_hash(audit),
                ),
            )
        for event_id, envelope in store.outbox.items():
            if event_id in baseline.outbox:
                continue
            db.execute(
                "INSERT INTO core.outbox "
                "(tenant_id, event_id, event_type, schema_version, producer, aggregate_type, aggregate_id, "
                "aggregate_version, sequence_no, idempotency_key, classification, payload_sha256, payload, "
                "correlation_id, causation_id, occurred_at, emitted_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    envelope["tenant_id"], envelope["event_id"], envelope["event_type"], envelope["schema_version"],
                    envelope["producer"], envelope["aggregate_type"], envelope["aggregate_id"],
                    envelope["aggregate_version"], envelope["sequence_no"], envelope["idempotency_key"],
                    envelope["classification"], envelope["payload_sha256"], Jsonb(envelope["payload"]),
                    envelope["correlation_id"], envelope["causation_id"], _parse_time(envelope["occurred_at"]),
                    _parse_time(envelope["emitted_at"]),
                ),
            )
