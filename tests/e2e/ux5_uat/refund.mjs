// S16.2. The fixture has already submitted once. Only the mounted App may read M14 here.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);
const operator = "finance-operator";
const digest = data => createHash("sha256").update(data).digest("hex");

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
    assert.deepEqual([status.status, status.environment, status.provider_mode, status.loaded_modules],
      ["ready", "test", "synthetic", 14]);
    const { tenant_id, items } = await read("/internal/platform/dev-identities");
    assert.equal(tenant_id, binding.tenant_id);
    return Object.fromEntries([operator, "sales", "platform-admin"].map(key => {
      const actor = items.find(row => row.key === key);
      assert.equal(actor.actor_type, "human");
      assert.ok(actor.roles.includes(key.replace("-", "_")));
      return [key, actor];
    }));
  }
  throw Error("synthetic fixture unavailable");
}

async function effects(admin, tenant) {
  const world = await read("/internal/platform/world", admin);
  const outbox = await read("/internal/platform/outbox", admin);
  assert.equal(world.tenant_id, tenant);
  return { outbox: outbox.items.length, relayed_events: world.relayed_events,
    assets: world.assets.length, pending_retries: world.pending_retries.length };
}

async function screenshot(page, check, state, target) {
  if (target) await target.evaluate(el => el.scrollIntoView({ block: "center" }));
  const path = join(output, `refund-${state}-${check.width}.png`);
  const image = await page.screenshot({ path, timeout: 5000, mask: [page.locator(".identity")] });
  check.screenshots[state] = digest(image);
}

// Shared with the socket-free App replay. Inspect all actions, including disabled controls.
export function readRefund(root) {
  const panel = root.querySelector(":scope > section.panel");
  const texts = selector => Array.from(panel.querySelectorAll(selector), node => node.textContent.trim());
  return {
    heading: texts(":scope > h2"),
    fields: texts(":scope > dl > dd"),
    unknown: texts('[data-state="unknown"] :is(h3,p)'),
    guidance: texts(":scope > p:last-child"),
    payment: texts('[aria-label="原付款及履約"] > dl > dd:first-of-type'),
    links: Array.from(panel.querySelectorAll("a"), a => [a.textContent.trim(), a.getAttribute("href")]),
    buttons: Array.from(root.querySelectorAll("button, [role=button]"), b => [b.textContent.trim(), b.disabled]),
    forms: root.querySelectorAll("form, input, select, textarea").length,
  };
}

export function assertRefund(subject, http, view) {
  const { refund, source } = http.body;
  assert.deepEqual([refund.id, refund.original_payment_id, refund.version],
    [subject.id, subject.original_payment_id, subject.version]);
  assert.equal(http.etag, '"' + subject.version + '"');
  assert.equal(source.payment_id, subject.original_payment_id);
  assert.equal(refund.state, "reconciliation_required");
  assert.deepEqual(refund.allowed_actions, []);
  assert.equal(view.fields[0], "外部結果未知，待查原單");
  assert.equal(view.fields[3], source.payment_id);
  assert.equal(view.unknown[0], "結果未知");
  assert.ok(view.unknown[1].includes("原請求 " + refund.id));
  assert.ok(view.unknown[2].includes("確認未成立前不可重送"));
  assert.deepEqual(view.guidance, ["請先核對原退款結果，無法在此重複送出。"]);
  assert.deepEqual(view.links[0], ["前往作業與事件查原單", "#/operations/jobs"]);
  assert.deepEqual(view.buttons, [["重查進度", false], ["查詢原筆", false]]);
  assert.equal(view.forms, 0);
}

async function refund(page, trace, check, actors, subject) {
  const screen = page.locator(".screen");
  const identity = page.locator(".identity select");
  const route = trace.entry.replace(":id", subject.id);
  const base = "/api/v1/finance/refunds/" + subject.id;
  const warning = screen.locator('[role="status"][data-state="unknown"]');
  const lookup = warning.getByRole("button", { name: "查詢原筆", exact: true });
  const link = screen.getByRole("link", { name: "前往作業與事件查原單", exact: true });
  const heading = screen.getByRole("heading", { name: "退款 " + subject.id, exact: true });
  const guidance = screen.getByText("請先核對原退款結果，無法在此重複送出。", { exact: true });
  let original;

  async function query() {
    await screen.getByRole("button", { name: "重查進度", exact: true }).focus();
    await page.keyboard.press("Tab");
    assert.ok(await lookup.evaluate(el => el === document.activeElement));
    await page.keyboard.press("Enter");
    return ["Tab", "Enter"];
  }

  const actions = {
    initial: () => page.goto(origin + route),
    lookup: query,
    reload: () => page.reload(),
    denied: () => identity.selectOption("sales"),
  };
  for (const [phase, act] of Object.entries(actions)) {
    check.stage = phase;
    const denied = phase === "denied";
    const actor = actors[denied ? "sales" : operator];
    const path = denied ? base : base + "/impact";
    const [response, keys] = await Promise.all([
      page.waitForResponse(async r => r.url() === origin + path &&
        (await r.request().allHeaders()).authorization === actor.authorization),
      act(),
    ]);
    assert.equal(await identity.inputValue(), actor.key);
    const headers = response.headers();
    const http = { actor: actor.key, actor_id: actor.actor_id, method: response.request().method(),
      path: response.url().slice(origin.length), status: response.status(), etag: headers.etag ?? null,
      correlation: headers["x-correlation-id"], body: await response.json() };
    assert.equal(http.method, "GET");
    assert.equal(http.status, denied ? 403 : 200);
    const step = { phase, entry: page.url().slice(origin.length), http, actor_type: actor.actor_type, roles: actor.roles };
    assert.equal(step.entry, route);
    if (phase === "initial" || phase === "reload") {
      step.navigation = await page.evaluate(() => performance.getEntriesByType("navigation")[0].type);
      assert.equal(step.navigation, phase === "initial" ? "navigate" : "reload");
    }
    if (phase === "lookup") step.keys = keys;
    check.steps.push(step);
    await heading.waitFor();
    if (denied) {
      const alert = screen.getByRole("alert");
      await alert.waitFor();
      step.view = await screen.evaluate(readRefund);
      assert.equal(http.body.code, "forbidden");
      assert.deepEqual(step.view.fields, []);
      assert.equal(await screen.locator("dl, table, [data-state=unknown]").count(), 0);
      const text = await screen.textContent();
      for (const value of [subject.original_payment_id, original.refund.customer_id,
        original.refund.contract_id, original.customer_request_evidence_id]) assert.ok(!text.includes(value));
      await screenshot(page, check, phase, alert);
    } else {
      for (const target of [warning, lookup, link, guidance, warning.getByRole("heading"),
        warning.locator("p").first(), warning.locator("p").last(), screen.getByText(subject.original_payment_id,
          { exact: true })]) await target.waitFor();
      step.view = await screen.evaluate(readRefund);
      assertRefund(subject, http, step.view);
      original ??= http.body;
      assert.deepEqual(http.body, original);
      const target = { initial: warning, lookup: guidance, reload: heading }[phase];
      await screenshot(page, check, phase, target);
    }
  }
}

async function main() {
  const load = createRequire(resolve("apps/admin/package.json"));
  assert.equal(load("playwright/package.json").version, load("./package.json").devDependencies.playwright);
  const { chromium } = load("playwright");
  if (origin === "--preflight") return;
  const { binding, entry, widths } = JSON.parse(readFileSync(0, "utf8"));
  const subject = JSON.parse(readFileSync("refund-subject.json", "utf8"));
  assert.match(subject.id, /^[a-f0-9-]{36}$/);
  assert.equal(binding.tool_sha, binding.product_sha);
  const headed = binding.channel === "msedge";
  if (headed) assert.equal(process.platform, "win32");
  const actors = await ready(binding);
  const browser = await chromium.launch({ channel: binding.channel, headless: !headed, args: ["--no-proxy-server"] });
  const trace = { binding, entry, platform: process.platform, os_version: release(), headed, checks: [] };
  try {
    for (const width of widths) {
      const context = await browser.newContext({ viewport: { width, height: 900 }, locale: "zh-TW",
        timezoneId: "Asia/Taipei", serviceWorkers: "block", acceptDownloads: false });
      const check = { width, steps: [], screenshots: {}, read_requests: 0, write_requests: 0, external_requests: 0 };
      trace.checks.push(check);
      let unhealthy = false;
      const reads = [];
      await context.routeWebSocket("**/*", socket => { unhealthy = true; socket.close(); });
      await context.route("**/*", route => {
        const request = route.request();
        const url = new URL(request.url());
        if (request.method() !== "GET") check.write_requests++;
        if (url.origin !== origin || url.username || url.password) check.external_requests++;
        if (check.external_requests || request.method() !== "GET") return route.abort();
        if (url.pathname.startsWith("/api/v1/")) reads.push(request);
        return route.continue();
      });
      const page = await context.newPage();
      page.setDefaultTimeout(10000);
      page.on("pageerror", () => { unhealthy = true; });
      page.on("crash", () => { unhealthy = true; });
      let timer;
      try {
        check.stage = "before";
        check.before = await effects(actors["platform-admin"], binding.tenant_id);
        check.started = new Date().toISOString();
        await Promise.race([refund(page, trace, check, actors, subject), new Promise((_, reject) => {
          timer = setTimeout(() => reject(new DOMException("viewport deadline", "TimeoutError")), 60000);
        })]);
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
        check.after = await effects(actors["platform-admin"], binding.tenant_id);
        for (const request of reads) {
          if ((await request.allHeaders()).authorization) check.read_requests++;
          else {
            assert.equal(request.url(), origin + "/api/v1/finance/refunds/" + subject.id + "/impact");
            assert.equal((await request.response()).status(), 401);
          }
        }
        check.finished = new Date().toISOString();
        assert.deepEqual(check.after, check.before);
        assert.ok(!unhealthy && check.read_requests === 4 && !check.write_requests && !check.external_requests);
        check.result = "PASS";
        delete check.stage;
      } catch (error) {
        check.result = "FAIL";
        check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
        await screenshot(page, check, "failure").catch(() => {});
        console.error("S16.2", width, check.stage, check.failure);
        process.exitCode = 1;
      } finally {
        clearTimeout(timer);
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "refund.json"), JSON.stringify(trace, null, 2));
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S16.2 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
