// S09.1 through App -> UI-06 -> EntitlementsScreen -> MemberPortfolioScreen. Observe product requests unchanged.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [origin, output] = process.argv.slice(2);
const owner = "member-b", other = "member-a";
const base = "/api/v1/member-portfolio-workspaces";
const withdrawal = base + "/withdrawable-authorizations";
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
    return Object.fromEntries([owner, other, "platform-admin"].map(key => {
      const actor = items.find(row => row.key === key);
      const admin = key === "platform-admin";
      assert.equal(actor.actor_type, admin ? "human" : "customer");
      assert.ok(actor.roles.includes(admin ? "platform_admin" : "member"));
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
  const path = join(output, `member-${state}-${check.width}.png`);
  const image = await page.screenshot({ path, timeout: 5000, mask: [page.locator(".identity")] });
  check.screenshots[state] = digest(image);
}

// Also run against the socket-free TestClient observations.
export function assertMember(actorId, listing, purposes, detail) {
  const view = detail.body;
  const auth = view.authorization, portfolio = view.portfolio;
  assert.deepEqual([view.status, view.version, detail.etag], ["active", 3, '"3"'], "workspace version");
  assert.deepEqual([auth.member_id, auth.version, auth.scopes], [actorId, 1, ["member_portfolio_analysis"]]);
  assert.deepEqual([portfolio.authorization_id, portfolio.profile_version, portfolio.member_portfolio_ref],
    [auth.analysis_grant_id, auth.profile_version, view.member_portfolio_ref]);
  assert.deepEqual(listing.body, { items: [{
    contract_id: view.contract_id, customer_id: view.customer_id, member_portfolio_ref: view.member_portfolio_ref,
    version: view.version, status: view.status,
  }], next_cursor: null });
  assert.deepEqual(purposes.body, { items: [{ contract_id: view.contract_id, version: view.version,
    authorization_version: auth.version, scopes: auth.scopes }], next_cursor: null,
    policy_version: auth.policy_version, policy_sha256: auth.policy_sha256 });
}

async function member(page, trace, check, actors) {
  const identity = page.locator(".identity select");
  const panel = page.getByRole("region", { name: "會員專屬 Portfolio", exact: true });
  const { steps } = check;

  // Observe the actual App fetcher. Never install a product response or record credentials.
  async function exchange(actor, path) {
    const response = await page.waitForResponse(async res => res.url() === origin + path &&
      res.request().method() === "GET" && (await res.request().allHeaders()).authorization === actors[actor].authorization);
    assert.equal(response.status(), 200);
    return { actor, actor_id: actors[actor].actor_id, method: response.request().method(), path,
      status: response.status(), etag: response.headers().etag ?? null, body: await response.json() };
  }

  async function lists(actor, action) {
    const [listing, purposes] = await Promise.all([exchange(actor, base), exchange(actor, withdrawal), action()]);
    assert.equal(await identity.inputValue(), actor);
    await exact(page.locator(".page-heading"), "UI-06・M02");
    await panel.waitFor();
    steps.push(listing, purposes);
    return [listing, purposes];
  }

  async function open(phase, action) {
    check.stage = phase + "-list";
    const [listing, purposes] = await lists(owner, action);
    assert.equal(page.url(), origin + trace.entry);
    assert.equal(listing.body.items.length, 1);
    const id = listing.body.items[0].contract_id;
    const contract = button(panel, id);
    await contract.waitFor();
    const row = panel.locator("tbody tr");
    assert.equal(await row.count(), 1);
    assert.equal(await contract.getAttribute("data-contract"), id);
    const grant = panel.locator("li > p");
    await exact(panel, `契約 ${id} · 授權第 1 版 · 專屬投組分析`);
    steps.push({ phase, entry: page.url().slice(origin.length), contract: await contract.innerText(),
      status: await row.locator("td").last().innerText(), grant: await grant.innerText() });
    if (phase === "initial") await screenshot(page, check, "list", contract);

    check.stage = phase + "-detail";
    await contract.focus();
    const [detail] = await Promise.all([exchange(owner, base + "/" + id), contract.press("Enter")]);
    assertMember(actors[owner].actor_id, listing, purposes, detail);
    steps.push(detail);
    const heading = panel.getByRole("heading", { name: "契約 " + id, exact: true });
    await heading.waitFor();
    await exact(panel, "專屬投組可使用・工作區版本 3");
    const terms = panel.locator(".member-fields dt");
    const fields = {};
    for (const term of await terms.all()) {
      const value = term.locator("..").locator("dd");
      assert.ok(await value.isVisible());
      fields[await term.innerText()] = await value.innerText();
    }
    const reporting = panel.getByRole("checkbox", { name: "同時允許本人回報採納與執行狀態" });
    await reporting.waitFor();
    steps.push({ phase, heading: await heading.innerText(), status: await panel.getByRole("status").innerText(),
      valid_until: await panel.locator("time").innerText(), fields, reporting: await reporting.isChecked() });
    await screenshot(page, check, phase, phase === "initial" ? heading : panel.getByText("資料時點", { exact: true }));
    return detail.body;
  }

  const initial = await open("initial", () => page.goto(origin + trace.entry));
  // The product keeps the selected contract in component state. Reopen from the freshly fetched list.
  const reloaded = await open("reload", () => page.reload());
  assert.deepEqual(reloaded, initial);
  check.stage = "denied";
  const path = base + "/" + initial.contract_id;
  let reads = 0;
  page.on("request", request => { if (request.url() === origin + path) reads++; });
  const [listing, purposes] = await lists(other, () => identity.selectOption(other));
  assert.deepEqual(listing.body.items, []);
  assert.deepEqual(purposes.body.items, []);
  const empty = "目前沒有可檢視的親帶契約。";
  await exact(panel, empty);
  await panel.getByText("本頁清單未列出可撤回的資料授權。").waitFor();
  assert.equal(await panel.locator("table, dl, input, li, [data-contract], .member-back").count(), 0);
  const denied = await read(path, actors[other], 404);
  assert.equal(denied.code, "MEMBER_WORKSPACE_NOT_FOUND");
  const content = await panel.textContent();
  for (const value of [initial.contract_id, initial.customer_id, initial.member_portfolio_ref, initial.entitlement_id,
    initial.authorization.member_id, initial.authorization.id, initial.authorization.analysis_grant_id,
    initial.portfolio.source_ref, initial.portfolio.agent_ref, initial.portfolio.source_snapshot_id]) {
    assert.ok(!content.includes(value) && !JSON.stringify(denied).includes(value));
  }
  await screenshot(page, check, "denied", panel);
  assert.equal(reads, 0);
  steps.push({ actor: other, actor_id: actors[other].actor_id, method: "GET", path, status: denied.status,
    code: denied.code, empty, cleared: true, detail_requests: reads });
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
        await withinDeadline(member(page, trace, check, actors));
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
        console.error("S09.1", width, check.stage, check.failure);
        process.exitCode = 1;
      } finally {
        trace.result = process.exitCode === 1 ? "FAIL" : "PASS";
        writeFileSync(join(output, "member.json"), JSON.stringify(trace, null, 2));
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch(() => {
  console.error("S09.1 setup or capture failed. Check synthetic fixture, Playwright and browser channel.");
  process.exitCode = 2;
});
