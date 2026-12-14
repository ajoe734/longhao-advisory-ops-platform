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
async function setup(t, { status = 200, delayAction = false, initial = row, detailStatus = 200, filtered = false, multiple = false } = {}) {
  const actor = initial.kind === "signature" ? "analyst-signer" : "delivery";
  const dom = new JSDOM(page, { url: `https://example.invalid/admin/?as=${actor}#/operations/jobs`, pretendToBeVisual: true });
  t.after(() => dom.window.close());
  for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement", "Element"]) {
    globalThis[key] = dom.window[key];
  }
  window.scrollTo = (options) => { window.scrollX = options.left; window.scrollY = options.top; };
  const identities = [actor, "finance"].map((key) => ({
    key, label: key, actor_id: key, roles: [key === "analyst-signer" ? "analyst_signer" : key + "_operator"],
    group: "test", authorization: "synthetic-" + key,
  }));
  const refresh = Promise.withResolvers();
  const action = Promise.withResolvers();
  const handoffAction = Promise.withResolvers();
  const handoffRefresh = Promise.withResolvers();
  const other = { ...initial, id: initial.related_id };
  let held = false;
  let currentCase = initial;
  const keys = [];
  const filters = [];
  const requests = [];
  globalThis.fetch = async (url, options = {}) => {
    if (url === "/health/ready") return Response.json({ status: "ready" });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    if (options.method === "POST") {
      requests.push([url, JSON.parse(options.body), options.headers.get("If-Match")]);
      keys.push(options.headers.get("Idempotency-Key"));
      if (delayAction) await (requests.length === 1 ? action : handoffAction).promise;
      held = true;
      if (status !== 200) return Response.json({}, { status });
      currentCase = requests.at(-1)[1].action === "query_original"
        ? { ...initial, version: 2, allowed_actions: ["query_original", "handoff"],
          last_lookup: { state: "unknown", at: initial.started_at, correlation_id: "lookup-trace", unavailable: false, provider_ref: null } }
        : { ...currentCase, version: 3, responsible_role: "delivery_operator", allowed_actions: ["query_original"] };
      return Response.json({ ...currentCase, timeline: [] });
    }
    if (url.startsWith(queue + "?")) {
      filters.push(url);
      if (held) {
        held = false;
        const response = await (requests.length === 2 ? handoffRefresh : refresh).promise;
        return response ?? list([currentCase]);
      }
      if (options.headers.get("Authorization") === "synthetic-finance") return list([]);
      if (url.includes("after=")) return list([other]);
      if (multiple) return list([initial, other]);
      if (filtered) return list([initial]);
      return list([initial], initial.kind + ":" + initial.id);
    }
    const current = url.includes(other.id) ? other : currentCase;
    assert.equal(url, queue + "/" + current.id + "?kind=" + current.kind);
    if (detailStatus !== 200) {
      held = true;
      return Response.json({}, { status: detailStatus });
    }
    return Response.json({ ...current, timeline: current.timeline ?? [] }, { headers: { ETag: `"${current.version}"` } });
  };
  const entry = new URL(find('script[type="module"]').src).pathname.replace("/admin/", "");
  await import(new URL(entry + "?test=" + encodeURIComponent(t.name), dist));
  await until(() => find(".recovery-link"));
  if (filtered) {
    for (const [index, value] of ["delivery", "unknown"].entries()) {
      const previous = find(".recovery-link");
      choose(document.querySelectorAll(".recovery-filters select")[index], value);
      await until(() => find(".recovery-link") && find(".recovery-link") !== previous);
    }
  }
  const scroll = find(".recovery-scroll");
  scroll.scrollTop = 31;
  scroll.scrollLeft = 47;
  window.scrollY = 530;
  find(".recovery-link").focus();
  find(".recovery-link").click();
  await until(() => (detailStatus === 200 ? button("查詢原始結果") : find(".recovery-detail [role=alert]"))
    && document.activeElement.id === "recovery-detail");
  window.scrollY = 920;
  const back = async () => {
    button("返回佇列").focus();
    button("返回佇列").click();
    await until(() => !find(".recovery-detail"));
  };
  const query = async () => {
    button("查詢原始結果").click();
    if (delayAction) await until(() => button("查詢原始結果").disabled);
    else await until(() => find(".provider-recovery").textContent.includes("載入異常佇列中") || find(".recovery-detail [role=alert]"));
    t.after(() => assert.deepEqual(requests, [[queue + "/" + initial.id + "/actions?kind=" + initial.kind, { action: "query_original" }, '"1"']]));
  };
  return { back, query, requests, keys, filters, finishAction: action.resolve, release: refresh.resolve,
    finishHandoff: handoffAction.resolve, releaseHandoff: handoffRefresh.resolve };
}

function restored() {
  assert.ok(document.activeElement === find(".recovery-link"), "focus should follow the original row");
  assert.equal(find(".recovery-scroll").scrollLeft, 47);
  assert.equal(find(".recovery-scroll").scrollTop, 31);
  assert.equal(window.scrollY, 530);
}

for (const [name, status, detailStatus] of [
  ["query denied", 403, 200], ["binding removed before query", 404, 200], ["binding removed before detail", 200, 404],
]) {
  test("signature access change clears stale details and refreshes the queue: " + name, async (t) => {
    const initial = { ...row, kind: "signature", provider_ref: "synthetic-session", domain_state: "pending" };
    const { query, back, release } = await setup(t, { initial, status, detailStatus });
    if (detailStatus === 200) {
      assert.ok(find(".recovery-facts").textContent.includes(initial.provider_ref));
      await query();
    }
    await until(() => find(".recovery-detail [role=alert]"));
    assert.equal(!!find(".recovery-facts"), false, "old provider data is no longer visible");
    assert.equal(!!find(".recovery-actions"), false, "no stale query or retry");
    assert.equal(!!find(".recovery-link"), false, "the obsolete queue row should be removed immediately");
    release(list([]));
    await until(() => find(".provider-recovery").textContent.includes("目前沒有符合條件的案件"));
    await back();
    assert.ok(document.activeElement === find(".provider-recovery h2"));
    assert.ok(!find(".provider-recovery").textContent.includes(initial.id));
  });
}

test("return while the list is loading restores both scroll containers and the remounted button", async (t) => {
  const { back, query, release } = await setup(t);
  await query();
  await back();
  release(list([{ ...row, version: 2 }]));
  await until(() => find(".recovery-link"));
  restored();
});

test("a delayed denial clears the case without interrupting a new search", async (t) => {
  const { query, finishAction, release } = await setup(t, {
    initial: { ...row, kind: "signature" }, status: 404, delayAction: true,
  });
  await query();
  const input = find(".recovery-filters input");
  input.focus();
  finishAction();
  await until(() => find(".recovery-detail [role=alert]"));
  release(list([]));
  await until(() => find(".provider-recovery").textContent.includes("目前沒有符合條件的案件"));
  assert.ok(document.activeElement === input);
  assert.equal(!!find(".recovery-facts"), false);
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

for (const move of ["none", "during POST", "during refresh", "Shift+Tab"]) {
  test("unknown delivery lookup and handoff preserve focus: " + move, async (t) => {
    const { back, requests, keys, filters, finishAction, release, finishHandoff, releaseHandoff } = await setup(t, { filtered: true, delayAction: true });
    const search = find(".recovery-filters input");
    const returnButton = button("返回佇列");
    const target = move === "none" ? returnButton : search;
    // jsdom has no layout. Verify scroll intent separately from actual Edge visibility.
    const scroll = t.mock.fn();
    returnButton.scrollIntoView = scroll;
    const lookup = button("查詢原始結果");
    lookup.focus();
    lookup.click();
    await until(() => lookup.disabled);
    lookup.click();
    if (move === "during POST") search.focus();
    if (move === "Shift+Tab") {
      assert.ok(document.activeElement === returnButton);
      // jsdom does not traverse Tab order. Focus the preceding queue button.
      find(".recovery-link").focus();
    }
    finishAction();
    await until(() => !find(".recovery-link") && button("開啟人工核對"));
    if (move === "during refresh") search.focus();
    release();
    await until(() => find(".recovery-link"));
    const lookupTarget = move === "Shift+Tab" ? find(".recovery-link") : target;
    const lookupFocus = document.activeElement;
    const lookupScrolls = scroll.mock.callCount();
    scroll.mock.resetCalls();
    assert.match(find(".recovery-detail").textContent, /已查詢原筆/);
    assert.match(find(".recovery-facts").textContent, /lookup-trace/);

    choose(find(".recovery-actions select"), "callback_evidence_required");
    const handoff = button("開啟人工核對");
    handoff.focus();
    handoff.click();
    await until(() => handoff.disabled);
    handoff.click();
    if (move === "during POST") search.focus();
    if (move === "Shift+Tab") {
      assert.ok(document.activeElement === returnButton);
      // jsdom does not traverse Tab order. Focus the preceding queue button.
      find(".recovery-link").focus();
    }
    finishHandoff();
    await until(() => !find(".recovery-link") && find(".recovery-facts")?.textContent.includes("交付作業員"));
    if (move === "during refresh") search.focus();
    releaseHandoff();
    await until(() => !button("開啟人工核對") && find(".recovery-facts")?.textContent.includes("交付作業員") && find(".recovery-link"));
    assert.ok(lookupFocus === lookupTarget && document.activeElement === (move === "Shift+Tab" ? find(".recovery-link") : target),
      "lookup focus: " + lookupFocus.tagName + ", handoff focus: " + document.activeElement.tagName);
    if (move === "none") {
      assert.ok(lookupScrolls > 0 && scroll.mock.callCount() > 0);
      assert.equal(scroll.mock.calls.at(-1).arguments[0].block, "center");
    } else if (move === "during POST") {
      assert.equal(lookupScrolls + scroll.mock.callCount(), 0);
    }
    assert.match(find(".recovery-detail").textContent, /已記錄交接給交付作業員/);
    assert.match(find(".recovery-facts").textContent, /lookup-trace/);
    const path = queue + "/" + row.id + "/actions?kind=delivery";
    assert.deepEqual(requests, [
      [path, { action: "query_original" }, '"1"'],
      [path, { action: "handoff", reason: "callback_evidence_required" }, '"2"'],
    ]);
    assert.ok(keys.every(Boolean) && new Set(keys).size === 2);
    await back();
    restored();
    assert.equal(document.activeElement.id, "recovery-delivery-" + row.id);
    assert.equal(find(".recovery-state").textContent, "結果未知");
    assert.deepEqual(filters.slice(-2), Array(2).fill(queue + "?kind=delivery&state=unknown"));
    assert.deepEqual([...document.querySelectorAll(".recovery-filters select")].map((item) => item.value), ["delivery", "unknown"]);
  });
}

for (const scenario of ["missing row", "move again", "other row", "pagination", "link", "summary"]) {
  test("open detail refresh: " + scenario, async (t) => {
    const initial = { ...row, timeline: [{ id: "event", at: row.started_at, actor_role: "delivery_operator",
      actor_id: "synthetic", action: "query_original", observation: "unknown", correlation_id: "trace" }] };
    const { query, finishAction, release, back } = await setup(t, { initial, multiple: scenario === "other row", delayAction: true });
    button("查詢原始結果").focus();
    await query();
    const before = scenario === "pagination" ? button("下一頁")
      : scenario === "link" ? find(".recovery-facts a")
      : scenario === "summary" ? find(".recovery-detail summary")
      : scenario === "other row" ? find("tbody tr:last-child button") : find(".recovery-link");
    before.focus();
    assert.ok(document.activeElement === before);
    find(".recovery-scroll").scrollTop = 74;
    window.scrollY = 680;
    finishAction();
    await until(() => !find(".recovery-link") && button("開啟人工核對"));
    const onFacts = scenario === "link" || scenario === "summary";
    assert.ok(document.activeElement === (onFacts ? button("返回佇列") : find('[aria-labelledby="recovery-queue"] [role=status]')));
    const search = find(".recovery-filters input");
    if (scenario === "move again") search.focus();
    const other = { ...row, id: row.related_id };
    release(list(scenario === "missing row" ? [other] : [row, other], "next"));
    await until(() => find(".recovery-link"));
    const expected = scenario === "pagination" ? button("下一頁")
      : scenario === "move again" ? search
      : scenario === "other row" ? find("tbody tr:last-child button")
      : scenario === "missing row" ? find(".provider-recovery h2") : button("返回佇列");
    assert.ok(document.activeElement === expected, "actual focus " + document.activeElement.tagName);
    if (scenario === "other row") {
      assert.equal(find(".recovery-scroll").scrollTop, 74);
      assert.equal(window.scrollY, 680);
      await back();
      restored();
    }
  });
}
