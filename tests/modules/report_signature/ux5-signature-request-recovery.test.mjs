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

// Transfer only sessionStorage strings. Each document evaluates a new API module.
function tab(t) {
  let previous;
  const posts = [];
  const provider = {
    posts, sessions: [],
    read: id => Response.json({
      id, report_id: report, tenant_id: tenant, version: 4, state: "ready_to_sign",
      allowed_actions: ["request_analyst_signature"], report_content_sha256: body.report_content_sha256,
      bundle_manifest_sha256: body.bundle_manifest_sha256, required_review_ids: body.required_review_ids,
    }, { headers: { ETag: '"4"' } }),
    post(request) {
      if (this.sessions.length) return problem(412, "version_conflict");
      this.sessions.push({ id: crypto.randomUUID(), ...request });
      throw new TypeError("lost response");
    },
  };
  function reload() {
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
        const request = { path, body: init.body, key: headers.get("Idempotency-Key"),
          etag: headers.get("If-Match"), correlation: headers.get("X-Correlation-Id") };
        posts.push(request);
        return provider.post(request);
      }
      return provider.read(path.split("/").at(-1));
    };
    const client = () => new window.M07.FetchM07Api("/api/v1", fetcher);
    return { client, storage: window.sessionStorage };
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
