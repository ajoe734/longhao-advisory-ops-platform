// node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs
// Render the actual CaseDetail.tsx component built straight from source.
// Only React/jsdom plumbing is supplied by this fixture: the allowed_actions
// gating, button wiring and 結案／重開案件 callbacks are the real component
// code. This covers the UX5-SERVICE-DEV admin-side half of UC-14/S14.3
// (docs/ux-v5/text/S14_3.txt): the server stops advertising
// resolve_service_case while a refund/technical result is still pending
// (AGENTS.md: 前端不能只隱藏按鈕 -- the button must reflect the server's
// own allowed_actions, not a client-only guess), and reopen_service_case is
// now reachable from the case detail screen at all, continuing the same
// case instead of requiring a new one.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = await import(pathToFileURL(require.resolve("vite")));
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".service-cases-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir, lib: { entry: "src/features/service_cases/CaseDetail.tsx", formats: ["es"], fileName: () => "case-detail.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { CaseDetail } = await import(pathToFileURL(join(outDir, "case-detail.js")));

function page(items = []) {
  return { items, next_cursor: null, as_of: "2026-12-15T00:00:00Z", total_estimate: items.length };
}

function serviceCase(overrides = {}) {
  return {
    id: "case-1", tenant_id: "tenant-1", version: 1, created_at: "2026-12-15T00:00:00Z", updated_at: "2026-12-15T00:00:00Z",
    allowed_actions: [], customer_id: "customer-1", intake_channel: "web", category: "billing", subject: "帳單問題",
    state: "assigned", priority: "normal", assignee_id: null, maintenance_owner_id: null,
    first_response_due_at: "2026-12-16T00:00:00Z", resolution_due_at: "2026-12-20T00:00:00Z",
    sla_paused_reason: null, linked_contract_id: null, linked_publication_id: null, linked_refund_id: null,
    ...overrides,
  };
}

function model(caseOverrides = {}) {
  return { case: serviceCase(caseOverrides), interactions: page(), responses: page() };
}

async function mount(t, state) {
  const { window } = new JSDOM("<main></main>");
  const { document } = window;
  Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); });
  const calls = { reload: 0, escalate: 0, resolve: 0, reopen: 0, draft: 0 };
  await act(() => app.render(createElement(CaseDetail, {
    state,
    onReload: () => calls.reload++,
    onEscalate: () => calls.escalate++,
    onResolve: () => calls.resolve++,
    onReopen: () => calls.reopen++,
    onDraftResponse: () => calls.draft++,
    interactionPageNumber: 1,
    responsePageNumber: 1,
    onNextInteractionPage: () => {},
    onPreviousInteractionPage: null,
    onNextResponsePage: () => {},
    onPreviousResponsePage: null,
  })));
  return calls;
}

function button(text) {
  return [...document.querySelectorAll("button")].find((b) => b.textContent.includes(text));
}

test("結案 is disabled once the server stops advertising resolve_service_case", async (t) => {
  await mount(t, { kind: "ready", value: model({ allowed_actions: ["escalate_service_case"] }) });
  const resolveButton = button("結案");
  assert.ok(resolveButton.disabled);
  assert.match(resolveButton.title, /仍待退款／技術結果/);
});

test("結案 is enabled and wired once the server advertises resolve_service_case", async (t) => {
  const calls = await mount(t, { kind: "ready", value: model({ allowed_actions: ["resolve_service_case"] }) });
  const resolveButton = button("結案");
  assert.equal(resolveButton.disabled, false);
  await act(async () => resolveButton.click());
  assert.equal(calls.resolve, 1);
});

test("重開案件 stays disabled while the server has not offered reopen_service_case", async (t) => {
  await mount(t, { kind: "ready", value: model({ state: "assigned", allowed_actions: [] }) });
  const reopenButton = button("重開案件");
  assert.ok(reopenButton, "the case detail screen must offer a reopen action at all");
  assert.ok(reopenButton.disabled);
});

test("重開案件 continues the same resolved case instead of requiring a new one", async (t) => {
  const calls = await mount(t, { kind: "ready", value: model({ state: "resolved", allowed_actions: ["reopen_service_case"] }) });
  const reopenButton = button("重開案件");
  assert.equal(reopenButton.disabled, false);
  assert.match(reopenButton.title, /同問題重開沿用原案/);
  await act(async () => reopenButton.click());
  assert.equal(calls.reopen, 1);
  assert.equal(calls.resolve, 0);
});
