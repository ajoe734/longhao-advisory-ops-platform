"""UC-21-G. Restore People governance without reissuing authority."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from unittest.mock import Mock

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.legendflow_delivery.ports import FakeChannelSendPort
from modules.people.repository import SQLitePeopleRepository
from modules.report_signature.ports import FakeSignatureProvider
from scripts import recovery_drill as drill


def test_people_cli_restores_governance_and_revoked_authority(tmp_path):
    sentinel = tmp_path / "untouched.sqlite3"
    sentinel.write_bytes(b"synthetic sentinel")
    env = dict(os.environ, TMPDIR=str(tmp_path), LONGHAO_M10_STATE_PATH=str(sentinel),
               LONGHAO_SYNTHETIC_PEOPLE_DB=str(sentinel), LONGHAO_DECISION_SQLITE_PATH=str(sentinel))
    result = subprocess.run(
        [sys.executable, drill.__file__, "--source", "people"], cwd=tmp_path, env=env,
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["status"] == "passed" and report["source"] == "people"
    assert set(report["backup"]["sha256"]) == {"people.sqlite3", "governance.json"}
    before = report["before"]
    assert before == report["restored"]
    assert before["counts"] == {
        "staff_work_projection": 1, "people_command": 11, "changes": 5, "revisions": 1,
        "work": 1, "history": 5, "work_history": 1, "authority": 1,
    }
    assert before["counts"].keys() == before["sha256"].keys()
    assert all(len(bytes.fromhex(value)) == 32 for value in before["sha256"].values())
    assert report["before_revoke"] == {
        "employment": "active", "enabled": True, "roles": ["analyst", "analyst_signer"],
        "can_recover_signature": True, "signing_denial": None, "visible_work": 1,
    }
    assert before["authority"] == {
        "employment": "active", "enabled": True, "roles": ["analyst"], "can_recover_signature": False,
        "signing_denial": "PEOPLE_ROLE_OUT_OF_SCOPE", "visible_work": 0,
    }
    assert report["restore_and_verify_ms"] > 0 and report["backup_ms"] > 0
    assert list(tmp_path.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b"synthetic sentinel"


def test_sqlite_backup_is_opened_once_after_source_closes_without_commands_or_sends(monkeypatch):
    opened, backups, commands = [], [], []
    connect = sqlite3.connect
    command = SQLitePeopleRepository.command
    actors = {"request_change": "hr-operator", "decide_change": "hr-supervisor", "change_work": "research-supervisor"}

    class ObservedConnection(sqlite3.Connection):
        def backup(self, image, **kwargs):
            backups.append((self, image, Path(image.execute("PRAGMA database_list").fetchone()[2])))
            return super().backup(image, **kwargs)

    def observe(path):
        if not opened:
            assert not path.exists()
        else:
            live, image, archive = backups[0]
            for connection in (live, image):
                with pytest.raises(sqlite3.ProgrammingError):
                    connection.execute("SELECT 1")
            assert not opened[0].path.parent.exists()
            assert len({opened[0].path.parent, archive.parent, path.parent}) == 3
            assert path.read_bytes() == archive.read_bytes()
            with closing(connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                assert db.execute("SELECT count(*) FROM people_command").fetchone() == (11,)
        repo = SQLitePeopleRepository(path)
        opened.append(repo)
        return repo

    def observe_command(self, tenant, actor, operation, *args):
        assert actor == str(PERSONAS_BY_KEY[actors[operation]].id)
        commands.append((self.path, operation))
        return command(self, tenant, actor, operation, *args)

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: connect(*a, factory=ObservedConnection, **kw))
    monkeypatch.setattr(drill, "SQLitePeopleRepository", observe)
    monkeypatch.setattr(SQLitePeopleRepository, "command", observe_command)
    blocked = []
    for owner, method in ((FakeSignatureProvider, "create_session"), (FakeChannelSendPort, "send"),
                          (socket.socket, "connect"), (socket, "getaddrinfo")):
        probe = Mock(side_effect=AssertionError(method))
        monkeypatch.setattr(owner, method, probe)
        blocked.append(probe)

    report = drill.run_drill(source="people")
    assert len(backups) == 1 and len(opened) == 2 and opened[0] is not opened[1]
    assert not opened[1].path.parent.exists() and not backups[0][2].parent.exists()
    assert Counter(op for path, op in commands if path == opened[0].path) == {
        "request_change": 5, "decide_change": 5, "change_work": 1,
    }
    assert sum(path == opened[1].path for path, _ in commands) == report["commands_added"] == 0
    assert [probe.call_count for probe in blocked] == [0, 0, 0, 0]


@pytest.mark.parametrize(("fault", "reason"), [
    ("missing-db", "missing:people.sqlite3"), ("corrupt-db", "corrupt:people.sqlite3"),
    ("missing-evidence", "missing:governance.json"), ("corrupt-evidence", "corrupt:governance.json"),
    ("incompatible-version", "incompatible_version"),
])
def test_bad_backup_never_initializes_destination(fault, reason, monkeypatch, capsys):
    opened = Mock(wraps=SQLitePeopleRepository)
    monkeypatch.setattr(drill, "SQLitePeopleRepository", opened)
    assert drill.main(["--fault", fault, "--source", "people"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "failed" and report["reason"] == reason and report["source"] == "people"
    assert opened.call_count == 1 and not opened.call_args.args[0].parent.exists()


@pytest.mark.parametrize("options", [
    ["--source"], ["--source", "private-path"], ["--source", "people", "--database", "private-path"],
    ["--source", "people", "--source", "m10"], ["--source", "people", "--fault", "private-path"],
])
def test_invalid_cli_source_or_path_is_not_echoed(options, capsys):
    assert drill.main(options) == 2
    captured = capsys.readouterr()
    assert not captured.out and "private-path" not in captured.err


def test_explicit_m10_still_runs_original_replay(capsys):
    assert drill.main(["--source", "m10"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["source"] == "m10" and report["duplicate_inbox"] == 4
    assert report["before"] == report["restored"] == report["after_replay"]


def test_evidence_changed_during_backup_is_rejected_before_initialization(monkeypatch, capsys):
    opened = Mock(wraps=SQLitePeopleRepository)
    copyfile = drill.shutil.copyfile

    def damage_first_copy(source, target):
        copyfile(source, target)
        if target.name == drill.PEOPLE_EVIDENCE and source.parent.name.startswith("ux5-source-"):
            target.write_text("{}")

    monkeypatch.setattr(drill, "SQLitePeopleRepository", opened)
    monkeypatch.setattr(drill.shutil, "copyfile", damage_first_copy)
    assert drill.main(["--source", "people"]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "corrupt:governance.json"
    assert opened.call_count == 1


@pytest.fixture
def archive(tmp_path):
    source, backup, target = (tmp_path / name for name in ("source", "backup", "target"))
    for folder in (source, backup, target):
        folder.mkdir()
    drill._seed_people(source)
    trusted = drill._backup(source, backup, dataset="people")
    return backup, target, trusted


@pytest.mark.parametrize(("damage", "reason"), [
    ("missing", "missing_or_invalid_manifest"), ("unreadable", "missing_or_invalid_manifest"),
    ("rewritten", "manifest_mismatch"), ("boolean", "incompatible_version"),
])
def test_manifest_must_match_the_current_run(archive, damage, reason, monkeypatch):
    backup, target, trusted = archive
    path = backup / "manifest.json"
    manifest = json.loads(path.read_text())
    if damage == "missing":
        path.unlink()
    elif damage == "unreadable":
        path.write_text("{")
    elif damage == "boolean":
        path.write_text(json.dumps({**manifest, "format_version": True}))
    else:
        evidence = backup / drill.PEOPLE_EVIDENCE
        evidence.write_bytes(b"replacement")
        manifest["sha256"][evidence.name] = sha256(evidence.read_bytes()).hexdigest()
        path.write_text(json.dumps(manifest))
    monkeypatch.setattr(drill, "SQLitePeopleRepository", lambda path: pytest.fail("opened destination"))
    with pytest.raises(drill.DrillError, match=reason):
        drill._restore(backup, target, trusted, dataset="people")
    assert not list(target.iterdir())


@pytest.mark.parametrize(("damage", "reason"), [
    ("DROP TABLE people_command", "incompatible_people_schema"),
    ("ALTER TABLE people_command RENAME COLUMN digest TO incompatible_digest", "incompatible_people_schema"),
    ("DROP TRIGGER people_command_no_update", "incompatible_people_schema"),
    ("DELETE FROM staff_work_projection", "people_records_mismatch"),
    ("UPDATE staff_work_projection SET payload = replace(payload, 'Synthetic revoke', 'changed')",
     "people_records_mismatch"),
])
def test_incompatible_image_even_if_damaged_before_hashing(damage, reason, monkeypatch):
    connect = sqlite3.connect
    opened = Mock(wraps=SQLitePeopleRepository)

    class DamagedBackup(sqlite3.Connection):
        def backup(self, image, **kwargs):
            super().backup(image, **kwargs)
            # Fault only the disposable SQLite image, before it has a file hash.
            with image:
                image.execute(damage)
            assert image.execute("PRAGMA integrity_check").fetchall() == [("ok",)]

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: connect(*a, factory=DamagedBackup, **kw))
    monkeypatch.setattr(drill, "SQLitePeopleRepository", opened)
    with pytest.raises(drill.DrillError, match=reason):
        drill.run_drill(source="people")
    assert opened.call_count == 1


def test_restored_history_is_verified_against_live_policy_and_immutable_receipts(archive):
    backup, target, trusted = archive
    service, asset = drill._restore(backup, target, trusted, dataset="people")
    signer = PERSONAS_BY_KEY["analyst-signer"].principal()
    assert service.access_principal(signer).roles == {"analyst"}
    with closing(sqlite3.connect(service.repository.path)) as db:
        with pytest.raises(sqlite3.IntegrityError, match="immutable people command evidence"):
            db.execute("DELETE FROM people_command")
        tenant, payload = db.execute("SELECT tenant, payload FROM staff_work_projection").fetchone()
        document = json.loads(payload)
        revoke, = [item for item in document["changes"].values() if item["kind"] == "revoke"]
        assert revoke["state"] == "approved" and revoke["staff_id"] == str(signer.actor_id)
        revoke["reason"] = "simulated divergence"
        with db:
            db.execute("UPDATE staff_work_projection SET payload = ? WHERE tenant = ?", (json.dumps(document), tenant))
        with pytest.raises(drill.DrillError, match="people_history_mismatch"):
            drill._measure_people(service, asset)
        revoke["state"] = "returned"
        with db:
            db.execute("UPDATE staff_work_projection SET payload = ? WHERE tenant = ?", (json.dumps(document), tenant))
        with pytest.raises(drill.DrillError, match="people_revocation_lost"):
            drill._measure_people(service, asset)
