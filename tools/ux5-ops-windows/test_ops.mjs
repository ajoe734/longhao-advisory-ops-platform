import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { INVENTORY, ProductViolationError, checkWrite, classifyError, runCases } from "./ops.mjs";

const HERE = fileURLToPath(new URL(".", import.meta.url));
const JOURNEYS = resolve(HERE, "../../apps/admin/tests/ux5/UX5-OPS/journeys.mjs");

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

test("classifyError separates product assertions, journey timeouts, and tool errors", () => {
  const assertionErr = (() => {
    try {
      assert.equal(1, 2);
    } catch (err) {
      return err;
    }
  })();
  const makeTimeout = message => Object.assign(new Error(message), { name: "TimeoutError" });

  // Product failures.
  assert.equal(classifyError(assertionErr), "product_failure");
  assert.equal(classifyError(new ProductViolationError("blocked request")), "product_failure");

  // Operation-wait timeouts while browser is connected and exercising journey steps.
  for (const msg of [
    "locator.waitFor: Timeout 30000ms exceeded.",
    "locator.click: Timeout 30000ms exceeded.",
    'page.waitForResponse: Timeout 30000ms exceeded while waiting for event "response"',
    "locator.innerText: Timeout 30000ms exceeded.",
  ]) {
    assert.equal(classifyError(makeTimeout(msg), { browserConnected: true, phase: "exercise" }), "journey_timeout", msg);
    assert.equal(classifyError(makeTimeout(msg), { browserConnected: true, phase: "create_context" }), "tool_error", msg);
    assert.equal(classifyError(makeTimeout(msg), { browserConnected: false, phase: "exercise" }), "tool_error", msg);
  }

  // Tool-action timeouts, generic unclassified timeouts, and infrastructure timeouts.
  for (const msg of [
    "browser.newContext: Timeout 30000ms exceeded.",
    "context.newPage: Timeout 30000ms exceeded.",
    "page.goto: Timeout 30000ms exceeded.",
    "page.screenshot: Timeout 30000ms exceeded.",
    "locator.evaluate: Timeout 30000ms exceeded.",
    "locator.boundingBox: Timeout 30000ms exceeded.",
    "Timeout 30000ms exceeded.",
    "Target page, context or browser has been closed",
    "net::ERR_CONNECTION_REFUSED",
  ]) {
    assert.equal(classifyError(makeTimeout(msg), { browserConnected: true, phase: "exercise" }), "tool_error", msg);
  }

  // Unclassified non-timeout exceptions.
  assert.equal(classifyError(new Error("unexpected boom")), "tool_error");
  assert.equal(classifyError(new TypeError("cannot read property")), "tool_error");
  assert.equal(classifyError(Object.assign(new Error("missing file"), { code: "ENOENT" })), "tool_error");
});

test("runCases isolates product failures, keeps remaining cases running, and captures failure screenshot", async () => {
  const out = mkdtempSync(resolve(tmpdir(), "ux5-ops-test-"));
  try {
    const meta = { product: "a".repeat(40), tool: "b".repeat(40), run: "123", attempt: "1" };
    const cases = {
      denied: { status: "not_run", steps: [] },
      delivery: { status: "not_run", steps: [] },
      vendor: { status: "not_run", steps: [] },
    };
    const closed = [];
    const receipt = await runCases({
      cases,
      output: out,
      meta,
      async createContext(name) {
        return {
          name,
          async close() {
            closed.push(name);
          },
        };
      },
      async exerciseCase(name, row) {
        if (name === "denied") {
          row.steps.push({ label: "step0", sha256: "1".repeat(64) });
          return;
        }
        if (name === "delivery") {
          row.steps.push({ label: "before-fail", sha256: "2".repeat(64) });
          assert.equal("actual", "expected");
        }
        row.writes = INVENTORY.vendor.actions.map(action => ({ action, version: '"1"', id: "id-1" }));
        row.steps.push({ label: "vendor-ok", sha256: "3".repeat(64) });
      },
      async captureFailure(name) {
        return { file: `${name}-failure.png`, sha256: "f".repeat(64) };
      },
    });

    assert.deepEqual(closed, ["denied", "delivery", "vendor"]);
    assert.equal(receipt.cases.denied.status, "passed");
    assert.equal(receipt.cases.delivery.status, "failed");
    assert.equal(receipt.cases.delivery.failure.kind, "product_failure");
    assert.equal(receipt.cases.delivery.failure.step_index, 1);
    assert.deepEqual(receipt.cases.delivery.failure_screenshot, { file: "delivery-failure.png", sha256: "f".repeat(64) });
    assert.equal(receipt.cases.delivery.tool_error, null);
    assert.equal(receipt.cases.vendor.status, "passed");
    assert.deepEqual(receipt.tool_errors, []);

    for (const name of Object.keys(cases)) {
      const tracePath = resolve(out, `${name}.json`);
      assert.equal(existsSync(tracePath), true);
      const trace = JSON.parse(readFileSync(tracePath, "utf8"));
      assert.equal(trace.case, name);
      assert.equal(trace.status, receipt.cases[name].status);
    }
  } finally {
    rmSync(out, { recursive: true, force: true });
  }
});

test("runCases records unclassified exceptions as not_run tool_error without misclassifying as product failure", async () => {
  const out = mkdtempSync(resolve(tmpdir(), "ux5-ops-test-"));
  try {
    const meta = { product: "a".repeat(40), tool: "b".repeat(40), run: "123", attempt: "1" };
    const cases = {
      denied: { status: "not_run", steps: [] },
      privacy: { status: "not_run", steps: [] },
    };
    const receipt = await runCases({
      cases,
      output: out,
      meta,
      async createContext() {
        return { async close() {} };
      },
      async exerciseCase(name, row) {
        if (name === "denied") {
          throw new TypeError("driver null dereference");
        }
        row.writes = INVENTORY.privacy.actions.map(action => ({ action, version: '"1"', id: "id-2" }));
      },
      async captureFailure() {
        throw new Error("should not capture product failure screenshot for tool_error");
      },
    });

    assert.equal(receipt.cases.denied.status, "not_run");
    assert.equal(receipt.cases.denied.failure, null);
    assert.equal(receipt.cases.denied.failure_screenshot, null);
    assert.equal(receipt.cases.denied.tool_error.kind, "tool_error");
    assert.match(receipt.cases.denied.tool_error.message, /driver null dereference/);
    assert.equal(receipt.tool_errors.length, 1);
    assert.equal(receipt.cases.privacy.status, "passed");
  } finally {
    rmSync(out, { recursive: true, force: true });
  }
});

test("runCases records journey_timeout as failed with screenshot and preserves blocked_reasons (F1a/F2)", async () => {
  const out = mkdtempSync(resolve(tmpdir(), "ux5-ops-test-"));
  try {
    const meta = { product: "a".repeat(40), tool: "b".repeat(40), run: "123", attempt: "1" };
    const cases = {
      vendor: { status: "not_run", steps: [] },
      privacy: { status: "not_run", steps: [] },
    };
    const id = "5479ae29-1855-59d6-b886-1b62d022ecd5";
    const receipt = await runCases({
      cases,
      output: out,
      meta,
      async createContext() {
        return { async close() {} };
      },
      async exerciseCase(name, row) {
        if (name === "vendor") {
          row.steps.push(
            { label: "待異人核定 · v1", sha256: "1".repeat(64) },
            { label: "已核定 · v2", sha256: "2".repeat(64) },
          );
          row.writes.push(
            { action: "submit", version: '"0"', id },
            { action: "approve", version: '"1"', id },
          );
          // Simulate route handler rejecting a wrong 3rd POST via checkWrite before waitForResponse times out.
          const badUrl = new URL(`http://127.0.0.1:1234/api/v1/operations/vendor-engagements/${id}/actions`);
          const headers = { authorization: "synthetic", "if-match": '"2"', "idempotency-key": "k3" };
          try {
            row.writes.push(checkWrite("vendor", row.writes.length, badUrl, headers, { action: "approve" }));
          } catch (routeErr) {
            row.blocked_reasons.push(`blocked POST ${badUrl.href}: ${String(routeErr?.message ?? routeErr)}`);
          }
          throw Object.assign(
            new Error('page.waitForResponse: Timeout 30000ms exceeded while waiting for event "response"'),
            { name: "TimeoutError" },
          );
        }
        row.writes = INVENTORY.privacy.actions.map(action => ({ action, version: '"1"', id: "id-2" }));
      },
      async captureFailure(name) {
        return { file: `${name}-failure.png`, sha256: "f".repeat(64) };
      },
    });

    assert.equal(receipt.cases.vendor.status, "failed");
    assert.equal(receipt.cases.vendor.failure.kind, "journey_timeout");
    assert.equal(receipt.cases.vendor.failure.name, "TimeoutError");
    assert.equal(receipt.cases.vendor.failure.step_index, 2);
    assert.equal(receipt.cases.vendor.writes.length, 2);
    assert.equal(receipt.cases.vendor.blocked_reasons.length, 1);
    assert.deepEqual(receipt.cases.vendor.failure_screenshot, { file: "vendor-failure.png", sha256: "f".repeat(64) });
    assert.equal(receipt.cases.vendor.tool_error, null);
    assert.equal(receipt.cases.privacy.status, "passed");
  } finally {
    rmSync(out, { recursive: true, force: true });
  }
});

test("runCases records browser/nav/screenshot timeouts as not_run tool_error (F2)", async () => {
  const out = mkdtempSync(resolve(tmpdir(), "ux5-ops-test-"));
  try {
    const meta = { product: "a".repeat(40), tool: "b".repeat(40), run: "123", attempt: "1" };
    const cases = {
      denied: { status: "not_run", steps: [] },
      delivery: { status: "not_run", steps: [] },
      incident: { status: "not_run", steps: [] },
      privacy: { status: "not_run", steps: [] },
    };
    const makeTimeout = message => Object.assign(new Error(message), { name: "TimeoutError" });
    const receipt = await runCases({
      cases,
      output: out,
      meta,
      async createContext(name) {
        if (name === "denied") {
          throw makeTimeout("browser.newContext: Timeout 30000ms exceeded.");
        }
        return { async close() {} };
      },
      async exerciseCase(name, row) {
        if (name === "delivery") {
          throw makeTimeout("page.goto: Timeout 30000ms exceeded.");
        }
        if (name === "incident") {
          throw makeTimeout("page.screenshot: Timeout 30000ms exceeded.");
        }
        row.writes = INVENTORY.privacy.actions.map(action => ({ action, version: '"1"', id: "id-3" }));
      },
      async captureFailure() {
        throw new Error("should not capture failure screenshot for tool_error");
      },
    });

    for (const name of ["denied", "delivery", "incident"]) {
      assert.equal(receipt.cases[name].status, "not_run");
      assert.equal(receipt.cases[name].failure, null);
      assert.equal(receipt.cases[name].failure_screenshot, null);
      assert.equal(receipt.cases[name].tool_error.kind, "tool_error");
    }
    assert.equal(receipt.tool_errors.length, 3);
    assert.equal(receipt.cases.privacy.status, "passed");
  } finally {
    rmSync(out, { recursive: true, force: true });
  }
});

test("INVENTORY matches run_ops.py CASES and journeys.mjs switch cases", () => {
  const pythonCmd = process.platform === "win32" ? "python" : "python3";
  const raw = execFileSync(
    pythonCmd,
    ["-B", "-c", "import json, sys; sys.path.insert(0, sys.argv[1]); import run_ops; print(json.dumps(list(run_ops.CASES.items()), ensure_ascii=False))", HERE],
    { encoding: "utf8" },
  );
  const pyEntries = JSON.parse(raw);
  const jsEntries = Object.entries(INVENTORY).map(([name, info]) => [name, [info.steps, info.actions]]);
  assert.deepEqual(jsEntries, pyEntries);

  const journeysSource = readFileSync(JOURNEYS, "utf8");
  for (const name of Object.keys(INVENTORY)) {
    assert.match(journeysSource, new RegExp(`case "${name}":`));
  }
});
