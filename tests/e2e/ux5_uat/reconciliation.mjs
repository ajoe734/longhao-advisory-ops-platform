// S15.1. Read only through the mounted UI-28. The workbench supplies one unmatched line.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";
import { isDeepStrictEqual } from "node:util";

const [origin, output] = process.argv.slice(2);
const operator = "finance-operator";
const base = "/api/v1/finance/reconciliation-items";
const list = base + "?limit=30";
const detail = '[aria-label="差異原始證據"]';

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

// Also executed by the jsdom App replay. Include unexpected rows, commands and hidden remnants.
export function readReconciliation(root, denied) {
  const all = selector => Array.from(root.querySelectorAll(selector));
  const text = node => node.textContent.trim();
  const source = '[aria-label="差異原始證據"]';
  return {
    heading: all("h2").map(text),
    headers: all("th").map(text),
    rows: all("tbody tr").map(row => Array.from(row.cells, text)),
    buttons: all("button, [role=button]").map(node => [text(node), node.disabled]),
    inputs: all("input, select, textarea").map(node => [node.name, node.value]),
    forms: all("form").length,
    records: all("table, dl, " + source).length,
    title: all(source + " > h3, " + source + " > p").map(text),
    fields: all(source + " dt").map(dt => [text(dt), dt.nextElementSibling ? text(dt.nextElementSibling) : null]),
    sha256: all(source + " code").map(text),
    alerts: all('[role="alert"]').map(text),
    deniedText: denied ? root.textContent : null,
    hidden: all("th, td, h3, dt, dd, code, button, [role=alert]").filter(node =>
      node.checkVisibility ? !node.checkVisibility({ visibilityProperty: true, opacityProperty: true }) :
        node.closest("[hidden]")).length,
  };
}

export function matchesReconciliation(view, items, source, problems) {
  const money = value => value.amount + " " + value.currency;
  const alerts = problems.map(p => "操作失敗：" + p.code + "：" + p.detail + "（" + p.correlation_id + "）");
  const line = source?.statement_line;
  const expected = {
    heading: ["PSP 與銀行差異"],
    headers: items.length ? ["差異", "應收", "實收", "狀態", "明細"] : [],
    rows: items.map(row => [row.difference_type, money(row.expected_amount), money(row.actual_amount),
      row.state, "查看來源"]),
    buttons: [["查詢", false], ["重新整理", false], ...items.map(() => ["查看來源", false])],
    inputs: [["id", ""]], forms: 1, records: Number(items.length > 0) + (source ? 2 : 0),
    title: source ? ["差異 " + source.item.id, "狀態 " + source.item.state + " · 覆核人 尚未覆核"] : [],
    fields: line ? [
      ["PSP／批次", line.provider + " · " + line.batch_ref],
      ["PSP 原交易", line.provider_transaction_ref],
      ["銀行入帳", line.settlement_date + " · " + line.bank_line_ref],
      ["清算總額／費用／淨額", [line.gross, line.fee, line.net].map(money).join(" ／ ")],
      ["清算附件及 SHA-256", line.statement_asset_id + line.statement_sha256],
    ] : [],
    sha256: line ? [line.statement_sha256] : [], alerts, hidden: 0,
    deniedText: alerts.length ? "收款與對帳退款案件收入認列月結與匯出獎金調整原付款 ID查詢PSP 與銀行差異重新整理" +
      alerts.join("") : null,
  };
  return isDeepStrictEqual(view, expected);
}

async function press(page, button, key) {
  assert.ok(await button.evaluate(node => node === document.activeElement && !node.disabled));
  const observed = await button.evaluateHandle(node => {
    const result = {};
    node.addEventListener("keydown", event => {
      if (event.isTrusted && document.activeElement === node) result.key = event.key;
    }, { once: true });
    return result;
  });
  try {
    await page.keyboard.press(key);
    const event = await observed.jsonValue();
    assert.equal(event.key, key);
    return event.key;
  } finally {
    await observed.dispose();
  }
}

async function screenshot(page, check, phase) {
  const path = join(output, "reconciliation-" + phase + "-" + check.width + ".png");
  const image = await page.screenshot({ path, timeout: 5000, mask: [page.locator(".identity")] });
  check.screenshots[phase] = createHash("sha256").update(image).digest("hex");
}

async function reconciliation(page, trace, check, actors) {
  const screen = page.locator(".screen");
  const identity = page.locator(".identity select");
  const refresh = screen.getByRole("button", { name: "重新整理", exact: true });
  const open = screen.locator("tbody").getByRole("button", { name: "查看來源", exact: true });
  let entry = trace.entry;
  let item;

  async function visit(phase, paths, action) {
    const denied = phase === "denied";
    const actor = actors[denied ? "sales" : operator];
    const waiting = paths.map(path => page.waitForResponse(r => r.url() === origin + path));
    const [responses, keys] = await Promise.all([Promise.all(waiting), action()]);
    assert.equal(await identity.inputValue(), actor.key);
    assert.equal(page.url(), origin + entry);
    const http = [];
    for (const response of responses) {
      const request = response.request();
      assert.equal((await request.allHeaders()).authorization, actor.authorization);
      assert.equal(response.status(), denied ? 403 : 200);
      const headers = response.headers();
      http.push({ actor: actor.key, actor_id: actor.actor_id, method: request.method(),
        path: response.url().slice(origin.length), status: response.status(), etag: headers.etag ?? null,
        correlation: headers["x-correlation-id"], body: await response.json() });
    }
    const step = { phase, entry, http, roles: actor.roles, actor_type: actor.actor_type };
    if (phase === "list" || phase === "reload") {
      step.navigation = await page.evaluate(() => performance.getEntriesByType("navigation")[0].type);
      assert.equal(step.navigation, phase === "list" ? "navigate" : "reload");
    }
    if (phase === "source") step.keys = keys;
    const items = denied ? [] : paths.includes(list) ? http[0].body.items : [item];
    const source = denied || phase === "list" ? null : http.at(-1).body;
    if (!denied) {
      assert.equal(items.length, 1);
      item ??= items[0];
      assert.deepEqual(items, [item]);
      assert.equal(item.tenant_id, trace.binding.tenant_id);
      assert.deepEqual(item.allowed_actions, []);
      if (source) {
        assert.deepEqual(source.item, item);
        assert.equal(http.at(-1).etag, '"' + item.version + '"');
      }
    }
    // Once HTTP has completed, a missing detail or alert is a display mismatch.
    // Preserve the DOM and screenshot so the verifier can reproduce that FAIL.
    const targets = denied ? [screen.getByRole("alert").nth(1)] : [open];
    if (source) targets.push(screen.locator(detail));
    await Promise.all(targets.map(target => target.waitFor({ timeout: 5000 }).catch(error => {
      if (error.name !== "TimeoutError") throw error;
    })));
    step.view = await screen.evaluate(readReconciliation, denied);
    if (!matchesReconciliation(step.view, items, source, denied ? http.map(r => r.body) : [])) {
      check.failures.push(phase);
    }
    check.steps.push(step);
    // Keep the selected control, top of the linked page and attachment visible in separate frames.
    if (phase === "source" && await open.isVisible()) await open.scrollIntoViewIfNeeded();
    if (phase === "linked") {
      if (await refresh.isVisible()) await refresh.focus();
      await page.evaluate(() => window.scrollTo(0, 0));
    }
    if (phase === "reload") {
      await screen.evaluate((root, selector) => root.querySelector(selector)?.scrollIntoView({ block: "end" }), detail);
    }
    await screenshot(page, check, phase);
  }

  await visit("list", [list], () => page.goto(origin + entry));
  assert.match(item.id, /^[0-9a-f-]{36}$/);
  const path = base + "/" + item.id + "/source";
  await visit("source", [path], async () => {
    await refresh.focus();
    return [await press(page, refresh, "Tab"), await press(page, open, "Enter")];
  });
  // The button stores selection in React state. Use the supported deep link for reload and role change.
  entry += "?item=" + item.id;
  await visit("linked", [list, path], () => page.goto(origin + entry));
  await visit("reload", [list, path], () => page.reload());
  await visit("denied", [list, path], () => identity.selectOption("sales"));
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
      const check = { width, steps: [], screenshots: {}, failures: [], read_requests: 0,
        write_requests: 0, external_requests: 0 };
      trace.checks.push(check);
      let unhealthy = false;
      await context.routeWebSocket("**/*", socket => { check.external_requests++; socket.close(); });
      await context.route("**/*", route => {
        const request = route.request();
        const url = new URL(request.url());
        if (request.method() !== "GET") check.write_requests++;
        if (url.origin !== origin || url.username || url.password) check.external_requests++;
        if (check.external_requests || request.method() !== "GET") return route.abort();
        if (url.pathname.startsWith("/api/")) {
          check.read_requests++;
          if (request.url() !== origin + list &&
              request.url() !== origin + base + "/" + check.steps[0]?.http[0].body.items[0].id + "/source") {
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
        check.before = await effects(actors["platform-admin"], binding.tenant_id);
        check.started = new Date().toISOString();
        await Promise.race([reconciliation(page, trace, check, actors), new Promise((_, reject) => {
          timer = setTimeout(() => reject(new DOMException("viewport deadline", "TimeoutError")), 60000);
        })]);
        const info = await page.evaluate(async () => ({
          width: innerWidth, height: innerHeight, locale: navigator.language,
          timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
          brands: (await navigator.userAgentData.getHighEntropyValues(["fullVersionList"])).fullVersionList,
        }));
        assert.equal(info.width, width);
        const brand = headed ? "Microsoft Edge" : "Google Chrome";
        const version = info.brands.find(item => item.brand === brand)?.version;
        Object.assign(check, { height: info.height, locale: info.locale, timezone: info.timezone, brand, version });
        check.after = await effects(actors["platform-admin"], binding.tenant_id);
        check.finished = new Date().toISOString();
        assert.deepEqual(check.after, check.before);
        assert.ok(!unhealthy && check.read_requests === 8 && !check.write_requests && !check.external_requests);
        check.result = check.failures.length ? "FAIL" : "PASS";
      } catch (error) {
        check.result = "FAIL";
        check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
        await screenshot(page, check, "failure").catch(() => {});
        console.error("S15.1", width, check.steps.length, check.failure);
      } finally {
        clearTimeout(timer);
        if (check.result === "FAIL") process.exitCode = 1;
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "reconciliation.json"), JSON.stringify(trace, null, 2));
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S15.1 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
