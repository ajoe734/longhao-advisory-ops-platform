// From apps/admin, build and install jsdom as in recovery-return-focus.mjs.
// node --test tests/recovery-time.mjs
// On the Windows acceptance host set LONGHAO_EDGE_EVIDENCE to a new screenshot directory.
import assert from "node:assert/strict";
import { mkdir, readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const dist = new URL("../dist/", import.meta.url);
const url = "https://synthetic.invalid/admin/?as=delivery-operator#/operations/jobs";
const queue = "/api/v1/operations/recovery";
const actor = {
  key: "delivery-operator", label: "交付作業員", roles: ["delivery_operator"], group: "test",
  actor_type: "human", actor_id: crypto.randomUUID(), authorization: "synthetic-delivery",
};
const correlation_id = crypto.randomUUID();
const rows = Array.from({ length: 52 }, () => ({
  id: crypto.randomUUID(), kind: "delivery", related_id: crypto.randomUUID(), version: 2,
  state: "unknown", domain_state: "unknown", provider: "legendflow", provider_ref: null,
  lookup_key_sha256: null, correlation_id, responsible_role: null, allowed_actions: ["query_original", "handoff"],
  started_at: "2026-12-30T15:59:52.000000Z", wait_seconds: 37,
  last_receipt: { kind: "attempt", ref: crypto.randomUUID(), state: "unknown", at: "2026-12-30T16:00:05.000000Z" },
  last_lookup: { state: "unknown", unavailable: false, provider_ref: null, correlation_id, at: "2026-12-30T16:00:14.000000Z" },
}));
const target = rows[39];
const cursor = "delivery:" + rows[49].id;
const taipeiOffset = /GMT\+0?8\b/;

function response(path) {
  if (path === "/health/ready") return { status: "ready" };
  if (path === "/internal/platform/dev-identities") return { items: [actor] };
  if (path === queue + "/" + target.id + "?kind=delivery") return {
    ...target, timeline: [{
      id: crypto.randomUUID(), action: "query_original", actor_id: actor.actor_id, actor_role: "delivery_operator",
      assigned_role: null, reason: null, observation: "unknown", correlation_id, at: "2026-12-30T16:00:12.000000Z",
    }],
  };
  const second = path === queue + "?after=" + encodeURIComponent(cursor);
  assert.ok(second || path === queue || path === queue + "?", path);
  return {
    items: second ? rows.slice(50) : rows.slice(0, 50), next_after: second ? null : cursor,
    counts: { unknown: 52, waiting: 0, failed: 0, succeeded: 0, closed: 0 },
  };
}

function timestamps() {
  const facts = Object.fromEntries([...document.querySelectorAll(".recovery-facts dt")]
    .map(dt => [dt.textContent, dt.nextElementSibling.textContent]));
  const cells = document.querySelector('.recovery-link[aria-expanded="true"]').closest("tr").cells;
  return {
    wait: cells[3].textContent, queue: cells[4].textContent, start: facts["起始時間／等待"],
    receipt: facts["最後原業務回執"], lookup: facts["最後查詢觀察"],
    timeline: document.querySelector(".recovery-detail details[open] li").textContent,
  };
}

function checkTimes({ wait, ...fields }) {
  assert.equal(wait, "37 秒");
  assert.match(fields.start, /2026\/12\/30\D+11:59:52.* · 37 秒$/);
  assert.match(fields.queue, /2026\/12\/31\D+12:00:05/);
  assert.ok(fields.receipt.includes(fields.queue));
  assert.match(fields.lookup, /2026\/12\/31\D+12:00:14/);
  assert.match(fields.timeline, /2026\/12\/31\D+12:00:12/);
  for (const [name, value] of Object.entries(fields)) {
    assert.match(value, taipeiOffset, name + " needs a visible Taipei offset: " + value);
  }
}

const evidence = process.env.LONGHAO_EDGE_EVIDENCE;
test("queue, start, receipt, lookup and expanded history show Taipei time across midnight", async t => {
  const { JSDOM } = createRequire(import.meta.url)("jsdom");
  const dom = new JSDOM(await readFile(new URL("index.html", dist), "utf8"), { url, pretendToBeVisual: true });
  t.after(() => dom.window.close());
  for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement", "Element"]) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    t.after(() => original ? Object.defineProperty(globalThis, key, original) : delete globalThis[key]);
    globalThis[key] = dom.window[key];
  }
  t.mock.method(globalThis, "fetch", async path => Response.json(response(path)));
  const entry = document.querySelector("script[type=module]").getAttribute("src");
  await import(new URL(entry.replace("/admin/", ""), dist));
  async function waitFor(selector) {
    for (let i = 0; i < 300; i++) {
      const element = document.querySelector(selector);
      if (element) return element;
      await delay(10);
    }
    assert.fail("Missing " + selector);
  }
  (await waitFor("#recovery-delivery-" + target.id)).click();
  (await waitFor(".recovery-detail summary")).click();
  const firstPage = timestamps();
  checkTimes(firstPage);
  function checkPage(count) {
    const cells = document.querySelectorAll(".recovery-scroll tbody td:last-child");
    assert.equal(cells.length, count);
    for (const cell of cells) assert.equal(cell.textContent, firstPage.queue);
  }
  checkPage(50);
  document.querySelector(".recovery-pagination button").click();
  await waitFor("#recovery-delivery-" + rows[51].id);
  checkPage(2);
});

test("Windows Edge: both pages of 52 receipts fit at 1440px", {
  skip: !evidence && "requires Windows Edge and LONGHAO_EDGE_EVIDENCE",
}, async t => {
  assert.equal(process.platform, "win32");
  const { chromium } = await import("playwright");
  const browser = await chromium.launch({ channel: "msedge", headless: false });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, timezoneId: "UTC" });
  await page.route("**/*", route => {
    const { origin, pathname, search } = new URL(route.request().url());
    if (origin !== new URL(url).origin || route.request().method() !== "GET") return route.abort();
    if (pathname === "/admin/" || /^\/admin\/assets\/[\w.-]+\.(css|js)$/.test(pathname)) {
      const asset = pathname === "/admin/" ? "index.html" : pathname.slice("/admin/".length);
      return route.fulfill({ path: fileURLToPath(new URL(asset, dist)) });
    }
    if (pathname === "/favicon.ico") return route.abort();
    return route.fulfill({ json: response(pathname + search) });
  });
  await mkdir(evidence, { recursive: true });
  await page.goto(url);
  await page.locator("#recovery-delivery-" + target.id).click();
  await page.locator(".recovery-detail summary").click();
  await page.locator(".recovery-detail details[open] li").waitFor();
  for (const count of [50, 2]) {
    if (count === 2) {
      await page.getByRole("button", { name: "下一頁" }).click();
      await page.locator("#recovery-delivery-" + rows[51].id).waitFor();
    }
    const table = page.locator(".recovery-scroll");
    const cells = table.locator("tbody td:last-child");
    await page.screenshot({ path: join(evidence, "recovery-" + count + ".png"), fullPage: true });
    if (count === 50) checkTimes(await page.evaluate(timestamps));
    assert.equal(await cells.count(), count);
    for (const text of await cells.allInnerTexts()) assert.match(text, taipeiOffset);
    const widths = await table.evaluate(grid => [document.documentElement, grid, ...grid.querySelectorAll("th, td")]
      .map(el => [el.clientWidth, el.scrollWidth]));
    t.diagnostic(JSON.stringify({ edge: browser.version(), count, page: widths[0], table: widths[1], columns: widths.slice(2, 7) }));
    for (const [visible, content] of widths) assert.ok(visible > 0 && content <= visible, content + "px in " + visible + "px");
  }
});
