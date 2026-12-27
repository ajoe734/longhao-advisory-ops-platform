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
const React = require("react");
const { act, createElement } = React;
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.audit-command-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { workbench: "src/features/audit/Workbench.tsx", api: "src/features/audit/api.ts" },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { AuditWorkbench } = require(join(outDir, "workbench.cjs"));
const { AuditApi } = require(join(outDir, "api.cjs"));

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const time = "2026-12-01T00:00:00Z";
const draft = (n, title) => ({
  id: id(n), title, kind: "annual", state: "draft", version: 1, lead_id: id(3), reviewer_id: id(4),
  objective: title + "查核目的", policy_status: "TBD", allowed_actions: ["approve_audit_plan"],
  tenant_id: id(5), created_at: time, updated_at: time, period_start: "2026-01-01", period_end: "2026-12-01",
  scope_sha256: "a".repeat(64), scopes: [{ aggregate_type: "invoice", aggregate_id: id(6) }],
  approval: null, samples: [], workpapers: [], findings: [], evidence_pack: null, report: null,
});
const a = draft(1, "甲計畫");
const b = draft(2, "乙計畫");
const reason = "已核對甲計畫範圍";
const approved = {
  ...a, version: 2, state: "fieldwork", allowed_actions: [],
  approval: { actor_id: a.reviewer_id, at: time, scope_sha256: a.scope_sha256, note: reason },
};
const workspace = (...plans) => ({
  plans: plans.map(({ id, title, kind, state, version, lead_id, reviewer_id }) =>
    ({ id, title, kind, state, version, lead_id, reviewer_id })),
  assignments: [], reviewers: [{ id: id(3), label: "合成複查員", responsible_unit: null }], owners: [], next_cursor: null,
});
const path = plan => "/plans/" + plan.id;
const input = name => document.querySelector('[name="' + name + '"]');
const messages = () => [...document.querySelectorAll('[role=status],[role=alert]')].map(node => node.textContent);
const button = label => [...document.querySelectorAll("button")].find(node => node.textContent.startsWith(label));
async function click(label) {
  const target = button(label);
  assert.ok(target && !target.disabled, label);
  await act(async () => target.click());
}
function checkPlan(plan, note) {
  assert.equal(document.querySelector('[aria-pressed=true]')?.textContent.split(" · ")[0], plan.title);
  assert.equal(document.querySelector(".audit-workspace > section + section h3")?.textContent, plan.title);
  assert.ok(document.body.textContent.includes(plan.objective));
  assert.equal(input("note")?.value, note);
}

// Exercise AuditApi including headers and unpack. Only HTTP delivery is controlled.
function transport() {
  const calls = [];
  const api = new AuditApi((url, init) => {
    const { promise, resolve, reject } = Promise.withResolvers();
    calls.push({
      method: init.method ?? "GET", url, init,
      reply: (data, status = 200) => act(async () => resolve(Response.json(data, { status }))),
      fail: () => act(async () => reject(new Error("回應遺失"))),
    });
    return promise;
  });
  function take(method, ...paths) {
    assert.deepEqual(calls.map(c => [c.method, c.url]), paths.map(p => [method, "/api/v1/audit" + p]));
    return calls.splice(0);
  }
  function post(target, body, version) {
    const [call] = take("POST", target);
    assert.equal(call.init.signal, undefined);
    assert.deepEqual(JSON.parse(call.init.body), body);
    const headers = new Headers(call.init.headers);
    assert.equal(headers.get("If-Match"), version === undefined ? null : '"' + version + '"');
    const key = headers.get("Idempotency-Key");
    assert.match(key, /^uc20:[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    return { ...call, key };
  }
  return { api, post, get: (...paths) => take("GET", ...paths) };
}

async function mount(t, page = workspace(a, b)) {
  const app = createRoot(document.querySelector("main"));
  t.after(async () => { await act(async () => app.unmount()); });
  const login = async data => {
    const client = transport();
    await act(async () => app.render(createElement(AuditWorkbench, { api: client.api })));
    await client.get("/workspace")[0].reply(data);
    return client;
  };
  return { ...await login(page), login, remove: () => act(async () => app.render(null)) };
}
async function select(client, plan) {
  await click(plan.title);
  await client.get(path(plan))[0].reply(plan);
}
async function approve(client) {
  await select(client, a);
  input("note").value = reason;
  const submit = button("核定期間與主體");
  await act(async () => {
    submit.click();
    submit.form.requestSubmit();
  });
  assert.ok(submit.matches(":disabled"));
  assert.equal(submit.textContent, "處理中…");
  return client.post(path(a) + "/approval", { note: reason }, a.version);
}

for (const outcome of ["success", "failure"]) {
  const settle = (post, result = approved, status = 200) =>
    outcome === "success" ? post.reply(result, status) : post.fail();

  for (const change of ["plan", "page", "return", "identity"]) {
    test("approval ignores late " + outcome + " after navigation: " + change, async t => {
      const first = await mount(t, change === "page" ? { ...workspace(a), next_cursor: a.id } : workspace(a, b));
      const post = await approve(first);
      let active = first;
      let current = b;
      if (change === "page") {
        await click("下一頁");
        await first.get("/workspace?cursor=" + a.id)[0].reply(workspace(b));
      } else if (change === "return") {
        await select(first, b);
        current = a;
      } else if (change === "identity") {
        active = await first.login(workspace(a));
        current = { ...a, objective: "新身分所見的查核目的" };
      }
      await select(active, current);
      input("note").value = "目前草稿";
      checkPlan(current, "目前草稿");
      await settle(post);
      checkPlan(current, "目前草稿");
      assert.deepEqual(messages(), []);
      first.get();
      active.get();

      // A lost response can also mean the command committed. Recheck by GET only.
      if (change === "plan") {
        await select(first, approved);
        checkPlan(approved, undefined);
        assert.ok(document.body.textContent.includes(reason));
        assert.deepEqual(messages(), []);
        first.get();
      }
    });
  }

  test("unmounted command does not reset the form or call setters on late " + outcome, async t => {
    const useState = React.useState;
    let writes = 0;
    t.mock.method(React, "useState", (...args) => {
      const [value, setValue] = useState(...args);
      return [value, update => { writes++; setValue(update); }];
    });
    const first = await mount(t);
    const post = await approve(first);
    const reset = t.mock.method(input("note").form, "reset");
    await first.remove();
    const before = writes;
    assert.ok(before > 0);
    await settle(post);
    assert.deepEqual({ writes: writes - before, resets: reset.mock.callCount() }, { writes: 0, resets: 0 });
    assert.equal(document.body.textContent, "");
    first.get();
  });
}

test("current approval posts once while pending and refreshes the same plan", async t => {
  const client = await mount(t);
  const post = await approve(client);
  await post.reply(approved);
  checkPlan(approved, undefined);
  assert.deepEqual(messages(), ["已保存 甲計畫 · 取證中"]);
  const [list, detail] = client.get("/workspace", path(a));
  await list.reply(workspace(approved, b));
  await detail.reply(approved);
  checkPlan(approved, undefined);
  assert.ok(document.body.textContent.includes(reason));
  client.get();
});

test("current failure keeps the draft and the key for an explicit unchanged retry", async t => {
  const client = await mount(t);
  const post = await approve(client);
  await post.fail();
  checkPlan(a, reason);
  assert.deepEqual(messages(), ["回應遺失"]);
  client.get();
  await click("核定期間與主體");
  const retry = client.post(path(a) + "/approval", { note: reason }, 1);
  assert.equal(retry.key, post.key);
  await retry.reply({ code: "STALE_AGGREGATE_VERSION" }, 412);
  checkPlan(a, reason);
  assert.match(messages()[0], /資料已更新/);
  client.get();
});

test("another plan's receipt cannot select it or clear the submitted draft", async t => {
  const client = await mount(t);
  const post = await approve(client);
  await post.reply(b);
  checkPlan(a, reason);
  assert.ok(document.querySelector("[role=alert]"));
  assert.equal(document.querySelector("[role=status]"), null);
  client.get();
});

const planning = { legal_entity: "合成法人", sampling_method: "核定抽樣", resources: "查核組", schedule: "分期查核", exclusion_reason: "無排除" };
const created = { ...draft(7, "丙計畫"), lead_id: id(4), reviewer_id: id(3), allowed_actions: [] };
async function createPlan(client) {
  await click("新增稽核計畫");
  const { title, kind, objective, period_start, period_end, reviewer_id, scopes } = created;
  for (const [name, value] of Object.entries({ ...planning, title, objective, period_start, period_end, "id-1": scopes[0].aggregate_id })) {
    input(name).value = value;
  }
  await click("建立計畫並送核定");
  return client.post("/plans", { title, kind, objective, period_start, period_end, reviewer_id, scopes, ...planning });
}

const assignment = {
  plan_id: a.id, id: id(8), version: 6, title: "合成缺失", description: "合成描述", owner_id: id(9), state: "open",
  severity: "medium", due_on: "2026-12-31", responsible_unit: "finance", submissions: [], reviews: [],
};
const remediation = { summary: "合成改善", evidence_text: "合成證據" };
const receipt = { finding: {
  ...assignment, version: 7, state: "submitted",
  submissions: [{ ...remediation, actor_id: assignment.owner_id, id: id(10), at: time, sha256: "b".repeat(64) }],
} };
const assigned = row => ({ ...workspace(), reviewers: [], assignments: [row] });
async function remediate(client) {
  await clickSummary();
  input("summary").value = remediation.summary;
  input("evidence").value = remediation.evidence_text;
  await click("提交改善證據");
  return client.post(path(a) + "/findings/" + assignment.id + "/remediation", remediation, assignment.version);
}
async function clickSummary() {
  await act(async () => document.querySelector("summary").click());
  assert.ok(document.querySelector("details").open);
}

for (const outcome of ["success", "failure"]) {
  const settle = (post, result, status = 200) => outcome === "success" ? post.reply(result, status) : post.fail();

  test("new plan still mounted after selecting B ignores late " + outcome, async t => {
    const client = await mount(t);
    const post = await createPlan(client);
    await select(client, b);
    input("note").value = "乙的核定草稿";
    assert.ok(input("title").matches(":disabled"));
    await act(async () => input("title").form.requestSubmit());
    client.get();
    await settle(post, created, 201);
    checkPlan(b, "乙的核定草稿");
    assert.equal(input("title").value, created.title);
    assert.ok(!input("title").matches(":disabled"));
    assert.deepEqual(messages(), []);
    client.get();
  });

  test("opening a new draft during approval isolates late " + outcome, async t => {
    const client = await mount(t);
    const post = await approve(client);
    await click("新增稽核計畫");
    input("title").value = "新計畫草稿";
    await settle(post, approved);
    checkPlan(a, reason);
    assert.equal(input("title").value, "新計畫草稿");
    assert.deepEqual(messages(), []);
    client.get();
  });

  test("remediation on previous page cannot notify or refresh after late " + outcome, async t => {
    const client = await mount(t, { ...assigned(assignment), next_cursor: a.id });
    const post = await remediate(client);
    await click("下一頁");
    const other = { ...assignment, id: id(11), plan_id: b.id, title: "乙的缺失" };
    await client.get("/workspace?cursor=" + a.id)[0].reply(assigned(other));
    await clickSummary();
    input("summary").value = "乙的改善草稿";
    await settle(post, receipt);
    assert.ok(document.querySelector("summary").textContent.includes(other.title));
    assert.equal(input("summary").value, "乙的改善草稿");
    assert.deepEqual(messages(), []);
    client.get();
  });

  test("sampling on previous source page ignores late " + outcome, async t => {
    const plan = { ...approved, allowed_actions: ["sample_audit_evidence"] };
    const event = {
      ...a.scopes[0], id: id(12), action: "合成來源", classification: "internal", occurred_at: time, outcome: "success",
    };
    const sample = {
      id: id(13), source: event, source_sha256: "c".repeat(64), captured_by: plan.lead_id,
      captured_at: time, selection_reason: "核對來源", collection_minutes: 9,
    };
    const client = await mount(t, workspace(plan));
    await select(client, plan);
    const sources = path(a) + "/source-events";
    await client.get(sources)[0].reply({ items: [event], next_cursor: event.id });
    input("reason").value = sample.selection_reason;
    input("minutes").value = "9";
    await click("選樣並保存取證工時");
    const post = client.post(path(a) + "/samples", {
      source_event_id: event.id, selection_reason: sample.selection_reason, collection_minutes: 9,
    }, plan.version);
    await click("下一頁來源");
    const next = { ...event, id: id(14) };
    await client.get(sources + "?cursor=" + event.id)[0].reply({ items: [next], next_cursor: null });
    input("reason").value = "新選樣草稿";
    await settle(post, { ...plan, samples: [sample], version: 3 }, 201);
    assert.equal(input("source").value, next.id);
    assert.equal(input("reason").value, "新選樣草稿");
    assert.deepEqual(messages(), []);
    client.get();
  });
}

test("a current creation selects the created plan and closes its own form", async t => {
  const client = await mount(t);
  const post = await createPlan(client);
  await post.reply(created, 201);
  const [list, detail] = client.get("/workspace", path(created));
  await list.reply(workspace(a, b, created));
  await detail.reply(created);
  checkPlan(created, undefined);
  assert.equal(input("title"), null);
  assert.deepEqual(messages(), ["已保存 丙計畫 · 待範圍核定"]);
  client.get();
});

test("a current remediation notifies the owner and only refreshes the workspace", async t => {
  const client = await mount(t, assigned(assignment));
  const post = await remediate(client);
  await post.reply(receipt);
  await client.get("/workspace")[0].reply(assigned(receipt.finding));
  assert.deepEqual(messages(), ["已提交改善證據，等候指定內稽複查。"]);
  assert.equal(input("summary"), null);
  assert.match(document.querySelector("summary").textContent, /待獨立複查/);
  client.get();
});

test("a receipt for another finding cannot report success or clear the evidence", async t => {
  const client = await mount(t, assigned(assignment));
  const post = await remediate(client);
  await post.reply({ finding: { ...receipt.finding, id: id(11) } });
  assert.equal(input("summary").value, remediation.summary);
  assert.equal(input("evidence").value, remediation.evidence_text);
  assert.ok(document.querySelector("[role=alert]"));
  assert.equal(document.querySelector("[role=status]"), null);
  client.get();
});

test("late A cannot replace B's own save notice, detail or refresh requests", async t => {
  const client = await mount(t);
  const first = await approve(client);
  await select(client, b);
  const note = "核定乙計畫";
  input("note").value = note;
  await click("核定期間與主體");
  const second = client.post(path(b) + "/approval", { note }, b.version);
  assert.notEqual(first.key, second.key);
  const saved = { ...approved, id: b.id, title: b.title, objective: b.objective, approval: { ...approved.approval, note } };
  await second.reply(saved);
  const [list, detail] = client.get("/workspace", path(b));
  await list.reply(workspace(a, saved));
  await detail.reply(saved);
  await first.reply(approved);
  assert.deepEqual(messages(), ["已保存 乙計畫 · 取證中"]);
  checkPlan(saved, undefined);
  assert.ok(document.body.textContent.includes(note));
  client.get();
});

test("returning to the same mounted form does not revive a previous approval", async t => {
  const client = await mount(t);
  const post = await approve(client);
  const form = input("note").form;
  await click("新增稽核計畫");
  await click("關閉新增計畫");
  assert.equal(input("note").form, form);
  assert.ok(input("note").matches(":disabled"));
  await post.reply(approved);
  checkPlan(a, reason);
  assert.deepEqual(messages(), []);
  client.get();
  await click("重新載入");
  const [list, detail] = client.get("/workspace", path(a));
  await list.reply(workspace(approved, b));
  await detail.reply(approved);
  checkPlan(approved, undefined);
  assert.ok(document.body.textContent.includes(reason));
  client.get();
});

test("closing and reopening creation preserves the replacement draft", async t => {
  const client = await mount(t);
  const post = await createPlan(client);
  await click("關閉新增計畫");
  await click("新增稽核計畫");
  input("title").value = "另一個草稿";
  await post.reply(created, 201);
  assert.equal(input("title")?.value, "另一個草稿");
  assert.equal(document.querySelector("[aria-pressed=true]"), null);
  assert.deepEqual(messages(), []);
  client.get();
});
