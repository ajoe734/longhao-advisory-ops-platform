// S07.1. Observe the App's initial read and one edit. Never activate a signing control.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);
const signer = "analyst-signer";
const digest = bytes => createHash("sha256").update(bytes).digest("hex");

// This function also runs unmodified against the production App in the socket-free DOM replay.
export function readResearch(root) {
  const panel = root.querySelector('section[aria-labelledby="sign-confirm-title"]');
  const field = label => Array.from(panel.querySelectorAll("dt"))
    .find(dt => dt.textContent.trim() === label).nextElementSibling.textContent.trim();
  const [button] = panel.querySelectorAll("button");
  return {
    input: root.querySelector("label input").value,
    edition: field("將簽的精確版本"), content: field("內容雜湊"), bundle: field("訊息包雜湊"),
    signer: field("簽署者"), qualification: field("有效資格"),
    actions: panel.querySelectorAll("button, [role=button]").length,
    action: button.textContent.trim(), disabled: button.disabled,
    reason: panel.querySelector("#sign-blocked")?.textContent.trim() ?? null,
    description: button.getAttribute("aria-describedby"),
  };
}

export function assessResearch(subject, http, steps) {
  const row = http.body;
  assert.deepEqual([http.method, http.status, http.path, http.etag],
    ["GET", 200, "/api/v1/report-versions/" + subject.id, '"' + subject.version + '"']);
  assert.deepEqual([row.id, row.version, row.version_number, row.state, row.allowed_actions],
    [subject.id, subject.version, subject.version_number, "ready_to_sign", ["request_analyst_signature"]]);
  assert.ok(subject.credential && steps.length === 2);
  const failures = [];
  for (const [i, phase] of ["empty", "unverified"].entries()) {
    const { view } = steps[i];
    const value = i ? subject.credential : "";
    assert.deepEqual([steps[i].phase, steps[i].reads, view.input], [phase, 1, value]);
    assert.deepEqual([view.edition, view.content, view.bundle, view.signer],
      [row.id + "（v" + row.version_number + "）", row.report_content_sha256, row.bundle_manifest_sha256, "簽章分析師"]);
    assert.deepEqual([view.actions, view.action], [1, "確認簽署（簽署後自動發布）"]);
    if (view.qualification !== (value || "（請輸入資格憑證 ID）") + "（資格未確認）")
      failures.push(phase + "-qualification");
    if (view.disabled !== true) failures.push(phase + "-enabled");
    if (view.reason !== "目前簽署者資格未確認，暫不能簽署" || view.description !== "sign-blocked")
      failures.push(phase + "-reason");
  }
  return failures;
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
    const actor = items.find(row => row.key === signer);
    const admin = items.find(row => row.key === "platform-admin");
    assert.deepEqual([actor.actor_type, actor.roles], ["human", ["analyst", "analyst_signer"]]);
    assert.ok(admin.roles.includes("platform_admin"));
    return { actor, admin };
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

async function observe(page, trace, check, actor, subject) {
  const route = trace.entry.replace(":id", subject.id);
  const endpoint = "/api/v1/report-versions/" + subject.id;
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url() === origin + endpoint),
    page.goto(origin + route),
  ]);
  const request = response.request();
  assert.ok((await request.allHeaders()).authorization === actor.authorization);
  const headers = response.headers();
  check.http = { method: request.method(), path: response.url().slice(origin.length), status: response.status(),
    actor: actor.key, actor_id: actor.actor_id, correlation: headers["x-correlation-id"],
    etag: headers.etag ?? null, body: await response.json() };
  const screen = page.locator(".screen");
  const input = screen.getByLabel("資格憑證 ID", { exact: true });
  const panel = screen.getByRole("region", { name: "簽署確認", exact: true });
  const action = panel.getByRole("button", { name: "確認簽署（簽署後自動發布）", exact: true });
  await action.waitFor();
  assert.ok(await input.isEditable());
  for (const phase of ["empty", "unverified"]) {
    check.stage = phase;
    if (phase === "unverified") await input.fill(subject.credential);
    await action.scrollIntoViewIfNeeded();
    await panel.locator('dt:has-text("有效資格") + dd').waitFor();
    const step = { phase, entry: page.url().slice(origin.length), identity: await page.locator(".identity select").inputValue(),
      reads: check.read_requests, view: await screen.evaluate(readResearch) };
    check.steps.push(step);
    const path = join(output, "research-" + phase + "-" + check.width + ".png");
    check.screenshots[phase] = digest(await page.screenshot({ path, mask: [page.locator(".identity")] }));
    assert.equal(step.entry, route);
    assert.equal(step.identity, actor.key);
  }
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
      if (url.href !== origin + "/api/v1/report-versions/" + subject.id) return route.abort();
    }
    return route.continue();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on("pageerror", () => { unhealthy = true; });
  page.on("crash", () => { unhealthy = true; });
  try {
    check.stage = "preview";
    check.before = await effects(actors.admin, binding.tenant_id);
    check.started = new Date().toISOString();
    await observe(page, trace, check, actors.actor, subject);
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
    assert.ok(!unhealthy && check.read_requests === 1 && !check.write_requests && !check.external_requests);
    check.failures = assessResearch(subject, check.http, check.steps);
    check.result = check.failures.length ? "FAIL" : "PASS";
    delete check.stage;
  } catch (error) {
    check.result = "FAIL";
    check.failure = error.name === "TimeoutError" ? "timeout" : "interaction";
    await page.screenshot({ path: join(output, "research-failure-" + width + ".png"),
      mask: [page.locator(".identity")], timeout: 5000 }).catch(() => {});
  } finally {
    await context.close();
    if (check.result === "FAIL") {
      console.error("S07.1", width, check.failures ?? [check.stage, check.failure]);
      process.exitCode = 1;
    }
    trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
    writeFileSync(join(output, "research.json"), JSON.stringify(trace, null, 2));
  }
}

async function main() {
  const load = createRequire(resolve("apps/admin/package.json"));
  assert.equal(load("playwright/package.json").version, load("./package.json").devDependencies.playwright);
  const { chromium } = load("playwright");
  if (origin === "--preflight") return;
  const { binding, entry, widths } = JSON.parse(readFileSync(0, "utf8"));
  const subject = JSON.parse(readFileSync("research-subject.json", "utf8"));
  for (const value of [subject.id, subject.credential]) assert.match(value, /^[a-f0-9-]{36}$/);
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
  console.error("S07.1 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
