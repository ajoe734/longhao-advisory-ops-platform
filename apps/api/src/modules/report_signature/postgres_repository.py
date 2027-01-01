"""PostgreSQL unit of work for M07 report signing.

Mirrors the ``atomic``/``read``/``snapshot`` contract of ``InMemoryRepository``
so ``ReportSignatureService`` and the M07 workers need no change to use it.
Bound to one tenant at construction, like ``PostgresDecisionRepository``.
Every call opens, role-checks and tears down its own connection. There is no
process cache and no in-memory fallback: a connection, role or schema problem
always raises.

A state the schema cannot hold exactly is refused, never approximated: after
writing, ``atomic`` reads the tenant back inside the same transaction and
rolls back unless it equals what the callback produced.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, fields
from datetime import timedelta
from typing import Any, Callable, Iterator, TypeVar
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .automation import ChecklistFinding, DraftAssistRun
from .domain import (
    AdvisoryReport, AuditEvent, ConflictError, DependencyUnavailableError, DomainError, ForbiddenError,
    InboxReceipt, NotFoundError, OutboxEvent, PreconditionRequiredError, ReportVersion, ReviewDecision, Signature,
    SignatureRequest, SignatureRevocation, StaleVersionError, UnauthorizedError, ValidationError, canonical_hash,
)
from .repository import StoreState
from .service import SIGNATURE_RESERVATION, _CommandReceipt

T = TypeVar("T")

_COMMANDS = [
    "create_report", "create_report_version", "record_report_review", "freeze_report_version",
    SIGNATURE_RESERVATION, "request_analyst_signature", "receive_analyst_signature", "revoke_signature",
    "query_original_signature", "request_signing_batch", "reserve_signing_batch", "signature_provider_observation", "reverify_analyst_signature",
]
_REQUESTED = "m07.request_analyst_signature"
_DECISIONS = {"approve": "approved", "request_changes": "changes_requested", "reject": "rejected"}
_DECISIONS_BACK = {stored: decision for decision, stored in _DECISIONS.items()}
# These fields live only inside the signed manifest; a second copy could drift.
_MANIFEST_FIELDS = ("channel_texts", "audience_policy", "recommendation_version_ids", "evidence_snapshot_asset_ids")
_ERRORS = {cls.__name__: cls for cls in (
    DomainError, ValidationError, UnauthorizedError, ForbiddenError, NotFoundError, ConflictError,
    StaleVersionError, PreconditionRequiredError, DependencyUnavailableError,
)}

_UPDATED = ["report.report", "report.report_version", "report.signature_request", "report.consumer_receipt", "core.outbox"]
_INSERTED = [
    "report.review_decision", "report.signature", "report.revocation", "report.superseded_candidate",
    "report.draft_assist_run", "report.command_response", "report.signature_request_origin",
    "core.idempotency_record",
]


def _unavailable() -> DependencyUnavailableError:
    return DependencyUnavailableError("report storage is temporarily unavailable", code="report_persistence_unavailable")


def _not_storable() -> ConflictError:
    return ConflictError("report state cannot be stored without loss", code="report_state_not_storable")


def _require(ok: Any) -> None:
    if not ok:
        raise _unavailable()


def _encode_error(error: DomainError | None) -> dict[str, Any] | None:
    if error is None:
        return None
    if _ERRORS.get(type(error).__name__) is not type(error):
        raise _not_storable()
    return {
        "type": type(error).__name__, "detail": error.detail, "code": error.code,
        "current_version": error.current_version, "field_name": error.field_name,
    }


def _decode_error(value: dict[str, Any] | None) -> DomainError | None:
    if value is None:
        return None
    _require(value["type"] in _ERRORS)
    return _ERRORS[value["type"]](
        value["detail"], code=value["code"], current_version=value["current_version"], field_name=value["field_name"],
    )


def _comparable(state: StoreState) -> dict[str, Any]:
    """Everything the module can read back; audit history is INSERT-only for M07."""
    values = {f.name: getattr(state, f.name) for f in fields(state) if f.name != "audit_events"}
    receipts = {}
    for key, item in state.idempotency.items():
        if type(item) is not _CommandReceipt:
            raise _not_storable()
        # Exceptions compare by identity, so compare their stored form.
        receipts[key] = {**{f.name: getattr(item, f.name) for f in fields(item)}, "error": _encode_error(item.error)}
    values["idempotency"] = receipts
    return values


def _is_uuid(value: Any) -> bool:
    try:
        return str(UUID(value)) == value
    except (TypeError, ValueError, AttributeError):
        return False


def _new(before: dict, after: dict) -> Iterator[Any]:
    return (item for key, item in after.items() if key not in before)


def _changed(before: dict, after: dict) -> Iterator[tuple[Any, Any]]:
    return ((before[key], item) for key, item in after.items() if key in before and before[key] != item)


class PostgresReportSignatureRepository:
    """No shared connection, process cache, or in-memory fallback."""

    is_fake = False

    def __init__(self, dsn: str, tenant_id: str, *, receipt_retention: timedelta) -> None:
        if not isinstance(receipt_retention, timedelta) or receipt_retention <= timedelta():
            raise RuntimeError("M07 requires a positive receipt retention interval")
        if not isinstance(dsn, str) or not dsn.strip():
            raise RuntimeError("M07 PostgreSQL repository requires a DSN")
        try:
            self.tenant_id = str(UUID(str(tenant_id)))
        except (TypeError, ValueError):
            raise RuntimeError("M07 PostgreSQL repository requires a tenant UUID") from None
        self._receipt_retention = receipt_retention
        self._dsn = dsn
        try:
            with self._connection(write=False) as db:
                # Columns added by the M07 proposals, not only the baseline tables.
                db.execute("SELECT preceding_report_id, created_by, service_updated_at FROM report.report LIMIT 0")
                db.execute("SELECT supersedes_version_id, required_review_ids, decision_scope, source_artifact_ref, "
                           "research_intake_only, service_updated_at FROM report.report_version LIMIT 0")
                db.execute("SELECT reason_code, record_no FROM report.review_decision LIMIT 0")
                db.execute("SELECT redirect_url, last_receipt_id, manual_review_flagged_at, service_updated_at "
                           "FROM report.signature_request LIMIT 0")
                db.execute("SELECT publication_withdrawal_event_id FROM report.revocation LIMIT 0")
        except DomainError:
            raise RuntimeError("M07 PostgreSQL role, schema or connection unavailable") from None

    # ---- transaction -----------------------------------------------------

    @contextmanager
    def _connection(self, *, write: bool):
        try:
            with psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5) as db:
                # Readers must see one snapshot across all tables. Writers
                # need a new snapshot after waiting for the tenant lock.
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED" if write else
                           "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL TIME ZONE 'UTC'")
                db.execute("SET LOCAL lock_timeout = '10s'")
                roles = db.execute(
                    "SELECT rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole AS privileged "
                    "FROM pg_roles WHERE rolname IN (session_user, 'longhao_m07')"
                ).fetchall()
                _require(len(roles) == 2 and not any(role["privileged"] for role in roles))
                db.execute("SET LOCAL ROLE longhao_m07")
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant_id,))
                self._check_schema(db)
                _require(db.execute("SELECT 1 FROM core.tenant WHERE id=%s", (self.tenant_id,)).fetchone())
                yield db
        # Driver diagnostics can contain DSNs, SQL arguments and row values.
        except (psycopg.IntegrityError, psycopg.DataError, UnicodeError):
            # A guard or constraint refused this content; retrying cannot help.
            raise ConflictError("report storage rejected the change", code="report_persistence_rejected") from None
        except psycopg.Error:
            raise _unavailable() from None

    @staticmethod
    def _check_schema(db) -> None:
        # core.audit_event is insert-only for a business module by platform
        # design (database/migrations/0004_database_roles.sql).
        tables = [*_UPDATED, *_INSERTED, "core.audit_event"]
        row = db.execute(
            "SELECT count(*) AS n FROM pg_class WHERE oid = ANY(%s::regclass[]) "
            "AND relrowsecurity AND relforcerowsecurity AND row_security_active(oid) "
            "AND has_table_privilege(oid, 'INSERT') "
            "AND (oid = 'core.audit_event'::regclass OR has_table_privilege(oid, 'SELECT')) "
            "AND (oid <> ALL(%s::regclass[]) OR has_table_privilege(oid, 'UPDATE')) "
            "AND NOT pg_has_role(session_user, relowner, 'MEMBER')",
            (tables, _UPDATED),
        ).fetchone()
        _require(row["n"] == len(tables))

    def atomic(self, callback: Callable[[StoreState], T]) -> T:
        with self._connection(write=True) as db:
            # Serialize every writer for this tenant, including the ones that
            # depend on a key or request not existing yet. READ COMMITTED takes
            # a fresh snapshot after the lock wait, so the load below always
            # sees the writer that committed first.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('report_signature:' || %s, 0))", (self.tenant_id,))
            state = self._load(db)
            baseline = deepcopy(state)
            result = callback(state)
            self._write(db, baseline, state)
        return result

    def read(self, callback: Callable[[StoreState], T]) -> T:
        with self._connection(write=False) as db:
            return callback(self._load(db))

    def snapshot(self) -> StoreState:
        return self.read(lambda state: state)

    # ---- load ------------------------------------------------------------

    def _rows(self, db, query: str, *args: Any) -> Iterator[dict[str, Any]]:
        # The domain keeps every identifier as a plain string.
        for row in db.execute(query, (self.tenant_id, *args)):
            yield {name: str(value) if isinstance(value, UUID) else value for name, value in row.items()}

    def _load(self, db) -> StoreState:
        state, tenant = StoreState(), self.tenant_id
        for row in self._rows(db, "SELECT * FROM report.report WHERE tenant_id=%s ORDER BY created_at, id"):
            state.reports[tenant, row["id"]] = AdvisoryReport(
                id=row["id"], tenant_id=tenant, review_case_id=row["review_case_id"], title=row["title"],
                instrument_refs=row["instrument_refs"], report_type=row["report_type"],
                report_number=row["report_number"], created_by=row["created_by"],
                preceding_report_id=row["preceding_report_id"], version=row["version"],
                created_at=row["created_at"], updated_at=row["service_updated_at"],
            )
        for row in self._rows(db, "SELECT * FROM report.revocation WHERE tenant_id=%s ORDER BY created_at, id"):
            state.revocations[tenant, row["id"]] = SignatureRevocation(
                id=row["id"], tenant_id=tenant, signature_id=row["signature_id"], reason_code=row["reason_code"],
                evidence_asset_id=row["evidence_asset_id"], effective_at=row["revoked_at"], revoked_by=row["actor_id"],
                publication_withdrawal_event_id=row["publication_withdrawal_event_id"], version=row["version"],
                created_at=row["created_at"], updated_at=row["updated_at"],
            )
        revoked = {item.signature_id: item for item in state.revocations.values()}
        for row in self._rows(db, "SELECT * FROM report.signature WHERE tenant_id=%s ORDER BY created_at, id"):
            # The signature row is append-only evidence. The version step a
            # revocation makes is therefore read from the revocation itself.
            revocation = revoked.get(row["id"])
            state.signatures[tenant, row["id"]] = Signature(**{
                **row, "version": row["version"] + (revocation is not None),
                "updated_at": revocation.created_at if revocation else row["updated_at"],
            })
        signed = {item.report_version_id: item for item in state.signatures.values()}
        for row in self._rows(
            db, "SELECT * FROM report.report_version WHERE tenant_id=%s ORDER BY report_id, report_version_no",
        ):
            manifest, signature = row["bundle_manifest"], signed.get(row["id"])
            _require(isinstance(manifest, dict) and all(name in manifest for name in _MANIFEST_FIELDS))
            state.versions[tenant, row["id"]] = ReportVersion(
                id=row["id"], tenant_id=tenant, report_id=row["report_id"], version_number=row["report_version_no"],
                source_candidate_id=row["candidate_id"], source_artifact_ref=row["source_artifact_ref"],
                report_asset_id=row["content_asset_id"], report_content_sha256=row["content_sha256"],
                bundle_manifest_asset_id=row["bundle_manifest_asset_id"], bundle_manifest=manifest,
                bundle_manifest_sha256=row["bundle_sha256"],
                **{name: deepcopy(manifest[name]) for name in _MANIFEST_FIELDS},
                valid_from=row["valid_from"], valid_until=row["valid_until"], created_by=row["created_by"],
                review_policy_version=row["review_policy_version"],
                requires_compliance_review=row["requires_compliance_review"],
                supersedes_version_id=row["supersedes_version_id"], status=row["status"], frozen_at=row["frozen_at"],
                signed_at=signature.signed_at if signature else None,
                signature_id=signature.id if signature else None,
                signed_file_sha256=signature.signed_file_sha256 if signature else None,
                required_review_ids=[str(value) for value in row["required_review_ids"] or []],
                version=row["version"], created_at=row["created_at"], updated_at=row["service_updated_at"],
                research_intake_only=row["research_intake_only"], decision_scope=row["decision_scope"],
            )
            # Rows arrive in version order, so the last one is the current one.
            state.reports[tenant, row["report_id"]].current_version_id = row["id"]
        for row in self._rows(db, "SELECT * FROM report.review_decision WHERE tenant_id=%s ORDER BY record_no"):
            _require(row["reason_code"] is not None and row["evidence_asset_id"] is not None)
            state.reviews[tenant, row["id"]] = ReviewDecision(
                id=row["id"], tenant_id=tenant, report_version_id=row["report_version_id"],
                review_type=row["review_type"], decision=_DECISIONS_BACK[row["decision"]],
                reviewer_id=row["reviewer_id"], reviewed_at=row["reviewed_at"],
                report_content_sha256=row["content_sha256"], bundle_manifest_sha256=row["bundle_sha256"],
                checklist_result_asset_id=row["evidence_asset_id"], reason_code=row["reason_code"],
                version=row["version"], created_at=row["created_at"], updated_at=row["updated_at"],
            )
        for row in self._rows(db, "SELECT * FROM report.signature_request WHERE tenant_id=%s ORDER BY created_at, id"):
            _require((row["provider_transaction_id"] is None) == (row["redirect_url"] is None))
            row["updated_at"] = row.pop("service_updated_at")
            state.signature_requests[tenant, row["id"]] = SignatureRequest(**row)
        for row in self._rows(
            db, "SELECT * FROM report.signature_request_origin WHERE tenant_id=%s ORDER BY recorded_at, audit_id",
        ):
            state.audit_events.append(AuditEvent(
                id=row["audit_id"], tenant_id=tenant, actor_id=row["actor_id"], purpose=row["purpose"],
                action=_REQUESTED, aggregate_type="signature_request", aggregate_id=row["signature_request_id"],
                aggregate_version=row["aggregate_version"], correlation_id=row["correlation_id"],
                result="succeeded", reason_code=None, recorded_at=row["recorded_at"],
            ))
        for row in self._rows(db, "SELECT candidate_id FROM report.superseded_candidate WHERE tenant_id=%s"):
            state.superseded_candidates.add((tenant, row["candidate_id"]))
        for row in self._rows(db, "SELECT * FROM report.draft_assist_run WHERE tenant_id=%s ORDER BY created_at, id"):
            row["source_refs"] = tuple(row["source_refs"])
            row["findings"] = tuple(ChecklistFinding(**item) for item in row["findings"])
            state.automation_runs[tenant, row["id"]] = DraftAssistRun(**row)
        for row in self._rows(db, "SELECT * FROM report.consumer_receipt WHERE tenant_id=%s ORDER BY recorded_at, event_id"):
            del row["recorded_at"]
            state.inbox[tenant, row["consumer"], row["producer"], row["event_id"]] = InboxReceipt(**row)
        for row in self._rows(
            db,
            "SELECT event_id, event_type, tenant_id, aggregate_type, aggregate_id, aggregate_version, sequence_no, "
            "correlation_id, causation_id, idempotency_key, classification, payload, occurred_at, emitted_at, status, "
            "attempt_count, lease_owner, lease_until, available_at AS next_attempt_at, last_error_code, payload_sha256 "
            "FROM core.outbox WHERE tenant_id=%s AND producer='M07' ORDER BY created_at, id",
        ):
            digest = row.pop("payload_sha256")
            event = OutboxEvent(**row)
            _require(event.payload_sha256 == digest)
            state.outbox[tenant, event.event_id] = event
        for row in self._rows(
            db,
            "SELECT r.actor_id, r.operation, r.idempotency_key, r.request_sha256, r.response_status, r.completed_at, "
            "c.receipt_id, c.aggregate_id, c.aggregate_version, c.response, c.error "
            "FROM core.idempotency_record r LEFT JOIN report.command_response c "
            "ON (c.tenant_id, c.receipt_id) = (r.tenant_id, r.id) "
            "WHERE r.tenant_id=%s AND r.operation = ANY(%s) ORDER BY r.created_at, r.id",
            _COMMANDS,
        ):
            _require(row["receipt_id"] is not None and row["completed_at"] is not None)
            state.idempotency[tenant, row["actor_id"], row["operation"], row["idempotency_key"]] = _CommandReceipt(
                tenant_id=tenant, actor_id=row["actor_id"], operation=row["operation"], key=row["idempotency_key"],
                request_sha256=row["request_sha256"], response_status=row["response_status"],
                response_value=row["response"], error=_decode_error(row["error"]), completed_at=row["completed_at"],
                aggregate_version=row["aggregate_version"], aggregate_id=row["aggregate_id"],
            )
        return state

    # ---- write -----------------------------------------------------------

    def _insert(self, db, table: str, **columns: Any) -> None:
        columns = {"tenant_id": self.tenant_id, **columns}
        db.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(*table.split(".")), sql.SQL(", ").join(map(sql.Identifier, columns)),
            sql.SQL(", ").join([sql.Placeholder()] * len(columns)),
        ), list(columns.values()))

    def _update(self, db, table: str, item_id: str, version: int, **columns: Any) -> None:
        # core.touch_version() advances the stored version.
        result = db.execute(sql.SQL("UPDATE {} SET {} WHERE tenant_id=%s AND id=%s AND version=%s").format(
            sql.Identifier(*table.split(".")),
            sql.SQL(", ").join(sql.SQL("{}=%s").format(sql.Identifier(name)) for name in columns),
        ), [*columns.values(), self.tenant_id, item_id, version])
        _require(result.rowcount == 1)

    def _write(self, db, before: StoreState, state: StoreState) -> None:
        owners = {event.tenant_id for event in state.audit_events}
        for f in fields(state):
            if f.name != "audit_events":
                owners.update(key[0] for key in getattr(state, f.name))
        if owners - {self.tenant_id}:
            raise ForbiddenError("report storage is bound to another tenant", code="tenant_mismatch")
        known = len(before.audit_events)
        if state.audit_events[:known] != before.audit_events:
            raise _not_storable()
        expected = _comparable(state)
        changed = expected != _comparable(before)
        if changed:
            self._write_reports(db, before, state)
            self._write_events(db, before, state)
        self._write_audit(db, before, state, state.audit_events[known:])
        # Only the columns that may legitimately move are written above. Any
        # other difference (an edited frozen field, a skipped version, a
        # deleted row, a value the column rounds) shows up here.
        if changed and _comparable(self._load(db)) != expected:
            raise _not_storable()

    def _write_reports(self, db, before: StoreState, state: StoreState) -> None:
        for item in _new(before.reports, state.reports):
            self._insert(
                db, "report.report", id=item.id, version=item.version, created_at=item.created_at,
                service_updated_at=item.updated_at, review_case_id=item.review_case_id,
                report_number=item.report_number, title=item.title, instrument_refs=Jsonb(item.instrument_refs),
                report_type=item.report_type, preceding_report_id=item.preceding_report_id, created_by=item.created_by,
            )
        for old, item in _changed(before.reports, state.reports):
            self._update(db, "report.report", item.id, old.version, service_updated_at=item.updated_at)
        for item in _new(before.versions, state.versions):
            self._insert(
                db, "report.report_version", id=item.id, version=item.version, created_at=item.created_at,
                service_updated_at=item.updated_at, report_id=item.report_id, report_version_no=item.version_number,
                candidate_id=item.source_candidate_id, source_artifact_ref=Jsonb(item.source_artifact_ref),
                content_asset_id=item.report_asset_id, content_sha256=item.report_content_sha256,
                bundle_manifest_asset_id=item.bundle_manifest_asset_id, bundle_manifest=Jsonb(item.bundle_manifest),
                bundle_sha256=item.bundle_manifest_sha256, valid_from=item.valid_from, valid_until=item.valid_until,
                created_by=item.created_by, review_policy_version=item.review_policy_version,
                requires_compliance_review=item.requires_compliance_review,
                supersedes_version_id=item.supersedes_version_id, research_intake_only=item.research_intake_only,
                decision_scope=Jsonb(item.decision_scope) if item.decision_scope is not None else None,
                **self._version_state(item),
            )
        for item in _new(before.reviews, state.reviews):
            self._insert(
                db, "report.review_decision", id=item.id, version=item.version, created_at=item.created_at,
                updated_at=item.updated_at, report_version_id=item.report_version_id, review_type=item.review_type,
                decision=_DECISIONS.get(item.decision, item.decision), reviewer_id=item.reviewer_id,
                content_sha256=item.report_content_sha256, bundle_sha256=item.bundle_manifest_sha256,
                reviewed_at=item.reviewed_at, evidence_asset_id=item.checklist_result_asset_id,
                reason_code=item.reason_code,
            )
        for item in _new(before.signature_requests, state.signature_requests):
            columns = asdict(item)
            columns["service_updated_at"] = columns.pop("updated_at")
            self._insert(db, "report.signature_request", **{**columns, "tenant_id": self.tenant_id})
        for old, item in _changed(before.signature_requests, state.signature_requests):
            updates: dict[str, Any] = {
                "status": item.status, "last_receipt_id": item.last_receipt_id,
                "manual_review_flagged_at": item.manual_review_flagged_at, "service_updated_at": item.updated_at,
            }
            if old.provider_transaction_id is None and item.provider_transaction_id is not None:
                updates.update(
                    provider=item.provider, provider_transaction_id=item.provider_transaction_id,
                    redirect_url=item.redirect_url, expires_at=item.expires_at,
                )
            self._update(db, "report.signature_request", item.id, old.version, **updates)
        # report.guard_signature needs the version still awaiting signature,
        # so the evidence goes in before the version moves to signed.
        for item in _new(before.signatures, state.signatures):
            self._insert(db, "report.signature", **{**asdict(item), "tenant_id": self.tenant_id})
        for item in _new(before.revocations, state.revocations):
            self._insert(
                db, "report.revocation", id=item.id, version=item.version, created_at=item.created_at,
                updated_at=item.updated_at, signature_id=item.signature_id, actor_id=item.revoked_by,
                reason_code=item.reason_code, revoked_at=item.effective_at, evidence_asset_id=item.evidence_asset_id,
                publication_withdrawal_event_id=item.publication_withdrawal_event_id,
            )
        for old, item in _changed(before.versions, state.versions):
            self._update(
                db, "report.report_version", item.id, old.version, service_updated_at=item.updated_at,
                **self._version_state(item),
            )

    @staticmethod
    def _version_state(item: ReportVersion) -> dict[str, Any]:
        try:
            review_ids = [UUID(value) for value in item.required_review_ids]
        except (TypeError, ValueError, AttributeError):
            raise _not_storable() from None
        return {"status": item.status, "frozen_at": item.frozen_at, "required_review_ids": review_ids}

    def _write_events(self, db, before: StoreState, state: StoreState) -> None:
        for _, candidate_id in state.superseded_candidates - before.superseded_candidates:
            self._insert(db, "report.superseded_candidate", candidate_id=candidate_id)
        for run in _new(before.automation_runs, state.automation_runs):
            if type(run) is not DraftAssistRun:
                raise _not_storable()
            self._insert(db, "report.draft_assist_run", **{
                **asdict(run), "tenant_id": self.tenant_id, "source_refs": Jsonb(list(run.source_refs)),
                "findings": Jsonb([asdict(finding) for finding in run.findings]),
            })
        for item in _new(before.inbox, state.inbox):
            self._insert(db, "report.consumer_receipt", **{**asdict(item), "tenant_id": self.tenant_id})
        for _, item in _changed(before.inbox, state.inbox):
            result = db.execute(
                "UPDATE report.consumer_receipt SET status=%s, result_code=%s, applied_at=%s "
                "WHERE tenant_id=%s AND consumer=%s AND producer=%s AND event_id=%s",
                (item.status, item.result_code, item.applied_at, self.tenant_id, item.consumer, item.producer, item.event_id),
            )
            _require(result.rowcount == 1)
        for event in _new(before.outbox, state.outbox):
            self._insert(
                db, "core.outbox", **{**event.envelope(), "tenant_id": self.tenant_id, "payload": Jsonb(event.payload)},
                **self._dispatch_state(event),
            )
        for old, event in _changed(before.outbox, state.outbox):
            columns = self._dispatch_state(event)
            result = db.execute(sql.SQL(
                "UPDATE core.outbox SET {} WHERE tenant_id=%s AND producer='M07' AND event_id=%s AND status=%s "
                "AND lease_owner IS NOT DISTINCT FROM %s AND lease_until IS NOT DISTINCT FROM %s"
            ).format(sql.SQL(", ").join(sql.SQL("{}=%s").format(sql.Identifier(name)) for name in columns)), [
                *columns.values(), self.tenant_id, event.event_id, old.status, old.lease_owner, old.lease_until,
            ])
            _require(result.rowcount == 1)
        for item in _new(before.idempotency, state.idempotency):
            locator = {"aggregate_id": item.aggregate_id, "aggregate_version": item.aggregate_version}
            receipt = db.execute(
                "INSERT INTO core.idempotency_record (tenant_id, actor_id, operation, idempotency_key, request_sha256, "
                "redacted_response, response_status, completed_at, expires_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, clock_timestamp() + %s) RETURNING id",
                (self.tenant_id, item.actor_id, item.operation, item.key, item.request_sha256, Jsonb(locator),
                 item.response_status, item.completed_at, self._receipt_retention),
            ).fetchone()
            error = _encode_error(item.error)
            self._insert(
                db, "report.command_response", receipt_id=receipt["id"], **locator, response=Jsonb(item.response_value),
                error=Jsonb(error) if error is not None else None,
            )

    @staticmethod
    def _dispatch_state(event: OutboxEvent) -> dict[str, Any]:
        return {
            "status": event.status, "attempt_count": event.attempt_count, "lease_owner": event.lease_owner,
            "lease_until": event.lease_until, "available_at": event.next_attempt_at,
            "last_error_code": event.last_error_code,
        }

    def _write_audit(self, db, before: StoreState, state: StoreState, events: list[AuditEvent]) -> None:
        for event in events:
            # A caller-supplied reference may not be a UUID; it stays in the detail.
            resource_id = event.aggregate_id if _is_uuid(event.aggregate_id) else event.id
            self._insert(
                db, "core.audit_event", id=event.id, actor_id=event.actor_id, action=event.action,
                resource_type=event.aggregate_type, resource_id=resource_id, correlation_id=event.correlation_id,
                outcome="denied" if event.result in {"rejected", event.reason_code} else "success",
                classification="internal", occurred_at=event.recorded_at, event_hash=canonical_hash(asdict(event)),
                redacted_changes=Jsonb({
                    "purpose": event.purpose, "aggregate_id": event.aggregate_id,
                    "aggregate_version": event.aggregate_version, "result": event.result,
                    "reason_code": event.reason_code,
                }),
            )
            request_key = (self.tenant_id, event.aggregate_id)
            if ((event.action, event.aggregate_type, event.result) == (_REQUESTED, "signature_request", "succeeded")
                    and request_key in state.signature_requests and request_key not in before.signature_requests):
                self._insert(
                    db, "report.signature_request_origin", signature_request_id=event.aggregate_id, audit_id=event.id,
                    actor_id=event.actor_id, purpose=event.purpose, aggregate_version=event.aggregate_version,
                    correlation_id=event.correlation_id, recorded_at=event.recorded_at,
                )
