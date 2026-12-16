import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

// Bundle the production UI-10 route in memory, same as ux5-case-recovery.test.mjs.
// Only the HTTP boundary is synthetic; nothing here reimplements AmlCaseScreen.
const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

function problem(status, detail = "合成錯誤") {
  return Response.json({ status, code: `HTTP_${status}`, detail, correlation_id: `ref-${status}`, retryable: status >= 500 },
    { status });
}

async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

// Unlike ux5-case-recovery.test.mjs, no screening/evidence candidate is
// provided by default: this file exercises evidence selection itself, so
// each test states exactly which restricted assets the case already carries.
function baseCase(id, overrides = {}) {
  return {
    id, tenant_id: "tenant-1", version: 3, created_at: "2026-12-10T00:00:00Z", updated_at: "2026-12-10T00:00:00Z",
    allowed_actions: ["add_aml_case_action"], customer_id: "customer-1", application_id: "application-1",
    screening_ids: ["screening-1"], state: "under_review", risk_level: "standard", assignee_id: "officer",
    restricted_evidence_ids: [], opened_at: "2026-12-10T00:00:00Z", next_review_due_at: null,
    policy_status: "TBD", evidence_previews: [], screenings: [], third_party_payments: [], actions: [],
    ...overrides,
  };
}

function screening(resultAssetId, overrides = {}) {
  return { id: `screening-${resultAssetId}`, provider: "合成篩檢", list_version: "list-v1", result: "possible_match",
    policy_version: "policy-v1", screened_at: "2026-12-10T00:00:00Z", result_asset_id: resultAssetId, ...overrides };
}

async function mount(t, respond, { caseId = "case-1", as = "officer" } = {}) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: `https://example.invalid/admin/?as=${as}#/aml/cases/${caseId}`,
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const officer = { key: "officer", roles: ["aml_officer"], label: "合成承辦", group: "合成",
    actor_id: "officer", authorization: "synthetic-officer" };
  const supervisor = { key: "supervisor", roles: ["aml_supervisor"], label: "合成主管", group: "合成",
    actor_id: "supervisor", authorization: "synthetic-supervisor" };
  const requests = [];
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M04", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [officer, supervisor] });
    const request = { url, method: init.method ?? "GET", headers: new Headers(init.headers), body: init.body, signal: init.signal };
    requests.push(request);
    return respond(request);
  };
  window.eval(script);
  const main = () => window.document.getElementById("main");
  await until(() => main()?.querySelector('a[href="#/aml/cases"]'));
  const find = selector => main().querySelector(selector);
  const button = label => [...main().querySelectorAll("button")].find(node =>
    typeof label === "string" ? node.textContent === label : label.test(node.textContent));
  const evidenceInputs = () => [...main().querySelectorAll(".m04-evidence-selection input")];
  const selectEvidence = (assetId) => {
    const target = assetId ? evidenceInputs().find(node => node.value === assetId) : evidenceInputs()[0];
    if (!target) throw new Error(`no evidence candidate available${assetId ? ` for ${assetId}` : ""}`);
    if (!target.checked) target.click();
  };
  const fillReason = (value) => {
    const field = find("input");
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, value);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
  };
  return {
    window, main, button, find, requests, fillReason, selectEvidence, evidenceInputs,
    text: () => main().textContent,
    posts: () => requests.filter(r => r.method === "POST" && (r.url.endsWith("/actions") || r.url.endsWith("/decision"))),
    assetPosts: () => requests.filter(r => r.url === "/internal/platform/world/assets"),
  };
}

test("an investigation form with no restricted evidence candidate blocks submission and sends no case command", async t => {
  const ui = await mount(t, req => req.method === "GET" ? Response.json(baseCase("case-1")) : problem(500));
  await until(() => ui.find("input"));
  assert.match(ui.text(), /目前沒有可引用的受限證據/);
  assert.equal(ui.evidenceInputs().length, 0);
  ui.fillReason("合成理由");
  assert.ok(ui.button("送出調查作業").disabled);
  ui.button("送出調查作業").click();
  await delay(20);
  assert.equal(ui.posts().length, 0, "no evidence selected must mean no case command");
  assert.equal(ui.assetPosts().length, 0, "the UI must never synthesize evidence on this path");
});

test("a decision form with no restricted evidence candidate blocks every decision button", async t => {
  const ui = await mount(t, req => req.method === "GET"
    ? Response.json(baseCase("case-1", { state: "escalated", allowed_actions: ["decide_aml_case"] })) : problem(500),
    { as: "supervisor" });
  await until(() => ui.find("input"));
  assert.match(ui.text(), /目前沒有可引用的受限證據/);
  ui.fillReason("合成核定理由");
  for (const label of ["退回補正", "核定解除", "核定限制"]) assert.ok(ui.button(label).disabled, label);
  ui.button("核定解除").click();
  await delay(20);
  assert.equal(ui.posts().length, 0);
  assert.equal(ui.assetPosts().length, 0);
});

test("explicitly selecting one of several candidates sends exactly that asset, never another existing one", async t => {
  const visible = baseCase("case-1", { screenings: [screening("evidence-a"), screening("evidence-b", { result: "edd_required" })] });
  const ui = await mount(t, req => req.method === "GET" ? Response.json(visible)
    : Response.json({ ...visible, version: 4, state: "under_review",
        actions: [{ id: "a1", actor_id: "officer", action: "record_investigation", reason_code: "合成理由",
          occurred_at: "2026-12-15T05:00:00Z", note_asset_id: JSON.parse(req.body).restricted_note_asset_id }],
        restricted_evidence_ids: [JSON.parse(req.body).restricted_note_asset_id] }));
  await until(() => ui.find("input"));
  assert.equal(ui.evidenceInputs().length, 2);
  ui.fillReason("合成理由");
  ui.selectEvidence("evidence-b");
  ui.button("送出調查作業").click();
  await until(() => ui.text().includes("作業已記錄"));
  assert.equal(ui.posts().length, 1);
  assert.equal(JSON.parse(ui.posts()[0].body).restricted_note_asset_id, "evidence-b");
  assert.equal(ui.assetPosts().length, 0);
});

test("a decision can explicitly cite multiple restricted evidence ids and sends exactly the selected set", async t => {
  const visible = baseCase("case-1", { state: "escalated", allowed_actions: ["decide_aml_case"],
    screenings: [screening("evidence-a"), screening("evidence-b", { result: "edd_required" })] });
  const ui = await mount(t, req => req.method === "GET" ? Response.json(visible)
    : Response.json({ id: "clearance-1", version: 2, tenant_id: "tenant-1", customer_id: "customer-1",
        application_id: "application-1", created_at: "2026-12-10T00:00:00Z", updated_at: "2026-12-10T00:00:00Z",
        allowed_actions: [], policy_version: "synthetic", decision: "approved", decided_at: null, expires_at: null }),
    { as: "supervisor" });
  await until(() => ui.find("input"));
  ui.fillReason("合成核定理由");
  ui.selectEvidence("evidence-a");
  ui.selectEvidence("evidence-b");
  assert.ok(!ui.button("核定解除").disabled);
  ui.button("核定解除").click();
  await until(() => ui.text().includes("作業已記錄"));
  assert.deepEqual(JSON.parse(ui.posts()[0].body).restricted_evidence_ids, ["evidence-a", "evidence-b"]);
});

test("confirming a newer version clears the stale evidence selection; the old asset cannot be resubmitted", async t => {
  let version = 3;
  const snapshot = v => baseCase("case-1", { version: v,
    screenings: [screening(v === 3 ? "evidence-old" : "evidence-new")] });
  let postCount = 0;
  const ui = await mount(t, req => {
    if (req.method === "GET") return Response.json(snapshot(version));
    postCount += 1;
    if (postCount === 1) return Response.json({ current_version: 6 }, { status: 412 });
    const body = JSON.parse(req.body);
    return Response.json({ ...snapshot(6), version: 7, actions: [{ id: "a1", actor_id: "officer",
      action: "record_investigation", reason_code: body.reason_code, occurred_at: "2026-12-15T05:00:00Z",
      note_asset_id: body.restricted_note_asset_id }], restricted_evidence_ids: [body.restricted_note_asset_id] });
  });
  await until(() => ui.find("input"));
  ui.fillReason("合成理由");
  ui.selectEvidence("evidence-old");
  ui.button("送出調查作業").click();
  await until(() => ui.button("重載並檢視差異"));
  version = 6;
  ui.button("重載並檢視差異").click();
  await until(() => ui.button("確認差異並使用新版"));
  ui.button("確認差異並使用新版").click();
  await until(() => ui.find("input"));
  assert.equal(ui.evidenceInputs().length, 1);
  assert.equal(ui.evidenceInputs()[0].value, "evidence-new");
  assert.equal(ui.evidenceInputs().filter(node => node.checked).length, 0, "the new form must start unselected");
  assert.ok(ui.button("送出調查作業").disabled, "the old selection must not silently carry over to the new version");
  ui.fillReason("合成新版理由");
  ui.selectEvidence("evidence-new");
  ui.button("送出調查作業").click();
  await until(() => ui.text().includes("作業已記錄"));
  assert.equal(JSON.parse(ui.posts().at(-1).body).restricted_note_asset_id, "evidence-new");
});

test("a 503 after an investigation submit keeps the result unknown; retry resends the exact originally selected evidence", async t => {
  const visible = baseCase("case-1", { screenings: [screening("evidence-a"), screening("evidence-b", { result: "edd_required" })] });
  let posts = 0;
  const ui = await mount(t, req => {
    if (req.method === "GET") return Response.json(visible);
    posts += 1;
    if (posts === 1) return problem(503);
    return Response.json({ ...visible, version: 4, actions: [{ id: "a1", actor_id: "officer",
      action: "record_investigation", reason_code: "合成理由", occurred_at: "2026-12-15T05:00:00Z",
      note_asset_id: "evidence-b" }], restricted_evidence_ids: ["evidence-b"] },
      { headers: { "Idempotency-Replayed": "true" } });
  });
  await until(() => ui.find("input"));
  ui.fillReason("合成理由");
  ui.selectEvidence("evidence-b");
  ui.button("送出調查作業").click();
  await until(() => /原請求待查|結果尚未確認/.test(ui.text()));
  assert.equal(ui.posts().length, 1);
  assert.equal(JSON.parse(ui.posts()[0].body).restricted_note_asset_id, "evidence-b");
  // Even though "evidence-a" is still a selectable candidate on screen, the
  // UI must not let a fresh selection replace the original unresolved intent.
  ui.button("重送原請求").click();
  await until(() => ui.text().includes("作業已記錄"));
  assert.equal(ui.posts().length, 2);
  assert.equal(JSON.parse(ui.posts()[1].body).restricted_note_asset_id, "evidence-b");
  assert.equal(ui.posts()[1].headers.get("Idempotency-Key"), ui.posts()[0].headers.get("Idempotency-Key"));
});

test("switching identity clears an unsent evidence selection; it is never carried into the other actor's command", async t => {
  const ui = await mount(t, req => req.method === "GET"
    ? Response.json(baseCase("case-1", { screenings: [screening("evidence-a")] })) : problem(500));
  await until(() => ui.find("input"));
  ui.fillReason("PRIVATE-REASON");
  ui.selectEvidence("evidence-a");
  assert.ok(!ui.button("送出調查作業").disabled);
  const select = ui.window.document.querySelector(".identity select");
  select.value = "supervisor";
  select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
  await until(() => !ui.find("input") || ui.find("input").value === "");
  assert.doesNotMatch(ui.text(), /PRIVATE-REASON/);
  assert.equal(ui.evidenceInputs().filter(node => node.checked).length, 0);
  assert.equal(ui.posts().length, 0);
});
