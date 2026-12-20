// The shipped App, authenticated /crm/funnel and real form, with synthetic GET responses only.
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
  const baseline = params.period_start === dates[2];
  return {
    period: { start: params.period_start, end: params.period_end, timezone: "Asia/Taipei", as_of: cutoff },
    mode: params.mode, metric_version: "ux4-kpi-v2", can_view_economics: false,
    metrics: [{
      id: "automatic_reconciliation_rate", title: "對帳自動匹配率", unit: "ratio", source: "M14 結算匯入匹配結果",
      formula: "自動匹配交易 ÷ 需對帳交易", denominator_label: "已處理的待對帳交易",
      source_version: "m14-settlement-import-v1", can_drill: true, groups: [], gaps: [],
      state: "complete", observations: 1, pending: 0,
      ...(baseline ? { numerator: "3", denominator: "5", value: "0.6" } : { numerator: "8", denominator: "10", value: "0.8" }),
    }],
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
    if (path === "/api/v1/finance/revenue-runs") return Response.json({ items: [], next_cursor: null });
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
  const metric = data.metrics[0];
  Object.assign(metric, {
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
async function query(view, range = dates.slice(0, 2)) {
  await view.setDates(range);
  view.button("套用").click();
  await until(() => view.find(".analytics table"));
}
for (const [screen, route] of [["UI-21", "/crm/funnel"], ["UI-30", "/finance/revenue"]]) {
  test(screen + " selects source, versioned offer and rule without changing the population", async t => {
    const view = await mount(t, (_, data) => assignments(data), "sales-supervisor", route);
    await query(view);
    const table = () => view.find(".analytics tbody").textContent;
    assert.ok(table().includes(key) && table().includes(other));
    const count = view.reads.length;
    assert.deepEqual(choices(view, "source"), ["", "S03", "S04"]);
    assert.deepEqual(choices(view, "offer"), ["", "會員@v1", "會員@v2"]);
    assert.deepEqual(choices(view, "rule"), ["", "12", "2"]);
    await choose(view, "source", "S03");
    assert.ok(table().includes(key) && !table().includes(other));
    assert.match(table(), /觀測 8.*25%.*觀測 4/);
    await choose(view, "offer", "會員@v2");
    assert.match(view.text(), /無符合.*群組/);
    assert.ok(!table().includes(key) && !table().includes(other));
    await choose(view, "source", "");
    assert.ok(table().includes(other));
    await choose(view, "rule", "2");
    assert.ok(!table().includes(other));
    view.button("清除群組篩選").click();
    await until(() => table().includes(key) && table().includes(other));
    assert.equal(view.reads.length, count);
  });
}
