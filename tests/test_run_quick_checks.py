"""Exercise the CLI against real commits and pytest processes, offline."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/run_quick_checks.py"
PASS = "def test_ok(): pass\n"
TOOL = "tools/development-orchestrator/bin/check.py"
LEDGER = "tests/modules/ux5_ledger/test_entry.py"
REFUND = "tests/modules/refund/test_entry.py"


def write(path, content=PASS):
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content, encoding="utf-8")


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def commit():
    git("add", "-A")
    git("commit", "-qm", "fixture")
    return git("rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(key, raising=False)
    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "commit.gpgsign", "false")
    write(LEDGER)
    write(REFUND)
    write("tests/modules/finance_control/test_entry.py")
    # Stub only the external checks. Each process reports its own invocation.
    for check in ("validate_docs", "validate_contracts"):
        write(f"scripts/{check}.py", f"print('ran {check}')\n")
    write("bin/npm", '''#!/bin/sh
echo "npm $*"
test "$*" = "run typecheck --prefix apps/admin" || exit 2
exit "${TYPE_EXIT:-0}"
''')
    Path("bin/npm").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}/bin:{os.environ['PATH']}")
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    return commit()


def run(base, candidate="HEAD", expected=0):
    result = subprocess.run(
        [sys.executable, SCRIPT, "--base", base, "--candidate", candidate],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90,
    )
    assert result.returncode == expected, result.stdout
    return result.stdout


@pytest.mark.parametrize("root", ["apps/api/src/modules", "workers/tasks", "apps/admin/src/features"])
def test_same_name_is_insufficient(repo, root):
    write(f"{root}/finance_control/entry.py")
    commit()
    output = run(repo)
    for name in ("finance_control", "ux5_ledger", "refund"):
        assert f"{name} exit=0 tests=1 passed=1" in output
