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

test("current costs use a same-origin no-store GET and preserve unknown without a revision", async () => {
  const api = new FetchM13Api("/api/v1", async (url, init) => {
    assert.equal(url, `/api/v1/service-cases/${caseId}/costs`);
    assert.equal(init.method ?? "GET", "GET");
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.cache, "no-store");
    assert.equal(init.body, undefined);
    return Response.json(unknown);
  });
  assert.deepEqual(await api.getServiceCosts(caseId), unknown);
});
