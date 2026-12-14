import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
import { JSDOM } from "jsdom";
import { stateBundle } from "./state-bundle.mjs";

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

test("shared recovery actions, focus, safe defaults and impact confirmation", async t => {
  const dom = new JSDOM('<div id="root"></div>', { runScripts: "outside-only" });
  t.after(() => dom.window.close());
  const { document } = dom.window;
  dom.window.eval((await stateBundle()).script);
  await until(() => document.querySelectorAll("[data-state]").length === 11);
  const state = kind => document.querySelector('[data-state="' + kind + '"]');
  assert.equal(state("loading").getAttribute("aria-busy"), "true");
  assert.match(state("empty").textContent, /待我決定.*10:01/);
  assert.match(state("failed").textContent, /舊資料.*09:00/);
  state("invalid").querySelector("button").click();
  assert.equal(document.activeElement.id, "reason");
  assert.equal(state("changed").querySelectorAll("button").length, 1);
  state("changed").querySelector("button").click();
  await until(() => state("changed").textContent.includes("期限已變更"));
  state("changed").querySelectorAll("button")[1].click();
  assert.equal(document.body.dataset.action, "apply");
  for (const [kind, action] of Object.entries({ empty: "clear", failed: "retry", denied: "transfer",
    pending: "query", unknown: "query", terminal: "new" })) {
    delete document.body.dataset.action;
    assert.equal(state(kind).querySelectorAll("button").length, 1);
    state(kind).querySelector("button").click();
    assert.equal(document.body.dataset.action, action);
  }
  assert.match(state("pending").textContent, /synthetic-1.*10:10.*10:30/);
  assert.match(state("unknown").textContent, /確認未成立前不可重送/);
  assert.match(state("returned").textContent, /不一致.*更正.*收到新版.*原審查/);
  assert.match(state("recovered").textContent, /項目甲.*項目乙.*09:00.*11:00/);
  assert.match(state("terminal").textContent, /已撤回.*10:30.*合成對象/);
  assert.equal(document.querySelectorAll("footer button").length, 1);
  let impact;
  dom.window.confirm = text => { impact = text; return false; };
  document.querySelector("footer button").click();
  assert.match(impact, /合成對象.*版本：3.*金額：不適用.*10:30.*停止交付/s);
  assert.equal(document.body.dataset.action, "new");
});

const item = { work_item_id: "case:1", title: "合成案件", source: "客服", reason: "交付待查", subject: "案件",
  work_type: "交付", workspace: "服務與客服", next_step: "查詢原筆", status: "waiting_external",
  correlation_reference: "synthetic-query", priority: "normal", due_at: null, open_path: "/finance/refunds",
  assigned_to_other: true, assignee: "00000000-0000-0000-0000-000000000002" };

test("built App recovery, role navigation, changed owner, draft and return context", async t => {
  const dist = new URL("../dist/", import.meta.url);
  const dom = new JSDOM(readFileSync(new URL("index.html", dist), "utf8"), {
    url: "https://example.invalid/admin/?as=synthetic#/work", pretendToBeVisual: true,
  });
  t.after(() => dom.window.close());
  for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement",
    "Element", "AbortController", "FormData"]) globalThis[key] = dom.window[key];
  window.scrollTo = ({ top }) => { window.scrollY = top; };
  const actor = { actor_id: "00000000-0000-0000-0000-000000000001", label: "合成人員", key: "synthetic",
    roles: ["platform_admin", "aml_officer"], authorization: "synthetic" };
  const second = { ...actor, key: "other", roles: ["service_agent"] };
  const refund = { id: "synthetic", state: "approval_pending", version: 1, allowed_actions: ["approve_refund"],
    requested_amount: { amount: "90", currency: "TWD" }, approved_amount: null, original_payment_id: "synthetic-original",
    allocations: [], prepared_by: "synthetic-maker" };
  const responses = [503, [item], 503, [item], [item], [], 403];
  const unexpected = [];
  globalThis.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor, second] });
    if (url === "/api/v1/finance/refunds/synthetic" && init.method === "GET") return Response.json(refund);
    if (url !== "/api/v1/work-items" || init.headers.get("Authorization") !== actor.authorization) unexpected.push(url);
    const value = responses.shift();
    return Array.isArray(value) ? Response.json({ items: value }) : Response.json({ code: "test" }, { status: value });
  };
  const find = selector => document.querySelector(selector);
  const show = selector => until(() => find(selector));
  const change = (target, value) => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(target), "value").set.call(target, value);
    target.dispatchEvent(new Event(target.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  };
  const script = new URL(find('script[type="module"]').src).pathname.replace("/admin/", "");
  await import(new URL(script, dist));
  await show('[data-state="failed"]');
  assert.equal(find('[data-state="empty"]'), null);
  const links = [...document.querySelectorAll(".workspace-nav a")];
  assert.equal(links.length, 13);
  assert.equal(new Set(links.flatMap(link => link.dataset.frames.split(" "))).size, 60);
  find('[data-state="failed"] button').click();
  await show("article");
  assert.match(find(".work-context").textContent, /被他人接手/);
  assert.match(find('[data-state="pending"]').textContent, /synthetic-query/);
  find(".worklist-controls button").click();
  await show('[data-state="failed"]');
  assert.match(find('[data-state="failed"]').textContent, /舊資料.*合成案件/);
  find('[data-state="failed"] button').click();
  await show("article");
  change(find(".worklist-controls input"), "案件");
  change(find(".worklist-controls select"), "waiting_external");
  change(find(".worklist-controls label:last-of-type select"), "priority");
  window.scrollY = 620;
  find("article > button").click();
  await show(".lookup input");
  find(".lookup button").click();
  await show('[data-state="invalid"]');
  find('[data-state="invalid"] button').click();
  assert.ok(document.activeElement === find(".lookup input"));
  change(find(".lookup input"), "synthetic-draft");
  let prompt;
  window.confirm = message => { prompt = message; return true; };
  await delay(20);
  find(".return-worklist").click();
  await show("article");
  assert.match(prompt, /保留草稿/);
  assert.equal(find(".worklist-controls input").value, "案件");
  assert.equal(find(".worklist-controls select").value, "waiting_external");
  assert.equal(find(".worklist-controls label:last-of-type select").value, "priority");
  assert.equal(window.scrollY, 620);
  assert.equal(document.activeElement.id, item.work_item_id);
  find("article > button").click();
  await show(".lookup input");
  assert.equal(find(".lookup input").value, "synthetic-draft");
  change(find(".identity select"), "other");
  await until(() => find(".lookup input")?.value === "");
  assert.equal(find('.workspace-nav a[href="#/aml/cases"]'), null);
  find(".workspace-nav a").click();
  await show('[data-state="empty"]');
  find(".worklist-controls button").click();
  await show('[data-state="denied"]');
  assert.equal(find("article"), null);
  assert.equal(find('[data-state="denied"] button'), null);
  const go = hash => { window.location.hash = hash; };
  go("/finance/refunds/synthetic");
  await show('input[name="reason"]');
  change(find('input[name="reason"]'), "draft-reason");
  change(find('input[name="evidence"]'), "synthetic-evidence");
  await delay(20);
  go("/finance/refunds");
  await show(".lookup input");
  go("/finance/refunds/synthetic");
  await show('input[name="reason"]');
  assert.equal(find('input[name="reason"]').value, "draft-reason");
  assert.equal(find('input[name="evidence"]').value, "synthetic-evidence");
  go("/finance/refunds");
  await show(".lookup input");
  refund.version++;
  go("/finance/refunds/synthetic");
  await show('input[name="reason"]');
  assert.equal(find('input[name="reason"]').value, "");
  refund.state = "approved";
  refund.allowed_actions = ["execute_refund"];
  refund.approved_amount = refund.requested_amount;
  find(".screen section > button").click();
  await show('fieldset button');
  await until(() => find("fieldset button")?.textContent.includes("PSP"));
  window.confirm = text => { prompt = text; return false; };
  find("fieldset button").click();
  assert.match(prompt, /synthetic-original.*版本：2.*90 TWD.*待 PSP 確認.*後果/s);
  refund.state = "reconciliation_required";
  find(".screen section > button").click();
  await show('[data-state="unknown"]');
  assert.equal(find("fieldset button"), null);
  assert.deepEqual(unexpected, []);
  assert.equal(responses.length, 0);
});
