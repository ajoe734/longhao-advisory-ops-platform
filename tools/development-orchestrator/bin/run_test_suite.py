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


def run_group(root: Path, tests: list[str]) -> tuple[int, int, int, str]:
    done = subprocess.run(
        [sys.executable, "-m", "unittest", *tests],
        cwd=root, capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )
    ran = re.findall(r"^Ran (\d+) tests? in ", done.stderr, re.M)
    skipped = re.findall(r"^OK \(.*?skipped=(\d+)|^FAILED \(.*?skipped=(\d+)", done.stderr, re.M)
    return done.returncode, int(ran[-1]) if ran else 0, sum(int(a or b) for a, b in skipped[-1:]), done.stderr


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=max(1, min(6, (os.cpu_count() or 2) // 2 + 1)))
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    root, started = args.root.resolve(), time.monotonic()
    sys.path[0] = str(root)  # As in the processes below. The scripts beside this file are no test modules.
    ids = discover(root)
    if not ids or len(ids) != len(set(ids)):
        raise SystemExit(f"found {len(ids)} tests, {len(set(ids))} different ones")
    ran, skipped, failed = 0, 0, []
    with concurrent.futures.ThreadPoolExecutor(max(1, args.jobs)) as pool:
        for tests, (code, count, left_out, output) in zip(
            groups(ids), pool.map(lambda tests: run_group(root, tests), groups(ids))
        ):
            ran, skipped = ran + count, skipped + left_out
            if code or count != len(tests):
                failed.append(output)
    for output in failed:
        print(output, file=sys.stderr)
    print(f"Ran {ran} tests in {time.monotonic() - started:.3f}s", file=sys.stderr)
    if ran != len(ids):
        print(f"FAILED ({len(ids)} tests were found, {ran} ran)", file=sys.stderr)
        return 1
    print("FAILED" if failed else f"OK (skipped={skipped})", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
