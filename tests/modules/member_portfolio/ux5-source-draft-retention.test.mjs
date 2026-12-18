// Exercise the real /entitlements route, forms and HTTP client. Only transport is synthetic.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { act, createElement } = require("react");
let out;
test.before(async () => {
  out = await mkdtemp(fileURLToPath(new URL(".ux5-source-draft-", admin)));
  await build({
    root: fileURLToPath(admin), configFile: false, logLevel: "error",
    build: {
      outDir: out,
      lib: { entry: "src/App.tsx", formats: ["es"], fileName: () => "app.js" },
      rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] },
    },
  });
});
test.after(async () => { if (out) await rm(out, { recursive: true, force: true }); });

const base = "/api/v1/member-portfolio-workspaces";
const contract = "10000000-0000-4000-8000-000000000001";
const source = "20000000-0000-4000-8000-000000000001";
const advisor = "30000000-0000-4000-8000-000000000001";
const save = "儲存來源與 Agent 關聯";
const back = "返回契約清單";

function workspace(contract_id) {
  return {
    contract_id, customer_id: "40000000-0000-4000-8000-000000000001", member_portfolio_ref: null,
    version: 2, status: "source_required", policy_status: "TBD", policy_version: "synthetic-v1",
    policy_sha256: "a".repeat(64), policy_text: "合成測試用途",
    authorization: {
      id: "50000000-0000-4000-8000-000000000001", version: 1, scopes: ["member_portfolio_analysis"],
      profile_version: 1, policy_version: "synthetic-v1", recorded_at: "2026-12-01T00:00:00Z",
    },
    authorization_history: [], portfolio: null, source_history: [],
    entitlement_id: "60000000-0000-4000-8000-000000000001", entitlement_valid_until: "2027-01-01T00:00:00Z",
    decisions: [], adoption_reports: [], allowed_actions: ["bind_member_portfolio_source"],
  };
}

async function mount(t) {
  const { window } = new JSDOM("<main></main>", { url: "https://example.invalid/admin/?as=supervisor-a#/entitlements" });
  Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
  // React DOM detects input event support at import time.
  const { createRoot } = require("react-dom/client");
  const root = createRoot(document.querySelector("main"));
  const originalFetch = globalThis.fetch;
  t.after(() => {
    act(() => root.unmount());
    window.close();
    globalThis.fetch = originalFetch;
  });
  window.confirm = () => true;
  const identities = ["supervisor-a", "supervisor-b"].map(key => ({
    key, label: key, roles: ["member_portfolio_supervisor"], authorization: key,
  }));
  const ui = { posts: [], reads: [], row: workspace(contract) };
  globalThis.fetch = async (url, init = {}) => {
    if (init.method === "POST") {
      ui.posts.push({ url, match: init.headers.get("If-Match"), key: init.headers.get("Idempotency-Key"), body: JSON.parse(init.body) });
      return new Response(null, { status: 500 });
    }
    if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M02", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    if (url === "/api/v1/work-items") return Response.json({ items: [] });
    ui.reads.push(url);
    if (url === base) {
      const { contract_id, customer_id, member_portfolio_ref, version, status } = ui.row;
      return Response.json({ items: [{ contract_id, customer_id, member_portfolio_ref, version, status }], next_cursor: null });
    }
    if (url === base + "/" + contract) return Response.json(ui.row);
    throw new Error("Unexpected GET " + url);
  };
  const { App } = await import(pathToFileURL(join(out, "app.js")).href);
  await act(async () => root.render(createElement(App)));
  await flush();
  assert.ok(document.querySelector("#ux4-12"), document.body.textContent);
  return ui;
}

async function flush() {
  await act(async () => { await new Promise(resolve => setImmediate(resolve)); });
  await act(async () => { await new Promise(resolve => setImmediate(resolve)); });
}
const button = label => [...document.querySelectorAll("#ux4-12 button")].find(el => el.textContent === label);
async function click(label) {
  const target = button(label);
  assert.ok(target && !target.disabled, "Expected enabled button " + label);
  await act(async () => target.click());
  await flush();
}
const input = label => [...document.querySelectorAll("#ux4-12 label")].find(el => el.textContent === label)?.control;
const fields = () => [input("已驗證來源快照 ID"), input("指派顧問 ID")];
const values = () => fields().map(field => field?.value);
async function edit(snapshot = source, assignee = advisor) {
  const set = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  for (const [i, value] of [snapshot, assignee].entries()) {
    const field = fields()[i];
    assert.ok(field && !field.disabled);
    await act(async () => {
      set.call(field, value);
      field.dispatchEvent(new window.Event("input", { bubbles: true }));
    });
  }
  assert.deepEqual(values(), [snapshot, assignee]);
}

test("same version retains both unsent fields after returning to the list with zero POSTs", async t => {
  const ui = await mount(t);
  await click(contract);
  await edit();
  await click(back);
  assert.equal(document.activeElement, button(contract));
  await click(contract);
  assert.deepEqual(ui.reads, [base, base + "/" + contract, base, base + "/" + contract]);
  assert.equal(ui.posts.length, 0);
  assert.deepEqual(values(), [source, advisor]);
});
