"""UC-21 governance storage. A service call owns one tenant-scoped transaction."""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from longhao_platform.contracts import EventCatalog
from longhao_platform.store import AUDIT_CLASSIFICATIONS, IDEMPOTENCY_PATTERN, Handler, command_fingerprint
from longhao_platform.types import (
    AggregateRecord, Command, CommandResult, HandlerResult, PlatformError, Principal, utc_now,
)
from modules.audit.repository import AuditChain

from . import privacy, security_incident, vendor

_EVENTS = {module.AGGREGATE: module.EVENT for module in (security_incident, privacy, vendor)}


@dataclass(frozen=True, slots=True)
class PostgresConfig:
    dsn: str = field(repr=False)
    chain: AuditChain


def _unavailable():
    return PlatformError(503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE", retryable=True)


def _digest(material):
    data = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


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
    """The command bus may only run inside the authenticated service entry point."""

    def __init__(self, catalog: EventCatalog, config: PostgresConfig):
        if (type(config) is not PostgresConfig or not isinstance(config.dsn, str) or not config.dsn.strip()
                or not callable(getattr(config.chain, "lock_prior_hash", None))):
            raise PlatformError(500, "GOVERNANCE_PERSISTENCE_INVALID")
        self.catalog = catalog
        self.config = config
        self._session = ContextVar[_Session | None]("governance_session", default=None)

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
                # Active RLS alone also describes a policy for the wrong role.
                # A hidden ledger must never look like a new case at version zero.
                if not db.execute("""
                    SELECT count(*) = 5 AND bool_and(relforcerowsecurity AND row_security_active(oid))
                      AND (SELECT count(*) = 1 AND bool_and(
                              polcmd='*' AND polpermissive AND polroles=ARRAY['longhao_m14'::regrole]::oid[]
                              AND pg_get_expr(polqual,polrelid)='(tenant_id = core.current_tenant_id())'
                              AND pg_get_expr(polwithcheck,polrelid)='(tenant_id = core.current_tenant_id())')
                           FROM pg_policy WHERE polrelid='recovery.governance_revision'::regclass)
                    FROM pg_class WHERE oid IN (
                        'recovery.governance_revision'::regclass, 'core.actor'::regclass,
                        'core.idempotency_record'::regclass, 'core.audit_event'::regclass, 'core.outbox'::regclass)
                """).fetchone()[0]:
                    raise _unavailable()
                try:
                    yield db
                finally:
                    # The access ports deliberately turn lookup exceptions into a
                    # denial. Never let an aborted transaction look like a clean read.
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
                # Serialize even absent receipts and v0 cases. Take locks in a fixed
                # order before the first grant check, including historical replays.
                for key in (("receipt", actor.actor_id, command.name, command.idempotency_key),
                            ("case", command.aggregate_type, command.aggregate_id)):
                    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                               (json.dumps(["recovery", str(actor.tenant_id), *map(str, key)]),))
            token = self._session.set(_Session(db, actor, command))
            try:
                yield
            finally:
                self._session.reset(token)

    def _current(self, tenant):
        current = self._session.get()
        if current is None or current.actor.tenant_id != tenant:
            raise _unavailable()
        return current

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
            SELECT version,state FROM recovery.governance_revision
            WHERE tenant_id=%s AND aggregate_type=%s AND aggregate_id=%s ORDER BY version DESC LIMIT 1
        """, key).fetchone()
        return AggregateRecord(*key, *row) if row else None

    def cases(self, tenant_id: UUID, aggregate_type: str) -> tuple[UUID, ...]:
        return tuple(row[0] for row in self._current(tenant_id).db.execute(
            "SELECT DISTINCT aggregate_id FROM recovery.governance_revision WHERE tenant_id=%s AND aggregate_type=%s",
            (tenant_id, aggregate_type)).fetchall())

    def open_vendor_case(self, scope: vendor.VendorScope) -> UUID | None:
        session = self._current(scope.tenant_id)
        service = str(scope.vendor_id), str(scope.service_id)
        if session.command is not None:
            # Two new cases share no case lock. Take this one after the receipt and
            # case locks, so the later writer reads what the earlier one committed.
            session.db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                               (json.dumps(["recovery", str(scope.tenant_id), "vendor_service", *service]),))
        row = session.db.execute("""
            SELECT aggregate_id FROM (
                SELECT DISTINCT ON (aggregate_id) aggregate_id, state FROM recovery.governance_revision
                WHERE tenant_id=%s AND aggregate_type=%s AND aggregate_id<>%s ORDER BY aggregate_id, version DESC
            ) latest
            WHERE state->>'status' <> 'exited' AND state#>>'{revisions,0,scope,vendor_id}' = %s
              AND state#>>'{revisions,0,scope,service_id}' = %s
            LIMIT 1
        """, (scope.tenant_id, vendor.AGGREGATE, scope.engagement_id, *service)).fetchone()
        return row[0] if row else None

    def record_denial(self, command: Command, principal: Principal, code: str) -> None:
        # A denial must survive rollback of the failed command.
        with self._connection(principal.tenant_id, write=True) as db:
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

    def _outbox(self, db, cmd, tenant, producer, result, version):
        if (len(result.events) != 1 or result.events[0].event_type != _EVENTS[cmd.aggregate_type]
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
        if (session.command != command or session.actor.actor_id != principal.actor_id or producer != "M14"
                or principal.actor_type != "human" or principal.enabled is not True):
            raise PlatformError(403, "GOVERNANCE_ACCESS_DENIED")
        if type(command.expected_version) is not int or command.expected_version < 0:
            raise PlatformError(422, "INVALID_EXPECTED_VERSION")
        if not isinstance(command.idempotency_key, str) or not IDEMPOTENCY_PATTERN.fullmatch(command.idempotency_key):
            raise PlatformError(428, "IDEMPOTENCY_KEY_REQUIRED")
        db = session.db
        fingerprint = command_fingerprint(command)
        uid, kind = command.aggregate_id, command.aggregate_type
        version = command.expected_version + 1
        prior = db.execute("""
            SELECT r.request_sha256,r.response_status,r.redacted_response,r.completed_at,
                   g.aggregate_type,g.aggregate_id,g.version,g.response,g.event_id
            FROM core.idempotency_record r LEFT JOIN recovery.governance_revision g
              ON (g.tenant_id,g.receipt_id)=(r.tenant_id,r.id)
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
