// One TestClient for the suite. Every mounted read, including retry, crosses the real router.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { delimiter } from "node:path";
import { createInterface } from "node:readline";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

const repo = new URL("../../../", import.meta.url);
const admin = new URL("apps/admin/", repo);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM();
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), configFile: false, logLevel: "error",
  build: {
    write: false,
    lib: {
      entry: { panel: "src/features/pricing/ValueAssessmentPanel.tsx", host: "src/features/pricing/assessmentHost.ts" },
      formats: ["cjs"],
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
function load(name) {
  const chunk = bundle.output.find(item => item.type === "chunk" && item.name === name);
  const compiled = {};
  Function("require", "exports", chunk.code)(require, compiled);
  return compiled;
}
const { ValueAssessmentPanel } = load("panel");
const { createAssessmentHostRead } = load("host");

const child = spawn("python3", ["-B", "-u", "tests/modules/pricing/assessment_http_bridge.py"], {
  cwd: repo, stdio: ["pipe", "pipe", "inherit"],
  env: { ...process.env, PYTHONPATH: [".", "apps/api/src"].join(delimiter) },
});
let childError;
child.on("error", error => { childError = error; });
// Node's spawn timeout can keep the test process alive after ENOENT (there is no exit event).
const watchdog = setTimeout(() => child.kill("SIGKILL"), 120_000).unref();
const closed = new Promise(resolve => child.once("close", (code, signal) => {
  clearTimeout(watchdog);
  resolve({ code, signal });
}));
after(async () => {
  child.stdin.end();
  const exit = await closed;
  if (childError) throw childError;
  assert.deepEqual(exit, { code: 0, signal: null }, "assessment bridge did not exit cleanly");
});
const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
async function receive() {
  const line = await lines.next();
  if (childError) throw childError;
  assert.ok(!line.done, "assessment bridge closed before replying (see Python stderr)");
  return JSON.parse(line.value);
}
let scope;
before(async () => { scope = await receive(); });

function mount(t) {
  const node = document.createElement("main");
  const root = createRoot(node);
  t.after(() => act(async () => root.unmount()));
  const calls = [], replies = [];
  // Hold delivery until the test has inspected the adapter's actual request. Keep all
  // transport assertions outside the panel's catch-all error handling.
  const adapter = createAssessmentHostRead((path, init) =>
    new Promise(resolve => calls.push({ path, init, resolve })));
  async function read(...args) {
    const reply = await adapter(...args);
    replies.push(reply);
    return reply;
  }

  async function run(scenario, { revision = scope.revision, identityScope = scope.identityScope } = {}) {
    const count = calls.length;
    await act(async () => {
      if (scenario === "retry") node.querySelector("button").click();
      else root.render(createElement(ValueAssessmentPanel, { ...scope, revision, identityScope, allowed: true, read }));
    });
    assert.equal(calls.length, count + 1);
    assert.ok(node.querySelector('[data-state="loading"]'));
    assert.doesNotMatch(node.textContent, /TWD|source-6/);
    const { path, init, resolve } = calls.at(-1);
    assert.equal(path, "/api/v1/pricing/opportunities/" + scope.caseId + "/assessment");
    assert.equal(init.method, "GET");
    assert.equal(init.body, undefined);
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.cache, "no-store");
    assert.equal(init.redirect, "error");
    assert.ok(init.signal instanceof AbortSignal && !init.signal.aborted);
    const headers = Object.fromEntries(new Headers(init.headers));
    assert.deepEqual(headers, { "if-match": '"' + revision + '"' });
    child.stdin.write(JSON.stringify({ scenario, method: init.method, path, headers }) + "\n");
    const wire = await receive();
    const bytes = Buffer.from(wire.body, "base64");
    const response = new Response(bytes, { status: wire.status, headers: wire.headers });
    await act(async () => resolve(response));
    assert.equal(calls.length, count + 1, "unexpected automatic request");
    assert.equal(replies.length, count + 1);
    assert.equal(response.headers.get("cache-control"), "no-store");
    assert.equal(response.headers.get("etag"), response.ok ? headers["if-match"] : null);
    assert.ok(response.headers.get("x-correlation-id"));
    if (response.ok) {
      assert.equal(response.headers.get("content-type"), "application/json");
      assert.ok(response.bodyUsed, "adapter must consume the actual response");
      assert.deepEqual([wire.checks, wire.loads], [2, 1]);
    }
    return { response, body: JSON.parse(bytes), reply: replies.at(-1), checks: wire.checks, loads: wire.loads };
  }
  return { node, run };
}

function authorized({ response, body, reply }) {
  assert.equal(response.status, 200);
  assert.equal(body.kind, "authorized");
  assert.equal(body.case_id, scope.caseId);
  assert.equal(body.identity_scope, scope.identityScope);
  assert.equal(body.revision, scope.revision);
  assert.equal(body.source_version, "source-6");
  assert.equal(body.result.mode, "internal_simulation");
  assert.equal(body.result.evidence.purpose, "commercial_assessment");
  assert.deepEqual(reply, {
    kind: body.kind, caseId: body.case_id, identityScope: body.identity_scope,
    revision: body.revision, sourceVersion: body.source_version, result: body.result,
  });
  return body.result;
}

function problem({ response, body, reply, checks, loads }, status, code, expectedReads) {
  assert.equal(response.status, status);
  assert.equal(response.headers.get("content-type"), "application/problem+json");
  assert.equal(body.status, status);
  assert.equal(body.code, code);
  assert.equal(body.correlation_id, response.headers.get("x-correlation-id"));
  assert.doesNotMatch(JSON.stringify(body),
    /private-source|result|scope-a|source-6|draft-v3|fixed_fee|internal_simulation|customer_id|tenant_id|actor_id/);
  assert.deepEqual([checks, loads], expectedReads);
  assert.deepEqual(reply, { kind: status === 503 ? "failed" : "denied" });
}

function denied(node) {
  assert.ok(node.querySelector('[data-state="denied"]'), "expected the denied panel");
  assert.match(node.textContent, /需要授權/);
  assert.doesNotMatch(node.textContent, /TWD|來源未知|載入失敗|source-6|draft-v3|synthetic/);
  assert.equal(node.querySelector("button,dl"), null);
}

test("the assigned owner sees the route's exact forecasts, provenance and decline with no write controls", async t => {
  const { node, run } = mount(t);
  const result = authorized(await run("normal"));
  assert.equal(result.original.expected_contribution, "670.0");
  assert.equal(result.proposal.expected_contribution, "450.0");
  assert.equal(result.delta, "-220.0");
  assert.match(node.textContent, /draft-v3.*政策尚未核定，僅供內部試算/);
  assert.match(node.textContent, /已驗證客戶來源.*來源已驗證.*商業評估.*2026-12-01T00:00:00Z.*source-6/);
  assert.match(node.textContent, /客戶實際投資結果：未知/);
  assert.match(node.textContent, /-220\.0 TWD · 預期效益下降/);
  const original = node.querySelector('[aria-label="原方案"]').textContent;
  const proposal = node.querySelector('[aria-label="提案"]').textContent;
  assert.match(original, /固定費1000 TWD.*留存機率0\.9.*synthetic-baseline-v1.*預期貢獻670\.0 TWD/);
  assert.match(proposal, /固定費1200 TWD.*留存機率0\.5.*synthetic-proposal-v2.*接洽成本（outreach）30 TWD.*預期貢獻450\.0 TWD/);
  assert.equal(node.querySelector("button,input,a,form,select,textarea"), null);
});

test("the last retention digit and negative 10^-126 delta survive serialization and rendering", async t => {
  const { node, run } = mount(t);
  const result = authorized(await run("precision"));
  assert.equal(result.original.scenario.retention_probability, "0.5" + "0".repeat(118) + "1");
  assert.equal(result.delta, "-0." + "0".repeat(125) + "1");
  assert.ok(node.textContent.includes("留存機率" + result.original.scenario.retention_probability));
  assert.ok(node.textContent.includes(result.delta + " TWD · 預期效益下降"));
});

test("an absent snapshot is a versioned unknown, without any inferred values", async t => {
  const { node, run } = mount(t);
  const { response, body, reply } = await run("absent");
  assert.equal(response.status, 200);
  assert.deepEqual(body, { kind: "unknown" });
  assert.deepEqual(reply, body);
  assert.equal(node.querySelector('[role="status"]').textContent, "內部價值評估來源未知，無可用試算。");
  assert.equal(node.querySelector("p:not([role])").textContent, "請依客戶主動需求與既有核定方案評估，不推估獲利。");
  assert.equal(node.querySelectorAll("p").length, 2);
  assert.equal(node.querySelector("button,dl"), null);
});

test("missing fee and outreach cost on a model snapshot preserve only the known forecast", async t => {
  const { node, run } = mount(t);
  const result = authorized(await run("incomplete"));
  assert.equal(result.evidence.source, "model");
  assert.equal(result.proposal.scenario.fixed_fee, null);
  assert.equal(result.proposal.scenario.costs.find(row => row.ref === "outreach").amount, null);
  assert.equal(result.proposal.expected_contribution, null);
  assert.equal(result.delta, null);
  assert.match(node.textContent, /模型.*實績來源未知.*客戶實際投資結果：未知/);
  assert.match(node.textContent, /預期貢獻差額（提案減原方案）：未知/);
  assert.match(node.querySelector('[aria-label="原方案"]').textContent, /預期貢獻670\.0 TWD/);
  assert.match(node.querySelector('[aria-label="提案"]').textContent,
    /固定費未知.*接洽成本（outreach）未知.*預期貢獻未知.*缺少 固定費、成本 outreach/);
  assert.doesNotMatch(node.textContent, /來源已驗證|預期效益下降/);
});

for (const [scenario, status, code, reads] of [
  ["signed-out", 401, "AUTHENTICATION_REQUIRED", [0, 0]],
  ["operator", 403, "ASSESSMENT_ACCESS_DENIED", [0, 0]],
  ["other-tenant", 404, "ASSESSMENT_NOT_FOUND", [1, 0]],
  ["other-owner", 404, "ASSESSMENT_NOT_FOUND", [1, 0]],
  ["revoked", 404, "ASSESSMENT_NOT_FOUND", [2, 1]],
  ["other-purpose", 404, "ASSESSMENT_NOT_FOUND", [1, 1]],
  ["unknown-purpose", 404, "ASSESSMENT_NOT_FOUND", [1, 1]],
]) {
  test(scenario + " returns " + status + " and denies display without retry", async t => {
    const { node, run } = mount(t);
    problem(await run(scenario), status, code, reads);
    denied(node);
  });
}

test("a different panel session cannot display the owner's real 200 response", async t => {
  const { node, run } = mount(t);
  authorized(await run("normal", { identityScope: "scope-b" }));
  denied(node);
});

test("a stale If-Match clears the previous success and denies without loading the source", async t => {
  const { node, run } = mount(t);
  authorized(await run("normal"));
  assert.match(node.textContent, /450\.0 TWD/);
  problem(await run("normal", { revision: "read-6" }), 412, "STALE_ASSESSMENT", [1, 0]);
  denied(node);
});

test("a transient source failure recovers only on a manual, newly authorized GET", async t => {
  const { node, run } = mount(t);
  const failure = await run("outage");
  problem(failure, 503, "ASSESSMENT_UNAVAILABLE", [1, 1]);
  assert.equal(failure.body.retryable, true);
  assert.match(node.textContent, /內部價值評估載入失敗/);
  assert.doesNotMatch(node.textContent, /TWD|來源未知|private-source|source-6/);
  assert.equal(node.querySelector("button").textContent, "重新載入");
  const recovery = await run("retry");
  authorized(recovery);
  assert.notEqual(recovery.response.headers.get("x-correlation-id"), failure.body.correlation_id);
  assert.match(node.textContent, /-220\.0 TWD · 預期效益下降/);
  assert.equal(node.querySelector("button"), null);
});
