// S17.3. Only the case and filing GETs may reach M04 after fixture preparation.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);
const officer = "aml-officer";
const digest = bytes => createHash("sha256").update(bytes).digest("hex");

export function readAml({ phase, history }) {
  const screen = document.querySelector(".screen");
  const detail = screen.querySelector('[aria-label="申報內容與核決"]');
  const text = selector => screen.querySelector(selector)?.textContent ?? null;
  if (detail) {
    return {
      context: text('[aria-label="本案上下文"] p'),
      title: detail.querySelector("h3")?.textContent,
      buttons: [...screen.querySelectorAll('[aria-label="申報版本"] button')]
        .map(button => [button.textContent, button.getAttribute("aria-pressed")]),
      maker: detail.querySelector("p")?.textContent,
      content: detail.querySelector(".m04-evidence-preview")?.textContent,
      digest: detail.querySelector(".m04-evidence-preview + p")?.textContent,
      evidence: [...detail.querySelectorAll("details ol li")].map(li => li.textContent),
    };
  }
  const denied = phase === "denied";
  const privateValues = history.revisions.flatMap(row => [row.document.content, row.document_sha256,
    ...(denied ? [row.document.case_id, row.document.maker_id, ...row.document.evidence.flat()] : [])]);
  const rendered = [screen.innerHTML, ...[...screen.querySelectorAll("textarea,input")].map(el => el.value)].join(" ");
  return {
    ...(denied ? { alert: text('[role="alert"]') } : { title: text("#aml-case-detail-title") }),
    open: [...screen.querySelectorAll("button")].some(b => b.textContent === "受限申報" && !b.disabled),
    cleared: !screen.querySelector(".m04-filing") && privateValues.every(value => !rendered.includes(value)),
  };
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
    const actor = items.find(row => row.key === officer);
    const admin = items.find(row => row.key === "platform-admin");
    assert.deepEqual([actor.actor_type, actor.roles], ["human", ["aml_officer"]]);
    assert.ok(admin.roles.includes("platform_admin"));
    return { actor, admin, sales: items.find(row => row.key === "sales") };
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
  const route = trace.entry.replace(":id", subject.id);
  const path = "/api/v1/aml/cases/" + subject.id;
  const filing = path + "/filing";
  const identity = page.locator(".identity select");
  const button = name => page.locator(".screen").getByRole("button", { name, exact: true });
  const detail = page.locator('[aria-label="申報內容與核決"] h3');
  check.http = [];

  async function readThrough(actor, paths, action) {
    const results = await Promise.all([...paths.map(p => page.waitForResponse(r => r.url() === origin + p)), action()]);
    for (const response of results.slice(0, -1)) {
      const request = response.request();
      assert.ok((await request.allHeaders()).authorization === actor.authorization);
      const headers = response.headers();
      const http = { method: request.method(), path: response.url().slice(origin.length), status: response.status(),
        actor: actor.key, actor_id: actor.actor_id, correlation: headers["x-correlation-id"],
        etag: headers.etag ?? null, body: await response.json() };
      check.http.push(http);
      if (actor === actors.sales) {
        assert.equal(http.status, 403);
        assert.equal(http.body.code, "forbidden");
        assert.equal(http.etag, null);
      } else {
        assert.equal(http.status, 200);
        assert.equal(http.etag, '"' + subject.history.version + '"');
        if (http.path === filing) assert.deepEqual(http.body, subject.history);
        else assert.deepEqual([http.body.id, http.body.version], [subject.id, subject.history.version]);
      }
    }
  }

  async function record(phase, key = null) {
    const expected = subject.steps[check.steps.length];
    if (phase === "denied") await page.locator('.screen [role="alert"]').waitFor();
    else if (expected.view.buttons) await detail.filter({ hasText: expected.view.title }).waitFor();
    else await button("受限申報").waitFor();
    const step = { phase, key, identity: await identity.inputValue(), entry: page.url().slice(origin.length),
      reads: check.read_requests, view: await page.evaluate(readAml, { phase, history: subject.history }) };
    check.steps.push(step);
    if (subject.images.includes(phase)) {
      const path = join(output, "aml-" + phase + "-" + check.width + ".png");
      check.screenshots[phase] = digest(await page.screenshot({ path, mask: [page.locator(".identity")] }));
    }
    assert.deepEqual(step, expected);
  }

  check.stage = "case";
  await readThrough(actors.actor, [path], () => page.goto(origin + route));
  await record("case");
  check.stage = "latest";
  await readThrough(actors.actor, [filing], () => button("受限申報").click());
  await record("latest");
  check.stage = "history";
  await button("第 1 版・待核決").click();
  await record("history");
  check.stage = "refresh";
  await readThrough(actors.actor, [path, filing], () => button("重讀申報紀錄").click());
  await record("refresh");
  check.stage = "return";
  const back = button("返回案件明細");
  await back.focus();
  assert.ok(await back.evaluate(el => el === document.activeElement));
  await readThrough(actors.actor, [path], () => page.keyboard.press("Enter"));
  await record("return", "Enter");
  check.stage = "reload";
  await readThrough(actors.actor, [path], () => page.reload());
  await record("reload");
  check.stage = "reopen";
  await readThrough(actors.actor, [filing], () => button("受限申報").click());
  await record("reopen");
  check.stage = "denied";
  await readThrough(actors.sales, [path], () => identity.selectOption("sales"));
  await readThrough(actors.sales, [filing], () => page.evaluate(async ({ filing, authorization }) => {
    const response = await fetch(filing, { headers: { authorization }, cache: "no-store" });
    await response.arrayBuffer();
  }, { filing, authorization: actors.sales.authorization }));
  await record("denied");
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
      const path = origin + "/api/v1/aml/cases/" + subject.id;
      if (![path, path + "/filing"].includes(url.href)) return route.abort();
    }
    return route.continue();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on("pageerror", () => { unhealthy = true; });
  page.on("crash", () => { unhealthy = true; });
  try {
    check.stage = "case";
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
    const path = join(output, "aml-failure-" + width + ".png");
    const image = await page.screenshot({ path, mask: [page.locator(".identity")], timeout: 5000 }).catch(() => null);
    if (image) check.screenshots.failure = digest(image);
  } finally {
    await context.close();
    if (check.result === "FAIL") {
      console.error("S17.3", width, [check.stage, check.failure]);
      process.exitCode = 1;
    }
    trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
    writeFileSync(join(output, "aml.json"), JSON.stringify(trace, null, 2));
  }
}

async function main() {
  const load = createRequire(resolve("apps/admin/package.json"));
  assert.equal(load("playwright/package.json").version, load("./package.json").devDependencies.playwright);
  const { chromium } = load("playwright");
  if (origin === "--preflight") return;
  const { binding, entry, widths } = JSON.parse(readFileSync(0, "utf8"));
  const subject = JSON.parse(readFileSync("aml-subject.json", "utf8"));
  assert.match(subject.id, /^[a-f0-9-]{36}$/);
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
  console.error("S17.3 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
