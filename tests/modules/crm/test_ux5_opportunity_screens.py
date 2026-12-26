"""Runs the S11.1 to S11.3 screen tests, which mount the built App against the composed API."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]


def test_opportunity_screens():
    if not shutil.which("node") or not (ROOT / "apps/admin/node_modules/jsdom").is_dir():
        pytest.skip("Install apps/admin dependencies to run the opportunity screens")
    result = subprocess.run(["node", "--test", "apps/admin/tests/source-opportunity.test.mjs"], cwd=ROOT, text=True,
                            capture_output=True, timeout=1200, env={**os.environ, "PYTHON": sys.executable})
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-2000:]
