"""Reconstruct the isolated UC-16 tree. Never apply the proposal to the checkout."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
BASE = "423b9079a68d6175e3a73fc34d47acb5d93732ae"
PATCH = ROOT / "database/proposals/ux-v5/refund/refund-lifecycle.patch"


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args])


def rebuild(destination, *, baseline=False):
    # A fresh clone keeps the caller's index, HEAD and untracked files out of the result.
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=False)
    git(ROOT, "clone", "--quiet", "--no-checkout", "--shared", str(ROOT), str(destination))
    git(destination, "checkout", "--quiet", "--detach", BASE)
    if not baseline:
        git(destination, "apply", "--index", "--whitespace=error", str(PATCH))
        diff = git(destination, "-c", "diff.renames=false", "diff", "--cached",
                   "--full-index", "--binary", "--no-ext-diff", BASE)
        if diff != PATCH.read_bytes():
            raise ValueError("reconstructed diff differs from the complete proposal")
    git(destination, "diff", "--exit-code")
    tree = git(destination, "write-tree").decode().strip()
    print(destination, BASE, tree, "baseline" if baseline else hashlib.sha256(diff).hexdigest())
    return tree


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--baseline", action="store_true")
    options = parser.parse_args()
    if options.output:
        rebuild(options.output, baseline=options.baseline)
    else:
        with tempfile.TemporaryDirectory() as directory:
            rebuild(Path(directory) / "candidate", baseline=options.baseline)
