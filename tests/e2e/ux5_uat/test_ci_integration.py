"""Exercise ci.yml's actual UX5 commands offline, without starting any listener."""
import ast
from importlib import import_module
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys

import pytest
import yaml

import receipt
import run
from test_receipt import sample, write_json
from test_recovery import artifacts as recovery_artifacts, observations as recovery_observations
from test_runner import browser_pair


CI = yaml.load((receipt.ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
SUITE = "tests/e2e/ux5_uat"
JOB = CI["jobs"].get("ux5-uat", {})
STEPS = {step["id"]: step for step in JOB.get("steps", []) if "id" in step}
BROWSER_STEPS = {p.command: screen for screen, p in receipt.PROBES.items() if p.command in STEPS}
DB_JOB = CI["jobs"].get("database-runtime-and-isolation", {})
DB_STEPS = {step["id"]: step for step in DB_JOB.get("steps", []) if "id" in step}
ENVIRONMENT_RESTRICTED_PG_FILES = {
    "tests/modules/recovery/test_ux5_governance_persistence.py":
        "cluster fixture asserts GITHUB_JOB == 'contracts-and-documentation' (L211)",
    "tests/modules/recovery/test_ux5_governance_migration.py":
        "imports recovery cluster fixture pinned to GITHUB_JOB == 'contracts-and-documentation'",
    "tests/modules/recovery/test_ux5_governance_restore_drill.py":
        "hosted fixture asserts scripts/recovery_governance_drill.py::hosted() (GITHUB_JOB == 'contracts-and-documentation')",
}
NON_PG_IMPORTERS = {
    "tests/modules/pricing/test_ux5_pricing_composition.py":
        "imports SyntheticChain only and mocks psycopg.connect; does not start or connect to PostgreSQL",
}
PG_DIRECT_PATTERNS = (
    r"\binitdb\b",
    r"\bpg_ctl\b",
    r"\bpgserver\b",
    r"\bLONGHAO_TEST_DATABASE_URL\b",
    r"\bverify_population_schema\b",
    r"psycopg\.connect\(",
)


def test_one_candidate_job_without_path_routing():
    # No change classifier: tool-only, product-only and mixed PRs share one execution.
    assert CI["on"]["pull_request"] == ""
    assert JOB, "no candidate-bound UX5 job"
    assert not {"needs", "strategy", "continue-on-error"}.intersection(JOB)
    assert CI["on"]["push"] == {"branches": ["main"]}
    assert CI["on"]["workflow_dispatch"] == ""
    quick = CI["jobs"]["quick-checks"]
    assert quick["if"] == "github.event_name == 'pull_request'"
    assert not {"needs", "strategy", "continue-on-error"}.intersection(quick)
    assert quick["env"]["BASE"] == "${{ github.event.pull_request.base.sha }}"
    assert quick["env"]["CANDIDATE"] == "${{ github.event.pull_request.head.sha }}"
    clone, = [s for s in quick["steps"] if s.get("uses", "").startswith("actions/checkout@")]
    assert clone["with"] == {"fetch-depth": "0", "ref": quick["env"]["CANDIDATE"],
                             "persist-credentials": "false"}
    assert all("continue-on-error" not in step for step in quick["steps"])
    assert quick["steps"][-1] == {
        "run": 'env -u GITHUB_ACTIONS python scripts/run_quick_checks.py --base "$BASE" --candidate "$CANDIDATE"'
    }
    for name, job in CI["jobs"].items():
        if name != "quick-checks":
            assert job["if"] == "github.event_name != 'pull_request'"
            assert not {"needs", "continue-on-error"}.intersection(job)
    assert JOB["env"]["UX5_SHA"] == "${{ github.event.pull_request.head.sha || github.sha }}"
    checkout, = [s for s in JOB["steps"] if s.get("uses", "").startswith("actions/checkout@")]
    assert checkout["with"]["ref"] == "${{ env.UX5_SHA }}"
    assert checkout["with"]["persist-credentials"] == "false"
    commands = "\n".join(s.get("run", "") for job in CI["jobs"].values() for s in job["steps"])
    for entry in (f"pytest -q {SUITE}", f"{SUITE}/test_runner.py", "tests/modules/*/ux5-*.test.mjs"):
        assert commands.count(entry) == 1
    assert all("continue-on-error" not in s for s in JOB["steps"])
    assert "if" not in STEPS["pair"]
    # The hosted pair is separate from individual Chrome steps. These six have
    # offline CI coverage and require the authorized CLI for browser evidence.
    pair = {receipt.SCREEN, "S21.2"}
    authorized = {"S00.2", "S07.1", "S15.1", "S15.2", "S17.3", "S18.3"}
    assert receipt.PROBES.keys() - set(BROWSER_STEPS.values()) == pair | authorized
    assert f"pytest -q {SUITE} " in STEPS["offline"]["run"]
    for screen in authorized:
        assert (receipt.HERE / f"test_{receipt.PROBES[screen].command}.py").is_file()
    for script in ("run.py", "receipt.py"):
        assert commands.count(f"{SUITE}/{script}") == len(BROWSER_STEPS)
    for name, screen in BROWSER_STEPS.items():
        assert STEPS[name]["if"] == "${{ !cancelled() && steps.fonts.outcome == 'success' }}"
        assert list(STEPS).index("fonts") < list(STEPS).index("pair") < list(STEPS).index(name)
        assert commands.count(f"--case {screen} --channel chrome") == 1
        assert f"--case {screen} --channel chrome" in STEPS[name]["run"]
    assert list(STEPS).index("admin") < list(STEPS).index("offline") < list(STEPS).index("dom")
    for step in ("admin", "offline", "dom"):
        assert STEPS[step]["if"] == "${{ !cancelled() && steps.dependencies.outcome == 'success' }}"


def test_admin_dependencies_precede_module_pytest():
    steps = CI["jobs"]["contracts-and-documentation"]["steps"]
    install, = [i for i, s in enumerate(steps) if "npm install --prefix apps/admin" in s.get("run", "")]
    guard, = [i for i, s in enumerate(steps) if "test -d apps/admin/node_modules/jsdom" in s.get("run", "")]
    modules, = [i for i, s in enumerate(steps) if "scripts/run_module_tests.py" in s.get("run", "")]
    build, = [i for i, s in enumerate(steps) if "npm run build --prefix apps/admin" in s.get("run", "")]
    # qa runs in the same step. It checks more when apps/admin/dist exists, so no build comes first.
    assert steps[modules]["run"].splitlines()[-1] == "python scripts/run_module_tests.py qa"
    assert install < guard < modules < build


def check_names(jobs):
    """Name each check as GitHub does: matrix values follow the job name in brackets."""
    for job, body in jobs.items():
        matrix = body.get("strategy", {}).get("matrix", {})
        assert set(matrix) <= {"include"} and "name" not in body, f"{job}: teach check_names this form"
        for row in matrix.get("include", [None]):
            yield job if row is None else f"{job} ({', '.join(row.values())})"


def test_the_merge_gate_lists_exactly_the_full_check_jobs():
    # The dispatcher merges only when each listed job passed for the approved SHA. A job added
    # or renamed here and not in the list would run without anybody waiting for it.
    policy = json.loads((receipt.ROOT / "config/ci-check-policy.json").read_text())
    assert policy["workflow"] == ".github/workflows/ci.yml"
    assert policy["quick_checks"] == ["quick-checks"]
    names = list(check_names(CI["jobs"]))
    assert set(policy["quick_checks"]) <= set(names)
    assert len(names) == len(set(names))
    assert sorted(set(names) - set(policy["quick_checks"])) == sorted(policy["full_checks"])
    for change in ("added", "renamed"):
        jobs = dict(CI["jobs"])
        if change == "renamed":
            jobs.pop("ux5-uat")
        jobs["new-job"] = {}
        assert sorted(set(check_names(jobs)) - set(policy["quick_checks"])) != sorted(policy["full_checks"])


def test_only_a_newer_push_to_the_same_pull_request_cancels_a_run():
    assert set(CI["on"]) == {"push", "pull_request", "workflow_dispatch"}
    is_pr = "github.event_name == 'pull_request'"
    assert CI["concurrency"] == {
        "group": f"ci-${{{{ {is_pr} && format('pr-{{0}}', github.event.pull_request.number)"
                 " || format('run-{0}', github.run_id) }}",
        "cancel-in-progress": f"${{{{ {is_pr} }}}}",
    }
    assert not any("concurrency" in job for job in CI["jobs"].values())


def shell(step, root, temp, **env):
    return subprocess.run(["bash", "-e", "-c", STEPS[step]["run"]], cwd=root,
                          env={**os.environ, "RUNNER_TEMP": str(temp), **env},
                          text=True, capture_output=True, timeout=30)


def uploads(temp):
    upload, = [s for s in JOB["steps"] if s.get("uses", "").startswith("actions/upload-artifact@")]
    assert upload["if"] == "always()" and upload["with"]["if-no-files-found"] == "error"
    patterns = upload["with"]["path"].splitlines()
    return {path for pattern in patterns for path in temp.glob(pattern.removeprefix("${{ runner.temp }}/"))}


def test_checkout_and_pair_across_tool_product_and_mixed_commits(tmp_path):
    # Give the actual CLI just git and Python. run.prepare must block before npm or a listener.
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("bash", "git", "mkdir", "tee", "python3"):
        (tools / name).symlink_to(shutil.which(name))
    root = tmp_path / "checkout"
    root.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

    git("init", "-q")
    for src in [*receipt.HERE.glob("*.py"), *receipt.HERE.glob("*.mjs"), receipt.ROOT / receipt.FIXTURE,
                *(receipt.PLAN / name for name in receipt.SOURCES)]:
        dest = root / src.relative_to(receipt.ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)

    def commit():
        git("-c", "user.name=fixture", "-c", "user.email=ci@example.invalid", "commit", "-qam", "fixture")
        return git("rev-parse", "HEAD")

    git("add", "--", SUITE, receipt.FIXTURE, str(receipt.PLAN.relative_to(receipt.ROOT)))
    base = commit()
    tool, product = root / SUITE / "browser.mjs", root / receipt.FIXTURE
    for attempt, changes in enumerate(((tool,), (product,), (tool, product)), 1):
        for path in changes:
            with path.open("a") as file:
                file.write("\n")
        head = commit()
        assert set(git("diff", "--name-only", "HEAD^", "HEAD").splitlines()) == {
            str(path.relative_to(root)) for path in changes}
        temp = tmp_path / str(attempt)
        temp.mkdir()
        env = dict(PATH=str(tools), UX5_SHA=head, GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT=str(attempt))
        revision = shell("revision", root, temp, **env)
        assert revision.returncode == 0 and f"checkout={head}" in revision.stdout
        result = shell("pair", root, temp, **env)
        out = temp / "ux5"
        assert result.returncode != 0 and "positive runner exited 2" in result.stderr
        assert int((out / "pair.exit").read_text()) == result.returncode
        folder = out / "pair/positive"
        report = receipt.decode((folder / "receipt.json").read_bytes())
        assert report["problem"] == "Node and npm required" and report["exit_code"] == 2
        assert report["binding"]["product_sha"] == report["binding"]["tool_sha"] == head
        assert report["binding"]["run_id"] == f"ci-123-{attempt}-positive"
        assert report["coverage"] == "PARTIAL" and report["acceptance"] == "NOT_RUN"
        assert "BLOCKED" in (out / "pair.log").read_text()
        assert uploads(temp) == {out / "revisions.txt", out / "pair.exit", out / "pair.log", folder / "receipt.json"}
        for name, screen in BROWSER_STEPS.items():
            result = shell(name, root, temp, **env)
            assert result.returncode == 2 and (out / f"{name}.exit").read_text().strip() == "2"
            report = receipt.decode((out / name / "receipt.json").read_bytes())
            assert report["selected"] == [screen] and report["problem"] == "Node and npm required"
            assert report["binding"]["product_sha"] == report["binding"]["tool_sha"] == head
            assert report["binding"]["run_id"] == f"ci-123-{attempt}-{name}"
            assert report["binding"]["channel"] == "chrome"
            row = next(r for r in report["cases"] if r["case_id"] == screen)
            assert row["test_id"] == f"{name}.mjs::{name}" and row["result"] == "BLOCKED" and not row["executed"]
            assert "BLOCKED" in (out / f"{name}.log").read_text()
            assert {out / f"{name}.exit", out / f"{name}.log", out / name / "receipt.json"} <= uploads(temp)
    assert shell("revision", root, tmp_path, UX5_SHA=base).returncode != 0


@pytest.mark.parametrize("fault", ["none", "positive", "interaction", "startup", "recovery", "mixed accepted"])
def test_real_pair_requires_the_deliberate_failure(tmp_path, monkeypatch, fault, recovery_observations):
    # Keep browser_pair, run.collect, receipt.report and the receipt CLI. Substitute
    # only the capture boundary and run.py process hop so no server can be launched.
    def capture(repo, folder, context, commands):
        negative = context["negative"]
        if negative and fault == "startup":
            commands["browser"] = 2
            raise ValueError("missing Chrome")
        if context["selected"] == ["S21.2"]:
            assert not negative and context["run_id"] == "offline-recovery"
            _, _, trace, world, _ = recovery_observations
            recovery_artifacts(folder, dict(trace, binding=context), dict(world, binding=context))
            commands.update(dict.fromkeys((*receipt.SETUP, "recovery"), 0))
            if fault == "recovery":
                (folder / "work-recovery-return-1280.png").unlink()
            return
        _, _, codes = sample(folder, negative=negative)
        commands.update(codes)
        for path in folder.glob("*.json"):
            data = receipt.decode(path.read_bytes())
            data["binding"] = context
            if path.name == "browser.json" and fault == ("interaction" if negative else "positive"):
                data.update(result="FAIL", reason="workbench-interaction")
                commands["browser"] = 1
            write_json(path, data)

    original = subprocess.run

    def invoke(command, **kwargs):
        if command[1] == receipt.HERE / "run.py":
            with monkeypatch.context() as patch:
                patch.setattr(sys, "argv", list(map(str, command[1:])))
                return subprocess.CompletedProcess(command, run.main())
        if fault == "mixed accepted" and "S21.2" in command and "offline-positive" in command:
            return subprocess.CompletedProcess(command, 0, stderr="")
        return original(command, **kwargs)

    monkeypatch.setattr(run, "capture", capture)
    monkeypatch.setattr(subprocess, "run", invoke)
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    monkeypatch.setenv("UX5_SHA", head)
    pair = tmp_path / "ux5/pair"
    pins = ["--product-sha", head, "--tool-sha", head]
    monkeypatch.setattr(sys, "argv", ["test_runner.py", str(pair), *pins, "--run-id", "offline"])
    if fault == "none":
        browser_pair()
    else:
        reason = {"positive": "positive runner exited 1", "interaction": "negative failed for the wrong reason",
                  "startup": "negative runner exited 2", "recovery": "recovery runner exited 2",
                  "mixed accepted": "recovery verifier did not reject"}[fault]
        with pytest.raises(ValueError, match=reason):
            browser_pair()

    raw = (pair / "positive/receipt.json").read_bytes()
    check = original([sys.executable, receipt.HERE / "receipt.py", pair / "positive", *pins,
                      "--run-id", "offline-positive", "--receipt-sha256", receipt.digest(raw), "--require-full"],
                     capture_output=True)
    assert check.returncode == 2 and b"acceptance: NOT_RUN" in check.stdout
    available = set(pair.glob("*/*"))
    assert pair / "positive/work-1600.png" in available
    if fault == "none":
        recovery = pair / "recovery"
        report = receipt.decode((recovery / "receipt.json").read_bytes())
        assert report["selected"] == ["S21.2"] and report["binding"]["run_id"] == "offline-recovery"
        assert report["coverage"] == "PARTIAL" and report["acceptance"] == "NOT_RUN"
        row, = [r for r in report["cases"] if r["case_id"] == "S21.2"]
        assert row["result"] == "PASS" and len(row["evidence"]) == 20
        assert {recovery / path for path in row["evidence"]} <= uploads(tmp_path)
        (recovery / "network.json").touch()
    if fault == "interaction":
        assert pair / "negative/work-1280.png" in available
    (pair / "positive/raw-headers.log").touch()
    (pair / "positive/network.json").touch()
    assert uploads(tmp_path) == available


@pytest.mark.parametrize("outcome", ["pass", "skip", "fail"])
def test_offline_commands_propagate_failures_and_reject_skips(tmp_path, outcome):
    # Exercise the real pytest and node:test reporters on tiny cases. No package install.
    out = tmp_path / "ux5"
    out.mkdir()
    root = tmp_path / "project"
    suite = root / SUITE
    suite.mkdir(parents=True)
    case = {"pass": "pass", "skip": 'pytest.skip("fixture")', "fail": 'pytest.fail("fixture")'}[outcome]
    (suite / "test_probe.py").write_text(f"import pytest\ndef test_probe(): {case}\n")
    result = shell("offline", root, tmp_path)
    assert result.returncode == int(outcome != "pass"), result.stderr
    assert int((out / "pytest.exit").read_text()) == result.returncode
    assert {"pass": "1 passed", "skip": "1 skipped", "fail": "1 failed"}[outcome] in result.stdout

    npm = tmp_path / "npm"
    npm.write_text('#!/bin/sh\necho "$*" >> "$RUNNER_TEMP/npm.txt"\n')
    npm.chmod(0o755)
    install = shell("admin", root, tmp_path, PATH=f"{tmp_path}:{os.environ['PATH']}")
    assert install.returncode == int((out / "admin.exit").read_text()) == 0
    paths = ["apps/admin/tests/" + name for name in (
        "foundation.test.mjs", "member-portfolio-client.test.mjs", "aml-status-export.test.mjs",
        "workbench-return-focus.mjs", "recovery-return-focus.mjs", "research-revision-validation.mjs",
    )] + ["tests/modules/a/ux5-one.test.mjs", "tests/modules/b/ux5-two.test.mjs"]
    for name in paths:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        method = "test.skip" if outcome == "skip" and name == paths[-1] else "test"
        body = 'throw Error("fixture")' if outcome == "fail" and name == paths[0] else ""
        path.write_text(f'import test from "node:test"; {method}("{name}", () => {{{body}}});')
    result = shell("dom", root, tmp_path, PATH=f"{tmp_path}:{os.environ['PATH']}")
    assert result.returncode == int(outcome != "pass"), result.stderr
    assert int((out / "dom.exit").read_text()) == result.returncode
    assert (tmp_path / "npm.txt").read_text().splitlines() == [
        "install --prefix apps/admin --ignore-scripts --no-audit --no-fund", "run build --prefix apps/admin"]
    for name in paths:
        assert result.stdout.count(f"# Subtest: {name}\n") == 1
    assert f"# skipped {int(outcome == 'skip')}\n" in result.stdout
    assert f"# fail {int(outcome == 'fail')}\n" in result.stdout


@pytest.mark.parametrize("runner,verifier", [(1, 0), (0, 2), (0, 0)])
@pytest.mark.parametrize("step", BROWSER_STEPS)
def test_probe_exit_and_artifact_allowlist(tmp_path, runner, verifier, step):
    """Exercise the actual shell with stand-in exit codes and files, without browser credit."""
    out = tmp_path / "ux5"
    out.mkdir()
    python = tmp_path / "python3"
    python.write_text("""#!/bin/bash
set -eu
echo "$*" >> "$RUNNER_TEMP/calls"
case "$1" in
  */run.py)
    mkdir "$2"
    touch "$2/receipt.json"
    touch "$2/$PROBE.json"
    if [[ "$WORLD" == 1 ]]; then touch "$2/$PROBE-world.json"; fi
    for state in $STATES failure; do
      touch "$2/$PROBE-$state-"{1280,1440,1600}.png
    done
    echo "receipt SHA256 $PIN"
    exit "$RUNNER_CODE"
    ;;
  */receipt.py)
    [[ "${*: -2}" == "--receipt-sha256 $PIN" ]]
    exit "$VERIFY_CODE"
    ;;
  *) exit 3 ;;
esac
""")
    python.chmod(0o755)
    probe = receipt.PROBES[BROWSER_STEPS[step]]
    states = ("gap", "locked") if step == "audit" else import_module(f"test_{step}").IMAGES
    result = shell(step, tmp_path, tmp_path, PROBE=probe.command, WORLD=str(int(probe.world)),
                   STATES=" ".join(states), PATH=f"{tmp_path}:{os.environ['PATH']}", UX5_SHA="a" * 40,
                   GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="1", RUNNER_CODE=str(runner),
                   VERIFY_CODE=str(verifier), PIN="b" * 64)
    assert result.returncode == int((out / f"{step}.exit").read_text()) == (runner or verifier)
    calls = (tmp_path / "calls").read_text().splitlines()
    assert len(calls) == (1 if runner else 2)
    if not runner:
        assert calls[1] == calls[0].replace("/run.py", "/receipt.py") + " --receipt-sha256 " + "b" * 64
    assert f"--case {BROWSER_STEPS[step]} --channel chrome" in calls[0]
    assert f"--product-sha {'a' * 40} --tool-sha {'a' * 40} --run-id ci-123-1-{step}" in calls[0]
    expected = {out / f"{step}.exit", out / f"{step}.log", *(out / step).iterdir()}
    (out / step / "network.json").touch()
    (out / step / "raw-headers.log").touch()
    assert uploads(tmp_path) == expected


def discover_module_postgres_test_files(repo_root: pathlib.Path) -> set[str]:
    """Find every test_*.py under tests/modules that uses or transitively imports PG helpers."""
    modules_root = repo_root / "tests/modules"
    all_py = sorted(modules_root.rglob("*.py"))
    direct_rx = re.compile("|".join(PG_DIRECT_PATTERNS))
    direct_pg: set[pathlib.Path] = set()
    all_py_set = set(all_py)
    edges: dict[pathlib.Path, set[pathlib.Path]] = {p: set() for p in all_py}

    for path in all_py:
        text = path.read_text(encoding="utf-8", errors="replace")
        if direct_rx.search(text):
            direct_pg.add(path)
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
                names.extend(f"{node.module}.{alias.name}" for alias in node.names)
            for name in names:
                if name.startswith("tests.modules."):
                    cand = repo_root / pathlib.Path(*name.split(".")).with_suffix(".py")
                    if cand in all_py_set and cand != path:
                        edges[path].add(cand)
                else:
                    cand = path.parent / f"{name.split('.')[0]}.py"
                    if cand in all_py_set and cand != path:
                        edges[path].add(cand)

    pg_related = set(direct_pg)
    changed = True
    while changed:
        changed = False
        for path in all_py:
            if path not in pg_related and any(dep in pg_related for dep in edges[path]):
                pg_related.add(path)
                changed = True

    return {
        path.relative_to(repo_root).as_posix()
        for path in pg_related
        if path.name.startswith("test_")
    }


def parse_pg16_targets() -> list[str]:
    """Extract the literal TARGETS list from the pg16-module-storage workflow step."""
    assert "pg16-module-storage" in DB_STEPS, "missing pg16-module-storage step in database-runtime-and-isolation"
    script = DB_STEPS["pg16-module-storage"]["run"]
    match = re.search(r"<<'PY'\n(.*?)\nPY(?:\n|$)", script, re.DOTALL)
    assert match, "pg16-module-storage step must embed a <<'PY' ... PY script"
    tree = ast.parse(match.group(1))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "TARGETS" for t in node.targets
        ):
            value = ast.literal_eval(node.value)
            assert isinstance(value, list) and all(isinstance(item, str) for item in value)
            return value
    raise AssertionError("TARGETS list not found in pg16-module-storage script")


def db_shell(step, root, temp, **env):
    assert step in DB_STEPS, f"missing step {step!r} in database-runtime-and-isolation"
    bin_dir = temp / "_bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    py_link = bin_dir / "python"
    if not py_link.exists():
        # Use an exec wrapper so virtualenv interpreters keep resolving pyvenv.cfg.
        py_link.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} \"$@\"\n", encoding="utf-8")
        py_link.chmod(0o755)
    return subprocess.run(
        ["bash", "-e", "-c", DB_STEPS[step]["run"]],
        cwd=root,
        env={
            **os.environ,
            "RUNNER_TEMP": str(temp),
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            **env,
        },
        text=True,
        capture_output=True,
        timeout=60,
    )


def test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests():
    assert {"contracts-and-documentation", "ux5-uat", "database-runtime-and-isolation"} <= set(CI["jobs"])
    contracts_commands = "\n".join(s.get("run", "") for s in CI["jobs"]["contracts-and-documentation"]["steps"])
    assert contracts_commands.count("python scripts/run_module_tests.py qa\n") == 1
    assert "pytest -q tests/test_run_module_tests.py" in contracts_commands

    # Ubuntu 24.04 is the newest runner whose own archive carries postgresql-16.
    assert DB_JOB["runs-on"] == "ubuntu-24.04"
    assert DB_JOB["services"]["postgres"]["image"] == "postgres:16"
    assert DB_JOB["env"]["LONGHAO_TEST_DATABASE_URL"].startswith(
        "postgresql://postgres:ci-disposable-only@localhost:5432/"
    )
    db_commands = "\n".join(s.get("run", "") for s in DB_JOB["steps"])
    assert "pip install -r requirements-dev.txt -e apps/api" in db_commands

    order = [step["id"] for step in DB_JOB["steps"] if "id" in step]
    for required in ("verify-database", "pin-pg16", "verify-pg16-version", "pg16-module-storage"):
        assert required in order, f"missing step id {required!r} in database-runtime-and-isolation"
    assert (
        order.index("verify-database")
        < order.index("pin-pg16")
        < order.index("verify-pg16-version")
        < order.index("pg16-module-storage")
    )
    assert "python database/tools/verify_database.py --dsn-env LONGHAO_TEST_DATABASE_URL" in DB_STEPS["verify-database"]["run"]

    pin_run = DB_STEPS["pin-pg16"]["run"]
    for token in ("id -u", "/usr/lib/postgresql/16/bin", "disabled-postgresql-", "initdb", "pg_ctl", "postgres", "psql", "$GITHUB_PATH"):
        assert token in pin_run, f"pin-pg16 missing {token!r}"

    verify_run = DB_STEPS["verify-pg16-version"]["run"]
    for token in ('find_spec("pgserver") is None', "SHOW server_version_num", "160000", "170000", "LONGHAO_TEST_DATABASE_URL", "initdb"):
        assert token in verify_run, f"verify-pg16-version missing {token!r}"

    storage_run = DB_STEPS["pg16-module-storage"]["run"]
    for token in ("xml.etree.ElementTree", "executed", "skipped", "failures", "errors", "by_module"):
        assert token in storage_run, f"pg16-module-storage missing {token!r}"
    # Suites on the shared service container create the same cluster-wide roles, so they take turns.
    shared = {path.parts[-2] for path in (receipt.ROOT / "tests/modules").glob("*/test_*.py")
              if path.relative_to(receipt.ROOT).as_posix() in parse_pg16_targets()
              and "LONGHAO_TEST_DATABASE_URL" in path.read_text(encoding="utf-8")}
    assert shared == {"ownership_pool", "pantheon_intake"}
    assert 'after = {"pantheon_intake": "ownership_pool"}' in storage_run
    assert "run_groups(groups, out_dir, after=after, env=py_env)" in storage_run

    targets = parse_pg16_targets()
    assert len(targets) == len(set(targets)), "duplicate paths in TARGETS"
    for rel in targets:
        assert (receipt.ROOT / rel).is_file(), f"target does not exist: {rel}"

    target_set = set(targets)
    restricted_set = set(ENVIRONMENT_RESTRICTED_PG_FILES)
    non_pg_set = set(NON_PG_IMPORTERS)
    assert target_set.isdisjoint(restricted_set)
    assert target_set.isdisjoint(non_pg_set)
    assert restricted_set.isdisjoint(non_pg_set)

    discovered = discover_module_postgres_test_files(receipt.ROOT)
    assert target_set | restricted_set | non_pg_set == discovered, (
        f"unregistered={sorted(discovered - (target_set | restricted_set | non_pg_set))}, "
        f"stale={sorted((target_set | restricted_set | non_pg_set) - discovered)}"
    )

    drill_text = (receipt.ROOT / "scripts/recovery_governance_drill.py").read_text(encoding="utf-8")
    persistence_text = (receipt.ROOT / "tests/modules/recovery/test_ux5_governance_persistence.py").read_text(encoding="utf-8")
    assert "contracts-and-documentation" in persistence_text
    assert "contracts-and-documentation" in drill_text
    for rel in ENVIRONMENT_RESTRICTED_PG_FILES:
        text = (receipt.ROOT / rel).read_text(encoding="utf-8")
        assert (
            "contracts-and-documentation" in text
            or "test_ux5_governance_persistence" in text
            or "recovery_governance_drill" in text
        ), f"restricted marker missing in {rel}"

    uploads = [s for s in DB_JOB["steps"] if s.get("uses", "").startswith("actions/upload-artifact@")]
    assert len(uploads) == 1
    assert uploads[0]["if"] == "always()"
    assert "${{ runner.temp }}/pg16-junit/" in uploads[0]["with"]["path"]


def test_unregistered_postgres_storage_test_file_is_detected(tmp_path):
    base = tmp_path / "tests/modules/alpha"
    base.mkdir(parents=True)
    (base / "test_base_pg.py").write_text("def cluster():\n    return 'initdb'\n", encoding="utf-8")
    (tmp_path / "tests/modules/beta").mkdir(parents=True)
    new_direct_initdb = "tests/modules/beta/test_new_initdb.py"
    new_direct_dsn = "tests/modules/beta/test_new_dsn.py"
    new_transitive = "tests/modules/alpha/test_new_importer.py"
    (tmp_path / new_direct_initdb).write_text("CMD = ('initdb', 'pg_ctl')\n", encoding="utf-8")
    (tmp_path / new_direct_dsn).write_text(
        "import os, psycopg\nDSN = os.environ['LONGHAO_TEST_DATABASE_URL']\nconn = psycopg.connect(DSN)\n",
        encoding="utf-8",
    )
    (tmp_path / new_transitive).write_text("from test_base_pg import cluster\n", encoding="utf-8")

    known = {"tests/modules/alpha/test_base_pg.py"}
    discovered = discover_module_postgres_test_files(tmp_path)
    assert discovered - known == {new_direct_initdb, new_direct_dsn, new_transitive}


@pytest.mark.parametrize("outcome", ["pass", "skip", "fail", "crash", "no result", "empty", "missing"])
def test_pg16_module_storage_step_enforces_junit_counts_and_zero_skips(tmp_path, outcome):
    targets = parse_pg16_targets()
    root = tmp_path / "project"
    temp = tmp_path / "runner_temp"
    temp.mkdir()
    (root / "scripts").mkdir(parents=True)
    shutil.copy(receipt.ROOT / "scripts/run_module_tests.py", root / "scripts")

    skip_fail_target = "tests/modules/pricing/test_ux5_quote_persistence.py"
    empty_target = "tests/modules/decision/test_ux5_host_registration.py"
    for rel in targets:
        if outcome == "missing" and rel == skip_fail_target:
            continue
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if outcome == "skip" and rel == skip_fail_target:
            dest.write_text('import pytest\ndef test_stub(): pytest.skip("fixture")\n', encoding="utf-8")
        elif outcome == "fail" and rel == skip_fail_target:
            dest.write_text('import pytest\ndef test_stub(): pytest.fail("fixture")\n', encoding="utf-8")
        elif outcome == "crash" and rel == skip_fail_target:
            dest.write_text("import os\ndef test_stub(): os.kill(os.getpid(), 9)\n", encoding="utf-8")
        elif outcome == "no result" and rel == skip_fail_target:
            dest.write_text("import os\ndef test_stub(): os._exit(0)\n", encoding="utf-8")
        elif outcome == "empty" and rel == empty_target:
            dest.write_text("# intentionally empty\n", encoding="utf-8")
        else:
            dest.write_text("def test_stub(): assert True\n", encoding="utf-8")

    result = db_shell("pg16-module-storage", root, temp)
    output = result.stdout + result.stderr
    if outcome == "pass":
        assert result.returncode == 0, output
        for rel in targets:
            assert f"PG16-JUNIT file={rel} tests=1 executed=1 skipped=0 failures=0 errors=0" in result.stdout
        assert f"PG16-TOTAL files={len(targets)} executed={len(targets)} failed=False" in result.stdout
    elif outcome == "skip":
        assert result.returncode != 0, output
        assert f"PG16-JUNIT file={skip_fail_target} tests=1 executed=0 skipped=1 failures=0 errors=0" in result.stdout
    elif outcome == "fail":
        assert result.returncode != 0, output
        assert f"PG16-JUNIT file={skip_fail_target} tests=1 executed=1 skipped=0 failures=1 errors=0" in result.stdout
    elif outcome in {"crash", "no result"}:
        assert result.returncode != 0, output
        assert "PG16-JUNIT module=pricing missing xml=" in result.stdout
        assert "PG16-JUNIT module=service_cases" not in result.stdout  # the groups after it still report
        assert "service_cases/test_ux5_persistence_recovery.py tests=1 executed=1" in result.stdout
        assert f"PG16-TOTAL files={len(targets)} " in result.stdout
    elif outcome == "empty":
        assert result.returncode != 0, output
        assert f"PG16-JUNIT file={empty_target} tests=0 executed=0 skipped=0 failures=0 errors=0" in result.stdout
    elif outcome == "missing":
        assert result.returncode != 0, output
        assert "missing target storage test files" in output
