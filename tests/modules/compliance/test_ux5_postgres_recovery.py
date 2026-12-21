"""UC-18 recovery via the registered module, using synthetic identities and assets only."""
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
from uuid import UUID, uuid4, uuid5

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig, ROOT
from longhao_platform.http import create_app
from longhao_platform.store import command_fingerprint
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Command, PlatformError, Request
from modules.compliance.http import SyntheticEvidencePort, _MATERIAL_NAMESPACE
from modules.compliance.repository import ComplianceConfig, PostgresConfig
from modules.compliance.service import (
    CREATE, DECIDE, MATERIAL, POLICY, POLICY_DECIDE, PROPOSE, REVISE, SUBMIT, USE, ComplianceService,
)
from qa.test_ux_v4_compliance import (
    AUDITOR, MARKETING, PREFIX, REVIEWER, SUPERVISOR, TestAuthenticator as SyntheticIssuer,
    asset, decision, draft, problem, read, target, use, write,
)
from tests.modules.audit.verify_population_schema import binaries
from tests.modules.compliance.test_ux5_policy_applicability import SCOPE, versions
from tests.modules.compliance.test_ux5_principal_projection import _revoke
from tests.modules.compliance.test_ux5_receipt_native_http import LOOKUP, UNKNOWN

SCHEMA = [*sorted((ROOT / "database/migrations").glob("*.sql")),
          ROOT / "database/proposals/ux-v5/compliance/persistence.sql"]


def test_memory_restart_loses_aggregate_and_original_receipt():
    config = PlatformConfig(environment="test")
    runtime = PlatformRuntime.bootstrap(config)
    request = Request("POST", PREFIX + "/materials", {"authorization": PERSONAS_BY_KEY[MARKETING].authorization})
    actor = runtime.authenticator.authenticate(request)
    key = str(uuid4())
    uid = uuid5(_MATERIAL_NAMESPACE, f"{actor.tenant_id}:{actor.actor_id}:{key}")
    evidence = existing_world(runtime).register_asset("合成初稿", content="合成活動內容")
    payload = dict(title="合成活動", content_asset_id=evidence.asset_id, purpose="event", audience="prospects",
                   channel="event", service_scope="existing_services", source_ref="campaign:synthetic-ux18")
    proof = dict(operation=CREATE, aggregate_id=uid, expected_version=0, idempotency_key=key, payload=payload)
    result = runtime.commands.execute(Command("m14." + CREATE, MATERIAL, uid, 0, key, payload), actor)
    assert result.version == 1 and not result.replayed

    def lookup(instance):
        service = ComplianceService(instance, SyntheticEvidencePort(None), register_handlers=False)
        return service.lookup_command_receipt(instance.authenticator.authenticate(request), **proof)

    assert lookup(runtime)["kind"] == "accepted"
    restarted = PlatformRuntime.bootstrap(config)
    assert restarted.store.aggregate(actor.tenant_id, MATERIAL, uid) is None
    assert lookup(restarted) == {"kind": "unknown"}


@pytest.fixture
def engine():
    pg = binaries()
    if not pg:
        pytest.skip("PostgreSQL 16+ executables missing")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="uc18-") as root:
        data = Path(root) / "data"
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8",
                        "--no-locale"], env=env, capture_output=True, check=True)
        yield pg, env, root, data


def test_offline_proposal(engine):
    pg, env, _, data = engine
    checks = """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_class WHERE oid='compliance.command_revision'::regclass
                       AND relrowsecurity AND relforcerowsecurity) THEN
            RAISE EXCEPTION 'missing tenant isolation';
        END IF;
        IF (SELECT count(*) FROM pg_constraint WHERE conrelid='compliance.command_revision'::regclass
            AND contype='f') <> 4 THEN RAISE EXCEPTION 'missing evidence links'; END IF;
        RAISE NOTICE 'UC-18 proposal installed';
    END $$;
    """
    scripts = [path.read_text() for path in SCHEMA] + [checks]
    script = "\n\n".join("\n".join(line for line in part.splitlines() if line.strip()) for part in scripts)
    run = subprocess.run([pg / "postgres", "--single", "-j", "-D", data, "-c", "log_min_messages=notice",
                          "-c", "shared_memory_type=mmap", "-c", "dynamic_shared_memory_type=mmap", "postgres"],
                         env=env, input=script + "\n\n", text=True, capture_output=True, check=True)
    assert not any(word in run.stderr for word in ("ERROR:", "FATAL:", "PANIC:")), run.stderr
    assert "NOTICE:  UC-18 proposal installed" in run.stderr


APP = "uc18_test"
OTHER = UUID(int=1802)
MARKETER = PERSONAS_BY_KEY[MARKETING].principal()


class Issuer(SyntheticIssuer):
    _principals = {
        **SyntheticIssuer._principals,
        "Bearer synthetic-colleague": replace(MARKETER, actor_id=UUID(int=1801)),
        "Bearer synthetic-tenant-b": replace(MARKETER, tenant_id=OTHER),
    }


class SyntheticChain:
    @staticmethod
    def lock_prior_hash(db, tenant):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(tenant),))
        return db.execute("SELECT core.synthetic_prior()").fetchone()[0]


def config(root, user=APP):
    storage = PostgresConfig(make_conninfo(host=str(root), dbname="postgres", user=user), SyntheticChain())
    return ComplianceConfig(environment="test", synthetic_providers=True, compliance_storage=storage)


@contextmanager
def persistent(root, user=APP):
    runtime = PlatformRuntime.bootstrap(config(root, user), authenticator=Issuer())
    touches = []

    def forbidden(*args, **kwargs):
        touches.append(True)
        raise AssertionError("UC-18 must not use the runtime bus or store")

    runtime.commands.execute = forbidden
    for method in ("aggregate", "receipt", "execute", "record_denial", "audits"):
        setattr(runtime.store, method, forbidden)
    with TestClient(create_app(runtime)) as client:
        yield client
    assert not touches and not runtime.store.outbox()


def lookup(client, proof, marker=MARKETING, status=200):
    response = client.post(LOOKUP, json=proof, headers={"Authorization": f"Bearer synthetic-{marker}"})
    assert response.status_code == status, response.text
    assert response.headers["Cache-Control"] == "no-store"
    if status != 200:
        assert {"command", "receipt", "result", "payload"}.isdisjoint(response.json())
    return response.json()


def create_proof(body, key="synthetic-create"):
    uid = uuid5(_MATERIAL_NAMESPACE, f"{TENANT}:{MARKETER.actor_id}:{key}")
    return dict(operation=CREATE, aggregate_id=str(uid), expected_version=0, idempotency_key=key, payload=body)


def unavailable(response):
    problem(response, 503, "COMPLIANCE_PERSISTENCE_UNAVAILABLE")
    assert "idempotency-replayed" not in response.headers
    assert APP not in response.text and "synthetic fault" not in response.text


def test_configured_outage_and_gates(tmp_path):
    with persistent(tmp_path) as client:
        body = draft(client)
        proof = create_proof(body)
        assert client.post(LOOKUP, json=proof).status_code == 401
        assert client.post(PREFIX + "/materials", json=body).status_code == 401
        for path in ("/materials", "/policies", "/materials/" + proof["aggregate_id"]):
            unavailable(read(client, path))
        unavailable(write(client, "/materials", body, key=proof["idempotency_key"]))
        unavailable(write(client, "/materials/" + proof["aggregate_id"] + "/versions", body, version=1))
        assert lookup(client, proof, status=503)["code"] == "COMPLIANCE_PERSISTENCE_UNAVAILABLE"
    settings = config(tmp_path)
    assert str(tmp_path) not in repr(settings)
    for invalid in (None, PostgresConfig("", SyntheticChain()), PostgresConfig(" ", None)):
        with pytest.raises(PlatformError, match="COMPLIANCE_PERSISTENCE_INVALID"):
            PlatformRuntime.bootstrap(replace(settings, compliance_storage=invalid))
    with pytest.raises(PlatformError, match="SYNTHETIC_PROVIDER_FORBIDDEN"):
        replace(settings, environment="production", allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(replace(settings, synthetic_providers=False))
    with TestClient(create_app(runtime)) as client:
        problem(write(client, "/materials", body), 503, "COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE")
        gates = read(client, "/service-gates", "entitlement-service").json()
        assert all(not g["customer_display_allowed"] and not g["service_activation_allowed"] for g in gates["items"])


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
                CREATE ROLE uc18_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
                CREATE ROLE other_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10;
                GRANT USAGE ON SCHEMA compliance TO longhao_m14;
                GRANT SELECT, INSERT ON compliance.command_revision TO longhao_m14;
                CREATE FUNCTION core.synthetic_prior() RETURNS text LANGUAGE sql SECURITY DEFINER
                    SET search_path=pg_catalog AS $$
                        SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                        ORDER BY created_at DESC,id DESC LIMIT 1
                    $$;
                CREATE FUNCTION core.synthetic_fault() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'synthetic fault'; END $$;
            """)
            for tenant in (TENANT, OTHER):
                admin.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, str(tenant)))
                for marker in (MARKETING, REVIEWER, SUPERVISOR, AUDITOR, "colleague", "dual-role"):
                    actor = Issuer().authenticate(Request("GET", PREFIX, {"authorization": f"Bearer synthetic-{marker}"}))
                    admin.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                                     VALUES (%s,%s,%s,'human','synthetic')""", (tenant, actor.actor_id, marker))
            with capsys.disabled():
                print(f"UC-18 {request.node.name} PG {admin.info.server_version} migrations + proposal, {APP}/longhao_m14")
            yield root, admin
    finally:
        subprocess.run([*ctl, "-m", "fast", "stop"], env=env, check=True)


def counts(db):
    return db.execute("""
        SELECT (SELECT count(*) FROM compliance.command_revision),
               (SELECT count(*) FROM core.idempotency_record),
               (SELECT count(*) FROM core.audit_event WHERE outcome='success'),
               (SELECT count(*) FROM core.outbox)
    """).fetchone()
