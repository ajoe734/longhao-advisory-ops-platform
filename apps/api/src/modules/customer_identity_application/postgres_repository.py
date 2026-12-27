"""M01 relational unit of work. Each callback owns one short PostgreSQL transaction."""
from __future__ import annotations

from collections.abc import Callable, MutableMapping
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, fields
from datetime import timedelta
import json
from typing import Any, Protocol
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .domain import (
    Application, CompanyReturn, ConflictError, Consent, Customer, DependencyUnavailableError,
    ExternalIdentity, ForbiddenError, Job, LegendFlowRegistration,
    MergeCase, MergeStatement, OutboxEvent, RegistrationAttachment, RegistrationCheck, RegistrationConflict,
    RegistrationConsentVersion, RegistrationCorrectionRequest, RegistrationReview,
    StaleVersionError, SyncInvestigation, canonical_hash, new_id, require_uuid, utc_now,
)
from .repository import CommandReceipt, ReceivedEvent, Scope, StoreState, T


class ProtectionPort(Protocol):
    """Host-managed authenticated encryption. Bind tenant and purpose as associated data."""
    is_fake: bool

    def seal(self, tenant: str, purpose: str, plaintext: bytes) -> tuple[str, bytes]: ...
    def unseal(self, tenant: str, purpose: str, key_ref: str, ciphertext: bytes) -> bytes: ...


def _require(ok: Any) -> None:
    if not ok:
        raise DependencyUnavailableError("M01 persistent data unavailable or inconsistent")


def _model(cls, row, **extra):
    return cls(**{f.name: row[f.name] for f in fields(cls) if f.name in row and f.name not in extra}, **extra)


def _columns(item, names):
    return {name: getattr(item, name) for name in names.split()}


class PostgresRepository:
    """No shared connection, process cache, database creation or fallback."""
    is_fake = False

    def __init__(self, dsn: str, protection: ProtectionPort, *, receipt_retention: timedelta):
        if not isinstance(dsn, str) or not dsn.strip() or not all(
            callable(getattr(protection, name, None)) for name in ("seal", "unseal")
        ):
            raise RuntimeError("M01 database and protection adapter required")
        if not isinstance(receipt_retention, timedelta) or receipt_retention <= timedelta():
            raise RuntimeError("M01 receipt retention required")
        if type(getattr(protection, "is_fake", None)) is not bool:
            raise RuntimeError("M01 protection adapter must declare its trust mode")
        self.synthetic_only = protection.is_fake
        self._dsn = dsn
        self.protection = protection
        self.receipt_retention = receipt_retention
        try:
            with self._connection() as db:
                self._check_schema(db)
        except DependencyUnavailableError:
            raise RuntimeError("M01 PostgreSQL role, schema or connection unavailable") from None

    @contextmanager
    def _connection(self):
        try:
            with psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5) as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL TIME ZONE 'UTC'")
                db.execute("SET LOCAL lock_timeout = '10s'")
                roles = db.execute("""
                    SELECT rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole
                    FROM pg_roles WHERE rolname IN (session_user, 'longhao_m01')
                """).fetchall()
                _require(len(roles) == 2 and all(not (
                    r["rolsuper"] or r["rolbypassrls"] or r["rolcreatedb"] or r["rolcreaterole"]
                ) for r in roles))
                db.execute("SET LOCAL ROLE longhao_m01")
                yield db
        except (psycopg.Error, OSError):
            # Driver diagnostics can contain DSNs, SQL arguments and constraint row values.
            raise DependencyUnavailableError("M01 persistence unavailable") from None

    @staticmethod
    def _check_schema(db):
        tables = [
            "customer.customer", "customer.external_identity", "customer.application",
            "customer.consent", "customer.merge_case", "customer.customer_alias",
            "customer.merge_case_evidence", "customer.application_touch", "customer.contact_lookup",
            "customer.registration", "customer.registration_event", "customer.registration_version",
            "customer.correction_request", "customer.m01_job", "customer.command_response",
            "customer.registration_review", "customer.registration_check",
            "customer.registration_conflict", "customer.sync_investigation", "customer.merge_case_statement",
            "customer.company_return", "customer.merge_link_hold",
            "core.outbox", "core.inbox", "core.audit_event", "core.idempotency_record",
        ]
        row = db.execute("""
            SELECT count(*) AS n FROM pg_class c
            WHERE oid = ANY(%s::regclass[]) AND relrowsecurity AND relforcerowsecurity
              AND row_security_active(oid) AND has_table_privilege(oid, 'INSERT')
              AND (oid = 'core.audit_event'::regclass OR has_table_privilege(oid, 'SELECT'))
              AND NOT pg_has_role(session_user, relowner, 'MEMBER')
        """, (tables,)).fetchone()
        _require(row["n"] == len(tables))
        privileges = db.execute("""
            SELECT NOT pg_has_role(session_user,datdba,'MEMBER')
                AND row_security_active('core.actor')
                AND has_table_privilege('core.actor','SELECT')
                AND has_table_privilege('core.actor','UPDATE')
                AND has_table_privilege('customer.customer','UPDATE')
                AND has_table_privilege('customer.application','UPDATE')
                AND has_table_privilege('customer.merge_case','UPDATE')
                AND has_table_privilege('customer.external_identity','UPDATE')
                AND has_table_privilege('core.inbox','UPDATE')
                AND has_table_privilege('core.outbox','UPDATE')
                AND (SELECT bool_and(has_column_privilege('customer.correction_request',col,'UPDATE'))
                     FROM unnest(ARRAY['status','provider_reference','resolution','resolution_ref',
                                       'resolved_by','resolved_at']) AS col)
                AND (SELECT bool_and(has_column_privilege('customer.sync_investigation',col,'UPDATE'))
                     FROM unnest(ARRAY['status','resolution_reason','resolved_by','resolved_at']) AS col)
                AND (SELECT bool_and(has_column_privilege('customer.m01_job',col,'UPDATE'))
                     FROM unnest(ARRAY['status','attempt_count','lease_owner','lease_until','next_attempt_at',
                                       'last_error_code','redrive_reason']) AS col) AS ok
            FROM pg_database WHERE datname=current_database()
        """).fetchone()
        _require(privileges and privileges["ok"])
        db.execute("""SELECT r.event_version, c.original_registration_version, c.supplements_request_id,
                             c.internal_note, p.withdrawal_note, j.correction_id, v.event_version, w.ruleset_version, t.held_reason,
                             a.ordinal, e.ordinal, s.ciphertext
                      FROM customer.registration_version r, customer.correction_request c,
                           customer.application p, customer.m01_job j, customer.application_touch a,
                           customer.merge_case_evidence e, customer.command_response s,
                           customer.registration_event v, customer.registration_review w,
                           customer.company_return t LIMIT 0""")

    def atomic(self, callback: Callable[[StoreState], T], *, scope: Scope | None) -> T:
        if scope is None:
            raise ForbiddenError("M01 requires a trusted tenant and actor")
        tenant = require_uuid(scope.tenant_id, "tenant_id")
        actor = require_uuid(scope.actor_id, "actor_id")
        with self._connection() as db:
            db.execute("SELECT set_config('app.tenant_id', %s, true), set_config('app.actor_id', %s, true)",
                       (tenant, actor))
            # Serialize even absent keys (first subject, receipt and correction).
            # READ COMMITTED acquires fresh snapshots *after* the lock wait.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('M01:' || %s, 0))", (tenant,))
            if not db.execute("SELECT 1 FROM core.actor WHERE tenant_id=%s AND id=%s AND actor_type=%s AND enabled FOR SHARE",
                              (tenant, actor, scope.actor_type)).fetchone():
                raise ForbiddenError("M01 actor is unavailable")
            state = _UnitOfWork(db, self, Scope(tenant, actor, scope.actor_type))
            result = callback(state)
            state.flush()
        return result


class _Rows(MutableMapping):
    """Transaction-local identity map. Lookups load one key, scans load one tenant."""
    def __init__(self, db, tenant, query, keys, decode):
        self.db, self.tenant, self.decode = db, tenant, decode
        self.keys_sql = keys.split()
        self.query = sql.SQL("SELECT * FROM ({}) AS m WHERE tenant_id=%s").format(sql.SQL(query))
        self.current, self.original, self.versions = {}, {}, {}
        self.complete = False

    def _load(self, key=None):
        query = self.query
        args = [self.tenant]
        if key is not None:
            _require(key[0] == self.tenant and len(key) == len(self.keys_sql) + 1)
            for name, value in zip(self.keys_sql, key[1:]):
                query += sql.SQL(" AND {}=%s").format(sql.Identifier(name))
                args.append(value)
        for row in self.db.execute(query, args):
            row = {k: str(v) if isinstance(v, UUID) else v for k, v in row.items()}
            index = (row["tenant_id"], *(row[name] for name in self.keys_sql))
            if index not in self.current:
                value = self.decode(row)
                self.original[index] = deepcopy(value)
                self.current[index] = value
                self.versions[index] = row.get("version")
        if key is None:
            self.complete = True

    def __getitem__(self, key):
        if key not in self.current and not self.complete:
            self._load(key)
        return self.current[key]

    def __setitem__(self, key, value):
        _require(key[0] == self.tenant and getattr(value, "tenant_id", self.tenant) == self.tenant)
        self.current[key] = value

    def __delitem__(self, key):
        raise TypeError("M01 rows cannot be deleted")

    def __iter__(self):
        if not self.complete:
            self._load()
        return iter(self.current)

    def __len__(self):
        if not self.complete:
            self._load()
        return len(self.current)

    def changes(self):
        for key, value in self.current.items():
            if value != self.original.get(key):
                yield self.original.get(key), value

    def additions(self):
        for key, value in self.current.items():
            if key not in self.original:
                yield key, value


class _UnitOfWork(StoreState):
    def __init__(self, db, repository, scope):
        super().__init__()
        self.db, self.repository, self.scope = db, repository, scope
        self.tenant = scope.tenant_id

        def rows(query, decode, keys="id"):
            return _Rows(db, self.tenant, query, keys, decode)

        self.customers = rows("""
            SELECT c.*,
                ARRAY(SELECT contact_hmac FROM customer.contact_lookup l
                      WHERE l.tenant_id=c.tenant_id AND l.customer_id=c.id AND l.revoked_at IS NULL) AS contacts,
                ARRAY(SELECT t.source_ref FROM customer.application_touch t
                      JOIN customer.application a ON a.tenant_id=t.tenant_id AND a.id=t.application_id
                      WHERE a.tenant_id=c.tenant_id AND a.customer_id=c.id ORDER BY t.created_at,t.ordinal,t.id) AS touches
            FROM customer.customer c
        """, self._customer)
        self.identities = rows("""SELECT *, subject_hmac AS subject_hash, proof_asset_id AS proof_ref
                                  FROM customer.external_identity""", lambda r: _model(ExternalIdentity, r))
        self.identity_index = rows("SELECT * FROM customer.external_identity", lambda r: r["id"],
                                   "provider subject_hmac")
        self.contact_index = rows("""SELECT tenant_id, contact_hmac, array_agg(customer_id::text) AS matches
                                     FROM customer.contact_lookup WHERE revoked_at IS NULL
                                     GROUP BY tenant_id, contact_hmac""", lambda r: set(r["matches"]), "contact_hmac")
        self.applications = rows("""SELECT *, status AS state, original_acquisition_ref AS original_acquisition_touch_ref
                                    FROM customer.application""", self._application)
        self.consents = rows("SELECT *, notice_version AS document_version FROM customer.consent",
                             lambda r: _model(Consent, r))
        self.merge_cases = rows("""SELECT *, proposed_by AS proposer_id, reviewed_by AS reviewer_id
                                   FROM customer.merge_case""", self._merge)
        self.link_holds = rows("SELECT * FROM customer.merge_link_hold", lambda r: r["requested_by"], "merge_case_id")
        self.aliases = rows("SELECT * FROM customer.customer_alias", lambda r: r["surviving_customer_id"],
                            "alias_customer_id")
        self.registrations = rows("""SELECT v.*, r.customer_id, v.event_version AS version, v.created_at AS updated_at
                                     FROM customer.registration_version v JOIN customer.registration r USING (tenant_id,id)""",
                                  self._registration, "id event_version")
        self.registration_latest_versions = rows("""
            SELECT r.tenant_id,r.id,max(v.event_version) AS latest FROM customer.registration r
            LEFT JOIN customer.registration_version v USING (tenant_id,id) GROUP BY r.tenant_id,r.id
        """, self._latest)
        self.registration_events = rows("SELECT * FROM customer.registration_event",
                                        lambda r: (r["registration_id"], r["request_sha256"], r["event_version"]), "event_id")
        self.correction_requests = rows("SELECT * FROM customer.correction_request",
                                        lambda r: _model(RegistrationCorrectionRequest, r))
        self.company_returns = rows("SELECT * FROM customer.company_return", lambda r: _model(CompanyReturn, r), "decision_id")
        self.registration_reviews = rows("SELECT * FROM customer.registration_review",
                                         lambda r: _model(RegistrationReview, r))
        self.registration_checks = rows("SELECT * FROM customer.registration_check",
                                        lambda r: _model(RegistrationCheck, r))
        self.registration_conflicts = rows("SELECT * FROM customer.registration_conflict",
                                           lambda r: _model(RegistrationConflict, r))
        self.sync_investigations = rows("SELECT * FROM customer.sync_investigation",
                                        lambda r: _model(SyncInvestigation, r))
        self.jobs = rows("SELECT * FROM customer.m01_job", lambda r: _model(Job, r))
        self.outbox = rows("SELECT *, available_at AS next_attempt_at FROM core.outbox WHERE producer='M01'",
                           self._outbox_event, "event_id")
        self.inbox = rows("SELECT * FROM core.inbox WHERE consumer='M01'", lambda r: _model(ReceivedEvent, r),
                          "consumer producer event_id")
        self.idempotency = rows("""SELECT i.*, r.key_ref, r.ciphertext FROM core.idempotency_record i
                                   LEFT JOIN customer.command_response r USING (tenant_id,id)""",
                                self._receipt, "actor_id operation idempotency_key")

    def _seal(self, purpose, value):
        try:
            data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
            ref, ciphertext = self.repository.protection.seal(self.tenant, purpose, data)
            _require(isinstance(ref, str) and ref.strip() and isinstance(ciphertext, bytes) and ciphertext)
            return ref, ciphertext
        except Exception:
            raise DependencyUnavailableError("M01 data protection unavailable") from None

    def _unseal(self, purpose, ref, ciphertext):
        try:
            _require(ref and ciphertext)
            return json.loads(self.repository.protection.unseal(self.tenant, purpose, ref, ciphertext))
        except Exception:
            raise DependencyUnavailableError("M01 protected data unavailable") from None

    def _customer(self, row):
        pii = self._unseal("customer:" + row["id"], row["pii_key_ref"], row["pii_ciphertext"])
        origin = row["original_marketing_source_ref"]
        touches = [origin] if origin else []
        touches.extend(row["touches"])
        return _model(Customer, row, display_name=pii["display_name"], masked_email=pii["masked_email"],
                      masked_phone=pii["masked_phone"], preferred_locale=row["locale"],
                      merged_into_customer_id=row["merged_into_id"],
                      contact_lookup_hmacs=set(row["contacts"]), acquisition_touches=touches)

    def _application(self, row):
        touches = self.db.execute("""SELECT source_ref FROM customer.application_touch
                                     WHERE tenant_id=%s AND application_id=%s ORDER BY ordinal,occurred_at,id""",
                                  (self.tenant, row["id"]))
        return _model(Application, row, acquisition_touches=[r["source_ref"] for r in touches])

    def _merge(self, row):
        assets = self.db.execute("""SELECT evidence_role, evidence_asset_id::text FROM customer.merge_case_evidence
                                    WHERE tenant_id=%s AND merge_case_id=%s ORDER BY ordinal,created_at,id""",
                                 (self.tenant, row["id"])).fetchall()
        statements = self.db.execute("""SELECT role, actor_id::text, reason_code, note, evidence_asset_ids, created_at
                                        FROM customer.merge_case_statement
                                        WHERE tenant_id=%s AND merge_case_id=%s ORDER BY ordinal""", (self.tenant, row["id"]))
        return _model(MergeCase, row,
                      evidence_asset_ids=[r["evidence_asset_id"] for r in assets if r["evidence_role"] == "proposal"]
                      or [row["evidence_asset_id"]],
                      statements=[MergeStatement(**r) for r in statements],
                      reviewer_evidence_asset_ids=[r["evidence_asset_id"] for r in assets if r["evidence_role"] == "review"])

    @staticmethod
    def _registration(row):
        return _model(LegendFlowRegistration, row,
                      attachments=[RegistrationAttachment(**v) for v in row["attachments"]],
                      consent_versions=[RegistrationConsentVersion(**v) for v in row["consent_versions"]])

    @staticmethod
    def _latest(row):
        _require(row["latest"] is not None)
        return row["latest"]

    @staticmethod
    def _outbox_event(row):
        event = _model(OutboxEvent, row)
        _require(event.payload_sha256 == row["payload_sha256"] and row["schema_version"] == "1.0.0")
        return event

    def _receipt(self, row):
        _require(row["actor_id"] == self.scope.actor_id)
        data = self._unseal("receipt:" + row["id"], row["key_ref"], row["ciphertext"])
        _require(data["request_sha256"] == row["request_sha256"])
        error = ConflictError(**data["error"]) if data["error"] else None
        return _model(CommandReceipt, row, key=row["idempotency_key"], response_value=data["value"],
                      aggregate_version=data["aggregate_version"], error=error)

    def due_events(self, scope, now, limit):
        _require(scope == self.scope)
        locked = self.db.execute("""
            SELECT event_id FROM core.outbox
            WHERE tenant_id=%s AND producer='M01' AND status IN ('pending','retry','leased')
              AND (available_at IS NULL OR available_at <= %s) AND (lease_until IS NULL OR lease_until <= %s)
            ORDER BY emitted_at,sequence_no,event_id LIMIT %s FOR UPDATE SKIP LOCKED
        """, (self.tenant, now, now, limit))
        return [self.outbox[self.tenant, str(row["event_id"])] for row in locked]

    def next_sequence(self, tenant_id, aggregate_type, aggregate_id):
        _require(tenant_id == self.tenant)
        high = self.db.execute("""SELECT coalesce(max(sequence_no),0) AS n FROM core.outbox
                                  WHERE tenant_id=%s AND producer='M01' AND aggregate_type=%s AND aggregate_id=%s""",
                               (self.tenant, aggregate_type, aggregate_id)).fetchone()["n"]
        return high + 1 + sum(1 for _, e in self.outbox.additions()
                              if (e.aggregate_type, e.aggregate_id) == (aggregate_type, aggregate_id))

    def _insert(self, table, values):
        _require(values.get("tenant_id", self.tenant) == self.tenant)
        values = {"tenant_id": self.tenant, **values}
        self.db.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(*table.split(".")), sql.SQL(",").join(map(sql.Identifier, values)),
            sql.SQL(",").join(sql.Placeholder() for _ in values),
        ), [Jsonb(v) if isinstance(v, (list, dict)) else v for v in values.values()])

    def _update(self, table, key, version, values):
        conditions = dict(tenant_id=self.tenant, version=version, **key)
        result = self.db.execute(sql.SQL("UPDATE {} SET {} WHERE {}").format(
            sql.Identifier(*table.split(".")),
            sql.SQL(",").join(sql.SQL("{}=%s").format(sql.Identifier(k)) for k in values),
            sql.SQL(" AND ").join(sql.SQL("{}=%s").format(sql.Identifier(k)) for k in conditions),
        ), [*(Jsonb(v) if isinstance(v, (list, dict)) else v for v in values.values()), *conditions.values()])
        if result.rowcount != 1:
            raise StaleVersionError("M01 row changed during the transaction")

    def _customers(self):
        for old, customer in self.customers.changes():
            values = dict(status=customer.status, locale=customer.preferred_locale,
                          maintenance_owner_id=customer.maintenance_owner_id,
                          merged_into_id=customer.merged_into_customer_id)
            pii_fields = "display_name masked_email masked_phone"
            pii = _columns(customer, pii_fields)
            if not old or _columns(old, pii_fields) != pii:
                values["pii_key_ref"], values["pii_ciphertext"] = self._seal("customer:" + customer.id, pii)
            if not old:
                self._insert("customer.customer", {
                    **_columns(customer, "id version created_at updated_at original_marketing_attribution_id original_marketing_source_ref"),
                    **values,
                })
            elif customer.version != old.version:
                _require(customer.version == old.version + 1)
                self._update("customer.customer", {"id": customer.id}, old.version, values)
        for old, identity in self.identities.changes():
            if old:
                self._update("customer.external_identity", {"id": identity.id}, old.version,
                             dict(status=identity.status, revoked_at=identity.updated_at))
                continue
            self._insert("customer.external_identity", {
                **_columns(identity, "id version created_at updated_at customer_id provider verified_at status"),
                "proof_asset_id": identity.proof_ref, "subject_hmac": identity.subject_hash,
                "assurance_level": self.assurance_levels[self.tenant, identity.id],
            })
            key = (self.tenant, identity.customer_id)
            previous = self.customers.original.get(key)
            known = previous.contact_lookup_hmacs if previous else set()
            for digest in self.customers[key].contact_lookup_hmacs - known:
                self._insert("customer.contact_lookup", dict(
                    customer_id=identity.customer_id, contact_type=self.contact_types[self.tenant, digest],
                    contact_hmac=digest, verified_at=identity.verified_at, proof_asset_id=identity.proof_ref,
                ))

    def _applications(self):
        for old, app in self.applications.changes():
            values = _columns(app, "customer_signed_at company_accepted_at customer_signature_id kyc_submission_id "
                                   "suitability_assessment_id business_clearance_id kyc_status suitability_status "
                                   "business_clearance payment_status contract_id withdrawal_reason_code withdrawal_note withdrawn_at")
            values["status"] = app.state
            if not old:
                self._insert("customer.application", {
                    **_columns(app, "id version created_at updated_at customer_id package_version_id service_selections intent preceding_contract_id"),
                    "service_code": app.service_selections[0]["service_code"],
                    "original_acquisition_ref": app.original_acquisition_touch_ref, **values,
                })
            elif app.version != old.version:
                _require(app.version == old.version + 1)
                terms = _columns(app, "package_version_id service_selections")
                if terms != _columns(old, "package_version_id service_selections"):
                    values.update(terms, service_code=app.service_selections[0]["service_code"])
                self._update("customer.application", {"id": app.id}, old.version, values)
            for ordinal, source in enumerate(app.acquisition_touches):
                if old and ordinal < len(old.acquisition_touches):
                    continue
                self._insert("customer.application_touch", dict(
                    application_id=app.id, ordinal=ordinal, source_ref=source,
                    touch_kind="first_touch" if not ordinal and app.original_acquisition_touch_ref else "subsequent_touch",
                    occurred_at=app.created_at if not old else utc_now(), recorded_by=self.scope.actor_id,
                ))
        for _, consent in self.consents.additions():
            values = asdict(consent)
            values["notice_version"] = values.pop("document_version")
            self._insert("customer.consent", values)

    def _merges(self):
        for old, case in self.merge_cases.changes():
            values = dict(status=case.status, reviewed_by=case.reviewer_id, decided_at=case.decided_at,
                          executed_at=case.executed_at, reason_code=case.reason_code)
            held = 0
            if old:
                self._update("customer.merge_case", {"id": case.id}, old.version, values)
                role, actor, assets = "review", case.reviewer_id, case.reviewer_evidence_asset_ids
                if case.status == "proposed":
                    # The case is still open: someone added evidence to the proposal.
                    held = len(old.evidence_asset_ids)
                    role, actor, assets = "proposal", self.scope.actor_id, case.evidence_asset_ids[held:]
            else:
                self._insert("customer.merge_case", {
                    **_columns(case, "id version created_at updated_at source_customer_id target_customer_id"),
                    **values, "proposed_by": case.proposer_id, "evidence_asset_id": case.evidence_asset_ids[0],
                })
                role, actor, assets = "proposal", case.proposer_id, case.evidence_asset_ids
            for position, asset in enumerate(dict.fromkeys(assets), held):
                self._insert("customer.merge_case_evidence", dict(
                    merge_case_id=case.id, ordinal=position, evidence_role=role, evidence_asset_id=asset, added_by=actor,
                ))
            known = len(old.statements) if old else 0
            for ordinal, statement in enumerate(case.statements[known:], known):
                self._insert("customer.merge_case_statement", dict(merge_case_id=case.id, ordinal=ordinal, **asdict(statement)))
            if case.status == "executed":
                self._insert("customer.customer_alias", dict(
                    alias_customer_id=case.source_customer_id, surviving_customer_id=case.target_customer_id,
                    merge_case_id=case.id, reviewer_id=case.reviewer_id,
                ))

    def _registrations(self):
        for _, row in self.registrations.additions():
            if (self.tenant, row.id) not in self.registration_latest_versions.original:
                self._insert("customer.registration", dict(id=row.id, customer_id=row.customer_id))
        for (_, event_id), (registration, digest, version) in self.registration_events.additions():
            self._insert("customer.registration_event", dict(
                event_id=event_id, registration_id=registration, request_sha256=digest, event_version=version,
            ))
        for _, row in self.registrations.additions():
            values = asdict(row)
            for name in ("version", "customer_id", "updated_at"):
                del values[name]
            self._insert("customer.registration_version", values)
        for old, request in self.correction_requests.changes():
            if old:
                self._update("customer.correction_request", {"id": request.id}, old.version,
                             _columns(request, "status provider_reference resolution resolution_ref resolved_by resolved_at"))
            else:
                self._insert("customer.correction_request", asdict(request))
        for table, rows in (("company_return", self.company_returns),
                            ("registration_review", self.registration_reviews), ("registration_check", self.registration_checks),
                            ("registration_conflict", self.registration_conflicts)):
            for _, row in rows.additions():
                self._insert("customer." + table, asdict(row))
        for old, row in self.sync_investigations.changes():
            if old:
                self._update("customer.sync_investigation", {"id": row.id}, old.version,
                             _columns(row, "status resolution_reason resolved_by resolved_at"))
            else:
                self._insert("customer.sync_investigation", asdict(row))
        for old, job in self.jobs.changes():
            if old:
                self._update("customer.m01_job", {"id": job.id}, self.jobs.versions[self.tenant, job.id],
                             _columns(job, "status attempt_count lease_owner lease_until next_attempt_at last_error_code redrive_reason"))
            else:
                self._insert("customer.m01_job", asdict(job))

    def _events(self):
        for old, event in self.outbox.changes():
            if old:
                self._update("core.outbox", dict(event_id=event.event_id, producer="M01"),
                             self.outbox.versions[self.tenant, event.event_id],
                             dict(available_at=event.next_attempt_at, **_columns(
                                 event, "status lease_owner lease_until attempt_count last_error_code")))
            else:
                self._insert("core.outbox", event.envelope())
        for old, event in self.inbox.changes():
            if old:
                key = (self.tenant, event.consumer, event.producer, event.event_id)
                self._update("core.inbox", _columns(event, "consumer producer event_id"), self.inbox.versions[key],
                             _columns(event, "status result_code applied_at"))
            else:
                self._insert("core.inbox", dict(received_at=utc_now(), **asdict(event)))
        for audit in self.audit_events:
            _require(audit.tenant_id == self.tenant and audit.actor_id == self.scope.actor_id)
            self._insert("core.audit_event", dict(
                id=audit.id, actor_id=audit.actor_id, action=audit.action, resource_type=audit.aggregate_type,
                resource_id=audit.aggregate_id or audit.id, correlation_id=audit.correlation_id,
                outcome="denied" if audit.reason_code else "success", classification="personal",
                redacted_changes=_columns(audit, "aggregate_id aggregate_version purpose result reason_code"),
                occurred_at=audit.recorded_at, event_hash=canonical_hash(asdict(audit)),
            ))

    def _receipts(self):
        for _, receipt in self.idempotency.additions():
            _require(receipt.actor_id == self.scope.actor_id)
            receipt_id = new_id()
            self._insert("core.idempotency_record", dict(
                id=receipt_id, idempotency_key=receipt.key, redacted_response={"m01_response_id": receipt_id},
                expires_at=receipt.completed_at + self.repository.receipt_retention,
                **_columns(receipt, "actor_id operation request_sha256 response_status completed_at"),
            ))
            ref, ciphertext = self._seal("receipt:" + receipt_id, {
                "value": receipt.response_value, "request_sha256": receipt.request_sha256,
                "aggregate_version": receipt.aggregate_version,
                "error": _columns(receipt.error, "detail code") if receipt.error else None,
            })
            self._insert("customer.command_response", dict(id=receipt_id, key_ref=ref, ciphertext=ciphertext))

    def flush(self):
        self._customers()
        self._applications()
        self._merges()
        for (_, case_id), actor in self.link_holds.additions():
            self._insert("customer.merge_link_hold", dict(merge_case_id=case_id, requested_by=actor))
        self._registrations()
        self._events()
        self._receipts()
