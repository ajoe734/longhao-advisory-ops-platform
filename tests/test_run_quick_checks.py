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
    # Use the hosted scheduling mode so tiny fixtures never wait behind full local runs.
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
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


def test_tool_only_still_checks_candidate_and_excludes_base_side(repo):
    write("shared.py")
    advanced = commit()
    git("checkout", "-q", "--detach", repo)
    write(TOOL)
    head = commit()
    output = run(advanced, head)
    assert f"merge-base={repo} candidate={head} changed=1" in output
    assert "tooling only selected=none skipped_groups=3" in output
    assert "ran validate_docs" in output and "ran validate_contracts" in output
    assert "npm run typecheck --prefix apps/admin" in output
    assert "start " not in output


def test_mixed_changes_across_commits_and_skip_counts(repo):
    write(LEDGER, PASS + """
import pytest
@pytest.mark.skip
def test_skip(): pass
@pytest.mark.xfail
def test_expected(): assert False
""")
    commit()
    write(TOOL)
    commit()
    output = run(repo)
    assert "selected=ux5_ledger skipped_groups=2" in output
    assert "ux5_ledger exit=0 tests=3 passed=1 xfailed=1 skipped=1 failed=0" in output


def test_both_rename_endpoints_even_with_newline(repo):
    write("tests/modules/refund/test_keep.py", PASS + "# keep\n")
    base = commit()
    Path(REFUND).rename("tests/modules/ux5_ledger/test_空 格\nmove.py")
    commit()
    assert "selected=refund,ux5_ledger skipped_groups=1" in run(base)


def test_deleted_test_and_new_test(repo):
    write("tests/modules/refund/test_keep.py")
    base = commit()
    Path(REFUND).unlink()
    write("tests/modules/ux5_ledger/test_added.py", PASS + "# new\n")
    commit()
    assert "selected=refund,ux5_ledger skipped_groups=1" in run(base)


@pytest.mark.parametrize("path", [
    "tests/conftest.py", "tests/modules/refund/conftest.py", "pytest.ini",
    "apps/api/src/shared.py", "unknown/file", "apps/admin/src/features/finance/page.ts",
])
def test_uncertain_impact_overrides_narrow_selection(repo, path):
    write(LEDGER, PASS + "# modified\n")
    write(path, "")
    commit()
    assert "selected=finance_control,refund,ux5_ledger skipped_groups=0" in run(repo)


def test_cross_suite_import(repo):
    write(REFUND, "from tests.modules.ux5_ledger.test_entry import test_ok\n")
    base = commit()
    write(LEDGER, PASS + "# edit\n")
    commit()
    assert "all (shared tests" in run(base)


def test_invalid_or_empty_comparison_never_passes(repo):
    assert "empty or incomplete" in run(repo, expected=1)
    assert "quick checks failed" in run("missing", expected=1)
    assert "quick checks failed" in run(repo, "bad-ref", expected=1)
    write(TOOL)
    commit()
    assert "candidate checkout" in run(repo, repo, expected=1)
    write(TOOL, "# dirty\n")
    assert "tracked files differ" in run(repo, expected=1)


def test_unrelated_histories(repo):
    git("checkout", "-q", "--orphan", "unrelated")
    write(TOOL)
    commit()
    assert "merge-base" in run(repo, expected=1)


def test_no_suites(repo):
    git("rm", "-qr", "tests/modules")
    write("tests/modules/.keep", "")
    commit()
    assert "no module suites" in run(repo, expected=1)


def test_failures_are_aggregated_and_other_groups_finish(repo, monkeypatch):
    write("scripts/validate_docs.py", "raise SystemExit(3)\n")
    write("scripts/validate_contracts.py", "raise SystemExit(4)\n")
    monkeypatch.setenv("TYPE_EXIT", "5")
    write(REFUND, "def test_fail(): assert False  \n")
    write(LEDGER, "import os\ndef test_crash(): os._exit(0)\n")
    write("tests/modules/empty/test_empty.py", "")
    commit()
    output = run(repo, expected=1)
    assert "docs exit=3" in output and "contracts exit=4" in output and "typecheck exit=5" in output
    assert "finance_control exit=0 tests=1 passed=1" in output
    assert "refund exit=1 tests=1" in output
    assert "ux5_ledger exit=0 no result" in output
    assert "empty exit=5 tests=0" in output
    assert "failed: whitespace, docs, contracts, typecheck, empty, refund, ux5_ledger" in output


@pytest.mark.parametrize("statement, name, exports", [
    ("from ..ux5_ledger.test_entry import amount", "amount", ""),
    ("from tests.modules import (\n    ux5_ledger as ledger,\n)", "ledger.test_entry.amount", ""),
    ("from tests.modules import ledger", "ledger.test_entry.amount", "from . import ux5_ledger as ledger"),
    ("from tests.modules import total", "total", "from .ux5_ledger.test_entry import amount as total"),
])
def test_changed_fixture_cannot_leave_a_broken_consumer_green(repo, statement, name, exports):
    for folder in ["tests", "tests/modules", "tests/modules/refund", "tests/modules/ux5_ledger"]:
        write(folder + "/__init__.py", "")
    write("tests/modules/__init__.py", exports)
    write("tests/modules/ux5_ledger/__init__.py", "from . import test_entry\n")
    write(LEDGER, PASS + "amount = 1\n")
    write(REFUND, f"{statement}\n\ndef test_using_fixture(): assert {name} == 1\n")
    base = commit()
    assert "refund exit=0 tests=1 passed=1" in run(repo)
    write(LEDGER, PASS + "amount = 2\n")
    commit()
    output = run(base, expected=1)
    assert "changed=1" in output
    assert "refund exit=1 tests=1" in output
    assert "assert 2 == 1" in output
    assert "failed: refund" in output


@pytest.mark.parametrize("source", [
    "from tests.modules import unknown",
    "from ux5_ledger import test_entry",
    "pytest_plugins = ['tests.modules.ux5_ledger.fixtures']",
    "from tests.modules import *",
    "from .. import",
    "from ....unknown import value",
    "import importlib as lib\nlib.import_module(target)",
    "from importlib import import_module as load\nload(target)",
    "__import__(target)",
    "fixture = 'tests/modules/ux5_ledger/data.json'",
    "fixture = b'tests/modules/ux5_ledger/data.json'",
])
def test_uncertain_or_shared_helper_runs_every_group(repo, source):
    write("tests/modules/support.py", source + "\n")
    base = commit()
    write(LEDGER, PASS + "# edit\n")
    commit()
    output = run(base)
    assert "selected=finance_control,refund,ux5_ledger skipped_groups=0" in output
    assert "refund exit=0 tests=1 passed=1" in output


def test_transitive_external_helper_and_package_export(repo):
    write("tests/__init__.py", "")
    write("tests/modules/__init__.py", "")
    write("tests/modules/ux5_ledger/__init__.py", "")
    write("helpers/__init__.py", "from .shared import amount\n")
    write("helpers/shared.py", "from tests.modules.ux5_ledger.test_entry import amount\n")
    write(REFUND, "from helpers import amount\n\ndef test_amount(): assert amount == 1\n")
    write(LEDGER, PASS + "amount = 1\n")
    base = commit()
    write(LEDGER, PASS + "amount = 2\n")
    commit()
    assert "refund exit=1 tests=1" in run(base, expected=1)


@pytest.mark.parametrize("consumer", [
    pytest.param("import runpy\namount = runpy.run_path('tests/modules/' + target)['amount']", id="run-path"),
    pytest.param("from runpy import run_path as load\namount = load('tests/modules/' + target)['amount']", id="run-alias"),
    pytest.param("import runpy\namount = runpy.run_module('ux5_ledger.test_fixture')['amount']", id="run-module"),
    pytest.param("import pytest\namount = pytest.importorskip('ux5_ledger.test_fixture').amount", id="importorskip"),
    pytest.param("pytest_plugins = ['ux5_ledger.test_fixture']", id="short-plugin"),
    pytest.param("plugin = 'tests.modules.' + 'ux5_ledger.test_fixture'\npytest_plugins = [plugin]", id="computed-plugin"),
    pytest.param("import sys\nsys.path.insert(0, folder)\nfrom test_fixture import amount", id="sys-path"),
    pytest.param("from sys import path as p\np.insert(0, folder)\nfrom test_fixture import amount", id="path-alias"),
])
def test_dynamic_consumer_cannot_stay_green(repo, consumer):
    # Leave test_fixture.py to runpy. Pytest assertion rewriting lacks get_code().
    write("pytest.ini", "[pytest]\npythonpath = tests/modules\npython_files = test_entry.py\n")
    for package in ("tests", "tests/modules", "tests/modules/refund", "tests/modules/ux5_ledger"):
        write(package + "/__init__.py", "")
    fixture = "tests/modules/ux5_ledger/test_fixture.py"
    provider = "import pytest\n@pytest.fixture\ndef supplied(): return amount\n"
    write(fixture, provider + "amount = 1\n")
    argument = "supplied" if "pytest_plugins" in consumer else ""
    write(REFUND, "from pathlib import Path\n"
          "folder = str(Path(__file__).resolve().parents[1] / 'ux5_ledger')\n"
          "target = 'ux5_ledger/test_fixture.py'\n"
          f"{consumer}\n\ndef test_amount({argument}): assert {argument or 'amount'} == 1\n")
    base = commit()
    assert "refund exit=0 tests=1 passed=1" in run(repo)
    write(fixture, provider + "amount = 2\n")
    commit()
    output = run(base, expected=1)
    assert "changed=1" in output
    assert "selected=finance_control,refund,ux5_ledger skipped_groups=0" in output
    assert "refund exit=1 tests=1" in output and "assert 2 == 1" in output
    assert "failed: refund" in output
