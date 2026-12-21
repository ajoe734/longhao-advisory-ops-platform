// node --test tests/diagnostics/ux5-payout-batch-host-patch.test.mjs
import { tmpdir } from "node:os";
import { execFileSync } from "node:child_process";
import assert from "node:assert/strict";
import { cp, mkdtemp, rm, symlink } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<main></main>", { url: "https://admin.invalid/" });
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

// Confine the mutable copy and git invocation to a disposable tree; never touch the real source.
const tree = await mkdtemp(join(tmpdir(), "payout-host-"));
after(() => rm(tree, { recursive: true, force: true }));
const root = join(tree, "apps/admin");
await cp(fileURLToPath(new URL("src", admin)), join(root, "src"), { recursive: true });
await symlink(fileURLToPath(new URL("node_modules", admin)), join(root, "node_modules"), "dir");
const patch = fileURLToPath(new URL("../../project/ux-v5-evidence/UX5-BONUS/payout-batch-host.patch", import.meta.url));

async function bundle(name) {
  const [result] = await build({
    root, cacheDir: join(tree, "cache-" + name), configFile: false, logLevel: "error",
    build: {
      write: false,
      lib: { entry: "src/features/commissions/PayoutPanel.tsx", formats: ["cjs"] },
      rolldownOptions: { external: ["react", "react/jsx-runtime"] },
    },
  });
  const mod = { exports: {} };
  new Function("module", "exports", "require", result.output.find(c => c.isEntry).code)(mod, mod.exports, require);
  return mod.exports;
}

const { PayoutPanel: Before } = await bundle("before");
const git = args => execFileSync("git", ["apply", ...args, patch], {
  cwd: tree, env: { PATH: process.env.PATH, GIT_CEILING_DIRECTORIES: tmpdir() },
});
assert.match(git(["--numstat"]).toString(), /^\d+\s+\d+\tapps\/admin\/src\/features\/commissions\/PayoutPanel\.tsx\n$/);
git(["--check"]);
git([]);
const { PayoutPanel: After } = await bundle("after");

const uuid = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const A = {
  id: uuid(1), version: 3, tenant_id: uuid(10), run_ids: [uuid(11)],
  created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-02T00:00:00Z",
  allowed_actions: ["approve_commission_payout_batch"], state: "approval_pending",
  total: { amount: "100", currency: "TWD" }, line_count: 1,
  export_asset_id: null, control_sha256: "a".repeat(64),
};
const B = {
  ...A, id: uuid(2), version: 8, run_ids: [uuid(12)],
  total: { amount: "200", currency: "TWD" }, control_sha256: "b".repeat(64),
};
const response = value => ({ value, etag: '"' + value.version + '"', replayed: false });
const find = selector => document.querySelector(selector);
const button = name => [...document.querySelectorAll("button")].find(b => b.textContent === name);
const form = () => find('form[aria-label="核定發放批次"]');
const query = () => find(".m12-inline-query input");
const screen = () => ({
  query: query().value, id: find("dl dd")?.textContent,
  alert: find('[role="alert"]')?.textContent, status: find('[role="status"]')?.textContent,
});
const ready = batch => ({ query: batch.id, id: batch.id, alert: undefined, status: undefined });

function enter(input, value) {
  act(() => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  });
}

function mount(t, Component) {
  const reads = [], commands = [], keys = new Set();
  const api = {
    getCommissionPayoutBatch(id) {
      const gate = Promise.withResolvers();
      reads.push({ id, gate });
      return gate.promise;
    },
    approveCommissionPayoutBatch(id, etag, body, key) {
      const gate = Promise.withResolvers();
      keys.add(key);
      commands.push({ id, etag, body: { ...body }, key, gate });
      return gate.promise;
    },
  };
  const root = createRoot(find("main"));
  act(() => root.render(createElement(Component, { api })));
  t.after(() => act(() => root.unmount()));

  function start(batch) {
    const count = reads.length;
    enter(query(), batch.id);
    act(() => button("查詢").click());
    assert.equal(reads.length, count + 1);
    assert.equal(reads[count].id, batch.id);
    return {
      finish: () => act(async () => { reads[count].gate.resolve(response(batch)); }),
      fail: () => act(async () => { reads[count].gate.reject(new Error("synthetic network failure")); }),
    };
  }

  async function open(decision = "approve") {
    await start(A).finish();
    assert.deepEqual(screen(), ready(A));
    act(() => button("開始核定").click());
    const select = form().querySelector("select");
    act(() => {
      select.value = decision;
      select.dispatchEvent(new window.Event("change", { bubbles: true }));
    });
    enter(form().querySelector("input"), "CHECK_A");
    assert.equal(select.value, decision);
    assert.equal(form().querySelector("input").value, "CHECK_A");
    assert.equal(button("送出").disabled, false);
  }

  function check(expected) {
    const actual = commands.map(({ id, etag, body }) => ({ id, etag, body }));
    t.diagnostic(JSON.stringify({ screen: screen(), count: actual.length, distinctKeys: keys.size, actual }));
    assert.deepEqual(actual, expected);
    for (const { key } of commands) assert.match(key, /^m12-[0-9a-f]{32}$/);
  }
  return { start, open, check, commands };
}

const approvalOnA = { id: A.id, etag: '"3"', body: { decision: "approve", reason_code: "CHECK_A" } };
const submit = () => button("送出").click();

// --- Baseline: the unpatched production component reproduces the DEV-4 findings. ---

test("before: finding 1 — B finishes first, late A replaces B (bug)", async t => {
  const { start } = mount(t, Before);
  const a = start(A), b = start(B);
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  await a.finish();
  assert.deepEqual(screen(), ready(A), "unpatched panel lets the late A response overwrite B");
});

test("before: finding 2 — A finishes first, intermediate screen leaks A instead of staying pending", async t => {
  const { start } = mount(t, Before);
  const a = start(A), b = start(B);
  await a.finish();
  const intermediate = screen();
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  assert.deepEqual(intermediate, ready(A), "unpatched panel shows A mid-flight though B was requested last");
});

test("before: finding 3 — late A failure after B success hides B behind an error", async t => {
  const { start } = mount(t, Before);
  const a = start(A), b = start(B);
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  await a.fail();
  const after = screen();
  assert.equal(after.alert, "失敗：ui_unexpected_error（unknown）");
  assert.equal(after.id, undefined, "B's result is wiped by the late A rejection");
});

test("before: control — no approval action on initial read", async t => {
  const { start, check } = mount(t, Before);
  await start({ ...A, allowed_actions: [] }).finish();
  assert.deepEqual(screen(), ready(A));
  assert.equal(button("開始核定"), undefined);
  assert.equal(form(), null);
  check([]);
});

test("before: control — cancel sends nothing", async t => {
  const { open, check } = mount(t, Before);
  await open();
  act(() => button("取消").click());
  assert.equal(form(), null);
  assert.deepEqual(screen(), ready(A));
  check([]);
});

test("before: control — single approval of A", async t => {
  const { open, check, commands } = mount(t, Before);
  await open();
  act(submit);
  check([approvalOnA]);
  await act(async () => {
    commands[0].gate.resolve(response({ ...A, state: "approved", version: 4, allowed_actions: [] }));
  });
  assert.equal(form(), null);
  assert.deepEqual(screen(), ready(A));
  assert.match(document.body.textContent, /批次已核准/);
  check([approvalOnA]);
});

test("before: finding 7 — A rejection form leaks onto B after switching query (bug)", async t => {
  const { start, open, check } = mount(t, Before);
  await open("reject");
  await start(B).finish();
  assert.deepEqual(screen(), ready(B));
  assert.equal(form().querySelector("select").value, "reject");
  assert.equal(form().querySelector("input").value, "CHECK_A");
  act(submit);
  check([{ id: B.id, etag: '"8"', body: { decision: "reject", reason_code: "CHECK_A" } }]);
});

test("before: finding 8 — stale form authorizes a batch without allowed_actions (bug)", async t => {
  const { start, open, check } = mount(t, Before);
  await open();
  await start({ ...B, allowed_actions: [] }).finish();
  assert.deepEqual(screen(), ready(B));
  assert.equal(button("開始核定"), undefined);
  assert.notEqual(form(), null, "stale decision form keeps rendering over the unauthorized batch");
  act(submit);
  check([{ id: B.id, etag: '"8"', body: { decision: "approve", reason_code: "CHECK_A" } }]);
});

test("before: finding 9 — synchronous double submit sends two commands (bug)", async t => {
  const { open, check } = mount(t, Before);
  await open();
  const send = button("送出");
  act(() => {
    send.click();
    send.click();
  });
  check([approvalOnA, approvalOnA]);
});

test("before: finding 10 — re-entry while processing sends a second command (bug)", async t => {
  const { open, check } = mount(t, Before);
  await open();
  act(submit);
  assert.match(screen().status, /處理中/);
  check([approvalOnA]);
  if (form()) act(submit);
  check([approvalOnA, approvalOnA]);
});

// --- Patched: the isolated copy with payout-batch-host.patch applied closes every finding. ---

test("after: B finishes first, late A must not replace B", async t => {
  const { start } = mount(t, After);
  const a = start(A), b = start(B);
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  await a.finish();
  assert.deepEqual(screen(), ready(B));
});

test("after: A finishes first, B must stay pending until B completes", async t => {
  const { start } = mount(t, After);
  const a = start(A), b = start(B);
  await a.finish();
  const intermediate = screen();
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  assert.deepEqual(intermediate, { ...ready(B), id: undefined, status: "載入中…" });
});

test("after: late A failure must not hide B", async t => {
  const { start } = mount(t, After);
  const a = start(A), b = start(B);
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  await a.fail();
  assert.deepEqual(screen(), ready(B));
});

test("after: control — no approval action on initial read", async t => {
  const { start, check } = mount(t, After);
  await start({ ...A, allowed_actions: [] }).finish();
  assert.deepEqual(screen(), ready(A));
  assert.equal(button("開始核定"), undefined);
  assert.equal(form(), null);
  check([]);
});

test("after: control — cancel sends nothing", async t => {
  const { open, check } = mount(t, After);
  await open();
  act(() => button("取消").click());
  assert.equal(form(), null);
  assert.deepEqual(screen(), ready(A));
  check([]);
});

test("after: control — single approval of A", async t => {
  const { open, check, commands } = mount(t, After);
  await open();
  act(submit);
  check([approvalOnA]);
  await act(async () => {
    commands[0].gate.resolve(response({ ...A, state: "approved", version: 4, allowed_actions: [] }));
  });
  assert.equal(form(), null);
  assert.deepEqual(screen(), ready(A));
  assert.match(document.body.textContent, /批次已核准/);
  check([approvalOnA]);
});

test("after: A rejection must not transfer to B", async t => {
  const { start, open, check } = mount(t, After);
  await open("reject");
  await start(B).finish();
  assert.deepEqual(screen(), ready(B));
  assert.equal(form().querySelector("select").value, "reject");
  assert.equal(form().querySelector("input").value, "CHECK_A");
  act(submit);
  check([{ id: A.id, etag: '"3"', body: { decision: "reject", reason_code: "CHECK_A" } }]);
});

test("after: A form must not authorize B without allowed_actions", async t => {
  const { start, open, check } = mount(t, After);
  await open();
  await start({ ...B, allowed_actions: [] }).finish();
  assert.deepEqual(screen(), ready(B));
  assert.equal(button("開始核定"), undefined);
  if (form()) act(submit);
  check([]);
});

test("after: synchronous double submit before React commits", async t => {
  const { open, check } = mount(t, After);
  await open();
  const send = button("送出");
  act(() => {
    send.click();
    send.click();
  });
  check([approvalOnA]);
});

test("after: processing blocks re-entry while the first command is unresolved", async t => {
  const { open, check } = mount(t, After);
  await open();
  act(submit);
  assert.match(screen().status, /處理中/);
  check([approvalOnA]);
  if (form()) act(submit);
  check([approvalOnA]);
});
