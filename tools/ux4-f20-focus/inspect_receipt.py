"""Offline PR #117 provenance and Windows F20 evidence checks."""
import argparse
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TOOL_FILES = ("run_windows.py", "browser.mjs", "inspect_receipt.py", "test_runner.py", "README.md")
SCHEMA = "UX4-F20-FOCUS-DEV/2"
PRODUCT = {
    "pr": 117,
    "merge": "023a7f0279880436335ec121d4e6e81297397553",
    "candidate": "40673a961a5fb30d9df5776b551086196196a374",
    "parent": "d44e65115c1b8bce95a7e29d28cd7534896c75b9",
    "base": "35c14c1d2a38e59d2cd08e549b6ef04e1e72f00d",
    "tree": "e3d5c72ffaf12fcceffd01af451ec094bb707750",
    "candidate_tree": "d314e1eaadb8fa663bc4e2464708574986328006",
}
CHANGES = ["apps/admin/src/features/recovery/RecoveryWorkbench.tsx",
           "apps/admin/tests/recovery-return-focus.mjs"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def git(repo, *args):
    # No replacement commits or implicit fetches from partial clones.
    result = subprocess.run(["git", "--no-replace-objects", *args], cwd=repo,
                            env=dict(os.environ, GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1"),
                            capture_output=True, timeout=90)
    require(result.returncode == 0, f"missing or invalid local Git history ({args[0]})")
    return result.stdout.decode("utf-8").strip()


def verify_binding(repo=ROOT, product=PRODUCT):
    require(product == PRODUCT, "wrong PR, commit, tree or parent")
    merge, candidate, parent, base = (product[k] for k in ("merge", "candidate", "parent", "base"))
    for sha in (merge, candidate, parent, base):
        require(git(repo, "cat-file", "-t", sha) == "commit", f"missing commit {sha}")
    history = git(repo, "rev-list", "--first-parent", "refs/remotes/origin/dev").splitlines()
    require(merge in history and candidate not in history, "wrong dev history")
    require(git(repo, "show", "-s", "--format=%P", merge) == parent and
            git(repo, "show", "-s", "--format=%s", merge).endswith(" (#117)") and
            git(repo, "merge-base", candidate, parent) == base, "wrong squash ancestry")
    for sha, tree in ((merge, product["tree"]), (candidate, product["candidate_tree"])):
        require(git(repo, "rev-parse", sha + "^{tree}") == tree, "wrong tree")
    # #116 landed between the branch point and the squash. Compare the entire
    # delta (including old/new blob IDs and modes), not a hand-picked subset.
    diff = ("diff", "--no-ext-diff", "--no-renames", "--raw", "--no-abbrev")
    delta = git(repo, *diff, parent, merge)
    require(delta == git(repo, *diff, base, candidate) and
            [line.split("\t")[-1] for line in delta.splitlines()] == CHANGES, "wrong #117 delta")
    for path in CHANGES:
        for sha in (candidate, merge):
            require(git(repo, "cat-file", "-t", f"{sha}:{path}") == "blob", "missing product blob")
    return dict(product)


def tool_revision():
    sha = git(ROOT, "rev-parse", "HEAD")
    for name in TOOL_FILES:
        path = HERE / name
        require(not path.is_symlink() and git(ROOT, "hash-object", "--no-filters", str(path)) ==
                git(ROOT, "rev-parse", f"{sha}:{path.relative_to(ROOT).as_posix()}"),
                f"uncommitted tool: {name}")
    return sha
