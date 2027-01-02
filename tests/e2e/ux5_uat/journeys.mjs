// The existing runner starts the isolated workbench. Only read the originals
// from that instance, including the mounted App's own requests after reload.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

async function ready(origin, binding) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/);
  assert.equal(new URL(origin).origin, origin);
  for (let i = 0; i < 60; i++) {
    const status = await fetch(origin + "/health/ready", { redirect: "error",
      signal: AbortSignal.timeout(5000) }).catch(() => null);
    if (!status) { await delay(250); continue; }
    const info = await status.json();
    assert.ok(info.status === "ready" && info.environment === "test" &&
      info.loaded_modules === 14 && info.provider_mode === "synthetic");
    const data = await (await fetch(origin + "/internal/platform/dev-identities", { redirect: "error" })).json();
    assert.equal(data.tenant_id, binding.tenant_id);
    return Object.fromEntries(data.items.map(row => [row.key, row]));
  }
  throw Error("synthetic fixture unavailable");
}

// Run this same DOM lookup in the browser and the listener-free mounted App test.
// Keep it self-contained so Playwright can serialize it into the page.
export function journeyTarget({ key, ref, body, expand }, root = document) {
  const screen = root.querySelector(".screen");
  if (!screen) return null;
  function only(parent, selector, match) {
    const hits = [...parent.querySelectorAll(selector)].filter(match);
    if (hits.length > 1) throw Error("ambiguous journey target " + key);
    return hits[0];
  }
  const exact = text => node => node.textContent.trim() === text;
  if (key === "E2E-02") {
    const row = only(screen, 'table[aria-label="發布清單"] tbody tr',
      tr => tr.cells[0].firstChild.textContent.trim() === ref);
    if (!row) return null;
    if (expand) return only(row, "summary", exact("簽署與受眾快照"));
    const original = body.items.find(item => item.id === ref);
    return only(row, "details[open] p", exact("報告版本 " + original.report_version_id));
  }
  if (key === "E2E-03") return only(screen, 'p[role="status"]', exact("成交已由契約與歸屬覆核確認。"));
  if (key === "E2E-07") return only(screen, "button.recovery-link small", exact(ref));
  const title = { "E2E-01": body.customer?.display_name, "E2E-04": body.subject,
    "E2E-05": "退款 " + ref, "E2E-06": "案件 " + ref }[key];
  return only(screen, "h1,h2,h3,h4,h5,h6", exact(title));
}

async function visit(browser, origin, folder, view, actor, key, trace, width) {
  const context = await browser.newContext({ locale: "zh-TW", timezoneId: "Asia/Taipei",
    viewport: { width, height: 900 }, serviceWorkers: "block", acceptDownloads: false });
  const check = trace.journeys[key] ??= { view, steps: [], errors: 0 };
  try {
    await context.routeWebSocket("**/*", socket => socket.close());
    await context.route("**/*", async route => {
      const req = route.request();
      try {
        assert.equal(new URL(req.url()).origin, origin);
        assert.equal(req.method(), "GET");
        const result = await route.fetch({ maxRedirects: 0 });
        assert.ok(result.status() < 300 || result.status() >= 400);
        await route.fulfill({ response: result });
      } catch {
        check.errors++;
        await route.abort().catch(() => {});
      }
    });
    const page = await context.newPage();
    page.on("pageerror", () => check.errors++);
    page.setDefaultTimeout(12000);
    for (const phase of ["navigate", "reload"]) {
      const [res] = await Promise.all([
        page.waitForResponse(async r => {
          const url = new URL(r.url());
          return url.origin === origin && url.pathname + url.search === view.path &&
            (await r.request().allHeaders()).authorization === actor.authorization;
        }),
        phase === "navigate" ? page.goto(origin + view.entry) : page.reload(),
      ]);
      const headers = res.headers();
      const http = { actor: actor.key, actor_id: actor.actor_id, method: res.request().method(),
        path: view.path, status: res.status(), etag: headers.etag ?? null,
        correlation: headers["x-correlation-id"], body: await res.json() };
      const step = { phase, http, entry: page.url().slice(origin.length) };
      check.steps.push(step);
      assert.equal(http.status, 200);
      assert.equal(step.entry, view.entry);
      assert.equal(await page.locator(".identity select").inputValue(), actor.key);
      assert.ok(JSON.stringify(http.body).includes(view.ref));
      const find = async expand => {
        const handle = await page.waitForFunction(journeyTarget, { key, ref: view.ref, body: http.body, expand });
        const element = handle.asElement();
        await element.waitForElementState("visible");
        return element;
      };
      if (key === "E2E-02") await (await find(true)).press("Enter");
      const target = await find(false);
      step.rendered = (await target.innerText()).trim();
      await page.locator(".identity select").focus();
      await page.keyboard.press("Tab");
      Object.assign(step, await page.evaluate(async () => ({
        width: innerWidth, height: innerHeight, locale: navigator.language,
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        navigation: performance.getEntriesByType("navigation")[0].type,
        focus: document.activeElement.tagName,
        brands: (await navigator.userAgentData.getHighEntropyValues(["fullVersionList"])).fullVersionList,
      })));
      assert.equal(step.navigation, phase);
      assert.notEqual(step.focus, "BODY");
      step.brand = trace.headed ? "Microsoft Edge" : "Google Chrome";
      step.version = step.brands.find(b => b.brand === step.brand).version;
      delete step.brands;
      await page.evaluate(() => document.fonts.ready);
      const image = await page.screenshot({ path: join(folder, key + "-" + width + "-" + phase + ".png"),
        mask: [page.locator(".identity")] });
      step.sha256 = createHash("sha256").update(image).digest("hex");
      assert.equal(check.errors, 0);
    }
  } catch (error) {
    check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
  } finally {
    await context.close();
  }
}

async function main(origin, folder) {
  const load = createRequire(resolve("apps/admin/package.json"));
  assert.equal(load("playwright/package.json").version, load("./package.json").devDependencies.playwright);
  const { chromium } = load("playwright");
  if (origin === "--preflight") return;
  const { binding, widths } = JSON.parse(readFileSync(0, "utf8"));
  assert.equal(binding.product_sha, binding.tool_sha);
  const views = JSON.parse(readFileSync("journey-subjects.json", "utf8"));
  const actors = await ready(origin, binding);
  const headed = binding.channel === "msedge";
  if (headed) assert.equal(process.platform, "win32");
  const trace = { binding, platform: process.platform, os_version: release(), headed, journeys: {} };
  const browser = await chromium.launch({ channel: binding.channel, headless: !headed, args: ["--no-proxy-server"] });
  try {
    for (const [key, view] of Object.entries(views)) {
      assert.match(key, /^E2E-0[1-7]$/);
      assert.ok(binding.selected.includes(key));
      assert.deepEqual(widths, [1280, 1440, 1600]);
      for (const width of widths) {
        await visit(browser, origin, folder, view, actors[view.actor], key, trace, width);
        if (trace.journeys[key].failure) break;
      }
    }
    if (Object.values(trace.journeys).some(row => row.failure)) process.exitCode = 1;
    writeFileSync(join(folder, "journeys.json"), JSON.stringify(trace));
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(...process.argv.slice(2)).catch(() => { console.error("Journey setup failed"); process.exitCode = 2; });
}
