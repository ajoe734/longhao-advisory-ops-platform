"""UC-21-G governance. Archive checks run offline. Only the hosted job may run PG."""
from hashlib import sha256
import json

import pytest

from scripts import recovery_drill as drill, recovery_governance_drill as governance


@pytest.mark.parametrize("args", [
    ["--source", "governance", "--dsn", "private-value"],
    ["--source", "governance", "--database", "private-value"],
    ["--source", "governance", "--archive", "private-value"],
    ["--source", "governance", "--source", "people"],
    ["--source", "people", "--fault", "restore-failed"],
    ["--fault", "restore-failed"],
])
def test_cli_has_no_destination_or_import_override(args, capsys):
    assert drill.main(args) == 2
    output = capsys.readouterr()
    assert not output.out and "private-value" not in output.err


@pytest.mark.parametrize(("fault", "reason"), [
    ("missing-db", "missing:governance.dump"), ("corrupt-db", "corrupt:governance.dump"),
    ("missing-evidence", "missing:controls.json"), ("corrupt-evidence", "corrupt:controls.json"),
    ("incompatible-version", "incompatible_version"),
])
def test_archive_faults_before_restore(tmp_path, fault, reason):
    # These bytes exercise only the integrity gate, never the PostgreSQL format.
    image = b"PGDMP synthetic"
    trusted = governance._seal(tmp_path, image, {"counts": {}})
    assert governance._verified_dump(tmp_path, trusted) == image
    drill._damage(tmp_path, fault, dataset="governance")
    with pytest.raises(drill.DrillError, match=reason):
        governance._verified_dump(tmp_path, trusted)


def test_rewritten_backup_cannot_replace_this_runs_manifest(tmp_path):
    trusted = governance._seal(tmp_path, b"PGDMP one", {})
    path = tmp_path / "manifest.json"
    rewritten = json.loads(path.read_text())
    other = b"PGDMP two"
    (tmp_path / governance.DUMP).write_bytes(other)
    rewritten["sha256"][governance.DUMP] = sha256(other).hexdigest()
    path.write_text(json.dumps(rewritten))
    with pytest.raises(drill.DrillError, match="manifest_mismatch"):
        governance._verified_dump(tmp_path, trusted)
    path.unlink()
    with pytest.raises(drill.DrillError, match="missing_or_invalid_manifest"):
        governance._verified_dump(tmp_path, trusted)


def test_http_scenario_with_proposal_catalog_in_memory_only(tmp_path):
    # Exercise the same routes, actor grants and historical replay offline.
    # No persistence or backup credit for this check.
    from longhao_platform.app import PlatformRuntime
    from modules.recovery.composition import configure_trusted_governance

    config = governance._proposal_config(tmp_path)
    cases = governance._cases()
    runtime = PlatformRuntime.bootstrap(config, authenticator=governance.Issuer(), discover_modules=False)
    configure_trusted_governance(runtime, cases.adapters())
    with governance.mounted(runtime) as client:
        initial = governance._submit(client, cases, replay=False)
        assert [item["version"] for item in initial] == [1, 1, 2, 1]
        before = governance._views(client, cases)
        assert governance._submit(client, cases, replay=True) == initial
        assert governance._views(client, cases) == before
    assert len(runtime.store.outbox()) == len(runtime.store.audits()) == 4
    assert not any(governance._effects(cases).values())


def test_fake_port_attempts_cannot_be_hidden_by_failed_calls():
    cases = governance._cases()
    with pytest.raises(AssertionError):
        cases.vendor.notify()
    with pytest.raises(drill.DrillError, match="unexpected_provider_call"):
        governance._effects(cases)


def test_vm_cannot_launch_postgres_or_consult_configured_database(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setenv("LONGHAO_TEST_DATABASE_URL", "private-value")
    monkeypatch.setattr(governance.fixtures, "binaries", lambda: pytest.fail("PG discovery"))
    monkeypatch.setattr(governance.psycopg, "connect", lambda *a, **kw: pytest.fail("connected"))
    assert drill.main(["--source", "governance"]) == 1
    output = capsys.readouterr()
    report = json.loads(output.out)
    assert report["status"] == "failed" and report["reason"] == "hosted_postgres_required"
    assert "private-value" not in output.out + output.err


@pytest.mark.parametrize("key", ["PGHOSTADDR", "PGSERVICE", "PGOPTIONS", "LONGHAO_ENV"])
def test_unsafe_environment_fails_before_initdb(monkeypatch, key):
    monkeypatch.setattr(governance, "hosted", lambda: True)
    monkeypatch.setenv(key, "production")
    monkeypatch.setattr(governance.fixtures, "binaries", lambda: pytest.fail("PG discovery"))
    with pytest.raises(drill.DrillError, match="unsafe_environment"):
        drill.run_drill(source="governance")
