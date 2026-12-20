// S00.2. Only customer and receipt GETs may reach M01 after fixture preparation.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);

const digest = bytes => createHash("sha256").update(bytes).digest("hex");

export function readProfile({ latest, phase }) {
  const screen = document.querySelector(".screen");
  const panel = screen.querySelector('[aria-labelledby="legendflow-receipt-title"]');
  const lookup = screen.querySelector(".lookup input");
  const base = { customer: screen.querySelector(".m01-stack header h2")?.textContent,
    lookup: lookup?.value, alert: screen.querySelector('[data-state="denied"]')?.textContent ?? null };
  if (panel) return { ...base, title: panel.querySelector("h2").textContent,
    status: panel.querySelector("p").textContent,
    ids: [...panel.querySelectorAll("dl dd")].slice(0, 3).map(el => el.textContent),
    summary: [...panel.querySelectorAll("ul li")].map(el => el.textContent) };
  const attachment = latest.attachments[0];
  const sensitive = [latest.event_id, latest.answers_version, latest.answer_sha256, latest.answer_snapshot_asset_id,
    attachment.asset_id, attachment.sha256, "客戶 360・資料核對模式", "查來源證據", "提出更正要求"];
  if (phase === "other") sensitive.push(latest.customer_id, "合成核對甲");
  // On denial the operator has just entered the receipt ID. Only that input may retain it.
  const rendered = [screen.innerHTML, ...[...screen.querySelectorAll("textarea,input,select")]
    .filter(el => el !== lookup).map(el => el.value)].join(" ");
  return { ...base, cleared: !rendered.replace(lookup?.outerHTML, "").includes(latest.id)
    && sensitive.every(value => !rendered.includes(value)) };
}

async function read(path, admin) {
  const response = await fetch(origin + path, { redirect: "error", signal: AbortSignal.timeout(10000),
    headers: admin ? { Authorization: admin.authorization } : {} });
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
    const actor = items.find(row => row.key === "cms-operator");
    const admin = items.find(row => row.key === "platform-admin");
    assert.deepEqual([actor.actor_type, actor.roles], ["human", ["cms_operator"]]);
    assert.ok(admin.roles.includes("platform_admin"));
    const finance = items.find(row => row.key === "finance-operator");
    assert.deepEqual([finance.actor_type, finance.roles], ["human", ["finance_operator"]]);
    return { actor, admin, finance };
  }
  throw Error("synthetic fixture unavailable");
}

async function effects(admin, tenant) {
  const world = await read("/internal/platform/world", admin);
  assert.equal(world.tenant_id, tenant);
  const outbox = await read("/internal/platform/outbox", admin);
  return { outbox: outbox.items.length, relayed_events: world.relayed_events,
    assets: world.assets.length, pending_retries: world.pending_retries.length };
}

async function observe(page, trace, check, actors, subject) {
  const { latest, other } = subject;
  const identity = page.locator(".identity select");
  const lookup = page.getByLabel("LegendFlow 註冊收件 ID");
  const panel = page.locator('[aria-labelledby="legendflow-receipt-title"]');
  const denied = page.locator('.screen [data-state="denied"]');
  const route = id => trace.entry.replace(":id", id);
  const customer = id => "/api/v1/customers/" + id + "/360";
  const detail = "/api/v1/legendflow/registrations/" + latest.id;
  check.http = [];

  async function open() {
    await lookup.fill(latest.id);
    await page.getByRole("button", { name: "開啟收件", exact: true }).click();
  }

  async function step(phase, path, action) {
    check.stage = phase;
    const actor = ["switch", "denied"].includes(phase) ? actors.finance : actors.actor;
    const [response] = await Promise.all([page.waitForResponse(r => r.url() === origin + path), action()]);
    const request = response.request();
    const headers = await request.allHeaders();
    assert.ok(headers.authorization === actor.authorization);
    if (path === detail) assert.equal(headers["x-include-open-corrections"], "true");
    const http = { method: request.method(), path, status: response.status(), actor: actor.key,
      actor_id: actor.actor_id, correlation: response.headers()["x-correlation-id"],
      etag: response.headers().etag ?? null, body: await response.json() };
    check.http.push(http);
    assert.equal(http.status, phase === "denied" ? 403 : 200);
    const target = phase === "denied" ? denied : path === detail ? panel : lookup;
    await target.waitFor();
    const focus = path === detail ? target : page.locator(".m01-stack header");
    await focus.evaluate(el => el.scrollIntoView({ block: "center", behavior: "instant" }));
    const observation = { phase, reads: check.read_requests, identity: await identity.inputValue(),
      entry: page.url().slice(origin.length), view: await page.evaluate(readProfile, { latest, phase }) };
    check.steps.push(observation);
    if (["latest", "other", "return", "denied"].includes(phase)) {
      const path = join(output, "profile-" + phase + "-" + check.width + ".png");
      check.screenshots[phase] = digest(await page.screenshot({ path, mask: [page.locator(".identity")] }));
    }
    const expected = subject.steps[check.steps.length - 1];
    if (phase === "denied") assert.deepEqual(observation, { ...expected,
      view: { ...expected.view, alert: expected.view.alert + http.body.correlation_id } });
    else assert.deepEqual(observation, expected);
  }

  const current = customer(latest.customer_id);
  await step("customer", current, () => page.goto(origin + route(latest.customer_id)));
  await step("latest", detail, open);
  await step("refresh", detail, () => page.getByRole("button", { name: "查來源證據" }).click());
  await step("other", customer(other), () => page.goto(origin + route(other)));
  await step("return", current, () => page.goBack());
  await step("reopen", detail, open);
  await step("switch", current, () => identity.selectOption("finance-operator"));
  await step("denied", detail, open);
}

async function viewport(browser, trace, actors, subject, width) {
  const { binding } = trace;
  const context = await browser.newContext({ viewport: { width, height: 900 }, locale: "zh-TW",
    timezoneId: "Asia/Taipei", serviceWorkers: "block", acceptDownloads: false });
  const check = { width, steps: [], screenshots: {}, read_requests: 0, write_requests: 0, external_requests: 0 };
  trace.checks.push(check);
  let unhealthy = false;
  await context.routeWebSocket("**/*", socket => { check.external_requests++; socket.close(); });
  await context.route("**/*", route => {
    const request = route.request();
    const url = new URL(request.url());
    if (request.method() !== "GET") check.write_requests++;
    if (url.origin !== origin || url.username || url.password) check.external_requests++;
    if (check.external_requests || check.write_requests) return route.abort();
    if (url.pathname.startsWith("/api/")) {
      check.read_requests++;
      const paths = [subject.latest.customer_id, subject.other].map(id => origin + "/api/v1/customers/" + id + "/360");
      paths.push(origin + "/api/v1/legendflow/registrations/" + subject.latest.id);
      if (!paths.includes(url.href)) return route.abort();
    }
    return route.continue();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on("pageerror", () => { unhealthy = true; });
  page.on("crash", () => { unhealthy = true; });
  try {
    check.stage = "customer";
    check.before = await effects(actors.admin, binding.tenant_id);
    check.started = new Date().toISOString();
    await observe(page, trace, check, actors, subject);
    const info = await page.evaluate(async () => ({
      width: innerWidth, height: innerHeight, locale: navigator.language,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      brands: (await navigator.userAgentData.getHighEntropyValues(["fullVersionList"])).fullVersionList,
    }));
    assert.equal(info.width, width);
    const brand = trace.headed ? "Microsoft Edge" : "Google Chrome";
    const version = info.brands.find(item => item.brand === brand)?.version;
    Object.assign(check, { height: info.height, locale: info.locale, timezone: info.timezone, brand, version });
    check.stage = "effects";
    check.after = await effects(actors.admin, binding.tenant_id);
    check.finished = new Date().toISOString();
    assert.deepEqual(check.after, check.before);
    assert.ok(!unhealthy && check.read_requests === check.http.length && !check.write_requests && !check.external_requests);
    check.result = "PASS";
    delete check.stage;
  } catch (error) {
    check.result = "FAIL";
    check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
    const path = join(output, "profile-failure-" + width + ".png");
    const image = await page.screenshot({ path, mask: [page.locator(".identity")], timeout: 5000 }).catch(() => null);
    if (image) check.screenshots.failure = digest(image);
  } finally {
    await context.close();
    if (check.result === "FAIL") {
      console.error("S00.2", width, [check.stage, check.failure]);
      process.exitCode = 1;
    }
    trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
    writeFileSync(join(output, "profile.json"), JSON.stringify(trace, null, 2));
  }
}

async function main() {
  const load = createRequire(resolve("apps/admin/package.json"));
  assert.equal(load("playwright/package.json").version, load("./package.json").devDependencies.playwright);
  const { chromium } = load("playwright");
  if (origin === "--preflight") return;
  const { binding, entry, widths } = JSON.parse(readFileSync(0, "utf8"));
  const subject = JSON.parse(readFileSync("profile-subject.json", "utf8"));
  assert.match(subject.latest.id, /^[a-f0-9-]{36}$/);
  assert.equal(binding.tool_sha, binding.product_sha);
  const headed = binding.channel === "msedge";
  if (headed) assert.equal(process.platform, "win32");
  const actors = await ready(binding);
  const browser = await chromium.launch({ channel: binding.channel, headless: !headed, args: ["--no-proxy-server"] });
  const trace = { binding, entry, platform: process.platform, os_version: release(), headed, checks: [] };
  try {
    for (const width of widths) await viewport(browser, trace, actors, subject, width);
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S00.2 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
