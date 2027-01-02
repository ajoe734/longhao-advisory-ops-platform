import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { before } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const fixture = fileURLToPath(new URL("src/subscription-states-fixture.jsx", admin));
let code;
before(async () => {
  const [bundle] = await build({
    root: fileURLToPath(admin), configFile: false, logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [{
      name: "subscription-states-fixture",
      resolveId(id) { if (id === fixture) return id; },
      load(id) {
        if (id === fixture) return `
          import React from "react";
          import { flushSync } from "react-dom";
          import { createRoot } from "react-dom/client";
          import { Checkout } from "./features/subscriptions/Checkout";
          import { ProgressPanel } from "./features/subscriptions/ProgressPanel";
          const root = createRoot(document.getElementById("root"));
          window.render = (name, props) => flushSync(() =>
            root.render(React.createElement({ Checkout, ProgressPanel }[name], props)));
          window.unmount = () => root.unmount();
        `;
      },
    }],
    build: { write: false, lib: { entry: fixture, formats: ["iife"], name: "SubscriptionStates" } },
  });
  code = bundle.output.find(item => item.type === "chunk").code;
});

const uuid = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const problem = (status, code) => Response.json({
  type: "about:blank", title: "Synthetic error", status, code, detail: "合成錯誤說明", correlation_id: uuid(status),
}, { status });

async function until(predicate) {
  for (let i = 0; i < 150; i++) {
    if (predicate()) return;
    await delay(10);
  }
  assert.fail("expected subscription UI state did not appear");
}

function mount(t, name, props) {
  const { window } = new JSDOM('<div id="root"></div><input id="outside">', {
    url: "https://synthetic.invalid/admin/#/applications", runScripts: "outside-only", pretendToBeVisual: true,
  });
  // jsdom has no layout. Record the requests and leave viewport checks to a real browser.
  const scrolls = [];
  window.HTMLElement.prototype.scrollIntoView = function (options) { scrolls.push([this.textContent, options.block]); };
  window.eval(code);
  t.after(() => { window.unmount(); window.close(); });
  window.render(name, props);
  const { document } = window;
  const button = text => [...document.querySelectorAll("button")].find(row => row.textContent === text);
  return { window, document, button, scrolls, alert: () => document.querySelector('[role="alert"]') };
}

const plan = {
  plan_id: "standard_member", title: "標準會員", service_scope: "合成服務", fixed_price: { amount: "36000.00", currency: "TWD" },
  billing_interval: "year", capacity: 1, available: true, customer_display_allowed: true, service_activation_allowed: true,
  policy_status: "TBD", shared_model_ref: null,
};

function checkout(t, respond) {
  const posts = [];
  const view = mount(t, "Checkout", { member: true, fetcher: async (path, options) => {
    if (options.method !== "POST") return respond("GET", path);
    posts.push({ path, key: options.headers.get("Idempotency-Key"), body: options.body });
    return respond("POST", path, posts.length);
  } });
  return { ...view, posts };
}

test("a rejected application shows its error beside the submit button and moves focus there", async t => {
  const { window, document, button, scrolls, alert, posts } = checkout(t, method => method === "GET"
    ? Response.json({ items: [plan] }) : problem(409, "subscription_package_unavailable"));
  await until(() => button("選擇標準會員"));
  button("選擇標準會員").click();
  await until(() => button("建立申辦"));
  const preceding = document.querySelector("form input");
  for (const attempt of [1, 2]) {
    // Browsers drop focus to BODY when the submitting fieldset becomes disabled.
    document.activeElement.blur();
    button("建立申辦").click();
    await until(() => posts.length === attempt && scrolls.length === attempt);
    assert.match(alert().textContent, /subscription_package_unavailable：合成錯誤說明（[0-9a-f-]+）/);
    assert.equal(document.querySelectorAll('[role="alert"]').length, 1);
    assert.equal(alert().closest("form"), button("建立申辦").closest("form"));
    assert.ok(document.activeElement.contains(alert()) && document.activeElement !== document.body);
    assert.deepEqual(scrolls.at(-1), [alert().textContent, "center"]);
    assert.notEqual(preceding.getAttribute("aria-invalid"), "true");
  }
  // The same content is a resend of the original request, not another application.
  assert.equal(new Set(posts.map(post => post.key)).size, 1);

  // Work already started outside this section keeps its focus.
  button("建立申辦").click();
  document.getElementById("outside").focus();
  await until(() => posts.length === 3 && alert());
  assert.equal(document.activeElement, document.getElementById("outside"));
  assert.equal(scrolls.length, 2);

  Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(preceding, uuid(9));
  preceding.dispatchEvent(new window.Event("input", { bubbles: true }));
  await until(() => !alert());
});

test("a lost response is reported as unconfirmed and the retry keeps the original key", async t => {
  const { button, alert, posts, scrolls } = checkout(t, (method, _path, attempt) => {
    if (method === "GET") return Response.json({ items: [plan] });
    if (attempt === 1) throw new TypeError("Failed to fetch");
    return new Response("<html>bad gateway</html>", { status: 502 });
  });
  await until(() => button("選擇標準會員"));
  button("選擇標準會員").click();
  await until(() => button("建立申辦"));
  for (const attempt of [1, 2]) {
    button("建立申辦").click();
    await until(() => posts.length === attempt && scrolls.length === attempt);
    assert.match(alert().textContent, /結果尚未確認。內容已保留/);
    assert.doesNotMatch(alert().textContent, /Failed to fetch|Unexpected token|html/);
  }
  assert.equal(posts[0].key, posts[1].key);
  assert.equal(posts[0].body, posts[1].body);
});

test("a failed model list is visible in the open form", async t => {
  const model = { ...plan, plan_id: "model_signal", title: "模型訊號訂閱", billing_interval: "month" };
  const { button, scrolls, alert } = checkout(t, (_method, path) => path.endsWith("/subscriptions/plans")
    ? Response.json({ items: [model] }) : problem(503, "MATCHING_UNAVAILABLE"));
  await until(() => button("選擇模型訊號訂閱"));
  button("選擇模型訊號訂閱").click();
  await until(alert);
  assert.match(alert().textContent, /MATCHING_UNAVAILABLE/);
  assert.ok(alert().closest("form"));
  assert.equal(scrolls.length, 1);
  assert.ok(button("建立申辦").disabled);
});

test("a failed plan list can be reloaded in place", async t => {
  let reads = 0;
  const { document, button, alert } = checkout(t, () => ++reads === 1
    ? problem(503, "provider_unavailable") : Response.json({ items: [plan] }));
  await until(alert);
  assert.match(alert().textContent, /固定服務方案載入失敗.*provider_unavailable/);
  button("重新載入").click();
  await until(() => button("選擇標準會員"));
  assert.equal(document.querySelector('[role="alert"]'), null);
  assert.equal(reads, 2);
});

const base = {
  application_id: uuid(1), application_version: 3, state: "accepted", plan_id: "model_signal", policy_status: "TBD",
  package_version_id: uuid(2), package_sha256: null, fixed_total: null, portfolios: [], shared_model_ref: null,
  preceding_contract_id: null, handoff_id: null, evaluation_version: null,
  customer_signature: { state: "verified", at: null, id: uuid(4) },
  checks: { kyc: "passed", suitability: "passed", business_clearance: "passed" },
  company_acceptance: "accepted", contract_id: uuid(5), contract_state: "effective", effective_at: "2026-12-01T00:00:00Z",
  payment: { state: "confirmed", id: uuid(6) }, entitlement: { state: "active", active_ids: [uuid(7)] },
  legendflow: { state: "unknown", receipt: null }, can_withdraw: false,
};
const unknown = {
  state: "unknown", receipt: null, event_ref: "legendflow-activation:" + uuid(1), submitted_at: "2026-12-01T00:00:00Z",
  last_checked_at: "2026-12-01T00:10:00Z", next_check_at: "2026-12-01T00:15:00Z", escalation_required_at: null, backfilled_at: null,
};

async function progress(t, value, member = false) {
  const view = mount(t, "ProgressPanel", { id: uuid(1), member, fetcher: async () => Response.json({ ...base, ...value }) });
  await until(() => view.document.querySelector("dl"));
  const text = () => view.document.body.textContent;
  // Whatever the activation state is, this panel offers no resend, payment or signing command.
  assert.deepEqual([...view.document.querySelectorAll("button")].map(row => row.textContent), ["重新查詢"]);
  return { ...view, text };
}

test("an unanswered first lookup has a plan but no submission or recovery action", async t => {
  const staff = await progress(t, { legendflow: {
    ...unknown, state: "pending", submitted_at: null, last_checked_at: null, escalation_required_at: unknown.next_check_at,
  } });
  const row = [...staff.document.querySelectorAll("tbody tr")].find(item => item.textContent.includes("LegendFlow 同步"));
  assert.equal(row.dataset.blocking, "true");
  assert.match(staff.text(), /首次查詢尚未取得回應.*尚未送出開通/);
  assert.match(staff.text(), /legendflow-activation:.*下一次自動查詢.*請資訊維運向來源確認/);
  assert.doesNotMatch(staff.text(), /已送出|恢復原開通事件/);
});

test("members awaiting a first lookup see no technical reference or request to pay again", async t => {
  const member = await progress(t, { legendflow: { state: "pending", receipt: null } }, true);
  assert.match(member.text(), /內部權益有效，網站可用性待確認。不需再次付款或簽署/);
  assert.doesNotMatch(member.text(), /資訊維運|legendflow-activation|下一次自動查詢|恢復原開通事件/);
});

test("staff see the original activation event, the next check and when escalation is due", async t => {
  const { document, text } = await progress(t, { legendflow: unknown });
  const panel = document.querySelector('[data-state="unknown"]');
  assert.match(panel.textContent, /原請求 legendflow-activation:.*負責 資訊維運.*最後查詢 2026年12月1日/);
  assert.match(panel.textContent, /內部權益有效，網站可用性待確認。不需再次付款或簽署。下一次自動查詢 2026年12月1日.*間隔待核定/);
  assert.match(text(), /訊號權益\s*已開通/);
  assert.doesNotMatch(text(), /請資訊維運向來源確認/);
});

test("an activation still unknown at its scheduled check asks for escalation", async t => {
  const { text } = await progress(t, { legendflow: { ...unknown, escalation_required_at: "2026-12-01T00:15:00Z" } });
  assert.match(text(), /排定查詢後仍無結果（2026年12月1日.*起），請資訊維運向來源確認/);
});

test("a paused check is not shown as planned", async t => {
  const { text } = await progress(t, {
    entitlement: { state: "suspended", active_ids: [] }, legendflow: { ...unknown, next_check_at: null },
  });
  assert.match(text(), /權益目前未啟用，自動查詢暫停/);
  assert.doesNotMatch(text(), /下一次自動查詢|內部權益有效/);
});

test("members see that the website is unconfirmed without internal references", async t => {
  const { document, text } = await progress(t, {}, true);
  assert.match(text(), /內部權益有效，網站可用性待確認。不需再次付款或簽署。/);
  assert.equal(document.querySelector('[data-state="unknown"]'), null);
  assert.doesNotMatch(text(), /資訊維運|legendflow-activation/);
});

for (const member of [false, true]) {
  test((member ? "member" : "staff") + ": a terminated contract is shown as not recoverable", async t => {
    const { text } = await progress(t, {
      contract_state: "terminated", entitlement: { state: "revoked", active_ids: [] },
      legendflow: member ? { state: "stopped", receipt: null } : { ...unknown, state: "stopped", next_check_at: null },
    }, member);
    assert.match(text(), /不可恢復：權益已失效。.*請建立新申辦/);
    assert.match(text(), /契約生效\s*已終止/);
    assert.doesNotMatch(text(), /尚未開通|待查原回執|下一次自動查詢/);
  });
}

test("a closed application is not described as a lost entitlement", async t => {
  const { text } = await progress(t, {
    state: "rejected", company_acceptance: "rejected", contract_id: null, contract_state: null, effective_at: null,
    entitlement: { state: "closed", active_ids: [] }, legendflow: { ...unknown, state: "stopped", event_ref: null },
  });
  assert.match(text(), /本次申辦已結束，不會送出網站開通/);
  assert.doesNotMatch(text(), /不可恢復/);
});

test("activation retry history stays with the original event while still unknown and after backfill", async t => {
  const retry = { ...unknown, retried_at: "2026-12-01T00:10:00Z" };
  const pending = await progress(t, { legendflow: retry });
  assert.match(pending.text(), /最近重送 2026年12月1日.*8:10（臺北）/);
  assert.match(pending.text(), /網站可用性待確認/);
  const confirmed = {
    ...retry, state: "acknowledged", next_check_at: null, backfilled_at: "2026-12-01T00:20:00Z",
    receipt: { receipt_ref: "synthetic-legendflow:2", received_at: "2026-12-01T00:12:00Z", portfolio_refs: [] },
  };
  const staff = await progress(t, { legendflow: confirmed });
  const row = [...staff.document.querySelectorAll("tbody tr")].find(item => item.textContent.includes("LegendFlow 同步"));
  assert.ok(row.textContent.includes(unknown.event_ref));
  assert.match(row.textContent, /最近重送 2026年12月1日.*8:10（臺北）/);
  assert.match(row.textContent, /synthetic-legendflow:2.*本地回補/);
  assert.doesNotMatch(staff.text(), /下一次自動查詢/);
  const member = await progress(t, { legendflow: confirmed }, true);
  assert.match(member.text(), /synthetic-legendflow:2/);
  assert.doesNotMatch(member.text(), /最近重送|本地回補|legendflow-activation/);
});

test("a recovered receipt shows the provider time and the local backfill time", async t => {
  const { text } = await progress(t, { legendflow: {
    ...unknown, state: "acknowledged", next_check_at: null, backfilled_at: "2026-12-01T00:20:00Z",
    receipt: { receipt_ref: "synthetic-legendflow:1", received_at: "2026-12-01T00:12:00Z", portfolio_refs: [] },
  } });
  assert.match(text(), /2026-12-01T00:12:00Z · 本地回補 2026年12月1日/);
});

test("a paid contract waits for its start date instead of looking unopened", async t => {
  const { text } = await progress(t, {
    contract_state: "accepted", effective_at: null, entitlement: { state: "eligible", active_ids: [] },
    legendflow: { state: "pending", receipt: null },
  });
  assert.match(text(), /前置條件已完成，等待服務起始/);
  assert.doesNotMatch(text(), /尚未開通/);
});

test("an accepted quote is named by its number and version, never by a price", async t => {
  const model = { ...plan, plan_id: "model_signal", title: "模型訊號訂閱" };
  const { window, document, button, alert, posts } = checkout(t, (method, path, attempt) => {
    if (path.startsWith("/api/v1/member/")) return Response.json({ handoff_id: null, declined: false, candidates: [] }, { headers: { ETag: '"1"' } });
    if (method === "GET") return Response.json({ items: [plan, model] });
    return attempt === 1 ? problem(409, "accepted_quote_not_open") : Response.json({ application_id: uuid(7) }, { status: 201 });
  });
  const field = name => document.querySelector(`input[name="${name}"]`);
  const fill = (name, value) => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field(name), value);
    field(name).dispatchEvent(new window.Event("input", { bubbles: true }));
  };
  await until(() => button("選擇模型訊號訂閱"));
  button("選擇模型訊號訂閱").click();
  await until(() => button("建立申辦"));
  assert.equal(field("quote-id"), null); // Models are priced by matching.

  button("選擇標準會員").click();
  await until(() => field("quote-id"));
  fill("quote-id", ` ${uuid(5)} `);
  await until(() => document.body.textContent.includes("不採用上方方案價格"));
  button("建立申辦").click();
  await delay(30);
  assert.equal(posts.length, 0); // The version is needed too.
  fill("quote-version", "2");
  await until(() => field("quote-version").value === "2");
  button("建立申辦").click();
  await until(alert);
  assert.match(alert().textContent, /accepted_quote_not_open/);
  assert.equal(field("quote-id").value, ` ${uuid(5)} `); // What the member typed stays for the next try.
  button("建立申辦").click();
  await until(() => window.location.hash === "#/applications/" + uuid(7));
  const body = { plan_id: "standard_member", handoff_id: null, preceding_contract_id: null,
    accepted_quote: { id: uuid(5), version: 2 } };
  assert.deepEqual(posts.map(post => JSON.parse(post.body)), [body, body]);
  assert.equal(posts[0].key, posts[1].key);
});
