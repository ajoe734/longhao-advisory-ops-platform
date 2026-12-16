import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

// Bundle the production UI-10 route in memory. Only the HTTP boundary is synthetic.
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

const path = id => `/api/v1/aml/cases/${id}`;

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

async function mount(t, respond, { caseId = "case-1", as = "officer", upload } = {}) {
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
  let evidenceSeq = 0;
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M04", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [officer, supervisor] });
    const request = { url, method: init.method ?? "GET", headers: new Headers(init.headers), body: init.body, signal: init.signal };
    requests.push(request);
    if (url === "/internal/platform/world/assets") return upload?.() ?? Response.json({ asset_id: `evidence-${++evidenceSeq}` });
    return respond(request);
  };
  window.eval(script);
  const main = () => window.document.getElementById("main");
  await until(() => main()?.querySelector('a[href="#/aml/cases"]'));
  const find = selector => main().querySelector(selector);
  const button = label => [...main().querySelectorAll("button")].find(node =>
    typeof label === "string" ? node.textContent === label : label.test(node.textContent));
  const fillReason = (value) => {
    const field = find("input");
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, value);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
  };
  const chooseInvestigation = (value) => {
    const select = find("select");
    Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, "value").set.call(select, value);
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  };
  return {
    window, main, button, find, requests, fillReason, chooseInvestigation,
    text: () => main().textContent,
    posts: () => requests.filter(r => r.method === "POST" && r.url.endsWith("/actions")),
    evidencePosts: () => requests.filter(r => r.url === "/internal/platform/world/assets"),
    gets: () => requests.filter(r => r.method === "GET"),
  };
}

test("a lost investigation response survives a stale reread and a failed reread; even matching history cannot release the key", async t => {
  const caseId = "lost-1";
  let visible = baseCase(caseId);
  let committed = null;
  let getCount = 0;
  const { button, find, text, posts, requests, fillReason } = await mount(t, request => {
    if (request.method === "GET") {
      getCount += 1;
      if (getCount <= 2) return Response.json(visible); // initial load + one stale reread
      if (getCount === 3) throw new TypeError("read failed");
      return Response.json(committed); // history visible on third reread
    }
    const body = JSON.parse(request.body);
    committed = { ...visible, version: visible.version + 1, actions: [
      { id: "action-1", actor_id: "officer", action: body.action, reason_code: body.reason_code,
        occurred_at: "2026-12-15T05:00:00Z", note_asset_id: body.restricted_note_asset_id },
    ] };
    throw new TypeError("response lost after commit");
  }, { caseId });

  await until(() => text().includes(`案件 ${caseId}`));
  // default investigation action is record_investigation; fill the reason and submit
  fillReason("合成調查理由");
  button("送出調查作業").click();

  await until(() => button("查原案件"));
  assert.match(text(), /結果尚未確認/);
  assert.equal(posts().length, 1, "only the lost original command should have been sent so far");

  button("查原案件").click(); // reread #1: stale/old version
  await until(() => /原請求結果仍未確認/.test(text()));
  assert.ok(button("查原案件") && button("重送原請求"), "a stale reread must not release the lock");
  assert.equal(posts().length, 1);

  button("查原案件").click(); // reread #2: fails outright
  await until(() => /重讀案件失敗/.test(text()));
  assert.match(text(), /原請求仍待查/);
  assert.doesNotMatch(text(), /操作失敗/);
  assert.ok(button("查原案件") && button("重送原請求"), "a failed reread must not release the lock");
  assert.equal(posts().length, 1);

  button("查原案件").click(); // reread #3: shows the committed action
  await until(() => find(".m04-timeline"));
  assert.ok(button("查原案件") && button("重送原請求"));
  assert.equal(posts().length, 1);
  assert.ok(button("送出調查作業").disabled);
  const timeline = find(".m04-timeline");
  assert.equal(timeline.querySelectorAll("li").length, 1, "the committed action must appear exactly once");
  assert.equal(requests.filter(r => r.method === "GET").length, 4);
});

test("重送原請求 replays the original key and evidence; it never re-uploads evidence or creates a second action", async t => {
  const caseId = "resend-1";
  let visible = baseCase(caseId);
  let committed = null;
  let postCount = 0;
  const { button, find, text, posts, evidencePosts, fillReason } = await mount(t, request => {
    if (request.method === "GET") return Response.json(committed ?? visible);
    postCount += 1;
    const body = JSON.parse(request.body);
    committed = { ...visible, restricted_evidence_ids: [body.restricted_note_asset_id], version: visible.version + 1, actions: [
      { id: "action-1", actor_id: "officer", action: body.action, reason_code: body.reason_code,
        occurred_at: "2026-12-15T05:10:00Z", note_asset_id: body.restricted_note_asset_id },
    ] };
    if (postCount === 1) throw new TypeError("response lost after commit");
    return Response.json(committed); // idempotent replay on the same key, regardless of the stale If-Match sent
  }, { caseId });

  await until(() => text().includes(`案件 ${caseId}`));
  fillReason("合成調查理由");
  button("送出調查作業").click();
  await until(() => button("重送原請求"));

  const key1 = posts()[0].headers.get("Idempotency-Key");
  const evidence1 = JSON.parse(posts()[0].body).restricted_note_asset_id;
  assert.equal(posts()[0].headers.get("If-Match"), '"3"');
  assert.equal(evidencePosts().length, 1);

  button("重送原請求").click();
  await until(() => text().includes("作業已記錄"));
  assert.equal(posts().length, 2, "the resend is the only extra command");
  assert.equal(posts()[1].headers.get("Idempotency-Key"), key1, "resend must reuse the original key");
  assert.equal(posts()[1].headers.get("If-Match"), '"3"', "resend must reuse the original submitted version");
  assert.equal(JSON.parse(posts()[1].body).restricted_note_asset_id, evidence1);
  assert.equal(evidencePosts().length, 1, "resend must not upload a second evidence asset");
  await until(() => find(".m04-timeline"));
  assert.ok(!button("重送原請求") && !button("查原案件"));
  assert.equal(find(".m04-timeline").querySelectorAll("li").length, 1, "replay must not duplicate the action");
});

test("a confirmed command releases the key so a distinct new command can use a fresh key without duplicating the first", async t => {
  const caseId = "confirm-1";
  let visible = baseCase(caseId, { version: 5 });
  let committed = null;
  let postCount = 0;
  const { button, find, text, posts, evidencePosts, fillReason, chooseInvestigation } = await mount(t, request => {
    if (request.method === "GET") return Response.json(committed ?? visible);
    postCount += 1;
    const body = JSON.parse(request.body);
    if (postCount === 2) return Response.json(committed, { headers: { "Idempotency-Replayed": "true" } });
    const nextActions = [...(committed ?? visible).actions, { id: `action-${postCount}`, actor_id: "officer",
      action: body.action, reason_code: body.reason_code, occurred_at: "2026-12-15T05:20:00Z",
      note_asset_id: body.restricted_note_asset_id }];
    committed = { ...(committed ?? visible), version: (committed ?? visible).version + 1, state: "escalated", actions: nextActions,
      restricted_evidence_ids: nextActions.map(item => item.note_asset_id) };
    if (postCount === 1) throw new TypeError("response lost after commit");
    return Response.json(committed);
  }, { caseId });

  await until(() => text().includes(`案件 ${caseId}`));
  chooseInvestigation("escalate");
  fillReason("第一次合成理由");
  button("送出調查作業").click();
  await until(() => button("查原案件"));

  button("查原案件").click();
  await until(() => /原請求結果仍未確認/.test(text()));
  button("重送原請求").click();
  await until(() => text().includes("作業已記錄") && find(".m04-timeline"));
  assert.equal(find("input").value, "");
  assert.ok(button("送出調查作業").disabled);
  assert.equal(posts()[0].headers.get("Idempotency-Key"), posts()[1].headers.get("Idempotency-Key"));

  chooseInvestigation("record_investigation");
  fillReason("第二次合成理由");
  button("送出調查作業").click();
  await until(() => posts().length === 3 && text().includes("作業已記錄"));

  assert.equal(posts().length, 3);
  assert.notEqual(posts()[0].headers.get("Idempotency-Key"), posts()[2].headers.get("Idempotency-Key"));
  assert.equal(evidencePosts().length, 2, "a genuinely new intent uploads its own evidence");
  await until(() => find(".m04-timeline")?.querySelectorAll("li").length === 2);
  assert.match(text(), /移交主管/);
  assert.match(text(), /記錄調查/);
});

test("switching to a different case hides a pending confirmation for the previous case and never shows its late content", async t => {
  const late = Promise.withResolvers();
  let case1Gets = 0;
  const { window, button, text, fillReason } = await mount(t, request => {
    if (request.url.startsWith(path("case-1"))) {
      if (request.method !== "GET") throw new TypeError("response lost after commit");
      case1Gets += 1;
      return case1Gets === 1 ? Response.json(baseCase("case-1")) : late.promise;
    }
    return Response.json(baseCase("case-2", { version: 9 }));
  }, { caseId: "case-1" });

  await until(() => text().includes("案件 case-1"));
  fillReason("合成調查理由");
  button("送出調查作業").click();
  await until(() => button("查原案件"));
  button("查原案件").click(); // leaves a GET for case-1 permanently pending

  window.location.hash = "/aml/cases/case-2";
  await until(() => text().includes("案件 case-2"));
  assert.ok(!button("查原案件") && !button("重送原請求"), "the new case must mount without the old case's lock");
  assert.doesNotMatch(text(), /案件 case-1/);

  late.resolve(Response.json(baseCase("case-1", { version: 4,
    actions: [{ id: "a1", actor_id: "officer", action: "record_investigation", reason_code: "CASE1-ONLY-MARKER",
      occurred_at: "2026-12-15T05:30:00Z", note_asset_id: "evidence-1" }] })));
  await delay(30);
  assert.doesNotMatch(text(), /CASE1-ONLY-MARKER|案件 case-1/, "a late response for a left case must not leak into the new one");
  assert.ok(text().includes("案件 case-2"));
});

test("access revoked during a reread is shown as denied, not as a resolved or retryable command", async t => {
  const caseId = "denied-1";
  const visible = baseCase(caseId);
  let getCount = 0;
  const { button, text, fillReason } = await mount(t, request => {
    if (request.method !== "GET") throw new TypeError("response lost after commit");
    getCount += 1;
    return getCount === 1 ? Response.json(visible) : problem(403, "案件存取權限已變更");
  }, { caseId });

  await until(() => text().includes(`案件 ${caseId}`));
  fillReason("合成調查理由");
  button("送出調查作業").click();
  await until(() => button("查原案件"));

  button("查原案件").click();
  await until(() => /無權限/.test(text()));
  assert.ok(!button("查原案件") && !button("重送原請求"));
  assert.doesNotMatch(text(), /合成調查理由|under_review/);
});

test("another officer's distinct command with the same action and evidence cannot confirm our request", async t => {
  let current = baseCase("case-1");
  const ui = await mount(t, request => {
    if (request.method === "GET") return Response.json(current);
    const body = JSON.parse(request.body);
    current = baseCase("case-1", { version: 4, actions: [{
      id: "other-command-action", actor_id: "other-officer", action: body.action,
      reason_code: body.reason_code, note_asset_id: body.restricted_note_asset_id,
      occurred_at: "2026-12-15T06:00:00Z",
    }] });
    throw new TypeError("unknown outcome");
  });
  await until(() => ui.find("input"));
  ui.fillReason("合成調查");
  ui.button("送出調查作業").click();
  await until(() => ui.button("查原案件"));
  ui.button("查原案件").click();
  await until(() => ui.text().includes("版本 4"));
  assert.ok(ui.button("重送原請求"), "unrelated history released the original key");
  assert.ok(ui.button("送出調查作業").disabled);
  assert.equal(ui.posts().length, 1);
});

test("review replay preserves the full request after a risk change", async t => {
  let current = baseCase("case-1", { state: "escalated", allowed_actions: ["decide_aml_case"] });
  const commands = [];
  const ui = await mount(t, request => {
    if (request.method === "GET") return Response.json(current);
    commands.push({ url: request.url, method: request.method, body: request.body,
      key: request.headers.get("Idempotency-Key"), match: request.headers.get("If-Match") });
    if (commands.length === 1) {
      current = { ...current, version: 4, risk_level: "high" };
      throw new TypeError("lost decision receipt");
    }
    return Response.json(clearance(2, "approved"), { headers: { "Idempotency-Replayed": "true" } });
  }, { as: "supervisor" });
  await until(() => ui.button("核定解除"));
  ui.fillReason("合成核定");
  ui.button("核定解除").click();
  await until(() => ui.button("查原案件"));
  ui.button("查原案件").click();
  await until(() => ui.text().includes("版本 4"));
  ui.button("重送原請求").click();
  await until(() => ui.text().includes("作業已記錄"));
  assert.equal(commands[0].url, path("case-1") + "/decision");
  assert.ok(commands[0].key);
  assert.equal(commands[0].match, '"3"');
  assert.equal(JSON.parse(commands[0].body).risk_level, "standard");
  assert.deepEqual(commands, [commands[0], commands[0]]);
  assert.equal(ui.evidencePosts().length, 1);
});

test("412 after an unknown result compares the submitted snapshot and blocks stale commands", async t => {
  let version = 3;
  let reloads = 0;
  const ui = await mount(t, request => {
    if (request.method === "GET") {
      if (++reloads === 3) return Response.json(baseCase("case-1"));
      if (reloads === 4) return problem(503);
      return Response.json(baseCase("case-1", { version }));
    }
    if (request.headers.get("If-Match") === '"4"') return Response.json(baseCase("case-1", { version: 5 }));
    if (version === 3) {
      version = 4;
      throw new TypeError("response lost");
    }
    return Response.json({ status: 412, code: "stale_version", current_version: 4 }, { status: 412 });
  });
  await until(() => ui.find("input"));
  ui.fillReason("合成比較");
  ui.button("送出調查作業").click();
  await until(() => ui.button("查原案件"));
  ui.button("查原案件").click();
  await until(() => ui.text().includes("版本 4"));
  ui.button("重送原請求").click();
  await until(() => ui.button("重載並檢視差異"));
  assert.match(ui.text(), /版本 3.*目前版本：4/);
  assert.ok(!ui.button("重送原請求") && !ui.button("送出調查作業"));
  for (const message of ["尚未", "失敗"]) {
    ui.button("重載並檢視差異").click();
    await until(() => ui.text().includes(message) || !!ui.button("送出調查作業"));
    assert.match(ui.text(), /版本 3.*目前版本：4/);
    assert.ok(!ui.button("送出調查作業"));
  }
  ui.button("重載並檢視差異").click();
  await until(() => ui.text().includes("版本 4"));
  assert.equal(ui.posts().length, 2);
  assert.ok(!ui.find("input"));
  assert.match(ui.text(), /原送出版本 3，目前版本 4/);
  ui.button("確認差異並使用新版").click();
  await until(() => ui.find("input"));
  assert.equal(ui.find("input").value, "");
  ui.fillReason("重新判斷");
  ui.button("送出調查作業").click();
  await until(() => ui.posts().length === 3);
  assert.equal(ui.posts()[2].headers.get("If-Match"), '"4"');
});

test("identity switch isolates a late restricted result on the same case", async t => {
  const late = Promise.withResolvers();
  let reads = 0;
  const ui = await mount(t, request => {
    if (request.method !== "GET") throw new TypeError("response lost");
    if (++reads === 2) return late.promise;
    return Response.json(baseCase("case-1", { version: reads === 1 ? 3 : 9 }));
  });
  await until(() => ui.find("input"));
  ui.fillReason("PRIVATE-REASON");
  ui.button("送出調查作業").click();
  await until(() => ui.button("查原案件"));
  ui.button("查原案件").click();
  await until(() => reads === 2);
  const select = ui.window.document.querySelector(".identity select");
  select.value = "supervisor";
  select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
  await until(() => ui.text().includes("版本 9"));
  late.resolve(Response.json(baseCase("case-1", { application_id: "PRIVATE-LATE" })));
  await delay(30);
  assert.match(ui.text(), /版本 9/);
  assert.doesNotMatch(ui.text(), /PRIVATE-LATE|重送原請求|查原案件/);
  assert.equal(ui.find("input").value, "");
});

for (const review of [false, true]) {
  test(`422 before receipt lookup keeps the unknown ${review ? "decision" : "investigation"} locked`, async t => {
    let current = baseCase("case-1", review ? { state: "escalated", allowed_actions: ["decide_aml_case"] } : {});
    const commands = [];
    const ui = await mount(t, req => {
      if (req.method === "GET") return Response.json(current);
      commands.push([req.url, req.headers.get("If-Match"), req.headers.get("Idempotency-Key"), req.body]);
      if (commands.length === 1) {
        current = { ...current, version: 4, restricted_evidence_ids: ["evidence-1"], actions: [{ id: "a", actor_id: review ? "supervisor" : "officer",
          action: review ? "decision_approve" : "record_investigation", reason_code: "合成理由",
          note_asset_id: "evidence-1", occurred_at: current.updated_at }] };
        throw new TypeError("lost receipt");
      }
      if (commands.length === 2) return Response.json({ status: 422, retryable: false,
        code: "evidence_not_found", detail: "證據不存在" }, { status: 422 });
      return Response.json(review ? clearance(2, "approved") : current, { headers: { "Idempotency-Replayed": "true" } });
    }, { as: review ? "supervisor" : "officer" });
    const action = review ? "核定解除" : "送出調查作業";
    await until(() => ui.button(action));
    ui.fillReason("合成理由");
    ui.button(action).click();
    await until(() => ui.button("查原案件"));
    ui.button("查原案件").click();
    await until(() => ui.find(".m04-timeline"));
    ui.button("重送原請求").click();
    await until(() => commands.length === 2 && !ui.text().includes("原請求結果仍未確認"));
    assert.ok(ui.button(action).disabled && ui.button("重送原請求"));
    ui.button(action).click();
    assert.equal(commands.length, 2);
    ui.button("重送原請求").click();
    await until(() => ui.text().includes("作業已記錄"));
    assert.deepEqual(commands, Array(3).fill(commands[0]));
    assert.equal(ui.evidencePosts().length, 1);
  });
}

test("first 422 permits correction after a transient upload failure", async t => {
  let first = true;
  const ui = await mount(t, req => req.method === "GET" ? Response.json(baseCase("case-1")) : problem(422),
    { upload: () => { if (first) { first = false; return problem(503); } } });
  await until(() => ui.find("input"));
  ui.fillReason("合成理由");
  ui.button("送出調查作業").click();
  await until(() => ui.text().includes("上傳失敗"));
  assert.equal(ui.posts().length, 0);
  ui.button("送出調查作業").click();
  await until(() => ui.posts().length === 1 && !ui.button("送出調查作業").disabled);
  assert.ok(!ui.button("重送原請求"));
});

for (const [stage, status] of [["read", 401], ["read", 404], ["replay", 401], ["upload", 403], ["upload", 401]]) {
  test(`denial at ${stage} ${status} removes restricted case and controls`, async t => {
    let reads = 0, writes = 0;
    const ui = await mount(t, req => {
      if (req.method === "GET") return ++reads === 1 ? Response.json(baseCase("case-1", {
        restricted_evidence_ids: ["ref"], evidence_previews: [{ asset_id: "ref", text: "PRIVATE-PREVIEW" }],
      })) : problem(status);
      if (++writes === 1) throw new TypeError("lost");
      return new Response(null, { status });
    }, { upload: () => stage === "upload" ? problem(status) : undefined });
    await until(() => ui.text().includes("PRIVATE-PREVIEW"));
    ui.fillReason("PRIVATE-REASON");
    ui.button("送出調查作業").click();
    if (stage !== "upload") {
      await until(() => ui.button("查原案件"));
      ui.button(stage === "read" ? "查原案件" : "重送原請求").click();
    }
    await until(() => ui.text().includes("無權限"));
    assert.doesNotMatch(ui.text(), /PRIVATE|案件 case-1|重送原請求|查原案件|送出調查作業/);
    assert.ok(!ui.find("input"));
    assert.equal(writes, stage === "upload" ? 0 : stage === "read" ? 1 : 2);
  });
}

test("returning A after B reauthorizes before restoring the exact unresolved command", async t => {
  const back = Promise.withResolvers();
  let reads = 0;
  let writes = 0;
  const current = baseCase("case-1", { version: 4, restricted_evidence_ids: ["evidence-1"], actions: [{ id: "a", actor_id: "officer",
    action: "record_investigation", reason_code: "PRIVATE", note_asset_id: "evidence-1",
    occurred_at: "2026-12-15T05:00:00Z" }] });
  const ui = await mount(t, req => {
    if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
    if (req.method === "GET") {
      if (++reads === 3) return back.promise;
      return Response.json(reads === 1 ? baseCase("case-1") : current);
    }
    if (++writes === 1) throw new TypeError("lost");
    return Response.json(current);
  });
  await until(() => ui.find("input"));
  ui.fillReason("PRIVATE");
  ui.button("送出調查作業").click();
  await until(() => ui.button("查原案件"));
  ui.button("查原案件").click();
  await until(() => ui.find(".m04-timeline"));
  ui.window.location.hash = "/aml/cases/case-2";
  await until(() => ui.text().includes("案件 case-2"));
  assert.doesNotMatch(ui.text(), /PRIVATE|重送原請求/);
  assert.equal(ui.find("input").value, "");
  ui.window.location.hash = "/aml/cases/case-1";
  await until(() => reads === 3);
  assert.doesNotMatch(ui.text(), /PRIVATE|重送原請求/);
  back.resolve(Response.json(current));
  await until(() => ui.find(".m04-timeline"));
  assert.ok(ui.button("重送原請求") && ui.button("送出調查作業").disabled);
  ui.button("重送原請求").click();
  await until(() => ui.text().includes("作業已記錄"));
  assert.equal(writes, 2);
  assert.equal(ui.evidencePosts().length, 1);
  assert.equal(ui.posts()[1].body, ui.posts()[0].body);
  assert.equal(ui.posts()[1].headers.get("If-Match"), '"3"');
  assert.equal(ui.posts()[1].headers.get("Idempotency-Key"), ui.posts()[0].headers.get("Idempotency-Key"));
});

test("first 412 keeps comparison after a failed reload and a stale return from another case", async t => {
  let reads = 0;
  const ui = await mount(t, req => {
    if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
    if (req.method !== "GET") return Response.json({ status: 412, current_version: 5 }, { status: 412 });
    if (++reads === 2) throw new TypeError("read failed");
    return Response.json(baseCase("case-1", { version: reads === 1 ? 3 : reads === 3 ? 4 : 6,
      risk_level: reads === 1 ? "standard" : "high" }));
  });
  await until(() => ui.find("input"));
  ui.fillReason("合成比較");
  ui.button("送出調查作業").click();
  await until(() => ui.button("重載並檢視差異"));
  ui.button("重載並檢視差異").click();
  await until(() => ui.text().includes("失敗"));
  assert.match(ui.text(), /版本 3.*目前版本：5/);
  ui.window.location.hash = "/aml/cases/case-2";
  await until(() => ui.text().includes("案件 case-2"));
  ui.window.location.hash = "/aml/cases/case-1";
  await until(() => ui.text().includes("案件 case-1"));
  assert.match(ui.text(), /版本 3.*目前版本：5/);
  assert.ok(!ui.find("input"));
  ui.button("重載並檢視差異").click();
  await until(() => ui.button("確認差異並使用新版"));
  assert.match(ui.text(), /原送出版本 3，目前版本 6.*一般 → 高/);
  assert.equal(ui.posts().length, 1);
});

test("a late evidence upload cannot start a command after leaving the case", async t => {
  const late = Promise.withResolvers();
  const ui = await mount(t, req => Response.json(baseCase(req.url === path("case-1") ? "case-1" : "case-2")),
    { upload: () => late.promise });
  await until(() => ui.find("input"));
  ui.fillReason("PRIVATE");
  ui.button("送出調查作業").click();
  await until(() => ui.evidencePosts().length === 1);
  ui.window.location.hash = "/aml/cases/case-2";
  await until(() => ui.text().includes("案件 case-2"));
  late.resolve(Response.json({ asset_id: "late-asset" }));
  await delay(30);
  assert.equal(ui.posts().length, 0);
  assert.equal(ui.find("input").value, "");
});

async function returnToCase(ui) {
  ui.window.location.hash = "/aml/cases/case-2";
  await until(() => ui.text().includes("案件 case-2"));
  assert.doesNotMatch(ui.text(), /舊預覽/);
  ui.window.location.hash = "/aml/cases/case-1";
  await until(() => /案件 case-1|無權限/.test(ui.text()));
}

async function submitInvestigation(ui) {
  await until(() => ui.find("input"));
  ui.fillReason("合成比較");
  ui.button("送出調查作業").click();
}

test("conflict re-entry after denial never restores a previous restricted preview", async t => {
  let reads = 0;
  const ui = await mount(t, req => {
    if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
    if (req.method === "POST") return Response.json({ current_version: 5 }, { status: 412 });
    reads++;
    if (reads === 2 || reads === 3) return problem(403);
    const version = reads === 1 ? 3 : reads === 4 ? 4 : 5;
    return Response.json(baseCase("case-1", { version, restricted_evidence_ids: ["ref"],
      allowed_actions: version === 3 ? ["add_aml_case_action"] : [],
      evidence_previews: version === 4 ? [] : [{ asset_id: "ref", text: version === 3 ? "舊預覽" : "新預覽" }] }));
  });
  await until(() => ui.find(".m04-evidence-preview"));
  assert.match(ui.text(), /舊預覽/);
  await submitInvestigation(ui);
  await until(() => ui.button("重載並檢視差異"));
  ui.button("重載並檢視差異").click();
  await until(() => ui.text().includes("無權限"));
  assert.doesNotMatch(ui.text(), /舊預覽/);
  await returnToCase(ui);
  assert.match(ui.text(), /無權限/);
  assert.doesNotMatch(ui.text(), /舊預覽/);
  await returnToCase(ui);
  assert.equal(ui.find(".m04-evidence-preview")?.textContent, undefined);
  assert.ok(!ui.button("確認差異並使用新版") && !ui.find("input"));
  ui.button("重載並檢視差異").click();
  await until(() => ui.text().includes("新預覽"));
  assert.doesNotMatch(ui.text(), /舊預覽/);
  ui.button("確認差異並使用新版").click();
  await until(() => !ui.button("確認差異並使用新版"));
  assert.ok(!ui.find("input"));
  assert.equal(ui.posts().length, 1);
});

for (const replay of [false, true]) {
  for (const current_version of [undefined, null, 4]) {
    test(`412 version ${current_version} on ${replay ? "replay" : "first send"} requires a newer read and confirmation`, async t => {
      let posts = 0;
      let version = 3;
      const ui = await mount(t, req => {
        if (req.method === "GET") return Response.json(baseCase("case-1", { version }));
        posts++;
        if (replay && posts === 1) throw new TypeError("response lost");
        if (version === 4) return Response.json(baseCase("case-1", { version: 5, restricted_evidence_ids: ["evidence-2"] }));
        return Response.json({ type: "about:blank", title: "Conflict", status: 412, code: "stale_version",
          correlation_id: "3570184e-e1c3-41ae-a07b-31c9ab17b77e", retryable: false, current_version }, { status: 412 });
      });
      await submitInvestigation(ui);
      if (replay) {
        await until(() => ui.button("重送原請求"));
        ui.button("重送原請求").click();
      }
      await until(() => posts === (replay ? 2 : 1) && (ui.button("重載並檢視差異")
        || ui.button("重送原請求") || ui.button("送出調查作業")?.disabled === false));
      await delay(20); // Allow the POST result to replace the previous controls.
      ui.button("重送原請求")?.click();
      ui.button("送出調查作業")?.click();
      await delay(20);
      assert.equal(ui.posts().length, replay ? 2 : 1);
      assert.equal(ui.evidencePosts().length, 1);
      assert.equal(new Set(ui.posts().map(p => p.headers.get("Idempotency-Key"))).size, 1);
      assert.match(ui.text(), /版本 3/);
      if (current_version == null) assert.doesNotMatch(ui.text(), /目前版本：\d/);
      ui.button("重載並檢視差異").click();
      await until(() => ui.text().includes("尚未"));
      assert.ok(!ui.button("確認差異並使用新版") && !ui.find("input"));
      version = 4;
      ui.button("重載並檢視差異").click();
      await until(() => ui.button("確認差異並使用新版"));
      assert.match(ui.text(), /原送出版本 3，目前版本 4/);
      assert.ok(!ui.find("input"));
      ui.button("確認差異並使用新版").click();
      await submitInvestigation(ui);
      await until(() => ui.text().includes("作業已記錄"));
      assert.equal(ui.posts().at(-1).headers.get("If-Match"), '"4"');
      assert.equal(ui.evidencePosts().length, 2);
    });
  }
}

test("conflict re-entry remembers the highest version before confirmation", async t => {
  let version = 3;
  const ui = await mount(t, req => {
    if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
    if (req.method === "POST") return Response.json({ current_version: 4 }, { status: 412 });
    return Response.json(baseCase("case-1", { version, risk_level: version === 6 ? "high" : "standard" }));
  });
  await submitInvestigation(ui);
  await until(() => ui.button("重載並檢視差異"));
  version = 6;
  await returnToCase(ui);
  assert.match(ui.text(), /原送出版本 3，目前版本 6.*一般 → 高/);
  version = 4;
  await returnToCase(ui);
  assert.ok(!ui.button("確認差異並使用新版") && !ui.find("input"));
  assert.match(ui.text(), /版本 3.*目前版本：6/);
  version = 6;
  ui.button("重載並檢視差異").click();
  await until(() => ui.button("確認差異並使用新版"));
  assert.equal(ui.posts().length, 1);
  assert.equal(ui.evidencePosts().length, 1);
});

test("decision replay with a bodyless 412 keeps the highest pending read across routes", async t => {
  let version = 3;
  let posts = 0;
  const ui = await mount(t, req => {
    if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
    if (req.method === "GET") return Response.json(baseCase("case-1", {
      version, state: "escalated", allowed_actions: ["decide_aml_case"],
    }));
    if (++posts === 1) throw new TypeError("lost decision receipt");
    return new Response(null, { status: 412 });
  }, { as: "supervisor" });
  await until(() => ui.button("核定解除"));
  ui.fillReason("合成核定");
  ui.button("核定解除").click();
  await until(() => ui.button("查原案件"));
  version = 6;
  ui.button("查原案件").click();
  await until(() => ui.text().includes("版本 6"));
  version = 4;
  await returnToCase(ui);
  ui.button("重送原請求").click();
  await until(() => ui.button("重載並檢視差異"));
  ui.button("重載並檢視差異").click();
  await until(() => ui.text().includes("尚未") || ui.button("確認差異並使用新版"));
  assert.ok(!ui.button("確認差異並使用新版") && !ui.button("重送原請求"));
  assert.match(ui.text(), /版本 3.*目前版本：6/);
  assert.equal(posts, 2);
  assert.equal(ui.evidencePosts().length, 1);
});

for (const status of [200, 412]) {
  test(`a late conflict read (${status}) from an unmounted route cannot advance the live comparison`, async t => {
    const late = Promise.withResolvers();
    let reads = 0;
    const ui = await mount(t, req => {
      if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
      if (req.method === "POST") return Response.json({ current_version: 4 }, { status: 412 });
      if (++reads === 2) return late.promise;
      return Response.json(baseCase("case-1", { version: reads === 1 ? 3 : 4 }));
    });
    await submitInvestigation(ui);
    await until(() => ui.button("重載並檢視差異"));
    ui.window.location.hash = "/aml/cases/case-2";
    await until(() => ui.text().includes("案件 case-2"));
    ui.window.location.hash = "/aml/cases/case-1";
    await until(() => reads === 2);
    await returnToCase(ui);
    late.resolve(status === 412 ? Response.json({ current_version: 9 }, { status })
      : Response.json(baseCase("case-1", { version: 9 })));
    await delay(20);
    await returnToCase(ui);
    assert.match(ui.text(), /原送出版本 3，目前版本 4/);
    assert.ok(ui.button("確認差異並使用新版"));
  });
}

for (const mode of ["investigation", "decision", "denied re-entry", "resolved"]) {
  test(`receipt authority after reread: ${mode}`, async t => {
    const review = mode === "decision" || mode === "resolved";
    const original = review ? ["decide_aml_case"] : ["add_aml_case_action"];
    let current = baseCase("case-1", { state: review ? "escalated" : "open", allowed_actions: original });
    const commands = [];
    const ui = await mount(t, req => {
      if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
      if (req.method === "GET") return current ? Response.json(current) : problem(403);
      commands.push([req.url, req.body, req.headers.get("Idempotency-Key"), req.headers.get("If-Match")]);
      if (commands.length === 1) throw new TypeError("lost receipt");
      return Response.json(review ? clearance(2, mode === "resolved" ? "approved" : "pending") : { ...current, restricted_evidence_ids: ["evidence-1"] }, { headers: { "Idempotency-Replayed": "true" } });
    }, { as: review ? "supervisor" : "officer" });
    await until(() => ui.find("input"));
    if (!review) ui.chooseInvestigation("escalate");
    ui.fillReason("合成授權測試");
    ui.button(review ? (mode === "resolved" ? "核定解除" : "退回補正") : "送出調查作業").click();
    await until(() => ui.button("查原案件"));
    const updated = { ...current, version: 4,
      state: mode === "resolved" ? "cleared" : review ? "under_review" : "escalated",
      allowed_actions: mode === "decision" ? ["add_aml_case_action"] :
        mode === "denied re-entry" ? ["decide_aml_case"] : [] };
    current = mode === "denied re-entry" ? null : updated;
    ui.button("查原案件").click();
    if (!current) {
      await until(() => ui.text().includes("無權限"));
      current = updated;
      await returnToCase(ui);
    }
    await until(() => ui.text().includes("版本 4") && ui.button("查原案件"));
    if (mode !== "resolved") {
      ui.button("重送原請求")?.click();
      await delay(20);
      assert.equal(commands.length, 1);
      assert.ok(!ui.button("重送原請求"));
      assert.ok(!ui.find("input") || ui.find("input").disabled);
      current = { ...updated, allowed_actions: original };
      ui.button("查原案件").click();
    }
    await until(() => ui.button("重送原請求"));
    ui.button("重送原請求").click();
    await until(() => ui.text().includes("作業已記錄"));
    assert.deepEqual(commands, [commands[0], commands[0]]);
    assert.equal(ui.evidencePosts().length, 1);
  });
}

for (const route of ["manual", "mount"]) {
  test(`GET 412 raises conflict minimum on ${route} and missing versions preserve it`, async t => {
    let reads = 0;
    const ui = await mount(t, req => {
      if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
      if (req.method === "POST") return Response.json({ current_version: 4 }, { status: 412 });
      if (++reads === 2) return Response.json({ current_version: 6 }, { status: 412 });
      if (reads === 4) return problem(412);
      return Response.json(baseCase("case-1", { version: reads === 1 ? 3 : reads === 3 ? 4 : 6 }));
    });
    await submitInvestigation(ui);
    const reload = () => ui.button("重載並檢視差異") ?? ui.button("重試");
    await until(() => reload());
    if (route === "mount") {
      ui.window.location.hash = "/aml/cases/case-2";
      await until(() => ui.text().includes("案件 case-2"));
      ui.window.location.hash = "/aml/cases/case-1";
    } else reload().click();
    await until(() => ui.button("重試") || ui.text().includes("重讀案件失敗"));
    reload().click();
    await until(() => ui.text().includes("尚未取得") || ui.button("確認差異並使用新版"));
    assert.ok(!ui.button("確認差異並使用新版") && !ui.find("input"));
    assert.match(ui.text(), /版本 3.*目前版本：6/);
    reload().click();
    await until(() => reads === 4 && ui.text().includes("重讀案件失敗"));
    assert.match(ui.text(), /目前版本：6/);
    reload().click();
    await until(() => ui.button("確認差異並使用新版"));
    assert.match(ui.text(), /原送出版本 3，目前版本 6/);
    assert.equal(ui.posts().length, 1);
    assert.equal(ui.evidencePosts().length, 1);
  });
}

async function lostCommand(t, review, read, replay) {
  const commands = [];
  const snapshot = version => baseCase("case-1", { version, state: review ? "escalated" : "open",
    allowed_actions: [review ? "decide_aml_case" : "add_aml_case_action"] });
  let reads = 0;
  const ui = await mount(t, req => {
    if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
    if (req.method === "GET") return reads++ ? read(snapshot, reads) : Response.json(snapshot(3));
    commands.push([req.url, req.body, req.headers.get("Idempotency-Key"), req.headers.get("If-Match")]);
    if (commands.length === 1) throw new TypeError("lost receipt");
    return replay(snapshot);
  }, { as: review ? "supervisor" : "officer" });
  await until(() => ui.find("input"));
  ui.fillReason("合成復原");
  ui.button(review ? "退回補正" : "送出調查作業").click();
  await until(() => ui.button("查原案件"));
  return { ...ui, commands };
}

const versionConflict = current_version => Response.json({ current_version }, { status: 412 });

for (const review of [false, true]) {
  for (const route of ["manual", "mount"]) {
    test(`unknown GET floor before replay conflict: ${route}, review=${review}`, async t => {
      let version = 4;
      const ui = await lostCommand(t, review, (snapshot, n) =>
        n === 2 ? versionConflict(6) : Response.json(snapshot(version)), () => versionConflict(review ? null : undefined));
      if (route === "mount") {
        ui.window.location.hash = "/aml/cases/case-2";
        await until(() => ui.text().includes("案件 case-2"));
        ui.window.location.hash = "/aml/cases/case-1";
        await until(() => ui.button("重試"));
        ui.button("重試").click();
      } else {
        ui.button("查原案件").click();
        await until(() => ui.text().includes("重讀案件失敗"));
      }
      await until(() => ui.button("重送原請求"));
      ui.button("重送原請求").click();
      await until(() => ui.button("重載並檢視差異"));
      ui.button("重載並檢視差異").click();
      await until(() => ui.text().includes("尚未取得") || ui.button("確認差異並使用新版"));
      assert.ok(!ui.button("確認差異並使用新版") && !ui.find("input"));
      assert.match(ui.text(), /目前版本：6/);
      version = 6;
      ui.button("重載並檢視差異").click();
      await until(() => ui.button("確認差異並使用新版"));
      assert.match(ui.text(), /原送出版本 3，目前版本 6/);
      assert.deepEqual(ui.commands, [ui.commands[0], ui.commands[0]]);
      assert.equal(ui.evidencePosts().length, 1);
    });
  }

  for (const hint of ["before", "after", "412"]) {
    test(`receipt waits for fresh case: ${hint}, review=${review}`, async t => {
      const minimum = hint === "before" ? 4 : 6;
      const ui = await lostCommand(t, review, (snapshot, n) => {
        if (n === 2) return hint === "412" ? versionConflict(6) : Response.json(snapshot(hint === "after" ? 6 : 3));
        if (n === 4) return problem(503);
        if (n === 5) return problem(403);
        return Response.json(snapshot(n === 3 ? minimum - 1 : minimum));
      }, snapshot => Response.json(review ? clearance(9) : recordReceipt(4), { headers: { "Idempotency-Replayed": "true" } }));
      ui.button("查原案件").click();
      await until(() => /重讀案件失敗|原請求結果仍未確認/.test(ui.text()));
      ui.button("重送原請求").click();
      await until(() => ui.text().includes("作業已記錄") && (ui.button("重試") || ui.find("input")));
      assert.ok(!ui.find("input") && !ui.button("重送原請求"));
      ui.button("重試").click();
      await until(() => ui.text().includes("ref-503"));
      ui.button("重試").click();
      await until(() => ui.text().includes("無權限"));
      assert.ok(!ui.find("input") && !ui.button("重送原請求"));
      await returnToCase(ui);
      await until(() => ui.find("input") && !ui.find("input").disabled);
      assert.match(ui.text(), new RegExp("版本 " + minimum));
      assert.deepEqual(ui.commands, [ui.commands[0], ui.commands[0]]);
      assert.equal(ui.evidencePosts().length, 1);
    });
  }
}

test("unknown GET floor ignores late 412 after unmount", async t => {
  const late = Promise.withResolvers();
  const ui = await lostCommand(t, false, (snapshot, n) =>
    n === 2 ? late.promise : Response.json(snapshot(4)), () => problem(412));
  ui.button("查原案件").click();
  await until(() => ui.gets().length === 2);
  await returnToCase(ui);
  late.resolve(versionConflict(9));
  await delay(20);
  await returnToCase(ui);
  ui.button("重送原請求").click();
  await until(() => ui.button("重載並檢視差異"));
  ui.button("重載並檢視差異").click();
  await until(() => ui.button("確認差異並使用新版"));
  assert.match(ui.text(), /原送出版本 3，目前版本 4/);
});

for (const review of [false, true]) {
  test(`direct receipt retains case floor through re-entry and later GET 412, review=${review}`, async t => {
    let reads = 0;
    const snapshot = version => baseCase("case-1", { version, state: review ? "escalated" : "open",
      allowed_actions: [review ? "decide_aml_case" : "add_aml_case_action"] });
    const ui = await mount(t, req => {
      if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
      if (req.method === "POST") return review
        ? Response.json(clearance(11), { headers: { ETag: '"6"' } }) : Response.json(recordReceipt(6));
      reads++;
      if (reads === 4) return versionConflict(8);
      return Response.json(snapshot([0, 5, 3, 5, 0, 6, 8][reads]));
    }, { as: review ? "supervisor" : "officer" });
    await until(() => ui.find("input"));
    ui.fillReason("合成直接送出");
    ui.button(review ? "退回補正" : "送出調查作業").click();
    await until(() => ui.text().includes("作業已記錄") && ui.button("重試"));
    ui.window.location.hash = "/aml/cases/case-2";
    await until(() => ui.text().includes("案件 case-2"));
    ui.window.location.hash = "/aml/cases/case-1";
    for (const count of [3, 4, 5]) {
      await until(() => reads === count && ui.button("重試"));
      assert.ok(!ui.find("input") && !ui.button("重送原請求"));
      ui.button("重試").click();
    }
    await until(() => ui.text().includes("版本 8") && !ui.find("input")?.disabled);
    assert.ok(ui.find("input"));
    assert.equal(ui.evidencePosts().length, 1);
  });
}

function partialCase(snapshot, omitted) {
  const value = { ...snapshot, restricted_evidence_ids: ["restricted-ref"] };
  for (const key of omitted) delete value[key];
  return value;
}

const details = ["actions", "screenings", "third_party_payments", "evidence_previews"];
for (const review of [false, true]) {
  const original = review ? 4 : 3;
  const snapshot = version => baseCase("case-1", { version, state: review ? "escalated" : "open",
    allowed_actions: [review ? "decide_aml_case" : "add_aml_case_action"],
    restricted_evidence_ids: ["restricted-ref"], evidence_previews: [{ asset_id: "restricted-ref", text: "舊預覽" }] });
  const send = async ui => {
    await until(() => ui.find("input"));
    if (!review) ui.chooseInvestigation("escalate");
    ui.fillReason("合成案件理由");
    ui.button(review ? "退回補正" : "送出調查作業").click();
  };
  for (const omitted of [...details.map(key => [key]), [...details, "policy_status"]]) {
    test(`partial GET during unknown and confirmed, review=${review}, omit=${omitted}`, async t => {
      let reads = 0;
      const commands = [];
      const ui = await mount(t, req => {
        if (req.method === "GET") {
          reads++;
          if (reads === 2 || reads === 4) return Response.json(partialCase(snapshot(reads === 2 ? 6 : 7), omitted));
          return Response.json(snapshot([0, original, 0, 6, 0, 6, 7][reads]));
        }
        commands.push([req.url, req.body, req.headers.get("Idempotency-Key"), req.headers.get("If-Match")]);
        if (commands.length === 1) throw new TypeError("lost after commit");
        return Response.json(review ? clearance(10) : escalationReceipt(snapshot(4)),
          { headers: { "Idempotency-Replayed": "true" } });
      }, { as: review ? "supervisor" : "officer" });
      await send(ui);
      await until(() => ui.button("查原案件"));
      ui.button("查原案件").click();
      await until(() => !ui.main() || ui.text().includes("明細不完整"));
      assert.ok(ui.main());
      assert.doesNotMatch(ui.text(), /舊預覽|restricted-ref|目前沒有調查/);
      assert.ok(!ui.find("input") && !ui.button("重送原請求"));
      ui.button("查原案件").click();
      await until(() => ui.button("重送原請求"));
      ui.button("重送原請求").click();
      await until(() => ui.text().includes("作業已記錄") && ui.text().includes("明細不完整"));
      assert.ok(!ui.button("重送原請求") && !ui.find("input"));
      ui.button("重試").click();
      await until(() => ui.text().includes("尚未讀到"));
      assert.ok(!ui.find("input"));
      ui.button("重試").click();
      await until(() => ui.find("input") && !ui.find("input").disabled);
      assert.match(ui.text(), /版本 7/);
      assert.deepEqual(commands, [commands[0], commands[0]]);
      assert.equal(ui.evidencePosts().length, 1);
    });
  }

  for (const route of ["manual", "mount", "wrong-case", "wrong-tenant", "late"]) {
    test(`partial GET conflict floor, review=${review}, route=${route}`, async t => {
      const late = Promise.withResolvers();
      const trusted = route === "manual" || route === "mount";
      let reads = 0;
      const versions = [];
      const ui = await mount(t, req => {
        if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
        if (req.method === "POST") {
          versions.push(req.headers.get("If-Match"));
          return versionConflict(original + 1);
        }
        if (++reads === 2) {
          const partial = partialCase(snapshot(6), ["actions"]);
          if (route === "wrong-case") partial.id = "other";
          if (route === "wrong-tenant") partial.tenant_id = "other";
          return route === "late" ? late.promise : Response.json(partial);
        }
        return Response.json(snapshot(reads === 1 ? original : reads === 3 || !trusted ? original + 1 : 6));
      }, { as: review ? "supervisor" : "officer" });
      await send(ui);
      const reload = () => ui.button("重載並檢視差異") ?? ui.button("重試");
      await until(reload);
      if (route !== "mount") reload().click();
      if (trusted) {
        if (route === "mount") {
          ui.window.location.hash = "/aml/cases/case-2";
          await until(() => ui.text().includes("案件 case-2"));
          ui.window.location.hash = "/aml/cases/case-1";
        }
        await until(() => reads === 2 && /明細不完整|讀取失敗|重讀案件失敗/.test(ui.text()) && reload() && !reload().disabled);
        assert.doesNotMatch(ui.text(), /舊預覽|restricted-ref/);
        reload().click();
        await until(() => ui.text().includes("尚未取得") || ui.button("確認差異並使用新版"));
        assert.ok(!ui.button("確認差異並使用新版") && !ui.find("input"));
        assert.match(ui.text(), /目前版本：6/);
        reload().click();
      } else {
        if (route === "late") await until(() => reads === 2);
        else await until(() => ui.text().includes("無權限"));
        await returnToCase(ui);
        if (route === "late") {
          late.resolve(Response.json(partialCase(snapshot(6), ["actions"])));
          await delay(20);
          await returnToCase(ui);
        }
      }
      await until(() => ui.button("確認差異並使用新版"));
      const latest = trusted ? 6 : original + 1;
      assert.ok(ui.text().includes(`原送出版本 ${original}，目前版本 ${latest}`));
      assert.equal(ui.evidencePosts().length, 1);
      ui.button("確認差異並使用新版").click();
      await send(ui);
      await until(() => versions.length === 2);
      assert.deepEqual(versions, [`"${original}"`, `"${latest}"`]);
    });
  }
}

for (const review of [false, true]) {
  test(`partial GET on initial load and after first success, review=${review}`, async t => {
    let reads = 0;
    let posts = 0;
    const ui = await mount(t, req => {
      if (req.method === "POST") {
        posts++;
        return Response.json(review ? clearance(10) : baseCase("case-1", { version: 5, restricted_evidence_ids: ["evidence-1"] }), { headers: { ETag: '"5"' } });
      }
      const value = baseCase("case-1", { version: [4, 3, 4, 6, 5, 6][reads++],
        state: review ? "escalated" : "open", allowed_actions: [review ? "decide_aml_case" : "add_aml_case_action"] });
      return Response.json(reads === 1 || reads === 4 ? partialCase(value, details) : value);
    }, { as: review ? "supervisor" : "officer" });
    for (const version of [4, 6]) {
      await until(() => ui.text().includes("明細不完整"));
      assert.equal(ui.text().includes("作業已記錄"), version === 6);
      assert.ok(!ui.find("input") && !ui.button("重送原請求"));
      ui.button("重試").click();
      await until(() => ui.text().includes("尚未讀到"));
      assert.ok(!ui.find("input"));
      ui.button("重試").click();
      await until(() => ui.find("input") && !ui.find("input").disabled);
      assert.ok(ui.text().includes(`版本 ${version}`));
      if (version === 4) {
        ui.fillReason("合成直接送出");
        ui.button(review ? "退回補正" : "送出調查作業").click();
      }
    }
    assert.equal(posts, 1);
    assert.equal(ui.evidencePosts().length, 1);
  });

  test(`partial GET on unknown re-entry requires fresh authorization, review=${review}`, async t => {
    const ui = await lostCommand(t, review, (snapshot, n) => {
      if (n === 2) return Response.json(partialCase(snapshot(6), details));
      if (n === 3) return Response.json({ ...snapshot(6), allowed_actions: [] });
      return Response.json(snapshot(n === 4 ? 6 : 7));
    }, () => Response.json(review ? clearance(7) : recordReceipt(4)));
    ui.window.location.hash = "/aml/cases/case-2";
    await until(() => ui.text().includes("案件 case-2"));
    ui.window.location.hash = "/aml/cases/case-1";
    await until(() => ui.text().includes("明細不完整"));
    assert.ok(!ui.button("重送原請求") && !ui.find("input"));
    ui.button("查原案件").click();
    await until(() => ui.text().includes("版本 6") && ui.button("查原案件"));
    assert.ok(!ui.button("重送原請求") && !ui.find("input"));
    ui.button("查原案件").click();
    await until(() => ui.button("重送原請求"));
    ui.button("重送原請求").click();
    await until(() => ui.text().includes("作業已記錄") && ui.text().includes("版本 7"));
    assert.deepEqual(ui.commands, [ui.commands[0], ui.commands[0]]);
    assert.equal(ui.evidencePosts().length, 1);
  });
}

function recordReceipt(version) {
  return baseCase("case-1", { version, restricted_evidence_ids: ["evidence-1"] });
}

function escalationReceipt(value) {
  return { ...partialCase(value, [...details, "policy_status"]), state: "escalated",
    restricted_evidence_ids: ["restricted-ref", "evidence-1"] };
}

function clearance(version, decision = "pending") {
  return { id: "clearance-1", version, tenant_id: "tenant-1", customer_id: "customer-1", application_id: "application-1",
    created_at: "2026-12-10T00:00:00Z", updated_at: "2026-12-10T00:00:00Z", allowed_actions: [],
    policy_version: "synthetic", decision, decided_at: null, expires_at: null };
}

for (const review of [false, true]) {
  const original = review ? 4 : 3;
  const action = review ? "退回補正" : "送出調查作業";
  const snapshot = version => baseCase("case-1", { version, state: review ? "escalated" : "under_review",
    allowed_actions: [review ? "decide_aml_case" : "add_aml_case_action"] });
  const receipt = () => review ? clearance(12) : escalationReceipt(snapshot(4));
  const replay = value => Response.json(value, { headers: { "Idempotency-Replayed": "true" } });
  const send = ui => {
    if (!review) ui.chooseInvestigation("escalate");
    ui.fillReason("合成復原");
    ui.button(action).click();
  };
  async function open(t, read, post) {
    const commands = [];
    let reads = 0;
    const ui = await mount(t, req => {
      if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
      if (req.method === "GET") return read(++reads);
      commands.push([req.url, req.body, req.headers.get("Idempotency-Key"), req.headers.get("If-Match")]);
      return post(commands.length);
    }, { as: review ? "supervisor" : "officer" });
    await until(() => ui.find("input") || ui.button("重試"));
    return { ...ui, commands };
  }
  const lost = () => { throw new TypeError("lost receipt"); };
  const readCase = n => Response.json(snapshot(n === 1 ? original : 6));
  async function query(ui) {
    send(ui);
    await until(() => ui.button("查原案件"));
    ui.button("查原案件").click();
    await until(() => ui.text().includes("版本 6") && ui.button("重送原請求"));
  }
  for (const source of ["manual", "remount", "replay"]) {
    for (const status of [401, 403, 404]) {
      test(`HTTP denial before stale read ${source} ${status} review=${review}`, async t => {
        const denied = () => status === 403 ? problem(status) : new Response(null, { status });
        let read = readCase;
        const expected = source === "replay" ? 2 : 1;
        const ui = await open(t, n => read(n), n => {
          if (n === 1) return lost();
          return n === expected ? denied() : replay(receipt());
        });
        await query(ui);
        read = denied;
        if (source === "remount") await returnToCase(ui);
        else ui.button(source === "manual" ? "查原案件" : "重送原請求").click();
        await until(() => ui.text().includes("無權限"));
        assert.ok(!ui.button("重送原請求"));

        read = () => Response.json(snapshot(original));
        await returnToCase(ui);
        await until(() => ui.text().includes("已知版本 6") && ui.button("查原案件"));
        ui.button("重送原請求")?.click();
        await delay(20);
        assert.equal(ui.commands.length, expected);
        assert.ok(!ui.button("重送原請求") && !ui.find("input"));
        read = () => Response.json(partialCase(snapshot(6), ["actions"]));
        ui.button("查原案件").click();
        await until(() => ui.text().includes("明細不完整"));
        assert.ok(!ui.button("重送原請求"));
        read = () => Response.json(snapshot(original));
        ui.button("查原案件").click();
        await until(() => ui.text().includes("已知版本 6"));
        assert.ok(!ui.button("重送原請求"));
        read = () => { throw new TypeError("offline"); };
        ui.button("查原案件").click();
        await until(() => ui.text().includes("重讀案件失敗"));
        assert.ok(!ui.button("重送原請求"));

        read = readCase;
        ui.button("查原案件").click();
        await until(() => ui.button("重送原請求"));
        ui.button("重送原請求").click();
        await until(() => ui.text().includes("作業已記錄"));
        assert.deepEqual(ui.commands, Array(expected + 1).fill(ui.commands[0]));
        assert.equal(ui.evidencePosts().length, 1);
      });
    }
  }

  async function tryNew(ui) {
    if (ui.find("input") && !ui.find("input").disabled) send(ui);
    await delay(25);
  }

  test(`worklist summary needs ownership before upload, review=${review}`, async t => {
    const ui = await open(t, n => n === 1 ? Response.json({ ...snapshot(original), tenant_id: undefined,
      application_id: undefined, customer_id: undefined }) : readCase(n), lost);
    assert.ok(ui.find("#aml-case-detail-title") && ui.button(action).disabled);
    ui.button(action).click();
    assert.equal(ui.evidencePosts().length, 0);
    ui.button("重試").click();
    await until(() => ui.find("input") && !ui.find("input").disabled);
    assert.match(ui.text(), /版本 6/);
  });

  for (const field of ["tenant_id", "application_id", "customer_id", "id", "version"]) {
    test(`unverified direct receipt ${field}, review=${review}`, async t => {
      const bad = { ...receipt(), [field]: ["id", "version"].includes(field) ? undefined : "PRIVATE" };
      const ui = await open(t, readCase, n => n === 1
        ? Response.json(bad, { headers: { ETag: '"99"' } }) : replay(receipt()));
      send(ui);
      await until(() => ui.button("重送原請求") || ui.text().includes("作業已記錄"));
      assert.doesNotMatch(ui.text(), /作業已記錄|PRIVATE|操作失敗/);
      ui.button("重送原請求").click();
      await until(() => ui.text().includes("版本 6") && ui.find("input") && !ui.find("input").disabled);
      assert.deepEqual(ui.commands, [ui.commands[0], ui.commands[0]]);
      assert.equal(ui.evidencePosts().length, 1);
    });
  }

  for (const mode of ["other case", "correct", "lost", "403"]) {
    test(`review matrix receipt ${mode}, review=${review}`, async t => {
      const other = review ? { ...receipt(), id: "clearance-2", application_id: "PRIVATE-B", customer_id: "customer-2" }
        : { ...receipt(), id: "case-2", evidence_previews: [{ asset_id: "restricted-ref", text: "PRIVATE-B" }] };
      const ui = await open(t, readCase, n => {
        if (n === 1 || mode === "lost") return lost();
        if (mode === "403") return problem(403);
        return replay(mode === "other case" && n === 2 ? other : receipt());
      });
      await query(ui);
      ui.button("重送原請求").click();
      await until(() => ui.commands.length === 2 && /作業已記錄|結果尚未確認|無權限/.test(ui.text()));
      assert.doesNotMatch(ui.text(), /PRIVATE-B/);
      if (mode === "403") {
        assert.match(ui.text(), /無權限/);
        assert.ok(!ui.find("input") && !ui.button("重送原請求"));
      } else if (mode === "correct") {
        await until(() => ui.find("input") && !ui.find("input").disabled);
        assert.match(ui.text(), /作業已記錄/);
      } else {
        await tryNew(ui);
        assert.equal(ui.commands.length, 2);
        assert.doesNotMatch(ui.text(), /作業已記錄/);
        assert.ok(ui.button("重送原請求"));
        if (mode === "other case") {
          ui.button("重送原請求").click();
          await until(() => ui.text().includes("作業已記錄"));
        }
      }
      assert.deepEqual(ui.commands, Array(mode === "other case" ? 3 : 2).fill(ui.commands[0]));
      assert.equal(ui.evidencePosts().length, 1);
    });
  }

  for (const mode of ["initial", "query", "422"]) {
    test(`review matrix status ${mode}, review=${review}`, async t => {
      const ui = await open(t, readCase, mode === "422" ? () => problem(422) : lost);
      if (mode === "query") await query(ui);
      else send(ui);
      await until(() => ui.button("查原案件") || ui.text().includes("操作失敗"));
      if (mode === "422") {
        assert.match(ui.text(), /操作失敗/);
        assert.ok(!ui.button("重送原請求"));
      } else {
        assert.match(ui.text(), /未確認/);
        assert.doesNotMatch(ui.text(), /操作失敗/);
      }
    });
  }

  for (const route of ["initial", "conflict", "success", "partial", "partial reentry"]) {
    for (const stale of [true, false]) {
      test(`review matrix floor ${route}, stale=${stale}, review=${review}`, async t => {
        let returning = false;
        const ui = await open(t, n => {
          if (returning) return Response.json(snapshot(stale ? original : 6));
          if (route === "initial") return versionConflict(6);
          if (route.startsWith("partial")) return n === 1
            ? Response.json(partialCase(snapshot(original), ["actions"])) : versionConflict(6);
          return readCase(n);
        }, n => {
          if (returning) return problem(422);
          if (route === "conflict") return versionConflict(6);
          return n === 1 ? lost() : replay(receipt());
        });
        if (route.startsWith("partial")) {
          ui.button("重試").click();
          await until(() => ui.text().includes("讀取失敗"));
        } else if (route === "conflict") {
          send(ui);
          await until(() => ui.button("重載並檢視差異"));
          ui.button("重載並檢視差異").click();
          await until(() => ui.button("確認差異並使用新版"));
          ui.button("確認差異並使用新版").click();
        } else if (route === "success") {
          send(ui);
          await until(() => ui.button("重送原請求"));
          ui.button("重送原請求").click();
          await until(() => ui.text().includes("作業已記錄"));
        }
        const posts = ui.commands.length;
        const uploads = ui.evidencePosts().length;
        if (!ui.button("重試")) await until(() => ui.find("input") && !ui.find("input").disabled);
        returning = true;
        if (route === "initial" || route === "partial") ui.button("重試").click();
        else {
          ui.window.location.hash = "/aml/cases/case-2";
          await until(() => ui.text().includes("案件 case-2"));
          ui.window.location.hash = "/aml/cases/case-1";
        }
        await until(() => /尚未讀到|案件 case-1/.test(ui.text()));
        await tryNew(ui);
        assert.equal(ui.evidencePosts().length, uploads + Number(!stale));
        assert.equal(ui.commands.length, posts + Number(!stale));
        if (stale) assert.ok(ui.button("重試") && !ui.find("input") && !ui.button("確認差異並使用新版"));
        else assert.equal(ui.commands.at(-1)[3], '"6"');
      });
    }
  }

  for (const mode of ["identity", "late", "revoked", "tenant", "case"]) {
    test(`review matrix isolation ${mode}, review=${review}`, async t => {
      const late = Promise.withResolvers();
      const ui = await open(t, n => {
        if (n === 1) return readCase(n);
        if (mode === "identity") return Response.json(snapshot(2));
        if (mode === "late") return n === 2 ? late.promise : readCase(n);
        if (mode === "revoked") return Response.json({ ...snapshot(6), allowed_actions: [] });
        return Response.json({ ...snapshot(9), [mode === "tenant" ? "tenant_id" : "id"]: "PRIVATE" });
      }, lost);
      send(ui);
      await until(() => ui.button("查原案件"));
      if (mode === "identity") {
        const select = ui.window.document.querySelector(".identity select");
        select.value = review ? "officer" : "supervisor";
        select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
        await until(() => ui.text().includes("版本 2"));
      } else {
        ui.button("查原案件").click();
        if (mode === "late") {
          await until(() => ui.gets().length === 2);
          await returnToCase(ui);
          late.resolve(versionConflict(99));
          await delay(25);
          assert.ok(ui.button("重送原請求"));
        } else await until(() => /無權限|版本 6/.test(ui.text()));
      }
      if (mode !== "late") assert.ok(!ui.button("重送原請求"));
      assert.doesNotMatch(ui.text(), /PRIVATE|作業已記錄/);
      assert.equal(ui.commands.length, 1);
    });
  }
}

const outcomes = {
  escalate: ["escalated", "under_review"],
  request_edd: ["under_review", "escalated"],
  record_investigation: ["under_review", "under_review"],
  approve: ["approved", "pending", "核定解除"],
  deny: ["denied", "approved", "核定限制"],
  request_information: ["pending", "approved", "退回補正"],
};
for (const [kind, [expected, wrong, label]] of Object.entries(outcomes)) {
  const version = label ? 4 : 3;
  const snapshot = v => baseCase("case-1", { version: v, state: label ? "escalated" : "under_review",
    allowed_actions: [label ? "decide_aml_case" : "add_aml_case_action"] });
  const send = ui => {
    if (!label) ui.chooseInvestigation(kind);
    ui.fillReason("synthetic_probe");
    ui.button(label ?? "送出調查作業").click();
  };
  const receipt = valid => label ? { ...clearance(12), decision: valid ? expected : wrong }
    : { ...snapshot(version + 1), state: valid ? expected : wrong,
      restricted_evidence_ids: [!valid && kind === "record_investigation" ? "other" : "evidence-1"] };
  for (const replay of [false, true]) {
    test(`same case contradictory ${kind} replay=${replay}`, async t => {
      const commands = [];
      const ui = await mount(t, req => {
        if (req.method === "GET") return Response.json(snapshot(commands.length ? 6 : version));
        commands.push([req.url, req.body, req.headers.get("Idempotency-Key"), req.headers.get("If-Match")]);
        if (replay && commands.length === 1) throw new TypeError("lost");
        const valid = commands.length === (replay ? 3 : 2);
        return Response.json(receipt(valid), { headers: valid || replay ? { "Idempotency-Replayed": "true" } : { ETag: '"99"' } });
      }, { as: label ? "supervisor" : "officer" });
      await until(() => ui.find("input"));
      send(ui);
      if (replay) {
        await until(() => ui.button("查原案件"));
        ui.button("查原案件").click();
        await until(() => ui.text().includes("版本 6") && ui.button("重送原請求"));
        ui.button("重送原請求").click();
      }
      await until(() => commands.length === (replay ? 2 : 1) && /作業已記錄|結果尚未確認/.test(ui.text()));
      assert.doesNotMatch(ui.text(), /作業已記錄/);
      assert.ok(ui.button("重送原請求") && ui.find("input").disabled);
      const [url, body, key, match] = commands[0];
      assert.equal(url, path("case-1") + (label ? "/decision" : "/actions"));
      assert.ok(key);
      assert.equal(match, `"${version}"`);
      assert.deepEqual(JSON.parse(body), label
        ? { decision: kind, risk_level: kind === "deny" ? "high" : "standard", reason_code: "synthetic_probe", restricted_evidence_ids: ["evidence-1"] }
        : { action: kind, reason_code: "synthetic_probe", restricted_note_asset_id: "evidence-1" });
      ui.button("重送原請求").click();
      await until(() => ui.text().includes("作業已記錄") && ui.find("input")?.disabled === false);
      assert.deepEqual(commands, Array(replay ? 3 : 2).fill(commands[0]));
      assert.equal(ui.evidencePosts().length, 1);
    });
  }

  if (kind === "request_edd" || kind === "approve") {
    test(`contradictory receipt before actual 412 for ${kind}`, async t => {
      const commands = [];
      const ui = await mount(t, req => {
        if (req.method === "GET") return Response.json(snapshot(commands.length ? version + 1 : version));
        commands.push([req.url, req.body, req.headers.get("Idempotency-Key"), req.headers.get("If-Match")]);
        if (commands.length === 1) throw new TypeError("lost 412");
        if (commands.length === 2) return Response.json(receipt(false), { headers: { "Idempotency-Replayed": "true" } });
        return versionConflict(version + 1);
      }, { as: label ? "supervisor" : "officer" });
      await until(() => ui.find("input"));
      send(ui);
      await until(() => ui.button("查原案件"));
      ui.button("查原案件").click();
      await until(() => ui.text().includes(`版本 ${version + 1}`) && ui.button("重送原請求"));
      ui.button("重送原請求").click();
      await until(() => commands.length === 2 && /作業已記錄|結果尚未確認/.test(ui.text()));
      assert.doesNotMatch(ui.text(), /作業已記錄/);
      assert.ok(ui.find("input").disabled);
      ui.button("重送原請求").click();
      await until(() => ui.button("重載並檢視差異"));
      ui.button("重載並檢視差異").click();
      await until(() => ui.button("確認差異並使用新版"));
      assert.ok(ui.text().includes(`原送出版本 ${version}，目前版本 ${version + 1}`));
      assert.ok(!ui.find("input") && !ui.button("重送原請求"));
      assert.deepEqual(commands, Array(3).fill(commands[0]));
      assert.equal(ui.evidencePosts().length, 1);
    });
  }

  if (!["escalate", "request_information"].includes(kind)) continue;
  for (const route of ["manual", "remount"]) {
    for (const partial of [false, true]) {
      test(`revoked before stale read ${kind} ${route} partial=${partial}`, async t => {
        const commands = [];
        const revoked = { ...snapshot(version + 1), state: label ? "under_review" : "escalated",
          allowed_actions: [label ? "add_aml_case_action" : "decide_aml_case"] };
        if (partial) delete revoked.actions;
        let current = snapshot(version);
        const ui = await mount(t, req => {
          if (req.url === path("case-2")) return Response.json(baseCase("case-2"));
          if (req.method === "GET") {
            if (!current) throw new TypeError("offline");
            return Response.json(current);
          }
          commands.push([req.url, req.body, req.headers.get("Idempotency-Key"), req.headers.get("If-Match")]);
          if (commands.length === 1) throw new TypeError("lost");
          if (current.version === version) return problem(403);
          return Response.json(receipt(true), { headers: { "Idempotency-Replayed": "true" } });
        }, { as: label ? "supervisor" : "officer" });
        await until(() => ui.find("input"));
        send(ui);
        await until(() => ui.button("查原案件"));
        current = revoked;
        ui.button("查原案件").click();
        await until(() => ui.text().includes(partial ? "案件明細不完整" : `版本 ${version + 1}`) && ui.button("查原案件"));
        assert.ok(!ui.button("重送原請求"));
        current = snapshot(version);
        if (route === "manual") ui.button("查原案件").click();
        else await returnToCase(ui);
        await until(() => ui.text().includes("查原僅取得舊版") && ui.button("查原案件"));
        ui.button("重送原請求")?.click();
        await delay(20);
        assert.equal(commands.length, 1);
        assert.ok(!ui.button("重送原請求") && !ui.find("input"));
        assert.equal(ui.evidencePosts().length, 1);
        current = null;
        ui.button("查原案件").click();
        await until(() => ui.text().includes("重讀案件失敗") && ui.button("查原案件"));
        assert.ok(!ui.button("重送原請求"));
        current = snapshot(version + 1);
        ui.button("查原案件").click();
        await until(() => ui.button("重送原請求"));
        ui.button("重送原請求").click();
        await until(() => ui.text().includes("作業已記錄"));
        assert.deepEqual(commands, [commands[0], commands[0]]);
        assert.equal(ui.evidencePosts().length, 1);
      });
    }
  }
  for (const mode of ["503", "network", "older"]) {
    test(`unknown reread ${mode} ${kind}`, async t => {
      let reads = 0;
      const commands = [];
      const ui = await mount(t, req => {
        if (req.method === "POST") {
          commands.push([req.url, req.body, req.headers.get("Idempotency-Key"), req.headers.get("If-Match")]);
          if (commands.length === 1) throw new TypeError("lost");
          return Response.json(receipt(true), { headers: { "Idempotency-Replayed": "true" } });
        }
        reads++;
        if (reads === 3 && mode === "503") return problem(503);
        if (reads === 3 && mode === "network") throw new TypeError("offline");
        return Response.json({ ...snapshot(reads === 1 || reads === 3 ? version : 6),
          actions: reads === 2 || reads === 3 ? [{ id: "a", action: "escalate", reason_code: "PRIVATE",
            actor_id: "officer", occurred_at: "2026-12-15T05:00:00Z" }] : [] });
      }, { as: label ? "supervisor" : "officer" });
      await until(() => ui.find("input"));
      send(ui);
      await until(() => ui.button("查原案件"));
      ui.button("查原案件").click();
      await until(() => ui.text().includes("PRIVATE") && ui.button("查原案件"));
      ui.button("查原案件").click();
      await until(() => reads === 3 && /重讀案件失敗|舊版|目前階段：.*版本 [34]/.test(ui.text()));
      assert.match(ui.text(), /已知版本 6/);
      assert.doesNotMatch(ui.text(), /目前階段|PRIVATE|作業已記錄/);
      assert.ok(ui.button("重送原請求") && !ui.find("input"));
      ui.button("查原案件").click();
      await until(() => ui.text().includes("目前階段") && ui.text().includes("版本 6"));
      assert.doesNotMatch(ui.text(), /PRIVATE|舊版|重讀案件失敗/);
      assert.ok(ui.find("input").disabled);
      ui.button("重送原請求").click();
      await until(() => ui.text().includes("作業已記錄"));
      assert.deepEqual(commands, [commands[0], commands[0]]);
      assert.equal(ui.evidencePosts().length, 1);
    });
  }
}

for (const partial of [false, true]) {
  test(`authority between original and GET 412 floor, partial=${partial}`, async t => {
    const ui = await lostCommand(t, false, (snapshot, n) => {
      if (n === 2) return versionConflict(6);
      if (n === 3) {
        const revoked = { ...snapshot(5), allowed_actions: [] };
        if (partial) delete revoked.actions;
        return Response.json(revoked);
      }
      return Response.json(snapshot(n === 4 ? 3 : 6));
    }, () => Response.json(recordReceipt(4)));
    ui.button("查原案件").click();
    await until(() => ui.text().includes("已知版本 6"));
    ui.button("查原案件").click();
    await until(() => ui.text().includes(partial ? "明細不完整" : "舊版（版本 5）"));
    assert.ok(!ui.button("重送原請求"));
    ui.button("查原案件").click();
    await until(() => ui.text().includes("舊版（版本 3）"));
    ui.button("重送原請求")?.click();
    await delay(20);
    assert.equal(ui.commands.length, 1);
    ui.button("查原案件").click();
    await until(() => ui.button("重送原請求"));
    ui.button("重送原請求").click();
    await until(() => ui.text().includes("作業已記錄"));
    assert.deepEqual(ui.commands, [ui.commands[0], ui.commands[0]]);
    assert.equal(ui.evidencePosts().length, 1);
  });
}
