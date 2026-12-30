#!/usr/bin/env python3
"""Run every orchestrator test, several processes at a time.

One process needs far longer than the pre-merge check and a release activation
may take. This finds the same tests as ``python3 -m unittest discover -s . -p
"test_*.py"``, shares them out, and fails unless each of them ran exactly once.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import itertools
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

# Small enough that one slow group does not decide how long the whole run takes.
GROUP_SIZE = 8
PATTERN = "test_*.py"


def discover(root: Path) -> list[str]:
    def walk(suite: unittest.TestSuite):
        for item in suite:
            if isinstance(item, unittest.TestSuite):
                yield from walk(item)
            elif type(item).__module__ == "unittest.loader":
                raise SystemExit(f"cannot load {item.id()}:\n{getattr(item, '_exception', '')}")
            else:
                yield item.id()

    os.chdir(root)
    return list(walk(unittest.TestLoader().discover(".", pattern=PATTERN)))


def groups(ids: list[str], size: int = GROUP_SIZE) -> list[list[str]]:
    """Neighbours of one class stay together, so its shared set-up is not repeated for every test."""
    shared = []
    for _, tests in itertools.groupby(ids, key=lambda test: test.rpartition(".")[0]):
        tests = list(tests)
        shared.extend(tests[at:at + size] for at in range(0, len(tests), size))
    return shared


def run_selected(tests: list[str]) -> int:
    seen = []

    class Result(unittest.TextTestResult):
        def startTest(self, test):
            seen.append(test.id())
            super().startTest(test)

    suite = unittest.TestLoader().loadTestsFromNames(tests)
    result = unittest.TextTestRunner(resultclass=Result).run(suite)
    if seen != tests:
        print(f"Expected {tests}, ran {seen}", file=sys.stderr)
    print(f"\nGROUP {result.testsRun} {len(result.skipped)}", file=sys.stderr)
    return int(seen != tests or not result.wasSuccessful() or bool(result.skipped))


def run_group(root: Path, tests: list[str]) -> tuple[int, int, int, str]:
    done = subprocess.run(
        [sys.executable, __file__, "--root", str(root), "--group", *tests],
        cwd=root, capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )
    report = re.search(r"^GROUP (\d+) (\d+)$", done.stderr, re.M)
    if not report:
        return 1, 0, 0, f"No result for {tests}\n{done.stderr}"
    return done.returncode, int(report[1]), int(report[2]), done.stderr


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=max(1, min(6, (os.cpu_count() or 2) // 2 + 1)))
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--group", nargs="+", help=argparse.SUPPRESS)
    args = parser.parse_args()
    root, started = args.root.resolve(), time.monotonic()
    sys.path[0] = str(root)  # As in the processes below. The scripts beside this file are no test modules.
    if args.group:
        return run_selected(args.group)
    ids = discover(root)
    if not ids or len(ids) != len(set(ids)):
        raise SystemExit(f"found {len(ids)} tests, {len(set(ids))} different ones")
    batches = groups(ids)
    ran, skipped, failed = 0, 0, []
    with concurrent.futures.ThreadPoolExecutor(max(1, args.jobs)) as pool:
        results = pool.map(lambda tests: run_group(root, tests), batches)
        for tests, (code, count, left_out, output) in zip(batches, results, strict=True):
            ran, skipped = ran + count, skipped + left_out
            if code or count != len(tests):
                failed.append(output)
    for output in failed:
        print(output, file=sys.stderr)
    print(f"Ran {ran} tests in {time.monotonic() - started:.3f}s", file=sys.stderr)
    if ran != len(ids):
        print(f"FAILED ({len(ids)} tests were found, {ran} ran)", file=sys.stderr)
        return 1
    print(f"{'FAILED' if failed else 'OK'} (skipped={skipped})", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
