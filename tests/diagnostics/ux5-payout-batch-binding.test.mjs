// node --test tests/diagnostics/ux5-payout-batch-binding.test.mjs
import assert from "node:assert/strict";
import { createRequire } from "node:module";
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

// Share React with the renderer and evaluate only the local in-memory Vite output.
const [bundle] = await build({
  root: fileURLToPath(admin), configFile: false, logLevel: "error",
  build: {
    write: false,
    lib: { entry: "src/features/commissions/PayoutPanel.tsx", formats: ["cjs"] },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const panel = { exports: {} };
new Function("module", "exports", "require", bundle.output.find(c => c.isEntry).code)(
  panel, panel.exports, require,
);
const { PayoutPanel } = panel.exports;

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

function mount(t) {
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
  act(() => root.render(createElement(PayoutPanel, { api })));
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

test("B finishes first, late A must not replace B", async t => {
  const { start } = mount(t);
  const a = start(A), b = start(B);
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  await a.finish();
  assert.deepEqual(screen(), ready(B));
});

test("A finishes first, B must stay pending until B completes", async t => {
  const { start } = mount(t);
  const a = start(A), b = start(B);
  await a.finish();
  const intermediate = screen();
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  assert.deepEqual(intermediate, { ...ready(B), id: undefined, status: "載入中…" });
});

test("late A failure must not hide B", async t => {
  const { start } = mount(t);
  const a = start(A), b = start(B);
  await b.finish();
  assert.deepEqual(screen(), ready(B));
  await a.fail();
  assert.deepEqual(screen(), ready(B));
});

const approval = { id: A.id, etag: '"3"', body: { decision: "approve", reason_code: "CHECK_A" } };
const submit = () => button("送出").click();

test("control: no approval action on initial read", async t => {
  const { start, check } = mount(t);
  await start({ ...A, allowed_actions: [] }).finish();
  assert.deepEqual(screen(), ready(A));
  assert.equal(button("開始核定"), undefined);
  assert.equal(form(), null);
  check([]);
});

test("control: cancel sends nothing", async t => {
  const { open, check } = mount(t);
  await open();
  act(() => button("取消").click());
  assert.equal(form(), null);
  assert.deepEqual(screen(), ready(A));
  check([]);
});

test("control: single approval of A", async t => {
  const { open, check, commands } = mount(t);
  await open();
  act(submit);
  check([approval]);
  await act(async () => {
    commands[0].gate.resolve(response({ ...A, state: "approved", version: 4, allowed_actions: [] }));
  });
  assert.equal(form(), null);
  assert.deepEqual(screen(), ready(A));
  assert.match(document.body.textContent, /批次已核准/);
  check([approval]);
});

test("A rejection must not transfer to B", async t => {
  const { start, open, check } = mount(t);
  await open("reject");
  await start(B).finish();
  assert.deepEqual(screen(), ready(B));
  assert.equal(form().querySelector("select").value, "reject");
  assert.equal(form().querySelector("input").value, "CHECK_A");
  act(submit);
  check([{ id: A.id, etag: '"3"', body: { decision: "reject", reason_code: "CHECK_A" } }]);
});

test("A form must not authorize B without allowed_actions", async t => {
  const { start, open, check } = mount(t);
  await open();
  await start({ ...B, allowed_actions: [] }).finish();
  assert.deepEqual(screen(), ready(B));
  assert.equal(button("開始核定"), undefined);
  if (form()) act(submit);
  check([]);
});

test("synchronous double submit before React commits", async t => {
  const { open, check } = mount(t);
  await open();
  const send = button("送出");
  // One synchronous turn. No await, user-event queue or act boundary between clicks.
  act(() => {
    send.click();
    send.click();
  });
  check([approval]);
});

test("processing blocks re-entry while the first command is unresolved", async t => {
  const { open, check } = mount(t);
  await open();
  act(submit);
  assert.match(screen().status, /處理中/);
  check([approval]);
  if (form()) act(submit);
  check([approval]);
});
