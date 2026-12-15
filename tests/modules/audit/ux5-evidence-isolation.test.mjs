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
const outDir = await mkdtemp(join(root, "node_modules/.audit-detail-"));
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
const time = "2026-11-03T00:00:00Z";
const source = n => ({
  id: id(n), aggregate_type: "control_exception", aggregate_id: id(90), occurred_at: time,
  action: "合成來源 " + n, outcome: "success", classification: "internal",
});
const page = (items, next_cursor = null) => ({ items: items.map(source), next_cursor });
const sample = n => ({
  id: id(n), source: source(n + 10), source_sha256: String(n).repeat(64),
  captured_by: id(4), captured_at: time, selection_reason: "合成抽查", collection_minutes: 8,
});
const first = sample(1);
const second = sample(2);
const snapshot = row => ({
  ...row.source, captured_at: row.captured_at, source_sha256: row.source_sha256,
  actor_id: id(6), correlation_id: id("1" + row.source.id.slice(-2)),
  evidence_asset_ids: [id("2" + row.source.id.slice(-2))],
  before_sha256: "a".repeat(64), after_sha256: "b".repeat(64),
});
const plan = {
  id: id(7), title: "甲計畫", kind: "annual", state: "fieldwork", version: 4,
  lead_id: id(4), reviewer_id: id(5), objective: "合成控制查核", policy_status: "TBD",
  allowed_actions: ["sample_audit_evidence", "seal_audit_evidence_pack", "create_audit_workpaper"],
  created_at: time, period_start: "2026-11-01", period_end: "2026-12-01", scope_sha256: "c".repeat(64),
  scopes: [{ aggregate_type: "control_exception", aggregate_id: id(90) }],
  approval: { actor_id: id(5), at: time, scope_sha256: "c".repeat(64), note: "核定" },
  samples: [first, second], workpapers: [], findings: [], evidence_pack: null, report: null,
};
const other = { ...plan, id: id(8), title: "乙計畫" };
const sources = (target = plan, cursor = "") => `/plans/${target.id}/source-events` + (cursor ? "?cursor=" + cursor : "");
const evidence = (row = first, target = plan) => `/plans/${target.id}/samples/${row.id}/evidence`;

// Only replace fetch. Even aborted requests may still deliver a buffered response.
function transport(t) {
  const reads = [];
  const api = new AuditApi((url, { method = "GET", signal }) => {
    const { promise, resolve, reject } = Promise.withResolvers();
    reads.push({
      url, method, signal,
      reply: (body, status = 200) => act(async () => resolve(Response.json(body, { status }))),
      fail: message => act(async () => reject(new Error(message))),
    });
    return promise;
  });
  t.after(() => assert.deepEqual(reads.map(read => [read.method, read.url]), []));
  function take(path) {
    assert.deepEqual(reads.map(read => [read.method, read.url]), [["GET", "/api/v1/audit" + path]]);
    return reads.shift();
  }
  return { api, take };
}

async function mount(t, initial = plan) {
  const app = createRoot(document.querySelector("main"));
  t.after(async () => { await act(async () => app.unmount()); });
  const current = transport(t);
  // Reuse the mounted detail, without relying on Workbench's own session/plan keys.
  const render = (target, client = current) => act(async () => app.render(createElement(PlanDetail, {
    api: client.api, plan: target, owners: [], onSave: () => assert.fail("unexpected command"),
  })));
  await render(initial);
  return { render, take: current.take, remove: () => act(async () => app.render(null)) };
}

async function click(label, within = document) {
  const button = [...within.querySelectorAll("button")].find(item => item.textContent === label);
  assert.ok(button && !button.disabled, label);
  await act(async () => button.click());
}
const selector = () => document.querySelector('select[name="source"]');
const alert = () => document.querySelector('[role="alert"]');
const panel = (row = first) => document.getElementById("audit-sample-" + row.id);
async function read(row = first) {
  panel(row).open = true;
  await click("唯讀查看原始證據", panel(row));
}
function checkSelection(ids, selected) {
  const select = selector();
  assert.deepEqual([...select.options].map(option => option.value), ids.map(id));
  assert.equal(new window.FormData(select.form).get("source"), id(selected));
  assert.ok(select.selectedOptions[0].textContent.includes(source(selected).action));
}
function checkSnapshot(row) {
  const data = snapshot(row);
  const detail = panel(row).querySelector("dl");
  assert.ok(panel(row).open && detail);
  for (const value of [data.correlation_id, ...data.evidence_asset_ids, data.before_sha256, data.after_sha256]) {
    assert.ok(detail.textContent.includes(value), value);
  }
}
function noSnapshot(row = first) {
  assert.ok(!panel(row).querySelector("dl"), "stale snapshot in " + row.id);
  const data = snapshot(row);
  for (const value of [data.correlation_id, ...data.evidence_asset_ids, data.before_sha256, data.after_sha256]) {
    assert.ok(!panel(row).textContent.includes(value), value);
  }
}

for (const outcome of ["success", "failure"]) {
  const settle = (request, data) => outcome === "success" ? request.reply(data) : request.fail("已失效的讀取");

  for (const change of ["plan", "identity", "page"]) {
    test(`source ${change} change preserves the current choice after late ${outcome}`, async t => {
      const { render, take } = await mount(t);
      let old = take(sources());
      let current;
      if (change === "page") {
        await old.reply(page([20], id(20)));
        await click("下一頁來源");
        old = take(sources(plan, id(20)));
        await click("回第一頁來源");
        current = take(sources());
      } else if (change === "plan") {
        await render(other);
        current = take(sources(other));
      } else {
        const next = transport(t);
        await render(plan, next);
        current = next.take(sources());
      }
      await current.reply(page([11, 20, 21]));
      selector().value = id(21);
      checkSelection([20, 21], 21);
      await settle(old, page([32]));
      checkSelection([20, 21], 21);
      assert.ok(!alert());
      assert.ok(old.signal.aborted);
    });
  }

  test(`evidence never appears unrequested after identity change and late ${outcome}`, async t => {
    const { render, take } = await mount(t);
    const list = take(sources());
    await read();
    const old = take(evidence());
    const next = transport(t);
    await render({ ...plan, allowed_actions: [] }, next);
    await settle(list, page([20]));
    await settle(old, snapshot(first));
    assert.ok(!selector());
    noSnapshot();
    assert.ok(!alert());
    await read();
    await next.take(evidence()).reply(snapshot(first));
    checkSnapshot(first);
    assert.ok(list.signal.aborted && old.signal.aborted);
  });

  test(`evidence from the former plan cannot replace a denial on the new plan after late ${outcome}`, async t => {
    const { render, take } = await mount(t, { ...plan, allowed_actions: [] });
    await read();
    const old = take(evidence());
    await render({ ...other, allowed_actions: [] });
    await read();
    await take(evidence(first, other)).reply({ code: "AUTHORIZATION_DENIED" }, 403);
    await settle(old, snapshot(first));
    noSnapshot();
    assert.match(alert().textContent, /權限/);
    assert.ok(old.signal.aborted);
  });
}

test("a replacement sample snapshot invalidates a pending read without ending the new read", async t => {
  const readonly = { ...plan, allowed_actions: [] };
  const { render, take } = await mount(t, readonly);
  await read();
  const old = take(evidence());
  const replacement = { ...sample(3), id: first.id };
  await render({ ...readonly, samples: [replacement, second] });
  await read();
  const current = take(evidence());
  await old.reply(snapshot(first));
  noSnapshot();
  assert.ok(panel().querySelector("button").disabled);
  await current.reply(snapshot(replacement));
  checkSnapshot(replacement);
  assert.ok(old.signal.aborted);
});

for (const status of [403, 404]) {
  test(`evidence reread ${status} removes the snapshot and permits only a local retry`, async t => {
    const { take } = await mount(t);
    await take(sources()).reply(page([20, 21]));
    selector().value = id(21);
    for (const row of plan.samples) {
      await read(row);
      await take(evidence(row)).reply(snapshot(row));
      checkSnapshot(row);
    }
    await read();
    const retry = take(evidence());
    const code = status === 403 ? "AUTHORIZATION_DENIED" : "AUDIT_SAMPLE_NOT_FOUND";
    await retry.reply({ code, correlation_id: id(99) }, status);
    assert.ok(panel().querySelector('[role="alert"]').textContent.includes(id(99)));
    noSnapshot();
    checkSnapshot(second);
    checkSelection([20, 21], 21);
    await read();
    const recovered = take(evidence());
    assert.ok(!alert());
    noSnapshot();
    await recovered.reply(snapshot(first));
    checkSnapshot(first);
    checkSnapshot(second);
    checkSelection([20, 21], 21);
  });
}

test("evidence is removed while rereading and on a transport failure", async t => {
  const { take } = await mount(t, { ...plan, allowed_actions: [] });
  await read();
  await take(evidence()).reply(snapshot(first));
  checkSnapshot(first);
  await read();
  const pending = take(evidence());
  const retained = !!panel().querySelector("dl");
  await pending.fail("原件暫時無法載入");
  assert.equal(retained, false);
  assert.match(alert().textContent, /原件暫時無法載入/);
  noSnapshot();
});

for (const change of ["identity", "plan"]) {
  test(`loaded evidence, old cursor and form are cleared on ${change} change`, async t => {
    const { take, render } = await mount(t);
    await take(sources()).reply(page([20], id(20)));
    await click("下一頁來源");
    await take(sources(plan, id(20))).reply(page([21]));
    document.querySelector('[name="reason"]').value = "舊選樣理由";
    await read();
    await take(evidence()).reply(snapshot(first));
    checkSnapshot(first);
    const target = change === "identity" ? plan : other;
    const next = change === "identity" ? transport(t) : undefined;
    await render(target, next);
    noSnapshot();
    assert.ok(!selector());
    assert.doesNotMatch(document.body.textContent, /回第一頁來源/);
    await (next?.take ?? take)(sources(target)).reply(page([31]));
    checkSelection([31], 31);
    assert.equal(document.querySelector('[name="reason"]').value, "");
  });
}

test("source retry uses only the failed cursor and preserves another panel's evidence", async t => {
  const { take } = await mount(t);
  await take(sources()).reply(page([20], id(20)));
  await read();
  await take(evidence()).reply(snapshot(first));
  await click("下一頁來源");
  await take(sources(plan, id(20))).fail("無法取得本頁");
  assert.match(alert().textContent, /無法取得本頁/);
  assert.ok(!selector());
  assert.doesNotMatch(document.body.textContent, /此頁沒有/);
  await click("重新載入來源");
  const retry = take(sources(plan, id(20)));
  assert.ok(!alert());
  assert.match(document.body.textContent, /載入來源中/);
  checkSnapshot(first);
  await retry.reply(page([11, 12]));
  assert.match(document.body.textContent, /此頁沒有尚未選取的事件/);
  assert.ok(!selector());
  checkSnapshot(first);
});

test("unmount cancels the pending source and evidence reads", async t => {
  const { take, remove } = await mount(t);
  const list = take(sources());
  await read();
  const original = take(evidence());
  await remove();
  await list.reply(page([20]));
  await original.reply(snapshot(first));
  assert.equal(document.body.textContent, "");
  assert.ok(list.signal.aborted && original.signal?.aborted);
});
