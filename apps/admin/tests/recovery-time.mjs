// From apps/admin, build and install jsdom as in recovery-return-focus.mjs.
// node --test tests/recovery-time.mjs
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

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
  const cells = document.querySelector(".recovery-scroll tbody tr:nth-child(40)").cells;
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
    assert.match(value, /GMT\+0?8\b/, name + " needs a visible Taipei offset: " + value);
  }
}

test("queue, start, receipt, lookup and expanded history show Taipei time across midnight", async t => {
  const { JSDOM } = createRequire(import.meta.url)("jsdom");
  const dom = new JSDOM(await readFile(new URL("index.html", dist), "utf8"), { url, pretendToBeVisual: true });
  t.after(() => dom.window.close());
  for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement", "Element"]) {
    globalThis[key] = dom.window[key];
  }
  globalThis.fetch = async path => Response.json(response(path));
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
  assert.equal(document.querySelectorAll(".recovery-link").length, 50);
  document.querySelector(".recovery-pagination button").click();
  await waitFor("#recovery-delivery-" + rows[51].id);
  assert.equal(document.querySelectorAll(".recovery-link").length, 2);
  for (const cell of document.querySelectorAll(".recovery-scroll tbody td:last-child")) {
    assert.equal(cell.textContent, firstPage.queue);
  }
});
