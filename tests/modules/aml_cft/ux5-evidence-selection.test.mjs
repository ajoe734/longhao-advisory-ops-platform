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
  const results = (overrides.screenings ?? []).map(row => row.result_asset_id).filter(Boolean);
  return {
    id, tenant_id: "tenant-1", version: 3, created_at: "2026-12-10T00:00:00Z", updated_at: "2026-12-10T00:00:00Z",
    allowed_actions: ["add_aml_case_action"], customer_id: "customer-1", application_id: "application-1",
    screening_ids: (overrides.screenings ?? []).map(row => row.id), state: "under_review", risk_level: "standard", assignee_id: "officer",
    restricted_evidence_ids: results, opened_at: "2026-12-10T00:00:00Z", next_review_due_at: null,
    policy_status: "TBD", evidence_previews: results.map(asset_id => ({ asset_id, text: `合成預覽 ${asset_id}` })),
    screenings: [], third_party_payments: [], actions: [],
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
  t.after(() => assert.equal(requests.filter(r => r.url.startsWith("/internal/platform/world/assets")).length, 0));
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M04", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [officer, supervisor] });
    const request = { url, method: init.method ?? "GET", headers: new Headers(init.headers), body: init.body, signal: init.signal };
    requests.push(request);
    return respond(request);
  };
  window.confirm = () => true;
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
  // A supervisor names the returned items, the restricted services and the release conditions.
  // Each decision sends only its own fields.
  const fillDecision = () => {
    main().querySelectorAll(".m04-choices").forEach(group => {
      if (!group.querySelector("input:checked")) group.querySelector("input").click();
    });
    const field = find("textarea");
    if (!field) return;
    Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value").set.call(field, "合成解除條件");
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
  };
  const fillReason = (value) => {
    const field = find("input");
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, value);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
    fillDecision();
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
  assert.ok(ui.button("送出調查作業").disabled);
  assert.ok(ui.evidenceInputs().every(input => !input.checked));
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
  assert.ok(ui.button("送出調查作業").disabled);
  assert.ok(ui.evidenceInputs().every(input => !input.checked));
  ui.selectEvidence("evidence-b");
  ui.button("送出調查作業").click();
  await until(() => /原請求待查|結果尚未確認/.test(ui.text()));
  assert.equal(ui.posts().length, 1);
  assert.equal(JSON.parse(ui.posts()[0].body).restricted_note_asset_id, "evidence-b");
  assert.ok(!ui.button("重送原請求"), "look up the case first");
  ui.button("查原案件").click();
  await until(() => ui.button("重送原請求"));
  assert.ok(ui.evidenceInputs().every(input => input.matches(":disabled")));
  ui.button("重送原請求").click();
  await until(() => ui.text().includes("作業已記錄"));
  assert.equal(ui.posts().length, 2);
  assert.equal(JSON.parse(ui.posts()[1].body).restricted_note_asset_id, "evidence-b");
  assertOriginal(ui);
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

function assertOriginal(ui) {
  const [initial, replay] = ui.posts();
  assert.equal(ui.posts().length, 2);
  assert.ok(initial.headers.get("Idempotency-Key"));
  assert.equal(initial.headers.get("If-Match"), '"3"');
  for (const key of ["Idempotency-Key", "If-Match", "Authorization"]) {
    assert.equal(replay.headers.get(key), initial.headers.get(key));
  }
  assert.equal(replay.url, initial.url);
  assert.equal(replay.body, initial.body);
}

function decisionCase(overrides = {}) {
  return baseCase("case-1", {
    state: "escalated", allowed_actions: ["decide_aml_case"],
    screenings: [screening("unused"), screening("first"), screening("second")], ...overrides,
  });
}

async function unknownDecision(t, nextRead) {
  const ui = await mount(t, req => {
    if (req.method === "POST") return problem(503);
    return nextRead();
  }, { as: "supervisor" });
  await until(() => ui.button("核定解除"));
  ui.fillReason("synthetic_multi");
  assert.ok(ui.button("核定解除").disabled);
  ui.selectEvidence("second");
  ui.selectEvidence("first");
  ui.button("核定解除").click();
  await until(() => ui.button("查原案件"));
  assert.deepEqual(JSON.parse(ui.posts()[0].body), { decision: "approve", risk_level: "standard",
    reason_code: "synthetic_multi", restricted_evidence_ids: ["second", "first"] });
  return ui;
}

test("only cited references with restricted previews are selectable, even for screening and action history", async t => {
  const item = decisionCase({
    screenings: [screening("unavailable"), screening("available")],
    actions: ["no-preview", "note"].map(note_asset_id => ({ id: note_asset_id, actor_id: "officer",
      action: "record_investigation", reason_code: "synthetic", occurred_at: "2026-12-10T00:00:00Z", note_asset_id })),
    restricted_evidence_ids: ["unavailable", "available", "no-preview", "note", "cited", "empty"],
    evidence_previews: ["note", "available", "cited", "orphan", "empty"].map(asset_id =>
      ({ asset_id, text: asset_id === "empty" ? " " : "synthetic" })),
  });
  const ui = await mount(t, req => req.method === "GET" ? Response.json(item) : problem(422), { as: "supervisor" });
  await until(() => ui.button("核定解除"));
  assert.deepEqual(ui.evidenceInputs().map(input => input.value), ["available", "note", "cited"]);
  for (const [index, source] of ["篩檢結果", "先前處理紀錄", "已引用受限證據"].entries()) {
    const input = ui.evidenceInputs()[index];
    assert.ok(input.labels[0].textContent.includes(source));
    assert.ok(input.labels[0].textContent.includes(input.value));
  }
  ui.fillReason("synthetic");
  ui.selectEvidence("note");
  ui.button("退回補正").click();
  await until(() => ui.posts().length);
  assert.deepEqual(JSON.parse(ui.posts()[0].body).restricted_evidence_ids, ["note"]);
});

test("decision selection respects the 50-reference contract without silently truncating the command", async t => {
  const item = decisionCase({ screenings: Array.from({ length: 51 }, (_, i) => screening("proof-" + i)) });
  const ui = await mount(t, req => req.method === "GET" ? Response.json(item) : problem(422), { as: "supervisor" });
  await until(() => ui.button("核定限制"));
  ui.fillReason("synthetic");
  const inputs = ui.evidenceInputs();
  for (const node of inputs.slice(0, 50)) node.click();
  assert.ok(inputs[50].disabled);
  assert.ok(!inputs[0].disabled);
  inputs[0].click();
  inputs[50].click();
  ui.button("核定限制").click();
  await until(() => ui.posts().length);
  assert.deepEqual(JSON.parse(ui.posts()[0].body).restricted_evidence_ids, inputs.slice(1).map(node => node.value));
});

for (const change of ["withdrawn preview", "revoked permission"]) {
  test(`same-version ${change} clears selection and blocks replay through a failed read until reauthorized`, async t => {
    let current = decisionCase();
    const ui = await unknownDecision(t, () => current ? Response.json(current) : problem(503));
    current = change === "withdrawn preview"
      ? decisionCase({ evidence_previews: current.evidence_previews.filter(row => row.asset_id !== "second") })
      : decisionCase({ allowed_actions: [] });
    ui.button("查原案件").click();
    await until(() => ui.evidenceInputs().length !== 3 && ui.button("查原案件"));
    assert.ok(!ui.button("重送原請求"));
    assert.ok(ui.evidenceInputs().every(node => !node.checked && node.matches(":disabled")));
    assert.ok(!ui.find('[value="second"]'));
    current = null;
    ui.button("查原案件").click();
    await until(() => ui.text().includes("重讀案件失敗"));
    assert.ok(!ui.button("重送原請求"));
    current = decisionCase({ version: 5, risk_level: "high" });
    ui.button("查原案件").click();
    await until(() => ui.button("重送原請求"));
    assert.equal(ui.posts().length, 1);
    assert.ok(ui.evidenceInputs().every(node => !node.checked && node.matches(":disabled")));
    ui.button("重送原請求").click();
    await until(() => ui.posts().length === 2);
    assertOriginal(ui);
  });
}

for (const field of ["tenant_id", "application_id", "customer_id"]) {
  test(`same case ID with a different ${field} cannot display evidence or recover the original command`, async t => {
    let current = decisionCase();
    const ui = await unknownDecision(t, () => Response.json(current));
    current = decisionCase({ [field]: "other", screenings: [screening("foreign-proof")] });
    ui.button("查原案件").click();
    await until(() => /無權限|foreign-proof/.test(ui.text()));
    assert.match(ui.text(), /無權限/);
    assert.doesNotMatch(ui.text(), /foreign-proof|first|second|查原案件|重送原請求/);
    assert.equal(ui.evidenceInputs().length, 0);
    assert.equal(ui.posts().length, 1);
  });
}

test("a late lookup cannot restore a supervisor's evidence or retry after switching identity on the same case", async t => {
  const late = Promise.withResolvers();
  let reads = 0;
  const ui = await unknownDecision(t, () => {
    if (++reads === 1) return Response.json(decisionCase());
    if (reads === 2) return late.promise;
    return Response.json(baseCase("case-1", { screenings: [screening("officer-proof")] }));
  });
  ui.button("查原案件").click();
  await until(() => reads === 2);
  const select = ui.window.document.querySelector(".identity select");
  select.value = "officer";
  select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
  await until(() => ui.button("送出調查作業") && reads === 3);
  late.resolve(Response.json(decisionCase({ version: 99, screenings: [screening("late-proof")] })));
  await delay(30);
  assert.doesNotMatch(ui.text(), /late-proof|first|second|查原案件|重送原請求|版本 99/);
  assert.equal(ui.find("input").value, "");
  assert.deepEqual(ui.evidenceInputs().map(node => [node.value, node.checked]), [["officer-proof", false]]);
  assert.equal(ui.posts().length, 1);
  ui.fillReason("synthetic_officer");
  ui.selectEvidence("officer-proof");
  ui.button("送出調查作業").click();
  await until(() => ui.posts().length === 2);
  assert.equal(JSON.parse(ui.posts()[1].body).restricted_note_asset_id, "officer-proof");
  for (const key of ["Idempotency-Key", "Authorization"]) {
    assert.notEqual(ui.posts()[1].headers.get(key), ui.posts()[0].headers.get(key));
  }
});

test("a new investigation purpose requires reselection and a rejected note requires a new case read", async t => {
  let item = baseCase("case-1", { screenings: [screening("gone")] });
  const ui = await mount(t, req => req.method === "GET" ? Response.json(item)
    : Response.json({ status: 422, code: "evidence_not_found", retryable: false }, { status: 422 }));
  await until(() => ui.find("input"));
  ui.fillReason("synthetic_note");
  ui.selectEvidence("gone");
  const action = ui.find("select");
  action.value = "request_edd";
  action.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
  await until(() => ui.button("送出調查作業").disabled);
  assert.ok(!ui.evidenceInputs()[0].checked);
  ui.find("form").requestSubmit();
  assert.equal(ui.posts().length, 0);
  ui.selectEvidence("gone");
  ui.button("送出調查作業").click();
  await until(() => ui.button("重新載入"));
  assert.equal(ui.evidenceInputs().length, 0);
  assert.ok(!ui.button("重送原請求"));
  item = baseCase("case-1", { screenings: [screening("replacement")] });
  ui.button("重新載入").click();
  await until(() => ui.find("input"));
  assert.deepEqual(ui.evidenceInputs().map(node => [node.value, node.checked]), [["replacement", false]]);
  assert.equal(ui.posts().length, 1);
  assert.equal(JSON.parse(ui.posts()[0].body).action, "request_edd");
});

test("a multi-reference decision survives a route remount without showing old choices or changing its body", async t => {
  const back = Promise.withResolvers();
  let reads = 0;
  const ui = await unknownDecision(t, () => {
    if (++reads === 1) return Response.json(decisionCase());
    if (reads === 2) return Response.json(baseCase("case-2"));
    return back.promise;
  });
  ui.window.location.hash = "/aml/cases/case-2";
  await until(() => ui.text().includes("案件 case-2"));
  assert.doesNotMatch(ui.text(), /first|second|重送原請求|查原案件/);
  ui.window.location.hash = "/aml/cases/case-1";
  await until(() => reads === 3);
  assert.doesNotMatch(ui.text(), /first|second|重送原請求/);
  back.resolve(Response.json(decisionCase({ version: 6, risk_level: "high" })));
  await until(() => ui.button("重送原請求"));
  assert.equal(ui.posts().length, 1);
  assert.ok(ui.evidenceInputs().every(node => !node.checked && node.matches(":disabled")));
  ui.button("重送原請求").click();
  await until(() => ui.posts().length === 2);
  assertOriginal(ui);
});

test("an evidence rejection before receipt lookup blocks replay until evidence is available again", async t => {
  let writes = 0;
  let item = decisionCase();
  const ui = await mount(t, req => {
    if (req.method === "GET") return Response.json(item);
    if (++writes === 2) return Response.json({ status: 422, retryable: false, code: "evidence_not_found" }, { status: 422 });
    return problem(503);
  }, { as: "supervisor" });
  await until(() => ui.find("input"));
  ui.fillReason("synthetic");
  ui.selectEvidence("first");
  ui.button("核定解除").click();
  await until(() => ui.button("查原案件"));
  ui.button("查原案件").click();
  await until(() => ui.button("重送原請求"));
  ui.button("重送原請求").click();
  await until(() => writes === 2 && ui.button("查原案件") && !ui.text().includes("原請求結果仍未確認"));
  assert.ok(!ui.button("重送原請求"));
  assert.equal(ui.evidenceInputs().length, 0);
  item = decisionCase({ evidence_previews: [] });
  ui.button("查原案件").click();
  await until(() => ui.text().includes("目前沒有可引用"));
  assert.ok(!ui.button("重送原請求"));
  item = decisionCase();
  ui.button("查原案件").click();
  await until(() => ui.button("重送原請求"));
  assertOriginal(ui);
});
