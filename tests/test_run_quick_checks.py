"""Check which tests a change selects, and that no quick step hides a failure. No Node or network."""
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_quick_checks as quick  # noqa: E402

ALL = {"alpha", "beta", "gamma", "shell"}
FILES = {
    "apps/api/src/modules/alpha/service.py": "",
    "apps/api/src/modules/beta/service.py": "from modules.alpha.service import x\n",
    "apps/api/src/modules/gamma/service.py": "",
    "apps/api/src/modules/unnamed/service.py": "",
    "tests/modules/alpha/test_a.py": "from modules.alpha import service\n",
    "tests/modules/beta/test_b.py": "from modules.beta import service\n",
    "tests/modules/gamma/test_c.py": "from tests.modules.alpha import test_a\n",
    "tests/modules/shell/test_d.py": 'ROWS = ROOT / "project/evidence/modes"\n',
}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name, text in FILES.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize("path,modules", [
    # beta imports alpha, and gamma's tests reuse alpha's.
    ("apps/api/src/modules/alpha/service.py", {"alpha", "beta", "gamma"}),
    ("apps/admin/src/features/alpha/screen.tsx", {"alpha", "beta", "gamma"}),
    ("apps/api/src/modules/beta/service.py", {"beta"}),
    ("tests/modules/alpha/test_a.py", {"alpha", "gamma"}),
    ("tests/modules/beta/notes.md", {"beta"}),
    ("project/evidence/modes/table.md", {"shell"}),
    ("project/evidence/other/table.md", set()),
    ("docs/guide.md", set()),
    ("tools/development-orchestrator/github_bus.py", set()),
])
def test_a_placed_path_selects_its_modules(repo, path, modules):
    chosen = quick.select([path])
    assert (chosen.modules, chosen.everything) == (modules, "")


@pytest.mark.parametrize("path", [
    "apps/api/src/longhao_platform/app.py", "apps/admin/src/shell/workbench.tsx", "apps/admin/package.json",
    "tests/modules/conftest.py", "tests/modules/removed/test_x.py", "requirements-dev.txt", "database/new.sql",
    "scripts/run_module_tests.py", "project/evidence/modes/table.json", "apps/api/src/modules/unnamed/service.py",
    "something/new.txt",
])
def test_a_shared_or_unknown_path_selects_every_module(repo, path):
    chosen = quick.select(["docs/guide.md", path, "tests/modules/beta/test_b.py"])
    assert chosen.modules == ALL and chosen.everything


def test_other_suites_follow_their_own_paths(repo):
    chosen = quick.select(["config/ci-check-policy.json", "qa/test_x.py", "tests/e2e/ux4_uat/run.py"])
    assert chosen.others == [quick.CI_CONTRACT, "tests/e2e/ux4_uat"]
    assert chosen.qa and not chosen.modules


def test_every_real_module_and_suite_can_be_selected(monkeypatch):
    monkeypatch.chdir(ROOT)
    names = quick.module_suites()
    chosen = quick.select([f"tests/modules/{name}/test_any.py" for name in names])
    assert sorted(chosen.modules) == names and not chosen.everything
    for suite in quick.OTHER_TESTS:
        assert (ROOT / suite).exists(), suite


def git(*args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], check=True,
                   capture_output=True)


def test_changes_are_counted_from_where_the_branch_left_the_base(repo):
    git("init", "-qb", "dev")
    git("add", ".")
    git("commit", "-qm", "base")
    git("switch", "-qc", "work")
    git("mv", "tests/modules/beta/test_b.py", "tests/modules/beta/test_é.py")
    git("commit", "-qm", "work")
    git("switch", "-q", "dev")
    Path("later.txt").write_text("dev moved on")
    git("add", ".")
    git("commit", "-qm", "later")
    git("switch", "-q", "work")
    assert quick.changed_paths("dev") == ["tests/modules/beta/test_b.py", "tests/modules/beta/test_é.py"]
    assert quick.changed_paths("missing") is None


def module_step(steps):
    return next((step[2:] for step in steps if "scripts/run_module_tests.py" in step), None)


def test_commands_cover_format_types_contracts_and_the_selected_modules(repo, monkeypatch, capsys):
    monkeypatch.setattr(quick, "changed_paths", lambda base: ["apps/api/src/modules/beta/a.py", "qa/test_x.py"])
    steps = quick.commands("origin/dev")
    text = [" ".join(step) for step in steps]
    for part in ("git diff --check origin/dev...HEAD", "check_public_repository.py", "validate_docs.py",
                 "validate_contracts.py", "validate_sql.py", "npm run typecheck --prefix apps/admin"):
        assert sum(part in step for step in text) == 1, part
    assert module_step(steps) == ["--modules", "beta", "qa"]
    monkeypatch.setattr(quick, "changed_paths", lambda base: None)
    steps = quick.commands("missing")
    assert module_step(steps) == ["--modules", "alpha,beta,gamma,shell"]
    assert "cannot compare with missing" in capsys.readouterr().out


def test_one_failure_fails_the_run_and_the_rest_still_runs(monkeypatch, capfd):
    def python(code):
        return [sys.executable, "-c", code]

    monkeypatch.setattr(quick, "commands", lambda base: [python("raise SystemExit(3)"), python("print('ran last')")])
    assert quick.main(["--base", "dev"]) == 1
    output = capfd.readouterr().out
    assert "ran last" in output and output.count("::error::Quick check failed: ") == 1
    monkeypatch.setattr(quick, "commands", lambda base: [python("pass")])
    assert quick.main(["--base", "dev"]) == 0
