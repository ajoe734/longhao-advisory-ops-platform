"""Reconstruct the isolated UC-16 tree. Never apply the proposal to the checkout."""
import argparse
import hashlib
import os
import shutil
import sys
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
BASE = "423b9079a68d6175e3a73fc34d47acb5d93732ae"
LEDGER = "bb38a1a7ae7a2daffb0cc474a15d70a9fc4ba204"
PATCH = ROOT / "database/proposals/ux-v5/refund/refund-lifecycle.patch"


def git(root, *args):
    clean = {k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}}
    return subprocess.check_output(["git", "-C", root, *args], env=clean)


def rebuild(destination, *, baseline=False):
    # A fresh clone keeps the caller's index, HEAD and untracked files out of the result.
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=False)
    git(ROOT, "clone", "--quiet", "--no-checkout", "--shared", str(ROOT), str(destination))
    git(destination, "checkout", "--quiet", "--detach", BASE)
    if not baseline:
        git(destination, "apply", "--index", "--whitespace=error", str(PATCH))
        diff = git(destination, "-c", "diff.renames=false", "-c", "diff.suppressBlankEmpty=true", "diff", "--cached",
                   "--full-index", "--binary", "--no-ext-diff", BASE)
        if diff != PATCH.read_bytes():
            raise ValueError("reconstructed diff differs from the complete proposal")
    git(destination, "diff", "--exit-code")
    tree = git(destination, "write-tree").decode().strip()
    print(destination, BASE, tree, "baseline" if baseline else hashlib.sha256(diff).hexdigest())
    return tree


def check(root, *args):
    # Each suite owns a different conftest. Never inherit the editable checkout as PYTHONPATH.
    command = [sys.executable, "-m", "pytest", "-q", "--tb=short", "-ra", *args]
    print(root, *command, flush=True)
    subprocess.run(command, check=True, cwd=root, env={**os.environ, "PYTHONPATH": ".:apps/api/src"})


def postgres(root):
    check(root, "tests/modules/aml_cft/test_ux5_persistence_recovery.py", "-k",
          "origin or payment_review or proposed_links or upgrade_does or missing_isolation or refund_payment")
    # #589 supplies the real repository and disposable database fixture missing on BASE.
    with tempfile.TemporaryDirectory() as directory:
        lab = Path(directory)
        git(ROOT, "clone", "--quiet", "--no-checkout", "--shared", str(ROOT), directory)
        git(lab, "checkout", "--quiet", "--detach", LEDGER)
        (lab / "candidate_finance").symlink_to(root / "apps/api/src/modules/finance_control", target_is_directory=True)
        shutil.copyfile(root / "tests/modules/refund/ledger_probe.py", lab / "ledger_probe.py")
        shutil.copyfile(root / "database/proposals/ux-v5/refund/lifecycle.sql", lab / "refund-lifecycle.sql")
        print("LEDGER lab", LEDGER, flush=True)
        check(lab, "ledger_probe.py")


def run(destination, options):
    root = destination.resolve()
    rebuild(root, baseline=options.baseline)
    if options.postgres:
        postgres(root)
    if options.test:
        if options.baseline:
            check(root, "--runxfail", "tests/modules/refund/test_ux5_refund_subflow_behavior.py")
        else:
            check(root, "tests/modules/refund")
            check(root, "tests/modules/finance_control")
            check(root, "tests/modules/aml_cft/test_ux5_refund_payment_eligibility.py",
                  "tests/modules/aml_cft/test_ux5_refund_payment_scope.py")
            check(root, "qa/test_ux_v5_refund.py", "qa/test_ux5_refund_cross.py", "qa/test_ux5_refund_earned.py",
                  "qa/test_ux_v4_finance.py", "-k", "refund or uc16")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--postgres", action="store_true")
    options = parser.parse_args()
    if options.baseline and options.postgres:
        parser.error("the PostgreSQL probe requires the candidate")
    if options.output:
        run(options.output, options)
    else:
        with tempfile.TemporaryDirectory() as directory:
            run(Path(directory) / "candidate", options)
