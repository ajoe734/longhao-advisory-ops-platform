// npm run build, then node --test tests/delivery-monitor-layout.mjs
// Windows Edge runs the viewport check. Other hosts use jsdom@26.1.0 for DOM only.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const dist = new URL("../dist/", import.meta.url);
const html = readFileSync(new URL("index.html", dist), "utf8");
const url = "https://synthetic.invalid/admin/?as=delivery#/deliveries";
const entry = '.screen a[href="#/operations/jobs"]';
const region = '.m09-table-scroll';
const now = "2026-01-01T00:00:00Z";
const actor_id = crypto.randomUUID();
const row = {
  tenant_id: crypto.randomUUID(), content_sha256: "b".repeat(64), created_at: now, updated_at: now,
  id: crypto.randomUUID(), publication_id: crypto.randomUUID(), customer_id: crypto.randomUUID(),
  state: "unknown", channel: "legendflow", version: 1, allowed_actions: ["reconcile_delivery"],
  // Exercise the schema's 100-character error code independently of the
  // provider reference. Even an absent reference must leave a scrollable row.
  last_error_code: "provider_result_unknown_".padEnd(100, "w"), provider_message_ref: null, attempt_count: 1,
};
const original = {
  id: row.id, related_id: row.publication_id, version: 1, kind: "delivery", state: "unknown",
  domain_state: "unknown", provider: "legendflow", started_at: now, wait_seconds: 30,
  provider_ref: null, lookup_key_sha256: null, correlation_id: null, last_receipt: null,
  last_lookup: null, responsible_role: null, allowed_actions: ["query_original"],
};
function fixture(path, delivery = row) {
  switch (path) {
    case "/health/ready": return { status: "ready", modules: [{ module_id: "M09", status: "loaded" }] };
    case "/internal/platform/dev-identities": return { items: [{
      key: "delivery", label: "delivery", actor_id, actor_type: "human", roles: ["delivery_operator"],
      group: "test", authorization: "synthetic-delivery",
    }] };
    case "/api/v1/deliveries": return { items: [delivery], as_of: now };
    case "/api/v1/operations/recovery": return {
      items: [original], counts: { unknown: 1, waiting: 0, failed: 0, succeeded: 0, closed: 0 }, next_after: null,
    };
    case "/api/v1/operations/recovery/" + row.id: return { ...original, timeline: [] };
    default: throw new Error(path);
  }
}

if (process.platform !== "win32") {
  test("built delivery monitor exposes a named keyboard scroll region with all columns", async t => {
    const { JSDOM } = await import("jsdom");
    const { window } = new JSDOM(html, { url, pretendToBeVisual: true });
    t.after(() => window.close());
    for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement", "Element"]) {
      globalThis[key] = window[key];
    }
    globalThis.fetch = async path => Response.json(fixture(new URL(path, url).pathname));
    const script = document.querySelector('script[type="module"]');
    await import(new URL(new URL(script.src).pathname.slice("/admin/".length), dist));
    for (let i = 0; i < 200 && !document.querySelector(".m09-panel td"); i++) await delay(10);
    const table = document.querySelector(".m09-panel table");
    assert.ok(table, document.body.textContent.slice(-500));
    assert.equal(table.tHead.rows[0].cells.length, 11);
    assert.equal(table.tBodies[0].rows[0].cells.length, 11);
    assert.ok(document.querySelector(entry));
    const scroll = table.closest(region);
    assert.ok(scroll, "table needs its own scroll container");
    assert.equal(scroll.role, "region");
    assert.equal(scroll.getAttribute("aria-labelledby"), "delivery-table");
    assert.equal(scroll.tabIndex, 0);
    scroll.focus();
    assert.equal(document.activeElement, scroll);
    assert.equal(table.tBodies[0].rows[0].cells[8].textContent, "未提供");
    for (const link of document.querySelectorAll('link[rel="stylesheet"]')) {
      const style = document.createElement("style");
      style.textContent = readFileSync(new URL(new URL(link.href).pathname.slice("/admin/".length), dist), "utf8");
      document.head.append(style);
    }
    for (const selector of ["button", ".m09-state"]) {
      assert.equal(window.getComputedStyle(table.querySelector(selector)).whiteSpace, "nowrap", selector);
    }
    table.querySelector("button").click();
    for (let i = 0; i < 100 && !document.querySelector("#m09-reason"); i++) await delay(10);
    const detail = document.querySelector("#m09-reason").closest(".m09-stack");
    assert.ok(detail.textContent.includes("交付 " + row.id));
    assert.ok(detail.textContent.includes("原始回執"));
  });
}

// Separate tables so a long unbroken reference cannot mask the UAT failure.
for (const [name, ref] of [
  ["UAT 未提供", null], ["short", "ref-1"], ["long", "synthetic" + "x".repeat(64)],
]) {
  test(`Edge 1440×900 ${name} keeps labels readable, scroll local and restores row focus`,
  { skip: process.platform !== "win32" && "Requires the authorized Windows Edge runner" }, async t => {
    const { chromium } = await import("playwright");
    const { fileURLToPath } = await import("node:url");
    const browser = await chromium.launch({ channel: "msedge" });
    t.after(() => browser.close());
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    await page.route("**/*", route => {
      const { pathname } = new URL(route.request().url());
      if (pathname === "/admin/") return route.fulfill({ contentType: "text/html", body: html });
      if (pathname.startsWith("/admin/assets/")) {
        return route.fulfill({ path: fileURLToPath(new URL(pathname.slice("/admin/".length), dist)) });
      }
      if (pathname === "/favicon.ico") return route.fulfill({ status: 204 });
      assert.equal(route.request().method(), "GET");
      return route.fulfill({ json: fixture(pathname, { ...row, provider_message_ref: ref }), headers: { ETag: '"1"' } });
    });
    const press = key => page.keyboard.press(key);
    async function tabTo(selector, key = "Tab") {
      for (let i = 0; i < 40; i++) {
        if (await page.locator(selector + ":focus-visible").count()) return;
        await press(key);
      }
      assert.fail("Keyboard could not reach " + selector);
    }
    await page.goto(url);
    await page.locator(".m09-panel td").first().waitFor();
    const overflow = () => page.evaluate(() => document.scrollingElement.scrollWidth - document.scrollingElement.clientWidth);
    t.diagnostic(JSON.stringify({ edge: browser.version(), pageOverflow: await overflow() }));
    assert.equal(await overflow(), 0);
    const scroll = page.locator(region);
    assert.equal(await scroll.locator("th[scope=col]").count(), 11);
    assert.equal(await scroll.locator("td").count(), 11);
    assert.equal(await scroll.locator("td").nth(8).textContent(), ref ?? "未提供");
    await tabTo(entry);
    await tabTo(region);
    assert.ok(await scroll.evaluate(el => getComputedStyle(el).outlineStyle !== "none"));
    const widths = await scroll.evaluate(el => ({ width: el.clientWidth, content: el.scrollWidth }));
    t.diagnostic(JSON.stringify(widths));
    assert.ok(widths.content > widths.width, JSON.stringify(widths));
    await press("ArrowRight");
    await page.waitForFunction(selector => document.querySelector(selector).scrollLeft > 0, region);
    await press("Tab");
    const action = scroll.locator("button:focus-visible");
    await action.waitFor();
    for (const [label, expected] of [
      [action, "查看原始回執與對帳"],
      [scroll.locator(".m09-state"), "結果未知（待對帳）"],
    ]) {
      const metrics = await label.evaluate(el => {
        const range = document.createRange();
        range.selectNodeContents(el);
        const text = range.getBoundingClientRect();
        const cell = el.closest("td").getBoundingClientRect();
        const box = el.getBoundingClientRect();
        return {
          label: el.textContent.trim(), width: box.width,
          lines: new Set(Array.from(range.getClientRects(), rect => rect.top)).size,
          fits: text.width > 0 && text.left >= Math.max(cell.left, box.left) - 1 &&
            text.right <= Math.min(cell.right, box.right) + 1,
        };
      });
      t.diagnostic(JSON.stringify(metrics));
      assert.equal(metrics.label, expected);
      assert.equal(metrics.lines, 1, metrics.label);
      assert.ok(metrics.fits, metrics.label);
    }
    assert.ok(await action.evaluate(button => {
      const box = button.getBoundingClientRect();
      const frame = button.closest(".m09-table-scroll").getBoundingClientRect();
      return box.left >= frame.left && box.right <= frame.right && box.right <= innerWidth;
    }));
    t.diagnostic(JSON.stringify(await scroll.evaluate(el => ({
      left: el.scrollLeft, width: el.clientWidth, content: el.scrollWidth,
    }))));
    assert.equal(await overflow(), 0);
    await press("Enter");
    const receipt = page.locator(".m09-stack").filter({ has: page.locator("#m09-reason") });
    await receipt.getByRole("heading", { name: "原始回執", exact: true }).waitFor();
    assert.ok((await receipt.innerText()).includes("交付 " + row.id));
    assert.equal(await overflow(), 0);
    await tabTo(entry, "Shift+Tab");
    await press("Enter");
    await page.locator(".recovery-link").waitFor();
    await tabTo(".recovery-link");
    const link = page.locator(".recovery-link");
    assert.equal(await link.locator("small").textContent(), row.id);
    await press("Enter");
    await page.locator("#recovery-detail:focus").waitFor();
    await tabTo(".recovery-detail-title button");
    await press("Enter");
    await page.locator(".recovery-link:focus-visible").waitFor();
    assert.equal(await page.locator(".recovery-link:focus-visible small").textContent(), row.id);
    assert.equal(await overflow(), 0);
  });
}
