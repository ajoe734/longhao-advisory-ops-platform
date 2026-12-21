import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const { JSDOM } = require("jsdom");
async function load(entry) {
  const [bundle] = await build({
    root: fileURLToPath(admin), logLevel: "error", configFile: false,
    build: { write: false, lib: { entry: "src/features/report_signature/" + entry + ".ts", formats: ["iife"], name: "M07" } },
  });
  return Function(bundle.output.find(item => item.type === "chunk").code + "\nreturn M07")();
}
const { FetchM07Api, M07ApiError, SignatureRequestUnknown } = await load("api");
const { SigningPreviewSession } = await load("signingPreviewSession");
const id = () => crypto.randomUUID();
const key = () => "request_analyst_signature:" + id();
const path = version => "/api/v1/report-versions/" + version;
const reply = (data, ETag = '"4"') => Response.json(data, { headers: { ETag } });
const conflict = () => Response.json({
  status: 412, code: "version_conflict", retryable: false, correlation_id: id(), current_version: 5, detail: "版本衝突",
}, { status: 412 });

function setup(t) {
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2026-12-31T23:59:59Z") });
  globalThis.window = new JSDOM("", { url: "https://admin.invalid/" }).window;
  t.after(() => { window.close(); delete globalThis.window; });
  const recommendation = id();
  const row = {
    id: id(), report_id: id(), tenant_id: id(), version: 4, version_number: 2,
    state: "ready_to_sign", allowed_actions: ["request_analyst_signature"],
    report_content_sha256: "a".repeat(64), bundle_manifest_sha256: "b".repeat(64),
    required_review_ids: [id(), id()], recommendation_version_ids: [recommendation],
    channel_texts: [{ channel: "sms", body: "已閱", body_sha256: "c".repeat(64), recommendation_version_ids: [recommendation] }],
    audience_policy: { audience_policy_sha256: "d".repeat(64), service_codes: ["test"] },
    decision_scope: { instrument: { instrument_code: "test" } }, valid_until: "2027-01-01T00:00:00Z",
  };
  const actorId = id(), credentialId = id();
  const now = new Date().toISOString();
  const server = {
    calls: [], row,
    preview: evidence => reply(evidence),
    sign: () => Response.json({
      id: id(), purpose: "analyst_report", tenant_id: row.tenant_id, subject_id: row.id, version: 1,
      provider_session_ref: "synthetic", redirect_url: "https://provider.invalid/", status: "pending",
      allowed_actions: [], created_at: now, updated_at: now, expires_at: "2027-01-01T00:00:00Z",
    }, { status: 202, headers: { ETag: '"1"', "Idempotency-Replayed": "false" } }),
  };
  const fetcher = async (url, init) => {
    const headers = new Headers(init.headers);
    const call = { url, method: init.method ?? "GET", body: init.body && JSON.parse(init.body),
      etag: headers.get("If-Match"), key: headers.get("Idempotency-Key"), correlation: headers.get("X-Correlation-Id") };
    server.calls.push(call);
    const current = server.row;
    if (url === path(current.id) + "/signing-preview") {
      return server.preview(structuredClone({
        ...current, actor_id: actorId, credential_id: credentialId, report_version_id: current.id,
        channels: current.channel_texts, audience_policy_sha256: current.audience_policy.audience_policy_sha256,
        qualification: "valid",
      }));
    }
    if (url === path(current.id)) return reply(current, '"' + current.version + '"');
    if (url === path(current.id) + "/signature") return server.sign(call);
    throw new Error(url);
  };
  const api = new FetchM07Api("/api/v1", fetcher);
  const context = { api, actorId, credentialId, signerDisplayName: "合成本人", reportVersionId: row.id,
    reviewed: { value: structuredClone(row), etag: '"4"', replayed: false } };
  const session = new SigningPreviewSession(() => context);
  const previewCall = { url: path(row.id) + "/signing-preview", method: "POST", body: { credential_id: credentialId },
    etag: '"4"', key: null, correlation: null };
  function checkCommand(requestKey) {
    const [preview, read, post] = server.calls;
    assert.equal(server.calls.length, 3);
    assert.deepEqual(preview, previewCall);
    assert.deepEqual(read, { method: "GET", url: path(row.id), body: undefined, etag: null, key: null, correlation: null });
    assert.match(post.correlation, /^[a-f0-9-]{36}$/);
    assert.deepEqual(post, {
      method: "POST", url: path(row.id) + "/signature", etag: '"4"', key: requestKey, correlation: post.correlation,
      body: { report_content_sha256: row.report_content_sha256, bundle_manifest_sha256: row.bundle_manifest_sha256,
        required_review_ids: row.required_review_ids, credential_id: credentialId, signing_intent_confirmed: true },
    });
  }
  return { context, server, session, previewCall, checkCommand, storage: window.sessionStorage };
}

for (const deadline of ["2026-12-31T23:59:59Z", "invalid"]) {
  test("no lookup for expired or unreadable valid_until: " + deadline, async t => {
    const { session, context, server } = setup(t);
    context.reviewed.value.valid_until = deadline;
    assert.equal(await session.preview(), null);
    assert.deepEqual(server.calls, []);
  });
}

test("unchanged valid_until: one millisecond left", async t => {
  const { session, checkCommand } = setup(t);
  const review = await session.preview();
  t.mock.timers.tick(999);
  assert.equal(review.qualification, "valid");
  const original = key();
  assert.equal((await review.submit(true, original)).value.status, "pending");
  checkCommand(original);
});

test("unchanged valid_until: expires during lookup", async t => {
  const { session, server, previewCall } = setup(t);
  const pending = session.preview();
  t.mock.timers.tick(1000);
  assert.equal(await pending, null);
  assert.deepEqual(server.calls, [previewCall]);
});

for (const elapsed of [1000, 1001]) {
  test("unchanged valid_until: confirmation after " + elapsed + " ms", async t => {
    const { session, server, previewCall, storage } = setup(t);
    const review = await session.preview();
    assert.equal(review.qualification, "valid");
    t.mock.timers.tick(elapsed);
    // Confirm without reading qualification again, as a stale screen might.
    await assert.rejects(review.submit(true, key()), /確認已閱/);
    assert.equal(review.qualification, "unknown");
    assert.deepEqual(server.calls, [previewCall]);
    assert.equal(storage.length, 0);
  });
}

test("unchanged valid_until: qualification expires even without a submit", async t => {
  const { session, server, previewCall } = setup(t);
  const review = await session.preview();
  assert.equal(review.qualification, "valid");
  t.mock.timers.tick(1000);
  assert.equal(review.qualification, "unknown");
  await assert.rejects(review.submit(true, key()), /確認已閱/);
  assert.deepEqual(server.calls, [previewCall]);
});

test("only explicit consent sends the exact reviewed package once across rapid clicks", async t => {
  const { session, server, previewCall, checkCommand, storage } = setup(t);
  const review = await session.preview();
  assert.equal(review.qualification, "valid");
  await assert.rejects(review.submit(false, key()), /確認已閱/);
  assert.deepEqual(server.calls, [previewCall]);
  const original = key();
  const first = review.submit(true, original);
  await assert.rejects(review.submit(true, key()), /確認已閱/);
  assert.equal((await first).value.status, "pending");
  checkCommand(original);
  assert.equal(storage.length, 0);
});

for (const qualification of ["invalid", "unknown"]) {
  test(qualification + " cannot sign with a nonempty credential and allowed action", async t => {
    const { session, server, previewCall, storage } = setup(t);
    server.preview = evidence => reply({ ...evidence, qualification });
    const review = await session.preview();
    assert.equal(review.qualification, qualification);
    await assert.rejects(review.submit(true, key()), /確認已閱/);
    assert.deepEqual(server.calls, [previewCall]);
    assert.equal(storage.length, 0);
  });
}

for (const [name, respond] of Object.entries({
  offline: () => { throw new TypeError("offline"); },
  conflict, actor: e => reply({ ...e, actor_id: id() }), credential: e => reply({ ...e, credential_id: id() }),
  version: e => reply({ ...e, report_version_id: id() }), etag: e => reply(e, '"5"'),
})) {
  test("failed refresh revokes previous confirmation: " + name, async t => {
    const { session, server, previewCall, storage } = setup(t);
    const old = await session.preview();
    server.preview = respond;
    await assert.rejects(session.preview(), /offline|版本衝突|重新核對/);
    assert.equal(old.qualification, "unknown");
    await assert.rejects(old.submit(true, key()), /確認已閱/);
    assert.deepEqual(server.calls, [previewCall, previewCall]);
    assert.equal(storage.length, 0);
  });
}

for (const [name, change] of Object.entries({
  logout: c => { c.actorId = ""; },
  actor: c => { c.actorId = id(); },
  identity: c => { c.api = new FetchM07Api("", () => assert.fail("replacement API")); },
  credential: c => { c.credentialId = id(); },
  route: c => { c.reportVersionId = id(); },
  etag: c => { c.reviewed.etag = '"5"'; },
  tenant: (_, v) => { v.tenant_id = id(); },
  report: (_, v) => { v.report_id = id(); },
  edition: (_, v) => { v.version_number++; },
  cas: (_, v) => { v.version++; },
  content: (_, v) => { v.report_content_sha256 = "e".repeat(64); },
  bundle: (_, v) => { v.bundle_manifest_sha256 = "f".repeat(64); },
  recommendation: (_, v) => { v.recommendation_version_ids[0] = id(); },
  channel: (_, v) => { v.channel_texts[0].body = "未閱"; },
  linkage: (_, v) => { v.channel_texts[0].recommendation_version_ids.pop(); },
  audience: (_, v) => { v.audience_policy.service_codes.push("other"); },
  policy: (_, v) => { v.audience_policy.audience_policy_sha256 = "a".repeat(64); },
  decision: (_, v) => { v.decision_scope.instrument.instrument_code = "other"; },
  expiry: (_, v) => { v.valid_until = "2027-01-02T00:00:00Z"; },
  reviews: (_, v) => { v.required_review_ids.reverse(); },
  permission: (_, v) => { v.allowed_actions.pop(); },
})) {
  test("invalidate on " + name + " before the click, even if restored afterwards", async t => {
    const { session, context, server, previewCall, storage } = setup(t);
    const before = { ...context, reviewed: structuredClone(context.reviewed) };
    const review = await session.preview();
    change(context, context.reviewed.value);
    await assert.rejects(review.submit(true, key()), /確認已閱/);
    Object.assign(context, before);
    assert.equal(review.qualification, "unknown");
    await assert.rejects(review.submit(true, key()), /確認已閱/);
    assert.deepEqual(server.calls, [previewCall]);
    assert.equal(storage.length, 0);
  });
}

for (const late of ["valid", "failure"]) {
  test("late " + late + " cannot replace the next case", async t => {
    const { session, context, server, previewCall, storage } = setup(t);
    const pending = Promise.withResolvers();
    let original;
    server.preview = evidence => { original = evidence; return pending.promise; };
    const old = session.preview();
    const version = id();
    server.row = { ...server.row, id: version, report_id: id() };
    context.reportVersionId = version;
    context.reviewed.value = structuredClone(server.row);
    server.preview = e => reply({ ...e, qualification: "invalid" });
    const next = await session.preview();
    if (late === "valid") pending.resolve(reply(original));
    else pending.reject(new Error("late"));
    assert.equal(await old, null);
    assert.equal(next.qualification, "invalid");
    await assert.rejects(next.submit(true, key()), /確認已閱/);
    assert.deepEqual(server.calls, [previewCall, { ...previewCall, url: path(version) + "/signing-preview" }]);
    assert.equal(storage.length, 0);
  });
}

test("same case refresh never revives a previous callback", async t => {
  const { session, server, previewCall } = setup(t);
  const old = await session.preview();
  const fresh = await session.preview();
  await assert.rejects(old.submit(true, key()), /確認已閱/);
  assert.equal(fresh.qualification, "valid");
  session.invalidate();
  assert.equal(fresh.qualification, "unknown");
  assert.deepEqual(server.calls, [previewCall, previewCall]);
});

test("in-place mutation during preview without another lookup", async t => {
  const { session, context, server, previewCall } = setup(t);
  const pending = session.preview();
  context.reviewed.value.channel_texts[0].body = "未閱";
  assert.equal(await pending, null);
  assert.deepEqual(server.calls, [previewCall]);
});

test("recovery preflight sees a newer version and refuses to substitute it", async t => {
  const { session, server, previewCall, storage } = setup(t);
  const review = await session.preview();
  server.row.version++;
  await assert.rejects(review.submit(true, key()), /重新檢視/);
  assert.deepEqual(server.calls, [previewCall, {
    method: "GET", url: path(server.row.id), body: undefined, etag: null, key: null, correlation: null,
  }]);
  assert.equal(storage.length, 0);
});

test("412 consumes consent and propagates the API conflict without retry", async t => {
  const { session, server, checkCommand, storage } = setup(t);
  server.sign = conflict;
  const review = await session.preview();
  const original = key();
  await assert.rejects(review.submit(true, original), e => e instanceof M07ApiError && e.problem.status === 412);
  await assert.rejects(review.submit(true, key()), /確認已閱/);
  checkCommand(original);
  assert.equal(storage.length, 0);
});

test("lost receipt retains one original and blocks even a newly confirmed request", async t => {
  const { session, context, server, checkCommand, storage, previewCall } = setup(t);
  server.sign = () => { throw new TypeError("lost"); };
  const review = await session.preview();
  const original = key();
  await assert.rejects(review.submit(true, original), SignatureRequestUnknown);
  checkCommand(original);
  assert.equal(storage.length, 1);
  const raw = storage.getItem(storage.key(0));
  const stored = JSON.parse(raw);
  assert.equal(stored.key, original);
  assert.equal(stored.etag, '"4"');
  assert.equal(stored.correlation, server.calls[2].correlation);
  assert.deepEqual(JSON.parse(stored.body), server.calls[2].body);
  const next = await session.preview();
  await assert.rejects(next.submit(true, key()), SignatureRequestUnknown);
  await assert.rejects(context.api.recoverSignatureRequest(server.row.id), SignatureRequestUnknown);
  assert.deepEqual(server.calls.slice(3), [previewCall, server.calls[1], server.calls[1]]);
  assert.equal(storage.length, 1);
  assert.equal(storage.getItem(storage.key(0)), raw);
});
