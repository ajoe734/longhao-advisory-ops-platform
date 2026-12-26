"""PostgreSQL unit of work for the UC-02 portfolio catalogue.

Mirrors the ``atomic``/``read``/``snapshot`` contract of ``CatalogRepository``
so ``PortfolioCatalogService`` and its HTTP router need no change to use it.
Bound to one tenant at construction, like ``PostgresDecisionRepository``.
Every call opens, role-checks and tears down its own connection. There is no
process cache and no in-memory fallback: a connection, role or schema problem
always raises.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta
from hashlib import sha256
import json
from threading import local
from typing import Any, Callable, Iterator, TypeVar
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Json, Jsonb

from modules.pantheon_intake.domain import ConflictError, DependencyUnavailableError, DomainError, ForbiddenError

from .domain import (
    CatalogAuditEvent, CatalogIdempotencyReceipt, CatalogOutboxEvent, CatalogReview, PortfolioCatalogRecord,
    canonical_hash,
)
from .repository import CatalogStore

T = TypeVar("T")

_INGEST = "ingest_portfolio_catalog_snapshot"
# Commands on one revision. Their receipts are stored as "<operation>:<record id>".
_RECORD_COMMANDS = [
    "review_portfolio_catalog", "confirm_resume_risk", "resume_portfolio_catalog",
    "revise_portfolio_catalog_description", "check_portfolio_catalog_sync",
]
# Pantheon entity in the normalized snapshot -> column of catalog.portfolio_snapshot.
_ENTITIES = {
    "legal_entity": "legal_entity_snapshot", "pool": "pool_snapshot", "agent": "agent_snapshot",
    "portfolio": "portfolio_snapshot", "risk_snapshot": "risk_snapshot",
    "performance_snapshot": "performance_snapshot", "client_description": "client_description",
}
_TABLES = [
    "catalog.portfolio_snapshot", "catalog.portfolio_listing_review", "catalog.command_response",
    "core.outbox", "core.audit_event", "core.idempotency_record",
]


def _unavailable(code: str = "catalog_persistence_unavailable") -> DependencyUnavailableError:
    return DependencyUnavailableError("catalogue storage is temporarily unavailable", code=code)


def _not_storable() -> ConflictError:
    return ConflictError("catalogue state cannot be stored without loss", code="catalog_state_not_storable")


def _require(ok: Any) -> None:
    if not ok:
        raise _unavailable()


def _snapshot_text(snapshot: dict[str, Any]) -> str:
    """The exact text ``domain.canonical_hash`` digests; the database re-checks the digest."""
    return json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _outbox_scope(aggregate_id: str, sequence_no: int) -> str:
    """Prefix that keeps core.outbox's per-producer key unique.

    The service reuses the caller's Idempotency-Key, which is only unique per
    actor and operation, while core.outbox requires it to be unique across all
    of M05. The prefix is removed again on load.
    """
    return f"catalog:{sha256(f'{aggregate_id}:{sequence_no}'.encode()).hexdigest()[:20]}:"


def _uuid_text(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError:
        return value  # the uuid column refuses it


def _comparable(store: CatalogStore) -> dict[str, Any]:
    """Everything this module can read back. Audit is INSERT-only for M05, and
    outbox delivery status belongs to the publisher, not to this repository."""
    values = {name: value for name, value in vars(store).items() if name != "audit_events"}
    # A caller may spell its X-Correlation-Id in upper case; the column does not keep that.
    values["outbox"] = {
        key: {**event.envelope(), "correlation_id": _uuid_text(event.correlation_id)}
        for key, event in store.outbox.items()
    }
    return values


class PostgresCatalogRepository:
    """No shared connection, process cache, or in-memory fallback."""

    is_fake = False

    def __init__(self, dsn: str, tenant_id: str, *, receipt_retention: timedelta) -> None:
        if not isinstance(receipt_retention, timedelta) or receipt_retention <= timedelta():
            raise RuntimeError("UC-02 requires a positive receipt retention interval")
        if not isinstance(dsn, str) or not dsn.strip():
            raise RuntimeError("UC-02 PostgreSQL repository requires a DSN")
        try:
            self.tenant_id = str(UUID(str(tenant_id)))
        except (TypeError, ValueError):
            raise RuntimeError("UC-02 PostgreSQL repository requires a tenant UUID") from None
        self._receipt_retention = receipt_retention
        self._dsn = dsn
        # Committed store of the command open on this thread, if any.
        self._open = local()
        try:
            with self._connection(write=False) as db:
                # Columns added by the proposal, not only the M05/002 tables.
                db.execute(
                    "SELECT received_no, source_snapshot_text, display_rights, description_revision "
                    "FROM catalog.portfolio_snapshot LIMIT 0")
                db.execute("SELECT review_no, details FROM catalog.portfolio_listing_review LIMIT 0")
        except DomainError:
            raise RuntimeError("UC-02 PostgreSQL role, schema or connection unavailable") from None

    # ---- transaction -----------------------------------------------------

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
                    "SELECT rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole AS privileged "
                    "FROM pg_roles WHERE rolname IN (session_user, 'longhao_m05')"
                ).fetchall()
                _require(len(roles) == 2 and not any(role["privileged"] for role in roles))
                db.execute("SET LOCAL ROLE longhao_m05")
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant_id,))
                self._check_schema(db)
                _require(db.execute("SELECT 1 FROM core.tenant WHERE id=%s", (self.tenant_id,)).fetchone())
                yield db
        # Driver diagnostics can contain DSNs, SQL arguments and row values.
        except (psycopg.IntegrityError, psycopg.DataError):
            # A guard or constraint refused this content; retrying cannot help.
            raise ConflictError("catalogue storage rejected the change", code="catalog_persistence_rejected") from None
        except psycopg.Error:
            raise _unavailable() from None

    @staticmethod
    def _check_schema(db) -> None:
        row = db.execute(
            "SELECT count(*) AS n FROM pg_class WHERE oid = ANY(%s::regclass[]) "
            "AND relrowsecurity AND relforcerowsecurity AND row_security_active(oid) "
            "AND has_table_privilege(oid, 'INSERT') "
            # core.audit_event is insert-only for a business module by platform
            # design (database/migrations/0004_database_roles.sql).
            "AND (oid = 'core.audit_event'::regclass OR has_table_privilege(oid, 'SELECT')) "
            "AND NOT pg_has_role(session_user, relowner, 'MEMBER')",
            (_TABLES,),
        ).fetchone()
        _require(row["n"] == len(_TABLES))
        row = db.execute(
            "SELECT bool_and(has_column_privilege('catalog.portfolio_snapshot', name, 'UPDATE')) AS ok "
            "FROM unnest(ARRAY['listing_state', 'version', 'updated_at']) AS c(name)"
        ).fetchone()
        _require(row["ok"])

    def atomic(self, callback: Callable[[CatalogStore], T]) -> T:
        if getattr(self._open, "committed", None) is not None:
            return self._record_denial(callback)
        with self._connection(write=True) as db:
            # Serialize every writer for this tenant, including the ones that
            # depend on a key or source version not existing yet. READ
            # COMMITTED takes a fresh snapshot after the lock wait, so the load
            # below always sees the writer that committed first.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('catalog:' || %s, 0))", (self.tenant_id,))
            committed = self._load(db)
            store = deepcopy(committed)
            self._open.committed = committed
            try:
                result = callback(store)
            finally:
                self._open.committed = None
            self._write(db, committed, store)
        return result

    def _record_denial(self, callback: Callable[[CatalogStore], T]) -> T:
        """``PortfolioCatalogService._deny`` reached from inside a command.

        The denial is audited first and then raised, so the enclosing command
        rolls back. Its audit row therefore needs a transaction of its own.
        The enclosing call already holds the tenant lock on this thread; asking
        for it again from a second connection would only wait for ourselves.
        """
        committed = self._open.committed
        store = deepcopy(committed)
        result = callback(store)
        if store.outbox != committed.outbox or _comparable(store) != _comparable(committed):
            raise RuntimeError("only a denial audit may commit inside an open catalogue command")
        with self._connection(write=True) as db:
            self._write_audit(db, committed, store)
        return result

    def read(self, callback: Callable[[CatalogStore], T]) -> T:
        with self._connection(write=False) as db:
            return callback(self._load(db))

    def snapshot(self) -> CatalogStore:
        return self.read(lambda store: store)

    # ---- load ------------------------------------------------------------

    def _rows(self, db, query: str, *args: Any) -> Iterator[dict[str, Any]]:
        # The domain keeps every identifier as a plain string.
        for row in db.execute(query, (self.tenant_id, *args)):
            yield {name: str(value) if isinstance(value, UUID) else value for name, value in row.items()}

    def _load(self, db) -> CatalogStore:
        store, tenant = CatalogStore(), self.tenant_id
        for row in self._rows(
            db,
            "SELECT id, external_event_id, external_portfolio_id, snapshot_version, received_at, source_snapshot_text, "
            "source_snapshot_sha256, integrity_codes, listing_state, version, created_at, updated_at, description_revision "
            "FROM catalog.portfolio_snapshot WHERE tenant_id=%s ORDER BY received_no",
        ):
            # Never rebuilt from the timestamptz column, which has lost the
            # source offset the digest covers.
            snapshot = json.loads(row["source_snapshot_text"])
            snapshot["source_occurred_at"] = datetime.fromisoformat(snapshot["source_occurred_at"])
            store.records[tenant, row["id"]] = PortfolioCatalogRecord(
                id=row["id"], tenant_id=tenant, external_event_id=row["external_event_id"],
                external_portfolio_id=row["external_portfolio_id"], snapshot_version=row["snapshot_version"],
                source_occurred_at=snapshot["source_occurred_at"], received_at=row["received_at"], snapshot=snapshot,
                source_snapshot_sha256=row["source_snapshot_sha256"], integrity_codes=tuple(row["integrity_codes"]),
                state=row["listing_state"], version=row["version"], created_at=row["created_at"],
                updated_at=row["updated_at"], description_revision=row["description_revision"],
            )
            if row["description_revision"] == 1:
                # A staff text revision reuses the source event but is not another receipt of it.
                store.external_event_ids[tenant, row["external_event_id"]] = row["id"]
                store.external_event_hashes[tenant, row["external_event_id"]] = row["source_snapshot_sha256"]
            store.lineage.setdefault((tenant, row["external_portfolio_id"]), []).append(row["id"])
        for row in self._rows(
            db,
            "SELECT portfolio_snapshot_id, id, actor_id, role_code AS role, action, reason_code, evidence_ref, "
            "decided_at, note, details FROM catalog.portfolio_listing_review WHERE tenant_id=%s "
            "ORDER BY portfolio_snapshot_id, review_no",
        ):
            store.records[tenant, row.pop("portfolio_snapshot_id")].reviews.append(CatalogReview(**row))
        for row in self._rows(
            db,
            "SELECT r.actor_id, r.operation, r.idempotency_key, r.request_sha256, r.response_status, c.response, c.etag "
            "FROM core.idempotency_record r LEFT JOIN catalog.command_response c "
            "ON (c.tenant_id, c.receipt_id) = (r.tenant_id, r.id) "
            "WHERE r.tenant_id=%s AND (r.operation = %s OR split_part(r.operation, ':', 1) = ANY(%s)) ORDER BY r.created_at, r.id",
            _INGEST, _RECORD_COMMANDS,
        ):
            _require(row["response"] is not None and row["response_status"] is not None)
            store.idempotency[tenant, row["actor_id"], row["operation"], row["idempotency_key"]] = (
                CatalogIdempotencyReceipt(row["request_sha256"], row["response"], row["response_status"], row["etag"])
            )
        # core.audit_event is insert-only for this module (see _check_schema);
        # `store.audit_events` therefore starts empty on every load and only
        # carries this transaction's own new rows to `_write_audit`.
        for row in self._rows(
            db,
            "SELECT event_id, tenant_id, event_type, aggregate_id, aggregate_version, sequence_no, payload, "
            "idempotency_key, correlation_id, occurred_at, emitted_at, status, payload_sha256 FROM core.outbox "
            "WHERE tenant_id=%s AND producer='M05' AND aggregate_type='portfolio_catalog' ORDER BY created_at, id",
        ):
            digest, scope = row.pop("payload_sha256"), _outbox_scope(row["aggregate_id"], row["sequence_no"])
            _require(row["idempotency_key"].startswith(scope) and canonical_hash(row["payload"]) == digest)
            row["idempotency_key"] = row["idempotency_key"].removeprefix(scope)
            store.outbox[tenant, row["event_id"]] = CatalogOutboxEvent(**row)
        return store

    # ---- write -----------------------------------------------------------

    def _insert(self, db, table: str, **columns: Any) -> None:
        columns = {"tenant_id": self.tenant_id, **columns}
        db.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(*table.split(".")), sql.SQL(", ").join(map(sql.Identifier, columns)),
            sql.SQL(", ").join([sql.Placeholder()] * len(columns)),
        ), list(columns.values()))

    def _write(self, db, before: CatalogStore, store: CatalogStore) -> None:
        self._check_tenant(store)
        expected = _comparable(store)
        changed = expected != _comparable(before)
        if changed:
            self._check_actors(db, {key[1] for key in store.idempotency.keys() - before.idempotency.keys()})
            self._write_records(db, before, store)
            self._write_outbox(db, before, store)
            self._write_receipts(db, before, store)
        self._write_audit(db, before, store)
        if any(store.outbox.get(key) != event for key, event in before.outbox.items()):
            raise _not_storable()
        # Only listing state and appended rows are written above. Any other
        # difference (an edited source fact or review, a deleted row, a value
        # the column rounds) shows up here and rolls the command back.
        if changed and _comparable(self._load(db)) != expected:
            raise _not_storable()

    def _check_tenant(self, store: CatalogStore) -> None:
        owners = {event.tenant_id for event in store.audit_events}
        for name, value in vars(store).items():
            if name != "audit_events":
                owners.update(key[0] for key in value)
        if owners - {self.tenant_id}:
            raise ForbiddenError("catalogue storage is bound to another tenant", code="tenant_mismatch")

    def _registered(self, db, actors: set[str]) -> set[str]:
        return {str(row["id"]) for row in db.execute(
            "SELECT id FROM core.actor WHERE tenant_id=%s AND id = ANY(%s::uuid[])", (self.tenant_id, list(actors)),
        )}

    def _check_actors(self, db, actors: set[str]) -> None:
        # The signed adapter identity is derived from its key ID and is not
        # created by this module. Refuse the command until the host registers
        # it; the same key can then be retried.
        if self._registered(db, actors) != actors:
            raise _unavailable("catalog_actor_unregistered")

    def _write_records(self, db, before: CatalogStore, store: CatalogStore) -> None:
        for key, record in store.records.items():
            old = before.records.get(key)
            if old == record:
                continue
            if old is None:
                self._insert(
                    db, "catalog.portfolio_snapshot", id=record.id, external_event_id=record.external_event_id,
                    external_portfolio_id=record.external_portfolio_id, snapshot_version=record.snapshot_version,
                    source_occurred_at=record.source_occurred_at, received_at=record.received_at,
                    **{column: Jsonb(record.snapshot[name]) for name, column in _ENTITIES.items()},
                    source_snapshot_text=_snapshot_text(record.snapshot),
                    source_snapshot_sha256=record.source_snapshot_sha256,
                    display_rights=Jsonb(record.snapshot["display_rights"]) if "display_rights" in record.snapshot else None,
                    description_revision=record.description_revision,
                    integrity_codes=Jsonb(list(record.integrity_codes)), listing_state=record.state,
                    version=record.version, created_at=record.created_at, updated_at=record.updated_at,
                )
            else:
                result = db.execute(
                    "UPDATE catalog.portfolio_snapshot SET listing_state=%s, version=%s, updated_at=%s "
                    "WHERE tenant_id=%s AND id=%s AND version=%s",
                    (record.state, record.version, record.updated_at, self.tenant_id, record.id, old.version),
                )
                _require(result.rowcount == 1)
            known = len(old.reviews) if old else 0
            for review_no, review in enumerate(record.reviews[known:], known + 1):
                self._insert(
                    db, "catalog.portfolio_listing_review", portfolio_snapshot_id=record.id, review_no=review_no,
                    id=review.id, actor_id=review.actor_id, role_code=review.role, action=review.action,
                    reason_code=review.reason_code, evidence_ref=review.evidence_ref, note=review.note,
                    details=None if review.details is None else Jsonb(review.details),
                    decided_at=review.decided_at,
                )

    def _write_outbox(self, db, before: CatalogStore, store: CatalogStore) -> None:
        for key, event in store.outbox.items():
            if key in before.outbox:
                continue
            envelope = event.envelope()
            scope = _outbox_scope(event.aggregate_id, event.sequence_no)
            self._insert(db, "core.outbox", **{
                **envelope, "payload": Jsonb(event.payload), "status": event.status,
                "idempotency_key": scope + event.idempotency_key,
            })

    def _write_receipts(self, db, before: CatalogStore, store: CatalogStore) -> None:
        for key, receipt in store.idempotency.items():
            if key in before.idempotency:
                continue
            _, actor, operation, idempotency_key = key
            record_id = receipt.response["id"]
            row = db.execute(
                "INSERT INTO core.idempotency_record (tenant_id, actor_id, operation, idempotency_key, request_sha256, "
                "redacted_response, response_status, completed_at, expires_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, clock_timestamp(), clock_timestamp() + %s) RETURNING id",
                (self.tenant_id, actor, operation, idempotency_key, receipt.payload_sha256,
                 Jsonb({"portfolio_catalog_id": record_id, "version": receipt.response["version"]}), receipt.status,
                 self._receipt_retention),
            ).fetchone()
            self._insert(
                db, "catalog.command_response", receipt_id=row["id"], portfolio_snapshot_id=record_id,
                etag=receipt.etag, response=Json(receipt.response),
            )

    def _write_audit(self, db, before: CatalogStore, store: CatalogStore) -> None:
        self._check_tenant(store)
        if not store.audit_events:
            return
        correlations = {
            event.aggregate_id: event.correlation_id for key, event in store.outbox.items() if key not in before.outbox
        }
        registered = self._registered(db, {event.actor_id for event in store.audit_events})
        for event in store.audit_events:
            known_actor, correlation_id = event.actor_id in registered, correlations.get(event.aggregate_id)
            self._insert(
                db, "core.audit_event", id=event.id, action=event.action, resource_type="portfolio_catalog",
                # A refused principal may have no core.actor row (a member, an
                # unregistered adapter). The refusal must still be kept, so the
                # link stays empty and the verified claim goes in the detail.
                actor_id=event.actor_id if known_actor else None,
                # CatalogAuditEvent names no resource or correlation for a
                # denial; both columns are mandatory, so point at the row itself
                # and say so instead of passing it off as a request reference.
                resource_id=event.aggregate_id or event.id, correlation_id=correlation_id or event.id,
                outcome="denied" if event.result == "denied" else "success", classification="internal",
                occurred_at=event.recorded_at, event_hash=canonical_hash(asdict(event)),
                redacted_changes=Jsonb({
                    "aggregate_id": event.aggregate_id, "result": event.result, "reason_code": event.reason_code,
                    "correlation_recorded": correlation_id is not None,
                    **({} if known_actor else {"unregistered_actor_id": event.actor_id}),
                }),
            )
