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
PROBE_SHA = "38036c926cf005cf3c1fec0ced17d52d22d4a85dafd719dbee6a7ff7100ca5f9"
MINIMUM = {"M08": 240, "M09": 419, "gaps": 11, "restore": 4}
GAPS = ["g1", "g2", "g3", "g4a", "g4b", "g4c", "g5", "g6", "g7", "g8", "g9"]
CASES = [f"{flow}-{case}" for flow in "ABCD" for case in
         (["N01", "E01", "E02", "E03"] if flow == "C" else ["N01", "E01", "E02"])]
# References are to independently observed states, not a browser pass for a whole flow.
COVERAGE = {
    "A-N01": (["全部成功"], "RESEARCH 正式版與 CRM 採納授權", ["g1", "g2"]),
    "A-E01": (["權益不符"], "SUBSCRIPTION 恢復事件", ["g4a"]),
    "A-E02": (["權益不符"], "本人目的撤回與 Profile 來源", ["g4b", "g4c"]),
    "B-N01": (["部分未知"], "正式主管角色與通路原件", ["g3", "g18"]),
    "B-E01": ([], "過期禁止補送與重審畫面", ["g4b"]),
    "B-E02": (["全部成功"], "真實送達與已讀回執", []),
    "C-N01": (["修訂待簽", "撤回完成"], "RESEARCH 更正簽署與通知接線", ["g5", "g6"]),
    "C-E01": (["修訂待簽", "通知部分失敗"], "未簽版本與通知實際查詢", ["g5"]),
    "C-E02": (["撤回完成"], "新決策及獨立簽署版本", []),
    "C-E03": (["通知部分失敗"], "終止後原本人通知收據", ["g7"]),
    "D-N01": (["報告連結不可讀"], "共通報告權威、原連結修復", ["g1", "g8"]),
    "D-E01": (["舊連結權益不足"], "具名歷史保留政策", ["g9"]),
    "D-E02": ([], "跨會員私密附註拒絕與調查原件", []),
}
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
        samples[item.nodeid] = dict(phases={}, requests=[], effects=[], lines=[],
                                    pg="pg" in item.fixturenames or "cluster" in item.fixturenames)


def observer(row, code):
    target = None
    partial = code.co_name.startswith("test_uc08_b_n01_")
    seen = {"send": 0, "lookup": 0}

    def snapshot(frame):
        # TestClient performs reconciliation on another thread. Read the same
        # call histories used by the product assertions after each test step.
        port = frame.f_locals.get("port")
        if port is None:
            return
        for op, index in [("send", 2), ("lookup", 1)]:
            calls = getattr(getattr(port, op), "call_args_list", ())
            for call in calls[seen[op]:]:
                row["effects"].append(dict(op=op, key=str(call.args[index]), line=row["lines"][-1]))
                seen[op] += 1

    def trace(frame, event, result):
        nonlocal target
        if frame.f_code is code:
            target = frame
            if partial and event in ("line", "return") and row["lines"]:
                snapshot(frame)
            if event == "return" and partial:
                row["keys"] = {label: str(frame.f_locals.get("key_" + suffix, ""))
                               for suffix, label in zip("abc", ("delivered", "unknown", "failed"))}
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
        # G18 resets the lookup mock mid-test. Observe each synchronous call.
        if not partial and event == "call" and name == "_increment_mock_call":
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
        keys = row["keys"]
        require(len(operations) == 3 and operations == {
            keys["delivered"]: ["send"], keys["unknown"]: ["send"] + ["lookup"] * 7,
            keys["failed"]: ["send"] * 6}, "unsafe resend")
        requests = [x for x in row["requests"] if x["method"] == "POST" and
                    x["path"].endswith(("/reconciliation", "/redrive"))]
        require([x["status"] for x in requests] == [403, 403, 202, 202, 202, 202], "recovery responses")
        require(all(x["key"] and x["version"] for x in requests), "command headers")
        require(requests[2]["path"].endswith("/reconciliation") and requests[4]["path"].endswith("/redrive"),
                "query before redrive")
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
            pg = [r for r in batch if r["pg"]]
            groups[name]["postgres"] = assess(pg)
            groups[name]["postgres_nodes"] = [r["node"] for r in pg]
    coverage = [dict(id="UX5-UC-08-" + key, screen_references=states,
                     probes=[g.upper() for g in gaps], external="not_run", missing=reason)
                for key, (states, reason, gaps) in COVERAGE.items()]
    return dict(groups=groups, matrix=matrix(rows), coverage=coverage, effects=[
        dict(node=r["node"], counts=dict(Counter(e["op"] for e in r["effects"])),
             by_key={key: dict(Counter(e["op"] for e in r["effects"] if e["key"] == key))
                     for key in sorted({e["key"] for e in r["effects"]})})
        for r in rows if "test_uc08_b_n01_" in r["node"] or "test_g18_" in r["node"]])


def validate_linux(directory, meta, report):
    require(report == linux_report(directory, meta), "report mismatch")
    require(re.search(r"PostgreSQL\) 16\.", (directory / "pg16.log").read_text()), "PG16")
    require(hashlib.sha256((directory / "test_gaps.py").read_bytes()).hexdigest() == PROBE_SHA, "probe changed")
    for name, group in report["groups"].items():
        c = group["counts"]
        require(group["exit"] == 0 and c["passed"] == c["ran"] == c["total"] >= MINIMUM[name], name)
        if "postgres" in group:
            require(group["postgres"]["passed"] > 0, "empty PG group")
        for r in read(directory / (name + ".json"))["samples"]:
            node = r["node"]
            if name in ("M08", "M09"):
                require(node.startswith((M08 if name == "M08" else M09) + "/"), "wrong module")
            if "test_uc08_" in node:
                require(name == "M09" and "test_ux5_delivery_subflow_behavior.py::" in node, "wrong UC source")
            if "test_uc08_" in node or name in ["restore", "gaps"]:
                require(r["lines"], "missing steps")
            if "test_uc08_b_n01_" in node or "test_g18_" in node:
                check_effects(r)
    require(all(r["status"] == "passed" for r in report["matrix"]), "incomplete UC/gap matrix")
    for case, variants in {"UX5-UC-08-A-E02": {"consent_withdrawn", "profile_changed"},
                           "G18": {"original", "unknown", "wrong_key", "wrong_reference"}}.items():
        row = next(r for r in report["matrix"] if r["id"] == case)
        require({n.rsplit("[", 1)[-1].rstrip("]") for n in row["nodes"]} == variants, case)


def inventory(directory):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in directory.iterdir() if p.is_file() and p.name != "receipt.json"}


def validate_tap(text, minimum=1):
    def count(field):
        values = re.findall(r"^# " + field + r" (\d+)\s*$", text, re.M)
        require(len(values) == 1, "missing/duplicate TAP " + field)
        return int(values[0])
    require(count("tests") == count("pass") >= minimum and all(count(field) == 0 for field in
            ("fail", "skipped", "cancelled", "todo")), "incomplete TAP")


def verify(directory, meta):
    receipt = read(directory / "receipt.json")
    require(receipt["identity"] == receipt["before"] == receipt["after"] == meta, "checkout/run mismatch")
    require(read(directory / "preflight.json") == meta and receipt["acceptance"] == "not_run", "preflight")
    require(receipt["files"] == inventory(directory), "artifact digest")
    lane = meta["lane"]
    require(set(receipt["jobs"]) == set(GROUPS[lane]), "groups")
    failures = []
    for group, job in receipt["jobs"].items():
        log = (directory / (group + ".log")).read_text(encoding="utf8", errors="replace")
        header, _, body = log.partition("\n")
        require(json.loads(header) == dict(identity=meta, group=group, command=job["command"]), "log binding")
        if job["exit"] != 0:
            failures.append(group)
        elif group in ["layout", "delivery", "dom"]:
            validate_tap(body, {"layout": 3, "dom": 59}.get(group, 1))
    if lane == "linux":
        validate_linux(directory, meta, receipt["report"])
    else:
        subprocess.run(["node", HERE / "delivery.mjs", "verify", directory, json.dumps(meta)], check=True)
    require(not failures, "failed or not run: " + ", ".join(failures))


def collect(directory, meta):
    lane = meta["lane"]
    product = Path("product").resolve()
    admin = product / "apps/admin"
    jobs = {}
    receipt = dict(identity=meta, source="synthetic", jobs=jobs, before=checkout(meta),
                   acceptance="not_run", missing=["UX5-RESEARCH", "UX5-SUBSCRIPTION",
                   "LegendFlow pinned contract and channel receipts", "approved historical reading policy"])
    require(read(directory / "preflight.json") == meta, "preflight missing or changed")
    require(not any((directory / (k + ".log")).exists() for k in GROUPS[lane]), "reused output")
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PG", "LONGHAO_", "M08_", "M09_"))}
        env.update(PYTHONPATH=os.pathsep.join(map(str, (product, product / "apps/api/src", HERE))),
                   META=json.dumps(meta), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")

        def run(group, command, cwd=product):
            command = list(map(str, command))
            job = jobs[group] = dict(command=command, exit=None)
            state = root / group
            state.mkdir(mode=0o700)
            with (directory / (group + ".log")).open("wb") as log:
                log.write((json.dumps(dict(identity=meta, group=group, command=command)) + "\n").encode())
                log.flush()
                try:
                    result = subprocess.run(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                        env=dict(env, RESULT=str(directory / (group + ".json")), XDG_STATE_HOME=str(state),
                                 XDG_RUNTIME_DIR=str(state), TSX_TSCONFIG_PATH=str(admin / "tsconfig.app.json")),
                        timeout=3300 if group in ["M08", "M09"] else 900)
                    job["exit"] = result.returncode
                except (OSError, subprocess.TimeoutExpired) as exc:
                    log.write(str(exc).encode())
            print(group, job["exit"], flush=True)

        node = ["node", "--test", "--test-reporter=tap"]
        if lane == "linux":
            bins = list(Path("/usr/lib/postgresql").glob("*/bin/postgres"))
            pg = Path("/usr/lib/postgresql/16/bin/postgres")
            run("pg16", [pg, "--version"])
            if bins != [pg]:
                jobs["pg16"]["exit"] = None
                print("Requires isolated native PG16", flush=True)
            pytest = [sys.executable, "-m", "pytest", "-p", "run_delivery", "-p", "no:cacheprovider",
                      "--rootdir=.", "-v", "-ra", "--tb=short"]
            # Native fixtures must see only v16. Keep collecting other evidence on failure.
            if jobs["pg16"]["exit"] == 0:
                run("M08", pytest + [M08])
                run("M09", pytest + [M09])
            doc = (product / M09 / "ux5-delivery-subflow-behavior.md").read_text(encoding="utf8")
            blocks = re.findall(r"^```python\n(.*?)^```$", doc, re.S | re.M)
            require(len(blocks) == 1, "DEV-15 probe source")
            probe = directory / "test_gaps.py"
            probe.write_text(blocks[0], encoding="utf8")
            run("gaps", pytest + ["--import-mode=importlib", probe])
            run("restore", pytest + ["tests/modules/recovery/probe_ux5_open_gaps.py", "-k", "test_g18"])
            run("dom", node + sorted(p for mod in (M08, M09) for p in (product / mod).glob("*.test.mjs")), admin)
            receipt["report"] = linux_report(directory, meta)
        else:
            run("browser", ["node", HERE / "delivery.mjs", "collect", directory, json.dumps(meta)])
            run("delivery", node + ["--import", "tsx", "tests/delivery.mjs"], admin)
            if lane == "msedge":
                run("layout", node + ["tests/delivery-monitor-layout.mjs"], admin)
    try:
        receipt["after"] = checkout(meta)
    finally:
        receipt["files"] = inventory(directory)
        write(directory / "receipt.json", receipt)
    verify(directory, meta)


def main(mode, *args):
    if mode == "verify":
        tool, run, attempt, root = args
        errors = []
        for lane in LANES:
            try:
                verify(Path(root) / lane, identity(tool, run, attempt, lane))
            except Exception as exc:
                errors.append(f"{lane}: {exc}")
        require(not errors, "\n".join(errors))
        print("Synthetic checks only. UX5-DELIVERY external acceptance not run.")
        return
    meta = identity(*(os.environ[k] for k in ["TOOL_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "LANE"]))
    directory = Path("evidence").resolve()
    if mode == "preflight":
        require(os.environ["PRODUCT_SHA"] == PIN and not list(directory.iterdir()), "pin/output")
        write(directory / "preflight.json", checkout(meta))
    elif mode == "collect":
        collect(directory, meta)
    else:
        raise ValueError(mode)


if __name__ == "__main__":
    main(*sys.argv[1:])
