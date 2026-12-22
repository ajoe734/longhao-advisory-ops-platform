"""Offline S18.3. Only the authorized capture CLI can produce browser evidence."""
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


SCREEN = "S18.3"
PROBE = receipt.PROBES[SCREEN]
COMMANDS = dict.fromkeys((*receipt.SETUP, "compliance"), 0)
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
    for i, resource in enumerate(receipt.POLICY_READS):
        actor = actors["sales" if i >= 2 else "compliance-reviewer"]
        headers = {"Authorization": actor["authorization"]}
        response = client.get("/api/v1/compliance/" + resource, headers=headers)
        assert response.status_code == (403 if i >= 2 else 200)
        http.append(dict(actor=actor["key"], actor_id=actor["actor_id"], method=response.request.method,
                         path=response.request.url.path, status=response.status_code, body=response.json(),
                         etag=response.headers.get("etag"), correlation=response.headers["x-correlation-id"]))
    steps = receipt.policy_steps(world.board, world.binding)
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", http=http, steps=steps, before=before, after=counters(), started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", read_requests=len(http), write_requests=0,
                external_requests=0, screenshots={s: receipt.digest(image(width, i))
                                                  for i, s in enumerate(sorted(receipt.POLICY_IMAGES))})


def artifacts(folder, trace, world):
    write_json(folder / "compliance.json", trace)
    write_json(folder / "compliance-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(sorted(receipt.POLICY_IMAGES)):
            (folder / f"compliance-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("compliance")
    write_json(directory / "compliance-binding.json", context)
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        before = sys.path.copy()
        app, worlds = run.build_worlds(directory)
        assert sys.path == before
        assert worlds == {"compliance": app}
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
    receipt.compliance_observations(world, context, trace["checks"])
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


@pytest.mark.parametrize("path,value,reason", [
    ("world.binding.run_id", "different", "mixed compliance run"),
    ("trace.binding.product_sha", "b" * 40, "mixed browser run"),
    ("world.board.version", 3, "wrong company gates"),
    ("world.board.lines.2.versions.0.revision", 2, "wrong policy revision"),
    ("world.board.lines.2.versions.0.effective_at", "2026-12-01", "wrong policy revision"),
    ("world.board.lines.2.versions.0.training_evidence.sha256", "0" * 64, "wrong policy asset"),
    ("world.board.service_gates.items.1.customer_display_allowed", True, "wrong company gates"),
    ("world.http.5.sha256", "0" * 64, "wrong compliance GET"),
    ("world.http", [], "missing compliance samples"),
    ("world.unchanged", False, "mixed compliance world"),
    ("world.after.commands", 2, "mixed compliance world"),
    ("world.after.outbox", 2, "mixed compliance world"),
    ("world.after.audits", 2, "mixed compliance world"),
    ("world.unexpected_reads", 1, "unexpected compliance read"),
    ("world.writes", 1, "mixed compliance world"),
    ("trace.checks", [], "incomplete probe"),
    ("check.result", "SKIP", "invalid compliance check"),
    ("check.steps", [], "wrong compliance screen"),
    ("check.steps.1.details.適用判斷", "舊約", "wrong compliance screen"),
    ("check.steps.1.latest", "合成核准", "wrong compliance screen"),
    ("check.steps.2.cleared", False, "wrong compliance screen"),
    ("check.steps.3.cleared", False, "wrong compliance screen"),
    ("check.http.1.etag", '"3"', "wrong compliance GET"),
    ("check.http.1.body.lines.2.versions.0.change_summary", "改寫", "wrong compliance GET"),
    ("check.http.3.actor", "compliance-reviewer", "wrong compliance GET"),
    ("check.write_requests", 1, "wrong compliance screen"),
    ("check.read_requests", 5, "wrong compliance screen"),
])
def test_reject_changed_observation(tmp_path, observations, path, value, reason):
    context, rows, trace, world = observations
    trace, world = deepcopy(trace), deepcopy(world)
    target = dict(trace=trace, world=world, check=trace["checks"][1])
    *parts, key = path.split(".")
    for field in parts:
        target = target[int(field) if isinstance(target, list) else field]
    target[key] = value
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError, match=reason):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("state", sorted(receipt.POLICY_IMAGES))
def test_missing_image(tmp_path, observations, state):
    context, rows, trace, world = observations
    artifacts(tmp_path, trace, world)
    (tmp_path / f"compliance-{state}-1440.png").unlink()
    with pytest.raises(ValueError, match="missing evidence"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


def test_real_app_policy_disclosure_and_role_switch(observations):
    """Render the real App in jsdom. Replay only the four captured HTTP exchanges."""
    _, _, trace, _ = observations
    script = r"""
    import assert from "node:assert/strict";
    import { createRequire } from "node:module";
    import { readFileSync } from "node:fs";
    import { setTimeout as delay } from "node:timers/promises";
    import { assertPolicy, cleared, readPolicy } from "./tests/e2e/ux5_uat/compliance.mjs";
    const load = createRequire(process.cwd() + "/apps/admin/package.json");
    const { JSDOM } = load("jsdom");
    const { build } = load("vite");
    const bundle = await build({ root: "apps/admin", logLevel: "error", configFile: false, build: { write: false } });
    const { http, steps } = JSON.parse(readFileSync(0, "utf8"));
    const { window } = new JSDOM('<div id="root"></div>', {
      url: "https://example.invalid/admin/?as=compliance-reviewer#/compliance",
      runScripts: "outside-only", pretendToBeVisual: true,
    });
    globalThis.document = window.document;
    const identities = [http[0], http[2]].map(({actor, actor_id}) => ({
      key: actor, actor_id, group: "合成", label: actor, authorization: "sample-" + actor, roles: [actor.replace("-", "_")],
    }));
    const requests = [];
    window.fetch = async (url, init = {}) => {
      if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
      if (url === "/internal/platform/dev-identities") return Response.json({items: identities});
      const sample = http[requests.length];
      requests.push([url, init.method ?? "GET", init.headers.get("Authorization")]);
      return Response.json(sample.body, {status: sample.status});
    };
    async function find(selector) {
      for (let i = 0; i < 200; i++) {
        const el = document.querySelector(".compliance-workspace " + selector);
        if (el) return el;
        await delay(10);
      }
      assert.fail(selector);
    }
    try {
      window.eval(bundle.output.find(item => item.isEntry).code);
      await find(".panel p:not([role])");
      (await find("nav button:nth-child(2)")).click();
      const revision = await find("details details[open]");
      revision.parentElement.querySelector("summary").click();
      assert.ok(revision.parentElement.open);
      const view = readPolicy(revision);
      assert.deepEqual(view, steps[1]);
      const row = assertPolicy(http[1].body, view);
      assert.throws(() => assertPolicy(http[1].body, {...view, latest: "已生效"}));
      assert.equal(cleared(row, row.training_evidence.asset_id), false);
      const select = document.querySelector(".identity select");
      select.value = "sales";
      select.dispatchEvent(new window.Event("change", {bubbles: true}));
      await find('[data-state="denied"]');
      assert.ok(cleared(row, document.body.innerHTML));
      (await find("nav button:nth-child(2)")).click();
      await find('section.panel [data-state="denied"]');
      assert.ok(cleared(row, document.body.innerHTML));
      assert.deepEqual(requests, http.map(h => [h.path, h.method, "sample-" + h.actor]));
    } finally {
      window.close();
    }
    """
    subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps(trace["checks"][0]),
                   text=True, check=True, cwd=receipt.ROOT, timeout=60)


def test_fixture_refuses_extra_reads_and_writes(tmp_path, observations):
    context, _, _, _ = observations
    write_json(tmp_path / "compliance-binding.json", context)
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        app, _ = run.build_worlds(tmp_path)
        with TestClient(app) as client:
            headers = {"Authorization": app.actors[0].authorization}
            for path in ("materials?cursor=other", "policies", "service-gates"):
                assert client.get("/api/v1/compliance/" + path, headers=headers).status_code == 403
            assert client.post("/api/v1/compliance/materials", headers=headers, json={}).status_code == 405
        world = app.evidence(context)
    assert world["unexpected_reads"] == 3 and world["writes"] == 1 and world["http"] == []
    assert world["unchanged"] and world["before"] == world["after"]


@pytest.mark.parametrize("method,path,allowed", [
    ("GET", None, True),
    ("GET", "/favicon.ico", True),
    ("GET", "/favicon.ico?other=1", False),
    ("POST", "/favicon.ico", False),
    ("GET", "https://other.invalid/favicon.ico", False),
    ("GET", "/api/v1/compliance/service-gates", False),
    ("GET", "/api/v1/compliance/policies?other=1", False),
    ("GET", "/internal/platform/world", False),
])
def test_viewport_observe_and_route(tmp_path, observations, method, path, allowed):
    """Stub browser events and effect reads only. Exercise the probe's own route and HTTP capture."""
    _, _, trace, _ = observations
    script = r"""
    import assert from "node:assert/strict";
    import { readFileSync } from "node:fs";
    import { viewport } from "./tests/e2e/ux5_uat/compliance.mjs";
    const {binding, entry, sample, method, path, allowed} = JSON.parse(readFileSync(0, "utf8"));
    const {http, steps, width} = sample;
    const origin = process.argv[2];
    const actor = i => ({key: http[i].actor, actor_id: http[i].actor_id, authorization: "sample-" + http[i].actor});
    const actors = {actor: actor(0), sales: actor(2), admin: {authorization: "sample-admin"}};
    globalThis.fetch = async url => {
      assert.ok(["/internal/platform/world", "/internal/platform/outbox"].includes(new URL(url).pathname));
      return Response.json({tenant_id: binding.tenant_id, assets: [], pending_retries: [], items: [], relayed_events: 0});
    };
    let route, current, index = 0;
    const decisions = [];
    async function dispatch(url, verb = "GET") {
      const request = {url: () => url, method: () => verb};
      await route({request: () => request, continue: () => decisions.push(true), abort: () => decisions.push(false)});
      return request;
    }
    const locator = {
      locator: () => locator, getByRole: () => locator, getByText: () => locator, filter: () => locator,
      inputValue: () => current.actor, getAttribute: () => "true", count: () => 0,
      click() {}, waitFor() {}, selectOption() {}, boundingBox: () => ({y: 0, height: 10}),
      evaluate: fn => fn.name === "readPolicy" ? steps[1] : "",
    };
    const page = {
      ...locator, setDefaultTimeout() {}, on() {}, goto() {}, url: () => origin + entry,
      evaluate: () => ({width, height: 900, brands: [{brand: "Google Chrome"}]}),
      screenshot: async () => Buffer.from("offline"),
      async waitForResponse(matches) {
        current = http[index++];
        const request = await dispatch(origin + current.path);
        request.allHeaders = () => ({authorization: "sample-" + current.actor});
        const response = {
          request: () => request, url: request.url, status: () => current.status, json: () => current.body,
          headers: () => ({"x-actor-id": current.actor_id, "x-tenant-id": binding.tenant_id,
                           "x-correlation-id": current.correlation, etag: current.etag}),
        };
        assert.ok(matches(response));
        return response;
      },
    };
    const context = {
      routeWebSocket() {}, route(pattern, handler) { route = handler; }, close() {},
      async newPage() {
        if (path) await dispatch(new URL(path, origin).href, method);
        return page;
      },
    };
    const trace = {binding, entry, checks: []};
    await viewport({newContext: () => context}, trace, actors, width);
    const [check] = trace.checks;
    if (path) assert.equal(decisions.shift(), allowed);
    if (allowed) {
      assert.deepEqual(check.http, http);
      assert.deepEqual(check.steps, steps);
      assert.equal(check.read_requests, 4);
      assert.deepEqual(decisions, [true, true, true, true]);
      assert.equal(check.result, "PASS");
    } else {
      assert.equal(check.result, "FAIL");
      assert.equal(check.stage, "effects");
      assert.equal(check.write_requests, Number(method !== "GET"));
      assert.equal(check.external_requests, Number(new URL(path, origin).origin !== origin));
      assert.equal(process.exitCode, 1);
      process.exitCode = 0;
    }
    """
    payload = dict(binding=trace["binding"], entry=trace["entry"], sample=trace["checks"][0],
                   method=method, path=path, allowed=allowed)
    subprocess.run(["node", "--input-type=module", "-e", script, "stub", "https://app.invalid", str(tmp_path)],
                   input=json.dumps(payload), text=True, check=True, cwd=receipt.ROOT, timeout=15)
