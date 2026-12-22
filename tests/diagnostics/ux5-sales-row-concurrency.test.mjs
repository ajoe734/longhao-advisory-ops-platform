// node --test tests/diagnostics/ux5-sales-row-concurrency.test.mjs
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<div id='app'></div>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

// Compile the checked-out component in memory, sharing React with the renderer.
const [bundle] = await build({
  root: fileURLToPath(admin), configFile: false, logLevel: "error",
  build: {
    write: false, minify: false,
    lib: { entry: "src/features/crm/SalesWorkbench.tsx", formats: ["es"] },
    rolldownOptions: {
      external: ["react", "react/jsx-runtime"],
      output: { paths: name => pathToFileURL(require.resolve(name)).href },
    },
  },
});
const { SalesWorkbench } = await import("data:text/javascript;base64," +
  Buffer.from(bundle.output[0].code).toString("base64"));

const uuid = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const actor = uuid(1);
const now = "2026-12-01T00:00:00Z";
const items = [0, 1].map(i => ({
  id: uuid(10 + i), tenant_id: uuid(2), version: 1, created_at: now, updated_at: now,
  allowed_actions: ["set_next_action"], customer_id: uuid(20 + i), opportunity_id: uuid(30 + i),
  worklist: "renewal", owner_id: i ? uuid(3) : null, action_type: i ? "meeting" : "call",
  due_at: i ? "2026-12-03T00:00:00Z" : "2026-12-02T00:00:00Z",
  state: "open", reason_codes: ["renewal"], evidence_refs: [], suggestion_origin: "rule",
  suppression_applied: false,
}));
const labels = ["認領", "更新下一步"];

async function mount(t, rows = items) {
  const container = document.getElementById("app");
  const root = createRoot(container);
  const requests = [[], []];
  const trace = [];
  function onAssign(item, body) {
    const row = rows.findIndex(r => r.id === item.id);
    const gate = Promise.withResolvers();
    requests[row].push({ item, body, ...gate });
    return gate.promise;
  }
  async function drain() {
    await act(async () => {
      for (const request of requests.flat()) request.resolve();
    });
  }
  t.after(async () => {
    await drain();
    await act(async () => root.unmount());
    t.diagnostic(JSON.stringify(trace));
  });
  await act(async () => root.render(createElement(SalesWorkbench, {
    state: { kind: "ready", value: { items: rows, as_of: now, next_cursor: null } },
    currentActorId: actor, onAssign, onReload: assert.fail,
  })));
  const buttons = () => [...container.querySelectorAll("tbody tr button")];
  const button = i => buttons()[i];
  assert.deepEqual(buttons().map(b => b.textContent), labels);
  function snapshot(stage) {
    const state = {
      stage, disabled: buttons().map(b => b.disabled), counts: requests.map(q => q.length),
    };
    trace.push(state);
    return state;
  }
  async function click(i) {
    await act(async () => button(i).click());
  }
  function checkBodies() {
    requests.forEach((queue, i) => {
      for (const { item, body } of queue) {
        assert.deepEqual(item, rows[i]);
        assert.deepEqual(body, {
          owner_id: i ? uuid(3) : actor, action_type: rows[i].action_type,
          due_at: rows[i].due_at, reason_code: "claimed_from_workbench",
        });
      }
    });
  }
  return { requests, trace, snapshot, button, click, drain, checkBodies };
}

for (const first of [0, 1]) {
  test(`${"AB"[first]} completes first, the other row stays locked`, async t => {
    const { requests, trace, snapshot, click, drain, checkBodies } = await mount(t);
    snapshot("ready");
    await click(0);
    snapshot("A");
    await click(1);
    snapshot("A+B");
    await act(async () => requests[first][0].resolve());
    snapshot("one finished");
    await click(1 - first);
    snapshot("retry pending row");
    await drain();
    snapshot("finished");
    checkBodies();
    const remaining = [first !== 0, first !== 1];
    // Compare the entire timeline only after exercising the duplicate click.
    assert.deepEqual(trace, [
      { stage: "ready", disabled: [false, false], counts: [0, 0] },
      { stage: "A", disabled: [true, false], counts: [1, 0] },
      { stage: "A+B", disabled: [true, true], counts: [1, 1] },
      { stage: "one finished", disabled: remaining, counts: [1, 1] },
      { stage: "retry pending row", disabled: remaining, counts: [1, 1] },
      { stage: "finished", disabled: [false, false], counts: [1, 1] },
    ]);
  });
}

for (const i of [0, 1]) {
  test(`${labels[i]} suppresses synchronous re-entry`, async t => {
    const { button, snapshot, drain, checkBodies } = await mount(t);
    let delivered = 0;
    await act(async () => {
      const target = button(i);
      target.addEventListener("click", () => delivered++);
      target.click();
      target.click();
    });
    const pending = snapshot("two synchronous clicks");
    await drain();
    const done = snapshot("finished");
    checkBodies();
    assert.equal(delivered, 2, "both click events must reach the button before React commits");
    const counts = i ? [0, 1] : [1, 0];
    assert.deepEqual([pending, done], [
      { stage: pending.stage, disabled: [i === 0, i === 1], counts },
      { stage: done.stage, disabled: [false, false], counts },
    ]);
  });

  test(`${labels[i]} releases after rejection and permits a successful retry`, async t => {
    const { requests, button, click, snapshot, drain, checkBodies } = await mount(t);
    // DOM dispatch discards the return value. Observe the mounted handler's
    // rejected promise directly so an unhandled rejection cannot escape the test.
    const target = button(i);
    const key = Object.keys(target).find(k => k.startsWith("__reactProps$"));
    assert.ok(key, "React DOM button props unavailable");
    assert.equal(target.disabled, false);
    const failure = new Error("synthetic assignment failure");
    let rejected;
    await act(async () => {
      rejected = assert.rejects(target[key].onClick(), e => e === failure);
    });
    const locked = [i === 0, i === 1];
    const once = i ? [0, 1] : [1, 0];
    const twice = i ? [0, 2] : [2, 0];
    assert.deepEqual(snapshot("sent"), { stage: "sent", disabled: locked, counts: once });
    await act(async () => {
      requests[i][0].reject(failure);
      await rejected;
    });
    assert.deepEqual(snapshot("failed"), { stage: "failed", disabled: [false, false], counts: once });
    assert.equal(button(i).textContent, labels[i]);
    await click(i);
    assert.deepEqual(snapshot("retry"), { stage: "retry", disabled: locked, counts: twice });
    await drain();
    assert.deepEqual(snapshot("success"), { stage: "success", disabled: [false, false], counts: twice });
    checkBodies();
  });
}

test("missing permission or opportunity prevents assignment", async t => {
  const { button, click, snapshot } = await mount(t, [
    { ...items[0], allowed_actions: [] }, { ...items[1], opportunity_id: null },
  ]);
  assert.match(button(0).title, /不允許/);
  assert.match(button(1).title, /未關聯/);
  await click(0);
  await click(1);
  assert.deepEqual(snapshot("blocked"), { stage: "blocked", disabled: [true, true], counts: [0, 0] });
});
