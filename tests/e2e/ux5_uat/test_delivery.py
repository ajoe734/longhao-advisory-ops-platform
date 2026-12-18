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
            step.update(keys=["Tab", "Enter"])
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
                finished=datetime.now(UTC).isoformat(), result="PASS", write_requests=0, external_requests=0,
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
      const changed = { ...detail.http, body: { ...pub, version: pub.version + 1 } };
      assert.throws(() => assertDelivery(pub, row, changed, view), assert.AssertionError);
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
