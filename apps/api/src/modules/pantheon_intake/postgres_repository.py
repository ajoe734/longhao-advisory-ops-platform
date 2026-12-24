"""PostgreSQL unit of work for M05 Pantheon candidate intake.

Implements the ``atomic``/``read``/``snapshot`` contract of
``InMemoryRepository`` in ``.repository``, so the service, consumer, workers
and HTTP router need no change to use it. Bound to one tenant at construction
time. Every call opens, role-checks and closes its own connection. There is
no shared connection, process cache or in-memory fallback.

Each row is read back with ``RETURNING`` and compared with the record the
callback produced. A value or field the schema cannot hold therefore rolls
the transaction back instead of being lost.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, TypeVar
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .adapter import SafetyReceipt
from .automation import AutomationRun, TriageSuggestion
from .domain import (
    AuditEvent,
    CandidateEvidence,
    ConflictError,
    DependencyUnavailableError,
    DomainError,
    ForbiddenError,
    IdempotencyReceipt,
    InboxReceipt,
    Job,
    NotFoundError,
    OutboxEvent,
    PreconditionRequiredError,
    ResearchCandidate,
    StaleVersionError,
    UnauthorizedError,
    ValidationError,
    canonical_hash,
    external_ref_key,
    utc_now,
)
from .repository import StoreState

T = TypeVar("T")

_OPERATIONS = ("ingest_research_candidate", "validate_research_candidate", "reject_research_candidate")
_ERRORS = {
    cls.__name__: cls
    for cls in (
        DomainError, ValidationError, UnauthorizedError, ForbiddenError, NotFoundError, ConflictError,
        StaleVersionError, PreconditionRequiredError, DependencyUnavailableError,
    )
}
_ERROR_FIELDS = {"detail", "code", "current_version", "field_name"}


class PantheonPersistenceUnavailable(DependencyUnavailableError):
    """Raised instead of leaking driver diagnostics (DSNs, SQL, row values)."""

    code = "persistence_unavailable"

    def __init__(self, detail: str = "研究候選資料暫時無法存取，請稍後重試。") -> None:
        super().__init__(detail)


class PantheonStateNotStorable(ValidationError):
    """The callback produced state the M05 schema cannot hold exactly."""

    code = "persistence_state_not_storable"

    def __init__(self, detail: str = "研究候選資料含有無法完整保存的內容，未儲存任何變更。") -> None:
        super().__init__(detail)


def _require(ok: Any) -> None:
    if not ok:
        raise PantheonPersistenceUnavailable()


def _storable(ok: Any) -> None:
    if not ok:
        raise PantheonStateNotStorable()


@dataclass(frozen=True)
class _Table:
    """How one StoreState record maps to one table. Unlisted fields use the
    column of the same name, so a new dataclass field without a column fails
    the constructor's schema probe."""

    name: str
    record: type
    key: tuple[str, ...] = ("tenant_id", "id")
    order: tuple[str, ...] = ("created_at", "id")
    renamed: Mapping[str, str] = field(default_factory=dict)
    # One jsonb column holding several fields under their own names.
    packed: Mapping[str, str] = field(default_factory=dict)
    jsonb: frozenset[str] = frozenset()
    mutable: frozenset[str] = frozenset()
    # Field -> request field reported when the referenced core.object_asset is missing.
    assets: Mapping[str, str] = field(default_factory=dict)
    # Fixed filters separating M05 candidate rows in shared core tables.
    only: Mapping[str, str] = field(default_factory=dict)
    dump: Mapping[str, Callable[[Any], Any]] = field(default_factory=dict)
    load: Mapping[str, Callable[[Any], Any]] = field(default_factory=dict)

    @property
    def identifier(self) -> sql.Identifier:
        return sql.Identifier(*self.name.split("."))

    @property
    def projection(self) -> sql.Composable:
        direct = [
            sql.SQL("{} AS {}").format(sql.Identifier(self.renamed.get(f.name, f.name)), sql.Identifier(f.name))
            for f in fields(self.record) if f.name not in self.packed
        ]
        return sql.SQL(", ").join([*direct, *map(sql.Identifier, sorted(set(self.packed.values())))])

    def encode(self, record: Any, names: set[str]) -> dict[str, Any]:
        columns: dict[str, Any] = {}
        for name in names:
            value = getattr(record, name)
            if name in self.dump and value is not None:
                value = self.dump[name](value)
            if name in self.packed:
                columns.setdefault(self.packed[name], {})[name] = value
            else:
                columns[self.renamed.get(name, name)] = Jsonb(value) if name in self.jsonb and value is not None else value
        return {name: Jsonb(value) if name in self.packed.values() else value for name, value in columns.items()}

    def decode(self, row: dict[str, Any]) -> Any:
        values = {}
        try:
            for f in fields(self.record):
                value = row[self.packed[f.name]][f.name] if f.name in self.packed else _plain(row[f.name])
                # Rows written before the M05 proposals lack required facts.
                _require(value is not None or "None" in str(f.type))
                values[f.name] = self.load[f.name](value) if f.name in self.load and value is not None else value
        except (KeyError, TypeError, ValueError):
            raise PantheonPersistenceUnavailable() from None
        return self.record(**values)


def _plain(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    return value


_CANDIDATE = _Table(
    "research.candidate", ResearchCandidate,
    # guard_row overwrites updated_at with the database clock on every UPDATE.
    renamed={"updated_at": "state_updated_at"},
    # The baseline artifact_ref is text; lineage already holds source version references.
    packed={"artifact_ref": "lineage", "raw_evidence_refs": "lineage"},
    jsonb=frozenset({
        "ticket_ref", "plan_ref", "validation_failure_codes", "conflicting_receipts", "rejection_evidence_asset_ids",
    }),
    mutable=frozenset({
        "status", "version", "updated_at", "review_case_id", "validation_failure_codes", "superseded_by_candidate_id",
        "last_active_state", "customer_distribution_allowed", "validated_snapshot_asset_id", "conflicting_receipts",
        "rejection_reason_code", "rejection_note", "rejection_evidence_asset_ids",
    }),
    assets={
        "snapshot_asset_id": "provenance_snapshot_asset_id",
        "validated_snapshot_asset_id": "source_snapshot_asset_id",
    },
    dump={"raw_evidence_refs": list}, load={"raw_evidence_refs": tuple},
)
_EVIDENCE = _Table(
    "research.candidate_evidence", CandidateEvidence, assets={"snapshot_asset_id": "snapshot_asset_id"},
)
_OUTBOX = _Table(
    "core.outbox", OutboxEvent, key=("tenant_id", "event_id"), order=("emitted_at", "aggregate_id", "sequence_no"),
    renamed={"next_attempt_at": "available_at"}, jsonb=frozenset({"payload"}),
    mutable=frozenset({"status", "attempt_count", "lease_owner", "lease_until", "next_attempt_at", "last_error_code"}),
    only={"producer": "M05", "aggregate_type": "research_candidate"},
)
_INBOX = _Table(
    "core.inbox", InboxReceipt, key=("tenant_id", "consumer", "producer", "event_id"), order=("received_at", "event_id"),
    mutable=frozenset({"status", "result_code", "applied_at"}),
    only={"consumer": "M05", "aggregate_type": "research_candidate"},
)
_JOB = _Table(
    "research.intake_job", Job, jsonb=frozenset({"payload"}),
    mutable=frozenset({
        "status", "attempt_count", "lease_owner", "lease_until", "next_attempt_at", "last_error_code", "redrive_reason",
        "updated_at",
    }),
)
_AUTOMATION = _Table(
    "research.candidate_automation_run", AutomationRun, jsonb=frozenset({"source_refs", "suggestions"}),
    dump={"source_refs": list, "suggestions": lambda rows: [asdict(row) for row in rows]},
    load={"source_refs": tuple, "suggestions": lambda rows: tuple(TriageSuggestion(**row) for row in rows)},
)
_SAFETY = _Table("research.intake_safety_receipt", SafetyReceipt, order=("recorded_at", "id"))

# StoreState dictionaries stored one record per row, in foreign-key order.
_RECORDS = {
    "candidates": _CANDIDATE, "evidence": _EVIDENCE, "outbox": _OUTBOX, "inbox": _INBOX, "jobs": _JOB,
    "automation_runs": _AUTOMATION, "safety_receipts": _SAFETY,
}
_STATE_FIELDS = {
    *_RECORDS, "candidates_by_event", "candidate_event_fingerprints", "candidate_lineage_head", "audit_events",
    "idempotency",
}
_UPDATABLE = [table.name for table in _RECORDS.values() if table.mutable]
_READABLE = [
    *(table.name for table in _RECORDS.values()), "research.candidate_source_event", "research.candidate_command_response",
    "core.idempotency_record",
]


def _dump_error(error: DomainError | None) -> dict[str, Any] | None:
    if error is None:
        return None
    _storable(_ERRORS.get(type(error).__name__) is type(error) and vars(error).keys() == _ERROR_FIELDS)
    return {"type": type(error).__name__, **vars(error)}


def _receipt_values(receipt: IdempotencyReceipt) -> dict[str, Any]:
    # Exceptions compare by identity, so compare receipts through this form.
    return {**vars(receipt), "error": _dump_error(receipt.error)}


def _receipt_from_row(row: dict[str, Any]) -> IdempotencyReceipt:
    error = row["error"]
    if error is not None:
        _require(error.keys() == {"type", *_ERROR_FIELDS} and error["type"] in _ERRORS)
        error = _ERRORS[error["type"]](**{name: error[name] for name in _ERROR_FIELDS})
    return IdempotencyReceipt(
        tenant_id=str(row["tenant_id"]), actor_id=str(row["actor_id"]), operation=row["operation"],
        key=row["idempotency_key"], request_sha256=row["request_sha256"], response_status=row["response_status"],
        response_value=row["response"], error=error, completed_at=_plain(row["completed_at"]),
        response_aggregate_version=row["aggregate_version"],
    )


def _lineage_heads(candidates: Mapping[Any, ResearchCandidate]) -> dict[tuple[str, str, str], str]:
    heads: dict[tuple[str, str, str], str] = {}
    for candidate in candidates.values():
        if candidate.status != "superseded":
            key = (candidate.tenant_id, candidate.producer, candidate.external_candidate_id)
            _storable(key not in heads)
            heads[key] = candidate.id
    return heads


class PostgresPantheonRepository:
    """No shared connection, process cache or in-memory fallback."""

    is_fake = False

    def __init__(self, dsn: str, tenant_id: str, *, receipt_retention: timedelta) -> None:
        if {f.name for f in fields(StoreState)} != _STATE_FIELDS:
            raise RuntimeError("M05 PostgreSQL repository does not map every StoreState field")
        if not isinstance(receipt_retention, timedelta) or receipt_retention <= timedelta():
            raise RuntimeError("M05 requires a positive receipt retention interval")
        if not isinstance(dsn, str) or not dsn.strip():
            raise RuntimeError("M05 PostgreSQL repository requires a DSN")
        try:
            tenant = str(UUID(str(tenant_id)))
        except (TypeError, ValueError):
            raise RuntimeError("M05 PostgreSQL repository requires a tenant UUID") from None
        self._receipt_retention = receipt_retention
        self._dsn = dsn
        self.tenant_id = tenant
        try:
            with self._connection(write=False) as db:
                for table in _RECORDS.values():
                    db.execute(sql.SQL("SELECT {} FROM {} LIMIT 0").format(table.projection, table.identifier))
                self._source_events(db, StoreState(), limit=0)
                self._receipts(db, limit=0)
        except DomainError:
            raise RuntimeError("M05 PostgreSQL role, schema or connection unavailable") from None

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
        except (psycopg.DataError, UnicodeEncodeError):
            # NUL characters, out-of-range integers and similar input values.
            raise PantheonStateNotStorable() from None
        except (psycopg.Error, OSError):
            # Driver diagnostics can contain DSNs, SQL arguments and row values.
            raise PantheonPersistenceUnavailable() from None

    @staticmethod
    def _check_schema(db) -> None:
        # core.audit_event is insert-only for a business module (0004_database_roles.sql).
        tables = [*_READABLE, "core.audit_event"]
        row = db.execute(
            "SELECT count(*) AS n FROM pg_class c WHERE oid = ANY(%s::regclass[]) "
            "AND relrowsecurity AND relforcerowsecurity AND row_security_active(oid) "
            "AND has_table_privilege(oid, 'INSERT') "
            "AND (oid = 'core.audit_event'::regclass OR has_table_privilege(oid, 'SELECT')) "
            "AND (oid <> ALL(%s::regclass[]) OR has_table_privilege(oid, 'UPDATE')) "
            "AND NOT pg_has_role(session_user, relowner, 'MEMBER')",
            (tables, _UPDATABLE),
        ).fetchone()
        _require(row is not None and row["n"] == len(tables))
        owner = db.execute(
            "SELECT pg_has_role(session_user, datdba, 'MEMBER') AS member "
            "FROM pg_database WHERE datname = current_database()"
        ).fetchone()
        _require(owner is not None and not owner["member"])

    def atomic(self, callback: Callable[[StoreState], T]) -> T:
        with self._connection(write=True) as db:
            # Serialize every writer for this tenant, including the first
            # ingest of an unknown event. READ COMMITTED takes a fresh
            # snapshot after the lock wait.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('pantheon_intake:' || %s, 0))", (self.tenant_id,))
            state = self._load(db)
            baseline = deepcopy(state)
            result = callback(state)
            self._write(db, baseline, state)
        return deepcopy(result)

    def read(self, callback: Callable[[StoreState], T]) -> T:
        with self._connection(write=False) as db:
            return deepcopy(callback(self._load(db)))

    def snapshot(self) -> StoreState:
        return self.read(lambda state: state)

    # ---- load -------------------------------------------------------------

    def _load(self, db) -> StoreState:
        state = StoreState()
        for name, table in _RECORDS.items():
            only = {"tenant_id": self.tenant_id, **table.only}
            extra = sql.SQL(", payload_sha256 AS stored_sha256") if table is _OUTBOX else sql.SQL("")
            target = getattr(state, name)
            for row in db.execute(
                sql.SQL("SELECT {}{} FROM {} WHERE {} ORDER BY {}").format(
                    table.projection, extra, table.identifier,
                    sql.SQL(" AND ").join(sql.SQL("{} = %s").format(sql.Identifier(column)) for column in only),
                    # Qualify: projection aliases must not shadow the real columns.
                    sql.SQL(", ").join(sql.Identifier(*table.name.split("."), column) for column in table.order),
                ),
                tuple(only.values()),
            ):
                record = table.decode(row)
                if table is _OUTBOX:
                    _require(row["stored_sha256"] == record.payload_sha256)
                target[tuple(getattr(record, part) for part in table.key)] = record
        self._source_events(db, state)
        for receipt in self._receipts(db):
            state.idempotency[(receipt.tenant_id, receipt.actor_id, receipt.operation, receipt.key)] = receipt
        # audit_events starts empty: M05 may insert audit rows but not read
        # them. The list only carries this transaction's new entries.
        state.candidate_lineage_head = _lineage_heads(state.candidates)
        return state

    def _source_events(self, db, state: StoreState, *, limit: int | None = None) -> None:
        for row in db.execute(
            "SELECT producer, external_event_id, candidate_id, payload_fingerprint "
            "FROM research.candidate_source_event WHERE tenant_id=%s ORDER BY recorded_at, external_event_id LIMIT %s",
            (self.tenant_id, limit),
        ):
            key = (self.tenant_id, row["producer"], str(row["external_event_id"]))
            state.candidates_by_event[key] = str(row["candidate_id"])
            state.candidate_event_fingerprints[key] = row["payload_fingerprint"]

    def _receipts(self, db, *, limit: int | None = None) -> list[IdempotencyReceipt]:
        rows = db.execute(
            "SELECT r.tenant_id, r.actor_id, r.operation, r.idempotency_key, r.request_sha256, r.response_status, "
            "r.completed_at, p.receipt_id, p.response, p.error, p.aggregate_version "
            "FROM core.idempotency_record r LEFT JOIN research.candidate_command_response p "
            "ON (p.tenant_id, p.receipt_id, p.actor_id, p.request_sha256) = "
            "(r.tenant_id, r.id, r.actor_id, r.request_sha256) "
            "WHERE r.tenant_id=%s AND r.operation = ANY(%s) ORDER BY r.completed_at, r.id LIMIT %s",
            (self.tenant_id, list(_OPERATIONS), limit),
        ).fetchall()
        # Without its private response a receipt cannot be replayed.
        _require(all(row["receipt_id"] is not None for row in rows))
        return [_receipt_from_row(row) for row in rows]

    # ---- write ------------------------------------------------------------

    def _write(self, db, baseline: StoreState, state: StoreState) -> None:
        _storable(vars(state).keys() == _STATE_FIELDS)
        # A superseded head and its replacement reference each other, and the
        # lineage index requires the head to be updated first.
        db.execute("SET CONSTRAINTS ALL DEFERRED")
        for name, table in _RECORDS.items():
            self._sync(db, table, getattr(baseline, name), getattr(state, name), state)
        _storable(state.candidate_lineage_head == _lineage_heads(state.candidates))
        self._write_source_events(db, baseline, state)
        self._write_receipts(db, baseline, state)
        for audit in state.audit_events:
            self._write_audit(db, audit)

    def _own(self, tenant_id: str) -> None:
        if tenant_id != self.tenant_id:
            raise ForbiddenError("repository is bound to another tenant", code="tenant_mismatch")

    def _sync(self, db, table: _Table, baseline: dict, current: dict, state: StoreState) -> None:
        names = {f.name for f in fields(table.record)}
        added = []
        _storable(baseline.keys() <= current.keys())
        for key, record in current.items():
            _storable(type(record) is table.record and vars(record).keys() == names)
            self._own(record.tenant_id)
            _storable(key == tuple(getattr(record, part) for part in table.key))
            old = baseline.get(key)
            if old is None:
                added.append(record)
            elif record != old:
                changed = {name for name in names if getattr(record, name) != getattr(old, name)}
                _storable(changed <= table.mutable)
                self._check_assets(db, table, record, changed)
                values = table.encode(record, changed)
                where = {table.renamed.get(part, part): getattr(old, part) for part in table.key}
                if "version" in table.mutable:
                    where["version"] = old.version
                row = db.execute(
                    sql.SQL("UPDATE {} SET {} WHERE {} RETURNING {}").format(
                        table.identifier,
                        sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(column)) for column in values),
                        sql.SQL(" AND ").join(sql.SQL("{} = %s").format(sql.Identifier(column)) for column in where),
                        table.projection,
                    ),
                    (*values.values(), *where.values()),
                ).fetchone()
                _require(row)
                _storable(table.decode(row) == record)
        for record in added:
            self._check_assets(db, table, record, names)
            values = {**table.encode(record, names), **self._derived(db, table, record, state)}
            row = db.execute(
                sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING {}").format(
                    table.identifier, sql.SQL(", ").join(map(sql.Identifier, values)),
                    sql.SQL(", ").join(sql.Placeholder() * len(values)), table.projection,
                ),
                tuple(values.values()),
            ).fetchone()
            _storable(table.decode(row) == record)

    @staticmethod
    def _derived(db, table: _Table, record: Any, state: StoreState) -> dict[str, Any]:
        """Values for required columns that have no field on the record."""
        if table is _CANDIDATE:
            return {"artifact_ref": external_ref_key(record.artifact_ref)}
        if table is _OUTBOX:
            envelope = record.envelope()
            _storable(all(envelope[column] == value for column, value in table.only.items()))
            # core.outbox keys are unique per producer, while a receipt key is
            # scoped to one actor and operation.
            if db.execute(
                "SELECT 1 FROM core.outbox WHERE tenant_id=%s AND producer=%s AND idempotency_key=%s",
                (record.tenant_id, envelope["producer"], record.idempotency_key),
            ).fetchone():
                raise ConflictError("Idempotency-Key was already used by another command", code="idempotency_conflict")
            return {name: envelope[name] for name in ("producer", "schema_version", "payload_sha256")}
        if table is _INBOX:
            # InboxReceipt omits three envelope facts. M05 only consumes its
            # own events, so take them from the matching outbox record.
            event = state.outbox.get((record.tenant_id, record.event_id))
            _storable(event is not None)
            envelope = event.envelope()
            _storable(record.consumer == "M05" and all(envelope[name] == getattr(record, name) for name in (
                "producer", "event_type", "payload_sha256", "aggregate_id", "sequence_no",
            )))
            return {
                **{name: envelope[name] for name in ("schema_version", "aggregate_type", "aggregate_version")},
                "received_at": utc_now(),
            }
        return {}

    @staticmethod
    def _check_assets(db, table: _Table, record: Any, names: set[str]) -> None:
        for name, request_field in table.assets.items():
            value = getattr(record, name)
            if name in names and value is not None and not db.execute(
                "SELECT 1 FROM core.object_asset WHERE tenant_id=%s AND id=%s", (record.tenant_id, value),
            ).fetchone():
                raise ValidationError(
                    "snapshot asset is not registered for this tenant", code="snapshot_asset_not_found",
                    field_name=request_field,
                )

    def _write_source_events(self, db, baseline: StoreState, state: StoreState) -> None:
        events, fingerprints = state.candidates_by_event, state.candidate_event_fingerprints
        _storable(events.keys() == fingerprints.keys())
        _storable(baseline.candidates_by_event.items() <= events.items())
        _storable(baseline.candidate_event_fingerprints.items() <= fingerprints.items())
        for key in events.keys() - baseline.candidates_by_event.keys():
            tenant, producer, event_id = key
            self._own(tenant)
            row = db.execute(
                "INSERT INTO research.candidate_source_event "
                "(tenant_id, producer, external_event_id, candidate_id, payload_fingerprint) VALUES (%s, %s, %s, %s, %s) "
                "RETURNING external_event_id, candidate_id, payload_fingerprint",
                (tenant, producer, event_id, events[key], fingerprints[key]),
            ).fetchone()
            _storable(tuple(map(str, row.values())) == (event_id, events[key], fingerprints[key]))

    def _write_receipts(self, db, baseline: StoreState, state: StoreState) -> None:
        _storable(baseline.idempotency.keys() <= state.idempotency.keys())
        for key, receipt in state.idempotency.items():
            _storable(type(receipt) is IdempotencyReceipt)
            values = _receipt_values(receipt)
            if key in baseline.idempotency:
                _storable(values == _receipt_values(baseline.idempotency[key]))
                continue
            self._own(receipt.tenant_id)
            _storable(key == (receipt.tenant_id, receipt.actor_id, receipt.operation, receipt.key))
            _storable(receipt.operation in _OPERATIONS and isinstance(receipt.response_value, dict))
            # The shared ledger only gets a locator. The full response holds research content.
            locator = {"error_code": receipt.error.code} if receipt.error else {
                "candidate_id": receipt.response_value.get("id"), "version": receipt.response_aggregate_version,
            }
            stored = db.execute(
                "INSERT INTO core.idempotency_record "
                "(tenant_id, actor_id, operation, idempotency_key, request_sha256, redacted_response, "
                "response_status, completed_at, expires_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, clock_timestamp() + %s) "
                "RETURNING id, tenant_id, actor_id, operation, idempotency_key, request_sha256, response_status, completed_at",
                (
                    receipt.tenant_id, receipt.actor_id, receipt.operation, receipt.key, receipt.request_sha256,
                    Jsonb(locator), receipt.response_status, receipt.completed_at, self._receipt_retention,
                ),
            ).fetchone()
            private = db.execute(
                "INSERT INTO research.candidate_command_response "
                "(tenant_id, receipt_id, actor_id, request_sha256, response, error, aggregate_version) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING response, error, aggregate_version",
                (
                    receipt.tenant_id, stored["id"], receipt.actor_id, receipt.request_sha256,
                    Jsonb(receipt.response_value), Jsonb(values["error"]) if values["error"] else None,
                    receipt.response_aggregate_version,
                ),
            ).fetchone()
            _storable(_receipt_values(_receipt_from_row({**stored, **private})) == values)

    def _write_audit(self, db, audit: AuditEvent) -> None:
        _storable(type(audit) is AuditEvent)
        self._own(audit.tenant_id)
        if audit.result == "succeeded" or audit.reason_code is None:
            outcome = "success"
        else:
            outcome = "error" if audit.reason_code == PantheonPersistenceUnavailable.code else "denied"
        record = asdict(audit)
        redacted = {name: record[name] for name in (
            "purpose", "aggregate_id", "aggregate_version", "result", "reason_code",
        )}
        actor_id = audit.actor_id
        if outcome == "denied" and not db.execute(
            "SELECT 1 FROM core.actor WHERE tenant_id=%s AND id=%s", (audit.tenant_id, actor_id),
        ).fetchone():
            # A refused member or unknown caller may have no core.actor row.
            # Keep the denial and its actor ID instead of failing the request.
            actor_id, redacted["unregistered_actor_id"] = None, actor_id
        db.execute(
            "INSERT INTO core.audit_event "
            "(tenant_id, id, actor_id, action, resource_type, resource_id, correlation_id, outcome, "
            "classification, redacted_changes, occurred_at, event_hash) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'internal', %s, %s, %s)",
            (
                # resource_id is required; list and denied requests have no aggregate.
                audit.tenant_id, audit.id, actor_id, audit.action, audit.aggregate_type,
                audit.aggregate_id or audit.id, audit.correlation_id, outcome, Jsonb(redacted), audit.recorded_at,
                canonical_hash(record),
            ),
        )
