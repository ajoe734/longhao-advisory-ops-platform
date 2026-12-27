"""UC-21-G authoritative PostgreSQL repository for drill revisions, batches, attempts, and reports."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from longhao_platform.store import Handler
from longhao_platform.types import (
    Command, CommandResult, HandlerResult, PlatformError, Principal, utc_now,
)

from . import drill
from .drill_ports import (
    AttemptRecord,
    BatchManifest,
    DrillAccess,
    RecoveryPoint,
    Report,
)
from .drill_repository import (
    report_from_json,
    report_to_json,
    validate_attempt_key,
    validate_batch_manifest,
    validate_recovery_point,
)
from .postgres_repository import PostgresConfig, PostgresRepository, _digest, _insert, _unavailable


@dataclass(frozen=True, slots=True)
class DrillPersistenceConfig:
    """Explicit isolated persistence configuration for UC-21-G synthetic recovery drills."""
    postgres: PostgresConfig
    batch_dir: Path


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


class PostgresDrillRepository(PostgresRepository):
    """One governance journal, extended with independent claims and reports."""

    @contextmanager
    def _connection(self, tenant: UUID, *, write: bool):
        # The shared repository checks the login, role, tenant and the five
        # existing tables. Require exactly one tenant policy on each new table.
        # bool_and skips NULL, so a missing USING or WITH CHECK must fail its own row.
        with super()._connection(tenant, write=write) as db:
            if not db.execute("""
                SELECT count(*) = 3 AND count(DISTINCT c.oid) = 3 AND bool_and((
                    c.relforcerowsecurity AND row_security_active(c.oid)
                    AND p.polname='tenant_isolation' AND p.polcmd='*' AND p.polpermissive
                    AND p.polroles=ARRAY['longhao_m14'::regrole]::oid[]
                    AND pg_get_expr(p.polqual, c.oid)='(tenant_id = core.current_tenant_id())'
                    AND pg_get_expr(p.polwithcheck, c.oid)='(tenant_id = core.current_tenant_id())'
                ) IS TRUE)
                FROM pg_class c JOIN pg_policy p ON p.polrelid=c.oid
                WHERE c.oid IN ('recovery.drill_batch'::regclass,
                                'recovery.drill_attempt'::regclass,
                                'recovery.drill_report'::regclass)
            """).fetchone()[0]:
                raise _unavailable()
            yield db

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
        if command.name != drill.COMMAND or command.aggregate_type != drill.AGGREGATE:
            raise PlatformError(403, "GOVERNANCE_ACCESS_DENIED")
        if not self.actor_active(principal):
            raise PlatformError(403, "DRILL_ACCESS_DENIED")
        return super().execute(command, principal, producer=producer, handler=handler)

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
        session = self._current(tenant_id)
        cmd = session.command
        if (cmd is None or cmd.name != drill.COMMAND or cmd.aggregate_id != drill_id
                or cmd.payload.get("action") != "run" or not self.actor_active(session.actor)):
            raise PlatformError(403, "DRILL_ACCESS_DENIED")
        with self._connection(tenant_id, write=True) as db:
            # Revocation may have committed while we read the batch. Check identity
            # in the claim statement itself, on this independent transaction.
            row = db.execute("""
                INSERT INTO recovery.drill_attempt
                    (tenant_id, drill_id, attempt, point_id, batch_sha256, synthetic, started_at)
                SELECT tenant_id, %s, %s, %s, %s, true, %s FROM core.actor
                WHERE tenant_id=%s AND id=%s AND actor_type='human' AND enabled AND departed_at IS NULL
                ON CONFLICT (tenant_id, drill_id, attempt) DO NOTHING
                RETURNING attempt
            """, (drill_id, attempt, point.point_id, point.batch_sha256, started_at,
                  tenant_id, session.actor.actor_id)).fetchone()
            if row is None and not self.actor_active(session.actor):
                raise PlatformError(403, "DRILL_ACCESS_DENIED")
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
