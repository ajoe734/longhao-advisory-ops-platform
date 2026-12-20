// Mount the built App and exercise its native disclosure controls. Only HTTP is synthetic.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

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
  const row = { document, service_scope, revision: 1, revision_sha256: "a".repeat(64), state,
    created_by: "maker", created_at: "2026-12-01T12:00:00Z", effective_at: null,
    change_summary: "原文", applicability: "適用", system_impact: "影響", filing_note: "待送",
    document_evidence: evidence(1), training_evidence: evidence(2), filing_receipt: null,
    decision: state === "submitted" ? null : { decision: "return", actor_id: "checker",
      reason: "補正", evidence: evidence(3), at: "2026-12-02T12:00:00Z" } };
  return { document, service_scope, baseline_source: "合成基準", gap: "待確認",
    responsible_role: "contract_supervisor", company_status: "TBD", versions: [row] };
}

async function mount(t) {
  const { window } = new JSDOM(html, { url: "https://example.invalid/admin/?as=checker#/compliance",
    runScripts: "outside-only", pretendToBeVisual: true });
  const identities = ["checker", "other"].map((key, i) => ({ key, label: key, group: "合成",
    actor_id: "20000000-0000-4000-8000-00000000000" + i, authorization: "synthetic-" + key,
    roles: ["compliance_supervisor", "compliance_reviewer"] }));
  const board = { version: 6, allowed_actions: [propose, decide],
    lines: [line("contract"), line("disclosure"), line("internal_control", scope, "submitted"), line("contract", otherScope)],
    service_gates: { items: [scope, otherScope].map(service_scope => ({ service_scope,
      company_status: "TBD", customer_display_allowed: false, service_activation_allowed: false })) } };
  const ui = { board, reads: 0, uploads: 0, commands: 0, prompts: 0, leave: true, status: 200 };
  t.after(() => {
    window.close();
    assert.deepEqual([ui.uploads, ui.commands], [0, 0]);
  });
  window.confirm = () => { ui.prompts++; return ui.leave; };
  window.fetch = async (url, init = {}) => {
    if (init.method && init.method !== "GET") {
      if (url === "/internal/platform/world/assets") ui.uploads++;
      else ui.commands++;
      return new Response(null, { status: 405 });
    }
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    const actor = identities.find(item => item.authorization === init.headers.get("Authorization"));
    const headers = { "X-Actor-Id": actor.actor_id, "X-Tenant-Id": tenant };
    if (url === "/api/v1/compliance/materials") return Response.json({ items: [], next_cursor: null }, { headers });
    if (url !== "/api/v1/compliance/policies") return new Response(null, { status: 404 });
    ui.reads++;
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
