"""UC-21-G. Restore People governance without reissuing authority."""
import json
import os
import subprocess
import sys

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
    assert report["before_revoke"]["signing_denial"] is None
    assert report["before_revoke"]["can_recover_signature"] is True
    assert before["authority"] == {
        "employment": "active", "enabled": True, "roles": ["analyst"], "can_recover_signature": False,
        "signing_denial": "PEOPLE_ROLE_OUT_OF_SCOPE", "visible_work": 0,
    }
    assert report["restore_and_verify_ms"] > 0 and report["backup_ms"] > 0
    assert list(tmp_path.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b"synthetic sentinel"
