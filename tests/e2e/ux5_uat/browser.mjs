// Run from the exported product, with that product's pinned Playwright dependency.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { release } from "node:os";
import { setTimeout as delay } from "node:timers/promises";

function playwright() {
  const load = createRequire(resolve("apps/admin/package.json"));
  const pinned = load("./package.json").devDependencies.playwright;
  assert.equal(load("playwright/package.json").version, pinned);
  return load("playwright").chromium;
}

async function read(origin, path, identity) {
  const response = await fetch(origin + path, {
    headers: identity ? { Authorization: identity.authorization } : {},
    redirect: "error", signal: AbortSignal.timeout(10000),
  });
  assert.equal(response.status, 200);
  return response.json();
}

async function ready(origin, tenant) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/);
  assert.equal(new URL(origin).origin, origin);
  for (let i = 0; i < 60; i++) {
    const status = await read(origin, "/health/ready").catch(() => null);
    if (!status) {
      await delay(250);
      continue;
    }
    assert.equal(status.status, "ready");
    assert.equal(status.environment, "test");
    assert.equal(status.provider_mode, "synthetic");
    assert.equal(status.loaded_modules, 14);
    const { tenant_id, items } = await read(origin, "/internal/platform/dev-identities");
    assert.equal(tenant_id, tenant);
    const agent = items.find(row => row.key === "service-agent");
    const auditor = items.find(row => row.key === "platform-admin");
    assert.ok(agent.roles.includes("service_agent") && auditor.roles.includes("platform_admin"));
    return { agent, auditor };
  }
  throw Error("Synthetic workbench unavailable");
}

// Only retain synthetic record keys and counts. Never serialize response bodies or headers.
async function snapshot(origin, { agent, auditor }, tenant) {
  const { items } = await read(origin, "/api/v1/work-items", agent);
  const world = await read(origin, "/internal/platform/world", auditor);
  const outbox = await read(origin, "/internal/platform/outbox", auditor);
  assert.equal(world.tenant_id, tenant);
  const ids = items.filter(row => row.status === "completed" && row.title.startsWith("合成瀏覽器驗收案件 "))
    .map(row => row.work_item_id).sort();
  return { ids, relayed_events: world.relayed_events, outbox: outbox.items.length };
}

export function assertCompleted(actual, negative) {
  assert.equal(actual, negative ? 13 : 12, "completed-count");
}

async function workbench(browser, origin, output, identities, trace, width) {
  const { binding, entry } = trace;
  const viewport = { width, height: 900 };
  const context = await browser.newContext({
    viewport, locale: "zh-TW", timezoneId: "Asia/Taipei", serviceWorkers: "block", acceptDownloads: false,
  });
  let writes = 0;
  let unhealthy = false;
  try {
    await context.routeWebSocket("**/*", socket => socket.close());
    await context.route("**/*", async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (!["GET", "HEAD"].includes(request.method())) writes++;
      try {
        assert.ok(!writes && url.origin === origin && !url.username && !url.password);
        const response = await route.fetch({ maxRedirects: 0 });
        assert.ok(response.status() < 300 || response.status() >= 400);
        await route.fulfill({ response });
      } catch {
        unhealthy = true;
        await route.abort().catch(() => {});
      }
    });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on("pageerror", () => { unhealthy = true; });
    page.on("crash", () => { unhealthy = true; });
    const before = await snapshot(origin, identities, binding.tenant_id);
    await page.goto(origin + entry);
    const filter = page.getByRole("combobox", { name: "顯示狀態" });
    await filter.selectOption("completed");
    await page.getByRole("searchbox", { name: "搜尋工作" }).fill("合成瀏覽器驗收案件");
    const cards = page.getByRole("article").filter({ hasText: "合成瀏覽器驗收案件 " });
    await cards.nth(11).waitFor();
    const ids = (await cards.evaluateAll(rows => rows.map(row => row.id))).sort();
    assert.equal(page.url(), origin + entry);
    assert.equal(await page.locator(".identity select").inputValue(), identities.agent.key);
    assert.equal(await filter.inputValue(), "completed");
    const info = await page.evaluate(async () => ({
      width: innerWidth, height: innerHeight, locale: navigator.language,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      brands: (await navigator.userAgentData.getHighEntropyValues(["fullVersionList"])).fullVersionList,
    }));
    const brand = binding.channel === "msedge" ? "Microsoft Edge" : "Google Chrome";
    const version = info.brands.find(item => item.brand === brand)?.version;
    assert.match(version, /^\d+\.\d+\.\d+\.\d+$/);
    delete info.brands;
    const png = await page.screenshot({ path: join(output, `work-${width}.png`) });
    const after = await snapshot(origin, identities, binding.tenant_id);
    writeFileSync(join(output, `effects-${width}.json`), JSON.stringify({
      binding, width, before, after, write_requests: writes,
      screenshot_sha256: createHash("sha256").update(png).digest("hex"),
    }));
    trace.checks.push({ ...info, version, brand, ids, expected: binding.negative ? 13 : 12,
      role: identities.agent.key, filter: "completed", search: "合成瀏覽器驗收案件" });
    assert.deepEqual(before, after);
    assert.deepEqual(ids, before.ids);
    assert.equal(writes, 0);
    assert.ok(!unhealthy);
    assertCompleted(ids.length, binding.negative);
  } finally {
    await context.close();
  }
}

async function main(origin, output) {
  const chromium = playwright();
  if (origin === "--preflight") return;
  const { binding, entry, widths } = JSON.parse(readFileSync(0, "utf8"));
  const headed = binding.channel === "msedge";
  if (headed) assert.equal(process.platform, "win32");
  const trace = { binding, entry, platform: process.platform, os_version: release(), headed, checks: [] };
  const identities = await ready(origin, binding.tenant_id);
  const browser = await chromium.launch({
    channel: binding.channel, headless: !headed, args: ["--no-proxy-server"],
  });
  try {
    for (const width of widths) await workbench(browser, origin, output, identities, trace, width);
    trace.result = "PASS";
  } catch (error) {
    trace.result = "FAIL";
    trace.reason = error.code === "ERR_ASSERTION" && error.message.startsWith("completed-count")
      ? "completed-count" : "workbench-interaction";
    process.exitCode = 1;
    console.error(trace.reason);
  } finally {
    await browser.close();
    writeFileSync(join(output, "browser.json"), JSON.stringify(trace, null, 2));
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(...process.argv.slice(2)).catch(() => {
    console.error("UX5 setup or capture failed. Check pinned Playwright, browser channel and synthetic fixture.");
    process.exitCode = 2;
  });
}
