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
      reason: approved ? "已核對合成條文" : "請補舊約過渡安排", evidence: evidence("abc"[revision - 1]),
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
      const result = await response;
      return result instanceof Response ? result : Response.json(result);
    }
    return new Response(null, { status: 404 });
  };
  window.eval(script);
  const find = selector => window.document.querySelector(".compliance-workspace " + selector);
  const button = label => [...window.document.querySelectorAll(".compliance-workspace button")]
    .find(b => b.textContent === label);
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

test("S18.3 F2 待生效版缺來源或任一影響，即使舊清單為空也只可另立新版", async t => {
  const waiting = { ...version(1, "pending_effective"), decision: first.decision };
  const view = (number, row) => ({
    ...board(number, [row], ["propose_compliance_policy", "activate_compliance_policy", "supplement_compliance_policy"]),
    owned_documents: ["contract"], open_items: [],
  });
  const ui = await mount(t, view(3, waiting));
  const activate = "查核前置並標為合成生效";
  assert.match(ui.find("details").textContent, /缺少變更來源，請另立新版/);
  assert.equal(ui.button(activate), undefined);
  assert.ok(ui.button("建立制度版本並送審"));
  await ui.reload(view(4, { ...waiting, ...assessment, impacts: assessment.impacts.slice(1) }));
  assert.match(ui.find("details").textContent, /六類影響尚未逐項確認，請另立新版/);
  assert.equal(ui.button(activate), undefined);
  await ui.reload(view(5, { ...waiting, ...assessment }));
  assert.ok(ui.button(activate));
});

test("S18.3 F2 核定須補過渡，明示不適用仍可核定留存理由", async t => {
  const ui = await mount(t, board(4, [first, { ...pending, ...assessment }], decide));
  const options = () => [...ui.find('[name="decision"]').options].map(item => item.value);
  assert.deepEqual(options(), ["return"]);
  assert.match(ui.find("details").textContent, /缺少過渡安排，請退回補正/);
  await ui.reload(board(5, [first, { ...pending, ...assessment,
    transition: { existing_contracts: "舊約沿用原版", in_flight_cases: "依送件時版本" } }], decide));
  assert.deepEqual(options(), ["return", "approve"]);
  await ui.reload(board(6, [first, { ...pending, applies: false, change_source: assessment.change_source }], decide));
  assert.deepEqual(options(), ["return", "approve"]);
});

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
  if (!row.effective_at) assert.ok(!text.includes(row.created_at), "建立時間不能當作生效時間");
}

test("no approval on the baseline, first submission or first return", async t => {
  const ui = await mount(t, board(1, []));
  const [empty, none] = summaryRows(ui.summary());
  assert.match(empty, /尚無核准版本/);
  assert.match(none, /待提出版本/);
  for (const [number, state, status] of [[2, "submitted", "待法遵覆核"], [3, "returned", "退回補正"]]) {
    const row = version(1, state);
    await ui.reload(board(number, [row], state === "submitted" ? decide : []));
    const [current, revision] = summaryRows(ui.summary());
    assert.equal(current, empty);
    checkVersion(revision, row, status);
  }
});

test("server approval moves v2 into the current row and keeps the original v1 evidence", async t => {
  const ui = await mount(t, board(3, [first]));
  const [current, none] = summaryRows(ui.summary());
  checkVersion(current, first, "合成核准");
  assert.match(none, /無進行中改版/);
  await ui.reload(board(4, [first, pending], decide));
  assert.equal(summaryRows(ui.summary())[0], current);
  assert.ok(ui.button("提交制度覆核"));

  const second = version(2, "approved");
  await ui.reload(board(5, [{ ...first, state: "superseded" }, second]));
  const [updated, revision] = summaryRows(ui.summary());
  checkVersion(updated, second, "合成核准");
  assert.ok(!updated.includes(first.revision_sha256));
  assert.equal(revision, none);
  assert.equal(ui.button("提交制度覆核"), undefined);
  const summary = ui.summary();
  summary.click();
  const [latest, original] = summary.parentElement.querySelectorAll(":scope > details");
  assert.match(latest.querySelector("summary").textContent, /v2 · 合成核准/);
  const label = original.querySelector("summary");
  assert.match(label.textContent, /v1 · 已被新版取代/);
  label.click();
  assert.ok(original.open);
  for (const field of [first.change_summary, first.effective_at, first.revision_sha256,
    first.document_evidence.asset_id, first.training_evidence.asset_id, first.filing_receipt.asset_id,
    first.decision.reason, first.decision.evidence.asset_id]) {
    assert.ok(original.textContent.includes(field), field);
  }
  assert.match(ui.find(".panel").textContent, /合成核准僅供演練/);
  assert.match(ui.find(".panel section p").textContent, /公司核定 TBD · 對客顯示 關閉 · 服務啟用 關閉/);
});

test("v3 replaces a returned proposal without reviving the v2 task in the summary", async t => {
  const third = version(3, "submitted");
  const ui = await mount(t, board(6, [first, returned, third], decide));
  const [current, revision] = summaryRows(ui.summary());
  checkVersion(current, first, "合成核准");
  checkVersion(revision, third, "待法遵覆核");
  assert.doesNotMatch(ui.summary().textContent, /退回補正/);
  const approved = version(3, "approved");
  await ui.reload(board(7, [{ ...first, state: "superseded" }, returned, approved]));
  const [updated, none] = summaryRows(ui.summary());
  checkVersion(updated, approved, "合成核准");
  assert.match(none, /無進行中改版/);
  assert.doesNotMatch(ui.summary().textContent, /退回補正/);
  assert.match(ui.find("details").textContent, /v2 · 退回補正.*請補舊約過渡安排/);
});

test("other documents and services have independent approvals and display permissions", async t => {
  const data = board(6, [first, pending], decide);
  const [contract] = data.lines;
  data.lines.push({ ...contract, document: "disclosure", versions: [] }, {
    ...contract, service_scope: otherScope, versions: [{
      ...first, service_scope: otherScope, change_summary: "另一服務的契約", revision_sha256: "e".repeat(64),
    }],
  });
  Object.assign(data.service_gates.items[1], { company_status: "approved", customer_display_allowed: true });
  const ui = await mount(t, data);
  const [model, portfolio] = ui.find(".panel").querySelectorAll(":scope > section");
  const [one, two] = model.querySelectorAll(":scope > details > summary");
  checkVersion(summaryRows(one)[0], first, "合成核准");
  assert.match(two.textContent, /對客揭露.*尚無核准版本/);
  assert.doesNotMatch(model.textContent, /另一服務的契約|已允許/);
  checkVersion(summaryRows(portfolio.querySelector("summary"))[0], data.lines[2].versions[0], "合成核准");
  assert.match(portfolio.textContent, /公司核定 已核定 · 對客顯示 已允許 · 服務啟用 關閉/);
  assert.doesNotMatch(portfolio.textContent, /合成契約修訂/);
  assert.equal(portfolio.querySelector("form"), null);
});

test("loading, failed and denied reads clear the old applicability until a fresh GET succeeds", async t => {
  const ui = await mount(t, board(4, [first, pending], decide));
  checkVersion(summaryRows(ui.summary())[0], first, "合成核准");
  const deferred = Promise.withResolvers();
  const reading = ui.reload(deferred.promise);
  await until(() => ui.find('[data-state="loading"]'));
  assert.equal(ui.summary(), null);
  deferred.resolve(new Response(null, { status: 503, headers: { "X-Correlation-Id": "policy-read" } }));
  await reading;
  assert.match(ui.find('[role="alert"]').textContent, /503.*policy-read/);
  assert.doesNotMatch(ui.find(".panel").textContent, /現行合成適用版|合成契約修訂|尚無核准版本/);
  assert.equal(ui.find("form"), null);
  await ui.reload({ ...board(5, []), lines: null });
  assert.match(ui.find('[role="alert"]').textContent, /無法取得原筆/);
  assert.equal(ui.summary(), null);
  await ui.reload(board(5, [first, returned]));
  const [current, revision] = summaryRows(ui.summary());
  checkVersion(current, first, "合成核准");
  checkVersion(revision, returned, "退回補正");
  await ui.reload(new Response(null, { status: 403 }));
  assert.ok(ui.find('[data-state="denied"]'));
  assert.equal(ui.summary(), null);
  assert.doesNotMatch(ui.find(".panel").textContent, /合成契約修訂|asset-/);
  await ui.reload(board(5, [first, returned]));
  await until(ui.summary);
  assert.equal(summaryRows(ui.summary())[0], current);
});

test("an inconsistent document cannot claim another approval or offer a decision", async t => {
  const ui = await mount(t, board(3, [first]));
  for (const malformed of [
    [{ ...first, service_scope: otherScope }, pending],
    [{ ...first, document: "disclosure" }, pending],
    [first, version(2, "approved")],
    null,
  ]) {
    await ui.reload(board(4, malformed, decide));
    const service = ui.find(".panel section");
    assert.doesNotMatch(service.textContent, /現行合成適用版|合成契約修訂|尚無核准版本/);
    assert.match(service.querySelector('[role="alert"]').textContent, /服務契約.*重新載入/);
    assert.equal(service.querySelector("form"), null);
  }
  await ui.reload(board(4, [first, pending], decide));
  checkVersion(summaryRows(ui.summary())[0], first, "合成核准");
  assert.ok(ui.button("提交制度覆核"));
});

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
