"""Hosted collector and offline reader. Also loaded as a read-only pytest observer."""
import ast
import contextlib
import hashlib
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
import traceback
from collections import Counter
from urllib.parse import parse_qsl

HERE = Path(__file__).resolve().parent
PIN = "b922c77ee17be4fad2eca39dbaf1cd60c9a6e480"
M08 = "tests/modules/publication"
M09 = "tests/modules/legendflow_delivery"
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
NO_ENTRY = ["S08.1-權益不符-檢查時點", "S08.2-修訂待簽", "S08.2-舊連結權益不足"]
GROUPS = {"linux": ["pg16", "M08", "M09", "gaps", "restore", "dom"],
          "chrome": ["delivery", "browser"], "msedge": ["delivery", "layout", "browser"]}
# Matrix rows that belong to a group without carrying its name.
OWNED = {"gaps": [g.upper() for g in GAPS], "restore": ["G18"], "M09": ["UX5-UC-08-" + c for c in CASES]}

# The record a follow-up commit pastes into README. Only a complete, self-consistent
# record of all three lanes lets that commit skip a second collection.
README = "tools/ux5-delivery-windows/README.md"
RESULTS = ["passed", "failed", "error", "skipped", "not_run"]
COUNTS = ["total", "ran"] + RESULTS
FIELDS = ["工具 SHA（A）", "產品 SHA", "run", "attempt", "收據 SHA-256", "collect 退出碼", "其他問題"]
HEADS = [["欄位", "值"], ["組別", "退出碼", "總數", "實跑", "通過", "失敗", "錯誤", "略過", "未執行"],
         ["項目", "結果", "停止位置", "歸因", "接回"],
         ["版面樣本", "欄位", "內容寬 px", "可視寬 px", "右移後 px", "理由欄", "可查詢"]]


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
        # effects stays None for a case nobody watched. [] is an observed zero.
        samples[item.nodeid] = dict(identity=meta, phases={}, errors=[], requests=None, effects=None, lines=[],
                                    pg="pg" in item.fixturenames or "cluster" in item.fixturenames)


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
        if "key_c" in names:
            facts = row.setdefault("facts", dict(delivered=names["key_a"], unknown=names["key_b"], failed=names["key_c"]))
            if "failed_job" in names and "job" not in facts:
                original, job = names["unknown_row"], names["failed_job"]
                facts.update(original=original["id"], version=original["version"], job=job.id, job_version=job.version)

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


# What the pinned tests exchange and send, in order: line of the test, who, request,
# status, result, and per line the sends and lookups that reached the channel. Each
# record has its own number, in the order they first appear. "-" is a signed webhook.
STEPS = {
    "A-N01": """
        309 member-b POST /member-portfolio-workspaces/:15/authorization 200
        309 member-a POST /member-portfolio-workspaces/:15/decisions/:16/adoption-reports 404 MEMBER_WORKSPACE_NOT_FOUND
        322 send*1
        325 analyst GET /publications 200 [published]
        332 member-a GET /deliveries 403 forbidden
        334 service-agent GET /deliveries 200 [accepted]
        345 - POST /webhooks/message-receipts 202 accepted
        346 - POST /webhooks/message-receipts 202 duplicate
        349 - POST /webhooks/message-receipts 202 accepted
        352 service-agent GET /deliveries 200 [delivered]
        360 member-b GET /member/reports/:21/access 403 report_access_not_entitled
        365 member-a GET /member/reports/:21/access 200
        366 member-b GET /member/reports/:21/access 200
        369 member-b GET /member/feed 200 []
        370 delivery-operator GET /deliveries 200 [delivered]
    """,
    "A-E01": """
        384 delivery-operator GET /deliveries 200 [queued queued]
        393 contract-operator POST /contracts/:4/termination 200 terminated
        395 send*1
        399 delivery-operator GET /deliveries 200 [accepted suppressed]
        407 member-a GET /member/feed 200 []
        408 member-a GET /member/reports/:12/access 403 report_access_not_entitled
        409 member-b GET /member/feed 200 [published]
        412 member-b GET /member/reports/:12/access 200
    """,
    "A-E02[consent_withdrawn]": """
        426 member-b POST /member-portfolio-workspaces/:15/authorization 200
        426 member-a POST /member-portfolio-workspaces/:15/decisions/:16/adoption-reports 404 MEMBER_WORKSPACE_NOT_FOUND
        440 send*1
        447 member-b GET /member/reports/:22/access 200
        465 analyst GET /publications 200 [published published]
        475 member-b POST /member-portfolio-workspaces/:15/authorization 200
        487 delivery-operator GET /deliveries 200 [accepted suppressed]
        496 member-b GET /member/feed 200 []
        497 member-b GET /member/reports/:30/access 403 report_access_not_entitled
        500 member-b GET /member/reports/:22/access 200
    """,
    "A-E02[profile_changed]": """
        426 member-b POST /member-portfolio-workspaces/:15/authorization 200
        426 member-a POST /member-portfolio-workspaces/:15/decisions/:16/adoption-reports 404 MEMBER_WORKSPACE_NOT_FOUND
        440 send*1
        447 member-b GET /member/reports/:22/access 200
        465 analyst GET /publications 200 [published published]
        479 cms-operator PATCH /customers/:12 200 active
        487 delivery-operator GET /deliveries 200 [accepted suppressed]
        496 member-b GET /member/feed 200 []
        497 member-b GET /member/reports/:30/access 403 report_access_not_entitled
        500 member-b GET /member/reports/:22/access 200
    """,
    "B-N01": """
        541 lookup*5 send*7
        552 delivery-operator GET /deliveries 200 [accepted failed unknown]
        553 - POST /webhooks/message-receipts 202 accepted
        554 delivery-operator GET /deliveries 200 [delivered failed unknown]
        570 delivery-supervisor GET /deliveries 403 forbidden
        571 delivery-supervisor POST /deliveries/:21/reconciliation 403 forbidden
        583 delivery-operator POST /dead-letters/:22/redrive 403 forbidden
        590 lookup*1
        590 delivery-operator POST /deliveries/:21/reconciliation 202 unknown
        603 lookup*1
        603 delivery-operator POST /deliveries/:21/reconciliation 202 accepted
        624 delivery-supervisor POST /dead-letters/:22/redrive 202 accepted
        627 delivery-supervisor POST /dead-letters/:22/redrive 202 accepted
        634 send*1
        642 delivery-operator GET /deliveries 200 [accepted accepted delivered]
    """,
    "B-E01": """
        679 send*5
        686 delivery-supervisor POST /dead-letters/:13/redrive 409 content_expired_cannot_redrive
        709 send*1
        710 delivery-operator GET /deliveries 200 [accepted failed]
    """,
    "B-E02": """
        727 send*1
        728 delivery-operator GET /deliveries 200 [accepted]
        729 - POST /webhooks/message-receipts 202 accepted
        731 delivery-operator GET /deliveries?state=failed 200 []
        732 delivery-operator GET /deliveries?state=delivered 200 [delivered]
        738 delivery-supervisor POST /dead-letters/:13/redrive 409 job_not_dead_letter
    """,
    "C-N01": """
        780 send*1
        781 delivery-operator GET /deliveries 200 [accepted queued]
        782 - POST /webhooks/message-receipts 202 accepted
        785 analyst GET /publications/:17 200 published
        792 analyst POST /publications/:17/withdrawal 403 forbidden
        804 send*1
        804 compliance-supervisor POST /publications/:17/withdrawal 200 withdrawn
        805 compliance-supervisor POST /publications/:17/withdrawal 200 withdrawn
        815 delivery-operator GET /deliveries 200 [accepted delivered suppressed]
        822 member-a GET /member/reports/:12/access 403 report_access_not_entitled
        823 member-b GET /member/reports/:12/access 403 report_access_not_entitled
        824 member-a GET /member/feed 200 []
        827 send*2
        828 send*2
        830 analyst GET /publications/:30 200 published
        836 analyst POST /publications/:30/correction-links 403 forbidden
        841 analyst-reviewer POST /publications/:30/correction-links 200 corrected
        848 delivery-operator GET /deliveries 200 [accepted accepted accepted accepted accepted delivered suppressed]
        854 member-a GET /member/feed 200 [corrected published]
        858 member-a GET /member/reports/:20/access 403 report_access_not_entitled
        859 member-a GET /member/reports/:26/access 200
    """,
    "C-E01": """
        867 send*1
        869 analyst GET /publications/:13 200 published
        893 analyst GET /publications 200 [published]
        895 analyst-reviewer POST /publications/:13/correction-links 422 replacement_not_found
        909 analyst GET /publications/:13 200 published
        911 send*1
        913 analyst-reviewer POST /publications/:13/correction-links 200 corrected
        924 analyst GET /publications/:13 200 corrected
    """,
    "C-E02": """
        935 send*1
        936 member-a GET /member/reports/:8/access 200
        938 analyst GET /publications/:13 200 published
        941 compliance-supervisor POST /publications/:13/withdrawal 200 withdrawn
        955 member-a GET /member/reports/:8/access 403 report_access_not_entitled
        958 member-a GET /member/reports/:8/access 403 report_access_not_entitled
        959 compliance-supervisor POST /publications/:13/withdrawal 409 publication_terminal
        973 send*1
        976 analyst-reviewer POST /publications/:13/correction-links 409 publication_not_correctable
        989 member-a GET /member/reports/:16/access 200
        990 analyst GET /publications/:13 200 withdrawn
        994 analyst GET /publications?state=withdrawn 200 [withdrawn]
        998 member-a GET /member/reports/:8/access 403 report_access_not_entitled
    """,
    "C-E03": """
        1007 send*2
        1008 contract-operator POST /contracts/:4/termination 200 terminated
        1011 send*1
        1013 analyst GET /publications/:23 200 published
        1014 analyst-reviewer POST /publications/:23/correction-links 200 corrected
        1027 contract-operator GET /customers/:1/entitlements 200 [revoked]
        1032 analyst GET /publications/:24 200 published
        1035 delivery-operator GET /deliveries 200 [accepted accepted accepted]
        1039 member-a GET /member/feed 200 []
        1042 analyst GET /publications/:23 200 corrected
        1045 service-agent GET /deliveries 200 [accepted accepted accepted]
    """,
    "D-N01": """
        1062 send*2
        1063 send*2
        1073 member-b GET /member/reports/:12/access 403 report_access_not_entitled
        1074 member-a GET /member/reports/:12/access 200
        1075 member-b GET /member/reports/:12/access 200
    """,
    "D-E01": """
        1089 send*1
        1090 delivery-operator GET /deliveries 200 [accepted]
        1091 - POST /webhooks/message-receipts 202 accepted
        1092 member-a GET /member/reports/:8/access 200
        1094 contract-operator POST /contracts/:4/termination 200 terminated
        1097 member-a GET /member/reports/:8/access 403 report_access_not_entitled
        1098 member-a GET /member/feed 200 []
        1100 service-agent GET /deliveries 200 [delivered]
        1106 service-agent GET /publications/:13 200 published
        1109 analyst GET /report-versions/:8 200 signed
    """,
    "D-E02": """
        1116 member-b POST /member-portfolio-workspaces/:9/authorization 200
        1116 member-a POST /member-portfolio-workspaces/:9/decisions/:10/adoption-reports 404 MEMBER_WORKSPACE_NOT_FOUND
        1119 member-a GET /member-portfolio-workspaces/:9 404 MEMBER_WORKSPACE_NOT_FOUND
        1131 send*1
        1135 member-a GET /member/reports/:15/access 403 report_access_not_entitled
        1143 member-a GET /member/reports/:15/access 403 report_access_not_entitled
        1144 member-a GET /member/feed 200 []
        1147 analyst-2 GET /report-versions/:15 404 resource_not_found
        1150 member-b GET /member/reports/:15/access 200
        1154 member-b GET /member/feed 200 [published]
        1158 service-agent GET /publications 200 [published]
        1159 service-agent GET /deliveries 200 [accepted]
    """,
    "g1": """
        33 member-b POST /member-portfolio-workspaces/:15/authorization 200
        33 member-a POST /member-portfolio-workspaces/:15/decisions/:16/adoption-reports 404 MEMBER_WORKSPACE_NOT_FOUND
        40 send*1
        42 member-b GET /member/reports/:21/access 403 report_access_not_entitled
    """,
    "g2": """
        49 send*1
        50 sales GET /deliveries?customer_id=:1 403 forbidden
    """,
    "g3": """
        60 send*1
        61 delivery-supervisor GET /deliveries 403 forbidden
    """,
    "g4a": """
        71 contract-operator GET /customers/:1/entitlements 200 [active]
        72 contract-supervisor POST /entitlements/:13/suspension 200 suspended
        76 delivery-operator GET /deliveries 200 [suppressed]
    """,
    "g4b": """
        95 send*5
    """,
    "g4c": """
        121 send*5
        126 delivery-supervisor POST /dead-letters/:13/redrive 409 report_not_readable
    """,
    "g5": """
        141 send*1
        142 delivery-operator GET /deliveries 200 [accepted]
        143 - POST /webhooks/message-receipts 202 accepted
        144 analyst GET /publications/:13 200 published
        145 send*1
        145 compliance-supervisor POST /publications/:13/withdrawal 200 withdrawn
        150 delivery-operator GET /deliveries 200 [accepted delivered]
    """,
    "g6": """
        157 send*1
        158 send*1
        159 delivery-operator GET /deliveries?publication_id=:19 200 [accepted]
    """,
    "g7": """
        166 send*1
        167 delivery-operator GET /deliveries 200 [accepted]
        168 - POST /webhooks/message-receipts 202 accepted
        169 contract-operator POST /contracts/:4/termination 200 terminated
        171 analyst GET /publications/:13 200 published
        172 send*1
        172 compliance-supervisor POST /publications/:13/withdrawal 200 withdrawn
        177 delivery-operator GET /deliveries 200 [accepted delivered]
        178 member-a GET /member/feed 200 []
    """,
    "g8": """
        186 send*2
        190 member-a GET /member/reports/:12/access 403 report_access_not_entitled
        191 contract-operator GET /customers/:5/entitlements 200 [active]
        192 contract-supervisor POST /entitlements/:17/suspension 200 suspended
        195 member-b GET /member/reports/:12/access 403 report_access_not_entitled
        196 analyst GET /publications/:18 200 published
        197 compliance-supervisor POST /publications/:18/withdrawal 200 withdrawn
        201 member-a GET /member/reports/:12/access 403 report_access_not_entitled
    """,
    "g9": """
        208 send*1
        209 contract-operator POST /contracts/:4/termination 200 terminated
        211 member-a GET /member/reports/:8/access 403 report_access_not_entitled
    """,
}
WATCHED = re.compile(r"/(deliveries|publications|dead-letters|member/(feed|reports)|webhooks/message-receipts)\b"
                     r"|/(termination|suspension|entitlements|authorization)$")


def trail(row):
    """The recorded exchanges of one test in the form of STEPS."""
    names, lines, effects = {}, [], Counter()

    def short(text):
        return re.sub(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}",
                      lambda m: ":" + str(names.setdefault(m[0], len(names) + 1)), text)

    def flush():
        if effects:
            at = next(iter(effects))[0]
            lines.append(f"{at} " + " ".join(f"{op}*{n}" for (_, op), n in sorted(effects.items())))
            effects.clear()
    for e in sorted(row["requests"] + row["effects"], key=lambda e: e["seq"]):
        if "op" in e:
            if any(at != e["line"] for at, _ in effects):
                flush()
            effects[e["line"], e["op"]] += 1
            continue
        path, body = short(e["path"].removeprefix("/api/v1")), e["response"]
        query = "&".join(f"{k}={short(v)}" for k, v in sorted(e["query"].items()))
        # Seeding polls its own reports and tries the acceptance until the gates open.
        if not (WATCHED.search(path) or e["method"] == "PATCH" or body.get("state") == "signed"
                or e["status"] >= 400 and not path.endswith("/company-acceptance")):
            continue
        result = [str(body.get("code") or body.get("state") or body.get("status") or "")]
        if "items" in body:
            result.append("[" + " ".join(sorted(str(i.get("state")) for i in body["items"])) + "]")
            # A filter only counts when every returned row obeys it.
            result += [f"other {k}" for k in ("publication_id", "customer_id", "state") if k in e["query"]
                       and any(i.get(k) != e["query"][k] for i in body["items"])]
        flush()
        lines.append(" ".join(filter(None, [f"{e['line']} {e['actor'] or '-'} {e['method']} {path}"
                                            + (f"?{query}" if query else ""), str(e["status"]), *result])))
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


def check_recovery(row):
    """B-N01 beyond the trail: the original keys, versions, records and the replay."""
    facts, requests, effects = row["facts"], row["requests"], row["effects"]
    keys = {}
    for e in effects:
        keys.setdefault(e["key"], []).append(e["op"])
    require(keys == {facts["delivered"]: ["send"], facts["unknown"]: ["send"] + ["lookup"] * 7,
                     facts["failed"]: ["send"] * 6}, "unsafe resend")
    lists = [r for r in requests if r["method"] == "GET" and r["path"] == "/api/v1/deliveries"]
    before, supervisor, after = lists[-3:]
    require((supervisor["actor"], supervisor["status"]) == ("delivery-supervisor", 403), "supervisor list not refused")
    require(before["status"] == after["status"] == 200, "original list")
    old, new = ({i["id"]: i for i in r["response"]["items"]} for r in (before, after))
    require(len(old) == 3 and set(old) == set(new), "changed originals")
    require(all(new[i]["version"] >= old[i]["version"] for i in old), "version went back")
    require((old[facts["original"]]["state"], old[facts["original"]]["version"]) == ("unknown", facts["version"]),
            "wrong original")

    refused, first, second = lookups = [r for r in requests if r["path"].endswith("/reconciliation")]
    denied, sent, replay = redrives = [r for r in requests if r["path"].endswith("/redrive")]
    require([r["status"] for r in lookups + redrives] == [403, 202, 202] * 2, "recovery responses")
    require(all(r["path"] == f"/api/v1/deliveries/{facts['original']}/reconciliation" for r in lookups)
            and all(r["path"] == f"/api/v1/dead-letters/{facts['job']}/redrive" for r in redrives), "wrong original")
    require(refused["version"] == first["version"] == f'"{facts["version"]}"'
            and second["version"] == f'"{first["response"]["version"]}"', "lookup version")
    versions = [facts["version"], first["response"]["version"], second["response"]["version"],
                new[facts["original"]]["version"]]
    require(versions[0] < versions[1] < versions[2] <= versions[3], "version did not advance")
    require(all(r["response"]["id"] == facts["original"] for r in (first, second)), "wrong original")
    require(all(r["version"] == f'"{facts["job_version"]}"' for r in redrives), "redrive version")
    require(sent["key"] == replay["key"] and all(r["key"] for r in requests if r in lookups + redrives)
            and len({r["key"] for r in lookups + redrives}) == 5, "command keys")
    require([r["replay"] for r in redrives] == [None, "false", "true"]
            and sent["response"] == replay["response"], "replay")


def check_steps(row):
    """Raise when the record of a watched test does not show what its pinned source does."""
    case = case_of(row["node"])
    require(row["effects"] is not None and row["requests"] is not None, "not observed")
    require(all(e["key"] for e in row["effects"]), "missing original key")
    if case.startswith("g18"):
        keys = {}
        for e in row["effects"]:
            keys.setdefault(e["key"], []).append(e["op"])
        require(list(keys.values()) == [["send"] + ["lookup"] * (1 if case == "g18[original]" else 2)], "restore order")
        return
    require(row["requests"], "no requests")
    actual, expected = trail(row), [line.strip() for line in STEPS[case].strip().splitlines()]
    for a, e in itertools.zip_longest(actual, expected):
        require(a == e, f"step {e or 'none'}, recorded {a or 'none'}")
    if case == "B-N01":
        check_recovery(row)


def step_problem(row):
    try:
        check_steps(row)
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


def matrix(samples):
    rows = []
    for case in CASES + GAPS + ["g18"]:
        subset = [s for s in samples if (case_of(s["node"]) or "").partition("[")[0] == case]
        expected = {"A-E02": 2, "g18": 4}.get(case, 1)
        counts = assess(subset)
        # A green test whose record lacks its steps is no evidence of the case.
        problem = next(filter(None, (step_problem(s) for s in subset if outcome(s) == "passed")), None)
        status = ("error" if counts["error"] or problem else "failed" if counts["failed"]
                  else "not_run" if counts["total"] != expected else "skipped" if counts["skipped"] else "passed" if counts["passed"] == expected
                  and counts["ran"] == expected else "not_run")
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
    error = (red.get("errors") or [dict(phase="", type="", line=None, raised="", message="")])[0]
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


def digest_of(names):
    return hashlib.sha256("\n".join(sorted(names)).encode()).hexdigest()


def check_tap(group, text, code):
    """Raise unless the log is one whole, flat TAP stream of exactly the pinned tests."""
    rows = re.findall(r"^(not )?ok (\d+) - (.*?)(?: # (SKIP|TODO)\b.*?)?\s*$", text, re.M | re.I)
    require(re.findall(r"^1\.\.(\d+)\s*$", text, re.M) == [str(len(rows))], group + ": TAP plan")
    require([int(r[1]) for r in rows] == list(range(1, len(rows) + 1)), group + ": TAP rows")
    require((len(rows), digest_of(r[2] for r in rows)) == FIXED[group], group + ": other tests")
    counts = {}
    for field in ("tests", "pass", "fail", "cancelled", "skipped", "todo"):
        values = re.findall(rf"^# {field} (\d+)\s*$", text, re.M)
        require(len(values) == 1, f"{group}: missing/duplicate TAP {field}")
        counts[field] = int(values[0])
    aside = sum(bool(r[3]) for r in rows)
    red = sum(bool(r[0]) and not r[3] for r in rows)
    require((counts["tests"], counts["skipped"] + counts["todo"], counts["fail"] + counts["cancelled"], counts["pass"])
            == (len(rows), aside, red, len(rows) - aside - red), group + ": TAP counts")
    require((code == 0) == (red == 0), group + ": exit code disagrees with TAP")


def attribute(entry, samples):
    """Failures of the unchanged UI tests, judged by the measurements of the same round."""
    facts = {(s["name"], s["complete"]): s for s in samples if not s["errors"] and "query" in s}
    if len(samples) != 2 * len(SAMPLES) or len(facts) != len(samples) or entry["result"] in ("passed", "skipped"):
        return entry

    def lacks(names):
        """The original sample offers no command, the same sample with every field does."""
        return all((facts[n, c]["reason"], facts[n, c]["query"]) == (c, c) for n in names for c in (False, True))
    sparse = dict(category=MISSING, owner="UX5-DELIVERY 更新既有測試樣本")
    fields = "樣本缺 {}，api.ts recoveryAction 依約唯讀，不出現 #m09-reason。同輪補齊欄位後可操作"
    if (entry["at"] == "delivery.mjs:64" and entry["message"].startswith("AssertionError")
            and lacks(["delivery.mjs"])):
        return dict(entry, **sparse, reason=fields.format("actor_type、actor_id、tenant_id、content_sha256"))
    name = next((n for n in SAMPLES[:3] if f" {n} keeps labels readable" in entry["id"]), None)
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
            and lacks([name])):
        return dict(entry, **sparse, reason=fields.format("actor_type、tenant_id、content_sha256"))
    return entry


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
        # counts null: nobody watched. 0: watched, and nothing reached the channel.
        dict(case=case_of(r["node"]), node=r["node"], counts=r["effects"] if r["effects"] is None else
             {op: sum(e["op"] == op for e in r["effects"]) for op in ("send", "lookup")},
             by_key={key: dict(Counter(e["op"] for e in r["effects"] if e["key"] == key))
                     for key in sorted({e["key"] for e in r["effects"] or []})})
        for r in rows if case_of(r["node"])])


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
    for case, variants in {"UX5-UC-08-A-E02": {"consent_withdrawn", "profile_changed"},
                           "G18": {"original", "unknown", "wrong_key", "wrong_reference"}}.items():
        row = next(r for r in report["matrix"] if r["id"] == case)
        check({n.rsplit("[", 1)[-1].rstrip("]") for n in row["nodes"]} == variants, case + ": variants")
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
        body = (directory / "browser.log").read_text(encoding="utf8", errors="replace").partition("\n")[2]
        ended = browser_red(body, jobs["browser"]["exit"])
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


def tally(directory, group, report):
    """Counts of one group, or None when it left nothing to count."""
    items = [i for i in report.get("items", []) if owns(group, i["id"])]
    if group in report.get("groups", {}):
        data = report["groups"][group]
        return None if data["exit"] is None else data["counts"]
    states = Counter(i["result"] for i in items)
    if group == "browser":
        return dict(states, total=len(items), ran=len(items) - states["not_run"]) if items else None
    log = directory / (group + ".log")
    text = log.read_text(encoding="utf8", errors="replace") if log.exists() else ""
    found = {f: re.findall(rf"^# {f} (\d+)\s*$", text, re.M) for f in
             ("tests", "pass", "fail", "cancelled", "skipped", "todo")}
    if any(len(v) != 1 for v in found.values()):
        return None
    n = {f: int(v[0]) for f, v in found.items()}
    red, skipped = n["fail"] + n["cancelled"], n["skipped"] + n["todo"]
    error = min(states["error"], red)
    return dict(total=n["tests"], ran=n["tests"] - skipped, passed=n["pass"], failed=red - error,
                error=error, skipped=skipped)


def group_rows(lane):
    return [r for g in GROUPS[lane] for r in ([g, g + ":pg"] if g in ("M08", "M09") else [g])]


def record_digest(lane, tables):
    return hashlib.sha256(json.dumps([lane, tables], ensure_ascii=False).encode()).hexdigest()


def record(directory, meta):
    """The README block of one lane, taken from the sealed originals."""
    raw = (directory / "receipt.json").read_bytes()
    receipt = json.loads(raw)
    lane, jobs, report = meta["lane"], receipt["jobs"], receipt.get("report", {})
    items = report.get("items", [])
    try:
        problems = verify(directory, meta)[1]
        code = int(bool(problems))
    except Exception as exc:
        code, problems = 2, [f"UNTRUSTED {type(exc).__name__}: {exc}"]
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
    if lane != "linux":
        path = directory / "browser.json"
        yes = {True: "有", False: "無"}
        tables.append([[s["name"], "補齊" if s["complete"] else "原樣", s.get("content"), s.get("client"), s.get("left"),
                        yes.get(s.get("reason")), yes.get(s.get("query"))]
                       for s in (read(path)["samples"] if path.exists() else [])])

    def cell(value):
        text = "" if value is None else str(value)
        return " ".join(text.replace("|", "／").replace("`", "'").split()) or "-"
    tables = [[head] + [list(map(cell, row)) for row in rows] for head, rows in zip(HEADS, tables)]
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


def check_measures(lane, rows, items):
    """The table of samples, and whether it bears the attributions that rest on it."""
    require([row[:2] for row in rows] == [[name, kind] for kind in ("原樣", "補齊") for name in SAMPLES], lane + ": samples")
    require(all(re.fullmatch(r"\d+(\.\d+)?|-", c) for row in rows for c in row[2:5])
            and all(c in ("有", "無", "-") for row in rows for c in row[5:]), lane + ": sample values")
    offered = {(name, kind): cells for name, kind, *_, cells in ([*row[:2], row[5:]] for row in rows)}
    for name, _, at, category, _ in items:
        if category != MISSING or not owns("delivery", name) and not owns("layout", name):
            continue
        used = ["delivery.mjs"] if owns("delivery", name) else [n for n in SAMPLES if f" {n} keeps" in name]
        require(used and (at.endswith(":124") or all(offered[n, "原樣"] == ["無", "無"] and offered[n, "補齊"] == ["有", "有"]
                                                      for n in used)), f"{lane}: {name} is not borne by its sample")


def read_record(lane, digest, body):
    """Reject a record that is incomplete, edited, or at odds with itself."""
    tables = read_tables(lane, body)
    require(record_digest(lane, tables) == digest, lane + ": record digest")
    require([t[0] for t in tables] == HEADS[:3 if lane == "linux" else 4]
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
        check_measures(lane, tables[3][1:], items)
    require([row[0] for row in groups] == group_rows(lane), lane + ": group rows")
    tallies = {}
    for name, exit_code, *cells in groups:
        where = f"{lane}: {name}"
        # A group that never ran has to be collected again, not carried over.
        require(re.fullmatch(r"-?\d+", exit_code), where + " exit code")
        red = [r for i, r in results.items() if owns(name, i) and r != "passed"]
        if name == "pg16":
            require(exit_code == "0" and cells == ["-"] * len(COUNTS), where + " counts")
            continue
        require(all(re.fullmatch(r"\d+", c) for c in cells), where + " has no counts")
        n = tallies[name] = dict(zip(COUNTS, map(int, cells)))
        require(n["total"] == (len(BROWSER) if name == "browser" else FIXED[name][0]), where + " has other cases")
        require(n["total"] == sum(n[r] for r in RESULTS) and n["passed"] <= n["ran"] <= n["total"] - n["not_run"], where + " counts")
        parent = tallies[name.partition(":")[0]]
        # The PG cases are part of their module. So are the rest, which cannot be fewer than none.
        require(all(0 <= parent[k] - n[k] <= parent["total"] - n["total"] for k in COUNTS), where + " exceeds its module")
        if ":" in name:
            require(exit_code == groups[group_rows(lane).index(name) - 1][1], where + " exit code")
            continue
        bad = n["total"] - n["passed"]
        require(exit_code != "0" or not n["failed"] + n["error"] + n["not_run"], where + " exited 0 with a red row")
        require(exit_code == "0" or bad, where + " has no red row")
        if name in ("browser", "delivery", "layout", "gaps"):
            # One row for each case, so the counts must be those of the rows.
            require({r: n[r] for r in RESULTS} == {r: Counter(v for i, v in results.items() if owns(name, i))[r]
                                                   for r in RESULTS}, where + " counts disagree with its rows")
            continue
        # A-E02 and G18 join several cases in one row.
        joined = {"M09": 1, "restore": 3}.get(name, 0)
        require(max(min(bad, 1), bad - joined) <= len(red) <= bad, where + " counts disagree with its rows")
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
        print("\n\n".join(record(Path(root) / meta["lane"], meta) for meta in metas))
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
    """Any stop of the collector itself ends with 2, whatever receipt lies in the directory."""
    meta = None
    try:
        meta = environment()
        collect(directory, meta)
        code = judge(lambda lane: directory, [meta])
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
