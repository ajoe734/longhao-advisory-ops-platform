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
const create = records.find(row => row.proof.operation === "create_compliance_material");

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
    if (url === lookup) state.receipt = JSON.parse(reply.body);
    const response = new Response(reply.body, reply);
    for (const name of state.omit) response.headers.delete(name);
    return response;
  });
  return state;
}

function attempt(api, { proof }) {
  const { operation, idempotency_key: key, expected_version, aggregate_id, payload } = proof;
  const policy = operation.endsWith("_policy");
  const isCreate = operation === "create_compliance_material";
  return {
    principal: api.principal, operation, key, body: JSON.stringify(payload),
    version: isCreate ? undefined : expected_version + Number(policy),
    materialId: isCreate || policy ? undefined : aggregate_id,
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

test("missing identity cannot start lookup, partial or disappearing identity denies access", async () => {
  const names = ["X-Actor-Id", "X-Tenant-Id"];
  const missing = session(create.marker);
  missing.omit = names;
  await missing.api.get("/materials");
  assert.equal(missing.api.principal, undefined);
  assert.deepEqual(await recover(missing.api, create), { kind: "unknown" });
  assert.deepEqual(missing.calls.map(call => call.method), ["GET"]);

  for (const name of names) {
    const partial = session(create.marker);
    partial.omit = [name];
    await assert.rejects(partial.api.get("/materials"), { status: 403 });
    assert.equal(partial.api.principal, undefined);
  }
  const bound = session(create.marker);
  await bound.api.get("/materials");
  const accepted = await recover(bound.api, create);
  assert.equal(accepted.kind, "accepted");
  bound.omit = names;
  await assert.rejects(bound.api.get(accepted.path), { status: 403 });
  assert.deepEqual(bound.calls.map(call => call.method), ["GET", "POST", "GET"]);
});

test("a different authorized reader cannot inherit the original attempt", async () => {
  const first = session(create.marker);
  await first.api.get("/materials");
  const original = attempt(first.api, create);
  const other = session("compliance-reviewer");
  await other.api.get("/policies");
  assert.notEqual(other.api.principal.actor, original.principal.actor);
  assert.deepEqual(await recover(other.api, create, original), { kind: "unknown" });
  assert.equal(other.calls.length, 1);

  // Even if a fetcher survives a switch, a new reader on the same GET is rejected.
  first.marker = other.marker;
  await assert.rejects(first.api.get("/materials"), { status: 403 });
  assert.equal(first.api.principal, original.principal);
  assert.deepEqual(first.calls.map(call => call.status), [200, 200]);
});

test("anonymous and unauthorized GETs cannot bind a reader or send the original proof", async () => {
  for (const [marker, status] of [[null, 401], ["sales", 403]]) {
    const { api, calls } = session(marker);
    await assert.rejects(api.get("/materials"), { status });
    assert.equal(api.principal, undefined);
    assert.deepEqual(await recover(api, create), { kind: "unknown" });
    assert.deepEqual(calls, [{ method: "GET", url: base + "/materials", status, body: undefined }]);
  }
});

test("incomplete or mismatched evidence stays unknown without retrying the business POST", async () => {
  const state = session(create.marker);
  await state.api.get("/materials");
  const original = attempt(state.api, create);
  const incomplete = { ...create.proof.payload };
  delete incomplete.content_asset_id;
  for (const payload of [incomplete, { ...create.proof.payload, title: "不同的合成草稿" }]) {
    const count = state.calls.length;
    const result = await recover(state.api, create, { ...original, body: JSON.stringify(payload) });
    assert.deepEqual(result, { kind: "unknown" });
    assert.deepEqual(state.receipt, { kind: "unknown" });
    assert.deepEqual(state.calls.slice(count), [{
      method: "POST", url: lookup, status: 200, body: { ...create.proof, payload },
    }]);
  }
});

// Change employment only after the read-only scenarios in this shared runtime.
test("live People transfer blocks both lookup and reread with the same credential", async () => {
  const state = session(create.marker);
  await state.api.get("/materials");
  const original = attempt(state.api, create);
  const accepted = await recover(state.api, create, original);
  assert.equal(accepted.kind, "accepted");
  child.stdin.write(JSON.stringify({ fixture: "revoke" }) + "\n");
  assert.deepEqual(await receive(), { revoked: true });
  await assert.rejects(state.api.get(accepted.path), { status: 403 });
  await assert.rejects(recover(state.api, create, original), { status: 403 });
  assert.deepEqual(state.calls.map(call => [call.url, call.status]), [
    [base + "/materials", 200], [lookup, 200], [base + accepted.path, 403], [lookup, 403],
  ]);
});
