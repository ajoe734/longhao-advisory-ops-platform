import test from "node:test";
import assert from "node:assert/strict";
import { checkAdoption } from "./member.mjs";

test("the observed command must bind the original version, a key and no inferred trade", () => {
  const headers = { "if-match": '"3"', "idempotency-key": "synthetic" };
  const body = { adoption: "adopted", executed_at: null };
  checkAdoption(headers, body, 3);
  assert.throws(() => checkAdoption(headers, body, 4));
  assert.throws(() => checkAdoption({ ...headers, "idempotency-key": "" }, body, 3));
  assert.throws(() => checkAdoption(headers, { ...body, executed_at: "2026-01-01" }, 3));
});
