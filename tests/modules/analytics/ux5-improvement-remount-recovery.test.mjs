import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
// Mount the shipped workbench. Only HTTP responses and target state are synthetic.
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), logLevel: "error", configLoader: "native",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  plugins: [{
    name: "workbench-harness",
    resolveId(id) { if (id.endsWith("/harness")) return fileURLToPath(new URL("src/harness.tsx", admin)); },
    load(id) {
      if (id.endsWith("/harness.tsx")) return `
        import {createRoot} from "react-dom/client";
        import {AnalyticsWorkbench} from "./features/analytics/AnalyticsWorkbench";
        import {createImprovementHttpPort} from "./features/analytics/AnalyticsImprovementHttpPort";
        window.port = createImprovementHttpPort(window.fetch, {expected_version: 7});
        const root = createRoot(document.querySelector("#root"));
        window.render = () => root.render(<AnalyticsWorkbench fetcher={window.fetch} improvementPort={window.port}/>);
        window.render();`;
    },
  }],
  build: { write: false, lib: { entry: "harness", formats: ["iife"], name: "Harness" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const fields = {
  owner_id: "00000000-0000-4000-8000-000000000001", problem: "轉換不足", measure: "檢查規則",
  target: "0.750000", observe_from: "2027-01-02", observe_until: "2027-02-01",
};
async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(5);
  }
  assert.fail(String(check));
}
async function mount(t, submit = () => ({ state: "unknown" }), { advanceAsOf = false } = {}) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/#/crm/funnel", runScripts: "outside-only", pretendToBeVisual: true,
  });
  const find = selector => window.document.querySelector(selector);
  const button = label => [...window.document.querySelectorAll("button")].find(b => b.textContent === label);
  const click = async label => {
    await until(() => button(label) && !button(label).disabled).catch(() => assert.fail(label + window.document.body.textContent));
    button(label).click();
    await delay(10);
  };
  function edit(selector, value) {
    const el = find(selector);
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, value);
    el.dispatchEvent(new window.Event("change", { bubbles: true }));
  }
  const selection = { metric: "rule_conversion_rate", group: "S03／A@v1／2／2026-12／一般／活動",
    start: "2026-12-01", end: "2027-01-01", as_of: "2026-12-31T16:00:00.123456Z", record_id: "r1" };
  const evidence = [{ module: "M10", resource: "source_generation", version: "S03@2.1", id: "g1", at: "2026-12-10T00:00:00Z" }];
  const snapshot = { selection, metric_version: "v2", source_version: "m10-source-generation-v1", rule_versions: ["S03@2.1"],
    value: "0.5", numerator: "1", denominator: "2", unit: "ratio", evidence, fingerprint: "a".repeat(64) };
  const state = { can_drill: true, source_version: snapshot.source_version };
  const sent = [], lookups = [], ifMatches = [];
  let now = Date.parse("2026-12-31T16:00:00Z");
  window.fetch = async (url, init) => {
    if (init.method === "POST") {
      if (url === "/api/v1/analytics/improvements/preview") {
        return Response.json({
          ...snapshot,
          value: state.value ?? snapshot.value,
          numerator: state.numerator ?? snapshot.numerator,
          denominator: state.denominator ?? snapshot.denominator,
        });
      }
      assert.equal(url, "/api/v1/analytics/improvements/submit");
      lookups.push(init.headers["Analytics-Lookup-Only"]);
      ifMatches.push(init.headers["If-Match"]);
      sent.push(JSON.parse(init.body));
      const result = await submit();
      return result instanceof Response ? result : Response.json(result);
    }
    if (state.forbidden) return new Response(null, { status: 403 });
    const params = Object.fromEntries(new URL(url, window.location.href).searchParams);
    if (advanceAsOf && !url.includes("/records") && !params.as_of) {
      now += 60_000;
      selection.as_of = new Date(now).toISOString();
    }
    const base = { mode: params.mode, metric_version: "v2", period: { start: params.period_start, end: params.period_end,
      as_of: selection.as_of, timezone: "Asia/Taipei" } };
    const summary = {
      state: "complete",
      value: state.value ?? "0.5",
      numerator: state.numerator ?? "1",
      denominator: state.denominator ?? "2",
      observations: 2, pending: 0, gaps: [],
    };
    return Response.json(url.includes("/records") ? {
      ...base, metric: selection.metric, source_version: state.source_version, gaps: [], total: 2, next_offset: null,
      records: ["r1", "r2"].map((id,i) => ({ id, at: evidence[0].at, group: selection.group, state: "observed",
        numerator: String(i), denominator: "1", sources: evidence.map(ref => ({ ...ref, link: null })) })),
    } : { ...base, can_view_economics: false, metrics: [{ ...summary, ...state, state: "segmented", id: selection.metric,
      unit: "ratio", title: "轉換率", source: "指派", formula: "成功 / 指派", denominator_label: "指派",
      groups: [{ ...summary, key: selection.group }] }] });
  };
  t.after(() => window.close());
  window.AbortSignal = AbortSignal;
  window.eval(script);
  await until(() => button("套用"));
  edit('[aria-describedby="analytics-range"]', selection.start);
  edit('form label:nth-child(3) input', selection.end);
  async function reopen(recordIndex) {
    await click("套用");
    await click("查看分層來源");
    if (recordIndex !== undefined) edit('select[name="record"]', String(recordIndex));
    await click("提出改善");
    await until(form);
  }
  const form = () => find('form[aria-label="改善提案"]');
  await reopen();
  for (const [name, value] of Object.entries(fields)) edit('[name="'+name+'"]', value);
  await delay(10);
  return { window, button, click, find, edit, form, state, snapshot, sent, lookups, ifMatches, reopen };
}

async function send(ui) {
  await ui.click("核對改善來源");
  await ui.click("送出改善提案");
  assert.equal(ui.sent.length, 1);
}

function assertFresh({ form, button, sent }) {
  assert.equal(form().elements.measure.value, "");
  assert.equal(button("以原提案查回並續辦"), undefined);
  assert.equal(button("送出改善提案"), undefined);
  assert.equal(sent.length, 1);
}

test("結果未知後編輯再返回，明示查回的 HTTP 本文及原鍵一致", async t => {
  const ui = await mount(t);
  const { edit, form, snapshot, reopen, sent, click, button } = ui;
  await send(ui);
  edit('[aria-describedby="analytics-range"]', "2026-12-02");
  await until(() => !form());
  edit('[aria-describedby="analytics-range"]', snapshot.selection.start);
  await reopen();
  await until(() => form().textContent.includes("結果未知"));
  assert.match(form().textContent, /結果未知/);
  for (const [name, value] of Object.entries(fields)) {
    assert.equal(form().elements[name].value, value);
    assert.ok(form().elements[name].readOnly);
  }
  assert.equal(button("核對改善來源"), undefined);
  assert.equal(sent.length, 1);
  await click("以原提案查回並續辦");
  assert.ok(sent[0].idempotency_key);
  assert.equal(sent[1].idempotency_key, sent[0].idempotency_key);
  assert.deepEqual(ui.lookups, [undefined, "true"]);
  assert.deepEqual(sent[1], sent[0]);
  await reopen();
  await until(() => button("以原提案查回並續辦"));
  assert.ok(button("以原提案查回並續辦"));
  assert.equal(sent.length, 2);
});

for (const state of ["confirmed", "unknown"]) {
  test("送出中重掛不得重送，延遲完成同步 " + state, async t => {
    const pending = Promise.withResolvers();
    const ui = await mount(t, () => pending.promise);
    await send(ui);
    await ui.reopen();
    assert.match(ui.form().textContent, /送出中/);
    for (const label of ["核對改善來源", "送出改善提案", "以原提案查回並續辦"]) {
      assert.equal(ui.button(label), undefined);
    }
    pending.resolve({ state, work_id: "W-late" });
    await until(() => ui.form().textContent.includes(state === "confirmed" ? "已確認改善工作 W-late" : "結果未知"));
    assert.equal(ui.sent.length, 1);
  });
}

test("來源換版隔離延遲確認，原來源回來可讀取原結果", async t => {
  const pending = Promise.withResolvers();
  const ui = await mount(t, () => pending.promise);
  await send(ui);
  ui.state.source_version = "v3";
  await ui.reopen();
  pending.resolve({ state: "confirmed", work_id: "W-old" });
  await delay(25);
  assertFresh(ui);
  assert.doesNotMatch(ui.form().textContent, /W-old/);
  ui.state.source_version = ui.snapshot.source_version;
  await ui.reopen();
  assert.match(ui.form().textContent, /已確認改善工作 W-old/);
  assert.equal(ui.sent.length, 1);
});

test("403 後舊請求延遲完成不得復活", async t => {
  const pending = Promise.withResolvers();
  const ui = await mount(t, () => pending.promise);
  await send(ui);
  ui.state.forbidden = true;
  await ui.click("套用");
  await until(() => ui.find('[role="alert"]'));
  assert.equal(ui.form(), null);
  pending.resolve({ state: "unknown" });
  ui.state.forbidden = false;
  await ui.reopen();
  assertFresh(ui);
});

test("切換 authorized fetch 即使沿用 port 與來源也不得讀取未知提案", async t => {
  const ui = await mount(t);
  await send(ui);
  ui.window.fetch = ui.window.fetch.bind(ui.window);
  ui.window.render();
  await until(() => !ui.form());
  await ui.reopen();
  assertFresh(ui);
});

test("未送出已核對草稿重掛時清除", async t => {
  const ui = await mount(t);
  await ui.click("核對改善來源");
  await until(() => ui.button("送出改善提案") && !ui.button("送出改善提案").disabled);
  await ui.reopen();
  assert.equal(ui.form().elements.measure.value, "");
  assert.equal(ui.button("送出改善提案"), undefined);
  assert.equal(ui.sent.length, 0);
});

test("未知提案不可在換版來源或未接通表單查回", async t => {
  const ui = await mount(t);
  await send(ui);
  ui.state.source_version = "v3";
  await ui.reopen();
  assertFresh(ui);
  ui.state.source_version = ui.snapshot.source_version;
  ui.window.port = undefined;
  ui.window.render();
  await ui.reopen();
  assertFresh(ui);
  assert.match(ui.form().textContent, /未接通/);
});

test("原鍵查回遭 403 拒絕，重開不能再重播", async t => {
  let first = true;
  const ui = await mount(t, () => {
    if (!first) return new Response(null, { status: 403 });
    first = false;
    return { state: "unknown" };
  });
  await send(ui);
  await ui.reopen();
  await ui.click("以原提案查回並續辦");
  await until(() => ui.form().textContent.includes("權限不足"));
  assert.match(ui.form().textContent, /權限不足/);
  assert.equal(ui.button("以原提案查回並續辦"), undefined);
  await ui.reopen();
  assert.equal(ui.form().elements.measure.value, "");
  assert.equal(ui.button("以原提案查回並續辦"), undefined);
  assert.equal(ui.sent.length, 2);
  assert.deepEqual(ui.sent[1], ui.sent[0]);
});

test("F2 as_of 前進後重開仍找回未知原案與原鍵，切換紀錄亦阻擋重複送件", async t => {
  const ui = await mount(t, () => ({ state: "unknown" }), { advanceAsOf: true });
  await send(ui);
  const originalAsOf = ui.sent[0].selection.as_of;
  await ui.reopen();
  await until(() => ui.form().textContent.includes("結果未知"));
  assert.equal(ui.form().elements.measure.value, fields.measure);
  assert.ok(ui.form().elements.measure.readOnly);
  assert.equal(ui.button("核對改善來源"), undefined);
  assert.equal(ui.button("送出改善提案"), undefined);
  assert.match(ui.form().textContent, new RegExp(originalAsOf.replaceAll(".", "\\.")));
  // Switching to record r2 in the same cohort under a newer as_of still recovers the unresolved r1 attempt.
  await ui.reopen(1);
  await until(() => ui.button("以原提案查回並續辦"));
  assert.equal(ui.button("核對改善來源"), undefined);
  assert.match(ui.form().textContent, /紀錄 r1/);
  await ui.click("以原提案查回並續辦");
  assert.equal(ui.sent.length, 2);
  assert.deepEqual(ui.sent[1], ui.sent[0]);
  assert.equal(ui.sent[1].selection.as_of, originalAsOf);
  assert.deepEqual(ui.lookups, [undefined, "true"]);
  assert.deepEqual(ui.ifMatches, ['"7"', '"7"']);
});

test("F2 as_of 前進時仍依來源換版、身分切換與 403 撤權隔離", async t => {
  const ui = await mount(t, () => ({ state: "unknown" }), { advanceAsOf: true });
  await send(ui);
  ui.state.source_version = "v3";
  await ui.reopen();
  assertFresh(ui);
  ui.state.source_version = ui.snapshot.source_version;
  await ui.reopen();
  await until(() => ui.button("以原提案查回並續辦"));
  ui.state.forbidden = true;
  await ui.click("套用");
  await until(() => ui.find('[role="alert"]'));
  ui.state.forbidden = false;
  await ui.reopen();
  assertFresh(ui);
  for (const [name, value] of Object.entries(fields)) ui.edit('[name="' + name + '"]', value);
  await delay(10);
  await ui.click("核對改善來源");
  await ui.click("送出改善提案");
  assert.equal(ui.sent.length, 2);
  await until(() => ui.form().textContent.includes("結果未知"));
  ui.window.fetch = ui.window.fetch.bind(ui.window);
  ui.window.render();
  await until(() => !ui.form());
  await ui.reopen();
  assert.equal(ui.form().elements.measure.value, "");
  assert.equal(ui.button("以原提案查回並續辦"), undefined);
  assert.equal(ui.button("送出改善提案"), undefined);
  assert.equal(ui.sent.length, 2);
});

test("F7 找回未決原案時保留原快照與對應原值，確認後重開新快照顯示新值", async t => {
  let attempt = 0;
  const ui = await mount(t, () => {
    attempt += 1;
    return attempt === 1 ? { state: "unknown" } : { state: "confirmed", work_id: "imp-f7-1" };
  }, { advanceAsOf: true });
  const originalAsOf = ui.snapshot.selection.as_of;
  const esc = text => text.replaceAll(".", "\\.");
  assert.match(ui.form().textContent, new RegExp(esc(originalAsOf)));
  assert.match(ui.form().textContent, /原值 0\.5 ratio（1 \/ 2）/);

  await send(ui);
  await until(() => ui.form().textContent.includes("結果未知"));

  // Source values change and as_of advances before reopening.
  Object.assign(ui.state, { value: "1", numerator: "2", denominator: "2" });
  await ui.reopen();
  const recoveredAsOf = ui.snapshot.selection.as_of;
  assert.notEqual(recoveredAsOf, originalAsOf);
  await until(() => ui.form().textContent.includes("結果未知"));
  const recoveredText = ui.form().textContent;
  assert.match(recoveredText, new RegExp(esc(originalAsOf)));
  assert.match(recoveredText, /原值 0\.5 ratio（1 \/ 2）/);
  assert.doesNotMatch(recoveredText, /原值 1 ratio（2 \/ 2）/);

  // Lookup uses original payload/headers and keeps original snapshot/value while showing confirmed work.
  await ui.click("以原提案查回並續辦");
  await until(() => ui.form().textContent.includes("imp-f7-1"));
  assert.equal(ui.sent.length, 2);
  assert.deepEqual(ui.sent[1], ui.sent[0]);
  assert.deepEqual(ui.lookups, [undefined, "true"]);
  assert.deepEqual(ui.ifMatches, ['"7"', '"7"']);
  assert.match(ui.form().textContent, new RegExp(esc(originalAsOf)));
  assert.match(ui.form().textContent, /原值 0\.5 ratio（1 \/ 2）/);
  assert.doesNotMatch(ui.form().textContent, /原值 1 ratio（2 \/ 2）/);

  // Reopening under a newer as_of without clicking close renders a fresh editable proposal with new values.
  await ui.reopen();
  const freshAsOf = ui.snapshot.selection.as_of;
  assert.notEqual(freshAsOf, recoveredAsOf);
  assert.equal(ui.form().elements.measure.value, "");
  assert.equal(ui.form().elements.measure.readOnly, false);
  assert.match(ui.form().textContent, new RegExp(esc(freshAsOf)));
  assert.match(ui.form().textContent, /原值 1 ratio（2 \/ 2）/);
});
