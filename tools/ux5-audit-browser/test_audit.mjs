import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { checkTarget, inspectTarget, recordWrites } from "./audit.mjs";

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

test("rounded status badges must expose their text, including both ends", () => {
  const box = {x: 277, y: 436, width: 107, height: 30};
  const text = {x: 287, y: 444, width: 87, height: 14};
  let blocked = null;
  const el = {
    innerText: "S20.1：母體不全", checkVisibility: () => true,
    getBoundingClientRect: () => box, matches: selector => selector === ".audit-badge",
    contains: node => node === el,
  };
  const doc = {
    createRange: () => ({
      selectNodeContents: node => assert.equal(node, el),
      getClientRects: () => [text],
    }),
    elementFromPoint(x, y) {
      const dx = Math.max(0, Math.abs(x - 330.5) - 38.5);
      if (dx ** 2 + (y - 451) ** 2 > 225 || Math.abs(x - blocked) < 3) return null;
      return el;
    },
  };
  Object.assign(globalThis, {document: doc, innerWidth: 1280, innerHeight: 900});
  try {
    checkTarget(inspectTarget(el), el.innerText, 1280);
    for (blocked of [291, 330, 370]) {
      assert.throws(() => checkTarget(inspectTarget(el), el.innerText, 1280), /obscured/);
    }
  } finally {
    delete globalThis.document;
    delete globalThis.innerWidth;
    delete globalThis.innerHeight;
  }
});
