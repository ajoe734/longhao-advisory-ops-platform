// Mount UI-27 with both real tabs and HTTP clients. Only fetch is synthetic.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<body></body>");
const { document, FormData } = window;
Object.assign(globalThis, { window, document, FormData, IS_REACT_ACT_ENVIRONMENT: true });
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = require("vite");
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".workspace-command-"));
after(async () => {
  window.close();
  await rm(outDir, { recursive: true, force: true });
});
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir, lib: { entry: "src/screens/serviceWorkspace.tsx", formats: ["es"], fileName: () => "screen.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom", "react-dom/client"] },
  },
});
const { ServiceWorkspaceCaseScreen } = await import(pathToFileURL(join(outDir, "screen.js")));

const caseId = "00000000-0000-4000-8000-000000000001";
const otherId = "00000000-0000-4000-8000-000000000002";
const serviceId = "00000000-0000-4000-8000-000000000003";
const work = "記錄實際履約";
const check = "重讀原案件";
const replay = "重送原請求";
const fields = { occurred: "2026-12-01T10:15", minutes: "30", summary: "合成履約摘要" };

function problem(status) {
  return Response.json({ status, code: "synthetic", detail: "合成拒絕", correlation_id: "trace-1" }, { status });
}

function boundary() {
  const posts = [];
  const reads = [];
  const state = {
    version: 3, tenant_id: "tenant-a", customer_id: "customer-a", category: "contract",
    work_queue: "advisory", state: "assigned", contract_service_id: serviceId,
    allowed_actions: ["record_service_fulfillment", "add_case_interaction"],
  };
  const http = {
    state, posts, reads, workflow: [],
    respond: () => Response.json({ id: "recorded" }),
    async fetcher(path, init = {}) {
      const url = new URL(path, "https://example.invalid");
      const [, id, resource] = url.pathname.match(/^\/api\/v1\/service-cases\/([^/]+)(?:\/([^/]+))?$/) ?? [];
      if (init.method === "POST") {
        const headers = new Headers(init.headers);
        const record = { path, caseId: id, ifMatch: headers.get("If-Match"), body: init.body, key: headers.get("Idempotency-Key") };
        posts.push(record);
        return http.respond(record);
      }
      reads.push(path);
      if (id && !resource) return http.detail?.(id) ?? Response.json({ ...state, id, subject: `案件 ${id}` },
        { headers: { ETag: `"${state.version}"` } });
      if (["interactions", "fulfillments", "responses"].includes(resource)) {
        return Response.json({ items: resource === "responses" ? http.workflow : [],
          next_cursor: null, as_of: "2026-12-01T03:00:00Z" });
      }
      throw new Error(`Unexpected request ${path}`);
    },
  };
  return http;
}

async function mount(t, http) {
  const host = document.body.appendChild(document.createElement("main"));
  const app = createRoot(host);
  t.after(() => { act(() => app.unmount()); host.remove(); });
  const render = (id = caseId, fetcher = http.fetcher) => act(async () => {
    app.render(createElement(ServiceWorkspaceCaseScreen, {
      path: "/support/" + id, template: "/support/:id", fetcher, identity: null,
    }));
  });
  await render();
  assert.equal(host.querySelector("h2")?.textContent, `案件 ${caseId}`);
  return render;
}

function button(label) {
  return [...document.querySelectorAll("button")].find(node => node.textContent === label);
}

async function click(label) {
  const node = button(label);
  assert.ok(node && !node.matches(":disabled"), `Expected enabled ${label}`);
  await act(async () => node.click());
}

async function submit(label = work, values = fields) {
  const form = button(label).form;
  for (const [key, value] of Object.entries(values)) form.elements.namedItem(key).value = value;
  await click(label);
}

function original(posts) {
  assert.equal(posts.length, 1);
  const [request] = posts;
  assert.equal(request.path, `/api/v1/service-cases/${caseId}/fulfillments`);
  assert.equal(request.caseId, caseId);
  assert.equal(request.ifMatch, '"3"');
  assert.ok(request.key);
  assert.deepEqual(JSON.parse(request.body), {
    occurred_at: new Date(fields.occurred).toISOString(), minutes_spent: 30, outcome: "request_addressed",
    outcome_summary: fields.summary, publication_id: null, contract_service_id: serviceId,
  });
  return request;
}

for (const failure of ["HTTP 408", "disconnect after commit"]) {
  test(`${failure}: a fresh submission cannot replace the unknown request`, async t => {
    const http = boundary();
    const effects = new Set();
    http.respond = request => {
      if (failure === "HTTP 408") return problem(408);
      effects.add(request.key);
      http.state.version++;
      throw new TypeError("lost response");
    };
    await mount(t, http);
    await submit();
    const first = original(http.posts);
    if (failure === "disconnect after commit") await click(check);
    // Exercise the original form if the timeout or the GET mistakenly unlocked it.
    if (!button(work).matches(":disabled")) await submit();
    t.diagnostic(`POST=${http.posts.length}, keys=${new Set(http.posts.map(row => row.key)).size}, synthetic effects=${effects.size}`);
    assert.deepEqual(http.posts, [first]);
    assert.equal(effects.size, failure === "HTTP 408" ? 0 : 1);
    assert.match(document.body.textContent, /結果未知|結果尚未確認/);
    assert.ok(button(work).matches(":disabled"));
    assert.ok(!button(replay) || button(replay).disabled);
    if (failure === "disconnect after commit") assert.match(document.body.textContent, /原案.*v3.*v4.*核對/);
  });
}

test("a read observes the original case without unlocking it, then only an identical POST can replay", async t => {
  const http = boundary();
  http.respond = () => { throw new TypeError("connection lost"); };
  await mount(t, http);
  await submit();
  const first = original(http.posts);
  const reads = http.reads.length;
  await click(check);
  assert.ok(http.reads.slice(reads).includes(`/api/v1/service-cases/${caseId}`));
  assert.deepEqual(http.posts, [first]);
  assert.ok(button(work).matches(":disabled"));
  button(work).form.elements.namedItem("summary").value = "不得重組本文";
  http.respond = () => Response.json({ id: "recorded" }, { headers: { "Idempotency-Replayed": "true" } });
  await click(replay);
  assert.deepEqual(http.posts, [first, first]);
  assert.match(document.body.textContent, /作業已記錄/);
  assert.ok(!button(work).matches(":disabled"));
});
