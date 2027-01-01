// S21.4 DOM behavior verification for UX5-KPI-DEV-26 (G1-G14, 1440x900).
// jsdom does not measure visual layout or focus pixels; real browser checks stay deferred to Windows Edge.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");

const [bundle] = await require("vite").build({
  root: fileURLToPath(admin),
  logLevel: "error",
  configLoader: "native",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  plugins: [{
    name: "ux5-kpi-dev26-harness",
    resolveId(id) { if (id.endsWith("/harness")) return fileURLToPath(new URL("src/harness.tsx", admin)); },
    load(id) {
      if (id.endsWith("/harness.tsx")) return `
        import { createRoot } from "react-dom/client";
        import { AnalyticsWorkbench } from "./features/analytics/AnalyticsWorkbench";
        import { createDataGapHttpPort, createImprovementHttpPort } from "./features/analytics/AnalyticsImprovementHttpPort";
        const root = createRoot(document.querySelector("#root"));
        window.createDataGapHttpPort = createDataGapHttpPort;
        window.createImprovementHttpPort = createImprovementHttpPort;
        window.mount = (fetcher, improvementPort, dataGapPort) =>
          root.render(<AnalyticsWorkbench fetcher={fetcher} improvementPort={improvementPort} dataGapPort={dataGapPort} />);`;
    },
  }],
  build: { write: false, lib: { entry: "harness", formats: ["iife"], name: "Harness" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

// Pin only the implicit "today" used by initialFilters so fixture periods match regardless of month.
// Explicit dates still go through the real Taipei timezone formatter.
const defaultToday = Date.parse("2026-12-20T04:00:00Z");
function setCalendar(realm) {
  const proto = realm.Intl.DateTimeFormat.prototype;
  const original = proto.formatToParts;
  proto.formatToParts = function (date = defaultToday) { return original.call(this, date); };
}

function setupDom(t) {
  const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
    url: "https://synthetic.invalid/admin/#/crm/funnel",
    runScripts: "outside-only",
    pretendToBeVisual: true,
  });
  const { window } = dom;
  Object.defineProperties(window, { innerWidth: { value: 1440 }, innerHeight: { value: 900 } });
  t.after(() => window.close());
  setCalendar(window);
  window.eval(script);
  return window;
}

const waitFor = async (fn, doc, label = "condition") => {
  for (let i = 0; i < 250; i++) {
    if (fn()) return;
    await new Promise(r => setTimeout(r, 10));
  }
  assert.fail(`timeout waiting for ${label}: ${doc.body.textContent.slice(0, 600)}`);
};

function setValue(window, el, value) {
  const proto = el.tagName === "SELECT" ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, "value").set.call(el, value);
  el.dispatchEvent(new window.Event("input", { bubbles: true }));
  el.dispatchEvent(new window.Event("change", { bubbles: true }));
}

const basePeriod = { start: "2026-12-01", end: "2027-01-01", timezone: "Asia/Taipei", as_of: "2027-01-02T00:00:00Z" };

test("S21.4 renders extended filters, outcomes, context, cost split, customer_results and forecast", async t => {
  const window = setupDom(t);
  const seenUrls = [];
  const fetcher = async url => {
    seenUrls.push(String(url));
    if (String(url).includes("/metrics/rule_conversion_rate/records")) {
      return Response.json({
        period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2",
        metric: "rule_conversion_rate", source_version: "m10-source-generation-v1",
        gaps: [], total: 1, next_offset: null,
        records: [{
          id: "opp-1", at: "2026-12-10T01:00:00Z", numerator: "0", denominator: "1",
          group: "S01／online@1／1／2026-12／seg／cmp", state: "observed",
          outcome: "refunded",
          context: { owner_id: "sales-1", signal_id: "sig-1", condition: "valid_lead", segment: "seg" },
          sources: [{ module: "M10", resource: "source_assignment", id: "opp-1", at: "2026-12-10T01:00:00Z", version: "1", link: "/crm/opportunities/opp-1" }],
        }],
      });
    }
    if (String(url).includes("/service-economics")) {
      return Response.json({
        period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2",
        currency: "TWD", close_state: "synthetic_cost_statement", policy_state: "TBD", state: "complete", gaps: [],
        consolidated: { receivable: "100", collected: "100", settled: null, psp_fee: null, prepaid: null, recognized: "100", refunded: "0", commission_paid: null },
        chains: [
          { id: "online_model", flows: { recognized: "100" }, costs: { shared_research: "10", ai: "5", data: "5", labor: "10", fulfilment: "10" }, total_cost: "40", direct_cost: "20", shared_cost: "20", contribution: "60" },
          { id: "standard_advisory", flows: { recognized: "0" }, costs: { shared_research: "0", ai: "0", data: "0", labor: "0", fulfilment: "0" }, total_cost: "0", direct_cost: "0", shared_cost: "0", contribution: "0" },
          { id: "guided_member", flows: { recognized: "0" }, costs: { shared_research: "0", ai: "0", data: "0", labor: "0", fulfilment: "0" }, total_cost: "0", direct_cost: "0", shared_cost: "0", contribution: "0" },
        ],
        cost_totals: { shared_research: "10", ai: "5", data: "5", labor: "10", fulfilment: "10" },
        total_cost: "40", direct_cost: "20", shared_cost: "20", contribution: "60",
        customer_results: { state: "unavailable", value: null, currency: null, gaps: ["尚未接通授權客戶實績"], sources: [] },
        forecast: { state: "complete", expected_contribution: "999", currency: "TWD", gaps: [], sources: [{ module: "M02_PRICING", resource: "forecast", id: "fc-1", at: "2026-12-10T00:00:00Z", version: "v1", link: null }] },
        entries: [
          { kind: "recognized", chain: "online_model", amount: "100", currency: "TWD", source: { module: "M14", resource: "posted_revenue", id: "r1", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
          { kind: "recognized", chain: "standard_advisory", amount: "0", currency: "TWD", source: { module: "M14", resource: "posted_revenue", id: "r2", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
          { kind: "recognized", chain: "guided_member", amount: "0", currency: "TWD", source: { module: "M14", resource: "posted_revenue", id: "r3", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
        ],
        allocations: [
          { category: "shared_research", source_cost: "10", currency: "TWD", shares: [{ chain: "online_model", amount: "10", weight: 1 }], source: { module: "SYN", resource: "cost", id: "c1", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
          { category: "ai", source_cost: "5", currency: "TWD", shares: [{ chain: "online_model", amount: "5", weight: 1 }], source: { module: "SYN", resource: "cost", id: "c2", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
          { category: "data", source_cost: "5", currency: "TWD", shares: [{ chain: "online_model", amount: "5", weight: 1 }], source: { module: "SYN", resource: "cost", id: "c3", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
          { category: "labor", source_cost: "10", currency: "TWD", shares: [{ chain: "online_model", amount: "10", weight: 1 }], source: { module: "SYN", resource: "cost", id: "c4", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
          { category: "fulfilment", source_cost: "10", currency: "TWD", shares: [{ chain: "online_model", amount: "10", weight: 1 }], source: { module: "SYN", resource: "cost", id: "c5", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
        ],
      });
    }
    return Response.json({
      period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: true,
      metrics: [{
        id: "rule_conversion_rate", title: "規則整體成功率", source: "M10", formula: "f", denominator_label: "d",
        unit: "ratio", state: "segmented", value: null, numerator: null, denominator: null,
        observations: 1, pending: 0, gaps: [], source_version: "m10-source-generation-v1", can_drill: true,
        groups: [{ key: "S01／online@1／1／2026-12／seg／cmp", state: "complete", value: "0", numerator: "0", denominator: "1", observations: 1, pending: 0, gaps: [] }],
      }],
    });
  };
  window.mount(fetcher);
  await waitFor(() => window.document.body.textContent.includes("直接成本"), window.document, "economics");
  assert.match(window.document.body.textContent, /共同分攤成本/);
  assert.match(window.document.body.textContent, /客戶授權實績/);
  assert.match(window.document.body.textContent, /尚未接通授權客戶實績/);
  assert.match(window.document.body.textContent, /獨立預測/);
  assert.match(window.document.body.textContent, /999 元/);

  // Drill shows outcome, context, and case link
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "查看分層來源").click();
  await waitFor(() => window.document.body.textContent.includes("核准後退款"), window.document, "drill outcome");
  assert.match(window.document.body.textContent, /負責人: sales-1/);
  assert.ok(window.document.querySelector('a[href="#/crm/opportunities/opp-1"]'));

  // Applying server filters adds query params to /metrics & /records ONLY — NEVER to /service-economics
  const econBefore = seenUrls.filter(u => u.includes("/service-economics")).length;
  setValue(window, window.document.querySelector('input[name="source_filter"]'), "S01");
  setValue(window, window.document.querySelector('input[name="service_filter"]'), "standard_advisory");
  setValue(window, window.document.querySelector('input[name="rule_version_filter"]'), "S01@1.1");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "套用來源篩選").click();
  await waitFor(() => seenUrls.some(u => u.includes("source=S01") && u.includes("service=standard_advisory") && u.includes("rule_version=S01%401.1")), window.document, "filter query");
  await waitFor(() => seenUrls.filter(u => u.includes("/service-economics")).length > econBefore, window.document, "economics reload");
  await waitFor(() => window.document.body.textContent.includes("三條服務鏈財務與成本表維持全期間完整母體"), window.document, "economics scope notice");
  for (const econUrl of seenUrls.filter(u => u.includes("/service-economics"))) {
    assert.ok(!econUrl.includes("source=") && !econUrl.includes("service=") && !econUrl.includes("rule_version="), `economics leaked filter: ${econUrl}`);
  }
  const beforeClear = seenUrls.length;
  await waitFor(() => [...window.document.querySelectorAll("button")].some(b => b.textContent === "清除來源篩選" && !b.disabled), window.document, "clear enabled");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "清除來源篩選").click();
  await waitFor(() => seenUrls.slice(beforeClear).some(u => u.includes("/analytics/metrics?") && !u.includes("source=") && !u.includes("service=") && !u.includes("rule_version=")), window.document, "cleared query");
});

test("S21.4 customer_results and forecast preserve non-TWD currency and never mislabel as TWD", async t => {
  const window = setupDom(t);
  const fetcher = async url => {
    if (String(url).includes("/service-economics")) {
      return Response.json({
        period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2",
        currency: "TWD", close_state: "synthetic_cost_statement", policy_state: "TBD", state: "unavailable", gaps: ["gap"],
        consolidated: {}, chains: [], cost_totals: {}, total_cost: null, contribution: null,
        customer_results: { state: "complete", value: "55", currency: "USD", gaps: [], sources: [{ module: "M02", resource: "verified_member_statement", id: "s1", at: "2026-12-10T00:00:00Z", version: "v1", link: null }] },
        forecast: { state: "complete", expected_contribution: "99", currency: null, gaps: [], sources: [{ module: "M02_PRICING", resource: "pricing_forecast", id: "f1", at: "2026-12-10T00:00:00Z", version: "v1", link: null }] },
        entries: [], allocations: [],
      });
    }
    return Response.json({ period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: true, metrics: [] });
  };
  window.mount(fetcher);
  await waitFor(() => window.document.body.textContent.includes("55 USD"), window.document, "USD customer result");
  assert.doesNotMatch(window.document.body.textContent, /55 元/);
  assert.match(window.document.body.textContent, /不可計算（未知或幣別缺漏）/);
});

test("S21.4 data-gap dispatch respects metric scope, blocks mock, and recovers same key across network error and reopen", async t => {
  const window = setupDom(t);
  const calls = [];
  const dataGapPort = {
    expected_version: 1,
    async dispatch(req) {
      calls.push(req);
      throw new TypeError("Failed to fetch");
    },
    async recover(req) {
      calls.push(req);
      return { state: "confirmed", work_id: "gap-42" };
    },
  };
  const fetcher = async () => Response.json({
    period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: false,
    metrics: [{
      id: "service_cost_per_customer", title: "每戶服務成本", source: "M13", formula: "f", denominator_label: "d",
      unit: "TWD", state: "unavailable", value: null, numerator: null, denominator: null,
      observations: 0, pending: 0, gaps: ["尚缺完整成本清冊"], source_version: "m13-v1", can_drill: true, groups: [],
    }],
  });
  window.mount(fetcher, undefined, dataGapPort);
  await waitFor(() => window.document.body.textContent.includes("查資料缺口"), window.document, "gap trigger");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => window.document.querySelector('input[name="gap_owner_id"]'), window.document, "gap form");
  setValue(window, window.document.querySelector('input[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
  setValue(window, window.document.querySelector('input[name="gap_summary"]'), "補齊正式成本");
  await waitFor(() => {
    const btn = [...window.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "派補資料來源");
    return btn && !btn.disabled;
  }, window.document, "dispatch enabled");
  [...window.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "派補資料來源").click();
  await waitFor(() => window.document.body.textContent.includes("派工結果未知"), window.document, "unknown state after network error");
  // Close and reopen panel — MUST preserve original request and idempotency key!
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "關閉資料缺口").click();
  await waitFor(() => !window.document.querySelector('input[name="gap_owner_id"]'), window.document, "panel closed");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => [...window.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => b.textContent === "以原鍵查回"), window.document, "reopened unknown recovery");
  [...window.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "以原鍵查回").click();
  await waitFor(() => window.document.body.textContent.includes("gap-42"), window.document, "confirmed recovery");
  assert.equal(calls.length, 2);
  assert.equal(calls[0].scope, "metric");
  assert.equal(calls[0].metric, "service_cost_per_customer");
  assert.equal(calls[0].idempotency_key, calls[1].idempotency_key);
  assert.deepEqual(calls[0], calls[1]);

  // Mock mode blocks data-gap dispatch completely
  const mockWin = setupDom(t);
  const mockFetcher = async () => Response.json({
    period: basePeriod, mode: "mock_reconciliation", metric_version: "ux4-kpi-v2", can_view_economics: false,
    metrics: [{
      id: "service_cost_per_customer", title: "每戶服務成本", source: "M13", formula: "f", denominator_label: "d",
      unit: "TWD", state: "unavailable", value: null, numerator: null, denominator: null,
      observations: 0, pending: 0, gaps: ["gap"], source_version: "mock-v1", can_drill: true, groups: [],
    }],
  });
  mockWin.mount(mockFetcher, undefined, dataGapPort);
  await waitFor(() => mockWin.document.querySelector("select"), mockWin.document, "mode select");
  setValue(mockWin, mockWin.document.querySelector("select"), "mock_reconciliation");
  [...mockWin.document.querySelectorAll("button")].find(b => b.textContent === "套用").click();
  await waitFor(() => mockWin.document.body.textContent.includes("合成對帳情境 · 固定測試資料"), mockWin.document, "mock mode");
  [...mockWin.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => mockWin.document.body.textContent.includes("不可派補正式資料來源"), mockWin.document, "mock dispatch blocked");
  assert.equal(mockWin.document.querySelector(".analytics-gap-dispatch"), null);
});

test("S21.4 comparison formats approved TWD deltas in 元 (not 分鐘) and HTTP ports send Idempotency-Key", async t => {
  const window = setupDom(t);
  const fetcher = async url => {
    const u = String(url);
    const isBase = u.includes("period_start=2026-11-01");
    const total = isBase ? "40" : "90";
    const fulf = isBase ? "10" : "60";
    const contrib = isBase ? "60" : "10";
    const recAt = isBase ? "2026-11-10T00:00:00Z" : "2026-12-10T00:00:00Z";
    if (u.includes("/service-economics")) {
      return Response.json({
        period: { start: isBase ? "2026-11-01" : "2026-12-01", end: isBase ? "2026-12-01" : "2027-01-01", timezone: "Asia/Taipei", as_of: basePeriod.as_of },
        mode: "module_data", metric_version: "ux4-kpi-v2", currency: "TWD", close_state: "closed", policy_state: "approved", state: "complete", gaps: [],
        consolidated: { recognized: "100" }, chains: [
          { id: "online_model", flows: { recognized: "100" }, costs: { shared_research: "10", ai: "5", data: "5", labor: "10", fulfilment: fulf }, total_cost: total, contribution: contrib },
          { id: "standard_advisory", flows: { recognized: "0" }, costs: { shared_research: "0", ai: "0", data: "0", labor: "0", fulfilment: "0" }, total_cost: "0", contribution: "0" },
          { id: "guided_member", flows: { recognized: "0" }, costs: { shared_research: "0", ai: "0", data: "0", labor: "0", fulfilment: "0" }, total_cost: "0", contribution: "0" },
        ],
        cost_totals: { shared_research: "10", ai: "5", data: "5", labor: "10", fulfilment: fulf }, total_cost: total, contribution: contrib,
        entries: [
          { kind: "recognized", chain: "online_model", amount: "100", currency: "TWD", source: { module: "M14", resource: "r", id: "r1", at: recAt, version: "v1", link: null } },
          { kind: "recognized", chain: "standard_advisory", amount: "0", currency: "TWD", source: { module: "M14", resource: "r", id: "r2", at: recAt, version: "v1", link: null } },
          { kind: "recognized", chain: "guided_member", amount: "0", currency: "TWD", source: { module: "M14", resource: "r", id: "r3", at: recAt, version: "v1", link: null } },
        ],
        allocations: [
          { category: "shared_research", source_cost: "10", currency: "TWD", shares: [{ chain: "online_model", amount: "10", weight: 1 }], source: { module: "M14", resource: "c", id: "c1", at: recAt, version: "v1", link: null } },
          { category: "ai", source_cost: "5", currency: "TWD", shares: [{ chain: "online_model", amount: "5", weight: 1 }], source: { module: "M14", resource: "c", id: "c2", at: recAt, version: "v1", link: null } },
          { category: "data", source_cost: "5", currency: "TWD", shares: [{ chain: "online_model", amount: "5", weight: 1 }], source: { module: "M14", resource: "c", id: "c3", at: recAt, version: "v1", link: null } },
          { category: "labor", source_cost: "10", currency: "TWD", shares: [{ chain: "online_model", amount: "10", weight: 1 }], source: { module: "M14", resource: "c", id: "c4", at: recAt, version: "v1", link: null } },
          { category: "fulfilment", source_cost: fulf, currency: "TWD", shares: [{ chain: "online_model", amount: fulf, weight: 1 }], source: { module: "M14", resource: "c", id: "c5", at: recAt, version: "v1", link: null } },
        ],
      });
    }
    return Response.json({
      period: { start: isBase ? "2026-11-01" : "2026-12-01", end: isBase ? "2026-12-01" : "2027-01-01", timezone: "Asia/Taipei", as_of: basePeriod.as_of },
      mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: true,
      metrics: [{
        id: "service_cost_per_customer", title: "每戶服務成本", source: "M13", formula: "f", denominator_label: "d",
        unit: "TWD", state: "complete", value: total, numerator: total, denominator: "1",
        observations: 1, pending: 0, gaps: [], source_version: "m14-cost-v1", can_drill: true, groups: [],
      }],
    });
  };
  window.mount(fetcher);
  await waitFor(() => window.document.querySelectorAll('input[type="date"]').length >= 4, window.document, "date inputs");
  const dates = [...window.document.querySelectorAll('input[type="date"]')];
  setValue(window, dates[0], "2026-12-01");
  setValue(window, dates[1], "2027-01-01");
  setValue(window, dates[2], "2026-11-01");
  setValue(window, dates[3], "2026-12-01");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "比較同口徑群組").click();
  await waitFor(() => {
    const tr = window.document.querySelector(".analytics-comparison tbody tr");
    return tr && !tr.cells[3].textContent.includes("成本待核對");
  }, window.document, "comparison economics settled");
  const cell = window.document.querySelector(".analytics-comparison tbody tr").cells[3].textContent;
  assert.equal(cell, "+50 元");
  assert.doesNotMatch(cell, /分鐘/);

  // Verify createImprovementHttpPort(...) & createDataGapHttpPort send Idempotency-Key
  const sent = [];
  const fakeFetch = async (url, init) => {
    sent.push({ url: String(url), headers: init.headers, body: JSON.parse(init.body) });
    return Response.json({ state: "confirmed", work_id: "w-9" });
  };
  const impPort = window.createImprovementHttpPort(fakeFetch, { expected_version: 3 });
  await impPort.submit({
    selection: { metric: "complaint_rate", group: null, record_id: "c1", start: "2026-12-01", end: "2027-01-01", as_of: basePeriod.as_of },
    module: "M13", fingerprint: "a".repeat(64), owner_id: "11111111-1111-1111-1111-111111111111",
    problem: "p", measure: "m", target: "0.1", observe_from: "2027-01-02", observe_until: "2027-02-01",
    expected_version: 3, idempotency_key: "imp-hdr-01",
  });
  assert.equal(sent[0].headers["Idempotency-Key"], "imp-hdr-01");
  assert.equal(sent[0].headers["If-Match"], '"3"');
  assert.equal(sent[0].body.idempotency_key, "imp-hdr-01");

  const gapPort = window.createDataGapHttpPort(fakeFetch, { expected_version: 2 });
  await gapPort.dispatch({
    scope: "metric", metric: "complaint_rate", start: "2026-12-01", end: "2027-01-01", as_of: basePeriod.as_of,
    module: "M13", owner_id: "11111111-1111-1111-1111-111111111111", gap_summary: "g",
    expected_version: 2, idempotency_key: "gap-hdr-01",
  });
  assert.equal(sent[1].url, "/api/v1/analytics/data-gaps/dispatch");
  assert.equal(sent[1].headers["Idempotency-Key"], "gap-hdr-01");
  assert.equal(sent[1].headers["If-Match"], '"2"');
  assert.equal(window.createDataGapHttpPort(fakeFetch, { expected_version: -1 }), undefined);
});

test("S21.4 F4/F5 data-gap targets exact visible group, hides filtered-out groups, retains 403/409/422/not_connected, and recovers across version bump", async t => {
  const s01Key = "S01／o@1／1／2026-12／seg／cmp";
  const s02Key = "S02／o@1／1／2026-12／seg／cmp";
  const makeFetcher = () => async () => Response.json({
    period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: false,
    metrics: [{
      id: "rule_conversion_rate", title: "規則整體成功率", source: "M10", formula: "f", denominator_label: "d",
      unit: "ratio", state: "segmented", value: null, numerator: null, denominator: null,
      observations: 3, pending: 0, gaps: [], source_version: "m10-source-generation-v1", can_drill: true,
      groups: [
        { key: s01Key, state: "complete", value: "0.5", numerator: "1", denominator: "2", observations: 2, pending: 0, gaps: [] },
        { key: s02Key, state: "unavailable", value: null, numerator: null, denominator: null, observations: 1, pending: 0, gaps: ["成熟有效樣本未達規則門檻 2 筆。"] },
      ],
    }],
  });

  // Positive: only S02 is offered (not S01); cohort filter to S01 hides dispatch button and shows non-dispatchable notice
  const win = setupDom(t);
  const posted = [];
  const gapPort = {
    expected_version: 1,
    async dispatch(req) {
      posted.push(req);
      return { state: "confirmed", work_id: "gap-s02-1" };
    },
  };
  win.mount(makeFetcher(), undefined, gapPort);
  await waitFor(() => win.document.body.textContent.includes("查資料缺口"), win.document, "gap btn");
  [...win.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => win.document.querySelector('select[name="gap_target"]'), win.document, "gap select");
  const options = [...win.document.querySelectorAll('select[name="gap_target"] option')].map(o => o.textContent);
  assert.ok(options.some(text => text.includes("S02")));
  assert.ok(!options.some(text => text.includes("S01")));
  setValue(win, win.document.querySelector('input[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
  setValue(win, win.document.querySelector('input[name="gap_summary"]'), "補 S02");
  await waitFor(() => [...win.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => b.textContent === "派補資料來源" && !b.disabled), win.document, "send enabled");
  [...win.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "派補資料來源").click();
  await waitFor(() => win.document.body.textContent.includes("gap-s02-1"), win.document, "confirmed S02");
  assert.equal(posted[0].scope, "metric");
  assert.equal(posted[0].metric, "rule_conversion_rate");
  assert.equal(posted[0].group, s02Key);

  // Filter cohort to S01 -> non-dispatchable notice, no submit button
  const winFilter = setupDom(t);
  winFilter.mount(makeFetcher(), undefined, gapPort);
  await waitFor(() => winFilter.document.querySelector('select[name="source"]'), winFilter.document, "cohort source select");
  setValue(winFilter, winFilter.document.querySelector('select[name="source"]'), "S01");
  [...winFilter.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => winFilter.document.body.textContent.includes("沒有可派補的資料缺口"), winFilter.document, "no dispatchable gap");
  assert.equal(winFilter.document.querySelector('.analytics-gap-dispatch button'), null);

  // Failure persistence after 100ms+: 403, 409, 422, not_connected
  for (const [behavior, expectedText] of [
    [async () => { throw { status: 403 }; }, "權限不足，無法派工。"],
    [async () => { throw { status: 409 }; }, "版本或缺口狀態已變更"],
    [async () => { throw { status: 422 }; }, "派工欄位驗證未通過"],
    [async () => ({ state: "not_connected", work_id: null }), "補件承接端未接通"],
  ]) {
    const fw = setupDom(t);
    fw.mount(makeFetcher(), undefined, { expected_version: 1, dispatch: behavior });
    await waitFor(() => fw.document.body.textContent.includes("查資料缺口"), fw.document, "open btn");
    [...fw.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
    await waitFor(() => fw.document.querySelector('input[name="gap_owner_id"]'), fw.document, "owner input");
    setValue(fw, fw.document.querySelector('input[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
    setValue(fw, fw.document.querySelector('input[name="gap_summary"]'), "test");
    await waitFor(() => [...fw.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => !b.disabled), fw.document, "btn enabled");
    [...fw.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "派補資料來源").click();
    await new Promise(r => setTimeout(r, 120));
    const status = fw.document.querySelector('.analytics-gap-dispatch [role="status"]');
    assert.ok(status && status.textContent.includes(expectedText), `expected "${expectedText}", got "${status?.textContent}"`);
  }

  // Version bump 1 -> 2 still allows original key recovery via HTTP port recover(), never stale new write
  const rw = setupDom(t);
  const httpCalls = [];
  let attemptCount = 0;
  const backendFetch = async (url, init) => {
    const body = JSON.parse(init.body);
    assert.equal(init.headers["Analytics-Lookup-Only"], httpCalls.length ? "true" : undefined);
    assert.equal(init.headers["If-Match"], '"1"');
    httpCalls.push(body);
    attemptCount++;
    if (attemptCount === 1) throw new TypeError("Failed to fetch");
    return Response.json({ state: "confirmed", work_id: "gap-recovered-v2" });
  };
  const fetcher = makeFetcher();
  const portV1 = rw.createDataGapHttpPort(backendFetch, { expected_version: 1 });
  rw.mount(fetcher, undefined, portV1);
  await waitFor(() => rw.document.body.textContent.includes("查資料缺口"), rw.document, "gap btn");
  [...rw.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => rw.document.querySelector('input[name="gap_owner_id"]'), rw.document, "gap input");
  setValue(rw, rw.document.querySelector('input[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
  setValue(rw, rw.document.querySelector('input[name="gap_summary"]'), "recover v2");
  await waitFor(() => [...rw.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => !b.disabled), rw.document, "send");
  [...rw.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "派補資料來源").click();
  await waitFor(() => rw.document.body.textContent.includes("派工結果未知"), rw.document, "unknown");
  // Remount with expected_version=2 on the same fetcher session, close and reopen panel!
  const portV2 = rw.createDataGapHttpPort(backendFetch, { expected_version: 2 });
  rw.mount(fetcher, undefined, portV2);
  await waitFor(() => rw.document.body.textContent.includes("承接版本已變動"), rw.document, "unknown_changed");
  [...rw.document.querySelectorAll("button")].find(b => b.textContent === "關閉資料缺口").click();
  await waitFor(() => !rw.document.querySelector('input[name="gap_owner_id"]'), rw.document, "gap closed");
  [...rw.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => rw.document.body.textContent.includes("承接版本已變動"), rw.document, "reopened unknown_changed");
  await assert.rejects(portV2.dispatch({ ...httpCalls[0], idempotency_key: "stale-new-key" }), { status: 409 });
  [...rw.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "以原鍵查回").click();
  await waitFor(() => rw.document.body.textContent.includes("gap-recovered-v2"), rw.document, "recovered after bump");
  assert.equal(httpCalls.length, 2);
  assert.equal(httpCalls[0].idempotency_key, httpCalls[1].idempotency_key);
  assert.equal(httpCalls[1].expected_version, 1);

  // If original write never landed and backend returns 409 on recover(), surface conflict without creating with old version
  const cw = setupDom(t);
  let conflictCall = 0;
  const conflictFetch = async () => {
    conflictCall++;
    if (conflictCall === 1) throw new TypeError("Failed to fetch");
    return Response.json({ detail: "version conflict" }, { status: 409 });
  };
  const cFetcher = makeFetcher();
  cw.mount(cFetcher, undefined, cw.createDataGapHttpPort(conflictFetch, { expected_version: 1 }));
  await waitFor(() => cw.document.body.textContent.includes("查資料缺口"), cw.document, "gap btn conflict");
  [...cw.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => cw.document.querySelector('input[name="gap_owner_id"]'), cw.document, "gap input conflict");
  setValue(cw, cw.document.querySelector('input[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
  setValue(cw, cw.document.querySelector('input[name="gap_summary"]'), "never landed");
  await waitFor(() => [...cw.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => !b.disabled), cw.document, "send conflict");
  [...cw.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "派補資料來源").click();
  await waitFor(() => cw.document.body.textContent.includes("派工結果未知"), cw.document, "unknown conflict");
  cw.mount(cFetcher, undefined, cw.createDataGapHttpPort(conflictFetch, { expected_version: 2 }));
  await waitFor(() => cw.document.body.textContent.includes("承接版本已變動"), cw.document, "unknown_changed conflict");
  [...cw.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "以原鍵查回").click();
  await waitFor(() => cw.document.body.textContent.includes("版本或缺口狀態已變更"), cw.document, "conflict shown");
  assert.equal(conflictCall, 2);
});

test("S21.4 F5 ImprovementHandoff recovers unknown submission across version bump 1 -> 2 while submit rejects stale version", async t => {
  const window = setupDom(t);
  const snapshot = {
    selection: { metric: "research_basis_completeness", group: null, record_id: "dec-1", start: "2026-12-01", end: "2027-01-01", as_of: basePeriod.as_of },
    metric_version: "ux4-kpi-v2", source_version: "m05/m07/m08-decision-scope-v1", rule_versions: ["ux4-kpi-v2"],
    value: "0.5", numerator: "1", denominator: "2", unit: "ratio",
    evidence: [{ module: "M05", resource: "decision_event", id: "dec-1", version: "1", at: "2026-12-10T00:00:00Z" }],
    fingerprint: "a".repeat(64),
  };
  const submitPosts = [];
  let submitCount = 0;
  const backendFetch = async (url, init) => {
    if (String(url).includes("/improvements/preview")) {
      assert.equal(init.headers["If-Match"], undefined);
      return Response.json(snapshot);
    }
    const body = JSON.parse(init.body);
    assert.equal(init.headers["Analytics-Lookup-Only"], submitPosts.length ? "true" : undefined);
    assert.equal(init.headers["If-Match"], '"1"');
    submitPosts.push(body);
    submitCount++;
    if (submitCount === 1) throw new TypeError("Failed to fetch");
    return Response.json({ state: "confirmed", work_id: "m06-recovered-v2" });
  };
  const fetcher = async url => {
    if (String(url).includes("/records")) {
      return Response.json({
        period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2",
        metric: "research_basis_completeness", source_version: "m05/m07/m08-decision-scope-v1",
        gaps: [], total: 1, next_offset: null,
        records: [{ id: "dec-1", at: "2026-12-10T00:00:00Z", numerator: "1", denominator: "2", group: null, state: "observed", sources: snapshot.evidence.map(e => ({ ...e, link: null })) }],
      });
    }
    return Response.json({
      period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: false,
      metrics: [{
        id: "research_basis_completeness", title: "研究依據完整率", source: "M05", formula: "f", denominator_label: "d",
        unit: "ratio", state: "complete", value: "0.5", numerator: "1", denominator: "2",
        observations: 1, pending: 0, gaps: [], source_version: "m05/m07/m08-decision-scope-v1", can_drill: true, groups: [],
      }],
    });
  };
  const portV1 = window.createImprovementHttpPort(backendFetch, { expected_version: 1 });
  window.mount(fetcher, portV1);
  await waitFor(() => window.document.body.textContent.includes("查看研究依據完整率來源"), window.document, "drill btn");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "查看研究依據完整率來源").click();
  await waitFor(() => window.document.body.textContent.includes("提出改善"), window.document, "handoff btn");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "提出改善").click();
  await waitFor(() => window.document.querySelector('form[aria-label="改善提案"]'), window.document, "proposal form");
  setValue(window, window.document.querySelector('input[name="owner_id"]'), "22222222-2222-2222-2222-222222222222");
  setValue(window, window.document.querySelector('input[name="problem"]'), "研究缺證");
  setValue(window, window.document.querySelector('input[name="measure"]'), "補強覆核");
  setValue(window, window.document.querySelector('input[name="target"]'), "0.8");
  setValue(window, window.document.querySelector('input[name="observe_from"]'), "2027-01-03");
  setValue(window, window.document.querySelector('input[name="observe_until"]'), "2027-02-01");
  await waitFor(() => [...window.document.querySelectorAll("button")].some(b => b.textContent === "核對改善來源" && !b.disabled), window.document, "check");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "核對改善來源").click();
  await waitFor(() => [...window.document.querySelectorAll("button")].some(b => b.textContent === "送出改善提案" && !b.disabled), window.document, "ready");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "送出改善提案").click();
  await waitFor(() => window.document.body.textContent.includes("結果未知"), window.document, "unknown");

  // Remount with expected_version=2 on the same fetcher session -> reopen 提出改善
  const portV2 = window.createImprovementHttpPort(backendFetch, { expected_version: 2 });
  window.mount(fetcher, portV2);
  await waitFor(() => [...window.document.querySelectorAll("button")].some(b => b.textContent === "提出改善"), window.document, "reopen handoff");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "提出改善").click();
  await waitFor(() => window.document.body.textContent.includes("承接版本已變動"), window.document, "unknown_changed");
  await assert.rejects(portV2.submit({ ...submitPosts[0], idempotency_key: "stale-imp-new-key" }), { status: 409 });
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "以原提案查回並續辦").click();
  await waitFor(() => window.document.body.textContent.includes("m06-recovered-v2"), window.document, "recovered imp");
  assert.equal(submitPosts.length, 2);
  assert.equal(submitPosts[0].idempotency_key, submitPosts[1].idempotency_key);
  assert.equal(submitPosts[1].expected_version, 1);
});

const matured = { ...basePeriod, as_of: "2027-02-05T00:00:00Z" };
function periods() {
  const selection = { metric: "research_basis_completeness", group: null, record_id: "dec-1",
    start: basePeriod.start, end: basePeriod.end, as_of: basePeriod.as_of };
  const baseline = { start: selection.start, end: selection.end, as_of: selection.as_of, group: null,
    metric_version: "ux4-kpi-v2", source_version: "m05/m07/m08-decision-scope-v1", rule_versions: ["ux4-kpi-v2"],
    record_ids: ["dec-1"], population_digest: "a".repeat(64), numerator: "1", denominator: "2", accounting: null, quality: [] };
  const followup = { ...baseline, start: "2027-01-03", end: "2027-02-03", as_of: matured.as_of,
    record_ids: ["dec-2"], population_digest: "b".repeat(64), numerator: "9", denominator: "10" };
  return { selection, baseline, followup, contribution_delta: null, as_of: matured.as_of };
}

test("S21.4 F6 mature-day return comparison works after closing proposal or reload, and clears stale result on 403", async t => {
  const window = setupDom(t);
  const snapshot = {
    selection: { metric: "research_basis_completeness", group: null, record_id: "dec-1", start: "2026-12-01", end: "2027-01-01", as_of: basePeriod.as_of },
    metric_version: "ux4-kpi-v2", source_version: "m05/m07/m08-decision-scope-v1", rule_versions: ["ux4-kpi-v2"],
    value: "0.5", numerator: "1", denominator: "2", unit: "ratio",
    evidence: [{ module: "M05", resource: "decision_event", id: "dec-1", version: "1", at: "2026-12-10T00:00:00Z" }],
    fingerprint: "a".repeat(64),
  };
  let compareCall = 0;
  let period = basePeriod;
  const port = {
    expected_version: 2,
    async preview() { return snapshot; },
    async submit() { return { state: "confirmed", work_id: "m06-return-1" }; },
    async compare(workId) {
      compareCall++;
      if (compareCall === 2) throw { status: 403 };
      return {
        state: "comparable", comparable: true, work_id: workId, metric: "research_basis_completeness",
        unit: "ratio", ...periods(), baseline_value: "0.5", followup_value: "0.9",
        delta: "0.4", target: "0.8", target_met: true, policy_state: null, reasons: [],
      };
    },
  };
  const fetcher = async url => {
    if (String(url).includes("/records")) {
      return Response.json({
        period, mode: "module_data", metric_version: "ux4-kpi-v2",
        metric: "research_basis_completeness", source_version: "m05/m07/m08-decision-scope-v1",
        gaps: [], total: 1, next_offset: null,
        records: [{ id: "dec-1", at: "2026-12-10T00:00:00Z", numerator: "1", denominator: "2", group: null, state: "observed", sources: snapshot.evidence.map(e => ({ ...e, link: null })) }],
      });
    }
    return Response.json({
      period, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: false,
      metrics: [{
        id: "research_basis_completeness", title: "研究依據完整率", source: "M05", formula: "f", denominator_label: "d",
        unit: "ratio", state: "complete", value: "0.5", numerator: "1", denominator: "2",
        observations: 1, pending: 0, gaps: [], source_version: "m05/m07/m08-decision-scope-v1", can_drill: true, groups: [],
      }],
    });
  };
  window.mount(fetcher, port);
  await waitFor(() => window.document.body.textContent.includes("查看研究依據完整率來源"), window.document, "drill btn");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "查看研究依據完整率來源").click();
  await waitFor(() => window.document.body.textContent.includes("提出改善"), window.document, "handoff btn");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "提出改善").click();
  await waitFor(() => window.document.querySelector('form[aria-label="改善提案"]'), window.document, "proposal form");
  setValue(window, window.document.querySelector('input[name="owner_id"]'), "22222222-2222-2222-2222-222222222222");
  setValue(window, window.document.querySelector('input[name="problem"]'), "研究缺證");
  setValue(window, window.document.querySelector('input[name="measure"]'), "補強覆核");
  setValue(window, window.document.querySelector('input[name="target"]'), "0.8");
  setValue(window, window.document.querySelector('input[name="observe_from"]'), "2027-01-03");
  setValue(window, window.document.querySelector('input[name="observe_until"]'), "2027-02-03");
  await waitFor(() => [...window.document.querySelectorAll("button")].some(b => b.textContent === "核對改善來源" && !b.disabled), window.document, "check");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "核對改善來源").click();
  await waitFor(() => [...window.document.querySelectorAll("button")].some(b => b.textContent === "送出改善提案" && !b.disabled), window.document, "ready");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "送出改善提案").click();
  await waitFor(() => window.document.body.textContent.includes("m06-return-1"), window.document, "confirmed");
  // Close proposal -> confirmed work MUST remain selectable in 既有改善觀察期比較 without resubmitting!
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "關閉提案").click();
  await waitFor(() => !window.document.querySelector('form[aria-label="改善提案"]'), window.document, "closed");
  period = matured;
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "套用").click();
  await waitFor(() => window.document.body.textContent.includes("m06-return-1"), window.document, "maturity re-read");
  const compSection = () => window.document.querySelector('section[aria-label="既有改善觀察期比較"]');
  await waitFor(() => compSection()?.querySelector('select[name="improvement_work_id"]'), window.document, "existing work select");
  [...compSection().querySelectorAll("button")].find(b => b.textContent === "比較觀察期結果").click();
  await waitFor(() => compSection().textContent.includes("已達標"), window.document, "comparable success");
  assert.match(compSection().textContent, /母體 1 筆/);
  assert.match(compSection().textContent, /退款、成本與淨服務貢獻未知/);
  assert.match(compSection().textContent, /留存率 未知/);
  // Second compare throws 403 -> stale comparison result MUST be cleared!
  [...compSection().querySelectorAll("button")].find(b => b.textContent === "比較觀察期結果").click();
  await waitFor(() => compSection().textContent.includes("權限不足，無法比較此改善工作。"), window.document, "403 alert");
  assert.doesNotMatch(compSection().textContent, /已達標|基期|差額/);

  // Simulated reload on maturity day with host-supplied work reference (never opening Proposal!)
  const reloadWin = setupDom(t);
  const reloadPort = {
    expected_version: 3,
    works: [{ work_id: "m06-mature-99", metric: "research_basis_completeness", observe_from: "2027-01-03", observe_until: "2027-02-03" }],
    async preview() { throw new Error("must not preview"); },
    async submit() { throw new Error("must not submit"); },
    async compare(workId) {
      assert.equal(workId, "m06-mature-99");
      return {
        state: "comparable", comparable: true, work_id: workId, metric: "research_basis_completeness",
        unit: "ratio", ...periods(), baseline_value: "0.5", followup_value: "0.9",
        delta: "0.4", target: "0.8", target_met: true, policy_state: null, reasons: [],
      };
    },
  };
  reloadWin.mount(fetcher, reloadPort);
  await waitFor(() => reloadWin.document.querySelector('section[aria-label="既有改善觀察期比較"] select[name="improvement_work_id"]'), reloadWin.document, "reloaded work ref");
  [...reloadWin.document.querySelectorAll('section[aria-label="既有改善觀察期比較"] button')].find(b => b.textContent === "比較觀察期結果").click();
  await waitFor(() => reloadWin.document.querySelector('section[aria-label="既有改善觀察期比較"]').textContent.includes("已達標"), reloadWin.document, "reloaded compare");
});

test("S21.4 ungrouped research improvement handoff submits M06 with null group and compares outcome", async t => {
  const window = setupDom(t);
  const submitted = [];
  const snapshot = {
    selection: { metric: "research_basis_completeness", group: null, record_id: "dec-1", start: "2026-12-01", end: "2027-01-01", as_of: "2027-01-02T00:00:00Z" },
    metric_version: "ux4-kpi-v2", source_version: "m05/m07/m08-decision-scope-v1", rule_versions: ["ux4-kpi-v2"],
    value: "1", numerator: "1", denominator: "1", unit: "ratio",
    evidence: [{ module: "M05", resource: "decision_event", id: "dec-1", version: "1", at: "2026-12-10T00:00:00Z" }],
    fingerprint: "a".repeat(64),
  };
  const port = {
    expected_version: 2,
    async preview(sel) {
      assert.equal(sel.group, null);
      return snapshot;
    },
    async submit(req) {
      submitted.push(req);
      return { state: "confirmed", work_id: "m06-work-1" };
    },
    async compare(workId) {
      assert.equal(workId, "m06-work-1");
      return { state: "not_comparable", comparable: false, work_id: workId, metric: "research_basis_completeness", unit: "ratio", as_of: "2027-01-02T00:00:00Z", baseline_value: "1", followup_value: null, delta: null, target: "1", target_met: null, policy_state: null, reasons: ["改善觀察期尚未結束，僅供觀察、不可比較。"] };
    },
  };
  const fetcher = async url => {
    if (String(url).includes("/records")) {
      return Response.json({
        period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2",
        metric: "research_basis_completeness", source_version: "m05/m07/m08-decision-scope-v1",
        gaps: [], total: 1, next_offset: null,
        records: [{ id: "dec-1", at: "2026-12-10T00:00:00Z", numerator: "1", denominator: "1", group: null, state: "observed", sources: snapshot.evidence.map(e => ({ ...e, link: null })) }],
      });
    }
    return Response.json({
      period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: false,
      metrics: [{
        id: "research_basis_completeness", title: "研究依據完整率", source: "M05", formula: "f", denominator_label: "d",
        unit: "ratio", state: "complete", value: "1", numerator: "1", denominator: "1",
        observations: 1, pending: 0, gaps: [], source_version: "m05/m07/m08-decision-scope-v1", can_drill: true, groups: [],
      }],
    });
  };
  window.mount(fetcher, port);
  await waitFor(() => window.document.body.textContent.includes("查看研究依據完整率來源"), window.document, "drill btn");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "查看研究依據完整率來源").click();
  await waitFor(() => window.document.body.textContent.includes("提出改善"), window.document, "handoff btn");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "提出改善").click();
  await waitFor(() => window.document.querySelector('form[aria-label="改善提案"]'), window.document, "proposal form");
  setValue(window, window.document.querySelector('input[name="owner_id"]'), "22222222-2222-2222-2222-222222222222");
  setValue(window, window.document.querySelector('input[name="problem"]'), "研究缺證");
  setValue(window, window.document.querySelector('input[name="measure"]'), "補強覆核流程");
  setValue(window, window.document.querySelector('input[name="target"]'), "1");
  setValue(window, window.document.querySelector('input[name="observe_from"]'), "2027-01-03");
  setValue(window, window.document.querySelector('input[name="observe_until"]'), "2027-02-01");
  await waitFor(() => {
    const btn = [...window.document.querySelectorAll("button")].find(b => b.textContent === "核對改善來源");
    return btn && !btn.disabled;
  }, window.document, "check enabled");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "核對改善來源").click();
  await waitFor(() => [...window.document.querySelectorAll("button")].some(b => b.textContent === "送出改善提案" && !b.disabled), window.document, "ready state");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "送出改善提案").click();
  await waitFor(() => window.document.body.textContent.includes("m06-work-1"), window.document, "confirmed");
  assert.equal(submitted[0].module, "M06");
  assert.equal(submitted[0].selection.group, null);

  [...window.document.querySelectorAll("button")].find(b => b.textContent === "比較觀察期結果").click();
  await waitFor(() => window.document.body.textContent.includes("不可比較 · 改善觀察期尚未結束"), window.document, "compare result");
});

test("S21.4 negative permission 403 clears prior analytics content", async t => {
  const window = setupDom(t);
  const deniedFetcher = async () => new Response("forbidden", { status: 403 });
  window.mount(deniedFetcher);
  await waitFor(() => window.document.body.textContent.includes("目前身分無權查看此資料。"), window.document, "403 alert");
  assert.ok(!window.document.body.textContent.includes("規則整體成功率"));
  for (const name of ["source_filter", "service_filter", "rule_version_filter"]) {
    assert.equal(window.document.querySelector(`input[name="${name}"]`), null);
  }
  for (const label of ["查詢來源", "服務鏈", "規則版本", "套用來源篩選"]) {
    assert.ok(!window.document.body.textContent.includes(label), `unexpected leak on 403: ${label}`);
  }
});

test("S21.4 non-403 error retains server filters so user can clear invalid filter and recover", async t => {
  const window = setupDom(t);
  const seenUrls = [];
  const fetcher = async url => {
    const href = String(url);
    seenUrls.push(href);
    if (href.includes("source=BAD")) {
      return Response.json({ detail: "不支援的來源代碼篩選。" }, { status: 400 });
    }
    return Response.json({
      period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: false,
      metrics: [{
        id: "rule_conversion_rate", title: "規則整體成功率", source: "M10", formula: "f", denominator_label: "d",
        unit: "ratio", state: "unavailable", value: null, numerator: null, denominator: null,
        observations: 0, pending: 0, gaps: [], source_version: "m10-source-generation-v1", can_drill: true, groups: [],
      }],
    });
  };
  window.mount(fetcher);
  await waitFor(() => window.document.querySelector('input[name="source_filter"]'), window.document, "filter input");
  setValue(window, window.document.querySelector('input[name="source_filter"]'), "BAD");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "套用來源篩選").click();
  await waitFor(() => window.document.body.textContent.includes("不支援的來源代碼篩選。"), window.document, "400 alert");
  assert.ok(window.document.querySelector('input[name="source_filter"]'));
  const beforeClear = seenUrls.length;
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "清除來源篩選").click();
  await waitFor(() => window.document.body.textContent.includes("規則整體成功率"), window.document, "recovered");
  assert.ok(seenUrls.slice(beforeClear).some(u => u.includes("/analytics/metrics?") && !u.includes("source=")));
});

test("S21.4 G13a comparison ignores stale success and error across work switch, re-click, and Proposal", async t => {
  let period = matured;
  const fetcher = async url => {
    if (String(url).includes("/records")) {
      return Response.json({
        period, mode: "module_data", metric_version: "ux4-kpi-v2",
        metric: "research_basis_completeness", source_version: "m05/m07/m08-decision-scope-v1",
        gaps: [], total: 1, next_offset: null,
        records: [{ id: "dec-1", at: "2026-12-10T00:00:00Z", numerator: "1", denominator: "2", group: null, state: "observed", sources: [{ module: "M05", resource: "decision_event", id: "dec-1", version: "1", at: "2026-12-10T00:00:00Z", link: null }] }],
      });
    }
    return Response.json({
      period, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: false,
      metrics: [{
        id: "research_basis_completeness", title: "研究依據完整率", source: "M05", formula: "f", denominator_label: "d",
        unit: "ratio", state: "complete", value: "0.5", numerator: "1", denominator: "2",
        observations: 1, pending: 0, gaps: [], source_version: "m05/m07/m08-decision-scope-v1", can_drill: true, groups: [],
      }],
    });
  };
  const okResult = workId => ({
    state: "comparable", comparable: true, work_id: workId, metric: "research_basis_completeness",
    unit: "ratio", ...periods(), baseline_value: "0.5", followup_value: "0.9",
    delta: "0.4", target: "0.8", target_met: true, policy_state: null, reasons: [],
  });

  // 1. Existing work switch: slow success for other-work must NOT render under m06-mature-99
  const win1 = setupDom(t);
  const compSection = w => w.document.querySelector('section[aria-label="既有改善觀察期比較"]');
  const switchPort = {
    expected_version: 3,
    works: [
      { work_id: "other-work", metric: "research_basis_completeness", observe_from: "2027-01-03", observe_until: "2027-02-03" },
      { work_id: "m06-mature-99", metric: "research_basis_completeness", observe_from: "2027-01-03", observe_until: "2027-02-03" },
    ],
    async preview() { throw new Error("must not preview"); },
    async submit() { throw new Error("must not submit"); },
    async compare(workId) {
      await new Promise(r => setTimeout(r, 120));
      return okResult(workId);
    },
  };
  win1.mount(fetcher, switchPort);
  await waitFor(() => compSection(win1)?.querySelector('select[name="improvement_work_id"]'), win1.document, "switch select");
  [...compSection(win1).querySelectorAll("button")].find(b => b.textContent === "比較觀察期結果").click();
  setValue(win1, compSection(win1).querySelector('select[name="improvement_work_id"]'), "m06-mature-99");
  await new Promise(r => setTimeout(r, 250));
  assert.doesNotMatch(compSection(win1).textContent, /50%|90%|已達標|基期|差額/);

  // 2. Existing work switch: slow 403 for other-work must NOT render under m06-mature-99
  const win2 = setupDom(t);
  const switchErrPort = {
    ...switchPort,
    async compare() {
      await new Promise(r => setTimeout(r, 120));
      throw { status: 403 };
    },
  };
  win2.mount(fetcher, switchErrPort);
  await waitFor(() => compSection(win2)?.querySelector('select[name="improvement_work_id"]'), win2.document, "switch err select");
  [...compSection(win2).querySelectorAll("button")].find(b => b.textContent === "比較觀察期結果").click();
  setValue(win2, compSection(win2).querySelector('select[name="improvement_work_id"]'), "m06-mature-99");
  await new Promise(r => setTimeout(r, 250));
  assert.doesNotMatch(compSection(win2).textContent, /權限不足/);

  // 3. Same work re-click: slow success vs fast 403, then slow 403 vs fast success
  const win3 = setupDom(t);
  let callIdx = 0;
  const reclickPort = {
    expected_version: 3,
    works: [{ work_id: "m06-mature-99", metric: "research_basis_completeness", observe_from: "2027-01-03", observe_until: "2027-02-03" }],
    async preview() { throw new Error("must not preview"); },
    async submit() { throw new Error("must not submit"); },
    async compare(workId) {
      const n = ++callIdx;
      if (n === 1) { await new Promise(r => setTimeout(r, 150)); return okResult(workId); }
      if (n === 2) { await new Promise(r => setTimeout(r, 20)); throw { status: 403 }; }
      if (n === 3) { await new Promise(r => setTimeout(r, 150)); throw { status: 403 }; }
      await new Promise(r => setTimeout(r, 20));
      return okResult(workId);
    },
  };
  win3.mount(fetcher, reclickPort);
  await waitFor(() => compSection(win3)?.querySelector('select[name="improvement_work_id"]'), win3.document, "reclick select");
  const btn3 = () => [...compSection(win3).querySelectorAll("button")].find(b => b.textContent === "比較觀察期結果");
  btn3().click();
  btn3().click();
  await waitFor(() => compSection(win3).textContent.includes("權限不足，無法比較此改善工作。"), win3.document, "fast 403");
  await new Promise(r => setTimeout(r, 200));
  assert.match(compSection(win3).textContent, /權限不足，無法比較此改善工作。/);
  assert.doesNotMatch(compSection(win3).textContent, /已達標|基期|差額/);

  btn3().click();
  btn3().click();
  await waitFor(() => compSection(win3).textContent.includes("已達標"), win3.document, "fast success");
  await new Promise(r => setTimeout(r, 200));
  assert.match(compSection(win3).textContent, /已達標/);
  assert.doesNotMatch(compSection(win3).textContent, /權限不足/);

  // 4. Proposal comparison entry point: same re-click race guard
  period = basePeriod;
  const win4 = setupDom(t);
  let propCall = 0;
  const snapshot = {
    selection: { metric: "research_basis_completeness", group: null, record_id: "dec-1", start: "2026-12-01", end: "2027-01-01", as_of: basePeriod.as_of },
    metric_version: "ux4-kpi-v2", source_version: "m05/m07/m08-decision-scope-v1", rule_versions: ["ux4-kpi-v2"],
    value: "0.5", numerator: "1", denominator: "2", unit: "ratio",
    evidence: [{ module: "M05", resource: "decision_event", id: "dec-1", version: "1", at: "2026-12-10T00:00:00Z" }],
    fingerprint: "a".repeat(64),
  };
  const propPort = {
    expected_version: 2,
    async preview() { return snapshot; },
    async submit() { return { state: "confirmed", work_id: "m06-prop-race-1" }; },
    async compare(workId) {
      const n = ++propCall;
      if (n === 1) { await new Promise(r => setTimeout(r, 150)); return okResult(workId); }
      if (n === 2) { await new Promise(r => setTimeout(r, 20)); throw { status: 403 }; }
      if (n === 3) { await new Promise(r => setTimeout(r, 150)); throw { status: 403 }; }
      await new Promise(r => setTimeout(r, 20));
      return okResult(workId);
    },
  };
  win4.mount(fetcher, propPort);
  await waitFor(() => win4.document.body.textContent.includes("查看研究依據完整率來源"), win4.document, "prop drill");
  [...win4.document.querySelectorAll("button")].find(b => b.textContent === "查看研究依據完整率來源").click();
  await waitFor(() => win4.document.body.textContent.includes("提出改善"), win4.document, "prop handoff");
  [...win4.document.querySelectorAll("button")].find(b => b.textContent === "提出改善").click();
  await waitFor(() => win4.document.querySelector('form[aria-label="改善提案"]'), win4.document, "prop form");
  setValue(win4, win4.document.querySelector('input[name="owner_id"]'), "22222222-2222-2222-2222-222222222222");
  setValue(win4, win4.document.querySelector('input[name="problem"]'), "研究缺證");
  setValue(win4, win4.document.querySelector('input[name="measure"]'), "補強覆核");
  setValue(win4, win4.document.querySelector('input[name="target"]'), "0.8");
  setValue(win4, win4.document.querySelector('input[name="observe_from"]'), "2027-01-03");
  setValue(win4, win4.document.querySelector('input[name="observe_until"]'), "2027-02-03");
  await waitFor(() => [...win4.document.querySelectorAll("button")].some(b => b.textContent === "核對改善來源" && !b.disabled), win4.document, "prop check");
  [...win4.document.querySelectorAll("button")].find(b => b.textContent === "核對改善來源").click();
  await waitFor(() => [...win4.document.querySelectorAll("button")].some(b => b.textContent === "送出改善提案" && !b.disabled), win4.document, "prop ready");
  [...win4.document.querySelectorAll("button")].find(b => b.textContent === "送出改善提案").click();
  const propSection = () => win4.document.querySelector('section[aria-label="改善觀察期比較"]');
  await waitFor(() => propSection(), win4.document, "prop compare section");
  const propBtn = () => [...propSection().querySelectorAll("button")].find(b => b.textContent === "比較觀察期結果");
  propBtn().click();
  propBtn().click();
  await waitFor(() => propSection().textContent.includes("權限不足，無法比較此改善工作。"), win4.document, "prop fast 403");
  await new Promise(r => setTimeout(r, 200));
  assert.match(propSection().textContent, /權限不足，無法比較此改善工作。/);
  assert.doesNotMatch(propSection().textContent, /已達標|基期|差額/);

  propBtn().click();
  propBtn().click();
  await waitFor(() => propSection().textContent.includes("已達標"), win4.document, "prop fast success");
  await new Promise(r => setTimeout(r, 200));
  assert.match(propSection().textContent, /已達標/);
  assert.doesNotMatch(propSection().textContent, /權限不足/);
});

test("S21.4 G10/G13a Proposal validate enforces 366-day observe window without blocking unknown replay", async t => {
  const window = setupDom(t);
  let calls = 0;
  const port = {
    expected_version: 2,
    async preview() { calls++; throw new Error("must not preview"); },
    async submit() { calls++; throw new Error("must not submit"); },
  };
  const fetcher = async url => {
    if (String(url).includes("/records")) {
      return Response.json({
        period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2",
        metric: "research_basis_completeness", source_version: "m05/m07/m08-decision-scope-v1",
        gaps: [], total: 1, next_offset: null,
        records: [{ id: "dec-1", at: "2026-12-10T00:00:00Z", numerator: "1", denominator: "2", group: null, state: "observed", sources: [{ module: "M05", resource: "decision_event", id: "dec-1", version: "1", at: "2026-12-10T00:00:00Z", link: null }] }],
      });
    }
    return Response.json({
      period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: false,
      metrics: [{
        id: "research_basis_completeness", title: "研究依據完整率", source: "M05", formula: "f", denominator_label: "d",
        unit: "ratio", state: "complete", value: "0.5", numerator: "1", denominator: "2",
        observations: 1, pending: 0, gaps: [], source_version: "m05/m07/m08-decision-scope-v1", can_drill: true, groups: [],
      }],
    });
  };
  window.mount(fetcher, port);
  await waitFor(() => window.document.body.textContent.includes("查看研究依據完整率來源"), window.document, "drill");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "查看研究依據完整率來源").click();
  await waitFor(() => window.document.body.textContent.includes("提出改善"), window.document, "handoff");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "提出改善").click();
  await waitFor(() => window.document.querySelector('form[aria-label="改善提案"]'), window.document, "form");
  const checkBtn = () => [...window.document.querySelectorAll("button")].find(b => b.textContent === "核對改善來源");
  const msg = () => window.document.querySelector("#improvement-validation").textContent;
  setValue(window, window.document.querySelector('input[name="owner_id"]'), "22222222-2222-2222-2222-222222222222");
  setValue(window, window.document.querySelector('input[name="problem"]'), "研究缺證");
  setValue(window, window.document.querySelector('input[name="measure"]'), "補強覆核");
  setValue(window, window.document.querySelector('input[name="target"]'), "0.8");

  // Non-leap year: 2027-01-03 -> 2028-01-04 is exactly 366 days (enabled), 2028-01-05 is 367 days (disabled)
  setValue(window, window.document.querySelector('input[name="observe_from"]'), "2027-01-03");
  setValue(window, window.document.querySelector('input[name="observe_until"]'), "2028-01-04");
  await waitFor(() => checkBtn() && !checkBtn().disabled, window.document, "366 enabled");
  assert.equal(msg(), "");
  setValue(window, window.document.querySelector('input[name="observe_until"]'), "2028-01-05");
  await waitFor(() => checkBtn() && checkBtn().disabled, window.document, "367 disabled");
  assert.match(msg(), /366 天/);
  checkBtn().click();
  assert.equal(calls, 0);

  // Leap year: 2028-01-03 -> 2029-01-03 is exactly 366 days (enabled), 2029-01-04 is 367 days (disabled)
  setValue(window, window.document.querySelector('input[name="observe_from"]'), "2028-01-03");
  setValue(window, window.document.querySelector('input[name="observe_until"]'), "2029-01-03");
  await waitFor(() => checkBtn() && !checkBtn().disabled, window.document, "leap 366 enabled");
  setValue(window, window.document.querySelector('input[name="observe_until"]'), "2029-01-04");
  await waitFor(() => checkBtn() && checkBtn().disabled, window.document, "leap 367 disabled");
  assert.match(msg(), /366 天/);
  assert.equal(calls, 0);
});

test("S21.4 E02 customer_results gap listed and dispatchable when economics is complete, disappears once filled, and recovers same key", async t => {
  const makeEcon = (crState, fcState = "complete") => ({
    period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2",
    currency: "TWD", close_state: "synthetic_cost_statement", policy_state: "TBD", state: "complete", gaps: [],
    consolidated: { receivable: "100", collected: "100", settled: null, psp_fee: null, prepaid: null, recognized: "100", refunded: "0", commission_paid: null },
    chains: [
      { id: "online_model", flows: { recognized: "100" }, costs: { shared_research: "10", ai: "5", data: "5", labor: "10", fulfilment: "10" }, total_cost: "40", direct_cost: "20", shared_cost: "20", contribution: "60" },
      { id: "standard_advisory", flows: { recognized: "0" }, costs: { shared_research: "0", ai: "0", data: "0", labor: "0", fulfilment: "0" }, total_cost: "0", direct_cost: "0", shared_cost: "0", contribution: "0" },
      { id: "guided_member", flows: { recognized: "0" }, costs: { shared_research: "0", ai: "0", data: "0", labor: "0", fulfilment: "0" }, total_cost: "0", direct_cost: "0", shared_cost: "0", contribution: "0" },
    ],
    cost_totals: { shared_research: "10", ai: "5", data: "5", labor: "10", fulfilment: "10" },
    total_cost: "40", direct_cost: "20", shared_cost: "20", contribution: "60",
    customer_results: crState === "complete"
      ? { state: "complete", value: "55", currency: "TWD", gaps: [], sources: [{ module: "M02", resource: "verified_member_statement", id: "s1", at: "2026-12-10T00:00:00Z", version: "v1", link: null }] }
      : { state: "unavailable", value: null, currency: null, gaps: ["尚未接通獲授權的客戶實績來源，不得以模型池績效代替。"], sources: [] },
    forecast: fcState === "complete"
      ? { state: "complete", expected_contribution: "999", currency: "TWD", gaps: [], sources: [{ module: "M02_PRICING", resource: "pricing_forecast", id: "f1", at: "2026-12-10T00:00:00Z", version: "v1", link: null }] }
      : { state: "unavailable", expected_contribution: null, currency: null, gaps: ["尚未接通獨立預測來源，已實現數字不受影響。"], sources: [] },
    entries: [
      { kind: "recognized", chain: "online_model", amount: "100", currency: "TWD", source: { module: "M14", resource: "posted_revenue", id: "r1", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
      { kind: "recognized", chain: "standard_advisory", amount: "0", currency: "TWD", source: { module: "M14", resource: "posted_revenue", id: "r2", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
      { kind: "recognized", chain: "guided_member", amount: "0", currency: "TWD", source: { module: "M14", resource: "posted_revenue", id: "r3", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
    ],
    allocations: [
      { category: "shared_research", source_cost: "10", currency: "TWD", shares: [{ chain: "online_model", amount: "10", weight: 1 }], source: { module: "SYN", resource: "cost", id: "c1", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
      { category: "ai", source_cost: "5", currency: "TWD", shares: [{ chain: "online_model", amount: "5", weight: 1 }], source: { module: "SYN", resource: "cost", id: "c2", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
      { category: "data", source_cost: "5", currency: "TWD", shares: [{ chain: "online_model", amount: "5", weight: 1 }], source: { module: "SYN", resource: "cost", id: "c3", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
      { category: "labor", source_cost: "10", currency: "TWD", shares: [{ chain: "online_model", amount: "10", weight: 1 }], source: { module: "SYN", resource: "cost", id: "c4", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
      { category: "fulfilment", source_cost: "10", currency: "TWD", shares: [{ chain: "online_model", amount: "10", weight: 1 }], source: { module: "SYN", resource: "cost", id: "c5", at: "2026-12-10T00:00:00Z", version: "v1", link: null } },
    ],
  });

  const makeFetcher = (crState, canViewEconomics = true) => async url => {
    if (String(url).includes("/service-economics")) return Response.json(makeEcon(crState));
    return Response.json({ period: basePeriod, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: canViewEconomics, metrics: [] });
  };

  // 1. Missing customer_results with complete economics is listed and dispatchable (default module M02)
  const win = setupDom(t);
  const sent = [];
  const gapPort = {
    expected_version: 1,
    async dispatch(req) {
      sent.push(req);
      throw new TypeError("Failed to fetch");
    },
    async recover(req) {
      sent.push(req);
      return { state: "confirmed", work_id: "gap-cr-1" };
    },
  };
  win.mount(makeFetcher("unavailable"), undefined, gapPort);
  await waitFor(() => win.document.body.textContent.includes("查資料缺口") && win.document.body.textContent.includes("服務貢獻"), win.document, "econ loaded");
  assert.match(win.document.body.textContent, /60/);
  [...win.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => win.document.querySelector('select[name="gap_target"]'), win.document, "customer_results target");
  const gapPanel = win.document.querySelector('section[aria-label="資料缺口"]');
  assert.match(gapPanel.textContent, /客戶授權實績/);
  assert.match(gapPanel.textContent, /尚未接通獲授權的客戶實績來源/);
  assert.doesNotMatch(gapPanel.textContent, /目前可見資料未列出缺口/);
  const opts = [...win.document.querySelectorAll('select[name="gap_target"] option')].map(o => ({ value: o.value, text: o.textContent }));
  assert.deepEqual(opts, [{ value: "customer_results", text: "客戶授權實績（財務）" }]);
  assert.equal(win.document.querySelector('select[name="gap_module"]').value, "M02");
  setValue(win, win.document.querySelector('input[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
  setValue(win, win.document.querySelector('input[name="gap_summary"]'), "缺授權客戶實績");
  await waitFor(() => [...win.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => b.textContent === "派補資料來源" && !b.disabled), win.document, "dispatch enabled");
  [...win.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "派補資料來源").click();
  await waitFor(() => win.document.body.textContent.includes("派工結果未知"), win.document, "unknown state");
  // Close & reopen panel -> preserves same idempotency key and recovers confirmed
  [...win.document.querySelectorAll("button")].find(b => b.textContent === "關閉資料缺口").click();
  await waitFor(() => !win.document.querySelector('input[name="gap_owner_id"]'), win.document, "panel closed");
  [...win.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => [...win.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => b.textContent === "以原鍵查回"), win.document, "reopened replay");
  [...win.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "以原鍵查回").click();
  await waitFor(() => win.document.body.textContent.includes("gap-cr-1"), win.document, "confirmed cr gap");
  assert.equal(sent.length, 2);
  assert.equal(sent[0].scope, "customer_results");
  assert.equal(sent[0].metric, null);
  assert.equal(sent[0].module, "M02");
  assert.equal(sent[0].idempotency_key, sent[1].idempotency_key);
  assert.equal(sent[0].group, undefined);
  assert.equal(sent[0].source, undefined);
  assert.equal(sent[0].service, undefined);
  assert.equal(sent[0].rule_version, undefined);
  assert.deepEqual(sent[0], sent[1]);

  // 2. Once filled, no gap is listed and dispatch button disappears
  const winFilled = setupDom(t);
  winFilled.mount(makeFetcher("complete"), undefined, gapPort);
  await waitFor(() => winFilled.document.body.textContent.includes("55 元"), winFilled.document, "filled cr");
  [...winFilled.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => winFilled.document.body.textContent.includes("目前可見分析期間沒有可派補的資料缺口"), winFilled.document, "no gaps left");
  assert.doesNotMatch(winFilled.document.querySelector('section[aria-label="資料缺口"]').textContent, /客戶授權實績|獨立預測/);
  assert.equal(winFilled.document.querySelector(".analytics-gap-dispatch button"), null);

  // 3. Without economics permission, customer_results is never listed or dispatchable
  const winDenied = setupDom(t);
  winDenied.mount(makeFetcher("unavailable", false), undefined, gapPort);
  await waitFor(() => winDenied.document.body.textContent.includes("查資料缺口"), winDenied.document, "denied loaded");
  [...winDenied.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => winDenied.document.body.textContent.includes("目前可見分析期間沒有可派補的資料缺口"), winDenied.document, "no gaps for non-finance");
  assert.doesNotMatch(winDenied.document.querySelector('section[aria-label="資料缺口"]').textContent, /客戶授權實績/);
  assert.equal(winDenied.document.querySelector(".analytics-gap-dispatch button"), null);
});

test("S21.4 只讀宿主回讀既有工作，分列兩期帳務與品質，拒絕錯配與未核定貢獻", async t => {
  const win = setupDom(t);
  const doc = win.document;
  const metric = "research_basis_completeness";
  const work = { work_id: "work-m06", metric, observe_from: "2027-01-03", observe_until: "2027-02-03" };
  const results = { ...periods(), state: "comparable", comparable: true, metric, work_id: work.work_id,
    unit: "ratio", baseline_value: "0.5", followup_value: "0.9", delta: "0.4", target: "0.8",
    target_met: true, policy_state: "approved", contribution_delta: "300", reasons: [] };
  const ledger = { policy_state: "approved", currency: "TWD", statement_version: "ledger-v1",
    recognized: "2000", collected: "2500", refunded: "100", commission_paid: "0",
    direct_cost: "700", shared_cost: "300", total_cost: "1000", contribution: "1000",
    evidence_digest: "c".repeat(64), gaps: [] };
  results.baseline.accounting = ledger;
  results.followup.accounting = { ...ledger, recognized: "2300", contribution: "1300", evidence_digest: "d".repeat(64) };
  results.followup.quality = [{ metric: "complaint_rate", group: null, source_version: "service-v1",
    value: "0.2", numerator: "1", denominator: "5" }];
  let tamper = () => {};
  const requests = [];
  win.mount(async (url, init) => {
    if (init?.method === "POST") {
      requests.push([url, JSON.parse(init.body)]);
      const result = structuredClone(results);
      tamper(result);
      return Response.json(result);
    }
    const common = { period: matured, mode: "module_data", metric_version: "ux4-kpi-v2" };
    if (url.includes("/service-economics")) return Response.json({
      ...common, state: "unavailable", policy_state: "TBD", gaps: [], chains: [], entries: [],
      allocations: [], consolidated: {}, cost_totals: {}, total_cost: null, contribution: null,
    });
    return Response.json({ ...common, can_view_economics: true,
      handoff: { improvement_version: null, data_gap_version: null, works: [work] },
      metrics: [{ id: metric, title: "研究依據完整率", source: "M05", formula: "f", denominator_label: "d",
        unit: "ratio", state: "complete", value: "0.5", numerator: "1", denominator: "2", observations: 1,
        pending: 0, gaps: [], source_version: results.baseline.source_version, can_drill: true, groups: [] }],
    });
  });
  const section = () => doc.querySelector('section[aria-label="既有改善觀察期比較"]');
  await waitFor(() => section()?.querySelector("button"), doc);
  section().querySelector("button").click();
  await waitFor(() => section().textContent.includes("已達標"), doc);
  assert.deepEqual(requests, [["/api/v1/analytics/improvements/compare", { work_id: work.work_id, as_of: matured.as_of }]]);
  const content = section().textContent;
  assert.match(content, /已認列收入 2,000 TWD · 實收 2,500 TWD · 已退款 100 TWD/);
  assert.match(content, /直接成本 700 TWD · 共同分攤成本 300 TWD · 總成本 1,000 TWD/);
  assert.match(content, /已認列收入 2,300 TWD/);
  assert.match(content, /全期間淨服務貢獻差額 300 TWD/);
  assert.match(content, /客訴率 未知/);
  assert.match(content, /客訴率 .*20%（1 \/ 5，來源 service-v1/);
  for (tamper of [
    r => { r.work_id = "other"; },
    r => { r.followup.start = r.baseline.start; },
    r => { r.baseline.record_ids = ["other"]; },
    r => { r.followup.rule_versions = ["different"]; },
    r => { r.baseline.source_version = r.followup.source_version = "TBD"; },
    r => { r.followup.accounting.policy_state = "TBD"; },
    r => { r.baseline.accounting = null; },
  ]) {
    const count = requests.length;
    section().querySelector("button").click();
    await waitFor(() => requests.length > count && section().textContent.includes("無法讀取改善"), doc);
    assert.doesNotMatch(section().textContent, /已達標|TWD|service-v1/);
  }
  assert.ok(requests.every(([url]) => url.endsWith("/compare")));
});

test("F2 DataGapDispatch retains unknown attempt and original key across advancing as_of, and isolates on identity/revocation", async t => {
  const win = setupDom(t);
  let now = Date.parse("2026-12-31T16:00:00Z");
  let forbidden = false;
  const makeFetcher = () => async url => {
    if (forbidden) return new Response(null, { status: 403 });
    const parsed = new URL(String(url), "https://example.invalid");
    if (parsed.pathname.endsWith("/metrics") && !parsed.searchParams.get("as_of")) {
      now += 60_000;
    }
    const period = { ...basePeriod, as_of: new Date(now).toISOString() };
    if (parsed.pathname.endsWith("/service-economics")) {
      return Response.json({
        period, mode: "module_data", metric_version: "ux4-kpi-v2", currency: "TWD",
        close_state: null, policy_state: "TBD", state: "unavailable", gaps: ["尚缺正式成本清冊"],
        consolidated: {}, chains: [], cost_totals: {}, total_cost: null, contribution: null, entries: [], allocations: [],
      });
    }
    return Response.json({ period, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: true, metrics: [] });
  };
  const calls = [];
  let attempt = 0;
  const backendFetch = async (_url, init) => {
    calls.push({ headers: init.headers, body: JSON.parse(init.body) });
    attempt += 1;
    if (attempt === 1) throw new TypeError("Failed to fetch");
    return Response.json({ state: "confirmed", work_id: "gap-asof-1" });
  };
  const fetcher = makeFetcher();
  const port = win.createDataGapHttpPort(backendFetch, { expected_version: 5 });
  win.mount(fetcher, undefined, port);
  await waitFor(() => win.document.body.textContent.includes("查資料缺口"), win.document, "open gap");
  [...win.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => win.document.querySelector('input[name="gap_owner_id"]'), win.document, "owner input");
  setValue(win, win.document.querySelector('input[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
  setValue(win, win.document.querySelector('input[name="gap_summary"]'), "補跨快照成本清冊");
  await waitFor(() => [...win.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => b.textContent === "派補資料來源" && !b.disabled), win.document, "send enabled");
  [...win.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "派補資料來源").click();
  await waitFor(() => win.document.body.textContent.includes("派工結果未知"), win.document, "unknown");
  const originalAsOf = calls[0].body.as_of;
  // Re-apply advances metrics as_of and remounts Results (closing DataGaps panel).
  [...win.document.querySelectorAll("button")].find(b => b.textContent === "套用").click();
  await waitFor(() => !win.document.querySelector('input[name="gap_summary"]'), win.document, "gap closed on reapply");
  await waitFor(() => win.document.body.textContent.includes("查資料缺口"), win.document, "reopen btn after reapply");
  [...win.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => [...win.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => b.textContent === "以原鍵查回"), win.document, "lookup btn after advancing as_of");
  assert.equal([...win.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => b.textContent === "派補資料來源"), false);
  assert.equal(win.document.querySelector('select[name="gap_target"]').disabled, true);
  assert.equal(win.document.querySelector('input[name="gap_summary"]').value, "補跨快照成本清冊");
  assert.equal(win.document.querySelector('input[name="gap_summary"]').readOnly, true);
  [...win.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "以原鍵查回").click();
  await waitFor(() => win.document.body.textContent.includes("gap-asof-1"), win.document, "confirmed");
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[1].body, calls[0].body);
  assert.equal(calls[1].body.as_of, originalAsOf);
  assert.equal(calls[0].headers["If-Match"], '"5"');
  assert.equal(calls[1].headers["If-Match"], '"5"');
  assert.equal(calls[0].headers["Analytics-Lookup-Only"], undefined);
  assert.equal(calls[1].headers["Analytics-Lookup-Only"], "true");

  // Identity change (new fetcher) and 403 revocation both clear unresolved attempts across moving as_of.
  const win2 = setupDom(t);
  let calls2 = 0;
  const f2 = makeFetcher();
  const p2 = win2.createDataGapHttpPort(async () => { calls2++; throw new TypeError("lost"); }, { expected_version: 5 });
  win2.mount(f2, undefined, p2);
  await waitFor(() => win2.document.body.textContent.includes("查資料缺口"), win2.document);
  [...win2.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => win2.document.querySelector('input[name="gap_owner_id"]'), win2.document);
  setValue(win2, win2.document.querySelector('input[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
  setValue(win2, win2.document.querySelector('input[name="gap_summary"]'), "待撤權");
  await waitFor(() => [...win2.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => !b.disabled), win2.document);
  [...win2.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "派補資料來源").click();
  await waitFor(() => win2.document.body.textContent.includes("派工結果未知"), win2.document);
  // 403 revokes
  forbidden = true;
  [...win2.document.querySelectorAll("button")].find(b => b.textContent === "套用").click();
  await waitFor(() => win2.document.querySelector('[role="alert"]'), win2.document);
  forbidden = false;
  [...win2.document.querySelectorAll("button")].find(b => b.textContent === "套用").click();
  await waitFor(() => !win2.document.querySelector('[role="alert"]') && win2.document.body.textContent.includes("查資料缺口"), win2.document);
  [...win2.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  await waitFor(() => win2.document.querySelector('input[name="gap_summary"]'), win2.document);
  assert.equal(win2.document.querySelector('input[name="gap_summary"]').value, "");
  assert.equal([...win2.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => b.textContent === "以原鍵查回"), false);
  // New fetcher identity isolates
  setValue(win2, win2.document.querySelector('input[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
  setValue(win2, win2.document.querySelector('input[name="gap_summary"]'), "身分切換");
  await waitFor(() => [...win2.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => !b.disabled), win2.document);
  [...win2.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "派補資料來源").click();
  await waitFor(() => win2.document.body.textContent.includes("派工結果未知"), win2.document);
  const oldInput = win2.document.querySelector('input[name="gap_summary"]');
  win2.mount(makeFetcher(), undefined, p2);
  await waitFor(() => {
    const cur = win2.document.querySelector('input[name="gap_summary"]');
    return cur !== oldInput && (!cur || cur.value === "");
  }, win2.document, "new session replaces DataGapDispatch");
  await waitFor(() => win2.document.body.textContent.includes("不可計算（成本缺類）"), win2.document, "new identity loaded");
  if (!win2.document.querySelector('input[name="gap_summary"]')) {
    [...win2.document.querySelectorAll("button")].find(b => b.textContent === "查資料缺口").click();
  }
  await waitFor(() => win2.document.querySelector('input[name="gap_summary"]'), win2.document);
  assert.equal(win2.document.querySelector('input[name="gap_summary"]').value, "");
  assert.equal([...win2.document.querySelectorAll(".analytics-gap-dispatch button")].some(b => b.textContent === "以原鍵查回"), false);
  assert.equal(calls2, 2);
});

test("F6 DataGapDispatch unlocks target selector after confirmed and allows dispatching a second gap across advancing as_of", async t => {
  const metric = id => ({
    id, title: id, source: "M13", formula: "f", denominator_label: "d", unit: "ratio",
    state: "unavailable", value: null, numerator: null, denominator: null,
    observations: 0, pending: 0, gaps: ["缺來源 " + id], source_version: "m13-v1", can_drill: true, groups: [],
  });
  const btn = (doc, label) => [...doc.querySelectorAll("button")].find(b => b.textContent === label);

  // Case 1: Same snapshot — confirming the first gap keeps gap_target enabled so the second can be dispatched immediately.
  {
    const win = setupDom(t);
    const doc = win.document;
    let now = Date.parse("2026-12-31T16:00:00Z");
    const fetcher = async url => {
      const p = new URL(String(url), "https://example.invalid");
      if (p.pathname.endsWith("/metrics") && !p.searchParams.get("as_of")) now += 60_000;
      return Response.json({
        period: { ...basePeriod, as_of: new Date(now).toISOString() },
        mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: false,
        metrics: [metric("complaint_rate"), metric("obligation_completion_rate")],
      });
    };
    const calls = [];
    const port = win.createDataGapHttpPort(async (_u, init) => {
      calls.push(JSON.parse(init.body));
      return Response.json({ state: "confirmed", work_id: "gap-" + calls.length });
    }, { expected_version: 5 });
    win.mount(fetcher, undefined, port);
    await waitFor(() => btn(doc, "查資料缺口"), doc, "open gap same snapshot");
    btn(doc, "查資料缺口").click();
    await waitFor(() => doc.querySelector('[name="gap_owner_id"]'), doc, "owner input");
    setValue(win, doc.querySelector('[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
    setValue(win, doc.querySelector('[name="gap_summary"]'), "補第一項");
    await waitFor(() => btn(doc, "派補資料來源") && !btn(doc, "派補資料來源").disabled, doc, "send first enabled");
    btn(doc, "派補資料來源").click();
    await waitFor(() => doc.body.textContent.includes("gap-1"), doc, "gap-1 confirmed");
    const sel = doc.querySelector('[name="gap_target"]');
    assert.equal(sel.disabled, false);
    assert.equal(doc.querySelector('[name="gap_summary"]').readOnly, true);
    setValue(win, sel, "metric:obligation_completion_rate");
    await waitFor(() => doc.querySelector('[name="gap_summary"]').readOnly === false, doc, "second target unlocked");
    setValue(win, doc.querySelector('[name="gap_owner_id"]'), "22222222-2222-2222-2222-222222222222");
    setValue(win, doc.querySelector('[name="gap_summary"]'), "補第二項");
    await waitFor(() => btn(doc, "派補資料來源") && !btn(doc, "派補資料來源").disabled, doc, "send second enabled");
    btn(doc, "派補資料來源").click();
    await waitFor(() => doc.body.textContent.includes("gap-2"), doc, "gap-2 confirmed");
    assert.equal(calls.length, 2);
    assert.equal(calls[0].metric, "complaint_rate");
    assert.equal(calls[1].metric, "obligation_completion_rate");
    assert.notEqual(calls[0].idempotency_key, calls[1].idempotency_key);
  }

  // Case 2: Advancing as_of — after confirming complaint_rate and re-applying, the second gap can be selected and dispatched with a new key.
  {
    const win = setupDom(t);
    const doc = win.document;
    let now = Date.parse("2026-12-31T16:00:00Z");
    const fetcher = async url => {
      const p = new URL(String(url), "https://example.invalid");
      if (p.pathname.endsWith("/metrics") && !p.searchParams.get("as_of")) now += 60_000;
      return Response.json({
        period: { ...basePeriod, as_of: new Date(now).toISOString() },
        mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: false,
        metrics: [metric("complaint_rate"), metric("obligation_completion_rate")],
      });
    };
    const calls = [];
    const port = win.createDataGapHttpPort(async (_u, init) => {
      calls.push(JSON.parse(init.body));
      return Response.json({ state: "confirmed", work_id: "gap-" + calls.length });
    }, { expected_version: 5 });
    win.mount(fetcher, undefined, port);
    await waitFor(() => btn(doc, "查資料缺口"), doc, "open gap advancing");
    btn(doc, "查資料缺口").click();
    await waitFor(() => doc.querySelector('[name="gap_owner_id"]'), doc, "owner input advancing");
    setValue(win, doc.querySelector('[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
    setValue(win, doc.querySelector('[name="gap_summary"]'), "補第一項");
    await waitFor(() => btn(doc, "派補資料來源") && !btn(doc, "派補資料來源").disabled, doc, "send first advancing");
    btn(doc, "派補資料來源").click();
    await waitFor(() => doc.body.textContent.includes("gap-1"), doc, "gap-1 confirmed advancing");

    btn(doc, "套用").click();
    await waitFor(() => !doc.querySelector('[name="gap_summary"]'), doc, "panel closed on reapply");
    await waitFor(() => btn(doc, "查資料缺口"), doc, "reopen btn");
    btn(doc, "查資料缺口").click();
    await waitFor(() => doc.querySelector('[name="gap_summary"]'), doc, "reopened form");
    const sel = doc.querySelector('[name="gap_target"]');
    assert.equal(sel.disabled, false);
    assert.equal(doc.querySelector('[name="gap_summary"]').readOnly, false);
    setValue(win, sel, "metric:obligation_completion_rate");
    setValue(win, doc.querySelector('[name="gap_owner_id"]'), "22222222-2222-2222-2222-222222222222");
    setValue(win, doc.querySelector('[name="gap_summary"]'), "補第二項");
    await waitFor(() => btn(doc, "派補資料來源") && !btn(doc, "派補資料來源").disabled, doc, "send second advancing");
    btn(doc, "派補資料來源").click();
    await waitFor(() => doc.body.textContent.includes("gap-2"), doc, "gap-2 confirmed advancing");
    assert.equal(calls.length, 2);
    assert.equal(calls[0].metric, "complaint_rate");
    assert.equal(calls[1].metric, "obligation_completion_rate");
    assert.notEqual(calls[0].idempotency_key, calls[1].idempotency_key);
    assert.ok(Date.parse(calls[1].as_of) > Date.parse(calls[0].as_of));
  }
});

for (const outcome of ["confirmed", "conflict"]) {
  test(`F6 DataGapDispatch ${outcome} economics gap unlocks on newer as_of with changed gap text`, async t => {
    const win = setupDom(t);
    const doc = win.document;
    let now = Date.parse("2026-12-31T16:00:00Z");
    let gap = "缺成本清冊";
    const fetcher = async url => {
      const p = new URL(String(url), "https://example.invalid");
      if (p.pathname.endsWith("/metrics") && !p.searchParams.get("as_of")) now += 60_000;
      const period = { ...basePeriod, as_of: new Date(now).toISOString() };
      if (p.pathname.endsWith("/service-economics")) {
        return Response.json({
          period, mode: "module_data", metric_version: "ux4-kpi-v2", currency: "TWD",
          close_state: null, policy_state: "TBD", state: "unavailable", gaps: [gap],
          consolidated: {}, chains: [], cost_totals: {}, total_cost: null, contribution: null, entries: [], allocations: [],
        });
      }
      return Response.json({ period, mode: "module_data", metric_version: "ux4-kpi-v2", can_view_economics: true, metrics: [] });
    };
    const calls = [];
    const port = win.createDataGapHttpPort(async (_u, init) => {
      calls.push(JSON.parse(init.body));
      return outcome === "confirmed"
        ? Response.json({ state: "confirmed", work_id: "gap-" + calls.length })
        : new Response("{}", { status: 409 });
    }, { expected_version: 5 });
    const btn = label => [...doc.querySelectorAll("button")].find(b => b.textContent === label);
    win.mount(fetcher, undefined, port);
    await waitFor(() => btn("查資料缺口"), doc, "open gap");
    btn("查資料缺口").click();
    await waitFor(() => doc.querySelector('[name="gap_owner_id"]'), doc, "owner input");
    setValue(win, doc.querySelector('[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
    setValue(win, doc.querySelector('[name="gap_summary"]'), "補成本清冊");
    await waitFor(() => btn("派補資料來源") && !btn("派補資料來源").disabled, doc, "send enabled");
    btn("派補資料來源").click();
    await waitFor(() => {
      const s = doc.querySelector(".analytics-gap-dispatch [role=status]");
      return s && !s.textContent.includes("送出中");
    }, doc, "first dispatch settled");

    gap = "有效服務戶名單缺漏";
    btn("套用").click();
    await waitFor(() => !doc.querySelector('[name="gap_summary"]'), doc, "panel closed");
    await waitFor(() => btn("查資料缺口"), doc, "reopen btn");
    btn("查資料缺口").click();
    await waitFor(() => doc.querySelector('[name="gap_summary"]'), doc, "reopened form");
    assert.equal(doc.querySelector('[name="gap_target"]').disabled, false);
    assert.equal(doc.querySelector('[name="gap_summary"]').readOnly, false);
    setValue(win, doc.querySelector('[name="gap_owner_id"]'), "11111111-1111-1111-1111-111111111111");
    setValue(win, doc.querySelector('[name="gap_summary"]'), "補有效服務戶名單");
    await waitFor(() => btn("派補資料來源") && !btn("派補資料來源").disabled, doc, "resend enabled");
    btn("派補資料來源").click();
    if (outcome === "confirmed") {
      await waitFor(() => doc.body.textContent.includes("gap-2"), doc, "gap-2 confirmed");
    } else {
      await waitFor(() => calls.length === 2, doc, "second dispatch sent");
    }
    assert.equal(calls.length, 2);
    assert.notEqual(calls[0].idempotency_key, calls[1].idempotency_key);
    assert.ok(Date.parse(calls[1].as_of) > Date.parse(calls[0].as_of));
    assert.equal(calls[1].gap_summary, "補有效服務戶名單");
  });
}
