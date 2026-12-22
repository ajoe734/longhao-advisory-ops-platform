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

test("each unknown response requires a new successful check, including after a failed or denied read", async t => {
  const http = boundary();
  http.respond = () => problem(408);
  await mount(t, http);
  await submit();
  const first = original(http.posts);
  assert.equal(button(replay), undefined);
  await click(check);
  assert.ok(button(replay));
  for (const status of [503, 403]) {
    http.detail = () => problem(status);
    await click(check);
    assert.equal(button(replay), undefined);
    assert.equal(button(work), undefined);
    assert.doesNotMatch(document.body.textContent, /合成拒絕|合成履約摘要/);
    http.detail = null;
    await click("重新整理");
    assert.ok(button(work).matches(":disabled"));
    assert.deepEqual(http.posts, [first]);
  }
  http.respond = () => problem(503);
  await click(replay);
  assert.equal(button(replay), undefined);
  await click(check);
  http.respond = () => Response.json({ id: "recorded" });
  await click(replay);
  assert.deepEqual(http.posts, [first, first, first]);
  assert.equal(button(check), undefined);
});

test("revoked action, changed ownership and a new case version all block the original operation", async t => {
  const http = boundary();
  http.respond = () => problem(503);
  await mount(t, http);
  await submit();
  const first = original(http.posts);
  const initial = { ...http.state };
  for (const [change, guidance] of [
    [{ allowed_actions: ["add_case_interaction"] }, /權限.*核對/],
    [{ tenant_id: "tenant-b" }, /歸屬.*核對/],
    [{ customer_id: "customer-b" }, /歸屬.*核對/],
    [{ version: 4 }, /原案.*v3.*v4.*核對/],
  ]) {
    Object.assign(http.state, initial, change);
    await click(check);
    assert.match(document.body.textContent, guidance);
    assert.equal(button(replay), undefined);
    assert.ok(button("附加於原案件").matches(":disabled"));
    assert.deepEqual(http.posts, [first]);
  }
  await click("案件歷程");
  await click("處理與履約");
  assert.equal(button(replay), undefined);
  assert.ok(button(work).matches(":disabled"));
  assert.deepEqual(http.posts, [first]);
});

test("a late failure belongs to its original login and case even while another case has an unknown command", async t => {
  const a = boundary();
  const b = boundary();
  const response = Promise.withResolvers();
  a.respond = () => response.promise;
  const render = await mount(t, a);
  await submit();
  const first = original(a.posts);
  await render(otherId);
  assert.equal(button(check), undefined);
  assert.ok(!button(work).matches(":disabled"));
  a.respond = () => problem(408);
  await submit(work, { ...fields, summary: "另一案件" });
  const second = a.posts[1];
  assert.equal(second.caseId, otherId);
  assert.notEqual(second.key, first.key);
  await render(caseId, b.fetcher);
  await act(async () => response.reject(new TypeError("late failure")));
  assert.equal(button(check), undefined);
  assert.equal(button(replay), undefined);
  assert.doesNotMatch(document.body.textContent, /結果尚未確認|作業送出中|合成履約摘要/);
  assert.ok(!button(work).matches(":disabled"));
  assert.equal(b.posts.length, 0);
  await render(otherId);
  await click(check);
  a.respond = () => Response.json({ id: "ok" });
  await click(replay);
  await render();
  await click(check);
  await click(replay);
  assert.deepEqual(a.posts, [first, second, second, first]);
  assert.equal(b.posts.length, 0);
});

test("double submit, unmount in flight and a pre-failure GET cannot bypass the lock", async t => {
  const http = boundary();
  const response = Promise.withResolvers();
  http.respond = () => response.promise;
  await mount(t, http);
  const form = button(work).form;
  for (const [name, value] of Object.entries(fields)) form.elements.namedItem(name).value = value;
  await act(async () => { form.requestSubmit(); form.requestSubmit(); });
  const first = original(http.posts);
  await click("案件歷程");
  await click("處理與履約");
  assert.ok(button(work).matches(":disabled"));
  await act(async () => response.resolve(problem(408)));
  assert.equal(button(replay), undefined);
  await click(check);
  const retryResponse = Promise.withResolvers();
  http.respond = () => retryResponse.promise;
  const retry = button(replay);
  await act(async () => { retry.click(); retry.click(); });
  assert.deepEqual(http.posts, [first, first]);
  await click("案件歷程");
  await click("處理與履約");
  assert.ok(button(work).matches(":disabled"));
  http.state.version = 4;
  await act(async () => retryResponse.resolve(Response.json({ id: "ok" })));
  assert.match(document.body.textContent, /作業已記錄.*案件版本 v4/);
  assert.ok(!button(work).matches(":disabled"));
  assert.deepEqual(http.posts, [first, first]);
});

test("a known refusal releases the form, a corrected command succeeds and reloads the case", async t => {
  const http = boundary();
  http.respond = () => problem(422);
  await mount(t, http);
  await submit();
  const first = original(http.posts);
  assert.match(document.body.textContent, /合成拒絕/);
  assert.equal(button(check), undefined);
  assert.ok(!button(work).matches(":disabled"));
  http.respond = () => {
    http.state.version++;
    return Response.json({ id: "ok" });
  };
  await submit(work, { ...fields, minutes: "45" });
  assert.equal(http.posts.length, 2);
  assert.notEqual(http.posts[1].key, first.key);
  assert.equal(JSON.parse(http.posts[1].body).minutes_spent, 45);
  assert.match(document.body.textContent, /作業已記錄.*案件版本 v4/);
  assert.doesNotMatch(document.body.textContent, /合成拒絕/);
});

test("a fetcher change discards the old observation, a late read cannot grant another login a replay", async t => {
  const http = boundary();
  const next = boundary();
  http.respond = () => problem(503);
  const render = await mount(t, http);
  await submit();
  const first = original(http.posts);
  const response = Promise.withResolvers();
  http.detail = () => response.promise;
  await click(check);
  assert.equal(button(replay), undefined);
  await render(caseId, next.fetcher);
  await act(async () => response.resolve(Response.json({ ...http.state, id: caseId, subject: "舊資料" },
    { headers: { ETag: '"3"' } })));
  assert.equal(button(replay), undefined);
  assert.equal(button(check), undefined);
  assert.doesNotMatch(document.body.textContent, /舊資料/);
  await submit();
  const other = original(next.posts);
  assert.notEqual(other.key, first.key);
  http.detail = null;
  await render();
  await click(check);
  http.respond = () => Response.json({ id: "ok" });
  await click(replay);
  assert.deepEqual(http.posts, [first, first]);
  assert.deepEqual(next.posts, [other]);
});

for (const [action, label, resource, values] of [
  ["add_case_interaction", "附加於原案件", "interactions", { occurred: fields.occurred, asset: serviceId, summary: "合成互動" }],
  ["assign_service_case", "核對並指派", "assignment", { handler: serviceId, reason: "synthetic" }],
  ["escalate_service_case", "交接原案件", "escalations", { due: fields.occurred, context: serviceId, reason: "synthetic" }],
  ["draft_service_response", "建立草稿", "response-drafts", { refs: serviceId }],
]) {
  test(`${action} checks its own permission and replays the same original case, version, body and key`, async t => {
    const http = boundary();
    http.state.allowed_actions = [action];
    http.respond = () => problem(408);
    await mount(t, http);
    await submit(label, values);
    assert.equal(http.posts.length, 1);
    const [first] = http.posts;
    assert.equal(first.path, `/api/v1/service-cases/${caseId}/${resource}`);
    assert.equal(first.ifMatch, '"3"');
    assert.ok(first.key && first.body);
    http.state.allowed_actions = ["record_service_fulfillment"];
    await click(check);
    assert.equal(button(replay), undefined);
    assert.match(document.body.textContent, /沒有原操作權限/);
    http.state.allowed_actions = [action];
    await click(check);
    http.respond = () => Response.json({ id: "ok" });
    await click(replay);
    assert.deepEqual(http.posts, [first, first]);
    assert.match(document.body.textContent, /作業已記錄/);
  });
}

test("draft approval rechecks the draft's own permission, version and content before identical replay", async t => {
  const http = boundary();
  const draft = {
    id: "draft-1", case_id: caseId, tenant_id: http.state.tenant_id, version: 7,
    text: "合成草稿", allowed_actions: ["approve_service_response_draft"],
  };
  const entry = { id: draft.id, record_type: "draft", draft };
  http.workflow = [entry];
  const posted = Promise.withResolvers();
  http.respond = () => { posted.resolve(); return problem(503); };
  await mount(t, http);
  await submit("記錄覆核", { reason: "synthetic" });
  await act(async () => posted.promise);
  assert.equal(http.posts.length, 1);
  const [first] = http.posts;
  assert.equal(first.path, "/api/v1/service-response-drafts/draft-1/approval");
  assert.equal(first.ifMatch, '"7"');
  assert.ok(first.key);
  const body = JSON.parse(first.body);
  assert.match(body.draft_content_sha256, /^[0-9a-f]{64}$/);
  assert.ok(body.valid_until);
  for (const change of [{ version: 8 }, { allowed_actions: [] }, { text: "替換" }, { case_id: otherId }]) {
    http.workflow = [{ ...entry, draft: { ...draft, ...change } }];
    await click(check);
    assert.equal(button(replay), undefined);
    assert.match(document.body.textContent, /原草稿.*覆核權限/);
  }
  http.workflow = [entry];
  await click(check);
  http.respond = () => Response.json({ id: "ok" });
  await click(replay);
  assert.deepEqual(http.posts, [first, first]);
});

test("dispatch must still have the original approval and permission, without re-creating the request", async t => {
  const http = boundary();
  const approval = {
    id: "approval-1", tenant_id: http.state.tenant_id, version: 1, decision: "approve", draft_id: "draft-1",
    draft_content_sha256: "a".repeat(64), approval_mode: "human_reviewed", template_version: "manual",
    valid_until: "2099-12-31T00:00:00Z",
  };
  const entry = { id: approval.id, record_type: "approval", approval };
  http.state.allowed_actions = ["send_service_response"];
  http.workflow = [entry];
  http.respond = () => problem(408);
  await mount(t, http);
  await submit("排程已核准回覆", { binding: serviceId });
  const [first] = http.posts;
  assert.equal(first.path, `/api/v1/service-cases/${caseId}/responses`);
  assert.equal(first.ifMatch, '"3"');
  assert.equal(JSON.parse(first.body).approval_id, approval.id);
  assert.ok(first.key);
  http.workflow = [];
  await click(check);
  assert.equal(button(replay), undefined);
  assert.match(document.body.textContent, /原核准紀錄.*回執/);
  http.workflow = [entry];
  http.state.allowed_actions = [];
  await click(check);
  assert.equal(button(replay), undefined);
  http.state.allowed_actions = ["send_service_response"];
  await click(check);
  http.respond = () => Response.json({ id: "ok" }, { status: 202 });
  await click(replay);
  assert.deepEqual(http.posts, [first, first]);
  assert.equal(document.querySelector('[role="status"]').textContent, "作業已記錄。");
});

test("HTTP 408 remains unknown even if the upstream error body says 400", async t => {
  const http = boundary();
  http.respond = () => Response.json({ status: 400, detail: "上游訊息" }, { status: 408 });
  await mount(t, http);
  await submit();
  const first = original(http.posts);
  assert.ok(button(work).matches(":disabled"));
  await click(check);
  http.respond = () => Response.json({ id: "ok" });
  await click(replay);
  assert.deepEqual(http.posts, [first, first]);
});

test("the original specialist has to remain eligible even if assignment is still allowed", async t => {
  const http = boundary();
  const handler = { actor_id: serviceId, label: "合成承辦" };
  Object.assign(http.state, {
    category: "complaint", handoff_queue: "compliance", eligible_handlers: [handler], allowed_actions: ["assign_service_case"],
  });
  http.respond = () => problem(408);
  await mount(t, http);
  await submit("核對並指派", { handler: serviceId, reason: "synthetic" });
  const [first] = http.posts;
  http.state.eligible_handlers = [];
  await click(check);
  assert.equal(!!button(replay), false);
  assert.match(document.body.textContent, /承辦.*資格/);
  assert.deepEqual(http.posts, [first]);
  http.state.eligible_handlers = [handler];
  await click(check);
  http.respond = () => Response.json({ id: "ok" });
  await click(replay);
  assert.deepEqual(http.posts, [first, first]);
});

test("a refused replay cannot clear the unknown original or reuse the last comparison", async t => {
  const http = boundary();
  http.respond = () => problem(408);
  await mount(t, http);
  await submit();
  const first = original(http.posts);
  await click(check);
  http.respond = () => problem(412);
  await click(replay);
  assert.deepEqual(http.posts, [first, first]);
  assert.match(document.body.textContent, /重送遭拒/);
  assert.ok(button(work).matches(":disabled"));
  assert.equal(!!button(replay), false);
  http.state.version++;
  await click(check);
  assert.match(document.body.textContent, /原案.*v3.*v4.*核對/);
  assert.equal(!!button(replay), false);
  assert.deepEqual(http.posts, [first, first]);
});

for (const [failure, detail] of [
  ["empty denial", () => Response.json({ status: 403 }, { status: 403 })],
  ["malformed action list", id => Response.json({
    id, tenant_id: "tenant-a", customer_id: "customer-a", version: 3, state: "assigned",
    allowed_actions: "no_record_service_fulfillment",
  }, { headers: { ETag: '"3"' } })],
]) {
  test(`${failure} cannot authorize replay or strand the reader`, async t => {
    const http = boundary();
    http.respond = () => problem(408);
    await mount(t, http);
    await submit();
    const first = original(http.posts);
    http.detail = detail;
    await click(check);
    assert.equal(!!button(replay), false);
    assert.ok(button("重新整理"));
    http.detail = null;
    await click("重新整理");
    assert.ok(button(work).matches(":disabled"));
    assert.deepEqual(http.posts, [first]);
    http.respond = () => Response.json({ id: "ok" });
    await click(replay);
    assert.deepEqual(http.posts, [first, first]);
  });
}
