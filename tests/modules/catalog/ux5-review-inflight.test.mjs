import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");

// Keep the component and its renderer on the same React instance, without a test server.
const fixture = fileURLToPath(new URL("src/catalog-fixture.js", admin));
async function bundle(entry) {
  const [result] = await build({
    root: fileURLToPath(admin), logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [{
      name: "catalog-fixture",
      resolveId(id) { if (id === fixture) return id; },
      load(id) {
        if (id === fixture) return `
          import { createElement } from "react";
          import { flushSync } from "react-dom";
          import { createRoot } from "react-dom/client";
          import { CatalogWorkbench } from "./features/catalog/CatalogWorkbench";
          const root = createRoot(document.getElementById("root"));
          window.render = props => flushSync(() => root.render(createElement(CatalogWorkbench, props)));
          window.unmount = () => root.unmount();
        `;
      },
    }],
    build: { write: false, sourcemap: false, lib: { entry, formats: ["iife"], name: "Admin" } },
  });
  return result.output.find(item => item.type === "chunk").code;
}

const component = await bundle(fixture);
const app = await bundle("src/main.tsx");
const at = "2026-12-12T02:20:00Z";
const sources = ["legal_entity", "pool", "agent", "portfolio", "risk_snapshot", "performance_snapshot"];
const model = {
  id: "00000000-0000-0000-0000-000000000001", tenant_id: "00000000-0000-0000-0000-000000000010",
  version: 3, created_at: at, updated_at: at, snapshot_version: 2, portfolio_ref: "model-a",
  portfolio_name: "合成模型甲", strategy_category: "平衡", market: "TW", agent_ref: "agent-a",
  pool_ref: "pool-a", pool_legal_entity_name: "合成投資公司", source_occurred_at: at,
  risk_level: "moderate", risk_as_of: at, performance_as_of: at, performance_verified: true,
  performance_period_start: "2026-12-01T00:00:00Z", performance_period_end: at, performance_return_bps: 375,
  description_version: "v2", risk_disclosure_version: "v1", published_listing_version: null,
  source_snapshot_sha256: "a".repeat(64), client_description: "合成說明", reviews: [],
  source_refs: Object.fromEntries(sources.map(kind => [kind, { system: "pantheon", external_id: "demo-" + kind, kind }])),
  integrity_codes: [], listing_state: "pending_compliance",
  allowed_actions: ["compliance_approved", "request_changes", "pause"],
};
const other = { ...model, id: "00000000-0000-0000-0000-000000000002",
  portfolio_ref: "model-b", portfolio_name: "合成模型乙" };

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

function page(t) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=reviewer#/catalog",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const actions = (index = 0) => window.document.querySelectorAll(".catalog-actions")[index];
  const button = (label, index) => [...actions(index).querySelectorAll("button")].find(b => b.textContent === label);
  return { window, actions, button };
}

async function choose(action) {
  assert.ok(!action.disabled);
  action.click();
  await delay(0);
  const confirm = action.ownerDocument.querySelector('[aria-labelledby="catalog-review-title"] button.primary');
  assert.equal(confirm?.textContent, action.textContent === "評估暫停影響" ? "確認限制範圍" : "確認" + action.textContent);
  // A correction has to say what to change.
  const note = confirm.closest("section").querySelector('textarea[name="note"]');
  if (action.textContent === "退回修正" && !note.value) {
    const { HTMLTextAreaElement, Event } = action.ownerDocument.defaultView;
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(note, "補上風險說明");
    note.dispatchEvent(new Event("input", { bubbles: true }));
    await delay(0);
  }
  return confirm;
}

async function submit(action) {
  const confirm = await choose(action);
  confirm.click();
}

function mount(t, onReview, records = [model]) {
  const ui = page(t);
  ui.window.eval(component);
  const render = state => ui.window.render({ state, onReview, onReload() {} });
  render({ kind: "ready", value: records });
  return { ...ui, render };
}

test("same-turn double click calls the real workbench onReview once until settlement", async t => {
  const pending = Promise.withResolvers();
  const calls = [];
  const { button, actions } = mount(t, (record, action) => {
    calls.push([record.id, action]);
    return pending.promise;
  });
  const approve = button("核定此版本");
  const confirm = await choose(approve);
  confirm.click();
  confirm.click();
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0], [model.id, "compliance_approved"]);
  await until(() => approve.disabled);
  assert.match(actions().querySelector('[role="status"]').textContent, /處理中/);
  approve.click();
  assert.equal(calls.length, 1);
  pending.resolve();
  await until(() => !approve.disabled);
  assert.ok(!actions().querySelector('[role="status"]'));
});

test("an immediate conflicting click cannot reenter and a second record can finish independently", async t => {
  const first = Promise.withResolvers();
  const second = Promise.withResolvers();
  const calls = [];
  const { button, actions, render } = mount(t, (record, action) => {
    calls.push([record.id, action]);
    // Reenter before the first callback has even returned its promise.
    if (calls.length === 1) button("退回修正").click();
    return record.id === model.id ? first.promise : second.promise;
  }, [model, other]);
  await submit(button("核定此版本"));
  button("評估暫停影響").click();
  assert.deepEqual(calls, [[model.id, "compliance_approved"]]);
  await until(() => actions().querySelectorAll("button:disabled").length === 3);
  assert.ok(!actions().ownerDocument.querySelector("#catalog-review-title"));
  assert.equal(actions(1).querySelectorAll("button:disabled").length, 0);
  await submit(button("退回修正", 1));
  await until(() => actions(1).querySelectorAll("button:disabled").length === 3);
  render({ kind: "ready", value: [other, { ...model, version: 4 }] });
  second.resolve();
  await until(() => !button("退回修正").disabled);
  assert.ok(button("退回修正", 1).disabled);
  button("退回修正", 1).click();
  first.resolve();
  await until(() => !button("退回修正", 1).disabled);
  assert.deepEqual(calls, [[model.id, "compliance_approved"], [other.id, "request_changes"]]);
});

test("rejected callbacks and synchronous throws release the row without claiming approval", async t => {
  const pending = Promise.withResolvers();
  let calls = 0;
  const { actions, button, window, render } = mount(t, () => {
    if (++calls === 1) return pending.promise;
    throw new Error("synthetic callback failure");
  });
  await submit(button("核定此版本"));
  await until(() => button("退回修正").disabled);
  pending.reject(new Error("synthetic callback failure"));
  await until(() => actions().querySelector('[role="alert"]'));
  assert.ok(!actions().querySelector("button:disabled"));
  assert.match(actions().textContent, /無法確認/);
  await submit(button("退回修正"));
  await until(() => actions().querySelector('[role="alert"]'));
  assert.equal(calls, 2);
  assert.ok(!actions().querySelector("button:disabled"));
  assert.doesNotMatch(window.document.body.textContent, /已核准|處理中|synthetic callback failure/);
  render({ kind: "ready", value: [{ ...model, allowed_actions: ["pause"] }] });
  assert.doesNotMatch(actions().textContent, /無法確認/);
  assert.ok(!button("核定此版本"));
  assert.ok(!button("評估暫停影響").disabled);
  render({ kind: "ready", value: [{ ...model, version: 4 }] });
  assert.doesNotMatch(actions().textContent, /無法確認/);
  assert.ok(!button("退回修正").disabled);
});

test("a reload, revoked actions and denied access take precedence over a late settlement", async t => {
  const pending = Promise.withResolvers();
  let calls = 0;
  const { button, actions, render, window } = mount(t, () => { calls++; return pending.promise; });
  const old = button("核定此版本");
  await submit(old);
  render({ kind: "loading" });
  assert.ok(!actions());
  render({ kind: "ready", value: [{ ...model, allowed_actions: ["request_changes"] }] });
  assert.ok(!button("核定此版本"));
  assert.ok(button("退回修正").disabled);
  render({ kind: "ready", value: [{ ...model, allowed_actions: [] }] });
  assert.equal(actions().textContent, "");
  old.click();
  render({ kind: "denied", correlationId: "request-403" });
  pending.resolve();
  await delay(0);
  assert.equal(calls, 1);
  assert.match(window.document.body.textContent, /沒有此型錄工作區權限.*request-403/);
  assert.doesNotMatch(window.document.body.textContent, /合成模型甲|已核准|處理中/);
  assert.ok(!window.document.querySelector("button"));
});

test("unmount isolates a new workbench from the old callback's late rejection", async t => {
  const old = Promise.withResolvers();
  const current = Promise.withResolvers();
  let calls = 0;
  const { button, actions, window, render } = mount(t, () => ++calls === 1 ? old.promise : current.promise);
  await submit(button("核定此版本"));
  await until(() => button("退回修正").disabled);
  window.unmount();
  window.eval(component);
  render({ kind: "ready", value: [model] });
  await submit(button("退回修正"));
  await until(() => button("退回修正").disabled);
  old.reject(new Error("old request"));
  await delay(0);
  assert.equal(calls, 2);
  assert.ok(button("核定此版本").disabled);
  assert.ok(!actions().querySelector('[role="alert"]'));
  current.resolve();
  await until(() => !button("退回修正").disabled);
  assert.doesNotMatch(window.document.body.textContent, /已核准|處理中|無法確認/);
});

const listPath = "/api/v1/catalog/portfolios";
const reviewPath = `${listPath}/${model.id}/reviews`;
const assetPath = "/internal/platform/world/assets";
const listResponse = (...items) => Response.json({ items, as_of: at, next_cursor: null });

async function mountApp(t, respond) {
  const ui = page(t);
  const { window } = ui;
  const actor = { key: "reviewer", roles: ["compliance_reviewer"], actor_type: "human", actor_id: "reviewer",
    group: "合成", label: "合成法遵", authorization: "synthetic-reviewer" };
  const alternate = { ...actor, key: "alternate", actor_id: "alternate", label: "合成法遵乙", authorization: "synthetic-alternate" };
  const requests = [];
  window.prompt = () => { requests.push({ url: "unexpected prompt" }); return null; };
  window.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M05", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor, alternate] });
    const request = { url, method: init.method ?? "GET", headers: init.headers, body: init.body };
    requests.push(request);
    return respond(request);
  };
  window.eval(app);
  await until(() => ui.actions()?.querySelector("button"));
  return { ...ui, requests, screen: () => window.document.querySelector(".screen") };
}

async function editReason(screen, value) {
  const field = screen().querySelector('input[name="reason_code"]');
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, value);
  field.dispatchEvent(new field.ownerDocument.defaultView.Event("input", { bubbles: true }));
  await delay(0);
}

test("App holds the row across evidence upload and HTTP review, then shows the rejection", async t => {
  const upload = Promise.withResolvers();
  const review = Promise.withResolvers();
  const { button, actions, requests, screen } = await mountApp(t, ({ url }) => {
    if (url === listPath) return listResponse(model);
    if (url === assetPath) return upload.promise.then(() => Response.json({ asset_id: "proof-a" }));
    if (url === reviewPath) return review.promise;
    assert.fail(url);
  });
  const approve = button("核定此版本");
  const confirm = await choose(approve);
  await editReason(screen, "  check_source  ");
  confirm.click();
  await until(() => requests.some(r => r.url === assetPath));
  await delay(0);
  const busyDuringUpload = approve.disabled;
  upload.resolve();
  await until(() => requests.some(r => r.url === reviewPath));
  approve.click();
  await delay(0);
  assert.equal(requests.filter(r => r.url === reviewPath).length, 1);
  assert.ok(busyDuringUpload && approve.disabled);
  assert.match(actions().textContent, /處理中/);
  assert.deepEqual(requests.map(r => [r.method, r.url]), [
    ["GET", listPath], ["POST", assetPath], ["POST", reviewPath],
  ]);
  const [, evidence, command] = requests;
  assert.deepEqual(JSON.parse(evidence.body), {
    label: "catalog compliance_approved model-a", classification: "research_confidential",
  });
  assert.ok(command.headers.get("Authorization") === "synthetic-reviewer");
  assert.equal(command.headers.get("If-Match"), '"3"');
  assert.match(command.headers.get("Idempotency-Key"), /^review_portfolio_catalog:[a-f0-9-]+$/);
  assert.deepEqual(JSON.parse(command.body), {
    action: "compliance_approved", reason_code: "check_source", evidence_ref: "proof-a",
  });
  review.resolve(Response.json({ status: 409, code: "catalog_source_version_stale", detail: "來源已變更",
    correlation_id: "request-409", retryable: false }, { status: 409 }));
  await until(() => screen().querySelector(".action-error") && !approve.disabled && !actions().textContent.includes("處理中"));
  assert.match(screen().textContent, /來源已變更.*request-409/);
  assert.match(screen().textContent, /待法遵核准/);
  assert.doesNotMatch(screen().textContent, /已核准|處理中/);
  screen().querySelector(".catalog-header button").click();
  await until(() => requests.length === 4 && actions()?.querySelector("button"));
  assert.deepEqual([requests.at(-1).method, requests.at(-1).url], ["GET", listPath]);
  assert.doesNotMatch(screen().textContent, /已核准|處理中/);
});

test("App can review a second record and reload without unlocking the first or restoring revoked actions", async t => {
  const first = Promise.withResolvers();
  const secondPath = `${listPath}/${other.id}/reviews`;
  const returned = { ...other, version: 4, listing_state: "changes_requested", allowed_actions: [] };
  let reads = 0;
  let uploads = 0;
  const { button, actions, requests, screen } = await mountApp(t, ({ url }) => {
    if (url === listPath) return ++reads === 1 ? listResponse(model, other)
      : listResponse(returned, { ...model, allowed_actions: ["request_changes"] });
    if (url === assetPath) return Response.json({ asset_id: "proof-" + ++uploads });
    if (url === reviewPath) return first.promise;
    if (url === secondPath) return Response.json(returned, { headers: { ETag: '"4"' } });
    assert.fail(url);
  });
  await submit(button("核定此版本"));
  await until(() => requests.some(r => r.url === reviewPath));
  await submit(button("退回修正", 1));
  await until(() => reads === 2 && screen().textContent.includes("已退修"));
  assert.ok(!button("核定此版本", 1));
  assert.ok(button("退回修正", 1).disabled);
  assert.equal(actions().textContent, "");
  button("退回修正", 1).click();
  first.resolve(Response.json({ status: 409, code: "catalog_source_version_stale", detail: "來源已變更",
    correlation_id: "request-409", retryable: false }, { status: 409 }));
  await until(() => actions(1).textContent.includes("核對原筆"));
  assert.ok(button("退回修正", 1).disabled);
  assert.ok(!screen().querySelector(".action-error"));
  assert.ok(!button("核定此版本", 1));
  assert.doesNotMatch(screen().textContent, /已核准|處理中/);
  assert.deepEqual(requests.map(r => r.url), [listPath, assetPath, reviewPath, assetPath, secondPath, listPath]);
  assert.equal(JSON.parse(requests[4].body).action, "request_changes");
  assert.notEqual(requests[2].headers.get("Idempotency-Key"), requests[4].headers.get("Idempotency-Key"));
});

test("App cancellation and failed evidence upload never send a review", async t => {
  const { button, requests, screen, window } = await mountApp(t, ({ url }) => {
    if (url === listPath) return listResponse(model);
    if (url === assetPath) return new Response(null, { status: 503 });
    assert.fail(url);
  });
  let prompts = 0;
  window.prompt = () => { prompts++; return null; };
  await choose(button("核定此版本"));
  screen().querySelector("#catalog-review-title").parentElement.querySelector("footer button").click();
  await delay(0);
  await until(() => !button("退回修正").disabled);
  assert.equal(requests.length, 1);
  await submit(button("退回修正"));
  await until(() => screen().querySelector(".action-error") && button("核定此版本").disabled && !screen().textContent.includes("處理中"));
  assert.equal(prompts, 0);
  assert.deepEqual(requests.map(r => r.url), [listPath, assetPath]);
  assert.match(screen().textContent, /EVIDENCE_UPLOAD_FAILED_503/);
  assert.doesNotMatch(screen().textContent, /已核准|已退修|處理中/);
});

test("App double click sends one command and waits for the reloaded listing before showing approval", async t => {
  const upload = Promise.withResolvers();
  const reload = Promise.withResolvers();
  const approved = { ...model, version: 4, listing_state: "approved", published_listing_version: 2,
    allowed_actions: ["request_changes", "pause"] };
  let reads = 0;
  const { button, requests, screen } = await mountApp(t, ({ url }) => {
    if (url === listPath) return ++reads === 1 ? listResponse(model) : reload.promise;
    if (url === assetPath) return upload.promise.then(() => Response.json({ asset_id: "proof-a" }));
    if (url === reviewPath) return Response.json(approved, { headers: { ETag: '"4"' } });
    assert.fail(url);
  });
  const approve = button("核定此版本");
  const confirm = await choose(approve);
  confirm.click();
  confirm.click();
  button("退回修正").click();
  await until(() => approve.disabled);
  button("退回修正").click();
  assert.deepEqual(requests.map(r => r.url), [listPath, assetPath]);
  upload.resolve();
  await until(() => reads === 2 && screen().textContent.includes("載入模型"));
  assert.doesNotMatch(screen().textContent, /已核准/);
  assert.deepEqual(requests.map(r => r.url), [listPath, assetPath, reviewPath, listPath]);
  reload.resolve(listResponse(approved));
  await until(() => screen().textContent.includes("已核准上架"));
  assert.ok(!button("核定此版本"));
  assert.ok(!button("退回修正").disabled);
  assert.equal(requests.length, 4);
});

test("App failed reload after review offers a read retry and never presents approval from the POST", async t => {
  let reads = 0;
  const { button, actions, requests, screen } = await mountApp(t, ({ url }) => {
    if (url === listPath) {
      if (++reads === 1) return listResponse(model);
      const status = reads === 2 ? 503 : 403;
      return Response.json({ status, code: "catalog_read_failed", detail: "無法讀取",
        correlation_id: "read-" + status, retryable: status === 503 }, { status });
    }
    if (url === assetPath) return Response.json({ asset_id: "proof-a" });
    if (url === reviewPath) return Response.json({ ...model, version: 4, listing_state: "approved",
      published_listing_version: 2, allowed_actions: ["request_changes", "pause"] });
    assert.fail(url);
  });
  await submit(button("核定此版本"));
  await until(() => screen().textContent.includes("型錄讀取失敗"));
  assert.ok(!actions());
  assert.doesNotMatch(screen().textContent, /已核准|處理中/);
  screen().querySelector('[role="alert"] button').click();
  await until(() => screen().textContent.includes("read-403"));
  assert.doesNotMatch(screen().textContent, /合成模型甲|已核准|處理中/);
  assert.ok(!actions());
  assert.deepEqual(requests.map(r => r.url), [listPath, assetPath, reviewPath, listPath, listPath]);
  assert.equal(requests.at(-1).method, "GET");
});

test("App keeps a stale review locked during the 412 detail read and reloads without resubmitting", async t => {
  const detailPath = `${listPath}/${model.id}`;
  const detail = Promise.withResolvers();
  const paused = { ...model, version: 4, listing_state: "paused", allowed_actions: [] };
  let reads = 0;
  const { actions, button, requests, screen } = await mountApp(t, ({ url }) => {
    if (url === listPath) return listResponse(++reads === 1 ? model : paused);
    if (url === assetPath) return Response.json({ asset_id: "proof-a" });
    if (url === reviewPath) return Response.json({ status: 412, code: "stale_version", current_version: 4,
      detail: "版本已更新", correlation_id: "request-412", retryable: false }, { status: 412 });
    if (url === detailPath) return detail.promise;
    assert.fail(url);
  });
  await submit(button("核定此版本"));
  await until(() => requests.some(r => r.url === detailPath));
  button("退回修正").click();
  await delay(0);
  assert.equal(requests.filter(r => r.url === reviewPath).length, 1);
  assert.equal(actions().querySelectorAll("button:disabled").length, 3);
  assert.match(actions().textContent, /處理中/);
  detail.resolve(Response.json(paused, { headers: { ETag: '"4"' } }));
  await until(() => screen().querySelector('[data-state="changed"]'));
  assert.match(screen().textContent, /v3.*v4/);
  assert.ok(!actions());
  const reload = [...screen().querySelectorAll("button")].find(b => b.textContent === "重新載入並核對新版");
  reload.click();
  await until(() => screen().textContent.includes("已暫停"));
  assert.equal(actions().textContent, "");
  assert.doesNotMatch(screen().textContent, /已核准|處理中/);
  assert.deepEqual(requests.map(r => [r.method, r.url]), [
    ["GET", listPath], ["POST", assetPath], ["POST", reviewPath], ["GET", detailPath], ["GET", listPath],
  ]);
});

test("App manual reload keeps a pending review locked when the same actions return", async t => {
  const review = Promise.withResolvers();
  const reload = Promise.withResolvers();
  let reads = 0;
  const { actions, button, requests, screen } = await mountApp(t, ({ url }) => {
    if (url === listPath) return ++reads === 2 ? reload.promise : listResponse(model);
    if (url === assetPath) return Response.json({ asset_id: "proof-a" });
    if (url === reviewPath) return review.promise;
    assert.fail(url);
  });
  const confirm = await choose(button("核定此版本"));
  confirm.click();
  await until(() => requests.some(r => r.url === reviewPath));
  screen().querySelector(".catalog-header button").click();
  await until(() => reads === 2 && !actions());
  reload.resolve(listResponse(model));
  await until(() => actions()?.querySelector("button"));
  button("退回修正").click();
  await delay(0);
  assert.equal(requests.filter(r => r.url === reviewPath).length, 1);
  assert.equal(actions().querySelectorAll("button:disabled").length, 3);
  assert.match(actions().textContent, /處理中/);

  review.reject(new TypeError("synthetic network failure"));
  await until(() => actions().textContent.includes("核對原筆"));
  assert.equal(actions().querySelectorAll("button:disabled").length, 3);
  assert.ok(!screen().querySelector(".action-error"));
  assert.match(screen().textContent, /待法遵核准/);
  assert.doesNotMatch(screen().textContent, /已核准|已退修|處理中/);
  assert.deepEqual(requests.map(r => [r.method, r.url]), [
    ["GET", listPath], ["POST", assetPath], ["POST", reviewPath], ["GET", listPath],
  ]);
  confirm.click();
  screen().querySelector(".catalog-header button").click();
  await until(() => reads === 3 && actions()?.querySelector("button"));
  assert.ok(!screen().querySelector("#catalog-review-title"));
  assert.deepEqual(requests.slice(4).map(r => [r.method, r.url]), [["GET", listPath]]);
});

test("App cancels before prompts, attachment or command and preserves the existing pause impact check", async t => {
  const live = { ...model, listing_state: "approved", published_listing_version: model.snapshot_version,
    allowed_actions: ["request_changes", "pause"] };
  const { button, window, screen, requests } = await mountApp(t, ({ url }) => url === listPath ? listResponse(live)
    : Response.json({ status: 403, code: "forbidden", correlation_id: "impact-403" }, { status: 403 }));
  const impacts = [];
  let prompts = 0;
  window.prompt = () => { prompts++; return "pause"; };
  window.confirm = text => { impacts.push(text); return false; };
  const stale = await choose(button("評估暫停影響"));
  screen().querySelector('[aria-labelledby="catalog-review-title"] footer button').click();
  stale.click();
  await delay(0);
  assert.equal(impacts.length, 0);
  assert.equal(prompts, 0);
  assert.ok(!screen().querySelector("#catalog-review-title"));
  await choose(button("評估暫停影響"));
  assert.match(screen().querySelector("#catalog-review-title").parentElement.textContent,
    /model-a[\s\S]*審查版本v3[\s\S]*立即生效/);
  assert.equal(impacts.length, 0);
  assert.equal(prompts, 0);
  // Opening the pause reads its impact. Nothing is written until the scope is confirmed.
  assert.ok(requests.every(r => r.method === "GET"));
  assert.equal(requests.filter(r => r.url.includes("/service-impact?")).length, 2);
});

test("App isolates confirmation across identity switches, even with identical authorized rows", async t => {
  const { button, window, screen, requests } = await mountApp(t, ({ url }) => {
    if (url === listPath) return listResponse(model);
    if (url === assetPath) return Response.json({ asset_id: "proof-b" });
    if (url === reviewPath) return Response.json({ ...model, version: 4 });
    assert.fail(url);
  });
  let prompts = 0;
  window.prompt = () => { prompts++; return "check_source"; };
  const stale = await choose(button("核定此版本"));
  const identity = window.document.querySelector(".identity select");
  identity.value = "alternate";
  identity.dispatchEvent(new window.Event("change", { bubbles: true }));
  await until(() => requests.length === 2 && screen().querySelector(".catalog-actions button"));
  assert.ok(!screen().querySelector("#catalog-review-title"));
  stale.click();
  const fresh = await choose(button("核定此版本"));
  stale.click();
  assert.equal(prompts, 0);
  assert.deepEqual(requests.map(r => [r.method, r.url]), [["GET", listPath], ["GET", listPath]]);
  fresh.click();
  await until(() => requests.length === 5 && screen().querySelector(".catalog-actions button"));
  assert.equal(prompts, 0);
  assert.ok(requests.slice(1).every(r => r.headers.get("Authorization") === "synthetic-alternate"));
  assert.deepEqual(requests.slice(2).map(r => [r.method, r.url]), [
    ["POST", assetPath], ["POST", reviewPath], ["GET", listPath],
  ]);
});

test("App reload invalidates a chosen action through stale data, denial and read-only recovery", async t => {
  const loading = Promise.withResolvers();
  let reads = 0;
  const { button, screen, window, requests } = await mountApp(t, ({ url }) => {
    assert.equal(url, listPath);
    if (++reads === 2) return loading.promise;
    return listResponse(reads === 1 ? model : { ...model, allowed_actions: [] });
  });
  let prompts = 0;
  window.prompt = () => { prompts++; return "check_source"; };
  const stale = await choose(button("核定此版本"));
  screen().querySelector(".catalog-header button").click();
  stale.click();
  await until(() => reads === 2 && screen().textContent.includes("載入模型"));
  assert.ok(!screen().querySelector("#catalog-review-title"));
  loading.resolve(Response.json({ status: 403, code: "forbidden", correlation_id: "read-403" }, { status: 403 }));
  await until(() => screen().textContent.includes("read-403"));
  assert.doesNotMatch(screen().textContent, /合成模型甲|確認核定此版本/);
  screen().querySelector('[role="alert"] a').click();
  await until(() => reads === 3 && screen().querySelector(".catalog-actions"));
  stale.click();
  assert.equal(prompts, 0);
  assert.ok(!screen().querySelector(".catalog-actions button, #catalog-review-title"));
  assert.deepEqual(requests.map(r => [r.method, r.url]), Array(3).fill(["GET", listPath]));
});

test("App 412 restores only the correction reason and binds the next decision to the reread version", async t => {
  const current = { ...model, version: 4, listing_state: "approved", published_listing_version: 2,
    allowed_actions: ["request_changes", "pause"] };
  const returned = { ...current, version: 5, listing_state: "changes_requested", allowed_actions: [] };
  const commands = [];
  let uploads = 0;
  const { button, screen, window, requests } = await mountApp(t, request => {
    if (request.url === listPath) return listResponse([model, current, returned][commands.length]);
    if (request.url === assetPath) return Response.json({ asset_id: "proof-" + ++uploads });
    if (request.url === listPath + "/" + model.id) return Response.json(current, { headers: { ETag: '"4"' } });
    assert.equal(request.url, reviewPath);
    commands.push(request);
    return commands.length === 1
      ? Response.json({ status: 412, code: "stale_version", current_version: 4 }, { status: 412 })
      : Response.json(returned);
  });
  const prompts = [];
  window.prompt = (_, initial) => { prompts.push(initial); return null; };
  const stale = await choose(button("退回修正"));
  assert.equal(screen().querySelector('input[name="reason_code"]').value, "source_or_description_correction");
  await editReason(screen, "correct_source");
  stale.click();
  const find = text => [...screen().querySelectorAll("button")].find(b => b.textContent === text);
  await until(() => find("比較差異"));
  find("比較差異").click();
  await until(() => find("重新套入仍有效內容"));
  find("重新套入仍有效內容").click();
  await until(() => screen().querySelector(".catalog-actions button") && screen().textContent.includes("已核准上架"));
  assert.ok(!screen().querySelector("#catalog-review-title"));
  const fresh = await choose(button("退回修正"));
  const panel = screen().querySelector('[aria-labelledby="catalog-review-title"]');
  assert.match(panel.textContent, /審查版本v4.*來源快照版本v2/);
  stale.click();
  assert.deepEqual(requests.map(r => r.url), [listPath, assetPath, reviewPath, listPath + "/" + model.id, listPath]);
  assert.equal(panel.querySelector('input[name="reason_code"]').value, "correct_source");
  fresh.click();
  await until(() => screen().textContent.includes("已退修"));
  assert.deepEqual(prompts, []);
  assert.deepEqual(commands.map(command => command.headers.get("If-Match")), ['"3"', '"4"']);
  assert.notEqual(commands[0].headers.get("Idempotency-Key"), commands[1].headers.get("Idempotency-Key"));
  assert.equal(uploads, 2);
  assert.deepEqual(JSON.parse(commands[1].body), {
    action: "request_changes", reason_code: "correct_source", note: "補上風險說明", evidence_ref: "proof-2",
  });
});
