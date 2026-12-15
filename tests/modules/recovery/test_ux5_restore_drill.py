"""UC-21-G. Exercise real M10 transactions, SQLite backups and replay without a server."""
from dataclasses import replace
from hashlib import sha256
import json
import os
import socket
import subprocess
import sys

import pytest

from modules.crm.domain import ConflictError, ForbiddenError, NotFoundError, canonical_hash, new_id
from modules.crm.repository import SqliteRepository
from scripts import recovery_drill as drill
from workers.tasks.crm.consumer import M10EventConsumer


def test_cli_restores_counts_evidence_totals_and_receipts(tmp_path):
    # Even with a configured runtime, this CLI must never bootstrap its stores.
    sentinel = tmp_path / "untouched.sqlite3"
    sentinel.write_bytes(b"synthetic sentinel")
    env = dict(os.environ, TMPDIR=str(tmp_path), LONGHAO_M10_STATE_PATH=str(sentinel),
               LONGHAO_SYNTHETIC_PEOPLE_DB=str(sentinel), LONGHAO_DECISION_SQLITE_PATH=str(sentinel))
    result = subprocess.run(
        [sys.executable, drill.__file__], cwd=tmp_path, env=env, capture_output=True, text=True, check=True,
    )
    report = json.loads(result.stdout)
    assert report["status"] == "passed"
    before = report["before"]
    assert before == report["restored"] == report["after_replay"]
    assert before["counts"] == {
        "opportunities": 2, "source_rules": 1, "source_decisions": 3, "source_signal_receipts": 3,
        "source_generations": 1, "source_assignments": 2, "activities": 1, "work_items": 1,
        "work_item_by_dedupe": 1, "audit_events": 7, "outbox": 4, "inbox": 4, "idempotency": 3,
    }
    assert before["sha256"].keys() == before["counts"].keys()
    assert all(len(bytes.fromhex(value)) == 32 for value in before["sha256"].values())
    assert before["asset_sha256"] == sha256(b"Synthetic request for an advisory plan.").hexdigest()
    assert before["assigned_offer_twd"] == "48000.00"  # two S07 assignments, one excluded signal
    assert before["fake_publish_calls"] == before["published"] == report["duplicate_inbox"] == 4
    assert report["rejections"] == {
        "wrong_owner": 403, "wrong_tenant": 404, "revoked_role": 403, "changed_body": 409, "stale_version": 412,
    }
    assert report["elapsed_ms"] >= report["restore_and_verify_ms"] > 0
    assert list(tmp_path.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b"synthetic sentinel"


def test_only_fresh_repository_opens_a_verified_copy(monkeypatch):
    opened = []

    def observe(path):
        if opened:
            assert not opened[0].path.parent.exists()
            assert path.parent != opened[0].path.parent
            assert path.read_bytes().startswith(b"SQLite format 3")
        else:
            assert not path.exists()
        repo = SqliteRepository(path)
        opened.append(repo)
        return repo

    def offline(*args, **kwargs):
        pytest.fail("the drill must not connect or resolve network names")

    monkeypatch.setattr(socket.socket, "connect", offline)
    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setattr(drill, "SqliteRepository", observe)
    drill.run_drill()
    assert len(opened) == 2
    assert not opened[1].path.parent.exists()


@pytest.mark.parametrize("flag", ["--database", "--secrets", "--fault"])
def test_rejects_paths_without_echoing_them(flag, capsys):
    assert drill.main([flag, "synthetic-private-path"]) == 2
    captured = capsys.readouterr()
    assert not captured.out and "synthetic-private-path" not in captured.err


@pytest.mark.parametrize(("fault", "reason"), [
    ("missing-db", "missing:crm.sqlite3"), ("corrupt-db", "corrupt:crm.sqlite3"),
    ("missing-evidence", "missing:activity.json"), ("corrupt-evidence", "corrupt:activity.json"),
    ("incompatible-version", "incompatible_version"),
])
def test_rejects_bad_backup_before_repository_can_initialize_it(fault, reason, monkeypatch, capsys):
    opened = []

    def observe(path):
        opened.append(path)
        return SqliteRepository(path)

    monkeypatch.setattr(drill, "SqliteRepository", observe)
    assert drill.main(["--fault", fault]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "failed" and report["reason"] == reason
    assert len(opened) == 1 and not opened[0].exists()


@pytest.fixture
def archive(tmp_path):
    source = tmp_path / "source"
    backup = tmp_path / "backup"
    target = tmp_path / "restored"
    for folder in (source, backup, target):
        folder.mkdir()
    bus = drill.DrillBus()
    baseline, _, offer = drill._seed(source, bus)
    trusted = drill._backup(source, backup)
    return backup, target, trusted, bus, baseline, offer.data["opportunity"]["id"]


def test_rewritten_inventory_cannot_authorize_changed_bytes(archive):
    backup, target, trusted, *_ = archive
    manifest = backup / "manifest.json"
    modified = json.loads(manifest.read_text())
    (backup / drill.DATABASE).write_bytes(b"unexpected bytes")
    modified["sha256"][drill.DATABASE] = sha256(b"unexpected bytes").hexdigest()
    manifest.write_text(json.dumps(modified))
    with pytest.raises(drill.DrillError, match="manifest_mismatch"):
        drill._restore(backup, target, trusted)
    assert not list(target.iterdir())


@pytest.mark.parametrize("version", [True, 1.0, "1", None])
def test_manifest_version_must_be_a_supported_json_integer(archive, version):
    backup, target, trusted, *_ = archive
    (backup / "manifest.json").write_text(json.dumps({**trusted, "format_version": version}))
    with pytest.raises(drill.DrillError, match="incompatible_version"):
        drill._restore(backup, target, trusted)
    assert not list(target.iterdir())


def test_restored_evidence_and_original_owner_are_required(archive):
    backup, target, trusted, bus, baseline, opportunity_id = archive
    service, asset = drill._restore(backup, target, trusted)
    state = service.repository.snapshot()
    assert drill._measure(state, asset, bus) == baseline
    assert service.evidence.exists(drill._actor("sales").tenant_id, asset.asset_id)
    with pytest.raises(drill.DrillError, match="evidence_mismatch"):
        drill._measure(state, replace(asset, customer_id=new_id()), bus)
    owner = drill._actor("sales")
    case = service.get_source_case(owner, opportunity_id, correlation_id=new_id())
    assert case.etag == '"3"' and case.data["opportunity"]["state"] == "proposal"
    assert case.data["activities"][0]["evidence_asset_id"] == asset.asset_id
    for actor, error in (
        (drill._actor("sales-2"), ForbiddenError),
        (replace(owner, tenant_id=new_id()), NotFoundError),
        (replace(owner, roles=frozenset()), ForbiddenError),
    ):
        with pytest.raises(error):
            service.get_source_case(actor, opportunity_id, correlation_id=new_id())


def test_same_event_with_changed_payload_fails_and_no_republish_is_allowed(archive):
    backup, target, trusted, bus, baseline, _ = archive
    service, asset = drill._restore(backup, target, trusted)
    repo = service.repository
    original = next(row.envelope() for row in repo.snapshot().outbox.values()
                    if row.event_type == "crm.opportunity_changed")
    changed = {**original["payload"], "customer_id": new_id()}
    with pytest.raises(ConflictError) as error:
        M10EventConsumer(repo, service).consume(
            {**original, "payload": changed, "payload_sha256": canonical_hash(changed)}
        )
    assert error.value.code == "inbox_payload_mismatch"
    assert drill._measure(repo.snapshot(), asset, bus) == baseline
    with pytest.raises(drill.DrillError, match="publish_during_recovery"):
        bus.publish(original)
    assert bus.calls == 5 and len(bus.envelopes) == 4
