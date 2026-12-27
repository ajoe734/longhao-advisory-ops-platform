import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import test from "node:test";
import { readdirSync, readFileSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { JSDOM } from "jsdom";
import { stateBundle } from "./state-bundle.mjs";

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

// jsdom's getComputedStyle does not resolve the `outline` shorthand, so the shared focus
// ring's cross-domain cascade win has to be proven by walking the built CSS bundle's own
// rules: match each rule's selector against the focused element, keep the highest-
// specificity (then latest-in-source-order) `outline` declaration, same as a browser would.
function selectorSpecificity(selector) {
  const idCount = (selector.match(/#[-\w]+/g) || []).length;
  const classCount = (selector.match(/\.[-\w]+/g) || []).length;
  const pseudoClassCount = (selector.match(/:(?!:)[-\w]+(\([^)]*\))?/g) || []).length;
  const stripped = selector
    .replace(/#[-\w]+/g, "")
    .replace(/\.[-\w]+/g, "")
    .replace(/:(?!:)[-\w]+(\([^)]*\))?/g, "")
    .replace(/::[-\w]+/g, " ");
  const typeCount = (stripped.match(/[a-zA-Z][-\w]*/g) || []).length;
  return [idCount, classCount + pseudoClassCount, typeCount];
}
function higherSpecificity(a, b) {
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] - b[i];
  return 0;
}
// A plain `selectorText.split(",")` breaks selectors with an internal comma, e.g.
// `:is(button, input, select)` (used by the shared control-sizing rule) — it must only
// split on commas outside any parentheses.
function splitSelectorList(selectorText) {
  const parts = [];
  let depth = 0, start = 0;
  for (let i = 0; i < selectorText.length; i++) {
    const char = selectorText[i];
    if (char === "(") depth++;
    else if (char === ")") depth--;
    else if (char === "," && depth === 0) { parts.push(selectorText.slice(start, i)); start = i + 1; }
  }
  parts.push(selectorText.slice(start));
  return parts.map(part => part.trim());
}
function winningDeclaration(sheet, element, property) {
  let winner = null, winnerSpec = [-1, -1, -1], order = 0, winnerOrder = -1;
  for (const rule of sheet.cssRules) {
    order++;
    const value = rule.style?.getPropertyValue(property);
    if (!rule.selectorText || !value) continue;
    for (const part of splitSelectorList(rule.selectorText)) {
      if (!element.matches(part)) continue;
      const spec = selectorSpecificity(part);
      if (higherSpecificity(spec, winnerSpec) > 0 || (higherSpecificity(spec, winnerSpec) === 0 && order > winnerOrder)) {
        winner = value; winnerSpec = spec; winnerOrder = order;
      }
    }
  }
  return winner;
}
function winningOutline(sheet, element) {
  return winningDeclaration(sheet, element, "outline");
}
// V/W: shared sizing and spacing tokens are declared once on `:root` and referenced via
// `var(--token)` everywhere else; jsdom's `getComputedStyle` keeps that reference literal
// (e.g. "var(--control-height)") instead of resolving it, and reports an *empty* string
// when no matching rule applies at all. Resolving against the bundle's own `:root` block
// lets a regression assert the real design-token pixel value (36px/6px/4px) rather than a
// hardcoded guess, and still fails loudly (empty string) when a selector stops matching.
function rootTokens(css) {
  const block = css.match(/:root\s*{([^}]*)}/)?.[1] ?? "";
  const tokens = new Map();
  for (const decl of block.split(";")) {
    const [name, value] = decl.split(":").map(part => part?.trim());
    if (name?.startsWith("--") && value) tokens.set(name, value);
  }
  return tokens;
}
function resolveToken(tokens, raw) {
  const ref = raw?.match(/^var\((--[-\w]+)\)$/)?.[1];
  return ref ? tokens.get(ref) ?? raw : raw;
}
// `mount()` loads the real built stylesheet via `dist/index.html`, so `getComputedStyle` here
// already reflects production selector matching (unlike the standalone `winningOutline` CSS
// walk used for `:focus-visible`). An unmatched control reports an *empty* min-height/
// border-radius; a matched one reports the literal `var(--token)` text, resolved below
// against the same stylesheet's `:root` block.
function assertSharedControlSized(el, label, css = builtCss(), win = window) {
  const tokens = rootTokens(css);
  const style = win.getComputedStyle(el);
  assert.equal(resolveToken(tokens, style.minHeight), tokens.get("--control-height"), `${label} lost shared control height`);
  assert.equal(resolveToken(tokens, style.borderRadius), tokens.get("--radius-md"), `${label} lost shared control radius`);
}
// `mount()` only parses `dist/index.html`; jsdom does not fetch the `<link>`-ed stylesheet
// itself, so any assertion that depends on real selector matching (getComputedStyle, the
// `winningDeclaration` CSS walk) needs the built CSS injected into `document.head` first.
function injectBuiltCss(css = builtCss()) {
  const style = document.createElement("style");
  style.textContent = css;
  document.head.appendChild(style);
  return css;
}
function builtCss() {
  const assets = new URL("../dist/assets/", import.meta.url);
  const file = readdirSync(assets).find(name => name.endsWith(".css"));
  return readFileSync(new URL(file, assets), "utf8")
    .replace(/var\(--focus-width\)/g, "2px").replace(/var\(--focus-color\)/g, "#145DAB");
}

test("shared recovery actions, focus, safe defaults and impact confirmation", async t => {
  const dom = new JSDOM('<div id="root"></div>', { runScripts: "outside-only" });
  t.after(() => dom.window.close());
  const { document } = dom.window;
  const fixture = await stateBundle();
  const style = document.createElement("style");
  style.textContent = fixture.css;
  document.head.appendChild(style);
  dom.window.eval(fixture.script);
  await until(() => document.querySelectorAll("[data-state]").length === 11);
  const state = kind => document.querySelector('[data-state="' + kind + '"]');
  assert.equal(state("loading").getAttribute("aria-busy"), "true");
  assert.match(state("empty").textContent, /待我決定.*10:01/);
  assert.match(state("failed").textContent, /舊資料.*09:00/);
  state("invalid").querySelector("button").click();
  assert.equal(document.activeElement.id, "reason");
  assert.equal(state("changed").querySelectorAll("button").length, 1);
  // T: the comparison panel must share the shared `worklist-state` sizing/style rule and
  // mark the compare action as primary (lh-btn-primary), matching every other state panel.
  assert.ok(state("changed").classList.contains("worklist-state"), "changed panel lost shared worklist-state sizing");
  assert.ok(state("changed").querySelector("button").classList.contains("primary"), "compare action is not the primary CTA");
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
  // W: `ActionBar`'s primary action renders in a `<footer class="work-actions">` outside
  // `.workbench`/`.worklist-state`; `.work-actions button` alone only carries primary colors
  // (styles.css `.work-actions button`), not the shared height/radius, unless it also matches
  // the shared sizing selector.
  assertSharedControlSized(document.querySelector("footer button"), "ActionBar primary action", fixture.css, dom.window);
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
    roles: ["platform_admin", "aml_officer", "cms_operator", "product_operator", "analyst", "delivery_operator",
      "sales_supervisor", "service_agent", "commission_operator", "internal_auditor"], authorization: "synthetic" };
  const second = { ...actor, key: "other", roles: ["service_agent"] };
  const responses = [503, [item], 503, [item], [item], [], 403];
  const unexpected = [];
  globalThis.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor, second] });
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
  assert.deepEqual(unexpected, []);
  assert.equal(responses.length, 0);
});

async function mount(t, roles, path, respond, activeRoles = [roles[0]]) {
  const dist = new URL("../dist/", import.meta.url);
  const dom = new JSDOM(readFileSync(new URL("index.html", dist), "utf8"), {
    url: "https://example.invalid/admin/?as=" + roles[0] + "#" + path, pretendToBeVisual: true,
  });
  t.after(() => dom.window.close());
  for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement",
    "Element", "AbortController", "FormData"]) globalThis[key] = dom.window[key];
  window.scrollTo = () => {};
  const actors = roles.map(key => ({ key, actor_id: key, roles: key === roles[0] ? activeRoles : [key], label: key, authorization: key }));
  globalThis.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ status: "ready",
      modules: ["M04", "M05", "M06", "M10", "M11", "M14"].map(module_id => ({ module_id, status: "loaded" })) });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: actors });
    return respond(url.replace("/api/v1", ""), init);
  };
  const script = new URL(find('script[type="module"]').src).pathname.replace("/admin/", "");
  await import(new URL(script + "?case=" + encodeURIComponent(t.name), dist));
  await until(() => find(".identity select"));
}

const find = selector => document.querySelector(selector);
const button = text => [...document.querySelectorAll("button")].find(node => node.textContent === text);
const change = (selector, value) => {
  const field = find(selector);
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, value);
  field.dispatchEvent(new Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
};

test("compliance supervisor opens the limited audit inbox without requesting raw events", async t => {
  const calls = [];
  await mount(t, ["compliance_supervisor"], "/work", (path, init) => {
    if (path === "/work-items") return Response.json({ items: [] });
    calls.push([path, init.headers.get("Authorization")]);
    return Response.json({ plans: [], reviewers: [], assignments: [], owners: [],
      access_inbox: [{ plan_id: "plan", version: 3, access_requests: [
        { id: "request", reason: "合成調閱", purpose: "internal_audit", scope: "restricted_aml" },
      ] }] });
  });
  find('.workspace-nav a[href="#/audit/evidence"]').click();
  await until(() => calls.length);
  assert.deepEqual(calls, [["/audit/workspace", "compliance_supervisor"]]);
  await until(() => button("核定調閱申請"));
  assert.equal(button("新增稽核計畫"), undefined);
});

test("single role landing pages follow source permissions", async t => {
  const routes = {
    product_operator: "/catalog", hr_supervisor: "/admin/access", control_remediation_owner: "/audit/evidence",
    compliance_supervisor: "/catalog", analyst: "/research/candidates", analyst_reviewer: "/research/candidates", marketing: "/compliance",
    commission_operator: "/commissions", finance_checker: "/finance/reconciliation", member: "/work",
  };
  await mount(t, Object.keys(routes), "/work", () => Response.json({ items: [] }));
  const visible = path => Boolean(find('.workspace-nav a[href="#' + path + '"]'));
  for (const [role, path] of Object.entries(routes)) {
    change(".identity select", role);
    await until(() => find(".identity select").value === role);
    assert.ok(visible(path), role);
    assert.equal(visible("/audit/evidence"), ["control_remediation_owner", "compliance_supervisor"].includes(role), role);
    assert.equal(visible("/catalog"), ["product_operator", "compliance_supervisor"].includes(role), role);
    assert.equal(visible("/aml/cases"), false);
    assert.equal(visible("/research/candidates"), ["analyst", "analyst_reviewer"].includes(role));
    assert.equal(visible("/research/candidates/decision-inbox"), false);
    if (role === "member") assert.equal(document.querySelectorAll(".workspace-nav a").length, 1);
  }
});

const reason = 'input[name="reason"]';
const evidence = 'input[name="evidence"]';
const amount = { amount: "90", currency: "TWD" };
async function refundPage(t) {
  const refund = { id: "refund1", customer_id: "customer1", contract_id: "contract1", original_payment_id: "payment1",
    state: "approval_pending", version: 1, allowed_actions: ["approve_refund"], requested_amount: amount,
    allocations: [], prepared_by: "maker" };
  const posts = [];
  const prompts = [];
  let accept = true;
  await mount(t, ["finance_checker", "finance_operator"], "/finance/refunds/refund1", async (path, init) => {
    if (init.method === "POST") {
      posts.push({ path, etag: init.headers.get("If-Match"), body: JSON.parse(init.body) });
      refund.allowed_actions = [];
      refund.state = "approved";
      return Response.json(refund);
    }
    assert.equal(path, "/finance/refunds/refund1/impact");
    await delay(45);
    const checker = init.headers.get("Authorization") === "finance_checker";
    return Response.json({ refund: checker ? refund : { ...refund, allowed_actions: [] },
      source: { payment_id: "payment1", original_payment: amount, settlements: [], recognitions: [] },
      approval_evidence_asset_ids: [] }, { headers: { ETag: '"' + refund.version + '"' } });
  });
  window.confirm = message => { prompts.push(message); return accept; };
  await until(() => find(reason));
  change(reason, "duplicate");
  change(evidence, "proof");
  return { refund, posts, prompts, decide: value => { accept = value; } };
}

async function refreshRefund() {
  button("重查進度").click();
  await until(() => find('[data-state="loading"]'));
  await until(() => !find('[data-state="loading"]'));
}

test("delayed refund refresh keeps only chosen same-version and same-actor drafts", async t => {
  const { refund, prompts, decide } = await refundPage(t);
  await refreshRefund();
  assert.equal(prompts.length, 1);
  assert.equal(find(reason).value, "duplicate");
  assert.equal(find(evidence).value, "proof");
  decide(false);
  await refreshRefund();
  assert.equal(find(reason).value, "");
  decide(true);
  change(reason, "old-version");
  refund.version++;
  await refreshRefund();
  assert.equal(find(reason).value, "");
  change(reason, "private");
  change(".identity select", "finance_operator");
  await until(() => document.body.textContent.includes("僅限具備權限"));
  assert.equal(find(reason), null);
  change(".identity select", "finance_checker");
  await until(() => find(reason));
  assert.equal(find(reason).value, "");
});

test("checker approval confirms impact before POST and clears submitted draft", async t => {
  const { refund, prompts, posts, decide } = await refundPage(t);
  decide(false);
  button("送出覆核決定").click();
  await delay(10);
  assert.equal(prompts.length, 1);
  assert.match(prompts[0], /refund1.*payment1.*customer1.*版本：1.*90 TWD.*有效日：.*後果：.*PSP/s);
  assert.deepEqual(posts, []);
  decide(true);
  button("送出覆核決定").click();
  await until(() => document.body.textContent.includes("已核准，待送出"));
  assert.deepEqual(posts, [{ path: "/finance/refunds/refund1/approval", etag: '"1"',
    body: { decision: "approve", reason_code: "duplicate", evidence_asset_ids: ["proof"] } }]);
  assert.equal(prompts.length, 2);
  assert.equal(find("fieldset button"), null);
  refund.state = "reconciliation_required";
  await refreshRefund();
  assert.ok(find('[data-state="unknown"]'));
  assert.equal(find("fieldset button"), null);
});

async function reconciliationPage(t, path) {
  const sources = [];
  const rows = ["first", "second", "third"].map(id => ({ id, version: 1, state: "open",
    difference_type: "amount_mismatch", expected_amount: amount, actual_amount: amount,
    difference_amount: { amount: { first: "1", second: "2", third: "3" }[id], currency: "TWD" },
    allowed_actions: ["resolve_reconciliation_item"] }));
  await mount(t, ["finance_checker"], path, async url => {
    if (url === "/work-items") return Response.json({ items: rows.map(({ id }) => ({
      ...item, work_item_id: "finance-reconciliation:" + id, title: id, status: "in_progress",
      assigned_to_other: false, open_path: "/finance/reconciliation?item=" + id,
    })) });
    if (url === "/internal/platform/world/assets") return Response.json({ asset_id: "synthetic-asset" }, { status: 201 });
    if (url.includes("?limit=30")) return Response.json(url.includes("cursor=next")
      ? { items: rows.slice(2) } : { items: rows.slice(0, 2), next_cursor: "next" });
    const id = url.match(/^\/finance\/reconciliation-items\/([^/]+)\/source$/)?.[1];
    sources.push(id);
    await delay(45);
    const row = rows.find(row => row.id === id);
    if (!row) return Response.json({ code: "case-" + id }, { status: Number(id) });
    return Response.json({ item: row }, { headers: { ETag: '"' + row.version + '"' } });
  });
  return { sources, rows };
}

test("work opens the selected source beyond page one and returns to the exact row", async t => {
  const { sources } = await reconciliationPage(t, "/work");
  await until(() => find("article"));
  document.querySelectorAll("article > button")[2].click();
  await until(() => button("下一頁"));
  await until(() => find(reason));
  assert.deepEqual(sources, ["third"]);
  const opened = () => find('[aria-label="收款差異明細"] strong').textContent;
  assert.equal(opened(), "差額 3 TWD");
  button("下一頁").click();
  await until(() => find("tbody").rows.length === 1);
  assert.equal(opened(), "差額 3 TWD");
  find(".return-worklist").click();
  await until(() => document.activeElement.id === "finance-reconciliation:third");
  for (const code of [403, 404]) {
    window.location.hash = "/finance/reconciliation?item=" + code;
    await until(() => find(".action-error")?.textContent.includes("case-" + code));
    assert.equal(find('[aria-label="收款差異明細"]'), null);
    assert.equal(find(reason), null);
  }
});

test("the reconciliation queue, same-row refresh and switching rows preserve only chosen drafts", async t => {
  const { sources, rows } = await reconciliationPage(t, "/finance/reconciliation");
  await until(() => button("查看來源"));
  assert.deepEqual(sources, []);
  let keep = true;
  const prompts = [];
  window.confirm = text => { prompts.push(text); return keep; };
  const select = async index => {
    document.querySelectorAll("tbody button")[index].click();
    await until(() => !find(reason));
    await until(() => find(reason));
  };
  await select(0);
  change(reason, "first draft");
  button("登錄合成附件").click();
  await until(() => find('[name="evidence"]').value === "synthetic-asset");
  await select(0);
  assert.equal(prompts.length, 1);
  assert.equal(find(reason).value, "first draft");
  assert.equal(find('[name="evidence"]').value, "synthetic-asset");
  await select(1);
  assert.equal(find(reason).value, "");
  change(reason, "second draft");
  keep = false;
  await select(0);
  assert.equal(find(reason).value, "first draft");
  keep = true;
  await select(1);
  assert.equal(find(reason).value, "");
  rows[0].version++;
  await select(0);
  assert.equal(find(reason).value, "");
});

test("reapplying a decision after a competing change keeps it without asking about the draft", async t => {
  const row = { id: "first", version: 1, state: "open", difference_type: "amount_mismatch", expected_amount: amount,
    actual_amount: amount, difference_amount: amount, allowed_actions: ["resolve_reconciliation_item"] };
  await mount(t, ["finance_checker"], "/finance/reconciliation?item=first", async (url, init) => {
    if (init?.method === "POST") {
      row.version = 2;
      return Response.json({ code: "stale_version", status: 412 }, { status: 412 });
    }
    return Response.json(url.includes("?limit=30") ? { items: [row] } : { item: { ...row } }, { headers: { ETag: `"${row.version}"` } });
  });
  await until(() => find(reason));
  change(reason, "mine");
  change('[name="evidence"]', "proof");
  const prompts = [];
  window.confirm = text => { prompts.push(text); return true; };
  button("提交處理決定").click();
  await until(() => button("比較差異"));
  button("比較差異").click();
  await until(() => button("重新套入仍有效內容"));
  button("重新套入仍有效內容").click();
  await until(() => !find('[data-state="changed"]'));
  assert.equal(find(reason).value, "mine");
  assert.equal(find('[name="evidence"]').value, "proof");
  assert.deepEqual(prompts.filter(text => text.includes("保留草稿")), []);
});

async function catalogConflict(t, action, allowed) {
  const before = { id: "model1", portfolio_ref: "p1", portfolio_name: "合成模型", version: 1,
    tenant_id: "00000000-0000-0000-0000-000000000010", snapshot_version: 3, source_snapshot_sha256: "a".repeat(64),
    description_version: "copy-1", risk_disclosure_version: "risk-1", published_listing_version: null,
    listing_state: action === "request_changes" ? "pending_product" : "pending_research",
    integrity_codes: [], source_refs: {}, allowed_actions: [action] };
  const now = { ...before, version: 2, listing_state: "pending_research", allowed_actions: allowed };
  const commands = [];
  let uploads = 0;
  await mount(t, ["research_supervisor"], "/catalog", (path, init) => {
    if (path === "/internal/platform/world/assets") return Response.json({ asset_id: "proof" + ++uploads });
    if (path === "/catalog/portfolios") return Response.json({ items: [commands.length ? now : before] });
    if (path === "/catalog/portfolios/model1") return Response.json(now, { headers: { ETag: '"2"' } });
    assert.equal(path, "/catalog/portfolios/model1/reviews");
    commands.push({ etag: init.headers.get("If-Match"), ...JSON.parse(init.body) });
    return commands.length === 1 ? Response.json({ status: 412, detail: "stale" }, { status: 412 }) : Response.json(now);
  });
  injectBuiltCss();
  await until(() => find(".catalog-actions button"));
  find(".catalog-actions button").click();
  const confirm = action === "request_changes" ? "確認退回修正" : "確認研究核對完成";
  await until(() => button(confirm));
  assert.equal(commands.length, 0);
  assert.equal(uploads, 0);
  change('input[name="reason_code"]', "check_source");
  if (action === "request_changes") change('textarea[name="note"]', "補上風險說明");
  await delay(0);
  button(confirm).click();
  await until(() => button("比較差異"));
  assert.match(find('[data-state="changed"]').textContent, /v1.*v2/);
  // T: catalog/research screens render this panel outside `.workbench`, so the shared sizing
  // rule must match via `worklist-state` alone; the compare action is the primary CTA.
  assert.ok(find('[data-state="changed"]').classList.contains("worklist-state"));
  assert.ok(button("比較差異").classList.contains("primary"));
  assert.equal(button("重新套入仍有效內容"), undefined);
  // W: "重新載入並核對新版" sits outside `.workbench`/`.worklist-state` as a sibling of the
  // comparison panel, so it only keeps the shared control height/radius via `.worklist-reload`.
  assertSharedControlSized(button("重新載入並核對新版"), "catalog reload button");
  button("比較差異").click();
  await until(() => find('[data-state="changed"] dl'));
  return { commands, uploads: () => uploads };
}

test("catalog compares, restores only the reason and requires a fresh explicit review", async t => {
  const { commands, uploads } = await catalogConflict(t, "request_changes", ["research_verified", "request_changes"]);
  assert.ok(button("重新套入仍有效內容"));
  button("重新套入仍有效內容").click();
  await until(() => button("研究核對完成") && button("退回修正"));
  assert.equal(commands.length, 1);
  assert.equal(uploads(), 1);
  button("退回修正").click();
  await until(() => button("確認退回修正"));
  assert.equal(commands.length, 1);
  assert.equal(uploads(), 1);
  assert.equal(find('input[name="reason_code"]').value, "check_source");
  button("確認退回修正").click();
  await until(() => commands.length === 2);
  assert.deepEqual(commands[1], { etag: '"2"', action: "request_changes", reason_code: "check_source", note: "補上風險說明", evidence_ref: "proof2" });
});

test("catalog never reapplies a revoked action", async t => {
  await catalogConflict(t, "request_changes", []);
  assert.equal(button("重新套入仍有效內容"), undefined);
});

test("catalog never carries forward a verification", async t => {
  await catalogConflict(t, "research_verified", ["research_verified"]);
  assert.equal(button("重新套入仍有效內容"), undefined);
});

const inbox = "/research/candidates/decision-inbox";
const cases = ["first", "second"].map(id => ({
  id, event_id: "event-" + id, portfolio: { kind: "model", portfolio_ref: id },
  instrument: { market: "TWSE", instrument_code: "2330" }, primary_change: { before_pct: "5", after_pct: "8" },
  state: "received", decision_type: "increase", decided_at: "2026-12-12T01:00:00Z",
}));

function decisionReads(requests) {
  return url => {
    requests.push(url);
    if (url === "/work-items") return Response.json({ items: [] });
    if (url.startsWith("/decision-cases?")) {
      const items = url.includes("review_case_id=review2") ? cases.slice(1) : cases;
      return Response.json({ items, counts: { pending: items.length, quarantined: 0 }, source_quarantine: [] });
    }
    const row = cases.find(item => url === "/decision-cases/" + item.id);
    if (row) return Response.json({ id: row.id, state: row.state, allowed_actions: ["take"],
      event: { ...row, evidence: [], before: [], after: [] }, changes: [{ ...row.primary_change, instrument: row.instrument }], conflicts: [], timeline: [], eligible_analysts: [], formal_research: [],
    }, { headers: { ETag: '"1"' } });
    return Response.json({ code: "unavailable" }, { status: url.endsWith("/denied") ? 403 : 404 });
  };
}

for (const roles of [["research_supervisor"], ["research_supervisor", "sales"]]) {
  test("research supervisor enters the decision inbox without reading candidates as " + roles.join("+"), async t => {
    const requests = [];
    await mount(t, [roles[0]], "/work", decisionReads(requests), roles);
    const link = find('.workspace-nav a[href="#' + inbox + '"]');
    assert.ok(link?.textContent.includes("研究與決策"));
    assert.equal(find('.workspace-nav a[href="#/research/candidates"]'), null);
    link.click();
    await until(() => button("event-second"));
    assert.equal(find(".decision-detail"), null);
    assert.equal(find('.decision-inbox a[href="#/research/candidates"]'), null);
    button("event-second").click();
    await until(() => find(".decision-detail")?.textContent.includes("接手並檢視研究"));
    assert.ok(!find('.decision-inbox header a[href="#/research/candidates"]'));
    assert.match(find(".decision-inbox header").textContent, /候選佇列.*權限/);
    assert.deepEqual(requests.filter(url => url !== "/work-items"), ["/decision-cases?", "/decision-cases/second"]);
  });
}

test("decision source links select only the requested case across hash changes and errors", async t => {
  const requests = [];
  await mount(t, ["analyst"], "/reviews/review2", decisionReads(requests));
  await until(() => find(".decision-inbox a"));
  const origin = find(".decision-inbox a");
  assert.equal(origin.hash, "#" + inbox + "?case=second");
  origin.click();
  await until(() => find(".decision-detail")?.textContent.includes("event-second"));
  location.hash = inbox + "?case=first";
  await until(() => find(".decision-detail")?.textContent.includes("event-first"));
  for (const id of ["denied", "missing"]) {
    location.hash = inbox + "?case=" + id;
    await until(() => requests.includes("/decision-cases/" + id) && find(".decision-detail [role=alert]"));
    assert.equal(find(".decision-detail .decision-facts"), null);
  }
  location.hash = inbox;
  await until(() => button("event-first") && !find(".decision-detail"));
  assert.deepEqual(requests.filter(url => url.startsWith("/decision-cases/")),
    ["second", "first", "denied", "missing"].map(id => "/decision-cases/" + id));
});

for (const role of ["marketing", "sales", "sales_supervisor"]) {
  test("company pool card and action bar respect " + role, async t => {
    const requests = [];
    const readonly = role === "marketing";
    const pool = { ...item, work_type: "company_pool", status: "in_progress", assigned_to_other: false,
      title: readonly ? "公司名單摘要（唯讀）" : "CRM 待辦：call",
      next_step: readonly ? "僅供查閱" : "call", open_path: readonly ? "/crm/worklists" : "/ownership/pool" };
    await mount(t, [role], "/work", url => {
      requests.push(url);
      if (url === "/work-items") return Response.json({ items: [pool] });
      if (url.includes("policies")) return Response.json({ policy_version: "1" });
      return Response.json({ items: [] });
    });
    await until(() => find(".work-actions"));
    if (readonly) {
      assert.ok(!find("article > button, .work-actions button"));
      assert.match(find(".work-actions").textContent, /唯讀/);
      assert.doesNotMatch(find(".work-layout").textContent, /call|認領/);
      location.hash = "/ownership/pool";
      await until(() => find('[data-state="denied"]'));
      assert.deepEqual(requests, ["/work-items"]);
      return;
    }
    for (const selector of ["article > button", ".work-actions button"]) {
      await until(() => find(selector));
      requests.length = 0;
      find(selector).click();
      await until(() => document.body.textContent.includes("公司 Pool 目前沒有客戶"));
      assert.equal(location.hash, "#/ownership/pool");
      const expected = ["/ownership/company-pool?limit=50"];
      if (role === "sales_supervisor") expected.push("/ownership/company-pool-policies/current");
      assert.deepEqual(requests.sort(), expected.sort());
      assert.equal(Boolean(find("#policy-preview-title")), role === "sales_supervisor");
      location.hash = "/work";
      await until(() => find(".work-actions"));
    }
  });
}

for (const role of ["sales", "sales_supervisor", "marketing"]) {
  test("blocked CRM contact in card and detail for " + role, async t => {
    const readonly = role === "marketing";
    const pool = { ...item, work_type: "company_pool", status: "blocked", assigned_to_other: false,
      title: readonly ? "公司名單摘要（唯讀）" : "CRM 聯絡受限", reason: "目前限制主動聯絡",
      next_step: "停止主動聯絡，待來源確認限制解除後再依權限處理",
      open_path: readonly ? "/crm/worklists" : "/ownership/pool" };
    await mount(t, [role], "/work", url => {
      assert.equal(url, "/work-items");
      return Response.json({ items: [pool] });
    });
    await until(() => find(".worklist-controls select"));
    change(".worklist-controls select", "blocked");
    await until(() => find(".work-item")?.textContent.includes("阻塞"));
    for (const selector of [".work-item", ".work-detail"]) {
      assert.match(find(selector).textContent, /停止主動聯絡.*解除/);
      assert.doesNotMatch(find(selector).textContent, /call|opt_out/);
    }
    assert.equal(Boolean(find("article > button")), !readonly);
    assert.equal(Boolean(find(".work-actions button")), !readonly);
  });
}

for (const roles of [["analyst"], ["analyst_reviewer"], ["research_supervisor", "analyst"], ["research_supervisor", "analyst_reviewer"]]) {
  test("candidate readers can return from decisions and reopen inbox as " + roles.join("+"), async t => {
    const requests = [];
    const read = decisionReads(requests);
    await mount(t, [roles[0]], inbox, url => {
      if (!url.startsWith("/research-candidates?")) return read(url);
      requests.push(url);
      return Response.json({ items: [] });
    }, roles);
    await until(() => button("event-second"));
    assert.ok(find('.workspace-nav a[href="#/research/candidates"]')?.textContent.includes("研究與決策"));
    assert.equal(find('.workspace-nav a[href="#' + inbox + '"]'), null);
    assert.doesNotMatch(find(".decision-inbox header").textContent, /候選佇列.*權限/);
    find('.decision-inbox header a[href="#/research/candidates"]').click();
    await until(() => document.body.textContent.includes("沒有研究候選"));
    assert.deepEqual(requests.filter(url => url.startsWith("/research-candidates")), ["/research-candidates?limit=50"]);
    find('a[href="#' + inbox + '"]').click();
    await until(() => button("event-second"));
  });
}

for (const role of ["sales", "sales_supervisor"]) {
  for (const page of [1, 2]) {
    test("pool target page " + page + " for " + role, async t => {
      const requests = [];
      const work = { ...item, work_item_id: "target", status: "in_progress", work_type: "company_pool",
        pool_customer_id: "customer2", open_path: "/ownership/pool", assigned_to_other: false };
      const target = { id: "live", customer_id: "customer2", state: "available", allowed_actions: [] };
      const snapshot = "2026-12-12T00:00:00Z";
      await mount(t, [role], "/work", url => {
        if (url === "/work-items") return Response.json({ items: [item, work] });
        requests.push(url);
        if (url.includes("policies")) return Response.json({ policy_version: "1" });
        const second = url.includes("cursor=");
        const rows = [{ ...target, id: "other", customer_id: "customer1" }, { ...target, id: "old", state: "claimed" }];
        if (page === (second ? 2 : 1)) rows.push(target);
        return Response.json({ items: rows, next_cursor: second ? null : "next", as_of: snapshot });
      });
      for (const selector of ["#target > button", ".work-actions button"]) {
        await until(() => find("#target"));
        requests.length = 0;
        find(selector).click();
        await until(() => find("#company-pool-title"));
        assert.deepEqual([...document.querySelectorAll(".m11-panel tbody th")].map(el => el.textContent), ["customer2"]);
        assert.match(find(".m11-panel tbody").textContent, /available/);
        const expected = ["/ownership/company-pool?limit=50"];
        if (page === 2) expected.push(expected[0] + "&cursor=next&as_of=" + encodeURIComponent(snapshot));
        if (role === "sales_supervisor") expected.push("/ownership/company-pool-policies/current");
        assert.deepEqual(requests.sort(), expected.sort());
        location.hash = "/work";
        await until(() => find('#target [aria-pressed="true"]'));
      }
    });
  }
}

for (const outcome of ["gone", "403", "404", "drift", "repeat"]) {
  test("pool target unavailable " + outcome, async t => {
    let reads = 0;
    await mount(t, ["sales"], "/ownership/pool?customer=target", () => {
      reads++;
      if (reads === 2 && ["403", "404"].includes(outcome)) return Response.json({ code: "missing" }, { status: Number(outcome) });
      const live = reads === 2 && outcome === "drift";
      return Response.json({ items: [
        { id: "other", customer_id: "other", state: "available", allowed_actions: [] },
        { id: "old", customer_id: "target", state: live ? "available" : "claimed", allowed_actions: [] },
      ], next_cursor: reads === 1 || (reads === 2 && outcome === "repeat") ? "next" : null, as_of: live ? "later" : "now" });
    });
    await until(() => find('[role="alert"], [data-state="failed"]') || document.body.textContent.includes("此客戶已不在公司名單"));
    assert.equal(reads, 2);
    assert.equal(find(".m11-panel tbody"), null);
  });
}

for (const [role, status, allowed, step] of [
  ["aml_officer", "in_progress", ["add_aml_case_action"], "調查受限案件"],
  ["internal_auditor", "waiting_person", [], "唯讀查閱受限案件"],
  ["aml_supervisor", "ready_for_decision", ["decide_aml_case"], "覆核並核決受限案件"],
]) {
  test("AML decision filter and original case for " + role, async t => {
    const work = { ...item, work_item_id: "aml:case2", work_type: "受限例外", status, next_step: step,
      title: "AML 受限案件", assigned_to_other: false, open_path: "/aml/cases/case2" };
    const requests = [];
    await mount(t, [role], "/work", url => {
      requests.push(url);
      if (url === "/work-items") return Response.json({ items: [work] });
      return Response.json({ id: "case2", state: "open", version: 1, allowed_actions: allowed,
        screenings: [], third_party_payments: [], actions: [], restricted_evidence_ids: [] }, { headers: { ETag: '"1"' } });
    });
    await until(() => find("article"));
    assert.ok(find("article").textContent.includes(step));
    change(".worklist-controls select", "ready_for_decision");
    const decide = role === "aml_supervisor";
    await until(() => find(".worklist-controls select").value === "ready_for_decision");
    assert.equal(document.querySelectorAll(".work-items article").length, decide ? 1 : 0);
    if (!decide) change(".worklist-controls select", "all");
    await until(() => find(".work-actions button"));
    find(".work-actions button").click();
    await until(() => find("#aml-case-detail-title"));
    assert.deepEqual(requests, ["/work-items", "/aml/cases/case2"]);
    assert.equal(Boolean(button("核定解除")), decide);
    assert.equal(Boolean(button("送出調查作業")), role === "aml_officer");
  });
}

const crmRow = { worklist: "incomplete_application", id: "other", customer_id: "customer", opportunity_id: null, state: "open",
  reason_codes: ["other-task"], allowed_actions: ["set_next_action"], action_type: "resolve_issue" };
const crmTarget = { ...crmRow, id: "target", reason_codes: ["original-task"] };
const crmTable = "main.m10-stack tbody";
for (const role of ["sales", "sales_supervisor"]) {
  for (const page of [1, 2]) {
    test("CRM task page " + page + " for " + role, async t => {
      const work = { ...item, work_item_id: "crm:target", status: "in_progress", work_type: "incomplete_application",
        open_path: "/crm/worklists", assigned_to_other: false };
      const reads = [];
      await mount(t, [role], "/work", url => {
        if (url === "/work-items") return Response.json({ items: [item, work] });
        if (url.startsWith("/crm/sources/")) return Response.json({ rules: [], decisions: [], allowed_actions: [], as_of: "2026-12-12T00:00:00Z" });
        reads.push(url);
        const second = url.includes("cursor=");
        return Response.json({ items: second || page === 1 ? [crmRow, crmTarget] : [crmRow],
          as_of: "snapshot", next_cursor: second ? null : "next" });
      });
      for (const selector of ['[id="crm:target"] > button', ".work-actions button"]) {
        await until(() => document.getElementById("crm:target"));
        reads.length = 0;
        find(selector).click();
        await until(() => find(crmTable));
        assert.match(find(crmTable).textContent, /original-task/);
        assert.equal(find(crmTable).rows.length, 1);
        assert.ok(find(crmTable + " button").disabled);
        assert.deepEqual(reads, ["/crm/worklists?limit=50", "/crm/worklists?limit=50&cursor=next&as_of=snapshot"].slice(0, page));
        find(".return-worklist").click();
        await until(() => find('[id="crm:target"] [aria-pressed="true"]'));
      }
    });
  }
}

for (const outcome of ["legacy", "missing", "denied", "repeat", "drift"]) {
  test("CRM task lookup " + outcome, async t => {
    let reads = 0;
    await mount(t, ["sales"], "/crm/worklists" + (outcome === "legacy" ? "" : "?item=target"), url => {
      if (url.startsWith("/crm/sources/")) return Response.json({ rules: [], decisions: [], allowed_actions: [], as_of: "2026-12-12T00:00:00Z" });
      reads++;
      if (reads === 2 && outcome === "denied") return Response.json({ status: 403 }, { status: 403 });
      const drift = reads === 2 && outcome === "drift";
      return Response.json({ items: [drift ? crmTarget : crmRow], as_of: drift ? "later" : "now",
        next_cursor: reads === 1 || outcome === "repeat" ? "next" : null });
    });
    const message = { legacy: "other-task", missing: "此工作已不在", denied: "無權限", repeat: "資料載入失敗", drift: "資料載入失敗" };
    await until(() => document.body.textContent.includes(message[outcome]));
    assert.equal(reads, outcome === "legacy" ? 1 : 2);
    assert.equal(Boolean(find(crmTable)), outcome === "legacy");
  });
}

// U: the shared focus ring (2px solid #145DAB, 2px offset) must win over domain `:focus-visible`
// overrides at both the skip link (a previous sibling of `.app-shell`, so the shared shell
// selector does not match it directly) and inside already-loaded feature CSS that adds its own
// class, e.g. CRM's `.m10-stack button:focus-visible` (specificity 0,2,1).
test("shared focus ring outranks domain overrides at the skip link", async t => {
  await mount(t, ["service-agent"], "/work", () => Response.json({ items: [] }));
  const style = document.createElement("style");
  style.textContent = builtCss();
  document.head.appendChild(style);
  const skipLink = find(".skip-link");
  skipLink.focus();
  assert.ok(skipLink.matches(":focus-visible"));
  assert.equal(winningOutline(document.styleSheets[document.styleSheets.length - 1], skipLink), "2px solid #145DAB");
});

test("shared focus ring outranks domain overrides at the CRM source tabs", async t => {
  await mount(t, ["sales"], "/crm/worklists", url => {
    if (url.startsWith("/crm/sources/")) return Response.json({ rules: [], decisions: [], allowed_actions: [], as_of: "2026-12-12T00:00:00Z" });
    return Response.json({ items: [], as_of: "now", next_cursor: null });
  });
  const style = document.createElement("style");
  style.textContent = builtCss();
  document.head.appendChild(style);
  await until(() => find(".m10-panel"));
  const sourceTab = find(".m10-source-tabs button");
  sourceTab.focus();
  assert.ok(sourceTab.matches(":focus-visible"));
  assert.equal(winningOutline(document.styleSheets[document.styleSheets.length - 1], sourceTab), "2px solid #145DAB");
});

// V: a control flush against `.screen`'s edge still reports the correct `getComputedStyle`
// outline (2px solid, 2px offset), but `overflow-x: auto` clips anything drawn outside the
// scrollport, i.e. outside `.screen`'s own padding box. The ring needs `outline-width +
// outline-offset` (4px) of padding on every side to stay visible; `getComputedStyle` alone
// cannot catch this because it never resolves to an actual painted/clipped rectangle.
test("shared .screen frame reserves room for the focus ring", async t => {
  const css = builtCss();
  await mount(t, ["sales"], "/crm/worklists", url => {
    if (url.startsWith("/crm/sources/")) return Response.json({ rules: [], decisions: [], allowed_actions: [], as_of: "2026-12-12T00:00:00Z" });
    return Response.json({ items: [], as_of: "now", next_cursor: null });
  });
  injectBuiltCss(css);
  // Wait for SourceBoard's own config fetch to settle (like the sibling CRM focus-ring test
  // does), not just the `.screen` wrapper that mounts before it — otherwise the pending
  // fetch's state update lands after this test's window closes and corrupts the next test.
  await until(() => find(".m10-panel"));
  const tokens = rootTokens(css);
  const reserve = parseFloat(tokens.get("--focus-width")) + 2; // outline-offset is a literal 2px, not a token
  const sheet = document.styleSheets[document.styleSheets.length - 1];
  const declared = winningDeclaration(sheet, find(".screen"), "padding");
  const resolved = resolveToken(tokens, declared);
  assert.ok(resolved && parseFloat(resolved) >= reserve,
    `.screen padding (${resolved}) must reserve at least ${reserve}px or a flush child's focus ring gets clipped by overflow-x: auto`);
});

for (const scenario of ["available", "supervisor", "suppressed", "claimed"]) {
  test("pool claim submission " + scenario, async t => {
    const role = scenario === "supervisor" ? "sales_supervisor" : "sales";
    const work = { ...item, status: "in_progress", work_type: "company_pool", pool_customer_id: "customer",
      open_path: "/ownership/pool", assigned_to_other: false };
    const posts = [];
    let reads = 0;
    await mount(t, [role], "/work", (url, init) => {
      if (url === "/work-items") return Response.json({ items: [work] });
      if (url.includes("policies")) return Response.json({ policy_version: "1" });
      if (init.method === "POST") {
        posts.push({ url, headers: init.headers, body: JSON.parse(init.body) });
        return Response.json({ id: "assignment" }, { status: 201 });
      }
      reads++;
      const state = posts.length || scenario === "claimed" ? "claimed" : scenario === "suppressed" ? "suppressed" : "available";
      return Response.json({ items: [{ id: "entry", customer_id: "customer", version: 3, state,
        allowed_actions: state === "available" && role === "sales" ? ["claim_pool_customer"] : [] }],
        next_cursor: null, as_of: "now" });
    });
    await until(() => find("article > button"));
    find("article > button").click();
    const gone = () => document.body.textContent.includes("此客戶已不在公司名單");
    await until(() => gone() || find(".m11-panel tbody"));
    if (scenario === "claimed") assert.ok(gone());
    else if (scenario !== "available") {
      assert.ok(button("認領").disabled);
      button("認領").click();
    } else {
      change('.m11-panel input[type="datetime-local"]', "2027-01-02T10:30");
      await until(() => !button("認領").disabled);
      const hint = document.body.textContent;
      button("認領").click();
      await until(gone);
      assert.equal(reads, 2);
      const [{ url, headers, body }] = posts;
      assert.equal(url, "/ownership/pool-entries/entry/claim");
      assert.equal(headers.get("If-Match"), '"3"');
      assert.ok(headers.get("Idempotency-Key"));
      assert.deepEqual(body, { salesperson_id: "sales", first_contact_due_at: "2027-01-02T10:30:00+08:00", reason_code: "pool_claim" });
      assert.match(hint, /首次聯絡期限.*台北時間.*UTC\+08:00/);
      assert.equal(button("認領"), undefined);
    }
    assert.equal(posts.length, scenario === "available" ? 1 : 0);
  });
}

const researchItem = { ...item, work_item_id: "research:c1", work_type: "研究候選", workspace: "研究與決策",
  title: "確認研究候選與來源版本", source: "Pantheon adapter", subject: "候選：c1", correlation_reference: null,
  open_path: "/research/candidates/c1" };
const researchCandidate = { id: "c1", version: 7, state: "received", artifact_ref: { external_id: "report1" },
  validation_failure_codes: [], evidence_bundle_refs: [], received_at: "2026-12-01T00:00:00Z" };

for (const state of ["accepted", "quarantined", "rejected"]) for (const other of [false, true]) {
  test("research " + state + " work opens authorized review and preserves evidence, other=" + other, async t => {
    const work = { ...researchItem, reason: state === "rejected" ? "候選已拒絕・覆核狀態：assigned" : state === "quarantined" ? "候選已隔離・覆核狀態：assigned" : "候選狀態：accepted",
      review_case_id: "r1", assignee: other ? "analyst-2" : "analyst",
      assigned_to_other: other, status: other ? "waiting_person" : "in_progress", next_step: "開啟研究覆核" };
    const writes = [];
    await mount(t, ["analyst"], "/work", (url, init) => {
      if ((init?.method ?? "GET") !== "GET") writes.push(url);
      if (url === "/work-items") return Response.json({ items: [work] });
      if (url === "/review-cases/r1") return Response.json({ id: "r1", candidate_id: "c1", state: "assigned",
        assignee_id: work.assignee, pending_revision_ids: [], allowed_actions: other ? [] : ["open_servant_conversation"] });
      if (url === "/research-candidates/c1") return Response.json({ ...researchCandidate, state, allowed_actions: [] });
      return Response.json({ code: "unavailable" }, { status: 404 });
    });
    await until(() => find(".work-item"));
    assert.ok(find(".work-item").textContent.includes(work.reason));
    assert.equal(find(".work-context").textContent.includes("被他人接手"), other);
    change(".worklist-controls select", "mine");
    await until(() => find(".worklist-controls select").value === "mine");
    assert.equal(Boolean(find(".work-item")), !other);
    if (other) change(".worklist-controls select", "all");
    await until(() => find(".work-item"));
    find(other ? ".work-actions button" : ".work-item > button").click();
    await until(() => location.hash !== "#/work");
    assert.equal(location.hash, "#/reviews/r1");
    await until(() => button("開啟 Servant 對話"));
    assert.equal(button("開啟 Servant 對話").disabled, other);
    assert.equal(button("指派給我"), undefined);
    window.history.back();
    await until(() => document.activeElement?.id === work.work_item_id);
    assert.equal(find(".worklist-controls select").value, other ? "all" : "mine");
    button("查看候選證據").click();
    await until(() => find("#pantheon-evidence-title"));
    assert.equal(location.hash, "#/research/candidates/c1");
    assert.equal(button("拒絕"), undefined);
    assert.deepEqual(writes, []);
  });
}

for (const decide of [false, true]) {
  test("research received decision filter and original candidate, decide=" + decide, async t => {
    const work = { ...researchItem, assigned_to_other: undefined, assignee: "待驗證",
      status: decide ? "ready_for_decision" : "waiting_person", next_step: decide ? "覆核候選" : "查看候選證據" };
    const requests = [];
    await mount(t, [decide ? "analyst_reviewer" : "analyst"], "/work", url => {
      requests.push(url);
      if (url === "/work-items") return Response.json({ items: [work] });
      if (url === "/research-candidates/c1") return Response.json({ ...researchCandidate,
        allowed_actions: decide ? ["reject_research_candidate"] : [] });
      return Response.json({}, { status: 404 });
    });
    await until(() => find(".work-item"));
    change(".worklist-controls select", "ready_for_decision");
    await until(() => find(".worklist-controls select").value === "ready_for_decision");
    assert.equal(Boolean(find(".work-item")), decide);
    if (!decide) change(".worklist-controls select", "all");
    await until(() => find(".work-actions button"));
    find(".work-actions button").click();
    await until(() => requests.includes("/research-candidates/c1"));
    await until(() => find(".m05-panel"));
    assert.equal(Boolean(button("拒絕")), decide);
    assert.ok(find("#pantheon-evidence-title"));
    assert.deepEqual(requests, ["/work-items", "/research-candidates/c1"]);
  });
}

for (const fromWork of [true, false]) {
  test("research rejection confirms the displayed version and reloads, fromWork=" + fromWork, async t => {
    const writes = [];
    const work = { ...researchItem, status: "ready_for_decision", review_case_id: "r1" };
    await mount(t, ["analyst_reviewer"], fromWork ? "/work" : "/research/candidates", (url, init) => {
      if (url === "/work-items") return Response.json({ items: [work] });
      if (init?.method === "POST") writes.push({ url, init });
      const candidate = writes.length ? { ...researchCandidate, version: 8, state: "rejected", allowed_actions: [] }
        : { ...researchCandidate, allowed_actions: ["reject_research_candidate"] };
      if (url === "/research-candidates?limit=50") return Response.json({ items: [candidate] });
      return Response.json(candidate);
    });
    if (fromWork) {
      await until(() => button("查看研究覆核"));
      find(".work-actions button").click();
      await until(() => location.hash === "#/research/candidates/c1");
    }
    await until(() => button("拒絕"));
    let impact;
    window.confirm = message => { impact = message; return false; };
    button("拒絕").click();
    assert.match(impact, /研究候選 c1\n版本：7\n金額：不適用\n有效日：.+\n後果：.+/);
    assert.equal(writes.length, 0);
    window.confirm = () => true;
    button("拒絕").click();
    await until(() => writes.length && find(".m05-panel") && !button("拒絕"));
    await until(() => find(".m05-panel")?.textContent.includes("已拒絕"));
    assert.doesNotMatch(find(".m05-panel").textContent, /尚需分析師覆核決定/);
    assert.equal(writes.length, 1);
    const [{ url, init }] = writes;
    assert.equal(url, "/research-candidates/c1/rejection");
    assert.equal(init.headers.get("If-Match"), '"7"');
    assert.match(init.headers.get("Idempotency-Key"), /^reject_research_candidate:.+/);
    assert.deepEqual(JSON.parse(init.body), { reason_code: "analyst_rejected" });
  });
}

for (const race of [true, false]) {
  test("L self assignment uses viewed version, race=" + race, async t => {
    let row = { id: "r1", candidate_id: "c1", version: 1, state: "queued", assignee_id: null,
      pending_revision_ids: [], allowed_actions: ["assign_review_case"] };
    const writes = [];
    await mount(t, ["analyst"], "/work", (url, init) => {
      if (url === "/work-items") return Response.json({ items: [{ ...researchItem, review_case_id: "r1",
        assignee: "未指派", assigned_to_other: false, status: "waiting_person" }] });
      if (url === "/review-cases/r1/assignment") {
        writes.push(init);
        if (init.headers.get("If-Match") !== '"' + row.version + '"') return stale();
        row = { ...row, version: row.version + 1, state: "assigned", assignee_id: JSON.parse(init.body).assignee_id };
      }
      if (url === "/review-cases/r1" || url === "/review-cases/r1/assignment") return Response.json(row, { headers: { ETag: '"' + row.version + '"' } });
      return Response.json({}, { status: 404 });
    }, ["analyst", "research_supervisor"]);
    injectBuiltCss();
    await until(() => find(".work-item"));
    find(".work-item > button").click();
    await until(() => button("指派給我"));
    if (race) row = { ...row, version: 2, state: "assigned", assignee_id: "analyst-2" };
    button("指派給我").click();
    await until(() => writes.length && !button("指派給我"));
    assert.equal(writes[0].headers.get("If-Match"), '"1"');
    if (race) {
      await until(() => button("比較差異"));
      assert.match(document.body.textContent, /v1.*v2/s);
      assert.match(document.body.textContent, /analyst-2/);
      // W: "重新載入案件" sits outside `.workbench`/`.worklist-state` as a sibling of the
      // review-case comparison panel rendered by ReviewWorkspaceScreen.
      assertSharedControlSized(button("重新載入案件"), "review case reload button");
      button("比較差異").click();
      await until(() => find('[data-state="changed"]').textContent.includes("analyst-2"));
    }
    await until(() => find(".m06-panel")?.textContent.includes(row.assignee_id));
    assert.equal(button("指派給我"), undefined);
    assert.equal(row.assignee_id, race ? "analyst-2" : "analyst");
    assert.equal(writes.length, 1);
  });
}

function stale() {
  return Response.json({ status: 412, code: "stale_version", current_version: 2 }, { status: 412 });
}

const received = { ...researchCandidate, version: 1, allowed_actions: ["reject_research_candidate"],
  evidence_bundle_refs: [{ system: "synthetic", external_id: "source-LMN", kind: "report" }] };
const rejected = { ...received, version: 2, state: "rejected", allowed_actions: [], updated_at: "2026-12-12T03:00:00Z" };

for (const path of ["/research/candidates", "/research/candidates/c1"]) {
  for (const scenario of ["pending", "terminal", "actionable"]) {
    test("M rejection " + scenario + " " + path, async t => {
      let reads = 0, writes = 0, row = received;
      const hold = Promise.withResolvers();
      await mount(t, ["analyst_reviewer"], path, async (url, init) => {
        if (init?.method === "POST") {
          writes++;
          if (scenario === "pending") await hold.promise;
          if (init.headers.get("If-Match") !== '"' + row.version + '"') return stale();
          row = { ...rejected, version: row.version + 1 };
        } else reads++;
        return Response.json(url.includes("?") ? { items: [row] } : row);
      });
      await until(() => button("拒絕"));
      window.confirm = () => true;
      if (scenario !== "pending") row = scenario === "terminal" ? rejected : { ...received, state: "accepted", version: 2 };
      button("拒絕").click();
      if (scenario === "pending") {
        await delay(100);
        button("拒絕")?.click();
        await delay(10);
        hold.resolve();
        assert.equal(writes, 1);
      } else {
        await until(() => button("比較差異"));
        assert.match(document.body.textContent, /v1.*v2/s);
        assert.equal(button("拒絕"), undefined);
        button("比較差異").click();
        await until(() => find('[data-state="changed"]').textContent.includes("已收件"));
        assert.equal(writes, 1);
        if (scenario === "actionable") {
          await until(() => button("拒絕"));
          button("拒絕").click();
        }
      }
      await until(() => document.body.textContent.includes("已拒絕") && !button("拒絕"));
      assert.equal(writes, scenario === "actionable" ? 2 : 1);
      assert.equal(row.state, "rejected");
      if (button("重新查詢")) {
        const before = reads;
        button("重新查詢").click();
        await until(() => reads > before);
      }
    });
  }
}

test("N rejected evidence deep link retains source and timestamp", async t => {
  await mount(t, ["analyst_reviewer"], "/research/candidates/c1", () => Response.json(rejected));
  await until(() => find("#pantheon-evidence-title"));
  assert.match(document.body.textContent, /已拒絕.*v2.*2026-12-12T03:00:00Z.*停止.*source-LMN/s);
  assert.doesNotMatch(document.body.textContent, /尚需分析師覆核決定/);
  assert.equal(button("拒絕"), undefined);
});

for (const queue of [true, false]) {
  test("M conflict recovery respects withdrawn permission, queue=" + queue, async t => {
    let writes = 0, fail = true;
    await mount(t, ["analyst_reviewer"], queue ? "/research/candidates" : "/research/candidates/c1", (url, init) => {
      if (init?.method === "POST") { writes++; return stale(); }
      const row = writes ? { ...received, version: 2, allowed_actions: [] } : received;
      if (url.includes("?")) return Response.json({ items: [row] });
      if (writes && fail) return Response.json({ status: 503, code: "unavailable" }, { status: 503 });
      return Response.json(row);
    });
    injectBuiltCss();
    await until(() => button("拒絕"));
    window.confirm = () => true;
    button("拒絕").click();
    const retry = queue ? "重新載入" : "重新載入候選";
    await until(() => button(retry));
    assert.equal(button("拒絕"), undefined);
    // W: the detail route's "重新載入候選" sits outside `.workbench`/`.worklist-state`; the
    // queue route's "重新載入" is StatePanel's own `failed` retry, already inside it.
    if (!queue) assertSharedControlSized(button(retry), "candidate detail reload button");
    fail = false;
    button(retry).click();
    await until(() => button("比較差異"));
    button("比較差異").click();
    await until(() => document.body.textContent.includes("可拒絕 → 不可拒絕"));
    assert.equal(button("拒絕"), undefined);
    assert.equal(writes, 1);
  });
}

// W①: `CandidateConflict`'s own "重新載入候選" (research.tsx:59) is a sibling of the
// `[data-state="changed"]` comparison panel it renders, reached via a 412 that resolves
// cleanly (never through a 503). This is deliberately a *different* trigger path from "M
// conflict recovery respects withdrawn permission" above, whose "重新載入候選"/"重新載入"
// buttons belong to the top-level `error`/`failed` states after an upstream 503 — same text,
// different element, different fix. Covers both entry points (queue and evidence/detail) and
// both an authorized and a withdrawn-permission outcome, so the shared sizing/secondary-style
// assertion and the GET-only, single-command guarantee cannot be satisfied by accident via the
// unrelated 503 button.
for (const queue of [true, false]) {
  for (const allowed of [true, false]) {
    test(`CandidateConflict changed-panel reload stays secondary, sized and GET-only, queue=${queue} allowed=${allowed}`, async t => {
      let writes = 0, gets = 0;
      const changed = { ...received, version: 2, allowed_actions: allowed ? ["reject_research_candidate"] : [] };
      await mount(t, ["analyst_reviewer"], queue ? "/research/candidates" : "/research/candidates/c1", (url, init) => {
        if (init?.method === "POST") { writes++; return stale(); }
        gets++;
        const row = writes ? changed : received;
        if (url.includes("?")) return Response.json({ items: [row] });
        return Response.json(row);
      });
      injectBuiltCss();
      await until(() => button("拒絕"));
      window.confirm = () => true;
      button("拒絕").click();
      await until(() => find('[data-state="changed"]'));
      assert.match(document.body.textContent, /v1.*v2/s);
      const panel = find('[data-state="changed"]');
      const reload = panel.nextElementSibling;
      assert.equal(reload?.tagName, "BUTTON");
      assert.equal(reload.textContent, "重新載入候選");
      assert.ok(!reload.classList.contains("primary"),
        "CandidateConflict reload must stay the secondary action; 比較差異 stays primary");
      assertSharedControlSized(reload, `CandidateConflict reload (queue=${queue}, allowed=${allowed})`);
      const writesBefore = writes, getsBefore = gets;
      reload.click();
      await until(() => gets > getsBefore);
      await delay(20);
      assert.equal(writes, writesBefore, "reloading after a conflict must only re-GET, never resend the rejection command");
      assert.equal(writes, 1, "the rejection command itself must only be sent once across the whole flow");
      button("比較差異")?.click();
      await until(() => document.body.textContent.includes(allowed ? "可拒絕 → 可拒絕" : "可拒絕 → 不可拒絕"));
      assert.equal(!!button("拒絕"), allowed, "the actionable 拒絕 button must follow the reloaded candidate's live allowed_actions");
      assert.equal(writes, 1);
    });
  }
}

test("M queue locks only the pending candidate across a same-filter refresh", async t => {
  const writes = [], hold = Promise.withResolvers();
  let reads = 0, done = false;
  await mount(t, ["analyst_reviewer"], "/research/candidates", async (url, init) => {
    if (init?.method === "POST") {
      writes.push(url);
      await hold.promise;
      done = true;
      return Response.json(rejected);
    }
    reads++;
    return Response.json({ items: [done ? rejected : received, { ...received, id: "c2" }] });
  });
  await until(() => button("拒絕"));
  window.confirm = () => true;
  button("拒絕").click();
  await until(() => writes.length);
  const before = reads;
  button("重新查詢").click();
  await until(() => reads > before && button("拒絕"));
  assert.match(button("拒絕").closest("tr").textContent, /c2/);
  hold.resolve();
  await until(() => find(".m05-panel").textContent.includes("已拒絕"));
  assert.deepEqual(writes, ["/research-candidates/c1/rejection"]);
});

for (const linked of [false, true]) {
  test("N rejection limits both notices to candidate effects, linked=" + linked, async t => {
    let row = linked ? { ...received, state: "accepted", version: 2, review_case_id: "r1" } : received;
    const requests = [];
    await mount(t, ["analyst_reviewer"], "/research/candidates/c1", (url, init) => {
      requests.push(url);
      if (init.method === "POST") row = { ...rejected, version: row.version + 1 };
      return Response.json(row);
    });
    await until(() => button("拒絕"));
    let impact;
    window.confirm = text => { impact = text; return true; };
    button("拒絕").click();
    await until(() => find('[data-state="terminal"]'));
    const terminal = find('[data-state="terminal"]').textContent;
    for (const text of [terminal, impact]) {
      assert.doesNotMatch(text, /不會由此候選對客戶發布/);
      assert.match(text, /停止後續候選驗證.*分別核對.*簽署.*發布.*無法保證停止或撤回發布/s);
    }
    assert.match(terminal, new RegExp("已拒絕.*v" + row.version + ".*2026-12-12T03:00:00Z", "s"));
    assert.match(find(".m05-panel").textContent, /source-LMN/);
    assert.deepEqual(requests, ["/research-candidates/c1", "/research-candidates/c1/rejection", "/research-candidates/c1"]);
  });
}

for (const fromQueue of [true, false]) {
  for (const outcome of ["retry", "observe", "stale"]) {
    test("M cross-entry " + outcome + " fromQueue=" + fromQueue, async t => {
      const hold = Promise.withResolvers(), writes = [];
      let row = received, confirmations = 0;
      await mount(t, ["analyst_reviewer"], fromQueue ? "/research/candidates" : "/work", async (url, init) => {
        if (url === "/work-items") return Response.json({ items: [{ ...researchItem, status: "ready_for_decision" }] });
        if (init.method === "POST") {
          writes.push([url, init.headers.get("If-Match")]);
          await hold.promise;
          if (outcome === "stale" && row.version === 1) {
            row = { ...received, version: 2, state: "accepted" };
            return stale();
          }
          row = { ...rejected, version: row.version + 1 };
        }
        return Response.json(url.includes("?") ? { items: [row] } : row);
      });
      if (!fromQueue) {
        await until(() => find(".work-actions button"));
        find(".work-actions button").click();
      }
      await until(() => button("拒絕"));
      window.confirm = () => { confirmations++; return true; };
      button("拒絕").click();
      await until(() => document.body.textContent.includes("拒絕送出中"));
      await delay(100);
      if (fromQueue) button("開啟").click();
      else find('.workspace-nav a[href="#/research/candidates"]').click();
      await until(() => fromQueue ? find("#pantheon-evidence-title") : button("開啟"));
      const pending = document.body.textContent.includes("拒絕送出中");
      if (outcome === "retry") button("拒絕")?.click();
      hold.resolve();
      await delay(10);
      assert.equal(confirmations, 1);
      assert.deepEqual(writes, [["/research-candidates/c1/rejection", '"1"']]);
      if (outcome === "stale") {
        await until(() => button("比較差異"));
        assert.equal(button("拒絕"), undefined);
        button("比較差異").click();
        await until(() => button("拒絕"));
        window.confirm = () => false;
        button("拒絕").click();
        assert.equal(writes.length, 1);
        window.confirm = () => true;
        button("拒絕").click();
        await until(() => writes.length === 2);
        assert.equal(writes[1][1], '"2"');
      }
      await until(() => find(fromQueue ? '[data-state="terminal"]' : ".m05-panel tbody")?.textContent.includes("已拒絕"));
      assert.ok(pending);
      assert.equal(button("拒絕"), undefined);
      assert.equal(button("比較差異"), undefined);
    });
  }
}

test("M cross-entry pending and conflict stay with the submitting identity", async t => {
  const hold = Promise.withResolvers(), reads = [], writes = [];
  await mount(t, ["analyst_reviewer", "analyst"], "/research/candidates/c1", async (url, init) => {
    const actor = init.headers.get("Authorization");
    if (init.method === "POST") {
      writes.push(actor);
      await hold.promise;
      return stale();
    }
    reads.push(actor);
    return Response.json(actor === "analyst" ? { ...received, allowed_actions: [],
      artifact_ref: { external_id: "other-reader" } } : { ...received, version: writes.length ? 2 : 1 });
  });
  await until(() => button("拒絕"));
  window.confirm = () => true;
  button("拒絕").click();
  await until(() => document.body.textContent.includes("拒絕送出中"));
  change(".identity select", "analyst");
  await until(() => find("#pantheon-evidence-title")?.textContent.includes("other-reader"));
  assert.doesNotMatch(document.body.textContent, /拒絕送出中/);
  assert.equal(button("拒絕"), undefined);
  hold.resolve();
  await delay(100);
  assert.deepEqual(reads, ["analyst_reviewer", "analyst"]);
  assert.equal(button("比較差異"), undefined);
  change(".identity select", "analyst_reviewer");
  await until(() => button("比較差異"));
  assert.equal(button("拒絕"), undefined);
  assert.deepEqual(writes, ["analyst_reviewer"]);
});

test("M cross-entry success must reauthorize detail before showing evidence", async t => {
  const hold = Promise.withResolvers();
  let done = false;
  await mount(t, ["analyst_reviewer"], "/research/candidates", async (url, init) => {
    if (init.method === "POST") {
      await hold.promise;
      done = true;
      return Response.json(rejected);
    }
    if (done) return Response.json({ status: 403, code: "denied" }, { status: 403 });
    return Response.json(url.includes("?") ? { items: [received] } : received);
  });
  await until(() => button("拒絕"));
  window.confirm = () => true;
  button("拒絕").click();
  await until(() => document.body.textContent.includes("拒絕送出中"));
  button("開啟").click();
  await until(() => find("#pantheon-evidence-title"));
  hold.resolve();
  await until(() => document.body.textContent.includes("沒有權限查看此候選"));
  assert.doesNotMatch(document.body.textContent, /source-LMN|已拒絕|拒絕送出中/);
  assert.equal(button("拒絕"), undefined);
});

for (const outcome of ["success", "conflict", "slow", "switch"]) {
  for (const focus of ["success", "conflict"].includes(outcome) ? ["search", "nav", "row"] : ["none"])
  test("P worklist return during rejection " + outcome + " " + focus, async t => {
    const refresh = Promise.withResolvers();
    const post = Promise.withResolvers(), oldRead = Promise.withResolvers();
    const writes = [], reads = [];
    let row = received;
    await mount(t, ["analyst_reviewer", "analyst"], "/work", async (url, init) => {
      const actor = init.headers.get("Authorization");
      if (url === "/work-items") {
        reads.push(actor);
        const items = row === rejected || actor === "analyst" ? [] :
          [{ ...researchItem, reason: row.state, status: "ready_for_decision" }];
        if (reads.length === 3 && focus !== "none") await refresh.promise;
        if (reads.length === 2 && outcome === "slow") await oldRead.promise;
        return Response.json({ items });
      }
      if (init.method === "POST") {
        writes.push([url, actor, init.headers.get("If-Match")]);
        await post.promise;
        if (outcome === "conflict" || outcome === "switch") {
          row = { ...received, state: "accepted", version: 2 };
          return stale();
        }
        row = rejected;
      }
      return Response.json(row);
    });
    await until(() => find(".work-item"));
    change(".worklist-controls select", "ready_for_decision");
    const sort = ".worklist-controls label:last-of-type select";
    change(sort, "priority");
    find(".work-item > button").click();
    await until(() => button("拒絕"));
    window.confirm = () => true;
    button("拒絕").click();
    await until(() => document.body.textContent.includes("拒絕送出中"));
    await delay(100);
    button("返回原工作清單").click();
    await until(() => reads.length === 2);
    if (outcome !== "slow") await until(() => find(".work-item")?.textContent.includes("received"));
    if (outcome === "switch") {
      change(".identity select", "analyst");
      await until(() => reads.includes("analyst") && find('[data-state="empty"]'));
    }
    const search = find(".worklist-controls input");
    if (focus === "search") {
      search.focus();
      change(".worklist-controls input", "Pantheon");
      search.setSelectionRange(2, 6);
    }
    if (focus === "nav") find(".workspace-nav a").focus();
    if (focus === "row") assert.equal(document.activeElement.id, "research:c1");
    const focused = document.activeElement;
    post.resolve();
    if (focus !== "none") {
      await until(() => reads.length === 3);
      find(".work-item > button")?.click();
      find(".work-actions button")?.click();
      await delay(30);
      const kept = document.activeElement === focused;
      refresh.resolve();
      await until(() => !find('.work-layout[aria-busy="true"]'));
      assert.equal(location.hash, "#/work");
      assert.ok(kept, "focus lost during refresh");
      if (focus === "row" && outcome === "success") {
        // X: the focused row itself is removed by the refresh (list goes truly empty).
        // Focus must land on the empty state's control, not stay on <body>.
        assert.ok(find('[data-state="empty"] button'));
        assert.equal(document.activeElement, find('[data-state="empty"] button'));
      } else if (focus !== "row" || outcome === "conflict") assert.ok(document.activeElement === focused);
      if (focus === "search") assert.deepEqual([search.value, search.selectionStart, search.selectionEnd], ["Pantheon", 2, 6]);
    }
    if (outcome === "switch") {
      await delay(100);
      assert.deepEqual(reads, ["analyst_reviewer", "analyst_reviewer", "analyst"]);
      assert.equal(button("開啟原件比較"), undefined);
    } else {
      await until(() => reads.length === 3 && find(".worklist-controls"));
      oldRead.resolve();
      await delay(50);
      assert.equal(find(".worklist-controls select").value, "ready_for_decision");
      assert.equal(find(sort).value, "priority");
      if (outcome === "conflict") {
        assert.match(find(".work-item").textContent, /accepted/);
        button("開啟原件比較").click();
        await until(() => button("比較差異"));
        assert.equal(location.hash, "#/research/candidates/c1");
        assert.equal(button("拒絕"), undefined);
      } else {
        assert.ok(find('[data-state="empty"]'));
        assert.equal(find(".work-item"), null);
      }
    }
    assert.deepEqual(writes, [["/research-candidates/c1/rejection", "analyst_reviewer", '"1"']]);
  });
}

// The return button renders in the shell, outside `.workbench` and `.worklist-state`, so none
// of the scoped control selectors reach it; without its own entry it falls back to the
// browser's native gray button (about 23px high).
test("shell return button uses the shared control and focus ring", async t => {
  const css = builtCss();
  await mount(t, ["analyst_reviewer"], "/work", url => url === "/work-items"
    ? Response.json({ items: [researchItem] }) : Response.json({ code: "unavailable" }, { status: 404 }));
  injectBuiltCss(css);
  await until(() => find(".work-item"));
  find(".work-item > button").click();
  await until(() => find(".return-worklist"));
  const back = find(".return-worklist");
  assertSharedControlSized(back, "return button", css);
  const sheet = document.styleSheets[document.styleSheets.length - 1];
  assert.equal(winningDeclaration(sheet, back, "background"), "var(--surface)");
  assert.equal(winningDeclaration(sheet, back, "border"), "1px solid var(--border-strong)");
  back.focus();
  assert.ok(back.matches(":focus-visible"));
  assert.equal(winningOutline(sheet, back), "2px solid #145DAB");
});

// jsdom has no layout, so real sizes, focus and scrolling are proven by workbench.e2e.mjs in
// Chrome. It needs a browser and a loopback server: the hosted job runs it at the candidate
// SHA, a development VM reports it as skipped rather than passed.
test("workbench browser cases pass in Chrome at 1280, 1440 and 1600", {
  skip: process.env.GITHUB_ACTIONS ? false : "needs hosted Chrome and a loopback server", timeout: 600_000,
}, async t => {
  const script = fileURLToPath(new URL("workbench.e2e.mjs", import.meta.url));
  const { stdout } = await promisify(execFile)(process.execPath, [script], { signal: t.signal });
  const widths = [...stdout.matchAll(/^Workbench verified (\d+) /gm)].map(match => match[1]);
  t.diagnostic("Workbench verified " + widths.join(", "));
  assert.deepEqual(widths, ["1280", "1440", "1600"]);
});

test("X worklist return redirects focus to the remaining row when the focused one is excluded by a refresh", async t => {
  const other = { ...researchItem, work_item_id: "research:c2", subject: "候選：c2", status: "ready_for_decision" };
  const post = Promise.withResolvers();
  const writes = [], reads = [];
  let row = received;
  await mount(t, ["analyst_reviewer"], "/work", async (url, init) => {
    if (url === "/work-items") {
      reads.push(1);
      const items = row === rejected ? [other]
        : [{ ...researchItem, reason: row.state, status: "ready_for_decision" }, other];
      return Response.json({ items });
    }
    if (init.method === "POST") {
      writes.push([url, init.headers.get("If-Match")]);
      await post.promise;
      row = rejected;
    }
    return Response.json(row);
  });
  await until(() => find(".work-item"));
  change(".worklist-controls select", "ready_for_decision");
  find(".work-item > button").click();
  await until(() => button("拒絕"));
  window.confirm = () => true;
  button("拒絕").click();
  await until(() => document.body.textContent.includes("拒絕送出中"));
  button("返回原工作清單").click();
  await until(() => reads.length === 2);
  await until(() => document.activeElement?.id === "research:c1");
  post.resolve();
  // c1 unmounts once the decision resolves and the list refreshes; c2 (still visible) must
  // pick up focus instead of leaving it stranded on <body>.
  await until(() => document.activeElement?.id === "research:c2");
  assert.equal(find('[data-state="empty"]'), null);
  assert.equal(find("#research\\:c1"), null);
  assert.deepEqual(writes, [["/research-candidates/c1/rejection", '"1"']]);
});

test("X worklist return focuses the first visible row when the saved row no longer matches the filter", async t => {
  const other = { ...researchItem, work_item_id: "research:c2", subject: "候選：c2", status: "ready_for_decision" };
  let excluded = false;
  await mount(t, ["analyst_reviewer"], "/work", url => {
    if (url === "/work-items") {
      // c1 stays in the response even once excluded — someone else moved it off this filter
      // (status changed, not removed), so the row must disappear via the client-side
      // `matching()` filter rather than the server simply omitting it.
      const c1 = { ...researchItem, status: excluded ? "waiting_person" : "ready_for_decision" };
      return Response.json({ items: [c1, other] });
    }
    return Response.json({ code: "unavailable" }, { status: 404 });
  });
  await until(() => find(".work-item"));
  change(".worklist-controls select", "ready_for_decision");
  find(".work-item > button").click();
  await until(() => button("返回原工作清單"));
  // Someone else moved the candidate off this filter while the user was away; no command was
  // sent by this user, so the saved row simply will not be there on return.
  excluded = true;
  button("返回原工作清單").click();
  await until(() => document.activeElement?.id === "research:c2");
  assert.equal(find('[data-state="empty"]'), null);
});

test("worklist refresh never chases a row nobody actually focused after an explicit cancel", async t => {
  const other = { ...researchItem, work_item_id: "research:c2", subject: "候選：c2", status: "ready_for_decision" };
  const post = Promise.withResolvers();
  const secondRead = Promise.withResolvers();
  const writes = [], reads = [];
  let row = received;
  await mount(t, ["analyst-reviewer"], "/work", async (url, init) => {
    if (url === "/work-items") {
      reads.push(reads.length + 1);
      if (reads.length === 2) await secondRead.promise;
      const items = row === rejected ? [other]
        : [{ ...researchItem, reason: row.state, status: "ready_for_decision" }, other];
      return Response.json({ items });
    }
    if (init.method === "POST") {
      writes.push([url, init.headers.get("If-Match")]);
      await post.promise;
      row = rejected;
    }
    return Response.json(row);
  }, ["analyst_reviewer"]);
  await until(() => find(".work-item"));
  change(".worklist-controls select", "ready_for_decision");
  find(".work-item > button").click();
  await until(() => button("拒絕"));
  window.confirm = () => true;
  button("拒絕").click();
  await until(() => document.body.textContent.includes("拒絕送出中"));
  button("返回原工作清單").click();
  await until(() => reads.length === 2);
  // Nobody has focused anything yet: c1 (the saved return target) is still present, so the
  // restore effect has no reason to redirect. A PageDown here means the user is scrolling the
  // page on their own, before the restore ever lands.
  document.body.dispatchEvent(new window.KeyboardEvent("keydown", { key: "PageDown", bubbles: true }));
  secondRead.resolve();
  await delay(30);
  assert.equal(document.activeElement, document.body);
  post.resolve();
  await until(() => find("#research\\:c1") === null);
  await delay(30);
  // c1 disappearing on this later, unrelated refresh must not steal focus to c2 for a target
  // the user never actually focused.
  assert.equal(document.activeElement, document.body);
  assert.ok(find("#research\\:c2"));
  assert.deepEqual(writes, [["/research-candidates/c1/rejection", '"1"']]);
});

for (const trigger of ["Tab", "wheel"]) {
  test("a row genuinely focused via Tab still redirects once a later refresh removes it, trigger=" + trigger, async t => {
    const other = { ...researchItem, work_item_id: "research:c2", subject: "候選：c2", status: "ready_for_decision" };
    const post = Promise.withResolvers();
    const thirdRead = Promise.withResolvers();
    const writes = [], reads = [];
    let row = received;
    await mount(t, ["analyst-reviewer"], "/work", async (url, init) => {
      if (url === "/work-items") {
        reads.push(reads.length + 1);
        if (reads.length === 3) await thirdRead.promise;
        const items = row === rejected ? [other]
          : [{ ...researchItem, reason: row.state, status: "ready_for_decision" }, other];
        return Response.json({ items });
      }
      if (init.method === "POST") {
        writes.push([url, init.headers.get("If-Match")]);
        await post.promise;
        row = rejected;
      }
      return Response.json(row);
    }, ["analyst_reviewer"]);
    await until(() => find(".work-item"));
    change(".worklist-controls select", "ready_for_decision");
    find(".work-item > button").click();
    await until(() => button("拒絕"));
    window.confirm = () => true;
    button("拒絕").click();
    await until(() => document.body.textContent.includes("拒絕送出中"));
    button("返回原工作清單").click();
    // Ordinary return: the restore effect genuinely focuses c1 (no cancel yet).
    await until(() => document.activeElement?.id === "research:c1");
    post.resolve();
    await until(() => reads.length === 3 && find('.work-layout[aria-busy="true"]'));
    // Dispatch the cancel-shaped input first (a real Tab keypress, or a wheel scroll), then let
    // focus actually land back on the same row's button — simulating where Tab really lands,
    // or a deliberate wheel scroll followed by the user still choosing to focus this row.
    if (trigger === "Tab") document.activeElement.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Tab", bubbles: true }));
    else document.activeElement.dispatchEvent(new window.WheelEvent("wheel", { deltaY: 40, bubbles: true }));
    find("#research\\:c1 h3 button").focus();
    assert.equal(document.activeElement, find("#research\\:c1 h3 button"));
    thirdRead.resolve();
    await until(() => document.activeElement?.id === "research:c2");
    assert.equal(find("#research\\:c1"), null);
    assert.deepEqual(writes, [["/research-candidates/c1/rejection", '"1"']]);
  });
}

for (const timing of ["committed", "late", "queue", "denied", "failed"]) {
  test("R lost rejection response " + timing, async t => {
    const post = Promise.withResolvers(), writes = [];
    let row = received, reads = 0, fault;
    await mount(t, ["analyst_reviewer", "analyst"], "/work", async (url, init) => {
      if (url === "/work-items") {
        reads++;
        return Response.json({ items: row === rejected ? [] : [{ ...researchItem, status: "ready_for_decision" }] });
      }
      if (init.method === "POST") {
        writes.push([init.headers.get("If-Match"), init.headers.get("Idempotency-Key")]);
        await post.promise;
        if (timing === "committed") row = rejected;
        throw new TypeError("Failed to fetch");
      }
      if (fault) return Response.json({ status: fault, code: "read_error" }, { status: fault });
      return Response.json(url.includes("?") ? { items: [row] } : row);
    });
    await until(() => find(".work-item"));
    change(".worklist-controls select", "ready_for_decision");
    find(".work-item > button").click();
    await until(() => button("拒絕"));
    window.confirm = () => true;
    button("拒絕").click();
    await until(() => writes.length === 1);
    button("返回原工作清單").click();
    await until(() => reads === 2 && find(".work-item"));
    post.resolve();
    await until(() => reads === 3 && button("查詢原件"));
    if (timing === "queue") find('.workspace-nav a[href="#/research/candidates"]').click();
    else {
      fault = timing === "failed" ? 503 : timing === "denied" ? 403 : undefined;
      button("查詢原件").click();
    }
    if (fault) {
      await delay(100);
      assert.doesNotMatch(document.body.textContent, /source-LMN/);
      assert.equal(button("拒絕"), undefined);
      fault = undefined;
      if (timing === "failed") button("重新載入候選").click();
      else {
        location.hash = "#/work";
        await until(() => button("查詢原件"));
        button("查詢原件").click();
      }
    }
    if (timing !== "committed") {
      await until(() => timing === "queue" ? button("開啟") : find("#pantheon-evidence-title"));
      assert.equal(Boolean(button("拒絕")), false);
      assert.ok(find('[data-state="unknown"]').textContent.includes(writes[0][1]));
      assert.match(find('[data-state="unknown"]').textContent, /候選 c1 v1/);
      row = rejected;
      button("查詢原筆").click();
    }
    await until(() => find('[data-state="terminal"]')?.textContent.includes("已拒絕"));
    assert.doesNotMatch(document.body.textContent, /操作失敗|結果未知|他人已修改/);
    location.hash = "#/work";
    await until(() => find(".worklist-controls"));
    const count = reads;
    button("更新清單").click();
    await until(() => reads > count && find('[data-state="empty"]'));
    assert.equal(Boolean(button("查詢原件")), false);
    assert.equal(writes.length, 1);
    assert.equal(writes[0][0], '"1"');
    assert.ok(writes[0][1]);
  });
}

for (const status of [422, 503]) {
  test("R queue distinguishes confirmed failure from uncertainty " + status, async t => {
    let row = received, writes = 0;
    await mount(t, ["analyst_reviewer", "analyst"], "/research/candidates", (url, init) => {
      if (init.method === "POST") {
        writes++;
        return Response.json({ status, code: "synthetic_error", detail: "synthetic" }, { status });
      }
      return Response.json({ items: [row] });
    });
    await until(() => button("拒絕"));
    window.confirm = () => true;
    button("拒絕").click();
    if (status === 422) {
      await until(() => document.body.textContent.includes("操作失敗"));
      assert.ok(button("拒絕"));
      assert.equal(find('[data-state="unknown"]'), null);
    } else {
      await until(() => find('[data-state="unknown"]'));
      assert.equal(button("拒絕"), undefined);
      change(".identity select", "analyst");
      await until(() => find(".identity select").value === "analyst" && button("開啟"));
      assert.equal(find('[data-state="unknown"]'), null);
      change(".identity select", "analyst_reviewer");
      await until(() => find('[data-state="unknown"]'));
      row = rejected;
      button("重新查詢").click();
      await until(() => find(".m05-panel tbody")?.textContent.includes("已拒絕"));
      assert.equal(find('[data-state="unknown"]'), null);
    }
    assert.equal(writes, 1);
  });
}
