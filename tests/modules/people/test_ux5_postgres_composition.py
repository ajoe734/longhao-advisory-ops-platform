"""UX5-PEOPLE-DEV-11: Trusted PeopleConfig host composition on disposable PostgreSQL."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import traceback
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS, PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.synthetic_seed import Seeder, iso
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Request
from modules.people import integration as people_integration
from modules.people.integration import PeopleConfig, PeoplePostgresConfig
from modules.people.postgres_repository import PeoplePersistenceUnavailable, PostgresPeopleRepository
from modules.people.repository import SQLitePeopleRepository
from modules.people.service import PeopleRepository, PeopleService
from qa.test_ux_v4_people import (
    CHECKER, HR, SIGNER, OtherTenant, approved, frozen_report, propose, signing_ready,
)

DB = Path(__file__).resolve().parents[3] / "database"
SCHEMA = [*sorted((DB / "migrations").glob("*.sql")), DB / "proposals/ux-v4/people/001_people_projection.sql"]
TENANT, OTHER = str(SYNTHETIC_TENANT_ID), str(OtherTenant.tenant)
SECOND_CHECKER = "hr-maker-checker"
OTHER_CHECKER = "Bearer synthetic-other-hr-supervisor"
OTHER_SIGNER = "Bearer synthetic-other-analyst-signer"
APPROVE = {"decision": "approve", "reason": "合成獨立核驗"}


@contextmanager
def _cluster():
    with TemporaryDirectory(prefix="people-comp-") as root:
        try:
            import pgserver
        except ImportError:
            bins = sorted(
                (p.parent for p in Path("/usr/lib/postgresql").glob("*/bin/initdb") if int(p.parents[1].name) >= 16),
                key=lambda p: int(p.parent.name),
            )
            if not bins or os.geteuid() == 0:
                pytest.fail("NOT RUN: needs pgserver, or PostgreSQL 16+ binaries and a non-root user")
            env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
            data = Path(root) / "data"
            subprocess.run([bins[-1] / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8"],
                           check=True, env=env)
            ctl = [bins[-1] / "pg_ctl", "-D", data, "-w"]
            subprocess.run([*ctl, "-o", f"-h '' -k {root}", "-l", data / "log", "start"], check=True, env=env)
            try:
                yield make_conninfo(host=root, user="postgres", dbname="postgres")
            finally:
                subprocess.run([*ctl, "-m", "fast", "stop"], check=True, env=env)
        else:
            with pgserver.get_server(str(Path(root) / "data"), cleanup_mode="delete") as server:
                yield server.get_uri()


@pytest.fixture(scope="module")
def cluster():
    actors = {(TENANT, str(person.id)) for person in PERSONAS if person.actor_type == "human"}
    actors |= {(str(p.tenant_id), str(p.actor_id)) for p in OtherTenant._principals.values() if p.actor_type == "human"}
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            for path in SCHEMA:
                db.execute(path.read_text(encoding="utf-8"))
            db.execute("CREATE ROLE comp_people LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14")
            db.execute("CREATE ROLE comp_sales LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10")
            db.execute("CREATE ROLE comp_bypass LOGIN NOSUPERUSER BYPASSRLS IN ROLE longhao_m14")
            for tenant in (TENANT, OTHER):
                db.execute("INSERT INTO core.tenant(id, code) VALUES (%s, %s)", (tenant, tenant))
            for tenant, actor in sorted(actors):
                db.execute(
                    "INSERT INTO core.actor(tenant_id, id, subject_ref, actor_type, display_label) "
                    "VALUES (%s, %s, %s, 'human', 'synthetic')",
                    (tenant, actor, actor),
                )
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "people_comp_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(uri, dbname=name, autocommit=True) as db:
        yield SimpleNamespace(
            db=db,
            admin=make_conninfo(uri, dbname=name),
            dsn=make_conninfo(uri, user="comp_people", dbname=name),
        )


def _auth(actor: str) -> dict[str, str]:
    return {"Authorization": PERSONAS_BY_KEY[actor].authorization}


def _people_config(dsn: str, *, synthetic_providers: bool = True, environment: str = "test",
                   allow_missing_modules: bool = True) -> PeopleConfig:
    return PeopleConfig(
        environment=environment,
        synthetic_providers=synthetic_providers,
        allow_missing_modules=allow_missing_modules,
        people_storage=PeoplePostgresConfig(dsn),
    )


def _counts(pg, runtime: PlatformRuntime) -> dict[str, int]:
    return {
        "projection": pg.db.execute("SELECT count(*) FROM people.projection").fetchone()[0],
        "command_event": pg.db.execute("SELECT count(*) FROM people.command_event").fetchone()[0],
        "core_audit": pg.db.execute("SELECT count(*) FROM core.audit_event").fetchone()[0],
        "core_outbox": pg.db.execute("SELECT count(*) FROM core.outbox").fetchone()[0],
        "runtime_audit": len(runtime.store.audits()),
        "runtime_outbox": len(runtime.store.outbox()),
    }


def _transfer_body(seed: Seeder, reason: str = "合成重啟驗證") -> dict:
    return {
        "kind": "transfer",
        "details": {"roles": ["analyst"]},
        "effective_at": iso(datetime.now(timezone.utc) - timedelta(minutes=1)),
        "reason": reason,
        "evidence_id": seed.asset(f"people-comp-{uuid4()}").asset_id,
    }


def _block_sqlite(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("SQLitePeopleRepository must not be used when PeopleConfig is set")

    monkeypatch.setattr(people_integration, "SQLitePeopleRepository", forbidden)


def test_unconfigured_synthetic_host_loses_state_and_receipt_on_restart(monkeypatch):
    """Documents the baseline failure mode without PeopleConfig or LONGHAO_SYNTHETIC_PEOPLE_DB."""
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    config = PlatformConfig(environment="test")

    runtime1 = PlatformRuntime.bootstrap(config, authenticator=OtherTenant())
    with TestClient(create_app(runtime1)) as client1:
        seed1 = Seeder(client1, existing_world(runtime1))
        signer_id = seed1.actor(SIGNER)
        body = _transfer_body(seed1, reason="合成無持久化對照")
        key = "people-dev11-unconfigured-req"
        req = client1.post(
            f"/api/v1/people/staff/{signer_id}/changes",
            json=body,
            headers={**_auth(HR), "If-Match": '"1"', "Idempotency-Key": key},
        )
        assert req.status_code == 201, req.text

    runtime2 = PlatformRuntime.bootstrap(config, authenticator=OtherTenant())
    with TestClient(create_app(runtime2)) as client2:
        after = client2.get(f"/api/v1/people/staff/{signer_id}", headers=_auth(HR))
        assert after.status_code == 200
        assert after.json()["history"] == []
        assert after.headers["ETag"] == '"1"'
        replay = client2.post(
            f"/api/v1/people/staff/{signer_id}/changes",
            json=body,
            headers={**_auth(HR), "If-Match": '"1"', "Idempotency-Key": key},
        )
        # Receipt was lost as well, so the host tries to execute the command again
        # instead of replaying it (and rejects the asset registered in runtime1).
        assert replay.status_code == 422
        assert "Idempotency-Replayed" not in replay.headers


def test_bootstrap_with_people_config_uses_only_postgres_and_ignores_sqlite_env(pg, tmp_path, monkeypatch):
    sentinel = tmp_path / "sentinel.sqlite3"
    sentinel.write_bytes(b"untouched-sentinel")
    missing = tmp_path / "must-not-exist.sqlite3"
    _block_sqlite(monkeypatch)

    for target in (missing, sentinel):
        monkeypatch.setenv("LONGHAO_SYNTHETIC_PEOPLE_DB", str(target))
        runtime = PlatformRuntime.bootstrap(_people_config(pg.dsn), authenticator=OtherTenant())
        assert isinstance(runtime.people, PeopleService)
        assert isinstance(runtime.people.repository, PostgresPeopleRepository)
        assert isinstance(runtime.people.repository, PeopleRepository)
        assert runtime.people.repository.is_fake is False

    assert not missing.exists()
    assert sentinel.read_bytes() == b"untouched-sentinel"

    # Both repository implementations satisfy the shared PeopleRepository protocol.
    sqlite_repo = SQLitePeopleRepository(tmp_path / "protocol-check.sqlite3")
    assert isinstance(sqlite_repo, PeopleRepository)
    service_on_sqlite = PeopleService([], None, lambda *_: False, repository=sqlite_repo)
    assert service_on_sqlite.repository is sqlite_repo

    # Importing PeopleConfig before longhao_platform must not trigger a circular import.
    probe = subprocess.run(
        [
            sys.executable, "-c",
            "from modules.people.integration import PeopleConfig, PeoplePostgresConfig; "
            "from longhao_platform.app import PlatformRuntime; print('OK')",
        ],
        capture_output=True, text=True, check=False,
    )
    assert probe.returncode == 0, probe.stderr
    assert probe.stdout.strip() == "OK"


def test_http_restart_preserves_projection_receipt_and_adds_no_changes_audit_or_outbox(pg, tmp_path, monkeypatch):
    sentinel = tmp_path / "ignored.sqlite3"
    monkeypatch.setenv("LONGHAO_SYNTHETIC_PEOPLE_DB", str(sentinel))
    _block_sqlite(monkeypatch)
    config = _people_config(pg.dsn)

    runtime1 = PlatformRuntime.bootstrap(config, authenticator=OtherTenant())
    with TestClient(create_app(runtime1)) as client1:
        seed1 = Seeder(client1, existing_world(runtime1))
        signer_id = seed1.actor(SIGNER)
        body = _transfer_body(seed1)
        req_key = "people-dev11-http-req-v1"
        dec_key = "people-dev11-http-dec-v1"
        req = client1.post(
            f"/api/v1/people/staff/{signer_id}/changes",
            json=body,
            headers={**_auth(HR), "If-Match": '"1"', "Idempotency-Key": req_key},
        )
        assert req.status_code == 201 and req.headers["Idempotency-Replayed"] == "false", req.text
        change_id = req.json()["id"]
        dec = client1.post(
            f"/api/v1/people/changes/{change_id}/decision",
            json=APPROVE,
            headers={**_auth(CHECKER), "If-Match": req.headers["ETag"], "Idempotency-Key": dec_key},
        )
        assert dec.status_code == 200 and dec.headers["Idempotency-Replayed"] == "false", dec.text
        before = client1.get(f"/api/v1/people/staff/{signer_id}", headers=_auth(HR))
        assert before.status_code == 200
        assert len(before.json()["history"]) == 1
        counts_before = _counts(pg, runtime1)
        assert counts_before["projection"] == 1 and counts_before["command_event"] == 2
        assert counts_before["core_audit"] == 0 and counts_before["core_outbox"] == 0

    del runtime1
    runtime2 = PlatformRuntime.bootstrap(config, authenticator=OtherTenant())
    with TestClient(create_app(runtime2)) as client2:
        after = client2.get(f"/api/v1/people/staff/{signer_id}", headers=_auth(HR))
        assert after.status_code == 200
        assert after.json() == before.json()
        assert after.headers["ETag"] == before.headers["ETag"]

        replay_req = client2.post(
            f"/api/v1/people/staff/{signer_id}/changes",
            json=body,
            headers={**_auth(HR), "If-Match": '"1"', "Idempotency-Key": req_key},
        )
        assert replay_req.status_code == 201
        assert replay_req.headers["Idempotency-Replayed"] == "true"
        assert replay_req.headers["ETag"] == req.headers["ETag"]
        assert replay_req.json() == req.json()

        replay_dec = client2.post(
            f"/api/v1/people/changes/{change_id}/decision",
            json=APPROVE,
            headers={**_auth(CHECKER), "If-Match": req.headers["ETag"], "Idempotency-Key": dec_key},
        )
        assert replay_dec.status_code == 200
        assert replay_dec.headers["Idempotency-Replayed"] == "true"
        assert replay_dec.headers["ETag"] == dec.headers["ETag"]
        assert replay_dec.json() == dec.json()

        conflict = client2.post(
            f"/api/v1/people/staff/{signer_id}/changes",
            json={**body, "reason": "不同內容"},
            headers={**_auth(HR), "If-Match": '"1"', "Idempotency-Key": req_key},
        )
        assert conflict.status_code == 409 and conflict.json()["code"] == "PEOPLE_IDEMPOTENCY_CONFLICT"

        counts_after = _counts(pg, runtime2)
        assert counts_after == counts_before

    assert not sentinel.exists()


def test_invalid_storage_config_and_unreachable_postgres_refuse_without_sqlite_or_dsn_leak(
    pg, tmp_path, monkeypatch, caplog,
):
    missing = tmp_path / "must-not-create.sqlite3"
    monkeypatch.setenv("LONGHAO_SYNTHETIC_PEOPLE_DB", str(missing))
    _block_sqlite(monkeypatch)
    caplog.set_level(logging.DEBUG)

    secret_dsn = "postgresql://secret-user-11:secret-pass-11@127.0.0.1:1/secret-db-11"
    storage = PeoplePostgresConfig(secret_dsn)
    config = _people_config(secret_dsn)
    for token in ("secret-user-11", "secret-pass-11", "secret-db-11", "127.0.0.1"):
        assert token not in repr(storage)
        assert token not in str(storage)
    for rendered in (repr(config), str(config)):
        for token in ("secret-user-11", "secret-pass-11", "secret-db-11", "127.0.0.1:1", "people_storage"):
            assert token not in rendered

    bad_configs = [
        None,
        secret_dsn,
        PeoplePostgresConfig(""),
        PeoplePostgresConfig("   "),
        PeoplePostgresConfig(123),  # type: ignore[arg-type]
        PeoplePostgresConfig("postgresql://secret-user-11:secret-pass-11@localhost/db\x00bad"),
    ]
    for bad in bad_configs:
        cfg = PeopleConfig(environment="test", synthetic_providers=True, people_storage=bad)  # type: ignore[arg-type]
        with pytest.raises(PlatformError) as refused:
            PlatformRuntime.bootstrap(cfg, authenticator=OtherTenant())
        assert (refused.value.status, refused.value.code) == (500, "PEOPLE_PERSISTENCE_INVALID")
        shown = "".join(traceback.format_exception(refused.value)) + refused.value.detail
        for token in ("secret-user-11", "secret-pass-11", "secret-db-11", "127.0.0.1"):
            assert token not in shown

    bad_dsns = [
        secret_dsn,
        "secret-pass-11 not a valid dsn",
        make_conninfo(pg.dsn, user="comp_sales"),
        make_conninfo(pg.dsn, user="comp_bypass"),
        make_conninfo(pg.dsn, user="postgres"),
    ]
    for dsn in bad_dsns:
        with pytest.raises(PeoplePersistenceUnavailable) as refused:
            PlatformRuntime.bootstrap(_people_config(dsn), authenticator=OtherTenant())
        assert (refused.value.status, refused.value.code, refused.value.retryable) == (
            503, "PEOPLE_PERSISTENCE_UNAVAILABLE", True,
        )
        assert refused.value.__suppress_context__ or refused.value.__context__ is None
        shown = "".join(traceback.format_exception(refused.value)) + refused.value.detail
        for token in ("secret-user-11", "secret-pass-11", "secret-db-11", "127.0.0.1", "comp_sales", "comp_bypass"):
            assert token not in shown

    for token in ("secret-user-11", "secret-pass-11", "secret-db-11", "127.0.0.1", "comp_sales", "comp_bypass"):
        assert token not in caplog.text
    assert not missing.exists()


def test_post_bootstrap_postgres_outage_fails_closed_without_sqlite_or_dsn_leak(
    pg, tmp_path, monkeypatch, caplog,
):
    sentinel = tmp_path / "sentinel-outage.sqlite3"
    sentinel.write_bytes(b"untouched-outage")
    monkeypatch.setenv("LONGHAO_SYNTHETIC_PEOPLE_DB", str(sentinel))
    _block_sqlite(monkeypatch)
    caplog.set_level(logging.DEBUG)

    runtime = PlatformRuntime.bootstrap(_people_config(pg.dsn), authenticator=OtherTenant())
    assert "comp_people" not in repr(runtime.people.repository)
    assert pg.dsn not in repr(runtime.people.repository)

    with TestClient(create_app(runtime)) as client:
        seed = Seeder(client, existing_world(runtime))
        signer_id = seed.actor(SIGNER)
        body = _transfer_body(seed, reason="斷線失敗測試")
        pg.db.execute("REVOKE UPDATE ON people.projection FROM longhao_m14")
        read = client.get("/api/v1/people/staff", headers=_auth(HR))
        write = client.post(
            f"/api/v1/people/staff/{signer_id}/changes",
            json=body,
            headers={**_auth(HR), "If-Match": '"1"', "Idempotency-Key": "people-dev11-outage-v1"},
        )
        # A refused connection makes the driver report the database name.
        pg.db.execute("GRANT UPDATE ON people.projection TO longhao_m14")
        assert client.get("/api/v1/people/staff", headers=_auth(HR)).status_code == 200
        database = pg.db.info.dbname
        with psycopg.connect(pg.admin, dbname="template1", autocommit=True) as admin:
            admin.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(sql.Identifier(database)))
        with pytest.raises(psycopg.OperationalError, match=database):
            psycopg.connect(pg.dsn)
        offline_read = client.get("/api/v1/people/staff", headers=_auth(HR))
        offline_write = client.post(
            f"/api/v1/people/staff/{signer_id}/changes",
            json=body,
            headers={**_auth(HR), "If-Match": '"1"', "Idempotency-Key": "people-dev11-outage-v2"},
        )
        for resp in (read, write, offline_read, offline_write):
            assert (resp.status_code, resp.json()["code"], resp.json()["retryable"]) == (
                503, "PEOPLE_PERSISTENCE_UNAVAILABLE", True,
            )
            for token in ("comp_people", "longhao_m14", "people.projection", database):
                assert token not in resp.text
        assert pg.db.execute("SELECT count(*) FROM people.command_event").fetchone()[0] == 0

    for token in ("comp_people", pg.dsn, database):
        assert token not in caplog.text
    assert sentinel.read_bytes() == b"untouched-outage"


def test_cross_tenant_denied_and_revocation_persists_across_restart(pg, tmp_path, monkeypatch):
    missing = tmp_path / "never-used.sqlite3"
    monkeypatch.setenv("LONGHAO_SYNTHETIC_PEOPLE_DB", str(missing))
    _block_sqlite(monkeypatch)
    config = _people_config(pg.dsn)

    runtime1 = PlatformRuntime.bootstrap(config, authenticator=OtherTenant())
    with TestClient(create_app(runtime1)) as client1:
        seed1 = Seeder(client1, existing_world(runtime1))
        version1, content1, _ = frozen_report(seed1)
        signing_ready(seed1, content1["credential_id"])
        qualified = client1.get(
            "/api/v1/people/work-items",
            params={"report_version_id": version1},
            headers=_auth(SIGNER),
        )
        assert qualified.status_code == 200 and qualified.json()["signing_qualification"]["qualified"] is True

        signer_id = seed1.actor(SIGNER)
        analyst_id = seed1.actor("analyst")
        change_id = propose(seed1, "transfer", {"roles": ["analyst"]}).body["id"]

        # Cross-tenant read, write, decision and forged tenant header are all denied.
        assert client1.get("/api/v1/people/staff", headers={"Authorization": OTHER_CHECKER}).json()["items"] == []
        assert client1.get(
            f"/api/v1/people/staff/{signer_id}", headers={"Authorization": OTHER_CHECKER},
        ).status_code == 404
        foreign_write = client1.post(
            f"/api/v1/people/staff/{signer_id}/changes",
            json=_transfer_body(seed1, reason="跨租戶嘗試"),
            headers={"Authorization": OTHER_CHECKER, "If-Match": '"1"', "Idempotency-Key": "people-foreign-write"},
        )
        assert foreign_write.status_code in (403, 404)
        foreign_decision = client1.post(
            f"/api/v1/people/changes/{change_id}/decision",
            json=APPROVE,
            headers={"Authorization": OTHER_CHECKER, "If-Match": '"1"', "Idempotency-Key": "people-foreign-decide"},
        )
        assert foreign_decision.status_code == 404
        forged = client1.get(
            f"/api/v1/people/staff/{signer_id}",
            headers={**_auth(HR), "X-Tenant-Id": OTHER},
        )
        assert forged.status_code == 400 and forged.json()["code"] == "UNTRUSTED_TENANT_HEADER"
        assert pg.db.execute("SELECT count(*) FROM people.command_event WHERE tenant_id = %s", (OTHER,)).fetchone()[0] == 0

        # Record a command by hr-operator, then revoke signer and depart hr-operator.
        hr_body = _transfer_body(seed1, reason="離職前申請")
        hr_key = "people-dev11-departed-hr-key"
        hr_req = client1.post(
            f"/api/v1/people/staff/{analyst_id}/changes",
            json=hr_body,
            headers={**_auth(HR), "If-Match": '"1"', "Idempotency-Key": hr_key},
        )
        assert hr_req.status_code == 201, hr_req.text
        approved(seed1, "revoke", {"role": "analyst_signer"}, subject=SIGNER)
        approved(seed1, "departure", {}, subject=HR, maker=SECOND_CHECKER)
        events_before = pg.db.execute("SELECT count(*) FROM people.command_event").fetchone()[0]

    del runtime1
    runtime2 = PlatformRuntime.bootstrap(config, authenticator=OtherTenant())
    with TestClient(create_app(runtime2)) as client2:
        seed2 = Seeder(client2, existing_world(runtime2))
        version2, _, _ = frozen_report(seed2)
        signer_principal = runtime2.authenticator.authenticate(
            Request("GET", "/api/v1/people/staff", {k.lower(): v for k, v in _auth(SIGNER).items()})
        )
        assert "analyst_signer" not in signer_principal.roles
        assert "analyst_signer" not in client2.get(
            f"/api/v1/people/staff/{signer_id}", headers=_auth(CHECKER),
        ).json()["staff"]["roles"]
        assert client2.get(
            "/api/v1/people/work-items",
            params={"report_version_id": version2},
            headers=_auth(SIGNER),
        ).status_code == 403
        assert client2.get(
            f"/api/v1/people/staff/{signer_id}", headers={"Authorization": OTHER_CHECKER},
        ).status_code == 404
        assert client2.get("/api/v1/people/staff", headers=_auth(HR)).status_code == 403
        departed_replay = client2.post(
            f"/api/v1/people/staff/{analyst_id}/changes",
            json=hr_body,
            headers={**_auth(HR), "If-Match": '"1"', "Idempotency-Key": hr_key},
        )
        assert departed_replay.status_code == 403
        events_after = pg.db.execute("SELECT count(*) FROM people.command_event").fetchone()[0]
        assert events_after == events_before

    assert not missing.exists()


def test_production_and_disabled_synthetic_providers_keep_existing_refusal(pg, tmp_path, monkeypatch):
    missing = tmp_path / "never-created.sqlite3"
    monkeypatch.setenv("LONGHAO_SYNTHETIC_PEOPLE_DB", str(missing))
    _block_sqlite(monkeypatch)

    default_cfg = PeopleConfig(
        environment="test",
        people_storage=PeoplePostgresConfig("postgresql://unused:secret@127.0.0.1:1/unused"),
    )
    assert default_cfg.synthetic_providers is False

    closed_configs = [
        PlatformConfig(environment="test", synthetic_providers=False),
        default_cfg,
        _people_config(pg.dsn, synthetic_providers=False),
        PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False),
        _people_config(pg.dsn, environment="production", synthetic_providers=False, allow_missing_modules=False),
    ]
    for cfg in closed_configs:
        runtime = PlatformRuntime.bootstrap(cfg, authenticator=OtherTenant(), discover_modules=False)
        assert runtime.people is None
        with TestClient(create_app(runtime)) as client:
            resp = client.get("/api/v1/people/staff", headers=_auth(HR))
            assert (resp.status_code, resp.json()["code"]) == (503, "PEOPLE_POLICY_NOT_CONFIGURED")

    with pytest.raises(PlatformError, match="SYNTHETIC_PROVIDER_FORBIDDEN"):
        _people_config(pg.dsn, environment="production", synthetic_providers=True, allow_missing_modules=False)
    assert not missing.exists()

    # Plain PlatformConfig keeps SQLitePeopleRepository strictly for synthetic tests and recovery drill.
    monkeypatch.undo()
    sqlite_path = tmp_path / "synthetic-people.sqlite3"
    monkeypatch.setenv("LONGHAO_SYNTHETIC_PEOPLE_DB", str(sqlite_path))
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=True))
    assert isinstance(runtime.people.repository, SQLitePeopleRepository)
    assert runtime.people.repository.path == sqlite_path
