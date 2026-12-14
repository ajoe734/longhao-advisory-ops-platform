"""Collect synthetic UX4-UAT evidence on an authorized Windows desktop."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile

from inspect_receipt import (COMMANDS, HERE, ROOT, decode, digest, inspect, loopback,
                             matrix, replay_plan, require, results, tool_revision)
from product_binding import Binding, add_binding


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, obj):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def environment():
    # No user API configuration, proxy, database, credentials or Node/Python injection.
    keep = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PROGRAMFILES",
            "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
            "HOMEDRIVE", "HOMEPATH", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(LONGHAO_ENV="test", LONGHAO_SYNTHETIC_PROVIDERS="true", LONGHAO_ALLOW_MISSING_MODULES="false",
               LONGHAO_BIND_HOST="127.0.0.1", LONGHAO_DECISION_SQLITE_PATH=":memory:", PYTHONUTF8="1",
               PYTHONDONTWRITEBYTECODE="1", GIT_TERMINAL_PROMPT="0", PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD="1")
    return env


def preflight():
    require(sys.platform == "win32" and platform.system() == "Windows", "Windows desktop required")
    require(sys.version_info[:2] == (3, 12), "Python 3.12 required")
    require(all(shutil.which(name) for name in ("git", "node", "npm.cmd")), "Git, Node and npm required")
    require(any((Path(os.environ[key]) / "Microsoft/Edge/Application/msedge.exe").is_file()
                for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if key in os.environ),
            "Install Microsoft Edge stable in a standard location")
    require(not any(key.upper().startswith("LONGHAO_") for key in os.environ),
            "Clear LONGHAO_* overrides. No existing product URL is accepted.")


def instructions(cases):
    rows = decode((HERE / "manual_matrix.json").read_bytes())
    require(rows.keys() == {key for key, row in cases.items() if not row.get("prototype")},
            "manual matrix mismatch")
    for key, row in rows.items():
        frame = cases[row["frame"]]
        require(row["frame"] in cases[key].get("frames", [key]) and row["role"] and row["records"]
                and row["action"] and row["expected"] and row["evidence"], "incomplete manual instruction")
        row.update(path=frame["path"], check=cases[key]["check"], tests=cases[key]["tests"])
    return rows


def verify_manual_tools(sha):
    for name in ("manual_matrix.json", "manual_scenarios.py", "test_manual_scenarios.py"):
        path = HERE / name
        raw = subprocess.check_output(["git", "--no-replace-objects", "show",
                                       f"{sha}:{path.relative_to(ROOT).as_posix()}"], cwd=ROOT)
        require(path.read_bytes() == raw, f"uncommitted tool file: {name}")


def build_fixture(mode):
    """Build the product app without binding a socket. Also used by offline tests."""
    import runpy
    from unittest.mock import patch

    require(mode in ("smoke", "replay", "manual"), "unknown fixture mode")
    script = "apps/admin/tests/serve-workbench.py"
    records = {} if mode == "manual" else None
    with ExitStack() as setup, patch.object(sys, "argv", [script, "0"]), patch("uvicorn.run") as listen:
        if records is not None:
            from manual_scenarios import manual_workbench
            setup.enter_context(manual_workbench(records))
        runpy.run_path(script, run_name="__main__")
        app, = listen.call_args.args
        listen.assert_called_once_with(app, host="127.0.0.1", port=0, log_config=None)

    scenarios = None
    if mode != "smoke":
        from scenario_fixture import prepare
        scenarios = prepare(app, records)
        if records is not None:
            records.update(scenarios)
    return app, scenarios, records


def serve_fixture(mode):
    """Venv child. Only the runner owns the exclusive loopback listener."""
    import socket
    import threading
    import uvicorn

    app, scenarios, records = build_fixture(mode)
    if scenarios is not None:
        save(Path("replay.json"), replay_plan(scenarios))
        save(Path("scenarios.json"), scenarios)
    if records is not None:
        save(Path("records.json"), records)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        origin = loopback(f"http://127.0.0.1:{sock.getsockname()[1]}")
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))

        def stop_on_eof():
            os.read(0, 1)
            server.should_exit = True

        threading.Thread(target=stop_on_eof, daemon=True).start()
        save(Path("listener.json"), origin)
        server.run(sockets=[sock])


def stop_tree(proc):
    if proc.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=20)
        proc.wait(timeout=10)


def run_command(name, args, cwd, env, report, receipt, *, timeout=600):
    report["stage"] = name
    save(receipt, report)
    print("Running", name, flush=True)
    interactive = name == "browser"
    read = name in ("node", "product")
    proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=None if interactive else subprocess.DEVNULL,
                            stdout=subprocess.PIPE if read else None if interactive else subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        stdout, _ = proc.communicate(timeout=timeout)
    finally:
        if proc.poll() is None:
            stop_tree(proc)
        report["commands"][name] = proc.returncode
        save(receipt, report)
    if proc.returncode == 130:
        raise KeyboardInterrupt
    require(proc.returncode == 0, f"{name} exited {proc.returncode}")
    return stdout.decode().strip() if read else None


def export_product(repo, env, report, receipt):
    def run(name, *args):
        return run_command(name, args, ROOT, env, report, receipt)

    target = report["target"]
    git = ("git", "--no-replace-objects")
    report["product_sha"] = run("product", *git, "rev-parse", "--verify", target + "^{commit}")
    require(report["product_sha"] == target, "wrong product commit")
    archive = repo.parent / "product.zip"
    run("archive", *git, "archive", "--format=zip", "-o", archive, target)
    with zipfile.ZipFile(archive) as source:
        require(source.comment == target.encode(), "wrong archived product")
        source.extractall(repo)


def manual_index(repo, output, report, guide):
    """Separate operator aid. Never add fields, files or credit to an Edge/2 receipt."""
    browser = (output / "browser.json").read_bytes()
    data = decode(browser)
    records = decode((repo / "records.json").read_bytes())
    require(data["origin"] == report["origin"] and
            data["scenarios"] == {key: records[key] for key in ("X6", "midnight")}, "mixed manual run")
    observations = decode((repo / "observations.json").read_bytes()) if data["manual"] else []
    for i, (obs, item) in enumerate(zip(observations, data["manual"], strict=True), 1):
        require(obs["id"] == item["id"] and obs["image"] == f"manual-{i}.png" and
                obs["image"] in data["images"] and obs["action"] == "capture" and item["state"] == "captured",
                "manual index mismatch")
        obs["records"] = guide[item["id"]]["records"]
    index = {k: report[k] for k in ("tool_sha", "product_sha", "uat_pr", "origin", "started_utc")}
    index.update(browser_sha256=digest(browser), records=records, observations=observations)
    raw = json.dumps(index, ensure_ascii=False, indent=2).encode("utf-8")
    with output.with_name(output.name + ".manual.json").open("xb") as file:
        file.write(raw)
    print("Supplementary manual index SHA-256", digest(raw), flush=True)


def capture(repo, output, env, report, receipt, cases):
    def run(name, *args, cwd=repo, timeout=600):
        return run_command(name, args, cwd, env, report, receipt, timeout=timeout)

    report["node"] = run("node", "node", "--version")
    require(tuple(map(int, report["node"].removeprefix("v").split("."))) >= (22, 12, 0), "Node >=22.12.0 required")
    run("npm", "npm.cmd", "--version")
    export_product(repo, env, report, receipt)
    manual = report["mode"] == "manual"
    if manual:
        verify_manual_tools(report["tool_sha"])
        guide = instructions(cases)
        save(repo / "instructions.json", guide)
    save(repo / "plan.json", cases)

    venv = repo.parent / "venv"
    run("venv", sys.executable, "-m", "venv", venv)
    python = venv / "Scripts/python.exe"
    deps = tomllib.loads((repo / "apps/api/pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    scenarios = report["mode"] in ("manual", "replay")
    if scenarios:
        deps.append("pytest==9.2.0")  # #97's QA decision and research helpers
    run("dependencies", python, "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
        *deps, "PyYAML==6.0.3", "tzdata==2026.6")
    run("admin", "npm.cmd", "install", "--prefix", "apps/admin", "--ignore-scripts", "--no-package-lock",
        "--no-audit", "--no-fund")
    run("build", "npm.cmd", "run", "build", "--prefix", "apps/admin")
    require((repo / "apps/admin/dist/index.html").is_file(), "admin build missing")

    env.update(PYTHONPATH=os.pathsep.join(map(str, (repo / "apps/api/src", repo, HERE))),
               LONGHAO_ADMIN_ROOT=str(repo / "apps/admin/dist"))
    report["stage"] = "fixture"
    save(receipt, report)
    server = subprocess.Popen([python, "-B", "-c", "from run_windows import serve_fixture; import sys; serve_fixture(sys.argv[1])",
                               report["mode"]],
                              cwd=repo, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + (600 if manual else 120)
        listener = repo / "listener.json"
        while not listener.exists():
            require(server.poll() is None and time.monotonic() < deadline, "Workbench fixture failed or timed out")
            time.sleep(0.2)
        report["origin"] = loopback(decode(listener.read_bytes()))
        run("browser", "node", HERE / "browser.mjs", report["origin"], output, report["mode"],
            timeout=None if report["mode"] == "manual" else 240)
        require(server.poll() is None, "fixture stopped early")
        if manual:
            manual_index(repo, output, report, guide)
    finally:
        server.stdin.close()
        try:
            server.wait(timeout=15)
        finally:
            if server.poll() is None:
                stop_tree(server)
            report["commands"]["fixture"] = server.returncode
    require(server.returncode == 0, "fixture shutdown failed")


def collect(output, mode, binding):
    output.mkdir(parents=True, exist_ok=False)
    receipt = output / "receipt.json"
    matrix_hash, cases = matrix()
    report = dict(schema="UX4-UAT-Edge/2", target=binding.product_sha, uat_pr=binding.uat_pr, tool_sha=None, product_sha=None,
                  system=platform.system(), windows=platform.version(), python=platform.python_version(),
                  edge=None, node=None, mode=mode, origin=None, matrix_sha256=matrix_hash, browser_sha256=None,
                  started_utc=now(), ended_utc=None, stage="preflight", outcome="running",
                  commands=dict.fromkeys(COMMANDS), coverage=results(cases, {"checks": {}, "manual": []}),
                  visual_review_required=True, acceptance="pending")
    save(receipt, report)
    code = 1
    try:
        preflight()
        report["tool_sha"] = tool_revision()
        binding.verify(ROOT, report["tool_sha"])
        with tempfile.TemporaryDirectory(prefix="ux4-") as work:
            repo = Path(work) / "product"
            repo.mkdir()
            capture(repo, output, environment(), report, receipt, cases)
        report.update(stage="closed", outcome="smoke_only")
        code = 0
    except KeyboardInterrupt:
        report["outcome"], code = "interrupted", 130
    except Exception as exc:
        report["outcome"] = "failed"
        print("Stopped at", report["stage"], str(exc) if type(exc) is ValueError else type(exc).__name__)
    finally:
        report["ended_utc"] = now()
        try:
            raw = (output / "browser.json").read_bytes()
            report["browser_sha256"] = digest(raw)
            browser = decode(raw)
            report["edge"] = browser.get("edge")
            report["coverage"] = results(cases, browser)
            if report["commands"]["browser"] == 130:
                report["outcome"], code = "interrupted", 130
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            if code == 0:
                report["outcome"], code = "failed", 1
        save(receipt, report)
    checksum = digest(receipt.read_bytes())
    if code == 0:
        try:
            inspect(output, checksum, binding)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            report["outcome"], code = "failed", 1
            save(receipt, report)
            checksum = digest(receipt.read_bytes())
    print("Receipt SHA-256", checksum)
    print(report["outcome"], "at", report["stage"], report["commands"], "UX4-UAT pending visual review.")
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    add_binding(parser, required=False)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--list", action="store_true", help="print the manual matrix offline")
    choice.add_argument("--output", type=Path, help="new evidence directory outside the checkout")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", action="store_true", help="replay F21/M14 and X6 after smoke")
    mode.add_argument("--manual", action="store_true", help="keep Edge open for synthetic evidence after smoke")
    args = parser.parse_args()
    if args.list:
        cases = matrix()[1]
        guide = instructions(cases)
        for key, row in cases.items():
            print(key, json.dumps(guide.get(key, row), ensure_ascii=False))
        return 0
    if None in (args.candidate_sha, args.product_sha, args.uat_pr):
        parser.error("capture requires --candidate-sha, --product-sha and --uat-pr")
    binding = Binding(args.candidate_sha, args.product_sha, args.uat_pr)
    output = args.output.resolve()
    if output.is_relative_to(ROOT) or output.exists():
        parser.error("Use a new output directory outside the repository")
    return collect(output, "replay" if args.replay else "manual" if args.manual else "smoke", binding)


if __name__ == "__main__":
    raise SystemExit(main())
