"""Reproduce UX5-BONUS-DEV-8 in a fresh export. Run directly for all offline checks."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BASE = "8da16ff86ff1bacd72d298b10f28f764b8e021fe"
PATCH = ROOT / "database/proposals/ux-v5/bonus/complete-flow.patch"


def verify(*, full: bool) -> None:
    print(BASE, hashlib.sha256(PATCH.read_bytes()).hexdigest(), flush=True)
    with tempfile.TemporaryDirectory(prefix="bonus-flow-") as temp:
        work = Path(temp)
        with tempfile.TemporaryFile() as archive:
            subprocess.run(["git", "archive", BASE], cwd=ROOT, stdout=archive, check=True)
            archive.seek(0)
            with tarfile.open(fileobj=archive) as files:
                files.extractall(work, filter="data")

        env = {**os.environ, "PYTHONPATH": ".:apps/api/src",
               "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]}
        for name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR", "PYTEST_ADDOPTS"):
            env.pop(name, None)

        def run(*args: str, cwd: Path = work) -> None:
            print(*args, flush=True)
            subprocess.run(args, cwd=cwd, env=env, check=True)

        run("git", "apply", "--check", "--whitespace=error", str(PATCH))
        run("git", "apply", str(PATCH))
        run("git", "apply", "--reverse", "--check", str(PATCH))
        pytest = (sys.executable, "-m", "pytest", "-q", "--runxfail", "--tb=short", "-rA")
        if not full:
            run(*pytest, "tests/modules/commissions", "-k",
                "freezes_membership or finance_clearance or readback_preserves or all_openapi_operations")
            return
        # Module-local conftests import different helpers under the same name.
        # The HTTP fixtures reload the published schema for each synthetic world.
        # Prefer PyYAML's safe C parser when available, retaining the pure Python fallback.
        suite_pytest = (sys.executable, "-c",
                        "import pytest, sys, yaml; yaml.SafeLoader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader); "
                        "sys.exit(pytest.main(sys.argv[1:]))", *pytest[3:])
        for suite in ("tests/modules/commissions", "tests/modules/crm", "tests/modules/bonus",
                      "tests/diagnostics/test_ux5_bonus_refund_chain.py", "qa/test_ux_v4_finance.py"):
            run(*suite_pytest, suite)
        run(sys.executable, "scripts/validate_contracts.py")
        run(sys.executable, "scripts/check_contract_generator_parity.py")
        run(sys.executable, "-c", "import pathlib,pglast,sys; print(len(pglast.parse_sql("
            "pathlib.Path(sys.argv[1]).read_text())), 'statements parsed')",
            "database/proposals/ux-v5/bonus/complete-flow.sql")
        admin = work / "apps/admin"
        (admin / "node_modules").symlink_to((ROOT / "apps/admin/node_modules").resolve(strict=True),
                                            target_is_directory=True)
        run("node_modules/.bin/tsc", "-b", cwd=admin)
        run("node", "--test", "tests/modules/commissions/ux5-policy-comparison.test.mjs",
            "tests/modules/commissions/ux5-rounding-guard.test.mjs")
        for mode in ("--control", "--compare"):
            run(sys.executable, "tests/diagnostics/ux5-bonus-policy-basis.py", mode)


def test_complete_flow_patch() -> None:
    verify(full=False)


if __name__ == "__main__":
    verify(full=True)
