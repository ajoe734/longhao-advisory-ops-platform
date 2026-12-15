// node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs
// Bundles the real App -> UI-21 (/crm/funnel) -> AnalyticsWorkbench and replaces only the HTTP
// boundary. Exercises the UC-21-H / S21.4 falsifiable scenarios from the task brief: a delayed
// drill-down response while filters or identity change, a refreshed summary with a child query
// still holding a stale selection, snapshot consistency across metrics/drill/economics, and
// distinguishing permission-denied, generic failure and genuinely-empty results.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

const finance = {
  key: "finance-operator", actor_id: "finance-1", actor_type: "human", group: "合成",
  label: "合成財務", roles: ["finance_operator"], authorization: "synthetic-finance",
};
const delivery = {
  key: "delivery-operator", actor_id: "delivery-1", actor_type: "human", group: "合成",
  label: "合成交付", roles: ["delivery_operator"], authorization: "synthetic-delivery",
};

const BASE_AS_OF = "2026-12-12T10:20:00Z";

function metric(overrides) {
  return {
    id: "automatic_reconciliation_rate", title: "自動對帳率", source: "M14", formula: "已對帳 / 應對帳",
    denominator_label: "應對帳筆數", unit: "ratio", source_version: "v1", can_drill: true,
    state: "partial", value: "0.5", numerator: "1", denominator: "2", observations: 2, pending: 1,
    gaps: [], groups: [], ...overrides,
  };
}
const metricA = metric({});
const refundMetric = metric({
  id: "refund_completion_time", title: "退款完成時間", unit: "minutes", formula: "核准至執行分鐘數",
  denominator_label: "已核准退款", state: "complete", value: "45", numerator: "45", denominator: "1",
  observations: 1, pending: 0,
});
const unavailableMetric = metric({
  id: "service_cost_per_customer", title: "每戶服務成本", unit: "TWD", formula: "總成本 / 客戶數",
  denominator_label: "服務客戶數", state: "unavailable", value: null, numerator: null, denominator: null,
  observations: 3, pending: 3, gaps: ["缺乏來源"], can_drill: false,
});
const deliveryMetric = metric({
  id: "valid_delivery_rate", title: "有效送達率", unit: "ratio", formula: "有效送達 / 對象",
  denominator_label: "送達對象", state: "complete", value: "1", numerator: "1", denominator: "1",
  observations: 1, pending: 0,
});

function envelope(metrics, canViewEconomics, asOf = BASE_AS_OF) {
  return {
    period: { start: "2026-12-01", end: "2027-01-01", timezone: "Asia/Taipei", as_of: asOf },
    metric_version: "mv-test-1", metrics, can_view_economics: canViewEconomics,
  };
}
function recordsPage(id, total = 1, asOf = BASE_AS_OF) {
  return {
    records: Array.from({ length: total }, (_, index) => ({
      id: `${id}-rec-${index}`, at: asOf, numerator: "1", denominator: "1", group: null, state: "complete",
      sources: [{ module: "MOCK", resource: id, id: `${id}-rec-${index}`, at: asOf, version: "v1", link: null }],
    })),
    gaps: [], total, next_offset: null,
  };
}
function economics(asOf = BASE_AS_OF) {
  return {
    period: { start: "2026-12-01", end: "2027-01-01", timezone: "Asia/Taipei", as_of: asOf },
    metric_version: "mv-test-1", currency: "TWD", policy_state: "TBD", close_state: "mock_closed",
    state: "complete", gaps: [], consolidated: {}, chains: [], cost_totals: {}, total_cost: "0",
    contribution: "0", entries: [], allocations: [],
  };
}
const problem = status => Response.json({ detail: "synthetic-" + status }, { status });

async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, identityKey, respond) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: `https://example.invalid/admin/?as=${identityKey}#/crm/funnel`,
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const requests = [];
  window.fetch = async (url, init = {}) => {
    const request = {
      url, method: init.method ?? "GET", headers: new window.Headers(init.headers ?? {}),
      body: init.body, signal: init.signal,
    };
    requests.push(request);
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M10", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [finance, delivery] });
    try {
      return await respond(request);
    } catch (error) {
      // The app's catch block does `error instanceof Error` inside the jsdom realm; an Error
      // constructed in this (outer) Node realm would fail that check and fall through to a
      // generic message, so re-throw using the window's own Error constructor.
      throw new window.Error(error instanceof Error ? error.message : String(error));
    }
  };
  window.eval(script);
  const panel = () => window.document.querySelector('[aria-label="經營分析與單位服務經濟"]');
  await until(panel);
  const find = selector => panel()?.querySelector(selector) ?? null;
  const text = () => panel()?.textContent ?? "";
  const button = label => [...(panel()?.querySelectorAll("button") ?? [])].find(node =>
    typeof label === "string" ? node.textContent === label : label.test(node.textContent));
  const identitySelect = () => window.document.querySelector(".identity select");
  const switchIdentity = key => {
    const select = identitySelect();
    select.value = key;
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  };
  const selectMode = value => {
    const select = [...panel().querySelectorAll("select")][0];
    select.value = value;
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  };
  const submit = () => button("套用").click();
  return { window, panel, find, text, button, requests, switchIdentity, selectMode, submit };
}

test("metrics, drill-down and service-economics for one mount share a single snapshot and period", async t => {
  const seen = { records: [], economics: [] };
  const { find, text, button, requests } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([metricA, refundMetric], true));
    if (url.pathname.endsWith("/records")) { seen.records.push(url); return Response.json(recordsPage("auto")); }
    if (url.pathname === "/api/v1/analytics/service-economics") { seen.economics.push(url); return Response.json(economics()); }
    return problem(404);
  });
  await until(() => text().includes("三條服務鏈的收入與成本"));
  const metricsCall = requests.find(r => new URL(r.url, "https://example.invalid").pathname === "/api/v1/analytics/metrics");
  const initialParams = new URL(metricsCall.url, "https://example.invalid").searchParams;
  assert.equal(seen.economics[0].searchParams.get("as_of"), BASE_AS_OF);
  assert.equal(seen.economics[0].searchParams.get("period_start"), initialParams.get("period_start"));
  assert.equal(seen.economics[0].searchParams.get("period_end"), initialParams.get("period_end"));
  assert.equal(seen.economics[0].searchParams.get("mode"), initialParams.get("mode"));

  button("查看自動對帳率來源").click();
  await until(() => seen.records.length > 0);
  assert.equal(seen.records[0].searchParams.get("as_of"), BASE_AS_OF);
  assert.match(text(), /快照.*2026/);
  assert.ok(find('[aria-label="指標來源紀錄"]'));
});

test("switching metrics mid-flight, then submitting a new period mid-flight, never leaves a stale drill-down", async t => {
  const pending = {};
  const { find, text, button, requests, selectMode, submit } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") {
      const mode = url.searchParams.get("mode");
      if (mode === "mock_reconciliation" && "period" in pending) return pending.period.promise;
      return Response.json(envelope([metricA, refundMetric], false));
    }
    if (url.pathname.endsWith("/records")) {
      const id = url.pathname.split("/")[5];
      if (id === "automatic_reconciliation_rate" && !pending.auto) {
        pending.auto = Promise.withResolvers();
        pending.auto.request = request;
        return pending.auto.promise;
      }
      if (id === "refund_completion_time" && !pending.refund) {
        pending.refund = Promise.withResolvers();
        pending.refund.request = request;
        return pending.refund.promise;
      }
      return Response.json(recordsPage(id));
    }
    return problem(404);
  });
  await until(() => text().includes("自動對帳率"));
  button("查看自動對帳率來源").click();
  await until(() => find('[aria-label="指標來源紀錄"]'));
  assert.match(find('[aria-label="指標來源紀錄"]').textContent, /自動對帳率來源紀錄/);

  // Switch directly to a different metric's drill-down before the first one resolves.
  button("查看退款完成時間來源").click();
  await until(() => pending.refund);
  assert.ok(pending.auto.request.signal.aborted, "the first metric's in-flight request must be aborted");
  assert.match(find('[aria-label="指標來源紀錄"]').textContent, /退款完成時間來源紀錄/);
  pending.refund.resolve(Response.json(recordsPage("refund_completion_time")));
  await until(() => text().includes("共 1 筆授權紀錄"));
  pending.auto.resolve(Response.json(recordsPage("automatic_reconciliation_rate")));
  await delay(20);
  assert.match(find('[aria-label="指標來源紀錄"]').textContent, /退款完成時間來源紀錄/);
  assert.doesNotMatch(find('[aria-label="指標來源紀錄"]').textContent, /自動對帳率來源紀錄/);

  // Now submit a new period while the drill-down above is still showing; the summary refresh
  // must not leave the sub-query holding the old selection, even while the new fetch is pending.
  selectMode("mock_reconciliation");
  pending.period = Promise.withResolvers();
  submit();
  await until(() => !find('[aria-label="指標來源紀錄"]'));
  await until(() => pending.refund.request.signal.aborted);
  // The new period's metrics fetch is still pending here; the drill-down already cleared
  // and the request already aborted before any response arrived, not because of one.
  assert.match(text(), /載入中/);
  pending.period.resolve(Response.json(envelope([metricA], false)));
  await until(() => !text().includes("載入中"));
  assert.ok(!find('[aria-label="指標來源紀錄"]'));
  assert.doesNotMatch(text(), /退款完成時間/);
});

test("switching identity mid drill-down remounts the workbench and discards the stale selection and request", async t => {
  const pending = {};
  const { find, text, requests, button, switchIdentity } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") {
      const auth = request.headers.get("Authorization");
      if (auth === finance.authorization) return Response.json(envelope([metricA], true));
      if (auth === delivery.authorization) return Response.json(envelope([deliveryMetric], false));
      return problem(403);
    }
    if (url.pathname.endsWith("/records")) {
      pending.records = Promise.withResolvers();
      pending.records.request = request;
      return pending.records.promise;
    }
    if (url.pathname === "/api/v1/analytics/service-economics") return Response.json(economics());
    return problem(404);
  });
  await until(() => text().includes("自動對帳率"));
  button("查看自動對帳率來源").click();
  await until(() => find('[aria-label="指標來源紀錄"]'));

  switchIdentity("delivery-operator");
  await until(() => text().includes("有效送達率"));
  assert.ok(pending.records.request.signal.aborted, "the old identity's in-flight drill request must be aborted");
  assert.ok(!find('[aria-label="指標來源紀錄"]'), "no leftover drill-down panel survives the identity switch");
  assert.doesNotMatch(text(), /自動對帳率/);

  // A very late response for the old identity's request must not resurrect anything.
  pending.records.resolve(Response.json(recordsPage("automatic_reconciliation_rate")));
  await delay(20);
  assert.ok(!find('[aria-label="指標來源紀錄"]'));
  assert.doesNotMatch(text(), /自動對帳率/);
  assert.ok(requests.some(r => r.headers.get("Authorization") === delivery.authorization
    && new URL(r.url, "https://example.invalid").pathname === "/api/v1/analytics/metrics"));
});

test("permission-denied, a generic read failure and a genuinely empty result stay distinct and each recovers", async t => {
  let step = 0;
  const { find, text, button } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([metricA], false));
    if (url.pathname.endsWith("/records")) {
      step += 1;
      if (step === 1) throw new Error("network-down-synthetic");
      if (step === 2) return problem(403);
      return Response.json(recordsPage("automatic_reconciliation_rate", 0));
    }
    return problem(404);
  });
  await until(() => text().includes("自動對帳率"));
  button("查看自動對帳率來源").click();
  await until(() => find('[aria-label="指標來源紀錄"]'));
  await until(() => find('[role="alert"]'));
  assert.match(find('[role="alert"]').textContent, /network-down-synthetic/);

  find('[role="alert"] button').click();
  await until(() => find('[role="alert"]')?.textContent.includes("目前身分無權查看此資料"));
  assert.doesNotMatch(text(), /network-down-synthetic/);

  find('[role="alert"] button').click();
  await until(() => text().includes("這個期間沒有可檢視的來源紀錄"));
  assert.ok(!find('[role="alert"]'), "a genuinely empty result must not render as an error or denial");
  assert.doesNotMatch(text(), /目前身分無權查看此資料|network-down-synthetic/);
});

test("a partial metric discloses its value with pending/observed counts; an unavailable metric never shows a number", async t => {
  const { text } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([metricA, unavailableMetric], false));
    return problem(404);
  });
  await until(() => text().includes("自動對帳率"));
  assert.match(text(), /50%/);
  assert.match(text(), /觀測 2/);
  assert.match(text(), /待結果 1/);
  assert.match(text(), /每戶服務成本/);
  assert.match(text(), /不可計算/);
  assert.match(text(), /缺乏來源/);
});
