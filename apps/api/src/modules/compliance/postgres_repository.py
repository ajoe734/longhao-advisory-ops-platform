"""UC-18 append-only command revisions and core evidence in one transaction."""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from longhao_platform.bus import CommandBus
from longhao_platform.contracts import EventCatalog
from longhao_platform.store import AUDIT_CLASSIFICATIONS, Handler, command_fingerprint
from longhao_platform.types import (
    AggregateRecord, Command, CommandResult, HandlerResult, PlatformError, Principal, utc_now,
)

from .repository import PostgresConfig
from .service import CREATE, MATERIAL, POLICY, _digest, response_status
from .usage_review import STATE_FIELDS


def _unavailable():
    return PlatformError(503, "COMPLIANCE_PERSISTENCE_UNAVAILABLE", retryable=True)


def _insert(db, table, **values):
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(*table.split(".")),
        sql.SQL(",").join(map(sql.Identifier, values)),
        sql.SQL(",").join(sql.Placeholder() for _ in values),
    )
    if db.execute(statement, tuple(values.values())).rowcount != 1:
        raise _unavailable()


@dataclass(frozen=True, slots=True)
class _Session:
    db: psycopg.Connection
    actor: Principal
    command: Command | None


class PostgresRepository:
    def __init__(self, catalog: EventCatalog, config: PostgresConfig):
        if (not isinstance(config, PostgresConfig) or not isinstance(config.dsn, str) or not config.dsn.strip()
                or not callable(getattr(config.chain, "lock_prior_hash", None))):
            raise PlatformError(500, "COMPLIANCE_PERSISTENCE_INVALID")
        self.catalog = catalog
        self.config = config
        self.bus = CommandBus(self)
        self._session = ContextVar[_Session | None]("compliance_session", default=None)

    @contextmanager
    def _connection(self, tenant, *, write):
        if not isinstance(tenant, UUID) or not tenant.int:
            raise _unavailable()
        try:
            with psycopg.connect(self.config.dsn, connect_timeout=5) as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED" if write else
                           "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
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
                    SELECT count(*)=5 AND bool_and(relforcerowsecurity AND row_security_active(oid))
                    FROM pg_class WHERE oid IN (
                        'compliance.command_revision'::regclass, 'core.actor'::regclass,
                        'core.idempotency_record'::regclass, 'core.audit_event'::regclass, 'core.outbox'::regclass)
                """).fetchone()[0]:
                    raise _unavailable()
                yield db
                if db.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
                    raise _unavailable()
        except (psycopg.Error, OSError, ValueError):
            raise _unavailable() from None

    @staticmethod
    def _lock(db, actor, cmd):
        # Absent keys and v0 aggregates cannot be row-locked. Policy writers
        # exclude material handlers freezing references to the current board.
        def acquire(*parts, shared=False):
            key = json.dumps(["compliance", str(actor.tenant_id), *map(str, parts)])
            db.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s,0))" if shared else
                       "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))

        acquire("receipt", actor.actor_id, cmd.name, cmd.idempotency_key)
        acquire(POLICY, shared=cmd.aggregate_type == MATERIAL)
        if cmd.aggregate_type == MATERIAL:
            acquire(MATERIAL, cmd.aggregate_id)

    @contextmanager
    def scope(self, actor: Principal, command: Command | None = None):
        if not actor.enabled or actor.actor_type != "human":
            raise PlatformError(403, "AUTHORIZATION_DENIED")
        if self._session.get() is not None:
            raise _unavailable()
        with self._connection(actor.tenant_id, write=command is not None) as db:
            if command is not None:
                self._lock(db, actor, command)
            if not db.execute("""
                SELECT 1 FROM core.actor WHERE tenant_id=%s AND id=%s
                    AND actor_type='human' AND enabled AND departed_at IS NULL
            """, (actor.tenant_id, actor.actor_id)).fetchone():
                raise PlatformError(403, "AUTHORIZATION_DENIED")
            token = self._session.set(_Session(db, actor, command))
            try:
                yield
            finally:
                self._session.reset(token)

    def _current(self, tenant):
        session = self._session.get()
        if session is None or session.actor.tenant_id != tenant:
            raise _unavailable()
        return session

    def aggregate(self, tenant, kind, uid):
        row = self._current(tenant).db.execute("""
            SELECT version,state FROM compliance.command_revision
            WHERE tenant_id=%s AND aggregate_type=%s AND aggregate_id=%s ORDER BY version DESC LIMIT 1
        """, (tenant, kind, uid)).fetchone()
        return AggregateRecord(tenant, kind, uid, *row) if row else None

    def materials(self, tenant, cursor, limit):
        db = self._current(tenant).db
        start = 0
        if cursor is not None:
            row = db.execute("""
                SELECT ordinal FROM compliance.command_revision WHERE tenant_id=%s
                  AND aggregate_type='compliance_material' AND aggregate_id=%s AND version=1
            """, (tenant, cursor)).fetchone()
            if not row:
                raise PlatformError(422, "COMPLIANCE_CURSOR_INVALID")
            start = row[0]
        rows = db.execute("""
            SELECT (SELECT state FROM compliance.command_revision AS latest
                    WHERE latest.tenant_id=first.tenant_id AND latest.aggregate_type=first.aggregate_type
                      AND latest.aggregate_id=first.aggregate_id ORDER BY latest.version DESC LIMIT 1)
            FROM compliance.command_revision AS first
            WHERE tenant_id=%s AND aggregate_type='compliance_material' AND version=1 AND ordinal>%s
            ORDER BY ordinal LIMIT %s
        """, (tenant, start, limit)).fetchall()
        return [row[0] for row in rows]

    def receipt(self, command, principal, *, aggregate_predicate):
        session = self._current(principal.tenant_id)
        if session.actor != principal or session.command is not None:
            raise _unavailable()
        if not aggregate_predicate(self.aggregate(principal.tenant_id, command.aggregate_type, command.aggregate_id)):
            return None
        try:
            fingerprint = command_fingerprint(command)
        except (PlatformError, RecursionError):
            return None
        return self._prior(session.db, command, principal, fingerprint, lookup=True)

    @staticmethod
    def _prior(db, cmd, actor, fingerprint, *, lookup):
        row = db.execute("""
            SELECT r.request_sha256,r.response_status,r.redacted_response,
                   r.completed_at IS NOT NULL AND r.expires_at>clock_timestamp(),
                   v.aggregate_type,v.aggregate_id,v.version,v.state,v.projection,o.event_id
            FROM core.idempotency_record r
            LEFT JOIN compliance.command_revision v ON (v.tenant_id,v.receipt_id)=(r.tenant_id,r.id)
            LEFT JOIN core.outbox o ON (o.tenant_id,o.event_id)=(v.tenant_id,v.event_id)
                AND o.producer='M14' AND o.aggregate_type=v.aggregate_type
                AND o.aggregate_id=v.aggregate_id AND o.aggregate_version=v.version AND o.sequence_no=v.version
            WHERE r.tenant_id=%s AND r.actor_id=%s AND r.operation=%s AND r.idempotency_key=%s
        """, (actor.tenant_id, actor.actor_id, cmd.name, cmd.idempotency_key)).fetchone()
        if not row:
            return None
        saved, status, locator, valid, kind, uid, version, state, projection, event = row
        if saved != fingerprint:
            if lookup:
                return None
            raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
        if (valid and event and status == response_status(cmd.name)
                and (kind, uid, version) == (cmd.aggregate_type, cmd.aggregate_id, cmd.expected_version + 1)
                and not state.keys() & projection.keys()):
            response = {**_published(state), **projection}
            if locator == _locator(cmd, actor, fingerprint, version, event, response):
                return CommandResult(uid, version, response, (event,), True)
        # An incomplete/expired receipt is neither proof nor permission to rerun.
        if lookup:
            return None
        raise _unavailable()

    def record_denial(self, command, principal, code):
        # The failed business transaction has already rolled back.
        with self._connection(principal.tenant_id, write=True) as db:
            if db.execute("SELECT 1 FROM core.actor WHERE tenant_id=%s AND id=%s",
                          (principal.tenant_id, principal.actor_id)).fetchone():
                self._audit(db, command, principal, "denied", "internal", (code,))

    def _audit(self, db, cmd, actor, outcome, classification, fields):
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

    def _outbox(self, db, cmd, tenant, producer, event, version):
        definition = self.catalog.require(event.event_type, producer=producer, aggregate_type=cmd.aggregate_type)
        event_id = uuid4()
        now = utc_now().isoformat(timespec="microseconds").replace("+00:00", "Z")
        envelope = dict(tenant_id=str(tenant), producer=producer, event_id=str(event_id),
                        event_type=event.event_type, schema_version=definition.schema_version,
                        aggregate_type=cmd.aggregate_type, aggregate_id=str(cmd.aggregate_id),
                        aggregate_version=version, sequence_no=version, idempotency_key=f"compliance:{event_id}",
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
        if session.command != command or session.actor != principal or producer != "M14":
            raise _unavailable()
        db = session.db
        fingerprint = command_fingerprint(command)
        prior = self._prior(db, command, principal, fingerprint, lookup=False)
        if prior is not None:
            return prior
        uid, kind = command.aggregate_id, command.aggregate_type
        current = self.aggregate(tenant, kind, uid)
        if current is None and kind == MATERIAL and command.name != f"m14.{CREATE}":
            raise PlatformError(404, "COMPLIANCE_MATERIAL_NOT_FOUND")
        current_version = current.version if current else 0
        if current_version != command.expected_version:
            raise PlatformError(412, "STALE_AGGREGATE_VERSION",
                                f"Expected {command.expected_version}; current version is {current_version}.")
        result = handler(current.state if current else None, command, principal)
        if (not isinstance(result, HandlerResult) or result.classification not in AUDIT_CLASSIFICATIONS
                or len(result.events) != 1 or not STATE_FIELDS.isdisjoint(result.response)
                or not _published(result.state).items() <= result.response.items()):
            raise PlatformError(500, "INVALID_HANDLER_RESULT")
        version = command.expected_version + 1
        projection = {k: v for k, v in result.response.items() if k not in result.state}
        audit_id = self._audit(db, command, principal, "success", result.classification, result.changed_fields)
        event_id = self._outbox(db, command, tenant, producer, result.events[0], version)
        receipt_id = uuid4()
        _insert(db, "core.idempotency_record", tenant_id=tenant, id=receipt_id, actor_id=principal.actor_id,
                operation=command.name, idempotency_key=command.idempotency_key, request_sha256=fingerprint,
                response_status=response_status(command.name), completed_at=utc_now(), expires_at="infinity",
                redacted_response=Jsonb(_locator(command, principal, fingerprint, version, event_id, result.response)))
        _insert(db, "compliance.command_revision", tenant_id=tenant, aggregate_type=kind, aggregate_id=uid,
                version=version, state=Jsonb(result.state), projection=Jsonb(projection),
                receipt_id=receipt_id, audit_id=audit_id, event_id=event_id)
        return CommandResult(uid, version, result.response, (event_id,))


def _published(state):
    # Usage reviews are stored with the material but have no published field.
    return {k: v for k, v in state.items() if k not in STATE_FIELDS}


def _locator(cmd, actor, fingerprint, version, event_id, response):
    binding = dict(tenant_id=str(actor.tenant_id), actor_id=str(actor.actor_id), operation=cmd.name,
                   key=cmd.idempotency_key, fingerprint=fingerprint, response=response)
    return dict(aggregate_type=cmd.aggregate_type, aggregate_id=str(cmd.aggregate_id), version=version,
                event_id=str(event_id), snapshot_sha256=_digest(binding))
