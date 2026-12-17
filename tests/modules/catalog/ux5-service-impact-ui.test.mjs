import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const app = bundle.output.find(item => item.type === "chunk").code;
const list = "/api/v1/catalog/portfolios";
const row = {
  id: "00000000-0000-0000-0000-000000000001", tenant_id: "00000000-0000-0000-0000-000000000010",
  version: 7, snapshot_version: 3, portfolio_ref: "model A&乙", portfolio_name: "合成模型甲",
  source_snapshot_sha256: "a".repeat(64), published_listing_version: 2,
  description_version: "copy-21", risk_disclosure_version: "risk-12", integrity_codes: [],
  listing_state: "pending_compliance", allowed_actions: ["compliance_approved", "request_changes"],
};
const service = "00000000-0000-0000-0000-000000000003";
const application = "00000000-0000-0000-0000-000000000004";
const digest = "d".repeat(64);
const empty = { count: 0, items: [] };

function known(record = row) {
  const { tenant_id, portfolio_ref, version, snapshot_version, source_snapshot_sha256, published_listing_version } = record;
  return {
    record_id: record.id, tenant_id, portfolio_ref, version, snapshot_version, source_snapshot_sha256, published_listing_version,
    status: "known", reason: null, preview_sha256: digest,
    pending_decisions: ["change_classification", "new_subscription_handling", "existing_service_handling", "pending_application_handling"],
    association_snapshot: { source_version: 9, complete: true,
      observed_at: new Date(Date.now() - 60000).toISOString(), valid_until: new Date(Date.now() + 60000).toISOString() },
    active_services: { count: 1, items: [{ id: service, version: 4 }] },
    pending_applications: { count: 1, items: [{ id: application, version: 2 }] },
  };
}

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

// Exercise App → PortfolioCatalogScreen → CatalogWorkbench → FetchCatalogApi. Only HTTP is stubbed.
async function mount(t, respond) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=first#/catalog", runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const identities = ["first", "second"].map(key => ({
    key, actor_type: "human", actor_id: key, roles: ["compliance_reviewer"], group: "合成",
    label: key, authorization: "synthetic-" + key,
  }));
  const calls = [];
  window.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M05", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    const call = { url: new URL(url, window.location.href), ...init, method: init.method ?? "GET" };
    calls.push(call);
    if (url === list) return Response.json({ items: [row] });
    return respond(call);
  };
  const find = selector => window.document.querySelector(selector);
  const panel = () => find('[aria-labelledby="catalog-review-title"]');
  const button = label => [...window.document.querySelectorAll(".screen button")].find(b => b.textContent === label);
  const open = async () => {
    button("法遵核准上架").click();
    await until(panel);
    assert.doesNotMatch(panel().textContent, /服務影響需另行評估/);
    assert.ok(button("查詢服務影響"));
    button("查詢服務影響").click();
  };
  window.eval(app);
  await until(() => button("法遵核准上架"));
  return { window, calls, panel, button, open };
}

test("the actual confirmation requests only the chosen revision, then shows versioned references", async t => {
  const pending = Promise.withResolvers();
  const ui = await mount(t, () => pending.promise);
  await ui.open();
  await until(() => ui.panel().textContent.includes("查詢服務影響中"));
  assert.deepEqual(ui.calls.map(c => c.method), ["GET", "GET"]);
  const preview = ui.calls[1];
  assert.equal(preview.url.pathname, `${list}/${row.id}/service-impact`);
  assert.deepEqual(Object.fromEntries(preview.url.searchParams), {
    expected_version: "7", expected_portfolio_ref: row.portfolio_ref,
    expected_source_snapshot_sha256: row.source_snapshot_sha256,
  });
  assert.ok(preview.headers.get("Authorization") === "synthetic-first");
  assert.equal(preview.headers.has("Idempotency-Key"), false);
  assert.equal(preview.cache, "no-store");
  assert.equal(preview.body, undefined);
  pending.resolve(Response.json(known()));
  await until(() => ui.panel().textContent.includes(application));
  const text = ui.panel().textContent;
  for (const field of ["既有服務 1 件", "待簽申辦 1 件", service, "v4", application, "v2", "來源版本 v9", "台北時間", "有效至"]) {
    assert.ok(text.includes(field), field);
  }
  assert.doesNotMatch(text, /服務影響已核定|已恢復服務/);
  assert.equal(ui.calls.length, 2);
});
