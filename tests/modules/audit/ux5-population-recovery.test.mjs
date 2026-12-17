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
Object.assign(globalThis, { window, document, FormData: window.FormData, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.audit-population-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: {
        workbench: "src/features/audit/Workbench.tsx",
        detail: "src/features/audit/Plan.tsx",
        api: "src/features/audit/api.ts",
      },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { AuditWorkbench } = require(join(outDir, "workbench.cjs"));
const { PlanDetail } = require(join(outDir, "detail.cjs"));
const { AuditApi } = require(join(outDir, "api.cjs"));

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const scope = { aggregate_type: "control_exception", aggregate_id: id(5) };
const time = "2026-11-03T00:00:00Z";
const hash = "c".repeat(64);
const plan = {
  id: id(1), title: "合成專案", kind: "project", state: "fieldwork", version: 2,
  lead_id: id(2), reviewer_id: id(3), tenant_id: id(4), objective: "核對內控例外", policy_status: "TBD",
  created_at: time, updated_at: time, period_start: "2026-11-01", period_end: "2026-12-01",
  scopes: [scope], scope_sha256: hash, approval: { actor_id: id(3), at: time, scope_sha256: hash, note: "核定" },
  allowed_actions: ["sample_audit_evidence"], samples: [], workpapers: [], findings: [], evidence_pack: null, report: null,
};
const workspace = ({ id, title, kind, state, version, lead_id, reviewer_id }) => ({
  plans: [{ id, title, kind, state, version, lead_id, reviewer_id }],
  reviewers: [], owners: [], assignments: [], next_cursor: null,
});
const row = (n, outcome = "success") => ({
  ...scope, id: id(n), action: "合成事件 " + n, classification: "internal", outcome, occurred_at: time,
});
const page = (items, next_cursor = null) => ({ items, next_cursor });
const sample = {
  id: id(20), source: row(11, "failed"), source_sha256: "a".repeat(64), captured_by: plan.lead_id,
  captured_at: time, selection_reason: "查核異常", collection_minutes: 12,
};
const updated = {
  ...plan, version: 3, samples: [sample], allowed_actions: ["sample_audit_evidence", "create_audit_workpaper"],
};
const base = "/plans/" + plan.id;
const sources = base + "/source-events";
const second = sources + "?cursor=" + id(10);
const selectLabel = "選樣並保存取證工時";
const input = name => document.querySelector(`[name="${name}"]`);
const alert = () => document.querySelector('[role="alert"]')?.textContent ?? "";
const text = () => document.body.textContent;
async function click(label) {
  const target = [...document.querySelectorAll("button")].find(button => button.textContent === label);
  assert.ok(target && !target.matches(":disabled"), label);
  await act(async () => target.click());
}

// Control only HTTP delivery, including a response buffered before cancellation.
function mount(t) {
  const app = createRoot(document.querySelector("main"));
  const calls = [];
  const commands = [];
  const api = new AuditApi((url, init) => {
    if (init.method === "POST") commands.push([url, init.headers["If-Match"], JSON.parse(init.body)]);
    const { promise, resolve, reject } = Promise.withResolvers();
    calls.push({
      url, init,
      reply: (body, status = 200) => act(async () => resolve(Response.json(body, { status }))),
      fail: () => act(async () => reject(new Error("回應遺失"))),
    });
    return promise;
  });
  const take = (method, ...paths) => {
    assert.deepEqual(calls.map(({ url, init }) => [init.method ?? "GET", url]),
      paths.map(path => [method, "/api/v1/audit" + path]));
    return calls.splice(0);
  };
  const get = path => take("GET", path)[0];
  const post = (path, version, body) => {
    const [call] = take("POST", path);
    const headers = new Headers(call.init.headers);
    assert.equal(headers.get("If-Match"), '"' + version + '"');
    assert.match(headers.get("Idempotency-Key"), /^uc20:[\da-f-]{36}$/);
    assert.deepEqual(JSON.parse(call.init.body), body);
    return call;
  };
  t.after(async () => {
    await act(async () => app.unmount());
    take("GET");
  });
  const detail = current => act(async () => app.render(createElement(PlanDetail, {
    api, plan: current, owners: [], onSave: () => assert.fail("unexpected save"),
  })));
  const open = async (current = plan) => {
    await act(async () => app.render(createElement(AuditWorkbench, { api })));
    await get("/workspace").reply(workspace(current));
    await click(current.title + " · 專案 · 取證中");
    await get(base).reply(current);
  };
  return { get, post, detail, open, commands, reads: (...paths) => take("GET", ...paths) };
}

async function choose(client) {
  input("source").value = sample.source.id;
  input("reason").value = sample.selection_reason;
  input("minutes").value = String(sample.collection_minutes);
  await click(selectLabel);
  return client.post(base + "/samples", plan.version, {
    source_event_id: sample.source.id, selection_reason: sample.selection_reason, collection_minutes: sample.collection_minutes,
  });
}

test("409 unverified population explains the block and retains the correlation ID", async t => {
  const client = mount(t);
  await client.open();
  await client.get(sources).reply(page([sample.source]));
  const command = await choose(client);
  await command.reply({ code: "AUDIT_POPULATION_UNVERIFIED", correlation_id: id(99) }, 409);
  assert.match(alert(), /母體/);
  assert.doesNotMatch(alert(), /AUDIT_/);
  assert.ok(alert().includes(id(99)));
  assert.doesNotMatch(text(), /已保存|已封存/);
});

test("a saved sample advances the version without carrying a second-page choice into the new command", async t => {
  const client = mount(t);
  await client.open();
  await client.get(sources).reply(page([row(10)], id(10)));
  await click("下一頁來源");
  await client.get(second).reply(page([sample.source, row(12, "denied")]));
  await (await choose(client)).reply(updated, 201);
  if (input("source")) {
    input("reason").value = "舊頁殘留";
    input("minutes").value = "15";
    await click(selectLabel);
  }
  assert.deepEqual(client.commands.slice(1), [], "no submission from the old page");
  assert.equal(input("source")?.value, undefined, "stale option after successful POST");
  assert.doesNotMatch(text(), /回第一頁來源|合成事件 12/);
  const [first, list, current] = client.reads(sources, "/workspace", base);
  await list.reply(workspace(updated));
  await current.reply(updated);
  await first.reply(page([sample.source, row(13)]));
  assert.equal(input("source").value, id(13));
  assert.equal(input("reason").value, "");
});

test("same plan and scope, newer version aborts a pending cursor and ignores late results", async t => {
  const client = mount(t);
  await client.detail(plan);
  await client.get(sources).reply(page([row(10)], id(10)));
  await click("下一頁來源");
  const old = client.get(second);
  await client.detail(updated);
  assert.equal(old.init.signal.aborted, true);
  assert.doesNotMatch(text(), /回第一頁來源/);
  await client.get(sources).reply(page([row(13)]));
  await old.reply(page([row(12)]));
  assert.equal(input("source").value, id(13));
  assert.doesNotMatch(text(), /合成事件 12/);
});
