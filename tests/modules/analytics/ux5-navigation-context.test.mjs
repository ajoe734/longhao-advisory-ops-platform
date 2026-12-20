// The shipped App, authenticated UI-21 and UI-30 forms, with synthetic GET responses only.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

const dates = ["2026-12-08", "2026-12-15", "2026-12-01", "2026-12-08"];
const cutoff = "2026-12-20T03:30:00.123456Z";
const identities = ["finance-operator", "delivery-operator", "sales-supervisor"].map((key, i) => ({
  key, label: key, group: "合成測試", roles: [key.replace("-", "_")], actor_type: "human",
  actor_id: "00000000-0000-4000-8000-00000000000" + i, authorization: "Bearer synthetic-" + key,
}));

function overview(params) {
  return {
    period: { start: params.period_start, end: params.period_end, timezone: "Asia/Taipei", as_of: cutoff },
    mode: params.mode, metric_version: "ux4-kpi-v2", can_view_economics: false,
    metrics: [],
  };
}

function transport(respond) {
  const reads = [];
  async function fetch(url, init = {}) {
    const { pathname, searchParams } = new URL(url, "https://example.invalid");
    const path = pathname.replace("/api/v1/analytics/", "");
    const actor = identities.find(i => i.authorization === new Headers(init.headers).get("Authorization"))?.key;
    const request = { path, actor, params: Object.fromEntries(searchParams), signal: init.signal, method: init.method ?? "GET" };
    reads.push(request);
    if (path === "/health/ready") return Response.json({ modules: ["M10", "M14"].map(module_id => ({ module_id, status: "loaded" })) });
    if (path === "/internal/platform/dev-identities") return Response.json({ items: identities });
    if (path.startsWith("/api/v1/finance/")) return Response.json({ items: [], next_cursor: null });
    // SalesFunnel also mounts two independent CRM panels.
    if (path.startsWith("/api/v1/crm/")) return Response.json({ detail: "無可用來源" }, { status: 403 });
    const data = await respond(request, overview(request.params));
    return data instanceof Response ? data : Response.json(data);
  }
  return { fetch, reads };
}

async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, respond = (_, data) => data, actor = "finance-operator", route = "/crm/funnel") {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=" + actor + "#" + route, runScripts: "outside-only", pretendToBeVisual: true,
  });
  const api = transport(respond);
  window.fetch = api.fetch;
  t.after(() => {
    window.close();
    assert.ok(api.reads.every(r => r.method === "GET"));
    assert.ok(api.reads.filter(r => !r.path.startsWith("/")).every(r => r.actor));
  });
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const text = () => find(".analytics")?.textContent ?? "";
  const button = name => [...window.document.querySelectorAll(".analytics button")].find(b => b.textContent === name);
  const setDates = async values => {
    const inputs = [...window.document.querySelectorAll(".analytics input[type=date]")];
    assert.ok(inputs.length >= values.length, "正式入口須提供分析與基準兩組日期");
    for (const [i, value] of values.entries()) {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(inputs[i], value);
      inputs[i].dispatchEvent(new window.Event("input", { bubbles: true }));
      await delay(0);
    }
  };
  const compare = async (values = dates) => {
    await setDates(values);
    button("比較同口徑群組").click();
  };
  await until(() => find(".analytics table"));
  return { find, text, button, setDates, compare, window, reads: api.reads };
}

const key = "S03／會員@v1／2／2026-12／既有／續訂";
const other = "S04／會員@v2／12／2026-12／新客／秋季";
function assignments(data, keys = [key, other]) {
  data.metrics.push({
    unit: "ratio", can_drill: true, pending: 0, gaps: [],
    id: "rule_conversion_rate", title: "規則整體成功率", source: "M10 版本化有效候選",
    source_version: "m10-source-generation-v1", formula: "成熟批次成功轉換 ÷ 該版成熟有效候選",
    denominator_label: "成熟有效候選", state: "segmented", observations: keys.length * 4,
    numerator: null, denominator: null, value: null,
    groups: keys.map(key => ({ key, observations: 4, pending: 0, state: "complete", gaps: [],
      numerator: "1", denominator: "4", value: "0.25" })),
  });
  return data;
}

function choices(view, field) {
  const select = view.find('.analytics select[name="' + field + '"]');
  assert.ok(select, "正式入口缺少篩選 " + field);
  return Array.from(select.options, option => option.value);
}
async function choose(view, field, value) {
  assert.ok(choices(view, field).includes(value));
  const select = view.find('.analytics select[name="' + field + '"]');
  select.value = value;
  select.dispatchEvent(new view.window.Event("change", { bubbles: true }));
  await delay(0);
}

const fresh = "2026-12-20T04:00:00.123456Z";
const link = ".analytics-drill a";
function respond({ path, params }, data, asOf = cutoff) {
  data.period.as_of = asOf;
  assignments(data);
  const metric = {
    id: "automatic_reconciliation_rate", title: "對帳自動匹配率", unit: "ratio", source: "M14",
    formula: "自動匹配交易 ÷ 需對帳交易", denominator_label: "已處理的待對帳交易",
    source_version: "m14-settlement-import-v1", can_drill: true, groups: [], gaps: [],
    state: "complete", observations: 10, pending: 0, numerator: "8", denominator: "10", value: "0.8",
  };
  data.metrics.push(metric);
  if (path === "metrics") return data;
  const at = params.period_start + "T01:00:00Z";
  const m = params.group ? data.metrics[0] : metric;
  return {
    period: data.period, mode: data.mode, metric_version: data.metric_version,
    metric: m.id, source_version: m.source_version, total: 1, next_offset: null, gaps: [],
    records: [{ id: "record", at, group: params.group ?? null, state: "observed", numerator: "1", denominator: "1",
      sources: [params.group ? { id: "assignment", at, module: "M10", resource: "source_assignment", version: "v1", link: null }
        : { id: "batch", at, module: "M14", resource: "settlement_import", version: "v1", link: "/finance/reconciliation" }] }],
  };
}

async function leave(v) {
  await v.compare();
  await until(() => v.find(".analytics-comparison tbody tr"));
  for (const [field, value] of Object.entries({ source: "S03", offer: "會員@v1", rule: "2" })) await choose(v, field, value);
  const rows = [...v.window.document.querySelectorAll(".analytics-comparison tbody tr")];
  rows.find(r => r.textContent.includes(key)).cells[1].querySelector("button").click();
  await until(() => v.text().includes("assignment"));
  rows.find(r => r.textContent.includes("對帳")).cells[2].querySelector("button").click();
  await until(() => v.find(link));
  const anchor = v.find(link);
  anchor.focus();
  if (anchor.dispatchEvent(new v.window.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }))) anchor.click();
  await until(() => !v.find(".analytics") && v.window.location.hash === "#/finance/reconciliation");
  return v.reads.length;
}

const range = v => [...v.window.document.querySelectorAll(".analytics input[type=date]")].map(input => input.value);
for (const route of ["/crm/funnel", "/finance/revenue"]) {
  test(route + " restores both periods and drills after following settlement evidence", async t => {
    let asOf = cutoff;
    const v = await mount(t, (r, data) => respond(r, data, asOf), "finance-operator", route);
    const start = await leave(v);
    asOf = fresh;
    v.window.history.back();
    await until(() => v.find(".analytics table"));
    assert.deepEqual(range(v), dates);
    await until(() => v.find(link) && v.text().includes("assignment"));
    assert.equal(v.window.document.activeElement, v.find(link));
    assert.deepEqual([...v.window.document.querySelectorAll(".analytics select[name]")].map(s => s.value), ["S03", "會員@v1", "2"]);
    assert.ok(!v.text().includes(other));
    assert.match(v.text(), /觀測 8.*1 \/ 4.*0 個百分點.*8 \/ 10/);
    const reads = v.reads.slice(start).filter(r => r.path.startsWith("metrics"));
    assert.equal(reads.length, 4);
    assert.equal(reads[0].params.as_of, undefined);
    assert.ok(reads.slice(1).every(r => r.params.as_of === fresh && r.actor === "finance-operator"));
    assert.equal(reads.find(r => r.params.group === key).params.period_start, dates[0]);
    assert.equal(reads.find(r => r.path.includes("automatic")).params.period_start, dates[2]);
  });
}
