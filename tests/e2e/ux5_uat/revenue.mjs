// S15.2. Read two runs through UI-30 and account for every embedded analytics GET.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";
import { isDeepStrictEqual } from "node:util";

const [origin, output] = process.argv.slice(2);
const operator = "finance-operator";
const base = "/api/v1/finance/revenue-runs";
const list = base + "?limit=30";
const metrics = "/api/v1/analytics/metrics";
const economics = "/api/v1/analytics/service-economics";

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

// Serialized by Playwright and also exercised against the mounted App in jsdom.
export function readRevenue(root, denied) {
  const panel = root.querySelector(":scope > section.panel:not(.analytics)");
  const analytics = root.querySelector(".analytics");
  const nodes = selector => Array.from(panel.querySelectorAll(selector));
  const text = node => node.textContent.trim();
  return {
    heading: nodes("h2").map(text),
    rows: nodes("li").map(text),
    buttons: nodes("button, [role=button]").map(node => [text(node), node.disabled]),
    inputs: nodes("input, select, textarea").map(node => [node.name, node.value]),
    title: nodes("h3").map(text),
    fields: nodes("p:not([role])").map(text),
    digest: nodes("code").map(text),
    alerts: nodes("[role=alert]").map(text),
    economics: Array.from(analytics.querySelectorAll(".analytics-economics > h3"), text),
    deniedText: denied ? root.textContent : null,
    hidden: nodes("h2, li, button, input, h3, p, code, [role=alert]").filter(node =>
      node.checkVisibility ? !node.checkVisibility({ visibilityProperty: true, opacityProperty: true }) :
        node.closest("[hidden]")).length,
  };
}

export function matchesRevenue(view, rows, row, problems, lookup) {
  const money = m => m.amount + " " + m.currency;
  const period = r => r.period_start + " 至 " + r.period_end;
  const alerts = problems.map(p => "操作失敗：" + p.code + "：" + p.detail + "（" + p.correlation_id + "）");
  const fields = [];
  if (row) {
    fields.push(row.state + " · 政策 " + row.recognition_policy_version + " · 未稅認列 " +
      money(row.recognized_untaxed_total) + " · 預收餘額 " + money(row.deferred_remaining) + " · " + row.entry_count + " 筆",
      "計算 SHA-256 " + row.calculation_manifest_sha256);
    if (row.journal_ids.length) fields.push("總帳索引 " + row.journal_ids.join("、"));
  }
  return isDeepStrictEqual(view, {
    heading: ["期間收入認列"],
    rows: rows.map(r => period(r) + " · " + r.state + " · " + money(r.recognized_untaxed_total)),
    buttons: [["查詢", false], ["重新整理", false], ...rows.map(r => [period(r), false])],
    inputs: [["id", lookup]], title: row ? ["批次 " + row.id] : [], fields,
    digest: row ? [row.calculation_manifest_sha256] : [], alerts, hidden: 0,
    economics: alerts.length ? [] : ["三條服務鏈的收入與成本"],
    deniedText: alerts.length ? "收款與對帳退款案件收入認列月結與匯出支出與應付獎金調整經營分析與單位服務經濟" +
      "資料模式已接通的模組資料合成對帳情境分析起始日分析結束日（不含）基準起日基準迄日（不含）套用" +
      "依台北時間查詢，每期最長 366 天。基準期間留空可查單期。查資料缺口目前身分無權查看此資料。重試" +
      "期間收入認列認列批次 ID查詢重新整理" + alerts.join("") : null,
  });
}

export function checkAnalytics(http, denied) {
  const [, overview, ledger] = http;
  const url = new URL(overview.path, "https://example.invalid");
  const query = new URLSearchParams({
    period_start: url.searchParams.get("period_start"), period_end: url.searchParams.get("period_end"),
    mode: "module_data",
  });
  assert.equal(overview.path, metrics + "?" + query);
  if (denied) {
    assert.equal(overview.body.code, "ANALYTICS_ACCESS_DENIED");
    assert.equal(ledger, undefined);
    return;
  }
  assert.equal(overview.body.can_view_economics, true);
  assert.equal(overview.body.mode, "module_data");
  query.set("as_of", overview.body.period.as_of);
  assert.equal(ledger.path, economics + "?" + query);
  assert.deepEqual(ledger.body.period, overview.body.period);
  assert.equal(ledger.body.metric_version, overview.body.metric_version);
  assert.equal(ledger.body.mode, overview.body.mode);
}

async function press(page, button, key) {
  assert.ok(await button.evaluate(node => node === document.activeElement && !node.disabled));
  const observed = await button.evaluateHandle(node => {
    const result = {};
    node.addEventListener("keydown", event => {
      if (event.isTrusted && document.activeElement === node) result.key = event.key;
    }, { once: true });
    return result;
  });
  try {
    await page.keyboard.press(key);
    const event = await observed.jsonValue();
    assert.equal(event.key, key);
    return event.key;
  } finally {
    await observed.dispose();
  }
}

async function screenshot(page, check, phase) {
  const path = join(output, "revenue-" + phase + "-" + check.width + ".png");
  const image = await page.screenshot({ path, timeout: 5000, mask: [page.locator(".identity")] });
  check.screenshots[phase] = createHash("sha256").update(image).digest("hex");
}

// useAnalytics rejects 403 before reading the body. Drain a clone so Chromium
// can finish the response for Playwright's independent response.json() check.
// This function is serialized into the page immediately before the actor switch.
export function observeDeniedMetrics(path) {
  const fetch = globalThis.fetch.bind(globalThis);
  globalThis.fetch = async (...args) => {
    const response = await fetch(...args);
    if (response.status === 403 && response.url) {
      const url = new URL(response.url);
      if (url.origin === location.origin && url.pathname === path) {
        await response.clone().arrayBuffer();
      }
    }
    return response;
  };
}

async function revenue(page, trace, check, actors) {
  const screen = page.locator(".screen");
  const panel = screen.locator(":scope > section.panel:not(.analytics)");
  const identity = page.locator(".identity select");
  const buttons = panel.locator("li button");
  const problems = [];
  let rows = [];

  async function visit(phase, paths, action, row = null, lookup = "") {
    const denied = phase.startsWith("denied");
    const actor = actors[denied ? "sales" : operator];
    async function timed(stage, operation) {
      const start = performance.now();
      const log = result => console.error("S15.2", check.width, phase, stage, result,
        Math.round(performance.now() - start), "ms");
      log("start");
      try {
        const value = await operation();
        log("ok");
        return value;
      } catch (error) {
        log(error.name === "TimeoutError" ? "timeout" : "error");
        throw error;
      }
    }
    const waiting = paths.map((path, index) => timed("response-" + index, () => page.waitForResponse(r =>
      path === metrics || path === economics ? new URL(r.url()).pathname === path : r.url() === origin + path)));
    const [responses, keys] = await Promise.all([Promise.all(waiting), timed("action", action)]);
    assert.equal(await timed("identity", () => identity.inputValue()), actor.key);
    assert.equal(page.url(), origin + trace.entry);
    const http = [];
    for (const [index, response] of responses.entries()) {
      const request = response.request();
      await timed("headers-" + index, async () => {
        assert.ok((await request.allHeaders()).authorization === actor.authorization);
      });
      const headers = response.headers();
      assert.equal(response.status(), denied ? 403 : 200);
      http.push({ actor: actor.key, actor_id: actor.actor_id, method: request.method(),
        path: response.url().slice(origin.length), status: response.status(), etag: headers.etag ?? null,
        correlation: headers["x-correlation-id"], body: await timed("json-" + index, () => response.json()) });
    }
    if (phase === "list" || phase === "denied") checkAnalytics(http, denied);
    if (phase === "list") {
      rows = http[0].body.items;
      assert.equal(rows.length, 2);
      for (const item of rows) assert.match(item.id, /^[0-9a-f-]{36}$/);
    }
    if (row) {
      // The detail repeats the list row and adds the service days behind it. receipt.py recomputes those.
      const { entries, exceptions, superseded, ...summary } = http[0].body;
      assert.deepEqual(summary, row);
      assert.deepEqual([entries.length, exceptions, superseded], [row.entry_count, [], false]);
      assert.equal(http[0].etag, '"' + row.version + '"');
    }
    if (denied) problems.push(http[0].body);
    const targets = denied ? [panel.getByRole("alert").nth(problems.length - 1),
      screen.locator(".analytics [role=alert]")] : [buttons.nth(1), screen.locator(".analytics-economics")];
    if (row) targets.push(panel.getByRole("heading", { name: "批次 " + row.id, exact: true }));
    // Preserve a complete but wrong rendering as a measured failure.
    await Promise.all(targets.map((target, index) => timed("dom-" + index, () => target.waitFor({ timeout: 5000 })).catch(error => {
      if (error.name !== "TimeoutError") throw error;
    })));
    const view = await timed("view", () => screen.evaluate(readRevenue, denied));
    if (!matchesRevenue(view, denied ? [] : rows, row, problems, lookup)) check.failures.push(phase);
    check.steps.push({ phase, http, keys: Array.isArray(keys) ? keys : [], view,
      roles: actor.roles, actor_type: actor.actor_type });
    await timed("scroll", () => panel.evaluate(node => node.scrollIntoView({ block: "center" })));
    const box = await timed("bounds", () => panel.boundingBox());
    assert.ok(box && box.y >= 0 && box.y + box.height <= 900);
    await timed("screenshot", () => screenshot(page, check, phase));
  }

  await visit("list", [list, metrics, economics], () => page.goto(origin + trace.entry));
  for (const state of ["calculated", "posted"]) {
    const index = rows.findIndex(row => row.state === state);
    const row = rows[index];
    await visit(state, [base + "/" + row.id], async () => {
      let current = panel.getByRole("button", { name: "重新整理", exact: true });
      await current.focus();
      const keys = [];
      for (let i = 0; i <= index; i++) {
        keys.push(await press(page, current, "Tab"));
        current = buttons.nth(i);
      }
      keys.push(await press(page, current, "Enter"));
      return keys;
    }, row);
  }
  await page.evaluate(observeDeniedMetrics, metrics);
  await visit("denied", [list, metrics], async () => { await identity.selectOption("sales"); });
  const id = rows.find(row => row.state === "posted").id;
  await visit("denied_detail", [base + "/" + id], async () => {
    const input = panel.getByLabel("認列批次 ID");
    await input.fill(id);
    return [await press(page, input, "Enter")];
  }, null, id);
}

export function allowRequest(request, origin, entry, check) {
  const url = new URL(request.url());
  if (request.method() !== "GET") check.write_requests++;
  if (url.origin !== origin || url.username || url.password) check.external_requests++;
  if (check.external_requests || check.write_requests) return false;
  if (url.pathname.startsWith("/api/")) {
    check.read_requests++;
    return url.href === origin + list || [metrics, economics].includes(url.pathname) ||
      Boolean(check.steps[0]?.http[0].body.items.some(row => url.href === origin + base + "/" + row.id));
  }
  return url.href === origin + entry.split("#")[0] || url.pathname.startsWith("/admin/assets/") ||
    ["/favicon.ico", "/health/ready", "/internal/platform/dev-identities"].includes(url.pathname) && !url.search;
}

async function main() {
  const load = createRequire(resolve("apps/admin/package.json"));
  assert.equal(load("playwright/package.json").version, load("./package.json").devDependencies.playwright);
  const { chromium } = load("playwright");
  if (origin === "--preflight") return;
  const { binding, entry, widths } = JSON.parse(readFileSync(0, "utf8"));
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
      const check = { width, steps: [], screenshots: {}, failures: [], read_requests: 0,
        write_requests: 0, external_requests: 0 };
      trace.checks.push(check);
      let unhealthy = false;
      await context.routeWebSocket("**/*", socket => { check.external_requests++; socket.close(); });
      await context.route("**/*", route => {
        if (!allowRequest(route.request(), origin, entry, check)) {
          unhealthy = true;
          return route.abort();
        }
        return route.continue();
      });
      const page = await context.newPage();
      page.setDefaultTimeout(10000);
      page.on("pageerror", () => { unhealthy = true; });
      page.on("crash", () => { unhealthy = true; });
      let timer;
      try {
        check.before = await effects(actors["platform-admin"], binding.tenant_id);
        check.started = new Date().toISOString();
        await Promise.race([revenue(page, trace, check, actors), new Promise((_, reject) => {
          timer = setTimeout(() => reject(new DOMException("viewport deadline", "TimeoutError")), 60000);
        })]);
        const info = await page.evaluate(async () => ({
          width: innerWidth, height: innerHeight, locale: navigator.language,
          timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
          brands: (await navigator.userAgentData.getHighEntropyValues(["fullVersionList"])).fullVersionList,
        }));
        assert.equal(info.width, width);
        const brand = headed ? "Microsoft Edge" : "Google Chrome";
        const version = info.brands.find(item => item.brand === brand)?.version;
        Object.assign(check, { height: info.height, locale: info.locale, timezone: info.timezone, brand, version });
        check.after = await effects(actors["platform-admin"], binding.tenant_id);
        check.finished = new Date().toISOString();
        assert.deepEqual(check.after, check.before);
        assert.ok(!unhealthy && check.read_requests === 8 && !check.write_requests && !check.external_requests);
        check.result = check.failures.length ? "FAIL" : "PASS";
      } catch (error) {
        check.result = "FAIL";
        check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
        await screenshot(page, check, "failure").catch(() => {});
        console.error("S15.2", width, check.steps.length, check.failure);
      } finally {
        clearTimeout(timer);
        if (check.result === "FAIL") process.exitCode = 1;
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "revenue.json"), JSON.stringify(trace, null, 2));
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S15.2 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
