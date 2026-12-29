#!/usr/bin/env python3
"""Compare the two hosted full checks on either side of the CI switch in #672.

    python scripts/verify_ci_same_base.py inventory --checkout DIR --output FILE
    python scripts/verify_ci_same_base.py verify --evidence DIR [--report FILE] [--table FILE]

``inventory`` lists the pytest cases of one clean checkout, in the order the hosted commands run
them. ``verify`` only reads: downloaded GitHub originals, those lists and this repository's commits.
It never starts a check and never writes a receipt.

Exit codes: 0 both sides verified and identical, 1 a difference, wrong version or failure,
2 evidence is missing and nothing contradicts the rest. The layout is described in
docs/ops/ci-same-base-execution.md. No result here is an operational acceptance.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

import yaml

ROOT = Path(__file__).resolve().parents[1]
# The commit before the switch, the reviewed head of #672 that ran after it, and its squash commit.
BASE = "2a3368bcf5ddd06321de397378f39c1f663351a5"
AFTER = "e923b6f144f85c149770896a265ee995e20171ba"
SWITCH = "04403c090d633c0a865cdd1f23fa7d3928461351"
SIDES = {"before": BASE, "after": AFTER}
WORKFLOW, POLICY = ".github/workflows/ci.yml", "config/ci-check-policy.json"
CONTRACTS, UAT, BROWSER, DATABASE = (
    "contracts-and-documentation", "ux5-uat", "ux5-browser-evidence", "database-runtime-and-isolation")
NOT_PULL_REQUEST = "github.event_name != 'pull_request'"
# tests/e2e/ux5_uat/test_runner.py::browser_pair with UX5_SHA set. Its negative must fail.
PAIR = (("positive", "S00.1", "PASS"), ("negative", "S00.1", "FAIL"), ("recovery", "S21.2", "PASS"))
# Skipped on both sides of a workflow_dispatch: fork checks, and the Linux fonts on Windows.
SKIPPED_STEPS = {"Require a same-repository candidate for the hosted fixture",
                 "Require same-repository candidate", "Install Chrome CJK fonts"}
RUNNER_STEPS = re.compile(r"Set up job|Initialize containers|Stop containers|Complete job|Post .+")
OUTCOMES = {".": "passed", "x": "xfailed", "s": "skipped", "X": "xpassed", "F": "failed", "E": "error"}
UUID4 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
SUMMARY = re.compile(r"(?:\d+ [a-z ]+, )*\d+ [a-z ]+ in \d+\.\d+s(?: \([\d:]+\))?")
ECHO = "\x1b[36;1m"

Cases = Counter  # (case, outcome) -> occurrences


class Missing(Exception):
    """The original is absent. Everything else that is wrong raises ValueError."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read(path: Path) -> bytes:
    if not path.is_file():
        raise Missing(f"no {path.name} in {path.parent.name}")
    return path.read_bytes()


# --- the two trees ---------------------------------------------------------------------------

def git(root: Path, *args: str, data: bytes | None = None, index: str | None = None) -> bytes:
    env = {k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}}
    if index:
        env["GIT_INDEX_FILE"] = index
    return subprocess.run(["git", "--no-replace-objects", *args], cwd=root, env=env, input=data,
                          check=True, stdout=subprocess.PIPE).stdout


def delta(root: Path, old: str, new: str) -> list[tuple[str, str, str, str, str]]:
    """Return (path, old mode, new mode, old blob, new blob) without rename detection."""
    parts = git(root, "diff-tree", "-r", "-z", "--raw", "--no-renames", "--no-abbrev", old, new).split(b"\0")
    rows = []
    for meta, path in zip(parts[0::2], parts[1::2]):
        old_mode, new_mode, old_blob, new_blob, _ = meta.decode().lstrip(":").split(" ")
        rows.append((os.fsdecode(path), old_mode, new_mode, old_blob, new_blob))
    return rows


def rebuild(root: Path, base: str, changes: Sequence[tuple[str, str, str, str, str]]) -> str:
    """Put the switch's own changes on the base in a scratch index and return the tree."""
    with TemporaryDirectory(prefix="same-base-") as folder:
        index = str(Path(folder) / "index")
        git(root, "read-tree", base, index=index)
        entries = b"".join(f"{new_mode} {new_blob}\t".encode() + os.fsencode(path) + b"\0"
                           for path, _, new_mode, _, new_blob in changes)
        git(root, "update-index", "-z", "--index-info", data=entries, index=index)
        return git(root, "write-tree", index=index).decode().strip()


def workflow(root: Path, sha: str) -> dict:
    return yaml.load(git(root, "show", f"{sha}:{WORKFLOW}"), Loader=yaml.BaseLoader)


def compare_trees(root: Path, base: str, after: str, switch: str) -> dict:
    """Prove that the after tree is the base plus the switch, file by file."""
    for sha in (base, after, switch):
        require(re.fullmatch("[0-9a-f]{40}", sha), f"not a full SHA: {sha}")
        found = git(root, "rev-parse", "--verify", sha + "^{commit}").decode().strip()
        require(found == sha, f"{sha} is not a commit")
    switched = delta(root, switch + "^", switch)
    require(switched, "the switch changes nothing")
    tree = git(root, "rev-parse", after + "^{tree}").decode().strip()
    require(delta(root, base, after) == switched, "the two sides differ by more or less than the switch")
    require(rebuild(root, base, switched) == tree, "base plus switch is not the after tree")
    before_ci, after_ci = workflow(root, base), workflow(root, after)
    quick = after_ci["jobs"].pop("quick-checks", None)
    require(quick and quick.get("if") == "github.event_name == 'pull_request'", "unexpected quick check")
    for name, job in after_ci["jobs"].items():
        require(job.pop("if", None) == NOT_PULL_REQUEST, f"{name}: unexpected condition")
    require(before_ci == after_ci, "a full-check job or the workflow itself changed")
    return {"base_tree": git(root, "rev-parse", base + "^{tree}").decode().strip(), "after_tree": tree,
            "files": [{"path": path, "before": old, "after": new} for path, _, _, old, new in switched]}


# --- what each tree says must run ------------------------------------------------------------

@dataclass(frozen=True)
class Plan:
    full: dict[str, str]                       # check name -> workflow job
    skipped: tuple[str, ...]                   # jobs a workflow_dispatch does not run
    steps: dict[str, tuple[str, ...]]          # workflow job -> step names
    groups: dict[str, dict[str, tuple[str, ...]]]  # job -> pytest group -> targets
    browser: dict[str, tuple[str, str, tuple[str, ...]]]  # check name -> channel, suite, cases
    probes: tuple[tuple[str, str, str], ...]   # ux5-uat folder, case, expected result
    exits: tuple[str, ...]                     # ux5-uat exit files


def literal(pattern: str, text: str):
    found = re.search(pattern, text, re.S)
    require(found, f"workflow no longer contains {pattern}")
    return ast.literal_eval(found[1])


def make_plan(root: Path, sha: str) -> Plan:
    jobs = workflow(root, sha)["jobs"]
    policy = json.loads(git(root, "show", f"{sha}:{POLICY}"))
    full, skipped, browser = {}, [], {}
    for name, job in jobs.items():
        if job.get("if") == "github.event_name == 'pull_request'":
            skipped.append(name)
            continue
        for row in job.get("strategy", {}).get("matrix", {}).get("include", [None]):
            check = f"{name} ({', '.join(row.values())})" if row else name
            require(check not in full, f"duplicate check {check}")
            full[check] = name
            if name == BROWSER:
                script = "\n".join(step.get("run", "") for step in job["steps"])
                cases = literal(r"cases = (\{.*?\})\[suite_name\]", script)
                browser[check] = (row["channel"], row["suite"], tuple(cases[row["suite"]]))
    require(sorted(full) == sorted(policy["full_checks"]), "the policy and ci.yml name different full checks")

    listed = git(root, "ls-tree", "-d", "--name-only", sha, "tests/modules/").decode().split()
    groups: dict[str, dict[str, tuple[str, ...]]] = {CONTRACTS: {}, UAT: {}, DATABASE: {}}
    for job in (CONTRACTS, UAT):
        for step in jobs[job]["steps"]:
            script = step.get("run", "")
            for target in re.findall(r"-m pytest -q (\S+)", script):
                groups[job][target] = (target,)
            for extra in re.findall(r"scripts/run_module_tests\.py(.*)", script):
                groups[job].update({f"{path}/": (f"{path}/",) for path in listed})
                groups[job].update({path: (path,) for path in extra.split()})
    script = next(s["run"] for s in jobs[DATABASE]["steps"] if s.get("id") == "pg16-module-storage")
    for target in literal(r"TARGETS = (\[.*?\])", script):
        module = "pg16:" + target.split("/")[2]
        groups[DATABASE][module] = (*groups[DATABASE].get(module, ()), target)

    text = "\n".join(step.get("run", "") for step in jobs[UAT]["steps"])
    probes = [(f"pair/{name}", case, result) for name, case, result in PAIR]
    probes += [(name, case, "PASS") for name, case in re.findall(r'args=\("\$out/([\w-]+)" --case (\S+) ', text)]
    steps = {name: tuple(step.get("name") or "Run " + (step.get("uses") or step["run"]).split("\n")[0]
                         for step in job["steps"]) for name, job in jobs.items()}
    return Plan(full, tuple(skipped), steps, groups, browser, tuple(probes),
                tuple(re.findall(r"/([\w-]+)\.exit\"", text)))


# --- pytest case lists -----------------------------------------------------------------------

LISTER = """
def pytest_collection_finish(session):
    import json
    print("CASES " + json.dumps([item.nodeid for item in session.items]))
"""


def inventory(checkout: Path) -> dict:
    """Collect every pytest group of a clean checkout, one after another."""
    sha = git(checkout, "rev-parse", "HEAD").decode().strip()
    require(not git(checkout, "status", "--porcelain", "--untracked-files=no"), "tracked files are modified")
    plan, listed = make_plan(checkout, sha), {}
    with TemporaryDirectory(prefix="same-base-") as folder:
        (Path(folder) / "same_base_lister.py").write_text(LISTER, encoding="utf-8")
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONPATH": os.pathsep.join((".", "apps/api/src", folder))}
        for job, groups in plan.groups.items():
            for name, targets in groups.items():
                output = subprocess.run(
                    [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                     "-p", "same_base_lister", *targets],
                    cwd=checkout, env=env, check=True, stdout=subprocess.PIPE).stdout.decode()
                cases, = [json.loads(line[6:]) for line in output.splitlines() if line.startswith("CASES ")]
                require(cases, f"{name}: nothing collected")
                listed.setdefault(job, {})[name] = [UUID4.sub("<uuid4>", case) for case in cases]
                print(f"{job} {name} {len(cases)}", file=sys.stderr, flush=True)
    return {"sha": sha, "python": sys.version.split()[0], "groups": listed}


def junit_name(case: str) -> str:
    """Turn a node ID into the classname and name pytest writes to JUnit."""
    head, bracket, parameters = case.partition("[")
    path, *names = head.split("::")
    return ".".join((path.removesuffix(".py").replace("/", "."), *names)) + bracket + parameters


# --- the hosted originals --------------------------------------------------------------------

def log_lines(path: Path) -> list[str]:
    return [re.sub(r"^\d{4}-\d\d-\d\dT[\d:.]+Z ?", "", line)
            for line in read(path).decode("utf-8-sig").splitlines()]


def sections(lines: Sequence[str]) -> Iterator[tuple[str, list[str]]]:
    title, body = "", []
    for line in lines:
        if line.startswith("##[group]"):
            yield title, body
            title, body = line.removeprefix("##[group]"), []
        else:
            body.append(line)
    yield title, body


def tally(line: str) -> Counter:
    """Read a pytest summary line. Subtests and warnings are not cases."""
    counts = Counter()
    for number, label in re.findall(r"(\d+) ([a-z][a-z ]*?)(?=,| in )", line):
        require(label in {*OUTCOMES.values(), "errors", "warning", "warnings", "subtests passed"},
                f"unexpected pytest summary: {line}")
        if label in OUTCOMES.values() or label == "errors":
            counts["error" if label == "errors" else label] += int(number)
    return counts


def pytest_cases(body: Sequence[str], listed: Sequence[str]) -> Cases:
    """Give each listed case its outcome from the progress characters, which keep collection order."""
    summary = [line for line in body if SUMMARY.fullmatch(line)]
    require(len(summary) == 1, f"{len(summary)} pytest summaries")
    marks = ""
    for line in body[:body.index(summary[0])]:
        if re.match(r"=+ .* =+$", line):
            break
        # A test that prints interrupts the line, so take only the leading characters. "u" and ","
        # are subtests of the case that follows.
        marks += re.sub("[u,]", "", re.match(r"[.xsXFEu,]*", line)[0])
    counts = tally(summary[0])
    require(Counter(OUTCOMES[mark] for mark in marks) == counts, f"progress does not add up to: {summary[0]}")
    require(len(marks) == len(listed), f"{len(listed)} collected but {len(marks)} reported")
    return Counter((case, OUTCOMES[mark]) for case, mark in zip(listed, marks))


def clean(cases: Cases) -> Cases:
    require(cases, "no cases")
    bad = [case for case, outcome in cases if outcome in {"failed", "error", "xpassed"}]
    require(not bad, f"{len(bad)} failed: {sorted(bad)[:3]}")
    return cases


@dataclass
class Side:
    """One side's originals: run.json, jobs.json, inventory.json, logs/ and artifacts/."""
    name: str
    sha: str
    folder: Path
    plan: Plan
    run: dict = field(default_factory=dict)
    jobs: dict[str, dict] = field(default_factory=dict)
    logs: dict[str, list[str]] = field(default_factory=dict)

    @property
    def execution(self) -> str:
        return f"{self.run['id']}-{self.run['run_attempt']}"

    def load(self) -> None:
        run = json.loads(read(self.folder / "run.json"))
        require(run["head_sha"] == self.sha, f"run {run['id']} tested {run['head_sha']}, not {self.sha}")
        require((run["path"], run["event"]) == (WORKFLOW, "workflow_dispatch"), "not a dispatched full check")
        # A rerun hides the first attempt's result. Dispatch the same SHA again instead.
        require(run["run_attempt"] == 1, "run was retried")
        self.run = run

    def check_run_result(self) -> None:
        run = self.run
        require((run["status"], run["conclusion"]) == ("completed", "success"),
                f"run is {run['status']}/{run['conclusion']}")

    def load_jobs(self) -> None:
        reply = json.loads(read(self.folder / "jobs.json"))
        rows = reply["jobs"]
        names = Counter(row["name"] for row in rows)
        require(reply["total_count"] == len(rows), "jobs.json is one page of several")
        require(max(names.values(), default=0) == 1, f"duplicate jobs: {[n for n, c in names.items() if c > 1]}")
        expected = {*self.plan.full, *self.plan.skipped}
        require(set(names) == expected, f"jobs differ from ci.yml: {sorted(set(names) ^ expected)}")
        for row in rows:
            require((row["run_id"], row["run_attempt"], row["head_sha"]) == (self.run["id"], 1, self.sha),
                    f"{row['name']}: belongs to another run or version")
        self.jobs = {row["name"]: row for row in rows}

    def check_job_results(self) -> None:
        bad = []
        for name, row in self.jobs.items():
            wanted = "success" if name in self.plan.full else "skipped"
            if (row["status"], row["conclusion"]) != ("completed", wanted):
                bad.append(f"{name}: {row['status']}/{row['conclusion']}")
        require(not bad, ", ".join(bad))

    def check_steps(self, check: str) -> None:
        steps = [(step["name"], step["conclusion"]) for step in self.jobs[check]["steps"]
                 if not RUNNER_STEPS.fullmatch(step["name"])]
        require(tuple(name for name, _ in steps) == self.plan.steps[self.plan.full[check]],
                "steps differ from ci.yml")
        bad = [f"step {name}: {result}" for name, result in steps
               if result != "success" and not (result == "skipped" and name in SKIPPED_STEPS)]
        require(not bad, ", ".join(bad))

    def check_job(self, check: str) -> dict:
        """Bind the log to the version and return the tools it reports."""
        lines = log_lines(self.folder / "logs" / f"{self.jobs[check]['id']}.log")
        heads = [after for line, after in zip(lines, lines[1:])
                 if line.startswith("[command]") and line.endswith(" log -1 --format=%H")]
        require(heads == [self.sha], f"checked out {heads}")
        self.logs[check] = lines
        text = "\n".join(lines)
        tools = {"image": r"^Image: (\S+)", "image_version": r"^Image: .*\nVersion: (\S+)",
                 "python": r"Successfully set up CPython \((\S+)\)", "node": r"^node: v?(\S+)",
                 "service_postgres": r"^service server_version_num=(\d+)",
                 "artifact_sha256": r"^SHA256 digest of uploaded artifact zip is (\w+)"}
        found = {key: re.search(pattern, text, re.M) for key, pattern in tools.items()}
        return {key: match[1] for key, match in found.items() if match}

    def listed(self, job: str, group: str) -> list[str]:
        record = json.loads(read(self.folder / "inventory.json"))
        require(record["sha"] == self.sha, f"case list is for {record['sha']}")
        return record["groups"][job][group]

    def pytest_group(self, job: str, group: str) -> Cases:
        """A pytest step of its own, or one group of run_module_tests.py."""
        parts = list(sections(self.logs[job]))
        own = [body[body.index("##[endgroup]") + 1:] for _, body in parts if any(
            line.startswith(ECHO) and f"-m pytest -q {group}" in line for line in body)]
        grouped = [body for title, body in parts if title == group]
        bodies = own + grouped
        require(len(bodies) == 1, f"{len(bodies)} log sections")
        cases = pytest_cases(bodies[0], self.listed(job, group))
        if grouped:
            name, count = Path(group).name, Counter(outcome for _, outcome in cases.elements())
            failed = count["failed"]
            row = (f"{name} exit={int(bool(failed))} tests={cases.total()} passed={count['passed']} xfailed={count['xfailed']} "
                   f"skipped={count['skipped']} failed={failed} seconds=")
            rows = [line for line in self.logs[job] if line.startswith(f"{name} exit=")]
            if len(rows) != 1 or not rows[0].startswith(row):
                clean(cases)
                raise ValueError(f"runner summary differs: {rows}")
        return cases

    def node_tests(self) -> Cases:
        lines = self.logs[UAT]
        cases = Counter()
        for line in lines:
            found = re.fullmatch(r"\s*(not )?ok \d+ - (.*)", line)
            if found:
                require(not re.search(r"# (SKIP|TODO)\b", found[2]), f"skipped or todo: {found[2]}")
                cases[UUID4.sub("<uuid4>", found[2]), "failed" if found[1] else "passed"] += 1
        totals = {key: [int(line.split()[-1]) for line in lines if re.fullmatch(rf"# {key} \d+", line)]
                  for key in ("tests", "pass", "fail", "cancelled", "skipped", "todo")}
        wanted = dict.fromkeys(("fail", "cancelled", "skipped", "todo"), [0])
        require(totals == {**wanted, "tests": [cases.total()], "pass": [cases.total()]},
                f"TAP totals {totals} for {cases.total()} results")
        return clean(cases)

    def artifact(self, name: str) -> Path:
        folder = self.folder / "artifacts" / f"{name}-{self.execution}"
        if not folder.is_dir():
            raise Missing(f"no artifact {folder.name}")
        return folder

    def postgres_group(self, group: str) -> Cases:
        """JUnit must agree with the job log, the target list and the collected cases."""
        folder, module = self.artifact("pg16-module-storage"), group.removeprefix("pg16:")
        lines, targets = self.logs[DATABASE], self.plan.groups[DATABASE][group]
        versions = read(folder / "version.txt").decode().splitlines()
        require(len(versions) == 2 and all(re.match(r"(service|initdb) server_version_num=16\d{4} ", v)
                                          and v in lines for v in versions), f"not this job's PG16: {versions}")
        cases, files = Counter(), Counter()
        for case in ET.fromstring(read(folder / f"{module}.xml")).iter("testcase"):
            problem = next((child.tag for child in case if child.tag in {"failure", "error", "skipped"}), None)
            name = UUID4.sub("<uuid4>", f"{case.get('classname')}.{case.get('name')}")
            cases[name, {None: "passed", "failure": "failed"}.get(problem, problem)] += 1
            owner = [t for t in targets if name.startswith(t.removesuffix(".py").replace("/", ".") + ".")]
            require(len(owner) == 1, f"{name} is in no target file")
            files[owner[0]] += 1
        for target in targets:
            number = files[target]
            row = f"PG16-JUNIT file={target} tests={number} executed={number} skipped=0 failures=0 errors=0"
            rows = [line for line in lines if line.startswith(f"PG16-JUNIT file={target} ")]
            require(number and rows == [row], f"log and JUnit differ for {target}: {rows}")
        require(Counter(case for case, _ in cases.elements())
                == Counter(junit_name(case) for case in self.listed(DATABASE, group)),
                "JUnit cases are not the collected cases")
        require({outcome for _, outcome in cases} == {"passed"}, "a PG16 case did not pass")
        return cases

    def postgres_total(self) -> None:
        targets = [t for group in self.plan.groups[DATABASE].values() for t in group]
        rows = [re.match(r"PG16-JUNIT file=(\S+) tests=(\d+) ", line) for line in self.logs[DATABASE]]
        ran = {row[1]: int(row[2]) for row in rows if row}
        total = [line for line in self.logs[DATABASE] if line.startswith("PG16-TOTAL ")]
        require(set(ran) == set(targets) and total
                == [f"PG16-TOTAL files={len(targets)} executed={sum(ran.values())} failed=False"],
                f"PG16 total differs: {total}")

    def receipt(self, folder: Path, run_id: str, channel: str, wanted: dict[str, str], record: str) -> Cases:
        """Check one browser receipt against its version, run, files and recorded digest."""
        raw = read(folder / "receipt.json")
        found, failing = json.loads(raw), "FAIL" in wanted.values()
        binding = {"product_sha": self.sha, "tool_sha": self.sha, "run_id": run_id, "channel": channel}
        for row in (found["binding"], *found["cases"]):
            different = {k: row.get(k) for k, v in binding.items() if row.get(k, v) != v}
            require(not different, f"receipt belongs elsewhere: {different}")
        require(binding.items() <= found["binding"].items(), "receipt is not bound to a version")
        cases = Counter((case["case_id"], case["result"]) for case in found["cases"])
        require(max(Counter(case for case, _ in cases.elements()).values()) == 1, "a case is recorded twice")
        ran = {case: result for case, result in cases if result != "NOT_RUN"}
        require(ran == wanted and found["exit_code"] == int(failing), f"expected {wanted}, got {ran}")
        require(record.count(f"receipt SHA256 {digest(raw)}") == 1, "the job did not record this receipt")
        for case in found["cases"]:
            for name, sha in case["evidence"].items():
                require(digest(read(folder / name)) == sha, f"{name} is not the recorded file")
        return cases

    def browser_check(self, check: str) -> Cases:
        channel, suite, selected = self.plan.browser[check]
        folder, run_id = self.artifact(f"ux5-{suite}-{channel}"), f"ci-{self.execution}-{channel}-{suite}"
        record = read(folder / "commands.log").decode("utf-8")
        lines = record.splitlines()
        require(lines[:1] == [f"checkout {self.sha} expected {self.sha} {run_id}"], f"wrong checkout: {lines[:1]}")
        exits = [line for line in lines if re.fullmatch(r"\w+\.py exit \d+", line)]
        require(exits == ["run.py exit 0", "receipt.py exit 0"], f"browser commands: {exits}")
        return self.receipt(folder / "capture", run_id, channel, dict.fromkeys(selected, "PASS"), record)

    def uat_probe(self, name: str, case: str, result: str) -> Cases:
        folder = self.artifact(UAT)
        suffix = name.removeprefix("pair/")
        return self.receipt(folder / name, f"ci-{self.execution}-{suffix}", "chrome", {case: result},
                            "\n".join(self.logs[UAT]))

    def uat_exits(self) -> None:
        folder = self.artifact(UAT)
        revisions = read(folder / "revisions.txt").decode().split()
        require(revisions == [f"expected={self.sha}", f"checkout={self.sha}"], f"wrong checkout: {revisions}")
        found = {path.stem: path.read_text().strip() for path in folder.glob("*.exit")}
        require(found == dict.fromkeys(self.plan.exits, "0"), f"ux5-uat exits: {found}")


# --- comparison ------------------------------------------------------------------------------

def summarize(cases: Cases) -> dict:
    count = Counter(outcome for _, outcome in cases.elements())
    not_run = count["skipped"] + count["NOT_RUN"]
    listing = json.dumps(sorted([*key, number] for key, number in cases.items()), ensure_ascii=False)
    return {"collected": cases.total(), "executed": cases.total() - not_run,
            "passed": count["passed"] + count["PASS"], "skipped": count["skipped"], "xfailed": count["xfailed"],
            "failed": count["failed"], "expected_fail": count["FAIL"], "not_selected": count["NOT_RUN"], "cases_sha256": digest(listing.encode())}


def verify(root: Path, evidence: Path, base: str = BASE, after: str = AFTER, switch: str = SWITCH) -> dict:
    problems: list[dict] = []

    def attempt(side: str, subject: str, action: Callable[[], object]):
        """Run one check. A failed one is recorded and yields None, never a pass."""
        try:
            return action()
        except Missing as exc:
            problems.append({"kind": "missing", "side": side, "subject": subject, "detail": str(exc)})
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, StopIteration, OSError,
                ET.ParseError, subprocess.CalledProcessError) as exc:
            problems.append({"kind": "mismatch", "side": side, "subject": subject,
                             "detail": f"{type(exc).__name__}: {exc}"})
        return None

    trees = attempt("both", "trees", lambda: compare_trees(root, base, after, switch))
    sides, results, tools, originals = [], {}, {}, {}
    for name, sha in (("before", base), ("after", after)):
        plan = attempt(name, "plan", lambda: make_plan(root, sha))
        if plan is None:
            continue
        side = Side(name, sha, evidence / name, plan)
        sides.append(side)
        found = results[name] = {}
        originals[name] = {path.relative_to(side.folder).as_posix(): digest(path.read_bytes())
                           for path in sorted(side.folder.rglob("*")) if path.is_file()}
        attempt(name, "run", side.load)
        # Keep diagnostics for bound originals even when a conclusion failed.
        if side.run:
            attempt(name, "run", side.check_run_result)
            attempt(name, "jobs", side.load_jobs)
        if not side.jobs:
            continue
        attempt(name, "jobs", side.check_job_results)
        for check in plan.full:
            attempt(name, check, lambda: side.check_steps(check))
        tools[name] = {check: attempt(name, check, lambda: side.check_job(check)) for check in plan.full}
        for job, groups in plan.groups.items():
            action = side.postgres_group if job == DATABASE else lambda group: side.pytest_group(job, group)
            for group in groups if job in side.logs else ():
                subject = f"{job} / {group}"
                cases = found[job, group] = attempt(name, subject, lambda: action(group))
                if cases is not None:
                    attempt(name, subject, lambda: clean(cases))
        if DATABASE in side.logs:
            attempt(name, "PG16 total", side.postgres_total)
        if UAT in side.logs:
            found[UAT, "node --test"] = attempt(name, f"{UAT} / node --test", side.node_tests)
            attempt(name, f"{UAT} / exits", side.uat_exits)
            for probe in plan.probes:
                found[UAT, probe[0]] = attempt(name, f"{UAT} / {probe[0]}", lambda: side.uat_probe(*probe))
        for check in plan.browser:
            if check in side.logs:
                found[check, "receipt"] = attempt(name, f"{check} / receipt", lambda: side.browser_check(check))

    rows = []
    if len(sides) == 2:
        plan = sides[0].plan
        # Both plans come from ci.yml, so only the switch's own job and its steps may differ.
        same = (plan.full, plan.groups, plan.browser, plan.probes, plan.exits) == (
            (other := sides[1].plan).full, other.groups, other.browser, other.probes, other.exits)
        if not same:
            problems.append({"kind": "mismatch", "side": "both", "subject": "plan", "detail": "the plans differ"})
        expected = [(job, group) for job, groups in plan.groups.items() for group in groups]
        expected += [(UAT, "node --test"), *((UAT, probe[0]) for probe in plan.probes)]
        expected += [(check, "receipt") for check in plan.browser]
        for key in expected:
            pair = [results[name].get(key) for name in ("before", "after")]
            identical = None if None in pair else pair[0] == pair[1]
            row = {"job": key[0], "group": key[1], "identical": identical}
            for name, cases in zip(("before", "after"), pair):
                row[name] = summarize(cases) if cases else None
            rows.append(row)
            if identical is False:
                changed = sorted(str(case) for case in (pair[0] - pair[1]) + (pair[1] - pair[0]))
                problems.append({"kind": "mismatch", "side": "both", "subject": " / ".join(key),
                                 "detail": f"{len(changed)} case results differ: {changed[:3]}"})
    if any(problem["kind"] == "mismatch" for problem in problems):
        result = "MISMATCH"
    elif not problems and trees and rows and all(row["identical"] is True for row in rows):
        result = "MATCH"
    else:
        result = "INCOMPLETE"
    return {"result": result, "operational_acceptance": "NOT_RECORDED",
            "versions": {"before": base, "after": after, "switch": switch}, "trees": trees,
            "runs": {side.name: {key: side.run.get(key) for key in ("id", "run_attempt", "event", "html_url")}
                     for side in sides if side.run},
            "jobs": {side.name: {check: side.jobs[check]["id"] for check in side.plan.full}
                     for side in sides if side.jobs},
            "rows": rows, "tools": tools, "problems": problems, "originals_sha256": originals}


def table(report: dict) -> str:
    def cell(value: dict | None) -> str:
        if value is None:
            return "缺"
        keys = ("collected", "executed", "passed", "skipped", "xfailed")
        extra = f"（預期失敗 {value['expected_fail']}）" if value["expected_fail"] else ""
        if value["failed"]:
            extra += f"（失敗 {value['failed']}）"
        return " / ".join(str(value[key]) for key in keys) + extra

    lines = [f"結果：`{report['result']}`。每格為收集 / 實跑 / 通過 / 略過 / xfail。", "",
             "|工作|分組|切換前|切換後|逐案相同|", "|---|---|---|---|---|"]
    lines += [f"|{row['job']}|{row['group']}|{cell(row['before'])}|{cell(row['after'])}|"
              f"{ {True: '是', False: '否', None: '未能比對'}[row['identical']]}|" for row in report["rows"]]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    lister = commands.add_parser("inventory")
    lister.add_argument("--checkout", type=Path, required=True)
    lister.add_argument("--output", type=Path, required=True)
    checker = commands.add_parser("verify")
    checker.add_argument("--evidence", type=Path, required=True)
    checker.add_argument("--report", type=Path)
    checker.add_argument("--table", type=Path)
    args = parser.parse_args(argv)
    if args.command == "inventory":
        args.output.write_text(json.dumps(inventory(args.checkout.resolve()), ensure_ascii=False, indent=1) + "\n",
                               encoding="utf-8")
        return 0
    report = verify(ROOT, args.evidence)
    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if args.table:
        args.table.write_text(table(report), encoding="utf-8")
    for problem in report["problems"]:
        print("{kind}: {side}: {subject}: {detail}".format(**problem))
    print(f"{report['result']} ({sum(row['identical'] is True for row in report['rows'])}/{len(report['rows'])} "
          "groups identical). operational acceptance: NOT_RECORDED")
    return {"MATCH": 0, "MISMATCH": 1, "INCOMPLETE": 2}[report["result"]]


if __name__ == "__main__":
    raise SystemExit(main())
