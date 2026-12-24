// Mounts the real App on the catalogue's own router, controller and service.
// Identities, source snapshots, service links, the external catalogue and the
// in-memory repository are synthetic. No product server or browser is started.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { webcrypto } from "node:crypto";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../../", import.meta.url));
const admin = new URL("../", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const app = bundle.output.find(item => item.type === "chunk").code;
export const css = bundle.output.find(item => item.fileName.endsWith(".css")).source;

const driver = String.raw`
import json, sys
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4
sys.path[:0] = [".", "apps/api/src", "tests/modules/catalog"]
import test_ux5_catalog_subflow_behavior as cases
from modules.catalog.service_impact import ServiceLink
from modules.pantheon_intake.domain import DependencyUnavailableError

class RealClock:
    now = property(lambda self: datetime.now(timezone.utc))
    def __call__(self):
        return self.now

cases.SyntheticClock = RealClock
h = cases.CatalogHarness(sync=True, evidence_required=True)
actors = {
    "product": cases.PRODUCT, "research": cases.RESEARCH, "compliance": cases.COMPLIANCE, "supervisor": cases.SUPERVISOR,
    "unscoped": cases.SUPERVISOR_NO_SCOPE, "outsider": replace(cases.PRODUCT, roles=frozenset({"sales"})),
}

def source(model="model-a", version=1, evidence=True, **changes):
    body = cases._snapshot(model, source_version=version, **changes)
    if evidence:
        body["display_rights"] = {
            "evidence_ref": "synthetic://display-rights/" + model, "source_ref": cases._source_ref("display_rights", model),
        }
    else:
        del body["performance_snapshot"]["fee_basis"], body["performance_snapshot"]["trade_evidence_ref"]
    response = h.ingest(body)
    assert response.status_code == 202, response.text
    return response.json()

def approved(model="model-a", version=1, **changes):
    row = h.approve_through_http(source(model, version, **changes))
    return row

def link(model, kind, number, version=1):
    from uuid import UUID
    return ServiceLink(cases.TENANT_ID, model, kind, UUID(int=number), version)

def links(model, *items):
    h.links.set_links(model, tuple(link(model, *item) for item in items))

def public():
    return [(row["portfolio_ref"], row["listing_version"], row["description_version"]) for row in h.list_public().json()["items"]]

def events():
    return [event.event_type for event in h.repository.snapshot().outbox.values()]

def payloads(name):
    return [event.payload for event in h.repository.snapshot().outbox.values() if event.event_type == name]

print(json.dumps({name: actor.actor_id for name, actor in actors.items()}), flush=True)
for line in sys.stdin:
    request = json.loads(line)
    if "run" in request:
        scope = {}
        exec(request["run"], globals(), scope)
        print(json.dumps(scope.get("result")), flush=True)
        continue
    h.current_actor = actors[request["headers"]["authorization"]]
    response = h.client.request(request["method"], request["url"], content=request.get("body"), headers=request["headers"])
    print(json.dumps({"status": response.status_code, "headers": dict(response.headers), "body": response.json()}), flush=True)
`;

const roles = {
  product: "product_operator", research: "research_supervisor", compliance: "compliance_reviewer",
  supervisor: "compliance_supervisor", unscoped: "compliance_supervisor", outsider: "sales",
};

export async function until(check) {
  for (let i = 0; i < 600; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function backend(t) {
  const child = spawn("python3", ["-u", "-W", "ignore", "-c", driver], { cwd: root, stdio: ["pipe", "pipe", "inherit"] });
  t.after(() => child.stdin.end());
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let turn = Promise.resolve();
  async function read() {
    const line = await lines.next();
    assert.ok(!line.done, "catalog fixture stopped");
    return JSON.parse(line.value);
  }
  // One line in, one line out. Queue so that concurrent requests keep their own answer.
  const exchange = message => {
    const answer = turn.then(() => { child.stdin.write(JSON.stringify(message) + "\n"); return read(); });
    turn = answer.catch(() => {});
    return answer;
  };
  const actors = await read();
  const calls = [];
  let assets = 0;
  const server = {
    calls,
    /** Runs Python against the fixture and returns its ``result``. */
    run: code => exchange({ run: code }),
    posts: suffix => calls.filter(call => call.method === "POST" && (!suffix || call.url.pathname.endsWith(suffix))),
    async fetch(path, init = {}) {
      if (path === "/health/ready") return Response.json({ modules: [{ module_id: "M05", status: "loaded" }] });
      if (path === "/internal/platform/dev-identities") return Response.json({ items: Object.keys(actors).map(key => ({
        key, actor_type: "human", actor_id: actors[key], roles: [roles[key]], group: "合成", label: key, authorization: key,
      })) });
      if (path === "/internal/platform/world/assets") return Response.json({ asset_id: "synthetic-evidence-" + ++assets });
      const call = { url: new URL(path, "https://example.invalid"), method: init.method ?? "GET", body: init.body,
        headers: Object.fromEntries(new Headers(init.headers)) };
      calls.push(call);
      const early = await server.before?.(call);
      if (early) return early;
      const result = await exchange({ method: call.method, url: path, headers: call.headers, body: call.body });
      const response = Response.json(result.body, { status: result.status, headers: result.headers });
      return await server.after?.(call, response) ?? response;
    },
  };
  return server;
}

export async function mount(t, { as = "product", prepare = "" } = {}) {
  const server = await backend(t);
  if (prepare) await server.run(prepare);
  const { window } = new JSDOM('<div id="root"></div>', {
    url: `https://example.invalid/admin/?as=${as}#/catalog`, runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  window.fetch = server.fetch;
  window.confirm = () => false;
  window.prompt = () => assert.fail("no prompt belongs to this screen");
  Object.defineProperty(window, "crypto", { value: webcrypto });
  window.eval(app);
  const { document } = window;
  const labelled = (scope, label) => [...scope?.querySelectorAll("button") ?? []].find(b => b.textContent === label);
  const section = id => document.querySelector(`[aria-labelledby="${id}"]`);
  const ui = {
    window, document, server,
    screen: () => document.querySelector(".screen")?.textContent ?? "",
    rows: () => [...document.querySelectorAll(".catalog-workbench > .catalog-table-scroll tbody tr")],
    /** ``version`` is the snapshot version shown in the list. */
    row: (model, version) => ui.rows().find(tr => tr.querySelector("small").textContent.includes(model) &&
      (!version || tr.cells[4].textContent.startsWith(`v${version}`))),
    details: () => section("catalog-details-title"),
    review: () => section("catalog-review-title"),
    revision: () => section("catalog-revision-title"),
    resume: () => section("catalog-resume-title"),
    button: (label, scope = document) => labelled(scope, label),
    state: name => document.querySelector(`[data-state="${name}"]`),
    async click(label, scope = () => document) {
      await until(() => labelled(scope(), label) && !labelled(scope(), label).disabled);
      labelled(scope(), label).click();
      await delay(0);
    },
    async set(scope, values) {
      for (const [name, value] of Object.entries(values)) {
        await until(() => scope()?.querySelector(`[name="${name}"]`));
        const field = scope().querySelector(`[name="${name}"]`);
        Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, value);
        field.dispatchEvent(new window.Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
        await delay(0);
      }
    },
    async open(model, version) {
      await until(() => ui.row(model, version));
      labelled(ui.row(model, version), "核對詳情").click();
      await until(ui.details);
    },
    async choose(model, label, version) {
      await until(() => ui.row(model, version));
      await ui.click(label, () => ui.row(model, version));
      await until(ui.review);
    },
    async as(key) {
      const select = document.querySelector(".identity select");
      select.value = key;
      select.dispatchEvent(new window.Event("change", { bubbles: true }));
      await until(() => server.calls.at(-1)?.headers.authorization === key && (ui.rows().length || ui.state("denied")));
    },
    async reload() {
      const reads = server.calls.length;
      labelled(document.querySelector(".catalog-header"), "重新載入").click();
      await until(() => server.calls.length > reads && ui.rows().length);
    },
  };
  await until(() => ui.rows().length || ui.state("denied") || ui.screen().includes("尚無可檢視型錄"));
  return ui;
}
