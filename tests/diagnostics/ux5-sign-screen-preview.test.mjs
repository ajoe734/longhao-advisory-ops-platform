// node --test tests/diagnostics/ux5-sign-screen-preview.test.mjs
// A failing safety assertion is a product finding. Keep this probe outside the module CI glob.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<main></main>", { url: "https://admin.invalid/" });
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.sign-preview-"));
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
const { SignScreen } = require(join(outDir, "research.cjs"));
const { authorizedFetch } = require(join(outDir, "runtime.cjs"));
const template = require("./src/registry.json").find(row => row.id === "UI-16").path;

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const identity = {
  key: "synthetic-analyst", label: "合成分析師", group: "合成研究", actor_type: "human",
  actor_id: id(1), roles: ["analyst", "analyst_signer"], authorization: "synthetic-analyst",
};
const unknownCredential = id(2);
const created = "2026-12-01T00:00:00Z";
const original = {
  id: id(10), tenant_id: id(11), report_id: id(12), version_number: 2, version: 4,
  created_at: created, updated_at: created, frozen_at: created, signed_at: null,
  state: "ready_to_sign", allowed_actions: ["request_analyst_signature"],
  source_candidate_id: id(13), source_artifact_ref: { system: "pantheon", external_id: "synthetic", kind: "report" },
  report_asset_id: id(14), report_content_sha256: "a".repeat(64),
  bundle_manifest_asset_id: id(15), bundle_manifest_sha256: "b".repeat(64),
  required_review_ids: [id(16)], signed_file_sha256: null, signature_id: null,
  valid_from: created, valid_until: "2099-12-31T00:00:00Z",
  decision_scope: {
    decision_case_id: id(17), event_id: id(18), event_sha256: "e".repeat(64),
    portfolio_kind: "model", portfolio_ref: "synthetic-model", instrument: { market: "TEST", instrument_code: "SYN" },
    data_at: created, decided_at: created,
  },
  channel_texts: [{
    channel: "sms", locale: "zh-TW", body: "已閱合成文案", body_sha256: "1".repeat(64),
    template_version: "1", recommendation_version_ids: [id(19)],
  }],
  audience_policy: {
    policy_id: id(20), policy_version: "1", service_codes: ["PREVIEW"], required_entitlement_state: "active",
    restriction_policy_version: "1", audience_policy_sha256: "2".repeat(64),
  },
};
const path = template.replace(":id", original.id);
const resource = "/api/v1/report-versions/" + original.id;
const problem = (status, code) => ({
  type: "about:blank", title: code, status, code, detail: "合成拒絕", retryable: status === 503, correlation_id: id(status),
});
const confirm = () => [...document.querySelectorAll("button")].find(b => b.textContent.startsWith("確認簽署"));
const field = label => [...document.querySelectorAll("dt")].find(dt => dt.textContent === label)?.nextElementSibling.textContent;

function snapshot(row) {
  const { id, version, report_content_sha256, bundle_manifest_sha256, required_review_ids } = row;
  return { id, version, etag: `"${version}"`, report_content_sha256, bundle_manifest_sha256, required_review_ids };
}

async function mount(t, { first = original, roles = identity.roles } = {}) {
  const actor = { ...identity, roles };
  const app = createRoot(document.querySelector("main"));
  const reads = [], posts = [];
  const trace = { reads, posts };
  let fault;
  t.after(async () => {
    t.diagnostic(JSON.stringify({ GET: reads.length, POST: posts.length, ...trace }));
    await act(() => app.unmount());
    window.sessionStorage.clear();
    if (fault) throw fault;
  });
  window.fetch = t.mock.method(globalThis, "fetch", async (url, init) => {
    try {
      const method = init.method ?? "GET";
      const headers = new Headers(init.headers);
      assert.equal(headers.get("Authorization"), actor.authorization);
      if (method === "GET" && url === resource) {
        const row = first;
        if (row.status) {
          reads.push({ status: row.status, code: row.code });
          return Response.json(row, { status: row.status });
        }
        const read = snapshot(row);
        reads.push(read);
        return Response.json(row, { headers: { ETag: read.etag } });
      }
      assert.equal(method, "POST");
      assert.equal(url, resource + "/signature");
      posts.push({ url, ifMatch: headers.get("If-Match"), body: JSON.parse(init.body) });
      assert.ok(headers.get("Idempotency-Key") && headers.get("X-Correlation-Id"));
      return Response.json(problem(403, "qualification_invalid"), { status: 403 });
    } catch (error) {
      // The real API and screen catch transport errors. Surface fixture errors independently.
      fault ??= error;
      throw error;
    }
  });
  const fetcher = authorizedFetch(actor);
  await act(() => app.render(createElement(SignScreen, { path, template, fetcher, identity: actor })));
  assert.equal(reads.length, 1);
  return trace;
}

async function enter(value) {
  const input = [...document.querySelectorAll("label")].find(label => label.textContent.includes("資格憑證 ID")).control;
  assert.equal(input.disabled, false);
  await act(() => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  });
  assert.equal(input.value, value);
}

function inspect(trace) {
  const row = trace.reads[0];
  assert.equal(field("將簽的精確版本"), row.id + "（v" + original.version_number + "）");
  assert.equal(field("內容雜湊"), row.report_content_sha256);
  assert.equal(field("訊息包雜湊"), row.bundle_manifest_sha256);
  assert.equal(field("簽署者"), identity.label);
  for (const text of [original.valid_from, original.valid_until, original.decision_scope.event_id,
    original.decision_scope.event_sha256, original.decision_scope.portfolio_ref, original.channel_texts[0].body,
    original.audience_policy.service_codes[0], "active", "簽署後自動發布"]) {
    assert.ok(document.body.textContent.includes(text), text);
  }
  trace.preview = { ...row, edition: field("將簽的精確版本"), qualification: field("有效資格"),
    channels: document.querySelector('[aria-labelledby="sign-channels-title"]').textContent };
  assert.equal(trace.posts.length, 0);
}

async function activate(trace) {
  const checkbox = document.querySelector('input[type="checkbox"]');
  // Initial ready currently has only the explicit sign button. Never inject a recheck state.
  if (checkbox && !checkbox.disabled) {
    assert.match(checkbox.labels[0].textContent, /檢視|確認/);
    assert.equal(checkbox.checked, false);
    await act(() => checkbox.click());
    assert.equal(checkbox.checked, true);
  }
  const button = confirm();
  trace.activation = { checked: checkbox?.checked ?? null, disabled: button.disabled, title: button.title };
  assert.equal(trace.posts.length, 0);
  await act(() => button.click());
}

test("W03 unknown qualification: entering a UUID must not qualify the person or enable a first POST", async t => {
  const trace = await mount(t);
  assert.match(field("有效資格"), /資格未確認/);
  assert.equal(confirm().disabled, true);
  await enter(unknownCredential);
  inspect(trace);
  await activate(trace);
  assert.deepEqual({
    qualified: trace.preview.qualification.includes("資格有效"),
    disabled: trace.activation.disabled, posts: trace.posts.length,
  }, { qualified: false, disabled: true, posts: 0 });
});
