import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";
import { cpSync, mkdtempSync, rmSync, symlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));
const copy = mkdtempSync(join(tmpdir(), "catalog-host-"));
const dir = join(copy, "apps/admin");
const admin = pathToFileURL(dir + "/");
const patch = join(root, "project/ux-v5-evidence/UX5-CATALOG/catalog-screen-host.patch");
process.on("exit", () => rmSync(copy, { recursive: true, force: true }));
for (const file of ["src", "package.json", "tsconfig.app.json", "vite.config.ts"]) {
  cpSync(join(root, "apps/admin", file), join(dir, file), { recursive: true });
}
symlinkSync(join(root, "apps/admin/node_modules"), join(dir, "node_modules"), "dir");
if (!process.env.CATALOG_BASELINE) {
  for (const flags of [["--check"], []]) execFileSync("git", ["apply", ...flags, patch], { cwd: copy });
}
test("isolated admin typecheck", () => {
  execFileSync("node_modules/.bin/tsc", ["-p", "tsconfig.app.json", "--tsBuildInfoFile", join(copy, "types.tsbuildinfo")],
    { cwd: dir, stdio: "inherit" });
});

const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [result] = await build({
  root: dir, logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const app = result.output.find(item => item.type === "chunk").code;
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
  assert.equal(confirm?.textContent, "確認" + action.textContent);
  return confirm;
}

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
  window.prompt = window.confirm = () => { requests.push("unexpected dialog"); return null; };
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

const panel = ui => ui.screen().querySelector('[aria-labelledby="catalog-review-title"]');
const input = ui => panel(ui)?.querySelector('input[name="reason_code"]');
const click = (ui, label) => [...ui.screen().querySelectorAll("button")].find(b => b.textContent === label).click();
async function edit(ui, value) {
  const field = input(ui);
  assert.ok(field, "reason must be inside the selected review panel");
  Object.getOwnPropertyDescriptor(ui.window.HTMLInputElement.prototype, "value").set.call(field, value);
  field.dispatchEvent(new ui.window.Event("input", { bubbles: true }));
  await delay(0);
}
const asset = () => Response.json({ asset_id: "proof" });
const latest = { ...model, version: 4, source_snapshot_sha256: "b".repeat(64) };
const problem = status => Response.json({ status, correlation_id: "trace", code: "failed" }, { status });
for (const [label, action] of [["法遵核准上架", "compliance_approved"], ["退回補正", "request_changes"], ["暫停上架", "pause"]]) {
  test(label + " cancel, edit and submit exactly once", async t => {
    const ui = await mountApp(t, ({ url }) => url === listPath ? listResponse(model, other)
      : url === assetPath ? asset() : Response.json(latest));
    const stale = await choose(ui.button(label));
    click(ui, "取消");
    stale.click();
    await delay(0);
    assert.equal(ui.requests.length, 1);
    const confirm = await choose(ui.button(label));
    assert.ok(panel(ui).textContent.includes(model.id));
    assert.match(panel(ui).textContent, /審查版本v3/);
    await edit(ui, "  ");
    assert.ok(confirm.disabled);
    await edit(ui, "  reason_1 ");
    confirm.click();
    confirm.click();
    await until(() => ui.requests.length >= 4);
    assert.deepEqual(ui.requests.map(r => r.url), [listPath, assetPath, reviewPath, listPath]);
    const command = ui.requests[2];
    assert.equal(command.headers.get("If-Match"), '"3"');
    assert.match(command.headers.get("Idempotency-Key"), /^review_portfolio_catalog:/);
    assert.deepEqual(JSON.parse(command.body), { action, reason_code: "reason_1", evidence_ref: "proof" });
  });
}
