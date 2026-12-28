"""M14 payable command storage. One service-owned, tenant-scoped transaction per call.

Targets the canonical ``database/migrations/0009_payables.sql`` (DEV-8; formerly the
isolated DEV-4/DEV-6 test-only proposal, now a central migration and grant). Every
method opens and commits its own connection, matching the self-contained shape of
``longhao_platform.store.InMemoryAtomicStore`` -- there is no cross-call session to
share, so ``Payables`` does not need to change how it calls its storage interface,
only which implementation it is given.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
from uuid import UUID, uuid4

import psycopg
from psycopg import errors, sql
from psycopg.types.json import Jsonb

from longhao_platform.contracts import EventCatalog
from longhao_platform.store import AUDIT_CLASSIFICATIONS, IDEMPOTENCY_PATTERN, Handler, command_fingerprint
from longhao_platform.types import AggregateRecord, Command, CommandResult, HandlerResult, PlatformError, Principal, utc_now
from modules.audit.repository import AuditChain

from .domain import AGGREGATE, EVENT


@dataclass(frozen=True, slots=True)
class PostgresConfig:
    dsn: str = field(repr=False)
    chain: AuditChain


def _unavailable() -> PlatformError:
    return PlatformError(503, "PAYABLE_PERSISTENCE_UNAVAILABLE", retryable=True)


def _digest(material) -> str:
    data = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def _insert(db, table: str, **values) -> None:
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(*table.split(".")),
        sql.SQL(",").join(map(sql.Identifier, values)),
        sql.SQL(",").join(sql.Placeholder() for _ in values),
    )
    if db.execute(statement, tuple(values.values())).rowcount != 1:
        raise _unavailable()


class PostgresRepository:
    """The command bus may only run inside the authenticated service entry point.

    ``events`` names the records one instance stores and the event each command must emit.
    modules.finance.postgres_repository adds the records that follow an approved payable.
    """

    events = {AGGREGATE: EVENT}
    tables = ("finance.payable", "finance.payable_history", "core.actor", "core.idempotency_record",
              "core.audit_event", "core.outbox")

    def __init__(self, catalog: EventCatalog, config: PostgresConfig):
        if (type(config) is not PostgresConfig or not isinstance(config.dsn, str) or not config.dsn.strip()
                or not callable(getattr(config.chain, "lock_prior_hash", None))):
            raise PlatformError(500, "PAYABLE_PERSISTENCE_INVALID")
        self.catalog = catalog
        self.config = config
        # The transaction this thread already holds, so that what a command or a view reads belongs to it.
        self._held: ContextVar[tuple[UUID, psycopg.Connection] | None] = ContextVar("m14_payables", default=None)

    @contextmanager
    def snapshot(self, tenant_id: UUID):
        """Every read inside sees the same committed state."""
        with self._reading(tenant_id) as db, self._holding(tenant_id, db):
            yield

    @contextmanager
    def _holding(self, tenant: UUID, db):
        token = self._held.set((tenant, db))
        try:
            yield
        finally:
            self._held.reset(token)

    @contextmanager
    def _reading(self, tenant: UUID):
        held = self._held.get()
        if held is not None and held[0] == tenant:
            yield held[1]
            return
        with self._connection(tenant, write=False) as db:
            yield db

    @contextmanager
    def _connection(self, tenant: UUID, *, write: bool):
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
                    SELECT bool_and(relforcerowsecurity AND row_security_active(oid))
                    FROM unnest(%s::text[]) AS t(name) JOIN pg_class ON oid = t.name::regclass
                """, (list(self.tables),)).fetchone()[0]:
                    raise _unavailable()
                try:
                    yield db
                finally:
                    # A read-only probe never enters a write command. Never let an
                    # aborted transaction look like a clean read or a clean commit.
                    if db.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
                        raise _unavailable() from None
        except (psycopg.Error, OSError, ValueError):
            raise _unavailable() from None

    def _state(self, db, tenant: UUID, kind: str, uid: UUID) -> tuple[dict | None, int]:
        row = db.execute("""
            SELECT p.version, p.created_by, p.purpose, h.status, h.voucher, h.acceptance, h.policy,
                   h.submitted_by, h.approved_by
            FROM finance.payable p JOIN finance.payable_history h
              ON (p.tenant_id,p.id,p.version)=(h.tenant_id,h.payable_id,h.version)
            WHERE p.tenant_id=%s AND p.id=%s
        """, (tenant, uid)).fetchone()
        if row is None:
            return None, 0
        version, created_by, purpose, status, voucher, acceptance, policy, submitted_by, approved_by = row
        reviews = db.execute("""
            SELECT a.version, a.status, a.voucher, a.acceptance, a.policy, a.submitted_by
            FROM finance.payable_history a JOIN finance.payable_history b
              ON (a.tenant_id,a.payable_id,a.version+1)=(b.tenant_id,b.payable_id,b.version)
            WHERE a.tenant_id=%s AND a.payable_id=%s AND b.status='verified'
            ORDER BY a.version
        """, (tenant, uid)).fetchall()
        state = {
            "status": status, "created_by": str(created_by), "purpose": purpose,
            "voucher": voucher, "acceptance": acceptance, "policy": policy,
            "submitted_by": str(submitted_by) if submitted_by else None,
            "approved_by": str(approved_by) if approved_by else None,
            "previous_reviews": [
                {"version": v, "status": s, "voucher": vo, "acceptance": ac, "policy": pol,
                 "submitted_by": str(sb) if sb else None}
                for v, s, vo, ac, pol, sb in reviews
            ],
            "payment_status": "not_initiated", "simulation_only": True,
        }
        return state, version

    def _ids(self, db, tenant: UUID, kind: str) -> list[UUID]:
        return [uid for (uid,) in db.execute(
            "SELECT id FROM finance.payable WHERE tenant_id=%s ORDER BY created_at, id", (tenant,))]

    def aggregate(self, tenant_id: UUID, aggregate_type: str, aggregate_id: UUID) -> AggregateRecord | None:
        if aggregate_type not in self.events:
            return None
        with self._reading(tenant_id) as db:
            state, version = self._state(db, tenant_id, aggregate_type, aggregate_id)
        return AggregateRecord(tenant_id, aggregate_type, aggregate_id, version, state) if state else None

    def rows(self, tenant_id: UUID, kind: str) -> list[AggregateRecord]:
        if kind not in self.events:
            return []
        with self._reading(tenant_id) as db:
            found = [(uid, *self._state(db, tenant_id, kind, uid)) for uid in self._ids(db, tenant_id, kind)]
        return [AggregateRecord(tenant_id, kind, uid, version, state) for uid, state, version in found]

    def record_denial(self, command: Command, principal: Principal, code: str) -> None:
        # A denial must survive rollback of the command it blocked.
        with self._connection(principal.tenant_id, write=True) as db:
            self._audit(db, command, principal, "denied", "internal", (code,), utc_now())

    def _audit(self, db, command: Command, principal: Principal, outcome: str, classification: str,
               changed_fields: tuple[str, ...], now) -> UUID:
        try:
            prior = self.config.chain.lock_prior_hash(db, principal.tenant_id)
        except Exception:
            raise _unavailable() from None
        audit_id = uuid4()
        material = dict(
            tenant_id=str(principal.tenant_id), actor_id=str(principal.actor_id), action=command.name,
            resource_type=command.aggregate_type, resource_id=str(command.aggregate_id),
            correlation_id=str(command.correlation_id), outcome=outcome, classification=classification,
            occurred_at=now.isoformat().replace("+00:00", "Z"), prior_hash=prior,
            redacted_changes={field: "changed" for field in changed_fields},
        )
        checksum = _digest({**material, "event_id": str(audit_id)})
        material["redacted_changes"] = Jsonb(material["redacted_changes"])
        _insert(db, "core.audit_event", **material, id=audit_id, event_hash=checksum)
        return audit_id

    def _outbox(self, db, command: Command, tenant: UUID, producer: str, pending_event, version: int,
                principal: Principal, now) -> UUID:
        definition = self.catalog.require(pending_event.event_type, producer=producer,
                                          aggregate_type=command.aggregate_type)
        event_id = uuid4()
        occurred = now.isoformat(timespec="microseconds").replace("+00:00", "Z")
        # core.outbox is unique on (tenant,producer,idempotency_key). The caller's raw key
        # alone is not: different actors, or the same actor issuing a different operation,
        # may reuse it. Namespace by actor, operation and this aggregate's new version --
        # as a fixed-length digest, since the caller's key may already be up to 128 chars
        # (IDEMPOTENCY_PATTERN) and the envelope's idempotency_key caps at 160.
        key = _digest({"actor_id": str(principal.actor_id), "operation": command.name,
                       "idempotency_key": command.idempotency_key, "version": version})
        envelope = dict(
            tenant_id=str(tenant), producer=producer, event_id=str(event_id), event_type=pending_event.event_type,
            schema_version=definition.schema_version, aggregate_type=command.aggregate_type,
            aggregate_id=str(command.aggregate_id), aggregate_version=version, sequence_no=version,
            idempotency_key=key, classification=definition.classification,
            payload_sha256=_digest(pending_event.payload), payload=pending_event.payload,
            correlation_id=str(command.correlation_id),
            causation_id=str(command.causation_id) if command.causation_id else None,
            occurred_at=occurred, emitted_at=occurred,
        )
        self.catalog.validate(envelope)
        envelope["payload"] = Jsonb(pending_event.payload)
        _insert(db, "core.outbox", **envelope)
        return event_id

    def _write_revision(self, db, command: Command, principal: Principal, version: int, state: dict) -> None:
        tenant, uid = principal.tenant_id, command.aggregate_id
        voucher = state["voucher"]
        if version == 1:
            try:
                # A savepoint so a UniqueViolation here aborts only this statement, not
                # the whole transaction -- otherwise the outer connection is left INERROR
                # and _connection's own finally turns our intended 412 into a 503.
                with db.transaction():
                    if db.execute("""
                        INSERT INTO finance.payable (tenant_id,id,voucher_id,supplier_id,created_by,purpose)
                        VALUES (%s,%s,%s,%s,%s,%s)
                    """, (tenant, uid, UUID(voucher["voucher_id"]), UUID(voucher["supplier_id"]),
                          UUID(state["created_by"]), state["purpose"])).rowcount != 1:
                        raise _unavailable()
            except errors.UniqueViolation:
                # Another connection already claimed this original (or this aggregate id).
                raise PlatformError(412, "STALE_AGGREGATE_VERSION") from None
        elif db.execute("""
            UPDATE finance.payable SET updated_at=clock_timestamp() WHERE tenant_id=%s AND id=%s AND version=%s
        """, (tenant, uid, version - 1)).rowcount != 1:
            raise PlatformError(412, "STALE_AGGREGATE_VERSION")
        _insert(
            db, "finance.payable_history", tenant_id=tenant, payable_id=uid, version=version,
            status=state["status"], voucher=Jsonb(voucher),
            acceptance=Jsonb(state["acceptance"]) if state["acceptance"] is not None else None,
            policy=Jsonb(state["policy"]) if state["policy"] is not None else None,
            submitted_by=UUID(state["submitted_by"]) if state["submitted_by"] else None,
            approved_by=UUID(state["approved_by"]) if state["approved_by"] else None,
        )

    def _lock_scopes(self, kind: str, uid: UUID) -> list[tuple[str, ...]]:
        return [("aggregate", kind, str(uid))]

    def execute(self, command: Command, principal: Principal, *, producer: str, handler: Handler) -> CommandResult:
        tenant = principal.tenant_id
        if type(command.expected_version) is not int or command.expected_version < 0:
            raise PlatformError(422, "INVALID_EXPECTED_VERSION")
        if not isinstance(command.idempotency_key, str) or not IDEMPOTENCY_PATTERN.fullmatch(command.idempotency_key):
            raise PlatformError(428, "IDEMPOTENCY_KEY_REQUIRED")
        fingerprint = command_fingerprint(command)
        uid, kind = command.aggregate_id, command.aggregate_type
        with self._connection(tenant, write=True) as db:
            # Serialize concurrent callers on this exact receipt and on this aggregate,
            # in a fixed order, before reading either. A racing replay of the same key
            # must wait for the winner's commit instead of also running the handler.
            for scope in (("receipt", str(principal.actor_id), command.name, command.idempotency_key),
                          *self._lock_scopes(kind, uid)):
                db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                           (json.dumps(["payables", str(tenant), *scope]),))
            prior = db.execute("""
                SELECT request_sha256, response_status, redacted_response, completed_at
                FROM core.idempotency_record WHERE tenant_id=%s AND actor_id=%s AND operation=%s AND idempotency_key=%s
            """, (tenant, principal.actor_id, command.name, command.idempotency_key)).fetchone()
            if prior is not None:
                saved_hash, status, locator, completed = prior
                if saved_hash != fingerprint:
                    raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
                if status != 200 or completed is None or not isinstance(locator, dict):
                    raise _unavailable()
                return CommandResult(UUID(locator["aggregate_id"]), locator["version"], locator["response"],
                                     (UUID(locator["event_id"]),), True)

            state, current_version = self._state(db, tenant, kind, uid)
            if current_version != command.expected_version:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION",
                                    f"Expected {command.expected_version}; current version is {current_version}.")
            with self._holding(tenant, db):
                result = handler(state, command, principal)
            if not isinstance(result, HandlerResult) or result.classification not in AUDIT_CLASSIFICATIONS:
                raise PlatformError(500, "INVALID_HANDLER_RESULT")
            if len(result.events) != 1 or result.events[0].event_type != self.events.get(kind):
                raise PlatformError(500, "PAYABLE_EVENT_INVALID")
            new_version = current_version + 1
            now = utc_now()
            self._audit(db, command, principal, "success", result.classification, result.changed_fields, now)
            event_id = self._outbox(db, command, tenant, producer, result.events[0], new_version, principal, now)
            response = dict(result.response)
            _insert(
                db, "core.idempotency_record", tenant_id=tenant, id=uuid4(), actor_id=principal.actor_id,
                operation=command.name, idempotency_key=command.idempotency_key, request_sha256=fingerprint,
                response_status=200, completed_at=now, expires_at="infinity",
                redacted_response=Jsonb({"aggregate_id": str(uid), "version": new_version,
                                         "event_id": str(event_id), "response": response}),
            )
            self._write_revision(db, command, principal, new_version, dict(result.state))
            return CommandResult(uid, new_version, response, (event_id,))
