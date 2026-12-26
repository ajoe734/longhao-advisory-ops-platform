import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, FormData: window.FormData, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const React = require("react");
const { act, createElement } = React;
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.audit-wp-resp-ui-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: {
        plan: "src/features/audit/Plan.tsx",
        api: "src/features/audit/api.ts",
      },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { PlanDetail } = require(join(outDir, "plan.cjs"));
const { AuditApi } = require(join(outDir, "api.cjs"));

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const time = "2028-03-02T01:00:00Z";
const hashA = "a".repeat(64);
const hashB = "b".repeat(64);
const hashC = "c".repeat(64);

const sample = {
  id: id(9),
  source: {
    id: id(10), aggregate_type: "invoice", aggregate_id: id(6),
    occurred_at: time, action: "合成事件", outcome: "success", classification: "internal",
  },
  source_sha256: hashC, selection_reason: "合成選樣", captured_by: id(2), captured_at: time, collection_minutes: 5,
};
const paper = {
  id: id(11), sample_ids: [sample.id], title: "控制時序底稿", procedure: "核對原件", conclusion: "需管理單位說明",
  created_at: time, created_by: id(2),
};
const makePlan = (overrides = {}) => ({
  id: id(1), tenant_id: id(4), version: 6, title: "合成稽核計畫", kind: "project", state: "evidence_ready",
  lead_id: id(2), reviewer_id: id(3), objective: "核對原證據", period_start: "2028-01-01", period_end: "2028-04-01",
  scopes: [{ aggregate_type: "invoice", aggregate_id: id(6) }], scope_sha256: hashA, created_at: time,
  policy_status: "TBD", allowed_actions: [], approval: { actor_id: id(3), at: time, scope_sha256: hashA, note: "核定" },
  samples: [sample], workpapers: [paper], findings: [], evidence_pack: null, report: null, ...overrides,
});
const makeResponses = (overrides = {}) => ({
  plan_id: id(1),
  version: 7,
  workpaper_id: id(11),
  plan_state: "evidence_ready",
  responses: [
    {
      id: id(21),
      actor_id: id(5),
      responsible_unit: "finance",
      at: "2028-03-03T02:00:00Z",
      explanation: "已確認當時未完成簽核，僅補充說明",
      evidence_status: "supplemental_explanation",
      workpaper_sha256: hashA,
      sha256: hashB,
    },
    {
      id: id(22),
      actor_id: id(5),
      responsible_unit: "finance",
      at: "2028-03-03T03:00:00Z",
      explanation: "查無當時原件，明示原紀錄不存在",
      evidence_status: "original_not_found",
      workpaper_sha256: hashA,
      sha256: hashC,
    },
  ],
  ...overrides,
});

const jsonResponse = (body, status = 200, headers = {}) => new Response(JSON.stringify(body), {
  status, headers: { "Content-Type": "application/json", ...headers },
});

async function mount(element) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const reactRoot = createRoot(container);
  await act(async () => reactRoot.render(element));
  return {
    container,
    async update(next) { await act(async () => reactRoot.render(next)); },
    async unmount() { await act(async () => reactRoot.unmount()); container.remove(); },
  };
}

function findButton(container, text) {
  return [...container.querySelectorAll("button")].find(btn => btn.textContent.trim() === text);
}

test("on-demand fetch renders supplemental and missing-original responses separately from conclusion", async () => {
  const calls = [];
  const api = new AuditApi(async (url) => {
    calls.push(url);
    return jsonResponse(makeResponses());
  });
  const view = await mount(createElement(PlanDetail, {
    api, plan: makePlan(), owners: [], onSave() {},
  }));
  try {
    // No unsolicited fetch on initial render.
    assert.deepEqual(calls, []);
    const section = view.container.querySelector('section[aria-label="責任單位說明"]');
    assert.ok(section);
    assert.match(section.textContent, /不改寫原證據或內稽結論/);
    const btn = findButton(section, "查詢責任單位說明");
    assert.ok(btn);

    await act(async () => btn.click());
    assert.deepEqual(calls, [`/api/v1/audit/plans/${id(1)}/workpapers/${id(11)}/responses`]);
    assert.match(section.textContent, /補充說明/);
    assert.match(section.textContent, /明示原紀錄不存在/);
    assert.match(section.textContent, /財會/);
    assert.match(section.textContent, /已確認當時未完成簽核，僅補充說明/);
    assert.match(section.textContent, /查無當時原件，明示原紀錄不存在/);
    assert.match(section.textContent, new RegExp(hashA));
    assert.match(section.textContent, new RegExp(hashB));
    // Auditor's workpaper conclusion remains untouched.
    const paperDetails = view.container.querySelector(`#audit-paper-${id(11)}`);
    assert.match(paperDetails.textContent, /需管理單位說明/);
  } finally {
    await view.unmount();
  }
});

test("rejects mismatched workpaper payload and recovers cleanly after error", async () => {
  const queue = [
    () => jsonResponse(makeResponses({ workpaper_id: id(99) })),
    () => jsonResponse({ code: "AUDIT_WORKPAPER_NOT_FOUND" }, 404),
    () => jsonResponse(makeResponses({ responses: [] })),
  ];
  const api = new AuditApi(async () => queue.shift()());
  const view = await mount(createElement(PlanDetail, {
    api, plan: makePlan(), owners: [], onSave() {},
  }));
  try {
    const section = view.container.querySelector('section[aria-label="責任單位說明"]');
    await act(async () => findButton(section, "查詢責任單位說明").click());
    assert.match(section.querySelector('[role="alert"]').textContent, /不符/);
    assert.doesNotMatch(section.textContent, /已確認當時未完成簽核/);

    await act(async () => findButton(section, "查詢責任單位說明").click());
    assert.match(section.querySelector('[role="alert"]').textContent, /找不到查核底稿/);

    await act(async () => findButton(section, "查詢責任單位說明").click());
    assert.equal(section.querySelector('[role="alert"]'), null);
    assert.match(section.textContent, /尚無責任單位說明。/);
  } finally {
    await view.unmount();
  }
});

test("switching API identity discards loaded responses", async () => {
  const api1 = new AuditApi(async () => jsonResponse(makeResponses()));
  const api2 = new AuditApi(async () => { throw new Error("unexpected fetch"); });
  const view = await mount(createElement(PlanDetail, {
    api: api1, plan: makePlan(), owners: [], onSave() {},
  }));
  try {
    const section1 = view.container.querySelector('section[aria-label="責任單位說明"]');
    await act(async () => findButton(section1, "查詢責任單位說明").click());
    assert.match(section1.textContent, /已確認當時未完成簽核/);

    await view.update(createElement(PlanDetail, {
      api: api2, plan: makePlan(), owners: [], onSave() {},
    }));
    const section2 = view.container.querySelector('section[aria-label="責任單位說明"]');
    assert.doesNotMatch(section2.textContent, /已確認當時未完成簽核/);
    assert.ok(findButton(section2, "查詢責任單位說明"));
  } finally {
    await view.unmount();
  }
});

test("AuditApi.post validates workpaper response receipt fields and rejects mismatches", async () => {
  const validReceipt = {
    workpaper_responses: makeResponses({ responses: [makeResponses().responses[0]] }),
  };
  const okApi = new AuditApi(async () => jsonResponse(validReceipt, 201, { "Idempotency-Replayed": "false" }));
  const saved = await okApi.post(
    `/plans/${id(1)}/workpapers/${id(11)}/responses`,
    { explanation: "已確認當時未完成簽核，僅補充說明" },
    { scope: "target", view: "v1", tenantId: id(4) },
    6,
  );
  assert.deepEqual(saved, validReceipt);

  const badReceipt = {
    workpaper_responses: makeResponses({ workpaper_id: id(99), responses: [makeResponses().responses[0]] }),
  };
  const badApi = new AuditApi(async () => jsonResponse(badReceipt, 201, { "Idempotency-Replayed": "false" }));
  await assert.rejects(
    () => badApi.post(
      `/plans/${id(1)}/workpapers/${id(11)}/responses`,
      { explanation: "已確認當時未完成簽核，僅補充說明" },
      { scope: "target", view: "v1", tenantId: id(4) },
      6,
    ),
    /送出結果未知/,
  );

  const wrongVersion = {
    workpaper_responses: makeResponses({ version: 6, responses: [makeResponses().responses[0]] }),
  };
  const staleApi = new AuditApi(async () => jsonResponse(wrongVersion, 201, { "Idempotency-Replayed": "false" }));
  await assert.rejects(
    () => staleApi.post(
      `/plans/${id(1)}/workpapers/${id(11)}/responses`,
      { explanation: "已確認當時未完成簽核，僅補充說明" },
      { scope: "target", view: "v1", tenantId: id(4) },
      6,
    ),
    /送出結果未知/,
  );
});
