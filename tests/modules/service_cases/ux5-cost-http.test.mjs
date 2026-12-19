// Exercise the built FetchM13Api with synthetic fetch responses only.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), configFile: false, logLevel: "error",
  build: { write: false, lib: { entry: "src/features/service_cases/api.ts", formats: ["es"] } },
});
const code = bundle.output.find(item => item.type === "chunk").code;
const { FetchM13Api, M13ApiError } = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);

const caseId = crypto.randomUUID();
const unknown = {
  case_id: caseId, customer_id: null, method: "weighted_largest_remainder_v1",
  status: "unknown", gaps: ["no_fulfillment"], items: [], total: null,
  finance_version: null, revision: null, currency: null,
};

const actual = {
  case_id: caseId, customer_id: crypto.randomUUID(), method: "weighted_largest_remainder_v1",
  status: "actual", gaps: [], total: "77.51", finance_version: 7, revision: "ab".repeat(32), currency: "TWD",
  items: [{
    fulfillment_id: crypto.randomUUID(), version: 1, contract_id: crypto.randomUUID(),
    contract_service_id: crypto.randomUUID(), entitlement_id: crypto.randomUUID(), performed_by: crypto.randomUUID(),
    occurred_at: "2026-12-01T01:00:00Z", recorded_at: "2026-12-01T02:00:00Z", minutes_spent: 30,
    rate: {
      source_id: "synthetic-rate", version: 2, per_minute: "2.25",
      valid_from: "2026-12-01T00:00:00Z", valid_until: "2026-12-02T00:00:00Z",
    },
    labor: "67.5",
    allocations: [{
      activity_id: "synthetic-activity", source_id: "synthetic-expense", version: 3, policy_version: "v1",
      share_labor: false, amount: "10.01", weight: 1, denominator: 1, share: "10.01", basis_sha256: "c".repeat(64),
    }],
  }],
};

function assertRead(init) {
  assert.equal(init.method ?? "GET", "GET");
  assert.equal(init.credentials, "same-origin");
  assert.equal(init.cache, "no-store");
  assert.equal(init.body, undefined);
  assert.deepEqual([...new Headers(init.headers)], []);
}

test("current costs use a same-origin no-store GET and preserve unknown without a revision", async () => {
  const api = new FetchM13Api("/api/v1", async (url, init) => {
    assert.equal(url, `/api/v1/service-cases/${caseId}/costs`);
    assertRead(init);
    return Response.json(unknown);
  });
  assert.deepEqual(await api.getServiceCosts(caseId), unknown);
});

test("historical reads keep the cost digest, source versions and decimal strings independent of ETag", async () => {
  const api = new FetchM13Api("/custom", async (url, init) => {
    assert.equal(url, `/custom/service-cases/${caseId}/costs?revision=${actual.revision}`);
    assertRead(init);
    return Response.json(actual, { headers: { ETag: '"91"' } });
  });
  assert.deepEqual(await api.getServiceCosts(caseId, actual.revision), actual);
});

test("incomplete evidence can have a revision while amounts remain null", async () => {
  const item = actual.items[0];
  const incomplete = {
    ...actual, status: "unknown", total: null, gaps: ["incomplete_allocation", "missing_approved_rate"],
    items: [{ ...item, rate: null, labor: null, allocations: [{ ...item.allocations[0], amount: null, share: null }] }],
  };
  const api = new FetchM13Api("/api/v1", async () => Response.json(incomplete));
  assert.deepEqual(await api.getServiceCosts(caseId), incomplete);
});

test("path and revision are encoded separately, including invalid or empty selectors", async () => {
  for (const revision of ["a+b /?&scopes=read#%中文", ""]) {
    const api = new FetchM13Api("/api/v1", async (url, init) => {
      const parsed = new URL(url, "https://example.invalid");
      assert.equal(parsed.pathname, "/api/v1/service-cases/a%2Fb%3Fc%23d/costs");
      assert.equal(parsed.hash, "");
      assert.deepEqual([...parsed.searchParams], [["revision", revision]]);
      assertRead(init);
      return Response.json(problem(404, "resource_not_found"), { status: 404 });
    });
    await assert.rejects(api.getServiceCosts("a/b?c#d", revision), M13ApiError);
  }
});

function problem(status, code) {
  return { status, code, detail: "合成查詢錯誤", retryable: status === 503, correlation_id: crypto.randomUUID() };
}

for (const [status, code] of [
  [401, "authentication_required"], [403, "forbidden"], [404, "resource_not_found"],
  [409, "cost_source_conflict"], [422, "validation_failed"], [503, "dependency_unavailable"],
]) {
  test(`preserve ${status} ${code} without retrying or returning earlier costs`, async () => {
    const failure = problem(status, code);
    let calls = 0;
    const api = new FetchM13Api("/api/v1", async (_url, init) => {
      assertRead(init);
      if (++calls === 1) return Response.json(actual);
      return Response.json(failure, { status, headers: { "Content-Type": "application/problem+json" } });
    });
    assert.deepEqual(await api.getServiceCosts(caseId), actual);
    await assert.rejects(api.getServiceCosts(caseId), error => {
      assert.ok(error instanceof M13ApiError);
      assert.deepEqual(error.problem, failure);
      return true;
    });
    assert.equal(calls, 2);
  });
}
