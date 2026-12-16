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
const actor = { key: "checker", actor_id: "checker", group: "合成", label: "合成主管",
  roles: ["compliance_supervisor"], authorization: "synthetic-checker" };
const scope = "model_signal_subscription";
const otherScope = "dedicated_member_portfolio";
const evidence = id => ({ asset_id: "asset-" + id, sha256: String(id).repeat(64), label: "合成附件" });

function version(revision, state) {
  const at = `2026-12-0${revision}T10:00:00Z`;
  const approved = state === "approved" || state === "superseded";
  return {
    service_scope: scope, document: "contract", revision, state, revision_sha256: String(revision).repeat(64),
    created_at: `2026-12-0${revision}T09:00:00Z`, created_by: "maker", effective_at: approved ? at : null,
    change_summary: `合成契約修訂第${revision}版`, applicability: "合成訂閱", system_impact: "過渡安排",
    document_evidence: evidence(revision), training_evidence: evidence(revision + 3),
    filing_note: "合成送件", filing_receipt: evidence(revision + 6),
    decision: state === "submitted" ? null : {
      decision: approved ? "approve" : "return", at, actor_id: actor.actor_id,
      reason: approved ? "已核對合成條文" : "請補舊約過渡安排", evidence: evidence(approved ? "a" : "b"),
    },
  };
}

function board(number, versions, actions = []) {
  return {
    version: number, allowed_actions: actions,
    lines: [{ service_scope: scope, document: "contract", baseline_source: "合成基準", gap: "待確認",
      responsible_role: "contract_supervisor", company_status: "TBD", versions }],
    service_gates: { items: [scope, otherScope].map(service_scope => ({
      service_scope, company_status: "TBD", customer_display_allowed: false, service_activation_allowed: false,
    })) },
  };
}

async function until(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, initial) {
  const { window } = new JSDOM(html, {
    url: "https://example.invalid/admin/?as=checker#/compliance",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  const writes = [];
  let response = initial;
  let reads = 0;
  t.after(() => {
    window.close();
    assert.deepEqual(writes, [], "檢視與重讀不得上傳或送出命令");
  });
  window.fetch = async (url, init = {}) => {
    if (init.method && init.method !== "GET") {
      writes.push([init.method, url]);
      return new Response(null, { status: 405 });
    }
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor] });
    if (init.headers.get("Authorization") !== actor.authorization) return new Response(null, { status: 403 });
    if (url === "/api/v1/compliance/materials") return Response.json({ items: [], next_cursor: null });
    if (url === "/api/v1/compliance/policies") {
      reads++;
      return response instanceof Response ? response : Response.json(response);
    }
    return new Response(null, { status: 404 });
  };
  window.eval(script);
  const find = selector => window.document.querySelector(".compliance-workspace " + selector);
  const button = label => [...find("nav").parentElement.querySelectorAll("button")].find(b => b.textContent === label);
  const summary = () => find("details > summary");
  await until(() => find(".panel")?.textContent.includes("尚無素材"));
  button("制度版本").click();
  await until(summary);
  return { find, button, summary, async reload(next) {
    response = next;
    const count = reads;
    button("重新載入").click();
    await until(() => reads > count && !find('[data-state="loading"]'));
    assert.equal(reads, count + 1);
  } };
}

const first = version(1, "approved");
const pending = version(2, "submitted");
const returned = version(2, "returned");
const decide = ["decide_compliance_policy"];

function summaryRows(summary) {
  const rows = [...summary.querySelectorAll(":scope > span")].map(row => row.textContent);
  assert.equal(rows.length, 2, summary.textContent);
  assert.match(rows[0], /^現行合成適用版/);
  assert.match(rows[1], /^最新改版/);
  return rows;
}

function checkVersion(text, row, status) {
  assert.ok(text.includes(`v${row.revision} · ${status}`), text);
  assert.ok(text.includes(row.change_summary), text);
  assert.ok(text.includes(row.revision_sha256), text);
  assert.ok(text.includes(row.effective_at ?? "尚未生效"), text);
}

for (const [next, status] of [[pending, "待法遵覆核"], [returned, "退回補正"]]) {
  test(`closed contract summary keeps v1 applicable alongside v2 ${next.state}`, async t => {
    const submitted = next === pending;
    const ui = await mount(t, board(submitted ? 4 : 5, [first, next], submitted ? decide : []));
    const summary = ui.summary();
    assert.equal(summary.parentElement.open, false);
    assert.match(summary.textContent, /服務契約.*公司核定 TBD/);
    const [current, revision] = summaryRows(summary);
    checkVersion(current, first, "合成核准");
    checkVersion(revision, next, status);
    assert.ok(!current.includes(next.change_summary) && !revision.includes(first.effective_at));
    assert.match(ui.find(".panel").textContent, /公司核定 TBD · 對客顯示 關閉 · 服務啟用 關閉/);
    summary.click();
    assert.ok(summary.parentElement.open);
    assert.equal(summary.parentElement.querySelectorAll("form").length, submitted ? 1 : 0);
    if (submitted) assert.ok(ui.button("提交制度覆核"));
    else assert.match(summary.parentElement.textContent, /請補舊約過渡安排/);
  });
}
