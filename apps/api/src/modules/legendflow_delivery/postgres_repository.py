"""M09 PostgreSQL unit of work against database/proposals/ux-v5/delivery/persistence.sql.

A callback sees a fresh, tenant-scoped working set built by ``Scope.area``.
Only changed rows are written, inside one DB transaction that also commits
the idempotency receipt, inbox receipt and audit/outbox rows the callback
produced. No connection, cache or transaction survives a call. This adapter
never falls back to an in-process store: any connection, role or schema
problem raises ``DependencyUnavailableError`` (mapped to HTTP 503 by the
service layer) instead of silently degrading.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, fields
from datetime import datetime
import json
from typing import Any, Callable
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .automation import AutomationReview, AutomationRun, ExceptionSummary
from .domain import (
    AuditEvent,
    ChannelBinding,
    CommunicationPreference,
    ConflictError,
    Delivery,
    DeliveryAttempt,
    DeliveryReceiptRecord,
    DependencyUnavailableError,
    DispatchJob,
    EntitlementProjection,
    IdempotencyReceipt,
    InboxReceipt,
    OutboxEvent,
    PublicationProjection,
    StaleVersionError,
    WebhookNonceReceipt,
    canonical_hash,
    require_uuid,
    utc_now,
)
from .repository import PendingSend, Scope, StoreState, T


#: InboxReceipt (unlike core.inbox) never carries aggregate_type -- it is
#: never read back by any consumer decision, only written for the shared
#: table's NOT NULL column and operator-facing audit.
_INBOX_AGGREGATE_TYPE = {
    "customer.identity_linked": "customer", "customer.consent_changed": "customer",
    "contract.terminated": "contract", "entitlement.changed": "entitlement",
    "report.signature_revoked": "signature", "publication.created": "publication",
    "publication.withdrawn": "publication", "publication.corrected": "publication",
    "crm.suppression_changed": "suppression",
}


def _require(condition: Any) -> None:
    if not condition:
        raise DependencyUnavailableError("M09 storage evidence unavailable or inconsistent", code="persistence_unavailable")


def _values(model: type, row: dict[str, Any]) -> dict[str, Any]:
    return {f.name: row[f.name] for f in fields(model) if f.name in row}


def _changed(before: dict, after: dict):
    for key, item in after.items():
        if item != before.get(key):
            yield before.get(key), item


class PostgresRepository:
    """Durable, cross-process adapter composition wires in instead of the in-memory fake.

    Required non-privileged connection role: a member of ``longhao_m09`` that
    is not a superuser and does not bypass row-level security. The role
    check and an RLS-enforcement check both run on every connection; a role
    or schema mismatch raises before any statement that could touch data.
    """

    is_fake = False

    def __init__(self, dsn: str) -> None:
        if not dsn.strip():
            raise RuntimeError("M09 PostgreSQL DSN is required")
        self._dsn = dsn
        try:
            with self._connection() as db:
                self._check_schema(db)
        except (DependencyUnavailableError, psycopg.Error):
            raise RuntimeError("M09 PostgreSQL role, schema or connection unavailable") from None

    @contextmanager
    def _connection(self, *, write: bool = True):
        try:
            with psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5) as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED" if write else
                           "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                login = db.execute("""
                    SELECT NOT rolsuper AND NOT rolbypassrls AND pg_has_role(session_user,'longhao_m09','MEMBER') AS ok
                    FROM pg_roles WHERE rolname=session_user
                """).fetchone()
                _require(login and login["ok"])
                db.execute("SET LOCAL ROLE longhao_m09")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL TIME ZONE 'UTC'")
                db.execute("SET LOCAL lock_timeout = '10s'")
                self._check_role_access(db)
                yield db
        except (psycopg.Error, OSError, UnicodeError, json.JSONDecodeError):
            # Neither connection strings nor constraint DETAILS belong in the HTTP problem.
            raise DependencyUnavailableError("M09 persistence unavailable", code="persistence_unavailable") from None

    @staticmethod
    def _check_role_access(db) -> None:
        tables = (
            "delivery.message", "delivery.attempt", "delivery.receipt", "delivery.channel_binding",
            "delivery.communication_preference", "delivery.dispatch_job", "delivery.publication_projection",
            "delivery.entitlement_projection", "delivery.revoked_signature", "delivery.terminated_customer",
            "delivery.correction_link", "delivery.identity_link", "delivery.consent_projection",
            "delivery.suppression", "delivery.webhook_nonce", "delivery.audit_link",
            "delivery.automation_run", "delivery.automation_review",
            "core.outbox", "core.inbox", "core.idempotency_record",
        )
        # Check the effective role after SET LOCAL ROLE. Repeat on every
        # connection to detect grants or FORCE RLS changing after startup.
        mutable = ["delivery.message", "delivery.channel_binding", "delivery.communication_preference",
                   "delivery.dispatch_job", "delivery.publication_projection", "delivery.entitlement_projection",
                   "delivery.consent_projection", "delivery.suppression", "core.inbox", "core.outbox"]
        flags = db.execute("""
            SELECT bool_and(row_security_active(c.oid) AND c.relforcerowsecurity
                       AND has_table_privilege(c.oid,'INSERT')
                       AND (t.name='core.audit_event' OR has_table_privilege(c.oid,'SELECT'))
                       AND (t.name <> ALL(%s::text[]) OR has_table_privilege(c.oid,'UPDATE'))) AS ok
            FROM unnest(%s::text[]) AS t(name) JOIN pg_class c ON c.oid=t.name::regclass
        """, (mutable, [*tables, "core.audit_event"])).fetchone()
        _require(flags and flags["ok"])

    @staticmethod
    def _check_schema(db) -> None:
        db.execute("SELECT customer_id, entitlement_id, purpose, attempt_count, read_capability FROM delivery.message LIMIT 0")
        db.execute("SELECT applied, provider_receipt_asset_id FROM delivery.receipt LIMIT 0")
        db.execute("SELECT provider_pending, pending_authorized_at, pending_decision_id FROM delivery.dispatch_job LIMIT 0")
        db.execute("SELECT masked_destination FROM delivery.channel_binding LIMIT 0")

    def atomic(self, callback: Callable[[StoreState], T], *, scope: Scope) -> T:
        return self._run(callback, scope, write=True)

    def read(self, callback: Callable[[StoreState], T], *, scope: Scope) -> T:
        return self._run(callback, scope, write=False)

    def _run(self, callback, scope: Scope, *, write: bool):
        tenant = require_uuid(scope.tenant_id, "tenant_id")
        with self._connection(write=write) as db:
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
            if write:
                # One lock per tenant serializes every M09 writer, including the
                # absence checks this module relies on (no prior idempotency
                # receipt, no prior provider_idempotency_key, no prior nonce).
                # READ COMMITTED takes a fresh snapshot once the lock is granted,
                # so a queued writer always reloads the winner's committed rows
                # before deciding anything -- a same-key race replays or 409s,
                # a version race sees the new version and raises StaleVersionError.
                db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 9))", ("m09:" + tenant,))
            unit = _Unit(db, tenant, scope)
            state = unit.load()
            before = deepcopy(state) if write else None
            result = callback(state)
            if write:
                unit.flush(before, state)
            return result


class _Unit:
    def __init__(self, db, tenant: str, scope: Scope) -> None:
        self.db, self.tenant, self.scope = db, tenant, scope
        self._pub_versions: dict[tuple[str, str], int] = {}
        self._ent_versions: dict[tuple[str, str], int] = {}

    def rows(self, query: str, *args):
        # Every domain object and fake port represents ids as plain str; psycopg
        # returns native uuid.UUID for uuid columns, which compares/hashes
        # unequal to the matching str (breaking dict lookups and dataclass
        # equality against the in-memory fakes' seeded keys).
        for row in self.db.execute(query, (self.tenant, *args)):
            yield {k: str(v) if isinstance(v, UUID) else v for k, v in row.items()}

    def insert(self, table: str, **data: Any) -> None:
        _require(data.get("tenant_id", self.tenant) == self.tenant)
        data["tenant_id"] = self.tenant
        stmt = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(*table.split(".")), sql.SQL(",").join(map(sql.Identifier, data)),
            sql.SQL(",").join([sql.Placeholder()] * len(data)),
        )
        try:
            self.db.execute(stmt, tuple(data.values()))
        except psycopg.errors.UniqueViolation:
            raise ConflictError("a concurrent writer already committed this row", code="concurrent_write_conflict") from None

    def update_cas(self, table: str, key_columns: dict[str, Any], expected_version: int, **data: Any) -> None:
        """Version-CAS update; raises StaleVersionError when the row moved underneath us."""
        where = sql.SQL(" AND ").join(sql.SQL("{}=%s").format(sql.Identifier(k)) for k in key_columns)
        stmt = sql.SQL("UPDATE {} SET {} WHERE {} AND version=%s RETURNING version").format(
            sql.Identifier(*table.split(".")),
            sql.SQL(",").join(sql.SQL("{}=%s").format(sql.Identifier(k)) for k in data),
            where,
        )
        row = self.db.execute(stmt, (*data.values(), *key_columns.values(), expected_version)).fetchone()
        if not row or row["version"] <= expected_version:
            raise StaleVersionError("M09 resource version has changed")

    # ---- load ---------------------------------------------------------

    def load(self) -> StoreState:
        state = StoreState()
        area = self.scope.area
        if area in ("feed", "staff_list", "webhook", "reconcile", "redrive", "dispatch", "process", "consumer"):
            self.load_deliveries(state)
        if area in ("staff_list", "reconcile", "dispatch", "process"):
            self.load_attempts(state)
        if area in ("staff_list", "webhook"):
            self.load_receipts(state)
        if area == "webhook":
            self.load_webhook_nonces(state)
        if area in ("staff_list", "webhook", "reconcile", "redrive", "dispatch", "lease", "process", "consumer"):
            self.load_jobs(state)
        if area in ("channel", "dispatch", "process", "consumer"):
            self.load_channel_bindings(state)
        if area in ("preference", "dispatch", "process", "consumer"):
            self.load_preferences(state)
        if area in ("feed", "dispatch", "process", "consumer", "redrive", "report_access"):
            self.load_publications(state)
            self.load_revoked_signatures(state)
            self.load_terminated_customers(state)
            self.load_entitlements(state)
        if area in ("dispatch", "consumer"):
            self.load_correction_links(state)
        if area == "consumer":
            self.load_identity_links(state)
            self.load_consents(state)
            self.load_suppressions(state)
            self.load_inbox(state)
        if area == "preference":
            self.load_consents(state)
            self.load_suppressions(state)
        if area == "automation":
            for row in self.rows("SELECT * FROM delivery.automation_run WHERE tenant_id=%s"):
                row["source_refs"] = tuple(map(str, row["source_refs"]))
                row["summaries"] = tuple(ExceptionSummary(**item) for item in row["summaries"])
                state.automation_runs[self.tenant, row["id"]] = AutomationRun(**row)
            for row in self.rows("SELECT * FROM delivery.automation_review WHERE tenant_id=%s"):
                state.automation_reviews[self.tenant, row["id"]] = AutomationReview(**row)
        if area == "outbox":
            self.load_outbox(state)
        if self.scope.command:
            self.load_command(state)
        return state

    def load_deliveries(self, state: StoreState) -> None:
        query = "SELECT * FROM delivery.message WHERE tenant_id=%s"
        if self.scope.area == "feed":
            rows = self.rows(query + " AND customer_id=%s AND channel='legendflow'",
                             require_uuid(self.scope.customer_id, "customer_id"))
        else:
            rows = self.rows(query)
        for row in rows:
            message = Delivery(**_values(Delivery, row))
            state.deliveries[self.tenant, message.id] = message
            state.delivery_by_idempotency_key[self.tenant, message.provider_idempotency_key] = message.id

    def load_attempts(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.attempt WHERE tenant_id=%s"):
            attempt = DeliveryAttempt(**_values(DeliveryAttempt, row))
            state.attempts[self.tenant, attempt.id] = attempt

    def load_receipts(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.receipt WHERE tenant_id=%s ORDER BY received_at, id"):
            receipt = DeliveryReceiptRecord(**_values(DeliveryReceiptRecord, row))
            state.receipts[self.tenant, receipt.id] = receipt
            state.receipt_index[self.tenant, receipt.provider, receipt.provider_event_id] = receipt.id

    def load_webhook_nonces(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.webhook_nonce WHERE tenant_id=%s"):
            state.webhook_nonces[row["key_id"], row["nonce"]] = WebhookNonceReceipt(
                key_id=row["key_id"], nonce=row["nonce"], received_at=row["received_at"],
            )

    def load_jobs(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.dispatch_job WHERE tenant_id=%s"):
            job = DispatchJob(**_values(DispatchJob, row))
            state.jobs[self.tenant, job.id] = job
            if row["provider_pending"]:
                state.provider_pending[self.tenant, job.id] = PendingSend(row["pending_authorized_at"], row["pending_decision_id"])
            state.job_by_message[self.tenant, job.message_id] = job.id

    def load_channel_bindings(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.channel_binding WHERE tenant_id=%s"):
            binding = ChannelBinding(**_values(ChannelBinding, row))
            state.channel_bindings[self.tenant, binding.id] = binding
            state.binding_index[self.tenant, binding.provider, binding.channel, binding.destination_hmac] = binding.id

    def load_preferences(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.communication_preference WHERE tenant_id=%s"):
            preference = CommunicationPreference(**_values(CommunicationPreference, row))
            state.preferences[self.tenant, preference.id] = preference
            state.preference_index[self.tenant, preference.customer_id, preference.channel, preference.purpose] = preference.id

    def load_publications(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.publication_projection WHERE tenant_id=%s"):
            version = row.pop("version")
            row["report_version_ids"] = list(row["report_version_ids"])
            projection = PublicationProjection(**_values(PublicationProjection, row))
            state.publications[self.tenant, projection.publication_id] = projection
            self._pub_versions[self.tenant, projection.publication_id] = version

    def load_entitlements(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.entitlement_projection WHERE tenant_id=%s"):
            version = row.pop("version")
            projection = EntitlementProjection(**_values(EntitlementProjection, row))
            state.entitlements[self.tenant, projection.entitlement_id] = projection
            self._ent_versions[self.tenant, projection.entitlement_id] = version

    def load_revoked_signatures(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.revoked_signature WHERE tenant_id=%s"):
            state.revoked_signatures[self.tenant, row["report_version_id"]] = row["revocation_id"]

    def load_terminated_customers(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.terminated_customer WHERE tenant_id=%s"):
            state.terminated_customers[self.tenant, row["customer_id"], row["contract_id"]] = row["terminated_at"]

    def load_correction_links(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.correction_link WHERE tenant_id=%s"):
            state.correction_links[self.tenant, row["replacement_publication_id"]] = row["original_publication_id"]

    def load_identity_links(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.identity_link WHERE tenant_id=%s"):
            state.identity_links.setdefault((self.tenant, row["customer_id"]), set()).add(row["provider"])

    def load_consents(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.consent_projection WHERE tenant_id=%s"):
            state.consents[self.tenant, row["consent_id"]] = {
                "customer_id": row["customer_id"], "purpose": row["purpose"], "granted": row["granted"],
            }

    def load_suppressions(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM delivery.suppression WHERE tenant_id=%s"):
            state.suppressions[self.tenant, row["customer_id"], row["scope"]] = row["active"]

    def load_inbox(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM core.inbox WHERE tenant_id=%s AND consumer='M09'"):
            receipt = InboxReceipt(**_values(InboxReceipt, row))
            key = self.tenant, receipt.consumer, receipt.producer, receipt.event_id
            state.inbox[key] = receipt
            state.inbox_versions[key] = row["aggregate_version"]

    def load_outbox(self, state: StoreState) -> None:
        for row in self.rows("""
            SELECT *, available_at AS next_attempt_at FROM core.outbox WHERE tenant_id=%s AND producer='M09'
        """):
            row["payload"] = dict(row["payload"])
            event = OutboxEvent(**_values(OutboxEvent, row))
            _require(event.payload_sha256 == row["payload_sha256"])
            state.outbox[self.tenant, event.event_id] = event

    def load_command(self, state: StoreState) -> None:
        actor, operation, key = self.scope.command
        row = next(self.rows("""
            SELECT request_sha256, completed_at, response_status, redacted_response FROM core.idempotency_record
            WHERE tenant_id=%s AND actor_id=%s AND operation=%s AND idempotency_key=%s
        """, actor, operation, key), None)
        if not row:
            return
        _require(row["completed_at"] and isinstance(row["redacted_response"], dict))
        response = row["redacted_response"]
        error = None
        if row["response_status"] == 409:
            _require("code" in response and "detail" in response)
            error = ConflictError(response["detail"], code=response["code"])
            response = {}
        else:
            _require(row["response_status"] in (200, 201, 202))
        state.idempotency[self.tenant, actor, operation, key] = IdempotencyReceipt(
            tenant_id=self.tenant, actor_id=actor, operation=operation, key=key,
            request_sha256=row["request_sha256"], response_status=row["response_status"],
            response_value=response, error=error, completed_at=row["completed_at"],
        )

    # ---- flush ----------------------------------------------------------

    def flush(self, before: StoreState, state: StoreState) -> None:
        self.save_deliveries(before, state)
        self.save_attempts(before, state)
        self.save_receipts(before, state)
        self.save_webhook_nonces(before, state)
        self.save_jobs(before, state)
        self.save_channel_bindings(before, state)
        self.save_preferences(before, state)
        self.save_publications(before, state)
        self.save_entitlements(before, state)
        self.save_revoked_signatures(before, state)
        self.save_terminated_customers(before, state)
        self.save_correction_links(before, state)
        self.save_identity_links(before, state)
        self.save_consents(before, state)
        self.save_suppressions(before, state)
        for old, run in _changed(before.automation_runs, state.automation_runs):
            _require(not old)
            data = asdict(run)
            data["source_refs"] = [UUID(value) for value in run.source_refs]
            data["summaries"] = Jsonb(data["summaries"])
            self.insert("delivery.automation_run", **data)
        for old, review in _changed(before.automation_reviews, state.automation_reviews):
            _require(not old)
            self.insert("delivery.automation_review", **asdict(review))
        self.save_inbox(before, state)
        self.save_idempotency(before, state)
        self.save_audit(before, state)
        self.save_outbox(before, state)

    def save_deliveries(self, before: StoreState, state: StoreState) -> None:
        for old, message in _changed(before.deliveries, state.deliveries):
            data = {
                k: v for k, v in asdict(message).items() if k not in {"tenant_id", "id", "version", "created_at"}
            }
            if old:
                self.update_cas("delivery.message", {"tenant_id": self.tenant, "id": message.id}, old.version, **data)
            else:
                self.insert("delivery.message", tenant_id=message.tenant_id, id=message.id, created_at=message.created_at, **data)

    def save_attempts(self, before: StoreState, state: StoreState) -> None:
        for old, attempt in _changed(before.attempts, state.attempts):
            _require(not old)  # delivery.attempt is append-only
            self.insert("delivery.attempt", **{k: v for k, v in asdict(attempt).items() if k != "version"})

    def save_receipts(self, before: StoreState, state: StoreState) -> None:
        for old, receipt in _changed(before.receipts, state.receipts):
            _require(not old)  # delivery.receipt is append-only
            self.insert("delivery.receipt", **{k: v for k, v in asdict(receipt).items() if k != "version"})

    def save_webhook_nonces(self, before: StoreState, state: StoreState) -> None:
        for old, nonce in _changed(before.webhook_nonces, state.webhook_nonces):
            _require(not old)  # single-use; a reused nonce is a conflict the caller already rejected
            self.insert("delivery.webhook_nonce", key_id=nonce.key_id, nonce=nonce.nonce, received_at=nonce.received_at)

    def save_jobs(self, before: StoreState, state: StoreState) -> None:
        for key, job in state.jobs.items():
            old = before.jobs.get(key)
            pending = state.provider_pending.get(key)
            if job == old and pending == before.provider_pending.get(key):
                continue
            data = {k: v for k, v in asdict(job).items() if k not in {"tenant_id", "id", "version", "created_at"}}
            data["provider_pending"] = pending is not None
            data["pending_authorized_at"] = pending.authorized_at if pending else None
            data["pending_decision_id"] = pending.decision_id if pending else None
            if old:
                self.update_cas("delivery.dispatch_job", {"tenant_id": self.tenant, "id": job.id}, old.version, **data)
            else:
                self.insert("delivery.dispatch_job", tenant_id=job.tenant_id, id=job.id, created_at=job.created_at, **data)

    def save_channel_bindings(self, before: StoreState, state: StoreState) -> None:
        for old, binding in _changed(before.channel_bindings, state.channel_bindings):
            data = {
                k: v for k, v in asdict(binding).items()
                if k not in {"tenant_id", "id", "version", "created_at"}
            }
            if old:
                self.update_cas("delivery.channel_binding", {"tenant_id": self.tenant, "id": binding.id}, old.version, **data)
            else:
                self.insert("delivery.channel_binding", tenant_id=binding.tenant_id, id=binding.id, created_at=binding.created_at, **data)

    def save_preferences(self, before: StoreState, state: StoreState) -> None:
        for old, preference in _changed(before.preferences, state.preferences):
            data = {k: v for k, v in asdict(preference).items() if k not in {"tenant_id", "id", "version", "created_at"}}
            if old:
                self.update_cas("delivery.communication_preference", {"tenant_id": self.tenant, "id": preference.id}, old.version, **data)
            else:
                self.insert("delivery.communication_preference", tenant_id=preference.tenant_id, id=preference.id, created_at=preference.created_at, **data)

    def save_publications(self, before: StoreState, state: StoreState) -> None:
        for old, projection in _changed(before.publications, state.publications):
            data = {k: v for k, v in asdict(projection).items() if k not in {"tenant_id", "publication_id"}}
            data["report_version_ids"] = Jsonb(list(projection.report_version_ids))
            key = (self.tenant, projection.publication_id)
            if key in self._pub_versions:
                self.update_cas(
                    "delivery.publication_projection", {"tenant_id": self.tenant, "publication_id": projection.publication_id},
                    self._pub_versions[key], **data,
                )
            else:
                self.insert("delivery.publication_projection", tenant_id=self.tenant, publication_id=projection.publication_id, **data)
            self._pub_versions[key] = self._pub_versions.get(key, 0) + 1

    def save_entitlements(self, before: StoreState, state: StoreState) -> None:
        for old, projection in _changed(before.entitlements, state.entitlements):
            data = {k: v for k, v in asdict(projection).items() if k not in {"tenant_id", "entitlement_id"}}
            key = (self.tenant, projection.entitlement_id)
            if key in self._ent_versions:
                self.update_cas(
                    "delivery.entitlement_projection", {"tenant_id": self.tenant, "entitlement_id": projection.entitlement_id},
                    self._ent_versions[key], **data,
                )
            else:
                self.insert("delivery.entitlement_projection", tenant_id=self.tenant, entitlement_id=projection.entitlement_id, **data)
            self._ent_versions[key] = self._ent_versions.get(key, 0) + 1

    def save_revoked_signatures(self, before: StoreState, state: StoreState) -> None:
        for key, revocation_id in state.revoked_signatures.items():
            if key in before.revoked_signatures or key[0] != self.tenant:
                continue
            self.insert("delivery.revoked_signature", report_version_id=key[1], revocation_id=revocation_id)

    def save_terminated_customers(self, before: StoreState, state: StoreState) -> None:
        for key, terminated_at in state.terminated_customers.items():
            if key in before.terminated_customers or key[0] != self.tenant:
                continue
            _, customer_id, contract_id = key
            self.insert("delivery.terminated_customer", customer_id=customer_id, contract_id=contract_id, terminated_at=terminated_at)

    def save_correction_links(self, before: StoreState, state: StoreState) -> None:
        for key, original_publication_id in state.correction_links.items():
            _require(key[0] == self.tenant)
            if key in before.correction_links:
                _require(original_publication_id == before.correction_links[key])
                continue
            self.insert("delivery.correction_link", replacement_publication_id=key[1], original_publication_id=original_publication_id)

    def save_identity_links(self, before: StoreState, state: StoreState) -> None:
        for key, providers in state.identity_links.items():
            if key[0] != self.tenant:
                continue
            existing = before.identity_links.get(key, set())
            for provider in providers - existing:
                self.insert("delivery.identity_link", customer_id=key[1], provider=provider, linked_at=utc_now())

    def save_consents(self, before: StoreState, state: StoreState) -> None:
        for key, consent in state.consents.items():
            old = before.consents.get(key)
            if old == consent:
                continue
            _require(key[0] == self.tenant)
            if old:
                _require((old["customer_id"], old["purpose"]) == (consent["customer_id"], consent["purpose"]))
                changed = self.db.execute(
                    "UPDATE delivery.consent_projection SET granted=%s, recorded_at=%s "
                    "WHERE tenant_id=%s AND consent_id=%s",
                    (consent["granted"], utc_now(), self.tenant, key[1]),
                ).rowcount
                _require(changed == 1)
            else:
                self.insert("delivery.consent_projection", consent_id=key[1], recorded_at=utc_now(), **consent)

    def save_suppressions(self, before: StoreState, state: StoreState) -> None:
        # Mutable: CRM can re-toggle the same (customer_id, scope) suppression.
        for key, active in state.suppressions.items():
            if key[0] != self.tenant or before.suppressions.get(key) == active:
                continue
            _, customer_id, scope_name = key
            if key in before.suppressions:
                updated = self.db.execute(
                    "UPDATE delivery.suppression SET active=%s, recorded_at=%s WHERE tenant_id=%s AND customer_id=%s AND scope=%s",
                    (active, utc_now(), self.tenant, customer_id, scope_name),
                ).rowcount
                _require(updated == 1)
            else:
                self.insert("delivery.suppression", customer_id=customer_id, scope=scope_name, active=active, recorded_at=utc_now())

    def save_inbox(self, before: StoreState, state: StoreState) -> None:
        for old, item in _changed(before.inbox, state.inbox):
            _require(item.tenant_id == self.tenant and item.consumer == "M09")
            if old is None:
                self.insert(
                    "core.inbox", consumer=item.consumer, producer=item.producer, event_id=item.event_id,
                    payload_sha256=item.payload_sha256, event_type=item.event_type, schema_version="1.0.0",
                    aggregate_type=_INBOX_AGGREGATE_TYPE.get(item.event_type, "unknown"),
                    aggregate_id=item.aggregate_id,
                    aggregate_version=state.inbox_versions[self.tenant, item.consumer, item.producer, item.event_id],
                    sequence_no=item.sequence_no, received_at=utc_now(), status=item.status,
                    applied_at=item.applied_at, result_code=item.result_code,
                )
            else:
                updated = self.db.execute(
                    """
                    UPDATE core.inbox SET status=%s, applied_at=%s, result_code=%s
                    WHERE tenant_id=%s AND consumer=%s AND producer=%s AND event_id=%s AND status='retry'
                    """,
                    (item.status, item.applied_at, item.result_code, self.tenant, item.consumer, item.producer, item.event_id),
                ).rowcount
                _require(updated == 1)

    def save_idempotency(self, before: StoreState, state: StoreState) -> None:
        # Exceptions compare by identity after deepcopy. Replayed immutable
        # conflicts are existing receipts, never fresh INSERTs.
        for key in state.idempotency.keys() - before.idempotency.keys():
            receipt = state.idempotency[key]
            _require(key == (self.tenant, receipt.actor_id, receipt.operation, receipt.key)
                     and receipt.tenant_id == self.tenant)
            response = receipt.response_value
            if receipt.error:
                _require(isinstance(receipt.error, ConflictError) and receipt.response_status == 409)
                response = {"code": receipt.error.code, "detail": receipt.error.detail}
            self.insert(
                "core.idempotency_record", actor_id=receipt.actor_id, operation=receipt.operation,
                idempotency_key=receipt.key, request_sha256=receipt.request_sha256,
                response_status=receipt.response_status, redacted_response=Jsonb(response),
                completed_at=receipt.completed_at, expires_at="infinity",
            )

    def save_audit(self, before: StoreState, state: StoreState) -> None:
        if not state.audit_events:
            return
        tip = next(self.rows("SELECT position, event_hash FROM delivery.audit_link WHERE tenant_id=%s ORDER BY position DESC LIMIT 1"), None)
        position, prior = (tip["position"], tip["event_hash"]) if tip else (0, None)
        for event in state.audit_events:
            record = dict(
                id=event.id, tenant_id=event.tenant_id, actor_id=event.actor_id, action=event.action,
                resource_type="delivery." + event.aggregate_type,
                resource_id=event.aggregate_id or event.id, correlation_id=event.correlation_id,
                outcome="denied" if event.result in {"denied", "failed"} else "success", classification="personal",
                occurred_at=event.recorded_at, prior_hash=prior,
            )
            meta = dict(purpose=event.purpose, result=event.result, reason_code=event.reason_code, aggregate_version=event.aggregate_version)
            if hasattr(event, "eligibility"):
                # Persist the authorization evidence without the access URL.
                meta["eligibility"] = json.loads(json.dumps(asdict(event.eligibility), default=str))
            prior = canonical_hash(dict(record, redacted_changes=meta))
            self.insert("core.audit_event", **record, redacted_changes=Jsonb(meta), event_hash=prior)
            position += 1
            self.insert("delivery.audit_link", position=position, id=event.id, event_hash=prior)

    def save_outbox(self, before: StoreState, state: StoreState) -> None:
        for old, event in _changed(before.outbox, state.outbox):
            fields_ = dict(
                status=event.status, available_at=event.next_attempt_at, lease_owner=event.lease_owner,
                lease_until=event.lease_until, attempt_count=event.attempt_count, last_error_code=event.last_error_code,
            )
            if old is None:
                seq = next(self.rows("""
                    SELECT coalesce(max(sequence_no),0)+1 AS n FROM core.outbox
                    WHERE tenant_id=%s AND producer='M09' AND aggregate_type=%s AND aggregate_id=%s
                """, event.aggregate_type, event.aggregate_id))
                envelope = event.envelope()
                envelope.update(sequence_no=seq["n"], payload=Jsonb(event.payload))
                self.insert("core.outbox", **envelope, **fields_)
            else:
                updated = self.db.execute(
                    """
                    UPDATE core.outbox SET status=%s,available_at=%s,lease_owner=%s,lease_until=%s,
                      attempt_count=%s,last_error_code=%s
                    WHERE tenant_id=%s AND producer='M09' AND event_id=%s AND status=%s
                      AND lease_owner IS NOT DISTINCT FROM %s AND lease_until IS NOT DISTINCT FROM %s
                    """,
                    (*fields_.values(), self.tenant, event.event_id, old.status, old.lease_owner, old.lease_until),
                ).rowcount
                _require(updated == 1)
