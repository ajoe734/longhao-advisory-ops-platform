"""UC-21-D/E/F across fresh interpreters, using DEV-20's proposal registry and issuer."""
import multiprocessing
import os
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from longhao_platform.contracts import PlatformConfig, ROOT

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.types import Command, PlatformError
from modules.recovery.composition import configure_trusted_governance
from modules.recovery.postgres_repository import PostgresConfig
from modules.recovery.sources import CaseGrant
from test_ux5_governance_composition import (
    CHECKER, CONTRACT, OWNER, REVIEWER, auth, incident_catalog, local_state, post, privacy_catalog, proposal_config, vendor_catalog,
)
from test_ux5_trusted_governance import NativeSources, bootstrap, mounted
from tests.modules.audit.verify_population_schema import binaries

PROPOSAL = ROOT / "database/proposals/ux-v5/ops/governance-persistence.sql"
SCHEMA = [*sorted((ROOT / "database/migrations").glob("*.sql")), PROPOSAL]
OTHER = UUID(int=202621)
APP = "recovery_test"


class Cases(NativeSources):
    """Only the source projections and the independent authority survive restart."""

    def __init__(self, originals=None, version=0):
        super().__init__()
        if originals:
            self.incident.facts, self.privacy.original, self.vendor.source, self.vendor.terms = originals
            facts, original, scope, _ = originals
            self.grants.clear()
            cases = []
            for (root, _, name, module, _), uid, body in zip(self.cases, (
                facts.incident_id, original.request_id, scope.engagement_id,
            ), (
                {"action": "assess", "digest": facts.digest},
                {"action": "receive"},
                {"action": "submit", "scope_digest": scope.digest},
            ), strict=True):
                cases.append((root, uid, name, module, body))
                self.grant(name, uid, "view", body["action"])
            self.cases = tuple(cases)
        self.versions = {uid: version for _, uid, *_ in self.cases}

    @property
    def originals(self):
        return self.incident.facts, self.privacy.original, self.vendor.source, self.vendor.terms

    def resolve(self, tenant_id, actor_id, aggregate, uid, action):
        for actor, case, permission in self.grants:
            if (actor.tenant_id, actor.actor_id, case, permission) == (tenant_id, actor_id, uid, action):
                return CaseGrant(actor, aggregate, uid, action, self.versions[uid])

    def check_effects(self):
        assert not self.incident.external_calls and not self.vendor.external_actions
        assert not self.privacy.calls and not self.incident.lookups and not self.vendor.lookups


def _memory(config, originals, version):
    cases = Cases(originals, version)
    runtime = bootstrap(config)
    configure_trusted_governance(runtime, cases.adapters())
    results = []
    with mounted(runtime) as client:
        for root, uid, name, module, body in cases.cases:
            response = post(client, f"{root}/{uid}", auth(name), body)
            actor = PERSONAS_BY_KEY[name].principal()
            cmd = Command(module.COMMAND, module.AGGREGATE, uid, 0, "original-key", body)
            row = runtime.store.aggregate(SYNTHETIC_TENANT_ID, module.AGGREGATE, uid)
            receipt = runtime.store.receipt(cmd, actor)
            results.append((response.status_code, response.headers.get("idempotency-replayed"),
                            row.version if row else None, receipt.version if receipt else None))
    cases.check_effects()
    return results


def process(operation, *args):
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as worker:
        return worker.submit(operation, *args).result(timeout=90)


def test_memory_restart_loses_state_and_receipts(proposal_config):
    originals = Cases().originals
    assert process(_memory, proposal_config, originals, 0) == [(200, "false", 1, 1)] * 3
    assert process(_memory, proposal_config, originals, 1) == [(403, None, None, None)] * 3


class SyntheticChain:
    """Only the synthetic chain port may resolve the previous audit hash."""

    @staticmethod
    def lock_prior_hash(db, tenant):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(tenant),))
        return db.execute("SELECT core.synthetic_prior()").fetchone()[0]


def storage(root, user=APP):
    return PostgresConfig(make_conninfo(host=str(root), dbname="postgres", user=user), SyntheticChain())


@contextmanager
def persistent(config, cases, root, user=APP, tenant=SYNTHETIC_TENANT_ID):
    runtime = bootstrap(config)
    if tenant != SYNTHETIC_TENANT_ID:
        issue = runtime.authenticator.authenticate
        runtime.authenticator.authenticate = lambda request: replace(issue(request), tenant_id=tenant)
        cases.grants = {(replace(actor, tenant_id=tenant), uid, action) for actor, uid, action in cases.grants}
        cases.privacy.original = replace(cases.privacy.original, tenant_id=tenant)
    configure_trusted_governance(runtime, cases.adapters(), persistence=storage(root, user))
    touches = []

    def forbidden(*args, **kwargs):
        touches.append(True)
        raise AssertionError("governance must never consult the runtime store")

    for method in ("aggregate", "receipt", "execute", "record_denial"):
        setattr(runtime.store, method, forbidden)
    with mounted(runtime) as client:
        yield client
    assert not touches and not runtime.store.outbox() and not runtime.store.audits()
    cases.check_effects()


def unavailable(response):
    assert response.status_code == 503
    assert response.json()["code"] == "GOVERNANCE_PERSISTENCE_UNAVAILABLE"
    assert "idempotency-replayed" not in response.headers
    assert APP not in response.text and "synthetic fault" not in response.text


def test_configured_store_unavailable_never_uses_memory(tmp_path, proposal_config):
    cases = Cases()
    with persistent(proposal_config, cases, tmp_path) as client:
        for root, uid, name, _, body in cases.cases:
            path = f"{root}/{uid}"
            assert post(client, path, {}, body).status_code == 401
            unavailable(client.get(path, headers=auth(name)))
            unavailable(post(client, path, auth(name), body))
        for index, suffix in [(0, "/investigation"), (0, f"/notices/{uuid4()}"), (1, "/case"),
                              (2, "/eligible?revision=1&digest=" + "a" * 64)]:
            root, uid, name, *_ = cases.cases[index]
            unavailable(client.get(f"{root}/{uid}{suffix}", headers=auth(name)))
    runtime = bootstrap(proposal_config)
    for invalid in (PostgresConfig("", SyntheticChain()), PostgresConfig(" ", None), False):
        with pytest.raises(PlatformError, match="GOVERNANCE_PERSISTENCE_INVALID"):
            configure_trusted_governance(runtime, cases.adapters(), persistence=invalid)


@pytest.fixture
def engine():
    pg = binaries()
    if not pg:
        pytest.skip("PostgreSQL 16+ executables missing")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="ops22-") as root:
        data = Path(root) / "data"
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8",
                        "--no-locale"], env=env, capture_output=True, check=True)
        yield pg, env, root, data


def test_offline_proposal(engine):
    pg, env, _, data = engine
    checks = """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_class WHERE oid='recovery.governance_revision'::regclass
                       AND relrowsecurity AND relforcerowsecurity) THEN
            RAISE EXCEPTION 'missing tenant isolation';
        END IF;
        IF (SELECT count(*) FROM pg_constraint WHERE conrelid='recovery.governance_revision'::regclass
            AND contype='f') <> 4 THEN RAISE EXCEPTION 'missing evidence links'; END IF;
        RAISE NOTICE 'governance proposal installed';
    END $$;
    """
    scripts = [path.read_text() for path in SCHEMA] + [checks]
    script = "\n\n".join("\n".join(line for line in part.splitlines() if line.strip()) for part in scripts)
    run = subprocess.run([pg / "postgres", "--single", "-j", "-D", data, "-c", "log_min_messages=notice",
                          "-c", "shared_memory_type=mmap",
                          "-c", "dynamic_shared_memory_type=mmap", "postgres"], env=env, input=script + "\n\n",
                         text=True, capture_output=True, check=True)
    assert not any(word in run.stderr for word in ("ERROR:", "FATAL:", "PANIC:")), run.stderr
    assert "NOTICE:  governance proposal installed" in run.stderr


@pytest.fixture
def cluster(request, capsys):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("multi-connection PostgreSQL requires the authorized hosted workflow")
    pg, env, root, data = request.getfixturevalue("engine")
    ctl = [pg / "pg_ctl", "-D", data, "-w"]
    subprocess.run([*ctl, "start", "-l", Path(root) / "log", "-o", f"-h '' -k {root}"], env=env, check=True)
    try:
        with psycopg.connect(host=root, user="postgres", dbname="postgres", autocommit=True) as admin:
            for path in SCHEMA:
                admin.execute(path.read_text())
            admin.execute("""
                CREATE ROLE recovery_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
                CREATE ROLE other_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10;
                GRANT USAGE ON SCHEMA recovery TO longhao_m14;
                GRANT SELECT, INSERT ON recovery.governance_revision TO longhao_m14;
                CREATE FUNCTION core.synthetic_prior() RETURNS text LANGUAGE sql SECURITY DEFINER
                    SET search_path=pg_catalog AS $$
                        SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                        ORDER BY created_at DESC,id DESC LIMIT 1
                    $$;
                CREATE FUNCTION core.synthetic_fault() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'synthetic fault'; END $$;
            """)
            for tenant in (SYNTHETIC_TENANT_ID, OTHER):
                admin.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, str(tenant)))
                for name in (OWNER, CONTRACT, REVIEWER, CHECKER):
                    admin.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                                     VALUES (%s,%s,%s,'human','synthetic')""", (tenant, PERSONAS_BY_KEY[name].id, name))
            with capsys.disabled():
                print(f"OPS-22 {request.node.name} PG {admin.info.server_version} migrations + proposal applied, "
                      "recovery_test / longhao_m14")
            yield root, admin
    finally:
        subprocess.run([*ctl, "-m", "fast", "stop"], env=env, check=True)
