"""UC-11 synthetic evidence. Only collect runs the hosted browser."""
import argparse
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import runpy
import struct
import subprocess
import sys
from uuid import uuid4
import zlib

PRODUCT = "9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6"
HERE = Path(__file__).resolve().parent
DRIVER = HERE / "opportunity.mjs"
TARGET = dict(os="win32", channel="msedge", width=1440, height=900, locale="zh-TW", zone="Asia/Taipei")
GAPS = {"F-E01": "UX5-REFUND-DEV-6", "F-E02": "UX5-REFUND-DEV-6", "F-E04": "UX5-SUBSCRIPTION"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def identity(product, tool, run, attempt):
    require(all(re.fullmatch("[0-9a-f]{40}", s) for s in (product, tool)) and product != tool, "product/tool SHA")
    require(all(re.fullmatch("[1-9][0-9]*", s) for s in (run, attempt)), "run/attempt")
    return dict(product=product, tool=tool, run=run, attempt=attempt, target=TARGET)


def checkouts(meta):
    for folder in ("product", "tool"):
        def git(*args):
            return subprocess.check_output(["git", "-C", folder, *args], text=True).strip()
        require(git("rev-parse", "HEAD") == meta[folder], folder + " checkout")
        require(not git("status", "--porcelain", "--untracked-files=all"), folder + " dirty")
    require(HERE == Path("tool/tools/ux5-opportunity-evidence").resolve(), "tool location")


def next_batch(controls, effective):
    """Advance only the fixture clock and deliver a new upstream S01 signal."""
    now = datetime.fromisoformat(effective) + timedelta(hours=1)
    controls.s.service("M10", "service")._clock = lambda: now
    events = controls.inputs.signal_records
    sample = next(row for row in events.values() if row.source == "S01")
    event = replace(sample, id=str(uuid4()), customer_id=str(uuid4()), occurred_at=now,
                    consent_evidence_id=str(uuid4()), campaign="合成新批次")
    events[event.id] = event
    return event.id


def bridge():
    # Reuse the product's UC-11 fixture. Its stdio loop normally serializes
    # response.json(), losing the original bytes. Give it EOF, then use the
    # same composed app with a TestClient that preserves HTTP response text.
    sys.path[:0] = [str(Path.cwd()), str(Path("apps/api/src").resolve())]
    os.environ["LONGHAO_DECISION_SQLITE_PATH"] = ":memory:"
    incoming, sys.stdin = sys.stdin, io.StringIO()
    try:
        fixture = runpy.run_path("apps/admin/tests/opportunity_bridge.py")
    finally:
        sys.stdin = incoming
    with fixture["TestClient"](fixture["client"].app, raise_server_exceptions=False) as client:
        controls = fixture["Controls"](client)
        require(controls.inputs.is_fake, "requires synthetic source provider")
        for line in incoming:
            message = json.loads(line)
            name = message.get("control")
            if name:
                args = message["args"]
                if name == "next_batch":
                    value = next_batch(controls, *args)
                else:
                    require(name in {"member", "feed", "undecided", "stop", "complaint", "solve", "reassess"}, "fixture")
                    value = getattr(controls, name)(*args)
                result = {"value": value}
            else:
                path = message["path"]
                require(path.startswith(("/api/v1/", "/internal/platform/", "/health")) and "://" not in path, "local HTTP")
                response = client.request(message["method"], path, headers=message["headers"],
                                          content=message["body"], follow_redirects=False)
                result = {"status": response.status_code, "raw": response.content.decode("utf-8"),
                          "headers": {k: v for k, v in response.headers.items()
                                      if k in ("etag", "idempotency-replayed", "content-type", "x-correlation-id")}}
            print(json.dumps(result), flush=True)
