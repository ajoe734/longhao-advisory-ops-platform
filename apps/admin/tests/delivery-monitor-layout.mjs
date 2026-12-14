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
const row = {
  id: crypto.randomUUID(), publication_id: crypto.randomUUID(), customer_id: crypto.randomUUID(),
  state: "unknown", channel: "legendflow", version: 1, allowed_actions: ["reconcile_delivery"],
  last_error_code: "provider_result_unknown", provider_message_ref: "synthetic" + "x".repeat(64),
};
const original = {
  id: row.id, related_id: row.publication_id, version: 1, kind: "delivery", state: "unknown",
  domain_state: "unknown", provider: "legendflow", started_at: now, wait_seconds: 30,
  provider_ref: null, lookup_key_sha256: null, correlation_id: null, last_receipt: null,
  last_lookup: null, responsible_role: null, allowed_actions: ["query_original"],
};
function fixture(path) {
  switch (path) {
    case "/health/ready": return { status: "ready", modules: [{ module_id: "M09", status: "loaded" }] };
    case "/internal/platform/dev-identities": return { items: [{
      key: "delivery", label: "delivery", actor_id: "delivery", roles: ["delivery_operator"],
      group: "test", authorization: "synthetic-delivery",
    }] };
    case "/api/v1/deliveries": return { items: [row], as_of: now };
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
    table.querySelector("button").click();
    for (let i = 0; i < 100 && !document.querySelector("#m09-reason"); i++) await delay(10);
    assert.ok(document.querySelector("#m09-reason"));
  });
}
