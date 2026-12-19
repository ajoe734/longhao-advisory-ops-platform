// S02.1. Observe the App list response. The selected row opens locally in CatalogWorkbench.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);
const operator = "product-operator", denied = "sales";
const base = "/api/v1/catalog/portfolios";
const digest = value => createHash("sha256").update(value).digest("hex");
const exact = (root, text) => root.getByText(text, { exact: true }).waitFor();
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
      if (key === denied) assert.deepEqual(actor.roles, ["sales"]);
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
  const path = join(output, `catalog-${state}-${check.width}.png`);
  const image = await page.screenshot({ path, timeout: 5000, mask: [page.locator(".identity")] });
  check.screenshots[state] = digest(image);
}

const sources = { legal_entity: "法人", pool: "Pool", agent: "Agent", portfolio: "模型",
  risk_snapshot: "風險快照", performance_snapshot: "績效快照" };

// Use the same comparison for live observations and socket-free contract tests.
export function assertCatalog(row, detail, display) {
  assert.deepEqual(detail.body, row, "different staff detail");
  assert.equal(detail.etag, '"' + row.version + '"');
  assert.deepEqual(row.reviews, []);
  assert.match(row.source_snapshot_sha256, /^[a-f0-9]{64}$/);
  const fields = {
    "模型": row.portfolio_name + "（" + row.portfolio_ref + "）", "法人": row.pool_legal_entity_name,
    "Pool": row.pool_ref, "Agent": row.agent_ref, "策略類別": row.strategy_category, "市場": row.market,
    "上架狀態": "待產品核對", "目前版本": "v" + row.version, "已發布上架版本": "目前未上架",
    "來源快照版本": "v" + row.snapshot_version, "來源快照 SHA-256": row.source_snapshot_sha256,
    "說明版本": row.description_version, "風險揭露版本": row.risk_disclosure_version,
    "風險等級": { moderate: "中", high: "高" }[row.risk_level],
  };
  for (const [kind, label] of Object.entries(sources)) {
    const ref = row.source_refs[kind];
    assert.equal(ref.kind, kind);
    assert.equal(ref.system, "pantheon");
    fields[label + "來源引用"] = [ref.system, kind, ref.external_id, "版本 " + ref.version].join("／");
  }
  assert.deepEqual(display.fields, fields, "different source display");
  assert.equal(display.description, row.client_description);
}

async function catalog(page, trace, check, actors) {
  const identity = page.locator(".identity select");
  const panel = page.getByRole("region", { name: "模型 Portfolio Catalog", exact: true });
  const table = panel.getByRole("table", { name: "法人、Pool、Agent、Portfolio、風險／績效及上架狀態" });
  const rows = table.locator("tbody tr");
  const details = panel.getByRole("region", { name: "選中版本來源與對客揭露詳情" });
  const { steps } = check;

  async function list(actor, action) {
    const [response] = await Promise.all([page.waitForResponse(async res =>
      res.url() === origin + base && res.request().method() === "GET" &&
      (await res.request().allHeaders()).authorization === actors[actor].authorization), action()]);
    assert.equal(response.status(), actor === operator ? 200 : 403);
    assert.equal(await identity.inputValue(), actor);
    assert.equal(page.url(), origin + trace.entry);
    await exact(page.locator(".page-heading"), "UX4-02・M05");
    const body = await response.json();
    steps.push({ actor, actor_id: actors[actor].actor_id, path: base, method: response.request().method(),
      status: response.status(), correlation: response.headers()["x-correlation-id"],
      etag: response.headers().etag ?? null, body });
    return body;
  }

  // Independent GET for reconciliation only. Never supply this response to the UI.
  async function original(actor, id) {
    const path = base + "/" + encodeURIComponent(id);
    const response = await fetch(origin + path, { redirect: "error", signal: AbortSignal.timeout(10000),
      headers: { Authorization: actors[actor].authorization } });
    assert.equal(response.status, actor === operator ? 200 : 403);
    const result = { actor, actor_id: actors[actor].actor_id, path, method: "GET", status: response.status,
      etag: response.headers.get("etag"), correlation: response.headers.get("x-correlation-id"),
      body: await response.json() };
    steps.push(result);
    return result;
  }

  async function pressed() {
    return Promise.all([0, 1].map(i => button(rows.nth(i), "核對詳情").getAttribute("aria-pressed")));
  }

  async function open(phase, action) {
    check.stage = phase + "-list";
    const { items } = await list(operator, action);
    assert.equal(items.length, 2);
    await table.waitFor();
    await details.waitFor({ state: "detached" });
    assert.equal(await rows.count(), items.length);
    const models = [];
    for (const [index, item] of items.entries()) {
      const row = rows.nth(index);
      const summary = row.locator("th small");
      await summary.waitFor();
      assert.equal(await summary.innerText(), [item.strategy_category, item.market, item.portfolio_ref].join(" · "));
      models.push({ model: await row.locator("th").textContent(), versions: await row.locator("td").nth(3).innerText() });
    }
    steps.push({ phase, entry: page.url().slice(origin.length), models, pressed: await pressed(), cleared: true });
    if (phase === "initial") await screenshot(page, check, "list", table);
    return items;
  }

  async function select(phase, items, index, target) {
    check.stage = phase;
    const row = items[index];
    const trigger = button(rows.nth(index), "核對詳情");
    await trigger.focus();
    await trigger.press("Enter");
    await exact(details, row.source_snapshot_sha256);
    assert.equal(await details.count(), 1);
    assert.equal(await details.getByRole("alert").count(), 0);
    await exact(details, "尚無審查紀錄。");
    assert.equal(await panel.locator('.catalog-actions [aria-pressed="true"]').count(), 0);
    const detail = await original(operator, row.id);
    const fields = {};
    for (const field of await details.locator("tbody tr").all()) {
      const label = await field.locator("th").innerText();
      if (["來源事件時間", "風險資料時間", "績效期間", "績效資料時間", "來源報酬", "績效驗證", "完整性代碼"].includes(label)) continue;
      const value = field.locator("td");
      assert.ok(await value.isVisible() && !Object.hasOwn(fields, label));
      fields[label] = await value.innerText();
    }
    const description = details.getByText(row.client_description, { exact: true });
    await description.waitFor();
    const display = { phase, pressed: await pressed(), fields, description: await description.innerText() };
    assertCatalog(row, detail, display);
    steps.push(display);
    await screenshot(page, check, phase, details.getByText(target, { exact: true }));
  }

  const first = await open("initial", () => page.goto(origin + trace.entry));
  await select("initial", first, 0, "來源快照 SHA-256");
  await select("switch", first, 1, "來源快照 SHA-256");
  const refreshed = await open("refresh", () => button(panel, "重新載入").click());
  assert.deepEqual(refreshed, first);
  await select("refresh", refreshed, 1, "模型來源引用");
  const reloaded = await open("reload", () => page.reload());
  assert.deepEqual(reloaded, first);
  await select("reload", reloaded, 0, "模型來源引用");

  check.stage = "denied";
  const forbidden = await list(denied, () => identity.selectOption(denied));
  const alert = page.locator(".screen").getByRole("alert");
  await alert.getByRole("link", { name: "權限恢復後重新查詢" }).waitFor();
  assert.equal(await page.locator(".screen table, .catalog-workbench, .catalog-details, .catalog-actions").count(), 0);
  const refusal = await original(denied, first[0].id);
  const text = await page.locator(".screen").textContent();
  for (const body of [forbidden, refusal.body]) {
    assert.equal(body.code, "forbidden");
    for (const row of first) {
      for (const value of [row.id, row.portfolio_ref, row.portfolio_name, row.source_snapshot_sha256,
        row.client_description, row.description_version, ...Object.values(row.source_refs).map(ref => ref.external_id)]) {
        assert.ok(!text.includes(value) && !JSON.stringify(body).includes(value));
      }
    }
  }
  steps.push({ cleared: true, message: await alert.locator("p").innerText() });
  await screenshot(page, check, "denied", alert);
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
      const check = { width, steps: [], screenshots: {}, write_requests: 0, external_requests: 0 };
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
      page.on("pageerror", () => { unhealthy = true; });
      page.on("crash", () => { unhealthy = true; });
      try {
        check.stage = "before";
        check.before = await effects(actors, binding.tenant_id);
        check.started = new Date().toISOString();
        await withinDeadline(catalog(page, trace, check, actors));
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
        assert.ok(!unhealthy && check.write_requests === 0 && !check.external_requests);
        check.result = "PASS";
        delete check.stage;
      } catch (error) {
        check.result = "FAIL";
        check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
        await screenshot(page, check, "failure").catch(() => {});
        console.error("S02.1", width, check.stage, check.failure);
        process.exitCode = 1;
      } finally {
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "catalog.json"), JSON.stringify(trace, null, 2));
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S02.1 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
