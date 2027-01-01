import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import test from "node:test";
import { createHash } from "node:crypto";
import { checkBinding, checkEntry, checkShots, checkSale, checkTarget, inspectTarget, recordWrites, verifyReplayContract, waitReady } from "./match.mjs";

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

test("recordWrites captures GET and POST in requests, only POST in writes, and omits Authorization", () => {
  const page = new EventEmitter();
  const writes = [];
  const requests = [];
  recordWrites(page, writes, requests);
  const get200 = {
    method: () => "GET",
    url: () => "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching",
    headers: () => ({ authorization: "Bearer secret" }),
  };
  const get403 = {
    method: () => "GET",
    url: () => "http://127.0.0.1:8000/api/v1/suitability-assessments/a1",
    headers: () => ({ authorization: "Bearer secret" }),
  };
  const get503 = {
    method: () => "GET",
    url: () => "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching",
    headers: () => ({ authorization: "Bearer secret" }),
  };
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
  page.emit("request", get200);
  page.emit("response", { request: () => get200, status: () => 200, headers: () => ({}) });
  page.emit("request", get403);
  page.emit("response", { request: () => get403, status: () => 403, headers: () => ({}) });
  page.emit("request", get503);
  page.emit("response", { request: () => get503, status: () => 503, headers: () => ({}) });
  page.emit("request", req1);
  page.emit("request", req2);
  page.emit("response", {
    request: () => req2,
    status: () => 200,
    headers: () => ({ "idempotency-replayed": "true", etag: '"3"', "x-correlation-id": "corr-1" }),
  });
  page.emit("requestfailed", req1);

  assert.equal(requests.length, 5);
  assert.deepEqual(requests.map(r => r.status ?? r.failure), [200, 403, 503, "net::ERR_FAILED", 200]);
  assert.ok(requests.every(r => !("authorization" in r)));
  assert.equal(writes.length, 2);
  assert.equal("authorization" in writes[0], false);
  assert.equal(writes[0].failure, "net::ERR_FAILED");
  assert.equal(writes[1].status, 200);
  assert.equal(writes[1].replayed, "true");
});

test("recordWrites waitSettled waits for in-flight /api/v1/ requests to receive response or requestfailed", async () => {
  const page = new EventEmitter();
  const recorder = recordWrites(page, [], []);
  // Immediate resolve when nothing is in flight.
  await recorder.waitSettled(500);

  const reqOk = {
    method: () => "GET",
    url: () => "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching/clarification",
    headers: () => ({}),
  };
  const reqFail = {
    method: () => "GET",
    url: () => "http://127.0.0.1:8000/api/v1/portfolio-matching/metrics?cohort=1",
    headers: () => ({}),
    failure: () => ({ errorText: "net::ERR_ABORTED" }),
  };
  page.emit("request", reqOk);
  page.emit("request", reqFail);

  let settled = false;
  const waiter = recorder.waitSettled(2000).then(() => { settled = true; });
  await Promise.resolve();
  assert.equal(settled, false, "must stay pending while requests are in flight");

  page.emit("response", { request: () => reqOk, status: () => 200, headers: () => ({}) });
  await Promise.resolve();
  assert.equal(settled, false, "must stay pending until all requests settle");

  page.emit("requestfailed", reqFail);
  await waiter;
  assert.equal(settled, true, "must resolve promptly after last request settles");
});

test("verifyReplayContract enforces 0 revoked POSTs, exact equality, and writes cross-check", () => {
  const lost = {
    url: "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching/clarification",
    match: '"2"',
    key: "portfolio-matching:abc",
    body: '{"action":"confirm_no_match","reason":"合成理由"}',
    upstream_status: 200,
    upstream_replayed: "false",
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
  const goodWrites = [
    { method: "POST", url: lost.url, match: lost.match, key: lost.key, body: lost.body, failure: lost.failure },
    { method: "POST", url: replay.url, match: replay.match, key: replay.key, body: replay.body, status: 200, replayed: "true" },
  ];
  verifyReplayContract({ auth_revoked_post_count: 0, lost, replay }, goodWrites);
  assert.throws(() => verifyReplayContract({ auth_revoked_post_count: 1, lost, replay }, goodWrites));
  assert.throws(() => verifyReplayContract({ auth_revoked_post_count: 0, lost: { ...lost, upstream_replayed: "true" }, replay }, goodWrites));
  assert.throws(() => verifyReplayContract({ auth_revoked_post_count: 0, lost: { ...lost, upstream_replayed: null }, replay }, goodWrites));
  assert.throws(() => verifyReplayContract({ auth_revoked_post_count: 0, lost, replay: { ...replay, replayed: "false" } }, goodWrites));
  for (const field of ["url", "match", "key", "body"]) {
    assert.throws(() => verifyReplayContract({ auth_revoked_post_count: 0, lost, replay: { ...replay, [field]: "changed" } }, goodWrites));
  }
  // Extra 3rd POST with a different key must fail.
  assert.throws(() => verifyReplayContract(
    { auth_revoked_post_count: 0, lost, replay },
    [...goodWrites, { ...goodWrites[1], key: "portfolio-matching:extra" }],
  ));
  // Mismatched key, status, or failure in writes must fail.
  assert.throws(() => verifyReplayContract(
    { auth_revoked_post_count: 0, lost, replay },
    [goodWrites[0], { ...goodWrites[1], key: "portfolio-matching:wrong" }],
  ));
  assert.throws(() => verifyReplayContract(
    { auth_revoked_post_count: 0, lost, replay },
    [goodWrites[0], { ...goodWrites[1], status: 500 }],
  ));
  assert.throws(() => verifyReplayContract(
    { auth_revoked_post_count: 0, lost, replay },
    [{ ...goodWrites[0], failure: "different::ERROR" }, goodWrites[1]],
  ));
});

test("waitReady verifies ready environment, synthetic provider mode, module count, and tenant_id", async () => {
  const binding = { tenant_id: "3e624789-e990-5c6b-bf39-82de2afce2c8" };
  const makeFetch = ({ readyStatus = 200, readyBody, idsStatus = 200, idsBody }) => async url => ({
    status: url.includes("/health/ready") ? readyStatus : idsStatus,
    json: async () => (url.includes("/health/ready") ? readyBody : idsBody),
  });
  const okReady = { status: "ready", environment: "test", provider_mode: "synthetic", loaded_modules: 14 };
  const okIds = { tenant_id: binding.tenant_id };
  await waitReady("http://127.0.0.1:8123", binding, makeFetch({ readyBody: okReady, idsBody: okIds }), { maxAttempts: 2, intervalMs: 0 });

  await assert.rejects(
    () => waitReady("http://127.0.0.1:8123", binding, makeFetch({ readyStatus: 503, readyBody: {}, idsBody: okIds }), { maxAttempts: 2, intervalMs: 0 }),
    /HTTP 503/,
  );
  for (const bad of [
    { ...okReady, environment: "prod" },
    { ...okReady, provider_mode: "live" },
    { ...okReady, loaded_modules: 13 },
  ]) {
    await assert.rejects(
      () => waitReady("http://127.0.0.1:8123", binding, makeFetch({ readyBody: bad, idsBody: okIds }), { maxAttempts: 1, intervalMs: 0 }),
    );
  }
  await assert.rejects(
    () => waitReady("http://127.0.0.1:8123", binding, makeFetch({ readyBody: okReady, idsBody: { tenant_id: "wrong" } }), { maxAttempts: 1, intervalMs: 0 }),
  );
});

test("sale pause keeps assessment and filters actual displayed rows", () => {
  const view = { state: "eligible", stale: false, candidates: [
    { portfolio_ref: "model-a", state: "eligible", sale_status: "available", name: "甲" },
    { portfolio_ref: "model-b", state: "eligible", sale_status: "available", name: "乙" },
    { portfolio_ref: "foreign", state: "excluded", name: "丙" },
  ] };
  assert.deepEqual(checkSale(view, ["甲", "乙"], false), ["model-a", "model-b"]);
  view.candidates[0].sale_status = "unavailable";
  assert.deepEqual(checkSale(view, ["乙"], true), ["model-b"]);
  for (const names of [[], ["甲", "乙"], ["乙", "丙"]]) assert.throws(() => checkSale(view, names, true));
  assert.throws(() => checkSale({ ...view, stale: true }, ["乙"], true));
  view.candidates[0].state = "excluded";
  assert.throws(() => checkSale(view, ["乙"], true));
});

test("both original sources require automatic lookup, matching assessment and ETag", () => {
  const subject = { id: "a1", customer_id: "c1", tenant_id: "t1", application_id: "app1",
    version: 2, rule_version: "r1", questionnaire_version: "q1" };
  const entry = { route: "#/suitability/assessments/a1", input: "c1", etag: '"2"' };
  const view = { version: 7, evaluation_version: 4, assessment_ref: "a1" };
  checkEntry(subject, subject, view, entry);
  for (const change of [{ input: "" }, { input: "c2" }, { route: "#/suitability/assessments/a2" }, { etag: '"7"' }]) {
    assert.throws(() => checkEntry(subject, subject, view, { ...entry, ...change }));
  }
  for (const change of [{ assessment_ref: "a2" }, { assessment_ref: null }, { evaluation_version: 0 }]) {
    assert.throws(() => checkEntry(subject, subject, { ...view, ...change }, entry));
  }
  for (const key of Object.keys(subject)) {
    assert.throws(() => checkEntry(subject, { ...subject, [key]: "other" }, view, entry));
  }
});

test("collector rejects other product, tool, attempt, missing rows and missing or changed images", () => {
  const binding = { product_sha: "ec5beb8e535639738e1f5df523523993758eb2ae", tool_sha: "a".repeat(40),
    run_id: "ci-123-1", attempt: "1", channel: "chrome", scope: "full" };
  checkBinding(binding);
  assert.throws(() => checkBinding({ ...binding, product_sha: "562b9208c53ce31f21b87e36b9c8174ebcdab7f2" }));
  for (const patch of [{ product_sha: "b".repeat(40) }, { tool_sha: binding.product_sha }, { tool_sha: "short" },
    { attempt: "2" }, { run_id: "123" }, { channel: "unknown" }]) {
    assert.throws(() => checkBinding({ ...binding, ...patch }));
  }
  const manifest = Object.fromEntries(Array.from({ length: 19 }, (_, i) => [String(i),
    { phase: "test", assertions: ["原案客戶"], drawer_assertions: [] }]));
  const shots = Object.keys(manifest).map(row_id => ({ row_id, expected: "原案客戶", actual: "原案客戶 c1",
    file: `test-${row_id}-${row_id}.png`, sha256: createHash("sha256").update(row_id).digest("hex"), visible: true,
    drawer_open: false, root_inert: false,
    box: { x: 10, y: 10, width: 40, height: 20 }, viewport: [1440, 900], lang: "zh-Hant", horizontal_overflow: false }));
  const verify = (read = file => file.split("-")[1]) => checkShots(manifest, { id: "test", shots }, "full", read);
  verify();
  assert.throws(() => verify(() => "changed"));
  assert.throws(() => verify(() => { throw Error("missing image"); }));
  shots.pop();
  assert.throws(() => verify());
  delete manifest["18"];
  assert.throws(() => verify());
});

test("both entries need their own ordered, correctly numbered screenshots outside the drawer", () => {
  const row = "S03.1-eligible";
  const assertions = ["開啟適合度評估", "原案客戶", "客戶 ID 與原案不符。", "查看評估", "原案客戶", "客戶 ID 與原案不符。"];
  const manifest = Object.fromEntries(Array.from({ length: 18 }, (_, i) => [i, { phase: "other" }]));
  manifest[row] = { phase: "entry", assertions, drawer_assertions: [] };
  const shots = assertions.map((expected, i) => ({
    row_id: row, expected, actual: expected, file: `entry-${row}-${i}.png`,
    sha256: createHash("sha256").update("same image").digest("hex"),
    drawer_open: false, root_inert: false, visible: true, lang: "zh-Hant",
    viewport: [1440, 900], horizontal_overflow: false, box: { x: 1, y: 1, width: 100, height: 20 },
  }));
  const verify = images => checkShots(manifest, { id: "entry", shots: images }, "pilot", () => "same image");
  verify(shots);
  assert.throws(() => verify(shots.slice(0, -1)));
  assert.throws(() => verify(shots.with(5, shots[2])));
  assert.throws(() => verify(shots.with(5, { ...shots[5], drawer_open: true, root_inert: true })));
  assert.throws(() => verify(shots.with(0, { ...shots[3], file: shots[0].file }).with(3, { ...shots[0], file: shots[3].file })));
});
