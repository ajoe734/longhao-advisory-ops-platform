"""M13 PostgreSQL unit of work against database/proposals/ux-v5/service/persistence.sql.

A callback sees a fresh, tenant-scoped working set built by ``Scope.tenant_id``
(the complete tenant, not a partial projection: there is no per-area load
optimization in this adapter). Only changed rows are written, inside one DB
transaction that also commits the idempotency receipt, inbox receipt and
audit/outbox rows the callback produced. No connection, cache or transaction
survives a call. This adapter never falls back to an in-process store: any
connection, role or schema problem raises ``DependencyUnavailableError``
(mapped to HTTP 503 by the service layer) instead of silently degrading.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, fields
from typing import Any, Callable
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .activities import ServiceActivity
from .annual_review import AnnualReview
from .domain import (
    AuditEvent,
    CaseInteraction,
    CaseResolution,
    ConflictError,
    DependencyUnavailableError,
    IdempotencyReceipt,
    Job,
    OutboxEvent,
    ResponseApproval,
    ResponseAttempt,
    ResponseDispatch,
    ResponseDraft,
    ResponseReceipt,
    ServiceCase,
    SlaEvent,
    StaleVersionError,
    canonical_hash,
    require_uuid,
    utc_now,
)
from .fulfillment import FulfillmentRecord
from .ports import FinanceCosts
from .repository import Scope, StoredInboxReceipt, StoreState, T
from .storage_codec import (
    decode_annual_review, decode_error, decode_finance_costs, decode_participants, decode_research_request,
    encode_annual_review, encode_error, encode_finance_costs, encode_participants, encode_research_request,
)


def _require(condition: Any) -> None:
    if not condition:
        raise DependencyUnavailableError("M13 storage evidence unavailable or inconsistent", code="persistence_unavailable")


# AuditEvent.result carries the caller's own outcome code (e.g. "accepted",
# "duplicate", consumer.py's "refund_link_confirmed:1"), not a literal
# "succeeded"/"denied" flag, so comparing it to "succeeded" misfiles every
# benign code as denied. A reason_code is only ever set on an actual
# rejection (service.py's error-path audits and _audit_failure); "quarantined"
# is the one rejection result that carries no reason_code.
_AUDIT_DENIED_RESULTS = frozenset({"rejected", "quarantined"})


def _audit_outcome(event: AuditEvent) -> str:
    if event.reason_code is not None or event.result in _AUDIT_DENIED_RESULTS:
        return "denied"
    return "success"


def _values(model: type, row: dict[str, Any]) -> dict[str, Any]:
    return {f.name: row[f.name] for f in fields(model) if f.name in row}


def _changed(before: dict, after: dict):
    for key, item in after.items():
        if item != before.get(key):
            yield before.get(key), item


class PostgresRepository:
    """Durable, cross-process adapter composition wires in instead of the in-memory fake.

    Required non-privileged connection role: a member of ``longhao_m13`` that
    is not a superuser and does not bypass row-level security. The role
    check and an RLS-enforcement check both run on every connection; a role
    or schema mismatch raises before any statement that could touch data.
    """

    is_fake = False

    def __init__(self, dsn: str) -> None:
        if not dsn.strip():
            raise RuntimeError("M13 PostgreSQL DSN is required")
        self._dsn = dsn
        try:
            with self._connection() as db:
                self._check_schema(db)
        except (DependencyUnavailableError, psycopg.Error):
            raise RuntimeError("M13 PostgreSQL role, schema or connection unavailable") from None

    @contextmanager
    def _connection(self, *, write: bool = True):
        try:
            with psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5) as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED" if write else
                           "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                login = db.execute("""
                    SELECT NOT rolsuper AND NOT rolbypassrls AND pg_has_role(session_user,'longhao_m13','MEMBER') AS ok
                    FROM pg_roles WHERE rolname=session_user
                """).fetchone()
                _require(login and login["ok"])
                db.execute("SET LOCAL ROLE longhao_m13")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL TIME ZONE 'UTC'")
                db.execute("SET LOCAL lock_timeout = '10s'")
                self._check_role_access(db)
                yield db
        except (psycopg.Error, OSError, UnicodeError) as exc:
            # Neither connection strings nor constraint DETAILS belong in the HTTP problem.
            raise DependencyUnavailableError("M13 persistence unavailable", code="persistence_unavailable") from None

    @staticmethod
    def _check_role_access(db) -> None:
        tables = (
            "support.case_file", "support.interaction", "support.sla_event", "support.response_draft",
            "support.response_approval", "support.response_dispatch", "support.response_attempt",
            "support.response_receipt", "support.case_resolution", "support.webhook_nonce",
            "support.annual_review_case_index", "support.fulfillment", "support.cost_snapshot",
            "support.cost_source_head", "support.cost_membership", "support.cost_finance_watermark",
            "support.job", "support.audit_link", "support.service_activity",
            "core.outbox", "core.inbox", "core.idempotency_record",
        )
        mutable = [
            "support.case_file", "support.response_draft", "support.response_dispatch", "support.job",
            "support.service_activity",
            "support.cost_source_head", "support.cost_membership", "support.cost_finance_watermark",
            "core.inbox", "core.outbox",
        ]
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
        db.execute("SELECT intake_channel, subject, description, prior_assignees, annual_review FROM support.case_file LIMIT 0")
        db.execute("SELECT fingerprint, publication_reference_ids FROM support.interaction LIMIT 0")
        db.execute("SELECT matched_attempt_id FROM support.response_receipt LIMIT 0")
        db.execute("SELECT snapshot FROM support.cost_snapshot LIMIT 0")
        db.execute("SELECT kind, source, digest FROM support.cost_source_head LIMIT 0")
        db.execute("SELECT kind, payload FROM support.job LIMIT 0")
        db.execute("SELECT delivery_id, joined_to_case_id, activity_id, research_request FROM support.case_file LIMIT 0")
        db.execute("SELECT next_step, restricted FROM support.sla_event LIMIT 0")
        db.execute("SELECT work_source_id, corrects_id FROM support.fulfillment LIMIT 0")
        db.execute("SELECT publication_id FROM support.response_draft LIMIT 0")
        db.execute("SELECT participants FROM support.service_activity LIMIT 0")

    def atomic(self, callback: Callable[[StoreState], T], *, scope: Scope) -> T:
        return self._run(callback, scope, write=True)

    def read(self, callback: Callable[[StoreState], T], *, scope: Scope) -> T:
        return self._run(callback, scope, write=False)

    def _run(self, callback, scope: Scope, *, write: bool):
        tenant = require_uuid(scope.tenant_id, "tenant_id")
        with self._connection(write=write) as db:
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
            if write:
                # One lock per tenant serializes every M13 writer, including the
                # absence checks this module relies on (no prior idempotency
                # receipt, no prior case_number, no prior webhook nonce). READ
                # COMMITTED takes a fresh snapshot once the lock is granted, so
                # a queued writer always reloads the winner's committed rows
                # before deciding anything.
                db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 13))", ("m13:" + tenant,))
            unit = _Unit(db, tenant)
            state = unit.load()
            before = deepcopy(state) if write else None
            result = callback(state)
            if write:
                unit.flush(before, state)
            return result


class _Unit:
    def __init__(self, db, tenant: str) -> None:
        self.db, self.tenant = db, tenant
        self._job_versions: dict[str, int] = {}

    def rows(self, query: str, *args):
        # Every domain object represents ids as plain str; psycopg returns
        # native uuid.UUID for uuid columns, which compares/hashes unequal to
        # the matching str (breaking dict lookups and dataclass equality
        # against the in-memory fake's seeded keys).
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
            raise StaleVersionError("M13 resource version has changed")

    # ---- load -------------------------------------------------------------

    def load(self) -> StoreState:
        state = StoreState()
        self.load_cases(state)
        self.load_annual_review_index(state)
        self.load_activities(state)
        self.load_interactions(state)
        self.load_fulfillments(state)
        self.load_cost_snapshots(state)
        self.load_cost_source_heads(state)
        self.load_cost_finance_watermark(state)
        self.load_cost_memberships(state)
        self.load_sla_events(state)
        self.load_response_drafts(state)
        self.load_response_approvals(state)
        self.load_response_dispatches(state)
        self.load_response_attempts(state)
        self.load_response_receipts(state)
        self.load_case_resolutions(state)
        self.load_jobs(state)
        self.load_webhook_nonces(state)
        self.load_inbox(state)
        self.load_outbox(state)
        self.load_idempotency(state)
        return state

    def load_cases(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.case_file WHERE tenant_id=%s"):
            row["assignee_id"] = row.pop("owner_actor_id")
            row["prior_assignees"] = set(row["prior_assignees"])
            row["annual_review"] = decode_annual_review(row["annual_review"])
            row["research_request"] = decode_research_request(row["research_request"])
            case = ServiceCase(**_values(ServiceCase, row))
            state.cases[self.tenant, case.id] = case
            state.case_number_index[self.tenant, case.case_number] = case.id

    def load_annual_review_index(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.annual_review_case_index WHERE tenant_id=%s"):
            key = (self.tenant, row["contract_id"], row["obligation_id"], row["cycle_id"])
            state.annual_review_cases[key] = row["case_id"]

    def load_activities(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.service_activity WHERE tenant_id=%s"):
            row["participants"] = decode_participants(row["participants"])
            activity = ServiceActivity(**_values(ServiceActivity, row))
            state.activities[self.tenant, activity.id] = activity

    def load_interactions(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.interaction WHERE tenant_id=%s"):
            fingerprint = row.pop("fingerprint")
            row["recorded_by"] = row.pop("actor_id")
            row["publication_reference_ids"] = list(row["publication_reference_ids"])
            interaction = CaseInteraction(**_values(CaseInteraction, row))
            state.interactions[self.tenant, interaction.id] = interaction
            if interaction.external_message_id is not None:
                key = (self.tenant, interaction.channel, interaction.external_message_id)
                state.inbound_messages[key] = (interaction.id, fingerprint)

    def load_fulfillments(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.fulfillment WHERE tenant_id=%s"):
            record = FulfillmentRecord(**_values(FulfillmentRecord, row))
            state.fulfillments[self.tenant, record.id] = record

    def load_cost_snapshots(self, state: StoreState) -> None:
        for row in self.rows("SELECT case_id, revision, snapshot FROM support.cost_snapshot WHERE tenant_id=%s"):
            facts = decode_finance_costs(row["snapshot"])
            _require(facts.tenant_id == self.tenant)
            state.cost_snapshots[self.tenant, row["case_id"], row["revision"]] = facts

    def load_cost_source_heads(self, state: StoreState) -> None:
        for row in self.rows("SELECT kind, source, finance_version, source_version, digest FROM support.cost_source_head WHERE tenant_id=%s"):
            state.cost_source_heads[self.tenant, row["kind"], row["source"]] = (
                row["finance_version"], row["source_version"], row["digest"],
            )

    def load_cost_finance_watermark(self, state: StoreState) -> None:
        row = next(self.rows("SELECT finance_version FROM support.cost_finance_watermark WHERE tenant_id=%s"), None)
        if row:
            state.cost_finance_versions[self.tenant] = row["finance_version"]

    def load_cost_memberships(self, state: StoreState) -> None:
        for row in self.rows("SELECT fulfillment_id, finance_version, activity_ids, complete FROM support.cost_membership WHERE tenant_id=%s"):
            state.cost_memberships[self.tenant, row["fulfillment_id"]] = (
                row["finance_version"], set(row["activity_ids"]), row["complete"],
            )

    def load_sla_events(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.sla_event WHERE tenant_id=%s"):
            row["evidence_asset_ids"] = list(row["evidence_asset_ids"])
            event = SlaEvent(**_values(SlaEvent, row))
            state.sla_events[self.tenant, event.id] = event

    def load_response_drafts(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.response_draft WHERE tenant_id=%s"):
            row["text"] = row.pop("draft_text")
            row["source_refs"] = list(row["source_refs"])
            draft = ResponseDraft(**_values(ResponseDraft, row))
            state.response_drafts[self.tenant, draft.id] = draft

    def load_response_approvals(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.response_approval WHERE tenant_id=%s"):
            approval = ResponseApproval(**_values(ResponseApproval, row))
            state.response_approvals[self.tenant, approval.id] = approval

    def load_response_dispatches(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.response_dispatch WHERE tenant_id=%s"):
            row["publication_reference_ids"] = list(row["publication_reference_ids"])
            dispatch = ResponseDispatch(**_values(ResponseDispatch, row))
            state.response_dispatches[self.tenant, dispatch.id] = dispatch

    def load_response_attempts(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.response_attempt WHERE tenant_id=%s"):
            attempt = ResponseAttempt(**_values(ResponseAttempt, row))
            state.response_attempts[self.tenant, attempt.id] = attempt

    def load_response_receipts(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.response_receipt WHERE tenant_id=%s"):
            receipt = ResponseReceipt(**_values(ResponseReceipt, row))
            state.response_receipts[self.tenant, receipt.id] = receipt

    def load_case_resolutions(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.case_resolution WHERE tenant_id=%s"):
            resolution = CaseResolution(**_values(CaseResolution, row))
            state.case_resolutions[self.tenant, resolution.id] = resolution

    def load_jobs(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM support.job WHERE tenant_id=%s"):
            version = row.pop("version")
            job = Job(**_values(Job, row))
            state.jobs[self.tenant, job.id] = job
            self._job_versions[job.id] = version

    def load_webhook_nonces(self, state: StoreState) -> None:
        for row in self.rows("SELECT provider, nonce, received_at FROM support.webhook_nonce WHERE tenant_id=%s"):
            state.webhook_nonces[self.tenant, row["provider"], row["nonce"]] = row["received_at"]

    def load_inbox(self, state: StoreState) -> None:
        for row in self.rows("SELECT * FROM core.inbox WHERE tenant_id=%s AND consumer='M13'"):
            receipt = StoredInboxReceipt(**_values(StoredInboxReceipt, row))
            state.inbox[self.tenant, receipt.consumer, receipt.producer, receipt.event_id] = receipt

    def load_outbox(self, state: StoreState) -> None:
        for row in self.rows("""
            SELECT *, available_at AS next_attempt_at FROM core.outbox WHERE tenant_id=%s AND producer='M13'
        """):
            row["payload"] = dict(row["payload"])
            event = OutboxEvent(**_values(OutboxEvent, row))
            _require(event.payload_sha256 == row["payload_sha256"])
            state.outbox[self.tenant, event.event_id] = event

    def load_idempotency(self, state: StoreState) -> None:
        for row in self.rows("""
            SELECT actor_id, operation, idempotency_key, request_sha256, response_status, redacted_response, completed_at
            FROM core.idempotency_record WHERE tenant_id=%s
        """):
            _require(row["completed_at"] and isinstance(row["redacted_response"], dict))
            response = row["redacted_response"]
            error = decode_error(response.get("error"))
            value = response.get("value") if error is None else None
            state.idempotency[self.tenant, row["actor_id"], row["operation"], row["idempotency_key"]] = IdempotencyReceipt(
                tenant_id=self.tenant, actor_id=row["actor_id"], operation=row["operation"], key=row["idempotency_key"],
                request_sha256=row["request_sha256"], response_status=row["response_status"],
                response_value=value, error=error, completed_at=row["completed_at"],
            )

    # ---- flush --------------------------------------------------------------

    def flush(self, before: StoreState, state: StoreState) -> None:
        self.save_activities(before, state)
        self.save_cases(before, state)
        self.save_annual_review_index(before, state)
        self.save_interactions(before, state)
        self.save_fulfillments(before, state)
        self.save_cost_snapshots(before, state)
        self.save_cost_source_heads(before, state)
        self.save_cost_finance_watermark(before, state)
        self.save_cost_memberships(before, state)
        self.save_sla_events(before, state)
        self.save_response_drafts(before, state)
        self.save_response_approvals(before, state)
        self.save_response_dispatches(before, state)
        self.save_response_attempts(before, state)
        self.save_response_receipts(before, state)
        self.save_case_resolutions(before, state)
        self.save_jobs(before, state)
        self.save_webhook_nonces(before, state)
        self.save_inbox(before, state)
        self.save_idempotency(before, state)
        self.save_audit(before, state)
        self.save_outbox(before, state)

    def save_cases(self, before: StoreState, state: StoreState) -> None:
        for old, case in _changed(before.cases, state.cases):
            data = {k: v for k, v in asdict(case).items() if k not in {"tenant_id", "id", "version", "created_at"}}
            data["owner_actor_id"] = data.pop("assignee_id")
            data["prior_assignees"] = Jsonb(sorted(data["prior_assignees"]))
            data["annual_review"] = Jsonb(encode_annual_review(case.annual_review)) if case.annual_review else None
            data["research_request"] = Jsonb(encode_research_request(case.research_request)) if case.research_request else None
            if old:
                self.update_cas("support.case_file", {"tenant_id": self.tenant, "id": case.id}, old.version, **data)
            else:
                self.insert("support.case_file", tenant_id=case.tenant_id, id=case.id, created_at=case.created_at, **data)

    def save_activities(self, before: StoreState, state: StoreState) -> None:
        for old, activity in _changed(before.activities, state.activities):
            data = {k: v for k, v in asdict(activity).items() if k not in {"tenant_id", "id", "version", "created_at"}}
            data["participants"] = Jsonb(encode_participants(activity.participants))
            if old:
                self.update_cas("support.service_activity", {"tenant_id": self.tenant, "id": activity.id}, old.version, **data)
            else:
                self.insert("support.service_activity", tenant_id=activity.tenant_id, id=activity.id,
                            created_at=activity.created_at, **data)

    def save_annual_review_index(self, before: StoreState, state: StoreState) -> None:
        for key, case_id in state.annual_review_cases.items():
            if key[0] != self.tenant:
                continue
            previous = before.annual_review_cases.get(key)
            if previous is not None:
                _require(previous == case_id)
                continue
            _, contract_id, obligation_id, cycle_id = key
            self.insert(
                "support.annual_review_case_index",
                contract_id=contract_id, obligation_id=obligation_id, cycle_id=cycle_id, case_id=case_id,
            )

    def save_interactions(self, before: StoreState, state: StoreState) -> None:
        for old, interaction in _changed(before.interactions, state.interactions):
            _require(not old)  # support.interaction is append-only
            data = {k: v for k, v in asdict(interaction).items() if k != "version"}
            data["actor_id"] = data.pop("recorded_by")
            data["publication_reference_ids"] = Jsonb(data["publication_reference_ids"])
            fingerprint = state.inbound_messages.get((interaction.tenant_id, interaction.channel, interaction.external_message_id))
            data["fingerprint"] = fingerprint[1] if fingerprint else None
            self.insert("support.interaction", **data)

    def save_fulfillments(self, before: StoreState, state: StoreState) -> None:
        for old, record in _changed(before.fulfillments, state.fulfillments):
            _require(not old)  # support.fulfillment is append-only
            self.insert("support.fulfillment", **{k: v for k, v in asdict(record).items() if k != "version"})

    def save_cost_snapshots(self, before: StoreState, state: StoreState) -> None:
        for key, facts in state.cost_snapshots.items():
            if key in before.cost_snapshots or key[0] != self.tenant:
                continue
            _, case_id, revision = key
            self.db.execute(
                """
                INSERT INTO support.cost_snapshot (tenant_id, case_id, revision, finance_version, currency, snapshot)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, case_id, revision) DO NOTHING
                """,
                (self.tenant, case_id, revision, facts.version, facts.currency, Jsonb(encode_finance_costs(facts))),
            )

    def save_cost_source_heads(self, before: StoreState, state: StoreState) -> None:
        for key, value in state.cost_source_heads.items():
            if key[0] != self.tenant or before.cost_source_heads.get(key) == value:
                continue
            _, kind, source = key
            finance_version, source_version, digest = value
            self.db.execute(
                """
                INSERT INTO support.cost_source_head (tenant_id, kind, source, finance_version, source_version, digest, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, kind, source) DO UPDATE SET
                    finance_version=excluded.finance_version, source_version=excluded.source_version,
                    digest=excluded.digest, updated_at=excluded.updated_at
                """,
                (self.tenant, kind, source, finance_version, source_version, digest, utc_now()),
            )

    def save_cost_finance_watermark(self, before: StoreState, state: StoreState) -> None:
        version = state.cost_finance_versions.get(self.tenant)
        if version is None or before.cost_finance_versions.get(self.tenant) == version:
            return
        self.db.execute(
            """
            INSERT INTO support.cost_finance_watermark (tenant_id, finance_version, updated_at) VALUES (%s, %s, %s)
            ON CONFLICT (tenant_id) DO UPDATE SET finance_version=excluded.finance_version, updated_at=excluded.updated_at
            """,
            (self.tenant, version, utc_now()),
        )

    def save_cost_memberships(self, before: StoreState, state: StoreState) -> None:
        for key, value in state.cost_memberships.items():
            if key[0] != self.tenant or before.cost_memberships.get(key) == value:
                continue
            _, fulfillment_id = key
            finance_version, activities, complete = value
            self.db.execute(
                """
                INSERT INTO support.cost_membership (tenant_id, fulfillment_id, finance_version, activity_ids, complete, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, fulfillment_id) DO UPDATE SET
                    finance_version=excluded.finance_version, activity_ids=excluded.activity_ids,
                    complete=excluded.complete, updated_at=excluded.updated_at
                """,
                (self.tenant, fulfillment_id, finance_version, Jsonb(sorted(activities)), complete, utc_now()),
            )

    def save_sla_events(self, before: StoreState, state: StoreState) -> None:
        for old, event in _changed(before.sla_events, state.sla_events):
            _require(not old)  # support.sla_event is append-only
            data = {k: v for k, v in asdict(event).items() if k != "version"}
            data["evidence_asset_ids"] = Jsonb(data["evidence_asset_ids"])
            self.insert("support.sla_event", **data)

    def save_response_drafts(self, before: StoreState, state: StoreState) -> None:
        for old, draft in _changed(before.response_drafts, state.response_drafts):
            data = {k: v for k, v in asdict(draft).items() if k not in {"tenant_id", "id", "version", "created_at"}}
            data["draft_text"] = data.pop("text")
            data["source_refs"] = Jsonb(data["source_refs"])
            if old:
                self.update_cas("support.response_draft", {"tenant_id": self.tenant, "id": draft.id}, old.version, **data)
            else:
                self.insert("support.response_draft", tenant_id=draft.tenant_id, id=draft.id, created_at=draft.created_at, **data)

    def save_response_approvals(self, before: StoreState, state: StoreState) -> None:
        for old, approval in _changed(before.response_approvals, state.response_approvals):
            _require(not old)  # support.response_approval is append-only
            self.insert("support.response_approval", **{k: v for k, v in asdict(approval).items() if k != "version"})

    def save_response_dispatches(self, before: StoreState, state: StoreState) -> None:
        for old, dispatch in _changed(before.response_dispatches, state.response_dispatches):
            data = {k: v for k, v in asdict(dispatch).items() if k not in {"tenant_id", "id", "version", "created_at"}}
            data["publication_reference_ids"] = Jsonb(data["publication_reference_ids"])
            if old:
                self.update_cas("support.response_dispatch", {"tenant_id": self.tenant, "id": dispatch.id}, old.version, **data)
            else:
                self.insert("support.response_dispatch", tenant_id=dispatch.tenant_id, id=dispatch.id, created_at=dispatch.created_at, **data)

    def save_response_attempts(self, before: StoreState, state: StoreState) -> None:
        for old, attempt in _changed(before.response_attempts, state.response_attempts):
            _require(not old)  # support.response_attempt is append-only
            self.insert("support.response_attempt", **{k: v for k, v in asdict(attempt).items() if k != "version"})

    def save_response_receipts(self, before: StoreState, state: StoreState) -> None:
        for old, receipt in _changed(before.response_receipts, state.response_receipts):
            _require(not old)  # support.response_receipt is append-only
            self.insert("support.response_receipt", **{k: v for k, v in asdict(receipt).items() if k != "version"})

    def save_case_resolutions(self, before: StoreState, state: StoreState) -> None:
        for old, resolution in _changed(before.case_resolutions, state.case_resolutions):
            _require(not old)  # support.case_resolution is append-only
            self.insert("support.case_resolution", **{k: v for k, v in asdict(resolution).items() if k != "version"})

    def save_jobs(self, before: StoreState, state: StoreState) -> None:
        for key, job in state.jobs.items():
            old = before.jobs.get(key)
            if job == old:
                continue
            data = {k: v for k, v in asdict(job).items() if k not in {"tenant_id", "id", "created_at"}}
            data["payload"] = Jsonb(data["payload"])
            if old:
                self.update_cas("support.job", {"tenant_id": self.tenant, "id": job.id}, self._job_versions[job.id], **data)
                self._job_versions[job.id] += 1
            else:
                self.insert("support.job", tenant_id=job.tenant_id, id=job.id, created_at=job.created_at, **data)
                self._job_versions[job.id] = 1

    def save_webhook_nonces(self, before: StoreState, state: StoreState) -> None:
        # The value here is a bare datetime, not a dataclass; _changed() would
        # discard the (tenant, provider, nonce) key that insert() actually needs.
        for key, received_at in state.webhook_nonces.items():
            if key[0] != self.tenant or key in before.webhook_nonces:
                continue
            self.insert("support.webhook_nonce", provider=key[1], nonce=key[2], received_at=received_at)

    def save_inbox(self, before: StoreState, state: StoreState) -> None:
        for old, item in _changed(before.inbox, state.inbox):
            _require(item.tenant_id == self.tenant and item.consumer == "M13")
            if old is None:
                self.insert("core.inbox", **asdict(item), received_at=utc_now())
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
        for key in state.idempotency.keys() - before.idempotency.keys():
            receipt = state.idempotency[key]
            _require(key == (self.tenant, receipt.actor_id, receipt.operation, receipt.key)
                     and receipt.tenant_id == self.tenant)
            response = {"value": receipt.response_value, "error": encode_error(receipt.error)}
            self.insert(
                "core.idempotency_record", actor_id=receipt.actor_id, operation=receipt.operation,
                idempotency_key=receipt.key, request_sha256=receipt.request_sha256,
                response_status=receipt.response_status, redacted_response=Jsonb(response),
                completed_at=receipt.completed_at, expires_at="infinity",
            )

    def save_audit(self, before: StoreState, state: StoreState) -> None:
        if not state.audit_events:
            return
        tip = next(self.rows("SELECT position, event_hash FROM support.audit_link WHERE tenant_id=%s ORDER BY position DESC LIMIT 1"), None)
        position, prior = (tip["position"], tip["event_hash"]) if tip else (0, None)
        for event in state.audit_events:
            record = dict(
                id=event.id, tenant_id=event.tenant_id, actor_id=event.actor_id, action=event.action,
                resource_type="support." + event.aggregate_type,
                resource_id=event.aggregate_id or event.id, correlation_id=event.correlation_id,
                outcome=_audit_outcome(event), classification="personal",
                occurred_at=event.recorded_at, prior_hash=prior,
            )
            meta = dict(purpose=event.purpose, result=event.result, reason_code=event.reason_code, aggregate_version=event.aggregate_version)
            prior = canonical_hash(dict(record, redacted_changes=meta))
            self.insert("core.audit_event", **record, redacted_changes=Jsonb(meta), event_hash=prior)
            position += 1
            self.insert("support.audit_link", position=position, id=event.id, event_hash=prior)

    def save_outbox(self, before: StoreState, state: StoreState) -> None:
        for old, event in _changed(before.outbox, state.outbox):
            fields_ = dict(
                status=event.status, available_at=event.next_attempt_at, lease_owner=event.lease_owner,
                lease_until=event.lease_until, attempt_count=event.attempt_count, last_error_code=event.last_error_code,
            )
            if old is None:
                seq = next(self.rows("""
                    SELECT coalesce(max(sequence_no),0)+1 AS n FROM core.outbox
                    WHERE tenant_id=%s AND producer='M13' AND aggregate_type=%s AND aggregate_id=%s
                """, event.aggregate_type, event.aggregate_id))
                envelope = event.envelope()
                envelope.update(sequence_no=seq["n"], payload=Jsonb(event.payload))
                self.insert("core.outbox", **envelope, **fields_)
            else:
                updated = self.db.execute(
                    """
                    UPDATE core.outbox SET status=%s,available_at=%s,lease_owner=%s,lease_until=%s,
                      attempt_count=%s,last_error_code=%s
                    WHERE tenant_id=%s AND producer='M13' AND event_id=%s AND status=%s
                      AND lease_owner IS NOT DISTINCT FROM %s AND lease_until IS NOT DISTINCT FROM %s
                    """,
                    (*fields_.values(), self.tenant, event.event_id, old.status, old.lease_owner, old.lease_until),
                ).rowcount
                _require(updated == 1)
