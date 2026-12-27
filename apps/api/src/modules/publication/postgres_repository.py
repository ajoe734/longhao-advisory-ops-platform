"""PostgreSQL unit of work for M08 publication, correction and withdrawal.

Mirrors the ``atomic``/``read``/``snapshot`` contract of ``InMemoryRepository``
in ``.repository``, so ``PublicationService``, the HTTP router and the workers
need no change to use it. Bound to one tenant at construction time. Every call
opens, role-checks and tears down its own connection; there is no shared
connection, no process-local cache and no in-memory fallback.

Before a write commits, the tenant's rows are read back inside the same
transaction and compared with what the callback produced. Anything the schema
cannot represent, including a field or collection added to the domain later,
rolls the transaction back instead of being dropped.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass, fields, replace
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, Iterator
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .domain import (
    AudienceSnapshot,
    AuditEvent,
    ConflictError,
    DependencyUnavailableError,
    DomainError,
    EntitlementRecord,
    ForbiddenError,
    IdempotencyReceipt,
    InboxReceipt,
    Job,
    OutboxEvent,
    Publication,
    RecommendationSeries,
    RecommendationVersion,
    Recipient,
    RevokedSignature,
    VerifiedReport,
    canonical_hash,
)
from .ports import AudienceCandidate
from .repository import StoreState, T
from .send_journal import SendJournal

# OpenAPI operation IDs M08 owns in the shared receipt ledger.
_OPERATIONS = [
    "create_recommendation_series", "create_recommendation_version",
    "withdraw_publication", "link_publication_correction",
]


class PublicationPersistenceUnavailable(DependencyUnavailableError):
    """Raised instead of leaking driver diagnostics (DSNs, SQL, row values)."""

    def __init__(self) -> None:
        super().__init__("publication storage is temporarily unavailable", code="publication_persistence_unavailable")


class PublicationNotPersistable(DomainError):
    """The stored rows and the domain state cannot represent each other."""

    status = 500
    code = "publication_state_not_persistable"

    def __init__(self) -> None:
        super().__init__("publication state cannot be stored without losing information")


def _require(ok: Any) -> None:
    if not ok:
        raise PublicationPersistenceUnavailable()


def _representable(ok: Any) -> None:
    if not ok:
        raise PublicationNotPersistable()


@dataclass(frozen=True)
class _Table:
    """How one domain class maps to one table.

    ``renamed`` maps a field to its column, ``derived`` fields come from other
    rows, and ``mutable`` fields may change after insert. ``touched`` rows get
    their version from core.touch_version() and are updated by version CAS.
    """

    name: str
    model: type
    key: tuple[str, ...] = ("id",)
    renamed: tuple[tuple[str, str], ...] = ()
    derived: frozenset[str] = frozenset()
    mutable: tuple[str, ...] = ()
    touched: bool = False

    @property
    def columns(self) -> dict[str, str]:
        renamed = dict(self.renamed)
        return {f.name: renamed.get(f.name, f.name) for f in fields(self.model) if f.name not in self.derived}

    @property
    def required(self) -> frozenset[str]:
        return frozenset(f.name for f in fields(self.model) if "None" not in str(f.type)) - self.derived


_SERIES = _Table(
    "publication.recommendation_series", RecommendationSeries,
    renamed=(("instrument_ref", "instrument_refs"), ("strategy_scope_ref", "strategy_ref"), ("updated_at", "service_updated_at")),
    derived=frozenset({"latest_version_id"}), mutable=("updated_at",), touched=True,
)
_VERSION = _Table(
    "publication.recommendation_version", RecommendationVersion,
    renamed=(("version_number", "recommendation_version_no"), ("action", "action_type"), ("supersedes_version_id", "corrects_version_id")),
    derived=frozenset({"supporting_report_version_ids"}),
)
_PUBLICATION = _Table(
    "publication.publication", Publication,
    renamed=(
        ("bundle_manifest_sha256", "bundle_sha256"), ("valid_until", "expires_at"),
        ("state", "status"), ("updated_at", "service_updated_at"),
    ),
    derived=frozenset({"report_version_id", "recommendation_version_ids", "correction_publication_id"}),
    mutable=("state", "published_at", "withdrawal_reason_code", "updated_at"), touched=True,
)
_SNAPSHOT = _Table(
    "publication.audience_snapshot", AudienceSnapshot, derived=frozenset({"candidates", "reason_summary"}),
)
_RECIPIENT = _Table("publication.recipient", Recipient, derived=frozenset({"publication_id"}))
_CANDIDATE = _Table("publication.audience_candidate", AudienceCandidate)
_VERIFIED = _Table(
    "publication.verified_report", VerifiedReport, key=("report_version_id",),
    mutable=("signature_id", "report_content_sha256", "bundle_manifest_sha256", "verified_at", "valid_until", "revoked", "revocation_id"),
)
_REVOKED = _Table(
    "publication.revoked_signature", RevokedSignature, key=("signature_id",),
    mutable=("report_version_id", "revocation_id", "effective_at"),
)
_ENTITLEMENT = _Table(
    "publication.entitlement_projection", EntitlementRecord, key=("entitlement_id",),
    mutable=("customer_id", "contract_id", "state", "version", "valid_until", "updated_at"),
)
_JOB = _Table(
    "publication.publish_job", Job,
    mutable=(
        "status", "attempt_count", "lease_owner", "lease_until", "next_attempt_at", "last_error_code",
        "redrive_reason", "result_code", "updated_at",
    ),
)
_INBOX = _Table(
    "publication.event_receipt", InboxReceipt, key=("consumer", "producer", "event_id"),
    mutable=("status", "result_code", "applied_at"),
)
_OUTBOX = _Table(
    "core.outbox", OutboxEvent, key=("event_id",), renamed=(("next_attempt_at", "available_at"),),
    mutable=("status", "attempt_count", "lease_owner", "lease_until", "next_attempt_at", "last_error_code"),
)
_TABLES = (
    _SERIES, _VERSION, _PUBLICATION, _SNAPSHOT, _RECIPIENT, _CANDIDATE, _VERIFIED, _REVOKED, _ENTITLEMENT, _JOB,
    _INBOX, _OUTBOX,
)
_UPDATED = [table.name for table in _TABLES if table.mutable]
_INSERTED = [
    *(table.name for table in _TABLES), "publication.recommendation_version_support", "publication.command_response",
    "core.idempotency_record", "core.audit_event",
]


def _name(table: str) -> sql.Identifier:
    return sql.Identifier(*table.split("."))


def _text_ids(row: dict[str, Any]) -> dict[str, Any]:
    # The domain model keys and compares ids as plain str.
    return {key: str(value) if isinstance(value, UUID) else value for key, value in row.items()}


class PostgresPublicationRepository:
    """No shared connection, process cache, or in-memory fallback."""

    is_fake = False

    def __init__(
        self,
        dsn: str,
        tenant_id: str,
        *,
        receipt_retention: timedelta,
        send_journal_path: Path | str | None = None,
        send_journal: SendJournal | None = None,
    ) -> None:
        if send_journal_path is not None and send_journal is not None:
            raise ValueError("specify either send_journal_path or send_journal, not both")
        if send_journal is not None:
            if type(send_journal) is not SendJournal or send_journal.is_fake is not False:
                raise RuntimeError("M08 PostgreSQL repository requires a persistent SendJournal")
            self.send_journal: SendJournal | None = send_journal
        elif send_journal_path is not None:
            self.send_journal = SendJournal(file=Path(send_journal_path))
        else:
            # An unconfigured repository may still record a signed publication
            # or an urgent withdrawal, but cannot authorize an outbox send.
            self.send_journal = None
        if not isinstance(receipt_retention, timedelta) or receipt_retention <= timedelta():
            raise RuntimeError("M08 requires a positive receipt retention interval")
        self._receipt_retention = receipt_retention
        if not isinstance(dsn, str) or not dsn.strip():
            raise RuntimeError("M08 PostgreSQL repository requires a DSN")
        try:
            tenant = str(UUID(str(tenant_id)))
        except (TypeError, ValueError):
            raise RuntimeError("M08 PostgreSQL repository requires a tenant UUID") from None
        self._dsn = dsn
        self.tenant_id = tenant
        try:
            with self._connection(write=False) as db:
                for table in _TABLES:
                    db.execute(sql.SQL("SELECT {} FROM {} LIMIT 0").format(
                        sql.SQL(", ").join(map(sql.Identifier, table.columns.values())), _name(table.name),
                    ))
                db.execute("SELECT report_version_id, position FROM publication.recommendation_version_support LIMIT 0")
                db.execute("SELECT response, response_etag FROM publication.command_response LIMIT 0")
        except PublicationPersistenceUnavailable:
            raise RuntimeError("M08 PostgreSQL role, schema or connection unavailable") from None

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
                    "FROM pg_roles WHERE rolname IN (session_user, 'longhao_m08')"
                ).fetchall()
                _require(len(roles) == 2 and all(
                    not (role["rolsuper"] or role["rolbypassrls"] or role["rolcreatedb"] or role["rolcreaterole"])
                    for role in roles
                ))
                db.execute("SET LOCAL ROLE longhao_m08")
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant_id,))
                self._check_schema(db)
                _require(db.execute("SELECT 1 FROM core.tenant WHERE id=%s", (self.tenant_id,)).fetchone())
                yield db
        except psycopg.IntegrityError:
            # A foreign key or a business guard refused the rows. Retrying the
            # same request cannot succeed, so this is not reported as an outage.
            raise ConflictError(
                "stored evidence does not allow this change", code="publication_evidence_rejected",
            ) from None
        except (psycopg.Error, OSError):
            # Driver diagnostics can contain DSNs, SQL arguments and row values.
            raise PublicationPersistenceUnavailable() from None

    @staticmethod
    def _check_schema(db) -> None:
        row = db.execute(
            "SELECT count(*) AS n FROM pg_class c WHERE oid = ANY(%s::regclass[]) "
            "AND relrowsecurity AND relforcerowsecurity AND row_security_active(oid) "
            "AND has_table_privilege(oid, 'INSERT') "
            # core.audit_event is insert-only for a business module by
            # platform design (database/migrations/0004_database_roles.sql).
            "AND (oid = 'core.audit_event'::regclass OR has_table_privilege(oid, 'SELECT')) "
            "AND (oid <> ALL(%s::regclass[]) OR has_table_privilege(oid, 'UPDATE')) "
            "AND NOT pg_has_role(session_user, relowner, 'MEMBER')",
            (_INSERTED, _UPDATED),
        ).fetchone()
        _require(row is not None and row["n"] == len(_INSERTED))
        owner = db.execute(
            "SELECT pg_has_role(session_user, datdba, 'MEMBER') AS member "
            "FROM pg_database WHERE datname = current_database()"
        ).fetchone()
        _require(owner is not None and not owner["member"])

    def atomic(self, callback: Callable[[StoreState], T]) -> T:
        with self._connection(write=True) as db:
            # Serialize every writer for this tenant, even one whose key, job
            # or publication does not exist yet. READ COMMITTED takes a fresh
            # snapshot after the lock wait, so the load below always includes
            # the writer that committed first.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('publication:' || %s, 0))", (self.tenant_id,))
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

    def _rows(self, db, table: _Table, *, extra: str = "", where: str = "", order: str = "") -> Iterator[tuple[dict, dict]]:
        """Yields (domain fields, extra columns) for this tenant."""
        columns = table.columns
        query = sql.SQL("SELECT {}{} FROM {} WHERE tenant_id=%s{}{}").format(
            sql.SQL(", ").join(
                sql.SQL("{} AS {}").format(sql.Identifier(column), sql.Identifier(field)) for field, column in columns.items()
            ),
            sql.SQL(extra), _name(table.name), sql.SQL(where), sql.SQL(order),
        )
        for row in db.execute(query, (self.tenant_id,)):
            row = _text_ids(row)
            values = {field: row.pop(field) for field in columns}
            # A row written before the proposal has no value for a required
            # field; it needs a reviewed backfill, not a default.
            _representable(all(values[field] is not None for field in table.required))
            yield values, row

    def _load(self, db) -> StoreState:
        tenant = self.tenant_id
        state = StoreState()
        oldest_first = " ORDER BY created_at, id"
        for values, _ in self._rows(db, _SERIES, order=oldest_first):
            series = RecommendationSeries(**values)
            state.series[tenant, series.id] = series
            state.series_by_code[tenant, series.series_code] = series.id

        supports: dict[str, list[str]] = {}
        for row in map(_text_ids, db.execute(
            "SELECT recommendation_version_id, report_version_id FROM publication.recommendation_version_support "
            "WHERE tenant_id=%s ORDER BY recommendation_version_id, position", (tenant,),
        )):
            supports.setdefault(row["recommendation_version_id"], []).append(row["report_version_id"])
        for values, extra in self._rows(
            db, _VERSION, extra=", report_version_id AS primary_report",
            # Ascending numbers leave the newest version as each series' latest.
            order=" ORDER BY recommendation_version_no, created_at, id",
        ):
            reports = [extra["primary_report"], *supports.get(values["id"], [])]
            version = RecommendationVersion(**values, supporting_report_version_ids=reports)
            state.versions[tenant, version.id] = version
            state.series[tenant, version.series_id].latest_version_id = version.id

        replacements: dict[str, str] = {}
        for values, extra in self._rows(db, _PUBLICATION, extra=", correction_of_id", order=oldest_first):
            advice = state.versions[tenant, values["recommendation_version_id"]]
            publication = Publication(
                **values, report_version_id=advice.supporting_report_version_ids[0], recommendation_version_ids=[advice.id],
            )
            state.publications[tenant, publication.id] = publication
            state.publications_by_version[tenant, advice.id] = publication.id
            if extra["correction_of_id"]:
                replacements[extra["correction_of_id"]] = publication.id
        for original, replacement in replacements.items():
            state.publications[tenant, original].correction_publication_id = replacement

        candidates: dict[str, list[AudienceCandidate]] = {}
        for values, extra in self._rows(db, _CANDIDATE, extra=", snapshot_id", order=" ORDER BY snapshot_id, position"):
            candidates.setdefault(extra["snapshot_id"], []).append(AudienceCandidate(**values))
        for values, _ in self._rows(db, _SNAPSHOT, order=oldest_first):
            evaluated = tuple(candidates.get(values["id"], ()))
            state.snapshots[tenant, values["id"]] = AudienceSnapshot(
                **values, candidates=evaluated,
                reason_summary=dict(Counter(item.reason_code for item in evaluated if not item.eligible)),
            )
        for values, _ in self._rows(db, _RECIPIENT, order=oldest_first):
            snapshot = state.snapshots[tenant, values["snapshot_id"]]
            state.recipients[tenant, values["id"]] = Recipient(**values, publication_id=snapshot.publication_id)

        for table, rows, order in (
            (_VERIFIED, state.verified_reports, ""), (_REVOKED, state.revoked_signatures, ""),
            (_ENTITLEMENT, state.entitlements, ""), (_JOB, state.jobs, oldest_first), (_INBOX, state.inbox, ""),
        ):
            for values, _ in self._rows(db, table, order=order):
                rows[(tenant, *(values[field] for field in table.key))] = table.model(**values)
        for values, extra in self._rows(
            db, _OUTBOX, extra=", payload_sha256", where=" AND producer='M08'", order=" ORDER BY emitted_at, sequence_no",
        ):
            event = OutboxEvent(**values)
            _representable(event.payload_sha256 == extra["payload_sha256"])
            state.outbox[tenant, event.event_id] = event

        # core.audit_event is insert-only for this module, so audit_events
        # starts empty and only collects this transaction's new rows.
        for row in map(_text_ids, db.execute(
            "SELECT r.actor_id, r.operation, r.idempotency_key, r.request_sha256, r.response_status, r.redacted_response, "
            "r.completed_at, a.response, a.response_etag "
            "FROM core.idempotency_record r LEFT JOIN publication.command_response a "
            "ON (a.tenant_id, a.receipt_id, a.actor_id, a.request_sha256) = "
            "(r.tenant_id, r.id, r.actor_id, r.request_sha256) WHERE r.tenant_id=%s AND r.operation = ANY(%s)",
            (tenant, _OPERATIONS),
        )):
            response = row["response"]
            _representable(response and row["redacted_response"] == {"id": response["id"], "version": response["version"]})
            key = (tenant, row["actor_id"], row["operation"], row["idempotency_key"])
            state.idempotency[key] = IdempotencyReceipt(
                *key, request_sha256=row["request_sha256"], response_status=row["response_status"],
                response_value=response, error=None, completed_at=row["completed_at"], response_etag=row["response_etag"],
            )
        return state

    # ---- write ---------------------------------------------------------

    def _insert(self, db, table: str, data: dict[str, Any]) -> None:
        data = {"tenant_id": self.tenant_id, **data}
        db.execute(
            sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                _name(table), sql.SQL(", ").join(map(sql.Identifier, data)),
                sql.SQL(", ").join([sql.Placeholder()] * len(data)),
            ),
            [Jsonb(value) if isinstance(value, dict) else value for value in data.values()],
        )

    def _add(self, db, table: _Table, item: Any, **more: Any) -> None:
        self._insert(db, table.name, {**{column: getattr(item, field) for field, column in table.columns.items()}, **more})

    def _update(self, db, table: _Table, old: Any, item: Any) -> None:
        columns = table.columns
        where = [columns[field] for field in table.key] + (["version"] if table.touched else [])
        _representable(table.mutable)
        result = db.execute(
            sql.SQL("UPDATE {} SET {} WHERE tenant_id=%s AND {}").format(
                _name(table.name),
                sql.SQL(", ").join(sql.SQL("{}=%s").format(sql.Identifier(columns[field])) for field in table.mutable),
                sql.SQL(" AND ").join(sql.SQL("{}=%s").format(sql.Identifier(column)) for column in where),
            ),
            [
                *(getattr(item, field) for field in table.mutable), self.tenant_id,
                *(getattr(old, field) for field in table.key), *([old.version] if table.touched else []),
            ],
        )
        _require(result.rowcount == 1)

    def _write(self, db, baseline: StoreState, state: StoreState) -> None:
        def changed(name: str) -> Iterator[tuple[Any, Any]]:
            before = getattr(baseline, name)
            for key, item in getattr(state, name).items():
                if item != before.get(key):
                    yield before.get(key), item

        for old, series in changed("series"):
            # latest_version_id is derived, so it needs no write of its own.
            if old is None:
                self._add(db, _SERIES, series)
            else:
                self._update(db, _SERIES, old, series)
        for old, version in changed("versions"):
            _representable(old is None and version.supporting_report_version_ids)
            primary, *others = version.supporting_report_version_ids
            self._add(
                db, _VERSION, version, report_version_id=primary,
                channel_content={"rationale_asset_id": version.rationale_asset_id},
            )
            for position, report in enumerate(others, start=1):
                self._insert(db, "publication.recommendation_version_support", {
                    "recommendation_version_id": version.id, "report_version_id": report, "position": position,
                })
        # The reference from publication to its snapshot is deferred to
        # commit; the reverse one is checked at once, so publications go first.
        for old, publication in changed("publications"):
            if old is None:
                self._add(db, _PUBLICATION, publication, queued_at=publication.created_at)
            elif replace(publication, correction_publication_id=old.correction_publication_id) != old:
                self._update(db, _PUBLICATION, old, publication)
        for old, publication in changed("publications"):
            link = publication.correction_publication_id
            if link and (old is None or old.correction_publication_id != link):
                result = db.execute(
                    "UPDATE publication.publication SET correction_of_id=%s WHERE tenant_id=%s AND id=%s",
                    (publication.id, self.tenant_id, link),
                )
                _require(result.rowcount == 1)
        for old, snapshot in changed("snapshots"):
            _representable(old is None)
            self._add(db, _SNAPSHOT, snapshot)
            for position, candidate in enumerate(snapshot.candidates):
                self._add(db, _CANDIDATE, candidate, snapshot_id=snapshot.id, position=position)
        for name, table in (
            ("recipients", _RECIPIENT), ("verified_reports", _VERIFIED), ("revoked_signatures", _REVOKED),
            ("entitlements", _ENTITLEMENT), ("jobs", _JOB), ("inbox", _INBOX),
        ):
            for old, item in changed(name):
                if old is None:
                    self._add(db, table, item)
                else:
                    self._update(db, table, old, item)
        for key, receipt in state.idempotency.items():
            if key not in baseline.idempotency:
                self._add_receipt(db, receipt)
        for old, event in changed("outbox"):
            if old is not None:
                self._update(db, _OUTBOX, old, event)
                continue
            # core.outbox allows a key once per producer, while the service
            # derives it from an Idempotency-Key that is only unique per actor.
            if any(event.idempotency_key == other.idempotency_key for other in state.outbox.values() if other is not event):
                raise ConflictError(
                    "Idempotency-Key was already used for another publication event", code="outbox_idempotency_conflict",
                )
            envelope = event.envelope()
            self._add(db, _OUTBOX, event, **{
                name: envelope[name] for name in ("schema_version", "producer", "payload_sha256")
            })

    def _add_receipt(self, db, receipt: IdempotencyReceipt) -> None:
        response = receipt.response_value
        _representable(
            receipt.operation in _OPERATIONS and receipt.error is None
            and isinstance(response, dict) and {"id", "version"} <= response.keys()
        )
        row = db.execute(
            "INSERT INTO core.idempotency_record "
            "(tenant_id, actor_id, operation, idempotency_key, request_sha256, redacted_response, "
            "response_status, completed_at, expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                self.tenant_id, receipt.actor_id, receipt.operation, receipt.key, receipt.request_sha256,
                Jsonb({"id": response["id"], "version": response["version"]}), receipt.response_status,
                receipt.completed_at, receipt.completed_at + self._receipt_retention,
            ),
        ).fetchone()
        self._insert(db, "publication.command_response", {
            "receipt_id": row["id"], "actor_id": receipt.actor_id, "request_sha256": receipt.request_sha256,
            "response": response, "response_etag": receipt.response_etag,
        })

    def _write_audit(self, db, events: list[AuditEvent]) -> None:
        for event in events:
            # A refused command has no aggregate yet; its own id stands in and
            # redacted_changes keeps the original null.
            self._insert(db, "core.audit_event", {
                "id": event.id, "actor_id": event.actor_id, "action": event.action,
                "resource_type": f"publication.{event.aggregate_type}", "resource_id": event.aggregate_id or event.id,
                "correlation_id": event.correlation_id, "outcome": "denied" if event.result == "rejected" else "success",
                "classification": "internal", "occurred_at": event.recorded_at, "event_hash": canonical_hash(asdict(event)),
                "redacted_changes": {
                    name: getattr(event, name)
                    for name in ("purpose", "aggregate_id", "aggregate_version", "result", "reason_code")
                },
            })
