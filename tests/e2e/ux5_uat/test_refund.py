"""S16.2, socket-free HTTP and evidence tests. No browser or acceptance credit."""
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

SCREEN = "S16.2"
ENTRY = "/admin/?as=finance-operator#/finance/refunds/:id"
IMAGES = ("initial", "lookup", "reload", "denied")
COMMANDS = dict.fromkeys((*receipt.SETUP, "refund"), 0)
image = cache(png)


def exercise(client, actors, world, width):
    """Use real reads for all phases. Keys, browser metadata and pictures are format samples."""
    def get(key, path):
        return client.get(path, headers={"Authorization": actors[key]["authorization"]})

    def counters():
        status = get("platform-admin", "/internal/platform/world").json()
        return dict(outbox=len(get("platform-admin", "/internal/platform/outbox").json()["items"]),
                    assets=len(status["assets"]), pending_retries=len(status["pending_retries"]),
                    relayed_events=status["relayed_events"])

    before = counters()
    started = datetime.now(UTC).isoformat()
    steps = []
    for phase in IMAGES:
        denied = phase == "denied"
        key = "sales" if denied else "finance-operator"
        path = f"/api/v1/finance/refunds/{world.identifier}" + ("" if denied else "/impact")
        response = get(key, path)
        body = response.json()
        http = dict(actor=key, actor_id=actors[key]["actor_id"], method="GET", path=path, status=response.status_code,
                    correlation=response.headers["x-correlation-id"], etag=response.headers.get("etag"), body=body)
        if denied:
            assert response.status_code == 403 and body["code"] == "forbidden"
            assert world.identifier not in response.text and world.payment_id not in response.text
        else:
            assert response.status_code == 200 and http["etag"] == '"6"'
            row = body["refund"]
            assert row["id"] == world.identifier and row["original_payment_id"] == body["source"]["payment_id"] == world.payment_id
            assert row["state"] == "reconciliation_required" and row["version"] == 6
            assert not row["allowed_actions"] and not body["journal"]
        step = dict(phase=phase, entry=ENTRY.replace(":id", world.identifier), http=http,
                    actor_type=actors[key]["actor_type"], roles=actors[key]["roles"],
                    view=receipt.refund_view(world.identifier, body))
        if phase in ("initial", "reload"):
            step["navigation"] = "navigate" if phase == "initial" else "reload"
        if phase == "lookup":
            step["keys"] = ["Tab", "Enter"]
        steps.append(step)
    after = counters()
    assert before == after
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", steps=steps, before=before, after=after, started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", read_requests=4, write_requests=0,
                external_requests=0, screenshots={s: receipt.digest(image(width, i)) for i, s in enumerate(IMAGES)})


def artifacts(folder, trace, world):
    write_json(folder / "refund.json", trace)
    write_json(folder / "refund-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(check["screenshots"]):
            (folder / f"refund-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    from fastapi.testclient import TestClient

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("refund")
    write_json(directory / "refund-binding.json", context)
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        app, worlds = run.build_worlds(directory)
        assert worlds.keys() == {"refund"}
        world = worlds["refund"]
        subject = receipt.decode((directory / "refund-subject.json").read_bytes())
        assert subject == dict(id=world.identifier, original_payment_id=world.payment_id, version=6)
        assert world.provider.submit_calls == ["ux4-finance-" + world.identifier]
        with TestClient(app) as client:
            bootstrap = {path: client.get(path).json() for path in ("/health/ready", "/internal/platform/dev-identities")}
            roster = bootstrap["/internal/platform/dev-identities"]
            actors = {row["key"]: row for row in roster["items"]}
            roster["items"] = [dict(actors[k], authorization=k) for k in ("finance-operator", "sales")]
            # Readiness and identity may resolve in either order. An anonymous
            # refusal can never replace an authenticated GET.
            startup = client.get(f"/api/v1/finance/refunds/{world.identifier}/impact")
            assert startup.status_code == 401 and world.identifier not in startup.text and not world.http
            checks = [exercise(client, actors, world, width) for width in receipt.WIDTHS]
        source = world.evidence(context)
        trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                     headed=False, checks=checks, result="PASS")
        assert world.provider.submit_calls == ["ux4-finance-" + world.identifier]
        serialized = json.dumps([trace, source, bootstrap])
        assert "Bearer " not in serialized and world.provider.submit_calls[0] not in serialized
    return context, rows, trace, source, bootstrap


def test_unknown_refund_and_isolation(tmp_path, observations):
    context, rows, trace, world, _ = observations
    assert len(world["http"]) == 12 and len(world["audits"]) == 9
    assert world["before"] == world["after"] and world["before"]["submit_calls"] == 1
    assert world["unchanged"] and world["writes"] == 0
    assert [d["status"] for d in world["denials"]] == [403, 404, 404]
    assert all(d["tenant"] != receipt.TENANT for d in world["denials"][1:])
    artifacts(tmp_path, trace, world)
    report = receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    assert validate(tmp_path, context, rows, [SCREEN], report)["result"] == "PARTIAL"
    assert report["acceptance"] == "NOT_RUN" and report["totals"] == dict(PASS=1, FAIL=0, BLOCKED=0, NOT_RUN=354)
    row, = [r for r in report["cases"] if r["case_id"] == SCREEN]
    assert row["scope"] == "refund_unknown_read" and row["entry"] == ENTRY
    assert len(row["evidence"]) == 2 + len(IMAGES) * len(receipt.WIDTHS)
    assert all(r["result"] == "NOT_RUN" for r in report["cases"] if r["source"].get("flow_id") == "UC-16-C")


@pytest.mark.parametrize("outcome,code", [
    ("partial", 0), ("interaction", 1), ("no world", 2), ("no trace", 2), ("no reload", 2),
    ("failed without state", 2), ("failed without count", 2), ("failed wrong version", 2),
])
def test_refund_cli(tmp_path, monkeypatch, observations, outcome, code):
    context, _, trace, world, _ = deepcopy(observations)
    head = context["product_sha"]
    output = tmp_path / "output"
    args = [str(output), "--case", SCREEN, "--product-sha", head, "--tool-sha", head, "--run-id", "offline"]

    def capture(repo, folder, binding, commands):
        assert binding == context
        commands.update(COMMANDS)
        if outcome == "no reload":
            del trace["checks"][1]["steps"][2]["navigation"]
        if outcome == "interaction" or outcome.startswith("failed "):
            trace["result"] = "FAIL"
            trace["checks"][1].update(result="FAIL", stage="lookup", failure="interaction")
            commands["refund"] = 1
            if outcome == "failed without state":
                del world["before"]["state"]
            elif outcome == "failed without count":
                del world["after"]["submit_calls"]
            elif outcome == "failed wrong version":
                world["after"]["version"] += 1
        artifacts(folder, trace, world)
        if outcome == "no world":
            (folder / "refund-world.json").unlink()
        if outcome == "no trace":
            (folder / "refund.json").unlink()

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
            altered[altered.index(pin) + 1] = "3989e54b3e15bd662c4d34503ac71448c3d51934"
            assert subprocess.run(altered).returncode == 2


@pytest.mark.parametrize("field,value", [
    ("binding.tool_sha", "a" * 40), ("binding.selected", []), ("before", None), ("after", None),
    ("before.state", None), ("after.state", "failed"), ("before.submit_calls", None),
    ("after.submit_calls", None), ("after.submit_calls", 2), ("after.total_submit_calls", 2),
    ("after.key_sha256", "0" * 64), ("after.commands", 0), ("after.outbox", 0),
    ("after.version", 7), ("unchanged", False), ("writes", 1), ("audits", []), ("http", []),
    ("denials", []), ("denials.1.tenant", receipt.TENANT), ("denials.2.status", 200),
    ("denials.0.body.refund", "leak"), ("impact.refund.state", None), ("impact.refund.version", 7),
    ("impact.source.payment_id", receipt.TENANT),
])
def test_refund_authority_required(tmp_path, observations, field, value):
    context, rows, trace, original, _ = observations
    world = deepcopy(original)
    target = world
    *parents, name = field.split(".")
    for key in parents:
        target = target[int(key) if key.isdigit() else key]
    if value is None:
        del target[name]
    else:
        target[name] = value
    artifacts(tmp_path, trace, world)
    with pytest.raises((ValueError, KeyError)):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("fault", [
    "role", "route", "method", "path", "version", "etag", "payment", "id", "state", "action", "replay",
    "lookup", "link", "keyboard", "resubmit", "warning", "leak", "denial", "extra read", "write", "external",
    "missing picture", "reused picture", "stale", "extra submit", "boolean", "navigation",
])
def test_refund_rejects_even_rehashed_exchange(tmp_path, observations, fault):
    context, rows, trace, world, _ = deepcopy(observations)
    check = trace["checks"][0]
    initial, lookup, reload, denied = check["steps"]
    http = reload["http"]
    row = http["body"]["refund"]
    if fault == "role":
        reload["roles"] = ["finance_checker"]
    elif fault == "route":
        reload["entry"] = ENTRY
    elif fault == "navigation":
        reload["navigation"] = "navigate"
    elif fault == "method":
        http["method"] = "POST"
    elif fault == "path":
        http["path"] += "/execution"
    elif fault == "version":
        row["version"] += 1
    elif fault == "etag":
        http["etag"] = '"5"'
    elif fault == "payment":
        row["original_payment_id"] = receipt.TENANT
    elif fault == "id":
        row["id"] = receipt.TENANT
    elif fault == "state":
        row["state"] = "failed"
    elif fault == "action":
        row["allowed_actions"].append("execute_refund")
    elif fault == "replay":
        http["correlation"] = world["http"][2]["correlation"] = initial["http"]["correlation"]
    elif fault == "lookup":
        lookup["view"]["buttons"].pop()
    elif fault == "link":
        lookup["view"]["links"] = []
    elif fault == "keyboard":
        lookup["keys"] = []
    elif fault == "resubmit":
        initial["view"]["buttons"].append(["向 PSP 送出已核准退款", False])
    elif fault == "warning":
        initial["view"]["unknown"] = []
    elif fault == "leak":
        denied["view"]["fields"] = [row["original_payment_id"]]
    elif fault == "denial":
        denied["http"]["body"]["refund"] = row
    elif fault == "extra read":
        check["read_requests"] += 1
    elif fault == "write":
        check["write_requests"] = 1
    elif fault == "external":
        check["external_requests"] = 1
    elif fault == "missing picture":
        del check["screenshots"]["reload"]
    elif fault == "reused picture":
        check["screenshots"]["lookup"] = check["screenshots"]["initial"]
    elif fault == "stale":
        world["http"][0]["at"] = row["created_at"]
    else:
        for side in ("before", "after"):
            world[side]["submit_calls"] = True if fault == "boolean" else 2
    for item, step in zip(world["http"], check["steps"]):
        item["sha256"] = receipt.canonical(step["http"])
    artifacts(tmp_path, trace, world)
    if fault == "reused picture":
        (tmp_path / "refund-lookup-1280.png").write_bytes(image(1280, 0))
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


def test_mounted_refund_app(observations):
    """Build the App in memory and replay the exact same-origin reads at the fetch boundary."""
    _, _, trace, world, bootstrap = observations
    script = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { readRefund, assertRefund } from "./tests/e2e/ux5_uat/refund.mjs";
const { steps, subject, bootstrap } = JSON.parse(readFileSync(0, "utf8"));
const root = resolve("apps/admin");
const require = createRequire(resolve(root, "package.json"));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { output } = await build({ root, configFile: false, logLevel: "error", build: { write: false } });
const script = output.find(file => file.isEntry).code;
const [initial, lookup, reload, denied] = steps;
for (const pair of [[initial, lookup], [reload, denied]]) {
  const { window } = new JSDOM('<div id="root"></div>', { url: "https://example.invalid" + initial.entry,
    runScripts: "outside-only", pretendToBeVisual: true });
  const { document } = window;
  const requests = [...pair], errors = [];
  window.fetch = async (path, init = {}) => {
    if (Object.hasOwn(bootstrap, path)) return Response.json(bootstrap[path]);
    const item = requests.shift()?.http;
    if (!item || item.path !== path || init.method !== "GET" || init.credentials !== "same-origin" ||
        init.body || new Headers(init.headers).get("authorization") !== item.actor) {
      errors.push(path);
      throw Error("unexpected request");
    }
    // Hold the second response until React commits the loading state. A synchronous
    // fetch stub can batch both updates and reuse the old StatePanel node.
    if (item === lookup.http) {
      for (let i = 0; i < 100 && !screen().querySelector('[data-state="loading"]'); i++) await delay(10);
      if (!screen().querySelector('[data-state="loading"]')) errors.push("lookup did not reload");
    }
    const headers = { "X-Correlation-Id": item.correlation };
    if (item.etag) headers.ETag = item.etag;
    return Response.json(item.body, { status: item.status, headers });
  };
  const screen = () => document.querySelector(".screen");
  async function observe(step, prior) {
    const selector = step === denied ? '[role="alert"]' : '[data-state="unknown"]';
    for (let i = 0; i < 200; i++) {
      assert.deepEqual(errors, []);
      const target = screen()?.querySelector(selector);
      if (target && target !== prior && !requests.includes(step)) {
        assert.equal(window.location.href.slice(window.location.origin.length), step.entry);
        const view = readRefund(screen());
        assert.deepEqual(view, step.view);
        if (step === denied) {
          assert.ok(!screen().textContent.includes(subject.original_payment_id));
          assert.equal(screen().querySelector("dl,table,[data-state=unknown]"), null);
        } else {
          assertRefund(subject, step.http, view);
          assert.throws(() => assertRefund({ ...subject, version: subject.version + 1 }, step.http, view),
            assert.AssertionError);
        }
        return target;
      }
      await delay(10);
    }
    assert.fail("missing " + step.phase);
  }
  try {
    window.eval(script);
    const panel = await observe(pair[0]);
    if (pair[1] === lookup) {
      panel.querySelector("button").click();
    } else {
      const identity = document.querySelector(".identity select");
      identity.value = "sales";
      identity.dispatchEvent(new window.Event("change", { bubbles: true }));
    }
    await observe(pair[1], panel);
    assert.deepEqual(errors, []);
    assert.equal(requests.length, 0);
  } finally {
    window.close();
  }
}
"""
    data = dict(steps=trace["checks"][0]["steps"], subject=world["before"], bootstrap=bootstrap)
    subprocess.run(["node", "--input-type=module", "--eval", script], input=json.dumps(data), text=True,
                   cwd=receipt.ROOT, check=True, timeout=90, env=run.environment())
