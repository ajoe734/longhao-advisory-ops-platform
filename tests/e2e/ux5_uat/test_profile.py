"""Offline S00.2. Only the authorized capture CLI can produce browser evidence."""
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


SCREEN = "S00.2"
PROBE = receipt.PROBES[SCREEN]
COMMANDS = dict.fromkeys((*receipt.SETUP, "profile"), 0)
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
    for step in receipt.profile_steps(world.history):
        actor = actors[step["identity"]]
        headers = {"Authorization": actor["authorization"]}
        if step["view"]["lookup"]:
            path = "/api/v1/legendflow/registrations/" + world.identifier
            headers["X-Include-Open-Corrections"] = "true"
        else:
            path = "/api/v1/customers/" + step["entry"].split("/")[-1] + "/360"
        response = client.get(path, headers=headers)
        assert response.status_code == (403 if step["phase"] == "denied" else 200)
        http.append(dict(actor=actor["key"], actor_id=actor["actor_id"], method=response.request.method,
                         path=response.request.url.path, status=response.status_code, body=response.json(),
                         etag=response.headers.get("etag"), correlation=response.headers["x-correlation-id"]))
    steps = list(receipt.profile_steps(world.history, http[-1]["body"]["correlation_id"]))
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", http=http, steps=steps, before=before, after=counters(), started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", read_requests=len(http), write_requests=0,
                external_requests=0, screenshots={s: receipt.digest(image(width, i))
                                                  for i, s in enumerate(sorted(receipt.PROFILE_IMAGES))})


def artifacts(folder, trace, world):
    write_json(folder / "profile.json", trace)
    write_json(folder / "profile-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(sorted(receipt.PROFILE_IMAGES)):
            (folder / f"profile-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("profile")
    write_json(directory / "profile-binding.json", context)
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        before = sys.path.copy()
        app, worlds = run.build_worlds(directory)
        assert sys.path == before
        assert worlds == {"profile": app}
        with TestClient(app) as client:
            actors = {r["key"]: r for r in client.get("/internal/platform/dev-identities").json()["items"]}
            checks = [exercise(client, actors, app, width) for width in receipt.WIDTHS]
        source = app.evidence(context)
    trace = dict(binding=context, entry=PROBE.entry, platform="linux", os_version="offline",
                 headed=False, checks=checks, result="PASS")
    assert "Bearer " not in json.dumps([trace, source])
    return context, rows, trace, source


def test_offline_never_grants_credit(tmp_path, observations):
    context, rows, trace, world = observations
    receipt.profile_observations(world, context, trace["checks"])
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError, match="offline samples"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    changed = dict(trace, os_version="6.10")
    artifacts(tmp_path, changed, world)
    with pytest.raises(ValueError, match="expected browser screenshot"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    report = receipt.report(tmp_path, context, rows, [SCREEN], {}, "no browser")
    checked = validate(tmp_path, context, rows, [SCREEN], report)
    assert checked["totals"] == dict(PASS=0, FAIL=0, BLOCKED=1, NOT_RUN=len(rows) - 1)
    assert checked["exit_code"] == 2 and checked["acceptance"] == "NOT_RUN"
    row = next(r for r in report["cases"] if r["case_id"] == SCREEN)
    row.update(executed=1, result="PASS")
    with pytest.raises(ValueError):
        validate(tmp_path, context, rows, [SCREEN], report)


@pytest.mark.parametrize("fault,reason", [
    ("empty", "incomplete probe"), ("skipped", "invalid profile check"),
    ("revision", "mixed browser run"), ("run", "mixed browser run"),
    ("missing", "missing or failed command"), ("reused", "invalid profile check"),
])
def test_reject_trace(tmp_path, observations, fault, reason):
    context, rows, original, world = observations
    trace, commands = deepcopy(original), COMMANDS.copy()
    artifacts(tmp_path, trace, world)
    if fault == "empty":
        trace["checks"] = []
    elif fault == "skipped":
        trace["checks"][1]["result"] = "SKIP"
    elif fault == "revision":
        trace["binding"]["tool_sha"] = "b" * 40
    elif fault == "run":
        trace["binding"]["run_id"] = "other"
    elif fault == "missing":
        commands.pop("profile")
    else:
        images = trace["checks"][1]["screenshots"]
        images["denied"] = images["latest"]
        (tmp_path / "profile-denied-1440.png").write_bytes((tmp_path / "profile-latest-1440.png").read_bytes())
    write_json(tmp_path / "profile.json", trace)
    with pytest.raises(ValueError, match=reason):
        receipt.report(tmp_path, context, rows, [SCREEN], commands)


@pytest.mark.parametrize("phase", receipt.PROFILE_PHASES)
def test_missing_step(observations, phase):
    context, _, trace, world = observations
    checks = deepcopy(trace["checks"])
    checks[1]["steps"].pop(receipt.PROFILE_PHASES.index(phase))
    with pytest.raises(ValueError, match="wrong profile screen"):
        receipt.profile_observations(world, context, checks)


@pytest.mark.parametrize("state", sorted(receipt.PROFILE_IMAGES))
def test_missing_image(tmp_path, observations, state):
    context, rows, trace, world = observations
    artifacts(tmp_path, trace, world)
    (tmp_path / f"profile-{state}-1440.png").unlink()
    with pytest.raises(ValueError, match="missing evidence"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("path,value", [
    ("world.binding.run_id", "mixed"), ("world.binding.product_sha", "d" * 40),
    ("world.history.first.version", 2), ("world.history.latest.attachments", []),
    ("world.history.latest.event_version", 1), ("world.history.latest.answers_version", "Q-1"),
    ("world.history.latest.attachments.0.sha256", "0" * 64), ("world.unchanged", False),
    ("world.after.commands", 4), ("world.after.outbox", 5), ("world.writes", 1),
    ("world.audits.0.action", "m01.update_customer"), ("world.audits", []),
    ("world.http.1.audit_ids", []), ("world.http.7.audit_ids", ["unexpected"]),
    ("world.http.4.at", "2000-01-01T00:00:00Z"),
    ("world.http.1.sha256", "0" * 64), ("world.http", []),
    ("check.http.1.body.event_id", "old"), ("check.http.2.etag", '"1"'),
    ("check.http.5.body.attachments", []), ("check.http.6.actor", "cms-operator"),
    ("check.http.7.status", 200), ("check.http.7.body.detail", "leaked"),
    ("check.http", []), ("check.steps.7.view.cleared", False),
    ("check.steps.6.view.lookup", "stale"), ("check.steps.1.view.summary", []),
    ("check.steps.4.view.cleared", False), ("check.steps", []), ("check.write_requests", 1),
    ("check.external_requests", 1), ("check.after.assets", 99),
])
def test_reject_incomplete_or_mixed(observations, path, value):
    context, _, original, source = observations
    checks, world = deepcopy(original["checks"]), deepcopy(source)
    target = dict(world=world, check=checks[1])
    *parts, field = path.split(".")
    for part in parts:
        target = target[int(part) if part.isdigit() else part]
    target[field] = value
    if path.startswith("check.http."):
        index = int(path.split(".")[2])
        world["http"][len(receipt.PROFILE_PHASES) + index]["sha256"] = receipt.canonical(checks[1]["http"][index])
    with pytest.raises(ValueError):
        receipt.profile_observations(world, context, checks)


def test_app_native_dom(tmp_path):
    """Bridge jsdom fetch to TestClient over pipes. No listener, route stub or browser credit."""
    script = r"""
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { readProfile } from "./tests/e2e/ux5_uat/profile.mjs";
const require = createRequire(resolve("apps/admin/package.json"));
const { JSDOM } = require("jsdom");
const { output } = await require("vite").build({ root: resolve("apps/admin"), configFile: false,
  logLevel: "error", build: { write: false } });
const input = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
const receive = async () => JSON.parse((await input.next()).value);
const { steps, latest } = await receive();
let reads = 0, denied;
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
    console.log(JSON.stringify({ path, headers: Object.fromEntries(new Headers(init.headers)) }));
    const { body, status, headers } = await receive();
    if (status === 403) denied = body.correlation_id;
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
    const document = window.document;
    if (["latest", "reopen", "denied"].includes(phase)) {
      const field = document.querySelector(".lookup input");
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, latest.id);
      field.dispatchEvent(new window.Event("input", { bubbles: true }));
      button("開啟收件").click();
    }
    if (phase === "refresh") button("查來源證據").click();
    if (phase === "other") window.location.hash = step.entry.split("#")[1];
    if (phase === "return") window.history.back();
    if (phase === "switch") {
      const select = document.querySelector(".identity select");
      select.value = step.identity;
      select.dispatchEvent(new window.Event("change", { bubbles: true }));
    }
    const read = window.eval("(" + readProfile.toString() + ")");
    let view, expected;
    for (let i = 0; i < 200; i++) {
      await delay(10);
      if (!document.querySelector(".screen")) continue;
      view = JSON.parse(JSON.stringify(read({ phase, latest })));
      expected = phase === "denied" ? { ...step.view, alert: step.view.alert + denied } : step.view;
      if (reads === step.reads && JSON.stringify(view) === JSON.stringify(expected)) break;
    }
    assert.deepEqual(view, expected);
    if (phase === "denied") {
      const stale = document.createElement("textarea");
      stale.hidden = true;
      stale.value = latest.answer_sha256;
      document.querySelector(".screen").append(stale);
      assert.equal(read({ phase, latest }).cleared, false);
      stale.remove();
    }
    assert.equal(document.querySelector(".identity select").value, step.identity);
    assert.equal(reads, step.reads);
    assert.equal(window.location.href.slice(window.location.origin.length), step.entry);
  }
} finally {
  window.close();
  process.stdin.destroy();
}
"""
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        app = run.ProfileWorld(tmp_path)
        with TestClient(app) as client, subprocess.Popen(
            ["node", "--input-type=module", "--eval", script], cwd=receipt.ROOT, text=True, encoding="utf-8",
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=run.environment(),
        ) as node:
            try:
                print((tmp_path / "profile-subject.json").read_text(encoding="utf-8"), file=node.stdin, flush=True)
                for line in node.stdout:
                    request = json.loads(line)
                    response = client.get(request["path"], headers=request["headers"])
                    print(json.dumps(dict(body=response.json(), status=response.status_code,
                                          headers=dict(response.headers))), file=node.stdin, flush=True)
                assert node.wait(timeout=10) == 0
            finally:
                if node.poll() is None:
                    node.kill()
        source = app.evidence({})
        assert source["unchanged"] and not source["writes"] and source["before"] == source["after"]
        assert len(source["http"]) == 8 and len(source["audits"]) == 7
