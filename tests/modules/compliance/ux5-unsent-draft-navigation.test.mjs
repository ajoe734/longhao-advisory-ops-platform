// Run after the admin build. The App, router, identity selector and native forms
// come from dist. Only HTTP is synthetic. No development server is needed.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { isReview, materialUrl, reviewOf } from "./ux5-usage-review-fixture.mjs";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");
const evidence = (id) => ({ asset_id: "asset-" + id, sha256: String(id).repeat(64), label: "合成附件" });
const revision = {
  revision: 1, revision_sha256: "a".repeat(64), state: "submitted", title: "合成素材",
  created_by: "maker", purpose: "event", audience: "members", channel: "event", source_ref: "event-1",
  content: "合成內文", content_evidence: evidence(0), service_scope: "existing_services", decisions: [],
  valid_from: "2025-01-01T00:00:00Z", valid_until: "2099-12-31T00:00:00Z",
};
async function until(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

const tenant = "10000000-0000-4000-8000-000000000001";
const revise = "revise_compliance_material";
const decide = "decide_compliance_material";
async function mount(t, action = revise) {
  const { window } = new JSDOM(html, {
    url: "https://example.invalid/admin/?as=operator#/compliance",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const identities = ["operator", "other"].map((key, i) => ({
    key, actor_id: "20000000-0000-4000-8000-00000000000" + i, group: "合成", label: key,
    authorization: "synthetic-" + key, roles: [action === revise ? "marketing" : "compliance_supervisor"],
  }));
  const state = action === revise ? "returned" : "submitted";
  const items = ["A", "B"].map(id => ({ id, title: "素材" + id, latest_revision: 1, state }));
  const rows = Object.fromEntries(items.map(({ id, title }) => [id, {
    id, version: 2, tenant_id: tenant, created_by: "maker", allowed_actions: [action],
    versions: [{ ...revision, state, title }], effective_revision: null, uses: [], metrics_by_source: [],
  }]));
  const reads = [], posts = [], uploads = [], prompts = [];
  const model = { rows, reads, posts, uploads, prompts, leave: true };
  window.confirm = message => { prompts.push(message); return model.leave; };
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    if (url === "/internal/platform/world/assets") {
      uploads.push(JSON.parse(init.body));
      return Response.json(evidence(1), { status: 201 });
    }
    if (init.method === "POST") {
      posts.push(JSON.parse(init.body));
      if (model.created) return Response.json(model.created, { status: 201 });
      return new Response(null, { status: 503 });
    }
    const actor = identities.find(row => row.authorization === init.headers.get("Authorization"));
    const route = materialUrl(url).replace("/api/v1/compliance/materials", "");
    if (isReview(url)) {
      const next = reviewOf(rows[route.slice(1)], route.slice(1));
      return typeof next === "number" ? new Response(null, { status: next }) : Response.json(next, { headers: { "X-Actor-Id": actor.actor_id, "X-Tenant-Id": tenant } });
    }
    reads.push([actor.key, route]);
    const result = route ? rows[route.slice(1)] : { items, next_cursor: null };
    if (typeof result === "number") return new Response(null, { status: result });
    return Response.json(result, { headers: { "X-Actor-Id": actor.actor_id, "X-Tenant-Id": tenant } });
  };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = id => [...window.document.querySelectorAll("button")].find(b => b.textContent.startsWith("素材" + id + " ·"));
  const field = name => find('.compliance-form [name="' + name + '"]');
  function edit(name, value) {
    const input = field(name);
    input.value = value;
    input.dispatchEvent(new window.Event(input.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  }
  async function open(id) {
    await until(() => button(id));
    button(id).click();
    await until(() => [...window.document.querySelectorAll("h3")].some(h => h.textContent === "素材" + id));
    find("details:has(form) summary")?.click();
  }
  await open("A");
  return Object.assign(model, { open, field, edit, find, button, window });
}

test("補正 A → B → A 保留同版文字，兩筆互不覆蓋", async t => {
  const ui = await mount(t);
  ui.edit("content", "  A 草稿\n");
  await ui.open("B");
  assert.equal(ui.field("content").value, revision.content);
  ui.edit("content", "B 草稿");
  await ui.open("A");
  assert.equal(ui.field("content").value, "  A 草稿\n");
  await ui.open("B");
  assert.equal(ui.field("content").value, "B 草稿");
  assert.equal(ui.prompts.length, 3);
  assert.deepEqual(ui.reads, ["", "/A", "/B", "/A", "/B"].map(route => ["operator", route]));
  assert.deepEqual([ui.posts, ui.uploads], [[], []]);
});

test("取消保留目前素材與全部輸入，確認只還原理由，手動送出才上傳", async t => {
  const ui = await mount(t, decide);
  ui.edit("reason", "覆核 A");
  ui.edit("decision", "approve");
  ui.edit("evidence", "原附件");
  ui.leave = false;
  ui.button("B").click();
  await delay(20);
  assert.equal(ui.button("A").getAttribute("aria-pressed"), "true");
  assert.deepEqual(["reason", "decision", "evidence"].map(k => ui.field(k).value), ["覆核 A", "approve", "原附件"]);
  assert.equal(ui.reads.length, 2);
  assert.match(ui.prompts[0], /未送出/);
  ui.leave = true;
  await ui.open("B");
  assert.equal(ui.field("reason").value, "");
  ui.edit("reason", "覆核 B");
  await ui.open("A");
  assert.deepEqual(["reason", "decision", "evidence"].map(k => ui.field(k).value), ["覆核 A", "return", ""]);
  assert.equal(ui.prompts.length, 3);
  assert.deepEqual([ui.reads.length, ui.posts.length, ui.uploads.length], [4, 0, 0]);
  ui.edit("evidence", "新證據");
  ui.edit("finding_0_location", "第 1 段");
  ui.edit("finding_0_comment", "合成要求");
  ui.field("reason").form.requestSubmit();
  await until(() => ui.find('[data-state="unknown"]'));
  assert.deepEqual([ui.posts.length, ui.uploads.length], [1, 1]);
  assert.equal(ui.posts[0].decision, "return");
  assert.equal(ui.posts[0].reason, "覆核 A");
  assert.equal(ui.posts[0].evidence_asset_id, "asset-1");
  await ui.open("B");
  await ui.open("A");
  assert.ok(ui.find('[data-state="unknown"]'));
  assert.equal(ui.field("reason").value, "");
  assert.deepEqual([ui.reads.length, ui.posts.length, ui.uploads.length], [6, 1, 1]);
});

test("只有決定或證據變動仍提示，清回預設值不提示", async t => {
  const ui = await mount(t, decide);
  ui.edit("decision", "approve");
  await ui.open("B");
  ui.edit("evidence", "證據");
  await ui.open("A");
  assert.equal(ui.field("decision").value, "return");
  ui.edit("reason", "暫填");
  ui.edit("reason", "");
  await ui.open("B");
  assert.equal(ui.field("evidence").value, "");
  assert.equal(ui.prompts.length, 2);
  assert.deepEqual([ui.reads.length, ui.posts.length, ui.uploads.length], [5, 0, 0]);
});

test("切換同角色登入身分再切回不沿用草稿", async t => {
  const ui = await mount(t);
  ui.edit("title", "敏感草稿");
  await ui.open("B");
  for (const key of ["other", "operator"]) {
    const select = ui.find(".identity select");
    select.value = key;
    select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
    await until(() => ui.reads.at(-1)[0] === key && ui.button("A"));
    await ui.open("A");
    assert.equal(ui.field("title").value, "素材A");
  }
  assert.deepEqual([ui.reads.length, ui.posts.length, ui.uploads.length], [7, 0, 0]);
});

for (const [name, change] of [
  ["aggregate 版本前進", row => row.version++],
  ["同版摘要改變", row => row.versions[0].revision_sha256 = "b".repeat(64)],
  ["建立者改變", row => row.created_by = "other"],
]) {
  test(name + "不套用舊文字", async t => {
    const ui = await mount(t);
    ui.edit("source_ref", "敏感來源");
    await ui.open("B");
    change(ui.rows.A);
    await ui.open("A");
    assert.equal(ui.field("source_ref").value, revision.source_ref);
    assert.deepEqual([ui.reads.length, ui.posts.length, ui.uploads.length], [4, 0, 0]);
  });
}

test("撤回操作權限立即移除草稿，再授權同版本也不回填", async t => {
  const ui = await mount(t, decide);
  ui.edit("reason", "敏感理由");
  await ui.open("B");
  ui.rows.A.allowed_actions = [];
  await ui.open("A");
  assert.equal(ui.field("reason"), null);
  await ui.open("B");
  ui.rows.A.allowed_actions = [decide];
  await ui.open("A");
  assert.equal(ui.field("reason").value, "");
  assert.deepEqual([ui.reads.length, ui.posts.length, ui.uploads.length], [6, 0, 0]);
});

test("403 清除整個登入身分的暫存，重新載入後不復現", async t => {
  const ui = await mount(t);
  ui.edit("title", "敏感草稿");
  await ui.open("B");
  ui.rows.B = 403;
  const reload = () => [...ui.window.document.querySelectorAll("button")].find(b => b.textContent === "重新載入").click();
  reload();
  await until(() => ui.find('[data-state="denied"]'));
  assert.equal(ui.field("title"), null);
  reload();
  await ui.open("A");
  assert.equal(ui.field("title").value, "素材A");
  assert.deepEqual([ui.reads.length, ui.posts.length, ui.uploads.length], [7, 0, 0]);
});

test("同素材覆核與撤回的理由分開暫存，兩份證據均不回填", async t => {
  const ui = await mount(t, decide);
  const row = ui.rows.B;
  row.effective_revision = 1;
  row.allowed_actions.push("withdraw_compliance_material");
  row.versions = [
    { ...row.versions[0], state: "approved" },
    { ...row.versions[0], revision: 2, revision_sha256: "b".repeat(64) },
  ];
  const inputs = name => [...ui.window.document.querySelectorAll('.compliance-form [name="' + name + '"]')];
  await ui.open("B");
  inputs("reason")[0].value = "覆核 v2";
  inputs("reason")[1].value = "撤回 v1";
  inputs("evidence").forEach(el => el.value = "證據");
  await ui.open("A");
  await ui.open("B");
  assert.deepEqual(inputs("reason").map(el => el.value), ["覆核 v2", "撤回 v1"]);
  assert.deepEqual(inputs("evidence").map(el => el.value), ["", ""]);
  assert.equal(ui.prompts.length, 1);
  assert.deepEqual([ui.reads.length, ui.posts.length, ui.uploads.length], [5, 0, 0]);
});

test("重新載入可取消，確認後保留空字串，改回原值清除暫存", async t => {
  const ui = await mount(t);
  ui.edit("title", "");
  const reload = [...ui.window.document.querySelectorAll("button")].find(b => b.textContent === "重新載入");
  ui.leave = false;
  reload.click();
  await delay(20);
  assert.equal(ui.field("title").value, "");
  assert.equal(ui.reads.length, 2);
  ui.leave = true;
  reload.click();
  await until(() => ui.reads.length === 4 && ui.field("title"));
  assert.equal(ui.field("title").value, "");
  ui.edit("title", "素材A");
  await ui.open("B");
  await ui.open("A");
  assert.equal(ui.field("title").value, "素材A");
  assert.equal(ui.prompts.length, 2);
  assert.deepEqual([ui.reads.length, ui.posts.length, ui.uploads.length], [6, 0, 0]);
});

test("新增成功後取消自動切換，留在原補正版且不重送", async t => {
  const ui = await mount(t);
  ui.edit("content", "留在 A");
  const creator = "20000000-0000-4000-8000-000000000000";
  const first = { ...revision, title: "新增 C", state: "draft", created_by: creator, content_evidence: evidence(1),
    valid_from: "2025-12-31T16:00:00.000Z", valid_until: "2099-12-30T16:00:00.000Z" };
  ui.created = { ...ui.rows.A, id: "C", created_by: creator, version: 1, versions: [first] };
  const button = label => [...ui.window.document.querySelectorAll("button")].find(b => b.textContent === label);
  button("新增素材").click();
  await until(() => button("建立素材草稿"));
  const form = button("建立素材草稿").form;
  for (const name of ["title", "purpose", "audience", "channel", "service_scope", "source_ref", "content"]) {
    form.elements.namedItem(name).value = first[name];
  }
  form.elements.namedItem("valid_from").value = "2026-01-01T00:00";
  form.elements.namedItem("valid_until").value = "2099-12-31T00:00";
  ui.leave = false;
  form.requestSubmit();
  await until(() => ui.prompts.length === 1 && ui.reads.length >= 3 && button("新增素材"));
  assert.equal(ui.button("A").getAttribute("aria-pressed"), "true");
  assert.equal(ui.field("content").value, "留在 A");
  assert.deepEqual(ui.reads.map(([, route]) => route), ["", "/A", ""]);
  assert.deepEqual([ui.posts.length, ui.uploads.length], [1, 1]);
});

test("使用紀錄保留位置並清空證據，返回時不觸發上傳", async t => {
  const ui = await mount(t);
  const row = ui.rows.B;
  row.effective_revision = 1;
  row.versions[0].state = "approved";
  row.approval_period = "in_period";
  row.allowed_actions = ["record_compliance_material_use"];
  await ui.open("B");
  ui.edit("placement", "活動 B");
  ui.edit("evidence", "現場證據");
  await ui.open("A");
  await ui.open("B");
  assert.equal(ui.field("placement").value, "活動 B");
  assert.equal(ui.field("evidence").value, "");
  assert.equal(ui.prompts.length, 1);
  assert.deepEqual([ui.reads.length, ui.posts.length, ui.uploads.length], [5, 0, 0]);
});
