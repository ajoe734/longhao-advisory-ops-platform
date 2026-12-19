"""S08.1. Real synthetic API and mounted App. No server, browser or acceptance credit."""
from contextlib import contextmanager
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

SCREEN = "S08.1"
ENTRY = "/admin/?as=service-agent#/publications/synthetic-id"
IMAGES = ("publication", "deliveries", "receipt", "denied", "failed", "retry")
COMMANDS = dict.fromkeys((*receipt.SETUP, "delivery"), 0)
image = cache(png)


def exercise(client, actors, world, width):
    """Execute the five App GETs. The failed transport, keys, display and PNGs are format examples here."""
    def get(key, path):
        return client.get(path, headers={"Authorization": actors[key]["authorization"]})

    def counters():
        status = get("platform-admin", "/internal/platform/world").json()
        assert status["tenant_id"] == receipt.TENANT
        return dict(outbox=len(get("platform-admin", "/internal/platform/outbox").json()["items"]),
                    assets=len(status["assets"]), pending_retries=len(status["pending_retries"]),
                    relayed_events=status["relayed_events"])

    pub, row = world.publication, world.delivery
    before = counters()
    started = datetime.now(UTC).isoformat()
    steps = []
    for phase in IMAGES:
        key = "sales" if phase == "denied" else "service-agent"
        actor = actors[key]
        assert actor["actor_type"] == "human" and actor["roles"] == [key.replace("-", "_")]
        path = {"publication": "/api/v1/publications?limit=50", "receipt": "/api/v1/publications/" + pub["id"]}.get(
            phase, "/api/v1/deliveries?limit=50")
        http = dict(actor=key, actor_id=actor["actor_id"], path=path, method="GET")
        route = ENTRY if phase == "publication" else "/admin/?as=service-agent#/deliveries?publication=" + pub["id"]
        step = dict(phase=phase, entry=route, http=http, actor_type=actor["actor_type"], roles=actor["roles"])
        problem = None
        if phase == "failed":
            http.update(transport="aborted")
        else:
            response = get(key, path)
            body = response.json()
            http.update(status=response.status_code, etag=response.headers.get("etag"), body=body,
                        correlation=response.headers["x-correlation-id"])
            if phase == "denied":
                assert response.status_code == 403 and body["code"] == "forbidden"
                assert row["id"] not in response.text and row["customer_id"] not in response.text
                problem = body["correlation_id"]
            else:
                assert response.status_code == 200
                if phase == "receipt":
                    assert body == pub and http["etag"] == '"1"'
                else:
                    assert body["items"] == [pub if phase == "publication" else row]
        if phase == "deliveries":
            step.update(traversal="Tab", key="Enter")
        elif phase in ("denied", "failed"):
            step.update(cleared=True)
        else:
            step.update(key="Enter")
        step.update(view=receipt.delivery_view(phase, pub, row, problem))
        steps.append(step)
    after = counters()
    assert before == after
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", steps=steps, before=before, after=after, started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", read_requests=6, write_requests=0, external_requests=0,
                screenshots={s: receipt.digest(image(width, i)) for i, s in enumerate(IMAGES)})


def artifacts(folder, trace, world=None):
    write_json(folder / "delivery.json", trace)
    if world is not None:
        write_json(folder / "delivery-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(check["screenshots"]):
            (folder / f"delivery-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    from fastapi.testclient import TestClient

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("delivery")
    write_json(directory / "delivery-binding.json", context)
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        app, worlds = run.build_worlds(directory)
        assert worlds.keys() == {"delivery"}
        world = worlds["delivery"]
        with TestClient(app) as client:
            bootstrap = {path: client.get(path).json() for path in ("/health/ready", "/internal/platform/dev-identities")}
            roster = bootstrap["/internal/platform/dev-identities"]
            assert roster["tenant_id"] == receipt.TENANT
            actors = {row["key"]: row for row in roster["items"]}
            roster["items"] = [dict(actors[k], authorization=k) for k in ("service-agent", "sales")]
            checks = [exercise(client, actors, world, width) for width in receipt.WIDTHS]
        source = world.evidence(context)
        trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                     headed=False, checks=checks, result="PASS")
        serialized = json.dumps([trace, source, bootstrap])
        assert all(a["authorization"] not in serialized for a in actors.values())
    return context, rows, trace, source, bootstrap


def test_delivery_read_boundary(tmp_path, observations):
    context, rows, trace, world, _ = observations
    assert len(world["http"]) == 5 * len(receipt.WIDTHS)
    assert world["before"] == world["after"] and world["unchanged"] and world["writes"] == 0
    assert {m: len(a) for m, a in world["audits"].items()} == {"M08": 6, "M09": 6}
    assert world["delivery"]["version"] == 3 and world["delivery"]["receipts"][0]["applied"] is True
    artifacts(tmp_path, trace, world)
    report = receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    assert validate(tmp_path, context, rows, [SCREEN], report)["result"] == "PARTIAL"
    assert report["totals"] == dict(PASS=1, FAIL=0, BLOCKED=0, NOT_RUN=354)
    row, = [r for r in report["cases"] if r["case_id"] == SCREEN]
    assert row["test_id"] == "delivery.mjs::delivery" and row["entry"] == ENTRY
    assert row["scope"] == "publication_member_receipt_read"
    assert row["executed"] == 1 and row["skipped"] == 0
    assert len(row["evidence"]) == 2 + len(IMAGES) * len(receipt.WIDTHS)
    assert report["acceptance"] == "NOT_RUN"


def test_mounted_delivery_app(observations):
    """Build the production entry in memory. Substitute only fetch and a transport interruption."""
    _, _, trace, _, bootstrap = observations
    script = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { readDelivery, assertDelivery } from "./tests/e2e/ux5_uat/delivery.mjs";
const { entry, steps, bootstrap } = JSON.parse(readFileSync(0, "utf8"));
const root = resolve("apps/admin");
const require = createRequire(resolve(root, "package.json"));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { output } = await build({ root, configFile: false, logLevel: "error", build: { write: false } });
const script = output.find(file => file.isEntry).code;
const [first, work, detail, denied, failed, retry] = steps;
const [pub] = first.http.body.items;
const [row] = work.http.body.items;
for (const fault of ["none", "publication", "tenant", "version"]) {
  const { window } = new JSDOM('<div id="root"></div>', { url: "https://example.invalid" + entry,
    runScripts: "outside-only", pretendToBeVisual: true });
  const { document } = window;
  const errors = [];
  const requests = structuredClone(steps.slice(0, fault === "none" ? 6 : fault === "publication" ? 2 : 3));
  if (fault === "publication") requests[1].http.body.items[0].publication_id = row.id;
  if (fault === "tenant") requests[2].http.body.tenant_id = row.id;
  if (fault === "version") requests[2].http.body.version++;
  const original = requests[2]?.http;
  window.fetch = async (path, init = {}) => {
    if (Object.hasOwn(bootstrap, path)) return Response.json(bootstrap[path]);
    const item = requests.shift()?.http;
    if (!item || item.path !== path || (init.method ?? "GET") !== item.method ||
        new Headers(init.headers).get("authorization") !== item.actor || init.credentials !== "same-origin" ||
        (path.includes("/deliveries") && init.cache !== "no-store")) {
      errors.push(path);
      throw Error("unexpected request");
    }
    if (item.transport === "aborted") throw new TypeError("synthetic network failure");
    const headers = { "X-Correlation-Id": item.correlation };
    if (item.etag) headers.ETag = item.etag;
    return Response.json(item.body, { status: item.status, headers });
  };
  const screen = () => document.querySelector(".screen");
  const find = selector => screen()?.querySelector(selector);
  const button = label => [...screen().querySelectorAll("button")].find(b => b.textContent.trim() === label);
  async function until(predicate) {
    for (let i = 0; i < 200; i++) {
      assert.deepEqual(errors, []);
      if (predicate()) return;
      await delay(10);
    }
    assert.fail(screen()?.textContent ?? "no screen");
  }
  function check(step) {
    assert.equal(window.location.href.slice(window.location.origin.length), step.entry);
    const view = readDelivery(screen(), step.phase);
    assert.deepEqual(view, step.view);
    return view;
  }
  function select(key) {
    const identity = document.querySelector(".identity select");
    identity.value = key;
    identity.dispatchEvent(new window.Event("change", { bubbles: true }));
  }
  try {
    window.eval(script);
    await until(() => find(".m08-table summary"));
    find("summary").click();
    check(first);
    button("追蹤逐會員交付").click();
    if (fault === "publication") {
      await until(() => find('[data-state="empty"]'));
      assert.equal(find("tbody, article"), null);
      assert.ok(!screen().textContent.includes(row.customer_id));
      continue;
    }
    await until(() => find(".m09-table-scroll button"));
    check(work);
    button("查看原始回執與對帳").click();
    await until(() => find("article") && !requests.some(step => step.phase === "receipt"));
    if (fault === "tenant") {
      await delay(30);
      assert.ok(screen().textContent.includes("報告版本 未提供"));
      assert.ok(!screen().textContent.includes(pub.report_version_id));
      assert.throws(() => assertDelivery(pub, row, detail.http, readDelivery(screen(), "receipt")), assert.AssertionError);
      continue;
    }
    await until(() => screen().textContent.includes(pub.report_version_id));
    const view = check(detail);
    if (fault === "version") {
      assert.throws(() => assertDelivery(pub, row, original, view), assert.AssertionError);
      continue;
    }
    assertDelivery(pub, row, detail.http, view);
    for (const step of [denied, failed]) {
      select(step.http.actor);
      await until(() => find('[data-state="' + step.phase + '"]'));
      check(step);
      for (const value of [row.customer_id, row.id, row.content_sha256, row.receipts[0].id, pub.report_version_id]) {
        assert.ok(!screen().textContent.includes(value));
      }
    }
    button("重新載入").click();
    await until(() => find(".m09-table-scroll button"));
    const input = find(".panel input");
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, row.customer_id.slice(0, 8));
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
    await delay(10);
    check(retry);
  } finally {
    window.close();
    assert.deepEqual(errors, []);
    assert.equal(requests.length, 0);
  }
}
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=receipt.ROOT,
                            input=json.dumps(dict(entry=ENTRY, steps=trace["checks"][0]["steps"], bootstrap=bootstrap)),
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stderr[-4000:]


@pytest.mark.parametrize("phase", IMAGES)
@pytest.mark.parametrize("missing", ["step", "png"])
def test_required_delivery_observations(tmp_path, observations, phase, missing):
    context, rows, trace, world, _ = observations
    trace = deepcopy(trace)
    if missing == "step":
        trace["checks"][1]["steps"].pop(IMAGES.index(phase))
    artifacts(tmp_path, trace, world)
    if missing == "png":
        (tmp_path / f"delivery-{phase}-1600.png").unlink()
    with pytest.raises(ValueError, match="missing"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("fault", [
    "product", "tool", "run", "selection", "entry", "width", "no checks", "no steps", "skip", "keyboard", "enter",
    "no rows", "no receipt", "unknown delivery", "publication version", "delivery version", "ETag", "report",
    "tenant", "customer", "channel", "publication", "delivery", "entitlement", "content", "event", "asset",
    "unapplied", "callback hash", "callback time", "empty content", "empty identity", "service identity", "role",
    "wrong actor", "method", "path", "stale", "extra read", "missing read", "replay", "hash", "write", "external",
    "browser read", "browser write",
    "commands", "outbox", "repository", "counter", "audit", "denied", "reference", "leak", "retry", "transport",
    "snapshot", "masked", "member", "digest", "callback", "enabled", "retry row", "duplicate png", "truncated png",
])
def test_reject_mixed_or_incomplete_delivery(tmp_path, observations, fault):
    context, rows, trace, world, _ = observations
    trace, world = deepcopy(trace), deepcopy(world)
    check = trace["checks"][0]
    first, work, detail, denied, failed, retry = check["steps"]
    pub = first["http"]["body"]["items"][0]
    row = work["http"]["body"]["items"][0]
    event = row["receipts"][0]
    other = pub["signature_id"]
    if fault in ("product", "tool"):
        world["binding"][fault + "_sha"] = "1" * 40
    elif fault == "run":
        trace["binding"]["run_id"] = "other"
    elif fault == "selection":
        world["binding"]["selected"] = ["S08.2"]
    elif fault == "entry":
        work["entry"] = ENTRY
    elif fault == "width":
        check["width"] = 1440
    elif fault == "no checks":
        trace["checks"] = []
    elif fault == "no steps":
        check["steps"] = []
    elif fault == "skip":
        detail["skipped"] = 1
    elif fault == "keyboard":
        del work["traversal"]
    elif fault == "enter":
        del detail["key"]
    elif fault == "no rows":
        work["http"]["body"]["items"] = []
    elif fault == "no receipt":
        row["receipts"] = []
    elif fault == "unknown delivery":
        row["state"] = "unknown"
    elif fault == "publication version":
        pub["version"] += 1
    elif fault == "delivery version":
        row["version"] += 1
    elif fault == "ETag":
        detail["http"]["etag"] = '"2"'
    elif fault == "report":
        detail["http"]["body"]["report_version_id"] = other
    elif fault in ("tenant", "customer", "publication", "entitlement"):
        row[fault + "_id"] = other
    elif fault == "channel":
        row["channel"] = "sms"
    elif fault == "delivery":
        row["id"] = other
    elif fault == "content":
        row["content_sha256"] = "e" * 64
    elif fault in ("event", "asset"):
        event[fault + "_id"] = other
    elif fault == "unapplied":
        event["applied"] = False
    elif fault == "callback hash":
        world["delivery"]["receipts"][0]["sha256"] = "b" * 64
    elif fault == "callback time":
        event["occurred_at"] = row["accepted_at"]
    elif fault == "empty content":
        world["delivery"]["content_sha256"] = ""
    elif fault == "empty identity":
        first["http"]["actor_id"] = ""
    elif fault == "service identity":
        detail["actor_type"] = "service"
    elif fault == "role":
        denied["roles"] = ["service_agent"]
    elif fault == "wrong actor":
        denied["http"]["actor_id"] = receipt.SERVICE_AGENT
    elif fault == "method":
        work["http"]["method"] = "POST"
    elif fault == "path":
        detail["http"]["path"] = "/api/v1/publications/" + other
    elif fault == "stale":
        world["http"][1]["at"] = row["accepted_at"]
    elif fault == "extra read":
        world["http"].append(world["http"][0])
    elif fault == "missing read":
        world["http"].pop()
    elif fault == "replay":
        retry["http"] = deepcopy(work["http"])
        world["http"][4]["correlation"] = work["http"]["correlation"]
    elif fault == "hash":
        world["http"][0]["sha256"] = "b" * 64
    elif fault == "write":
        world["writes"] = 1
    elif fault == "browser read":
        check["read_requests"] += 1
    elif fault == "browser write":
        check["write_requests"] = 1
    elif fault == "external":
        check["external_requests"] = 1
    elif fault in ("commands", "outbox"):
        world["after"]["M09"][fault] += 1
    elif fault == "repository":
        world["unchanged"] = False
    elif fault == "counter":
        check["after"]["assets"] += 1
    elif fault == "audit":
        world["audits"]["M08"].pop()
    elif fault == "denied":
        denied["http"]["status"] = 200
    elif fault == "reference":
        denied["view"]["alert"][1] = "請洽授權人員接手。參考代碼：" + denied["http"]["correlation"]
    elif fault == "leak":
        denied["view"]["records"] = 1
    elif fault == "retry":
        failed["view"]["alert"].pop()
    elif fault == "transport":
        failed["http"]["status"] = 200
    elif fault == "snapshot":
        first["view"]["snapshot"].pop()
    elif fault == "masked":
        work["view"]["table"][1] = row["customer_id"]
    elif fault == "member":
        detail["view"]["header"][1] = "會員" + other
    elif fault == "digest":
        detail["view"]["header"][3] += "a"
    elif fault == "callback":
        detail["view"]["receipts"] = []
    elif fault == "enabled":
        detail["view"]["actions"][0][1] = False
    elif fault == "retry row":
        retry["view"]["selected"] = "true"
    elif fault == "duplicate png":
        check["screenshots"]["receipt"] = check["screenshots"]["publication"]
    else:
        assert fault == "truncated png"

    # Even with a matching ASGI digest, a different subject, version or denial must fail.
    if fault != "hash":
        for original, step in zip(world["http"], (first, work, detail, denied, retry)):
            original["sha256"] = receipt.canonical(step["http"])
    artifacts(tmp_path, trace, world)
    if fault == "duplicate png":
        (tmp_path / "delivery-receipt-1280.png").write_bytes(image(1280, 0))
    if fault == "truncated png":
        (tmp_path / "delivery-denied-1440.png").write_bytes(image(1440, 3)[:-5])
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("outcome", ["partial", "failure", "missing"])
def test_delivery_dispatch_and_cli(tmp_path, monkeypatch, observations, outcome):
    context, _, original, world, _ = observations
    head = context["tool_sha"]
    output = tmp_path / "output"
    args = [str(output), "--product-sha", head, "--tool-sha", head, "--run-id", "offline", "--case", SCREEN]
    invoke = subprocess.run

    @contextmanager
    def fixture(repo, env, commands):
        assert receipt.decode((repo / "delivery-binding.json").read_bytes()) == context
        assert list(repo.glob("*-binding.json")) == [repo / "delivery-binding.json"]
        yield "offline"
        if outcome != "missing":
            write_json(repo / "delivery-world.json", world)
        commands["fixture"] = 0

    def dispatch(command, **kwargs):
        if command[0] != "node":
            return invoke(command, **kwargs)
        assert command == ["node", receipt.HERE / "delivery.mjs", "offline", output]
        assert receipt.decode(kwargs["input"]) == dict(binding=context, entry=ENTRY, widths=receipt.WIDTHS)
        trace = deepcopy(original)
        if outcome == "failure":
            trace["result"] = "FAIL"
            trace["checks"][1].update(result="FAIL", stage="receipt", failure="interaction",
                                      screenshots={"failure": receipt.digest(image(1440, 0))})
        artifacts(output, trace)
        return subprocess.CompletedProcess(command, int(outcome == "failure"))

    monkeypatch.setattr(run, "prepare", lambda repo, ctx, log, env: log.update(dict.fromkeys(receipt.SETUP[:-1], 0)))
    monkeypatch.setattr(run, "fixture", fixture)
    monkeypatch.setattr(subprocess, "run", dispatch)
    monkeypatch.setattr(sys, "argv", ["run.py", *args])
    code = {"partial": 0, "failure": 1, "missing": 2}[outcome]
    assert run.main() == code
    raw = receipt.artifact(output, "receipt.json")
    report = receipt.decode(raw)
    row, = [r for r in report["cases"] if r["case_id"] == SCREEN]
    assert row["result"] == ("PASS", "FAIL", "BLOCKED")[code]
    assert row["executed"] == int(code < 2) and row["skipped"] == 0
    assert report["acceptance"] == "NOT_RUN" and report["coverage"] == "PARTIAL"
    verify = [sys.executable, receipt.HERE / "receipt.py", *args, "--receipt-sha256", receipt.digest(raw)]
    assert invoke(verify).returncode == code
    if code == 1:
        assert row["reason"] == "1440 receipt interaction" and "delivery-failure-1440.png" in row["evidence"]
    if code == 0:
        assert invoke([*verify, "--require-full"]).returncode == 2
        for pin in ("--product-sha", "--tool-sha", "--run-id"):
            altered = list(verify)
            altered[altered.index(pin) + 1] = "3137bf86fe9c2a0fbc70dc7673d7ee287bad00d6"
            assert invoke(altered).returncode == 2
        (output / "delivery-denied-1600.png").unlink()
        assert invoke(verify).returncode == 2
