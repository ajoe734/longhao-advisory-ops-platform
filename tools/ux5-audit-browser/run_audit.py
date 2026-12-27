"""Hosted UC-20 collector and offline receipt verifier."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PRODUCT = "230d4d6cb833e9ed94761f77fda6626f56f34b09"
WIDTHS = [1280, 1440, 1600]


def manifest():
    return {row[0]: row[4].split(",") for line in (HERE / "README.md").read_text(encoding="utf8").splitlines()
            if line.startswith(("|UC-", "|S20.")) for row in [line.strip("|").split("|")]}


def collect(repo, output, channel, run_id, tool):
    sys.path.insert(0, str(repo / "tests/e2e/ux5_uat"))
    import run

    binding = dict(product=PRODUCT, tool=tool, channel=channel, run_id=run_id, tenant_id=run.receipt.TENANT)
    output.mkdir(parents=True)
    (repo / "audit-binding.json").write_text(json.dumps(binding), encoding="utf8")
    env = run.environment()
    with run.fixture(repo, env, {}) as origin:
        result = subprocess.run(["node", HERE / "audit.mjs", origin, output], cwd=repo,
                                input=json.dumps(dict(binding=binding, widths=WIDTHS)), text=True, env=env)
    receipt = output / "receipt.json"
    print("Receipt SHA256", hashlib.sha256(receipt.read_bytes()).hexdigest())
    return result.returncode


if __name__ == "__main__":
    sys.exit(collect(Path("product").resolve(), Path("evidence").resolve(), *sys.argv[1:]))
