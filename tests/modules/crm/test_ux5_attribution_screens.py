"""Runs the S12.1 to S12.4 screen tests, which mount the built App against the composed API."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]


def test_attribution_screens():
    if not shutil.which("node") or not (ROOT / "apps/admin/node_modules/jsdom").is_dir():
        pytest.skip("Install apps/admin dependencies to run the attribution screens")
    result = subprocess.run(["node", "--test", "apps/admin/tests/attribution.test.mjs"], cwd=ROOT, text=True,
                            capture_output=True, timeout=1200, env={**os.environ, "PYTHON": sys.executable})
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-2000:]
