"""One allowlisted, session-local record for the two hosted PostgreSQL tests."""
import json
import os
from pathlib import Path
import re
import subprocess

import pytest

DIRECTORY = Path(__file__).resolve().parent
NODES = (
    "tests/modules/audit/test_ux5_persistence_recovery.py::test_postgres_restart_and_transactions",
    "tests/modules/audit/test_ux5_population_schema.py::test_hosted_forced_rls",
)
PHASES = ("setup", "call", "teardown")


def github_value(key, pattern=r"[1-9][0-9]*"):
    value = os.getenv(key, "")
    return value if re.fullmatch(pattern, value) else None


def revisions():
    # ci.yml contracts-and-documentation fetches full history. For pull_request,
    # the second parent of the GitHub test merge identifies the submitted head.
    try:
        commits = subprocess.check_output(
            ["git", "log", "-1", "--format=%H %P", "HEAD"], cwd=DIRECTORY,
            stderr=subprocess.DEVNULL, text=True, timeout=10,
        ).split()
    except (OSError, subprocess.SubprocessError):
        return None, None
    if not commits or not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in commits):
        return None, None
    candidate = None
    if os.getenv("GITHUB_EVENT_NAME") == "pull_request" and len(commits) == 3:
        candidate = commits[2]
    return commits[0], candidate


class PersistenceReceipt:
    def __init__(self, config):
        self.cases = {node: dict.fromkeys(PHASES) for node in NODES}
        self.hosted = os.getenv("GITHUB_ACTIONS") == "true"
        self.directory = any(
            (config.invocation_params.dir / arg).resolve() == DIRECTORY for arg in config.args
        )
        options = config.option
        self.filtered = any((options.keyword, options.markexpr, options.collectonly,
                             options.deselect, options.ignore, options.ignore_glob, getattr(options, "lf", False)))
        self.checkout, self.candidate = revisions()
        self.github_sha = github_value("GITHUB_SHA", r"[0-9a-f]{40}")
        self.run_id = github_value("GITHUB_RUN_ID")
        self.attempt = github_value("GITHUB_RUN_ATTEMPT")
        self.pull_request = os.getenv("GITHUB_EVENT_NAME") == "pull_request"

    def pytest_deselected(self, items):
        if items:
            self.filtered = True

    def pytest_runtest_logreport(self, report):
        case = self.cases.get(report.nodeid)
        if case is None or report.when not in PHASES:
            return
        # Never let a retry overwrite an earlier failure, or count XPASS as proof.
        outcome = report.outcome
        if (case[report.when] is not None or outcome not in ("passed", "failed", "skipped")
                or (report.passed and hasattr(report, "wasxfail"))):
            outcome = "failed"
        case[report.when] = outcome

    def pytest_sessionfinish(self, session, exitstatus):
        full = self.directory and not self.filtered
        result = "observed"
        if self.hosted and self.directory:
            bound = (self.checkout and self.checkout == self.github_sha and self.run_id
                     and self.attempt and (not self.pull_request or self.candidate))
            passed = all(value == "passed" for case in self.cases.values() for value in case.values())
            if full and bound and passed and exitstatus == pytest.ExitCode.OK:
                result = "passed"
            else:
                result = "failed"
                if exitstatus == pytest.ExitCode.OK:
                    session.exitstatus = pytest.ExitCode.TESTS_FAILED

        receipt = {
            "scope": "audit_directory" if full else "targeted",
            "hosted": self.hosted, "checkout": self.checkout, "candidate_sha": self.candidate,
            "github_sha": self.github_sha, "run_id": self.run_id, "attempt": self.attempt,
            "cases": self.cases, "result": result,
        }
        line = "AUDIT_PG_RECEIPT " + json.dumps(receipt, separators=(",", ":"))
        terminal = session.config.pluginmanager.get_plugin("terminalreporter")
        if terminal:
            terminal.write_line("")
            terminal.write_line(line)
        else:
            print(line)
