#!/usr/bin/env python3
"""Run from the candidate checkout with --base <ref> --candidate <ref>."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from run_module_tests import AFTER, Group, counts, run_groups

MODULES = Path("tests/modules")
PRODUCT = ("apps/api/src/modules/", "workers/tasks/", "apps/admin/src/features/")
SELF = {"scripts/run_quick_checks.py", "tests/test_run_quick_checks.py"}


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def resolve(ref: str) -> str:
    return git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()


def changes(base: str, candidate: str) -> tuple[str, str, list[str]]:
    head = resolve(candidate)
    if head != resolve("HEAD") or git("rev-parse", "--show-prefix").strip():
        raise ValueError("run at the root of the candidate checkout")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("tracked files differ from the candidate")
    ancestor = git("merge-base", "--all", resolve(base), head).decode().splitlines()
    if len(ancestor) != 1:
        raise ValueError("expected one merge base")
    # Disable rename detection so both endpoints appear, even with unusual filenames.
    raw = git("diff", "--no-renames", "--name-only", "-z", "--ignore-submodules=none",
              ancestor[0], head, "--")
    if not raw.endswith(b"\0") or not all(raw[:-1].split(b"\0")):
        raise ValueError("empty or incomplete changed path list")
    return ancestor[0], head, [os.fsdecode(path) for path in raw[:-1].split(b"\0")]


def select(paths: list[str], suites: set[str]) -> tuple[set[str], str]:
    selected = set()
    for path in paths:
        if path in SELF or path.startswith("tools/development-orchestrator/"):
            continue
        # Even an exact name match is not a complete dependency map. For example
        # finance_control also feeds ux5_ledger, refund and other consumers.
        if path.startswith(PRODUCT):
            return suites, f"all (product dependencies unbounded for {path!r})"
        parts = Path(path).parts
        if (len(parts) != 4 or parts[:2] != MODULES.parts or parts[2] not in suites
                or not parts[3].startswith("test_") or not parts[3].endswith(".py")):
            return suites, f"all (shared or unknown path {path!r})"
        selected.add(parts[2])

    if not selected:
        return selected, "tooling only"
    # Some test modules provide fixtures to other suites (e.g. service_cases
    # to analytics). A cross-suite reference also makes transitive use possible.
    references = tuple(pattern.encode() for name in selected
                       for pattern in (f"tests.modules.{name}", f"tests/modules/{name}",
                                       f"from tests.modules import {name}"))
    for name in sorted(suites - selected):
        for file in (MODULES / name).rglob("*.py"):
            data = file.read_bytes()
            if any(pattern in data for pattern in references):
                return suites, f"all (shared tests referenced by {file})"
    return selected, "direct module tests"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--candidate", required=True)
    args = parser.parse_args()
    base, head, paths = changes(args.base, args.candidate)
    suites = {p.name for p in MODULES.iterdir() if p.is_dir() and not p.name.startswith(".")}
    if not suites:
        raise ValueError("no module suites")
    selected, reason = select(paths, suites)
    print(f"merge-base={base} candidate={head} changed={len(paths)}")
    print(f"reason={reason} selected={','.join(sorted(selected)) or 'none'} "
          f"skipped_groups={len(suites - selected)}", flush=True)

    failed = []
    checks = {
        "whitespace": ["git", "diff", "--check", base, head, "--"],
        "docs": [sys.executable, "scripts/validate_docs.py"],
        "contracts": [sys.executable, "scripts/validate_contracts.py"],
        "typecheck": ["npm", "run", "typecheck", "--prefix", "apps/admin"],
    }
    for name, command in checks.items():
        try:
            code = subprocess.run(command).returncode
            print(f"{name} exit={code}", flush=True)
            if code:
                failed.append(name)
        except OSError as exc:
            print(f"{name}: {exc}", file=sys.stderr)
            failed.append(name)

    groups = [Group(name, (f"{MODULES / name}/",)) for name in sorted(selected)]
    if groups:
        with TemporaryDirectory(prefix="quick-checks-") as folder:
            for result in run_groups(groups, Path(folder), after=AFTER):
                found = counts(result.xml)
                summary = " ".join(f"{k}={v}" for k, v in found.items()) if found else "no result"
                print(f"{result.group.name} exit={result.returncode} {summary}")
                if result.returncode or not found or not found["tests"] or found["failed"]:
                    print(result.output)
                    failed.append(result.group.name)
    if failed:
        print("failed: " + ", ".join(failed), file=sys.stderr)
    return int(bool(failed))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"quick checks failed: {error}")
