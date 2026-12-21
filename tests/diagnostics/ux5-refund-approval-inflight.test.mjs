// Run explicitly with node --test tests/diagnostics/ux5-refund-approval-inflight.test.mjs
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { after, test } from "node:test";
import { setImmediate as nextTurn } from "node:timers/promises";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const { JSDOM } = require("jsdom");
const { window } = new JSDOM('<div id="root"></div>');
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

// Compile the checked-out TSX in memory, with the renderer's React instance.
const [bundle] = await build({
  root: fileURLToPath(admin), configFile: false, logLevel: "error",
  build: {
    write: false, minify: false,
    lib: { entry: "src/features/finance_control/RefundApproval.tsx", formats: ["es"] },
    rolldownOptions: {
      external: ["react", "react/jsx-runtime"],
      output: { paths: name => pathToFileURL(require.resolve(name)).href },
    },
  },
});
const entry = bundle.output.find(chunk => chunk.isEntry);
const { RefundApproval } = await import("data:text/javascript;base64," +
  Buffer.from(entry.code).toString("base64"));

const uuid = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const money = amount => ({ amount, currency: "TWD" });
const time = "2026-12-01T00:00:00Z";
const [A, B] = [1, 2].map(i => ({
  id: uuid(i), tenant_id: uuid(3), version: 1, created_at: time, updated_at: time,
  customer_id: uuid(10 + i), contract_id: uuid(20 + i), original_payment_id: uuid(30 + i),
  state: "approval_pending", allowed_actions: ["approve_refund"],
  requested_amount: money("100"), approved_amount: null,
  prepared_by: uuid(4), approved_by: null, provider_refund_ref: null, confirmed_at: null,
  allocations: [{
    invoice_line_ref: uuid(40 + i), recognition_id: null, unearned_amount: money("100"),
    earned_reversal_amount: money("0"), tax_adjustment_amount: money("0"),
  }],
}));
const labels = { approve: "核准退款", reject: "拒絕" };
const caseNames = new Map([[A.id, "A"], [B.id, "B"]]);
const approveA = [A.id, "approve", "CHECK_A"];
const approveB = [B.id, "approve", "CHECK_B"];

function mount(t) {
  const root = createRoot(document.getElementById("root"));
  const calls = [];
  const replies = [];
  t.after(async () => {
    await act(async () => {
      for (const reply of replies) reply.resolve();
    });
    act(() => root.unmount());
  });

  function render(state) {
    act(() => root.render(createElement(RefundApproval, {
      state, onReload: assert.fail,
      onDecision(decision, reason) {
        // Bind the case at render time, as RefundScreen.decide closes over the route id.
        calls.push([state.value.id, decision, reason]);
        const reply = Promise.withResolvers();
        replies.push(reply);
        return reply.promise;
      },
    })));
  }
  function fill(reason) {
    const input = document.querySelector("form input");
    assert.ok(input && !input.disabled);
    act(() => {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, reason);
      input.dispatchEvent(new window.Event("input", { bubbles: true }));
    });
    assert.equal(input.value, reason);
  }
  function open(refund) {
    render({ kind: "ready", value: refund });
    assert.ok(document.querySelector("h1").textContent.includes(refund.id));
  }
  function button(action) {
    const target = [...document.querySelectorAll("form button")].find(b => b.textContent === labels[action]);
    assert.ok(target, labels[action]);
    return target;
  }
  function click(...actions) {
    // No await, rerender or Promise settlement between these native clicks.
    act(() => {
      for (const action of actions) button(action).click();
    });
  }
  async function settle(index, outcome) {
    const reply = replies[index];
    assert.ok(reply, `missing callback ${index + 1}`);
    await act(async () => {
      if (outcome === "rejects") {
        // Observe the original Promise even if the void-typed handler ignores it.
        const failure = new Error("synthetic decision failure");
        const observed = assert.rejects(reply.promise, error => error === failure);
        reply.reject(failure);
        await observed;
      } else {
        assert.equal(outcome, "resolves");
        reply.resolve();
      }
    });
  }
  function check(...expected) {
    const trace = calls.map(([id, decision, reason]) => [caseNames.get(id), decision, reason]);
    t.diagnostic(`expected=${expected.length} actual=${calls.length} calls=${JSON.stringify(trace)}`);
    assert.deepEqual(calls, expected);
  }
  open(A);
  fill("  CHECK_A  ");
  return { render, open, fill, button, click, check, settle };
}

for (const first of ["approve", "reject"]) {
  test(`single ${first}`, t => {
    const ui = mount(t);
    ui.click(first);
    ui.check([A.id, first, "CHECK_A"]);
  });

  for (const second of ["approve", "reject"]) {
    test(`same turn ${first} then ${second} invokes only the first decision`, async t => {
      const ui = mount(t);
      assert.equal(ui.button(second).disabled, false);
      ui.click(first, second);
      ui.check([A.id, first, "CHECK_A"]);
      await ui.settle(0, "resolves");
      ui.check([A.id, first, "CHECK_A"]);
    });
  }
}

test("same refund still pending after a turn and a fresh projection", async t => {
  const ui = mount(t);
  ui.click("approve");
  await nextTurn();
  ui.open({ ...A });
  ui.click("reject");
  ui.check(approveA);
});

test("rejected Promise permits one explicit retry on the same pending refund", async t => {
  const ui = mount(t);
  ui.click("approve");
  ui.check(approveA);
  await ui.settle(0, "rejects");
  ui.check(approveA);
  ui.fill("  CHECK_A  ");
  ui.click("approve");
  ui.check(approveA, approveA);
  await ui.settle(1, "resolves");
  ui.check(approveA, approveA);
});

function switchToB(ui) {
  ui.click("approve");
  ui.check(approveA);
  // Keep the instance mounted while simulating useViewState's loading phase.
  ui.render({ kind: "loading" });
  ui.open(B);
}

for (const outcome of ["stays pending", "resolves"]) {
  test(`B cannot submit A's reason when A ${outcome}`, async t => {
    const ui = mount(t);
    switchToB(ui);
    if (outcome === "resolves") await ui.settle(0, outcome);
    ui.click("approve");
    ui.check(approveA);
  });
}

test("late A completion preserves B's draft and permits B's first decision", async t => {
  const ui = mount(t);
  switchToB(ui);
  ui.fill("  CHECK_B  ");
  await ui.settle(0, "resolves");
  ui.check(approveA);
  assert.ok(document.querySelector("h1").textContent.includes(B.id));
  ui.click("approve");
  ui.check(approveA, approveB);
});

for (const outcome of ["stays pending", "resolves", "rejects"]) {
  test(`A ${outcome} while B is pending and B must block a second decision`, async t => {
    const ui = mount(t);
    switchToB(ui);
    ui.fill("  CHECK_B  ");
    ui.click("approve");
    ui.check(approveA, approveB);
    if (outcome === "stays pending") await nextTurn();
    else await ui.settle(0, outcome);
    assert.ok(document.querySelector("h1").textContent.includes(B.id));
    ui.click("reject");
    ui.check(approveA, approveB);
  });
}

test("permission withdrawn with a populated reason blocks both decisions", t => {
  const ui = mount(t);
  ui.open({ ...A, allowed_actions: [] });
  ui.click("approve", "reject");
  ui.check();
  assert.ok(ui.button("approve").disabled && ui.button("reject").disabled);
});

test("denied removes decision controls", t => {
  const ui = mount(t);
  ui.render({ kind: "denied" });
  assert.match(document.querySelector('[role="alert"]').textContent, /無權限/);
  assert.equal(document.querySelector("input, button"), null);
  ui.check();
});

test("blank reason blocks both decisions", t => {
  const ui = mount(t);
  ui.fill("   ");
  ui.click("approve", "reject");
  ui.check();
});
