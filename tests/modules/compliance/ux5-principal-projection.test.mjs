import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { createInterface } from "node:readline";
import { after, test } from "node:test";
import { isDeepStrictEqual } from "node:util";

const root = new URL("../../../", import.meta.url);
const source = new URL("apps/admin/src/features/compliance/api.ts", root);
const js = stripTypeScriptTypes(readFileSync(source, "utf8"), { mode: "transform", sourceUrl: source.href });
const { ComplianceApi } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));
const base = "/api/v1/compliance";
const lookup = base + "/command-receipts:lookup";

const child = spawn("python3", ["-B", "-u", "tests/modules/compliance/test_ux5_principal_projection.py"], {
  cwd: root, stdio: ["pipe", "pipe", "inherit"],
  env: { ...process.env, PYTHONPATH: ".:apps/api/src", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
});
const closed = once(child, "close");
after(async () => {
  child.stdin.end();
  assert.equal((await closed)[0], 0);
});
const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
async function receive() {
  const line = await lines.next();
  assert.ok(!line.done, "TestClient exited before replying");
  return JSON.parse(line.value);
}
const records = await receive();

function session(marker) {
  const state = { marker, calls: [], omit: [] };
  state.api = new ComplianceApi(async (url, init) => {
    const { method = "GET", body } = init;
    const headers = Object.fromEntries(new Headers(init.headers));
    assert.equal(init.cache, "no-store");
    assert.deepEqual(headers, method === "GET" ? {} : { "content-type": "application/json" });
    child.stdin.write(JSON.stringify({ marker: state.marker, method, url, headers, body }) + "\n");
    const reply = await receive();
    state.calls.push({ method, url, status: reply.status, body: body && JSON.parse(body) });
    const response = new Response(reply.body, reply);
    for (const name of state.omit) response.headers.delete(name);
    return response;
  });
  return state;
}

function attempt(api, { proof }) {
  const { operation, idempotency_key: key, expected_version, aggregate_id, payload } = proof;
  const policy = operation.endsWith("_policy");
  const create = operation === "create_compliance_material";
  return {
    principal: api.principal, operation, key, body: JSON.stringify(payload),
    version: create ? undefined : expected_version + Number(policy),
    materialId: create || policy ? undefined : aggregate_id,
  };
}

function recover(api, record, original = attempt(api, record)) {
  return api.lookupReceipt(original, (saved, actor) =>
    actor === record.actor && isDeepStrictEqual(saved, record.saved), new AbortController().signal);
}

test("native GET binds the reader for all seven commands, lookup and authorized reread", async () => {
  assert.equal(records.length, 11);
  assert.equal(new Set(records.map(row => row.proof.operation)).size, 7);
  for (const record of records) {
    const { actor, tenant, marker, proof } = record;
    const { api, calls } = session(marker);
    const path = proof.operation.endsWith("_policy") ? "/policies" : "/materials/" + proof.aggregate_id;
    const first = proof.operation === "create_compliance_material" ? "/materials" : path;
    await api.get(first);
    const result = await recover(api, record);
    assert.deepEqual(api.principal, { actor, tenant }, first + " → " + result.kind);
    assert.equal(result.kind, "accepted");
    assert.equal(result.path, path);
    const current = await api.get(result.path);
    assert.ok(current.version >= result.version);
    assert.equal(await result.verifyCurrent(current), true);
    assert.deepEqual(calls, [
      { method: "GET", url: base + first, status: 200, body: undefined },
      { method: "POST", url: lookup, status: 200, body: proof },
      { method: "GET", url: base + path, status: 200, body: undefined },
    ]);
  }
});
