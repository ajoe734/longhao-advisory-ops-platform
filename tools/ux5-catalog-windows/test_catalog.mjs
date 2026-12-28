// VM-safe checks of the real evidence helpers. No Playwright or product import.
import assert from "node:assert/strict";
import test from "node:test";
import { assertDeniedActions, assertText, browserInfo, requestEvidence } from "./catalog.mjs";

test("a denied operator has no approval entry even before a decision is selected", () => {
  const allowed = ["request_changes", "pause"];
  const controls = { row: ["退回修正", "評估暫停影響"], review: ["選擇退回修正", "選擇評估暫停影響"], approvals: 0 };
  assertDeniedActions(allowed, controls);
  assert.throws(() => assertDeniedActions([...allowed, "compliance_approved"], controls));
  assert.throws(() => assertDeniedActions(allowed, { ...controls, row: ["核定此版本", ...controls.row] }));
  assert.throws(() => assertDeniedActions(allowed, { ...controls, review: ["選擇核定此版本", ...controls.review] }));
  assert.throws(() => assertDeniedActions(allowed, { ...controls, approvals: 1 }));
  assert.throws(() => assertDeniedActions(allowed, { ...controls, review: [] }));
});

test("identify the executable actually running, including a wrong channel", () => {
  const edge = ["C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe", "--headless"];
  assert.equal(browserInfo("msedge", edge, "140.0.2.1").name, "Microsoft Edge");
  assert.equal(browserInfo("chrome", ["C:\\Chrome\\chrome.exe"], "141.0.1.1").name, "Google Chrome");
  assert.throws(() => browserInfo("chrome", edge, "140.0.2.1"));
  assert.throws(() => browserInfo("msedge", edge, ""));
});

test("retain the real command, refusal and conditional version without unrelated headers", () => {
  const req = {
    url: () => "https://catalog.invalid/api/v1/catalog/portfolios/example/reviews",
    headers: () => ({ authorization: "research", "if-match": '"2"', "idempotency-key": "ref", extra: "omit" }),
    method: () => "POST", postData: () => '{"action":"research_verified"}',
  };
  assert.deepEqual(requestEvidence(req, 409), {
    path: "/api/v1/catalog/portfolios/example/reviews", method: "POST", role: "research",
    body: { action: "research_verified" }, key: "ref", version: '"2"', status: 409,
  });
  assert.throws(() => requestEvidence({ ...req, url: () => "https://other.invalid/" }, 200));
  assert.throws(() => requestEvidence({ ...req, headers: () => ({ authorization: "unknown" }) }, 200));
});

test("a partial panel and an empty assertion list cannot prove the state", () => {
  const required = ["送審後來源已變更", "本版不能核定"];
  assertText("送審後來源已變更。本版不能核定。", required);
  assert.throws(() => assertText("送審後來源已變更", required));
  assert.throws(() => assertText("已核准上架", []));
});
