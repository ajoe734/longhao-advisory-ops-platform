"""UC-21-G governance. Archive checks run offline. Only the hosted job may run PG."""
from hashlib import sha256
import json
import os
import subprocess
import sys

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


@pytest.fixture
def hosted(monkeypatch):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("PostgreSQL drill requires the authorized hosted module job")
    assert governance.hosted(), "governance drill needs the hosted contracts-and-documentation job"
    # No inherited libpq connection configuration, even on hosted runners.
    for key in list(os.environ):
        if key.startswith("PG"):
            monkeypatch.delenv(key)


def test_hosted_cli_backup_restore_rebuild_and_replay(hosted, tmp_path, capsys):
    sentinel = tmp_path / "untouched"
    sentinel.write_bytes(b"synthetic sentinel")
    run = subprocess.run(
        [sys.executable, "-B", drill.__file__, "--source", "governance"],
        cwd=tmp_path, env=dict(os.environ, LONGHAO_TEST_DATABASE_URL="private-value",
                              LONGHAO_DECISION_SQLITE_PATH=str(sentinel), LONGHAO_SYNTHETIC_PEOPLE_DB=str(sentinel)),
        text=True, capture_output=True, timeout=180,
    )
    assert "private-value" not in run.stdout + run.stderr
    assert run.returncode == 0, run.stdout
    report = json.loads(run.stdout)
    assert report["status"] == "passed" and report["source"] == "governance"
    assert report["postgres_version"] >= 160000 and "numbered migrations" in report["scope"]
    assert "0010_recovery_governance.sql" in report["migrations"]
    assert set(report["backup"]["sha256"]) == {"governance.dump", "controls.json"}
    before = report["before"]
    assert before == report["restored"] == report["after_replay"]
    assert before["counts"] == {
        "tenant": 2, "actor": 6, "governance_revision": 4,
        "idempotency_record": 4, "audit_event": 4, "outbox": 4,
    }
    assert set(before["sha256"]) == set(before["counts"])
    assert before["versions"] == {"security_incident": 1, "privacy_request": 2, "vendor_engagement": 1}
    assert report["replayed_receipts"] == 4 and report["source_unchanged"]
    assert report["cross_tenant_reads"] == {kind: 403 for kind in before["versions"]}
    assert before["fake_calls"] == {
        "incident_external": 0, "vendor_external": 0, "incident_lookup": 0, "privacy_lookup": 0, "vendor_lookup": 0,
    }
    assert report["backup_ms"] > 0 and report["restore_and_verify_ms"] > 0
    assert list(tmp_path.iterdir()) == [sentinel] and sentinel.read_bytes() == b"synthetic sentinel"
    with capsys.disabled():
        print("OPS-23 hosted governance restore", json.dumps(report, sort_keys=True))


@pytest.mark.parametrize(("fault", "reason"), [
    ("missing-db", "missing:governance.dump"), ("corrupt-db", "corrupt:governance.dump"),
    ("missing-evidence", "missing:controls.json"), ("corrupt-evidence", "corrupt:controls.json"),
    ("incompatible-version", "incompatible_version"), ("restore-failed", "pg_restore_schema_conflict"),
    ("missing-revisions", "tenant_visibility_mismatch"),
])
def test_hosted_rejected_images_leave_source_intact(hosted, fault, reason, monkeypatch, capsys):
    records, storage, tool = governance._records, governance._Cluster.storage, governance._Cluster.tool
    snapshots, databases, tools = [], [], []

    def observe(db, cases):
        assert db.info.dbname == "ops_source"
        snapshot = records(db, cases)
        snapshots.append(snapshot)
        return snapshot

    def application(cluster, database):
        databases.append(database)
        return storage(cluster, database)

    def capture(cluster, name, *args, **kwargs):
        tools.append(name)
        if fault == "missing-revisions" and name == "pg_dump":
            # Complete, checksummed archive with a genuine logical omission.
            # It must restore successfully and fail before replay.
            args = (*args, "--exclude-table-data=recovery.governance_revision")
        return tool(cluster, name, *args, **kwargs)

    monkeypatch.setattr(governance, "_records", observe)
    monkeypatch.setattr(governance._Cluster, "storage", application)
    monkeypatch.setattr(governance._Cluster, "tool", capture)
    args = ["--source", "governance"]
    if fault != "missing-revisions":
        args.extend(["--fault", fault])
    assert drill.main(args) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "failed" and report["reason"] == reason
    assert len(snapshots) == 2 and snapshots[0] == snapshots[1]
    assert databases == (["ops_source", "ops_restored"] if fault == "missing-revisions" else ["ops_source"])
    assert tools.count("pg_dump") == 1
    assert tools.count("pg_restore") == int(fault in ("restore-failed", "missing-revisions"))
    assert tools[-1] == "pg_ctl"
    with capsys.disabled():
        print(f"OPS-23 {fault} rejected={reason} source unchanged", snapshots[1]["counts"])
