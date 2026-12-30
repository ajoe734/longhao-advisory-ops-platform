import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { before } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const fixture = fileURLToPath(new URL("src/progress-load-fixture.jsx", admin));
let code;
before(async () => {
  const [bundle] = await build({
    root: fileURLToPath(admin), configFile: false, logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [{
      name: "progress-load-fixture",
      resolveId(id) { if (id === fixture) return id; },
      load(id) {
        if (id === fixture) return `
          import React from "react";
          import { flushSync } from "react-dom";
          import { createRoot } from "react-dom/client";
          import { App } from "./App";
          import { ProgressPanel } from "./features/subscriptions/ProgressPanel";
          const root = createRoot(document.getElementById("root"));
          window.render = props => flushSync(() => root.render(React.createElement(ProgressPanel, props)));
          window.renderApp = () => flushSync(() => root.render(React.createElement(App)));
          window.unmount = () => root.unmount();
        `;
      },
    }],
    build: { write: false, lib: { entry: fixture, formats: ["iife"], name: "ProgressTest" } },
  });
  code = bundle.output.find(item => item.type === "chunk").code;
});

const uuid = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const id = uuid(1);
const endpoint = "/api/v1/subscriptions/applications/" + id;
const progress = {
  application_id: id, application_version: 3, state: "accepted",
  plan_id: "standard_member", policy_status: "TBD", package_version_id: uuid(2),
  package_sha256: null, fixed_total: null, portfolios: [], shared_model_ref: null,
  preceding_contract_id: uuid(3), handoff_id: null, evaluation_version: null,
  customer_signature: { state: "verified", at: null, id: uuid(4) },
  checks: { kyc: "passed", suitability: "passed", business_clearance: "passed" },
  company_acceptance: "accepted", contract_id: null, contract_state: null, effective_at: null,
  payment: { state: "pending", id: null },
  entitlement: { state: "locked", active_ids: [] },
  legendflow: { state: "unknown", receipt: null }, can_withdraw: false,
};
const draft = {
  ...progress, application_version: 2, state: "draft", package_sha256: "a".repeat(64),
  customer_signature: { state: "pending", at: null, id: null }, company_acceptance: "pending",
  checks: { kyc: "pending", suitability: "pending", business_clearance: "pending" }, can_withdraw: true,
};
const problem = status => Response.json({
  type: "about:blank", title: "Synthetic error", status, correlation_id: uuid(status),
  code: { 403: "subscription_access_denied", 404: "subscription_not_found", 503: "provider_unavailable" }[status],
  retryable: status === 503,
}, { status });

async function until(predicate) {
  for (let i = 0; i < 150; i++) {
    if (predicate()) return;
    await delay(10);
  }
  assert.fail("expected progress UI state did not appear");
}

function mount(t) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://synthetic.invalid/admin/?as=staff#/applications/" + id,
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  window.eval(code);
  t.after(() => { window.unmount(); window.close(); });
  return window;
}

// Check outside fetch: the real client catches exceptions thrown at the HTTP boundary.
function checkReads(calls) {
  for (const { options } of calls) {
    assert.equal(options.method ?? "GET", "GET");
    assert.equal(options.body, undefined);
    const headers = new Headers(options.headers);
    assert.equal(headers.has("Idempotency-Key"), false);
    assert.equal(headers.has("If-Match"), false);
  }
}

function page(t, member, respond) {
  const window = mount(t);
  const calls = [];
  const fetcher = async (path, options) => {
    calls.push({ path, options });
    return respond(calls.length);
  };
  t.after(() => {
    checkReads(calls);
    for (const call of calls) {
      assert.equal(call.path, endpoint);
      assert.equal(call.options.method, "GET");
    }
  });
  window.render({ id, fetcher, member });
  const { document } = window;
  const retry = () => [...document.querySelectorAll("button:enabled")]
    .find(button => button.textContent === "重新查詢");
  return { window, document, calls, retry };
}

function noCommands(root) {
  assert.ok(!root.querySelector("form, input, button[type=submit]"));
  assert.doesNotMatch(root.textContent, /建立契約客簽|放棄本次申辦/);
}

for (const member of [true, false]) {
  const actor = member ? "member" : "staff";
  test(actor + ": initial 503 and repeated failure recover using GET only", async t => {
    const { document, calls, retry } = page(t, member, n => n <= 2 ? problem(503) : Response.json(progress));
    for (const n of [1, 2]) {
      await until(() => calls.length === n && retry() && document.querySelector('[role="alert"]'));
      assert.ok(document.body.textContent.includes(uuid(503)));
      assert.ok(!document.querySelector("dl, a"));
      assert.doesNotMatch(document.body.textContent, /待簽|未付款|最後成功/);
      noCommands(document.body);
      retry().click();
    }
    await until(() => document.querySelector("dl"));
    assert.ok(!document.querySelector('[role="alert"]'));
    assert.equal(calls.length, 3);
    assert.match(document.body.textContent, /已承接/);
    assert.match(document.body.textContent, /尚未開通/);
  });

  test(actor + ": a failed refresh keeps only dated, read-only evidence until a fresh version arrives", async t => {
    const pending = Promise.withResolvers();
    const { document, calls, retry } = page(t, member, n => {
      if (n === 1) return Response.json({ ...draft, can_withdraw: member });
      if (n === 2) return pending.promise;
      return n === 3 ? problem(503) : Response.json(progress);
    });
    await until(() => document.querySelector("dl"));
    assert.equal(!!document.querySelector("form"), member);
    assert.equal(document.body.textContent.includes("放棄本次申辦"), member);
    retry().click();
    await until(() => calls.length === 2);
    noCommands(document.body);
    assert.ok(document.querySelector('[aria-busy="true"]'));
    assert.ok(!retry());
    pending.resolve(problem(503));
    let previous;
    for (const n of [2, 3]) {
      await until(() => calls.length === n && retry() && document.querySelector('[role="alert"]'));
      noCommands(document.body);
      assert.match(document.body.textContent, /舊資料.*最後成功載入.*申辦版本.*2/);
      const time = document.querySelector("time").dateTime;
      assert.ok(Number.isFinite(Date.parse(time)));
      if (previous) assert.equal(time, previous);
      previous = time;
      retry().click();
    }
    await until(() => document.body.textContent.includes("已承接"));
    assert.equal(calls.length, 4);
    assert.match(document.body.textContent, /申辦版本\s*3/);
    assert.doesNotMatch(document.body.textContent, /舊資料|草稿|provider_unavailable/);
    noCommands(document.body);
  });

  for (const status of [403, 404]) {
    test(actor + ": " + status + " clears prior progress and respects the staff 404 fallback", async t => {
      const { document, calls, retry } = page(t, member, n => n === 1
        ? Response.json({ ...draft, can_withdraw: member }) : problem(status));
      await until(() => document.querySelector("dl"));
      retry().click();
      const hidden = !member && status === 404;
      await until(() => calls.length === 2 && (hidden
        ? !document.body.textContent : document.body.textContent.includes(uuid(status))));
      assert.ok(!document.querySelector("dl, a, time"));
      assert.doesNotMatch(document.body.textContent, /草稿|舊資料/);
      noCommands(document.body);
      if (status === 403) assert.ok(document.querySelector('[data-state="denied"]'));
    });
  }
}

test("application change prevents a late recovery response from restoring another screen", async t => {
  const late = Promise.withResolvers();
  const { window, calls, retry } = page(t, true, n => n === 1 ? problem(503) : late.promise);
  await until(retry);
  retry().click();
  await until(() => calls.length === 2);
  const other = [];
  window.render({ id: uuid(9), member: false, fetcher: async (path, options) => {
    other.push({ path, options });
    return problem(404);
  } });
  await until(() => other.length === 1 && !window.document.body.textContent);
  late.resolve(Response.json(progress));
  await new Promise(resolve => window.requestAnimationFrame(resolve));
  checkReads(other);
  assert.deepEqual(other.map(call => call.path), ["/api/v1/subscriptions/applications/" + uuid(9)]);
  assert.ok(!window.document.querySelector("dl"));
  assert.equal(window.document.body.textContent, "");
});

test("switching only the case isolates an unavailable case and ignores a late denial", async t => {
  const window = mount(t);
  const { document } = window;
  const late = Promise.withResolvers();
  const calls = [];
  const other = { ...progress, application_id: uuid(9), preceding_contract_id: uuid(10) };
  const fetcher = async (path, options) => {
    calls.push({ path, options });
    if (path === endpoint) return calls.length === 1 ? Response.json(draft) : late.promise;
    return calls.length === 3 ? problem(503) : Response.json(other);
  };
  window.render({ id, member: true, fetcher });
  await until(() => document.querySelector("form"));
  document.querySelector('button[type="button"]').click();
  await until(() => calls.length === 2);
  window.render({ id: other.application_id, member: true, fetcher });
  await until(() => document.body.textContent.includes(uuid(503)));
  assert.ok(!document.querySelector("dl, time, a"));
  assert.doesNotMatch(document.body.textContent, /草稿|舊資料/);
  noCommands(document.body);
  document.querySelector('button[type="button"]').click();
  const link = () => document.querySelector('a[href="#/contracts/' + other.preceding_contract_id + '"]');
  await until(link);
  late.resolve(problem(403));
  await new Promise(resolve => window.requestAnimationFrame(resolve));
  assert.ok(link());
  assert.ok(!document.querySelector('[role="alert"]'));
  const otherPath = "/api/v1/subscriptions/applications/" + other.application_id;
  assert.deepEqual(calls.map(call => call.path), [endpoint, endpoint, otherPath, otherPath]);
  checkReads(calls);
});

test("a 200 with a different ID, missing facts or invalid version never unlocks commands", async t => {
  const invalid = [{ ...draft, application_id: uuid(9) }, { ...draft, checks: null }, { ...draft, application_version: 0 }];
  const { document, calls, retry } = page(t, true, n => Response.json(invalid[n - 1] ?? draft));
  for (const n of [1, 2, 3]) {
    await until(() => calls.length === n && retry());
    noCommands(document.body);
    assert.ok(!document.querySelector("dl, a"));
    retry().click();
  }
  await until(() => document.querySelector("form"));
  assert.equal(calls.length, 4);
});

test("an older draft cannot restore commands, and another member cannot inherit the last read", async t => {
  const { window, document, calls, retry } = page(t, true, n => Response.json(n === 1 ? progress : draft));
  await until(() => document.querySelector("dl"));
  retry().click();
  await until(() => calls.length === 2 && retry());
  assert.match(document.body.textContent, /舊資料.*申辦版本.*3/);
  noCommands(document.body);
  const other = [];
  window.render({ id, member: true, fetcher: async (path, options) => {
    other.push({ path, options });
    return problem(503);
  } });
  assert.doesNotMatch(document.body.textContent, /已承接|舊資料/);
  await until(() => document.body.textContent.includes(uuid(503)));
  assert.ok(!document.querySelector("dl, a, time"));
  noCommands(document.body);
  assert.deepEqual(other.map(call => call.path), [endpoint]);
  checkReads(other);
});

test("App: return via the applications workspace, reopen the same case and switch identity during a retry", async t => {
  const window = mount(t);
  const { document } = window;
  const actors = [
    { key: "staff", actor_type: "human", roles: ["contract_operator"] },
    { key: "member", actor_type: "customer", roles: ["member"] },
  ].map((actor, i) => ({ ...actor, group: "合成", label: actor.key, actor_id: uuid(10 + i),
    authorization: "synthetic-" + actor.key }));
  const late = Promise.withResolvers();
  const calls = [], reads = [], unexpected = [];
  window.fetch = async (path, options = {}) => {
    calls.push({ path, options });
    if (path === "/internal/platform/dev-identities") return Response.json({ items: actors });
    if (path === "/health/ready") return Response.json({
      status: "degraded", loaded_modules: 2, modules: ["M01", "M02"].map(module_id => ({ module_id, status: "loaded" })),
    });
    const auth = new Headers(options.headers).get("Authorization");
    const actor = actors.find(row => row.authorization === auth)?.key;
    if (path === endpoint) {
      reads.push(actor);
      if (actor === "member") return problem(403);
      if (reads.length === 1) return problem(503);
      if (reads.length === 2) return Response.json(progress);
      return late.promise;
    }
    if (actor === "staff" && path === "/api/v1/subscriptions/plans") return Response.json({ items: [] });
    if (actor === "staff" && path === "/api/v1/subscriptions/applications?view=company") return problem(503);
    const application = "/api/v1/applications/" + id;
    if (actor !== "staff" || ![application, application + "/suitability-assessments"].includes(path)) unexpected.push(path);
    return problem(403);
  };
  window.renderApp();
  const screen = () => document.querySelector("#main .screen");
  await until(() => screen()?.textContent.includes(uuid(503)));
  document.querySelector('.workspace-nav a[href="#/applications"]').click();
  await until(() => screen()?.querySelector(".lookup input"));
  const input = screen().querySelector(".lookup input");
  Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, id);
  input.dispatchEvent(new window.Event("input", { bubbles: true }));
  screen().querySelector(".lookup button").click();
  await until(() => screen()?.querySelector('a[href="#/contracts/' + progress.preceding_contract_id + '"]'));
  assert.equal(window.location.hash, "#/applications/" + id);
  screen().querySelector('[aria-labelledby="subscription-progress"] button').click();
  await until(() => reads.length === 3);
  const identity = document.querySelector(".identity select");
  identity.value = "member";
  identity.dispatchEvent(new window.Event("change", { bubbles: true }));
  await until(() => reads.length === 4 && screen()?.textContent.includes(uuid(403)));
  late.resolve(Response.json(progress));
  await new Promise(resolve => window.requestAnimationFrame(resolve));
  assert.ok(screen().textContent.includes(uuid(403)));
  assert.ok(!screen().querySelector("dl, time, a"));
  assert.doesNotMatch(screen().textContent, /已承接|舊資料/);
  noCommands(screen());
  assert.deepEqual(reads, ["staff", "staff", "staff", "member"]);
  assert.deepEqual(unexpected, []);
  checkReads(calls);
});

for (const [kind, response] of [
  ["missing checks", () => Response.json({ ...draft, checks: null })],
  ["truncated JSON", () => new Response("{")],
  ["invalid portfolio", () => Response.json({ ...draft, application_version: 4, portfolios: [null] })],
  ["invalid correction items", () => Response.json({ ...draft, application_version: 4, waiting_on: "correction", company_decision: { correction_items: "contract_terms" } })],
  ["invalid entitlement IDs", () => Response.json({ ...draft, application_version: 4, entitlement: { state: "locked", active_ids: [null] } })],
  ["invalid revision flag", () => Response.json({ ...draft, application_version: 4, can_revise: "false" })],
  ["invalid parallel contract", () => Response.json({ ...draft, application_version: 4, other_contracts: [{ contract_id: uuid(7) }] })],
]) {
  test("refresh with " + kind + " cannot reset the accepted version", async t => {
    const { document, calls, retry } = page(t, true, n => {
      if (n === 2) return response();
      return Response.json(n === 1 ? progress : n === 3 ? draft : { ...progress, application_version: 4 });
    });
    await until(() => document.querySelector("dl"));
    retry().click();
    await until(() => calls.length === 2 && retry());
    const failed = document.body.textContent;
    noCommands(document.body);
    retry().click();
    await until(() => calls.length === 3 && retry());
    noCommands(document.body);
    assert.match(failed, /最後成功載入.*申辦版本.*3/);
    assert.match(document.body.textContent, /查得的申辦版本較舊.*最後成功載入.*申辦版本.*3/);
    retry().click();
    await until(() => document.querySelector("dl"));
    assert.match(document.body.textContent, /申辦版本\s*4/);
    noCommands(document.body);
  });
}

test("refresh with a non-JSON denial clears the previous summary", async t => {
  const { document, calls, retry } = page(t, true, n => n === 1
    ? Response.json(progress) : new Response("Forbidden", { status: 403 }));
  await until(() => document.querySelector("dl"));
  retry().click();
  await until(() => calls.length === 2 && !document.querySelector('[aria-busy="true"]'));
  assert.ok(document.querySelector('[data-state="denied"]'));
  assert.ok(!document.querySelector("dl, a, time"));
  noCommands(document.body);
});
