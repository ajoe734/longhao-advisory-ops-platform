"""Isolated DEV-8 evidence. No service endpoints, credentials or production acceptance."""
import ast
import contextlib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = "8da16ff86ff1bacd72d298b10f28f764b8e021fe"
PATCH = ROOT / "database/proposals/ux-v5/bonus/complete-flow.patch"
DIGEST = "0dfd4653839dbab3a1b6e1f6963587ab747042954c1ad0d460aae3491d6835dd"
TREES = {"original":"130286aa452a0ac7d8615b8810678d6d1ad828d5",
         "patched":"89dc95330b3e7c40a50236d0abc975d1dc2f5d89"}
CLOCK = "2026-12-04T08:00:00+00:00"
HTTP = "tests/modules/bonus/test_ux5_bonus_subflow_behavior.py"
MODULE = "tests/modules/commissions"
STATES = ["preview","dispute","refund","unknown","draft","comparison","returned","effective","denied"]
BROWSERS = ["chrome","msedge"]
PG = ["migration","constraint","isolation","authorization","concurrent"]
PY = [sys.executable, str(HERE/"run_bonus.py")]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+"\n")


def git(*args, **kw):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, **kw).strip()


def export(work, variant):
    require(sha(PATCH)==DIGEST, "patch digest")
    env = dict(os.environ,GIT_INDEX_FILE=str(work.parent/(variant+".index")))
    git("read-tree", BASE, env=env)
    if variant=="patched":
        git("apply","--cached","--whitespace=error",str(PATCH),env=env)
    require(git("write-tree",env=env)==TREES[variant], "product tree")
    git("checkout-index","--all","--prefix="+str(work)+"/",env=env)


def cases(work):
    result = []
    for node in ast.parse((work/HTTP).read_text()).body:
        if isinstance(node,ast.FunctionDef) and node.name.startswith("test_"):
            suffixes = ["[True]","[False]"] if any(a.arg=="released" for a in node.args.args) else [""]
            result.extend(node.name+s for s in suffixes)
    require(len(result)>=20,"HTTP inventory")
    return result


def trace(request,response):
    def headers(msg):
        return {k:v for k,v in msg.headers.items() if k.lower() in
                ("if-match","etag","idempotency-key","idempotency-replayed","x-correlation-id")}
    return dict(method=request.method,path=request.url.raw_path.decode(),headers=headers(request),
                body=request.content.decode(errors="replace"),status=response.status_code,
                result=response.text,responseHeaders=headers(response))


def effects(platform):
    data = platform.m12_snapshot()
    return {k:len(v) for k,v in vars(data).items() if isinstance(v,(dict,list,set))} if hasattr(data,"__dict__") else {
        k:len(getattr(data,k)) for k in ("payout_batches","payout_lines","jobs","audit_events","outbox")}


class Recorder:
    def __init__(self, folder, meta):
        self.folder, self.meta = folder, meta

    def pytest_runtest_setup(self,item):
        self.item = item
        self.calls = []
        self.reports = []

    def pytest_runtest_logreport(self,report):
        self.reports.append(dict(stage=report.when,outcome=report.outcome,log=report.longreprtext))
        if report.when=="teardown":
            name = report.nodeid.split("::")[-1]
            write(self.folder/(name+".json"),dict(**self.meta,case=name,requests=self.calls,stages=self.reports))

    def observe(self,request,response):
        if "/commissions/" in request.url.path:
            call = trace(request,response)
            platform = self.item.funcargs.get("env")
            if platform:
                call["after"] = effects(platform)
            self.calls.append(call)


def clock():
    import time_machine
    import yaml
    yaml.SafeLoader = getattr(yaml,"CSafeLoader",yaml.SafeLoader)
    return time_machine.travel(CLOCK,tick=True)


def suite(folder, meta, target):
    import pytest
    from fastapi.testclient import TestClient
    plugin = Recorder(folder, meta)
    send = TestClient.send

    def record(client,request,**kwargs):
        response = send(client,request,**kwargs)
        plugin.observe(request,response)
        return response

    with clock():
        if target==HTTP: TestClient.send = record
        return pytest.main(["-q","--runxfail","-rA","--tb=short",target],
                           plugins=[plugin] if target==HTTP else []) if target==HTTP else pytest.main(
                               ["-q","--runxfail","-rA","--tb=short",target])


if __name__=="__main__" and sys.argv[1:2]==["suite"]:
    sys.exit(suite(Path(sys.argv[2]),json.loads(sys.argv[3]),sys.argv[4]))
