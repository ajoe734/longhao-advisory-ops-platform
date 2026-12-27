import test from "node:test";
import assert from "node:assert/strict";
import { checkWrite } from "./ops.mjs";

test("only the expected versioned command is allowed, including after role changes", () => {
  const id = "093a1215-b134-498a-b92a-cc4cf6cb07a3";
  const url = new URL("http://127.0.0.1:1234/api/v1/operations/recovery/" + id + "/actions?kind=delivery");
  const headers = { authorization: "synthetic", "if-match": '"1"', "idempotency-key": "test" };
  const check = (name, i, action, h = headers) => checkWrite(name, i, url, h, { action });
  assert.equal(check("delivery", 0, "query_original").id, id);
  assert.equal(check("delivery", 1, "close").action, "close");
  assert.throws(() => check("delivery", 1, "query_original"));
  assert.throws(() => check("denied", 0, "query_original"));
  assert.throws(() => check("delivery", 0, "query_original", {}));
  assert.throws(() => check("vendor", 0, "submit"));
  url.search = "?kind=refund";
  assert.throws(() => check("delivery", 0, "query_original"));
});
