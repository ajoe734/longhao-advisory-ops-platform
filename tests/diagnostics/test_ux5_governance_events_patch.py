"""UX5-OPS-DEV-21. Verify the steward patch without importing the worker's API."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

from jsonschema import Draft202012Validator


ROOT = Path(__file__).resolve().parents[2]
BASE = "06d0491776937cead65fe0070522f4f9b6025ac1"
PATCH = ROOT / "project/ux-v5-evidence/UX5-OPS/governance-events.patch"
RECOVERY = "tests/modules/recovery"
NATIVE = f"{RECOVERY}/test_ux5_trusted_governance.py"
COMPOSITION = f"{RECOVERY}/test_ux5_governance_composition.py"
EVENTS = {
    "operations.security_incident_changed": ("security_incident", {"action"}),
    "operations.privacy_request_changed": ("privacy_request", {"action", "status"}),
    "operations.vendor_governance_changed": ("vendor_engagement", {"action", "status"}),
}


def snapshot(repo):
    """Include newly created files, unrelated contracts and file modes in the round trip."""
    return {
        path.relative_to(repo).as_posix(): (path.stat().st_mode, hashlib.sha256(path.read_bytes()).hexdigest())
        for path in repo.rglob("*") if path.is_file()
    }


def check_events(repo, original):
    rows = json.loads((repo / "events/registry.json").read_text())
    assert [row for row in rows if row["event_type"] not in EVENTS] == original
    assert len(rows) == len(original) + len(EVENTS)
    for name, (aggregate, fields) in EVENTS.items():
        row, = [item for item in rows if item["event_type"] == name]
        assert row["producer"] == "M14" and row["schema_version"] == "1.0.0"
        assert row["classification"] == "internal" and row["consumers"] == []
        assert row["aggregate_type"] == aggregate
        assert row["schema"] == f"schemas/{name}.v1.schema.json"
        assert row["example"] == f"examples/{name}.v1.json"
        schema = json.loads((repo / "events" / row["schema"]).read_text())
        example = json.loads((repo / "events" / row["example"]).read_text())
        validator = Draft202012Validator(schema)
        validator.validate(example)
        for key in ("event_type", "producer", "schema_version", "aggregate_type", "classification"):
            assert example[key] == row[key]
            assert not validator.is_valid({**example, key: "wrong"})
        payload = example["payload"]
        assert set(payload) == set(schema["properties"]["payload"]["properties"]) == fields
        assert not validator.is_valid({**example, "payload": {**payload, "evidence": "synthetic"}})
        for field in fields:
            missing = payload.copy()
            del missing[field]
            assert not validator.is_valid({**example, "payload": missing})
            assert not validator.is_valid({**example, "payload": {**payload, field: "unsupported"}})


def test_governance_events_patch(tmp_path):
    assert f"Base-commit: {BASE}" in PATCH.read_text().splitlines()[:3]
    archive = tmp_path / "base.tar"
    subprocess.run(["git", "archive", "--output", archive, BASE], cwd=ROOT, check=True)
    repo = tmp_path / "isolated"
    with tarfile.open(archive) as tree:
        tree.extractall(repo, filter="data")

    # Keep bootstrap, pytest imports and git apply inside the extracted tree, even
    # when the parent test suite has already imported an editable API package.
    env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "LONGHAO_"))}
    env.update(GIT_CEILING_DIRECTORIES=str(tmp_path), PYTHONPATH=os.pathsep.join((".", "apps/api/src")),
               PYTHONDONTWRITEBYTECODE="1", LONGHAO_DECISION_SQLITE_PATH=":memory:")

    def run(*args):
        # Match the archive's data filter when git apply recreates files on a group-writable VM.
        subprocess.run(args, cwd=repo, env=env, check=True, umask=0o022)

    apply = ("git", "apply", "--whitespace=error")
    pytest = (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short")
    before = snapshot(repo)
    original = json.loads((repo / "events/registry.json").read_text())
    # Only the pinned, unpatched DEV-20 case expects three HTTP 500s from this registry.
    run(*pytest, f"{NATIVE}::test_official_rollback")
    run(*apply, "--check", PATCH)
    run(*apply, PATCH)
    patched = snapshot(repo)
    changed = {path for path in before.keys() | patched.keys() if before.get(path) != patched.get(path)}
    assert changed == {
        "api/build_contracts.py", "events/registry.json", NATIVE, COMPOSITION,
        *(f"events/schemas/{name}.v1.schema.json" for name in EVENTS),
        *(f"events/examples/{name}.v1.json" for name in EVENTS),
        *(f"{RECOVERY}/test_ux5_{name}.py" for name in (
            "privacy_requests", "privacy_http", "security_incident", "security_incident_http",
            "vendor_governance", "vendor_http",
        )),
        *(f"{RECOVERY}/ux5-{name}-workbench.test.mjs" for name in ("privacy", "vendor")),
    }
    for _ in range(2):
        run(sys.executable, "api/build_contracts.py")
        assert snapshot(repo) == patched
    check_events(repo, original)
    run(sys.executable, "scripts/validate_contracts.py")
    # Real TestClient, authority checks, CommandBus, store and generated catalog.
    run(*pytest, f"{NATIVE}::test_lost_store_cannot_recreate_original",
        f"{NATIVE}::test_missing_events_roll_back",
        f"{COMPOSITION}::test_rebuild_preserves_receipts_but_not_revoked_authority",
        f"{COMPOSITION}::test_two_apps_race_for_version_zero",
        f"{COMPOSITION}::test_missing_governance_events_roll_back",
        f"{RECOVERY}/test_ux5_security_incident_http.py::test_absent_contract_rolls_back_state_history_audit_outbox_and_key",
        f"{RECOVERY}/test_ux5_privacy_http.py::test_unregistered_event_contract_is_rejected_and_rolled_back",
        f"{RECOVERY}/test_ux5_vendor_http.py::test_unregistered_event_rolls_back_and_does_not_consume_key",
        f"{RECOVERY}/test_ux5_privacy_requests.py::test_missing_event_contract_aborts_state_audit_outbox_and_receipt",
        f"{RECOVERY}/test_ux5_vendor_governance.py::test_event_failure_leaves_no_business_write_or_receipt",
        f"{RECOVERY}/test_ux5_security_incident.py::test_event_contract_rollback_and_retry_same_key")
    run(*apply, "--reverse", "--check", PATCH)
    run(*apply, "--reverse", PATCH)
    assert snapshot(repo) == before
