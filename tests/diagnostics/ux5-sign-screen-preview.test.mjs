// node --test tests/diagnostics/ux5-sign-screen-preview.test.mjs
// Exercise the real sign screen and client. Only identity and HTTP are synthetic.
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
const controlCredential = id(3);
const created = "2026-12-01T00:00:00Z";
const original = {
  id: id(10), tenant_id: id(11), report_id: id(12), version_number: 2, version: 4,
  created_at: created, updated_at: created, frozen_at: created, signed_at: null,
  state: "ready_to_sign", allowed_actions: ["request_analyst_signature"],
  source_candidate_id: id(13), source_artifact_ref: { system: "pantheon", external_id: "synthetic", kind: "report" },
  report_asset_id: id(14), report_content_sha256: "a".repeat(64),
  bundle_manifest_asset_id: id(15), bundle_manifest_sha256: "b".repeat(64),
  required_review_ids: [id(16)], recommendation_version_ids: [id(19)], signed_file_sha256: null, signature_id: null,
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
const replacement = {
  ...original, version: 5, report_content_sha256: "c".repeat(64), bundle_manifest_sha256: "d".repeat(64),
  required_review_ids: [id(21)],
  channel_texts: [{ ...original.channel_texts[0], body: "未閱合成文案", body_sha256: "3".repeat(64) }],
  audience_policy: { ...original.audience_policy, service_codes: ["UNSEEN"], policy_version: "2", audience_policy_sha256: "4".repeat(64) },
};
const path = template.replace(":id", original.id);
const resource = "/api/v1/report-versions/" + original.id;
const accepted = {
  id: id(30), tenant_id: original.tenant_id, subject_id: original.id, purpose: "analyst_report",
  version: 1, status: "pending", allowed_actions: [], created_at: created, updated_at: created,
  expires_at: original.valid_until, provider_session_ref: "synthetic", redirect_url: "https://provider.invalid/",
};
const problem = (status, code) => ({
  type: "about:blank", title: code, status, code, detail: "合成拒絕", retryable: status === 503, correlation_id: id(status),
});
const packaged = row => ({
  report_version_id: row.id, version: row.version, version_number: row.version_number, report_id: row.report_id,
  review_case_id: id(70), title: "合成研究報告",
  instrument_refs: [{ market: "TEST", instrument_code: "SYN", instrument_type: "equity" }],
  state: row.state, report_text: "合成報告全文",
  decisions: [{
    recommendation_version_id: id(19), action: "entry", rationale: "合成理由",
    valid_from: created, valid_until: row.valid_until,
    messages: row.channel_texts.map(item => ({
      channel: item.channel, body: item.body, template_version: item.template_version,
    })),
  }],
  attachments: [
    { role: "common_research", name: "正式研究報告", published: true, artifact: null },
    { role: "internal_source", name: "來源證據 1", published: false, artifact: null },
  ],
  common_reading: null, reviews: [], missing_reviews: [], blockers: [],
  signing_method: { kind: "provider_session", synthetic: true, policy_status: "pending_approval" },
});
const outcomes = row => ({
  report_version_id: row.id, version_number: row.version_number, report_id: row.report_id, review_case_id: id(70),
  title: "合成研究報告", state: row.state,
  report_content_sha256: row.report_content_sha256, bundle_manifest_sha256: row.bundle_manifest_sha256,
  checked_at: created,
  signature: {
    state: "waiting", can_query: true, can_retry: false, revoked_at: null, evidence: null,
    attempts: [{
      signature_request_id: id(30), state: "waiting", signer_id: identity.actor_id,
      requested_at: created, expires_at: row.valid_until, reason_code: null, last_queried_at: null, receipts: [],
    }],
  },
  reading: {
    state: "not_ready", report_stored: true, published: false, readable: false,
    recipient_count: 0, stopped_count: 0, published_at: null, publication_ids: [], failure_code: null,
  },
  delivery: {
    waiting_count: 1,
    items: [{
      recommendation_version_id: id(19), publication_id: null, state: "waiting_basis",
      delivered: 0, unknown: 0, failed: 0, stopped: 0, waiting: 0,
    }],
  },
  blocker: null, timeline: [],
});
const confirm = () => [...document.querySelectorAll("button")].find(b => b.textContent.startsWith("確認簽署"));
const field = label => [...document.querySelectorAll("dt")].find(dt => dt.textContent === label)?.nextElementSibling.textContent;

function snapshot(row) {
  const { id, version, report_content_sha256, bundle_manifest_sha256, required_review_ids } = row;
  return { id, version, etag: `"${version}"`, report_content_sha256, bundle_manifest_sha256, required_review_ids,
    text: row.channel_texts[0].body, audience: row.audience_policy.service_codes };
}

async function mount(t, { first = original, roles = identity.roles, afterClick = first, recheck = afterClick, conflict = false } = {}) {
  const actor = { ...identity, roles };
  const app = createRoot(document.querySelector("main"));
  const reads = [], posts = [];
  const trace = { reads, posts };
  let fault, current = first;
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
        const phase = posts.length ? "reload" : trace.activation ? "confirm" : "preview";
        if (phase === "confirm") current = reads.length === trace.activation.priorReads ? afterClick : recheck;
        if (current.status) {
          reads.push({ phase, status: current.status, code: current.code });
          return Response.json(current, { status: current.status });
        }
        const read = { phase, ...snapshot(current), state: current.state };
        reads.push(read);
        return Response.json(current, { headers: { ETag: read.etag } });
      }
      if (method === "GET" && url === "/api/v1/people/work-items?report_version_id=" + original.id) {
        // The query names no credential. The backend always answers with the one it approved for this person and version.
        return Response.json({ items: [], policy: {}, signing_qualification: {
          qualified: true, blocking_reason: null, tenant_id: current.tenant_id, actor_id: actor.actor_id,
          report_version_id: current.id, report_revision: current.version, credential_id: controlCredential,
          valid_until: original.valid_until, service_scope: { role: "analyst_signer", purpose: "analyst_report",
            classification: "research_confidential", resource_id: current.id },
        } });
      }
      if (method === "GET" && url === resource + "/signing-package") {
        return Response.json(packaged(current));
      }
      if (method === "GET" && url === resource + "/signing-candidates") {
        return Response.json({ items: [] });
      }
      if (method === "GET" && url === resource + "/signing-outcome") {
        if (current.status) return Response.json(current, { status: current.status });
        return Response.json(outcomes(current));
      }
      if (method === "GET" && url.startsWith("/api/v1/operations/recovery")) {
        return Response.json({ items: [] });
      }
      assert.equal(method, "POST");
      assert.equal(url, resource + "/signature");
      const body = JSON.parse(init.body);
      const status = body.credential_id !== controlCredential ? 403 : conflict ? 412 : 202;
      posts.push({ url, ifMatch: headers.get("If-Match"), body, status });
      assert.ok(headers.get("Idempotency-Key") && headers.get("X-Correlation-Id"));
      if (status === 403) return Response.json(problem(403, "qualification_invalid"), { status });
      if (status === 412) {
        current = replacement;
        return Response.json({ ...problem(412, "version_conflict"), current_version: current.version }, { status });
      }
      current = { ...current, version: current.version + 1, state: "signature_pending", allowed_actions: [] };
      return Response.json(accepted, { status, headers: { ETag: '"1"', "Idempotency-Replayed": "false" } });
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
  const lookup = [...document.querySelectorAll("button")].find(b => /^(重新)?查詢(本人)?簽署資格$/.test(b.textContent));
  if (value && lookup) await act(() => lookup.click());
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
    checked: document.querySelector('input[type="checkbox"]')?.checked ?? null,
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
  trace.activation = { checked: checkbox?.checked ?? null, disabled: button.disabled, title: button.title,
    priorReads: trace.reads.length };
  assert.equal(trace.posts.length, 0);
  await act(() => button.click());
}

async function preview(t, options) {
  const trace = await mount(t, options);
  await enter(controlCredential);
  inspect(trace);
  return trace;
}

test("W03 unknown qualification: entering a UUID must not qualify the person or enable a first POST", async t => {
  const trace = await mount(t);
  assert.match(field("有效資格"), /資格未確認/);
  assert.equal(confirm().disabled, true);
  await enter(unknownCredential);
  inspect(trace);
  await activate(trace);
  if (trace.posts.length) assert.match(document.querySelector('[role="alert"]').textContent, /qualification_invalid/);
  assert.deepEqual({
    qualified: trace.preview.qualification.includes("資格有效"),
    disabled: trace.activation.disabled, posts: trace.posts.length,
  }, { qualified: false, disabled: true, posts: 0 });
});

function expectedPost({ etag, report_content_sha256, bundle_manifest_sha256, required_review_ids }, status = 202) {
  return {
    url: resource + "/signature", ifMatch: etag, status,
    body: { credential_id: controlCredential, report_content_sha256, bundle_manifest_sha256, required_review_ids,
      signing_intent_confirmed: true },
  };
}

// Change the response only after the click, then keep it stable across all rechecks.
// Fixed-CAS digest and review probes isolate each field independently of If-Match.
for (const key of ["version", "report_content_sha256", "bundle_manifest_sha256", "required_review_ids", "whole package"]) {
  test("W04 first signature must stop for review after a change to " + key, async t => {
    const next = key === "whole package" ? replacement : { ...original, [key]: replacement[key] };
    const trace = await preview(t, { afterClick: next });
    await activate(trace);
    const read = trace.reads.find(item => item.phase === "confirm");
    assert.ok(read, "The version change was never observed. Check the credential and screen prerequisites.");
    assert.notDeepEqual(expectedPost(read), expectedPost(trace.preview), "The changed response must differ from the preview");
    for (const post of trace.posts) {
      assert.deepEqual(post, expectedPost(trace.preview), "First POST substituted data after the preview");
    }
    assert.equal(trace.posts.length, 0, "The first click must not send an unreviewed package");
  });
}

test("control: unchanged preview sends the exact five fields once and reloads after synthetic 202", async t => {
  const trace = await preview(t);
  await activate(trace);
  assert.deepEqual(trace.posts, [expectedPost(trace.preview)]);
  assert.equal(trace.reads.at(-1).phase, "reload");
  assert.equal(confirm().disabled, true);
});

test("control: read permission alone cannot enable the signature action", async t => {
  const trace = await preview(t, { roles: ["analyst"], first: { ...original, allowed_actions: [] } });
  await activate(trace);
  assert.equal(trace.activation.disabled, true);
  assert.match(trace.activation.title, /不允許簽署/);
  assert.equal(trace.reads.length, 1);
  assert.equal(trace.posts.length, 0);
});

test("control: clearing the credential restores unknown status and blocks a click", async t => {
  const trace = await preview(t);
  await enter("");
  assert.match(field("有效資格"), /資格未確認/);
  await activate(trace);
  assert.equal(trace.activation.disabled, true);
  assert.equal(trace.reads.length, 1);
  assert.equal(trace.posts.length, 0);
});

test("control: viewing the package and entering a credential without confirmation never submits", async t => {
  const trace = await preview(t);
  const checkbox = document.querySelector('input[type="checkbox"]');
  if (checkbox) {
    assert.equal(checkbox.checked, false);
    assert.equal(confirm().disabled, true);
    await act(() => confirm().click());
  }
  assert.equal(trace.reads.length, 1);
  assert.equal(trace.posts.length, 0);
});

for (const [status, code, message] of [[403, "access_denied", /無權限/], [503, "read_failed", /read_failed/]]) {
  test("control: initial GET " + status + " exposes no preview or signature action", async t => {
    const trace = await mount(t, { first: problem(status, code) });
    await enter(controlCredential);
    assert.match(document.querySelector('[role="alert"]').textContent, message);
    assert.equal(document.body.textContent.includes(original.report_content_sha256), false);
    assert.equal(confirm(), undefined);
    assert.equal(trace.posts.length, 0);
  });
}

test("control: a failed confirmation GET shows the error and cannot POST", async t => {
  const trace = await preview(t, { afterClick: problem(503, "read_failed") });
  await activate(trace);
  assert.match(document.querySelector('[role="alert"]').textContent, /read_failed/);
  assert.equal(trace.reads.at(-1).status, 503);
  assert.equal(trace.posts.length, 0);
});

test("control: drift only at the API recheck is rejected before POST", async t => {
  const trace = await preview(t, { recheck: replacement });
  await activate(trace);
  assert.deepEqual(trace.reads.map(row => row.version), [4, 4, 5]);
  assert.match(document.querySelector('[role="alert"]').textContent, /請重新檢視/);
  assert.equal(trace.posts.length, 0);
});

test("control: a 412 at dispatch reports the conflict without automatically signing again", async t => {
  const trace = await preview(t, { conflict: true });
  await activate(trace);
  trace.conflict = {
    alert: document.querySelector('[role="alert"]')?.textContent,
    reload: [...document.querySelectorAll("button")].some(b => b.textContent.includes("重載版本")),
    checked: document.querySelector('input[type="checkbox"]')?.checked ?? null,
    disabled: confirm()?.disabled,
  };
  assert.match(trace.conflict.alert, /version_conflict|版本衝突/);
  assert.deepEqual(trace.posts, [expectedPost(trace.preview, 412)]);
});
