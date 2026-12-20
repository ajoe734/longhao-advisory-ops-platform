import { existsSync } from "node:fs";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
// Mount the shipped workbench. Only identity, target state and HTTP responses are synthetic.
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  plugins: [{
    name: "workbench-harness",
    resolveId(id) { if (id.endsWith("/harness")) return fileURLToPath(new URL("src/harness.tsx", admin)); },
    load(id) {
      if (id.endsWith("/harness.tsx")) return `
        import {createRoot} from "react-dom/client";
        import {AnalyticsWorkbench} from "./features/analytics/AnalyticsWorkbench";
        const root = createRoot(document.querySelector("#root"));
        import {authorizedFetch} from "./shell/runtime";
        ${existsSync(new URL("src/features/analytics/AnalyticsImprovementHttpPort.ts", admin))
          ? 'import {createImprovementHttpPort} from "./features/analytics/AnalyticsImprovementHttpPort";'
          : 'const createImprovementHttpPort = () => undefined;'}
        const fetcher = authorizedFetch({authorization: "synthetic-supervisor"});
        window.port = createImprovementHttpPort(fetcher, window.targetState);
        root.render(<AnalyticsWorkbench fetcher={fetcher} improvementPort={window.port}/>);`;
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
async function mount(t, { targetState = { expected_version: 7 }, preview, submit } = {}) {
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
  window.Headers = Headers;
  window.targetState = targetState;
  const posts = [];
  const reads = [];
  window.fetch = async (url, init) => {
    if (init.method === "POST") {
      posts.push({ url, ...init });
      if (url === PREVIEW) return preview ? preview(snapshot) : Response.json(snapshot);
      if (url === SUBMIT) return submit ? submit() : confirmed();
      throw new Error(url);
    }
    reads.push([url, init?.method ?? "GET"]);
    const params = Object.fromEntries(new URL(url, window.location.href).searchParams);
    const base = { mode: params.mode, metric_version: "v2", period: { start: params.period_start, end: params.period_end,
      as_of: selection.as_of, timezone: "Asia/Taipei" } };
    const summary = { state: "complete", value: "0.5", numerator: "1", denominator: "2", observations: 2, pending: 0, gaps: [] };
    return Response.json(url.includes("/records") ? {
      ...base, metric: selection.metric, source_version: state.source_version, gaps: [], total: 2, next_offset: null,
      records: ["r1", "r2"].map((id,i) => ({ id, at: evidence[0].at, group: selection.group, state: "observed",
        numerator: String(i), denominator: "1", sources: evidence.map(ref => ({ ...ref, link: null })) })),
    } : { ...base, can_view_economics: false, metrics: [{ ...summary, ...state, state: "segmented", id: selection.metric,
      unit: "ratio", title: "轉換率", source: "指派", formula: "成功 / 指派", denominator_label: "指派",
      groups: [{ ...summary, key: selection.group }] }] });
  };
  t.after(() => {
    window.close();
    assert.ok(reads.every(([url, method]) => method === "GET" && (url.startsWith("/api/v1/analytics/metrics"))));
  });
  window.eval(script);
  await until(() => button("套用"));
  edit('[aria-describedby="analytics-range"]', selection.start);
  edit('form label:nth-child(3) input', selection.end);
  await click("套用");
  await click("查看分層來源");
  await until(() => find(".analytics-drill tbody"));
  await click("提出改善");
  const form = () => find('form[aria-label="改善提案"]');
  await until(form);
  for (const [name, value] of Object.entries(fields)) edit('[name="'+name+'"]', value);
  await delay(10);
  return { window, button, click, find, edit, form, snapshot, posts };
}

const PREVIEW = "/api/v1/analytics/improvements/preview";
const SUBMIT = "/api/v1/analytics/improvements/submit";
const confirmed = () => Response.json({ state: "confirmed", work_id: "work-1" });

test("正式下鑽核對 Selection，送出 DEV-20 Request 並顯示工作編號", async t => {
  const { click, form, snapshot, posts, button } = await mount(t);
  assert.ok(button("核對改善來源"), form().textContent);
  await click("核對改善來源");
  await click("送出改善提案");
  await until(() => form().textContent.includes("已確認改善工作 work-1"));
  assert.deepEqual(posts.map(p => p.url), [PREVIEW, SUBMIT]);
  assert.deepEqual(JSON.parse(posts[0].body), snapshot.selection);
  const body = JSON.parse(posts[1].body);
  assert.match(body.idempotency_key, /^[A-Za-z0-9._:-]{8,128}$/);
  assert.deepEqual(body, { ...fields, selection: snapshot.selection, module: "M10",
    expected_version: 7, fingerprint: snapshot.fingerprint, idempotency_key: body.idempotency_key });
});
