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
const identities = ["finance-operator", "delivery-operator"].map((key, i) => ({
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
    if (path === "/health/ready") return Response.json({ modules: [{ module_id: "M10", status: "loaded" }] });
    if (path === "/internal/platform/dev-identities") return Response.json({ items: identities });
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

async function mount(t, respond = (_, data) => data) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=finance-operator#/crm/funnel", runScripts: "outside-only", pretendToBeVisual: true,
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

test("S21.4 two successive queries can be compared in one row at one cutoff", async t => {
  const view = await mount(t);
  for (const range of [dates.slice(2), dates.slice(0, 2)]) {
    await view.setDates(range);
    view.button("套用").click();
    await until(() => view.text().includes(range.join(" 至 ")));
  }
  assert.match(view.text(), /80%/);
  assert.doesNotMatch(view.text(), /60%/);
  await view.compare();
  await until(() => view.find(".analytics-comparison tbody tr"));
  const row = view.find(".analytics-comparison tbody tr");
  assert.match(row.cells[1].textContent, /80%.*8 \/ 10.*觀測 1.*m14-settlement-import-v1/);
  assert.match(row.cells[2].textContent, /60%.*3 \/ 5.*觀測 1.*m14-settlement-import-v1/);
  assert.equal(row.cells[3].textContent, "+20 個百分點");
  assert.deepEqual(view.reads.slice(-2).map(r => r.params), [
    { period_start: dates[0], period_end: dates[1], mode: "module_data" },
    { period_start: dates[2], period_end: dates[3], mode: "module_data", as_of: cutoff },
  ]);
});

test("S21.4 pending baseline retains all observations, denominator and gap without a delta", async t => {
  const view = await mount(t, ({ params }, data) => {
    if (params.period_start === dates[2]) Object.assign(data.metrics[0], {
      state: "partial", observations: 3, pending: 2, gaps: ["尚有兩批待核對"],
    });
    return data;
  });
  await view.compare();
  await until(() => view.find(".analytics-comparison tbody tr"));
  const row = view.find(".analytics-comparison tbody tr");
  assert.match(row.cells[2].textContent, /3 \/ 5.*觀測 3.*待結果 2.*尚有兩批待核對/);
  assert.match(row.cells[3].textContent, /不可比.*基準.*待結果/);
  assert.doesNotMatch(row.cells[3].textContent, /百分點/);
});

async function compared(t, change, ranges = dates) {
  const view = await mount(t, ({ params }, data) => {
    if (params.as_of) change(data, data.metrics[0]);
    return data;
  });
  await view.compare(ranges);
  await until(() => view.find(".analytics-comparison tbody tr"));
  return view.find(".analytics-comparison tbody tr");
}

for (const [name, mutate, reason] of [
  ["metric version", data => { data.metric_version = "ux4-kpi-v3"; }, /指標口徑版本/],
  ["source version", (_, m) => { m.source_version = "m14-settlement-import-v2"; }, /來源版本/],
  ["blank source version", (_, m) => { m.source_version = " "; }, /來源版本/],
  ["formula", (_, m) => { m.formula = "另一公式"; }, /公式/],
  ["denominator definition", (_, m) => { m.denominator_label = "部分交易"; }, /分母/],
  ["unit", (_, m) => { m.unit = "minutes"; }, /單位/],
  ["no denominator", (_, m) => { m.denominator = null; }, /分母/],
  ["zero observations", (_, m) => { m.observations = 0; }, /樣本/],
  ["no pending evidence", (_, m) => { m.pending = null; }, /樣本/],
  ["unproven number", (_, m) => { m.value = "0x5"; }, /數值/],
  ["inconsistent ratio", (_, m) => { m.value = "0.61"; }, /分子/],
  ["threshold", (_, m) => Object.assign(m, { state: "unavailable", gaps: ["成熟有效樣本未達規則門檻 6 筆。"] }), /門檻 6/],
  ["missing metric", data => { data.metrics = []; }, /缺少相同指標/],
  ["restricted with stale fields", (_, m) => Object.assign(m, { state: "restricted", gaps: ["不應顯示"] }), /權限不足/],
]) {
  test("no delta on " + name, async t => {
    const row = await compared(t, mutate);
    const result = row.cells[3].textContent;
    assert.match(result, /不可比/);
    assert.match(result, reason);
    assert.doesNotMatch(result, /百分點/);
    if (name.startsWith("restricted")) {
      assert.equal(row.cells[2].textContent, "權限不足");
      assert.equal(row.cells[2].querySelector("button"), null);
    }
  });
}

for (const [name, change, reason] of [
  ["mode", data => { data.mode = "mock_reconciliation"; }, /篩選/],
  ["wrong period", data => { data.period.start = dates[0]; }, /篩選/],
  ["timezone", data => { data.period.timezone = "UTC"; }, /篩選/],
  ["one microsecond", data => { data.period.as_of = "2026-12-20T03:30:00.123457Z"; }, /快照/],
  ["ambiguous metric", data => data.metrics.push(data.metrics[0]), /識別/],
]) {
  test("baseline rejects " + name + " before child reads", async t => {
    const view = await mount(t, ({ params }, data) => {
      if (params.as_of) {
        data.can_view_economics = true;
        change(data);
      }
      return data;
    });
    await view.compare();
    await until(() => view.find(".analytics [role=alert]"));
    assert.match(view.text(), /不可比.*基準期間/);
    assert.match(view.text(), reason);
    assert.doesNotMatch(view.text(), /60%|百分點/);
    assert.equal(view.reads.filter(r => r.path === "service-economics").length, 0);
  });
}

test("equivalent timezone and a valid zero preserve a real percentage point change", async t => {
  const row = await compared(t, (data, m) => {
    data.period.as_of = "2026-12-20T11:30:00.123456+08:00";
    Object.assign(m, { value: "0", numerator: "0" });
  }, [...dates.slice(2), ...dates.slice(0, 2)]);
  assert.match(row.cells[2].textContent, /0%.*0 \/ 10/);
  assert.equal(row.cells[3].textContent, "+60 個百分點");
});

test("only elapsed, like periods can be compared, including Taipei midnight", async t => {
  const view = await mount(t, (_, data) => {
    data.period.as_of = "2026-12-14T15:59:59.999999Z";
    return data;
  });
  await view.compare();
  await until(() => view.find(".analytics-comparison"));
  assert.match(view.text(), /不可比.*尚未結束/);
  assert.doesNotMatch(view.text(), /百分點/);
});

test("invalid half-open ranges send no requests, clearing baseline restores single query", async t => {
  const view = await mount(t);
  const before = view.reads.length;
  for (const end of ["", dates[2], "2028-01-10"]) {
    await view.compare([...dates.slice(0, 3), end]);
    await until(() => view.find(".analytics [role=alert]"));
    assert.match(view.text(), /基準期間.*366 天/);
    assert.equal(view.reads.length, before);
  }
  view.button("清除基準").click();
  await until(() => view.button("套用"));
  view.button("套用").click();
  await until(() => view.find(".analytics table"));
  assert.equal(view.reads.length, before + 1);
  assert.equal(view.find(".analytics-comparison"), null);
});

function assigned(data) {
  const m = data.metrics[0];
  const group = {
    key: "S03／standard@v1／2／2026-12／既有／續訂", state: "complete", gaps: [],
    numerator: m.numerator, denominator: m.denominator, value: m.value, pending: 0, observations: Number(m.denominator),
  };
  Object.assign(m, {
    id: "same_source_upgrade_rate", source_version: "m10-source-generation-v1", title: "同來源升級率",
    source: "M10 已成熟來源指派", formula: "有效升級轉換 ÷ 同來源成熟有效指派", denominator_label: "成熟有效指派",
    state: "segmented", observations: group.observations, value: null, numerator: null, denominator: null, groups: [group],
  });
  return group;
}

test("aligned M10 assignment keys preserve failures and drill using the chosen period, group and snapshot", async t => {
  const view = await mount(t, ({ path, params }, data) => {
    const group = assigned(data);
    if (path === "metrics") return data;
    return {
      mode: data.mode, period: data.period, metric_version: data.metric_version,
      source_version: data.metrics[0].source_version, metric: data.metrics[0].id,
      gaps: [], total: group.observations, next_offset: null,
      records: Array.from({ length: group.observations }, (_, i) => {
        const at = params.period_start + "T10:30:00Z";
        return { id: "assignment-" + i, at, group: group.key, state: "observed",
          numerator: i < Number(group.numerator) ? "1" : "0", denominator: "1",
          sources: [{ module: "M10", resource: "source_assignment", version: "v1", at, link: null,
            id: i === 4 ? "未接觸" : i === 3 ? "拒絕" : "合成指派" + i }] };
      }),
    };
  });
  await view.compare();
  await until(() => view.find(".analytics-comparison"));
  const row = view.find(".analytics-comparison tbody tr:nth-child(2)");
  assert.match(row.cells[0].textContent, /S03／standard@v1／2／2026-12／既有／續訂/);
  assert.equal(row.cells[3].textContent, "+20 個百分點");
  assert.match(row.cells[2].textContent, /3 \/ 5.*觀測 5/);
  row.cells[2].querySelector("button").click();
  await until(() => view.text().includes("共 5 筆授權紀錄"));
  assert.match(view.find(".analytics-drill").textContent, /0 \/ 1.*拒絕.*0 \/ 1.*未接觸/);
  const last = view.reads.at(-1);
  assert.equal(last.path, "metrics/same_source_upgrade_rate/records");
  assert.deepEqual(last.params, { period_start: dates[2], period_end: dates[3], as_of: cutoff, mode: "module_data",
    group: "S03／standard@v1／2／2026-12／既有／續訂", offset: "0" });
});

for (const variant of ["other rule", "opaque cohort", "missing failed assignments", "different assignment month"]) {
  test("keeps both sides without regrouping on " + variant, async t => {
    const view = await mount(t, ({ params }, data) => {
      const group = assigned(data);
      if (variant === "opaque cohort") group.key = "S03";
      if (params.as_of && variant === "other rule") group.key = group.key.replace("／2／", "／3／");
      if (params.as_of && variant === "different assignment month") group.key = group.key.replace("2026-12", "2026-11");
      if (params.as_of && variant === "missing failed assignments") group.observations++;
      return data;
    });
    await view.compare();
    await until(() => view.find(".analytics-comparison"));
    assert.match(view.text(), /8 \/ 10/);
    assert.match(view.text(), /3 \/ 5/);
    assert.match(view.text(), /不可比.*(分層|群組成熟度)/);
    assert.doesNotMatch(view.text(), /百分點/);
  });
}

test("exact Taipei end, reverse comparison and equal periods of different calendar months", async t => {
  const view = await mount(t, (_, data) => {
    data.period.as_of = "2026-12-14T16:00:00Z";
    return data;
  });
  await view.compare([...dates.slice(2), ...dates.slice(0, 2)]);
  await until(() => view.text().includes("-20 個百分點"));
  await view.compare(["2026-11-01", "2026-12-01", "2026-10-01", "2026-11-01"]);
  await until(() => view.text().includes("0 個百分點"));
  await view.compare(["2026-11-01", "2026-11-17", "2026-10-01", "2026-11-01"]);
  await until(() => view.text().includes("期間長度"));
  assert.doesNotMatch(view.text(), /百分點/);
});
