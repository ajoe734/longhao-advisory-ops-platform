"""UC-13 transaction adapter for the proposed contract.quote tables (PostgreSQL 16+)."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict
from hashlib import sha256
import re
from typing import Protocol
from uuid import UUID, uuid4

import psycopg
from psycopg.errors import DeadlockDetected, SerializationFailure

from longhao_platform.types import Command, CommandResult, PlatformError, Principal

from .quotes import Quote
from .repository import PricingJournal, _StaleSnapshot, QuoteReader, QuoteTransaction, _json, _restore


class AuditChain(Protocol):
    def lock_prior_hash(self, db: psycopg.Connection, tenant_id: UUID) -> str | None:
        """Platform must lock the tenant chain through commit on this transaction.

        Return None only for a verified empty chain. Raise on unavailability or a
        stale transaction snapshot. M02 cannot SELECT core.audit_event.
        """
        ...


def _unavailable() -> PlatformError:
    return PlatformError(503, "QUOTE_PERSISTENCE_UNAVAILABLE", retryable=True)


class PostgresQuoteRepository:
    def __init__(self, dsn: str, *, audit_chain: AuditChain):
        if not dsn.strip() or not callable(getattr(audit_chain, "lock_prior_hash", None)):
            raise ValueError("M02 connection and transactional audit chain required")
        self._dsn = dsn
        self._audit_chain = audit_chain

    @contextmanager
    def _transaction(self, principal: Principal, quote_id: UUID, *, write: bool) -> Iterator[_Transaction]:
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
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (str(principal.tenant_id),))
            if not db.execute("""
                SELECT NOT has_table_privilege('core.audit_event', 'SELECT')
                    AND bool_and(row_security_active(oid) AND relforcerowsecurity)
                FROM pg_class WHERE oid IN (
                    'contract.pricing_journal'::regclass, 'contract.quote'::regclass, 'contract.quote_history'::regclass,
                    'contract.quote_evidence_binding'::regclass, 'core.idempotency_record'::regclass,
                    'core.audit_event'::regclass, 'core.outbox'::regclass)
            """).fetchone()[0]:
                raise _unavailable()
            yield _Transaction(db, principal, quote_id, self._audit_chain)

    @contextmanager
    def read(self, principal: Principal, quote_id: UUID) -> Iterator[QuoteReader]:
        try:
            with self._transaction(principal, quote_id, write=False) as tx:
                yield tx
        except psycopg.Error:
            raise _unavailable() from None

    def write(self, principal: Principal, quote_id: UUID,
              apply: Callable[[QuoteTransaction], CommandResult]) -> CommandResult:
        for _ in range(3):
            try:
                with self._transaction(principal, quote_id, write=True) as tx:
                    result = apply(tx)
                return result
            except (SerializationFailure, DeadlockDetected, _StaleSnapshot):
                # The transaction has rolled back and its connection is closed.
                # Re-run live scope and evidence checks with the original key.
                continue
            except psycopg.Error:
                # Unknown commit outcome: the caller can retry only the original key.
                raise _unavailable() from None
        raise _unavailable()

    def pending_sends(self, tenant_id: UUID) -> list[tuple[UUID, int, UUID]]:
        reader = Principal(tenant_id, tenant_id, "pricing-delivery", frozenset(), actor_type="service")
        try:
            with self._transaction(reader, tenant_id, write=False) as tx:
                # The receipt of the committed command is the only M02 record that names its sender.
                waiting = tx.db.execute("""
                    SELECT q.id, q.version, r.actor_id
                    FROM contract.quote q
                    JOIN contract.quote_history h
                      ON (h.tenant_id,h.quote_id,h.aggregate_version) = (q.tenant_id,q.id,q.version)
                    JOIN contract.quote_history s
                      ON (s.tenant_id,s.quote_id,s.digest) = (q.tenant_id,q.id,h.digest) AND s.operation='send_quote'
                    JOIN core.idempotency_record r
                      ON r.tenant_id=q.tenant_id AND r.operation=s.operation AND r.completed_at IS NOT NULL
                     AND r.redacted_response->>'aggregate_id'=q.id::text
                     AND r.redacted_response->>'version'=s.aggregate_version::text
                    WHERE q.tenant_id=%s AND h.state->>'withdrawal' IS NULL AND NOT EXISTS (
                        SELECT 1 FROM jsonb_array_elements(h.state->'receipts') o
                        WHERE o->>'outcome'<>'unknown') AND NOT EXISTS (
                        SELECT 1 FROM contract.pricing_journal j
                        WHERE j.tenant_id=q.tenant_id AND j.resource_id=q.id AND j.kind='delivery'
                          AND j.document::jsonb->>'digest'=h.digest)
                    ORDER BY s.occurred_at, q.id
                """, (tenant_id,)).fetchall()
                handed_over = tx.db.execute("""
                    SELECT j.resource_id, (j.document::jsonb->>'version')::integer, j.actor_id
                    FROM contract.pricing_journal j
                    WHERE j.tenant_id=%s AND j.kind='delivery' AND NOT j.document::jsonb ? 'outcome' AND NOT EXISTS (
                        SELECT 1 FROM contract.pricing_journal d
                        WHERE (d.tenant_id,d.resource_id,d.kind) = (j.tenant_id,j.resource_id,j.kind)
                          AND d.document::jsonb->>'digest'=j.document::jsonb->>'digest'
                          AND d.document::jsonb ? 'outcome')
                    ORDER BY j.recorded_at, j.resource_id
                """, (tenant_id,)).fetchall()
                return [*waiting, *handed_over]
        except psycopg.Error:
            raise _unavailable() from None


class _Transaction:
    def __init__(self, db: psycopg.Connection, principal: Principal, quote_id: UUID, audit_chain: AuditChain):
        self.db = db
        self.tenant = principal.tenant_id
        self.actor = principal.actor_id
        self.quote_id = quote_id
        self.journal = PricingJournal(db, self.tenant, self.actor, quote_id, emit=self._emit_journal, postgres=True)
        self.audit_chain = audit_chain

    def load(self, version: int | None = None) -> tuple[Quote, UUID] | None:
        row = self.db.execute("""
            SELECT h.state::text, h.maker_id, h.digest, q.customer_id, q.opportunity_id, q.preceding_contract_id
            FROM contract.quote q JOIN contract.quote_history h
              ON (h.tenant_id,h.quote_id) = (q.tenant_id,q.id)
            WHERE q.tenant_id=%s AND q.id=%s AND h.aggregate_version=coalesce(%s, q.version)
        """, (self.tenant, self.quote_id, version)).fetchone()
        if not row:
            return None
        quote = _restore(row[0])
        snapshot = quote.snapshot
        if (snapshot.digest, snapshot.customer_id, snapshot.opportunity_id, snapshot.preceding_contract_id) != (
            row[2], str(row[3]), str(row[4]), str(row[5])
        ):
            raise _unavailable()
        return quote, row[1]

    def replay(self, cmd: Command, fingerprint: str) -> CommandResult | None:
        # Scope was checked against this transaction's snapshot. Reserve the key
        # before locking the aggregate. Both the core actor/operation key and
        # the pricing tenant key can collide. Targeting only the latter lets
        # a concurrent insert fail on the former instead of retrying at 40001.
        inserted = self.db.execute("""
            INSERT INTO core.idempotency_record
                (tenant_id, actor_id, operation, idempotency_key, request_sha256, expires_at)
            VALUES (%s,%s,%s,%s,%s,'infinity')
            ON CONFLICT DO NOTHING
        """, (self.tenant, self.actor, cmd.name, cmd.idempotency_key, fingerprint))
        if inserted.rowcount == 1:
            row = self.db.execute("""
                SELECT version FROM contract.quote WHERE tenant_id=%s AND id=%s FOR UPDATE
            """, (self.tenant, self.quote_id)).fetchone()
            if (row[0] if row else 0) != cmd.expected_version:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION")
            return None
        if inserted.rowcount != 0:
            raise _unavailable()
        previous = self.db.execute("""
            SELECT request_sha256, redacted_response, completed_at FROM core.idempotency_record
            WHERE tenant_id=%s AND idempotency_key=%s
              AND operation IN ('create_quote','revise_quote','send_quote','decide_quote','receive_quote_receipt')
        """, (self.tenant, cmd.idempotency_key)).fetchone()
        if previous is None:
            # Re-reading in the same SERIALIZABLE snapshot cannot reveal the winner.
            raise _StaleSnapshot()
        if previous[0] != fingerprint:
            raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
        result = previous[1]
        if not previous[2] or not result or result["aggregate_id"] != str(self.quote_id):
            raise _unavailable()
        return CommandResult(self.quote_id, result["version"], result["response"],
                             tuple(UUID(value) for value in result["event_ids"]), True)

    def save(self, cmd: Command, fingerprint: str, quote: Quote, maker: UUID, status: str) -> CommandResult:
        response = {"number": quote.snapshot.number, "digest": quote.snapshot.digest, "status": status}
        event_ids = ()
        if quote.version != cmd.expected_version:
            self._advance(cmd, quote, maker)
            self._audit(cmd, quote.updated_at)
            event_id = uuid4()
            self._outbox(cmd, quote.version, quote.updated_at, event_id, response, "pricing.quote_changed")
            event_ids = (event_id,)
        receipt = _json({
            "aggregate_id": str(self.quote_id), "version": quote.version,
            "response": response, "event_ids": [str(value) for value in event_ids],
        })
        completed = self.db.execute("""
            UPDATE core.idempotency_record
               SET response_status=%s, redacted_response=%s::jsonb, completed_at=clock_timestamp()
             WHERE tenant_id=%s AND actor_id=%s AND operation=%s AND idempotency_key=%s
               AND request_sha256=%s AND completed_at IS NULL
        """, (201 if cmd.name == "create_quote" else 200, receipt, self.tenant, self.actor,
              cmd.name, cmd.idempotency_key, fingerprint))
        if completed.rowcount != 1:
            raise _unavailable()
        return CommandResult(self.quote_id, quote.version, response, event_ids)

    def bind_receipt(self, ref, digest):
        self._bind("receive_quote_receipt", ref, digest)

    def _bind(self, operation, evidence, digest):
        key = (self.tenant, operation, evidence)
        binding = self.db.execute("""
            INSERT INTO contract.quote_evidence_binding (tenant_id,operation,evidence_id,digest)
            VALUES (%s,%s,%s,%s) ON CONFLICT (tenant_id,operation,evidence_id) DO NOTHING
        """, (*key, digest))
        # Bindings are append-only. The unique insert arbitrates concurrent
        # first use, while contradictions on one snapshot must both survive.
        if binding.rowcount == 0 and self.db.execute("""
            SELECT digest FROM contract.quote_evidence_binding
            WHERE tenant_id=%s AND operation=%s AND evidence_id=%s
        """, key).fetchone() != (digest,):
            raise PlatformError(409, "QUOTE_EVIDENCE_REUSED")

    def refusals(self, customer, service):
        return {row[0] for row in self.db.execute("""
            SELECT DISTINCT r->>'evidence_id'
            FROM contract.quote_history h, jsonb_array_elements(h.state->'receipts') r
            WHERE h.tenant_id=%s AND h.operation='receive_quote_receipt'
              AND h.state#>>'{snapshot,customer_id}'=%s
              AND h.state#>>'{snapshot,terms,service_code}'=%s AND r->>'outcome'='rejected'
        """, (self.tenant, customer, service))}

    def _advance(self, cmd: Command, quote: Quote, maker: UUID) -> None:
        snapshot = quote.snapshot
        if cmd.expected_version == 0:
            # The digest preserves the original strings. Reject UUID spellings
            # that would round-trip differently through the typed foreign keys.
            references = (snapshot.customer_id, snapshot.opportunity_id, snapshot.preceding_contract_id)
            try:
                ids = tuple(UUID(ref) for ref in references)
            except ValueError:
                raise PlatformError(422, "INVALID_QUOTE_REFERENCES") from None
            if tuple(map(str, ids)) != references:
                raise PlatformError(422, "INVALID_QUOTE_REFERENCES")
            changed = self.db.execute("""
                INSERT INTO contract.quote (tenant_id,id,customer_id,opportunity_id,preceding_contract_id)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING version
            """, (self.tenant, self.quote_id, *ids))
        else:
            changed = self.db.execute("""
                UPDATE contract.quote SET updated_at=clock_timestamp()
                WHERE tenant_id=%s AND id=%s AND version=%s RETURNING version
            """, (self.tenant, self.quote_id, cmd.expected_version))
        if changed.fetchone() != (quote.version,):
            raise PlatformError(412, "STALE_AGGREGATE_VERSION")

        evidence = cmd.payload.get("evidence_id")
        digest = snapshot.digest
        if evidence:
            self._bind(cmd.name, evidence, digest)

        history = self.db.execute("""
            INSERT INTO contract.quote_history
                (tenant_id,quote_id,aggregate_version,number,maker_id,digest,operation,evidence_id,state,occurred_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
        """, (self.tenant, self.quote_id, quote.version, snapshot.number, maker, digest, cmd.name,
              evidence, _json(asdict(quote)), quote.updated_at))
        if history.rowcount != 1:
            raise _unavailable()

    def _emit_journal(self, kind, key, version, now, correlation, event):
        cmd = Command("record_" + kind, "pricing_" + kind, self.quote_id, version - 1, key, {},
                      correlation_id=correlation)
        self._audit(cmd, now)
        self._outbox(cmd, version, now, UUID(event["id"]), event, event["type"])

    def _audit(self, cmd: Command, now) -> None:
        prior = self.audit_chain.lock_prior_hash(self.db, self.tenant)
        if prior is not None and not re.fullmatch("[0-9a-f]{64}", prior):
            raise _unavailable()
        audit_id = uuid4()
        changes = {"quote" if cmd.aggregate_type == "fixed_quote" else cmd.aggregate_type: "changed"}
        material = _json({
            "tenant_id": str(self.tenant), "event_id": str(audit_id), "actor_id": str(self.actor),
            "action": cmd.name, "resource_type": cmd.aggregate_type, "resource_id": str(self.quote_id),
            "correlation_id": str(cmd.correlation_id), "outcome": "success", "classification": "personal",
            "redacted_changes": changes, "occurred_at": now, "prior_hash": prior,
        })
        audit = self.db.execute("""
            INSERT INTO core.audit_event
                (tenant_id,id,actor_id,action,resource_type,resource_id,correlation_id,outcome,
                 classification,redacted_changes,occurred_at,prior_hash,event_hash)
            VALUES (%s,%s,%s,%s,%s,%s,%s,'success','personal',%s::jsonb,%s,%s,%s)
        """, (self.tenant, audit_id, self.actor, cmd.name, cmd.aggregate_type, self.quote_id, cmd.correlation_id,
              _json(changes), now, prior, sha256(material.encode()).hexdigest()))
        if audit.rowcount != 1:
            raise _unavailable()

    def _outbox(self, cmd: Command, version, now, event_id: UUID, response: dict, event_type: str) -> None:
        payload = _json(response)
        event = self.db.execute("""
            INSERT INTO core.outbox
                (tenant_id,event_id,event_type,schema_version,producer,aggregate_type,aggregate_id,
                 aggregate_version,sequence_no,idempotency_key,classification,payload_sha256,payload,
                 correlation_id,causation_id,occurred_at,emitted_at)
            VALUES (%s,%s,%s,'1.0.0','M02',%s,%s,%s,%s,%s,'personal',
                    %s,%s::jsonb,%s,%s,%s,clock_timestamp())
        """, (self.tenant, event_id, event_type, cmd.aggregate_type, self.quote_id, version, version,
              f"pricing:{event_id}", sha256(payload.encode()).hexdigest(), payload,
              cmd.correlation_id, cmd.causation_id, now))
        if event.rowcount != 1:
            raise _unavailable()
