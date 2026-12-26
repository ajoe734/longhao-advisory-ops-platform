"""One UC-20 transaction per command against the UX4 and DEV-13 tables."""
from __future__ import annotations

import json
from contextlib import closing, contextmanager
from hashlib import sha256
from uuid import UUID, uuid4, uuid5

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from longhao_platform.bus import CommandBus
from longhao_platform.store import IDEMPOTENCY_PATTERN, command_fingerprint
from longhao_platform.types import CommandResult, PlatformError

from .access_request import ACCESS_DECIDED, ACCESS_REQUESTED
from .evidence import wire_time
from .finding_extension import DECIDED, REQUESTED
from .population import digest
from .repository import AuditProviders, ObjectRef
from .service import POPULATION_GAP_RECORDED
from .workpaper_response import WORKPAPER_RESPONDED

_CREATED_ACTIONS = {
    "create", "sample", "workpaper", "finding", "report", "report_delivery",
    REQUESTED, WORKPAPER_RESPONDED, ACCESS_REQUESTED, POPULATION_GAP_RECORDED,
}
_SNAPSHOT_ONLY_ACTIONS = {
    REQUESTED, DECIDED, WORKPAPER_RESPONDED,
    "plan_return", "report_delivery", ACCESS_REQUESTED, ACCESS_DECIDED, POPULATION_GAP_RECORDED,
}


def unavailable():
    return PlatformError(503, "AUDIT_PERSISTENCE_UNAVAILABLE", retryable=True)


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def insert(db, table, **fields):
    db.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(*table.split(".")),
        sql.SQL(",").join(map(sql.Identifier, fields)),
        sql.SQL(",").join(sql.Placeholder() for _ in fields),
    ), tuple(fields.values()))


def snapshot_id(plan, version):
    return uuid5(plan, f"internal_audit/version/{version}")


class PostgresRepository:
    def __init__(self, catalog, providers: AuditProviders):
        self.catalog = catalog
        self.providers = providers
        self.bus = CommandBus(self)

    @contextmanager
    def transaction(self, tenant, *, write=False):
        if not self.providers.dsn or not self.providers.dsn.strip() or not isinstance(tenant, UUID) or not tenant.int:
            raise unavailable()
        try:
            with closing(psycopg.connect(self.providers.dsn, connect_timeout=5)) as db, db.transaction():
                if not write:
                    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                else:
                    db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL lock_timeout = '10s'")
                if not db.execute("""
                    SELECT NOT rolsuper AND NOT rolbypassrls AND pg_has_role(session_user,'longhao_m14','MEMBER')
                    FROM pg_roles WHERE rolname=session_user
                """).fetchone()[0]:
                    raise unavailable()
                db.execute("SET LOCAL ROLE longhao_m14")
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
                if not db.execute("""
                    SELECT bool_and(relforcerowsecurity AND row_security_active(oid))
                    FROM pg_class WHERE oid IN (
                      'internal_audit.plan'::regclass, 'internal_audit.scope'::regclass,
                      'internal_audit.record'::regclass, 'internal_audit.sample'::regclass,
                      'internal_audit.population'::regclass, 'internal_audit.selection'::regclass,
                      'internal_audit.sample_capture'::regclass, 'internal_audit.sample_lock'::regclass,
                      'core.object_asset'::regclass, 'core.audit_event'::regclass,
                      'core.outbox'::regclass, 'core.idempotency_record'::regclass)
                """).fetchone()[0]:
                    raise unavailable()
                yield Transaction(db, tenant, self.providers)
        except (psycopg.Error, OSError, ValueError, KeyError):
            raise unavailable() from None

    def has_assets(self, tenant, ids):
        with self.transaction(tenant) as tx:
            found = tx.db.execute("""
                SELECT count(*) FROM core.object_asset
                WHERE tenant_id=%s AND id=ANY(%s::uuid[]) AND classification='internal'
            """, (tenant, [UUID(identifier) for identifier in ids])).fetchone()
            return found[0] == len(ids)

    def load(self, tenant, plan_id):
        with self.transaction(tenant) as tx:
            return tx.load(plan_id)

    def plans(self, tenant):
        with self.transaction(tenant) as tx:
            rows = tx.db.execute("""
                SELECT id,version FROM internal_audit.plan WHERE tenant_id=%s ORDER BY created_at,id
            """, (tenant,)).fetchall()
            return [(pid, tx.version(pid, version)["state"]) for pid, version in rows]

    def record_denial(self, command, principal, code):
        with self.transaction(principal.tenant_id, write=True) as tx:
            tx.audit(command, principal, "denied", (code,))

    def execute(self, command, principal, *, producer, handler):
        if principal.actor_type != "human":
            raise PlatformError(403, "AUDIT_STAFF_REQUIRED")
        if type(command.expected_version) is not int or command.expected_version < 0:
            raise PlatformError(422, "INVALID_EXPECTED_VERSION")
        if not isinstance(command.idempotency_key, str) or not IDEMPOTENCY_PATTERN.fullmatch(command.idempotency_key):
            raise PlatformError(428, "IDEMPOTENCY_KEY_REQUIRED")
        fingerprint = command_fingerprint(command)
        with self.transaction(principal.tenant_id, write=True) as tx:
            # Serialize even absent keys and first creates. READ COMMITTED refreshes
            # each subsequent statement after a competing transaction commits.
            key = (principal.tenant_id, principal.actor_id, command.name, command.idempotency_key)
            tx.lock("receipt", *key)
            prior = tx.db.execute("""
                SELECT request_sha256,redacted_response FROM core.idempotency_record
                WHERE tenant_id=%s AND actor_id=%s AND operation=%s AND idempotency_key=%s
            """, key).fetchone()
            pid = command.aggregate_id
            version = command.expected_version + 1
            if prior:
                if prior[0] != fingerprint:
                    raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
                saved = tx.version(pid, version)
                if prior[1] != {"plan_id": str(pid), "version": version, "event_id": saved["event_id"]}:
                    raise unavailable()
                return CommandResult(pid, version, saved["response"], (UUID(saved["event_id"]),), True)

            if "_prior_version" in command.payload:
                tx.lock("plan", principal.tenant_id, UUID(command.payload["supersedes_plan_id"]))
            tx.lock("plan", principal.tenant_id, pid)
            current = tx.load(pid)
            if (current["version"] if current else 0) != command.expected_version:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION")
            if current is None and command.name != "m14.create_audit_plan":
                raise PlatformError(404, "AUDIT_PLAN_NOT_FOUND")
            outcome = handler(current, command, principal)
            event, = outcome.events
            # The published event enum is coarser than the change for extensions.
            action, = outcome.changed_fields
            tx.advance(outcome.state, principal.actor_id, action, event.payload["focus_id"])
            event_id = tx.outbox(self.catalog, command, producer, event, version)
            tx.audit(command, principal, "success", outcome.changed_fields)
            tx.asset({"state": outcome.state, "response": outcome.response, "event_id": str(event_id)},
                     snapshot_id(pid, version))
            insert(tx.db, "core.idempotency_record", tenant_id=tx.tenant, actor_id=principal.actor_id,
                   operation=command.name, idempotency_key=command.idempotency_key, request_sha256=fingerprint,
                   response_status=201 if action in _CREATED_ACTIONS else 200,
                   redacted_response=Jsonb({"plan_id": str(pid), "version": version, "event_id": str(event_id)}),
                   completed_at=wire_time(), expires_at="infinity")
            return CommandResult(pid, version, outcome.response, (event_id,))


class Transaction:
    def __init__(self, db, tenant, providers):
        self.db = db
        self.tenant = tenant
        self.providers = providers

    def lock(self, *parts):
        self.db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                        (json.dumps(["internal_audit", *map(str, parts)]),))

    def asset(self, value, asset_id=None):
        content = canonical(value)
        ref = self.providers.archive.put(self.tenant, content)
        if self.providers.archive.get(self.tenant, ref) != content:
            raise unavailable()
        asset_id = asset_id or uuid4()
        insert(self.db, "core.object_asset", tenant_id=self.tenant, id=asset_id, storage_key=ref.storage_key,
               object_version=ref.object_version, key_ref=ref.key_ref, retention_policy_id=ref.retention_policy_id,
               sha256=sha256(content).hexdigest(), byte_length=len(content), media_type="application/json",
               classification="internal")
        return asset_id

    def version(self, pid, version):
        row = self.db.execute("""
            SELECT storage_key,object_version,key_ref,retention_policy_id,sha256,byte_length
            FROM core.object_asset WHERE tenant_id=%s AND id=%s AND classification='internal'
        """, (self.tenant, snapshot_id(pid, version))).fetchone()
        if not row:
            raise unavailable()
        content = self.providers.archive.get(self.tenant, ObjectRef(*row[:4]))
        if len(content) != row[5] or sha256(content).hexdigest() != row[4]:
            raise unavailable()
        saved = json.loads(content)
        state = saved["state"]
        if (state["tenant_id"], state["id"], state["version"]) != (str(self.tenant), str(pid), version):
            raise unavailable()
        return saved

    def load(self, pid):
        row = self.db.execute("SELECT version FROM internal_audit.plan WHERE tenant_id=%s AND id=%s",
                              (self.tenant, pid)).fetchone()
        return self.version(pid, row[0])["state"] if row else None

    def advance(self, plan, actor, action, focus):
        pid = UUID(plan["id"])
        parent = dict(tenant_id=self.tenant, plan_id=pid)
        version = plan["version"]
        if action == "create":
            insert(self.db, "internal_audit.plan", tenant_id=self.tenant, id=pid, plan_kind=plan["kind"],
                   status=plan["state"], lead_id=plan["lead_id"], reviewer_id=plan["reviewer_id"],
                   period_start=plan["period_start"], period_end=plan["period_end"],
                   scope_sha256=plan["scope_sha256"], created_at=plan["created_at"], updated_at=plan["updated_at"])
            return
        if action == "plan_revise":
            advanced = self.db.execute("""
                UPDATE internal_audit.plan
                SET status=%s, plan_kind=%s, reviewer_id=%s, period_start=%s, period_end=%s, scope_sha256=%s
                WHERE tenant_id=%s AND id=%s AND version=%s RETURNING version
            """, (plan["state"], plan["kind"], plan["reviewer_id"], plan["period_start"], plan["period_end"],
                  plan["scope_sha256"], self.tenant, pid, version - 1)).fetchone()
            if advanced != (version,):
                raise PlatformError(412, "STALE_AGGREGATE_VERSION")
            return
        advanced = self.db.execute("""
            UPDATE internal_audit.plan SET status=%s WHERE tenant_id=%s AND id=%s AND version=%s RETURNING version
        """, (plan["state"], self.tenant, pid, version - 1)).fetchone()
        if advanced != (version,):
            raise PlatformError(412, "STALE_AGGREGATE_VERSION")
        if action == "sample":
            self.capture(plan, parent)
            return
        if action in _SNAPSHOT_ONLY_ACTIONS:
            # 0007 admits only the original record kinds. The immutable version snapshot written
            # by execute keeps the whole history, so nothing is stored as a review or workpaper.
            return

        parent_id = None
        at = plan["updated_at"]
        record_id = focus
        kind = action
        if action == "approve":
            # Draft scopes live in immutable version snapshots. Only the approved
            # revision can establish foreign-key targets for sample capture.
            # Older drafts may already have immutable scope rows. Reuse matching
            # rows and refuse approval if a retired subject could still satisfy a FK.
            existing = set(self.db.execute("""
                SELECT source_type,subject_id FROM internal_audit.scope WHERE tenant_id=%s AND plan_id=%s
            """, (self.tenant, pid)).fetchall())
            approved = {(row["aggregate_type"], UUID(row["aggregate_id"])) for row in plan["scopes"]}
            if existing - approved:
                raise PlatformError(409, "AUDIT_LEGACY_SCOPE_CONFLICT")
            for source_type, subject_id in sorted(approved - existing):
                insert(self.db, "internal_audit.scope", **parent, source_type=source_type, subject_id=subject_id)
            kind, document = "approval", plan["approval"]
            record_id, at = uuid5(pid, "approval"), document["at"]
        elif action == "seal":
            pack = plan["evidence_pack"]
            record_id, at = uuid5(pid, "seal"), pack["ready_at"]
            document = {"pack": {k: v for k, v in pack.items() if k != "sha256"},
                        "sources": [s["source_sha256"] for s in plan["samples"]], "sample_lock": plan["sample_lock"]}
        elif action == "workpaper":
            document = plan["workpapers"][-1]
        elif action == "report":
            # 0007 has one immutable final report slot. Interim reports and
            # subsequent editions remain in the transaction's version archive.
            if not plan["report"] or any(not row.get("interim") for row in plan.get("report_history", ())):
                return
            document = plan["report"]
        else:
            finding = next(f for f in plan["findings"] if f["id"] == focus)
            if action == "finding":
                document, parent_id = finding, finding["workpaper_id"]
            elif action == "remediate":
                kind, document = "remediation", finding["submissions"][-1]
                record_id, parent_id = document["id"], focus
            else:
                kind, document = "review", finding["reviews"][-1]
                record_id, parent_id = uuid4(), finding["submissions"][-1]["id"]
        insert(self.db, "internal_audit.record", **parent, id=record_id, kind=kind, parent_record_id=parent_id,
               actor_id=actor, document_asset_id=self.asset(document), document_sha256=digest(document), recorded_at=at)
        if action == "seal":
            lock = plan["sample_lock"]
            insert(self.db, "internal_audit.sample_lock", **parent, lock_version=version,
                   selection_version=lock["selection_version"], population_sha256=lock["population_sha256"],
                   sample_size=lock["policy"]["size"], seal_record_id=record_id, locked_by=actor,
                   locked_at=at, pack_sha256=pack["sha256"])

    def capture(self, plan, parent):
        basis = plan.get("sampling")
        if basis and len(plan["samples"]) == 1:
            p = plan["population"]
            counts, policy = p["outcome_counts"], basis["policy"]
            selection = dict(**parent, selection_version=basis["selection_version"], sample_size=policy["size"])
            insert(self.db, "internal_audit.population", **selection,
                   approval_record_id=uuid5(parent["plan_id"], "approval"), as_of=p["as_of"],
                   scope_json=canonical(p["scope"]).decode(), scope_sha256=p["scope_sha256"],
                   source_version=p["source_version"], complete=p["complete"], outcomes=p["outcomes"],
                   population_count=p["count"], denied_count=counts["denied"], failed_count=counts["failed"],
                   success_count=counts["success"], manifest_asset_id=self.asset(p["manifest"]),
                   manifest_sha256=p["manifest_sha256"], population_sha256=basis["population_sha256"],
                   method=policy["method"], seed=policy["seed"])
            manifest = {row["id"]: row for row in p["manifest"]}
            for rank, event in enumerate(basis["source_ids"], 1):
                insert(self.db, "internal_audit.selection", **selection, selection_rank=rank, source_event_id=event,
                       event_version=manifest[event]["version"], source_sha256=manifest[event]["source_sha256"])
        sample = plan["samples"][-1]
        source = sample["source"]
        identity = dict(**parent, source_event_id=source["id"], source_sha256=sample["source_sha256"])
        insert(self.db, "internal_audit.sample", **identity, id=sample["id"], source_type=source["aggregate_type"],
               subject_id=source["aggregate_id"], snapshot_asset_id=self.asset(sample["snapshot"]),
               collector_id=sample["captured_by"], collected_at=sample["captured_at"],
               collection_minutes=sample["collection_minutes"])
        if basis:
            insert(self.db, "internal_audit.sample_capture", **identity, selection_version=basis["selection_version"],
                   capture_position=len(plan["samples"]), capture_version=plan["version"], sample_id=sample["id"],
                   selection_reason=sample["selection_reason"])

    def audit(self, cmd, actor, outcome, fields):
        prior = self.providers.chain.lock_prior_hash(self.db, self.tenant)
        event_id = uuid4()
        material = dict(tenant_id=str(self.tenant), actor_id=str(actor.actor_id), action=cmd.name,
                        resource_type=cmd.aggregate_type, resource_id=str(cmd.aggregate_id),
                        correlation_id=str(cmd.correlation_id), outcome=outcome, classification="internal",
                        occurred_at=wire_time(), prior_hash=prior, redacted_changes={k: "changed" for k in fields})
        checksum = digest({**material, "event_id": str(event_id)})
        material["redacted_changes"] = Jsonb(material["redacted_changes"])
        insert(self.db, "core.audit_event", **material, id=event_id, event_hash=checksum)

    def outbox(self, catalog, cmd, producer, event, version):
        definition = catalog.require(event.event_type, producer=producer, aggregate_type=cmd.aggregate_type)
        event_id = uuid4()
        at = wire_time()
        envelope = dict(tenant_id=str(self.tenant), producer=producer, event_id=str(event_id),
                        event_type=event.event_type, schema_version=definition.schema_version,
                        aggregate_type=cmd.aggregate_type, aggregate_id=str(cmd.aggregate_id),
                        aggregate_version=version, sequence_no=version, idempotency_key=f"audit:{event_id}",
                        classification=definition.classification, payload_sha256=digest(event.payload),
                        payload=event.payload, correlation_id=str(cmd.correlation_id),
                        causation_id=str(cmd.causation_id) if cmd.causation_id else None, occurred_at=at, emitted_at=at)
        catalog.validate(envelope)
        envelope["payload"] = Jsonb(event.payload)
        insert(self.db, "core.outbox", **envelope)
        return event_id
