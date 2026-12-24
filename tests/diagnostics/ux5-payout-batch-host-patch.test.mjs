// PAYOUT_BASELINE=1 node --test --test-name-pattern='^DEV-4 ' tests/diagnostics/ux5-payout-batch-host-patch.test.mjs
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
      } else if (init.method === "POST" && (path === "/api/v1/commissions/payout-batches" ||
          (path.startsWith(url) && path.endsWith("/approval")))) {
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
  return { start, open, confirm, check, commands, reads, session };
}

const approvalOnA = {
  path: "/api/v1/commissions/payout-batches/" + A.id + "/approval",
  etag: '"3"', body: { decision: "approve", reason_code: "CHECK_A" },
};
const approvalOnB = {
  path: "/api/v1/commissions/payout-batches/" + B.id + "/approval",
  etag: '"8"', body: { decision: "approve", reason_code: "CHECK_B" },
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
  t.diagnostic(JSON.stringify({ intermediate }));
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
  assert.match(panel().textContent, /批次已核准/);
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
  check([approvalOnB]);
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

const problem = status => Response.json({
  status, code: "synthetic_error", detail: "synthetic", correlation_id: uuid(30),
  retryable: status >= 500, current_version: status === 412 ? 5 : null,
}, { status });
const notice = () => find('aside[aria-label="核定結果"]');
const field = label => [...panel().querySelectorAll("dt")].find(dt => dt.textContent === label)?.nextElementSibling.textContent;
function checkNotice(message) {
  assert.ok(notice()?.textContent.includes(A.id));
  assert.match(notice().textContent, /送出版本 3/);
  assert.match(notice().textContent, message);
}

test("editing the query invalidates a pending read and the open confirmation immediately", async t => {
  const { start, open, check } = mount(t);
  await open("reject");
  const old = button("送出");
  enter(query(), B.id);
  assert.ok(!form() && !button("開始核定"));
  act(() => old.click());
  const read = start(B);
  enter(query(), A.id);
  await read.finish();
  assert.deepEqual(screen(), { ...ready(A), id: undefined });
  assert.ok(!button("開始核定"));
  check([]);
});

test("refresh of A revokes the old decision on lost permission and requires explicit confirmation of v5", async t => {
  const { start, open, confirm, commands, check } = mount(t);
  await open("reject");
  assert.ok(form().textContent.includes(A.id));
  assert.match(form().textContent, /版本 3/);
  await start({ ...A, allowed_actions: [] }, "重新查詢批次").finish();
  assert.ok(!form() && !button("開始核定"));
  check([]);
  await start({ ...A, version: 5 }).finish();
  assert.ok(!form());
  confirm("reject", "RECHECK_A");
  assert.match(form().textContent, /版本 5/);
  act(submit);
  const rejection = { ...approvalOnA, etag: '"5"', body: { decision: "reject", reason_code: "RECHECK_A" } };
  check([rejection]);
  await act(async () => commands[0].gate.resolve(response({ ...A, version: 6, state: "failed", allowed_actions: [] })));
  assert.match(notice().textContent, /送出版本 5.*批次已拒絕/);
  assert.equal(field("version"), "6");
  assert.equal(field("state"), "failed");
  assert.ok(!form() && !button("開始核定"));
  check([rejection]);
});

test("a different batch or inconsistent ETag cannot supply an approval target", async t => {
  const { start, check } = mount(t);
  for (const [batch, etag] of [[B, '"8"'], [A, '"4"'], [A, ""]]) {
    await start(A).finish(batch, etag);
    assert.equal(screen().id, undefined);
    assert.ok(screen().alert && !form() && !button("開始核定"));
  }
  check([]);
});

for (const status of [403, 412, 422]) {
  test("decision " + status + " keeps the original reference and unlocks only after another read", async t => {
    const { start, open, confirm, commands, check } = mount(t);
    await open();
    act(submit);
    await act(async () => commands[0].gate.resolve(problem(status)));
    checkNotice(/核定失敗/);
    assert.match(screen().alert, status === 403 ? /沒有權限/ : status === 412 ? /版本衝突.*5/ : /synthetic_error/);
    if (status === 403) assert.equal(screen().id, undefined);
    assert.ok(!form() && !button("開始核定"));
    check([approvalOnA]);
    await start({ ...A, version: 5 }, "查詢原批次").finish();
    assert.ok(!form() && !notice());
    confirm("approve", "CHECK_V5");
    act(submit);
    check([approvalOnA, { ...approvalOnA, etag: '"5"', body: { decision: "approve", reason_code: "CHECK_V5" } }]);
  });
}

for (const [name, settle] of [
  ["network failure", gate => gate.reject(new Error("synthetic disconnect"))],
  ["503", gate => gate.resolve(problem(503))],
  ["wrong batch", gate => gate.resolve(response({ ...approved, id: B.id }))],
  ["wrong tenant", gate => gate.resolve(response({ ...approved, tenant_id: uuid(99) }))],
  ["old version", gate => gate.resolve(response({ ...approved, version: 3 }))],
  ["wrong decision", gate => gate.resolve(response({ ...approved, state: "failed" }))],
]) {
  test("unknown outcome after " + name + " requires only a manual GET of the original batch", async t => {
    const { start, open, reads, commands, check } = mount(t);
    await open();
    act(submit);
    await act(async () => settle(commands[0].gate));
    checkNotice(/核定結果未知.*勿重送/);
    assert.equal(field("id"), A.id);
    assert.equal(field("version"), "3");
    assert.equal(field("state"), "approval_pending");
    assert.ok(!form() && !button("開始核定"));
    assert.equal(reads.length, 1);
    check([approvalOnA]);
    await start(approved, "查詢原批次").finish();
    assert.equal(field("state"), "approved");
    assert.equal(field("version"), "4");
    assert.ok(!notice() && !button("開始核定"));
    check([approvalOnA]);
  });
}

for (const [outcome, settle, message] of [
  ["success", gate => gate.resolve(response(approved)), /批次已核准/],
  ["denied", gate => gate.resolve(problem(403)), /核定失敗/],
  ["unknown", gate => gate.reject(new Error("synthetic disconnect")), /核定結果未知/],
]) {
  test("switching to B isolates A's late " + outcome + " and releases the submission lock", async t => {
    const { start, open, confirm, commands, check } = mount(t);
    await open();
    act(submit);
    await start(B).finish();
    assert.ok(!form() && !button("開始核定"));
    checkNotice(/核定處理中/);
    await act(async () => settle(commands[0].gate));
    checkNotice(message);
    assert.deepEqual(screen(), ready(B));
    assert.equal(field("version"), "8");
    assert.equal(field("state"), "approval_pending");
    check([approvalOnA]);
    confirm("approve", "CHECK_B");
    act(submit);
    check([approvalOnA, approvalOnB]);
  });
}

test("a read begun during approval does not resolve an unknown outcome or unlock the submitted version", async t => {
  const { start, open, commands, check } = mount(t);
  await open();
  act(submit);
  const a = start(A);
  await act(async () => commands[0].gate.reject(new Error("synthetic disconnect")));
  await a.finish();
  checkNotice(/核定結果未知/);
  assert.ok(!form() && !button("開始核定"));
  await start(approved, "查詢原批次").finish();
  assert.equal(field("version"), "4");
  check([approvalOnA]);
});

test("a later read of the same ID wins over an earlier approval response", async t => {
  const { start, open, commands, check } = mount(t);
  await open();
  act(submit);
  await start({ ...approved, state: "exported", version: 5 }).finish();
  await act(async () => commands[0].gate.resolve(response(approved)));
  checkNotice(/批次已核准/);
  assert.equal(field("state"), "exported");
  assert.equal(field("version"), "5");
  check([approvalOnA]);
});

test("CommissionWorkbench unmount on API change isolates both pending operations from the new session", async t => {
  const { session, start, open, commands, check } = mount(t);
  await open();
  act(submit);
  const a = start(A);
  session();
  assert.equal(query().value, "");
  assert.ok(!form() && !notice());
  await start({ ...B, allowed_actions: [] }).finish();
  await a.finish();
  await act(async () => commands[0].gate.resolve(response(approved)));
  assert.deepEqual(screen(), ready(B));
  assert.ok(!form() && !notice() && !button("開始核定"));
  assert.ok(!panel().textContent.includes(A.id));
  check([approvalOnA]);
});

test("same-batch version change revokes the previous form even when both versions allow approval", async t => {
  const { start, open, confirm, check } = mount(t);
  await open("reject");
  const old = button("送出");
  const next = start({ ...A, version: 5 }, "重新查詢批次");
  assert.ok(!form());
  await next.finish();
  act(() => old.click());
  assert.ok(!form());
  check([]);
  confirm("approve", "CHECK_V5");
  act(submit);
  check([{ ...approvalOnA, etag: '"5"', body: { decision: "approve", reason_code: "CHECK_V5" } }]);
});

test("an outstanding lookup cannot hide the creation receipt or treat 202 as approval", async t => {
  const { start, commands, check } = mount(t);
  const late = start(A);
  const create = find('form[aria-label="建立發放批次"]');
  const [runs, period, mapping] = create.querySelectorAll("input");
  enter(runs, B.run_ids[0]);
  enter(period, "2026-11");
  enter(mapping, "synthetic-v1");
  const send = create.querySelector("button");
  act(() => send.click());
  await late.finish();
  assert.equal(screen().id, undefined);
  const locked = query().disabled && button("查詢").disabled && send.disabled;
  if (!query().disabled) enter(query(), uuid(42));
  act(() => button("查詢").click());
  const prepared = { ...B, state: "prepared", allowed_actions: [], version: 1 };
  await act(async () => commands[0].gate.resolve(Response.json(prepared, { status: 202, headers: { ETag: '"1"' } })));
  assert.ok(!query().disabled && !send.disabled);
  assert.equal(screen().id, B.id);
  assert.ok(screen().status?.includes(B.id));
  assert.ok(locked);
  assert.equal(field("state"), "prepared");
  assert.ok(!button("開始核定"));
  check([{ path: "/api/v1/commissions/payout-batches", etag: undefined,
    body: { approved_run_ids: B.run_ids, payout_period: "2026-11", payroll_mapping_version: "synthetic-v1" } }]);
});
