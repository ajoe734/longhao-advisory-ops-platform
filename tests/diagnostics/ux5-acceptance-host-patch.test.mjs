import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test, { after, before } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const base = "593d15abe76e1d1dad681184af57789ed136bd7f";
const repo = fileURLToPath(new URL("../../", import.meta.url));
const patch = join(repo, "project/ux-v5-evidence/UX5-SUBSCRIPTION/acceptance-host.patch");
const original = "tests/diagnostics/ux5-acceptance-command-reentry.test.mjs";
const baseline = process.env.UX5_BASELINE === "1";
const root = mkdtempSync(join(tmpdir(), "ux5-acceptance-"));
const admin = join(root, "apps/admin");
const require = createRequire(join(repo, "apps/admin/package.json"));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
let code;

after(() => rmSync(root, { recursive: true, force: true }));
before(async () => {
  // No checkout, server or browser. Only the dependency directory is shared.
  const archive = execFileSync("git", ["archive", base, "apps/admin", original], {
    cwd: repo, maxBuffer: 16 * 1024 * 1024,
  });
  execFileSync("tar", ["-xf", "-"], { cwd: root, input: archive });
  if (!baseline) {
    assert.ok(readFileSync(patch, "utf8").startsWith("Base-commit: " + base + "\n"));
    const apply = (...args) => execFileSync("git", ["apply", ...args, patch], {
      cwd: root, encoding: "utf8", env: { PATH: process.env.PATH, GIT_CEILING_DIRECTORIES: tmpdir() },
    });
    assert.deepEqual(apply("--numstat").trim().split("\n").map(line => line.split("\t")[2]).sort(), [
      "apps/admin/src/features/contracts_entitlements/AcceptanceWorkbench.tsx",
      "apps/admin/src/features/contracts_entitlements/acceptanceCommand.ts",
      "apps/admin/src/features/contracts_entitlements/api.ts",
      "apps/admin/src/screens/onboarding.tsx",
      "apps/admin/src/screens/subscriptions.tsx",
    ]);
    apply("--check", "--whitespace=error");
    apply("--whitespace=error");
    assert.deepEqual(readFileSync(join(root, original)), readFileSync(join(repo, original)));
  }
  symlinkSync(realpathSync(join(repo, "apps/admin/node_modules")), join(admin, "node_modules"), "dir");
  const entry = join(admin, "src/acceptance-host.jsx");
  const [bundle] = await build({
    root: admin, configFile: false, logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [{
      name: "acceptance-host",
      resolveId(id) { if (id === entry) return id; },
      load(id) {
        if (id === entry) return `
          import React from "react";
          import { flushSync } from "react-dom";
          import { createRoot } from "react-dom/client";
          import { authorizedFetch } from "./shell/runtime";
          import { App } from "./App";
          import { SubscriptionApplicationScreen } from "./screens/subscriptions";
          const root = createRoot(document.getElementById("root"));
          window.authorize = authorizedFetch;
          window.renderApp = () => flushSync(() => root.render(<App />));
          window.render = (props, copies) => flushSync(() => root.render(
            Array.from({ length: copies }, (_, key) => <SubscriptionApplicationScreen key={key} {...props} />)
          ));
          window.unmount = () => root.unmount();
        `;
      },
    }],
    build: { write: false, lib: { entry, formats: ["iife"], name: "HostTest" } },
  });
  code = bundle.output.find(item => item.type === "chunk").code;
});

if (!baseline) test("DEV-3 unchanged in the patched archive", t => {
  const env = { ...process.env };
  delete env.NODE_TEST_CONTEXT;
  const tap = execFileSync(process.execPath, ["--test", "--test-reporter=tap", original],
    { cwd: root, encoding: "utf8", env });
  assert.match(tap, /# tests 21\n# suites 0\n# pass 21\n# fail 0\n# cancelled 0\n# skipped 0\n# todo 0/);
  t.diagnostic("DEV-3 21/21, skipped 0");
});

const uuid = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const a = uuid(1), b = uuid(2), at = "2026-12-21T06:00:00Z";
const actor = {
  actor_type: "human", actor_id: uuid(3), key: "acceptor", authorization: "synthetic-acceptor",
  roles: ["cms_operator", "company_acceptor"], label: "合成承接人", group: "合成",
};
const application = {
  id: a, tenant_id: uuid(4), version: 7, created_at: at, updated_at: at, allowed_actions: ["withdraw_application"],
  customer_id: uuid(5), package_version_id: uuid(6), state: "review_in_progress",
  customer_signed_at: at, customer_signature_id: uuid(7), company_accepted_at: null, contract_id: null,
  kyc_status: "approved", kyc_submission_id: uuid(8), suitability_status: "suitable",
  suitability_assessment_id: uuid(9), business_clearance: "approved", business_clearance_id: uuid(10),
  payment_status: "pending",
};
const progress = {
  application_id: a, application_version: application.version, state: application.state,
  plan_id: "standard_member", policy_status: "TBD", package_version_id: uuid(6),
  package_sha256: null, fixed_total: null, portfolios: [], shared_model_ref: null,
  preceding_contract_id: null, handoff_id: null, evaluation_version: null,
  customer_signature: { state: "verified", at, id: uuid(7) },
  checks: { kyc: "passed", suitability: "passed", business_clearance: "passed" },
  company_acceptance: "pending", contract_id: null, contract_state: null, effective_at: null,
  payment: { state: "pending", id: null }, entitlement: { state: "locked", active_ids: [] },
  legendflow: { state: "pending", receipt: null }, can_withdraw: false,
};
const receipt = {
  id: uuid(11), tenant_id: application.tenant_id, application_id: a, actor_id: actor.actor_id,
  version: 1, decision: "accept", allowed_actions: [], decided_at: at, created_at: at, updated_at: at,
  decision_evidence_ids: [uuid(7)], intended_effective_at: at, contract_id: uuid(12),
};
const read = (overrides = {}, etag) => {
  const row = { ...application, ...overrides };
  return Response.json(row, { headers: { ETag: etag ?? '"' + row.version + '"' } });
};
const success = (overrides = {}) => Response.json({
  ...receipt, ...(overrides.decision && overrides.decision !== "accept" && { intended_effective_at: null }), ...overrides,
},
  { headers: { ETag: '"1"', "Idempotency-Replayed": "false" } });
const problem = status => Response.json({
  status, code: status === 412 ? "stale_version" : "synthetic_failure", correlation_id: uuid(status),
  detail: "合成錯誤", retryable: false, ...(status === 412 && { current_version: 8 }),
}, { status });
const labels = { accept: "接受", reject: "拒絕（含已收款需觸發退款工作）", request_changes: "要求補件" };
const actions = Object.keys(labels);
const path = id => "/api/v1/applications/" + id;

async function until(check, description) {
  for (let i = 0; i < 150; ++i) {
    if (check()) return;
    await delay(10);
  }
  assert.fail("missing " + description);
}

function host(t, { get = id => read({ id }), post = () => success(), copies = 1, identity = actor, app = false } = {}) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://synthetic.invalid/admin/?as=acceptor#/applications/" + a, runScripts: "outside-only", pretendToBeVisual: true,
  });
  const { document } = window;
  const reads = [], posts = [], unexpected = [];
  window.Headers = Headers;
  window.fetch = async (url, init = {}) => {
    const headers = new Headers(init.headers);
    const method = init.method ?? "GET";
    const request = { url, method, headers, body: init.body };
    if (app && method === "GET" && url === "/internal/platform/dev-identities") return Response.json({ items: [actor] });
    if (app && method === "GET" && url === "/health/ready") return Response.json({
      status: "degraded", loaded_modules: 2, modules: ["M01", "M02"].map(module_id => ({ module_id, status: "loaded" })),
    });
    for (const id of [a, b]) {
      if (url === path(id) + "/company-acceptance" && method === "POST") {
        posts.push(request);
        return post(request);
      }
      if (method !== "GET" || init.body || headers.has("If-Match") || headers.has("Idempotency-Key")) continue;
      if (url === path(id)) {
        reads.push(request);
        return get(id, reads.length, request);
      }
      if (url === path(id) + "/suitability-assessments") return problem(403);
      if (url === "/api/v1/subscriptions/applications/" + id) return app && id === a ? Response.json(progress) : problem(404);
    }
    unexpected.push([method, url]);
    return problem(404);
  };
  window.eval(code);
  t.after(() => {
    window.unmount();
    window.close();
    assert.deepEqual(unexpected, []);
  });
  let fetcher = window.authorize(identity);
  function render(id, next = identity, session = fetcher) {
    identity = next;
    fetcher = session;
    window.render({ path: "/applications/" + id, template: "/applications/:id", identity, fetcher }, copies);
  }
  if (app) window.renderApp();
  else render(a);
  const forms = () => [...document.querySelectorAll(".m02-panel form")];
  function restart() {
    window.unmount();
    window.eval(code);
    render(a, identity, window.authorize(identity));
  }
  const ready = () => until(() => forms().length === copies, "acceptance form");
  const reason = (index = 0) => {
    const input = forms()[index].querySelector("input");
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, "  CASE_CHECK  ");
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  };
  const click = (action, index = 0) => {
    const button = [...forms()[index].querySelectorAll("button")].find(item => item.textContent === labels[action]);
    assert.ok(button, action);
    button.click();
  };
  const text = () => document.body.textContent;
  const waitFor = value => until(() => text().includes(value), value);
  const blocked = () => {
    assert.equal(document.querySelectorAll(".m02-panel form button:enabled").length, 0);
    for (const form of forms()) for (const button of form.querySelectorAll("button")) button.click();
  };
  const control = label => {
    const button = [...document.querySelectorAll("button:enabled")].find(item => item.textContent === label);
    assert.ok(button, label);
    button.click();
  };
  const settle = () => new Promise(resolve => window.requestAnimationFrame(resolve));
  return { window, document, render, restart, ready, forms, reason, click, text, waitFor, blocked, reads, posts, control, settle };
}

for (const action of actions) test("same turn and pending POST starting with " + action, async t => {
  const check = Promise.withResolvers(), send = Promise.withResolvers();
  const ui = host(t, { get: (_, n) => n === 1 ? read() : check.promise.then(() => read()), post: () => send.promise });
  await ui.ready();
  ui.reason();
  ui.click(action);
  ui.click(action);
  for (const other of actions) if (other !== action) ui.click(other);
  assert.equal(ui.posts.length, 0);
  check.resolve();
  await until(() => ui.posts.length > 0, "POST");
  t.diagnostic("M01 GET / M02 POST = " + ui.reads.length + "/" + ui.posts.length);
  assert.deepEqual([ui.reads.length, ui.posts.length], [2, 1]);
  const [request] = ui.posts;
  assert.equal(request.url, path(a) + "/company-acceptance");
  assert.equal(request.headers.get("Authorization"), actor.authorization);
  assert.equal(request.headers.get("If-Match"), '"7"');
  assert.match(request.headers.get("Idempotency-Key"), /^decide_company_acceptance:[\da-f-]{36}$/);
  const body = JSON.parse(request.body);
  const expected = { decision: action, reason_code: "CASE_CHECK", package_version_id: uuid(6), customer_signature_id: uuid(7) };
  if (action === "accept") {
    assert.ok(Number.isFinite(Date.parse(body.intended_effective_at)));
    Object.assign(expected, { kyc_submission_id: uuid(8), suitability_assessment_id: uuid(9),
      business_clearance_id: uuid(10), intended_effective_at: body.intended_effective_at, payment_condition_version: "payment-terms-2026.11" });
  }
  assert.deepEqual(body, expected);
  await ui.waitFor("處理中");
  ui.blocked();
  send.resolve(success({ decision: action, contract_id: action === "accept" ? uuid(12) : null }));
  await ui.waitFor("本次公司決策：" + action);
  assert.ok(ui.text().includes(receipt.id));
  ui.blocked();
  assert.deepEqual([ui.reads.length, ui.posts.length], [2, 1]);
});

test("two mounted hosts compete for the same case before the first await", async t => {
  const check = Promise.withResolvers();
  const ui = host(t, { copies: 2, get: (_, n) => n <= 2 ? read() : check.promise.then(() => read()) });
  await ui.ready();
  ui.reason(0);
  ui.reason(1);
  ui.click("accept", 0);
  ui.click("reject", 1);
  check.resolve();
  await until(() => ui.posts.length > 0, "POST");
  assert.deepEqual([ui.reads.length, ui.posts.length], [3, 1]);
  assert.equal(JSON.parse(ui.posts[0].body).decision, "accept");
});

for (const change of ["case", "role", "session"]) test("pending M01 cannot post after change of " + change, async t => {
  const late = Promise.withResolvers();
  const ui = host(t, {
    get: (id, n) => n === 2 ? late.promise : read({ id, customer_signature_id: n >= 3 ? uuid(17) : uuid(7) }),
    post: () => success({ application_id: change === "case" ? b : a, decision_evidence_ids: [uuid(17)] }),
  });
  await ui.ready();
  ui.reason();
  ui.click("reject");
  assert.equal(ui.reads.length, 2);
  if (change === "case") ui.render(b);
  if (change === "role") ui.render(a, { ...actor, roles: ["cms_operator"] });
  if (change === "session") ui.render(a, actor, ui.window.authorize(actor));
  await until(() => ui.reads.length === 3, "new session read");
  late.resolve(read());
  await ui.settle();
  assert.equal(ui.posts.length, 0);
  if (change === "role") {
    assert.match(ui.text(), /無權限/);
    assert.equal(ui.forms().length, 0);
    assert.ok(!ui.text().includes(uuid(7)));
  } else {
    await ui.waitFor(uuid(17));
    assert.equal(ui.forms()[0].querySelector("input").value, "");
    ui.reason();
    ui.click("accept");
    await until(() => ui.posts.length === 1, "independent decision");
    assert.equal(ui.posts[0].url, path(change === "case" ? b : a) + "/company-acceptance");
    assert.equal(JSON.parse(ui.posts[0].body).customer_signature_id, uuid(17));
    await ui.waitFor(receipt.id);
  }
});

test("late receipt stays with the original case and survives return to a lagging M01 read", async t => {
  const late = Promise.withResolvers();
  const ui = host(t, { post: () => late.promise });
  await ui.ready();
  ui.reason();
  ui.click("accept");
  await until(() => ui.posts.length === 1, "original POST");
  ui.render(b);
  await ui.ready();
  late.resolve(success());
  await ui.settle();
  assert.ok(!ui.text().includes(receipt.id));
  assert.doesNotMatch(ui.text(), /本次公司決策/);
  ui.render(a);
  await ui.waitFor(receipt.id);
  ui.blocked();
  assert.deepEqual(ui.reads.map(row => row.url), [a, a, b, a].map(path));
  assert.equal(ui.posts.length, 1);
});

for (const step of ["initial", "preflight", "POST", "non-JSON POST"]) test("authority lost at " + step, async t => {
  const ui = host(t, {
    get: (_, n) => step === "initial" || (step === "preflight" && n === 2) ? problem(404) : read(),
    post: () => step === "non-JSON POST" ? new Response(null, { status: 403 }) : problem(403),
  });
  if (step !== "initial") {
    await ui.ready();
    ui.reason();
    ui.click("request_changes");
  }
  await ui.waitFor("無權限");
  assert.equal(ui.forms().length, 0);
  assert.ok(!ui.text().includes(uuid(7)));
  assert.equal(ui.posts.length, step.endsWith("POST") ? 1 : 0);
});

test("authenticating a reader does not grant acceptance, and a customer has no workbench", async t => {
  const ui = host(t, { identity: { ...actor, roles: ["cms_operator"] } });
  await until(() => ui.reads.length === 1, "M01 read");
  await ui.settle();
  assert.equal(ui.forms().length, 0);
  ui.render(a, { ...actor, actor_type: "customer", roles: ["member"] });
  await ui.settle();
  assert.equal(ui.forms().length, 0);
  assert.deepEqual([ui.reads.length, ui.posts.length], [1, 0]);
});

for (const [name, projection] of [
  ["wrong case", () => read({ id: b })],
  ["wrong tenant", () => read({ tenant_id: uuid(50) })],
  ["wrong customer", () => read({ customer_id: uuid(51) })],
  ["missing ETag", () => read({}, "")],
  ["changed signature", () => read({ customer_signature_id: uuid(50) })],
  ["revoked clearance", () => read({ business_clearance: "denied" })],
  ["already decided", () => read({ state: "rejected", version: 8 })],
]) test("no POST on preflight with " + name, async t => {
  const ui = host(t, { get: (_, n) => n === 1 ? read() : projection() });
  await ui.ready();
  ui.reason();
  ui.click("accept");
  assert.equal(ui.reads.length, 2);
  await ui.settle();
  assert.equal(ui.posts.length, 0);
  assert.match(ui.text(), /無權限處理此公司|ui_unexpected_error|申辦內容已改變/);
});

for (const conflict of ["preflight", "412"]) test("version conflict at " + conflict + " preserves draft and requires a fresh decision", async t => {
  const ui = host(t, {
    get: (_, n) => read({ version: (n === 2 && conflict === "preflight") || n >= 4 ? 8 : 7 }),
    post: () => problem(412),
  });
  await ui.ready();
  ui.reason();
  ui.click("request_changes");
  await ui.waitFor("申辦內容已改變");
  assert.match(ui.text(), /原版本 7/);
  ui.blocked();
  ui.control("重載版本");
  await until(() => ui.reads.length === 3, "lagging version");
  await ui.settle();
  ui.blocked();
  ui.control("重載版本");
  await ui.waitFor("申辦版本 8");
  assert.equal(ui.forms()[0].querySelector("input").value.trim(), "CASE_CHECK");
  assert.equal(ui.forms()[0].querySelectorAll("button:enabled").length, 3);
  assert.equal(ui.posts.length, conflict === "412" ? 1 : 0);
  if (ui.posts.length) assert.equal(ui.posts[0].headers.get("If-Match"), '"7"');
  assert.deepEqual(ui.reads.map(row => row.url), Array(4).fill(path(a)));
});

for (const [name, post, reference] of [
  ["connection lost", () => { throw new TypeError("synthetic disconnect"); }],
  ["503", () => problem(503), uuid(503)],
  ["409 idempotency conflict", () => problem(409), uuid(409)],
  ["malformed reply", () => new Response("invalid")],
  ["unrelated receipt", () => success({ application_id: b })],
  ["mismatched signature", () => success({ decision_evidence_ids: [uuid(66)] })],
  ["another actor's receipt", () => success({ actor_id: uuid(50) })],
  ["unconfirmed response", () => Response.json(receipt, { status: 202, headers: { "X-Correlation-Id": uuid(202) } }), uuid(202)],
]) test("unknown " + name + " keeps original operation across reload and GET-only recovery", async t => {
  const ui = host(t, {
    get: (_, n) => n <= 3 ? read() : n === 4 ? read({ version: 8 })
      : read({ version: 9, state: "accepted", company_accepted_at: at, contract_id: uuid(12) }),
    post,
  });
  await ui.ready();
  ui.reason();
  ui.click("accept");
  await until(() => ui.posts.length === 1, "POST");
  const key = ui.posts[0].headers.get("Idempotency-Key");
  const check = () => {
    assert.match(ui.text(), /結果未知.*原版本 7/);
    assert.ok(ui.text().includes(key));
    assert.ok(!ui.text().includes(receipt.id));
    if (reference) assert.ok(ui.text().includes(reference));
    ui.blocked();
  };
  await ui.settle();
  check();
  ui.restart();
  await ui.ready();
  check();
  ui.control("查詢原筆");
  await ui.waitFor("申辦版本 8");
  check();
  ui.control("查詢原筆");
  await ui.waitFor("公司已承接");
  assert.match(ui.text(), /申辦版本 9/);
  assert.doesNotMatch(ui.text(), /本次公司決策/);
  ui.blocked();
  assert.deepEqual(ui.reads.map(row => row.url), Array(5).fill(path(a)));
  assert.equal(ui.posts.length, 1);
});

test("unresolved request cannot be disclosed or replaced by a different actor", async t => {
  const ui = host(t, { post: () => problem(503) });
  await ui.ready();
  ui.reason();
  ui.click("reject");
  await ui.waitFor("結果未知");
  const key = ui.posts[0].headers.get("Idempotency-Key");
  const other = { ...actor, key: "other", actor_id: uuid(91), authorization: "synthetic-other" };
  ui.render(a, other, ui.window.authorize(other));
  await ui.ready();
  assert.ok(!ui.text().includes(key) && !ui.text().includes(uuid(503)));
  ui.blocked();
  ui.render(a, actor, ui.window.authorize(actor));
  await ui.waitFor(key);
  ui.blocked();
  assert.equal(ui.posts.length, 1);
});

test("denied recovery read hides all details without forgetting the original operation", async t => {
  const ui = host(t, { get: (_, n) => n === 3 ? problem(403) : read(), post: () => problem(503) });
  await ui.ready();
  ui.reason();
  ui.click("reject");
  await ui.waitFor("結果未知");
  const key = ui.posts[0].headers.get("Idempotency-Key");
  ui.control("查詢原筆");
  await ui.waitFor("無權限");
  assert.ok(!ui.text().includes(key) && !ui.text().includes(uuid(503)));
  assert.equal(ui.forms().length, 0);
  ui.restart();
  await ui.waitFor(key);
  ui.blocked();
  assert.equal(ui.posts.length, 1);
});

test("App UI-04 deep link uses the same authorized command for mixed clicks", async t => {
  const ui = host(t, { app: true, post: () => success({ decision: "reject", contract_id: null }) });
  await ui.ready();
  assert.ok(ui.document.querySelector("#main .screen .m02-panel"));
  await until(() => ui.document.querySelector("#main .screen #subscription-progress"), "subscription alongside acceptance");
  ui.reason();
  for (const action of ["reject", "accept", "request_changes"]) ui.click(action);
  await until(() => ui.posts.length > 0, "routed command");
  t.diagnostic("App M01 GET / M02 POST = " + ui.reads.length + "/" + ui.posts.length);
  assert.deepEqual([ui.reads.length, ui.posts.length], [2, 1]);
  assert.equal(JSON.parse(ui.posts[0].body).decision, "reject");
  for (const request of [...ui.reads, ...ui.posts]) {
    assert.equal(request.headers.get("Authorization"), actor.authorization);
  }
  await ui.waitFor(receipt.id);
  ui.blocked();
});

test("confirmed return for changes can advance only after a fresh authorized version and a new click", async t => {
  const ui = host(t, {
    get: (_, n) => read({ version: n < 4 ? 7 : 8 }),
    post: request => JSON.parse(request.body).decision === "request_changes"
      ? success({ decision: "request_changes", contract_id: null }) : success({ id: uuid(20) }),
  });
  await ui.ready();
  ui.reason();
  ui.click("request_changes");
  await ui.waitFor(receipt.id);
  ui.blocked();
  ui.control("查詢原筆");
  await until(() => ui.reads.length === 3, "lagging GET");
  await ui.settle();
  ui.blocked();
  assert.ok(ui.text().includes(receipt.id));
  ui.control("查詢原筆");
  await ui.waitFor("申辦版本 8");
  assert.equal(ui.posts.length, 1);
  ui.reason();
  ui.click("accept");
  await ui.waitFor(uuid(20));
  assert.deepEqual(ui.posts.map(row => row.headers.get("If-Match")), ['"7"', '"8"']);
  assert.notEqual(ui.posts[0].headers.get("Idempotency-Key"), ui.posts[1].headers.get("Idempotency-Key"));
});

test("failed recovery GET retries the read only and retains the original identifier", async t => {
  const ui = host(t, { get: (_, n) => n === 3 ? problem(503) : read(), post: () => problem(503) });
  await ui.ready();
  ui.reason();
  ui.click("request_changes");
  await ui.waitFor("結果未知");
  const key = ui.posts[0].headers.get("Idempotency-Key");
  ui.control("查詢原筆");
  await ui.waitFor("重查申辦");
  ui.blocked();
  ui.control("重查申辦");
  await ui.waitFor(key);
  ui.blocked();
  assert.deepEqual([ui.reads.length, ui.posts.length], [4, 1]);
  assert.ok(!JSON.stringify(ui.window.sessionStorage).includes("CASE_CHECK"));
  assert.ok(!JSON.stringify(ui.window.sessionStorage).includes(actor.authorization));
});

test("a tab unable to save the recovery marker never issues a command", async t => {
  const ui = host(t);
  await ui.ready();
  ui.window.Storage.prototype.setItem = () => { throw new Error("synthetic quota"); };
  ui.reason();
  ui.click("accept");
  await ui.waitFor("重查申辦");
  assert.deepEqual([ui.reads.length, ui.posts.length], [2, 0]);
});
