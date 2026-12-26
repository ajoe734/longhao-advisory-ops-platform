"""UC-21-G authoritative PostgreSQL repository for drill revisions, batches, attempts, and reports."""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from longhao_platform.bus import CommandBus
from longhao_platform.contracts import EventCatalog
from longhao_platform.store import AUDIT_CLASSIFICATIONS, IDEMPOTENCY_PATTERN, Handler, command_fingerprint
from longhao_platform.types import (
    AggregateRecord, Command, CommandResult, HandlerResult, PlatformError, Principal, utc_now,
)

from . import drill
from .drill_ports import (
    AttemptRecord,
    BatchManifest,
    DrillAccess,
    RecoveryPoint,
    Report,
    Targets,
)
from .drill_repository import (
    report_from_json,
    report_to_json,
    validate_attempt_key,
    validate_batch_manifest,
    validate_recovery_point,
)
from .postgres_repository import PostgresConfig

if TYPE_CHECKING:
    from longhao_platform.synthetic_world import SyntheticWorld
    from .synthetic_drill import SyntheticDrills


def _unavailable() -> PlatformError:
    return PlatformError(503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE", retryable=True)


def _digest(material: object) -> str:
    data = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def _insert(db: psycopg.Connection, table: str, **values: object) -> None:
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(*table.split(".")),
        sql.SQL(",").join(map(sql.Identifier, values)),
        sql.SQL(",").join(sql.Placeholder() for _ in values),
    )
    if db.execute(statement, tuple(values.values())).rowcount != 1:
        raise _unavailable()


@dataclass(frozen=True, slots=True)
class DrillPersistenceConfig:
    """Explicit isolated persistence configuration for UC-21-G synthetic recovery drills."""
    postgres: PostgresConfig
    batch_dir: Path


@dataclass(frozen=True, slots=True)
class _Session:
    db: psycopg.Connection
    actor: Principal
    command: Command | None


def _row_to_manifest(row: tuple) -> BatchManifest:
    t_id, p_id, label, datasets, batch_sha, stored_sha, expected_checks, taken_at, synthetic = row
    if not isinstance(expected_checks, dict):
        raise PlatformError(412, "DRILL_PLAN_CHANGED")
    point = RecoveryPoint(t_id, p_id, label, tuple(datasets), batch_sha, taken_at, synthetic)
    manifest = BatchManifest(
        point=point,
        stored_sha256=stored_sha,
        expected_checks=tuple(sorted(expected_checks.items())),
    )
    validate_batch_manifest(t_id, manifest)
    return manifest


class PostgresDrillRepository:
    """Single authoritative PG repository implementing both CommandBus store and DrillAttemptStore."""

    def __init__(self, catalog: EventCatalog, config: PostgresConfig) -> None:
        if (type(config) is not PostgresConfig or not isinstance(config.dsn, str) or not config.dsn.strip()
                or not callable(getattr(config.chain, "lock_prior_hash", None))):
            raise PlatformError(500, "GOVERNANCE_PERSISTENCE_INVALID")
        self.catalog = catalog
        self.config = config
        self._session = ContextVar[_Session | None]("drill_governance_session", default=None)

    @contextmanager
    def _connection(self, tenant: UUID, *, write: bool):
        if not isinstance(tenant, UUID) or not tenant.int:
            raise _unavailable()
        try:
            with psycopg.connect(self.config.dsn, connect_timeout=5) as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED" if write else
                           "SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ ONLY")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL lock_timeout = '10s'")
                if not db.execute("""
                    SELECT NOT rolsuper AND NOT rolbypassrls AND pg_has_role(session_user,'longhao_m14','MEMBER')
                    FROM pg_roles WHERE rolname=session_user
                """).fetchone()[0]:
                    raise _unavailable()
                db.execute("SET LOCAL ROLE longhao_m14")
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
                if not db.execute("""
                    SELECT count(*) = 8 AND bool_and(relforcerowsecurity AND row_security_active(oid))
                      AND (SELECT count(*) = 4 AND bool_and(
                              polname='tenant_isolation' AND polcmd='*' AND polpermissive
                              AND polroles=ARRAY['longhao_m14'::regrole]::oid[]
                              AND pg_get_expr(polqual,polrelid)='(tenant_id = core.current_tenant_id())'
                              AND pg_get_expr(polwithcheck,polrelid)='(tenant_id = core.current_tenant_id())')
                           FROM pg_policy WHERE polrelid IN (
                               'recovery.governance_revision'::regclass,
                               'recovery.drill_batch'::regclass,
                               'recovery.drill_attempt'::regclass,
                               'recovery.drill_report'::regclass))
                      AND (SELECT count(*) = 4 FROM pg_policy WHERE polrelid IN (
                               'recovery.governance_revision'::regclass,
                               'recovery.drill_batch'::regclass,
                               'recovery.drill_attempt'::regclass,
                               'recovery.drill_report'::regclass))
                    FROM pg_class WHERE oid IN (
                        'recovery.governance_revision'::regclass,
                        'recovery.drill_batch'::regclass,
                        'recovery.drill_attempt'::regclass,
                        'recovery.drill_report'::regclass,
                        'core.actor'::regclass,
                        'core.idempotency_record'::regclass,
                        'core.audit_event'::regclass,
                        'core.outbox'::regclass)
                """).fetchone()[0]:
                    raise _unavailable()
                try:
                    yield db
                finally:
                    if db.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
                        raise _unavailable() from None
        except (psycopg.Error, OSError, ValueError):
            raise _unavailable() from None

    @contextmanager
    def scope(self, actor: Principal, command: Command | None = None):
        if self._session.get() is not None:
            raise _unavailable()
        with self._connection(actor.tenant_id, write=command is not None) as db:
            if command is not None:
                for key in (("receipt", actor.actor_id, command.name, command.idempotency_key),
                            ("case", command.aggregate_type, command.aggregate_id)):
                    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                               (json.dumps(["recovery", str(actor.tenant_id), *map(str, key)]),))
            token = self._session.set(_Session(db, actor, command))
            try:
                yield
            finally:
                self._session.reset(token)

    def _current(self, tenant: UUID) -> _Session:
        current = self._session.get()
        if current is None or current.actor.tenant_id != tenant:
            raise _unavailable()
        return current

    def actor_active(self, actor: Principal) -> bool:
        """Check authoritative core.actor status (human, enabled, not departed) on current session."""
        if (type(actor) is not Principal or actor.actor_type != "human" or actor.enabled is not True
                or not isinstance(actor.tenant_id, UUID) or not actor.tenant_id.int
                or not isinstance(actor.actor_id, UUID) or not actor.actor_id.int):
            return False
        session = self._current(actor.tenant_id)
        if session.actor.actor_id != actor.actor_id or session.actor.tenant_id != actor.tenant_id:
            return False
        row = session.db.execute("""
            SELECT 1 FROM core.actor
            WHERE tenant_id=%s AND id=%s AND actor_type='human' AND enabled AND departed_at IS NULL
            LIMIT 1
        """, (actor.tenant_id, actor.actor_id)).fetchone()
        return row is not None

    def committed_version(self, actor: Principal, aggregate: str, uid: UUID) -> int | None:
        session = self._current(actor.tenant_id)
        if session.actor != actor:
            return None
        row = session.db.execute("""
            SELECT COALESCE((SELECT max(version) FROM recovery.governance_revision
                             WHERE tenant_id=%s AND aggregate_type=%s AND aggregate_id=%s), 0)
            FROM core.actor WHERE tenant_id=%s AND id=%s AND actor_type='human' AND enabled AND departed_at IS NULL
        """, (actor.tenant_id, aggregate, uid, actor.tenant_id, actor.actor_id)).fetchone()
        return row[0] if row else None

    def aggregate(self, tenant_id: UUID, aggregate_type: str, aggregate_id: UUID) -> AggregateRecord | None:
        key = (tenant_id, aggregate_type, aggregate_id)
        row = self._current(tenant_id).db.execute("""
            SELECT version, state FROM recovery.governance_revision
            WHERE tenant_id=%s AND aggregate_type=%s AND aggregate_id=%s ORDER BY version DESC LIMIT 1
        """, key).fetchone()
        return AggregateRecord(*key, *row) if row else None

    def cases(self, tenant_id: UUID, aggregate_type: str) -> tuple[UUID, ...]:
        return tuple(row[0] for row in self._current(tenant_id).db.execute(
            "SELECT DISTINCT aggregate_id FROM recovery.governance_revision WHERE tenant_id=%s AND aggregate_type=%s",
            (tenant_id, aggregate_type)).fetchall())

    def has_receipt(self, command: Command, principal: Principal) -> bool:
        session = self._current(principal.tenant_id)
        row = session.db.execute("""
            SELECT 1 FROM core.idempotency_record
            WHERE tenant_id=%s AND actor_id=%s AND operation=%s AND idempotency_key=%s
            LIMIT 1
        """, (principal.tenant_id, principal.actor_id, command.name, command.idempotency_key)).fetchone()
        return row is not None

    def record_denial(self, command: Command, principal: Principal, code: str) -> None:
        with self._connection(principal.tenant_id, write=True) as db:
            self._audit(db, command, principal, "denied", "internal", (code,))

    def _audit(self, db: psycopg.Connection, cmd: Command, actor: Principal, outcome: str,
               classification: str, fields: tuple[str, ...]) -> UUID:
        try:
            prior = self.config.chain.lock_prior_hash(db, actor.tenant_id)
        except Exception:
            raise _unavailable() from None
        audit_id = uuid4()
        material = dict(tenant_id=str(actor.tenant_id), actor_id=str(actor.actor_id), action=cmd.name,
                        resource_type=cmd.aggregate_type, resource_id=str(cmd.aggregate_id),
                        correlation_id=str(cmd.correlation_id), outcome=outcome, classification=classification,
                        occurred_at=utc_now().isoformat().replace("+00:00", "Z"), prior_hash=prior,
                        redacted_changes={key: "changed" for key in fields})
        checksum = _digest({**material, "event_id": str(audit_id)})
        material["redacted_changes"] = Jsonb(material["redacted_changes"])
        _insert(db, "core.audit_event", **material, id=audit_id, event_hash=checksum)
        return audit_id

    def _outbox(self, db: psycopg.Connection, cmd: Command, tenant: UUID, producer: str,
                result: HandlerResult, version: int) -> UUID:
        if (len(result.events) != 1 or result.events[0].event_type != drill.EVENT
                or result.events[0].payload != result.response):
            raise PlatformError(500, "GOVERNANCE_EVENT_INVALID")
        event = result.events[0]
        definition = self.catalog.require(event.event_type, producer=producer, aggregate_type=cmd.aggregate_type)
        event_id = uuid4()
        now = utc_now().isoformat(timespec="microseconds").replace("+00:00", "Z")
        envelope = dict(tenant_id=str(tenant), producer=producer, event_id=str(event_id),
                        event_type=event.event_type, schema_version=definition.schema_version,
                        aggregate_type=cmd.aggregate_type, aggregate_id=str(cmd.aggregate_id),
                        aggregate_version=version, sequence_no=version, idempotency_key=f"recovery:{event_id}",
                        classification=definition.classification, payload_sha256=_digest(event.payload),
                        payload=event.payload, correlation_id=str(cmd.correlation_id),
                        causation_id=str(cmd.causation_id) if cmd.causation_id else None, occurred_at=now, emitted_at=now)
        self.catalog.validate(envelope)
        envelope["payload"] = Jsonb(event.payload)
        _insert(db, "core.outbox", **envelope)
        return event_id

    def execute(self, command: Command, principal: Principal, *, producer: str, handler: Handler) -> CommandResult:
        tenant = principal.tenant_id
        session = self._current(tenant)
        if (command.name != drill.COMMAND or command.aggregate_type != drill.AGGREGATE
                or session.command != command or session.actor.actor_id != principal.actor_id
                or producer != "M14" or principal.actor_type != "human" or principal.enabled is not True):
            raise PlatformError(403, "GOVERNANCE_ACCESS_DENIED")
        if not self.actor_active(principal):
            raise PlatformError(403, "DRILL_ACCESS_DENIED")
        if type(command.expected_version) is not int or command.expected_version < 0:
            raise PlatformError(422, "INVALID_EXPECTED_VERSION")
        if not isinstance(command.idempotency_key, str) or not IDEMPOTENCY_PATTERN.fullmatch(command.idempotency_key):
            raise PlatformError(428, "IDEMPOTENCY_KEY_REQUIRED")
        db = session.db
        fingerprint = command_fingerprint(command)
        uid, kind = command.aggregate_id, command.aggregate_type
        version = command.expected_version + 1
        prior = db.execute("""
            SELECT r.request_sha256, r.response_status, r.redacted_response, r.completed_at,
                   g.aggregate_type, g.aggregate_id, g.version, g.response, g.event_id
            FROM core.idempotency_record r LEFT JOIN recovery.governance_revision g
              ON (g.tenant_id, g.receipt_id) = (r.tenant_id, r.id)
            WHERE r.tenant_id=%s AND r.actor_id=%s AND r.operation=%s AND r.idempotency_key=%s
        """, (tenant, principal.actor_id, command.name, command.idempotency_key)).fetchone()
        if prior:
            saved_hash, status, locator, completed, saved_kind, saved_id, saved_version, response, event_id = prior
            if saved_hash != fingerprint:
                raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
            if (status != 200 or completed is None or (saved_kind, saved_id, saved_version) != (kind, uid, version)
                    or locator != {"aggregate_id": str(uid), "version": version, "event_id": str(event_id)}):
                raise _unavailable()
            return CommandResult(uid, version, response, (event_id,), True)

        row = self.aggregate(tenant, kind, uid)
        if (row.version if row else 0) != command.expected_version:
            raise PlatformError(412, "STALE_AGGREGATE_VERSION")
        result = handler(row.state if row else None, command, principal)
        if not isinstance(result, HandlerResult) or result.classification not in AUDIT_CLASSIFICATIONS:
            raise PlatformError(500, "INVALID_HANDLER_RESULT")
        audit_id = self._audit(db, command, principal, "success", result.classification, result.changed_fields)
        event_id = self._outbox(db, command, tenant, producer, result, version)
        receipt_id = uuid4()
        _insert(db, "core.idempotency_record", tenant_id=tenant, id=receipt_id, actor_id=principal.actor_id,
                operation=command.name, idempotency_key=command.idempotency_key, request_sha256=fingerprint,
                response_status=200, completed_at=utc_now(), expires_at="infinity",
                redacted_response=Jsonb({"aggregate_id": str(uid), "version": version, "event_id": str(event_id)}))
        _insert(db, "recovery.governance_revision", tenant_id=tenant, aggregate_id=uid, aggregate_type=kind,
                version=version, state=Jsonb(result.state), response=Jsonb(result.response), receipt_id=receipt_id,
                audit_id=audit_id, event_id=event_id)
        return CommandResult(uid, version, result.response, (event_id,))

    # ---- DrillAttemptStore (independent short transactions) ---------------

    def save_batch(self, manifest: BatchManifest) -> None:
        if type(manifest) is not BatchManifest or type(manifest.point) is not RecoveryPoint:
            raise PlatformError(412, "DRILL_PLAN_CHANGED")
        expected_map = validate_batch_manifest(manifest.point.tenant_id, manifest)
        point = manifest.point
        with self._connection(point.tenant_id, write=True) as db:
            inserted = db.execute("""
                INSERT INTO recovery.drill_batch
                    (tenant_id, point_id, label, datasets, batch_sha256, stored_sha256,
                     expected_checks, taken_at, synthetic)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, true)
                ON CONFLICT (tenant_id, point_id) DO NOTHING
                RETURNING point_id
            """, (point.tenant_id, point.point_id, point.label, list(point.datasets),
                  point.batch_sha256, manifest.stored_sha256, Jsonb(expected_map), point.taken_at)).fetchone()
            if inserted is None:
                row = db.execute("""
                    SELECT tenant_id, point_id, label, datasets, batch_sha256, stored_sha256,
                           expected_checks, taken_at, synthetic
                    FROM recovery.drill_batch
                    WHERE tenant_id=%s AND point_id=%s
                """, (point.tenant_id, point.point_id)).fetchone()
                if row is None or _row_to_manifest(row) != manifest:
                    raise PlatformError(412, "DRILL_PLAN_CHANGED")

    def list_batches(self, tenant_id: UUID) -> tuple[BatchManifest, ...]:
        if not isinstance(tenant_id, UUID) or not tenant_id.int:
            return ()
        with self._connection(tenant_id, write=False) as db:
            rows = db.execute("""
                SELECT tenant_id, point_id, label, datasets, batch_sha256, stored_sha256,
                       expected_checks, taken_at, synthetic
                FROM recovery.drill_batch
                WHERE tenant_id=%s
                ORDER BY created_at ASC, point_id ASC
            """, (tenant_id,)).fetchall()
        return tuple(_row_to_manifest(row) for row in rows)

    def get_batch(self, tenant_id: UUID, point_id: UUID) -> BatchManifest | None:
        if (not isinstance(tenant_id, UUID) or not tenant_id.int
                or not isinstance(point_id, UUID) or not point_id.int):
            return None
        with self._connection(tenant_id, write=False) as db:
            row = db.execute("""
                SELECT tenant_id, point_id, label, datasets, batch_sha256, stored_sha256,
                       expected_checks, taken_at, synthetic
                FROM recovery.drill_batch
                WHERE tenant_id=%s AND point_id=%s
            """, (tenant_id, point_id)).fetchone()
        return _row_to_manifest(row) if row is not None else None

    def claim_attempt(
        self, tenant_id: UUID, drill_id: UUID, attempt: int, point: RecoveryPoint, started_at: datetime
    ) -> bool:
        validate_attempt_key(tenant_id, drill_id, attempt)
        validate_recovery_point(tenant_id, point)
        if not isinstance(started_at, datetime) or started_at.utcoffset() is None:
            raise PlatformError(422, "DRILL_INPUT_INVALID")
        with self._connection(tenant_id, write=True) as db:
            row = db.execute("""
                INSERT INTO recovery.drill_attempt
                    (tenant_id, drill_id, attempt, point_id, batch_sha256, synthetic, started_at)
                VALUES (%s, %s, %s, %s, %s, true, %s)
                ON CONFLICT (tenant_id, drill_id, attempt) DO NOTHING
                RETURNING attempt
            """, (tenant_id, drill_id, attempt, point.point_id, point.batch_sha256, started_at)).fetchone()
            return row is not None

    def save_report(self, report: Report) -> None:
        payload = report_to_json(report)
        with self._connection(report.tenant_id, write=True) as db:
            claimed = db.execute("""
                SELECT point_id, batch_sha256 FROM recovery.drill_attempt
                WHERE tenant_id=%s AND drill_id=%s AND attempt=%s
            """, (report.tenant_id, report.drill_id, report.attempt)).fetchone()
            if claimed is None or claimed != (report.point_id, report.batch_sha256):
                raise PlatformError(409, "DRILL_ATTEMPT_NOT_CLAIMED")
            inserted = db.execute("""
                INSERT INTO recovery.drill_report
                    (tenant_id, drill_id, attempt, point_id, batch_sha256, synthetic, report)
                VALUES (%s, %s, %s, %s, %s, true, %s)
                ON CONFLICT (tenant_id, drill_id, attempt) DO NOTHING
                RETURNING attempt
            """, (report.tenant_id, report.drill_id, report.attempt, report.point_id,
                  report.batch_sha256, Jsonb(payload))).fetchone()
            if inserted is None:
                raise PlatformError(409, "DRILL_REPORT_ALREADY_RECORDED")

    def get_attempt(self, tenant_id: UUID, drill_id: UUID, attempt: int) -> AttemptRecord | None:
        if (not isinstance(tenant_id, UUID) or not tenant_id.int
                or not isinstance(drill_id, UUID) or not drill_id.int
                or type(attempt) is not int or attempt < 1):
            return None
        with self._connection(tenant_id, write=False) as db:
            row = db.execute("""
                SELECT a.tenant_id, a.drill_id, a.attempt, a.point_id, a.batch_sha256,
                       a.started_at, a.synthetic, r.report
                FROM recovery.drill_attempt a
                LEFT JOIN recovery.drill_report r
                  ON (r.tenant_id, r.drill_id, r.attempt) = (a.tenant_id, a.drill_id, a.attempt)
                WHERE a.tenant_id=%s AND a.drill_id=%s AND a.attempt=%s
            """, (tenant_id, drill_id, attempt)).fetchone()
        if row is None:
            return None
        t_id, d_id, num, p_id, batch_sha, started_at, synthetic, raw_report = row
        parsed = report_from_json(raw_report) if raw_report is not None else None
        return AttemptRecord(t_id, d_id, num, p_id, batch_sha, started_at, synthetic, parsed)

    def get_report(self, tenant_id: UUID, drill_id: UUID, attempt: int) -> Report | None:
        record = self.get_attempt(tenant_id, drill_id, attempt)
        return record.report if record is not None else None


@dataclass(frozen=True, slots=True)
class PersistentDrillAccess:
    """Checks both duty policy and authoritative core.actor enabled/departed state."""
    duties: DrillAccess
    repository: PostgresDrillRepository

    def allowed(self, actor: Principal, uid: UUID, action: str) -> bool:
        if self.duties.allowed(actor, uid, action) is not True:
            return False
        return self.repository.actor_active(actor) is True


def build_persistent_drill_components(
    catalog: EventCatalog,
    world: SyntheticWorld,
    config: DrillPersistenceConfig,
    duties: DrillAccess,
    *,
    targets: Targets | None = None,
) -> tuple[PostgresDrillRepository, CommandBus, SyntheticDrills, PersistentDrillAccess]:
    """Construct one authoritative PG repository wired across bus, source, and actor access."""
    if (type(config) is not DrillPersistenceConfig or type(config.postgres) is not PostgresConfig
            or not isinstance(config.batch_dir, Path)):
        raise PlatformError(500, "GOVERNANCE_PERSISTENCE_INVALID")
    if config.batch_dir.is_symlink():
        raise PlatformError(500, "GOVERNANCE_PERSISTENCE_INVALID")
    config.batch_dir.mkdir(parents=True, exist_ok=True)
    from .synthetic_drill import SyntheticDrills

    repository = PostgresDrillRepository(catalog, config.postgres)
    source = SyntheticDrills(world, targets=targets, attempt_store=repository, batch_dir=config.batch_dir)
    access = PersistentDrillAccess(duties=duties, repository=repository)
    return repository, CommandBus(repository), source, access
