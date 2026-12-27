"""UC-09/UC-10 workspace storage. One tenant-scoped PostgreSQL transaction per store call.

Same command semantics as ``longhao_platform.store.InMemoryAtomicStore`` for the single
aggregate ``MemberPortfolioService`` owns. Handlers keep every business rule; this file
only maps their state to the ``contract.member_portfolio_*`` tables and back.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import re
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from longhao_platform.contracts import EventCatalog
# The canonical JSON helpers are shared so digests and float rejection cannot drift.
from longhao_platform.store import (
    AUDIT_CLASSIFICATIONS, IDEMPOTENCY_PATTERN, Handler, _clone_json, _rfc3339, _sha256, command_fingerprint,
)
from longhao_platform.types import (
    AggregateRecord, Command, CommandResult, DomainEvent, HandlerResult, PlatformError, Principal, utc_now,
)
from modules.audit.repository import AuditChain

from .service import AGGREGATE, empty_state, stored_state, wire_time

PRODUCER = "M02"
HISTORY_KEYS = (
    "authorizations",
    "source_history",
    "adoption_reports",
    "reference_requests",
    "data_requests",
    "discrepancies",
    "privacy_requests",
    "review_resolutions",
)


@dataclass(frozen=True, slots=True)
class PostgresConfig:
    dsn: str = field(repr=False)
    chain: AuditChain


def _unavailable(*, retryable: bool = True) -> PlatformError:
    return PlatformError(503, "MEMBER_PORTFOLIO_PERSISTENCE_UNAVAILABLE", retryable=retryable)


def _insert(db, table: str, **values) -> None:
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(*table.split(".")),
        sql.SQL(",").join(map(sql.Identifier, values)),
        sql.SQL(",").join(sql.Placeholder() for _ in values),
    )
    if db.execute(statement, tuple(values.values())).rowcount != 1:
        raise _unavailable()


def _text(value) -> str | None:
    return None if value is None else str(value)


class PostgresRepository:
    """No shared connection, process cache, second store or fallback."""

    def __init__(self, catalog: EventCatalog, config: PostgresConfig):
        if (type(config) is not PostgresConfig or not isinstance(config.dsn, str) or not config.dsn.strip()
                or not callable(getattr(config.chain, "lock_prior_hash", None))):
            raise PlatformError(500, "MEMBER_PORTFOLIO_PERSISTENCE_INVALID")
        self.catalog = catalog
        self.config = config

    @contextmanager
    def _connection(self, tenant: UUID, *, write: bool):
        if not isinstance(tenant, UUID) or not tenant.int:
            raise _unavailable(retryable=False)
        try:
            with psycopg.connect(self.config.dsn, connect_timeout=5, row_factory=dict_row) as db:
                # Writers read after taking the locks below. Readers need one snapshot
                # across the workspace, its histories and the receipt.
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED" if write else
                           "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL lock_timeout = '10s'")
                if not db.execute("""
                    SELECT NOT rolsuper AND NOT rolbypassrls AND pg_has_role(session_user,'longhao_m02','MEMBER') AS ok
                    FROM pg_roles WHERE rolname=session_user
                """).fetchone()["ok"]:
                    raise _unavailable(retryable=False)
                db.execute("SET LOCAL ROLE longhao_m02")
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
                if not db.execute("""
                    SELECT count(*) = 15 AND bool_and(relforcerowsecurity AND row_security_active(oid)) AS ok
                    FROM pg_class WHERE oid IN (
                        'contract.contract'::regclass, 'contract.member_portfolio_workspace'::regclass,
                        'contract.member_portfolio_authorization'::regclass,
                        'contract.member_portfolio_source_revision'::regclass,
                        'contract.member_portfolio_adoption_report'::regclass,
                        'contract.member_portfolio_agent_claim'::regclass,
                        'contract.member_portfolio_reference_request'::regclass,
                        'contract.member_portfolio_data_request'::regclass,
                        'contract.member_portfolio_discrepancy'::regclass,
                        'contract.member_portfolio_privacy_request'::regclass,
                        'contract.member_portfolio_review_resolution'::regclass,
                        'contract.member_portfolio_remaining_review'::regclass,
                        'core.idempotency_record'::regclass, 'core.audit_event'::regclass, 'core.outbox'::regclass)
                """).fetchone()["ok"]:
                    raise _unavailable(retryable=False)
                yield db
                # Never let a swallowed statement error look like a clean read or commit.
                if db.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
                    raise _unavailable()
        except (psycopg.IntegrityError, psycopg.DataError, psycopg.ProgrammingError):
            raise _unavailable(retryable=False) from None
        except (psycopg.Error, OSError):
            # The commit outcome may be unknown. Only the original key can be retried.
            raise _unavailable() from None

    # -- workspace state ---------------------------------------------------------

    @staticmethod
    def _state(db, tenant: UUID, contract_id: UUID) -> tuple[dict | None, int]:
        key = (tenant, contract_id)
        head = db.execute("""
            SELECT version, member_portfolio_ref, source_snapshot, source_conflict
            FROM contract.member_portfolio_workspace
            WHERE tenant_id=%s AND contract_id=%s
        """, key).fetchone()
        if head is None:
            return None, 0
        grants = db.execute("""
            SELECT * FROM contract.member_portfolio_authorization
            WHERE tenant_id=%s AND contract_id=%s ORDER BY authorization_version
        """, key).fetchall()
        sources = db.execute("""
            SELECT snapshot, workspace_version FROM contract.member_portfolio_source_revision
            WHERE tenant_id=%s AND contract_id=%s ORDER BY workspace_version
        """, key).fetchall()
        reports = db.execute("""
            SELECT r.*, a.authorization_version
            FROM contract.member_portfolio_adoption_report r
            JOIN contract.member_portfolio_authorization a
              ON (a.tenant_id,a.contract_id,a.id)=(r.tenant_id,r.contract_id,r.authorization_id)
            WHERE r.tenant_id=%s AND r.contract_id=%s ORDER BY r.workspace_version
        """, key).fetchall()
        ref_requests = db.execute("""
            SELECT payload, workspace_version FROM contract.member_portfolio_reference_request
            WHERE tenant_id=%s AND contract_id=%s ORDER BY workspace_version
        """, key).fetchall()
        data_requests = db.execute("""
            SELECT payload, workspace_version FROM contract.member_portfolio_data_request
            WHERE tenant_id=%s AND contract_id=%s ORDER BY workspace_version
        """, key).fetchall()
        discrepancies = db.execute("""
            SELECT payload, workspace_version FROM contract.member_portfolio_discrepancy
            WHERE tenant_id=%s AND contract_id=%s ORDER BY workspace_version
        """, key).fetchall()
        resolutions = db.execute("""
            SELECT payload, workspace_version FROM contract.member_portfolio_review_resolution
            WHERE tenant_id=%s AND contract_id=%s ORDER BY workspace_version
        """, key).fetchall()
        privacy_requests = db.execute("""
            SELECT payload, workspace_version FROM contract.member_portfolio_privacy_request
            WHERE tenant_id=%s AND contract_id=%s ORDER BY workspace_version
        """, key).fetchall()
        state = {
            "authorizations": [{
                "id": str(row["id"]), "version": row["authorization_version"], "scopes": row["scopes"],
                "analysis_grant_id": _text(row["analysis_grant_id"]), "member_id": str(row["member_actor_id"]),
                "profile_version": row["profile_version"], "policy_version": row["policy_version"],
                "policy_sha256": row["policy_sha256"], "recorded_at": wire_time(row["recorded_at"]),
            } for row in grants],
            "portfolio": head["source_snapshot"],
            "source_history": [row["snapshot"] for row in sources],
            "adoption_reports": [{
                "id": str(row["id"]), "decision_id": str(row["decision_ref"]),
                "publication_id": str(row["publication_ref"]), "adoption": row["adoption"],
                "execution_evidence": None if row["execution_evidence_id"] is None else {
                    "id": str(row["execution_evidence_id"]), "source": "member_self_report",
                    "executed_at": wire_time(row["reported_executed_at"]),
                },
                "report_version_id": str(row["report_version_ref"]), "research_kind": row["research_kind"],
                "authorization_id": str(row["authorization_id"]),
                "authorization_version": row["authorization_version"],
                "member_id": str(row["member_actor_id"]), "recorded_at": wire_time(row["recorded_at"]),
            } for row in reports],
            "reference_requests": [row["payload"] for row in ref_requests],
            "data_requests": [row["payload"] for row in data_requests],
            "discrepancies": [row["payload"] for row in discrepancies],
            # Old append-only payloads predate explicit correlation. The SQL
            # workspace version and grant revisions remain authoritative.
            "privacy_requests": [
                {**row["payload"], "workspace_version": row["workspace_version"],
                 "authorization_version": sum(g["workspace_version"] < row["workspace_version"] for g in grants)}
                for row in privacy_requests
            ],
            "review_resolutions": [row["payload"] for row in resolutions],
            "source_conflict": head["source_conflict"],
        }
        # Every version appended exactly one history row. A gap, a hidden row or a head
        # that is not the latest source must never be served as the current authority.
        versions = sorted(row["workspace_version"] for row in (
            *grants, *sources, *reports, *ref_requests, *data_requests, *discrepancies, *privacy_requests, *resolutions,
        ))
        current = state["source_history"][-1] if sources else None
        if (versions != list(range(1, head["version"] + 1)) or state["portfolio"] != current
                or _text(head["member_portfolio_ref"]) != (current and current["member_portfolio_ref"])):
            raise _unavailable(retryable=False)
        return state, head["version"]

    @staticmethod
    def _claim_agent_ref(db, tenant: UUID, contract_id: UUID, customer_id: UUID, agent_ref: str) -> None:
        """Enforce G2 at database level across concurrent transactions."""
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                   (json.dumps(["member_portfolio_agent", str(tenant), agent_ref]),))
        existing = db.execute("""
            SELECT customer_id FROM contract.member_portfolio_agent_claim
            WHERE tenant_id=%s AND agent_ref=%s
        """, (tenant, agent_ref)).fetchone()
        if existing is not None:
            if UUID(str(existing["customer_id"])) != customer_id:
                raise PlatformError(409, "MEMBER_AGENT_REF_CONFLICT", "此專屬外部參照已歸屬其他會員，不可共用。")
            return
        _insert(db, "contract.member_portfolio_agent_claim",
                tenant_id=tenant, agent_ref=agent_ref, customer_id=customer_id, contract_id=contract_id)

    def _write(self, db, tenant: UUID, contract_id: UUID, before: Mapping, after: Mapping, version: int) -> None:
        # One command, one history row. The comparison at the end catches rewritten rows.
        if sum(len(after[name]) - len(before[name]) for name in HISTORY_KEYS) != 1:
            raise PlatformError(500, "INVALID_HANDLER_RESULT")
        key = {"tenant_id": tenant, "contract_id": contract_id}
        grant = after["authorizations"][-1] if after["authorizations"] else None
        portfolio = after["portfolio"]
        head = {
            "member_portfolio_ref": portfolio and portfolio["member_portfolio_ref"],
            "advisor_id": portfolio and portfolio["advisor_id"],
            "current_analysis_grant_id": grant and grant["analysis_grant_id"],
            "profile_version": portfolio and portfolio["profile_version"],
            "source_snapshot": portfolio and Jsonb(portfolio),
            "source_conflict": after.get("source_conflict") and Jsonb(after["source_conflict"]),
        }
        contract_row = db.execute("SELECT customer_id FROM contract.contract WHERE tenant_id=%s AND id=%s",
                                  (tenant, contract_id)).fetchone()
        if contract_row is None:
            raise _unavailable(retryable=False)
        customer_id = UUID(str(contract_row["customer_id"]))
        if version == 1:
            _insert(db, "contract.member_portfolio_workspace", **key, customer_id=customer_id, **head)
        else:
            changed = db.execute(sql.SQL("""
                UPDATE contract.member_portfolio_workspace SET {}
                WHERE tenant_id=%s AND contract_id=%s AND version=%s
            """).format(sql.SQL(",").join(sql.SQL("{}=%s").format(sql.Identifier(name)) for name in head)),
                (*head.values(), tenant, contract_id, version - 1))
            if changed.rowcount != 1:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION")

        key["workspace_version"] = version
        for row in after["authorizations"][len(before["authorizations"]):]:
            _insert(db, "contract.member_portfolio_authorization", **key, id=row["id"],
                    member_actor_id=row["member_id"], authorization_version=row["version"],
                    analysis_grant_id=row["analysis_grant_id"], profile_version=row["profile_version"],
                    policy_version=row["policy_version"], policy_sha256=row["policy_sha256"],
                    scopes=row["scopes"], recorded_at=row["recorded_at"])
        for row in after["source_history"][len(before["source_history"]):]:
            self._claim_agent_ref(db, tenant, contract_id, customer_id, row["agent_ref"])
            _insert(db, "contract.member_portfolio_source_revision", **key, advisor_id=row["advisor_id"],
                    analysis_grant_id=row["authorization_id"], profile_version=row["profile_version"],
                    snapshot=Jsonb(row), bound_at=row["bound_at"])
        for row in after["adoption_reports"][len(before["adoption_reports"]):]:
            evidence = row["execution_evidence"] or {}
            _insert(db, "contract.member_portfolio_adoption_report", **key, id=row["id"],
                    authorization_id=row["authorization_id"], member_actor_id=row["member_id"],
                    decision_ref=row["decision_id"], publication_ref=row["publication_id"],
                    report_version_ref=row["report_version_id"], research_kind=row["research_kind"],
                    adoption=row["adoption"], execution_evidence_id=evidence.get("id"),
                    reported_executed_at=evidence.get("executed_at"), recorded_at=row["recorded_at"])
        for row in after["reference_requests"][len(before["reference_requests"]):]:
            if row["status"] == "confirmed" and row.get("agent_ref"):
                self._claim_agent_ref(db, tenant, contract_id, customer_id, row["agent_ref"])
            _insert(db, "contract.member_portfolio_reference_request", **key,
                    request_id=row["id"], status=row["status"], payload=Jsonb(row))
        for row in after["data_requests"][len(before["data_requests"]):]:
            _insert(db, "contract.member_portfolio_data_request", **key,
                    request_id=row["id"], payload=Jsonb(row), requested_at=row["requested_at"])
        for row in after["discrepancies"][len(before["discrepancies"]):]:
            _insert(db, "contract.member_portfolio_discrepancy", **key,
                    discrepancy_id=row["id"], payload=Jsonb(row), reported_at=row["reported_at"])
        for row in after["review_resolutions"][len(before["review_resolutions"]):]:
            _insert(db, "contract.member_portfolio_review_resolution", **key,
                    review_id=row["review_id"], payload=Jsonb(row))
        for row in after["privacy_requests"][len(before["privacy_requests"]):]:
            _insert(db, "contract.member_portfolio_privacy_request", **key,
                    request_id=row["id"], kind=row["kind"], payload=Jsonb(row), requested_at=row["requested_at"])
        # A field these tables cannot hold must fail the command now instead of
        # disappearing at the next restart.
        if self._state(db, tenant, contract_id) != (after, version):
            raise PlatformError(500, "INVALID_HANDLER_RESULT")

    def outbox(self, tenant_id: UUID | None = None) -> tuple[DomainEvent, ...]:
        """Read M02 member portfolio outbox events for a tenant (worker restart recovery)."""
        if tenant_id is None:
            raise PlatformError(400, "TENANT_REQUIRED", "PostgreSQL outbox read requires tenant_id.")
        with self._connection(tenant_id, write=False) as db:
            rows = db.execute("""
                SELECT tenant_id, event_id, event_type, schema_version, producer, aggregate_type,
                       aggregate_id, aggregate_version, sequence_no, idempotency_key, classification,
                       payload_sha256, payload, correlation_id, causation_id, occurred_at, emitted_at,
                       status, attempt_count, last_error_code
                FROM core.outbox
                WHERE tenant_id=%s AND producer=%s AND aggregate_type=%s
                ORDER BY created_at, sequence_no
            """, (tenant_id, PRODUCER, AGGREGATE)).fetchall()
        return tuple(
            DomainEvent(
                tenant_id=UUID(str(row["tenant_id"])),
                event_id=UUID(str(row["event_id"])),
                event_type=row["event_type"],
                schema_version=row["schema_version"],
                producer=row["producer"],
                aggregate_type=row["aggregate_type"],
                aggregate_id=UUID(str(row["aggregate_id"])),
                aggregate_version=row["aggregate_version"],
                sequence_no=row["sequence_no"],
                idempotency_key=row["idempotency_key"],
                classification=row["classification"],
                payload_sha256=row["payload_sha256"],
                payload=_clone_json(row["payload"]),
                correlation_id=UUID(str(row["correlation_id"])),
                causation_id=UUID(str(row["causation_id"])) if row["causation_id"] else None,
                occurred_at=row["occurred_at"],
                emitted_at=row["emitted_at"],
                status=row["status"],
                attempt_count=row["attempt_count"],
                last_error_code=row["last_error_code"],
            )
            for row in rows
        )

    # -- durable consumer inbox & remaining-service reviews ----------------------

    @contextmanager
    def consumer_lock(self, tenant: UUID, producer: str, event_id: str):
        # Serialize the entire lookup / handoff / receipt interval across processes.
        with self._connection(tenant, write=True) as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                       (f"member-inbox:{tenant}:{producer}:{event_id}",))
            yield

    def lookup_inbox(self, tenant_id: UUID, consumer: str, producer: str, event_id: UUID) -> tuple[str, str] | None:
        with self._connection(tenant_id, write=False) as db:
            row = db.execute("""
                SELECT payload_sha256, result_code FROM core.inbox
                WHERE tenant_id=%s AND consumer=%s AND producer=%s AND event_id=%s
            """, (tenant_id, consumer, producer, event_id)).fetchone()
        if row is None:
            return None
        return str(row["payload_sha256"]), str(row["result_code"] or "")

    def record_inbox(
        self,
        tenant_id: UUID,
        consumer: str,
        producer: str,
        event_id: UUID,
        *,
        payload_sha256: str,
        event_type: str,
        schema_version: str,
        aggregate_type: str,
        aggregate_id: UUID,
        aggregate_version: int,
        sequence_no: int,
        result_code: str,
    ) -> None:
        now = utc_now()
        with self._connection(tenant_id, write=True) as db:
            db.execute("""
                INSERT INTO core.inbox (
                    tenant_id, status, consumer, producer, event_id, payload_sha256, event_type,
                    schema_version, aggregate_type, aggregate_id, aggregate_version, sequence_no,
                    received_at, applied_at, result_code
                ) VALUES (%s, 'applied', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, consumer, producer, event_id) DO NOTHING
            """, (
                tenant_id, consumer, producer, event_id, payload_sha256, event_type,
                schema_version, aggregate_type, aggregate_id, aggregate_version, sequence_no,
                now, now, result_code,
            ))

    def save_remaining_review(
        self,
        tenant_id: UUID,
        review_id: str,
        contract_id: UUID,
        authorization_version: int,
        payload: Mapping[str, Any],
    ) -> None:
        with self._connection(tenant_id, write=True) as db:
            db.execute("""
                INSERT INTO contract.member_portfolio_remaining_review (
                    tenant_id, review_id, contract_id, authorization_version, payload
                ) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, review_id) DO NOTHING
            """, (tenant_id, review_id, contract_id, authorization_version, Jsonb(dict(payload))))

    def list_remaining_reviews(self, tenant_id: UUID) -> list[dict[str, Any]]:
        with self._connection(tenant_id, write=False) as db:
            rows = db.execute("""
                SELECT payload FROM contract.member_portfolio_remaining_review
                WHERE tenant_id=%s ORDER BY recorded_at, review_id
            """, (tenant_id,)).fetchall()
        return [_clone_json(row["payload"]) for row in rows]

    def aggregate(self, tenant_id: UUID, aggregate_type: str, aggregate_id: UUID) -> AggregateRecord | None:
        if aggregate_type != AGGREGATE:
            return None
        with self._connection(tenant_id, write=False) as db:
            return self._aggregate(db, tenant_id, aggregate_id)

    def _aggregate(self, db, tenant: UUID, contract_id: UUID) -> AggregateRecord | None:
        state, version = self._state(db, tenant, contract_id)
        return None if state is None else AggregateRecord(tenant, AGGREGATE, contract_id, version, stored_state(state))

    # -- core evidence -----------------------------------------------------------

    @staticmethod
    def _prior(db, command: Command, principal: Principal) -> tuple[str, CommandResult] | None:
        row = db.execute("""
            SELECT request_sha256, response_status, redacted_response, completed_at IS NOT NULL AS completed
            FROM core.idempotency_record WHERE tenant_id=%s AND actor_id=%s AND operation=%s AND idempotency_key=%s
        """, (principal.tenant_id, principal.actor_id, command.name, command.idempotency_key)).fetchone()
        if row is None:
            return None
        try:
            saved = row["redacted_response"]
            result = CommandResult(UUID(saved["aggregate_id"]), saved["version"], saved["response"],
                                   tuple(UUID(value) for value in saved["event_ids"]), True)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise _unavailable(retryable=False) from None
        # An incomplete receipt is neither proof nor permission to run the command again.
        if row["response_status"] != 200 or not row["completed"]:
            raise _unavailable(retryable=False)
        return row["request_sha256"], result

    def receipt(self, command: Command, principal: Principal, *,
                aggregate_predicate: Callable[[AggregateRecord | None], bool] | None = None) -> CommandResult | None:
        """Historical result only. Same refusals as the in-process store; no handler runs."""
        if (
            not isinstance(command, Command) or not isinstance(principal, Principal) or not principal.enabled
            or type(command.expected_version) is not int or command.expected_version < 0
            or not isinstance(command.name, str) or not command.name
            or command.aggregate_type != AGGREGATE or not isinstance(command.aggregate_id, UUID)
            or not isinstance(command.idempotency_key, str)
            or not IDEMPOTENCY_PATTERN.fullmatch(command.idempotency_key)
            or not isinstance(command.payload, Mapping)
            or not isinstance(principal.tenant_id, UUID) or not isinstance(principal.actor_id, UUID)
        ):
            return None
        try:
            fingerprint = command_fingerprint(command)
        except (PlatformError, RecursionError):
            return None
        with self._connection(principal.tenant_id, write=False) as db:
            if aggregate_predicate is not None and not aggregate_predicate(
                self._aggregate(db, principal.tenant_id, command.aggregate_id)
            ):
                return None
            prior = self._prior(db, command, principal)
        if prior is None or prior[0] != fingerprint:
            return None
        result = prior[1]
        if (result.aggregate_id, result.version) != (command.aggregate_id, command.expected_version + 1):
            return None
        return result

    def record_denial(self, command: Command, principal: Principal, code: str) -> None:
        # Its own transaction: the refused command writes nothing else.
        with self._connection(principal.tenant_id, write=True) as db:
            known = db.execute("SELECT 1 FROM core.actor WHERE tenant_id=%s AND id=%s",
                               (principal.tenant_id, principal.actor_id)).fetchone()
            # core.audit_event references core.actor. Keep the denial of an unregistered
            # identity without inventing an actor for it.
            self._audit(db, command, principal, "denied", "internal",
                        (code,) if known else (code, "ACTOR_NOT_REGISTERED"), utc_now(), known=bool(known))

    def _audit(self, db, command: Command, principal: Principal, outcome: str, classification: str,
               changed_fields: tuple[str, ...], now, *, known: bool = True) -> None:
        try:
            prior_hash = self.config.chain.lock_prior_hash(db, principal.tenant_id)
        except Exception:
            raise _unavailable() from None
        if prior_hash is not None and not re.fullmatch("[0-9a-f]{64}", prior_hash):
            raise _unavailable()
        audit_id = uuid4()
        material = {
            "tenant_id": str(principal.tenant_id), "actor_id": str(principal.actor_id) if known else None,
            "action": command.name, "resource_type": command.aggregate_type,
            "resource_id": str(command.aggregate_id), "correlation_id": str(command.correlation_id),
            "outcome": outcome, "classification": classification,
            "redacted_changes": {name: "changed" for name in changed_fields},
            "occurred_at": now.isoformat(), "prior_hash": prior_hash,
        }
        event_hash = _sha256({**material, "event_id": str(audit_id)})
        material["redacted_changes"] = Jsonb(material["redacted_changes"])
        _insert(db, "core.audit_event", **material, id=audit_id, event_hash=event_hash)

    def _outbox(self, db, command: Command, principal: Principal, outcome: HandlerResult, version: int,
                now) -> tuple[UUID, ...]:
        # core.outbox is unique on (tenant, producer, key), while a caller's key belongs to
        # one actor and operation. A digest keeps two callers' equal keys apart.
        key = _sha256({"actor_id": str(principal.actor_id), "operation": command.name,
                       "idempotency_key": command.idempotency_key})
        prior_sequence = db.execute("""
            SELECT coalesce(max(sequence_no), 0) AS value FROM core.outbox
            WHERE tenant_id=%s AND producer=%s AND aggregate_type=%s AND aggregate_id=%s
        """, (principal.tenant_id, PRODUCER, AGGREGATE, command.aggregate_id)).fetchone()["value"]
        event_ids = []
        for sequence, pending in enumerate(outcome.events, start=1):
            definition = self.catalog.require(pending.event_type, producer=PRODUCER, aggregate_type=AGGREGATE)
            payload = _clone_json(dict(pending.payload))
            event_id = uuid4()
            envelope: dict[str, Any] = {
                "event_id": str(event_id), "event_type": definition.event_type,
                "schema_version": definition.schema_version, "tenant_id": str(principal.tenant_id),
                "producer": PRODUCER, "aggregate_type": AGGREGATE, "aggregate_id": str(command.aggregate_id),
                "aggregate_version": version, "sequence_no": prior_sequence + sequence,
                "occurred_at": _rfc3339(now), "emitted_at": _rfc3339(now),
                "correlation_id": str(command.correlation_id), "causation_id": _text(command.causation_id),
                "idempotency_key": f"{key}:{sequence}", "classification": definition.classification,
                "payload_sha256": _sha256(payload), "payload": payload,
            }
            self.catalog.validate(envelope)
            _insert(db, "core.outbox", **{**envelope, "payload": Jsonb(payload)})
            event_ids.append(event_id)
        return tuple(event_ids)

    # -- commands ----------------------------------------------------------------

    def execute(self, command: Command, principal: Principal, *, producer: str, handler: Handler) -> CommandResult:
        if command.expected_version < 0:
            raise PlatformError(422, "INVALID_EXPECTED_VERSION")
        if not IDEMPOTENCY_PATTERN.fullmatch(command.idempotency_key):
            raise PlatformError(428, "IDEMPOTENCY_KEY_REQUIRED")
        if producer != PRODUCER or command.aggregate_type != AGGREGATE:
            raise PlatformError(500, "MEMBER_PORTFOLIO_COMMAND_UNSUPPORTED")
        fingerprint = command_fingerprint(command)
        tenant, contract_id = principal.tenant_id, command.aggregate_id
        with self._connection(tenant, write=True) as db:
            # Absent receipts and version 0 have no row to lock. Always receipt first, then
            # workspace, so a racing replay waits for the original instead of running twice.
            for scope in (("receipt", str(principal.actor_id), command.name, command.idempotency_key),
                          ("workspace", str(contract_id))):
                db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                           (json.dumps(["member_portfolio", str(tenant), *scope]),))
            prior = self._prior(db, command, principal)
            if prior is not None:
                if prior[0] != fingerprint:
                    raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
                return prior[1]

            current, current_version = self._state(db, tenant, contract_id)
            if command.expected_version != current_version:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION",
                                    f"Expected {command.expected_version}; current version is {current_version}.")
            # Handlers edit the state they are given; keep an untouched copy to compare.
            before = empty_state() if current is None else _clone_json(current)
            outcome = handler(current, command, principal)
            if not isinstance(outcome, HandlerResult):
                raise PlatformError(500, "INVALID_HANDLER_RESULT")
            if outcome.classification not in AUDIT_CLASSIFICATIONS:
                raise PlatformError(500, "INVALID_AUDIT_CLASSIFICATION")
            if not {"authorizations", "portfolio", "source_history", "adoption_reports"} <= outcome.state.keys():
                raise PlatformError(500, "INVALID_HANDLER_RESULT")
            after = _clone_json({**empty_state(), **outcome.state})
            response = _clone_json(dict(outcome.response))
            version = current_version + 1
            now = utc_now()
            try:
                self._write(db, tenant, contract_id, before, after, version)
            except (KeyError, IndexError, TypeError):
                raise PlatformError(500, "INVALID_HANDLER_RESULT") from None
            event_ids = self._outbox(db, command, principal, outcome, version, now)
            _insert(db, "core.idempotency_record", tenant_id=tenant, actor_id=principal.actor_id,
                    operation=command.name, idempotency_key=command.idempotency_key, request_sha256=fingerprint,
                    response_status=200, completed_at=now, expires_at="infinity",
                    redacted_response=Jsonb({"aggregate_id": str(contract_id), "version": version,
                                             "response": response, "event_ids": [str(value) for value in event_ids]}))
            # Last, so the tenant-wide audit chain is locked as briefly as possible.
            self._audit(db, command, principal, "success", outcome.classification, outcome.changed_fields, now)
        return CommandResult(contract_id, version, response, event_ids)
