"""People storage on PostgreSQL. Same ``read`` and ``command`` as ``SQLitePeopleRepository``.

Every call opens its own connection, drops to the module role, sets the tenant
for one transaction and closes. There is no process cache and no fallback to
SQLite. Schema: database/proposals/ux-v4/people/001_people_projection.sql.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from functools import partial
import json
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Json

from longhao_platform.types import PlatformError

from .policy import Change, WorkAssignment
from .repository import Projection, Result, _encode

_ROLE = "longhao_m14"
_dumps = partial(json.dumps, default=_encode, ensure_ascii=False)


class PeoplePersistenceUnavailable(PlatformError):
    """Raised instead of driver errors, which can carry DSNs, SQL and row values."""

    def __init__(self) -> None:
        super().__init__(503, "PEOPLE_PERSISTENCE_UNAVAILABLE", "人員資料暫時無法存取，請稍後重試。", retryable=True)


def _require(ok: object) -> None:
    if not ok:
        raise PeoplePersistenceUnavailable()


class PostgresPeopleRepository:
    is_fake = False

    def __init__(self, dsn: str):
        self._dsn = dsn
        # Refuse to mount on a wrong login, role or schema. Tenants are checked per call.
        with self._connection(write=False):
            pass

    @contextmanager
    def _connection(self, *, write: bool) -> Iterator[psycopg.Connection]:
        try:
            with psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5) as db:
                # A writer needs a new snapshot after it has waited for the tenant lock.
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED, " + ("READ WRITE" if write else "READ ONLY"))
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL lock_timeout = '10s'")  # Same wait as the SQLite writer.
                roles = db.execute(
                    "SELECT rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole AS privileged "
                    "FROM pg_roles WHERE rolname IN (session_user, %s)", (_ROLE,),
                ).fetchall()
                _require(len(roles) == 2 and not any(role["privileged"] for role in roles))
                db.execute(f"SET LOCAL ROLE {_ROLE}")
                self._check_schema(db)
                yield db
        except psycopg.Error:
            raise PeoplePersistenceUnavailable() from None

    @staticmethod
    def _check_schema(db: psycopg.Connection) -> None:
        row = db.execute(
            "SELECT count(*) AS isolated FROM pg_class "
            "WHERE oid = ANY(ARRAY['people.projection', 'people.command_event', 'core.tenant']::regclass[]) "
            "AND relforcerowsecurity AND row_security_active(oid) AND has_table_privilege(oid, 'SELECT') "
            "AND (oid = 'core.tenant'::regclass OR has_table_privilege(oid, 'INSERT')) "
            "AND NOT pg_has_role(session_user, relowner, 'MEMBER')"
        ).fetchone()
        _require(row["isolated"] == 3)
        _require(db.execute("SELECT has_table_privilege('people.projection', 'UPDATE') AS ok").fetchone()["ok"])

    @contextmanager
    def _tenant(self, tenant: str, *, write: bool) -> Iterator[psycopg.Connection]:
        with self._connection(write=write) as db:
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
            yield db

    def read(self, tenant: str) -> Projection:
        with self._tenant(tenant, write=False) as db:
            return self._load(db, tenant)[1]

    def command(
        self, tenant: str, actor: str, operation: str, key: str, digest: str, at: datetime,
        apply: Callable[[Projection], Result],
    ) -> Result:
        with self._tenant(tenant, write=True) as db:
            # Also serializes a tenant's first command, when there is no row to lock yet.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('people:' || %s::uuid::text, 0))", (tenant,))
            receipt = db.execute(
                "SELECT request_sha256, response, response_revision FROM people.command_event "
                "WHERE tenant_id = %s AND actor_id = %s AND operation = %s AND idempotency_key = %s",
                (tenant, actor, operation, key),
            ).fetchone()
            if receipt:
                if receipt["request_sha256"] != digest:
                    raise PlatformError(409, "PEOPLE_IDEMPOTENCY_CONFLICT", "此重送識別碼已用於其他內容。")
                return Result(receipt["response"], receipt["response_revision"], replayed=True)
            revision, projection = self._load(db, tenant)
            result = apply(projection)
            if operation == "change_work":
                resource = result.body["report_version_id"]
                event_type = "people.work_" + result.body["history"][-1]["action"]
            else:
                resource = result.body["id"]
                event_type = "people.change_" + result.body["state"]
            payload = Json(asdict(projection), dumps=_dumps)
            if revision is None:
                db.execute("INSERT INTO people.projection(tenant_id, revision, payload) VALUES (%s, 1, %s)",
                           (tenant, payload))
            else:
                stored = db.execute(
                    "UPDATE people.projection SET revision = revision + 1, payload = %s "
                    "WHERE tenant_id = %s AND revision = %s", (payload, tenant, revision),
                )
                _require(stored.rowcount == 1)
            db.execute(
                "INSERT INTO people.command_event(tenant_id, event_id, projection_revision, actor_id, operation, "
                "idempotency_key, request_sha256, resource_id, event_type, occurred_at, response_revision, response) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (tenant, uuid4(), (revision or 0) + 1, actor, operation, key, digest, resource, event_type, at,
                 result.revision, Json(result.body, dumps=_dumps)),
            )
        return result

    @staticmethod
    def _load(db: psycopg.Connection, tenant: str) -> tuple[int | None, Projection]:
        row = db.execute(
            "SELECT p.revision, p.payload, (SELECT max(e.projection_revision) FROM people.command_event e "
            "WHERE e.tenant_id = t.id) AS latest "
            "FROM core.tenant t LEFT JOIN people.projection p ON p.tenant_id = t.id WHERE t.id = %s", (tenant,),
        ).fetchone()
        # An unknown tenant, or a projection that does not match its evidence,
        # must not look like a new tenant. That would restore revoked duties.
        _require(row and row["revision"] == row["latest"])
        if row["revision"] is None:
            return None, Projection()
        document = row["payload"]
        changes = {}
        for key, value in document["changes"].items():
            for name in ("effective_at", "proposed_at", "decided_at"):
                if value[name] is not None:
                    value[name] = datetime.fromisoformat(value[name])
            changes[key] = Change(**value)
        work = {key: WorkAssignment(**{**value, "recusals": set(value["recusals"])})
                for key, value in document["work"].items()}
        return row["revision"], Projection(changes, document["revisions"], work)
