"""UX5-OPS W05. Synthetic, hosted PostgreSQL only. No caller-supplied database or dump."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
from inspect import unwrap
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from database.tools.verify_database import GOVERNANCE_SCHEMA_SQL, numbered_migrations
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import ROOT
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from modules.crm.domain import canonical_hash, utc_now, wire_time
from modules.recovery.composition import configure_trusted_governance
from modules.recovery.postgres_repository import PostgresConfig

from scripts.recovery_drill import (
    DrillError, FORMAT_VERSION, SOURCES, _damage, _elapsed_ms, _require, _verify_manifest,
)

# Share DEV-22's synthetic projections, issuer and temporary event registry.
sys.path.insert(0, str(ROOT / "tests/modules/recovery"))
try:
    import test_ux5_governance_persistence as fixtures
    from test_ux5_trusted_governance import Issuer, mounted
finally:
    sys.path.pop(0)

DUMP, CONTROLS = SOURCES["governance"]


def hosted() -> bool:
    return (os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and os.environ.get("GITHUB_JOB") == "contracts-and-documentation")


def _seal(folder: Path, dump: bytes, before: dict) -> dict:
    _require(dump.startswith(b"PGDMP"), "invalid_dump")
    files = {DUMP: dump, CONTROLS: json.dumps(before, sort_keys=True).encode()}
    trusted = {"format_version": FORMAT_VERSION,
               "sha256": {name: sha256(content).hexdigest() for name, content in files.items()}}
    for name, content in files.items():
        (folder / name).write_bytes(content)
    (folder / "manifest.json").write_text(json.dumps(trusted), encoding="utf-8")
    return trusted


def _verified_dump(folder: Path, trusted: dict) -> bytes:
    _verify_manifest(folder, trusted, "governance")

    def read(name):
        try:
            content = (folder / name).read_bytes()
        except FileNotFoundError:
            raise DrillError(f"missing:{name}") from None
        _require(sha256(content).hexdigest() == trusted["sha256"][name], f"corrupt:{name}")
        return content

    read(CONTROLS)
    # Feed the verified bytes directly to pg_restore to avoid a second read.
    return read(DUMP)


def _proposal_config(root: Path):
    # Reuse the four pure fixture builders outside pytest. Only the temporary
    # directory receives the additional event definitions.
    catalogs = (fixtures.incident_catalog, fixtures.privacy_catalog, fixtures.vendor_catalog)
    config = unwrap(fixtures.proposal_config)(root, *(unwrap(build)(root) for build in catalogs))
    return replace(config, synthetic_providers=False)


def _cases(previous=None):
    if previous is None:
        cases = fixtures.Cases()
    else:
        # Only the independent fake authority and original projections survive.
        cases = fixtures.Cases(previous.originals)
        cases.versions.update(previous.versions)
    cases.grant(fixtures.OWNER, cases.privacy.original.request_id, "refresh")
    return cases


def _effects(cases):
    calls = {
        "incident_external": len(cases.incident.external_calls),
        "vendor_external": len(cases.vendor.external_actions),
        "incident_lookup": len(cases.incident.lookups),
        "privacy_lookup": len(cases.privacy.calls),
        "vendor_lookup": len(cases.vendor.lookups),
    }
    _require(not any(calls.values()), "unexpected_provider_call")
    return calls


@contextmanager
def _client(config, cases, storage: PostgresConfig, *, foreign=False):
    _require(type(storage) is PostgresConfig, "postgres_required")
    issuer = Issuer()
    if foreign:
        # Same actors, case identifiers and grants. The foreign tenant has no
        # matching revisions, so the committed-version check must deny access.
        authenticate = issuer.authenticate
        issuer.authenticate = lambda request: replace(authenticate(request), tenant_id=fixtures.OTHER)
        cases.grants = {(replace(actor, tenant_id=fixtures.OTHER), uid, action)
                        for actor, uid, action in cases.grants}
    runtime = PlatformRuntime.bootstrap(config, authenticator=issuer, discover_modules=False)
    configure_trusted_governance(runtime, cases.adapters(), persistence=storage)
    with mounted(runtime) as client:
        yield client
    _require(not runtime.store.outbox() and not runtime.store.audits(), "memory_fallback")
    _effects(cases)


def _commands(cases):
    for root, uid, actor, module, body in cases.cases:
        yield root, uid, actor, module, body, 0, "original-key"
        if module.AGGREGATE == "privacy_request":
            # A current v2 read must coexist with the historical receive receipt.
            yield root, uid, actor, module, {"action": "refresh"}, 1, "refresh-key"


def _submit(client, cases, *, replay: bool):
    results = []
    for root, uid, actor, module, body, version, key in _commands(cases):
        response = fixtures.post(client, f"{root}/{uid}", fixtures.auth(actor), body, version=version, key=key)
        _require(response.status_code == 200, f"command_failed:{module.AGGREGATE}:{response.status_code}")
        _require(response.headers.get("idempotency-replayed") == ("true" if replay else "false"),
                 "unexpected_replay_flag")
        value = response.json()
        _require(value["version"] == version + 1 and value["action"] == body["action"], "receipt_mismatch")
        if not replay:
            cases.versions[uid] = value["version"]
        results.append(value)
    return results


def _views(client, cases):
    views = {}
    for root, uid, actor, module, _ in cases.cases:
        response = client.get(f"{root}/{uid}", headers=fixtures.auth(actor))
        _require(response.status_code == 200, f"read_failed:{module.AGGREGATE}:{response.status_code}")
        value = response.json()
        _require(value["version"] == cases.versions[uid], "case_version_mismatch")
        views[module.AGGREGATE] = value
    return views


def _foreign_reads(client, cases):
    denied = {}
    for root, uid, actor, module, _ in cases.cases:
        response = client.get(f"{root}/{uid}", headers=fixtures.auth(actor))
        _require(response.status_code == 403 and "version" not in response.json()
                 and "idempotency-replayed" not in response.headers, "cross_tenant_read")
        denied[module.AGGREGATE] = response.status_code
    return denied


@dataclass(frozen=True)
class _Cluster:
    root: Path
    binaries: Path

    def tool(self, name, *args, data=None):
        try:
            return subprocess.run(
                [self.binaries / name, *args], env={"LC_ALL": "C", "PATH": os.defpath},
                input=data, capture_output=True, timeout=90, check=True,
            ).stdout
        except subprocess.CalledProcessError as error:
            if name == "pg_restore" and b'schema "recovery" already exists' in error.stderr:
                raise DrillError("pg_restore_schema_conflict") from None
            raise DrillError(f"{name}_failed") from None
        except (OSError, subprocess.SubprocessError):
            raise DrillError(f"{name}_failed") from None

    def admin(self, database):
        return psycopg.connect(host=str(self.root), port=5432, user="postgres", dbname=database,
                               connect_timeout=5, autocommit=True)

    def storage(self, database):
        dsn = make_conninfo(host=str(self.root), port=5432, user=fixtures.APP, dbname=database)
        return PostgresConfig(dsn, fixtures.SyntheticChain())

    def dump(self):
        return self.tool("pg_dump", "-h", self.root, "-p", "5432", "-U", "postgres", "-w",
                         "--format=custom", "--dbname=ops_source")

    def restore(self, dump, *, conflict):
        with self.admin("postgres") as admin:
            admin.execute("CREATE DATABASE ops_restored TEMPLATE template0")
        with self.admin("ops_restored") as target:
            if conflict:
                # Force a real error partway through the DDL, after core is created.
                target.execute("CREATE SCHEMA recovery")
            try:
                self.tool("pg_restore", "-h", self.root, "-p", "5432", "-U", "postgres", "-w",
                          "--single-transaction", "--exit-on-error", "--dbname=ops_restored", data=dump)
            except DrillError:
                _require(target.execute("SELECT to_regnamespace('core') IS NULL").fetchone()[0],
                         "partial_restore")
                raise
            _require(not conflict, "unexpected_restore_success")


@contextmanager
def _cluster():
    _require(hosted(), "hosted_postgres_required")
    # libpq may combine a Unix socket host with an inherited numeric hostaddr
    # or load a service definition. Never accept connection settings here.
    _require(not any(key.startswith("PG") for key in os.environ)
             and os.environ.get("LONGHAO_ENV", "test") == "test", "unsafe_environment")
    pg = fixtures.binaries()
    _require(pg is not None, "postgres_16_required")
    with TemporaryDirectory(prefix="ops23-", dir="/tmp") as folder:
        root = Path(folder)
        cluster = _Cluster(root, pg)
        data = root / "data"
        cluster.tool("initdb", "-D", data, "--auth-local=trust", "--auth-host=reject",
                     "-U", "postgres", "-E", "UTF8", "--no-locale")
        ctl = ("-D", data, "-w")
        try:
            cluster.tool("pg_ctl", *ctl, "start", "-l", root / "log", "-o", f"-h '' -k {root} -p 5432")
            with cluster.admin("postgres") as admin:
                admin.execute("CREATE DATABASE ops_source TEMPLATE template0")
            yield cluster
        finally:
            if (data / "postmaster.pid").exists():
                cluster.tool("pg_ctl", *ctl, "-m", "fast", "stop")


def _prepare_source(db, cases):
    # Roles are cluster-wide. All target objects, grants, policies and rows must come from the dump.
    for path in numbered_migrations():
        db.execute(path.read_text(encoding="utf-8"))
    db.execute(GOVERNANCE_SCHEMA_SQL)
    db.execute("""
        CREATE ROLE recovery_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
        CREATE FUNCTION core.synthetic_prior() RETURNS text LANGUAGE sql SECURITY DEFINER
            SET search_path=pg_catalog AS $$
                SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                ORDER BY created_at DESC,id DESC LIMIT 1
            $$;
    """)
    for tenant in (SYNTHETIC_TENANT_ID, fixtures.OTHER):
        db.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, str(tenant)))
        for _, _, name, _, _ in cases.cases:
            db.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                          VALUES (%s,%s,%s,'human','synthetic')""", (tenant, PERSONAS_BY_KEY[name].id, name))


def _records(db, cases):
    # to_jsonb preserves infinity timestamps (including receipt expiry) without
    # a lossy Python datetime conversion. Compare full rows, including all IDs.
    counts, hashes = {}, {}
    for table in ("core.tenant", "core.actor", "recovery.governance_revision",
                  "core.idempotency_record", "core.audit_event", "core.outbox"):
        schema, name = table.split(".")
        rows = db.execute(sql.SQL("SELECT to_jsonb(t)::text FROM {} t ORDER BY 1").format(
            sql.Identifier(schema, name))).fetchall()
        counts[name] = len(rows)
        hashes[name] = canonical_hash(rows)

    linked = db.execute("""
        SELECT g.aggregate_type,g.aggregate_id,g.version,r.actor_id,r.operation,r.idempotency_key,o.event_type
        FROM recovery.governance_revision g
        JOIN core.idempotency_record r ON (r.tenant_id,r.id)=(g.tenant_id,g.receipt_id)
        JOIN core.audit_event a ON (a.tenant_id,a.id)=(g.tenant_id,g.audit_id)
        JOIN core.outbox o ON (o.tenant_id,o.event_id)=(g.tenant_id,g.event_id)
        WHERE g.tenant_id=%s AND a.outcome='success' AND a.actor_id=r.actor_id AND a.action=r.operation
          AND a.resource_id=g.aggregate_id AND a.resource_type=g.aggregate_type
          AND o.aggregate_id=g.aggregate_id AND o.aggregate_type=g.aggregate_type
          AND o.aggregate_version=g.version AND o.sequence_no=g.version AND o.correlation_id=a.correlation_id
          AND o.payload=g.response AND o.status='pending' AND o.attempt_count=0
          AND r.response_status=200 AND r.completed_at IS NOT NULL
    """, (SYNTHETIC_TENANT_ID,)).fetchall()
    expected = {(module.AGGREGATE, uid, version + 1, PERSONAS_BY_KEY[actor].id, module.COMMAND, key, module.EVENT)
                for _, uid, actor, module, _, version, key in _commands(cases)}
    _require(set(linked) == expected and all(counts[name] == len(expected) for name in
             ("governance_revision", "idempotency_record", "audit_event", "outbox")), "evidence_mismatch")
    return {"counts": counts, "sha256": hashes}


def _measure(db, client, cases):
    views = _views(client, cases)
    return {**_records(db, cases), "versions": {kind: value["version"] for kind, value in views.items()},
            "views_sha256": canonical_hash(views), "fake_calls": _effects(cases)}


def _check_rls(storage):
    with psycopg.connect(storage.dsn) as reader:
        reader.execute("SET LOCAL ROLE longhao_m14")
        for tenant, count in ((SYNTHETIC_TENANT_ID, 4), (fixtures.OTHER, 0)):
            reader.execute("SELECT set_config('app.tenant_id',%s,true)", (str(tenant),))
            visible = reader.execute("""
                SELECT (SELECT count(version) FROM recovery.governance_revision),
                       (SELECT count(*) FROM core.idempotency_record),
                       (SELECT count(*) FROM core.outbox)
            """).fetchone()
            _require(visible == (count,) * 3, "tenant_visibility_mismatch")


def _exercise(cluster: _Cluster, fault):
    config = _proposal_config(cluster.root)
    live = _cases()
    with cluster.admin("ops_source") as source:
        _prepare_source(source, live)
        with _client(config, live, cluster.storage("ops_source")) as client:
            receipts = _submit(client, live, replay=False)
            before = _measure(source, client, live)
        point = wire_time(utc_now())
        start = perf_counter()
        trusted = _seal(cluster.root, cluster.dump(), before)
        backup_ms = _elapsed_ms(start)

        # Keep only this verification session. A misrouted application or
        # restore cannot reconnect to the source and pass a readback check.
        with cluster.admin("postgres") as admin:
            admin.execute("ALTER DATABASE ops_source ALLOW_CONNECTIONS false")
        source.execute("SET default_transaction_read_only=on")
        if fault and fault != "restore-failed":
            _damage(cluster.root, fault, dataset="governance")
        start = perf_counter()
        try:
            dump = _verified_dump(cluster.root, trusted)
            cluster.restore(dump, conflict=fault == "restore-failed")
            storage = cluster.storage("ops_restored")
            _check_rls(storage)
            restored_cases = _cases(live)
            with cluster.admin("ops_restored") as target, _client(config, restored_cases, storage) as client:
                target.execute(GOVERNANCE_SCHEMA_SQL)
                restored = _measure(target, client, restored_cases)
                _require(restored == before, "restored_state_mismatch")
                restore_ms = _elapsed_ms(start)
                replay = _submit(client, restored_cases, replay=True)
                _require(replay == receipts, "historical_receipt_mismatch")
                foreign = _cases(live)
                with _client(config, foreign, storage, foreign=True) as other:
                    rejected = _foreign_reads(other, foreign)
                after = _measure(target, client, restored_cases)
                _require(after == before, "replay_changed_state")
        finally:
            original = _records(source, live)
            _require(all(original[key] == before[key] for key in original), "source_changed")

        return {
            "source": "governance", "scope": "synthetic PostgreSQL, numbered migrations, temporary event catalog",
            "migrations": [path.name for path in numbered_migrations()],
            "postgres_version": source.info.server_version, "recovery_point_utc": point,
            "backup_ms": backup_ms, "restore_and_verify_ms": restore_ms, "backup": trusted,
            "before": before, "restored": restored, "after_replay": after,
            "replayed_receipts": len(replay), "cross_tenant_reads": rejected, "source_unchanged": True,
        }


def run_governance(fault: str | None) -> dict:
    try:
        with _cluster() as cluster:
            return _exercise(cluster, fault)
    except psycopg.Error as error:
        raise DrillError(f"postgres_operation_failed:{error.sqlstate or 'unavailable'}") from None
