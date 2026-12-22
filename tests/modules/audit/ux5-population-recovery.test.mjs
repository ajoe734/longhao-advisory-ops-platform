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
const ready = { ...updated, allowed_actions: ["seal_audit_evidence_pack", "create_audit_workpaper"] };
const sealed = {
  ...ready, version: 4, state: "evidence_ready", allowed_actions: ["create_audit_workpaper"],
  evidence_pack: {
    collection_minutes: 12, elapsed_seconds: 60, sample_ids: [sample.id], ready_at: time, prepared_by: plan.lead_id,
    sha256: "e".repeat(64), note: "核對證據",
  },
};
const base = "/plans/" + plan.id;
const sources = base + "/source-events";
const second = sources + "?cursor=" + id(10);
const selectLabel = "選樣並保存取證工時";
const sealLabel = "封存證據包";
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
  const transport = (url, init) => {
    if (init.method === "POST") commands.push([url, init.headers["If-Match"], JSON.parse(init.body)]);
    const { promise, resolve, reject } = Promise.withResolvers();
    calls.push({
      url, init,
      reply: (body, status = 200) => act(async () => resolve(Response.json(body, { status }))),
      fail: () => act(async () => reject(new Error("回應遺失"))),
    });
    return promise;
  };
  const api = new AuditApi(transport);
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
  const open = async (current = plan, reader = api) => {
    await act(async () => app.render(createElement(AuditWorkbench, { api: reader })));
    await get("/workspace").reply(workspace(current));
    await click(current.title + " · 專案 · 取證中");
    await get("/plans/" + current.id).reply(current);
  };
  const switchReader = current => open(current, new AuditApi(transport));
  return { get, post, detail, open, switchReader, commands, reads: (...paths) => take("GET", ...paths) };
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

async function seal(client, target = ready, note = sealed.evidence_pack.note) {
  input("note").value = note;
  await click(sealLabel);
  return client.post("/plans/" + target.id + "/evidence-pack", target.version, { note });
}

async function reload(client, current) {
  await click("重新載入");
  const [list, detail] = client.reads("/workspace", base);
  assert.equal(input("source"), null);
  assert.equal(alert(), "");
  await list.reply(workspace(current));
  await detail.reply(current);
}

function noReceipt() {
  assert.doesNotMatch(text(), /已保存 合成專案|證據已封存|證據包封存|母體已完整|已鎖定樣本/);
  assert.equal(document.querySelector('[role="status"]'), null);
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
  assert.match(alert(), /重新載入/);
  await reload(client, plan);
  await client.get(sources).reply(page([row(13)]));
  assert.equal(input("source").value, id(13));
  assert.equal(client.commands.length, 1);
  noReceipt();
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

for (const [code, reason, action = "sample", status = 409] of [
  ["AUDIT_POPULATION_SCOPE_GAP", /核定主體.*範圍.*期間/],
  ["AUDIT_POPULATION_OUTCOME_GAP", /成功或失敗.*補足/],
  ["AUDIT_POPULATION_INVALID_PAGE", /來源頁.*分頁/],
  ["AUDIT_SAMPLING_POLICY_REQUIRED", /抽樣政策.*設定/],
  ["AUDIT_POPULATION_INSUFFICIENT", /母體筆數不足/],
  ["AUDIT_SOURCE_NOT_SELECTED", /不在抽樣規則/],
  ["AUDIT_EVIDENCE_PACK_CAPACITY", /樣本上限/],
  ["AUDIT_SAMPLE_EXISTS", /已選樣/],
  ["AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE", /核定範圍/, "sample", 404],
  ["AUDIT_SCOPE_APPROVAL_REQUIRED", /指定複查員核定範圍/],
  ["AUDIT_STATE_CONFLICT", /狀態不允許/],
  ["AUDIT_POPULATION_UNVERIFIED", /母體尚未核實/, "seal"],
  ["AUDIT_POPULATION_CHANGED", /母體來源.*變更/, "seal"],
  ["AUDIT_SAMPLE_CHANGED", /樣本.*原始證據不符/, "seal"],
  ["AUDIT_SAMPLE_REQUIRED", /尚無樣本/, "seal"],
  ["AUDIT_SELECTION_INCOMPLETE", /選樣未齊/, "seal"],
  ["AUDIT_LEAD_REQUIRED", /主辦.*權限/, "seal", 403],
]) {
  test(`${action} ${status} ${code} explains the block and reloads permissions by GET only`, async t => {
    const client = mount(t);
    const sampling = action === "sample";
    const current = sampling ? plan : ready;
    await client.open(current);
    if (sampling) await client.get(sources).reply(page([sample.source]));
    const command = await (sampling ? choose(client) : seal(client));
    await command.reply({ code, detail: code, correlation_id: id(99) }, status);
    assert.match(alert(), reason);
    assert.match(alert(), /重新載入/);
    assert.ok(alert().includes(id(99)));
    assert.doesNotMatch(alert(), /AUDIT_/);
    noReceipt();
    client.reads();
    await reload(client, { ...current, allowed_actions: [] });
    assert.equal(input("source"), null);
    assert.doesNotMatch(text(), /選樣並保存取證工時|封存證據包/);
    noReceipt();
    assert.equal(client.commands.length, 1);
  });
}

test("outcomes stay attached to their event IDs and only the server can offer or confirm sealing", async t => {
  const client = mount(t);
  await client.open();
  await client.get(sources).reply(page([row(10), sample.source, row(12, "denied")]));
  const options = [...input("source").options];
  assert.deepEqual(options.map(option => option.value), [id(10), id(11), id(12)]);
  for (const [i, label] of ["成功", "失敗", "拒絕"].entries()) {
    assert.ok(options[i].textContent.includes(label));
  }
  assert.match(text(), /按頁.*核對來源證明/);
  assert.doesNotMatch(text(), /封存證據包|母體完整|母體已核實/);
  noReceipt();
  await (await choose(client)).reply(ready, 201);
  const [list, current] = client.reads("/workspace", base);
  await list.reply(workspace(ready));
  await current.reply(ready);
  assert.equal(input("source"), null);
  assert.match(text(), /計畫版本 3/);
  assert.doesNotMatch(text(), /證據已封存|證據包封存/);
  const command = await seal(client);
  assert.doesNotMatch(text(), /證據已封存|證據包封存/);
  await command.reply(sealed);
  const [finalList, finalPlan] = client.reads("/workspace", base);
  await finalList.reply(workspace(sealed));
  await finalPlan.reply(sealed);
  assert.match(text(), /計畫版本 4 · 證據已封存/);
  assert.ok(text().includes(sealed.evidence_pack.sha256));
  assert.doesNotMatch(text(), /選樣並保存取證工時|封存證據包/);
  assert.equal(client.commands.length, 2);
});

for (const [status, code, message] of [
  [403, "AUDIT_EVIDENCE_UNAVAILABLE", /權限/],
  [403, "AUTHORIZATION_DENIED", /權限/],
  [409, "AUDIT_POPULATION_INVALID_PAGE", /來源頁/],
  [503, "AUDIT_EVIDENCE_UNAVAILABLE", /暫時無法/],
  [503, "AUDIT_PROVIDER_UNAVAILABLE", /稽核服務暫時無法/],
]) {
  test(`source page ${status} ${code} removes choices and retries only the failed GET`, async t => {
    const client = mount(t);
    await client.open();
    await client.get(sources).reply(page([row(10)], id(10)));
    input("reason").value = "舊頁草稿";
    await click("下一頁來源");
    await client.get(second).reply({ code, correlation_id: id(99) }, status);
    assert.equal(input("source"), null);
    assert.match(alert(), message);
    assert.ok(alert().includes(id(99)));
    assert.doesNotMatch(text(), /AUDIT_|合成事件 10|此頁沒有/);
    await click("重新載入來源");
    assert.equal(alert(), "");
    await client.get(second).reply(page([]));
    assert.match(text(), /此頁沒有尚未選取的事件/);
    assert.doesNotMatch(text(), /母體完整|已核實|封存證據包/);
    assert.equal(client.commands.length, 0);
  });
}

test("an old cursor failure cannot hide the new version or change its submitted event", async t => {
  const client = mount(t);
  await client.detail(plan);
  await client.get(sources).reply(page([row(10)], id(10)));
  await click("下一頁來源");
  const old = client.get(second);
  await client.detail(updated);
  await client.get(sources).reply(page([sample.source, row(13)]));
  assert.ok(old.init.signal.aborted);
  input("reason").value = "核對新版";
  input("minutes").value = "18";
  await old.reply({ code: "AUDIT_POPULATION_INVALID_PAGE" }, 409);
  assert.equal(alert(), "");
  await click(selectLabel);
  const request = client.post(base + "/samples", updated.version, {
    source_event_id: id(13), selection_reason: "核對新版", collection_minutes: 18,
  });
  await request.reply({ code: "STALE_AGGREGATE_VERSION" }, 412);
  assert.match(alert(), /資料已更新/);
  assert.equal(input("reason").value, "核對新版");
  assert.equal(client.commands.length, 1);
});

test("permission withdrawal aborts the read even when the plan version is unchanged", async t => {
  const client = mount(t);
  await client.detail(plan);
  const old = client.get(sources);
  await client.detail({ ...plan, allowed_actions: [] });
  assert.ok(old.init.signal.aborted);
  await old.reply(page([row(10)], id(10)));
  assert.doesNotMatch(text(), /合成事件|來源事件|下一頁來源/);
  assert.equal(input("source"), null);
  await client.detail(plan);
  await client.get(sources).reply(page([row(13)]));
  assert.equal(input("source").value, id(13));
  assert.equal(client.commands.length, 0);
});

for (const action of ["sample", "seal"]) {
  const sampling = action === "sample";
  const current = sampling ? plan : ready;
  const submit = sampling ? choose : seal;
  const label = sampling ? selectLabel : sealLabel;
  const read = async client => {
    if (sampling) await client.get(sources).reply(page([sample.source]));
  };
  for (const recheck of [false, true]) {
    test(`${action} lost response, explicit unchanged retry ${recheck ? "after GET" : "on the same form"} keeps key and body`, async t => {
      const client = mount(t);
      await client.open(current);
      await read(client);
      const original = await submit(client);
      await original.fail();
      assert.match(alert(), /結果未知.*重新載入/);
      noReceipt();
      assert.equal(input(sampling ? "reason" : "note").value, sampling ? sample.selection_reason : sealed.evidence_pack.note);
      client.reads();
      if (recheck) {
        await reload(client, current);
        await read(client);
      }
      assert.equal(client.commands.length, 1);
      let retry;
      if (recheck) retry = await submit(client);
      else {
        await click(label);
        retry = client.post(sampling ? base + "/samples" : base + "/evidence-pack",
          current.version, JSON.parse(original.init.body));
      }
      assert.deepEqual(retry.init.headers, original.init.headers);
      assert.equal(retry.init.body, original.init.body);
      await retry.reply({ code: "AUDIT_POPULATION_CHANGED" }, 409);
      assert.equal(client.commands.length, 2);
      noReceipt();
    });
  }
}

for (const change of ["reader", "plan", "version", "body", "confirmed rejection"]) {
  test(`a new seal attempt does not inherit the old key after a change of ${change}`, async t => {
    const client = mount(t);
    await client.open(ready);
    const first = await seal(client);
    if (change === "confirmed rejection") await first.reply({ code: "AUDIT_SELECTION_INCOMPLETE" }, 409);
    else await first.fail();
    const target = change === "version" ? { ...ready, version: 4 } :
      change === "plan" ? { ...ready, id: id(6), title: "合成乙案" } : ready;
    if (change === "reader") await client.switchReader(target);
    else if (change === "plan") {
      await click("重新載入");
      const [list, detail] = client.reads("/workspace", base);
      await list.reply(workspace(target));
      await detail.reply(ready);
      await click(target.title + " · 專案 · 取證中");
      await client.get("/plans/" + target.id).reply(target);
    } else await reload(client, target);
    assert.equal(input("note").value, "");
    const next = await seal(client, target, change === "body" ? "調整證據說明" : sealed.evidence_pack.note);
    assert.notEqual(next.init.headers["Idempotency-Key"], first.init.headers["Idempotency-Key"]);
    await next.reply({ code: "AUDIT_SAMPLE_CHANGED" }, 409);
    assert.equal(client.commands.length, 2);
    noReceipt();
  });
}

test("a late seal response cannot clear the current unconfirmed attempt or announce success", async t => {
  const client = mount(t);
  await client.open(ready);
  const old = await seal(client);
  await reload(client, ready);
  const note = "重新核對";
  const current = await seal(client, ready, note);
  await current.fail();
  await old.reply(sealed);
  assert.match(alert(), /結果未知/);
  assert.equal(input("note").value, note);
  noReceipt();
  await reload(client, ready);
  const retry = await seal(client, ready, note);
  assert.deepEqual(retry.init.headers, current.init.headers);
  assert.equal(retry.init.body, current.init.body);
  await retry.reply({ code: "STALE_AGGREGATE_VERSION" }, 412);
  await reload(client, sealed);
  assert.ok(text().includes(sealed.evidence_pack.sha256));
  assert.equal(client.commands.length, 3);
});

test("a lost sample response followed by a confirmed new version only reads the original", async t => {
  const client = mount(t);
  await client.open();
  await client.get(sources).reply(page([sample.source]));
  await (await choose(client)).fail();
  await reload(client, ready);
  assert.match(text(), /計畫版本 3/);
  assert.ok(text().includes(sample.source_sha256));
  assert.equal(input("source"), null);
  assert.equal(client.commands.length, 1);
  noReceipt();
});
