// node --test tests/modules/report_signature/ux5-signature-request-recovery.test.mjs
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error", configFile: false,
  build: { write: false, lib: { entry: "src/features/report_signature/api.ts", formats: ["iife"], name: "M07" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const version = crypto.randomUUID(), report = crypto.randomUUID(), tenant = crypto.randomUUID();
const body = {
  report_content_sha256: "a".repeat(64), bundle_manifest_sha256: "b".repeat(64),
  credential_id: crypto.randomUUID(), required_review_ids: [crypto.randomUUID()], signing_intent_confirmed: true,
};
const key = () => "request_analyst_signature:" + crypto.randomUUID();
const url = id => "/api/v1/report-versions/" + id;
const problem = (status, code) => Response.json({
  status, code, detail: "合成拒絕", retryable: false, correlation_id: crypto.randomUUID(),
}, { status });
const recovery = "/api/v1/operations/recovery";
const accepted = (patch = {}, replay = "false") => Response.json({
  id: crypto.randomUUID(), version: 1, purpose: "analyst_report", tenant_id: tenant, subject_id: version,
  provider_session_ref: "synthetic-session", redirect_url: "https://provider.invalid/",
  status: "pending", allowed_actions: [], created_at: "2026-12-16T12:34:00Z",
  updated_at: "2026-12-16T12:34:00Z", expires_at: "2026-12-16T12:44:00Z", ...patch,
}, { status: 202, headers: { ETag: '"1"', "Idempotency-Replayed": replay } });
const unknown = /請先查明原筆/;
const send = (api, changes = {}) => api.requestSignature(changes.version ?? version, changes.etag ?? '"4"',
  changes.body ?? body, changes.key ?? key());

// Transfer only sessionStorage strings. Each document evaluates a new API module.
function tab(t) {
  let previous;
  const posts = [];
  const provider = {
    posts, sessions: [], reads: [], row: {}, detail: {},
    read(id, actor) {
      if (!actor) return problem(401, "authentication_required");
      return Response.json({
        id, report_id: report, tenant_id: actor === "other-tenant" ? otherTenant : tenant, version: 4, state: "ready_to_sign",
        allowed_actions: ["request_analyst_signature"], report_content_sha256: body.report_content_sha256,
        bundle_manifest_sha256: body.bundle_manifest_sha256, required_review_ids: body.required_review_ids, ...this.row,
      }, { headers: { ETag: '"' + (this.row.version ?? 4) + '"' } });
    },
    lookup(path, actor) {
      const session = this.sessions[0];
      const row = { kind: "signature", id: session.id, related_id: version, correlation_id: session.correlation,
        state: "waiting", domain_state: "pending", version: 1, allowed_actions: ["query_original"] };
      if (path === recovery + "?kind=signature&q=" + version) {
        return Response.json({ items: actor === session.actor ? [row] : [], next_after: null, ...this.page });
      }
      if (path !== recovery + "/" + session.id + "?kind=signature" || actor !== session.actor) {
        return problem(404, "recovery_original_not_found");
      }
      return Response.json({ ...row, timeline: [], ...this.detail }, { headers: { ETag: '"1"' } });
    },
    post(request) {
      if (this.sessions.length) return problem(412, "version_conflict");
      this.sessions.push({ id: crypto.randomUUID(), ...request });
      throw new TypeError("lost response");
    },
  };
  const otherTenant = crypto.randomUUID();
  function reload(actor = "signer") {
    const entries = previous ? Object.entries(previous.sessionStorage) : [];
    previous?.close();
    const { window } = new JSDOM("", { url: "https://admin.invalid/", runScripts: "outside-only" });
    previous = window;
    t.after(() => window.close());
    for (const [k, v] of entries) window.sessionStorage.setItem(k, v);
    window.eval(script);
    const fetcher = async (path, init = {}) => {
      if (init.method === "POST") {
        const headers = new Headers(init.headers);
        const request = { actor, path, body: init.body, key: headers.get("Idempotency-Key"),
          etag: headers.get("If-Match"), correlation: headers.get("X-Correlation-Id") };
        posts.push(request);
        return provider.post(request);
      }
      provider.reads.push({ actor, path, init });
      if (path.startsWith(recovery)) return provider.lookup(path, actor);
      return provider.read(path.split("/").at(-1), actor);
    };
    const client = () => new window.M07.FetchM07Api("/api/v1", fetcher);
    return { client, storage: window.sessionStorage, window };
  }
  return { provider, reload };
}

test("accepted POST loses its response, a fresh caller key must never reach M07", async t => {
  const { provider, reload } = tab(t);
  const { client } = reload();
  const original = key();
  await assert.rejects(client().requestSignature(version, '"4"', body, original));
  assert.equal(provider.sessions.length, 1);
  assert.equal(provider.sessions[0].path, url(version) + "/signature");
  await assert.rejects(client().requestSignature(version, '"4"', body, key()));
  assert.deepEqual(provider.posts.map(post => post.key), [original]);
});

test("snapshot precedes dispatch, concurrent clicks and another document cannot replace it", async t => {
  const { provider, reload } = tab(t);
  const { storage, client } = reload();
  const draft = structuredClone(body);
  const firstKey = key();
  let atDispatch;
  const gate = Promise.withResolvers();
  const started = Promise.withResolvers();
  provider.post = () => {
    atDispatch = storage.getItem(storage.key(0));
    started.resolve();
    return gate.promise;
  };
  const first = send(client(), { body: draft, key: firstKey });
  draft.required_review_ids[0] = crypto.randomUUID();
  await assert.rejects(send(client()), unknown);
  await started.promise;
  const saved = JSON.parse(atDispatch);
  assert.equal(saved.reportVersionId, version);
  assert.equal(saved.key, firstKey);
  assert.equal(saved.etag, '"4"');
  assert.equal(saved.body, JSON.stringify(body));
  assert.equal(saved.body, provider.posts[0].body);
  assert.equal(saved.correlation, provider.posts[0].correlation);
  assert.ok(saved.correlation && Number.isFinite(Date.parse(saved.sent)));
  assert.equal(provider.posts[0].etag, saved.etag);
  await assert.rejects(client().recoverSignatureRequest(version), unknown);
  const next = reload();
  assert.equal(provider.posts.length, 1);
  await assert.rejects(send(next.client()), unknown);
  gate.reject(new TypeError("connection lost"));
  await assert.rejects(first, unknown);
  assert.equal(next.storage.getItem(next.storage.key(0)), atDispatch);
  assert.equal(provider.posts.length, 1);
});

test("unresolved report blocks changed ID, ETag, hashes, credential and reviews across reload", async t => {
  const { provider, reload } = tab(t);
  const first = reload();
  await assert.rejects(send(first.client()), unknown);
  const raw = Object.entries(first.storage);
  const { storage, client } = reload();
  provider.row = { version: 5 };
  const changes = [
    { version: crypto.randomUUID() }, { etag: '"5"' }, { key: provider.posts[0].key },
    ...[{ report_content_sha256: "c".repeat(64) }, { bundle_manifest_sha256: "d".repeat(64) },
      { credential_id: crypto.randomUUID() }, { required_review_ids: [crypto.randomUUID()] },
      { signing_intent_confirmed: false }].map(patch => ({ body: { ...body, ...patch } })),
  ];
  for (const change of changes) await assert.rejects(send(client(), change), unknown);
  assert.deepEqual(Object.entries(storage), raw);
  assert.equal(provider.posts.length, 1);
  assert.equal(provider.reads.some(row => row.path.startsWith(recovery)), false);
});

test("explicit GET finds only the original and can follow it after it leaves the queue", async t => {
  const { provider, reload } = tab(t);
  await assert.rejects(send(reload().client()), unknown);
  const { id, correlation } = provider.sessions[0];
  provider.row = { state: "signature_pending", version: 5, allowed_actions: [] };
  const second = reload();
  const api = second.client();
  const waiting = await api.recoverSignatureRequest(version);
  assert.equal(waiting.id, id);
  assert.equal(waiting.correlation_id, correlation);
  assert.equal(waiting.state, "waiting");
  assert.equal(second.storage.length, 1);
  provider.detail = { state: "unknown", last_lookup: { state: "succeeded" } };
  assert.equal((await api.recoverSignatureRequest(version)).state, "unknown");
  await assert.rejects(send(api, { etag: '"5"' }), unknown);
  provider.row = { version: 6, state: "signed", signature_id: crypto.randomUUID(), allowed_actions: [] };
  provider.page = { items: [] };
  provider.detail = { state: "succeeded", domain_state: "verified", allowed_actions: [] };
  const last = reload();
  const result = await last.client().recoverSignatureRequest(version);
  assert.equal(result.id, id);
  assert.equal(result.domain_state, "verified");
  assert.equal(last.storage.length, 0);
  assert.equal(await last.client().recoverSignatureRequest(version), null);
  assert.equal(provider.reads.filter(row => row.path.startsWith(recovery + "?")).length, 1);
  assert.deepEqual(provider.posts.map(row => row.path), [url(version) + "/signature"]);
  assert.equal(provider.sessions.length, 1);
});

test("another signer, tenant and signed-out read cannot replay, recover or clear the original", async t => {
  const { provider, reload } = tab(t);
  const first = reload();
  await assert.rejects(send(first.client()), unknown);
  const raw = Object.entries(first.storage);
  provider.row = { state: "signature_pending", version: 5, allowed_actions: [] };
  for (const actor of ["second-signer", "other-tenant", null]) {
    const other = reload(actor);
    const api = other.client();
    if (actor === "other-tenant") assert.equal(await api.recoverSignatureRequest(version), null);
    else await assert.rejects(api.recoverSignatureRequest(version));
    await assert.rejects(send(api));
    assert.deepEqual(Object.entries(other.storage), raw);
    const trace = JSON.stringify(provider.reads.filter(read => read.actor === actor));
    for (const privateValue of [provider.sessions[0].key, provider.sessions[0].correlation, body.credential_id]) {
      assert.ok(!trace.includes(privateValue));
    }
  }
  const owner = reload();
  assert.equal((await owner.client().recoverSignatureRequest(version)).id, provider.sessions[0].id);
  await assert.rejects(reload("second-signer").client().recoverSignatureRequest(version));
  assert.equal(provider.posts.length, 1);
});

test("no receipt, unauthorized lookup, ambiguous or mismatched evidence never unlocks a new key", async t => {
  const { provider, reload } = tab(t);
  const { client, storage } = reload();
  const api = client();
  await assert.rejects(send(api), unknown);
  const raw = Object.entries(storage);
  const recover = () => api.recoverSignatureRequest(version);
  await assert.rejects(recover(), unknown); // same version cannot prove acceptance
  provider.row = { version: 5, report_content_sha256: "c".repeat(64) };
  await assert.rejects(recover(), unknown);
  provider.row = { version: 5, state: "signature_pending" };
  const lookup = provider.lookup;
  provider.lookup = () => problem(403, "revoked");
  await assert.rejects(recover(), /合成拒絕/);
  provider.lookup = lookup;
  const session = provider.sessions[0];
  const match = { id: session.id, kind: "signature", related_id: version, correlation_id: session.correlation };
  for (const page of [{ items: [] }, { items: [match, match] }, { next_after: "another" }]) {
    provider.page = page;
    await assert.rejects(recover(), unknown);
  }
  provider.page = {};
  for (const detail of [{ related_id: crypto.randomUUID() }, { correlation_id: crypto.randomUUID() },
    { state: "failed", domain_state: "pending" }, { version: 2 },
    { state: "succeeded", domain_state: "verified" }, { state: "failed", domain_state: "failed" }]) {
    provider.detail = detail;
    await assert.rejects(recover(), unknown);
  }
  await assert.rejects(send(api, { etag: '"5"' }), unknown);
  assert.deepEqual(Object.entries(storage), raw);
  assert.equal(provider.posts.length, 1);
});

test("a definite M07 rejection permits explicit correction, 202 returns the existing API shape", async t => {
  const { provider, reload } = tab(t);
  const { client, storage, window } = reload();
  const api = client();
  provider.post = () => problem(403, "qualification_invalid");
  await assert.rejects(send(api), error => error instanceof window.M07.M07ApiError &&
    error.problem.code === "qualification_invalid");
  assert.equal(storage.length, 0);
  provider.post = () => accepted();
  const corrected = { ...body, credential_id: crypto.randomUUID() };
  const result = await send(api, { body: corrected });
  assert.equal(result.value.status, "pending");
  assert.equal(result.replayed, false);
  assert.equal(result.etag, '"1"');
  assert.equal(storage.length, 0);
  assert.equal(provider.posts.length, 2);
  assert.notEqual(provider.posts[0].key, provider.posts[1].key);
  assert.equal(provider.posts[1].body, JSON.stringify(corrected));
});

test("only a definite failure of the original releases the next explicit signature", async t => {
  const { provider, reload } = tab(t);
  const { client, storage } = reload();
  await assert.rejects(send(client()), unknown);
  provider.row = { version: 6 };
  provider.detail = { state: "failed", domain_state: "failed" };
  assert.equal((await client().recoverSignatureRequest(version)).state, "failed");
  assert.equal(storage.length, 0);
  assert.equal(provider.posts.length, 1);
  provider.post = () => accepted();
  await send(client(), { etag: '"6"' });
  assert.equal(provider.posts[1].etag, '"6"');
  assert.notEqual(provider.posts[1].key, provider.posts[0].key);
});

test("timeouts, dependency errors and invalid receipts leave the original locked", async t => {
  for (const response of [problem(503, "unavailable"), problem(408, "timeout"), problem(409, "idempotency_conflict"),
    new Response("not JSON", { status: 422 }), Response.json({}, { status: 202 }),
    accepted({ tenant_id: crypto.randomUUID() }), accepted({ subject_id: crypto.randomUUID() }),
    accepted({ purpose: "customer_application" }), accepted({}, "missing"),
    accepted({ provider_session_ref: null }), problem(422, { invalid: true })]) {
    const { provider, reload } = tab(t);
    provider.post = () => response;
    await assert.rejects(send(reload().client()), unknown);
    await assert.rejects(send(reload().client()), unknown);
    assert.equal(provider.posts.length, 1);
  }
});

test("a delayed completion cannot release a different attempt", async t => {
  const { provider, reload } = tab(t);
  const { client, storage } = reload();
  let replaced;
  provider.post = () => {
    const slot = storage.key(0);
    replaced = JSON.stringify({ ...JSON.parse(storage.getItem(slot)), key: key(), correlation: crypto.randomUUID() });
    storage.setItem(slot, replaced);
    return accepted();
  };
  await assert.rejects(send(client()), /分頁/);
  assert.equal(storage.getItem(storage.key(0)), replaced);
  await assert.rejects(send(client()), unknown);
  assert.equal(provider.posts.length, 1);
});

test("storage failures, corrupt envelopes and unauthorized or changed packages fail closed", async t => {
  const { provider, reload } = tab(t);
  const { client, storage, window } = reload();
  const api = client();
  for (const row of [{ allowed_actions: [] }, { version: 5 }, { id: crypto.randomUUID() },
    { report_content_sha256: "c".repeat(64) }, { state: "signed" }]) {
    provider.row = row;
    await assert.rejects(send(api));
  }
  provider.row = {};
  await assert.rejects(send(api, { body: { ...body, unexpected: "do not save" } }));
  assert.equal(storage.length, 0);
  const write = window.Storage.prototype.setItem;
  window.Storage.prototype.setItem = () => { throw new Error("quota"); };
  await assert.rejects(send(api), /分頁/);
  assert.equal(provider.posts.length, 0);
  window.Storage.prototype.setItem = write;
  await assert.rejects(send(api), unknown);
  storage.setItem(storage.key(0), "{");
  await assert.rejects(api.recoverSignatureRequest(version), /分頁/);
  await assert.rejects(send(api), unknown);
  assert.equal(provider.posts.length, 1);
});

test("a completed request absent from the queue needs an independently known, matching original ID", async t => {
  const { provider, reload } = tab(t);
  await assert.rejects(send(reload().client()), unknown);
  provider.row = { version: 6, state: "signed", signature_id: crypto.randomUUID(), allowed_actions: [] };
  provider.page = { items: [] };
  provider.detail = { state: "succeeded", domain_state: "verified", allowed_actions: [] };
  const { storage, client } = reload();
  const api = client();
  await assert.rejects(api.recoverSignatureRequest(version), unknown);
  await assert.rejects(api.recoverSignatureRequest(version, crypto.randomUUID()));
  const id = provider.sessions[0].id;
  provider.detail.correlation_id = crypto.randomUUID();
  await assert.rejects(api.recoverSignatureRequest(version, id), unknown);
  assert.equal(storage.length, 1);
  delete provider.detail.correlation_id;
  assert.equal((await api.recoverSignatureRequest(version, id)).id, id);
  assert.equal(storage.length, 0);
  assert.equal(provider.posts.length, 1);
});
