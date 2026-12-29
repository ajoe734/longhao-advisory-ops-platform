// S03.1 through App -> UI-08 -> SuitabilityMatchingScreen. Observe product requests unchanged.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);
const reviewer = "suitability-reviewer";
const digest = value => createHash("sha256").update(value).digest("hex");
const exact = (root, text) => root.getByText(text, { exact: true }).waitFor();
const button = (root, name) => root.getByRole("button", { name, exact: true });
const staffPath = subject => `/api/v1/customers/${subject.customer_id}/portfolio-matching`;
const expected = [
  ["model-a", "低風險模型", "eligible", "meets_versioned_rules", "符合資格", "符合該次評估規則"],
  ["model-b", "平衡模型", "eligible", "meets_versioned_rules", "符合資格", "符合該次評估規則"],
  ["model-review", "待確認模型", "needs_review", "fixed_offer_unavailable", "需釐清", "固定方案或上架版本待確認"],
  ["model-foreign", "跨境模型", "excluded", "market_restricted", "已排除", "市場受限制"],
  ["model-paused", "已暫停模型", "excluded", "listing_unavailable", "已排除", "型錄未開放新訂閱"],
];

// Also exercised directly on the TestClient response, including a deliberate wrong-reason case.
export function assertMatching(view, assessment) {
  assert.equal(view.assessment_ref, assessment.id);
  assert.equal(view.profile_version, `${assessment.version}:4:${assessment.rule_version}`);
  assert.deepEqual([view.version, view.evaluation_version, view.rule_version, view.state, view.reason, view.stale],
    [3, 2, "synthetic-match-v1", "eligible", "eligible_listings", false]);
  assert.deepEqual(view.candidates.map(c => [c.portfolio_ref, c.name, c.state, c.reason]),
    expected.map(row => row.slice(0, 4)), "candidate states and reasons");
  assert.deepEqual(view.candidates.filter(c => c.state === "eligible").map(c => c.sale_status),
    ["available", "available"], "current sales");
}

async function read(path, actor, status = 200) {
  const response = await fetch(origin + path, { redirect: "error", signal: AbortSignal.timeout(10000),
    headers: actor ? { Authorization: actor.authorization } : {} });
  assert.equal(response.status, status);
  return response.json();
}

async function ready(binding) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/);
  assert.equal(new URL(origin).origin, origin);
  for (let i = 0; i < 60; i++) {
    const status = await read("/health/ready").catch(() => null);
    if (!status) {
      await delay(250);
      continue;
    }
    assert.equal(status.status, "ready");
    assert.equal(status.environment, "test");
    assert.equal(status.provider_mode, "synthetic");
    assert.equal(status.loaded_modules, 14);
    const { tenant_id, items } = await read("/internal/platform/dev-identities");
    assert.equal(tenant_id, binding.tenant_id);
    return Object.fromEntries([reviewer, "sales", "platform-admin"].map(key => {
      const actor = items.find(row => row.key === key);
      assert.ok(actor.actor_type === "human" && actor.roles.includes(key.replace("-", "_")));
      return [key, actor];
    }));
  }
  throw Error("synthetic fixture unavailable");
}

async function effects(actors, tenant) {
  const admin = actors["platform-admin"];
  const world = await read("/internal/platform/world", admin);
  const outbox = await read("/internal/platform/outbox", admin);
  assert.equal(world.tenant_id, tenant);
  return { outbox: outbox.items.length, relayed_events: world.relayed_events,
    assets: world.assets.length, pending_retries: world.pending_retries.length };
}

async function screenshot(page, check, state, target) {
  if (target) await target.evaluate(el => el.scrollIntoView({ block: "center" }));
  const path = join(output, `matching-${state}-${check.width}.png`);
  const image = await page.screenshot({ path, timeout: 5000, mask: [page.locator(".identity")] });
  check.screenshots[state] = digest(image);
}

async function matching(page, trace, check, actors, subject) {
  const entry = trace.entry.replace(":id", subject.id);
  const assessment = "/api/v1/suitability-assessments/" + subject.id;
  const staff = staffPath(subject);
  const identity = page.locator(".identity select");
  const panel = page.getByRole("region", { name: "投資屬性與模型組合匹配" });
  const lookup = panel.getByLabel("客戶 ID");
  const dialog = page.getByRole("dialog", { name: "適合度釐清與重大變動處理" });
  const table = panel.getByRole("table", { name: "模型組合比較", exact: true });
  const { steps } = check;

  async function exchange(actor, path, perform, method = "GET") {
    // App can resolve readiness before its identity roster. Require the selected actor's response.
    const [response] = await Promise.all([page.waitForResponse(async response => {
      if (response.url() !== origin + path || response.request().method() !== method) return false;
      return (await response.request().allHeaders()).authorization === actors[actor].authorization;
    }), perform?.()]);
    assert.equal(await identity.inputValue(), actor);
    const status = response.status();
    assert.equal(status, actor === reviewer ? 200 : 403);
    const body = await response.json();
    const step = { actor, path, method, status };
    if (status === 200) {
      step.etag = response.headers().etag;
      assert.equal(step.etag, `"${body.version}"`);
    }
    if (method === "POST") {
      const request = response.request();
      const headers = await request.allHeaders();
      assert.match(headers["idempotency-key"], /^portfolio-matching:[a-f0-9-]{36}$/);
      Object.assign(step, { if_match: headers["if-match"], key_sha256: digest(headers["idempotency-key"]),
        request: request.postDataJSON(), replayed: response.headers()["idempotency-replayed"],
        correlation: response.headers()["x-correlation-id"] });
      assert.deepEqual(step.request, { action: "evaluate" });
      assert.equal(step.replayed, "false");
    }
    if (perform) steps.push(step);
    return { step, body };
  }

  async function open(action) {
    // Arm both observers before navigation. Only UI-08 may choose the customer.
    const [{ step, body }, matching] = await Promise.all([
      exchange(reviewer, assessment), exchange(reviewer, staff), action(),
    ]);
    steps.push(step, matching.step);
    assert.equal(page.url(), origin + entry);
    await exact(page.locator(".page-heading"), "UI-08・M03");
    await exact(page.locator(".m03-stack"), "適合");
    await exact(page.locator(".m03-stack"), `問卷版本 ${body.questionnaire_version} · 規則版本 ${body.rule_version}`);
    await lookup.waitFor();
    step.entry = page.url().slice(origin.length);
    step.assessment = Object.fromEntries(Object.keys(subject).map(key => [key, body[key]]));
    assert.deepEqual(step.assessment, subject);
    step.lookup = await lookup.inputValue();
    assert.equal(step.lookup, body.customer_id);
    const view = matching.body;
    assert.equal(view.assessment_ref, body.id);
    matching.step.view = view;
    await panel.getByRole("heading", { name: view.stale ? "結果已過期" : "符合資格", exact: true }).waitFor();
    await exact(panel, `Profile 版本 ${view.profile_version} · 評估 ${view.evaluation_version}`);
    await panel.getByRole("button", { name: "重新評估", exact: true, disabled: !view.stale }).waitFor();
    return view;
  }

  async function reevaluationState(root) {
    const evaluate = button(root, "重新評估");
    const reason = root.getByText("尚無新資料、新規則或核定重評事件，暫不需重新評估。", { exact: true });
    await reason.waitFor();
    const id = await reason.getAttribute("id");
    assert.ok(id);
    assert.equal(await evaluate.getAttribute("aria-describedby"), id);
    const disabled = await evaluate.isDisabled();
    assert.ok(disabled);
    return { disabled, reason: await reason.innerText() };
  }

  async function compare(view, capture) {
    assertMatching(view, subject);
    const reevaluation = await reevaluationState(panel);
    const profile = `Profile 版本 ${view.profile_version} · 評估 ${view.evaluation_version}`;
    await exact(panel, profile);
    await table.waitFor();
    const rows = table.locator("tbody tr");
    assert.equal(await rows.count(), expected.length);
    const visible = [];
    for (const [i, [, name, , , label]] of expected.entries()) {
      const row = rows.nth(i);
      await exact(row, name);
      await exact(row, label);
      const cells = row.locator("td");
      if (view.candidates[i].reason === "listing_unavailable") await exact(cells.last(), "目前不可訂閱");
      visible.push([await cells.first().locator("strong").innerText(), await cells.nth(2).innerText()]);
    }
    if (capture) await screenshot(page, check, "result", table);
    const names = rows.locator("td:first-child strong");
    await button(panel, "查看可申辦服務").click();
    const showAll = button(panel, "顯示全部組合");
    await showAll.waitFor();
    const subscribable = await names.allInnerTexts();
    assert.deepEqual(subscribable, expected.filter(row => row[2] === "eligible").map(row => row[1]));
    await showAll.click();
    await button(panel, "查看可申辦服務").waitFor();
    assert.deepEqual(await names.allInnerTexts(), visible.map(row => row[0]));
    await button(panel, "檢視需釐清事項").click();
    await exact(dialog, "原評估依據 · 唯讀");
    await exact(dialog, "符合資格 · 已有符合資格的既有模型組合");
    const drawer_reevaluation = await reevaluationState(dialog);
    const fields = {};
    for (const [title, value] of Object.entries({ "客戶 ID": subject.customer_id, "目前匹配資料版本": view.version,
      "Profile 版本": view.profile_version, "適合度評估引用": subject.id, "評估版本": view.evaluation_version,
      "規則版本": view.rule_version })) {
      const item = dialog.locator("dl > div").filter({ has: page.getByText(title, { exact: true }) });
      fields[title] = await item.locator("dd").innerText();
      assert.equal(fields[title], String(value));
    }
    const basis = dialog.getByRole("table", { name: "逐項評估依據" });
    const details = basis.locator("tbody tr");
    assert.equal(await details.count(), expected.length);
    const reasons = [];
    for (const [i, [ref, , , , label, reason]] of expected.entries()) {
      const row = details.nth(i);
      await exact(row, ref);
      await exact(row, "上架版 1 · 說明版 desc-1");
      if (i < 2) await exact(row, "方案版 fixed-v1");
      await exact(row, `${label} · ${reason}`);
      reasons.push([ref, await row.locator("td").last().innerText()]);
    }
    steps.push({ profile, visible, subscribable, fields, reasons, reevaluation, drawer_reevaluation });
    if (capture) await screenshot(page, check, "reasons", basis);
    await button(dialog, "關閉").click();
    await dialog.waitFor({ state: "detached" });
  }

  check.stage = "entry";
  const before = await open(() => page.goto(origin + entry));
  check.stage = "evaluate";
  const first = check.width === 1280;
  assert.equal(before.stale, first);
  let body = before;
  if (first) {
    const evaluate = button(panel, "重新評估");
    assert.ok(await evaluate.isEnabled());
    const result = await exchange(reviewer, staff + "/evaluations", () => evaluate.click(), "POST");
    assert.equal(result.step.if_match, `"${before.version}"`);
    body = result.body;
    result.step.view = body;
  }
  check.stage = "compare";
  await compare(body, true);
  check.stage = "commit-effects";
  check.committed = await effects(actors, subject.tenant_id);
  // The verifier maps this interval to M03 and any independently retried delivery.
  if (first) assert.ok(check.committed.relayed_events > check.before.relayed_events);
  else assert.deepEqual(check.committed, check.before);
  assert.deepEqual(check.committed, { ...check.before, relayed_events: check.committed.relayed_events });

  check.stage = "reload";
  const reloaded = await open(() => page.reload());
  await screenshot(page, check, "reload", lookup);
  assert.deepEqual(reloaded, body);
  await compare(reloaded, false);

  check.stage = "denied";
  let reads = 0;
  page.on("request", request => { if (request.url().includes("/portfolio-matching")) reads++; });
  const denied = await exchange("sales", assessment, () => identity.selectOption("sales"));
  assert.equal(denied.body.code, "forbidden");
  assert.deepEqual(denied.body.field_errors, []);
  assert.equal(denied.body.current_version, null);
  assert.deepEqual(Object.keys(denied.body).sort(),
    ["code", "correlation_id", "current_version", "detail", "field_errors", "instance", "retryable", "status", "title", "type"]);
  const message = "此評估不存在或不在你的授權範圍。";
  await exact(page, message);
  const forbidden = await read(staff, actors.sales, 403);
  assert.deepEqual(Object.keys(forbidden).sort(), ["code", "correlation_id", "detail", "retryable", "status", "title", "type"]);
  assert.equal(forbidden.code, "matching_staff_required");
  const content = await page.locator(".screen").innerText();
  assert.equal(await page.locator("#matching-title, .matching-clarification, .screen :is(table, input, button)").count(), 0);
  for (const value of [subject.id, subject.customer_id, body.profile_version, body.rule_version,
    ...expected.flatMap(row => [row[0], row[1], row[5]])]) {
    assert.ok(!content.includes(value) && !JSON.stringify([denied.body, forbidden]).includes(value));
  }
  assert.equal(reads, 0);
  Object.assign(denied.step, { code: denied.body.code, message, matching_requests: reads, cleared: true });
  steps.push({ actor: "sales", method: "GET", path: staff, status: forbidden.status, code: forbidden.code });
  await screenshot(page, check, "denied", page.locator(".screen"));
}

// Playwright's locator timeout does not cover response bodies. Bound each
// viewport independently so a stalled exchange still leaves a failure trace.
async function withinDeadline(operation) {
  let timer;
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new DOMException("viewport deadline", "TimeoutError")), 60000);
  });
  try {
    return await Promise.race([operation, deadline]);
  } finally {
    clearTimeout(timer);
  }
}

async function main() {
  const load = createRequire(resolve("apps/admin/package.json"));
  assert.equal(load("playwright/package.json").version, load("./package.json").devDependencies.playwright);
  const { chromium } = load("playwright");
  if (origin === "--preflight") return;
  const { binding, entry, widths } = JSON.parse(readFileSync(0, "utf8"));
  const headed = binding.channel === "msedge";
  if (headed) assert.equal(process.platform, "win32");
  const actors = await ready(binding);
  const subject = JSON.parse(readFileSync("matching-subject.json", "utf8"));
  assert.equal(subject.tenant_id, binding.tenant_id);
  const browser = await chromium.launch({ channel: binding.channel, headless: !headed, args: ["--no-proxy-server"] });
  const trace = { binding, entry, platform: process.platform, os_version: release(), headed, checks: [] };
  try {
    for (const width of widths) {
      const context = await browser.newContext({ viewport: { width, height: 900 }, locale: "zh-TW",
        timezoneId: "Asia/Taipei", serviceWorkers: "block", acceptDownloads: false });
      const check = { width, steps: [], screenshots: {}, write_requests: 0, external_requests: 0 };
      trace.checks.push(check);
      let unhealthy = false;
      await context.routeWebSocket("**/*", socket => { unhealthy = true; socket.close(); });
      await context.route("**/*", route => {
        const request = route.request();
        const url = new URL(request.url());
        if (request.method() !== "GET") check.write_requests++;
        if (url.origin !== origin || url.username || url.password) check.external_requests++;
        const evaluation = request.method() === "POST" && url.href === origin + staffPath(subject) + "/evaluations";
        if (check.external_requests || (request.method() !== "GET" && !evaluation)) return route.abort();
        return route.continue();
      });
      const page = await context.newPage();
      page.setDefaultTimeout(15000);
      page.on("pageerror", () => { unhealthy = true; });
      page.on("crash", () => { unhealthy = true; });
      try {
        check.stage = "before";
        check.before = await effects(actors, binding.tenant_id);
        check.started = new Date().toISOString();
        await withinDeadline(matching(page, trace, check, actors, subject));
        check.stage = "viewport";
        const info = await page.evaluate(async () => ({
          width: innerWidth, height: innerHeight, locale: navigator.language,
          timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
          brands: (await navigator.userAgentData.getHighEntropyValues(["fullVersionList"])).fullVersionList,
        }));
        assert.equal(info.width, width);
        const brand = headed ? "Microsoft Edge" : "Google Chrome";
        const version = info.brands.find(item => item.brand === brand)?.version;
        Object.assign(check, { height: info.height, locale: info.locale, timezone: info.timezone, brand, version });
        check.stage = "effects";
        check.after = await effects(actors, binding.tenant_id);
        check.finished = new Date().toISOString();
        assert.deepEqual(check.after, check.committed);
        assert.ok(!unhealthy && check.write_requests === (width === 1280 ? 1 : 0) && !check.external_requests);
        check.result = "PASS";
        delete check.stage;
      } catch (error) {
        check.result = "FAIL";
        check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
        await screenshot(page, check, "failure").catch(() => {});
        console.error("S03.1", width, check.stage, check.failure);
        process.exitCode = 1;
      } finally {
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "matching.json"), JSON.stringify(trace, null, 2));
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S03.1 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
