import test from "node:test";
import assert from "node:assert/strict";
import { checkGroup, checkReplay } from "./kpi.mjs";

test("maturity keeps the entire denominator and the source", () => {
  const group = { key: "S01／online@offer-2026.11／1／2026-12／初次接觸／合成來源批次",
    observations: 6, pending: 0, numerator: "0", denominator: "6", state: "complete" };
  checkGroup(group, false);
  for (const change of [{observations:5}, {denominator:"5"}, {key:"S04"}, {pending:1}])
    assert.throws(() => checkGroup({...group,...change}, false));
  assert.throws(() => checkGroup(group, true));
});

test("unknown recovery must preserve original wire request", () => {
  const request = {method:"POST", path:"/api/v1/analytics/improvements/submit",
    key:"kpi-original-001", match:'"1"', body:'{"expected_version":1}'};
  checkReplay(request, {...request});
  for (const field of Object.keys(request)) {
    assert.throws(() => checkReplay(request, {...request,[field]:"changed"}));
    assert.throws(() => checkReplay({...request,[field]:null}, {...request,[field]:null}));
  }
});
