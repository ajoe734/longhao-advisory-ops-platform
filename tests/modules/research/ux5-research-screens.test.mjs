// UC-06.entry and UC-06.recovered on the real ReviewQueueScreen and ReportVersionsScreen.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<main></main>", { url: "https://admin.invalid/" });
Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = await import(pathToFileURL(require.resolve("vite")));

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".research-screens-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { research: "src/screens/research.tsx", runtime: "src/shell/runtime.ts" },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] },
  },
});
const { ReviewQueueScreen, ReportVersionsScreen } = require(join(outDir, "research.cjs"));

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-12T02:00:00Z";
const settle = () => act(async () => { await new Promise(done => setTimeout(done)); });

test("UC-06.entry ReviewQueueScreen requests assigned_to_me=true for plain analyst only", async t => {
  const requests = [];
  const fetcher = async url => {
    requests.push(String(url));
    return Response.json({
      items: [{
        id: id(1), tenant_id: id(2), version: 1, created_at: at, updated_at: at, allowed_actions: [],
        candidate_id: id(3), state: "assigned", assignee_id: id(10), source_version_stale: false,
      }],
      next_cursor: null, as_of: at, total_estimate: 1,
    });
  };
  const app = createRoot(document.querySelector("main"));
  t.after(async () => { await act(() => app.unmount()); });

  await act(async () => app.render(createElement(ReviewQueueScreen, {
    path: "/reviews", template: "/reviews", search: "", fetcher,
    identity: { key: "analyst", label: "分析師甲", group: "研究", actor_type: "human", actor_id: id(10), roles: ["analyst"], authorization: "a" },
  })));
  await settle();
  assert.match(requests[0], /assigned_to_me=true/);

  await act(async () => app.render(createElement(ReviewQueueScreen, {
    path: "/reviews", template: "/reviews", search: "", fetcher,
    identity: { key: "reviewer", label: "覆核員", group: "研究", actor_type: "human", actor_id: id(11), roles: ["analyst_reviewer"], authorization: "r" },
  })));
  await settle();
  assert.equal(requests.at(-1).includes("assigned_to_me="), false);
});

test("UC-06.recovered ReportVersionsScreen.freeze loads latest approved review IDs from signing-package and refuses empty approvals", async t => {
  const reportId = id(20);
  const versionId = id(21);
  const proOld = id(30);
  const proNew = id(31);
  const compNew = id(32);
  const version = {
    id: versionId, tenant_id: id(2), report_id: reportId, version_number: 2, version: 5,
    created_at: at, updated_at: at, frozen_at: null, signed_at: null,
    state: "in_review", allowed_actions: ["freeze_report_version"],
    source_candidate_id: id(3), source_artifact_ref: { system: "pantheon", external_id: "syn", kind: "report" },
    report_asset_id: id(4), report_content_sha256: "a".repeat(64),
    bundle_manifest_asset_id: id(5), bundle_manifest_sha256: "b".repeat(64),
    required_review_ids: [], recommendation_version_ids: [id(6)], signed_file_sha256: null, signature_id: null,
    valid_from: at, valid_until: "2099-12-31T00:00:00Z", decision_scope: null,
    channel_texts: [{ channel: "sms", locale: "zh-TW", body: "合成訊號", body_sha256: "1".repeat(64), template_version: "1", recommendation_version_ids: [id(6)] }],
    audience_policy: { policy_id: id(7), policy_version: "1", service_codes: ["SYN"], required_entitlement_state: "active", restriction_policy_version: "1", audience_policy_sha256: "2".repeat(64) },
  };
  let reviews = [
    { id: proOld, review_type: "professional", decision: "request_changes", reviewer_id: id(40), reviewed_at: at },
    { id: proNew, review_type: "professional", decision: "approve", reviewer_id: id(40), reviewed_at: at },
    { id: compNew, review_type: "compliance", decision: "approve", reviewer_id: id(41), reviewed_at: at },
  ];
  const calls = [];
  const fetcher = async (url, init = {}) => {
    const method = init.method ?? "GET";
    const path = String(url);
    calls.push({ method, path, body: init.body ? JSON.parse(init.body) : null });
    if (method === "GET" && path === `/api/v1/reports/${reportId}`) {
      return Response.json({ id: reportId, review_case_id: id(50), tenant_id: id(2), version: 1, created_at: at, updated_at: at, allowed_actions: [], title: "合成報告", state: "in_review", current_version_id: versionId }, { headers: { ETag: '"1"' } });
    }
    if (method === "GET" && path.startsWith(`/api/v1/reports/${reportId}/versions`)) {
      return Response.json({ items: [version], next_cursor: null, as_of: at, total_estimate: 1 });
    }
    if (method === "GET" && path === `/api/v1/report-versions/${versionId}`) {
      return Response.json(version, { headers: { ETag: '"5"' } });
    }
    if (method === "GET" && path === `/api/v1/report-versions/${versionId}/signing-package`) {
      return Response.json({
        report_version_id: versionId, version: 5, version_number: 2, report_id: reportId, review_case_id: id(50),
        title: "合成報告", instrument_refs: [{ market: "TEST", instrument_code: "SYN", instrument_type: "equity" }],
        state: "in_review", report_text: "正文", decisions: [], attachments: [], common_reading: null,
        reviews, missing_reviews: [], blockers: [],
        signing_method: { kind: "provider_session", synthetic: true, policy_status: "pending_approval" },
      });
    }
    if (method === "POST" && path === `/api/v1/report-versions/${versionId}/freeze`) {
      return Response.json({ ...version, version: 6, state: "ready_to_sign", required_review_ids: JSON.parse(init.body).required_review_ids }, { headers: { ETag: '"6"' } });
    }
    throw new Error(`unexpected ${method} ${path}`);
  };
  const app = createRoot(document.querySelector("main"));
  t.after(async () => { await act(() => app.unmount()); });

  await act(async () => app.render(createElement(ReportVersionsScreen, {
    path: `/reports/${reportId}/versions`, template: "/reports/:id/versions", search: "", fetcher,
    identity: { key: "analyst", label: "分析師甲", group: "研究", actor_type: "human", actor_id: id(10), roles: ["analyst"], authorization: "a" },
  })));
  await settle();
  const freezeBtn = [...document.querySelectorAll("button")].find(b => b.textContent.trim() === "凍結此版本");
  assert.ok(freezeBtn && !freezeBtn.disabled);
  await act(async () => freezeBtn.click());
  await settle();
  const freezeCall = calls.find(c => c.method === "POST");
  assert.ok(freezeCall);
  assert.deepEqual(freezeCall.body.required_review_ids, [proNew, compNew]);

  // Without approved reviews, freeze must show an alert and make zero POST calls.
  const before = calls.filter(c => c.method === "POST").length;
  reviews = [];
  const freezeBtnAfter = [...document.querySelectorAll("button")].find(b => b.textContent.trim() === "凍結此版本");
  assert.ok(freezeBtnAfter && !freezeBtnAfter.disabled);
  await act(async () => freezeBtnAfter.click());
  await settle();
  assert.equal(calls.filter(c => c.method === "POST").length, before);
  assert.match(document.querySelector('[role="alert"]').textContent, /尚未取得核准的必要覆核紀錄/);
});
