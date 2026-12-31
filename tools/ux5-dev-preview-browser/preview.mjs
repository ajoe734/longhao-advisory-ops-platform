// Hosted Chrome collector for UX5 dev preview (separate instance from VM 127.0.0.1:8181).
// Loads Playwright from the pinned product's apps/admin/package.json.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const SENSITIVE_HEADERS = new Set([
  "authorization",
  "cookie",
  "set-cookie",
  "proxy-authorization",
  "x-api-key",
]);

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const EXPECTED_JS_PATH = "/admin/assets/index-DkeVC8xu.js";
const EXPECTED_CSS_PATH = "/admin/assets/index-C_h7sKW3.css";
const EXPECTED_ENTRY_PATH = "/admin/";

function sha256Hex(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

function isFavicon404Url(urlStr) {
  if (!urlStr) return false;
  try {
    return new URL(urlStr).pathname === "/favicon.ico";
  } catch {
    return urlStr.includes("/favicon.ico");
  }
}

function sanitizeHarObject(har, secretValues) {
  const cleaned = structuredClone(har);
  const entries = cleaned?.log?.entries;
  assert.ok(Array.isArray(entries), "HAR log.entries must be an array");
  for (const entry of entries) {
    if (entry.request) {
      if (Array.isArray(entry.request.headers)) {
        for (const h of entry.request.headers) {
          if (h && typeof h.name === "string" && SENSITIVE_HEADERS.has(h.name.toLowerCase())) {
            h.value = "[REDACTED]";
          }
        }
      }
      delete entry.request.cookies;
      delete entry.request.postData;
    }
    if (entry.response) {
      if (Array.isArray(entry.response.headers)) {
        for (const h of entry.response.headers) {
          if (h && typeof h.name === "string" && SENSITIVE_HEADERS.has(h.name.toLowerCase())) {
            h.value = "[REDACTED]";
          }
        }
      }
      delete entry.response.cookies;
      if (entry.response.content && typeof entry.response.content === "object") {
        delete entry.response.content.text;
      }
    }
  }
  const serialized = JSON.stringify(cleaned, null, 2) + "\n";
  assert.ok(!/Bearer\s+[A-Za-z0-9._~+/=-]+/i.test(serialized), "sanitized HAR leaked Bearer token");
  assert.ok(!/Basic\s+[A-Za-z0-9+/=]+/i.test(serialized), "sanitized HAR leaked Basic token");
  for (const secret of secretValues) {
    if (secret) {
      assert.ok(!serialized.includes(secret), "sanitized HAR leaked dev identity authorization value");
    }
  }
  return { cleaned, serialized };
}

async function fetchJson(url, init = {}) {
  const response = await fetch(url, { redirect: "error", signal: AbortSignal.timeout(10000), ...init });
  const text = await response.text();
  let json = null;
  try {
    json = JSON.parse(text);
  } catch {
    json = null;
  }
  return { status: response.status, headers: response.headers, text, json };
}

async function preflight(origin, expectedAssets) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/, "origin must be loopback 127.0.0.1:<port>");

  let liveOk = false;
  let readyBody = null;
  for (let attempt = 0; attempt < 60; attempt++) {
    try {
      const live = await fetchJson(`${origin}/health/live`);
      if (live.status === 200) {
        const ready = await fetchJson(`${origin}/health/ready`);
        if (ready.status === 200 && ready.json) {
          liveOk = true;
          readyBody = ready.json;
          break;
        }
      }
    } catch {
      // Server still booting.
    }
    await delay(250);
  }
  assert.ok(liveOk && readyBody, "runner server did not become ready");
  assert.equal(readyBody.status, "ready");
  assert.equal(readyBody.environment, "development");
  assert.equal(readyBody.provider_mode, "synthetic");
  assert.equal(readyBody.loaded_modules, 14);
  assert.equal(readyBody.module_count, 14);
  assert.equal(readyBody.event_contracts, 83);
  assert.equal(readyBody.release_gate_passed, true);

  const adminRedirect = await fetch(`${origin}/admin`, { redirect: "manual", signal: AbortSignal.timeout(10000) });
  assert.equal(adminRedirect.status, 307, "/admin must return 307");
  const location = adminRedirect.headers.get("location") ?? "";
  assert.ok(location === "/admin/" || location.endsWith("/admin/"), `unexpected /admin redirect location: ${location}`);

  const servedAssets = {};
  for (const [relPath, expectedSha] of Object.entries(expectedAssets)) {
    const resp = await fetch(`${origin}${relPath}`, { redirect: "error", signal: AbortSignal.timeout(10000) });
    assert.equal(resp.status, 200, `${relPath} must return 200`);
    const bytes = Buffer.from(await resp.arrayBuffer());
    const actualSha = sha256Hex(bytes);
    assert.equal(actualSha, expectedSha, `${relPath} HTTP-served SHA-256 mismatch vs VM 8181`);
    servedAssets[relPath] = { status: resp.status, bytes: bytes.length, sha256: actualSha };
  }

  const devIdentities = await fetchJson(`${origin}/internal/platform/dev-identities`);
  assert.equal(devIdentities.status, 200, "dev-identities must return 200");
  const items = devIdentities.json?.items;
  assert.ok(Array.isArray(items) && items.length > 0, "dev-identities items empty");

  const secretValues = items.map(i => i?.authorization).filter(v => typeof v === "string" && v.length > 0);
  const byKey = Object.fromEntries(items.map(i => [i.key, i]));
  assert.ok(byKey["platform-admin"]?.authorization, "missing platform-admin dev identity");
  assert.ok(byKey["sales"]?.authorization, "missing sales dev identity");

  const adminModules = await fetch(`${origin}/internal/platform/modules`, {
    headers: { Authorization: byKey["platform-admin"].authorization },
    redirect: "error",
    signal: AbortSignal.timeout(10000),
  });
  assert.equal(adminModules.status, 200, "platform-admin modules check must be 200");

  const salesModules = await fetch(`${origin}/internal/platform/modules`, {
    headers: { Authorization: byKey["sales"].authorization },
    redirect: "error",
    signal: AbortSignal.timeout(10000),
  });
  assert.equal(salesModules.status, 403, "sales modules check must be 403");

  const unauthCustomers = await fetch(`${origin}/api/v1/customers?limit=50`, {
    redirect: "error",
    signal: AbortSignal.timeout(10000),
  });
  assert.equal(unauthCustomers.status, 401, "unauthenticated customers check must be 401");

  const faviconResp = await fetch(`${origin}/favicon.ico`, { redirect: "manual", signal: AbortSignal.timeout(10000) });

  return {
    health: {
      live_status: 200,
      ready_status: 200,
      ready: {
        status: readyBody.status,
        environment: readyBody.environment,
        provider_mode: readyBody.provider_mode,
        module_count: readyBody.module_count,
        loaded_modules: readyBody.loaded_modules,
        event_contracts: readyBody.event_contracts,
        release_gate_passed: readyBody.release_gate_passed,
      },
      admin_redirect_status: adminRedirect.status,
      admin_redirect_location: location,
      direct_favicon_status: faviconResp.status,
    },
    served_assets: servedAssets,
    api_negative_checks: {
      platform_admin_modules_status: adminModules.status,
      sales_modules_status: salesModules.status,
      unauthenticated_customers_status: unauthCustomers.status,
    },
    secretValues,
  };
}

function summarizeConsoleText({ id, timestamp, browserBrand, browserVersion, consoleEvents, pageerrors, requestFailures, favicon, blockingConsoleErrors, blockedExternal }) {
  const lines = [
    `screen=${id}`,
    `captured_at=${timestamp}`,
    `browser=${browserBrand} ${browserVersion}`,
    `blocking_console_errors=${blockingConsoleErrors.length}`,
    `pageerrors=${pageerrors.length}`,
    `request_failures=${requestFailures.length}`,
    `blocked_external_requests=${blockedExternal.length}`,
    `favicon_requested=${favicon.requested} favicon_status=${favicon.status ?? "none"} favicon_console_messages=${favicon.console_messages.length}`,
    "--- console ---",
  ];
  for (const ev of consoleEvents) {
    const tag = ev.favicon_separated ? " [FAVICON_404_SEPARATED]" : "";
    const loc = ev.location_url ? ` (${ev.location_url})` : "";
    lines.push(`${ev.at} [${ev.type}]${tag} ${ev.text}${loc}`);
  }
  lines.push("--- pageerrors ---");
  for (const err of pageerrors) {
    lines.push(`${err.at} [pageerror] ${err.message}`);
  }
  lines.push("--- requestfailed ---");
  for (const req of requestFailures) {
    lines.push(`${req.at} [requestfailed] ${req.method} ${req.url} -> ${req.failure}`);
  }
  if (blockedExternal.length > 0) {
    lines.push("--- blocked_external ---");
    for (const url of blockedExternal) {
      lines.push(`[blocked_external] ${url}`);
    }
  }
  return lines.join("\n") + "\n";
}

function fileInfo(filePath) {
  const data = readFileSync(filePath);
  return { bytes: data.length, sha256: sha256Hex(data) };
}

async function runScreen(browser, { id, origin, outputDir, secretValues, channel, runBody }) {
  const rawHarPath = join(outputDir, `.raw-${id}.har`);
  const harPath = join(outputDir, `${id}.har`);
  const consolePath = join(outputDir, `${id}.console.txt`);
  const pngPath = join(outputDir, `${id}.png`);
  const startedAt = new Date().toISOString();

  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    locale: "zh-TW",
    timezoneId: "Asia/Taipei",
    serviceWorkers: "block",
    recordHar: { path: rawHarPath, content: "omit" },
  });
  context.setDefaultTimeout(15000);
  const page = await context.newPage();
  page.setDefaultTimeout(15000);

  const consoleEvents = [];
  const pageerrors = [];
  const requestFailures = [];
  const blockedExternal = [];
  const favicon = { requested: false, status: null, console_messages: [] };
  const apiResponses = [];

  await page.route("**/*", route => {
    const reqUrl = route.request().url();
    let parsed;
    try {
      parsed = new URL(reqUrl);
    } catch {
      blockedExternal.push(reqUrl);
      return route.abort();
    }
    if (parsed.origin === origin || reqUrl === "about:blank") {
      return route.continue();
    }
    blockedExternal.push(reqUrl);
    return route.abort();
  });

  page.on("console", msg => {
    const text = msg.text();
    const type = msg.type();
    const locUrl = msg.location()?.url ?? "";
    const isFaviconMsg = type === "error" && (
      isFavicon404Url(locUrl) || (text.toLowerCase().includes("favicon.ico") && text.includes("404"))
    );
    const entry = { at: new Date().toISOString(), type, text, location_url: locUrl, favicon_separated: isFaviconMsg };
    consoleEvents.push(entry);
    if (isFaviconMsg) {
      favicon.console_messages.push(text);
    }
  });

  page.on("pageerror", err => {
    pageerrors.push({ at: new Date().toISOString(), message: err?.message ?? String(err) });
  });

  page.on("requestfailed", req => {
    requestFailures.push({
      at: new Date().toISOString(),
      method: req.method(),
      url: req.url(),
      failure: req.failure()?.errorText ?? "unknown",
    });
  });

  page.on("response", resp => {
    const urlStr = resp.url();
    let pathname = "";
    try {
      const parsed = new URL(urlStr);
      pathname = parsed.pathname;
      if (parsed.pathname === "/favicon.ico") {
        favicon.requested = true;
        favicon.status = resp.status();
      }
      if (parsed.origin === origin && parsed.pathname.startsWith("/api/")) {
        apiResponses.push({
          method: resp.request().method(),
          path: parsed.pathname + parsed.search,
          status: resp.status(),
        });
      }
    } catch {
      // Ignored here; HAR check enforces URL validity.
    }
    void pathname;
  });

  let screenMeta;
  let browserBrand = channel === "msedge" ? "Microsoft Edge" : "Google Chrome";
  let browserVersion = browser.version();

  try {
    screenMeta = await runBody(page);
    try {
      const info = await page.evaluate(async expectedBrand => {
        const uaData = Reflect.get(navigator, "userAgentData");
        if (!uaData?.getHighEntropyValues) return null;
        const values = await uaData.getHighEntropyValues(["fullVersionList"]);
        const match = values.fullVersionList?.find(item => item.brand === expectedBrand);
        return match ? { brand: match.brand, version: match.version } : null;
      }, browserBrand);
      if (info?.version) {
        browserBrand = info.brand;
        browserVersion = info.version;
      }
    } catch {
      // Fallback to browser.version().
    }
    await page.screenshot({ path: pngPath, fullPage: false });
  } finally {
    await context.close();
  }

  let harObj;
  try {
    harObj = JSON.parse(readFileSync(rawHarPath, "utf8"));
  } finally {
    rmSync(rawHarPath, { force: true });
  }

  // Also ensure any favicon 404 recorded in HAR is reflected in favicon state
  const harEntries = harObj?.log?.entries ?? [];
  const loadedAssets = [];
  for (const entry of harEntries) {
    try {
      const u = new URL(entry.request.url);
      if (u.pathname === "/favicon.ico" && entry.response?.status === 404) {
        favicon.requested = true;
        favicon.status = 404;
      }
      if (u.pathname.startsWith("/admin/assets/") && entry.response?.status === 200 && !loadedAssets.includes(u.pathname)) {
        loadedAssets.push(u.pathname);
      }
    } catch {
      // Caught below.
    }
  }

  // Re-tag generic Chrome 404 console message only if favicon 404 actually happened and location_url was /favicon.ico.
  const blockingConsoleErrors = consoleEvents.filter(ev => ev.type === "error" && !ev.favicon_separated);

  const { serialized } = sanitizeHarObject(harObj, secretValues);
  writeFileSync(harPath, serialized, "utf8");

  const finishedAt = new Date().toISOString();
  const consoleText = summarizeConsoleText({
    id,
    timestamp: finishedAt,
    browserBrand,
    browserVersion,
    consoleEvents,
    pageerrors,
    requestFailures,
    favicon,
    blockingConsoleErrors,
    blockedExternal,
  });
  writeFileSync(consolePath, consoleText, "utf8");

  assert.ok(loadedAssets.includes(EXPECTED_JS_PATH), `${id}: missing ${EXPECTED_JS_PATH} in HAR`);
  assert.ok(loadedAssets.includes(EXPECTED_CSS_PATH), `${id}: missing ${EXPECTED_CSS_PATH} in HAR`);
  assert.equal(blockedExternal.length, 0, `${id}: blocked external requests: ${blockedExternal.join(", ")}`);
  assert.equal(pageerrors.length, 0, `${id}: pageerrors detected: ${JSON.stringify(pageerrors)}`);
  assert.equal(requestFailures.length, 0, `${id}: request failures detected: ${JSON.stringify(requestFailures)}`);
  assert.equal(blockingConsoleErrors.length, 0, `${id}: blocking console errors: ${JSON.stringify(blockingConsoleErrors)}`);

  const nonFaviconHttpErrors = [];
  for (const entry of harEntries) {
    const status = entry.response?.status ?? 0;
    let pathname = "";
    try {
      pathname = new URL(entry.request.url).pathname;
    } catch {
      nonFaviconHttpErrors.push({ url: entry.request.url, status });
      continue;
    }
    if (pathname === "/favicon.ico" && status === 404) continue;
    if (status < 200 || status >= 400) {
      nonFaviconHttpErrors.push({ url: entry.request.url, status });
    }
  }
  assert.equal(nonFaviconHttpErrors.length, 0, `${id}: non-favicon HTTP errors: ${JSON.stringify(nonFaviconHttpErrors)}`);

  return {
    id,
    status: "passed",
    started_at: startedAt,
    finished_at: finishedAt,
    viewport: [1440, 900],
    locale: "zh-TW",
    timezone: "Asia/Taipei",
    browser: { brand: browserBrand, version: browserVersion },
    ...screenMeta,
    loaded_assets: loadedAssets.sort(),
    api_requests: apiResponses,
    favicon,
    blocking_console_errors: blockingConsoleErrors,
    pageerrors,
    request_failures: requestFailures,
    blocked_external_requests: blockedExternal,
    files: {
      har: { path: `${id}.har`, ...fileInfo(harPath) },
      console: { path: `${id}.console.txt`, ...fileInfo(consolePath) },
      screenshot: { path: `${id}.png`, ...fileInfo(pngPath) },
    },
  };
}

async function main() {
  const [origin, outputDir, productDir] = process.argv.slice(2);
  assert.ok(origin && outputDir && productDir, "usage: node preview.mjs <origin> <output_dir> <product_dir>");
  const config = JSON.parse(readFileSync(0, "utf8"));
  const { binding, expected_assets: expectedAssets } = config;
  const pre = await preflight(origin, expectedAssets);

  const require = createRequire(resolve(productDir, "apps/admin/package.json"));
  const { chromium } = require("playwright");
  const browser = await chromium.launch({
    channel: binding.channel,
    headless: true,
    args: ["--no-proxy-server"],
  });

  const screens = [];
  try {
    // S00.2: Customer Search -> click "開啟" on 合成客戶甲 -> Customer 360
    screens.push(await runScreen(browser, {
      id: "S00.2",
      origin,
      outputDir,
      secretValues: pre.secretValues,
      channel: binding.channel,
      runBody: async page => {
        const startUrl = `${origin}${EXPECTED_ENTRY_PATH}?as=cms-operator#/customers`;
        const listPromise = page.waitForResponse(
          r => r.url() === `${origin}/api/v1/customers?limit=50` && r.request().method() === "GET"
        );
        await page.goto(startUrl);
        const listResp = await listPromise;
        assert.equal(listResp.status(), 200, "S00.2: customers list must be 200");

        const row = page.locator("tbody tr").filter({ hasText: "合成客戶甲" }).first();
        await row.waitFor({ state: "visible" });
        const customerIdText = (await row.locator("th small").innerText()).trim();
        assert.match(customerIdText, UUID_RE, `S00.2: invalid customer UUID: ${customerIdText}`);

        const detailPromise = page.waitForResponse(
          r => r.url() === `${origin}/api/v1/customers/${customerIdText}/360` && r.request().method() === "GET"
        );
        await row.getByRole("button", { name: "開啟", exact: true }).click();
        const detailResp = await detailPromise;
        assert.equal(detailResp.status(), 200, "S00.2: customer 360 must be 200");

        await page.waitForFunction(
          cid => window.location.hash === `#/customers/${cid}`,
          customerIdText
        );
        const heading = page.locator(".m01-stack header h2", { hasText: "合成客戶甲" });
        await heading.waitFor({ state: "visible" });
        await page.getByText("依權限可查看的服務與案件").waitFor({ state: "visible" });
        const endUrl = page.url();
        const visibleExcerpt = (await page.locator(".m01-stack header").innerText()).trim().replace(/\s+/g, " ");
        assert.ok(visibleExcerpt.includes("合成客戶甲"), "S00.2: header missing 合成客戶甲");
        assert.ok(visibleExcerpt.includes("客戶 360"), "S00.2: header missing 客戶 360");
        return {
          start_url: startUrl,
          end_url: endUrl,
          start_hash: "#/customers",
          end_hash: `#/customers/${customerIdText}`,
          customer_id: customerIdText,
          visible_excerpt: visibleExcerpt.slice(0, 300),
          assertions: {
            customer_360_status: detailResp.status(),
            customers_list_status: listResp.status(),
          },
        };
      },
    }));

    // S05.1: Research candidates -> click "投資決策事件佇列" -> Decision Inbox (2 items)
    screens.push(await runScreen(browser, {
      id: "S05.1",
      origin,
      outputDir,
      secretValues: pre.secretValues,
      channel: binding.channel,
      runBody: async page => {
        const startUrl = `${origin}${EXPECTED_ENTRY_PATH}?as=analyst#/research/candidates`;
        const candidatesPromise = page.waitForResponse(
          r => r.url() === `${origin}/api/v1/research-candidates?limit=50` && r.request().method() === "GET"
        );
        await page.goto(startUrl);
        const candidatesResp = await candidatesPromise;
        assert.equal(candidatesResp.status(), 200, "S05.1: research-candidates must be 200");

        const link = page.getByRole("link", { name: "投資決策事件佇列", exact: true });
        await link.waitFor({ state: "visible" });

        const decisionsPromise = page.waitForResponse(r => {
          const u = new URL(r.url());
          return u.origin === origin && u.pathname === "/api/v1/decision-cases" && r.request().method() === "GET";
        });
        await link.click();
        const decisionsResp = await decisionsPromise;
        assert.equal(decisionsResp.status(), 200, "S05.1: decision-cases must be 200");
        const decisionsBody = await decisionsResp.json();
        const itemCount = Array.isArray(decisionsBody?.items) ? decisionsBody.items.length : -1;
        assert.equal(itemCount, 2, `S05.1: expected 2 decision cases, got ${itemCount}`);

        await page.waitForFunction(() => window.location.hash === "#/research/candidates/decision-inbox");
        await page.getByRole("heading", { name: "決策收件與事件工作頁", exact: true }).waitFor({ state: "visible" });
        await page.getByRole("heading", { name: "待處理事件", exact: true }).waitFor({ state: "visible" });
        const tableRows = page.locator('table[aria-label="決策事件"] tbody tr');
        await tableRows.nth(1).waitFor({ state: "visible" });
        assert.equal(await tableRows.count(), 2, "S05.1: expected 2 visible decision rows");
        const endUrl = page.url();
        const visibleExcerpt = (await page.locator(".decision-inbox").innerText()).trim().replace(/\s+/g, " ");
        return {
          start_url: startUrl,
          end_url: endUrl,
          start_hash: "#/research/candidates",
          end_hash: "#/research/candidates/decision-inbox",
          visible_excerpt: visibleExcerpt.slice(0, 300),
          assertions: {
            research_candidates_status: candidatesResp.status(),
            decision_cases_status: decisionsResp.status(),
            item_count: itemCount,
            visible_row_count: 2,
          },
        };
      },
    }));

    // S14.1: Support workspace -> click "履約日程" -> Service Schedule (complete empty list)
    screens.push(await runScreen(browser, {
      id: "S14.1",
      origin,
      outputDir,
      secretValues: pre.secretValues,
      channel: binding.channel,
      runBody: async page => {
        const startUrl = `${origin}${EXPECTED_ENTRY_PATH}?as=service-agent#/support`;
        const casesPromise = page.waitForResponse(r => {
          const u = new URL(r.url());
          return u.origin === origin && u.pathname === "/api/v1/service-cases" && u.searchParams.get("queue") === "support" && r.request().method() === "GET";
        });
        await page.goto(startUrl);
        const casesResp = await casesPromise;
        assert.equal(casesResp.status(), 200, "S14.1: service-cases must be 200");

        const scheduleBtn = page.getByRole("button", { name: "履約日程", exact: true });
        await scheduleBtn.waitFor({ state: "visible" });

        const schedulePromise = page.waitForResponse(r => {
          const u = new URL(r.url());
          return (
            u.origin === origin &&
            u.pathname === "/api/v1/service-schedule" &&
            u.searchParams.get("limit") === "25" &&
            u.searchParams.get("view") === "unscheduled" &&
            r.request().method() === "GET"
          );
        });
        await scheduleBtn.click();
        const scheduleResp = await schedulePromise;
        assert.equal(scheduleResp.status(), 200, "S14.1: service-schedule must be 200");
        const scheduleBody = await scheduleResp.json();
        const itemCount = Array.isArray(scheduleBody?.items) ? scheduleBody.items.length : -1;
        assert.equal(itemCount, 0, `S14.1: expected 0 schedule items, got ${itemCount}`);
        assert.equal(scheduleBody?.source_state, "complete", `S14.1: unexpected source_state: ${scheduleBody?.source_state}`);

        assert.equal(await scheduleBtn.getAttribute("aria-pressed"), "true", "S14.1: 履約日程 button should be aria-pressed=true");
        await page.getByRole("heading", { name: "目前沒有待安排的到期義務", exact: true }).waitFor({ state: "visible" });
        const endHash = await page.evaluate(() => window.location.hash);
        assert.equal(endHash, "#/support", `S14.1: expected hash to stay #/support, got ${endHash}`);
        const endUrl = page.url();
        const visibleExcerpt = (await page.locator("#ux4-14").innerText()).trim().replace(/\s+/g, " ");
        return {
          start_url: startUrl,
          end_url: endUrl,
          start_hash: "#/support",
          end_hash: endHash,
          visible_excerpt: visibleExcerpt.slice(0, 300),
          assertions: {
            service_cases_status: casesResp.status(),
            service_schedule_status: scheduleResp.status(),
            item_count: itemCount,
            source_state: scheduleBody.source_state,
          },
        };
      },
    }));
  } finally {
    await browser.close();
  }

  const result = {
    platform: process.platform,
    os_version: release(),
    health: pre.health,
    served_assets: pre.served_assets,
    api_negative_checks: pre.api_negative_checks,
    screens,
  };
  writeFileSync(join(outputDir, "browser-result.json"), JSON.stringify(result, null, 2) + "\n", "utf8");
}

main().catch(err => {
  console.error(err?.stack ?? String(err));
  process.exit(1);
});
