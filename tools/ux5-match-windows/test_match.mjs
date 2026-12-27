import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import test from "node:test";
import { checkTarget, inspectTarget, recordWrites, verifyReplayContract } from "./match.mjs";

test("checkTarget accepts valid 1440x900 target and rejects obscured, overflow, wrong viewport, or missing text", () => {
  const base = {
    actual: "符合資格",
    box: { x: 100, y: 200, width: 200, height: 40 },
    visible: true,
    viewport: [1440, 900],
    horizontal_overflow: false,
    drawer_open: false,
    root_inert: false,
  };
  checkTarget(base, "符合資格");
  for (const patch of [
    { visible: false },
    { horizontal_overflow: true },
    { viewport: [1280, 900] },
    { actual: "其他文字" },
    { box: { x: 100, y: 880, width: 200, height: 40 } },
    { box: { x: -5, y: 200, width: 200, height: 40 } },
    { box: { x: 1300, y: 200, width: 200, height: 40 } },
  ]) {
    assert.throws(() => checkTarget({ ...base, ...patch }, "符合資格"));
  }
  assert.throws(() => checkTarget({ ...base, drawer_open: true, root_inert: false }, "符合資格", 1440, 900, { drawerOpen: true }));
  checkTarget({ ...base, drawer_open: true, root_inert: true }, "符合資格", 1440, 900, { drawerOpen: true });
});

test("inspectTarget detects obscured element, horizontal overflow, and open drawer inert root", () => {
  let obscured = false;
  let overflow = false;
  let rootInert = true;
  let insideInert = false;
  let hitNode = null;
  const el = {
    tagName: "P",
    innerText: "既有服務待決",
    checkVisibility: () => true,
    getBoundingClientRect: () => ({ x: 40, y: 80, width: 300, height: 32 }),
    contains: node => node === el,
    closest: sel => (sel === "[inert]" && insideInert ? {} : null),
  };
  const ancestor = { contains: node => node === el };
  const overlay = { contains: () => false };
  const doc = {
    documentElement: {
      lang: "zh-Hant",
      get clientWidth() { return 1440; },
      get scrollWidth() { return overflow ? 1500 : 1440; },
    },
    getElementById: id => (id === "root" ? { hasAttribute: name => name === "inert" && rootInert } : null),
    querySelector: sel => (sel === "dialog.matching-clarification[open]" ? {} : null),
    elementFromPoint: () => hitNode ?? (obscured ? overlay : el),
  };
  Object.assign(globalThis, { document: doc, innerWidth: 1440, innerHeight: 900 });
  try {
    const ok = inspectTarget(el);
    checkTarget(ok, "既有服務待決", 1440, 900, { drawerOpen: true });

    obscured = true;
    assert.throws(() => checkTarget(inspectTarget(el), "既有服務待決"), /obscured/);
    obscured = false;

    // Element inside an [inert] container passes when elementFromPoint hits an ancestor.
    insideInert = true;
    hitNode = ancestor;
    checkTarget(inspectTarget(el), "既有服務待決", 1440, 900, { drawerOpen: true });

    // Same inert element still fails when covered by an unrelated overlay.
    hitNode = overlay;
    assert.throws(() => checkTarget(inspectTarget(el), "既有服務待決"), /obscured/);

    // Non-inert element fails if elementFromPoint returns an ancestor instead of the target.
    insideInert = false;
    hitNode = ancestor;
    assert.throws(() => checkTarget(inspectTarget(el), "既有服務待決"), /obscured/);
    hitNode = null;

    overflow = true;
    assert.throws(() => checkTarget(inspectTarget(el), "既有服務待決"), /horizontal overflow/);
    overflow = false;

    rootInert = false;
    assert.throws(() => checkTarget(inspectTarget(el), "既有服務待決", 1440, 900, { drawerOpen: true }), /inert/);
  } finally {
    delete globalThis.document;
    delete globalThis.innerWidth;
    delete globalThis.innerHeight;
  }
});

test("recordWrites separates failed requests from retries and omits Authorization header", () => {
  const page = new EventEmitter();
  const writes = [];
  recordWrites(page, writes);
  const req1 = {
    method: () => "POST",
    url: () => "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching/clarification",
    postData: () => '{"action":"confirm_no_match","reason":"r"}',
    headers: () => ({ "if-match": '"2"', "idempotency-key": "portfolio-matching:1", authorization: "Bearer secret" }),
    failure: () => ({ errorText: "net::ERR_FAILED" }),
  };
  const req2 = { ...req1 };
  const harnessReq = {
    method: () => "POST",
    url: () => "http://127.0.0.1:8000/__harness/reset",
    postData: () => "{}",
    headers: () => ({}),
  };
  page.emit("request", harnessReq);
  page.emit("request", req1);
  page.emit("request", req2);
  page.emit("response", {
    request: () => req2,
    status: () => 200,
    headers: () => ({ "idempotency-replayed": "true", etag: '"3"', "x-correlation-id": "corr-1" }),
  });
  page.emit("requestfailed", req1);
  assert.equal(writes.length, 2);
  assert.equal("authorization" in writes[0], false);
  assert.equal(writes[0].failure, "net::ERR_FAILED");
  assert.equal(writes[1].status, 200);
  assert.equal(writes[1].replayed, "true");
});

test("verifyReplayContract enforces 0 revoked POSTs and exact replay header/body equality", () => {
  const lost = {
    url: "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching/clarification",
    match: '"2"',
    key: "portfolio-matching:abc",
    body: '{"action":"confirm_no_match","reason":"合成理由"}',
    upstream_status: 200,
    failure: "net::ERR_FAILED",
  };
  const replay = {
    url: lost.url,
    match: lost.match,
    key: lost.key,
    body: lost.body,
    status: 200,
    replayed: "true",
  };
  verifyReplayContract({ auth_revoked_post_count: 0, lost, replay });
  assert.throws(() => verifyReplayContract({ auth_revoked_post_count: 1, lost, replay }));
  assert.throws(() => verifyReplayContract({ auth_revoked_post_count: 0, lost, replay: { ...replay, replayed: "false" } }));
  for (const field of ["url", "match", "key", "body"]) {
    assert.throws(() => verifyReplayContract({ auth_revoked_post_count: 0, lost, replay: { ...replay, [field]: "changed" } }));
  }
});
