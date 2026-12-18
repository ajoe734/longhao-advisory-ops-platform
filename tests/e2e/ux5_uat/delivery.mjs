// S08.1. Only the mounted App reads M08/M09. The one transport failure never reaches ASGI.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);
const operator = "service-agent", denied = "sales";
const digest = value => createHash("sha256").update(value).digest("hex");
const button = (root, name) => root.getByRole("button", { name, exact: true });
async function read(path, actor, status = 200) {
  const response = await fetch(origin + path, { redirect: "error", signal: AbortSignal.timeout(10000),
    headers: actor ? { Authorization: actor.authorization } : {} });
  assert.equal(response.status, status);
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
    assert.equal(status.status, "ready");
    assert.equal(status.environment, "test");
    assert.equal(status.provider_mode, "synthetic");
    assert.equal(status.loaded_modules, 14);
    const { tenant_id, items } = await read("/internal/platform/dev-identities");
    assert.equal(tenant_id, binding.tenant_id);
    return Object.fromEntries([operator, denied, "platform-admin"].map(key => {
      const actor = items.find(row => row.key === key);
      assert.equal(actor.actor_type, "human");
      assert.ok(actor.roles.includes(key.replace("-", "_")));
      if (key !== "platform-admin") assert.deepEqual(actor.roles, [key.replace("-", "_")]);
      return [key, actor];
    }));
  }
  throw Error("synthetic fixture unavailable");
}

async function effects(actors, tenant) {
  const admin = actors["platform-admin"];
  const world = await read("/internal/platform/world", admin);
  const outbox = await read("/internal/platform/outbox", admin);
  assert.equal(world.tenant_id, tenant);
  return { outbox: outbox.items.length, relayed_events: world.relayed_events,
    assets: world.assets.length, pending_retries: world.pending_retries.length };
}

async function screenshot(page, check, state, target) {
  if (target) await target.evaluate(el => el.scrollIntoView({ block: "center" }));
  const path = join(output, `delivery-${state}-${check.width}.png`);
  const image = await page.screenshot({ path, timeout: 5000, mask: [page.locator(".identity")] });
  check.screenshots[state] = digest(image);
}

const publications = "/api/v1/publications";
const deliveries = "/api/v1/deliveries?limit=50";

// Also used by the socket-free App replay. Normalize whitespace and the ICU
// brackets around GMT+8, retaining every date, time and zone for verification.
export function readDelivery(root, phase) {
  const clean = value => value.replace(/\s+/gu, "").replaceAll("[GMT+8]", "GMT+8");
  const texts = selector => Array.from(root.querySelectorAll(selector), node => clean(node.textContent));
  if (phase === "publication") {
    const cell = root.querySelector(".m08-table tbody td");
    return {
      id: cell.firstChild.textContent,
      snapshot: texts(".m08-table tbody details[open] p"),
      status: texts(".m08-table tbody .m08-badge"),
      audience: texts(".m08-table tbody td:nth-child(3) p"),
      disabled: Array.from(root.querySelectorAll(".m08-table tbody td:last-child button"), b => b.disabled),
    };
  }
  if (phase === "denied" || phase === "failed") {
    return {
      alert: texts('[role="alert"][data-state] :is(h3,p,button)'),
      records: root.querySelectorAll(".m09-stack, table, article, #reconcile-form").length,
    };
  }
  const detail = root.querySelector('[aria-labelledby="reconcile-form"]');
  return {
    context: texts(":scope > .panel > p"),
    filter: root.querySelector(".panel input").value,
    table: texts(".m09-table-scroll tbody td"),
    selected: root.querySelector("tbody tr").getAttribute("aria-selected"),
    header: texts(".m09-stack:has(#reconcile-form) > header :is(h3,p)"),
    receipts: texts(".m09-stack article :is(h3,p)"),
    actions: detail ? Array.from(detail.querySelectorAll("button"), b => [clean(b.textContent), b.disabled]) : [],
    reasons: root.querySelectorAll("#m09-reason").length,
  };
}

export function assertDelivery(pub, row, detail, view) {
  assert.deepEqual(detail.body, pub);
  assert.equal(detail.etag, '"' + pub.version + '"');
  assert.equal(row.tenant_id, pub.tenant_id);
  assert.equal(row.publication_id, pub.id);
  assert.match(row.content_sha256, /^[0-9a-f]{64}$/);
  assert.equal(row.receipts.length, 1);
  const [callback] = row.receipts;
  assert.equal(view.selected, "true");
  assert.equal(view.table[0], pub.id + "交付" + row.id + "·v" + row.version);
  assert.equal(view.header[1], "會員" + row.customer_id + "·" + row.channel);
  assert.equal(view.header[2], "發布" + pub.id + "·報告版本" + pub.report_version_id);
  assert.equal(view.header[3], "交付" + row.id + "·v" + row.version + "·內容SHA-256" + row.content_sha256);
  assert.equal(view.receipts[2], "回執" + callback.id + "·事件" + callback.event_id);
  assert.equal(view.receipts[3], "原始資產" + callback.asset_id + "·SHA-256" + callback.sha256);
  assert.deepEqual(view.actions, [["查詢供應商並對帳", true]]);
}

async function delivery(page, trace, check, actors) {
  const screen = page.locator(".screen");
  const identity = page.locator(".identity select");
  const list = screen.locator(".m09-table-scroll tbody tr");
  const open = button(list, "查看原始回執與對帳");
  let route = trace.entry;

  // Record the trusted keydown received by the focused control, including
  // keyboard traversal from the open disclosure to the delivery button.
  async function press(target, key) {
    assert.ok(await target.evaluate(node => node === document.activeElement));
    const event = await target.evaluateHandle(node => {
      const observed = {};
      node.addEventListener("keydown", e => { if (e.isTrusted) observed.key = e.key; }, { once: true });
      return observed;
    });
    try {
      await page.keyboard.press(key);
      const observed = await event.jsonValue();
      assert.equal(observed.key, key);
      return observed.key;
    } finally {
      await event.dispose();
    }
  }

  async function visit(phase, path, action) {
    check.stage = phase;
    const key = phase === "denied" ? denied : operator;
    const actor = actors[key];
    const interrupted = phase === "failed";
    const url = origin + path;
    if (interrupted) {
      await page.route(url, route => route.abort("failed"), { times: 1 });
    }
    const [exchange, activation] = await Promise.all([
      interrupted ? page.waitForEvent("requestfailed", req => req.url() === url)
        : page.waitForResponse(res => res.url() === url),
      action(),
    ]);
    const request = interrupted ? exchange : exchange.request();
    assert.equal(request.method(), "GET");
    assert.ok((await request.allHeaders()).authorization === actor.authorization);
    assert.equal(await identity.inputValue(), key);
    const http = { actor: key, actor_id: actor.actor_id, method: request.method(), path: request.url().slice(origin.length) };
    if (interrupted) {
      assert.ok(request.failure());
      http.transport = "aborted";
    } else {
      const headers = exchange.headers();
      Object.assign(http, { status: exchange.status(), etag: headers.etag ?? null,
        correlation: headers["x-correlation-id"], body: await exchange.json() });
      assert.equal(http.status, key === denied ? 403 : 200);
    }
    const step = { phase, http, entry: page.url().slice(origin.length), actor_type: actor.actor_type, roles: actor.roles };
    if (typeof activation === "string") step.key = activation;
    assert.equal(step.entry, route);
    check.steps.push(step);
    return step;
  }

  async function capture(step, target) {
    await target.waitFor();
    step.view = await screen.evaluate(readDelivery, step.phase);
    await screenshot(page, check, step.phase, target);
  }

  const initial = await visit("publication", publications + "?limit=50", () => page.goto(origin + trace.entry));
  const items = initial.http.body.items;
  assert.equal(items.length, 1);
  const [pub] = items;
  assert.equal(pub.tenant_id, trace.binding.tenant_id);
  const table = screen.getByRole("table", { name: "發布清單" });
  const summary = table.locator("summary");
  await summary.waitFor();
  await summary.focus();
  initial.key = await press(summary, "Enter");
  await capture(initial, table.getByText("發布版本 " + pub.version, { exact: true }));
  assert.equal(initial.view.id, pub.id);
  const follow = button(table, "追蹤逐會員交付");
  const tab = await press(summary, "Tab");
  route = trace.entry.split("#")[0] + "#/deliveries?publication=" + pub.id;
  const work = await visit("deliveries", deliveries, () => press(follow, "Enter"));
  work.traversal = tab;
  assert.equal(work.http.body.items.length, 1);
  const [row] = work.http.body.items;
  assert.equal(row.publication_id, pub.id);
  await open.waitFor();
  await capture(work, list.locator("td").first());
  assert.equal(work.view.selected, "false");

  await open.focus();
  const detail = await visit("receipt", publications + "/" + pub.id, () => press(open, "Enter"));
  await screen.getByText("發布 " + pub.id + " · 報告版本 " + pub.report_version_id, { exact: true }).waitFor();
  const article = screen.locator(".m09-stack article");
  await capture(detail, article);
  for (const item of await screen.locator(".m09-stack:has(#reconcile-form) :is(header,article) :is(p,h3)").all()) {
    assert.ok(await item.isVisible());
  }
  assertDelivery(pub, row, detail.http, detail.view);

  for (const phase of ["denied", "failed"]) {
    const refused = phase === "denied";
    const step = await visit(phase, deliveries, () => identity.selectOption(refused ? denied : operator));
    const alert = screen.locator('[role="alert"][data-state="' + phase + '"]');
    await capture(step, alert);
    if (refused) {
      assert.equal(step.http.body.code, "forbidden");
      assert.equal(step.view.alert[1], "請洽授權人員接手。參考代碼：" + step.http.body.correlation_id);
    } else {
      assert.equal(step.view.alert[0], "交付清單載入失敗");
    }
    assert.equal(step.view.records, 0);
    const text = await screen.textContent();
    for (const value of [row.id, row.customer_id, row.content_sha256, row.provider_message_ref,
      row.receipts[0].id, row.receipts[0].asset_id, pub.report_version_id]) assert.ok(!text.includes(value));
    step.cleared = true;
  }
  const reload = button(screen, "重新載入");
  await reload.focus();
  const retry = await visit("retry", deliveries, () => press(reload, "Enter"));
  assert.deepEqual(retry.http.body.items, [row]);
  await open.waitFor();
  const filter = screen.getByLabel("會員 ID", { exact: true });
  await filter.focus();
  await page.keyboard.type(row.customer_id.slice(0, 8));
  await capture(retry, filter);
  assert.equal(retry.view.filter, row.customer_id.slice(0, 8));
  assert.deepEqual(retry.view.table, work.view.table);
}

// Playwright's locator timeout does not cover response bodies. Bound each
// viewport independently so a stalled exchange still leaves a failure trace.
async function withinDeadline(operation) {
  let timer;
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new DOMException("viewport deadline", "TimeoutError")), 60000);
  });
  try {
    return await Promise.race([operation, deadline]);
  } finally {
    clearTimeout(timer);
  }
}

async function main() {
  const load = createRequire(resolve("apps/admin/package.json"));
  assert.equal(load("playwright/package.json").version, load("./package.json").devDependencies.playwright);
  const { chromium } = load("playwright");
  if (origin === "--preflight") return;
  const { binding, entry, widths } = JSON.parse(readFileSync(0, "utf8"));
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
        return route.continue();
      });
      const page = await context.newPage();
      page.setDefaultTimeout(15000);
      page.on("request", req => {
        if (req.method() === "GET" && req.url().startsWith(origin + "/api/v1/")) check.read_requests++;
      });
      page.on("pageerror", () => { unhealthy = true; });
      page.on("crash", () => { unhealthy = true; });
      try {
        check.stage = "before";
        check.before = await effects(actors, binding.tenant_id);
        check.started = new Date().toISOString();
        await withinDeadline(delivery(page, trace, check, actors));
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
        check.after = await effects(actors, binding.tenant_id);
        check.finished = new Date().toISOString();
        assert.deepEqual(check.after, check.before);
        assert.ok(!unhealthy && check.read_requests === 6 && check.write_requests === 0 && !check.external_requests);
        check.result = "PASS";
        delete check.stage;
      } catch (error) {
        check.result = "FAIL";
        check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
        await screenshot(page, check, "failure").catch(() => {});
        console.error("S08.1", width, check.stage, check.failure);
        process.exitCode = 1;
      } finally {
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "delivery.json"), JSON.stringify(trace, null, 2));
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S08.1 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
