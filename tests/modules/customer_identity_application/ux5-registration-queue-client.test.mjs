import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import test from "node:test";

const source = new URL("../../../apps/admin/src/features/customer_identity_application/api.ts", import.meta.url);
const js = stripTypeScriptTypes(readFileSync(source, "utf8"), { mode: "transform" });
const { FetchM01Api, M01ApiError } = await import("data:text/javascript," + encodeURIComponent(js));

// Only the network is replaced. Each response comes from this run's TestClient.
const probe = fileURLToPath(new URL("./test_ux5_registration_queue_router_client.py", import.meta.url));
const records = JSON.parse(execFileSync("python3", [probe], {
  cwd: new URL("../../../", import.meta.url),
  env: { ...process.env, PYTHONPATH: ".:apps/api/src" },
  encoding: "utf8",
}));
const filters = { customerId: records.first.params.customer_id, state: "unsubmitted", hasOpenCorrection: false, limit: 1 };

function replay(...names) {
  return new FetchM01Api("/api/v1", async (path, options) => {
    const record = records[names.shift()];
    const url = new URL(path, "https://ops.invalid");
    assert.equal(url.pathname, "/api/v1/legendflow/registrations");
    assert.equal(options.credentials, "same-origin");
    assert.equal(options.method ?? "GET", "GET");
    assert.equal(options.body, undefined);
    assert.equal(url.searchParams.size, Object.keys(record.params).length);
    assert.deepEqual(Object.fromEntries(url.searchParams), record.params);
    return new Response(record.body, { status: record.status, headers: record.headers });
  });
}

function problem(status, code) {
  return error => error instanceof M01ApiError && error.problem.status === status
    && (!code || error.problem.code === code);
}

test("filtered pages preserve false, omit as_of and allow changing limit", async () => {
  const api = replay("first", "second");
  const first = await api.listLegendFlowRegistrations(filters);
  assert.equal(first.items[0].has_open_correction, false);
  const second = await api.listLegendFlowRegistrations({ ...filters, cursor: first.next_cursor, limit: 2 });
  assert.equal(second.as_of, first.as_of);
  assert.equal(second.next_cursor, null);
  assert.notEqual(second.items[0].id, first.items[0].id);
});

test("409 rejects the continuation and a new first read replaces the stale page", async () => {
  const api = replay("first", "changed", "fresh");
  const first = await api.listLegendFlowRegistrations(filters);
  await assert.rejects(api.listLegendFlowRegistrations({ ...filters, cursor: first.next_cursor, limit: 2 }),
    problem(409, "registration_list_changed"));
  const fresh = await api.listLegendFlowRegistrations(filters);
  assert.equal(fresh.items.length, 1);
  assert.notDeepEqual(fresh.items, first.items);
  assert.deepEqual(fresh, JSON.parse(records.fresh.body));
});

test("503 is retryable and distinct from an authorized empty page", async () => {
  const api = replay("foreign", "unavailable");
  assert.deepEqual((await api.listLegendFlowRegistrations(filters)).items, []);
  await assert.rejects(api.listLegendFlowRegistrations(filters),
    error => problem(503, "dependency_unavailable")(error) && error.problem.retryable);
});

test("restricted fields stay absent and revocation never serves cached pages", async () => {
  const api = replay("supervisor", "restricted", "first", "foreignCursor", "revoked", "revokedFirst");
  const supervisor = await api.listLegendFlowRegistrations();
  for (const item of supervisor.items) assert.ok(!("has_open_correction" in item));
  await assert.rejects(api.listLegendFlowRegistrations(filters), problem(403));
  const first = await api.listLegendFlowRegistrations(filters);
  const more = { ...filters, cursor: first.next_cursor, limit: 2 };
  await assert.rejects(api.listLegendFlowRegistrations(more), problem(422));
  await assert.rejects(api.listLegendFlowRegistrations(more), problem(403));
  await assert.rejects(api.listLegendFlowRegistrations(filters), problem(403));
});
