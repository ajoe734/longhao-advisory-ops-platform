import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { checkTarget, recordWrites } from "./audit.mjs";

test("the asserted text must be visible inside the named viewport", () => {
  const box = {x: 1, y: 850, width: 100, height: 50};
  const target = {box, actual: "母體不足", visible: true, viewport: [1280, 900]};
  checkTarget(target, target.actual, 1280);
  for (const change of [{visible: false}, {viewport: [1440, 900]}, {actual: ""},
    {box: {...box, y: 851}}, {box: {...box, x: -1}}, {box: {...box, width: 1280}}]) {
    assert.throws(() => checkTarget({...target, ...change}, target.actual, 1280));
  }
});

test("matching by request keeps failed writes separate from successful retries", () => {
  const page = new EventEmitter();
  const writes = [];
  recordWrites(page, writes);
  const req = {method: () => "POST", url: () => "/plans", postData: () => '{"a":1}',
    headers: () => ({"if-match": '"2"', "idempotency-key": "same", authorization: "omit"}),
    failure: () => ({errorText: "aborted"})};
  const retry = {...req};
  page.emit("request", req);
  page.emit("request", retry);
  page.emit("response", {request: () => retry, status: () => 201});
  page.emit("requestfailed", req);
  const common = {method:"POST", url: "/plans", body: '{"a":1}', match: '"2"', key: "same"};
  assert.deepEqual(writes, [{...common, failure: "aborted"}, {...common, status: 201}]);
});
