// node --test tests/modules/report_signature/ux5-sign-screen-qualification.test.mjs
// Mount the real SignScreen and clients. Only identity, HTTP and time are synthetic.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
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
const outDir = await mkdtemp(join(root, "node_modules/.sign-qualification-"));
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
const approved = id(3);
const typed = id(2);
const created = "2026-12-01T00:00:00Z";
const original = {
  id: id(10), tenant_id: id(11), report_id: id(12), version_number: 2, version: 4,
  created_at: created, updated_at: created, frozen_at: created, signed_at: null,
  state: "ready_to_sign", allowed_actions: ["request_analyst_signature"],
  source_candidate_id: id(13), source_artifact_ref: { system: "pantheon", external_id: "synthetic", kind: "report" },
  report_asset_id: id(14), report_content_sha256: "a".repeat(64),
  bundle_manifest_asset_id: id(15), bundle_manifest_sha256: "b".repeat(64),
  required_review_ids: [id(16)], recommendation_version_ids: [id(19)], signed_file_sha256: null, signature_id: null,
  valid_from: created, valid_until: "2099-12-31T00:00:00Z", decision_scope: null,
  channel_texts: [{
    channel: "sms", locale: "zh-TW", body: "已閱合成文案", body_sha256: "1".repeat(64),
    template_version: "1", recommendation_version_ids: [id(19)],
  }],
  audience_policy: {
    policy_id: id(20), policy_version: "1", service_codes: ["PREVIEW"], required_entitlement_state: "active",
    restriction_policy_version: "1", audience_policy_sha256: "2".repeat(64),
  },
};
const changes = {
  version: { version: 5 },
  report_content_sha256: { report_content_sha256: "c".repeat(64) },
  bundle_manifest_sha256: { bundle_manifest_sha256: "d".repeat(64) },
  required_review_ids: { required_review_ids: [id(21)] },
  channel_texts: { channel_texts: [{ ...original.channel_texts[0], body: "未閱合成文案" }] },
  audience_policy: { audience_policy: { ...original.audience_policy, service_codes: ["UNSEEN"] } },
  valid_until: { valid_until: "2098-12-31T00:00:00Z" },
};
const resource = "/api/v1/report-versions/" + original.id;
const qualified = (row, actor = identity) => ({
  qualified: true, blocking_reason: null, tenant_id: row.tenant_id, actor_id: actor.actor_id,
  report_version_id: row.id, report_revision: row.version, credential_id: approved, valid_until: "2099-01-01T00:00:00+00:00",
  service_scope: { role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential", resource_id: row.id },
});
const answer = signing_qualification => Response.json({ items: [], policy: {}, signing_qualification });
const refusal = (status, code, extra) => Response.json({
  type: "about:blank", title: code, status, code, detail: "合成拒絕", retryable: status === 503, correlation_id: id(status), ...extra,
}, { status });
const reply = (row, etag = `"${row.version}"`) => Response.json(row, { headers: { ETag: etag } });
const accepted = () => Response.json({
  id: id(30), tenant_id: original.tenant_id, subject_id: original.id, purpose: "analyst_report",
  version: 1, status: "pending", allowed_actions: [], created_at: created, updated_at: created,
  expires_at: original.valid_until, provider_session_ref: "synthetic", redirect_url: "https://provider.invalid/",
}, { status: 202, headers: { ETag: '"1"', "Idempotency-Replayed": "false" } });

// What the signer reads before confirming (S07.1), and what became of the request (S07.2).
const packaged = row => ({
  report_version_id: row.id, version: row.version, version_number: row.version_number, report_id: row.report_id, review_case_id: id(70),
  title: "合成研究報告", instrument_refs: [{ market: "TEST", instrument_code: "SYN", instrument_type: "equity" }], state: row.state,
  report_text: "合成報告全文", decisions: [{ recommendation_version_id: id(19), action: "entry", rationale: "合成理由", valid_from: created,
    valid_until: row.valid_until, messages: [{ channel: "sms", body: row.channel_texts[0].body, template_version: "1" }] }],
  attachments: [{ role: "common_research", name: "正式研究報告", published: true, artifact: null }, { role: "internal_source", name: "來源證據 1", published: false, artifact: null }],
  common_reading: null, reviews: [], missing_reviews: [], blockers: [], signing_method: { kind: "provider_session", synthetic: true, policy_status: "pending_approval" },
});
const outcomes = row => ({
  report_version_id: row.id, version_number: row.version_number, report_id: row.report_id, review_case_id: id(70), title: "合成研究報告", state: row.state,
  report_content_sha256: row.report_content_sha256, bundle_manifest_sha256: row.bundle_manifest_sha256, checked_at: created,
  signature: { state: "waiting", can_query: true, can_retry: false, revoked_at: null, evidence: null, attempts: [{ signature_request_id: id(30), state: "waiting",
    signer_id: id(1), requested_at: created, expires_at: row.valid_until, reason_code: null, last_queried_at: null, receipts: [] }] },
  reading: { state: "not_ready", report_stored: true, published: false, readable: false, recipient_count: 0, stopped_count: 0, published_at: null, publication_ids: [], failure_code: null },
  delivery: { waiting_count: 1, items: [{ recommendation_version_id: id(19), publication_id: null, state: "waiting_basis", delivered: 0, unknown: 0, failed: 0, stopped: 0, waiting: 0 }] },
  blocker: null, timeline: [],
});

const button = text => [...document.querySelectorAll("button")].find(b => b.textContent.startsWith(text));
const confirm = () => button("確認簽署");
const lookup = () => button("查詢本人簽署資格") ?? button("重新查詢簽署資格");
const field = label => [...document.querySelectorAll("dt")].find(dt => dt.textContent === label)?.nextElementSibling.textContent;
const checkbox = () => document.querySelector('input[type="checkbox"]');
const credential = () => document.querySelector("section.panel label input");
const reason = () => document.querySelector("#sign-blocked")?.textContent;
const click = element => act(() => element.click());

async function mount(t, options = {}) {
  const app = createRoot(document.querySelector("main"));
  const calls = [];
  let actor, fetcher, mounted = true, unexpected;
  const server = {
    row: original, calls,
    read: row => reply(row),
    qualify: row => answer(qualified(row, actor)),
    sign: () => {
      server.row = { ...server.row, version: 5, state: "signature_pending", allowed_actions: [] };
      return accepted();
    },
    package: row => Response.json(packaged(row)),
    candidates: () => Response.json({ items: [] }),
    outcome: row => Response.json(outcomes(row)),
    count: kind => calls.filter(call => call.kind === kind).length,
    async render(next = identity) {
      if (actor !== next) fetcher = authorizedFetch(next);
      actor = next;
      await act(() => app.render(createElement(SignScreen, {
        path: template.replace(":id", server.row.id), template, identity: actor, fetcher,
      })));
    },
    async unmount() {
      if (mounted) await act(() => app.unmount());
      mounted = false;
    },
    ...options,
  };
  t.after(async () => {
    await server.unmount();
    window.sessionStorage.clear();
    assert.equal(unexpected, undefined);
  });
  t.mock.method(globalThis, "fetch", async (url, init = {}) => {
    const headers = new Headers(init.headers);
    const method = init.method ?? "GET";
    const base = "/api/v1/report-versions/" + server.row.id;
    const kind = method + " " + url === "GET " + base ? "read"
      : method + " " + url === "GET /api/v1/people/work-items?report_version_id=" + server.row.id ? "qualify"
        : method + " " + url === "POST " + base + "/signature" ? "sign"
          : url.startsWith("/api/v1/operations/recovery") ? "recovery" : undefined;
    // Reading pages change nothing. They are kept apart from the calls each case counts.
    const page = { "/signing-package": "package", "/signing-candidates": "candidates", "/signing-outcome": "outcome" }[url.slice(base.length)];
    if (method === "GET" && url.startsWith(base) && page) return server[page](server.row);
    if (!kind) {
      unexpected ??= method + " " + url;
      throw new Error(unexpected);
    }
    calls.push({ kind, url, body: init.body && JSON.parse(init.body), etag: headers.get("If-Match"),
      key: headers.get("Idempotency-Key"), correlation: headers.get("X-Correlation-Id"),
      auth: headers.get("Authorization"), cache: init.cache, signal: init.signal });
    return server[kind](server.row, url);
  });
  await server.render();
  return server;
}

async function enter(value) {
  await act(() => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(credential(), value);
    credential().dispatchEvent(new window.Event("input", { bubbles: true }));
  });
}

function blocked(message) {
  assert.match(field("有效資格"), /資格未確認/);
  assert.equal(document.body.textContent.includes("資格有效"), false);
  assert.equal(checkbox(), null);
  assert.equal(confirm().disabled, true);
  assert.equal(confirm().getAttribute("aria-describedby"), "sign-blocked");
  assert.match(reason(), message);
}

async function consent() {
  assert.equal(field("有效資格"), approved + "（資格有效）");
  assert.equal(checkbox().checked, false);
  assert.equal(confirm().disabled, true);
  await click(checkbox());
  assert.equal(confirm().disabled, false);
}

async function ready(t, options) {
  const server = await mount(t, options);
  await click(lookup());
  await consent();
  return server;
}

function checkOriginal(server) {
  assert.equal(server.count("sign"), 1);
  const post = server.calls.find(call => call.kind === "sign");
  assert.equal(post.etag, '"4"');
  assert.match(post.key, /^request_analyst_signature:/);
  assert.deepEqual(post.body, {
    report_content_sha256: original.report_content_sha256, bundle_manifest_sha256: original.bundle_manifest_sha256,
    credential_id: approved, required_review_ids: original.required_review_ids, signing_intent_confirmed: true,
  });
}

test("typing an ID, even the approved one, neither qualifies nor queries by itself", async t => {
  const server = await mount(t);
  blocked(/資格未確認/);
  for (const value of [typed, approved, ""]) {
    await enter(value);
    blocked(/^目前簽署者資格未確認，暫不能簽署$/);
    await click(confirm());
  }
  assert.deepEqual(server.calls.map(c => c.kind), ["read"]);
});

test("an unapproved ID stays blocked although the person holds another credential", async t => {
  const server = await mount(t);
  await enter(typed);
  await click(lookup());
  blocked(/輸入的憑證未經核定/);
  assert.equal(credential().value, typed);
  await enter("");
  await click(lookup());
  assert.equal(credential().value, approved);
  await consent();
  await enter(typed);
  blocked(/資格未確認/);
  assert.equal(server.count("sign"), 0);
});

test("the approved credential and the reviewed package are sent once", async t => {
  const server = await mount(t);
  await click(lookup());
  assert.match(field("資格期限"), /2099/);
  assert.match(field("資格範圍"), /僅限此報告版本/);
  await consent();
  const submit = confirm();
  await act(() => { submit.click(); submit.click(); });
  assert.deepEqual(server.calls.map(c => c.kind), ["read", "qualify", "read", "qualify", "read", "sign", "read"]);
  checkOriginal(server);
  assert.ok(server.calls.every(c => c.auth === identity.authorization));
  assert.ok(server.calls.filter(c => c.kind === "qualify").every(c => c.cache === "no-store"));
  assert.equal(confirm().disabled, true);
  assert.equal(credential(), null);
  assert.match(document.querySelector("#outcome-title").parentElement.textContent, /簽署處理中.*待依據/);
});

const edit = change => row => {
  const value = qualified(row);
  change(value);
  return answer(value);
};
for (const [name, qualify] of Object.entries({
  "another person": edit(q => { q.actor_id = id(50); }),
  "another tenant": edit(q => { q.tenant_id = id(51); }),
  "another version": edit(q => { q.report_version_id = id(52); }),
  "another revision": edit(q => { q.report_revision = 5; }),
  "another resource": edit(q => { q.service_scope.resource_id = id(53); }),
  "another purpose": edit(q => { q.service_scope.purpose = "customer_application"; }),
  "another role": edit(q => { q.service_scope.role = "analyst"; }),
  "another classification": edit(q => { q.service_scope.classification = "internal"; }),
  "missing scope": edit(q => { delete q.service_scope; }),
  "missing credential": edit(q => { delete q.credential_id; }),
  "deadline without a zone": edit(q => { q.valid_until = "2099-01-01T00:00:00"; }),
  "truthy but not true": edit(q => { q.qualified = "true"; }),
  "contradictory reason": edit(q => { q.blocking_reason = "work_restricted"; }),
  "ordinary work list": () => Response.json({ items: [{ signing_block: null }], policy: {} }),
  "body that is not JSON": () => new Response("<html>"),
})) {
  test("a positive answer for " + name + " is not a qualification", async t => {
    const server = await mount(t, { qualify });
    await click(lookup());
    blocked(/無法核對/);
    assert.equal(server.count("sign"), 0);
  });
}

test("an already expired credential is not a qualification", async t => {
  await mount(t, { qualify: edit(q => { q.valid_until = "2020-01-01T00:00:00Z"; }) });
  await click(lookup());
  blocked(/已逾期/);
});

for (const [blocking_reason, message] of [
  ["version_unavailable", /版本目前不可簽署/], ["work_restricted", /受限，請洽權責人員/], ["credential_unverified", /憑證尚未確認/],
]) {
  test("server reason " + blocking_reason, async t => {
    await mount(t, { qualify: () => answer({ qualified: false, blocking_reason }) });
    await enter(typed);
    await click(lookup());
    blocked(message);
  });
}

const failures = {
  "401": [() => refusal(401, "unauthenticated"), /重新登入/],
  "403": [() => refusal(403, "PEOPLE_WORK_DENIED"), /無權簽署此版本/],
  "403 training": [() => refusal(403, "PEOPLE_TRAINING_EXPIRED_OR_MISSING"), /必要訓練/],
  "404": [() => refusal(404, "PEOPLE_WORK_NOT_FOUND"), /找不到/],
  "503": [() => refusal(503, "PEOPLE_SIGNING_UNAVAILABLE"), /暫時無法使用/],
  "503 not configured": [() => refusal(503, "PEOPLE_POLICY_NOT_CONFIGURED"), /尚未啟用/],
  offline: [() => { throw new TypeError("offline"); }, /無法連線/],
};
for (const [name, [qualify, message]] of Object.entries(failures)) {
  test("repeat lookup clears the earlier qualification on " + name + " and can recover", async t => {
    const server = await ready(t);
    const works = server.qualify;
    server.qualify = qualify;
    await click(lookup());
    blocked(message);
    assert.equal(credential().value, "");
    await click(confirm());
    server.qualify = works;
    await click(lookup());
    await consent();
    assert.equal(server.count("sign"), 0);
  });

  test("lookup at confirmation stops on " + name, async t => {
    const server = await ready(t);
    server.qualify = qualify;
    await click(confirm());
    blocked(message);
    assert.equal(server.count("sign"), 0);
  });
}

test("a lookup that never answers times out, aborts and can be repeated", async t => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: Date.parse("2026-12-24T00:00:00Z") });
  const server = await ready(t);
  const works = server.qualify;
  const late = Promise.withResolvers();
  server.qualify = () => late.promise;
  await click(lookup());
  blocked(/正在查詢/);
  await act(() => t.mock.timers.tick(9_999));
  blocked(/正在查詢/);
  await act(() => t.mock.timers.tick(1));
  blocked(/逾時/);
  assert.equal(server.calls.at(-1).signal.aborted, true);
  await act(() => late.resolve(answer(qualified(original))));
  blocked(/逾時/);
  server.qualify = works;
  await click(lookup());
  await consent();
});

for (const [name, setup] of Object.entries({
  credential: { qualify: edit(q => { q.valid_until = "2026-12-24T01:00:00Z"; }) },
  report: { row: { ...original, valid_until: "2026-12-24T01:00:00Z" } },
})) {
  test("the " + name + " deadline withdraws the qualification", async t => {
    t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: Date.parse("2026-12-24T00:00:00Z") });
    const server = await ready(t, setup);
    await act(() => t.mock.timers.tick(3_599_999));
    assert.equal(confirm().disabled, false);
    await act(() => t.mock.timers.tick(1));
    blocked(/期限已到/);
    await click(confirm());
    assert.equal(server.count("sign"), 0);
  });
}

test("a throttled timer cannot let an expired qualification through", async t => {
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2026-12-24T00:00:00Z") });
  const server = await ready(t, { qualify: edit(q => { q.valid_until = "2026-12-24T01:00:00Z"; }) });
  t.mock.timers.setTime(Date.parse("2026-12-24T01:00:00Z"));
  await click(confirm());
  blocked(/期限已到/);
  assert.deepEqual(server.calls.map(c => c.kind), ["read", "qualify"]);
});

test("a different approved credential at confirmation requires another review", async t => {
  const server = await ready(t);
  server.qualify = edit(q => { q.credential_id = id(4); });
  await click(confirm());
  blocked(/核定憑證已變更/);
  assert.equal(server.count("sign"), 0);
});

for (const [name, change] of Object.entries(changes)) {
  test("a change to " + name + " after reading must be read and confirmed again", async t => {
    const server = await ready(t);
    server.row = { ...original, ...change };
    await click(confirm());
    blocked(/重新檢視/);
    assert.deepEqual(server.calls.map(c => c.kind), ["read", "qualify", "read"]);
    await click(button("重載版本"));
    blocked(/資格未確認/);
    await click(lookup());
    assert.match(checkbox().labels[0].textContent, /重新檢視/);
    await consent();
    assert.equal(server.count("sign"), 0);
    const { version, report_content_sha256, bundle_manifest_sha256, required_review_ids } = server.row;
    await click(confirm());
    const post = server.calls.find(call => call.kind === "sign");
    assert.equal(post.etag, `"${version}"`);
    assert.deepEqual(post.body, { report_content_sha256, bundle_manifest_sha256, required_review_ids,
      credential_id: approved, signing_intent_confirmed: true });
  });
}

test("a change only visible to the last API check is not sent", async t => {
  const server = await ready(t);
  let reads = 0;
  server.read = () => reply(++reads === 1 ? original : { ...original, ...changes.version });
  await click(confirm());
  blocked(/重新檢視/);
  assert.match(document.querySelector('[role="alert"]').textContent, /請重新檢視/);
  assert.equal(server.count("sign"), 0);
});

test("412 at dispatch needs the newer version, a new lookup and a new confirmation", async t => {
  const server = await ready(t);
  server.sign = () => refusal(412, "version_conflict", { current_version: 5 });
  await click(confirm());
  checkOriginal(server);
  blocked(/版本衝突/);
  await click(button("重載版本"));
  blocked(/版本衝突/);
  server.row = { ...original, version: 5 };
  await click(button("重載版本"));
  await click(lookup());
  await consent();
  assert.equal(server.count("sign"), 1);
});

test("a refused signature withdraws the qualification", async t => {
  const server = await ready(t);
  server.sign = () => refusal(403, "qualification_invalid");
  await click(confirm());
  blocked(/資格未確認/);
  assert.match(document.querySelector('[role="alert"]').textContent, /qualification_invalid/);
});

test("a lost reply keeps the original request and only queries it", async t => {
  const server = await ready(t);
  server.sign = () => { throw new TypeError("offline"); };
  await click(confirm());
  checkOriginal(server);
  blocked(/先查詢原筆/);
  assert.equal(lookup(), undefined);
  assert.equal(credential().disabled, true);
  const storage = window.sessionStorage;
  assert.equal(storage.length, 1);
  const raw = storage.getItem(storage.key(0));
  const { etag, key, body, correlation } = JSON.parse(raw);
  const post = server.calls.find(call => call.kind === "sign");
  assert.deepEqual([etag, key, JSON.parse(body), correlation], [post.etag, post.key, post.body, post.correlation]);
  await click(button("查詢原筆簽署"));
  assert.match(document.querySelector('[role="alert"]').textContent, /簽署結果待查/);
  assert.equal(storage.getItem(storage.key(0)), raw);
  const detail = { kind: "signature", id: id(61), version: 2, related_id: original.id, correlation_id: correlation,
    state: "waiting", domain_state: "pending", timeline: [], allowed_actions: [] };
  server.recovery = (_, url) => url.includes("?kind=signature&q=") ? Response.json({ items: [detail], next_after: null }) : reply(detail);
  server.row = { ...original, version: 5, state: "signature_pending", allowed_actions: [] };
  await click(button("查詢原筆簽署"));
  assert.match(document.querySelector("#outcome-title").parentElement.textContent, /簽署處理中/);
  assert.ok(button("查詢原簽署") && !button("返回簽署重試"));
  assert.equal(JSON.parse(storage.getItem(storage.key(0))).requestId, detail.id);
  server.row = { ...original, version: 6, state: "signed", signature_id: id(62), allowed_actions: [] };
  Object.assign(detail, { version: 3, state: "succeeded", domain_state: "verified" });
  server.outcome = row => {
    const value = outcomes(row);
    Object.assign(value.signature, { state: "verified", can_query: false });
    return Response.json(value);
  };
  await click(button("重新載入結果"));
  assert.equal(storage.length, 0);
  assert.equal(confirm().disabled, true);
  assert.equal(server.count("sign"), 1);
});

test("another signer or version starts without credential, qualification or consent", async t => {
  const server = await ready(t);
  await server.render({ ...identity, actor_id: id(50), authorization: "synthetic-second" });
  blocked(/資格未確認/);
  assert.equal(credential().value, "");
  await click(lookup());
  await consent();
  server.row = { ...original, id: id(42) };
  await server.render();
  blocked(/資格未確認/);
  server.row = original;
  await server.render();
  blocked(/資格未確認/);
  assert.equal(server.count("sign"), 0);
});

for (const phase of ["qualify", "read"]) {
  test("leaving during the " + phase + " of a confirmation stops before dispatch", async t => {
    const server = await ready(t);
    const late = Promise.withResolvers();
    const works = server[phase];
    server[phase] = () => late.promise;
    await click(confirm());
    server[phase] = works;
    const { row } = server;
    server.row = { ...original, id: id(42) };
    await server.render();
    await act(() => late.resolve(phase === "read" ? reply(row) : answer(qualified(row))));
    blocked(/資格未確認/);
    assert.equal(server.count("sign"), 0);
  });
}

test("signing out withdraws everything and signing in again needs a new lookup", async t => {
  const server = await ready(t);
  server.read = () => refusal(401, "unauthenticated");
  await server.render(null);
  assert.equal(confirm(), undefined);
  assert.equal(lookup().disabled, true);
  server.read = row => reply(row);
  await server.render();
  blocked(/資格未確認/);
  assert.equal(server.count("sign"), 0);
});

test("a late signature reply does not reach the version opened meanwhile", async t => {
  const server = await ready(t);
  const late = Promise.withResolvers();
  server.sign = () => late.promise;
  await click(confirm());
  checkOriginal(server);
  server.row = { ...original, id: id(42) };
  await server.render();
  await click(lookup());
  await consent();
  await act(() => late.resolve(refusal(412, "version_conflict", { current_version: 5 })));
  assert.equal(confirm().disabled, false);
  assert.equal(document.querySelector('[role="alert"]'), null);
});

test("a late lookup for an edited entry is ignored", async t => {
  const server = await mount(t);
  const late = Promise.withResolvers();
  server.qualify = () => late.promise;
  await click(lookup());
  await enter(typed);
  await act(() => late.resolve(answer(qualified(original))));
  blocked(/資格未確認/);
  assert.equal(credential().value, typed);
});

test("typing the same credential again reuses neither consent nor a late answer", async t => {
  const server = await ready(t);
  await enter(typed);
  await enter(approved);
  blocked(/資格未確認/);
  const late = Promise.withResolvers();
  const works = server.qualify;
  server.qualify = () => late.promise;
  await click(lookup());
  await enter("");
  await enter(approved);
  await act(() => late.resolve(answer(qualified(original))));
  blocked(/資格未確認/);
  server.qualify = works;
  await click(lookup());
  await consent();
  assert.equal(server.count("sign"), 0);
});

for (const phase of ["load", "lookup", "read", "qualify", "sign"]) {
  test("switching away and back ignores the late " + phase, async t => {
    const late = Promise.withResolvers();
    const pending = () => late.promise;
    const server = phase === "load" ? await mount(t, { read: pending }) : await ready(t);
    if (phase === "load") server.read = row => reply(row);
    else {
      const kind = phase === "lookup" ? "qualify" : phase;
      const works = server[kind];
      server[kind] = pending;
      await click(phase === "lookup" ? lookup() : confirm());
      server[kind] = works;
    }
    const sent = server.count("sign");
    assert.equal(sent, phase === "sign" ? 1 : 0);
    server.row = { ...original, id: id(42) };
    await server.render();
    server.row = original;
    await server.render();
    await click(lookup());
    await consent();
    await act(() => late.resolve({
      load: () => reply({ ...original, ...changes.report_content_sha256, version: 5 }),
      lookup: () => refusal(503, "PEOPLE_SIGNING_UNAVAILABLE"),
      read: () => reply(original),
      qualify: () => answer(qualified(original)),
      sign: () => refusal(412, "version_conflict", { current_version: 5 }),
    }[phase]()));
    assert.equal(field("內容雜湊"), original.report_content_sha256);
    assert.equal(confirm().disabled, false);
    assert.equal(document.querySelector('[role="alert"]'), null);
    assert.equal(server.count("sign"), sent);
  });
}

for (const phase of ["lookup", "confirmation"]) {
  test("closing the screen during a " + phase + " discards the answer", async t => {
    const server = phase === "lookup" ? await mount(t) : await ready(t);
    const late = Promise.withResolvers();
    server.qualify = () => late.promise;
    await click(phase === "lookup" ? lookup() : confirm());
    const { length } = server.calls;
    await server.unmount();
    await act(() => late.resolve(answer(qualified(original))));
    assert.equal(confirm(), undefined);
    assert.equal(server.calls.length, length);
    assert.equal(server.count("sign"), 0);
  });
}

test("an answer that arrives after the report deadline does not qualify", async t => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: Date.parse("2026-12-24T00:00:00Z") });
  const late = Promise.withResolvers();
  const server = await mount(t, { row: { ...original, valid_until: "2026-12-24T00:00:01Z" }, qualify: () => late.promise });
  await click(lookup());
  await act(() => t.mock.timers.tick(1_000));
  await act(() => late.resolve(answer(qualified(server.row))));
  blocked(/期限已到/);
  await click(confirm());
  assert.equal(server.count("sign"), 0);
});

for (const [name, options, message] of [
  ["read permission only", { row: { ...original, allowed_actions: [] } }, /不允許簽署/],
  ["an unfrozen version", { row: { ...original, state: "in_review" } }, /覆核或凍結/],
  ["no required reviews", { row: { ...original, required_review_ids: [] } }, /缺任一必要覆核/],
]) {
  test("no lookup with " + name, async t => {
    const server = await mount(t, options);
    assert.equal(lookup().disabled, true);
    blocked(message);
    assert.equal(server.count("qualify"), 0);
  });
}

test("an ETag that does not match the version is never qualified", async t => {
  await mount(t, { read: row => reply(row, '"3"') });
  await click(lookup());
  blocked(/無法核對/);
});
