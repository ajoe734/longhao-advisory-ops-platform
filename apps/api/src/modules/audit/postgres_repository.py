"""One UC-20 transaction per command against the UX4 and DEV-13 tables."""
from __future__ import annotations

import json
from contextlib import closing, contextmanager
from dataclasses import replace
from hashlib import sha256
from uuid import UUID, uuid4, uuid5

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from longhao_platform.bus import CommandBus
from longhao_platform.store import IDEMPOTENCY_PATTERN, command_fingerprint
from longhao_platform.types import AggregateRecord, CommandResult, PlatformError

from .access_request import ACCESS_DECIDED, ACCESS_REQUESTED
from .evidence import wire_time
from .finding_extension import DECIDED, REQUESTED
from .population import digest
from .repository import AuditProviders, ObjectRef
from .service import POPULATION_GAP_RECORDED
from .service_referral import ACCEPT, CHANGED, RECEIVE, REFERRAL, referral_id_for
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
                # Older plan-only hosts must keep working before the shared migration.
                if self.catalog.get(CHANGED) is not None and not db.execute("""
                    SELECT bool_and(relforcerowsecurity AND row_security_active(oid))
                    FROM pg_class WHERE oid IN (
                      'internal_audit.service_referral'::regclass,
                      'internal_audit.service_referral_event_alias'::regclass,
                      'internal_audit.service_referral_history'::regclass)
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

    def mapped_sources(self, tenant):
        with self.transaction(tenant) as tx:
            return {str(official): str(rid) for rid, official, _, _ in tx.verified_aliases().values()}

    def referral_states(self, tenant):
        with self.transaction(tenant) as tx:
            return tx.referrals()

    def aggregate(self, tenant, kind, identifier):
        if kind != REFERRAL:
            raise unavailable()
        with self.transaction(tenant) as tx:
            rows = tx.referrals(identifier)
            if rows:
                return AggregateRecord(tenant, kind, identifier, rows[0]["version"], rows[0])
            return None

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
            if command.aggregate_type == REFERRAL:
                return tx.execute_referral(self.catalog, command, principal, producer, handler, prior, fingerprint)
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

    def referrals(self, identifier=None):
        rows = self.db.execute("""
            SELECT r.id,r.version,r.state,r.linked_plan_id,r.linked_finding_id,r.decision_json,
                   r.initial_snapshot_json,
                   (SELECT jsonb_agg(h.detail_json ORDER BY h.seq)
                    FROM internal_audit.service_referral_history h
                    WHERE (h.tenant_id,h.referral_id)=(r.tenant_id,r.id))
            FROM internal_audit.service_referral r
            WHERE r.tenant_id=%s AND (%s::uuid IS NULL OR r.id=%s)
            ORDER BY r.created_at,r.id
        """, (self.tenant, identifier, identifier)).fetchall()
        result = []
        for rid, version, state, plan, finding, decision, initial, history in rows:
            facts = {k: v for k, v in initial["source"].items() if k != "observed_case_version"}
            if (not history or len(history) != version or history[-1]["state"] != state
                    or digest(facts) != initial["source_fingerprint"]
                    or initial["history"] != history[:1] or initial["id"] != str(rid)
                    or initial["tenant_id"] != str(self.tenant)):
                raise unavailable()
            result.append(dict(initial, version=version, state=state, history=history, decision=decision,
                               initial_snapshot=initial, updated_at=history[-1]["at"],
                               linked_plan_id=str(plan) if plan else None,
                               linked_finding_id=str(finding) if finding else None))
        return result

    def verified_aliases(self):
        # Offline, the steward supplies an immutable, tenant-bound M13 crosswalk.
        # Never infer an association from a case, timestamp, queue or actor name.
        aliases = {}
        rows = self.db.execute("""
            SELECT r.id,r.case_id,r.source_event_id,r.source_fingerprint,
                   a.alias_source_event_id,a.official_fingerprint,p.sha256,collision.id,
                   r.initial_snapshot_json->'source'
            FROM internal_audit.service_referral r
            LEFT JOIN internal_audit.service_referral_event_alias a
              ON (a.tenant_id,a.referral_id)=(r.tenant_id,r.id)
            LEFT JOIN core.object_asset p
              ON (p.tenant_id,p.id)=(a.tenant_id,a.proof_asset_id) AND p.classification='internal'
            LEFT JOIN internal_audit.service_referral collision
              ON (collision.tenant_id,collision.source_event_id)=(a.tenant_id,a.alias_source_event_id)
            WHERE r.tenant_id=%s AND r.source_event_id_origin='derived_query_shim'
        """, (self.tenant,)).fetchall()
        for rid, case, legacy, original, official, current, proof, collision, source in rows:
            binding = dict(tenant_id=str(self.tenant), case_id=str(case), referral_id=str(rid),
                           legacy_id=str(legacy), legacy_fingerprint=original,
                           alias_source_event_id=str(official), official_fingerprint=current)
            facts = {k: v for k, v in source.items() if k != "observed_case_version"}
            if not official or collision or digest(binding) != proof or digest(facts) != original:
                raise PlatformError(503, "AUDIT_REFERRAL_CUTOVER_INCOMPLETE")
            aliases[official] = aliases[legacy] = (rid, official, current, legacy)
        return aliases

    def execute_referral(self, catalog, cmd, principal, producer, handler, prior, fingerprint):
        # Called only from execute(), under the same receipt lock and transaction.
        receive = cmd.name == f"m14.{RECEIVE}"
        rid = cmd.aggregate_id
        alias = None
        fingerprints = {fingerprint}
        if receive:
            source = UUID(cmd.payload["source_event_id"])
            alias = self.verified_aliases().get(source)
            if alias:
                rid, official, expected_digest, legacy = alias
                # The same K1 may cross cutover in either direction. Only substitute
                # a proven alias, keeping every other byte of the request bound.
                alternate = legacy if source == official else official
                fingerprints.add(command_fingerprint(replace(
                    cmd, aggregate_id=referral_id_for(self.tenant, alternate),
                    payload={**cmd.payload, "source_event_id": str(alternate)},
                )))
                cmd = replace(cmd, aggregate_id=referral_id_for(self.tenant, official),
                              payload={**cmd.payload, "source_event_id": str(official)})
        if prior and prior[0] not in fingerprints:
            raise PlatformError(409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
        self.lock("referral", self.tenant, rid)
        rows = self.referrals(rid)
        current = rows[0] if rows else None
        version = cmd.expected_version + 1
        receipt = {"referral_id": str(rid), "version": version}
        if prior and (not current or prior[1] != receipt or current["version"] < version):
            raise unavailable()
        if not receive and prior:
            return CommandResult(rid, version, {}, (), True)  # service reprojects current UC-20-C
        if receive and cmd.expected_version != 0:
            raise PlatformError(412, "STALE_AGGREGATE_VERSION")
        if not receive and (current["version"] if current else 0) != cmd.expected_version:
            raise PlatformError(412, "STALE_AGGREGATE_VERSION")
        if cmd.name == f"m14.{ACCEPT}" and isinstance(cmd.payload.get("plan_id"), str):
            # Serializes the read_plan decision with ordinary UC-20-C plan writers.
            try:
                plan_id = UUID(cmd.payload["plan_id"])
            except ValueError:
                raise PlatformError(422, "AUDIT_INVALID_REQUEST") from None
            self.lock("plan", self.tenant, plan_id)

        # Revalidate the whole authoritative batch on every intake, even a K1/K2 replay.
        outcome = handler(None if receive else current, cmd, principal)
        row = outcome.state
        replay = receive and current is not None
        if replay:
            expected = expected_digest if alias else current["source_fingerprint"]
            # An alias can supply previously unavailable evidence but may not
            # replace an event version, queue or asset already on record.
            original = current["source"]
            fixed = {"case_id", "action", "occurred_at", "restricted", "reason_code"}
            fixed.update(k for k in ("case_version", "target_queue", "evidence_asset_ids") if original.get(k))
            if (row["source_fingerprint"] != expected or
                    any(row["source"].get(k) != original[k] for k in fixed)):
                raise PlatformError(409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")
            event_ids = ()
        else:
            if alias:
                raise unavailable()
            self.save_referral(rid, row)
            event, = outcome.events
            event_ids = (self.outbox(catalog, cmd, producer, event, version),)
            self.audit(cmd, principal, "success", outcome.changed_fields)
        if not prior:
            insert(self.db, "core.idempotency_record", tenant_id=self.tenant, actor_id=principal.actor_id,
                   operation=cmd.name, idempotency_key=cmd.idempotency_key, request_sha256=fingerprint,
                   response_status=201 if receive and not replay else 200,
                   redacted_response=Jsonb(receipt), completed_at=wire_time(), expires_at="infinity")
        return CommandResult(rid, version, {} if replay else outcome.response, event_ids, replay)

    def save_referral(self, rid, row):
        if row["version"] == 1:
            source = row["source"]
            insert(self.db, "internal_audit.service_referral", tenant_id=self.tenant, id=rid,
                   state=row["state"], case_id=source["case_id"], source_event_id=source["source_event_id"],
                   source_event_id_origin=source["source_event_id_origin"], source_fingerprint=row["source_fingerprint"],
                   initial_snapshot_json=Jsonb(row["initial_snapshot"]), created_by=row["created_by"],
                   created_at=row["created_at"], updated_at=row["updated_at"])
        else:
            advanced = self.db.execute("""
                UPDATE internal_audit.service_referral
                SET state=%s,linked_plan_id=%s,linked_finding_id=%s,decision_json=%s
                WHERE tenant_id=%s AND id=%s AND version=%s RETURNING version
            """, (row["state"], row["linked_plan_id"], row["linked_finding_id"], Jsonb(row["decision"]),
                  self.tenant, rid, row["version"] - 1)).fetchone()
            if advanced != (row["version"],):
                raise PlatformError(412, "STALE_AGGREGATE_VERSION")
        item = row["history"][-1]
        insert(self.db, "internal_audit.service_referral_history", tenant_id=self.tenant, referral_id=rid,
               seq=row["version"], event_kind=item["event"], actor_id=item["actor_id"],
               recorded_at=item["at"], detail_json=Jsonb(item))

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
