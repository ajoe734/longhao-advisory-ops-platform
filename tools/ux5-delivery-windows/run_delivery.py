"""Hosted collector and offline reader. Also loaded as a read-only pytest observer."""
import ast
import contextlib
import dis
import functools
import hashlib
import importlib
import inspect
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import Counter
from types import SimpleNamespace
from urllib.parse import parse_qsl

HERE = Path(__file__).resolve().parent
PIN = "b922c77ee17be4fad2eca39dbaf1cd60c9a6e480"
M08 = "tests/modules/publication"
M09 = "tests/modules/legendflow_delivery"
MODULES = {"M08": M08, "M09": M09}
PROBE_SHA = "38036c926cf005cf3c1fec0ced17d52d22d4a85dafd719dbee6a7ff7100ca5f9"
# The pinned tests of the steps below, kept beside the results that name their lines.
SOURCES = {"test_gaps.py": PROBE_SHA,
           "test_uc08.py": "f88449abe4490152f8338181ef3aa72f179b9b190bba710ac27011ddaf0439f9",
           "test_g18.py": "83cb6ea7a56eba56fcce801a69f0fb2c1f950702210d8c43d0127cc1f88bd2d9"}
COPIED = {"test_uc08.py": M09 + "/test_ux5_delivery_subflow_behavior.py",
          "test_g18.py": "tests/modules/recovery/probe_ux5_open_gaps.py"}
# How many cases the pinned product has, and the digest of their sorted names. A
# renamed, missing or extra case, or another choice of PG cases, is another round.
FIXED = {
    "M08": (240, "0b8f4d6c23f565666ca5c2591ef15ba6169435f3878eaf37550fbcf7d9dc83ee"),
    "M08:pg": (55, "85d200c95af6158f35309a9eaab7fb1c0645ede170958f496257fc5b3a0d1992"),
    "M09": (419, "1b1db813d751ddf9f08ed3cdc889cbf23e2679ebe8ade1752d2d897208ba1c9b"),
    "M09:pg": (162, "d04fb72041791e5bd999b2aaf221b8253416abd5c2a0afaf5ce8238204b87d44"),
    "gaps": (11, "a54924bb90e4fdf42bb5dd9056efaee7c72c56128e90b96f4a457714a9438d81"),
    "restore": (4, "94ef30bd1df1512cc717bcc20fa76321222f4d64591f9529f50485bfaf990896"),
    "dom": (59, "59b4cc8bd9710202382bf75ff71fd115d621d9428f4b1c146267422467b18332"),
    "delivery": (1, "7adeda54c17d33a3890228ba223233a18cbe7b72cb9d5f242127c2f6d6b9b2d9"),
    "layout": (3, "1f0d0dbcd02886b58fb0a36e364c6d5301cdc9ff52f877e9a21ecb6f0c170a10"),
}
GAPS = ["g1", "g2", "g3", "g4a", "g4b", "g4c", "g5", "g6", "g7", "g8", "g9"]
CASES = [f"{flow}-{case}" for flow in "ABCD" for case in
         (["N01", "E01", "E02", "E03"] if flow == "C" else ["N01", "E01", "E02"])]
# References are to independently observed states, not a browser pass for a whole flow.
# Probes follow the DEV-15 gap table and the DEV-18 backfill of the pinned product.
COVERAGE = {
    "A-N01": (["全部成功"], "RESEARCH 正式版與 CRM 採納授權", ["g1", "g2"]),
    "A-E01": (["權益不符"], "SUBSCRIPTION 恢復事件", ["g4a"]),
    "A-E02": (["權益不符"], "本人目的撤回與 Profile 來源、S09.2／S10.1 新判斷", []),
    "B-N01": (["部分未知"], "正式主管角色與通路原件", ["g3", "g4c", "g18"]),
    "B-E01": ([], "轉研究重審動線與畫面", ["g4b", "g4c"]),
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
SAMPLES = ["UAT 未提供", "short", "long", "delivery.mjs"]
# The rows of delivery.mjs: the eight states of the specification, and with a further
# suffix what a state needs beside its own picture.
BROWSER = ["S08.1-全部成功", "S08.1-部分未知", "S08.1-部分未知-舊版重讀", "S08.1-權益不符", "S08.1-權益不符-檢查時點",
           "S08.1-報告連結不可讀", "S08.2-修訂待簽", "S08.2-修訂待簽-無更正權", "S08.2-修訂待簽-無讀取權",
           "S08.2-撤回完成", "S08.2-通知部分失敗", "S08.2-舊連結權益不足"]
# Without a formal entry in the pinned product a picture is no pass, whatever it shows.
NO_ENTRY = {"S08.1-權益不符-檢查時點": "UX5-DELIVERY", "S08.2-修訂待簽": "UX5-RESEARCH 簽署接回、UX5-DELIVERY 停止待送",
            "S08.2-舊連結權益不足": "UX5-DELIVERY"}
GROUPS = {"linux": ["pg16", "M08", "M09", "gaps", "restore", "dom"],
          "chrome": ["delivery", "browser"], "msedge": ["delivery", "layout", "browser"]}
# Matrix rows that belong to a group without carrying its name.
OWNED = {"gaps": [g.upper() for g in GAPS], "restore": ["G18"], "M09": ["UX5-UC-08-" + c for c in CASES]}

# The record a follow-up commit pastes into README. Only a complete, self-consistent
# record of all three lanes lets that commit skip a second collection.
README = "tools/ux5-delivery-windows/README.md"
RESULTS = ["passed", "failed", "error", "skipped", "not_run"]
COUNTS = ["total", "ran"] + RESULTS
# M08 publishes at two places: at first, and again only after the broker confirmed that the original was never sent.
OPS = ["M08 publish", "M08 republish", "M08 lookup", "M09 send", "M09 lookup", "M09-status publish", "M09-status lookup"]
ASKED = ["未觀測", "觀測零次", "有送查"]
FIELDS = ["工具 SHA（A）", "產品 SHA", "run", "attempt", "收據 SHA-256", "collect 退出碼", "其他問題"]
HEADS = [["欄位", "值"], ["組別", "退出碼", "總數", "實跑", "通過", "失敗", "錯誤", "略過", "未執行"],
         ["項目", "結果", "停止位置", "歸因", "接回"],
         ["版面樣本", "欄位", "內容寬 px", "可視寬 px", "右移後 px", "理由欄", "可查詢"]]
# Linux has the traffic of M08 and M09 where the browsers have their measurements.
TRAFFIC_HEAD = ["送查", *ASKED, *OPS, "子行程"]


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
# the sends and lookups that reach the fake channel, on every thread. Never persist
# credentials, request bodies or headers other than the synthetic command key,
# version and replay marker. Of a query and a response only the named fields.
samples = {}
collection = []
watching = None
TOOL_ID = 4
QUERY = {"customer_id", "publication_id", "check_delivery_id", "state", "limit", "cursor", "as_of"}
RESPONSE = ("id", "version", "state", "code", "status", "publication_id", "customer_id")


def pytest_collection_finish(session):
    meta = json.loads(os.environ["META"])
    for item in session.items:
        # effects and traffic stay None for a case nobody watched. [] is an observed zero.
        samples[item.nodeid] = dict(identity=meta, phases={}, errors=[], requests=None, effects=None, lines=[],
                                    traffic=None, children=None,
                                    pg="pg" in item.fixturenames or "cluster" in item.fixturenames)
    global traffic
    traffic = Traffic(Path(os.environ["TRAFFIC"]))


def brief(response):
    try:
        body = json.loads(response.content)
    except ValueError:
        return {}

    def fields(data):
        return {k: data[k] for k in RESPONSE if isinstance(data.get(k), (str, int))}
    if not isinstance(body, dict):
        return {}
    items = body.get("items")
    return dict(fields(body), digest=hashlib.sha256(response.content).hexdigest(),
                **({"items": [fields(i) for i in items if isinstance(i, dict)]} if isinstance(items, list) else {}))


def originals(names):
    """The deliveries that B-N01 and G18 name themselves, by role: provider key and ID. The job has only an ID."""
    if "key_c" in names:
        ids = {m.provider_idempotency_key: m.id for m in names["messages"].values()}
        found = {role: [names[key], ids[names[key]]] for role, key in
                 [("delivered", "key_a"), ("unknown", "key_b"), ("failed", "key_c")]}
        return dict(found, job=[names["failed_job"].id]) if "failed_job" in names else found
    if "ref" in names and "original" in names:
        return dict(original=[names["key"], names["original"].id])
    return None


@contextlib.contextmanager
def observe(row, code, port, personas):
    """sys.monitoring sees every thread. A trace function would miss the server's."""
    from httpx._client import Client
    from unittest.mock import CallableMixin
    monitor, events = sys.monitoring, sys.monitoring.events
    counted = CallableMixin._increment_mock_call.__code__
    ops = {port.send.__code__: ("send", 2), port.lookup.__code__: ("lookup", 1)}
    order, line, home = itertools.count(), None, threading.get_ident()
    row.update(requests=[], effects=[])

    def effect(op, key):
        row["effects"].append(dict(op=op, key=str(key), line=line, seq=next(order),
                                   thread="test" if threading.get_ident() == home else "other"))

    def on_line(_, number):
        nonlocal line
        line = number
        row["lines"].append(number)
        found = originals(sys._getframe(1).f_locals)
        if found:
            row["facts"] = found

    def on_start(called, _):
        frame = sys._getframe(1)
        if called in ops:
            # A wrapping Mock was already counted below, also when it answers by itself.
            if Path(frame.f_back.f_code.co_filename).name != "mock.py":
                effect(ops[called][0], frame.f_locals["idempotency_key"])
            return
        wrapped = getattr(vars(frame.f_locals["self"]).get("_mock_wraps"), "__func__", None)
        if getattr(wrapped, "__code__", None) in ops:
            op, index = ops[wrapped.__code__]
            args = frame.f_locals["args"]
            effect(op, args[index] if len(args) > index else frame.f_locals["kwargs"]["idempotency_key"])

    def on_return(_, offset, response):
        req = response.request
        persona = personas.get(req.headers.get("authorization"))
        row["requests"].append(dict(actor=persona.key if persona else None, method=req.method, path=req.url.path,
            query={k: v for k, v in parse_qsl(req.url.query.decode()) if k in QUERY}, status=response.status_code,
            key=req.headers.get("idempotency-key"), version=req.headers.get("if-match"),
            replay=response.headers.get("idempotency-replayed"), response=brief(response), line=line, seq=next(order)))

    hooks = [(events.LINE, on_line, [code]), (events.PY_START, on_start, [*ops, counted]),
             (events.PY_RETURN, on_return, [Client.send.__code__])]
    monitor.use_tool_id(TOOL_ID, "ux5-delivery")
    try:
        for event, call, codes in hooks:
            monitor.register_callback(TOOL_ID, event, call)
            for target in codes:
                monitor.set_local_events(TOOL_ID, target, event)
        yield
    finally:
        # Freeing the id alone would leave the callbacks to the setup of the next test.
        for event, _, codes in hooks:
            monitor.register_callback(TOOL_ID, event, None)
            for target in codes:
                monitor.set_local_events(TOOL_ID, target, 0)
        monitor.free_tool_id(TOOL_ID)


# The product asks the outside world at these places only: M08 publishes and looks up its own events, M09 sends and
# looks up messages, and M09 publishes the status of its messages. Every test ends up here, whatever stands in for the
# broker or the provider, in whichever thread or process. What a test does to its own fake is no traffic of the product.
SITES = [("M08", "workers.tasks.publication.tasks", "OutboxPublisher", "_deliver",
          {"self.publisher.publish", "lookup_fn"}, ["publish", "lookup", "republish"]),
         ("M09-status", "workers.tasks.legendflow_delivery.tasks", "OutboxPublisher", "_deliver",
          {"self.publisher.publish", "self.publisher.lookup"}, ["publish", "lookup"]),
         ("M09", "modules.legendflow_delivery.service", "LegendflowDeliveryService", "process_job",
          {"self.channel_send.send"}, ["send"]),
         ("M09", "modules.legendflow_delivery.service", "LegendflowDeliveryService", "_lookup",
          {"self.channel_send.lookup"}, ["lookup"])]
TRAFFIC_ID = 3
# Python runs this before anything else in the processes that the tests spawn.
CHILD = "import sys\nif '--multiprocessing-fork' in sys.orig_argv:\n    import run_delivery\n    run_delivery.watch_child()\n"
traffic = None


def call_sites(function, calls, ops):
    """Offsets of these calls in one function, named in the order in which its source has them."""
    code = function.__code__
    tree = ast.parse(Path(code.co_filename).read_text(encoding="utf8"))
    places = {(n.lineno, n.end_lineno, n.col_offset, n.end_col_offset) for n in ast.walk(tree)
              if isinstance(n, ast.Call) and ast.unparse(n.func) in calls and n.lineno >= code.co_firstlineno}
    found = [i.offset for i in dis.get_instructions(code) if i.opname == "CALL" and i.positions and tuple(i.positions) in places]
    require(len(found) == len(ops), f"calls of {function.__qualname__}")
    return dict(zip(found, ops))


class Traffic:
    """Writes down each call at its start, so that a process that dies or an answer that never comes is kept too.

    Every process has its own file. The test it belongs to and the phase come from pytest's own variable, which
    a spawned process inherits. Of an answer only its kind is kept.
    """

    def __init__(self, directory):
        self.directory, self.home, self.count = directory, threading.main_thread().ident, itertools.count()
        self.sites, self.open, self.lock = {}, {}, threading.Lock()
        self.file = (directory / f"{os.getpid()}.jsonl").open("a", encoding="utf8")
        self.note(kind="process", child="--multiprocessing-fork" in sys.orig_argv)
        monitor, events = sys.monitoring, sys.monitoring.events
        monitor.use_tool_id(TRAFFIC_ID, "ux5-traffic")
        for event, call in [(events.CALL, self.on_call), (events.PY_START, self.on_start), (events.PY_RETURN, self.on_return)]:
            monitor.register_callback(TRAFFIC_ID, event, call)
        for port, module, owner, name, calls, ops in SITES:
            function = getattr(getattr(importlib.import_module(module), owner), name)
            self.sites[function.__code__] = (port, call_sites(function, calls, ops))
            monitor.set_local_events(TRAFFIC_ID, function.__code__, events.CALL)
        self.spawn = importlib.import_module("multiprocessing.popen_spawn_posix").Popen._launch.__code__
        monitor.set_local_events(TRAFFIC_ID, self.spawn, events.PY_START)

    def note(self, **fields):
        node, _, phase = os.environ.get("PYTEST_CURRENT_TEST", "").rpartition(" (")
        with self.lock:
            self.file.write(json.dumps(dict(fields, node=node, phase=phase.rstrip(")"), t=time.monotonic_ns())) + "\n")
            self.file.flush()

    def place(self, frame):
        """The innermost function of the test file on this thread, or else where the test itself waits."""
        file = os.environ.get("PYTEST_CURRENT_TEST", "").partition("::")[0]
        for start in (frame, sys._current_frames().get(self.home)):
            while start:
                if start.f_code.co_filename.replace(os.sep, "/").endswith("/" + file):
                    return f"{start.f_code.co_name}:{start.f_lineno}"
                start = start.f_back
        return None

    def on_call(self, code, offset, called, first):
        port, found = self.sites[code]
        if offset not in found:
            return sys.monitoring.DISABLE
        frame, events = sys._getframe(1), sys.monitoring.events
        # What answers may be a method, a Mock or a plain function. Of these only a method gets the port as an argument.
        inner = getattr(called, "__func__", called)
        mocked = not hasattr(inner, "__code__")
        me = frame.f_locals["self"]
        call = SimpleNamespace(n=next(self.count), port=port, op=found[offset], key=None,
                               target=getattr(type(called).__call__, "__code__", None) if mocked else inner.__code__,
                               bound=mocked or inner is not called or first is getattr(me, "publisher", getattr(me, "channel_send", None)))
        self.note(kind="call", n=call.n, port=port, op=call.op, at=self.place(frame),
                  thread="test" if threading.get_ident() == self.home else "other")
        self.open[id(frame)] = call
        if call.target:
            sys.monitoring.set_local_events(TRAFFIC_ID, call.target, events.PY_START | events.PY_RETURN)

    def asked(self, code, frame):
        """The open call of the product that this frame answers. To keep the frame of the product would keep its objects alive."""
        call = self.open.get(id(frame.f_back)) if frame.f_back and frame.f_back.f_code in self.sites else None
        return call if call and call.target is code else None

    def on_start(self, code, _):
        if code is self.spawn:
            return self.note(kind="spawn")
        frame = sys._getframe(1)
        call = self.asked(code, frame)
        if not call:
            return
        given = inspect.getargvalues(frame)
        values = [*map(given.locals.get, given.args)][call.bound:] + list(given.locals[given.varargs] if given.varargs else ())
        named = dict(zip(given.args, map(given.locals.get, given.args)), **(given.locals[given.keywords] if given.keywords else {}))
        # An event is published whole and looked up by its ID. A message has its key in either.
        index = 0 if call.port != "M09" else 2 if call.op == "send" else 1
        key = values[index] if len(values) > index else named.get("idempotency_key")
        call.key = key.get("event_id") if isinstance(key, dict) else key
        self.note(kind="key", n=call.n, key=call.key and str(call.key))

    def on_return(self, code, _, value):
        frame = sys._getframe(1)
        call = self.asked(code, frame)
        if call:
            del self.open[id(frame.f_back)]
            answer = str(getattr(value, "status", None) or getattr(value, "outcome", None) or value)
            other = getattr(value, "idempotency_key", None) not in (None, call.key)
            self.note(kind="answer", n=call.n, answer=answer + " for another key" * other)


def watch_child():
    global traffic
    traffic = Traffic(Path(os.environ["TRAFFIC"]))


def merge_traffic(directory, rows):
    """The files of all processes as one list for each test, in the order in which the calls began."""
    for row in rows.values():
        row.update(traffic=[], children=dict(spawned=0, watched=0))
    events = [(json.loads(line), path.stem) for path in directory.glob("*.jsonl") for line in path.read_text(encoding="utf8").splitlines()]
    calls, order = {}, {}
    for e, process in sorted(events, key=lambda e: e[0]["t"]):
        row = rows.get(e["node"])
        if e["kind"] in ("key", "answer"):
            calls[process, e["n"]][e["kind"]] = e[e["kind"]]
        elif row is None:
            require(e["kind"] == "process" and not e["child"], "traffic outside a test")
        elif e["kind"] == "call":
            # 0 is pytest itself. The others count for this test, in the order of their first call.
            seen = order.setdefault(e["node"], {str(os.getpid()): 0})
            call = calls[process, e["n"]] = dict(port=e["port"], op=e["op"], key=None, answer=None, phase=e["phase"], at=e["at"],
                                                 process=seen.setdefault(process, len(seen)), thread=e["thread"])
            row["traffic"].append(call)
        else:
            row["children"]["spawned" if e["kind"] == "spawn" else "watched"] += 1


def pytest_runtest_call(item):
    global watching
    if item.name.startswith(("test_uc08_", "test_g")):
        from longhao_platform.synthetic_identities import PERSONAS_BY_AUTHORIZATION
        from modules.legendflow_delivery.ports import FakeChannelSendPort
        watching = observe(samples[item.nodeid], item.obj.__code__, FakeChannelSendPort, PERSONAS_BY_AUTHORIZATION)
        watching.__enter__()


def pytest_exception_interact(node, call, report):
    trace = call.excinfo.traceback
    mine = [str(entry.path) == str(getattr(node, "path", "")) for entry in trace]
    last = max((i for i, own in enumerate(mine) if own), default=None)
    # Mock.assert_* and pytest.raises stop one frame below the assertion of the test itself.
    own = last is not None and all(Path(str(entry.path)).parts[-2:] == ("unittest", "mock.py")
                                   or "_pytest" in Path(str(entry.path)).parts for entry in trace[last + 1:])
    error = dict(phase=getattr(report, "when", None) or "collect", type=call.excinfo.typename, own=own,
                 line=None if last is None else trace[last].lineno + 1,
                 raised=f"{Path(str(trace[-1].path)).name}:{trace[-1].lineno + 1}",
                 message=str(call.excinfo.value)[:600])
    (samples[node.nodeid]["errors"] if node.nodeid in samples else collection).append(error)


def pytest_runtest_logreport(report):
    global watching
    if report.when == "call" and watching:
        watching.__exit__(None, None, None)
        watching = None
    sample = samples[report.nodeid]
    sample["phases"][report.when] = "skipped" if hasattr(report, "wasxfail") else report.outcome
    if report.when == "call":
        sample["duration"] = report.duration


def pytest_sessionfinish(session, exitstatus):
    merge_traffic(Path(os.environ["TRAFFIC"]), samples)
    write(Path(os.environ["RESULT"]), dict(identity=json.loads(os.environ["META"]),
          exit=int(exitstatus), collection=collection, samples=[dict(node=node, **s) for node, s in samples.items()]))


def asserted(error):
    """Only a claim of the test itself. A helper, seed or fixture that gives up proves nothing."""
    return error["phase"] == "call" and error["own"] and (
        error["type"] == "AssertionError" or error["type"] == "Failed" and error["message"].startswith("DID NOT RAISE"))


def outcome(row):
    phases = row["phases"]
    if "failed" in phases.values():
        errors = row.get("errors")
        return "failed" if errors and all(map(asserted, errors)) else "error"
    if "skipped" in phases.values():
        return "skipped"
    return "passed" if phases == dict(setup="passed", call="passed", teardown="passed") else "not_run"


def assess(rows):
    counts = Counter(map(outcome, rows))
    return dict(total=len(rows), ran=sum("duration" in r for r in rows), **{
        k: counts[k] for k in ["passed", "failed", "error", "skipped", "not_run"]})


def case_of(node):
    """A-N01, A-E02[profile_changed], g4a or g18[original]. None for any other test."""
    found = re.fullmatch(r"test_(?:uc08_([a-d])_([en]\d\d)|(g\d+[abc]?))_\w*?(\[\w+\])?", node.rsplit("::", 1)[-1])
    return found and (found[3] or f"{found[1]}-{found[2]}".upper()) + (found[4] or "")


# What the pinned tests exchange and send, in order: line of the test, who, request, key,
# If-Match, status, replay, result, and the record that came back as record@version/customer/
# publication. Of a list every row as record=state@version/customer/publication. Of the
# channel per line of the test and key what reached it, with "~" on another thread than that
# of the test. B-N01 and G18 begin with the originals the test names itself: role, whole
# provider key, record. Each record has its own number, in the order they first appear. "-"
# is a signed webhook, or a field that this answer does not have. A line that begins with a
# record continues the list.
STEPS = {
    "A-N01": """
        309 member-b POST /member-portfolio-workspaces/:15/authorization key=seed::16 if=1 200 replayed=false -@2
        309 member-a POST /member-portfolio-workspaces/:15/decisions/:17/adoption-reports key=seed::18 if=3 404 MEMBER_WORKSPACE_NOT_FOUND
        322 send~ :28::29:legendflow
        325 analyst GET /publications 200 [:28=published@1/-/-]
        332 member-a GET /deliveries 403 forbidden
        334 service-agent GET /deliveries 200 [:30=accepted@2/:1/:28]
        345 - POST /webhooks/message-receipts key=seed::31 202 replayed=false accepted
        346 - POST /webhooks/message-receipts key=seed::32 202 replayed=false duplicate
        349 - POST /webhooks/message-receipts key=seed::33 202 replayed=false accepted
        352 service-agent GET /deliveries 200 [:30=delivered@4/:1/:28]
        360 member-b GET /member/reports/:23/access 403 report_access_not_entitled
        365 member-a GET /member/reports/:23/access 200
        366 member-b GET /member/reports/:23/access 200
        369 member-b GET /member/feed 200 []
        370 delivery-operator GET /deliveries 200 [:30=delivered@4/:1/:28]
    """,
    "A-E01": """
        384 delivery-operator GET /deliveries 200 [:17=queued@1/:1/:18 :19=queued@1/:5/:18]
        393 contract-operator POST /contracts/:4/termination key=seed::20 if=2 200 replayed=false terminated :4@3/:1/-
        395 send :18::21:legendflow
        399 delivery-operator GET /deliveries 200 [:17=suppressed@2/:1/:18 :19=accepted@2/:5/:18]
        407 member-a GET /member/feed 200 []
        408 member-a GET /member/reports/:12/access 403 report_access_not_entitled
        409 member-b GET /member/feed 200 [-=published@-/-/:18]
        412 member-b GET /member/reports/:12/access 200
    """,
    "A-E02[consent_withdrawn]": """
        426 member-b POST /member-portfolio-workspaces/:15/authorization key=seed::16 if=1 200 replayed=false -@2
        426 member-a POST /member-portfolio-workspaces/:15/decisions/:17/adoption-reports key=seed::18 if=3 404 MEMBER_WORKSPACE_NOT_FOUND
        440 send~ :29::30:legendflow
        447 member-b GET /member/reports/:24/access 200
        465 analyst GET /publications 200 [:29=published@1/-/- :38=published@1/-/-]
        475 member-b POST /member-portfolio-workspaces/:15/authorization key=seed::39 if=4 200 replayed=false -@5
        487 delivery-operator GET /deliveries 200 [:40=accepted@2/:1/:29 :41=suppressed@2/:12/:38]
        496 member-b GET /member/feed 200 []
        497 member-b GET /member/reports/:34/access 403 report_access_not_entitled
        500 member-b GET /member/reports/:24/access 200
    """,
    "A-E02[profile_changed]": """
        426 member-b POST /member-portfolio-workspaces/:15/authorization key=seed::16 if=1 200 replayed=false -@2
        426 member-a POST /member-portfolio-workspaces/:15/decisions/:17/adoption-reports key=seed::18 if=3 404 MEMBER_WORKSPACE_NOT_FOUND
        440 send~ :29::30:legendflow
        447 member-b GET /member/reports/:24/access 200
        465 analyst GET /publications 200 [:29=published@1/-/- :38=published@1/-/-]
        479 cms-operator PATCH /customers/:12 key=seed::39 if=6 200 replayed=false active :12@7
        487 delivery-operator GET /deliveries 200 [:40=accepted@2/:1/:29 :41=suppressed@2/:12/:38]
        496 member-b GET /member/feed 200 []
        497 member-b GET /member/reports/:34/access 403 report_access_not_entitled
        500 member-b GET /member/reports/:24/access 200
    """,
    "B-N01": """
        delivered :1::2:legendflow :3
        unknown :1::4:legendflow :5
        failed :1::6:legendflow :7
        job :8
        541 send :1::2:legendflow
        541 send,lookup*5 :1::4:legendflow
        541 send*5 :1::6:legendflow
        552 delivery-operator GET /deliveries 200 [:3=accepted@2/:9/:1 :5=unknown@6/:13/:1 :7=failed@6/:17/:1]
        553 - POST /webhooks/message-receipts key=seed::29 202 replayed=false accepted
        554 delivery-operator GET /deliveries 200 [:3=delivered@3/:9/:1 :5=unknown@6/:13/:1 :7=failed@6/:17/:1]
        570 delivery-supervisor GET /deliveries 403 forbidden
        571 delivery-supervisor POST /deliveries/:5/reconciliation key=sup-rec-denied if=6 403 forbidden
        583 delivery-operator POST /dead-letters/:8/redrive key=op-redrive-denied if=1 403 forbidden
        590 lookup~ :1::4:legendflow
        590 delivery-operator POST /deliveries/:5/reconciliation key=seed::30 if=6 202 replayed=false unknown :5@7/:13/:1
        603 lookup~ :1::4:legendflow
        603 delivery-operator POST /deliveries/:5/reconciliation key=seed::31 if=7 202 replayed=false accepted :5@8/:13/:1
        624 delivery-supervisor POST /dead-letters/:8/redrive key=ux5-dev15-redrive-c if=1 202 replayed=false accepted
        627 delivery-supervisor POST /dead-letters/:8/redrive key=ux5-dev15-redrive-c if=1 202 replayed=true accepted
        634 send :1::6:legendflow
        642 delivery-operator GET /deliveries 200 [:3=delivered@3/:9/:1 :5=accepted@8/:13/:1 :7=accepted@7/:17/:1]
    """,
    "B-E01": """
        679 send*5 :13::14:legendflow
        686 delivery-supervisor POST /dead-letters/:15/redrive key=seed::16 if=1 409 content_expired_cannot_redrive
        709 send~ :23::24:legendflow
        710 delivery-operator GET /deliveries 200 [:25=failed@6/:1/:13 :26=accepted@2/:1/:23]
    """,
    "B-E02": """
        727 send~ :13::14:legendflow
        728 delivery-operator GET /deliveries 200 [:15=accepted@2/:1/:13]
        729 - POST /webhooks/message-receipts key=seed::16 202 replayed=false accepted
        731 delivery-operator GET /deliveries?state=failed 200 []
        732 delivery-operator GET /deliveries?state=delivered 200 [:15=delivered@3/:1/:13]
        738 delivery-supervisor POST /dead-letters/:17/redrive key=seed::18 if=1 409 job_not_dead_letter
    """,
    "C-N01": """
        780 send :17::18:legendflow
        781 delivery-operator GET /deliveries 200 [:19=accepted@2/:1/:17 :20=queued@1/:5/:17]
        782 - POST /webhooks/message-receipts key=seed::21 202 replayed=false accepted
        785 analyst GET /publications/:17 200 published :17@1
        792 analyst POST /publications/:17/withdrawal key=analyst-cannot-withdraw if=1 403 forbidden
        804 send~ withdrawn_notice::17::18
        804 compliance-supervisor POST /publications/:17/withdrawal key=ux5-dev15-withdraw-c-n01 if=1 200 replayed=false withdrawn :17@2
        805 compliance-supervisor POST /publications/:17/withdrawal key=ux5-dev15-withdraw-c-n01 if=1 200 replayed=true withdrawn :17@2
        815 delivery-operator GET /deliveries 200 [:19=delivered@3/:1/:17 :20=suppressed@2/:5/:17 :22=accepted@2/:1/:17]
        822 member-a GET /member/reports/:12/access 403 report_access_not_entitled
        823 member-b GET /member/reports/:12/access 403 report_access_not_entitled
        824 member-a GET /member/feed 200 []
        827 send~ :29::30:legendflow
        827 send~ :29::31:legendflow
        828 send~ :38::39:legendflow
        828 send~ :38::40:legendflow
        830 analyst GET /publications/:29 200 published :29@1
        836 analyst POST /publications/:29/correction-links key=analyst-cannot-correct if=1 403 forbidden
        841 analyst-reviewer POST /publications/:29/correction-links key=seed::41 if=1 200 replayed=false corrected :29@2
        848 delivery-operator GET /deliveries 200 [:19=delivered@3/:1/:17 :20=suppressed@2/:5/:17 :22=accepted@2/:1/:17
            :42=accepted@2/:1/:29 :43=accepted@3/:1/:38 :44=accepted@2/:5/:29 :45=accepted@3/:5/:38]
        854 member-a GET /member/feed 200 [-=corrected@-/-/:29 -=published@-/-/:38]
        858 member-a GET /member/reports/:25/access 403 report_access_not_entitled
        859 member-a GET /member/reports/:34/access 200
    """,
    "C-E01": """
        867 send~ :13::14:legendflow
        869 analyst GET /publications/:13 200 published :13@1
        893 analyst GET /publications 200 [:13=published@1/-/-]
        895 analyst-reviewer POST /publications/:13/correction-links key=seed::16 if=1 422 replacement_not_found
        909 analyst GET /publications/:13 200 published :13@1
        911 send~ :23::24:legendflow
        913 analyst-reviewer POST /publications/:13/correction-links key=seed::25 if=1 200 replayed=false corrected :13@2
        924 analyst GET /publications/:13 200 corrected :13@2
    """,
    "C-E02": """
        935 send~ :13::14:legendflow
        936 member-a GET /member/reports/:8/access 200
        938 analyst GET /publications/:13 200 published :13@1
        941 compliance-supervisor POST /publications/:13/withdrawal key=seed::15 if=1 200 replayed=false withdrawn :13@2
        955 member-a GET /member/reports/:8/access 403 report_access_not_entitled
        958 member-a GET /member/reports/:8/access 403 report_access_not_entitled
        959 compliance-supervisor POST /publications/:13/withdrawal key=seed::16 if=2 409 publication_terminal
        973 send~ :23::24:legendflow
        976 analyst-reviewer POST /publications/:13/correction-links key=seed::25 if=2 409 publication_not_correctable
        989 member-a GET /member/reports/:19/access 200
        990 analyst GET /publications/:13 200 withdrawn :13@2
        994 analyst GET /publications?state=withdrawn 200 [:13=withdrawn@2/-/-]
        998 member-a GET /member/reports/:8/access 403 report_access_not_entitled
    """,
    "C-E03": """
        1007 send~ :17::18:legendflow
        1007 send~ :17::19:legendflow
        1008 contract-operator POST /contracts/:4/termination key=seed::20 if=2 200 replayed=false terminated :4@3/:1/-
        1011 send~ :27::28:legendflow
        1013 analyst GET /publications/:17 200 published :17@1
        1014 analyst-reviewer POST /publications/:17/correction-links key=seed::29 if=1 200 replayed=false corrected :17@2
        1027 contract-operator GET /customers/:1/entitlements 200 [:30=revoked@3/:1/-]
        1032 analyst GET /publications/:27 200 published :27@1
        1035 delivery-operator GET /deliveries 200 [:31=accepted@2/:1/:17 :32=accepted@2/:5/:17 :33=accepted@3/:5/:27]
        1039 member-a GET /member/feed 200 []
        1042 analyst GET /publications/:17 200 corrected :17@2
        1045 service-agent GET /deliveries 200 [:31=accepted@2/:1/:17 :32=accepted@2/:5/:17 :33=accepted@3/:5/:27]
    """,
    "D-N01": """
        1062 send~ :17::18:legendflow
        1062 send~ :17::19:legendflow
        1063 send~ :26::27:legendflow
        1063 send~ :26::28:legendflow
        1073 member-b GET /member/reports/:12/access 403 report_access_not_entitled
        1074 member-a GET /member/reports/:12/access 200
        1075 member-b GET /member/reports/:12/access 200
    """,
    "D-E01": """
        1089 send~ :13::14:legendflow
        1090 delivery-operator GET /deliveries 200 [:15=accepted@2/:1/:13]
        1091 - POST /webhooks/message-receipts key=seed::16 202 replayed=false accepted
        1092 member-a GET /member/reports/:8/access 200
        1094 contract-operator POST /contracts/:4/termination key=seed::17 if=2 200 replayed=false terminated :4@3/:1/-
        1097 member-a GET /member/reports/:8/access 403 report_access_not_entitled
        1098 member-a GET /member/feed 200 []
        1100 service-agent GET /deliveries 200 [:15=delivered@3/:1/:13]
        1106 service-agent GET /publications/:13 200 published :13@1
        1109 analyst GET /report-versions/:8 200 signed :8@6
    """,
    "D-E02": """
        1116 member-b POST /member-portfolio-workspaces/:9/authorization key=seed::10 if=1 200 replayed=false -@2
        1116 member-a POST /member-portfolio-workspaces/:9/decisions/:11/adoption-reports key=seed::12 if=3 404 MEMBER_WORKSPACE_NOT_FOUND
        1119 member-a GET /member-portfolio-workspaces/:9 404 MEMBER_WORKSPACE_NOT_FOUND
        1131 send~ :22::23:legendflow
        1135 member-a GET /member/reports/:17/access 403 report_access_not_entitled
        1143 member-a GET /member/reports/:17/access 403 report_access_not_entitled
        1144 member-a GET /member/feed 200 []
        1147 analyst-2 GET /report-versions/:17 404 resource_not_found
        1150 member-b GET /member/reports/:17/access 200
        1154 member-b GET /member/feed 200 [-=published@-/-/:22]
        1158 service-agent GET /publications 200 [:22=published@1/-/-]
        1159 service-agent GET /deliveries 200 [:24=accepted@2/:6/:22]
    """,
    "g1": """
        33 member-b POST /member-portfolio-workspaces/:15/authorization key=seed::16 if=1 200 replayed=false -@2
        33 member-a POST /member-portfolio-workspaces/:15/decisions/:17/adoption-reports key=seed::18 if=3 404 MEMBER_WORKSPACE_NOT_FOUND
        40 send~ :28::29:legendflow
        42 member-b GET /member/reports/:23/access 403 report_access_not_entitled
    """,
    "g2": """
        49 send~ :13::14:legendflow
        50 sales GET /deliveries?customer_id=:1 403 forbidden
    """,
    "g3": """
        60 send~ :13::14:legendflow
        61 delivery-supervisor GET /deliveries 403 forbidden
    """,
    "g4a": """
        71 contract-operator GET /customers/:1/entitlements 200 [:13=active@2/:1/-]
        72 contract-supervisor POST /entitlements/:13/suspension key=seed::14 if=2 200 replayed=false suspended :13@3/:1/-
        76 delivery-operator GET /deliveries 200 [:15=suppressed@2/:1/:16]
    """,
    "g4b": """
        95 send*5 :13::14:legendflow
    """,
    "g4c": """
        121 send*5 :13::14:legendflow
        126 delivery-supervisor POST /dead-letters/:15/redrive key=gap-g4c-key if=1 409 report_not_readable
    """,
    "g5": """
        141 send~ :13::14:legendflow
        142 delivery-operator GET /deliveries 200 [:15=accepted@2/:1/:13]
        143 - POST /webhooks/message-receipts key=seed::16 202 replayed=false accepted
        144 analyst GET /publications/:13 200 published :13@1
        145 send~ withdrawn_notice::13::14
        145 compliance-supervisor POST /publications/:13/withdrawal key=seed::17 if=1 200 replayed=false withdrawn :13@2
        150 delivery-operator GET /deliveries 200 [:15=delivered@3/:1/:13 :18=accepted@2/:1/:13]
    """,
    "g6": """
        157 send~ :13::14:legendflow
        158 send~ :21::22:legendflow
        159 delivery-operator GET /deliveries?publication_id=:13 200 [:23=accepted@2/:1/:13]
    """,
    "g7": """
        166 send~ :13::14:legendflow
        167 delivery-operator GET /deliveries 200 [:15=accepted@2/:1/:13]
        168 - POST /webhooks/message-receipts key=seed::16 202 replayed=false accepted
        169 contract-operator POST /contracts/:4/termination key=seed::17 if=2 200 replayed=false terminated :4@3/:1/-
        171 analyst GET /publications/:13 200 published :13@1
        172 send~ withdrawn_notice::13::14
        172 compliance-supervisor POST /publications/:13/withdrawal key=seed::18 if=1 200 replayed=false withdrawn :13@2
        177 delivery-operator GET /deliveries 200 [:15=delivered@3/:1/:13 :19=accepted@2/:1/:13]
        178 member-a GET /member/feed 200 []
    """,
    "g8": """
        186 send~ :17::18:legendflow
        186 send~ :17::19:legendflow
        190 member-a GET /member/reports/:12/access 403 report_access_not_entitled
        191 contract-operator GET /customers/:5/entitlements 200 [:20=active@2/:5/-]
        192 contract-supervisor POST /entitlements/:20/suspension key=seed::21 if=2 200 replayed=false suspended :20@3/:5/-
        195 member-b GET /member/reports/:12/access 403 report_access_not_entitled
        196 analyst GET /publications/:17 200 published :17@1
        197 compliance-supervisor POST /publications/:17/withdrawal key=seed::22 if=1 200 replayed=false withdrawn :17@2
        201 member-a GET /member/reports/:12/access 403 report_access_not_entitled
    """,
    "g9": """
        208 send~ :13::14:legendflow
        209 contract-operator POST /contracts/:4/termination key=seed::15 if=2 200 replayed=false terminated :4@3/:1/-
        211 member-a GET /member/reports/:8/access 403 report_access_not_entitled
    """,
    "g18[original]": """
        original :1::2:legendflow :3
        45 send :1::2:legendflow
        62 lookup :1::2:legendflow
    """,
    "g18": """
        original :1::2:legendflow :3
        45 send :1::2:legendflow
        62 lookup :1::2:legendflow
        71 lookup :1::2:legendflow
    """,
}
# What the product asks in the tests of M08 and M09, as this observer recorded it of the pinned product. A test that is
# not listed asks nothing. One line for each original: who, the key as in STEPS, then the line of the test (or of the
# function in its file) with the question and its answer. "-" is an answer that never came, "~" another thread, "#1"
# a spawned process. A name has "pg" for a PostgreSQL case and "+2" for two processes that it spawns. Names in a row
# share the lines below them, and "or" begins what a race can leave instead.
TRAFFIC = """
"""
# The tests in which two workers compete without a fixed order.
RACES = {"test_cross_process_physical_journal_race_publishes_once", "test_cross_process_stale_confirmed_not_sent_resends_once",
         "test_outbox_two_restored_repositories_share_one_claim"}
WATCHED = re.compile(r"/(deliveries|publications|dead-letters|member/(feed|reports)|webhooks/message-receipts)\b"
                     r"|/(termination|suspension|entitlements|authorization)$")


UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# The roles of B-N01 and G18, in the order in which their records are numbered.
FACTS = {"B-N01": ["delivered", "unknown", "failed", "job"], "g18": ["original"]}


def is_step(request):
    """Seeding polls its own reports and tries the acceptance until the gates open. That is no step."""
    return bool(WATCHED.search(request["path"]) or request["method"] == "PATCH" or request["response"].get("state") == "signed"
                or request["status"] >= 400 and not request["path"].endswith("/company-acceptance"))


def etag(value):
    """The version in If-Match. legendflow_delivery/http.py _if_match takes nothing but a strong integer ETag."""
    found = re.fullmatch(r'"([1-9]\d*)"', value)
    return found[1] if found else f"invalid:{value}"


def trail(row):
    """The recorded exchanges of one test in the form of STEPS."""
    names, lines, effects = {}, [], {}

    def short(text):
        return UUID.sub(lambda m: ":" + str(names.setdefault(m[0], len(names) + 1)), str(text))

    def flush():
        # One line of a test may send for several members, in an order left to random IDs. That of one key counts.
        for (at, key), ops in sorted(effects.items(), key=lambda e: [int(n) for n in re.findall(r":(\d+)", e[0][1])]):
            runs = [(op, len(list(run))) for op, run in itertools.groupby(ops)]
            lines.append(f"{at} " + ",".join(op + (f"*{n}" if n > 1 else "") for op, n in runs) + " " + key)
        effects.clear()

    def order(i):
        return [names.get(i.get(k), len(names) + 1) for k in ("id", "customer_id", "publication_id")] + [
            str(i.get(k)) for k in ("state", "version")]

    def owner(i):
        return "".join("/" + short(i.get(k, "-")) for k in ("customer_id", "publication_id"))

    def entry(i):
        return f"{short(i.get('id', '-'))}={i.get('state', '-')}@{i.get('version', '-')}{owner(i)}"
    for role in FACTS.get(case_of(row["node"]).partition("[")[0], []):
        lines.append(" ".join([role, *map(short, row["facts"][role])]))
    for e in sorted(row["requests"] + row["effects"], key=lambda e: e["seq"]):
        if "op" in e:
            if any(at != e["line"] for at, _ in effects):
                flush()
            effects.setdefault((e["line"], short(e["key"])), []).append(e["op"] + "~" * (e["thread"] != "test"))
            continue
        path, body = short(e["path"].removeprefix("/api/v1")), e["response"]
        if not is_step(e):
            continue
        flush()
        query = "&".join(f"{k}={short(v)}" for k, v in sorted(e["query"].items()))
        step = [e["line"], e["actor"] or "-", e["method"], path + ("?" + query if query else ""),
                e["key"] and "key=" + short(e["key"]), e["version"] and "if=" + etag(e["version"]), e["status"],
                e["replay"] and "replayed=" + e["replay"],
                "/".join(str(body[k]) for k in ("code", "state", "status") if k in body and body[k] != e["status"])]
        if {"id", "version", "customer_id", "publication_id"} & body.keys():
            step.append(f"{short(body.get('id', '-'))}@{body.get('version', '-')}"
                        + (owner(body) if {"customer_id", "publication_id"} & body.keys() else ""))
        if "items" in body:
            step.append("[" + " ".join(map(entry, sorted(body["items"], key=order))) + "]")
        lines.append(" ".join(str(part) for part in step if part))
    flush()
    return lines


def required_lines(source, function):
    """Line spans of the statements a finished test must have passed. Of an if either branch."""
    def spans(body):
        found = []
        for node in body:
            inner = list(getattr(node, "body", [])) if isinstance(node, (ast.With, ast.For)) else []
            head = inner[0].lineno - 1 if inner else node.end_lineno
            if isinstance(node, ast.If):
                found.append([[(node.lineno, node.test.end_lineno)] + spans(part) for part in (node.body, node.orelse)])
                continue
            if isinstance(node, ast.FunctionDef):
                head = node.body[0].lineno - 1
            if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
                found.append((node.lineno, max(head, node.lineno)))
            found += spans(inner)
        return found
    tree = ast.parse(source)
    return spans(next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == function).body)


def covered(spans, lines):
    """The first statement without a recorded line, or None."""
    for span in spans:
        if isinstance(span, list):
            missed = [covered(branch, lines) for branch in span]
            if all(missed):
                return min(missed)
        elif not any(span[0] <= n <= span[1] for n in lines):
            return span[0]
    return None


def check_steps(row):
    """Raise when the record of a watched test does not show what its pinned source does."""
    case = case_of(row["node"])
    requests, effects = row["requests"], row["effects"]
    require(effects is not None and requests is not None, "not observed")
    # Both lists were written as things happened, with one count for the two of them.
    order = [[e["seq"] for e in part] for part in (requests, effects)]
    require(all(part == sorted(part) for part in order) and sorted(sum(order, [])) == list(range(len(requests + effects))),
            "order of the record")
    require(all(e["thread"] in ("test", "other") for e in effects), "thread of an effect")
    facts = row.get("facts", {})
    require(list(facts) == FACTS.get(case.partition("[")[0], []) and all(
        UUID.fullmatch(found[-1]) and all(map(UUID.search, found)) for found in facts.values()), "originals of the test")
    commands = {}
    for r in requests:
        if r["method"] == "GET":
            continue
        require(r["key"] and (r["status"] >= 400 or r["replay"] in ("false", "true")), f"line {r['line']}: command without its key")
        if not is_step(r):
            continue
        first = commands.setdefault(r["key"], r)
        same = all(r[k] == first[k] for k in ("actor", "method", "path", "version", "status", "response"))
        require(first is not r and same if r["replay"] == "true" else first is r, f"line {r['line']}: replay")
    expected = STEPS.get(case) or STEPS[case.partition("[")[0]]
    for a, e in itertools.zip_longest(trail(row), re.sub(r"\n +(?=[:\]])", " ", expected.strip()).splitlines()):
        require(a == (e and e.strip()), f"step {e and e.strip()}, recorded {a}")


def module_of(row):
    return next((name for name, path in MODULES.items() if row["node"].startswith(path + "/")), None)


def stages(row):
    """What the product asked in one test about each original, one line for each, in the order in which it asked."""
    names, asked = {}, {}
    test = row["node"].partition("::")[2].partition("[")[0]
    calls = row["traffic"]
    if test in RACES:
        # Here two workers compete. The one that publishes counts as the first, so that only what each of them did can differ.
        first = next((c["process"] for c in calls if c["process"] and c["op"] != "lookup"), 0)
        calls = [dict(c, process=c["process"] and 1 + (c["process"] != first)) for c in calls]
        calls.sort(key=lambda c: c["process"] or c["op"] == "lookup" and c["thread"] == "other")
    for c in calls:
        key = UUID.sub(lambda m: ":" + str(names.setdefault(m[0], len(names) + 1)), c["key"])
        place = ("" if c["phase"] == "call" else c["phase"] + " ") + str(c["at"]).removeprefix(test + ":")
        asked.setdefault(f"{c['port']} {key}", []).append(
            f"{place} {c['op']}{'~' * (c['thread'] != 'test')}{'#%d' % c['process'] if c['process'] else ''}={c['answer'] or '-'}")
    return [key + " " + ", ".join(step + (f" *{n}" if n > 1 else "") for step, n in
                                  ((step, len(list(run))) for step, run in itertools.groupby(steps))) for key, steps in asked.items()]


def check_traffic(row):
    """Raise when the product did not ask outside what its pinned source asks in this test, or when nobody saw it."""
    calls, children = row["traffic"], row["children"]
    require(calls is not None and children is not None, "traffic not observed")
    require(children["spawned"] == children["watched"], f"traffic of a process not observed: {children}")
    require(all(f"{c['port']} {c['op']}" in OPS and c["key"] and type(c["key"]) is str and c["thread"] in ("test", "other")
                and c["phase"] in ("setup", "call", "teardown") and c["process"] in range(children["watched"] + 1) for c in calls), "traffic")
    last = {}
    for c in calls:
        key, op = (c["port"], c["key"]), c["op"]
        said = last.setdefault(key, {})
        # An original whose result is unknown is looked up. It goes out again only when that says it never arrived.
        if op == "republish":
            require(said.get((c["process"], c["thread"])) == "confirmed_not_sent", f"published again without a confirmation: {key[1]}")
        said[c["process"], c["thread"]] = c["answer"]
    case = case_of(row["node"])
    if case:
        # The same calls as they reached the fake channel.
        seen = [(c["op"], c["key"], c["thread"]) for c in calls if c["port"] == "M09" and c["phase"] == "call"]
        require(seen == [(e["op"], e["key"], e["thread"]) for e in row["effects"]], "traffic differs from the effects")
    if module_of(row):
        expected = expected_traffic().get(row["node"], SimpleNamespace(pg=row["pg"], children=0, either=[[]]))
        require((row["pg"], children["watched"]) == (expected.pg, expected.children), "traffic of another test")
        require(stages(row) in expected.either, f"traffic {stages(row)}, expected {' or '.join(map(str, expected.either))}")


@functools.cache
def expected_traffic():
    """TRAFFIC by test."""
    found, names, file = {}, [], None
    for line in TRAFFIC.strip("\n").splitlines():
        text, depth = line.strip(), len(line) - len(line.lstrip())
        if depth == 0:
            file = text
        elif depth == 2:
            if names and names[-1].either != [[]]:
                names = []
            name, pg, children = re.fullmatch(r"(.*?)( pg)?(?: \+(\d+))?", text).groups()
            names.append(SimpleNamespace(pg=bool(pg), children=int(children or 0), either=[[]]))
            require(f"{file}::{name}" not in found, "TRAFFIC names a test twice: " + name)
            found[f"{file}::{name}"] = names[-1]
        else:
            for one in names:
                one.either.append([]) if text == "or" else one.either[-1].append(text)
    return found


def expected_sums(name):
    """The least and the most that one group of green tests shows in the record: tests that ask, each question, processes."""
    group, _, pg = name.partition(":")
    tests = [t for node, t in expected_traffic().items() if node.startswith(MODULES[group] + "/") and (t.pg or not pg)]

    def asked(lines):
        found = Counter()
        for port, _, steps in (line.split(" ", 2) for line in lines):
            for op, times in re.findall(r" (\w+)~?(?:#\d+)?=[^,*]*(?:\*(\d+))?", " " + steps):
                found[f"{port} {op}"] += int(times or 1)
        return found
    counts = [list(map(asked, t.either)) for t in tests]
    return [(sum(t.either != [[]] for t in tests),) * 2,
            *[tuple(sum(pick(c[op] for c in either) for either in counts) for pick in (min, max)) for op in OPS],
            (sum(t.children for t in tests),) * 2]


def step_problem(row):
    """What the record of one test lacks. The steps of the cases, and what the product asked outside in every test."""
    try:
        if case_of(row["node"]):
            check_steps(row)
        check_traffic(row)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


# The cases that run more than once, and their parameters.
VARIANTS = {"A-E02": {"consent_withdrawn", "profile_changed"}, "g18": {"original", "unknown", "wrong_key", "wrong_reference"}}


def combined(counts, expected):
    """One result for all runs of a case."""
    for result in ("error", "failed"):
        if counts[result]:
            return result
    if counts["total"] != expected:
        return "not_run"
    return "skipped" if counts["skipped"] else "passed" if counts["passed"] == expected else "not_run"


def matrix(samples):
    rows = []
    for case in CASES + GAPS + ["g18"]:
        subset = [s for s in samples if (case_of(s["node"]) or "").partition("[")[0] == case]
        counts = assess(subset)
        # A green test whose record lacks its steps is no evidence of the case.
        problem = next(filter(None, (step_problem(s) for s in subset if outcome(s) == "passed")), None)
        status = "error" if problem else combined(counts, len(VARIANTS.get(case, "1")))
        rows.append(dict(id=case.upper() if case.startswith("g") else "UX5-UC-08-" + case,
                         status=status, counts=counts, nodes=[s["node"] for s in subset], problem=problem))
    return rows


def item(name, result, category=None, owner="", reason="", at="", message="", request=None):
    if result == "passed":
        return dict(id=name, result=result)
    return dict(id=name, result=result, at=at, message=message, request=request,
                category=category or UNKNOWN, owner=owner, reason=reason)


def probe_item(row, batch):
    """One matrix row. Attribute it only when it stopped exactly where the rule says."""
    red = next((s for s in batch if s["node"] in row["nodes"] and outcome(s) != "passed"), None)
    if red is None:
        return item(row["id"], row["status"], reason="步驟紀錄不符" if row.get("problem") else "缺列或重複列",
                    message=row.get("problem") or "")
    if not red.get("errors"):
        return item(row["id"], row["status"])
    error = red["errors"][0]
    first = (error["message"].splitlines() or [""])[0]
    last = red["requests"][-1] if red.get("requests") else None
    query = "&".join(f"{k}={v}" for k, v in (last or {}).get("query", {}).items())
    request = last and dict(method=last["method"], path=last["path"] + ("?" + query if query else ""), status=last["status"])
    detail = dict(at=f"{error['raised']} (test line {error['line']}, {error['phase']})",
                  message=f"{error['type']}: {first}",
                  request=request)
    rule = PROBES.get(row["id"])
    if rule and row["status"] == "failed":
        line, text, status, category, owner, reason = rule
        if (error["raised"] == f"test_gaps.py:{line}" and error["line"] == line
                and text in first and request and request["status"] == status and not step_problem(red)):
            return item(row["id"], "failed", category, owner, reason, **detail)
    return item(row["id"], row["status"], **detail)


TAP_ROW = re.compile(r"(not )?ok (\d+) - (.*?)(?: # (?i:SKIP|TODO)\b(.*))?\s*")


def tap_rows(text):
    """Every top-level row, whether or not diagnostics follow it. All that reads TAP rows reads these."""
    rows, notes = [], []
    for line in text.split("\n"):
        found = TAP_ROW.fullmatch(line)
        if found:
            # The comments above a row are its own, and so is what is indented below it.
            rows.append(dict(red=bool(found[1]), number=int(found[2]), name=found[3], aside=found[4] is not None, notes=notes))
            notes = []
        elif line.startswith(" ") and rows and not notes:
            rows[-1]["notes"].append(line)
        else:
            notes.append(line)
    return rows


def tap_items(group, text):
    """The rows as items, a red one with its last frame that lies in the pinned test file."""
    items = []
    for row in tap_rows(text):
        name, notes = f"{group}:{row['name']}", "\n".join(row["notes"])
        if row["aside"] or not row["red"]:
            items.append(item(name, "skipped" if row["aside"] else "passed"))
            continue
        frames = re.findall(r"([\w.-]+\.mjs:\d+):\d+\)", notes)
        # A crashed script only says "test failed" in its row. Its own error is in the comments above it.
        crash = re.search(r"^# (\w*Error)(?: \[\w+\])?: (.*)$", notes, re.M)
        kind = re.search(r"^  name: '(\w+)'", notes, re.M)
        first = re.search(r"^  error: (?:\|-\s*\n\s*)?'?(.*?)'?\s*$", notes, re.M)
        kind, first = crash.groups() if crash else (kind[1] if kind else "", first[1] if first else "")
        items.append(item(name, "failed" if kind == "AssertionError" else "error",
                          at=frames[-1] if frames else "", message=f"{kind}: {first[:300]}"))
    return items


def digest_of(names):
    return hashlib.sha256("\n".join(sorted(names)).encode()).hexdigest()


def check_tap(group, text, code):
    """Raise unless the log is one whole, flat TAP stream of exactly the pinned tests."""
    rows = tap_rows(text)
    require(re.findall(r"^1\.\.(\d+)\s*$", text, re.M) == [str(len(rows))], group + ": TAP plan")
    require([r["number"] for r in rows] == list(range(1, len(rows) + 1)), group + ": TAP rows")
    require((len(rows), digest_of(r["name"] for r in rows)) == FIXED[group], group + ": other tests")
    counts = {}
    for field in ("tests", "pass", "fail", "cancelled", "skipped", "todo"):
        values = re.findall(rf"^# {field} (\d+)\s*$", text, re.M)
        require(len(values) == 1, f"{group}: missing/duplicate TAP {field}")
        counts[field] = int(values[0])
    aside = sum(r["aside"] for r in rows)
    red = sum(r["red"] and not r["aside"] for r in rows)
    require((counts["tests"], counts["skipped"] + counts["todo"], counts["fail"] + counts["cancelled"], counts["pass"])
            == (len(rows), aside, red, len(rows) - aside - red), group + ": TAP counts")
    require((code == 0) == (red == 0), group + ": exit code disagrees with TAP")


def cause(name, at, facts):
    """Category, owner and reason of a red UI test, by where it stopped and the measured samples. None without a rule."""
    def lacks(sample):
        """The original sample offers no command, the same sample with every field does."""
        return all((facts[sample, c]["reason"], facts[sample, c]["query"]) == (c, c) for c in (False, True))
    sparse = (MISSING, "UX5-DELIVERY 更新既有測試樣本")
    fields = "樣本缺 {}，api.ts recoveryAction 依約唯讀，不出現 #m09-reason。同輪補齊欄位後可操作"
    if at == "delivery.mjs:64":
        return (*sparse, fields.format("actor_type、actor_id、tenant_id、content_sha256")) if lacks("delivery.mjs") else None
    sample = next((n for n in SAMPLES[:3] if f" {n} keeps labels readable" in name), None)
    if sample and at == "delivery-monitor-layout.mjs:124":
        fact = facts[sample, False]
        size = f"表格內容 {fact['content']} px、可視 {fact['client']} px、右移後 {fact['left']} px"
        # It waits for the table to scroll, so it cannot have stopped here when the table did.
        if fact["left"] == 0:
            return ((MISSING, sparse[1], f"{size}。樣本不溢出，無可捲動距離") if fact["content"] <= fact["client"]
                    else (PRODUCT, "UX5-DELIVERY", f"{size}。有溢出但鍵盤無法捲動"))
    if sample and at == "delivery-monitor-layout.mjs:161" and lacks(sample):
        return *sparse, fields.format("actor_type、tenant_id、content_sha256")
    return None


# What the unchanged UI tests say where they stop. Another message there is another failure.
STOPS = {"delivery.mjs:64": ("AssertionError", ""), "delivery-monitor-layout.mjs:124": ("TimeoutError", "page.waitForFunction"),
         "delivery-monitor-layout.mjs:161": ("TimeoutError", "locator.waitFor")}


def attribute(entry, samples):
    """Failures of the unchanged UI tests, judged by the measurements of the same round."""
    facts = {(s["name"], s["complete"]): s for s in samples if not s["errors"] and "query" in s}
    if len(samples) != 2 * len(SAMPLES) or len(facts) != len(samples) or entry["result"] in ("passed", "skipped"):
        return entry
    kind, call = STOPS.get(entry["at"], (None, ""))
    found = kind and entry["message"].startswith(kind) and call in entry["message"] and cause(entry["id"], entry["at"], facts)
    return dict(entry, **dict(zip(("category", "owner", "reason"), found))) if found else entry


def owns(group, name):
    return name.startswith(group + ":") or name in OWNED.get(group, ())


def job_items(directory, jobs, items):
    """A red group whose own rows are all green must still show up."""
    for group, job in jobs.items():
        if job["exit"] == 0:
            continue
        red = [i for i in items if i["result"] != "passed" and owns(group, i["id"])]
        if job["exit"] is None:
            items.append(item(group, "not_run", TOOL, reason="未能啟動、逾時或環境不符，見原始 log"))
        elif not red:
            items.append(item(group, "error", reason=f"退出 {job['exit']}，沒有對應的失敗列"))
    return items


def log_body(directory, group):
    """What the group itself printed, without the line that binds it to the round."""
    log = directory / (group + ".log")
    return log.read_text(encoding="utf8", errors="replace").partition("\n")[2] if log.exists() else ""


def windows_report(directory, meta, jobs):
    items, samples = [], []
    path = directory / "browser.json"
    if path.exists():
        data = read(path)
        require(data["identity"] == meta, "browser.json")
        samples = data["samples"]
        for row in data["rows"]:
            errors = row.get("errors") or [row.get("reason", "")]
            gap = row.get("missing") if row["status"] == "not_run" else None
            last = row["requests"][-1] if row.get("requests") else None
            items.append(item("browser:" + row["name"], row["status"], *([MISSING, gap["owner"], gap["reason"]] if gap else []),
                              message="畫面沒有：" + "、".join(gap["looked"]) if gap else (errors[0].splitlines() or [""])[0],
                              request=last and {k: last[k] for k in ("method", "path", "status")}))
    for group in GROUPS[meta["lane"]]:
        if group != "browser":
            items += [attribute(i, samples) for i in tap_items(group, log_body(directory, group))]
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
    for r in rows:
        if module_of(r) and r["node"] not in listed:
            problem = step_problem(r) if outcome(r) == "passed" else None
            if problem or outcome(r) != "passed":
                row = dict(id=f"{module_of(r)}:{'pg:' * r['pg']}{r['node']}", status="error" if problem else outcome(r), nodes=[r["node"]], problem=problem)
                items.append(probe_item(row, rows))
    items += [i for i in tap_items("dom", log_body(directory, "dom")) if i["result"] != "passed"]
    return dict(groups=groups, items=job_items(directory, jobs, items), matrix=cases, coverage=coverage, effects=[
        # counts null: nobody watched. 0: watched, and nothing reached the channel.
        dict(case=case_of(r["node"]), node=r["node"], counts=r["effects"] if r["effects"] is None else
             {op: sum(e["op"] == op for e in r["effects"]) for op in ("send", "lookup")},
             by_key={key: dict(Counter(e["op"] for e in r["effects"] if e["key"] == key))
                     for key in sorted({e["key"] for e in r["effects"] or []})})
        for r in rows if case_of(r["node"])], traffic=traffic_report(rows))


def traffic_report(rows):
    """What M08 and M09 asked outside, for each test and in sum. None: nobody watched. 0: watched, and nothing was asked."""
    found = dict(groups={}, rows=[])
    for name in MODULES:
        mine = [r for r in rows if module_of(r) == name]
        for group, part in [(name, mine), (name + ":pg", [r for r in mine if r["pg"]])]:
            seen = [r for r in part if r["traffic"] is not None]
            found["groups"][group] = dict(unobserved=len(part) - len(seen), silent=sum(not r["traffic"] for r in seen),
                asked=sum(bool(r["traffic"]) for r in seen), **{op: sum(f"{c['port']} {c['op']}" == op for r in seen for c in r["traffic"]) for op in OPS},
                children=sum(r["children"]["watched"] for r in seen))
        found["rows"] += [dict(node=r["node"], pg=r["pg"], children=r["children"], stages=None if r["traffic"] is None else stages(r),
                               counts=None if r["traffic"] is None else dict(Counter(f"{c['port']} {c['op']}" for c in r["traffic"])))
                          for r in mine if r["traffic"] != []]
    return found


def check_log(name, text, rows):
    """The printed result of every case must be the recorded one."""
    words = Counter()
    for node, word in re.findall(r"^(\S*::.*?) (PASSED|FAILED|SKIPPED|ERROR|XFAIL|XPASS)(?: \(.*\))? +\[ *\d+%\]\s*$", text, re.M):
        words[node, "SKIPPED" if word[0] == "X" else word] += 1
    expected = Counter()
    for r in rows:
        for phase, result in r["phases"].items():
            if result == "failed":
                expected[r["node"], "FAILED" if phase == "call" else "ERROR"] += 1
            elif result == "skipped" or phase == "call":
                expected[r["node"], "SKIPPED" if result == "skipped" else "PASSED"] += 1
    require(words == expected, name + ": log disagrees with the rows")


def validate_linux(directory, meta, report, jobs):
    """Raise when the originals cannot be trusted. Return what did not pass."""
    sources = {name: (directory / name).read_bytes() for name in SOURCES}
    require({k: hashlib.sha256(v).hexdigest() for k, v in sources.items()} == SOURCES, "probe changed")
    problems = []

    def check(ok, message):
        if not ok:
            problems.append(message)

    check(re.search(r"PostgreSQL\) 16\.", (directory / "pg16.log").read_text()), "PG16")
    for name, group in report["groups"].items():
        c = group["counts"]
        # pytest writes its rows before it ends with 0 or 1.
        require(group["exit"] is not None or jobs.get(name, {}).get("exit") not in (0, 1), name + ": results missing")
        check(group["exit"] == 0 and c["passed"] == c["ran"] == c["total"] == FIXED[name][0], f"{name}: exit {group['exit']}, {c}")
        if group["exit"] is None:
            continue
        rows = read(directory / (name + ".json"))["samples"]
        require(all(r.get("identity") == meta for r in rows), name + ": row of another round")
        require(group["exit"] == jobs[name]["exit"], name + ": exit code disagrees with the rows")
        require((group["exit"] == 0) == (c["total"] > 0 and not group["collection"]
                                         and all("failed" not in r["phases"].values() for r in rows)), name + ": exit code")
        check_log(name, (directory / (name + ".log")).read_text(encoding="utf8", errors="replace"), rows)
        # Without a collection error every pinned case has its row, whatever became of it.
        if not group["collection"]:
            for key, nodes in [(name, [r["node"] for r in rows]), (name + ":pg", [r["node"] for r in rows if r["pg"]])]:
                require(key not in FIXED or (len(nodes), digest_of(nodes)) == FIXED[key], key + ": other cases")
        source = {"M09": "test_uc08.py", "gaps": "test_gaps.py", "restore": "test_g18.py"}.get(name)
        for r in rows:
            if not case_of(r["node"]) or r["phases"].get("setup") != "passed":
                continue
            stop = covered(required_lines(sources[source], r["node"].rsplit("::", 1)[-1].partition("[")[0]), r["lines"])
            failed = [e["line"] for e in r["errors"] if e["phase"] == "call" and e["line"]]
            require(stop is None or outcome(r) != "passed" and (not failed or stop > failed[0]),
                    f"missing steps: {r['node']} line {stop}")
    for case, variants in VARIANTS.items():
        row = next(r for r in report["matrix"] if r["id"].endswith(case.upper()))
        check({n.rsplit("[", 1)[-1].rstrip("]") for n in row["nodes"]} == variants, row["id"] + ": variants")
    return problems


def inventory(directory):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in directory.iterdir() if p.is_file() and p.name != "receipt.json"}


def build_report(directory, meta, jobs):
    return (linux_report if meta["lane"] == "linux" else windows_report)(directory, meta, jobs)


def browser_red(text, code):
    """The red rows with which delivery.mjs ended. Any other end, or anything beside that list, is a stop."""
    try:
        result = json.loads(text)
    except ValueError:
        result = None
    require(isinstance(result, dict) and list(result) == ["red"] and isinstance(result["red"], list)
            and type(code) is int and code == int(bool(result["red"])),
            f"browser evidence: stopped with exit {code}: {text[:1000]}")
    return result["red"]


def check_groups(directory, lane, jobs):
    """The collector starts every group, except M08 and M09 without PG16. Nothing may lie here without its job."""
    expected = [g for g in GROUPS[lane] if g not in ("M08", "M09") or jobs.get("pg16", {}).get("exit") == 0]
    require(set(jobs) == set(expected), f"groups: {sorted(jobs)}")
    for group in set(GROUPS[lane]) - set(jobs):
        require(not any((directory / (group + end)).exists() for end in (".log", ".json")), group + ": results without a job")


def verify(directory, meta):
    """Return every red row. Raise when the originals are incomplete, altered or mixed."""
    stopped = sorted(p.name for p in directory.glob("collect-error*.json"))
    require(not stopped, "collector stopped: " + ", ".join(stopped))
    receipt = read(directory / "receipt.json")
    require("error" not in receipt, "collector stopped: " + str(receipt.get("error")))
    require(receipt["identity"] == receipt["before"] == receipt["after"] == meta, "checkout/run mismatch")
    require(read(directory / "preflight.json") == meta and receipt["acceptance"] == "not_run", "preflight")
    require(receipt["files"] == inventory(directory), "artifact digest")
    lane = meta["lane"]
    jobs = receipt["jobs"]
    check_groups(directory, lane, jobs)
    problems = [group + ": not run" for group in GROUPS[lane] if group not in jobs]
    for group, job in jobs.items():
        log = (directory / (group + ".log")).read_text(encoding="utf8", errors="replace")
        header, _, body = log.partition("\n")
        require(json.loads(header) == dict(identity=meta, group=group, command=job["command"]), "log binding")
        if job["exit"] != 0:
            problems.append(f"{group}: exit {job['exit']}")
        if group in ["layout", "delivery", "dom"] and job["exit"] is not None:
            check_tap(group, body, job["exit"])
    require(receipt["report"] == build_report(directory, meta, jobs), "report mismatch")
    items = receipt["report"]["items"]
    problems += [f"{i['id']}: {i['result']}" for i in items if i["result"] != "passed"]
    if lane == "linux":
        problems += validate_linux(directory, meta, receipt["report"], jobs)
    else:
        # What the collector itself ended with, and what its pictures and records show when read again.
        ended = browser_red(log_body(directory, "browser"), jobs["browser"]["exit"])
        result = subprocess.run(["node", HERE / "delivery.mjs", "verify", directory, json.dumps(meta)],
                                capture_output=True, text=True, encoding="utf8")
        red = browser_red(result.stdout + result.stderr, result.returncode)
        rows = {i["id"]: i["result"] for i in items if i["id"].startswith("browser:")}
        require(list(rows) == ["browser:" + name for name in BROWSER] and ended == red
                and ["browser:" + name for name in red] == [k for k, v in rows.items() if v != "passed"],
                "browser evidence: rows disagree")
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
    # Only what the workflow leaves before this step. Anything else is another round.
    known = {"preflight.json", "build.log"} | ({"linux-install.log"} if lane == "linux" else set())
    require({p.name for p in directory.iterdir()} <= known, "reused output")
    receipt = dict(identity=meta, source="synthetic", jobs=jobs, acceptance="not_run", missing=["UX5-RESEARCH",
                   "UX5-SUBSCRIPTION", "LegendFlow pinned contract and channel receipts", "approved historical reading policy"])
    try:
        receipt["before"] = checkout(meta)
        require(read(directory / "preflight.json") == meta, "preflight missing or changed")
        run_groups(directory, meta, jobs)
        receipt["report"] = build_report(directory, meta, jobs)
        receipt["after"] = checkout(meta)
    except BaseException as exc:
        receipt["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        receipt["files"] = inventory(directory)
        write(directory / "receipt.json", receipt)


def keep_error(directory, meta, exc):
    """Beside whatever is there. Its presence alone makes the directory untrusted."""
    directory.mkdir(parents=True, exist_ok=True)
    path = next(p for n in itertools.count(1) if not (p := directory / f"collect-error{'' if n == 1 else f'-{n}'}.json").exists())
    write(path, dict(identity=meta, error=f"{type(exc).__name__}: {exc}",
                     traceback="".join(traceback.format_exception(exc))))


def run_groups(directory, meta, jobs):
    lane = meta["lane"]
    product = Path("product").resolve()
    admin = product / "apps/admin"
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PG", "LONGHAO_", "M08_", "M09_"))}
        (root / "child").mkdir()
        (root / "child/sitecustomize.py").write_text(CHILD, encoding="utf8")
        env.update(PYTHONPATH=os.pathsep.join(map(str, (product, product / "apps/api/src", HERE, root / "child"))),
                   META=json.dumps(meta), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")

        def run(group, command, cwd=product):
            command = list(map(str, command))
            job = jobs[group] = dict(command=command, exit=None)
            state = root / group
            state.mkdir(mode=0o700)
            (state / "traffic").mkdir()
            with (directory / (group + ".log")).open("wb") as log:
                log.write((json.dumps(dict(identity=meta, group=group, command=command)) + "\n").encode())
                log.flush()
                try:
                    result = subprocess.run(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                        env=dict(env, RESULT=str(directory / (group + ".json")), XDG_STATE_HOME=str(state),
                                 TRAFFIC=str(state / "traffic"),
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
            for name, source in COPIED.items():
                shutil.copyfile(product / source, directory / name)
            doc = (product / M09 / "ux5-delivery-subflow-behavior.md").read_text(encoding="utf8")
            blocks = re.findall(r"^```python\n(.*?)^```$", doc, re.S | re.M)
            require(len(blocks) == 1, "DEV-15 probe source")
            probe = directory / "test_gaps.py"
            probe.write_text(blocks[0], encoding="utf8")
            # Native fixtures must see only v16. Keep collecting other evidence on failure.
            if jobs["pg16"]["exit"] == 0:
                run("M08", pytest + [M08])
                run("M09", pytest + [M09])
            run("gaps", pytest + ["--import-mode=importlib", probe])
            run("restore", pytest + ["tests/modules/recovery/probe_ux5_open_gaps.py", "-k", "test_g18"])
            run("dom", node + sorted(p for mod in (M08, M09) for p in (product / mod).glob("*.test.mjs")), admin)
        else:
            run("browser", ["node", HERE / "delivery.mjs", "collect", directory, json.dumps(meta)])
            run("delivery", node + ["--import", "tsx", "tests/delivery.mjs"], admin)
            if lane == "msedge":
                run("layout", node + ["tests/delivery-monitor-layout.mjs"], admin)


def judge(root, metas):
    """Read the originals of these lanes and print what they show."""
    readings = []
    for meta in metas:
        try:
            readings.append((meta["lane"], *verify(root(meta["lane"]), meta)))
        except Exception as exc:
            readings.append((meta["lane"], None, exc))
    return announce(readings)


def announce(readings):
    """0 only when every row passed. 1 for red rows, 2 for evidence that cannot be trusted."""
    code = 0
    print("| 平台 | 項目 | 結果 | 停止位置 | 訊息 | 最後請求 | 歸因 | 接回 | 依據 |\n" + "|---" * 9 + "|")
    problems = []
    for lane, items, red in readings:
        if items is None:
            code = 2
            problems.append(f"{lane}: UNTRUSTED {type(red).__name__}: {red}")
            continue
        table(lane, items)
        code = max(code, int(bool(red)))
        problems += [f"{lane}: {p}" for p in red]
    print("\n".join(problems), file=sys.stderr)
    print("Synthetic checks only. UX5-DELIVERY external acceptance not run.")
    return code


def tally(directory, group, report):
    """Counts of one group, or None when it left nothing to count."""
    if group in report.get("groups", {}):
        data = report["groups"][group]
        return None if data["exit"] is None else data["counts"]
    if group == "browser":
        items = [i for i in report.get("items", []) if owns(group, i["id"])]
    else:
        items = tap_items(group, log_body(directory, group))
    states = Counter(i["result"] for i in items)
    return dict(states, total=len(items), ran=len(items) - states["not_run"] - states["skipped"]) if items else None


# The groups whose rows pytest counts itself.
COUNTED = ["M08", "M09", "gaps", "restore"]


def heads(lane):
    return HEADS[:3] + [TRAFFIC_HEAD if lane == "linux" else HEADS[3]]


def group_rows(lane):
    return [r for g in GROUPS[lane] for r in ([g, g + ":pg"] if g in ("M08", "M09") else [g])]


def record_digest(lane, tables):
    return hashlib.sha256(json.dumps([lane, tables], ensure_ascii=False).encode()).hexdigest()


def record(directory, meta, problems):
    """The README block of one lane, taken from the sealed originals. `problems` are those of the reading that trusted them."""
    raw = (directory / "receipt.json").read_bytes()
    receipt = json.loads(raw)
    lane, jobs, report = meta["lane"], receipt["jobs"], receipt["report"]
    items, code = report["items"], int(bool(problems))
    # Whatever the two tables below cannot show.
    shown = {f"{i['id']}: {i['result']}" for i in items} | {g + ": not run" for g in GROUPS[lane]}
    red = tuple(f"{g}: exit " for g in GROUPS[lane] if jobs.get(g, {}).get("exit") != 0)
    other = "；".join(p for p in problems if p not in shown and not p.startswith(red))[:600]
    groups = []
    for name in group_rows(lane):
        group, _, pg = name.partition(":")
        code_of = jobs.get(group, {}).get("exit")
        counts = report.get("groups", {}).get(group, {}).get("postgres") if pg else tally(directory, group, report)
        groups.append([name, "not_run" if code_of is None else code_of] +
                      ([counts.get(k, 0) for k in COUNTS] if counts else ["-"] * len(COUNTS)))
    tables = [list(zip(FIELDS, [meta["tool"], meta["product"], meta["run"], meta["attempt"],
                                hashlib.sha256(raw).hexdigest(), code, other])), groups,
              [[i["id"], i["result"], i.get("at"), i.get("category"), i.get("owner")] for i in items]]
    if lane == "linux":
        tables.append([[name, *data.values()] for name, data in report["traffic"]["groups"].items()])
    else:
        path = directory / "browser.json"
        yes = {True: "有", False: "無"}
        tables.append([[s["name"], "補齊" if s["complete"] else "原樣", s.get("content"), s.get("client"), s.get("left"),
                        yes.get(s.get("reason")), yes.get(s.get("query"))]
                       for s in (read(path)["samples"] if path.exists() else [])])

    def cell(value):
        text = "" if value is None else str(value)
        return " ".join(text.replace("|", "／").replace("`", "'").split()) or "-"
    tables = [[head] + [list(map(cell, row)) for row in rows] for head, rows in zip(heads(lane), tables)]
    lines = [f"<!-- evidence {lane} {record_digest(lane, tables)} -->", f"#### {lane}", ""]
    for index, (head, *rows) in enumerate(tables):
        lines += ["| " + " | ".join(head) + " |", "|---" * len(head) + "|"]
        for row in rows:
            at = 0 if index else 1
            lines.append("| " + " | ".join(f"`{c}`" if n == at else c for n, c in enumerate(row)) + " |")
        lines.append("")
    return "\n".join(lines + [f"<!-- /evidence {lane} -->"])


def read_tables(lane, body):
    tables = []
    for part in re.split(r"\n\s*\n", body):
        lines = [line.strip() for line in part.splitlines() if line.strip().startswith("|")]
        if lines:
            require(all(line.endswith("|") for line in lines), lane + ": broken table")
            tables.append([[c.strip().strip("`") for c in line[1:-1].split("|")] for line in lines
                           if not re.fullmatch(r"[|\s:-]+", line)])
    return tables


def check_measures(lane, rows):
    """The table of samples as facts, or nothing when one of them was not measured."""
    require([row[:2] for row in rows] == [[name, kind] for kind in ("原樣", "補齊") for name in SAMPLES], lane + ": samples")
    require(all(re.fullmatch(r"\d+(\.\d+)?|-", c) for row in rows for c in row[2:5])
            and all(c in ("有", "無", "-") for row in rows for c in row[5:]), lane + ": sample values")
    if any("-" in row for row in rows):
        return {}
    facts = {}
    for name, kind, *sizes, asked, offered in rows:
        content, client, left = map(float, sizes)
        require(client <= content and left <= content - client + 1, f"{lane}: {name} scrolled further than its content")
        facts[name, kind == "補齊"] = dict(content=content, client=client, left=left, reason=asked == "有", query=offered == "有")
    return facts


def check_asked(rows, tallies):
    """The traffic of M08 and M09, of which every test was watched. Green tests ask what TRAFFIC says, neither more nor less."""
    require([row[0] for row in rows] == [g for name in MODULES for g in (name, name + ":pg")], "linux: traffic groups")
    require(all(re.fullmatch(r"\d+", c) for row in rows for c in row[1:]), "linux: traffic has no counts")
    found = {name: list(map(int, cells)) for name, *cells in rows}
    for name, (unobserved, silent, *asked) in found.items():
        total = tallies[name]["total"]
        require(unobserved == 0 and silent + asked[0] == total, f"linux: {name} has tests that nobody watched")
        require(all(one >= part for one, part in zip(found[name.partition(":")[0]], found[name])), f"linux: traffic of {name} exceeds its module")
        if tallies[name]["passed"] == total:
            require(all(least <= n <= most for n, (least, most) in zip(asked, expected_sums(name))), f"linux: {name} asked something else")


def check_causes(lane, items, facts):
    """An attribution holds only where the rule that made it still gives the same."""
    for name, result, at, category, owner in items:
        if result == "passed":
            require((at, category, owner) == ("-", "-", "-"), f"{lane}: {name} passed with a cause")
            continue
        check_place(f"{lane}: {name}", name, result, at)
        found = None
        if name in PROBES and result == "failed":
            line, _, _, *found = PROBES[name]
            found = found if at == f"test_gaps.py:{line} (test line {line}, call)" else None
        elif owns("browser", name) and result == "not_run":
            found = (MISSING, NO_ENTRY.get(name.partition(":")[2])) if at == "-" else None
        elif facts and (owns("delivery", name) or owns("layout", name)):
            found = cause(name, at, facts)
        require((category, owner) in [(UNKNOWN, "-"), tuple(found or ())[:2]], f"{lane}: {name} is not borne by its facts")


def check_tally(where, name, n, results):
    """Every result that a group counts must be that of one of its rows, and the other way round."""
    # A PG case names itself, so the counts of a module and of its PG cases have rows of their own.
    group, _, pg = name.partition(":")
    joined = {} if pg else {i: len(VARIANTS[c]) for c, i in [("A-E02", "UX5-UC-08-A-E02"), ("g18", "G18")] if owns(name, i)}
    rows = Counter(r for i, r in results.items() if owns(name, i) and i not in joined)
    rest = {r: n[r] - rows[r] for r in RESULTS if r != "passed"}
    size = sum(joined.values())
    # What the single rows leave over are the runs of A-E02 or G18, and those must give the one result of that row.
    require(min(rest.values()) >= 0 and sum(rest.values()) <= size, where + " counts disagree with its rows")
    for i in joined:
        require(combined(dict(rest, passed=size - sum(rest.values()), total=size), size) == results[i],
                f"{where} counts do not give the result of {i}")


# Where a row can have stopped, by its group and result. "-" is a row that ran no assertion.
PYTEST_AT = r"\S+:\d+ \(test line (?:\d+|None), (?:setup|call|teardown)\)"
FAILED_AT = r"\S+:\d+ \(test line \d+, call\)"


def check_place(where, name, result, at):
    if result not in ("failed", "error") or owns("browser", name):
        allowed = "-"
    elif any(owns(group, name) for group in ("dom", "delivery", "layout")):
        allowed = r"-|[\w.-]+\.mjs:\d+"
    else:
        allowed = FAILED_AT if result == "failed" else PYTEST_AT
    require(re.fullmatch(allowed, at), f"{where} is {result}, but did not stop at {at}")


def read_record(lane, digest, body):
    """Reject a record that is incomplete, edited, or at odds with itself."""
    tables = read_tables(lane, body)
    require(record_digest(lane, tables) == digest, lane + ": record digest")
    require([t[0] for t in tables] == heads(lane)
            and all(len(row) == len(t[0]) for t in tables for row in t), lane + ": tables")
    fields, groups, items = (t[1:] for t in tables[:3])
    require([row[0] for row in fields] == FIELDS, lane + ": fields")
    tool, product, run, attempt, receipt, code, other = (row[1] for row in fields)
    identity(tool, run, attempt, lane)
    require(product == PIN, lane + ": product SHA")
    require(re.fullmatch("[a-f0-9]{64}", receipt), lane + ": receipt SHA-256")
    require(code in ("0", "1"), lane + ": evidence is not trusted")

    results = {row[0]: row[1] for row in items}
    require(len(results) == len(items) and set(results.values()) <= set(RESULTS)
            and all(any(owns(g, i) for g in GROUPS[lane]) for i in results), lane + ": item rows")
    if lane == "linux":
        require({i for ids in OWNED.values() for i in ids} <= set(results), "linux: missing items")
    else:
        require([i for i in results if owns("browser", i)] == ["browser:" + name for name in BROWSER], lane + ": other states")
        require(all(results["browser:" + name] != "passed" for name in NO_ENTRY), lane + ": passed without an entry")
        for group in set(GROUPS[lane]) - {"browser"}:
            names = [i.removeprefix(group + ":") for i in results if owns(group, i)]
            require((len(names), digest_of(names)) == FIXED[group], f"{lane}: {group} has other rows")
    require([row[0] for row in groups] == group_rows(lane), lane + ": group rows")
    tallies = {}
    for name, exit_code, *cells in groups:
        where = f"{lane}: {name}"
        # Every group ends with 0 or 1. One that never ran or was stopped has to be collected again, not carried over.
        require(exit_code in ("0", "1"), where + " exit code")
        if name == "pg16":
            require(exit_code == "0" and cells == ["-"] * len(COUNTS), where + " counts")
            continue
        require(all(re.fullmatch(r"\d+", c) for c in cells), where + " has no counts")
        n = tallies[name] = dict(zip(COUNTS, map(int, cells)))
        require(n["total"] == (len(BROWSER) if name == "browser" else FIXED[name][0]), where + " has other cases")
        require(n["total"] == sum(n[r] for r in RESULTS), where + " counts")
        # pytest can break or skip a case before or in its call. Of every other group all the rest ran.
        least = n["passed"] + n["failed"] + (0 if name.partition(":")[0] in COUNTED else n["error"])
        most = n["total"] - n["not_run"] - (0 if name.partition(":")[0] in COUNTED else n["skipped"])
        require(least <= n["ran"] <= most, where + " ran another number")
        parent = tallies[name.partition(":")[0]]
        # The PG cases are part of their module. So are the rest, which cannot be fewer than none.
        require(all(0 <= parent[k] - n[k] <= parent["total"] - n["total"] for k in COUNTS), where + " exceeds its module")
        if ":" in name:
            require(exit_code == groups[group_rows(lane).index(name) - 1][1], where + " exit code")
            continue
        # The browser ends with 1 for whatever did not pass. pytest and node do so for what failed, not for what was left out.
        red = n["total"] - n["passed"] if name == "browser" else n["failed"] + n["error"]
        require(exit_code != "0" or not red and not n["not_run"], where + " exited 0 with a red row")
        require(exit_code == "0" or red, where + " has no red row")
    for name, n in tallies.items():
        check_tally(f"{lane}: {name}", name, n, results)
    if lane == "linux":
        check_asked(tables[3][1:], tallies)
    check_causes(lane, items, {} if lane == "linux" else check_measures(lane, tables[3][1:]))
    green = set(results.values()) == {"passed"} and all(row[1] == "0" for row in groups) and other == "-"
    require((code == "0") == green, lane + ": exit code disagrees with the rows")
    return dict(tool=tool, run=run, attempt=attempt, receipt=receipt, exit=code, other=other,
                counts=dict(Counter(results.values())),
                red=[dict(id=i[0], result=i[1], category=i[3], owner=i[4]) for i in items if i[1] != "passed"])


def parse_readme(text):
    blocks = re.findall(r"^<!-- evidence (\w+) ([a-f0-9]{64}) -->\s*$(.*?)^<!-- /evidence \1 -->\s*$", text, re.S | re.M)
    require(sorted(b[0] for b in blocks) == sorted(LANES) and
            len(re.findall("^<!-- /?evidence", text, re.M)) == 6, "README needs exactly one record for each lane")
    lanes = {lane: read_record(lane, digest, body) for lane, digest, body in blocks}
    require(all(len({r[k] for r in lanes.values()}) == 1 for k in ("tool", "run", "attempt")), "records of different runs")
    require(len({r["receipt"] for r in lanes.values()}) == 3, "repeated receipt")
    first = lanes["linux"]
    return dict(tool=first["tool"], run=first["run"], attempt=first["attempt"], lanes={k: lanes[k] for k in LANES})


def skip_decision(repo, head, event):
    """Skip only a pull request head that adds nothing but README to the recorded commit."""
    def git(*args):
        return subprocess.run(["git", "-C", repo, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)

    def out(*args):
        result = git(*args)
        require(result.returncode == 0, "git " + " ".join(args) + " failed")
        return result.stdout.decode("utf8")
    try:
        require(event == "pull_request", f"event {event!r} always collects")
        require(re.fullmatch("[a-f0-9]{40}", head), "head SHA")
        require(out("rev-parse", "--is-shallow-repository").strip() == "false", "shallow checkout")
        require(out("rev-parse", "HEAD").strip() == head, "checkout is not the head")
        found = parse_readme(out("show", f"{head}:{README}"))
        base = found["tool"]
        require(out("cat-file", "-t", base).strip() == "commit", "recorded SHA is not a commit")
        require(base != head and git("merge-base", "--is-ancestor", base, head).returncode == 0,
                "recorded commit is not an ancestor")
        changed = [f for f in out("diff", "--name-only", "--no-renames", "-z", base, head).split("\0") if f]
        require(changed == [README], f"changed since the recorded commit: {changed}")
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        return dict(skip=False, head=head, reason=str(exc))
    return dict(skip=True, head=head, reason="only README changed since the recorded commit", record=found)


def skip_summary(decision):
    found = decision["record"]
    lines = ["### UX5 delivery 已略過重複收證", "", "**略過不算通過。** 本次只改 README，下列是收證提交 A 的原結果。", "",
             f"- head（B）：`{decision['head']}`", f"- 收證提交（A）：`{found['tool']}`", f"- 產品：`{PIN}`",
             f"- A 的 run／attempt：`{found['run']}`／`{found['attempt']}`", ""]
    for lane, r in found["lanes"].items():
        counts = "、".join(f"{k} {r['counts'].get(k, 0)}" for k in RESULTS)
        lines += [f"- {lane}：collect 退出碼 `{r['exit']}`，收據 SHA-256 `{r['receipt']}`，逐項 {counts}"]
        lines += [f"  - `{i['id']}` {i['result']}（{i['category']}，{i['owner']}）" for i in r["red"]]
        if r["other"] != "-":
            lines.append(f"  - 其他問題：`{r['other']}`")
    return "\n".join(lines) + "\n"


def append(variable, text):
    if os.environ.get(variable):
        with open(os.environ[variable], "a", encoding="utf8", newline="\n") as out:
            out.write(text)


def main(mode, *args):
    if mode in ("verify", "record"):
        tool, run, attempt, root = args
        metas = [identity(tool, run, attempt, lane) for lane in LANES]
        if mode == "verify":
            return judge(lambda lane: Path(root) / lane, metas)
        try:
            blocks = [record(Path(root) / meta["lane"], meta, verify(Path(root) / meta["lane"], meta)[1]) for meta in metas]
        except Exception as exc:
            print(f"UNTRUSTED {type(exc).__name__}: {exc}\nNo record to copy.", file=sys.stderr)
            return 2
        print("\n\n".join(blocks))
        return 0
    if mode == "check-skip":
        decision = skip_decision(HERE.parents[1], os.environ["TOOL_SHA"], os.environ.get("GITHUB_EVENT_NAME", ""))
        print(json.dumps(decision, ensure_ascii=False, indent=1))
        if decision["skip"]:
            append("GITHUB_STEP_SUMMARY", skip_summary(decision))
        append("GITHUB_OUTPUT", f"skip={'true' if decision['skip'] else 'false'}\n")
        return 0
    directory = Path("evidence").resolve()
    if mode == "collect":
        return collect_round(directory)
    require(mode == "preflight", mode)
    meta = environment()
    require(os.environ["PRODUCT_SHA"] == PIN and not list(directory.iterdir()), "pin/output")
    write(directory / "preflight.json", checkout(meta))
    return 0


def environment():
    return identity(*(os.environ[k] for k in ["TOOL_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "LANE"]))


def collect_round(directory):
    """Any stop of the collector or of its reader ends with 2, whatever receipt lies in the directory.

    The originals are read once. The exit code, the printed rows and the record all come from that reading.
    """
    meta = None
    try:
        meta = environment()
        collect(directory, meta)
        items, problems = verify(directory, meta)
        code = announce([(meta["lane"], items, problems)])
        block = record(directory, meta, problems)
    except BaseException as exc:
        traceback.print_exc()
        print("Collector stopped, so there is no record to copy.", file=sys.stderr)
        try:
            keep_error(directory, meta, exc)
            append("GITHUB_STEP_SUMMARY", "### 收證中斷\n\n原件不可信，沒有可貼的紀錄。見 collect-error.json\n")
        except OSError:
            traceback.print_exc()
        return 2
    print(f"\nREADME record, copy as is:\n\n{block}\n", flush=True)
    append("GITHUB_STEP_SUMMARY", f"### {meta['lane']} 收證紀錄，原樣貼入 README\n\n````markdown\n{block}\n````\n")
    return code


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
