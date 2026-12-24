"""Collect synthetic UX4-UAT evidence on an authorized Windows desktop."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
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
        require(row["frame"] in cases[key].get("frames", [key]) and isinstance(row["records"], list)
                and row["start_ref"].split(".")[0] in row["records"]
                and row["capture_110"] in {"not_run", "manual-01", "desk-b"}
                and row["records"] and all(isinstance(value, str) and value.strip()
                                          for value in (*row["records"], row["role"], row["action"],
                                                        row["expected"], row["evidence"], row["gap"])),
                f"incomplete manual instruction: {key}")
        row.update(path=frame["path"], check=cases[key]["check"], tests=cases[key]["tests"],
                   frames=cases[key].get("frames", [key]))
    return rows


def bind_instructions(guide, records):
    """Resolve each starting object from this invocation's synthetic API results."""
    for key, row in guide.items():
        value = records
        try:
            for part in row["start_ref"].split("."):
                value = value[int(part)] if isinstance(value, list) else value[part]
        except (IndexError, KeyError, TypeError, ValueError):
            raise ValueError(f"missing starting record: {key}") from None
        require(value and all(records.get(name) for name in row["records"]), f"missing starting record: {key}")
        row["start_value"] = value
    return guide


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

    from modules.analytics.cost_statement_port import SyntheticWorldCostStatementPort
    from modules.analytics.module_facts import ModuleFacts

    require(mode in ("smoke", "replay", "manual"), "unknown fixture mode")
    script = "apps/admin/tests/serve-workbench.py"
    records = {} if mode == "manual" else None
    original_init = ModuleFacts.__init__

    def inject_synthetic_cost_source(self, world, store=None, cost_statement_source=None):
        # The production M14 provider and its host wiring (http.py's
        # uninjected ModuleFacts construction) are a documented, deferred
        # gap -- not something this offline fixture may restore. Stand in
        # only for that missing host injection with the dev/test-only
        # synthetic port, bound to this same world callable, so the
        # scenario this fixture seeds (world.modules['M14'].services[...])
        # stays reachable through the same explicit-injection contract
        # every other caller uses.
        if cost_statement_source is None:
            cost_statement_source = SyntheticWorldCostStatementPort(world)
        original_init(self, world, store, cost_statement_source=cost_statement_source)

    with ExitStack() as setup, patch.object(sys, "argv", [script, "0"]), patch("uvicorn.run") as listen, \
         patch.object(ModuleFacts, "__init__", inject_synthetic_cost_source):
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


def index_content(output, report, guide, records, observations):
    """Keep the operator index outside the closed Edge/2 package. It grants no coverage."""
    browser = (output / "browser.json").read_bytes()
    data = decode(browser)
    require(report["mode"] == "manual" and data["origin"] == report["origin"] and
            data["scenarios"] == {key: records[key] for key in ("X6", "midnight")}, "mixed manual run")
    bind_instructions(guide, records)
    linked = []
    for i, (obs, item) in enumerate(zip(observations, data["manual"], strict=True), 1):
        extent = obs["extent"]
        require(set(obs) == {"id", "image", "role", "action", "extent"}
                and re.fullmatch("[a-z][a-z0-9-]{0,63}", obs["role"])
                and (extent is None or (isinstance(extent, list) and len(extent) == 3
                                        and all(type(n) is int and n >= 0 for n in extent)))
                and obs["id"] == item["id"] and obs["image"] == f"manual-{i}.png"
                and obs["image"] in data["images"] and obs["action"] == "capture" and item["state"] == "captured",
                "manual index mismatch")
        task = guide[item["id"]]
        linked.append({**obs, "records": task["records"], "start_ref": task["start_ref"]})
    index = {k: report[k] for k in ("tool_sha", "product_sha", "uat_pr", "origin", "started_utc")}
    return dict(index, browser_sha256=digest(browser), records=records, observations=linked)


def manual_index(repo, output, report, guide):
    source = (repo / "records.json").read_bytes()
    observed = decode((repo / "observations.json").read_bytes())
    require(observed["records_sha256"] == digest(source), "mixed manual records")
    index = index_content(output, report, guide, decode(source), observed["items"])
    raw = json.dumps(index, ensure_ascii=False, indent=2).encode("utf-8")
    with output.with_name(output.name + ".manual.json").open("xb") as file:
        file.write(raw)
    print("Supplementary manual index SHA-256", digest(raw), flush=True)


def check_manual(output, binding, receipt_hash, index_hash):
    result = inspect(output, receipt_hash, binding)
    path = output.with_name(output.name + ".manual.json")
    require(path.is_file() and not path.is_symlink() and not path.is_junction(), "missing manual index")
    raw = path.read_bytes()
    require(digest(raw) == index_hash, "manual index digest mismatch")
    index = decode(raw)
    report = decode((output / "receipt.json").read_bytes())
    rows = [{k: v for k, v in row.items() if k not in ("records", "start_ref")} for row in index["observations"]]
    expected = index_content(output, report, instructions(matrix()[1]), index["records"], rows)
    require(index == expected, "manual index binding mismatch")
    return result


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
        if manual:
            records = decode((repo / "records.json").read_bytes())
            save(repo / "instructions.json", bind_instructions(guide, records))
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
    choice.add_argument("--check-manual", type=Path, help="verify an Edge/2 folder and its sibling index")
    parser.add_argument("--sha256", help="trusted receipt digest for --check-manual")
    parser.add_argument("--index-sha256", help="trusted manual index digest for --check-manual")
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
    if args.check_manual is not None:
        if not args.sha256 or not args.index_sha256 or args.manual or args.replay:
            parser.error("--check-manual requires both digests and no capture mode")
        try:
            binding.verify(ROOT, tool_revision())
            verify_manual_tools(binding.candidate_sha)
            print(json.dumps(check_manual(args.check_manual, binding, args.sha256, args.index_sha256)))
            return 0
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            print("Rejected. Keep original evidence. UX4-UAT pending.")
            return 1
    if args.sha256 or args.index_sha256:
        parser.error("digests are only used with --check-manual")
    output = args.output.resolve()
    if output.is_relative_to(ROOT) or output.exists() or (args.manual and output.with_name(output.name + ".manual.json").exists()):
        parser.error("Use a new output directory outside the repository")
    return collect(output, "replay" if args.replay else "manual" if args.manual else "smoke", binding)


if __name__ == "__main__":
    raise SystemExit(main())
