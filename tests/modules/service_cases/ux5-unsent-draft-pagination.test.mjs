// Mount UI-27 with the shell draft provider and real HTTP clients. Only fetch is synthetic.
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
const outDir = await mkdtemp(join(root, ".draft-pagination-"));
after(async () => {
  window.close();
  await rm(outDir, { recursive: true, force: true });
});
await build({
  root, configFile: false, logLevel: "error",
  plugins: [{
    name: "expose-shell-drafts",
    transform(code, id) {
      if (id.endsWith("/screens/serviceWorkspace.tsx")) return code + '\nexport { Drafts } from "../shell/drafts";';
    },
  }],
  build: {
    outDir, lib: { entry: "src/screens/serviceWorkspace.tsx", formats: ["es"], fileName: () => "screen.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom", "react-dom/client"] },
  },
});
const { ServiceWorkspaceCaseScreen, Drafts } = await import(pathToFileURL(join(outDir, "screen.js")));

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
    allowed_actions: ["record_service_fulfillment", "add_case_interaction", "draft_service_response"],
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
        if (http.fail === resource) return problem(503);
        const next = url.searchParams.has("cursor");
        return Response.json({ items: resource === "responses" ? (next ? http.nextWorkflow ?? [] : http.workflow) : [],
          next_cursor: next ? null : "25", as_of: "2026-12-01T03:00:00Z" });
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
  const stores = new Map();
  window.confirm = () => true;
  const render = (id = caseId, fetcher = http.fetcher) => act(async () => {
    if (!stores.has(fetcher)) stores.set(fetcher, new Map());
    app.render(createElement(Drafts.Provider, { value: stores.get(fetcher) }, createElement(ServiceWorkspaceCaseScreen, {
      path: "/support/" + id, template: "/support/:id", fetcher, identity: null,
    })));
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

function fill(label, values) {
  const form = button(label).form;
  for (const [key, value] of Object.entries(values)) form.elements.namedItem(key).value = value;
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

function value(label, name) {
  return button(label).form.elements.namedItem(name).value;
}

async function page(label, action = "下一頁") {
  const nav = document.querySelector(`nav[aria-label="${label}分頁"]`);
  const control = [...nav.querySelectorAll("button")].find(node => node.textContent === action);
  assert.ok(control && !control.matches(":disabled"), label + action);
  await act(async () => control.click());
}

async function change(label, name, next) {
  const control = button(label).form.elements.namedItem(name);
  await act(async () => {
    control.value = next;
    control.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
}

const contact = "附加於原案件";
const draft = "建立草稿";
for (const [label, resource] of [["互動", "interactions"], ["履約", "fulfillments"], ["回覆", "responses"]]) {
  test(`${resource} next and first preserve independent unsent fields without POST`, async t => {
    const http = boundary();
    await mount(t, http);
    await change(contact, "direction", "internal");
    await change(contact, "channel", "phone");
    await change(work, "outcome", "review_completed");
    fill(contact, { summary: "合成內部筆記", asset: serviceId, consent: otherId, occurred: fields.occurred });
    fill(draft, { refs: serviceId, kb_version: "kb-test", intent: "procedure" });
    fill(work, { ...fields, service: "", publication: otherId });
    for (const action of ["下一頁", "回首頁"]) {
      const before = http.reads.length;
      await page(label, action);
      const url = new URL(http.reads.slice(before).find(path => path.includes("/" + resource)), "https://example.invalid");
      assert.equal(url.searchParams.get("cursor"), action === "下一頁" ? "25" : null);
      assert.equal(url.searchParams.get("as_of"), action === "下一頁" ? "2026-12-01T03:00:00Z" : null);
      assert.equal(http.posts.length, 0);
      for (const [name, expected] of Object.entries({ ...fields, service: "", publication: otherId, outcome: "review_completed" })) {
        assert.equal(value(work, name), expected, name);
      }
      assert.equal(value(contact, "direction"), "internal");
      assert.equal(value(contact, "summary"), "合成內部筆記");
      assert.equal(value(contact, "consent"), otherId);
      assert.equal(value(draft, "refs"), serviceId);
      assert.equal(value(draft, "kb_version"), "kb-test");
      assert.equal(value(draft, "intent"), "procedure");
    }
    await click(contact);
    assert.equal(http.posts.length, 1);
    const body = JSON.parse(http.posts[0].body);
    assert.equal(body.direction, "internal");
    assert.equal(body.channel, "phone");
    assert.equal(body.summary, "合成內部筆記");
    assert.equal(value(contact, "summary"), "");
    assert.equal(value(work, "summary"), fields.summary);
    assert.equal(value(draft, "refs"), serviceId);
  });
}

test("failed page and retry restore the latest unsent summary with no command", async t => {
  const http = boundary();
  await mount(t, http);
  fill(work, fields);
  await page("履約");
  fill(work, { summary: "改過的摘要" });
  http.fail = "responses";
  await page("回覆");
  assert.equal(button(work), undefined);
  http.fail = null;
  await click("重新整理");
  assert.equal(value(work, "summary"), "改過的摘要");
  assert.equal(value(work, "minutes"), "30");
  assert.equal(http.posts.length, 0);
});

test("a retained draft belongs to one case and one login only", async t => {
  const http = boundary();
  const render = await mount(t, http);
  fill(work, fields);
  await page("互動");
  await render(otherId);
  assert.equal(value(work, "summary"), "");
  await render();
  assert.equal(value(work, "summary"), fields.summary);
  await render(caseId, boundary().fetcher);
  assert.equal(value(work, "summary"), "");
  assert.equal(http.posts.length, 0);
});

test("revoked permission hides the form and a different customer never receives the draft", async t => {
  const http = boundary();
  await mount(t, http);
  fill(work, fields);
  http.state.allowed_actions = [];
  await page("互動");
  assert.equal(button(work), undefined);
  http.state.allowed_actions = ["record_service_fulfillment"];
  http.state.customer_id = "customer-b";
  await page("互動", "回首頁");
  assert.equal(value(work, "summary"), "");
  assert.equal(http.posts.length, 0);
});

for (const unknown of [false, true]) {
  test(unknown ? "unknown locks the draft and only identical replay clears it" : "success clears submitted fields across reload and paging", async t => {
    const http = boundary();
    const render = await mount(t, http);
    fill(work, fields);
    await page("互動");
    if (unknown) http.respond = () => problem(503);
    await click(work);
    const first = original(http.posts);
    if (unknown) {
      assert.ok(button(work).matches(":disabled"));
      assert.equal(button(replay), undefined);
      await click(check);
      assert.ok(button(work).matches(":disabled"));
      assert.equal(value(work, "summary"), "");
      http.respond = () => Response.json({ id: "recorded" });
      await click(replay);
    }
    assert.match(document.body.textContent, /作業已記錄/);
    assert.equal(value(work, "summary"), "");
    await page("履約");
    await render(otherId);
    await render();
    assert.equal(value(work, "summary"), "");
    assert.deepEqual(http.posts, unknown ? [first, first] : [first]);
  });
}

test("review and dispatch edits return only for their original workflow versions", async t => {
  const http = boundary();
  http.state.allowed_actions.push("send_service_response");
  const rows = version => [
    { record_type: "draft", draft: { id: "d", version, text: "合成草稿", allowed_actions: ["approve_service_response_draft"] } },
    { record_type: "approval", approval: { id: "a", version, decision: "approve", draft_id: "d" } },
  ];
  http.workflow = rows(1);
  http.nextWorkflow = rows(2);
  await mount(t, http);
  fill("記錄覆核", { decision: "reject", reason: "synthetic" });
  fill("排程已核准回覆", { binding: serviceId, channel: "web" });
  await page("回覆");
  assert.equal(value("記錄覆核", "reason"), "");
  assert.equal(value("排程已核准回覆", "binding"), "");
  await page("回覆", "回首頁");
  assert.equal(value("記錄覆核", "decision"), "reject");
  assert.equal(value("記錄覆核", "reason"), "synthetic");
  assert.equal(value("排程已核准回覆", "binding"), serviceId);
  assert.equal(value("排程已核准回覆", "channel"), "web");
  assert.equal(http.posts.length, 0);
});

test("handoff and assignment reasons survive the same unmount without crossing forms", async t => {
  const http = boundary();
  http.state.allowed_actions.push("escalate_service_case", "assign_service_case");
  await mount(t, http);
  fill("交接原案件", { reason: "handoff", queue: "technical", context: serviceId });
  fill("核對並指派", { reason: "assignment", handler: otherId });
  await page("互動");
  assert.equal(value("交接原案件", "reason"), "handoff");
  assert.equal(value("交接原案件", "queue"), "technical");
  assert.equal(value("核對並指派", "reason"), "assignment");
  assert.equal(value("核對並指派", "handler"), otherId);
  assert.equal(http.posts.length, 0);
});
