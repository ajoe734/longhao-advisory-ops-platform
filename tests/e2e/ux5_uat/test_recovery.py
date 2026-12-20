"""S21.2 socket-free App, real ASGI reads and receipt checks. No browser credit."""
from copy import deepcopy
from datetime import UTC, datetime
from functools import cache
import json
import os
import socket
import subprocess
import sys
from unittest.mock import patch

import pytest

import receipt
import run
from test_receipt import png, validate, write_json


SCREEN = "S21.2"
ENTRY = "/admin/?as=finance-operator#/operations/jobs"
IMAGES = ("queue", "empty", "detail", "return", "refresh", "denied")
COMMANDS = dict.fromkeys((*receipt.SETUP, "recovery"), 0)
image = cache(png)


def exercise(client, actors, world, width):
    """Run the actual reads. Navigation, viewport, keys and PNGs here are format samples."""
    def get(actor, path):
        return client.get(path, headers={"Authorization": actors[actor]["authorization"]})

    def counters():
        status = get("platform-admin", "/internal/platform/world").json()
        return dict(outbox=len(get("platform-admin", "/internal/platform/outbox").json()["items"]),
                    assets=len(status["assets"]), pending_retries=len(status["pending_retries"]),
                    relayed_events=status["relayed_events"])

    before = counters()
    started = datetime.now(UTC).isoformat()
    steps = []
    initial = get("finance-operator", receipt.RECOVERY_BASE)
    original, = initial.json()["items"]
    assert original["kind"] == "refund" and original["state"] == "unknown"
    assert original["id"] == world.identifier and original["related_id"] == world.refund.payment_id
    assert original["version"] == 1 and world.refund.impact["refund"]["version"] == 6
    assert original["domain_state"] == "reconciliation_required" and original["last_lookup"] is None
    for phase, path in receipt.recovery_steps(original).items():
        denied = phase.startswith("denied")
        actor = "sales" if denied else "finance-operator"
        step = dict(phase=phase, entry=ENTRY, actor_type=actors[actor]["actor_type"], roles=actors[actor]["roles"],
                    view=receipt.recovery_view(phase, original))
        if path:
            response = initial if phase == "queue" else get(actor, path)
            http = step["http"] = dict(actor=actor, actor_id=actors[actor]["actor_id"], method=response.request.method,
                                       path=response.request.url.raw_path.decode(), status=response.status_code,
                                       correlation=response.headers["x-correlation-id"],
                                       etag=response.headers.get("etag"), body=response.json())
            body = http["body"]
            if denied:
                assert response.status_code == 403 and body["code"] == "RECOVERY_ACCESS_DENIED"
                assert not any(original[k] in response.text for k in ("id", "related_id", "lookup_key_sha256",
                                                                      "correlation_id", "provider", "domain_state"))
            else:
                assert response.status_code == 200
                if phase in ("detail", "reopen", "reselect"):
                    assert http["etag"] == '"1"' and body["timeline"] == []
                    assert dict(body, wait_seconds=0) == dict(original, wait_seconds=0, timeline=[])
                elif phase == "empty":
                    assert body["items"] == [] and not any(body["counts"].values())
                else:
                    row, = body["items"]
                    assert dict(row, wait_seconds=0) == dict(original, wait_seconds=0)
        if phase in ("queue", "reload"):
            step["navigation"] = "navigate" if phase == "queue" else "reload"
        if phase in ("detail", "return", "reopen", "reselect", "refresh", "filter"):
            step["keys"] = ([] if phase == "filter" else ["Shift+Tab" if phase == "refresh" else "Tab"]) + ["Enter"]
        steps.append(step)
    after = counters()
    assert after == before
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", steps=steps, before=before, after=after, started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", read_requests=12, write_requests=0,
                external_requests=0, screenshots={s: receipt.digest(image(width, i)) for i, s in enumerate(IMAGES)})


def artifacts(folder, trace, world):
    write_json(folder / "effects-recovery.json", trace)
    write_json(folder / "effects-recovery-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(IMAGES):
            (folder / f"work-recovery-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    from fastapi.testclient import TestClient

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("recovery")
    write_json(directory / "recovery-binding.json", context)
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        app, worlds = run.build_worlds(directory)
        assert worlds.keys() == {"recovery"}
        world = worlds["recovery"]
        assert world.provider.submit_calls == ["ux4-finance-" + world.identifier]
        with TestClient(app) as client:
            bootstrap = {path: client.get(path).json() for path in ("/health/ready", "/internal/platform/dev-identities")}
            roster = bootstrap["/internal/platform/dev-identities"]
            actors = {row["key"]: row for row in roster["items"]}
            roster["items"] = [dict(actors[k], authorization=k) for k in ("finance-operator", "sales")]
            checks = [exercise(client, actors, world, width) for width in receipt.WIDTHS]
        source = world.evidence(context)
        trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                     headed=False, checks=checks, result="PASS")
        assert world.provider.submit_calls == ["ux4-finance-" + world.identifier]
        serialized = json.dumps([trace, source, bootstrap])
        assert "Bearer " not in serialized and world.provider.submit_calls[0] not in serialized
    return context, rows, trace, source, bootstrap


def test_read_boundary(tmp_path, observations):
    context, rows, trace, world, _ = observations
    assert len(world["http"]) == 36 and len(world["denied_reads"]) == 6
    assert world["unchanged"] and world["before"] == world["after"] and world["before"]["submit_calls"] == 1
    assert world["writes"] == 0 and world["audits"] == []
    effects = world["effects_before"]
    assert world["effects_after"] == effects and not any(effects["calls"].values())
    assert effects["recovery_commands"] == effects["recovery_cases"] == effects["recovery_events"] == 0
    artifacts(tmp_path, trace, world)
    report = receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    assert validate(tmp_path, context, rows, [SCREEN], report)["result"] == "PARTIAL"
    assert report["acceptance"] == "NOT_RUN" and report["totals"] == dict(PASS=1, FAIL=0, BLOCKED=0, NOT_RUN=354)
    row, = [r for r in report["cases"] if r["case_id"] == SCREEN]
    assert row["scope"] == "recovery_unknown_read" and row["entry"] == ENTRY
    assert len(row["evidence"]) == 2 + len(IMAGES) * len(receipt.WIDTHS)
    assert all(r["result"] == "NOT_RUN" for r in report["cases"] if r["source"].get("flow_id") == "UC-21-C")


def test_denied_detail_reads_body_in_page(observations):
    """A response handle alone cannot establish the redacted problem returned by the GET."""
    _, _, trace, _, _ = observations
    script = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { readDeniedDetail } from "./tests/e2e/ux5_uat/recovery.mjs";
const { path, body, actor, status } = JSON.parse(readFileSync(0, "utf8"));
const response = Response.json(body, { status });
globalThis.fetch = async (url, options) => {
  assert.equal(url, path);
  assert.equal(options.headers.Authorization, "sales");
  assert.equal(options.method ?? "GET", "GET");
  assert.equal(options.redirect, "error");
  return response;
};
const observed = await readDeniedDetail({ path, authorization: actor });
assert.equal(response.bodyUsed, true);
assert.deepEqual(observed, body);
"""
    http = trace["checks"][0]["steps"][-1]["http"]
    subprocess.run(["node", "--input-type=module", "--eval", script], input=json.dumps(http), text=True,
                   cwd=receipt.ROOT, check=True, timeout=10, env=run.environment())


def test_mounted_recovery_app(observations):
    """Replay only recorded responses at fetch. Mount the real shell twice and operate its controls."""
    _, _, trace, _, bootstrap = observations
    script = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { readRecovery, assertRecovery } from "./tests/e2e/ux5_uat/recovery.mjs";

const { steps, bootstrap } = JSON.parse(readFileSync(0, "utf8"));
const original = steps[0].http.body.items[0];
const root = resolve("apps/admin");
const require = createRequire(resolve(root, "package.json"));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { output } = await build({ root, configFile: false, logLevel: "error", build: { write: false } });
const script = output.find(file => file.isEntry).code;
const reload = steps.findIndex(step => step.phase === "reload");
for (const batch of [steps.slice(0, reload), steps.slice(reload, -1)]) {
  const { window } = new JSDOM('<div id="root"></div>', { url: "https://example.invalid" + steps[0].entry,
    runScripts: "outside-only", pretendToBeVisual: true });
  const { document } = window;
  const requests = batch.filter(s => s.http), errors = [];
  window.fetch = async (path, init = {}) => {
    if (Object.hasOwn(bootstrap, path)) return Response.json(bootstrap[path]);
    const http = requests.shift()?.http;
    if (!http || path.replace(/\?$/, "") !== http.path || (init.method ?? "GET") !== http.method ||
        init.body || new Headers(init.headers).get("authorization") !== http.actor) {
      errors.push(path);
      throw Error("unexpected request");
    }
    const headers = { "X-Correlation-Id": http.correlation };
    if (http.etag) headers.ETag = http.etag;
    return Response.json(http.body, { status: http.status, headers });
  };
  const select = (node, value) => {
    node.value = value;
    node.dispatchEvent(new window.Event("change", { bubbles: true }));
  };
  const find = selector => document.querySelector(selector);
  const screen = () => find(".screen .provider-recovery");
  try {
    window.eval(script);
    for (const step of batch) {
      const { phase } = step;
      if (phase === "kind") select(find(".recovery-filters select"), "refund");
      if (phase === "empty" || phase === "unknown") {
        select(document.querySelectorAll(".recovery-filters select")[1], phase === "empty" ? "failed" : "unknown");
      }
      if (phase === "filter") {
        const input = find(".recovery-filters input");
        Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, original.correlation_id);
        input.dispatchEvent(new window.Event("input", { bubbles: true }));
        find(".recovery-filters button[type=submit]").click();
      }
      if (phase === "refresh") find(".recovery-filters button[type=button]").click();
      if (["detail", "reopen", "reselect", "return"].includes(phase)) {
        const button = find(phase === "return" ? ".recovery-detail-title button" : ".recovery-link");
        button.focus();
        button.click();
      }
      if (phase === "denied") select(find(".identity select"), "sales");
      for (let i = 0; i < 200; i++) {
        assert.deepEqual(errors, []);
        if (!requests.includes(step) && screen() && !find(".provider-recovery [role=status]:not(:empty)") &&
            (phase !== "denied" || find(".provider-recovery [role=alert]")) &&
            (phase !== "return" || !find(".recovery-detail"))) break;
        if (phase === "empty" && find(".provider-recovery [role=status]")?.textContent.includes("沒有符合")) break;
        await delay(10);
      }
      assert.deepEqual(errors, []);
      assert.equal(window.location.href.slice(window.location.origin.length), step.entry);
      const view = readRecovery(screen(), { phase, original });
      assert.deepEqual(view, step.view, phase);
      assertRecovery({ ...step, view }, original);
      if (phase === "detail") {
        assert.throws(() => assertRecovery({ ...step, http: { ...step.http, etag: '"6"' } }, original), assert.AssertionError);
      }
    }
    assert.equal(requests.length, 0);
  } finally {
    window.close();
  }
}
"""
    data = dict(steps=trace["checks"][0]["steps"], bootstrap=bootstrap)
    subprocess.run(["node", "--input-type=module", "--eval", script], input=json.dumps(data), text=True,
                   cwd=receipt.ROOT, check=True, timeout=90, env=run.environment())


def change(item, field, value):
    *parents, name = field.split(".")
    for key in parents:
        item = item[int(key) if key.isdigit() else key]
    if value is None:
        del item[name]
    else:
        item[name] = value


@pytest.mark.parametrize("field,value", [
    ("binding.run_id", "other"), ("binding.tool_sha", "b" * 40), ("binding.selected", []),
    ("http", []), ("http.0.at", "2020-01-01T00:00:00Z"), ("http.1.sha256", "0" * 64),
    ("attempts", []), ("attempts.1.outcome", "failed"), ("denied_reads", []), ("writes", 1),
    ("before.version", 1), ("after.version", 7), ("after.state", "failed"), ("after.submit_calls", 2),
    ("after.total_submit_calls", 2), ("unchanged", False), ("impact.refund.version", 7),
    ("effects_before", None), ("effects_after", None), ("effects_after.recovery_commands", 1),
    ("effects_after.recovery_cases", 1), ("effects_after.recovery_events", 1),
    ("effects_after.signatures", 2), ("effects_after.delivery_attempts", None),
    ("effects_after.calls.M07_create_session", 1), ("effects_after.calls.M09_send", 1),
    ("effects_after.calls.M14_query", 1), ("effects_after.calls.M09_lookup", None),
])
def test_reject_changed_authority(tmp_path, observations, field, value):
    context, rows, trace, source, _ = observations
    world = deepcopy(source)
    change(world, field, value)
    artifacts(tmp_path, trace, world)
    with pytest.raises((KeyError, ValueError)):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("phase,field,value", [
    ("queue", "http.body.items", []), ("queue", "http.body.items.0.kind", "delivery"),
    ("kind", "http.path", receipt.RECOVERY_BASE), ("empty", "http.body.counts.unknown", 1),
    ("unknown", "http.body.items.0.state", "failed"), ("filter", "view.filters", []),
    ("detail", "http.method", "POST"), ("detail", "http.etag", '"6"'),
    ("detail", "http.body.version", True), ("detail", "http.body.related_id", receipt.TENANT),
    ("detail", "http.body.timeline", [{"action": "query_original"}]), ("detail", "keys", []),
    ("detail", "view.last_receipt", receipt.TENANT),
    ("detail", "view.actions", ["重送"]), ("detail", "http.body.last_receipt.ref", receipt.TENANT),
    ("detail", "http.body.lookup_key_sha256", "0" * 64), ("detail", "http.body.wait_seconds", -1),
    ("return", "view.focus", "recovery-queue"), ("return", "keys", []), ("refresh", "keys", ["Enter"]),
    ("reopen", "http.body.version", 6), ("reload", "navigation", "navigate"), ("reload", "entry", "/admin/"),
    ("reselect", "http.body.id", receipt.TENANT), ("denied", "http.actor", "finance-operator"),
    ("denied", "view.stale", True), ("denied", "view.facts", ["leak"]),
    ("denied_detail", "http.body.provider", "leak"), ("denied_detail", "http.status", 200),
    ("denied_detail", "http.path", receipt.RECOVERY_BASE), ("denied_detail", "http.etag", '"1"'),
])
def test_reject_even_rehashed_exchange(tmp_path, observations, phase, field, value):
    context, rows, trace, world, _ = deepcopy(observations)
    steps = trace["checks"][0]["steps"]
    step, = [s for s in steps if s["phase"] == phase]
    change(step, field, value)
    for sample, s in zip(world["http"], (s for s in steps if "http" in s)):
        sample["sha256"] = receipt.canonical(s["http"])
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("fault", ["skip", "omit", "no samples", "no steps", "no return", "no picture",
                                   "swapped picture", "reused picture", "missing hash", "wrong revision",
                                   "mixed run", "write", "external", "duplicate GET", "mixed width", "full"])
def test_verify_rejects_rehashed_receipt(tmp_path, observations, fault):
    context, rows, trace, world, _ = deepcopy(observations)
    artifacts(tmp_path, trace, world)
    report = receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    row, = [r for r in report["cases"] if r["case_id"] == SCREEN]
    check = trace["checks"][1]
    picture = tmp_path / "work-recovery-return-1440.png"
    if fault == "skip":
        row.update(executed=0, skipped=1)
    elif fault == "omit":
        report["cases"].remove(row)
    elif fault == "no samples":
        trace["checks"] = []
    elif fault == "no steps":
        check["steps"] = []
    elif fault == "no return":
        check["steps"].pop(6)
    elif fault == "no picture":
        picture.unlink()
    elif fault == "swapped picture":
        picture.write_bytes(image(1440, 7))
    elif fault == "reused picture":
        picture.write_bytes(image(1440, 0))
        check["screenshots"]["return"] = receipt.digest(picture.read_bytes())
    elif fault == "missing hash":
        del check["screenshots"]["return"]
    elif fault == "wrong revision":
        trace["binding"] = dict(context, product_sha="1" * 40)
    elif fault == "mixed run":
        trace["binding"] = dict(context, run_id="wrong")
    elif fault == "write":
        check["write_requests"] = 1
    elif fault == "external":
        check["external_requests"] = 1
    elif fault == "duplicate GET":
        check["steps"][0]["http"] = trace["checks"][0]["steps"][0]["http"]
    elif fault == "mixed width":
        check["width"] = 1280
    else:
        report.update(result="PASS", coverage="FULL", acceptance="PASS")
    # Recompute the outer file hashes so this exercises the verifier's actual invariants.
    row["evidence"]["effects-recovery.json"] = write_json(tmp_path / "effects-recovery.json", trace)
    if picture.exists():
        row["evidence"][picture.name] = receipt.digest(picture.read_bytes())
    with pytest.raises(ValueError):
        validate(tmp_path, context, rows, [SCREEN], report)


@pytest.mark.parametrize("outcome,code", [("partial", 0), ("interaction", 1), ("no world", 2), ("no image", 2)])
def test_recovery_cli(tmp_path, monkeypatch, observations, outcome, code):
    context, _, trace, world, _ = deepcopy(observations)
    head = context["product_sha"]
    output = tmp_path / "output"
    args = [str(output), "--case", SCREEN, "--product-sha", head, "--tool-sha", head, "--run-id", "offline"]

    def capture(repo, folder, binding, commands):
        assert binding == context
        commands.update(COMMANDS)
        if outcome == "interaction":
            trace["result"] = "FAIL"
            trace["checks"][1].update(result="FAIL", stage="return", failure="interaction")
            commands["recovery"] = 1
        artifacts(folder, trace, world)
        if outcome == "no world":
            (folder / "effects-recovery-world.json").unlink()
        if outcome == "no image":
            (folder / "work-recovery-detail-1600.png").unlink()

    monkeypatch.setattr(run, "capture", capture)
    monkeypatch.setattr(sys, "argv", ["run.py", *args])
    assert run.main() == code
    raw = receipt.artifact(output, "receipt.json")
    report = receipt.decode(raw)
    row, = (r for r in report["cases"] if r["case_id"] == SCREEN)
    assert row["result"] == ("PASS", "FAIL", "BLOCKED")[code] and row["skipped"] == 0
    assert row["executed"] == int(code < 2) and bool(row["evidence"]) == (code < 2)
    assert report["coverage"] == "PARTIAL" and report["acceptance"] == "NOT_RUN"
    verify = [sys.executable, receipt.HERE / "receipt.py", *args, "--receipt-sha256", receipt.digest(raw)]
    assert subprocess.run(verify).returncode == code
    if code == 0:
        assert subprocess.run([*verify, "--require-full"]).returncode == 2
        for pin in ("--product-sha", "--tool-sha", "--run-id"):
            altered = list(verify)
            altered[altered.index(pin) + 1] = "0" * 40
            assert subprocess.run(altered).returncode == 2
