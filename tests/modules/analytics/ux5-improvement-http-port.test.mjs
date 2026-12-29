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
        import {authorizedFetch} from "./shell/runtime";
        import {createImprovementHttpPort} from "./features/analytics/AnalyticsImprovementHttpPort";
        const root = createRoot(document.querySelector("#root"));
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
async function mount(t, { targetState = { expected_version: 7 }, preview, submit, handoff, filters } = {}) {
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
    start: "2026-12-01", end: "2027-01-01", as_of: "2026-12-31T16:00:00.123456Z", record_id: "r1", ...filters };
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
    } : { ...base, handoff, can_view_economics: false, metrics: [{ ...summary, ...state, state: "segmented", id: selection.metric,
      unit: "ratio", title: "轉換率", source: "指派", formula: "成功 / 指派", denominator_label: "指派",
      groups: [{ ...summary, key: selection.group }] }] });
  };
  t.after(() => {
    window.close();
    assert.ok(reads.every(([url, method]) => method === "GET" && url.startsWith("/api/v1/analytics/metrics")));
  });
  window.eval(script);
  await until(() => button("套用"));
  edit('[aria-describedby="analytics-range"]', selection.start);
  edit('form label:nth-child(3) input', selection.end);
  await click("套用");
  if (filters) {
    await until(() => find('[name="source_filter"]'));
    for (const [name, value] of Object.entries(filters)) edit('[name="' + name + '_filter"]', value);
    await click("套用來源篩選");
  }
  await click("查看分層來源");
  await until(() => find(".analytics-drill tbody"));
  await click("提出改善");
  const form = () => find('form[aria-label="改善提案"]');
  await until(form);
  for (const [name, value] of Object.entries(fields)) edit('[name="'+name+'"]', value);
  await delay(10);
  return { window, button, click, form, snapshot, posts };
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

test("只用同源 POST 與 shell 認證，排除額外身分及承接欄位", async t => {
  const { window, snapshot, posts } = await mount(t, { targetState: { expected_version: 0 } });
  const context = { tenant_id: "other", actor_id: "other", roles: ["sales_supervisor"], ports: {} };
  const filters = { source: "S03", service: "online_model", rule_version: "S03@2.1" };
  const selection = { ...snapshot.selection, ...filters, ...context };
  const request = { ...fields, module: "M10", fingerprint: snapshot.fingerprint,
    expected_version: 0, idempotency_key: "synthetic-key", selection: { ...snapshot.selection, ...filters } };
  await window.port.preview(selection);
  await window.port.submit({ ...request, selection, ...context });
  await assert.rejects(window.port.submit({ ...request, expected_version: 7 }), { status: 409 });
  assert.deepEqual(posts.map(p => p.url), [PREVIEW, SUBMIT]);
  assert.deepEqual(posts.map(p => JSON.parse(p.body)), [request.selection, request]);
  for (const post of posts) {
    assert.equal(post.mode, "same-origin");
    assert.equal(post.credentials, "same-origin");
    assert.equal(post.redirect, "error");
    assert.ok(post.signal);
    const key = post.headers.get("Idempotency-Key");
    if (post.url === SUBMIT) assert.equal(key, request.idempotency_key);
    else assert.match(key, /^[a-f0-9-]{36}$/);
    const expectedHeaders = {
      "idempotency-key": key,
      accept: "application/json", authorization: "synthetic-supervisor", "content-type": "application/json",
    };
    if (post.url === SUBMIT) expectedHeaders["if-match"] = '"0"';
    assert.deepEqual(Object.fromEntries(post.headers), expectedHeaders);
  }
});

for (const expected_version of [undefined, -1, 1.5, true, "7", 2 ** 53]) {
  test("無可信目標版本維持草稿 " + JSON.stringify(expected_version), async t => {
    const { form, button, posts } = await mount(t, { targetState: expected_version === undefined ? null : { expected_version } });
    assert.match(form().textContent, /未接通/);
    assert.equal(button("核對改善來源"), undefined);
    assert.equal(button("送出改善提案"), undefined);
    assert.equal(posts.length, 0);
  });
}

for (const action of ["preview", "submit"]) {
  for (const status of [401, 403, 409, 412, 400, 422]) {
    test(action + " HTTP " + status, async t => {
      const { form, click, button, posts } = await mount(t, { [action]: () => new Response("", { status }) });
      await click("核對改善來源");
      if (action === "submit") await click("送出改善提案");
      const editable = status === 400 || status === 422;
      const message = editable ? (action === "submit" ? "驗證未通過" : "無法核對來源")
        : status === 401 || status === 403 ? "權限不足" : "版本或來源不一致";
      await until(() => form().textContent.includes(message));
      assert.equal(form().elements.problem.readOnly, !editable);
      assert.equal(Boolean(button("核對改善來源")), editable);
      assert.equal(button("送出改善提案"), undefined);
      assert.equal(posts.length, action === "submit" ? 2 : 1);
    });
  }
}

test("預覽來源版本不符時停止提交", async t => {
  const { form, click, button, posts } = await mount(t, {
    preview: source => Response.json({ ...source, source_version: "changed" }),
  });
  await click("核對改善來源");
  await until(() => form().textContent.includes("版本或來源不一致"));
  assert.equal(button("送出改善提案"), undefined);
  assert.deepEqual(posts.map(p => p.url), [PREVIEW]);
});

const disconnected = () => Response.json({ state: "not_connected", work_id: null });
test("首次提交未接通可修正草稿", async t => {
  const { click, form, button } = await mount(t, { submit: disconnected });
  await click("核對改善來源");
  await click("送出改善提案");
  await until(() => form().textContent.includes("未接通"));
  assert.ok(button("核對改善來源"));
  assert.equal(form().elements.measure.readOnly, false);
});

for (const [reason, response] of [
  ["逾時", () => { throw new DOMException("timeout", "TimeoutError"); }],
  ["伺服器錯誤", () => new Response("", { status: 503 })],
  ["無效 JSON", () => new Response("{")],
  ["非同步接受", () => Response.json({ state: "confirmed", work_id: "invalid" }, { status: 202 })],
  ["缺編號", () => Response.json({ state: "confirmed" })],
  ["空白編號", () => Response.json({ state: "confirmed", work_id: " " })],
  ["編號型別錯誤", () => Response.json({ state: "confirmed", work_id: 1 })],
  ["未知", () => Response.json({ state: "unknown", work_id: null })],
]) {
  test(reason + " 保留完整原請求，查回暫未接通後仍用同鍵", async t => {
    const replies = [response, disconnected, confirmed];
    const { click, form, posts, button } = await mount(t, { submit: () => replies.shift()() });
    await click("核對改善來源");
    await click("送出改善提案");
    for (const count of [2, 3]) {
      await until(() => button("以原提案查回並續辦"));
      assert.match(form().textContent, /結果未知/);
      assert.doesNotMatch(form().textContent, /已確認改善工作/);
      assert.equal(form().elements.problem.readOnly, true);
      assert.equal(posts.length, count);
      await click("以原提案查回並續辦");
    }
    await until(() => form().textContent.includes("已確認改善工作 work-1"));
    assert.deepEqual(posts.map(p => p.url), [PREVIEW, SUBMIT, SUBMIT, SUBMIT]);
    assert.ok(JSON.parse(posts[1].body).idempotency_key);
    assert.equal(posts[2].body, posts[1].body);
    assert.deepEqual(posts.map(p => p.headers.get("Analytics-Lookup-Only")), [null, null, "true", "true"]);
    assert.equal(posts[3].body, posts[1].body);
  });
}

test("只注入宿主 fetcher，使用授權版本與三項來源篩選核對並送出", async t => {
  const filters = { source: "S03", service: "online_model", rule_version: "S03@2.1" };
  const { window, click, form, snapshot, posts } = await mount(t, {
    targetState: null, handoff: { improvement_version: 4, data_gap_version: null, works: [] }, filters,
  });
  assert.equal(window.port, undefined);
  await click("核對改善來源");
  await click("送出改善提案");
  await until(() => form().textContent.includes("已確認改善工作 work-1"));
  assert.deepEqual(posts.map(p => p.url), [PREVIEW, SUBMIT]);
  assert.deepEqual(JSON.parse(posts[0].body), snapshot.selection);
  const body = JSON.parse(posts[1].body);
  assert.deepEqual(body.selection, snapshot.selection);
  assert.equal(body.expected_version, 4);
});
