import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, FormData: window.FormData, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const React = require("react");
const { act, createElement } = React;
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.audit-ext-ui-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: {
        workbench: "src/features/audit/Workbench.tsx",
        plan: "src/features/audit/Plan.tsx",
        api: "src/features/audit/api.ts",
      },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { AuditWorkbench } = require(join(outDir, "workbench.cjs"));
const { AuditApi } = require(join(outDir, "api.cjs"));

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const time = "2028-03-02T01:00:00Z";
const decideTime = "2028-03-02T04:00:00Z";
const reqHash = "a".repeat(64);
const hashB = "b".repeat(64);
const hashC = "c".repeat(64);
const originalDue = "2028-02-29";
const requestedDue = "2028-03-20";
const secondRequestedDue = "2028-04-05";

const requestBody = {
  reason: "供應商延後交付合成佐證",
  interim_controls: "每日人工覆核並留存紀錄",
  residual_risk: "人工覆核仍可能漏件",
  requested_due_on: requestedDue,
};
const approveBody = { decision: "approve", note: "已獨立核對暫時控制" };
const rejectBody = { decision: "reject", note: "暫時控制證據不足，退回沿用原期限" };

const sample = {
  id: id(9),
  source: { id: id(10), aggregate_type: "invoice", aggregate_id: id(6), occurred_at: time, action: "合成事件", outcome: "success", classification: "internal" },
  source_sha256: hashC, selection_reason: "合成選樣", captured_by: id(2), captured_at: time, collection_minutes: 5,
};
const paper = {
  id: id(11), sample_ids: [sample.id], title: "合成底稿", procedure: "核對原件", conclusion: "待改善",
  created_at: time, created_by: id(2),
};
const baseFinding = {
  id: id(7), title: "需補核決佐證", description: "請提供合成改善紀錄", severity: "high", due_on: originalDue,
  owner_id: id(5), responsible_unit: "finance", state: "open", submissions: [], reviews: [],
};
const planFinding = (overrides = {}) => ({
  ...baseFinding, workpaper_id: paper.id, created_by: id(2), created_at: time, ...overrides,
});
const assignment = (overrides = {}) => ({
  ...baseFinding, plan_id: id(1), version: 5, ...overrides,
});
const makePlan = (n, title, overrides = {}) => ({
  id: id(n), tenant_id: id(4), version: 5, title, kind: "annual", state: "fieldwork",
  lead_id: id(2), reviewer_id: id(3), objective: title + "查核目的", policy_status: "TBD",
  period_start: "2028-01-01", period_end: "2028-03-01", created_at: time, updated_at: time,
  scopes: [{ aggregate_type: "invoice", aggregate_id: id(6) }], scope_sha256: hashC,
  approval: { actor_id: id(3), at: time, scope_sha256: hashC, note: "核定" },
  samples: [sample], workpapers: [paper], findings: [planFinding()], evidence_pack: null, report: null,
  allowed_actions: [], // The server returns no action name for deciding an extension.
  ...overrides,
});

const extId = id(21);
const extId2 = id(22);
const makeEntry = (overrides = {}) => ({
  id: extId, actor_id: id(5), at: time,
  due_on: originalDue, effective_due_on: originalDue, original_overdue: true, effective_overdue: true,
  ...requestBody, sha256: reqHash, decision: null,
  ...overrides,
});
const emptyExt = (overrides = {}) => ({
  plan_id: id(1), version: 5, finding_id: id(7), state: "open",
  due_on: originalDue, effective_due_on: originalDue, original_overdue: true, effective_overdue: true,
  pending_id: null, extensions: [], policy_status: "TBD",
  ...overrides,
});
const pendingExt = (overrides = {}) => emptyExt({
  version: 6, pending_id: extId, extensions: [makeEntry()], ...overrides,
});
const approvedExt = (overrides = {}) => emptyExt({
  version: 7, effective_due_on: requestedDue, original_overdue: true, effective_overdue: false, pending_id: null,
  extensions: [makeEntry({
    decision: {
      decision: "approve", note: approveBody.note, actor_id: id(3), at: decideTime,
      request_sha256: reqHash, due_on: originalDue, effective_due_on: originalDue,
      original_overdue: true, effective_overdue: true,
    },
  })],
  ...overrides,
});
const rejectedExt = (overrides = {}) => emptyExt({
  version: 7, effective_due_on: originalDue, original_overdue: true, effective_overdue: true, pending_id: null,
  extensions: [makeEntry({
    decision: {
      decision: "reject", note: rejectBody.note, actor_id: id(3), at: decideTime,
      request_sha256: reqHash, due_on: originalDue, effective_due_on: originalDue,
      original_overdue: true, effective_overdue: true,
    },
  })],
  ...overrides,
});

const workspace = (plans = [], assignments = []) => ({
  plans: plans.map(({ id, title, kind, state, version, lead_id, reviewer_id }) =>
    ({ id, title, kind, state, version, lead_id, reviewer_id })),
  assignments, reviewers: [], owners: [{ id: id(5), label: "合成責任人", responsible_unit: "finance" }], next_cursor: null,
});
const planPath = (pId = id(1)) => `/plans/${pId}`;
const extPath = (pId = id(1), fId = id(7)) => `/plans/${pId}/findings/${fId}/extensions`;
const decidePath = (pId = id(1), fId = id(7), eId = extId) => `${extPath(pId, fId)}/${eId}/decision`;

const text = () => document.body.textContent;
const notice = () => document.querySelector(".audit-workspace > section > [role=status]")?.textContent ?? "";
const alerts = () => [...document.querySelectorAll('[role=alert]')].map(el => el.textContent);
const button = label => [...document.querySelectorAll("button")].find(node => node.textContent.startsWith(label));
async function click(label) {
  const target = button(label);
  assert.ok(target && !target.matches(":disabled"), `Missing or disabled button: ${label}`);
  await act(async () => target.click());
}
async function openDetails(selector) {
  const details = document.querySelector(selector);
  assert.ok(details, `Missing details: ${selector}`);
  if (!details.open) await act(async () => details.querySelector("summary").click());
  return details;
}
function fillForm(submitLabel, fields) {
  const submit = button(submitLabel);
  assert.ok(submit && submit.form, `Missing form for: ${submitLabel}`);
  for (const [name, value] of Object.entries(fields)) {
    const el = submit.form.elements.namedItem(name);
    assert.ok(el, `Missing field ${name} in ${submitLabel}`);
    el.value = value;
  }
  return submit.form;
}

function transport(tenant = id(4), actor = id(5)) {
  const calls = [];
  const effects = new Map();
  const api = new AuditApi((url, init = {}) => {
    const { promise, resolve, reject } = Promise.withResolvers();
    calls.push({ method: init.method ?? "GET", url, init, resolve, reject });
    return promise;
  });
  function take(method, ...routes) {
    assert.deepEqual(
      calls.map(c => [c.method, c.url]),
      routes.map(route => [method, "/api/v1/audit" + route]),
    );
    return calls.splice(0);
  }
  async function read(...pairs) {
    const batch = take("GET", ...pairs.map(([route]) => route));
    await act(async () => batch.forEach(({ init, resolve }, index) => {
      assert.equal(init.body, undefined);
      resolve(Response.json(pairs[index][1]));
    }));
  }
  function get(route) {
    const [call] = take("GET", route);
    return {
      signal: call.init.signal,
      reply: (body, status = 200) => act(async () => call.resolve(Response.json(body, { status }))),
      fail: (err = new Error("網路失敗")) => act(async () => call.reject(err)),
    };
  }
  function post(route, expectedVersion, expectedBody) {
    const [call] = take("POST", route);
    const { body, headers } = call.init;
    const key = headers["Idempotency-Key"];
    assert.match(key, /^uc20:[\da-f-]{36}$/);
    assert.equal(headers["Content-Type"], "application/json");
    assert.equal(headers["If-Match"], `"${expectedVersion}"`);
    assert.deepEqual(JSON.parse(body), expectedBody);
    const wire = { body, headers, url: call.url };
    const accept = () => {
      const scope = JSON.stringify([tenant, actor, route, key]);
      const prior = effects.get(scope);
      if (prior) assert.deepEqual(wire, prior);
      else effects.set(scope, wire);
      return Boolean(prior);
    };
    const reply = response => act(async () => call.resolve(response));
    return {
      wire, key, accept,
      lose: failure => failure === "transport"
        ? act(async () => call.reject(new TypeError("synthetic transport detail")))
        : reply(new Response("{", { status: expectedBody.decision ? 200 : 201 })),
      receipt: (data, { status = expectedBody.decision ? 200 : 201, replayed = false } = {}) =>
        reply(Response.json(data, { status, headers: { "Idempotency-Replayed": String(replayed) } })),
      problem: (code, status, correlation_id = id(99)) =>
        reply(Response.json({ code, detail: code, correlation_id }, { status })),
      reply,
    };
  }
  return { api, take, read, get, post, effects, idle: () => take("GET") };
}

async function mountOwner(t, row = assignment(), now = "2028-03-02T02:00:00Z") {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: Date.parse(now) });
  const app = createRoot(document.querySelector("main"));
  const client = transport(id(4), id(5));
  t.after(async () => { await act(async () => app.unmount()); client.idle(); });
  const render = (api = client.api) => act(async () => app.render(createElement(AuditWorkbench, { api })));
  await render();
  await client.read(["/workspace", workspace([], [row])]);
  const details = await openDetails('[aria-label="我的缺失改善"] details');
  client.idle(); // No automatic extension GET before user clicks.
  return { ...client, details, render };
}

async function mountReviewer(t, plan = makePlan(1, "甲計畫"), extraPlans = [], now = "2028-03-02T02:00:00Z") {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: Date.parse(now) });
  const app = createRoot(document.querySelector("main"));
  const client = transport(id(4), id(3));
  t.after(async () => { await act(async () => app.unmount()); client.idle(); });
  const allPlans = [plan, ...extraPlans];
  const render = (api = client.api) => act(async () => app.render(createElement(AuditWorkbench, { api })));
  await render();
  await client.read(["/workspace", workspace(allPlans, [])]);
  await click(plan.title);
  await client.read([planPath(plan.id), plan]);
  const details = await openDetails(`#audit-finding-${plan.findings[0].id}`);
  client.idle(); // No automatic extension GET before user clicks.
  return { ...client, details, render, allPlans };
}

// 1. Owner normal request (open and returned) and non-requestable states (submitted, closed)
for (const state of ["open", "returned"]) {
  test(`owner requests extension in ${state} state on demand with exact DEV-19 contract`, async t => {
    const row = assignment({ state });
    const client = await mountOwner(t, row);
    assert.equal(button("查詢展延紀錄")?.disabled, false);
    assert.equal(button("送出展延核定"), undefined);
    await click("查詢展延紀錄");
    await client.get(extPath()).reply(emptyExt({ state }));
    assert.match(text(), /TBD/);
    assert.equal(button("送出展延核定"), undefined);
    assert.doesNotMatch(text(), /展延上限\s*\d+|最多\s*\d+\s*次|最長\s*\d+\s*天/);

    fillForm("送出展延申請", requestBody);
    await click("送出展延申請");
    const post = client.post(extPath(), 5, requestBody);
    assert.equal(post.accept(), false);
    await post.receipt({ extension: pendingExt({ state }) });
    await client.read(["/workspace", workspace([], [{ ...row, version: 6 }])]);

    assert.match(notice(), /已提交展延申請/);
    assert.equal(button("送出展延申請"), undefined); // hidden while pending
    assert.equal(button("送出展延核定"), undefined); // owner cannot decide
    assert.ok(text().includes(requestBody.reason));
    assert.ok(text().includes(requestBody.interim_controls));
    assert.ok(text().includes(requestBody.residual_risk));
    assert.ok(text().includes(requestedDue));
    assert.equal(client.effects.size, 1);
  });
}

for (const state of ["submitted", "closed"]) {
  test(`owner does not see extension request form in ${state} state`, async t => {
    const row = assignment({ state });
    const client = await mountOwner(t, row);
    await click("查詢展延紀錄");
    await client.get(extPath()).reply(emptyExt({ state }));
    assert.equal(button("送出展延申請"), undefined);
    assert.equal(button("送出展延核定"), undefined);
  });
}

// 2. Reviewer approve + overdue fact preserved (active and closed)
test("reviewer approves overdue extension, preserves original overdue fact, and shows both deadlines", async t => {
  const plan = makePlan(1, "甲計畫");
  const client = await mountReviewer(t, plan);
  await click("查詢展延紀錄");
  await client.get(extPath()).reply(pendingExt());

  assert.ok(text().includes(requestBody.reason));
  assert.ok(text().includes(requestBody.interim_controls));
  assert.ok(text().includes(requestBody.residual_risk));
  assert.match(text(), /原改善期限（UTC）\s*2028-02-29\s*·\s*已逾期/);
  assert.equal(button("送出展延申請"), undefined); // reviewer cannot request

  fillForm("送出展延核定", approveBody);
  await click("送出展延核定");
  const post = client.post(decidePath(), 6, approveBody);
  assert.equal(post.accept(), false);
  await post.receipt({ extension: approvedExt() });
  await client.read(["/workspace", workspace([{ ...plan, version: 7 }], [])], [planPath(), { ...plan, version: 7 }]);

  assert.match(notice(), /核定/);
  const content = text();
  assert.match(content, /原改善期限（UTC）\s*2028-02-29\s*·\s*已逾期/);
  assert.match(content, /展延後有效期限（UTC）\s*2028-03-20\s*·\s*未到期/);
  assert.ok(content.includes(approveBody.note));
  assert.ok(content.includes(reqHash));
  assert.ok(content.includes(id(3)));
  assert.ok(content.includes(decideTime));
  assert.equal(button("送出展延核定"), undefined);
});

test("closed finding with late-approved extension preserves original overdue fact", async t => {
  const closedFinding = planFinding({
    state: "closed",
    submissions: [{ id: id(12), actor_id: id(5), at: time, summary: "已補", evidence_text: "佐證", sha256: reqHash }],
    reviews: [{ decision: "close", submission_sha256: reqHash, note: "確認結案", actor_id: id(3), at: "2028-03-05T00:00:00Z" }],
  });
  const plan = makePlan(1, "甲計畫", { version: 9, findings: [closedFinding], allowed_actions: [] });
  const client = await mountReviewer(t, plan, [], "2028-03-10T00:00:00Z");
  await click("查詢展延紀錄");
  await client.get(extPath()).reply(approvedExt({ version: 9, state: "closed", original_overdue: true, effective_overdue: false }));
  assert.match(text(), /原改善期限（UTC）\s*2028-02-29\s*·\s*原期限已逾期/);
  assert.match(text(), /展延後有效期限（UTC）\s*2028-03-20/);
  assert.equal(button("送出展延核定"), undefined);
});

// 3. Reviewer reject keeps original deadline and allows a new request
test("reviewer rejects extension, keeps original deadline, and owner can submit a new request", async t => {
  const plan = makePlan(1, "甲計畫", { version: 6 });
  const reviewer = await mountReviewer(t, plan);
  await click("查詢展延紀錄");
  await reviewer.get(extPath()).reply(pendingExt());

  fillForm("送出展延核定", rejectBody);
  await click("送出展延核定");
  const decisionPost = reviewer.post(decidePath(), 6, rejectBody);
  await decisionPost.receipt({ extension: rejectedExt() });
  await reviewer.read(["/workspace", workspace([{ ...plan, version: 7 }], [])], [planPath(), { ...plan, version: 7 }]);

  assert.match(text(), /原改善期限（UTC）\s*2028-02-29\s*·\s*已逾期/);
  assert.match(text(), /目前有效期限（UTC）\s*2028-02-29（沿用原期限）/);
  assert.ok(text().includes(rejectBody.note));
  assert.equal(button("送出展延核定"), undefined);

  // Switch to owner and submit a subsequent extension request at version 7
  const owner = transport(id(4), id(5));
  await reviewer.render(owner.api);
  await owner.read(["/workspace", workspace([], [assignment({ version: 7 })])]);
  await openDetails('[aria-label="我的缺失改善"] details');
  await click("查詢展延紀錄");
  await owner.get(extPath()).reply(rejectedExt());
  assert.ok(text().includes(rejectBody.note));
  const nextBody = { ...requestBody, reason: "再次申請理由", requested_due_on: secondRequestedDue };
  fillForm("送出展延申請", nextBody);
  await click("送出展延申請");
  const reqPost = owner.post(extPath(), 7, nextBody);
  const nextExt = emptyExt({
    version: 8, pending_id: extId2,
    extensions: [
      rejectedExt().extensions[0],
      makeEntry({ id: extId2, ...nextBody, sha256: hashB, decision: null }),
    ],
  });
  await reqPost.receipt({ extension: nextExt });
  await owner.read(["/workspace", workspace([], [assignment({ version: 8 })])]);
  assert.match(notice(), /已提交展延申請/);
  assert.ok(text().includes(secondRequestedDue));
  assert.ok(text().includes(rejectBody.note));
  owner.idle();
});

// 4. Permission boundaries & server refusals
for (const [label, plan, entry] of [
  ["the lead", { state: "evidence_ready", allowed_actions: ["create_audit_workpaper", "create_audit_finding"] }],
  ["a reviewer who is the responsible person", { reviewer_id: id(5) }],
  ["a reviewer who made the request", {}, { actor_id: id(3) }],
  ["a reviewer who is also the lead", { lead_id: id(3) }],
  ["a reported plan", { state: "reported" }],
  ["a plan without the workpaper that identifies the lead", { workpapers: [] }],
]) {
  test(`plan detail hides decision controls for ${label}`, async t => {
    const client = await mountReviewer(t, makePlan(1, "甲計畫", plan));
    await click("查詢展延紀錄");
    await client.get(extPath()).reply(pendingExt({ extensions: [makeEntry(entry)] }));
    assert.ok(text().includes(requestBody.reason));
    assert.equal(button("送出展延核定"), undefined);
    assert.equal(button("送出展延申請"), undefined);
    assert.match(text(), /無核定權限/);
  });
}

for (const [code, status, expectedText] of [
  ["AUTHORIZATION_DENIED", 403, /權限/],
  ["AUDIT_INDEPENDENT_REVIEW_REQUIRED", 403, /獨立內稽/],
  ["AUDIT_FINDING_NOT_FOUND", 404, /缺失/],
  ["AUDIT_EXTENSION_PENDING", 409, /待核定/],
  ["AUDIT_EXTENSION_DECIDED", 409, /已完成核定|已決定/],
  ["AUDIT_EXTENSION_DUE_DATE_INVALID", 422, /新期限/],
]) {
  test(`decision server refusal ${status} ${code} shows reason and preserves state`, async t => {
    const plan = makePlan(1, "甲計畫");
    const client = await mountReviewer(t, plan);
    await click("查詢展延紀錄");
    await client.get(extPath()).reply(pendingExt());
    const form = fillForm("送出展延核定", approveBody);
    await click("送出展延核定");
    await client.post(decidePath(), 6, approveBody).problem(code, status);
    assert.match(alerts().join(" "), expectedText);
    assert.ok(alerts().join(" ").includes(id(99)));
    assert.equal(notice(), "");
    assert.equal(form.elements.namedItem("note").value, approveBody.note);
    assert.doesNotMatch(text(), /展延後有效期限/);
  });
}

test("reloading extension history on 403 clears previously displayed data", async t => {
  const client = await mountReviewer(t, makePlan(1, "甲計畫"));
  await click("查詢展延紀錄");
  await client.get(extPath()).reply(pendingExt());
  assert.ok(text().includes(requestBody.reason));
  await click("重新查詢展延");
  await client.get(extPath()).reply({ code: "AUTHORIZATION_DENIED", correlation_id: id(98) }, 403);
  assert.ok(!text().includes(requestBody.reason));
  assert.equal(button("送出展延核定"), undefined);
  assert.ok(alerts().join(" ").includes(id(98)));
});

// 5. Version conflict (412)
test("request 412 STALE_AGGREGATE_VERSION keeps draft and does not change data", async t => {
  const client = await mountOwner(t);
  await click("查詢展延紀錄");
  await client.get(extPath()).reply(emptyExt());
  const form = fillForm("送出展延申請", requestBody);
  await click("送出展延申請");
  await client.post(extPath(), 5, requestBody).problem("STALE_AGGREGATE_VERSION", 412);
  assert.match(alerts().join(" "), /資料已更新/);
  assert.ok(alerts().join(" ").includes(id(99)));
  assert.equal(form.elements.namedItem("reason").value, requestBody.reason);
  assert.equal(notice(), "");
  assert.doesNotMatch(text(), /已提交展延申請/);
});

test("decision 412 STALE_AGGREGATE_VERSION keeps draft and does not change data", async t => {
  const client = await mountReviewer(t);
  await click("查詢展延紀錄");
  await client.get(extPath()).reply(pendingExt());
  const form = fillForm("送出展延核定", approveBody);
  await click("送出展延核定");
  await client.post(decidePath(), 6, approveBody).problem("STALE_AGGREGATE_VERSION", 412);
  assert.match(alerts().join(" "), /資料已更新/);
  assert.ok(alerts().join(" ").includes(id(99)));
  assert.equal(form.elements.namedItem("note").value, approveBody.note);
  assert.equal(notice(), "");
  assert.doesNotMatch(text(), /展延後有效期限/);
});

// 6. Lost response retry preserves exact Idempotency-Key and original If-Match version
for (const failure of ["transport", "invalid JSON"]) {
  test(`owner extension request retries after lost ${failure} with same key and original version`, async t => {
    const client = await mountOwner(t);
    await click("查詢展延紀錄");
    await client.get(extPath()).reply(emptyExt());
    fillForm("送出展延申請", requestBody);
    await click("送出展延申請");
    const first = client.post(extPath(), 5, requestBody);
    assert.equal(first.accept(), false);
    await first.lose(failure);
    assert.match(text(), /結果未知/);
    assert.equal(notice(), "");

    // Reload to a newer version (v13) where request form is still available
    await click("重新載入");
    await client.read(["/workspace", workspace([], [assignment({ version: 13 })])]);
    await openDetails('[aria-label="我的缺失改善"] details');
    assert.match(text(), /原版本 5/);
    await click("查詢展延紀錄");
    await client.get(extPath()).reply(emptyExt({ version: 13 }));

    // Edited retry must be blocked without sending a POST
    fillForm("送出展延申請", { ...requestBody, reason: "修改後理由" });
    await click("送出展延申請");
    client.idle();
    assert.match(alerts().join(" "), /不能改用其他內容重試/);

    // Exact unchanged retry reuses exact key & original If-Match: "5"
    fillForm("送出展延申請", requestBody);
    await click("送出展延申請");
    const retry = client.post(extPath(), 5, requestBody);
    assert.deepEqual(retry.wire, first.wire);
    assert.equal(retry.accept(), true);
    await retry.receipt({ extension: pendingExt({ version: 6 }) }, { replayed: true });
    await client.read(["/workspace", workspace([], [assignment({ version: 13 })])]);
    assert.match(notice(), /原請求回執/);
    assert.doesNotMatch(text(), /結果未知/);
    assert.equal(client.effects.size, 1);
  });

  test(`reviewer extension decision retries after lost ${failure} with same key and original version`, async t => {
    const plan = makePlan(1, "甲計畫");
    const client = await mountReviewer(t, plan);
    await click("查詢展延紀錄");
    await client.get(extPath()).reply(pendingExt());
    fillForm("送出展延核定", approveBody);
    await click("送出展延核定");
    const first = client.post(decidePath(), 6, approveBody);
    assert.equal(first.accept(), false);
    await first.lose(failure);
    assert.match(text(), /結果未知/);
    assert.equal(notice(), "");

    // Reload to a newer version (v13)
    await click("重新載入");
    await client.read(["/workspace", workspace([{ ...plan, version: 13 }], [])], [planPath(), { ...plan, version: 13 }]);
    await openDetails(`#audit-finding-${plan.findings[0].id}`);
    assert.match(text(), /原版本 6/);
    await click("查詢展延紀錄");
    await client.get(extPath()).reply(pendingExt({ version: 13 }));

    // Edited retry blocked
    fillForm("送出展延核定", { ...approveBody, note: "修改後說明" });
    await click("送出展延核定");
    client.idle();
    assert.match(alerts().join(" "), /不能改用其他內容重試/);

    // Exact unchanged retry reuses exact key & original If-Match: "6"
    fillForm("送出展延核定", approveBody);
    await click("送出展延核定");
    const retry = client.post(decidePath(), 6, approveBody);
    assert.deepEqual(retry.wire, first.wire);
    assert.equal(retry.accept(), true);
    await retry.receipt({ extension: approvedExt({ version: 7 }) }, { replayed: true });
    await client.read(["/workspace", workspace([{ ...plan, version: 13 }], [])], [planPath(), { ...plan, version: 13 }]);
    assert.match(notice(), /原請求回執/);
    assert.doesNotMatch(text(), /結果未知/);
    assert.equal(client.effects.size, 1);
  });
}

// The command was stored and only its response was lost. A new read then shows
// the stored result, which must not take away the only way to replay the original.
test("owner can replay a stored request after the history shows it as pending", async t => {
  const client = await mountOwner(t);
  await click("查詢展延紀錄");
  await client.get(extPath()).reply(emptyExt());
  fillForm("送出展延申請", requestBody);
  await click("送出展延申請");
  const first = client.post(extPath(), 5, requestBody);
  first.accept();
  await first.lose("transport");
  await click("重新載入");
  await client.read(["/workspace", workspace([], [assignment({ version: 6 })])]);
  await openDetails('[aria-label="我的缺失改善"] details');
  await click("查詢展延紀錄");
  await client.get(extPath()).reply(pendingExt());
  assert.match(text(), /原版本 5/);

  fillForm("送出展延申請", requestBody);
  await click("送出展延申請");
  const retry = client.post(extPath(), 5, requestBody);
  assert.deepEqual(retry.wire, first.wire);
  assert.equal(retry.accept(), true);
  await retry.receipt({ extension: pendingExt() }, { replayed: true });
  await client.read(["/workspace", workspace([], [assignment({ version: 6 })])]);
  assert.match(notice(), /原請求回執/);
  assert.doesNotMatch(text(), /結果未知/);
  assert.equal(button("送出展延申請"), undefined);
  assert.equal(client.effects.size, 1);
});

test("reviewer can replay a stored decision after the history shows it as decided", async t => {
  const plan = makePlan(1, "甲計畫", { version: 6 });
  const client = await mountReviewer(t, plan);
  await click("查詢展延紀錄");
  await client.get(extPath()).reply(pendingExt());
  fillForm("送出展延核定", approveBody);
  await click("送出展延核定");
  const first = client.post(decidePath(), 6, approveBody);
  first.accept();
  await first.lose("transport");
  const saved = { ...plan, version: 7 };
  await click("重新載入");
  await client.read(["/workspace", workspace([saved])], [planPath(), saved]);
  await openDetails(`#audit-finding-${id(7)}`);
  await click("查詢展延紀錄");
  await client.get(extPath()).reply(approvedExt());
  assert.match(text(), /原版本 6/);

  fillForm("送出展延核定", approveBody);
  await click("送出展延核定");
  const retry = client.post(decidePath(), 6, approveBody);
  assert.deepEqual(retry.wire, first.wire);
  assert.equal(retry.accept(), true);
  await retry.receipt({ extension: approvedExt() }, { replayed: true });
  await client.read(["/workspace", workspace([saved])], [planPath(), saved]);
  assert.match(notice(), /原請求回執/);
  assert.doesNotMatch(text(), /結果未知/);
  assert.equal(button("送出展延核定"), undefined);
  assert.equal(client.effects.size, 1);
});

// 7. Strict matchesReceipt validation (MUST NOT fall through to return true)
for (const [label, receipt] of [
  ["missing extension wrapper", {}],
  ["wrong plan_id", { extension: pendingExt({ plan_id: id(99) }) }],
  ["wrong finding_id", { extension: pendingExt({ finding_id: id(99) }) }],
  ["wrong version", { extension: pendingExt({ version: 9 }) }],
  ["wrong policy_status", { extension: pendingExt({ policy_status: "APPROVED" }) }],
  ["missing pending_id", { extension: pendingExt({ pending_id: null }) }],
  ["wrong reason", { extension: pendingExt({ extensions: [makeEntry({ reason: "其他理由" })] }) }],
  ["wrong interim_controls", { extension: pendingExt({ extensions: [makeEntry({ interim_controls: "其他控制" })] }) }],
  ["wrong residual_risk", { extension: pendingExt({ extensions: [makeEntry({ residual_risk: "其他風險" })] }) }],
  ["wrong requested_due_on", { extension: pendingExt({ extensions: [makeEntry({ requested_due_on: "2028-04-01" })] }) }],
  ["changed original deadline", { extension: pendingExt({ due_on: "2028-03-01" }) }],
  ["deadline moved before approval", { extension: pendingExt({ effective_due_on: requestedDue }) }],
]) {
  test(`request receipt rejects ${label} and stays unknown`, async t => {
    const client = await mountOwner(t);
    await click("查詢展延紀錄");
    await client.get(extPath()).reply(emptyExt());
    fillForm("送出展延申請", requestBody);
    await click("送出展延申請");
    await client.post(extPath(), 5, requestBody).receipt(receipt);
    assert.equal(notice(), "");
    assert.match(text(), /結果未知/);
    assert.doesNotMatch(text(), /已提交展延申請/);
  });
}

for (const [label, receipt] of [
  ["wrong plan_id", { extension: approvedExt({ plan_id: id(99) }) }],
  ["wrong finding_id", { extension: approvedExt({ finding_id: id(99) }) }],
  ["wrong version", { extension: approvedExt({ version: 8 }) }],
  ["wrong extension_id", { extension: approvedExt({ extensions: [makeEntry({ id: id(88), decision: approvedExt().extensions[0].decision })] }) }],
  ["non-null pending_id", { extension: approvedExt({ pending_id: extId }) }],
  ["wrong decision", { extension: approvedExt({ extensions: [makeEntry({ decision: { ...approvedExt().extensions[0].decision, decision: "reject" } })] }) }],
  ["wrong note", { extension: approvedExt({ extensions: [makeEntry({ decision: { ...approvedExt().extensions[0].decision, note: "竄改說明" } })] }) }],
  ["wrong request_sha256", { extension: approvedExt({ extensions: [makeEntry({ decision: { ...approvedExt().extensions[0].decision, request_sha256: hashB } })] }) }],
  ["wrong effective_due_on on approve", { extension: approvedExt({ effective_due_on: originalDue }) }],
  ["changed original deadline", { extension: approvedExt({ due_on: "2028-03-01" }) }],
  ["missing decision", { extension: approvedExt({ extensions: [makeEntry({ decision: null })] }) }],
]) {
  test(`decision receipt rejects ${label} and stays unknown`, async t => {
    const client = await mountReviewer(t);
    await click("查詢展延紀錄");
    await client.get(extPath()).reply(pendingExt());
    fillForm("送出展延核定", approveBody);
    await click("送出展延核定");
    await client.post(decidePath(), 6, approveBody).receipt(receipt);
    assert.equal(notice(), "");
    assert.match(text(), /結果未知/);
    assert.doesNotMatch(text(), /展延後有效期限/);
  });
}

// The receipt is consistent in itself but is not the request the reviewer read.
for (const [label, entry] of [
  ["content", { reason: "核定後才出現的理由", sha256: hashB }],
  ["requested date", { requested_due_on: secondRequestedDue, sha256: hashB }],
]) {
  test(`decision receipt for a request with other ${label} is not shown as saved`, async t => {
    const client = await mountReviewer(t);
    await click("查詢展延紀錄");
    await client.get(extPath()).reply(pendingExt());
    fillForm("送出展延核定", approveBody);
    await click("送出展延核定");
    const [row] = approvedExt().extensions;
    await client.post(decidePath(), 6, approveBody).receipt({ extension: approvedExt({
      effective_due_on: entry.requested_due_on ?? requestedDue,
      extensions: [{ ...row, ...entry, decision: { ...row.decision, request_sha256: hashB } }],
    }) });
    assert.equal(notice(), "");
    assert.match(alerts().join(" "), /不符/);
    assert.doesNotMatch(text(), /展延後有效期限|核定後才出現的理由/);
  });
}

test("reject decision receipt rejects modified effective_due_on", async t => {
  const client = await mountReviewer(t);
  await click("查詢展延紀錄");
  await client.get(extPath()).reply(pendingExt());
  fillForm("送出展延核定", rejectBody);
  await click("送出展延核定");
  await client.post(decidePath(), 6, rejectBody).receipt({
    extension: rejectedExt({ effective_due_on: requestedDue }),
  });
  assert.equal(notice(), "");
  assert.match(text(), /結果未知/);
  assert.doesNotMatch(text(), /展延後有效期限/);
  assert.ok(!text().includes(decideTime));
  assert.ok(!text().includes(rejectBody.note));
});

test("mismatched GET extension response is rejected before display", async t => {
  const client = await mountReviewer(t);
  await click("查詢展延紀錄");
  await client.get(extPath()).reply(pendingExt({ finding_id: id(88) }));
  assert.ok(!text().includes(requestBody.reason));
  assert.match(alerts().join(" "), /不符/);
});

// 8. Identity switch & plan switch isolation (including late GET and late POST)
for (const outcome of ["success", "failure"]) {
  test(`identity switch clears owner extension draft and ignores late POST ${outcome}`, async t => {
    const first = await mountOwner(t);
    await click("查詢展延紀錄");
    await first.get(extPath()).reply(emptyExt());
    fillForm("送出展延申請", requestBody);
    await click("送出展延申請");
    const oldPost = first.post(extPath(), 5, requestBody);

    const second = transport(id(4), id(55));
    await first.render(second.api);
    await second.read(["/workspace", workspace([], [assignment({ id: id(77), title: "新使用者缺失" })])]);
    assert.ok(!text().includes(requestBody.reason));
    await openDetails('[aria-label="我的缺失改善"] details');
    await click("查詢展延紀錄");
    await second.get(extPath(id(1), id(77))).reply(emptyExt({ finding_id: id(77) }));
    fillForm("送出展延申請", { ...requestBody, reason: "新使用者草稿" });

    if (outcome === "success") await oldPost.receipt({ extension: pendingExt() });
    else await oldPost.lose("transport");

    assert.equal(notice(), "");
    assert.equal(button("送出展延申請").form.elements.namedItem("reason").value, "新使用者草稿");
    assert.ok(!text().includes(requestBody.reason));
    second.idle();
  });

  test(`plan switch clears reviewer extension draft and ignores late POST ${outcome}`, async t => {
    const planA = makePlan(1, "甲計畫");
    const planB = makePlan(2, "乙計畫", { findings: [planFinding({ id: id(8), title: "乙計畫缺失" })] });
    const client = await mountReviewer(t, planA, [planB]);
    await click("查詢展延紀錄");
    await client.get(extPath(planA.id, id(7))).reply(pendingExt());
    fillForm("送出展延核定", approveBody);
    await click("送出展延核定");
    const oldPost = client.post(decidePath(planA.id, id(7), extId), 6, approveBody);

    await click("乙計畫");
    await client.read([planPath(planB.id), planB]);
    assert.ok(!text().includes(requestBody.reason));
    await openDetails(`#audit-finding-${id(8)}`);
    await click("查詢展延紀錄");
    await client.get(extPath(planB.id, id(8))).reply(pendingExt({ plan_id: planB.id, finding_id: id(8), extensions: [makeEntry({ id: extId2, reason: "乙計畫展延理由" })], pending_id: extId2 }));
    fillForm("送出展延核定", { decision: "reject", note: "乙計畫草稿" });

    if (outcome === "success") await oldPost.receipt({ extension: approvedExt() });
    else await oldPost.lose("transport");

    assert.equal(notice(), "");
    assert.ok(text().includes("乙計畫展延理由"));
    assert.ok(!text().includes(requestBody.reason));
    assert.equal(button("送出展延核定").form.elements.namedItem("note").value, "乙計畫草稿");
  });
}

test("late extension GET from previous identity cannot overwrite current user view", async t => {
  const first = await mountOwner(t);
  await click("查詢展延紀錄");
  const oldGet = first.get(extPath());

  const second = transport(id(4), id(55));
  await first.render(second.api);
  await second.read(["/workspace", workspace([], [assignment({ id: id(77), title: "新使用者缺失" })])]);
  await openDetails('[aria-label="我的缺失改善"] details');
  await click("查詢展延紀錄");
  const newGet = second.get(extPath(id(1), id(77)));
  assert.equal(oldGet.signal.aborted, true);
  await newGet.reply(emptyExt({ finding_id: id(77) }));
  await oldGet.reply(pendingExt({ extensions: [makeEntry({ reason: "舊使用者機密理由" })] }));

  assert.ok(!text().includes("舊使用者機密理由"));
  second.idle();
});
