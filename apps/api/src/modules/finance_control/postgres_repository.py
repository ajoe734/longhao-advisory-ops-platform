"""M14 PostgreSQL unit of work for the finance_control ``StoreState``.

Schema: database/migrations, database/proposals/M14/001_finance_control.sql and
database/proposals/ux-v5/ledger/finance-control-persistence.sql. The mapping and the
open decisions are in finance-control-persistence-contract.md next to that supplement.

``for_tenant(tenant).atomic(callback)`` loads that tenant's rows, runs the callback and
writes only what changed, in one transaction with the audit, outbox, inbox and command
receipt rows. One advisory lock per tenant serializes writers, so every absence check the
service makes stays true until commit. Nothing is cached between calls, and a connection,
role or schema problem raises instead of falling back to memory.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, fields
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Callable
from uuid import UUID, uuid4

import psycopg
from psycopg import errors, sql
from psycopg.rows import dict_row
from psycopg.types.json import Json, Jsonb

from . import domain
from .automation import AutomationReview, AutomationRun, NarrationSuggestion
from .domain import (
    AccountingExport,
    ConflictError,
    ControlException,
    DependencyUnavailableError,
    DomainError,
    EvidenceExport,
    EvidenceExportManifestEntry,
    IdempotencyReceipt,
    InboxReceipt,
    Invoice,
    InvoiceLine,
    Job,
    Journal,
    JournalLine,
    LegalHold,
    ModuleAuditEvent,
    OutboxEvent,
    Payment,
    PeriodClose,
    PeriodCorrection,
    ReconciliationItem,
    Refund,
    RefundAllocation,
    RefundIntent,
    RevenueRecognition,
    RevenueRun,
    ServiceSchedule,
    Settlement,
    SettlementImport,
    StaleVersionError,
    ValidationError,
    canonical_hash,
    parse_time,
    require_uuid,
    wire_time,
)
from .repository import ContractSnapshot, RenewalInstructionNotice, StoreState, T

_SCALE = Decimal("0.000001")
_AMOUNT_LIMIT = Decimal(10) ** 14
# Approved wording for the shared audit table is still open; see the contract.
_CLASSIFICATION = {"internal": "internal", "customer_confidential": "financial", "aml_restricted": "restricted_aml"}
_OUTCOME = {"success": "success", "denied": "denied", "failed": "error"}
_ERRORS = {cls.__name__: cls for cls in (
    domain.DomainError, domain.ValidationError, domain.UnauthorizedError, domain.ForbiddenError, domain.NotFoundError,
    domain.ConflictError, domain.StaleVersionError, domain.PreconditionRequiredError, domain.DependencyUnavailableError,
)}
_READ_WRITE = (
    "finance.invoice", "finance.payment", "finance.reconciliation_item", "finance.revenue_run", "finance.refund",
    "finance.journal", "finance.accounting_export", "finance.control_exception", "finance.refund_intent",
    "finance.settlement_import", "finance.contract_snapshot", "finance.commission_notice",
    "finance.accounting_export_journal", "finance.evidence_export", "finance.legal_hold_case", "finance.control_job",
    "finance.period_correction",
    "core.outbox", "core.inbox",
)
_READ_INSERT = (
    "finance.renewal_notice",
    "finance.invoice_line", "finance.settlement", "finance.service_schedule", "finance.revenue_recognition",
    "finance.refund_allocation", "finance.journal_line", "finance.provider_callback_receipt",
    "finance.legal_hold_subject", "finance.command_response", "finance.reconciliation_automation_run",
    "finance.reconciliation_automation_review", "finance.period_close", "core.legal_hold", "core.idempotency_record",
)
# Columns that only exist after both proposals are applied.
_SCHEMA_PROBE = """
    SELECT i.invoice_type, p.provider_intent_ref, s.source_line, r.held_receipt, v.invoice_line_id,
           f.preview_sha256, a.allocation_no, x.replaces_export_id, c.created_by
    FROM finance.invoice i, finance.payment p, finance.settlement s, finance.reconciliation_item r,
         finance.service_schedule v, finance.refund f, finance.refund_allocation a, finance.accounting_export x,
         finance.control_exception c LIMIT 0
"""


def _unavailable(code: str = "persistence_unavailable", detail: str = "M14 persistence is unavailable") -> DependencyUnavailableError:
    return DependencyUnavailableError(detail, code=code)


def _require(condition: Any, code: str = "persistence_inconsistent") -> None:
    if not condition:
        raise _unavailable(code, "M14 stored finance records are incomplete or inconsistent")


class _AuditAppend(list):
    """Audit rows of this transaction. M14 may append to core.audit_event but not read it.

    Reading must fail: an empty or partial list would look like a complete audit trail.
    """

    def __iter__(self) -> Iterator[ModuleAuditEvent]:
        raise _unavailable("audit_reader_unavailable", "reading audit events requires the audit role")

    def added(self) -> list[ModuleAuditEvent]:
        return [self[index] for index in range(len(self))]

    def __deepcopy__(self, memo: dict[int, Any]) -> _AuditAppend:
        return _AuditAppend(deepcopy(self.added(), memo))


class PostgresRepository:
    """Needs a login that is a member of ``longhao_m14``, not a superuser and subject to RLS."""

    is_fake = False

    def __init__(self, dsn: str) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise RuntimeError("M14 PostgreSQL DSN is required")
        self._dsn = dsn
        try:
            with self.connection() as db:
                db.execute(_SCHEMA_PROBE)
        except DomainError:
            raise RuntimeError("M14 PostgreSQL role, schema or connection unavailable") from None

    def for_tenant(self, tenant_id: str) -> TenantRepository:
        return TenantRepository(self, require_uuid(tenant_id, "tenant_id"))

    @contextmanager
    def connection(self, *, write: bool = True):
        try:
            with psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5) as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL " + ("READ COMMITTED" if write else "REPEATABLE READ READ ONLY"))
                login = db.execute("""
                    SELECT NOT rolsuper AND NOT rolbypassrls AND pg_has_role(session_user, 'longhao_m14', 'MEMBER') AS ok
                    FROM pg_roles WHERE rolname = session_user
                """).fetchone()
                _require(login and login["ok"], "persistence_unavailable")
                db.execute("SET LOCAL ROLE longhao_m14")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL TIME ZONE 'UTC'")
                db.execute("SET LOCAL lock_timeout = '10s'")
                self._check_access(db)
                yield db
        except errors.UniqueViolation as exc:
            # The constraint name selects a fixed message. DETAIL holds business values and is never copied.
            if exc.diag.constraint_name == "ux_m14_settlement_import_statement":
                raise ConflictError("this settlement file was already imported", code="settlement_already_imported") from None
            raise ConflictError("another record already uses this identity", code="concurrent_write_conflict") from None
        except errors.ForeignKeyViolation:
            raise ValidationError("a referenced record does not exist", code="finance_reference_not_found") from None
        except errors.CheckViolation:
            raise ConflictError("the stored finance record does not allow this change", code="finance_record_rejected") from None
        except (psycopg.Error, OSError):
            raise _unavailable() from None

    @staticmethod
    def _check_access(db) -> None:
        row = db.execute("""
            SELECT bool_and(row_security_active(c.oid) AND c.relforcerowsecurity AND has_table_privilege(c.oid, 'INSERT')
                       AND (t.name = 'core.audit_event' OR has_table_privilege(c.oid, 'SELECT'))
                       AND (t.name <> ALL(%s::text[]) OR has_table_privilege(c.oid, 'UPDATE'))) AS ok
            FROM unnest(%s::text[]) AS t(name) JOIN pg_catalog.pg_class c ON c.oid = t.name::regclass
        """, (list(_READ_WRITE), [*_READ_WRITE, *_READ_INSERT, "core.audit_event"])).fetchone()
        _require(row and row["ok"], "persistence_unavailable")


@dataclass(frozen=True)
class TenantRepository:
    """One tenant's view. Queue workers take this in place of the in-memory repository."""

    repository: PostgresRepository
    tenant: str
    is_fake = False

    def for_tenant(self, tenant_id: str) -> TenantRepository:
        return self.repository.for_tenant(tenant_id)

    def atomic(self, callback: Callable[[StoreState], T]) -> T:
        with self._unit(write=True) as unit:
            # READ COMMITTED takes a new snapshot after the lock is granted, so a
            # waiting writer always sees the rows of the one before it.
            unit.db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 14))", ("m14:" + self.tenant,))
            state = unit.load()
            before = deepcopy(state)
            result = callback(state)
            unit.flush(before, state)
        return result  # only after the commit succeeded

    def read(self, callback: Callable[[StoreState], T]) -> T:
        with self._unit(write=False) as unit:
            return callback(unit.load())

    def application_customer(self, application_id: str) -> str:
        with self._unit(write=False) as unit:
            row = next(unit.rows("SELECT customer_id FROM customer.application WHERE tenant_id=%s AND id=%s", application_id), None)
        if row is None:
            raise ValidationError("application_id does not exist", code="application_not_found", field_name="application_id")
        return row["customer_id"]

    @contextmanager
    def _unit(self, *, write: bool):
        with self.repository.connection(write=write) as db:
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
            yield _Unit(db, self.tenant)


def _bind(value: Any) -> Any:
    if isinstance(value, Decimal):
        # numeric(20,6) rounds without an error, and rounding is a finance decision (BIZ-FIN-01).
        if not value.is_finite() or abs(value) >= _AMOUNT_LIMIT or value != value.quantize(_SCALE):
            raise ValidationError("amounts support at most 14 integer digits and 6 decimals", code="amount_precision_unsupported")
        return value
    if isinstance(value, (set, frozenset)):
        return Jsonb(sorted(value))
    if isinstance(value, (list, tuple, dict)):
        return Jsonb(list(value) if isinstance(value, tuple) else value)
    return value


def _midnight(value: date) -> datetime:
    return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)


def _columns(row: Any, *, skip: tuple[str, ...] = (), renamed: dict[str, str] | None = None, **extra: Any) -> dict[str, Any]:
    """A dataclass as table columns. ``extra`` adds or replaces columns."""
    names = renamed or {}
    return {**{names.get(f.name, f.name): getattr(row, f.name) for f in fields(row) if f.name not in skip}, **extra}


def _build(model: type, row: dict[str, Any], *, renamed: dict[str, str] | None = None, **extra: Any) -> Any:
    names = renamed or {}
    return model(**{f.name: extra[f.name] if f.name in extra else row[names.get(f.name, f.name)] for f in fields(model)})


_CALCULATION = ("included_schedule_ids", "exception_schedule_ids", "entries", "exceptions")
_REFUND = {"original_payment_id": "payment_id", "requested_amount": "amount", "provider_refund_ref": "provider_refund_id"}
_EXPORT = {"export_asset_id": "asset_id", "acknowledgement_ref": "external_batch_id"}
_OUTBOX = {"next_attempt_at": "available_at"}
_REVIEW = {"reviewer_id": "reviewed_by", "reviewed_at": "created_at"}
_CONTROL = {"remediation_owner_id": "owner_actor_id"}


class _Unit:
    def __init__(self, db, tenant: str) -> None:
        self.db, self.tenant = db, tenant

    # ---- statements -----------------------------------------------------------

    def rows(self, query: str, *args: Any) -> Iterator[dict[str, Any]]:
        for row in self.db.execute(query, (self.tenant, *args)):
            yield {key: str(value) if isinstance(value, UUID) else value for key, value in row.items()}

    def insert(self, table: str, **data: Any) -> None:
        _require(data.setdefault("tenant_id", self.tenant) == self.tenant)
        self.db.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(*table.split(".")), sql.SQL(",").join(map(sql.Identifier, data)),
            sql.SQL(",").join([sql.Placeholder()] * len(data)),
        ), [_bind(value) for value in data.values()])

    def update(self, table: str, key: dict[str, Any], before: dict[str, Any], after: dict[str, Any], *,
               version: tuple[int, int] | None = None) -> None:
        """Write the changed columns. ``version`` is the service's (old, new) pair.

        core.touch_version adds one per UPDATE, but one command may add several, so the
        missing steps are written first and the final values last.
        """
        ignored = {"tenant_id", "version", "created_at", "updated_at"}
        changed = {name: value for name, value in after.items() if name not in ignored and value != before[name]}
        steps = version[1] - version[0] if version else 0
        _require(steps >= 0)
        if not changed and not steps:
            return
        for _ in range(steps - 1):
            self._update(table, key, {next(iter(key)): next(iter(key.values()))})
        stored = self._update(table, key, changed or {next(iter(key)): next(iter(key.values()))},
                              version[0] + max(steps - 1, 0) if version else None)
        _require(version is None or not steps or stored == version[1])

    def _update(self, table: str, key: dict[str, Any], values: dict[str, Any], expected: int | None = None) -> int | None:
        where = {"tenant_id": self.tenant, **key, **({} if expected is None else {"version": expected})}
        cursor = self.db.execute(sql.SQL("UPDATE {} SET {} WHERE {}{}").format(
            sql.Identifier(*table.split(".")),
            sql.SQL(",").join(sql.SQL("{}=%s").format(sql.Identifier(name)) for name in values),
            sql.SQL(" AND ").join(sql.SQL("{}=%s").format(sql.Identifier(name)) for name in where),
            sql.SQL("" if expected is None else " RETURNING version"),
        ), [_bind(value) for value in (*values.values(), *where.values())])
        if cursor.rowcount != 1:
            raise StaleVersionError("resource version has changed")
        return None if expected is None else cursor.fetchone()["version"]

    # ---- load -----------------------------------------------------------------

    def load(self) -> StoreState:
        state = StoreState(audit_events=_AuditAppend())
        for load in (
            self._load_contracts, self._load_billing, self._load_settlements, self._load_revenue, self._load_refunds,
            self._load_exports, self._load_controls, self._load_messages, self._load_receipts,
        ):
            load(state)
        return state

    def _group(self, query: str, key: str) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in self.rows(query):
            grouped.setdefault(row[key], []).append(row)
        return grouped

    def _load_contracts(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM finance.contract_snapshot WHERE tenant_id=%s ORDER BY created_at, id"):
            state.contracts[self.tenant, row["contract_id"]] = _build(
                ContractSnapshot, row, ended_services={key: parse_time(at, "ended_at") for key, at in row["ended_services"].items()})
        for row in self.rows("SELECT * FROM finance.commission_notice WHERE tenant_id=%s ORDER BY created_at, id"):
            target = state.approved_commission_runs if row["notice_type"] == "run_approved" else state.commission_adjustment_receipts
            target[self.tenant, row["reference_id"]] = row["payload"]

    def _load_billing(self, state: StoreState) -> None:
        lines = self._group("SELECT * FROM finance.invoice_line WHERE tenant_id=%s ORDER BY invoice_id, line_no", "invoice_id")
        for row in self.rows("""
            SELECT i.*, (SELECT coalesce(sum(p.amount), 0) FROM finance.payment p
                         WHERE p.tenant_id = i.tenant_id AND p.invoice_id = i.id AND p.paid_at IS NOT NULL) AS paid_amount
            FROM finance.invoice i WHERE i.tenant_id=%s ORDER BY i.created_at, i.id
        """):
            # Rows written before the supplement have no source for these values. Never guess them.
            _require(None not in (row["invoice_type"], row["invoice_date"], row["due_date"]), "finance_history_incomplete")
            items = lines.get(row["id"], [])
            _require(items and all(None not in (item["service_code"], item["service_period_start"], item["service_period_end"],
                                               item["tax_code"], item["tax_mapping_version"]) for item in items),
                     "finance_history_incomplete")
            invoice = _build(Invoice, row, lines=[_build(InvoiceLine, item) for item in items])
            _require((invoice.untaxed_amount, invoice.tax_amount) == (row["untaxed_amount"], row["tax_amount"]))
            state.invoices[self.tenant, invoice.id] = invoice
            state.invoice_number_index[self.tenant, invoice.invoice_number] = invoice.id
        for row in self.rows("SELECT * FROM finance.payment WHERE tenant_id=%s ORDER BY created_at, id"):
            _require(None not in (row["method"], row["return_route"], row["checkout_url"], row["expires_at"]),
                     "finance_history_incomplete")
            payment = _build(Payment, row)
            state.payments[self.tenant, payment.id] = payment
            for ref in filter(None, (row["provider_intent_ref"], payment.provider_transaction_id)):
                state.payment_provider_index[self.tenant, payment.provider, ref] = payment.id

    def _load_settlements(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM finance.settlement_import WHERE tenant_id=%s ORDER BY created_at, id"):
            state.settlement_imports[self.tenant, row["id"]] = _build(SettlementImport, row)
        for row in self.rows("SELECT * FROM finance.settlement WHERE tenant_id=%s ORDER BY created_at, id"):
            _require(row["source_line"], "finance_history_incomplete")
            state.settlements[self.tenant, row["id"]] = _build(Settlement, row)
            state.settlement_provider_index[self.tenant, row["source_line"]["provider_transaction_ref"]] = row["id"]
        for row in self.rows("SELECT * FROM finance.reconciliation_item WHERE tenant_id=%s ORDER BY created_at, id"):
            _require(None not in (row["settlement_id"], row["difference_type"], row["expected_amount"], row["actual_amount"]),
                     "finance_history_incomplete")
            state.reconciliation_items[self.tenant, row["id"]] = _build(ReconciliationItem, row)

    def _load_revenue(self, state: StoreState) -> None:
        # Recognition allocates a limited prepayment in this order, so it has to be stable.
        for row in self.rows("""
            SELECT s.*, i.id AS invoice_id, i.currency FROM finance.service_schedule s
            LEFT JOIN finance.invoice_line l ON (l.tenant_id, l.id) = (s.tenant_id, s.invoice_line_id)
            LEFT JOIN finance.invoice i ON (i.tenant_id, i.id) = (l.tenant_id, l.invoice_id)
            WHERE s.tenant_id=%s ORDER BY s.created_at, i.id, l.line_no, s.id
        """):
            _require(row["invoice_id"], "finance_history_incomplete")
            state.service_schedules[self.tenant, row["id"]] = _build(
                ServiceSchedule, row, period_start=row["period_start"].date(), period_end=row["period_end"].date())
        lines = self._group("SELECT * FROM finance.journal_line WHERE tenant_id=%s ORDER BY journal_id, line_no", "journal_id")
        posted: dict[str, list[str]] = {}
        for row in self.rows("SELECT * FROM finance.journal WHERE tenant_id=%s ORDER BY created_at, id"):
            journal = _build(Journal, row, lines=[_build(JournalLine, line) for line in lines.get(row["id"], [])])
            state.journals[self.tenant, journal.id] = journal
            state.journal_number_index[self.tenant, journal.journal_number] = journal.id
            state.journal_source_index[self.tenant, journal.source_type, journal.source_id] = journal.id
            if journal.source_type == "revenue":
                posted.setdefault(journal.source_id, []).append(journal.id)
        for row in self.rows("SELECT * FROM finance.revenue_run WHERE tenant_id=%s ORDER BY created_at, id"):
            run = _build(RevenueRun, row, journal_ids=posted.get(row["id"], []), **{
                name: list(row["calculation_detail"].get(name, ())) for name in _CALCULATION})
            state.revenue_runs[self.tenant, run.id] = run
            state.revenue_run_key_index[self.tenant, run.run_key] = run.id
        for row in self.rows("SELECT * FROM finance.revenue_recognition WHERE tenant_id=%s ORDER BY created_at, id"):
            state.revenue_recognitions[self.tenant, row["id"]] = _build(RevenueRecognition, row)
            state.recognition_key_index[self.tenant, row["recognition_key"]] = row["id"]
        for row in self.rows("SELECT * FROM finance.period_close WHERE tenant_id=%s ORDER BY created_at, close_version"):
            state.period_closes[self.tenant, row["id"]] = _build(PeriodClose, row)
        for row in self.rows("SELECT * FROM finance.period_correction WHERE tenant_id=%s ORDER BY created_at, id"):
            state.period_corrections[self.tenant, row["id"]] = _build(PeriodCorrection, row)

    def _load_refunds(self, state: StoreState) -> None:
        parts = self._group("SELECT * FROM finance.refund_allocation WHERE tenant_id=%s ORDER BY refund_id, allocation_no", "refund_id")
        for row in self.rows("SELECT * FROM finance.refund WHERE tenant_id=%s ORDER BY created_at, id"):
            _require(None not in (row["contract_id"], row["customer_request_evidence_id"], row["calculation_policy_version"]),
                     "finance_history_incomplete")
            refund = _build(Refund, row, renamed=_REFUND, allocations=self._allocations(parts.get(row["id"], [])))
            state.refunds[self.tenant, refund.id] = refund
            state.refund_idempotency_index[self.tenant, refund.idempotency_key] = refund.id
        for row in self.rows("SELECT * FROM finance.refund_intent WHERE tenant_id=%s ORDER BY created_at, id"):
            intent = _build(RefundIntent, row, renamed={"key": "intent_key"})
            _require(intent.digest == row["body_sha256"])
            state.refund_intents[self.tenant, intent.key] = intent

    @staticmethod
    def _allocations(parts: list[dict[str, Any]]) -> list[RefundAllocation]:
        _require(parts and all(part["allocation_no"] and part["invoice_line_ref"] for part in parts), "finance_history_incomplete")
        items: dict[int, RefundAllocation] = {}
        for part in parts:
            zero = Decimal("0")
            item = items.setdefault(part["allocation_no"], RefundAllocation(part["invoice_line_ref"], zero, zero, zero, part["currency"]))
            _require((item.invoice_line_ref, item.currency) == (part["invoice_line_ref"], part["currency"]))
            if part["allocation_type"] == "unearned_prepayment":
                item.unearned_amount = part["amount"]
            elif part["allocation_type"] == "earned_revenue":
                item.earned_reversal_amount, item.recognition_id = part["amount"], part["recognition_id"]
            else:
                _require(part["allocation_type"] == "tax")
                item.tax_adjustment_amount = part["amount"]
        return list(items.values())

    def _load_exports(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM finance.accounting_export WHERE tenant_id=%s ORDER BY created_at, id"):
            _require(None not in (row["export_format"], row["currency"], row["period_start"], row["period_end"], row["debit_total"],
                                  row["credit_total"], row["account_mapping_version"], row["tax_mapping_version"]),
                     "finance_history_incomplete")
            export = _build(AccountingExport, row, renamed=_EXPORT, **{
                name: set(row[name]) for name in ("accepted_journal_ids", "rejected_journal_ids", "applied_ack_event_ids")})
            state.accounting_exports[self.tenant, export.id] = export
            state.export_hash_index[self.tenant, export.destination, export.export_sha256] = export.id
        for row in self.rows("SELECT journal_id, export_id FROM finance.accounting_export_journal WHERE tenant_id=%s"):
            state.exported_journal_index[self.tenant, row["journal_id"]] = row["export_id"]

    def _load_controls(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM finance.control_exception WHERE tenant_id=%s ORDER BY created_at, id"):
            _require(row["created_by"] and row["owner_actor_id"], "finance_history_incomplete")
            state.control_exceptions[self.tenant, row["id"]] = _build(ControlException, row, renamed=_CONTROL)
        subjects = self._group("""
            SELECT s.hold_id, h.target_id FROM finance.legal_hold_subject s
            JOIN core.legal_hold h ON (h.tenant_id, h.id) = (s.tenant_id, s.core_hold_id)
            WHERE s.tenant_id=%s ORDER BY s.hold_id, s.position
        """, "hold_id")
        for row in self.rows("SELECT * FROM finance.legal_hold_case WHERE tenant_id=%s ORDER BY created_at, id"):
            _require(subjects.get(row["id"]))
            state.legal_holds[self.tenant, row["id"]] = _build(
                LegalHold, row, subject_ids=[item["target_id"] for item in subjects[row["id"]]])
        for row in self.rows("SELECT * FROM finance.evidence_export WHERE tenant_id=%s ORDER BY created_at, id"):
            state.evidence_exports[self.tenant, row["id"]] = _build(EvidenceExport, row, manifest=[
                EvidenceExportManifestEntry(**{**item, "occurred_at": parse_time(item["occurred_at"], "occurred_at")})
                for item in row["manifest"]])
        for row in self.rows("SELECT * FROM finance.reconciliation_automation_run WHERE tenant_id=%s ORDER BY created_at, id"):
            state.automation_runs[self.tenant, row["id"]] = _build(
                AutomationRun, row, source_refs=tuple(row["source_refs"]),
                suggestions=tuple(NarrationSuggestion(**{**item, "evidence_refs": tuple(item["evidence_refs"])})
                                  for item in row["output_draft"]))
        for row in self.rows("SELECT * FROM finance.reconciliation_automation_review WHERE tenant_id=%s ORDER BY created_at, id"):
            state.automation_reviews[self.tenant, row["id"]] = _build(AutomationReview, row, renamed=_REVIEW)
        for row in self.rows("SELECT * FROM finance.control_job WHERE tenant_id=%s ORDER BY created_at, id"):
            state.jobs[self.tenant, row["id"]] = _build(Job, row)

    def _load_messages(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM core.outbox WHERE tenant_id=%s AND producer='M14' ORDER BY emitted_at, sequence_no, id"):
            event = _build(OutboxEvent, row, renamed=_OUTBOX)
            _require(event.payload_sha256 == row["payload_sha256"])
            state.outbox[self.tenant, event.event_id] = event
        for row in self.rows("SELECT * FROM core.inbox WHERE tenant_id=%s AND consumer='M14' ORDER BY received_at, id"):
            state.inbox[self.tenant, "M14", row["producer"], row["event_id"]] = _build(InboxReceipt, row)

        for row in self.rows("SELECT * FROM finance.renewal_notice WHERE tenant_id=%s ORDER BY event_id"):
            state.renewal_notices[self.tenant, row["event_id"]] = _build(
                RenewalInstructionNotice, row, contract_service_ids=tuple(row["contract_service_ids"]))
        self._check_renewals(state)

    def _check_renewals(self, state: StoreState) -> None:
        applied = {(self.tenant, row.event_id): (row.aggregate_id, row.aggregate_version)
                   for row in state.inbox.values()
                   if row.producer == "M02" and row.event_type == "contract.renewal_instruction_recorded"
                   and row.status == "applied" and row.result_code == "applied"}
        _require(applied == {key: (notice.contract_id, notice.aggregate_version)
                             for key, notice in state.renewal_notices.items()})

    def _load_receipts(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM finance.provider_callback_receipt WHERE tenant_id=%s ORDER BY recorded_at, event_id"):
            kind = row["callback_type"]
            state.webhook_receipts[self.tenant, f"{kind}:{row['event_id']}"] = {
                "payload_sha256": row["payload_sha256"], "status": row["status"], f"{kind}_id": row[f"{kind}_id"]}
        for row in self.rows("""
            SELECT r.actor_id, r.operation, r.idempotency_key, r.request_sha256, r.response_status, r.completed_at,
                   p.response, p.error
            FROM finance.command_response p
            JOIN core.idempotency_record r ON (r.tenant_id, r.id) = (p.tenant_id, p.receipt_id)
            WHERE p.tenant_id=%s ORDER BY r.completed_at, r.id
        """):
            error = row["error"]
            if error is not None:
                _require(error.get("type") in _ERRORS)
                error = _ERRORS[error["type"]](**{key: value for key, value in error.items() if key != "type"})
            state.idempotency[self.tenant, row["actor_id"], row["operation"], row["idempotency_key"]] = IdempotencyReceipt(
                self.tenant, row["actor_id"], row["operation"], row["idempotency_key"], row["request_sha256"],
                row["response_status"], row["response"], error, row["completed_at"])

    # ---- flush ----------------------------------------------------------------

    def flush(self, before: StoreState, after: StoreState) -> None:
        """Write differences in foreign key order. M14 has no DELETE grant."""
        for f in fields(StoreState):
            old, new = getattr(before, f.name), getattr(after, f.name)
            if isinstance(old, dict):
                _require(old.keys() <= new.keys() and all(key[0] == self.tenant for key in new))
        self._flush_contracts(before, after)
        self._flush_billing(before, after)
        self._flush_settlements(before, after)
        self._flush_revenue(before, after)
        self._flush_refunds(before, after)
        self._flush_exports(before, after)
        self._flush_controls(before, after)
        self._flush_messages(before, after)
        self._flush_receipts(before, after)

    @staticmethod
    def _changes(before: dict, after: dict) -> Iterator[tuple[Any, Any, Any]]:
        for key, row in after.items():
            old = before.get(key)
            if old is None or old != row:
                yield key, old, row

    def _append(self, table: str, before: dict, after: dict, columns: Callable[[Any], dict[str, Any]]) -> None:
        for _, old, row in self._changes(before, after):
            _require(old is None)  # evidence tables never change
            self.insert(table, **columns(row))

    def _save(self, table: str, before: dict, after: dict, columns: Callable[[Any], dict[str, Any]]) -> None:
        for _, old, row in self._changes(before, after):
            if old is None:
                self.insert(table, **columns(row))
            else:
                self.update(table, {"id": row.id}, columns(old), columns(row), version=(old.version, row.version))

    def _flush_contracts(self, before: StoreState, after: StoreState) -> None:
        def snapshot(row: ContractSnapshot) -> dict[str, Any]:
            return _columns(row, ended_services={key: wire_time(at) for key, at in row.ended_services.items()})

        for (_, contract_id), old, row in self._changes(before.contracts, after.contracts):
            if old is None:
                self.insert("finance.contract_snapshot", **snapshot(row))
            else:
                self.update("finance.contract_snapshot", {"contract_id": contract_id}, snapshot(old), snapshot(row))
        for kind, collection in (("run_approved", "approved_commission_runs"), ("adjustment_recorded", "commission_adjustment_receipts")):
            for (_, reference), old, payload in self._changes(getattr(before, collection), getattr(after, collection)):
                key = {"notice_type": kind, "reference_id": reference}
                if old is None:
                    self.insert("finance.commission_notice", **key, payload=payload)
                else:
                    self.update("finance.commission_notice", key, {"payload": old}, {"payload": payload})

    def _flush_billing(self, before: StoreState, after: StoreState) -> None:
        def invoice(row: Invoice) -> dict[str, Any]:
            # paid_amount is the sum of captured payments. The tax profile has no source of its own yet.
            return _columns(row, skip=("lines", "paid_amount"), untaxed_amount=row.untaxed_amount, tax_amount=row.tax_amount,
                            gross_amount=row.total_amount, issued_at=row.created_at, tax_profile_ref=row.lines[0].tax_mapping_version)

        self._save("finance.invoice", before.invoices, after.invoices, invoice)
        for key, old, row in self._changes(before.invoices, after.invoices):
            _require(old is None or old.lines == row.lines)
            for line in row.lines if old is None else ():
                self.insert("finance.invoice_line", invoice_id=row.id, description_code=line.service_code, **_columns(line))

        def payment(state: StoreState) -> Callable[[Payment], dict[str, Any]]:
            refs = {(owner, ref) for (_, _, ref), owner in state.payment_provider_index.items()}

            def columns(row: Payment) -> dict[str, Any]:
                # Capture may replace the reference issued with the intent. Settlement files may still use it.
                earlier = [ref for owner, ref in refs if owner == row.id and ref != row.provider_transaction_id]
                _require(len(earlier) <= 1)
                return _columns(row, provider_intent_ref=earlier[0] if earlier else None)
            return columns

        old_columns, new_columns = payment(before), payment(after)
        for _, old, row in self._changes(before.payments, after.payments):
            if old is None:
                self.insert("finance.payment", **new_columns(row))
            else:
                self.update("finance.payment", {"id": row.id}, old_columns(old), new_columns(row), version=(old.version, row.version))

    def _flush_settlements(self, before: StoreState, after: StoreState) -> None:
        self._save("finance.settlement_import", before.settlement_imports, after.settlement_imports, _columns)
        self._append("finance.settlement", before.settlements, after.settlements, _columns)
        self._save("finance.reconciliation_item", before.reconciliation_items, after.reconciliation_items, lambda row: _columns(
            row, source_type="settlement_import" if row.source_line else "payment_callback", source_ref=row.id,
            difference_amount=row.actual_amount - row.expected_amount))

    def _flush_revenue(self, before: StoreState, after: StoreState) -> None:
        self._append("finance.service_schedule", before.service_schedules, after.service_schedules, lambda row: _columns(
            row, skip=("invoice_id", "currency"), period_start=_midnight(row.period_start), period_end=_midnight(row.period_end)))
        for _, old, row in self._changes(before.journals, after.journals):
            _require(old is None and row.status == "posted")
            # Lines cannot join a posted journal, so it is posted last. The stored version is therefore 2.
            self.insert("finance.journal", **_columns(row, skip=("lines", "version"), status="draft", approved_by=None, posted_at=None))
            for line in row.lines:
                self.insert("finance.journal_line", journal_id=row.id, **_columns(line))
            self._update("finance.journal", {"id": row.id}, {"status": "posted", "approved_by": row.approved_by, "posted_at": row.posted_at})
        # A run has to be posted before its recognitions are accepted.
        self._save("finance.revenue_run", before.revenue_runs, after.revenue_runs, lambda row: _columns(
            row, skip=("journal_ids", *_CALCULATION), calculation_detail={name: getattr(row, name) for name in _CALCULATION}))
        self._append("finance.revenue_recognition", before.revenue_recognitions, after.revenue_recognitions, _columns)
        self._append("finance.period_close", before.period_closes, after.period_closes, _columns)
        self._save("finance.period_correction", before.period_corrections, after.period_corrections, _columns)

    def _flush_refunds(self, before: StoreState, after: StoreState) -> None:
        def intent(row: RefundIntent) -> dict[str, Any]:
            return _columns(row, renamed={"key": "intent_key"}, body_sha256=row.digest)

        opened = [(old, row) for _, old, row in self._changes(before.refund_intents, after.refund_intents)]
        for old, row in opened:
            if old is None:
                self.insert("finance.refund_intent", **{**intent(row), "status": "prepared"})
        self._save("finance.refund", before.refunds, after.refunds,
                   lambda row: _columns(row, skip=("allocations",), renamed=_REFUND))
        for _, old, row in self._changes(before.refunds, after.refunds):
            _require(old is None or old.allocations == row.allocations)
            for number, item in enumerate(row.allocations if old is None else (), start=1):
                # The unearned row is written even at zero so that no position is lost.
                parts = [("unearned_prepayment", item.unearned_amount, None)]
                if item.earned_reversal_amount:
                    parts.append(("earned_revenue", item.earned_reversal_amount, item.recognition_id))
                if item.tax_adjustment_amount:
                    parts.append(("tax", item.tax_adjustment_amount, None))
                for kind, amount, recognition in parts:
                    self.insert("finance.refund_allocation", refund_id=row.id, allocation_no=number, allocation_type=kind,
                                amount=amount, currency=item.currency, recognition_id=recognition, invoice_line_ref=item.invoice_line_ref)
        # The database accepts an intent only once its refund exists.
        for old, row in opened:
            if row.status != "prepared":
                _require(old is None or intent(old) == {**intent(row), "status": "prepared"})
                self._update("finance.refund_intent", {"intent_key": row.key, "status": "prepared"},
                             {"status": row.status, "consumed_at": datetime.now(timezone.utc)})

    def _flush_exports(self, before: StoreState, after: StoreState) -> None:
        self._save("finance.accounting_export", before.accounting_exports, after.accounting_exports, lambda row: _columns(
            row, renamed=_EXPORT, period_key=row.period_start.strftime("%Y-%m")))
        for (_, journal), old, export in self._changes(before.exported_journal_index, after.exported_journal_index):
            if old is None:
                self.insert("finance.accounting_export_journal", journal_id=journal, export_id=export)
            else:
                self._update("finance.accounting_export_journal", {"journal_id": journal}, {"export_id": export})

    def _flush_controls(self, before: StoreState, after: StoreState) -> None:
        self._save("finance.control_exception", before.control_exceptions, after.control_exceptions, lambda row: _columns(
            row, renamed=_CONTROL, resource_type="control_exception", resource_id=row.id))
        self._save("finance.legal_hold_case", before.legal_holds, after.legal_holds, lambda row: _columns(row, skip=("subject_ids",)))
        for _, old, row in self._changes(before.legal_holds, after.legal_holds):
            _require(old is None or old.subject_ids == row.subject_ids)
            if old is None:
                _require(row.status == "active")
                for position, subject in enumerate(row.subject_ids, start=1):
                    uid = str(uuid4())
                    self.insert("core.legal_hold", id=uid, target_type=row.scope, target_id=subject, action="hold",
                                reason_code=row.reason_code, actor_id=row.created_by, effective_at=row.created_at)
                    self.insert("finance.legal_hold_subject", hold_id=row.id, position=position, core_hold_id=uid)
            elif (old.status, row.status) == ("active", "released"):
                # core.legal_hold is what other modules enforce. A release is one more row per subject.
                for subject in list(self.rows("""
                    SELECT h.id, h.target_id FROM finance.legal_hold_subject s
                    JOIN core.legal_hold h ON (h.tenant_id, h.id) = (s.tenant_id, s.core_hold_id)
                    WHERE s.tenant_id=%s AND s.hold_id=%s ORDER BY s.position
                """, row.id)):
                    self.insert("core.legal_hold", target_type=row.scope, target_id=subject["target_id"], action="release",
                                reason_code=row.released_reason_code, actor_id=row.released_by, prior_hold_id=subject["id"],
                                effective_at=row.released_at)
        self._save("finance.evidence_export", before.evidence_exports, after.evidence_exports, lambda row: _columns(
            row, manifest=[{**vars(item), "occurred_at": wire_time(item.occurred_at)} for item in row.manifest]))
        self._append("finance.reconciliation_automation_run", before.automation_runs, after.automation_runs, lambda row: _columns(
            row, skip=("suggestions",), output_draft=[{**vars(item), "evidence_refs": list(item.evidence_refs)} for item in row.suggestions]))
        self._append("finance.reconciliation_automation_review", before.automation_reviews, after.automation_reviews,
                     lambda row: _columns(row, renamed=_REVIEW))
        for _, old, row in self._changes(before.jobs, after.jobs):
            if old is None:
                self.insert("finance.control_job", **_columns(row))
            else:
                changed = {name: value for name, value in _columns(row).items() if value != getattr(old, name)}
                self._update("finance.control_job", {"id": row.id}, changed)

    def _flush_messages(self, before: StoreState, after: StoreState) -> None:
        for _, old, row in self._changes(before.outbox, after.outbox):
            if old is None:
                self.insert("core.outbox", producer="M14", payload_sha256=row.payload_sha256, **_columns(row, renamed=_OUTBOX))
            else:
                self.update("core.outbox", {"event_id": row.event_id}, _columns(old, renamed=_OUTBOX), _columns(row, renamed=_OUTBOX))
        for _, old, row in self._changes(before.inbox, after.inbox):
            if old is None:
                self.insert("core.inbox", **_columns(row, skip=("aggregate_version",)), received_at=datetime.now(timezone.utc), **self._source_event(row))
            else:
                if row.aggregate_version != old.aggregate_version:
                    raise ConflictError("inbox aggregate version changed", code="source_event_mismatch")
                self.update("core.inbox", {"consumer": "M14", "producer": row.producer, "event_id": row.event_id}, _columns(old), _columns(row))

        self._check_renewals(after)
        for (_, event_id), old, notice in self._changes(before.renewal_notices, after.renewal_notices):
            _require(old is None)
            self.insert("finance.renewal_notice", event_id=event_id, **_columns(notice))

    def _source_event(self, row: InboxReceipt) -> dict[str, Any]:
        """Use the producer’s original metadata after checking the consumer receipt."""
        source = next(self.rows("""
            SELECT schema_version, aggregate_type, aggregate_version, event_type, aggregate_id, sequence_no, payload_sha256
            FROM core.outbox WHERE tenant_id=%s AND producer=%s AND event_id=%s
        """, row.producer, row.event_id), None)
        if source is None:
            raise _unavailable("source_event_not_found", "the producer's original event is not available yet")
        if any(source[name] != getattr(row, name) for name in ("event_type", "aggregate_id", "sequence_no", "payload_sha256")):
            raise ConflictError("the event does not match the producer's original", code="source_event_mismatch")
        if row.aggregate_version is not None and row.aggregate_version != source["aggregate_version"]:
            raise ConflictError("inbox aggregate version differs from the source", code="source_event_mismatch")
        return {name: source[name] for name in ("schema_version", "aggregate_type", "aggregate_version")}

    def _flush_receipts(self, before: StoreState, after: StoreState) -> None:
        for (_, key), old, row in self._changes(before.webhook_receipts, after.webhook_receipts):
            _require(old is None)
            kind, event_id = key.split(":", 1)
            self.insert("finance.provider_callback_receipt", callback_type=kind, event_id=event_id, **row)
        for event in after.audit_events.added():
            material = {
                "actor_id": event.actor_id, "action": event.action, "resource_type": event.aggregate_type,
                "resource_id": event.aggregate_id, "correlation_id": event.correlation_id,
                "outcome": _OUTCOME[event.outcome], "classification": _CLASSIFICATION[event.classification],
            }
            self.insert("core.audit_event", tenant_id=event.tenant_id, id=event.id, occurred_at=event.occurred_at,
                        event_hash=canonical_hash({**material, "occurred_at": wire_time(event.occurred_at)}), **material)
        for key, row in after.idempotency.items():
            if key in before.idempotency:
                continue  # Stored errors compare by identity, so receipts are matched by key only.
            uid = str(uuid4())
            # Receipts are kept until OPS-02 decides a period; M14 has no DELETE grant either way.
            self.insert("core.idempotency_record", id=uid, actor_id=row.actor_id, operation=row.operation, idempotency_key=row.key,
                        request_sha256=row.request_sha256, response_status=row.response_status, completed_at=row.completed_at,
                        expires_at="infinity")
            error = row.error and {"type": type(row.error).__name__, **vars(row.error)}
            # json, not jsonb: a replay returns the original key order.
            self.db.execute("INSERT INTO finance.command_response (tenant_id, receipt_id, response, error) VALUES (%s, %s, %s, %s)",
                            (self.tenant, uid, Json(row.response_value), error and Json(error)))
