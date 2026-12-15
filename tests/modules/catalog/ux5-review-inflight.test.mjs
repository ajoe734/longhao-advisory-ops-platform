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
const model = {
  id: "00000000-0000-0000-0000-000000000001", tenant_id: "00000000-0000-0000-0000-000000000010",
  version: 4, created_at: at, updated_at: at, snapshot_version: 2, portfolio_ref: "model-a",
  portfolio_name: "合成模型甲", strategy_category: "平衡", market: "TW", agent_ref: "agent-a",
  pool_ref: "pool-a", pool_legal_entity_name: "合成投資公司", source_occurred_at: at,
  risk_level: "moderate", risk_as_of: at, performance_as_of: at, performance_verified: true,
  performance_period_start: "2026-12-01T00:00:00Z", performance_period_end: at,
  description_version: "v2", risk_disclosure_version: "v1", published_listing_version: null,
  source_snapshot_sha256: "a".repeat(64), client_description: "合成說明", source_refs: {}, reviews: [],
  integrity_codes: [], listing_state: "pending_compliance",
  allowed_actions: ["compliance_approved", "request_changes", "pause"],
};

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
  const { button } = mount(t, (record, action) => {
    calls.push([record.id, action]);
    return pending.promise;
  });
  const approve = button("法遵核准上架");
  approve.click();
  approve.click();
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0], [model.id, "compliance_approved"]);
  pending.resolve();
  await pending.promise;
});

const listPath = "/api/v1/catalog/portfolios";
const reviewPath = `${listPath}/${model.id}/reviews`;
const assetPath = "/internal/platform/world/assets";

async function mountApp(t, respond) {
  const ui = page(t);
  const { window } = ui;
  const actor = { key: "reviewer", roles: ["compliance_reviewer"], actor_id: "reviewer",
    group: "合成", label: "合成法遵", authorization: "synthetic-reviewer" };
  const requests = [];
  window.prompt = () => "  check_source  ";
  window.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M05", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor] });
    const request = { url, method: init.method ?? "GET", headers: init.headers, body: init.body };
    requests.push(request);
    return respond(request);
  };
  window.eval(app);
  await until(() => ui.actions()?.querySelector("button"));
  return { ...ui, requests, screen: () => window.document.querySelector(".screen") };
}

test("App holds the row across evidence upload and HTTP review, then shows the rejection", async t => {
  const upload = Promise.withResolvers();
  const review = Promise.withResolvers();
  const { button, actions, requests, screen } = await mountApp(t, ({ url }) => {
    if (url === listPath) return Response.json({ items: [model], as_of: at, next_cursor: null });
    if (url === assetPath) return upload.promise.then(() => Response.json({ asset_id: "proof-a" }));
    if (url === reviewPath) return review.promise;
    assert.fail(url);
  });
  const approve = button("法遵核准上架");
  approve.click();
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
  assert.equal(command.headers.get("Authorization"), "synthetic-reviewer");
  assert.equal(command.headers.get("If-Match"), '"4"');
  assert.match(command.headers.get("Idempotency-Key"), /^review_portfolio_catalog:[a-f0-9-]+$/);
  assert.deepEqual(JSON.parse(command.body), {
    action: "compliance_approved", reason_code: "check_source", evidence_ref: "proof-a",
  });
  review.resolve(Response.json({ status: 409, code: "catalog_source_version_stale", detail: "來源已變更",
    correlation_id: "request-409", retryable: false }, { status: 409 }));
  await until(() => screen().querySelector(".action-error") && !approve.disabled);
  assert.match(screen().textContent, /來源已變更.*request-409/);
  assert.match(screen().textContent, /待法遵核准/);
  assert.doesNotMatch(screen().textContent, /已核准|處理中/);
});
