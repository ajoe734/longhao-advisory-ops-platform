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

// Pin only the implicit "today" used by initialFilters so fixture periods match regardless of month.
// Explicit dates still go through the real Taipei timezone formatter.
const defaultToday = Date.parse("2026-12-20T04:00:00Z");
function setCalendar(realm) {
  const proto = realm.Intl.DateTimeFormat.prototype;
  const original = proto.formatToParts;
  proto.formatToParts = function (date = defaultToday) { return original.call(this, date); };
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
  setCalendar(window);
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
  }, "sales-supervisor");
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
  assert.equal(last.actor, "sales-supervisor");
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
    }, "sales-supervisor");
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

for (const status of [403, 503]) {
  test("baseline " + status + " clears previous result and retries both at a fresh cutoff", async t => {
    let attempt = 0;
    const view = await mount(t, ({ params }, data) => {
      if (params.period_start === dates[0] && !params.as_of) attempt++;
      if (params.as_of && attempt === 2) return Response.json({ detail: status === 403 ? "禁止揭露" : "暫時故障" }, { status });
      if (attempt === 3) data.period.as_of = "2026-12-21T00:00:00Z";
      return data;
    });
    await view.compare();
    await until(() => view.text().includes("+20 個百分點"));
    view.button("比較同口徑群組").click();
    await until(() => view.button("重試"));
    assert.match(view.text(), status === 403 ? /不可比.*基準.*無權/ : /不可比.*基準.*暫時故障/);
    assert.doesNotMatch(view.text(), /禁止揭露|60%|百分點/);
    view.button("重試").click();
    await until(() => view.text().includes("+20 個百分點"));
    assert.equal(attempt, 3);
    assert.equal(view.reads.at(-1).params.as_of, "2026-12-21T00:00:00Z");
    assert.equal(view.find(".analytics [role=alert]"), null);
  });
}

for (const late of ["success", "failure"]) {
  test("period edit aborts baseline and ignores late " + late + " even when the URL repeats", async t => {
    const pending = Promise.withResolvers();
    let blocked;
    const view = await mount(t, (request, data) => {
      if (!blocked && request.params.as_of) {
        blocked = request;
        return pending.promise;
      }
      return data;
    });
    await view.compare();
    await until(() => blocked);
    await view.setDates([...dates.slice(0, 2), "2026-11-24", "2026-12-01"]);
    assert.ok(blocked.signal.aborted);
    assert.equal(view.find(".analytics table"), null);
    await view.compare();
    await until(() => view.text().includes("+20 個百分點"));
    const stale = overview(blocked.params);
    stale.metrics[0].title = "過時摘要";
    pending.resolve(late === "success" ? stale : Response.json({ detail: "過時失敗" }, { status: 503 }));
    await delay(20);
    assert.match(view.text(), /\+20 個百分點/);
    assert.doesNotMatch(view.text(), /過時|重試/);
  });
}

test("identity change cancels baseline, forgets filters and cannot preload another role's evidence", async t => {
  const deferred = Promise.withResolvers();
  let blocked;
  const view = await mount(t, (request, data) => {
    if (request.actor === "delivery-operator") {
      Object.assign(data.metrics[0], { title: "有效交付率", id: "valid_delivery_rate", source: "M09", can_drill: false });
    } else if (request.params.as_of) {
      blocked = request;
      return deferred.promise;
    }
    return data;
  });
  await view.compare();
  await until(() => blocked);
  const select = view.find(".identity select");
  select.value = "delivery-operator";
  select.dispatchEvent(new view.window.Event("change", { bubbles: true }));
  await until(() => view.text().includes("有效交付率"));
  assert.ok(blocked.signal.aborted);
  const stale = overview(blocked.params);
  stale.can_view_economics = true;
  deferred.resolve(stale);
  await delay(20);
  assert.doesNotMatch(view.text(), /對帳自動匹配率|百分點|查看.*來源/);
  assert.equal(view.reads.at(-1).actor, "delivery-operator");
  assert.equal(view.reads.filter(r => r.path === "service-economics").length, 0);
  assert.ok(view.button("套用"));
});

test("changing mode invalidates both periods and an in-flight records page", async t => {
  let blocked;
  const request = Promise.withResolvers();
  const view = await mount(t, (r, data) => {
    if (r.path.endsWith("/records")) { blocked = r; return request.promise; }
    return data;
  });
  await view.compare();
  await until(() => view.button("查看基準期來源"));
  view.button("查看基準期來源").click();
  await until(() => blocked);
  const mode = view.find(".analytics select");
  mode.value = "mock_reconciliation";
  mode.dispatchEvent(new view.window.Event("change", { bubbles: true }));
  await until(() => blocked.signal.aborted);
  assert.equal(view.find(".analytics table"), null);
  await view.compare();
  await until(() => view.text().includes("固定測試資料") && view.find(".analytics-comparison"));
  for (const r of view.reads.slice(-2)) assert.equal(r.params.mode, "mock_reconciliation");
  request.resolve(Response.json({ detail: "過時明細" }, { status: 503 }));
  await delay(20);
  assert.doesNotMatch(view.text(), /過時明細|指標來源紀錄/);
});

// The financial boundary supplies all five traceable categories. A cost or a
// refund beyond the JS safe-integer range must retain its cents on screen.
function financialResponse({ path }, data) {
  const categories = ["shared_research", "ai", "data", "labor", "fulfilment"];
  const chains = ["online_model", "standard_advisory", "guided_member"];
  const flows = { recognized: "0", refunded: "9007199254740993.01", collected: null, prepaid: null,
    commission_paid: null, psp_fee: null, settled: null, receivable: null };
  const source = id => ({ id, module: "M14", resource: "合成單據", at: data.period.start + "T10:30:00Z", link: null, version: "v1" });
  const costs = Object.fromEntries(categories.map(category => [category, category === "labor" ? "0.01" : "0"]));
  if (path === "metrics") {
    data.can_view_economics = true;
    data.metrics = [{
      id: "service_cost_per_customer", title: "每戶服務成本", unit: "TWD", source: "服務成本清冊",
      formula: "成本 ÷ 有效戶", denominator_label: "有效戶", source_version: "statement-v1", state: "segmented",
      can_drill: true, numerator: null, denominator: null, value: null, observations: 3, pending: 0, gaps: [],
      groups: chains.map(key => ({ key, numerator: "0.01", denominator: "1", value: "0.01", state: "complete", observations: 1, pending: 0, gaps: [] })),
    }];
    return data;
  }
  return {
    period: data.period, metric_version: data.metric_version, mode: data.mode, state: "complete", policy_state: "TBD",
    currency: "TWD", close_state: "synthetic_cost_statement", gaps: [],
    chains: chains.map(id => ({ id, flows: { ...flows, refunded: id === chains[0] ? flows.refunded : "0" }, costs, total_cost: "0.01", contribution: "-0.01" })),
    consolidated: flows, cost_totals: { ...costs, labor: "0.03" }, total_cost: "0.03", contribution: "-0.03",
    entries: [...chains.map(chain => ({ kind: "recognized", chain, currency: "TWD", source: source(chain), amount: "0" })),
      { kind: "refunded", currency: "TWD", chain: chains[0], source: source("退款"), amount: flows.refunded }],
    allocations: categories.map(category => ({ currency: "TWD", category, source_cost: category === "labor" ? "0.03" : "0",
      shares: chains.map(chain => ({ chain, amount: costs[category], weight: 1 })), source: source(category) })),
  };
}

for (const issue of ["TBD", "missing", "bad share", "denied", "late", "version", "conflict"]) {
  test("per-period financial checks keep refunds and withhold cost deltas on " + issue, async t => {
    const view = await mount(t, (request, data) => {
      const response = financialResponse(request, data);
      if (request.path === "service-economics" && request.params.period_start === dates[2] && request.params.period_end === dates[3]) {
        if (issue === "missing") response.allocations.pop();
        if (issue === "bad share") response.allocations[3].shares[0].amount = "0.02";
        if (issue === "denied") return Response.json({ detail: "不顯示" }, { status: 403 });
        if (issue === "late") response.allocations[3].source.at = "2026-12-20T03:30:00.123457Z";
        if (issue === "version") response.metric_version = "other";
        if (issue === "conflict") response.chains[0].total_cost = "0.02";
      }
      return response;
    });
    await until(() => view.find(".analytics-economics table"));
    const start = view.reads.length;
    await view.compare();
    const row = () => view.find(".analytics-comparison tbody tr:nth-child(2)");
    await until(() => row() && !row().textContent.includes("待核對") || view.button("重新核對成本"));
    const economics = view.reads.slice(start).filter(r => r.path === "service-economics");
    assert.deepEqual(economics.map(r => [r.params.period_start, r.params.period_end]).sort(), [dates.slice(2), dates.slice(0, 2)]);
    assert.ok(economics.every(r => r.params.as_of === cutoff));
    assert.match(view.text(), /已退款9,007,199,254,740,993\.01/);
    assert.match(row().cells[1].textContent, /0\.01 元/);
    assert.match(row().cells[3].textContent, /不可比/);
    assert.doesNotMatch(view.text(), /不顯示/);
    if (issue === "TBD") {
      assert.match(row().cells[2].textContent, /0\.01 元/);
      assert.match(row().cells[3].textContent, /政策版本待核定/);
    } else {
      assert.doesNotMatch(row().cells[2].textContent, /0\.01/);
      assert.match(row().cells[2].textContent, /成本缺類|分攤來源|權限不足|成本核對失敗|成本來源不一致/);
    }
  });
}

test("reordered metrics pair by ID and preserve the exact minute difference", async t => {
  const view = await mount(t, ({ params }, data) => {
    const minutes = params.as_of ? "12.000001" : "11.999999";
    data.metrics.push({
      ...data.metrics[0], id: "refund_completion_time", title: "退款完成時間", source: "M14 退款請求／外部確認",
      formula: "退款請求至確認的總分鐘 ÷ 有成功回執退款", denominator_label: "有成功回執的退款",
      unit: "minutes", value: minutes, numerator: minutes, denominator: "1", source_version: "m14-refund-confirmation-v2",
    });
    if (params.as_of) data.metrics.reverse();
    return data;
  });
  await view.compare();
  await until(() => view.find(".analytics-comparison"));
  assert.match(view.text(), /\+20 個百分點.*退款完成時間.*-0\.000002 分鐘/);
});

// The existing hosted UX5 job builds dist and retains work-*.png and effects-*.json.
// Keep synthetic transport screenshots separate from the S21.4 live-route receipt.
if (process.env.GITHUB_ACTIONS === "true" && process.env.UX5_SHA && process.env.RUNNER_TEMP) {
  test("hosted S21.4 1440×900 comparison and version gap on the candidate checkout", async t => {
    const { mkdir, readFile, writeFile } = await import("node:fs/promises");
    const { join } = await import("node:path");
    const { execFileSync } = await import("node:child_process");
    const sha = execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim();
    assert.equal(sha, process.env.UX5_SHA);
    const out = join(process.env.RUNNER_TEMP, "ux5", "pair", "analytics-comparison");
    await mkdir(out, { recursive: true });
    let changed = false;
    const api = transport(({ params }, data) => {
      if (changed && params.as_of) data.metrics[0].source_version = "m14-settlement-import-v2";
      return data;
    });
    const browser = await require("playwright").chromium.launch({ channel: "chrome", headless: true });
    t.after(() => browser.close());
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, locale: "zh-TW", timezoneId: "Asia/Taipei" });
    await page.route("**/*", async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== "https://example.invalid") return route.abort();
      const path = url.pathname;
      if (path === "/admin/" || /^\/admin\/assets\/[\w.-]+\.(js|css)$/.test(path)) {
        const file = path === "/admin/" ? "index.html" : path.slice("/admin/".length);
        const contentType = file.endsWith(".js") ? "text/javascript" : file.endsWith(".css") ? "text/css" : "text/html";
        return route.fulfill({ body: await readFile(new URL("dist/" + file, admin)), contentType: contentType + "; charset=utf-8" });
      }
      if (!/^\/(api|internal|health)\//.test(path)) return route.abort();
      const res = await api.fetch(request.url(), { method: request.method(), headers: await request.allHeaders() });
      return route.fulfill({ status: res.status, body: await res.text(), contentType: "application/json" });
    });
    await page.goto("https://example.invalid/admin/?as=finance-operator#/crm/funnel");
    await page.locator(".analytics table").waitFor();
    const fields = page.locator(".analytics input[type=date]");
    for (const [i, value] of dates.entries()) await fields.nth(i).fill(value);
    const compare = page.getByRole("button", { name: "比較同口徑群組", exact: true });
    const table = page.locator(".analytics-comparison");
    for (const [state, value] of [["comparable", "+20 個百分點"], ["version", "不可比 · 來源版本不同"]]) {
      changed = state === "version";
      await compare.press("Enter");
      await table.getByText(value, { exact: true }).waitFor();
      assert.equal(await page.locator("html").getAttribute("lang"), "zh-Hant");
      await page.evaluate(async () => { await document.fonts.ready; window.scrollTo(0, 0); });
      assert.ok(await table.evaluate(el => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().bottom <= innerHeight));
      await page.screenshot({ path: join(out, "work-period-" + state + "-1440.png"), mask: [page.locator(".identity")] });
    }
    assert.ok(api.reads.every(r => r.method === "GET"));
    const metrics = api.reads.filter(r => r.path === "metrics");
    assert.equal(metrics.length, 5);
    assert.ok(metrics.every(r => r.actor === "finance-operator"));
    await writeFile(join(out, "effects-period.json"), JSON.stringify({
      sha, synthetic: true, queries: metrics.map(r => r.params), writes: 0,
    }, null, 2));
  });
}

test("a placeholder shared by both responses is not a verified source version", async t => {
  const view = await mount(t, (_, data) => {
    data.metrics[0].source_version = "TBD";
    return data;
  });
  await view.compare();
  await until(() => view.find(".analytics-comparison"));
  assert.match(view.text(), /不可比.*來源版本/);
  assert.doesNotMatch(view.text(), /百分點/);
});

test("a complete-looking group cannot hide missing observations from the parent list", async t => {
  const view = await mount(t, ({ params }, data) => {
    assigned(data);
    if (params.as_of) data.metrics[0].observations++;
    return data;
  }, "sales-supervisor");
  await view.compare();
  await until(() => view.find(".analytics-comparison"));
  assert.match(view.text(), /不可比.*母體/);
  assert.doesNotMatch(view.text(), /百分點/);
});

test("late financial denial cannot overwrite the next comparison or its cost evidence", async t => {
  const pending = Promise.withResolvers();
  let blocked;
  const view = await mount(t, (request, data) => {
    if (!blocked && request.path === "service-economics" && request.params.period_end === dates[3]) {
      blocked = request;
      return pending.promise;
    }
    return financialResponse(request, data);
  });
  await view.compare();
  await until(() => blocked);
  view.button("比較同口徑群組").click();
  const table = ".analytics-periods .analytics-economics table";
  await until(() => view.window.document.querySelectorAll(table).length === 2);
  assert.ok(blocked.signal.aborted);
  pending.resolve(new Response(null, { status: 403 }));
  await delay(20);
  assert.equal(view.window.document.querySelectorAll(table).length, 2);
  assert.doesNotMatch(view.text(), /無權|權限不足|重試/);
});

// Compose the other real caller with AnalyticsService responses. The only
// adapter inputs are synthetic settlement batches. No socket or database.
test("UI-30 uses the same comparison with M14 settlement imports, economics and source records", async t => {
  const { execFileSync } = await import("node:child_process");
  const fixture = JSON.parse(execFileSync("python3", ["-c", `
import json, sys
from datetime import date, datetime
from types import SimpleNamespace
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.analytics.module_facts import ModuleFacts
from modules.analytics.service import AnalyticsService
from qa.test_ux_v4_analytics import response_contract

dates = json.loads(sys.argv[1])
principal = PERSONAS_BY_KEY["finance-operator"].principal()
metric = "automatic_reconciliation_rate"
class Settlements(ModuleFacts):
    def metric(self, tenant, identifier, period, actor):
        if identifier != metric:
            return super().metric(tenant, identifier, period, actor)
        imports = {}
        for start, matched in [(dates[0], 8), (dates[2], 3)]:
            imports[tenant, start] = SimpleNamespace(
                tenant_id=tenant, id=start, settlement_date=date.fromisoformat(start),
                created_at=datetime.fromisoformat(start + "T04:00:00Z"), status="exceptions",
                matched_count=matched, exception_count=2, declared_count=matched + 2)
        return self._reconciliation(SimpleNamespace(settlement_imports=imports), tenant, period)

facts = Settlements(lambda: None)
service = AnalyticsService(facts, facts, clock=lambda: datetime.fromisoformat(sys.argv[2]))
contract = response_contract()
responses = {}
for start, end in [dates[:2], dates[2:]]:
    args = start, end, "module_data", sys.argv[2]
    entries = responses[start] = {}
    for path, schema, body in [
        ("metrics", "Overview", service.view(principal, *args)),
        ("service-economics", "Economics", service.economics(principal, *args)),
        ("metrics/" + metric + "/records", "RecordResult", service.records(principal, metric, *args, None, 0, 20)),
    ]:
        contract.evolve(schema={"$ref": "#/components/schemas/Analytics" + schema}).validate(body)
        entries[path] = body
print(json.dumps(responses))
`, JSON.stringify(dates), cutoff], {
    cwd: new URL("../../../", import.meta.url), encoding: "utf8",
    env: { ...process.env, PYTHONPATH: ".:apps/api/src", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
  }));
  const view = await mount(t, ({ params, path }, initial) =>
    [dates[1], dates[3]].includes(params.period_end) ? fixture[params.period_start][path] : initial,
  "finance-operator", "/finance/revenue");
  await view.compare();
  await until(() => view.window.document.querySelectorAll(".analytics-economics table").length === 2);
  const rows = [...view.window.document.querySelectorAll(".analytics-comparison tbody tr")];
  assert.equal(rows.length, 13);
  const reconciliation = rows.find(row => row.cells[0].textContent.includes("對帳自動匹配率"));
  assert.equal(reconciliation.cells[3].textContent, "+20 個百分點");
  for (const [cell, label] of [[1, "8 / 10"], [2, "3 / 5"]]) {
    reconciliation.cells[cell].querySelector("button").click();
    await until(() => view.window.document.querySelectorAll(".analytics-drill table").length === cell);
    const drill = view.window.document.querySelectorAll(".analytics-drill")[cell - 1];
    assert.ok(drill.textContent.includes(label));
    assert.equal(drill.querySelector("a").getAttribute("href"), "#/finance/reconciliation");
  }
  assert.deepEqual(view.reads.filter(r => r.path.endsWith("/records")).map(r => r.params.period_start), [dates[0], dates[2]]);
});
