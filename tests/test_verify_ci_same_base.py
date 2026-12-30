"""Run the same-base verifier against a small real repository and generated hosted originals, offline."""
from collections import Counter
import functools
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import verify_ci_same_base as same_base

FORK = "github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name != github.repository"
TARGETS = ["tests/modules/audit/test_store.py", "tests/modules/people/test_store.py"]
CASES = {"refund": ["S16.2", "E2E-05"], "diagnostics": ["S00.2"]}
MATRIX = [("ubuntu-latest", "chrome", "refund"), ("windows-latest", "msedge", "refund"),
          ("ubuntu-latest", "chrome", "diagnostics")]
JOBS = {
    "contracts-and-documentation": {"steps": [
        {"uses": "actions/checkout@v4"},
        {"run": "python -m pytest -q mocks/test_server.py"},
        {"name": "Module test suites", "run": "nproc\npython scripts/run_module_tests.py qa\n"}]},
    "ux5-uat": {"steps": [
        {"name": "Require a same-repository candidate for the hosted fixture", "if": FORK, "run": "exit 1"},
        {"name": "Pair", "run": 'trap \'echo "$?" > "$out/pair.exit"\' EXIT\n'},
        {"name": "Audit", "run": 'trap \'echo "$?" > "$out/audit.exit"\' EXIT\n'
                                 'args=("$out/audit" --case S20.1 --channel chrome)\n'},
        {"name": "Offline", "run": "python3 -m pytest -q tests/e2e/ux5_uat --tb=short\n"},
        {"name": "Node", "run": "node --test\n"}]},
    "ux5-browser-evidence": {
        "strategy": {"matrix": {"include": [dict(zip(("os", "channel", "suite"), row)) for row in MATRIX]}},
        "steps": [{"name": "Require same-repository candidate", "if": FORK, "run": "exit 1"},
                  {"name": "Capture", "run": f"cases = {json.dumps(CASES)}[suite_name]\n"}]},
    "database-runtime-and-isolation": {"steps": [
        {"name": "PG16", "id": "pg16-module-storage", "run": f"TARGETS = {json.dumps(TARGETS)}\n"}]},
}
CONTRACTS, UAT, BROWSER, DATABASE = JOBS
BROWSERS = [f"{BROWSER} ({', '.join(row)})" for row in MATRIX]
FULL = [CONTRACTS, UAT, *BROWSERS, DATABASE]
WORKFLOW = {"name": "ci", "on": {"pull_request": "", "workflow_dispatch": ""}, "jobs": JOBS}
TESTS = {
    "mocks/test_server.py": "def test_server(): pass\n",
    "qa/test_qa.py": "def test_qa(): pass\n",
    "tests/e2e/ux5_uat/test_ci.py": "def test_ci(): pass\n",
    "tests/modules/audit/test_store.py": "import pytest\n@pytest.mark.parametrize('n', ['a', 'b::c'])\n"
                                         "def test_store(n): pass\n",
    "tests/modules/audit/test_gap.py": "import pytest\n@pytest.mark.xfail\ndef test_gap(): assert 0\n"
                                       "def test_known(): pass\n",
    "tests/modules/people/test_store.py": "class TestPeople:\n    def test_store(self): pass\n",
}
WRONG = "f" * 40
STAMP = "2026-12-28T06:58:16.8574428Z "


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def commit(root, files):
    for name, text in files.items():
        write(root / name, text)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "fixture")
    return git(root, "rev-parse", "HEAD")


def switched(workflow=WORKFLOW):
    jobs = {name: {"if": same_base.NOT_PULL_REQUEST, **job} for name, job in workflow["jobs"].items()}
    quick = {"if": "github.event_name == 'pull_request'", "steps": [{"run": "true"}]}
    return yaml.safe_dump({**workflow, "jobs": {"quick-checks": quick, **jobs}}, sort_keys=False)


SWITCH = {same_base.WORKFLOW: switched(), "docs/split.md": "after\n"}


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    """Base, the reviewed head on top of it, and the squash commit on a trunk that had moved on."""
    root = tmp_path_factory.mktemp("repo")
    git(root, "init", "-q")
    for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid"), ("commit.gpgsign", "false")):
        git(root, "config", key, value)
    base = commit(root, {**TESTS, same_base.WORKFLOW: yaml.safe_dump(WORKFLOW, sort_keys=False),
                         same_base.POLICY: json.dumps({"full_checks": FULL}), "docs/split.md": "before\n"})
    after = commit(root, SWITCH)
    git(root, "checkout", "-q", "--detach", base)
    commit(root, {"product.py": "unrelated = True\n"})
    switch = commit(root, SWITCH)
    return root, base, after, switch


def listing(sha):
    audit = [f"tests/modules/audit/test_store.py::test_store[{n}]" for n in ("a", "b::c")]
    people = ["tests/modules/people/test_store.py::TestPeople::test_store"]
    gap = [f"tests/modules/audit/test_gap.py::test_{n}" for n in ("gap", "known")]
    return {"sha": sha, "groups": {
        CONTRACTS: {"mocks/test_server.py": ["mocks/test_server.py::test_server"],
                    "tests/modules/audit/": gap + audit, "tests/modules/people/": people,
                    "qa": ["qa/test_qa.py::test_qa"]},
        UAT: {"tests/e2e/ux5_uat": ["tests/e2e/ux5_uat/test_ci.py::test_ci"]},
        DATABASE: {"pg16:audit": audit, "pg16:people": people}}}


def echo(command):
    # The runner prints the shell and environment before the output. "shell" starts like a skipped case.
    return ["##[group]Run " + command, f"\x1b[36;1m{command}\x1b[0m", "shell: /usr/bin/bash -e {0}", "env:",
            "  PYTHONUTF8: 1", "##[endgroup]"]


class Hosted:
    """One side as GitHub would return it. Tests change a file and verify again."""

    def __init__(self, folder, sha, run, quick):
        self.folder, self.sha, self.run = folder, sha, run
        rows = []
        for number, check in enumerate(FULL, run * 10):
            steps = [{"name": step.get("name") or "Run " + (step.get("uses") or step["run"]),
                      "conclusion": "skipped" if "if" in step else "success"}
                     for step in JOBS[check.split(" (")[0]]["steps"]]
            rows.append({"id": number, "name": check, "status": "completed", "conclusion": "success", "steps": [
                {"name": "Set up job", "conclusion": "success"}, *steps, {"name": "Complete job", "conclusion": "success"}]})
        if quick:
            rows.append({"id": run * 10 + 9, "name": "quick-checks", "status": "completed",
                         "conclusion": "skipped", "steps": []})
        for row in rows:
            row.update(run_id=run, run_attempt=1, head_sha=sha)
        self.ids = {row["name"]: row["id"] for row in rows}
        self.save("run.json", {"id": run, "run_attempt": 1, "head_sha": sha, "event": "workflow_dispatch",
                               "path": same_base.WORKFLOW, "status": "completed", "conclusion": "success"})
        self.save("jobs.json", {"total_count": len(rows), "jobs": rows})
        self.save("inventory.json", listing(sha))
        self.contracts()
        self.uat()
        for channel, suite in ((row[1], row[2]) for row in MATRIX):
            self.browser(channel, suite)
        self.database()

    def save(self, name, value):
        write(self.folder / name, json.dumps(value))

    def log(self, check, lines):
        head = ["[command]/usr/bin/git log -1 --format=%H", self.sha]
        write(self.folder / f"logs/{self.ids[check]}.log", "﻿" + "".join(STAMP + line + "\n" for line in head + lines))

    def artifact(self, name):
        return self.folder / "artifacts" / f"{name}-{self.run}-1"

    def contracts(self):
        self.log(CONTRACTS, [
            *echo("python -m pytest -q mocks/test_server.py"), ".        [100%]", "1 passed in 0.10s",
            *echo("nproc"), "##[group]tests/modules/audit/", "x.", "..PG 180007 printed by a test", "",
            "=== warnings summary ===", "...", "3 passed, 1 xfailed, 2 warnings in 1.00s (0:00:01)", "##[endgroup]",
            "##[group]tests/modules/people/", "u.       [100%]", "1 passed, 1 subtests passed in 0.10s", "##[endgroup]",
            "##[group]qa", ".        [100%]", "1 passed in 0.10s", "##[endgroup]",
            "audit exit=0 tests=4 passed=3 xfailed=1 skipped=0 failed=0 seconds=1.0",
            "people exit=0 tests=1 passed=1 xfailed=0 skipped=0 failed=0 seconds=0.1",
            "qa exit=0 tests=1 passed=1 xfailed=0 skipped=0 failed=0 seconds=0.1"])

    def receipt(self, folder, suffix, channel, wanted):
        binding = {"product_sha": self.sha, "tool_sha": self.sha, "run_id": f"ci-{self.run}-1-{suffix}",
                   "channel": channel}
        write(folder / "world.json", suffix)
        evidence = {"world.json": hashlib.sha256(suffix.encode()).hexdigest()}
        failing = "FAIL" in wanted.values()
        raw = json.dumps({"binding": binding, "exit_code": int(failing), "cases": [
            {"case_id": case, "result": result, "evidence": evidence, "run_id": binding["run_id"]}
            for case, result in wanted.items()] + [{"case_id": "S99.9", "result": "NOT_RUN", "evidence": {}}]})
        write(folder / "receipt.json", raw)
        return f"{'FAIL' if failing else 'PARTIAL'} receipt SHA256 {hashlib.sha256(raw.encode()).hexdigest()}"

    def uat(self):
        folder = self.artifact(UAT)
        write(folder / "revisions.txt", f"expected={self.sha}\ncheckout={self.sha}\n")
        for name in ("pair", "audit"):
            write(folder / f"{name}.exit", "0\n")
        receipts = [self.receipt(folder / path, path.split("/")[-1], "chrome", {case: result}) for path, case, result in
                    (("pair/positive", "S00.1", "PASS"), ("pair/negative", "S00.1", "FAIL"),
                     ("pair/recovery", "S21.2", "PASS"), ("audit", "S20.1", "PASS"))]
        self.log(UAT, [*receipts, *echo("python3 -m pytest -q tests/e2e/ux5_uat --tb=short"), ".   [100%]",
                       "1 passed in 0.10s", *echo("node --test"), "ok 1 - opens", "    ok 1 - nested", "# tests 2",
                       "# suites 0", "# pass 2", "# fail 0", "# cancelled 0", "# skipped 0", "# todo 0"])

    def browser(self, channel, suite):
        folder, run = self.artifact(f"ux5-{suite}-{channel}"), f"ci-{self.run}-1-{channel}-{suite}"
        line = self.receipt(folder / "capture", f"{channel}-{suite}", channel, dict.fromkeys(CASES[suite], "PASS"))
        write(folder / "commands.log", f"checkout {self.sha} expected {self.sha} {run}\n{line}\n"
                                       "run.py exit 0\nreceipt.py exit 0\n")
        self.log(next(check for check in BROWSERS if f"{channel}, {suite}" in check), ["done"])

    def database(self):
        folder = self.artifact("pg16-module-storage")
        versions = [f"{kind} server_version_num=160016 version=PostgreSQL 16.16" for kind in ("service", "initdb")]
        write(folder / "version.txt", "\n".join(versions) + "\n")
        case = '<testcase classname="tests.modules.{}" name="{}" />'
        for name, cases in (("audit", [case.format("audit.test_store", f"test_store[{n}]") for n in ("a", "b::c")]),
                            ("people", [case.format("people.test_store.TestPeople", "test_store")])):
            write(folder / f"{name}.xml", f"<testsuites><testsuite>{''.join(cases)}</testsuite></testsuites>")
        self.log(DATABASE, [*versions, *(
            f"PG16-JUNIT file={target} tests={n} executed={n} skipped=0 failures=0 errors=0"
            for target, n in zip(TARGETS, (2, 1))), "PG16-TOTAL files=2 executed=3 failed=False"])


@pytest.fixture
def hosted(repo, tmp_path):
    root, base, after, switch = repo
    sides = {"before": Hosted(tmp_path / "before", base, 11, False), "after": Hosted(tmp_path / "after", after, 22, True)}
    return sides, functools.partial(same_base.verify, root, tmp_path, base, after, switch)


def edit(path, old, new, count=1):
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new, count), encoding="utf-8")


def on_log(check, old, new):
    return lambda side: edit(side.folder / f"logs/{side.ids[check]}.log", old, new)


def on_artifact(name, file, old, new):
    return lambda side: edit(side.artifact(name) / file, old, new)


def on_run(**values):
    return lambda side: side.save("run.json", json.loads((side.folder / "run.json").read_text()) | values)


def on_job(check, **values):
    def change(side):
        reply = json.loads((side.folder / "jobs.json").read_text())
        next(row for row in reply["jobs"] if row["name"] == check).update(values)
        side.save("jobs.json", reply)
    return change


def on_jobs(change):
    def apply(side):
        reply = json.loads((side.folder / "jobs.json").read_text())
        change(reply["jobs"])
        side.save("jobs.json", {"total_count": len(reply["jobs"]), "jobs": reply["jobs"]})
    return apply


def on_step(name, **values):
    def change(rows):
        next(step for row in rows for step in row["steps"] if step["name"] == name).update(values)
    return on_jobs(change)


def on_receipt(name, folder, change):
    """Rewrite a receipt together with its recorded digest, so only the content is wrong."""
    def apply(side):
        path = side.artifact(name) / folder / "receipt.json"
        old = path.read_bytes()
        value = json.loads(old)
        change(value)
        path.write_text(json.dumps(value), encoding="utf-8")
        record = (side.folder / f"logs/{side.ids[UAT]}.log" if name == UAT else side.artifact(name) / "commands.log")
        edit(record, hashlib.sha256(old).hexdigest(), hashlib.sha256(path.read_bytes()).hexdigest())
    return apply


def on_pg(file, old, new):
    return on_artifact("pg16-module-storage", file, old, new)


def on_browser(name, file, old, new):
    return on_artifact(f"ux5-{name}", file, old, new)


def on_capture(name, change):
    return on_receipt(f"ux5-{name}", "capture", change)


def other_sha(change, *args):
    """Replace the side's own SHA, which is only known once the side exists."""
    return lambda side: change(*args, side.sha, WRONG)(side)


def together(*changes):
    return lambda side: [change(side) for change in changes]


def remove(path):
    def apply(side):
        found = side.folder / path.format(run=side.run, **{"uat": side.ids[UAT], "contracts": side.ids[CONTRACTS]})
        subprocess.run(["rm", "-r", str(found)], check=True)
    return apply


def test_identical_sides_match(hosted):
    _, verify = hosted
    report = verify()
    assert report["problems"] == [] and report["result"] == "MATCH"
    assert report["operational_acceptance"] == "NOT_RECORDED"
    assert [entry["path"] for entry in report["trees"]["files"]] == [same_base.WORKFLOW, "docs/split.md"]
    rows = {(row["job"], row["group"]): row["before"] for row in report["rows"]}
    # 4 contracts groups, the offline suite, node, 4 probes, 3 browser checks and 2 PG16 groups.
    assert len(rows) == len(report["rows"]) == 15
    audit = rows[CONTRACTS, "tests/modules/audit/"]
    assert [audit[key] for key in ("collected", "executed", "passed", "skipped", "xfailed")] == [4, 4, 3, 0, 1]
    assert rows[UAT, "pair/negative"]["expected_fail"] == 1
    assert "|否|" not in same_base.table(report) and "|未能比對|" not in same_base.table(report)


CHANGES = {
    # Wrong version or run
    "run tested another commit": (on_run(head_sha=WRONG), "run"),
    "pull request run": (on_run(event="pull_request"), "run"),
    "other workflow": (on_run(path=".github/workflows/other.yml"), "run"),
    "failed run": (on_run(conclusion="failure"), "run"),
    "unfinished run": (on_run(status="in_progress", conclusion=None), "run"),
    "retried run": (on_run(run_attempt=2), "run"),
    "job of another commit": (on_job(UAT, head_sha=WRONG), "jobs"),
    "job of another run": (on_job(UAT, run_id=33), "jobs"),
    "log of another checkout": (other_sha(on_log, DATABASE), DATABASE),
    "case list of another commit": (lambda side: edit(side.folder / "inventory.json", side.sha, WRONG), "tests/e2e"),
    "browser of another checkout": (other_sha(on_browser, "refund-msedge", "commands.log"), BROWSERS[1]),
    "receipt of another product": (on_capture("refund-chrome", lambda r: r["binding"].update(product_sha=WRONG)),
                                   BROWSERS[0]),
    "receipt without a version": (on_capture("refund-chrome", lambda r: r["binding"].pop("tool_sha")), BROWSERS[0]),
    "receipt of another run": (on_capture("diagnostics-chrome", lambda r: r["cases"][0].update(run_id="ci-1")),
                               BROWSERS[2]),
    "uat of another checkout": (other_sha(on_artifact, UAT, "revisions.txt"), "exits"),
    "PostgreSQL 18": (
        together(on_pg("version.txt", "=160016", "=180007"), on_log(DATABASE, "=160016", "=180007")), "pg16:audit"),
    "PG16 version of another job": (on_pg("version.txt", "16.16", "16.15"), "pg16:audit"),
    # Missing, renamed, repeated or unsuccessful work
    "job absent": (on_jobs(lambda rows: rows.pop(0)), "jobs"),
    "job renamed": (on_job(DATABASE, name="database"), "jobs"),
    "job repeated": (on_jobs(lambda rows: rows.append(dict(rows[0]))), "jobs"),
    "jobs on a second page": (
        lambda side: edit(side.folder / "jobs.json", '"total_count": ', '"total_count": 1'), "jobs"),
    **{f"job {state}": (on_job(CONTRACTS, conclusion=state), "jobs")
       for state in ("failure", "skipped", "neutral", "cancelled")},
    "job running": (on_job(CONTRACTS, status="in_progress", conclusion=None), "jobs"),
    "step skipped": (on_step("Module test suites", conclusion="skipped"), CONTRACTS),
    "step absent": (on_jobs(lambda rows: rows[0]["steps"].pop(2)), CONTRACTS),
    # pytest
    "module not run": (on_log(CONTRACTS, "##[group]tests/modules/people/", "##[group]other/"), "people"),
    "module counted twice": (on_log(CONTRACTS, "##[group]qa", "##[group]tests/modules/people/"), "people"),
    "case not run": (on_log(CONTRACTS, "x.\n", "x\n"), "audit"),
    "case not run anywhere": (
        together(on_log(CONTRACTS, "x.\n", "x\n"), on_log(CONTRACTS, "3 passed, 1", "2 passed, 1")),
        "3 reported"),
    "case failed": (
        together(on_log(CONTRACTS, "x.\n", "xF\n"), on_log(CONTRACTS, "3 passed, 1", "1 failed, 2 passed, 1")),
        "test_known"),
    "case unexpectedly passed": (
        together(on_log(CONTRACTS, "x.\n", "X.\n"), on_log(CONTRACTS, "1 xfailed", "1 xpassed")),
        "test_gap"),
    "runner reports failure": (on_log(CONTRACTS, "people exit=0", "people exit=1"), "people"),
    "runner reports other counts": (on_log(CONTRACTS, "audit exit=0 tests=4", "audit exit=0 tests=5"), "audit"),
    "offline suite absent": (on_log(UAT, "1 passed in 0.10s", ""), "tests/e2e/ux5_uat"),
    # node
    "node failure": (on_log(UAT, "    ok 1 - nested", "    not ok 1 - nested"), "node"),
    "node skip": (on_log(UAT, "ok 1 - opens", "ok 1 - opens # SKIP"), "node"),
    "node total differs": (on_log(UAT, "# tests 2", "# tests 3"), "node"),
    "node reported twice": (on_log(UAT, "ok 1 - opens", "ok 1 - opens\nok 1 - opens"), "node"),
    # PostgreSQL 16
    "PG16 case absent": (
        on_pg("audit.xml", '<testcase classname="tests.modules.audit.test_store" name="test_store[a]" />', ""),
        "pg16:audit"),
    "PG16 case replaced": (on_pg("audit.xml", "test_store[a]", "test_store[z]"), "pg16:audit"),
    "PG16 case skipped": (on_pg("people.xml", 'name="test_store" />', 'name="test_store"><skipped /></testcase>'),
                          "pg16:people"),
    "PG16 case failed": (on_pg("people.xml", 'name="test_store" />', 'name="test_store"><failure /></testcase>'),
                         "pg16:people"),
    "PG16 result cut off": (on_pg("people.xml", "</testsuites>", ""), "pg16:people"),
    "PG16 file absent": (on_log(DATABASE, f"PG16-JUNIT file={TARGETS[1]}", "other"), "pg16:people"),
    "PG16 total failed": (on_log(DATABASE, "failed=False", "failed=True"), "PG16 total"),
    "PG16 total differs": (on_log(DATABASE, "files=2", "files=1"), "PG16 total"),
    # Browser receipts
    "browser command failed": (
        on_browser("refund-chrome", "commands.log", "receipt.py exit 0", "receipt.py exit 1"), BROWSERS[0]),
    "browser not verified": (on_browser("refund-chrome", "commands.log", "receipt.py exit 0", ""), BROWSERS[0]),
    "browser case not run": (
        on_capture("refund-msedge", lambda r: r["cases"][0].update(result="NOT_RUN")), BROWSERS[1]),
    "browser case failed": (on_capture("refund-msedge", lambda r: r["cases"][0].update(result="FAIL")), BROWSERS[1]),
    "browser case repeated": (on_capture("refund-msedge", lambda r: r["cases"].append(r["cases"][0])), BROWSERS[1]),
    "receipt altered": (on_browser("refund-msedge", "capture/receipt.json", "S99.9", "S99.8"), BROWSERS[1]),
    "screenshot altered": (on_browser("refund-msedge", "capture/world.json", "msedge", "chrome"), BROWSERS[1]),
    "negative probe passed": (
        on_receipt(UAT, "pair/negative", lambda r: (r["cases"][0].update(result="PASS"), r.update(exit_code=0))),
        "pair/negative"),
    "probe exit": (on_artifact(UAT, "audit.exit", "0", "1"), "exits"),
}


@pytest.mark.parametrize("name", ["before", "after"])
@pytest.mark.parametrize("change", CHANGES)
def test_one_wrong_original_is_a_mismatch(hosted, name, change):
    sides, verify = hosted
    apply, subject = CHANGES[change]
    apply(sides[name])
    report = verify()
    assert report["result"] == "MISMATCH"
    found = [p for p in report["problems"] if p["kind"] == "mismatch" and p["side"] == name]
    assert any(subject in f"{p['subject']}: {p['detail']}" for p in found), report["problems"]


@pytest.mark.parametrize("path", [
    "", "run.json", "jobs.json", "inventory.json", "logs/{uat}.log", "logs/{contracts}.log",
    "artifacts/ux5-uat-{run}-1", "artifacts/pg16-module-storage-{run}-1", "artifacts/ux5-refund-msedge-{run}-1",
    "artifacts/pg16-module-storage-{run}-1/people.xml", "artifacts/ux5-uat-{run}-1/audit/receipt.json",
    "artifacts/ux5-refund-chrome-{run}-1/capture/world.json"])
@pytest.mark.parametrize("name", ["before", "after"])
def test_an_absent_original_is_incomplete(hosted, name, path):
    sides, verify = hosted
    remove(path)(sides[name])
    report = verify()
    assert report["result"] == "INCOMPLETE"
    assert {(p["kind"], p["side"]) for p in report["problems"]} == {("missing", name)}
    assert any(row["identical"] is None for row in report["rows"])


def test_an_absent_side_does_not_hide_a_failure(hosted):
    sides, verify = hosted
    remove("")(sides["before"])
    on_log(CONTRACTS, "people exit=0", "people exit=1")(sides["after"])
    assert verify()["result"] == "MISMATCH"


def test_both_sides_pass_but_differ(hosted):
    """Each side is consistent on its own. Only the comparison can see these."""
    sides, verify = hosted
    side = sides["after"]
    on_log(CONTRACTS, "x.\n", ".x\n")(side)
    on_log(UAT, "ok 1 - opens", "ok 1 - closes")(side)
    report = verify()
    assert report["result"] == "MISMATCH"
    assert {p["subject"] for p in report["problems"]} == {f"{CONTRACTS} / tests/modules/audit/", f"{UAT} / node --test"}
    row = next(row for row in report["rows"] if row["group"] == "tests/modules/audit/")
    assert row["identical"] is False and row["before"]["cases_sha256"] != row["after"]["cases_sha256"]
    assert {**row["before"], "cases_sha256": 0} == {**row["after"], "cases_sha256": 0}


def test_a_skip_on_one_side_is_counted_and_differs(hosted):
    sides, verify = hosted
    for old, new in (("x.\n", "xs\n"), ("3 passed, 1 xfailed", "2 passed, 1 skipped, 1 xfailed"),
                     ("passed=3 xfailed=1 skipped=0", "passed=2 xfailed=1 skipped=1")):
        on_log(CONTRACTS, old, new)(sides["after"])
    report = verify()
    row = next(row for row in report["rows"] if row["group"] == "tests/modules/audit/")
    assert (row["after"]["collected"], row["after"]["executed"], row["after"]["skipped"]) == (4, 3, 1)
    assert report["result"] == "MISMATCH" and row["identical"] is False


def test_the_same_run_cannot_serve_both_sides(hosted, tmp_path):
    sides, verify = hosted
    remove("")(sides["before"])
    subprocess.run(["cp", "-r", str(sides["after"].folder), str(sides["before"].folder)], check=True)
    report = verify()
    assert report["result"] == "MISMATCH" and report["problems"][0]["subject"] == "run"


BAD_WORKFLOW = {**WORKFLOW, "jobs": {**JOBS, DATABASE: {**JOBS[DATABASE], "continue-on-error": True}}}


@pytest.mark.parametrize("files,message", [
    ({"product.py": "changed = True\n"}, "more or less than the switch"),
    ({"docs/split.md": "before\n"}, "more or less than the switch"),
    ({"docs/split.md": "near\n"}, "more or less than the switch"),
    ({same_base.WORKFLOW: switched(BAD_WORKFLOW)}, "more or less than the switch"),
])
def test_the_after_tree_is_exactly_the_base_plus_the_switch(repo, files, message):
    root, base, after, switch = repo
    git(root, "checkout", "-q", "--detach", after)
    other = commit(root, files)
    with pytest.raises(ValueError, match=message):
        same_base.compare_trees(root, base, other, switch)


def test_a_switch_that_changes_a_full_job_is_refused(repo):
    root, base, *_ = repo
    git(root, "checkout", "-q", "--detach", base)
    switch = commit(root, {same_base.WORKFLOW: switched(BAD_WORKFLOW)})
    with pytest.raises(ValueError, match="full-check job"):
        same_base.compare_trees(root, base, switch, switch)


def test_a_near_base_is_refused(repo, tmp_path):
    root, base, after, switch = repo
    near = git(root, "rev-parse", switch + "^")
    report = same_base.verify(root, tmp_path, near, after, switch)
    assert report["result"] == "MISMATCH" and report["trees"] is None
    with pytest.raises(ValueError, match="full SHA"):
        same_base.compare_trees(root, base[:12], after, switch)


def test_an_unlisted_full_job_is_refused(repo):
    root, base, *_ = repo
    git(root, "checkout", "-q", "--detach", base)
    other = commit(root, {same_base.POLICY: json.dumps({"full_checks": FULL[1:]})})
    with pytest.raises(ValueError, match="different full checks"):
        same_base.make_plan(root, other)


def test_inventory_lists_what_real_pytest_collects(repo):
    root, base, *_ = repo
    git(root, "checkout", "-q", "--detach", base)
    record = same_base.inventory(root)
    assert (record["sha"], record["groups"]) == (base, listing(base)["groups"])
    write(root / "qa/test_qa.py", "def test_other(): pass\n")
    try:
        with pytest.raises(ValueError, match="modified"):
            same_base.inventory(root)
    finally:
        git(root, "checkout", "-q", "--", "qa/test_qa.py")


def test_progress_of_a_real_pytest_run(tmp_path):
    """Printing tests, subtests, skips, xfails and class names, as the installed pytest reports them."""
    write(tmp_path / "test_real.py", '''
import sys, uuid, pytest
def test_first(): pass
@pytest.mark.xfail
def test_gap(): assert 0
@pytest.mark.skip
def test_later(): pass
def test_prints(capfd):
    with capfd.disabled(): print("UX5 printed by a test")
def test_parts(subtests):
    with subtests.test("one"): pass
class TestGroup:
    @pytest.mark.parametrize("n", ["a[b]", "c::d", "é"])
    def test_name(self, n): pass
''')
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_real.py"]
    ran = subprocess.run([*command, "--junitxml=out.xml"], cwd=tmp_path, capture_output=True, text=True)
    collected = subprocess.run([*command, "--collect-only"], cwd=tmp_path, capture_output=True, text=True, check=True)
    listed = [line for line in collected.stdout.splitlines() if "::" in line]
    cases = same_base.pytest_cases(ran.stdout.splitlines(), listed)
    assert len(listed) == cases.total() == 8
    assert {case.split("::")[1]: outcome for case, outcome in cases if outcome != "passed"} == {
        "test_gap": "xfailed", "test_later": "skipped"}
    names = {f'{case.get("classname")}.{case.get("name")}'
             for case in same_base.ET.parse(tmp_path / "out.xml").iter("testcase")}
    assert names == {same_base.junit_name(case) for case in listed}


@pytest.mark.parametrize("line", ["1 passed, 1 rerun in 0.10s", "1 passed, 1 deselected in 0.10s"])
def test_an_unknown_pytest_outcome_is_refused(line):
    with pytest.raises(ValueError, match="unexpected pytest summary"):
        same_base.pytest_cases([".", line], ["test_a.py::test_a"])


def test_command_line_exit_codes_and_files(hosted, tmp_path, monkeypatch, capsys):
    sides, verify = hosted
    monkeypatch.setattr(same_base, "verify", lambda root, evidence: verify())
    command = ["verify", "--evidence", str(tmp_path), "--report", str(tmp_path / "report.json"),
               "--table", str(tmp_path / "table.md")]
    assert same_base.main(command) == 0
    assert "MATCH (15/15 groups identical)" in capsys.readouterr().out
    assert json.loads((tmp_path / "report.json").read_text())["result"] == "MATCH"
    assert len(re.findall(r"\|是\|$", (tmp_path / "table.md").read_text(), re.M)) == 15
    remove("artifacts/ux5-uat-{run}-1")(sides["before"])
    assert same_base.main(command) == 2
    on_run(conclusion="failure")(sides["after"])
    assert same_base.main(command) == 1


def test_failed_run_retains_case_difference_and_missing_evidence(hosted):
    sides, verify = hosted
    side = sides["before"]
    together(
        on_run(conclusion="failure"),
        on_job(CONTRACTS, conclusion="failure"),
        on_step("Module test suites", conclusion="failure"),
        on_log(CONTRACTS, f"##[group]qa\n{STAMP}.        [100%]\n{STAMP}1 passed",
               f"##[group]qa\n{STAMP}F        [100%]\n{STAMP}1 failed"),
        on_log(CONTRACTS, "qa exit=0 tests=1 passed=1 xfailed=0 skipped=0 failed=0",
               "qa exit=1 tests=1 passed=0 xfailed=0 skipped=0 failed=1"),
        remove("artifacts/pg16-module-storage-{run}-1/people.xml"),
    )(side)
    report = verify()
    assert report["result"] == "MISMATCH"
    assert report["operational_acceptance"] == "NOT_RECORDED"
    assert any(p["kind"] == "missing" for p in report["problems"])
    assert any("Module test suites" in p["detail"] for p in report["problems"])
    assert any("test_qa" in p["detail"] for p in report["problems"])
    qa = next(row for row in report["rows"] if row["group"] == "qa")
    assert qa["identical"] is False and qa["before"]["failed"] == 1
    assert qa["after"]["failed"] == 0
    assert any(row["identical"] is True for row in report["rows"])
