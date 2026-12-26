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
        const root = createRoot(document.querySelector("#root"));
        window.mount = (fetcher, improvementPort, dataGapPort) =>
          root.render(<AnalyticsWorkbench fetcher={fetcher} improvementPort={improvementPort} dataGapPort={dataGapPort} />);`;
    },
  }],
  build: { write: false, lib: { entry: "harness", formats: ["iife"], name: "Harness" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

function setupDom(t) {
  const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
    url: "https://synthetic.invalid/admin/#/crm/funnel",
    runScripts: "outside-only",
    pretendToBeVisual: true,
  });
  const { window } = dom;
  Object.defineProperties(window, { innerWidth: { value: 1440 }, innerHeight: { value: 900 } });
  t.after(() => window.close());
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
        customer_results: { state: "unavailable", value: null, gaps: ["尚未接通授權客戶實績"], sources: [] },
        forecast: { state: "complete", expected_contribution: "999", gaps: [], sources: [{ module: "M02_PRICING", resource: "forecast", id: "fc-1", at: "2026-12-10T00:00:00Z", version: "v1", link: null }] },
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

  // Applying server filters adds query params
  setValue(window, window.document.querySelector('input[name="source_filter"]'), "S01");
  setValue(window, window.document.querySelector('input[name="service_filter"]'), "standard_advisory");
  setValue(window, window.document.querySelector('input[name="rule_version_filter"]'), "S01@1.1");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "套用來源篩選").click();
  await waitFor(() => seenUrls.some(u => u.includes("source=S01") && u.includes("service=standard_advisory") && u.includes("rule_version=S01%401.1")), window.document, "filter query");
  const beforeClear = seenUrls.length;
  await waitFor(() => [...window.document.querySelectorAll("button")].some(b => b.textContent === "清除來源篩選" && !b.disabled), window.document, "clear enabled");
  [...window.document.querySelectorAll("button")].find(b => b.textContent === "清除來源篩選").click();
  await waitFor(() => seenUrls.slice(beforeClear).some(u => u.includes("/analytics/metrics?") && !u.includes("source=") && !u.includes("service=") && !u.includes("rule_version=")), window.document, "cleared query");
});

test("S21.4 data-gap dispatch supports unknown recovery with identical idempotency key", async t => {
  const window = setupDom(t);
  const calls = [];
  const dataGapPort = {
    expected_version: 1,
    async dispatch(req) {
      calls.push(req);
      if (calls.length === 1) return { state: "unknown" };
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
  await waitFor(() => window.document.body.textContent.includes("派工結果未知"), window.document, "unknown state");
  [...window.document.querySelectorAll(".analytics-gap-dispatch button")].find(b => b.textContent === "以原鍵查回").click();
  await waitFor(() => window.document.body.textContent.includes("gap-42"), window.document, "confirmed recovery");
  assert.equal(calls.length, 2);
  assert.equal(calls[0].idempotency_key, calls[1].idempotency_key);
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
  await waitFor(() => window.document.body.textContent.includes("送出改善提案"), window.document, "ready state");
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
