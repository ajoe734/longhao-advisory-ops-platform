#!/usr/bin/env python3
"""Run from the candidate checkout with --base <ref> --candidate <ref>."""
from __future__ import annotations

import argparse
import ast
from collections.abc import Iterator
from importlib.util import resolve_name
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


def imports(tree: ast.AST, package: str) -> Iterator[str]:
    """Yield absolute module candidates, including possible submodules of from-imports."""
    loaders = {"__import__", "import_module", "exec_module", "spec_from_file_location",
               "load_module", "exec", "eval", "run_path", "run_module", "importorskip"}
    for node in ast.walk(tree):
        if ((isinstance(node, ast.Name) and node.id in loaders)
                or (isinstance(node, ast.Attribute) and node.attr in loaders)):
            raise ValueError("dynamic import")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "runpy":
                    raise ValueError("dynamic loader access")
                if alias.name in {"tests", "tests.modules"}:
                    raise ValueError("unbounded package access")
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            yield module
            for alias in node.names:
                if (alias.name in loaders or alias.name == "*"
                        or (module == "tests" and alias.name == "modules")):
                    raise ValueError("unbounded import")
                yield f"{module}.{alias.name}"


def uncertain_namespace(tree: ast.AST) -> bool:
    """Plugins can import arbitrary helpers and sys.path can change any import root."""
    sys_names = {"sys"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            sys_names.update(a.asname or a.name for a in node.names if a.name == "sys")
        elif isinstance(node, ast.ImportFrom) and node.module == "sys":
            if any(a.name == "path" for a in node.names):
                return True
        # Even a literal plugin name may refer to a helper outside the suite tree.
        if isinstance(node, ast.Name) and node.id == "pytest_plugins":
            return True
        if isinstance(node, ast.alias) and (node.asname or node.name) == "pytest_plugins":
            return True
    return any(isinstance(node, ast.Attribute) and node.attr == "path"
               and isinstance(node.value, ast.Name) and node.value.id in sys_names
               for node in ast.walk(tree))


def shared_reference(selected: set[str], suites: set[str]) -> Path | None:
    # Any edge into a changed suite from outside it warrants all groups. Follow
    # local helpers and package initializers too, even outside tests/modules.
    pending = list(MODULES.rglob("*.py"))
    for entry in (Path("conftest.py"), Path("tests/conftest.py"), Path("tests/__init__.py")):
        if entry.is_file():
            pending.append(entry)
    seen = set()
    fixtures = tuple(f"tests/modules/{name}" for name in selected)
    while pending:
        file = pending.pop()
        if file in seen:
            continue
        seen.add(file)
        owner = file.parts[2] if file.is_relative_to(MODULES) else None
        try:
            tree = ast.parse(file.read_bytes(), filename=str(file))
            if owner not in selected and uncertain_namespace(tree):
                return file
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
                    value = os.fsdecode(node.value).replace("\\", "/")
                    # Pytest plugins can also be named by a dotted module string.
                    if owner not in selected and any(path in value.replace(".", "/") for path in fixtures):
                        return file
            for name in imports(tree, ".".join(file.parent.parts)):
                parts = name.split(".")
                if parts[0] in selected and owner not in selected:
                    return file  # A suite root is on the import path.
                if parts[:2] == ["tests", "modules"] and len(parts) > 2:
                    if parts[2] in selected and owner not in selected:
                        return file
                    if parts[2] not in suites and not (MODULES / (parts[2] + ".py")).is_file():
                        return file  # Unknown export or missing suite.
                path = Path(*parts)
                source = path.with_suffix(".py")
                if source.is_file():
                    pending.append(source)
                for directory in (path, *path.parents):
                    init = directory / "__init__.py"
                    if init.is_file():
                        pending.append(init)
        except (ImportError, OSError, SyntaxError, ValueError, RecursionError):
            return file
    return None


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
    source = shared_reference(selected, suites)
    if source:
        return suites, f"all (shared tests or uncertain dependencies in {source})"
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
