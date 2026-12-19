// S19.1. Observe the mounted AccessScreen. Only the denied detail needs a separate GET.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);
const operator = "hr-supervisor", denied = "member-a";
const base = "/api/v1/people/staff";
const digest = value => createHash("sha256").update(value).digest("hex");
async function read(path, actor) {
  const response = await fetch(origin + path, { redirect: "error", signal: AbortSignal.timeout(10000),
    headers: actor ? { Authorization: actor.authorization } : {} });
  assert.equal(response.status, 200);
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
    return Object.fromEntries([operator, denied, "analyst-signer", "platform-admin"].map(key => {
      const actor = items.find(row => row.key === key);
      assert.equal(actor.actor_type, key === denied ? "customer" : "human");
      assert.ok(actor.roles.includes(key === denied ? "member" : key.replace("-", "_")));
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
  const path = join(output, `people-${state}-${check.width}.png`);
  const image = await page.screenshot({ path, timeout: 5000, mask: [page.locator(".identity")] });
  check.screenshots[state] = digest(image);
}

// Use the same extraction on the real page and the socket-free mounted App.
export function readStaff(root) {
  const select = root.querySelector(":scope > label select");
  const panel = root.querySelector(":scope > section.panel");
  const text = node => node.textContent.replace(/\s+/gu, "");
  const texts = (node, selector) => Array.from(node.querySelectorAll(selector), text);
  return {
    policy: text(root.querySelector(":scope > p")),
    pending: texts(root, ":scope > details[open] li"),
    options: Array.from(select.options, option => [option.value, option.label]),
    selected: select.value,
    header: texts(panel, ":scope > h3, :scope > p"),
    summaries: texts(panel, ":scope > details > summary"),
    expanded: texts(panel, ":scope > details[open] p, :scope > details[open] dt, :scope > details[open] dd"),
    forms: root.querySelectorAll("form").length,
  };
}

export function assertStaff(list, detail, view) {
  const { staff, history, policy } = detail.body;
  const row = list.items.find(item => item.staff_id === view.selected);
  assert.deepEqual(staff, row);
  assert.equal(detail.etag, `"${row.revision}"`);
  assert.deepEqual(policy, list.policy);
  assert.equal(view.policy, `公司制度${policy.status}・合成規則${policy.version}。`);
  assert.deepEqual(view.options, list.items.map(item => [item.staff_id, item.name + "（在職）"]));
  const time = value => value ? new Date(value).toLocaleString("zh-TW", {
    timeZone: "Asia/Taipei",
  }).replace(/\s+/gu, "") : "—";
  assert.deepEqual(view.header, [
    row.name + "・在職", `人員ID${row.staff_id}・版本${row.revision}`,
    `有效職務${row.roles.join("、") || "—"}・複核期限${time(row.review_due_at)}`,
    ...(!history.length ? ["目前沒有已記錄的異動。"] : []),
  ]);
  const labels = { qualification: "資格登錄", training: "訓練紀錄", review: "職權定期複核" };
  assert.deepEqual(view.summaries, history.toReversed().map(change =>
    `${labels[change.kind]}・已核准・${time(change.proposed_at)}`));
  assert.equal(view.forms, 0);
}

async function people(page, trace, check, actors) {
  const identity = page.locator(".identity select");
  const root = page.locator('.screen [aria-label="人員資格與權限"]');
  const picker = root.getByRole("combobox", { name: "選擇人員" });
  const signer = actors["analyst-signer"].actor_id;
  const detailPath = base + "/" + signer;

  async function observe(key, match) {
    const actor = actors[key];
    const response = await page.waitForResponse(async r => match(r.url()) && r.request().method() === "GET"
      && (await r.request().allHeaders()).authorization === actor.authorization);
    const headers = response.headers();
    return { actor: key, actor_id: actor.actor_id, method: response.request().method(),
      path: response.url().slice(origin.length), status: response.status(), etag: headers.etag ?? null,
      correlation: headers["x-correlation-id"], body: await response.json() };
  }

  let list;
  for (const phase of ["initial", "switch", "reload", "reselect"]) {
    check.stage = phase;
    const load = phase === "initial" || phase === "reload";
    const step = { phase, http: {} };
    check.steps.push(step);
    // The App selects the first directory row automatically on each new document.
    // Arm both observers before navigation so even a fast detail is captured.
    const [directory, detail] = await Promise.all([
      load ? observe(operator, url => url === origin + base) : null,
      observe(operator, url => url.startsWith(origin + base + "/")),
      load ? (phase === "initial" ? page.goto(origin + trace.entry) : page.reload()) : picker.selectOption(signer),
    ]);
    if (load) {
      step.http.list = directory;
      assert.equal(directory.status, 200);
      if (list) assert.deepEqual(directory.body, list);
      list = directory.body;
      step.navigation = await page.evaluate(() => performance.getEntriesByType("navigation")[0].type);
      assert.equal(step.navigation, phase === "initial" ? "navigate" : "reload");
    }
    step.http.detail = detail;
    const id = load ? list.items[0].staff_id : signer;
    assert.notEqual(list.items[0].staff_id, signer);
    assert.equal(detail.path, base + "/" + id);
    assert.equal(detail.status, 200);
    assert.equal(await identity.inputValue(), operator);
    step.entry = page.url().slice(origin.length);
    assert.equal(step.entry, trace.entry);
    const panel = root.locator(":scope > section.panel");
    const displayed = panel.getByText(`人員 ID ${id}・版本 ${detail.body.staff.revision}`, { exact: true });
    await displayed.waitFor();
    assert.equal(await picker.inputValue(), id);
    let target = displayed;
    if (phase === "reload") {
      await root.getByText("待公司核定項目", { exact: true }).click();
      await root.locator(":scope > details li").first().waitFor();
    } else if (!load) {
      const qualification = phase === "switch";
      const summary = panel.locator("summary").filter({ hasText: qualification ? "資格登錄" : "職權定期複核" });
      await summary.focus();
      await summary.press("Enter");
      target = panel.locator("details[open] dd").first();
      await target.waitFor();
      const [credential, , review] = detail.body.history;
      assert.equal(await target.innerText(), qualification ? credential.details.credential_id : review.details.review_due_at);
    }
    for (const field of await panel.locator(":scope > h3, :scope > p, summary, details[open] :is(p, dt, dd)").all()) {
      assert.ok(await field.isVisible());
    }
    step.view = await root.evaluate(readStaff);
    assertStaff(list, detail, step.view);
    await screenshot(page, check, phase, target);
  }

  check.stage = "denied";
  const [refused] = await Promise.all([
    observe(denied, url => url === origin + base), identity.selectOption(denied),
  ]);
  assert.equal(await identity.inputValue(), denied);
  const alert = root.locator('[data-state="denied"][role="alert"]');
  await alert.getByText("此區內容需要授權角色", { exact: true }).waitFor();
  const message = await alert.locator("p").innerText();
  assert.equal(message, "請洽授權人員接手。參考代碼：" + refused.correlation);
  assert.equal(await root.locator("select, details, form, button, .people-stack").count(), 0);
  const screen = await page.locator(".screen").textContent();
  for (const row of list.items) assert.ok(!screen.includes(row.staff_id) && !screen.includes(row.name));
  const response = await fetch(origin + detailPath, { redirect: "error", signal: AbortSignal.timeout(10000),
    headers: { Authorization: actors[denied].authorization } });
  const detail = { actor: denied, actor_id: actors[denied].actor_id, method: "GET", path: detailPath,
    status: response.status, etag: response.headers.get("etag"), correlation: response.headers.get("x-correlation-id"),
    body: await response.json() };
  check.steps.push({ phase: "denied", entry: page.url().slice(origin.length), http: { list: refused, detail },
    cleared: true, message });
  for (const item of [refused, detail]) {
    assert.equal(item.status, 403);
    assert.equal(item.body.code, "PEOPLE_STAFF_REQUIRED");
    assert.equal(item.body.correlation_id, item.correlation);
  }
  await screenshot(page, check, "denied", alert);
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
        if (check.external_requests || request.method() !== "GET") return route.abort();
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
        await withinDeadline(people(page, trace, check, actors));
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
        assert.deepEqual(check.after, check.before);
        assert.ok(!unhealthy && check.write_requests === 0 && !check.external_requests);
        check.result = "PASS";
        delete check.stage;
      } catch (error) {
        check.result = "FAIL";
        check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
        await screenshot(page, check, "failure").catch(() => {});
        console.error("S19.1", width, check.stage, check.failure);
        process.exitCode = 1;
      } finally {
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "people.json"), JSON.stringify(trace, null, 2));
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S19.1 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
