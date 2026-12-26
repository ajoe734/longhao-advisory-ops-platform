"""Run only on a hosted Windows runner with two pinned checkouts."""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
CASES = ("denied", "delivery", "vendor", "incident", "privacy", "returned", "drill")


def verify(folder, product, tool):
    receipt = json.loads((folder / "receipt.json").read_text(encoding="utf8"))
    for name, sha in (("product", product), ("tool", tool)):
        if not re.fullmatch("[0-9a-f]{40}", sha) or receipt[name] != sha:
            raise ValueError(name)
    if set(receipt["cases"]) != set(CASES):
        raise ValueError("incomplete inventory")
    for name, row in receipt["cases"].items():
        if row["status"] != "passed" or not row["steps"]:
            raise ValueError(name)
        for index, step in enumerate(row["steps"]):
            raw = (folder / f"{name}-{index}.png").read_bytes()
            if (not raw.startswith(b"\x89PNG\r\n\x1a\n") or len(raw) < 1000
                    or struct.unpack(">II", raw[16:24]) != (1440, 900)
                    or hashlib.sha256(raw).hexdigest() != step["sha256"]):
                raise ValueError("screenshot")


def serve():
    import run_windows
    from longhao_platform.synthetic_world import existing_world
    from unittest.mock import patch

    build = run_windows.build_fixture

    def seeded(mode):
        app, scenarios, records = build(mode)
        world = existing_world(app.state.runtime)
        channel = world.service("M09", "channel_send")
        if not channel.is_fake:
            raise RuntimeError("synthetic delivery required")
        messages = world.modules["M09"].repository.read(
            lambda state: [m for m in state.deliveries.values() if m.status == "unknown"])
        if not messages:
            raise RuntimeError("missing unknown original")
        target = messages[0]
        channel.seed_accepted(target.provider_idempotency_key, "synthetic-ops-original")
        Path("delivery.txt").write_text(target.id, encoding="ascii")
        return app, scenarios, records

    with patch.object(run_windows, "build_fixture", seeded):
        run_windows.serve_fixture("smoke")


def main():
    if sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("hosted Windows only")
    product = Path("product").resolve()
    output = Path("evidence").resolve()
    output.mkdir()
    receipt = {"cases": {key: {"status": "not_run", "steps": []} for key in CASES},
               "run": os.environ["GITHUB_RUN_ID"], "attempt": os.environ["GITHUB_RUN_ATTEMPT"]}
    for key in ("product", "tool"):
        sha = subprocess.check_output(["git", "-C", key, "rev-parse", "HEAD"], text=True).strip()
        if sha != os.environ[key.upper() + "_SHA"] or subprocess.check_output(["git", "-C", key, "diff", "HEAD"]):
            raise RuntimeError(key)
        receipt[key] = sha
    (output / "receipt.json").write_text(json.dumps(receipt), encoding="utf8")
    helpers = product / "tests/e2e/ux4_uat/windows"
    sys.path.insert(0, str(helpers))
    import run_windows
    env = run_windows.environment()
    env.update(PYTHONPATH=os.pathsep.join(map(str, (product / "apps/api/src", product, helpers))),
               LONGHAO_ADMIN_ROOT=str(product / "apps/admin/dist"))
    proc = subprocess.Popen([sys.executable, "-B", __file__, "--fixture"], cwd=product, env=env, stdin=subprocess.PIPE)
    try:
        port = product / "listener.json"
        for _ in range(600):
            if proc.poll() is not None:
                raise RuntimeError("fixture stopped")
            if port.exists():
                break
            time.sleep(0.5)
        origin = json.loads(port.read_text(encoding="utf8"))
        subprocess.run(["node", HERE / "ops.mjs", origin, output], cwd=product, env=env, check=True, timeout=1200)
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            run_windows.stop_tree(proc)
    if proc.returncode:
        raise RuntimeError("fixture shutdown")
    verify(output, receipt["product"], receipt["tool"])
    print("OPS receipt SHA-256", hashlib.sha256((output / "receipt.json").read_bytes()).hexdigest())


if __name__ == "__main__":
    if sys.argv[1:] == ["--fixture"] and sys.platform == "win32":
        serve()
    else:
        main()
