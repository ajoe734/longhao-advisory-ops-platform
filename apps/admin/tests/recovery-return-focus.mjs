// From apps/admin: npm install --no-save --no-package-lock jsdom@26.1.0
// npm run build && node --test tests/recovery-return-focus.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const { JSDOM } = createRequire(import.meta.url)("jsdom");
const dist = new URL("../dist/", import.meta.url);
const page = readFileSync(new URL("index.html", dist), "utf8");
const queue = "/api/v1/operations/recovery";
const row = {
  id: "00000000-0000-4000-8000-000000000001", kind: "delivery", version: 1,
  related_id: "00000000-0000-4000-8000-000000000002", state: "unknown", domain_state: "timeout",
  provider: "synthetic", started_at: "2026-01-01T00:00:00Z", wait_seconds: 30,
  provider_ref: null, lookup_key_sha256: null, correlation_id: null, last_receipt: null,
  last_lookup: null, responsible_role: null, allowed_actions: ["query_original"],
};
const list = (items, next_after = null) => Response.json({
  items, next_after, counts: { unknown: items.length, waiting: 0, failed: 0, succeeded: 0, closed: 0 },
});
const find = (selector) => document.querySelector(selector);
const button = (label) => [...document.querySelectorAll("button")].find((item) => item.textContent === label);
async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(`Timed out waiting for ${check}`);
}
function choose(select, value) {
  select.focus();
  select.value = value;
  select.dispatchEvent(new window.Event("change", { bubbles: true }));
}

// Exercise the built shell and recovery components. Only the HTTP boundary and
// viewport scrolling are simulated. Hold the refresh GET independently of detail.
async function setup(t, { status = 200, delayAction = false } = {}) {
  const dom = new JSDOM(page, { url: "https://example.invalid/admin/?as=delivery#/operations/jobs", pretendToBeVisual: true });
  t.after(() => dom.window.close());
  for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement", "Element"]) {
    globalThis[key] = dom.window[key];
  }
  window.scrollTo = (options) => { window.scrollX = options.left; window.scrollY = options.top; };
  const identities = ["delivery", "finance"].map((key) => ({
    key, label: key, actor_id: key, roles: [key + "_operator"], group: "test", authorization: "synthetic-" + key,
  }));
  const refresh = Promise.withResolvers();
  const action = Promise.withResolvers();
  const other = { ...row, id: row.related_id };
  let held = false;
  const requests = [];
  globalThis.fetch = async (url, options = {}) => {
    if (url === "/health/ready") return Response.json({ status: "ready" });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    if (options.method === "POST") {
      requests.push([url, JSON.parse(options.body), options.headers.get("If-Match")]);
      if (delayAction) await action.promise;
      held = true;
      return Response.json({ ...row, version: 2, timeline: [] }, { status });
    }
    if (url.startsWith(queue + "?")) {
      if (held) {
        held = false;
        return refresh.promise;
      }
      if (options.headers.get("Authorization") === "synthetic-finance") return list([]);
      if (url.includes("after=")) return list([other]);
      return list([row], "delivery:" + row.id);
    }
    const current = url.includes(other.id) ? other : row;
    assert.equal(url, queue + "/" + current.id + "?kind=delivery");
    return Response.json({ ...current, timeline: [] }, { headers: { ETag: '"1"' } });
  };
  const entry = new URL(find('script[type="module"]').src).pathname.replace("/admin/", "");
  await import(new URL(entry + "?test=" + encodeURIComponent(t.name), dist));
  await until(() => find(".recovery-link"));
  const scroll = find(".recovery-scroll");
  scroll.scrollTop = 31;
  scroll.scrollLeft = 47;
  window.scrollY = 530;
  find(".recovery-link").focus();
  find(".recovery-link").click();
  await until(() => button("查詢原始結果") && document.activeElement.id === "recovery-detail");
  window.scrollY = 920;
  const back = async () => {
    button("返回佇列").focus();
    button("返回佇列").click();
    await until(() => !find(".recovery-detail"));
  };
  const query = async () => {
    button("查詢原始結果").click();
    if (delayAction) await until(() => button("查詢原始結果").disabled);
    else await until(() => find(".provider-recovery").textContent.includes("載入異常佇列中"));
    t.after(() => assert.deepEqual(requests, [[queue + "/" + row.id + "/actions?kind=delivery", { action: "query_original" }, '"1"']]));
  };
  return { back, query, finishAction: action.resolve, release: refresh.resolve };
}

function restored() {
  assert.ok(document.activeElement === find(".recovery-link"), "focus should follow the original row");
  assert.equal(find(".recovery-scroll").scrollLeft, 47);
  assert.equal(find(".recovery-scroll").scrollTop, 31);
  assert.equal(window.scrollY, 530);
}

test("return while the list is loading restores both scroll containers and the remounted button", async (t) => {
  const { back, query, release } = await setup(t);
  await query();
  await back();
  release(list([{ ...row, version: 2 }]));
  await until(() => find(".recovery-link"));
  restored();
});

test("a version conflict refreshes the list before return without repeating the action", async (t) => {
  const { back, query, release } = await setup(t, { status: 412 });
  await query();
  release(list([{ ...row, version: 2 }]));
  await until(() => find(".recovery-link") && find(".recovery-detail").textContent.includes("案件已有更新"));
  await back();
  restored();
});

test("a command finishing after return preserves the focused queue row", async (t) => {
  const { back, query, finishAction, release } = await setup(t, { delayAction: true });
  await query();
  await back();
  restored();
  finishAction();
  await until(() => !find(".recovery-link"));
  release(list([{ ...row, version: 2 }]));
  await until(() => find(".recovery-link"));
  restored();
});

test("a pending return yields to keyboard navigation during loading", async (t) => {
  const { back, query, release } = await setup(t);
  await query();
  await back();
  const input = find(".recovery-filters input");
  input.focus();
  release(list([{ ...row, version: 2 }]));
  await until(() => find(".recovery-link"));
  assert.ok(document.activeElement === input);
});

for (const [name, response] of [
  ["filtered out", () => list([])],
  ["same ID in another domain", () => list([{ ...row, kind: "refund" }])],
  ["access denied", () => Response.json({}, { status: 403 })],
]) {
  test("return falls back to the heading when the original is unavailable: " + name, async (t) => {
    const { back, query, release } = await setup(t);
    await query();
    await back();
    release(response());
    await until(() => !find(".provider-recovery").textContent.includes("載入異常佇列中"));
    assert.ok(document.activeElement === find(".provider-recovery h2"));
  });
}

test("return after paging cannot focus a different case", async (t) => {
  const { back } = await setup(t);
  button("下一頁").click();
  await until(() => find(".recovery-link small")?.textContent === row.related_id);
  await back();
  assert.ok(document.activeElement === find(".provider-recovery h2"));
});

test("selecting a different case replaces the previous return target", async (t) => {
  const { back } = await setup(t);
  button("下一頁").click();
  await until(() => find(".recovery-link small")?.textContent === row.related_id);
  find(".recovery-link").click();
  await until(() => find(".recovery-facts dd")?.textContent === row.related_id);
  await back();
  assert.ok(document.activeElement === find(".recovery-link"));
});

for (const [name, selector, value] of [
  ["filter", ".recovery-filters select", "delivery"],
  ["identity", ".identity select", "finance"],
]) {
  test("changing " + name + " cancels a pending return", async (t) => {
    const { back, query, release } = await setup(t);
    await query();
    await back();
    const select = find(selector);
    choose(select, value);
    await until(() => !find(".provider-recovery").textContent.includes("載入異常佇列中"));
    release(list([row]));
    await new Promise((resolve) => window.requestAnimationFrame(resolve));
    assert.ok(document.activeElement === select);
    assert.equal(!!find(".recovery-link"), name === "filter");
  });
}
