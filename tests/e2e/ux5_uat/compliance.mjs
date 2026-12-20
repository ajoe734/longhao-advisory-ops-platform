// S18.3. Only material and policy GETs may reach M14 after fixture preparation.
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
    const actor = items.find(row => row.key === "compliance-reviewer");
    const admin = items.find(row => row.key === "platform-admin");
    assert.deepEqual([actor.actor_type, actor.roles], ["human", ["compliance_reviewer"]]);
    assert.ok(admin.roles.includes("platform_admin"));
    const sales = items.find(row => row.key === "sales");
    assert.deepEqual([sales.actor_type, sales.roles], ["human", ["sales"]]);
    return { actor, admin, sales };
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

const base = "/api/v1/compliance/";

// Shared with the socket-free App test. Playwright serializes this function.
export function readPolicy(revision) {
  const line = revision.parentElement;
  const group = line.parentElement;
  const summary = line.querySelector(":scope > summary");
  const text = (el, selector) => el.querySelector(selector).textContent.trim();
  const [current, latest] = summary.querySelectorAll("span");
  const [created, checksum] = revision.querySelectorAll(":scope > p");
  return {
    actor: document.querySelector(".identity select").value,
    scope: text(group, "h4"), gate: text(group, ":scope > p"), warning: text(group.parentElement, ":scope > p"),
    document: summary.textContent.split(current.textContent)[0].trim(),
    current: current.textContent, latest: latest.textContent,
    revision: text(revision, "summary"), created: created.textContent, checksum: checksum.textContent,
    details: Object.fromEntries(Array.from(revision.querySelectorAll("dt"),
      dt => [dt.textContent, dt.nextElementSibling.textContent])),
  };
}

export function assertPolicy(board, view) {
  const line = board.lines.find(l => l.service_scope === "model_signal_subscription" && l.document === "contract");
  const [row] = line.versions;
  assert.equal(line.versions.length, 1);
  assert.deepEqual([board.version, line.company_status, row.service_scope, row.document, row.revision,
    row.state, row.effective_at, row.decision], [2, "TBD", line.service_scope, line.document, 1, "submitted", null, null]);
  assert.deepEqual(board.service_gates.items.find(g => g.service_scope === line.service_scope),
    { service_scope: line.service_scope, company_status: "TBD", customer_display_allowed: false, service_activation_allowed: false });
  const asset = a => a.label + "（" + a.asset_id + "，SHA-256 " + a.sha256 + "）";
  assert.deepEqual(view, {
    actor: "compliance-reviewer", scope: "模型組合訊號訂閱", gate: "公司核定 TBD · 對客顯示 關閉 · 服務啟用 關閉",
    warning: "合成核准僅供演練。正式對客顯示與服務啟用須分別核對公司核定結果。",
    document: "服務契約 · 公司核定 TBD", current: "現行合成適用版 · 尚無核准版本",
    latest: "最新改版 · v1 · 待法遵覆核 · 尚未生效 · " + row.change_summary + " · SHA-256 " + row.revision_sha256,
    revision: "v1 · 待法遵覆核 · 提案人 " + row.created_by, created: row.created_at,
    checksum: "版次 SHA-256 " + row.revision_sha256,
    details: { "修訂內容": row.change_summary, "適用判斷": row.applicability, "制度／契約／系統影響": row.system_impact,
      "版本證據": asset(row.document_evidence), "訓練證據": asset(row.training_evidence),
      "送件判斷及回執": row.filing_note + asset(row.filing_receipt) },
  });
  return row;
}

export function cleared(row, rendered) {
  const sensitive = [row.change_summary, row.revision_sha256, row.created_by, row.created_at, row.applicability,
    row.system_impact, row.filing_note, "現行合成適用版", "待核定差異", "公司核定 TBD", "模型組合訊號訂閱",
    ...[row.document_evidence, row.training_evidence, row.filing_receipt].flatMap(a => [a.asset_id, a.label, a.sha256])];
  return sensitive.every(value => !rendered.includes(value));
}

async function observe(page, trace, check, actors) {
  const identity = page.locator(".identity select");
  const workspace = page.locator(".compliance-workspace");
  const nav = workspace.getByRole("navigation", { name: "法遵工作區" });
  const policies = nav.getByRole("button", { name: "制度版本", exact: true });
  async function get(actor, resource, action) {
    check.stage = actor.key + "-" + resource;
    const path = base + resource;
    const [res] = await Promise.all([page.waitForResponse(r => r.url() === origin + path), action()]);
    assert.equal(res.request().method(), "GET");
    assert.ok((await res.request().allHeaders()).authorization === actor.authorization);
    assert.equal(res.status(), actor === actors.sales ? 403 : 200);
    assert.equal(page.url(), origin + trace.entry);
    assert.equal(await identity.inputValue(), actor.key);
    if (res.status() === 200) {
      assert.equal(res.headers()["x-actor-id"], actor.actor_id);
      assert.equal(res.headers()["x-tenant-id"], trace.binding.tenant_id);
    }
    const body = await res.json();
    check.http.push({ actor: actor.key, actor_id: actor.actor_id, method: res.request().method(), path,
      status: res.status(), correlation: res.headers()["x-correlation-id"], etag: res.headers().etag ?? null, body });
    return body;
  }

  async function shot(state, target) {
    await target.evaluate(el => el.scrollIntoView({ block: "center" }));
    const box = await target.boundingBox();
    assert.ok(box && box.y >= 0 && box.y + box.height <= 900);
    const path = join(output, "compliance-" + state + "-" + check.width + ".png");
    check.screenshots[state] = digest(await page.screenshot({ path, mask: [page.locator(".identity")], timeout: 5000 }));
  }

  await get(actors.actor, "materials", () => page.goto(origin + trace.entry));
  await workspace.getByText("尚無素材。", { exact: true }).waitFor();
  check.steps.push({ actor: await identity.inputValue(), empty: true });
  const board = await get(actors.actor, "policies", () => policies.click());
  assert.equal(await policies.getAttribute("aria-pressed"), "true");
  const panel = workspace.locator(":scope > section.panel");
  const group = panel.locator(":scope > section").filter({ has: page.getByRole("heading", { name: "模型組合訊號訂閱" }) });
  const summary = group.locator(":scope > details > summary").filter({ hasText: "服務契約 · 公司核定" });
  await summary.click();
  const revision = summary.locator("..").locator(":scope > details[open]");
  await revision.locator("dl").waitFor();
  const view = await revision.evaluate(readPolicy);
  const row = assertPolicy(board, view);
  check.steps.push(view);
  await shot("scope", group.locator("h4"));
  await shot("revision", revision.locator("summary"));
  await shot("evidence", revision.locator("dl"));

  for (const resource of ["materials", "policies"]) {
    await get(actors.sales, resource, () => resource === "materials" ? identity.selectOption("sales") : policies.click());
    const denial = workspace.locator('[data-state="denied"]').filter({ hasText: "COMPLIANCE_ACCESS" });
    await denial.getByRole("heading", { name: resource === "materials" ? "目前無權讀取素材" : "此區內容需要授權角色" }).waitFor();
    const rendered = await page.locator("body").evaluate(el => [el.innerHTML,
      ...Array.from(el.querySelectorAll("input,textarea,select"), field => field.value)].join(" "));
    assert.ok(cleared(row, rendered));
    assert.equal(await workspace.locator("details, dl, form, code").count(), 0);
    check.steps.push({ actor: await identity.inputValue(), denied: true, cleared: true });
    if (resource === "policies") await shot("denied", denial);
  }
}

export async function viewport(browser, trace, actors, width) {
  const { binding } = trace;
  const context = await browser.newContext({ viewport: { width, height: 900 }, locale: "zh-TW",
    timezoneId: "Asia/Taipei", serviceWorkers: "block", acceptDownloads: false });
  const check = { width, http: [], steps: [], screenshots: {}, read_requests: 0, write_requests: 0, external_requests: 0 };
  trace.checks.push(check);
  let unhealthy = false;
  await context.routeWebSocket("**/*", socket => { check.external_requests++; socket.close(); });
  await context.route("**/*", route => {
    const request = route.request();
    const url = new URL(request.url());
    if (request.method() !== "GET") check.write_requests++;
    if (url.origin !== origin || url.username || url.password) check.external_requests++;
    if (check.external_requests || check.write_requests) return route.abort();
    if ([base + "materials", base + "policies"].includes(url.pathname) && !url.search) {
      check.read_requests++;
    } else if (!(url.href === origin + trace.entry.split("#")[0] || url.pathname.startsWith("/admin/assets/")
      || ["/favicon.ico", "/health/ready", "/internal/platform/dev-identities"].includes(url.pathname) && !url.search)) {
      unhealthy = true;
      return route.abort();
    }
    return route.continue();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on("pageerror", () => { unhealthy = true; });
  page.on("crash", () => { unhealthy = true; });
  try {
    check.stage = "materials";
    check.before = await effects(actors.admin, binding.tenant_id);
    check.started = new Date().toISOString();
    await observe(page, trace, check, actors);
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
    const path = join(output, "compliance-failure-" + width + ".png");
    const image = await page.screenshot({ path, mask: [page.locator(".identity")], timeout: 5000 }).catch(() => null);
    if (image) check.screenshots.failure = digest(image);
  } finally {
    await context.close();
    if (check.result === "FAIL") {
      console.error("S18.3", width, [check.stage, check.failure]);
      process.exitCode = 1;
    }
    trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
    writeFileSync(join(output, "compliance.json"), JSON.stringify(trace, null, 2));
  }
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
    for (const width of widths) await viewport(browser, trace, actors, width);
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S18.3 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
