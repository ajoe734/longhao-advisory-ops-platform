"""Run the UX5 Workbench probe only in an authorized browser environment."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

import receipt


def environment():
    # Like UX4 run_windows.environment, do not inherit product settings or proxy credentials.
    keep = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PROGRAMFILES",
            "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
            "HOMEDRIVE", "HOMEPATH", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "HOME"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(LONGHAO_ENV="test", LONGHAO_SYNTHETIC_PROVIDERS="true", LONGHAO_ALLOW_MISSING_MODULES="false",
               LONGHAO_BIND_HOST="127.0.0.1", LONGHAO_DECISION_SQLITE_PATH=":memory:", PYTHONUTF8="1",
               PYTHONDONTWRITEBYTECODE="1", GIT_TERMINAL_PROMPT="0", PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD="1")
    return env


def build_fixture():
    # Reuse the product revision's socket-free serve-workbench.py loader, not its UX4 case matrix.
    sys.path.insert(0, str(Path("tests/e2e/ux4_uat/windows").resolve()))
    from run_windows import build_fixture as load_workbench

    app, _, _ = load_workbench("smoke")
    return app


def serve():
    import uvicorn

    app = build_fixture()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))

        def stop_on_eof():
            os.read(0, 1)
            server.should_exit = True

        threading.Thread(target=stop_on_eof, daemon=True).start()
        Path("listener.tmp").write_text(str(sock.getsockname()[1]), encoding="ascii")
        Path("listener.tmp").replace("listener.port")
        server.run(sockets=[sock])


@contextmanager
def fixture(repo, env, commands):
    env.update(PYTHONPATH=os.pathsep.join(map(str, (repo / "apps/api/src", repo))),
               LONGHAO_ADMIN_ROOT=str(repo / "apps/admin/dist"))
    server = subprocess.Popen([sys.executable, "-s", "-B", receipt.HERE / "run.py", "_serve"],
                              cwd=repo, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        listener = repo / "listener.port"
        deadline = time.monotonic() + 120
        while not listener.exists():
            receipt.require(server.poll() is None and time.monotonic() < deadline,
                            "synthetic fixture failed or timed out, check product Python dependencies")
            time.sleep(0.2)
        port = int(listener.read_text(encoding="ascii"))
        receipt.require(1024 <= port <= 65535 and server.poll() is None, "invalid listener")
        yield f"http://127.0.0.1:{port}"
        receipt.require(server.poll() is None, "fixture exited early")
    finally:
        server.stdin.close()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
        commands["fixture"] = server.returncode
    receipt.require(server.returncode == 0, "fixture shutdown failed")


def prepare(repo, context, commands, env):
    """Export and build without launching the app or claiming a test result."""
    npm = "npm.cmd" if sys.platform == "win32" else "npm"
    receipt.require(context["channel"] != "msedge" or sys.platform == "win32", "visible Edge requires Windows")
    receipt.require(shutil.which("node") and shutil.which(npm), "Node and npm required")
    browser = receipt.HERE / "browser.mjs"

    def execute(name, *args):
        print("Running", name, flush=True)
        proc = subprocess.run(args, cwd=repo, env=env, timeout=300,
                              stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        commands[name] = proc.returncode
        receipt.require(proc.returncode == 0, f"{name} exited {proc.returncode}")

    archive = repo.parent / "product.zip"
    execute("archive", "git", "--no-replace-objects", "-C", receipt.ROOT, "archive",
            "--format=zip", "-o", archive, context["product_sha"])
    with zipfile.ZipFile(archive) as source:
        receipt.require(source.comment == context["product_sha"].encode(), "product archive mismatch")
        source.extractall(repo)
    receipt.require(receipt.digest((repo / receipt.FIXTURE).read_bytes()) == context["fixture_sha256"],
                    "fixture mismatch")
    execute("install", npm, "install", "--prefix", "apps/admin", "--ignore-scripts",
            "--no-package-lock", "--no-audit", "--no-fund")
    execute("build", npm, "run", "build", "--prefix", "apps/admin")
    receipt.require((repo / "apps/admin/dist/index.html").is_file(), "missing admin build")
    execute("playwright", "node", browser, "--preflight")


def capture(repo, folder, context, commands):
    env = environment()
    prepare(repo, context, commands, env)
    with fixture(repo, env, commands) as origin:
        payload = dict(binding=context, entry=receipt.ENTRY, widths=receipt.WIDTHS)
        proc = subprocess.run(["node", receipt.HERE / "browser.mjs", origin, folder], cwd=repo,
                              env=env, timeout=300, input=json.dumps(payload).encode())
        commands["browser"] = proc.returncode
        receipt.require(proc.returncode in (0, 1),
                        f"browser exited {proc.returncode}, check channel and readiness")


def collect(folder, context, rows, selected):
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    commands = {}
    try:
        if receipt.SCREEN in selected:
            with tempfile.TemporaryDirectory(prefix="ux5-") as tmp:
                repo = Path(tmp) / "product"
                repo.mkdir()
                capture(repo, folder, context, commands)
        data = receipt.report(folder, context, rows, selected, commands)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        problem = str(error) or type(error).__name__
        print("UX5 blocked:", problem, file=sys.stderr)
        data = receipt.report(folder, context, rows, selected, commands, problem)
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode()
    (folder / "receipt.json").write_bytes(raw)
    sha = receipt.digest(raw)
    checked = receipt.verify(folder, sha, context, rows, selected)
    print(checked["result"], checked["totals"], "receipt SHA256", sha)
    return checked["exit_code"]


def main():
    try:
        args, context, rows, selected = receipt.arguments()
        return collect(args.folder, context, rows, selected)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        print("UX5 setup failed:", error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    if sys.argv[1:] == ["_serve"]:
        serve()
    else:
        sys.exit(main())
