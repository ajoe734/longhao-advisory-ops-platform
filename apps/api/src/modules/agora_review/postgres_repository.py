"""PostgreSQL unit of work for the M06 research review workbench.

Same ``atomic``/``read``/``snapshot`` contract as ``InMemoryRepository``, so the
service, consumer, draft automation and workers need no change to use it. Bound
to one tenant. Every call opens and role-checks its own connection; there is no
process cache and no in-memory fallback.

Before a write commits, the tenant's rows are read back in the same transaction
and compared with what the callback produced. Anything the schema cannot
represent rolls the transaction back instead of being dropped.
Schema: database/proposals/ux-v5/research/agora-review-persistence.sql.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass, fields
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .automation import DraftReview, DraftSuggestion
from .domain import (
    AuditEvent,
    CandidateProjection,
    ConflictError,
    Conversation,
    DependencyUnavailableError,
    DomainError,
    ForbiddenError,
    IdempotencyReceipt,
    InboxReceipt,
    OutboxEvent,
    Revision,
    RevisionResult,
    ReviewCase,
    ValidationError,
    canonical_hash,
)
from .repository import StoreState, T
from .service import _WEBHOOK_NONCE_TTL_SECONDS

# OpenAPI operation IDs M06 owns in the shared receipt ledger.
_OPERATIONS = [
    "assign_review_case", "open_servant_conversation", "request_servant_revision", "receive_servant_revision",
    "record_research_step", "continue_on_replacement",
]
_NONCE_TTL = timedelta(seconds=_WEBHOOK_NONCE_TTL_SECONDS)


class AgoraReviewPersistenceUnavailable(DependencyUnavailableError):
    """Raised instead of leaking driver diagnostics (DSNs, SQL, row values)."""

    def __init__(self) -> None:
        super().__init__("review storage is temporarily unavailable", code="review_persistence_unavailable")


class AgoraReviewNotPersistable(DomainError):
    """The stored rows and the domain state cannot represent each other."""

    status = 500
    code = "review_state_not_persistable"

    def __init__(self) -> None:
        super().__init__("review state cannot be stored without losing information")


def _require(ok: Any) -> None:
    if not ok:
        raise AgoraReviewPersistenceUnavailable()


def _representable(ok: Any) -> None:
    if not ok:
        raise AgoraReviewNotPersistable()


@dataclass(frozen=True)
class _Table:
    """How one ``StoreState`` collection maps to one table.

    ``renamed`` maps a field to its column and ``mutable`` fields may change
    after insert. ``touched`` rows get their version from core.touch_version()
    and are updated by version CAS. ``extra`` fills baseline columns that only
    repeat a mapped field.
    """

    name: str
    model: type
    key: tuple[str, ...] = ("id",)
    renamed: tuple[tuple[str, str], ...] = ()
    mutable: tuple[str, ...] = ()
    touched: bool = False
    order: str = ""
    extra: Callable[[Any], dict[str, Any]] = lambda item: {}

    @property
    def columns(self) -> dict[str, str]:
        renamed = dict(self.renamed)
        return {f.name: renamed.get(f.name, f.name) for f in fields(self.model)}

    @property
    def required(self) -> frozenset[str]:
        return frozenset(f.name for f in fields(self.model) if "None" not in str(f.type))


_OLDEST_FIRST = " ORDER BY created_at, id"
_SERVICE_CLOCK = ("updated_at", "service_updated_at")
# Keyed by StoreState attribute, parents before the rows that reference them.
_TABLES = {
    "cases": _Table(
        "review.case_file", ReviewCase, renamed=(("assignee_id", "analyst_id"), _SERVICE_CLOCK),
        mutable=(
            "status", "assignee_id", "professional_reviewer_id", "compliance_review_required",
            "current_report_version_id", "stale", "priority", "updated_at",
        ),
        touched=True, order=_OLDEST_FIRST,
    ),
    "candidates": _Table(
        "review.candidate_projection", CandidateProjection, key=("candidate_id",), mutable=("superseded_by",),
    ),
    "conversations": _Table(
        "review.conversation", Conversation, renamed=(("review_case_id", "case_id"), _SERVICE_CLOCK),
        mutable=("status", "audit_transcript_asset_id", "last_synced_at", "updated_at"),
        touched=True, order=_OLDEST_FIRST,
        extra=lambda item: {"scoped_context_ref": item.scoped_artifact_ref["external_id"]},
    ),
    "revisions": _Table(
        "review.revision_request", Revision, renamed=(("review_case_id", "case_id"), _SERVICE_CLOCK),
        mutable=(
            "status", "result_artifact_ref", "result_content_sha256", "revision_no", "attempt_count",
            "last_error_code", "completed_at", "lease_owner", "lease_until", "next_attempt_at", "updated_at",
        ),
        touched=True, order=_OLDEST_FIRST, extra=lambda item: {"requested_at": item.created_at},
    ),
    "revision_results": _Table(
        "review.revision_result", RevisionResult, renamed=(("artifact_ref", "artifact_external_ref"),),
        extra=lambda item: {"artifact_ref": item.artifact_ref["external_id"]},
    ),
    "automation_runs": _Table("review.draft_run", DraftSuggestion, order=_OLDEST_FIRST),
    "automation_reviews": _Table("review.draft_review", DraftReview),
    "inbox": _Table(
        "review.event_receipt", InboxReceipt, key=("consumer", "producer", "event_id"),
        mutable=("status", "result_code", "applied_at"),
    ),
    "outbox": _Table(
        "core.outbox", OutboxEvent, key=("event_id",), renamed=(("next_attempt_at", "available_at"),),
        mutable=("status", "attempt_count", "lease_owner", "lease_until", "next_attempt_at", "last_error_code"),
        order=" ORDER BY emitted_at, sequence_no",
        extra=lambda item: {name: item.envelope()[name] for name in ("schema_version", "producer", "payload_sha256")},
    ),
}
_UPDATED = [table.name for table in _TABLES.values() if table.mutable]
_INSERTED = [
    *(table.name for table in _TABLES.values()), "review.command_response", "review.webhook_nonce",
    "core.idempotency_record", "core.audit_event",
]


def _name(table: str) -> sql.Identifier:
    return sql.Identifier(*table.split("."))


def _text_ids(row: dict[str, Any]) -> dict[str, Any]:
    # The domain model keys and compares ids as plain str.
    return {key: str(value) if isinstance(value, UUID) else value for key, value in row.items()}


def _adapt(value: Any) -> Any:
    return Jsonb(value) if isinstance(value, (dict, list, tuple)) else value


def _locator(response: dict[str, Any]) -> dict[str, Any]:
    """The part of a response that may go into the ledger every module can read."""
    return {name: response[name] for name in ("id", "version", "receipt_id", "event_id") if name in response}


class PostgresAgoraReviewRepository:
    """No shared connection, process cache, or in-memory fallback."""

    is_fake = False

    def __init__(self, dsn: str, tenant_id: str, *, receipt_retention: timedelta) -> None:
        if not isinstance(receipt_retention, timedelta) or receipt_retention <= timedelta():
            raise RuntimeError("M06 requires a positive receipt retention interval")
        if not isinstance(dsn, str) or not dsn.strip():
            raise RuntimeError("M06 PostgreSQL repository requires a DSN")
        try:
            self.tenant_id = str(UUID(str(tenant_id)))
        except (TypeError, ValueError):
            raise RuntimeError("M06 PostgreSQL repository requires a tenant UUID") from None
        self._dsn = dsn
        self._receipt_retention = receipt_retention
        try:
            with self._connection(write=False) as db:
                for table in _TABLES.values():
                    db.execute(sql.SQL("SELECT {} FROM {} LIMIT 0").format(
                        sql.SQL(", ").join(map(sql.Identifier, table.columns.values())), _name(table.name),
                    ))
        except DomainError:
            raise RuntimeError("M06 PostgreSQL role, schema or connection unavailable") from None

    @contextmanager
    def _connection(self, *, write: bool) -> Iterator[psycopg.Connection]:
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
                    "FROM pg_roles WHERE rolname IN (session_user, 'longhao_m06')"
                ).fetchall()
                _require(len(roles) == 2 and not any(role["privileged"] for role in roles))
                db.execute("SET LOCAL ROLE longhao_m06")
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant_id,))
                self._check_schema(db)
                _require(db.execute("SELECT 1 FROM core.tenant WHERE id=%s", (self.tenant_id,)).fetchone())
                yield db
        except psycopg.IntegrityError:
            # A foreign key or guard refused the rows. Retrying the same
            # request cannot succeed, so this is not reported as an outage.
            raise ConflictError("stored evidence does not allow this change", code="review_evidence_rejected") from None
        except psycopg.DataError:
            # Such as a NUL character, which PostgreSQL text cannot hold.
            raise ValidationError("a value cannot be stored", code="review_value_not_storable") from None
        except (psycopg.Error, OSError):
            # Driver diagnostics can contain DSNs, SQL arguments and row values.
            raise AgoraReviewPersistenceUnavailable() from None

    @staticmethod
    def _check_schema(db: psycopg.Connection) -> None:
        row = db.execute(
            "SELECT count(*) AS n FROM pg_class c WHERE oid = ANY(%s::regclass[]) "
            "AND relrowsecurity AND relforcerowsecurity AND row_security_active(oid) "
            "AND has_table_privilege(oid, 'INSERT') "
            # core.audit_event is insert-only for a business module by
            # platform design (database/migrations/0004_database_roles.sql).
            "AND (oid = 'core.audit_event'::regclass OR has_table_privilege(oid, 'SELECT')) "
            "AND (oid <> ALL(%s::regclass[]) OR has_table_privilege(oid, 'UPDATE')) "
            "AND (oid <> 'review.webhook_nonce'::regclass OR has_table_privilege(oid, 'DELETE')) "
            "AND NOT pg_has_role(session_user, relowner, 'MEMBER')",
            (_INSERTED, _UPDATED),
        ).fetchone()
        _require(row["n"] == len(_INSERTED))
        owner = db.execute(
            "SELECT pg_has_role(session_user, datdba, 'MEMBER') AS member "
            "FROM pg_database WHERE datname = current_database()"
        ).fetchone()
        _require(not owner["member"])

    def atomic(self, callback: Callable[[StoreState], T]) -> T:
        with self._connection(write=True) as db:
            # Serialize every writer for this tenant, even one whose key, nonce
            # or case does not exist yet. READ COMMITTED takes a fresh snapshot
            # after the lock wait, so the load below always includes the writer
            # that committed first, and outbox sequences never repeat.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('agora_review:' || %s, 0))", (self.tenant_id,))
            state = self._load(db)
            baseline = deepcopy(state)
            result = callback(state)
            self._check_tenant(state)
            audit_events, state.audit_events = state.audit_events, []
            if state != baseline:
                self._write(db, baseline, state)
                _representable(self._load(db) == state)
            self._write_audit(db, audit_events)
        return deepcopy(result)

    def read(self, callback: Callable[[StoreState], T]) -> T:
        with self._connection(write=False) as db:
            return deepcopy(callback(self._load(db)))

    def snapshot(self) -> StoreState:
        return self.read(lambda state: state)

    def _check_tenant(self, state: StoreState) -> None:
        owners = {event.tenant_id for event in state.audit_events}
        for item in fields(state):
            rows = getattr(state, item.name)
            if isinstance(rows, dict):
                owners.update(key[0] for key in rows)
        if owners - {self.tenant_id}:
            raise ForbiddenError("this storage is bound to another tenant", code="tenant_scope_mismatch")

    # ---- load ----------------------------------------------------------

    def _load(self, db: psycopg.Connection) -> StoreState:
        tenant = self.tenant_id
        state = StoreState()
        for name, table in _TABLES.items():
            rows, columns = getattr(state, name), table.columns
            query = sql.SQL("SELECT {} FROM {} WHERE tenant_id=%s{}{}").format(
                sql.SQL(", ").join(
                    sql.SQL("{} AS {}").format(sql.Identifier(column), sql.Identifier(field))
                    for field, column in columns.items()
                ),
                _name(table.name), sql.SQL(" AND producer='M06'" if name == "outbox" else ""), sql.SQL(table.order),
            )
            for values in map(_text_ids, db.execute(query, (tenant,))):
                # A row written before the proposal has no value for a required
                # field; it needs a reviewed backfill, not a default.
                _representable(all(values[field] is not None for field in table.required))
                if name == "automation_runs":
                    values["source_refs"] = tuple(values["source_refs"])
                rows[(tenant, *(values[field] for field in table.key))] = table.model(**values)

        # core.audit_event is insert-only for this module, so audit_events
        # starts empty and only collects this transaction's new rows.
        for row in map(_text_ids, db.execute(
            "SELECT r.actor_id, r.operation, r.idempotency_key, r.request_sha256, r.response_status, r.redacted_response, "
            "r.completed_at, a.response, a.aggregate_version "
            "FROM core.idempotency_record r LEFT JOIN review.command_response a "
            "ON (a.tenant_id, a.receipt_id) = (r.tenant_id, r.id) WHERE r.tenant_id=%s AND r.operation = ANY(%s)",
            (tenant, _OPERATIONS),
        )):
            response = row["response"]
            _representable(response is not None and row["redacted_response"] == _locator(response))
            key = (tenant, row["actor_id"], row["operation"], row["idempotency_key"])
            state.idempotency[key] = IdempotencyReceipt(
                *key, request_sha256=row["request_sha256"], response_status=row["response_status"],
                response_value=response, error=None, completed_at=row["completed_at"],
                aggregate_version=row["aggregate_version"],
            )
        for row in db.execute(
            "SELECT integration_key_id, nonce, seen_at FROM review.webhook_nonce WHERE tenant_id=%s", (tenant,),
        ):
            state.webhook_nonces[tenant, row["integration_key_id"], row["nonce"]] = row["seen_at"]
        return state

    # ---- write ---------------------------------------------------------

    def _insert(self, db: psycopg.Connection, table: str, data: dict[str, Any]) -> None:
        data = {"tenant_id": self.tenant_id, **data}
        db.execute(
            sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                _name(table), sql.SQL(", ").join(map(sql.Identifier, data)),
                sql.SQL(", ").join([sql.Placeholder()] * len(data)),
            ),
            [_adapt(value) for value in data.values()],
        )

    def _update(self, db: psycopg.Connection, table: _Table, old: Any, item: Any) -> None:
        _representable(table.mutable)
        columns = table.columns
        where = [columns[field] for field in table.key] + (["version"] if table.touched else [])
        result = db.execute(
            sql.SQL("UPDATE {} SET {} WHERE tenant_id=%s AND {}").format(
                _name(table.name),
                sql.SQL(", ").join(sql.SQL("{}=%s").format(sql.Identifier(columns[field])) for field in table.mutable),
                sql.SQL(" AND ").join(sql.SQL("{}=%s").format(sql.Identifier(column)) for column in where),
            ),
            [
                *(_adapt(getattr(item, field)) for field in table.mutable), self.tenant_id,
                *(getattr(old, field) for field in table.key), *([old.version] if table.touched else []),
            ],
        )
        _require(result.rowcount == 1)

    def _write(self, db: psycopg.Connection, baseline: StoreState, state: StoreState) -> None:
        # core.outbox allows a key once per producer, while the service derives
        # it from an Idempotency-Key that is only unique per actor.
        if len({event.idempotency_key for event in state.outbox.values()}) < len(state.outbox):
            raise ConflictError(
                "Idempotency-Key was already used for another review event", code="outbox_idempotency_conflict",
            )
        for name, table in _TABLES.items():
            before = getattr(baseline, name)
            for key, item in getattr(state, name).items():
                old = before.get(key)
                if old is None:
                    _representable(isinstance(item, table.model))
                    self._insert(db, table.name, {
                        **{column: getattr(item, field) for field, column in table.columns.items()}, **table.extra(item),
                    })
                elif item != old:
                    self._update(db, table, old, item)
        for key, receipt in state.idempotency.items():
            if key not in baseline.idempotency:
                self._add_receipt(db, receipt)
        self._write_nonces(db, baseline.webhook_nonces, state.webhook_nonces)

    def _write_nonces(self, db: psycopg.Connection, before: dict, after: dict) -> None:
        for (_, integration_key_id, nonce), seen_at in after.items() - before.items():
            self._insert(db, "review.webhook_nonce", {
                "integration_key_id": integration_key_id, "nonce": nonce, "seen_at": seen_at,
            })
        for key in before.keys() - after.keys():
            # Dropping a nonce inside its retention would reopen the replay window.
            _representable(after and before[key] < max(after.values()) - _NONCE_TTL)
            db.execute(
                "DELETE FROM review.webhook_nonce WHERE tenant_id=%s AND integration_key_id=%s AND nonce=%s", key,
            )

    def _add_receipt(self, db: psycopg.Connection, receipt: IdempotencyReceipt) -> None:
        response = receipt.response_value
        _representable(receipt.operation in _OPERATIONS and receipt.error is None and isinstance(response, dict))
        row = db.execute(
            "INSERT INTO core.idempotency_record "
            "(tenant_id, actor_id, operation, idempotency_key, request_sha256, redacted_response, "
            "response_status, completed_at, expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                self.tenant_id, receipt.actor_id, receipt.operation, receipt.key, receipt.request_sha256,
                Jsonb(_locator(response)), receipt.response_status, receipt.completed_at,
                receipt.completed_at + self._receipt_retention,
            ),
        ).fetchone()
        self._insert(db, "review.command_response", {
            "receipt_id": row["id"], "aggregate_version": receipt.aggregate_version, "response": response,
        })

    def _write_audit(self, db: psycopg.Connection, events: list[AuditEvent]) -> None:
        for event in events:
            # A refused command or a list has no aggregate; the event's own id
            # stands in and redacted_changes keeps the original null.
            self._insert(db, "core.audit_event", {
                "id": event.id, "actor_id": event.actor_id, "action": event.action,
                "resource_type": f"review.{event.aggregate_type}", "resource_id": event.aggregate_id or event.id,
                "correlation_id": event.correlation_id, "outcome": "denied" if event.result == "rejected" else "success",
                "classification": "internal", "occurred_at": event.recorded_at, "event_hash": canonical_hash(asdict(event)),
                "redacted_changes": {
                    name: getattr(event, name)
                    for name in ("purpose", "aggregate_id", "aggregate_version", "result", "reason_code")
                },
            })
