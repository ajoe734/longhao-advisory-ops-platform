"""Offline version and evidence checks for UX4-UAT-F10-VALIDATION, PR #118 only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TOOLS = ("capture.mjs", "verify.py", "test_verify.py", "README.md")
PRODUCT = {
    "pr": 118,
    "candidate": "40f41eb95c88e604cfabe4bcc05daa837fb7dbdd",
    "merge": "07b2ba8bffa8e5efe04810bde2725233ae4b5d59",
    "parent": "023a7f0279880436335ec121d4e6e81297397553",
    "base": "35c14c1d2a38e59d2cd08e549b6ef04e1e72f00d",
    "candidate_tree": "ce811b041b721f1d72b17cb74739f2453036f40a",
    "tree": "58257732ed82db9c00c9a0984511593da5a1c9e9",
}
CHANGES = {
    "apps/admin/src/features/subscriptions/Checkout.tsx",
    "apps/admin/src/screens/common.tsx",
    "apps/admin/tests/subscriptions.mjs",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def git(repo, *args):
    result = subprocess.run(["git", "--no-replace-objects", *args], cwd=repo, timeout=90,
                            env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL=""),
                            capture_output=True)
    require(result.returncode == 0, f"missing or invalid local Git objects ({args[0]})")
    return result.stdout.decode("utf-8").rstrip("\n")


def check_history(repo, pins):
    """Pins come from this tool, never from the receipt or the command line."""
    c, m, p, b = (pins[k] for k in ("candidate", "merge", "parent", "base"))
    history = git(repo, "rev-list", "--first-parent", "refs/remotes/origin/dev").splitlines()
    require(m in history and c not in history and b in history[history.index(m) + 1:], "wrong dev history")
    require(git(repo, "show", "-s", "--format=%P", m) == p, "wrong squash parent")
    require(git(repo, "show", "-s", "--format=%s", m).endswith(f" (#{pins['pr']})"), "wrong PR")
    require(git(repo, "merge-base", "--all", c, p) == b, "wrong candidate base")
    for rev, key in ((m, "tree"), (c, "candidate_tree")):
        require(git(repo, "rev-parse", rev + "^{tree}") == pins[key], "wrong tree")

    # #116 and #117 landed on dev after B. Compare both complete transitions,
    # including old/new blob IDs and modes, without path filters or text conversion.
    diff = ("diff-tree", "-r", "-z", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff")
    delta = git(repo, *diff, p, m)
    require(delta == git(repo, *diff, b, c) and set(delta.split("\0")[1::2]) == CHANGES,
            "unexpected integration delta")
    for path in CHANGES:
        for rev in (c, m):
            require(git(repo, "cat-file", "-t", f"{rev}:{path}") == "blob", "missing change")


def verify_binding(repo=ROOT):
    check_history(repo, PRODUCT)
    return PRODUCT.copy()


def tool_revision(expected):
    head = git(ROOT, "rev-parse", "HEAD")
    require(head == expected, "use the full trusted tool SHA at HEAD")
    for name in TOOLS:
        path = HERE / name
        require(not path.is_symlink() and git(ROOT, "hash-object", "--no-filters", str(path)) ==
                git(ROOT, "rev-parse", f"{head}:{path.relative_to(ROOT).as_posix()}"),
                f"tool differs from HEAD: {name}")
    return head


def export_product(dest):
    """Export only the pinned product into a fresh directory, never the tool checkout."""
    sha = verify_binding()["merge"]
    dest.mkdir()
    archive = dest / "product.zip"
    git(ROOT, "archive", "--format=zip", "-o", str(archive), sha)
    with zipfile.ZipFile(archive) as source:
        require(source.comment == sha.encode(), "wrong product archive")
        source.extractall(dest)
    archive.unlink()
    expected = set()
    for row in git(ROOT, "ls-tree", "-rz", sha).rstrip("\0").split("\0"):
        entry, name = row.split("\t", 1)
        mode, kind, oid = entry.split()
        require(kind == "blob" and mode in ("100644", "100755"), "unexpected tree entry")
        data = (dest / name).read_bytes()
        require(hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == oid, "wrong blob")
        expected.add(name)
    require(expected == {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()},
            "incomplete or mixed product")
    return len(expected)
