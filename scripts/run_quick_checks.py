#!/usr/bin/env python3
"""Find common mistakes in a pull request within minutes, before review.

Checks formatting, types, contracts, documents and the module tests that the changed paths
select: python scripts/run_quick_checks.py --base origin/dev

This never proves that a candidate may merge. The full check of ci.yml does, once per approved
version. The selection follows names and imports in the source, so it can miss an effect that
only the full check finds. A path this file cannot place selects every module test.
"""
from __future__ import annotations

import argparse
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic

from run_module_tests import module_suites

SOURCES = "apps/api/src/modules"
# These hold no input of tests/modules. A document is checked by validate_docs.py.
NO_MODULE_TESTS = (
    ".github/", "docs/", "tools/", "tests/diagnostics/", "tests/e2e/", "config/ci-check-policy.json",
    "scripts/run_quick_checks.py", "tests/test_run_quick_checks.py",
)
CI_CONTRACT = "tests/e2e/ux5_uat/test_ci_integration.py"
# Test suites outside tests/modules, with the paths that select them.
OTHER_TESTS = {
    "tests/test_run_quick_checks.py": (
        "scripts/run_quick_checks.py", "scripts/run_module_tests.py", "tests/test_run_quick_checks.py"),
    "tests/test_run_module_tests.py": ("scripts/run_module_tests.py", "tests/test_run_module_tests.py"),
    "tests/e2e/ux4_uat": ("tests/e2e/ux4_uat/",),
    CI_CONTRACT: (".github/workflows/ci.yml", "config/ci-check-policy.json", CI_CONTRACT),
    "mocks/test_server.py": ("mocks/",),
}


@dataclass
class Selection:
    modules: set[str] = field(default_factory=set)
    others: list[str] = field(default_factory=list)
    qa: bool = False
    everything: str = ""  # why every module test runs


def code(folder: Path) -> str:
    return "\n".join(
        path.read_text(encoding="utf-8", errors="replace") for path in sorted(folder.rglob("*"))
        if path.suffix in {".py", ".mjs", ".ts", ".tsx"} and "node_modules" not in path.parts)


def references(text: str) -> set[str]:
    """Return the module names that code names in a path or an import."""
    names = set(re.findall(r"\b(?:modules|features)[./]([a-z][a-z0-9_]*)", text))
    for line in re.findall(r"\bfrom modules import ([\w, ]+)", text):
        names.update(re.findall(r"\w+", line))
    return names


def dependents(name: str, graph: Mapping[str, set[str]]) -> set[str]:
    """Return the module and every module that imports it, directly or through others."""
    found, waiting = set(), {name}
    while waiting:
        found |= waiting
        waiting = {user for user, used in graph.items() if used & waiting} - found
    return found


def select(changed: Iterable[str]) -> Selection:
    """Choose tests for the changed paths, relative to the repository in the working directory."""
    result = Selection()
    tests = {name: code(Path("tests/modules", name)) for name in module_suites()}
    uses = {name: references(text) | {name} for name, text in tests.items()}
    shared = {name: set(re.findall(r"\btests[./]modules[./](\w+)", text)) | {name} for name, text in tests.items()}
    graph = {folder.name: references(code(folder)) for folder in Path(SOURCES).iterdir() if folder.is_dir()}
    for path in sorted(changed):
        result.others += [suite for suite, prefixes in OTHER_TESTS.items()
                          if path.startswith(prefixes) and suite not in result.others]
        source = re.match(r"(?:apps/api/src/modules|apps/admin/src/features)/([^/]+)/", path)
        suite = re.match(r"tests/modules/([^/]+)/", path)
        if suite and suite[1] in tests:
            result.modules |= {name for name in tests if suite[1] in shared[name]}
        elif path.startswith("qa/"):
            result.qa = True
        elif path.endswith(".md"):
            # Few documents are test input. Those tests name the directory.
            folder = path.rpartition("/")[0]
            result.modules |= {name for name, text in tests.items() if "/" in folder and folder in text}
        elif source:
            affected = dependents(source[1], graph)
            found = {name for name in tests if uses[name] & affected}
            result.modules |= found
            if not found:
                result.everything = result.everything or f"no module test names {source[1]}"
        elif not path.startswith(NO_MODULE_TESTS):
            result.everything = result.everything or f"{path} is shared or cannot be placed"
    if result.everything:
        result.modules = set(tests)
    return result


def changed_paths(base: str) -> list[str] | None:
    """Return the paths changed since the branch left ``base``, or None if that is unknown."""
    done = subprocess.run(["git", "diff", "--name-only", "--no-renames", "-z", f"{base}...HEAD"],
                          capture_output=True, text=True)
    if done.returncode != 0:
        print(done.stderr.strip(), file=sys.stderr)
        return None
    return [path for path in done.stdout.split("\0") if path]


def commands(base: str) -> list[list[str]]:
    python = sys.executable
    changed = changed_paths(base)
    if changed is None:
        chosen = Selection(set(module_suites()), everything=f"cannot compare with {base}")
    else:
        chosen = select(changed)
        print(f"{len(changed)} changed paths")
    print(f"module tests: {', '.join(sorted(chosen.modules)) or 'none'}"
          + (f" (all: {chosen.everything})" if chosen.everything else ""))
    steps = [
        ["git", "diff", "--check", f"{base}...HEAD"] if changed is not None
        else ["git", "show", "--format=", "--check", "HEAD"],
        *([python, f"scripts/{name}.py"] for name in (
            "check_public_repository", "validate_docs", "validate_contracts", "validate_sql")),
        [python, "-m", "longhao_platform.main", "--check"],
        ["npm", "run", "typecheck", "--prefix", "apps/admin"],
        *([python, "-m", "pytest", "-q", "--tb=short", suite] for suite in chosen.others),
    ]
    extra = ["qa"] if chosen.qa else []
    if chosen.modules:
        steps.append([python, "scripts/run_module_tests.py", "--modules", ",".join(sorted(chosen.modules)), *extra])
    elif extra:
        steps.append([python, "-m", "pytest", "-q", "--tb=short", *extra])
    return steps


def main(args: Sequence[str] = ()) -> int:
    parser = argparse.ArgumentParser(description="Run the quick check of a pull request")
    parser.add_argument("--base", required=True, help="branch the pull request targets, such as origin/dev")
    parser.add_argument("--list", action="store_true", help="print the commands without running them")
    options = parser.parse_args(args)
    env = {**os.environ, "PYTHONPATH": ".:apps/api/src"}
    failed = []
    for command in commands(options.base):
        shown = " ".join(Path(part).name if part == sys.executable else part for part in command)
        print(f"$ {shown}", flush=True)
        if options.list:
            continue
        started = monotonic()
        # Keep going: one run should list every problem.
        code = subprocess.run(command, env=env).returncode
        print(f"exit={code} seconds={monotonic() - started:.1f}", flush=True)
        if code:
            failed.append(shown)
    for shown in failed:
        print(f"::error::Quick check failed: {shown}")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
