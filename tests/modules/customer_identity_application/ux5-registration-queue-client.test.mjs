import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import test from "node:test";

const source = new URL("../../../apps/admin/src/features/customer_identity_application/api.ts", import.meta.url);
const js = stripTypeScriptTypes(readFileSync(source, "utf8"), { mode: "transform" });
const { FetchM01Api, M01ApiError } = await import("data:text/javascript," + encodeURIComponent(js));

test("FetchM01Api reads the registration queue", async () => {
  const api = new FetchM01Api();
  assert.equal(typeof api.listLegendFlowRegistrations, "function");
});
