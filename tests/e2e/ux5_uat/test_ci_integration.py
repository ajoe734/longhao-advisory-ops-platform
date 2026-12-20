"""Exercise ci.yml's actual UX5 commands offline, without starting any listener."""
from importlib import import_module
import os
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


def test_one_candidate_job_without_path_routing():
    # No change classifier: tool-only, product-only and mixed PRs share one execution.
    assert CI["on"]["pull_request"] == ""
    assert JOB, "no candidate-bound UX5 job"
    assert not {"if", "needs", "strategy", "continue-on-error"}.intersection(JOB)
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
    modules, = [i for i, s in enumerate(steps) if "tests/modules/*/" in s.get("run", "")]
    assert install < guard < modules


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
