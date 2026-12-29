"""Hosted collector and offline reader. Also loaded as a read-only pytest observer."""
import ast
import contextlib
import copy
import dis
import functools
import hashlib
import importlib
import inspect
import itertools
import json
from multiprocessing.context import SpawnProcess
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
# What every receipt says of itself. This tool has only synthetic data, and accepts nothing.
CLAIMS = dict(source="synthetic", acceptance="not_run", missing=["UX5-RESEARCH", "UX5-SUBSCRIPTION",
              "LegendFlow pinned contract and channel receipts", "approved historical reading policy"])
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
FIELDS = ["工具 SHA（A）", "產品 SHA", "run", "attempt", "收據 SHA-256", "collect 退出碼"]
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
# What the assertions of the pinned tests read besides. Kept when it is empty too, because some of them ask for just that.
ASSERTED = {"accepted_at", "delivered_at", "read_at", "published_at", "last_error_code", "withdrawal_reason_code", "attempt_count",
            "recipient_count", "allowed_actions", "provider_message_ref", "content_sha256", "entitlement_id", "replaces_delivery_id",
            "correction_publication_id", "report_version_id", "report_version_ids", "audit_access_id"}
INNER = {"audience": ("kind", "snapshot_sha256"), "receipts": ("state",)}
# A signed address is never kept, so an assertion on it stays with pytest.
DROPPED = {"download_url"}
# What no answer shows: G4B asks the service itself.
LOCALS = {"actions"}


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
        found = {k: data[k] for k in RESPONSE if isinstance(data.get(k), (str, int))}
        found.update((k, data[k]) for k in ASSERTED & data.keys())
        for name, keys in INNER.items():
            inner = data.get(name)
            if isinstance(inner, (dict, list)):
                parts = [{k: part[k] for k in keys if k in part} for part in (inner if isinstance(inner, list) else [inner])]
                found[name] = parts if isinstance(inner, list) else parts[0]
        # G2 asks for nothing but the name of such a field.
        return dict(found, **{k: True for k in data if "adoption" in k})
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
        names = sys._getframe(1).f_locals
        found = originals(names)
        if found:
            row["facts"] = found
        if LOCALS & names.keys():
            row["locals"] = {name: list(map(str, names[name])) for name in LOCALS & names.keys()}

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
        self.home, self.count = threading.main_thread().ident, itertools.count()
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
        self.spawn = SpawnProcess._Popen.__code__
        monitor.set_local_events(TRAFFIC_ID, self.spawn, events.PY_START)

    def note(self, **fields):
        node, _, phase = os.environ.get("PYTEST_CURRENT_TEST", "").rpartition(" (")
        with self.lock:
            self.file.write(json.dumps(dict(fields, node=node, phase=phase.rstrip(")"), t=time.monotonic_ns())) + "\n")
            self.file.flush()

    def place(self, frame):
        """The innermost function of the test file on this thread, or else where the test itself waits."""
        # The probes lie outside the product, so their names have no file.
        file = os.environ.get("PYTEST_CURRENT_TEST", "").partition("::")[0] or "test_gaps.py"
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
    phase = getattr(report, "when", None) or "collect"
    # line may lie in a helper of the test file. stop is where the test itself was.
    error = dict(phase=phase, type=call.excinfo.typename, own=own, line=None if last is None else trace[last].lineno + 1,
                 stop=trace[mine.index(True)].lineno + 1 if phase == "call" and last is not None else None,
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
# The answers that a probe judges. The lines above say what the pinned product answers, which explains a red probe. They
# say nothing about a green one: there only the assertion itself counts, see replay.
JUDGED = {"g1": [42], "g2": [50], "g3": [61], "g4a": [76], "g8": [190, 195, 201], "g9": [211]}
# What the product asks outside in M08, M09, G18 and the probes, as this observer recorded it of the pinned product. A
# test that is not listed asks nothing. One line for each original: who, the key as in STEPS, then the line of the test
# (or of the function in its file) with the question and its answer. "-" is an answer that never came, "~" another
# thread, "#1" a spawned process. A name has "pg" for a PostgreSQL case and "+" when it spawns processes. Names in a
# row share the lines below them. "or" begins what else can come about, where workers race or a random ID decides.
TRAFFIC = """
tests/modules/publication/test_contract_worker_http.py
  test_outbox_worker_uses_lease_bounded_retry_and_no_duplicate_publish
    M08 :1 210 publish=-, 223 lookup=accepted
tests/modules/publication/test_ux5_outbox_recovery.py
  test_expired_lease_before_prepare_still_requires_lookup
    M08 :1 270 lookup=not_found, 275 lookup=confirmed_not_sent, 275 republish=accepted
  test_outbox_takeover_while_publish_in_flight_only_looks_up_original
    M08 :1 296 publish=accepted, delayed_publish:292 lookup=not_found, 302 lookup=accepted
  test_outbox_timeout_retry_only_looks_up_original_without_blind_resend[local_bus_timeout]
    M08 :1 320 publish=-, 328 lookup=accepted
  test_outbox_timeout_retry_only_looks_up_original_without_blind_resend[timeout_error]
    M08 :1 320 publish=-, 320 lookup=not_found, 328 lookup=accepted
  test_outbox_restore_before_attempt_queries_without_republishing
    M08 :1 341 publish=accepted, 345 lookup=accepted
  test_outbox_rebuilt_for_same_recommendation_cannot_republish_or_adopt_old_receipt
    M08 :1 373 publish=accepted
  test_lookup_confirmed_not_sent_allows_single_controlled_resend[string]
  test_lookup_confirmed_not_sent_allows_single_controlled_resend[result-object]
    M08 :1 397 publish=-, 397 lookup=confirmed_not_sent, 397 republish=accepted
  test_lookup_confirmed_not_sent_contradicting_confirmed_journal_halts
    M08 :1 409 publish=accepted, 414 lookup=confirmed_not_sent
  test_outbox_unknown_only_looks_up_original_after_restart[not-found]
    M08 :1 432 publish=-, 432 lookup=not_found, 445 lookup=accepted
  test_outbox_unknown_only_looks_up_original_after_restart[unconfirmed]
    M08 :1 432 publish=-, 432 lookup=unconfirmed, 445 lookup=accepted
  test_outbox_unknown_only_looks_up_original_after_restart[timeout]
  test_outbox_unknown_only_looks_up_original_after_restart[retryable]
  test_outbox_unknown_only_looks_up_original_after_restart[unknown]
    M08 :1 432 publish=-, 432 lookup=-, 445 lookup=accepted
  test_lookup_unavailable_stops_resend_and_dead_letters_immediately[error]
  test_lookup_unavailable_stops_resend_and_dead_letters_immediately[not-implemented]
    M08 :1 472 publish=-, 472 lookup=-
  test_lookup_unavailable_stops_resend_and_dead_letters_immediately[status]
  test_lookup_unavailable_stops_resend_and_dead_letters_immediately[result-object]
    M08 :1 472 publish=-, 472 lookup=lookup_unavailable
  test_missing_lookup_method_stops_resend_and_dead_letters
    M08 :1 494 publish=-
  test_another_envelope_with_the_same_id_does_not_confirm_our_unknown[tenant]
  test_another_envelope_with_the_same_id_does_not_confirm_our_unknown[version]
    M08 :1 512 publish=-, 512 lookup=accepted
  test_lookup_result_object_with_mismatched_envelope_dead_letters
    M08 :1 527 publish=-, 527 lookup=accepted
  test_ambiguous_attempts_only_lookup_until_dead_letter[unknown]
    M08 :1 543 publish=-, 543 lookup=not_found *5
  test_ambiguous_attempts_only_lookup_until_dead_letter[timeout]
    M08 :1 543 publish=-, 543 lookup=not_found *4
  test_explicit_rejection_preserves_publisher_not_accepted
    M08 :1 559 publish=rejected, 559 lookup=not_found *4
  test_outbox_lease_takeover_during_lookup_does_not_repeat_send
    M08 :1 581 publish=-, 581 lookup=not_found, delayed_lookup:577 lookup=accepted
  test_outbox_immediate_confirmation_is_not_retried[exception]
  test_outbox_immediate_confirmation_is_not_retried[timeout]
    M08 :1 598 publish=-, 598 lookup=accepted
  test_outbox_immediate_confirmation_is_not_retried[status]
    M08 :1 598 publish=unknown, 598 lookup=accepted
  test_outbox_interruption_reconciles_entire_lease_and_sends_only_confirmed_missing_event
    M08 :1 628 publish=-, 633 lookup=accepted
    M08 :2 633 lookup=confirmed_not_sent, 633 republish=accepted
  test_outbox_invalid_receipt_is_not_proof_of_non_delivery[absent]
    M08 :1 652 publish=None, 652 lookup=None, 654 lookup=accepted
  test_outbox_invalid_receipt_is_not_proof_of_non_delivery[empty]
    M08 :1 652 publish=-, 652 lookup=-, 654 lookup=accepted
  test_outbox_invalid_receipt_is_not_proof_of_non_delivery[pending]
    M08 :1 652 publish=pending, 652 lookup=pending, 654 lookup=accepted
  test_outbox_invalid_receipt_is_not_proof_of_non_delivery[malformed]
    M08 :1 652 publish={'status': 'accepted'}, 652 lookup={'status': 'accepted'}, 654 lookup=accepted
  test_outbox_preexisting_unrecognized_reply_is_reconciled[publisher_not_accepted]
  test_outbox_preexisting_unrecognized_reply_is_reconciled[local_bus_timeout]
    M08 :1 678 lookup=accepted
  test_outbox_restore_before_attempt_queries_without_republishing_matrix[confirmed]
    M08 :1 717 publish=accepted, 721 lookup=accepted
  test_outbox_restore_before_attempt_queries_without_republishing_matrix[not-yet-visible]
    M08 :1 717 publish=accepted, 721 lookup=not_found, 729 lookup=accepted
  test_outbox_restore_before_attempt_queries_without_republishing_matrix[timeout]
    M08 :1 717 publish=accepted, 721 lookup=-, 729 lookup=accepted
  test_outbox_restore_before_attempt_queries_without_republishing_matrix[malformed]
    M08 :1 717 publish=accepted, 721 lookup=None, 729 lookup=accepted
  test_outbox_restore_during_inflight_publisher_does_not_repeat
    M08 :1 753 publish=accepted, restore_before_receipt:749 lookup=not_found, 756 lookup=accepted
  test_outbox_restored_event_id_cannot_bind_a_different_envelope[payload]
  test_outbox_restored_event_id_cannot_bind_a_different_envelope[version]
  test_outbox_restored_event_id_cannot_bind_a_different_envelope[tenant]
  test_outbox_restored_event_id_cannot_bind_a_different_envelope[event_type]
    M08 :1 768 publish=accepted
  test_outbox_each_version_sent_once_even_when_replaying_original_and_withdrawal
    M08 :1 796 publish=accepted, 801 lookup=accepted
    M08 :2 796 publish=accepted, 801 lookup=accepted
  test_outbox_rollback_after_correction_cannot_publish_a_competing_terminal_transition
    M08 :1 819 publish=accepted
    M08 :2 819 publish=accepted
    M08 :3 828 publish=accepted
  test_outbox_two_restored_repositories_share_one_claim
    M08 :1 send:849 publish~=accepted, send:849 lookup~=accepted
    or
    M08 :1 send:849 publish~=accepted, send:849 lookup~=not_found, 857 lookup=accepted
  test_physical_send_journal_persists_across_new_instances_and_restores
    M08 :1 886 publish=accepted, 892 lookup=accepted
  test_physical_send_journal_failures_halt_sending_without_repair[missing_file-send_journal_missing]
  test_physical_send_journal_failures_halt_sending_without_repair[empty_file-send_journal_table_missing]
  test_physical_send_journal_failures_halt_sending_without_repair[corrupt_bytes-send_journal_corrupted]
  test_physical_send_journal_failures_halt_sending_without_repair[dropped_started-send_journal_table_missing]
  test_physical_send_journal_failures_halt_sending_without_repair[dropped_meta-send_journal_table_missing]
  test_physical_send_journal_failures_halt_sending_without_repair[bad_schema_version-send_journal_corrupted]
  test_physical_send_journal_failures_halt_sending_without_repair[blank_provisioned-send_journal_unreserved]
    M08 :1 915 publish=accepted
  test_outbox_journal_outage_does_not_veto_withdrawal_or_allow_untracked_send
    M08 :1 959 publish=accepted
  test_cross_process_physical_journal_race_publishes_once +
    M08 :1 _spawn_race_worker:165 publish#1=accepted, _spawn_race_worker:165 lookup#2=accepted
    or
    M08 :1 _spawn_race_worker:165 publish#1=accepted, _spawn_race_worker:165 lookup#2=not_found, _spawn_race_worker:170 lookup#2=accepted
  test_cross_process_locked_journal_stops_send_with_inspectable_error +
    nothing
  test_lookup_generic_exception_converges_to_dead_letter[urlerror]
  test_lookup_generic_exception_converges_to_dead_letter[gaierror]
  test_lookup_generic_exception_converges_to_dead_letter[json]
  test_lookup_generic_exception_converges_to_dead_letter[runtime]
    M08 :1 1044 publish=-, 1044 lookup=- *5
  test_poison_lookup_exception_does_not_block_later_withdrawal
    M08 :1 1069 publish=-, 1069 lookup=- *5
    M08 :2 1069 publish=accepted
  test_publish_generic_exception_does_not_abort_batch_or_blind_resend[urlerror]
  test_publish_generic_exception_does_not_abort_batch_or_blind_resend[valueerror]
  test_publish_generic_exception_does_not_abort_batch_or_blind_resend[runtime]
    M08 :1 1100 publish=-, 1100 lookup=unconfirmed, 1112 lookup=confirmed_not_sent, 1112 republish=-
    M08 :2 1100 publish=accepted
  test_stale_confirmed_not_sent_two_restored_repos_resends_once[timeout]
    M08 :1 1127 publish=-, 1127 lookup=not_found, 1150 lookup=confirmed_not_sent, lookup_a:1145 lookup=confirmed_not_sent, lookup_a:1145 republish=-, 1160 lookup=accepted
  test_stale_confirmed_not_sent_two_restored_repos_resends_once[accepted]
    M08 :1 1127 publish=-, 1127 lookup=not_found, 1150 lookup=confirmed_not_sent, lookup_a:1145 lookup=confirmed_not_sent, lookup_a:1145 republish=accepted, 1160 lookup=accepted
  test_stale_confirmed_not_sent_same_db_same_worker_id_resends_once
    M08 :1 1171 publish=-, 1171 lookup=not_found, run_a:1188 lookup~=confirmed_not_sent, 1205 lookup=confirmed_not_sent, 1205 republish=accepted
  test_cross_process_stale_confirmed_not_sent_resends_once +
    M08 :1 1241 publish=-, 1241 lookup=not_found, _spawn_stale_confirmed_worker:221 lookup#1=confirmed_not_sent, _spawn_stale_confirmed_worker:221 republish#1=accepted, _spawn_stale_confirmed_worker:221 lookup#2=confirmed_not_sent, _spawn_stale_confirmed_worker:228 lookup#2=accepted
  test_deleted_started_claim_while_db_attempted_halts_as_contradiction
    M08 :1 1273 publish=-, 1273 lookup=not_found
  test_legitimate_crash_between_prepare_and_claim_remains_lookup_only
    M08 :1 1316 lookup=not_found
  test_transient_lock_before_first_claim_recovers_and_publishes_once
    M08 :1 1371 publish=accepted
  test_transient_lock_at_withdrawal_persists_db_and_halts_as_unreserved
    M08 :1 1383 publish=accepted
  test_expired_retry_lease_after_preclaim_lock_requires_lookup
    M08 :1 1454 lookup=not_found, 1459 lookup=confirmed_not_sent, 1459 republish=accepted
  test_preclaim_interleavings[A]
  test_preclaim_interleavings[B]
  test_preclaim_interleavings[C]
  test_preclaim_interleavings[D]
    M08 :1 1494 lookup=confirmed_not_sent, 1494 republish=accepted
  test_preclaim_batch_lock_takeover
    M08 :1 1533 lookup=confirmed_not_sent, 1533 republish=accepted
    M08 :2 1533 lookup=confirmed_not_sent, 1533 republish=accepted
    M08 :3 1533 lookup=confirmed_not_sent, 1533 republish=accepted
    M08 :4 1533 publish=accepted
    M08 :5 1533 publish=accepted
    M08 :6 1533 publish=accepted
    M08 :7 1533 publish=accepted
    M08 :8 1533 publish=accepted
  test_repeated_interruption_before_claim_still_checks_original[False-True-lock]
  test_repeated_interruption_before_claim_still_checks_original[True-True-lock]
  test_repeated_interruption_before_claim_still_checks_original[True-True-crash]
  test_repeated_interruption_before_claim_still_checks_original[True-False-crash]
    M08 :1 1584 lookup=not_found, 1592 lookup=confirmed_not_sent, 1592 republish=accepted
  test_preclaim_retry_that_reached_transport_requires_its_claim
    M08 :1 1616 publish=-
  test_transport_retry_cannot_set_internal_phase[False-send_journal_locked]
  test_transport_retry_cannot_set_internal_phase[False-send_journal_unavailable]
  test_transport_retry_cannot_set_internal_phase[False-send_journal_locked_on_takeover]
  test_transport_retry_cannot_set_internal_phase[False-send_journal_unavailable_on_takeover]
  test_transport_retry_cannot_set_internal_phase[False-send_journal_preclaim_takeover]
  test_transport_retry_cannot_set_internal_phase[False-provider_busy]
    M08 :1 1645 publish=-
  test_transport_retry_cannot_set_internal_phase[True-send_journal_locked]
  test_transport_retry_cannot_set_internal_phase[True-send_journal_unavailable]
  test_transport_retry_cannot_set_internal_phase[True-send_journal_locked_on_takeover]
  test_transport_retry_cannot_set_internal_phase[True-send_journal_unavailable_on_takeover]
  test_transport_retry_cannot_set_internal_phase[True-send_journal_preclaim_takeover]
  test_transport_retry_cannot_set_internal_phase[True-provider_busy]
    M08 :1 1645 lookup=confirmed_not_sent, 1645 republish=-
  test_lookup_unavailability_cannot_impersonate_a_rejection_or_journal_error[publisher_not_accepted-reply]
    M08 :1 1674 publish=-, 1674 lookup=lookup_unavailable
  test_lookup_unavailability_cannot_impersonate_a_rejection_or_journal_error[publisher_not_accepted-exception]
    M08 :1 1674 publish=-, 1674 lookup=-
  test_lookup_unavailability_cannot_impersonate_a_rejection_or_journal_error[send_journal_locked-reply]
    M08 :1 1674 publish=-, 1674 lookup=lookup_unavailable
  test_lookup_unavailability_cannot_impersonate_a_rejection_or_journal_error[send_journal_locked-exception]
    M08 :1 1674 publish=-, 1674 lookup=-
  test_lookup_unavailability_cannot_impersonate_a_rejection_or_journal_error[send_journal_preclaim_takeover-reply]
    M08 :1 1674 publish=-, 1674 lookup=lookup_unavailable
  test_lookup_unavailability_cannot_impersonate_a_rejection_or_journal_error[send_journal_preclaim_takeover-exception]
    M08 :1 1674 publish=-, 1674 lookup=-
  test_lookup_unavailability_cannot_impersonate_a_rejection_or_journal_error[xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx-reply]
    M08 :1 1674 publish=-, 1674 lookup=lookup_unavailable
  test_lookup_unavailability_cannot_impersonate_a_rejection_or_journal_error[xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx-exception]
    M08 :1 1674 publish=-, 1674 lookup=-
  test_lookup_unavailability_cannot_impersonate_a_rejection_or_journal_error[provider details-reply]
    M08 :1 1674 publish=-, 1674 lookup=lookup_unavailable
  test_lookup_unavailability_cannot_impersonate_a_rejection_or_journal_error[provider details-exception]
    M08 :1 1674 publish=-, 1674 lookup=-
  test_restored_retry_with_claim_and_missing_phase_reconciles_existing_envelope
    M08 :1 1699 lookup=accepted
  test_lookup_without_any_receipt_cannot_confirm[accepted]
  test_lookup_without_any_receipt_cannot_confirm[reply1]
    M08 :1 1710 publish=-, 1710 lookup=accepted
tests/modules/publication/test_ux5_postgres_composition.py
  test_rebuilt_runtime_reads_back_the_published_and_withdrawn_state pg +
    nothing
  test_lost_outbox_lease_does_not_stop_or_repeat_the_other_events pg
    M08 :1 403 publish=accepted
    M08 :2 403 publish=accepted, 424 lookup=accepted
    M08 :3 424 lookup=confirmed_not_sent, 424 republish=accepted
tests/modules/publication/test_ux5_postgres_recovery.py
  test_restart_reads_back_the_same_version_publication_audience_and_recipients pg +
    nothing
  test_outbox_lease_retry_and_publish_state_survive_restart pg
    M08 :1 532 publish=-, 542 lookup=accepted
  test_resent_signature_event_publishes_once_across_processes pg +
    nothing
  test_correction_and_withdrawal_keep_the_original_publication_and_recipients pg +
    nothing
  test_job_retry_and_event_projections_survive_restart pg +
    nothing
  test_pg16_outbox_takeover_and_timeout_lookup_first_and_confirmed_resend pg
    M08 :1 1040 publish=accepted, delayed_publish:1036 lookup=not_found, 1043 lookup=accepted
    M08 :2 1053 publish=-, 1057 lookup=confirmed_not_sent, 1057 republish=accepted
    M08 :3 1067 publish=-, 1070 lookup=-
  test_pg16_outbox_restore_outside_journal_and_rebuilt_event_id_send_once pg
    M08 :1 1093 publish=accepted, 1100 lookup=accepted
  test_pg16_outbox_missing_corrupt_or_unconfigured_journal_stops_sending_without_blocking_withdrawal pg
    M08 :1 1123 publish=accepted
  test_pg16_cross_process_concurrent_outbox_workers_publish_once pg +
    M08 :1 _pg_concurrent_outbox_worker:1013 publish#1=accepted
  test_pg16_f1_lookup_generic_exception_converges_without_blocking_withdrawal pg
    M08 :1 1210 publish=-, 1210 lookup=- *5
    M08 :2 1210 publish=accepted
  test_pg16_f2_stale_confirmed_not_sent_across_restored_dbs pg
    M08 :1 1224 publish=-, 1224 lookup=not_found, 1243 lookup=confirmed_not_sent, lookup_a:1238 lookup=confirmed_not_sent, lookup_a:1238 republish=accepted
  test_pg16_f2_stale_confirmed_not_sent_same_db_same_worker_id pg
    M08 :1 1257 publish=-, 1257 lookup=not_found, run_a:1275 lookup~=confirmed_not_sent, 1292 lookup=confirmed_not_sent, 1292 republish=accepted
  test_pg16_f3_deleted_started_claim_halts_as_contradiction pg
    M08 :1 1303 publish=-, 1303 lookup=not_found
  test_pg16_f5_transient_lock_before_first_claim_recovers pg
    M08 :1 1336 publish=accepted
  test_pg16_preclaim_takeover_then_lock pg
    M08 :1 1360 lookup=confirmed_not_sent, 1360 republish=accepted
tests/modules/publication/test_ux5_publication_host.py
  test_every_step_survives_a_restart_and_resending_all_of_them_adds_nothing pg +
    nothing
  test_background_publishing_uses_the_service_behind_the_routes pg
    M08 :1 275 publish=accepted
    M08 :2 275 publish=accepted
tests/modules/publication/test_ux5_publication_postgres_store.py
  test_signature_event_commit_failure_leaves_nothing_and_a_resend_publishes_once pg +
    nothing
  test_revocation_event_commit_failure_leaves_nothing_and_a_resend_blocks_publication pg +
    nothing
tests/modules/legendflow_delivery/test_contract_worker_http.py
  test_reconcile_delivery_idempotent_replay_succeeds_without_stale_version_error
    M09 :1::2:legendflow 115 send=accepted, 118 lookup=accepted
  test_reconcile_delivery_conflicting_body_returns_409_without_stale_version_error
    M09 :1::2:legendflow 137 send=accepted, 140 lookup=accepted
  test_reconcile_delivery_requires_if_match_and_rejects_stale_version
    M09 :1::2:legendflow 157 send=accepted
  test_dispatch_worker_run_once_processes_leased_jobs
    M09 :1::2:legendflow 328 send=accepted
  test_outbox_publisher_retries_then_publishes
    M09-status :1 341 publish=-, 349 publish=accepted
  test_process_job_retry_of_unknown_looks_up_before_sending_again
    M09 :1::2:legendflow 395 send=unknown, 395 lookup=unknown, 404 lookup=accepted
tests/modules/legendflow_delivery/test_uat.py
  test_uat_m09_005_accepted_does_not_fabricate_delivery
    M09 :1::2:legendflow 136 send=accepted
  test_uat_m09_006_unknown_read_state_is_not_fabricated_as_unread
    M09 :1::2:sms 160 send=accepted
  test_uat_m09_007_timeout_is_resolved_before_retry_as_one_logical_message
    M09 :1::2:legendflow 177 send=unknown, 177 lookup=unknown, 184 lookup=accepted
  test_uat_m09_008_out_of_order_receipts_never_regress
    M09 :1::2:legendflow 201 send=accepted
  test_uat_m09_009_expired_dead_letter_cannot_be_redriven
    M09 :1::2:legendflow 252 send=rejected *5
  test_uat_m09_010_correction_preserves_original_content
    M09 :1::2:legendflow 278 send=accepted
  test_uat_m09_012_webhook_requires_valid_signature_and_dedupes_legitimate_replay
    M09 :1::2:legendflow 356 send=accepted
  test_uat_m09_012_webhook_nonce_replay_rejected_even_with_matching_idempotency_key
    M09 :1::2:legendflow 400 send=accepted
  test_unresolved_lookup_never_resends
    M09 :1::2:legendflow 625 send=unknown, 625 lookup=unknown *2, 629 lookup=accepted
  test_delivery_trace_preserves_each_receipt_and_provider_evidence
    M09 :1::2:legendflow 641 send=accepted
  test_rejected_retry_preserves_original_delivery_key
    M09 :1::2:legendflow 682 send=rejected, 682 send=accepted
tests/modules/legendflow_delivery/test_ux5_common_report_access.py
  test_research_access_does_not_expand_the_original_delivery
    M09 :1::2:legendflow 149 send~=accepted
  test_inconsistent_grant_blocks_even_the_original_recipient[change0]
    M09 :1::2:legendflow setup None send~=accepted
  test_private_portfolio_and_supplement_only_for_current_owner
    M09 :1::2:legendflow 267 send~=accepted
  test_correction_keeps_exact_history_and_requires_its_own_grant
    M09 :1::2:legendflow 288 send~=accepted
    M09 :3::4:legendflow 301 send~=accepted
tests/modules/legendflow_delivery/test_ux5_delivery_subflow_behavior.py
  test_uc08_a_n01_tiered_model_and_common_research_delivery_and_receipts
    M09 :1::2:legendflow 322 send~=accepted
  test_uc08_a_e01_terminated_member_stopped_while_valid_member_delivered
    M09 :1::2:legendflow 395 send=accepted
  test_uc08_a_e02_private_consent_or_profile_change_stops_private_only[consent_withdrawn]
  test_uc08_a_e02_private_consent_or_profile_change_stops_private_only[profile_changed]
    M09 :1::2:legendflow 440 send~=accepted
  test_uc08_b_n01_partial_success_unknown_failed_reconcile_and_redrive_on_host
    M09 :1::2:legendflow 541 send=accepted
    M09 :1::3:legendflow 541 send=rejected *5, 634 send=accepted
    M09 :1::4:legendflow 541 send=timeout, 541 lookup=unknown *5, 590 lookup~=unknown, 603 lookup~=accepted
  test_uc08_b_e01_expired_failed_delivery_blocks_redrive_and_preserves_miss
    M09 :1::2:legendflow 679 send=rejected *5
    M09 :3::4:legendflow _publish_revised_research:267 send~=accepted
  test_uc08_b_e02_delivered_unread_is_not_failed_and_never_resent
    M09 :1::2:legendflow 727 send~=accepted
  test_uc08_c_n01_withdrawal_stops_queued_and_correction_links_deliveries
    M09 :1::2:legendflow 780 send=accepted
    M09 withdrawn_notice::1::2 804 send~=accepted
    M09 :3::4:legendflow _publish_revised_research:267 send~=accepted
    M09 :3::5:legendflow _publish_revised_research:267 send~=accepted
    M09 :6::7:legendflow _publish_revised_research:267 send~=accepted
    M09 :6::8:legendflow _publish_revised_research:267 send~=accepted
  test_uc08_c_e01_unsigned_replacement_blocked_and_timestamps_not_backdated
    M09 :1::2:legendflow 867 send~=accepted
    M09 :3::4:legendflow _publish_revised_research:267 send~=accepted
  test_uc08_c_e02_withdrawn_record_stays_immutable_and_requires_new_version
    M09 :1::2:legendflow 935 send~=accepted
    M09 :3::4:legendflow _publish_revised_research:267 send~=accepted
  test_uc08_c_e03_terminated_member_gets_no_new_signal_while_history_preserved
    M09 :1::2:legendflow 1007 send~=accepted
    M09 :1::3:legendflow 1007 send~=accepted
    M09 :4::5:legendflow _publish_revised_research:267 send~=accepted
  test_uc08_d_n01_exact_version_link_repair_never_swaps_to_newer_version
    M09 :1::2:legendflow 1062 send~=accepted
    M09 :1::3:legendflow 1062 send~=accepted
    M09 :4::5:legendflow _publish_revised_research:267 send~=accepted
    M09 :4::6:legendflow _publish_revised_research:267 send~=accepted
  test_uc08_d_e01_terminated_member_access_denied_while_staff_retains_evidence
    M09 :1::2:legendflow 1089 send~=accepted
  test_uc08_d_e02_private_portfolio_and_supplement_isolated_with_security_audit
    M09 :1::2:legendflow 1131 send~=accepted
tests/modules/legendflow_delivery/test_ux5_host_composition.py
  test_a_rebuilt_runtime_reads_back_and_replays_without_new_effects pg
    M09 :1::2:legendflow _deliver:332 send=accepted
    M09-status :3 345 publish=accepted
    M09-status :4 345 publish=accepted
    M09-status :5 345 publish=accepted
  test_other_tenants_and_unbound_members_are_refused pg
    M09 :1::2:legendflow _deliver:332 send=accepted
tests/modules/legendflow_delivery/test_ux5_journal_loss.py
  test_restored_queue_requires_existing_reservation[empty]
  test_restored_queue_requires_existing_reservation[unrelated]
    M09 :1::2:legendflow 32 send=accepted, 40 lookup=accepted
  test_missing_history_does_not_authorize_a_retry[answer0]
    M09 :1::2:legendflow 53 send=accepted, 58 lookup=unknown *2
  test_missing_history_does_not_authorize_a_retry[answer1]
    M09 :1::2:legendflow 53 send=accepted, 58 lookup=rejected *2
  test_missing_history_does_not_authorize_a_retry[answer2]
    M09 :1::2:legendflow 53 send=accepted, 58 lookup=accepted *2
  test_missing_history_does_not_authorize_a_retry[answer3]
    M09 :1::2:legendflow 53 send=accepted, 58 lookup=accepted for another key *2
  test_missing_history_does_not_authorize_a_retry[answer4]
  test_missing_history_does_not_authorize_a_retry[answer5]
    M09 :1::2:legendflow 53 send=accepted, 58 lookup=accepted *2
  test_replay_before_enqueue_uses_provider_key_in_recovery[1]
  test_replay_before_enqueue_uses_provider_key_in_recovery[unexpected]
  test_replay_before_enqueue_uses_provider_key_in_recovery[]
    M09 :1::2:legendflow 68 send=accepted, 76 lookup=accepted
  test_recovery_unknown_and_new_process_cannot_dispatch_replayed_job
    M09 :1::2:legendflow 88 lookup=unknown, 92 lookup=unknown
  test_preexisting_job_is_lookup_only_even_if_original_volume_is_intact
    M09 :1::2:legendflow 101 lookup=unknown
  test_volume_switch_between_prepare_and_claim
    M09 :1::2:legendflow 118 lookup=unknown
  test_replaying_with_a_new_id_cannot_claim_an_attempted_provider_key
    M09 :1::2:legendflow 127 send=accepted, 132 lookup=accepted
  test_rebuilt_id_must_match_previous_provider_reference
    M09 :1::2:legendflow 140 send=accepted, 144 lookup=accepted
  test_recovery_hold_survives_removing_setting[False]
  test_recovery_hold_survives_removing_setting[True]
    M09 :1::2:legendflow 153 lookup=unknown, 161 lookup=rejected *2
  test_consumer_retry_after_reservation_or_business_commit_failure[volume]
  test_consumer_retry_after_reservation_or_business_commit_failure[commit]
    M09 :1::2:legendflow 196 send=accepted
  test_operator_timeout_during_restore_vetoes_future_send
    M09 :1::2:legendflow 209 lookup=-, 216 lookup=unknown
  test_upgrade_without_key_history[True]
    M09 :1::2:legendflow 241 send=accepted, 251 lookup=accepted
  test_upgrade_without_key_history[False]
    M09 :1::2:legendflow 255 lookup=unknown
  test_recovery_with_rolled_back_journal_and_202[reserved_snapshot]
  test_recovery_with_rolled_back_journal_and_202[both]
    M09 :1::2:legendflow 265 send=accepted, 281 lookup=unknown, 286 lookup=unknown, 289 lookup=accepted
  test_missing_journal_at_operator_timeout_blocks_rebuild
    M09 :1::2:legendflow 302 lookup=-, 307 lookup=unknown
  test_shared_journal_distinguishes_two_tenant_dispatches
    M09 :1::2:legendflow 318 send=accepted, 328 send=accepted, 330 lookup=accepted, 333 lookup=accepted
  test_offline_cutover_keeps_old_keys_and_admits_new_work[True]
    M09 :1::2:legendflow 351 send=accepted, 376 lookup=accepted, 381 lookup=accepted
    M09 :3::4:legendflow 386 send=accepted
  test_offline_cutover_keeps_old_keys_and_admits_new_work[False]
    M09 :1::2:legendflow 376 lookup=unknown, 381 lookup=unknown
    M09 :3::4:legendflow 386 send=accepted
tests/modules/legendflow_delivery/test_ux5_partial_recovery.py
  test_only_failed_member_is_sent_again_even_after_lost_response
    M09 :1::2:legendflow setup partial:87 send=accepted
    M09 :1::3:legendflow setup partial:87 send=rejected *5, 119 send=accepted
    M09 :1::4:legendflow setup partial:87 send=timeout, setup partial:87 lookup=unknown *5
  test_competing_lookup_confirms_failure_on_the_same_delivery
    M09 :1::2:legendflow setup partial:87 send=accepted
    M09 :1::3:legendflow setup partial:87 send=rejected *5
    M09 :1::4:legendflow setup partial:87 send=timeout, setup partial:87 lookup=unknown *5, call:42 lookup~=rejected, 150 send=accepted
  test_failed_lookup_and_replay_query_only_the_unknown_original
    M09 :1::2:legendflow setup partial:87 send=accepted
    M09 :1::3:legendflow setup partial:87 send=rejected *5
    M09 :1::4:legendflow setup partial:87 send=timeout, setup partial:87 lookup=unknown *5, call:42 lookup~=-, call:42 lookup~=unknown, call:42 lookup~=accepted
  test_recheck_before_enqueue_and_before_sending[command-entitlement]
  test_recheck_before_enqueue_and_before_sending[command-expiry]
  test_recheck_before_enqueue_and_before_sending[worker-entitlement]
  test_recheck_before_enqueue_and_before_sending[worker-expiry]
  test_approval_field_cannot_grant_authority_or_change_actor
  test_server_rejects_redrive_even_if_a_hidden_job_is_submitted[20000000-0000-0000-0000-000000000001-job_not_dead_letter]
  test_server_rejects_redrive_even_if_a_hidden_job_is_submitted[20000000-0000-0000-0000-000000000002-delivery_not_failed]
    M09 :1::2:legendflow setup partial:87 send=accepted
    M09 :1::3:legendflow setup partial:87 send=rejected *5
    M09 :1::4:legendflow setup partial:87 send=timeout, setup partial:87 lookup=unknown *5
tests/modules/legendflow_delivery/test_ux5_persistent_composition.py
  test_concurrent_same_idempotency_key_single_effect pg
    M09 :1::2:legendflow call:259 lookup~=unknown *2
  test_different_payload_same_key_is_a_conflict pg
    M09 :1::2:legendflow 289 lookup=unknown
  test_version_conflict_rejected pg
    M09 :1::2:legendflow 304 lookup=unknown
  test_reconcile_commit_failure_rolls_back_command_and_audit pg
    M09 :1::2:legendflow command:440 lookup=accepted *2
  test_outbox_does_not_collide_when_two_actors_reuse_a_command_key[reconcile] pg
    M09 :1::2:legendflow 487 send=timeout, 487 lookup=unknown, 497 lookup=accepted
    M09 :1::3:legendflow 487 send=timeout, 487 lookup=unknown, 497 lookup=accepted
    M09-status :4 515 publish=accepted
    M09-status :5 515 publish=accepted
    M09-status :6 515 publish=accepted
    M09-status :7 515 publish=accepted
    M09-status :8 515 publish=accepted
    M09-status :9 515 publish=accepted
  test_outbox_does_not_collide_when_two_actors_reuse_a_command_key[webhook] pg
    M09 :1::2:legendflow 487 send=timeout, 487 lookup=unknown
    M09 :1::3:legendflow 487 send=timeout, 487 lookup=unknown
    M09-status :4 515 publish=accepted
    M09-status :5 515 publish=accepted
    M09-status :6 515 publish=accepted
    M09-status :7 515 publish=accepted
    M09-status :8 515 publish=accepted
    M09-status :9 515 publish=accepted
  test_routed_two_members_recover_original_without_resend pg
    M09 :1::2:legendflow 533 send=accepted
    M09 :1::3:legendflow 533 send=timeout, 533 lookup=unknown, 547 lookup~=accepted
    M09-status :4 564 publish=accepted
    M09-status :5 564 publish=accepted
    M09-status :6 564 publish=accepted
    M09-status :7 564 publish=accepted
    M09-status :8 564 publish=accepted
  test_version_race_with_distinct_keys_rejects_one_writer pg
    M09 :1::2:legendflow call:610 lookup~=unknown *2
  test_reconciliation_wins_during_failed_send_authorization pg
    M09 :1::2:legendflow denied:784 lookup=accepted
  test_send_raises_timeout_preserves_lookup_only_recovery pg
    M09 :1::2:legendflow 808 send=-, 808 lookup=-, 817 lookup=accepted
  test_http_lookup_timeout_allows_same_command_after_restart pg
    M09 :1::2:legendflow 829 send=timeout, 829 lookup=unknown, 837 lookup~=-, 847 lookup~=accepted
  test_unknown_after_stop_still_resolves_original_without_resending[withdrawal] pg
  test_unknown_after_stop_still_resolves_original_without_resending[revocation] pg
  test_unknown_after_stop_still_resolves_original_without_resending[expiry] pg
    M09 :1::2:legendflow 869 send=timeout, 869 lookup=unknown, 885 lookup=accepted
  test_attempt_times_follow_authorization_and_the_actual_provider_call[send] pg
    M09 :1::2:legendflow 920 send=accepted
  test_attempt_times_follow_authorization_and_the_actual_provider_call[lookup] pg
    M09 :1::2:legendflow 920 send=timeout, 920 lookup=accepted
  test_attempt_times_follow_authorization_and_the_actual_provider_call[reconcile] pg
    M09 :1::2:legendflow 920 send=timeout, 920 lookup=unknown, 926 lookup=accepted
  test_worker_crash_after_send_recovers_lease_by_lookup_only pg
    M09 :1::2:legendflow 961 send=accepted, 977 lookup=accepted
  test_rebuilt_http_redrive_rechecks_deadline_and_records_latest_send_decision pg
    M09 :1::2:legendflow 1000 send=rejected *5, 1045 send=accepted
  test_provider_round_trips_do_not_hold_a_postgres_transaction pg
    M09 :1::2:legendflow 1132 send=accepted
  test_webhook_commit_failure_does_not_burn_nonce_or_receipt pg
    M09 :1::2:legendflow 1148 send=accepted
  test_timeout_reference_survives_empty_lookup_and_refuses_replacement pg
    M09 :1::2:legendflow 1201 send=timeout, 1201 lookup=unknown, 1209 lookup=accepted, 1213 lookup=accepted
  test_interrupted_timeout_lookup_preserves_reference_before_restart pg
    M09 :1::2:legendflow 1229 send=timeout, 1229 lookup=-, 1239 lookup=accepted
  test_unrelated_rejection_cannot_make_unknown_retryable[worker] pg
    M09 :1::2:legendflow 1256 send=timeout, 1256 lookup=unknown, 1265 lookup=rejected, 1275 lookup=accepted
  test_unrelated_rejection_cannot_make_unknown_retryable[operator] pg
    M09 :1::2:legendflow 1256 send=timeout, 1256 lookup=unknown, 1267 lookup=rejected, 1275 lookup=accepted
  test_configured_platform_http_reauthenticates_and_recovers_the_original_record pg
  test_platform_discovery[test-configured] pg
    M09 :1::2:legendflow _seed_unknown_delivery:1389 send=timeout, _seed_unknown_delivery:1389 lookup=unknown, _assert_platform_recovery:1425 lookup~=accepted
  test_platform_discovery[test-no-host] pg
  test_platform_discovery[test-no-resolver] pg
  test_platform_discovery[test-mixed] pg
  test_platform_discovery[test-synthetic] pg
    M09 :1::2:legendflow _seed_unknown_delivery:1389 send=timeout, _seed_unknown_delivery:1389 lookup=unknown
  test_platform_discovery[development-configured] pg
    M09 :1::2:legendflow _seed_unknown_delivery:1389 send=timeout, _seed_unknown_delivery:1389 lookup=unknown, _assert_platform_recovery:1425 lookup~=accepted
  test_platform_discovery[development-no-host] pg
  test_platform_discovery[development-no-resolver] pg
  test_platform_discovery[development-mixed] pg
  test_platform_discovery[development-synthetic] pg
    M09 :1::2:legendflow _seed_unknown_delivery:1389 send=timeout, _seed_unknown_delivery:1389 lookup=unknown
  test_platform_discovery[production-configured] pg
    M09 :1::2:legendflow _seed_unknown_delivery:1389 send=timeout, _seed_unknown_delivery:1389 lookup=unknown, _assert_platform_recovery:1425 lookup~=accepted
  test_platform_discovery[production-no-host] pg
  test_platform_discovery[production-no-resolver] pg
    M09 :1::2:legendflow _seed_unknown_delivery:1389 send=timeout, _seed_unknown_delivery:1389 lookup=unknown
tests/modules/legendflow_delivery/test_ux5_postgres_recovery.py
  test_inbox_ordering_after_restart_distinguishes_contract_from_entitlement pg +
    nothing
  test_two_process_recovery_reads_back_full_delivery_attempt_receipt_and_job_state pg +
  test_redispatch_after_restart_skips_the_already_created_delivery pg +
    M09 :1::2:legendflow _dispatch_and_deliver:76 send#1=accepted
  test_unknown_outcome_after_restart_looks_up_the_original_record_before_resending pg +
    M09 :1::2:legendflow _dispatch_with_provider_timeout:182 send#1=timeout, _dispatch_with_provider_timeout:182 lookup#1=unknown, _reconcile_unknown_after_restart:221 lookup#2=accepted
tests/modules/legendflow_delivery/test_ux5_postgres_repository.py
  test_rebuilt_repository_reads_back_every_stored_record pg +
    M09 :1::2:legendflow 177 send=accepted
    M09 :1::2:line 177 send=accepted
    M09 :1::3:legendflow 177 send=timeout, 177 lookup=unknown, 186 lookup=accepted
    M09-status :4 188 publish=accepted
    M09-status :5 188 publish=accepted
  test_failed_receipt_commit_leaves_no_partial_write[idempotency_record] pg
  test_failed_receipt_commit_leaves_no_partial_write[outbox] pg
    M09 :1::2:legendflow 266 send=accepted
    M09 :1::3:legendflow 266 send=accepted
    M09 :1::2:line 266 send=accepted
  test_two_workers_racing_for_the_same_jobs_send_each_message_once[False] pg
    M09 :1::2:legendflow <lambda>:332 send~=accepted
    M09 :1::3:legendflow <lambda>:332 send~=accepted
    M09 :1::2:line <lambda>:332 send~=accepted
  test_two_workers_racing_for_the_same_jobs_send_each_message_once[True] pg
    M09 :1::2:legendflow 326 send=timeout, 326 lookup=unknown, <lambda>:332 lookup~=accepted
    M09 :1::3:legendflow 326 send=timeout, 326 lookup=unknown, <lambda>:332 lookup~=accepted
    M09 :1::2:line 326 send=timeout, 326 lookup=unknown, <lambda>:332 lookup~=accepted
  test_job_taken_over_before_processing_does_not_stop_the_batch[rival-False] pg
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::2:line 384 send=accepted
    M09 :1::3:legendflow 392 send=accepted
    or
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::3:legendflow 384 send=accepted
    M09 :1::2:line 392 send=accepted
    or
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::3:line 384 send=accepted
    M09 :1::3:legendflow 392 send=accepted
  test_job_taken_over_before_processing_does_not_stop_the_batch[rival-True] pg
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::2:line 384 send=accepted
    M09 :1::3:legendflow take_over:381 send=accepted
    or
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::3:legendflow 384 send=accepted
    M09 :1::2:line take_over:381 send=accepted
    or
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::3:line 384 send=accepted
    M09 :1::3:legendflow take_over:381 send=accepted
  test_job_taken_over_before_processing_does_not_stop_the_batch[slow-False] pg
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::2:line 384 send=accepted
    M09 :1::3:legendflow 392 send=accepted
    or
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::3:legendflow 384 send=accepted
    M09 :1::2:line 392 send=accepted
    or
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::3:line 384 send=accepted
    M09 :1::3:legendflow 392 send=accepted
  test_job_taken_over_before_processing_does_not_stop_the_batch[slow-True] pg
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::2:line 384 send=accepted
    M09 :1::3:legendflow take_over:381 send=accepted
    or
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::3:legendflow 384 send=accepted
    M09 :1::2:line take_over:381 send=accepted
    or
    M09 :1::2:legendflow 384 send=accepted
    M09 :1::3:line 384 send=accepted
    M09 :1::3:legendflow take_over:381 send=accepted
  test_job_taken_over_during_the_send_keeps_the_new_holders_result pg
    M09 :1::2:legendflow 411 send=accepted
    M09 :1::2:line 411 send=accepted
    M09 :1::3:legendflow 411 send=accepted, finish_first:407 lookup=accepted
    or
    M09 :1::2:legendflow 411 send=accepted
    M09 :1::3:legendflow 411 send=accepted
    M09 :1::2:line 411 send=accepted, finish_first:407 lookup=accepted
    or
    M09 :1::2:legendflow 411 send=accepted
    M09 :1::3:line 411 send=accepted
    M09 :1::3:legendflow 411 send=accepted, finish_first:407 lookup=accepted
  test_slow_first_send_does_not_expire_the_rest_of_the_batch pg
    M09 :1::2:legendflow 440 send=accepted
    M09 :1::3:legendflow 440 send=accepted
    M09 :1::2:line 440 send=accepted
  test_event_taken_over_before_publishing_is_left_to_its_new_holder[rival] pg
  test_event_taken_over_before_publishing_is_left_to_its_new_holder[slow] pg
    M09-status :1 467 publish=accepted
    M09-status :2 467 publish=accepted
    M09-status :3 475 publish=accepted
  test_event_taken_over_while_publishing_keeps_the_new_holders_lease[None-rival] pg
  test_event_taken_over_while_publishing_keeps_the_new_holders_lease[None-slow] pg
    M09-status :1 494 publish=accepted
    M09-status :2 494 publish=accepted
    M09-status :3 494 publish=accepted
  test_event_taken_over_while_publishing_keeps_the_new_holders_lease[timeout-rival] pg
  test_event_taken_over_while_publishing_keeps_the_new_holders_lease[timeout-slow] pg
    M09-status :1 494 publish=-
    M09-status :2 494 publish=-
    M09-status :3 494 publish=-
  test_event_taken_over_while_publishing_keeps_the_new_holders_lease[unknown-rival] pg
  test_event_taken_over_while_publishing_keeps_the_new_holders_lease[unknown-slow] pg
    M09-status :1 494 publish=-, 494 lookup=not_found
    M09-status :2 494 publish=-, 494 lookup=not_found
    M09-status :3 494 publish=-, 494 lookup=not_found
  test_every_event_is_published_under_a_full_lease pg
    M09-status :1 515 publish=accepted
    M09-status :2 515 publish=accepted
    M09-status :3 515 publish=accepted
  test_storage_failure_during_a_batch_is_not_a_lost_lease pg
    M09 :1::2:legendflow <lambda>:527 send=accepted
    M09 :1::3:legendflow <lambda>:527 send=accepted
    M09 :1::2:line <lambda>:527 send=accepted
    M09-status :4 <lambda>:529 publish=accepted
    M09-status :5 <lambda>:529 publish=accepted
    M09-status :6 <lambda>:529 publish=accepted
    M09-status :7 <lambda>:529 publish=accepted
    M09-status :8 <lambda>:529 publish=accepted
    M09-status :9 <lambda>:529 publish=accepted
  test_other_errors_still_stop_the_batch[error0]
  test_other_errors_still_stop_the_batch[error1]
  test_other_errors_still_stop_the_batch[error2]
  test_other_errors_still_stop_the_batch[error3]
  test_other_errors_still_stop_the_batch[error4]
    M09-status :1 564 publish=-
tests/modules/legendflow_delivery/test_ux5_redrive_preflight.py
  test_expiry_removes_action_and_dead_letter_details_and_blocks_direct_post
  test_unreadable_report_and_unavailable_authorities_leave_no_retry
  test_report_lookup_cannot_outlive_content_or_switch_supporting_versions
  test_right_suspended_during_report_read_blocks_retry_before_event_arrives
  test_late_delivery_receipt_wins_during_preflight
    M09 :1::2:legendflow setup failed_delivery:45 send=rejected *5
  test_only_authorized_current_command_retries_original_once_with_newer_report_present
    M09 :1::2:legendflow 238 send=accepted
    M09 :3::4:legendflow setup failed_delivery:45 send=rejected *5, 275 send=accepted
  test_link_breaking_after_acceptance_still_blocks_worker_send
    M09 :1::2:legendflow setup failed_delivery:45 send=rejected *5
tests/modules/legendflow_delivery/test_ux5_remaining_delivery_flows.py
  test_original_and_necessary_notice_have_separate_receipts[False-withdrawn]
    M09 :1::2:legendflow 44 send=accepted
    M09 withdrawn_notice::1::2 61 send=timeout, 61 lookup=unknown, 64 lookup=accepted
  test_original_and_necessary_notice_have_separate_receipts[False-corrected]
    M09 :1::2:legendflow 44 send=accepted
    M09 corrected_notice::1::2 61 send=timeout, 61 lookup=unknown, 64 lookup=accepted
  test_original_and_necessary_notice_have_separate_receipts[True-withdrawn]
    M09 :1::2:legendflow 44 send=accepted
    M09 withdrawn_notice::1::2 61 send=timeout, 61 lookup=unknown, 64 lookup=accepted
  test_original_and_necessary_notice_have_separate_receipts[True-corrected]
    M09 :1::2:legendflow 44 send=accepted
    M09 corrected_notice::1::2 61 send=timeout, 61 lookup=unknown, 64 lookup=accepted
  test_no_notice_after_opt_out_or_unconfirmed_send
    M09 :1::2:legendflow 86 send=accepted
  test_only_failed_notice_redriven_for_former_recipient
    M09 :1::2:legendflow 201 send=accepted
    M09 :1::3:legendflow 201 send=accepted
    M09 corrected_notice::1::2 217 send=accepted
    M09 corrected_notice::1::3 217 send=rejected *5, 234 send=accepted
    or
    M09 :1::2:legendflow 201 send=accepted
    M09 :1::3:legendflow 201 send=accepted
    M09 corrected_notice::1::3 217 send=accepted
    M09 corrected_notice::1::2 217 send=rejected *5, 234 send=accepted
  test_retained_history_detail_is_visible_only_to_former_recipient
    M09 :1::2:legendflow 306 send=accepted
tests/modules/legendflow_delivery/test_ux5_report_eligibility.py
  test_member_joining_after_publication_can_read_shared_report_without_delivery
    M09 :1::2:legendflow 58 send~=accepted
  test_another_signed_service_does_not_match_an_active_right
    M09 :1::2:legendflow setup published:122 send~=accepted
tests/modules/legendflow_delivery/test_ux5_restore_delivery.py
  test_restore_before_first_attempt[None]
    M09 :1::2:legendflow 28 send=accepted, 36 lookup=accepted
  test_restore_before_first_attempt[reply1]
    M09 :1::2:legendflow 28 send=accepted, 36 lookup=-, 43 lookup=-
  test_restore_before_first_attempt[reply2]
    M09 :1::2:legendflow 28 send=accepted, 36 lookup=rejected, 43 lookup=rejected
  test_restore_before_first_attempt[reply3]
    M09 :1::2:legendflow 28 send=accepted, 36 lookup=accepted, 43 lookup=accepted
  test_restore_before_first_attempt[reply4]
    M09 :1::2:legendflow 28 send=accepted, 36 lookup=unknown, 43 lookup=unknown
  test_restore_before_first_attempt[reply5]
    M09 :1::2:legendflow 28 send=accepted, 36 lookup=-, 43 lookup=-
  test_restore_before_first_attempt[reply6]
    M09 :1::2:legendflow 28 send=accepted, 36 lookup=rejected for another key, 43 lookup=rejected for another key
  test_restore_before_first_attempt[reply7]
    M09 :1::2:legendflow 28 send=accepted, 36 lookup=accepted for another key, 43 lookup=accepted for another key
  test_restore_contradictory_rejection_cannot_unlock_send
    M09 :1::2:legendflow 57 send=accepted, 60 lookup=rejected, 62 lookup=rejected, 66 lookup=rejected
  test_lookup_error_cannot_fabricate_original_send_timeout
    M09 :1::2:legendflow 79 send=unknown, 79 lookup=unknown, 87 lookup=unknown, 87 lookup=accepted, 87 lookup=rejected
  test_failed_backup_lookup_does_not_authorize_new_send[reply0-False]
    M09 :1::2:legendflow 111 send=rejected, 116 send=timeout, 116 lookup=unknown, 119 lookup=unknown, 121 lookup=unknown
  test_failed_backup_lookup_does_not_authorize_new_send[reply0-True]
    M09 :1::2:legendflow 106 send=accepted
    M09 withdrawn_notice::1::2 111 send=rejected, 116 send=timeout, 116 lookup=unknown, 119 lookup=unknown, 121 lookup=unknown
  test_failed_backup_lookup_does_not_authorize_new_send[reply1-False]
    M09 :1::2:legendflow 111 send=rejected, 116 send=timeout, 116 lookup=unknown, 119 lookup=rejected for another key, 121 lookup=rejected for another key
  test_failed_backup_lookup_does_not_authorize_new_send[reply1-True]
    M09 :1::2:legendflow 106 send=accepted
    M09 withdrawn_notice::1::2 111 send=rejected, 116 send=timeout, 116 lookup=unknown, 119 lookup=rejected for another key, 121 lookup=rejected for another key
  test_confirmed_webhook_survives_restore
    M09 :1::2:legendflow 136 send=timeout, 136 lookup=unknown, 143 lookup=rejected, 145 lookup=rejected
  test_restore_resolves_before_suppression[expiry]
  test_restore_resolves_before_suppression[terminated]
  test_restore_resolves_before_suppression[withdrawn]
  test_restore_resolves_before_suppression[corrected]
    M09 :1::2:legendflow 162 send=accepted, 170 lookup=accepted
  test_immediate_lookup_validation[invalid-unknown]
    M09 :1::2:legendflow 187 send=invalid, 187 lookup=accepted
  test_immediate_lookup_validation[timeout-accepted]
    M09 :1::2:legendflow 187 send=timeout, 187 lookup=accepted
  test_dead_letter_redrive_cannot_reuse_rejection_after_restore
    M09 :1::2:legendflow 201 send=rejected *5, redrive:213 send=timeout, redrive:213 lookup=unknown, 218 lookup=unknown, redrive:213 lookup=unknown
  test_unavailable_journal_cannot_suppress_or_send
    M09 :1::2:legendflow 234 lookup=unknown
  test_acceptance_veto_precedes_outbox_commit
    M09 :1::2:legendflow 261 send=accepted, 266 lookup=rejected, 269 lookup=accepted
  test_second_confirmation_matches_bound_reference_without_key_echo
    M09 :1::2:legendflow 281 send=timeout, 281 lookup=unknown, 285 lookup=accepted *2
  test_invalid_send_reference_requires_keyed_confirmation[   ]
  test_invalid_send_reference_requires_keyed_confirmation[7]
  test_invalid_send_reference_requires_keyed_confirmation[invalid2]
  test_invalid_send_reference_requires_keyed_confirmation[None]
    M09 :1::2:legendflow 307 send=accepted, 307 lookup=accepted, 311 lookup=accepted
tests/modules/recovery/probe_ux5_open_gaps.py
  test_g18_a_delivery_sent_after_the_backup_is_looked_up_before_sending[original]
    M09 :1::2:legendflow 45 send=accepted, 62 lookup=accepted
  test_g18_a_delivery_sent_after_the_backup_is_looked_up_before_sending[unknown]
    M09 :1::2:legendflow 45 send=accepted, 62 lookup=unknown, 71 lookup=accepted
  test_g18_a_delivery_sent_after_the_backup_is_looked_up_before_sending[wrong_key]
    M09 :1::2:legendflow 45 send=accepted, 62 lookup=accepted for another key, 71 lookup=accepted
  test_g18_a_delivery_sent_after_the_backup_is_looked_up_before_sending[wrong_reference]
    M09 :1::2:legendflow 45 send=accepted, 62 lookup=accepted, 71 lookup=accepted
test_gaps.py
  test_g1_model_common_report_readable_without_test_authority
    M09 :1::2:legendflow 40 send~=accepted
  test_g2_sales_can_query_customer_deliveries_with_adoption_field
    M09 :1::2:legendflow 49 send~=accepted
  test_g3_supervisor_can_list_dead_letter_deliveries_over_http
    M09 :1::2:legendflow 60 send~=accepted
  test_g4b_expired_dead_letter_omits_redrive_action
    M09 :1::2:legendflow 95 send=rejected *5
  test_g4c_redrive_blocks_unreadable_report_at_command_time
    M09 :1::2:legendflow 121 send=rejected *5
  test_g5_withdrawal_creates_separate_notice_delivery
    M09 :1::2:legendflow 141 send~=accepted
    M09 withdrawn_notice::1::2 145 send~=accepted
  test_g6_deliveries_supports_publication_id_filter
    M09 :1::2:legendflow 157 send~=accepted
    M09 :3::4:legendflow 158 send~=accepted
  test_g7_terminated_member_receives_withdrawal_notice
    M09 :1::2:legendflow 166 send~=accepted
    M09 withdrawn_notice::1::2 172 send~=accepted
  test_g8_report_access_distinguishes_denial_reasons
    M09 :1::2:legendflow 186 send~=accepted
    M09 :1::3:legendflow 186 send~=accepted
  test_g9_terminated_member_has_historical_access_policy_response
    M09 :1::2:legendflow 208 send~=accepted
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


def steps_of(case):
    text = STEPS.get(case) or STEPS[case.partition("[")[0]]
    return [line.strip() for line in re.sub(r"\n +(?=[:\]])", " ", text.strip()).splitlines()]


def check_steps(row):
    """Raise when the record of a watched test does not show what its pinned source does."""
    case = case_of(row["node"])
    requests, effects = row["requests"], row["effects"]
    require(effects is not None and requests is not None, "not observed")
    # Both lists were written as things happened, with one count for the two of them.
    order = [[e["seq"] for e in part] for part in (requests, effects)]
    require(all(part == sorted(part) for part in order) and sorted(sum(order, [])) == list(range(len(requests + effects))),
            "order of the record")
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
    judged = JUDGED.get(case, ()) if outcome(row) == "passed" else ()

    def asked(step):
        return re.sub(r" \d{3}( .*)?$", "", step) if step and int(step.split()[0]) in judged else step
    for a, e in itertools.zip_longest(trail(row), steps_of(case)):
        require((asked(a) == asked(e)) if judged else a == e, f"step {e}, recorded {a}")


@functools.cache
def pinned_test(source, name):
    """A pinned test, the lines on which Python has code of it, and for its plain statements the order of their lines.

    What only a failing assertion prints is none of these lines. A statement is plain when nothing in it branches or repeats,
    and pytest does not rewrite it.
    """
    function = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == name)
    code = next(c for c in compile(source, name, "exec").co_consts if getattr(c, "co_name", None) == name)
    order = [line for *_, line in code.co_lines() if line]
    lines, plain = set(order), {}
    branching = ast.comprehension, ast.BoolOp, ast.IfExp, ast.Assert, ast.With, ast.For, ast.If, ast.FunctionDef
    for node in ast.walk(function):
        if isinstance(node, ast.stmt) and not any(isinstance(n, branching) for n in ast.walk(node)):
            plain[node.lineno, node.end_lineno] = [n for n, _ in itertools.groupby(n for n in order if node.lineno <= n <= node.end_lineno)]
        if isinstance(node, ast.Assert) and node.msg:
            lines -= set(range(node.test.end_lineno + 1, node.msg.end_lineno + 1))
    return function, lines, plain


class Stopped(Exception):
    """The statement in which a test stopped, with its first and last line."""


# How often a loop runs whose source does not say so itself: B-N01 has three members.
LOOPS = {"messages.items()": 3}


def turns(loop):
    if isinstance(loop.iter, ast.Tuple):
        return len(loop.iter.elts)
    text = ast.unparse(loop.iter)
    return LOOPS[text] if text in LOOPS else int(re.fullmatch(r"range\((\d+)\)", text)[1])


def stored(node):
    """The names that this statement sets, those of its comprehensions left out."""
    inner = {n for c in ast.walk(node) if isinstance(c, ast.comprehension) for n in ast.walk(c.target)}
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n not in inner}


def walk(row, source):
    """Follow the recorded lines through the pinned test: the statements it finished, in order, and the one in which it stopped.

    Raises when no run of this variant leaves these lines. The branch of an if follows from the parameter, a statement leaves
    every line on which it has code, and a with comes back to its first line. After a stop only the enclosing withs do so.
    """
    name, _, variant = row["node"].rsplit("::", 1)[-1].partition("[")
    function, needed, plain = pinned_test(source, name)
    lines, at, done = row["lines"], 0, []
    require(all(one != other for one, other in itertools.pairwise(lines)), f"{row['node']}: a line twice in a row")
    if "call" not in row["phases"]:
        # Only an interrupted session leaves a call without a result.
        require(not lines or list(row["phases"]) == ["setup"], f"{row['node']}: lines of a test that was not called")
        return [], None
    stopped = row["phases"]["call"] != "passed"
    stop = next((e["stop"] for e in row["errors"] if e["phase"] == "call"), None)
    given = {ast.literal_eval(c.args[0]): variant.removesuffix("]") for c in function.decorator_list}

    def take(node, first, last, heads, whole=True):
        nonlocal at
        start = at
        while at < len(lines) and first <= lines[at] <= last:
            at += 1
        seen = set(lines[start:at])
        require(seen, f"missing steps: {row['node']} line {first}, recorded {lines[at:at + 1]}")
        if stopped and (stop is None or stop in seen) and heads.issuperset(lines[at:]):
            raise Stopped(node, first, last)
        missing = needed.intersection(range(first, last + 1)) - seen if whole else ()
        require(not missing, f"missing steps: {row['node']} line {min(missing, default=0)}")
        require(lines[start:at] == plain.get((first, last), lines[start:at]), f"{row['node']}: order of the lines {lines[start:at]}")

    def run(body, heads):
        for node in body:
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                continue
            if isinstance(node, ast.If):
                take(node, node.lineno, node.test.end_lineno, heads)
                run(node.body if eval(compile(ast.Expression(node.test), name, "eval"), {}, given) else node.orelse, heads)
                continue
            if not isinstance(node, (ast.With, ast.For)):
                take(node, node.lineno, node.end_lineno, heads)
                done.append(node)
                continue
            head = node.lineno, node.body[0].lineno - 1
            take(node, *head, heads)
            if isinstance(node, ast.With):
                run(node.body, heads.union(range(head[0], head[1] + 1)))
                take(node, *head, heads, whole=False)
                continue
            count = len(done)
            for _ in range(turns(node)):
                run(node.body, heads)
                take(node, *head, heads, whole=False)
            # What a loop sets is not followed any further, see replay.
            done[count:] = [node]
    try:
        run(function.body, frozenset())
    except Stopped as exc:
        return done, exc.args
    require(not stopped and at == len(lines), f"{row['node']}: steps after the end of the test, or a stop at no line")
    return done, None


class Kept(dict):
    """An answer as the observer keeps it. A field that it does not have is an error of its own."""

    def __missing__(self, key):
        raise Unkept(key)


class Unkept(Exception):
    pass


def kept(value):
    if isinstance(value, dict):
        return Kept({k: kept(v) for k, v in value.items()})
    return list(map(kept, value)) if isinstance(value, list) else value


class Asking(ast.NodeTransformer):
    """Puts a recorded answer in the place of each request that a statement makes itself."""

    def __init__(self, test, requests):
        self.test, self.requests, self.answers = test, list(requests), {}

    def visit_Call(self, node):
        text = ast.unparse(node.func)
        if text == "seed.call":
            actor, method = (ast.literal_eval(a) for a in node.args[:2])
            expect = next((ast.literal_eval(k.value) for k in node.keywords if k.arg == "expect"), (200, 201, 202))
        elif text in ("seed.client.get", "seed.client.post"):
            # The headers can come from a variable. Then only the method tells.
            names = [ast.literal_eval(c.args[0]) for k in node.keywords if k.arg == "headers" for c in ast.walk(k.value)
                     if isinstance(c, ast.Call) and ast.unparse(c.func) == "_auth"]
            actor, method, expect = names[0] if names else None, text.rpartition(".")[2].upper(), None
        else:
            return self.generic_visit(node)
        # A helper in the same statement has requests of its own.
        found = next((r for r in self.requests if r["method"] == method and actor in (None, r["actor"])), None)
        where = f"{self.test} line {node.lineno}"
        require(found, f"{where}: no {method} of {actor or 'anyone'}")
        self.requests.remove(found)
        status, body = found["status"], kept(found["response"])
        require(expect is None or status in expect, f"{where}: goes on after {status}")
        require(status < 400 or type(body.get("code")) is str, f"{where}: refused without a code")
        name = f"answer {len(self.answers)}"
        self.answers[name] = SimpleNamespace(status=status, status_code=status, body=body, json=lambda: body,
                                             headers=Kept({"idempotency-replayed": found["replay"]}))
        return ast.copy_location(ast.Name(name, ast.Load()), node)


SAFE = {f.__name__: f for f in (all, any, bool, dict, int, len, list, max, min, range, set, sorted, str, sum, tuple, zip)}


def replay(row, done, stop):
    """Run once more, on the recorded answers, the statements of the pinned test that rest on nothing else.

    So what a green test claims is read from its own assertions, and not from what the pinned product is known to answer.
    Raises when an assertion that was passed does not hold, or when the one at which the test stopped does.
    """
    known = {}
    for node in done + ([stop[0]] if stop else []):
        last = bool(stop) and node is stop[0]
        names = stored(node)
        if isinstance(node, (ast.For, ast.With, ast.If, ast.FunctionDef)):
            known = {k: v for k, v in known.items() if k not in names}
            continue
        where, error = f"{row['node']} line {node.lineno}", next((e for e in row["errors"] if e["phase"] == "call"), None)
        if last and not (isinstance(node, ast.Assert) and error and asserted(error) and error["stop"] == error["line"]
                         and error["raised"].endswith(f":{error['line']}") and error["type"] == "AssertionError"):
            continue
        asking = Asking(row["node"], (r for r in row["requests"] if node.lineno <= r["line"] <= node.end_lineno))
        copied = asking.visit(copy.deepcopy(node))
        scope = {**known, **asking.answers}
        inner = {n.id for c in ast.walk(copied) if isinstance(c, ast.comprehension) for n in ast.walk(c.target) if isinstance(n, ast.Name)}
        part = copied.test if isinstance(copied, ast.Assert) else copied
        read_names = {n.id for n in ast.walk(part) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)} - inner
        for name in names:
            known.pop(name, None)
        if read_names <= scope.keys() | SAFE.keys() and not any(isinstance(n, ast.Lambda) for n in ast.walk(part)):
            scope["__builtins__"] = SAFE
            holds = not last
            try:
                if isinstance(copied, ast.Assert):
                    holds = bool(eval(compile(ast.Expression(part), "pinned", "eval"), scope))
                else:
                    exec(compile(ast.Module([copied], []), "pinned", "exec"), scope)
                    known.update((name, scope[name]) for name in names)
            except Unkept as exc:
                require(exc.args[0] in DROPPED, f"{where}: its answer lacks {exc}")
            except (LookupError, TypeError, ValueError) as exc:
                raise ValueError(f"{where}: {type(exc).__name__}: {exc}") from exc
            require(holds != last, f"{where}: the recorded answer {'bears' if last else 'contradicts'} the assertion")
        for name in names & LOCALS:
            require(name in row.get("locals", {}), f"{where}: {name} not observed")
            known[name] = row["locals"][name]


# The names of a test that give its originals, in the order of FACTS.
NAMED = {"key_c": ["delivered", "unknown", "failed"], "failed_job": ["job"], "ref": ["original"]}


def exchange(step):
    """Of a step in the form of STEPS its line, who and what, without the answer. None for a send, a lookup or an original."""
    found = re.match(r"(\d+) (\S+ (?:GET|POST|PATCH) \S+)", step)
    return found and (int(found[1]), re.sub(r":\d+", ":", found[2]))


def check_stop(row, done, stop):
    """A red test has made the requests and sends of every statement that it finished. What came after its stop is not asked."""
    case, first = case_of(row["node"]), stop[1]
    expected, recorded = [], []
    for step in filter(None, map(exchange, steps_of(case))):
        if step[0] < first:
            expected.append(step)
    for r in filter(is_step, row["requests"]):
        query = "&".join(f"{k}={v}" for k, v in sorted(r["query"].items()))
        path = r["path"].removeprefix("/api/v1") + ("?" + query if query else "")
        if r["line"] < first:
            recorded.append((r["line"], f"{r['actor'] or '-'} {r['method']} {UUID.sub(':', path)}"))
    require(recorded == expected, f"{row['node']}: requests before line {first}: {recorded}, expected {expected}")
    sent = {int(step.split()[0]) for step in steps_of(case) if re.match(r"\d+ (send|lookup)", step)}
    silent = {n for n in sent if n < first} - {e["line"] for e in row["effects"]}
    require(not silent, f"{row['node']}: nothing sent or looked up at the lines {sorted(silent)}")
    assigned = set().union(*map(stored, done)) if done else set()
    roles = [role for name, found in NAMED.items() if name in assigned for role in found]
    require(case.partition("[")[0] not in FACTS or list(row.get("facts", {})) == roles, f"{row['node']}: originals of the test")


def known_stop(row):
    """The probe whose known red this is: the same assertion, message and last answer."""
    rule, error = PROBES.get((case_of(row["node"]) or "").upper()), next(iter(row.get("errors") or []), None)
    return bool(rule and error and outcome(row) == "failed" and error["raised"] == f"test_gaps.py:{rule[0]}" and error["line"] == rule[0]
                and rule[1] in (error["message"].splitlines() or [""])[0])


def check_run(row, source):
    """Raise when the record of a watched test contradicts itself, whatever its result."""
    done, stop = walk(row, source)
    red = outcome(row) != "passed"
    if not red and step_problem(row):
        return  # matrix reports this one as an error
    if "call" not in row["phases"]:
        return
    require(row["requests"] is not None and row["effects"] is not None, f"{row['node']}: not observed")
    at = 0
    for event in sorted(row["requests"] + row["effects"], key=lambda e: e["seq"]):
        require(event["line"] in row["lines"][at:], f"{row['node']}: line {event['line']} of an exchange is not in its place")
        at = row["lines"].index(event["line"], at)
    if stop:
        check_stop(row, done, stop)
    replay(row, done, stop)
    if stop:
        require(not known_stop(row) or not step_problem(row), f"{row['node']}: the known stop, but {step_problem(row)}")


def check_phases(row, ended):
    """The phases of a test follow one another, each failed one has its error, and only a test that was called has a duration."""
    phases, node = row["phases"], row["node"]
    whole = ["setup", "call", "teardown"] if phases.get("setup") == "passed" else ["setup", "teardown"]
    require(list(phases) == whole or not ended and list(phases) == whole[:len(phases)], f"{node}: phases {phases}")
    require(set(phases.values()) <= {"passed", "failed", "skipped"}, f"{node}: phases {phases}")
    require([e["phase"] for e in row["errors"]] == [p for p in phases if phases[p] == "failed"], f"{node}: errors of other phases")
    require(("duration" in row) == ("call" in phases) and type(row.get("duration", 0.0)) in (int, float) and row.get("duration", 0) >= 0,
            f"{node}: duration")


def check_asked_before(row):
    """A red test has asked outside what it asks before its stop, in whichever of the possible ways."""
    require(row["traffic"] is not None and row["children"] is not None, f"{row['node']}: traffic not observed")
    if "call" not in row["phases"]:
        return
    test = row["node"].partition("::")[2].partition("[")[0]
    stop = next((e["stop"] for e in row["errors"] if e["phase"] == "call"), None) or (float("inf") if row["phases"]["call"] == "passed" else 0)
    seen = {(c["port"], c["phase"], str(c["at"]).removeprefix(test + ":"), c["op"]) for c in row["traffic"]}
    ways = []
    for lines in expected_traffic().get(row["node"], SimpleNamespace(either=[[]])).either:
        steps = [(line.split()[0], *found) for line in lines for found in re.findall(r"(setup |teardown )?(\S+) (\w+)~?(?:#\d+)?=", line)]
        ways.append({(port, phase.strip() or "call", place, op) for port, phase, place, op in steps
                     if phase == "setup " or not phase and place.isdigit() and int(place) < stop})
    require(any(way <= seen for way in ways), f"{row['node']}: nothing asked before line {stop}, expected {' or '.join(map(str, map(sorted, ways)))}")
    if case_of(row["node"]):
        require([(c["op"], c["key"], c["thread"]) for c in row["traffic"] if c["port"] == "M09" and c["phase"] == "call"]
                == [(e["op"], e["key"], e["thread"]) for e in row["effects"] or []], f"{row['node']}: traffic differs from the effects")


def module_of(row):
    return next((name for name, path in MODULES.items() if row["node"].startswith(path + "/")), None)


def stages(row):
    """What the product asked in one test about each original: one line for each, with its questions in their order.

    The lines are sorted by their questions, because the order of several members is left to random IDs."""
    names, asked = {}, {}
    test = row["node"].partition("::")[2].partition("[")[0]
    calls = row["traffic"]
    if test in RACES:
        # Here two workers compete. The one that publishes counts as the first, so that only what each of them did can differ.
        first = next((c["process"] for c in calls if c["process"] and c["op"] != "lookup"), 0)
        calls = [dict(c, process=c["process"] and 1 + (c["process"] != first)) for c in calls]
        calls.sort(key=lambda c: (c["process"], not c["process"] and c["op"] == "lookup"))
    for c in calls:
        place = ("" if c["phase"] == "call" else c["phase"] + " ") + str(c["at"]).removeprefix(test + ":")
        asked.setdefault((c["port"], str(c["key"])), []).append(
            f"{place} {c['op']}{'~' * (c['thread'] != 'test')}{'#%d' % c['process'] if c['process'] else ''}={c['answer'] or '-'}")
    lines = [(port, ", ".join(step + (f" *{n}" if n > 1 else "") for step, n in
                              ((step, len(list(run))) for step, run in itertools.groupby(steps))), UUID.sub(":", key), key)
             for (port, key), steps in asked.items()]
    return [f"{port} {UUID.sub(lambda m: ':' + str(names.setdefault(m[0], len(names) + 1)), key)} {steps}"
            for port, steps, _, key in sorted(lines)]


def check_traffic(row):
    """Raise when the product did not ask outside what its pinned source asks in this test, or when nobody saw it."""
    calls, children = row["traffic"], row["children"]
    require(calls is not None and children is not None, "traffic not observed")
    require(children["spawned"] == children["watched"], f"traffic of a process not observed: {children}")
    require(all(f"{c['port']} {c['op']}" in OPS and c["key"] and type(c["key"]) is str and c["thread"] in ("test", "other")
                and c["phase"] in ("setup", "call", "teardown") and c["process"] in range(children["watched"] + 1) for c in calls), "traffic")
    said, last = {}, {}
    for c in calls:
        key, worker = (c["port"], c["key"]), (c["port"], c["key"], c["process"], c["thread"])
        # An original whose result is unknown is looked up. It goes out again only once it is certain that it never arrived:
        # M08 needs the confirmation of its broker, M09 a refusal. Two tenants may use one key, and do so in one test.
        if c["op"] == "publish" and c["port"] == "M08":
            require("publish" not in last.get(key, {}), f"published twice: {key[1]}")
        if c["op"] == "republish":
            require(said.get(worker) == "confirmed_not_sent", f"published again without a confirmation: {key[1]}")
        if c["op"] == "send" and key in last and "test_shared_journal_distinguishes_two_tenant_dispatches" not in row["node"]:
            require(last[key]["answer"] == "rejected", f"sent again without a refusal: {key[1]}")
        said[worker] = c["answer"]
        last[key] = {**last.get(key, {}), c["op"]: True, "answer": c["answer"]}
    case = case_of(row["node"])
    if case:
        # The same calls as they reached the fake channel.
        seen = [(c["op"], c["key"], c["thread"]) for c in calls if c["port"] == "M09" and c["phase"] == "call"]
        require(seen == [(e["op"], e["key"], e["thread"]) for e in row["effects"]], "traffic differs from the effects")
    expected = expected_traffic().get(row["node"], SimpleNamespace(pg=row["pg"], spawns=False, either=[[]]))
    require((row["pg"], children["watched"] > 0) == (expected.pg, expected.spawns), "traffic of another test")
    require(stages(row) in expected.either, f"traffic {stages(row)}, expected {' or '.join(map(str, expected.either))}")


@functools.cache
def expected_traffic():
    """TRAFFIC by test."""
    found, names, file, done = {}, [], None, True
    for line in TRAFFIC.strip("\n").splitlines():
        text, depth = line.strip(), len(line) - len(line.lstrip())
        if depth == 0:
            file = text.removeprefix("test_gaps.py")
        elif depth == 2:
            name, pg, spawns = re.fullmatch(r"(.*?)( pg)?( \+)?", text).groups()
            require(f"{file}::{name}" not in found, "TRAFFIC names a test twice: " + name)
            names = ([] if done else names) + [SimpleNamespace(pg=bool(pg), spawns=bool(spawns), either=[[]])]
            found[f"{file}::{name}"] = names[-1]
        for one in names if depth == 4 and text != "nothing" else []:
            one.either.append([]) if text == "or" else one.either[-1].append(text)
        done = depth != 2
    return found


def expected_sums(name, red=()):
    """The least and the most that one group of green tests shows in the record: tests that ask, each question, processes.

    Without the red ones, which may have asked less or more."""
    group, _, pg = name.partition(":")
    tests = [t for node, t in expected_traffic().items() if node.startswith(MODULES[group] + "/") and (t.pg or not pg) and node not in red]

    def asked(lines):
        found = Counter()
        for port, _, steps in (line.split(" ", 2) for line in lines):
            for op, times in re.findall(r" (\w+)~?(?:#\d+)?=[^,*]*(?:\*(\d+))?", " " + steps):
                found[f"{port} {op}"] += int(times or 1)
        return found
    counts = [list(map(asked, t.either)) for t in tests]
    return [(sum(t.either != [[]] for t in tests),) * 2,
            *[tuple(sum(pick(c[op] for c in either) for either in counts) for pick in (min, max)) for op in OPS],
            (sum(t.spawns for t in tests), float("inf"))]


def step_problem(row):
    """What the record of one test lacks. The steps of the cases, and what the product asked outside in every test."""
    try:
        if case_of(row["node"]):
            check_steps(row)
        check_traffic(row)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


# How often a case runs that has parameters. Which ones is part of the names in FIXED.
VARIANTS = {"A-E02": 2, "g18": 4}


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
        status = "error" if problem else combined(counts, VARIANTS.get(case, 1))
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
        _, _, status, category, owner, reason = rule
        if known_stop(red) and request and request["status"] == status and not step_problem(red):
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


# How run_groups ends the log of a command that did not start or took too long.
UNENDED = r"(\[(?:Errno|WinError) \d+\] .*|timed out after [\d.]+ seconds)\s*\Z"


def check_tap(group, text, code):
    """Raise unless the log is one whole, flat TAP stream of exactly the pinned tests. A stopped group has its beginning."""
    rows = tap_rows(text)
    if code is None and not re.search(r"^1\.\.\d", text, re.M):
        require([r["number"] for r in rows] == list(range(1, len(rows) + 1)) and len({r["name"] for r in rows}) == len(rows) <= FIXED[group][0]
                and not re.search(r"^# (tests|pass|fail) \d", text, re.M), group + ": TAP rows of a stopped group")
        return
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
    require(code is None or (code == 0) == (red == 0), group + ": exit code disagrees with TAP")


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


def check_log(name, text, rows, ended):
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
    if not ended:
        return
    # What pytest itself says at its end: the sums, one line for each red phase with its message, and where that was.
    sums = re.findall(r"^=+ (\d+ .*) in [\d.]+s(?: \(.*\))? =+\s*$", text, re.M)
    require(len(sums) == 1, name + ": log has no end, or several")
    said = Counter()
    for count, word in re.findall(r"(\d+) (failed|passed|skipped|xfailed|xpassed|errors?)\b", sums[0]):
        said[{"xfailed": "SKIPPED", "xpassed": "SKIPPED"}.get(word, word.upper().removesuffix("S"))] += int(count)
    require(+said == Counter(word for (_, word), n in expected.items() for _ in range(n)), f"{name}: log ends with {sums[0]}")
    for title, word in [("FAILURES", "FAILED"), ("ERRORS", "ERROR")]:
        require(bool(re.search(rf"^=+ {title} =+\s*$", text, re.M)) == bool(said[word]), f"{name}: log and its {title}")
    _, found, summary = text.rpartition(" short test summary info ")
    require(found or not said["FAILED"] + said["ERROR"], name + ": log without its summary")
    summary = summary if found else ""
    listed = re.findall(r"^(FAILED|ERROR) (\S*::.*?)(?: - (.*))?$", summary, re.M)
    red = [(r, e, "FAILED" if e["phase"] == "call" else "ERROR") for r in rows for e in r["errors"]]
    require(Counter(line[:2] for line in listed) == Counter((word, r["node"]) for r, _, word in red), name + ": log lists other red tests")
    for r, e, word in red:
        first = (e["message"].splitlines() or [""])[0].strip()
        require(any(first in message for w, node, message in listed if (w, node) == (word, r["node"])), f"{name}: log has another message of {r['node']}")
        file = r["node"].partition("::")[0].rpartition("/")[2] or "test_gaps.py"
        require(e["line"] is None or f"{file}:{e['line']}: " in text, f"{name}: log has another stop of {r['node']}")


def validate_linux(directory, meta, report, jobs):
    """Raise when the originals cannot be trusted."""
    require(sys.version_info[:2] == (3, 12), "the lines of the pinned tests are those of Python 3.12")
    sources = {name: (directory / name).read_bytes() for name in SOURCES}
    require({k: hashlib.sha256(v).hexdigest() for k, v in sources.items()} == SOURCES, "probe changed")
    require(jobs["pg16"]["exit"] != 0 or log_body(directory, "pg16").startswith("postgres (PostgreSQL) 16."), "pg16: another version")
    for name, group in report["groups"].items():
        path = directory / (name + ".json")
        # pytest writes its rows, with the code it ends with, just before it ends with 0 or 1. Without a file the group was
        # stopped. A file is read in full, whatever the exit codes say.
        if not path.exists():
            require(jobs.get(name, {}).get("exit") not in (0, 1), name + ": results missing")
            continue
        require(type(group["exit"]) is int, name + ": results without an exit code")
        rows = read(path)["samples"]
        require(all(r.get("identity") == meta for r in rows), name + ": row of another round")
        require(group["exit"] == jobs[name]["exit"], name + ": exit code disagrees with the rows")
        require((group["exit"] == 0) == (len(rows) > 0 and not group["collection"]
                                         and all("failed" not in r["phases"].values() for r in rows)), name + ": exit code")
        ended = group["exit"] in (0, 1)
        for r in rows:
            check_phases(r, ended)
        check_log(name, (directory / (name + ".log")).read_text(encoding="utf8", errors="replace"), rows, ended)
        # Without a collection error every pinned case has its row, whatever became of it.
        if not group["collection"]:
            for key, nodes in [(name, [r["node"] for r in rows]), (name + ":pg", [r["node"] for r in rows if r["pg"]])]:
                require(key not in FIXED or (len(nodes), digest_of(nodes)) == FIXED[key], key + ": other cases")
        source = {"M09": "test_uc08.py", "gaps": "test_gaps.py", "restore": "test_g18.py"}.get(name)
        for r in rows:
            if source and case_of(r["node"]):
                check_run(r, sources[source])
            if outcome(r) != "passed" and ended:
                check_asked_before(r)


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
    """Return the rows of one lane. Raise when the originals are incomplete, altered or mixed.

    A group that did not end with 0 has its red row (job_items), so the rows alone say whether the lane passed.
    """
    stopped = sorted(p.name for p in directory.glob("collect-error*.json"))
    require(not stopped, "collector stopped: " + ", ".join(stopped))
    receipt = read(directory / "receipt.json")
    require("error" not in receipt, "collector stopped: " + str(receipt.get("error")))
    require(receipt["identity"] == receipt["before"] == receipt["after"] == meta, "checkout/run mismatch")
    require(read(directory / "preflight.json") == meta, "preflight")
    require({k: receipt.get(k) for k in CLAIMS} == CLAIMS, "receipt claims another source, acceptance or missing part")
    require(receipt["files"] == inventory(directory), "artifact digest")
    lane = meta["lane"]
    jobs = receipt["jobs"]
    check_groups(directory, lane, jobs)
    for group, job in jobs.items():
        log = (directory / (group + ".log")).read_text(encoding="utf8", errors="replace")
        header, _, body = log.partition("\n")
        require(json.loads(header) == dict(identity=meta, group=group, command=job["command"]), "log binding")
        # The collector writes at the end of the log why a group has no exit code. pg16 can lack one for another server too.
        require(job["exit"] is not None or group == "pg16" or re.search(UNENDED, body), group + ": stopped without a reason")
        if group in ["layout", "delivery", "dom"]:
            check_tap(group, body, job["exit"])
    require(receipt["report"] == build_report(directory, meta, jobs), "report mismatch")
    if lane == "linux":
        validate_linux(directory, meta, receipt["report"], jobs)
    else:
        # What the collector itself ended with, and what its pictures and records show when read again.
        ended = browser_red(log_body(directory, "browser"), jobs["browser"]["exit"])
        result = subprocess.run(["node", HERE / "delivery.mjs", "verify", directory, json.dumps(meta)],
                                capture_output=True, text=True, encoding="utf8")
        red = browser_red(result.stdout + result.stderr, result.returncode)
        require(ended == red, "browser evidence: rows disagree")
    return receipt["report"]["items"]


def exit_of(items):
    """0 only when every row passed."""
    return int(any(i["result"] != "passed" for i in items))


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
    receipt = dict(CLAIMS, identity=meta, jobs=jobs)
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
            readings.append((meta["lane"], verify(root(meta["lane"]), meta)))
        except Exception as exc:
            readings.append((meta["lane"], exc))
    return announce(readings)


def announce(readings):
    """0 only when every row passed. 1 for red rows, 2 for evidence that cannot be trusted."""
    code = 0
    print("| 平台 | 項目 | 結果 | 停止位置 | 訊息 | 最後請求 | 歸因 | 接回 | 依據 |\n" + "|---" * 9 + "|")
    for lane, items in readings:
        if isinstance(items, Exception):
            code = 2
            print(f"{lane}: UNTRUSTED {type(items).__name__}: {items}", file=sys.stderr)
            continue
        table(lane, items)
        code = max(code, exit_of(items))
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


def record(directory, meta):
    """The README block of one lane, taken from the sealed originals once verify has trusted them."""
    raw = (directory / "receipt.json").read_bytes()
    receipt = json.loads(raw)
    lane, jobs, report = meta["lane"], receipt["jobs"], receipt["report"]
    items = report["items"]
    groups = []
    for name in group_rows(lane):
        group, _, pg = name.partition(":")
        code_of = jobs.get(group, {}).get("exit")
        counts = report.get("groups", {}).get(group, {}).get("postgres") if pg else tally(directory, group, report)
        groups.append([name, "not_run" if code_of is None else code_of] +
                      ([counts.get(k, 0) for k in COUNTS] if counts else ["-"] * len(COUNTS)))
    tables = [list(zip(FIELDS, [meta["tool"], meta["product"], meta["run"], meta["attempt"],
                                hashlib.sha256(raw).hexdigest(), exit_of(items)])), groups,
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
    # A measurement takes these in turn, so where it stopped everything after it is open too.
    require(all("-" not in row[:n] or set(row[n:]) == {"-"} for row in rows for n in range(3, 7)) and all((row[2] == "-") == (row[3] == "-") for row in rows),
            lane + ": samples measured out of turn")
    if any("-" in row for row in rows):
        return {}
    facts = {}
    for name, kind, *sizes, asked, offered in rows:
        content, client, left = map(float, sizes)
        require(client <= content and left <= content - client + 1, f"{lane}: {name} scrolled further than its content")
        facts[name, kind == "補齊"] = dict(content=content, client=client, left=left, reason=asked == "有", query=offered == "有")
    return facts


def check_asked(rows, tallies, results):
    """The traffic of M08 and M09, of which every test was watched. Green tests ask what TRAFFIC says, neither more nor less."""
    red = {i.partition(":")[2].removeprefix("pg:") for i, r in results.items() if r != "passed"}
    red |= {node for node in expected_traffic() if "UX5-UC-08-" + (case_of(node) or "").partition("[")[0] in {i for i, r in results.items() if r != "passed"}}
    require([row[0] for row in rows] == [g for name in MODULES for g in (name, name + ":pg")], "linux: traffic groups")
    require(all(re.fullmatch(r"\d+", c) for row in rows for c in row[1:]), "linux: traffic has no counts")
    found = {name: list(map(int, cells)) for name, *cells in rows}
    for name, (unobserved, silent, *asked) in found.items():
        total = tallies[name]["total"]
        require(unobserved == 0 and silent + asked[0] == total, f"linux: {name} has tests that nobody watched")
        require(all(one >= part for one, part in zip(found[name.partition(":")[0]], found[name])), f"linux: traffic of {name} exceeds its module")
        # What the green tests ask is known, also when others are red.
        green = tallies[name]["passed"] == total
        require(all(least <= n and (n <= most or not green) for n, (least, most) in zip(asked, expected_sums(name, red))),
                f"linux: {name} asked something else")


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
            # A browser that never started ends with 2, so what did not run here lacks its entry, and says so.
            require((category, owner) == (MISSING, NO_ENTRY[name.partition(":")[2]]), f"{lane}: {name} is not borne by its facts")
            continue
        elif facts and (owns("delivery", name) or owns("layout", name)):
            found = cause(name, at, facts)
        require((category, owner) in [(UNKNOWN, "-"), tuple(found or ())[:2]], f"{lane}: {name} is not borne by its facts")


def check_names(items):
    """Beside the listed cases Linux names only red rows, each of a test that its group can have."""
    for name, result, *_ in items:
        if any(name in ids for ids in OWNED.values()):
            continue
        group, _, test = name.partition(":")
        node = test.removeprefix("pg:")
        known = expected_traffic().get(node)
        require(result != "passed" and (group == "dom" and test != "collect" or group in MODULES and not case_of(node)
                and re.fullmatch(re.escape(MODULES[group]) + r"/test_\w+\.py::test_\w+(\[.*\])?", node)
                and (known is None or known.pg == (node != test))), f"linux: item rows: {name}")


def check_ran(where, name, n, items):
    """How many tests of a pytest group were called. A failure, and an error in the call or after it, says that its test was."""
    group, _, pg = name.partition(":")
    joined = () if pg else [i for i in ("UX5-UC-08-A-E02", "G18") if owns(name, i)]
    mine = [i for i in items if owns(name, i[0]) and i[1] != "passed"]
    single = [i for i in mine if i[0] not in joined]
    called = sum(i[1] == "failed" or i[1] == "error" and not i[2].endswith(" setup)") for i in single)
    # Of a skipped test the record does not say when it was skipped, and of A-E02 and G18 it shows one run only.
    least = n["passed"] + n["failed"] + called - sum(i[1] == "failed" for i in single)
    most = least + sum(i[1] == "skipped" for i in single)
    rest = {r: n[r] - sum(i[1] == r for i in single) for r in ("failed", "error", "skipped")}
    shown = [i for i in mine if i[0] in joined]
    if rest["error"] and sum(rest.values()) == 1:
        least, most = (k + (not shown[0][2].endswith(" setup)")) for k in (least, most))
    else:
        most += rest["error"] + rest["skipped"]
    require(least <= n["ran"] <= most, where + " ran another number")


def check_tally(where, name, n, results):
    """Every result that a group counts must be that of one of its rows, and the other way round."""
    # A PG case names itself, so the counts of a module and of its PG cases have rows of their own.
    group, _, pg = name.partition(":")
    joined = {} if pg else {i: VARIANTS[c] for c, i in [("A-E02", "UX5-UC-08-A-E02"), ("g18", "G18")] if owns(name, i)}
    rows = Counter(r for i, r in results.items() if owns(name, i) and i not in joined)
    rest = {r: n[r] - rows[r] for r in RESULTS if r != "passed"}
    size = sum(joined.values())
    # What the single rows leave over are the runs of A-E02 or G18, and those must give the one result of that row.
    require(min(rest.values()) >= 0 and sum(rest.values()) <= size, where + " counts disagree with its rows")
    for i in joined:
        require(combined(dict(rest, passed=size - sum(rest.values()), total=size), size) == results[i],
                f"{where} counts do not give the result of {i}")


# Where a row can have stopped, by its group and result. "-" is a row that ran no assertion.
PYTEST_AT = r"\S+:\d+ \(test line (?:(?:\d+|None), (?:setup|teardown)|\d+, call)\)"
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
    tool, product, run, attempt, receipt, code = (row[1] for row in fields)
    identity(tool, run, attempt, lane)
    require(product == PIN, lane + ": product SHA")
    require(re.fullmatch("[a-f0-9]{64}", receipt), lane + ": receipt SHA-256")
    require(code in ("0", "1"), lane + ": evidence is not trusted")

    results = {row[0]: row[1] for row in items}
    require(len(results) == len(items) and set(results.values()) <= set(RESULTS)
            and all(any(owns(g, i) for g in GROUPS[lane]) for i in results), lane + ": item rows")
    if lane == "linux":
        require({i for ids in OWNED.values() for i in ids} <= set(results), "linux: missing items")
        check_names(items)
    else:
        require([i for i in results if owns("browser", i)] == ["browser:" + name for name in BROWSER], lane + ": other states")
        require(all(results["browser:" + name] != "passed" for name in NO_ENTRY), lane + ": passed without an entry")
        # delivery.mjs checkRow: once the browser runs, only a state without its entry ends as not_run, and none is skipped.
        require(all(r in ("passed", "failed", "error") or r == "not_run" and i.partition(":")[2] in NO_ENTRY
                    for i, r in results.items() if owns("browser", i)), lane + ": a state that did not run")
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
        # Whatever ends with 0 or 1 has reached every pinned test.
        require(name == "browser" or not n["not_run"], f"{lane}: {name} has tests that never came up")
        if name.partition(":")[0] in COUNTED:
            check_ran(f"{lane}: {name}", name, n, items)
    if lane == "linux":
        check_asked(tables[3][1:], tallies, results)
    check_causes(lane, items, {} if lane == "linux" else check_measures(lane, tables[3][1:]))
    require((code == "0") == (set(results.values()) == {"passed"}), lane + ": exit code disagrees with the rows")
    return dict(tool=tool, run=run, attempt=attempt, receipt=receipt, exit=code,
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
            blocks = []
            for meta in metas:
                verify(Path(root) / meta["lane"], meta)
                blocks.append(record(Path(root) / meta["lane"], meta))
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
        code = announce([(meta["lane"], verify(directory, meta))])
        block = record(directory, meta)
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
