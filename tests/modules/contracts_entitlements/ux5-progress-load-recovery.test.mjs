import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { before } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const fixture = fileURLToPath(new URL("src/progress-load-fixture.jsx", admin));
let code;
before(async () => {
  const [bundle] = await build({
    root: fileURLToPath(admin), configFile: false, logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [{
      name: "progress-load-fixture",
      resolveId(id) { if (id === fixture) return id; },
      load(id) {
        if (id === fixture) return `
          import React from "react";
          import { flushSync } from "react-dom";
          import { createRoot } from "react-dom/client";
          import { ProgressPanel } from "./features/subscriptions/ProgressPanel";
          const root = createRoot(document.getElementById("root"));
          window.render = props => flushSync(() => root.render(React.createElement(ProgressPanel, props)));
          window.unmount = () => root.unmount();
        `;
      },
    }],
    build: { write: false, lib: { entry: fixture, formats: ["iife"], name: "ProgressTest" } },
  });
  code = bundle.output.find(item => item.type === "chunk").code;
});
const progress = {
  application_id: "synthetic-application", application_version: 3, state: "accepted",
  package_sha256: null, fixed_total: null, portfolios: [],
  customer_signature: { state: "verified", at: null },
  checks: { kyc: "passed", suitability: "passed", business_clearance: "passed" },
  company_acceptance: "accepted", contract_id: null, effective_at: null,
  payment: { state: "pending", id: null },
  entitlement: { state: "locked", active_ids: [] },
  legendflow: { state: "unknown", receipt: null }, can_withdraw: false,
};
async function until(predicate) {
  for (let i = 0; i < 150; i++) {
    if (predicate()) return;
    await delay(10);
  }
  assert.fail("expected progress UI state did not appear");
}
function page(t, fetcher, member) {
  const { window } = new JSDOM('<main id="root"></main>', {
    url: "https://synthetic.invalid/admin/", runScripts: "outside-only",
  });
  t.after(() => { window.unmount(); window.close(); });
  window.eval(code);
  window.render({ id: "synthetic-application", fetcher, member });
  const retry = () => [...window.document.querySelectorAll("button")]
    .find(button => button.textContent === "重新查詢");
  return { window, retry };
}

for (const member of [true, false]) {
  test(`${member ? "member" : "staff"}: initial 503 and repeated failure recover using GET only`, async t => {
    const calls = [];
    const fetcher = async (path, options) => {
      calls.push({ path, options });
      return calls.length <= 2
        ? Response.json({ code: "provider_unavailable", detail: "合成來源暫不可得" }, { status: 503 })
        : Response.json(progress);
    };
    const { window, retry } = page(t, fetcher, member);
    await until(() => retry() && window.document.querySelector('[role="alert"]'));
    retry().click();
    await until(() => calls.length === 2 && retry());
    retry().click();
    await until(() => window.document.querySelector("dl"));
    assert.equal(window.document.querySelector('[role="alert"]'), null);
    assert.equal(calls.length, 3);
    for (const { path, options } of calls) {
      assert.equal(path, "/api/v1/subscriptions/applications/synthetic-application");
      assert.equal(options.method, "GET");
      assert.equal(options.body, undefined);
      assert.equal(options.headers.has("Idempotency-Key"), false);
    }
    assert.match(window.document.body.textContent, /已承接/);
    assert.match(window.document.body.textContent, /尚未開通/);
  });
}

test("application change prevents a late recovery response from restoring another screen", async t => {
  let resolve;
  let calls = 0;
  const fetcher = async () => ++calls === 1
    ? Response.json({ detail: "合成來源暫不可得" }, { status: 503 })
    : new Promise(done => { resolve = done; });
  const { window, retry } = page(t, fetcher, true);
  await until(retry);
  retry().click();
  await until(() => resolve);
  window.render({ id: "another-application", member: false,
    fetcher: async () => Response.json({ detail: "查無資料" }, { status: 404 }) });
  resolve(Response.json(progress));
  await delay(30);
  assert.equal(window.document.querySelector("dl"), null);
  assert.equal(window.document.body.textContent, "");
});
