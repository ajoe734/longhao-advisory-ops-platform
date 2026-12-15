"""Socket-free checks of the real fixture, capture failure paths and browser assertion."""
import json
import os
import socket
import subprocess
import sys
from unittest.mock import patch

import pytest

import receipt
import run


def test_workbench_fixture_without_listener(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.chdir(receipt.ROOT)
    monkeypatch.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
    monkeypatch.syspath_prepend(str(receipt.ROOT))
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        with TestClient(run.build_fixture()) as client:
            status = client.get("/health/ready").json()
            assert (status["status"], status["provider_mode"], status["environment"],
                    status["loaded_modules"]) == ("ready", "synthetic", "test", 14)
            identities = client.get("/internal/platform/dev-identities").json()
            assert identities["tenant_id"] == receipt.TENANT
            actors = {item["key"]: item for item in identities["items"]}
            assert "service_agent" in actors["service-agent"]["roles"]
            assert "platform_admin" in actors["platform-admin"]["roles"]

            def read(path, key):
                result = client.get(path, headers={"Authorization": actors[key]["authorization"]})
                result.raise_for_status()
                return result.json()

            def counters():
                world = read("/internal/platform/world", "platform-admin")
                assert world["tenant_id"] == receipt.TENANT
                return world["relayed_events"], len(read("/internal/platform/outbox", "platform-admin")["items"])

            before = counters()
            rows = read("/api/v1/work-items", "service-agent")["items"]
            ids = {row["work_item_id"] for row in rows if row["status"] == "completed"
                   and row["title"].startswith("合成瀏覽器驗收案件 ")}
            assert len(ids) == 12 and all(key.startswith("support:") for key in ids)
            assert before == counters()


@pytest.mark.parametrize("negative,code", [(False, 0), (True, 1)])
def test_browser_count_assertion_only(negative, code):
    module = (receipt.HERE / "browser.mjs").as_uri()
    script = f'import {{ assertCompleted }} from "{module}"; assertCompleted(12, {json.dumps(negative)});'
    proc = subprocess.run(["node", "--input-type=module", "--eval", script], capture_output=True)
    assert proc.returncode == code
    if negative:
        assert b"ERR_ASSERTION" in proc.stderr and b"completed-count" in proc.stderr


def test_missing_playwright_is_nonzero_without_launch(tmp_path):
    proc = subprocess.run(["node", receipt.HERE / "browser.mjs", "--preflight"],
                          cwd=tmp_path, capture_output=True, env=run.environment())
    assert proc.returncode == 2 and b"Playwright" in proc.stderr


def test_isolated_environment(monkeypatch):
    monkeypatch.setenv("LONGHAO_ENV", "production")
    monkeypatch.setenv("LONGHAO_TEST_DATABASE_URL", "unused")
    monkeypatch.setenv("NODE_OPTIONS", "unused")
    env = run.environment()
    assert env["LONGHAO_ENV"] == "test" and env["LONGHAO_SYNTHETIC_PROVIDERS"] == "true"
    assert "LONGHAO_TEST_DATABASE_URL" not in env and "NODE_OPTIONS" not in env


def test_missing_node_is_blocked(tmp_path, monkeypatch):
    monkeypatch.setattr(run.shutil, "which", lambda _: None)
    rows = receipt.ledger(receipt.sources())
    context = dict(product_sha="a" * 40, tool_sha="b" * 40, run_id="fixture", tenant_id=receipt.TENANT,
                   negative=False, channel="chrome")
    output = tmp_path / "blocked"
    assert run.collect(output, context, rows, ["S00.1"]) == 2
    recorded = json.loads((output / "receipt.json").read_bytes())
    assert recorded["exit_code"] == 2 and recorded["result"] == "BLOCKED"
    assert recorded["problem"] == "Node and npm required"
    assert recorded["totals"]["PASS"] == 0
    assert all(not case["executed"] for case in recorded["cases"])
    with pytest.raises(FileExistsError):
        run.collect(output, context, rows, ["S00.1"])


def test_unmapped_cli_roundtrip(tmp_path):
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    output = tmp_path / "unmapped"
    options = [output, "--product-sha", head, "--tool-sha", head, "--run-id", "cli-test",
               "--case", "UC-01-A", "--case", "E2E-01"]

    def invoke(script, *args):
        return subprocess.run([sys.executable, receipt.HERE / script, *args],
                              cwd=tmp_path, capture_output=True, text=True)

    run_result = invoke("run.py", *options)
    assert run_result.returncode == 2 and "BLOCKED" in run_result.stdout, run_result.stderr
    raw = (output / "receipt.json").read_bytes()
    result = json.loads(raw)
    assert result["commands"] == {} and result["totals"]["PASS"] == 0
    assert result["totals"]["BLOCKED"] == len(result["selected"]) > 2
    verify_result = invoke("receipt.py", *options, "--receipt-sha256", receipt.digest(raw))
    assert verify_result.returncode == 2 and "BLOCKED" in verify_result.stdout
    assert "digest mismatch" in invoke("receipt.py", *options, "--receipt-sha256", "0" * 64).stderr


@pytest.mark.parametrize("product,tool", [("short", "a" * 40), ("a" * 40, "0" * 40)])
def test_binding_requires_full_expected_sha(product, tool):
    with pytest.raises(ValueError, match="SHA|checkout"):
        receipt.binding(product, tool, "fixture", "chrome", False)
