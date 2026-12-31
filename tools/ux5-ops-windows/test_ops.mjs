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

test("classifyError separates product assertions from unclassified and infrastructure exceptions", () => {
  const assertionErr = (() => {
    try {
      assert.equal(1, 2);
    } catch (err) {
      return err;
    }
  })();
  const timeoutErr = Object.assign(new Error("locator.waitFor: Timeout 30000ms exceeded."), { name: "TimeoutError" });
  const closedTimeoutErr = Object.assign(
    new Error("Target page, context or browser has been closed"),
    { name: "TimeoutError" },
  );
  const netTimeoutErr = Object.assign(new Error("net::ERR_CONNECTION_REFUSED"), { name: "TimeoutError" });

  assert.equal(classifyError(assertionErr), "product_failure");
  assert.equal(classifyError(new ProductViolationError("blocked request")), "product_failure");
  assert.equal(classifyError(timeoutErr, { browserConnected: true }), "product_failure");

  assert.equal(classifyError(timeoutErr, { browserConnected: false }), "tool_error");
  assert.equal(classifyError(closedTimeoutErr, { browserConnected: true }), "tool_error");
  assert.equal(classifyError(netTimeoutErr, { browserConnected: true }), "tool_error");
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
