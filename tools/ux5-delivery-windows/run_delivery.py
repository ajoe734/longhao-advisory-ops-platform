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
# Every red item names where it stopped and why. Only a rule whose assertion line,
# message and recorded facts all match may attribute it. The rest stays UNKNOWN and
# is never reported as a product defect. Attribution never turns red into green.
PRODUCT, MISSING, TOOL, UNKNOWN = "產品斷言失敗", "缺入口或資料", "工具錯誤", "未分類"
DENIED = "report_access_not_entitled"
PROBES = {
    # id: assertion line in the pinned probe, message, status of the last call, attribution, owner, reason
    "G1": (43, f"(403, '{DENIED}')", 403, MISSING, "UX5-RESEARCH",
           "M07 未提供 common_report_authority，legendflow_delivery/plugin.py _common_grant 依約拒讀"),
    "G2": (53, "actor is not authorized for this operation", 403, MISSING, "UX5-DELIVERY 接 CRM 指派與採納來源",
           "正式宿主未注入 HistoryAuthority，legendflow_delivery/service.py list_deliveries 拒絕 sales"),
    "G3": (62, "actor is not authorized for this operation", 403, MISSING, "UX5-DELIVERY 接主管授權來源",
           "正式宿主未注入 HistoryAuthority，legendflow_delivery/service.py list_deliveries 拒絕 delivery_supervisor"),
    "G4A": (78, "[]", 200, MISSING, "UX5-SUBSCRIPTION",
            "M02 尚無正式復權入口，legendflow_delivery/service.py _delivery_actions 對已停止項不給動作"),
    "G8": (202, f"('{DENIED}', '{DENIED}', '{DENIED}')", 403, PRODUCT, "UX5-DELIVERY 會員錯誤契約",
           "legendflow_delivery/service.py request_member_report_access 三種拒讀同碼，只有 detail 不同"),
    "G9": (212, f"(403, '{DENIED}')", 403, MISSING, "UX5-DELIVERY 等具名歷史閱讀政策",
           "政策未核定，legendflow_delivery/service.py request_member_report_access 維持拒讀"),
}
SAMPLES = ["UAT 未提供", "short", "long"]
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
collection = []
previous = None


def pytest_collection_finish(session):
    for item in session.items:
        samples[item.nodeid] = dict(phases={}, errors=[], requests=[], effects=[], lines=[],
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


def pytest_exception_interact(node, call, report):
    trace = call.excinfo.traceback
    own = [entry.lineno + 1 for entry in trace if str(entry.path) == str(getattr(node, "path", ""))]
    error = dict(phase=getattr(report, "when", None) or "collect", type=call.excinfo.typename,
                 line=own[-1] if own else None, raised=f"{Path(str(trace[-1].path)).name}:{trace[-1].lineno + 1}",
                 message=str(call.excinfo.value)[:600])
    (samples[node.nodeid]["errors"] if node.nodeid in samples else collection).append(error)


def pytest_runtest_logreport(report):
    if report.when == "call" and report.nodeid.split("::")[-1].startswith(("test_uc08_", "test_g")):
        sys.settrace(previous)
    sample = samples[report.nodeid]
    sample["phases"][report.when] = "skipped" if hasattr(report, "wasxfail") else report.outcome
    if report.when == "call":
        sample["duration"] = report.duration


def pytest_sessionfinish(session, exitstatus):
    write(Path(os.environ["RESULT"]), dict(identity=json.loads(os.environ["META"]),
          exit=int(exitstatus), collection=collection, samples=[dict(node=node, **s) for node, s in samples.items()]))


def outcome(row):
    phases = row["phases"]
    if "failed" in phases.values():
        # A broken fixture or an unexpected exception never reached the claim.
        errors = row.get("errors")
        return "failed" if errors and all(e["phase"] == "call" and e["type"] in ("AssertionError", "Failed")
                                          for e in errors) else "error"
    if "skipped" in phases.values():
        return "skipped"
    return "passed" if phases == dict(setup="passed", call="passed", teardown="passed") else "not_run"


def assess(rows):
    counts = Counter(map(outcome, rows))
    return dict(total=len(rows), ran=sum("duration" in r for r in rows), **{
        k: counts[k] for k in ["passed", "failed", "error", "skipped", "not_run"]})


def matrix(samples):
    rows = []
    for case in CASES + GAPS + ["g18"]:
        token = case.lower().replace("-", "_")
        prefix = "test_" + ("" if token.startswith("g") else "uc08_") + token + "_"
        subset = [s for s in samples if s["node"].split("::")[-1].startswith(prefix)]
        expected = {"A-E02": 2, "g18": 4}.get(case, 1)
        counts = assess(subset)
        status = ("error" if counts["error"] else "failed" if counts["failed"]
                  else "not_run" if counts["total"] != expected else "skipped" if counts["skipped"] else "passed" if counts["passed"] == expected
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


def item(name, result, category=None, owner="", reason="", at="", message="", request=None):
    if result == "passed":
        return dict(id=name, result=result)
    return dict(id=name, result=result, at=at, message=message, request=request,
                category=category or UNKNOWN, owner=owner, reason=reason)


def probe_item(row, batch):
    """One matrix row. Attribute it only when it stopped exactly where the rule says."""
    red = next((s for s in batch if s["node"] in row["nodes"] and outcome(s) != "passed"), None)
    if red is None:
        return item(row["id"], row["status"], reason="缺列或重複列")
    error = (red.get("errors") or [dict(phase="", type="", line=None, raised="", message="")])[0]
    first = (error["message"].splitlines() or [""])[0]
    last = red["requests"][-1] if red["requests"] else None
    request = last and dict(method=last["method"], path=last["path"], status=last["status"])
    detail = dict(at=f"{error['raised']} (test line {error['line']}, {error['phase']})",
                  message=f"{error['type']}: {first}",
                  request=request)
    rule = PROBES.get(row["id"])
    if rule and row["status"] == "failed":
        line, text, status, category, owner, reason = rule
        if (error["raised"] == f"test_gaps.py:{line}" and error["line"] == line
                and text in first and request and request["status"] == status):
            return item(row["id"], "failed", category, owner, reason, **detail)
    return item(row["id"], row["status"], **detail)


def tap_items(group, text):
    """Top-level TAP rows with the last frame that lies in the pinned test file."""
    items = []
    for part in re.split(r"^  \.\.\.\s*$", text, flags=re.M):
        head = re.search(r"^(not )?ok \d+ - (.*?)\s*$", part, re.M)
        if not head:
            continue
        name = f"{group}:{head[2]}"
        if re.search(r"# (SKIP|TODO)\b", head[2], re.I):
            items.append(item(name, "skipped"))
            continue
        if not head[1]:
            items.append(item(name, "passed"))
            continue
        frames = re.findall(r"([\w.-]+\.mjs:\d+):\d+\)", part)
        # A crashed script only says "test failed" in its row. Its own error is in the comments above it.
        crash = re.search(r"^# (\w*Error)(?: \[\w+\])?: (.*)$", part, re.M)
        kind = re.search(r"^  name: '(\w+)'", part, re.M)
        first = re.search(r"^  error: (?:\|-\s*\n\s*)?'?(.*?)'?\s*$", part, re.M)
        kind, first = crash.groups() if crash else (kind[1] if kind else "", first[1] if first else "")
        items.append(item(name, "failed" if kind == "AssertionError" else "error",
                          at=frames[-1] if frames else "", message=f"{kind}: {first[:300]}"))
    return items


def attribute(entry, samples):
    """Failures of the unchanged UI tests, judged by the measurements of the same round."""
    facts = {(s["name"], s["complete"]): s for s in samples if not s["errors"] and "query" in s}
    if len(samples) != 6 or len(facts) != 6 or entry["result"] in ("passed", "skipped"):
        return entry
    blocked = all(not facts[n, False]["reason"] and not facts[n, False]["query"] for n in SAMPLES)
    allowed = all(facts[n, True]["reason"] and facts[n, True]["query"] for n in SAMPLES)
    sparse = dict(category=MISSING, owner="UX5-DELIVERY 更新既有測試樣本")
    fields = "樣本缺 actor_type、tenant_id、content_sha256，api.ts recoveryAction 依約唯讀。同輪補齊欄位後可操作"
    if entry["at"] == "delivery.mjs:64" and entry["message"].startswith("AssertionError") and blocked and allowed:
        return dict(entry, **sparse, reason=fields)
    name = next((n for n in SAMPLES if f" {n} keeps labels readable" in entry["id"]), None)
    if name is None or not entry["message"].startswith("TimeoutError"):
        return entry
    fact = facts[name, False]
    size = f"表格內容 {fact['content']} px、可視 {fact['client']} px、右移後 {fact['left']} px"
    if entry["at"] == "delivery-monitor-layout.mjs:124" and "page.waitForFunction" in entry["message"]:
        if fact["content"] <= fact["client"] and fact["left"] == 0:
            return dict(entry, **sparse, reason=f"{size}。樣本不溢出，無可捲動距離")
        if fact["content"] > fact["client"] and fact["left"] == 0:
            return dict(entry, category=PRODUCT, owner="UX5-DELIVERY", reason=f"{size}。有溢出但鍵盤無法捲動")
    if (entry["at"] == "delivery-monitor-layout.mjs:161" and "locator.waitFor" in entry["message"]
            and blocked and allowed):
        return dict(entry, **sparse, reason=fields)
    return entry


def job_items(directory, jobs, items):
    """A red group whose own rows are all green must still show up."""
    owned = {"gaps": [g.upper() for g in GAPS], "restore": ["G18"], "M09": ["UX5-UC-08-" + c for c in CASES]}
    for group, job in jobs.items():
        if job["exit"] == 0:
            continue
        red = [i for i in items if i["result"] != "passed" and
               (i["id"].startswith(group + ":") or i["id"] in owned.get(group, ()))]
        if job["exit"] is None:
            items.append(item(group, "not_run", TOOL, reason="未能啟動、逾時或環境不符，見原始 log"))
        elif not red:
            items.append(item(group, "error", reason=f"退出 {job['exit']}，沒有對應的失敗列"))
    return items


def windows_report(directory, meta, jobs):
    items, samples = [], []
    path = directory / "browser.json"
    if path.exists():
        data = read(path)
        require(data["identity"] == meta, "browser.json")
        samples = data["samples"]
        for row in data["rows"]:
            errors = row.get("errors") or [row.get("reason", "")]
            last = row["requests"][-1] if row.get("requests") else None
            items.append(item("browser:" + row["name"], row["status"], message=(errors[0].splitlines() or [""])[0],
                              request=last and {k: last[k] for k in ("method", "path", "status")}))
    for group in GROUPS[meta["lane"]]:
        log = directory / (group + ".log")
        if group != "browser" and log.exists():
            items += [attribute(i, samples) for i in
                      tap_items(group, log.read_text(encoding="utf8", errors="replace").partition("\n")[2])]
    return dict(items=job_items(directory, jobs, items))


def linux_report(directory, meta, jobs):
    groups, rows, items = {}, [], []
    for name in ["M08", "M09", "gaps", "restore"]:
        path = directory / (name + ".json")
        if not path.exists():
            groups[name] = dict(exit=None, counts=assess([]))
            continue
        data = read(path)
        require(data["identity"] == meta, name)
        batch = data["samples"]
        require(len(set(s["node"] for s in batch)) == len(batch), "duplicate node")
        groups[name] = dict(exit=data["exit"], counts=assess(batch), collection=data["collection"])
        rows.extend(batch)
        items += [item(name + ":collect", "error", at=e["raised"], message=f"{e['type']}: {e['message'][:300]}")
                  for e in data["collection"]]
        if name in ["M08", "M09"]:
            pg = [r for r in batch if r["pg"]]
            groups[name]["postgres"] = assess(pg)
            groups[name]["postgres_nodes"] = [r["node"] for r in pg]
    coverage = [dict(id="UX5-UC-08-" + key, screen_references=states,
                     probes=[g.upper() for g in gaps], external="not_run", missing=reason)
                for key, (states, reason, gaps) in COVERAGE.items()]
    cases = matrix(rows)
    items += [probe_item(row, rows) for row in cases]
    listed = {node for row in cases for node in row["nodes"]}
    for name in ["M08", "M09"]:
        items += [dict(probe_item(dict(id=name, status=outcome(r), nodes=[r["node"]]), rows), id=f"{name}:{r['node']}")
                  for r in rows if r["node"].startswith((M08 if name == "M08" else M09) + "/")
                  and r["node"] not in listed and outcome(r) != "passed"]
    if (directory / "dom.log").exists():
        body = (directory / "dom.log").read_text(encoding="utf8", errors="replace").partition("\n")[2]
        items += [i for i in tap_items("dom", body) if i["result"] != "passed"]
    return dict(groups=groups, items=job_items(directory, jobs, items), matrix=cases, coverage=coverage, effects=[
        dict(node=r["node"], counts=dict(Counter(e["op"] for e in r["effects"])),
             by_key={key: dict(Counter(e["op"] for e in r["effects"] if e["key"] == key))
                     for key in sorted({e["key"] for e in r["effects"]})})
        for r in rows if "test_uc08_b_n01_" in r["node"] or "test_g18_" in r["node"]])


def validate_linux(directory, report):
    """Raise when the originals cannot be trusted. Return what did not pass."""
    require(hashlib.sha256((directory / "test_gaps.py").read_bytes()).hexdigest() == PROBE_SHA, "probe changed")
    problems = []

    def check(ok, message):
        if not ok:
            problems.append(message)

    check(re.search(r"PostgreSQL\) 16\.", (directory / "pg16.log").read_text()), "PG16")
    for name, group in report["groups"].items():
        c = group["counts"]
        check(group["exit"] == 0 and c["passed"] == c["ran"] == c["total"] >= MINIMUM[name],
              f"{name}: exit {group['exit']}, {c}")
        if "postgres" in group:
            check(group["postgres"]["passed"] > 0, name + ": empty PG group")
        if group["exit"] is None:
            continue
        for r in read(directory / (name + ".json"))["samples"]:
            node = r["node"]
            if name in ("M08", "M09"):
                require(node.startswith((M08 if name == "M08" else M09) + "/"), "wrong module")
            if "test_uc08_" in node:
                require(name == "M09" and "test_ux5_delivery_subflow_behavior.py::" in node, "wrong UC source")
            if "test_uc08_" in node or name in ["restore", "gaps"]:
                check(r["lines"], "missing steps: " + node)
            if "test_uc08_b_n01_" in node or "test_g18_" in node:
                try:
                    check_effects(r)
                except (ValueError, KeyError, IndexError) as exc:
                    problems.append(f"{node}: {exc}")
    for case, variants in {"UX5-UC-08-A-E02": {"consent_withdrawn", "profile_changed"},
                           "G18": {"original", "unknown", "wrong_key", "wrong_reference"}}.items():
        row = next(r for r in report["matrix"] if r["id"] == case)
        check({n.rsplit("[", 1)[-1].rstrip("]") for n in row["nodes"]} == variants, case + ": variants")
    return problems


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


def build_report(directory, meta, jobs):
    return (linux_report if meta["lane"] == "linux" else windows_report)(directory, meta, jobs)


def verify(directory, meta):
    """Return every red row. Raise when the originals are incomplete, altered or mixed."""
    receipt = read(directory / "receipt.json")
    require("error" not in receipt, "collector stopped: " + str(receipt.get("error")))
    require(receipt["identity"] == receipt["before"] == receipt["after"] == meta, "checkout/run mismatch")
    require(read(directory / "preflight.json") == meta and receipt["acceptance"] == "not_run", "preflight")
    require(receipt["files"] == inventory(directory), "artifact digest")
    lane = meta["lane"]
    jobs = receipt["jobs"]
    require(set(jobs) <= set(GROUPS[lane]), "groups")
    problems = [group + ": not run" for group in GROUPS[lane] if group not in jobs]
    for group, job in jobs.items():
        log = (directory / (group + ".log")).read_text(encoding="utf8", errors="replace")
        header, _, body = log.partition("\n")
        require(json.loads(header) == dict(identity=meta, group=group, command=job["command"]), "log binding")
        if job["exit"] != 0:
            problems.append(f"{group}: exit {job['exit']}")
        elif group in ["layout", "delivery", "dom"]:
            validate_tap(body, {"layout": 3, "dom": 59}.get(group, 1))
    require(receipt["report"] == build_report(directory, meta, jobs), "report mismatch")
    items = receipt["report"]["items"]
    problems += [f"{i['id']}: {i['result']}" for i in items if i["result"] != "passed"]
    if lane == "linux":
        problems += validate_linux(directory, receipt["report"])
    else:
        result = subprocess.run(["node", HERE / "delivery.mjs", "verify", directory, json.dumps(meta)],
                                capture_output=True, text=True, encoding="utf8")
        if result.returncode:
            rows = [i for i in items if i["id"].startswith("browser:")]
            require(len(rows) == 8 and any(i["result"] != "passed" for i in rows), "browser evidence: " + result.stderr)
            problems.append("browser evidence: " + result.stderr)
    return items, problems


def table(lane, items):
    def cell(value):
        return str(value or "").replace("|", "\\|").replace("\n", " ")[:240]
    for i in items:
        request = i.get("request") or {}
        print("| " + " | ".join(map(cell, [lane, i["id"], i["result"], i.get("at"), i.get("message"),
              " ".join(str(request.get(k, "")) for k in ("method", "path", "status")).strip(),
              i.get("category"), i.get("owner"), i.get("reason")])) + " |")


def collect(directory, meta):
    lane = meta["lane"]
    jobs = {}
    receipt = dict(identity=meta, source="synthetic", jobs=jobs, before=checkout(meta),
                   acceptance="not_run", missing=["UX5-RESEARCH", "UX5-SUBSCRIPTION",
                   "LegendFlow pinned contract and channel receipts", "approved historical reading policy"])
    require(read(directory / "preflight.json") == meta, "preflight missing or changed")
    require(not any((directory / (k + ".log")).exists() for k in GROUPS[lane]), "reused output")
    try:
        run_groups(directory, meta, jobs)
        receipt["report"] = build_report(directory, meta, jobs)
        receipt["after"] = checkout(meta)
    except Exception as exc:
        receipt["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        receipt["files"] = inventory(directory)
        write(directory / "receipt.json", receipt)


def run_groups(directory, meta, jobs):
    lane = meta["lane"]
    product = Path("product").resolve()
    admin = product / "apps/admin"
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
        else:
            run("browser", ["node", HERE / "delivery.mjs", "collect", directory, json.dumps(meta)])
            run("delivery", node + ["--import", "tsx", "tests/delivery.mjs"], admin)
            if lane == "msedge":
                run("layout", node + ["tests/delivery-monitor-layout.mjs"], admin)


def judge(root, metas):
    """0 only when every row passed. 1 for red rows, 2 for evidence that cannot be trusted."""
    code = 0
    print("| 平台 | 項目 | 結果 | 停止位置 | 訊息 | 最後請求 | 歸因 | 接回 | 依據 |\n" + "|---" * 9 + "|")
    problems = []
    for meta in metas:
        lane = meta["lane"]
        try:
            items, red = verify(root(lane), meta)
        except Exception as exc:
            code = 2
            problems.append(f"{lane}: UNTRUSTED {type(exc).__name__}: {exc}")
            continue
        table(lane, items)
        code = max(code, int(bool(red)))
        problems += [f"{lane}: {p}" for p in red]
    print("\n".join(problems), file=sys.stderr)
    print("Synthetic checks only. UX5-DELIVERY external acceptance not run.")
    return code


def main(mode, *args):
    if mode == "verify":
        tool, run, attempt, root = args
        return judge(lambda lane: Path(root) / lane, [identity(tool, run, attempt, lane) for lane in LANES])
    meta = identity(*(os.environ[k] for k in ["TOOL_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "LANE"]))
    directory = Path("evidence").resolve()
    if mode == "preflight":
        require(os.environ["PRODUCT_SHA"] == PIN and not list(directory.iterdir()), "pin/output")
        write(directory / "preflight.json", checkout(meta))
    elif mode == "collect":
        collect(directory, meta)
        return judge(lambda lane: directory, [meta])
    else:
        raise ValueError(mode)


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
