// Run only in the runner's temporary PR #117 export. No alternate origin or browser.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { appendFileSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";

assert.equal(process.platform, "win32");
const output = process.argv[2];
const origin = JSON.parse(readFileSync("listener.json", "utf8"));
assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/);
const seed = JSON.parse(readFileSync(join(output, "seed.json"), "utf8"));
const require = createRequire(resolve("apps/admin/package.json"));
const { chromium } = require("playwright");
const queue = origin + "/api/v1/operations/recovery";
const filtered = queue + "?kind=delivery&state=unknown";
const rowId = id => "recovery-delivery-" + id;
const detail = id => queue + "/" + id + "?kind=delivery";
const actionURL = id => queue + "/" + id + "/actions?kind=delivery";
const search = ".recovery-filters input[type=search]";
const back = ".recovery-detail-title button";
const rows = ".recovery-link";
const posted = [];
const keys = new Set();
let gate;
let unhealthy = false;

function record(event, data = {}) {
  const entry = { event, ms: performance.now(), utc: new Date().toISOString(), ...data };
  appendFileSync(join(output, "events.jsonl"), JSON.stringify(entry) + "\n");
}

async function screenshot(page, name) {
  assert.equal(new URL(page.url()).origin, origin);
  await page.screenshot({
    path: join(output, name + ".png"),
    mask: [page.locator(".recovery-detail small, .recovery-facts dd:nth-of-type(n+3):nth-of-type(-n+6)")],
  });
}

// The real focused node, including its raw (possibly empty) id. No injected IDs,
// styles, replacement API data or scripted refocus after a response.
async function snapshot(page, event, extra = {}, image = false) {
  const state = await page.evaluate(() => {
    const el = document.activeElement;
    const rect = el.getBoundingClientRect();
    const css = getComputedStyle(el);
    const center = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
    const kind = [
      ["row", ".recovery-link"], ["heading", ".provider-recovery h2"],
      ["loading", '[aria-labelledby="recovery-queue"] p[role=status]'],
      ["search", ".recovery-filters input[type=search]"], ["back", ".recovery-detail-title button"],
      ["query_original", ".recovery-actions button[type=button]"],
      ["handoff", ".recovery-actions button[type=submit]"],
    ].find(([, selector]) => el.matches(selector))?.[0] ?? "other";
    const list = document.querySelector(".recovery-scroll");
    return {
      focus: {
        id: el.id, tag: el.tagName, kind,
        rect: [rect.x, rect.y, rect.width, rect.height],
        visible: document.hasFocus() && el.checkVisibility({ opacityProperty: true, visibilityProperty: true })
          && rect.width > 0 && rect.height > 0 && rect.x >= 0 && rect.y >= 0
          && rect.right <= innerWidth && rect.bottom <= innerHeight && el.contains(center),
        ring: el.matches(":focus-visible") && css.outlineStyle !== "none" && parseFloat(css.outlineWidth) > 0,
      },
      filters: [...document.querySelectorAll(".recovery-filters select")].map(s => s.value),
      query: document.querySelector(".recovery-filters input").value,
      selected: document.querySelector('.recovery-link[aria-expanded="true"]')?.id ?? null,
      detail: document.querySelector(".recovery-facts dd")?.textContent ?? null,
      rows: [...document.querySelectorAll(".recovery-link small")].map(el => el.textContent),
      viewport: [innerWidth, innerHeight],
      inner: list && [list.scrollLeft, list.scrollTop],
      extent: list && [list.scrollWidth - list.clientWidth, list.scrollHeight - list.clientHeight],
      outer: [scrollX, scrollY],
    };
  });
  record(event, { ...state, ...extra });
  if (image) await screenshot(page, event);
  return state;
}

async function settled(page) {
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

async function openRow(page, id, event) {
  const button = page.locator("#" + rowId(id));
  await button.focus();
  await button.evaluate(el => el.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" }));
  await settled(page);
  if (event) await snapshot(page, event, {}, true);
  await page.keyboard.press("Enter");
  await page.locator(".recovery-facts").waitFor();
  assert.equal(await page.locator(".recovery-facts dd").first().textContent(), id);
}

async function closeRow(page, event) {
  await page.locator(back).focus();
  if (event) await snapshot(page, event.replace("-close", "-detail"));
  await page.keyboard.press("Enter");
  await page.locator("#recovery-detail").waitFor({ state: "detached" });
  await settled(page);
  if (event) await snapshot(page, event, {}, true);
}

async function intercept(route) {
  const req = route.request();
  const url = req.url();
  try {
    const parsed = new URL(url);
    assert.ok(parsed.origin === origin && !parsed.username && !parsed.password);
    if (req.method() === "POST") {
      const current = gate;
      assert.ok(current && !current.request);
      current.request = req;
      assert.equal(url, actionURL(current.id));
      const headers = req.headers();
      const key = headers["idempotency-key"];
      assert.ok(key && !keys.has(key));
      keys.add(key);
      const body = req.postDataJSON();
      assert.deepEqual(body, current.body);
      posted.push({ id: current.id, ...body, etag: headers["if-match"],
        keyHash: createHash("sha256").update(key).digest("hex") });
      // Do not even forward the POST until Shift+Tab has been observed.
      await current.post.promise;
    } else {
      assert.equal(req.method(), "GET");
      if (gate && url === filtered) await gate.refresh.promise;
    }
    const response = await route.fetch({ maxRedirects: 0, maxRetries: 0 });
    assert.ok(response.status() < 300 || response.status() >= 400);
    await route.fulfill({ response });
  } catch {
    unhealthy = true;
    record("route-error", { method: req.method() });
    await route.abort().catch(() => {});
  }
}

async function act(page, label, id, previous) {
  const handoff = label === "handoff";
  const body = handoff ? { action: "handoff", reason: "provider_confirmation_required" }
    : { action: "query_original" };
  if (handoff) await page.locator(".recovery-actions select").selectOption(body.reason);
  const trigger = page.getByRole("button", { name: handoff ? "開啟人工核對" : "查詢原始結果", exact: true });
  await trigger.focus();
  await snapshot(page, label + "-enter");
  // Observe the trusted keydowns at the DOM boundary, including the focus
  // stop from which Edge actually traversed backwards.
  const pressed = await page.evaluateHandle(() => {
    const keys = [];
    function observe(event) {
      if (event.key === "Shift") return;
      keys.push({ key: event.key, shift: event.shiftKey, trusted: event.isTrusted,
        ms: event.timeStamp, from: event.target.id, tag: event.target.tagName });
      if (keys.length === 2) document.removeEventListener("keydown", observe, true);
    }
    document.addEventListener("keydown", observe, true);
    return keys;
  });
  const current = { id, label, body, post: Promise.withResolvers(), refresh: Promise.withResolvers() };
  gate = current;
  try {
    await page.keyboard.press("Enter");
    await page.keyboard.press("Shift+Tab");
    const keydowns = await pressed.jsonValue();
    await snapshot(page, label + "-shift", { keydowns }, true);
    // Register all observers before releasing the request. The response listener
    // timestamps the actual Edge event, even if the detail GET settles first.
    const post = page.waitForResponse(r => r.url() === actionURL(id) && r.request().method() === "POST");
    const refreshed = page.waitForResponse(r => r.url() === filtered);
    const reread = page.waitForResponse(r => r.url() === detail(id));
    const outcome = Promise.all([post, refreshed, reread]);
    outcome.catch(() => {}); // The finally block also releases gates on UI timeout.
    current.post.resolve();
    await page.locator('[aria-labelledby="recovery-queue"] p[role=status]').waitFor();
    await snapshot(page, label + "-loading");
    if (label === "move") {
      for (let i = 0; i < 8 && !(await page.locator(search).evaluate(el => el === document.activeElement)); i++) {
        await page.keyboard.press("Shift+Tab");
      }
      await snapshot(page, "move-again", {}, true);
    }
    current.refresh.resolve();
    const [response, list, facts] = await outcome;
    assert.deepEqual([response.status(), list.status(), facts.status()], [200, 200, 200]);
    assert.equal(response.headers()["idempotency-replayed"], "false");
    const result = await response.json();
    const value = await facts.json();
    assert.equal(result.id, id);
    assert.equal(value.id, id);
    assert.equal(value.kind, "delivery");
    assert.equal(value.state, result.state);
    assert.deepEqual(value.timeline, result.timeline);
    assert.deepEqual(value.last_lookup, result.last_lookup);
    if (handoff) assert.deepEqual(value.last_lookup, previous);
    const pageData = await list.json();
    assert.ok(!pageData.next_after && pageData.items.every(r => r.kind === "delivery" && r.state === "unknown"));
    await page.locator(rows).first().waitFor();
    await page.locator(".recovery-facts").waitFor();
    await settled(page);
    const lookup = value.last_lookup.correlation_id;
    const state = await snapshot(page, label + "-ready", {
      id, state: value.state, lookup, observation: value.last_lookup.state,
      timeline: value.timeline.map(e => [e.action, e.correlation_id]),
      role: value.responsible_role, version: value.version,
      displayed: (await page.locator(".recovery-facts").innerText()).includes(lookup),
      listStatus: list.status(), detailStatus: facts.status(),
    }, true);
    assert.deepEqual(state.rows, pageData.items.map(r => r.id));
    return value.last_lookup;
  } finally {
    current.post.resolve();
    current.refresh.resolve();
    gate = undefined;
    await pressed.dispose();
  }
}

// Verify native overflow. The table has overflow:auto without a vertical cap.
// Stop at the first width that overflows. Without any, all six widths are on
// record and the return is still exercised at the last one. The inspector
// derives the inner scroll status from these events, so none is claimed here.
async function dualScroll(page) {
  for (const width of [1440, 800, 480, 390, 360, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await settled(page);
    const extent = await page.locator(".recovery-scroll").evaluate(el =>
      [el.scrollWidth - el.clientWidth, el.scrollHeight - el.clientHeight]);
    record("layout", { width, extent });
    if (extent.some(n => n > 0)) break;
  }
  const id = seed.target;
  const target = page.locator("#" + rowId(id));
  await target.focus();
  await target.evaluate(el => {
    el.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
    // A small horizontal offset leaves the row button inside its cell padding.
    // Try it even without overflow. The snapshots must then still read zero.
    el.closest(".recovery-scroll").scrollLeft = 3;
  });
  await settled(page);
  await snapshot(page, "scroll-open", {}, true);
  await page.keyboard.press("Enter");
  await page.locator(".recovery-facts").waitFor();
  assert.equal(await page.locator(".recovery-facts dd").first().textContent(), id);
  await closeRow(page, "scroll-close");
}

async function collect(browser) {
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 }, locale: "zh-TW", serviceWorkers: "block", acceptDownloads: false,
  });
  await context.route("**/*", intercept);
  await context.routeWebSocket("**/*", socket => socket.close());
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  page.on("pageerror", () => { unhealthy = true; });
  page.on("crash", () => { unhealthy = true; });
  page.on("response", response => {
    if (response.request().method() !== "POST") return;
    if (!gate || response.request() !== gate.request) unhealthy = true;
    record((gate?.label ?? "unexpected") + "-post", { status: response.status(),
      id: gate?.id, replayed: response.headers()["idempotency-replayed"] });
  });
  try {
    const health = await page.goto(origin + "/health/ready");
    assert.equal(health.status(), 200);
    const ready = await health.json();
    assert.ok(ready.environment === "test" && ready.provider_mode === "synthetic" && ready.loaded_modules === 14);
    const edge = await page.evaluate(async () => {
      const hints = await navigator.userAgentData.getHighEntropyValues(["fullVersionList"]);
      return hints.fullVersionList.find(entry => entry.brand === "Microsoft Edge")?.version;
    });
    assert.match(edge, /^\d+\.\d+\.\d+\.\d+$/);
    const info = { edge, origin, channel: "msedge", headed: true, playwright: require("playwright/package.json").version,
      node: process.version, platform: process.platform, posted };
    const save = () => writeFileSync(join(output, "browser.json"), JSON.stringify(info, null, 2));
    save();
    await page.goto(origin + "/admin/?as=delivery-operator#/operations/jobs");
    await page.locator(rows).first().waitFor();
    assert.equal(await page.locator(".identity select").inputValue(), "delivery-operator");
    const filters = page.locator(".recovery-filters select");
    for (const [index, value, url] of [[0, "delivery", queue + "?kind=delivery"], [1, "unknown", filtered]]) {
      const [response] = await Promise.all([page.waitForResponse(r => r.url() === url), filters.nth(index).selectOption(value)]);
      assert.equal(response.status(), 200);
      await page.locator(rows).first().waitFor();
    }
    await settled(page);
    assert.deepEqual((await snapshot(page, "queue", {}, true)).rows, seed.ids);
    await openRow(page, seed.recoverable);
    await act(page, "vanish", seed.recoverable);
    await closeRow(page);
    await openRow(page, seed.move);
    await act(page, "move", seed.move);
    await closeRow(page);
    await openRow(page, seed.target, "original-open");
    const observed = await act(page, "lookup", seed.target);
    await closeRow(page, "original-close");
    await openRow(page, seed.target, "second-open");
    await act(page, "handoff", seed.target, observed);
    await closeRow(page, "second-close");
    await dualScroll(page);
    assert.ok(!unhealthy && posted.length === 4);
    save();
  } catch (error) {
    record("failed", { error: error.name, posted });
    await screenshot(page, "failure").catch(() => {});
    throw error;
  } finally {
    await context.close();
  }
}

const browser = await chromium.launch({ channel: "msedge", headless: false, args: ["--no-proxy-server"] });
try {
  await collect(browser);
} finally {
  await browser.close();
}
