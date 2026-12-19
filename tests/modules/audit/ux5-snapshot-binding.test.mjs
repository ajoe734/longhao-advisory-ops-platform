import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.audit-binding-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { plan: "src/features/audit/Plan.tsx", api: "src/features/audit/api.ts" },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { PlanDetail } = require(join(outDir, "plan.cjs"));
const { AuditApi } = require(join(outDir, "api.cjs"));

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const sample = n => ({
  id: id(n), source: {
    id: id(10 + n), aggregate_type: "invoice", aggregate_id: id(20 + n),
    occurred_at: "2026-11-01T00:00:00Z", action: "合成事件 " + n, outcome: "success", classification: "internal",
  },
  source_sha256: String(n).repeat(64), captured_at: `2026-11-04T10:0${n}:00Z`,
  captured_by: id(5), selection_reason: "合成選樣 " + n, collection_minutes: 5,
});
const a = sample(1);
const b = sample(2);
const snapshot = (row, n) => ({
  ...row.source, source_sha256: row.source_sha256, captured_at: row.captured_at,
  actor_id: id(7), correlation_id: id(30 + n), evidence_asset_ids: [id(40 + n)],
  before_sha256: String(50 + n).repeat(32), after_sha256: String(60 + n).repeat(32),
});
const original = snapshot(a, 1);
const other = snapshot(b, 2);
const plan = {
  id: id(3), tenant_id: id(4), lead_id: id(5), reviewer_id: id(6), kind: "annual", version: 5,
  state: "evidence_ready", title: "合成計畫", objective: "核對原件", policy_status: "TBD",
  period_start: "2026-11-01", period_end: "2026-11-02", created_at: "2026-11-03T10:00:00Z",
  updated_at: "2026-11-04T10:10:00Z", scope_sha256: "c".repeat(64),
  scopes: [a, b].map(({ source }) => ({ aggregate_type: source.aggregate_type, aggregate_id: source.aggregate_id })),
  approval: { actor_id: id(6), at: "2026-11-04T09:00:00Z", scope_sha256: "c".repeat(64), note: "核定" },
  allowed_actions: [], samples: [a, b], workpapers: [], findings: [], report: null,
  evidence_pack: {
    sha256: "d".repeat(64), scope_sha256: "c".repeat(64), sample_ids: [a.id, b.id], prepared_by: id(5),
    ready_at: "2026-11-04T10:10:00Z", collection_minutes: 10, elapsed_seconds: 87000, note: "封存",
  },
};

const panel = row => document.getElementById("audit-sample-" + row.id);
const alert = row => panel(row).querySelector('[role="alert"]');
const privateFields = data => [data.correlation_id, ...data.evidence_asset_ids, data.before_sha256, data.after_sha256];
function displayed(row, data) {
  const detail = panel(row).querySelector("dl");
  assert.ok(detail && !alert(row));
  for (const value of privateFields(data)) assert.ok(detail.textContent.includes(value), value);
}

async function mount(t) {
  const pending = [];
  const api = new AuditApi((url, { method = "GET", signal }) => {
    const { promise, resolve } = Promise.withResolvers();
    pending.push({ url, method, signal, reply: (body, status = 200) =>
      act(async () => resolve(Response.json(body, { status }))) });
    return promise;
  });
  const app = createRoot(document.querySelector("main"));
  t.after(async () => {
    await act(async () => app.unmount());
    assert.deepEqual(pending, [], "unexpected request");
  });
  const render = first => act(async () => app.render(createElement(PlanDetail, {
    api, plan: { ...plan, samples: [first, b] }, owners: [], onSave: () => assert.fail("unexpected save"),
  })));
  await render(a);
  async function read(row) {
    panel(row).open = true;
    const button = panel(row).querySelector("button");
    assert.equal(button.textContent, "唯讀查看原始證據");
    assert.equal(button.disabled, false);
    await act(async () => button.click());
    assert.deepEqual(pending.map(r => [r.method, r.url]), [
      ["GET", `/api/v1/audit/plans/${plan.id}/samples/${row.id}/evidence`],
    ]);
    assert.ok(button.disabled && !alert(row) && !panel(row).querySelector("dl"));
    return pending.shift();
  }
  return { read, render };
}

for (const [field, response] of Object.entries({
  "sample B": other,
  id: { ...original, id: other.id },
  aggregate_type: { ...original, aggregate_type: "refund" },
  aggregate_id: { ...original, aggregate_id: other.aggregate_id },
  source_sha256: { ...original, source_sha256: other.source_sha256 },
  captured_at: { ...original, captured_at: other.captured_at },
})) {
  test(`sample A rejects a 200 for mismatched ${field} before display and retries only A`, async t => {
    const { read } = await mount(t);
    const request = await read(a);
    // Observe insertions too, so rendering a wrong snapshot and then clearing it fails.
    const inserted = [];
    const observer = new window.MutationObserver(records => {
      for (const record of records) for (const node of record.addedNodes) inserted.push(node.textContent);
    });
    observer.observe(document.body, { subtree: true, childList: true });
    await request.reply(response);
    observer.disconnect();
    for (const value of privateFields(response)) {
      assert.ok(!document.body.textContent.includes(value), `unexpected ${value} in ${panel(a).textContent}`);
      assert.ok(!inserted.some(text => text.includes(value)), value);
    }
    assert.ok(!panel(a).querySelector("dl"), "stale snapshot in sample A");
    assert.match(alert(a).textContent, /原始證據.*樣本.*不符.*重新/);
    for (const row of [a, b]) {
      for (const value of [row.source.id, row.source_sha256, row.captured_at, row.selection_reason]) {
        assert.ok(panel(row).textContent.includes(value), value);
      }
    }
    for (const fact of ["證據已封存", plan.evidence_pack.ready_at, plan.evidence_pack.sha256]) {
      assert.ok(document.body.textContent.includes(fact), fact);
    }
    await (await read(a)).reply(original);
    displayed(a, original);
  });
}

test("a mismatch and a revoked read clear only A while B stays readable", async t => {
  const { read } = await mount(t);
  await (await read(b)).reply(other);
  await (await read(a)).reply(original);
  displayed(a, original);
  await (await read(a)).reply(other);
  assert.ok(!panel(a).querySelector("dl"), "stale snapshot in sample A");
  assert.match(alert(a).textContent, /不符/);
  displayed(b, other);
  await (await read(a)).reply(original);
  displayed(a, original);
  await (await read(a)).reply({ code: "AUDIT_EVIDENCE_UNAVAILABLE" }, 403);
  assert.match(alert(a).textContent, /權限/);
  assert.ok(!panel(a).querySelector("dl"), "stale snapshot in sample A");
  displayed(b, other);
});

for (const [field, replacement] of Object.entries({
  aggregate_type: { ...a, source: { ...a.source, aggregate_type: "refund" } },
  aggregate_id: { ...a, source: { ...a.source, aggregate_id: id(23) } },
  captured_at: { ...a, captured_at: other.captured_at },
})) {
  test(`changing only ${field} discards loaded evidence and cancels the previous read`, async t => {
    const { read, render } = await mount(t);
    await (await read(a)).reply(original);
    displayed(a, original);
    await render(replacement);
    assert.ok(!panel(a).querySelector("dl"), "stale snapshot in sample A");
    const pending = await read(replacement);
    await render(a);
    assert.ok(pending.signal.aborted);
    const current = await read(a);
    await pending.reply(snapshot(replacement, 3));
    assert.ok(panel(a).querySelector("button").disabled && !alert(a) && !panel(a).querySelector("dl"));
    await current.reply(original);
    displayed(a, original);
  });
}
