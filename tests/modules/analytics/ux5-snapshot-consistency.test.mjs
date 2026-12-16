// node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs
// Bundles the real App -> UI-21 (/crm/funnel) -> AnalyticsWorkbench and replaces only the HTTP
// boundary. Exercises the UC-21-H / S21.4 falsifiable scenarios from the task brief: a delayed
// drill-down response while filters or identity change, a refreshed summary with a child query
// still holding a stale selection, a response that answers for the wrong snapshot or source
// version, cost-unavailable responses that must never surface a stale number, and distinguishing
// permission-denied, generic failure and genuinely-empty results. Fixtures are shaped to the
// AnalyticsOverview / AnalyticsRecordResult / AnalyticsEconomics schemas in api/openapi.yaml
// (period/mode/metric_version on every envelope; metric/source_version on every records page;
// record state drawn from observed/pending/excluded/diagnostic, never "complete").
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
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

// Keep one OpenAPI validator alive for the suite. Validate before handing each body to React.
const validator = spawn("python3", ["tests/modules/analytics/test_ux5_snapshot_consistency.py"], {
  cwd: new URL("../../../", import.meta.url), env: { ...process.env, PYTHONPATH: ".:apps/api/src" },
  stdio: ["pipe", "pipe", "inherit"],
});
const closed = new Promise(resolve => validator.once("close", resolve));
const lines = createInterface({ input: validator.stdout })[Symbol.asyncIterator]();
const fixtures = JSON.parse((await lines.next()).value);
const finance = fixtures["finance-operator"].identity;
const delivery = fixtures["delivery-operator"].identity;
const invalid = [];
after(async () => {
  validator.stdin.end();
  assert.equal(await closed, 0);
  assert.deepEqual(invalid, []);
});

async function validateBody(name, body) {
  validator.stdin.write(JSON.stringify([name, body]) + "\n");
  return JSON.parse((await lines.next()).value);
}

// Pin only the implicit "today" used by initialFilters and the fixture in both realms.
// Explicit dates still go through the real Taipei timezone formatter.
function setCalendar(realm) {
  if (!process.env.ANALYTICS_TODAY) return;
  const now = Date.parse(process.env.ANALYTICS_TODAY + "T04:00:00Z");
  const proto = realm.Intl.DateTimeFormat.prototype;
  const original = proto.formatToParts;
  proto.formatToParts = function (date = now) { return original.call(this, date); };
}
setCalendar(globalThis);
function currentModulePeriod() {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Taipei", year: "numeric", month: "numeric" }).formatToParts();
  const year = Number(parts.find(({ type }) => type === "year")?.value);
  const month = Number(parts.find(({ type }) => type === "month")?.value);
  return {
    start: new Date(Date.UTC(year, month - 1, 1)).toISOString().slice(0, 10),
    end: new Date(Date.UTC(year, month, 1)).toISOString().slice(0, 10),
  };
}
const DEFAULT_PERIOD = currentModulePeriod();
const BASE_AS_OF = DEFAULT_PERIOD.start.slice(0, 8) + "12T10:20:00Z";
const DECEMBER_AS_OF = "2026-12-12T10:20:00Z";
// An earlier snapshot time than BASE_AS_OF, used to model a drill-down taken out under a stale
// snapshot that a later date change or same-filter refresh must discard.
const STALE_AS_OF = "2026-12-02T02:30:00Z";
const DEFAULT_PERIOD_STALE_AS_OF = `${DEFAULT_PERIOD.start}T02:30:00Z`;
const DEFAULT_PERIOD_FRESH_AS_OF = `${DEFAULT_PERIOD.start}T10:20:00Z`;
const FLOW_KINDS = ["receivable", "collected", "settled", "psp_fee", "prepaid", "recognized", "refunded", "commission_paid"];
const COST_CATEGORIES = ["shared_research", "ai", "data", "labor", "fulfilment"];

function metric(overrides) {
  return {
    id: "automatic_reconciliation_rate", title: "自動對帳率", source: "M14", formula: "已對帳 / 應對帳",
    denominator_label: "應對帳筆數", unit: "ratio", source_version: "v1", can_drill: true,
    state: "partial", value: "0.5", numerator: "1", denominator: "2", observations: 2, pending: 1,
    gaps: [], groups: [], ...overrides,
  };
}
const metricA = metric({});
// Represents the same metric reissued under a refreshed snapshot (a later as_of/metric_version),
// carrying its own distinct source_version — a backend refresh is free to hand out a new one.
const metricARefreshed = metric({ source_version: "v2" });
const refundMetric = metric({
  id: "refund_completion_time", title: "退款完成時間", unit: "minutes", formula: "核准至執行分鐘數",
  denominator_label: "已核准退款", state: "complete", value: "45", numerator: "45", denominator: "1",
  observations: 1, pending: 0,
});
const unavailableMetric = metric({
  id: "service_cost_per_customer", title: "每戶服務成本", unit: "TWD", formula: "總成本 / 客戶數",
  denominator_label: "服務客戶數", state: "unavailable",
  // An honest backend nulls `value` whenever `state` is "unavailable" (service.py's `summarize`),
  // but the frontend must not rely on that pairing holding — it has to trust `state` over `value`
  // even when a stale or malformed response keeps a number here.
  value: "76543", numerator: null, denominator: null,
  observations: 3, pending: 3, gaps: ["缺乏來源"], can_drill: false,
});
const deliveryMetric = metric({
  id: "valid_delivery_rate", title: "有效送達率", unit: "ratio", formula: "有效送達 / 對象",
  denominator_label: "送達對象", state: "complete", value: "1", numerator: "1", denominator: "1",
  observations: 1, pending: 0,
});

function period(overrides = {}) {
  return { start: DEFAULT_PERIOD.start, end: DEFAULT_PERIOD.end, timezone: "Asia/Taipei", as_of: BASE_AS_OF, ...overrides };
}
function envelope(metrics, canViewEconomics, overrides = {}) {
  return {
    period: period(overrides.period), mode: overrides.mode ?? "module_data", metric_version: overrides.metricVersion ?? "mv-test-1",
    metrics, can_view_economics: canViewEconomics,
  };
}
function recordsPage(metricId, total = 1, overrides = {}) {
  const asOf = overrides.period?.as_of ?? BASE_AS_OF;
  const group = overrides.group ?? null;
  return {
    period: period(overrides.period), mode: overrides.mode ?? "module_data", metric_version: overrides.metricVersion ?? "mv-test-1",
    metric: overrides.metric ?? metricId, source_version: overrides.sourceVersion ?? "v1",
    records: Array.from({ length: total }, (_, index) => ({
      id: `${metricId}-rec-${index}`, at: asOf, numerator: "1", denominator: "1", group, state: "observed",
      sources: [{ module: "MOCK", resource: metricId, id: `${metricId}-rec-${index}`, at: asOf, version: overrides.sourceVersion ?? "v1", link: null }],
    })),
    gaps: [], total, next_offset: null,
  };
}
function chain(id, overrides = {}) {
  return {
    id,
    flows: { ...Object.fromEntries(FLOW_KINDS.map((key) => [key, null])), ...overrides.flows },
    costs: { ...Object.fromEntries(COST_CATEGORIES.map((key) => [key, null])), ...overrides.costs },
    total_cost: overrides.total_cost ?? null, contribution: overrides.contribution ?? null,
  };
}
function economics(overrides = {}) {
  return {
    period: period(overrides.period), mode: overrides.mode ?? "module_data", metric_version: overrides.metricVersion ?? "mv-test-1",
    currency: "TWD", policy_state: "TBD", close_state: "mock_closed",
    state: "complete", gaps: [], consolidated: Object.fromEntries(FLOW_KINDS.map((key) => [key, null])), chains: [],
    cost_totals: Object.fromEntries(COST_CATEGORIES.map((key) => [key, null])), total_cost: "0", contribution: "0",
    entries: [], allocations: [], ...overrides.fields,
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
    if (url === "/internal/platform/dev-identities") return Response.json({ items: Object.values(fixtures).map(item => item.identity) });
    try {
      const response = await respond(request);
      if (response?.ok && url.includes("/analytics/")) {
        const path = url.split("?")[0];
        const name = path.endsWith("/metrics") ? "Overview" : path.endsWith("/records") ? "RecordResult" : "Economics";
        const errors = await validateBody(name, await response.clone().json());
        if (errors.length) {
          invalid.push({ url, errors });
          throw new Error(errors.join(", "));
        }
      }
      request.settled = true;
      return response;
    } catch (error) {
      // The app's catch block does `error instanceof Error` inside the jsdom realm; an Error
      // constructed in this (outer) Node realm would fail that check and fall through to a
      // generic message, so re-throw using the window's own Error constructor.
      throw new window.Error(error instanceof Error ? error.message : String(error));
    }
  };
  setCalendar(window);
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
  // Each setter below awaits a tick after dispatching so React's (batched, microtask-flushed)
  // state update commits before the caller fires the next state-changing event — two native
  // dispatches back to back can otherwise both close over the same pre-commit `draft` and the
  // second one silently clobbers the first.
  const selectMode = async value => {
    const select = [...panel().querySelectorAll("select")][0];
    select.value = value;
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
    await delay(0);
  };
  // React wraps the instance's `value` property to track native changes, so a plain
  // `input.value = x` assignment is invisible to it; setting through the prototype's native
  // setter (the same trick used by testing-library's fireEvent.change) is what makes the
  // subsequent "input" event actually reach the controlled component's onChange.
  const nativeValueSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  const setPeriod = async (start, end) => {
    const inputs = () => [...panel().querySelectorAll('input[type="date"]')];
    for (const [index, value] of [[0, start], [1, end]]) {
      const input = inputs()[index];
      nativeValueSetter.call(input, value);
      input.dispatchEvent(new window.Event("input", { bubbles: true }));
      await delay(0);
    }
  };
  const submit = () => button("套用").click();
  return { window, panel, find, text, button, requests, switchIdentity, selectMode, setPeriod, submit };
}

test("metrics, drill-down and service-economics for one mount share a single snapshot and period", async t => {
  const seen = { records: [], economics: [] };
  const { find, text, button, requests } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([metricA, refundMetric], true));
    if (url.pathname.endsWith("/records")) { seen.records.push(url); return Response.json(recordsPage("automatic_reconciliation_rate")); }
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
  const snapshot = new Intl.DateTimeFormat("zh-TW", {
    timeZone: "Asia/Taipei", dateStyle: "short", timeStyle: "medium",
  }).format(new Date(BASE_AS_OF));
  assert.ok(text().includes("快照 " + snapshot));
  assert.ok(find('[aria-label="指標來源紀錄"]'));
});

test("switching metrics mid-flight, then submitting a new period mid-flight, never leaves a stale drill-down", async t => {
  const pending = {};
  const { find, text, button, requests, selectMode, setPeriod, submit } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") {
      const mode = url.searchParams.get("mode");
      const periodStart = url.searchParams.get("period_start");
      if (mode === "mock_reconciliation" && periodStart === "2026-11-01" && "period" in pending) return pending.period.promise;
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

  // Now submit a genuinely different period (not just a different mode) while the drill-down
  // above is still showing; the summary refresh must not leave the sub-query holding the old
  // selection, even while the new fetch for a different month is still pending.
  await selectMode("mock_reconciliation");
  await setPeriod("2026-11-01", "2026-12-01");
  pending.period = Promise.withResolvers();
  submit();
  await until(() => !find('[aria-label="指標來源紀錄"]'));
  await until(() => pending.refund.request.signal.aborted);
  // The new period's metrics fetch is still pending here; the drill-down already cleared
  // and the request already aborted before any response arrived, not because of one.
  assert.match(text(), /載入中/);
  pending.period.resolve(Response.json(envelope([metricA], false, {
    mode: "mock_reconciliation", period: { start: "2026-11-01", end: "2026-12-01" },
  })));
  await until(() => !text().includes("載入中"));
  assert.match(text(), /2026-11-01 至 2026-12-01/, "the resolved summary must reflect the newly submitted period, not the old one");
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

test("a partial metric discloses its value with pending/observed counts; an unavailable metric never shows a number even when one is present", async t => {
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
  // unavailableMetric carries value="76543" — state must win over a value that happens to be
  // present; the UI must never format it into a trustworthy-looking "76,543 元".
  assert.doesNotMatch(text(), /76,543/);
});

test("a drill-down response for the wrong as_of or source_version is rejected, and rereading a consistent response recovers", async t => {
  let attempt = 0;
  const { find, text, button } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([metricA], false));
    if (url.pathname.endsWith("/records")) {
      attempt += 1;
      // Attempt 1: a response that answers for a different snapshot time than the one requested
      // (e.g. an earlier as_of's drill response, mixed up with the current one's denominator).
      if (attempt === 1) return Response.json(recordsPage("automatic_reconciliation_rate", 3, { period: { as_of: "2026-12-02T02:30:00Z" } }));
      // Attempt 2: the right snapshot, but a different dataset/source version than the metric
      // that was actually drilled into.
      if (attempt === 2) return Response.json(recordsPage("automatic_reconciliation_rate", 1, { sourceVersion: "other-dataset-v2" }));
      return Response.json(recordsPage("automatic_reconciliation_rate", 1));
    }
    return problem(404);
  });
  await until(() => text().includes("自動對帳率"));
  button("查看自動對帳率來源").click();
  await until(() => find('[role="alert"]')?.textContent.includes("快照時間與目前查詢不一致"));
  assert.doesNotMatch(text(), /共 3 筆授權紀錄/, "a mismatched snapshot's records must never be displayed");

  find('[role="alert"] button').click();
  await until(() => find('[role="alert"]')?.textContent.includes("來源版本與目前指標不一致"));

  find('[role="alert"] button').click();
  await until(() => text().includes("共 1 筆授權紀錄"));
  assert.ok(!find('[role="alert"]'), "a consistent reread recovers without a leftover alert");
});

test("a service-economics response for the wrong mode or metric_version is rejected, and rereading a consistent response recovers", async t => {
  let attempt = 0;
  const { find, text } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([metricA], true));
    if (url.pathname === "/api/v1/analytics/service-economics") {
      attempt += 1;
      if (attempt === 1) return Response.json(economics({ mode: "mock_reconciliation" }));
      if (attempt === 2) return Response.json(economics({ metricVersion: "mv-test-2" }));
      return Response.json(economics());
    }
    return problem(404);
  });
  await until(() => find('[role="alert"]')?.textContent.includes("篩選不一致"));

  find('[role="alert"] button').click();
  await until(() => find('[role="alert"]')?.textContent.includes("口徑版本已變更"));

  find('[role="alert"] button').click();
  await until(() => text().includes("三條服務鏈的收入與成本"));
  assert.ok(!find('[role="alert"]'));
});

test("a cost-unavailable service-economics response keeps verified revenue visible but never surfaces a contribution, total or chain cost number", async t => {
  const { text } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([metricA], true));
    if (url.pathname === "/api/v1/analytics/service-economics") return Response.json(economics({
      fields: {
        state: "unavailable", gaps: ["五類必要成本尚未完整歸集。"],
        consolidated: { ...Object.fromEntries(FLOW_KINDS.map((key) => [key, null])), collected: "10200", recognized: "5800" },
        chains: [chain("online_model", {
          flows: { recognized: "600" },
          // Deliberately non-null even though state is "unavailable": the real AnalyticsService
          // (service.py) always nulls these once `complete` is false, so an honest backend never
          // emits this combination — but a defensive client must refuse to trust it anyway, in
          // case a stale cache or a future backend bug ever does.
          total_cost: "300.00", contribution: "4999.99",
        })],
        cost_totals: Object.fromEntries(COST_CATEGORIES.map((key) => [key, null])),
        total_cost: "800.01", contribution: "4999.99",
      },
    }));
    return problem(404);
  });
  await until(() => text().includes("三條服務鏈的收入與成本"));
  assert.match(text(), /10,200/, "verified revenue must still render");
  assert.match(text(), /五類必要成本尚未完整歸集/);
  assert.doesNotMatch(text(), /4,999\.99/, "contribution must not render while costs are unavailable");
  assert.doesNotMatch(text(), /800\.01/, "total service cost must not render while costs are unavailable");
  assert.doesNotMatch(text(), /\b300\b/, "a chain's cost must not render while costs are unavailable");
});

test("a partial group discloses its own observed/pending counts and is marked observation-only, distinct from a complete group with the same displayed value; a partial cost group is marked an estimate", async t => {
  // Mirrors a real AnalyticsService.view() outcome: a grouped metric's parent is "segmented" (no
  // gaps at the top), but one group still carries a pending sample of its own — same shape as the
  // sales_supervisor "same_source_upgrade_rate" S03 (partial, 2 observed/1 pending) vs S04
  // (complete, 1 observed/0 pending) scenario, both of which land on the same "100%" ratio.
  const upgradeMetric = metric({
    id: "same_source_upgrade_rate", title: "同來源升級率", unit: "ratio", formula: "有效升級轉換 ÷ 同來源成熟有效指派",
    denominator_label: "成熟有效指派", state: "segmented", value: null, numerator: null, denominator: null,
    observations: null, pending: null,
    groups: [
      { key: "S03", state: "partial", value: "1", numerator: "1", denominator: "1", observations: 2, pending: 1, gaps: [] },
      { key: "S04", state: "complete", value: "1", numerator: "1", denominator: "1", observations: 1, pending: 0, gaps: [] },
    ],
  });
  const costMetric = metric({
    id: "service_cost_per_customer", title: "每戶服務成本", unit: "TWD", formula: "已歸集分攤的服務成本 ÷ 同期有效服務戶",
    denominator_label: "各服務鏈的同期有效服務戶", state: "segmented", value: null, numerator: null, denominator: null,
    observations: null, pending: null,
    groups: [{ key: "guided_member", state: "partial", value: "313.33", numerator: "626.66", denominator: "2", observations: 2, pending: 1, gaps: [] }],
  });
  const { text } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([upgradeMetric, costMetric], true));
    if (url.pathname.endsWith("/service-economics")) return costStatement("mv-test-1");
    return problem(404);
  });
  await until(() => text().includes("三條服務鏈的收入與成本"));
  const s03Index = text().indexOf("S03");
  const s04Index = text().indexOf("S04");
  const s03Segment = text().slice(s03Index, s04Index);
  const s04Segment = text().slice(s04Index, s04Index + 200);
  assert.match(s03Segment, /100%（僅供觀察）/, "the partial group's value must be marked observation-only");
  assert.match(s03Segment, /觀測 2 · 待結果 1/, "the partial group must disclose its own observed/pending counts");
  assert.doesNotMatch(s04Segment, /僅供觀察/, "the complete group must not be marked observation-only");
  assert.match(s04Segment, /觀測 1 · 待結果 0/, "the complete group must disclose its own observed/pending counts too");

  const guidedIndex = text().indexOf("guided_member");
  const guidedSegment = text().slice(guidedIndex, guidedIndex + 200);
  assert.match(guidedSegment, /313\.33 元（暫估）/, "a partial cost group must render its value as an estimate, not a settled number");
});

test("a drill-down into one group that answers with another group's records is rejected, and a correctly-scoped reread recovers", async t => {
  const groupedMetric = metric({
    id: "service_cost_per_customer", title: "每戶服務成本", unit: "TWD", formula: "已歸集分攤的服務成本 ÷ 同期有效服務戶",
    denominator_label: "各服務鏈的同期有效服務戶", state: "segmented", value: null, numerator: null, denominator: null,
    observations: null, pending: null,
    groups: [{ key: "guided_member", state: "complete", value: "313.33", numerator: "626.66", denominator: "2", observations: 1, pending: 0, gaps: [] }],
  });
  let attempt = 0;
  const seenGroups = [];
  const { find, text, button } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([groupedMetric], false));
    if (url.pathname.endsWith("/records")) {
      attempt += 1;
      seenGroups.push(url.searchParams.get("group"));
      // Same snapshot, same metric_version, same metric/source_version — only the records
      // themselves answer for the wrong group, the one scenario the earlier snapshot/source
      // checks cannot catch on their own.
      if (attempt === 1) return Response.json(recordsPage("service_cost_per_customer", 2, { group: "online_model" }));
      return Response.json(recordsPage("service_cost_per_customer", 2, { group: "guided_member" }));
    }
    return problem(404);
  });
  await until(() => text().includes("每戶服務成本"));
  button("查看分層來源").click();
  await until(() => find('[role="alert"]')?.textContent.includes("分層與目前查詢的分層不一致"));
  assert.doesNotMatch(text(), /共 2 筆授權紀錄/, "a mismatched group's records must never be displayed");

  find('[role="alert"] button').click();
  await until(() => text().includes("共 2 筆授權紀錄"));
  assert.ok(!find('[role="alert"]'), "a correctly-scoped reread recovers without a leftover alert");
  assert.deepEqual(seenGroups, ["guided_member", "guided_member"], "the drill request itself must always ask for the selected group");
});

function assertFreshDrill(find) {
  const drill = find(".analytics-drill");
  assert.match(drill.textContent, /共 3 筆授權紀錄/);
  const sources = [...drill.querySelectorAll("tbody li")];
  assert.equal(sources.length, 3);
  sources.forEach((row, i) => {
    assert.equal(row.querySelector("code").textContent, "automatic_reconciliation_rate-rec-" + i);
    assert.match(row.textContent, / · v2$/);
  });
}

test("changing the date while a drill is pending discards the stale drill, and the refreshed snapshot's own drill reflects the new source version and count", async t => {
  const pending = {};
  let metricsCalls = 0;
  const { find, text, button, setPeriod, submit } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") {
      metricsCalls += 1;
      if (metricsCalls === 1) return Response.json(envelope([metricA], false, { period: { as_of: DEFAULT_PERIOD_STALE_AS_OF } }));
      // A genuinely different, later period answered by a newer snapshot with its own
      // metric_version and source_version. The new period must legitimately contain DECEMBER_AS_OF
      // (and the records below, which carry that same timestamp) under the real Period.contains
      // rule (domain.py:110-111) -- a period starting after the records' own timestamp would make
      // this fixture internally inconsistent now that DrillRecords checks exactly that.
      return Response.json(envelope([metricARefreshed], false, {
        period: { start: "2026-12-02", end: "2027-01-02", as_of: DECEMBER_AS_OF }, metricVersion: "mv-test-2",
      }));
    }
    if (url.pathname.endsWith("/records")) {
      if (!pending.first) {
        pending.first = Promise.withResolvers();
        pending.first.request = request;
        return pending.first.promise;
      }
      return Response.json(recordsPage("automatic_reconciliation_rate", 3, {
        sourceVersion: "v2", metricVersion: "mv-test-2",
        period: { start: "2026-12-02", end: "2027-01-02", as_of: DECEMBER_AS_OF },
      }));
    }
    return problem(404);
  });
  await until(() => text().includes("自動對帳率"));
  button("查看自動對帳率來源").click();
  await until(() => pending.first);

  await setPeriod("2026-12-02", "2027-01-02");
  submit();
  await until(() => !find('[aria-label="指標來源紀錄"]'));
  await until(() => pending.first.request.signal.aborted, "the stale drill request must be aborted once the date actually changes");
  await until(() => text().includes("mv-test-2"));
  assert.match(text(), /2026-12-02 至 2027-01-02/, "the resolved summary must reflect the newly submitted period");

  // Let the stale request finish only after the new drill has rendered.
  button("查看自動對帳率來源").click();
  await until(() => find(".analytics-drill")?.textContent.includes("共 3 筆授權紀錄"));
  assertFreshDrill(find);
  pending.first.resolve(Response.json(recordsPage("automatic_reconciliation_rate", 1, { sourceVersion: "v1", period: { as_of: DEFAULT_PERIOD_STALE_AS_OF } })));
  await delay(20);
  assertFreshDrill(find);
});

test("resubmitting the exact same filters while a drill is pending (a same-filter refresh) discards the stale drill, and the refreshed snapshot's own drill reflects the new source version and count", async t => {
  const pending = {};
  let metricsCalls = 0;
  const { find, text, button, submit } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") {
      metricsCalls += 1;
      if (metricsCalls === 1) return Response.json(envelope([metricA], false, { period: { as_of: DEFAULT_PERIOD_STALE_AS_OF } }));
      // Same period and mode as the first call — only the snapshot itself refreshed.
      return Response.json(envelope([metricARefreshed], false, { period: { as_of: DEFAULT_PERIOD_FRESH_AS_OF }, metricVersion: "mv-test-2" }));
    }
    if (url.pathname.endsWith("/records")) {
      if (!pending.first) {
        pending.first = Promise.withResolvers();
        pending.first.request = request;
        return pending.first.promise;
      }
      return Response.json(recordsPage("automatic_reconciliation_rate", 3, {
        sourceVersion: "v2", metricVersion: "mv-test-2", period: { as_of: DEFAULT_PERIOD_FRESH_AS_OF },
      }));
    }
    return problem(404);
  });
  await until(() => text().includes("自動對帳率"));
  button("查看自動對帳率來源").click();
  await until(() => pending.first);

  // The draft was never touched — this submit asks for literally the same period_start/end/mode.
  submit();
  await until(() => !find('[aria-label="指標來源紀錄"]'));
  await until(() => pending.first.request.signal.aborted, "the stale drill request must be aborted once the snapshot refreshes");
  await until(() => text().includes("mv-test-2"));

  button("查看自動對帳率來源").click();
  await until(() => find(".analytics-drill")?.textContent.includes("共 3 筆授權紀錄"));
  assertFreshDrill(find);
  pending.first.resolve(Response.json(recordsPage("automatic_reconciliation_rate", 1, { sourceVersion: "v1", period: { as_of: DEFAULT_PERIOD_STALE_AS_OF } })));
  await delay(20);
  assertFreshDrill(find);
});

test("a cost metric whose own state is unavailable masks its groups' numbers too, even when the groups themselves still claim complete", async t => {
  // A metric-level cost gap (gaps non-empty, state "unavailable") shares the same underlying,
  // declared-incomplete data with every one of its groups — a defensive client must not trust a
  // group that still individually claims "complete" just because its own `state` field says so.
  const unavailableCostMetric = metric({
    id: "service_cost_per_customer", title: "每戶服務成本", unit: "TWD", formula: "已歸集分攤的服務成本 ÷ 同期有效服務戶",
    denominator_label: "各服務鏈的同期有效服務戶", state: "unavailable", value: "76543", numerator: null, denominator: null,
    observations: 3, pending: 0, gaps: ["五類必要成本尚未完整歸集。"], can_drill: false,
    groups: [
      { key: "online_model", state: "complete", value: "156.665", numerator: "313.33", denominator: "2", observations: 2, pending: 0, gaps: [] },
      { key: "standard_advisory", state: "complete", value: "124.175", numerator: "248.35", denominator: "2", observations: 2, pending: 0, gaps: [] },
      { key: "guided_member", state: "complete", value: "238.33", numerator: "476.66", denominator: "2", observations: 2, pending: 0, gaps: [] },
    ],
  });
  const { text } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([unavailableCostMetric], false));
    return problem(404);
  });
  await until(() => text().includes("每戶服務成本"));
  assert.doesNotMatch(text(), /76,543/, "the parent's own value must stay masked (unchanged from the prior round)");
  assert.doesNotMatch(text(), /156\.665|124\.175|238\.33/,
    "a group reporting complete must not render a number while the parent metric it belongs to is unavailable");
  assert.match(text(), /五類必要成本尚未完整歸集/, "the parent's own gap explanation must still reach the affected groups");
});

test("a cost metric's own groups still report complete, but a same-snapshot service-economics response missing a required cost category masks those groups' numbers too", async t => {
  // Mirrors a real AnalyticsService outcome (test_missing_labor_cost_category_is_invisible_to_the_
  // service_cost_per_customer_groups in test_ux5_snapshot_consistency.py): service_cost_per_
  // customer's own metric() samples have no category-completeness check, so its groups stay
  // "complete" even when economics() -- for the exact same snapshot -- never allocated the
  // "labor" category. The only way to catch this without touching the backend is to cross-check
  // the already-authorized, same-snapshot ServiceEconomics response's `allocations` list.
  const costMetricSegmented = metric({
    id: "service_cost_per_customer", title: "每戶服務成本", unit: "TWD", formula: "已歸集分攤的服務成本 ÷ 同期有效服務戶",
    denominator_label: "各服務鏈的同期有效服務戶", state: "segmented", value: null, numerator: null, denominator: null,
    observations: null, pending: null, can_drill: false,
    groups: [
      { key: "online_model", state: "complete", value: "114.165", numerator: "228.33", denominator: "2", observations: 2, pending: 0, gaps: [] },
      { key: "standard_advisory", state: "complete", value: "124.175", numerator: "248.35", denominator: "2", observations: 2, pending: 0, gaps: [] },
      { key: "guided_member", state: "complete", value: "153.33", numerator: "306.66", denominator: "2", observations: 2, pending: 0, gaps: [] },
    ],
  });
  const { text } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([costMetricSegmented], true));
    if (url.pathname === "/api/v1/analytics/service-economics") return Response.json(economics({
      fields: {
        state: "unavailable", gaps: ["五類必要成本尚未完整歸集。"],
        consolidated: { ...Object.fromEntries(FLOW_KINDS.map((key) => [key, null])), recognized: "5800" },
        // "labor" is deliberately absent -- the other four required categories are all present,
        // so this is specifically a missing-cost-category signal, not a missing-revenue one.
        allocations: fixtures[finance.key].economics.allocations.filter(a => a.category !== "labor"),
      },
    }));
    return problem(404);
  });
  await until(() => text().includes("三條服務鏈的收入與成本"));
  assert.match(text(), /5,800/, "verified revenue must still render -- a missing cost category is not a missing-revenue problem");
  assert.doesNotMatch(text(), /114\.165|124\.175|153\.33/,
    "a service-cost group reporting complete must not render a number while the cross-checked economics response is missing a required cost category");
  assert.match(text(), /五類必要成本尚未完整歸集/, "the affected groups must disclose why their number is withheld");
});

test("a revenue-only gap in the same-snapshot service-economics response does not mask a cost metric's groups", async t => {
  // The counterpart to the previous test: the required cost categories are ALL allocated, but the
  // economics response is still "unavailable" because of a revenue/ledger-only gap. A missing
  // income record must never be treated as a missing cost category.
  const costMetricSegmented = metric({
    id: "service_cost_per_customer", title: "每戶服務成本", unit: "TWD", formula: "已歸集分攤的服務成本 ÷ 同期有效服務戶",
    denominator_label: "各服務鏈的同期有效服務戶", state: "segmented", value: null, numerator: null, denominator: null,
    observations: null, pending: null, can_drill: false,
    groups: [{ key: "guided_member", state: "complete", value: "153.33", numerator: "306.66", denominator: "2", observations: 2, pending: 0, gaps: [] }],
  });
  const { text } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") return Response.json(envelope([costMetricSegmented], true));
    if (url.pathname === "/api/v1/analytics/service-economics") return Response.json(economics({
      fields: {
        state: "unavailable", gaps: ["三條服務鏈須各有收入認列證據，零收入也需明確記錄。"],
        allocations: fixtures[finance.key].economics.allocations,
      },
    }));
    return problem(404);
  });
  await until(() => text().includes("三條服務鏈的收入與成本"));
  assert.match(text(), /153\.33 元/, "a complete cost group must keep rendering its number when only revenue, not cost, is incomplete");
});

test("a drill-down response for the right snapshot, metric and group but with a record or source timed outside the queried period/snapshot is rejected, and a correctly-scoped reread recovers", async t => {
  // The envelope (period/mode/metric_version) and the metric/source_version both lining up is not
  // enough: a record's own `at`, or one of its `sources[].at`, can still answer for a different
  // snapshot entirely (domain.py's Period.contains and the `sources` filter in service.py:131 are
  // what the real backend enforces; a defensive client checks the same thing itself).
  const FIXED_PERIOD = { start: "2026-12-01", end: "2027-01-01", as_of: STALE_AS_OF };
  let attempt = 0;
  const { find, text, button, selectMode, submit } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") {
      const mode = url.searchParams.get("mode");
      if (mode !== "mock_reconciliation") return Response.json(envelope([metricA], false));
      return Response.json(envelope([metricA], false, { mode: "mock_reconciliation", period: FIXED_PERIOD }));
    }
    if (url.pathname.endsWith("/records")) {
      attempt += 1;
      const base = () => recordsPage("automatic_reconciliation_rate", 1, { mode: "mock_reconciliation", period: FIXED_PERIOD });
      // Attempts 1, 3 and 5: a legitimately-timed record (at the queried stale snapshot itself).
      if (attempt === 1 || attempt === 3 || attempt === 5) return Response.json(base());
      if (attempt === 2) {
        // The envelope answers for the queried stale (2026-12-02) snapshot, but the records
        // themselves are smuggled in from the later (2026-12-12/DECEMBER_AS_OF) snapshot -- after the
        // as_of the response itself claims.
        const page = base();
        page.records = ["2026-12-11T03:00:00Z", "2026-12-11T04:00:00Z"].map((at, index) => ({
          ...page.records[0], id: `rec-future-${index}`, at, sources: [{ ...page.records[0].sources[0], at }],
        }));
        page.total = 2;
        return Response.json(page);
      }
      // Attempt 4: a legitimately-timed record whose own cited source is swapped in from the
      // later snapshot.
      const page = base();
      page.records[0] = { ...page.records[0], sources: [{ ...page.records[0].sources[0], id: "source-3", at: DECEMBER_AS_OF }] };
      return Response.json(page);
    }
    return problem(404);
  });
  await selectMode("mock_reconciliation");
  submit();
  // Wait for the mock_reconciliation-only note's own wording, not "合成對帳情境" alone -- that
  // phrase is also the <option> label, always present in the DOM regardless of load state, so it
  // cannot distinguish the switched-mode render from stale pre-switch content. Today's real-clock
  // default module_data period also happens to equal the fixed 2026-12/2027-01 span used here, so
  // the period text is not a reliable signal either; only the note's distinct wording (rendered
  // solely once `filters.mode` is actually "mock_reconciliation" and the fetch has resolved) is.
  await until(() => text().includes("固定測試資料"));

  button("查看自動對帳率來源").click();
  await until(() => text().includes("共 1 筆授權紀錄"));

  // Collapsing and reopening the same selection must actually remount DrillRecords (issuing a
  // fresh request) rather than React batching the null-then-reselect into a single update that
  // never commits the collapsed state -- an un-awaited click pair would otherwise leave the old
  // DrillRecords instance (and its already-resolved result) in place, with no second request ever
  // firing.
  button("收合來源紀錄").click();
  await delay(0);
  button("查看自動對帳率來源").click();
  await until(() => find('[role="alert"]')?.textContent.includes("回傳資料含不屬於目前查詢期間或快照的紀錄"));
  assert.doesNotMatch(text(), /共 2 筆授權紀錄/, "records timed after the claimed snapshot must never be displayed");
  find('[role="alert"] button').click();
  await until(() => text().includes("共 1 筆授權紀錄"));
  assert.ok(!find('[role="alert"]'), "a correctly-scoped reread recovers without a leftover alert");

  button("收合來源紀錄").click();
  await delay(0);
  button("查看自動對帳率來源").click();
  await until(() => find('[role="alert"]')?.textContent.includes("回傳資料含不屬於目前查詢期間或快照的紀錄"));
  assert.doesNotMatch(text(), /source-3/, "a source timed after the claimed snapshot must never be displayed");
  find('[role="alert"] button').click();
  await until(() => text().includes("共 1 筆授權紀錄"));
  assert.ok(!find('[role="alert"]'), "a correctly-scoped reread recovers without a leftover alert");
});

test("submitting a narrower period that legitimately has no automatic-reconciliation records rejects a response reusing an earlier, now-excluded period's records, and an honestly empty reread recovers", async t => {
  // A response can carry a perfectly consistent, newly-submitted envelope (period/as_of) while
  // still smuggling in records whose own `at` belongs to an earlier period the user just narrowed
  // away from -- the one case the as_of/source_version/group checks above cannot catch on their
  // own, since the envelope itself is exactly what was asked for.
  const WIDE_PERIOD = { start: "2026-12-01", end: "2027-01-01", as_of: STALE_AS_OF };
  const NARROW_PERIOD = { start: "2026-12-03", end: "2027-01-01", as_of: DECEMBER_AS_OF };
  let metricsCalls = 0;
  let recordAttempt = 0;
  const { find, text, button, selectMode, setPeriod, submit } = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname === "/api/v1/analytics/metrics") {
      const mode = url.searchParams.get("mode");
      if (mode !== "mock_reconciliation") return Response.json(envelope([metricA], false));
      metricsCalls += 1;
      if (metricsCalls === 1) return Response.json(envelope([metricA], false, { mode: "mock_reconciliation", period: WIDE_PERIOD }));
      return Response.json(envelope([metricA], false, { mode: "mock_reconciliation", period: NARROW_PERIOD }));
    }
    if (url.pathname.endsWith("/records")) {
      recordAttempt += 1;
      if (recordAttempt === 1) return Response.json(recordsPage("automatic_reconciliation_rate", 1, { mode: "mock_reconciliation", period: WIDE_PERIOD }));
      if (recordAttempt === 2) {
        // The narrower period [12-03, 1-01) legitimately excludes the one 12-02 record; a
        // response that keeps the new period/as_of in its own envelope but still hands back that
        // now-excluded earlier record must be rejected, not just a records page that answers for
        // the wrong as_of/source_version outright.
        const page = recordsPage("automatic_reconciliation_rate", 1, { mode: "mock_reconciliation", period: NARROW_PERIOD });
        page.records = recordsPage("automatic_reconciliation_rate", 1, { mode: "mock_reconciliation", period: WIDE_PERIOD }).records;
        return Response.json(page);
      }
      return Response.json(recordsPage("automatic_reconciliation_rate", 0, { mode: "mock_reconciliation", period: NARROW_PERIOD }));
    }
    return problem(404);
  });
  await selectMode("mock_reconciliation");
  submit();
  // See the identical comment in the previous test for why the note's own distinct wording, not
  // "合成對帳情境" (also the <option> label) or the period text, is the reliable signal here.
  await until(() => text().includes("固定測試資料"));
  button("查看自動對帳率來源").click();
  await until(() => text().includes("共 1 筆授權紀錄"));
  button("收合來源紀錄").click();

  await setPeriod("2026-12-03", "2027-01-01");
  submit();
  await until(() => text().includes("2026-12-03 至 2027-01-01"));
  button("查看自動對帳率來源").click();
  await until(() => find('[role="alert"]')?.textContent.includes("回傳資料含不屬於目前查詢期間或快照的紀錄"));
  assert.doesNotMatch(text(), /共 1 筆授權紀錄/, "a record from the now-excluded earlier period must never be displayed");

  find('[role="alert"] button').click();
  await until(() => text().includes("這個期間沒有可檢視的來源紀錄"));
  assert.ok(!find('[role="alert"]'), "an honestly empty reread recovers without a leftover alert");
});

function costStatement(version, variant) {
  const data = structuredClone(fixtures[finance.key].economics);
  Object.assign(data, { mode: "module_data", period: period(), metric_version: version });
  // Preserve real category shares, currencies and ledger IDs while replaying earlier evidence.
  for (const row of [...data.entries, ...data.allocations]) {
    row.source.at = new Date(Date.parse(DEFAULT_PERIOD.start) - 86400000).toISOString();
  }
  if (variant === "missing") data.allocations = data.allocations.filter(a => a.category !== "labor");
  if (variant === "entries" || variant === "allocations") {
    const row = variant === "entries" ? data.entries[0] : data.allocations.find(a => a.category === "labor");
    row.source = { ...row.source, id: "future-source", at: BASE_AS_OF.replace("12T", "13T") };
  }
  if (variant === "snapshot") data.period.as_of = DEFAULT_PERIOD_STALE_AS_OF;
  return Response.json(data);
}

async function costView(t, responses) {
  let generation = 1;
  const calls = [];
  const view = await mount(t, "finance-operator", request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.pathname.endsWith("/metrics")) {
      const cost = fixtures[finance.key].overview.metrics.find(m => m.id === "service_cost_per_customer");
      return Response.json(envelope([cost], true, { metricVersion: "ux4-kpi-v" + ++generation }));
    }
    if (!url.pathname.endsWith("/service-economics")) return problem(404);
    calls.push(url.search);
    const response = responses.shift();
    return typeof response === "function" ? response("ux4-kpi-v" + generation) : response;
  });
  await until(() => view.text().includes("ux4-kpi-v2"));
  return { ...view, calls };
}

test("same URL refresh drops v2 costs before v3 missing labor arrives", async t => {
  const pending = Promise.withResolvers();
  const { text, submit, calls, find } = await costView(t, [costStatement, pending.promise]);
  await until(() => text().includes("4,999.99"));
  assert.match(text(), /156\.665 元/);
  submit();
  await until(() => calls.length === 2 && text().includes("ux4-kpi-v3"));
  assert.equal(calls[0], calls[1]);
  assert.doesNotMatch(text(), /4,999\.99|156\.665 元|313\.33|3,086\.67/);
  assert.ok(find('[role="status"]'));
  assert.match(text(), /成本待核對/);
  pending.resolve(costStatement("ux4-kpi-v3", "missing"));
  await until(() => text().includes("5,800"));
  assert.doesNotMatch(text(), /4,999\.99|156\.665 元|313\.33|3,086\.67/);
});

test("complete state cannot override missing labor for totals and chains", async t => {
  const { text } = await costView(t, [v => costStatement(v, "missing")]);
  await until(() => text().includes("5,800"));
  assert.doesNotMatch(text(), /800\.01|4,999\.99|156\.665 元|313\.33|3,086\.67/);
});


for (const variant of [503, 403, "snapshot", "entries", "allocations"]) {
  test("unverified costs stay hidden and recover after " + variant, async t => {
    const { text, find } = await costView(t, [v => typeof variant === "number" ? problem(variant) : costStatement(v, variant), costStatement]);
    await until(() => find('[role="alert"]') || find(".analytics-economics"));
    assert.doesNotMatch(text(), /future-source|4,999\.99|156\.665 元/);
    assert.match(text(), variant === 403 ? /權限不足/ : /成本核對失敗/);
    assert.match(find('[role="alert"]').textContent, variant === 403 ? /無權/ : variant === 503 ? /synthetic-503/ : /快照/);
    find('[role="alert"] button').click();
    await until(() => text().includes("4,999.99"));
    assert.match(text(), /156\.665 元/);
    assert.match(find(".analytics-economics details").textContent, /guided_member-recognized.*labor-log-1/);
  });
}

test("OpenAPI rejects missing group numerator and missing financial currencies independently", async () => {
  const { overview, economics } = fixtures["finance-operator"];
  for (const [name, original, field] of [
    ["Overview", overview, "numerator"], ["Economics", economics, "entries"], ["Economics", economics, "allocations"],
  ]) {
    assert.deepEqual(await validateBody(name, original), []);
    const body = structuredClone(original);
    if (field === "numerator") delete body.metrics.find(m => m.id === "service_cost_per_customer").groups[0].numerator;
    else delete body[field][0].currency;
    const errors = await validateBody(name, body);
    assert.equal(errors.length, 1);
    assert.match(errors[0], field === "numerator" ? /numerator/ : /currency/);
  }
});

async function serviceView(t, key, mutate = () => {}) {
  const data = structuredClone(fixtures[key]);
  mutate(data);
  const view = await mount(t, key, request => {
    const url = new URL(request.url, "https://example.invalid");
    if (url.searchParams.get("mode") !== "mock_reconciliation") return Response.json(envelope([], false));
    if (url.pathname.endsWith("/metrics")) return Response.json(data.overview);
    if (url.pathname.endsWith("/records")) return Response.json(data.records);
    if (url.pathname.endsWith("/service-economics") && data.economics) return Response.json(data.economics);
    return problem(403);
  });
  await view.selectMode("mock_reconciliation");
  view.submit();
  await until(() => view.text().includes("固定測試資料"));
  return { ...view, data };
}

for (const key of ["service-agent", "service-supervisor", "delivery-operator"]) {
  test("service summary permissions for " + key, async t => {
    const view = await serviceView(t, key);
    const row = [...view.panel().querySelectorAll("tr")].find(r => r.textContent.includes("每戶服務成本"));
    const drill = view.button("查看每戶服務成本來源");
    assert.equal(!!drill, key === "service-supervisor");
    if (key === "delivery-operator") {
      assert.match(row.textContent, /權限不足/);
      assert.doesNotMatch(row.textContent, /156\.665/);
    } else {
      assert.match(row.textContent, /156\.665 元.*124\.175 元.*238\.33 元/);
      assert.match(row.textContent, /暫估/);
    }
    if (drill) {
      drill.click();
      await until(() => view.text().includes("筆授權紀錄"));
    }
    assert.equal(view.requests.filter(r => r.url.includes("/service-economics")).length, 0);
  });
}

for (const field of ["total_cost", "chain total_cost", "chain labor", "cost_totals labor"]) {
  test("missing cost blocks contribution: " + field, async t => {
    const view = await serviceView(t, finance.key, ({ economics }) => {
      const guided = economics.chains.find(c => c.id === "guided_member");
      if (field === "total_cost") economics.total_cost = null;
      if (field === "chain total_cost") guided.total_cost = null;
      if (field === "chain labor") guided.costs.labor = null;
      if (field === "cost_totals labor") economics.cost_totals.labor = null;
    });
    await until(() => view.find(".analytics-economics"));
    const table = () => view.find(".analytics-economics table").textContent;
    assert.match(table(), /已認列收入5,800/);
    assert.doesNotMatch(table(), field.startsWith("chain") ? /3,086\.67/ : /4,999\.99/);
    assert.match(table(), /服務貢獻.*不可計算/);
    assert.match(view.find(".analytics-economics p").textContent, /不可計算/);
    if (field.startsWith("chain")) assert.match(table(), /351\.65/); // online_model labor is legitimately zero
    view.data.economics = fixtures[finance.key].economics;
    view.submit();
    await until(() => view.text().includes("3,086.67") && view.text().includes("4,999.99"));
    assert.match(table(), /351\.65/);
  });
}

const timedRows = {
  record: data => data.records.records[0],
  source: data => data.records.records[0].sources[0],
  entry: data => data.economics.entries.find(row => row.kind === "recognized").source,
  allocation: data => data.economics.allocations.find(row => row.category === "labor").source,
};
for (const [kind, pick] of Object.entries(timedRows)) {
  test("one microsecond after snapshot rejects and retries " + kind, async t => {
    const view = await serviceView(t, finance.key, data => { pick(data).at = "2026-12-12T10:20:00.123457Z"; });
    const drill = kind === "record" || kind === "source";
    if (drill) view.button("查看對帳自動匹配率來源").click();
    const content = drill ? "automatic_reconciliation_rate-source-1" : "4,999.99";
    await until(() => view.find('[role="alert"]') || view.text().includes(content));
    assert.equal(view.text().includes(content), false);
    assert.match(view.find('[role="alert"]').textContent, /快照/);
    pick(view.data).at = view.data.overview.period.as_of;
    view.find('[role="alert"] button').click();
    await until(() => view.text().includes(content));
    assert.equal(view.find('[role="alert"]'), null);
  });
}

test("Taipei half-open interval includes midnight and earlier evidence but excludes next midnight", async t => {
  const view = await serviceView(t, finance.key, data => {
    for (const response of [data.overview, data.records, data.economics]) response.period.as_of = "2027-01-02T00:00:00Z";
    timedRows.record(data).at = "2026-12-31T16:00:00Z";
    timedRows.source(data).at = "2026-11-30T15:59:59.999999Z";
  });
  view.button("查看對帳自動匹配率來源").click();
  await until(() => view.find('[role="alert"]'));
  assert.doesNotMatch(view.text(), /automatic_reconciliation_rate-source-1/);
  timedRows.record(view.data).at = "2026-11-30T16:00:00Z";
  view.find('[role="alert"] button').click();
  await until(() => view.text().includes("automatic_reconciliation_rate-source-1"));
});

test("OpenAPI requires UTC wire timestamps even at an equivalent Taipei instant", async () => {
  const records = structuredClone(fixtures[finance.key].records);
  records.records[0].at = "2026-12-12T18:20:00.123456+08:00";
  const errors = await validateBody("RecordResult", records);
  assert.equal(errors.length, 1);
  assert.match(errors[0], /records\[0\].at.*does not match/);
});

test("same version refresh and identity switch discard a late financial response", async t => {
  const pending = Promise.withResolvers();
  let calls = 0;
  const view = await mount(t, finance.key, request => {
    if (request.url.includes("/service-economics")) {
      return ++calls === 1 ? costStatement("mv-test-1") : pending.promise;
    }
    if (request.url.includes("/metrics?")) {
      return Response.json(request.headers.get("Authorization") === finance.authorization
        ? envelope([metricA], true) : envelope([deliveryMetric], false));
    }
    return problem(404);
  });
  await until(() => view.text().includes("4,999.99"));
  view.submit();
  await until(() => calls === 2);
  assert.doesNotMatch(view.text(), /4,999\.99/);
  const last = view.requests.filter(r => r.url.includes("/service-economics")).at(-1);
  view.switchIdentity(delivery.key);
  await until(() => view.text().includes("有效送達率"));
  assert.ok(last.signal.aborted);
  pending.resolve(costStatement("mv-test-1"));
  await until(() => last.settled);
  await delay(0);
  assert.doesNotMatch(view.text(), /4,999\.99|三條服務鏈|自動對帳率/);
  assert.equal(calls, 2);
});

function economicCell(view, row, column) {
  const table = view.find(".analytics-economics table");
  const index = [...table.rows[0].cells].findIndex(cell => cell.textContent === column);
  return [...table.rows].find(r => r.cells[0].textContent === row).cells[index].textContent;
}

function guidedRecognition(entry) {
  return entry.chain === "guided_member" && entry.kind === "recognized";
}

for (const [name, column, field, mutate] of [
  ["empty total", "全體", "總服務成本", e => { e.total_cost = ""; }],
  ["empty labor", "全體", "人工", e => { e.cost_totals.labor = ""; }],
  ["space labor", "親帶會員", "人工", (_, c) => { c.costs.labor = " "; }],
  ["hex total", "親帶會員", "總服務成本", (_, c) => { c.total_cost = "0x10"; }],
  ["invalid contribution", "親帶會員", null, (_, c) => { c.contribution = "NaN"; }],
  ["missing income", "全體", "已認列收入", e => { e.consolidated.recognized = null; }],
  ["missing chain income", "親帶會員", "已認列收入", (_, c) => { c.flows.recognized = null; }],
  ["blank chain income", "親帶會員", "已認列收入", (_, c) => { c.flows.recognized = " "; }],
  ["missing entry", "親帶會員", null, e => { e.entries = e.entries.filter(row => !guidedRecognition(row)); }],
  ["invalid entry", "親帶會員", null, e => { e.entries.find(guidedRecognition).amount = "Infinity"; }],
  ["unversioned entry", "親帶會員", null, e => { e.entries.find(guidedRecognition).source.version = " "; }],
]) {
  test("contribution evidence: " + name, async t => {
    const view = await serviceView(t, finance.key, ({ economics }) =>
      mutate(economics, economics.chains.find(c => c.id === "guided_member")));
    await until(() => view.find(".analytics-economics table"));
    const cell = (row, col = column) => economicCell(view, row, col);
    assert.equal(cell("服務貢獻"), "不可計算");
    if (field) assert.equal(cell(field), "—");
    assert.match(view.find(".analytics-economics p").textContent, /不可計算/);
    if (name.endsWith("entry")) assert.equal(cell("服務貢獻", "全體"), "不可計算");
    if (name.includes("income") || name.endsWith("entry")) assert.match(view.text(), /156\.665 元/);
    assert.equal(cell("人工", "線上訂閱"), "0");
    assert.equal(cell("服務貢獻", "線上訂閱"), "351.65");
    view.data.economics = fixtures[finance.key].economics;
    view.submit();
    await until(() => view.find(".analytics-economics table") &&
      cell("服務貢獻", "全體") === "4,999.99" && cell("服務貢獻", "親帶會員") === "3,086.67");
    assert.match(view.find(".analytics-economics p").textContent, /完整/);
  });
}

test("contribution evidence: explicit zero recognition keeps negative contribution", async t => {
  const view = await serviceView(t, finance.key, ({ economics }) => {
    const guided = economics.chains.find(c => c.id === "guided_member");
    economics.entries.find(guidedRecognition).amount = guided.flows.recognized = "0";
    guided.contribution = "-313.33";
    economics.consolidated.recognized = "2400";
    economics.contribution = "1599.99";
  });
  await until(() => view.find(".analytics-economics table"));
  assert.equal(economicCell(view, "已認列收入", "親帶會員"), "0");
  assert.equal(economicCell(view, "服務貢獻", "親帶會員"), "-313.33");
  assert.equal(economicCell(view, "服務貢獻", "全體"), "1,599.99");
});

for (const field of ["source_cost", "share"]) {
  test("blank allocation blocks cost verification: " + field, async t => {
    const view = await serviceView(t, finance.key, ({ economics }) => {
      const labor = economics.allocations.find(row => row.category === "labor");
      if (field === "share") labor.shares[0].amount = " ";
      else labor.source_cost = "";
    });
    await until(() => view.find(".analytics-economics table"));
    assert.equal(economicCell(view, "已認列收入", "全體"), "5,800");
    assert.equal(economicCell(view, "服務貢獻", "全體"), "不可計算");
    assert.doesNotMatch(view.text(), /156\.665 元|3,086\.67/);
    view.data.economics = fixtures[finance.key].economics;
    view.submit();
    await until(() => view.text().includes("4,999.99") && view.text().includes("156.665 元"));
  });
}

for (const [name, change] of [
  ["blankVersion"], ["blankId"], ["multiCurrency"],
  ["empty shares", (_, labor) => { labor.shares = []; }],
  ["missing guided share", (_, labor) => { labor.shares = labor.shares.filter(s => s.chain !== "guided_member"); }],
  ["unbacked chain", (_, labor) => { labor.shares = [{ chain: "standard_advisory", weight: 1, amount: "170" }]; }],
  ["duplicate chain", (_, labor) => { labor.shares[1].chain = labor.shares[0].chain; }],
  ["zero guided share", (_, labor) => { labor.shares.find(s => s.chain === "guided_member").amount = "0"; }],
  ["unbalanced shares", (_, labor) => { labor.shares[0].amount = "84.99"; }],
  ["labor currency", (_, labor) => { labor.currency = "USD"; }],
  ["income currency", e => { e.entries.find(guidedRecognition).currency = "USD"; }],
  ["empty currency", e => { e.entries.find(guidedRecognition).currency = ""; }],
  ["unknown currency", e => { e.currency = null; }],
]) {
  const currency = /currency/i.test(name);
  test((currency ? "currency comparison: " : "allocation basis: ") + name, async t => {
    const view = await serviceView(t, finance.key, data => {
      if (change) change(data.economics, data.economics.allocations.find(a => a.category === "labor"));
      else Object.assign(data, data[name]);
    });
    await until(() => view.find(".analytics-economics table"));
    view.find(".analytics-economics summary").click();
    for (const column of ["全體", "親帶會員"]) {
      assert.equal(economicCell(view, "服務貢獻", column), "不可計算");
      assert.equal(economicCell(view, "總服務成本", column), "—");
      assert.equal(economicCell(view, "人工", column), "—");
    }
    if (!currency || name === "labor currency") assert.equal(economicCell(view, "已認列收入", "全體"), "5,800");
    const guided = [...view.panel().querySelectorAll("li")].find(li => li.textContent.includes("guided_member"));
    if (!change) {
      guided.querySelector("button").click();
      await until(() => view.find(".analytics-drill tbody"));
      assert.match(view.find(".analytics-drill").textContent, /guided_member/);
      const request = view.requests.find(r => r.url.includes("/records"));
      const params = new URL(request.url, "https://example.invalid").searchParams;
      assert.equal(params.get("group"), "guided_member");
      assert.equal(params.get("as_of"), view.data.overview.period.as_of);
    }
    const gap = currency ? /不可計算.*幣別/ : /不可計算.*分攤/;
    assert.match(guided.textContent, gap);
    assert.match(view.find(".analytics-economics p").textContent, gap);
    assert.doesNotMatch(view.text(), /156\.665 元|3,086\.67|4,999\.99/);
    Object.assign(view.data, view.data.otherVersion);
    view.submit();
    await until(() => view.text().includes("4,999.99") && view.text().includes("156.665 元"));
    assert.equal(economicCell(view, "人工", "線上訂閱"), "0");
    assert.equal(economicCell(view, "服務貢獻", "親帶會員"), "3,086.67");
    assert.match(view.text(), /labor-v7/);
  });
}

function guidedDrill(view) {
  return [...view.panel().querySelectorAll("li")].find(li => li.textContent.includes("guided_member"))?.querySelector("button");
}

for (const [name, current, stale, lateFinance] of [
  ["different document versions are valid", "otherVersion", null, false],
  ["same amount, stale record version", "otherVersion", "records", false],
  ["same amount, late stale finance version", "otherVersion", "economics", true],
  ["stale numerator only", "revised", "records", false],
  ["late stale total only", "revised", "economics", true],
  ["stale summary only", "revised", "overview", true],
]) {
  test("cost snapshot: " + name, async t => {
    const data = structuredClone(fixtures[finance.key][current]);
    // Isolate amount conflicts by keeping labor-v7 on both sides.
    if (stale) data[stale] = fixtures[finance.key][current === "revised" ? "otherVersion" : "original"][stale];
    const gate = Promise.withResolvers();
    const view = await mount(t, finance.key, async request => {
      const url = new URL(request.url, "https://example.invalid");
      if (url.searchParams.get("mode") !== "mock_reconciliation") return Response.json(envelope([], false));
      if (url.pathname.endsWith("/metrics")) return Response.json(data.overview);
      if (url.pathname.endsWith("/records")) return Response.json(data.records);
      if (lateFinance) await gate.promise;
      return Response.json(data.economics);
    });
    await view.selectMode("mock_reconciliation");
    view.submit();
    await until(() => guidedDrill(view) && (lateFinance || view.find(".analytics-economics table")));
    guidedDrill(view).click();
    if (lateFinance) await until(() => view.find(".analytics-drill tbody"));
    gate.resolve();
    await until(() => view.find(".analytics-economics table") &&
      (view.find(".analytics-drill tbody") || view.text().includes("成本來源不一致")));
    view.find(".analytics-economics summary").click();
    assert.equal(view.requests.filter(r => r.url.includes("mock_reconciliation")).length, 3);
    if (stale) {
      assert.match(view.text(), /成本來源不一致/);
      assert.equal(view.find(".analytics-drill tbody"), null);
      assert.equal(economicCell(view, "服務貢獻", "親帶會員"), "不可計算");
      assert.equal(economicCell(view, "已認列收入", "全體"), "5,800");
      assert.doesNotMatch(view.text(), /156\.665 元|161\.665 元/);
      Object.assign(data, fixtures[finance.key].revised);
      view.button("重新核對成本").click();
      await until(() => view.text().includes("161.665 元"));
      guidedDrill(view).click();
      await until(() => view.find(".analytics-drill tbody"));
      assert.match(view.find(".analytics-drill").textContent, /323\.33 \/ 2/);
      assert.equal(economicCell(view, "服務貢獻", "親帶會員"), "3,076.67");
    } else {
      assert.match(view.find(".analytics-drill").textContent, /313\.33 \/ 2.*labor-v7/);
      assert.equal(economicCell(view, "服務貢獻", "親帶會員"), "3,086.67");
    }
  });
}

test("blank dataset version blocks just the affected metric and its drill until refresh", async t => {
  const view = await serviceView(t, finance.key, data => {
    Object.assign(data, data.original);
    data.overview.metrics.find(m => m.id === "service_cost_per_customer").source_version = " ";
    data.records.source_version = " ";
  });
  await until(() => view.find(".analytics-economics table"));
  assert.match(view.text(), /來源版本缺漏/);
  assert.doesNotMatch(view.text(), /156\.665 元/);
  assert.ok(!guidedDrill(view) && !view.button("查看每戶服務成本來源"));
  assert.ok(view.button("查看對帳自動匹配率來源"));
  Object.assign(view.data, fixtures[finance.key].original);
  view.submit();
  await until(() => view.text().includes("156.665 元"));
  guidedDrill(view).click();
  await until(() => view.find(".analytics-drill tbody"));
  assert.match(view.find(".analytics-drill").textContent, /313\.33 \/ 2/);
});

test("blank dataset version on records alone is rejected and can be retried", async t => {
  const view = await serviceView(t, finance.key, data => {
    Object.assign(data, data.original);
    data.records.source_version = " ";
  });
  await until(() => view.find(".analytics-economics table"));
  guidedDrill(view).click();
  await until(() => view.find('.analytics-drill [role="alert"]'));
  assert.match(view.find(".analytics-drill").textContent, /來源版本/);
  assert.equal(view.find(".analytics-drill tbody"), null);
  view.data.records = fixtures[finance.key].original.records;
  view.find('.analytics-drill [role="alert"] button').click();
  await until(() => view.find(".analytics-drill tbody"));
  assert.match(view.find(".analytics-drill").textContent, /313\.33 \/ 2/);
});

test("cost snapshot: matching IDs from different modules or resources do not conflict", async t => {
  const view = await serviceView(t, finance.key, data => {
    Object.assign(data, data.otherVersion);
    const refs = data.records.records[0].sources;
    const labor = refs.find(ref => ref.id === "labor-log-1");
    refs.push({ ...labor, resource: "service", version: "service-v1" },
      { ...labor, module: "OTHER", resource: labor.resource, version: "other-v2" });
  });
  await until(() => view.find(".analytics-economics table"));
  guidedDrill(view).click();
  await until(() => view.find(".analytics-drill tbody"));
  assert.match(view.find(".analytics-drill").textContent, /labor-v7.*service-v1.*other-v2/);
  assert.equal(economicCell(view, "服務貢獻", "親帶會員"), "3,086.67");
});
