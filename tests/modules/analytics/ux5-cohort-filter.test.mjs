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

async function compare(view, range = dates) {
  await view.compare(range);
  await until(() => view.find(".analytics-comparison"));
  return () => Array.from(view.window.document.querySelectorAll(".analytics-comparison tbody tr"));
}

test("UI-30 uses the union, preserving separate month, segment and campaign keys and one-sided gaps", async t => {
  const keys = [key, key.replace("12／", "11／"), key.replace("既有", "新客"), key.replace("續訂", "春季")];
  const view = await mount(t, ({ params }, data) =>
    assignments(data, params.as_of ? [...keys, other] : keys), "sales-supervisor", "/finance/revenue");
  const rows = await compare(view, ["2026-11-01", "2026-12-15", "2026-11-01", "2026-12-15"]);
  await choose(view, "offer", "會員@v1");
  assert.deepEqual(rows().slice(1).map(r => r.cells[0].querySelector("small").textContent), keys);
  assert.ok(rows().slice(1).every(r => r.cells[3].textContent === "0 個百分點"));
  await choose(view, "offer", "會員@v2");
  await choose(view, "source", "S04");
  await choose(view, "rule", "12");
  assert.equal(rows().length, 2);
  assert.match(rows()[1].cells[3].textContent, /不可比.*分析期間缺少/);
  assert.match(rows()[0].textContent, /觀測 16.*觀測 20/);
});

for (const mismatch of ["none", "observations", "pending"]) {
  test("UI-21 checks even hidden assignments before delta, population mismatch " + mismatch, async t => {
    const view = await mount(t, ({ params, path }, data) => {
      assignments(data);
      const m = data.metrics[0];
      m.pending = 1;
      Object.assign(m.groups[1], { state: "partial", pending: 1, denominator: "3", value: "0.333333" });
      if (params.period_start === dates[2] && mismatch !== "none") m.groups[1][mismatch]++;
      if (path === "metrics") return data;
      const at = params.period_start + "T01:00:00Z";
      return {
        period: data.period, mode: data.mode, metric_version: data.metric_version,
        metric: m.id, source_version: m.source_version, total: 4, next_offset: null, gaps: [],
        records: ["成功", "拒絕", "未接觸", "留原價"].map((id, i) => ({
          id, at, group: key, numerator: i ? "0" : "1", denominator: "1", state: "observed",
          sources: [{ id, at, module: "M10", resource: "source_assignment", version: "v1", link: null }],
        })),
      };
    }, "sales-supervisor");
    const rows = await compare(view);
    assert.match(rows()[2].cells[3].textContent, /不可比.*待結果/);
    await choose(view, "rule", "2");
    assert.equal(rows().length, 2);
    assert.match(rows()[0].textContent, /觀測 8 · 待結果 1/);
    assert.match(rows()[1].textContent, /1 \/ 4.*觀測 4/);
    if (mismatch !== "none") {
      assert.match(rows()[1].cells[3].textContent, /不可比.*母體/);
      return;
    }
    assert.equal(rows()[1].cells[3].textContent, "0 個百分點");
    for (const i of [1, 2]) {
      rows()[1].cells[i].querySelector("button").click();
      await until(() => view.window.document.querySelectorAll(".analytics-drill tbody").length === i);
      assert.match(view.text(), /0 \/ 1.*拒絕.*0 \/ 1.*未接觸/);
      const last = view.reads.at(-1);
      assert.equal(last.path, "metrics/rule_conversion_rate/records");
      assert.deepEqual(last.params, { group: key, period_start: dates[2*i-2], period_end: dates[2*i-1],
        mode: "module_data", offset: "0", as_of: cutoff });
    }
    await choose(view, "rule", "12");
    assert.equal(view.find(".analytics-drill"), null);
    assert.match(rows()[1].textContent, /1 \/ 3.*觀測 4 · 待結果 1/);
  });
}

test("unknown keys, restricted groups and unverified versions never create options", async t => {
  const view = await mount(t, (_, data) => {
    assignments(data, [key, other, "S05", "S05／a@v1／1／2026-12／群／活動／尾",
      "S05／a@v1／1／2026-12／ ／活動", "S05／a／1／2026-12／群／活動",
      "S05／a@v1／01／2026-12／群／活動", "S05／a@v1／1／2026-11／群／活動"]);
    data.metrics[0].groups[1].state = "restricted";
    data.metrics.push({ ...data.metrics[0], id: "same_source_upgrade_rate", source_version: "unknown",
      groups: [{ ...data.metrics[0].groups[0], key: other }] });
    return data;
  }, "sales-supervisor");
  await query(view);
  assert.match(view.text(), /不可判讀/);
  assert.deepEqual(choices(view, "source"), ["", "S03"]);
  assert.deepEqual(choices(view, "rule"), ["", "2"]);
  await choose(view, "source", "S03");
  assert.doesNotMatch(view.find(".analytics tbody").textContent, /S04|S05/);
});

for (const denied of ["restricted", "summary only"]) {
  test("no sensitive group in " + denied, async t => {
    const view = await mount(t, (_, data) => {
      assignments(data);
      if (denied === "restricted") data.metrics[0].state = "restricted";
      else data.metrics[0].can_drill = false;
      return data;
    });
    await query(view);
    assert.equal(view.find('.analytics select[name="source"]'), null);
    assert.doesNotMatch(view.text(), /S03|S04|會員@/);
  });
}

test("identity change discards selections and ignores the previous actor's delayed baseline", async t => {
  const late = Promise.withResolvers();
  let request;
  const view = await mount(t, (r, data) => {
    if (r.params.as_of) {
      request = r;
      return late.promise;
    }
    if (r.actor === "delivery-operator") {
      assignments(data);
      data.metrics[0].state = "restricted";
      data.metrics[0].title = "新身分彙總";
      return data;
    }
    return assignments(data, [key]);
  }, "sales-supervisor");
  await view.compare();
  await until(() => request);
  await choose(view, "rule", "2");
  const actor = view.find(".identity select");
  actor.value = "delivery-operator";
  actor.dispatchEvent(new view.window.Event("change", { bubbles: true }));
  await until(() => view.text().includes("新身分彙總"));
  assert.ok(request.signal.aborted);
  late.resolve(assignments(overview(request.params), [other]));
  await delay(30);
  assert.doesNotMatch(view.text(), /S03|S04|會員@/);
  assert.equal(view.find('.analytics select[name="rule"]'), null);
});

test("an identical key in an unknown baseline version cannot inherit the selected source", async t => {
  const view = await mount(t, ({ params }, data) => {
    assignments(data, [key]);
    if (params.as_of) data.metrics[0].source_version = "m10-legacy-opportunities";
    return data;
  }, "sales-supervisor");
  const rows = await compare(view);
  await choose(view, "rule", "2");
  assert.match(rows()[1].cells[1].textContent, /1 \/ 4/);
  assert.match(rows()[1].cells[2].textContent, /不可判讀/);
  assert.equal(rows()[1].cells[2].querySelector("button"), null);
  assert.match(rows()[1].cells[3].textContent, /不可比.*來源版本/);
});
