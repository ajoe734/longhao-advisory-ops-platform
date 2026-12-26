"""Run scripts/run_module_tests.py on small real pytest suites. No database, Node or network."""
import errno
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/run_module_tests.py"
sys.path.insert(0, str(SCRIPT.parent))

import run_module_tests as runner  # noqa: E402

PASS = "def test_ok(): pass\n"
FAULTS = {
    "failure": ("def test_bad(): assert False\n", "exit=1 tests=1 passed=0 xfailed=0 skipped=0 failed=1"),
    "fixture error": (
        "import pytest\n@pytest.fixture\ndef broken(): raise ValueError\ndef test_bad(broken): pass\n",
        "exit=1 tests=1 passed=0 xfailed=0 skipped=0 failed=1"),
    "import error": ("raise ImportError('synthetic')\n", "exit=2 tests=1 passed=0 xfailed=0 skipped=0 failed=1"),
    "crash": ("import os\ndef test_bad(): os.kill(os.getpid(), 9)\n", "exit=-9 no result"),
    "exit 0 without a result": ("import os\ndef test_bad(): os._exit(0)\n", "exit=0 no result"),
    "no tests": ("", "exit=5 tests=0"),
}


def suites(root, **files):
    for name, text in files.items():
        folder = root / "tests/modules" / name
        folder.mkdir(parents=True)
        (folder / "test_same_name.py").write_text(text, encoding="utf-8")


def run(root, *extra):
    done = subprocess.run([sys.executable, SCRIPT, *extra], cwd=root, text=True, capture_output=True, timeout=120)
    return done.returncode, done.stdout + done.stderr


def errors(output):
    return [line for line in output.splitlines() if line.startswith("::error::")]


def test_every_directory_runs_and_counts_are_reported(tmp_path):
    suites(tmp_path, alpha=PASS, beta=(
        "import pytest\ndef test_ok(): print('é')\n"
        "@pytest.mark.xfail\ndef test_known(): assert False\n"
        "def test_skip(): pytest.skip('synthetic')\n"))
    code, output = run(tmp_path)
    assert code == 0 and not errors(output), output
    assert "alpha exit=0 tests=1 passed=1 xfailed=0 skipped=0 failed=0" in output
    assert "beta exit=0 tests=3 passed=1 xfailed=1 skipped=1 failed=0" in output
    # A directory added later needs no registration.
    suites(tmp_path, brand_new=PASS)
    code, output = run(tmp_path)
    assert code == 0 and "3 groups, " in output
    assert "brand_new exit=0 tests=1 passed=1" in output
    # One whole block per directory, in name order.
    blocks = re.findall(r"^::group::(\S+)\n(.*?)\n::endgroup::$", output, re.M | re.S)
    assert [name for name, _ in blocks] == [f"tests/modules/{name}/" for name in ("alpha", "beta", "brand_new")]
    assert all(len(re.findall(r" passed.* in ", text)) == 1 for _, text in blocks)


@pytest.mark.parametrize("fault", FAULTS)
def test_a_bad_group_fails_the_run_and_is_named(tmp_path, fault):
    text, shown = FAULTS[fault]
    suites(tmp_path, alpha=PASS, broken=text, zulu=PASS)
    code, output = run(tmp_path)
    assert code == 1, output
    line, = errors(output)
    assert line.startswith(f"::error::Module tests failed: broken {shown}"), output
    for name in ("alpha", "zulu"):
        assert f"{name} exit=0 tests=1 passed=1" in output


def test_empty_junit_fails_even_with_successful_exit(tmp_path):
    suites(tmp_path, empty="")
    (tmp_path / "tests/modules/empty/conftest.py").write_text(
        "def pytest_sessionfinish(session, exitstatus):\n"
        "    if exitstatus == 5: session.exitstatus = 0\n", encoding="utf-8")
    code, output = run(tmp_path)
    assert code == 1, output
    line, = errors(output)
    assert line.startswith("::error::Module tests failed: empty exit=0 tests=0 "), output


def test_every_bad_group_is_listed(tmp_path):
    suites(tmp_path, alpha=PASS, **{name.replace(" ", "_"): text for name, (text, _) in FAULTS.items()})
    code, output = run(tmp_path)
    assert code == 1 and len(errors(output)) == len(FAULTS), output
    for name in FAULTS:
        assert any(f": {name.replace(' ', '_')} exit=" in line for line in errors(output)), output


def test_named_directories_run_alone_and_an_unknown_name_fails(tmp_path):
    suites(tmp_path, alpha=PASS, beta=PASS, gamma=PASS)
    code, output = run(tmp_path, "--modules", "gamma,alpha")
    assert code == 0 and "2 groups, " in output and "beta" not in output
    for names in ("alpha,missing", ""):
        code, output = run(tmp_path, "--modules", names)
        assert code == 1 and "no such directories" in output and "start" not in output


def test_a_missing_or_empty_suite_folder_fails(tmp_path):
    assert run(tmp_path)[0] != 0
    (tmp_path / "tests/modules").mkdir(parents=True)
    assert run(tmp_path)[0] != 0


def group(folder, name, text):
    path = folder / f"test_{name}.py"
    path.write_text(text, encoding="utf-8")
    return runner.Group(name, (str(path),))


@pytest.mark.parametrize("actions,jobs", [(True, None), (False, 2)])
def test_groups_overlap_up_to_the_limit_and_keep_their_order(tmp_path, monkeypatch, actions, jobs):
    monkeypatch.setenv("GITHUB_ACTIONS", "true" if actions else "false")
    monkeypatch.setattr(runner, "cores", lambda: 2 if actions else 1)
    # Neither mode may try to reserve a host slot.
    monkeypatch.setattr(runner, "_SLOT_PREFIX", b"x" * 200)
    # Each test waits for the other one's file, so this passes only if both run at once.
    meet = (
        "import pathlib, time\n"
        "def test_meet():\n"
        "    here = pathlib.Path(__file__).parent\n"
        "    (here / '{0}.here').touch()\n"
        "    end = time.monotonic() + 60\n"
        "    while not (here / '{1}.here').exists():\n"
        "        assert time.monotonic() < end\n"
        "        time.sleep(0.01)\n")
    groups = [group(tmp_path, "one", meet.format("one", "two")), group(tmp_path, "two", meet.format("two", "one"))]
    results = runner.run_groups(groups, tmp_path, jobs=jobs)
    assert [(result.group.name, result.returncode) for result in results] == [("one", 0), ("two", 0)]


def test_longest_first_and_a_group_waits_for_its_predecessor(tmp_path, monkeypatch, capfd):
    monkeypatch.setattr(runner, "SECONDS", {"slow": 9, "middle": 5, "gone": 99})
    groups = [group(tmp_path, name, PASS) for name in ("unknown", "middle", "slow")]
    runner.run_groups(groups, tmp_path, jobs=1)
    assert re.findall(r"^start (\w+)", capfd.readouterr().out, re.M) == ["slow", "middle", "unknown"]
    # The predecessor failing must not drop the group that waits for it.
    groups[0] = group(tmp_path, "unknown", "def test_bad(): assert False\n")
    results = runner.run_groups(groups, tmp_path, jobs=3, after={"slow": "unknown"})
    lines = re.findall(r"^(start|end) (\w+)", capfd.readouterr().out, re.M)
    assert lines.index(("end", "unknown")) < lines.index(("start", "slow"))
    assert [result.returncode for result in results] == [1, 0, 0]


@pytest.mark.parametrize("text,code", [(PASS, 0), ("def test_bad(): assert False\n", 1)])
def test_qa_runs_alongside_and_ends_before_the_suite_that_builds_the_admin(tmp_path, text, code):
    suites(tmp_path, alpha=PASS, customer_identity_application=PASS)
    (tmp_path / "qa").mkdir()
    (tmp_path / "qa/test_same_name.py").write_text(text, encoding="utf-8")
    result, output = run(tmp_path, "qa")
    assert result == code and len(errors(output)) == code, output
    assert "3 groups, " in output and f"qa exit={code} tests=1" in output
    lines = re.findall(r"^(start|end) (\w+)", output, re.M)
    assert lines.index(("end", "qa")) < lines.index(("start", "customer_identity_application"))
    assert run(tmp_path, "absent")[0] == 1


def test_only_the_customer_suite_writes_the_shared_admin_build():
    # Groups run at the same time. A second writer or a reader of apps/admin/dist would race with it.
    named = re.compile(r"""['"]npm['"]|admin/dist|['"]dist['"/]|admin/index\.html""")
    users = {path.relative_to(ROOT).as_posix() for path in (ROOT / "tests/modules").rglob("*.py")
             if named.search(path.read_text(encoding="utf-8"))}
    assert users == {"tests/modules/customer_identity_application/test_ui_contract.py"}
    assert runner.AFTER == {"customer_identity_application": "qa"}


def wait_for(predicate):
    deadline = time.monotonic() + 60
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.05)


@pytest.mark.parametrize("kill_parent,cores", [(False, 1), (True, 3)])
def test_worktrees_share_a_slot_until_pytest_exits(tmp_path, kill_parent, cores):
    # Isolate these real kernel locks from unrelated developer and CI runs.
    prefix = runner._SLOT_PREFIX + f"{os.getpid()}-{time.monotonic_ns()}.".encode()
    command = (
        f"import sys; sys.path.insert(0, {str(SCRIPT.parent)!r}); import run_module_tests as r; "
        f"r.cores = lambda: {cores}; r._SLOT_PREFIX = {prefix!r}; sys.exit(r.main())"
    )
    first, second = tmp_path / "first", tmp_path / "second"
    suites(first, held=(
        "from pathlib import Path\nimport time\n"
        "def test_hold():\n"
        "    Path('ready').touch()\n"
        "    end = time.monotonic() + 90\n"
        "    while not Path('release').exists():\n"
        "        assert time.monotonic() < end\n"
        "        time.sleep(0.05)\n"))
    suites(second, next_group=PASS)

    def launch(root):
        with (root / "output").open("w") as log:
            return subprocess.Popen([sys.executable, "-c", command], cwd=root, stdout=log,
                                    stderr=subprocess.STDOUT, env={**os.environ, "GITHUB_ACTIONS": "false"})

    holder = launch(first)
    waiter = None
    try:
        wait_for((first / "ready").exists)
        if kill_parent:
            holder.kill()
            assert holder.wait(timeout=10) == -9
        with socket.socket(socket.AF_UNIX) as probe, pytest.raises(OSError) as error:
            probe.bind(prefix + b"0")
        assert error.value.errno == errno.EADDRINUSE
        waiter = launch(second)
        output = second / "output"
        wait_for(lambda: "waiting for shared pytest slot: next_group" in output.read_text())
        assert "start next_group" not in output.read_text()
        (first / "release").touch()
        if not kill_parent:
            assert holder.wait(timeout=60) == 0, (first / "output").read_text()
        assert waiter.wait(timeout=60) == 0, output.read_text()
        assert "next_group exit=0 tests=1 passed=1" in output.read_text()
        with socket.socket(socket.AF_UNIX) as probe:
            probe.bind(prefix + b"0")
    finally:
        (first / "release").touch()
        for process in (holder, waiter):
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
