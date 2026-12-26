"""UC-13-A service plan storage port and its PostgreSQL 16+ adapter.

plans.py owns every rule. Before storing a state, this module runs the named Plan
command again on the stored one and refuses anything that differs.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256
import json
import re
from typing import Protocol
from uuid import UUID, uuid4

import psycopg
from psycopg.errors import DeadlockDetected, SerializationFailure

from longhao_platform.types import Command, CommandResult, PlatformError, Principal

from .plans import CostItem, Plan, PlanRelease, PlanTerms, PlanVersion, VerifiedBasis, VerifiedDecision
from .postgres_repository import AuditChain
from .repository import _StaleSnapshot
from .repository import _json


# The database checks the same names. A command name is also its idempotency scope.
_DECISIONS = {"decide_service_plan": ("approve", "return"), "suspend_service_plan": ("suspend",),
              "resume_service_plan": ("resume",)}
PLAN_OPERATIONS = ("create_service_plan", "edit_service_plan", "revise_service_plan", "submit_service_plan",
                   *_DECISIONS)
_TIMES = {"effective_from", "valid_until", "created_at", "updated_at", "submitted_at", "decided_at"}


@dataclass(frozen=True, slots=True)
class PlanChange:
    """Who changed the plan, and the decision evidence if the change was a decision."""

    aggregate_version: int
    number: int
    operation: str
    actor_id: UUID
    evidence_id: str | None
    occurred_at: datetime


class PlanReader(Protocol):
    def load(self, version: int | None = None) -> Plan | None:
        """The plan as it stood at one aggregate version, by default the latest."""
        ...

    def history(self) -> tuple[PlanChange, ...]: ...


class PlanTransaction(PlanReader, Protocol):
    """Authorize against load() first, then replay(), then save() what the Plan command returned."""

    def replay(self) -> CommandResult | None:
        """Reserve the tenant key, or return its original receipt."""
        ...

    def save(self, plan: Plan, status: str) -> CommandResult: ...


class PlanRepository(Protocol):
    def read(self, principal: Principal, plan_id: UUID) -> AbstractContextManager[PlanReader]: ...

    def write(self, principal: Principal, cmd: Command,
              apply: Callable[[PlanTransaction], CommandResult]) -> CommandResult:
        """Run the entire authorized decision again on a retry. Return only after commit."""
        ...


def _unavailable() -> PlatformError:
    return PlatformError(503, "PLAN_PERSISTENCE_UNAVAILABLE", retryable=True)


def _decisions(plan: Plan) -> tuple[VerifiedDecision, ...]:
    return (*(r.review for r in plan.releases if r.review), *plan.controls)


def _restore(document: str) -> Plan:
    def instants(pairs):
        return {k: datetime.fromisoformat(v) if k in _TIMES and v is not None else v for k, v in pairs}

    def release(row: dict) -> PlanRelease:
        v, terms, review = row["snapshot"], row["snapshot"]["terms"], row["review"]
        return PlanRelease(**{
            **row, "review": review and VerifiedDecision(**review),
            "snapshot": PlanVersion(**{
                **v, "makers": tuple(v["makers"]), "bases": tuple(VerifiedBasis(**b) for b in v["bases"]),
                "terms": PlanTerms(**{**terms, "costs": tuple(CostItem(**c) for c in terms["costs"])}),
            }),
        })

    state = json.loads(document, object_pairs_hook=instants)
    return Plan(**{**state, "releases": tuple(map(release, state["releases"])),
                   "controls": tuple(VerifiedDecision(**c) for c in state["controls"])})


class PostgresPlanRepository:
    def __init__(self, dsn: str, *, audit_chain: AuditChain):
        if not dsn.strip() or not callable(getattr(audit_chain, "lock_prior_hash", None)):
            raise ValueError("M02 connection and transactional audit chain required")
        self._dsn = dsn
        self._audit_chain = audit_chain
        # Refuse to start on the wrong login. Every later transaction checks again.
        try:
            with self._session(write=False):
                pass
        except psycopg.Error:
            raise _unavailable() from None

    @contextmanager
    def _session(self, *, write: bool) -> Iterator[psycopg.Connection]:
        # Close even when COMMIT raises, before write() retries or reports failure.
        with closing(psycopg.connect(self._dsn, connect_timeout=5)) as db, db.transaction():
            if write:
                db.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
            else:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            db.execute("SET LOCAL search_path = pg_catalog")
            db.execute("SET LOCAL lock_timeout = '10s'")
            allowed = db.execute("""
                SELECT NOT rolsuper AND NOT rolbypassrls AND pg_has_role(session_user,'longhao_m02','MEMBER')
                FROM pg_roles WHERE rolname = session_user
            """).fetchone()
            if not allowed or not allowed[0]:
                raise _unavailable()
            db.execute("SET LOCAL ROLE longhao_m02")
            # TRUNCATE would bypass the append-only row triggers, and an owner could drop them.
            if not db.execute("""
                SELECT bool_and(c.relforcerowsecurity AND row_security_active(c.oid)
                    AND NOT pg_has_role(session_user, c.relowner, 'MEMBER')
                    AND NOT has_table_privilege(c.oid, t.refused)
                    AND (SELECT bool_and(has_any_column_privilege(c.oid, p)) FROM unnest(t.needed) p))
                FROM (VALUES
                    ('contract.service_plan', ARRAY['SELECT','INSERT','UPDATE'], 'DELETE,TRUNCATE'),
                    ('contract.service_plan_history', ARRAY['SELECT','INSERT'], 'UPDATE,DELETE,TRUNCATE'),
                    ('contract.service_plan_version', ARRAY['SELECT','INSERT'], 'UPDATE,DELETE,TRUNCATE'),
                    ('contract.service_plan_decision', ARRAY['SELECT','INSERT'], 'UPDATE,DELETE,TRUNCATE'),
                    ('core.idempotency_record', ARRAY['SELECT','INSERT','UPDATE'], 'DELETE,TRUNCATE'),
                    ('core.audit_event', ARRAY['INSERT'], 'SELECT,UPDATE,DELETE,TRUNCATE'),
                    ('core.outbox', ARRAY['INSERT'], 'DELETE,TRUNCATE')
                ) AS t(name, needed, refused) JOIN pg_class c ON c.oid = t.name::regclass
            """).fetchone()[0]:
                raise _unavailable()
            yield db

    @contextmanager
    def read(self, principal: Principal, plan_id: UUID) -> Iterator[PlanReader]:
        try:
            with self._session(write=False) as db:
                yield _Reader(db, principal, plan_id)
        except psycopg.Error:
            raise _unavailable() from None

    def write(self, principal: Principal, cmd: Command,
              apply: Callable[[PlanTransaction], CommandResult]) -> CommandResult:
        if cmd.name not in PLAN_OPERATIONS or cmd.aggregate_type != "service_plan":
            raise PlatformError(404, "COMMAND_NOT_REGISTERED")
        for _ in range(3):
            try:
                with self._session(write=True) as db:
                    result = apply(_Transaction(db, principal, cmd, self._audit_chain))
                return result
            except (SerializationFailure, DeadlockDetected, _StaleSnapshot):
                # The transaction has rolled back and its connection is closed.
                # Re-run live scope and evidence checks with the original key.
                continue
            except (psycopg.DataError, UnicodeEncodeError):
                # A NUL or a lone surrogate passes the text rules but has no stored form.
                raise PlatformError(422, "PLAN_CONTENT_NOT_STORABLE") from None
            except psycopg.Error:
                # Unknown commit outcome: the caller can retry only the original key.
                raise _unavailable() from None
        raise _unavailable()


class _Reader:
    def __init__(self, db: psycopg.Connection, principal: Principal, plan_id: UUID):
        self.db = db
        self.tenant = principal.tenant_id
        self.actor = principal.actor_id
        self.plan_id = plan_id
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (str(self.tenant),))

    def load(self, version: int | None = None) -> Plan | None:
        row = self.db.execute("""
            SELECT h.state::text, h.aggregate_version, h.digest,
                ARRAY(SELECT v.digest::text FROM contract.service_plan_version v
                      WHERE (v.tenant_id,v.plan_id) = (h.tenant_id,h.plan_id)
                        AND v.aggregate_version <= h.aggregate_version ORDER BY v.number),
                ARRAY(SELECT ARRAY[d.evidence_id, d.version_digest::text, d.action]
                      FROM contract.service_plan_decision d
                      WHERE (d.tenant_id,d.plan_id) = (h.tenant_id,h.plan_id)
                        AND d.aggregate_version <= h.aggregate_version)
            FROM contract.service_plan p JOIN contract.service_plan_history h
              ON (h.tenant_id,h.plan_id) = (p.tenant_id,p.id)
            WHERE p.tenant_id=%s AND p.id=%s AND h.aggregate_version=coalesce(%s, p.version)
        """, (self.tenant, self.plan_id, version)).fetchone()
        if not row:
            return None
        try:
            plan = _restore(row[0])
        except (KeyError, TypeError, ValueError):
            raise _unavailable() from None
        # Plan cannot tell a spliced decision from a recorded one. The append-only rows can.
        frozen = [r.snapshot.digest for r in plan.releases if r.submitted_at]
        decided = sorted([d.evidence_id, d.version_digest, d.action] for d in _decisions(plan))
        if (plan.version, plan.releases[-1].snapshot.digest, frozen, decided) != (*row[1:4], sorted(row[4])):
            raise _unavailable()
        return plan

    def history(self) -> tuple[PlanChange, ...]:
        return tuple(PlanChange(*row) for row in self.db.execute("""
            SELECT h.aggregate_version, h.number, h.operation, h.actor_id, d.evidence_id, h.occurred_at
            FROM contract.service_plan_history h LEFT JOIN contract.service_plan_decision d
              ON (d.tenant_id,d.plan_id,d.aggregate_version) = (h.tenant_id,h.plan_id,h.aggregate_version)
            WHERE h.tenant_id=%s AND h.plan_id=%s ORDER BY h.aggregate_version
        """, (self.tenant, self.plan_id)))


class _Transaction(_Reader):
    def __init__(self, db: psycopg.Connection, principal: Principal, cmd: Command, audit_chain: AuditChain):
        super().__init__(db, principal, cmd.aggregate_id)
        self.cmd = cmd
        self.audit_chain = audit_chain
        # Tenant + key is unique across plan commands. Bind the actor and operation as well
        # as the original version and content, never the tracing metadata.
        self.fingerprint = sha256(_json({
            "actor": str(self.actor), "name": cmd.name, "aggregate_type": cmd.aggregate_type,
            "aggregate_id": str(cmd.aggregate_id), "expected_version": cmd.expected_version,
            "payload": dict(cmd.payload),
        }).encode()).hexdigest()

    def replay(self) -> CommandResult | None:
        # Reserve the key before locking the plan. Both the core actor/operation key
        # and the plan tenant key can collide, so name neither as the only target.
        cmd = self.cmd
        inserted = self.db.execute("""
            INSERT INTO core.idempotency_record
                (tenant_id, actor_id, operation, idempotency_key, request_sha256, expires_at)
            VALUES (%s,%s,%s,%s,%s,'infinity')
            ON CONFLICT DO NOTHING
        """, (self.tenant, self.actor, cmd.name, cmd.idempotency_key, self.fingerprint))
        if inserted.rowcount == 1:
            row = self.db.execute("""
                SELECT version FROM contract.service_plan WHERE tenant_id=%s AND id=%s FOR UPDATE
            """, (self.tenant, self.plan_id)).fetchone()
            if (row[0] if row else 0) != cmd.expected_version:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION")
            return None
        previous = self.db.execute("""
            SELECT request_sha256, redacted_response, completed_at FROM core.idempotency_record
            WHERE tenant_id=%s AND idempotency_key=%s AND operation = ANY(%s)
        """, (self.tenant, cmd.idempotency_key, list(PLAN_OPERATIONS))).fetchone()
        if previous is None:
            # Re-reading in the same SERIALIZABLE snapshot cannot reveal the winner.
            raise _StaleSnapshot()
        if previous[0] != self.fingerprint:
            raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
        result = previous[1]
        if not previous[2] or not result or result["aggregate_id"] != str(self.plan_id):
            raise _unavailable()
        return CommandResult(self.plan_id, result["version"], result["response"],
                             tuple(UUID(value) for value in result["event_ids"]), True)

    def save(self, plan: Plan, status: str) -> CommandResult:
        cmd, before = self.cmd, self.load()
        actions = _DECISIONS.get(cmd.name, ())
        last = plan.releases[-1].snapshot
        if cmd.name in ("suspend_service_plan", "resume_service_plan") and "evidence_id" in cmd.payload:
            control = next((c for c in plan.controls if c.evidence_id == cmd.payload["evidence_id"]), None)
            if not control or control.action not in actions:
                raise PlatformError(409, "PLAN_HISTORY_CONFLICT")
            last = next(r.snapshot for r in plan.releases if r.snapshot.digest == control.version_digest)
        response = {"number": last.number, "digest": last.digest, "status": status}
        event_ids = ()
        # Plan.decide returns the same plan for a decision it already holds. Keep the
        # receipt for this key, without a second change.
        if plan != before or not any(d.action in actions for d in _decisions(plan)):
            if not self._follows(before, plan):
                raise PlatformError(409, "PLAN_HISTORY_CONFLICT")
            self._advance(plan)
            self._audit(plan)
            event_ids = (self._outbox(plan, response),)
        receipt = _json({
            "aggregate_id": str(self.plan_id), "version": plan.version,
            "response": response, "event_ids": [str(value) for value in event_ids],
        })
        completed = self.db.execute("""
            UPDATE core.idempotency_record
               SET response_status=%s, redacted_response=%s::jsonb, completed_at=clock_timestamp()
             WHERE tenant_id=%s AND actor_id=%s AND operation=%s AND idempotency_key=%s
               AND request_sha256=%s AND completed_at IS NULL
        """, (201 if cmd.name == "create_service_plan" else 200, receipt, self.tenant, self.actor,
              cmd.name, cmd.idempotency_key, self.fingerprint))
        if completed.rowcount != 1:
            raise _unavailable()
        return CommandResult(self.plan_id, plan.version, response, event_ids)

    def _follows(self, before: Plan | None, after: Plan) -> bool:
        """Whether this command alone, run by this actor, turns the stored plan into after."""
        name, actor, now = self.cmd.name, str(self.actor), after.updated_at
        release = after.releases[-1]
        content = {"terms": release.snapshot.terms, "bases": release.snapshot.bases, "maker_id": actor, "now": now}
        try:
            if name == "create_service_plan":
                return before is None and after == Plan.draft(
                    tenant_id=str(self.tenant), plan_id=str(self.plan_id), **content)
            if before is None:
                return False
            if name == "submit_service_plan":
                return after == before.submit(expected_version=before.version, actor_id=actor, now=now)
            if name not in _DECISIONS:
                command = before.edit if name == "edit_service_plan" else before.revise
                return after == command(expected_version=before.version, **content)
            decision = release.review if name == "decide_service_plan" else next(reversed(after.controls), None)
            return (decision is not None and decision.action in _DECISIONS[name]
                    and after == before.decide(decision, expected_version=before.version, now=now))
        except ValueError:
            return False

    def _advance(self, plan: Plan) -> None:
        cmd, release = self.cmd, plan.releases[-1]
        last = release.snapshot
        if cmd.expected_version == 0:
            changed = self.db.execute("""
                INSERT INTO contract.service_plan (tenant_id,id) VALUES (%s,%s)
                ON CONFLICT DO NOTHING RETURNING version
            """, (self.tenant, self.plan_id))
        else:
            changed = self.db.execute("""
                UPDATE contract.service_plan SET updated_at=clock_timestamp()
                WHERE tenant_id=%s AND id=%s AND version=%s RETURNING version
            """, (self.tenant, self.plan_id, cmd.expected_version))
        if changed.fetchone() != (plan.version,):
            raise PlatformError(412, "STALE_AGGREGATE_VERSION")
        self._insert("""
            INSERT INTO contract.service_plan_history
                (tenant_id,plan_id,aggregate_version,number,digest,operation,actor_id,state,occurred_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
        """, (self.tenant, self.plan_id, plan.version, last.number, last.digest, cmd.name, self.actor,
              _json(asdict(plan)), plan.updated_at))
        if cmd.name == "submit_service_plan" and self.db.execute("""
            INSERT INTO contract.service_plan_version
                (tenant_id,plan_id,number,digest,service_code,offer_version,aggregate_version)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (tenant_id,service_code,offer_version) DO NOTHING
        """, (self.tenant, self.plan_id, last.number, last.digest, last.terms.service_code,
              last.terms.offer_version, plan.version)).rowcount != 1:
            raise PlatformError(409, "PLAN_OFFER_VERSION_TAKEN")
        if cmd.name in _DECISIONS:
            decision = release.review if cmd.name == "decide_service_plan" else plan.controls[-1]
            if self.db.execute("""
                INSERT INTO contract.service_plan_decision
                    (tenant_id,evidence_id,plan_id,version_digest,action,aggregate_version)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (tenant_id,evidence_id) DO NOTHING
            """, (self.tenant, decision.evidence_id, self.plan_id, decision.version_digest, decision.action,
                  plan.version)).rowcount != 1:
                raise PlatformError(409, "PLAN_EVIDENCE_REUSED")

    def _insert(self, query: str, values: tuple) -> None:
        if self.db.execute(query, values).rowcount != 1:
            raise _unavailable()

    def _audit(self, plan: Plan) -> None:
        cmd, audit_id, changes = self.cmd, uuid4(), {"service_plan": "changed"}
        prior = self.audit_chain.lock_prior_hash(self.db, self.tenant)
        if prior is not None and not re.fullmatch("[0-9a-f]{64}", prior):
            raise _unavailable()
        material = _json({
            "tenant_id": str(self.tenant), "event_id": str(audit_id), "actor_id": str(self.actor),
            "action": cmd.name, "resource_type": cmd.aggregate_type, "resource_id": str(self.plan_id),
            "correlation_id": str(cmd.correlation_id), "outcome": "success", "classification": "internal",
            "redacted_changes": changes, "occurred_at": plan.updated_at, "prior_hash": prior,
        })
        self._insert("""
            INSERT INTO core.audit_event
                (tenant_id,id,actor_id,action,resource_type,resource_id,correlation_id,outcome,
                 classification,redacted_changes,occurred_at,prior_hash,event_hash)
            VALUES (%s,%s,%s,%s,%s,%s,%s,'success','internal',%s::jsonb,%s,%s,%s)
        """, (self.tenant, audit_id, self.actor, cmd.name, cmd.aggregate_type, self.plan_id, cmd.correlation_id,
              _json(changes), plan.updated_at, prior, sha256(material.encode()).hexdigest()))

    def _outbox(self, plan: Plan, response: dict) -> UUID:
        cmd, event_id, payload = self.cmd, uuid4(), _json(response)
        self._insert("""
            INSERT INTO core.outbox
                (tenant_id,event_id,event_type,schema_version,producer,aggregate_type,aggregate_id,
                 aggregate_version,sequence_no,idempotency_key,classification,payload_sha256,payload,
                 correlation_id,causation_id,occurred_at,emitted_at)
            VALUES (%s,%s,'pricing.service_plan_changed','1.0.0','M02',%s,%s,%s,%s,%s,'internal',
                    %s,%s::jsonb,%s,%s,%s,clock_timestamp())
        """, (self.tenant, event_id, cmd.aggregate_type, self.plan_id, plan.version, plan.version,
              f"pricing:{event_id}", sha256(payload.encode()).hexdigest(), payload,
              cmd.correlation_id, cmd.causation_id, plan.updated_at))
        return event_id
