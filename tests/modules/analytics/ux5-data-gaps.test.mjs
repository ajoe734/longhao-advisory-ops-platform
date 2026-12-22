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

const panel = '.analytics section[aria-label="資料缺口"]';
for (const route of ["/crm/funnel", "/finance/revenue"]) {
  test(route + " opens and closes the authorized gap view without extra reads", async t => {
    const v = await mount(t, undefined, "finance-operator", route);
    const trigger = v.button("查資料缺口");
    assert.ok(trigger, "缺少查資料缺口入口");
    const count = v.reads.length;
    trigger.focus();
    trigger.click();
    await until(() => v.find(panel));
    assert.equal(trigger.getAttribute("aria-expanded"), "true");
    assert.equal(v.find(panel).id, trigger.getAttribute("aria-controls"));
    v.button("關閉資料缺口").click();
    await until(() => !v.find(panel));
    assert.equal(v.window.document.activeElement, trigger);
    assert.equal(v.reads.length, count);
  });
}

async function open(v) {
  v.button("查資料缺口").click();
  await until(() => v.find(panel));
  return v.find(panel);
}

test("keyboard activation and Escape restore focus, keeping both periods and comparison intact", async t => {
  const v = await mount(t, ({ params }, data) => {
    if (params.as_of) Object.assign(data.metrics[0], {
      state: "unavailable", observations: 0, numerator: null, denominator: null, value: null,
      gaps: ["成熟有效樣本未達規則門檻 6 筆。", "該期間沒有可用分母。"], source_version: "m14-v2",
    });
    else Object.assign(data.metrics[0], { state: "partial", pending: 1, gaps: ["延遲甲", "延遲乙", "延遲甲"] });
    return data;
  });
  await v.compare();
  await until(() => v.find(".analytics-comparison tbody tr"));
  const table = v.find(".analytics-comparison");
  const original = table.textContent;
  assert.match(original, /8 \/ 10.*待結果 1.*不可比 · 來源版本不同/);
  const trigger = v.button("查資料缺口");
  trigger.focus();
  const key = name => v.window.document.activeElement.dispatchEvent(
    new v.window.KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true }));
  // jsdom does not implement the default Enter activation of a native button.
  assert.equal(trigger.tagName, "BUTTON");
  if (key("Enter")) v.window.document.activeElement.click();
  await until(() => v.find(panel));
  assert.equal(v.window.document.activeElement, v.button("關閉資料缺口"));
  const [left, right] = v.find(panel).querySelector(".analytics-periods").children;
  for (const [i, side] of [left, right].entries()) {
    assert.ok(side.textContent.includes(dates.slice(i * 2, i * 2 + 2).join(" 至 ")));
    assert.ok(side.textContent.includes(cutoff));
    assert.ok(side.textContent.includes("ux4-kpi-v2"));
  }
  assert.match(left.textContent, /分析期間.*m14-settlement-import-v1.*待結果.*延遲甲延遲乙延遲甲/);
  assert.match(right.textContent, /基準期間.*m14-v2.*不可計算.*樣本未達規則門檻 6.*沒有可用分母/);
  assert.doesNotMatch(right.textContent, /延遲甲|0%/);
  assert.equal(table.textContent, original);
  assert.equal(key("Escape"), false);
  await until(() => !v.find(panel));
  assert.equal(v.window.document.activeElement, trigger);
  assert.equal(v.find(".analytics-comparison").textContent, original);
});

for (const denied of [false, true]) {
  test("baseline " + (denied ? "revoked" : "failed") + " keeps analysis and clears with baseline", async t => {
    const v = await mount(t, ({ params }, data) => {
      if (params.as_of) return Response.json({ detail: "不應顯示的拒絕內容" }, { status: denied ? 403 : 503 });
      Object.assign(data.metrics[0], { source_version: null, gaps: ["原始來源缺漏"] });
      return data;
    });
    await v.compare();
    await until(() => v.text().includes("基準期間無法取得資料"));
    const gaps = await open(v);
    assert.match(gaps.textContent, /缺少來源版本.*原始來源缺漏.*基準期間.*2026-12-01/);
    assert.match(gaps.textContent, denied ? /權限不足/ : /讀取失敗/);
    assert.doesNotMatch(gaps.textContent, /不應顯示|未列出缺口/);
    v.button("清除基準").click();
    await until(() => !v.find(panel));
    assert.doesNotMatch(v.text(), /原始來源缺漏/);
  });
}

test("analysis failure leaves baseline unrequested", async t => {
  const v = await mount(t, ({ params }, data) => params.period_start === dates[0]
    ? Response.json({}, { status: 503 }) : data);
  await v.compare();
  await until(() => v.text().includes("分析期間無法取得資料"));
  assert.match((await open(v)).textContent, /分析期間.*讀取失敗.*未查詢基準期/);
  assert.equal(v.reads.filter(r => r.params.as_of).length, 0);
});

test("authorized finance and drill gaps stay separate and follow drill dismissal", async t => {
  const v = await mount(t, ({ path }, data) => {
    const { period, mode, metric_version } = data;
    const envelope = { period, mode, metric_version };
    if (path === "service-economics") return { ...envelope, currency: "TWD", state: "unavailable",
      close_state: null, policy_state: "TBD", consolidated: {}, chains: [], allocations: [], entries: [],
      cost_totals: {}, total_cost: null, contribution: null, gaps: ["工時缺漏", "未歸集"] };
    if (path.endsWith("/records")) return { ...envelope, metric: data.metrics[0].id,
      source_version: data.metrics[0].source_version, records: [], total: 0, next_offset: null, gaps: ["明細未到"] };
    return { ...data, can_view_economics: true };
  }, "finance-operator", "/finance/revenue");
  v.button("查看對帳自動匹配率來源").click();
  await until(() => v.text().includes("明細未到"));
  const gaps = await open(v);
  assert.match(gaps.textContent, /成本缺類.*工時缺漏.*未歸集.*來源紀錄.*明細未到/);
  assert.doesNotMatch(gaps.textContent, /0 元|已核准/);
  v.button("收合來源紀錄").click();
  await until(() => !gaps.textContent.includes("明細未到"));
  assert.equal(v.reads.filter(r => r.path.endsWith("/records")).length, 1);
});

test("cohort filtering updates raw gaps without changing the parent or exposing hidden groups", async t => {
  const v = await mount(t, (_, data) => {
    const group = (source, gap, state = "partial") => ({
      key: source + "／offer@1／1／" + data.period.start.slice(0, 7) + "／客群／活動",
      state, gaps: [gap], observations: 2, pending: 1, numerator: "1", denominator: "1", value: "1",
    });
    const metric = { ...data.metrics[0], id: "rule_conversion_rate", state: "segmented",
      observations: 6, pending: 3, numerator: null, denominator: null, value: null,
      source_version: "m10-source-generation-v1", groups: [
        group("S03", "甲缺口"), group("S04", "乙缺口"), group("敏感", "機密", "restricted"),
      ] };
    data.metrics = [metric, { ...metric, id: "same_source_upgrade_rate", can_drill: false,
      groups: [group("隱藏", "限制明細")] }, { ...data.metrics[0], state: "restricted", can_drill: false,
      gaps: ["私密"], source_version: "受限版本", groups: [group("機密", "機密")] }];
    return data;
  }, "sales-supervisor");
  const count = v.reads.length;
  const gaps = await open(v);
  assert.match(gaps.textContent, /甲缺口.*乙缺口/);
  assert.doesNotMatch(v.text(), /敏感|機密|隱藏|限制明細|私密|受限版本/);
  const select = v.find('.analytics select[name="source"]');
  select.value = "S03";
  select.dispatchEvent(new v.window.Event("change", { bubbles: true }));
  await until(() => !gaps.textContent.includes("乙缺口"));
  assert.match(gaps.textContent, /甲缺口/);
  assert.match(v.find(".analytics table").textContent, /觀測 6 · 待結果 3/);
  v.button("清除群組篩選").click();
  await until(() => gaps.textContent.includes("乙缺口"));
  assert.equal(v.reads.length, count);
});

test("identity switch discards the open panel and a late baseline cannot trigger finance", async t => {
  const late = Promise.withResolvers();
  let pending;
  const v = await mount(t, (r, data) => {
    if (r.actor === "delivery-operator") return { ...data, metrics: [] };
    if (r.params.as_of) {
      pending = r;
      return late.promise;
    }
    data.metrics[0].gaps = ["舊身分缺口"];
    return data;
  });
  await v.compare();
  await until(() => pending);
  assert.match((await open(v)).textContent, /舊身分缺口.*基準期間.*載入中/);
  const select = v.find(".identity select");
  select.value = "delivery-operator";
  select.dispatchEvent(new v.window.Event("change", { bubbles: true }));
  await until(() => pending.signal.aborted && v.find(".analytics table") && !v.find(panel));
  const gaps = await open(v);
  const stale = overview(pending.params);
  stale.metrics[0].gaps = ["晚到缺口"];
  late.resolve({ ...stale, can_view_economics: true });
  await delay(30);
  assert.match(gaps.textContent, /沒有可核對的指標/);
  assert.doesNotMatch(v.text(), /舊身分缺口|晚到缺口/);
  assert.ok(v.reads.every(r => r.path !== "service-economics" && !r.path.endsWith("/records")));
});

test("missing source does not imply a small sample, and a zero denominator is not a zero rate", async t => {
  const v = await mount(t, (_, data) => {
    const unavailable = { ...data.metrics[0], state: "unavailable", value: null, numerator: null, denominator: null };
    data.metrics = [
      { ...unavailable, gaps: ["缺少上游交易來源"] },
      { ...unavailable, id: "valid_delivery_rate", title: "有效交付率", denominator: "0", observations: 0 },
    ];
    return data;
  });
  const gaps = await open(v);
  const [source, sample] = gaps.querySelectorAll("div > ul > li");
  assert.match(source.textContent, /不可計算.*缺少上游交易來源/);
  assert.doesNotMatch(source.textContent, /樣本不足|分母不足/);
  assert.match(sample.textContent, /不可計算.*成熟樣本或分母不足/);
  assert.doesNotMatch(gaps.textContent, /0%/);
});
