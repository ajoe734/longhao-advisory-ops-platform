"""S15.2 socket-free API and App replay. Offline samples cannot grant browser credit."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from functools import cache
import json
import os
import socket
import subprocess
from unittest.mock import patch
from urllib.parse import urlencode

from fastapi.testclient import TestClient
import pytest

import receipt
import run
from test_receipt import png, validate, write_json

SCREEN = "S15.2"
ENTRY = "/admin/?as=finance-operator#/finance/revenue"
PHASES = ("list", "calculated", "posted", "denied", "denied_detail")
COMMANDS = dict.fromkeys((*receipt.SETUP, "revenue"), 0)
image = cache(png)


def exercise(client, actors, width):
    def get(actor, path):
        return client.get(path, headers={"Authorization": actors[actor]["authorization"]})

    def counters():
        status = get("platform-admin", "/internal/platform/world").json()
        return dict(outbox=len(get("platform-admin", "/internal/platform/outbox").json()["items"]),
                    assets=len(status["assets"]), relayed_events=status["relayed_events"],
                    pending_retries=len(status["pending_retries"]))

    def read(path, key="finance-operator"):
        response = get(key, "/api/v1/" + path)
        assert response.status_code == (403 if key == "sales" else 200)
        return dict(actor=key, actor_id=actors[key]["actor_id"], method=response.request.method,
                    path=response.request.url.raw_path.decode(), status=response.status_code,
                    etag=response.headers.get("etag"), correlation=response.headers["x-correlation-id"],
                    body=response.json())

    steps = []

    def step(phase, http, keys):
        actor = actors[http[0]["actor"]]
        steps.append(dict(phase=phase, http=http, roles=actor["roles"], actor_type=actor["actor_type"], keys=keys))

    before = counters()
    started = datetime.now(UTC)
    first = started.astimezone(timezone(timedelta(hours=8))).date().replace(day=1)
    query = urlencode(dict(period_start=first, period_end=(first + timedelta(days=31)).replace(day=1),
                           mode="module_data"))
    metrics = "analytics/metrics?" + query
    base = "finance/revenue-runs"
    listing = base + "?limit=30"
    overview = read(metrics)
    page = read(listing)
    economics = read("analytics/service-economics?" + query + "&" +
                     urlencode(dict(as_of=overview["body"]["period"]["as_of"])))
    step("list", [page, overview, economics], [])
    rows = page["body"]["items"]
    assert len(rows) == 2 and page["body"]["next_cursor"] is None
    for phase in ("calculated", "posted"):
        row, = [r for r in rows if r["state"] == phase]
        path = base + "/" + row["id"]
        detail = read(path)
        assert detail["body"] == row and detail["etag"] == f'"{row["version"]}"'
        step(phase, [detail], ["Tab"] * (1 + rows.index(row)) + ["Enter"])
    assert row["recognized_untaxed_total"] == dict(amount="34285.71", currency="TWD")
    assert row["deferred_remaining"] == dict(amount="1714.29", currency="TWD")
    assert row["entry_count"] == len(row["journal_ids"]) == 1
    step("denied", [read(listing, "sales"), read(metrics, "sales")], [])
    step("denied_detail", [read(path, "sales")], ["Enter"])
    for refusal in steps[-2:]:
        for item in refusal["http"]:
            assert item["etag"] is None and row["id"] not in json.dumps(item["body"])
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", steps=steps, before=before, after=counters(), started=started.isoformat(),
                finished=datetime.now(UTC).isoformat(), result="PASS", failures=[], read_requests=8,
                write_requests=0, external_requests=0,
                screenshots={s: receipt.digest(image(width, i)) for i, s in enumerate(PHASES)})


def artifacts(folder, trace, world):
    write_json(folder / "revenue.json", trace)
    write_json(folder / "revenue-world.json", world)
    for check in trace["checks"]:
        for i, phase in enumerate(PHASES):
            (folder / f"revenue-{phase}-{check['width']}.png").write_bytes(image(check["width"], i))


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("revenue")
    write_json(directory / "revenue-binding.json", context)
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        app, worlds = run.build_worlds(directory)
        assert worlds == {"revenue": app}
        with TestClient(app) as client:
            bootstrap = {p: client.get(p).json() for p in ("/health/ready", "/internal/platform/dev-identities")}
            roster = bootstrap["/internal/platform/dev-identities"]
            actors = {row["key"]: row for row in roster["items"]}
            roster["items"] = [dict(actors[k], authorization=k) for k in ("finance-operator", "sales")]
            checks = [exercise(client, actors, width) for width in receipt.WIDTHS]
            world = deepcopy(app.evidence(context))
            trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                         headed=False, checks=checks, result="PASS")
            assert "Bearer " not in json.dumps([trace, world, bootstrap])
            # Follow the valid reads with real boundary violations in the same disposable App.
            assert client.post("/api/v1/finance/revenue-runs", json={}).status_code == 405
            attempted = deepcopy(app.evidence(context))
            client.get("/api/v1/finance/revenue-runs?limit=30",
                       headers={"Authorization": actors["finance-operator"]["authorization"]}).raise_for_status()
            extra = app.evidence(context)
    return context, rows, trace, world, bootstrap, attempted, extra


def test_ledger_and_http_boundary(observations):
    context, _, trace, world, _, attempted, extra = observations
    assert len(world["http"]) == 24 and len(world["audits"]) == 9
    assert world["before"] == world["after"] and world["unchanged"] and world["writes"] == 0
    assert world["denials"][0]["status"] == 404 and world["denials"][0]["tenant"] != receipt.TENANT
    assert attempted["writes"] == 1 and attempted["unchanged"]
    assert len(extra["http"]) == 25 and len(extra["audits"]) == 10
    assert all(c["before"] == c["after"] for c in trace["checks"])


def replay(trace, bootstrap):
    """Execute the built React App. Replace fetch only, using the recorded TestClient responses."""
    script = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { readRevenue, matchesRevenue, allowRequest } from "./tests/e2e/ux5_uat/revenue.mjs";
const { trace, bootstrap } = JSON.parse(readFileSync(0, "utf8"));
const root = resolve("apps/admin");
const require = createRequire(resolve(root, "package.json"));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { output } = await build({ root, configFile: false, logLevel: "error", build: { write: false } });
const script = output.find(file => file.isEntry).code;
const origin = "https://example.invalid";
const views = [];
for (const check of trace.checks) {
  const { window } = new JSDOM('<div id="root"></div>', { url: origin + trace.entry,
    runScripts: "outside-only", pretendToBeVisual: true });
  const { document } = window;
  const screen = () => document.querySelector(".screen");
  const panel = () => screen()?.querySelector(":scope > section.panel:not(.analytics)");
  const errors = [], problems = [], samples = [];
  const requests = { steps: [], write_requests: 0, external_requests: 0, read_requests: 0 };
  let pending = [];
  window.fetch = async (path, init = {}) => {
    const request = { method: () => init.method ?? "GET", url: () => origin + path };
    if (!allowRequest(request, origin, trace.entry, requests)) errors.push(path);
    if (Object.hasOwn(bootstrap, path)) return Response.json(bootstrap[path]);
    const index = pending.findIndex(r => r.path === path);
    const item = pending[index];
    if (!item || request.method() !== "GET" || init.body ||
        new Headers(init.headers).get("authorization") !== item.actor ||
        (path.includes("/finance/") ? init.credentials !== "same-origin" : init.cache !== "no-store")) {
      errors.push(path);
      throw Error("unexpected request");
    }
    pending.splice(index, 1);
    const headers = { "X-Correlation-Id": item.correlation };
    if (item.etag) headers.ETag = item.etag;
    return Response.json(item.body, { status: item.status, headers });
  };
  const rows = check.steps[0].http[0].body.items;
  const posted = rows.find(r => r.state === "posted");
  try {
    for (const step of check.steps) {
      const { phase, http } = step;
      const denied = phase.startsWith("denied");
      const row = rows.find(r => r.state === phase);
      const lookup = phase === "denied_detail" ? posted.id : "";
      const previous = screen();
      pending = [...http];
      if (phase === "list") window.eval(script);
      if (row) {
        // jsdom does not provide trusted keys. Check control order and invoke the real handler.
        const controls = [...panel().querySelectorAll("button")];
        const button = controls[1 + step.keys.filter(k => k === "Tab").length];
        assert.equal(controls[1].textContent, "重新整理");
        assert.equal(button.textContent, row.period_start + " 至 " + row.period_end);
        button.focus();
        assert.equal(document.activeElement, button);
        button.click();
      }
      if (phase === "denied") {
        const identity = document.querySelector(".identity select");
        identity.value = "sales";
        identity.dispatchEvent(new window.Event("change", { bubbles: true }));
      }
      if (lookup) {
        panel().querySelector("input[name=id]").value = lookup;
        panel().querySelector("form").requestSubmit();
      }
      if (denied) problems.push(http[0].body);
      for (let i = 0; i < 200; i++) {
        assert.deepEqual(errors, []);
        if (!pending.length && panel() && (denied ?
            panel().querySelectorAll("[role=alert]").length === problems.length &&
            screen().querySelector(".analytics [role=alert]") :
            screen().querySelector(".analytics-economics") && panel().querySelectorAll("li").length === 2 &&
            (!row || panel().querySelector("h3")?.textContent === "批次 " + row.id))) break;
        await delay(10);
      }
      assert.deepEqual(errors, []);
      assert.equal(pending.length, 0);
      assert.equal(window.location.href, origin + trace.entry);
      assert.equal(document.querySelector(".identity select").value, http[0].actor);
      if (phase === "denied") assert.ok(!previous.isConnected);
      const view = readRevenue(screen(), denied);
      assert.ok(matchesRevenue(view, denied ? [] : rows, row, problems, lookup), JSON.stringify(view));
      samples.push(view);
      requests.steps.push(step);
      if (phase === "posted") {
        const forged = { ...row, deferred_remaining: { amount: "1714.290001", currency: "TWD" } };
        assert.ok(!matchesRevenue(view, rows, forged, problems, lookup));
      }
      if (denied) {
        const stale = document.createElement("span");
        stale.hidden = true;
        stale.textContent = posted.journal_ids[0];
        screen().append(stale);
        assert.ok(!matchesRevenue(readRevenue(screen(), true), [], null, problems, lookup));
        stale.remove();
      }
    }
    await delay(20);
    assert.deepEqual(errors, []);
    assert.equal(requests.read_requests, 8);
    assert.equal(requests.write_requests + requests.external_requests, 0);
    views.push(samples);
  } finally {
    window.close();
  }
}
process.stdout.write(JSON.stringify(views));
"""
    result = subprocess.run(["node", "--input-type=module", "--eval", script],
                            input=json.dumps(dict(trace=trace, bootstrap=bootstrap)), text=True,
                            cwd=receipt.ROOT, stdout=subprocess.PIPE, check=True, timeout=90, env=run.environment())
    return receipt.decode(result.stdout)


@pytest.fixture(scope="module")
def mounted(observations):
    context, rows, trace, world, bootstrap, *_ = observations
    trace = deepcopy(trace)
    for check, views in zip(trace["checks"], replay(trace, bootstrap), strict=True):
        for step, view in zip(check["steps"], views, strict=True):
            step["view"] = view
    return context, rows, trace, world


def test_mounted_app_and_receipt(tmp_path, mounted):
    context, rows, trace, world = mounted
    assert not receipt.revenue_observations(world, context, trace["checks"])
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError, match="offline samples"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    write_json(tmp_path / "revenue.json", dict(trace, os_version="test"))
    with pytest.raises(ValueError, match="expected browser screenshot"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    report = receipt.report(tmp_path, context, rows, [SCREEN], {}, "browser NOT_RUN")
    assert validate(tmp_path, context, rows, [SCREEN], report)["exit_code"] == 2
    assert report["acceptance"] == "NOT_RUN" and report["totals"] == dict(PASS=0, FAIL=0, BLOCKED=1, NOT_RUN=354)
    row, = [r for r in report["cases"] if r["case_id"] == SCREEN]
    assert row["scope"] == "revenue_batch_read" and row["entry"] == ENTRY
    assert row["executed"] == row["skipped"] == 0 and not row["evidence"]
    row.update(skipped=1)
    with pytest.raises(ValueError, match="receipt differs"):
        validate(tmp_path, context, rows, [SCREEN], report)
