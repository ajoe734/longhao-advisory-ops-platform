// Run explicitly with node --test tests/diagnostics/ux5-refund-approval-inflight.test.mjs
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { after, test } from "node:test";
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
  function ready(refund, reason) {
    render({ kind: "ready", value: refund });
    assert.ok(document.querySelector("h1").textContent.includes(refund.id));
    const input = document.querySelector("form input");
    act(() => {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, reason);
      input.dispatchEvent(new window.Event("input", { bubbles: true }));
    });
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
  function check(...expected) {
    const trace = calls.map(([id, decision, reason]) => [id === A.id ? "A" : "B", decision, reason]);
    t.diagnostic(`expected=${expected.length} actual=${calls.length} calls=${JSON.stringify(trace)}`);
    assert.deepEqual(calls, expected);
  }
  ready(A, "  CHECK_A  ");
  return { render, ready, button, click, check, replies };
}

for (const action of ["approve", "reject"]) {
  test(`single ${action}`, t => {
    const ui = mount(t);
    ui.click(action);
    ui.check([A.id, action, "CHECK_A"]);
  });

  test(`same turn approve then ${action} invokes only the first decision`, t => {
    const ui = mount(t);
    assert.equal(ui.button(action).disabled, false);
    ui.click("approve", action);
    ui.check([A.id, "approve", "CHECK_A"]);
  });
}
