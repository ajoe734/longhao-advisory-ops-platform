"""Hosted collector and offline reader. Also loaded as a read-only pytest observer."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from collections import Counter

HERE = Path(__file__).resolve().parent
PIN = "b922c77ee17be4fad2eca39dbaf1cd60c9a6e480"
M08 = "tests/modules/publication"
M09 = "tests/modules/legendflow_delivery"
UC = "test_ux5_delivery_subflow_behavior.py"
GAPS = ["g1", "g2", "g3", "g4a", "g4b", "g4c", "g5", "g6", "g7", "g8", "g9"]
CASES = [f"{flow}-{case}" for flow in "ABCD" for case in
         (["N01", "E01", "E02", "E03"] if flow == "C" else ["N01", "E01", "E02"])]
LANES = ["linux", "chrome", "msedge"]
GROUPS = {"linux": ["pg16", "M08", "M09", "gaps", "restore", "dom"],
          "chrome": ["delivery", "browser"], "msedge": ["delivery", "layout", "browser"]}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def identity(tool, run, attempt, lane):
    require(re.fullmatch("[a-f0-9]{40}", tool) and tool != PIN, "tool SHA")
    require(lane in LANES and all(re.fullmatch("[1-9][0-9]*", n) for n in [run, attempt]), "run")
    return dict(product=PIN, tool=tool, run=run, attempt=attempt, lane=lane)


def checkout(meta):
    repos = [Path("product").resolve(), HERE.parents[1]]
    require(repos[0] != repos[1], "shared checkout")
    for repo, key in zip(repos, ["product", "tool"]):
        def git(*args):
            return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()
        require(git("rev-parse", "HEAD") == meta[key], key)
        require(not git("status", "--porcelain", "-uall"), f"dirty {key}")
    return meta


# Pytest plugin. Only observe the pinned test functions, their HTTP exchanges and
# the existing Mock wrappers. Never persist credentials, request bodies or headers
# other than the synthetic command key, version and replay marker.
samples = {}
previous = None


def pytest_collection_finish(session):
    for item in session.items:
        samples[item.nodeid] = dict(phases={}, requests=[], effects=[], lines=[])


def observer(row, code):
    target = None

    def trace(frame, event, result):
        nonlocal target
        if frame.f_code is code:
            target = frame
            if event == "line":
                row["lines"].append(frame.f_lineno)
            return trace
        if target is None:
            return None
        name = frame.f_code.co_name
        if name == "send" and frame.f_globals.get("__name__") == "httpx._client":
            frame.f_trace_lines = False
            if event == "return" and result is not None:
                req = frame.f_locals["request"]
                row["requests"].append(dict(method=req.method, path=req.url.path, status=result.status_code,
                    key=req.headers.get("idempotency-key"), version=req.headers.get("if-match"),
                    replay=result.headers.get("idempotency-replayed"), line=target.f_lineno))
            return trace
        if event == "call" and name == "_increment_mock_call":
            local = target.f_locals
            port = local.get("port") or local.get("channel")
            if port is not None:
                for op, index in [("send", 2), ("lookup", 1)]:
                    if frame.f_locals.get("self") is getattr(port, op, None):
                        args = frame.f_locals["args"]
                        if len(args) > index:
                            row["effects"].append(dict(op=op, key=str(args[index]), line=target.f_lineno))
        return None
    return trace


def pytest_runtest_call(item):
    global previous
    if item.name.startswith(("test_uc08_", "test_g")):
        previous = sys.gettrace()
        sys.settrace(observer(samples[item.nodeid], item.obj.__code__))


def pytest_runtest_logreport(report):
    if report.when == "call" and report.nodeid.split("::")[-1].startswith(("test_uc08_", "test_g")):
        sys.settrace(previous)
    sample = samples[report.nodeid]
    sample["phases"][report.when] = "skipped" if hasattr(report, "wasxfail") else report.outcome
    if report.when == "call":
        sample["duration"] = report.duration


def pytest_sessionfinish(session, exitstatus):
    write(Path(os.environ["RESULT"]), dict(identity=json.loads(os.environ["META"]),
          exit=int(exitstatus), samples=[dict(node=node, **s) for node, s in samples.items()]))


def outcome(row):
    phases = row["phases"]
    if "failed" in phases.values():
        return "failed"
    if "skipped" in phases.values():
        return "skipped"
    return "passed" if phases == dict(setup="passed", call="passed", teardown="passed") else "not_run"


def assess(rows):
    counts = Counter(map(outcome, rows))
    return dict(total=len(rows), ran=sum("duration" in r for r in rows), **{
        k: counts[k] for k in ["passed", "failed", "skipped", "not_run"]})


def matrix(samples):
    rows = []
    for case in CASES + GAPS + ["g18"]:
        token = case.lower().replace("-", "_")
        prefix = "test_" + ("" if token.startswith("g") else "uc08_") + token + "_"
        subset = [s for s in samples if s["node"].split("::")[-1].startswith(prefix)]
        expected = {"A-E02": 2, "g18": 4}.get(case, 1)
        counts = assess(subset)
        status = ("failed" if counts["failed"] else "not_run" if counts["total"] != expected
                  else "skipped" if counts["skipped"] else "passed" if counts["passed"] == expected
                  and counts["ran"] == expected else "not_run")
        rows.append(dict(id=case.upper() if case.startswith("g") else "UX5-UC-08-" + case,
                         status=status, counts=counts, nodes=[s["node"] for s in subset]))
    return rows


def check_effects(row):
    events = row["effects"]
    operations = {}
    for e in events:
        require(e["key"], "missing original key")
        operations.setdefault(e["key"], []).append(e["op"])
    if "test_g18_" in row["node"]:
        expected = 1 if "[original]" in row["node"] else 2
        require(list(operations.values()) == [["send"] + ["lookup"] * expected], "restore order")
    else:
        require(sorted(operations.values(), key=len) ==
                [["send"], ["send"] * 6, ["send"] + ["lookup"] * 7], "unsafe resend")
        requests = [x for x in row["requests"] if x["method"] == "POST" and
                    x["path"].endswith(("/reconciliation", "/redrive"))]
        require([x["status"] for x in requests] == [403, 403, 202, 202, 202, 202], "recovery responses")
        require(all(x["key"] and x["version"] for x in requests), "command headers")
        require(requests[-1]["replay"] == "true" and requests[-1]["key"] == requests[-2]["key"]
                and requests[0]["path"] == requests[2]["path"] == requests[3]["path"]
                and requests[1]["path"] == requests[4]["path"] == requests[5]["path"], "wrong original")


def linux_report(directory, meta):
    groups, rows = {}, []
    for name in ["M08", "M09", "gaps", "restore"]:
        path = directory / (name + ".json")
        if not path.exists():
            groups[name] = dict(exit=None, counts=assess([]))
            continue
        data = read(path)
        require(data["identity"] == meta, name)
        batch = data["samples"]
        require(len(set(s["node"] for s in batch)) == len(batch), "duplicate node")
        groups[name] = dict(exit=data["exit"], counts=assess(batch))
        rows.extend(batch)
        if name in ["M08", "M09"]:
            pg = [r for r in batch if "postgres" in r["node"].split("::")[0]]
            groups[name]["postgres"] = assess(pg)
            groups[name]["postgres_nodes"] = [r["node"] for r in pg]
    return dict(groups=groups, matrix=matrix(rows), effects=[
        dict(node=r["node"], counts=dict(Counter(e["op"] for e in r["effects"])))
        for r in rows if "test_uc08_b_n01_" in r["node"] or "test_g18_" in r["node"]])


def validate_linux(directory, meta, report):
    require(report == linux_report(directory, meta), "report mismatch")
    require(re.search(r"PostgreSQL\) 16\.", (directory / "pg16.log").read_text()), "PG16")
    for name, group in report["groups"].items():
        c = group["counts"]
        require(group["exit"] == 0 and c["passed"] == c["ran"] == c["total"] > 0, name)
        if "postgres" in group:
            require(group["postgres"]["passed"] > 0, "empty PG group")
        for r in read(directory / (name + ".json"))["samples"]:
            node = r["node"]
            if "test_uc08_" in node or "test_g" in node and name in ["restore", "gaps"]:
                require(r["lines"], "missing steps")
            if "test_uc08_b_n01_" in node or "test_g18_" in node:
                check_effects(r)
    require(all(r["status"] == "passed" for r in report["matrix"]), "incomplete UC/gap matrix")
