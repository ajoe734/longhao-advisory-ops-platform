"""M04 PostgreSQL unit of work against 0001–0005.

A callback sees a fresh, tenant-scoped working set. Only changed rows are written.
No connection, cache or transaction survives a call to the filing channel.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, fields, replace
from datetime import datetime
from hashlib import sha256
import json
from typing import Any, Callable
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import filing
from .automation import AutomationRun, CaseSummaryDraft
from .domain import (
    AmlCaseAction, AmlCaseFile, AmlCaseReadGrant, AmlDeclaration, AmlScreening,
    AuditEvent, BusinessClearance, ConflictError, DependencyUnavailableError, FilingDecision,
    FilingDocument, FilingIntent, FilingReceipt, FilingRevision, IdempotencyReceipt,
    InboxReceipt, Job, NO_FILING, OutboxEvent, SYSTEM_ACTOR_ID, StaleVersionError,
    ValidationError, canonical_hash, new_id, require_uuid, utc_now, wire_time,
)
from .repository import AssetLocation, RestrictedArchive, Scope, StoreState, T


def _require(condition: Any) -> None:
    if not condition:
        raise DependencyUnavailableError("M04 storage evidence unavailable or inconsistent")


def _json(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, default=wire_time).encode()


def _values(model, row):
    return {f.name: row[f.name] for f in fields(model) if f.name in row}


def _changed(before, after):
    for key, item in after.items():
        if item != before.get(key):
            yield before.get(key), item


class PostgresRepository:
    is_fake = False

    def __init__(self, dsn: str, archive: RestrictedArchive):
        if not dsn.strip() or not all(callable(getattr(archive, method, None))
                                  for method in ("put", "get", "qualification", "receipt_original", "seal", "unseal")):
            raise RuntimeError("M04 PostgreSQL and restricted archive configuration required")
        self._dsn = dsn
        self._archive = archive
        self.uses_test_archive = getattr(archive, "is_fake", True)
        try:
            with self._connection() as db:
                self._check_schema(db)
        except (DependencyUnavailableError, psycopg.Error):
            raise RuntimeError("M04 PostgreSQL role, schema or connection unavailable") from None

    @contextmanager
    def _connection(self):
        try:
            with psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5) as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                login = db.execute("""
                    SELECT NOT rolsuper AND NOT rolbypassrls AND pg_has_role(session_user,'longhao_m04','MEMBER') AS ok
                    FROM pg_roles WHERE rolname=session_user
                """).fetchone()
                _require(login and login["ok"])
                db.execute("SET LOCAL ROLE longhao_m04")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL TIME ZONE 'UTC'")
                db.execute("SET LOCAL lock_timeout = '10s'")
                yield db
        except (psycopg.Error, OSError, UnicodeError, json.JSONDecodeError):
            # Neither connection strings nor constraint DETAILS belong in the HTTP problem.
            raise DependencyUnavailableError("M04 persistence unavailable") from None

    @staticmethod
    def _check_schema(db):
        append = (
            "aml.audit_link", "aml.automation_run", "aml.case_action", "aml.business_clearance", "aml.case_screening_link", "aml.case_evidence_link",
            "aml.case_payment_referral", "aml.case_read_grant", "aml.filing_revision", "aml.filing_evidence",
            "aml.filing_decision", "aml.filing_intent", "aml.filing_receipt", "core.object_asset",
        )
        mutable = ("aml.screening", "aml.case_file", "aml.declaration_receipt", "core.idempotency_record",
                   "core.outbox", "core.inbox", "core.job_lease")
        read_only = ("core.legal_hold", "kyc.submission", "customer.application")
        for table in (*append, *mutable, "core.audit_event", *read_only):
            flags = db.execute("""
                SELECT row_security_active(oid) AND relforcerowsecurity AS isolated,
                       has_table_privilege(oid,'SELECT') AS readable,
                       has_table_privilege(oid,'INSERT') AS writable,
                       has_table_privilege(oid,'UPDATE') AS mutable
                FROM pg_class WHERE oid=%s::regclass
            """, (table,)).fetchone()
            _require(flags and flags["isolated"])
            _require(table == "core.audit_event" or flags["readable"])
            _require(table in read_only or flags["writable"])
            _require(table not in mutable or flags["mutable"])
        db.execute("""SELECT scope,reason_code,manual_required,policy_version,provider_ref,
                      restricted_identity_asset_id,expires_at FROM aml.screening LIMIT 0""")
        db.execute("SELECT application_id,legacy_risk_level FROM aml.case_file LIMIT 0")

    def atomic(self, callback: Callable[[StoreState], T], *, scope: Scope) -> T:
        return self._run(callback, scope, write=True)

    def read(self, callback: Callable[[StoreState], T], *, scope: Scope) -> T:
        return self._run(callback, scope, write=False)

    def _run(self, callback, scope, *, write):
        tenant = require_uuid(scope.tenant_id, "tenant_id")
        with self._connection() as db:
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
            # Serialise M04 writers including absence checks (first key, first case,
            # next sequence). READ COMMITTED obtains a new snapshot after waiting.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 4))", ("aml:" + tenant,))
            unit = _Unit(db, tenant, self._archive, scope)
            state = unit.load()
            if write:
                before = deepcopy(state)
            result = callback(state)
            if write:
                unit.flush(before, state)
        return result


class _Unit:
    def __init__(self, db, tenant, archive, scope):
        self.db, self.tenant, self.archive, self.scope = db, tenant, archive, scope
        self.stages = {}
        self.job_context = {}

    def rows(self, query, *args):
        for row in self.db.execute(query, (self.tenant, *args)):
            yield {k: str(v) if isinstance(v, UUID) else v for k, v in row.items()}

    def insert(self, table, **data):
        _require(data.get("tenant_id", self.tenant) == self.tenant)
        data["tenant_id"] = self.tenant
        stmt = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(*table.split(".")), sql.SQL(",").join(map(sql.Identifier, data)),
            sql.SQL(",").join([sql.Placeholder()] * len(data)),
        )
        self.db.execute(stmt, tuple(data.values()))

    def update(self, table, item, old, **data):
        _require(item.tenant_id == self.tenant and old.id == item.id)
        stmt = sql.SQL("UPDATE {} SET {} WHERE tenant_id=%s AND id=%s AND version=%s RETURNING version").format(
            sql.Identifier(*table.split(".")),
            sql.SQL(",").join(sql.SQL("{}=%s").format(sql.Identifier(k)) for k in data),
        )
        row = self.db.execute(stmt, (*data.values(), self.tenant, item.id, old.version)).fetchone()
        if not row or row["version"] != item.version:
            raise StaleVersionError("M04 version changed")

    def put(self, purpose, content):
        _require(isinstance(content, bytes) and content)
        asset_id = new_id()
        location = self.archive.put(self.tenant, asset_id, purpose, content)
        _require(location.key_ref.strip() and location.storage_key.strip() and location.object_version.strip())
        self.insert("core.object_asset", id=asset_id, **asdict(location), sha256=sha256(content).hexdigest(),
                    byte_length=len(content), classification="restricted_aml", media_type="application/octet-stream")
        return asset_id

    def get(self, asset_id):
        row = next(self.rows("""
            SELECT * FROM core.object_asset WHERE tenant_id=%s AND id=%s
              AND classification='restricted_aml' AND btrim(key_ref)<>''
        """, asset_id), None)
        _require(row)
        data = self.archive.get(self.tenant, asset_id, AssetLocation(**_values(AssetLocation, row)))
        _require(isinstance(data, bytes) and len(data) == row["byte_length"] and sha256(data).hexdigest() == row["sha256"])
        return data

    def load(self):
        state = StoreState()
        area = self.scope.area
        # The case list needs them to tell which decision, and so which review date, stands.
        if area in ("domain", "dispatch", "inbox", "clearance") or area == "cases" and not self.scope.case_id:
            for row in self.rows("SELECT * FROM aml.business_clearance WHERE tenant_id=%s ORDER BY version,created_at,id"):
                c = BusinessClearance(**row)
                state.clearances[self.tenant, c.id] = c
                state.clearance_by_application.setdefault((self.tenant, c.application_id), []).append(c.id)
        if area in ("domain", "cases", "inbox", "dispatch"):
            self.load_screenings(state)
        if area in ("domain", "cases", "inbox", "filing", "automation"):
            self.load_cases(state)
        if area == "automation":
            _require(self.scope.case_id)
            for row in self.rows("SELECT * FROM aml.automation_run WHERE tenant_id=%s AND case_id=%s",
                                 self.scope.case_id):
                draft = CaseSummaryDraft(**json.loads(self.get(row.pop("draft_asset_id"))))
                _require(draft.case_id == row.pop("case_id"))
                row["source_refs"] = tuple(row["source_refs"])
                run = AutomationRun(**row, draft=draft)
                self.check_run(state, run)
                state.automation_runs[self.tenant, run.id] = run
        if area == "declarations":
            self.load_declarations(state, "SELECT * FROM aml.declaration_receipt WHERE tenant_id=%s")
        if area == "inbox":
            for row in self.rows("SELECT * FROM core.inbox WHERE tenant_id=%s AND consumer='M04'"):
                i = InboxReceipt(**_values(InboxReceipt, row))
                state.inbox[self.tenant, i.consumer, i.producer, i.event_id] = i
        if area == "outbox":
            for row in self.rows("SELECT *, available_at AS next_attempt_at FROM core.outbox WHERE tenant_id=%s AND producer='M04'"):
                event = OutboxEvent(**_values(OutboxEvent, row))
                _require(event.payload_sha256 == row["payload_sha256"])
                state.outbox[self.tenant, event.event_id] = event
        if area in ("domain", "filing") and (self.tenant, self.scope.case_id) in state.cases:
            self.load_filings(state)
        elif area == "filing":
            self.load_filing_states(state)
        if area == "cases" and self.scope.case_id and not self.scope.auditor_id:
            self.load_related(state)
        if area == "payment_eligibility":
            self.load_payment_eligibility(state)
        if self.scope.command:
            self.load_command(state)
        return state

    def load_payment_eligibility(self, state):
        """Pure read-only load of payment referral links and business clearances.

        Does not lock rows, load restricted actions/screenings/filings, or decrypt archive blobs.
        """
        application_ids: set[str] = set()
        for row in self.rows("""
            SELECT r.original_payment_id, r.case_id, r.application_id, r.policy_version,
                   c.customer_id, c.application_id AS case_application_id, c.status, c.version,
                   c.created_at, c.updated_at, c.owner_actor_id, c.risk_level, c.next_review_at
            FROM aml.case_payment_referral r
            JOIN aml.case_file c ON (c.tenant_id, c.id) = (r.tenant_id, r.case_id)
            WHERE r.tenant_id=%s AND r.original_payment_id=coalesce(%s::uuid, r.original_payment_id)
        """, self.scope.payment_id):
            _require(row["case_application_id"] == row["application_id"])
            case_id = row["case_id"]
            payment_id = row["original_payment_id"]
            case = state.cases.get((self.tenant, case_id))
            if case is None:
                case = AmlCaseFile(
                    id=case_id,
                    tenant_id=self.tenant,
                    version=row["version"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                    customer_id=row["customer_id"],
                    application_id=row["application_id"],
                    screening_ids=[],
                    opened_at=row["created_at"],
                    state=row["status"],
                    risk_level=row["risk_level"],
                    assignee_id=row["owner_actor_id"],
                    next_review_due_at=row["next_review_at"],
                    payment_refs={},
                )
                state.cases[(self.tenant, case_id)] = case
            case.payment_refs[payment_id] = row["policy_version"]
            state.case_id_by_payment[(self.tenant, payment_id)] = case_id
            application_ids.add(row["application_id"])
        for app_id in sorted(application_ids):
            for row in self.rows("""SELECT * FROM aml.business_clearance WHERE tenant_id=%s AND application_id=%s
                                    ORDER BY version,created_at,id""", app_id):
                c = BusinessClearance(**row)
                state.clearances[self.tenant, c.id] = c
                state.clearance_by_application.setdefault((self.tenant, c.application_id), []).append(c.id)

    def check_run(self, state, run):
        _require(self.scope.area == "automation" and run.draft.case_id == self.scope.case_id)
        case = state.cases[self.tenant, self.scope.case_id]
        _require(run.input_sha256 == canonical_hash(list(run.source_refs))
                 and set(run.source_refs) <= set(case.restricted_evidence_ids)
                 and run.draft.restricted_evidence_count == len(run.source_refs))

    def flush(self, before, state):
        for old, run in _changed(before.automation_runs, state.automation_runs):
            _require(not old)
            self.check_run(before, run)
            data = asdict(run)
            asset = self.put("summary", _json(data.pop("draft")))
            data["source_refs"] = Jsonb(run.source_refs)
            self.insert("aml.automation_run", **data, case_id=run.draft.case_id, draft_asset_id=asset)
        for old, d in _changed(before.declarations, state.declarations):
            data = {**asdict(d), "restricted_document_ids": Jsonb(d.restricted_document_ids)}
            if old:
                for k in ("tenant_id", "id", "version", "updated_at", "created_at"):
                    del data[k]
                self.update("aml.declaration_receipt", d, old, **data)
            else:
                self.insert("aml.declaration_receipt", **data)
        self.save_screenings(before, state)
        self.save_cases(before, state)
        for old, c in _changed(before.clearances, state.clearances):
            _require(not old)
            self.insert("aml.business_clearance", **asdict(c))
        for old, grant in _changed(before.read_grants, state.read_grants):
            _require(not old)
            self.insert("aml.case_read_grant", **asdict(grant))
            state.audit_events.append(AuditEvent(
                id=new_id(), tenant_id=self.tenant, actor_id=grant.granted_by, action="m04.grant_case_read",
                purpose="case_access", aggregate_type="aml_case", aggregate_id=grant.case_id,
                aggregate_version=None, correlation_id=new_id(), result="succeeded",
                reason_code=grant.reason_code, recorded_at=grant.created_at,
            ))
        for key, history in state.filings.items():
            previous = before.filings.get(key, [])
            if history != previous:
                self.append_filing(history[-1], previous, state)
        self.save_reliability(before, state)

    def load_filings(self, state):
        case = self.scope.case_id
        scope = (self.tenant, case)
        history = state.filings[scope] = []
        evidence = {}
        for e in self.rows("""
            SELECT * FROM aml.filing_evidence WHERE tenant_id=%s AND case_id=%s ORDER BY revision,position
        """, case):
            evidence.setdefault(e["revision"], []).append((e["asset_id"], e["sha256"]))
        for r in self.rows("SELECT * FROM aml.filing_revision WHERE tenant_id=%s AND case_id=%s ORDER BY revision", case):
            n = r["revision"]
            _require(n == len(history) + 1 and len(evidence.get(n, [])) == r["evidence_count"])
            doc = FilingDocument(**_values(FilingDocument, r), content=self.get(r["content_asset_id"]).decode(),
                                 evidence=tuple(evidence[n]))
            _require(doc.digest == r["document_sha256"])
            _require(r["case_version"] <= state.cases[scope].version and r["case_version"] not in self.stages)
            item = FilingRevision(doc, r["case_version"])
            history.append(item)
            self.stages[item.case_version] = item
        for table in ("filing_decision", "filing_intent", "filing_receipt"):
            for r in self.rows(f"SELECT * FROM aml.{table} WHERE tenant_id=%s AND case_id=%s", case):
                i = r["revision"] - 1
                item = history[i]
                version = r["case_version"]
                _require(item.case_version < version <= state.cases[scope].version and version not in self.stages)
                if table == "filing_decision":
                    self.get(r["qualification_asset_id"])
                    decision = FilingDecision(**_values(FilingDecision, r), reason=self.get(r["reason_asset_id"]).decode())
                    _require(decision.document_sha256 == item.document.digest and decision.digest == r["decision_sha256"])
                    item = replace(item, decision=decision, case_version=version)
                elif table == "filing_intent":
                    intent = FilingIntent(**_values(FilingIntent, r))
                    _require(item.decision and intent.approval_sha256 == item.decision.digest)
                    item = replace(item, intent=intent, case_version=version)
                else:
                    self.get(r["receipt_asset_id"])
                    receipt = FilingReceipt(**_values(FilingReceipt, r))
                    item = replace(item, receipt=receipt, received_at=r["received_at"], case_version=version)
                    state.filing_receipts[self.tenant, receipt.provider, receipt.receipt_id] = receipt.submission_id
                history[i] = self.stages[version] = item
        for action in state.case_actions.values():
            if action.action_code == NO_FILING:
                version = action.case_version
                _require(version <= state.cases[scope].version and version not in self.stages
                         and action.filing_revision <= len(history))
                self.stages[version] = action

    def load_filing_states(self, state):
        # Progress only. No filing text, reason or attachment is decrypted for a work list.
        for r in self.rows("""
            SELECT DISTINCT ON (r.case_id) r.case_id, r.revision, CASE
                WHEN c.outcome IS NOT NULL THEN c.outcome WHEN i.submission_id IS NOT NULL THEN 'pending'
                WHEN d.decision='approve' THEN 'approved' WHEN d.decision IS NOT NULL THEN 'returned' ELSE 'draft' END AS state
            FROM aml.filing_revision r
            LEFT JOIN aml.filing_decision d USING (tenant_id,case_id,revision)
            LEFT JOIN aml.filing_intent i USING (tenant_id,case_id,revision)
            LEFT JOIN aml.filing_receipt c USING (tenant_id,case_id,revision)
            WHERE r.tenant_id=%s ORDER BY r.case_id, r.revision DESC
        """):
            state.filing_states[self.tenant, r["case_id"]] = (r["revision"], r["state"])
        for r in self.rows("SELECT * FROM aml.case_action WHERE tenant_id=%s AND action_code=%s", NO_FILING):
            key = self.tenant, r["case_id"]
            revision, current = state.filing_states.get(key, (0, None))
            # A later draft reopens the question. A sent filing or a case without drafts needs no lookup.
            if current is None or current in ("draft", "returned", "approved") and self.case_action(r).filing_revision == revision:
                state.filing_states[key] = (revision, "no_filing")

    def load_declarations(self, state, query, *params):
        for row in self.rows(query, *params):
            d = AmlDeclaration(**row)
            state.declarations[self.tenant, d.id] = d
            state.declaration_by_application[self.tenant, d.application_id] = d.id

    def load_related(self, state):
        """The application's decisions, their delivery and the customer's own latest filing."""
        case = state.cases.get((self.tenant, self.scope.case_id))
        if not case:
            return
        self.load_declarations(state, "SELECT * FROM aml.declaration_receipt WHERE tenant_id=%s AND application_id=%s",
                               case.application_id)
        for row in self.rows("""SELECT * FROM aml.business_clearance WHERE tenant_id=%s AND application_id=%s
                                ORDER BY version,created_at,id""", case.application_id):
            c = BusinessClearance(**row)
            state.clearances[self.tenant, c.id] = c
            state.clearance_by_application.setdefault((self.tenant, c.application_id), []).append(c.id)
        for row in self.rows("""
            SELECT a.* FROM aml.case_action a JOIN aml.case_file c ON (c.tenant_id,c.id)=(a.tenant_id,a.case_id)
            WHERE a.tenant_id=%s AND c.application_id=%s AND c.id<>%s
              AND a.action_code IN ('decision_approve','decision_deny')
        """, case.application_id, case.id):
            state.case_actions[self.tenant, row["id"]] = self.case_action(row)
        for row in self.rows("""
            SELECT *, available_at AS next_attempt_at FROM core.outbox WHERE tenant_id=%s AND producer='M04'
              AND event_type='business_clearance.changed' AND aggregate_id=ANY(%s::uuid[])
        """, state.clearance_by_application.get((self.tenant, case.application_id), [])[-1:]):
            event = OutboxEvent(**_values(OutboxEvent, row))
            state.outbox[self.tenant, event.event_id] = event

    def case_action(self, row):
        _require(row["restricted_detail_ciphertext"])
        detail = json.loads(self.archive.unseal(self.tenant, row["id"], row["restricted_detail_ciphertext"]))
        if detail["due_at"]:
            detail["due_at"] = datetime.fromisoformat(detail["due_at"])
        return AmlCaseAction(**_values(AmlCaseAction, row), **detail)

    def append_filing(self, item, previous, state):
        doc = item.document
        _require(doc.tenant_id == self.tenant and doc.case_id == self.scope.case_id)
        _require(state.cases[self.tenant, doc.case_id].version == item.case_version)
        ref = dict(case_id=doc.case_id, revision=doc.revision)
        version = item.case_version
        if item.receipt:
            receipt = item.receipt
            _require(previous and previous[-1].intent == item.intent and not previous[-1].receipt)
            if next(self.rows("""
                SELECT 1 FROM aml.filing_receipt WHERE tenant_id=%s AND provider=%s AND receipt_id=%s
            """, receipt.provider, receipt.receipt_id), None):
                raise ConflictError("receipt already recorded", code="duplicate_filing_receipt")
            raw = self.archive.receipt_original(receipt)
            self.insert("aml.filing_receipt", **ref, **asdict(receipt), received_at=item.received_at,
                        case_version=version, receipt_asset_id=self.put("receipt", raw))
        elif item.intent:
            command = state.idempotency[self.tenant, *self.scope.command]
            _require(command.operation == "command_aml_filing" and command.actor_id == item.intent.submitted_by)
            self.insert("aml.filing_intent", **ref, **asdict(item.intent), original_case_version=item.decision.case_version,
                        case_version=version, key_sha256=command.key, request_sha256=command.request_sha256)
        elif item.decision:
            decision = item.decision
            qualification = self.archive.qualification(self.tenant, decision)
            self.insert("aml.filing_decision", **ref, maker_id=doc.maker_id,
                        document_sha256=doc.digest, reviewer_id=decision.reviewer_id,
                        qualification_asset_id=self.put("qualification", qualification),
                        reason_asset_id=self.put("reason", decision.reason.encode()), decision=decision.decision,
                        decided_at=decision.decided_at, case_version=version, decision_sha256=decision.digest)
        else:
            self.insert("aml.filing_revision", **ref, case_version=version, maker_id=doc.maker_id,
                        created_at=doc.created_at, content_asset_id=self.put("content", doc.content.encode()),
                        document_sha256=doc.digest, evidence_count=len(doc.evidence),
                        correction_of=doc.correction_of, original_receipt_id=doc.original_receipt_id)
            for position, (asset, digest) in enumerate(doc.evidence, 1):
                meta = next(self.rows("""
                    SELECT object_version FROM core.object_asset WHERE tenant_id=%s AND id=%s AND sha256=%s
                      AND classification='restricted_aml' AND btrim(key_ref)<>''
                """, asset, digest), None)
                if not meta:
                    raise ConflictError("filing evidence changed", code="filing_evidence_changed")
                self.insert("aml.filing_evidence", **ref, position=position, evidence_count=len(doc.evidence),
                            asset_id=asset, object_version=meta["object_version"], sha256=digest)

    def load_command(self, state):
        actor, operation, key = self.scope.command
        row = next(self.rows("""
            SELECT request_sha256, completed_at, response_status, redacted_response FROM core.idempotency_record
            WHERE tenant_id=%s AND actor_id=%s AND operation=%s AND idempotency_key=%s FOR UPDATE
        """, actor, operation, key), None)
        if operation == "command_aml_filing":
            # A shared response locator cannot override or change the original intent.
            intent = next(self.rows("""
                SELECT request_sha256, submitted_at AS completed_at, 202 AS response_status,
                       jsonb_build_object('case_id',case_id,'version',case_version) AS redacted_response
                FROM aml.filing_intent WHERE tenant_id=%s AND submitted_by=%s AND operation=%s AND key_sha256=%s
            """, actor, operation, key), None)
            if intent:
                if row:
                    _require(row["redacted_response"] == intent["redacted_response"]
                             and row["request_sha256"] == intent["request_sha256"] and row["response_status"] == 202)
                row = intent
        if not row:
            return
        ref = row["redacted_response"]
        _require(ref and row["completed_at"])
        if self.scope.area == "filing":
            if ref["case_id"] != self.scope.case_id:
                raise ConflictError("Idempotency-Key used on another case", code="idempotency_conflict")
            stage = self.stages.get(ref["version"])
            _require(stage)
            if operation == "command_aml_filing":
                if isinstance(stage, AmlCaseAction):
                    _require(not intent and stage.actor_id == actor)
                else:
                    _require(not stage.receipt and bool(stage.intent) == bool(intent))
                    if not stage.intent:
                        owner = stage.decision.reviewer_id if stage.decision else stage.document.maker_id
                        _require(actor == owner)
            else:
                _require(isinstance(stage, FilingRevision) and stage.receipt and stage.intent.submitted_by == actor)
            response = filing.no_filing_summary(stage) if isinstance(stage, AmlCaseAction) else filing.summary(stage)
        else:
            stored = json.loads(self.get(ref["asset_id"]))
            _require(stored["binding"] == canonical_hash([self.tenant, actor, operation, key, row["request_sha256"]]))
            response = stored["response"]
        state.idempotency[self.tenant, actor, operation, key] = IdempotencyReceipt(
            self.tenant, actor, operation, key, row["request_sha256"], row["response_status"], response,
            None, row["completed_at"],
        )

    def save_reliability(self, before, state):
        for old, receipt in _changed(before.idempotency, state.idempotency):
            _require(not old and not receipt.error)
            if self.scope.area == "filing":
                ref = dict(case_id=self.scope.case_id, version=receipt.response_value["version"])
            else:
                binding = canonical_hash([self.tenant, receipt.actor_id, receipt.operation, receipt.key, receipt.request_sha256])
                ref = dict(asset_id=self.put("response", _json(dict(binding=binding, response=receipt.response_value))))
            self.insert("core.idempotency_record", tenant_id=receipt.tenant_id, actor_id=receipt.actor_id,
                        operation=receipt.operation, idempotency_key=receipt.key, request_sha256=receipt.request_sha256,
                        response_status=receipt.response_status, redacted_response=Jsonb(ref),
                        completed_at=receipt.completed_at, expires_at="infinity")
        # The tenant transaction lock serialises new links, including genesis.
        if state.audit_events:
            tip = next(self.rows("""SELECT position,event_hash FROM aml.audit_link
                                    WHERE tenant_id=%s ORDER BY position DESC LIMIT 1"""), None)
            position, prior = (tip["position"], tip["event_hash"]) if tip else (0, None)
        for event in state.audit_events:
            meta = dict(purpose=event.purpose, result=event.result, reason_code=event.reason_code,
                        aggregate_version=event.aggregate_version)
            record = dict(tenant_id=event.tenant_id, id=event.id, actor_id=event.actor_id,
                        action=event.action, resource_type="aml." + event.aggregate_type,
                        resource_id=event.aggregate_id or event.id, correlation_id=event.correlation_id,
                        outcome="denied" if event.result == "rejected" else "success", classification="restricted_aml",
                        occurred_at=event.recorded_at, prior_hash=prior)
            prior = canonical_hash(dict(record, redacted_changes=meta))
            self.insert("core.audit_event", **record, redacted_changes=Jsonb(meta), event_hash=prior)
            position += 1
            self.insert("aml.audit_link", id=event.id, position=position, event_hash=prior)
        for old, event in _changed(before.outbox, state.outbox):
            fields = dict(status=event.status, available_at=event.next_attempt_at, lease_owner=event.lease_owner,
                          lease_until=event.lease_until, attempt_count=event.attempt_count, last_error_code=event.last_error_code)
            if not old:
                # Domain transactions don't need to read payloads from the relay.
                seq = next(self.rows("""
                    SELECT coalesce(max(sequence_no),0)+1 AS n FROM core.outbox
                    WHERE tenant_id=%s AND producer='M04' AND aggregate_type=%s AND aggregate_id=%s
                """, event.aggregate_type, event.aggregate_id))
                envelope = event.envelope()
                envelope.update(sequence_no=seq["n"], payload=Jsonb(event.payload))
                self.insert("core.outbox", **envelope, **fields)
            else:
                _require(self.db.execute("""
                    UPDATE core.outbox SET status=%s,available_at=%s,lease_owner=%s,lease_until=%s,
                      attempt_count=%s,last_error_code=%s
                    WHERE tenant_id=%s AND producer='M04' AND event_id=%s AND status=%s
                      AND lease_owner IS NOT DISTINCT FROM %s AND lease_until IS NOT DISTINCT FROM %s
                """, (*fields.values(), self.tenant, event.event_id, old.status, old.lease_owner, old.lease_until)).rowcount == 1)
        for old, item in _changed(before.inbox, state.inbox):
            schema, aggregate, version = self.scope.inbox_header
            if not old:
                self.insert("core.inbox", **asdict(item), schema_version=schema, aggregate_type=aggregate,
                            aggregate_version=version, received_at=utc_now())
            else:
                _require(self.db.execute("""
                    UPDATE core.inbox SET status=%s, applied_at=%s, result_code=%s
                    WHERE tenant_id=%s AND consumer='M04' AND producer=%s AND event_id=%s AND status='retry'
                      AND aggregate_type=%s AND aggregate_version=%s AND aggregate_id=%s AND sequence_no=%s
                """, (item.status, item.applied_at, item.result_code, self.tenant, item.producer, item.event_id,
                      aggregate, version, item.aggregate_id, item.sequence_no)).rowcount == 1)

    def load_screenings(self, state):
        contexts = {}
        for row in self.rows("""
            SELECT * FROM core.job_lease WHERE tenant_id=%s AND job_key LIKE 'M04:dispatch:%%'
        """):
            checkpoint = row["checkpoint"]
            context = json.loads(self.get(checkpoint["asset_id"]))
            sid = context["screening_id"]
            _require(row["job_key"] == "M04:dispatch:" + sid and context["job_id"] == row["id"])
            contexts[sid] = context
            self.job_context[sid] = (checkpoint["asset_id"], row["fence_token"])
            leased = checkpoint["status"] == "leased"
            job = Job(
                id=row["id"], tenant_id=self.tenant, kind="dispatch_aml_screening",
                payload={"screening_id": sid}, created_at=row["created_at"], updated_at=row["updated_at"],
                lease_owner=row["worker_id"] if leased else None, lease_until=row["lease_until"] if leased else None,
                status=checkpoint["status"], attempt_count=checkpoint["attempt_count"],
                max_attempts=checkpoint["max_attempts"], last_error_code=checkpoint["last_error_code"],
                redrive_reason=checkpoint["redrive_reason"],
                next_attempt_at=datetime.fromisoformat(checkpoint["next_attempt_at"]) if checkpoint["next_attempt_at"] else None,
            )
            state.jobs[self.tenant, job.id] = job
        for row in self.rows("""
            SELECT s.*, k.application_id FROM aml.screening s JOIN kyc.submission k
              ON (s.tenant_id,s.submission_id,s.customer_id)=(k.tenant_id,k.id,k.customer_id)
              WHERE s.tenant_id=%s
              ORDER BY s.created_at, s.id
        """):
            sid = row["id"]
            context = contexts.get(sid)
            if not context:
                # Stored metadata cannot confer dispatch authority.
                _require(row["status"] != "pending")
            else:
                _require(row["policy_version"] == context["policy_version"]
                         and row["provider_ref"] == context["provider_ref"]
                         and row["restricted_identity_asset_id"] == context["restricted_identity_asset_id"]
                         and row["expires_at"] == (datetime.fromisoformat(context["expires_at"])
                                                   if context["expires_at"] else None))
            row.update(state=row["status"], result_asset_id=row["restricted_result_asset_id"],
                       scope=row["scope"] or [], reason_code=row["reason_code"] or "",
                       policy_version=row["policy_version"] or "", provider_ref=row["provider_ref"] or "",
                       restricted_identity_asset_id=row["restricted_identity_asset_id"] or "")
            item = AmlScreening(**_values(AmlScreening, row))
            state.screenings[self.tenant, sid] = item
            if item.provider_request_id:
                state.screening_request_index[self.tenant, item.provider, item.provider_request_id] = sid
        for job in state.jobs.values():
            item = state.screenings.get((self.tenant, job.payload["screening_id"]))
            _require(item)
            job.payload.update(scope=item.scope, request_sha256=item.request_sha256)

    def save_screenings(self, before, state):
        changed = set()
        for old, item in _changed(before.screenings, state.screenings):
            changed.add(item.id)
            data = dict(status=item.state, provider=item.provider, provider_request_id=item.provider_request_id,
                        policy_version=item.policy_version, provider_ref=item.provider_ref,
                        restricted_identity_asset_id=item.restricted_identity_asset_id, expires_at=item.expires_at,
                        list_version=item.list_version, restricted_result_asset_id=item.result_asset_id,
                        screened_at=item.screened_at, manual_required=item.manual_required)
            if old:
                self.update("aml.screening", item, old, **data)
            else:
                if not next(self.rows("""
                    SELECT 1 FROM kyc.submission k JOIN customer.application a
                      ON (k.tenant_id,k.application_id,k.customer_id)=(a.tenant_id,a.id,a.customer_id)
                    WHERE k.tenant_id=%s AND k.id=%s AND k.customer_id=%s AND k.application_id=%s
                """, item.submission_id, item.customer_id, item.application_id), None):
                    raise ValidationError("invalid screening submission")
                self.insert("aml.screening", tenant_id=item.tenant_id, id=item.id, created_at=item.created_at,
                            updated_at=item.updated_at, customer_id=item.customer_id, submission_id=item.submission_id,
                            scope=Jsonb(item.scope), reason_code=item.reason_code, request_sha256=item.request_sha256, **data)
        for key, job in state.jobs.items():
            sid = job.payload["screening_id"]
            old = before.jobs.get(key)
            if old == job and sid not in changed:
                continue
            asset_id, fence = self.job_context.get(sid, (None, 0))
            if sid in changed:
                changed.remove(sid)
                item = state.screenings[self.tenant, sid]
                asset_id = self.put("dispatch", _json(dict(
                    job_id=job.id, screening_id=sid, policy_version=item.policy_version, provider_ref=item.provider_ref,
                    restricted_identity_asset_id=item.restricted_identity_asset_id, expires_at=item.expires_at,
                )))
            checkpoint = Jsonb(dict(
                asset_id=asset_id, status=job.status, attempt_count=job.attempt_count, max_attempts=job.max_attempts,
                last_error_code=job.last_error_code, redrive_reason=job.redrive_reason,
                next_attempt_at=wire_time(job.next_attempt_at) if job.next_attempt_at else None,
            ))
            new_fence = fence + int(job.status == "leased" and (not old or job.lease_until != old.lease_until))
            owner, until = job.lease_owner or "", job.lease_until or job.created_at
            if not old:
                self.insert("core.job_lease", tenant_id=job.tenant_id, id=job.id, job_key="M04:dispatch:" + sid,
                            created_at=job.created_at, updated_at=job.updated_at, worker_id=owner, lease_until=until,
                            fence_token=new_fence, checkpoint=checkpoint, checkpoint_at=utc_now())
            else:
                _require(self.db.execute("""
                    UPDATE core.job_lease SET worker_id=%s,lease_until=%s,fence_token=%s,
                      checkpoint=%s,checkpoint_at=clock_timestamp()
                    WHERE tenant_id=%s AND id=%s AND job_key=%s AND fence_token=%s
                """, (owner, until, new_fence, checkpoint, self.tenant, job.id, "M04:dispatch:" + sid, fence)).rowcount == 1)
        _require(not changed)

    def load_cases(self, state):
        case_id = self.scope.case_id
        if self.scope.auditor_id and not next(self.rows("""
            SELECT 1 FROM aml.case_read_grant WHERE tenant_id=%s AND case_id=%s AND auditor_actor_id=%s
              AND expires_at > clock_timestamp()
        """, case_id, self.scope.auditor_id), None):
            return  # service denies the grant before case lookup or decryption
        for row in self.rows("""
            SELECT c.*, a.id AS verified_application FROM aml.case_file c
            LEFT JOIN customer.application a ON (a.tenant_id,a.id,a.customer_id)=(c.tenant_id,c.application_id,c.customer_id)
            WHERE c.tenant_id=%s AND c.id=coalesce(%s::uuid,c.id) FOR UPDATE OF c
        """, case_id):
            _require(row["verified_application"])
            case = AmlCaseFile(**_values(AmlCaseFile, row), screening_ids=[], opened_at=row["created_at"],
                               state=row["status"], assignee_id=row["owner_actor_id"], next_review_due_at=row["next_review_at"])
            if case.assignee_id:
                case.maker_actor_ids.add(case.assignee_id)
            if row["screening_id"]:
                case.screening_ids.append(row["screening_id"])
            state.cases[self.tenant, case.id] = case

        def linked(table):
            return self.rows(f"""
                SELECT * FROM aml.{table} WHERE tenant_id=%s AND case_id=coalesce(%s::uuid,case_id)
                ORDER BY created_at,id
            """, case_id)

        for row in linked("case_screening_link"):
            case = state.cases[self.tenant, row["case_id"]]
            if row["screening_id"] not in case.screening_ids:
                case.screening_ids.append(row["screening_id"])
        for case in state.cases.values():
            if self.scope.area not in ("filing", "automation"):
                for sid in case.screening_ids:
                    item = state.screenings.get((self.tenant, sid))
                    _require(item and item.application_id == case.application_id and item.customer_id == case.customer_id)
                    item.case_id = case.id
        for row in linked("case_evidence_link"):
            state.cases[self.tenant, row["case_id"]].restricted_evidence_ids.append(row["evidence_asset_id"])
        for row in linked("case_payment_referral"):
            case = state.cases[self.tenant, row["case_id"]]
            _require(case.application_id == row["application_id"])
            payment = row["original_payment_id"]
            state.case_id_by_payment[self.tenant, payment] = case.id
            case.payment_refs[payment] = row["policy_version"]
        for row in linked("case_read_grant"):
            state.read_grants[self.tenant, row["id"]] = AmlCaseReadGrant(**_values(AmlCaseReadGrant, row))
        for row in linked("case_action"):
            if not row["action_code"].startswith("decision_") and row["actor_id"] != SYSTEM_ACTOR_ID:
                state.cases[self.tenant, row["case_id"]].maker_actor_ids.add(row["actor_id"])
            if case_id and (self.scope.area == "cases"
                            or self.scope.area in ("domain", "filing") and row["action_code"] == NO_FILING):
                state.case_actions[self.tenant, row["id"]] = self.case_action(row)
        for row in self.rows("""
            SELECT h.target_id,h.reason_code FROM core.legal_hold h WHERE h.tenant_id=%s
              AND h.target_type IN ('aml.case_file','aml_case') AND h.action='hold' AND h.effective_at<=now()
              AND NOT EXISTS (SELECT 1 FROM core.legal_hold r WHERE r.tenant_id=h.tenant_id
                AND r.prior_hold_id=h.id AND r.target_id=h.target_id AND r.target_type=h.target_type
                AND r.action='release' AND r.effective_at<=now())
        """):
            case = state.cases.get((self.tenant, row["target_id"]))
            if case:
                case.legal_hold, case.legal_hold_reason_code = True, row["reason_code"]

    def save_cases(self, before, state):
        for old, case in _changed(before.cases, state.cases):
            data = dict(status=case.state, owner_actor_id=case.assignee_id, risk_level=case.risk_level,
                        next_review_at=case.next_review_due_at)
            if old:
                if (old.legal_hold, old.legal_hold_reason_code) != (case.legal_hold, case.legal_hold_reason_code):
                    raise DependencyUnavailableError("legal hold requires the authorized core workflow")
                self.update("aml.case_file", case, old, **data)
            else:
                self.insert("aml.case_file", tenant_id=case.tenant_id, id=case.id, customer_id=case.customer_id,
                            application_id=case.application_id, screening_id=case.screening_ids[0] if case.screening_ids else None,
                            created_at=case.created_at, updated_at=case.updated_at, **data)
            actor = state.audit_events[-1].actor_id
            for sid in case.screening_ids:
                if not old or sid not in old.screening_ids:
                    self.insert("aml.case_screening_link", case_id=case.id, screening_id=sid)
            for ref in case.restricted_evidence_ids:
                if not old or ref not in old.restricted_evidence_ids:
                    self.insert("aml.case_evidence_link", case_id=case.id, evidence_asset_id=ref, added_by=actor)
            for payment, policy in case.payment_refs.items():
                if not old or payment not in old.payment_refs:
                    self.insert("aml.case_payment_referral", case_id=case.id, original_payment_id=payment,
                                application_id=case.application_id, policy_version=policy, referred_by=actor)
        for old, action in _changed(before.case_actions, state.case_actions):
            _require(not old)
            data = asdict(action)
            detail = {k: data.pop(k) for k in ("reason_code", "restricted_note_asset_id", "restricted_evidence_ids",
                                               "due_at", "independent_reviewer_id", "requested_items", "recommendation",
                                               "restriction_scope", "release_conditions", "related_case_id",
                                               "reason", "filing_revision", "case_version")}
            self.insert("aml.case_action", **data,
                        restricted_detail_ciphertext=self.archive.seal(self.tenant, action.id, _json(detail)))
