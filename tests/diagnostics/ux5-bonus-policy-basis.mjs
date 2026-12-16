// Run the production App in memory. Only transport, synthetic provider changes and
// delivery order belong to this probe. Nothing here renders a comparison.
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

process.env.TZ = "Asia/Taipei";
const mode = process.argv[2] ?? "--compare";
const admin = new URL("../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const policyPath = "/api/v1/commissions/policies";
const previewPath = "/api/v1/commissions/previews";
const modes = { A: "marketing_decay_only", B: "whole_pool_decay" };
const period = { period_start: "2026-01-01", period_end: "2026-02-01", revenue_cutoff_at: "2026-01-31T15:59:00.000Z" };
const aliases = new Map();
const findings = new Set();

function report(record) {
  // Only selected evidence reaches stdout. Use stable local aliases across requests.
  console.log(JSON.stringify(record, (_, value) => {
    if (typeof value !== "string" || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(value)) return value;
    if (!aliases.has(value)) aliases.set(value, "ref" + (aliases.size + 1));
    return aliases.get(value);
  }));
}

function fail(message, code = 4) {
  throw Object.assign(new Error(message), { exitCode: code });
}

function check(condition, message) {
  if (!condition) fail(message);
}

function transport() {
  const script = fileURLToPath(new URL("./ux5-bonus-policy-basis.py", import.meta.url));
  const child = spawn(process.env.PYTHON || "python3", ["-B", script, "--bridge"], {
    stdio: ["pipe", "ignore", "inherit", "pipe"],
  });
  const closed = new Promise(resolve => {
    child.on("error", () => resolve(2));
    child.on("close", code => resolve(code ?? 4));
  });
  const responses = createInterface({ input: child.stdio[3] })[Symbol.asyncIterator]();
  let queue = Promise.resolve();
  return {
    send(message) {
      // Serialize the pipe, never the delivery gates. A second form submission
      // can finish HTTP while the first response is still withheld from React.
      queue = queue.then(async () => {
        child.stdin.write(JSON.stringify(message) + "\n");
        const next = await responses.next();
        if (next.done) fail("HTTP bridge stopped", await closed === 2 ? 2 : 4);
        return JSON.parse(next.value);
      });
      return queue;
    },
    async close() {
      child.stdin.end();
      const code = await closed;
      if (code) fail("HTTP bridge failed", code === 2 ? 2 : 4);
    },
  };
}

async function loadApp() {
  let build, JSDOM;
  try {
    ({ build } = require("vite"));
    ({ JSDOM } = require("jsdom"));
    for (const dep of ["react", "react-dom", "@vitejs/plugin-react"]) require.resolve(dep);
  } catch (error) {
    fail("Admin dependency unavailable: " + error.message.split("\n")[0], 2);
  }
  const [bundle] = await build({
    root: fileURLToPath(admin), logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
  });
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=commission-operator#/work",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  return { window, script: bundle.output.find(item => item.type === "chunk" && item.isEntry).code };
}

async function diagnose(window, script, http) {
  const { document } = window;
  const find = selector => document.querySelector(selector);
  let pending, fault, operator;
  const keys = new Set();
  window.fetch = async (path, init = {}) => {
    try {
      const method = init.method ?? "GET";
      const headers = Object.fromEntries(new window.Headers(init.headers));
      const step = method === "POST" ? pending : undefined;
      if (method === "POST") {
        check(step && step.path === path, "Unexpected or duplicate App command");
        pending = undefined;
        check(operator && headers.authorization === operator, "Command identity mismatch");
        const key = headers["idempotency-key"];
        check(key && !keys.has(key), "Missing or reused idempotency key");
        keys.add(key);
        step.request = JSON.parse(init.body);
      }
      const reply = await http.send({ method, path, headers, body: init.body, change: step?.change });
      const { body, status } = reply.wire;
      if (path === "/internal/platform/dev-identities") {
        operator = body.items.find(row => row.key === "commission-operator" && row.roles.includes("commission_operator"))?.authorization;
      }
      if (step) {
        step.reply = reply;
        await step.gate.promise;
      }
      return Response.json(body, { status, headers: reply.wire.headers });
    } catch (error) {
      fault = error;
      throw error;
    }
  };

  async function until(read, label) {
    const deadline = Date.now() + 30000;
    do {
      if (fault) throw fault;
      const value = read();
      if (value) return value;
      await delay(10);
    } while (Date.now() < deadline);
    fail("Unavailable: " + label);
  }

  window.eval(script);
  const link = await until(() => find('.workspace-nav a[href="#/commissions"]'), "commission workspace");
  check(find(".identity select")?.value === "commission-operator", "Wrong selected identity");
  link.click();
  const form = await until(() => find('form[aria-label="執行試算"]'), "PreviewPanel form");
  const panel = form.closest("section");
  const draft = find('form[aria-label="建立政策草案"]');
  const compareButton = [...document.querySelectorAll("main button")].find(button =>
    /A\s*\/\s*B.*試算|並排試算/.test(button.textContent));
  report({ route: window.location.hash, actor: "commission_operator", entry: link.textContent,
    previewButtons: [...panel.querySelectorAll("button")].map(b => b.textContent),
    compareButton: compareButton?.textContent ?? null });
  check(window.location.hash === "#/commissions" && panel.querySelector("#m12-preview-title") && draft,
    "Wrong M12 screen");

  function fill(target, label, value) {
    const field = [...target.querySelectorAll("label")].find(el => el.textContent.startsWith(label))?.control;
    check(field && !field.disabled, "Missing editable field " + label);
    const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set;
    setter.call(field, value);
    field.dispatchEvent(new window.Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
    check(field.value === value, "Rejected value for " + label);
  }

  async function post(target, path, change) {
    const step = { path, change, gate: Promise.withResolvers() };
    const submit = target.querySelector('button[type="submit"]');
    check(target.checkValidity() && submit && !submit.disabled, "Form cannot be submitted");
    pending = step;
    submit.click();
    await until(() => step.reply, "HTTP response for " + path);
    return step;
  }

  const policies = {};
  for (const side of mode === "--compare" ? ["A", "B"] : ["A"]) {
    const fields = {
      "政策代碼": "synthetic-uc15g", "生效起始": "2026-01-01T00:00", base_pool_rate: "0.10",
      allocation_interpretation: modes[side], age_anchor: "first_paid_effective_start",
      service_lineage_rule: "sticky_assisted_share", year3_assisted_marketing_rule: "zero_unless_continuous_auto",
      pool_policy_version: "test-pool", recognition_policy_version: "test-recognition",
    };
    for (const [label, value] of Object.entries(fields)) fill(draft, label, value);
    const step = await post(draft, policyPath);
    step.gate.resolve();
    const { wire, evidence: { policy } } = step.reply;
    check(wire.status === 201 && wire.body.state === "draft" && policy.mode === modes[side] &&
      policy.policy_sha256 === wire.body.policy_sha256, "Draft creation mismatch");
    const id = await until(() => {
      const value = draft.closest("section").querySelector("dd")?.textContent;
      return value === wire.body.id && value;
    }, "draft ID on screen");
    aliases.set(id, side);
    policies[side] = id;
    report({ path: policyPath, status: wire.status, id, policy, rate: wire.body.base_pool_rate });
  }

  fill(form, "期間起", period.period_start);
  fill(form, "期間迄", period.period_end);
  fill(form, "收入截止時間", "2026-01-31T23:59");

  async function preview(scenario, side, change = "none") {
    fill(form, "policy_id", policies[side]);
    const step = await post(form, previewPath, change);
    const { request, reply: { wire, evidence } } = step;
    const { body, status } = wire;
    const { lines, policy_id, live_payable, control_total, code } = body;
    const response = { status, code, policy_id, live_payable, control_total, lines, fields: Object.keys(body) };
    report({ scenario, side, change, path: previewPath, request, response, ...evidence });
    check(request.policy_id === policies[side] && evidence.policy.mode === modes[side] &&
      Object.entries(period).every(([key, value]) => request[key] === value) &&
      request.recognition_ids?.length === 0, "Unexpected preview inputs");
    if (Object.values(evidence.formal_delta).some(Boolean)) findings.add("formal_side_effect");
    const timeout = change === "timeout";
    check(evidence.audit.length === 1 && evidence.audit[0][0] === "m12.preview_commissions" &&
      evidence.audit[0][1] === (timeout ? "rejected" : "succeeded") &&
      evidence.receipts === (timeout ? 0 : 1), "Missing audit or invalid receipt count");
    if (timeout) {
      check(status === 503 && code === "finance_basis_timeout", "Timeout not reproduced");
    } else {
      check(status === 201 && policy_id === request.policy_id, "Preview HTTP mismatch");
      if (!lines.length) fail("Empty recognition sample", 3);
      if (live_payable !== false) findings.add("payable_preview");
      check(lines.every(row => row.policy_id === policy_id) &&
        lines[0].rule_trace_codes.includes("decay:" + modes[side]), "Missing policy or intervention evidence");
    }
    return step;
  }

  function screen() {
    const rows = [...panel.querySelectorAll("tbody tr")];
    const shown = Object.keys(modes).filter(side =>
      rows.some(row => row.textContent.includes("decay:" + modes[side])));
    return { selected: aliases.get(form.querySelector("input").value), shown, rows: rows.length,
      timeout: panel.textContent.includes("finance_basis_timeout"),
      nonpayable: panel.textContent.includes("否（試算不可付款）") };
  }

  async function deliver(step) {
    step.gate.resolve();
    // Let fetch, JSON decoding and React commit finish, including a possible stale write.
    await new Promise(resolve => window.requestAnimationFrame(() => window.requestAnimationFrame(resolve)));
    if (fault) throw fault;
    return screen();
  }

  const control = await preview("control", "A", mode === "--empty" ? "none" : "seed");
  const state = await deliver(control);
  const line = control.reply.wire.body.lines[0];
  report({ scenario: "control", screen: state });
  check(state.shown.join() === "A" && state.rows === 1 && state.nonpayable &&
    panel.querySelector("tbody th")?.textContent === line.recognition_id &&
    panel.querySelector("tbody tr")?.cells[4].textContent === line.sales_award.amount, "Single preview DOM mismatch");
  if (mode !== "--compare") return;
  fail("Pair observations pending");
}

async function run() {
  check(["--control", "--compare", "--empty"].includes(mode) && process.argv.length <= 3,
    "Use --compare (default), --control or --empty");
  const { window, script } = await loadApp();
  const http = transport();
  try {
    await diagnose(window, script, http);
  } finally {
    window.close();
    await http.close();
  }
  if (findings.size) {
    report({ mode, findings: [...findings], result: "產品尚未修復", exit: 1 });
    process.exitCode = 1;
  } else {
    report({ mode, result: "PASS", exit: 0 });
  }
}

run().catch(error => {
  process.exitCode = error.exitCode ?? 4;
  report({ mode, error: error.message, exit: process.exitCode });
});
