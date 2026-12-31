import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

// Exercise the real App, identity selection, UI-08 route and command handling.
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
const customer = "00000000-0000-0000-0000-00000000000a";
const other = "00000000-0000-0000-0000-00000000000b";
const path = id => `/api/v1/customers/${id}/portfolio-matching`;
const candidate = {
  portfolio_ref: "synthetic-a", listing_version: 17, name: "合成模型甲", market: "TW", risk_level: "high",
  risk_as_of: "2026-11-29T04:32:00Z", description_version: "desc-9", description: "合成說明",
  state: "needs_review", reason: "risk_snapshot_unavailable", offer: null,
};
const view = {
  version: 11, evaluation_version: 4, evaluated_at: "2026-12-12T02:20:00Z",
  state: "needs_review", reason: "clarification_required", stale: false, clarification_requested: false,
  rule_version: "rule-8", profile_version: "profile-6", assessment_ref: "00000000-0000-0000-0000-00000000001a",
  cohort: null, declined: false, handoff_id: null, history: [],
  candidates: [candidate, { ...candidate, portfolio_ref: "synthetic-b", listing_version: 23, name: "合成模型乙",
    risk_as_of: "2026-12-10T03:18:00Z", state: "excluded", reason: "market_restricted" }],
};
// A withdrawn result permits recovery from the drawer even though it is not stale.
const withdrawnRun = evaluation_version => ({
  evaluation_version, state: "no_match", rule_version: view.rule_version, evaluated_at: view.evaluated_at,
});
const withdrawn = { ...view, reason: "source_unavailable", candidates: [], history: [withdrawnRun(4)] };

// The drawer also reads its own clarification record. These cases cover the evaluation,
// so answer with an empty record of the same version and leave that read out of the request list.
const emptyRecord = (url, { version, evaluation_version, stale }) => Response.json({ customer_id: url.split("/")[4], version, evaluation_version,
  stale, profile_updated_at: null, profile_valid_until: null, progress: null, customer_profile: null, requirements: [], website_corrections: null,
  judgements: [], allowed_actions: [] });

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

const button = (root, label) => [...root.querySelectorAll("button")].find(node =>
  typeof label === "string" ? node.textContent === label : label.test(node.textContent));

async function mount(t, respond = () => Response.json(view)) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=reviewer#/suitability/assessments/synthetic-id",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const { document } = window;
  // JSDOM has no dialog top layer. Supply only the missing open/close primitives.
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () {
    this.open = false;
    this.dispatchEvent(new window.Event("close"));
  };
  const actor = { key: "reviewer", roles: ["suitability_reviewer"], label: "合成人員", actor_type: "human",
    actor_id: "reviewer", group: "合成", authorization: "synthetic-reviewer" };
  const requests = [];
  let evaluation = view;
  window.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M03", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [
      actor, { ...actor, key: "second", actor_id: "second", authorization: "synthetic-second" },
      { ...actor, key: "sales", actor_id: "sales", roles: ["sales"] },
    ] });
    if (url.includes("/clarification")) return emptyRecord(url, evaluation);
    const request = { url, method: init.method ?? "GET", headers: init.headers, body: init.body, signal: init.signal };
    requests.push(request);
    const response = await respond(request);
    if (response.ok) {
      const data = await response.clone().json().catch(() => null);
      if (data?.version) evaluation = data;
    }
    return response;
  };
  window.eval(script);
  const panel = () => document.querySelector('[aria-labelledby="matching-title"]');
  await until(panel);
  const lookup = (id = customer) => {
    const input = panel().querySelector("input");
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, id);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
    button(panel(), "查詢").click();
  };
  const dialog = () => document.querySelector("dialog[open]");
  const open = async () => {
    const trigger = button(panel(), /^檢視(需釐清事項|評估依據)$/);
    assert.ok(trigger, "UI-08 must expose the clarification drawer on the authorized matching result");
    trigger.focus();
    trigger.click();
    await until(dialog);
    await until(() => !dialog().querySelector('[data-state="loading"]'));
    return dialog();
  };
  lookup();
  await until(() => button(panel(), "重新整理"));
  return { window, document, requests, panel, lookup, dialog, open };
}

test("UI-08 opens the clarification drawer from the authorized evaluation without another request", async t => {
  const ui = await mount(t);
  assert.match(ui.panel().textContent, /合成模型甲.*合成模型乙/);
  const drawer = await ui.open();
  assert.match(drawer.textContent, /適合度釐清與重大變動處理/);
  assert.deepEqual(ui.requests.map(r => [r.method, r.url]), [["GET", path(customer)]]);
});

test("the pinned drawer header starts at the scroll edge without a work-item padding gap", async t => {
  const ui = await mount(t);
  const drawer = await ui.open();
  const header = drawer.querySelector("header");
  assert.equal(ui.window.getComputedStyle(drawer).paddingTop, "0px");
  const pinned = ui.window.getComputedStyle(header);
  assert.equal(pinned.position, "sticky");
  assert.equal(pinned.top, "0px");
  assert.equal(pinned.zIndex, "1");
});

async function dismiss(ui) {
  button(ui.dialog(), "關閉").click();
  await until(() => !ui.document.querySelector("dialog"));
}

test("editing the customer invalidates the drawer, a new lookup preserves focus and scroll on close and cancel", async t => {
  const ui = await mount(t);
  const { document, window } = ui;
  const root = document.getElementById("root");
  const field = ui.panel().querySelector("input");
  Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, other);
  field.dispatchEvent(new window.Event("input", { bubbles: true }));
  await until(() => !button(ui.panel(), "檢視需釐清事項"));
  assert.equal(field.value, other);
  assert.ok(!button(ui.panel(), "請求釐清"));
  assert.equal(ui.requests.length, 1);
  ui.lookup(customer.toUpperCase());
  await until(() => button(ui.panel(), "檢視需釐清事項"));
  const trigger = button(ui.panel(), "檢視需釐清事項");
  const screen = document.querySelector(".screen");
  screen.scrollLeft = 24;
  document.documentElement.scrollTop = 180;
  document.documentElement.style.overflow = "auto";
  for (const cancel of [false, true]) {
    const drawer = await ui.open();
    assert.ok(drawer.textContent.includes(customer) && !drawer.textContent.includes(other));
    assert.equal(document.activeElement, button(drawer, "關閉"));
    assert.equal(drawer.getAttribute("aria-modal"), "true");
    assert.equal(document.getElementById(drawer.getAttribute("aria-labelledby")).textContent, "適合度釐清與重大變動處理");
    assert.equal(trigger.getAttribute("aria-expanded"), "true");
    assert.ok(root.hasAttribute("inert") && !drawer.closest("[inert]"));
    for (const node of [field, document.querySelector(".identity select"), document.querySelector(".sidebar")]) {
      assert.equal(node.closest("[inert]"), root);
    }
    assert.equal(document.documentElement.style.overflow, "hidden");
    if (cancel) {
      drawer.dispatchEvent(new window.Event("cancel", { cancelable: true }));
      await until(() => !ui.dialog());
    } else await dismiss(ui);
    assert.ok(!root.hasAttribute("inert"));
    assert.equal(document.documentElement.style.overflow, "auto");
    assert.equal(document.activeElement, trigger);
    assert.equal(trigger.getAttribute("aria-expanded"), "false");
    assert.equal(field.value, customer.toUpperCase());
    assert.equal(screen.scrollLeft, 24);
    assert.equal(document.documentElement.scrollTop, 180);
    assert.deepEqual(ui.requests.map(r => r.url), [path(customer), path(customer)]);
  }
});

test("one evidence detail per candidate with actual versions and times, no guessed decisions or correction controls", async t => {
  const offer = { offer_version: "fixed-15", service_name: "合成方案", term_months: 12, amount: "100.00",
    currency: "TWD", billing_interval: "year" };
  const eligible = { ...candidate, portfolio_ref: "synthetic-c", name: "合成模型丙", state: "eligible",
    reason: "meets_versioned_rules", offer };
  const ui = await mount(t, () => Response.json({ ...view, state: "eligible", reason: "eligible_listings",
    candidates: [eligible, ...view.candidates] }));
  const drawer = await ui.open();
  assert.doesNotMatch(ui.panel().textContent, /風險資料不足|市場受限制|rule-8|上架版|desc-9|fixed-15|00000000001a/);
  assert.match(ui.panel().textContent, /合成方案.*TWD 100.00/);
  const facts = Object.fromEntries([...drawer.querySelectorAll("dt")].map(dt => [dt.textContent, dt.nextElementSibling.textContent]));
  assert.equal(facts["目前匹配資料版本"], "11");
  assert.equal(facts["Profile 版本"], view.profile_version);
  assert.equal(facts["適合度評估引用"], view.assessment_ref);
  assert.equal(facts["評估版本"], "4");
  assert.equal(facts["規則版本"], view.rule_version);
  assert.match(facts["評估時點"], /2026\/12\/12.*10:20:00.*臺北時間/);
  for (const name of ["網站更正案與最後回覆", "資料有效期限", "Profile 更新時點"]) {
    assert.equal(facts[name], "尚未取得");
  }
  assert.equal(facts["專業判斷結論"], "尚無紀錄");
  const rows = [...drawer.querySelectorAll("tbody tr")].map(row => row.textContent);
  assert.equal(rows.length, 3);
  assert.match(rows[0], /合成模型丙.*fixed-15.*符合資格.*符合該次評估規則/);
  assert.match(rows[1], /合成模型甲.*synthetic-a.*上架版 17.*說明版 desc-9.*12:32:00.*需釐清.*風險資料不足或已到期/);
  assert.match(rows[2], /合成模型乙.*synthetic-b.*上架版 23.*11:18:00.*已排除.*市場受限制/);
  assert.doesNotMatch(drawer.textContent, /等待客戶|服務終止|已終止|人工通過/);
  assert.equal(drawer.querySelector("input, textarea, select, a, [contenteditable]"), null);
  assert.deepEqual([...drawer.querySelectorAll("button")].map(b => b.textContent), ["關閉", "重新評估", "請求釐清"]);
  assert.ok(!button(drawer, "請求釐清").disabled);
  assert.doesNotMatch(JSON.stringify(ui.window.sessionStorage), /profile-6|rule-8|synthetic-a/);
});

test("historical and stale evidence stay read-only and keep the selected evaluation on dismissal", async t => {
  const run = { evaluation_version: 1, rule_version: "old-rule", evaluated_at: "2026-10-01T01:00:00Z", state: "no_match" };
  const history = [run];
  const ui = await mount(t, ({ url }) => Response.json(url.endsWith("?evaluation_version=1")
    ? { ...view, ...run, history, profile_version: "old-profile", reason: "no_eligible_listing",
      candidates: [{ ...candidate, state: "excluded", reason: "risk_outside_profile" }] }
    : { ...view, history, stale: true, reason: "evaluation_stale" }));
  const stale = await ui.open();
  assert.match(stale.textContent, /結果已過期.*唯讀.*不可供新申辦.*rule-8/);
  assert.deepEqual([...stale.querySelectorAll("button")].map(b => b.textContent), ["關閉"]);
  await dismiss(ui);
  assert.ok(!button(ui.panel(), "重新評估").disabled && button(ui.panel(), "請求釐清").disabled);
  button(ui.panel(), /^第 1 次/).click();
  await until(() => ui.panel().textContent.includes("歷史評估"));
  const old = await ui.open();
  assert.match(old.textContent, /歷史評估.*唯讀.*old-profile.*評估版本1.*old-rule.*無匹配.*超出有效風險範圍/);
  assert.doesNotMatch(old.textContent, /profile-6|rule-8|市場受限制|目前無可提供/);
  assert.deepEqual([...old.querySelectorAll("button")].map(b => b.textContent), ["關閉"]);
  await dismiss(ui);
  assert.ok(button(ui.panel(), /^第 1 次/).disabled && !button(ui.panel(), "重新評估"));
  assert.deepEqual(ui.requests.map(r => r.url), [path(customer), path(customer) + "?evaluation_version=1"]);
});

test("only a valid no_match is conclusive, 503 drops the drawer and missing sources are explicit", async t => {
  let current = { ...view, candidates: [], reason: "suitability_denied", state: "no_match" };
  const ui = await mount(t, () => current ? Response.json(current) : new Response(null, { status: 503 }));
  assert.match(ui.panel().textContent, /目前無可提供的合適組合/);
  const denied = await ui.open();
  assert.match(denied.textContent, /無匹配.*適合度未通過/);
  assert.ok(!button(denied, "請求釐清").disabled, "a disputed No Match can be clarified");
  await dismiss(ui);
  current = null;
  button(ui.panel(), "重新整理").click();
  await until(() => ui.panel().querySelector('[data-state="failed"]'));
  assert.match(ui.panel().textContent, /暫時無法評估.*503/);
  assert.doesNotMatch(ui.document.body.textContent, /無匹配|無可提供|適合度未通過|檢視評估依據/);
  current = { ...view, candidates: [], reason: "source_unavailable", assessment_ref: null, profile_version: null };
  button(ui.panel(), "重新載入").click();
  await until(() => button(ui.panel(), "檢視評估依據"));
  const unavailable = await ui.open();
  assert.match(unavailable.textContent, /Profile 版本尚未取得.*適合度評估引用尚未取得.*暫時無法評估.*來源暫不可用/);
  assert.doesNotMatch(ui.document.body.textContent, /無匹配|無可提供|適合度未通過|profile-6/);
  assert.ok(ui.requests.every(r => r.method === "GET"));
});

for (const [label, action] of [["請求釐清", "request_clarification"], ["重新評估", "evaluate"]]) {
  test(`${action} uses the original command, locks both actions on unknown and replays only the original key`, async t => {
    const posts = [];
    const ui = await mount(t, request => {
      if (request.method === "GET") {
        if (action === "evaluate") return Response.json(withdrawn);
        // The recorded clarification belongs to run 4. A later run can request its own.
        return Response.json(posts.length < 2 ? view : { ...view, version: 13, evaluation_version: 5 });
      }
      posts.push(request);
      if (posts.length === 1) return new Response(null, { status: 503 });
      const saved = action === "evaluate" ? view : { ...view, version: 12, clarification_requested: true };
      return Response.json(saved, { headers: { "Idempotency-Replayed": "true" } });
    });
    const send = button(await ui.open(), label);
    send.click();
    send.click();
    await until(() => button(ui.panel(), "查詢原筆"));
    assert.equal(ui.dialog(), null);
    assert.equal(posts.length, 1);
    const key = posts[0].headers.get("Idempotency-Key");
    assert.match(key, /^portfolio-matching:[a-f0-9-]+$/);
    assert.ok(ui.panel().textContent.includes(key));
    button(ui.panel(), "查詢原筆").click();
    await until(() => button(ui.panel(), "以原鍵重播"));
    const locked = await ui.open();
    assert.match(locked.textContent, /原請求結果未知/);
    assert.ok(!button(locked, "以原鍵重播"));
    for (const name of ["請求釐清", "重新評估"]) {
      assert.ok(button(locked, name).disabled);
      button(locked, name).click();
    }
    await dismiss(ui);
    assert.equal(posts.length, 1);
    assert.ok(ui.panel().textContent.includes(key) && button(ui.panel(), label).disabled);
    button(ui.panel(), "以原鍵重播").click();
    await until(() => posts.length === 2 && button(ui.panel(), label) && !button(ui.panel(), label).disabled);
    assert.deepEqual(ui.requests.map(r => r.method), ["GET", "POST", "GET", "GET", "POST", "GET"]);
    for (const post of posts) {
      assert.equal(post.url, path(customer) + "/evaluations");
      assert.equal(post.headers.get("If-Match"), '"11"');
      assert.equal(post.headers.get("Idempotency-Key"), key);
      assert.deepEqual(JSON.parse(post.body), { action });
    }
  });
}

test("confirmed clarification updates the matching version alone and a metrics outage leaves the evidence available", async t => {
  const ui = await mount(t, ({ url, method }) => {
    if (url.includes("/metrics?")) return new Response(null, { status: 503 });
    if (method === "POST") return Response.json({ ...withdrawn, version: 12, clarification_requested: true });
    return Response.json({ ...withdrawn, cohort: "2026-12/rule-8" });
  });
  await until(() => ui.panel().textContent.includes("暫時無法取得匹配統計"));
  button(await ui.open(), "請求釐清").click();
  await until(() => ui.panel().textContent.includes("已登記釐清"));
  assert.ok(!ui.dialog());
  const drawer = await ui.open();
  assert.match(drawer.textContent, /目前匹配資料版本12.*評估版本4.*規則版本rule-8.*已登記釐清/);
  assert.doesNotMatch(drawer.textContent, /等待客戶|服務終止|原請求結果未知/);
  assert.ok(button(drawer, "請求釐清").disabled && !button(drawer, "重新評估").disabled);
  assert.deepEqual(ui.requests.map(r => r.method), ["GET", "GET", "POST"]);
  assert.deepEqual(JSON.parse(ui.requests[2].body), { action: "request_clarification" });
});

test("412 comparison survives opening the drawer and never enables a fresh intent before confirmation", async t => {
  let current = view;
  const ui = await mount(t, ({ method }) => {
    if (method === "GET") return Response.json(current);
    current = { ...withdrawn, version: 13, evaluation_version: 5, history: [withdrawnRun(5)], clarification_requested: true };
    return new Response(null, { status: 412 });
  });
  button(await ui.open(), "請求釐清").click();
  await until(() => ui.panel().textContent.includes("412"));
  button(ui.panel(), "重新整理").click();
  await until(() => button(ui.panel(), "比較差異"));
  button(ui.panel(), "比較差異").click();
  await until(() => button(ui.panel(), "已核對最新版本"));
  const compared = await ui.open();
  assert.match(compared.textContent, /評估版本5.*已登記釐清.*版本衝突/);
  assert.doesNotMatch(compared.textContent, /等待客戶|舊版結論|服務終止/);
  assert.ok(button(compared, "請求釐清").disabled && button(compared, "重新評估").disabled);
  await dismiss(ui);
  button(ui.panel(), "已核對最新版本").click();
  await until(() => !button(ui.panel(), "重新評估").disabled);
  assert.ok(button(ui.panel(), "請求釐清").disabled);
  assert.equal(ui.requests.filter(r => r.method === "POST").length, 1);
});

function assertCleared(ui) {
  assert.ok(!ui.document.querySelector("dialog"), "drawer must be removed when access ends");
  assert.ok(!ui.document.querySelector("#root[inert]"));
  assert.doesNotMatch(ui.document.body.textContent, /profile-6|rule-8|合成模型甲|市場受限制|00000000001a/);
}

test("403 on a drawer command discards the result and the dialog", async t => {
  const ui = await mount(t, ({ method }) => method === "GET" ? Response.json(view) : new Response(null, { status: 403 }));
  button(await ui.open(), "請求釐清").click();
  await until(() => ui.panel().querySelector('[data-state="denied"]'));
  assertCleared(ui);
  assert.equal(ui.requests.length, 2);
});

test("a same-role metrics 403 arriving while the drawer is open revokes the whole matching view", async t => {
  const metrics = Promise.withResolvers();
  const ui = await mount(t, ({ url }) => url.includes("/metrics?")
    ? metrics.promise : Response.json({ ...view, cohort: "2026-12/rule-8" }));
  await ui.open();
  await until(() => ui.requests.length === 2);
  metrics.resolve(new Response(null, { status: 403 }));
  await until(() => ui.panel().querySelector('[data-state="denied"]') || ui.panel().querySelector('[role="alert"]'));
  assertCleared(ui);
  assert.ok(ui.panel().querySelector('[data-state="denied"]'));
});

test("switching reviewers tears down the open portal, and sales has no matching entry", async t => {
  const ui = await mount(t, ({ headers }) => Response.json(headers.get("Authorization") === "synthetic-second"
    ? { ...view, profile_version: "second-profile", rule_version: "second-rule", candidates: [], assessment_ref: null }
    : view));
  const select = ui.document.querySelector(".identity select");
  const switchTo = key => {
    // Force the shell transition even with the modal blocking user interaction.
    select.value = key;
    select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
  };
  await ui.open();
  const oldPanel = ui.panel();
  switchTo("second");
  await until(() => ui.panel() !== oldPanel);
  assertCleared(ui);
  assert.equal(ui.panel().querySelector("input").value, "");
  ui.lookup();
  await until(() => ui.panel().textContent.includes("second-profile"));
  const next = await ui.open();
  assert.match(next.textContent, /second-profile.*second-rule/);
  assert.doesNotMatch(next.textContent, /rule-8|合成模型甲|市場受限制/);
  switchTo("sales");
  await until(() => !ui.panel());
  assertCleared(ui);
  assert.doesNotMatch(ui.document.body.textContent, /second-profile|second-rule/);
  assert.equal(ui.requests.length, 2);
});

test("late customer responses cannot restore the previous drawer or revoke a different customer's result", async t => {
  const late = Promise.withResolvers();
  const metrics = Promise.withResolvers();
  const ui = await mount(t, ({ url, method }) => {
    if (url.includes("/metrics?")) return metrics.promise;
    if (method === "POST") return late.promise;
    if (url === path(other)) return Response.json({ ...view, profile_version: "other-profile", rule_version: "other-rule",
      assessment_ref: null, candidates: [], reason: "profile_incomplete" });
    return Response.json({ ...withdrawn, cohort: "2026-12/rule-8" });
  });
  const first = await ui.open();
  await until(() => ui.requests.length === 2);
  button(first, "重新評估").click();
  await until(() => ui.requests.length === 3);
  ui.lookup(other);
  await until(() => ui.panel().textContent.includes("other-profile"));
  assertCleared(ui);
  const next = await ui.open();
  assert.ok(ui.requests[1].signal.aborted && ui.requests[2].signal.aborted);
  metrics.resolve(new Response(null, { status: 403 }));
  late.resolve(Response.json({ ...view, version: 15, profile_version: "late-profile" }));
  await delay(30);
  assert.equal(ui.dialog(), next);
  assert.match(next.textContent, /other-profile.*other-rule/);
  assert.doesNotMatch(ui.document.body.textContent, /rule-8|合成模型甲|late-profile|無權限|結果未知/);
  assert.equal(ui.requests.length, 4);
});
