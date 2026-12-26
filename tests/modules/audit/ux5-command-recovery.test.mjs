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
const outDir = await mkdtemp(join(root, "node_modules/.audit-recovery-"));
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
const hash = "a".repeat(64);
const sample = {
  id: id(9), source: { id: id(10), action: "合成事件", occurred_at: time }, source_sha256: hash,
  selection_reason: "合成選樣", captured_by: id(2), captured_at: time, collection_minutes: 5,
};
const paper = {
  id: id(11), sample_ids: [sample.id], title: "合成底稿", procedure: "核對原件", conclusion: "通過",
  created_at: time, created_by: id(2),
};
const plan = {
  id: id(1), tenant_id: id(4), version: 7, title: "甲計畫", kind: "annual", state: "evidence_ready",
  lead_id: id(2), reviewer_id: id(3), objective: "核對原件", policy_status: "TBD",
  period_start: "2026-11-01", period_end: "2026-12-01", created_at: time, updated_at: time,
  scopes: [{ aggregate_type: "invoice", aggregate_id: id(6) }], scope_sha256: hash,
  approval: { actor_id: id(3), at: time, scope_sha256: hash, note: "核定" },
  samples: [sample], workpapers: [paper], findings: [], report: null,
  evidence_pack: { sample_ids: [sample.id], collection_minutes: 5, elapsed_seconds: 60, ready_at: time,
    prepared_by: id(2), sha256: hash, scope_sha256: hash, note: "封存" },
  allowed_actions: ["issue_audit_report"],
};
const assignment = {
  id: id(7), plan_id: plan.id, version: plan.version, title: "合成缺失", description: "補齊原件",
  severity: "medium", due_on: "2028-03-01", owner_id: id(5), responsible_unit: "finance",
  state: "open", submissions: [], reviews: [],
};
const remediation = { summary: "合成改善", evidence_text: "合成證據\n第二行" };
const submission = { ...remediation, id: id(8), actor_id: assignment.owner_id, at: time, sha256: hash };
const submitted = { ...assignment, version: 8, state: "submitted", submissions: [submission] };
const finding = {
  id: assignment.id, title: assignment.title, description: assignment.description, severity: assignment.severity,
  due_on: assignment.due_on, owner_id: assignment.owner_id, responsible_unit: "finance", workpaper_id: paper.id,
  created_by: plan.lead_id, created_at: time, state: "submitted", submissions: [submission], reviews: [],
};
const review = { decision: "close", submission_sha256: hash, note: "已獨立查核", recheck_sample_ids: [id(88)] };
const reviewPlan = { ...plan, version: 8, findings: [finding], allowed_actions: ["review_audit_finding"] };
const reviewed = {
  ...reviewPlan, version: 9, allowed_actions: [],
  findings: [{ ...finding, state: "closed", reviews: [{ ...review, at: time, actor_id: plan.reviewer_id }] }],
};
const report = { note: "董事會查核摘要" };
const reported = {
  ...plan, version: 8, state: "reported", allowed_actions: [],
  report: { ...report, id: id(12), issued_at: time, issued_by: plan.lead_id, sample_ids: [sample.id],
    workpaper_ids: [paper.id], finding_ids: [], scope_sha256: hash, evidence_pack_sha256: hash,
    report_sha256: "b".repeat(64), collection_minutes: 5, elapsed_seconds: 60, audience: "board" },
};
const path = row => "/plans/" + row.id;
const cases = [
  { label: "提交改善證據", row: assignment, route: path(plan) + "/findings/" + assignment.id + "/remediation",
    fields: { summary: remediation.summary, evidence: remediation.evidence_text }, body: remediation,
    receipt: { finding: submitted } },
  { label: "提交獨立複查", row: reviewPlan, route: path(plan) + "/findings/" + finding.id + "/review",
    fields: { decision: review.decision, note: review.note }, body: review, receipt: reviewed },
  { label: "留存董事會報告", row: plan, route: path(plan) + "/reports",
    fields: report, body: report, receipt: reported, status: 201 },
];
const workspace = (...rows) => ({
  plans: rows.filter(row => !row.plan_id).map(({ id, title, kind, state, version, lead_id, reviewer_id }) =>
    ({ id, title, kind, state, version, lead_id, reviewer_id })),
  assignments: rows.filter(row => row.plan_id), reviewers: [], owners: [], next_cursor: null,
});
const text = () => document.body.textContent;
const notice = () => document.querySelector(".audit-workspace > section > [role=status]")?.textContent ?? "";
const button = label => [...document.querySelectorAll("button")].find(node => node.textContent.startsWith(label));
async function click(label) {
  const target = button(label);
  assert.ok(target && !target.matches(":disabled"), label);
  await act(async () => target.click());
}
async function submit(command, fields = command.fields) {
  if (command.route === "/plans" && !button(command.label)) await click("新增稽核計畫");
  const form = button(command.label)?.form;
  assert.ok(form, command.label);
  const details = form.closest("details");
  if (details && !details.open) await act(async () => details.querySelector("summary").click());
  for (const [name, value] of Object.entries(fields)) form.elements.namedItem(name).value = value;
  if (command.body.recheck_sample_ids) form.elements.namedItem("recheck_sample_ids").value = command.body.recheck_sample_ids.join("\n");
  await click(command.label);
  return form;
}

// Only the HTTP boundary is controlled. Accept first, then choose whether to
// deliver the receipt. Count effects independently from requests and UI notices.
function provider(actor, tenant = plan.tenant_id) {
  const calls = [];
  const effects = new Map();
  const api = new AuditApi((url, init) => {
    const { promise, resolve, reject } = Promise.withResolvers();
    calls.push({ method: init.method ?? "GET", url, init, resolve, reject });
    return promise;
  });
  function take(method, ...routes) {
    assert.deepEqual(calls.map(c => [c.method, c.url]), routes.map(route => [method, "/api/v1/audit" + route]));
    return calls.splice(0);
  }
  async function read(...pairs) {
    const batch = take("GET", ...pairs.map(([route]) => route));
    await act(async () => batch.forEach(({ init, resolve }, index) => {
      assert.equal(init.body, undefined);
      assert.equal(init.headers, undefined);
      resolve(Response.json(pairs[index][1]));
    }));
  }
  function post(command) {
    const [call] = take("POST", command.route);
    const { body, headers } = call.init;
    const key = headers["Idempotency-Key"];
    assert.match(key, /^uc20:[\da-f-]{36}$/);
    assert.equal(headers["Content-Type"], "application/json");
    assert.equal(headers["If-Match"], command.row.version === undefined ? undefined : '"' + command.row.version + '"');
    assert.equal(body, JSON.stringify(command.body));
    const wire = { body, headers, url: call.url };
    function accept() {
      const scope = JSON.stringify([tenant, actor, command.route, key]);
      const prior = effects.get(scope);
      if (prior) assert.deepEqual(wire, prior);
      else effects.set(scope, wire);
      return Boolean(prior);
    }
    const reply = response => act(async () => call.resolve(response));
    return {
      wire, key, accept,
      lose: failure => failure === "transport"
        ? act(async () => call.reject(new TypeError("synthetic transport detail")))
        : reply(new Response("{", { status: command.status ?? 200 })),
      receipt: replayed => reply(Response.json(command.receipt, {
        status: command.status ?? 200, headers: { "Idempotency-Replayed": String(replayed) },
      })),
      reply,
    };
  }
  return { api, post, read, effects, idle: () => take("GET") };
}

async function mount(t, command) {
  const app = createRoot(document.querySelector("main"));
  const reviewer = command.row.allowed_actions?.some(action => ["review_audit_finding", "approve_audit_plan"].includes(action));
  const client = provider(command.row.plan_id ? assignment.owner_id : reviewer ? plan.reviewer_id : plan.lead_id);
  const select = async (reader, row) => {
    await click(row.title);
    await reader.read([path(row), row]);
  };
  const open = async (reader, row, list = workspace(row)) => {
    await act(async () => app.render(createElement(AuditWorkbench, { api: reader.api })));
    await reader.read(["/workspace", list]);
    if (row.id && !row.plan_id) await select(reader, row);
  };
  const reload = async (row, list = workspace(row)) => {
    await click("重新載入");
    await client.read(["/workspace", list], ...(row.id && !row.plan_id ? [[path(row), row]] : []));
    client.idle();
  };
  t.after(async () => {
    await act(async () => app.unmount());
    client.idle();
  });
  await open(client, command.row, command.list);
  const remount = async () => {
    await act(async () => app.render(null));
    await open(client, command.row, command.list);
  };
  return { ...client, open, select, reload, remount };
}

for (const command of cases) {
  for (const failure of ["transport", "invalid JSON"]) {
    test(command.label + " accepted before lost " + failure + " retains exact request across GET", async t => {
      const client = await mount(t, command);
      const form = await submit(command);
      const first = client.post(command);
      assert.equal(first.accept(), false);
      await first.lose(failure);
      client.idle();
      await client.reload(command.row);
      assert.notEqual(button(command.label).form, form);
      assert.equal(notice(), "");
      await submit(command);
      const retry = client.post(command);
      assert.deepEqual(retry.wire, first.wire);
      assert.equal(retry.accept(), true);
      assert.equal(client.effects.size, 1);
      await retry.receipt(true);
      const saved = command.receipt.finding ?? command.receipt;
      await client.read(["/workspace", workspace(saved)], ...(saved.plan_id ? [] : [[path(saved), saved]]));
      assert.match(notice(), /已保存|已提交改善證據/);
      assert.doesNotMatch(text(), /結果未知/);
      assert.equal(client.effects.size, 1);
    });
  }
}

for (const command of cases) {
  for (const remount of [false, true]) {
    test(command.label + " blocks edits " + (remount ? "after GET" : "on original form"), async t => {
      const client = await mount(t, command);
      await submit(command);
      const first = client.post(command);
      first.accept();
      await first.lose("transport");
      if (remount) await client.reload(command.row);
      const field = command.fields.evidence ? "evidence" : "note";
      const changed = { ...command.fields, [field]: "改過的本文" };
      const form = await submit(command, changed);
      client.idle();
      assert.equal(form.elements.namedItem(field).value, changed[field]);
      assert.equal(notice(), "");
      assert.match(text(), /結果未知/);
      await submit(command);
      const retry = client.post(command);
      assert.deepEqual(retry.wire, first.wire);
      assert.equal(retry.accept(), true);
      await retry.lose("invalid JSON");
      assert.equal(client.effects.size, 1);
    });
  }
}

for (const command of cases) {
  test(command.label + " GET of advanced state is not the original receipt", async t => {
    const client = await mount(t, command);
    await submit(command);
    const first = client.post(command);
    first.accept();
    await first.lose("invalid JSON");
    await client.reload(command.receipt.finding ?? command.receipt);
    assert.equal(button(command.label), undefined);
    assert.match(text(), /結果未知/);
    assert.equal(notice(), "");
    assert.equal(client.effects.size, 1);
  });

  test(command.label + " preserves the original version after a newer read and denied replay", async t => {
    const client = await mount(t, command);
    await submit(command);
    const first = client.post(command);
    first.accept();
    await first.lose("transport");
    assert.doesNotMatch(text(), /synthetic transport detail/);
    const current = { ...command.row, version: 13, title: "較新版本" };
    await client.reload(current);
    assert.match(text(), new RegExp("原版本 " + command.row.version));
    assert.equal(notice(), "");
    await submit(command);
    const retry = client.post(command);
    assert.deepEqual(retry.wire, first.wire);
    await retry.reply(Response.json({ code: "AUTHORIZATION_DENIED" }, { status: 403 }));
    assert.match(text(), /結果未知/);
    await client.reload(current);
    await submit(command, { ...command.fields, [command.fields.summary ? "summary" : "note"]: "新草稿" });
    client.idle();
    await submit(command);
    const final = client.post(command);
    assert.deepEqual(final.wire, first.wire);
    assert.equal(final.accept(), true);
    await final.receipt(true);
    assert.ok(text().includes(current.title));
    if (!current.plan_id) assert.match(text(), /計畫版本 13/);
    assert.match(notice(), /原請求/);
    assert.doesNotMatch(text(), /結果未知/);
    await client.read(["/workspace", workspace(current)], ...(current.plan_id ? [] : [[path(current), current]]));
    assert.equal(client.effects.size, 1);
  });
}

test("review checks the implicit submission hash even if visible fields do not change", async t => {
  const command = cases[1];
  const client = await mount(t, command);
  await submit(command);
  const first = client.post(command);
  first.accept();
  await first.lose("transport");
  const changed = { ...finding, submissions: [{ ...submission, sha256: "c".repeat(64) }] };
  await client.reload({ ...reviewPlan, version: 12, findings: [changed] });
  await submit(command);
  client.idle();
  assert.match(text(), /結果未知/);
  assert.equal(notice(), "");
  assert.equal(client.effects.size, 1);
});

const board = cases[2];
test("a pending command cannot be replaced after GET even before the first response settles", async t => {
  const client = await mount(t, board);
  await submit(board);
  const first = client.post(board);
  first.accept();
  await client.reload(plan);
  await submit(board);
  client.idle();
  const replacement = await submit(board, { note: "新草稿" });
  client.idle();
  await first.lose("transport");
  assert.equal(replacement.elements.note.value, "新草稿");
  assert.equal(notice(), "");
  assert.match(text(), /結果未知/);
  await submit(board);
  const retry = client.post(board);
  assert.deepEqual(retry.wire, first.wire);
  assert.equal(retry.accept(), true);
  await retry.lose("invalid JSON");
  assert.equal(client.effects.size, 1);
});

for (const change of ["actor", "tenant", "plan"]) {
  for (const outcome of ["success", "lost"]) {
    test("late report " + outcome + " is isolated after changing " + change, async t => {
      const client = await mount(t, board);
      await submit(board);
      const first = client.post(board);
      first.accept();
      const current = {
        ...plan, title: "乙計畫", id: change === "plan" ? id(25) : plan.id,
        tenant_id: change === "tenant" ? id(26) : plan.tenant_id,
        lead_id: change === "actor" ? id(27) : plan.lead_id,
      };
      const active = change === "plan" ? client : provider(current.lead_id, current.tenant_id);
      if (change === "plan") {
        await client.reload(plan, workspace(plan, current));
        await client.select(client, current);
      } else await client.open(active, current);
      const form = await submit(board);
      const next = active.post({ ...board, route: path(current) + "/reports" });
      assert.notEqual(next.key, first.key);
      next.accept();
      await next.lose("invalid JSON");
      form.elements.note.value = "乙案草稿";
      if (outcome === "success") await first.receipt(false);
      else await first.lose("transport");
      assert.equal(form.elements.note.value, "乙案草稿");
      assert.equal(notice(), "");
      assert.equal(document.querySelector(".audit-workspace > section + section h3").textContent, current.title);
      assert.match(text(), /結果未知/);
      assert.doesNotMatch(text(), /synthetic transport detail|已保存/);
      await submit(board);
      const retry = active.post({ ...board, route: path(current) + "/reports" });
      assert.deepEqual(retry.wire, next.wire);
      assert.equal(retry.accept(), true);
      await retry.lose("transport");
      active.idle();
      assert.equal(active.effects.size, change === "plan" ? 2 : 1);
    });
  }
}

for (const [reason, response] of [
  ["wrong tenant", () => Response.json({ ...reported, tenant_id: id(28), title: "錯誤租戶" })],
  ["wrong plan", () => Response.json({ ...reported, id: id(29) })],
  ["wrong version", () => Response.json({ ...reported, version: 11 })],
  ["missing report", () => Response.json({ ...reported, report: null })],
  ["wrong report", () => Response.json({ ...reported, report: { ...reported.report, note: "另一筆摘要" } })],
  ["server failure", () => Response.json({ code: "AUDIT_PROVIDER_UNAVAILABLE" }, { status: 503 })],
  ["timeout", () => new Response(null, { status: 408 })],
]) {
  test("report remains unknown on " + reason, async t => {
    const client = await mount(t, board);
    await submit(board);
    const first = client.post(board);
    first.accept();
    await first.reply(response());
    client.idle();
    assert.match(text(), /結果未知/);
    assert.doesNotMatch(text(), /錯誤租戶|另一筆摘要/);
    assert.equal(notice(), "");
    await client.reload(plan);
    await submit(board);
    const retry = client.post(board);
    assert.deepEqual(retry.wire, first.wire);
    assert.equal(retry.accept(), true);
    await retry.lose("transport");
    assert.equal(client.effects.size, 1);
  });
}

test("definitive first rejection releases the request for correction", async t => {
  const client = await mount(t, board);
  await submit(board);
  const first = client.post(board);
  await first.reply(Response.json({ code: "STALE_AGGREGATE_VERSION" }, { status: 412 }));
  assert.match(text(), /資料已更新/);
  assert.doesNotMatch(text(), /結果未知/);
  assert.equal(client.effects.size, 0);
  const row = { ...plan, version: 8 };
  await client.reload(row);
  const body = { note: "核對後修正" };
  await submit(board, body);
  const next = client.post({ ...board, row, body });
  assert.notEqual(next.key, first.key);
  assert.equal(next.accept(), false);
  await next.lose("transport");
  assert.equal(client.effects.size, 1);
});

const draft = {
  ...plan, version: 1, state: "draft", approval: null, samples: [], workpapers: [], evidence_pack: null,
  allowed_actions: ["approve_audit_plan"],
};
const planning = { legal_entity: "合成法人", sampling_method: "核定抽樣", resources: "查核組", schedule: "分期查核", exclusion_reason: "無排除" };
const createBody = {
  kind: draft.kind, title: draft.title, objective: draft.objective, period_start: draft.period_start,
  period_end: draft.period_end, reviewer_id: draft.reviewer_id, scopes: draft.scopes, ...planning,
};
const paperBody = { title: paper.title, procedure: paper.procedure, conclusion: paper.conclusion, sample_ids: paper.sample_ids };
const findingBody = {
  title: assignment.title, description: assignment.description, severity: assignment.severity, due_on: assignment.due_on,
  workpaper_id: paper.id, owner_id: assignment.owner_id, responsible_unit: assignment.responsible_unit,
};
const assignPlan = { ...plan, allowed_actions: ["create_audit_finding"] };
for (const command of [
  { label: "建立計畫並送核定", row: {}, route: "/plans", body: createBody, status: 201,
    list: { ...workspace(), reviewers: [{ id: draft.reviewer_id, label: "合成複查員", responsible_unit: null }] },
    fields: { title: draft.title, objective: draft.objective, period_start: draft.period_start,
      period_end: draft.period_end, ...planning, "id-1": draft.scopes[0].aggregate_id },
    receipt: { ...draft, allowed_actions: [] } },
  { label: "核定期間與主體", row: draft, route: path(draft) + "/approval",
    fields: { note: "核定" }, body: { note: "核定" },
    receipt: { ...draft, version: 2, state: "fieldwork", approval: plan.approval, allowed_actions: [] } },
  { label: "新增底稿", row: { ...plan, workpapers: [], allowed_actions: ["create_audit_workpaper"] },
    route: path(plan) + "/workpapers", status: 201, body: paperBody,
    fields: { title: paper.title, procedure: paper.procedure, conclusion: paper.conclusion, sample: sample.id },
    receipt: { ...plan, version: 8 } },
  { label: "指派分級缺失", row: assignPlan, route: path(plan) + "/findings", status: 201, body: findingBody,
    fields: { title: finding.title, description: finding.description, severity: finding.severity, due: finding.due_on },
    list: { ...workspace(assignPlan), owners: [{ id: assignment.owner_id, label: "合成承辦", responsible_unit: "finance" }] },
    receipt: { ...plan, version: 8, findings: [{ ...finding, state: "open", submissions: [] }], allowed_actions: [] } },
]) {
  test(command.label + " protects the same request after unmounting the workbench", async t => {
    const client = await mount(t, command);
    await submit(command);
    const first = client.post(command);
    first.accept();
    await first.lose("invalid JSON");
    await client.remount();
    assert.match(text(), /結果未知/);
    assert.equal(notice(), "");
    const field = command.fields.title ? "title" : "note";
    await submit(command, { ...command.fields, [field]: "修改過的內容" });
    client.idle();
    await submit(command);
    const retry = client.post(command);
    assert.deepEqual(retry.wire, first.wire);
    assert.equal(retry.accept(), true);
    await retry.receipt(true);
    await client.read(["/workspace", workspace(command.receipt)], [path(command.receipt), command.receipt]);
    assert.match(notice(), /已保存/);
    assert.doesNotMatch(text(), /結果未知/);
    assert.equal(client.effects.size, 1);
  });
}

test("newer plan cannot certify the old report without replay evidence", async t => {
  const client = await mount(t, board);
  await submit(board);
  const first = client.post(board);
  first.accept();
  await first.lose("invalid JSON");
  await client.reload({ ...plan, version: 13 });
  await submit(board);
  const retry = client.post(board);
  assert.deepEqual(retry.wire, first.wire);
  assert.equal(retry.accept(), true);
  await retry.reply(Response.json(reported, { status: 201 }));
  assert.equal(notice(), "");
  assert.match(text(), /計畫版本 13/);
  assert.match(text(), /結果未知/);
  assert.equal(client.effects.size, 1);
});

test("two assignments in one plan retain distinct requests without exposing evidence on remount", async t => {
  const command = cases[0];
  const client = await mount(t, command);
  await submit(command);
  const first = client.post(command);
  first.accept();
  await first.lose("transport");
  const other = { ...assignment, id: id(32), title: "另一項缺失", version: 8 };
  await client.reload(other);
  assert.doesNotMatch(text(), /結果未知/);
  assert.equal(button(command.label).form.elements.evidence.value, "");
  await submit(command);
  const second = client.post({ ...command, row: other, route: path(plan) + "/findings/" + other.id + "/remediation" });
  assert.notEqual(second.key, first.key);
  second.accept();
  await second.lose("invalid JSON");
  await client.reload(assignment);
  assert.match(text(), /結果未知/);
  assert.equal(button(command.label).form.elements.evidence.value, "");
  await submit(command);
  const retry = client.post(command);
  assert.deepEqual(retry.wire, first.wire);
  assert.equal(retry.accept(), true);
  await retry.lose("transport");
  assert.equal(client.effects.size, 2);
});

test("a buffered response without replay metadata cannot confirm a retry even on the same version", async t => {
  const client = await mount(t, board);
  await submit(board);
  const first = client.post(board);
  first.accept();
  await first.lose("transport");
  await client.reload(plan);
  await submit(board);
  const retry = client.post(board);
  assert.deepEqual(retry.wire, first.wire);
  assert.equal(retry.accept(), true);
  await retry.reply(Response.json(reported, { status: 201 }));
  client.idle();
  assert.match(text(), /結果未知/);
  assert.equal(notice(), "");
  assert.equal(client.effects.size, 1);
});

test("an explicit retry can be the first accepted request after transport failed before commit", async t => {
  const client = await mount(t, board);
  await submit(board);
  const first = client.post(board);
  await first.lose("transport");
  await client.reload(plan);
  assert.equal(client.effects.size, 0);
  await submit(board);
  const retry = client.post(board);
  assert.deepEqual(retry.wire, first.wire);
  assert.equal(retry.accept(), false);
  await retry.receipt(false);
  await client.read(["/workspace", workspace(reported)], [path(plan), reported]);
  assert.match(notice(), /已保存/);
  assert.doesNotMatch(text(), /結果未知/);
  assert.equal(client.effects.size, 1);
});
