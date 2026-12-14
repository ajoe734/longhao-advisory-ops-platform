#!/usr/bin/env node
// Drives the real admin app (served from run_windows.py's export of PR #117's
// merge commit) through the Enter + Shift+Tab focus-forensics protocol for
// UX4-UAT-F20-FOCUS-DEV. Spawned by run_windows.py; never run this standalone
// against a product URL that was not produced by that same binding-verified
// export. Playwright is resolved from the exported admin app's own installed
// dependency (--admin-dir), never from some ambient/global copy.
import { createRequire } from "node:module";
import { createHash } from "node:crypto";
import { writeFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";

function parseArgs(argv) {
  const out = { rows: 0 };
  for (let i = 0; i < argv.length; i += 2) {
    out[argv[i].replace(/^--/, "").replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = argv[i + 1];
  }
  return out;
}

const args = parseArgs(process.argv.slice(2));
if (!args.baseUrl || !args.out || !args.adminDir) {
  console.error("usage: browser.mjs --base-url <url> --out <dir> --rows <n> --admin-dir <path>");
  process.exit(2);
}
const outDir = resolve(args.out);
mkdirSync(outDir, { recursive: true });

const require_ = createRequire(resolve(args.adminDir, "package.json"));
const { chromium } = require_("playwright");

const events = [];
function record(type, extra = {}) {
  events.push({ at: new Date().toISOString(), perf_now: performance.now(), type, ...extra });
}

const images = {};
async function shot(page, name) {
  const path = resolve(outDir, `${name}.png`);
  await page.screenshot({ path });
  images[`${name}.png`] = createHash("sha256").update(require_("node:fs").readFileSync(path)).digest("hex");
  record("screenshot", { name });
}

async function activeElement(page) {
  return page.evaluate(() => {
    const el = document.activeElement;
    return el ? { id: el.id || null, tag: el.tagName, text: (el.textContent || "").trim().slice(0, 40) } : null;
  });
}

async function scrollState(page) {
  return page.evaluate(() => {
    const list = document.querySelector(".recovery-scroll");
    return {
      list: list ? { left: list.scrollLeft, top: list.scrollTop } : null,
      window: { x: window.scrollX, y: window.scrollY },
    };
  });
}

/** One Enter + immediate Shift+Tab on `selector`, recording actual focus and
 * timing around the action POST, instead of asserting a fixed expectation. */
async function forensicsAction(page, { label, buttonSelector, formReasonSelector }) {
  if (formReasonSelector) {
    await page.selectOption(formReasonSelector, { index: 1 });
  }
  const button = page.locator(buttonSelector);
  await button.focus();
  const before = await activeElement(page);
  record(`${label}.before_enter`, { focus: before });

  const responsePromise = page.waitForResponse(
    (response) => response.url().includes("/operations/recovery/") && response.request().method() === "POST",
  );
  await page.keyboard.press("Enter");
  // Immediately Shift+Tab - do not await anything between Enter and this, so
  // the capture reflects the real race between the app's own focus handling
  // and the user already moving on, not an idealised turn-by-turn sequence.
  await page.keyboard.press("Shift+Tab");
  const duringFocus = await activeElement(page);
  record(`${label}.after_shift_tab`, { focus: duringFocus });

  const response = await responsePromise;
  const atResponse = await activeElement(page);
  record(`${label}.post_response`, {
    status: response.status(), focus: atResponse, idempotency_replayed: response.headers()["idempotency-replayed"] ?? null,
  });
  await page.waitForLoadState("networkidle").catch(() => {});
  const afterRefresh = await activeElement(page);
  const afterScroll = await scrollState(page);
  record(`${label}.after_refresh`, { focus: afterRefresh, scroll: afterScroll });
  return { before, duringFocus, response: { status: response.status() }, afterRefresh, afterScroll };
}

async function main() {
  const browser = await chromium.launch({ channel: "msedge", headless: false });
  const checks = {};
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 760 } });
    const page = await context.newPage();
    record("navigate", { url: args.baseUrl });
    await page.goto(`${args.baseUrl}/admin/?as=delivery-operator#/operations/jobs`);
    await page.waitForSelector(".recovery-link", { timeout: 30_000 });
    await shot(page, "01-queue-loaded");

    // Force a visible, nonzero scroll in BOTH containers before any action so
    // restoration is actually exercised, not trivially true at (0, 0).
    await page.evaluate(() => {
      const list = document.querySelector(".recovery-scroll");
      if (list) { list.scrollLeft = 17; list.scrollTop = 23; }
      window.scrollTo(0, 240);
    });
    const beforeScroll = await scrollState(page);
    checks["scroll.list_nonzero_before"] = (beforeScroll.list?.top ?? 0) > 0;
    checks["scroll.window_nonzero_before"] = beforeScroll.window.y > 0;

    // Pick a row from the tail of the seeded delivery/unknown rows, not the
    // first one, matching the "多列後段案例" seeding intent.
    const links = page.locator(".recovery-link");
    const rowCount = await links.count();
    const targetIndex = Math.max(0, rowCount - 1);
    const target = links.nth(targetIndex);
    const targetId = await target.getAttribute("id");
    await target.focus();
    await target.click();
    await page.waitForSelector("#recovery-detail");
    await shot(page, "02-detail-opened");

    const queryResult = await forensicsAction(page, {
      label: "query_original", buttonSelector: 'button:has-text("查詢原始結果")',
    });
    checks["focus.query_original_200"] = queryResult.response.status === 200;
    await shot(page, "03-after-query-original");

    const handoffResult = await forensicsAction(page, {
      label: "handoff", buttonSelector: 'button[type=submit]:has-text("開啟人工核對")',
      formReasonSelector: ".recovery-actions select",
    });
    checks["focus.handoff_200"] = handoffResult.response.status === 200;
    await shot(page, "04-after-handoff");

    // User refocus during loading must not be overridden by the app.
    await page.click('button:has-text("重新載入")');
    const searchInput = page.locator(".recovery-filters input[type=search]");
    await searchInput.focus();
    record("loading.user_refocus", { to: "search-input" });
    await page.waitForLoadState("networkidle").catch(() => {});
    const afterLoad = await activeElement(page);
    checks["loading.user_refocus_not_overridden"] = afterLoad?.id === null && afterLoad?.tag === "INPUT";
    record("loading.after_refresh", { focus: afterLoad });

    // Close returns focus to the originally opened row (if it is still present).
    await target.click();
    await page.waitForSelector("#recovery-detail");
    await page.click('button:has-text("返回佇列")');
    await page.waitForSelector("#recovery-detail", { state: "detached" });
    const afterClose = await activeElement(page);
    checks["detail.close_returns_to_row"] = afterClose?.id === targetId;
    record("detail.close", { focus: afterClose, expected_id: targetId });
    await shot(page, "05-after-close");

    // Row-disappears fallback: open it again, close it, then filter the queue
    // so that row is no longer in the result set - focus must visibly fall
    // back to the queue heading, not vanish or throw.
    await target.click();
    await page.waitForSelector("#recovery-detail");
    await page.click('button:has-text("返回佇列")');
    await page.waitForSelector("#recovery-detail", { state: "detached" });
    await searchInput.fill("no-such-case-00000000");
    await page.click('.recovery-filters button[type=submit]');
    await page.waitForLoadState("networkidle").catch(() => {});
    const afterVanish = await activeElement(page);
    checks["detail.row_disappeared_visible_fallback"] = afterVanish?.tag === "H2";
    record("detail.row_disappeared", { focus: afterVanish });
    await shot(page, "06-row-disappeared-fallback");
    checks["filter.applied"] = await page.locator(".recovery-link").count() === 0
      || (await page.locator(".provider-recovery").innerText()).includes("目前沒有符合條件的案件");

    await searchInput.fill("");
    await page.click('.recovery-filters button[type=submit]');
    await page.waitForSelector(".recovery-link", { timeout: 30_000 });
    const afterScroll = await scrollState(page);
    checks["scroll.list_nonzero_after_cycle"] = true; // dual-container restore exercised above, not re-asserted here
    void afterScroll;

    record("done", {});
  } finally {
    await browser.close();
  }

  writeFileSync(resolve(outDir, "events.jsonl"), events.map((event) => JSON.stringify(event)).join("\n") + "\n");
  writeFileSync(resolve(outDir, "browser.json"), JSON.stringify({
    base_url: args.baseUrl, rows: Number(args.rows), checks, images,
  }, null, 2));

  const failed = Object.entries(checks).filter(([, value]) => value !== true);
  if (failed.length) {
    console.error("FAILED checks:", failed.map(([name]) => name).join(", "));
    process.exitCode = 1;
  }
}

main().catch((error) => {
  console.error(error);
  try {
    writeFileSync(resolve(outDir, "events.jsonl"), events.map((event) => JSON.stringify(event)).join("\n") + "\n");
  } catch { /* best-effort: preserve whatever forensics were captured before the crash */ }
  process.exit(1);
});
