import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { webcrypto } from "node:crypto";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

// Feed the actual browser requests to DEV-4's unmounted controller over stdin.
// DEV-3's fake channel counts submissions separately from M04 POSTs and lookups.
const driver = String.raw`
import sys, json
from dataclasses import asdict
import conftest as fixtures
from test_ux5_filing_lifecycle import Scenario, case_id
from modules.aml_cft.http import M04Controller
officer, reviewer = fixtures.officer.__wrapped__(), fixtures.supervisor.__wrapped__()
actors = {"officer": officer, "reviewer": reviewer, "other": fixtures.officer_b.__wrapped__()}
m04 = fixtures.m04.__wrapped__()
case = case_id.__wrapped__(m04, officer, fixtures.adapter.__wrapped__())
flow = Scenario(m04, case, officer, reviewer)
controller = M04Controller(flow.service)
print(json.dumps({"id": case, "actors": {k: v.actor_id for k,v in actors.items()}, "asset": fixtures.EVIDENCE_2}))
for line in sys.stdin:
    req = json.loads(line)
    for k,v in req["channel"].items():
        setattr(flow.provider, k, v)
    headers = req["headers"]
    res = controller.handle(req["operation"], actors[headers["authorization"]],
        path={"aml_case_id": case}, headers=headers, body=req.get("body"))
    print(json.dumps({**asdict(res), "submissions": len(flow.provider.submissions), "lookups": len(flow.provider.lookups)}))
`;

async function fixture(t) {
  const child = spawn("python3", ["-u", "-c", driver], {
    cwd: fileURLToPath(new URL(".", import.meta.url)), stdio: ["pipe", "pipe", "inherit"],
  });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  t.after(() => child.stdin.end());
  async function read() {
    const line = await lines.next();
    assert.ok(!line.done, "M04 fixture stopped");
    return JSON.parse(line.value);
  }
  const { id, actors, asset } = await read();
  const identities = Object.entries(actors).map(([key, actor_id]) => ({
    key, actor_id, actor_type: "human", roles: [key === "reviewer" ? "aml_supervisor" : "aml_officer"],
    label: key === "reviewer" ? "合成主管" : "合成專責", group: "合成", authorization: key,
  }));
  const url = "/api/v1/aml/cases/" + id;
  const calls = [];
  const channel = {};
  const backend = {
    id, url, identities, asset, calls, channel,
    posts: () => calls.filter(call => call.method === "POST"),
    async fetch(path, init = {}) {
      if (path === "/health/ready") return Response.json({ modules: [{ module_id: "M04", status: "loaded" }] });
      if (path === "/internal/platform/dev-identities") return Response.json({ items: identities });
      const method = init.method ?? "GET";
      const call = { path, method, headers: Object.fromEntries(new Headers(init.headers)), body: init.body, cache: init.cache };
      calls.push(call);
      const response = await backend.intercept?.(call);
      if (response) return response;
      assert.ok(path === url || path === url + "/filing", path);
      const operation = path === url ? "get_aml_case" : method === "GET" ? "get_aml_filing" : "command_aml_filing";
      child.stdin.write(JSON.stringify({ operation, headers: call.headers, body: init.body && JSON.parse(init.body), channel }) + "\n");
      const result = await read();
      call.result = result;
      return await backend.after?.(call) ?? Response.json(result.body, { status: result.status, headers: result.headers });
    },
  };
  return backend;
}

async function until(check) {
  for (let i = 0; i < 400; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, backend, as = "officer") {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=" + as + "#/aml/cases/" + backend.id,
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  window.fetch = backend.fetch;
  window.confirm = () => true;
  Object.defineProperty(window, "crypto", { value: webcrypto });
  window.TextEncoder = TextEncoder;
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = label => [...window.document.querySelectorAll("#main button")].find(b => b.textContent === label);
  const text = () => find("#main").textContent;
  const click = async label => {
    await until(() => button(label) && !button(label).disabled);
    button(label).click();
  };
  await until(() => find("#aml-case-detail-title"));
  return { window, find, button, text, click };
}

test("UI-10 opens S17.3 only on request and handles an unmounted filing route", async t => {
  const server = await fixture(t);
  server.intercept = call => call.path.endsWith("/filing") ? new Response(null, { status: 404 }) : null;
  const ui = await mount(t, server);
  assert.equal(server.calls.length, 1);
  assert.ok(ui.button("受限申報"), "UI-10 lacks a filing work mode");
  await ui.click("受限申報");
  await until(() => ui.text().includes("申報功能目前不可用"));
  assert.equal(server.calls.filter(c => c.path.endsWith("/filing")).length, 1);
  assert.equal(server.posts().length, 0);
  assert.equal(ui.find("textarea"), null);
});
