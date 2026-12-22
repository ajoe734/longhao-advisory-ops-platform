"""M11 PostgreSQL unit of work with the ``InMemoryRepository`` contract.

``atomic``/``read``/``snapshot`` take the same callbacks as ``.repository``, so
``OwnershipPoolService`` and the M11 workers need no change. One instance serves
one tenant, chosen by the trusted host. Every call opens, role-checks and closes
its own connection and rebuilds ``StoreState`` from the database; there is no
process cache and no in-memory fallback. Schema: the shared migrations,
database/proposals/M11/001 and
database/proposals/ux-v5/attribution/ownership-pool-persistence.sql.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, fields, replace
from datetime import datetime, timedelta
from functools import cached_property
from typing import Any, Callable, Protocol
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import domain
from .domain import (
    Assignment,
    AuditEvent,
    ClaimEvidence,
    ConflictError,
    ContractWindow,
    DependencyUnavailableError,
    DomainError,
    EmployeeDeparture,
    IdempotencyReceipt,
    InboxReceipt,
    Job,
    OutboxEvent,
    PolicyVersion,
    PoolEntry,
    PoolEvaluation,
    StaleVersionError,
    ValidationError,
    canonical_hash,
    new_id,
    utc_now,
    wire_time,
)
from .repository import StoreState, T


# core.idempotency_record is shared by every module; these are M11's operationIds.
_OPERATIONS = frozenset({
    "create_company_pool_policy",
    "approve_company_pool_policy",
    "assign_maintenance_owner",
    "claim_pool_customer",
    "release_maintenance_owner",
    "record_employee_departure",
    "evaluate_company_pool",
})
# Baseline rows written before the four-value wire enum (database/proposals/M11/001).
_LEGACY_ENTRY_REASONS = {"staff_departure": "employee_departure", "all_paid_services_lapsed": "paid_service_lapse"}
# core.inbox needs these but InboxReceipt has no such fields. The consumer only
# accepts schema 1.0.0; version 0 means "not provided", never a real version.
_INBOX_SCHEMA_VERSION = "1.0.0"
_INBOX_AGGREGATE_VERSION_UNKNOWN = 0

_TABLES = (
    "ownership.policy_version", "ownership.assignment", "ownership.pool_entry", "ownership.employee_departure",
    "ownership.pool_evaluation", "ownership.contract_window", "ownership.contract_service_end", "ownership.job",
    "ownership.outbox_redrive", "ownership.claim_receipt_evidence",
    "core.outbox", "core.inbox", "core.idempotency_record", "core.audit_event",
)
_UPDATABLE = (
    "ownership.policy_version", "ownership.assignment", "ownership.pool_entry", "ownership.contract_window",
    "ownership.contract_service_end", "ownership.job", "core.outbox", "core.inbox",
)


class ProtectionPort(Protocol):
    """Host-managed authenticated encryption (same shape as M01's port).

    ``tenant`` and ``purpose`` must be bound as associated data.
    """

    is_fake: bool

    def seal(self, tenant: str, purpose: str, plaintext: bytes) -> tuple[str, bytes]: ...

    def unseal(self, tenant: str, purpose: str, key_ref: str, ciphertext: bytes) -> bytes: ...


class AutomationStorageUnsupported(DependencyUnavailableError):
    """Handoff-assistant drafts are outside this adapter; refuse, never drop."""

    code = "automation_storage_unsupported"
    retryable = False


class _StoredClaimEvidence(ClaimEvidence):
    """Unseals the original claim bytes only when a receipt lookup needs them."""

    def __init__(self, pool_entry_id: str, expected_version: int, unseal: Callable[[], bytes | None]) -> None:
        for name, value in (("pool_entry_id", pool_entry_id), ("expected_version", expected_version), ("_unseal", unseal)):
            object.__setattr__(self, name, value)

    @cached_property
    def raw_body(self) -> bytes | None:
        return self._unseal()

    def __eq__(self, other: object) -> bool:
        if self is other:
            return True
        return isinstance(other, ClaimEvidence) and (
            self.pool_entry_id, self.expected_version, self.raw_body,
        ) == (other.pool_entry_id, other.expected_version, other.raw_body)

    __hash__ = ClaimEvidence.__hash__

    def __deepcopy__(self, memo: dict) -> _StoredClaimEvidence:
        return self


class _CallbackOSError(Exception):
    """Carries a callback's own OSError past the connection error mapping."""


def _call(callback: Callable[[StoreState], T], state: StoreState) -> T:
    try:
        return callback(state)
    except OSError as exc:
        raise _CallbackOSError from exc


def _unavailable() -> DependencyUnavailableError:
    # Driver diagnostics can contain DSNs, SQL arguments and row values.
    return DependencyUnavailableError("M11 persistence is unavailable", code="persistence_unavailable")


def _require(ok: Any) -> None:
    if not ok:
        raise _unavailable()


def _columns(item: Any, names: str) -> dict[str, Any]:
    return {name: getattr(item, name) for name in names.split()}


def _model(cls: type, row: dict[str, Any], **extra: Any) -> Any:
    return cls(**{f.name: row[f.name] for f in fields(cls) if f.name in row and f.name not in extra}, **extra)


class PostgresRepository:
    """Durable M11 repository bound to one tenant."""

    is_fake = False

    def __init__(self, dsn: str, tenant_id: str, protection: ProtectionPort, *, receipt_retention: timedelta) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise RuntimeError("M11 PostgreSQL DSN is required")
        try:
            self.tenant_id = str(UUID(str(tenant_id)))
        except ValueError:
            raise RuntimeError("M11 PostgreSQL repository requires a tenant UUID") from None
        if type(getattr(protection, "is_fake", None)) is not bool or not all(
            callable(getattr(protection, name, None)) for name in ("seal", "unseal")
        ):
            raise RuntimeError("M11 claim protection adapter is required")
        if not isinstance(receipt_retention, timedelta) or receipt_retention <= timedelta():
            raise RuntimeError("M11 requires a positive receipt retention interval")
        self._dsn = dsn
        self.protection = protection
        # The production host must reject this; see the contract's host section.
        self.synthetic_only = protection.is_fake
        self.receipt_retention = receipt_retention
        try:
            self.read(lambda state: None)
        except DomainError:
            raise RuntimeError("M11 PostgreSQL role, schema, tenant or connection unavailable") from None

    def atomic(self, callback: Callable[[StoreState], T]) -> T:
        with self._connection(write=True) as db:
            # Serializes every M11 writer of this tenant, including decisions
            # based on absence (no receipt yet, no current owner yet). READ
            # COMMITTED then reloads whatever the previous writer committed.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('ownership_pool:' || %s, 11))", (self.tenant_id,))
            unit = _Unit(self, db)
            state = unit.load()
            before = deepcopy(state)
            result = _call(callback, state)
            unit.flush(before, state)
        return deepcopy(result)

    def read(self, callback: Callable[[StoreState], T]) -> T:
        with self._connection(write=False) as db:
            return deepcopy(_call(callback, _Unit(self, db).load()))

    def snapshot(self) -> StoreState:
        return self.read(lambda state: state)

    @contextmanager
    def _connection(self, *, write: bool):
        try:
            with psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5) as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED" if write else
                           "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL TIME ZONE 'UTC'")
                db.execute("SET LOCAL lock_timeout = '10s'")
                self._assume_role(db)
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant_id,))
                _require(db.execute("SELECT 1 FROM core.tenant WHERE id=%s", (self.tenant_id,)).fetchone())
                yield db
        except _CallbackOSError as failed:
            raise failed.__cause__
        except (psycopg.Error, OSError):
            raise _unavailable() from None

    @staticmethod
    def _assume_role(db) -> None:
        roles = db.execute(
            "SELECT rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole AS privileged "
            "FROM pg_roles WHERE rolname IN (session_user, 'longhao_m11')"
        ).fetchall()
        _require(len(roles) == 2 and not any(role["privileged"] for role in roles))
        db.execute("SET LOCAL ROLE longhao_m11")
        row = db.execute(
            "SELECT count(*) AS n FROM unnest(%s::text[]) AS t(name) JOIN pg_class c ON c.oid = t.name::regclass "
            "WHERE c.relrowsecurity AND c.relforcerowsecurity AND row_security_active(c.oid) "
            "AND NOT pg_has_role(session_user, c.relowner, 'MEMBER') AND has_table_privilege(c.oid, 'INSERT') "
            # core.audit_event is insert-only for business modules (0004_database_roles.sql).
            "AND (t.name = 'core.audit_event' OR has_table_privilege(c.oid, 'SELECT')) "
            "AND (t.name <> ALL(%s::text[]) OR has_table_privilege(c.oid, 'UPDATE'))",
            (list(_TABLES), list(_UPDATABLE)),
        ).fetchone()
        _require(row["n"] == len(_TABLES))


class _Unit:
    """Loads one tenant's state and writes back only what the callback changed."""

    def __init__(self, repository: PostgresRepository, db) -> None:
        self.repository, self.db, self.tenant = repository, db, repository.tenant_id
        # Row versions of records whose domain model carries no version.
        self._versions: dict[tuple[str, str], int] = {}

    # ---- load ---------------------------------------------------------------

    def _rows(self, query: str, *args: Any):
        # Domain identifiers are plain strings.
        for row in self.db.execute(query, (self.tenant, *args)):
            yield {name: str(value) if isinstance(value, UUID) else value for name, value in row.items()}

    def load(self) -> StoreState:
        state = StoreState()
        tenant = self.tenant
        for row in self._rows("SELECT * FROM ownership.policy_version WHERE tenant_id=%s ORDER BY created_at, id"):
            state.policies[tenant, row["id"]] = _model(PolicyVersion, row)
        for row in self._rows("SELECT * FROM ownership.assignment WHERE tenant_id=%s ORDER BY created_at, id"):
            state.assignments[tenant, row["id"]] = _model(Assignment, row)
        for row in self._rows(
            "SELECT e.*, a.policy_version_id FROM ownership.pool_entry e JOIN ownership.assignment a "
            "ON (a.tenant_id, a.id) = (e.tenant_id, e.assignment_id) WHERE e.tenant_id=%s ORDER BY e.created_at, e.id"
        ):
            state.pool_entries[tenant, row["id"]] = _model(
                PoolEntry, row,
                entry_reason=_LEGACY_ENTRY_REASONS.get(row["reason_code"], row["reason_code"]),
                policy_version=state.policies[tenant, row["policy_version_id"]].wire_code,
            )
        for row in self._rows("SELECT * FROM ownership.employee_departure WHERE tenant_id=%s ORDER BY recorded_at, id"):
            state.departures[tenant, row["id"]] = _model(EmployeeDeparture, row)
        for row in self._rows("SELECT * FROM ownership.pool_evaluation WHERE tenant_id=%s ORDER BY created_at, id"):
            state.evaluations[tenant, row["id"]] = _model(
                PoolEvaluation, row, policy_version=state.policies[tenant, row["policy_version_id"]].wire_code,
            )
        for row in self._rows("SELECT * FROM ownership.contract_window WHERE tenant_id=%s"):
            state.contracts[tenant, row["contract_id"]] = _model(ContractWindow, row, service_ended_ats={
                service: datetime.fromisoformat(ended_at) for service, ended_at in row["service_ended_ats"].items()
            })
        for row in self._rows("SELECT * FROM ownership.contract_service_end WHERE tenant_id=%s"):
            state.service_ends[tenant, row["contract_service_id"]] = (row["contract_id"], row["ended_at"])
        for row in self._rows("SELECT * FROM ownership.job WHERE tenant_id=%s ORDER BY created_at, id"):
            state.jobs[tenant, row["id"]] = _model(Job, row)
            self._versions["ownership.job", row["id"]] = row["version"]
        self._load_events(state)
        self._load_receipts(state)
        # core.audit_event is insert-only for this role, so ``audit_events``
        # holds only the rows the current callback appends.
        state.policy_by_code, state.current_assignment, state.pool_entry_by_assignment = self._indexes(state)
        return state

    def _load_events(self, state: StoreState) -> None:
        redrives = {
            row["event_id"]: row["reason"] for row in self._rows(
                "SELECT DISTINCT ON (event_id) event_id, reason FROM ownership.outbox_redrive "
                "WHERE tenant_id=%s ORDER BY event_id, recorded_at DESC, id"
            )
        }
        for row in self._rows(
            "SELECT * FROM core.outbox WHERE tenant_id=%s AND producer='M11' ORDER BY created_at, event_id"
        ):
            event = _model(
                OutboxEvent, row, next_attempt_at=row["available_at"], redrive_reason=redrives.get(row["event_id"]),
            )
            _require(event.payload_sha256 == row["payload_sha256"])
            state.outbox[self.tenant, event.event_id] = event
            self._versions["core.outbox", event.event_id] = row["version"]
        for row in self._rows("SELECT * FROM core.inbox WHERE tenant_id=%s AND consumer='M11'"):
            receipt = _model(InboxReceipt, row)
            state.inbox[self.tenant, receipt.consumer, receipt.producer, receipt.event_id] = receipt
            self._versions["core.inbox", self._inbox_key(receipt)] = row["version"]

    def _load_receipts(self, state: StoreState) -> None:
        for row in self._rows(
            "SELECT r.*, r.expires_at <= clock_timestamp() AS expired, e.receipt_id, e.pool_entry_id, "
            "e.expected_version, e.body_ciphertext, e.key_version FROM core.idempotency_record r "
            "LEFT JOIN ownership.claim_receipt_evidence e ON (e.tenant_id, e.receipt_id) = (r.tenant_id, r.id) "
            "WHERE r.tenant_id=%s AND r.operation = ANY(%s) ORDER BY r.created_at, r.id", sorted(_OPERATIONS),
        ):
            response = row["redacted_response"]
            _require(row["completed_at"] and isinstance(response, dict))
            state.idempotency[self.tenant, row["actor_id"], row["operation"], row["idempotency_key"]] = _model(
                IdempotencyReceipt, row,
                key=row["idempotency_key"],
                response_value=response["value"],
                error=self._decode_error(response["error"]),
                aggregate_version=response["aggregate_version"],
                claim_evidence=self._claim_evidence(row) if row["receipt_id"] else None,
            )

    def _claim_evidence(self, row: dict[str, Any]) -> _StoredClaimEvidence:
        tenant, protection = self.tenant, self.repository.protection
        purpose = self._claim_purpose(
            row["id"], row["actor_id"], row["idempotency_key"], row["request_sha256"],
            row["pool_entry_id"], row["expected_version"],
        )

        def unseal() -> bytes | None:
            # Missing, expired and undecryptable originals all stay unconfirmable
            # (claim-receipt-contract.md §3); the stored outcome still replays.
            if row["body_ciphertext"] is None or row["expired"]:
                return None
            try:
                return protection.unseal(tenant, purpose, row["key_version"], bytes(row["body_ciphertext"]))
            except Exception:
                return None

        return _StoredClaimEvidence(row["pool_entry_id"], row["expected_version"], unseal)

    @staticmethod
    def _claim_purpose(receipt_id: str, actor_id: str, key: str, request_sha256: str, entry_id: str, version: int) -> str:
        return "m11-claim-body:" + canonical_hash([receipt_id, actor_id, key, request_sha256, entry_id, version])

    @staticmethod
    def _decode_error(value: dict[str, Any] | None) -> DomainError | None:
        if value is None:
            return None
        error_type = getattr(domain, value["type"], None)
        _require(isinstance(error_type, type) and issubclass(error_type, DomainError))
        return error_type(value["detail"], **{k: value[k] for k in ("code", "current_version", "field_name")})

    @staticmethod
    def _inbox_key(receipt: InboxReceipt) -> str:
        return f"{receipt.producer}:{receipt.event_id}"

    @staticmethod
    def _indexes(state: StoreState) -> tuple[dict, dict, dict]:
        return (
            {(tenant, policy.wire_code): policy.id for (tenant, _), policy in state.policies.items()},
            {(tenant, item.customer_id): item.id for (tenant, _), item in state.assignments.items() if item.valid_until is None},
            {(tenant, entry.assignment_id): entry.id for (tenant, _), entry in state.pool_entries.items()},
        )

    # ---- flush --------------------------------------------------------------

    def flush(self, before: StoreState, state: StoreState) -> None:
        if state.automation_runs or state.automation_reviews:
            raise AutomationStorageUnsupported("handoff automation records cannot be stored by this repository")
        # The indexes are derived on load; a callback that left them out of step
        # with the rows would read back differently after a restart.
        _require((state.policy_by_code, state.current_assignment, state.pool_entry_by_assignment) == self._indexes(state))
        try:
            self._save_ownership(before, state)
            self._save_events(before, state)
            self._save_records(before, state)
            self._save_receipts(before, state)
            self._save_audit(state)
        except psycopg.errors.ForeignKeyViolation:
            raise ConflictError("a referenced record does not exist", code="ownership_reference_missing") from None
        except (psycopg.errors.UniqueViolation, psycopg.errors.CheckViolation):
            raise ConflictError("the change conflicts with stored ownership rules", code="ownership_rule_conflict") from None
        except (psycopg.DataError, UnicodeError):
            raise ValidationError("a value cannot be stored") from None

    @staticmethod
    def _changes(before: dict, after: dict) -> list[tuple[Any, Any]]:
        """(old, new) pairs, updates first so an interval closes before its successor opens."""
        _require(before.keys() <= after.keys())  # nothing in M11 is ever deleted
        changed = [(before.get(key), item) for key, item in after.items() if item != before.get(key)]
        return sorted(changed, key=lambda pair: pair[0] is None)

    def _insert(self, table: str, values: dict[str, Any]) -> None:
        # The record's own tenant_id is written so forced RLS rejects a foreign one.
        self.db.execute(
            sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(*table.split(".")), sql.SQL(",").join(map(sql.Identifier, values)),
                sql.SQL(",").join([sql.Placeholder()] * len(values)),
            ),
            tuple(values.values()),
        )

    def _update(
        self, table: str, old: Any, item: Any, names: str, *, where: dict[str, Any], version: int, **renamed: str,
    ) -> None:
        """Version-checked update of ``names``; any other changed field is refused."""
        derived = {f.name for f in fields(item)} & {"version", "updated_at"}
        writable = [*names.split(), *renamed]
        _require(replace(old, **{name: getattr(item, name) for name in (*writable, *derived)}) == item)
        _require("version" not in derived or item.version == version + 1)
        # core.touch_version() sets version and updated_at.
        values = {renamed.get(name, name): getattr(item, name) for name in writable}
        where = {"tenant_id": item.tenant_id, **where, "version": version}
        result = self.db.execute(
            sql.SQL("UPDATE {} SET {} WHERE {}").format(
                sql.Identifier(*table.split(".")),
                sql.SQL(",").join(sql.SQL("{}=%s").format(sql.Identifier(name)) for name in values),
                sql.SQL(" AND ").join(sql.SQL("{}=%s").format(sql.Identifier(name)) for name in where),
            ),
            (*values.values(), *where.values()),
        )
        if result.rowcount != 1:
            raise StaleVersionError("resource version has changed")

    def _save_ownership(self, before: StoreState, state: StoreState) -> None:
        for old, policy in self._changes(before.policies, state.policies):
            if old:
                self._update("ownership.policy_version", old, policy, "approval_status approved_by approved_at",
                             where={"id": policy.id}, version=old.version)
            else:
                self._insert("ownership.policy_version", asdict(policy))
        for old, item in self._changes(before.assignments, state.assignments):
            if item.valid_until is not None and item.valid_until <= item.valid_from:
                # The table forbids empty intervals; the service only rejects negative ones.
                raise ValidationError(
                    "effective time must be after the interval's valid_from",
                    code="invalid_interval_order", field_name="effective_from",
                )
            if old:
                self._update("ownership.assignment", old, item, "valid_until end_state",
                             where={"id": item.id}, version=old.version)
            else:
                self._insert("ownership.assignment", asdict(item))
        for old, entry in self._changes(before.pool_entries, state.pool_entries):
            if old:
                self._update(
                    "ownership.pool_entry", old, entry,
                    "state suppressed_reason claimed_by claimed_at claim_activity_id first_contact_due_at",
                    where={"id": entry.id}, version=old.version,
                )
                continue
            values = asdict(entry)
            values["reason_code"] = values.pop("entry_reason")
            values["evaluation_snapshot"] = Jsonb(entry.evaluation_snapshot)
            # Both policy fields are read back through the entry's assignment.
            assignment = state.assignments[entry.tenant_id, entry.assignment_id]
            policy = state.policies[entry.tenant_id, values.pop("policy_version_id")]
            _require(assignment.policy_version_id == policy.id and values.pop("policy_version") == policy.wire_code)
            self._insert("ownership.pool_entry", values)

    def _save_events(self, before: StoreState, state: StoreState) -> None:
        for old, event in self._changes(before.outbox, state.outbox):
            if old:
                self._update(
                    "core.outbox", replace(old, redrive_reason=event.redrive_reason), event,
                    "status lease_owner lease_until attempt_count last_error_code",
                    where={"event_id": event.event_id, "producer": "M11"},
                    version=self._versions["core.outbox", event.event_id], next_attempt_at="available_at",
                )
            else:
                self._insert("core.outbox", {
                    **event.envelope(), "payload": Jsonb(event.payload), "available_at": event.next_attempt_at,
                    **_columns(event, "status lease_owner lease_until attempt_count last_error_code"),
                })
            if event.redrive_reason and event.redrive_reason != (old and old.redrive_reason):
                self._insert("ownership.outbox_redrive", {
                    "tenant_id": event.tenant_id, "event_id": event.event_id, "reason": event.redrive_reason,
                })
        for old, receipt in self._changes(before.inbox, state.inbox):
            if old:
                key = self._inbox_key(receipt)
                self._update("core.inbox", old, receipt, "status result_code applied_at",
                             where=_columns(receipt, "consumer producer event_id"), version=self._versions["core.inbox", key])
            else:
                self._insert("core.inbox", {
                    **asdict(receipt), "schema_version": _INBOX_SCHEMA_VERSION,
                    "aggregate_version": _INBOX_AGGREGATE_VERSION_UNKNOWN, "received_at": utc_now(),
                })

    def _save_records(self, before: StoreState, state: StoreState) -> None:
        for old, departure in self._changes(before.departures, state.departures):
            _require(not old)
            self._insert("ownership.employee_departure", asdict(departure))
        for old, evaluation in self._changes(before.evaluations, state.evaluations):
            _require(not old)
            values = asdict(evaluation)
            policy = state.policies[evaluation.tenant_id, evaluation.policy_version_id]
            _require(values.pop("policy_version") == policy.wire_code)
            self._insert("ownership.pool_evaluation", {**values, "evaluated": Jsonb(evaluation.evaluated)})
        for _, window in self._changes(before.contracts, state.contracts):
            self._upsert("ownership.contract_window", "contract_id", {
                **asdict(window),
                "service_ended_ats": Jsonb({key: wire_time(value) for key, value in window.service_ended_ats.items()}),
            })
        for (tenant, service_id), value in state.service_ends.items():
            if before.service_ends.get((tenant, service_id)) != value:
                self._upsert("ownership.contract_service_end", "contract_service_id", {
                    "tenant_id": tenant, "contract_service_id": service_id, "contract_id": value[0], "ended_at": value[1],
                })
        for old, job in self._changes(before.jobs, state.jobs):
            if old:
                self._update(
                    "ownership.job", old, job,
                    "status attempt_count lease_owner lease_until next_attempt_at last_error_code redrive_reason",
                    where={"id": job.id}, version=self._versions["ownership.job", job.id],
                )
            else:
                self._insert("ownership.job", {**asdict(job), "payload": Jsonb(job.payload)})

    def _upsert(self, table: str, key: str, values: dict[str, Any]) -> None:
        """Read-model rows have no version; the tenant lock orders their writers."""
        self.db.execute(
            sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT (tenant_id, {}) DO UPDATE SET {}").format(
                sql.Identifier(*table.split(".")), sql.SQL(",").join(map(sql.Identifier, values)),
                sql.SQL(",").join([sql.Placeholder()] * len(values)), sql.Identifier(key),
                sql.SQL(",").join(
                    sql.SQL("{0}=EXCLUDED.{0}").format(sql.Identifier(name)) for name in values if name not in {"tenant_id", key}
                ),
            ),
            tuple(values.values()),
        )

    def _save_receipts(self, before: StoreState, state: StoreState) -> None:
        for old, receipt in self._changes(before.idempotency, state.idempotency):
            _require(not old and receipt.operation in _OPERATIONS)
            receipt_id = new_id()
            error = receipt.error and {
                "type": type(receipt.error).__name__, **_columns(receipt.error, "detail code current_version field_name"),
            }
            self._insert("core.idempotency_record", {
                "id": receipt_id, "idempotency_key": receipt.key,
                **_columns(receipt, "tenant_id actor_id operation request_sha256 response_status completed_at"),
                "redacted_response": Jsonb({
                    "value": receipt.response_value, "aggregate_version": receipt.aggregate_version, "error": error,
                }),
                "expires_at": receipt.completed_at + self.repository.receipt_retention,
            })
            evidence = receipt.claim_evidence
            if evidence is None:
                continue
            key_version = ciphertext = None
            if evidence.raw_body is not None:
                purpose = self._claim_purpose(
                    receipt_id, receipt.actor_id, receipt.key, receipt.request_sha256,
                    evidence.pool_entry_id, evidence.expected_version,
                )
                try:
                    key_version, ciphertext = self.repository.protection.seal(receipt.tenant_id, purpose, evidence.raw_body)
                except Exception:
                    # An unsealable original must not commit a claim nobody can confirm.
                    raise _unavailable() from None
            self._insert("ownership.claim_receipt_evidence", {
                "tenant_id": receipt.tenant_id, "receipt_id": receipt_id, "pool_entry_id": evidence.pool_entry_id,
                "expected_version": evidence.expected_version, "body_ciphertext": ciphertext, "key_version": key_version,
            })

    def _save_audit(self, state: StoreState) -> None:
        for event in state.audit_events:
            self._insert("core.audit_event", _audit_row(event))


def _audit_row(event: AuditEvent) -> dict[str, Any]:
    """Every AuditEvent field survives; reads without an aggregate use their own id."""
    return {
        **_columns(event, "tenant_id id actor_id action correlation_id"),
        "resource_type": event.aggregate_type,
        "resource_id": event.aggregate_id or event.id,
        "outcome": "denied" if event.reason_code or event.result == "rejected" else "success",
        "classification": "personal",
        "redacted_changes": Jsonb(_columns(event, "aggregate_id aggregate_version purpose result reason_code")),
        "occurred_at": event.recorded_at,
        "event_hash": canonical_hash(asdict(event)),
    }
