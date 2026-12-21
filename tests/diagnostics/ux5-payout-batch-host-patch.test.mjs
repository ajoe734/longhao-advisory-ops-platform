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

// Both runs execute the same assertions. Only the source tree changes.
const baseline = process.env.PAYOUT_BASELINE === "1";
assert.equal(execFileSync("git", ["hash-object", join(root, "src/features/commissions/PayoutPanel.tsx")],
  { encoding: "utf8" }).trim(), "bd0bb4863de6f1a6240a39498dc01556cb5eaafc");
await cp(fileURLToPath(new URL("package.json", admin)), join(root, "package.json"));

async function bundle(name) {
  const [result] = await build({
    root, cacheDir: join(tree, "cache-" + name), configFile: false, logLevel: "error",
    build: {
      write: false,
      lib: { entry: "src/features/commissions/index.ts", formats: ["cjs"] },
      rolldownOptions: { external: ["react", "react/jsx-runtime"] },
    },
  });
  const mod = { exports: {} };
  new Function("module", "exports", "require", result.output.find(c => c.isEntry).code)(mod, mod.exports, require);
  return mod.exports;
}

const git = args => execFileSync("git", ["apply", ...args, patch], {
  cwd: tree, env: { PATH: process.env.PATH, GIT_CEILING_DIRECTORIES: tmpdir() },
});
assert.match(git(["--numstat"]).toString(), /^\d+\s+\d+\tapps\/admin\/src\/features\/commissions\/PayoutPanel\.tsx\n$/);
if (!baseline) {
  git(["--check", "--whitespace=error"]);
  git(["--whitespace=error"]);
}
const { CommissionWorkbench, FetchM12Api } = await bundle(baseline ? "before" : "after");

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
const response = (value, etag = '"' + value.version + '"') => Response.json(value, { headers: { ETag: etag } });
const approved = { ...A, state: "approved", version: 4, allowed_actions: [] };
const panel = () => document.querySelector('[aria-labelledby="m12-payout-title"]');
const find = selector => panel().querySelector(selector);
const button = name => [...panel().querySelectorAll("button")].find(b => b.textContent === name);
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

function mount(t) {
  const reads = [], commands = [], unexpected = [];
  const random = t.mock.method(globalThis.crypto, "getRandomValues");
  const url = "/api/v1/commissions/payout-batches/";
  function session() {
    const api = new FetchM12Api("/api/v1", (path, init) => {
      const gate = Promise.withResolvers();
      if (!init.method && path.startsWith(url)) {
        reads.push({ path, gate });
      } else if (init.method === "POST" && path.startsWith(url) && path.endsWith("/approval")) {
        const { "If-Match": etag, "Idempotency-Key": key } = init.headers;
        commands.push({ path, etag, body: JSON.parse(init.body), key, gate });
      } else {
        unexpected.push({ path, method: init.method });
      }
      return gate.promise;
    });
    act(() => root.render(createElement(CommissionWorkbench, { api })));
  }
  const root = createRoot(document.querySelector("main"));
  session();
  t.after(() => {
    act(() => root.unmount());
    assert.deepEqual(unexpected, []);
  });

  function start(batch, trigger = "查詢") {
    const count = reads.length;
    if (trigger === "查詢") enter(query(), batch.id);
    act(() => button(trigger).click());
    assert.equal(reads.length, count + 1);
    assert.equal(reads[count].path, url + batch.id);
    return {
      finish: (value = batch, etag) => act(async () => { reads[count].gate.resolve(response(value, etag)); }),
      fail: () => act(async () => { reads[count].gate.reject(new Error("synthetic network failure")); }),
    };
  }

  async function open(decision = "approve") {
    await start(A).finish();
    assert.deepEqual(screen(), ready(A));
    confirm(decision, "CHECK_A");
  }

  function confirm(decision, reason) {
    act(() => button("開始核定").click());
    const select = form().querySelector("select");
    assert.equal(select.value, "approve");
    assert.equal(form().querySelector("input").value, "");
    act(() => {
      select.value = decision;
      select.dispatchEvent(new window.Event("change", { bubbles: true }));
    });
    enter(form().querySelector("input"), reason);
    assert.equal(select.value, decision);
    assert.equal(form().querySelector("input").value, reason);
    assert.equal(button("送出").disabled, false);
  }

  function check(expected) {
    const actual = commands.map(({ path, etag, body }) => ({ path, etag, body }));
    const keys = new Set(commands.map(command => command.key));
    const generated = random.mock.calls.filter(call => call.arguments[0].length === 16).length;
    t.diagnostic(JSON.stringify({ screen: screen(), generated, distinctKeys: keys.size, actual }));
    assert.deepEqual(actual, expected);
    assert.equal(keys.size, expected.length);
    assert.equal(generated, expected.length);
    for (const { key } of commands) assert.match(key, /^m12-[0-9a-f]{32}$/);
  }
  return { start, open, confirm, check, commands, session };
}

const approvalOnA = {
  path: "/api/v1/commissions/payout-batches/" + A.id + "/approval",
  etag: '"3"', body: { decision: "approve", reason_code: "CHECK_A" },
};
const submit = () => button("送出").click();

test("DEV-4 B finishes first, late A must not replace B", async t => {
  const { start } = mount(t);
  const a = start(A), b = start(B);
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  await a.finish();
  assert.deepEqual(screen(), ready(B));
});

test("DEV-4 A finishes first, B must stay pending until B completes", async t => {
  const { start } = mount(t);
  const a = start(A), b = start(B);
  await a.finish();
  const intermediate = screen();
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  assert.deepEqual(intermediate, { ...ready(B), id: undefined, status: "載入中…" });
});

test("DEV-4 late A failure must not hide B", async t => {
  const { start } = mount(t);
  const a = start(A), b = start(B);
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  await a.fail();
  assert.deepEqual(screen(), ready(B));
});

test("DEV-4 control — no approval action on initial read", async t => {
  const { start, check } = mount(t);
  await start({ ...A, allowed_actions: [] }).finish();
  assert.deepEqual(screen(), ready(A));
  assert.ok(!button("開始核定"), "approval must be unavailable");
  assert.ok(!form(), "decision form must be closed");
  check([]);
});

test("DEV-4 control — cancel sends nothing", async t => {
  const { open, check } = mount(t);
  await open();
  act(() => button("取消").click());
  assert.ok(!form(), "decision form must be closed");
  assert.deepEqual(screen(), ready(A));
  check([]);
});

test("DEV-4 control — single approval of A", async t => {
  const { open, check, commands } = mount(t);
  await open();
  act(submit);
  check([approvalOnA]);
  await act(async () => {
    commands[0].gate.resolve(response(approved));
  });
  assert.ok(!form(), "decision form must be closed");
  assert.deepEqual(screen(), ready(A));
  assert.match(document.body.textContent, /批次已核准/);
  check([approvalOnA]);
});

test("DEV-4 A rejection must not transfer to B", async t => {
  const { start, open, confirm, check } = mount(t);
  await open("reject");
  await start(B).finish();
  assert.deepEqual(screen(), ready(B));
  // DEV-4 allowed a genuinely pinned A form. This patch explicitly revokes it instead.
  if (form()) act(submit);
  check([]);
  assert.ok(!form(), "decision form must be closed");
  confirm("approve", "CHECK_B");
  assert.ok(form().textContent.includes(B.id));
  assert.match(form().textContent, /版本 8/);
  act(submit);
  check([{ path: "/api/v1/commissions/payout-batches/" + B.id + "/approval",
    etag: '"8"', body: { decision: "approve", reason_code: "CHECK_B" } }]);
});

test("DEV-4 A form must not authorize B without allowed_actions", async t => {
  const { start, open, check } = mount(t);
  await open();
  await start({ ...B, allowed_actions: [] }).finish();
  assert.deepEqual(screen(), ready(B));
  assert.ok(!button("開始核定"), "approval must be unavailable");
  if (form()) act(submit);
  check([]);
  assert.ok(!form(), "decision form must be closed");
});

test("DEV-4 synchronous double submit before React commits", async t => {
  const { open, check } = mount(t);
  await open();
  const send = button("送出");
  act(() => {
    send.click();
    send.click();
  });
  check([approvalOnA]);
});

test("DEV-4 processing blocks re-entry while the first command is unresolved", async t => {
  const { open, check } = mount(t);
  await open();
  act(submit);
  assert.match(screen().status, /處理中/);
  check([approvalOnA]);
  act(submit);
  check([approvalOnA]);
  assert.equal(button("送出").disabled, true);
  act(() => form().dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true })));
  check([approvalOnA]);
});
