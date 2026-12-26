"""Run every tests/modules/* directory in its own pytest process, one process per group.

On Linux development hosts all worktrees share half the available cores (at least one).
GitHub Actions uses all cores. Explicit jobs sets an independent per-run limit.

Directories given as arguments run alongside them: python scripts/run_module_tests.py qa
``--modules a,b`` runs only those directories. Only the quick check uses it, before review.

Test file names repeat across modules, so the directories cannot share a process. The list
comes from the file system: a new directory is picked up without editing this file. A group
passes only if pytest exits 0 and leaves a JUnit result with at least one test. A group that
fails, crashes or leaves no result fails the run and is named at the end.
"""
from __future__ import annotations

import argparse
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import xml.etree.ElementTree as ET

# Seconds on a hosted runner (run 51785752648). Only the start order uses them, so that a slow
# directory does not start last and run on alone. A missing or outdated entry costs time only.
SECONDS = {
    "qa": 682, "people": 396, "member_portfolio": 382, "decision": 339, "matching": 316, "audit": 310,
    "compliance": 288, "analytics": 229, "recovery": 201, "aml_cft": 192, "customer_identity_application": 181,
    "legendflow_delivery": 179, "service_cases": 119, "catalog": 109, "refund": 103, "ownership_pool": 99,
    "ux5_subscription": 65, "pantheon_intake": 61, "publication": 60, "research": 59, "pricing": 56,
    "report_signature": 56, "bonus": 53, "agora_review": 45, "payables": 30,
}

# customer_identity_application builds apps/admin/dist and qa checks more once that exists. Keep
# qa ahead, so that it never sees a build, finished or half written.
AFTER = {"customer_identity_application": "qa"}


@dataclass(frozen=True)
class Group:
    name: str
    targets: tuple[str, ...]
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class Result:
    group: Group
    returncode: int
    seconds: float
    output: str
    xml: Path


def cores() -> int:
    return len(os.sched_getaffinity(0))


# Linux abstract Unix socket names are exclusive within the host network namespace.
# No listener, filesystem entry or stale lock cleanup is needed.
_SLOT_PREFIX = b"\0run_module_tests.py.slot."


@contextmanager
def _slot(name: str, limit: int | None) -> Iterator[tuple[int, ...]]:
    if limit is None:
        yield ()
        return
    announced = False
    while True:
        for index in range(limit):
            with socket.socket(socket.AF_UNIX) as lock:
                try:
                    lock.bind(_SLOT_PREFIX + str(index).encode())
                except OSError as exc:
                    if exc.errno != errno.EADDRINUSE:
                        raise
                    continue
                # pytest must retain the lock even if the runner is killed mid-test.
                yield (lock.fileno(),)
                return
        if not announced:
            print(f"waiting for shared pytest slot: {name}", flush=True)
            announced = True
        sleep(0.1)


def _run(group: Group, folder: Path, env: Mapping[str, str] | None, limit: int | None) -> Result:
    xml, log = folder / f"{group.name}.xml", folder / f"{group.name}.log"
    with _slot(group.name, limit) as fds, log.open("wb") as output:
        print(f"start {group.name}", flush=True)
        started = monotonic()
        code = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *group.options,
             f"--junitxml={xml}", *group.targets],
            stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, env=env, pass_fds=fds,
        ).returncode
        seconds = monotonic() - started
        print(f"end {group.name} exit={code} seconds={seconds:.1f}", flush=True)
    return Result(group, code, seconds, log.read_text(encoding="utf-8", errors="replace"), xml)


def run_groups(
    groups: Sequence[Group], folder: Path, *, jobs: int | None = None, after: Mapping[str, str] | None = None,
    env: Mapping[str, str] | None = None,
) -> list[Result]:
    """Run the groups, longest first, and return their results in the given order.

    ``after`` maps a group to the one that must have ended, passed or not, before it starts.
    """
    available = cores()
    shared = jobs is None and os.environ.get("GITHUB_ACTIONS") != "true"
    limit = max(1, available // 2) if shared else None
    jobs, after = jobs or limit or available, after or {}
    print(f"{len(groups)} groups, {jobs} at a time, {available} cores", flush=True)
    waiting = sorted(groups, key=lambda group: -SECONDS.get(group.name, 0))
    running, results = {}, {}
    with ThreadPoolExecutor(jobs) as pool:
        while waiting or running:
            unfinished = {group.name for group in (*waiting, *running.values())}
            ready = [group for group in waiting if after.get(group.name) not in unfinished]
            assert ready or running, f"groups wait for each other: {sorted(unfinished)}"
            for group in ready[:jobs - len(running)]:
                waiting.remove(group)
                running[pool.submit(_run, group, folder, env, limit)] = group
            for future in wait(running, return_when=FIRST_COMPLETED).done:
                results[running.pop(future).name] = future.result()
    return [results[group.name] for group in groups]


def counts(xml: Path) -> dict[str, int] | None:
    """Return the test counts, or None if pytest did not finish writing its result."""
    try:
        cases = ET.parse(xml).getroot().findall(".//testcase")
    except (OSError, ET.ParseError):
        return None
    found = dict.fromkeys(("tests", "passed", "xfailed", "skipped", "failed"), 0)
    for case in cases:
        skipped = case.find("skipped")
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = "failed"
        elif skipped is not None:
            outcome = "xfailed" if skipped.get("type") == "pytest.xfail" else "skipped"
        else:
            outcome = "passed"
        found["tests"] += 1
        found[outcome] += 1
    return found


def module_suites() -> list[str]:
    return sorted(path.name for path in Path("tests/modules").iterdir() if path.is_dir() and path.name[0] != ".")


def main(args: Sequence[str] = ()) -> int:
    parser = argparse.ArgumentParser(description="Run the module test directories")
    parser.add_argument("--modules", help="comma-separated names; the default is every directory")
    parser.add_argument("extra", nargs="*", help="further test directories")
    options = parser.parse_args(args)
    suites, extra = module_suites(), options.extra
    if options.modules is not None:
        wanted = options.modules.split(",")
        if unknown := sorted(set(wanted) - set(suites)):
            print(f"no such directories in tests/modules: {unknown}", file=sys.stderr)
            return 1
        suites = [name for name in suites if name in wanted]
    groups = [Group(name, (f"tests/modules/{name}/",)) for name in suites]
    if not groups:
        print("no directories in tests/modules", file=sys.stderr)
        return 1
    groups += [Group(Path(path).name, (path,)) for path in extra]
    assert len({group.name for group in groups}) == len(groups), "two directories share a name"
    with TemporaryDirectory(prefix="module-tests-") as folder:
        started = monotonic()
        results = run_groups(groups, Path(folder), after=AFTER)
        elapsed = monotonic() - started
        summary, failed = [], []
        for result in results:
            print(f"::group::{result.group.targets[0]}\n{result.output.rstrip()}\n::endgroup::", flush=True)
            found = counts(result.xml)
            shown = " ".join(f"{key}={value}" for key, value in found.items()) if found else "no result"
            summary.append(f"{result.group.name} exit={result.returncode} {shown} seconds={result.seconds:.1f}")
            if result.returncode != 0 or not found or not found["tests"] or found["failed"]:
                failed.append(summary[-1])
    print("\n".join(summary))
    print(f"{len(results)} groups, {sum(r.seconds for r in results):.0f} s of tests in {elapsed:.0f} s")
    for line in failed:
        print(f"::error::Module tests failed: {line}")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
