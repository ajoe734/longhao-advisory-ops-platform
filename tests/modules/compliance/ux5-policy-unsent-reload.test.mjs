// Mount the built App and exercise its native disclosure controls. Only HTTP is synthetic.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { assessment } from "./ux5-policy-fixture.mjs";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");
const scope = "model_signal_subscription";
const otherScope = "dedicated_member_portfolio";
const evidence = id => ({ asset_id: "asset-" + id, sha256: String(id).repeat(64), label: "合成附件" });
async function until(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

const propose = "propose_compliance_policy";
const decide = "decide_compliance_policy";
const tenant = "10000000-0000-4000-8000-000000000001";
function line(document, service_scope = scope, state = "returned") {
  const row = { ...assessment, document, service_scope, revision: 1, revision_sha256: "a".repeat(64), state,
    created_by: "maker", created_at: "2026-12-01T12:00:00Z", effective_at: null,
    change_summary: "原文", applicability: "適用", system_impact: "影響", filing_note: "待送",
    document_evidence: evidence(1), training_evidence: evidence(2), filing_receipt: null,
    decision: state === "submitted" ? null : { decision: "return", actor_id: "checker",
      reason: "補正", evidence: evidence(3), at: "2026-12-02T12:00:00Z" } };
  return { document, service_scope, baseline_source: "合成基準", gap: "待確認",
    responsible_role: "contract_supervisor", company_status: "TBD", versions: [row] };
}

async function mount(t, projected = true, submission) {
  const { window } = new JSDOM(html, { url: "https://example.invalid/admin/?as=checker#/compliance",
    runScripts: "outside-only", pretendToBeVisual: true });
  const identities = ["checker", "other"].map((key, i) => ({ key, label: key, group: "合成",
    actor_id: "20000000-0000-4000-8000-00000000000" + i, authorization: "synthetic-" + key,
    roles: ["compliance_supervisor", "compliance_reviewer"] }));
  const board = { version: 6, allowed_actions: [propose, decide],
    owned_documents: ["contract", "disclosure", "internal_control"],
    lines: [line("contract"), line("disclosure"), line("internal_control", scope, "submitted"), line("contract", otherScope)],
    service_gates: { items: [scope, otherScope].map(service_scope => ({ service_scope,
      company_status: "TBD", customer_display_allowed: false, service_activation_allowed: false })) } };
  const ui = { board, reads: 0, uploads: 0, commands: 0, prompts: 0, leave: true, status: 200 };
  t.after(() => {
    window.close();
    assert.deepEqual([ui.uploads, ui.commands], submission ? [2, submission.wait ? 0 : 1] : [0, 0]);
  });
  window.confirm = () => { ui.prompts++; return ui.leave; };
  window.fetch = async (url, init = {}) => {
    if (init.method && init.method !== "GET") {
      if (url === "/internal/platform/world/assets") ui.uploads++;
      else ui.commands++;
      if (submission && url === "/internal/platform/world/assets") {
        const asset = evidence(ui.uploads);
        await submission.wait;
        return Response.json(asset, { status: 201 });
      }
      if (submission && url === "/api/v1/compliance/policies/versions") {
        ui.key = init.headers.get("Idempotency-Key");
        ui.body = JSON.parse(init.body);
        return new Response(null, { status: 503 });
      }
      return new Response(null, { status: 405 });
    }
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    const actor = identities.find(item => item.authorization === init.headers.get("Authorization"));
    const headers = projected ? { "X-Actor-Id": actor.actor_id, "X-Tenant-Id": ui.tenant ?? tenant } : {};
    if (url === "/api/v1/compliance/materials") return Response.json({ items: [], next_cursor: null }, { headers });
    if (url !== "/api/v1/compliance/policies") return new Response(null, { status: 404 });
    ui.reads++;
    if (ui.holdRead) await ui.holdRead;
    if (ui.status !== 200) return new Response(null, { status: ui.status });
    return Response.json(board, { headers });
  };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = label => [...window.document.querySelectorAll(".compliance-workspace button")]
    .find(b => b.textContent === label);
  const forms = () => window.document.querySelectorAll(".compliance-form");
  const field = (name, index = 0) => forms()[index]?.elements.namedItem(name);
  function edit(name, value, index) {
    const input = field(name, index);
    const details = input.closest("details");
    if (!details.open) details.querySelector("summary").click();
    assert.equal(input.matches(":disabled"), false);
    input.value = value;
    input.dispatchEvent(new window.Event(input.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  }
  async function open() {
    await until(() => find(".compliance-workspace .panel")?.textContent.includes("尚無素材"));
    button("制度版本").click();
    await until(() => field("summary"));
  }
  async function reload(count = 4) {
    const old = forms()[0], before = ui.reads;
    button("重新載入").click();
    await until(() => ui.reads === before + 1 && !old?.isConnected && forms().length === count);
  }
  await open();
  return Object.assign(ui, { window, find, field, edit, open, reload, button });
}

test("同版重新載入只還原提案及覆核文字", async t => {
  const ui = await mount(t);
  ui.edit("summary", "  修訂\n");
  ui.edit("applicability", "");
  ui.edit("impact", "新影響");
  ui.edit("filing_note", "新說明");
  for (const name of ["document", "training", "filing"]) ui.edit(name, "附件");
  ui.edit("reason", "需補件", 2);
  ui.edit("decision", "approve", 2);
  ui.edit("evidence", "覆核證據", 2);
  await ui.reload();
  assert.deepEqual([ui.field("summary").value, ui.field("reason", 2).value, ui.reads, ui.uploads, ui.commands],
    ["  修訂\n", "需補件", 2, 0, 0]);
  assert.equal(ui.prompts, 1);
  assert.deepEqual(["applicability", "impact", "filing_note", "document", "training", "filing"]
    .map(name => ui.field(name).value), ["", "新影響", "新說明", "", "", ""]);
  assert.equal(ui.field("decision", 2).value, "return");
  assert.equal(ui.field("evidence", 2).value, "");
});

test("取消保留所有控制項，沒有重查", async t => {
  const ui = await mount(t);
  ui.leave = false;
  ui.edit("summary", "草案");
  ui.edit("reason", "理由", 2);
  ui.edit("decision", "approve", 2);
  ui.edit("evidence", "附件", 2);
  ui.button("重新載入").click();
  await delay(30);
  assert.deepEqual([ui.prompts, ui.reads, ui.field("summary").value, ui.field("reason", 2).value,
    ui.field("decision", 2).value, ui.field("evidence", 2).value], [1, 1, "草案", "理由", "approve", "附件"]);
});

test("503 後重試同版恢復，無重複提示", async t => {
  const ui = await mount(t);
  ui.edit("summary", "保留");
  ui.edit("reason", "理由", 2);
  ui.status = 503;
  await ui.reload(0);
  await until(() => ui.find('.compliance-workspace [role="alert"]'));
  ui.status = 200;
  await ui.reload();
  assert.deepEqual([ui.field("summary").value, ui.field("reason", 2).value, ui.prompts, ui.reads],
    ["保留", "理由", 1, 3]);
});

test("同範圍兩文件及跨範圍同名文件重排後各自恢復，首版提案可清除", async t => {
  const ui = await mount(t);
  ui.board.lines[3].versions = [];
  await ui.reload();
  ui.edit("summary", "契約");
  ui.edit("summary", "揭露", 1);
  ui.edit("summary", "另一服務", 3);
  const lines = ui.board.lines;
  [lines[0], lines[1]] = [lines[1], lines[0]];
  await ui.reload();
  const summaries = () => [0, 1, 3].map(index => ui.field("summary", index).value);
  assert.deepEqual(summaries(), ["揭露", "契約", "另一服務"]);
  ui.edit("summary", "", 3);
  await ui.reload();
  assert.deepEqual(summaries(), ["揭露", "契約", ""]);
});

for (const [name, change] of [
  ["制度總版前進", board => board.version++],
  ["文件版前進", board => board.lines.forEach(line => line.versions[0].revision++)],
  ["文件摘要改變", board => board.lines.forEach(line => line.versions[0].revision_sha256 = "b".repeat(64))],
]) {
  test(name + "不恢復舊決定、證據及文字", async t => {
    const ui = await mount(t);
    ui.edit("summary", "舊提案");
    ui.edit("reason", "舊理由", 2);
    ui.edit("decision", "approve", 2);
    ui.edit("evidence", "舊附件", 2);
    change(ui.board);
    await ui.reload();
    assert.deepEqual([ui.field("summary").value, ui.field("reason", 2).value,
      ui.field("decision", 2).value, ui.field("evidence", 2).value], ["原文", "", "return", ""]);
  });
}

test("撤回覆核權限再授權不回填，仍可編輯的提案保留", async t => {
  const ui = await mount(t);
  ui.edit("summary", "保留");
  ui.edit("reason", "不得保留", 2);
  ui.board.allowed_actions = [propose];
  await ui.reload(3);
  assert.equal(ui.find('.compliance-form [name="reason"]'), null);
  ui.board.allowed_actions.push(decide);
  await ui.reload();
  assert.deepEqual([ui.field("summary").value, ui.field("reason", 2).value], ["保留", ""]);
});

test("403 後重新授權不回填", async t => {
  const ui = await mount(t);
  ui.edit("summary", "敏感");
  ui.status = 403;
  await ui.reload(0);
  await until(() => ui.find('[data-state="denied"]'));
  ui.status = 200;
  await ui.reload();
  assert.equal(ui.field("summary").value, "原文");
});

test("切換同角色帳號再切回不復現", async t => {
  const ui = await mount(t);
  ui.edit("summary", "敏感");
  ui.edit("reason", "敏感", 2);
  await ui.reload();
  assert.equal(ui.field("summary").value, "敏感");
  for (const key of ["other", "checker"]) {
    const select = ui.find(".identity select");
    select.value = key;
    select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
    await ui.open();
    assert.deepEqual([ui.field("summary").value, ui.field("reason", 2).value], ["原文", ""]);
  }
  assert.equal(ui.reads, 4);
});

test("僅改核准選項或附件也提示，確認重查後不回填", async t => {
  const ui = await mount(t);
  ui.edit("decision", "approve", 2);
  await ui.reload();
  assert.equal(ui.field("decision", 2).value, "return");
  ui.edit("training", "證據");
  await ui.reload();
  assert.equal(ui.field("training").value, "");
  await ui.reload();
  assert.deepEqual([ui.prompts, ui.reads], [2, 4]);
});

test("缺少伺服器身分投影時提示但不恢復", async t => {
  const ui = await mount(t, false);
  ui.edit("summary", "敏感");
  await ui.reload();
  assert.deepEqual([ui.prompts, ui.field("summary").value], [1, "原文"]);
});

test("同一登入的租戶標頭改變時拒絕，回到原租戶也不恢復", async t => {
  const ui = await mount(t);
  ui.edit("summary", "敏感");
  ui.tenant = "10000000-0000-4000-8000-000000000002";
  await ui.reload(0);
  await until(() => ui.find('[data-state="denied"]'));
  ui.tenant = tenant;
  await ui.reload();
  assert.equal(ui.field("summary").value, "原文");
});

for (const pending of [false, true]) {
  for (const cancel of [true, false]) {
    test(`揭露送審${pending ? "上傳中" : "結果未知"}，${cancel ? "取消" : "確認"}重新載入保留契約草稿`, async t => {
      const uploads = Promise.withResolvers();
      const ui = await mount(t, true, { wait: pending ? uploads.promise : undefined });
      ui.edit("summary", "契約草稿");
      ui.edit("document", "契約附件");
      ui.edit("summary", "揭露送審", 1);
      ui.edit("document", "揭露文件", 1);
      ui.edit("training", "揭露訓練", 1);
      ui.field("summary", 1).form.querySelector("button").click();
      const showsKey = () => ui.key && ui.find(".compliance-workspace").textContent.includes(ui.key);
      await until(() => ui.uploads === 2 && (pending ? ui.field("summary").matches(":disabled") : showsKey()));
      if (!pending) assert.equal(ui.body.document, "disclosure");
      const key = ui.key;
      if (cancel) {
        ui.leave = false;
        ui.button("重新載入").click();
        await delay(30);
      } else {
        await ui.reload();
      }
      assert.deepEqual([ui.prompts, ui.reads, ui.field("summary").value, ui.field("document").value,
        ui.field("summary", 1).value, ui.field("document", 1).value, ui.field("training", 1).value],
        [1, cancel ? 1 : 2, "契約草稿", cancel ? "契約附件" : "",
          cancel ? "揭露送審" : "原文", cancel ? "揭露文件" : "", cancel ? "揭露訓練" : ""]);
      assert.equal(ui.field("summary", 1).matches(":disabled"), true);
      if (!pending) {
        assert.equal(ui.key, key);
        assert.ok(showsKey());
      } else if (!cancel) {
        uploads.resolve();
        await until(() => !ui.field("summary").matches(":disabled"));
        assert.equal(ui.field("summary").value, "契約草稿");
      }
    });
  }
}

test("契約重讀尚未回應時揭露上傳完成，仍顯示同版草稿且不送命令", async t => {
  const uploads = Promise.withResolvers();
  const read = Promise.withResolvers();
  const ui = await mount(t, true, { wait: uploads.promise });
  ui.edit("summary", "契約草稿");
  ui.edit("summary", "揭露送審", 1);
  ui.edit("document", "文件", 1);
  ui.edit("training", "訓練", 1);
  ui.field("summary", 1).form.querySelector("button").click();
  await until(() => ui.uploads === 2);
  ui.holdRead = read.promise;
  ui.button("重新載入").click();
  await until(() => ui.reads === 2 && !ui.field("summary"));
  uploads.resolve();
  await until(() => !ui.find(".compliance-workspace").textContent.includes("處理中…請勿重複送出"));
  read.resolve();
  await until(() => ui.field("summary"));
  assert.deepEqual([ui.reads, ui.prompts, ui.field("summary").value, ui.field("summary", 1).value],
    [2, 1, "契約草稿", "原文"]);
});
