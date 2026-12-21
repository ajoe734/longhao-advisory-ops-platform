import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

process.env.TZ = "UTC";
const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const { JSDOM } = require("jsdom");

test("M12 workbench and fetch client isolate comparison, retry and identity changes", async t => {
  const sample = JSON.parse(execFileSync("python3", [
    fileURLToPath(new URL("./test_ux5_policy_comparison.py", import.meta.url)),
  ], { encoding: "utf8" }));
  const [bundle] = await build({
    root: fileURLToPath(admin), logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [{
      name: "workbench-test",
      resolveId(id) { if (id === "virtual:comparison") return id; },
      load(id) {
        if (id === "virtual:comparison") return `
          import React from "react";
          import { createRoot } from "react-dom/client";
          import { CommissionWorkbench, FetchM12Api } from "/src/features/commissions/index.ts";
          const root = createRoot(document.getElementById("root"));
          window.mount = () => root.render(React.createElement(CommissionWorkbench, {api: new FetchM12Api()}));
        `;
      },
    }],
    build: { write: false, sourcemap: false, lib: { entry: "virtual:comparison", formats: ["iife"], name: "Test" } },
  });
  const { window } = new JSDOM('<div id="root"></div>', { runScripts: "outside-only", pretendToBeVisual: true });
  t.after(() => window.close());
  const requests = [];
  window.fetch = (url, init) => {
    const gate = Promise.withResolvers();
    requests.push({ url, init, gate });
    return gate.promise;
  };
  window.eval(bundle.output.find(item => item.isEntry).code);
  window.mount();
  const form = () => window.document.querySelector('form[aria-label="執行試算"]');
  const panel = () => form().closest("section");
  const caption = () => panel().querySelector("caption");
  async function until(predicate) {
    for (let n = 0; n < 200; n++) {
      if (predicate()) return;
      await delay(10);
    }
    assert.fail("workbench state did not settle");
  }
  await until(form);
  function fill(label, value) {
    const input = [...form().querySelectorAll("label")].find(el => el.textContent.startsWith(label)).control;
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  }
  const { request, original, revised } = sample;
  fill("policy_id", request.policy_id);
  fill("政策 B", request.compare_policy_id);
  fill("期間起", request.period_start);
  fill("期間迄", request.period_end);
  fill("收入截止時間", "2026-01-31T23:59:59");
  const keys = new Set();
  function submit() {
    const count = requests.length;
    form().querySelector('[value="compare"]').click();
    assert.equal(requests.length, count + 1);
    const { url, init, gate } = requests.at(-1);
    assert.equal(url, "/api/v1/commissions/previews");
    assert.deepEqual(JSON.parse(init.body), { ...request, revenue_cutoff_at: "2026-01-31T23:59:59.000Z" });
    const key = init.headers["Idempotency-Key"];
    assert.ok(key && !keys.has(key));
    keys.add(key);
    return async (body, status = 201) => {
      gate.resolve(Response.json(body, { status }));
      await delay(30);
    };
  }
  await submit()(original);
  await until(caption);
  assert.match(panel().textContent, /業務 -350/);
  assert.match(panel().textContent, /尚未核定/);
  assert.equal(panel().querySelectorAll("tbody td").length, 2);
  const timeout = { status: 503, code: "finance_basis_timeout", correlation_id: "synthetic" };
  for (const failure of [true, false]) {
    const old = submit();
    const next = submit();
    if (failure) await next(timeout, 503);
    else await next(revised);
    if (failure) assert.match(panel().textContent, /finance_basis_timeout/);
    else assert.ok(panel().textContent.includes(revised.basis_sha256));
    const current = panel().textContent;
    if (failure) await old(original);
    else await old(timeout, 503);
    assert.equal(panel().textContent, current);
  }
  for (const change of [
    v => { v.b.basis_sha256 = revised.basis_sha256; },
    v => { v.a.lines[0].basis.amount = "900"; },
    v => { v.b.lines[0].salesperson_id = null; },
    v => { v.a.live_payable = true; },
    v => { v.b.lines = []; },
    v => { delete v.a; },
  ]) {
    const invalid = structuredClone(original);
    change(invalid);
    await submit()(invalid);
    assert.equal(caption(), null);
    assert.match(panel().textContent, /結果未知/);
  }
  await submit()(original, 202);
  assert.equal(caption(), null);
  const stale = submit();
  fill("期間起", "2026-01-02");
  await stale(original);
  assert.equal(caption(), null);
  fill("期間起", request.period_start);
  await submit()(revised);
  assert.equal(panel().querySelectorAll("tbody tr").length, 2);
  const previous = submit();
  const before = form();
  window.mount();
  await until(() => form() !== before);
  await previous(original);
  assert.equal(caption(), null);
  assert.equal(form().querySelector("input").value, "");
});
