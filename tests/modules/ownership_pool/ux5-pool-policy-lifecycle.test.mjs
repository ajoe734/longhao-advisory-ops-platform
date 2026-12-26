import assert from "node:assert/strict";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.ux5-pool-lifecycle-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: {
        pool: "src/features/ownership_pool/CompanyPoolWorkbench.tsx",
        preview: "src/features/ownership_pool/PolicyPreview.tsx",
        api: "src/features/ownership_pool/api.ts",
      },
      formats: ["es"],
      fileName: (_, name) => name + ".mjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"], output: { chunkFileNames: "[name]-[hash].mjs" } },
  },
});
const { CompanyPoolWorkbench } = await import(pathToFileURL(join(outDir, "pool.mjs")));
const { PolicyPreview } = await import(pathToFileURL(join(outDir, "preview.mjs")));
const { M11ApiError } = await import(pathToFileURL(join(outDir, "api.mjs")));

const main = document.querySelector("main");
const baseEntry = {
  id: "00000000-0000-0000-0000-000000000101",
  tenant_id: "10000000-0000-0000-0000-000000000001",
  customer_id: "20000000-0000-0000-0000-000000000001",
  version: 2,
  state: "available",
  allowed_actions: ["claim_pool_customer"],
  claimed_by: null,
  entry_reason: "paid_service_lapse",
  paid_service_lapse_started_at: "2026-12-01T00:00:00.000000Z",
  policy_version: "company_pool_lapse:1",
  created_at: "2026-12-10T00:00:00.000000Z",
  updated_at: "2026-12-10T00:00:00.000000Z",
  entered_at: "2026-12-10T00:00:00.000000Z",
};
const draftPolicy = {
  policy_version: "company_pool_lapse:2",
  approval_status: "draft",
  lapse_days: 7,
  departure_immediate: true,
};
const approvedPolicy = {
  policy_version: "company_pool_lapse:1",
  approval_status: "approved",
  lapse_days: 7,
  departure_immediate: true,
};
const baseResult = {
  evaluation_id: "30000000-0000-0000-0000-000000000001",
  policy_version: "company_pool_lapse:2",
  dry_run: true,
  rule_status: "proposed",
  evaluated_count: 3,
  eligible_count: 1,
  blocked_count: 1,
  evidence_export_asset_id: "40000000-0000-0000-0000-000000000001",
};
const sensitivePattern = /aml|complaint|refund|申訴|客訴|退款/i;
const forbiddenRowClaimPattern = /已認領|認領成功|已收款|付款成功|已成交|獎金/;

function mount(t) {
  const app = createRoot(main);
  t.after(() => act(() => app.unmount()));
  return app;
}

test("CompanyPoolWorkbench renders neutral suppressed state and disabled claim controls", t => {
  const app = mount(t);
  const suppressed = { ...baseEntry, state: "suppressed", allowed_actions: [] };
  act(() => app.render(createElement(CompanyPoolWorkbench, {
    state: { kind: "ready", value: [suppressed] },
    onClaim: async () => assert.fail("suppressed entry must not claim"),
    onReload: () => {},
  })));
  const row = main.querySelector("tbody tr");
  assert.match(row.textContent, /受限（不可促銷）/);
  assert.doesNotMatch(row.textContent, sensitivePattern);
  assert.equal(row.querySelector("input").disabled, true);
  assert.equal(row.querySelector("button").disabled, true);
});

for (const [label, problem, expectedPattern] of [
  ["503 restriction_unavailable", { status: 503, code: "restriction_unavailable", detail: "secret", correlation_id: "ref-503", retryable: true }, /無法確認限制狀態/],
  ["409 pool_entry_not_available", { status: 409, code: "pool_entry_not_available", detail: "secret", correlation_id: "ref-409", retryable: false }, /狀態已變更或受限/],
  ["412 stale_version", { status: 412, code: "stale_version", detail: "secret", correlation_id: "ref-412", retryable: false, current_version: 3 }, /版本已更新/],
]) {
  test("CompanyPoolWorkbench distinguishes " + label + " with reload recovery", async t => {
    const app = mount(t);
    const onReload = t.mock.fn();
    const onClaim = t.mock.fn(async () => { throw new M11ApiError(problem); });
    act(() => app.render(createElement(CompanyPoolWorkbench, {
      state: { kind: "ready", value: [baseEntry] }, onClaim, onReload,
    })));
    const row = main.querySelector("tbody tr");
    const input = row.querySelector("input");
    act(() => {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, "2027-01-02T10:30");
      input.dispatchEvent(new window.Event("input", { bubbles: true }));
    });
    await act(async () => row.querySelector("button").click());
    const alert = row.querySelector('[role="alert"]');
    assert.match(alert.textContent, expectedPattern);
    assert.doesNotMatch(row.textContent, /secret/);
    assert.doesNotMatch(row.textContent, sensitivePattern);
    assert.doesNotMatch(row.textContent, forbiddenRowClaimPattern);
    const reloadButton = alert.querySelector("button");
    assert.ok(reloadButton);
    act(() => reloadButton.click());
    assert.equal(onReload.mock.callCount(), 1);
  });
}

test("CompanyPoolWorkbench error view exposes retry recovery button", t => {
  const app = mount(t);
  const onReload = t.mock.fn();
  act(() => app.render(createElement(CompanyPoolWorkbench, {
    state: { kind: "error", problem: { status: 503, code: "upstream_down", detail: "", correlation_id: "ref-err", retryable: true } },
    onClaim: async () => {},
    onReload,
  })));
  const retry = main.querySelector('[role="alert"] button');
  assert.ok(retry);
  assert.match(retry.textContent, /重試/);
  act(() => retry.click());
  assert.equal(onReload.mock.callCount(), 1);
});

test("PolicyPreview renders draft simulation-only notice and G23 candidates contract double", t => {
  const app = mount(t);
  const withCandidates = {
    ...baseResult,
    candidates: [
      {
        customer_id: "20000000-0000-0000-0000-0000000000a1",
        outcome: "eligible",
        reason: "all_paid_services_lapsed",
        all_paid_services_lapsed: true,
        lapse_started_at: "2026-12-01T00:00:00.000000Z",
      },
      {
        customer_id: "20000000-0000-0000-0000-0000000000a2",
        outcome: "ineligible",
        reason: "active_paid_service_present",
        all_paid_services_lapsed: false,
        lapse_started_at: null,
      },
      {
        customer_id: "20000000-0000-0000-0000-0000000000a3",
        outcome: "blocked",
        reason: "restriction_status_unknown",
        all_paid_services_lapsed: true,
        lapse_started_at: "2026-12-01T00:00:00.000000Z",
      },
    ],
  };
  act(() => app.render(createElement(PolicyPreview, {
    policyState: { kind: "ready", value: draftPolicy },
    state: { kind: "ready", value: withCandidates },
    onPreview: () => {},
  })));
  assert.match(main.textContent, /未核定政策草案僅供模擬預演，不會執行正式移轉，也不產生獎金/);
  assert.equal(main.querySelectorAll(".m11-candidate-table tbody tr").length, 3);
  assert.match(main.textContent, /全部付費服務已結束且滿評估期間/);
  assert.match(main.textContent, /仍有有效付費服務涵蓋/);
  assert.match(main.textContent, /限制狀態無法確認，已採保護阻擋/);
  assert.doesNotMatch(main.textContent, /確認回收|正式回收/);
  assert.doesNotMatch(main.textContent, sensitivePattern);

  // Hides both counts and candidates when policy version mismatches.
  act(() => app.render(createElement(PolicyPreview, {
    policyState: { kind: "ready", value: approvedPolicy },
    state: { kind: "ready", value: withCandidates },
    onPreview: () => {},
  })));
  assert.equal(main.querySelector(".m11-candidate-table"), null);
  assert.match(main.textContent, /版本不符/);
});

test("PolicyPreview stays backward compatible when candidates are omitted and handles domain errors", t => {
  const app = mount(t);
  act(() => app.render(createElement(PolicyPreview, {
    policyState: { kind: "ready", value: approvedPolicy },
    state: { kind: "ready", value: { ...baseResult, policy_version: approvedPolicy.policy_version, rule_status: "approved" } },
    onPreview: () => {},
  })));
  assert.equal(main.querySelector(".m11-candidate-table"), null);
  assert.match(main.textContent, /評估人數3/);
  assert.doesNotMatch(main.textContent, /未核定政策草案僅供模擬預演/);

  for (const [code, pattern] of [
    ["future_as_of_not_allowed", /正式回收不可使用未來時間/],
    ["restriction_unavailable", /限制狀態暫時無法確認/],
    ["policy_not_approved", /政策尚未核准/],
  ]) {
    act(() => app.render(createElement(PolicyPreview, {
      policyState: { kind: "ready", value: approvedPolicy },
      state: { kind: "error", problem: { status: 422, code, detail: "", correlation_id: "ref-" + code, retryable: false } },
      onPreview: () => {},
    })));
    assert.match(main.querySelector('[role="alert"]').textContent, pattern);
  }
});

test("ownership_pool styles.css uses design tokens with no hardcoded hex palette", async () => {
  const css = await readFile(new URL("../../../apps/admin/src/features/ownership_pool/styles.css", import.meta.url), "utf8");
  assert.equal(css.match(/#[0-9a-fA-F]{3,8}\b/g), null, "hardcoded hex color found in styles.css");
  assert.match(css, /\.m11-banner-stale/);
  assert.match(css, /outline:\s*var\(--focus-width\)\s+solid\s+var\(--focus\)/);
  assert.doesNotMatch(css, /^button:focus-visible/m, "focus-visible rule must stay scoped inside .m11-panel");
});
