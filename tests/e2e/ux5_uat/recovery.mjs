// S21.2. Only the real UI-34 GETs and a separate denied detail GET. Never activate an investigation command.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);
const operator = "finance-operator";
const digest = data => createHash("sha256").update(data).digest("hex");

async function read(path, actor) {
  const response = await fetch(origin + path, { redirect: "error", signal: AbortSignal.timeout(10000),
    headers: actor ? { Authorization: actor.authorization } : {} });
  assert.equal(response.status, 200);
  return response.json();
}

async function ready(binding) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/);
  assert.equal(new URL(origin).origin, origin);
  for (let i = 0; i < 60; i++) {
    const status = await read("/health/ready").catch(() => null);
    if (!status) {
      await delay(250);
      continue;
    }
    assert.deepEqual([status.status, status.environment, status.provider_mode, status.loaded_modules],
      ["ready", "test", "synthetic", 14]);
    const { tenant_id, items } = await read("/internal/platform/dev-identities");
    assert.equal(tenant_id, binding.tenant_id);
    return Object.fromEntries([operator, "sales", "platform-admin"].map(key => {
      const actor = items.find(row => row.key === key);
      assert.equal(actor.actor_type, "human");
      assert.ok(actor.roles.includes(key.replace("-", "_")));
      return [key, actor];
    }));
  }
  throw Error("synthetic fixture unavailable");
}

async function effects(admin, tenant) {
  const world = await read("/internal/platform/world", admin);
  const outbox = await read("/internal/platform/outbox", admin);
  assert.equal(world.tenant_id, tenant);
  return { outbox: outbox.items.length, relayed_events: world.relayed_events,
    assets: world.assets.length, pending_retries: world.pending_retries.length };
}

const base = "/api/v1/operations/recovery";
function requestPath(url) {
  const { pathname, search } = new URL(url);
  return pathname + search;
}

async function screenshot(page, check, phase, target) {
  if (target) {
    await target.evaluate(async node => {
      await document.fonts.ready;
      node.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
      const box = node.getBoundingClientRect();
      if (box.left < 0 || box.right > innerWidth || box.top < 0 || box.bottom > innerHeight ||
          !box.width || !box.height) throw Error("clipped recovery evidence");
    });
  }
  const path = join(output, `work-recovery-${phase}-${check.width}.png`);
  const image = await page.screenshot({ path, timeout: 5000, mask: [page.locator(".identity")] });
  check.screenshots[phase] = digest(image);
}

// Shared with the offline mounted App. Read hidden remnants as well as visible fields.
export function readRecovery(root, { phase, original }) {
  const all = selector => Array.from(root.querySelectorAll(selector));
  const text = node => node.textContent.trim();
  const active = root.ownerDocument.activeElement;
  const denied = phase.startsWith("denied");
  const facts = all(".recovery-facts dd").map(text);
  // The two localised timestamp fields are volatile. The receipt verifies their raw GET values.
  const visible = all("th, td, h2, h3, dt, dd, button, [role=alert], [role=status]").every(node =>
    node.checkVisibility ? node.checkVisibility({ visibilityProperty: true, opacityProperty: true }) :
      !node.closest("[hidden]"));
  const screen = root.closest(".screen");
  const stale = denied && (screen.querySelector("dl, table, .recovery-detail, .recovery-actions, code, a") !== null ||
    [original.id, original.related_id, original.correlation_id, original.last_receipt.ref, original.provider,
      original.lookup_key_sha256, original.domain_state].some(value => screen.outerHTML.includes(value)));
  return {
    title: text(root.querySelector("h2")), queue: text(root.querySelector("#recovery-queue")),
    filters: [...all(".recovery-filters select"), ...all(".recovery-filters input")].map(node => node.value),
    counts: all(".recovery-counts > div").map(text),
    rows: all("tbody tr").map(tr => {
      const button = tr.querySelector("button.recovery-link");
      return [button.id, button.getAttribute("aria-expanded"), text(button), text(tr.cells[1]), text(tr.cells[2])];
    }),
    messages: all("[role=alert], [role=status]").map(text),
    detail: all(".recovery-detail h3, .recovery-detail > p").map(text),
    facts: facts.filter((_, i) => i !== 6 && i !== 7),
    last_receipt: facts[7]?.startsWith("原模組處理紀錄 · success · ") ? facts[7].split(" · ").at(-1) : null,
    links: all("a").map(node => node.getAttribute("href")),
    actions: all(".recovery-detail :is(button, [role=button], select, input)").map(text),
    focus: ["detail", "return", "reopen", "reselect"].includes(phase) ? active.id : null,
    stale: stale || !visible,
  };
}

export function assertRecovery(step, original) {
  const { phase, http, view } = step;
  assert.equal(view.stale, false);
  assert.equal(view.title, "系統異常與安全恢復中心");
  if (phase === "return") {
    assert.equal(view.focus, "recovery-refund-" + original.id);
    assert.deepEqual(view.filters, ["refund", "unknown", original.correlation_id]);
    assert.equal(view.rows[0][1], "false");
    assert.deepEqual(view.detail, []);
    return;
  }
  assert.equal(http.method, "GET");
  if (phase.startsWith("denied")) {
    assert.equal(http.status, 403);
    assert.equal(http.body.code, "RECOVERY_ACCESS_DENIED");
    assert.deepEqual(view.messages, ["此身分沒有原業務的恢復權限。"]);
    assert.deepEqual(view.rows, []);
    return;
  }
  assert.equal(http.status, 200);
  if (phase === "empty") {
    assert.deepEqual(http.body.items, []);
    assert.deepEqual(view.messages, ["目前沒有符合條件的案件。"]);
    return;
  }
  const detail = ["detail", "reopen", "reselect"].includes(phase);
  const row = detail ? http.body : http.body.items[0];
  assert.deepEqual([row.kind, row.state, row.domain_state, row.version],
    ["refund", "unknown", "reconciliation_required", 1]);
  for (const field of ["id", "related_id", "lookup_key_sha256", "correlation_id", "last_receipt"]) {
    assert.deepEqual(row[field], original[field]);
  }
  assert.deepEqual(row.allowed_actions, ["query_original"]);
  assert.equal(view.rows[0][4], "結果未知");
  if (detail) {
    assert.equal(http.etag, '"' + row.version + '"');
    assert.deepEqual(row.timeline, []);
    assert.equal(view.focus, "recovery-detail");
    assert.equal(view.facts[0], row.id);
    assert.equal(view.facts[5], row.correlation_id);
    assert.equal(view.last_receipt, row.last_receipt.ref);
    assert.deepEqual(view.actions, ["返回佇列", "查詢原始結果"]);
  }
}

// Consume the body in the page. A fetch resolved at headers alone can leave
// Playwright waiting for the unused response until the viewport deadline.
export async function readDeniedDetail({ path, authorization }) {
  const response = await fetch(path, { headers: { Authorization: authorization }, redirect: "error",
    signal: AbortSignal.timeout(10000) });
  return response.json();
}

async function recovery(page, trace, check, actors) {
  const root = page.locator(".screen .provider-recovery");
  const identity = page.locator(".identity select");
  const reload = root.getByRole("button", { name: "重新載入", exact: true });
  const back = root.getByRole("button", { name: "返回佇列", exact: true });
  const row = root.locator(".recovery-link");
  const selects = root.locator(".recovery-filters select");
  const query = root.getByRole("searchbox");
  const queue = root.locator('section[aria-labelledby="recovery-queue"]');
  let original;

  async function press(target, key) {
    assert.ok(await target.evaluate(node => node === document.activeElement));
    await page.keyboard.press(key);
    return key;
  }
  async function open() {
    await reload.focus();
    return [await press(reload, "Tab"), await press(row, "Enter")];
  }
  async function visit(phase, path, act, picture) {
    check.stage = phase;
    const denied = phase.startsWith("denied");
    const actor = actors[denied ? "sales" : operator];
    const [response, observation] = await Promise.all([
      path && page.waitForResponse(r => requestPath(r.url()) === path),
      act(),
    ]);
    const step = { phase, entry: page.url().slice(origin.length), actor_type: actor.actor_type, roles: actor.roles };
    assert.equal(step.entry, trace.entry);
    assert.equal(await identity.inputValue(), actor.key);
    if (response) {
      const request = response.request();
      assert.ok((await request.allHeaders()).authorization === actor.authorization);
      const headers = response.headers();
      step.http = { actor: actor.key, actor_id: actor.actor_id, method: request.method(),
        path: requestPath(response.url()), status: response.status(), etag: headers.etag ?? null,
        correlation: headers["x-correlation-id"],
        body: phase === "denied_detail" ? observation : await response.json() };
    }
    if (phase === "queue" || phase === "reload") {
      step.navigation = await page.evaluate(() => performance.getEntriesByType("navigation")[0].type);
      assert.equal(step.navigation, phase === "queue" ? "navigate" : "reload");
    }
    if (Array.isArray(observation)) step.keys = observation;
    if (phase === "queue") {
      assert.equal(step.http.body.items.length, 1);
      original = step.http.body.items[0];
      for (const id of [original.id, original.correlation_id]) assert.match(id, /^[a-f0-9-]{36}$/);
    }
    if (denied) await root.getByRole("alert").waitFor();
    else if (phase === "empty") await queue.getByText("目前沒有符合條件的案件。").waitFor();
    else if (["detail", "reopen", "reselect"].includes(phase)) {
      await root.locator("#recovery-detail:focus").waitFor();
      await root.locator(".recovery-facts").waitFor();
    } else {
      await row.waitFor();
      if (phase === "return") await root.locator(".recovery-link:focus").waitFor();
    }
    step.view = await root.evaluate(readRecovery, { phase, original });
    check.steps.push(step);
    assertRecovery(step, original);
    if (picture) await screenshot(page, check, phase, picture);
  }

  const kind = base + "?kind=refund";
  await visit("queue", base, () => page.goto(origin + trace.entry), queue);
  const detail = base + "/" + original.id + "?kind=refund";
  await visit("kind", kind, async () => { await selects.first().selectOption("refund"); });
  await visit("empty", kind + "&state=failed", async () => { await selects.last().selectOption("failed"); }, queue);
  const unknown = kind + "&state=unknown";
  await visit("unknown", unknown, async () => { await selects.last().selectOption("unknown"); });
  const filtered = unknown + "&q=" + original.correlation_id;
  await visit("filter", filtered, async () => {
    await query.fill(original.correlation_id);
    return [await press(query, "Enter")];
  });
  await visit("detail", detail, open, root.locator(".recovery-detail"));
  await visit("return", null, async () =>
    [await press(root.locator("#recovery-detail"), "Tab"), await press(back, "Enter")], queue);
  await visit("refresh", filtered, async () =>
    [await press(row, "Shift+Tab"), await press(reload, "Enter")], queue);
  await visit("reopen", detail, open);
  await visit("reload", base, () => page.reload());
  await visit("reselect", detail, open);
  await visit("denied", base, async () => { await identity.selectOption("sales"); }, queue);
  // The denied UI has no row to open. Recheck the same original directly with
  // that identity. No route fulfilment, UI override or command is involved.
  await visit("denied_detail", detail, () => page.evaluate(readDeniedDetail,
    { path: detail, authorization: actors.sales.authorization }));
}

async function main() {
  const load = createRequire(resolve("apps/admin/package.json"));
  assert.equal(load("playwright/package.json").version, load("./package.json").devDependencies.playwright);
  const { chromium } = load("playwright");
  if (origin === "--preflight") return;
  const { binding, entry, widths } = JSON.parse(readFileSync(0, "utf8"));
  assert.equal(binding.tool_sha, binding.product_sha);
  const headed = binding.channel === "msedge";
  if (headed) assert.equal(process.platform, "win32");
  const actors = await ready(binding);
  const browser = await chromium.launch({ channel: binding.channel, headless: !headed, args: ["--no-proxy-server"] });
  const trace = { binding, entry, platform: process.platform, os_version: release(), headed, checks: [] };
  try {
    for (const width of widths) {
      const context = await browser.newContext({ viewport: { width, height: 900 }, locale: "zh-TW",
        timezoneId: "Asia/Taipei", serviceWorkers: "block", acceptDownloads: false });
      const check = { width, steps: [], screenshots: {}, read_requests: 0, write_requests: 0, external_requests: 0 };
      trace.checks.push(check);
      let unhealthy = false;

      await context.routeWebSocket("**/*", socket => { unhealthy = true; socket.close(); });
      await context.route("**/*", route => {
        const request = route.request();
        const url = new URL(request.url());
        if (request.method() !== "GET") check.write_requests++;
        if (url.origin !== origin || url.username || url.password) check.external_requests++;
        if (check.external_requests || request.method() !== "GET") return route.abort();
        if (url.pathname.startsWith("/api/")) {
          check.read_requests++;
          if (url.pathname !== base && url.pathname !== base + "/" + check.steps[0]?.http.body.items[0]?.id) {
            unhealthy = true;
            return route.abort();
          }
        }
        return route.continue();
      });
      const page = await context.newPage();
      page.setDefaultTimeout(10000);
      page.on("pageerror", () => { unhealthy = true; });
      page.on("crash", () => { unhealthy = true; });
      let timer;
      try {
        check.stage = "before";
        check.before = await effects(actors["platform-admin"], binding.tenant_id);
        check.started = new Date().toISOString();
        await Promise.race([recovery(page, trace, check, actors), new Promise((_, reject) => {
          timer = setTimeout(() => reject(new DOMException("viewport deadline", "TimeoutError")), 60000);
        })]);
        check.stage = "viewport";
        const info = await page.evaluate(async () => ({
          width: innerWidth, height: innerHeight, locale: navigator.language,
          timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
          brands: (await navigator.userAgentData.getHighEntropyValues(["fullVersionList"])).fullVersionList,
        }));
        assert.equal(info.width, width);
        const brand = headed ? "Microsoft Edge" : "Google Chrome";
        const version = info.brands.find(item => item.brand === brand)?.version;
        Object.assign(check, { height: info.height, locale: info.locale, timezone: info.timezone, brand, version });
        check.stage = "effects";
        check.after = await effects(actors["platform-admin"], binding.tenant_id);
        check.finished = new Date().toISOString();
        assert.deepEqual(check.after, check.before);
        assert.ok(!unhealthy && check.read_requests === 12 && !check.write_requests && !check.external_requests);
        check.result = "PASS";
        delete check.stage;
      } catch (error) {
        check.result = "FAIL";
        check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
        await screenshot(page, check, "failure").catch(() => {});
        console.error("S21.2", width, check.stage, check.failure);
        process.exitCode = 1;
      } finally {
        clearTimeout(timer);
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "effects-recovery.json"), JSON.stringify(trace, null, 2));
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S21.2 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
