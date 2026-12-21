"""UC-18 recovery via the registered module, using synthetic identities and assets only."""
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4, uuid5

import psycopg
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig, ROOT
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Command, Request
from modules.compliance.http import SyntheticEvidencePort, _MATERIAL_NAMESPACE
from modules.compliance.service import CREATE, MATERIAL, ComplianceService
from qa.test_ux_v4_compliance import MARKETING, PREFIX
from tests.modules.audit.verify_population_schema import binaries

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
