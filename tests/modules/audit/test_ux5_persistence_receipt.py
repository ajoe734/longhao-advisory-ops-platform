"""Exercise the real plugin in a separate repository containing only synthetic tests."""
import json
import os
from pathlib import Path
import shutil
import site
import subprocess
import sys

import pytest

SUITE = "tests/modules/audit"
RESTART = f"{SUITE}/test_ux5_persistence_recovery.py::test_postgres_restart_and_transactions"
RLS = f"{SUITE}/test_ux5_population_schema.py::test_hosted_forced_rls"
PREFIX = "AUDIT_PG_RECEIPT "
PASS = {"setup": "passed", "call": "passed", "teardown": "passed"}


@pytest.fixture
def observe(tmp_path):
    suite = tmp_path / SUITE
    suite.mkdir(parents=True)
    for name in ("conftest.py", "persistence_receipt.py"):
        source = Path(__file__).with_name(name)
        shutil.copy(source, suite)
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (suite / "test_ux5_population_schema.py").write_text("def test_hosted_forced_rls(): pass\n")
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    env["PYTHONUSERBASE"] = site.getuserbase()

    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Synthetic", "-c", "user.email=test@example.invalid", *args],
            cwd=tmp_path, env=env, text=True,
        ).strip()

    git("init", "-q", "-b", "base")
    git("commit", "--allow-empty", "-qm", "base")
    git("checkout", "-qb", "candidate")
    git("commit", "--allow-empty", "-qm", "candidate")
    candidate = git("rev-parse", "HEAD")
    git("checkout", "-q", "base")
    git("merge", "--no-ff", "-qm", "test merge", "candidate")
    checkout = git("rev-parse", "HEAD")

    def run(source, *, args=(SUITE + "/",), hosted=True, code=1, rls=PASS, **overrides):
        (suite / "test_ux5_persistence_recovery.py").write_text("import pytest\n" + source + "\n")
        ci = dict(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="pull_request", GITHUB_SHA=checkout,
                  GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="2") if hosted else {}
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args],
            cwd=tmp_path, env=env | ci | overrides, text=True, capture_output=True, timeout=30,
        )
        assert result.returncode == code, result.stdout + result.stderr
        lines = [line for line in result.stdout.splitlines() if line.startswith(PREFIX)]
        assert len(lines) == 1, result.stdout
        assert "private-marker" not in lines[0]
        receipt = json.loads(lines[0][len(PREFIX):])
        assert receipt["checkout"] == checkout
        assert receipt["cases"][RLS] == rls
        return receipt

    return run, candidate, checkout


GOOD = "def test_postgres_restart_and_transactions(): pass"


def test_success(observe):
    run, candidate, checkout = observe
    assert run(GOOD, code=0, UNRELATED="private-marker") == {
        "scope": "audit_directory", "hosted": True, "checkout": checkout,
        "github_sha": checkout, "candidate_sha": candidate, "run_id": "123", "attempt": "2",
        "cases": {RESTART: PASS, RLS: PASS}, "result": "passed",
    }


@pytest.mark.parametrize("source", [
    "",
    "def test_postgres_restart_and_transactions_extra(): pass",
    "@pytest.mark.parametrize('x', [1])\ndef test_postgres_restart_and_transactions(x): pass",
    "class TestOther:\n    def test_postgres_restart_and_transactions(self): pass",
])
def test_missing_exact_node(observe, source):
    run, _, _ = observe
    receipt = run(source)
    assert receipt["result"] == "failed"
    assert receipt["cases"][RESTART] == dict.fromkeys(PASS)


@pytest.mark.parametrize(("source", "phases"), [
    ('@pytest.mark.skip(reason="private-marker")\n' + GOOD,
     {"setup": "skipped", "call": None, "teardown": "passed"}),
    (GOOD.replace("pass", 'pytest.skip("private-marker")'), PASS | {"call": "skipped"}),
    (GOOD.replace("pass", "assert False"), PASS | {"call": "failed"}),
    ("@pytest.fixture(autouse=True)\ndef broken(): assert False\n" + GOOD,
     {"setup": "failed", "call": None, "teardown": "passed"}),
    ("@pytest.fixture(autouse=True)\ndef broken():\n    yield\n    assert False\n" + GOOD,
     PASS | {"teardown": "failed"}),
])
def test_each_phase_required(observe, source, phases):
    run, _, _ = observe
    receipt = run(source)
    assert receipt["result"] == "failed"
    assert receipt["cases"][RESTART] == phases


@pytest.mark.parametrize("metadata", [
    {"GITHUB_SHA": "a" * 40}, {"GITHUB_RUN_ID": ""}, {"GITHUB_RUN_ATTEMPT": "private-marker"},
])
def test_invalid_binding(observe, metadata):
    run, _, _ = observe
    assert run(GOOD, **metadata)["result"] == "failed"


@pytest.mark.parametrize("args", [(RLS,), (SUITE, "-k", "forced_rls")])
def test_local_selection(observe, args):
    run, _, _ = observe
    receipt = run(GOOD, args=args, hosted=False, code=0)
    assert receipt["scope"] == "targeted"
    assert receipt["result"] == "observed"
    assert receipt["cases"][RESTART] == dict.fromkeys(PASS)


def test_missing_rls(observe, tmp_path):
    run, _, _ = observe
    (tmp_path / SUITE / "test_ux5_population_schema.py").unlink()
    receipt = run(GOOD, rls=dict.fromkeys(PASS))
    assert receipt["result"] == "failed"
    assert receipt["cases"][RESTART] == PASS


def test_filtered_directory_cannot_attest(observe):
    run, _, _ = observe
    receipt = run(GOOD, args=(SUITE, "-k", "forced_rls"))
    assert receipt["scope"] == "targeted"
    assert receipt["result"] == "failed"


def test_local_skip_is_observation(observe):
    run, _, _ = observe
    receipt = run(GOOD.replace("pass", "pytest.skip()"), hosted=False, code=0)
    assert receipt["scope"] == "audit_directory"
    assert receipt["result"] == "observed"
    assert receipt["cases"][RESTART] == PASS | {"call": "skipped"}
