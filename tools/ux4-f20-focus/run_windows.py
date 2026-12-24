"""PR #117 only. Collect synthetic F20 evidence on an authorized Windows desktop."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import zipfile

from inspect_receipt import HERE, ROOT, PRODUCT, SCHEMA, digest, git, require, tool_revision, verify_binding

QUEUE = "/operations/recovery"
ROLE = "delivery-operator"


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_bytes(json.dumps(value, ensure_ascii=False, indent=2).encode())
    temp.replace(path)


def environment():
    keep = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PROGRAMFILES",
            "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
            "HOMEDRIVE", "HOMEPATH", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(LONGHAO_ENV="test", LONGHAO_SYNTHETIC_PROVIDERS="true", LONGHAO_ALLOW_MISSING_MODULES="false",
               LONGHAO_BIND_HOST="127.0.0.1", LONGHAO_DECISION_SQLITE_PATH=":memory:", PYTHONUTF8="1",
               PYTHONDONTWRITEBYTECODE="1", PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD="1")
    return env


def export_product(dest, repo=ROOT):
    """Require the entire archived M tree, including fixture code, byte for byte."""
    verify_binding(repo)
    dest.mkdir()
    sha = PRODUCT["merge"]
    archive = dest.parent / "product.zip"
    git(repo, "archive", "--format=zip", "-o", str(archive), sha)
    with zipfile.ZipFile(archive) as source:
        require(source.comment == sha.encode(), "wrong archive")
        source.extractall(dest)
    paths = set()
    for row in git(repo, "ls-tree", "-rz", sha).rstrip("\0").split("\0"):
        entry, name = row.split("\t", 1)
        mode, kind, oid = entry.split()
        require(kind == "blob" and mode in ("100644", "100755"), "unexpected tree entry")
        data = (dest / name).read_bytes()
        actual = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        require(actual == oid, f"export mismatch: {name}")
        paths.add(name)
    require(paths == {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()},
            "incomplete or mixed export")
    return len(paths)


def fixture_env(product):
    env = environment()
    env.update(PYTHONPATH=os.pathsep.join(map(str, (product / "apps/api/src", product, HERE))),
               LONGHAO_ADMIN_ROOT=str(product / "apps/admin/dist"))
    return env


def build_fixture():
    """Only in a fresh child with cwd at M. TestClient does not open a listener."""
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import ROOT as product_root
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_seed import Seeder, publish_research, seed_app
    from longhao_platform.synthetic_world import existing_world
    from modules.legendflow_delivery.ports import FakeChannelSendPort, SendOutcome

    require(product_root == Path.cwd() and product_root != ROOT, "wrong product root")
    runtime = PlatformRuntime.bootstrap()
    require(runtime.config.environment == "test" and runtime.config.synthetic_providers, "test only")
    app = create_app(runtime)
    world = existing_world(runtime)
    channel = world.service("M09", "channel_send")
    require(isinstance(channel, FakeChannelSendPort), "fake channel required")
    sends, lookups = [], []
    send, lookup = channel.send, channel.lookup

    def timeout(name, destination, key, content):
        sends.append(key)
        channel.queue(key, SendOutcome("timeout"))
        return send(name, destination, key, content)

    def observe(name, key):
        lookups.append(key)
        return lookup(name, key)

    channel.send = timeout
    channel.lookup = observe
    require(not seed_app(app, runtime)["failures"], "seed failed")
    with TestClient(app) as client:
        s = Seeder(client, world)
        for index in range(12):
            publish_research(Seeder(client, world), instrument=str(8000 + index),
                             title=f"合成捲動研究 {index + 1}")
        page = s.call(ROLE, "GET", QUEUE + "?kind=delivery&state=unknown").body
        items = page["items"]
        ids = [row["id"] for row in items]
        keys = {digest(key.encode()): key for key in sends}
        by_id = {row["id"]: keys[row["lookup_key_sha256"]] for row in items}
        require(not world.failures and not page["next_after"] and
                len(set(ids)) == len(set(by_id.values())) == len(sends) == 13 and
                all(row["kind"] == "delivery" and row["state"] == "unknown" and
                    row["version"] == 1 and not row["last_lookup"] for row in items), "unexpected cohort")

        # Only the oldest case receives a setup lookup. Its next real reconciliation
        # removes it from the unknown queue, leaving an untouched tail for F20.
        recoverable = ids[-1]
        path = f"{QUEUE}/{recoverable}"
        before = s.call(ROLE, "GET", path + "?kind=delivery")
        start = len(lookups)
        setup = s.call(ROLE, "POST", path + "/actions?kind=delivery", {"action": "query_original"},
                       etag=before.etag, expect=(200,))
        require(setup.body["state"] == "unknown" and setup.body["version"] == 2 and
                lookups[start:] == [by_id[recoverable]], "setup lookup failed")
        channel.seed_accepted(by_id[recoverable], "synthetic-f20-recovered")
    baseline = len(lookups)
    seed = dict(ids=ids, recoverable=recoverable, target=ids[-2], move=ids[-3],
                setup=dict(id=recoverable, action="query_original", status=setup.status,
                           correlation=setup.body["last_lookup"]["correlation_id"]),
                sends=len(sends), lookups=baseline)
    id_by_key = {value: key for key, value in by_id.items()}

    def final_state():
        with TestClient(app) as client:
            s = Seeder(client, world)
            result = {}
            for name in ("recoverable", "move", "target"):
                item = s.call(ROLE, "GET", f"{QUEUE}/{seed[name]}?kind=delivery").body
                result[name] = dict(id=item["id"], state=item["state"], role=item["responsible_role"],
                                    lookup=item["last_lookup"]["correlation_id"] if item["last_lookup"] else None,
                                    timeline=[[e["action"], e["correlation_id"]] for e in item["timeline"]])
            page = s.call(ROLE, "GET", QUEUE + "?kind=delivery&state=unknown").body
        return dict(cases=result, ids=[r["id"] for r in page["items"]], sends=len(sends),
                    lookups=[id_by_key.get(key) for key in lookups[baseline:]], failures=len(world.failures))

    return app, seed, final_state


def serve(output):
    """Windows venv child. Bind once, report readiness, audit after shutdown."""
    require(sys.platform == "win32", "Windows required")
    import uvicorn

    app, seed, audit = build_fixture()
    save(output / "seed.json", seed)
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))

        def watch():
            while not server.started and not server.should_exit:
                time.sleep(0.05)
            if server.started:
                save(Path("listener.json"), f"http://127.0.0.1:{sock.getsockname()[1]}")
                os.read(0, 1)
                server.should_exit = True

        threading.Thread(target=watch, daemon=True).start()
        try:
            server.run(sockets=[sock])
        finally:
            save(output / "provider.json", audit())


def stop(proc):
    if proc.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], timeout=20,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        proc.wait(timeout=10)


def capture(product, output, report):
    env = environment()
    versions = report["environment"]

    def command(stage, *args, cwd=product, read=False):
        report["stage"] = stage
        save(output / "receipt.json", report)
        with subprocess.Popen(args, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE if read else subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL) as proc:
            try:
                stdout, _ = proc.communicate(timeout=600)
            finally:
                stop(proc)
                report["exits"][stage] = proc.returncode
        require(proc.returncode == 0, f"{stage} exited {proc.returncode}")
        if read:
            versions[stage] = stdout.decode().strip()

    command("node", "node", "--version", read=True)
    require(tuple(map(int, versions["node"].removeprefix("v").split("."))) >= (22, 12, 0), "Node >=22.12")
    command("npm", "npm.cmd", "--version", read=True)
    venv = product.parent / "venv"
    command("venv", sys.executable, "-m", "venv", venv)
    python = venv / "Scripts/python.exe"
    deps = tomllib.loads((product / "apps/api/pyproject.toml").read_text("utf-8"))["project"]["dependencies"]
    command("packages", python, "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
            *deps, "PyYAML==6.0.3", "tzdata==2026.6")
    command("admin", "npm.cmd", "install", "--prefix", "apps/admin", "--ignore-scripts",
            "--no-package-lock", "--no-audit", "--no-fund")
    command("build", "npm.cmd", "run", "build", "--prefix", "apps/admin")
    require((product / "apps/admin/dist/index.html").is_file(), "missing build")
    report["stage"] = "fixture"
    save(output / "receipt.json", report)
    child = subprocess.Popen([python, "-B", "-c",
                              "from run_windows import serve, Path, sys; serve(Path(sys.argv[1]))", output],
                             env=fixture_env(product), cwd=product, stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 480
        while not (product / "listener.json").exists():
            require(child.poll() is None and time.monotonic() < deadline, "fixture failed or timed out")
            time.sleep(0.2)
        command("browser", "node", HERE / "browser.mjs", output)
        require(child.poll() is None, "fixture stopped early")
    finally:
        child.stdin.close()
        try:
            child.wait(timeout=30)
        finally:
            stop(child)
            report["exits"]["fixture"] = child.returncode
    require(child.returncode == 0, "fixture audit failed")


def seal(output, report):
    lines = [f"{digest(path.read_bytes())}  {path.name}\n" for path in sorted(output.iterdir())
             if path.name not in {"manifest.sha256", "receipt.json"}]
    manifest = "".join(lines).encode()
    (output / "manifest.sha256").write_bytes(manifest)
    report.update(ended=now(), manifest_sha256=digest(manifest))
    save(output / "receipt.json", report)
    return digest((output / "receipt.json").read_bytes())


def collect(output, authorized):
    import inspect_receipt as inspector

    output = output.absolute()
    output.mkdir(parents=True, exist_ok=False)
    report = dict(schema=SCHEMA, product=PRODUCT, tool_sha=None, started=now(), stage="preflight",
                  environment=dict(system=platform.system(), os_version=platform.version(),
                                   python=platform.python_version()), exits={}, windows_executed=False,
                  outcome="not_executed", acceptance="pending")
    save(output / "receipt.json", report)
    code = 1
    try:
        report["tool_sha"] = tool_revision()
        require(authorized and sys.platform == "win32" and platform.system() == "Windows",
                "authorized Windows desktop required")
        require(sys.version_info[:2] == (3, 12) and all(shutil.which(x) for x in ("git", "node", "npm.cmd")),
                "Python 3.12, Git, Node, npm required")
        report["stage"] = "export"
        with tempfile.TemporaryDirectory(prefix="f20-") as work:
            product = Path(work) / "product"
            report["blobs"] = export_product(product)
            capture(product, output, report)
        report["stage"] = "verify"
        inner_scroll = inspector.verify_capture(output, report)
        require(tool_revision() == report["tool_sha"], "tool changed")
        report.update(stage="closed", outcome="smoke_only", windows_executed=True, inner_scroll=inner_scroll)
        code = 0
    except (Exception, KeyboardInterrupt) as exc:
        code = 130 if isinstance(exc, KeyboardInterrupt) else 1
        if report["stage"] != "preflight":
            report["outcome"] = "failed"
        report["windows_executed"] = (output / "browser.json").exists()
        # Do not serialize command lines, credentials, HTTP bodies or tracebacks.
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        (output / "failure.txt").write_bytes(f"{report['stage']}: {reason}\n".encode())
        print("Stopped at", report["stage"], reason, file=sys.stderr)
    finally:
        checksum = seal(output, report)
        print(report["outcome"], output, f"inner_scroll={report.get('inner_scroll', 'not_verified')}",
              "acceptance=pending")
        print("Independent receipt SHA-256", checksum)
    return code


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new evidence directory outside the checkout")
    parser.add_argument("--authorized-desktop", action="store_true")
    options = parser.parse_args()
    if options.out.resolve().is_relative_to(ROOT):
        parser.error("use a new directory outside the checkout")
    raise SystemExit(collect(options.out, options.authorized_desktop))
