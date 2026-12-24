import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error", configFile: false,
  build: { write: false, lib: { entry: "src/features/report_signature/api.ts", formats: ["iife"], name: "M07" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const { FetchM07Api } = Function(script + "\nreturn M07")();
const actor = crypto.randomUUID(), credential = crypto.randomUUID();
const evidence = {
  tenant_id: crypto.randomUUID(), actor_id: actor, credential_id: credential, report_id: crypto.randomUUID(),
  report_version_id: crypto.randomUUID(), version: 4, version_number: 2,
  report_content_sha256: "a".repeat(64), bundle_manifest_sha256: "b".repeat(64),
  audience_policy_sha256: "c".repeat(64), required_review_ids: [crypto.randomUUID()],
  channels: [{ channel: "sms", body_sha256: "d".repeat(64), recommendation_version_ids: ["rev"] }],
  recommendation_version_ids: ["rev"], qualification: "valid",
};
function reviewed() {
  const { actor_id, credential_id, report_version_id, channels, audience_policy_sha256, qualification, ...rest } = evidence;
  return { etag: '"4"', replayed: false, value: structuredClone({
    ...rest, id: report_version_id, channel_texts: channels, audience_policy: { audience_policy_sha256 },
  }) };
}
const reply = (changes, ETag = '"4"') => Response.json({ ...evidence, ...changes }, { headers: { ETag } });

for (const qualification of ["valid", "invalid", "unknown"]) {
  test("one read-only request preserves reviewed evidence and " + qualification, async () => {
    const calls = [], original = reviewed();
    const api = new FetchM07Api("/api/v1", async (...args) => {
      calls.push(args);
      return reply({ qualification });
    });
    const result = await api.previewSigning(original, actor, credential);
    assert.deepEqual(result, { value: { ...evidence, qualification }, etag: '"4"', replayed: false });
    assert.deepEqual(original, reviewed());
    assert.equal(calls.length, 1);
    const [[url, init]] = calls;
    assert.equal(url, "/api/v1/report-versions/" + original.value.id + "/signing-preview");
    assert.equal(init.method, "POST");
    assert.equal(init.headers["If-Match"], original.etag);
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.cache, "no-store");
    assert.deepEqual(JSON.parse(init.body), { credential_id: credential });
  });
}

for (const key of Object.keys(evidence)) {
  test("reject changed " + key, async () => {
    const api = new FetchM07Api("", async () => reply({ [key]: Array.isArray(evidence[key]) ? [] : "different" }));
    await assert.rejects(api.previewSigning(reviewed(), actor, credential), /重新核對/);
  });
}

test("missing or newer ETag and stale server response never cause a latest-version read", async () => {
  let calls = 0;
  const api = new FetchM07Api("", async () => {
    calls++;
    if (calls === 3) return Response.json({ status: 412, detail: "stale" }, { status: 412 });
    return reply({}, calls === 1 ? "" : '"5"');
  });
  await assert.rejects(api.previewSigning({ ...reviewed(), etag: "" }, actor, credential), /重新核對/);
  assert.equal(calls, 0);
  await assert.rejects(api.previewSigning(reviewed(), actor, credential), /重新核對/);
  await assert.rejects(api.previewSigning(reviewed(), actor, credential), /重新核對/);
  await assert.rejects(api.previewSigning(reviewed(), actor, credential), /stale/);
  assert.equal(calls, 3);
});

test("mutating the original preview while waiting requires a new review", async () => {
  const original = reviewed();
  const api = new FetchM07Api("", async () => {
    original.value.required_review_ids.pop();
    return reply({});
  });
  await assert.rejects(api.previewSigning(original, actor, credential), /重新核對/);
});
