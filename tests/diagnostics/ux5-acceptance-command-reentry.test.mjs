import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { before } from "node:test";
import { setImmediate as nextTurn } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const entry = fileURLToPath(new URL("src/acceptance-fixture.jsx", admin));
let code;
before(async () => {
  const [bundle] = await build({
    root: fileURLToPath(admin), configFile: false, logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [{
      name: "acceptance-fixture",
      resolveId(id) { if (id === entry) return id; },
      load(id) {
        if (id === entry) return `
          import React from "react";
          import { flushSync } from "react-dom";
          import { createRoot } from "react-dom/client";
          import { AcceptanceWorkbench } from "./features/contracts_entitlements/AcceptanceWorkbench";
          const root = createRoot(document.getElementById("root"));
          window.render = props => flushSync(() => root.render(React.createElement(AcceptanceWorkbench, props)));
          window.unmount = () => root.unmount();
        `;
      },
    }],
    build: { write: false, lib: { entry, formats: ["iife"], name: "AcceptanceTest" } },
  });
  code = bundle.output.find(item => item.type === "chunk").code;
});

const labels = { accept: "接受", reject: "拒絕（含已收款需觸發退款工作）", request_changes: "要求補件" };
const decisions = Object.keys(labels);
const pending = { kind: "empty", message: "尚未作出公司承接決策。" };
const processing = { kind: "processing", receiptId: "synthetic-receipt" };
const application = { applicationState: "review_in_progress", companyAcceptedAt: null, contractId: null };
const gates = {
  kyc: "approved", suitability: "suitable", clearance: "approved", payment: "pending",
  references: {
    customerSignatureId: "sig-1", kycSubmissionId: "kyc-1",
    suitabilityAssessmentId: "assessment-1", businessClearanceId: "clearance-1",
  },
};

function mount(t, overrides = {}) {
  const { window } = new JSDOM('<div id="root"></div>', { runScripts: "outside-only" });
  window.eval(code);
  const { document } = window;
  const calls = [];
  let release;
  const deferred = new Promise(resolve => { release = resolve; });
  t.after(() => {
    release();
    window.unmount();
    window.close();
  });
  function render(state) {
    window.render({
      gates, applicationStatus: application, ...overrides, state,
      onReload: () => assert.fail("unexpected reload"),
      onDecide(...args) {
        calls.push(args);
        return deferred;
      },
    });
  }
  render(pending);
  function reason(value = "  CASE_CHECK  ") {
    const input = document.querySelector("form input");
    assert.ok(input);
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  }
  function click(...actions) {
    for (const action of actions) {
      const button = [...document.querySelectorAll("form button")].find(b => b.textContent === labels[action]);
      assert.ok(button, action);
      button.click();
    }
  }
  function check(...expected) {
    const counts = decisions.map(action => calls.filter(([decision]) => decision === action).length);
    t.diagnostic(`accept/reject/request_changes = ${counts.join("/")}`);
    assert.deepEqual(calls, expected.map(action => [action, "CASE_CHECK"]));
  }
  return { render, reason, click, check, release, document };
}

for (const [index, action] of decisions.entries()) {
  test(`single ${action}`, t => {
    const ui = mount(t);
    ui.reason();
    ui.click(action);
    ui.check(action);
  });

  test(`same turn double ${action}`, t => {
    const ui = mount(t);
    ui.reason();
    ui.click(action, action);
    ui.check(action);
  });

  test(`same turn mixed starting with ${action}`, t => {
    const ui = mount(t);
    ui.reason();
    ui.click(action, decisions[(index + 1) % 3], decisions[(index + 2) % 3]);
    ui.check(action);
  });

  test(`processing blocks ${action}`, t => {
    const ui = mount(t);
    ui.reason();
    ui.render(processing);
    assert.match(ui.document.querySelector('[role="status"]').textContent, /synthetic-receipt/);
    ui.click(action);
    ui.check();
  });
}

test("pending callback survives a turn and same-case rerender", async t => {
  const ui = mount(t);
  ui.reason();
  ui.click("reject");
  await nextTurn();
  ui.render({ ...pending });
  ui.click("accept", "request_changes");
  ui.check("reject");
});

test("settled callback and restored pending case permit a fresh decision", async t => {
  const ui = mount(t);
  ui.reason();
  ui.click("request_changes");
  ui.render(processing);
  ui.release();
  await nextTurn();
  ui.render(pending);
  ui.reason();
  ui.click("accept");
  ui.check("request_changes", "accept");
});

test("already accepted projection", t => {
  const ui = mount(t, { applicationStatus: {
    ...application, applicationState: "accepted", companyAcceptedAt: "2026-12-01T00:00:00Z",
  } });
  ui.reason();
  ui.click(...decisions);
  ui.check();
});

test("denied removes decision controls", t => {
  const ui = mount(t);
  ui.reason();
  ui.render({ kind: "denied" });
  assert.match(ui.document.querySelector('[role="alert"]').textContent, /無權限/);
  assert.equal(ui.document.querySelector("button"), null);
  ui.check();
});

test("blank reason", t => {
  const ui = mount(t);
  ui.reason("  ");
  ui.click(...decisions);
  ui.check();
});

for (const action of ["reject", "request_changes"]) {
  test(`failed KYC blocks accept but allows ${action}`, t => {
    const ui = mount(t, { gates: { ...gates, kyc: "rejected" } });
    ui.reason();
    ui.click("accept", action);
    ui.check(action);
  });
}

test("ready row without decide_company_acceptance permission", t => {
  const ui = mount(t);
  const at = "2026-12-01T00:00:00Z";
  ui.render({ kind: "ready", value: {
    id: "decision-1", application_id: "application-1", tenant_id: "tenant-1", version: 1,
    created_at: at, updated_at: at, decided_at: at, actor_id: "actor-1", allowed_actions: [],
    decision: "request_changes", decision_evidence_ids: [], intended_effective_at: null, contract_id: null,
  } });
  ui.reason();
  ui.click(...decisions);
  ui.check();
});

test("settling alone cannot unlock a processing receipt", async t => {
  const ui = mount(t);
  ui.reason();
  ui.click("accept");
  ui.render(processing);
  ui.release();
  await nextTurn();
  ui.click("reject", "request_changes");
  ui.check("accept");
});
