"""Offline S17.3. Only the authorized capture CLI can produce browser evidence."""
from copy import deepcopy
from datetime import UTC, datetime
from functools import cache
import json
import os
import socket
import subprocess
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

import receipt
import run
from test_receipt import png, validate, write_json


SCREEN = "S17.3"
PROBE = receipt.PROBES[SCREEN]
COMMANDS = dict.fromkeys((*receipt.SETUP, "aml"), 0)
image = cache(png)


def exercise(client, actors, world, width):
    """Real in-process API exchanges with illustrative screen samples for format tests."""
    def counters():
        headers = {"Authorization": actors["platform-admin"]["authorization"]}
        status = client.get("/internal/platform/world", headers=headers).json()
        return dict(outbox=len(client.get("/internal/platform/outbox", headers=headers).json()["items"]),
                    relayed_events=status["relayed_events"], pending_retries=len(status["pending_retries"]),
                    assets=len(status["assets"]))

    before = counters()
    started = datetime.now(UTC).isoformat()
    http = []
    for kind in receipt.AML_READS:
        denied = kind.startswith("denied")
        actor = actors["sales" if denied else "aml-officer"]
        path = "/api/v1/aml/cases/" + world.identifier + ("/filing" if kind.endswith("filing") else "")
        response = client.get(path, headers={"Authorization": actor["authorization"]})
        assert response.status_code == (403 if denied else 200)
        if kind.endswith("filing"):
            assert response.headers["cache-control"] == "no-store"
        http.append(dict(actor=actor["key"], actor_id=actor["actor_id"], method=response.request.method,
                         path=response.request.url.path, status=response.status_code, body=response.json(),
                         etag=response.headers.get("etag"), correlation=response.headers["x-correlation-id"]))
    steps = list(receipt.aml_steps(world.identifier, http[1]["body"]["revisions"]))
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", http=http, steps=steps, before=before, after=counters(), started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", read_requests=len(http), write_requests=0,
                external_requests=0, screenshots={s: receipt.digest(image(width, i))
                                                  for i, s in enumerate(receipt.AML_IMAGES)})


def artifacts(folder, trace, world):
    write_json(folder / "aml.json", trace)
    write_json(folder / "aml-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(receipt.AML_IMAGES):
            (folder / f"aml-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("aml")
    write_json(directory / "aml-binding.json", context)
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        before = sys.path.copy()
        app, worlds = run.build_worlds(directory)
        assert sys.path == before
        assert worlds == {"aml": app}
        with TestClient(app) as client:
            actors = {r["key"]: r for r in client.get("/internal/platform/dev-identities").json()["items"]}
            checks = [exercise(client, actors, app, width) for width in receipt.WIDTHS]
        source = app.evidence(context)
    trace = dict(binding=context, entry=PROBE.entry, platform="linux", os_version="offline",
                 headed=False, checks=checks, result="PASS")
    assert "Bearer " not in json.dumps([trace, source])
    return context, rows, trace, source


def test_native_reads_and_partial_receipt(tmp_path, observations):
    context, rows, trace, source = observations
    artifacts(tmp_path, trace, source)
    report = receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    checked = validate(tmp_path, context, rows, [SCREEN], report)
    assert checked["coverage"] == "PARTIAL" and checked["acceptance"] == "NOT_RUN"
    assert checked["totals"]["PASS"] == 1 and checked["exit_code"] == 0


@pytest.mark.parametrize("path,value", [
    ("world.binding.run_id", "other"), ("trace.binding.tool_sha", "a" * 40),
    ("world.history.revisions.0.document.evidence", []),
    ("world.history.revisions", []), ("world.writes", 1), ("world.unchanged", False),
    ("world.after.submissions", 1), ("world.after.lookups", 1), ("world.after.outbox", 5),
    ("world.audits.1.action", "m04.approve_aml_filing"), ("world.audits", []),
    ("world.http.9.at", "2020-01-01T00:00:00Z"), ("world.http.2.sha256", "0" * 64),
    ("check.http.1.etag", '"2"'), ("check.http.1.body.revisions", []), ("check.http.6.method", "POST"),
    ("check.http.8.status", 200), ("check.http.7.body.current_version", 3), ("check.http", []),
    ("check.steps.2.view.content", "錯稿"), ("check.steps.3.view.buttons", []),
    ("check.steps.4.key", None), ("check.steps.5.phase", "skip"), ("check.steps.7.view.cleared", False),
    ("check.steps.7.identity", "aml-officer"), ("check.steps", []), ("check.write_requests", 1),
    ("check.screenshots", {}), ("trace.checks", []), ("png", None),
])
def test_reject_incomplete_or_mixed(tmp_path, observations, path, value):
    context, rows, original, source = observations
    trace, world = deepcopy(original), deepcopy(source)
    if path != "png":
        target = dict(trace=trace, world=world, check=trace["checks"][1])
        *parts, field = path.split(".")
        for part in parts:
            target = target[int(part) if part.isdigit() else part]
        target[field] = value
    if path.startswith("check.http."):
        # Even an internally consistent ASGI digest cannot excuse an invalid response.
        index = int(path.split(".")[2])
        world["http"][len(receipt.AML_READS) + index]["sha256"] = receipt.canonical(trace["checks"][1]["http"][index])
    artifacts(tmp_path, trace, world)
    if path == "png":
        (tmp_path / "aml-denied-1600.png").unlink()
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


def test_app_native_dom(tmp_path):
    """Bridge jsdom fetch to TestClient over pipes. No listener, route stub or browser credit."""
    script = r"""
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { readAml } from "./tests/e2e/ux5_uat/aml.mjs";
const require = createRequire(resolve("apps/admin/package.json"));
const { JSDOM } = require("jsdom");
const { output } = await require("vite").build({ root: resolve("apps/admin"), configFile: false,
  logLevel: "error", build: { write: false } });
const input = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
const receive = async () => JSON.parse((await input.next()).value);
const { steps, history } = await receive();
let reads = 0;
let pending = Promise.resolve();
function mount() {
  const { window } = new JSDOM('<div id="root"></div>', { url: "https://example.invalid" + steps[0].entry,
    runScripts: "outside-only", pretendToBeVisual: true });
  window.TextEncoder = TextEncoder;
  Object.defineProperty(window, "crypto", { value: globalThis.crypto });
  window.fetch = (path, init = {}) => pending = pending.then(async () => {
    assert.equal(init.method ?? "GET", "GET");
    assert.ok(!init.body);
    if (path.startsWith("/api/")) reads++;
    console.log(JSON.stringify({ path, authorization: new Headers(init.headers).get("authorization") }));
    const { body, status, headers } = await receive();
    return Response.json(body, { status, headers });
  });
  window.eval(output.find(file => file.isEntry).code);
  return window;
}
let window = mount();
function button(name) {
  return [...window.document.querySelectorAll(".screen button")].find(b => b.textContent === name && !b.disabled);
}
try {
  for (const step of steps) {
    const phase = step.phase;
    if (phase === "latest" || phase === "reopen") button("受限申報").click();
    if (phase === "history") button("第 1 版・待核決").click();
    if (phase === "refresh") button("重讀申報紀錄").click();
    if (phase === "return") {
      const back = button("返回案件明細");
      back.focus();
      assert.equal(window.document.activeElement, back);
      back.click(); // Native Enter activation is reserved for the browser capture.
    }
    if (phase === "reload") {
      window.close();
      window = mount();
    }
    const document = window.document;
    if (phase === "denied") {
      const select = document.querySelector(".identity select");
      select.value = "sales";
      select.dispatchEvent(new window.Event("change", { bubbles: true }));
    }
    const read = window.eval("(" + readAml.toString() + ")");
    let view;
    for (let i = 0; i < 200; i++) {
      await delay(10);
      if (!document.querySelector(".screen")) continue;
      view = JSON.parse(JSON.stringify(read({ phase, history })));
      if (JSON.stringify(view) === JSON.stringify(step.view)) break;
    }
    assert.deepEqual(view, step.view);
    if (phase === "denied") {
      const stale = document.createElement("textarea");
      stale.hidden = true;
      stale.value = history.revisions[0].document.content;
      document.querySelector(".screen").append(stale);
      assert.equal(read({ phase, history }).cleared, false);
      stale.remove();
    }
    assert.equal(document.querySelector(".identity select").value, step.identity);
    assert.equal(reads, phase === "denied" ? step.reads - 1 : step.reads);
    assert.equal(window.location.href.slice(window.location.origin.length), step.entry);
  }
} finally {
  window.close();
  process.stdin.destroy();
}
"""
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        app = run.AmlWorld(tmp_path)
        with TestClient(app) as client, subprocess.Popen(
            ["node", "--input-type=module", "--eval", script], cwd=receipt.ROOT, text=True, encoding="utf-8",
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=run.environment(),
        ) as node:
            try:
                print((tmp_path / "aml-subject.json").read_text(encoding="utf-8"), file=node.stdin, flush=True)
                for line in node.stdout:
                    request = json.loads(line)
                    headers = {"Authorization": request["authorization"]} if request["authorization"] else {}
                    response = client.get(request["path"], headers=headers)
                    print(json.dumps(dict(body=response.json(), status=response.status_code,
                                          headers=dict(response.headers))), file=node.stdin, flush=True)
                assert node.wait(timeout=10) == 0
            finally:
                if node.poll() is None:
                    node.kill()
        source = app.evidence({})
        assert source["unchanged"] and not source["writes"] and source["before"] == source["after"]
        assert len(source["http"]) == len(source["audits"]) == 8
